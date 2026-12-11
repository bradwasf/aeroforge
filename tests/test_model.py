"""Canonical aircraft model: validation, units, round-trip, canonical JSON, schema export."""

from __future__ import annotations

import copy
import json
import math

import pytest
from hypothesis import given
from hypothesis import strategies as st
from pydantic import ValidationError

from aeroforge.model import (
    MIGRATIONS,
    Aircraft,
    canonical_json,
    load_aircraft,
    load_aircraft_file,
    load_aircraft_json,
    migrate,
    sha256_hex,
    unit_at,
)
from aeroforge.model.introspect import aircraft_schema
from aeroforge.model.schema import DEFAULT_SCHEMA_PATH, schema_text
from aeroforge.testing import example_aircraft, example_aircraft_dict


def test_fixture_validates_and_is_labelled():
    a = example_aircraft()
    assert a.meta.data_status == "test_fixture"
    assert a.geometry.wings["main_wing"].sections[0].chord == 1.6
    # unit conversion at validation: 2 deg -> rad, 180 hp -> W, 8000 ft -> m
    assert a.geometry.wings["main_wing"].sections[0].twist == 2 * (math.pi / 180.0)
    assert a.propulsion.engines["engine"].max_power == 180 * (
        550.0 * 0.3048 * (0.45359237 * 9.80665)
    )  # HP = 550 ft·lbf/s
    assert a.operating_conditions["cruise"].altitude == 8000 * 0.3048
    assert a.requirements["REQ-RANGE"].target.model_dump() == {"value": 926000.0, "unit": "m"}
    # derived default: aileron mirrors antisymmetrically
    assert a.geometry.wings["main_wing"].control_surfaces["aileron"].mirror == "antisymmetric"


def test_round_trip_is_identity_and_hash_stable():
    a = example_aircraft()
    d = a.to_canonical_dict()
    b = Aircraft.model_validate(d)
    assert b == a
    assert canonical_json(b) == canonical_json(a)
    c = Aircraft.model_validate_json(canonical_json(a))
    assert sha256_hex(c) == sha256_hex(a)


def test_si_and_unit_inputs_give_identical_hash():
    d = example_aircraft_dict()
    d2 = copy.deepcopy(d)
    d2["geometry"]["wings"]["main_wing"]["sections"][0]["chord"] = 1.6
    d2["geometry"]["wings"]["main_wing"]["sections"][0]["chord"] = {"value": 160, "unit": "cm"}
    assert sha256_hex(Aircraft.model_validate(d)) == sha256_hex(Aircraft.model_validate(d2))


def test_canonical_json_is_key_order_independent_and_normalises():
    assert canonical_json({"b": 1, "a": [-0.0, 0.1]}) == '{"a":[0.0,0.1],"b":1}'
    with pytest.raises(ValueError):
        canonical_json({"x": float("nan")})


@given(
    st.dictionaries(
        st.text(min_size=1, max_size=5),
        st.floats(allow_nan=False, allow_infinity=False),
        max_size=8,
    )
)
def test_canonical_json_deterministic(d):
    rev = dict(reversed(list(d.items())))
    assert canonical_json(d) == canonical_json(rev)
    assert json.loads(canonical_json(d)) == {k: (0.0 if v == 0 else v) for k, v in d.items()}


