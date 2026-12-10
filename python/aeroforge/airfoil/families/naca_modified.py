"""NACA 4-digit-modified, 16-series and reflexed 5-digit airfoils.

Sources
-------
* 4-digit-modified thickness ([NACA-R492] printed pp. 340-342; [NASA-TM4741] pp. 3-4):
  ``y = a0 sqrt(x) + a1 x + a2 x^2 + a3 x^3`` from the leading edge to the maximum thickness at
  ``x = m`` and ``y = d0 + d1 (1-x) + d2 (1-x)^2 + d3 (1-x)^3`` aft of it, for t/c = 0.20 and
  scaled linearly with t/c. Conditions (TM-4741 pp. 3-4): ``y = 0.10, dy/dx = 0`` at ``x = m``;
  LE radius ``a0^2/2``; radius of curvature at ``m`` equal on both parts (TM-4741 states it as
  ``R = (1-m)^2 / [2 d1 (1-m) - 0.588]``); ``y(1) = d0 = 0.002``; TE slope magnitude ``d1(m)``
  from the table 0.200/0.234/0.315/0.465/0.700 for m = 0.2/0.3/0.4/0.5/0.6. The constants a1-a3,
  d2, d3 are obtained here by solving those linear conditions (exactly; the tests check every
  condition to 1e-12 and TM-4741's radius expression).
* Leading-edge index ``I`` ([NACA-R492] p. 340; [NASA-TM4741] p. 4): 0 sharp, 3 one-fourth, 6
  normal (``a0 = 0.2969``), 9 three times the normal radius; ``R_le = 0.5 (0.2969 (t/c)/0.2 *
  I/6)^2``, i.e. ``a0 = 0.2969 I/6``, except ``I = 9`` which is ``a0 = 0.2969 sqrt(3)``
  (TM-4741: "I = 9 cannot be used in this equation").
* 16-series ([NASA-TM4741] p. 4): the 4-digit-modified form with ``I = 4``, ``m = 0.5`` (NACA
  16-012 = NACA 0012-45) and the a = 1.0 mean line (:func:`aeroforge.airfoil.naca6.mean_line_a`,
  with the TM-4741 p. 8 erratum corrected).
* Reflexed 5-digit mean lines ([NACA-R537] printed p. 522, Table I): ``y'' = k1 (x-m)`` on the
  nose and ``k2 (x-m)`` on the tail, ``y = k1/6 [(x-m)^3 - (k2/k1)(1-m)^3 x - m^3 x + m^3]``
  (nose) and ``k1/6 [(k2/k1)(x-m)^3 - (k2/k1)(1-m)^3 x - m^3 x + m^3]`` (tail),
  ``k2/k1 = [3(m-p)^2 - m^3]/(1-m)^3`` with p the position of maximum camber and m the junction
  (R537 notation; TM-4741 calls these m and r and misprints k2/k1, see the tests).
  ``m`` and ``k1`` (for c_l,i = 0.3) are Table I values; ``k1`` scales linearly with c_l,i.
* 4-digit thickness used with the reflexed lines ([NACA-R460] printed pp. 4-5; [NASA-TM4741]
  p. 3): ``y = (t/0.2)(0.2969 sqrt(x) - 0.1260 x - 0.3516 x^2 + 0.2843 x^3 - 0.1015 x^4)``.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from functools import lru_cache

import numpy as np

from aeroforge.airfoil.naca6 import mean_line_a
from aeroforge.airfoil.types import (
    SectionCoordinates,
    combine_normal,
    cosine_stations,  # noqa: F401  (part of this module's namespace; used by callers)
    monotonicity_warnings,
    require_finite,
    resolve_stations,
)

SOURCES_4M = ("NACA-R492", "NASA-TM4741", "NASA-TMX3284")
SOURCES_16 = (*SOURCES_4M, "NACA-R824")
SOURCES_5R = ("NACA-R537", "NACA-R460", "NASA-TM4741")

D0 = 0.002
"""TE ordinate of the t/c = 0.20 form ([NASA-TM4741] p. 4)."""

D1_TABLE: dict[float, float] = {0.2: 0.200, 0.3: 0.234, 0.4: 0.315, 0.5: 0.465, 0.6: 0.700}
"""TE slope magnitude d1 against position of maximum thickness m ([NASA-TM4741] p. 4, from R492)."""

A0_NORMAL = 0.2969
"""a0 of the normal (I = 6) leading edge, the 4-digit value ([NACA-R460])."""

TM4741_RADIUS_CONSTANT = 0.588
"""Constant in TM-4741's radius of curvature at m, ``(1-m)^2 / (2 d1 (1-m) - 0.588)``."""


