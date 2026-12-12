"""VD-19, VD-20 and VD-21 (issues #43, #44): input validation of the remaining public helpers,
counts inside the ``MAX_COUNT`` cap that overflowed, and Decimal/Fraction inputs.

Oracles are exact: Python integers and ``Fraction`` (``int / int`` true division is correctly
rounded), no extended-precision float library. Tolerances are derived in the comments before the
checks; none was adjusted after a run.
"""

from __future__ import annotations

import dataclasses
import math
from decimal import Decimal
from fractions import Fraction

import numpy as np
import pytest
from verify_airfoil_families_r4_routes import PU, ROUTES

from aeroforge.airfoil import naca6 as n6
from aeroforge.airfoil import types as ty
from aeroforge.airfoil.families import bspline as bs
from aeroforge.airfoil.families import cst
from aeroforge.airfoil.families import naca_modified as nm
from aeroforge.airfoil.families import parsec as pa

EPS = float(np.finfo(float).eps)  # 2^-52
DBL_MAX = float(np.finfo(float).max)
TINY = float(np.finfo(float).tiny)
X = np.linspace(0.05, 0.95, 5)


# ------------------------------------------------------------------------------------------
# VD-20 (CST): Bernstein polynomials of any order up to MAX_COUNT
# ------------------------------------------------------------------------------------------
def _exact_bernstein(n: int, i: int, psi: float) -> Fraction:
    """K_{i,n} ψ^i (1-ψ)^(n-i) exactly, for a double ψ in [0, 1] (a dyadic rational)."""
    f = Fraction(psi)
    a, d = f.numerator, f.denominator
    return Fraction(math.comb(n, i) * a**i * (d - a) ** (n - i), d**n)


def _log_path_tolerance(n: int, i: int, psi: float) -> float:
    """Relative-error bound of the log form exp(ln K + i ln ψ + (n-i) ln(1-ψ)).

    ln K is ``math.log`` of the exact integer (≤ 2 ulp of |ln K|), ln ψ and log1p(-ψ) are
    ≤ 1 ulp, the two products and two sums add ≤ S·ε with S = |ln K| + i|ln ψ| + (n-i)|ln(1-ψ)|,
    and exp turns an absolute argument error δ into a relative error δ, plus 1 ulp. Total
    ≤ 2(S + 1)ε; the tolerance allows twice that.
    """
    s = math.log(math.comb(n, i))
    if i:
        s += i * abs(math.log(psi))
    if n - i:
        s += (n - i) * abs(math.log1p(-psi))
    return 4.0 * (s + 1.0) * EPS


def _direct_path_tolerance(n: int, i: int) -> float:
    """Relative-error bound of K ψ^i (1-ψ)^(n-i) in doubles while both powers are normal
    doubles: K rounded (ε/2), two pows (ε each), 1 - ψ rounded (ε/2, raised to the power n - i:
    (n-i)ε/2), two products (ε/2 each). Total ≤ ((n-i)/2 + 3.5)ε; the tolerance allows twice
    that. A subnormal power adds an absolute error of at most K·2^-1074 times the other factor
    (≤ 1)."""
    return ((n - i) + 8.0) * EPS


PSI = (0.5, 0.25, 0.1, 0.9, 1e-3, 0.999, 0.3)


def _indices(n: int, psi: float) -> list[int]:
    peak = round(n * psi)
    spread = max(1, round(math.sqrt(n * psi * (1 - psi))))
    cand = {0, 1, n - 1, n, peak} | {peak + k * spread for k in (-6, -3, -1, 1, 3, 6)}
    return sorted(i for i in cand if 0 <= i <= n)


@pytest.mark.parametrize("n", [1001, 1030, 2500, 10_000])
def test_bernstein_high_orders_match_exact_rationals(n: int) -> None:
    """VD-20: orders above BERNSTEIN_DIRECT_MAX_ORDER (1030 raised OverflowError before)."""
    psi = np.array(PSI)
    b = cst.bernstein(psi, n)
    assert b.shape == (psi.size, n + 1) and np.all(np.isfinite(b))
    for r, p in enumerate(PSI):
        for i in _indices(n, p):
            exact = float(_exact_bernstein(n, i, p))  # correctly rounded (0.0 if it underflows)
            if exact >= TINY:
                assert abs(b[r, i] - exact) <= _log_path_tolerance(n, i, p) * exact, (p, i)
            else:  # below the normal range: absolute error only
                assert abs(b[r, i] - exact) <= 1e-300, (p, i)


