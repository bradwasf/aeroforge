"""NACA 6- and 6A-series airfoil sections by the conformal-mapping method.

Thickness forms
---------------
The basic symmetric 6-series forms are defined by two functions of the circle-plane angle φ,
ψ(φ) and ε(φ), through the Theodorsen mapping ([NACA-R411]; [NACA-R452] eqs. 13-14;
[NACA-R824] eqs. 7-13, printed pp. 8-9). With ``z' = a·exp(ψ + iθ)``, ``θ = φ - ε`` and the
Joukowski transformation ``ζ = z' + a²/z'``::

    x = 2a cosh ψ cos θ,      y = 2a sinh ψ sin θ          ([NACA-R824] eq. 7 ff.)

One set of ψ and ε per family "can be multiplied by a constant factor to obtain airfoils of
various thickness-chord ratios" ([NASA-TMX3069] p. 4; [NASA-TM4741] p. 5). The procedure of
[NASA-TM4741] p. 5 is followed: the stored functions are mapped, the maximum thickness ratio is
determined, ψ and ε are multiplied by the ratio of the desired to the computed value, and this
is repeated until the thickness ratio converges; "any residual difference … is eliminated by
linearly scaling the y ordinate". AeroForge iterates to a relative residual of 1e-12 instead of
TM-4741's 0.01 % (both are reported). The ψ/ε data are in :mod:`aeroforge.airfoil._naca6_data`
(provenance there). Chord: the distance between the φ = 0 (leading edge) and φ = π points;
the mapping parameter is a = 1 (it cancels in x/c, y/c).

Interpolation (an AeroForge choice, documented in docs/modules/airfoil-geometry.md): ψ and ε
are interpolated between the 201 stored points with periodic cubic splines over the full circle
(ψ extended evenly and ε oddly about φ = 0 and φ = π, as the symmetric section requires), and the
mapping above is evaluated exactly; ordinates at a requested x/c are found by solving x(φ) = x/c.
[NASA-TM4741]'s tilted-ellipse leading-edge fairing (p. 5) is **not** applied: it was introduced
because interpolating the mapped points was not smooth near the nose, which this formulation
avoids. The PDAS naca456 oracle does not apply it either.

Mean lines
----------
a-series ([NACA-R824] p. 6, loading definition; equation as in [NASA-TM4741] p. 8 with the
erratum corrected — the first logarithm is natural, not base 2, as in the ``ALOG`` of the
[NASA-TMX3284] listing lines A2600-A2740)::

    y/c = c_li/[2π(a+1)] · { 1/(1-a)[½(a-x)² ln|a-x| - ½(1-x)² ln(1-x) + ¼(1-x)² - ¼(a-x)²]
                             - x ln x + g - h x }
    g = -1/(1-a)·[a²(½ ln a - ¼) + ¼],   h = 1/(1-a)·[½(1-a)² ln(1-a) - ¼(1-a)²] + g

with the limits a = 0 (g = -¼, h = -½) and a = 1, ``y/c = -c_li/(4π)[(1-x)ln(1-x) + x ln x]``
([NASA-TMX3284] listing label 320, lines A2910-A2970; [NASA-TM4741] p. 8 misprints this as
``c_li/(4π)(1-x)² ln(1-x)``). The 6A "a = 0.8 (modified)" line follows the [NASA-TMX3284]
listing lines A3270-A3420: the a = 0.8 ordinates and slopes multiplied by 0.97948 and, where that
slope is ≤ -0.24521 c_li, replaced by ``y = 0.24521 c_li (1 - x)``.

Sections combine thickness and camber normal to the mean line ([NACA-R824] eqs. 1-4).
"""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from dataclasses import dataclass
from functools import cache

import numpy as np
from scipy.interpolate import CubicSpline
from scipy.optimize import minimize_scalar

from aeroforge.airfoil import _naca6_data as _data
from aeroforge.airfoil.types import (
    MAX_STATIONS,
    NumericalError,
    SectionCoordinates,
    combine_normal,
    finite_array,
    finite_cache,
    monotonicity_warnings,
    require_int,
    require_scalar,
    resolve_stations,
)

FAMILIES: tuple[str, ...] = _data.FAMILIES
"""Thickness families: 63, 64, 65, 66, 67 (6-series) and 63A, 64A, 65A (6A-series)."""

SOURCES: tuple[str, ...] = (
    "NACA-R411",
    "NACA-R452",
    "NACA-R824",
    "NASA-TMX3069",
    "NASA-TMX3284",
    "NASA-TM4741",
)

