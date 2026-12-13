"""Execution settings: worker count and memory budget, persisted per AeroForge home.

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
    "DEFAULT_NODE_TIMEOUT_S",
    "ExecutionSettings",
    "SettingsStore",
    "hardware",
]

MAX_WORKERS_LIMIT = 256
MIN_MEMORY_BUDGET = 64 * 1024**2
#: Default wall-clock timeout ceiling of every analysis node [s] (``node_timeout_s``): one
#: hour. The longest timeout a built-in node declares is 900 s (``aero.avl_database``,
#: ``aero_solver.py``; the others declare 600 s or none), and the slowest node in the test
#: and validation suites finishes in well under a minute, so the ceiling never shortens a
#: built-in node's own timeout and leaves 4x headroom over the longest of them, while
#: bounding a node that declares none (or a graph asking for more) to an hour.
DEFAULT_NODE_TIMEOUT_S = 3600.0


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
    """User-configurable execution budget."""

    model_config = ConfigDict(extra="forbid")

    max_workers: int = Field(default_factory=_default_workers, ge=1, le=MAX_WORKERS_LIMIT)
    """Analysis nodes that may run concurrently within one run."""
    memory_budget_bytes: int | None = Field(default=None, ge=MIN_MEMORY_BUDGET)
    """Resident-memory budget of one run's analysis nodes together [bytes], enforced at run
    time: every node's memory limit is capped at ``memory_budget_bytes // max_workers`` (at
    most ``max_workers`` nodes run at once), so every node runs in its own process and one
    over its cap is killed and fails with ``ResourceLimitExceeded``. ``override_budget`` does
    not lift the cap: raise the budget or lower ``max_workers``. Every node's inputs and
    outputs must then be picklable (a node class defined inside a function fails with
    ``AttributeError``). ``None``: no budget."""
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
    node_timeout_s: float | None = Field(default=DEFAULT_NODE_TIMEOUT_S, gt=0,
                                         allow_inf_nan=False)
    """Wall-clock timeout ceiling of every analysis node [s] (default
    :data:`DEFAULT_NODE_TIMEOUT_S`, one hour). A node without its own timeout gets it; a node's
    own timeout (the node type's, or ``timeout_s`` in the graph definition) may only tighten
    it, by the same tighten-only rule as ``node_cpu_seconds``: a larger value is lowered to this
    one unless a human session starts the run with ``override_budget``. ``None``: no ceiling
    (each node's own timeout applies). A node over its timeout is cancelled (a process node
    is killed) and fails with ``TimeoutError``."""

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
            section = settings.model_dump(mode="json")
            if section.get("node_timeout_s") == DEFAULT_NODE_TIMEOUT_S:
                # left out at its default, so config.json is unchanged from before it
                # existed; an explicit null (no ceiling) is written
                section.pop("node_timeout_s")
            doc[self.SECTION] = section
            self.file.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(self.file, (json.dumps(doc, indent=2, sort_keys=True) + "\n").encode())
