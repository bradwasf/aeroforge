"""Regression tests for the defects found by the independent verification of PR #35.

validation/reports/airfoil-families-verification.md, B.10 (VD-01 ... VD-10); resolutions in
validation/reports/airfoil-families.md, "Implementer resolution of verification". Tolerances
were fixed before these tests were run:

* VD-01: x strictly increasing on each surface beyond the nose region (design §2.5), exactly;
  TE points (1, y_c(1) ± y_t(1)) to 1e-15; outside the TE blend the section equals the exact
  normal combination bit for bit.
* VD-02: the analytic end-slope limit equals the sum evaluated at x = 1e-12 from the ends within
  1e-9 when the logarithms cancel (the remainder is O(x ln x)); otherwise its sign is that of
  the slope near the end. End ordinates are 0 to 1e-12 (the analytic-identity tolerance of the
  other airfoil tests; the closed form leaves ~1e-17 of rounding at x = 0).
* VD-05: the stated 6A ordinate step equals the jump measured across the switch to 1e-12.
"""

from __future__ import annotations

import math
from decimal import Decimal
from fractions import Fraction

import numpy as np
import pytest

from aeroforge.airfoil import naca6 as n6
from aeroforge.airfoil.families import bspline, cst, parsec
from aeroforge.airfoil.families import naca_modified as nm
from aeroforge.airfoil.types import (
    NOSE_REGION,
    SectionCoordinates,
    combine_normal,
    cosine_stations,
)


def _monotone(sec: SectionCoordinates) -> bool:
    sel = sec.stations >= NOSE_REGION
    return all(bool(np.all(np.diff(p[sel, 0]) > 0.0)) for p in (sec.upper, sec.lower))


# ------------------------------------------------------------------------------------------
# VD-01: cambered 16-series trailing edge
# ------------------------------------------------------------------------------------------
@pytest.mark.parametrize("t", [0.02, 0.06, 0.12, 0.21, 0.30, 0.39])
@pytest.mark.parametrize("cl", [-1.5, -0.5, 0.1, 0.2, 0.5, 0.9, 1.5])
def test_vd01_cambered_sixteen_series_monotone_with_te_across_the_chord(
    t: float, cl: float
) -> None:
    yte = 0.002 * t / 0.2
    for n in (20, 60, 100, 200, 400, 1000):
        sec = nm.naca16_section(t, cl, stations=n)
        assert _monotone(sec), (t, cl, n)
        assert sec.warnings == ()
        np.testing.assert_allclose(sec.upper[-1], [1.0, yte], rtol=0, atol=1e-15)
        np.testing.assert_allclose(sec.lower[-1], [1.0, -yte], rtol=0, atol=1e-15)
    # outside the blend the geometry is the unmodified normal combination (R824 eqs. 1-4)
    # L = max(L_min, y_t(1)) (option B, VD-18). L_min is the bisected minimum (VD-11): the criterion
    # holds at L_min and fails just below it; it also holds at L.
    lmin = nm.sixteen_te_min_monotone_length(t, cl)
    length = nm.sixteen_te_blend_length(t, cl)
    form = nm.four_digit_modified(t, 4.0, 0.5)
    assert length == max(lmin, form.te_half_thickness)
    assert nm._te_blend_min_slope(form, cl, lmin) >= nm.TE_BLEND_MARGIN
    assert nm._te_blend_min_slope(form, cl, lmin * (1.0 - 1e-6)) < nm.TE_BLEND_MARGIN
    assert nm._te_blend_min_slope(form, cl, length) >= nm.TE_BLEND_MARGIN
    assert length <= 0.0122  # documented bound for |c_li| <= 1.5, t/c < 0.4
    x = sec.stations
    keep = x <= 1.0 - length
    yt = nm.four_digit_modified(t, 4.0, 0.5).half_thickness(x)[0]
    yc, dyc = n6.mean_line_a(x, 1.0, cl)
    up, lo = combine_normal(x[keep], yt[keep], yc[keep], dyc[keep])
    np.testing.assert_array_equal(sec.upper[keep], up)
    np.testing.assert_array_equal(sec.lower[keep], lo)


@pytest.mark.parametrize(
    "make",
    [
        lambda n: n6.naca6("64-212", stations=n),
        lambda n: n6.naca6("65-415 a=0.5", stations=n),
        lambda n: n6.naca6("66-210", stations=n),
        lambda n: n6.naca6("63-618 a=0.5", stations=n),
        lambda n: n6.naca6("64A210", stations=n),
        lambda n: n6.naca6("65A410", stations=n),
        lambda n: nm.naca_modified("16-212", stations=n),
        lambda n: nm.naca_modified("16-509", stations=n),
        lambda n: nm.naca_modified("23112", stations=n),
        lambda n: nm.naca_modified("25118", stations=n),
    ],
)
def test_vd01_cambered_standard_sections_monotone_and_warning_free(make) -> None:
    for n in (40, 100, 200, 400):
        sec = make(n)
        assert _monotone(sec), (sec.name, n)
        assert not any("monotonic" in w for w in sec.warnings), (sec.name, n)


# ------------------------------------------------------------------------------------------
# VD-02: summed mean lines of opposite-sign design lift
# ------------------------------------------------------------------------------------------
LINES = [
    [(0.5, 0.4), (1.0, -0.1)],
    [(1.0, 0.4), (1.0, -0.1)],
    [(0.0, -0.2), (0.8, 0.5)],
    [(0.5, 0.3), (0.0, -0.2)],  # x -> 0 logarithms cancel: 0.3/1.5 = 0.2/1
    [(1.0, 0.4), (1.0, -0.4)],  # both ends cancel
    [(0.4, 0.3), (1.0, 0.2), (1.0, -0.2)],  # x -> 1 cancels
    [(0.3, 0.26), (0.8, -0.36)],  # x -> 0 cancels up to rounding (0.26/1.3 vs 0.36/1.8)
]


@pytest.mark.parametrize("lines", LINES)
def test_vd02_end_slopes_are_the_analytic_limits(lines) -> None:
    ends = np.array([0.0, 1.0])
    near = np.array([1e-12, 1.0 - 1e-12])
    y, s = n6.mean_lines_combined(ends, lines)
    _, s_near = n6.mean_lines_combined(near, lines)
    assert np.all(np.abs(y) <= 1e-12) and not np.any(np.isnan(s))
    for sl, sn in zip(s, s_near, strict=True):
        if math.isinf(sl):
            assert math.copysign(1.0, sl) == math.copysign(1.0, sn)
            assert abs(sn) > 0.05  # visibly diverging at 1e-12 from the end
        else:
            assert sl == pytest.approx(sn, abs=1e-9)
    sec = n6.naca6_section("64", 0.12, lines, stations=40)
    assert np.all(np.isfinite(sec.selig()))


