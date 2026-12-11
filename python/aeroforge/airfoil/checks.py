"""Geometric checks (design §2.5) and derived properties (design §2.6, subset) of a
normalised Selig-ordered airfoil.

All quantities are in chord units of the *normalised* frame (leading edge (0, 0), trailing-edge
midpoint (1, 0)); angles are reported in degrees (``_deg``). Properties are measured on the
arc-length cubic spline of the coordinates (:class:`~aeroforge.airfoil.normalise.LoopSpline`),
not on the polygon, so that resampling the same spline leaves them unchanged to interpolation
error (see ``docs/modules/airfoil-import.md`` for the stated tolerances).

Check thresholds marked *policy* are AeroForge choices with the rationale given, not
measurements or published limits.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from typing import Any

import numpy as np

from aeroforge.airfoil.diagnostics import Diagnostic, jsonable
from aeroforge.airfoil.normalise import LeadingEdge, LoopSpline, find_leading_edge

__all__ = [
    "CAMBER_RESOLUTION",
    "CheckSettings",
    "GeometryProperties",
    "SurfaceCurve",
    "check_geometry",
    "end_wedges",
    "geometry_properties",
    "le_radius_fit",
    "self_intersections",
    "thickness_camber",
]


@dataclass(frozen=True)
class CheckSettings:
    """Thresholds of the §2.5 checks.

    ``corner_angle_deg`` 10° follows XFOIL's ``CANG``/``CADD`` default tolerance
    (xfoil_doc.txt, GDES section). The others are *policy*:
    ``nose_x`` 0.05 c is the feat/geometry nose region where x may be non-monotonic (round
    nose sampled past x_min); ``closed_te_gap`` 1e-6 c is below the resolution of 6-decimal
    coordinate files; ``tiny_panel`` 1e-6 c and ``thin_t`` 1 % c flag the round-off risks
    xfoil_doc lists ("tiny panels", "too thin"); ``curvature_tol`` 0.1 /c ignores curvature
    sign changes of the size produced by 6-decimal rounding (≈ 4·5e-7/h² for h ≈ 0.005 c);
    ``max_reversals`` 2 per surface allows one inflection plus a reflex.
    """

    corner_angle_deg: float = 10.0
    nose_x: float = 0.05
    closed_te_gap: float = 1e-6
    tiny_panel: float = 1e-6
    thin_t: float = 0.01
    curvature_tol: float = 0.1
    max_reversals: int = 2
    monotonic_tol: float = 1e-9
    thickness_tol: float = 1e-9
    max_te_gap: float | None = 0.25
    """*Policy*: a trailing-edge gap above a quarter chord is refused (``te_gap_implausible``):
    such a "gap" is far more often a misread file (a numeric name line taken as the first
    point) than a real base. ``None`` disables the check for very blunt sections."""
    max_end_wedge_ratio: float | None = 1.6
    """Backwards-section *heuristic* (:func:`backwards_verdict`; VA-3, VB-4). Rule B refuses
    (``backwards_section``) when the end-wedge ratio w_TE/w_far (:func:`end_wedges`) is at or
    above this value and the section is not a constant-thickness plate; a reading whose ratio
    is ≤ 1/this value is clearly forward (its opposite would be refused), so it is not warned.
    Measured (fix rounds 2 and 3 of PR #41, ``validation/cross_checks/
    airfoil_backwards_rates.py``, 1 707 forward and 3 414 backward files of NACA 4/5-digit,
    NACA 6/6A, modified 4-digit, 16-series, CST, PARSEC, Kármán–Trefftz, flatback and plate
    sections): forward non-plate sections give ≤ 0.887 (fore-aft symmetric shapes 1.0);
    backward ones not caught by rule A give ≥ 1.18, so none is below 1/1.6 = 0.625.
    ``None`` disables the whole heuristic (both rules and the ``backwards_suspected``
    warning), e.g. for a section whose trailing edge really is blunter than its nose."""


@dataclass(frozen=True)
class GeometryProperties:
    """Derived properties (normalised frame, chord units; angles in degrees)."""

    n_points: int
    n_upper: int
    """Samples from the upper TE to the sample nearest the LE (inclusive)."""
    n_lower: int
    le_point: tuple[float, float]
    le_method: str
    le_radius: float
    """Leading-edge radius of curvature (0 for a corner), from :func:`le_radius_fit` (the
    degree-6 interpolant of x(y) through the 7 nodes nearest the LE, evaluated at the spline
    LE); the spline's own curvature only when that stencil is unavailable
    (``le_radius_method``)."""
    max_thickness: float
    x_max_thickness: float
    max_camber: float
    """Signed: negative for a section whose mean line lies mostly below the chord."""
    x_max_camber: float
    """0 when undefined (``x_max_camber_defined``)."""
    area: float
    """Area enclosed by the spline and the straight TE closure."""
    te_gap: float
    te_closed: bool
    te_angle_deg: float
    """Angle between the upper and lower surface tangents at the trailing edge."""
    max_corner_angle_deg: float
    min_panel: float
    curvature_reversals_upper: int
    curvature_reversals_lower: int
    le_radius_method: str = "poly6"
    """``poly6`` (:func:`le_radius_fit`), ``spline`` (fallback) or ``corner``."""
    x_max_camber_defined: bool = True
    """False when |max camber| ≤ :data:`CAMBER_RESOLUTION`: the position of a camber that small
    is discretisation noise (a symmetric section repanelled to an even node count has
    |camber| ~1e-6 at an arbitrary x, VA-12), so ``x_max_camber`` is reported as 0."""

    def to_dict(self) -> dict[str, Any]:
        return jsonable(asdict(self))


class SurfaceCurve:
    """One surface of a loop spline between parameters ``s_a`` (LE) and ``s_b`` (TE end),
    evaluated at chordwise stations by inverting ``x(s)`` (dense table + Newton)."""

    def __init__(self, sp: LoopSpline, s_a: float, s_b: float, n_dense: int = 4000) -> None:
        self.sp, self.s_a, self.s_b = sp, s_a, s_b
        u = np.linspace(0.0, 1.0, n_dense)
        s = s_a + (s_b - s_a) * (1.0 - np.cos(0.5 * math.pi * u))  # dense near the LE
        x = sp(s)[:, 0]
        xm = np.maximum.accumulate(x)
        keep = np.concatenate([[True], np.diff(xm) > 0.0])
        self._x, self._s = xm[keep], s[keep]
        self.x_end = float(self._x[-1])

    def s_at_x(self, xt: np.ndarray) -> np.ndarray:
        """Spline parameter ``s`` of the surface points at chordwise stations ``xt``."""
        xt = np.clip(np.asarray(xt, dtype=float), self._x[0], self._x[-1])
        s = np.interp(xt, self._x, self._s)
        lo, hi = min(self.s_a, self.s_b), max(self.s_a, self.s_b)
        for _ in range(12):  # Newton on x(s) = x_t on the monotone part
            dx = self.sp.cx(s, 1)
            ok = np.abs(dx) > 1e-12
            step = np.where(ok, (self.sp.cx(s) - xt) / np.where(ok, dx, 1.0), 0.0)
            s = np.clip(s - step, lo, hi)
            if not np.any(np.abs(step) > 1e-15 * hi):  # converged (quadratic): stop early
                break
        return s

    def at_x(self, xt: np.ndarray) -> np.ndarray:
        return self.sp(self.s_at_x(xt))


def _split(sp: LoopSpline, le: LeadingEdge) -> tuple[SurfaceCurve, SurfaceCurve]:
    return SurfaceCurve(sp, le.s, 0.0), SurfaceCurve(sp, le.s, sp.length)


def thickness_camber(
    sp: LoopSpline, le: LeadingEdge, x: np.ndarray
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Upper y, lower y at stations ``x`` (normalised frame): ``(y_u, y_l, x_used)``.

    Stations beyond the shorter surface's trailing-edge x are clipped to it.
    """
    up, lo = _split(sp, le)
    xe = min(up.x_end, lo.x_end)
    xs = np.clip(np.asarray(x, dtype=float), 0.0, xe)
    return up.at_x(xs)[:, 1], lo.at_x(xs)[:, 1], xs


