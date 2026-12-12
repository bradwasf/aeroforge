"""Portable CPU-time and memory limits for child processes (issue #25, D-018, ARCH §8).

Mechanisms, chosen per platform by :func:`plan_limits` (a pure function, unit-tested for
every platform on any host):

==================  =============================  ===============================  ==========================
limit               Linux                          macOS                            Windows
==================  =============================  ===============================  ==========================
CPU time            ``RLIMIT_CPU`` (kernel,        ``RLIMIT_CPU`` (kernel,          Job Object
                    ``SIGXCPU``), per process       ``SIGXCPU``), per process         ``PerProcessUserTimeLimit``
                                                                                    (user-mode time only)
address space       ``RLIMIT_AS``                  not available: ``setrlimit``     Job Object
                                                   rejects it (observed); reported  ``ProcessMemoryLimit``
                                                                                    (committed memory)
resident set        psutil process-tree sampling   psutil process-tree sampling     psutil process-tree
                    (kill when the sum exceeds)    (kill when the sum exceeds)      sampling (working sets)
==================  =============================  ===============================  ==========================

``RLIMIT_CPU`` on macOS counts **user time only** (measured on macOS 27.2 / arm64: a loop
spending 0.90 s user + 3.1 s system time survived a 2 s limit, a user-time loop was killed by
``SIGXCPU`` at 2 s); Linux counts user + system. The psutil sampler counts user + system on
every platform, so it is the primary CPU-time enforcement and the OS limit a backstop.

When psutil cannot be imported, resident-set sampling falls back to the direct child only
(``ps``/``tasklist``, :func:`aeroforge.solvers.execution._rss_bytes`), and that is reported.
Sampling is periodic: a process can overshoot a resident-set limit between two samples,
and the measured peak is the largest *sampled* value, not the true peak.

**Windows status.** The Job Object paths (:class:`WinJob`) are written to the Win32
documentation (``SetInformationJobObject`` with ``JOBOBJECT_EXTENDED_LIMIT_INFORMATION``,
``QueryInformationJobObject`` with ``JobObjectBasicAccountingInformation``) and **have not
been run on Windows** (no Windows host until the VM run). On other hosts only their dispatch
(:func:`plan_limits`) and the structure layouts are tested.
"""

from __future__ import annotations

import contextlib
import math
import os
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal

__all__ = [
    "LimitPlan",
    "ResourceLimitExceeded",
    "TreeMonitor",
    "TreeSample",
    "WinJob",
    "apply_rlimits",
    "kill_tree",
    "plan_limits",
    "psutil_available",
]

LimitKind = Literal["cpu_time", "memory"]


class ResourceLimitExceeded(RuntimeError):
    """A run exceeded a configured CPU-time or memory limit and was killed.

    Attributes
    ----------
    kind : ``"cpu_time"`` or ``"memory"``
    limit : float
        The limit [s or bytes].
    measured : float | None
        The measured value that crossed it [s or bytes]; ``None`` when the OS killed the
        process itself (``SIGXCPU`` from ``RLIMIT_CPU``) before a sample was taken.
    mechanism : str
        What enforced it (``"RLIMIT_CPU"``, ``"psutil process-tree sampling"``, ...).
    """

    def __init__(self, kind: LimitKind, limit: float, measured: float | None, mechanism: str,
                 subject: str = "the process") -> None:
        unit = "s" if kind == "cpu_time" else "bytes"
        what = "CPU time" if kind == "cpu_time" else "resident memory"
        got = "" if measured is None else f": measured {_fmt(measured, unit)}"
        super().__init__(
            f"{subject} exceeded its {what} limit of {_fmt(limit, unit)}{got} "
            f"(enforced by {mechanism}); it was killed and no result was stored. Raise the "
            "limit or reduce the problem size; the analysis is never run at lower fidelity")
        self.kind, self.limit, self.measured, self.mechanism = kind, limit, measured, mechanism
        self.unit = unit


def _fmt(v: float, unit: str) -> str:
    if unit == "bytes":
        return f"{int(v)} bytes ({v / 2**20:.1f} MiB)"
    return f"{v:.3f} s"


def psutil_available() -> bool:
    try:
        import psutil  # noqa: F401
    except ImportError:
        return False
    return True


