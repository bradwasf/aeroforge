"""Schema-version migrations for aircraft JSON documents.

``MIGRATIONS[n]`` upgrades a raw document from schema version ``n`` to ``n + 1``. Each
migration is a pure function on a JSON dict and must set ``schema_version`` to ``n + 1``.
Documents without ``schema_version`` are rejected (no guessing). Version 1 is the first
published schema, so the registry is currently empty.
"""

from __future__ import annotations

import copy
import json
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from aeroforge.model.aircraft import SCHEMA_VERSION, Aircraft

__all__ = ["MIGRATIONS", "load_aircraft", "load_aircraft_file", "load_aircraft_json", "migrate"]

Migration = Callable[[dict[str, Any]], dict[str, Any]]
MIGRATIONS: dict[int, Migration] = {}


def migrate(data: dict[str, Any], target: int = SCHEMA_VERSION) -> dict[str, Any]:
    """Return a copy of ``data`` upgraded to schema version ``target``."""
    v = data.get("schema_version")
    if not isinstance(v, int) or isinstance(v, bool):
        raise ValueError("aircraft document has no integer 'schema_version'")
    if v > target:
        raise ValueError(
            f"aircraft document schema_version {v} is newer than this AeroForge ({target})"
        )
    out = copy.deepcopy(data)
    while v < target:
        step = MIGRATIONS.get(v)
        if step is None:
            raise ValueError(f"no migration from schema_version {v}")
        out = step(out)
        if out.get("schema_version") != v + 1:
            raise RuntimeError(f"migration from {v} did not set schema_version to {v + 1}")
        v += 1
    return out


def load_aircraft(source: Mapping[str, Any]) -> Aircraft:
    """Migrate and validate an aircraft document given as a JSON-compatible mapping.

    Text and files have their own functions (:func:`load_aircraft_json`,
    :func:`load_aircraft_file`) so user-supplied text can never be mistaken for a path.
    """
    if not isinstance(source, Mapping):
        raise TypeError(
            "load_aircraft takes a mapping; use load_aircraft_json(text) or "
            "load_aircraft_file(path)"
        )
    return Aircraft.model_validate(migrate(dict(source)))


def load_aircraft_json(text: str | bytes) -> Aircraft:
    """Parse JSON text and load it with :func:`load_aircraft`."""
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("aircraft JSON must be an object")
    return load_aircraft(data)


def load_aircraft_file(path: Path) -> Aircraft:
    """Read an ``aircraft.json`` file and load it with :func:`load_aircraft`."""
    if not isinstance(path, Path):
        raise TypeError("load_aircraft_file takes a pathlib.Path")
    return load_aircraft_json(path.read_bytes())