def _refine_max(x: np.ndarray, f: np.ndarray) -> tuple[float, float]:
    """Maximum of samples refined by the parabola through the three samples around it."""
    j = int(np.argmax(f))
    if 0 < j < len(f) - 1:
        x0, x1, x2 = x[j - 1 : j + 2]
        f0, f1, f2 = f[j - 1 : j + 2]
        den = (x0 - x1) * (x0 - x2) * (x1 - x2)
        if den != 0.0:
            a = (x2 * (f1 - f0) + x1 * (f0 - f2) + x0 * (f2 - f1)) / den
            b = (x2**2 * (f0 - f1) + x1**2 * (f2 - f0) + x0**2 * (f1 - f2)) / den
            if a < 0:
                xv = -b / (2 * a)
                c = f1 - a * x1**2 - b * x1
                return float(a * xv**2 + b * xv + c), float(xv)
    return float(f[j]), float(x[j])


def _polish_max(
    sp: LoopSpline, le: LeadingEdge, xs: np.ndarray, f: np.ndarray, kind: str,
    sign: float = 1.0,
) -> tuple[float, float]:
    """Maximum of ``f`` (thickness, or ``sign`` × camber) over the sampled stations ``xs``,
    located at the zero of its derivative on the spline: ``t' = y_u' − y_l'``,
    ``c' = (y_u' + y_l')/2`` with ``y' = (dy/ds)/(dx/ds)`` on each surface, solved by Brent's
    method in the bracket of samples around the largest one. A stationary point is located to round-off rather than to
    the dense grid's parabola accuracy (≈ 3e-7 c in x on a smooth maximum; worse where the
    NACA mean line's curvature jumps). Falls back to the parabola if there is no sign change.
    """
    from scipy.optimize import brentq

    fv, xv = _refine_max(xs, f)
    j = int(np.argmax(f))
    if not 0 < j < len(f) - 1:
        return fv, xv
    up, lo = _split(sp, le)

    def slope(c: SurfaceCurve, x: float) -> float:
        d = c.sp(float(c.s_at_x(np.array([x]))[0]), 1)
        return float(d[1] / d[0])

    def deriv(x: float) -> float:
        su, sl = slope(up, x), slope(lo, x)
        return su - sl if kind == "thickness" else 0.5 * (su + sl)

    a, b = float(xs[j - 1]), float(xs[j + 1])
    da, db = deriv(a), deriv(b)
    if not (da > 0.0 > db or da < 0.0 < db):
        return fv, xv
    x = brentq(deriv, a, b, xtol=1e-15, rtol=1e-15, maxiter=200)
    yu, yl = up.at_x(np.array([x]))[0, 1], lo.at_x(np.array([x]))[0, 1]
    return float(yu - yl if kind == "thickness" else sign * 0.5 * (yu + yl)), float(x)


def _spline_area(sp: LoopSpline) -> float:
    """½∮(x dy − y dx) over the spline (4-point Gauss–Legendre per interval, exact for the
    cubic integrand up to degree 7) plus the straight closure from the last to the first point."""
    g, w = np.polynomial.legendre.leggauss(4)
    a, b = sp.s[:-1, None], sp.s[1:, None]
    s = 0.5 * (b - a) * g[None, :] + 0.5 * (a + b)
    r, r1 = sp(s), sp(s, 1)
    integrand = r[..., 0] * r1[..., 1] - r[..., 1] * r1[..., 0]
    loop = float(np.sum(0.5 * (b - a)[:, 0] * (integrand @ w)))
    p0, pn = sp.pts[0], sp.pts[-1]
    closure = float(pn[0] * p0[1] - p0[0] * pn[1])
    return 0.5 * (loop + closure)