# --------------------------------------------------------------------------------------------
# dispatch
# --------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class LimitPlan:
    """Which mechanism enforces each requested limit on ``platform``.

    ``cpu`` / ``address_space`` / ``rss`` name the mechanism (``None``: not requested, or
    not available, in which case ``notes`` says so). ``rss`` is ``"psutil"`` (process tree)
    or ``"sample-child"`` (direct child via ``ps``/``tasklist``).
    """

    platform: str
    cpu: str | None = None
    address_space: str | None = None
    rss: str | None = None
    notes: tuple[str, ...] = field(default=())

    @property
    def uses_job(self) -> bool:
        return "job" in (self.cpu, self.address_space)

    @property
    def uses_rlimit(self) -> bool:
        return "rlimit" in (self.cpu, self.address_space)


def plan_limits(
    platform: str,
    *,
    cpu_seconds: float | None = None,
    address_space_bytes: int | None = None,
    max_rss_bytes: int | None = None,
    have_psutil: bool | None = None,
) -> LimitPlan:
    """Pick the enforcement mechanism of each limit for ``platform`` (``sys.platform`` form).

    POSIX ``RLIMIT_AS`` on macOS is planned as ``"rlimit"`` too: the kernel refuses it at
    run time and :func:`apply_rlimits` reports that (measured on macOS 27.2, see
    :mod:`aeroforge.solvers.execution`); the plan does not guess the kernel's answer.
    """
    if have_psutil is None:
        have_psutil = psutil_available()
    win = platform == "win32"
    notes: list[str] = []
    cpu = asp = rss = None
    if cpu_seconds is not None:
        cpu = "job" if win else "rlimit"
    if address_space_bytes is not None:
        asp = "job" if win else "rlimit"
    if max_rss_bytes is not None:
        if have_psutil:
            rss = "psutil"
        else:
            rss = "sample-child"
            notes.append("psutil is not installed: the resident-set watchdog samples the direct "
                         "child only (ps/tasklist), not its descendants")
    return LimitPlan(platform, cpu, asp, rss, tuple(notes))


# --------------------------------------------------------------------------------------------
# POSIX rlimits
# --------------------------------------------------------------------------------------------
def apply_rlimits(cpu_seconds: float | None, address_space_bytes: int | None,
                  *, cpu_grace_s: float = 0.0) -> list[str]:
    """Set ``RLIMIT_CPU`` / ``RLIMIT_AS`` on the calling process; returns failure notes.

    The CPU limit is rounded up to whole seconds (the kernel's unit) plus ``cpu_grace_s``.
    Only async-signal-safe-ish calls (no locks): usable between ``fork`` and ``exec``.
    """
    import resource

    notes: list[str] = []
    for kind, label, val in (
        (resource.RLIMIT_CPU, "RLIMIT_CPU",
         None if cpu_seconds is None else math.ceil(cpu_seconds + cpu_grace_s)),
        (resource.RLIMIT_AS, "RLIMIT_AS", address_space_bytes),
    ):
        if val is None:
            continue
        try:
            resource.setrlimit(kind, (int(val), int(val)))
        except (ValueError, OSError) as e:
            notes.append(f"{label} not applied: {e}")
    return notes


# --------------------------------------------------------------------------------------------
# psutil process-tree monitoring
# --------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class TreeSample:
    """One sample of a process tree: summed resident set [bytes], CPU time [s] (user +
    system, a lower bound: see :class:`TreeMonitor`) and the number of processes seen."""

    rss_bytes: int
    cpu_seconds: float
    processes: int


