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
    spec = importlib.util.spec_from_file_location(f"aeroforge_bench_{name}", BENCH / f"{name}.py")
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
    assert s["n"] == 3  # the non-finite prediction is excluded, not counted as zero error
    assert s["bias"] == pytest.approx(0.0)
    assert s["rms"] == pytest.approx(math.sqrt((0.01 + 0.09 + 0.04) / 3))
    assert s["max_abs"] == pytest.approx(0.3)
    assert s["frac_within_meas_uncertainty"] == pytest.approx(2 / 3)
    assert score.stats([]) == {"n": 0}
    assert "frac_within_meas_uncertainty" not in score.stats([_pt(0.1)])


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
