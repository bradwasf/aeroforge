"""In-process event bus (graph progress, revisions, runs) for WebSocket and MCP layers.

Events are plain JSON dicts::

    {"seq": 17, "ts": "2026-12-10T12:00:00.000000+00:00", "type": "node.finished",
     "project": "demo", "run_id": "…", "data": {...}}

``seq`` increases monotonically per bus. A bounded history lets late subscribers replay
events after a known ``seq``. Publishing is thread-safe (graph runs publish from worker
threads); subscribers are callbacks and must not block.
"""

from __future__ import annotations

import collections
import itertools
import logging
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

__all__ = ["EventBus"]

log = logging.getLogger(__name__)

Subscriber = Callable[[dict[str, Any]], None]


class EventBus:
    def __init__(self, history: int = 2000) -> None:
        self._lock = threading.Lock()
        self._seq = itertools.count(1)
        self._history: collections.deque[dict[str, Any]] = collections.deque(maxlen=history)
        self._subs: dict[int, Subscriber] = {}
        self._ids = itertools.count(1)

    def publish(
        self,
        type: str,
        *,
        project: str | None = None,
        run_id: str | None = None,
        data: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            ev = {
                "seq": next(self._seq),
                "ts": datetime.now(UTC).isoformat(timespec="microseconds"),
                "type": type,
                "project": project,
                "run_id": run_id,
                "data": data or {},
            }
            self._history.append(ev)
            subs = list(self._subs.values())
        for s in subs:
            try:
                s(ev)
            except Exception:  # pragma: no cover - a broken subscriber must not break runs
                log.exception("event subscriber failed")
        return ev

    def subscribe(self, fn: Subscriber) -> Callable[[], None]:
        """Register ``fn``; returns an unsubscribe function."""
        with self._lock:
            sid = next(self._ids)
            self._subs[sid] = fn

        def unsubscribe() -> None:
            with self._lock:
                self._subs.pop(sid, None)

        return unsubscribe

    def since(self, seq: int, project: str | None = None) -> list[dict[str, Any]]:
        """Buffered events with ``seq`` greater than ``seq`` (optionally one project)."""
        with self._lock:
            return [
                e
                for e in self._history
                if e["seq"] > seq and (project is None or e["project"] == project)
            ]
