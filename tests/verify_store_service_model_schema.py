"""Canonical aircraft model: JSON Schema export and round trips checked with an independent
JSON Schema implementation (``jsonschema``, Draft 2020-12), not with pydantic.

* M1: the committed ``schemas/aircraft.schema.json`` is a valid Draft 2020-12 schema
  (metaschema check).
* M2: every fixture document, and the ``model_dump(mode="json")`` of its loaded model,
  validates against that schema (0 errors), also for rescaled variants with mixed unit forms.
* M3: load → dump → load is a canonical fixed point (byte-identical canonical JSON, same hash).
* M4: structural mutations are rejected by both pydantic and the schema.
* M5: semantic mutations (unit dimension, unknown unit, dangling reference, mirrored fin) are
  rejected by pydantic; what the schema says is only recorded (JSON Schema cannot express them).
* M6: the object form ``{"value": x}`` (unit omitted or null: SI) is accepted by both, and
  malformed object forms are rejected by both.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from jsonschema import Draft202012Validator

from aeroforge.model import canonical_json, load_aircraft, sha256_hex
from aeroforge.testing import example_aircraft_dict, example_multirotor_dict

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATH = ROOT / "schemas" / "aircraft.schema.json"
FT = 0.3048  # exact by definition (NIST SP 811 B.9)


def _schema() -> dict[str, Any]:
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


VALIDATOR = Draft202012Validator(_schema())


def _errors(doc: Any) -> list[str]:
    return [f"{'/'.join(map(str, e.absolute_path))}: {e.message[:160]}"
            for e in VALIDATOR.iter_errors(doc)]


def _fixtures() -> dict[str, dict[str, Any]]:
    return {
        "example_aircraft": example_aircraft_dict(),
        "example_multirotor": example_multirotor_dict(),
        "navion": json.loads((ROOT / "data/reference/navion/navion.aircraft.json").read_text()),
        "f16": json.loads(
            (ROOT / "data/reference/f16-tp1538/f16-tp1538.aircraft.json").read_text()),
    }


FIXTURES = _fixtures()


def test_m1_committed_schema_is_valid_draft_2020_12():
    schema = _schema()
    assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    Draft202012Validator.check_schema(schema)  # raises SchemaError if invalid


@pytest.mark.parametrize("name", sorted(FIXTURES))
def test_m2_input_and_dump_validate_against_schema(name):
    doc = FIXTURES[name]
    assert _errors(doc) == [], "input document"
    dumped = load_aircraft(copy.deepcopy(doc)).model_dump(mode="json")
    assert _errors(dumped) == [], "model_dump(mode='json')"


@pytest.mark.parametrize("name", sorted(FIXTURES))
def test_m3_load_dump_load_is_a_canonical_fixed_point(name):
    first = load_aircraft(copy.deepcopy(FIXTURES[name]))
    text1 = canonical_json(first.model_dump(mode="json"))
    second = load_aircraft(json.loads(text1))
    text2 = canonical_json(second.model_dump(mode="json"))
    assert text1 == text2
    assert sha256_hex(first.model_dump(mode="json")) == sha256_hex(second.model_dump(mode="json"))


def _si_metres(v: Any) -> float:
    """Independent reading of the fixture's length forms (number = SI, "x m")."""
    if isinstance(v, (int, float)):
        return float(v)
    num, unit = str(v).split()
    assert unit == "m", v
    return float(num)


def _length_form(x: float, form: int) -> Any:
    return [x, f"{x!r} m", {"value": x / FT, "unit": "ft"}, f"{x * 100.0!r} cm"][form]


