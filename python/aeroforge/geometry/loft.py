"""Lofting of the canonical aircraft model into a triangle :class:`~aeroforge.geometry.mesh.Mesh`.

Conventions (structural frame, metres; see ``docs/modules/geometry.md`` for figures):

Lifting surfaces
    Between model sections chord, leading-edge (LE) point, twist and the airfoil ordinates are
    interpolated **linearly** in the y–z arc-length coordinate η (``aeroforge.model.section_eta``),
    as in the canonical model. Each panel (between two model sections) is lofted in its own
    frame: every section lies in the plane spanned by the structural x axis and the section
    "up" vector ``û₀ = σ (x̂ × ŝ)``, where ``ŝ`` is the panel's y–z direction (root → tip) and
    ``σ = ±1`` is fixed per surface so that the up vector does not depend on the sign of the
    span direction: ``σ = sign(ŝ_y)`` of the first panel that is not vertical
    (``|ŝ_y| > 1e-12``), so ``û₀`` has a positive z component there (dihedral, anhedral and
    canted panels, toward +y or −y, including the mirror image of any starboard surface); for
    a surface whose panels are all vertical ``σ = sign(ŝ_z)``, which gives ``û₀ = −ŷ``
    (airfoil upper surface faces port) for fins pointing up or down. ``σ`` is constant along
    the surface, so a surface that folds past the vertical keeps a continuous section
    orientation. Twist θ rotates the section about ``σŝ`` through the LE, positive LE up
    (toward ``û₀``): chord direction ``ĉ = cos θ x̂ − sin θ û₀``, up
    ``û = sin θ x̂ + cos θ û₀``. A section point ``(X, Y)`` (chord units) maps to
    ``r = r_LE + c (X ĉ + Y û)``.
    **Joints (mitre trim).** At an interior section (kink) the two panels are joined in the
    mitre plane through the section LE whose normal is the bisector of the two panels' y–z
    directions; at the root of a symmetric surface whose root LE lies on ``y = 0`` (and whose
    first panel runs toward +y) the joint plane is ``y = 0``. Each chordwise point's spanwise
    curve is cut where it crosses the plane (Newton's method on the exact loft formula):
    points on the inside of the bend are cut back, points on the outside are extended, so the
    panels meet without overlap and the surface is continuous and piecewise smooth, with the
    joints always loft stations. For panels whose sections do not change along the span this
    is the exact mitre of the two prisms (section stretched by ``1/cos(κ/2)`` along û₀ of the
    bisector, κ the turn between the panels). Otherwise the two cuts differ slightly
    (different sweep or taper), and a planar step face in the mitre plane closes the gap.
    The LE/TE/hinge lines carry, at a joint, that mitre section ``M``. A trim of more than
    half a panel is warned (``mitre_fold_risk``), and the numerical error is then
    unquantified. Earlier versions put the joint section in the bisector plane unstretched
    while the neighbouring stations used the panel frames, so the loft did not converge under
    spanwise refinement at kinks (verification RC3).
    Symmetric surfaces are mirrored about ``y = 0``; if the root LE lies on ``y = 0`` both
    halves form one closed shell, otherwise two shells with root caps.

Control surfaces
    The hinge station ``x/c = 1 − chord_fraction`` and the spanwise limits ``eta_start``,
    ``eta_end`` are inserted as mesh lines, and skin triangles aft of the hinge within the
    limits (plus the trailing-edge base) are labelled as a separate component whose
    ``parent`` is the wing. Hinge lines run through the midpoint of the upper and lower
    surface points at the hinge station.

Bodies
    Stations are lofted linearly in centre, width and height; the cross-section is
    ``(y, z) = centre + (w/2·U(φ), h/2·V(φ))`` with ``φ_k = 2πk/K`` and
    ``U, V = cos φ, sin φ`` (ellipse), ``sgn(cos φ)|cos φ|^{2/n}, sgn(sin φ)|sin φ|^{2/n}``
    (superellipse) or ``(cos φ, sin φ)/max(|cos φ|, |sin φ|)`` (rectangle, corners at
    ``φ = π/4 + jπ/2`` require ``K ≡ 0 mod 8``). Zero-size stations collapse to apex points.
    A body none of whose segments encloses volume (each segment has zero width at both ends
    or zero height at both ends) becomes an empty, open component tagged ``degenerate``
    with a mesh warning (never watertight). The test is per segment: a segment from a
    vertical knife edge to a horizontal one has zero-area end stations but encloses volume.

Rotors
    With blade ``stations`` and an airfoil, each blade is lofted like a wing along the radial
    direction ``ê_r`` with the pitch axis at the quarter chord (an AeroForge assumption — the
    model does not store a pitch-axis location); chord direction at zero pitch is opposite to
    the blade's motion, and positive pitch moves the LE toward ``+spin_axis``. Blade 0 lies
    along the projection of ``+z`` on the disk plane (``+x`` for rotors with
    ``|spin_axis·z| ≥ 0.9``, i.e. ψ = 0 over the tail). Otherwise the rotor is represented by
    a **flagged** disk (``representation = "disk"``, not closed, excluded from volumes).
    Tilting rotors are drawn at tilt angle 0.

Landing gear
    Contact points become :class:`~aeroforge.geometry.mesh.Marker` objects (no triangles).
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Callable
from typing import Annotated, Any

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, model_validator

from aeroforge.geometry.airfoil import (
    AirfoilSection,
    cosine_stations,
    naca,
    sample_coordinates,
)
from aeroforge.geometry.mesh import Component, Marker, Mesh, MeshBuilder, Polyline, SectionSet
from aeroforge.model import (
    Aircraft,
    Airfoil,
    Body,
    BodyStation,
    Geometry,
    Rotor,
    Wing,
    WingSection,
    section_eta,
)

__all__ = [
    "ROTOR_PITCH_AXIS_ASSUMPTION",
    "MeshSettings",
    "build_geometry_mesh",
    "build_mesh",
    "loft_body",
    "loft_rotor",
    "loft_wing",
    "make_airfoil_resolver",
]

_Count = Annotated[int, Field(json_schema_extra={"unit": "1"})]
_WELD = 1e-9  # m; vertices closer than this (per axis, after rounding) are merged


#: Structured record of the rotor-blade pitch-axis assumption (the canonical model stores no
#: pitch-axis location). Carried in ``Component.tags["assumptions"]`` of lofted rotor blades,
#: the ``geometry.mesh`` node results and the glTF node ``extras``.
ROTOR_PITCH_AXIS_ASSUMPTION: dict[str, Any] = {
    "id": "geometry.rotor.pitch_axis_quarter_chord",
    "parameter": "pitch_axis_x_over_c",
    "value": 0.25,
    "unit": "1",
    "statement": "rotor blade sections are pitched (twisted) about the quarter-chord point, "
    "which lies on the radial line through the hub; the canonical model stores no pitch-axis "
    "location (AeroForge assumption)",
}


class MeshSettings(BaseModel):
    """Mesh resolution settings (all counts dimensionless)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    airfoil_intervals: Annotated[_Count, Field(ge=4, le=400)] = 40
    """Cosine-spaced chordwise intervals per airfoil surface (hinge stations are added)."""
    spanwise_subdivisions: Annotated[_Count, Field(ge=1, le=200)] = 4
    """Loft stations per wing panel (control-surface limits are added)."""
    body_segments: Annotated[_Count, Field(ge=8, le=1024)] = 32
    """Points around a body cross-section; must be a multiple of 8."""
    body_subdivisions: Annotated[_Count, Field(ge=1, le=200)] = 1
    """Loft rings per body segment between stations."""
    blade_subdivisions: Annotated[_Count, Field(ge=1, le=200)] = 2
    """Loft stations per blade interval between rotor stations."""
    disk_segments: Annotated[_Count, Field(ge=8, le=1024)] = 48
    closed_trailing_edge: bool = False
    """Use the (non-NACA) linear-ramp closed TE for NACA airfoils."""

    @model_validator(mode="after")
    def _check(self) -> MeshSettings:
        if self.body_segments % 8:
            raise ValueError("body_segments must be a multiple of 8 (rectangle corners)")
        return self


