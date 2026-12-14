"""Re-check of the PR #32 fix round (582a6fc, 31dcf65): data, sources, value use, leakage.

Independent re-checker, not the implementer. Criteria R1-R8 and their tolerances were committed before any
check ran.
Source facts used below were read by the re-checker from fresh NTRS downloads (SHA-256 equal to
the case files), with the page and the reading stated next to each constant. Defects found by the
re-check are ``xfail(strict=True)`` with their ID (R-D1 ...).
"""

from __future__ import annotations

import copy
import json
import math
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
BENCH = ROOT / "validation" / "benchmarks"
RES = BENCH / "results"
sys.path.insert(0, str(BENCH))

#: Commit of the first verification (schema /1 data, before the fix round).
PRE_FIX = "fe01c03"


def _cases() -> dict[str, dict]:
    """Case files read directly (not through benchlib)."""
    return {c["id"]: c for c in (json.loads(p.read_text(encoding="utf-8"))
                                 for p in sorted((BENCH / "cases").glob("*.json")))}


CASES = _cases()
R586 = {k: c for k, c in CASES.items() if c["source"]["key"] == "JACOBS-SHERMAN-R586"}
WINGS = {k: c for k, c in CASES.items() if c["source"]["key"] == "NEELY-TN1270"}


def _doc(solver: str) -> dict:
    return json.loads((RES / f"{solver}.json").read_text(encoding="utf-8"))


def _core(printed: str) -> str:
    return re.sub(r"^\[[^\]]*\]", "", printed).lstrip("+-")


def _decimals(printed: str) -> int:
    c = _core(printed)
    return len(c.split(".")[1]) if "." in c else 0


# ---- R1: D1, wings at the test Reynolds number -------------------------------------------------

# Re-checker's own ISA sea level (US 1976 constants) and Sutherland viscosity; not AeroSandbox's.
_T0, _P0, _RG, _GAM = 288.15, 101325.0, 287.05287, 1.4


def _mu(t: float) -> float:
    return 1.458e-6 * t**1.5 / (t + 110.4)


_A0 = math.sqrt(_GAM * _RG * _T0)
_NU0 = _mu(_T0) / (_P0 / (_RG * _T0))

#: TN 1270 Table II (PDF p.16, printed p.14), column R, read from the page image by the re-checker.
TN1270_R = {"wing-2.5-8-44.16": 4.32e6, "wing-2.5-10-44.20": 3.49e6, "wing-2.5-12-44.24": 2.87e6,
            "wing-2.5-8-44.24": 4.32e6, "wing-3.5-8-44.14.7": 4.00e6,
            "wing-3.5-10-44.18.4": 4.00e6, "wing-3.5-12-44.22.1": 4.00e6}


def test_r1a_solver_reynolds_equals_table_ii_with_independent_isa():
    """R1a: k·V(M 0.15)·c'/ν from the re-checker's own ISA equals Table II R within 1e-4."""
    assert len(WINGS) == 7
    n = 0
    for s in ("asb.liftingline", "asb.aerobuildup", "asb.vlm"):
        for p in _doc(s)["points"]:
            key = p["case"].split(".", 1)[1]
            c = WINGS[p["case"]]
            re_mine = p["length_scale"] * 0.15 * _A0 * c["geometry"]["reference"]["chord_m"] / _NU0
            assert re_mine / TN1270_R[key] == pytest.approx(1.0, abs=1e-4), (s, key)
            assert p["reynolds_solver"] / TN1270_R[key] == pytest.approx(1.0, abs=1e-6), (s, key)
            assert p["mach_solver"] == pytest.approx(0.15, abs=1e-12)
            n += 1
    assert n == 49 + 49 + 28