def a0_from_le_index(index: float) -> float:
    """a0 of the t/c = 0.20 form for leading-edge index ``I`` ([NASA-TM4741] p. 4).

    ``a0 = 0.2969 I/6`` for ``0 <= I < 9``; ``I = 9`` is ``0.2969 sqrt(3)`` (three times the normal
    radius). Values between 8 and 9 (exclusive) have no published meaning and raise.
    """
    if index == 9:
        return A0_NORMAL * math.sqrt(3.0)
    if not (0.0 <= index <= 8.0):
        raise ValueError("leading-edge index must be in [0, 8] or exactly 9")
    return A0_NORMAL * index / 6.0


@dataclass(frozen=True)
class FourDigitModified:
    """Coefficients of a NACA 4-digit-modified thickness form (t/c = 0.20 basis).

    Ordinates are ``scale * y20(x)`` with ``scale = (t/c)/0.20``.
    """

    thickness: float
    x_max: float
    a: tuple[float, float, float, float]
    d: tuple[float, float, float, float]

    @property
    def scale(self) -> float:
        return self.thickness / 0.2

    @property
    def leading_edge_radius(self) -> float:
        """``(a0 (t/c)/0.2)^2 / 2`` ([NASA-TM4741] p. 3)."""
        return 0.5 * (self.a[0] * self.scale) ** 2

    @property
    def te_half_thickness(self) -> float:
        return self.d[0] * self.scale

    def half_thickness(self, x: np.ndarray | float) -> tuple[np.ndarray, np.ndarray]:
        """Ordinate y_t and slope dy_t/dx at x/c in [0, 1] (slope +inf at x = 0 if a0 > 0)."""
        x = np.atleast_1d(np.asarray(x, dtype=float))
        if np.any((x < 0.0) | (x > 1.0)):
            raise ValueError("x/c must lie in [0, 1]")
        a0, a1, a2, a3 = self.a
        d0, d1, d2, d3 = self.d
        sq = np.sqrt(x)
        front = x < self.x_max
        u = 1.0 - x
        y = np.where(
            front, a0 * sq + x * (a1 + x * (a2 + x * a3)), d0 + u * (d1 + u * (d2 + u * d3))
        )
        with np.errstate(divide="ignore"):
            yp_front = np.where(
                x > 0.0, 0.5 * a0 / np.where(x > 0.0, sq, 1.0), np.inf if a0 > 0 else a1
            )
        yp_front = yp_front + a1 + x * (2.0 * a2 + 3.0 * a3 * x)
        if a0 > 0:
            yp_front = np.where(x > 0.0, yp_front, np.inf)
        yp_aft = -(d1 + u * (2.0 * d2 + 3.0 * d3 * u))
        slope = np.where(front, yp_front, yp_aft)
        return self.scale * y, self.scale * slope


