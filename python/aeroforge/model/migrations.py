"""Schema-version migrations for aircraft JSON documents.

``MIGRATIONS[n]`` upgrades a raw document from schema version ``n`` to ``n + 1``. Each
migration is a pure function on a JSON dict and must set ``schema_version`` to ``n + 1``.
Documents without ``schema_version`` are rejected (no guessing). Version 1 is the first
published schema, so the registry is currently empty.
"""

from __future__ import annotations

import copy
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from aeroforge.model.aircraft import SCHEMA_VERSION, Aircraft

__all__ = ["MIGRATIONS", "load_aircraft", "migrate"]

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


def load_aircraft(source: dict[str, Any] | str | Path) -> Aircraft:
    """Load, migrate and validate an aircraft document (dict, JSON text, or file path)."""
    if isinstance(source, Path) or (
        isinstance(source, str) and not source.lstrip().startswith("{")
    ):
        data = json.loads(Path(source).read_text(encoding="utf-8"))
    elif isinstance(source, str):
        data = json.loads(source)
    else:
        data = source
    return Aircraft.model_validate(migrate(data))