def test_r1b_scaled_model_scales_every_length():
    """R1b: the model the scorer builds at the stored k has every length k× the case geometry."""
    pytest.importorskip("aerosandbox")
    import score

    p = next(p for p in _doc("asb.liftingline")["points"]
             if p["case"] == "neely1947.wing-3.5-12-44.22.1")
    case = WINGS[p["case"]]
    k = p["length_scale"]
    a0, a1 = score.wing_airplane(case), score.wing_airplane(score.scaled_wing_case(case, k))
    for x0, x1 in zip(a0.wings[0].xsecs, a1.wings[0].xsecs, strict=True):
        assert x1.chord == pytest.approx(k * x0.chord, rel=1e-12)
        for u, v in zip(x0.xyz_le, x1.xyz_le, strict=True):
            assert v == pytest.approx(k * u, rel=1e-12, abs=1e-15)
        assert x1.twist == x0.twist
    assert a1.s_ref == pytest.approx(k * k * a0.s_ref, rel=1e-12)
    assert a1.b_ref == pytest.approx(k * a0.b_ref, rel=1e-12)
    assert a1.c_ref == pytest.approx(k * a0.c_ref, rel=1e-12)
    for u, v in zip(a0.xyz_ref, a1.xyz_ref, strict=True):
        assert v == pytest.approx(k * u, rel=1e-12, abs=1e-15)


def test_r1c_mach_bounds_and_density_are_as_printed():
    """R1c: TN 1270 p.5 (PDF 7), read from the image: 'density of approximately 0.0055 slug per
    cubic foot' and 'The Mach number range was from 0.06 to 0.25.' p.3: R = ρVc'/μ."""
    for c in WINGS.values():
        ds = next(d for d in c["measurements"] if d["conditions"].get("reynolds"))
        b = ds["conditions"]["mach_bounds"]
        assert (b["min"], b["max"]) == (0.06, 0.25)
        assert "0.0055 slug" in c["test"]["facility"]
        assert "c' the M.A.C." in ds["conditions"]["reynolds_basis"]


def test_r1d_implied_test_mach_is_inside_the_bounds():
    """R1d: M = R μ(T) / (ρ a(T) c') with ρ = 0.0055 slug/ft³ (p.5) and T 40-110 °F gives a test
    Mach inside 0.06-0.25 for every wing (re-checker: 0.116-0.181)."""
    rho = 0.0055 * 14.5939029 / 0.3048**3
    ms = []
    for cid, c in WINGS.items():
        mac = float(next(v["as_printed"] for v in c["measurements"][0]["values"]
                         if v["name"] == "mac_ft")) * 0.3048
        for tf in (40.0, 110.0):
            t = (tf - 32.0) / 1.8 + 273.15
            ms.append(TN1270_R[cid.split(".", 1)[1]] * _mu(t) / (rho * math.sqrt(_GAM * _RG * t) * mac))
    assert 0.06 <= min(ms) and max(ms) <= 0.25
    assert min(ms) == pytest.approx(0.116, abs=1e-3) and max(ms) == pytest.approx(0.181, abs=1e-3)


# ---- R2: D2, printed zeros -----------------------------------------------------------------------

#: Printed decimals of each Table I column, read by the re-checker from Report 586 PDF p.44
#: (printed p.39), 90 and 220 dpi renders: alpha_l0 '-1.2', c_lopt '.14', c_m,ac '-.043', y_ac '5'.
R586_COLUMN_DECIMALS = {"alpha_l0": 1, "cl_opt": 2, "cm_ac": 3, "y_ac": 0}
#: TN 1270 Table II (PDF p.16): experimental (dC_m/dC_L)_(L=0) is printed '.012', '0', '.021', ...
TN1270_COLUMN_DECIMALS = {"dcm_dcl": 3}


def _zeros(cases: dict[str, dict]) -> list[tuple[str, str, dict]]:
    return [(c["id"], ds["id"], v) for c in cases.values() for ds in c["measurements"]
            for v in ds.get("values", []) if _core(v["as_printed"]) == "0"]


def test_r2_report586_zeros_take_the_column_precision():
    """R2 (non-vacuous replacement of the verifier's test_d2): all 20 Report 586 zeros."""
    z = _zeros(R586)
    assert Counter(v["name"] for _, _, v in z) == {"alpha_l0": 7, "cl_opt": 7, "cm_ac": 5,
                                                    "y_ac": 1}
    for cid, dsid, v in z:
        d = R586_COLUMN_DECIMALS[v["name"]]
        assert v["resolution"]["decimals"] == d, (cid, dsid, v["name"])
        assert v["resolution"]["value"] == pytest.approx(0.5 * 10.0**-d, rel=1e-12)


def test_rd2_tn1270_zero_takes_the_column_precision():
    """R-D2 (fixed in the implementer's resolution; strict xfail removed): the TN 1270 zero has
    the Table II column precision."""
    z = _zeros(WINGS)
    assert [(v["name"]) for _, _, v in z] == ["dcm_dcl"]  # the only zero in TN 1270
    for _cid, _dsid, v in z:
        assert v["resolution"]["decimals"] == TN1270_COLUMN_DECIMALS[v["name"]]
        assert v["resolution"]["rule"] == "column_digits"


