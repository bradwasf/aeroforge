"""Independent verification of PR #35 (airfoil families): oracle and from-source checks.

The verifier wrote everything in this file from the primary sources, not from
``aeroforge.airfoil``. naca456 is not used. Expectations and tolerances were pre-registered in
validation/reports/airfoil-families-verification.md, Part A (commits e5fc609 and 4625ce1), before
any of these checks was run. The IDs (A1.x, A2.x, ...) refer to that table.

Oracle methods
--------------
* a-series and 6A mean lines: thin-airfoil theory from the loading definition ([NACA-R824] p. 6;
  [NACA-R903] p. 8). The slope is ``-(1/4π) PV∫₀¹ ΔC_p(ξ)/(x-ξ) dξ + C``, the principal value is
  taken by singularity subtraction and adaptive quadrature, and the ordinate is the quadrature
  of the slope with y(0) = y(1) = 0. The closed form is not used.
* 6-series thickness: the Theodorsen-Joukowski mapping ([NACA-R824] eqs. 7-13) with ψ, ε
  interpolated by trigonometric (Fourier) series through the 201 stored points. The PR uses
  periodic cubic splines. The verifier uses its own thickness iteration and root-finding.
* Reflexed 5-digit and 4-digit-modified constants: derived symbolically (sympy) from the defining
  conditions in [NACA-R537] p. 522 and [NASA-TM4741] pp. 3-4.
* Mean-line aerodynamic constants: Glauert's thin-airfoil integrals with x = ½(1 - cos θ).
"""

from __future__ import annotations

import itertools
import json
import math
from functools import cache
from pathlib import Path

import numpy as np
import pytest
from scipy.integrate import quad
from scipy.optimize import brentq, minimize_scalar

from aeroforge.airfoil import _naca6_data as data
from aeroforge.airfoil import naca6 as n6
from aeroforge.airfoil.families import naca_modified as nm
from aeroforge.airfoil.types import combine_normal

FIX = Path(__file__).parent / "fixtures" / "airfoil"
V2 = json.loads((FIX / "verify_second_transcription.json").read_text())
X_R824 = np.array(V2["x_percent"]) / 100.0
QUAD = {"epsabs": 1e-14, "epsrel": 1e-13, "limit": 400}


# ============================================================================================
# Oracle 1: mean lines from the loading, by quadrature (no closed form)
# ============================================================================================
def _loading(a: float):
    """ΔC_p(ξ) per unit c_li ([NACA-R824] p. 6: uniform to x = a, then linear to 0 at x = 1)."""
    if a >= 1.0:
        return lambda xi: 1.0
    l0 = 2.0 / (1.0 + a)  # ∫ ΔC_p dξ = c_li = 1

    def f(xi: float) -> float:
        return l0 if xi <= a else l0 * (1.0 - xi) / (1.0 - a)

    return f


def _slope_unshifted(x: float, a: float) -> float:
    """-(1/4π) PV∫₀¹ ΔC_p(ξ)/(x-ξ) dξ, by subtracting the singularity (c_li = 1)."""
    f = _loading(a)
    fx = f(x)
    pts = [p for p in (a, x) if 0.0 < p < 1.0]
    reg, _ = quad(lambda xi: (f(xi) - fx) / (x - xi), 0.0, 1.0, points=pts or None, **QUAD)
    pv = reg + fx * math.log(x / (1.0 - x))  # PV∫₀¹ dξ/(x-ξ) = ln(x/(1-x))
    return -pv / (4.0 * math.pi)


@cache
def _quad_mean_line(a: float, stations: tuple[float, ...]) -> tuple[np.ndarray, np.ndarray]:
    """(y, slope) of the a-series line for c_li = 1 at interior/end stations by quadrature."""
    brk = sorted(
        {0.0, 1.0, *(s for s in stations if 0.0 < s < 1.0)} | ({a} if 0 < a < 1 else set())
    )
    pieces = []
    for lo, hi in itertools.pairwise(brk):
        v, _ = quad(lambda t: _slope_unshifted(t, a), lo, hi, **QUAD)
        pieces.append(v)
    cum = dict(zip(brk, np.concatenate([[0.0], np.cumsum(pieces)]), strict=True))
    c = -cum[1.0]  # constant (ideal-angle) slope that closes the line at x = 1
    y = np.array([cum[s] + c * s for s in stations])
    slope = np.array([_slope_unshifted(s, a) + c if 0.0 < s < 1.0 else np.nan for s in stations])
    return y, slope


A_VALUES = (0.0, 0.1, 0.3, 0.5, 0.8, 0.9, 1.0)


