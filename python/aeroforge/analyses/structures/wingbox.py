"""Preliminary wing-box sizing: loads from a spanwise lift distribution and inertia relief,
thin-walled single-cell box, spar caps sized for bending, covers and webs sized for shear flow.

Model (``docs/modules/structures.md`` for equations, sources and limitations):

* Geometry: the box of the right half-wing between the front and rear spar (chord fractions),
  with straight covers between the airfoil surface points at the spars (outer mould line
  inset by half the cover thickness) and vertical webs. Planform and airfoil coordinates are
  interpolated linearly in ``y`` between the canonical wing sections (ruled loft).
* Beam: cantilever clamped at the box root, axis along +y, elements with constant
  properties (section at the element mid-span), exact integration (:mod:`.beam`).
* Loads per case (load factor ``n``): lift per span ``L'(y) = q (a(y) + C_L b(y))`` from the
  basic/additional decomposition of the aero span loading, with ``C_L = n m g/(q S)``;
  inertia relief ``−n g m'(y)`` of the box itself, user distributed masses and point masses;
  torque from the lift acting at ``lift_chord_fraction`` of the local chord, the section
  pitching moment ``q c² c_m,ac`` and the inertia offsets.
* Sizing per element and envelope over cases: webs and covers ``t = max(t_min, |q|max/τ_allow)``;
  four equal spar caps (booms at the box corners) from the smallest area that keeps the
  direct stress within the allowable. Limit cases use yield (14 CFR 25.305(a)), ultimate
  cases use ``F_tu`` in tension and yield in compression (no stability analysis).
* Inertia relief depends on the sized box mass: fixed-point iteration to convergence.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field

import numpy as np

from aeroforge.analyses._atmosphere import G0
from aeroforge.analyses.structures.beam import (
    BeamResult,
    ElementStiffness,
    PointLoad,
    solve_cantilever,
)
from aeroforge.analyses.structures.section import CellSection

__all__ = [
    "BoxGeometry",
    "CaseResult",
    "DistributedMass",
    "LoadCase",
    "MaterialAllowables",
    "PointMass",
    "SpanLoadShape",
    "WingBoxInputError",
    "WingBoxResult",
    "box_geometry_from_model",
    "size_wing_box",
]

#: von Mises shear yield ``τ_y = F_y/√3`` (0.577 F_y). [ASM-A1] §A1.1.2 p. 4 (NASA TM X-73305
#: Vol. I, Section A1, 1 Mar 1965; re-verified for issue #86) gives the same 0.577 for the shear
#: *proportional limit* of ductile materials; its use for yield is the von Mises criterion.
VON_MISES_SHEAR = 1.0 / math.sqrt(3.0)

#: Mesh points closer than ``MESH_MERGE_REL × (tip − root)`` are merged (round-off
#: duplicates of the same station). A point mass whose station was merged into a nearby node is
#: applied at that node, so it moves by at most this fraction of the box span.
MESH_MERGE_REL = 1e-9


class WingBoxInputError(ValueError):
    """An input of :func:`size_wing_box` outside its valid range. ``field`` names it, e.g.
    ``cases[1].dynamic_pressure`` or ``point_masses[0].x``."""

    def __init__(self, field: str, message: str) -> None:
        super().__init__(f"{field}: {message}")
        self.field = field


# --------------------------------------------------------------------------------------------
# inputs
# --------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class MaterialAllowables:
    """Isotropic material (SI). ``yield_strength`` is used in tension and compression at limit
    load and in compression at ultimate load; ``ultimate_strength`` in tension at ultimate.
    ``shear_ultimate`` (``F_su``) is optional: without it the ultimate shear allowable is the
    von Mises yield ``F_y/√3`` (conservative)."""

    density: float
    youngs_modulus: float
    shear_modulus: float
    yield_strength: float
    ultimate_strength: float
    shear_ultimate: float | None = None

    def __post_init__(self) -> None:
        for k in ("density", "youngs_modulus", "shear_modulus", "yield_strength", "ultimate_strength"):
            v = getattr(self, k)
            if not (math.isfinite(v) and v > 0.0):
                raise ValueError(f"material {k} must be finite and > 0")
        if self.ultimate_strength < self.yield_strength:
            raise ValueError("ultimate strength below yield strength")


@dataclass(frozen=True)
class SpanLoadShape:
    """Aero span loading of the analysed (right) half-wing at one or more conditions.

    ``y`` strip centres (m, ascending, > 0 side), ``cl_c[k][i]`` sectional ``c_l·c`` (m) at
    condition ``k``, ``CL[k]`` the aircraft lift coefficient on ``reference_area`` and
    ``dynamic_pressure[k]`` (Pa). Two or more conditions with distinct ``C_L`` give the
    per-strip linear fit ``c_l c = a + C_L b`` (basic + additional loading); one condition
    is scaled in proportion (``a = 0``)."""

    y: np.ndarray
    cl_c: np.ndarray
    CL: np.ndarray
    dynamic_pressure: np.ndarray
    reference_area: float
    source: str = ""

    def __post_init__(self) -> None:
        y = np.asarray(self.y, float)
        c = np.atleast_2d(np.asarray(self.cl_c, float))
        cl = np.atleast_1d(np.asarray(self.CL, float))
        q = np.atleast_1d(np.asarray(self.dynamic_pressure, float))
        if y.ndim != 1 or len(y) < 2 or np.any(np.diff(y) <= 0.0):
            raise ValueError("span-load stations must be >= 2 and strictly increasing")
        if c.shape != (len(cl), len(y)) or q.shape != cl.shape:
            raise ValueError("cl_c must be (conditions, stations); CL, q one per condition")
        if not (np.all(np.isfinite(c)) and np.all(np.isfinite(cl)) and np.all(q > 0.0)):
            raise ValueError("span-load data must be finite with q > 0")
        if not self.reference_area > 0.0:
            raise ValueError("reference area must be > 0")
        object.__setattr__(self, "y", y)
        object.__setattr__(self, "cl_c", c)
        object.__setattr__(self, "CL", cl)
        object.__setattr__(self, "dynamic_pressure", q)

    def decomposition(self) -> tuple[np.ndarray, np.ndarray, bool]:
        """``(a, b, linear)``: per-station least-squares fit ``c_l c = a + C_L b``; ``linear``
        is False when fewer than two distinct ``C_L`` exist (then ``a = 0``)."""
        cl = self.CL
        if len(np.unique(cl)) < 2:
            k = int(np.argmax(np.abs(cl)))
            if cl[k] == 0.0:
                raise ValueError("span loading at C_L = 0 only: cannot scale to a load case")
            return np.zeros(len(self.y)), self.cl_c[k] / cl[k], False
        A = np.column_stack([np.ones_like(cl), cl])
        coef, *_ = np.linalg.lstsq(A, self.cl_c, rcond=None)
        return coef[0], coef[1], True


@dataclass(frozen=True)
class PointMass:
    y: float
    mass: float
    x: float | None = None
    """Chordwise position (m); None: at the box section centroid."""
    name: str = ""


@dataclass(frozen=True)
class DistributedMass:
    y_start: float
    y_end: float
    mass_per_span: float
    x: float | None = None
    name: str = ""


@dataclass(frozen=True)
class LoadCase:
    name: str
    kind: str
    """``limit`` or ``ultimate``."""
    load_factor: float
    dynamic_pressure: float


@dataclass(frozen=True)
class BoxGeometry:
    """Spanwise geometry of the right half-wing box.

    Breakpoints ``y`` (the canonical wing sections from the box root outward), with leading
    edge ``x``, chord, and the airfoil surface ``z`` (m, absolute) at the front and rear spar
    on the upper and lower surface; all interpolated linearly between breakpoints."""

    y: np.ndarray
    le_x: np.ndarray
    chord: np.ndarray
    z_up_front: np.ndarray
    z_lo_front: np.ndarray
    z_up_rear: np.ndarray
    z_lo_rear: np.ndarray
    front_spar: float
    rear_spar: float
    sweep_box: float
    """Sweep of the mid-box line (between the spar fractions), rad (largest panel value)."""
    dihedral: float
    """Largest panel dihedral, rad."""

    def at(self, y: np.ndarray | float, name: str) -> np.ndarray:
        return np.interp(y, self.y, getattr(self, name))

    @property
    def root(self) -> float:
        return float(self.y[0])

    @property
    def tip(self) -> float:
        return float(self.y[-1])


# --------------------------------------------------------------------------------------------
# geometry from the canonical model
# --------------------------------------------------------------------------------------------
def _airfoil_z(foil: dict, xs: Sequence[float]) -> tuple[np.ndarray, np.ndarray]:
    """Upper and lower surface ``z/c`` at chord fractions ``xs`` (exact x on each surface)."""
    from aeroforge.geometry.airfoil import naca, sample_coordinates

    if foil.get("naca"):
        coords = naca(str(foil["naca"]), 400).selig()
    else:
        coords = np.asarray(foil["coordinates"], dtype=float)
    stations = np.array([0.0, *xs, 1.0])
    sec = sample_coordinates(coords, stations, normalize=foil.get("naca") is None)
    return sec.upper[1:-1, 1], sec.lower[1:-1, 1]


def box_geometry_from_model(
    wing: dict, airfoils: dict, front_spar: float, rear_spar: float, root_y: float | None = None
) -> BoxGeometry:
    """Box geometry of a canonical wing (dict as in the model). The wing's sections must have
    strictly increasing ``y`` (a wing or horizontal surface, root to tip). ``root_y`` cuts
    the box at that span station (default: the first section)."""
    secs = wing["sections"]
    ys = np.array([float(s["leading_edge"][1]) for s in secs])
    if np.any(np.diff(ys) <= 0.0) or ys[0] < 0.0:
        raise ValueError(
            "wing-box sizing needs sections with y >= 0 strictly increasing root to tip "
            "(a right half-wing); vertical surfaces are not supported"
        )
    xs = (front_spar, rear_spar)
    le_x, le_z, chord, zuf, zlf, zur, zlr = [], [], [], [], [], [], []
    for s in secs:
        c = float(s["chord"])
        up, lo = _airfoil_z(airfoils[s["airfoil"]], xs)
        z0 = float(s["leading_edge"][2])
        le_x.append(float(s["leading_edge"][0]))
        le_z.append(z0)
        chord.append(c)
        zuf.append(z0 + c * up[0])
        zlf.append(z0 + c * lo[0])
        zur.append(z0 + c * up[1])
        zlr.append(z0 + c * lo[1])
    lex = np.array(le_x)
    ch = np.array(chord)
    dy = np.diff(ys)
    xmid = lex + 0.5 * (front_spar + rear_spar) * ch
    sweep = float(np.max(np.abs(np.arctan(np.diff(xmid) / dy))))
    dih = float(np.max(np.abs(np.arctan(np.diff(np.array(le_z)) / dy))))
    g = BoxGeometry(
        y=ys,
        le_x=lex,
        chord=ch,
        z_up_front=np.array(zuf),
        z_lo_front=np.array(zlf),
        z_up_rear=np.array(zur),
        z_lo_rear=np.array(zlr),
        front_spar=float(front_spar),
        rear_spar=float(rear_spar),
        sweep_box=sweep,
        dihedral=dih,
    )
    if root_y is not None and root_y != ys[0]:
        if not ys[0] < root_y < ys[-1]:
            raise ValueError(f"root_y {root_y} outside the wing span [{ys[0]}, {ys[-1]}]")
        keep = ys > root_y
        cut = {
            n: np.concatenate([[float(g.at(root_y, n))], getattr(g, n)[keep]])
            for n in ("le_x", "chord", "z_up_front", "z_lo_front", "z_up_rear", "z_lo_rear")
        }
        g = BoxGeometry(
            y=np.concatenate([[root_y], ys[keep]]),
            front_spar=g.front_spar,
            rear_spar=g.rear_spar,
            sweep_box=g.sweep_box,
            dihedral=g.dihedral,
            **cut,
        )
    return g


def box_section(
    geo: BoxGeometry, y: float, t_cover: float, t_web: float, cap_area: float
) -> CellSection:
    """Section at ``y``: nodes front-lower → rear-lower → rear-upper → front-upper (counter-
    clockwise in x–z); walls lower cover, rear web, upper cover, front web."""
    c = float(geo.at(y, "chord"))
    le = float(geo.at(y, "le_x"))
    xf = le + geo.front_spar * c
    xr = le + geo.rear_spar * c
    zlf = float(geo.at(y, "z_lo_front")) + 0.5 * t_cover
    zlr = float(geo.at(y, "z_lo_rear")) + 0.5 * t_cover
    zur = float(geo.at(y, "z_up_rear")) - 0.5 * t_cover
    zuf = float(geo.at(y, "z_up_front")) - 0.5 * t_cover
    if not (zuf > zlf and zur > zlr):
        raise ValueError(
            f"box at y={y:.4g} m: covers ({t_cover:.4g} m) fill the spar depth; the box cannot "
            "be sized (thin-walled model invalid)"
        )
    nodes = np.array([[xf, zlf], [xr, zlr], [xr, zur], [xf, zuf]])
    return CellSection(
        nodes,
        np.array([t_cover, t_web, t_cover, t_web]),
        np.full(4, cap_area),
    )


# --------------------------------------------------------------------------------------------
# results
# --------------------------------------------------------------------------------------------
@dataclass
class CaseResult:
    case: LoadCase
    CL: float
    beam: BeamResult
    lift_half: float
    """Lift the beam carries: ``∫ L' dy`` from the box root to the tip (N). With
    ``relief_half``, ``beam.shear[0] = lift_half − relief_half``."""
    relief_half: float
    """Inertia relief on the box span ``n g (box + distributed + point masses)`` (N)."""
    min_margin_normal: float
    min_margin_shear: float
    torque_sc: np.ndarray
    """Torque about the local shear centre at each node (inboard element's), N m."""


@dataclass
class WingBoxResult:
    y_nodes: np.ndarray
    y_mid: np.ndarray
    t_cover: np.ndarray
    t_web: np.ndarray
    cap_area: np.ndarray
    ei: np.ndarray
    gj: np.ndarray
    x_sc: np.ndarray
    mass_per_span: np.ndarray
    box_mass_half: float
    x_ref: float
    cases: list[CaseResult]
    linear_decomposition: bool
    relief_iterations: int
    max_t_over_h: float
    sections: list[CellSection] = field(repr=False)


# --------------------------------------------------------------------------------------------
# analysis
# --------------------------------------------------------------------------------------------
def _mesh(geo: BoxGeometry, n_elements: int, extra: Sequence[float],
          bisect: bool = False) -> np.ndarray:
    """Uniform mesh of ``n_elements`` on the box span plus every load breakpoint inside it.

    ``bisect``: then split every element of that mesh at its midpoint, so the result is an
    exact halving of the mesh without ``bisect`` (every element length divided by 2), whatever
    the breakpoints. The node's discretisation-error estimate compares the two (issue #86).
    """
    base = np.linspace(geo.root, geo.tip, n_elements + 1)
    tol = MESH_MERGE_REL * (geo.tip - geo.root)
    pts = [p for p in (*geo.y, *extra) if geo.root < p < geo.tip - tol]
    cand = np.unique(np.concatenate([base[:-1], np.asarray(pts, float)]))
    # merge points within tol of the last kept node (round-off duplicates), so every point
    # dropped lies within tol of a node; the tip is always the last node
    kept = [float(cand[0])]
    for v in cand[1:]:
        if v - kept[-1] > tol:
            kept.append(float(v))
    y = np.array([*kept, geo.tip])
    if bisect:
        mid = 0.5 * (y[:-1] + y[1:])
        y = np.column_stack([y[:-1], mid]).ravel()
        y = np.append(y, geo.tip)
    return y


def _allowables(mat: MaterialAllowables, kind: str) -> tuple[float, float, float]:
    """(tension, compression, shear) allowables for a case kind."""
    ty = mat.yield_strength
    tau_y = VON_MISES_SHEAR * ty
    if kind == "limit":
        return ty, ty, tau_y
    return mat.ultimate_strength, ty, (mat.shear_ultimate if mat.shear_ultimate else tau_y)


def size_wing_box(
    geo: BoxGeometry,
    material: MaterialAllowables,
    span_load: SpanLoadShape,
    cases: Sequence[LoadCase],
    design_mass: float,
    *,
    t_cover_min: float,
    t_web_min: float,
    cap_area_min: float = 0.0,
    n_elements: int = 40,
    lift_chord_fraction: float = 0.25,
    cm_ac: float = 0.0,
    point_masses: Sequence[PointMass] = (),
    distributed_masses: Sequence[DistributedMass] = (),
    box_mass_relief: bool = True,
    relief_tol: float = 1e-10,
    max_relief_iterations: int = 100,
    bisect_elements: bool = False,
) -> WingBoxResult:
    """Size the box for the envelope of ``cases`` and evaluate every case on the sized box.

    ``design_mass`` (kg): aircraft mass whose weight ``n m g`` the whole aircraft lift
    balances in each case. Masses in ``point_masses`` / ``distributed_masses`` are carried by
    the analysed half-wing box. The beam mesh is ``n_elements`` uniform elements plus a node at
    every load breakpoint; ``bisect_elements`` splits each of its elements in two (an exact
    halving, :func:`_mesh`). A point mass within ``MESH_MERGE_REL`` of the box span of a mesh
    node is applied at that node.

    Raises :class:`WingBoxInputError` (a ``ValueError`` naming the field) for an input outside
    its valid range: no cases; a case ``kind`` other than ``limit``/``ultimate``; a
    non-finite load factor; a dynamic pressure that is not finite and > 0; a non-finite
    ``cm_ac``; ``lift_chord_fraction`` outside [0, 1]; a mass, position or minimum gauge that
    is not finite or out of range; ``n_elements`` < 1.
    """
    _check_inputs(geo, cases, design_mass, t_cover_min=t_cover_min, t_web_min=t_web_min,
                  cap_area_min=cap_area_min, n_elements=n_elements,
                  lift_chord_fraction=lift_chord_fraction, cm_ac=cm_ac,
                  point_masses=point_masses, distributed_masses=distributed_masses,
                  relief_tol=relief_tol, max_relief_iterations=max_relief_iterations)
    a_fit, b_fit, linear = span_load.decomposition()
    ys = span_load.y
    extra = [*ys, *(p.y for p in point_masses)]
    for d in distributed_masses:
        extra += [d.y_start, d.y_end]
    y = _mesh(geo, n_elements, extra, bisect_elements)
    # station of each point mass on the mesh: its own y, or the node it was merged into
    merge_tol = MESH_MERGE_REL * (geo.tip - geo.root)
    pm_y = []
    for i, pm in enumerate(point_masses):
        k = int(np.argmin(np.abs(y - pm.y)))
        if abs(y[k] - pm.y) > merge_tol:  # cannot happen: every station is a mesh point
            raise AssertionError(f"point_masses[{i}] at y={pm.y} is not on the beam mesh")
        pm_y.append(float(y[k]))
    ne = len(y) - 1
    ymid = 0.5 * (y[:-1] + y[1:])
    x_ref = float(geo.at(geo.root, "le_x") + 0.25 * geo.at(geo.root, "chord"))
    S = span_load.reference_area
    # lift per span at the strips extended to the box ends: constant inboard of the first
    # strip, linear to zero at the tip (free tip)
    tip = geo.tip

    def lift_nodes(case: LoadCase) -> tuple[np.ndarray, np.ndarray, float]:
        CL = case.load_factor * design_mass * G0 / (case.dynamic_pressure * S)
        lp = case.dynamic_pressure * (a_fit + CL * b_fit)
        inside = ys < tip
        yy = np.concatenate([ys[inside], [tip]])
        ll = np.concatenate([lp[inside], [0.0]])
        if yy[0] > geo.root:
            yy = np.concatenate([[geo.root], yy])
            ll = np.concatenate([[ll[0]], ll])
        return yy, ll, CL

    def dist_mass(s: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """(mass per span, mass-weighted x offset sum) of user distributed masses at ``s``."""
        m = np.zeros_like(s)
        mx = np.zeros_like(s)
        for d in distributed_masses:
            inside = (s >= d.y_start) & (s <= d.y_end)
            if d.x is None:
                continue  # handled with the box centroid below
            m += np.where(inside, d.mass_per_span, 0.0)
            mx += np.where(inside, d.mass_per_span * d.x, 0.0)
        return m, mx

    def dist_mass_box(s: np.ndarray) -> np.ndarray:
        m = np.zeros_like(s)
        for d in distributed_masses:
            if d.x is None:
                m += np.where((s >= d.y_start) & (s <= d.y_end), d.mass_per_span, 0.0)
        return m

    def loads_for(
        case: LoadCase, mprime: np.ndarray, xmass: np.ndarray
    ) -> tuple[float, list[PointLoad], object, object]:
        yy, ll, CL = lift_nodes(case)
        n_g = case.load_factor * G0

        def p(s: np.ndarray, j: int) -> np.ndarray:
            lift = np.interp(s, yy, ll)
            md, _ = dist_mass(s)
            return lift - n_g * (mprime[j] + md + dist_mass_box(s))

        def tau(s: np.ndarray, j: int) -> np.ndarray:
            lift = np.interp(s, yy, ll)
            c = geo.at(s, "chord")
            xl = geo.at(s, "le_x") + lift_chord_fraction * c
            md, mdx = dist_mass(s)
            mb = mprime[j] + dist_mass_box(s)
            return (
                -(xl - x_ref) * lift
                + case.dynamic_pressure * c * c * cm_ac
                + n_g * (mb * (xmass[j] - x_ref) + (mdx - md * x_ref))
            )

        pls = []
        for pm, yp in zip(point_masses, pm_y, strict=True):
            j = min(int(np.searchsorted(y, yp, side="right")) - 1, ne - 1)
            xp = float(xmass[j]) if pm.x is None else pm.x
            f = -n_g * pm.mass
            pls.append(PointLoad(yp, force=f, torque=-(xp - x_ref) * f))
        return CL, pls, p, tau

    def size_element(
        j: int, demands: list[tuple[str, np.ndarray, np.ndarray, np.ndarray]]
    ) -> tuple[float, float, float, CellSection]:
        """demands: (kind, M samples, S samples, T_ref samples) per case."""
        tc, tw, ac = t_cover_min, t_web_min, cap_area_min
        for _ in range(200):
            # spar caps: smallest area keeping the direct stress within allowables
            ac_new = _size_caps(geo, float(ymid[j]), tc, tw, cap_area_min, demands, material)
            sec = box_section(geo, float(ymid[j]), tc, tw, ac_new)
            qc = 0.0
            qw = 0.0
            for kind, _m, sv, tv in demands:
                tau_allow = _allowables(material, kind)[2]
                for sk, tk in zip(sv, tv, strict=True):
                    qm = sec.shear_flow(float(sk), x_ref, float(tk)).max_abs() / tau_allow
                    qc = max(qc, qm[0], qm[2])
                    qw = max(qw, qm[1], qm[3])
            tc_new = max(t_cover_min, qc)
            tw_new = max(t_web_min, qw)
            done = (
                abs(tc_new - tc) <= 1e-12 * tc_new
                and abs(tw_new - tw) <= 1e-12 * tw_new
                and abs(ac_new - ac) <= 1e-12 * max(ac_new, 1e-300)
            )
            tc, tw, ac = tc_new, tw_new, ac_new
            if done:
                return tc, tw, ac, box_section(geo, float(ymid[j]), tc, tw, ac)
        raise RuntimeError(f"element {j}: sizing iteration did not converge")

    # --- inertia-relief fixed point -------------------------------------------------------
    secs = [box_section(geo, float(ym), t_cover_min, t_web_min, cap_area_min) for ym in ymid]
    mprime = np.array([material.density * s.material_area for s in secs])
    xmass = np.array([s.centroid[0] for s in secs])
    iters = 0
    for iters in range(1, max_relief_iterations + 1):  # noqa: B007
        mrel = mprime if box_mass_relief else np.zeros(ne)
        demand: list[list[tuple[str, np.ndarray, np.ndarray, np.ndarray]]] = [[] for _ in range(ne)]
        for case in cases:
            _cl, pls, p, tau = loads_for(case, mrel, xmass)
            res = solve_cantilever(y, p, tau, pls, None, x_ref)  # type: ignore[arg-type]
            for j, smp in enumerate(res.elem_samples):
                demand[j].append((case.kind, smp["M"], smp["S"], smp["T_ref"]))
        sized = [size_element(j, demand[j]) for j in range(ne)]
        secs = [s[3] for s in sized]
        new_m = np.array([material.density * s.material_area for s in secs])
        xmass = np.array([s.centroid[0] for s in secs])
        change = float(np.max(np.abs(new_m - mprime) / new_m))
        mprime = new_m
        if not box_mass_relief or change <= relief_tol:
            break
    else:
        raise RuntimeError("inertia-relief iteration did not converge")
    tcov = np.array([s[0] for s in sized])
    tweb = np.array([s[1] for s in sized])
    caps = np.array([s[2] for s in sized])

    E, G = material.youngs_modulus, material.shear_modulus
    stiff = ElementStiffness(
        ei=np.array([E * s.effective_izz for s in secs]),
        gj=np.array([G * s.torsion_constant for s in secs]),
        shear_flex=np.array([s.shear_flexibility / G for s in secs]),
        x_sc=np.array([s.shear_centre_x for s in secs]),
    )
    mrel = mprime if box_mass_relief else np.zeros(ne)
    results = []
    for case in cases:
        CL, pls, p, tau = loads_for(case, mrel, xmass)
        res = solve_cantilever(y, p, tau, pls, stiff, x_ref)  # type: ignore[arg-type]
        # the lift the beam carries: ∫ L' dy over the box span [root, tip] of the same
        # piecewise-linear L' (strips inboard of a root cut by root_y are outside it)
        yy, ll, _ = lift_nodes(case)
        yc, lc = _clip_start(yy, ll, geo.root)
        lift_half = float(sum(_trap_exact(yc, lc)))
        relief = case.load_factor * G0 * (
            float(np.sum(mrel * np.diff(y)))
            + sum(d.mass_per_span * (d.y_end - d.y_start) for d in distributed_masses)
            + sum(pm.mass for pm in point_masses)
        )
        mn, ms = _margins(secs, res, material, case.kind, x_ref)
        xs_nodes = np.concatenate([[stiff.x_sc[0]], stiff.x_sc])
        results.append(
            CaseResult(
                case=case,
                CL=CL,
                beam=res,
                lift_half=lift_half,
                relief_half=relief,
                min_margin_normal=mn,
                min_margin_shear=ms,
                torque_sc=res.torque - (x_ref - xs_nodes) * res.shear,
            )
        )
    t_over_h = max(
        max(tc, tw) / min(s.nodes[2, 1] - s.nodes[1, 1], s.nodes[3, 1] - s.nodes[0, 1])
        for tc, tw, s in zip(tcov, tweb, secs, strict=True)
    )
    return WingBoxResult(
        y_nodes=y,
        y_mid=ymid,
        t_cover=tcov,
        t_web=tweb,
        cap_area=caps,
        ei=stiff.ei,
        gj=stiff.gj,
        x_sc=stiff.x_sc,
        mass_per_span=mprime,
        box_mass_half=float(np.sum(mprime * np.diff(y))),
        x_ref=x_ref,
        cases=results,
        linear_decomposition=linear,
        relief_iterations=iters,
        max_t_over_h=float(t_over_h),
        sections=secs,
    )


def _clip_start(x: np.ndarray, f: np.ndarray, x0: float) -> tuple[np.ndarray, np.ndarray]:
    """The piecewise-linear function ``(x, f)`` restricted to ``x ≥ x0`` (``x0 ≥ x[0]``)."""
    if x0 <= x[0]:
        return x, f
    keep = x > x0
    return (np.concatenate([[x0], x[keep]]),
            np.concatenate([[float(np.interp(x0, x, f))], f[keep]]))


def _finite(field: str, v: float) -> None:
    if not (isinstance(v, (int, float, np.floating, np.integer)) and math.isfinite(v)):
        raise WingBoxInputError(field, f"must be a finite number (got {v!r})")


def _check_inputs(
    geo: BoxGeometry,
    cases: Sequence[LoadCase],
    design_mass: float,
    *,
    t_cover_min: float,
    t_web_min: float,
    cap_area_min: float,
    n_elements: int,
    lift_chord_fraction: float,
    cm_ac: float,
    point_masses: Sequence[PointMass],
    distributed_masses: Sequence[DistributedMass],
    relief_tol: float,
    max_relief_iterations: int,
) -> None:
    """Validate the inputs of :func:`size_wing_box`; raise :class:`WingBoxInputError`."""
    if not cases:
        raise WingBoxInputError("cases", "no load cases")
    for i, c in enumerate(cases):
        if c.kind not in ("limit", "ultimate"):
            raise WingBoxInputError(f"cases[{i}].kind", f"must be 'limit' or 'ultimate' (got {c.kind!r})")
        _finite(f"cases[{i}].load_factor", c.load_factor)
        _finite(f"cases[{i}].dynamic_pressure", c.dynamic_pressure)
        if c.dynamic_pressure <= 0.0:
            raise WingBoxInputError(f"cases[{i}].dynamic_pressure", f"must be > 0 (got {c.dynamic_pressure!r})")
    _finite("design_mass", design_mass)
    if design_mass <= 0.0:
        raise WingBoxInputError("design_mass", f"must be > 0 (got {design_mass!r})")
    for name, v, strict in (("t_cover_min", t_cover_min, True), ("t_web_min", t_web_min, True),
                            ("cap_area_min", cap_area_min, False), ("relief_tol", relief_tol, True)):
        _finite(name, v)
        if v < 0.0 or (strict and v == 0.0):
            raise WingBoxInputError(name, f"must be {'>' if strict else '>='} 0 (got {v!r})")
    for name, v in (("n_elements", n_elements), ("max_relief_iterations", max_relief_iterations)):
        if isinstance(v, bool) or not isinstance(v, (int, np.integer)) or v < 1:
            raise WingBoxInputError(name, f"must be an integer >= 1 (got {v!r})")
    _finite("cm_ac", cm_ac)
    _finite("lift_chord_fraction", lift_chord_fraction)
    if not 0.0 <= lift_chord_fraction <= 1.0:
        raise WingBoxInputError("lift_chord_fraction", f"must be in [0, 1] (got {lift_chord_fraction!r})")
    for i, p in enumerate(point_masses):
        f = f"point_masses[{i}]"
        _finite(f"{f}.y", p.y)
        if not geo.root <= p.y <= geo.tip:
            raise WingBoxInputError(f"{f}.y", f"point mass {p.name!r} at y={p.y} outside the box "
                                    f"span [{geo.root}, {geo.tip}]")
        _finite(f"{f}.mass", p.mass)
        if p.mass < 0.0:
            raise WingBoxInputError(f"{f}.mass", f"must be >= 0 (got {p.mass!r})")
        if p.x is not None:
            _finite(f"{f}.x", p.x)
    for i, d in enumerate(distributed_masses):
        f = f"distributed_masses[{i}]"
        _finite(f"{f}.y_start", d.y_start)
        _finite(f"{f}.y_end", d.y_end)
        if not geo.root <= d.y_start < d.y_end <= geo.tip:
            raise WingBoxInputError(f"{f}.y_start", f"distributed mass {d.name!r} outside the box "
                                    f"span or empty ([{d.y_start}, {d.y_end}])")
        _finite(f"{f}.mass_per_span", d.mass_per_span)
        if d.mass_per_span < 0.0:
            raise WingBoxInputError(f"{f}.mass_per_span", f"must be >= 0 (got {d.mass_per_span!r})")
        if d.x is not None:
            _finite(f"{f}.x", d.x)


def _trap_exact(x: np.ndarray, f: np.ndarray) -> list[float]:
    """Exact integrals of a piecewise-linear function per interval."""
    return list(0.5 * (f[:-1] + f[1:]) * np.diff(x))


def _stress_ratio(
    sec: CellSection, demands: list[tuple[str, np.ndarray, np.ndarray, np.ndarray]], mat: MaterialAllowables
) -> float:
    """Largest direct-stress utilisation over cases, samples and nodes."""
    r = 0.0
    for kind, mv, _s, _t in demands:
        ft, fc, _ = _allowables(mat, kind)
        for m in (float(np.max(mv)), float(np.min(mv))):
            sig = sec.node_stress(m)
            r = max(r, float(np.max(sig)) / ft, float(np.max(-sig)) / fc)
    return r


def _size_caps(
    geo: BoxGeometry,
    y: float,
    tc: float,
    tw: float,
    a_min: float,
    demands: list[tuple[str, np.ndarray, np.ndarray, np.ndarray]],
    mat: MaterialAllowables,
) -> float:
    """Smallest cap area ``≥ a_min`` with direct-stress utilisation ≤ 1 (Brent's method on
    the utilisation after bracketing by doubling, then stepped to the feasible side)."""

    def g(a: float) -> float:
        return _stress_ratio(box_section(geo, y, tc, tw, a), demands, mat) - 1.0

    if g(a_min) <= 0.0:
        return a_min
    sec0 = box_section(geo, y, tc, tw, a_min)
    hi = max(a_min, 1e-3 * sec0.material_area, 1e-12)
    for _ in range(200):
        if g(hi) <= 0.0:
            break
        hi *= 2.0
    else:
        raise RuntimeError(f"y={y:.4g}: spar caps cannot carry the bending moment")
    from scipy.optimize import brentq

    root = float(brentq(g, a_min, hi, xtol=1e-14 * hi, rtol=4 * np.finfo(float).eps, maxiter=200))
    # brentq returns a point within xtol of the root, possibly on the infeasible side: step to
    # the feasible side so the sized design never exceeds the allowable
    step = 1e-15 * hi
    for _ in range(60):
        if g(root) <= 0.0:
            return root
        root += step
        step *= 2.0
    raise RuntimeError(f"y={y:.4g}: cap sizing left the stress above the allowable")


def _margins(
    secs: list[CellSection], res: BeamResult, mat: MaterialAllowables, kind: str, x_ref: float
) -> tuple[float, float]:
    """Smallest margins of safety (allowable/actual − 1) for direct and shear stress."""
    ft, fc, fs = _allowables(mat, kind)
    mn = math.inf
    msh = math.inf
    for sec, smp in zip(secs, res.elem_samples, strict=True):
        for m in (float(np.max(smp["M"])), float(np.min(smp["M"]))):
            sig = sec.node_stress(m)
            tmax = float(np.max(sig))
            cmax = float(np.max(-sig))
            if tmax > 0.0:
                mn = min(mn, ft / tmax - 1.0)
            if cmax > 0.0:
                mn = min(mn, fc / cmax - 1.0)
        for sk, tk in zip(smp["S"], smp["T_ref"], strict=True):
            flow = sec.shear_flow(float(sk), x_ref, float(tk))
            tau = float(np.max(flow.max_abs() / sec.thickness))
            if tau > 0.0:
                msh = min(msh, fs / tau - 1.0)
    return mn, msh