def test_vd02_single_line_and_same_sign_sums_unchanged() -> None:
    x = np.linspace(0.0, 1.0, 51)
    for lines in ([(0.5, 0.3)], [(1.0, 0.2)], [(0.5, 0.2), (1.0, 0.3)]):
        y, s = n6.mean_lines_combined(x, lines)
        y_ref = sum(n6.mean_line_a(x, a, c)[0] for a, c in lines)
        s_ref = sum(n6.mean_line_a(x, a, c)[1] for a, c in lines)
        np.testing.assert_array_equal(y, y_ref)
        np.testing.assert_array_equal(s, s_ref)


# ------------------------------------------------------------------------------------------
# VD-03: non-finite inputs at every generator entry point
# ------------------------------------------------------------------------------------------
NAN, INF = float("nan"), float("inf")
NON_FINITE_CALLS = [
    lambda: n6.thickness_form("64", NAN),
    lambda: n6.mean_line_a(0.5, 0.5, NAN),
    lambda: n6.mean_line_a(NAN, 0.5, 0.2),
    lambda: n6.mean_line_6a_modified(0.5, INF),
    lambda: n6.naca6_section("64", 0.12, [(0.5, NAN)]),
    lambda: n6.naca6_section("64", 0.12, [(NAN, 0.2)]),
    lambda: n6.naca6_section("64", INF, []),
    lambda: n6.naca6a_section("64A", 0.1, -INF),
    lambda: n6.naca6_section("64", 0.12, [], stations=np.array([0.0, NAN, 1.0])),
    lambda: nm.four_digit_modified(NAN, 6.0, 0.4),
    lambda: nm.four_digit_modified(0.12, 6.0, 0.4, a0=INF),
    lambda: nm.four_digit_modified(0.12, 6.0, 0.4, d1=NAN),
    lambda: nm.naca4_modified_section(0.12, NAN, 0.4),
    lambda: nm.naca16_section(0.12, NAN),
    lambda: nm.naca16_section(INF, 0.2),
    lambda: nm.reflexed_mean_line(0.5, 0.15, NAN, 15.8),
    lambda: nm.naca4_half_thickness(0.5, INF),
    lambda: cst.CSTAirfoil((0.2, NAN), (-0.2,)),
    lambda: cst.CSTAirfoil((0.2,), (-0.2,), te_upper=INF),
    lambda: cst.CSTAirfoil((0.2,), (-0.2,), n1=NAN),
    lambda: cst.fit_cst_surface(np.array([0.0, 0.5, 1.0]), np.array([0.0, NAN, 0.0]), 1),
    lambda: parsec.ParsecSurface(0.4, NAN, -0.4, 0.0, -0.1, 0.01),
    lambda: parsec.fit_parsec_surface(np.array([0.1, 0.5, 1.0]), np.array([0.0, INF, 0.0])),
    lambda: bspline.BSplineSurface((0.0, NAN, 0.0, 0.0)),
    lambda: bspline.fit_bspline_surface(np.array([0.0, 0.5, 1.0]), np.array([0.0, NAN, 0.0]), 2),
]


@pytest.mark.parametrize("call", NON_FINITE_CALLS)
def test_vd03_non_finite_inputs_raise(call) -> None:
    with pytest.raises(ValueError, match="finite"):
        call()


# ------------------------------------------------------------------------------------------
# VD-04, VD-08, VD-09: input domains
# ------------------------------------------------------------------------------------------
@pytest.mark.parametrize("des", ["23100", "23140", "23199"])
def test_vd04_reflexed_thickness_digits_range_checked(des: str) -> None:
    with pytest.raises(ValueError, match="thickness digits"):
        nm.naca5_reflexed_section(des)
    nm.naca5_reflexed_section(des[:3] + "39")
    nm.naca5_reflexed_section(des[:3] + "01")


def test_vd08_naca4_modified_section_takes_a0_and_d1() -> None:
    sec = nm.naca4_modified_section(0.12, 6.0, 0.65, d1=0.9, stations=60)
    form = nm.four_digit_modified(0.12, 6.0, 0.65, d1=0.9)
    np.testing.assert_array_equal(sec.upper[:, 1], form.half_thickness(sec.stations)[0])
    sec = nm.naca4_modified_section(0.12, 6.0, 0.4, a0=0.0, stations=60)
    assert sec.upper[1, 1] > 0.0 and "a0=0" in sec.name
    with pytest.raises(ValueError, match="crosses zero"):
        nm.naca4_modified_section(0.12, 6.0, 0.65, d1=0.2)


def test_vd09_root_count_is_exact_at_double_and_end_roots() -> None:
    """The positivity check counts roots by Sturm's theorem in rationals: a double root (a
    tangential zero, which a tolerance on np.roots' imaginary parts decides by rounding) counts,
    a root at either end of the open interval does not, and ``(0, √m)`` is exact for an
    irrational ``√m``."""
    has = nm._has_root
    one = Fraction(1)
    assert has([0.25, -1.0, 1.0], one)  # (s - 1/2)^2: tangent at 1/2
    assert not has([0.25 + 2.0**-52, -1.0, 1.0], one)  # minimum +2^-52: no root
    assert has([0.25 - 2.0**-54, -1.0, 1.0], one)  # minimum -2^-54: two roots
    assert not has([0.0, 1.0, 1.0], one)  # root at 0 only (and at -1)
    assert not has([-1.0, 0.0, 1.0], one)  # root at the end 1, open interval
    assert has([-1.0, 0.0, 1.0], one + Fraction(2.0**-52))
    assert not has([2.0, 0.0, -1.0], Fraction(2), sqrt_hi=True)  # root exactly at √2
    assert has([2.0, 0.0, -1.0], Fraction(2) + Fraction(2.0**-50), sqrt_hi=True)
    assert not has([2.0, 0.0, -1.0], Fraction(2) - Fraction(2.0**-50), sqrt_hi=True)
    # s - √2 has no rational coefficients; s - 1.4142135623730951 (just above √2) has its root
    # inside (0, √2.0000000000000004) but not inside (0, √2)
    r = math.sqrt(2.0)
    assert r * r > 2.0
    assert not has([-r, 1.0], Fraction(2), sqrt_hi=True)
    assert has([-r, 1.0], Fraction(2) + Fraction(2.0**-51), sqrt_hi=True)
    assert has([-1.0, 0.0, 3.0, 0.0, -3.0, 1.0], Fraction(3, 2))  # (s - 1)^3, triple root


