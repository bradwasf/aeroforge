"""Tests for the benchmark scoring harness (validation/benchmarks/score.py).

Statistics and regime tagging are checked on hand-computed inputs. The driver is checked with a
fake registry whose only adapter is unavailable: every case must be recorded as a skip with the
reason, and nothing may be scored. One real NeuralFoil polar is run when the ``aero`` extra is
installed.
"""

from __future__ import annotations

import importlib.util
import json
import math
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
BENCH = ROOT / "validation" / "benchmarks"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(f"aeroforge_validation_{name}", BENCH / f"{name}.py")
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


@pytest.mark.parametrize(
    ("re", "band"),
    [(5e5, "Re<1e6"), (1e6, "1e6<=Re<3e6"), (2.99e6, "1e6<=Re<3e6"), (3e6, "3e6<=Re<1e7"),
     (1e7, "Re>=1e7"), (1.89e7, "Re>=1e7")],
)
def test_re_band_edges(re, band):
    assert score.re_band(re) == band


@pytest.mark.parametrize(
    ("a", "band"),
    [(0.0, "|a|<=4"), (-4.0, "|a|<=4"), (4.01, "4<|a|<=8"), (8.0, "4<|a|<=8"),
     (-10.0, "8<|a|<=12"), (12.0, "8<|a|<=12"), (19.25, "|a|>12")],
)
def test_alpha_band_edges(a, band):
    assert score.alpha_band(a) == band


def test_zero_crossing_and_fit():
    x = np.arange(-6.0, 10.0, 1.0)
    y = 0.1 * (x + 2.3)
    assert score.zero_crossing(x, y) == pytest.approx(-2.3)
    assert score.linear_fit(x, y) == pytest.approx((0.1, 0.23))
    assert math.isnan(score.zero_crossing(x, y + 5.0))
    assert math.isnan(score.interp_at(float("nan"), x, y))


def _pt(err, u=None, **tags):
    return {"case": "c", "dataset": "d", "quantity": "cl", "measured": 1.0,
            "predicted": 1.0 + err, "error": err, "u_measured": u, "tags": tags}


def test_stats_hand_computed():
    pts = [_pt(0.1, 0.05), _pt(-0.3, 0.5), _pt(0.2, 0.25), _pt(float("nan"), 1.0)]
    s = score.stats(pts)
    assert s["n"] == 3  # the non-finite prediction is excluded from bias/RMS, not zero error ...
    assert s["n_non_finite"] == 1  # ... but counted as a failure (defect D7)
    assert s["bias"] == pytest.approx(0.0)
    assert s["rms"] == pytest.approx(math.sqrt((0.01 + 0.09 + 0.04) / 3))
    assert s["max_abs"] == pytest.approx(0.3)
    # within u over the 4 points with a known uncertainty; the failed point counts as outside
    assert s["frac_within_meas_uncertainty"] == pytest.approx(2 / 4)
    assert score.stats([]) == {"n": 0, "n_non_finite": 0, "n_meas_uncertainty_unknown": 0}
    assert "frac_within_meas_uncertainty" not in score.stats([_pt(0.1)])


def test_unknown_measurement_uncertainty_is_indeterminate():
    """D3: unknown measurement uncertainty gives 'indeterminate', never a fraction."""
    s = score.stats([_pt(0.1), _pt(0.0)])
    assert s["n_meas_uncertainty_unknown"] == 2 and "frac_within_meas_uncertainty" not in s
    assert score._within(s) == "indeterminate"
    s = score.stats([_pt(0.1), _pt(0.0, 0.01)])
    assert s["frac_within_meas_uncertainty"] == 1.0
    assert score._within(s) == "1 (u known for 1/2)"
    assert score.meas_u({"kind": "not_stated", "basis": "x"}) == (None, "not_stated")
    assert score.meas_u({"kind": "estimated", "value": 0.2, "basis": "x"}) == (0.2, "estimated")
    assert score.meas_u({"kind": "stated", "value": 0.004, "basis": "x"}) == (0.004, "stated")
    assert score.meas_u(None) == (None, "missing")


def test_failed_predictions_are_reported_in_the_summary():
    pts = [dict(_pt(0.1, 0.5), predicted=float("nan"), error=float("nan")), _pt(0.2, 0.5)]
    md = score.summary_md({"s": pts}, {"date_utc": "d", "git_sha": "x", "python": "3",
                                       "solver_versions": {"s": "1"}, "skipped": [],
                                       "scorer_choices": {}})
    assert "| cl | all | 1 | 1 | 0.2 | 0.2 | 0.2 | 0.5 |" in md