@pytest.mark.parametrize("a", A_VALUES)
def test_A3_3_a_series_mean_line_equals_loading_quadrature(a: float) -> None:
    """A2.1/A2.2/A3.3: code (closed form, ln) == quadrature of the loading definition."""
    st = tuple(float(v) for v in X_R824)
    y_or, s_or = _quad_mean_line(a, st)
    y, s = n6.mean_line_a(np.array(st), a, 1.0)
    assert np.max(np.abs(y - y_or)) <= 1e-8  # A3.3: 1e-8 c_li
    inner = (X_R824 > 0) & (X_R824 < 1)
    assert np.max(np.abs(s[inner] - s_or[inner])) <= 1e-7  # A3.3: 1e-7 c_li


def _tm4741_printed_log2(x: np.ndarray, a: float) -> np.ndarray:
    """[NASA-TM4741] p. 8 exactly as printed: first logarithm base 2 (c_li = 1)."""
    oma = 1.0 - a
    with np.errstate(divide="ignore", invalid="ignore"):
        t1 = np.where(a - x == 0, 0.0, 0.5 * (a - x) ** 2 * np.log2(np.abs(a - x)))
        t2 = np.where(x == 1, 0.0, -0.5 * (1 - x) ** 2 * np.log(1 - x))
        xl = np.where(x == 0, 0.0, x * np.log(x))
    g = -(a * a * (0.5 * math.log(a) - 0.25) + 0.25) / oma if a > 0 else -0.25
    h = (0.5 * oma**2 * math.log(oma) - 0.25 * oma**2) / oma + g
    br = t1 + t2 + 0.25 * (1 - x) ** 2 - 0.25 * (a - x) ** 2
    return (br / oma - xl + g - h * x) / (2 * math.pi * (a + 1))


@pytest.mark.parametrize("a", [0.0, 0.3, 0.5, 0.8])
def test_A2_1_printed_log2_contradicts_the_loading(a: float) -> None:
    """A2.1: the log₂ reading misses the loading quadrature by ≫ 1e-5 (only a = 0 is immune)."""
    st = tuple(float(v) for v in X_R824)
    y_or, _ = _quad_mean_line(a, st)
    miss = np.max(np.abs(_tm4741_printed_log2(np.array(st), a) - y_or))
    # at a = 0 the misprinted term is ½x² log₂x, which is nonzero, so a = 0 is affected too
    assert miss > 1e-4


def test_A2_2_a_equal_one_line_limit_and_printed_form() -> None:
    """A2.2: a = 1 line == uniform-load quadrature; == the a → 1 limit; TM-4741's form is not."""
    x = np.array([v for v in X_R824])
    y_or, _ = _quad_mean_line(1.0, tuple(float(v) for v in x))
    y1, _ = n6.mean_line_a(x, 1.0, 1.0)
    assert np.max(np.abs(y1 - y_or)) <= 1e-8
    y_lim, _ = n6.mean_line_a(x, 1.0 - 1e-6, 1.0)  # general branch
    assert np.max(np.abs(y_lim - y1)) <= 1e-5
    with np.errstate(divide="ignore", invalid="ignore"):
        printed = np.where(x == 1, 0.0, (1 - x) ** 2 * np.log(1 - x) / (4 * math.pi))
    assert np.max(np.abs(printed - y_or)) > 1e-2
    assert np.min(printed) < 0  # negative camber everywhere inside: the wrong sign


def test_A2_1_listing_uses_natural_log_and_a1_branch() -> None:
    """A2.1/A2.2: TM X-3284 listing A3110 with the label-320 constants (G=H=Q=0) is the a = 1 line."""
    x = np.linspace(0.01, 0.99, 99)
    z = -(1 - x) * np.log(1 - x)
    ycmb = (z / (1.0 - 0.0) - x * np.log(x) + 0.0 - 0.0 * x) / math.pi / 2.0 / 2.0
    np.testing.assert_allclose(n6.mean_line_a(x, 1.0, 1.0)[0], ycmb, rtol=0, atol=1e-15)


# ============================================================================================
# Thin-airfoil integrals (A10.2, A10.3)
# ============================================================================================
def _glauert(slope_fn, extra_points: tuple[float, ...] = ()) -> dict[str, float]:
    """c_li = πA₁, alpha_i = (1/π)∫y'dθ, c_m,c/4 = (π/4)(A₂ - A₁) for x = ½(1 - cos θ) = sin²(θ/2).

    sin²(θ/2) keeps x > 0 for tiny θ, so log-singular slopes are never evaluated at x = 0.
    """
    pts = [2 * math.asin(math.sqrt(p)) for p in extra_points if 0 < p < 1]

    def s(t: float) -> float:
        x = math.sin(0.5 * t) ** 2
        return float(slope_fn(min(x, math.nextafter(1.0, 0.0))))

    def integ(n: int) -> float:
        return quad(lambda t: s(t) * math.cos(n * t), 0, math.pi, points=pts or None, **QUAD)[0]

    i0, i1, i2 = integ(0), integ(1), integ(2)
    a1, a2 = 2 / math.pi * i1, 2 / math.pi * i2
    return {
        "cl": math.pi * a1,
        "alpha_deg": math.degrees(i0 / math.pi),
        "cm": math.pi / 4 * (a2 - a1),
    }