def test_rd2_validator_rejects_a_printed_zero_marked_printed_digits():
    """R-D2 validator gap closed. This test first characterised the gap (benchlib accepted the
    TN 1270 zero with printed_digits resolution 0.5). It now checks that the committed case is
    valid and that the pre-fix state of that value is rejected."""
    import benchlib as bl

    c = CASES["neely1947.wing-2.5-10-44.20"]
    assert not bl.validate_case(c)
    assert not bl.column_decimals_errors(list(CASES.values()))[c["id"]]
    bad = copy.deepcopy(c)
    v = next(v for ds in bad["measurements"] for v in ds.get("values", [])
             if v["name"] == "dcm_dcl")
    v["resolution"] = {"value": 0.5, "decimals": 0, "rule": "printed_digits"}
    assert any("column_digits" in e for e in bl.validate_case(bad))


# ---- R3: D3, measurement uncertainty kinds -------------------------------------------------------


def test_r3_no_compared_value_uses_its_print_resolution_as_measurement_uncertainty():
    """R3a, checked on the data rather than the schema enum."""
    n = 0
    for c in CASES.values():
        for ds in c["measurements"]:
            for v in ds.get("values", []):
                if v["use"] not in ("scored", "reference_only"):
                    continue
                u = v["uncertainty"]
                n += 1
                assert u["kind"] in ("stated", "stated_repeatability", "estimated", "not_stated")
                if "value" in u:
                    assert u["value"] != v["resolution"]["value"], (c["id"], ds["id"], v["name"])
                    assert u.get("basis"), (c["id"], v["name"])
                else:
                    assert u["kind"] == "not_stated"
    assert n == 32 + 113 + 49  # R586 scored + R586 reference-only + TN 1270 scored


def test_r3_tm4074_repeatability_matches_page_2():
    """R3b: TM-4074 p.2 'Accuracy' (PDF p.4): drag 0.0002, normal force 0.004, pitching moment
    0.0002 between repeat points at alpha = 0 (c_n ~ c_l there)."""
    want = {"c_d": 0.0002, "c_l": 0.004, "c_m": 0.0002}
    for cid in ("ladson1988.naca0012.m015.free", "ladson1988.naca0012.m015.grit80"):
        for ds in CASES[cid]["measurements"]:
            for col in ds["columns"]:
                u = col.get("uncertainty", {})
                if col["name"] in want:
                    assert u["kind"] == "stated_repeatability" and u["value"] == want[col["name"]]
                elif col["name"].startswith("alpha"):
                    assert u["kind"] == "not_stated"


# ---- R4: D4, value use, cited pages, the estimates -----------------------------------------------


def _policy(ds: dict, v: dict) -> str:
    """The Report 586 usage policy, written independently. R586 p.4: 'effective Reynolds
    Numbers above 1,700,000' and 'below 800,000' are effective-Re thresholds."""
    re_ = ds["conditions"]["reynolds"]
    if re_ < 0.8e6 or v["as_printed"].startswith("[fn3]"):
        return "excluded"
    if v["name"] == "y_ac":
        return "not_scored"
    if v["quantity"] in ("alpha_l0", "cm_ac") and re_ >= 1.7e6:
        return "scored"
    return "reference_only"


def test_r4a_report586_use_reproduces_the_stated_policy():
    got = Counter()
    for c in R586.values():
        for ds in c["measurements"]:
            assert ds["conditions"]["reynolds_type"] == "effective"
            for v in ds["values"]:
                assert v["use"] == _policy(ds, v), (c["id"], ds["id"], v["name"])
                got[v["use"]] += 1
    assert got == {"scored": 32, "reference_only": 113, "not_scored": 20, "excluded": 47}