def _constants_by_decimal(m: float, a0: float, d1: float) -> list[float]:
    """Independent oracle for the 4-digit-modified constants: Cramer's rule in 80-digit decimal
    arithmetic on the same binary64 inputs (Decimal(float) is exact), rounded by float()."""
    from decimal import Context, localcontext

    with localcontext(Context(prec=80)):
        dm, da0, dd1 = Decimal(m), Decimal(a0), Decimal(d1)
        tenth, d0 = Decimal.from_float(0.1), Decimal(nm.D0)  # the binary64 0.1, as the code
        u = 1 - dm
        r1, r2 = tenth - d0 - dd1 * u, -dd1
        d2 = (3 * r1 - u * r2) / (u * u)
        d3 = (u * r2 - 2 * r1) / (u * u * u)
        ypp = 2 * d2 + 6 * d3 * u
        sm = dm.sqrt()
        a = [[dm, dm * dm, dm**3], [Decimal(1), 2 * dm, 3 * dm * dm], [Decimal(0), Decimal(2), 6 * dm]]
        b = [tenth - da0 * sm, -da0 / (2 * sm), ypp + da0 / (4 * dm * sm)]

        def det(q):
            return (q[0][0] * (q[1][1] * q[2][2] - q[1][2] * q[2][1])
                    - q[0][1] * (q[1][0] * q[2][2] - q[1][2] * q[2][0])
                    + q[0][2] * (q[1][0] * q[2][1] - q[1][1] * q[2][0]))  # fmt: skip

        dt = det(a)
        sol = [det([[b[r] if c == k else a[r][c] for c in range(3)] for r in range(3)]) / dt
               for k in range(3)]  # fmt: skip
        return [float(v) for v in (*sol, d2, d3)]


@pytest.mark.parametrize(
    ("m", "a0", "d1"),
    [
        (0.6092203158500072, 0.4866385048244082, 0.04456836225893745),
        (0.8065262513909601, 0.17723054053071993, 1.362903097516028),
        (0.3, 0.2969, 0.234),
        (0.65, 0.2969, 0.9),
        (0.05, 0.1, 0.3),
        (0.95, 0.5, 2.5),
    ],
)
def test_vd09_constants_are_correctly_rounded(m: float, a0: float, d1: float) -> None:
    """The constants are the exact solution of the conditions on the binary64 inputs, rounded
    once: bit-equal to an independent 80-digit decimal solve, so the same on every platform."""
    assert list(nm._solve_constants(m, a0, d1)) == _constants_by_decimal(m, a0, d1)


def test_vd09_near_tangent_form_is_decided_the_same_way_on_every_build() -> None:
    """Within about 1e-14 relative of tangency (review of #164): with constants from
    np.linalg.solve this form was rejected with Accelerate and accepted with OpenBLAS. With
    correctly rounded constants and the exact root count it is rejected on every build (the
    Linux arm64 OpenBLAS cross-check gives the same constant bits and decision)."""
    m, a0, d1 = 0.6092203158500072, 0.4866385048244082, 0.04456836225893745
    assert [v.hex() for v in nm._solve_constants(m, a0, d1)] == [
        "-0x1.c7ada4fde4c98p+0", "0x1.05f8e2332b7bfp+2", "-0x1.948fc7a573d6bp+1",
        "0x1.b27759f210bf1p+0", "-0x1.7f0cd3a2c09cfp+1",
    ]  # fmt: skip
    with pytest.raises(ValueError, match="crosses zero"):
        nm.four_digit_modified(0.2, 6.0, m, a0=a0, d1=d1)


def test_vd09_accepted_near_tangent_form_is_within_its_rounding_bound() -> None:
    """The exact polynomial of an accepted form is positive; its float evaluation is not
    clamped and can dip below 0 by round-off, at most gamma_10·s·Σ|c_i||b_i(x)| (the roundings
    of half_thickness; docs/modules/airfoil-geometry.md). On this near-tangent form it gives
    -1.4e-17 at the minimum, within the bound of about 2.8e-16."""
    f = nm.four_digit_modified(0.2, 6.0, 0.8065262513909601, a0=0.17723054053071993,
                               d1=1.362903097516028)  # fmt: skip
    u = 2.0**-53

    def gamma(k: int) -> float:
        return k * u / (1 - k * u)

    a0, a1, a2, a3 = f.a
    d0, d1, d2, d3 = f.d
    x = np.unique(np.concatenate([np.linspace(0.0, 1.0, 4001),
                                  0.183950202468 + np.arange(-2000, 2001) * 2e-12]))  # fmt: skip
    y = f.half_thickness(x)[0]
    uu = 1.0 - x
    terms = np.where(
        x < f.x_max,
        abs(a0) * np.sqrt(x) + abs(a1) * x + abs(a2) * x**2 + abs(a3) * x**3,
        abs(d0) + abs(d1) * uu + abs(d2) * uu**2 + abs(d3) * uu**3,
    )
    bound = gamma(10) * f.scale * terms
    assert np.all(y >= -bound)
    assert y.min() < 0.0  # the round-off case is exercised (exact value is positive)


def test_vd09_every_tabulated_form_is_accepted_and_positive() -> None:
    x = np.linspace(0.0, 1.0, 4001)[1:]
    for m in sorted(nm.D1_TABLE):
        for index in (0, 1, 2, 3, 4, 5, 6, 7, 8, 9):
            y = nm.four_digit_modified(0.12, index, m).half_thickness(x)[0]
            assert y.min() > 0.0, (m, index)


# ------------------------------------------------------------------------------------------
# VD-05 / VD-06: warnings
# ------------------------------------------------------------------------------------------
def test_vd05_six_a_step_warning_states_the_measured_jump() -> None:
    eps = 1e-12
    xs = np.array([n6.SIX_A_SWITCH_X - eps, n6.SIX_A_SWITCH_X])
    y = n6.mean_line_6a_modified(xs, 1.0)[0]
    assert n6.SIX_A_ORDINATE_STEP == pytest.approx(y[1] - y[0], abs=1e-11)
    # the straight line lies above the scaled a = 0.8 curve: y jumps up by 5.908e-4 c_li
    # (the verification report quotes it as curve minus line, -5.908e-4)
    assert n6.SIX_A_ORDINATE_STEP == pytest.approx(5.908e-4, abs=5e-8)
    sec = n6.naca6("64A210")
    step = [w for w in sec.warnings if "ordinate step" in w]
    assert len(step) == 1 and f"{n6.SIX_A_ORDINATE_STEP * 0.2:.3e}" in step[0]
    assert not any("ordinate step" in w for w in n6.naca6("64A010").warnings)


