"""Shape edits ``deflect_flap``, ``move_highpoints`` and ``smooth`` (design §2.4, D-027).

Each function takes Selig-ordered coordinates and returns ``(coords, diagnostics)``. The
definitions below are re-implementations of the *described* behaviour of XFOIL 6.99 GDES
(``xgdes.f`` ``FLAP``, ``xgeom.f`` ``SSS``, ``xtcam.f`` ``HIPNT``, read as a specification;
GPL code not copied) or, for ``smooth``, an AeroForge construction stated here.

deflect_flap(x_hinge, y_hinge, delta)
    Rigid rotation of the flap part about the hinge ``h`` by ``delta`` (rad, trailing edge
    down positive: clockwise, ``x' = x_h + Δx cos δ + Δy sin δ``, ``y' = y_h − Δx sin δ +
    Δy cos δ``, as XFOIL). The hinge must lie inside the section. The surface on the outside
    of the bend (upper for δ > 0) **opens**: it is broken at the foot ``P_f`` of the
    perpendicular from the hinge, ``(r(s) − h)·r'(s) = 0``, and the gap is filled with the
    circular arc of radius ``|P_f − h|`` from ``R(P_f)`` to ``P_f``. The arc is tangent to the
    surface at both ends because the radius is normal to the surface at ``P_f`` (G¹ join).
    The inside surface **closes**: the two points ``P_1`` (fixed side) and ``P_2`` (flap side)
    at the same distance ``rho`` from the hinge whose radii include the angle ``|δ|`` are found
    (so ``R(P_2) = P_1`` exactly); the surface between them, which the rotation would push
    inside the fixed part, is trimmed and ``P_1`` becomes a corner. This is XFOIL ``SSS``'s
    definition of the break points (equal radii, included angle δ; δ = 0 gives the foot).
    Samples closer than 0.2 × the local spacing to a break point are dropped (XFOIL ``FLAP``
    calls ``SCHECK`` with the same 0.2). Refused: hinge outside the section
    (``flap_hinge_outside``), |δ| > π/2, a deflection whose closing break would pass the
    trailing edge or the leading edge (``flap_overlap_unresolved``), and any result that
    self-intersects. The point count changes; the TE gap is unchanged (rigid rotation).

move_highpoints(x_thickness, x_camber)
    XFOIL ``HIGH``: thickness and camber are split at equal chord-line x (as all AeroForge
    thickness/camber edits); each distribution is slid along x by the monotone cubic map
    ``m`` through ``(0, 0)``, ``(x_old, x_new)``, ``(x_end, x_end)`` with the slopes XFOIL's
    ``SPLINA`` gives three points (end segments' slopes at the ends, their average in the
    middle), so ``t_new(m(x)) = t(x)``; the y of every point is rebuilt at its own x
    (x unchanged, as XFOIL). ``x_old`` is AeroForge's measured high point (vertical thickness
    and mean line at equal x on the spline), XFOIL's ``GETMAX`` on its own split; both are
    the same definition. A map that is not strictly increasing is refused. The LE radius
    scales by ``x_old/x_new`` (thickness move: ``t_new(x) ≈ t(x·x_old/x_new)`` near x = 0);
    the trailing-edge points and the LE are kept exactly.

smooth(x_from, x_to, surface="both")  — AeroForge construction
    On each selected surface, ``y(x)`` (chord frame) for ``x_from < x < x_to`` is replaced by
    the quintic Hermite interpolant of ``y, y', y''`` of the input spline at ``x_from`` and
    ``x_to``. Preserved exactly: every point outside the region (so the TE gap and the LE),
    the x of every point, and C² continuity at both region ends. A quintic has at most three
    inflections, so wiggles inside the region are removed. Shape-change bound for smooth
    input: ``|y − H₅y| ≤ (L/2)⁶ max|y⁽⁶⁾| / 6!`` with ``L = x_to − x_from`` (Hermite
    remainder ``y⁽⁶⁾(ξ)(x − a)³(x − b)³/6!``); the actual max |Δy| is reported. Refused:
    ``x_from < 0.01`` (the nose, where y(x) is singular), ``x_to`` at or beyond the surface's
    trailing-edge x (would move the TE point), ``x_from ≥ x_to``.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np
from scipy.optimize import brentq

from aeroforge.airfoil.checks import (
    CAMBER_RESOLUTION,
    SurfaceCurve,
    geometry_properties,
    self_intersections,
)
from aeroforge.airfoil.diagnostics import Diagnostic, jsonable
from aeroforge.airfoil.normalise import LoopSpline, find_leading_edge

__all__ = ["SMOOTH_X_MIN", "deflect_flap", "move_highpoints", "smooth"]

#: Smallest x/c a smoothing region may start at (policy: y(x) has an infinite slope at the LE).
SMOOTH_X_MIN = 0.01
#: Drop samples closer than this fraction of the local spacing to a flap break (XFOIL SCHECK).
_STOL = 0.2


def _err(code: str, msg: str, **data: Any) -> Exception:
    # EditRejectedError lives in edits.py (which imports this module); raised there by name.
    from aeroforge.airfoil.edits import EditRejectedError

    return EditRejectedError(code, msg, data=data or None)


# ======================================================================================
# deflect_flap
# ======================================================================================
def _rot(p: np.ndarray, h: np.ndarray, d: float) -> np.ndarray:
    """XFOIL FLAP rotation: clockwise by ``d`` about ``h``."""
    c, s = math.cos(d), math.sin(d)
    q = np.atleast_2d(p) - h
    return np.column_stack([h[0] + q[:, 0] * c + q[:, 1] * s, h[1] - q[:, 0] * s + q[:, 1] * c])


def _inside(p: np.ndarray, h: np.ndarray) -> bool:
    """Winding number of the closed polygon about ``h`` (TE closed by a straight segment)."""
    q = p - h
    a = np.arctan2(q[:, 1], q[:, 0])
    da = np.diff(np.concatenate([a, a[:1]]))
    da = (da + math.pi) % (2 * math.pi) - math.pi
    return abs(float(da.sum())) > math.pi


def _foot(sp: LoopSpline, h: np.ndarray, s0: float, lo: float, hi: float) -> float:
    """Distance minimum of ``|r(s) − h|`` (``g = (r − h)·r' = 0`` with g' > 0) nearest ``s0``."""

    def g(s: float) -> float:
        return float(np.dot(sp(s) - h, sp(s, 1)))

    step = max((hi - lo) / 400.0, 1e-9)
    gs = g(s0)
    # g < 0: distance decreases with s → root ahead; g > 0 → behind
    a = s0
    direction = 1.0 if gs < 0 else -1.0
    for _ in range(2000):
        b = min(max(a + direction * step, lo), hi)
        gb = g(b)
        if (gb > 0) != (gs > 0) or gb == 0.0:
            lo_, hi_ = (a, b) if a < b else (b, a)
            return float(brentq(g, lo_, hi_, xtol=1e-15 * sp.length, rtol=1e-15))
        if b in (lo, hi):
            break
        a, gs = b, gb
    raise _err("flap_hinge_outside", "no point on the surface where the hinge radius is normal "
               "to it (hinge too far from the surface)")


def _radius_point(sp: LoopSpline, h: np.ndarray, s_f: float, s_end: float, rho: float) -> float:
    def f(s: float) -> float:
        return float(np.hypot(*(sp(s) - h))) - rho

    a, b = (s_f, s_end) if s_f < s_end else (s_end, s_f)
    return float(brentq(f, a, b, xtol=1e-15 * sp.length, rtol=1e-15))


def _monotone_end(sp: LoopSpline, h: np.ndarray, s_f: float, s_end: float) -> float:
    """Last parameter from ``s_f`` toward ``s_end`` up to which |r − h| increases."""
    s = np.linspace(s_f, s_end, 2001)
    d = np.hypot(*(sp(s) - h).T)
    bad = np.nonzero(np.diff(d) <= 0.0)[0]
    return float(s[bad[0]]) if bad.size else float(s_end)


def _local_ds(sp: LoopSpline, s: float) -> float:
    i = int(np.clip(np.searchsorted(sp.s, s), 1, len(sp.s) - 1))
    return float(sp.s[i] - sp.s[i - 1])


def deflect_flap(p: np.ndarray, xh: float, yh: float, delta: float
                 ) -> tuple[np.ndarray, list[Diagnostic]]:
    if abs(delta) > 0.5 * math.pi:
        raise _err("invalid_edit", "deflect_flap: |delta| must be ≤ π/2 rad")
    h = np.array([xh, yh], dtype=float)
    if delta == 0.0:
        return p.copy(), [Diagnostic("flap_deflected", "info", "zero deflection: unchanged",
                                     data={"delta_rad": 0.0})]
    if not _inside(p, h):
        raise _err("flap_hinge_outside", f"flap hinge ({xh:g}, {yh:g}) is not inside the "
                   "section (external hinges are not supported)")
    sp = LoopSpline(p)
    le = find_leading_edge(p, sp)
    L = sp.length
    upper = SurfaceCurve(sp, le.s, 0.0)
    lower = SurfaceCurve(sp, le.s, L)
    s_up0 = float(upper.s_at_x(np.array([xh]))[0])
    s_lo0 = float(lower.s_at_x(np.array([xh]))[0])
    margin = 1e-9 * L
    # opening surface: upper for TE-down (δ > 0), lower for TE-up
    open_upper = delta > 0
    # per surface: (s range lo, hi), TE end parameter, LE end parameter
    surf = {
        "upper": dict(lo=0.0 + margin, hi=le.s - margin, te=0.0, le=le.s, s0=s_up0),
        "lower": dict(lo=le.s + margin, hi=L - margin, te=L, le=le.s, s0=s_lo0),
    }
    o_name, c_name = ("upper", "lower") if open_upper else ("lower", "upper")
    o, c = surf[o_name], surf[c_name]

    # ---- opening side: foot of the perpendicular
    s_f = _foot(sp, h, o["s0"], o["lo"], o["hi"])
    pf = sp(s_f)
    rho_f = float(np.hypot(*(pf - h)))

    # ---- closing side: equal radii, included angle |δ|
    s_c = _foot(sp, h, c["s0"], c["lo"], c["hi"])
    rho_c = float(np.hypot(*(sp(s_c) - h)))
    te_lim = _monotone_end(sp, h, s_c, c["te"])
    le_lim = _monotone_end(sp, h, s_c, c["le"])
    rho_max = min(float(np.hypot(*(sp(te_lim) - h))), float(np.hypot(*(sp(le_lim) - h))))

    def pts_at(rho: float) -> tuple[float, float]:
        return (_radius_point(sp, h, s_c, le_lim, rho), _radius_point(sp, h, s_c, te_lim, rho))

    def angle(rho: float) -> float:
        s1, s2 = pts_at(rho)
        a, b = sp(s1) - h, sp(s2) - h
        return math.atan2(abs(a[0] * b[1] - a[1] * b[0]), float(np.dot(a, b)))

    ad = abs(delta)
    if not rho_max > rho_c or angle(rho_max * (1 - 1e-12)) < ad:
        raise _err("flap_overlap_unresolved", "the deflection is too large for this hinge: the "
                   "closing-side break would pass the trailing or leading edge",
                   rho_max=rho_max)
    rho = float(brentq(lambda r: angle(r) - ad, rho_c * (1 + 1e-14) + 1e-300,
                       rho_max * (1 - 1e-12), xtol=1e-15, rtol=1e-15))
    s1, s2 = pts_at(rho)  # s1 fixed side, s2 flap side
    p1, p2 = sp(s1), sp(s2)
    miss = float(np.hypot(*(_rot(p2, h, delta)[0] - p1)))
    if miss > 1e-9 * L:
        raise _err("flap_overlap_unresolved", f"closing break points do not map onto each other "
                   f"({miss:.2e}); hinge/deflection geometry not supported")

    s_all = sp.s
    n = len(p)
    ds_o, ds_c = _local_ds(sp, s_f), _local_ds(sp, s1)
    dropped = 0

    def near(i: int, q: np.ndarray, ds: float) -> bool:
        return bool(np.hypot(*(p[i] - q)) < _STOL * ds)

    # arc: R(P_f) → P_f in loop order for the upper surface (TE side first)
    n_seg = max(1, math.ceil(ad * rho_f / ds_o))
    th = np.linspace(delta, 0.0, n_seg + 1)  # rotation angle applied to P_f
    arc = np.vstack([_rot(pf, h, t)[0] for t in th])

    out: list[np.ndarray] = []
    # indices of samples by role
    if open_upper:
        flap_up = [i for i in range(n) if s_all[i] < s_f]
        fixed_up = [i for i in range(n) if s_f < s_all[i] <= le.s]
        fixed_lo = [i for i in range(n) if le.s < s_all[i] < s1]
        flap_lo = [i for i in range(n) if s_all[i] > s2]
        trimmed = [i for i in range(n) if s1 <= s_all[i] <= s2]
        for i in flap_up:
            if near(i, pf, ds_o):
                dropped += 1
                continue
            out.append(_rot(p[i], h, delta)[0])
        out.extend(arc)
        for i in fixed_up:
            if near(i, pf, ds_o):
                dropped += 1
                continue
            out.append(p[i])
        for i in fixed_lo:
            if near(i, p1, ds_c):
                dropped += 1
                continue
            out.append(p[i])
        out.append(p1)
        for i in flap_lo:
            if near(i, p2, ds_c):
                dropped += 1
                continue
            out.append(_rot(p[i], h, delta)[0])
    else:
        flap_up = [i for i in range(n) if s_all[i] < s2]
        trimmed = [i for i in range(n) if s2 <= s_all[i] <= s1]
        fixed_up = [i for i in range(n) if s1 < s_all[i] <= le.s]
        fixed_lo = [i for i in range(n) if le.s < s_all[i] < s_f]
        flap_lo = [i for i in range(n) if s_all[i] > s_f]
        for i in flap_up:
            if near(i, p2, ds_c):
                dropped += 1
                continue
            out.append(_rot(p[i], h, delta)[0])
        out.append(p1)
        for i in fixed_up:
            if near(i, p1, ds_c):
                dropped += 1
                continue
            out.append(p[i])
        for i in fixed_lo:
            if near(i, pf, ds_o):
                dropped += 1
                continue
            out.append(p[i])
        out.extend(arc[::-1])
        for i in flap_lo:
            if near(i, pf, ds_o):
                dropped += 1
                continue
            out.append(_rot(p[i], h, delta)[0])
    q = np.vstack(out)
    # zero-length segments can only come from coincident break/arc points: drop exact repeats
    keep = np.concatenate([[True], np.hypot(*np.diff(q, axis=0).T) > 0.0])
    q = q[keep]
    hits = self_intersections(q, limit=1)
    if hits:
        raise _err("self_intersection", "the deflected section self-intersects (the flap "
                   "collides with the fixed part); reduce the deflection or move the hinge",
                   segments=list(hits[0]))
    data = {
        "hinge": [xh, yh], "delta_rad": delta, "delta_deg": math.degrees(delta),
        "gap_surface": o_name, "gap_break": pf.tolist(), "gap_radius": rho_f,
        "gap_arc_points": int(n_seg + 1), "gap_break_s": s_f, "overlap_surface": c_name,
        "overlap_breaks_s": [s1, s2],
        "overlap_breaks": [p1.tolist(), p2.tolist()], "overlap_radius": rho,
        "overlap_trimmed_points": len(trimmed), "overlap_trimmed_arc_length": abs(s2 - s1),
        "dropped_near_break": dropped, "n_points_before": n, "n_points_after": len(q),
    }
    return q, [Diagnostic(
        "flap_deflected", "info",
        f"flap deflected {math.degrees(delta):+.4g}° about ({xh:g}, {yh:g}): {o_name} surface "
        f"opened at ({pf[0]:.6f}, {pf[1]:.6f}) with an arc of radius {rho_f:.6g}; "
        f"{c_name} surface trimmed between ({p1[0]:.6f}, {p1[1]:.6f}) and "
        f"({p2[0]:.6f}, {p2[1]:.6f}) ({len(trimmed)} points removed)",
        data=jsonable(data))]


def _move_normal(p: np.ndarray, q: np.ndarray, new_y: np.ndarray, frame) -> np.ndarray:
    """Input points moved along the chord normal to local ordinate ``new_y``; the chordwise
    position is untouched. When the chord normal is within 1e-14 rad of +y (a normalised
    input, whose re-solved spline LE differs from the origin by round-off) it is taken as +y
    exactly, so x is bit-identical (the change is ≤ 1e-14·|Δy|)."""
    dy = (new_y - q[:, 1]) * frame.chord
    ey = np.asarray(frame.ey, dtype=float)
    if abs(ey[0]) <= 1e-14 and ey[1] > 0:
        ey = np.array([0.0, 1.0])
    out = p + np.outer(dy, ey)
    out[dy == 0.0] = p[dy == 0.0]
    return out


# ======================================================================================
# move_highpoints
# ======================================================================================
def _splina_map(x0: float, xo: float, xn: float, x1: float):
    """Cubic Hermite map through (x0, x0), (xo, xn), (x1, x1); slopes as XFOIL SPLINA."""
    k1 = (xn - x0) / (xo - x0)
    k2 = (x1 - xn) / (x1 - xo)
    xs = np.array([x0, xo, x1])
    ys = np.array([x0, xn, x1])
    ds = np.array([k1, 0.5 * (k1 + k2), k2])

    def m(x: np.ndarray, nu: int = 0) -> np.ndarray:
        x = np.asarray(x, dtype=float)
        j = np.clip(np.searchsorted(xs, x, side="right") - 1, 0, 1)
        a, b = xs[j], xs[j + 1]
        hh = b - a
        t = (x - a) / hh
        ya, yb, da, db = ys[j], ys[j + 1], ds[j] * hh, ds[j + 1] * hh
        if nu == 0:
            h00 = 2 * t**3 - 3 * t**2 + 1
            h10 = t**3 - 2 * t**2 + t
            h01 = -2 * t**3 + 3 * t**2
            h11 = t**3 - t**2
            return h00 * ya + h10 * da + h01 * yb + h11 * db
        d00 = 6 * t**2 - 6 * t
        d10 = 3 * t**2 - 4 * t + 1
        d01 = -6 * t**2 + 6 * t
        d11 = 3 * t**2 - 2 * t
        return (d00 * ya + d10 * da + d01 * yb + d11 * db) / hh

    return m


def _inverse(m, y: np.ndarray, x0: float, x1: float) -> np.ndarray:
    """Inverse of a strictly increasing map on [x0, x1] (bisection-safeguarded Newton)."""
    y = np.clip(np.asarray(y, dtype=float), x0, x1)
    lo = np.full_like(y, x0)
    hi = np.full_like(y, x1)
    x = y.copy()
    for _ in range(100):
        f = m(x) - y
        lo = np.where(f < 0, x, lo)
        hi = np.where(f > 0, x, hi)
        d = m(x, 1)
        xn = x - f / np.where(d > 0, d, 1.0)
        bad = (xn <= lo) | (xn >= hi) | ~np.isfinite(xn)
        xn = np.where(bad, 0.5 * (lo + hi), xn)
        if np.max(np.abs(xn - x)) <= 1e-15:
            x = xn
            break
        x = xn
    return x


def move_highpoints(p: np.ndarray, x_t: float | None, x_c: float | None,
                    frame) -> tuple[np.ndarray, list[Diagnostic]]:
    """``frame`` is the edits module's chord frame of ``p`` (to_local / to_global)."""
    q = frame.to_local(p)
    sp = LoopSpline(q)
    le = find_leading_edge(q, sp)
    up, lo = SurfaceCurve(sp, le.s, 0.0), SurfaceCurve(sp, le.s, sp.length)
    pr = geometry_properties(q)
    x_end = float(max(q[0, 0], q[-1, 0]))
    on_upper = sp.s <= le.s

    def tc(z: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        yu, yl = up.at_x(z)[:, 1], lo.at_x(z)[:, 1]
        return 0.5 * (yu + yl), 0.5 * (yu - yl)

    x = q[:, 0].copy()
    z_t = x.copy()
    z_c = x.copy()
    data: dict[str, Any] = {"frame": "chord line (normalised)"}
    for key, target, old in (("thickness", x_t, pr.x_max_thickness),
                             ("camber", x_c, pr.x_max_camber)):
        if target is None:
            continue
        if key == "camber" and not pr.x_max_camber_defined:
            raise _err("invalid_edit", "move_highpoints: the section has no resolved camber "
                       f"high point (|max camber| {abs(pr.max_camber):.3g} ≤ "
                       f"{CAMBER_RESOLUTION:g} c)")
        if not 0.0 < target < x_end:
            raise _err("invalid_edit", f"move_highpoints: x_{key} must be in (0, {x_end:.6g})")
        m = _splina_map(0.0, old, target, x_end)
        grid = np.linspace(0.0, x_end, 20001)
        if not np.all(m(grid, 1) > 0.0):
            raise _err("invalid_edit", f"move_highpoints: moving the {key} high point from "
                       f"{old:.4g} to {target:.4g} gives a non-monotone x map (XFOIL's cubic "
                       "map folds); move it in smaller steps", x_old=old, x_new=target)
        z = _inverse(m, x, 0.0, x_end)
        if key == "thickness":
            z_t = z
        else:
            z_c = z
        data[key] = {"x_old": old, "x_new": target, "le_radius_factor_expected":
                     old / target if key == "thickness" else None}
    cam, _ = tc(z_c)
    _, half = tc(z_t)
    new_y = np.where(on_upper, cam + half, cam - half)
    res = _move_normal(p, q, new_y, frame)
    res[[0, -1]] = p[[0, -1]]  # trailing-edge points kept exactly
    return res, [Diagnostic(
        "highpoints_moved", "info",
        "high points moved along x (XFOIL HIGH map): "
        + "; ".join(f"{k} {data[k]['x_old']:.4f} → {data[k]['x_new']:.4f}"
                    for k in ("thickness", "camber") if k in data),
        data=jsonable(data))]


# ======================================================================================
# smooth
# ======================================================================================
def _quintic(a: float, b: float, ya: tuple[float, float, float],
             yb: tuple[float, float, float]):
    """Quintic with value, slope, curvature ``ya`` at ``a`` and ``yb`` at ``b``."""
    L = b - a
    A = np.array([
        [1, 0, 0, 0, 0, 0], [0, 1, 0, 0, 0, 0], [0, 0, 2, 0, 0, 0],
        [1, 1, 1, 1, 1, 1], [0, 1, 2, 3, 4, 5], [0, 0, 2, 6, 12, 20],
    ], dtype=float)
    rhs = np.array([ya[0], ya[1] * L, ya[2] * L * L, yb[0], yb[1] * L, yb[2] * L * L])
    coef = np.linalg.solve(A, rhs)

    def f(x: np.ndarray) -> np.ndarray:
        t = (np.asarray(x, dtype=float) - a) / L
        return np.polyval(coef[::-1], t)

    return f


def _derivs(sp: LoopSpline, s: float) -> tuple[float, float, float]:
    r, d1, d2 = sp(s), sp(s, 1), sp(s, 2)
    xs, ys = float(d1[0]), float(d1[1])
    xss, yss = float(d2[0]), float(d2[1])
    return float(r[1]), ys / xs, (yss * xs - xss * ys) / xs**3


def smooth(p: np.ndarray, x_from: float, x_to: float, surface: str, frame
           ) -> tuple[np.ndarray, list[Diagnostic]]:
    if not x_from < x_to:
        raise _err("invalid_edit", "smooth: x_from must be < x_to")
    if x_from < SMOOTH_X_MIN:
        raise _err("invalid_edit", f"smooth: x_from must be ≥ {SMOOTH_X_MIN} (y(x) is singular "
                   "at the leading edge; the LE is never smoothed)")
    q = frame.to_local(p)
    sp = LoopSpline(q)
    le = find_leading_edge(q, sp)
    new_y = q[:, 1].copy()
    data: dict[str, Any] = {"x_from": x_from, "x_to": x_to, "surface": surface,
                            "frame": "chord line (normalised)"}
    msgs = []
    for name, s_te in (("upper", 0.0), ("lower", sp.length)):
        if surface not in (name, "both"):
            continue
        cur = SurfaceCurve(sp, le.s, s_te)
        te_i = 0 if name == "upper" else len(q) - 1
        if x_to >= q[te_i, 0]:
            raise _err("invalid_edit", f"smooth: x_to must be < the {name} trailing-edge x "
                       f"({q[te_i, 0]:.6g}); the TE gap is never changed by smooth")
        sa, sb = (float(v) for v in cur.s_at_x(np.array([x_from, x_to])))
        f = _quintic(x_from, x_to, _derivs(sp, sa), _derivs(sp, sb))
        idx = np.nonzero(((sp.s <= le.s) if name == "upper" else (sp.s > le.s))
                         & (q[:, 0] > x_from) & (q[:, 0] < x_to))[0]
        new = f(q[idx, 0])
        dy = new - q[idx, 1]
        new_y[idx] = new
        data[name] = {"points": len(idx), "max_abs_dy": float(np.max(np.abs(dy))) if idx.size
                      else 0.0}
        msgs.append(f"{name}: {len(idx)} points, max |Δy| {data[name]['max_abs_dy']:.3g} c")
    res = _move_normal(p, q, new_y, frame)
    diags = [Diagnostic("smoothed", "info",
                        f"smoothed x ∈ ({x_from:g}, {x_to:g}) by the C² quintic blend: "
                        + "; ".join(msgs), data=jsonable(data))]
    if not any(data.get(k, {}).get("points", 0) for k in ("upper", "lower")):
        diags.append(Diagnostic("smooth_no_points", "warning",
                                "no sample lies inside the smoothing region; unchanged"))
    return res, diags