R824_THICKNESS_RANGE = (0.06, 0.21)
"""t/c range of the basic thickness forms tabulated in [NACA-R824] (6 % to 21 %)."""

SIX_A_MODIFIED_FACTOR = 0.97948
"""[NASA-TMX3284] listing line A3300: multiplier of the a = 0.8 line for the 6A mean line."""

SIX_A_TE_SLOPE = 0.24521
"""[NASA-TMX3284] listing lines A3390-A3420: |dy/dx| / c_li of the straight 6A trailing part."""

_TM4741_ITERATION_TOL = 1e-4  # "within 0.01 percent of the desired value" ([NASA-TM4741] p. 5)


# --------------------------------------------------------------------------------------------
# Mapping of the stored ψ/ε functions
# --------------------------------------------------------------------------------------------
class _Mapping:
    """Periodic-spline interpolants of ψ(φ) and ε(φ) and the exact Theodorsen-Joukowski map."""

    def __init__(self, psi: Sequence[float], eps: Sequence[float]) -> None:
        psi_a = np.asarray(psi, dtype=float)
        eps_a = np.asarray(eps, dtype=float)
        n = psi_a.size - 1
        phi = np.linspace(0.0, 2.0 * np.pi, 2 * n + 1)
        # even extension of ψ and odd extension of ε about φ = π (and hence about φ = 0)
        psi_ext = np.concatenate([psi_a, psi_a[-2::-1]])
        eps_ext = np.concatenate([eps_a, -eps_a[-2::-1]])
        self.psi = CubicSpline(phi, psi_ext, bc_type="periodic")
        self.eps = CubicSpline(phi, eps_ext, bc_type="periodic")

    def raw(self, phi: np.ndarray, k: float) -> tuple[np.ndarray, ...]:
        """Unnormalised X, Y and their φ-derivatives for scale factor k."""
        p = k * self.psi(phi)
        dp = k * self.psi(phi, 1)
        th = phi - k * self.eps(phi)
        dth = 1.0 - k * self.eps(phi, 1)
        ch, sh = np.cosh(p), np.sinh(p)
        c, s = np.cos(th), np.sin(th)
        big_x = 2.0 * ch * c
        big_y = 2.0 * sh * s
        dx = 2.0 * (dp * sh * c - ch * s * dth)
        dy = 2.0 * (dp * ch * s + sh * c * dth)
        return big_x, big_y, dx, dy


@dataclass(frozen=True)
class _Scaled:
    mapping: _Mapping
    k: float
    x0: float  # X at φ = 0 (leading edge)
    chord: float  # X(0) - X(π)

    @classmethod
    def build(cls, mapping: _Mapping, k: float) -> _Scaled:
        xs, _, _, _ = mapping.raw(np.array([0.0, np.pi]), k)
        return cls(mapping, k, float(xs[0]), float(xs[0] - xs[1]))

    def xy(self, phi: np.ndarray) -> tuple[np.ndarray, ...]:
        """x/c, y/c, dx/dφ, dy/dφ of the upper surface (φ in [0, π])."""
        big_x, big_y, dx, dy = self.mapping.raw(phi, self.k)
        return (self.x0 - big_x) / self.chord, big_y / self.chord, -dx / self.chord, dy / self.chord

    def max_half_thickness(self) -> tuple[float, float]:
        """(φ, y/c) at the maximum of the upper ordinate."""
        grid = np.linspace(0.0, np.pi, 2001)
        y = self.xy(grid)[1]
        i = int(np.argmax(y))
        lo, hi = grid[max(i - 1, 0)], grid[min(i + 1, grid.size - 1)]
        res = minimize_scalar(
            lambda p: -float(self.xy(np.array([p]))[1][0]),
            bounds=(lo, hi),
            method="bounded",
            options={"xatol": 1e-13},
        )
        return float(res.x), -float(res.fun)

    def phi_at(self, x: np.ndarray) -> np.ndarray:
        """Solve x(φ) = x for φ in [0, π] (vectorised bisection on a monotone bracket)."""
        grid = np.linspace(0.0, np.pi, 2001)
        xg = self.xy(grid)[0]
        if np.any(np.diff(xg) <= 0.0):
            raise ArithmeticError("x(φ) is not monotonic on the upper surface")
        x = np.asarray(x, dtype=float)
        j = np.clip(np.searchsorted(xg, x), 1, grid.size - 1)
        lo, hi = grid[j - 1].copy(), grid[j].copy()
        for _ in range(55):  # bracket width π/2000 · 2⁻⁵⁵ < 1e-19 rad
            mid = 0.5 * (lo + hi)
            right = self.xy(mid)[0] < x
            lo = np.where(right, mid, lo)
            hi = np.where(right, hi, mid)
        phi = 0.5 * (lo + hi)
        return np.where(x <= 0.0, 0.0, np.where(x >= 1.0, np.pi, phi))


