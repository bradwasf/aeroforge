"""JSON-pointer (RFC 6901) utilities with ``*`` wildcard patterns.

Patterns are pointers whose segments may be ``*`` (matches exactly one object key or array
index). A pattern matches a *subtree*: ``/geometry/wings/*/sections`` matches each wing's
``sections`` list as a whole. These are the ``reads`` declarations of analysis nodes.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Any

__all__ = [
    "covers",
    "escape",
    "is_index",
    "join",
    "match",
    "overlaps",
    "resolve_pointer",
    "split",
    "unescape",
]


def escape(segment: str) -> str:
    return segment.replace("~", "~0").replace("/", "~1")


def unescape(segment: str) -> str:
    return segment.replace("~1", "/").replace("~0", "~")


def split(pointer: str) -> list[str]:
    """Split a pointer into unescaped segments (``""`` → ``[]``)."""
    if pointer == "":
        return []
    if not pointer.startswith("/"):
        raise ValueError(f"JSON pointer must start with '/': {pointer!r}")
    return [unescape(s) for s in pointer[1:].split("/")]


def join(segments: list[str] | tuple[str, ...]) -> str:
    return "".join("/" + escape(s) for s in segments)


_INDEX = re.compile(r"0|[1-9][0-9]*")


def is_index(seg: str) -> bool:
    """RFC 6901 array index: ``0`` or ASCII digits without a leading zero."""
    return _INDEX.fullmatch(seg) is not None


def _child(node: Any, seg: str) -> Any:
    if isinstance(node, dict):
        return node[seg]
    if isinstance(node, list):
        if not is_index(seg):
            raise KeyError(seg)
        i = int(seg)
        if i >= len(node):
            raise KeyError(seg)
        return node[i]
    raise KeyError(seg)


def resolve_pointer(data: Any, pointer: str) -> Any:
    """Value at ``pointer`` in ``data``; raises ``KeyError`` if absent."""
    node = data
    for seg in split(pointer):
        node = _child(node, seg)
    return node


def _match(node: Any, segs: list[str], prefix: list[str]) -> Iterator[tuple[str, Any]]:
    if not segs:
        yield join(prefix), node
        return
    head, rest = segs[0], segs[1:]
    if head == "*":
        if isinstance(node, dict):
            for k in sorted(node):
                yield from _match(node[k], rest, [*prefix, k])
        elif isinstance(node, list):
            for i, v in enumerate(node):
                yield from _match(v, rest, [*prefix, str(i)])
        return
    try:
        child = _child(node, head)
    except KeyError:
        return
    yield from _match(child, rest, [*prefix, head])


def match(data: Any, pattern: str) -> dict[str, Any]:
    """All concrete pointers matching ``pattern`` with their values (sorted by pointer)."""
    return dict(sorted(_match(data, split(pattern), [])))


def covers(pattern: str, pointer: str) -> bool:
    """True if ``pointer`` lies inside a subtree matched by ``pattern``.

    ``/geometry/wings/*/sections`` covers ``/geometry/wings/main/sections/0/chord``.
    """
    p, q = split(pattern), split(pointer)
    if len(q) < len(p):
        return False
    return all(a == "*" or a == b for a, b in zip(p, q, strict=False))


def overlaps(pattern: str, pointer: str) -> bool:
    """True if ``pointer`` is inside, or is an ancestor of, a subtree matched by ``pattern``."""
    p, q = split(pattern), split(pointer)
    return all(a == "*" or a == b for a, b in zip(p, q, strict=False))
