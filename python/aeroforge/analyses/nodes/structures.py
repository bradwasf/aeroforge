"""Graph nodes for preliminary structures: aero span loading and wing-box sizing.

| type_id | needs | reads | provenance |
|---|---|---|---|
| ``aero.span_load`` | — | meta, wings, bodies, reference, airfoils (solver ``span_loading``) | solver_output |
| ``structures.wing_box`` | ``span_load`` | ``/structures``, wings, airfoils, requirements, MTOM, mass items | analytical |

``span_load`` is any upstream node whose output has the fields of :class:`SpanLoadOutput`
(duck typing on field names, as for ``aero_sweep``).
"""

from __future__ import annotations

import math
from typing import Annotated, Any

import numpy as np
from pydantic import Field

from aeroforge.analyses.accuracy import Validity, estimate, estimate_type
from aeroforge.analyses.nodes._common import M2, ONE, PA, Frozen, M, N, flag_range
from aeroforge.analyses.structures.wingbox import (
    DistributedMass,
    LoadCase,
    MaterialAllowables,
    PointMass,
    SpanLoadShape,
    WingBoxResult,
    box_geometry_from_model,
    size_wing_box,
)
from aeroforge.graph import AnalysisNode, NodeContext
from aeroforge.model.quantity import Q

__all__ = [
    "SpanLoadNode",
    "SpanLoadOutput",
    "SpanLoadSettings",
    "WingBoxNode",
    "WingBoxOutput",
    "WingBoxSettings",
]

NM = Annotated[float, Q("N*m")]
NM2 = Annotated[float, Q("N*m^2")]
RAD = Annotated[float, Q("rad")]
KG_M = Annotated[float, Q("kg/m")]
_Count = Annotated[int, Field(json_schema_extra={"unit": "1"})]

#: Method-domain limits of the beam model (validity domain flags, not test tolerances): the
#: spanwise integration uses the projected span ``y`` with loads normal to it, so sweep and
#: dihedral enter as cos Λ, cos Γ ≈ 1; at 10° the error of that projection is 1 − cos 10° =
#: 1.5 %. Thin-walled theory needs wall thickness ≪ box depth: flagged above 10 %.
MAX_SWEEP = math.radians(10.0)
MAX_DIHEDRAL = math.radians(10.0)
MAX_T_OVER_H = 0.1


# --------------------------------------------------------------------------------------------
# span loading
# --------------------------------------------------------------------------------------------
class SpanLoadOutput(Frozen):
    """Span loading of one wing's right half (``y > 0``) at one or more conditions."""

    wing: str
    y: list[M]
    """Strip centres (structural y), ascending."""
    cl_c: list[list[M]]
    """Sectional ``c_l·c`` per condition and strip."""
    CL: list[ONE]
    """Aircraft lift coefficient per condition (on ``reference_area``)."""
    dynamic_pressure: list[PA]
    reference_area: M2
    alpha: list[RAD]
    solver: str = ""


class SpanLoadSettings(Frozen):
    wing: str
    """Wing id (``/geometry/wings``) whose span loading is extracted."""
    velocity: float = Field(gt=0.0)
    """True airspeed, m/s."""
    altitude: float = 0.0
    """Geometric altitude, m."""
    alphas: list[float] = Field(default_factory=lambda: [0.0, math.radians(4.0)], min_length=1)
    """Angles of attack, rad (≥ 2 distinct for the basic/additional decomposition)."""
    options: dict[str, Any] = Field(default_factory=dict)
    """Solver options passed to the adapter (e.g. ``spanwise_resolution``)."""