@cache
def _mapping(family: str, stride: int = 1) -> _Mapping:
    return _Mapping(_data.PSI[family][::stride], _data.EPSILON[family][::stride])


def _check_family(family: str) -> str:
    if not isinstance(family, str):
        raise ValueError(f"family must be a string (got {family!r})")
    fam = family.upper()
    if fam not in FAMILIES:
        raise ValueError(
            f"unknown NACA 6/6A thickness family {family!r}; expected one of {FAMILIES}"
        )
    return fam


# --------------------------------------------------------------------------------------------
# Thickness forms
# --------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class ThicknessForm:
    """A NACA 6/6A basic thickness form of given thickness ratio (chord units).

    Attributes
    ----------
    family
        One of :data:`FAMILIES`.
    thickness
        Maximum thickness ratio t/c (fraction).
    scale_factor
        Final multiplier k of the stored ψ and ε.
    y_rescale
        TM-4741 final linear ordinate scale (desired / mapped t/c); 1 within the residual.
    iterations
        Number of TM-4741 iterations performed.
    tm4741_iterations
        Iterations TM-4741's own criterion (0.01 %) would have stopped at.
    x_max_thickness
        Chordwise position of maximum thickness.
    leading_edge_radius
        Radius of curvature at φ = 0 (chord units), from the interpolated ψ''(0) and ε'(0).
    numerical_error
        Numerical-error estimates of the generation step (see docs/modules/airfoil-geometry.md).
    """

    family: str
    thickness: float
    scale_factor: float
    y_rescale: float
    iterations: int
    tm4741_iterations: int
    x_max_thickness: float
    leading_edge_radius: float
    numerical_error: tuple[NumericalError, ...]
    _scaled: _Scaled

    def half_thickness(self, x: np.ndarray | float) -> tuple[np.ndarray, np.ndarray]:
        """Upper ordinate y_t(x) and slope dy_t/dx at chord stations x in [0, 1].

        The slope is +inf at x = 0 (round nose) and finite elsewhere.
        """
        x = np.atleast_1d(finite_array("x", x))
        if np.any((x < 0.0) | (x > 1.0)):
            raise ValueError("x/c must lie in [0, 1]")
        phi = self._scaled.phi_at(x)
        _, y, dx, dy = self._scaled.xy(phi)
        with np.errstate(divide="ignore", invalid="ignore"):
            slope = dy / dx
        slope = np.where(phi <= 0.0, np.inf, slope)
        # φ = π: the 6-series forms end in a cusp (slope → 0); the 6A data (ψ(π) > 0) close
        # with a rounded end whose tangent is vertical there.
        te_slope = -np.inf if self.family.endswith("A") else 0.0
        slope = np.where(phi >= np.pi, te_slope, slope)
        y = np.where((x <= 0.0) | (x >= 1.0), 0.0, y)
        return self.y_rescale * y, self.y_rescale * slope

    def upper_curve(self, n: int = 200) -> np.ndarray:
        """``(n+1, 2)`` points of the upper surface at uniform φ (LE → TE); n in [1, MAX_STATIONS]."""
        require_int(1, MAX_STATIONS, n=n)
        phi = np.linspace(0.0, np.pi, n + 1)
        x, y, _, _ = self._scaled.xy(phi)
        return np.column_stack([x, self.y_rescale * y])


def _interpolation_estimate(family: str, k: float, x_probe: np.ndarray) -> float:
    """Richardson-type estimate of the ψ/ε spline interpolation error in y/c.

    Ordinates from splines through every second stored point (h doubled) are compared with
    those from all points at the same scale factor; for a cubic spline (error ∝ h⁴) the error of
    the fine result is about |Δ|/15.
    """
    fine = _Scaled.build(_mapping(family, 1), k)
    coarse = _Scaled.build(_mapping(family, 2), k)
    yf = fine.xy(fine.phi_at(x_probe))[1]
    yc = coarse.xy(coarse.phi_at(x_probe))[1]
    return float(np.max(np.abs(yc - yf)) / 15.0)


