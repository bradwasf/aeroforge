"""Canonical JSON serialisation and hashing.

Canonical form (used for revision ids, model hashes and graph cache keys):

* UTF-8 JSON, object keys sorted, separators ``","`` and ``":"``, no insignificant whitespace,
  non-ASCII characters emitted literally;
* floats rendered by ``repr`` (shortest round-trip representation, Python ≥ 3.1), with
  ``-0.0`` normalised to ``0.0``; NaN and ±Inf are rejected;
* ints stay ints, bools stay bools (pydantic dumps are type-stable, so a float field is
  always rendered as a float, e.g. ``1.0``);
* tuples are serialised as arrays.
"""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any

from pydantic import BaseModel

__all__ = ["canonical_json", "normalize", "sha256_hex"]


def normalize(obj: Any) -> Any:
    """Return a JSON-compatible copy with canonical scalar values."""
    if isinstance(obj, BaseModel):
        obj = obj.model_dump(mode="json")
    if isinstance(obj, bool) or obj is None or isinstance(obj, str):
        return obj
    if isinstance(obj, int):
        return obj
    if isinstance(obj, float):
        if not math.isfinite(obj):
            raise ValueError("canonical JSON cannot contain NaN or infinity")
        return 0.0 if obj == 0.0 else obj
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if not isinstance(k, str):
                raise TypeError(f"canonical JSON object keys must be str, got {type(k).__name__}")
            out[k] = normalize(v)
        return out
    if isinstance(obj, list | tuple):
        return [normalize(v) for v in obj]
    raise TypeError(f"not JSON-serialisable: {type(obj).__name__}")


def canonical_json(obj: Any) -> str:
    """Canonical JSON text of ``obj`` (a pydantic model or JSON-compatible value)."""
    return json.dumps(
        normalize(obj),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )


def sha256_hex(obj: Any) -> str:
    """Hex SHA-256 of the canonical JSON of ``obj``."""
    return hashlib.sha256(canonical_json(obj).encode("utf-8")).hexdigest()
