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
  d2, d3 are obtained here by solving those linear conditions exactly, in rationals, and rounding
  each once (correctly rounded, the same on every platform; the tests check every condition to
  1e-12 and TM-4741's radius expression).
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

import itertools
import math
import re
from dataclasses import dataclass
from fractions import Fraction

import numpy as np

from aeroforge.airfoil.naca6 import mean_line_a
from aeroforge.airfoil.types import (
    SectionCoordinates,
    combine_normal,
    cosine_stations,  # noqa: F401  (part of this module's namespace; used by callers)
    finite_array,
    finite_cache,
    finite_scalar,
    given,
    monotonicity_warnings,
    require_scalar,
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
    index = finite_scalar("index", index)
    if index == 9:
        return A0_NORMAL * math.sqrt(3.0)
    if not (0.0 <= index <= 8.0):
        raise ValueError(f"leading-edge index must be in [0, 8] or exactly 9 (got {index!r})")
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
        """Ordinate y_t and slope dy_t/dx at x/c in [0, 1] (slope +inf at x = 0 if a0 > 0).

        For a form :func:`four_digit_modified` accepted, the exact polynomial is positive on
        ``0 < x <= 1``; the computed ordinate is within ``gamma_10 * scale * sum_i |c_i| |b_i(x)|``
        of it (``b_i`` = sqrt(x), x, x^2, x^3 in front of ``x_max``, 1, u, u^2, u^3 aft, ``u =
        fl(1 - x)``; at most 10 roundings per term), so at a near-tangent minimum it can be 0 or
        negative by at most that much. It is not clamped."""
        x = np.atleast_1d(finite_array("x", x))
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


@finite_cache(maxsize=256, scalars=("thickness", "le_index", "x_max", "a0", "d1"))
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
    require_scalar(thickness=thickness, le_index=le_index, x_max=x_max, **given(a0=a0, d1=d1))
    thickness, le_index = float(thickness), float(le_index)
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
    try:
        a1, a2, a3, d2, d3 = _solve_constants(m, a0v, float(d1))
    except (ArithmeticError, np.linalg.LinAlgError) as exc:
        raise ValueError(
            f"NACA 4-digit-modified constants cannot be solved for x_max = {m:g}, d1 = {d1:g}, "
            f"a0 = {a0v:g} ({type(exc).__name__}: {exc}); x_max is too close to 0 or 1"
        ) from None
    if not all(math.isfinite(v) for v in (a1, a2, a3, d2, d3)):
        raise ValueError(
            f"NACA 4-digit-modified constants are not finite for x_max = {m:g}, d1 = {d1:g}, "
            f"a0 = {a0v:g}; x_max is too close to 0 or 1"
        )
    form = FourDigitModified(
        thickness=float(thickness),
        x_max=m,
        a=(a0v, a1, a2, a3),
        d=(D0, float(d1), d2, d3),
    )
    _check_positive(form)
    return form


def _solve_constants(m: float, a0v: float, d1: float) -> tuple[float, float, float, float, float]:
    """a1, a2, a3, d2, d3 from the TM-4741 conditions (module docstring), correctly rounded.

    The two linear systems are solved exactly, in rational arithmetic on the binary64 inputs
    ``m``, ``a0``, ``d1``, ``D0`` and ``0.1``, and each constant is rounded once (round to
    nearest). The front system's right-hand side has terms in ``√m`` (``1/√m = √m/m``), so its
    solution is ``P + Q√m`` with rational ``P``, ``Q``; :func:`_round_p_q_sqrt` rounds that
    exactly. The constants are therefore the same on every platform (a floating-point solve
    gave LAPACK-dependent last bits, which decided forms within rounding of a tangential zero
    differently on different builds). Raises ``OverflowError`` if a constant is beyond the
    double range (``x_max`` within about 1e-77 of 0 or 1)."""
    fm, fa0, fd1 = Fraction(m), Fraction(a0v), Fraction(d1)
    tenth, d0 = Fraction(0.1), Fraction(D0)
    u = 1 - fm
    # aft: y(u) = d0 + d1 u + d2 u^2 + d3 u^3 with y(U) = 0.1, y'(U) = 0 (Cramer, det = u^4)
    r1, r2 = tenth - d0 - fd1 * u, -fd1
    u2 = u * u
    d2 = (3 * r1 - u * r2) / u2
    d3 = (u * r2 - 2 * r1) / (u2 * u)
    ypp = 2 * d2 + 6 * d3 * u  # d2y/dx2 = d2y/du2
    # front: y(m) = 0.1, y'(m) = 0, y''(m) = ypp; right-hand side R0 + R1·√m
    mat = [[fm, fm * fm, fm**3], [Fraction(1), 2 * fm, 3 * fm * fm], [Fraction(0), Fraction(2), 6 * fm]]
    p = _solve3(mat, [tenth, Fraction(0), ypp])
    q = _solve3(mat, [-fa0, -fa0 / (2 * fm), fa0 / (4 * fm * fm)])
    a1, a2, a3 = (_round_p_q_sqrt(pi, qi, fm) for pi, qi in zip(p, q, strict=True))
    return a1, a2, a3, float(d2), float(d3)


def _solve3(a: list[list[Fraction]], b: list[Fraction]) -> list[Fraction]:
    """Exact solution of a non-singular 3 × 3 rational system (elimination, any non-zero pivot)."""
    w = [[*row, bi] for row, bi in zip(a, b, strict=True)]
    n = len(w)
    for c in range(n):
        piv = next(r for r in range(c, n) if w[r][c] != 0)
        w[c], w[piv] = w[piv], w[c]
        for r in range(c + 1, n):
            f = w[r][c] / w[c][c]
            if f:
                w[r] = [x - f * y for x, y in zip(w[r], w[c], strict=True)]
    x = [Fraction(0)] * n
    for r in range(n - 1, -1, -1):
        x[r] = (w[r][n] - sum((w[r][k] * x[k] for k in range(r + 1, n)), Fraction(0))) / w[r][r]
    return x


def _round_p_q_sqrt(p: Fraction, q: Fraction, m: Fraction) -> float:
    """``P + Q√m`` rounded to the nearest double (``m > 0``). ``√m`` is bracketed by
    ``isqrt`` at ``k`` fractional bits, doubled until both ends of the value's bracket round to
    the same double; rounding is monotone, so that double is the correctly rounded value. This
    terminates: unless ``m`` is the square of a rational (then the value is rational and is
    rounded directly), ``P + Q√m`` with ``Q ≠ 0`` is irrational, so neither representable nor
    a rounding tie."""
    n, d = m.numerator, m.denominator
    rn, rd = math.isqrt(n), math.isqrt(d)
    if q == 0 or (rn * rn == n and rd * rd == d):
        return float(p + q * Fraction(rn, rd)) if q else float(p)
    k = 128
    while True:
        t = math.isqrt((n * d) << (2 * k))  # √(n d)·2^k, so √m ∈ [t, t + 1] / (d·2^k)
        lo, hi = p + q * Fraction(t, d << k), p + q * Fraction(t + 1, d << k)
        f_lo, f_hi = float(lo), float(hi)
        if f_lo == f_hi:
            return f_lo
        k *= 2


def _check_positive(form: FourDigitModified) -> None:
    """Raise if the half-thickness is not positive on (0, 1] (verification VD-09).

    The defining conditions fix the constants for any ``0 < m < 1``, ``d1``, ``a0``, but only the
    tabulated ``d1(m)`` (m = 0.2-0.6) were "chosen ... to avoid reversals of curvature"
    ([NASA-TM4741] p. 4). With other values the solved polynomials can cross zero. The test is
    exact: front part, ``y/√x = a0 + a1 s + a2 s^3 + a3 s^5`` with ``s = √x`` must have no root
    in ``(0, √m)``; aft part, ``d0 + d1 u + d2 u^2 + d3 u^3`` (``u = 1 - x``) none in
    ``(0, 1 - m)``. Both are positive at ``x = m`` (y = 0.1) and the aft part is ``d0 > 0`` at
    ``x = 1``, so no root means ``y > 0``. The roots are counted by Sturm's theorem in rational
    arithmetic on the stored binary64 constants (:func:`_has_root`), so the decision is that of
    the polynomials the form evaluates, also at a tangential (double) root. The constants are
    correctly rounded (:func:`_solve_constants`), so the decision is the same on every platform
    (before, ``np.roots`` with a tolerance on the imaginary part, on constants from a
    floating-point solve, decided forms within rounding of a double root by rounding, differently
    with each LAPACK build). The float evaluation of an accepted form is not clamped: see
    :meth:`FourDigitModified.half_thickness` for its round-off bound.
    """
    a0, a1, a2, a3 = form.a
    d0, d1, d2, d3 = form.d
    m = form.x_max
    front = [a0, a1, 0.0, a2, 0.0, a3]
    aft = [d0, d1, d2, d3]
    if not (_has_root(front, Fraction(m), sqrt_hi=True) or _has_root(aft, 1 - Fraction(m))):
        return

    def roots_in(coeffs_low_first: list[float], lo: float, hi: float) -> list[float]:
        # approximate crossing positions, for the message only
        r = np.roots(coeffs_low_first[::-1])
        r = r[np.abs(r.imag) <= 1e-6 * max(1.0, float(np.max(np.abs(r))))].real
        return [float(v) for v in r if lo < v < hi]

    bad = [v * v for v in roots_in(front, 0.0, math.sqrt(m))]
    bad += [1.0 - v for v in roots_in(aft, 0.0, 1.0 - m)]
    x = np.linspace(0.0, 1.0, 2001)
    y = form.half_thickness(x)[0]
    i = 1 + int(np.argmin(y[1:]))  # y(0) = 0 for every form: the minimum over x > 0
    raise ValueError(
        f"NACA 4-digit-modified form with x_max = {m:g}, d1 = {d1:g}, a0 = {a0:g} has a "
        f"half-thickness that crosses zero near x/c = {min(bad, default=x[i]):.4f} (min y/c = "
        f"{y[i]:.4g} at x/c = {x[i]:.4f} for t/c = {form.thickness:g}); outside the domain of the "
        "TM-4741 form, whose tabulated d1(m), m = 0.2-0.6, were chosen to avoid reversals "
        "of curvature (NASA TM-4741 p. 4)"
    )


def _trim(p: list[Fraction]) -> list[Fraction]:
    while len(p) > 1 and p[-1] == 0:
        p = p[:-1]
    return p


def _rem(a: list[Fraction], b: list[Fraction]) -> list[Fraction]:
    """Remainder of ``a / b`` (coefficients low first, ``b`` trimmed and non-zero)."""
    a = list(a)
    while len(a) >= len(b) and any(a):
        c, sh = a[-1] / b[-1], len(a) - len(b)
        for i, bi in enumerate(b):
            a[i + sh] -= c * bi
        a = _trim(a[:-1]) if len(a) > 1 else a
    return _trim(a)


def _sturm(p: list[Fraction]) -> list[list[Fraction]]:
    seq = [p, _trim([k * c for k, c in enumerate(p)][1:] or [Fraction(0)])]
    while any(seq[-1]) and len(seq[-1]) > 1:
        r = _rem(seq[-2], seq[-1])
        if not any(r):
            break
        seq.append([-c for c in r])
    return seq


def _sign(q: list[Fraction], x: Fraction, sqrt_x: bool) -> int:
    """Sign of ``q(x)``, or of ``q(√x)`` with ``sqrt_x`` (``x ≥ 0``), exactly: ``q(√x) = A + B√x``
    with rational ``A`` (even powers) and ``B`` (odd powers)."""
    if not sqrt_x:
        v = sum((c * x**k for k, c in enumerate(q)), Fraction(0))
        return (v > 0) - (v < 0)
    a = sum((c * x ** (k // 2) for k, c in enumerate(q) if k % 2 == 0), Fraction(0))
    b = sum((c * x ** (k // 2) for k, c in enumerate(q) if k % 2 == 1), Fraction(0))
    sa, sb = (a > 0) - (a < 0), (b > 0) - (b < 0)
    if sa == sb or sb == 0 or x == 0:
        return sa if sa else sb if x else sa
    if sa == 0:
        return sb
    d = a * a - b * b * x  # A + B√x has the sign of A iff A² > B²x
    return sa if d > 0 else -sa if d < 0 else 0


def _has_root(coeffs: list[float], hi: Fraction, sqrt_hi: bool = False) -> bool:
    """Whether the polynomial with these binary64 coefficients (low first, taken exactly) has a
    real root in the open interval ``(0, hi)``, or ``(0, √hi)`` with ``sqrt_hi``. Sturm's theorem
    on the square-free part: the number of distinct roots in ``(0, b)`` is ``V(0) − V(b)``
    minus one if ``b`` is a root (``V`` = sign changes of the sequence, zeros dropped; with a
    square-free sequence ``V`` at a root equals ``V`` just right of it)."""
    p = _trim([Fraction(c) for c in coeffs])
    if len(p) == 1:
        return False  # a non-zero constant (or the zero polynomial: y is never a zero form here)
    seq = _sturm(p)
    g = seq[-1]
    if len(g) > 1:  # repeated roots: Sturm on p / gcd(p, p'), which has the same distinct roots
        q, r = [Fraction(0)] * (len(p) - len(g) + 1), list(p)
        while len(r) >= len(g) and any(r):
            c, sh = r[-1] / g[-1], len(r) - len(g)
            q[sh] = c
            for i, gi in enumerate(g):
                r[i + sh] -= c * gi
            r = _trim(r[:-1])
        seq = _sturm(_trim(q))

    def changes(x: Fraction, sqrt_x: bool) -> int:
        v = [w for w in (_sign(s, x, sqrt_x) for s in seq) if w]
        return sum(1 for u, w in itertools.pairwise(v) if u != w)

    at_hi = _sign(seq[0], hi, sqrt_hi)
    return changes(Fraction(0), False) - changes(hi, sqrt_hi) - (at_hi == 0) > 0


def naca4_half_thickness(x: np.ndarray | float, thickness: float) -> tuple[np.ndarray, np.ndarray]:
    """NACA 4-digit thickness ([NACA-R460]; [NASA-TM4741] p. 3), ordinate and slope.

    Kept private to the reflexed 5-digit sections here; the general 4-digit generator lives in
    ``aeroforge.geometry`` (feat/geometry).
    """
    x = np.atleast_1d(finite_array("x", x))
    require_scalar(thickness=thickness)
    s = float(thickness) / 0.2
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
    """``[3(m-p)^2 - m^3]/(1-m)^3`` ([NACA-R537] p. 522; p = max-camber position, m = junction).

    Both are chord stations: ``0 <= p <= 1`` and ``0 < m < 1`` (the junction is interior; the
    expression has a pole at m = 1). In that domain the result is finite: ``1 - m >= 2^-53``
    as a double, so the denominator is at least 2^-159.
    """
    p, m = finite_scalar("p", p), finite_scalar("m", m)
    if not (0.0 <= p <= 1.0):
        raise ValueError(f"p (position of maximum camber) must be in [0, 1] (got {p!r})")
    if not (0.0 < m < 1.0):
        raise ValueError(f"m (junction of the two cubics) must be in (0, 1) (got {m!r})")
    return (3.0 * (m - p) ** 2 - m**3) / (1.0 - m) ** 3


def reflexed_mean_line(
    x: np.ndarray | float, p: float, m: float, k1: float
) -> tuple[np.ndarray, np.ndarray]:
    """Reflexed 5-digit mean line ordinate and slope ([NACA-R537] p. 522)."""
    x = np.atleast_1d(finite_array("x", x))
    require_scalar(p=p, m=m, k1=k1)
    p, m, k1 = float(p), float(m), float(k1)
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
    require_scalar(thickness=thickness, le_index=le_index, x_max=x_max, **given(a0=a0, d1=d1))
    thickness, le_index, x_max = float(thickness), float(le_index), float(x_max)
    x = resolve_stations(stations)
    form = four_digit_modified(thickness, le_index, x_max, a0=a0, d1=d1)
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
    L = :func:`sixteen_te_blend_length` of chord (``max(L_min, y_t(1))``), where the
    direction angle is blended to the chord normal with the C2 weight :func:`te_blend_weight`
    (AeroForge convention, verification VD-01, VD-11 and VD-18). Reason: the a = 1 line's slope is infinite at the trailing edge
    (``(c_li/4π) ln(1 - x)``) and the 16-series TE is open (``y_t(1) = 0.002 (t/c)/0.2``), so the
    exact normal puts the TE points at ``(1 ± y_t(1), 0)``, the TE base along the chord, and
    folds a surface (the mean line's radius of curvature falls below ``y_t``). The
    [NASA-TMX3284] listing does the same (label 330, ``Z1 = -10**10`` at x = 1). The PDAS naca456
    program instead takes the slope as 0 at the end stations (``MeanLine6``, ``|1 - x| < 1e-7``),
    i.e. lays the TE thickness perpendicular to the chord, but leaves the fold just ahead of it.
    The blend gives naca456's TE points, ``(1, y_c(1) ± y_t(1))``, keeps x strictly increasing on
    both surfaces, has continuous slope and curvature at ``x = 1 - L``, and leaves every station
    ahead of ``1 - L`` bit-identical to the normal combination.
    """
    require_scalar(thickness=thickness, cl_i=cl_i)
    thickness, cl_i = float(thickness), float(cl_i)
    x = resolve_stations(stations)
    form = four_digit_modified(float(thickness), 4.0, 0.5)
    yt, _ = form.half_thickness(x)
    yc, dyc = mean_line_a(x, 1.0, float(cl_i))
    if cl_i == 0.0:
        upper, lower = combine_normal(x, yt, yc, dyc)
    else:
        length = sixteen_te_blend_length(float(thickness), float(cl_i))
        delta = te_blend_weight((1.0 - x) / length)[0] * np.arctan(dyc)
        sd, cd = np.sin(delta), np.cos(delta)
        upper = np.column_stack([x - yt * sd, yc + yt * cd])
        lower = np.column_stack([x + yt * sd, yc - yt * cd])
    label = name or f"NACA 16-{round(10 * cl_i):d}{round(100 * thickness):02d}"
    return SectionCoordinates(
        label, x, upper, lower, sources=SOURCES_16, warnings=monotonicity_warnings(x, upper, lower)
    )


def te_blend_weight(s: np.ndarray | float) -> tuple[np.ndarray, np.ndarray]:
    """C2 blend weight ``w(s)`` and ``dw/ds`` for ``s = (1 - x)/L`` (VD-11).

    ``w = 10 s^3 - 15 s^4 + 6 s^5`` on ``0 <= s < 1`` and ``w = 1`` for ``s >= 1`` (the quintic
    "smootherstep"): ``w(0) = 0``, ``w(1) = 1`` and ``w'``, ``w''`` vanish at both ends, so the
    blended direction angle ``w δ`` joins the normal-combination angle δ with continuous first and
    second derivatives. The surfaces therefore have continuous slope and curvature at
    ``x = 1 - L``; the earlier linear weight had a corner there (2.19° on 16-212, VD-11).
    ``s`` must be finite and ``>= 0`` (x <= 1); anything else raises ``ValueError`` (VD-19).
    """
    s = np.atleast_1d(finite_array("s", s))
    if np.any(s < 0.0):
        raise ValueError(f"s = (1 - x)/L must be >= 0 (got min {float(s.min())!r})")
    inside = s < 1.0
    sc = np.clip(s, 0.0, 1.0)
    w = np.where(inside, sc**3 * (10.0 + sc * (-15.0 + 6.0 * sc)), 1.0)
    dw = np.where(inside, 30.0 * sc * sc * (1.0 - sc) ** 2, 0.0)
    return w, dw


TE_BLEND_MARGIN = 1e-3
"""Lower bound required on ``dx_surface/dx`` in :func:`sixteen_te_blend_length`.

With ``dx_surface/dx >= 1e-3`` a station gap of 1e-12 c moves the surface x by at least 1e-15 c,
several units in the last place at x ≈ 1, so the computed coordinates stay strictly increasing
(not merely non-decreasing) at any resolvable station spacing."""

TE_BLEND_MIN_LENGTH = 1e-12
"""Shortest blend length considered; a criterion met at this length is returned as it."""

_S_GRID = np.unique(np.concatenate([np.logspace(-12.0, 0.0, 2401), np.linspace(0.0, 1.0, 1201)]))[
    1:
]
_AHEAD = np.linspace(0.0, 1.0, 3001)


def _te_blend_min_slope(form: FourDigitModified, cl_i: float, length: float) -> float:
    """Smallest ``dx_surface/dx`` of either 16-series surface for x >= 0.05 and blend length L.

    Analytic derivatives (own derivation): with ``θ = w δ``, ``tan δ = y_c'``,
    ``δ' = y_c''/(1 + y_c'^2)``, ``y_c'' = -(c_li/4π)/(x(1 - x))`` and ``w' = -w_s/L``,
    ``x_u' = 1 - y_t' sin θ - y_t cos θ θ'`` and ``x_l' = 1 + y_t' sin θ + y_t cos θ θ'``.
    Evaluated on ``1 - x = L s`` (2400 log-spaced s from 1e-12 plus 1200 uniform s in (0, 1]) and
    on 3000 log-spaced ``1 - x`` from L to 0.95 ahead of the blend.
    """
    ahead = np.exp(np.log(length) + _AHEAD * (math.log(0.95) - math.log(length)))
    om = np.concatenate([length * _S_GRID, ahead])
    x = 1.0 - om
    x = x[(x < 1.0) & (x >= 0.05)]
    om = 1.0 - x
    yt, dyt = form.half_thickness(x)
    k = cl_i / (4.0 * math.pi)
    yp = k * (np.log(om) - np.log(x))
    d = np.arctan(yp)
    dd = (-k / (x * om)) / (1.0 + yp * yp)
    w, ws = te_blend_weight(om / length)
    th = w * d
    thp = -ws / length * d + w * dd
    a = dyt * np.sin(th) + yt * np.cos(th) * thp
    return float(min(np.min(1.0 - a), np.min(1.0 + a)))


def _te_blend_ok(form: FourDigitModified, cl_i: float, length: float) -> bool:
    return _te_blend_min_slope(form, cl_i, length) >= TE_BLEND_MARGIN


def _te_blend_bisect(form: FourDigitModified, cl_i: float, lo: float, hi: float) -> float:
    """Shrink ``[lo, hi]`` (``lo`` failing, ``hi`` passing) to a relative width of 1e-9 on log L
    and return the passing end."""
    while hi / lo > 1.0 + 1e-9:
        mid = math.sqrt(lo * hi)
        if _te_blend_ok(form, cl_i, mid):
            hi = mid
        else:
            lo = mid
    return float(hi)


def _te_blend_grow(form: FourDigitModified, cl_i: float, length: float, thickness: float) -> float:
    """From a failing ``length``, double until the criterion holds, then bisect back."""
    lo = hi = length
    while not _te_blend_ok(form, cl_i, hi):
        lo = hi
        hi *= 2.0
        if hi > 0.5:
            raise ValueError(
                f"no monotone 16-series TE blend with L <= 0.5 for t/c = {thickness:g}, "
                f"c_li = {cl_i:g}"
            )
    return _te_blend_bisect(form, cl_i, lo, hi)


@finite_cache(maxsize=1024, scalars=("thickness", "cl_i"))
def sixteen_te_min_monotone_length(thickness: float, cl_i: float) -> float:
    """Smallest blend length L_min for which both 16-series surfaces satisfy
    ``dx_surface/dx >=`` :data:`TE_BLEND_MARGIN` for every x >= 0.05 (VD-01, VD-11).

    The criterion is :func:`_te_blend_min_slope` (analytic derivatives). L_min is found per
    section by bisection on log L:

    1. Start at ``L = y_t(1)``; double until the criterion holds (``ValueError`` if no
       L <= 0.5 does), or halve until it fails (returning :data:`TE_BLEND_MIN_LENGTH` if it
       still holds there).
    2. Bisect between the failing and the passing length to a relative width of 1e-9 and return
       the passing end.

    The blend actually used is :func:`sixteen_te_blend_length`, which does not go below
    ``y_t(1)``. ``c_li = 0`` needs no blend and raises ``ValueError``.
    """
    require_scalar(thickness=thickness, cl_i=cl_i)
    thickness, cl_i = float(thickness), float(cl_i)
    if cl_i == 0.0:
        raise ValueError("no TE blend is used for c_li = 0")
    form = four_digit_modified(thickness, 4.0, 0.5)
    hi = form.te_half_thickness
    if not _te_blend_ok(form, cl_i, hi):
        return _te_blend_grow(form, cl_i, hi, thickness)
    lo = hi
    while True:
        lo *= 0.5
        if lo < TE_BLEND_MIN_LENGTH:
            if _te_blend_ok(form, cl_i, TE_BLEND_MIN_LENGTH):
                return TE_BLEND_MIN_LENGTH
            return _te_blend_bisect(form, cl_i, TE_BLEND_MIN_LENGTH, hi)
        if not _te_blend_ok(form, cl_i, lo):
            return _te_blend_bisect(form, cl_i, lo, hi)
        hi = lo


@finite_cache(maxsize=1024, scalars=("thickness", "cl_i"))
def sixteen_te_blend_length(thickness: float, cl_i: float) -> float:
    """Chord length L over which the 16-series thickness direction is blended (``max(L_min, y_t(1))``).

    ``L = max(L_min, y_t(1))``: the smallest length that keeps both surfaces monotone with the
    margin :data:`TE_BLEND_MARGIN` (:func:`sixteen_te_min_monotone_length`), but not shorter than
    the trailing-edge half-thickness ``y_t(1) = 0.002 (t/c)/0.2``. Computed directly as the
    smallest passing length ``>= y_t(1)``: if ``y_t(1)`` itself passes it is returned, otherwise
    the length is doubled from ``y_t(1)`` and bisected exactly as for L_min. The two definitions
    agree because every length above L_min also passes (verified on 40 sections, 300 lengths
    each, verification R11.4, and in the tests).

    Why the floor: with L_min alone the last panel spans the whole blend at ordinary spacing
    (16-212: L_min = 3.1e-4 c, TE angle +59.8 % against 16-012 at 100 cosine intervals), and
    the XFOIL raw-panel cl of 16-212 spreads 0.041 over 60-160 cosine intervals against 0.0056
    with the floor; over the whole XFOIL study L_min had 4 non-converged points and the floor
    none (verification report Part D.B.2, VD-18). ``c_li = 0`` raises
    ``ValueError``; :func:`naca16_section` then uses no blend.
    """
    require_scalar(thickness=thickness, cl_i=cl_i)
    thickness, cl_i = float(thickness), float(cl_i)
    if cl_i == 0.0:
        raise ValueError("no TE blend is used for c_li = 0")
    form = four_digit_modified(thickness, 4.0, 0.5)
    floor = form.te_half_thickness
    if _te_blend_ok(form, cl_i, floor):
        return float(floor)
    return _te_blend_grow(form, cl_i, floor, thickness)


def naca5_reflexed_section(
    designation: str, *, stations: np.ndarray | int = 100
) -> SectionCoordinates:
    """Reflexed NACA 5-digit section ``L P 1 TT`` (e.g. ``"23112"``) with 4-digit thickness."""
    if not isinstance(designation, str):
        raise ValueError(f"designation must be a string (got {designation!r})")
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
    if not isinstance(designation, str):
        raise ValueError(f"designation must be a string (got {designation!r})")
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
