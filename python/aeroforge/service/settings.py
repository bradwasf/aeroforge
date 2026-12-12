"""Execution settings (D-018): worker count and memory budget, persisted per AeroForge home.

Stored in ``<AEROFORGE_HOME>/config.json`` section ``"execution"``; written atomically
(:func:`aeroforge.project.fsutil.atomic_write`: temporary file + :func:`os.replace`). Only a
verified human session may change them (the agent gateway has no settings tool).

Hardware facts reported alongside (``cpu_count``, ``total_memory_bytes``) are read from the
OS with portable calls; when the OS does not expose a value it is ``null`` with a reason,
never a guess.
"""

from __future__ import annotations

import json
import os
import sys
import threading
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_serializer

from aeroforge.project.fsutil import atomic_write

__all__ = [
    "ExecutionSettings",
    "SettingsStore",
    "hardware",
]

MAX_WORKERS_LIMIT = 256
MIN_MEMORY_BUDGET = 64 * 1024**2


def _cpu_count() -> int | None:
    f = getattr(os, "process_cpu_count", None)  # 3.13+: honours affinity / container limits
    n = f() if f is not None else os.cpu_count()
    return n if n and n > 0 else None


def _total_memory() -> tuple[int | None, str]:
    """Physical memory in bytes, from the OS (no third-party dependency)."""
    if sys.platform == "win32":
        try:
            import ctypes

            class _MemStatus(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            st = _MemStatus()
            st.dwLength = ctypes.sizeof(_MemStatus)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):  # type: ignore[attr-defined]
                return int(st.ullTotalPhys), "GlobalMemoryStatusEx"
            return None, "GlobalMemoryStatusEx failed"
        except Exception as e:
            return None, f"GlobalMemoryStatusEx unavailable: {e}"
    sysconf = getattr(os, "sysconf", None)
    if sysconf is not None:
        try:
            pages, size = sysconf("SC_PHYS_PAGES"), sysconf("SC_PAGE_SIZE")
            if pages > 0 and size > 0:
                return int(pages) * int(size), "sysconf(SC_PHYS_PAGES * SC_PAGE_SIZE)"
        except (ValueError, OSError) as e:
            return None, f"sysconf unavailable: {e}"
    return None, "the OS does not expose physical memory through a supported call"


def hardware() -> dict[str, Any]:
    """CPU count and physical memory of this machine (``None`` + reason when unknown)."""
    mem, mem_source = _total_memory()
    cpus = _cpu_count()
    return {
        "platform": sys.platform,
        "cpu_count": cpus,
        "cpu_count_source": "os.process_cpu_count" if hasattr(os, "process_cpu_count") else "os.cpu_count",
        "total_memory_bytes": mem,
        "total_memory_source": mem_source,
    }


def _default_workers() -> int:
    return max(1, min(4, _cpu_count() or 1))


class ExecutionSettings(BaseModel):
    """User-configurable execution budget (D-018)."""

    model_config = ConfigDict(extra="forbid")

    max_workers: int = Field(default_factory=_default_workers, ge=1, le=MAX_WORKERS_LIMIT)
    """Analysis nodes that may run concurrently within one run."""
    memory_budget_bytes: int | None = Field(default=None, ge=MIN_MEMORY_BUDGET)
    """Peak-memory budget per run. ``None``: no budget. A run whose pre-run estimate exceeds
    it is refused unless the user overrides; nodes without an estimate cannot be checked
    (reported as such)."""
    node_cpu_seconds: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    """Default CPU-time limit of every analysis node [s] (user + system time of the node's
    process tree), enforced at run time: a node over it is killed and fails with
    ``ResourceLimitExceeded``. A node's own ``limits`` in the graph definition may only
    tighten it (graph.json is agent-writable; this setting is human-only): a larger graph
    value is lowered to this one unless a human session starts the run with
    ``override_budget``. ``None``: no limit. A node with any limit runs in its own process."""
    node_memory_bytes: int | None = Field(default=None, ge=MIN_MEMORY_BUDGET)
    """Default resident-memory limit of every analysis node [bytes] (the node's process tree,
    its interpreter included), enforced at run time like ``node_cpu_seconds``."""

    @model_serializer(mode="wrap")
    def _omit_unset_node_limits(self, handler: Any) -> dict[str, Any]:
        # Unset per-node limits are left out, so a config.json (and the settings dict) written
        # without them is unchanged from before they existed; loading fills them with None.
        out = handler(self)
        for k in ("node_cpu_seconds", "node_memory_bytes"):
            if out.get(k) is None:
                out.pop(k, None)
        return out


class SettingsStore:
    """Load/save :class:`ExecutionSettings` in ``<home>/config.json`` (section ``execution``)."""

    SECTION = "execution"

    def __init__(self, home: Path) -> None:
        self.file = Path(home) / "config.json"
        self._lock = threading.Lock()

    def _doc(self) -> dict[str, Any]:
        if not self.file.is_file():
            return {}
        doc = json.loads(self.file.read_text(encoding="utf-8"))
        if not isinstance(doc, dict):
            raise ValueError(f"{self.file}: top level must be a JSON object")
        return doc

    def load(self) -> ExecutionSettings:
        return ExecutionSettings.model_validate(self._doc().get(self.SECTION, {}))

    def save(self, settings: ExecutionSettings) -> None:
        with self._lock:
            doc = self._doc()
            doc[self.SECTION] = settings.model_dump(mode="json")
            self.file.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(self.file, (json.dumps(doc, indent=2, sort_keys=True) + "\n").encode())