def test_vd06_six_a_fine_stations_overshoot_is_reported() -> None:
    """Cambered 6A sections at >= 1000 stations: the mapped TE (vertical tangent at phi = pi)
    combined with the straight-line camber slope puts upper-surface points just beyond x = 1 (up
    to 1.8e-6 c measured, 64A610), aft of 0.95 where TM-4741 p. 11 calls the 6A profile "not
    useful". Recorded here; reported by the section warning, not reshaped."""
    sec = n6.naca6("64A610", stations=1000)
    assert any("upper surface x is not monotonic" in w for w in sec.warnings)
    assert 0.0 < sec.upper[:, 0].max() - 1.0 < 2e-6
    assert _monotone(n6.naca6("64A610", stations=400))


def test_vd06_non_monotone_surfaces_are_reported() -> None:
    sec = nm.naca5_reflexed_section("82137", stations=60)
    assert any("not monotonic beyond the nose region" in w for w in sec.warnings)
    sec = n6.naca6a_section("65A", 0.39, 1.5, stations=120)
    assert any("upper surface x is not monotonic" in w for w in sec.warnings)


# ==========================================================================================
# Round 2 (verification report Part C.B): VD-11 ... VD-15. Tolerances fixed before running:
# C2 weight identities exact; a corner is a one-sided angle difference that does not shrink with
# h (a smooth join shrinks in proportion to h); displacement figures to 1e-12 relative at x = 1
# and the documented sup to 1 %; ValueError for every invalid input.
# ==========================================================================================
def test_vd11_blend_weight_is_c2() -> None:
    w, dw = nm.te_blend_weight(np.array([0.0, 0.5, 1.0, 2.0]))
    np.testing.assert_array_equal(w, [0.0, 0.5, 1.0, 1.0])
    np.testing.assert_array_equal(dw[[0, 2, 3]], [0.0, 0.0, 0.0])
    for h in (1e-3, 1e-4, 1e-5, 1e-6):  # w' = 30 s^2 (1 - s)^2 -> w'' -> 0 at both ends
        _, d = nm.te_blend_weight(np.array([h, 1.0 - h]))
        assert np.all(d / h <= 30.0 * h * (1.0 + 1e-6))


def _corner(t: float, cl: float, h: float) -> float:
    x0 = 1.0 - nm.sixteen_te_blend_length(t, cl)
    sec = nm.naca16_section(t, cl, stations=np.array([0.0, x0 - h, x0, x0 + h, 1.0]))
    out = 0.0
    for p in (sec.upper, sec.lower):
        a1 = math.atan2(*(p[2] - p[1])[::-1])
        a2 = math.atan2(*(p[3] - p[2])[::-1])
        out = max(out, abs(math.degrees(a2 - a1)))
    return out


@pytest.mark.parametrize("t", [0.02, 0.12, 0.39])
@pytest.mark.parametrize("cl", [-1.5, -0.5, -0.2, 0.2, 0.5, 1.5])
def test_vd11_no_corner_at_blend_start(t: float, cl: float) -> None:
    """Round 1 had 0.41-27.7 deg corners here (linear weight). A corner would not shrink with h."""
    big, small = _corner(t, cl, 1e-7), _corner(t, cl, 1e-8)
    assert big < 0.01
    assert small <= 0.2 * big + 1e-9


# Last-panel included TE angle (deg) at n cosine intervals, measured after the round-3 change
# (option B: L = max(L_min, y_t(1)), VD-18). Round 2 (C2 weight, L = L_min): 16-212 30.866 / 49.804 /
# 33.719 / 29.889, 16-512 30.634 / 40.697 / 28.240 / 24.431. Round 1 (linear weight, ladder L):
# 16-212 30.866 / 32.735 / 33.318 / 34.854, 16-512 30.634 / 39.535 / 41.968 / 47.197; 16-012
# 30.910 / 31.167 / 31.176 / 31.178.
TE_ANGLE_R3 = {0.2: {20: 30.866, 100: 31.162, 200: 30.455, 1000: 29.880},
               0.5: {20: 30.634, 100: 31.038, 200: 27.150, 1000: 24.427}}  # fmt: skip


def _te_angle(up: np.ndarray, lo: np.ndarray) -> float:
    tu, tl = up[-1] - up[-2], lo[-1] - lo[-2]
    return math.degrees(abs(math.atan2(tu[1], tu[0]) - math.atan2(tl[1], tl[0])))


def test_vd11_te_angle_recorded() -> None:
    for cl, row in TE_ANGLE_R3.items():
        for n, v in row.items():
            sec = nm.naca16_section(0.12, cl, stations=n)
            assert _te_angle(sec.upper, sec.lower) == pytest.approx(v, abs=1e-3)


def test_vd11_te_angle_ceiling_of_any_constant_direction() -> None:
    """For 16-512 at 1000 intervals no thickness direction held constant over the last panel
    gives a last-panel angle above 27.435 deg (-12.0 % of 16-012): the a = 1 line's own slope
    (-0.55 over that panel) shears the wedge. Within 10 % of 16-012 (verifier R1.8) is therefore
    reachable only through the rotation rate of the blend, which is what opened round 1's angle
    to +51 %."""
    x = cosine_stations(1000)[-2:]
    yt = nm.four_digit_modified(0.12, 4.0, 0.5).half_thickness(x)[0]
    yc = n6.mean_line_a(x, 1.0, 0.5)[0]
    best = 0.0
    for th in np.linspace(-math.pi / 2, math.pi / 2, 200001):
        nv = np.array([-math.sin(th), math.cos(th)])
        mid = np.column_stack([x, yc])
        up, lo = mid + np.outer(yt, nv), mid - np.outer(yt, nv)
        if up[1, 0] > up[0, 0] and lo[1, 0] > lo[0, 0]:
            best = max(best, _te_angle(up, lo))
    assert best == pytest.approx(27.435, abs=1e-3)
    assert best / 31.178 - 1.0 == pytest.approx(-0.120, abs=1e-3)


def _shift(t: float, cl: float, x: np.ndarray) -> np.ndarray:
    sec = nm.naca16_section(t, cl, stations=x)
    yt = nm.four_digit_modified(t, 4.0, 0.5).half_thickness(x)[0]
    yc, dyc = n6.mean_line_a(x, 1.0, cl)
    up, lo = combine_normal(x, yt, yc, dyc)
    return np.maximum(np.hypot(*(sec.upper - up).T), np.hypot(*(sec.lower - lo).T))


@pytest.mark.parametrize("t", [0.02, 0.12, 0.21, 0.39])
@pytest.mark.parametrize("cl", [-1.5, -0.1, 0.2, 0.5, 1.5])
def test_vd12_largest_displacement_is_sqrt2_te_half_thickness_at_x1(t: float, cl: float) -> None:
    yte = 0.002 * t / 0.2
    length = nm.sixteen_te_blend_length(t, cl)
    tail = 1.0 - np.logspace(-16, math.log10(length), 20001)[::-1]
    x = np.unique(np.concatenate([cosine_stations(1000), tail, [1.0]]))
    s = _shift(t, cl, x)
    assert s[-1] == pytest.approx(math.sqrt(2.0) * yte, rel=1e-12)
    assert s[:-1].max() < s[-1]