class SpanLoadNode(AnalysisNode):
    """Spanwise lift distribution of one wing from a span-loading solver adapter (asb.vlm)."""

    type_id = "aero.span_load"
    #: 4: AeroSandbox adapter v8 (#275: unknown top-level settings refused);
    #: 3: adapter v7 (#118: asb.vlm default camber_normals="collocation");
    #: 2: adapter v6 (#118: camber_normals option, camber-discretisation flag estimate,
    #: camber-definition flag, unknown solver options refused, AVL lattice options dropped
    #: with a warning)
    version = "4"
    #: what the AeroSandbox translation uses (rotors, gear and engines are ignored by it)
    reads = ("/meta", "/geometry/reference", "/geometry/wings", "/geometry/bodies", "/airfoils")
    produces = SpanLoadOutput
    solver = "span_loading"
    fidelity = "medium"
    provenance = "solver_output"
    settings_model = SpanLoadSettings
    timeout_s = 600.0

    def run(self, ctx: NodeContext) -> SpanLoadOutput:
        from aeroforge.model import Aircraft
        from aeroforge.solvers.aero.translate import aircraft_to_asb
        from aeroforge.solvers.registry import execute

        st = SpanLoadSettings.model_validate(ctx.settings)
        if ctx.solver is None or ctx.solver.adapter is None:
            raise ValueError("no span_loading solver resolved")
        adapter = ctx.solver.adapter
        aid = adapter.manifest.id
        if aid != "asb.vlm":
            raise ValueError(
                f"span-load extraction is implemented for asb.vlm only (resolved {aid!r}); "
                "set the node's solver to 'asb.vlm'"
            )
        geometry = {k: ctx.read(f"/geometry/{k}") for k in ("wings", "bodies")}
        ref = ctx.read("/geometry/reference")
        if ref is not None:
            geometry["reference"] = ref
        ac = Aircraft.model_validate(
            {"meta": ctx.read("/meta"), "geometry": geometry, "airfoils": ctx.read("/airfoils")}
        )
        if st.wing not in ac.geometry.wings:
            raise ValueError(f"unknown wing {st.wing!r}")
        widx = list(ac.geometry.wings).index(st.wing)
        conds = [{"velocity": st.velocity, "altitude": st.altitude, "alpha": a} for a in st.alphas]
        out = execute(adapter, ac, {"conditions": conds, "options": dict(st.options)})
        for w in out.warnings:
            ctx.warn(w)
        sref = float(aircraft_to_asb(ac, None).reference.S)
        yv = np.asarray(out["span_y_struct"], float)
        clc = np.asarray(out["cl_c"], float)
        wi = np.asarray(out["strip_wing_index"])
        sel = (wi[0] == widx) & (yv[0] > 0.0)
        if np.count_nonzero(sel) < 2:
            raise ValueError(f"solver returned fewer than 2 strips for wing {st.wing!r} at y > 0")
        order = np.argsort(yv[0][sel])
        ys = yv[0][sel][order]
        for k in range(1, len(conds)):
            if not np.allclose(yv[k][sel][order], ys, rtol=0.0, atol=1e-12 * max(1.0, ys[-1])):
                raise ValueError("strip positions differ between conditions")
        return SpanLoadOutput(
            wing=st.wing,
            y=ys.tolist(),
            cl_c=[clc[k][sel][order].tolist() for k in range(len(conds))],
            CL=[float(v) for v in np.atleast_1d(out["CL"])],
            dynamic_pressure=[float(v) for v in np.atleast_1d(out["q_dyn"])],
            reference_area=sref,
            alpha=list(st.alphas),
            solver=f"{aid} {out.solver_version or ''}".strip(),
        )


# --------------------------------------------------------------------------------------------
# wing box
# --------------------------------------------------------------------------------------------
class PointMassSetting(Frozen):
    y: float
    mass: float = Field(ge=0.0)
    x: float | None = None
    name: str = ""


class DistributedMassSetting(Frozen):
    y_start: float
    y_end: float
    mass_per_span: float = Field(ge=0.0)
    x: float | None = None
    name: str = ""


