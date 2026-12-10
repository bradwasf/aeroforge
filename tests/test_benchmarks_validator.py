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
    spec = importlib.util.spec_from_file_location(f"aeroforge_bench_{name}", BENCH / f"{name}.py")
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
