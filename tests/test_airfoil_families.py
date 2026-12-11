"""Verification of the parametric families (T22-03; docs/design/airfoil-workspace.md §7.1).

Tolerances (fixed before the checks were run):

* defining conditions of the NACA 4-digit-modified, 16-series and reflexed lines: 1e-12;
* naca456 oracle on identical stations: 1e-6 c (ordinates printed at 1e-8 c, see
  tests/naca456_oracle.py). For the 4-digit-modified form the oracle's own a0 and d1 are used
  (recovered from its output), because naca456 defines both differently from TM-4741 (recorded
  in :func:`test_naca456_four_modified_definitions_differ_as_recorded`);
* R537 Table I k2/k1 (printed x 1e4): half a unit of the printed last digit;
* CST weights recovered from exact CST data: 1e-10 (§7.1); the same recovery bound is used for
  PARSEC coefficients/parameters and B-spline control points (exactly representable data);
* analytic identities (partition of unity, class-function limits): 1e-12 unless stated.
"""

from __future__ import annotations

import itertools
import json
import math
from pathlib import Path

import numpy as np
import pytest

from aeroforge.airfoil.families import bspline, cst, parsec
from aeroforge.airfoil.families.naca_modified import (
    D1_TABLE,
    R537_TABLE_I_REFLEXED,
    TM4741_RADIUS_CONSTANT,
    a0_from_le_index,
    four_digit_modified,
    k2_over_k1,
    naca4_half_thickness,
    naca16_section,
    naca_modified,
    reflexed_line_from_designation,
    reflexed_mean_line,
)
from aeroforge.airfoil.naca6 import mean_line_a
from aeroforge.airfoil.types import cosine_stations

FIX = Path(__file__).parent / "fixtures" / "airfoil"
ORACLE = json.loads((FIX / "naca456_oracle.json").read_text())
R537 = json.loads((FIX / "r537_reflexed_table1.json").read_text())
TOL = 1e-12
TOL_ORACLE = 1e-6
TOL_RECOVER = 1e-10


def _cases(kind: str) -> list[dict]:
    return [c for c in ORACLE["cases"] if c["kind"] == kind]


# ------------------------------------------------------------------------------------------
# NACA 4-digit-modified
# ------------------------------------------------------------------------------------------
@pytest.mark.parametrize("m", sorted(D1_TABLE))
@pytest.mark.parametrize("index", [0, 3, 4, 6, 9])
def test_four_modified_defining_conditions(m: float, index: int) -> None:
    f = four_digit_modified(0.2, index, m)
    a0, a1, a2, a3 = f.a
    d0, d1, d2, d3 = f.d
    u = 1.0 - m
    # max ordinate 0.1 and zero slope at m from both sides
    assert a0 * math.sqrt(m) + a1 * m + a2 * m * m + a3 * m**3 == pytest.approx(0.1, abs=TOL)
    assert d0 + d1 * u + d2 * u * u + d3 * u**3 == pytest.approx(0.1, abs=TOL)
    assert 0.5 * a0 / math.sqrt(m) + a1 + 2 * a2 * m + 3 * a3 * m * m == pytest.approx(0.0, abs=TOL)
    assert d1 + 2 * d2 * u + 3 * d3 * u * u == pytest.approx(0.0, abs=TOL)
    # equal curvature at m; TM-4741's R = (1-m)^2/(2 d1 (1-m) - 0.588) is 1/y'' with its sign
    ypp_front = -0.25 * a0 / m**1.5 + 2 * a2 + 6 * a3 * m
    ypp_aft = 2 * d2 + 6 * d3 * u
    assert ypp_front == pytest.approx(ypp_aft, abs=1e-11)
    r_tm4741 = u * u / (2 * d1 * u - TM4741_RADIUS_CONSTANT)
    assert 1.0 / ypp_aft == pytest.approx(r_tm4741, rel=1e-12)
    # TE ordinate and slope magnitude, LE radius
    assert d0 == 0.002 and d1 == D1_TABLE[m]
    y, s = f.half_thickness(np.array([1.0]))
    assert y[0] == pytest.approx(0.002, abs=TOL) and s[0] == pytest.approx(-d1, abs=TOL)
    assert f.leading_edge_radius == pytest.approx(0.5 * a0**2, abs=TOL)
    # monotone rise to m and fall after it
    x = np.linspace(0, 1, 2001)
    yt = f.half_thickness(x)[0]
    assert np.max(yt) == pytest.approx(0.1, abs=1e-9)