class TreeMonitor:
    """Samples a process and its descendants with psutil.

    **CPU time** of the tree is a lower bound of the user + system time it has used, and
    never decreases between samples. It is the larger of two lower bounds:

    * *sampled*: the sum over live processes of their own ``user + system``, plus, for every
      process that has disappeared since it was last sampled (tracked by PID and creation
      time, so a recycled PID is a new process), its CPU time at that last sample. A
      process loses at most what it used after its last sample (one sampling period); a
      process that starts and exits between two samples is not counted at all.
    * *reaped*: the sum over live processes of ``user + system + children_user +
      children_system`` (``RUSAGE_CHILDREN`` accounting: the exact time of every reaped
      descendant). psutil reports the children fields only on Linux; on macOS and Windows
      they are 0. Where the root process reports its own ``RUSAGE_CHILDREN`` (the engine's
      node process does, on POSIX: :attr:`root_reaped_cpu`), that value is used for the root.

    Without psutil, :meth:`sample` returns the direct child's resident set from
    ``fallback_rss(pid)`` and CPU time 0 with ``processes == 0``.

    The monitor holds a psutil ``Process`` for ``pid`` from the start: :meth:`kill` only
    touches the tree of that process, never of an unrelated one that later got its PID.
    """

    def __init__(self, pid: int, *, fallback_rss: Callable[[int], int | None] | None = None):
        self.pid = pid
        self.peak_rss = 0
        self.cpu_max = 0.0
        #: ``RUSAGE_CHILDREN`` user + system time [s] the root process reported for its own
        #: reaped children (``None``: not reported); see the class docstring
        self.root_reaped_cpu: float | None = None
        self._fallback = fallback_rss
        try:
            import psutil

            self._psutil: Any = psutil
            self._root: Any = psutil.Process(pid)
        except ImportError:
            self._psutil = self._root = None
        except Exception:  # the process is already gone
            self._psutil = sys.modules.get("psutil")
            self._root = None
        self._seen: dict[int, Any] = {}
        self._last_own: dict[tuple[int, float], float] = {}  # (pid, create time) -> CPU [s]
        self._gone_own = 0.0  # last sampled CPU time of processes that disappeared [s]

    @property
    def psutil(self) -> bool:
        return self._psutil is not None

    def _root_alive(self) -> bool:
        """The held root is still the same process (psutil compares creation times)."""
        try:
            return self._root is not None and bool(self._root.is_running())
        except Exception:
            return False

    def _procs(self) -> list[Any]:
        ps = self._psutil
        root = self._root
        if root is None or not self._root_alive():
            return []
        try:
            kids = root.children(recursive=True)
        except (ps.NoSuchProcess, ps.AccessDenied, ps.ZombieProcess):
            kids = []
        for k in kids:  # latest object per PID; psutil's kill() re-checks its identity
            self._seen[k.pid] = k
        return [root, *kids]

    def sample(self) -> TreeSample:
        if self._psutil is None:
            rss = self._fallback(self.pid) if self._fallback is not None else None
            if rss is not None:
                self.peak_rss = max(self.peak_rss, rss)
            return TreeSample(rss or 0, 0.0, 0)
        ps = self._psutil
        rss = 0
        own_live = 0.0
        reaped_live = 0.0
        n = 0
        present: set[tuple[int, float]] = set()
        for p in self._procs():
            try:
                ident = (p.pid, float(p.create_time()))
            except (ps.NoSuchProcess, ps.AccessDenied, ps.ZombieProcess):
                continue
            try:
                with p.oneshot():
                    m = p.memory_info().rss
                    t = p.cpu_times()
            except ps.AccessDenied:
                if ident in self._last_own:  # still there, unreadable now: keep its last value
                    present.add(ident)
                    own_live += self._last_own[ident]
                continue
            except (ps.NoSuchProcess, ps.ZombieProcess):
                continue  # exited: accounted below from its last sample
            own = float(t.user + t.system)
            kids = float(getattr(t, "children_user", 0.0) + getattr(t, "children_system", 0.0))
            if p is self._root and self.root_reaped_cpu is not None:
                kids = max(kids, self.root_reaped_cpu)
            present.add(ident)
            self._last_own[ident] = own
            rss += int(m)
            own_live += own
            reaped_live += own + kids
            n += 1
        for ident in [i for i in self._last_own if i not in present]:
            self._gone_own += self._last_own.pop(ident)
        self.peak_rss = max(self.peak_rss, rss)
        self.cpu_max = max(self.cpu_max, own_live + self._gone_own, reaped_live)
        return TreeSample(rss, self.cpu_max, n)

    def descendants(self) -> list[Any]:
        """Every descendant seen so far (psutil ``Process`` objects), for :func:`kill_tree`:
        includes ones re-parented after their parent exited."""
        if self._psutil is not None:
            self._procs()
        return list(self._seen.values())

    def kill(self, *, include_root: bool = True) -> None:
        """Kill the monitored tree, children first: the current descendants of the held root
        process (only while it is still the same process: after it has exited and been
        reaped, its PID may belong to an unrelated process) and every descendant seen
        earlier. Each ``kill()`` re-checks that process's creation time, so a recycled PID is
        never signalled."""
        if self._psutil is None:
            return
        victims = {p.pid: p for p in self.descendants()}
        if include_root and self._root is not None:
            victims.pop(self._root.pid, None)
            _kill_all(self._psutil, [*victims.values(), self._root])
        else:
            _kill_all(self._psutil, list(victims.values()))


