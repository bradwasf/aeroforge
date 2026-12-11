"""Airfoil generators, .dat import, resampling and properties.

References (transcribed from the scanned reports, see SOURCES.md):
* [NACA-R460] thickness polynomial and its defining conditions (p. 4), 4-digit mean line and
  LE radius (p. 5).
* [NACA-R537] five-digit simple mean line equations (p. 521) and Table I (p. 522).
* [NACA-R824] five-digit numbering and linear scaling of mean lines (p. 5).
"""

from __future__ import annotations

import itertools
import math

import numpy as np
import pytest
from scipy import integrate, optimize

from aeroforge.geometry.airfoil import (
    NACA5_SIMPLE_MEAN_LINES,
    AirfoilError,
    airfoil_properties,
    cosine_stations,
    naca,
    naca4,
    naca4_camber,
    naca5,
    naca5_camber,
    naca_thickness,
    naca_thickness_closed,
    normalize_coordinates,
    parse_dat,
    sample_coordinates,
    validate_coordinates,
)


# Thickness polynomial transcribed independently from [NACA-R460] p. 4 (do not import it).
def yt_460(x: np.ndarray, t: float) -> np.ndarray:
    return (
        t
        / 0.20
        * (0.29690 * np.sqrt(x) - 0.12600 * x - 0.35160 * x**2 + 0.28430 * x**3 - 0.10150 * x**4)
    )


def dyt_460(x: np.ndarray, t: float) -> np.ndarray:
    return (
        t
        / 0.20
        * (
            0.29690 / (2 * np.sqrt(x))
            - 0.12600
            - 2 * 0.35160 * x
            + 3 * 0.28430 * x**2
            - 4 * 0.10150 * x**3
        )
    )


# --- thickness --------------------------------------------------------------------------
@pytest.mark.parametrize("code", ["0006", "0012", "0021", "2412", "4415"])
def test_symmetric_part_reproduces_defining_polynomial(code):
    # For a symmetric section the upper surface *is* (x, y_t(x)). For cambered sections the
    # half-distance between the surfaces measured along the mean-line normal is y_t.
    # Tolerance 1e-15: same polynomial evaluated in a different operation order; values are
    # O(0.1), so the difference is a few ulps (~1e-17 each).
    t = int(code[2:]) / 100
    x = cosine_stations(80)
    af = naca4(code, x)
    half = 0.5 * np.hypot(*(af.upper - af.lower).T)
    np.testing.assert_allclose(half, yt_460(x, t), rtol=0, atol=1e-15)
    if code.startswith("00"):
        np.testing.assert_allclose(af.upper[:, 0], x, rtol=0, atol=0)
        np.testing.assert_allclose(af.upper[:, 1], yt_460(x, t), rtol=0, atol=1e-15)
        np.testing.assert_allclose(af.lower[:, 1], -yt_460(x, t), rtol=0, atol=1e-15)


def test_thickness_defining_conditions_within_stated_precision():
    # [NACA-R460] p. 4 lists the conditions the equation satisfies "approximately" for a 20 %
    # section: y(0.3)=0.1 with dy/dx=0, y(1)=0.002, dy/dx(1)=−0.234, y(0.1)=0.078. The
    # conditions are printed to 3 decimals, so we require agreement to half a unit of that
    # last digit (5e-4). The measured residuals are reported in validation/reports/geometry.md.
    tol = 5e-4
    t = 0.20
    assert abs(naca_thickness(0.3, t) - 0.1) <= tol
    assert abs(dyt_460(np.array(0.3), t)) <= tol
    assert abs(naca_thickness(1.0, t) - 0.002) <= tol
    assert abs(dyt_460(np.array(1.0), t) - (-0.234)) <= tol
    assert abs(naca_thickness(0.1, t) - 0.078) <= tol


def test_max_thickness_at_specified_fraction():
    # 4-digit: the maximum thickness (last two digits) is placed at x = 0.3 by condition (1).
    # Because the published coefficients are rounded, the extremum of the polynomial is at
    # x* ≈ 0.2998 and 2·y_t(x*) = 1.0003 t (measured, see the validation report). Tolerances
    # are the 3-decimal precision of the defining conditions: |x* − 0.3| ≤ 5e-3 (location is
    # determined by dy/dx = 0, whose residual is ≤ 5e-4 and |d²y/dx²| ≈ 0.6 at 0.3 gives
    # δx ≲ 1e-3) and |t_max/t − 1| ≤ 5e-4/0.1 = 5e-3 relative.
    for code in ("0009", "0012", "2412", "6418"):
        t = int(code[2:]) / 100
        res = optimize.minimize_scalar(
            lambda x, t=t: -yt_460(np.array(x), t),
            bounds=(0.05, 0.6),
            method="bounded",
            options={"xatol": 1e-12},
        )
        assert abs(res.x - 0.3) <= 5e-3
        assert abs(2 * -res.fun / t - 1) <= 5e-3
        # the generator samples x = 0.3 exactly when asked to
        x = np.array([0.0, 0.3, 1.0])
        sec = naca4(code, x)
        assert 0.5 * np.hypot(*(sec.upper[1] - sec.lower[1])) == pytest.approx(
            float(yt_460(np.array(0.3), t)), abs=1e-16
        )