def test_vd12_documented_sup_below_te() -> None:
    """Module doc §3.1: the sup over x < 1 (the shift tends to it as x -> 1, where w -> 0)."""
    for (t, cl), doc in {(0.12, 0.2): 6.28e-4, (0.39, 1.5): 4.86e-3}.items():
        length = nm.sixteen_te_blend_length(t, cl)
        x = np.unique(
            np.concatenate([[0.0, 1.0], 1.0 - np.logspace(-16, math.log10(length), 20001)])
        )
        assert _shift(t, cl, x)[:-1].max() == pytest.approx(doc, rel=1e-2)


VD13_INVALID = {
    "4-digit-modified Decimal sNaN (cache hash)": lambda: nm.four_digit_modified(Decimal("sNaN")),
    "4-digit-modified int 1e400": lambda: nm.four_digit_modified(10**400),
    "4-digit-modified list": lambda: nm.four_digit_modified([0.1]),
    "4-digit-modified object": lambda: nm.four_digit_modified(object()),
    "4-digit-modified x_max 1e-300 with d1": lambda: nm.naca4_modified_section(
        0.12, 6, 1e-300, d1=0.3
    ),
    "thickness_form Decimal sNaN": lambda: n6.thickness_form("64", Decimal("sNaN")),
    "thickness_form family None": lambda: n6.thickness_form(None, 0.1),
    "blend length int 1e400": lambda: nm.sixteen_te_blend_length(10**400, 0.2),
    "naca16 c_li int 1e400": lambda: nm.naca16_section(0.12, 10**400),
    "stations int 1e400": lambda: nm.naca16_section(0.12, 0.2, stations=10**400),
    "stations string": lambda: nm.naca16_section(0.12, 0.2, stations="abc"),
    "stations mixed": lambda: nm.naca16_section(0.12, 0.2, stations=[0, "a", 1]),
    "naca6 designation None": lambda: n6.naca6(None),
    "naca6 mean_lines None": lambda: n6.naca6_section("64", 0.12, None),
    "naca6a family int": lambda: n6.naca6a_section(64, 0.1, 0.2),
    "reflexed designation int": lambda: nm.naca5_reflexed_section(23112),
    "naca_modified None": lambda: nm.naca_modified(None),
    "mean_line_a int 1e400": lambda: n6.mean_line_a(0.5, 10**400, 0.2),
    "CST object weight": lambda: cst.CSTAirfoil(upper=(object(),), lower=(-0.1,)),
    "PARSEC string": lambda: parsec.ParsecSurface("x", 0.1, -0.4, 0.0, -0.1, 0.01),
    "B-spline degree string": lambda: bspline.BSplineSurface((0.0, 0.05, 0.0), degree="2"),
}


@pytest.mark.parametrize("case", sorted(VD13_INVALID))
def test_vd13_invalid_input_raises_value_error_only(case: str) -> None:
    with pytest.raises(ValueError):
        VD13_INVALID[case]()


def test_vd14_parsec_schema_box_gives_bounded_coordinates() -> None:
    """Derivation of the schema bounds' finiteness guarantee (module doc §5). Each ordinate is
    linear in the parameters, s(x) = g(x; x_crest)·p, so over the schema box |s| is at most
    Σ|g_i|·B_i with B = (|z_crest| 1, |z_te| 1, 0, |slope_te| 10, |curvature_crest| 1000,
    |a1| = sqrt(2·0.5) = 1). Over x_crest in [0.05, 0.95] this is 4.25e4 c (at x_crest = 0.95):
    absurd for an airfoil, but finite, so no schema-valid PARSEC input overflows."""
    x = np.unique(
        np.concatenate(
            [np.linspace(0, 1, 4001), 1 - np.logspace(-12, -3, 200), np.logspace(-12, -3, 200)]
        )
    )
    bounds = np.array([1.0, 1.0, 0.0, 10.0, 1000.0, 1.0])
    worst = 0.0
    for xc in np.linspace(0.05, 0.95, 1801):
        m = np.vstack([parsec.basis(xc)[0], parsec.basis(1.0)[0], parsec.basis(xc, 1)[0],
                       parsec.basis(1.0, 1)[0], parsec.basis(xc, 2)[0], np.eye(6)[0]])  # fmt: skip
        worst = max(worst, float(np.max(np.abs(parsec.basis(x) @ np.linalg.inv(m)) @ bounds)))
    assert worst == pytest.approx(42462.72, rel=1e-6)
    # a corner of the box generates finite coordinates
    up = parsec.ParsecSurface(0.95, 1.0, 1000.0, -1.0, 10.0, 0.5)
    lo = parsec.ParsecSurface(0.05, -1.0, -1000.0, 1.0, -10.0, 0.5, upper=False)
    assert np.all(np.isfinite(parsec.ParsecAirfoil(up, lo).section(200).selig()))


# Cases whose overflow is decided by the exact values, not by rounding: with x_crest = 0.3 the
# exact coefficients of z_crest = 1e307 reach 24·DBL_MAX and those of curvature_crest = 1e308
# 9.0·DBL_MAX (rational elimination on the binary64 matrix), and 2·1e308 already overflows
# under the square root of a_1. Until the scaled solve, z_crest = 1e305 and
# curvature_crest = 1e307 were listed here; their exact coefficients (0.24 and 0.90·DBL_MAX) and
# ordinates (8.0e-4 and 2.9e-3·DBL_MAX) are within range, and whether they raised depended on
# LAPACK's intermediates (Accelerate raised for both, OpenBLAS for one). They are now required
# to be finite and accurate (next test).
@pytest.mark.parametrize(
    "kw", [{"z_crest": 1e307}, {"curvature_crest": 1e308}, {"le_radius": 1e308}]
)
def test_vd14_parsec_overflow_raises(kw: dict) -> None:
    p = {"x_crest": 0.3, "z_crest": 0.06, "curvature_crest": -0.4, "z_te": 0.0,
         "slope_te": -0.2, "le_radius": 0.01, **kw}  # fmt: skip
    lo = parsec.ParsecSurface(0.3, -0.04, 0.3, 0.0, 0.1, 0.008, upper=False)
    with pytest.raises(ValueError, match="overflow"):
        parsec.ParsecAirfoil(parsec.ParsecSurface(**p), lo).section(40)


