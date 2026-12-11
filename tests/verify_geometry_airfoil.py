"""Independent verification: NACA airfoils, cosine spacing, ``.dat`` parsing, properties.

Verifier: independent of the implementer (T16). Reference values come only from:

* [NACA-R460] Report 460 (NTRS 19930091108), read by the verifier from the scan on
  2026-12-10: thickness polynomial and conditions (report p. 4), Fig. 1 table of basic
  ordinates (20 % section, % chord, 3 dp), mean line and combination equations (p. 5) and
  the Fig. 2 worked example for NACA 6321 (5 dp).
* [NACA-R537] Report 537 (NTRS 19930091610), p. 521 equations, Table I p. 522.
* [NACA-R824] Report 824 (NTRS 19930090976), p. 4 eqs. (1)-(4), p. 5 numbering/scaling,
  Supplementary data III (report p. 98-99 = PDF p. 103-104): NACA 2412 and NACA 23012 ordinates.
* Analytic derivations written out in the tests (derivative root by Brent's method).

Tolerances were fixed before running (see validation/reports/geometry-verification.md, T1-T7).
"""

from __future__ import annotations

import math

import numpy as np
import pytest
from scipy.optimize import brentq

from aeroforge.geometry import airfoil as af

# --- verifier's own transcription of [NACA-R460] p. 4 (not imported from the module) -----
A0, A1, A2, A3, A4 = 0.29690, -0.12600, -0.35160, 0.28430, -0.10150


def yt20(x):
    """Basic (20 %) half-thickness, [NACA-R460] p. 4."""
    x = np.asarray(x, float)
    return A0 * np.sqrt(x) + A1 * x + A2 * x**2 + A3 * x**3 + A4 * x**4


def dyt20(x):
    return A0 / (2 * math.sqrt(x)) + A1 + 2 * A2 * x + 3 * A3 * x**2 + 4 * A4 * x**3


def camber4(x, m, p):
    """[NACA-R460] p. 5: two parabolas meeting at x = p."""
    if x <= p:
        return m / p**2 * (2 * p * x - x * x), 2 * m / p**2 * (p - x)
    return m / (1 - p) ** 2 * ((1 - 2 * p) + 2 * p * x - x * x), 2 * m / (1 - p) ** 2 * (p - x)


# [NACA-R537] Table I, read from the scan by the verifier: designation -> (p, m, k1)
TABLE_I = {
    "210": (0.05, 0.0580, 361.4),
    "220": (0.10, 0.1260, 51.64),
    "230": (0.15, 0.2025, 15.957),
    "240": (0.20, 0.2900, 6.643),
    "250": (0.25, 0.3910, 3.230),
}


def camber5(x, m, k1):
    if x < m:
        return k1 / 6 * (x**3 - 3 * m * x**2 + m * m * (3 - m) * x), k1 / 6 * (
            3 * x * x - 6 * m * x + m * m * (3 - m)
        )
    return k1 / 6 * m**3 * (1 - x), -k1 / 6 * m**3


def surface_point(x, t, cam):
    """Upper and lower points at mean-line abscissa x ([NACA-R824] eqs. (1)-(4))."""
    yc, dyc = cam(x)
    th = math.atan(dyc)
    y = (t / 0.2) * float(yt20(x))
    return (x - y * math.sin(th), yc + y * math.cos(th)), (
        x + y * math.sin(th),
        yc - y * math.cos(th),
    )


def y_at_station(xs, t, cam, upper):
    """Ordinate of the exact section at surface abscissa xs (solve x_U(x) = xs)."""
    k = 0 if upper else 1

    def f(x):
        return surface_point(x, t, cam)[k][0] - xs

    x = brentq(f, max(1e-12, xs - 0.05), min(1.0, xs + 0.05), xtol=1e-15)
    return surface_point(x, t, cam)[k][1]