def _fake_section_run(calls):
    def run(_sid, _view, st):
        calls.append(st["reynolds"])
        a = np.degrees(st["alpha"])
        return {"cl": 0.1 * (a + 2.0), "cd": 0.006 + 1e-4 * (a - 1.0) ** 2,
                "cm": -0.05 + 0.002 * 0.1 * (a + 2.0)}
    return run


def test_section_scalars_follow_value_use():
    """D4: only 'scored' values enter the statistics; resolution is never the uncertainty."""
    case = bl.load_case(bl.CASES_DIR / "jacobs1937.naca2412.vdt.json")
    hi = next(d for d in case["measurements"] if d["id"] == "naca2412.re-8.240e6")
    calls: list[float] = []
    sc, ref, uns = score.score_section_scalars("fake", case, hi, _fake_section_run(calls))
    assert calls == [8.24e6]
    assert {p["quantity"] for p in sc} == {"alpha_l0", "cm_ac"}
    assert {p["quantity"] for p in ref} == {"cl_alpha", "cl_max", "cl_opt", "cd_min", "x_ac_ahead"}
    assert [(u["quantity"], u["use"]) for u in uns] == [("y_ac_above", "not_scored")]
    u = {p["quantity"]: (p["u_measured"], p["u_kind"]) for p in sc + ref}
    # Report 460 accidental + support-interference limits (re-check R-D1)
    assert u["alpha_l0"] == (0.2, "stated") and u["cm_ac"] == (0.004, "stated")
    assert u["cl_alpha"] == (None, "not_stated")
    a = next(p for p in sc if p["quantity"] == "alpha_l0")
    assert a["predicted"] == pytest.approx(-2.0) and a["error"] == pytest.approx(0.0)
    lo = next(d for d in case["measurements"] if d["id"] == "naca2412.re-0.438e6")
    sc, ref, uns = score.score_section_scalars("fake", case, lo, _fake_section_run(calls))
    assert (sc, ref, calls) == ([], [], [8.24e6])  # all excluded: the solver is not even run
    assert {u["use"] for u in uns} == {"excluded"} and len(uns) == 5


def test_scaled_wing_case_scales_every_length():
    case = bl.load_case(bl.CASES_DIR / "neely1947.wing-2.5-8-44.16.json")
    big = score.scaled_wing_case(case, 2.0)
    g0, g1 = case["geometry"], big["geometry"]
    for s0, s1 in zip(g0["sections"], g1["sections"], strict=True):
        for k in ("y_m", "x_le_m", "z_le_m", "chord_m"):
            assert s1[k] == pytest.approx(2.0 * s0[k])
        assert s1["twist_deg"] == s0["twist_deg"]
    r0, r1 = g0["reference"], g1["reference"]
    assert r1["area_m2"] == pytest.approx(4.0 * r0["area_m2"])
    assert (r1["span_m"], r1["chord_m"]) == pytest.approx((2 * r0["span_m"], 2 * r0["chord_m"]))
    assert r1["moment_ref_m"] == pytest.approx([2 * x for x in r0["moment_ref_m"]])
    assert case["geometry"]["reference"]["chord_m"] == r0["chord_m"]  # original untouched


def _fake_wing_run(calls):
    """Stand-in 3-D solver that reports Re on c_ref and Mach the way the ASB adapters do."""
    nu = score._nu_sea_level()
    from aeroforge.solvers.aero._asb import atmosphere

    a_snd = atmosphere(0.0).speed_of_sound()

    def run(_sid, view, st):
        v = st["conditions"][0]["velocity"]
        c_ref = (view["airplane"].c_ref if "airplane" in view  # AVL: canonical model
                 else view["aircraft"].geometry.reference.chord)
        re = v * c_ref / nu
        calls.append((re, v / a_snd))
        al = np.degrees([c["alpha"] for c in st["conditions"]])
        cl = 0.08 * (al + 3.0)
        return {"CL": cl, "CD": 0.008 + 0.05 * cl**2, "Cm": -0.09 + 0.01 * cl,
                "reynolds_cref": np.full(len(al), re), "mach": np.full(len(al), v / a_snd)}
    return run


