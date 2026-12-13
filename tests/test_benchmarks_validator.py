"""Tests for the experimental benchmark database tooling (validation/benchmarks/).

The committed case files must validate; each consistency check must catch the defect it exists
for (mutation tests on a copy of a real case); sampling must be deterministic.
"""

from __future__ import annotations

import copy
import importlib.util
import json
import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
BENCH = ROOT / "validation" / "benchmarks"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(f"aeroforge_validation_{name}", BENCH / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod  # dataclasses need the module registered
    sys.path.insert(0, str(BENCH))
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.path.remove(str(BENCH))
    return mod


bl = _load("benchlib")
tr = _load("transcription")
validate = _load("validate")

LADSON = BENCH / "cases" / "ladson1988.naca0012.m015.free.json"
R586 = BENCH / "cases" / "jacobs1937.naca2412.vdt.json"
NAVION = BENCH / "cases" / "suit1972.navion.flight-derivatives.json"


def _errs(case: dict, path: Path) -> list[str]:
    return bl.validate_case(case, path)


def test_committed_cases_are_valid():
    results = bl.validate_all()
    assert results, "no benchmark cases found"
    assert {k: v for k, v in results.items() if v} == {}


def test_validate_cli_exit_status(capsys):
    assert validate.main([]) == 0
    assert "cases valid" in capsys.readouterr().out


def test_every_case_has_licence_and_page_locations():
    for case in bl.load_cases():
        assert case["source"]["licence"]["status"]
        for ds in case["measurements"]:
            assert ds["location"]["pdf_page"] >= 1


@pytest.mark.parametrize(
    "mutate, expect",
    [
        # stored number differs from the printed string
        (lambda c: c["measurements"][0]["rows"][0].__setitem__(2, -0.43001), "!= printed"),
        # a misread cd breaks the printed l/d checksum (row 1: cd .00730, cl -.4300, l/d -58.90)
        (lambda c: (c["measurements"][0]["rows"][0].__setitem__(1, 0.0078),
                    c["measurements"][0]["as_printed_rows"][0].__setitem__(1, ".00780")),
         "l/d"),
        # the case no longer equals the first-read record
        (lambda c: (c["measurements"][0]["rows"][1].__setitem__(3, -0.003),
                    c["measurements"][0]["as_printed_rows"][1].__setitem__(3, "-.0030")),
         "first-read"),
        # unregistered source key
        (lambda c: c["source"].__setitem__("key", "NOT-A-KEY"), "SOURCES.md"),
        # schema: digitised data must describe the digitisation
        (lambda c: c["transcription"].__setitem__("digitised", True), "digitisation"),
        # schema: bad sha256
        (lambda c: c["source"].__setitem__("pdf_sha256", "abc"), "pdf_sha256"),
    ],
)
def test_checks_catch_defects(mutate, expect):
    case = json.loads(LADSON.read_text())
    assert _errs(case, LADSON) == []
    bad = copy.deepcopy(case)
    mutate(bad)
    errs = _errs(bad, LADSON)
    assert any(expect in e for e in errs), errs


def test_scalar_annotation_must_match():
    case = json.loads(R586.read_text())
    v = case["measurements"][0]["values"][2]
    assert v["name"] == "cl_max" and v["annotation"] == "A"
    v["annotation"] = "D"
    assert any("annotation" in e for e in _errs(case, R586))


def test_reference_must_resolve():
    case = json.loads(NAVION.read_text())
    assert _errs(case, NAVION) == []
    case["measurements"][0]["refs"][0]["ref"] = "data/reference/navion/source-data.json#nope"
    assert any("entry id not found" in e for e in _errs(case, NAVION))


def test_parse_printed_rejects_ocr_artefacts():
    assert bl.parse_printed(".0069") == 0.0069
    assert bl.parse_printed("-.4300") == -0.43
    for junk in ("0 0820", "1.0.5", "", "x", "4.5e3", ". 6250"):
        with pytest.raises(ValueError):
            bl.parse_printed(junk)
    assert bl.split_annotation("[A]1.66") == ("A", "1.66")
    assert bl.half_unit(".00620") == pytest.approx(5e-6)


def test_sampling_is_seeded_stratified_and_blind():
    cases = bl.load_cases()
    ents = bl.all_entries(cases)
    s1 = tr.draw_sample(ents, 20261210, 0.3)
    s2 = tr.draw_sample(list(reversed(ents)), 20261210, 0.3)
    assert [e.key for e in s1] == [e.key for e in s2]  # independent of input order
    assert [e.key for e in tr.draw_sample(ents, 1, 0.3)] != [e.key for e in s1]
    by_src: dict[str, int] = {}
    for e in ents:
        by_src[e.source_key] = by_src.get(e.source_key, 0) + 1
    got: dict[str, int] = {}
    for e in s1:
        got[e.source_key] = got.get(e.source_key, 0) + 1
    assert got == {k: math.ceil(0.3 * n) for k, n in by_src.items()}
    ws = tr.worksheet(s1, cases, 20261210, 0.3)
    text = json.dumps(ws["entries"])
    assert "as_printed" not in text and "first_read" not in text
    first = {e.key: e.as_printed for e in s1}
    assert all(first[w["key"]] not in w["locator"].split("'")[1::2] for w in ws["entries"]
               if len(first[w["key"]]) > 3)


def test_compare_counts_agreement():
    cases = bl.load_cases()
    smp = tr.draw_sample(bl.all_entries(cases), 7, 0.05)
    ws = tr.worksheet(smp, cases, 7, 0.05)
    answers = {e.key: e.as_printed for e in smp}
    k0 = smp[0].key
    answers[k0] = "9.999"
    rec = tr.compare(ws, answers, cases, {"second_reader": "test", "method": "test", "date": "x"})
    st = rec["statistics"]["overall"]
    assert st["sampled"] == len(smp) and st["disagree"] == 1 and st["unresolved"] == 1
    assert tr.same_printed(".0690", "0.069") and not tr.same_printed("[A]1.66", "[D]1.66")


# ---- schema /2: resolution vs measurement uncertainty, value use (PR #32 review D2-D5) --------

R586_0012 = BENCH / "cases" / "jacobs1937.naca0012.vdt.json"
WING = BENCH / "cases" / "neely1947.wing-2.5-8-44.16.json"


def _value(case: dict, ds_id: str, name: str) -> dict:
    ds = next(d for d in case["measurements"] if d["id"] == ds_id)
    return next(v for v in ds["values"] if v["name"] == name)


def test_printed_zero_takes_the_column_resolution_not_half_a_unit():
    """D2: '0' in a Report 586 column printed to n decimals has resolution 0.5e-n."""
    case = json.loads(R586_0012.read_text())
    for name, dec in (("alpha_l0", 1), ("cl_opt", 2), ("cm_ac", 3)):
        v = _value(case, "naca0012.re-8.370e6", name)
        assert v["as_printed"] == "0"
        assert v["resolution"] == pytest.approx(
            {"value": 0.5 * 10.0**-dec, "decimals": dec, "rule": "column_digits",
             "basis": v["resolution"]["basis"]})
    # y_ac is printed as integers in every row, so a printed 0 there keeps +-0.5 (% c), but it
    # still uses the column rule: every printed zero does (re-check R-D2)
    v = _value(json.loads(R586.read_text()), "naca2412.re-0.879e6", "y_ac")
    assert v["as_printed"] == "0" and v["resolution"]["value"] == 0.5
    assert (v["resolution"]["decimals"], v["resolution"]["rule"]) == (0, "column_digits")
    # TN 1270 Table II prints dC_m/dC_L to 3 decimals ('.021'); wing 2.5-10-44,20 prints '0'
    w = json.loads((BENCH / "cases" / "neely1947.wing-2.5-10-44.20.json").read_text())
    v = _value(w, "w2.5-10-44.20.smooth", "dcm_dcl")
    assert v["as_printed"] == "0"
    assert (v["resolution"]["value"], v["resolution"]["decimals"], v["resolution"]["rule"]) == (
        pytest.approx(0.0005), 3, "column_digits")


def test_every_printed_zero_must_use_the_column_rule():
    """Re-check R-D2: a printed zero ('0', '.0', '0.0', '-0', annotated) under printed_digits is
    rejected, whatever its decimals; the zero's own digits say nothing about its column."""
    w_path = BENCH / "cases" / "neely1947.wing-2.5-10-44.20.json"
    w = json.loads(w_path.read_text())
    assert _errs(w, w_path) == []
    bad = copy.deepcopy(w)
    _value(bad, "w2.5-10-44.20.smooth", "dcm_dcl")["resolution"] = {
        "value": 0.5, "decimals": 0, "rule": "printed_digits"}  # the state before the R-D2 fix
    assert any("must use the column_digits" in e for e in _errs(bad, w_path))
    for text in ("0", ".0", "0.0", "-0", "+.00"):
        assert bl.is_printed_zero(text) and bl.is_printed_zero(f"[A]{text}"), text
    for text in ("1", ".012", "-0.001", "fn3", ""):
        assert not bl.is_printed_zero(text), text
    # a zero printed with decimals is a zero too: printed_digits is still rejected for it
    case = json.loads(R586_0012.read_text())
    bad = copy.deepcopy(case)
    v = _value(bad, "naca0012.re-8.370e6", "alpha_l0")
    v.update(as_printed="0.0", resolution={"value": 0.05, "decimals": 1, "rule": "printed_digits"})
    assert any("must use the column_digits" in e for e in _errs(bad, R586_0012))
    # ... and the column check still runs on such a zero once it uses the column rule
    v["resolution"] = {"value": 0.005, "decimals": 2, "rule": "column_digits", "basis": "x"}
    cases = [json.loads(p.read_text()) for p in bl.case_paths() if p != R586_0012] + [bad]
    assert any("column decimals 1" in e for e in bl.column_decimals_errors(cases)[bad["id"]])


def test_resolution_rules_are_enforced():
    case = json.loads(R586_0012.read_text())
    bad = copy.deepcopy(case)
    _value(bad, "naca0012.re-8.370e6", "a0")["resolution"]["decimals"] = 2
    assert any("printed decimals" in e for e in _errs(bad, R586_0012))
    bad = copy.deepcopy(case)
    r = _value(bad, "naca0012.re-8.370e6", "a0")["resolution"]
    r.update(rule="column_digits", basis="x")
    assert any("applies only to a printed zero" in e for e in _errs(bad, R586_0012))
    bad = copy.deepcopy(case)
    _value(bad, "naca0012.re-8.370e6", "a0")["resolution"]["value"] = 0.005
    assert any("resolution.value" in e for e in _errs(bad, R586_0012))


def test_column_decimals_are_checked_across_cases(tmp_path):
    for p in bl.case_paths():
        (tmp_path / p.name).write_text(p.read_text())
    case = json.loads(R586_0012.read_text())
    r = _value(case, "naca0012.re-8.370e6", "alpha_l0")["resolution"]
    r.update(value=0.005, decimals=2)  # the column is printed to 1 decimal (e.g. '-1.2')
    (tmp_path / R586_0012.name).write_text(json.dumps(case))
    res = bl.validate_all(tmp_path)
    assert any("column decimals 1" in e for e in res[R586_0012.name]), res[R586_0012.name]


def test_measurement_uncertainty_kinds():
    """D3: print resolution is no longer an uncertainty kind; unknown carries no value."""
    case = json.loads(WING.read_text())
    v = _value(case, "w2.5-8-44.16.smooth", "cd_min")
    assert v["uncertainty"]["kind"] == "not_stated" and "value" not in v["uncertainty"]
    for kind, extra, msg in (("print_resolution", {"value": 5e-5}, "print_resolution"),
                             ("not_stated", {"value": 5e-5}, "uncertainty"),
                             ("estimated", {}, "uncertainty")):
        bad = copy.deepcopy(case)
        _value(bad, "w2.5-8-44.16.smooth", "cd_min")["uncertainty"] = {
            "kind": kind, "basis": "mutation test basis", **extra}
        assert any(msg in e for e in _errs(bad, WING)), kind


def test_value_use_requires_a_reason():
    case = json.loads(R586_0012.read_text())
    bad = copy.deepcopy(case)
    _value(bad, "naca0012.re-8.370e6", "a0").pop("use_note")
    assert any("use_note" in e for e in _errs(bad, R586_0012))
    bad = copy.deepcopy(case)
    _value(bad, "naca0012.re-8.370e6", "a0").pop("use")
    assert any("'use' is a required property" in e for e in _errs(bad, R586_0012))


def test_d5_specific_messages():
    lad = json.loads(LADSON.read_text())
    bad = copy.deepcopy(lad)
    loc = bad["measurements"][0]["location"]
    loc.pop("table")
    loc["figure"] = "5"
    assert any("digitised is false" in e for e in _errs(bad, LADSON))
    bad = copy.deepcopy(lad)
    bad["transcription"].pop("first_read_file")
    assert any("first_read_file is required" in e for e in _errs(bad, LADSON))
    bad = copy.deepcopy(lad)
    bad["measurements"][0]["conditions"]["reynolds"] = 2.01e6
    assert any("!= printed 2e+06" in e for e in _errs(bad, LADSON))
    bad = copy.deepcopy(lad)
    bad["measurements"][0]["columns"][2].pop("uncertainty")
    assert any("no measurement uncertainty" in e for e in _errs(bad, LADSON))
    wing = json.loads(WING.read_text())
    _value(wing, "w2.5-8-44.16.smooth", "reynolds_e6").update(value=4.33, as_printed="4.33")
    assert any("!= printed" in e for e in _errs(wing, WING))
    nav = json.loads(NAVION.read_text())
    assert "first_read_file" not in nav["transcription"] and _errs(nav, NAVION) == []


def test_report586_usage_policy_is_encoded_in_the_data():
    """D4: the verifier's recommendation (benchmarks-verification.md §4) as per-value 'use'."""
    facility = {"cl_alpha", "cd_min", "cl_max", "cl_opt", "x_ac_ahead"}
    n = {"scored": 0, "reference_only": 0, "excluded": 0, "not_scored": 0}
    for c in bl.load_cases():
        if c["source"]["key"] != "JACOBS-SHERMAN-R586":
            continue
        for ds in c["measurements"]:
            re_ = ds["conditions"]["reynolds"]
            for v in ds["values"]:
                q, use = v["quantity"], v["use"]
                n[use] += 1
                if v.get("annotation") == "fn3":
                    assert use == "excluded"
                elif q == "y_ac_above":
                    assert use == "not_scored"
                elif re_ < 0.8e6:
                    assert use == "excluded" and "0.8 M" in v["use_note"]
                elif q in facility:
                    assert use == "reference_only"
                    assert "validated domains" in v["use_note"]
                    assert v["uncertainty"]["kind"] == "not_stated"
                elif re_ < 1.7e6:
                    assert (q, use) in {("alpha_l0", "reference_only"), ("cm_ac", "reference_only")}
                else:
                    assert q in ("alpha_l0", "cm_ac") and use == "scored"
                    u = v["uncertainty"]
                    # re-check R-D1: Report 460 limits (accidental + support), see the test below
                    assert (u["kind"], u["value"]) == ("stated", {"alpha_l0": 0.2,
                                                                  "cm_ac": 0.004}[q])
                    assert "Report 460" in u["basis"]
    # counted by hand from Table I: 16 alpha_l0 + 16 cm_ac at R_e >= 1.7 M; 46 values at
    # R_e < 0.8 M + 1 footnote-3 value; 20 y_ac; the remaining 113 are reference-only
    assert n == {"scored": 32, "reference_only": 113, "excluded": 47, "not_scored": 20}


#: NACA Report 460 (Jacobs, Ward & Pinkerton 1933, NTRS 19930091108), PRECISION section, read from
#: page renders: accidental errors 'believed to be within' alpha ±0.15 deg, C_m,c/4 ±0.003 (printed
#: p.45, PDF p.47); support interference alpha ±0.05 deg, C_m,c/4 ±0.001 (printed p.46, PDF p.48).
#: Report 586 p.4 refers the accuracy of its highest-R data to this report (its reference 2).
R460_LIMITS = {"alpha_l0": (0.15, 0.05), "cm_ac": (0.003, 0.001)}


def test_report586_scored_uncertainties_equal_the_report460_sums():
    """Re-check R-D1: each scored Report 586 value carries the worst-case linear sum of the
    Report 460 accidental and support-interference limits, kind 'stated', with a basis that cites
    the pages and names both components in order. (Replaces the former check that the verifier's
    estimates covered the Re-to-Re spread: the uncertainty is now a sourced measurement accuracy,
    and that spread partly reflects real Reynolds-number effects.)"""
    n = 0
    for c in bl.load_cases():
        if c["source"]["key"] != "JACOBS-SHERMAN-R586":
            continue
        assert [s["key"] for s in c["related_sources"]] == ["JACOBS-WARD-PINKERTON-R460"]
        assert c["related_sources"][0]["ntrs_id"] == "19930091108"
        for ds in c["measurements"]:
            for v in ds["values"]:
                if v["use"] != "scored":
                    continue
                acc, sup = R460_LIMITS[v["quantity"]]
                u = v["uncertainty"]
                assert u["kind"] == "stated" and u["value"] == pytest.approx(acc + sup, rel=1e-12)
                b = u["basis"]
                assert "Report 460" in b and "19930091108" in b and "Report 586 p.4" in b
                for page in ("printed p.45, PDF p.47", "printed p.46, PDF p.48"):
                    assert page in b, page
                assert b.index(f"{acc:g}") < b.index(f"{sup:g}")  # accidental, then support
                assert "worst-case" in b and "NOT included" in b and "turbulence" in b
                n += 1
    assert n == 32