def test_le_radius_formula_transcription():
    # [NACA-R460] p. 5: r_t = ½((t/0.20)·a₀)² = 1.10 t² (printed to 3 significant figures).
    assert 0.5 * (0.29690 / 0.20) ** 2 == pytest.approx(1.10, abs=5e-3)


def test_closed_te_variant():
    x = cosine_stations(40)
    af = naca4("0012", x, closed_te=True)
    assert af.te_gap == 0.0
    # documented construction y_t − x·y_t(1)
    np.testing.assert_allclose(af.upper[:, 1], yt_460(x, 0.12) - x * yt_460(np.ones(1), 0.12))
    np.testing.assert_allclose(naca_thickness_closed(x, 0.12), af.upper[:, 1])
    # open TE gap = 2·y_t(1) = 2·0.6·0.0021
    assert naca4("0012", x).te_gap == pytest.approx(2 * 0.6 * 0.0021, abs=1e-15)


# --- four-digit camber ------------------------------------------------------------------
@pytest.mark.parametrize(("m", "p"), [(0.02, 0.4), (0.04, 0.4), (0.06, 0.3), (0.02, 0.2)])
def test_naca4_camber_maximum_exactly_at_p(m, p):
    # Mean line [NACA-R460, p. 5] is constructed with y_c(p) = m, dy_c/dx(p) = 0 exactly.
    # The identity is exact; in floating point m/(1−p)²·(1 − 2p + p²) rounds in ~4 operations,
    # so the ordinate is checked to 8 ulps of m (a first draft used 1e-17 < 2 ulps of 0.06,
    # below double resolution for this expression).
    ulp = 8 * np.finfo(float).eps * m
    yc, dyc = naca4_camber(np.array([p]), m, p)
    assert yc[0] == pytest.approx(m, abs=ulp)
    assert dyc[0] == 0.0
    # forward branch at p (transcribed) equals the aft branch at p: continuity of y and slope
    fwd = m / p**2 * (2 * p * p - p**2)
    fwd_s = 2 * m / p**2 * (p - p)
    assert fwd == pytest.approx(yc[0], abs=ulp)
    assert fwd_s == dyc[0]
    # ends on the chord line
    y_end, _ = naca4_camber(np.array([0.0, 1.0]), m, p)
    np.testing.assert_allclose(y_end, 0.0, atol=1e-17)


def test_naca4_designation_errors():
    # malformed, zero thickness, camber without a camber position (p = 0)
    for bad in ("201", "20x2", "20120", "2400", "2012"):
        with pytest.raises(AirfoilError):
            naca4(bad)


# --- five-digit -------------------------------------------------------------------------
def nose_537(x, m, k1):
    return k1 / 6 * (x**3 - 3 * m * x**2 + m**2 * (3 - m) * x)


def tail_537(x, m, k1):
    return k1 / 6 * m**3 * (1 - x)


@pytest.mark.parametrize("line", sorted(NACA5_SIMPLE_MEAN_LINES))
def test_naca5_continuity_at_transition(line):
    # Nose and tail branches of [NACA-R537] meet at x = m with equal ordinate, slope and
    # (zero) curvature: nose(m) = k1/6·m³(1−m) = tail(m); nose'(m) = −k1/6·m³ = tail'(m);
    # nose''(m) = k1(m − m) = 0 = tail''. Tolerance 1e-14 absolute: values are O(k1·m³) ≤ 0.1,
    # evaluated by different expressions (a few ulps).
    _, m, k1 = NACA5_SIMPLE_MEAN_LINES[line]
    assert nose_537(m, m, k1) == pytest.approx(tail_537(m, m, k1), abs=1e-14)
    d_nose = k1 / 6 * (3 * m**2 - 6 * m * m + m**2 * (3 - m))
    assert d_nose == pytest.approx(-k1 / 6 * m**3, abs=1e-14)
    assert k1 * (m - m) == 0.0
    # library: left and right limits around m agree to O(slope·δ)
    d = 1e-9
    y, dy = naca5_camber(np.array([m - d, m, m + d]), line)
    assert abs(y[0] - y[2]) <= 2 * d * abs(dy[1]) + 1e-15
    assert abs(dy[0] - dy[2]) <= 1e-7  # |d²y/dx²| = k1|x−m| ≤ 361·1e-9 on the nose side
    # library equals the transcribed branches
    xs = np.linspace(0, 1, 101)
    ref = np.where(xs < m, nose_537(xs, m, k1), tail_537(xs, m, k1))
    np.testing.assert_allclose(naca5_camber(xs, line)[0], ref, rtol=0, atol=1e-15)