def _data_rounding_bound(s: _Scaled) -> float:
    """Worst-case |Δy/c| if every stored ψ and ε were off by half a unit (5e-6) in one sense.

    Linearised: |∂Y/∂ψ| = 2 cosh ψ |sin θ|, |∂Y/∂ε| = 2 sinh ψ |cos θ|, both times k·5e-6,
    divided by the chord (the chord's own sensitivity is second order here and neglected).
    """
    phi = np.linspace(0.0, np.pi, 1001)
    p = s.k * s.mapping.psi(phi)
    th = phi - s.k * s.mapping.eps(phi)
    bound = 2.0 * np.cosh(p) * np.abs(np.sin(th)) + 2.0 * np.sinh(p) * np.abs(np.cos(th))
    return float(np.max(bound) * s.k * 5e-6 / s.chord)


@finite_cache(maxsize=256, scalars=("thickness", "rtol", "max_iter"))
def thickness_form(
    family: str, thickness: float, *, rtol: float = 1e-12, max_iter: int = 60
) -> ThicknessForm:
    """Basic thickness form of a NACA 6- or 6A-series family by the TM-4741 iteration.

    Parameters
    ----------
    family
        ``"63"`` … ``"67"``, ``"63A"``, ``"64A"`` or ``"65A"``.
    thickness
        Desired maximum thickness ratio t/c (fraction), 0 < t/c < 0.4.
    rtol
        Relative convergence tolerance on t/c (TM-4741 used 1e-4).
    max_iter
        Iteration cap; exceeding it raises instead of returning an unconverged form.

    Raises
    ------
    ValueError
        Unknown family, thickness outside (0, 0.4), or the iteration did not converge.
    """
    fam = _check_family(family)
    require_scalar(thickness=thickness, rtol=rtol)
    require_int(1, max_iter=max_iter)
    thickness, rtol, max_iter = float(thickness), float(rtol), int(max_iter)
    if not (0.0 < thickness < 0.4):
        raise ValueError("thickness ratio must be in (0, 0.4)")
    mapping = _mapping(fam)
    k = 1.0
    tm4741_iter = 0
    for it in range(1, max_iter + 1):
        s = _Scaled.build(mapping, k)
        _, ymax = s.max_half_thickness()
        t_now = 2.0 * ymax
        resid = t_now / thickness - 1.0
        if tm4741_iter == 0 and abs(resid) <= _TM4741_ITERATION_TOL:
            tm4741_iter = it
        if abs(resid) <= rtol:
            break
        k *= thickness / t_now
    else:
        raise ValueError(f"thickness iteration did not converge in {max_iter} iterations")
    phi_m, ymax = s.max_half_thickness()
    xm = float(s.xy(np.array([phi_m]))[0][0])
    y_rescale = thickness / (2.0 * ymax)

    # leading-edge radius: x ≈ x''φ²/2, y ≈ y'φ near φ = 0, so R = y'²/x''
    p0 = k * float(mapping.psi(0.0))
    d2p0 = k * float(mapping.psi(0.0, 2))
    dth0 = 1.0 - k * float(mapping.eps(0.0, 1))
    d2x_raw = 2.0 * (d2p0 * math.sinh(p0) - math.cosh(p0) * dth0**2)
    dy_raw = 2.0 * math.sinh(p0) * dth0
    r_le = (dy_raw * y_rescale) ** 2 / (-d2x_raw * s.chord)

    probe = np.concatenate([np.linspace(0.0, 0.05, 51)[1:], np.linspace(0.05, 1.0, 96)[1:-1]])
    errors = (
        NumericalError(
            "thickness_ratio",
            abs(resid),
            "1",
            "relative residual of the TM-4741 iteration before the final linear y-scaling",
        ),
        NumericalError(
            "ordinate",
            _interpolation_estimate(fam, k, probe),
            "c",
            "psi/eps spline interpolation: |y(201 pts) - y(101 pts)|/15 (cubic h^4), max over x",
        ),
        NumericalError(
            "ordinate_data_rounding_bound",
            _data_rounding_bound(s),
            "c",
            "worst case of +-5e-6 in every stored psi/eps value (linearised); not an estimate",
        ),
    )
    return ThicknessForm(
        family=fam,
        thickness=float(thickness),
        scale_factor=float(k),
        y_rescale=float(y_rescale),
        iterations=it,
        tm4741_iterations=tm4741_iter or it,
        x_max_thickness=xm,
        leading_edge_radius=float(r_le),
        numerical_error=errors,
        _scaled=s,
    )


