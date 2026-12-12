"""Independent verification of the benchmark scorer and stored scores (PR #32).

Tolerances T7-T11 fixed in validation/reports/benchmarks-verification.md §0 before checking.
Statistics are recomputed here with independent code from the stored per-point predictions;
NeuralFoil is re-run directly through AeroSandbox (not through score.py or the adapter).
Confirmed defects were ``xfail(strict=True)`` with their defect ID. After the fixes (schema /2,
re-scored results) D1-D5, D7 and D8 run normally; D6's original test stays a strict xfail because
it encodes the report's former "roughly 4 %" claim, which the data contradict (see its reason).
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
RES = ROOT / "validation" / "benchmarks" / "results"
sys.path.insert(0, str(ROOT / "validation" / "benchmarks"))

import benchlib as bl  # noqa: E402

# Scope: the 14 cases this verification (PR #32, 2026-12-10) covered. Cases added later are
# outside it: they are listed in LATER_CASES with the checks they do have, so adding a case is a
# deliberate update here rather than a silent change of what was verified.
VERIFIED_CASE_IDS = frozenset({
    "jacobs1937.naca0012.vdt", "jacobs1937.naca23012.vdt", "jacobs1937.naca2412.vdt",
    "jacobs1937.naca4412.vdt", "ladson1988.naca0012.m015.free", "ladson1988.naca0012.m015.grit80",
    "neely1947.wing-2.5-10-44.20", "neely1947.wing-2.5-12-44.24", "neely1947.wing-2.5-8-44.16",
    "neely1947.wing-2.5-8-44.24", "neely1947.wing-3.5-10-44.18.4", "neely1947.wing-3.5-12-44.22.1",
    "neely1947.wing-3.5-8-44.14.7", "suit1972.navion.flight-derivatives",
})
LATER_CASES = {
    # NASA TP 1538 Table III (feat/military-ref). Not independently verified. Its checks are its
    # own transcription record (OCR cross-check, blind third and 30 % second reads), the
    # validator, tests/test_f16_tp1538.py and crates/aeroforge-dynamics/tests/f16_tp1538.rs.
    "nguyen1979.f16.tp1538-table3": "reference_only aircraft data, not scored by any adapter",
}
ALL_CASES = {c["id"]: c for c in bl.load_cases()}
CASES = {k: c for k, c in ALL_CASES.items() if k in VERIFIED_CASE_IDS}


def _points(solver: str) -> list[dict]:
    """Every compared point: scored and reference-only (the latter in its own list since the
    D4 fix; each point carries its ``use``)."""
    doc = json.loads((RES / f"{solver}.json").read_text(encoding="utf-8"))
    return doc["points"] + doc.get("reference_points", [])


def _st(errs: list[float]) -> tuple[int, float, float, float]:
    n = len(errs)
    return (n, sum(errs) / n, math.sqrt(sum(e * e for e in errs) / n), max(map(abs, errs)))


def _stall_alpha() -> dict[tuple[str, str], float]:
    """Verifier's own stall rule (from docs/modules/benchmarks.md, fixed before scoring):
    pre-stall iff alpha <= alpha of the maximum *measured* c_l in that run."""
    out = {}
    for c in CASES.values():
        for ds in c["measurements"]:
            if ds["kind"] != "polar":
                continue
            q = [col["quantity"] for col in ds["columns"]]
            best = max(ds["rows"], key=lambda r: r[q.index("cl")])
            out[(c["id"], ds["id"])] = best[q.index("alpha")]
    return out


# ---- T7: recompute the reported statistics ----------------------------------------------------

# (quantity, selector, n, bias, rms) as printed in validation/reports/benchmarks.md §4; compared at
# the printed precision (half a unit in the last printed digit). Updated for the revised report
# (D1-D8 fixes): Report 586 rows are now split into scored (R_e >= 1.7 M alpha_l0, cm_ac) and
# reference-only rows (§4.2); the TM-4074 rows are unchanged.
REPORTED_2D = [
    ("cl", "pre", 130, "+0.036", "0.056"), ("cl", "a4", 31, "+0.003", "0.012"),
    ("cl", "a8_12", 27, "+0.059", "0.063"), ("cl", "post", 14, "+0.41", "0.45"),
    ("cd", "pre", 130, "-0.0007", "0.0027"), ("cd", "a4", 31, "-0.0008", "0.0010"),
    ("cd", "post", 11, "-0.20", "0.20"), ("cm_c4", "a4", 31, "-0.0004", "0.0010"),
    ("cm_c4", "pre", 130, "-0.012", "0.022"),
    ("alpha_l0", "scored", 16, "-0.092", "0.125"), ("cm_ac", "scored", 16, "-0.0050", "0.0072"),
    ("cl_alpha", "ref", 21, "+0.0147", "0.0148"), ("cd_min", "ref", 21, "-0.0026", "0.0027"),
    ("cl_max", "ref", 21, "+0.10", "0.17"), ("cl_max", "ref_re_ge3", 13, "+0.021", "0.078"),
    ("cl_max", "ref_re_lt1", 4, "+0.28", "0.30"), ("cl_opt", "ref", 21, "+0.17", "0.26"),
    ("x_ac_ahead", "ref", 20, "-1.1", "1.2"), ("alpha_l0", "ref", 5, "-0.083", "0.099"),
    ("cm_ac", "ref", 4, "-0.0040", "0.0055"),
]


def _hu(s: str) -> float:
    return 0.5 * 10.0 ** -len(s.split(".")[1])


@pytest.mark.parametrize("q,sel,n,bias,rms", REPORTED_2D)
def test_t7_reported_neuralfoil_statistics_recompute(q, sel, n, bias, rms):
    stall = _stall_alpha()
    pts = [p for p in _points("neuralfoil") if p["quantity"] == q]
    pick = {
        "pre": lambda p: p["alpha_deg"] <= stall[(p["case"], p["dataset"])],
        "post": lambda p: p["alpha_deg"] > stall[(p["case"], p["dataset"])],
        "a4": lambda p: abs(p["alpha_deg"]) <= 4.0,
        "a8_12": lambda p: 8.0 < abs(p["alpha_deg"]) <= 12.0,
        "scored": lambda p: p.get("use") == "scored",
        "ref": lambda p: p.get("use") == "reference_only",
        "ref_re_ge3": lambda p: p.get("use") == "reference_only" and p["reynolds"] >= 3e6,
        "ref_re_lt1": lambda p: p.get("use") == "reference_only" and p["reynolds"] < 1e6,
    }[sel]
    got = _st([p["predicted"] - p["measured"] for p in pts if pick(p)])
    assert got[0] == n
    assert abs(got[1] - float(bias)) <= _hu(bias) + 1e-12
    assert abs(got[2] - float(rms)) <= _hu(rms) + 1e-12


def test_t7_stored_statistics_equal_independent_recomputation():
    """Every 'all' block in every results file equals an independent recomputation (1e-9)."""
    for f in RES.glob("*.json"):
        if f.name == "run.json":
            continue
        doc = json.loads(f.read_text(encoding="utf-8"))
        for skey, pkey in (("statistics", "points"), ("reference_statistics", "reference_points")):
            for q, ent in doc.get(skey, {}).items():
                errs = [p["predicted"] - p["measured"] for p in doc[pkey] if p["quantity"] == q]
                # documented definition (summary.md): n counts finite predictions; non-finite
                # ones (solver failures, e.g. XFOIL non-convergence since #34) are n_non_finite
                finite = [e for e in errs if math.isfinite(e)]
                got = _st(finite)
                s = ent["all"]
                assert s.get("n_non_finite", 0) == len(errs) - len(finite)
                assert s["n"] == got[0]
                assert abs(s["bias"] - got[1]) <= 1e-9 and abs(s["rms"] - got[2]) <= 1e-9
                assert abs(s["max_abs"] - got[3]) <= 1e-9


def test_t9_stall_tags_follow_the_documented_measured_data_rule():
    stall = _stall_alpha()
    for p in _points("neuralfoil"):
        if "stall" in p["tags"]:
            pre = p["alpha_deg"] <= stall[(p["case"], p["dataset"])]
            assert (p["tags"]["stall"] == "pre_stall") == pre


@pytest.mark.oracle
def test_t7_t8_neuralfoil_rerun_reproduces_stored_predictions_and_slopes():
    """Re-run NeuralFoil via AeroSandbox directly. T7: 2 % rel or 1e-4 abs; T8: slope 1e-4/deg."""
    np = pytest.importorskip("numpy")
    asb = pytest.importorskip("aerosandbox")
    pts = _points("neuralfoil")
    af = asb.Airfoil("naca0012")
    for cid, dsid in (("ladson1988.naca0012.m015.free", "table-I.re-2.00e6"),
                      ("ladson1988.naca0012.m015.grit80", "table-IX.re-5.95e6")):
        ds = next(d for d in CASES[cid]["measurements"] if d["id"] == dsid)
        cond = ds["conditions"]
        q = [col["quantity"] for col in ds["columns"]]
        a = np.array([r[q.index("alpha")] for r in ds["rows"]], float)
        kw = {"alpha": a, "Re": cond["reynolds"], "mach": cond["mach"], "n_crit": 9.0,
              "model_size": "xlarge"}
        if cond["transition"]["type"] == "fixed":
            kw |= {"xtr_upper": 0.05, "xtr_lower": 0.05}
        o = af.get_aero_from_neuralfoil(**kw)
        for qq, k in (("cl", "CL"), ("cd", "CD"), ("cm_c4", "CM")):
            for i, al in enumerate(a):
                sp = [p for p in pts if p["case"] == cid and p["dataset"] == dsid
                      and p["quantity"] == qq and p["alpha_deg"] == al]
                if not sp:
                    continue
                mine = float(np.atleast_1d(o[k])[i])
                assert abs(mine - sp[0]["predicted"]) <= max(0.02 * abs(mine), 1e-4)
    # lift slope, NACA 4412 at R_e 7.92e6: my own zero-crossing + LSQ fit over [a_L0-2, a_L0+8]
    A = np.arange(-10.0, 24.0 + 1e-9, 0.25)
    cl = np.asarray(asb.Airfoil("naca4412").get_aero_from_neuralfoil(
        alpha=A, Re=7.92e6, mach=0.0, n_crit=9.0, model_size="xlarge")["CL"])
    i = int(np.nonzero((cl[:-1] < 0) & (cl[1:] >= 0))[0][0])
    a0 = A[i] - cl[i] * (A[i + 1] - A[i]) / (cl[i + 1] - cl[i])
    w = (A >= a0 - 2) & (A <= a0 + 8)
    slope = float(np.polyfit(A[w], cl[w], 1)[0])
    stored = next(p["predicted"] for p in pts if p["dataset"] == "naca4412.re-7.920e6"
                  and p["quantity"] == "cl_alpha")
    assert abs(slope - stored) <= 1e-4
    assert slope / 0.098 == pytest.approx(1.164, abs=2e-3)  # the ~15 % bias vs R586 a0


@pytest.mark.xfail(strict=True, reason="superseded by #62 (AVL wing scoring): this test encodes "
                   "the state before the scorer could build canonical-model wings, when every "
                   "TN 1270 wing was skipped for avl. #62 scores them (results/avl.json), so "
                   "avl is no longer in run.json skipped and the test must keep failing. The "
                   "skip records are checked by "
                   "test_t5_skips_recorded_and_avl_scored_after_62")
def test_t5_skipped_solvers_and_cases_are_recorded():
    run = json.loads((RES / "run.json").read_text(encoding="utf-8"))
    skipped = {s.get("solver") or s.get("case") for s in run["skipped"]}
    assert {"avl", "xfoil", "suit1972.navion.flight-derivatives"} <= skipped
    assert all(s["reason"] for s in run["skipped"])
    summary = (RES / "summary.md").read_text(encoding="utf-8")
    assert "`avl`" in summary and "`xfoil`" in summary and "suit1972" in summary


def test_t5_skips_recorded_and_avl_scored_after_62():
    """Replacement for test_t5_skipped_solvers_and_cases_are_recorded after #62: the remaining skips
    (xfoil on incomplete R586 sweeps, the reference-only Navion case) are recorded with reasons,
    and AVL is scored on all seven TN 1270 wings against the pre-registered tolerances instead of
    being skipped."""
    run = json.loads((RES / "run.json").read_text(encoding="utf-8"))
    skipped = {s.get("solver") or s.get("case") for s in run["skipped"]}
    assert {"xfoil", "suit1972.navion.flight-derivatives"} <= skipped
    assert "avl" not in skipped
    assert all(s["reason"] for s in run["skipped"])
    avl = json.loads((RES / "avl.json").read_text(encoding="utf-8"))
    wings = {p["case"] for p in avl["points"]}
    assert len(wings) == 7 and all(w.startswith("neely1947.wing-") for w in wings)
    acc = avl["diagnostics"]["acceptance"]
    assert acc["status"] == "pre-registered"
    assert all(acc[q]["n"] == 7 for q in ("CL_alpha", "alpha_L0", "Cm_L0", "dCm_dCL_L0"))
    summary = (RES / "summary.md").read_text(encoding="utf-8")
    assert "## avl (" in summary and "`xfoil`" in summary and "suit1972" in summary


# ---- defects ----------------------------------------------------------------------------------


def test_d1_wing_solver_reynolds_matches_test_reynolds_within_5_percent():
    # T11: |R_solver / R_test - 1| <= 0.05 for every scored wing point.
    for s in ("asb.liftingline", "asb.aerobuildup", "asb.vlm"):
        for p in _points(s):
            assert abs(p["reynolds_solver"] / p["reynolds"] - 1) <= 0.05, (s, p["case"])


def test_d1_documented_size_of_the_reynolds_mismatch():
    # Before the D1 fix the wings ran at the model's own size (sea level, M 0.15); that Re is now
    # recorded as reynolds_unscaled, and the length scale that removes the mismatch is its inverse.
    pts = _points("asb.liftingline")
    ratios = [p["reynolds_unscaled"] / p["reynolds"] for p in pts]
    assert min(ratios) == pytest.approx(0.368, abs=2e-3)
    assert max(ratios) == pytest.approx(0.551, abs=2e-3)
    assert all(p["length_scale"] * r == pytest.approx(1.0, rel=1e-9)
               for p, r in zip(pts, ratios, strict=True))


def _r586_values(c: dict, q: str) -> list[dict]:
    """Every Report 586 scalar of quantity ``q`` in case ``c`` (schema /2: resolution, uncertainty
    and use are separate fields). Ported from the schema /1 helper, which selected uncertainty
    kind 'print_resolution' and so matched nothing under schema /2 (re-check defect R-D3)."""
    return [v for ds in c["measurements"] for v in ds.get("values", []) if v["quantity"] == q]


def _is_zero(printed: str) -> bool:
    return float(printed.split("]")[-1]) == 0.0


def test_d2_zero_printed_as_integer_does_not_get_a_half_unit_uncertainty():
    # A printed zero must get its column's precision (alpha_l0 1, c_lopt 2, c_m,ac 3 decimals in
    # Report 586 Table I), never +-0.5 from the bare "0"; and whatever measurement uncertainty it
    # carries must not be that half unit either.
    n = 0
    for c in CASES.values():
        if c["source"]["key"] != "JACOBS-SHERMAN-R586":
            continue
        for q in ("alpha_l0", "cl_opt", "cm_ac"):
            for v in _r586_values(c, q):
                if not _is_zero(v["as_printed"]):
                    continue
                res = v["resolution"]
                assert res["rule"] == "column_digits", (c["id"], q)
                assert res["value"] <= 0.05, (c["id"], q, res)
                u = v.get("uncertainty", {})
                assert u.get("value") != 0.5, (c["id"], q, u)
                n += 1
    assert n >= 1  # not vacuous (19 zeros on the current data)


def test_d3_scored_values_carry_a_measurement_uncertainty_not_print_resolution():
    for c in CASES.values():
        if c["status"] != "active" or c["source"]["key"] == "LADSON-TM4074":
            continue
        for ds in c["measurements"]:
            if not ds.get("conditions", {}).get("reynolds"):
                continue  # geometry rows are not scored
            for v in ds.get("values", []):
                assert v["uncertainty"]["kind"] != "print_resolution", (c["id"], v["name"])


def test_d4_report586_slope_and_drag_carry_facility_uncertainty_or_restriction():
    # Report 586 a0 and c_d0min carry the empirical 0.96 slope factor (p.18) and a support /
    # correction drag offset (Report 669 Table III). Under schema /2 the restriction is the per-value
    # use class (reference_only / excluded). A scored one must carry a facility-sized uncertainty.
    n = 0
    for c in CASES.values():
        if c["source"]["key"] != "JACOBS-SHERMAN-R586":
            continue
        for q, u_min in (("cl_alpha", 0.004), ("cd_min", 0.0009)):
            # 0.004: 4 % of 0.1/deg, the size of the empirical 0.96 factor alone;
            # 0.0009: R669 Table III lowers 12 % sections' c_d0min by 0.0009-0.0011
            for v in _r586_values(c, q):
                assert v["use"] in ("reference_only", "excluded", "scored"), (c["id"], q)
                if v["use"] == "scored":
                    assert v["uncertainty"].get("value", 0.0) >= u_min, (c["id"], q)
                n += 1
    assert n >= 1  # not vacuous (61 values on the current data, none scored)


@pytest.mark.xfail(strict=True, reason="defect D6 (claim fixed in the report): this test encodes "
                   "the report's former claim that NeuralFoil c_l_alpha is 'roughly 4 %' above "
                   "TM-4074; the measured excess is 5.6-8.7 % at Re 2-6 M, so the claim must keep "
                   "failing. The corrected report text is checked by "
                   "test_d6_report_quotes_the_measured_slope_excess")
def test_d6_neuralfoil_slope_excess_over_tm4074_is_about_4_percent():
    # NeuralFoil slopes (fit -4..6 deg, M 0.15, N 9 / xtr 0.05) recomputed by the verifier with
    # AeroSandbox 4.2.10 / NeuralFoil 0.3.3 (scratch script recorded in the report §3); TM-4074
    # slopes are least squares over the tabulated |alpha| <= 6 deg points.
    ratios = {"table-I.re-2.00e6": 0.1102 / 0.1031, "table-I.re-3.94e6": 0.1119 / 0.1034,
              "table-I.re-5.97e6": 0.1128 / 0.1068, "table-IX.re-2.00e6": 0.1136 / 0.1045,
              "table-IX.re-3.99e6": 0.1144 / 0.1066, "table-IX.re-5.95e6": 0.1148 / 0.1080}
    assert all(r <= 1.045 for r in ratios.values()), ratios


def test_stats_drop_non_finite_predictions():
    """Characterised the latent behaviour behind defect D7 (stats() returned {"n": 0}); after the
    fix the failed point is still excluded from n/bias/RMS but is counted."""
    import score

    p = {"error": float("nan"), "u_measured": None}
    assert score.stats([p]) == {"n": 0, "n_non_finite": 1, "n_meas_uncertainty_unknown": 1}


def test_d7_non_finite_predictions_are_counted():
    import score

    good = {"error": 0.01, "u_measured": None, "case": "x"}
    bad = {"error": float("nan"), "u_measured": None, "case": "x"}
    s = score.stats([good, bad])
    assert s.get("n_non_finite") == 1 or s["n"] == 2


def test_d8_outputs_state_omitted_quantities_and_wing_assumptions():
    report = (ROOT / "validation/reports/benchmarks.md").read_text(encoding="utf-8")
    summary = (RES / "summary.md").read_text(encoding="utf-8")
    # the report names c_lopt as transcribed, but its NeuralFoil score table has no c_lopt row
    assert "| c_lopt |" in report or "| cl_opt |" in report
    assert "tip" in summary.lower() and "reynolds" in summary.lower()


def test_d6_report_quotes_the_measured_slope_excess():
    """After the D6 fix: the report quotes the scorer's lift-slope diagnostic, which reproduces
    the verifier's ratios (hard-coded above, 4 significant figures each) to 1e-3."""
    doc = json.loads((RES / "neuralfoil.json").read_text(encoding="utf-8"))
    got = {d["dataset"]: d["ratio"] for d in doc["diagnostics"]["lift_slope_vs_measured"]}
    verifier = {"table-I.re-2.00e6": 0.1102 / 0.1031, "table-I.re-3.94e6": 0.1119 / 0.1034,
                "table-I.re-5.97e6": 0.1128 / 0.1068, "table-IX.re-2.00e6": 0.1136 / 0.1045,
                "table-IX.re-3.99e6": 0.1144 / 0.1066, "table-IX.re-5.95e6": 0.1148 / 0.1080}
    for k, r in verifier.items():
        assert got[k] == pytest.approx(r, abs=1e-3), k
    low_re = [got[k] for k in verifier]
    lo, hi = 100 * (min(low_re) - 1), 100 * (max(low_re) - 1)
    report = (ROOT / "validation/reports/benchmarks.md").read_text(encoding="utf-8")
    assert f"{lo:.1f}–{hi:.1f} %" in report
    assert "roughly 4 %" not in report


def test_scope_every_case_is_either_verified_here_or_listed_as_later():
    assert set(ALL_CASES) == VERIFIED_CASE_IDS | set(LATER_CASES)
    assert len(CASES) == 14 and not VERIFIED_CASE_IDS & set(LATER_CASES)