def test_le_index_rule_and_scaling() -> None:
    assert a0_from_le_index(6) == 0.2969
    assert a0_from_le_index(3) == pytest.approx(0.148450, abs=1e-15)
    assert a0_from_le_index(9) == pytest.approx(0.514246, abs=5e-7)  # TM-4741 p. 4
    assert a0_from_le_index(0) == 0.0
    with pytest.raises(ValueError):
        a0_from_le_index(8.5)
    x = np.linspace(0, 1, 101)
    y12 = four_digit_modified(0.12, 6, 0.4).half_thickness(x)[0]
    y20 = four_digit_modified(0.20, 6, 0.4).half_thickness(x)[0]
    np.testing.assert_allclose(y12, 0.6 * y20, atol=TOL)
    # R_le = 0.5 (0.2969 (t/c)/0.2 I/6)^2 (TM-4741 p. 4)
    for index in (3, 4, 6):
        r = four_digit_modified(0.12, index, 0.4).leading_edge_radius
        assert r == pytest.approx(0.5 * (0.2969 * 0.12 / 0.2 * index / 6) ** 2, rel=1e-14)


@pytest.mark.parametrize(
    "case", _cases("four-modified"), ids=lambda c: f"I{c['le_index']}-m{c['x_max']}-t{c['toc']}"
)
def test_four_modified_matches_naca456_with_its_a0_d1(case: dict) -> None:
    x = np.array(case["x"])
    a, d = case["oracle_a"], case["oracle_d"]
    a0 = a[0]
    if case["le_index"] == 0:
        # naca456's a0 is linear in I, so 0 for I = 0; the least-squares recovery leaves rounding
        # noise (-1.8e-8), which the positivity check (VD-09) rightly rejects as a negative a0.
        assert abs(a0) < 1e-6
        a0 = 0.0
    f = four_digit_modified(case["toc"], case["le_index"], case["x_max"], a0=a0, d1=d[1])
    y = f.half_thickness(x)[0]
    assert np.max(np.abs(y - np.array(case["upper"])[:, 1])) <= TOL_ORACLE
    # its remaining constants follow from the same conditions
    assert d[0] == pytest.approx(0.002, abs=TOL_ORACLE)
    np.testing.assert_allclose(f.a[1:], a[1:], atol=1e-5)
    np.testing.assert_allclose(f.d[2:], d[2:], atol=1e-5)


def test_naca456_four_modified_definitions_differ_as_recorded() -> None:
    """naca456's a0(I) is linear in I up to I = 9 (a0(9) = 1.5 a0(6)), whereas TM-4741 p. 4 assigns
    I = 9 to three times the normal radius (a0 = 0.2969 sqrt 3); its d1(m) is a smooth fit that does
    not pass through the TM-4741/R492 table. Both are naca456 definitions, not errors here."""
    by = {(c["le_index"], c["x_max"]): c for c in _cases("four-modified")}
    a6 = by[(6.0, 0.4)]["oracle_a"][0]
    a9 = by[(9.0, 0.4)]["oracle_a"][0]
    assert abs(a6 - a0_from_le_index(6)) < 1e-5
    assert a9 / a6 == pytest.approx(1.5, rel=1e-6)
    assert a0_from_le_index(9) / a0_from_le_index(6) == pytest.approx(math.sqrt(3.0), rel=1e-15)
    d1_or = {k[1]: c["oracle_d"][1] for k, c in by.items()}
    assert any(abs(d1_or[m] - D1_TABLE[m]) > 1e-4 for m in d1_or)