@lru_cache(maxsize=256)
def four_digit_modified(
    thickness: float,
    le_index: float = 6.0,
    x_max: float = 0.3,
    *,
    a0: float | None = None,
    d1: float | None = None,
) -> FourDigitModified:
    """Solve the 4-digit-modified constants from the defining conditions.

    Parameters
    ----------
    thickness
        t/c (fraction), 0 < t/c < 0.4.
    le_index
        Leading-edge index I (ignored when ``a0`` is given).
    x_max
        Position of maximum thickness m (0.2 ... 0.6 for the tabulated d1).
    a0, d1
        Explicit values instead of the index rule and the d1 table (as the TM X-3284 program's
        inputs LER and D1 allow).
    """
    require_finite(thickness=thickness, le_index=le_index, x_max=x_max, a0=a0, d1=d1)
    if not (0.0 < thickness < 0.4):
        raise ValueError("thickness ratio must be in (0, 0.4)")
    m = float(x_max)
    if not (0.0 < m < 1.0):
        raise ValueError("x_max must be in (0, 1)")
    if d1 is None:
        key = round(m, 10)
        if key not in D1_TABLE:
            raise ValueError(
                f"d1 is tabulated only for m in {sorted(D1_TABLE)}; pass d1= explicitly"
            )
        d1 = D1_TABLE[key]
    a0v = a0_from_le_index(le_index) if a0 is None else float(a0)
    u = 1.0 - m
    # aft: y(u) = d0 + d1 u + d2 u^2 + d3 u^3 with y(U) = 0.1, y'(U) = 0
    d2, d3 = np.linalg.solve(
        np.array([[u * u, u**3], [2.0 * u, 3.0 * u * u]]), np.array([0.1 - D0 - d1 * u, -d1])
    )
    ypp = 2.0 * d2 + 6.0 * d3 * u  # d2y/dx2 = d2y/du2
    # front: y(m) = 0.1, y'(m) = 0, y''(m) = ypp
    sm = math.sqrt(m)
    a1, a2, a3 = np.linalg.solve(
        np.array([[m, m * m, m**3], [1.0, 2.0 * m, 3.0 * m * m], [0.0, 2.0, 6.0 * m]]),
        np.array([0.1 - a0v * sm, -0.5 * a0v / sm, ypp + 0.25 * a0v / (m * sm)]),
    )
    form = FourDigitModified(
        thickness=float(thickness),
        x_max=m,
        a=(a0v, float(a1), float(a2), float(a3)),
        d=(D0, float(d1), float(d2), float(d3)),
    )
    _check_positive(form)
    return form


def _check_positive(form: FourDigitModified) -> None:
    """Raise if the half-thickness is not positive on (0, 1] (verification VD-09).

    The defining conditions fix the constants for any ``0 < m < 1``, ``d1``, ``a0``, but only the
    tabulated ``d1(m)`` (m = 0.2-0.6) were "chosen ... to avoid reversals of curvature"
    ([NASA-TM4741] p. 4). With other values the solved polynomials can cross zero. The test is
    exact: front part, ``y/√x = a0 + a1 s + a2 s^3 + a3 s^5`` with ``s = √x`` must have no root
    in ``(0, √m)``; aft part, ``d0 + d1 u + d2 u^2 + d3 u^3`` (``u = 1 - x``) none in
    ``[0, 1 - m)``. Both are positive at ``x = m`` (y = 0.1), so no root means ``y > 0``.
    """
    a0, a1, a2, a3 = form.a
    d0, d1, d2, d3 = form.d
    m = form.x_max

    def roots_in(coeffs_low_first: list[float], lo: float, hi: float) -> list[float]:
        r = np.roots(coeffs_low_first[::-1])
        r = r[np.abs(r.imag) <= 1e-12 * max(1.0, float(np.max(np.abs(r))))].real
        return [float(v) for v in r if lo < v < hi]

    bad = [v * v for v in roots_in([a0, a1, 0.0, a2, 0.0, a3], 0.0, math.sqrt(m))]
    bad += [1.0 - v for v in roots_in([d0, d1, d2, d3], 0.0, 1.0 - m)]
    if bad:
        x = np.linspace(0.0, 1.0, 2001)
        y = form.half_thickness(x)[0]
        i = int(np.argmin(y))
        raise ValueError(
            f"NACA 4-digit-modified form with x_max = {m:g}, d1 = {d1:g}, a0 = {a0:g} has a "
            f"half-thickness that crosses zero near x/c = {min(bad):.4f} (min y/c = {y[i]:.4g} "
            f"at x/c = {x[i]:.4f} for t/c = {form.thickness:g}); outside the domain of the "
            "TM-4741 form, whose tabulated d1(m), m = 0.2-0.6, were chosen to avoid reversals "
            "of curvature (NASA TM-4741 p. 4)"
        )