def test_r4c_uncertainty_basis_reproduces_from_its_source():
    """R4c: the stated basis of every scored Report 586 uncertainty reproduces its value.

    Updated in the implementer's resolution of R-D1. It first checked the verifier's estimates
    (±0.2 deg, ±0.005) against the Table I spread. The values are now kind 'stated': the linear sum
    of the Report 460 accidental and support-interference limits (R460_ACCIDENTAL, R460_SUPPORT
    below, from the re-checker's reading of p.45-46). The Table I spread is kept as a recorded
    fact (re-checker: alpha_l0 spread <= 0.1 deg, c_m,ac spread <= 0.005) but is no longer the
    basis, since the Re-to-Re spread partly reflects real Reynolds-number effects."""
    for c in R586.values():
        hi = [ds for ds in c["measurements"] if ds["conditions"]["reynolds"] >= 1.7e6
              and any(v["name"] == "alpha_l0" for v in ds["values"])]  # not the footnote-3 block
        a = [next(v["value"] for v in ds["values"] if v["name"] == "alpha_l0") for ds in hi]
        m = [next(v["value"] for v in ds["values"] if v["name"] == "cm_ac") for ds in hi]
        assert max(a) - min(a) <= 0.1 + 1e-12
        assert max(m) - min(m) <= 0.005 + 1e-12
    n = 0
    for c in R586.values():
        for ds in c["measurements"]:
            for v in ds["values"]:
                if v["use"] == "scored":
                    u, q = v["uncertainty"], v["quantity"]
                    assert u["kind"] == "stated"
                    nums = [float(x) for x in re.findall(r"±(\d*\.\d+)", u["basis"])]
                    assert nums[:2] == [R460_ACCIDENTAL[q], R460_SUPPORT[q]], (q, nums)
                    assert u["value"] == pytest.approx(nums[0] + nums[1], rel=1e-12)
                    n += 1
    assert n == 32


#: Report 460 (Jacobs, Ward & Pinkerton 1933, NTRS 19930091108, GOV_PUBLIC_USE_PERMITTED), the
#: 'reference 2' to which Report 586 p.4 refers for the accuracy of its highest-R data. PRECISION
#: section, printed p.45 (PDF 47), read from a 300 dpi render: accidental errors 'believed to be
#: within' alpha ±0.15 deg, C_m,c/4 ±0.003; printed p.46 (PDF 48): support interference alpha
#: ±0.05 deg, C_m,c/4 ±0.001.
R460_ACCIDENTAL = {"alpha_l0": 0.15, "cm_ac": 0.003}
R460_SUPPORT = {"alpha_l0": 0.05, "cm_ac": 0.001}


def test_rd1_scored_uncertainty_uses_the_source_the_report_cites():
    """R-D1 (fixed in the implementer's resolution; strict xfail removed)."""
    for c in R586.values():
        for ds in c["measurements"]:
            for v in ds["values"]:
                if v["use"] == "scored":
                    assert v["uncertainty"]["kind"] != "estimated"
                    assert "460" in v["uncertainty"]["basis"]


def test_rd1_estimate_based_within_u_is_flagged_in_scored_statistics():
    """R-D1 (strict xfail removed). Fixed by sourcing rather than flagging: no scored point rests
    on an estimate any more, so no flag is needed. The guard stays for any future estimate."""
    doc = _doc("neuralfoil")
    for q in ("alpha_l0", "cm_ac"):
        ps = [p for p in doc["points"] if p["quantity"] == q]
        assert len(ps) == 16 and {p["u_kind"] for p in ps} == {"stated"}, q
    for q, ent in doc["statistics"].items():
        kinds = {p["u_kind"] for p in doc["points"] if p["quantity"] == q}
        if "estimated" in kinds and "frac_within_meas_uncertainty" in ent["all"]:
            assert "estimated" in json.dumps(ent["all"]), q


def test_rd1_size_of_the_estimate_effect():
    """Characterises R-D1 after the fix. The stored within-u now uses the Report 460 sum
    (accidental + support); the accidental limits alone would give less. Re-checker: alpha_l0
    0.94 (sum) vs 0.69 (accidental only), c_m,ac 0.56 vs 0.44. The former estimates (±0.2 deg,
    ±0.005) gave 0.94 and 0.56 as well."""
    doc = _doc("neuralfoil")
    got = {}
    for q, u in R460_ACCIDENTAL.items():
        ps = [p for p in doc["points"] if p["quantity"] == q]
        assert len(ps) == 16 and all(p["u_kind"] == "stated" for p in ps)
        assert all(p["u_measured"] == pytest.approx(u + R460_SUPPORT[q]) for p in ps)
        got[q] = (doc["statistics"][q]["all"]["frac_within_meas_uncertainty"],
                  sum(abs(p["error"]) <= u for p in ps) / len(ps))
    assert got["alpha_l0"] == (pytest.approx(15 / 16), pytest.approx(11 / 16))
    assert got["cm_ac"] == (pytest.approx(9 / 16), pytest.approx(7 / 16))


