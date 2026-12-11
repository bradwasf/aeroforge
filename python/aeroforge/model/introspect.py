"""Schema introspection: the SI unit of any JSON-pointer path in the canonical model."""

from __future__ import annotations

import re
from functools import lru_cache
from typing import Any

from aeroforge.model.pointer import is_index, resolve_pointer, split

__all__ = ["aircraft_schema", "resolve_pointer", "unit_at"]


@lru_cache(maxsize=2)
def aircraft_schema(mode: str = "serialization") -> dict[str, Any]:
    """JSON Schema of :class:`~aeroforge.model.Aircraft` (cached)."""
    from aeroforge.model.aircraft import Aircraft

    return Aircraft.model_json_schema(mode=mode)  # type: ignore[arg-type]


def _deref(node: dict[str, Any], defs: dict[str, Any]) -> dict[str, Any]:
    while "$ref" in node:
        node = defs[node["$ref"].rsplit("/", 1)[-1]]
    return node


def _walk(
    node: dict[str, Any], segs: list[str], defs: dict[str, Any], data: Any
) -> set[str | None]:
    node = _deref(node, defs)
    branches = node.get("anyOf") or node.get("oneOf")
    if branches and "unit" not in node:
        disc = node.get("discriminator")
        if disc and isinstance(data, dict) and disc["propertyName"] in data:
            target = disc["mapping"].get(data[disc["propertyName"]])
            if target is not None:
                return _walk({"$ref": target}, segs, defs, data)
        out: set[str | None] = set()
        for b in branches:
            bd = _deref(b, defs)
            if bd.get("type") == "null":
                continue
            out |= _walk(bd, segs, defs, data)
        return out
    if not segs:
        return {node.get("unit")}
    head, rest = segs[0], segs[1:]
    sub = data.get(head) if isinstance(data, dict) else None
    if isinstance(data, list) and is_index(head) and int(head) < len(data):
        sub = data[int(head)]
    props = node.get("properties", {})
    if head in props:
        return _walk(props[head], rest, defs, sub)
    if isinstance(node.get("additionalProperties"), dict):
        return _walk(node["additionalProperties"], rest, defs, sub)
    for pat, sub_schema in node.get("patternProperties", {}).items():
        if re.search(pat, head):
            return _walk(sub_schema, rest, defs, sub)
    if is_index(head):
        if "prefixItems" in node and int(head) < len(node["prefixItems"]):
            return _walk(node["prefixItems"][int(head)], rest, defs, sub)
        if isinstance(node.get("items"), dict):
            return _walk(node["items"], rest, defs, sub)
    return set()


def unit_at(pointer: str, data: Any = None) -> str | None:
    """SI unit symbol declared for the numeric field at ``pointer``, or ``None``.

    ``data`` (the model as a JSON dict) disambiguates discriminated unions such as engine
    types; without it a unit is returned only if all candidate branches agree.
    """
    if data is not None and pointer.endswith("/value"):
        # generic Quantity {"value", "unit"}: the unit is stored next to the value
        try:
            parent = resolve_pointer(data, pointer[: -len("/value")])
        except KeyError:
            parent = None
        if isinstance(parent, dict) and set(parent) == {"value", "unit"}:
            return str(parent["unit"])
    schema = aircraft_schema()
    units = _walk(schema, split(pointer), schema.get("$defs", {}), data) - {None}
    return units.pop() if len(units) == 1 else None