@pytest.mark.parametrize("sid", ["asb.liftingline", "asb.vlm"])
def test_wing_is_scored_at_the_test_reynolds_number(sid):
    """D1: every wing run (nominal and both Mach bounds) is at the test Re on the M.A.C."""
    pytest.importorskip("aerosandbox")
    case = bl.load_case(bl.CASES_DIR / "neely1947.wing-2.5-8-44.16.json")
    calls: list[tuple[float, float]] = []
    sc, ref, uns = score.score_wing(sid, case, _fake_wing_run(calls))
    assert [m for _, m in calls] == pytest.approx([score.WING_MACH, 0.06, 0.25])
    assert all(r == pytest.approx(4.32e6, rel=1e-9) for r, _ in calls)
    assert ref == [] and sc
    for p in sc:
        assert p["reynolds_solver"] == pytest.approx(p["reynolds"], rel=1e-9)
        assert p["mach_solver"] == pytest.approx(score.WING_MACH)
        assert p["mach_test"] is None and p["mach_test_bounds"] == [0.06, 0.25]
        assert set(p["mach_sensitivity"]) == {"0.06", "0.25"}
        assert p["u_measured"] is None and p["u_kind"] == "not_stated"
        assert 1.8 < p["length_scale"] < 2.8  # the old sea-level run was at 1/k of the test Re
    a0 = next(p for p in sc if p["quantity"] == "alpha_L0")
    assert a0["predicted"] == pytest.approx(-3.0)
    na = {u["quantity"] for u in uns if u["use"] == "not_applicable"}
    assert na == ({"CD_min", "CL_max", "LD_max"} if sid == "asb.vlm" else set())
    assert {u["quantity"] for u in uns if u["use"] == "not_scored"} == {"reynolds_millions"}
    sens = score.mach_sensitivity(sc)
    assert sens["CL_alpha"]["0.25"]["max_abs_shift_from_nominal"] == pytest.approx(0.0, abs=1e-12)


def test_aggregate_groups_by_every_tag():
    pts = [_pt(0.1, stall="pre_stall", re_band="Re<1e6"),
           _pt(0.3, stall="post_stall", re_band="Re<1e6"),
           _pt(0.2, stall="pre_stall")]
    agg = score.aggregate(pts)["cl"]
    assert agg["all"]["n"] == 3
    assert agg["stall"]["pre_stall"]["n"] == 2
    assert agg["stall"]["post_stall"]["bias"] == pytest.approx(0.3)
    assert agg["re_band"]["Re<1e6"]["n"] == 2  # untagged point is not put in a band


class _FakeRegistry:
    """Registry with one adapter that reports itself unavailable."""

    def ids(self):
        return ["neuralfoil"]

    def get(self, _sid):
        return SimpleNamespace(detect=lambda: SimpleNamespace(
            available=False, version=None, reason="neuralfoil not installed (test)"))

    def manifest(self, _sid):
        return SimpleNamespace(analysis_types=("airfoil_polar",))


def test_unavailable_solvers_are_recorded_as_skips(tmp_path, monkeypatch):
    import aeroforge.solvers as solvers

    monkeypatch.setattr(solvers, "default_registry", _FakeRegistry)
    monkeypatch.setattr(solvers, "execute", lambda *a, **k: pytest.fail("must not execute"))
    assert score.main(["--out", str(tmp_path)]) == 0

    run = json.loads((tmp_path / "run.json").read_text())
    skips = run["skipped"]
    planned = {s["solver"] for s in skips if "case" not in s}
    assert planned == set(score.PLANNED_ADAPTERS)

    cases = bl.load_cases()
    active = {c["id"] for c in cases if c["status"] == "active"}
    reference_only = {c["id"] for c in cases if c["status"] != "active"}
    unavailable = {s["case"] for s in skips if s.get("solver") == "neuralfoil"}
    assert unavailable == active
    assert all("neuralfoil not installed (test)" in s["reason"] for s in skips
               if s.get("solver") == "neuralfoil")
    assert {s["case"] for s in skips if "solver" not in s} == reference_only
    assert all(s["reason"] for s in skips)

    assert not list(tmp_path.glob("neuralfoil.json"))  # nothing scored, nothing substituted
    summary = (tmp_path / "summary.md").read_text()
    assert "## Skipped" in summary and "`avl`: adapter not on this branch" in summary


