"""#241: section characteristics from a sweep with missing (non-converged) angles, under the
rules of docs/modules/benchmarks.md "Incomplete sweeps"."""

from __future__ import annotations

import importlib.util
import math
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
BENCH = ROOT / "validation" / "benchmarks"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(f"aeroforge_validation_{name}_is",
                                                  BENCH / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    sys.path.insert(0, str(BENCH))
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.path.remove(str(BENCH))
    return mod


score = _load("score")
bl = score.bl
NAMES = ("alpha_l0", "cl_alpha", "cl_max", "cd_min", "cl_opt", "cm_ac", "x_ac_ahead")


def _cl(a):  # linear to 12 deg, maximum 0.1 (14.5 + 2) - 0.02 * 2.5^2 at 14.5 deg
    return 0.1 * (a + 2.0) - 0.02 * np.maximum(a - 12.0, 0.0) ** 2


def _run(missing=()):
    def run(_sid, _view, st):
        a = np.degrees(st["alpha"])
        cl, cd = _cl(a), 0.006 + 1e-4 * (a - 1.0) ** 2
        cm = -0.05 + 0.02 * cl
        bad = np.isin(np.round(a, 3), np.round(missing, 3))
        cl, cd, cm = (np.where(bad, np.nan, v) for v in (cl, cd, cm))
        return {"cl": cl, "cd": cd, "cm": cm}
    return run


def _sc(missing=()):
    return score.section_characteristics("fake", {}, 6e6, 0.0, _run(missing))


def test_complete_sweep_is_unchanged():
    r = _sc()
    assert r["missing_alpha_deg"] == [] and r["refused"] == {}
    assert r["alpha_l0"] == pytest.approx(-2.0) and r["cl_alpha"] == pytest.approx(0.1)
    assert r["cm_ac"] == pytest.approx(-0.05) and r["x_ac_ahead"] == pytest.approx(2.0)
    assert r["cd_min"] == pytest.approx(0.006) and r["cl_opt"] == pytest.approx(0.3)
    assert r["cl_max"] == pytest.approx(_cl(14.5))


def test_isolated_missing_angles_are_reported_and_the_rest_scored():
    r = _sc(missing=(-6.5, 3.0, 6.25, 20.0))
    assert r["missing_alpha_deg"] == [-6.5, 3.0, 6.25, 20.0] and r["refused"] == {}
    assert r["cl_alpha"] == pytest.approx(0.1) and r["alpha_l0"] == pytest.approx(-2.0)
    assert all(math.isfinite(r[k]) for k in NAMES)


@pytest.mark.parametrize("n, refused", [(6, False), (7, True)])
def test_rule_1_coverage(n, refused):
    miss = tuple(-9.0 + 4.0 * i for i in range(n))  # isolated, 4 deg apart
    r = _sc(missing=miss)
    assert all(math.isnan(r[k]) for k in NAMES) is refused
    if refused:
        assert all(v.startswith("rule 1") for v in r["refused"].values())


def test_rule_2_two_consecutive_missing_angles():
    r = _sc(missing=(20.0, 20.25))
    assert all(math.isnan(r[k]) for k in NAMES)
    assert set(r["refused"]) == set(NAMES)
    assert all(v.startswith("rule 2") for v in r["refused"].values())


def test_rule_3_zero_crossing_must_be_between_adjacent_converged_angles():
    r = _sc(missing=(-2.0,))  # the crossing is then bracketed by -2.25 and -1.75
    for k in ("alpha_l0", "cm_ac", "cl_alpha", "x_ac_ahead"):
        assert math.isnan(r[k]) and r["refused"][k].startswith("rule 3")
    for k in ("cd_min", "cl_opt", "cl_max"):
        assert math.isfinite(r[k])


@pytest.mark.parametrize("miss, refused", [((-1.0, 0.0, 5.0), True), ((-1.0, 5.0), False)])
def test_rule_4_fit_window_coverage(miss, refused):
    r = _sc(missing=miss)  # window [-4, 6]
    assert math.isfinite(r["alpha_l0"])
    for k in ("cl_alpha", "x_ac_ahead"):
        assert math.isnan(r[k]) is refused
        assert (k in r["refused"]) is refused


@pytest.mark.parametrize("miss, cd_ok, clmax_ok", [
    ((1.75,), False, True),     # 0.75 deg from the c_d minimum at 1 deg
    ((2.25,), True, True),      # 1.25 deg from it
    ((15.5,), True, False),     # 1.0 deg from the c_l maximum at 14.5 deg (inclusive)
    ((15.75,), True, True),
])
def test_rule_5_no_missing_angle_near_an_extremum(miss, cd_ok, clmax_ok):
    r = _sc(missing=miss)
    assert math.isfinite(r["cd_min"]) is cd_ok and math.isfinite(r["cl_opt"]) is cd_ok
    assert math.isfinite(r["cl_max"]) is clmax_ok
    assert math.isfinite(r["alpha_l0"]) and math.isfinite(r["cl_alpha"])


def test_refused_values_are_failed_points_with_the_missing_angles():
    case = bl.load_case(bl.CASES_DIR / "jacobs1937.naca2412.vdt.json")
    hi = next(d for d in case["measurements"] if d["id"] == "naca2412.re-8.240e6")
    sc, ref, _ = score.score_section_scalars("fake", case, hi, _run(missing=(-2.0, 10.0)))
    pts = {p["quantity"]: p for p in sc + ref}
    a = pts["alpha_l0"]
    assert math.isnan(a["predicted"]) and math.isnan(a["error"])
    assert a["refused"].startswith("rule 3") and a["missing_alpha_deg"] == [-2.0, 10.0]
    assert math.isfinite(pts["cd_min"]["predicted"]) and "refused" not in pts["cd_min"]
    st = score.stats(sc)
    assert st["n_non_finite"] == 2  # alpha_l0 and cm_ac: counted, not dropped


def test_summary_reports_the_missing_angles_and_refused_characteristics():
    case = bl.load_case(bl.CASES_DIR / "jacobs1937.naca2412.vdt.json")
    hi = next(d for d in case["measurements"] if d["id"] == "naca2412.re-8.240e6")
    sc, ref, _ = score.score_section_scalars("fake", case, hi, _run(missing=(-2.0, 10.0)))
    md = score.summary_md({"s": sc}, {"date_utc": "d", "git_sha": "x", "python": "3",
                                      "solver_versions": {"s": "1"}, "skipped": [],
                                      "scorer_choices": {}}, {"s": ref})
    sec = md.split("### Incomplete section sweeps", 1)[1]
    row = next(ln for ln in sec.splitlines() if ln.startswith(f"| {case['id']} |"))
    assert "| -2, 10 |" in row and "alpha_l0 (rule 3" in row and "cm_ac (rule 3" in row
    assert "cd_min" not in row
    complete = score.score_section_scalars("fake", case, hi, _run())[0]
    md = score.summary_md({"s": complete}, {"date_utc": "d", "git_sha": "x", "python": "3",
                                            "solver_versions": {"s": "1"}, "skipped": [],
                                            "scorer_choices": {}})
    assert "Incomplete section sweeps" not in md