class WingBoxSettings(Frozen):
    wing_box: str | None = None
    """Key in ``/structures/wing_boxes`` (default: the only one)."""
    n_elements: int = Field(40, ge=4, le=2000)
    """Nominal uniform beam elements on the box span. The beam mesh is ``m = ⌈n_elements/2⌉``
    uniform elements plus a node at every load breakpoint (strip centres, sections, masses),
    with every element then bisected: ``2m`` uniform elements, refined around breakpoints."""
    convergence_check: bool = True
    """Also size on the mesh before bisection (an exact halving of every element) and report
    the change as the discretisation error (first-order Richardson estimate, issue #86)."""
    design_mass: float | None = Field(None, gt=0.0)
    """Aircraft mass for the load cases, kg (default ``/mass/max_takeoff_mass``)."""
    equivalent_airspeed: float | None = Field(None, gt=0.0)
    """Load-case equivalent airspeed, m/s (dynamic pressure ½ρ₀V_E²). Default: the dynamic
    pressure of the span-load conditions (all must be equal)."""
    factor_of_safety: float = Field(1.5, ge=1.0)
    """Ultimate = factor × limit when no ``ultimate_load_factor`` requirement exists
    (14 CFR 25.303)."""
    lift_chord_fraction: float = Field(0.25, ge=0.0, le=1.0)
    """Chordwise point (fraction of the local chord) where the section lift acts."""
    cm_ac: float = 0.0
    """Section pitching-moment coefficient about that point (nose-up positive)."""
    cap_area_min: float = Field(0.0, ge=0.0)
    """Minimum spar-cap area, m² (each of the four caps)."""
    shear_ultimate_strength: float | None = Field(None, gt=0.0)
    """Ultimate shear allowable F_su, Pa (default: von Mises yield F_y/√3)."""
    point_masses: list[PointMassSetting] = Field(default_factory=list)
    distributed_masses: list[DistributedMassSetting] = Field(default_factory=list)
    mass_items: list[str] = Field(default_factory=list)
    """Ids in ``/mass/items`` carried by the box as point masses at their CG (y = span
    station, x = chordwise position); they must lie inside the box span. Items at y < 0 (left
    half) are rejected: the box is the right half under symmetric loading, whose mirror image
    is implied, so list the starboard item of a symmetric pair (issue #86). An item at y = 0
    (on the plane of symmetry) is carried with half its mass, the share of the right half,
    with a warning. ``point_masses`` are half-model values and are taken as given."""
    box_mass_relief: bool = True
    root_y: float | None = None
    """Span station of the box root (clamped), m (default: the wing's first section)."""


EstM = estimate_type("m")
EstKg = estimate_type("kg")
EstRad = estimate_type("rad")
EstNm = estimate_type("N*m")


class WingBoxCase(Frozen):
    name: str
    kind: str
    load_factor: ONE
    CL: ONE
    dynamic_pressure: PA
    lift_half_wing: N
    """Lift the beam carries, N: ∫ L' dy from the box root (first section or root_y) to the
    tip, right half. root_shear = lift_half_wing − relief_half_wing."""
    relief_half_wing: N
    """Inertia relief on the box span, N (n g × carried mass)."""
    root_shear: N
    root_bending_moment: NM
    root_torque_sc: NM
    """Root torque about the root shear centre (nose-up positive)."""
    tip_deflection: EstM  # type: ignore[valid-type]
    tip_shear_deflection: M
    tip_twist: EstRad  # type: ignore[valid-type]
    """Elastic twist at the tip (nose-up positive), rad."""
    min_margin_direct: ONE
    min_margin_shear: ONE
    shear: list[N]
    bending_moment: list[NM]
    torque_sc: list[NM]
    deflection: list[M]
    twist: list[RAD]


class WingBoxOutput(Frozen):
    wing_box: str
    wing: str
    material: str
    y: list[M]
    """Beam nodes, m (root first)."""
    y_element: list[M]
    t_cover: list[M]
    t_web: list[M]
    cap_area: list[M2]
    """Each of the four spar caps, m²."""
    ei: list[NM2]
    gj: list[NM2]
    shear_centre_x: list[M]
    mass_per_span: list[KG_M]
    box_mass_half_wing: EstKg  # type: ignore[valid-type]
    torque_reference_x: M
    cases: list[WingBoxCase]
    n_elements: _Count
    relief_iterations: _Count
    basic_loading_included: bool
    load_case_sources: list[str]


def _req_load_factors(reqs: dict[str, Any], kind: str) -> tuple[float | None, float | None, list[str]]:
    """Most severe positive and negative load factor among requirements of ``kind``."""
    pos: tuple[float, str] | None = None
    neg: tuple[float, str] | None = None
    for rid, r in sorted(reqs.items()):
        if r.get("kind") != kind or r.get("target") is None:
            continue
        v = float(r["target"]["value"])
        cmp_ = r.get("comparator")
        if cmp_ == ">=" or (cmp_ == "==" and v > 0):
            if v <= 0:
                raise ValueError(f"requirement {rid}: positive load factor (>=) must be > 0")
            if pos is None or v > pos[0]:
                pos = (v, rid)
        elif cmp_ == "<=" or (cmp_ == "==" and v < 0):
            if v >= 0:
                raise ValueError(f"requirement {rid}: negative load factor (<=) must be < 0")
            if neg is None or v < neg[0]:
                neg = (v, rid)
    src = [f"{kind} {'+' if p is pos else '-'}: requirement {p[1]}" for p in (pos, neg) if p]
    return (pos[0] if pos else None), (neg[0] if neg else None), src


