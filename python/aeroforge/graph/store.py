"""Result-store protocol used by the engine, plus an in-memory implementation.

:class:`aeroforge.project.ResultStore` satisfies the protocol (persistent, per project).
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any, Protocol

__all__ = ["GraphStore", "MemoryStore"]


class GraphStore(Protocol):
    def get(self, key: str) -> dict[str, Any] | None: ...
    def put(self, key: str, record: dict[str, Any]) -> bool: ...
    def get_failure(self, key: str) -> dict[str, Any] | None: ...
    def put_failure(self, key: str, record: dict[str, Any]) -> None: ...
    def get_ref(self, name: str) -> dict[str, Any] | None: ...
    def set_ref(self, name: str, doc: dict[str, Any]) -> None: ...
    def update_ref(
        self, name: str, fn: Callable[[dict[str, Any] | None], dict[str, Any]]
    ) -> dict[str, Any]: ...

    # optional: ``delete_ref(name)`` (used to drop finished checkpoints; stores without it
    # get an empty document instead)


class MemoryStore:
    """Thread-safe in-memory store (ephemeral sessions and tests)."""

    def __init__(self) -> None:
        self._ok: dict[str, dict[str, Any]] = {}
        self._failed: dict[str, dict[str, Any]] = {}
        self._refs: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()

    def get(self, key: str) -> dict[str, Any] | None:
        return self._ok.get(key)

    def put(self, key: str, record: dict[str, Any]) -> bool:
        with self._lock:
            if key in self._ok:
                return False
            self._ok[key] = record
            return True

    def get_failure(self, key: str) -> dict[str, Any] | None:
        return self._failed.get(key)

    def put_failure(self, key: str, record: dict[str, Any]) -> None:
        with self._lock:
            self._failed[key] = record

    def get_ref(self, name: str) -> dict[str, Any] | None:
        return self._refs.get(name)

    def set_ref(self, name: str, doc: dict[str, Any]) -> None:
        with self._lock:
            self._refs[name] = dict(doc)

    def delete_ref(self, name: str) -> None:
        with self._lock:
            self._refs.pop(name, None)

    def update_ref(
        self, name: str, fn: Callable[[dict[str, Any] | None], dict[str, Any]]
    ) -> dict[str, Any]:
        with self._lock:
            doc = fn(self._refs.get(name))
            self._refs[name] = dict(doc)
            return doc