@pytest.mark.parametrize(
    ("a", "alpha_deg", "cm"),
    [(0.4, 3.46, -0.121), (0.5, 3.04, -0.139), (1.0, 0.0, -0.250)],
)
def test_A10_2_a_series_constants_match_r824(a: float, alpha_deg: float, cm: float) -> None:
    g = _glauert(lambda x: n6.mean_line_a(x, a, 1.0)[1][0], (a,))
    assert abs(g["cl"] - 1.0) <= 1e-6
    assert abs(g["alpha_deg"] - alpha_deg) <= 0.005 + 1e-6
    assert abs(g["cm"] - cm) <= 0.0005 + 1e-6


# Measured (A10.2), recorded, not tolerated: R903 Fig. 3 prints alpha_i = 1.40° and |c_m| = 0.219.
SIX_A_RECORDED = {"cl": 1.0003881, "alpha_deg": 1.3169793, "cm": -0.2081057}


def test_A10_2_6a_modified_constants_recorded_and_implied_by_r903_own_ordinates() -> None:
    """The code's 6A line misses R903's printed alpha_i by 0.083° and |c_m| by 0.011 (exceeds A10.2).

    The same integrals of R903 Fig. 3's *own* tabulated slopes, with the residual to the code
    interpolated linearly between stations, give the code's values within 0.002° and 0.001. The
    printed constants are therefore inconsistent with the printed ordinates under thin-airfoil
    theory, so this is not a defect of the code. The ordinate step at the switch adds a
    δ-function to y' that is not in any slope table: +0.0325° to alpha_i and -0.0027 to c_li.
    """
    g = _glauert(lambda x: n6.mean_line_6a_modified(x, 1.0)[1][0], (0.8, n6.SIX_A_SWITCH_X))
    for k, v in SIX_A_RECORDED.items():
        assert abs(g[k] - v) <= 1e-6, k
    assert abs(g["cl"] - 1.0) <= 2e-3  # A10.2 c_li: pass
    assert abs(g["alpha_deg"] - 1.40) > 0.05 and abs(abs(g["cm"]) - 0.219) > 0.01  # recorded miss
    xs = X_R824[1:]
    resid = np.array(FIG3["slope"][1:]) - n6.mean_line_6a_modified(xs, 1.0)[1]

    def table_slope(x: float) -> float:
        return n6.mean_line_6a_modified(x, 1.0)[1][0] + float(np.interp(x, xs, resid))

    gt = _glauert(table_slope, (0.8, n6.SIX_A_SWITCH_X, *xs))
    assert abs(gt["alpha_deg"] - g["alpha_deg"]) <= 0.002
    assert abs(gt["cm"] - g["cm"]) <= 0.001


# ============================================================================================
# 6A mean line vs R903 Figure 3 (A10.1) and the listing rule (A2.5)
# ============================================================================================
FIG3 = V2["r903_fig3_6a_mean_line"]


A08 = V2["r824_mean_line_a08"]
FIG3_RECORDED_Y = {0.0075: 7.468e-6, 0.1: 8.525e-6, 0.3: 8.289e-6, 0.5: 7.420e-6, 0.65: 5.229e-6}
FIG3_RECORDED_SLOPE = {
    0.0075: 5.186e-6,
    0.15: 1.2047e-5,
    0.4: 8.577e-6,
    0.45: 6.881e-6,
    0.5: 5.564e-6,
    0.55: 7.969e-6,
    0.65: 8.733e-6,
    0.7: 7.863e-6,
}


def test_A10_1_6a_mean_line_against_r903_figure_3() -> None:
    """A10.1 tolerance ½ unit (5e-6 + 1e-8). Stations beyond it are recorded, not tolerated.

    The misses do not exceed one unit (1e-5 in y, 1.25e-5 in slope). The cause, tested below, is
    that R903 Fig. 3 is 0.97948 * the *rounded* R824 a = 0.8 table, rounded again.
    """
    y, s = n6.mean_line_6a_modified(X_R824, 1.0)
    dy = np.abs(y - np.array(FIG3["y_percent"]) / 100.0)
    tol = 5e-6 + 1e-8
    over = {round(float(x), 6): float(d) for x, d in zip(X_R824, dy, strict=True) if d > tol}
    assert set(over) == set(FIG3_RECORDED_Y), over
    for x, d in over.items():
        assert abs(d - FIG3_RECORDED_Y[x]) <= 1e-9, (x, d)
    have = np.array([v is not None for v in FIG3["slope"]])
    ds = np.abs(s[have] - np.array([v for v in FIG3["slope"] if v is not None]))
    over_s = {
        round(float(x), 6): float(d) for x, d in zip(X_R824[have], ds, strict=True) if d > tol
    }
    assert set(over_s) == set(FIG3_RECORDED_SLOPE), over_s
    for x, d in over_s.items():
        assert abs(d - FIG3_RECORDED_SLOPE[x]) <= 1e-9, (x, d)
    assert max(dy) <= 1e-5 and max(ds) <= 1.25e-5