# ----------------------------------------------------------------------------------------
# helpers
# ----------------------------------------------------------------------------------------
def _unit(v: np.ndarray) -> np.ndarray:
    n = float(np.linalg.norm(v))
    if n == 0.0:
        raise ValueError("zero-length direction")
    return v / n


def _weld(v: np.ndarray, tri: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Merge coincident vertices (within ``_WELD``) and drop triangles with repeated indices."""
    key = np.round(v / _WELD).astype(np.int64)
    _, first, inv = np.unique(key, axis=0, return_index=True, return_inverse=True)
    inv = inv.reshape(-1)
    order = np.argsort(first)
    remap = np.empty_like(order)
    remap[order] = np.arange(len(order))
    nv = v[first[order]]
    t = remap[inv[tri]]
    ok = (t[:, 0] != t[:, 1]) & (t[:, 1] != t[:, 2]) & (t[:, 0] != t[:, 2])
    return nv, t, ok


def _ring_quads(n_rings: int, r: int, flip: np.ndarray | bool = False) -> np.ndarray:
    """Triangles joining consecutive rings of ``r`` points (cyclic). Shape (2·(n−1)·r, 3).

    Quad ``(a, b, c, d)`` = ``(ring j, k)``, ``(j, k+1)``, ``(j+1, k+1)``, ``(j+1, k)`` is split
    along ``a–c``, or along ``b–d`` for rows where ``flip`` is true (used on mirrored halves so
    the triangulation itself is mirror-symmetric).
    """
    j = np.arange(n_rings - 1)[:, None]
    k = np.arange(r)[None, :]
    a = j * r + k
    b = j * r + (k + 1) % r
    c = (j + 1) * r + (k + 1) % r
    d = (j + 1) * r + k
    fl = np.broadcast_to(np.asarray(flip, bool).reshape(-1, 1), a.shape)
    t1 = np.where(fl[..., None], np.stack([a, b, d], -1), np.stack([a, b, c], -1))
    t2 = np.where(fl[..., None], np.stack([b, c, d], -1), np.stack([a, c, d], -1))
    return np.stack([t1.reshape(-1, 3), t2.reshape(-1, 3)], axis=1).reshape(-1, 3)


def _orient_outward(v: np.ndarray, tri: np.ndarray) -> np.ndarray:
    """Flip all triangles if the signed volume of the (closed) shell is negative."""
    p = v[tri] - v[tri].reshape(-1, 3).mean(axis=0)
    vol = np.sum(np.einsum("ij,ij->i", p[:, 0], np.cross(p[:, 1], p[:, 2])))
    return tri[:, ::-1].copy() if vol < 0 else tri


class _Shell:
    """Vertices + labelled triangles of one closed shell before welding."""

    def __init__(self) -> None:
        self.v: list[np.ndarray] = []
        self.t: list[np.ndarray] = []
        self.label: list[np.ndarray] = []
        self.cap: list[np.ndarray] = []
        self.n = 0

    def add_v(self, v: np.ndarray) -> int:
        off = self.n
        self.v.append(np.asarray(v, float).reshape(-1, 3))
        self.n += len(self.v[-1])
        return off

    def add_t(self, t: np.ndarray, label: np.ndarray | int, cap: bool = False) -> None:
        t = np.asarray(t, np.int64).reshape(-1, 3)
        self.t.append(t)
        self.label.append(np.broadcast_to(np.asarray(label, np.int64), (len(t),)).copy())
        self.cap.append(np.full(len(t), cap))

    def emit(self, mb: MeshBuilder, comp_ids: list[int]) -> None:
        """Weld, drop degenerate (and zero-area cap) triangles, orient outward, append."""
        v = np.vstack(self.v)
        t = np.vstack(self.t)
        lab = np.concatenate(self.label)
        cap = np.concatenate(self.cap)
        v, t, ok = _weld(v, t)
        p = v[t]
        area2 = np.linalg.norm(np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]), axis=1)
        scale = float(np.ptp(v, axis=0).max()) or 1.0
        ok &= ~(cap & (area2 <= (1e-12 * scale) ** 2))
        t, lab = t[ok], lab[ok]
        used, inv = np.unique(t, return_inverse=True)
        v, t = v[used], inv.reshape(-1, 3)
        t = _orient_outward(v, t)
        off = mb.add_vertices(v)
        for li, cid in enumerate(comp_ids):
            sel = lab == li
            if np.any(sel):
                mb.add_triangles(t[sel] + off, cid)


# ----------------------------------------------------------------------------------------
# airfoil resolution
# ----------------------------------------------------------------------------------------
AirfoilResolver = Callable[[str, np.ndarray], AirfoilSection]


def make_airfoil_resolver(
    airfoils: dict[str, Airfoil], closed_te: bool = False, warnings: list[str] | None = None
) -> AirfoilResolver:
    """Return ``f(airfoil_id, stations) -> AirfoilSection`` (cached) for the model library."""
    cache: dict[tuple[str, bytes], AirfoilSection] = {}

    def resolve(aid: str, stations: np.ndarray) -> AirfoilSection:
        k = (aid, stations.tobytes())
        if k not in cache:
            if aid not in airfoils:
                raise KeyError(f"airfoil {aid!r} not in the airfoil library")
            af = airfoils[aid]
            if af.naca is not None:
                sec = naca(af.naca, stations, closed_te=closed_te)
            else:
                sec = sample_coordinates(np.asarray(af.coordinates), stations, name=aid)
                if warnings is not None:
                    warnings.extend(f"airfoil {aid}: {w}" for w in sec.warnings)
            cache[k] = sec
        return cache[k]

    return resolve


# ----------------------------------------------------------------------------------------
# lifting surfaces
# ----------------------------------------------------------------------------------------
_VERTICAL_TOL = 1e-12  # |ŝ_y| at or below this counts as a vertical panel


def _up_sign(panel_dirs: list[np.ndarray]) -> float:
    """``σ`` of the section up vector ``û₀ = σ (x̂ × ŝ)`` for one surface (module docstring).

    The sign of ``ŝ_y`` of the first non-vertical panel (so that ``û₀ · ẑ > 0`` there, for
    surfaces defined toward +y or −y alike); for all-vertical surfaces the sign of ``ŝ_z``
    (so that ``û₀ = −ŷ``).
    """
    for d in panel_dirs:
        if abs(d[1]) > _VERTICAL_TOL:
            return 1.0 if d[1] > 0.0 else -1.0
    return 1.0 if panel_dirs[0][2] > 0.0 else -1.0


def _section_frame(
    s_hat: np.ndarray, twist: float, sigma: float = 1.0
) -> tuple[np.ndarray, np.ndarray]:
    """Chord direction ``ĉ`` and up ``û`` of a section (positive twist: LE toward ``û₀``)."""
    x = np.array([1.0, 0.0, 0.0])
    u0 = sigma * np.cross(x, s_hat)
    c, s = math.cos(twist), math.sin(twist)
    return c * x - s * u0, s * x + c * u0


def _ring(
    le: np.ndarray, chord: float, chat: np.ndarray, uhat: np.ndarray, up: np.ndarray, lo: np.ndarray
) -> np.ndarray:
    """Selig-ordered ring (upper TE → LE → lower TE), 2n+1 points, in 3-D."""
    pts2 = np.vstack([up[::-1], lo[1:]])
    return le + chord * (pts2[:, :1] * chat + pts2[:, 1:2] * uhat)


def _cap_triangles(n: int, first: bool) -> np.ndarray:
    """Strip triangulation of a section ring (positions: upper i at n−i, lower i at n+i)."""
    tris = []
    for i in range(n):
        ui, ui1 = n - i, n - i - 1
        li, li1 = n + i, n + i + 1
        if i == 0:
            tris.append((ui, ui1, li1))
        else:
            tris.append((ui, ui1, li1))
            tris.append((ui, li1, li))
    t = np.array(tris, dtype=np.int64)
    # (ui → ui1) traverses ring position p → p−1, the direction the first cap needs
    return t if first else t[:, ::-1]


class _PanelGeometry:
    """Section rings of one wing panel as a function of the panel parameter ``u ∈ [0, 1]``.

    Chord, LE, twist and airfoil ordinates are linear in ``u``; the section frame is the
    panel's (``û₀ = σ (x̂ × ŝ)``, ``ŝ`` = the panel's y–z direction) at every ``u``.
    The formula is also evaluated (and differentiated) at the panel ends for the mitre trim.
    """

    def __init__(
        self,
        le0: np.ndarray,
        le1: np.ndarray,
        s0: WingSection,
        s1: WingSection,
        f0: AirfoilSection,
        f1: AirfoilSection,
        s_hat: np.ndarray,
        sigma: float,
    ) -> None:
        self.le0, self.le1, self.dle = le0, le1, le1 - le0
        self.c0, self.c1 = float(s0.chord), float(s1.chord)
        self.t0, self.t1 = float(s0.twist), float(s1.twist)
        self.dc, self.dt = self.c1 - self.c0, self.t1 - self.t0
        p0 = np.vstack([f0.upper[::-1], f0.lower[1:]])  # Selig ring order, chord units
        p1 = np.vstack([f1.upper[::-1], f1.lower[1:]])
        self.p0, self.p1, self.dp = p0, p1, p1 - p0
        self.s_hat, self.sigma = s_hat, sigma

    def _at(self, u: float) -> tuple[np.ndarray, float, float, np.ndarray]:
        # (1 − u)·a + u·b reproduces the end values exactly at u = 0 and u = 1
        return (
            (1 - u) * self.le0 + u * self.le1,
            (1 - u) * self.c0 + u * self.c1,
            (1 - u) * self.t0 + u * self.t1,
            (1 - u) * self.p0 + u * self.p1,
        )

    def ring(self, u: float) -> np.ndarray:
        le, ch, tw, p = self._at(u)
        chat, uhat = _section_frame(self.s_hat, tw, self.sigma)
        return le + ch * (p[:, :1] * chat + p[:, 1:2] * uhat)

    def points(self, u: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Ring points with chordwise point ``i`` at its own ``u[i]``, and ``∂/∂u`` of them."""
        w = u[:, None]
        le = (1 - w) * self.le0 + w * self.le1
        ch = (1 - w) * self.c0 + w * self.c1
        tw = (1 - w) * self.t0 + w * self.t1
        p = (1 - w) * self.p0 + w * self.p1
        x = np.array([1.0, 0.0, 0.0])
        u0 = self.sigma * np.cross(x, self.s_hat)
        chat = np.cos(tw) * x - np.sin(tw) * u0
        uhat = np.sin(tw) * x + np.cos(tw) * u0
        X, Y = p[:, :1], p[:, 1:2]
        dX, dY = self.dp[:, :1], self.dp[:, 1:2]
        r = le + ch * (X * chat + Y * uhat)
        dr = (
            self.dle
            + self.dc * (X * chat + Y * uhat)
            + ch * (dX * chat + dY * uhat)
            + ch * self.dt * (-X * uhat + Y * chat)
        )
        return r, dr


