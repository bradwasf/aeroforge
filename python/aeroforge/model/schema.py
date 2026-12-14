"""JSON Schema export: ``python -m aeroforge.model.schema [path]``.

Writes the *validation-mode* schema (it accepts the unit-annotated input forms) to
``schemas/aircraft.schema.json``. ``tests/test_model_schema.py`` fails if the committed file
is out of date.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from aeroforge.model.aircraft import SCHEMA_VERSION, Aircraft

__all__ = ["DEFAULT_SCHEMA_PATH", "export_schema", "schema_text"]

DEFAULT_SCHEMA_PATH = Path(__file__).resolve().parents[3] / "schemas" / "aircraft.schema.json"
SCHEMA_ID = f"https://aeroforge.dev/schemas/aircraft/{SCHEMA_VERSION}.json"


def _close_id_maps(node: Any) -> None:
    """Id-keyed maps (``dict[Id, ...]``) come out of pydantic as ``patternProperties`` alone,
    which JSON Schema does not use to refuse other keys. The model refuses an id that does
    not match, so the schema says so too (``additionalProperties: false``)."""
    if isinstance(node, dict):
        pp = node.get("patternProperties")
        if (isinstance(pp, dict) and len(pp) == 1 and "properties" not in node
                and "additionalProperties" not in node):
            node["additionalProperties"] = False
        for v in node.values():
            _close_id_maps(v)
    elif isinstance(node, list):
        for v in node:
            _close_id_maps(v)


def aircraft_json_schema() -> dict[str, Any]:
    schema = Aircraft.model_json_schema(mode="validation")
    _close_id_maps(schema)
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": SCHEMA_ID,
        "x-schema-version": SCHEMA_VERSION,
        **schema,
    }


def schema_text() -> str:
    return json.dumps(aircraft_json_schema(), indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def export_schema(path: Path = DEFAULT_SCHEMA_PATH) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(schema_text(), encoding="utf-8")
    return path


if __name__ == "__main__":
    print(export_schema(Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_SCHEMA_PATH))