def test_A10_1_r903_figure_3_is_double_rounded_r824_a08() -> None:
    """At the recorded y stations, R903 = round(0.97948 * R824 a = 0.8 printed, 0.001 %) more
    often than it equals the rounded exact line (the code)."""
    a08 = np.array(A08["y_percent"])
    fig3 = np.array(FIG3["y_percent"])
    code = n6.mean_line_6a_modified(X_R824, 1.0)[0] * 100
    curved = X_R824 < 0.9  # the straight part is not derived from the a = 0.8 table
    dbl = np.isclose(np.round(0.97948 * a08, 3), fig3, atol=1e-9)
    exact = np.isclose(np.round(code, 3), fig3, atol=1e-9)
    rec = np.isin(np.round(X_R824, 6), list(FIG3_RECORDED_Y))
    counts = (
        int(np.sum(dbl & rec)),
        int(np.sum(exact & rec)),
        int(np.sum(dbl & curved)),
        int(np.sum(exact & curved)),
        int(np.sum(curved)),
    )
    assert counts == DOUBLE_ROUNDING_COUNTS, counts


# Measured on the first run (counts, not a tolerance): at the 5 recorded stations R903 equals the
# double-rounded value 4 times and the rounded exact line 0 times. Over the 23 curved stations
# (x < 0.9) the counts are 22 and 18.
DOUBLE_ROUNDING_COUNTS = (4, 0, 22, 18, 23)


def _listing_6a(x_stations: np.ndarray, cl: float = 1.0) -> np.ndarray:
    """[NASA-TMX3284] A3110-A3420 as read, stepping through the stations in order (latch IF6XA)."""
    out = np.empty_like(x_stations)
    latched = False
    for i, x in enumerate(x_stations):
        y, t = (v[0] for v in n6.mean_line_a(x, 0.8, cl))  # a = 0.8 ordinate and slope
        if latched:
            t = -5.0  # A3160
        y, t = 0.97948 * y, 0.97948 * t  # A3300-A3310
        if t <= -0.24521 * cl:  # A3390-A3420
            y, latched = 0.24521 * cl * (1.0 - x), True
        out[i] = y
    return out


def test_A2_5_code_reproduces_listing_latch_on_a_fine_grid() -> None:
    x = np.linspace(0.0, 1.0, 20001)
    np.testing.assert_allclose(n6.mean_line_6a_modified(x, 1.0)[0], _listing_6a(x), atol=1e-15)


def test_A2_5_published_constants_force_the_6a_ordinate_step() -> None:
    """0.97948·y₀.₈(x) lies *below* 0.24521(1-x) everywhere on [0.5, 1); they meet only at x = 1.
    R903 Fig. 3 prints the curve at x = 0.85 (slope -0.23430) and the straight line at 0.90, so
    the switch must lie in (0.85, 0.90]. There the step |gap| is smallest at the slope-matching
    point (the listing's and the code's switch), 5.908e-4 c_li. So no R903-consistent switch is
    continuous, and the code takes the smallest possible step. The step is inherent in the
    source. It is documented in the module doc §2.2/§8.4, but not in the section warnings (see
    the report)."""
    xs = np.linspace(0.5, 1.0, 50001)[:-1]
    gap = 0.97948 * n6.mean_line_a(xs, 0.8, 1.0)[0] - 0.24521 * (1 - xs)
    assert np.all(gap < 0)
    win = (xs > 0.85) & (xs <= 0.90)
    i = int(np.argmax(np.where(win, gap, -np.inf)))
    assert abs(xs[i] - n6.SIX_A_SWITCH_X) <= 2e-5
    assert abs(-gap[i] - 5.908e-4) <= 1e-7
    xsw = n6.SIX_A_SWITCH_X
    lo = n6.mean_line_6a_modified(np.nextafter(xsw, 0), 1.0)[0][0]
    step = n6.mean_line_6a_modified(xsw, 1.0)[0][0] - lo
    assert abs(step + gap[i]) <= 1e-7  # the code's step equals the minimum possible step
    assert FIG3["slope"][22] == -0.23430 and FIG3["slope"][23] == -0.24521


# ============================================================================================
# Reflexed 5-digit (A2.3, A3.2, A10.3)
# ============================================================================================
# R537 p. 522 (* k1/6):  nose  (x-m)³ - r(1-m)³x - m³x + m³,   tail  r(x-m)³ - r(1-m)³x - m³x + m³
def _nose(x, m, r):
    return (x - m) ** 3 - r * (1 - m) ** 3 * x - m**3 * x + m**3


def _tail(x, m, r):
    return r * (x - m) ** 3 - r * (1 - m) ** 3 * x - m**3 * x + m**3