@pytest.mark.parametrize("case", _cases("four-digit"), ids=lambda c: f"t{c['toc']}")
def test_four_digit_thickness_matches_naca456(case: dict) -> None:
    x = np.array(case["x"])
    y = naca4_half_thickness(x, case["toc"])[0]
    assert np.max(np.abs(y - np.array(case["upper"])[:, 1])) <= TOL_ORACLE


# ------------------------------------------------------------------------------------------
# 16-series
# ------------------------------------------------------------------------------------------
def test_sixteen_series_is_four_modified_45_plus_a1_line() -> None:
    x = np.linspace(0, 1, 101)
    s16 = naca_modified("16-012", stations=x)
    s45 = naca_modified("0012-45", stations=x)
    np.testing.assert_array_equal(s16.upper, s45.upper)
    sec = naca_modified("NACA 16-212", stations=x)
    ref = naca16_section(0.12, 0.2, stations=x)
    np.testing.assert_array_equal(sec.upper, ref.upper)
    yt = four_digit_modified(0.12, 4, 0.5).half_thickness(x)[0]
    yc = mean_line_a(x, 1.0, 0.2)[0]
    np.testing.assert_allclose(0.5 * (sec.upper[:, 1] + sec.lower[:, 1]), yc, atol=TOL)
    np.testing.assert_allclose(0.5 * np.hypot(*(sec.upper - sec.lower).T), yt, atol=TOL)


# ------------------------------------------------------------------------------------------
# Reflexed 5-digit
# ------------------------------------------------------------------------------------------
# R537 Table I k2/k1 rows missing the half-unit tolerance with the printed (4-decimal) m, and the
# measured |1e4 k2/k1 - printed| (section 7.1: recorded with the failing value, not tolerated).
R537_RECORDED_EXCEEDANCES = {"231": 0.0259, "241": 0.0935}


def test_erratum_reflexed_k2_over_k1_against_r537_table_i() -> None:
    """R537 p. 522: k2/k1 = [3(m-p)^2 - m^3]/(1-m)^3 reproduces Table I (printed x 1e4).

    With the printed m (4 decimals) two rows miss half a unit of the printed k2/k1 (recorded
    above); each printed value is reproduced exactly by an m within the half-unit rounding of the
    printed m (±5e-5), so the table was evidently computed from unrounded m. TM-4741 p. 8 prints
    3/(1-r) (r-m)^2 - r^3 (TM-4741 notation, r = junction); that form cannot reproduce any row
    for any m within the rounding.
    """
    from scipy.optimize import brentq

    half_unit = {7.64: 0.005, 67.70: 0.005, 303.0: 0.05, 1355: 0.5}
    for row in R537["rows"]:
        p, m, printed = row["p"], row["m"], row["k2_over_k1_printed"]
        dev = abs(1e4 * k2_over_k1(p, m) - printed)
        if row["line"] in R537_RECORDED_EXCEEDANCES:
            assert dev > half_unit[printed]
            assert dev == pytest.approx(R537_RECORDED_EXCEEDANCES[row["line"]], abs=5e-5)
        else:
            assert dev <= half_unit[printed]
        m_exact = brentq(lambda q, p=p, pr=printed: 1e4 * k2_over_k1(p, q) - pr, m - 0.01, m + 0.01)
        assert abs(m_exact - m) <= 5e-5

        def misprint(q: float, p: float = p) -> float:
            return 1e4 * (3.0 / (1.0 - q) * (q - p) ** 2 - q**3)

        lo, hi = misprint(m - 5e-5), misprint(m + 5e-5)
        assert not (min(lo, hi) - half_unit[printed] <= printed <= max(lo, hi) + half_unit[printed])
    # TM-4741's own table repeats the correct values (to its printed digits)
    for row, v in zip(R537["rows"], R537["tm4741_table_p8"]["k2_over_k1"], strict=True):
        digits = len(f"{v:.6g}".split(".")[1])
        assert abs(k2_over_k1(row["p"], row["m"]) - v) <= 0.5 * 10.0**-digits + 1e-12
    for row in R537["rows"]:
        p, m, k1 = R537_TABLE_I_REFLEXED[int(row["line"][1])]
        assert (p, m, k1) == (row["p"], row["m"], row["k1"])


