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
    "CheckSettings",
    "GeometryProperties",
    "SurfaceCurve",
    "check_geometry",
    "geometry_properties",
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
    """Radius of the osculating circle of the spline at the leading edge (0 for a corner)."""
    max_thickness: float
    x_max_thickness: float
    max_camber: float
    """Signed: negative for a section whose mean line lies mostly below the chord."""
    x_max_camber: float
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
    le_r = 0.0 if le.method == "sharp_corner" else float(1.0 / abs(sp.curvature(le.s)))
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
        f"leading edge by {le.method}; radius {props.le_radius:.6g} c",
        data={"method": le.method, "radius": props.le_radius, "point": props.le_point},
    ))
    return props, out
