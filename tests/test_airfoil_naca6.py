"""Verification of the NACA 6/6A generator (T22-01; docs/design/airfoil-workspace.md §7.1).

Tolerances (fixed before the checks were run; see validation/reports/airfoil-families.md):

* naca456 oracle, thickness forms, identical stations, oracle's achieved t/c:
  ``|Δy| ≤ 1e-6 c`` after allowing the oracle's own station error. naca456 locates each station
  with ``SplineZero(..., TOL = 1e-6)`` in x (nacax.f90 ``Thickness6``), so its ordinate belongs to
  some x' with ``|x' - x| ≤ 1e-6``; the check is ``min_{|δ|≤1e-6} |y(x+δ) - y_oracle| ≤ 1e-6``.
  The unadjusted maxima are reported by :func:`oracle_thickness_table`.
* naca456 oracle, mean lines (printed at 1e-8 per unit c_li): ``|Δy_c| ≤ 1e-6 c`` and
  ``|Δ dy_c/dx| ≤ 1e-6``, excluding the end points where both programs use limits/conventions.
* naca456 oracle, combined sections (printed F10.6): ``≤ 1e-6 c`` plus the 5e-7 print
  half-unit plus the station allowance above.
* NACA R824 6-series thickness tables (printed to 1e-3 % c): ``≤ 5e-5 c`` (TM-4741 p. 11
  "generally within 5e-5 c") plus the half-unit 5e-6 c.
* NACA R903 6A tables: x < 0.05: ``3.5e-4 c`` (TM X-3069 p. 1); 0.05 ≤ x ≤ 0.95: ``5.5e-5 c``;
  x > 0.95 not compared (TM-4741 p. 11: "not useful past x/c = 0.95").
* NACA R824 mean-line tables: one unit of the printed last digit; for the tables printed in
  steps of 0.005 % c (a = 0.5, 1.0) and slopes in steps of 5e-5: half that step (equality after
  rounding to the printed step).
* Analytic invariants: 1e-12.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import naca456_oracle as oracle
import numpy as np
import pytest
from aeroforge.airfoil import naca6 as n6
from aeroforge.airfoil.naca6 import (
    FAMILIES,
    SIX_A_SWITCH_X,
    mean_line_6a_modified,
    mean_line_a,
    naca6,
    naca6_section,
    naca6a_section,
    thickness_form,
)

FIX = Path(__file__).parent / "fixtures" / "airfoil"
TOL_ORACLE = 1e-6
ORACLE_DX = 1e-6  # naca456 Thickness6 SplineZero tolerance in x
PRINT_HALF_UNIT = 5e-7  # F10.6 in chord fractions
TOL_R824 = 5e-5 + 5e-6
TOL_R903_LE = 3.5e-4
TOL_R903 = 5e-5 + 5e-6
TOL_ANALYTIC = 1e-12


def _load(name: str) -> dict:
    return json.loads((FIX / name).read_text())


ORACLE = _load("naca456_oracle.json")


def _station_allowance_distance(
    fam: str, toc: float, x: np.ndarray, y_ref: np.ndarray
) -> np.ndarray:
    """min over |δ| ≤ ORACLE_DX of |y(x+δ) - y_ref| (y monotone on that scale)."""
    tf = thickness_form(fam, toc)
    lo = tf.half_thickness(np.clip(x - ORACLE_DX, 0.0, 1.0))[0]
    mid = tf.half_thickness(x)[0]
    hi = tf.half_thickness(np.clip(x + ORACLE_DX, 0.0, 1.0))[0]
    ymin = np.minimum(np.minimum(lo, mid), hi)
    ymax = np.maximum(np.maximum(lo, mid), hi)
    return np.maximum(0.0, np.maximum(ymin - y_ref, y_ref - ymax))


def oracle_thickness_table() -> list[tuple[str, float, float, float]]:
    """(family, t/c, unadjusted max |Δy|, max |Δy| with the station allowance) per case."""
    x = np.array(ORACLE["x"])
    rows = []
    for case in ORACLE["cases"]:
        if case["kind"] != "six-thickness":
            continue
        up, lo = np.array(case["upper"]), np.array(case["lower"])
        tf = thickness_form(case["profile"], case["achieved_toc"])
        yt = tf.half_thickness(x)[0]
        raw = max(np.max(np.abs(yt - up[:, 1])), np.max(np.abs(-yt - lo[:, 1])))
        adj = np.max(
            _station_allowance_distance(case["profile"], case["achieved_toc"], x, up[:, 1])
        )
        rows.append((case["profile"], case["toc"], float(raw), float(adj)))
    return rows


# ------------------------------------------------------------------------------------------
# Oracle (recorded naca456 output; the live test below regenerates it)
# ------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "case",
    [c for c in ORACLE["cases"] if c["kind"] == "six-thickness"],
    ids=lambda c: f"{c['profile']}-{c['toc']}",
)
def test_thickness_matches_naca456(case: dict) -> None:
    x = np.array(ORACLE["x"])
    up, lo = np.array(case["upper"]), np.array(case["lower"])
    np.testing.assert_array_equal(up[:, 0], np.round(x, 8))
    np.testing.assert_array_equal(lo[:, 1], -up[:, 1])
    d = _station_allowance_distance(case["profile"], case["achieved_toc"], x, up[:, 1])
    assert np.max(d) <= TOL_ORACLE


def test_oracle_thickness_summary_is_within_tolerance() -> None:
    rows = oracle_thickness_table()
    assert len(rows) == len(FAMILIES) * 3
    assert {r[0] for r in rows} == set(FAMILIES)
    assert max(r[3] for r in rows) <= TOL_ORACLE
    # Away from the steep LE/TE ends the oracle's station error is negligible and the plain
    # difference meets the tolerance directly.
    x = np.array(ORACLE["x"])
    inner = (x >= 0.01) & (x <= 0.99)
    for case in ORACLE["cases"]:
        if case["kind"] == "six-thickness":
            yt = thickness_form(case["profile"], case["achieved_toc"]).half_thickness(x)[0]
            assert np.max(np.abs(yt - np.array(case["upper"])[:, 1])[inner]) <= TOL_ORACLE


CAMBERED = [c for c in ORACLE["cases"] if c["kind"] == "six-cambered"]


def _my_mean_line(case: dict, x: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    if case["camber"] == "6M":
        return mean_line_6a_modified(x, case["cl"])
    return mean_line_a(x, case["a"], case["cl"])


def _definitional_6a_interval(case: dict, x: np.ndarray) -> np.ndarray:
    """naca456 switches the 6A line to the straight segment at x > 0.86 (MeanLine6M); this
    module at x ≥ SIX_A_SWITCH_X ≈ 0.8744 where the scaled a = 0.8 slope reaches -0.24521 c_li
    (TM X-3284 listing). Stations in between differ by definition."""
    if case["camber"] != "6M":
        return np.zeros_like(x, dtype=bool)
    return (x > 0.86) & (x < SIX_A_SWITCH_X)


@pytest.mark.parametrize(
    "case", CAMBERED, ids=lambda c: f"{c['profile']}-{c['camber']}-a{c['a']}-cl{c['cl']}"
)
def test_mean_line_matches_naca456(case: dict) -> None:
    x = np.array(ORACLE["x"])
    ref = np.array([[np.nan if v is None else v for v in row] for row in case["mean_line"]])
    y, s = _my_mean_line(case, x)
    inner = (x > 0.0) & (x < 1.0)
    special = _definitional_6a_interval(case, x)
    ok = inner & ~special
    assert np.max(np.abs(y - ref[:, 0])[ok]) <= TOL_ORACLE
    assert np.max(np.abs(s - ref[:, 1])[ok]) <= TOL_ORACLE
    assert abs(y[0]) < TOL_ANALYTIC and abs(y[-1]) < TOL_ANALYTIC
    if special.any():
        # the oracle is on the straight line there; this module still on the scaled a = 0.8 curve
        xs = x[special]
        straight = n6.SIX_A_TE_SLOPE * case["cl"] * (1.0 - xs)
        assert np.max(np.abs(ref[special, 0] - straight)) <= TOL_ORACLE
        curve = n6.SIX_A_MODIFIED_FACTOR * mean_line_a(xs, 0.8, case["cl"])[0]
        assert np.max(np.abs(y[special] - curve)) <= TOL_ANALYTIC


@pytest.mark.parametrize(
    "case", CAMBERED, ids=lambda c: f"{c['profile']}-{c['camber']}-a{c['a']}-cl{c['cl']}"
)
def test_combined_section_matches_naca456(case: dict) -> None:
    x = np.array(ORACLE["x"])
    comb = np.array(case["combined"])
    fam, toc = case["profile"], case["achieved_toc"]
    if case["camber"] == "6M":
        sec = naca6a_section(fam, toc, case["cl"], stations=x)
    else:
        sec = naca6_section(fam, toc, [(case["a"], case["cl"])], stations=x)
    ok = ~_definitional_6a_interval(case, x)
    slope_t = np.abs(thickness_form(fam, toc).half_thickness(x)[1])
    allow = TOL_ORACLE + PRINT_HALF_UNIT + np.where(np.isfinite(slope_t), slope_t, 0.0) * ORACLE_DX
    allow = np.where((x > 0.0) & (x < 1.0), allow, TOL_ORACLE + PRINT_HALF_UNIT)
    for mine, ref in ((sec.upper, comb[:, 0:2]), (sec.lower, comb[:, 2:4])):
        d = np.abs(mine - ref)
        # near a vertical end tangent a station error shows in y; the x error stays tiny
        assert np.all(d[ok, 0] <= TOL_ORACLE + PRINT_HALF_UNIT)
        assert np.all(d[ok, 1] <= allow[ok])


@pytest.mark.oracle
@pytest.mark.skipif(
    not oracle.HAVE_NACA456, reason="naca456 not built: run scripts/build_naca456.sh"
)
def test_recorded_oracle_output_is_reproduced_by_local_build() -> None:
    fresh = oracle.generate()
    assert fresh["x"] == ORACLE["x"]
    assert len(fresh["cases"]) == len(ORACLE["cases"])
    for new, old in zip(fresh["cases"], ORACLE["cases"], strict=True):
        assert {
            k: v
            for k, v in new.items()
            if k not in ("upper", "lower", "combined", "mean_line", "achieved_toc")
        } == {
            k: v
            for k, v in old.items()
            if k not in ("upper", "lower", "combined", "mean_line", "achieved_toc")
        }
        assert new["achieved_toc"] == pytest.approx(old["achieved_toc"], abs=1e-12)
        for key in ("upper", "lower", "combined", "mean_line"):
            if key in old:
                a = np.array(new[key], dtype=float)
                b = np.array(old[key], dtype=float)
                np.testing.assert_allclose(a, b, rtol=0, atol=1e-10, equal_nan=True)


# ------------------------------------------------------------------------------------------
# Published tables
# ------------------------------------------------------------------------------------------
# Each check uses the §7.1 tolerance unchanged. Stations where a published value is missed are
# not hidden: they are listed with the measured deviation in recorded_exceedances.json (§7.1:
# "recorded with the failing value") and the tests below require the exceeding stations and
# values to be exactly those recorded, so any change in either direction is noticed.
R824_T = _load("r824_naca6_thickness.json")
R903 = _load("r903_naca6a.json")
R824_M = _load("r824_a_series_mean_lines.json")
RECORDED = _load("recorded_exceedances.json")
PIN = 1e-7  # recorded deviations are stored to 1e-7 c (or 1e-7 in slope)


def table_checks() -> dict[str, tuple[np.ndarray, np.ndarray, np.ndarray]]:
    """check id -> (x/c, |deviation|, tolerance) for every published-table comparison."""
    out: dict[str, tuple[np.ndarray, np.ndarray, np.ndarray]] = {}
    for t in R824_T["tables"]:
        x = np.array(t["x_percent"]) / 100.0
        y = thickness_form(t["family"], t["thickness"]).half_thickness(x)[0]
        out[f"R824 {t['name']}"] = (
            x,
            np.abs(y - np.array(t["y_percent"]) / 100.0),
            np.full(x.shape, TOL_R824),
        )
    for t in R903["tables"][:2]:
        x = np.array(t["x_percent"]) / 100.0
        y = thickness_form(t["family"], t["thickness"]).half_thickness(x)[0]
        tol = np.where(x < 0.05, TOL_R903_LE, TOL_R903)
        out[f"R903 {t['name']}"] = (x, np.abs(y - np.array(t["y_percent"]) / 100.0), tol)
    t = R903["tables"][2]
    x = np.array(t["generating_x_percent"]) / 100.0
    sec = naca6a_section("64A", 0.10, 0.2, stations=x)
    tol = np.where(x < 0.05, TOL_R903_LE, TOL_R903)
    for side, mine in (("upper", sec.upper), ("lower", sec.lower)):
        d = np.max(np.abs(mine - np.array(t[side]) / 100.0), axis=1)
        out[f"R903 {t['name']} {side}"] = (x, d, tol)
    for t in R824_M["tables"]:
        x = np.array(t["x_percent"]) / 100.0
        y, slope = mean_line_a(x, t["a"], 1.0)
        out[f"R824 a={t['a']} y"] = (
            x,
            np.abs(y - np.array(t["y_percent"]) / 100.0),
            np.full(x.shape, 1e-5),
        )
        s_ref = np.array([np.nan if v is None else v for v in t["slope"]])
        have = ~np.isnan(s_ref)
        out[f"R824 a={t['a']} slope"] = (
            x[have],
            np.abs(slope[have] - s_ref[have]),
            np.full(have.sum(), 1e-5),
        )
    return out


TABLE_CHECKS = table_checks()


def test_recorded_exceedances_cover_exactly_the_checks() -> None:
    assert set(RECORDED["checks"]) <= set(TABLE_CHECKS)
    assert len(TABLE_CHECKS) == 10 + 2 + 2 + 8  # R824 thickness, R903 6A, 64A210 sides, mean lines


@pytest.mark.parametrize("check", sorted(TABLE_CHECKS))
def test_published_table(check: str) -> None:
    x, dev, tol = TABLE_CHECKS[check]
    over = dev > tol
    recorded = RECORDED["checks"].get(check, [])
    assert [round(float(v), 6) for v in x[over]] == [r["x"] for r in recorded]
    for r, d in zip(recorded, dev[over], strict=True):
        assert abs(d - r["deviation"]) <= PIN, (check, r)
    assert np.all(dev[~over] <= tol[~over])


@pytest.mark.parametrize(
    "case", [c for c in ORACLE["cases"] if c["kind"] == "table-stations"], ids=lambda c: c["table"]
)
def test_table_deviations_are_shared_by_the_independent_oracle(case: dict) -> None:
    """The recorded R824/R903 exceedances belong to the method and ψ/ε data, not to this code.

    naca456, an independent implementation of the same mapping, run for the same section at the
    published stations, gives this module's ordinates (at its achieved t/c) within the oracle
    tolerance; it therefore misses the published values by the same amounts.
    """
    x = np.array(case["x"])
    y_or = np.array(case["upper"])[:, 1]
    d = _station_allowance_distance(case["profile"], case["achieved_toc"], x, y_or)
    assert np.max(d) <= TOL_ORACLE


def test_a1_table_ordinates_are_the_formula_rounded_to_the_printed_step() -> None:
    """R824 prints the a = 1.0 ordinates in steps of 0.005 % c.

    Its recorded exceedances of one unit of the last digit (0.001 % c) vanish when the formula
    is rounded to that step: every printed ordinate is the nearest step. (The a = 0.5 table,
    also printed in 0.005 % steps, is not explained this way: it misses the nearest step by up
    to 0.0047 % c at x = 2.5 %; recorded as is.)
    """
    t = next(t for t in R824_M["tables"] if t["a"] == 1.0)
    x = np.array(t["x_percent"]) / 100.0
    y = mean_line_a(x, 1.0, 1.0)[0]
    np.testing.assert_allclose(
        np.round(100.0 * y / 0.005) * 0.005, t["y_percent"], rtol=0, atol=1e-9
    )


def record_exceedances() -> dict:
    """Measured exceedances of every published-table check (regenerates the fixture)."""
    checks = {}
    for name, (x, dev, tol) in sorted(TABLE_CHECKS.items()):
        over = dev > tol
        if over.any():
            checks[name] = [
                {"x": round(float(xi), 6), "deviation": round(float(di), 7), "tolerance": float(ti)}
                for xi, di, ti in zip(x[over], dev[over], tol[over], strict=True)
            ]
    return {
        "note": (
            "Stations where a published table is missed by more than its section 7.1 tolerance "
            "(docs/design/airfoil-workspace.md), with the measured |deviation| (chord units, or "
            "slope). Recorded, not tolerated: test_published_table requires exactly these "
            "stations and values. Analysis: validation/reports/airfoil-families.md."
        ),
        "generated_by": "uv run python tests/test_airfoil_naca6.py --record",
        "checks": checks,
    }


def test_r824_a1_table_value_at_mid_chord_is_the_rounded_formula() -> None:
    """R824 p. 97 prints 5.515 at x = 50 %; the formula gives 100 ln2/(4π) = 5.5159 %.

    The table steps are 0.005 % c: the printed value is the formula rounded to that step.
    """
    table = next(t for t in R824_M["tables"] if t["a"] == 1.0)
    assert table["y_percent"][15] == 5.515
    exact = 100.0 * math.log(2.0) / (4.0 * math.pi)
    assert exact == pytest.approx(5.5159, abs=5e-5)
    y = 100.0 * mean_line_a(0.5, 1.0, 1.0)[0][0]
    assert y == pytest.approx(exact, abs=TOL_ANALYTIC)
    assert round(y / 0.005) * 0.005 == pytest.approx(5.515, abs=1e-12)


# ------------------------------------------------------------------------------------------
# Errata (docs/design/airfoil-workspace.md §2.3)
# ------------------------------------------------------------------------------------------
def _tm4741_printed_a_line(x: np.ndarray, a: float) -> np.ndarray:
    """TM-4741 p. 8 as printed: log₂ in the first logarithmic term (c_li = 1)."""
    oma = 1.0 - a
    g = -(a * a * (0.5 * math.log(a) - 0.25) + 0.25) / oma if a > 0 else -0.25
    h = (0.5 * oma**2 * math.log(oma) - 0.25 * oma**2) / oma + g
    amx, omx = a - x, 1.0 - x
    with np.errstate(divide="ignore", invalid="ignore"):
        t1 = np.where(amx == 0, 0.0, 0.5 * amx**2 * np.log2(np.abs(amx)))
        t2 = np.where(omx == 0, 0.0, 0.5 * omx**2 * np.log(omx))
        t4 = np.where(x == 0, 0.0, x * np.log(x))
    br = t1 - t2 + 0.25 * omx**2 - 0.25 * amx**2
    return (br / oma - t4 + g - h * x) / (2.0 * math.pi * (a + 1.0))


@pytest.mark.parametrize("a", [0.0, 0.4])
def test_erratum_natural_log_in_a_series_mean_line(a: float) -> None:
    """ln (R824 eq. on p. 8; TM X-3284 listing) reproduces R824's tables; TM-4741's log₂ does not."""
    table = next(t for t in R824_M["tables"] if t["a"] == a)
    x = np.array(table["x_percent"]) / 100.0
    y_ref = np.array(table["y_percent"]) / 100.0
    good = np.max(np.abs(mean_line_a(x, a, 1.0)[0] - y_ref))
    bad = np.max(np.abs(_tm4741_printed_a_line(x, a) - y_ref))
    assert good <= 1e-5
    assert bad > 100 * 1e-5


def test_erratum_16_series_mean_line() -> None:
    """TM-4741 p. 8 prints y = c_li/(4π)(1-x)² ln(1-x) for the 16-series (a = 1) line.

    That form is negative on (0, 1) and fails R824's a = 1.0 table; the TM X-3284 listing form
    -c_li/(4π)[(1-x)ln(1-x) + x ln x] reproduces it and is the a → 1 limit of the general line.
    """
    table = next(t for t in R824_M["tables"] if t["a"] == 1.0)
    x = np.array(table["x_percent"]) / 100.0
    y_ref = np.array(table["y_percent"]) / 100.0
    with np.errstate(divide="ignore", invalid="ignore"):
        printed = np.where(x < 1, (1 - x) ** 2 * np.log(1 - x), 0.0) / (4 * math.pi)
    assert np.all(printed[1:-1] < 0.0)
    assert np.max(np.abs(printed - y_ref)) > 0.01
    y = mean_line_a(x, 1.0, 1.0)[0]
    assert np.max(np.abs(y - y_ref)) <= 2.5e-5
    near = mean_line_a(x, 1.0 - 1e-7, 1.0)[0]
    assert np.max(np.abs(near - y)) < 1e-5


# ------------------------------------------------------------------------------------------
# Invariants
# ------------------------------------------------------------------------------------------
@pytest.mark.parametrize("family", FAMILIES)
def test_symmetric_section_invariants(family: str) -> None:
    sec = naca6_section(family, 0.12, stations=120)
    np.testing.assert_array_equal(sec.lower[:, 0], sec.upper[:, 0])
    np.testing.assert_array_equal(sec.lower[:, 1], -sec.upper[:, 1])
    assert sec.upper[0, 1] == 0.0 and sec.upper[-1, 1] == 0.0
    tf = thickness_form(family, 0.12)
    xs = np.linspace(tf.x_max_thickness - 1e-3, tf.x_max_thickness + 1e-3, 2001)
    assert 2.0 * np.max(tf.half_thickness(xs)[0]) == pytest.approx(0.12, rel=1e-9)
    assert 2.0 * tf.half_thickness(tf.x_max_thickness)[0][0] == pytest.approx(
        0.12, rel=TOL_ANALYTIC
    )
    assert np.all(sec.upper[1:-1, 1] > 0.0)
    assert tf.iterations <= 20 and tf.tm4741_iterations <= 10


def test_thickness_scales_monotonically_and_ordinates_are_smooth() -> None:
    x = np.linspace(0.0, 1.0, 401)
    prev = None
    for t in (0.06, 0.09, 0.12, 0.15, 0.18, 0.21):
        y = thickness_form("64", t).half_thickness(x)[0]
        if prev is not None:
            assert np.all(y[1:-1] > prev[1:-1])
        prev = y
        d2 = np.diff(y, 2)[20:-20]
        assert np.max(np.abs(np.diff(d2))) < 1e-5  # no wiggles from the ψ/ε interpolation


@pytest.mark.parametrize(
    ("family", "lines"), [("64", [(1.0, 0.4)]), ("65", [(0.5, 0.2), (1.0, 0.2)])]
)
def test_camber_combination_invariants(family: str, lines: list[tuple[float, float]]) -> None:
    x = np.linspace(0.0, 1.0, 101)
    sec = naca6_section(family, 0.15, lines, stations=x)
    yt = thickness_form(family, 0.15).half_thickness(x)[0]
    yc = sum(mean_line_a(x, a, cl)[0] for a, cl in lines)
    mid = 0.5 * (sec.upper + sec.lower)
    np.testing.assert_allclose(mid[:, 0], x, atol=TOL_ANALYTIC)
    np.testing.assert_allclose(mid[:, 1], yc, atol=TOL_ANALYTIC)
    half = 0.5 * np.hypot(*(sec.upper - sec.lower).T)
    np.testing.assert_allclose(half, yt, atol=TOL_ANALYTIC)


@pytest.mark.parametrize("a", [0.0, 0.3, 0.5, 0.8, 1.0])
def test_mean_line_linear_in_design_lift_and_closed(a: float) -> None:
    x = np.linspace(0.0, 1.0, 201)
    y1, s1 = mean_line_a(x, a, 1.0)
    y3, s3 = mean_line_a(x, a, 0.3)
    np.testing.assert_allclose(y3, 0.3 * y1, atol=TOL_ANALYTIC)
    fin = np.isfinite(s1)
    np.testing.assert_allclose(s3[fin], 0.3 * s1[fin], atol=TOL_ANALYTIC)
    assert abs(y1[0]) < TOL_ANALYTIC and abs(y1[-1]) < TOL_ANALYTIC
    # slope is the derivative of the ordinate (central differences, interior)
    xi = np.linspace(0.05, 0.95, 37)
    xi = xi[np.abs(xi - a) > 0.02]
    h = 1e-6
    fd = (mean_line_a(xi + h, a, 1.0)[0] - mean_line_a(xi - h, a, 1.0)[0]) / (2 * h)
    np.testing.assert_allclose(mean_line_a(xi, a, 1.0)[1], fd, atol=1e-8)


def test_6a_mean_line_switch_point() -> None:
    assert 0.874 < SIX_A_SWITCH_X < 0.875
    s = n6.SIX_A_MODIFIED_FACTOR * mean_line_a(SIX_A_SWITCH_X, 0.8, 1.0)[1][0]
    assert s == pytest.approx(-n6.SIX_A_TE_SLOPE, abs=1e-12)
    y, slope = mean_line_6a_modified(np.array([0.9, 0.95, 1.0]), 0.5)
    np.testing.assert_allclose(y, 0.5 * n6.SIX_A_TE_SLOPE * np.array([0.1, 0.05, 0.0]), atol=1e-15)
    np.testing.assert_allclose(slope, -0.5 * n6.SIX_A_TE_SLOPE)


# ------------------------------------------------------------------------------------------
# API
# ------------------------------------------------------------------------------------------
def test_designations() -> None:
    x = np.linspace(0, 1, 21)
    ref = naca6_section("64", 0.12, [(1.0, 0.2)], stations=x)
    for d in ("64-212", "NACA 64_1-212", "64,1-212", "64₁-212", "naca 64-212 a=1.0"):
        np.testing.assert_array_equal(naca6(d, stations=x).upper, ref.upper)
    np.testing.assert_array_equal(
        naca6("65-415 a=0.5", stations=x).upper,
        naca6_section("65", 0.15, [(0.5, 0.4)], stations=x).upper,
    )
    np.testing.assert_array_equal(
        naca6("64A210", stations=x).upper, naca6a_section("64A", 0.10, 0.2, stations=x).upper
    )
    np.testing.assert_array_equal(
        naca6("66-012", stations=x).upper, naca6_section("66", 0.12, stations=x).upper
    )
    for bad in ("2412", "68-012", "64A", "64-2120"):
        with pytest.raises(ValueError):
            naca6(bad)
    with pytest.raises(ValueError):
        naca6a_section("64", 0.1, 0.2)
    with pytest.raises(ValueError):
        thickness_form("62", 0.1)


@pytest.mark.parametrize("designation", ["64A004", "64-012 a=0.5", "63A010"])
def test_zero_design_lift_is_finite_and_symmetric(designation: str) -> None:
    sec = naca6(designation)
    assert np.all(np.isfinite(sec.upper)) and np.all(np.isfinite(sec.lower))
    np.testing.assert_array_equal(sec.lower[:, 1], -sec.upper[:, 1])
    for a in (0.0, 0.5, 1.0):
        y, s = mean_line_a(np.array([0.0, 0.5, 1.0]), a, 0.0)
        assert np.all(y == 0.0) and np.all(s == 0.0)


def test_warnings_and_error_records() -> None:
    sec = naca6("64A004")
    assert any("6-21 %" in w for w in sec.warnings)
    assert any("6A" in w and "0.95" in w for w in sec.warnings)
    assert naca6("64-012").warnings == ()
    quantities = {e.quantity: e for e in sec.numerical_error}
    assert set(quantities) == {"thickness_ratio", "ordinate", "ordinate_data_rounding_bound"}
    assert quantities["thickness_ratio"].value <= 1e-12
    assert quantities["ordinate"].value < 1e-6
    assert "NASA-TMX3069" in sec.sources and "NACA-R824" in sec.sources


if __name__ == "__main__":  # pragma: no cover - regeneration helper
    import sys

    if "--record" in sys.argv:
        (FIX / "recorded_exceedances.json").write_text(
            json.dumps(record_exceedances(), indent=1) + "\n"
        )