# --------------------------------------------------------------------------------------------
# Mean lines
# --------------------------------------------------------------------------------------------
def _u2_log(u: np.ndarray) -> np.ndarray:
    """u² ln|u| with the limit 0 at u = 0."""
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(u == 0.0, 0.0, u * u * np.log(np.abs(u)))


def _u_log(u: np.ndarray) -> np.ndarray:
    """u ln|u| with the limit 0 at u = 0."""
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(u == 0.0, 0.0, u * np.log(np.abs(u)))


def mean_line_a(x: np.ndarray | float, a: float, cl_i: float) -> tuple[np.ndarray, np.ndarray]:
    """NACA 6-series a-series mean line: ordinate y/c and slope dy/dx.

    Parameters
    ----------
    x
        Chord stations x/c in [0, 1].
    a
        Chordwise extent of uniform loading, 0 ≤ a ≤ 1.
    cl_i
        Design (ideal) lift coefficient; ordinates are linear in it.

    Returns
    -------
    y, dydx
        The slope is +inf at x = 0 and, for a = 1, -inf at x = 1.
    """
    x = np.atleast_1d(finite_array("x", x))
    require_scalar(a=a, cl_i=cl_i)
    a, cl_i = float(a), float(cl_i)
    if np.any((x < 0.0) | (x > 1.0)):
        raise ValueError("x/c must lie in [0, 1]")
    if not (0.0 <= a <= 1.0):
        raise ValueError("a must lie in [0, 1]")
    omx = 1.0 - x
    with np.errstate(divide="ignore", invalid="ignore"):
        if a == 1.0:
            f1 = cl_i / (4.0 * np.pi)
            y = -f1 * (_u_log(omx) + _u_log(x))
            slope = np.log(omx) - np.log(x)
            return y, _scale_slope(f1, slope)
        oma = 1.0 - a
        if a == 0.0:
            g, h = -0.25, -0.5
        else:
            g = -(a * a * (0.5 * math.log(a) - 0.25) + 0.25) / oma
            h = (0.5 * oma * oma * math.log(oma) - 0.25 * oma * oma) / oma + g
        amx = a - x
        bracket = 0.5 * _u2_log(amx) - 0.5 * _u2_log(omx) + 0.25 * omx**2 - 0.25 * amx**2
        y = bracket / oma - _u_log(x) + g - h * x
        dbracket = -_u_log(amx) + _u_log(omx)
        slope = dbracket / oma - np.log(x) - 1.0 - h
    f = cl_i / (2.0 * np.pi * (a + 1.0))
    return f * y, _scale_slope(f, slope)


def _scale_slope(f: float, slope: np.ndarray) -> np.ndarray:
    """``f * slope`` with 0 * inf = 0 (a zero-lift line is flat, including its end slopes)."""
    if f == 0.0:
        return np.zeros_like(slope)
    return f * slope


def _six_a_switch() -> float:
    """First x where 0.97948 * (a = 0.8 slope) reaches -0.24521 (c_li = 1)."""
    from scipy.optimize import brentq

    def f(x: float) -> float:
        return SIX_A_MODIFIED_FACTOR * float(mean_line_a(x, 0.8, 1.0)[1][0]) + SIX_A_TE_SLOPE

    return float(brentq(f, 0.85, 0.91, xtol=1e-15))


SIX_A_SWITCH_X = _six_a_switch()
"""x/c (about 0.8744) aft of which the 6A mean line is the straight line 0.24521 c_li (1 - x)."""

SIX_A_ORDINATE_STEP = SIX_A_TE_SLOPE * (1.0 - SIX_A_SWITCH_X) - SIX_A_MODIFIED_FACTOR * float(
    mean_line_a(SIX_A_SWITCH_X, 0.8, 1.0)[0][0]
)
"""Jump in y/c per unit c_li at :data:`SIX_A_SWITCH_X` (straight line minus scaled curve)."""