@pytest.mark.parametrize("line", sorted(NACA5_SIMPLE_MEAN_LINES))
def test_naca5_max_camber_position(line):
    # dy/dx = 0 on the nose branch at x = m(1 − √(m/3)); it should be the tabulated p.
    # Table I gives m to 4 decimals (±5e-5) and dp/dm ≈ 1 − 1.5√(m/3) ∈ (0.4, 0.9), so the
    # rounding alone moves p by < 5e-5; m was "determined" to give p, with unstated accuracy.
    # We require 5e-4 (one unit in the 4th decimal ×5). Measured values are in the report.
    p, m, _k1 = NACA5_SIMPLE_MEAN_LINES[line]
    xp = m * (1 - math.sqrt(m / 3))
    assert abs(xp - p) <= 5e-4
    _, dy = naca5_camber(np.array([xp]), line)
    assert abs(dy[0]) <= 1e-12


def test_naca5_scaling_and_designations():
    x = cosine_stations(30)
    a = naca5("23012", x)
    b = naca5("43012", x)
    # [NACA-R824] p. 5: the 430 line is the 230 line multiplied by 4:2
    ya, _ = naca5_camber(x, "230")
    yb, _ = naca5_camber(x, "230", scale=2.0)
    np.testing.assert_allclose(yb, 2 * ya, rtol=1e-15, atol=0)
    assert a.name == "NACA 23012" and b.name == "NACA 43012"
    assert naca("23012", x).upper.shape == (31, 2)
    for bad in ("23112", "26012", "03012", "2301x", "23000"):
        with pytest.raises(AirfoilError):
            naca5(bad)


# --- .dat import ------------------------------------------------------------------------
def _selig_text(name: str, c: np.ndarray) -> str:
    return name + "\n" + "\n".join(f"  {x:.8f}  {y:.8f}" for x, y in c) + "\n"


def _lednicer_text(name: str, up: np.ndarray, lo: np.ndarray) -> str:
    body = [name, f"{len(up)}.  {len(lo)}.", ""]
    body += [f" {x:.8f} {y:.8f}" for x, y in up]
    body += [""]
    body += [f" {x:.8f} {y:.8f}" for x, y in lo]
    return "\n".join(body) + "\n"


def test_selig_and_lednicer_parse_to_same_coordinates():
    af = naca4("2412", 30)
    sel = af.selig()
    n1, c1, f1 = parse_dat(_selig_text("NACA 2412", sel))
    n2, c2, f2 = parse_dat(_lednicer_text("NACA 2412", af.upper, af.lower))
    assert (n1, f1, n2, f2) == ("NACA 2412", "selig", "NACA 2412", "lednicer")
    np.testing.assert_array_equal(c1, c2)
    np.testing.assert_allclose(c1, sel, atol=5e-9)  # 8-decimal text round trip


@pytest.mark.parametrize(
    "text",
    [
        "",
        "name only\n",
        "x\n1 0\n0.5 a\n0 0\n0.5 -0.1\n1 0\n",
        "x\n1 0 0\n0 0\n1 0\n",
        "x\n3. 3.\n\n0 0\n1 0\n",  # Lednicer count mismatch
        "x\n1 0\n0 0\n1 0\n",  # too few points
    ],
)
def test_parse_dat_rejects_malformed(text):
    with pytest.raises(AirfoilError):
        parse_dat(text)


def test_validation_errors():
    sel = naca4("0012", 20).selig()
    with pytest.raises(AirfoilError, match="duplicate"):
        validate_coordinates(np.vstack([sel[:5], sel[4:]]))
    flipped = sel.copy()
    flipped[:, 1] *= -1  # lower surface first: negative thickness
    with pytest.raises(AirfoilError, match="negative thickness"):
        validate_coordinates(flipped)
    zig = sel.copy()
    zig[5, 0], zig[6, 0] = zig[6, 0], zig[5, 0]
    with pytest.raises(AirfoilError, match="monotonic"):
        validate_coordinates(zig)