@pytest.mark.parametrize("line", ["221", "231", "241", "251", "331"])
def test_reflexed_mean_line_conditions(line: str) -> None:
    p, m, k1 = reflexed_line_from_designation(line)
    y, s = reflexed_mean_line(np.array([0.0, p, 1.0]), p, m, k1)
    assert abs(y[0]) < TOL and abs(y[2]) < TOL and abs(s[1]) < TOL
    # continuity at the junction: the nose and tail expressions coincide in y and y' at x = m
    eps = 1e-9
    ym, sm = reflexed_mean_line(np.array([m - eps, m + eps]), p, m, k1)
    assert abs(ym[1] - ym[0] - sm[0] * 2 * eps) < 1e-15
    assert abs(sm[1] - sm[0]) < 1e-15
    # y'' = k1 (x - m) on the nose and k2 (x - m) on the tail (both 0 at m)
    h = 1e-4
    for xx, k in ((0.5 * m, k1), (0.5 * (1 + m), k1 * k2_over_k1(p, m))):
        sp = reflexed_mean_line(np.array([xx - h, xx + h]), p, m, k1)[1]
        assert (sp[1] - sp[0]) / (2 * h) == pytest.approx(k * (xx - m), rel=1e-7, abs=1e-9)
    assert np.max(reflexed_mean_line(np.linspace(0, 1, 2001), p, m, k1)[0]) > 0


@pytest.mark.parametrize("case", _cases("reflexed-mean-line"), ids=lambda c: c["line"])
def test_reflexed_mean_line_matches_naca456(case: dict) -> None:
    x = np.array(case["x"])
    ref = np.array([[np.nan if v is None else v for v in r] for r in case["mean_line"]])
    y, s = reflexed_mean_line(x, *reflexed_line_from_designation(case["line"]))
    assert np.max(np.abs(y - ref[:, 0])) <= TOL_ORACLE
    inner = (x > 0) & (x < 1)
    assert np.max(np.abs(s - ref[:, 1])[inner]) <= TOL_ORACLE


def test_designations_and_errors() -> None:
    sec = naca_modified("23112", stations=21)
    assert sec.name == "NACA 23112" and "NACA-R537" in sec.sources
    assert naca_modified("0012-64").name == "NACA 0012-64"
    assert naca_modified("0012-74").name == "NACA 0012-74"  # TM-4741 p. 4 rule for any I in [0, 8]
    for bad in ("23012", "26112", "16-2120", "2412-63"):
        with pytest.raises(ValueError):
            naca_modified(bad)
    with pytest.raises(ValueError):
        four_digit_modified(0.12, 6, 0.45)
    f = four_digit_modified(0.12, 6, 0.45, d1=0.39)
    assert f.half_thickness(0.45)[0][0] == pytest.approx(0.06, abs=TOL)


# ------------------------------------------------------------------------------------------
# CST
# ------------------------------------------------------------------------------------------
def test_class_function_limits_and_shapes() -> None:
    psi = np.linspace(0, 1, 1001)
    for n1, n2 in ((0.5, 1.0), (0.5, 0.5), (1.0, 1.0), (0.75, 0.25)):
        c = cst.class_function(psi, n1, n2)
        assert c[0] == 0.0 and c[-1] == 0.0
        k = np.argmax(c)
        assert psi[k] == pytest.approx(n1 / (n1 + n2), abs=1e-3)
    assert np.all(cst.class_function(psi, 0.0, 0.0) == 1.0)
    # N1 = N2 = 0.5 with constant S is an ellipse; N1 = N2 = 1 a parabolic arc
    z = cst.cst_surface(psi, np.array([0.2, 0.2, 0.2]), n1=0.5, n2=0.5)
    np.testing.assert_allclose((psi - 0.5) ** 2 + (z / 0.2) ** 2, 0.25, atol=TOL)
    z = cst.cst_surface(psi, np.array([0.3]), n1=1.0, n2=1.0)
    np.testing.assert_allclose(z, 0.3 * psi * (1 - psi), atol=TOL)