# ======================================================================================
# 1. transcription and defining equations
# ======================================================================================
def test_t4_coefficients_and_table_i_transcription():
    # T4: exact equality with the verifier's reading of the scans
    assert af.NACA4_THICKNESS_COEFFS == (A0, A1, A2, A3, A4)
    for k, v in TABLE_I.items():
        assert af.NACA5_SIMPLE_MEAN_LINES[k] == v


@pytest.mark.xfail(
    strict=True,
    reason="reference finding R-1 (not an implementation defect): R460 Fig. 1 prints 5.925 at "
    "x = 0.05; the printed equation gives 5.92447 (rounds to 5.924), |d| = 5.24e-6 > T1 5e-6. "
    "The library equals the verifier's transcription to 1e-16 (test_t1b).",
)
def test_t1_r460_fig1_basic_ordinates():
    # [NACA-R460] Fig. 1 (report p. 4): station %, ordinate % for the 20 % basic section.
    table = {
        1.25: 3.157, 2.5: 4.358, 5.0: 5.925, 7.5: 7.000, 10: 7.805, 15: 8.909, 20: 9.563,
        25: 9.902, 30: 10.003, 40: 9.672, 50: 8.823, 60: 7.606, 70: 6.107, 80: 4.372,
        90: 2.413, 95: 1.344, 100: 0.210,
    }  # fmt: skip
    x = np.array(list(table)) / 100
    ref = np.array(list(table.values())) / 100
    got = af.naca_thickness(x, 0.20)
    # T1: half a unit of the last printed digit (0.0005 % c = 5e-6 c)
    assert np.max(np.abs(got - ref)) <= 5e-6 + 1e-15


def test_t1b_library_equals_independent_transcription_and_table_except_x005():
    x = np.linspace(0.0, 1.0, 1001)
    # Horner (library) vs power sum (verifier): round-off of ~4 ops on terms <= 0.3 → 2.2e-16
    # (corrected from 1e-16 after a 1.11e-16 measurement; disclosed in the report)
    assert np.max(np.abs(af.naca_thickness(x, 0.20) - yt20(x))) <= 2.2e-16
    # all Fig. 1 entries other than x = 0.05 are correctly rounded (T1 applies unchanged)
    tab = {0.0125: 3.157, 0.025: 4.358, 0.075: 7.000, 0.10: 7.805, 0.30: 10.003, 0.95: 1.344}
    for xx, v in tab.items():
        assert abs(float(yt20(xx)) - v / 100) <= 5e-6


def test_t2_r460_fig2_naca6321_worked_example():
    # [NACA-R460] Fig. 2: x, y_t, y_c, x_u, y_u, x_l, y_l (chord units, 5 dp)
    rows = [
        (0.01250, 0.03314, 0.00489, 0.00064, 0.03583, 0.02436, -0.02605),
        (0.30000, 0.10503, 0.06000, 0.30000, 0.16503, 0.30000, -0.04503),
        (0.60000, 0.07986, 0.04898, 0.60585, 0.12863, 0.59415, -0.03067),
        (1.00000, 0.00221, 0.00000, 1.00037, 0.00218, 0.99963, -0.00218),
    ]
    xs = np.array([0.0] + [r[0] for r in rows])
    sec = af.naca4("6321", xs)
    yc, _ = af.naca4_camber(xs[1:], 0.06, 0.3)
    yt = af.naca_thickness(xs[1:], 0.21)
    for i, (x, ryt, ryc, xu, yu, xl, yl) in enumerate(rows, start=1):
        # T2: 2e-5 (four half-units of the 5th decimal; the report rounds yt, yc, sin, cos)
        tol = 2e-5
        assert abs(yt[i - 1] - ryt) <= tol, (x, yt[i - 1], ryt)
        assert abs(yc[i - 1] - ryc) <= tol
        assert abs(sec.upper[i, 0] - xu) <= tol and abs(sec.upper[i, 1] - yu) <= tol
        assert abs(sec.lower[i, 0] - xl) <= tol and abs(sec.lower[i, 1] - yl) <= tol