def _poly_y(s: np.ndarray, xs: np.ndarray) -> np.ndarray:
    """Piecewise-linear y(x) of a surface polyline (x made monotone by a running maximum)."""
    xm = np.maximum.accumulate(s[:, 0])
    keep = np.concatenate([[True], np.diff(xm) > 0])
    return np.interp(xs, xm[keep], s[keep, 1])


def _turn_angles_deg(p: np.ndarray) -> np.ndarray:
    a, b = np.diff(p, axis=0)[:-1], np.diff(p, axis=0)[1:]
    cross = a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]
    dot = np.einsum("ij,ij->i", a, b)
    return np.degrees(np.abs(np.arctan2(cross, dot)))


def _reversals(sp: LoopSpline, s_a: float, s_b: float, tol: float, nose_s: float) -> int:
    """Sign changes of curvature on a surface (|κ| < tol ignored), excluding the nose arc."""
    lo, hi = min(s_a, s_b), max(s_a, s_b)
    if s_a < s_b:
        lo = min(lo + nose_s, hi)
    else:
        hi = max(hi - nose_s, lo)
    k = sp.curvature(np.linspace(lo, hi, 2000))
    sig = np.sign(k[np.abs(k) > tol])
    return int(np.count_nonzero(np.diff(sig) != 0)) if sig.size else 0


def self_intersections(
    p: np.ndarray, limit: int = 20, closed_gap: float = 1e-6
) -> list[tuple[int, int]]:
    """Index pairs ``(i, j)`` of polygon segments ``p[i]→p[i+1]`` that properly intersect or
    touch (non-adjacent segments only; the first and last segment are adjacent when the loop
    is closed, i.e. ``|p[0] − p[-1]| ≤ closed_gap``, which absorbs the round-off of
    transformed closed trailing edges). Sweep over x-sorted segments, vectorised in chunks.
    """
    p = np.asarray(p, dtype=float)
    a, b = p[:-1], p[1:]
    m = len(a)
    if m < 3:
        return []
    xmin, xmax = np.minimum(a[:, 0], b[:, 0]), np.maximum(a[:, 0], b[:, 0])
    ymin, ymax = np.minimum(a[:, 1], b[:, 1]), np.maximum(a[:, 1], b[:, 1])
    order = np.argsort(xmin, kind="stable")
    xs = xmin[order]
    hi = np.searchsorted(xs, xmax[order], side="right")
    closed = bool(np.hypot(*(p[0] - p[-1])) <= closed_gap)
    found: list[tuple[int, int]] = []
    chunk = 1 << 20
    counts = np.maximum(hi - np.arange(m) - 1, 0)
    starts = np.concatenate([[0], np.cumsum(counts)])
    total = int(starts[-1])
    pos = 0
    while pos < total and len(found) < limit:
        end = min(pos + chunk, total)
        k = np.arange(pos, end)
        ii = np.searchsorted(starts, k, side="right") - 1
        jj = ii + 1 + (k - starts[ii])
        si, sj = order[ii], order[jj]
        i, j = np.minimum(si, sj), np.maximum(si, sj)
        keep = (j - i > 1) & ~(closed & (i == 0) & (j == m - 1))
        keep &= (ymin[i] <= ymax[j]) & (ymin[j] <= ymax[i])
        i, j = i[keep], j[keep]
        if i.size:
            p1, p2, q1, q2 = a[i], b[i], a[j], b[j]

            def orient(u: np.ndarray, v: np.ndarray, w: np.ndarray) -> np.ndarray:
                return (v[:, 0] - u[:, 0]) * (w[:, 1] - u[:, 1]) - (v[:, 1] - u[:, 1]) * (
                    w[:, 0] - u[:, 0]
                )

            d1, d2 = orient(p1, p2, q1), orient(p1, p2, q2)
            d3, d4 = orient(q1, q2, p1), orient(q1, q2, p2)
            hit = (d1 * d2 <= 0.0) & (d3 * d4 <= 0.0)
            # collinear disjoint segments satisfy the sign test with zeros: require overlap
            col = (d1 == 0.0) & (d2 == 0.0)
            if np.any(col):
                ov = (
                    (np.maximum(np.minimum(p1[:, 0], p2[:, 0]), np.minimum(q1[:, 0], q2[:, 0]))
                     <= np.minimum(np.maximum(p1[:, 0], p2[:, 0]), np.maximum(q1[:, 0], q2[:, 0])))
                    & (np.maximum(np.minimum(p1[:, 1], p2[:, 1]), np.minimum(q1[:, 1], q2[:, 1]))
                       <= np.minimum(np.maximum(p1[:, 1], p2[:, 1]), np.maximum(q1[:, 1], q2[:, 1])))
                )
                hit &= ~col | ov
            for x, y in zip(i[hit], j[hit], strict=True):
                found.append((int(x), int(y)))
                if len(found) >= limit:
                    break
        pos = end
    return sorted(set(found))


#: Base heights below this (chord units) get the thin-base note of the CFD hint (*policy*:
#: 0.1 % c, where an O-grid needs very small cells across the base).
THIN_BASE = 1e-3