def test_bernstein_order_1000_direct_path_matches_exact_rationals() -> None:
    """The direct path is kept up to order 1000 (unchanged results); bound derived above."""
    n = 1000
    b = cst.bernstein(np.array(PSI), n)
    for r, p in enumerate(PSI):
        f = Fraction(p)
        for i in _indices(n, p):
            exact = float(_exact_bernstein(n, i, p))
            rel = _direct_path_tolerance(n, i) * exact
            if float(f**i) < TINY or float((1 - f) ** (n - i)) < TINY:
                rel += 2.0 * math.comb(n, i) * 2.0**-1074  # subnormal power: absolute term
            assert abs(b[r, i] - exact) <= rel, (p, i)


@pytest.mark.parametrize("n", [1001, 10_000])
def test_bernstein_partition_of_unity_and_end_values(n: int) -> None:
    # Σ_i B_i = 1 exactly; the computed terms' sum differs by at most Σ tol_i B_i. For the terms
    # that are not negligible ln K_i ≈ i|ln ψ| + (n-i)|ln(1-ψ)|, so S_i ≈ 2 ln K_i ≤ 2 n ln 2; the
    # bound uses 3 n ln 2 (1.8e-11 at n = 10^4) to cover the summation and the negligible terms.
    psi = np.linspace(0.0, 1.0, 41)
    b = cst.bernstein(psi, n)
    bound = 4.0 * (3.0 * n * math.log(2.0) + 1.0) * EPS
    assert np.max(np.abs(b.sum(axis=1) - 1.0)) <= bound
    assert b[0, 0] == 1.0 and np.all(b[0, 1:] == 0.0)
    assert b[-1, -1] == 1.0 and np.all(b[-1, :-1] == 0.0)


def test_cst_surface_and_fit_accept_orders_up_to_max_count() -> None:
    w = np.full(ty.MAX_COUNT + 1, 0.1)
    z = cst.cst_surface(X, w)
    # Σ B_i = 1, so with equal weights ζ = 0.1 C(ψ) (tolerance: the partition bound above × 0.1)
    assert np.allclose(z, 0.1 * cst.class_function(X), rtol=0.0, atol=3e-12)
    fit = cst.fit_cst_surface(X, X, 1030)
    assert np.all(np.isfinite(fit.parameters))


def test_bernstein_far_outside_unit_interval_raises_instead_of_inf() -> None:
    with pytest.raises(ValueError, match="overflow"):
        cst.bernstein(np.array([1e10]), 100)  # direct path: (1e10)^100 > DBL_MAX
    with pytest.raises(ValueError, match="overflow"):
        cst.bernstein(np.array([-3.0]), 5000)  # log path
    # outside [0, 1] but representable: the polynomial itself (both paths agree in sign)
    v = cst.bernstein(np.array([-0.5, 1.5]), 1001)
    exact = [float(math.comb(1001, 3) * Fraction(-1, 2) ** 3 * Fraction(3, 2) ** 998),
             float(math.comb(1001, 3) * Fraction(3, 2) ** 3 * Fraction(-1, 2) ** 998)]  # fmt: skip
    for r in range(2):  # S with |ln 0.5| ≥ |ln 1.5| bounds the S of ψ = -0.5 and 1.5
        assert v[r, 3] == pytest.approx(exact[r], rel=_log_path_tolerance(1001, 3, 0.5))


# ------------------------------------------------------------------------------------------
# VD-20 (PARSEC): basis derivatives of any order, ValueError where the value is not a double
# ------------------------------------------------------------------------------------------
def _exact_basis(x_root: Fraction, k: int) -> list[Fraction]:
    """d^k/dx^k x^(j-1/2) at x = x_root^2: c_j x_root^(2j-1-2k), c_j = Π(2j-1-2m)/2^k."""
    out = []
    for j in range(1, 7):
        c = Fraction(math.prod(2 * j - 1 - 2 * m for m in range(k)), 2**k)
        out.append(c * x_root ** (2 * j - 1 - 2 * k))
    return out


ROOTS = (Fraction(1, 2), Fraction(3, 4), Fraction(2), Fraction(1, 2**20), Fraction(7, 8))
ORDERS = (0, 1, 2, 3, 6, 30, 120, 169, 171, 200, 400, 1000, 10_000)