@settings(max_examples=200, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(scales=st.lists(st.floats(0.5, 2.0), min_size=4, max_size=4),
       forms=st.lists(st.integers(0, 3), min_size=64, max_size=64))
def test_m2_m3_rescaled_variants_with_mixed_unit_forms(scales, forms):
    doc = example_aircraft_dict()
    k = 0
    for i, wing in enumerate(doc["geometry"]["wings"].values()):
        f = scales[i % len(scales)]
        for sec in wing["sections"]:
            sec["chord"] = _length_form(_si_metres(sec["chord"]) * f, forms[k % 64])
            k += 1
            sec["leading_edge"] = [_length_form(_si_metres(c) * f, forms[(k + j) % 64])
                                   for j, c in enumerate(sec["leading_edge"])]
            k += 3
    assert _errors(doc) == []
    model = load_aircraft(copy.deepcopy(doc))
    dumped = model.model_dump(mode="json")
    assert _errors(dumped) == []
    again = load_aircraft(json.loads(canonical_json(dumped))).model_dump(mode="json")
    assert canonical_json(again) == canonical_json(dumped)


def _structural_mutations() -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    d = example_aircraft_dict()
    del d["meta"]["vehicle_class"]
    out["missing_vehicle_class"] = d
    d = example_aircraft_dict()
    d["meta"]["vehicle_class"] = "spaceship"
    out["unknown_vehicle_class"] = d
    d = example_aircraft_dict()
    d["geometry"]["wings"]["1bad"] = d["geometry"]["wings"].pop("htail")
    out["bad_id_pattern"] = d
    d = example_aircraft_dict()
    d["foo"] = 1
    out["unknown_top_level_key"] = d
    d = example_aircraft_dict()
    d["geometry"]["wings"]["main_wing"]["sections"][0]["colour"] = "red"
    out["unknown_section_key"] = d
    d = example_aircraft_dict()
    d["geometry"]["wings"]["main_wing"]["sections"][0]["chord"] = [1.6]
    out["chord_as_array"] = d
    d = example_aircraft_dict()
    d["schema_version"] = "1"
    out["schema_version_as_string"] = d
    return out


STRUCTURAL = _structural_mutations()


@pytest.mark.parametrize("name", sorted(STRUCTURAL))
def test_m4_structural_mutations_rejected_by_model_and_schema(name):
    assert _errors(example_aircraft_dict()) == [], "the unmutated base must be valid"
    doc = STRUCTURAL[name]
    with pytest.raises(Exception):  # noqa: B017 - pydantic ValidationError or ValueError
        load_aircraft(copy.deepcopy(doc))
    assert _errors(doc), "pydantic rejects this document but the JSON Schema accepts it"


def _semantic_mutations() -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    d = example_aircraft_dict()
    d["geometry"]["wings"]["main_wing"]["sections"][0]["chord"] = "3 kg"
    out["wrong_dimension"] = d
    d = example_aircraft_dict()
    d["geometry"]["wings"]["main_wing"]["sections"][0]["chord"] = "3 parsecs"
    out["unknown_unit"] = d
    d = example_aircraft_dict()
    d["geometry"]["wings"]["main_wing"]["sections"][0]["airfoil"] = "no_such_airfoil"
    out["dangling_airfoil"] = d
    d = example_aircraft_dict()
    d["geometry"]["wings"]["fin"] = {
        "role": "vertical_tail", "symmetric": True,
        "sections": [{"leading_edge": [7.0, 0.0, 0.5], "chord": 1.0, "airfoil": "naca0012"},
                     {"leading_edge": [7.3, 0.0, 1.7], "chord": 0.6, "airfoil": "naca0012"}],
    }
    out["mirrored_fin_on_centreline"] = d
    return out


SEMANTIC = _semantic_mutations()
#: What the schema says about each semantic mutation (filled by the test, printed with -s).
SCHEMA_VERDICT: dict[str, bool] = {}


@pytest.mark.parametrize("name", sorted(SEMANTIC))
def test_m5_semantic_mutations_rejected_by_model(name):
    assert _errors(example_aircraft_dict()) == [], "the unmutated base must be valid"
    doc = SEMANTIC[name]
    with pytest.raises(Exception):  # noqa: B017
        load_aircraft(copy.deepcopy(doc))
    SCHEMA_VERDICT[name] = not _errors(doc)
    print(f"M5 {name}: schema {'accepts' if SCHEMA_VERDICT[name] else 'rejects'}")


# --- M6: object form of a quantity without a unit -------------------------------------------------
def _put(d: dict[str, Any], where: str, value: Any) -> None:
    if where == "chord":
        d["geometry"]["wings"]["main_wing"]["sections"][0]["chord"] = value
    elif where == "bound":
        d["constraints"]["C-SM"]["bound"] = value
    elif where == "range_target":
        d["requirements"]["REQ-RANGE"]["target"] = value
    elif where == "load_factor_target":
        d["requirements"]["REQ-N"] = {"kind": "limit_load_factor", "title": "Limit load",
                                      "comparator": ">=", "target": value}
    else:
        raise ValueError(where)


def _verdicts(where: str, value: Any) -> tuple[bool, bool]:
    d = example_aircraft_dict()
    _put(d, where, value)
    try:
        load_aircraft(copy.deepcopy(d))
        model = True
    except Exception:
        model = False
    return model, not _errors(d)


UNITLESS = {"no_unit": {"value": 3}, "null_unit": {"value": 3, "unit": None}}
MALFORMED = {"no_value": {"unit": "m"}, "numeric_unit": {"value": 1, "unit": 3},
             "string_value": {"value": "1", "unit": "m"},
             "extra_key": {"value": 1, "unit": "m", "x": 1}}


@pytest.mark.parametrize("form", sorted(UNITLESS))
@pytest.mark.parametrize("where", ["chord", "bound", "load_factor_target"])
def test_m6_unitless_object_form_accepted_by_model_and_schema(where, form):
    """A unit omitted or null means SI (``units.parse_quantity``); the schema says the same."""
    assert _verdicts(where, UNITLESS[form]) == (True, True)


@pytest.mark.parametrize("form", sorted(UNITLESS))
def test_m6_unitless_range_target_is_refused_by_the_kind_dimension_rule(form):
    """A unit-less target is dimensionless; ``range`` needs a length. Like M5, a rule the
    schema cannot state: only the model refuses it."""
    model, schema = _verdicts("range_target", UNITLESS[form])
    print(f"M6 range target {form}: model {'accepts' if model else 'rejects'}, "
          f"schema {'accepts' if schema else 'rejects'}")
    assert not model


@pytest.mark.parametrize("form", sorted(MALFORMED))
@pytest.mark.parametrize("where", ["chord", "bound", "range_target"])
def test_m6n_malformed_object_forms_rejected_by_model_and_schema(where, form):
    assert _verdicts(where, MALFORMED[form]) == (False, False)