def test_neuralfoil_scores_a_real_polar():
    pytest.importorskip("neuralfoil")
    from aeroforge.solvers import default_registry, execute

    reg = default_registry()
    if not reg.get("neuralfoil").detect().available:
        pytest.skip("neuralfoil adapter unavailable")
    case = bl.load_case(bl.CASES_DIR / "ladson1988.naca0012.m015.free.json")
    ds = next(d for d in case["measurements"] if d["kind"] == "polar")

    pts = score.score_polar("neuralfoil", case, ds,
                            lambda sid, view, st: execute(reg.get(sid), view, st))

    cols = [i for i, c in enumerate(ds["columns"]) if c["quantity"] in ("cl", "cd", "cm_c4")]
    printed = sum(r[i] is not None for r in ds["rows"] for i in cols)  # blank cells are not scored
    assert len(pts) == printed
    assert {p["quantity"] for p in pts} == {"cl", "cd", "cm_c4"}
    assert all(math.isfinite(p["error"]) for p in pts)
    # Symmetric section: measured and predicted c_l are both near zero at alpha = 0.
    at0 = [p for p in pts if p["quantity"] == "cl" and p["alpha_deg"] == 0.0]
    assert at0 and all(abs(p["predicted"]) < 0.02 for p in at0)
    assert {p["tags"]["stall"] for p in pts} <= {"pre_stall", "post_stall"}


def test_canonical_wing_reproduces_the_case_geometry():
    """#62: the canonical two-section wing used for AVL has the case's leading
    edges, chords, twist, reference and NACA 4-digit ordinates at the printed thicknesses."""
    pytest.importorskip("aerosandbox")
    case = bl.load_case(bl.CASES_DIR / "neely1947.wing-2.5-8-44.16.json")
    ac = score.wing_aircraft(case)
    g = case["geometry"]
    (w,) = ac.geometry.wings.values()
    assert w.symmetric and w.role == "main_wing" and len(w.sections) == 2
    for sec, src in zip(w.sections, (g["sections"][0], g["sections"][-1]), strict=True):
        assert list(sec.leading_edge) == pytest.approx([src["x_le_m"], src["y_m"], src["z_le_m"]])
        assert sec.chord == pytest.approx(src["chord_m"])
        assert sec.twist == pytest.approx(math.radians(src["twist_deg"]))
        xy = np.asarray(ac.airfoils[sec.airfoil].coordinates)
        t = float(src["airfoil"]["naca"][2:]) / 100
        # thickness of a NACA 4-digit section: max over x of upper − lower ≈ t (to the sampling)
        assert len(xy) <= 2 * score.AVL_AIRFOIL_POINTS_PER_SIDE + 1  # AVL AIRFOIL ≤ 299 points
        assert float(xy[:, 1].max() - xy[:, 1].min()) == pytest.approx(t, rel=0.15)
    ref = g["reference"]
    assert ac.geometry.reference.area == pytest.approx(ref["area_m2"])
    assert ac.geometry.reference.chord == pytest.approx(ref["chord_m"])


def test_acceptance_applies_the_pre_registered_tolerances():
    pts = [{"quantity": "CL_alpha", "case": "a", "measured": 0.08, "predicted": 0.087,
            "error": 0.007},
           {"quantity": "CL_alpha", "case": "b", "measured": 0.08, "predicted": 0.09,
            "error": 0.01},
           {"quantity": "alpha_L0", "case": "a", "measured": -3.4, "predicted": -3.8,
            "error": -0.4},
           {"quantity": "Cm_L0", "case": "a", "measured": -0.09, "predicted": float("nan"),
            "error": float("nan")}]
    acc = score.acceptance(pts)
    assert acc["CL_alpha"]["n_within"] == 1 and not acc["CL_alpha"]["all_within"]
    assert acc["CL_alpha"]["cases"][0]["tol"] == pytest.approx(0.008)  # 10 % of measured
    assert acc["alpha_L0"]["all_within"]  # 0.4° ≤ 0.5°
    assert not acc["Cm_L0"]["all_within"]  # NaN is never within
    assert "dCm_dCL_L0" not in acc
    assert score.ACCEPTANCE_TOL == {"CL_alpha": ("rel", 0.10), "alpha_L0": ("abs", 0.5),
                                    "Cm_L0": ("abs", 0.025), "dCm_dCL_L0": ("abs", 0.03)}