def _kill_all(psutil: Any, procs: list[Any]) -> None:
    for p in procs:
        with contextlib.suppress(psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            p.kill()


def kill_tree(pid: int, *, known: list[Any] | None = None, include_root: bool = True) -> None:
    """Kill ``pid``'s descendants (and ``pid``) with psutil, children first.

    ``pid`` must be a process the caller has **not reaped** (a live child, or a zombie still
    holding its PID): it is resolved here, and a reaped PID may already belong to an
    unrelated process. To kill the tree of a process that may have been reaped, use
    :meth:`TreeMonitor.kill`, which holds the process from when it was started.
    ``known`` adds descendants seen earlier (a child whose parent already exited is
    re-parented and no longer found by ``children()``). psutil re-checks each process's
    creation time before signalling it, so a recycled PID among those is never hit. Without
    psutil nothing but ``pid`` itself is killed (``os.kill``/``TerminateProcess`` by the
    caller's runner).
    """
    try:
        import psutil
    except ImportError:
        if include_root:
            with contextlib.suppress(OSError):
                os.kill(pid, 9 if sys.platform != "win32" else 1)
        return
    procs: dict[int, Any] = {}
    try:
        root = psutil.Process(pid)
        for c in root.children(recursive=True):
            procs[c.pid] = c
    except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
        root = None
    for p in known or []:
        procs.setdefault(p.pid, p)
    victims = list(procs.values())
    if include_root and root is not None:
        victims.append(root)
    _kill_all(psutil, victims)


# --------------------------------------------------------------------------------------------
# Windows Job Objects
# --------------------------------------------------------------------------------------------
JOB_OBJECT_LIMIT_PROCESS_TIME = 0x00000002
JOB_OBJECT_LIMIT_PROCESS_MEMORY = 0x00000100
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
JobObjectBasicAccountingInformation = 1
JobObjectExtendedLimitInformation = 9
#: 100-nanosecond ticks per second (``LARGE_INTEGER`` times of the Job Object API)
TICKS_PER_S = 10_000_000


def job_limit_fields(cpu_seconds: float | None, memory_bytes: int | None) -> dict[str, int]:
    """``LimitFlags`` and limit fields for ``JOBOBJECT_EXTENDED_LIMIT_INFORMATION``.

    Always ``KILL_ON_JOB_CLOSE`` (tree kill); ``PROCESS_TIME`` with
    ``PerProcessUserTimeLimit`` in 100-ns ticks (rounded up); ``PROCESS_MEMORY`` with
    ``ProcessMemoryLimit`` in bytes. Pure: tested on every host.
    """
    flags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    out = {"PerProcessUserTimeLimit": 0, "ProcessMemoryLimit": 0}
    if cpu_seconds is not None:
        if not (cpu_seconds > 0 and math.isfinite(cpu_seconds)):
            raise ValueError(f"cpu_seconds must be finite and > 0, got {cpu_seconds!r}")
        flags |= JOB_OBJECT_LIMIT_PROCESS_TIME
        out["PerProcessUserTimeLimit"] = math.ceil(cpu_seconds * TICKS_PER_S)
    if memory_bytes is not None:
        if memory_bytes <= 0:
            raise ValueError(f"memory_bytes must be > 0, got {memory_bytes!r}")
        flags |= JOB_OBJECT_LIMIT_PROCESS_MEMORY
        out["ProcessMemoryLimit"] = int(memory_bytes)
    out["LimitFlags"] = flags
    return out


def _job_structs() -> tuple[type, type, type]:
    """ctypes layouts of the Win32 job structures (defined from ``ctypes`` types only, so
    their sizes can be checked on any 64-bit host)."""
    import ctypes

    DWORD = ctypes.c_uint32

    class IO_COUNTERS(ctypes.Structure):
        _fields_ = [(n, ctypes.c_ulonglong) for n in (
            "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
            "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

    class BASIC(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_longlong),
                    ("PerJobUserTimeLimit", ctypes.c_longlong),
                    ("LimitFlags", DWORD),
                    ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t),
                    ("ActiveProcessLimit", DWORD),
                    ("Affinity", ctypes.c_size_t),
                    ("PriorityClass", DWORD),
                    ("SchedulingClass", DWORD)]

    class EXTENDED(ctypes.Structure):
        _fields_ = [("BasicLimitInformation", BASIC), ("IoInfo", IO_COUNTERS),
                    ("ProcessMemoryLimit", ctypes.c_size_t),
                    ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t),
                    ("PeakJobMemoryUsed", ctypes.c_size_t)]

    class ACCOUNTING(ctypes.Structure):
        _fields_ = [("TotalUserTime", ctypes.c_longlong),
                    ("TotalKernelTime", ctypes.c_longlong),
                    ("ThisPeriodTotalUserTime", ctypes.c_longlong),
                    ("ThisPeriodTotalKernelTime", ctypes.c_longlong),
                    ("TotalPageFaultCount", DWORD),
                    ("TotalProcesses", DWORD),
                    ("ActiveProcesses", DWORD),
                    ("TotalTerminatedProcesses", DWORD)]

    return BASIC, EXTENDED, ACCOUNTING