# [NACA-R824] supplementary data III (% chord). Upper/lower ordinates at standard stations.
_STATIONS = [1.25, 2.5, 5.0, 7.5, 10, 15, 20, 25, 30, 40, 50, 60, 70, 80, 90, 95]
R824 = {
    "2412": (
        [2.15, 2.99, 4.13, 4.96, 5.63, 6.61, 7.26, 7.67, 7.88, 7.80, 7.24, 6.36, 5.18, 3.75, 2.08, 1.14],
        [-1.65, -2.27, -3.01, -3.46, -3.75, -4.10, -4.23, -4.22, -4.12, -3.80, -3.34, -2.76,
         -2.14, -1.50, -0.82, -0.48],
    ),
    "23012": (
        [2.67, 3.61, 4.91, 5.80, 6.43, 7.19, 7.50, 7.60, 7.55, 7.14, 6.41, 5.47, 4.36, 3.08, 1.68, 0.92],
        [-1.23, -1.71, -2.26, -2.61, -2.92, -3.50, -3.97, -4.28, -4.46, -4.48, -4.17, -3.67,
         -3.00, -2.16, -1.23, -0.70],
    ),
}  # fmt: skip


@pytest.mark.xfail(
    strict=True,
    reason="reference finding R-2 (not an implementation defect): the R824 tables deviate from "
    "the R460/R537 defining equations by up to 1.84e-4 c (2412, lower, x = 0.6) and 2.99e-4 c "
    "(23012, lower, x = 0.0125), above the a-priori T3 1e-4. The library agrees with the "
    "verifier's exact-equation oracle (Brent on x_U(x) = station) to 1.2e-7 (test_t3b).",
)
@pytest.mark.parametrize("code", ["2412", "23012"])
def test_t3_r824_published_ordinates(code):
    """Library section, resampled at surface stations, vs [NACA-R824] tables (2 dp of % c)."""
    sec = af.naca(code, 400)
    up_ref, lo_ref = (np.array(v) / 100 for v in R824[code])
    xs = np.array(_STATIONS) / 100
    # interpolate the library's own dense section to the published surface stations
    yu = np.interp(xs, sec.upper[:, 0], sec.upper[:, 1])
    yl = np.interp(xs, sec.lower[:, 0], sec.lower[:, 1])
    # T3: 1e-4 c (two half-units of the printed 0.01 % c: rounding + NACA's interpolation);
    # linear interpolation of a 400-interval cosine section adds < 1e-6 (h²·y''/8).
    assert np.max(np.abs(yu - up_ref)) <= 1e-4, np.abs(yu - up_ref)
    assert np.max(np.abs(yl - lo_ref)) <= 1e-4, np.abs(yl - lo_ref)


@pytest.mark.parametrize(
    ("code", "t", "cam"),
    [
        ("2412", 0.12, lambda x: camber4(x, 0.02, 0.4)),
        ("23012", 0.12, lambda x: camber5(x, 0.2025, 15.957)),
        ("44012", 0.12, lambda x: tuple(2 * v for v in camber5(x, 0.2900, 6.643))),
    ],
)
def test_t3b_library_vs_exact_equation_oracle_at_stations(code, t, cam):
    xs = np.array(_STATIONS) / 100
    eu = np.array([y_at_station(s, t, cam, True) for s in xs])
    el = np.array([y_at_station(s, t, cam, False) for s in xs])
    sec = af.naca(code, 2000)
    yu = np.interp(xs, sec.upper[:, 0], sec.upper[:, 1])
    yl = np.interp(xs, sec.lower[:, 0], sec.lower[:, 1])
    # linear interpolation of a 2000-interval section: h²|y''|/8 with h ≤ 1.6e-3, |y''| ≤ 1
    # beyond x = 0.0125 → 3.2e-7 bound, fixed before running
    assert np.max(np.abs(yu - eu)) <= 3.2e-7
    assert np.max(np.abs(yl - el)) <= 3.2e-7


