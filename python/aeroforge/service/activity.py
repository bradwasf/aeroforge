"""Activity: running jobs and unsaved client work, so updates never interrupt either.

The desktop app asks ``GET /api/activity`` before installing an update and defers the
install while ``busy`` is true (DECISIONS D-022, docs/design/desktop-updater.md §3.8).

* **Jobs** come from the service's job manager: every job still ``running`` (analysis runs,
  experiments, reports).
* **Unsaved work** lives in clients (the web IDE's staged, uncommitted parameter edits), which
  the service cannot see. Clients report it with ``PUT /api/activity/clients/{client_id}``
  ``{"dirty": true, "detail": "..."}``. A report expires after :data:`CLIENT_TTL_S` seconds
  unless refreshed, so a crashed tab cannot block updates forever; ``dirty: false`` clears it.

The registry is in memory, bounded (:data:`MAX_CLIENTS`) and holds no project data beyond
the short ``detail`` text the client chose to send.
"""

from __future__ import annotations

import re
import threading
import time
from collections.abc import Callable, Iterable
from typing import Any

from aeroforge.service.errors import InvalidRequestError

__all__ = ["CLIENT_ID_RE", "CLIENT_TTL_S", "MAX_CLIENTS", "ActivityRegistry"]

#: Seconds a dirty report stays valid without a refresh (the IDE refreshes every 30 s).
CLIENT_TTL_S = 120.0
MAX_CLIENTS = 64
MAX_DETAIL = 200
CLIENT_ID_RE = re.compile(r"\A[A-Za-z0-9_-]{8,64}\Z")  # \Z: no trailing newline (DV-12)


class ActivityRegistry:
    """Thread-safe registry of clients that reported unsaved work."""

    def __init__(self, *, clock: Callable[[], float] = time.monotonic,
                 ttl_s: float = CLIENT_TTL_S) -> None:
        self._clock = clock
        self.ttl_s = ttl_s
        self._clients: dict[str, tuple[float, str | None]] = {}
        self._lock = threading.Lock()

    def _expire(self, now: float) -> None:
        for cid in [c for c, (t, _) in self._clients.items() if now - t >= self.ttl_s]:
            del self._clients[cid]

    def report(self, client_id: str, dirty: bool, detail: str | None = None) -> dict[str, Any]:
        """Record (``dirty``) or clear (not ``dirty``) a client's unsaved-work report."""
        if not CLIENT_ID_RE.match(client_id):
            raise InvalidRequestError("client_id must be 8-64 characters of [A-Za-z0-9_-]")
        if detail is not None:
            detail = detail[:MAX_DETAIL]
        now = self._clock()
        with self._lock:
            self._expire(now)
            if not dirty:
                self._clients.pop(client_id, None)
            else:
                if client_id not in self._clients and len(self._clients) >= MAX_CLIENTS:
                    raise InvalidRequestError(f"too many clients (limit {MAX_CLIENTS})")
                self._clients[client_id] = (now, detail)
        return {"client_id": client_id, "dirty": dirty, "ttl_s": self.ttl_s}

    def dirty_clients(self) -> list[dict[str, Any]]:
        now = self._clock()
        with self._lock:
            self._expire(now)
            items = sorted(self._clients.items())
        return [{"client_id": c, "detail": d, "expires_in_s": round(self.ttl_s - (now - t), 3)}
                for c, (t, d) in items]

    def snapshot(self, jobs: Iterable[dict[str, Any]]) -> dict[str, Any]:
        """``GET /api/activity`` body from the job list and the client registry."""
        active = [{"id": j["id"], "kind": j["kind"], "project": j["project"],
                   "created": j["created"], "progress": j.get("progress", {})}
                  for j in jobs if j.get("state") == "running"]
        dirty = self.dirty_clients()
        return {"busy": bool(active or dirty), "active_jobs": active, "dirty": bool(dirty),
                "dirty_clients": dirty, "client_ttl_s": self.ttl_s}