class WinJob:  # pragma: no cover - exercised only on Windows (untested until the VM run)
    """Win32 Job Object: tree termination plus optional per-process CPU-time and committed
    memory limits (:func:`job_limit_fields`)."""

    def __init__(self, cpu_seconds: float | None = None, memory_bytes: int | None = None):
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
        self._k32 = k32
        k32.CreateJobObjectW.restype = wintypes.HANDLE
        k32.CreateJobObjectW.argtypes = (wintypes.LPVOID, wintypes.LPCWSTR)
        k32.SetInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID,
                                                wintypes.DWORD)
        k32.QueryInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID,
                                                  wintypes.DWORD, wintypes.LPDWORD)
        k32.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
        k32.TerminateJobObject.argtypes = (wintypes.HANDLE, wintypes.UINT)
        k32.CloseHandle.argtypes = (wintypes.HANDLE,)
        _basic, extended, accounting = _job_structs()
        self._extended, self._accounting = extended, accounting
        h = k32.CreateJobObjectW(None, None)
        if not h:
            raise OSError(ctypes.get_last_error(), "CreateJobObjectW failed")
        f = job_limit_fields(cpu_seconds, memory_bytes)
        info = extended()
        info.BasicLimitInformation.LimitFlags = f["LimitFlags"]
        info.BasicLimitInformation.PerProcessUserTimeLimit = f["PerProcessUserTimeLimit"]
        info.ProcessMemoryLimit = f["ProcessMemoryLimit"]
        if not k32.SetInformationJobObject(h, JobObjectExtendedLimitInformation,
                                           ctypes.byref(info), ctypes.sizeof(info)):
            err = ctypes.get_last_error()
            k32.CloseHandle(h)
            raise OSError(err, "SetInformationJobObject failed")
        self.handle = h
        self.cpu_seconds, self.memory_bytes = cpu_seconds, memory_bytes

    def assign_handle(self, process_handle: int) -> None:
        import ctypes

        if not self._k32.AssignProcessToJobObject(self.handle, int(process_handle)):
            raise OSError(ctypes.get_last_error(), "AssignProcessToJobObject failed")

    def assign(self, proc: Any) -> None:
        """Assign a ``subprocess.Popen`` (``_handle``) or ``multiprocessing.Process``
        (``_popen._handle``)."""
        h = getattr(proc, "_handle", None)
        if h is None:
            h = getattr(getattr(proc, "_popen", None), "_handle", None)
        if h is None:
            raise OSError(0, "no process handle to assign to the job")
        self.assign_handle(h)

    def accounting(self) -> dict[str, float]:
        """Total user and kernel CPU time of every process ever in the job [s], and the peak
        committed memory of any one process [bytes] (``nan`` when the query fails)."""
        import ctypes

        acc = self._accounting()
        ext = self._extended()
        out = {"user_s": math.nan, "kernel_s": math.nan, "peak_process_memory_bytes": math.nan}
        if self._k32.QueryInformationJobObject(self.handle, JobObjectBasicAccountingInformation,
                                               ctypes.byref(acc), ctypes.sizeof(acc), None):
            out["user_s"] = acc.TotalUserTime / TICKS_PER_S
            out["kernel_s"] = acc.TotalKernelTime / TICKS_PER_S
        if self._k32.QueryInformationJobObject(self.handle, JobObjectExtendedLimitInformation,
                                               ctypes.byref(ext), ctypes.sizeof(ext), None):
            out["peak_process_memory_bytes"] = float(ext.PeakProcessMemoryUsed)
        return out

    def cpu_limit_hit(self) -> bool:
        """Whether the per-process user-time limit can explain a process's death: the job's
        total user time reached the limit. A heuristic (the total is at least any one
        process's time, so it can be reached by several processes together); callers use it
        only for a process that ended abnormally."""
        if self.cpu_seconds is None:
            return False
        return self.accounting()["user_s"] >= self.cpu_seconds

    def terminate(self) -> None:
        self._k32.TerminateJobObject(self.handle, 1)

    def close(self) -> None:
        if self.handle:
            self._k32.CloseHandle(self.handle)  # KILL_ON_JOB_CLOSE: kills any remaining member
            self.handle = None