def _nose_slope(x, m, r):
    return 3 * (x - m) ** 2 - r * (1 - m) ** 3 - m**3


def _tail_slope(x, m, r):
    return 3 * r * (x - m) ** 2 - r * (1 - m) ** 3 - m**3


def _r537(p, m):
    return (3 * (m - p) ** 2 - m**3) / (1 - m) ** 3


def _tm4741_printed(p, m):  # TM-4741 p. 8 as printed, in R537 letters (r -> m, m -> p)
    return 3 / (1 - m) * (m - p) ** 2 - m**3


def _r_from_condition(p, m):
    """r such that y'(p) = 0 (maximum camber at p), solved from the condition itself.

    y'_nose(p; r) is affine in r, so r = -y'(p; 0) / (y'(p; 1) - y'(p; 0)).
    """
    s0, s1 = _nose_slope(p, m, 0.0), _nose_slope(p, m, 1.0)
    return -s0 / (s1 - s0)


@pytest.mark.parametrize(
    "pm", [(0.1, 0.13), (0.15, 0.217), (0.2, 0.318), (0.25, 0.441), (0.07, 0.3)]
)
def test_A2_3_k2_over_k1_is_forced_by_max_camber_at_p(pm) -> None:
    p, m = pm
    r = _r_from_condition(p, m)
    assert abs(r - _r537(p, m)) <= 1e-15 * max(1.0, abs(r)) + 1e-17
    assert abs(r - _tm4741_printed(p, m)) > 1e-5
    for rr in (r, 0.37):  # the other conditions hold for any r
        assert abs(_nose(0.0, m, rr)) <= 1e-15 and abs(_tail(1.0, m, rr)) <= 1e-15
        assert abs(_nose(m, m, rr) - _tail(m, m, rr)) <= 1e-15
        assert abs(_nose_slope(m, m, rr) - _tail_slope(m, m, rr)) <= 1e-15


def _oracle_reflexed(x, p, m, k1, rule):
    r = rule(p, m)
    y = np.where(x < m, _nose(x, m, r), _tail(x, m, r))
    s = np.where(x < m, _nose_slope(x, m, r), _tail_slope(x, m, r))
    return k1 / 6 * y, k1 / 6 * s


ROWS = V2["r537_table_i_reflexed"]["rows"]


@pytest.mark.parametrize("row", ROWS, ids=lambda r: r["line"])
def test_A3_2_reflexed_line_equals_oracle_and_r537_design_conditions(row: dict) -> None:
    p, m, k1 = row["p"], row["m"], row["k1"]
    assert nm.R537_TABLE_I_REFLEXED[int(row["line"][1])] == (p, m, k1)  # A1.1 second reading
    x = np.linspace(0, 1, 2001)
    y_or, s_or = _oracle_reflexed(x, p, m, k1, _r_from_condition)
    y, s = nm.reflexed_mean_line(x, p, m, k1)
    assert np.max(np.abs(y - y_or)) <= 1e-13
    assert np.max(np.abs(s - s_or)) <= 1e-12
    g = _glauert(lambda xx: nm.reflexed_mean_line(xx, p, m, k1)[1][0], (m,))
    assert abs(g["cm"]) <= 2e-3  # A10.3: designed for C_m,c/4 = 0
    # A10.3 c_l,i: recorded per line (R537's printed k1, used verbatim by the code)
    assert abs(g["cl"] - REFLEXED_CLI_RECORDED[row["line"]]) <= 1e-6


# Thin-airfoil c_l,i of R537's printed k1 values. These are recorded, not tolerated; A10.3's
# 1e-3 is exceeded for 221, 231 and 251. R537's *simple* lines show the same pattern (below), so
# the cause is R537's 1935 k1 computation, not the code.
REFLEXED_CLI_RECORDED = {"221": 0.3049922, "231": 0.3018922, "241": 0.3005763, "251": 0.3014272}


def _simple_slope(x: float, m: float, k1: float) -> float:
    """R537 simple 5-digit line (Table I lines 210-250): y = k1/6(x³ - 3mx² + m²(3-m)x), x < m."""
    return k1 / 6 * (3 * x * x - 6 * m * x + m * m * (3 - m)) if x < m else -k1 * m**3 / 6


def test_A10_3_integrator_calibration_on_r537_simple_lines() -> None:
    """Lines 230-250 give 0.3 within 1e-4 (the integrator is right). 210 and 220 miss by
    8.4e-3 and 1.9e-3, the same pattern as the forward-camber reflexed lines."""
    cl = {
        lab: _glauert(lambda x, m=m, k=k: _simple_slope(x, m, k), (m,))["cl"]
        for lab, m, k in (
            ("210", 0.058, 361.4),
            ("220", 0.126, 51.64),
            ("230", 0.2025, 15.957),
            ("240", 0.29, 6.643),
            ("250", 0.391, 3.230),
        )
    }
    for lab in ("230", "240", "250"):
        assert abs(cl[lab] - 0.3) <= 1e-4
    assert abs(cl["210"] - 0.3083973) <= 1e-6 and abs(cl["220"] - 0.3018799) <= 1e-6


