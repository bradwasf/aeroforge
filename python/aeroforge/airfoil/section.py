"""Section properties, thickness tables and discretisation-error estimates (design §2.6).

**Section moments of area** (:func:`section_properties`). The section is the region bounded by
the arc-length cubic spline of the coordinates (:class:`LoopSpline`) and, for an open trailing
edge, the straight base segment from the last to the first point. Green's theorem turns each
area integral into a contour integral (counter-clockwise contour, Selig order):

    A = ∮ x dy,  ∫∫x dA = ½∮ x² dy,  ∫∫y dA = −½∮ y² dx,
    ∫∫x² dA = ⅓∮ x³ dy,  ∫∫y² dA = −⅓∮ y³ dx,  ∫∫xy dA = ½∮ x²y dy.

On each spline interval the integrands are polynomials of degree ≤ 11 in ``s``, so 6-point
Gauss–Legendre quadrature per interval is exact for the spline (no quadrature error; only the
spline's own interpolation error of the data). The base segment is integrated exactly the same
way. Second moments are reported about the centroid, in the coordinates' axes (``ixx`` = ∫∫(y −
ȳ)² dA, bending about the chord-parallel axis), with the principal values and the angle of the
first principal axis. **Thin-wall (skin) properties** per unit skin thickness use the contour
length: ``perimeter = ∮ ds`` and ``skin_ixx = ∮ (y − ȳ_s)² ds`` etc. about the contour centroid
(XFOIL GDES ``BEND`` lists the same two families; implemented independently).

**Thickness table** (:func:`thickness_table`): upper and lower y, thickness and camber at equal
x (the AeroForge definition used everywhere in this package) at the NACA report stations
([NACA-R460] table stations) or at user stations.

**Error estimates** (:func:`property_estimates`). Every property is computed on the spline of
the data (spacing h) and again on two interleaved half-density subsets, the even-indexed and the
odd-indexed points (spacing 2h; the trailing-edge points and the sample nearest the leading edge
are always kept). With ``e = max(|P(2h, even) − P(h)|, |P(2h, odd) − P(h)|)`` the estimate is
Roache's two-grid grid-convergence index with order 1 assumed and factor of safety 3
([NASA-NPARC-GCI], summarising Roache 1994: Fs = 3.0 for two-grid comparisons):

    error = 3·e/(2¹ − 1) = 3·e.

Why this form. Order 1 is the lowest order measured among the reported properties (the x of
maximum camber of a NACA 4-digit section sits on the mean line's curvature jump, where spline
slopes converge at first order). Both interleaved subsets are needed because a nested subset
shares every second node with the full set: an error tied to a shared node (the curvature jump
landing on one) is the same at h and 2h and invisible to one nested difference. A third,
every-fourth-point level gives the observed order ``p = log₂(e₂/e₁)`` (``e₁``, ``e₂`` the
successive even-chain differences), reported for information only (``order``; None when the
differences change sign). The first version used the three-level index with Fs = 1.25 and the
observed order; it underestimated the error of 32 of 138 NACA test cases and was replaced
(validation report, T22-06 follow-up). The estimate is for the difference between ``P(h)`` and
the property of the smooth curve the data sample, assuming the data are exact samples of it; it
does not include errors in the data themselves (rounding in the file). Properties that are exact
functions of the kept points (``te_gap``) have error 0.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from typing import Any

import numpy as np

from aeroforge.airfoil.checks import geometry_properties, thickness_camber
from aeroforge.airfoil.diagnostics import jsonable
from aeroforge.airfoil.normalise import LoopSpline, find_leading_edge, normalise_coordinates

__all__ = [
    "NACA_STATIONS",
    "PropertyEstimate",
    "SectionProperties",
    "property_estimates",
    "section_properties",
    "thickness_table",
]

#: Chordwise stations of the NACA ordinate tables ([NACA-R460], [NACA-R824]).
NACA_STATIONS: tuple[float, ...] = (
    0.0, 0.0125, 0.025, 0.05, 0.075, 0.1, 0.15, 0.2, 0.25, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9,
    0.95, 1.0,
)

_GL6 = np.polynomial.legendre.leggauss(6)


@dataclass(frozen=True)
class SectionProperties:
    """Solid-section and thin-wall properties (chord units of the input frame)."""

    area: float
    centroid_x: float
    centroid_y: float
    ixx: float
    """∫∫(y − ȳ)² dA (about the centroidal axis parallel to x)."""
    iyy: float
    """∫∫(x − x̄)² dA."""
    ixy: float
    """∫∫(x − x̄)(y − ȳ) dA."""
    i1: float
    """Larger principal second moment."""
    i2: float
    principal_angle_rad: float
    """Angle from +x to the axis of ``i1`` (counter-clockwise), in (−π/2, π/2]."""
    perimeter: float
    skin_centroid_x: float
    skin_centroid_y: float
    skin_ixx: float
    """∮(y − ȳ_s)² ds per unit skin thickness."""
    skin_iyy: float
    skin_ixy: float

    def to_dict(self) -> dict[str, Any]:
        return jsonable(asdict(self))


def _contour_nodes(p: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Points, derivatives d/dσ and weights of an exact quadrature of the closed contour."""
    sp = LoopSpline(p)
    g, w = _GL6
    a, b = sp.s[:-1, None], sp.s[1:, None]
    s = (0.5 * (b - a) * g[None, :] + 0.5 * (a + b)).ravel()
    ww = (0.5 * (b - a) * w[None, :]).ravel()
    r, r1 = sp(s), sp(s, 1)
    p0, pn = p[0], p[-1]
    if np.hypot(*(p0 - pn)) > 0.0:  # base segment last → first point, σ ∈ [0, 1]
        t = 0.5 * (g + 1.0)
        rb = pn[None, :] + t[:, None] * (p0 - pn)[None, :]
        r = np.vstack([r, rb])
        r1 = np.vstack([r1, np.tile(p0 - pn, (len(t), 1))])
        ww = np.concatenate([ww, 0.5 * w])
    return r, r1, ww