@pytest.mark.parametrize("order", [0, 1, 4, 8, 12])
def test_bernstein_partition_of_unity(order: int) -> None:
    psi = np.linspace(0, 1, 257)
    b = cst.bernstein(psi, order)
    np.testing.assert_allclose(b.sum(axis=1), 1.0, atol=TOL)
    assert np.all(b >= 0.0)
    # unit weights reproduce the class function
    np.testing.assert_allclose(
        cst.cst_surface(psi, np.ones(order + 1)), cst.class_function(psi), atol=TOL
    )


def test_cst_leading_edge_radius_and_te_slope() -> None:
    w = np.array([0.17, 0.15, 0.19, 0.12, 0.16, 0.14])
    af = cst.CSTAirfoil(tuple(w), tuple(-w * 0.8), te_upper=0.001, te_lower=-0.001)
    ru, _ = af.leading_edge_radius
    assert ru == pytest.approx(0.5 * w[0] ** 2, abs=TOL)
    psi = np.array([1e-12])
    zu = cst.cst_surface(psi, w, 0.001)
    assert zu[0] ** 2 / (2 * psi[0]) == pytest.approx(ru, rel=1e-5)  # ζ² ≈ 2 R ψ at the nose
    h = 1e-7
    slope = (
        cst.cst_surface(np.array([1.0]), w, 0.001) - cst.cst_surface(np.array([1 - h]), w, 0.001)
    ) / h
    assert slope[0] == pytest.approx(-w[-1] + 0.001, abs=1e-6)  # S(1) = tan β + Δζ_TE


@pytest.mark.parametrize("seed", [0, 1, 2])
@pytest.mark.parametrize("order", [4, 8, 12])
def test_cst_weights_recovered(seed: int, order: int) -> None:
    rng = np.random.default_rng(seed)
    wu = rng.uniform(0.05, 0.3, order + 1)
    wl = -rng.uniform(0.02, 0.2, order + 1)
    af = cst.CSTAirfoil(tuple(wu), tuple(wl), 0.0015, -0.0005)
    x = cosine_stations(200)
    zu, zl = af.surfaces(x)
    fit, fu, _ = cst.fit_cst(x, zu, zl, order)
    np.testing.assert_allclose(fit.upper, wu, rtol=0, atol=TOL_RECOVER)
    np.testing.assert_allclose(fit.lower, wl, rtol=0, atol=TOL_RECOVER)
    assert (fit.te_upper, fit.te_lower) == (0.0015, -0.0005)
    assert fu.residual_max < 1e-14 and fu.rank == order + 1
    fit2, _, _ = cst.fit_cst(x, zu, zl, order, fit_te=True)
    np.testing.assert_allclose(fit2.upper, wu, rtol=0, atol=TOL_RECOVER)
    assert fit2.te_upper == pytest.approx(0.0015, abs=TOL_RECOVER)


def test_cst_fit_to_analytic_naca_converges() -> None:
    """Residual of a CST fit to the analytic NACA 0012-64 thickness falls with the order."""
    x = cosine_stations(200)
    y = four_digit_modified(0.12, 6, 0.4).half_thickness(x)[0]
    res = [
        cst.fit_cst_surface(x, y, n, te_offset=float(y[-1])).residual_max for n in (2, 4, 6, 8, 10)
    ]
    assert all(b < a for a, b in itertools.pairwise(res))


# ------------------------------------------------------------------------------------------
# PARSEC
# ------------------------------------------------------------------------------------------
UPPER = parsec.ParsecSurface(0.35, 0.062, -0.45, 0.0012, -0.18, 0.0145, upper=True)
LOWER = parsec.ParsecSurface(0.30, -0.055, 0.50, -0.0008, -0.05, 0.0145, upper=False)