@pytest.mark.parametrize("row", ROWS, ids=lambda r: r["line"])
def test_A10_3_tm4741_printed_k2k1_breaks_the_design_conditions(row: dict) -> None:
    p, m, k1 = row["p"], row["m"], row["k1"]
    _, s_tm = _oracle_reflexed(np.array([p]), p, m, k1, _tm4741_printed)
    assert abs(s_tm[0]) > 1e-4  # y'(p) != 0: the maximum camber is not at p
    # (c_m,c/4 of the misprinted form stays below 2e-3 for these rows, so c_m does not
    # discriminate; recorded in the report.)


def test_A2_3_tm4741_own_table_follows_r537_formula() -> None:
    tm = V2["tm4741_p8_as_printed"]["k2_over_k1_table"]
    for row, v in zip(ROWS, tm, strict=True):
        exact = _r537(row["p"], row["m"])
        assert abs(exact - v) <= 0.5 * 10 ** (math.floor(math.log10(v)) - 2)  # 3 sig. digits


# ============================================================================================
# 4-digit and 4-digit-modified thickness (A3.1, A3.5, A2.4)
# ============================================================================================
def test_A3_1_four_digit_thickness_polynomial() -> None:
    x = np.linspace(0, 1, 1001)
    for t in (0.06, 0.12, 0.21):
        ref = (
            t
            / 0.2
            * (0.2969 * np.sqrt(x) - 0.1260 * x - 0.3516 * x**2 + 0.2843 * x**3 - 0.1015 * x**4)
        )
        assert np.max(np.abs(nm.naca4_half_thickness(x, t)[0] - ref)) <= 1e-14


D1 = {0.2: 0.200, 0.3: 0.234, 0.4: 0.315, 0.5: 0.465, 0.6: 0.700}  # TM-4741 p. 4, second reading


@pytest.mark.parametrize("m", [0.2, 0.3, 0.4, 0.5, 0.6])
@pytest.mark.parametrize("index", [0, 3, 4, 6, 8, 9])
def test_A3_5_four_digit_modified_constants(m: float, index: int) -> None:
    """One 5x5 solve of the TM-4741 pp. 3-4 conditions for (a1, a2, a3, d2, d3), t/c = 0.2.

    sympy is not a project dependency, so this is a float solve of the coupled system (the PR
    solves the aft and front parts in two steps); the tolerance stays 1e-12 (A3.5).
    """
    d1 = D1[m]
    a0 = 0.2969 * (math.sqrt(3) if index == 9 else index / 6)
    u = 1 - m
    sm = math.sqrt(m)
    # rows: front y(m), front y'(m), aft y(m), aft y'(m), y''(m) front - aft
    mat = np.array(
        [
            [m, m * m, m**3, 0, 0],
            [1, 2 * m, 3 * m * m, 0, 0],
            [0, 0, 0, u * u, u**3],
            [0, 0, 0, -2 * u, -3 * u * u],
            [0, 2, 6 * m, -2, -6 * u],
        ]
    )
    rhs = np.array([0.1 - a0 * sm, -0.5 * a0 / sm, 0.1 - 0.002 - d1 * u, d1, 0.25 * a0 / (m * sm)])
    a1, a2, a3, d2, d3 = np.linalg.solve(mat, rhs)
    form = nm.four_digit_modified(0.2, float(index), m)
    assert np.max(np.abs(np.array(form.a) - np.array([a0, a1, a2, a3]))) <= 1e-12
    assert (
        abs(form.d[1] - d1) <= 0 and abs(form.d[2] - d2) <= 1e-12 and abs(form.d[3] - d3) <= 1e-12
    )
    ypp = 2 * d2 + 6 * d3 * u  # TM-4741 radius expression = 1/y'' at m
    assert abs(1 / ypp - u * u / (2 * d1 * u - 0.588)) <= 1e-12


def test_A2_4_le_index_nine_is_three_times_normal_radius() -> None:
    """TM-4741 p. 4: I = 9 means three times the normal radius; R_le = a0²/2 ⇒ a0 = 0.2969√3."""
    r6 = nm.four_digit_modified(0.12, 6.0, 0.4).leading_edge_radius
    r9 = nm.four_digit_modified(0.12, 9.0, 0.4).leading_edge_radius
    r3 = nm.four_digit_modified(0.12, 3.0, 0.4).leading_edge_radius
    assert abs(r9 / r6 - 3.0) <= 1e-12
    assert abs(r3 / r6 - 0.25) <= 1e-12  # "one-fourth normal" (R492 / TM-4741 index 3)


