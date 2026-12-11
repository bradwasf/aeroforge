"""Structural diff between two model documents, by JSON-pointer path."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel

from aeroforge.model.introspect import unit_at
from aeroforge.model.pointer import join

__all__ = ["Change", "diff_documents", "diff_models"]


@dataclass(frozen=True, slots=True)
class Change:
    """One difference. ``old``/``new`` are JSON values (``None`` for added/removed sides);
    ``unit`` is the SI unit declared at ``path`` (``None`` for non-numeric or subtree)."""

    path: str
    kind: Literal["added", "removed", "changed"]
    old: Any
    new: Any
    unit: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "kind": self.kind,
            "old": self.old,
            "new": self.new,
            "unit": self.unit,
        }


def _same(a: Any, b: Any) -> bool:
    # bool is an int subclass; never treat True == 1 or 1 == 1.0 as "no change" across types
    return type(a) is type(b) and a == b


def _walk(a: Any, b: Any, path: list[str], out: list[tuple[list[str], str, Any, Any]]) -> None:
    if isinstance(a, dict) and isinstance(b, dict):
        for k in sorted(set(a) | set(b)):
            if k not in b:
                out.append(([*path, k], "removed", a[k], None))
            elif k not in a:
                out.append(([*path, k], "added", None, b[k]))
            else:
                _walk(a[k], b[k], [*path, k], out)
        return
    if isinstance(a, list) and isinstance(b, list):
        for i in range(max(len(a), len(b))):
            if i >= len(b):
                out.append(([*path, str(i)], "removed", a[i], None))
            elif i >= len(a):
                out.append(([*path, str(i)], "added", None, b[i]))
            else:
                _walk(a[i], b[i], [*path, str(i)], out)
        return
    if not _same(a, b):
        out.append((path, "changed", a, b))


def diff_documents(old: Any, new: Any, *, with_units: bool = True) -> list[Change]:
    """Diff two JSON documents. Lists are compared index by index (an insertion shows as
    changes at later indices plus an ``added`` tail), dicts key by key, scalars by type and
    value. Results are ordered by path."""
    raw: list[tuple[list[str], str, Any, Any]] = []
    _walk(old, new, [], raw)
    out = []
    for segs, kind, o, n in raw:
        p = join(segs)
        unit = None
        if with_units:
            leaf = n if kind != "removed" else o
            if isinstance(leaf, int | float) and not isinstance(leaf, bool):
                unit = unit_at(p, new if kind != "removed" else old)
        out.append(Change(p, kind, o, n, unit))  # type: ignore[arg-type]
    return out


def diff_models(old: BaseModel | dict[str, Any], new: BaseModel | dict[str, Any]) -> list[Change]:
    """Structural diff of two aircraft models (or their canonical dicts), with SI units."""
    a = old.model_dump(mode="json") if isinstance(old, BaseModel) else old
    b = new.model_dump(mode="json") if isinstance(new, BaseModel) else new
    return diff_documents(a, b)