@pytest.mark.parametrize("k", ORDERS)
def test_parsec_basis_matches_exact_rationals_or_raises(k: int) -> None:
    """VD-20: basis(x, 400) returned inf. Now each entry equals the correctly rounded exact
    value within its bound, or, if the exact value is beyond the double range, ValueError."""
    for r in ROOTS:
        x = float(r * r)  # exact: the roots are dyadic with few bits
        exact = _exact_basis(r, k)
        if any(abs(v) > DBL_MAX for v in exact):
            with pytest.raises(ValueError, match="overflow"):
                pa.basis(x, k)
            continue
        got = pa.basis(x, k)[0]
        for j, v in enumerate(exact):
            e = float(v)
            # Direct path: c_j by k rounded products (kε/2), pow ≤ 1 ulp, product ≤ 1/2 ulp:
            # ≤ (k/2 + 2)ε, allowed (k + 4)ε. Log path: ln|c_j| from exact integers, then as for
            # Bernstein ≤ 2(S + 1)ε with S = |ln|c_j|| + |(j-1/2-k) ln x|, allowed 4(S + 1)ε.
            # Which path an entry takes is an implementation detail: the larger bound applies.
            c = math.prod(2 * (j + 1) - 1 - 2 * m for m in range(k))
            s = abs(math.log(abs(c)) - k * math.log(2.0)) + abs((j + 0.5 - k) * math.log(x))
            tol = max((k + 4.0) * EPS, 4.0 * (s + 1.0) * EPS)
            if abs(e) >= TINY:
                assert abs(got[j] - e) <= tol * abs(e), (float(r), k, j)
            else:
                assert abs(got[j] - e) <= 1e-300, (float(r), k, j)


def test_parsec_basis_at_zero_and_negative_x() -> None:
    assert np.all(pa.basis(0.0)[0] == 0.0)
    b1 = pa.basis(0.0, 1)[0]
    assert b1[0] == np.inf and np.all(b1[1:] == 0.0)  # d/dx x^(1/2) → +inf as x → 0+
    # k = 2: c_1 = 0.5·(-0.5) < 0 and c_2 = 1.5·0.5 > 0 with negative powers; j >= 3 vanish
    assert pa.basis(0.0, 2)[0].tolist() == [-np.inf, np.inf, 0.0, 0.0, 0.0, 0.0]
    for k in (7, 400):  # every j - 1/2 < k: ±inf with the sign of c_j
        signs = [math.prod(2 * j - 1 - 2 * m for m in range(k)) > 0 for j in range(1, 7)]
        assert np.all(np.isinf(pa.basis(0.0, k)[0]))
        assert [bool(v > 0) for v in pa.basis(0.0, k)[0]] == signs
    with pytest.raises(ValueError, match="x must be >= 0"):
        pa.basis([0.5, -1e-300])


def test_parsec_surface_derivative_overflow_is_a_value_error() -> None:
    s = pa.ParsecSurface(*PU)
    assert np.all(np.isfinite(s(X, 3)))
    with pytest.raises(ValueError, match="overflow"):
        s(X, 400)


# ------------------------------------------------------------------------------------------
# VD-21: Decimal and Fraction behave exactly like their float in every scalar slot
# ------------------------------------------------------------------------------------------
# One valid value per scalar route of the round-4 route table (verify_airfoil_families_r4_routes).
VALID = {
    "require_scalar.x": 0.12, "NumericalError.value": 0.12, "thickness_form.thickness": 0.12,
    "thickness_form.rtol": 1e-10, "mean_line_a.a": 0.8, "mean_line_a.cl_i": 0.2,
    "mean_line_6a_modified.cl_i": 0.2, "mean_lines_combined.a": 0.8,
    "mean_lines_combined.cl_i": 0.2, "naca6_section.thickness": 0.12, "naca6_section.a": 0.8,
    "naca6_section.cl_i": 0.2, "naca6a_section.thickness": 0.12, "naca6a_section.cl_i": 0.2,
    "class_function.n1": 0.5, "class_function.n2": 1.0, "cst_basis.n1": 0.5, "cst_basis.n2": 1.0,
    "cst_surface.te_offset": 0.001, "cst_surface.n1": 0.5, "cst_surface.n2": 1.0,
    "CSTAirfoil.te_upper": 0.001, "CSTAirfoil.te_lower": -0.001, "CSTAirfoil.n1": 0.5,
    "CSTAirfoil.n2": 1.0, "fit_cst_surface.te_offset": 0.001, "fit_cst_surface.n1": 0.5,
    "fit_cst_surface.n2": 1.0, "fit_cst.n1": 0.5, "fit_cst.n2": 1.0,
    "a0_from_le_index.index": 4.0, "four_digit_modified.thickness": 0.12,
    "four_digit_modified.le_index": 4.0, "four_digit_modified.x_max": 0.5,
    "four_digit_modified.a0": 0.25, "four_digit_modified.d1": 0.3,
    "naca4_half_thickness.thickness": 0.12, "k2_over_k1.p": 0.15, "k2_over_k1.m": 0.2,
    "reflexed_mean_line.p": 0.15, "reflexed_mean_line.m": 0.2, "reflexed_mean_line.k1": 15.0,
    "naca4_modified_section.thickness": 0.12, "naca4_modified_section.le_index": 4.0,
    "naca4_modified_section.x_max": 0.5, "naca4_modified_section.a0": 0.25,
    "naca4_modified_section.d1": 0.3, "naca16_section.thickness": 0.12,
    "naca16_section.cl_i": 0.2, "sixteen_te_min_monotone_length.thickness": 0.12,
    "sixteen_te_min_monotone_length.cl_i": 0.2, "sixteen_te_blend_length.thickness": 0.12,
    "sixteen_te_blend_length.cl_i": 0.2, "finite_scalar.x": 0.12,
    **{f"ParsecSurface.{n}": v for n, v in zip(
        ("x_crest", "z_crest", "curvature_crest", "z_te", "slope_te", "le_radius"), PU,
        strict=True)},
}  # fmt: skip
SCALAR_ROUTES = sorted(r for r, (kind, _) in ROUTES.items() if kind == "scalar")


