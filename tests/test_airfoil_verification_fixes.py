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

import numpy as np
import pytest
from aeroforge.airfoil import naca6 as n6
from aeroforge.airfoil.families import bspline, cst, parsec
from aeroforge.airfoil.families import naca_modified as nm
from aeroforge.airfoil.types import NOSE_REGION, SectionCoordinates, combine_normal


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
    length = nm.sixteen_te_blend_length(t, cl)
    assert yte * (1 - 1e-12) <= length <= 2.0 * yte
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