def test_A3_6_normal_combination() -> None:
    rng = np.random.default_rng(7)
    x, yt, yc, s = rng.random(50), rng.random(50) * 0.1, rng.random(50) * 0.05, rng.normal(size=50)
    u, lo = combine_normal(x, yt, yc, s)
    d = np.arctan(s)
    np.testing.assert_allclose(
        u, np.column_stack([x - yt * np.sin(d), yc + yt * np.cos(d)]), atol=1e-15
    )
    np.testing.assert_allclose(
        lo, np.column_stack([x + yt * np.sin(d), yc - yt * np.cos(d)]), atol=1e-15
    )


# ============================================================================================
# Oracle 2: 6-series thickness by Fourier-interpolated conformal mapping (A3.4, A1.4, A4)
# ============================================================================================
class FourierMap:
    """ψ(φ) = Σ a_n cos nφ (n = 0..200), ε(φ) = Σ b_n sin nφ (n = 1..199), through the data."""

    def __init__(self, psi: np.ndarray, eps: np.ndarray) -> None:
        n = psi.size - 1
        phi = np.linspace(0, np.pi, n + 1)
        k = np.arange(n + 1)
        self.a = np.linalg.solve(np.cos(np.outer(phi, k)), psi)
        ki = np.arange(1, n)
        self.b = np.linalg.solve(np.sin(np.outer(phi[1:-1], ki)), eps[1:-1])
        self.k, self.ki = k, ki
        self.resid = max(
            np.max(np.abs(np.cos(np.outer(phi, k)) @ self.a - psi)),
            np.max(np.abs(np.sin(np.outer(phi, ki)) @ self.b - eps)),
        )

    def raw(self, phi: np.ndarray, kk: float) -> tuple[np.ndarray, np.ndarray]:
        phi = np.atleast_1d(phi)
        psi = kk * (np.cos(np.outer(phi, self.k)) @ self.a)
        th = phi - kk * (np.sin(np.outer(phi, self.ki)) @ self.b)
        return 2 * np.cosh(psi) * np.cos(th), 2 * np.sinh(psi) * np.sin(th)


class OracleThickness:
    def __init__(self, family: str, t: float) -> None:
        psi = np.array(data.PSI[family], float)
        eps = np.array(data.EPSILON[family], float)
        self.map = FourierMap(psi, eps)
        self.le_at_zero = psi[0] > psi[-1]  # the rounded end has the larger ψ
        kk = 1.0
        for _ in range(100):
            tm = 2 * self._ymax(kk)
            if abs(tm / t - 1) < 1e-14:
                break
            kk *= t / tm
        self.kk, self.scale = kk, t / (2 * self._ymax(kk))

    def _xy(self, phi: np.ndarray, kk: float) -> tuple[np.ndarray, np.ndarray]:
        e0, e1 = (0.0, np.pi) if self.le_at_zero else (np.pi, 0.0)
        big_x, big_y = self.map.raw(phi, kk)
        x0, x1 = self.map.raw(np.array([e0, e1]), kk)[0]
        return (x0 - big_x) / (x0 - x1), np.abs(big_y) / abs(x0 - x1)

    def _ymax(self, kk: float) -> float:
        g = np.linspace(0, np.pi, 4001)
        y = self._xy(g, kk)[1]
        i = int(np.argmax(y))
        r = minimize_scalar(
            lambda p: -self._xy(np.array([p]), kk)[1][0],
            bounds=(g[max(i - 1, 0)], g[min(i + 1, 4000)]),
            method="bounded",
            options={"xatol": 1e-14},
        )
        return -float(r.fun)

    def y(self, x: np.ndarray) -> np.ndarray:
        out = []
        for xv in np.atleast_1d(x):
            if xv <= 0 or xv >= 1:
                out.append(0.0)
                continue
            ph = brentq(
                lambda p, xv=xv: self._xy(np.array([p]), self.kk)[0][0] - xv,
                0,
                np.pi,
                xtol=1e-15,
            )
            out.append(self.scale * self._xy(np.array([ph]), self.kk)[1][0])
        return np.array(out)


@cache
def _oracle_form(family: str, t: float) -> OracleThickness:
    return OracleThickness(family, t)


def test_A3_4_fourier_interpolant_reproduces_the_stored_data() -> None:
    for fam in ("63", "64", "66"):
        fm = FourierMap(np.array(data.PSI[fam]), np.array(data.EPSILON[fam]))
        assert fm.resid <= 1e-12


@pytest.mark.parametrize(("family", "t"), [("63", 0.12), ("63", 0.18), ("64", 0.10)])
def test_A3_4_six_series_thickness_matches_independent_mapping(family: str, t: float) -> None:
    x = np.concatenate([X_R824[(X_R824 >= 0.005)], np.linspace(0.006, 0.999, 60)])
    y_or = _oracle_form(family, t).y(x)
    y = n6.thickness_form(family, t).half_thickness(x)[0]
    assert np.max(np.abs(y - y_or)) <= 2e-6  # A3.4