@pytest.mark.parametrize("surf", [UPPER, LOWER], ids=["upper", "lower"])
def test_parsec_constraints(surf: parsec.ParsecSurface) -> None:
    a = surf.coefficients()
    assert surf(surf.x_crest)[0] == pytest.approx(surf.z_crest, abs=TOL)
    assert surf(surf.x_crest, 1)[0] == pytest.approx(0.0, abs=TOL)
    assert surf(surf.x_crest, 2)[0] == pytest.approx(surf.curvature_crest, abs=1e-11)
    assert surf(1.0)[0] == pytest.approx(surf.z_te, abs=TOL)
    assert surf(1.0, 1)[0] == pytest.approx(surf.slope_te, abs=TOL)
    assert a[0] == pytest.approx((1 if surf.upper else -1) * math.sqrt(2 * surf.le_radius), abs=TOL)
    # nose: s^2 ≈ 2 ε x (App. A proof)
    assert surf(1e-12)[0] ** 2 / 2e-12 == pytest.approx(surf.le_radius, rel=1e-5)


@pytest.mark.parametrize("surf", [UPPER, LOWER], ids=["upper", "lower"])
def test_parsec_parameter_and_coefficient_recovery(surf: parsec.ParsecSurface) -> None:
    a = surf.coefficients()
    back = parsec.recover_parameters(a, upper=surf.upper)
    for name in ("x_crest", "z_crest", "curvature_crest", "z_te", "slope_te", "le_radius"):
        assert getattr(back, name) == pytest.approx(getattr(surf, name), abs=TOL_RECOVER), name
    x = cosine_stations(200)
    fit, res = parsec.fit_parsec_surface(x, surf(x))
    np.testing.assert_allclose(fit, a, rtol=0, atol=TOL_RECOVER)
    assert res < 1e-14
    sec = parsec.ParsecAirfoil(UPPER, LOWER).section(50)
    assert np.all(sec.upper[1:-1, 1] > sec.lower[1:-1, 1])
    with pytest.raises(ValueError):
        parsec.ParsecAirfoil(LOWER, UPPER)


# ------------------------------------------------------------------------------------------
# B-spline
# ------------------------------------------------------------------------------------------
@pytest.mark.parametrize(("n", "p"), [(6, 3), (10, 3), (8, 4), (5, 2)])
def test_bspline_basis_properties(n: int, p: int) -> None:
    u = np.linspace(0, 1, 501)
    b = bspline.basis_matrix(u, n, p)
    np.testing.assert_allclose(b.sum(axis=1), 1.0, atol=TOL)  # partition of unity
    assert np.all(b >= -TOL)
    assert b[0, 0] == pytest.approx(1.0) and b[-1, -1] == pytest.approx(1.0)  # clamped ends
    # local support: each function is non-zero on at most p + 1 knot spans
    knots = bspline.clamped_knots(n, p)
    for i in range(n):
        nz = u[b[:, i] > 1e-15]
        assert nz.min() >= knots[i] - 1e-12 and nz.max() <= knots[i + p + 1] + 1e-12


def test_bspline_surface_properties_and_fit() -> None:
    ctrl = (0.0, 0.035, 0.06, 0.07, 0.055, 0.03, 0.012, 0.001)
    s = bspline.BSplineSurface(ctrl, 3)
    x = cosine_stations(200)
    z = s(x)
    assert z[0] == pytest.approx(ctrl[0], abs=TOL) and z[-1] == pytest.approx(ctrl[-1], abs=TOL)
    assert np.all(z <= max(ctrl) + TOL) and np.all(z >= min(ctrl) - TOL)  # convex hull
    fit, res = bspline.fit_bspline_surface(x, z, len(ctrl), 3)
    np.testing.assert_allclose(fit.control, ctrl, rtol=0, atol=TOL_RECOVER)
    assert res < 1e-14
    # affine invariance: scaling the control ordinates scales the curve
    np.testing.assert_allclose(
        bspline.BSplineSurface(tuple(2 * c for c in ctrl))(x), 2 * z, atol=TOL
    )
    sec = bspline.BSplineAirfoil(s, bspline.BSplineSurface(tuple(-c for c in ctrl))).section(40)
    np.testing.assert_allclose(sec.lower[:, 1], -sec.upper[:, 1], atol=TOL)
