"""Independent mutation tests of the benchmark validator (T12) — PR #32 verification.

Each mutation is applied to a copy of a committed case; the validator must report it.
Confirmed gaps are ``xfail(strict=True)`` with defect ID D5.
"""

from __future__ import annotations

import copy
import json
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "validation" / "benchmarks"))

import benchlib as bl  # noqa: E402

LAD = bl.load_case(bl.CASES_DIR / "ladson1988.naca0012.m015.free.json")
R586 = bl.load_case(bl.CASES_DIR / "jacobs1937.naca0012.vdt.json")


def _set_cell(c, row, col, text):
    c["measurements"][0]["as_printed_rows"][row][col] = text
    c["measurements"][0]["rows"][row][col] = float(text)


MUTATIONS = {
    "schema: extra key": (LAD, lambda c: c.__setitem__("x", 1)),
    "schema: bad status": (LAD, lambda c: c.__setitem__("status", "ok")),
    "schema: bad sha": (LAD, lambda c: c["source"].__setitem__("pdf_sha256", "00")),
    "duplicate dataset id": (LAD, lambda c: c["measurements"].append(copy.deepcopy(
        c["measurements"][0]))),
    "duplicate scalar name": (R586, lambda c: c["measurements"][0]["values"].append(
        copy.deepcopy(c["measurements"][0]["values"][0]))),
    "value != printed": (LAD, lambda c: c["measurements"][0]["rows"][0].__setitem__(2, -0.431)),
    "OCR artefact": (LAD, lambda c: c["measurements"][0]["as_printed_rows"][7].__setitem__(
        2, "l.0450")),
    # c_l .1940 -> .1950: l/d 31.29 inconsistent beyond the rounding bound (0.038)
    "l/d inconsistent via c_l": (LAD, lambda c: _set_cell(c, 3, 2, ".1950")),
    "l/d inconsistent via l/d": (LAD, lambda c: _set_cell(c, 3, 4, "31.39")),
    "differs from first read": (LAD, lambda c: _set_cell(c, 0, 1, ".00731")),
    "annotation mismatch": (R586, lambda c: c["measurements"][0]["values"][2].__setitem__(
        "annotation", "B")),
    "unknown unit": (LAD, lambda c: c["measurements"][0]["columns"][2].__setitem__("unit", "N")),
}


@pytest.mark.parametrize("name", sorted(MUTATIONS))
def test_t12_validator_rejects_mutation(name):
    base, mutate = MUTATIONS[name]
    c = copy.deepcopy(base)
    assert not bl.validate_case(c)
    mutate(c)
    assert bl.validate_case(c), name


def test_t12_duplicate_case_id_and_malformed_json_across_files(tmp_path):
    for p in bl.case_paths():
        shutil.copy(p, tmp_path)
    (tmp_path / "zz-dup.json").write_text(json.dumps(LAD), encoding="utf-8")
    (tmp_path / "zz-bad.json").write_text("{nope", encoding="utf-8")
    res = bl.validate_all(tmp_path)
    assert any("duplicate case id" in e for e in res["zz-dup.json"])
    assert res["zz-bad.json"] and "invalid JSON" in res["zz-bad.json"][0]
    assert not any(v for k, v in res.items() if not k.startswith("zz-"))


D5 = "defect D5: validator does not enforce D-015 / honesty invariants ({})"


@pytest.mark.xfail(strict=True, reason=D5.format("figure-located data marked digitised: false"))
def test_d5_figure_location_requires_digitised_true():
    c = copy.deepcopy(LAD)
    loc = c["measurements"][0]["location"]
    loc.pop("table")
    loc["figure"] = "5"
    assert bl.validate_case(c)


@pytest.mark.xfail(strict=True, reason=D5.format("first-read file not required"))
def test_d5_first_read_file_is_required_for_transcribed_cases():
    c = copy.deepcopy(LAD)
    c["transcription"].pop("first_read_file")
    assert bl.validate_case(c)


@pytest.mark.xfail(strict=True, reason=D5.format("scored quantity without uncertainty accepted"))
def test_d5_scored_quantity_requires_uncertainty():
    c = copy.deepcopy(R586)
    c["measurements"][0]["values"][1].pop("uncertainty")  # a0
    assert bl.validate_case(c)


@pytest.mark.xfail(strict=True, reason=D5.format("conditions.reynolds not checked vs printed R"))
def test_d5_reynolds_must_agree_with_printed_block_label():
    c = copy.deepcopy(LAD)
    c["measurements"][0]["conditions"]["reynolds"] = 3.0e6  # block label says 2.00 x 10^6
    assert bl.validate_case(c)