def mean_line_6a_modified(x: np.ndarray | float, cl_i: float) -> tuple[np.ndarray, np.ndarray]:
    """The 6A-series "a = 0.8 (modified)" mean line: ordinate y/c and slope dy/dx.

    [NASA-TMX3284] listing lines A3300-A3420: the a = 0.8 line multiplied by 0.97948, replaced by
    ``y = 0.24521 c_li (1 - x)`` with slope ``-0.24521 c_li`` where the slope is <= -0.24521 c_li.
    The scaled a = 0.8 slope reaches that value at x = :data:`SIX_A_SWITCH_X` (~0.8744), has a
    minimum of about -0.2511 near x = 0.913 and rises again above -0.24521 aft of x ~ 0.95. The
    straight line is used from :data:`SIX_A_SWITCH_X` **to the trailing edge**, as the listing
    itself does: once a station has switched, line A3420 sets the flag ``IF6XA(L) = 1`` and line
    A3170 then sets ``TANTH = -5`` at every later station, so the test at A3390-A3410 holds to the
    trailing edge (printed pp. 20-21; verified on the page images). This agrees with
    [NASA-TM4741] p. 8 ("holding the slope of the mean line constant from about the
    85-percent-chord station to the trailing edge") and with the [NACA-R903] Table IV ordinates of
    the NACA 64A210 (p. 9) at x = 0.90 and 0.95. The ordinate is discontinuous at the switch by
    :data:`SIX_A_ORDINATE_STEP` ``* c_li`` (+5.908e-4 c_li: y jumps up), as in the listing; the scaled
    a = 0.8 curve lies below the straight line on [0.5, 1) and meets it only at x = 1, so every
    switch point allowed by the published constants produces a step (no blending is specified).
    The rule is applied to the c_li = 1 line and scaled linearly.
    """
    xx = np.atleast_1d(finite_array("x", x))
    require_scalar(cl_i=cl_i)
    cl_i = float(cl_i)
    y1, s1 = mean_line_a(xx, 0.8, 1.0)
    y1 = SIX_A_MODIFIED_FACTOR * y1
    s1 = SIX_A_MODIFIED_FACTOR * s1
    straight = xx >= SIX_A_SWITCH_X
    y1 = np.where(straight, SIX_A_TE_SLOPE * (1.0 - xx), y1)
    s1 = np.where(straight, -SIX_A_TE_SLOPE, s1)
    return cl_i * y1, _scale_slope(cl_i, s1)


# --------------------------------------------------------------------------------------------
# Sections
# --------------------------------------------------------------------------------------------
MeanLineSpec = tuple[float, float]
"""``(a, c_li)`` of one a-series mean line; several are summed ([NASA-TMX3069] p. 6)."""


def _end_slope_terms(a: float, cl_i: float) -> tuple[float, float, float, float]:
    """Asymptotic end behaviour of one a-series slope: ``(c0, f0, c1, f1)``.

    ``dy/dx = -c0 ln x + f0 + o(1)`` as x -> 0 and ``dy/dx = c1 ln(1 - x) + f1 + o(1)`` as x -> 1,
    read off the closed-form slope of :func:`mean_line_a`:
    ``f [((x-a) ln|a-x| + (1-x) ln(1-x))/(1-a) - ln x - 1 - h]`` with ``f = c_li/(2π(a+1))``
    (a < 1; at x = 0 the bracket is ``-a ln a/(1-a) - 1 - h``, at x = 1 it is
    ``ln(1-a) - 1 - h``, both finite), and ``(c_li/4π)(ln(1-x) - ln x)`` for a = 1.
    """
    if a == 1.0:
        f1 = cl_i / (4.0 * math.pi)
        return f1, 0.0, f1, 0.0
    f = cl_i / (2.0 * math.pi * (a + 1.0))
    oma = 1.0 - a
    if a == 0.0:
        h = -0.5
        at0 = -1.0 - h
    else:
        g = -(a * a * (0.5 * math.log(a) - 0.25) + 0.25) / oma
        h = (0.5 * oma * oma * math.log(oma) - 0.25 * oma * oma) / oma + g
        at0 = -a * math.log(a) / oma - 1.0 - h
    at1 = math.log(oma) - 1.0 - h
    return f, f * at0, 0.0, f * at1


def _limit(coef: float, scale: float, finite: float, divergence: float) -> float:
    """Limit of ``coef * D + finite`` where ``D -> divergence * inf``.

    ``coef`` is a sum of terms whose magnitudes add up to ``scale``; a sum at rounding level
    (``|coef| <= 1e-12 scale``) is an exact cancellation of the logarithms, so the limit is
    ``finite``.
    """
    if abs(coef) <= 1e-12 * scale:
        return finite
    return math.copysign(math.inf, coef * divergence)