@pytest.mark.parametrize(
    ("path", "value", "match"),
    [
        (("geometry", "wings", "main_wing", "sections", 0, "chord"), "3 kg", "dimension mass"),
        (("geometry", "wings", "main_wing", "sections", 0, "chord"), "3 parsecs", "unknown unit"),
        (("geometry", "wings", "main_wing", "sections", 0, "chord"), -1, "greater than 0"),
        (("geometry", "wings", "main_wing", "sections", 0, "airfoil"), "nope", "unknown 'nope'"),
        (("geometry", "wings", "main_wing", "sections", 1, "leading_edge"), [2, -1, 0], "y >= 0"),
        (("requirements", "REQ-RANGE", "target"), "3 kg", "length target"),
        (("operating_conditions", "cruise", "mach"), 0.2, "exactly one"),
        (("geometry", "rotors", "prop", "spin_axis"), [-1, 0.1, 0], "unit vector"),
        (("geometry", "wings", "vtail", "symmetric"), True, "symmetry plane"),
        (("geometry", "rotors", "prop", "powertrain"), "nope", "unknown 'nope'"),
        (("geometry", "rotors", "prop", "pitch_min"), "10 deg", "variable-pitch"),
        (("meta", "vehicle_class"), "rotorcraft", "main_rotor"),
        (("meta", "vehicle_class"), "lighter_than_air", "lifting_gas"),
        (("meta", "vehicle_class"), "submarine", "vehicle_class"),
        (("uncertainty", "U-CHORD", "distribution", "std"), "1 deg", "does not match"),
        (("uncertainty", "U-CHORD", "pointer"), "/meta/name", "not numeric"),
        (("constraints", "C-SM", "expression"), "__import__('os')", "disallowed|bare name|only"),
        (
            ("geometry", "wings", "main_wing", "control_surfaces", "flap", "deflection_min"),
            "-5 deg",
            "flap",
        ),
        (("meta", "unexpected"), 1, "Extra inputs"),
    ],
)
def test_invalid_inputs_rejected(path, value, match):
    d = example_aircraft_dict()
    node = d
    for k in path[:-1]:
        node = node[k]
    node[path[-1]] = value
    with pytest.raises(ValidationError, match=match):
        Aircraft.model_validate(d)


def test_duplicate_control_surface_ids_rejected():
    d = example_aircraft_dict()
    cs = d["geometry"]["wings"]["main_wing"]["control_surfaces"]["aileron"]
    d["geometry"]["wings"]["htail"]["control_surfaces"]["aileron"] = cs
    with pytest.raises(ValidationError, match="control surface id 'aileron'"):
        Aircraft.model_validate(d)


def test_constraint_margin():
    a = example_aircraft()
    c = a.constraints["C-SM"]
    assert c.margin({"stability.static_margin": 0.12}) == pytest.approx(0.07, abs=1e-15)
    with pytest.raises(KeyError):
        c.margin({})


def test_unit_at():
    d = example_aircraft().to_canonical_dict()
    assert unit_at("/geometry/wings/main_wing/sections/0/chord") == "m"
    assert unit_at("/geometry/wings/main_wing/sections/0/twist") == "rad"
    assert unit_at("/geometry/wings/main_wing/sections/0/leading_edge/2") == "m"
    assert unit_at("/propulsion/engines/engine/bsfc", d) == "kg/J"
    assert unit_at("/mass/items/empty/mass") == "kg"
    assert unit_at("/requirements/REQ-RANGE/target/value", d) == "m"
    assert unit_at("/meta/name") is None


def _numeric_leaves(node, defs, path, out, seen):
    if "$ref" in node:
        name = node["$ref"].rsplit("/", 1)[-1]
        if name in seen:
            return
        _numeric_leaves(defs[name], defs, path, out, seen | {name})
        return
    if node.get("type") in ("number", "integer"):
        out.append((path, node))
        return
    for b in node.get("anyOf", []) + node.get("oneOf", []):
        if "unit" in node:
            return  # quantity wrapper carries the unit for all its input forms
        _numeric_leaves(b, defs, path, out, seen)
    for k, v in node.get("properties", {}).items():
        _numeric_leaves(v, defs, f"{path}/{k}", out, seen)
    for v in node.get("patternProperties", {}).values():
        _numeric_leaves(v, defs, f"{path}/*", out, seen)
    if isinstance(node.get("additionalProperties"), dict):
        _numeric_leaves(node["additionalProperties"], defs, f"{path}/*", out, seen)
    for i, v in enumerate(node.get("prefixItems", [])):
        _numeric_leaves(v, defs, f"{path}/{i}", out, seen)
    if isinstance(node.get("items"), dict):
        _numeric_leaves(node["items"], defs, f"{path}/*", out, seen)


def test_every_numeric_field_declares_a_unit():
    schema = aircraft_schema("serialization")
    leaves: list = []
    _numeric_leaves(schema, schema["$defs"], "", leaves, frozenset())
    assert len(leaves) > 50
    exempt = {"/schema_version"}
    # Quantity.value is the generic form: its unit is stored alongside in Quantity.unit
    missing = [
        p for p, n in leaves if "unit" not in n and p not in exempt and not p.endswith("/value")
    ]
    assert missing == []


def test_committed_schema_is_current():
    assert DEFAULT_SCHEMA_PATH.read_text(encoding="utf-8") == schema_text(), (
        "regenerate with: uv run python -m aeroforge.model.schema"
    )