def _canon(o: object) -> object:
    """A comparable image of a result: arrays by dtype, shape and bytes; numbers by type and
    repr (so a stored Decimal differs from a float); records by their public fields. A private
    field (ThicknessForm._scaled, the mapping) is represented by what it computes: the record's
    half_thickness at X and upper_curve(50)."""
    if isinstance(o, np.ndarray):
        return ("ndarray", o.dtype.str, o.shape, o.tobytes())
    if dataclasses.is_dataclass(o) and not isinstance(o, type):
        pub = tuple((f.name, _canon(getattr(o, f.name)))
                    for f in dataclasses.fields(o) if not f.name.startswith("_"))  # fmt: skip
        if isinstance(o, n6.ThicknessForm):
            pub += (("half_thickness", _canon(o.half_thickness(X))),
                    ("upper_curve", _canon(o.upper_curve(50))))  # fmt: skip
        return (type(o).__name__, pub)
    if isinstance(o, (tuple, list)):
        return tuple(_canon(v) for v in o)
    if o is None or isinstance(o, (bool, str)):
        return o
    if isinstance(o, (int, float, np.integer, np.floating)):
        return (type(o).__name__, repr(o))
    raise AssertionError(f"_canon: no image for {type(o).__name__}")


def test_valid_values_cover_every_scalar_route() -> None:
    assert set(VALID) == set(SCALAR_ROUTES)


@pytest.mark.parametrize("route", SCALAR_ROUTES)
@pytest.mark.parametrize("kind", ["Decimal", "Fraction"])
def test_decimal_and_fraction_give_the_float_result_in_every_scalar_slot(route, kind) -> None:
    """The public API promises Decimal and Fraction are accepted (finite_array); they are
    converted to the nearest double (Decimal(repr(v)) and Fraction(v) both convert back to v)
    and the result, stored fields included, must be identical to the float call's."""
    v = VALID[route]
    call = ROUTES[route][1]
    alt = Decimal(repr(v)) if kind == "Decimal" else Fraction(v)
    assert float(alt) == v
    assert _canon(call(alt)) == _canon(call(v))


@pytest.mark.parametrize("make", [Decimal, Fraction], ids=["Decimal", "Fraction"])
def test_decimal_and_fraction_weights_are_stored_as_floats(make) -> None:
    w = (0.17, 0.16, 0.15)
    a = cst.CSTAirfoil(tuple(make(repr(v)) if make is Decimal else make(v) for v in w),
                       tuple(-v for v in w))  # fmt: skip
    b = cst.CSTAirfoil(w, tuple(-v for v in w))
    assert a.upper == w and all(type(v) is float for v in a.upper)
    assert a.leading_edge_radius == b.leading_edge_radius  # 0.5 * Decimal used to raise TypeError
    ctrl = (0.02, 0.06, 0.05, 0.001)
    s = bs.BSplineSurface(tuple(make(repr(v)) if make is Decimal else make(v) for v in ctrl))
    assert s.control == ctrl and all(type(v) is float for v in s.control)
    assert np.array_equal(s(X), bs.BSplineSurface(ctrl)(X))
    pv = pa.ParsecSurface(*(make(repr(v)) if make is Decimal else make(v) for v in PU))
    assert all(type(getattr(pv, f)) is float for f in ("x_crest", "z_crest", "le_radius"))
    assert np.array_equal(pv(X), pa.ParsecSurface(*PU)(X))