def section_properties(coords: np.ndarray) -> SectionProperties:
    """Section properties of a Selig loop (module docstring); any frame, any scale."""
    p = np.asarray(coords, dtype=float)
    r, r1, w = _contour_nodes(p)
    x, y = r[:, 0], r[:, 1]
    dx, dy = r1[:, 0], r1[:, 1]
    A = float(np.sum(w * x * dy))
    sx = float(np.sum(w * 0.5 * x * x * dy))  # ∫∫ x dA
    sy = float(-np.sum(w * 0.5 * y * y * dx))  # ∫∫ y dA
    ixx0 = float(-np.sum(w * y**3 * dx) / 3.0)
    iyy0 = float(np.sum(w * x**3 * dy) / 3.0)
    ixy0 = float(np.sum(w * 0.5 * x * x * y * dy))
    if A < 0:  # clockwise input: flip signs so that A > 0
        A, sx, sy, ixx0, iyy0, ixy0 = -A, -sx, -sy, -ixx0, -iyy0, -ixy0
    xc, yc = sx / A, sy / A
    ixx = ixx0 - A * yc * yc
    iyy = iyy0 - A * xc * xc
    ixy = ixy0 - A * xc * yc
    mean = 0.5 * (ixx + iyy)
    rad = math.hypot(0.5 * (ixx - iyy), ixy)
    i1, i2 = mean + rad, mean - rad
    # thin wall
    ds = np.hypot(dx, dy) * w
    per = float(np.sum(ds))
    xs, ys = float(np.sum(x * ds) / per), float(np.sum(y * ds) / per)
    return SectionProperties(
        area=A, centroid_x=xc, centroid_y=yc, ixx=ixx, iyy=iyy, ixy=ixy, i1=i1, i2=i2,
        principal_angle_rad=_principal_angle(ixx, iyy, ixy) if rad > 0 else 0.0,
        perimeter=per, skin_centroid_x=xs, skin_centroid_y=ys,
        skin_ixx=float(np.sum((y - ys) ** 2 * ds)), skin_iyy=float(np.sum((x - xs) ** 2 * ds)),
        skin_ixy=float(np.sum((x - xs) * (y - ys) * ds)),
    )


def _principal_angle(ixx: float, iyy: float, ixy: float) -> float:
    """Angle θ of the axis about which the second moment is largest.

    The moment about an axis at angle θ from +x is ``I(θ) = ixx cos²θ + iyy sin²θ −
    2 ixy sinθ cosθ``; its stationary points satisfy ``tan 2θ = −2ixy/(ixx − iyy)``.
    """
    th = 0.5 * math.atan2(-2.0 * ixy, ixx - iyy)

    def moment(t: float) -> float:
        c, s = math.cos(t), math.sin(t)
        return ixx * c * c + iyy * s * s - 2.0 * ixy * s * c

    if moment(th + 0.5 * math.pi) > moment(th):
        th += 0.5 * math.pi
    while th > 0.5 * math.pi:
        th -= math.pi
    while th <= -0.5 * math.pi:
        th += math.pi
    return th