def test_schema_accepts_unit_input_forms():
    schema = json.loads(schema_text())
    chord = schema["$defs"]["WingSection"]["properties"]["chord"]
    assert chord["unit"] == "m"
    assert {b.get("type") for b in chord["anyOf"]} == {"number", "string", "object"}


def test_migration_hook(monkeypatch):
    d = example_aircraft_dict()
    with pytest.raises(ValueError, match="newer"):
        migrate({**d, "schema_version": 99})
    with pytest.raises(ValueError, match="no integer"):
        migrate({k: v for k, v in d.items() if k != "schema_version"})

    # simulate a historical version 0 whose 'meta' was called 'info'
    def v0_to_v1(doc):
        doc = dict(doc)
        doc["meta"] = doc.pop("info")
        doc["schema_version"] = 1
        return doc

    monkeypatch.setitem(MIGRATIONS, 0, v0_to_v1)
    old = {k: v for k, v in d.items() if k != "meta"} | {"info": d["meta"], "schema_version": 0}
    a = load_aircraft(old)
    assert a == example_aircraft()
    assert "info" in old  # input not mutated


def test_load_from_file(tmp_path):
    p = tmp_path / "aircraft.json"
    p.write_text(canonical_json(example_aircraft()), encoding="utf-8")
    assert load_aircraft_file(p) == example_aircraft()
    assert load_aircraft_json(p.read_text()) == example_aircraft()
    with pytest.raises(TypeError):  # text is never interpreted as a path
        load_aircraft(str(p))  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        load_aircraft_file(str(p))  # type: ignore[arg-type]


def test_multirotor_fixture_and_class_rules():
    from aeroforge.testing import example_multirotor_dict

    d = example_multirotor_dict()
    a = Aircraft.model_validate(d)
    assert a.geometry.wings == {} and len(a.geometry.rotors) == 4
    assert a.geometry.rotors["r1"].rotation == "left_hand"
    # removing rotors breaks the multirotor definition
    d2 = example_multirotor_dict()
    d2["geometry"]["rotors"] = {"r0": d2["geometry"]["rotors"]["r0"]}
    with pytest.raises(ValidationError, match="at least two 'lift_rotor'"):
        Aircraft.model_validate(d2)
    # same rotors are fine for the permissive 'other' class
    d2["meta"]["vehicle_class"] = "other"
    Aircraft.model_validate(d2)


def test_rotor_blade_definition_rules():
    from aeroforge.testing import example_multirotor_dict

    d = example_multirotor_dict()
    r = d["geometry"]["rotors"]["r0"]
    r["solidity"] = 0.1  # both stations and solidity
    with pytest.raises(ValidationError, match="exactly one of 'stations' or 'solidity'"):
        Aircraft.model_validate(d)
    d = example_multirotor_dict()
    d["geometry"]["rotors"]["r0"]["root_cutout"] = 0.2  # first station at 0.15 < cut-out
    with pytest.raises(ValidationError, match="root cut-out"):
        Aircraft.model_validate(d)


def test_turbofan_cannot_drive_rotor():
    d = example_aircraft_dict()
    d["propulsion"]["engines"]["engine"] = {
        "type": "turbofan",
        "position": [3, 0, 0],
        "max_thrust": "10 kN",
        "fuel_tanks": ["wing_tanks"],
    }
    with pytest.raises(ValidationError, match="turbofan cannot drive a rotor"):
        Aircraft.model_validate(d)


def test_lighter_than_air_body():
    d = {
        "schema_version": 1,
        "meta": {
            "name": "TEST-ONLY blimp",
            "vehicle_class": "lighter_than_air",
            "data_status": "test_fixture",
        },
        "geometry": {
            "bodies": {
                "envelope": {
                    "role": "envelope",
                    "stations": [
                        {"center": [0, 0, 0], "width": 0, "height": 0},
                        {"center": [10, 0, 0], "width": 6, "height": 6},
                        {"center": [30, 0, 0], "width": 0, "height": 0},
                    ],
                    "lifting_gas": {"gas": "helium", "volume": "300 m^3"},
                }
            }
        },
    }
    a = Aircraft.model_validate(d)
    assert a.geometry.bodies["envelope"].lifting_gas.volume == 300.0
