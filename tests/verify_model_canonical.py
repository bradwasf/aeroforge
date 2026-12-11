"""Independent verification: canonical JSON and hash determinism (revision ids, cache keys)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from aeroforge.model import Aircraft
from aeroforge.model.canonical import canonical_json, normalize, sha256_hex
from aeroforge.testing import example_aircraft_dict

_SCALAR = st.one_of(
    st.none(),
    st.booleans(),
    st.integers(-(2**70), 2**70),
    st.floats(allow_nan=False, allow_infinity=False),
    st.text(),
)
_JSON = st.recursive(
    _SCALAR,
    lambda ch: st.one_of(
        st.lists(ch, max_size=4), st.dictionaries(st.text(max_size=4), ch, max_size=4)
    ),
    max_leaves=25,
)


@settings(max_examples=400, deadline=None)
@given(_JSON)
def test_canonical_json_round_trips_to_same_hash(doc):
    """Revision integrity re-hashes json.loads(file); that must reproduce the id."""
    try:
        text = canonical_json(doc)
    except UnicodeEncodeError:  # lone surrogates cannot be UTF-8 encoded -> rejected (ok)
        return
    assert sha256_hex(json.loads(text)) == sha256_hex(doc)


@settings(max_examples=200, deadline=None)
@given(st.dictionaries(st.text(max_size=5), _SCALAR, max_size=8))
def test_hash_independent_of_dict_insertion_order(d):
    rev = dict(reversed(list(d.items())))
    try:
        assert sha256_hex(d) == sha256_hex(rev)
    except UnicodeEncodeError:
        pass


def test_negative_zero_nan_inf():
    assert canonical_json({"a": -0.0}) == canonical_json({"a": 0.0}) == '{"a":0.0}'
    assert canonical_json([-0.0, 0.0]) == "[0.0,0.0]"
    for bad in (float("nan"), float("inf"), float("-inf")):
        with pytest.raises(ValueError):
            canonical_json({"x": [bad]})
    with pytest.raises(TypeError):
        normalize({1: 2})
    with pytest.raises(TypeError):
        normalize({"s": {1, 2}})


def test_float_repr_is_shortest_round_trip():
    for v in (0.1, 1 / 3, 1e-300, 5e-324, 1.7976931348623157e308, 1e16, 123456789.0):
        assert float(json.loads(canonical_json(v))) == v
    assert canonical_json(1.0) == "1.0" and canonical_json(1) == "1"
    assert canonical_json(True) == "true"


def test_unicode_is_not_normalised_documented():
    """Observation: NFC 'é' and NFD 'e\\u0301' hash differently (bytes differ). Free-text
    fields only; ids are ASCII by schema. Recorded in the report, not a defect."""
    assert sha256_hex({"n": "\u00e9"}) != sha256_hex({"n": "e\u0301"})
    assert canonical_json({"n": "\u00e9"}) == '{"n":"\u00e9"}'


def test_hash_identical_across_processes_and_hash_seeds(tmp_path: Path):
    doc = Aircraft.model_validate(example_aircraft_dict()).model_dump(mode="json")
    doc["meta"]["description"] = 'unicode: \u00e9\u4e2d\U0001f680 / ~ \\ "'
    local = sha256_hex(doc)
    src = tmp_path / "doc.json"
    src.write_text(json.dumps(doc), encoding="utf-8")
    code = (
        "import json,sys;from aeroforge.model.canonical import sha256_hex;"
        "d=json.loads(open(sys.argv[1],encoding='utf-8').read());"
        "d=dict(reversed(list(d.items())));print(sha256_hex(d))"
    )
    for seed in ("0", "1", "12345"):
        env = {**os.environ, "PYTHONHASHSEED": seed}
        out = subprocess.run(
            [sys.executable, "-c", code, str(src)],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        assert out.stdout.strip() == local


def test_model_hash_stable_under_equivalent_unit_inputs():
    """'5.5 m', 5.5, {'value': 5.5, 'unit': 'm'} and '550 cm' (0.01 × 550 rounds to exactly
    5.5) must give the identical canonical model."""
    hashes = set()
    for tip in ("5.5 m", 5.5, {"value": 5.5, "unit": "m"}, "550 cm"):
        d = example_aircraft_dict()
        d["geometry"]["wings"]["main_wing"]["sections"][1]["leading_edge"][1] = tip
        hashes.add(sha256_hex(Aircraft.model_validate(d)))
    assert len(hashes) == 1