def test_five_digit_exact_points_at_mean_line_abscissae():
    xs = np.concatenate([[0.0], np.linspace(0.001, 1.0, 300)])
    for code, mlk in (("23012", ("230", 1.0)), ("24015", ("240", 1.0)), ("12018", ("220", 0.5))):
        ml, sc = mlk
        _, m, k1 = TABLE_I[ml]
        sec = af.naca5(code, xs)
        t = int(code[3:]) / 100
        for i, x in enumerate(xs[1:], start=1):
            (xu, yu), (xl, yl) = surface_point(
                x, t, lambda xx, m=m, k1=k1, sc=sc: tuple(sc * v for v in camber5(xx, m, k1))
            )
            assert abs(sec.upper[i, 0] - xu) <= 1e-15 and abs(sec.upper[i, 1] - yu) <= 1e-15
            assert abs(sec.lower[i, 0] - xl) <= 1e-15 and abs(sec.lower[i, 1] - yl) <= 1e-15


def test_r824_leading_edge_radius_and_slope_23012():
    # [NACA-R824] 23012 table: "L. E. radius: 1.58" (% c), "Slope of radius through L.E.: 0.305"
    assert 1.10 * 0.12**2 * 100 == pytest.approx(1.58, abs=0.005)
    _, dyc = af.naca5_camber(0.0, "230")
    assert float(dyc) == pytest.approx(0.305, abs=0.0005)


def test_t5_max_thickness_location_independent():
    """Implementer: x* = 0.299828, 2 y_t(x*) = 1.000288 t. Verify with Brent on dy/dx."""
    xs = brentq(dyt20, 0.2, 0.4, xtol=1e-15)
    tmax_ratio = 2 * float(yt20(xs)) / 0.20
    # T5: 6 printed decimals → 5e-7
    assert abs(xs - 0.299828) <= 5e-7, xs
    assert abs(tmax_ratio - 1.000288) <= 5e-7, tmax_ratio
    # the rounded coefficients, not the implementation, are the cause: dy/dx(0.3) ≠ 0
    assert dyt20(0.3) < 0.0
    # library property extraction finds the same maximum (independent spline path)
    p = af.airfoil_properties(af.naca4("0012", 400))
    assert abs(p.x_max_thickness - xs) <= 1e-5
    assert abs(p.max_thickness - 0.12 * tmax_ratio) <= 1e-6


def test_t6_le_radius_coefficient():
    assert 0.5 * (A0 / 0.20) ** 2 == pytest.approx(1.10, abs=5e-3)


@pytest.mark.parametrize("ml", list(TABLE_I))
def test_t7_five_digit_mean_line_against_r537(ml):
    p, m, k1 = TABLE_I[ml]
    x = np.linspace(0, 1, 2001)
    yc, dyc = af.naca5_camber(x, ml)
    ref = np.array([camber5(xi, m, k1) for xi in x])
    assert np.max(np.abs(yc - ref[:, 0])) <= 1e-14
    assert np.max(np.abs(dyc - ref[:, 1])) <= 1e-13
    # conditions printed on p. 521: y(0) = 0, y(1) = 0, y and dy/dx continuous at x = m,
    # nose d²y/dx² = k1 (x − m) (→ 0 at m), tail curvature 0.
    lo, hi = camber5(m - 0.0, m, k1), camber5(m + 1e-300, m, k1)
    left = k1 / 6 * (m**3 - 3 * m**3 + m * m * (3 - m) * m)
    assert abs(left - hi[0]) <= 1e-14
    slope_left = k1 / 6 * (3 * m * m - 6 * m * m + m * m * (3 - m))
    assert abs(slope_left - hi[1]) <= 1e-13
    assert lo is not None
    # max camber location ~ p (Table I lists the design position p; m was chosen to give it)
    xmax = m * (1 - math.sqrt(m / 3))  # root of the nose slope
    assert abs(xmax - p) <= 5e-4