def _exact_solve(m: list[list[Fraction]], b: list[Fraction]) -> list[Fraction]:
    n = len(b)
    a = [[*row, b[i]] for i, row in enumerate(m)]
    for c in range(n):
        piv = max(range(c, n), key=lambda r: abs(a[r][c]))
        a[c], a[piv] = a[piv], a[c]
        for r in range(n):
            if r != c and a[r][c]:
                f = a[r][c] / a[c][c]
                a[r] = [x - f * y for x, y in zip(a[r], a[c], strict=True)]
    return [a[i][n] / a[i][i] for i in range(n)]


@pytest.mark.parametrize("kw", [{"z_crest": 1e305}, {"curvature_crest": 1e307}])
def test_vd14_parsec_large_representable_surface_is_finite_and_accurate(kw: dict) -> None:
    """Coefficients and ordinates within the double range give finite ordinates on every
    platform, equal to the exact evaluation (rationals on the same binary64 ``M``, ``p`` and
    basis) within a bound fixed from the error analysis, not from a measurement.

    Bound: the scaled solve is Gaussian elimination with partial pivoting on ``M`` (6 x 6), with
    backward error ``|ΔM| ≤ γ_{3n}|L̂||Û|`` (Higham, *Accuracy and Stability of Numerical
    Algorithms*, Thm 9.3). With partial pivoting ``|l_ij| ≤ 1``, and each elimination step adds at
    most the pivot row to a row, so row ``k`` of ``U`` has 1-norm at most ``2^(k−1)‖M‖_∞`` and
    ``‖|L||U|‖_∞ ≤ Σ_k 2^(k−1)‖M‖_∞ = (2^n − 1)‖M‖_∞ ≤ n·2^(n−1)‖M‖_∞``. Hence
    ``‖â − a‖_∞ ≤ κ_∞(M)·n·2^(n−1)·γ_{3n}·‖a‖_∞`` to first order; the six-term sums add
    ``γ_6·‖B‖_∞‖a‖_∞`` and ``‖B‖_∞ ≤ 6`` (entries ``x^(j−1/2) ≤ 1``). Power-of-two scaling is exact. ``κ_∞(M)`` is computed here;
    about 1.2e4 at ``x_crest = 0.3``, so the bound is about 1e-9·‖a‖_∞."""
    p = {"x_crest": 0.3, "z_crest": 0.06, "curvature_crest": -0.4, "z_te": 0.0,
         "slope_te": -0.2, "le_radius": 0.01, **kw}  # fmt: skip
    surf = parsec.ParsecSurface(**p)
    x = np.linspace(0.0, 1.0, 41)
    z = surf(x)
    assert np.all(np.isfinite(z))
    xi = surf.x_crest
    m = np.vstack([parsec.basis(xi)[0], parsec.basis(1.0)[0], parsec.basis(xi, 1)[0],
                   parsec.basis(1.0, 1)[0], parsec.basis(xi, 2)[0], np.eye(6)[0]])  # fmt: skip
    rhs = [p["z_crest"], p["z_te"], 0.0, p["slope_te"], p["curvature_crest"],
           float(np.sqrt(2.0 * p["le_radius"]))]  # fmt: skip
    a = _exact_solve([[Fraction(v) for v in row] for row in m.tolist()], [Fraction(v) for v in rhs])
    b = parsec.basis(x)
    exact = [sum(Fraction(bij) * aj for bij, aj in zip(row, a, strict=True)) for row in b.tolist()]
    n, u = 6, np.finfo(float).eps / 2

    def gamma(k: int) -> float:
        return k * u / (1 - k * u)

    kappa = np.linalg.norm(m, np.inf) * np.linalg.norm(np.linalg.inv(m), np.inf)
    a_inf = float(max(abs(v) for v in a))
    bound = 6.0 * a_inf * (kappa * n * 2 ** (n - 1) * gamma(3 * n) + gamma(n))
    err = max(abs(float(Fraction(zi) - ei)) for zi, ei in zip(z.tolist(), exact, strict=True))
    assert err <= bound


@pytest.mark.parametrize("t", [1e-6, 0.02, 0.12, math.nextafter(0.4, 0.0)])
@pytest.mark.parametrize("cl", [-1.5, 1.5])
def test_vd15_naca16_generates_at_the_schema_edges(t: float, cl: float) -> None:
    for n in (20, 100, 1000):
        sec = nm.naca16_section(t, cl, stations=n)
        assert _monotone(sec) and sec.warnings == ()
    assert nm.sixteen_te_blend_length(t, cl) <= 0.0122


# ------------------------------------------------------------------------------------------
# Round 3 (verification Part D.B.5): VD-16, VD-17, VD-18 (16-series TE blend L = max(L_min, y_t(1)))
# ------------------------------------------------------------------------------------------
# VD-16: every public numeric entry point validates through types.finite_array (require_finite,
# require_scalar, require_int, finite_cache). Own probe set, wider than the verifier's 242 pairs:
# each (route, parameter) slot below receives each bad value; the expected outcome is ValueError
# whose message names the parameter. Scalar slots also reject sequences and arrays.
_BAD_ANY = {
    "None": None,
    "str 0.12": "0.12",
    "str nan": "nan",
    "bytes": b"0.1",
    "sNaN": Decimal("sNaN"),
    "NaN": float("nan"),
    "inf": -math.inf,
    "int 1e400": 10**400,
    "complex": 0.1 + 1j,
    "bool": True,
    "np.bool": np.True_,
    "object": object(),
}
_BAD_SCALAR = {**_BAD_ANY, "list": [0.12], "tuple": (0.12,), "2-D": np.full((2, 2), 0.12)}
_BAD_ARRAY = {**_BAD_ANY, "ragged": [[0.1], [0.2, 0.3]], "str list": ["0.1", "0.2"],
              "mixed": [0.1, "a"], "Decimal list": [Decimal("0.1"), Decimal("sNaN")]}  # fmt: skip
_BAD_INT = {**_BAD_ANY, "float 3.0": 3.0, "float 2.5": 2.5, "list": [3], "huge": 10**400,
            "negative": -1}  # fmt: skip

_P = {"x_crest": 0.3, "z_crest": 0.06, "curvature_crest": -0.4, "z_te": 0.0, "slope_te": -0.1,
      "le_radius": 0.01}  # fmt: skip