def _cfd_te_hint(props: GeometryProperties) -> Diagnostic:
    """Mesh-topology hint for CFD (design §2.5: Construct2D recommends an O-grid for a blunt
    trailing edge, airfoil-workspace probe A.4). Panel codes (XFOIL) accept either."""
    data: dict[str, Any] = {"te": "sharp" if props.te_closed else "blunt", "gap": props.te_gap,
                            "gap_over_max_thickness": props.te_gap / props.max_thickness
                            if props.max_thickness > 0 else None,
                            "te_angle_deg": props.te_angle_deg}
    if props.te_closed:
        data["recommended_grid"] = "C-grid or O-grid"
        msg = "CFD: sharp trailing edge; C-grid or O-grid meshes both apply"
    else:
        data["recommended_grid"] = "O-grid"
        data["alternative"] = "close the trailing edge (set_te_gap gap=0) for a C-grid"
        msg = (f"CFD: blunt trailing edge (base {props.te_gap:.3g} c): use an O-grid "
               "(Construct2D's recommendation for blunt trailing edges), or close it with "
               "set_te_gap(0) for a C-grid (moves each TE point by gap/2, blended)")
        if props.te_gap < THIN_BASE:
            data["thin_base"] = True
            msg += f"; the base is thinner than {THIN_BASE:g} c, so an O-grid needs very small "\
                   "cells across it"
    return Diagnostic("cfd_te_topology", "info", msg, data=data)


#: |max camber| at or below which its x position is undefined (chord units): the stated
#: preservation tolerance of the maximum camber under repaneling (repanel
#: ``PRESERVED_TOLERANCES["max_camber"]``), below which camber is not resolved.
CAMBER_RESOLUTION = 1e-5


def le_radius_fit(coords: np.ndarray, le: LeadingEdge) -> float | None:
    """Leading-edge radius from the degree-6 polynomial x(y) interpolating the 7 nodes
    ``le.index − 3 … le.index + 3`` in the chord frame (x along LE → TE midpoint, origin at
    the spline LE), evaluated at the LE: R = (1 + x'²)^{3/2} / |x''| at y = 0.

    Why not the spline's curvature: a NACA-type nose y = a√x + b x + … inverts to
    x(y) = y²/a² − (2b/a⁴)|y|³ + …, whose third derivative jumps at the LE. Every smooth
    interpolant is biased by that kink at first order in the node spacing h; the arc-length
    spline's bias is larger and of either sign (VA-11). For this stencil the bias is
    G·|b/a|·h/a, G the interpolant's second derivative at the kink for |y|³ with the largest
    gap of the stencil as unit: 6/5 with the LE on the centre node, up to 20791/11520 = 1.8048
    with the LE half-way between nodes (the supremum over all 7-node stencils, VB-1), i.e.
    ≤ 0.766·h/√(2r) for the NACA 4/5-digit nose (b/a = −0.126/0.2969). It has the sign of b:
    an underestimate of the radius for b < 0 (NACA-type noses), an overestimate for b > 0
    (VC-4); the smooth-nose (circle) error is ≤ 1.42e-3 for h/r ≤ 0.2.
    Derivation and measurements: ``docs/modules/airfoil-import.md`` (LE radius).

    Returns ``None`` (caller falls back to the spline) when the stencil does not fit in the
    loop, y is not strictly monotonic across it, or the fit is ill-conditioned."""
    p = np.asarray(coords, dtype=float)
    j = le.index
    if j < 3 or j + 3 >= len(p):
        return None
    te = 0.5 * (p[0] + p[-1])
    o = np.asarray(le.point, dtype=float)
    u = te - o
    nu = float(np.hypot(*u))
    if not nu > 0:
        return None
    u = u / nu
    q = p[j - 3 : j + 4] - o
    x = q @ u
    y = q @ np.array([-u[1], u[0]])
    dy = np.diff(y)
    if not (np.all(dy > 0) or np.all(dy < 0)):
        return None
    sc = float(np.max(np.abs(y)))
    t = y / sc
    a = np.vander(t, 7, increasing=True)
    if not np.linalg.cond(a) < 1e8:
        return None
    c = np.linalg.solve(a, x)
    x1, x2 = float(c[1]) / sc, 2.0 * float(c[2]) / sc**2
    r = (1.0 + x1 * x1) ** 1.5 / abs(x2) if x2 != 0 else math.inf
    return r if math.isfinite(r) and r > 0 else None



def le_kink_ratio(coords: np.ndarray, le: LeadingEdge, radius: float) -> float | None:
    """Estimate of the nose ratio |b/a| (nose y = a√x + b·x + …) from the 7-node stencil of
    :func:`le_radius_fit`: the |y|³ coefficient β of the interpolant in the basis
    1, y, …, y⁵, |y|³ (chord frame, origin at the spline LE) gives |b/a| = |β|·a³/2 with
    a = √(2·radius). Measured against the exact value (round 2 of PR #41): 0.38–0.423 on
    NACA 00xx noses (exact 0.4244), 0.79–2.2 on modified-4-digit-type noses (exact 0.8–2.2),
    < 0.002 on ellipses (0). On cambered noses the camber's odd terms enter β, so there it is
    a plausibility check only (0–0.54 on NACA 2412–23021). ``None`` when the stencil does not
    fit or is ill-conditioned."""
    p = np.asarray(coords, dtype=float)
    j = le.index
    if j < 3 or j + 3 >= len(p) or not radius > 0 or not math.isfinite(radius):
        return None
    o = np.asarray(le.point, dtype=float)
    u = 0.5 * (p[0] + p[-1]) - o
    nu = float(np.hypot(*u))
    if not nu > 0:
        return None
    u = u / nu
    q = p[j - 3 : j + 4] - o
    x = q @ u
    y = q @ np.array([-u[1], u[0]])
    sc = float(np.max(np.abs(y)))
    if not sc > 0:
        return None
    t = y / sc
    a = np.column_stack([np.vander(t, 6, increasing=True), np.abs(t) ** 3])
    if not np.linalg.cond(a) < 1e10:
        return None
    beta = float(np.linalg.solve(a, x)[6]) / sc**3
    return abs(beta) * (2.0 * radius) ** 1.5 / 2.0

#: Arc length (fraction of the half perimeter) of the end-wedge secants (:func:`end_wedges`).
END_WEDGE_ARC = 0.03