def naca4_half_thickness(x: np.ndarray | float, thickness: float) -> tuple[np.ndarray, np.ndarray]:
    """NACA 4-digit thickness ([NACA-R460]; [NASA-TM4741] p. 3), ordinate and slope.

    Kept private to the reflexed 5-digit sections here; the general 4-digit generator lives in
    ``aeroforge.geometry`` (feat/geometry).
    """
    x = np.atleast_1d(np.asarray(x, dtype=float))
    require_finite(x=x, thickness=thickness)
    s = thickness / 0.2
    sq = np.sqrt(x)
    y = s * (0.2969 * sq - 0.1260 * x - 0.3516 * x**2 + 0.2843 * x**3 - 0.1015 * x**4)
    with np.errstate(divide="ignore"):
        yp = s * (
            0.5 * 0.2969 / sq - 0.1260 - 2 * 0.3516 * x + 3 * 0.2843 * x**2 - 4 * 0.1015 * x**3
        )
    return y, yp


# ------------------------------------------------------------------------------------------
# Reflexed 5-digit mean lines
# ------------------------------------------------------------------------------------------
R537_TABLE_I_REFLEXED: dict[int, tuple[float, float, float]] = {
    2: (0.10, 0.1300, 51.99),
    3: (0.15, 0.2170, 15.793),
    4: (0.20, 0.3180, 6.520),
    5: (0.25, 0.4410, 3.191),
}
"""Second designation digit P -> (p, m, k1 at c_l,i = 0.3), [NACA-R537] Table I (lines 221-251)."""


def k2_over_k1(p: float, m: float) -> float:
    """``[3(m-p)^2 - m^3]/(1-m)^3`` ([NACA-R537] p. 522; p = max-camber position, m = junction)."""
    return (3.0 * (m - p) ** 2 - m**3) / (1.0 - m) ** 3


def reflexed_mean_line(
    x: np.ndarray | float, p: float, m: float, k1: float
) -> tuple[np.ndarray, np.ndarray]:
    """Reflexed 5-digit mean line ordinate and slope ([NACA-R537] p. 522)."""
    x = np.atleast_1d(np.asarray(x, dtype=float))
    require_finite(x=x, p=p, m=m, k1=k1)
    r = k2_over_k1(p, m)
    om3 = (1.0 - m) ** 3
    nose = x < m
    y = np.where(
        nose,
        (x - m) ** 3 - r * om3 * x - m**3 * x + m**3,
        r * (x - m) ** 3 - r * om3 * x - m**3 * x + m**3,
    )
    s = np.where(nose, 3.0 * (x - m) ** 2, 3.0 * r * (x - m) ** 2) - r * om3 - m**3
    return k1 / 6.0 * y, k1 / 6.0 * s


def reflexed_line_from_designation(digits: str) -> tuple[float, float, float]:
    """``(p, m, k1)`` of the reflexed line ``L P 1`` (e.g. ``"231"``), k1 scaled to c_l,i = 0.15 L."""
    if not re.fullmatch(r"[0-9][2-5]1", digits):
        raise ValueError(
            "reflexed 5-digit mean lines are tabulated for L P 1 with P = 2..5 ([NACA-R537])"
        )
    cl = 0.15 * int(digits[0])
    p, m, k1 = R537_TABLE_I_REFLEXED[int(digits[1])]
    return p, m, k1 * cl / 0.3