_X = np.linspace(0.0, 1.0, 11)
_PSF = parsec.ParsecSurface(**_P)
_BSS = bspline.BSplineSurface((0.0, 0.05, 0.06, 0.0))
_CSTA = cst.CSTAirfoil(upper=(0.2, 0.2), lower=(-0.1, -0.1))
VD16_SCALAR = {
    "four_digit_modified.thickness": ("thickness", lambda v: nm.four_digit_modified(v)),
    "four_digit_modified.le_index": ("le_index", lambda v: nm.four_digit_modified(0.12, v)),
    "four_digit_modified.x_max": ("x_max", lambda v: nm.four_digit_modified(0.12, 4.0, v)),
    "four_digit_modified.a0": ("a0", lambda v: nm.four_digit_modified(0.12, a0=v)),
    "four_digit_modified.d1": ("d1", lambda v: nm.four_digit_modified(0.12, d1=v)),
    "naca4_modified_section.thickness": ("thickness", lambda v: nm.naca4_modified_section(v)),
    "naca4_modified_section.x_max": ("x_max", lambda v: nm.naca4_modified_section(0.12, 6, v)),
    "naca4_modified_section.a0": ("a0", lambda v: nm.naca4_modified_section(0.12, a0=v)),
    "naca16_section.thickness": ("thickness", lambda v: nm.naca16_section(v, 0.2)),
    "naca16_section.cl_i": ("cl_i", lambda v: nm.naca16_section(0.12, v)),
    "sixteen_te_blend_length.thickness": ("thickness", lambda v: nm.sixteen_te_blend_length(v, 0.2)),
    "sixteen_te_blend_length.cl_i": ("cl_i", lambda v: nm.sixteen_te_blend_length(0.12, v)),
    "sixteen_te_min_monotone_length.cl_i": ("cl_i",
                                            lambda v: nm.sixteen_te_min_monotone_length(0.12, v)),
    "naca4_half_thickness.thickness": ("thickness", lambda v: nm.naca4_half_thickness(_X, v)),
    "reflexed_mean_line.k1": ("k1", lambda v: nm.reflexed_mean_line(_X, 0.15, 0.217, v)),
    "thickness_form.thickness": ("thickness", lambda v: n6.thickness_form("64", v)),
    "thickness_form.rtol": ("rtol", lambda v: n6.thickness_form("64", 0.1, rtol=v)),
    "mean_line_a.a": ("a", lambda v: n6.mean_line_a(_X, v, 0.2)),
    "mean_line_a.cl_i": ("cl_i", lambda v: n6.mean_line_a(_X, 1.0, v)),
    "mean_line_6a_modified.cl_i": ("cl_i", lambda v: n6.mean_line_6a_modified(_X, v)),
    "mean_lines_combined.a": ("a", lambda v: n6.mean_lines_combined(_X, [(v, 0.2)])),
    "naca6_section.thickness": ("thickness", lambda v: n6.naca6_section("64", v, [(1.0, 0.2)])),
    "naca6_section.cl_i": ("cl_i", lambda v: n6.naca6_section("64", 0.12, [(1.0, v)])),
    "naca6a_section.cl_i": ("cl_i", lambda v: n6.naca6a_section("64A", 0.12, v)),
    "ParsecSurface.z_crest": ("z_crest", lambda v: parsec.ParsecSurface(**{**_P, "z_crest": v})),
    "ParsecSurface.le_radius": ("le_radius",
                                lambda v: parsec.ParsecSurface(**{**_P, "le_radius": v})),
    "CSTAirfoil.n1": ("n1", lambda v: cst.CSTAirfoil(upper=(0.2,), lower=(-0.1,), n1=v)),
    "CSTAirfoil.te_upper": ("te_upper",
                            lambda v: cst.CSTAirfoil(upper=(0.2,), lower=(-0.1,), te_upper=v)),
    "class_function.n2": ("n2", lambda v: cst.class_function(_X, 0.5, v)),
    "cst_surface.te_offset": ("te_offset", lambda v: cst.cst_surface(_X, [0.2, 0.2], v)),
    "fit_cst_surface.te_offset": ("te_offset",
                                  lambda v: cst.fit_cst_surface(_X, 0.1 * _X, 2, te_offset=v)),
}  # fmt: skip
VD16_ARRAY = {
    "mean_line_a.x": ("x", lambda v: n6.mean_line_a(v, 1.0, 0.2)),
    "mean_line_6a_modified.x": ("x", lambda v: n6.mean_line_6a_modified(v, 0.2)),
    "mean_lines_combined.x": ("x", lambda v: n6.mean_lines_combined(v, [(1.0, 0.2)])),
    "naca4_half_thickness.x": ("x", lambda v: nm.naca4_half_thickness(v, 0.12)),
    "reflexed_mean_line.x": ("x", lambda v: nm.reflexed_mean_line(v, 0.15, 0.217, 0.1)),
    "naca16_section.stations": ("stations", lambda v: nm.naca16_section(0.12, 0.2, stations=v)),
    "ParsecSurface.__call__.x": ("x", lambda v: _PSF(v)),
    "parsec.basis.x": ("x", lambda v: parsec.basis(v)),
    "fit_parsec_surface.z": ("z", lambda v: parsec.fit_parsec_surface(_X, v)),
    "BSplineSurface.control": ("control", lambda v: bspline.BSplineSurface(v)),
    "BSplineSurface.__call__.x": ("x", lambda v: _BSS(v)),
    "basis_matrix.u": ("u", lambda v: bspline.basis_matrix(v, 4)),
    "fit_bspline_surface.x": ("x", lambda v: bspline.fit_bspline_surface(v, _X, 4)),
    "CSTAirfoil.upper": ("upper", lambda v: cst.CSTAirfoil(upper=v, lower=(-0.1,))),
    "CSTAirfoil.surfaces.psi": ("psi", lambda v: _CSTA.surfaces(v)),
    "cst_surface.weights": ("weights", lambda v: cst.cst_surface(_X, v)),
    "fit_cst_surface.psi": ("psi", lambda v: cst.fit_cst_surface(v, _X, 2)),
    "fit_cst.x": ("x", lambda v: cst.fit_cst(v, _X, -_X, 2)),
}  # fmt: skip
VD16_INT = {
    "bernstein.order": ("order", lambda v: cst.bernstein(_X, v)),
    "fit_cst_surface.order": ("order", lambda v: cst.fit_cst_surface(_X, _X, v)),
    "clamped_knots.n_control": ("n_control", lambda v: bspline.clamped_knots(v, 3)),
    "BSplineSurface.degree": ("degree", lambda v: bspline.BSplineSurface((0.0, 0.1, 0.0), v)),
    "fit_bspline_surface.degree": ("degree", lambda v: bspline.fit_bspline_surface(_X, _X, 5, v)),
    "parsec.basis.derivative": ("derivative", lambda v: parsec.basis(_X, v)),
    "thickness_form.max_iter": ("max_iter", lambda v: n6.thickness_form("64", 0.1, max_iter=v)),
}  # fmt: skip


def _vd16_cases():
    for table, bad in ((VD16_SCALAR, _BAD_SCALAR), (VD16_ARRAY, _BAD_ARRAY), (VD16_INT, _BAD_INT)):
        for route, (param, fn) in table.items():
            for label, value in bad.items():
                yield pytest.param(param, fn, value, id=f"{route}-{label}")