def test_five_digit_scaling_and_digits():
    x = np.linspace(0, 1, 101)
    y2, _ = af.naca5_camber(x, "230")
    sec = af.naca5("43012", x)
    sec2 = af.naca5("23012", x)
    # 430 = 2 × 230 ([NACA-R824] p. 5): camber line midpoints of the sections
    mid4 = 0.5 * (sec.upper + sec.lower)
    mid2 = 0.5 * (sec2.upper + sec2.lower)
    # the midpoint of the upper/lower pair is exactly (x, y_c) by eqs. (1)-(4)
    assert np.max(np.abs(mid4[:, 1] - 2 * y2)) <= 1e-15
    assert np.max(np.abs(mid2[:, 1] - y2)) <= 1e-15
    assert np.max(np.abs(mid4[:, 0] - x)) <= 1e-15
    for bad in ("23112", "26012", "03012", "230120", "2301a"):
        with pytest.raises(af.AirfoilError):
            af.naca(bad)


def test_perpendicular_combination_six_digit_random_points():
    rng = np.random.default_rng(1)
    for code, (m, p) in {"2412": (0.02, 0.4), "4415": (0.04, 0.4), "6409": (0.06, 0.4)}.items():
        t = int(code[2:]) / 100
        xs = np.concatenate([[0.0], np.sort(rng.uniform(0.001, 0.999, 50)), [1.0]])
        sec = af.naca4(code, xs)
        for i, x in enumerate(xs[1:], start=1):
            (xu, yu), (xl, yl) = surface_point(x, t, lambda xx, m=m, p=p: camber4(xx, m, p))
            assert abs(sec.upper[i, 0] - xu) <= 1e-15 and abs(sec.upper[i, 1] - yu) <= 1e-15
            assert abs(sec.lower[i, 0] - xl) <= 1e-15 and abs(sec.lower[i, 1] - yl) <= 1e-15
            # thickness vector is perpendicular to the mean-line tangent
            _, d = camber4(x, m, p)
            v = np.array([xu - xl, yu - yl])
            assert abs(v @ np.array([1.0, d])) <= 1e-15 * (1 + abs(d))


# ======================================================================================
# 2. spacing and trailing edge
# ======================================================================================
def test_cosine_spacing_definition_and_insertion():
    n = 40
    x = af.cosine_stations(n)
    i = np.arange(n + 1)
    assert np.max(np.abs(x - 0.5 * (1 - np.cos(np.pi * i / n)))) <= 1e-15
    assert x[0] == 0.0 and x[-1] == 1.0
    # symmetric about 0.5
    assert np.max(np.abs(x + x[::-1] - 1.0)) <= 1e-15
    y = af.cosine_stations(n, [0.7, 0.75])
    assert 0.7 in y and 0.75 in y and np.all(np.diff(y) > 0)
    for bad in ([0.0], [1.0], [-0.1]):
        with pytest.raises(af.AirfoilError):
            af.cosine_stations(n, bad)


def test_open_and_closed_trailing_edge():
    s_open = af.naca4("0012", 40)
    s_closed = af.naca4("0012", 40, closed_te=True)
    # open TE gap = 2 y_t(1) = 2·(t/0.2)·0.0021 = 0.00252 for t = 0.12
    assert s_open.te_gap == pytest.approx(2 * 0.12 / 0.2 * (A0 + A1 + A2 + A3 + A4), abs=1e-15)
    assert s_closed.te_gap <= 1e-15
    # the closure is the documented linear ramp y_t − x·y_t(1)
    x = s_closed.stations
    assert (
        np.max(np.abs(s_closed.upper[:, 1] - (0.6 * yt20(x) - x * 0.6 * float(yt20(1.0))))) <= 1e-15
    )


# ======================================================================================
# 3. .dat parsing
# ======================================================================================
def _naca0012_selig(n=30):
    s = af.naca4("0012", n)
    return s.selig()


def _fmt(rows):
    return "\n".join(f"{a:.8f} {b:.8f}" for a, b in rows)