class _Trimmed:
    def __init__(self, rings: np.ndarray, max_trim: float) -> None:
        self.rings, self.max_trim = rings, max_trim


def _trim_panel_end(
    rings: np.ndarray,
    geo: _PanelGeometry,
    origin: np.ndarray,
    normal: np.ndarray,
    end: str,
) -> _Trimmed:
    """Trim one end of a panel's rings by the mitre plane ``(r − origin)·normal = 0``.

    Each chordwise point's spanwise curve (generator, ``u ↦ geo.points``) is cut where it
    crosses the plane; the crossing is found by Newton's method on ``u`` from the panel end,
    so it lies on the panel surface (extended beyond the end for points outside the bend).
    The end ring is replaced by the crossings, and interior points beyond the plane are moved
    to their crossing. Points outside the bend are extended to the plane and points inside
    it are cut back, so the two panels of a kink meet in the plane without overlap.
    ``max_trim`` is the largest |Δu| between the end and a crossing.
    """
    out = rings.copy()
    k = -1 if end == "hi" else 0
    u_end = 1.0 if end == "hi" else 0.0
    R = rings.shape[1]
    _, d_end = geo.points(np.full(R, u_end))
    # orient n toward increasing u (along the panel at the LE), then outward at a "lo" end
    n = normal if float(np.dot(d_end[R // 2], normal)) >= 0.0 else -normal
    if end == "lo":
        n = -n
    u = np.full(R, u_end)
    scale = max(1.0, float(np.abs(rings).max()))
    for _ in range(30):
        r, dr = geo.points(u)
        f = (r - origin) @ n
        fp = dr @ n
        ok = np.abs(fp) > 1e-12 * max(1.0, float(np.abs(dr).max()))
        step = np.where(ok, f / np.where(ok, fp, 1.0), 0.0)
        u = u - step
        if float(np.max(np.abs(f))) <= 1e-15 * scale and float(np.max(np.abs(step))) <= 1e-15:
            break
    cross, _ = geo.points(u)
    beyond = ((rings - origin) @ n) > 0.0  # (m, R): beyond the plane, outside the panel
    beyond[k] = True
    out[beyond] = np.broadcast_to(cross, rings.shape)[beyond]
    return _Trimmed(out, float(np.max(np.abs(u - u_end))) if R else 0.0)


def loft_wing(
    wid: str,
    wing: Wing,
    resolve: AirfoilResolver,
    settings: MeshSettings,
    mb: MeshBuilder,
    source: str | None = None,
) -> None:
    """Add the closed shell(s) of one lifting surface and its control-surface patches."""
    source = source or f"/geometry/wings/{wid}"
    secs = wing.sections
    eta = np.array(section_eta(wing))
    hinges = sorted({1.0 - cs.chord_fraction for cs in wing.control_surfaces.values()})
    stations = cosine_stations(settings.airfoil_intervals, [h for h in hinges if 0.0 < h < 1.0])
    n = len(stations) - 1
    st_index = {h: int(np.argmin(np.abs(stations - h))) for h in hinges}
    foils = [resolve(s.airfoil, stations) for s in secs]

    les = np.array([s.leading_edge for s in secs], dtype=float)
    dirs = []
    for a, b in itertools.pairwise(les):
        d = np.array([0.0, b[1] - a[1], b[2] - a[2]])
        dirs.append(_unit(d))
    sigma = _up_sign(dirs)
    root_on_plane = wing.symmetric and abs(les[0][1]) <= _WELD and dirs[0][1] > 0.0
    x_hat = np.array([1.0, 0.0, 0.0])

    # spanwise loft stations (η) of each panel, including control-surface limits. Every
    # panel is lofted in its own frame (ŝ = its y–z direction) at all of its stations; the
    # ends at a joint (interior section, or the root of a symmetric surface on y = 0) are
    # then trimmed by the joint's mitre plane (_trim_panel_end).
    breaks = {float(e) for cs in wing.control_surfaces.values() for e in (cs.eta_start, cs.eta_end)}
    P = len(secs) - 1
    pan_eta: list[list[float]] = []
    pan_rings: list[np.ndarray] = []
    pan_geo: list[_PanelGeometry] = []
    for i in range(P):
        e0, e1 = eta[i], eta[i + 1]
        es = set(np.linspace(e0, e1, settings.spanwise_subdivisions + 1).tolist())
        es |= {e for e in breaks if e0 < e < e1}
        es_sorted: list[float] = []
        for e in sorted(es):
            if es_sorted and abs(e - es_sorted[-1]) <= 1e-12:
                continue
            es_sorted.append(e)
        es_sorted[0], es_sorted[-1] = float(e0), float(e1)
        geo = _PanelGeometry(
            les[i], les[i + 1], secs[i], secs[i + 1], foils[i], foils[i + 1], dirs[i], sigma
        )
        pan_eta.append(es_sorted)
        pan_rings.append(np.array([geo.ring((e - e0) / (e1 - e0)) for e in es_sorted]))
        pan_geo.append(geo)

    pan_nominal = [r.copy() for r in pan_rings]
    # joints: mitre plane through the section LE, normal to the bisector of the adjacent
    # panels' y–z directions (ŷ at the root of a symmetric surface on y = 0)
    joint_m: dict[int, np.ndarray] = {}
    fold_risk: list[int] = []
    for k in range(P + 1):
        if 0 < k < P:
            nb = _unit(dirs[k - 1] + dirs[k])
            lo_side: tuple[int, str] | None = (k - 1, "hi")
            hi_side = (k, "lo")
        elif k == 0 and root_on_plane:
            nb = np.array([0.0, 1.0, 0.0])
            lo_side = None
            hi_side = (0, "lo")
        else:
            continue
        # mitre section M (line points only): the section in the mitre plane. Offsets along û₀
        # of the adjacent panel's end section are stretched by 1/cos(κ/2) and laid along û₀
        # of the bisector (κ: turn between the panels; at a symmetric root κ/2 = dihedral).
        # For panels whose sections do not change along the span, M = C₁ = C₂.
        pi_ref = k - 1 if k > 0 else 0
        nom = pan_nominal[pi_ref][-1 if k > 0 else 0]
        u_in = sigma * np.cross(x_hat, dirs[pi_ref])
        u_b = sigma * np.cross(x_hat, nb)
        rel = nom - les[k]
        joint_m[k] = (
            les[k]
            + np.outer(rel @ x_hat, x_hat)
            + np.outer((rel @ u_in) / float(np.dot(dirs[pi_ref], nb)), u_b)
        )
        for side in (lo_side, hi_side):
            if side is None:
                continue
            pi, end = side
            trimmed = _trim_panel_end(
                pan_rings[pi],
                pan_geo[pi],
                les[k],
                nb,
                end,
            )
            pan_rings[pi] = trimmed.rings
            if trimmed.max_trim > 0.5:
                fold_risk.append(k)
                mb.warnings.append(
                    f"{wid}: the mitre at section {k} trims a panel by {trimmed.max_trim:.2f} of "
                    "its length (thick section, short panel or sharp kink); the surface may fold"
                )

    # assemble the half-surface ring sequence: panel 0, panel 1, … A joint contributes two
    # rings at its η, the crossings C₁ (end of the inboard panel) and C₂ (start of the
    # outboard one), both in the mitre plane; where they differ (different sweep or taper of
    # the two panels) the C₁ → C₂ quads form the planar step face between the panels.
    ring_list: list[np.ndarray] = []
    ring_eta: list[float] = []
    ring_side: list[int] = []  # −1: inboard end of a joint, +1: outboard end, 0: other
    # line points (LE, TE, hinge midpoints): the mesh ring at every plain station, and the
    # mitre section M at joints (the section's own definition; its TE and hinge points lie
    # in the mitre plane, within the panel's sweep × trim length of the mesh's C points)
    line_rings: list[np.ndarray] = []
    line_eta: list[float] = []
    for i in range(P):
        m = len(pan_eta[i])
        for j in range(m):
            ring_list.append(pan_rings[i][j])
            ring_eta.append(pan_eta[i][j])
            inb = j == m - 1 and i < P - 1
            outb = j == 0 and i > 0
            ring_side.append(-1 if inb else (1 if outb else 0))
            if j == 0 and (i > 0 or 0 in joint_m):
                line_rings.append(joint_m[i])
                line_eta.append(pan_eta[i][0])
            elif not inb:
                line_rings.append(pan_rings[i][j])
                line_eta.append(pan_eta[i][j])
    rings = np.array(ring_list)  # (S, R, 3)
    S, R = rings.shape[:2]
    etas = np.array(ring_eta)
    st_le = [r[n] for r in line_rings]
    st_te = [0.5 * (r[0] + r[-1]) for r in line_rings]
    st_hinge = [
        {h: 0.5 * (r[n - jj] + r[n + jj]) for h, jj in st_index.items()} for r in line_rings
    ]

    # component ids
    wcomp = mb.add_component(
        Component(
            wid,
            "lifting_surface",
            source,
            tags={"role": wing.role, "symmetric": wing.symmetric}
            | ({"mitre_fold_risk": sorted(set(fold_risk))} if fold_risk else {}),
        )
    )
    sides = ["starboard", "port"] if wing.symmetric else ["single"]
    cs_comp: dict[tuple[str, str], int] = {}
    for cid, cs in wing.control_surfaces.items():
        for side in sides:
            name = f"{wid}.{cid}" + ("" if side == "single" else f".{side}")
            cs_comp[(cid, side)] = mb.add_component(
                Component(
                    name,
                    "control_surface",
                    f"{source}/control_surfaces/{cid}",
                    parent=wid,
                    tags={
                        "kind": cs.kind,
                        "side": side,
                        "hinge_x_over_c": 1.0 - cs.chord_fraction,
                        "eta_start": cs.eta_start,
                        "eta_end": cs.eta_end,
                        "mirror": cs.mirror,
                    },
                )
            )

    # quad labels (half-surface): 0 = skin, 1 + index = control surface
    pos = np.arange(R)
    st_of_pos = np.where(pos <= n, n - pos, pos - n)  # chordwise station index per position
    edge_min_x = np.minimum(stations[st_of_pos], stations[st_of_pos[(pos + 1) % R]])
    cs_list = list(wing.control_surfaces.items())
    lab = np.zeros((S - 1, R), dtype=np.int64)
    eps = 1e-12
    side_lo = np.array(ring_side[:-1])
    side_hi = np.array(ring_side[1:])
    for ci, (cid, cs) in enumerate(cs_list):
        hx = 1.0 - cs.chord_fraction
        span_ok = (etas[:-1] >= cs.eta_start - eps) & (etas[1:] <= cs.eta_end + eps)
        # the zero-length joint quads (C₁ → C₂, the step face in the mitre plane) belong to
        # the control surface only if it extends on both sides of the kink
        zero = np.abs(etas[1:] - etas[:-1]) <= eps
        inboard = zero & (side_lo == -1)
        outboard = zero & (side_hi == 1)
        span_ok &= ~(inboard & ~(cs.eta_start < etas[:-1] - eps))
        span_ok &= ~(outboard & ~(cs.eta_end > etas[1:] + eps))
        chord_ok = edge_min_x >= hx - 1e-12
        sel = span_ok[:, None] & chord_ok[None, :]
        overlap = sel & (lab != 0)
        if np.any(overlap):
            mb.warnings.append(f"{wid}: control surface {cid} overlaps another; kept the first")
        lab[sel & (lab == 0)] = ci + 1
    lab_tri = np.repeat(lab.reshape(-1), 2)

    # hinge lines and LE/TE lines (starboard / single side)
    def add_lines(mirror: bool) -> None:
        f = np.array([1.0, -1.0, 1.0]) if mirror else np.ones(3)
        side = "port" if mirror else ("starboard" if wing.symmetric else "single")
        sfx = "" if side == "single" else f".{side}"
        for cid, cs in cs_list:
            hx = 1.0 - cs.chord_fraction
            js = [j for j, e in enumerate(line_eta) if cs.eta_start - eps <= e <= cs.eta_end + eps]
            pts = np.array([st_hinge[j][hx] for j in js]) * f
            mb.lines.append(
                Polyline(
                    f"{wid}.{cid}{sfx}.hinge",
                    "hinge_line",
                    pts,
                    f"{wid}.{cid}{sfx}",
                    f"{source}/control_surfaces/{cid}",
                )
            )
        mb.lines.append(
            Polyline(f"{wid}{sfx}.leading_edge", "leading_edge", np.array(st_le) * f, wid, source)
        )
        mb.lines.append(
            Polyline(f"{wid}{sfx}.trailing_edge", "trailing_edge", np.array(st_te) * f, wid, source)
        )

    add_lines(False)
    if wing.symmetric:
        add_lines(True)

    comp_for_label_star = [wcomp] + [
        cs_comp[(cid, "starboard" if wing.symmetric else "single")] for cid, _ in cs_list
    ]
    comp_for_label_port = (
        [wcomp] + [cs_comp[(cid, "port")] for cid, _ in cs_list] if wing.symmetric else []
    )
    mirror = np.array([1.0, -1.0, 1.0])

    def half_shell(
        rings_: np.ndarray,
        labels: np.ndarray,
        sh: _Shell,
        nlab: int,
        caps: tuple[bool, bool],
        flip: bool = False,
    ) -> None:
        mb.sections.append(SectionSet(wid, "airfoil", rings_.copy()))
        off = sh.add_v(rings_.reshape(-1, 3))
        sh.add_t(_ring_quads(len(rings_), R, flip) + off, labels + nlab)
        if caps[0]:
            sh.add_t(_cap_triangles(n, True) + off, 0, cap=True)
        if caps[1]:
            sh.add_t(_cap_triangles(n, False) + off + (len(rings_) - 1) * R, 0, cap=True)

    if not wing.symmetric:
        sh = _Shell()
        half_shell(rings, lab_tri, sh, 0, (True, True))
        sh.emit(mb, comp_for_label_star)
    elif root_on_plane:
        # one shell: port tip → root → starboard tip; port labels offset by len(cs)+1
        port = (rings * mirror)[::-1]
        allr = np.concatenate([port, rings[1:]])
        nl = len(cs_list) + 1
        port_lab = np.where(lab[::-1] == 0, 0, lab[::-1] + nl - 1)  # port labels after starboard
        labs = np.concatenate([port_lab, lab]).reshape(-1)
        mb.sections.append(SectionSet(wid, "airfoil", allr.copy()))
        sh = _Shell()
        off = sh.add_v(allr.reshape(-1, 3))
        port_rows = np.arange(len(allr) - 1) < len(port) - 1
        sh.add_t(_ring_quads(len(allr), R, port_rows) + off, np.repeat(labs, 2))
        sh.add_t(_cap_triangles(n, True) + off, 0, cap=True)
        sh.add_t(_cap_triangles(n, False) + off + (len(allr) - 1) * R, 0, cap=True)
        sh.emit(mb, comp_for_label_star + comp_for_label_port[1:])
    else:
        sh = _Shell()
        half_shell(rings, lab_tri, sh, 0, (True, True))
        sh.emit(mb, comp_for_label_star)
        sh = _Shell()
        half_shell(
            (rings * mirror)[::-1],
            np.repeat(lab[::-1].reshape(-1), 2),
            sh,
            0,
            (True, True),
            flip=True,
        )
        sh.emit(mb, comp_for_label_port)


# ----------------------------------------------------------------------------------------
# bodies
# ----------------------------------------------------------------------------------------
def _shape_uv(shape: str, exponent: float | None, phi: np.ndarray) -> np.ndarray:
    c, s = np.cos(phi), np.sin(phi)
    # exact zeros at multiples of π/2 keep rings symmetric
    c[np.isclose(c, 0.0, atol=1e-15)] = 0.0
    s[np.isclose(s, 0.0, atol=1e-15)] = 0.0
    if shape == "ellipse":
        return np.column_stack([c, s])
    if shape == "superellipse":
        assert exponent is not None
        e = 2.0 / exponent
        return np.column_stack([np.sign(c) * np.abs(c) ** e, np.sign(s) * np.abs(s) ** e])
    if shape == "rectangle":
        m = np.maximum(np.abs(c), np.abs(s))
        return np.column_stack([c / m, s / m])
    raise ValueError(f"unknown body shape {shape!r}")


def _segment_degenerate(a: BodyStation, b: BodyStation) -> bool:
    """True if the body segment between stations ``a`` and ``b`` encloses no volume.

    Width and height are linear and non-negative along the segment, and the section area is
    ``w·h`` times a positive shape factor, so it vanishes identically iff ``w ≡ 0`` or
    ``h ≡ 0`` on the segment, i.e. both widths or both heights are zero.
    """
    return (a.width == 0.0 and b.width == 0.0) or (a.height == 0.0 and b.height == 0.0)


def loft_body(
    bid: str, body: Body, settings: MeshSettings, mb: MeshBuilder, source: str | None = None
) -> None:
    """Add the closed shell of one body (fuselage, nacelle, hull, envelope…)."""
    source = source or f"/geometry/bodies/{bid}"
    if all(_segment_degenerate(a, b) for a, b in itertools.pairwise(body.stations)):
        # no segment encloses volume: there is nothing to loft. Keep a flagged, empty, open
        # component (never reported watertight) instead of an empty "closed" shell. The test
        # is per segment, not per station: w and h are interpolated linearly, so a segment
        # from a vertical knife edge (w = 0) to a horizontal one (h = 0) has zero-area end
        # stations but encloses volume (∫ w·h ≠ 0).
        reason = (
            "every segment has zero width at both ends or zero height at both ends "
            "(no enclosed volume)"
        )
        mb.add_component(
            Component(
                bid,
                "body",
                source,
                closed=False,
                tags={
                    "role": body.role,
                    "shapes": sorted({s.shape for s in body.stations}),
                    "degenerate": True,
                    "reason": reason,
                },
            )
        )
        mb.warnings.append(f"body {bid}: degenerate, not lofted ({reason})")
        return
    flat = [
        i for i, (a, b) in enumerate(itertools.pairwise(body.stations)) if _segment_degenerate(a, b)
    ]
    if flat:
        mb.warnings.append(
            f"body {bid}: segment(s) {flat} enclose no volume (zero width or zero height at both "
            "ends); the lofted shell is flat there and not a closed 2-manifold, so no volume is "
            "reported"
        )
    K = settings.body_segments
    phi = 2.0 * math.pi * np.arange(K) / K
    uv = [_shape_uv(s.shape, s.exponent, phi) for s in body.stations]
    rings = []
    stn = body.stations
    for i in range(len(stn) - 1):
        a, b = stn[i], stn[i + 1]
        last = i == len(stn) - 2
        for u in np.linspace(0.0, 1.0, settings.body_subdivisions + 1)[: None if last else -1]:
            c = (1 - u) * np.array(a.center) + u * np.array(b.center)
            w = (1 - u) * a.width + u * b.width
            h = (1 - u) * a.height + u * b.height
            shp = (1 - u) * uv[i] + u * uv[i + 1]
            ring = np.column_stack(
                [np.full(K, c[0]), c[1] + 0.5 * w * shp[:, 0], c[2] + 0.5 * h * shp[:, 1]]
            )
            rings.append(ring)
    r = np.array(rings)
    comp = mb.add_component(
        Component(
            bid,
            "body",
            source,
            tags={"role": body.role, "shapes": sorted({s.shape for s in stn})},
        )
    )
    mb.sections.append(
        SectionSet(bid, "body", r.copy(), smooth=all(s.shape != "rectangle" for s in stn))
    )
    sh = _Shell()
    off = sh.add_v(r.reshape(-1, 3))
    sh.add_t(_ring_quads(len(r), K) + off, 0)
    for j, first in ((0, True), (len(r) - 1, False)):
        cidx = sh.add_v(r[j].mean(axis=0))
        k = np.arange(K)
        fan = np.column_stack([np.full(K, cidx), off + j * K + (k + 1) % K, off + j * K + k])
        sh.add_t(fan if first else fan[:, ::-1], 0, cap=True)
    sh.emit(mb, [comp])


# ----------------------------------------------------------------------------------------
# rotors
# ----------------------------------------------------------------------------------------
def _rotor_basis(rotor: Rotor) -> tuple[np.ndarray, np.ndarray, np.ndarray, float]:
    a = _unit(np.array(rotor.spin_axis, float))
    ref = np.array([1.0, 0.0, 0.0]) if abs(a[2]) >= 0.9 else np.array([0.0, 0.0, 1.0])
    e1 = _unit(ref - np.dot(ref, a) * a)
    sense = 1.0 if rotor.rotation == "right_hand" else -1.0
    e2 = sense * np.cross(a, e1)  # direction of rotation at ψ = 0 is +e2
    return a, e1, e2, sense


def loft_rotor(
    rid: str,
    rotor: Rotor,
    resolve: AirfoilResolver,
    settings: MeshSettings,
    mb: MeshBuilder,
    source: str | None = None,
) -> None:
    """Add rotor blades (closed shells) or a flagged disk, plus a hub marker."""
    source = source or f"/geometry/rotors/{rid}"
    a, e1, e2, sense = _rotor_basis(rotor)
    hub = np.array(rotor.hub, float)
    mb.markers.append(
        Marker(
            f"{rid}.hub",
            "rotor_hub",
            tuple(map(float, hub)),
            source,
            {"spin_axis": list(map(float, a)), "rotation": rotor.rotation, "radius": rotor.radius},
        )
    )
    airfoil_ids = [st.airfoil or rotor.airfoil for st in rotor.stations] if rotor.stations else []
    if rotor.stations is None or any(x is None for x in airfoil_ids):
        reason = (
            "blade geometry given only as solidity"
            if rotor.stations is None
            else "no blade airfoil given"
        )
        comp = mb.add_component(
            Component(
                rid,
                "rotor_disk",
                source,
                closed=False,
                representation="disk",
                tags={"role": rotor.role, "reason": reason, "blade_count": rotor.blade_count},
            )
        )
        K = settings.disk_segments
        ang = 2.0 * math.pi * np.arange(K) / K
        rim = hub + rotor.radius * (
            np.cos(ang)[:, None] * e1 + np.sin(ang)[:, None] * np.cross(a, e1)
        )
        off = mb.add_vertices(np.vstack([hub, rim]))
        k = np.arange(K)
        mb.add_triangles(np.column_stack([np.zeros(K, int), 1 + k, 1 + (k + 1) % K]) + off, comp)
        mb.warnings.append(f"rotor {rid}: disk representation ({reason})")
        return

    stations = cosine_stations(settings.airfoil_intervals)
    n = len(stations) - 1
    foils = [resolve(aid, stations) for aid in airfoil_ids]  # type: ignore[arg-type]
    comp = mb.add_component(
        Component(
            rid,
            "rotor_blade",
            source,
            tags={
                "role": rotor.role,
                "blade_count": rotor.blade_count,
                "pitch_axis_x_over_c": 0.25,
                "note": "pitch axis at quarter chord (AeroForge assumption)",
                "assumptions": (dict(ROTOR_PITCH_AXIS_ASSUMPTION),),
            },
        )
    )
    R = 2 * n + 1
    for kb in range(rotor.blade_count):
        psi = 2.0 * math.pi * kb / rotor.blade_count
        er = math.cos(psi) * e1 + math.sin(psi) * e2
        t_dir = sense * np.cross(a, er)  # direction of blade motion (LE side)
        rings = []
        sts = rotor.stations
        for i in range(len(sts) - 1):
            last = i == len(sts) - 2
            for u in np.linspace(0, 1, settings.blade_subdivisions + 1)[: None if last else -1]:
                r = ((1 - u) * sts[i].r + u * sts[i + 1].r) * rotor.radius
                ch = (1 - u) * sts[i].chord + u * sts[i + 1].chord
                th = (1 - u) * sts[i].twist + u * sts[i + 1].twist
                up = (1 - u) * foils[i].upper + u * foils[i + 1].upper
                lo = (1 - u) * foils[i].lower + u * foils[i + 1].lower
                chat = -math.cos(th) * t_dir - math.sin(th) * a
                uhat = -math.sin(th) * t_dir + math.cos(th) * a
                le = hub + r * er - 0.25 * ch * chat
                rings.append(_ring(le, ch, chat, uhat, up, lo))
        rr = np.array(rings)
        mb.sections.append(SectionSet(rid, "airfoil", rr.copy()))
        sh = _Shell()
        off = sh.add_v(rr.reshape(-1, 3))
        sh.add_t(_ring_quads(len(rr), R) + off, 0)
        sh.add_t(_cap_triangles(n, True) + off, 0, cap=True)
        sh.add_t(_cap_triangles(n, False) + off + (len(rr) - 1) * R, 0, cap=True)
        sh.emit(mb, [comp])


# ----------------------------------------------------------------------------------------
# whole aircraft
# ----------------------------------------------------------------------------------------
def build_mesh(aircraft: Aircraft | dict[str, Any], settings: MeshSettings | None = None) -> Mesh:
    """Loft every wing, body and rotor of ``aircraft`` and add landing-gear markers.

    Components are added in a deterministic order (wings, bodies, rotors; each sorted by id),
    so the mesh — and its :meth:`~aeroforge.geometry.mesh.Mesh.sha256` — depends only on the
    model and the settings (on a given platform's floating-point library).
    """
    ac = aircraft if isinstance(aircraft, Aircraft) else Aircraft.model_validate(aircraft)
    return build_geometry_mesh(ac.geometry, ac.airfoils, settings)


def build_geometry_mesh(
    geometry: Geometry, airfoils: dict[str, Airfoil], settings: MeshSettings | None = None
) -> Mesh:
    """:func:`build_mesh` from the ``geometry`` and ``airfoils`` sections alone."""
    settings = settings or MeshSettings()
    mb = MeshBuilder()
    resolve = make_airfoil_resolver(airfoils, settings.closed_trailing_edge, mb.warnings)
    g = geometry
    for wid in sorted(g.wings):
        loft_wing(wid, g.wings[wid], resolve, settings, mb)
    for bid in sorted(g.bodies):
        loft_body(bid, g.bodies[bid], settings, mb)
    for rid in sorted(g.rotors):
        loft_rotor(rid, g.rotors[rid], resolve, settings, mb)
    for gid in sorted(g.landing_gear):
        gc = g.landing_gear[gid]
        mb.markers.append(
            Marker(
                gid,
                "gear_contact",
                tuple(map(float, gc.position)),
                f"/geometry/landing_gear/{gid}",
                {"kind": gc.kind, "retractable": gc.retractable, "steerable": gc.steerable},
            )
        )
    return mb.build()