def test_rd4_cm_ac_estimate_equals_its_stated_basis():
    """R-D4 (resolved by R-D1; strict xfail removed): the basis now reads C_m,c/4 ±0.003 plus
    ±0.001, which sums to the stored 0.004."""
    for c in R586.values():
        for ds in c["measurements"]:
            for v in ds["values"]:
                if v["use"] == "scored" and v["name"] == "cm_ac":
                    nums = [float(x) for x in re.findall(r"0\.00\d", v["uncertainty"]["basis"])]
                    assert v["uncertainty"]["value"] == pytest.approx(sum(nums[:2]))


# ---- R5: no leakage of reference-only values ------------------------------------------------------


def test_r5a_points_and_reference_points_are_disjoint_by_use():
    for s in ("neuralfoil", "asb.liftingline", "asb.aerobuildup", "asb.vlm"):
        d = _doc(s)
        # polar points (TM-4074) carry no 'use' key: they are scored by policy
        assert all(p.get("use", "scored") == "scored" for p in d["points"]), s
        assert all(p["use"] == "reference_only" for p in d["reference_points"]), s
        assert all(u["use"] in ("excluded", "not_scored", "not_applicable")
                   for u in d["unscored"]), s
    nf = _doc("neuralfoil")
    assert {p["case"].split(".")[0] for p in nf["reference_points"]} == {"jacobs1937"}
    assert len(nf["reference_points"]) == 113


def test_r5b_statistics_come_from_their_own_block_only():
    for s in ("neuralfoil", "asb.liftingline", "asb.aerobuildup", "asb.vlm"):
        d = _doc(s)
        for sk, pk in (("statistics", "points"), ("reference_statistics", "reference_points")):
            for q, ent in d[sk].items():
                assert ent["all"]["n"] == sum(1 for p in d[pk] if p["quantity"] == q), (s, q)
        assert not set(d["reference_statistics"]) & {
            q for q in d["statistics"] if q not in ("alpha_l0", "cm_ac")}, s
        ms = d["diagnostics"].get("mach_sensitivity", {})
        for q, by_m in ms.items():
            for m in by_m.values():
                assert m["n"] == sum(1 for p in d["points"] if p["quantity"] == q)


def test_r5d_no_runtime_code_reads_reference_results():
    """The path pattern names the accuracy results directory, ``validation/benchmarks/results``
    (the only benchmark results directory in the repository)."""
    hits = [p for p in (ROOT / "python").rglob("*.py")
            if re.search(r"reference_(statistics|points)|validation/benchmarks/results",
                         p.read_text(encoding="utf-8"))]
    assert hits == []


def test_r5e_relabelling_moves_a_value_out_of_the_scored_list():
    """R5e mutation: a scored value relabelled reference_only goes to the reference list."""
    import numpy as np
    import score

    case = copy.deepcopy(R586["jacobs1937.naca2412.vdt"])
    ds = case["measurements"][0]

    def fake_run(_sid, _view, st):  # deterministic stand-in polar; only routing is under test
        a = np.degrees(np.asarray(st["alpha"], float))
        return {"cl": 0.11 * (a + 2.0), "cd": 0.006 + 1e-4 * a**2, "cm": -0.05 + 0 * a}

    sc0, rf0, _ = score.score_section_scalars("x", case, ds, fake_run)
    assert {p["quantity"] for p in sc0} == {"alpha_l0", "cm_ac"}
    next(v for v in ds["values"] if v["name"] == "alpha_l0")["use"] = "reference_only"
    sc1, rf1, _ = score.score_section_scalars("x", case, ds, fake_run)
    assert {p["quantity"] for p in sc1} == {"cm_ac"}
    assert len(rf1) == len(rf0) + 1 and any(p["quantity"] == "alpha_l0" for p in rf1)


# ---- R8: integrity after the schema /2 migration --------------------------------------------------


def _git_show(rev: str, path: str) -> bytes:
    return subprocess.run(["git", "show", f"{rev}:{path}"], cwd=ROOT, capture_output=True,
                          check=True).stdout