def thickness_table(coords: np.ndarray, stations: Any = NACA_STATIONS) -> list[dict[str, float]]:
    """Rows ``{x, x_used, y_upper, y_lower, thickness, camber}`` at ``stations`` (chord units of
    the input frame, which should be normalised; stations beyond the shorter surface's TE x
    are clipped to it and ``x_used`` says so)."""
    p = np.asarray(coords, dtype=float)
    sp = LoopSpline(p)
    le = find_leading_edge(p, sp)
    xs = np.asarray(stations, dtype=float)
    yu, yl, xu = thickness_camber(sp, le, xs)
    return [{"x": float(a), "x_used": float(b), "y_upper": float(u), "y_lower": float(v),
             "thickness": float(u - v), "camber": float(0.5 * (u + v))}
            for a, b, u, v in zip(xs, xu, yu, yl, strict=True)]


@dataclass(frozen=True)
class PropertyEstimate:
    value: float
    error: float | None
    """Estimated discretisation error (module docstring); None if not estimable."""
    order: float | None
    """Observed order from the even chain h, 2h, 4h (information only)."""
    levels: tuple[float, float, float, float] | None
    """Values at h, 2h (even subset), 2h (odd subset), 4h."""

    def to_dict(self) -> dict[str, Any]:
        return jsonable(asdict(self))


def _flat(p: np.ndarray, stations: Any) -> dict[str, float]:
    gp = geometry_properties(p)
    sec = section_properties(p)
    out = {k: float(getattr(gp, k)) for k in (
        "max_thickness", "x_max_thickness", "max_camber", "x_max_camber", "le_radius",
        "te_gap", "te_angle_deg")}
    out.update({k: float(v) for k, v in asdict(sec).items()})
    for row in thickness_table(p, stations):
        out[f"thickness_at_{row['x']:g}"] = row["thickness"]
        out[f"camber_at_{row['x']:g}"] = row["camber"]
    return out


def _subset(p: np.ndarray, step: int, offset: int = 0) -> np.ndarray:
    sp = LoopSpline(p)
    j = find_leading_edge(p, sp).index
    idx = set(range(offset, len(p), step)) | {0, len(p) - 1, j}
    return p[sorted(idx)]


#: Factor of safety for the two-grid estimate ([NASA-NPARC-GCI]).
SAFETY_FACTOR = 3.0

#: Minimum points per surface at the coarsest level (4h) for an estimate.
MIN_POINTS_PER_SURFACE = 8


def property_estimates(
    coords: np.ndarray, *, stations: Any = NACA_STATIONS, normalise: bool = True
) -> dict[str, PropertyEstimate]:
    """Every property with its Richardson discretisation-error estimate (module docstring).

    ``normalise=True`` normalises each point set (spline LE, chord line) before measuring, as
    the importer does; ``False`` measures in the given frame.
    """
    p = np.asarray(coords, dtype=float)
    norm = (lambda q: normalise_coordinates(q)[0]) if normalise else (lambda q: q)
    fine = _flat(norm(p), stations)
    j = find_leading_edge(p, LoopSpline(p)).index
    n_up, n_lo = j + 1, len(p) - j
    if min(n_up, n_lo) // 4 < MIN_POINTS_PER_SURFACE:
        return {k: PropertyEstimate(v, None, None, None) for k, v in fine.items()}
    even = _flat(norm(_subset(p, 2)), stations)
    odd = _flat(norm(_subset(p, 2, 1)), stations)
    coarse = _flat(norm(_subset(p, 4)), stations)
    out = {}
    for k, v in fine.items():
        lv = (v, even[k], odd[k], coarse[k])
        e1, e2 = even[k] - v, coarse[k] - even[k]
        order = (math.log2(abs(e2 / e1)) if e1 != 0.0 and e2 != 0.0 and (e1 > 0) == (e2 > 0)
                 else None)
        err = 0.0 if k == "te_gap" else SAFETY_FACTOR * max(abs(e1), abs(odd[k] - v))
        out[k] = PropertyEstimate(v, err, order, lv)
    return out
