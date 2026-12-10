"""Result-document validator: a small stdlib implementation of the JSON Schema subset used by
``benchmarks/schema/result.schema.json`` (no third-party dependency in the harness path).

Supported keywords: ``type`` (string or list), ``required``, ``properties``,
``additionalProperties`` (boolean), ``enum``, ``items``, ``minimum``, ``maximum``,
``minItems``, ``maxItems``, ``$ref`` (``#/$defs/<name>`` only). Any other keyword in the schema
is rejected so the schema cannot silently use something this validator ignores.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

SCHEMA_PATH = Path(__file__).resolve().parents[1] / "schema" / "result.schema.json"

_SUPPORTED = {
    "$schema", "$id", "title", "description", "$defs", "$ref", "type", "required",
    "properties", "additionalProperties", "enum", "items", "minimum", "maximum",
    "minItems", "maxItems",
}  # fmt: skip

_TYPES: dict[str, tuple[type, ...]] = {
    "object": (dict,),
    "array": (list,),
    "string": (str,),
    "number": (int, float),
    "integer": (int,),
    "boolean": (bool,),
    "null": (type(None),),
}


def load_schema(path: Path = SCHEMA_PATH) -> dict[str, Any]:
    return json.loads(path.read_text())


def _type_ok(value: Any, t: str) -> bool:
    if t in ("number", "integer") and isinstance(value, bool):
        return False
    if t == "integer" and isinstance(value, float):
        return value.is_integer()
    return isinstance(value, _TYPES[t])


def _check(value: Any, schema: dict[str, Any], root: dict[str, Any], path: str) -> list[str]:
    unknown = set(schema) - _SUPPORTED
    if unknown:
        return [f"{path}: schema uses unsupported keyword(s) {sorted(unknown)}"]
    if "$ref" in schema:
        ref = schema["$ref"]
        if not ref.startswith("#/$defs/"):
            return [f"{path}: unsupported $ref {ref}"]
        return _check(value, root["$defs"][ref.removeprefix("#/$defs/")], root, path)
    errs: list[str] = []
    if "type" in schema:
        types = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        if not any(_type_ok(value, t) for t in types):
            return [f"{path}: expected {types}, got {type(value).__name__}"]
    if "enum" in schema and value not in schema["enum"]:
        errs.append(f"{path}: {value!r} not in {schema['enum']}")
    is_num = isinstance(value, int | float) and not isinstance(value, bool)
    if is_num and "minimum" in schema and value < schema["minimum"]:
        errs.append(f"{path}: {value} < minimum {schema['minimum']}")
    if is_num and "maximum" in schema and value > schema["maximum"]:
        errs.append(f"{path}: {value} > maximum {schema['maximum']}")
    if isinstance(value, dict):
        for key in schema.get("required", []):
            if key not in value:
                errs.append(f"{path}: missing required '{key}'")
        props = schema.get("properties", {})
        if schema.get("additionalProperties") is False:
            for key in value:
                if key not in props:
                    errs.append(f"{path}: unexpected property '{key}'")
        for key, sub in props.items():
            if key in value:
                errs.extend(_check(value[key], sub, root, f"{path}.{key}"))
    if isinstance(value, list):
        if "minItems" in schema and len(value) < schema["minItems"]:
            errs.append(f"{path}: fewer than {schema['minItems']} items")
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            errs.append(f"{path}: more than {schema['maxItems']} items")
        if "items" in schema:
            for i, item in enumerate(value):
                errs.extend(_check(item, schema["items"], root, f"{path}[{i}]"))
    return errs


def validate(doc: Any, schema: dict[str, Any] | None = None) -> list[str]:
    """Return a list of human-readable violations (empty if ``doc`` is valid)."""
    schema = schema or load_schema()
    errs = _check(doc, schema, schema, "$")
    # Semantic rules the schema cannot express.
    if not errs:
        load = doc["load"]
        expect = (
            max([load["before"][0], load["after"][0], load["max_1min_sampled"]])
            > load["threshold_1min"]
        )
        if expect and not load["host_loaded"]:
            errs.append("$.load: load exceeded threshold but host_loaded is false")
        for i, w in enumerate(doc["workloads"]):
            if w["repetitions"] != len(w["samples"]):
                errs.append(f"$.workloads[{i}]: repetitions != number of samples")
            if load["host_loaded"] and not w["host_loaded"]:
                # a workload inside a loaded run is loaded; the per-workload flag can only be stricter
                errs.append(f"$.workloads[{i}]: run is host_loaded but workload is not")
    return errs


def validate_file(path: Path) -> list[str]:
    return validate(json.loads(Path(path).read_text()))