def _point_at_arc(b: np.ndarray, d: float) -> np.ndarray:
    seg = np.hypot(*np.diff(b, axis=0).T)
    s = np.concatenate([[0.0], np.cumsum(seg)])
    if len(b) < 2 or d >= s[-1]:
        return b[-1]
    i = int(np.searchsorted(s, d, side="right")) - 1
    return b[i] + (d - s[i]) / seg[i] * (b[i + 1] - b[i])


def _angle_deg(u: np.ndarray, v: np.ndarray) -> float:
    return math.degrees(math.atan2(abs(float(u[0] * v[1] - u[1] * v[0])), float(u @ v)))


def _wedge(a: np.ndarray, b: np.ndarray, length: float) -> float:
    """Angle between the secants at arc length ``length``…``2·length`` along branches ``a``
    and ``b``, each starting at its own end point (so a gap between them does not count)."""
    return _angle_deg(_point_at_arc(a, 2 * length) - _point_at_arc(a, length),
                      _point_at_arc(b, 2 * length) - _point_at_arc(b, length))


def _far_branches(p: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The two branches leaving the far end (the point farthest from the end-point midpoint);
    an adjacent segment that runs across the chord direction (steepness |Δ·ĉ|/|Δ| < 0.5 and
    less than half of the other side's) is a gap and is skipped."""
    mid = 0.5 * (p[0] + p[-1])
    f = int(np.argmax(np.hypot(*(p - mid).T)))
    c = p[f] - mid
    c = c / max(float(np.hypot(*c)), 1e-300)

    def steep(i: int, j: int) -> float:
        d = p[j] - p[i]
        n = float(np.hypot(*d))
        return abs(float(d @ c)) / n if n > 0 else 0.0

    a, b = p[f::-1], p[f:]
    if 0 < f < len(p) - 1:
        gp, gn = steep(f - 1, f), steep(f, f + 1)
        if min(gp, gn) < 0.5 and min(gp, gn) < 0.5 * max(gp, gn):
            a, b = (p[f::-1], p[f + 1:]) if gn <= gp else (p[f - 1::-1], p[f:])
    return a, b


def end_wedges(coords: np.ndarray) -> tuple[float, float]:
    """Wedge angles (degrees) of a Selig loop at its trailing-edge end (the loop's two end
    points) and at its far end (the point farthest from the trailing-edge midpoint).

    Each is the angle between the two surfaces' secants over arc length L…2L from that end,
    L = :data:`END_WEDGE_ARC` × half perimeter. At the trailing edge each surface is measured
    from its own end point, so the gap does not count; at the far end, an adjacent segment
    that runs across the chord direction (steepness |Δ·ĉ|/|Δ| < 0.5 and less than half of the
    other side's) is taken as a gap in the same way. A trailing edge is a wedge or a cut and
    the leading edge is round, so for most airfoils the first angle is the smaller (VA-3); a
    heuristic, see :func:`backwards_verdict`."""
    p = np.asarray(coords, dtype=float)
    length = END_WEDGE_ARC * 0.5 * float(np.sum(np.hypot(*np.diff(p, axis=0).T)))
    w_te = _wedge(p, p[::-1], length)
    a, b = _far_branches(p)
    return w_te, _wedge(a, b, length)


#: Arc length (fraction of the half perimeter) of the local end angles (:func:`end_angles`).
END_LOCAL_ARC = 0.002
#: Rule A of the backwards heuristic: the loop's ends are *round* (local angle between the two
#: surfaces leaving the end ≥ ROUND_END_DEG) while the far end is a *wedge* (≤ WEDGE_END_DEG).
#: Measured: forward trailing edges ≤ 58° (sharp-nosed plate, 5 % bevel; 6A-series 56°), so
#: 90° leaves a 32° margin; backward far ends (real trailing edges) ≤ 58°.
ROUND_END_DEG = 90.0
WEDGE_END_DEG = 60.0
#: A section reads as the same airfoil either way round (VC-2) only when its closed contour
#: coincides with both its mirror image x → 1 − x and its 180° rotation within this distance
#: (chord units, normalised frame): far below any visible difference, above the rounding of
#: 6-decimal files (5e-7).
ORIENTATION_TOL = 1e-6
#: A section whose thickness varies by ≤ PLATE_VARIATION of its maximum over x/c in
#: PLATE_SPAN is treated as a plate: its end bevels are arbitrary, so rule B does not apply.
PLATE_SPAN = (0.35, 0.65)
PLATE_VARIATION = 0.1


def end_angles(coords: np.ndarray) -> tuple[float, float]:
    """Local angles (degrees) between the two surfaces leaving the loop's end (its first and
    last points) and leaving its far end (gap-aware, as in :func:`end_wedges`), each from
    secants over arc :data:`END_LOCAL_ARC` × half perimeter. A wedge or cut trailing edge gives
    its wedge angle; a round end, split in the middle, gives ≈ 180° minus the turn over the
    arc."""
    p = np.asarray(coords, dtype=float)
    ell = END_LOCAL_ARC * 0.5 * float(np.sum(np.hypot(*np.diff(p, axis=0).T)))

    def ang(a: np.ndarray, b: np.ndarray) -> float:
        return _angle_deg(_point_at_arc(a, ell) - a[0], _point_at_arc(b, ell) - b[0])

    a, b = _far_branches(p)
    return ang(p, p[::-1]), ang(a, b)


def _plate_variation(p: np.ndarray, j: int) -> float:
    """Relative thickness variation (max − min)/max over x/c in :data:`PLATE_SPAN`."""
    xs = np.linspace(PLATE_SPAN[0], PLATE_SPAN[1], 31)
    t = _poly_y(p[j::-1], xs) - _poly_y(p[j:], xs)
    tmax = float(np.max(t))
    return float((tmax - float(np.min(t))) / tmax) if tmax > 0 else math.inf


def _contour_distance(a: np.ndarray, b: np.ndarray) -> float:
    """Largest distance from the vertices and segment midpoints of closed polygon ``a`` to
    closed polygon ``b`` (exact: each sample against every segment of ``b`` that can be the
    nearest). The two segments at the sample's nearest vertex give an upper bound d; a segment
    closer than d has an end point within d + L/2 of the sample (L the longest segment of
    ``b``), so the segments at every vertex in that ball contain the nearest one."""
    from scipy.spatial import cKDTree

    a = np.asarray(a, dtype=float)
    b = np.asarray(b, dtype=float)
    m = len(b)
    samples = np.vstack([a, 0.5 * (a + np.roll(a, -1, axis=0))])
    seg = np.roll(b, -1, axis=0) - b  # segment i runs from b[i] to b[i + 1] (closed)
    seg2 = np.maximum(np.einsum("ij,ij->i", seg, seg), 1e-300)

    def to_segments(rows: np.ndarray, segs: np.ndarray) -> np.ndarray:
        p0, d = b[segs], seg[segs]
        t = np.clip(np.einsum("ij,ij->i", samples[rows] - p0, d) / seg2[segs], 0.0, 1.0)
        return np.hypot(*(p0 + t[:, None] * d - samples[rows]).T)

    tree = cKDTree(b)
    _, k = tree.query(samples)
    rows = np.arange(len(samples))
    best = np.minimum(to_segments(rows, (k - 1) % m), to_segments(rows, k))  # upper bound
    reach = best + 0.5 * float(np.sqrt(seg2.max())) * (1.0 + 1e-12) + 1e-300
    near = tree.query_ball_point(samples, reach)
    counts = np.fromiter((len(v) for v in near), dtype=np.intp, count=len(near))
    rows = np.repeat(rows, counts)
    verts = np.fromiter((j for v in near for j in v), dtype=np.intp, count=int(counts.sum()))
    for segs in ((verts - 1) % m, verts):
        np.minimum.at(best, rows, to_segments(rows, segs))
    return float(np.max(best))


def orientation_invariant(coords: np.ndarray) -> tuple[bool, float]:
    """Does the normalised section read as the same airfoil either way round (VC-2)?

    True when the trailing edge is closed and the closed contour coincides with its mirror
    image (1 − x, y) and with its 180° rotation (1 − x, −y) within :data:`ORIENTATION_TOL`,
    both ways. A backwards file of such a shape (mirrored or rotated) imports as the same
    airfoil, so nothing is lost by reading it forwards. Returns (invariant, distance)."""
    p = np.asarray(coords, dtype=float)
    gap = float(np.hypot(*(p[0] - p[-1])))
    if gap > ORIENTATION_TOL:
        return False, gap
    q = p[:-1] if gap == 0.0 else p
    dist = 0.0
    for m in (np.column_stack([1.0 - q[:, 0], q[:, 1]]), np.column_stack([1.0 - q[:, 0], -q[:, 1]])):
        dist = max(dist, _contour_distance(q, m), _contour_distance(m, q))
    return dist <= ORIENTATION_TOL, dist


def backwards_verdict(coords: np.ndarray, le_index: int, settings: CheckSettings | None = None
                      ) -> tuple[str, dict[str, Any]]:
    """Heuristic: is the leading edge at the loop's ends (a backwards section)?

    Returns ``("refuse" | "warn" | "accept", data)``. A trailing edge is a wedge or a cut and a
    leading edge is round, but geometry alone cannot always tell (a plate with a sharp nose,
    a fore-aft symmetric shape), so this is a heuristic with a measured margin, not a proof:

    * rule A: the loop's ends are round (:func:`end_angles` ≥ :data:`ROUND_END_DEG`) and the
      far end is a wedge (≤ :data:`WEDGE_END_DEG`) → refuse;
    * rule B: not a plate (:data:`PLATE_VARIATION`) and the end-wedge ratio w_TE/w_far
      (:func:`end_wedges`) ≥ ``max_end_wedge_ratio`` → refuse;
    * clearly forward: the heuristic would refuse the opposite reading (the far end taken as
      the trailing edge, which swaps the two ends' measures) → accept. By rule A: the far end
      is round and the loop's ends a wedge (``data["clearly_forward"] = "A"``); by rule B:
      not a plate and 1/ratio ≥ ``max_end_wedge_ratio`` (``"B"``);
    * the section reads as the same airfoil either way round (:func:`orientation_invariant`,
      e.g. a diamond) → accept (``data["orientation_invariant"] = True``);
    * otherwise → warn (VC-2: neither reading is refused, so the choice is a guess and is
      never silent).

    Rates measured on 1 707 forward and 3 414 backward files: docs/modules/airfoil-import.md
    ("Backwards-section heuristic")."""
    cs = settings or CheckSettings()
    p = np.asarray(coords, dtype=float)
    w_te, w_far = end_wedges(p)
    th_te, th_far = end_angles(p)
    var = _plate_variation(p, le_index)
    ratio = w_te / w_far if w_far > 0 else (math.inf if w_te > 0 else 1.0)
    data: dict[str, Any] = {"te_wedge_deg": w_te, "le_wedge_deg": w_far, "ratio": ratio,
                            "te_end_angle_deg": th_te, "far_end_angle_deg": th_far,
                            "plate": var <= PLATE_VARIATION}
    if th_te >= ROUND_END_DEG and th_far <= WEDGE_END_DEG:
        return "refuse", {**data, "rule": "A"}
    if (cs.max_end_wedge_ratio is not None and not data["plate"]
            and ratio >= cs.max_end_wedge_ratio):
        return "refuse", {**data, "rule": "B"}
    if th_far >= ROUND_END_DEG and th_te <= WEDGE_END_DEG:  # the opposite reading fails rule A
        return "accept", {**data, "clearly_forward": "A"}
    if (cs.max_end_wedge_ratio is not None and not data["plate"]
            and ratio * cs.max_end_wedge_ratio <= 1.0):  # the opposite reading fails rule B
        return "accept", {**data, "clearly_forward": "B"}
    inv, dist = orientation_invariant(p)
    data["orientation_distance"] = dist
    return ("accept", {**data, "orientation_invariant": True}) if inv else ("warn", data)


def geometry_properties(
    coords: np.ndarray, settings: CheckSettings | None = None, n_dense: int = 2000
) -> GeometryProperties:
    """Derived properties of a normalised Selig loop (see :class:`GeometryProperties`)."""
    cs = settings or CheckSettings()
    p = np.asarray(coords, dtype=float)
    sp = LoopSpline(p)
    le = find_leading_edge(p, sp)
    x = 0.5 * (1.0 - np.cos(np.linspace(0.0, math.pi, n_dense + 1)))
    yu, yl, xs = thickness_camber(sp, le, x)
    t = yu - yl
    tmax, xt = _polish_max(sp, le, xs, t, "thickness")
    cam = 0.5 * (yu + yl)
    sign = 1.0 if abs(cam.max()) >= abs(cam.min()) else -1.0
    cmax, xc = _polish_max(sp, le, xs, sign * cam, "camber", sign)
    if abs(cmax) < 1e-12:
        cmax, xc = 0.0, 0.0
    xc_defined = abs(cmax) > CAMBER_RESOLUTION
    if not xc_defined:
        xc = 0.0
    if le.method == "sharp_corner":
        le_r, le_how = 0.0, "corner"
    else:
        fit = le_radius_fit(p, le)
        le_r, le_how = ((fit, "poly6") if fit is not None
                        else (float(1.0 / abs(sp.curvature(le.s))), "spline"))
    gap = float(np.hypot(*(p[0] - p[-1])))
    tu = sp(0.0, 1)
    tl = -sp(sp.length, 1)
    cosang = float(np.dot(tu, tl) / (np.hypot(*tu) * np.hypot(*tl)))
    te_angle = math.degrees(math.acos(min(1.0, max(-1.0, cosang))))
    turns = _turn_angles_deg(p)
    nose_s = 0.02 * sp.length
    return GeometryProperties(
        n_points=len(p),
        n_upper=le.index + 1,
        n_lower=len(p) - le.index,
        le_point=le.point,
        le_method=le.method,
        le_radius=le_r,
        max_thickness=tmax,
        x_max_thickness=xt,
        max_camber=sign * cmax,
        x_max_camber=xc,
        area=abs(_spline_area(sp)),
        te_gap=gap,
        te_closed=gap <= cs.closed_te_gap,
        te_angle_deg=te_angle,
        max_corner_angle_deg=float(turns.max()) if turns.size else 0.0,
        min_panel=float(np.min(np.hypot(*np.diff(p, axis=0).T))),
        curvature_reversals_upper=_reversals(sp, le.s, 0.0, cs.curvature_tol, nose_s),
        curvature_reversals_lower=_reversals(sp, le.s, sp.length, cs.curvature_tol, nose_s),
        le_radius_method=le_how,
        x_max_camber_defined=xc_defined,
    )


def check_geometry(
    coords: np.ndarray, settings: CheckSettings | None = None
) -> tuple[GeometryProperties | None, list[Diagnostic]]:
    """Run the §2.5 checks on normalised Selig coordinates.

    Returns ``(properties, diagnostics)``. Error-severity diagnostics: ``too_few_points``
    (< 5 per surface), ``self_intersection``, ``non_monotonic_surface`` (x decreasing on a
    surface beyond ``nose_x``), ``negative_thickness``. Properties are ``None`` when an error
    makes them meaningless (too few points, self-intersection).
    """
    cs = settings or CheckSettings()
    p = np.asarray(coords, dtype=float)
    out: list[Diagnostic] = []
    sp = LoopSpline(p)
    le = find_leading_edge(p, sp)
    j = le.index
    n_up, n_lo = j + 1, len(p) - j
    if n_up < 5 or n_lo < 5:
        out.append(Diagnostic(
            "too_few_points", "error",
            f"each surface needs at least 5 points (upper {n_up}, lower {n_lo}, counting the "
            "point nearest the leading edge on both)", data={"upper": n_up, "lower": n_lo},
        ))
        return None, out
    hits = self_intersections(p, closed_gap=cs.closed_te_gap)
    if hits:
        out.append(Diagnostic(
            "self_intersection", "error",
            f"the contour crosses itself ({len(hits)} segment pair(s), first: segments "
            f"{hits[0][0]}–{hits[0][0] + 1} and {hits[0][1]}–{hits[0][1] + 1})",
            data={"pairs": hits},
        ))
        return None, out
    gap = float(np.hypot(*(p[0] - p[-1])))
    if cs.max_te_gap is not None and gap > cs.max_te_gap:
        out.append(Diagnostic(
            "te_gap_implausible", "error",
            f"trailing-edge gap {gap:.3g} c (> {cs.max_te_gap:g} c): the first or last point is "
            "probably not on the airfoil (a plain file whose name line is two numbers, e.g. "
            "'1 2', has it read as a coordinate, XFOIL's rule); give a text name line, or raise "
            "CheckSettings.max_te_gap for a section this blunt",
            data={"gap": gap, "first_point": p[0].tolist(), "last_point": p[-1].tolist()},
        ))
    if cs.max_end_wedge_ratio is not None:
        verdict, bw = backwards_verdict(p, j, cs)
        ends = (f"wedge {bw['te_wedge_deg']:.3g}° at the trailing-edge end vs "
                f"{bw['le_wedge_deg']:.3g}° at the far end; local angles "
                f"{bw['te_end_angle_deg']:.3g}° vs {bw['far_end_angle_deg']:.3g}°")
        if verdict == "refuse":
            why = ("the trailing-edge end is round and the far end is a wedge" if bw["rule"] == "A"
                   else "the trailing-edge end is much blunter than the far end")
            out.append(Diagnostic(
                "backwards_section", "error",
                f"{why} ({ends}): the leading edge is probably at +x (section mirrored in x, or "
                "rotated ≈ 180°). Mirroring and rotating back give different airfoils "
                "(opposite camber), so the points cannot say which is meant: refused "
                "(a heuristic; docs: 'Backwards-section heuristic'). Fix the source, or set "
                "CheckSettings.max_end_wedge_ratio=None for a section whose trailing edge "
                "really is blunter than its nose", data=bw,
            ))
        elif verdict == "warn":
            out.append(Diagnostic(
                "backwards_suspected", "warning",
                f"the section may be backwards ({ends}): its ends do not show which is the "
                "leading edge (read either way round it passes the backwards checks, and it is "
                "not the same airfoil both ways), so it was read with the leading edge at −x, "
                "as written. If "
                "the leading edge is at +x, mirror or rotate the source; if the section is "
                "right, CheckSettings.max_end_wedge_ratio=None silences this", data=bw,
            ))
    for nm, s in (("upper", p[j::-1]), ("lower", p[j:])):
        dx = np.diff(s[:, 0])
        bad = np.nonzero(dx < -cs.monotonic_tol)[0]
        bad = bad[s[bad + 1, 0] > cs.nose_x]
        if bad.size:
            k = int(bad[0])
            out.append(Diagnostic(
                "non_monotonic_surface", "error",
                f"{nm} surface: x decreases at x/c = {s[k + 1, 0]:.6g} (outside the nose region "
                f"x/c < {cs.nose_x:g})", data={"surface": nm, "index_from_le": k + 1},
            ))
    props = geometry_properties(p, cs)
    # negative thickness of the *data*: piecewise-linear surfaces (no spline overshoot)
    x = 0.5 * (1.0 - np.cos(np.linspace(0.0, math.pi, 2001)))
    up_s, lo_s = p[j::-1], p[j:]
    xe = min(float(np.max(up_s[:, 0])), float(np.max(lo_s[:, 0])))
    xs = x[(x > max(0.0, float(p[j, 0]))) & (x < xe)]
    t_lin = _poly_y(up_s, xs) - _poly_y(lo_s, xs)
    neg = np.nonzero(t_lin < -cs.thickness_tol)[0]
    if neg.size:
        out.append(Diagnostic(
            "negative_thickness", "error",
            f"upper surface below lower surface at x/c = {xs[neg[0]]:.6g} … {xs[neg[-1]]:.6g} "
            f"(min thickness {float(np.min(t_lin)):.3g})",
            data={"x_first": xs[neg[0]], "x_last": xs[neg[-1]]},
        ))
    else:
        yu, yl, xs2 = thickness_camber(sp, le, x)
        neg = np.nonzero(yu - yl < -cs.thickness_tol)[0]
        if neg.size:
            out.append(Diagnostic(
                "spline_negative_thickness", "warning",
                f"the cubic spline through the points crosses itself near x/c = "
                f"{xs2[neg[0]]:.4g} … {xs2[neg[-1]]:.4g} (min {float(np.min(yu - yl)):.3g}) "
                "although the points do not: the data are too coarse or have corners; "
                "repaneling or spline-based solvers will see the overshoot",
                data={"x_first": xs2[neg[0]], "x_last": xs2[neg[-1]]},
            ))
    turns = _turn_angles_deg(p)
    big = np.nonzero(turns > cs.corner_angle_deg)[0]
    if big.size:
        out.append(Diagnostic(
            "corner_angle", "warning",
            f"{big.size} panel corner(s) turn by more than {cs.corner_angle_deg:g}° (max "
            f"{props.max_corner_angle_deg:.3g}° at point {int(np.argmax(turns)) + 1}); "
            "consider repaneling (XFOIL CANG/CADD guidance)",
            data={"max_deg": props.max_corner_angle_deg, "points": (big + 1).tolist()[:50]},
        ))
    for nm, n in (("upper", props.curvature_reversals_upper),
                  ("lower", props.curvature_reversals_lower)):
        if n > cs.max_reversals:
            out.append(Diagnostic(
                "curvature_wiggles", "warning",
                f"{nm} surface: {n} curvature sign changes (> {cs.max_reversals}); the "
                "coordinates may be noisy or wavy", data={"surface": nm, "reversals": n},
            ))
    if props.min_panel < cs.tiny_panel:
        out.append(Diagnostic(
            "tiny_panel", "warning",
            f"shortest panel {props.min_panel:.3g} c (< {cs.tiny_panel:g} c): round-off risk",
            data={"min_panel": props.min_panel},
        ))
    if props.max_thickness < cs.thin_t:
        out.append(Diagnostic(
            "very_thin", "warning",
            f"maximum thickness {props.max_thickness:.3g} c (< {cs.thin_t:g} c): round-off risk",
            data={"max_thickness": props.max_thickness},
        ))
    if props.te_closed:
        out.append(Diagnostic(
            "trailing_edge_closed", "info", f"closed trailing edge (gap {props.te_gap:.3g} c)",
            data={"gap": props.te_gap, "te_angle_deg": props.te_angle_deg},
        ))
    else:
        out.append(Diagnostic(
            "trailing_edge_open", "info",
            f"open (blunt) trailing edge, gap {props.te_gap:.6g} c, kept as data; meshers need "
            "an O-grid or an explicit closure",
            data={"gap": props.te_gap, "te_angle_deg": props.te_angle_deg},
        ))
    out.append(_cfd_te_hint(props))
    out.append(Diagnostic(
        "leading_edge", "info",
        f"leading edge by {le.method}; radius {props.le_radius:.6g} c "
        f"({props.le_radius_method})",
        data={"method": le.method, "radius": props.le_radius, "point": props.le_point,
              "radius_method": props.le_radius_method},
    ))
    return props, out