def test_finite_scalar_returns_the_float() -> None:
    assert ty.finite_scalar("t", Decimal("0.12")) == 0.12
    assert type(ty.finite_scalar("t", np.float32(0.5))) is float
    with pytest.raises(ValueError, match="t must be a single number"):
        ty.finite_scalar("t", [0.1])


# ------------------------------------------------------------------------------------------
# VD-19: behaviour of the converted helpers beyond the probe matrix
# ------------------------------------------------------------------------------------------
def test_combine_normal_keeps_vertical_tangents_and_rejects_nan() -> None:
    # The a-series mean lines return dy_c/dx = ±inf at the ends (mean_line_a docstring); δ = ±π/2.
    x = np.array([0.0, 0.5, 1.0])
    yt = np.array([0.0, 0.05, 0.001])
    up, lo = ty.combine_normal(x, yt, np.zeros(3), np.array([np.inf, 0.0, -np.inf]))
    assert np.all(np.isfinite(up)) and np.all(np.isfinite(lo))
    assert up[2, 0] == 1.0 + 0.001 and lo[2, 0] == 1.0 - 0.001  # sin(-π/2) = -1 exactly
    with pytest.raises(ValueError, match="dyc must not be NaN"):
        ty.combine_normal(x, yt, np.zeros(3), np.array([0.0, np.nan, 0.0]))
    with pytest.raises(ValueError, match="yc must have the shape of x"):
        ty.combine_normal(x, yt, np.zeros(2), np.zeros(3))


def test_section_coordinates_and_numerical_error_validate_and_store_floats() -> None:
    up = np.column_stack([X, 0.05 + 0 * X])
    sec = ty.SectionCoordinates("s", X.tolist(), up.tolist(), (-up).tolist())
    assert isinstance(sec.stations, np.ndarray) and sec.stations.dtype == float
    with pytest.raises(ValueError, match="lower must be an \\(5, 2\\) array"):
        ty.SectionCoordinates("s", X, up, up[:4])
    with pytest.raises(ValueError, match="stations must be finite"):
        ty.SectionCoordinates("s", [0.0, np.inf], up[:2], up[:2])
    e = ty.NumericalError("ordinate", Decimal("1e-6"), "c", "m")
    assert e.value == 1e-6 and type(e.value) is float
    with pytest.raises(ValueError, match="value is the size of an estimate"):
        ty.NumericalError("ordinate", -1e-6, "c", "m")


def test_count_and_domain_checks_of_the_converted_helpers() -> None:
    with pytest.raises(ValueError, match="n must be an integer in \\[2, "):
        ty.cosine_stations(1)
    assert np.array_equal(ty.cosine_stations(np.int64(10)), ty.cosine_stations(10))
    with pytest.raises(ValueError, match="n must be an integer"):
        n6.thickness_form("64", 0.12).upper_curve(0)
    with pytest.raises(ValueError, match="s = \\(1 - x\\)/L must be >= 0"):
        nm.te_blend_weight(-0.1)
    with pytest.raises(ValueError, match="m \\(junction"):
        nm.k2_over_k1(0.15, 1.0)  # ZeroDivisionError before
    with pytest.raises(ValueError, match="p \\(position"):
        nm.k2_over_k1(1e200, 0.2)  # OverflowError before
    assert nm.a0_from_le_index(Decimal("9")) == nm.a0_from_le_index(9)
    with pytest.raises(ValueError, match="x/c must lie in"):
        nm.four_digit_modified(0.12).half_thickness(1.5)


def test_recover_parameters_validates_and_still_round_trips() -> None:
    s = pa.ParsecSurface(*PU)
    r = pa.recover_parameters(s.coefficients())
    for f in ("x_crest", "z_crest", "curvature_crest", "z_te", "slope_te", "le_radius"):
        assert getattr(r, f) == pytest.approx(getattr(s, f), rel=1e-9, abs=1e-12), f
    with pytest.raises(ValueError, match="coefficients must be 6 numbers"):
        pa.recover_parameters(np.ones(5))
    with pytest.raises(ValueError, match="coefficients: s' has no sign change"):
        pa.recover_parameters([1.0, 0.0, 0.0, 0.0, 0.0, 0.0])  # s = √x: monotone, no crest
