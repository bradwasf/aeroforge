"""JSON-patch-like model edits with units.

An edit is ``{"op": "replace" | "add" | "remove", "path": "<JSON pointer>", "value": ...}``
(RFC 6902 subset; ``-`` appends to a list). Numeric values may be given as SI numbers,
``"36 ft"`` strings or ``{"value": 36, "unit": "ft"}``; the canonical model converts them
exactly at validation and rejects unknown or dimensionally wrong units. The whole edited
document is re-validated, so cross-reference and vehicle-class rules apply too.
"""

from __future__ import annotations

import copy
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, ValidationError

from aeroforge.model import pointer as jp
from aeroforge.model.aircraft import Aircraft
from aeroforge.model.migrations import load_aircraft
from aeroforge.service.errors import InvalidRequestError

__all__ = ["Edit", "apply_edits", "validate_model"]


class Edit(BaseModel):
    """One model edit."""

    model_config = ConfigDict(extra="forbid")
    op: Literal["replace", "add", "remove"]
    path: str
    """JSON pointer into the canonical model, e.g. ``/geometry/wings/main_wing/sections/0/chord``."""
    value: Any = None
    """New value (``replace``/``add``). Numbers: SI, ``"36 ft"`` or ``{"value": 36, "unit": "ft"}``."""


def _parent(doc: Any, segs: list[str], path: str) -> Any:
    node = doc
    for s in segs[:-1]:
        try:
            node = jp.resolve_pointer(node, jp.join([s]))
        except KeyError:
            raise InvalidRequestError(f"{path}: parent path does not exist") from None
    return node


def _apply_one(doc: dict[str, Any], e: Edit) -> None:
    try:
        segs = jp.split(e.path)
    except ValueError as err:
        raise InvalidRequestError(str(err)) from None
    if not segs:
        raise InvalidRequestError("editing the document root is not allowed; edit a path")
    if segs[0] == "schema_version":
        raise InvalidRequestError("schema_version cannot be edited")
    parent = _parent(doc, segs, e.path)
    key = segs[-1]
    if isinstance(parent, dict):
        if e.op == "replace" and key not in parent:
            raise InvalidRequestError(f"{e.path}: replace target does not exist (use add)")
        if e.op == "add" and key in parent:
            raise InvalidRequestError(f"{e.path}: already exists (use replace)")
        if e.op == "remove":
            if key not in parent:
                raise InvalidRequestError(f"{e.path}: remove target does not exist")
            del parent[key]
        else:
            parent[key] = copy.deepcopy(e.value)
    elif isinstance(parent, list):
        if key == "-" and e.op == "add":
            parent.append(copy.deepcopy(e.value))
            return
        if not key.isdigit() or (len(key) > 1 and key[0] == "0"):
            raise InvalidRequestError(f"{e.path}: invalid list index {key!r}")
        i = int(key)
        limit = len(parent) + (1 if e.op == "add" else 0)
        if i >= limit:
            raise InvalidRequestError(f"{e.path}: list index {i} out of range")
        if e.op == "replace":
            parent[i] = copy.deepcopy(e.value)
        elif e.op == "add":
            parent.insert(i, copy.deepcopy(e.value))
        else:
            del parent[i]
    else:
        raise InvalidRequestError(f"{e.path}: parent is not an object or list")


def validate_model(doc: dict[str, Any]) -> Aircraft:
    """Validate a model document, mapping pydantic errors to ``InvalidRequestError``."""
    try:
        return load_aircraft(doc)
    except ValidationError as e:
        details = [
            {
                "path": jp.join([str(x) for x in err["loc"]]),
                "message": err["msg"],
                "type": err["type"],
            }
            for err in e.errors(include_url=False)
        ]
        first = details[0] if details else {"path": "", "message": str(e)}
        more = f" (+{len(details) - 1} more)" if len(details) > 1 else ""
        raise InvalidRequestError(
            f"model validation failed: {first['path'] or '/'}: {first['message']}{more}",
            details=details,
        ) from None
    except (ValueError, TypeError) as e:
        raise InvalidRequestError(f"model validation failed: {e}") from None


def apply_edits(model: dict[str, Any], edits: list[Edit] | list[dict[str, Any]]) -> Aircraft:
    """Apply ``edits`` to a copy of the canonical ``model`` dict and validate the result."""
    if not edits:
        raise InvalidRequestError("no edits given")
    parsed = []
    for i, e in enumerate(edits):
        try:
            parsed.append(e if isinstance(e, Edit) else Edit.model_validate(e))
        except ValidationError as err:
            raise InvalidRequestError(
                f"edit {i} is malformed", details=err.errors(include_url=False)
            ) from None
    doc = copy.deepcopy(model)
    for e in parsed:
        _apply_one(doc, e)
    return validate_model(doc)