def _check_mean_lines(mean_lines: object) -> list[tuple[float, float]]:
    """``mean_lines`` as a list of validated ``(a, c_li)`` float pairs (``ValueError`` otherwise)."""
    if isinstance(mean_lines, (str, bytes)) or mean_lines is None:
        raise ValueError(f"mean_lines must be a sequence of (a, c_li) pairs (got {mean_lines!r})")
    try:
        pairs = [(a, cl) for a, cl in mean_lines]  # type: ignore[attr-defined]
    except (TypeError, ValueError):
        raise ValueError(
            f"mean_lines must be a sequence of (a, c_li) pairs (got {mean_lines!r})"
        ) from None
    for a, cl in pairs:
        require_scalar(a=a, cl_i=cl)
    return [(float(a), float(cl)) for a, cl in pairs]


def mean_lines_combined(
    x: np.ndarray | float, mean_lines: Sequence[MeanLineSpec]
) -> tuple[np.ndarray, np.ndarray]:
    """Sum of a-series mean lines: ordinate y/c and slope dy/dx, with the end limits analytic.

    Ordinates and slopes are summed ([NASA-TMX3069] p. 6; [NASA-TM4741] p. 8). At x = 0 and
    x = 1 single lines have infinite slopes, and lines of opposite-sign c_li would give
    ``inf - inf``. There the slope is the limit of the sum (verification VD-02): with
    ``C0 = Σ c_li/(2π(a+1))`` (all lines) the slope tends to ``+inf·sign(C0)`` at x -> 0, and with
    ``C1 = Σ_{a=1} c_li/(4π)`` to ``-inf·sign(C1)`` at x -> 1; when such a coefficient is zero (to
    1e-12 of the sum of its terms' magnitudes) the logarithms cancel and the finite limit is used
    (:func:`_end_slope_terms`). The
    ordinate is 0 at both ends for every line, so the sum is finite there.
    """
    x = np.atleast_1d(finite_array("x", x))
    mean_lines = _check_mean_lines(mean_lines)
    y = np.zeros_like(x)
    slope = np.zeros_like(x)
    c0 = f0 = c1 = f1 = s0 = s1_ = 0.0
    with np.errstate(invalid="ignore"):
        for a, cl in mean_lines:
            y1, s1 = mean_line_a(x, float(a), float(cl))
            y, slope = y + y1, slope + s1
            t = _end_slope_terms(float(a), float(cl))
            c0, f0, c1, f1 = c0 + t[0], f0 + t[1], c1 + t[2], f1 + t[3]
            s0, s1_ = s0 + abs(t[0]), s1_ + abs(t[2])
    slope = np.where(x == 0.0, _limit(c0, s0, f0, 1.0), slope)  # -ln x -> +inf
    slope = np.where(x == 1.0, _limit(c1, s1_, f1, -1.0), slope)  # ln(1 - x) -> -inf
    return y, slope


def naca6_section(
    family: str,
    thickness: float,
    mean_lines: Sequence[MeanLineSpec] | str = (),
    *,
    stations: np.ndarray | int = 100,
    name: str | None = None,
) -> SectionCoordinates:
    """A NACA 6- or 6A-series section: thickness form plus mean line(s), combined normally.

    Parameters
    ----------
    family
        Thickness family (:data:`FAMILIES`).
    thickness
        t/c (fraction).
    mean_lines
        Sequence of ``(a, c_li)`` a-series lines whose ordinates and slopes are summed, or the
        string ``"6A"`` followed by nothing to request the 6A modified line — use
        :func:`naca6a_section` for that. Empty: symmetric section.
    stations
        Generating stations x/c (ascending, from 0 to 1) or a number of cosine intervals.
    name
        Label stored in the result.
    """
    fam = _check_family(family)
    if isinstance(mean_lines, str):
        raise ValueError("use naca6a_section() for the 6A modified mean line")
    require_scalar(thickness=thickness)
    thickness = float(thickness)
    mean_lines = _check_mean_lines(mean_lines)
    x = resolve_stations(stations)
    tf = thickness_form(fam, thickness)
    yt, _ = tf.half_thickness(x)
    yc, dyc = mean_lines_combined(x, mean_lines)
    return _assemble(name or f"NACA {fam} t/c={thickness:g}", x, yt, yc, dyc, tf)


