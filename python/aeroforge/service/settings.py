"""Execution, import and display settings, persisted per AeroForge home.

Stored in the home's settings file (sections ``"execution"``, ``"imports"`` and ``"ui"``)
through :class:`~aeroforge.service.config_file.ConfigFile` (one lock for every writer,
atomic writes). Users change them in Settings (:mod:`aeroforge.service.settings_schema`
describes every field); only a verified human session may change them (the agent gateway has
no settings tool).

Hardware facts reported alongside (``cpu_count``, ``total_memory_bytes``) are read from the
OS with portable calls; when the OS does not expose a value it is ``null`` with a reason,
never a guess.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_serializer

from aeroforge.service.config_file import ConfigFile

__all__ = [
    "DEFAULT_NODE_TIMEOUT_S",
    "ExecutionSettings",
    "ImportSettings",
    "SettingsStore",
    "UiSettings",
    "hardware",
    "import_limits",
    "load_import_settings",
]

MAX_WORKERS_LIMIT = 256
#: Floor of ``memory_budget_bytes`` and ``node_memory_bytes`` [B].
MIN_MEMORY_BUDGET = 64 * 1024**2
#: Largest run memory budget [bytes] (4 EiB): far above any machine, and well inside the
#: signed 64-bit limits of the operating systems' memory limits.
MAX_MEMORY_BUDGET = 2**62
# The engine accepts a run memory budget that is an integer >= max_workers
# (``aeroforge.graph.engine.Engine``); with this floor every valid budget is that for every
# valid ``max_workers``, so no later change of ``max_workers`` (the setting or ``--workers``)
# can leave a stored budget the engine refuses. ``ExecutionSettings`` also checks it directly.
assert MIN_MEMORY_BUDGET >= MAX_WORKERS_LIMIT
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
    memory_budget_bytes: int | None = Field(default=None, ge=MIN_MEMORY_BUDGET,
                                            le=MAX_MEMORY_BUDGET)
    """Resident-memory budget of one run's analysis nodes together [bytes], enforced at run
    time: every node's memory limit is capped at ``memory_budget_bytes // max_workers`` (at
    most ``max_workers`` nodes run at once), so every node runs in its own process and one
    over its cap is killed and fails with ``ResourceLimitExceeded``. ``override_budget`` does
    not lift the cap: raise the budget or lower ``max_workers``. Every node's inputs and
    outputs must then be picklable (a node class defined inside a function fails with
    ``AttributeError``). ``None``: no budget. Must be at least ``max_workers`` (what the
    engine accepts), which the floor of 64 MiB already implies."""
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

    @field_validator("memory_budget_bytes")
    @classmethod
    def _budget_covers_every_worker(cls, v: int | None, info: Any) -> int | None:
        # the engine's rule (an integer >= max_workers), checked whenever the section is
        # validated, so a change of max_workers is checked against the stored budget too
        workers = info.data.get("max_workers")
        if v is not None and isinstance(workers, int) and v < workers:
            raise ValueError(f"the memory budget must be at least {workers} bytes, one for each "
                             "analysis that may run at the same time")
        return v

    @model_serializer(mode="wrap")
    def _omit_unset_node_limits(self, handler: Any) -> dict[str, Any]:
        # Unset per-node limits are left out, so a config.json (and the settings dict) written
        # without them is unchanged from before they existed; loading fills them with None.
        out = handler(self)
        for k in ("node_cpu_seconds", "node_memory_bytes"):
            if out.get(k) is None:
                out.pop(k, None)
        return out


# =========================================================================================
# import limits
# =========================================================================================
MiB = 1024**2
#: Default largest upload of one content import [B]: 64 MiB, the importers' text-format limit
#: (``aeroforge.service.importing.DEFAULT_MAX_UPLOAD_BYTES``; equal by test).
DEFAULT_MAX_UPLOAD_BYTES = 64 * MiB
#: Ceiling of ``imports.max_upload_bytes``: ``Limits.max_binary_bytes`` (1 GiB), the largest
#: file any importer reads, so a larger upload could never be imported anyway.
MAX_UPLOAD_BYTES_LIMIT = 1024 * MiB
#: Default and ceiling of ``imports.max_triangles``.
#:
#: Default: ``Limits.max_triangles`` (1.5 M), unchanged. Ceiling: **8 000 000**, derived
#: from measurements already in the repository, not from the machine (fixed numbers):
#:
#: * cost per produced triangle, end to end (peak RSS rise of ``import_reference``), after
#:   #49: 289-293 B (face-heavy OBJ, 0.4-1.4 M triangles) and 460-486 B (torus OBJ, 0.2-1.4 M
#:   triangles), validation/reports/geometry.md ("End to end"); 338 B for the glTF case of
#:   ``tests/verify_geometry_import_r3_safety.py``; documented as 0.3-0.5 KB
#:   (``aeroforge.io.safety.Limits.max_triangles``, docs/modules/geometry-import.md);
#: * memory: the minimum supported machine has 8 GB RAM (docs/system-requirements.md,
#:   "Minimum"); one import may take at most half of it, 4 GB, leaving the rest to the
#:   operating system, the running service and the web UI.
#:
#: 4 GB / 0.5 KB = 8.0 M triangles, so a mesh at the ceiling peaks near 3.9 GB at the highest
#: measured figure (486 B). The 20 M once proposed would need about 10 GB, more than the
#: minimum machine has, so it is not supported by the evidence.
DEFAULT_MAX_TRIANGLES = 1_500_000
MAX_TRIANGLES_LIMIT = 8_000_000
#: Default and ceiling of ``imports.max_vertices``. Default: ``Limits.max_vertices`` (20 M).
#: Ceiling: 3 x :data:`MAX_TRIANGLES_LIMIT`, the most distinct vertices a mesh within the
#: triangle ceiling can reference (a triangle soup: three per triangle; the soups measured
#: for #49, validation/reports/geometry.md, are within the per-triangle figures above), so the
#: vertex limit never binds before the triangle limit at the ceiling.
DEFAULT_MAX_VERTICES = 20_000_000
MAX_VERTICES_LIMIT = 3 * MAX_TRIANGLES_LIMIT
#: Default, floor and ceiling of ``imports.cad_timeout_s`` [s]. Default: ``Limits.cad_timeout_s``
#: (600 s). Ceiling: one hour, the default wall-clock ceiling of an analysis node
#: (:data:`DEFAULT_NODE_TIMEOUT_S`): no single file read should outlast an analysis node.
#: Floor: 10 s, so a slow disk never fails every STEP file.
DEFAULT_CAD_TIMEOUT_S = 600.0
MIN_CAD_TIMEOUT_S = 10.0
MAX_CAD_TIMEOUT_S = 3600.0


class ImportSettings(BaseModel):
    """Limits on geometry imports that users may raise (section ``imports``). Absent: the
    importers' defaults. They bind every caller, agents included; agents cannot pass their
    own limits."""

    model_config = ConfigDict(extra="forbid")

    max_upload_bytes: int = Field(default=DEFAULT_MAX_UPLOAD_BYTES, ge=MiB,
                                  le=MAX_UPLOAD_BYTES_LIMIT, strict=True)
    """Largest total of decoded bytes one content import may carry [B]."""
    max_triangles: int = Field(default=DEFAULT_MAX_TRIANGLES, ge=1_000, le=MAX_TRIANGLES_LIMIT,
                               strict=True)
    """Largest mesh, in triangles, one reference import may produce."""
    max_vertices: int = Field(default=DEFAULT_MAX_VERTICES, ge=1_000, le=MAX_VERTICES_LIMIT,
                              strict=True)
    """Largest mesh, in vertices, one reference import may produce."""
    cad_timeout_s: float = Field(default=DEFAULT_CAD_TIMEOUT_S, ge=MIN_CAD_TIMEOUT_S,
                                 le=MAX_CAD_TIMEOUT_S, allow_inf_nan=False)
    """Wall-clock limit for reading one STEP/IGES file [s]."""


def load_import_settings(home: Path) -> tuple[ImportSettings, str | None]:
    """The import limits of ``home`` (section ``imports``) for a caller outside the service,
    such as ``aeroforge import``: the stored values, or, when the section (or the file) cannot
    be used, the defaults and the reason, exactly as the service reads them. Reads only."""
    from aeroforge.service.settings_manager import _parse_section

    snap = ConfigFile(home).read()
    sec = _parse_section("imports", snap.doc.get("imports"), snap.error)
    if sec.model is None:
        return ImportSettings(), sec.message or "the import settings cannot be used"
    assert isinstance(sec.model, ImportSettings)
    return sec.model, None


def import_limits(settings: ImportSettings) -> Any:
    """The importers' :class:`~aeroforge.io.safety.Limits` with ``settings`` applied (largest
    mesh, CAD read timeout); every other limit is the importers' fixed default. The service
    and ``aeroforge import`` both build their limits here."""
    import dataclasses

    from aeroforge.io.safety import DEFAULT_LIMITS  # only then (imports every importer)

    return dataclasses.replace(DEFAULT_LIMITS, max_triangles=settings.max_triangles,
                               max_vertices=settings.max_vertices,
                               cad_timeout_s=settings.cad_timeout_s)


# =========================================================================================
# display preferences
# =========================================================================================
def _unit_symbol(s: object) -> bool:
    return isinstance(s, str) and 0 < len(s) <= 40 and s.isprintable()


class UiSettings(BaseModel):
    """Display preferences shared by every window (section ``ui``)."""

    model_config = ConfigDict(extra="forbid")

    theme: Literal["system", "light", "dark"] = "system"
    display_units: dict[str, str] = Field(default_factory=dict, max_length=200)
    """Display unit per SI unit (e.g. ``{"m": "ft"}``); absent: SI."""

    @field_validator("display_units")
    @classmethod
    def _units(cls, v: dict[str, str]) -> dict[str, str]:
        # display units also decide how a bare number typed in the UI is read, so each must be
        # a unit the unit table knows, of the same quantity as the SI unit it stands for
        from aeroforge.model.units import UNITS

        for k, u in v.items():
            if not _unit_symbol(k) or not _unit_symbol(u):
                raise ValueError("display units map unit symbols to unit symbols "
                                 "(at most 40 characters each)")
            if k not in UNITS:
                raise ValueError(f"display units: {k!r} is not a known unit")
            if u not in UNITS:
                raise ValueError(f"display units: {u!r} is not a known unit")
            if UNITS[u].dim != UNITS[k].dim:
                raise ValueError(f"display units: {u!r} does not measure the same quantity "
                                 f"as {k!r}")
        return v


# =========================================================================================
# execution settings store (the legacy entry point)
# =========================================================================================
def dump_execution(settings: ExecutionSettings) -> dict[str, Any]:
    """The ``execution`` section as written: unset node limits and a default
    ``node_timeout_s`` are left out, so a file written without them stays as it was."""
    section = settings.model_dump(mode="json")
    if section.get("node_timeout_s") == DEFAULT_NODE_TIMEOUT_S:
        section.pop("node_timeout_s")
    return section


class SettingsStore:
    """Load/save :class:`ExecutionSettings` in the settings file (section ``execution``),
    through the shared :class:`~aeroforge.service.config_file.ConfigFile`."""

    SECTION = "execution"

    def __init__(self, home: Path) -> None:
        self.config = ConfigFile(home)
        self.file = self.config.path

    def load(self) -> ExecutionSettings:
        """Strict: raises ``ValueError`` (or a validation error) if the file or the section
        cannot be used. The service uses :func:`aeroforge.service.settings_schema` instead,
        which falls back to the defaults and reports the problem."""
        snap = self.config.read()
        if snap.error:
            raise ValueError(snap.error)
        return ExecutionSettings.model_validate(snap.doc.get(self.SECTION) or {})

    def save(self, settings: ExecutionSettings) -> None:
        with self.config.transaction() as txn:
            txn.doc[self.SECTION] = dump_execution(settings)