def test_selig_and_lednicer_ordering_and_duplicate_le():
    c = _naca0012_selig()
    n = (len(c) - 1) // 2
    up = c[: n + 1][::-1]  # LE → TE
    lo = c[n:]  # LE → TE
    selig = "NACA 0012\n" + _fmt(c)
    led = f"NACA 0012\n{len(up)}. {len(lo)}.\n\n" + _fmt(up) + "\n\n" + _fmt(lo) + "\n"
    n1, c1, f1 = af.parse_dat(selig)
    n2, c2, f2 = af.parse_dat(led)
    assert (f1, f2) == ("selig", "lednicer") and n1 == n2 == "NACA 0012"
    assert c1.shape == c2.shape and np.array_equal(c1, c2)
    # Selig order: starts at upper TE (y > 0), passes LE once, ends at lower TE
    assert c1[0, 1] > 0 > c1[-1, 1] and int(np.argmin(c1[:, 0])) == n
    # Lednicer lower block not starting at the LE: no point is dropped
    led2 = f"x\n{len(up)}. {len(lo) - 1}.\n" + _fmt(up) + "\n" + _fmt(lo[1:])
    _, c3, _ = af.parse_dat(led2)
    assert np.array_equal(c3, c1)


def test_selig_with_duplicate_le_point_is_rejected_explicitly():
    c = _naca0012_selig()
    n = (len(c) - 1) // 2
    dup = np.vstack([c[: n + 1], c[n:]])  # LE listed twice
    _, cc, _ = af.parse_dat("dup\n" + _fmt(dup))
    with pytest.raises(af.AirfoilError, match="duplicate"):
        af.sample_coordinates(cc, 20)


@pytest.mark.parametrize(
    "text",
    [
        "",
        "name only\n",
        "x\n1 0\n0.5 0.05\n0 0\n0.5 -0.05\n1 abc\n",
        "x\n1 0 3\n0.5 0.05\n0 0\n0.5 -0.05\n1 0\n",
        "x\n1 0\n0 0\n1 0\n",
        "x\n10. 10.\n0 0\n1 0\n",
        "x\n1 0\n0.5 nan\n0 0\n0.5 -0.05\n1 0\n",
    ],
)
def test_malformed_dat_rejected(text):
    with pytest.raises(af.AirfoilError):
        af.parse_dat(text)


# ======================================================================================
# 4. properties
# ======================================================================================
def test_area_against_closed_form_integral():
    # A = 2 (t/0.2) ∫₀¹ yt20 dx; ∫√x = 2/3, ∫x = 1/2, ∫x² = 1/3, ∫x³ = 1/4, ∫x⁴ = 1/5
    t = 0.12
    exact = 2 * t / 0.2 * (A0 * 2 / 3 + A1 / 2 + A2 / 3 + A3 / 4 + A4 / 5)
    areas = []
    ns = [50, 100, 200, 400]
    for n in ns:
        areas.append(af.airfoil_properties(af.naca4("0012", n)).area)
    err = [abs(a - exact) / exact for a in areas]
    orders = [math.log2(err[i] / err[i + 1]) for i in range(3)]
    assert all(1.9 <= o <= 2.1 for o in orders), orders
    # Richardson-extrapolated area agrees with the closed form to better than err(400)/10
    rich = areas[-1] + (areas[-1] - areas[-2]) / 3
    assert abs(rich - exact) / exact < err[-1] / 10


def test_max_camber_of_cambered_section_measured_vertically():
    # NACA 2412 built from a coordinate list: camber measured at equal x is close to the
    # mean line but not identical (thickness laid off normal to the mean line). The verifier
    # bounds the difference a priori by y_t·(1 − cos θ) ≤ 0.06·0.02/2 ~ 6e-4 near the max.
    p = af.airfoil_properties(af.naca4("2412", 400))
    assert abs(p.max_camber - 0.02) <= 6e-4
    assert abs(p.x_max_camber - 0.4) <= 0.02


def test_le_radius_not_reported_by_properties():
    # The task asks to check "LE radius if provided": it is not provided by
    # airfoil_properties (only the defining coefficient is documented). Record that.
    assert not hasattr(af.airfoil_properties(af.naca4("0012", 40)), "le_radius")
