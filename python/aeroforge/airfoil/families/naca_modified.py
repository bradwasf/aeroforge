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
from aeroforge.airfoil.types import SectionCoordinates, combine_normal, cosine_stations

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
    return FourDigitModified(
        thickness=float(thickness),
        x_max=m,
        a=(a0v, float(a1), float(a2), float(a3)),
        d=(D0, float(d1), float(d2), float(d3)),
    )


def naca4_half_thickness(x: np.ndarray | float, thickness: float) -> tuple[np.ndarray, np.ndarray]:
    """NACA 4-digit thickness ([NACA-R460]; [NASA-TM4741] p. 3), ordinate and slope.

    Kept private to the reflexed 5-digit sections here; the general 4-digit generator lives in
    ``aeroforge.geometry`` (feat/geometry).
    """
    x = np.atleast_1d(np.asarray(x, dtype=float))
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
def _stations(stations: np.ndarray | int) -> np.ndarray:
    if isinstance(stations, (int, np.integer)):
        return cosine_stations(int(stations))
    x = np.asarray(stations, dtype=float)
    if x.ndim != 1 or x.size < 3 or x[0] != 0.0 or x[-1] != 1.0 or np.any(np.diff(x) <= 0.0):
        raise ValueError("stations must be ascending from 0 to 1 with at least 3 values")
    return x


def naca4_modified_section(
    thickness: float,
    le_index: float = 6.0,
    x_max: float = 0.3,
    *,
    stations: np.ndarray | int = 100,
    name: str | None = None,
) -> SectionCoordinates:
    """Symmetric NACA 4-digit-modified section (e.g. 0012-64: t = 0.12, I = 6, m = 0.4)."""
    x = _stations(stations)
    form = four_digit_modified(float(thickness), float(le_index), float(x_max))
    yt, _ = form.half_thickness(x)
    zero = np.zeros_like(x)
    upper, lower = combine_normal(x, yt, zero, zero)
    label = name or f"NACA 00{round(100 * thickness):02d}-{le_index:g}{round(10 * x_max):d}"
    return SectionCoordinates(label, x, upper, lower, sources=SOURCES_4M)


def naca16_section(
    thickness: float,
    cl_i: float = 0.0,
    *,
    stations: np.ndarray | int = 100,
    name: str | None = None,
) -> SectionCoordinates:
    """NACA 16-series section: 4-digit-modified (I = 4, m = 0.5) plus the a = 1.0 mean line."""
    x = _stations(stations)
    yt, _ = four_digit_modified(float(thickness), 4.0, 0.5).half_thickness(x)
    yc, dyc = mean_line_a(x, 1.0, float(cl_i))
    upper, lower = combine_normal(x, yt, yc, dyc)
    label = name or f"NACA 16-{round(10 * cl_i):d}{round(100 * thickness):02d}"
    return SectionCoordinates(label, x, upper, lower, sources=SOURCES_16)


def naca5_reflexed_section(
    designation: str, *, stations: np.ndarray | int = 100
) -> SectionCoordinates:
    """Reflexed NACA 5-digit section ``L P 1 TT`` (e.g. ``"23112"``) with 4-digit thickness."""
    d = designation.strip().upper().replace("NACA", "").strip()
    if not re.fullmatch(r"[0-9]{5}", d) or d[2] != "1":
        raise ValueError("expected a reflexed 5-digit designation L P 1 T T, e.g. '23112'")
    p, m, k1 = reflexed_line_from_designation(d[:3])
    x = _stations(stations)
    yt, _ = naca4_half_thickness(x, int(d[3:]) / 100.0)
    yc, dyc = reflexed_mean_line(x, p, m, k1)
    upper, lower = combine_normal(x, yt, yc, dyc)
    return SectionCoordinates(f"NACA {d}", x, upper, lower, sources=SOURCES_5R)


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