def test_normalization_recovers_unit_chord():
    sel = naca4("2412", 40).selig()
    ang = math.radians(7.0)
    rot = np.array([[math.cos(ang), -math.sin(ang)], [math.sin(ang), math.cos(ang)]])
    moved = 1.7 * sel @ rot.T + np.array([0.3, -0.2])
    back, info = normalize_coordinates(moved)
    # NACA 2412 Selig points: the LE (0, 0) is the farthest point from the TE midpoint only
    # approximately (the TE midpoint is at (1, 0) but the farthest point of a cambered
    # section can be a neighbour); here it is the LE sample, so recovery is exact to
    # round-off (1e-12 for O(1) values after a rotation and scaling).
    assert info.chord == pytest.approx(1.7, rel=1e-12)
    assert info.rotation == pytest.approx(-ang, abs=1e-12)
    np.testing.assert_allclose(back, sel, atol=1e-12)


def test_resampling_reproduces_analytic_surface():
    # Dense analytic NACA 0012 (200 cosine intervals per surface) resampled at 60 stations.
    # A-priori bound: cubic-spline interpolation error ≈ (5/384) h⁴ max|r''''|; mid-chord
    # h ≈ 8e-3 (negligible), at the nose h ≈ 1.4e-3 arc length with |r''''| ~ 1/r_LE³ ≈ 2.5e5
    # → ≈ 1e-8. Tolerance 1e-6 chord.
    dense = naca4("0012", 200).selig()
    x = cosine_stations(60)
    rs = sample_coordinates(dense, x, normalize=False)
    np.testing.assert_allclose(rs.upper[:, 1], yt_460(x, 0.12), atol=1e-6, rtol=0)
    np.testing.assert_allclose(rs.lower[:, 1], -yt_460(x, 0.12), atol=1e-6, rtol=0)
    np.testing.assert_allclose(rs.upper[:, 0], x, atol=1e-12)
    assert tuple(rs.upper[0]) == (0.0, 0.0) == tuple(rs.lower[0])


# --- properties -------------------------------------------------------------------------
def test_properties_naca0012_against_polynomial():
    af = naca4("0012", 300)
    pr = airfoil_properties(af)
    # oracle: bounded scalar maximisation of the transcribed polynomial
    res = optimize.minimize_scalar(
        lambda x: -yt_460(np.array(x), 0.12),
        bounds=(0.1, 0.5),
        method="bounded",
        options={"xatol": 1e-12},
    )
    # Tolerances: resampling error ≤ 1e-6 (previous test); parabolic refinement error is
    # O(h⁴) in value and O(h²) in location with h ≈ 4e-4 → 1e-6 value, 1e-5 location.
    assert pr.max_thickness == pytest.approx(-2 * res.fun, abs=1e-6)
    assert pr.x_max_thickness == pytest.approx(res.x, abs=1e-5)
    assert pr.max_camber == 0.0
    assert pr.te_gap == pytest.approx(2 * 0.6 * 0.0021, abs=1e-15)


def test_area_converges_second_order():
    # Analytic area of NACA 0012 (open TE closed by a straight segment):
    # A = 2(t/0.2)(a0·2/3 + a1/2 + a2/3 + a3/4 + a4/5).
    exact = 2 * 0.6 * (0.29690 * 2 / 3 - 0.12600 / 2 - 0.35160 / 3 + 0.28430 / 4 - 0.10150 / 5)
    quad = integrate.quad(lambda x: 2 * yt_460(np.array(x), 0.12), 0, 1, limit=200)[0]
    assert exact == pytest.approx(quad, rel=1e-12)
    errs = []
    for n in (25, 50, 100, 200):
        errs.append(abs(airfoil_properties(naca4("0012", n)).area - exact) / exact)
    orders = [math.log2(a / b) for a, b in itertools.pairwise(errs)]
    # cosine spacing makes the contour smooth in the spacing parameter, so the chordal
    # (polygon) area error is O(n⁻²): require the asymptotic order within ±0.2 of 2.
    assert 1.8 <= orders[-1] <= 2.2, (errs, orders)
    assert errs[-1] < 1e-4


def test_camber_property_on_vertically_built_section():
    # Section built with thickness added *vertically* to the 4-digit mean line, so the
    # property definition (mean of y_U and y_L at equal x) recovers the mean line exactly:
    # max camber 0.02 at x = 0.4. Value tolerance 1e-7 (resampling ≤ 1e-6 near the nose,
    # far smaller at mid-chord); location 1e-3 because the mean line has a curvature jump at
    # p, so the parabolic refinement is only first-order accurate there (h ≈ 4e-4).
    x = cosine_stations(400)
    yc, _ = naca4_camber(x, 0.02, 0.4)
    yt = yt_460(x, 0.12)
    sel = np.vstack([np.column_stack([x, yc + yt])[::-1], np.column_stack([x, yc - yt])[1:]])
    pr = airfoil_properties(sel)
    assert pr.max_camber == pytest.approx(0.02, abs=1e-7)
    assert pr.x_max_camber == pytest.approx(0.4, abs=1e-3)
    assert pr.max_thickness == pytest.approx(0.12, rel=5e-3)  # see max-thickness test