def naca6a_section(
    family: str,
    thickness: float,
    cl_i: float,
    *,
    stations: np.ndarray | int = 100,
    name: str | None = None,
) -> SectionCoordinates:
    """A NACA 6A-series section with the a = 0.8 (modified) mean line of design lift ``cl_i``."""
    fam = _check_family(family)
    if not fam.endswith("A"):
        raise ValueError("the 6A modified mean line is defined for the 6A families only")
    require_scalar(thickness=thickness, cl_i=cl_i)
    thickness, cl_i = float(thickness), float(cl_i)
    x = resolve_stations(stations)
    tf = thickness_form(fam, thickness)
    yt, _ = tf.half_thickness(x)
    yc, dyc = mean_line_6a_modified(x, cl_i)
    extra = ()
    if cl_i != 0.0:
        extra = (
            f"6A a = 0.8 (modified) mean line: ordinate step of {SIX_A_ORDINATE_STEP * cl_i:.3e} c "
            f"(= {SIX_A_ORDINATE_STEP:.4e} c_li) at x/c = {SIX_A_SWITCH_X:.6f}, where the line "
            "switches to y = 0.24521 c_li (1 - x) (NASA TM X-3284 listing A3390-A3420; forced by "
            "the published constants)",
        )
    name = name or f"NACA {fam} t/c={thickness:g} cli={cl_i:g}"
    return _assemble(name, x, yt, yc, dyc, tf, extra)


_SIX = re.compile(r"^6([3-7])(?:(?:_|,)?([0-9₀-₉]))?-([0-9])([0-9]{2})(?:\s+A\s*=\s*([0-9.]+))?$")
_SIX_A = re.compile(r"^6([3-5])A([0-9])([0-9]{2})$")


def naca6(designation: str, *, stations: np.ndarray | int = 100) -> SectionCoordinates:
    """Section from a designation such as ``"64-212"``, ``"64_1-212"``, ``"65-415 a=0.5"`` or ``"64A010"``.

    6-series: ``6F[sub]-LTT`` with family digit F (3-7), optional low-drag-range subscript (ignored
    for the geometry; written ``_1``, ``,1`` or ``₁``), design lift L/10 and thickness TT %; the
    mean line is a = 1.0 unless ``a=…`` is given ([NACA-R824] p. 5: "a = 1.0" is implied when a is
    not stated). 6A-series: ``6FA LTT`` with the a = 0.8 (modified) line.
    """
    if not isinstance(designation, str):
        raise ValueError(f"designation must be a string (got {designation!r})")
    d = designation.strip().upper().replace("NACA", "").strip()
    if m := _SIX_A.match(d):
        fam, cl, t = f"6{m.group(1)}A", int(m.group(2)) / 10.0, int(m.group(3)) / 100.0
        return naca6a_section(fam, t, cl, stations=stations, name=f"NACA {designation.strip()}")
    m = _SIX.match(d)
    if m:
        fam = f"6{m.group(1)}"
        cl = int(m.group(3)) / 10.0
        t = int(m.group(4)) / 100.0
        a = float(m.group(5)) if m.group(5) else 1.0
        lines = [(a, cl)] if cl != 0.0 else []
        return naca6_section(fam, t, lines, stations=stations, name=f"NACA {designation.strip()}")
    raise ValueError(f"not a NACA 6- or 6A-series designation: {designation!r}")


def _assemble(
    name: str,
    x: np.ndarray,
    yt: np.ndarray,
    yc: np.ndarray,
    dyc: np.ndarray,
    tf: ThicknessForm,
    extra_warnings: tuple[str, ...] = (),
) -> SectionCoordinates:
    upper, lower = combine_normal(x, yt, yc, dyc)
    warnings: list[str] = list(extra_warnings)
    lo, hi = R824_THICKNESS_RANGE
    if not (lo <= tf.thickness <= hi):
        warnings.append(
            f"t/c = {tf.thickness:g} is outside the 6-21 % range of the NACA R824 tables; "
            "ordinates are the scaled conformal mapping, not checked against published tables"
        )
    if tf.family.endswith("A"):
        warnings.append(
            "6A-series: NASA TM-4741 p. 11 reports differences up to 9e-5 c from the published "
            "ordinates near the leading edge (TM X-3069: 3.5e-4 c) and that the computed profiles "
            "are not useful aft of x/c = 0.95"
        )
    warnings.extend(monotonicity_warnings(x, upper, lower))
    return SectionCoordinates(
        name=name,
        stations=x,
        upper=upper,
        lower=lower,
        numerical_error=tf.numerical_error,
        sources=SOURCES,
        warnings=tuple(warnings),
    )
