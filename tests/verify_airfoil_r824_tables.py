"""NACA 4-digit, 5-digit and 16-series generators against printed NACA Report 824 tables.

References (fixtures, transcribed from the page images; NTRS 19930090976, PDF SHA-256 in the
fixtures):

* ``r824_four_digit_sixteen_thickness.json``: Supplementary data I, NACA 0006-0024 basic
  thickness forms (printed pp. 70-72) and NACA 16-006-16-021 (pp. 73-74).
* ``r824_four_five_digit_mean_lines.json``: Supplementary data II, mean lines 62-67 (pp. 90-91)
  and 210-250 (pp. 92-93).

Tolerances (fixed before the comparisons were run; chord units):

* ``T_PRINT`` = half a unit of the printed last digit (0.001 % c -> 5e-6 c; slopes printed to
  5 decimals -> 5e-6). A table that is the rounded defining equation meets it everywhere.
* Pass criterion ``T_TABLE``, which adds the tables' own a-priori error:

  - 4-digit thickness: 5e-6 + (t/0.2)·5.3e-6. A table derived by scaling the 20 % basic
    ordinates of NACA Report 460 Fig. 1 (printed to 0.001 %, and 0.24e-6 c off at x = 0.05)
    inherits their rounding times t/0.2.
  - Mean lines: 1.5 printed units (1.5e-5), for the last-digit errors of hand-computed tables
    (one unit is seen in Report 460 Fig. 1 at x = 5 %, in Report 824's a = 0.5 table and in
    NACA TN 1546 Table II).
  - 16-series: 1.5 printed units (1.5e-5), as for the mean lines. The printed LE radii are
    0.4889 t², whereas NASA TM-4741's a0 = 0.2969·4/6 gives 0.48973 t²; an oracle using the
    a0 implied by the printed radius (a0 = 0.2·sqrt(2ρ)/t) misses the tables by more (up to
    2.6e-5 c on 16-021) than the TM-4741 constant does, so the printed radius does not explain
    the ≈1-unit scatter. The radius-implied variant is kept only as a printed diagnostic.

The oracles here are written from the defining equations (NACA Report 460 thickness; Report
460/824 4-digit mean line; Report 537 5-digit lines with its Table I m and k1; NASA TM-4741
4-digit-modified conditions) and do not call the code under test.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pytest

from aeroforge.airfoil.families.naca_modified import naca16_section
from aeroforge.geometry.airfoil import naca4_camber, naca5_camber, naca_thickness

FIX = Path(__file__).resolve().parent / "fixtures" / "airfoil"
THICK = json.loads((FIX / "r824_four_digit_sixteen_thickness.json").read_text())
MEAN = json.loads((FIX / "r824_four_five_digit_mean_lines.json").read_text())

T_PRINT = 5e-6 + 1e-12
T_MEAN = 1.5e-5
T_16 = 1.5e-5

# Report 537 Table I, simple mean lines: line -> (m, k1)
R537 = {"210": (0.0580, 361.4), "220": (0.1260, 51.64), "230": (0.2025, 15.957),
        "240": (0.2900, 6.643), "250": (0.3910, 3.230)}


def _tables(family: str) -> list[dict]:
    return [t for t in THICK["tables"] if t["family"] == family]


def _xy(t: dict) -> tuple[np.ndarray, np.ndarray]:
    x = np.array(t["x_percent"], dtype=float) / 100.0
    y = np.array([np.nan if v is None else v for v in t["y_percent"]], dtype=float) / 100.0
    keep = np.isfinite(y)
    return x[keep], y[keep]


# ------------------------------------------------------------------------------------------
# Oracles (from the reports; independent of aeroforge)
# ------------------------------------------------------------------------------------------
def oracle_r460_thickness(x: np.ndarray, t: float) -> np.ndarray:
    """NACA Report 460 p. 4: ±y_t = (t/0.20)(0.29690√x − 0.12600x − 0.35160x² + 0.28430x³
    − 0.10150x⁴)."""
    return t / 0.2 * (0.2969 * np.sqrt(x) - 0.126 * x - 0.3516 * x**2 + 0.2843 * x**3
                      - 0.1015 * x**4)


def oracle_four_digit_line(x: np.ndarray, m: float, p: float) -> tuple[np.ndarray, np.ndarray]:
    """Report 460 p. 5: y_c = m/p²(2px − x²) ahead of p, m/(1−p)²((1−2p) + 2px − x²) aft."""
    f = x < p
    y = np.where(f, m / p**2 * (2 * p * x - x**2), m / (1 - p) ** 2 * (1 - 2 * p + 2 * p * x - x**2))
    s = np.where(f, 2 * m / p**2 * (p - x), 2 * m / (1 - p) ** 2 * (p - x))
    return y, s


def oracle_five_digit_line(x: np.ndarray, line: str) -> tuple[np.ndarray, np.ndarray]:
    """Report 537 p. 521: y_c = k1/6 (x³ − 3mx² + m²(3−m)x) for x < m, k1 m³/6 (1−x) aft."""
    m, k1 = R537[line]
    f = x < m
    y = np.where(f, k1 / 6 * (x**3 - 3 * m * x**2 + m * m * (3 - m) * x), k1 / 6 * m**3 * (1 - x))
    s = np.where(f, k1 / 6 * (3 * x**2 - 6 * m * x + m * m * (3 - m)), -k1 / 6 * m**3)
    return y, s


def oracle_four_modified(x: np.ndarray, t: float, a0: float, m: float = 0.5,
                         d1: float = 0.465) -> np.ndarray:
    """NASA TM-4741 pp. 3-4 4-digit-modified form, own solve of the defining conditions.

    At t = 0.2: front a0√x + a1x + a2x² + a3x³; aft d0 + d1(1−x) + d2(1−x)² + d3(1−x)³ with
    d0 = 0.002; y(m) = 0.1 and y'(m) = 0 on both pieces; y'' continuous at m.
    """
    u = 1.0 - m
    # aft: d2 u² + d3 u³ = 0.1 − d0 − d1 u ; −(d1 + 2 d2 u + 3 d3 u²) = 0
    d0 = 0.002
    d2, d3 = np.linalg.solve([[u**2, u**3], [2 * u, 3 * u**2]], [0.1 - d0 - d1 * u, -d1])
    ypp = 2 * d2 + 6 * d3 * u  # d²/dx² of the aft piece at m (two sign flips cancel)
    # front: a1 m + a2 m² + a3 m³ = 0.1 − a0√m ; a1 + 2a2 m + 3a3 m² = −a0/(2√m);
    #        2a2 + 6a3 m = ypp + a0/(4 m^1.5)
    r = math.sqrt(m)
    a1, a2, a3 = np.linalg.solve(
        [[m, m**2, m**3], [1.0, 2 * m, 3 * m**2], [0.0, 2.0, 6 * m]],
        [0.1 - a0 * r, -a0 / (2 * r), ypp + a0 / (4 * m * r)],
    )
    x = np.asarray(x, dtype=float)
    front = a0 * np.sqrt(x) + a1 * x + a2 * x**2 + a3 * x**3
    aft = d0 + d1 * (1 - x) + d2 * (1 - x) ** 2 + d3 * (1 - x) ** 3
    return t / 0.2 * np.where(x <= m, front, aft)


A0_TM4741_I4 = 0.2969 * 4.0 / 6.0


def _a0_from_radius(rho: float, t: float) -> float:
    """ρ = (a0·t/0.2)²/2  ->  a0 = 0.2·sqrt(2ρ)/t."""
    return 0.2 * math.sqrt(2.0 * rho) / t


# ------------------------------------------------------------------------------------------
# Transcription QA (independent of the code): every table is the t = 0.12 table scaled
# ------------------------------------------------------------------------------------------
@pytest.mark.parametrize("family", ["4-digit", "16-series"])
def test_transcription_inter_table_consistency(family):
    ts = _tables(family)
    ref = next(t for t in ts if abs(t["thickness"] - 0.12) < 1e-12)
    yr = np.array([np.nan if v is None else v for v in ref["y_percent"]]) / 0.12
    for t in ts:
        y = np.array([np.nan if v is None else v for v in t["y_percent"]])
        tol = 0.001 + 0.001 * t["thickness"] / 0.12 + 2 * 0.00053 * t["thickness"] / 0.2
        assert np.nanmax(np.abs(y - yr * t["thickness"])) <= tol, t["name"]


# ------------------------------------------------------------------------------------------
# NACA 4-digit thickness forms
# ------------------------------------------------------------------------------------------
def four_digit_thickness_deviations() -> list[dict]:
    out = []
    for t in _tables("4-digit"):
        x, y = _xy(t)
        tc = t["thickness"]
        code = naca_thickness(x, tc)
        dev = code - y
        out.append({"name": t["name"], "t": tc, "x": x, "dev": dev,
                    "t_table": 5e-6 + tc / 0.2 * 5.3e-6 + 1e-12,
                    "code_vs_oracle": float(np.max(np.abs(code - oracle_r460_thickness(x, tc))))})
    return out


# Reference findings (recorded after the first run; transcriptions re-read on zoomed page
# images and confirmed; the code equals the Report 460 equation to < 1e-16 at every station).
R824_THICKNESS_FINDINGS = {
    "NACA 0008": "max |Δ| 8.47e-6 c at x = 10 % (printed 3.121, equation 3.12185) > T_table "
                 "7.12e-6; 5 stations over half a printed unit",
    "NACA 0010": "max |Δ| 1.16e-5 c at x = 40 % (printed 4.837, equation 4.83584) > T_table "
                 "7.65e-6; also 80 % (2.187 vs 2.18593); 8 stations over half a printed unit",
}
#: code − table (c) at the stations beyond half a printed unit, as measured on the first run
#: (pinned to ±1e-9, so a change of the code towards or away from the table fails)
R824_THICKNESS_PINNED = {
    "NACA 0008": {5.0: 7.9046e-6, 10.0: 8.4695e-6, 15.0: -5.5985e-6, 60.0: -7.5396e-6,
                  95.0: 7.0609e-6},
    "NACA 0010": {2.5: 9.3322e-6, 15.0: -6.9982e-6, 20.0: -7.1417e-6, 25.0: -9.6484e-6,
                  30.0: -5.6113e-6, 40.0: -1.15763e-5, 80.0: -1.06835e-5, 90.0: -5.6894e-6},
}


def _four_digit_param(name: str):
    if name in R824_THICKNESS_FINDINGS:
        return pytest.param(name, marks=pytest.mark.xfail(strict=True, reason=(
            "reference finding (not an implementation defect): the R824 table deviates from "
            "the NACA Report 460 equation: " + R824_THICKNESS_FINDINGS[name])))
    return name


@pytest.mark.parametrize("name", [_four_digit_param(t["name"]) for t in _tables("4-digit")])
def test_four_digit_thickness_matches_r824(name):
    r = next(r for r in four_digit_thickness_deviations() if r["name"] == name)
    assert r["code_vs_oracle"] <= 1e-15
    worst = float(np.max(np.abs(r["dev"])))
    assert worst <= r["t_table"], f"{name}: max |Δ| {worst:.3e} > {r['t_table']:.3e}"


# ------------------------------------------------------------------------------------------
# mean lines 62-67 and 210-250
# ------------------------------------------------------------------------------------------
def mean_line_deviations() -> list[dict]:
    out = []
    for ln in MEAN["lines"]:
        x = np.array(ln["x_percent"]) / 100.0
        y = np.array(ln["y_percent"]) / 100.0
        s = np.array(ln["slope"], dtype=float)
        if "m" in ln:
            yc, sc = naca4_camber(x, ln["m"], ln["p"])
            yo, so = oracle_four_digit_line(x, ln["m"], ln["p"])
        else:
            yc, sc = naca5_camber(x, ln["line"])
            yo, so = oracle_five_digit_line(x, ln["line"])
        out.append({"name": ln["name"], "x": x, "dy": yc - y, "ds": sc - s,
                    "code_vs_oracle": float(max(np.max(np.abs(yc - yo)), np.max(np.abs(sc - so))))})
    return out


def test_four_digit_thickness_findings_are_pinned():
    """The table deviations beyond half a printed unit are exactly the recorded ones."""
    for r in four_digit_thickness_deviations():
        over = {round(float(x) * 100, 4): float(d) for x, d in zip(r["x"], r["dev"], strict=True)
                if abs(d) > T_PRINT}
        if r["name"] not in R824_THICKNESS_PINNED:
            continue
        pinned = R824_THICKNESS_PINNED[r["name"]]
        assert set(over) == set(pinned), (r["name"], sorted(over))
        for xp, d in pinned.items():
            assert abs(over[xp] - d) <= 1e-9, (r["name"], xp, over[xp])


R824_MEAN_FINDINGS = {
    "NACA mean line 210": (
        "y_c at x = 1.25 % printed .596 % c, Report 537 equation with Table I m = 0.0580, "
        "k1 = 361.4 gives .59316 (Δ = 2.84e-5 c > 1.5e-5); slope there printed .36236 vs "
        ".36234 from the equation (1.81e-5). No (m, k1) within the printed rounding of Table I reproduces the table "
        "(best 2.80e-5 c, m = 0.058005, k1 = 361.359)"),
}


def _mean_param(name: str):
    if name in R824_MEAN_FINDINGS:
        return pytest.param(name, marks=pytest.mark.xfail(strict=True, reason=(
            "reference finding (not an implementation defect): " + R824_MEAN_FINDINGS[name])))
    return name


@pytest.mark.parametrize("name", [_mean_param(ln["name"]) for ln in MEAN["lines"]])
def test_mean_line_matches_r824(name):
    r = next(r for r in mean_line_deviations() if r["name"] == name)
    assert r["code_vs_oracle"] <= 1e-15
    wy, ws = float(np.max(np.abs(r["dy"]))), float(np.max(np.abs(r["ds"])))
    assert wy <= T_MEAN + 1e-12, f"{name}: y_c max |Δ| {wy:.3e}"
    assert ws <= T_MEAN + 1e-12, f"{name}: slope max |Δ| {ws:.3e}"


def test_mean_line_210_finding_is_pinned():
    r = next(r for r in mean_line_deviations() if r["name"] == "NACA mean line 210")
    i = int(np.argmin(np.abs(r["x"] - 0.0125)))
    assert abs(r["dy"][i] - (-2.842e-5)) <= 1e-8 and abs(r["ds"][i] - (-1.807e-5)) <= 1e-8
    others = np.delete(np.arange(r["x"].size), i)
    assert np.max(np.abs(r["dy"][others])) <= T_MEAN and np.max(np.abs(r["ds"][others])) <= T_MEAN


# ------------------------------------------------------------------------------------------
# 16-series thickness forms
# ------------------------------------------------------------------------------------------
def sixteen_deviations() -> list[dict]:
    out = []
    for t in _tables("16-series"):
        x, y = _xy(t)
        tc = t["thickness"]
        sec = naca16_section(tc, 0.0, stations=x)
        code = sec.upper[:, 1]
        o_tm = oracle_four_modified(x, tc, A0_TM4741_I4)
        a0r = _a0_from_radius(t["le_radius_percent"] / 100.0, tc)
        o_r = oracle_four_modified(x, tc, a0r)
        out.append({"name": t["name"], "t": tc, "x": x, "dev": code - y,
                    "x_err": float(np.max(np.abs(sec.upper[:, 0] - x))),
                    "code_vs_oracle": float(np.max(np.abs(code - o_tm))),
                    "a0_table": a0r, "a0_shift": o_r - o_tm, "oracle_r_dev": o_r - y,
                    "t_table": T_16 + 1e-12})
    return out


@pytest.mark.parametrize("name", [t["name"] for t in _tables("16-series")])
def test_sixteen_series_thickness_matches_r824(name):
    r = next(r for r in sixteen_deviations() if r["name"] == name)
    assert r["x_err"] == 0.0  # symmetric: points at the stations
    assert r["code_vs_oracle"] <= 1e-12, f"code vs TM-4741 oracle {r['code_vs_oracle']:.3e}"
    over = np.abs(r["dev"]) > r["t_table"]
    assert not over.any(), (
        f"{name}: stations over T_table at x = {r['x'][over]}, Δ = {r['dev'][over]}")


if __name__ == "__main__":  # measured values for the validation record
    np.set_printoptions(precision=3, linewidth=140)
    print("4-digit thickness (code − R824), c")
    for r in four_digit_thickness_deviations():
        a = np.abs(r["dev"])
        print(f"  {r['name']}: max {a.max():.3e} at x={r['x'][a.argmax()]:.4f}; "
              f"within T_PRINT {int((a <= T_PRINT).sum())}/{a.size}; T_table {r['t_table']:.2e}; "
              f"code-oracle {r['code_vs_oracle']:.1e}")
    print("mean lines (code − R824)")
    for r in mean_line_deviations():
        ay, as_ = np.abs(r["dy"]), np.abs(r["ds"])
        print(f"  {r['name']}: y max {ay.max():.3e} at x={r['x'][ay.argmax()]:.4f} "
              f"(≤T_PRINT {int((ay <= T_PRINT).sum())}/{ay.size}); slope max {as_.max():.3e} at "
              f"x={r['x'][as_.argmax()]:.4f} (≤T_PRINT {int((as_ <= T_PRINT).sum())}/{as_.size}); "
              f"code-oracle {r['code_vs_oracle']:.1e}")
    print("16-series thickness (code − R824)")
    for r in sixteen_deviations():
        a = np.abs(r["dev"])
        print(f"  {r['name']}: max {a.max():.3e} at x={r['x'][a.argmax()]:.4f}; "
              f"≤T_PRINT {int((a <= T_PRINT).sum())}/{a.size}; ≤T_table "
              f"{int((a <= r['t_table']).sum())}/{a.size}; a0 table {r['a0_table']:.6f} "
              f"(TM-4741 {A0_TM4741_I4:.6f}); max a0 shift {np.abs(r['a0_shift']).max():.2e}; "
              f"table-a0 oracle − R824 max {np.abs(r['oracle_r_dev']).max():.2e}; "
              f"code-oracle {r['code_vs_oracle']:.1e}")
        print("     dev ×1e5:", (r["dev"] * 1e5).round(2))