class WingBoxNode(AnalysisNode):
    """Preliminary wing-box sizing (thin-walled single cell, Euler–Bernoulli + Bredt–Batho)."""

    type_id = "structures.wing_box"
    version = "2"
    needs = ("span_load",)
    reads = (
        "/structures",
        "/geometry/wings/*",
        "/airfoils",
        "/requirements",
        "/mass/max_takeoff_mass",
        "/mass/items",
    )
    produces = WingBoxOutput
    fidelity = "low"
    provenance = "analytical"
    settings_model = WingBoxSettings

    def run(self, ctx: NodeContext) -> WingBoxOutput:
        from aeroforge.analyses._atmosphere import isa

        st = WingBoxSettings.model_validate(ctx.settings)
        structures = ctx.read("/structures") or {}
        boxes = structures.get("wing_boxes", {})
        if st.wing_box is None:
            if len(boxes) != 1:
                raise ValueError(f"set wing_box: the model has {len(boxes)} wing boxes")
            box_id = next(iter(boxes))
        else:
            box_id = st.wing_box
        if box_id not in boxes:
            raise ValueError(f"unknown wing box {box_id!r}")
        box = boxes[box_id]
        wing = ctx.read(f"/geometry/wings/{box['wing']}")
        mat_doc = structures["materials"][box["material"]]
        for k in ("yield_strength", "ultimate_strength", "shear_modulus"):
            if mat_doc.get(k) is None:
                raise ValueError(f"material {box['material']!r} needs {k} for wing-box sizing")
        mat = MaterialAllowables(
            density=mat_doc["density"],
            youngs_modulus=mat_doc["youngs_modulus"],
            shear_modulus=mat_doc["shear_modulus"],
            yield_strength=mat_doc["yield_strength"],
            ultimate_strength=mat_doc["ultimate_strength"],
            shear_ultimate=st.shear_ultimate_strength,
        )
        if st.shear_ultimate_strength is None:
            ctx.warn("ultimate shear allowable = von Mises yield F_y/√3 (no F_su given)")
        geo = box_geometry_from_model(
            wing, ctx.read("/airfoils"), box["front_spar"], box["rear_spar"], st.root_y
        )
        flag_range(ctx, "box_sweep", geo.sweep_box, None, MAX_SWEEP,
                   f"box sweep {math.degrees(geo.sweep_box):.1f}° exceeds the unswept-beam "
                   f"domain ({math.degrees(MAX_SWEEP):.0f}°)")
        flag_range(ctx, "dihedral", geo.dihedral, None, MAX_DIHEDRAL,
                   f"dihedral {math.degrees(geo.dihedral):.1f}° exceeds the planar-beam domain "
                   f"({math.degrees(MAX_DIHEDRAL):.0f}°)")

        up = ctx.input("span_load")
        try:
            if getattr(up, "wing", box["wing"]) != box["wing"]:
                raise ValueError(f"span_load is for wing {up.wing!r}, box is on {box['wing']!r}")  # type: ignore[attr-defined]
            shape = SpanLoadShape(
                np.asarray(up.y), np.asarray(up.cl_c), np.asarray(up.CL),  # type: ignore[attr-defined]
                np.asarray(up.dynamic_pressure), float(up.reference_area),  # type: ignore[attr-defined]
                str(getattr(up, "solver", "")),
            )
        except AttributeError as e:
            raise ValueError(f"upstream span_load output lacks a required field: {e}") from e

        # --- load cases from requirements ---
        reqs = ctx.read("/requirements") or {}
        lp, ln, src = _req_load_factors(reqs, "limit_load_factor")
        up_, un_, src_u = _req_load_factors(reqs, "ultimate_load_factor")
        if lp is None:
            raise ValueError("requirements need a limit_load_factor with comparator '>='")
        if ln is None:
            ctx.warn("no negative limit_load_factor requirement: negative cases not analysed")
        sources = src + src_u
        if up_ is None:
            up_ = st.factor_of_safety * lp
            sources.append(f"ultimate +: {st.factor_of_safety:g} × limit (14 CFR 25.303)")
        if un_ is None and ln is not None:
            un_ = st.factor_of_safety * ln
            sources.append(f"ultimate -: {st.factor_of_safety:g} × limit (14 CFR 25.303)")
        for name, u, lim in (("+", up_, lp), ("-", un_, ln)):
            if u is not None and lim is not None and abs(u) < abs(lim):
                raise ValueError(f"ultimate load factor {name} smaller than the limit one")
        if st.equivalent_airspeed is not None:
            q_case = 0.5 * isa(0.0).density * st.equivalent_airspeed**2
        else:
            qs = shape.dynamic_pressure
            if np.ptp(qs) > 1e-9 * float(np.max(qs)):
                raise ValueError("span-load conditions have different dynamic pressures: set "
                                 "equivalent_airspeed")
            q_case = float(qs[0])
            ctx.warn("load-case dynamic pressure taken from the span-load conditions "
                     f"({q_case:.6g} Pa); set equivalent_airspeed for the design speed")
        cases = [LoadCase("limit_positive", "limit", lp, q_case)]
        if ln is not None:
            cases.append(LoadCase("limit_negative", "limit", ln, q_case))
        cases.append(LoadCase("ultimate_positive", "ultimate", up_, q_case))
        if un_ is not None:
            cases.append(LoadCase("ultimate_negative", "ultimate", un_, q_case))

        mass = st.design_mass if st.design_mass is not None else ctx.read("/mass/max_takeoff_mass")
        if mass is None:
            raise ValueError("no design_mass setting and no /mass/max_takeoff_mass")

        pms = [PointMass(p.y, p.mass, p.x, p.name) for p in st.point_masses]
        items = ctx.read("/mass/items") or {}
        for iid in st.mass_items:
            if iid not in items:
                raise ValueError(f"unknown mass item {iid!r}")
            it = items[iid]
            y_it = float(it["cg"][1])
            if y_it < 0.0:
                # Issue #86: the box is the right (starboard, y >= 0) half under symmetric
                # loading, so the mirror image of every item it carries is already implied on
                # the left half. Mirroring a y < 0 item with |y| (as before) made a box listed
                # with both engines carry both: twice the inertia relief, which unloads the
                # box (unconservative). List the starboard item instead.
                raise ValueError(
                    f"mass item {iid!r} is at y = {y_it:g} m (left half): the wing box is the "
                    "right half (y >= 0) under symmetric loading and already implies the "
                    "mirror image of each item it carries; list the starboard (y >= 0) item")
            m_it = float(it["mass"])
            if y_it == 0.0:
                # An item on the plane of symmetry is one item, not a mirrored pair: half of
                # its mass belongs to each half wing, so the right-half box carries half of it
                # (the full mass, mirrored, would double its inertia relief: unconservative).
                m_it *= 0.5
                ctx.warn(f"mass item {iid!r} is on the centreline (y = 0): the half-wing box "
                         f"carries half of its mass ({m_it:g} kg)")
            pms.append(PointMass(y_it, m_it, float(it["cg"][0]), iid))
        dms = [DistributedMass(d.y_start, d.y_end, d.mass_per_span, d.x, d.name)
               for d in st.distributed_masses]
        if not shape.decomposition()[2]:
            ctx.warn("span loading has one C_L only: loading scaled in proportion (basic "
                     "loading from twist/camber not separated)")

        def run_at(n_el: int, bisect: bool) -> WingBoxResult:
            return size_wing_box(
                geo, mat, shape, cases, float(mass),
                t_cover_min=float(box["skin_thickness"]),
                t_web_min=float(box["spar_web_thickness"]),
                cap_area_min=st.cap_area_min,
                n_elements=n_el,
                lift_chord_fraction=st.lift_chord_fraction,
                cm_ac=st.cm_ac,
                point_masses=pms,
                distributed_masses=dms,
                box_mass_relief=st.box_mass_relief,
                bisect_elements=bisect,
            )

        # Issue #86: the reported mesh is the coarse mesh (m uniform elements plus every load
        # breakpoint) with every element bisected, so the convergence check compares two meshes
        # whose element lengths differ by exactly 2. Halving the uniform count alone was not a
        # halving: the breakpoint nodes stay in both meshes (true error up to ×2.3 the
        # estimate on 31 off-grid strips).
        m_half = -(-st.n_elements // 2)
        r = run_at(m_half, True)
        coarse = run_at(m_half, False) if st.convergence_check else None

        cl_lo, cl_hi = float(np.min(shape.CL)), float(np.max(shape.CL))
        for c in r.cases:
            flag_range(ctx, f"CL@{c.case.name}", c.CL, cl_lo, cl_hi,
                                 f"{c.case.name}: C_L {c.CL:.3f} outside the span-load sweep "
                                 f"[{cl_lo:.3f}, {cl_hi:.3f}] (loading extrapolated linearly)")
        flag_range(ctx, "t_over_h", r.max_t_over_h, None, MAX_T_OVER_H,
                             f"wall thickness/box depth {r.max_t_over_h:.3f} > {MAX_T_OVER_H}: "
                             "thin-walled theory outside its domain")
        # any domain flag of this node (sweep, dihedral, C_L extrapolation, wall ratio) makes
        # every estimate outside_domain (flagged unvalidated/outside domain)
        validity: Validity = "outside_domain" if ctx.validity else "unvalidated"
        basis = ("preliminary model: thin-walled single cell, Euler–Bernoulli bending, "
                 "St Venant/Bredt torsion, no buckling; model-form error unquantified")
        method = (f"|value(n={2 * m_half}) − value(n={m_half})| (every beam element halved: "
                  f"{len(r.y_mid)} vs {len(coarse.y_mid)} elements; first-order Richardson "
                  "estimate, indicative)") if coarse else ""

        def err(get: Any) -> float | None:
            return None if coarse is None else abs(get(r) - get(coarse))

        out_cases = []
        for i, c in enumerate(r.cases):
            b = c.beam
            out_cases.append(
                WingBoxCase(
                    name=c.case.name,
                    kind=c.case.kind,
                    load_factor=c.case.load_factor,
                    CL=c.CL,
                    dynamic_pressure=c.case.dynamic_pressure,
                    lift_half_wing=c.lift_half,
                    relief_half_wing=c.relief_half,
                    root_shear=float(b.shear[0]),
                    root_bending_moment=float(b.moment[0]),
                    root_torque_sc=float(c.torque_sc[0]),
                    tip_deflection=estimate(
                        "m", float(b.deflection[-1]),
                        numerical_error=err(lambda x, i=i: float(x.cases[i].beam.deflection[-1])),
                        method=method, basis=basis, validity=validity,
                        notes=[f"shear deflection {b.shear_deflection[-1]:.6g} m reported separately"],
                    ),
                    tip_shear_deflection=float(b.shear_deflection[-1]),
                    tip_twist=estimate(
                        "rad", float(b.twist[-1]),
                        numerical_error=err(lambda x, i=i: float(x.cases[i].beam.twist[-1])),
                        method=method, basis=basis, validity=validity,
                    ),
                    min_margin_direct=c.min_margin_normal,
                    min_margin_shear=c.min_margin_shear,
                    shear=b.shear.tolist(),
                    bending_moment=b.moment.tolist(),
                    torque_sc=c.torque_sc.tolist(),
                    deflection=b.deflection.tolist(),
                    twist=b.twist.tolist(),
                )
            )
        return WingBoxOutput(
            wing_box=box_id,
            wing=box["wing"],
            material=box["material"],
            y=r.y_nodes.tolist(),
            y_element=r.y_mid.tolist(),
            t_cover=r.t_cover.tolist(),
            t_web=r.t_web.tolist(),
            cap_area=r.cap_area.tolist(),
            ei=r.ei.tolist(),
            gj=r.gj.tolist(),
            shear_centre_x=r.x_sc.tolist(),
            mass_per_span=r.mass_per_span.tolist(),
            box_mass_half_wing=estimate(
                "kg", r.box_mass_half, numerical_error=err(lambda x: x.box_mass_half),
                method=method, basis=basis, validity=validity,
                notes=["box material only (covers, webs, caps); no ribs, fasteners or "
                       "secondary structure"],
            ),
            torque_reference_x=r.x_ref,
            cases=out_cases,
            n_elements=len(r.y_mid),
            relief_iterations=r.relief_iterations,
            basic_loading_included=r.linear_decomposition,
            load_case_sources=sources,
        )