# ------------------------------------------------------------------------------------------
# Sections
# ------------------------------------------------------------------------------------------
def naca4_modified_section(
    thickness: float,
    le_index: float = 6.0,
    x_max: float = 0.3,
    *,
    a0: float | None = None,
    d1: float | None = None,
    stations: np.ndarray | int = 100,
    name: str | None = None,
) -> SectionCoordinates:
    """Symmetric NACA 4-digit-modified section (e.g. 0012-64: t = 0.12, I = 6, m = 0.4).

    ``a0`` and ``d1`` override the LE-index rule and the d1 table, as in
    :func:`four_digit_modified` (the TM X-3284 program takes them as inputs).
    """
    x = resolve_stations(stations)
    form = four_digit_modified(float(thickness), float(le_index), float(x_max), a0=a0, d1=d1)
    yt, _ = form.half_thickness(x)
    zero = np.zeros_like(x)
    upper, lower = combine_normal(x, yt, zero, zero)
    if name is None:
        name = f"NACA 00{round(100 * thickness):02d}-{le_index:g}{round(10 * x_max):d}"
        if a0 is not None or d1 is not None:
            name += f" (a0={form.a[0]:g}, d1={form.d[1]:g})"
    return SectionCoordinates(
        name, x, upper, lower, sources=SOURCES_4M, warnings=monotonicity_warnings(x, upper, lower)
    )


def naca16_section(
    thickness: float,
    cl_i: float = 0.0,
    *,
    stations: np.ndarray | int = 100,
    name: str | None = None,
) -> SectionCoordinates:
    """NACA 16-series section: 4-digit-modified (I = 4, m = 0.5) plus the a = 1.0 mean line.

    The thickness is laid off normal to the mean line ([NASA-TM4741] p. 9) except over the last
    :func:`sixteen_te_blend_length` of chord, where the direction is blended linearly to the
    chord normal (AeroForge convention, verification VD-01). Reason: the a = 1 line's slope is
    infinite at the trailing edge (``(c_li/4π) ln(1 - x)``) and the 16-series TE is open
    (``y_t(1) = 0.002 (t/c)/0.2``), so the exact normal puts the TE points at
    ``(1 ± y_t(1), 0)``, the TE base along the chord, and folds the lower surface (its radius of
    curvature falls below ``y_t``). The [NASA-TMX3284] listing does the same (label 330,
    ``Z1 = -10**10`` at x = 1). The PDAS naca456 program instead takes the slope as 0 at the end
    stations (``MeanLine6``, ``|1 - x| < 1e-7``), i.e. lays the TE thickness perpendicular to the
    chord; the blend gives the same TE points, ``(1, y_c(1) ± y_t(1))``, and keeps x strictly
    monotone on both surfaces between the nose region and the TE.
    """
    require_finite(thickness=thickness, cl_i=cl_i)
    x = resolve_stations(stations)
    form = four_digit_modified(float(thickness), 4.0, 0.5)
    yt, _ = form.half_thickness(x)
    yc, dyc = mean_line_a(x, 1.0, float(cl_i))
    if cl_i == 0.0:
        upper, lower = combine_normal(x, yt, yc, dyc)
    else:
        length = sixteen_te_blend_length(float(thickness), float(cl_i))
        delta = np.clip((1.0 - x) / length, 0.0, 1.0) * np.arctan(dyc)
        sd, cd = np.sin(delta), np.cos(delta)
        upper = np.column_stack([x - yt * sd, yc + yt * cd])
        lower = np.column_stack([x + yt * sd, yc - yt * cd])
    label = name or f"NACA 16-{round(10 * cl_i):d}{round(100 * thickness):02d}"
    return SectionCoordinates(
        label, x, upper, lower, sources=SOURCES_16, warnings=monotonicity_warnings(x, upper, lower)
    )


_TE_GRID = np.unique(
    np.concatenate(
        [1.0 - np.logspace(-13.0, math.log10(0.95), 6000), np.linspace(0.05, 1.0, 4001)[:-1]]
    )
)