#: Records of cases added after this re-check (their own transcription files; the re-checked
#: records must stay byte-identical whatever is added beside them).
LATER_TRANSCRIPTION_FILES = {"tp1538-table3.first-read.txt", "tp1538-table3.second-read.json"}
LATER_CASE_IDS = {"nguyen1979.f16.tp1538-table3"}


def _pre_fix_names(directory: str) -> set[str]:
    out = subprocess.run(["git", "ls-tree", "--name-only", f"{PRE_FIX}:{directory}"], cwd=ROOT,
                         capture_output=True, check=True, text=True).stdout
    return set(out.split())


#: Corrections made to the re-checked records since, each with its issue: (file, pre-fix bytes,
#: current bytes). #187: TN 1270 Table II prints C_Dmin of wing 2.5-8-44,16 as "0.0090".
LATER_CORRECTIONS = {
    "neely-tn1270.first-read.txt": (
        b"reynolds_e6 4.32\ncd_min .0090\n",
        b"reynolds_e6 4.32\n# cd_min corrected 2026-12-14 (issue #187): first read as \".0090\"; "
        b"the page prints \"0.0090\" with\n# a leading zero, like the other first-row entries "
        b"(500 dpi render of PDF p.16, the file whose\n# SHA-256 the case records). Value and "
        b"printed precision are unchanged.\ncd_min 0.0090\n"),
}
#: The same corrections in the case entries: (case, dataset, value name) -> (pre-fix, current)
#: as_printed; the value is unchanged.
LATER_ENTRY_CORRECTIONS = {
    ("neely1947.wing-2.5-8-44.16", "w2.5-8-44.16.smooth", "cd_min"): (".0090", "0.0090"),
}


def test_r8c_transcription_records_are_byte_identical_to_pre_fix():
    tdir = BENCH / "transcription"
    rechecked = _pre_fix_names("validation/benchmarks/transcription")
    assert len(rechecked) == 5
    assert {f.name for f in tdir.iterdir()} == rechecked | LATER_TRANSCRIPTION_FILES
    for name in sorted(rechecked):
        f = tdir / name
        old = _git_show(PRE_FIX, f.relative_to(ROOT).as_posix())
        if name in LATER_CORRECTIONS:
            before, after = LATER_CORRECTIONS[name]
            assert old.count(before) == 1, name
            old = old.replace(before, after)
        assert f.read_bytes() == old, f.name


def _entries(case: dict) -> dict:
    out = {}
    for ds in case["measurements"]:
        for v in ds.get("values", []):
            out[(ds["id"], v["name"])] = (v["as_printed"], v["value"])
        for i, row in enumerate(ds.get("rows", [])):
            out[(ds["id"], i)] = tuple(row)
    return out


_DELETED_REPORT_CITATION = re.compile(r"; see validation/reports/[\w-]+[.]md \(gaps\)")


def _without_deleted_report_citations(geometry: dict) -> dict:
    """The pre-fix geometry with citations of since-deleted report files removed from its notes."""
    g = copy.deepcopy(geometry)
    if "notes" in g:
        g["notes"] = [_DELETED_REPORT_CITATION.sub("", note) for note in g["notes"]]
    return g


def test_r8d_e_values_and_sources_unchanged_by_the_migration():
    n = 0
    rechecked = {name.removesuffix(".json") for name in _pre_fix_names("validation/benchmarks/cases")}
    assert set(CASES) == rechecked | LATER_CASE_IDS
    for cid, c in CASES.items():
        if cid not in rechecked:
            continue
        path = f"validation/benchmarks/cases/{cid}.json"
        old = json.loads(_git_show(PRE_FIX, path))
        assert old["schema"] == "aeroforge.benchmark-case/1"
        assert c["schema"] == "aeroforge.benchmark-case/2"
        want = _entries(old)
        for (case_id, ds_id, name), (before, after) in LATER_ENTRY_CORRECTIONS.items():
            if case_id == cid:
                assert want[(ds_id, name)][0] == before, (cid, ds_id, name)
                want[(ds_id, name)] = (after, want[(ds_id, name)][1])
        assert _entries(c) == want, cid
        assert c["source"] == old["source"], cid
        assert c["geometry"] == _without_deleted_report_citations(old["geometry"]), cid
        n += len(_entries(c))
    assert n == 468  # scalar values + polar rows