@pytest.mark.parametrize(("param", "fn", "value"), list(_vd16_cases()))
def test_vd16_every_invalid_numeric_input_raises_value_error_naming_it(param, fn, value) -> None:
    if value is None and param in ("a0", "d1", "te_offset"):
        value = "n"  # None is the documented "omitted" value of these optional parameters
    with pytest.raises(ValueError) as info:
        fn(value)
    assert param in str(info.value), str(info.value)


def test_vd16_valid_inputs_of_other_numeric_types_are_accepted() -> None:
    """The shared check rejects invalid inputs only: Decimal, Fraction, NumPy scalars and 0-d
    arrays are numbers and give the same section as floats."""
    from fractions import Fraction

    ref = nm.naca16_section(0.12, 0.2, stations=40)
    for t, cl in ((Decimal("0.12"), Decimal("0.2")), (Fraction(3, 25), Fraction(1, 5)),
                  (np.float32(0.12), np.float64(0.2)), (np.array(0.12), np.array(0.2))):  # fmt: skip
        sec = nm.naca16_section(t, cl, stations=40)
        np.testing.assert_allclose(sec.upper, ref.upper, rtol=0, atol=1e-8)
    np.testing.assert_array_equal(n6.mean_line_a([0.25, 0.5], 1, 1)[0],
                                  n6.mean_line_a(np.array([0.25, 0.5]), 1.0, 1.0)[0])  # fmt: skip
    assert n6.thickness_form("64", 0.1, max_iter=np.int64(60)).thickness == 0.1


def test_vd16_verifier_probe_matrix_has_no_leaks() -> None:
    """The verifier's R13.1 matrix (22 routes x 11 values, tests/verify_airfoil_families_r3_
    contracts.py): 65 leaks at 6300372, none now."""
    import verify_airfoil_families_r3_contracts as r3

    assert len(r3.ROUTES) * len(r3.BAD) == 242
    for route in r3.ROUTES.values():
        for value in r3.BAD.values():
            try:
                route(value)
            except ValueError:
                continue
            except Exception as exc:  # pragma: no cover - the assertion message is the report
                pytest.fail(f"{type(exc).__name__}: {exc}")


# VD-17: max over x of |ds/dz_crest| (c per unit), from the code's own basis; module doc §5.
PARSEC_SENSITIVITY = {0.004: 1.2391e7, 0.01: 4.8953e5, 0.05: 1.4806e3, 0.3: 1.4406, 0.95: 1.6208e4}


def test_vd17_parsec_sensitivity_to_the_crest_position() -> None:
    x = np.unique(np.concatenate([np.linspace(0.0, 1.0, 20001), np.logspace(-10, 0, 5000)]))
    for xc, want in PARSEC_SENSITIVITY.items():
        m = np.vstack([parsec.basis(xc)[0], parsec.basis(1.0)[0], parsec.basis(xc, 1)[0],
                       parsec.basis(1.0, 1)[0], parsec.basis(xc, 2)[0], np.eye(6)[0]])  # fmt: skip
        g = np.abs(parsec.basis(x) @ np.linalg.inv(m)).max(axis=0)
        assert int(np.argmax(g)) == 0  # the z_crest column dominates
        assert g[0] == pytest.approx(want, rel=1e-3)
    # the code itself: a unit change of z_crest at x_crest = 0.01
    a = parsec.ParsecSurface(0.01, 0.0, -0.4, 0.0, -0.1, 0.01)
    b = parsec.ParsecSurface(0.01, 1.0, -0.4, 0.0, -0.1, 0.01)
    assert float(np.max(np.abs(b(x) - a(x)))) == pytest.approx(4.8953e5, rel=1e-3)


# VD-18: 16-series TE blend length L = max(L_min, y_t(1)).
@pytest.mark.parametrize("t", [0.001, 0.02, 0.06, 0.12, 0.21, 0.3, 0.39, math.nextafter(0.4, 0)])
@pytest.mark.parametrize("cl", [-1.5, -0.9, -0.5, -0.1, 0.01, 0.2, 0.5, 0.7, 0.88, 1.2, 1.5])
def test_vd18_blend_length_is_max_of_minimum_and_te_half_thickness(t: float, cl: float) -> None:
    form = nm.four_digit_modified(t, 4.0, 0.5)
    lmin = nm.sixteen_te_min_monotone_length(t, cl)
    length = nm.sixteen_te_blend_length(t, cl)
    assert length == max(lmin, form.te_half_thickness)
    assert nm._te_blend_min_slope(form, cl, length) >= nm.TE_BLEND_MARGIN
    assert length <= 0.0122
    for n in (60, 100, 299, 1000):
        sec = nm.naca16_section(t, cl, stations=n)
        assert _monotone(sec) and sec.warnings == ()


# Measured: the floor binds (L = y_t(1)) for |c_li| up to these values (bisection on |c_li|).
FLOOR_BINDS_UP_TO = {0.001: 0.6600, 0.02: 0.8502, 0.12: 0.8795, 0.39: 0.7095}


@pytest.mark.parametrize("t", sorted(FLOOR_BINDS_UP_TO))
def test_vd18_where_the_floor_binds(t: float) -> None:
    yte = nm.four_digit_modified(t, 4.0, 0.5).te_half_thickness
    c = FLOOR_BINDS_UP_TO[t]
    for sign in (1, -1):
        assert nm.sixteen_te_blend_length(t, sign * (c - 1e-4)) == yte
        assert nm.sixteen_te_blend_length(t, sign * (c + 1e-4)) > yte


# Last-panel TE angle relative to 16-012 at the station counts XFOIL can load (verification
# D.B.2): 16-212 stays within +4.2 / -2.8 % (round 2, L = L_min: +59.8 % at 100 intervals).
TE_RATIO_XFOIL_16_212 = {60: 0.04199, 80: 0.01799, 100: -0.00018, 130: -0.01305, 160: -0.01895,
                         200: -0.02313, 250: -0.02622, 299: -0.02834}  # fmt: skip


def _te_angle_of(t: float, cl: float, n: int) -> float:
    sec = nm.naca16_section(t, cl, stations=n)
    return _te_angle(sec.upper, sec.lower)


def test_vd18_16_212_te_angle_stable_over_xfoil_station_counts() -> None:
    for n, want in TE_RATIO_XFOIL_16_212.items():
        ratio = _te_angle_of(0.12, 0.2, n) / _te_angle_of(0.12, 0.0, n) - 1.0
        assert ratio == pytest.approx(want, abs=1e-5)
        assert abs(ratio) <= 0.10
