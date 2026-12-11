"""Bundled model catalogue (``aeroforge/ai/models.json``).

Model ids, display names and effort options are derived from T3 Code's
``apps/server/src/provider/model-manifest.json`` (commit 90840d7f), Copyright (c) 2026 T3
Tools Inc., MIT License. Unofficial; not affiliated with or endorsed by T3 Tools Inc.
Only models the manifest marks ``current`` are listed; a user can still type another id.
"""

from __future__ import annotations

import json
from functools import cache
from pathlib import Path
from typing import Any

from aeroforge.ai.providers.base import ModelInfo

__all__ = ["catalog_models"]


@cache
def _doc() -> dict[str, Any]:
    return json.loads((Path(__file__).resolve().parent.parent / "models.json").read_text(
        encoding="utf-8"))


def catalog_models(provider: str) -> list[ModelInfo]:
    return [ModelInfo(id=m["id"], name=m["name"], default=bool(m.get("default")),
                      efforts=list(m.get("efforts") or []),
                      default_effort=m.get("default_effort"))
            for m in _doc().get(provider, [])]
