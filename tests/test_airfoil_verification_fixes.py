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
    # L is the bisected minimum (VD-11): the criterion holds at L and fails just below it
    length = nm.sixteen_te_blend_length(t, cl)
    form = nm.four_digit_modified(t, 4.0, 0.5)
    assert nm._te_blend_min_slope(form, cl, length) >= nm.TE_BLEND_MARGIN
    assert nm._te_blend_min_slope(form, cl, length * (1.0 - 1e-6)) < nm.TE_BLEND_MARGIN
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


# Last-panel included TE angle (deg) at n cosine intervals, measured after the round-2 change.
# Round 1 (linear weight, ladder L): 16-212 30.866 / 32.735 / 33.318 / 34.854, 16-512 30.634 /
# 39.535 / 41.968 / 47.197; 16-012 30.910 / 31.167 / 31.176 / 31.178.
TE_ANGLE_R2 = {0.2: {20: 30.866, 100: 49.804, 200: 33.719, 1000: 29.889},
               0.5: {20: 30.634, 100: 40.697, 200: 28.240, 1000: 24.431}}  # fmt: skip


def _te_angle(up: np.ndarray, lo: np.ndarray) -> float:
    tu, tl = up[-1] - up[-2], lo[-1] - lo[-2]
    return math.degrees(abs(math.atan2(tu[1], tu[0]) - math.atan2(tl[1], tl[0])))


def test_vd11_te_angle_recorded() -> None:
    for cl, row in TE_ANGLE_R2.items():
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


@pytest.mark.parametrize(
    "kw", [{"z_crest": 1e305}, {"curvature_crest": 1e307}, {"le_radius": 1e308}]
)
def test_vd14_parsec_overflow_raises(kw: dict) -> None:
    p = {"x_crest": 0.3, "z_crest": 0.06, "curvature_crest": -0.4, "z_te": 0.0,
         "slope_te": -0.2, "le_radius": 0.01, **kw}  # fmt: skip
    lo = parsec.ParsecSurface(0.3, -0.04, 0.3, 0.0, 0.1, 0.008, upper=False)
    with pytest.raises(ValueError, match="overflow"):
        parsec.ParsecAirfoil(parsec.ParsecSurface(**p), lo).section(40)


@pytest.mark.parametrize("t", [1e-6, 0.02, 0.12, math.nextafter(0.4, 0.0)])
@pytest.mark.parametrize("cl", [-1.5, 1.5])
def test_vd15_naca16_generates_at_the_schema_edges(t: float, cl: float) -> None:
    for n in (20, 100, 1000):
        sec = nm.naca16_section(t, cl, stations=n)
        assert _monotone(sec) and sec.warnings == ()
    assert nm.sixteen_te_blend_length(t, cl) <= 0.0122