@lru_cache(maxsize=1024)
def sixteen_te_blend_length(thickness: float, cl_i: float) -> float:
    """Chord length L over which the 16-series thickness direction is blended (VD-01).

    The direction angle is ``w(x) δ(x)`` with ``tan δ = dy_c/dx`` and ``w = min(1, (1 - x)/L)``.
    L is the smallest of ``y_t(1)·1.1^k`` (k = 0, 1, ...) for which both surfaces satisfy
    ``dx_surface/dx > 0`` on a dense grid (log-spaced down to 1 - x = 1e-13), evaluated from the
    analytic derivatives: ``x_u' = 1 - y_t' sin δ_e - y_t cos δ_e δ_e'`` and
    ``x_l' = 1 + y_t' sin δ_e + y_t cos δ_e δ_e'``, with ``δ' = y_c''/(1 + y_c'^2)`` and
    ``y_c'' = -(c_li/4π)/(x(1 - x))``. Monotone derivatives make the surfaces monotone at any
    stations. For t/c = 0.12, c_li = 0.2, L = y_t(1) = 0.0012.
    """
    require_finite(thickness=thickness, cl_i=cl_i)
    form = four_digit_modified(thickness, 4.0, 0.5)
    x = _TE_GRID
    yt, dyt = form.half_thickness(x)
    k = cl_i / (4.0 * math.pi)
    yp = k * (np.log1p(-x) - np.log(x))
    ypp = -k / (x * (1.0 - x))
    d = np.arctan(yp)
    dd = ypp / (1.0 + yp * yp)
    length = form.te_half_thickness
    while length < 0.5:
        inside = (1.0 - x) < length
        w = np.where(inside, (1.0 - x) / length, 1.0)
        de = w * d
        dde = np.where(inside, -d / length, 0.0) + w * dd
        sd, cd = np.sin(de), np.cos(de)
        if (
            np.min(1.0 - dyt * sd - yt * cd * dde) > 0.0
            and np.min(1.0 + dyt * sd + yt * cd * dde) > 0.0
        ):
            return float(length)
        length *= 1.1
    raise ValueError(f"no monotone TE blend found for t/c = {thickness:g}, c_li = {cl_i:g}")


def naca5_reflexed_section(
    designation: str, *, stations: np.ndarray | int = 100
) -> SectionCoordinates:
    """Reflexed NACA 5-digit section ``L P 1 TT`` (e.g. ``"23112"``) with 4-digit thickness."""
    d = designation.strip().upper().replace("NACA", "").strip()
    if not re.fullmatch(r"[0-9]{5}", d) or d[2] != "1":
        raise ValueError("expected a reflexed 5-digit designation L P 1 T T, e.g. '23112'")
    thickness = int(d[3:]) / 100.0
    if not (0.0 < thickness < 0.4):
        raise ValueError(
            f"thickness digits {d[3:]!r} give t/c = {thickness:g}; must be in (0, 0.4) as for the "
            "other families (VD-04)"
        )
    p, m, k1 = reflexed_line_from_designation(d[:3])
    x = resolve_stations(stations)
    yt, _ = naca4_half_thickness(x, thickness)
    yc, dyc = reflexed_mean_line(x, p, m, k1)
    upper, lower = combine_normal(x, yt, yc, dyc)
    return SectionCoordinates(
        f"NACA {d}",
        x,
        upper,
        lower,
        sources=SOURCES_5R,
        warnings=monotonicity_warnings(x, upper, lower),
    )


_FOUR_MOD = re.compile(r"^00([0-9]{2})-([0-9])([0-9])$")
_SIXTEEN = re.compile(r"^16-([0-9])([0-9]{2})$")


def naca_modified(designation: str, *, stations: np.ndarray | int = 100) -> SectionCoordinates:
    """Section from ``"0012-64"`` (4-digit-modified), ``"16-212"`` or a reflexed ``"23112"``."""
    d = designation.strip().upper().replace("NACA", "").strip()
    if m := _FOUR_MOD.match(d):
        return naca4_modified_section(
            int(m.group(1)) / 100.0,
            float(m.group(2)),
            int(m.group(3)) / 10.0,
            stations=stations,
            name=f"NACA {d}",
        )
    if m := _SIXTEEN.match(d):
        return naca16_section(
            int(m.group(2)) / 100.0, int(m.group(1)) / 10.0, stations=stations, name=f"NACA {d}"
        )
    if re.fullmatch(r"[0-9]{2}1[0-9]{2}", d):
        return naca5_reflexed_section(d, stations=stations)
    raise ValueError(
        f"not a 4-digit-modified (00TT-IM), 16-series (16-LTT) or reflexed 5-digit designation: {designation!r}"
    )