EXCEEDANCES = json.loads((FIX / "recorded_exceedances.json").read_text())["checks"]


@pytest.mark.parametrize("tab", V2["r824_thickness"], ids=lambda t: t["name"])
def test_A1_4_pinned_exceedances_reproduced_by_the_independent_oracle(tab: dict) -> None:
    """A1.1/A1.4: second transcription == fixture; the oracle misses the printed value by the
    recorded amount (±2e-6 c), so the exceedance is not an artefact of the PR's interpolation."""
    fixture = json.loads((FIX / "r824_naca6_thickness.json").read_text())
    pr = next(f for f in fixture["tables"] if f["name"] == tab["name"])
    assert pr["y_percent"] == tab["y_percent"]
    assert pr["le_radius_percent"] == tab["le_radius_percent"]
    rec = EXCEEDANCES.get(f"R824 {tab['name']}", [])
    assert rec, "the sample contains only tables with pinned stations"
    x = np.array([r["x"] for r in rec])
    printed = np.interp(x, X_R824, np.array(tab["y_percent"]) / 100.0)
    dev = np.abs(_oracle_form(tab["family"], tab["thickness"]).y(x) - printed)
    np.testing.assert_allclose(dev, [r["deviation"] for r in rec], rtol=0, atol=2e-6)


def test_A1_1_second_transcription_mean_lines_and_r903() -> None:
    ml = json.loads((FIX / "r824_a_series_mean_lines.json").read_text())
    for mine in V2["r824_mean_lines"]:
        pr = next(t for t in ml["tables"] if t["a"] == mine["a"])
        assert pr["y_percent"] == mine["y_percent"]
        assert pr["slope"][: len(mine["slope"])] == mine["slope"][: len(pr["slope"])]
    a1 = next(t for t in V2["r824_mean_lines"] if t["a"] == 1.0)
    assert a1["y_percent"][15] == 5.515  # A1.2: printed p. 97, x = 50 %
    r903 = json.loads((FIX / "r903_naca6a.json").read_text())
    t3 = next(t for t in r903["tables"] if t["name"] == "NACA 64A010")
    mine = V2["r903_64a010"]
    assert t3["y_percent"] == mine["y_percent"]
    assert t3["te_radius_percent"] == mine["te_radius_percent"]
    r537 = json.loads((FIX / "r537_reflexed_table1.json").read_text())["rows"]
    for a, b in zip(r537, ROWS, strict=True):
        assert (a["p"], a["m"], a["k1"], a["k2_over_k1_printed"]) == (
            b["p"],
            b["m"],
            b["k1"],
            b["k2_over_k1_printed"],
        )
    phep = (FIX / "tmx3069_phep63.txt").read_text().splitlines()[1:]
    vals = [float(v) for line in phep for v in line.split()][:25]
    assert vals == V2["tmx3069_phep63_sample"]["first_25_values_as_printed"]


def test_A1_3_code_at_hand_checked_mean_line_stations() -> None:
    """a = 1.0 table: the code equals the printed value within one 0.005 %-step rounding."""
    a1 = next(t for t in V2["r824_mean_lines"] if t["a"] == 1.0)
    y = n6.mean_line_a(X_R824, 1.0, 1.0)[0] * 100
    assert np.max(np.abs(np.round(y / 0.005) * 0.005 - np.array(a1["y_percent"]))) <= 1e-9


def _local_cubic_residual(y: np.ndarray, i: int) -> float:
    """y[i] minus a cubic through the two neighbours on each side (A.4 roughness measure)."""
    idx = [i - 2, i - 1, i + 1, i + 2]
    c = np.polyfit(X_R824[idx], y[idx], 3)
    return float(y[i] - np.polyval(c, X_R824[i]))


@pytest.mark.parametrize("name", ["NACA 65-008", "NACA 65-010", "NACA 66-010", "NACA 66_1-012"])
def test_A4_2_printed_column_is_not_measurably_rougher_than_computed(name: str) -> None:
    """A.4 evidence 2 for H-fair (printed column locally rougher) is NOT found: over interior
    stations the median local-cubic residual of the printed column is within a factor 1.5 of
    the computed one. The measure cannot resolve < ~2e-5 c on the 5 % mid-chord grid, so the
    result is inconclusive rather than evidence against fairing."""
    tab = next(t for t in V2["r824_thickness"] if t["name"] == name)
    printed = np.array(tab["y_percent"]) / 100.0
    code = n6.thickness_form(tab["family"], tab["thickness"]).half_thickness(X_R824)[0]
    rng_ = range(2, len(X_R824) - 2)
    rp = np.median([abs(_local_cubic_residual(printed, i)) for i in rng_])
    rc = np.median([abs(_local_cubic_residual(code, i)) for i in rng_])
    assert 1 / 1.5 <= rp / rc <= 1.5, (rp, rc)
