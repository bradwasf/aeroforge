"""Lofting of the canonical aircraft model into a triangle :class:`~aeroforge.geometry.mesh.Mesh`.

Conventions (structural frame, metres; see ``docs/modules/geometry.md`` for figures):

Lifting surfaces
    Between model sections chord, leading-edge (LE) point, twist and the airfoil ordinates are
    interpolated **linearly** in the y–z arc-length coordinate η (``aeroforge.model.section_eta``),
    as in the canonical model. Each section lies in the plane spanned by the structural x axis
    and the section "up" vector ``û₀ = σ (x̂ × ŝ)``, where ``ŝ`` is the local spanwise direction
    (the panel's y–z direction, root → tip; the normalised bisector at a kink; ``(0, 1, 0)`` at
    the root of a symmetric surface whose root LE lies on ``y = 0``) and ``σ = ±1`` is fixed per
    surface so that the up vector does not depend on the sign of the span direction:
    ``σ = sign(ŝ_y)`` of the first panel that is not vertical (``|ŝ_y| > 1e-12``), so ``û₀``
    has a positive z component there (dihedral, anhedral and canted panels, toward +y or −y,
    including the mirror image of any starboard surface); for a surface whose panels are all
    vertical ``σ = sign(ŝ_z)``, which gives ``û₀ = −ŷ`` (airfoil upper surface faces port) for
    fins pointing up or down. ``σ`` is constant along the surface, so a surface that folds past
    the vertical keeps a continuous section orientation. Twist θ rotates the section about
    ``σŝ`` through the LE, positive LE up (toward ``û₀``): chord direction
    ``ĉ = cos θ x̂ − sin θ û₀``, up ``û = sin θ x̂ + cos θ û₀``. A section point ``(X, Y)``
    (chord units) maps to ``r = r_LE + c (X ĉ + Y û)``. Sections are not stretched at kinks
    (as in AVL).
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
    A body whose stations *all* have zero width or zero height encloses no volume: it becomes
    an empty, open component tagged ``degenerate`` with a mesh warning (never watertight).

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
from aeroforge.model import Aircraft, Airfoil, Body, Geometry, Rotor, Wing, section_eta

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
    root_on_plane = wing.symmetric and abs(les[0][1]) <= _WELD
    sec_dir = []
    for i in range(len(secs)):
        if i == 0:
            d = dirs[0]
            if root_on_plane and d[1] > 0:
                d = np.array([0.0, 1.0, 0.0])
        elif i == len(secs) - 1:
            d = dirs[-1]
        else:
            d = _unit(dirs[i - 1] + dirs[i])
        sec_dir.append(d)

    # spanwise loft stations (η) including control-surface limits
    breaks = {float(e) for cs in wing.control_surfaces.values() for e in (cs.eta_start, cs.eta_end)}
    st_eta: list[float] = []
    st_rings: list[np.ndarray] = []
    st_le: list[np.ndarray] = []
    st_te: list[np.ndarray] = []
    st_hinge: list[dict[float, np.ndarray]] = []
    for i in range(len(secs) - 1):
        e0, e1 = eta[i], eta[i + 1]
        es = set(np.linspace(e0, e1, settings.spanwise_subdivisions + 1).tolist())
        es |= {e for e in breaks if e0 < e < e1}
        for e in sorted(es):
            if st_eta and abs(e - st_eta[-1]) <= 1e-12:
                continue
            u = (e - e0) / (e1 - e0)
            if e == e0:
                d = sec_dir[i]
            elif e == e1:
                d = sec_dir[i + 1]
            else:
                d = dirs[i]
            le = (1 - u) * les[i] + u * les[i + 1]
            ch = (1 - u) * secs[i].chord + u * secs[i + 1].chord
            tw = (1 - u) * secs[i].twist + u * secs[i + 1].twist
            up = (1 - u) * foils[i].upper + u * foils[i + 1].upper
            lo = (1 - u) * foils[i].lower + u * foils[i + 1].lower
            chat, uhat = _section_frame(d, tw, sigma)
            st_eta.append(e)
            st_rings.append(_ring(le, ch, chat, uhat, up, lo))
            st_le.append(le)
            st_te.append(
                le
                + ch * (0.5 * (up[-1] + lo[-1]))[0] * chat
                + ch * (0.5 * (up[-1] + lo[-1]))[1] * uhat
            )
            st_hinge.append(
                {
                    h: le
                    + ch * (0.5 * (up[j] + lo[j]))[0] * chat
                    + ch * (0.5 * (up[j] + lo[j]))[1] * uhat
                    for h, j in st_index.items()
                }
            )
    rings = np.array(st_rings)  # (S, R, 3)
    S, R = rings.shape[:2]
    etas = np.array(st_eta)

    # component ids
    wcomp = mb.add_component(
        Component(
            wid,
            "lifting_surface",
            source,
            tags={"role": wing.role, "symmetric": wing.symmetric},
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
    for ci, (cid, cs) in enumerate(cs_list):
        hx = 1.0 - cs.chord_fraction
        span_ok = (etas[:-1] >= cs.eta_start - eps) & (etas[1:] <= cs.eta_end + eps)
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
            js = [j for j, e in enumerate(etas) if cs.eta_start - eps <= e <= cs.eta_end + eps]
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


def loft_body(
    bid: str, body: Body, settings: MeshSettings, mb: MeshBuilder, source: str | None = None
) -> None:
    """Add the closed shell of one body (fuselage, nacelle, hull, envelope…)."""
    source = source or f"/geometry/bodies/{bid}"
    if all(st.width == 0.0 or st.height == 0.0 for st in body.stations):
        # every cross-section has zero area: there is no enclosed volume to loft. Keep a
        # flagged, empty, open component (never reported watertight) instead of an empty
        # "closed" shell.
        reason = "every station has zero width or zero height (no cross-section area)"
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
