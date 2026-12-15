"""Portable CPU-time and memory limits for child processes (issue #25, ARCH §8).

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

:func:`peak_rss_bytes` reads the calling process's own peak resident set, the kernel's
high-water mark: ``getrusage(RUSAGE_SELF).ru_maxrss`` on POSIX, the peak working set
(``GetProcessMemoryInfo``) on Windows.

When psutil cannot be imported, resident-set sampling falls back to the direct child only
(``ps``/``tasklist``, :func:`aeroforge.solvers.execution._rss_bytes`), and that is reported.
Sampling is periodic: a process can overshoot a resident-set limit between two samples,
and the measured peak is the largest *sampled* value, not the true peak.

**Windows.** The Job Object paths (:class:`WinJob`, :func:`open_tree_job`) are written to the
Win32 documentation (``SetInformationJobObject`` with ``JOBOBJECT_EXTENDED_LIMIT_INFORMATION``,
``QueryInformationJobObject`` with ``JobObjectBasicAccountingInformation``) and use the limits
``PerProcessUserTimeLimit``, ``PerJobUserTimeLimit``, ``ProcessMemoryLimit``,
``JobMemoryLimit`` and ``ActiveProcessLimit`` with kill-on-close.

**Job accounting (Windows).** A process tree in a Job Object (:class:`TreeMonitor` with
``job=``) also gets the job's ``TotalUserTime + TotalKernelTime``: the exact CPU time of every
process ever in the job, including one that started and exited between two samples
(issue #90). It is a third lower bound next to the sampled and reaped ones, so a monitor with
a job never reports less than one without.
"""

from __future__ import annotations

import contextlib
import math
import os
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal

__all__ = [
    "LimitPlan",
    "ResourceLimitExceeded",
    "TreeMonitor",
    "TreeSample",
    "WinJob",
    "add_process_tracker",
    "apply_rlimits",
    "end_job",
    "job_cpu_exceeded",
    "job_limit_fields",
    "kill_tree",
    "open_tree_job",
    "peak_rss_bytes",
    "plan_limits",
    "process_ended",
    "process_started",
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
    Its hard limit is one second above the soft one: Linux sends ``SIGKILL`` instead of
    ``SIGXCPU`` when the soft and hard limits are equal (the hard limit is checked first), and
    callers recognise a CPU-limit kill by ``SIGXCPU``. The process still dies at the hard
    limit if it handles or ignores ``SIGXCPU``. A process cannot raise its hard limit, so an
    inherited hard limit below that caps both (soft == hard: SIGKILL on Linux at the limit).
    Only async-signal-safe-ish calls (no locks): usable between ``fork`` and ``exec``.
    """
    import resource

    notes: list[str] = []
    cpu = None if cpu_seconds is None else math.ceil(cpu_seconds + cpu_grace_s)
    for kind, label, soft, hard in (
        (resource.RLIMIT_CPU, "RLIMIT_CPU", cpu, None if cpu is None else cpu + 1),
        (resource.RLIMIT_AS, "RLIMIT_AS", address_space_bytes, address_space_bytes),
    ):
        if soft is None:
            continue
        try:
            want_soft, want_hard = int(soft), int(soft if hard is None else hard)
            if kind == resource.RLIMIT_CPU:
                cur_hard = resource.getrlimit(kind)[1]
                if cur_hard != resource.RLIM_INFINITY and want_hard > cur_hard:
                    want_soft, want_hard = min(want_soft, cur_hard), cur_hard
            resource.setrlimit(kind, (want_soft, want_hard))
        except (ValueError, OSError, OverflowError) as e:  # too large for rlim_t: a note
            notes.append(f"{label} not applied: {e}")
    return notes


# --------------------------------------------------------------------------------------------
# peak resident set of the calling process
# --------------------------------------------------------------------------------------------
def peak_rss_bytes() -> int:
    """The calling process's peak resident set size so far [bytes].

    A high-water mark the kernel keeps (exact, not sampled): on POSIX
    ``getrusage(RUSAGE_SELF).ru_maxrss`` (bytes on macOS, kibibytes on Linux), on Windows the
    peak working set (``PeakWorkingSetSize`` of ``GetProcessMemoryInfo``). The growth over a
    piece of work is the difference of two readings; it is zero when the process had already
    peaked higher before."""
    if sys.platform == "win32":  # pragma: no cover - Windows only
        return _windows_peak_working_set()
    import resource

    r = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return int(r) if sys.platform == "darwin" else int(r) * 1024


def _memory_counters_struct(size_t: Any = None) -> type:
    """ctypes layout of ``PROCESS_MEMORY_COUNTERS`` (psapi.h; Microsoft Learn,
    "PROCESS_MEMORY_COUNTERS structure (psapi.h)"), from ``ctypes`` types only so it can be
    checked on any host. ``size_t`` as in :func:`_job_structs`."""
    import ctypes

    SIZE_T = ctypes.c_size_t if size_t is None else size_t

    class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
        _fields_ = [("cb", ctypes.c_uint32), ("PageFaultCount", ctypes.c_uint32),
                    *((n, SIZE_T) for n in (
                        "PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage",
                        "QuotaPagedPoolUsage", "QuotaPeakNonPagedPoolUsage",
                        "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage"))]

    return PROCESS_MEMORY_COUNTERS


def _windows_peak_working_set() -> int:  # pragma: no cover - Windows only
    import ctypes
    from ctypes import wintypes

    pmc_t = _memory_counters_struct()
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    k32.K32GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(pmc_t),
                                            wintypes.DWORD]
    k32.K32GetProcessMemoryInfo.restype = wintypes.BOOL
    pmc = pmc_t()
    pmc.cb = ctypes.sizeof(pmc)
    if not k32.K32GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb):
        raise ctypes.WinError(ctypes.get_last_error())
    return int(pmc.PeakWorkingSetSize)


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

    * *job* (Windows, ``job`` given): the Job Object's accounting, ``TotalUserTime +
      TotalKernelTime`` of every process that has been in the job, terminated ones included
      (:meth:`WinJob.cpu_seconds_used`). Exact for processes inside the job; a process
      created in the instant before :meth:`WinJob.assign` is outside it. A query that fails
      (``nan``) is ignored.

    The monitor holds a psutil ``Process`` for ``pid`` from the start: :meth:`kill` only
    touches the tree of that process, never of an unrelated one that later got its PID.
    """

    def __init__(self, pid: int, *, fallback_rss: Callable[[int], int | None] | None = None,
                 job: Any = None):
        self.pid = pid
        #: a :class:`WinJob` (or anything with ``cpu_seconds_used() -> float``) holding the
        #: tree, whose accounting is a lower bound of its CPU time; ``None`` elsewhere
        self.job = job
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
        self.cpu_max = max(self.cpu_max, own_live + self._gone_own, reaped_live,
                           self._job_cpu())
        return TreeSample(rss, self.cpu_max, n)

    def _job_cpu(self) -> float:
        """The job's accounted CPU time [s]; 0 without a job or when the query fails."""
        if self.job is None:
            return 0.0
        try:
            v = float(self.job.cpu_seconds_used())
        except (OSError, ValueError, TypeError):
            return 0.0
        return v if math.isfinite(v) and v >= 0 else 0.0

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
# Process tracking (issue #120)
# --------------------------------------------------------------------------------------------
#: Called with ``(True, pid)`` when a process that runs analysis work starts (a graph node's
#: process, a solver subprocess, a remote-worker subprocess) and ``(False, pid)`` once it is dead. The supervised server's
#: reaper (:func:`aeroforge.server.parent_watch.start_reaper`) installs one, so it can kill
#: these trees if the server itself is killed. Empty otherwise (and in every node process).
_TRACKERS: list[Callable[[bool, int], None]] = []


def add_process_tracker(tracker: Callable[[bool, int], None]) -> Callable[[], None]:
    """Call ``tracker(started, pid)`` for every process reported with :func:`process_started`
    and :func:`process_ended` from now on; returns a function that removes it."""
    _TRACKERS.append(tracker)

    def remove() -> None:
        with contextlib.suppress(ValueError):
            _TRACKERS.remove(tracker)

    return remove


def _notify(started: bool, pid: int) -> None:
    for tracker in list(_TRACKERS):
        with contextlib.suppress(Exception):  # a tracker must never break a node or a solver
            tracker(started, pid)


def process_started(pid: int) -> None:
    """Report a just-started process that runs analysis work (see :data:`_TRACKERS`)."""
    _notify(True, pid)


def process_ended(pid: int) -> None:
    """Report that a process reported with :func:`process_started` is dead."""
    _notify(False, pid)


# --------------------------------------------------------------------------------------------
# Windows Job Objects
# --------------------------------------------------------------------------------------------
# LimitFlags values of JOBOBJECT_BASIC_LIMIT_INFORMATION (winnt.h; Microsoft Learn,
# "JOBOBJECT_BASIC_LIMIT_INFORMATION structure (winnt.h)",
# https://learn.microsoft.com/en-us/windows/win32/api/winnt/ns-winnt-jobobject_basic_limit_information)
JOB_OBJECT_LIMIT_PROCESS_TIME = 0x00000002
JOB_OBJECT_LIMIT_JOB_TIME = 0x00000004
JOB_OBJECT_LIMIT_ACTIVE_PROCESS = 0x00000008
JOB_OBJECT_LIMIT_PROCESS_MEMORY = 0x00000100
JOB_OBJECT_LIMIT_JOB_MEMORY = 0x00000200
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
JobObjectBasicAccountingInformation = 1
JobObjectExtendedLimitInformation = 9
#: ``ERROR_NOT_ENOUGH_QUOTA``: the exit status the Microsoft documentation gives for a process
#: the system ends for a job's user-time limit (end-of-job action
#: ``JOB_OBJECT_TERMINATE_AT_END_OF_JOB``, the default)
ERROR_NOT_ENOUGH_QUOTA = 1816
#: ``STATUS_QUOTA_EXCEEDED`` (0xC0000044), the NTSTATUS whose Win32 error code is
#: ``ERROR_NOT_ENOUGH_QUOTA``: the exit status such a process actually has. Observed on
#: Windows Server 2025 (build 26100, GitHub-hosted windows-latest) by
#: ``tests/test_windows_only.py::test_job_cpu_limit_ends_the_job_with_error_not_enough_quota``.
STATUS_QUOTA_EXCEEDED = 0xC0000044
#: the exit statuses that mean "ended by the job-wide user-time limit": the observed NTSTATUS
#: and the documented Win32 code
JOB_TIME_EXIT_STATUSES = frozenset({STATUS_QUOTA_EXCEEDED, ERROR_NOT_ENOUGH_QUOTA})
#: 100-nanosecond ticks per second (``LARGE_INTEGER`` times of the Job Object API)
TICKS_PER_S = 10_000_000


def _ticks(name: str, seconds: float) -> int:
    if not (seconds > 0 and math.isfinite(seconds)):
        raise ValueError(f"{name} must be finite and > 0, got {seconds!r}")
    return math.ceil(seconds * TICKS_PER_S)


def _positive_int(name: str, v: int) -> int:
    if isinstance(v, bool) or int(v) != v or v <= 0:
        raise ValueError(f"{name} must be a positive integer, got {v!r}")
    return int(v)


def job_limit_fields(cpu_seconds: float | None, memory_bytes: int | None, *,
                     job_cpu_seconds: float | None = None,
                     job_memory_bytes: int | None = None,
                     active_processes: int | None = None) -> dict[str, int]:
    """``LimitFlags`` and limit fields for ``JOBOBJECT_EXTENDED_LIMIT_INFORMATION``.

    Always ``KILL_ON_JOB_CLOSE`` (tree kill); ``PROCESS_TIME`` with
    ``PerProcessUserTimeLimit`` in 100-ns ticks (rounded up); ``PROCESS_MEMORY`` with
    ``ProcessMemoryLimit`` in bytes. Optional, keyword-only (their keys appear only when
    given): ``JOB_TIME`` with ``PerJobUserTimeLimit`` (user time of the whole job, terminated
    processes included; the system adds the user time the job's processes already have when
    it is set), ``JOB_MEMORY`` with ``JobMemoryLimit`` (committed memory of all processes
    together) and ``ACTIVE_PROCESS`` with ``ActiveProcessLimit`` (a process that would exceed
    it is terminated). Pure.
    """
    flags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    out = {"PerProcessUserTimeLimit": 0, "ProcessMemoryLimit": 0}
    if cpu_seconds is not None:
        flags |= JOB_OBJECT_LIMIT_PROCESS_TIME
        out["PerProcessUserTimeLimit"] = _ticks("cpu_seconds", cpu_seconds)
    if memory_bytes is not None:
        if memory_bytes <= 0:
            raise ValueError(f"memory_bytes must be > 0, got {memory_bytes!r}")
        flags |= JOB_OBJECT_LIMIT_PROCESS_MEMORY
        out["ProcessMemoryLimit"] = int(memory_bytes)
    if job_cpu_seconds is not None:
        flags |= JOB_OBJECT_LIMIT_JOB_TIME
        out["PerJobUserTimeLimit"] = _ticks("job_cpu_seconds", job_cpu_seconds)
    if job_memory_bytes is not None:
        flags |= JOB_OBJECT_LIMIT_JOB_MEMORY
        out["JobMemoryLimit"] = _positive_int("job_memory_bytes", job_memory_bytes)
    if active_processes is not None:
        flags |= JOB_OBJECT_LIMIT_ACTIVE_PROCESS
        out["ActiveProcessLimit"] = _positive_int("active_processes", active_processes)
    out["LimitFlags"] = flags
    return out


def _job_structs(size_t: Any = None) -> tuple[type, type, type]:
    """ctypes layouts of the Win32 job structures, defined from ``ctypes`` types only so
    their layouts can be checked on any host (``tests/test_windows_portability.py`` checks
    every offset against the winnt.h definitions on Microsoft Learn).

    ``size_t`` is the type of ``SIZE_T``/``ULONG_PTR`` (default ``ctypes.c_size_t``, the
    host's); tests pass ``ctypes.c_uint32`` to check the 32-bit layout. ``LARGE_INTEGER`` is
    ``c_longlong`` (8-byte aligned on x86, x64 and arm64 Windows alike)."""
    import ctypes

    DWORD = ctypes.c_uint32
    SIZE_T = ctypes.c_size_t if size_t is None else size_t

    class IO_COUNTERS(ctypes.Structure):
        _fields_ = [(n, ctypes.c_ulonglong) for n in (
            "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
            "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

    class BASIC(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_longlong),
                    ("PerJobUserTimeLimit", ctypes.c_longlong),
                    ("LimitFlags", DWORD),
                    ("MinimumWorkingSetSize", SIZE_T),
                    ("MaximumWorkingSetSize", SIZE_T),
                    ("ActiveProcessLimit", DWORD),
                    ("Affinity", SIZE_T),
                    ("PriorityClass", DWORD),
                    ("SchedulingClass", DWORD)]

    class EXTENDED(ctypes.Structure):
        _fields_ = [("BasicLimitInformation", BASIC), ("IoInfo", IO_COUNTERS),
                    ("ProcessMemoryLimit", SIZE_T),
                    ("JobMemoryLimit", SIZE_T),
                    ("PeakProcessMemoryUsed", SIZE_T),
                    ("PeakJobMemoryUsed", SIZE_T)]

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


class WinJob:  # pragma: no cover - exercised only on Windows (tests/test_windows_only.py)
    """Win32 Job Object: tree termination (``KILL_ON_JOB_CLOSE``) plus optional limits
    (:func:`job_limit_fields`): per-process user time and committed memory, and, keyword-only,
    job-wide user time, job-wide committed memory and the number of active processes.

    Children a member creates with ``CreateProcess`` join the job (and every job above it)
    automatically; jobs nest on Windows 8 / Server 2012 and later, so a solver job created
    inside a node's job is a child job of it."""

    def __init__(self, cpu_seconds: float | None = None, memory_bytes: int | None = None, *,
                 job_cpu_seconds: float | None = None, job_memory_bytes: int | None = None,
                 active_processes: int | None = None):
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
        self.handle = None
        h = k32.CreateJobObjectW(None, None)
        if not h:
            raise OSError(ctypes.get_last_error(), "CreateJobObjectW failed")
        self.handle = h
        self.cpu_seconds, self.memory_bytes = cpu_seconds, memory_bytes
        self._limits = {"cpu_seconds": cpu_seconds, "memory_bytes": memory_bytes,
                        "job_cpu_seconds": job_cpu_seconds,
                        "job_memory_bytes": job_memory_bytes,
                        "active_processes": active_processes}
        try:
            self._apply()
        except OSError:
            self.close()
            raise

    @property
    def job_cpu_seconds(self) -> float | None:
        return self._limits["job_cpu_seconds"]

    def _apply(self) -> None:
        import ctypes

        lim = self._limits
        f = job_limit_fields(lim["cpu_seconds"], lim["memory_bytes"],
                             job_cpu_seconds=lim["job_cpu_seconds"],
                             job_memory_bytes=lim["job_memory_bytes"],
                             active_processes=lim["active_processes"])
        info = self._extended()
        b = info.BasicLimitInformation
        b.LimitFlags = f["LimitFlags"]
        b.PerProcessUserTimeLimit = f["PerProcessUserTimeLimit"]
        b.PerJobUserTimeLimit = f.get("PerJobUserTimeLimit", 0)
        b.ActiveProcessLimit = f.get("ActiveProcessLimit", 0)
        info.ProcessMemoryLimit = f["ProcessMemoryLimit"]
        info.JobMemoryLimit = f.get("JobMemoryLimit", 0)
        if not self._k32.SetInformationJobObject(self.handle, JobObjectExtendedLimitInformation,
                                                 ctypes.byref(info), ctypes.sizeof(info)):
            raise OSError(ctypes.get_last_error(), "SetInformationJobObject failed")

    def set_job_cpu_limit(self, seconds: float) -> None:
        """Set ``PerJobUserTimeLimit`` now. The system adds the user time the job's processes
        already have, so the limit counts from this call (like ``RLIMIT_CPU`` set to the
        process's own CPU time + budget); when it is reached every process in the job is
        terminated with exit status ``STATUS_QUOTA_EXCEEDED`` (documented as
        ``ERROR_NOT_ENOUGH_QUOTA``; see :data:`JOB_TIME_EXIT_STATUSES`). User time only."""
        old = self._limits["job_cpu_seconds"]
        self._limits["job_cpu_seconds"] = seconds
        try:
            self._apply()
        except OSError:
            self._limits["job_cpu_seconds"] = old
            raise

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
        """Total user and kernel CPU time of every process ever in the job [s] (terminated
        ones and those of child jobs included), the number of processes ever in it, and the
        peak committed memory of any one process and of the job [bytes] (``nan`` when the
        query fails)."""
        import ctypes

        acc = self._accounting()
        ext = self._extended()
        out = {"user_s": math.nan, "kernel_s": math.nan, "total_processes": math.nan,
               "peak_process_memory_bytes": math.nan, "peak_job_memory_bytes": math.nan}
        if self.handle is None:
            return out
        if self._k32.QueryInformationJobObject(self.handle, JobObjectBasicAccountingInformation,
                                               ctypes.byref(acc), ctypes.sizeof(acc), None):
            out["user_s"] = acc.TotalUserTime / TICKS_PER_S
            out["kernel_s"] = acc.TotalKernelTime / TICKS_PER_S
            out["total_processes"] = float(acc.TotalProcesses)
        if self._k32.QueryInformationJobObject(self.handle, JobObjectExtendedLimitInformation,
                                               ctypes.byref(ext), ctypes.sizeof(ext), None):
            out["peak_process_memory_bytes"] = float(ext.PeakProcessMemoryUsed)
            out["peak_job_memory_bytes"] = float(ext.PeakJobMemoryUsed)
        return out

    def cpu_seconds_used(self) -> float:
        """User + kernel CPU time of every process ever in the job [s] (``nan`` if the query
        fails): the *job* lower bound of :class:`TreeMonitor`."""
        a = self.accounting()
        return a["user_s"] + a["kernel_s"]

    def cpu_limit_hit(self) -> bool:
        """Whether the per-process user-time limit can explain a process's death: the job's
        total user time reached the limit. A heuristic (the total is at least any one
        process's time, so it can be reached by several processes together); callers use it
        only for a process that ended abnormally."""
        if self.cpu_seconds is None:
            return False
        return self.accounting()["user_s"] >= self.cpu_seconds

    def active_processes(self) -> int | None:
        """The number of processes in the job now (``ActiveProcesses`` of
        ``JOBOBJECT_BASIC_ACCOUNTING_INFORMATION``), or ``None`` when it cannot be read. A
        process leaves the job when it has ended, so 0 after :meth:`terminate` means every
        member is gone (``TerminateJobObject`` returns before they are)."""
        import ctypes

        if self.handle is None:
            return None
        acc = self._accounting()
        if not self._k32.QueryInformationJobObject(self.handle, JobObjectBasicAccountingInformation,
                                                   ctypes.byref(acc), ctypes.sizeof(acc), None):
            return None
        return int(acc.ActiveProcesses)

    def terminate(self) -> None:
        if self.handle:
            self._k32.TerminateJobObject(self.handle, 1)

    def close(self) -> None:
        if self.handle:
            self._k32.CloseHandle(self.handle)  # KILL_ON_JOB_CLOSE: kills any remaining member
            self.handle = None


def open_tree_job(proc: Any, *, platform: str | None = None,
                  factory: Callable[[], Any] | None = None) -> tuple[Any, str | None]:
    """Windows: put a just-started process (``multiprocessing.Process`` or ``Popen``) and
    everything it will start into a new kill-on-close Job Object, for exact CPU accounting
    (:class:`TreeMonitor` ``job=``) and tree termination. Returns ``(job, None)``, or
    ``(None, note)`` when the job cannot be made or the process cannot be assigned (the
    caller then relies on psutil sampling alone and records the note). Elsewhere returns
    ``(None, None)``: POSIX uses ``RUSAGE_CHILDREN`` and process groups instead.

    A process the child creates before the assignment (the few milliseconds after
    ``CreateProcess``) is outside the job: the same documented gap as the solver runner.
    ``platform``/``factory`` are seams for tests on any host."""
    if (sys.platform if platform is None else platform) != "win32":
        return None, None
    make = WinJob if factory is None else factory
    # any failure (not only OSError): the job is an extra bound on top of sampling, and the
    # caller has started the process outside its own try/finally, so this must not raise
    try:
        job = make()
    except Exception as e:
        return None, f"no Job Object for the node process ({e}): CPU time is sampled only"
    try:
        job.assign(proc)
    except Exception as e:
        job.close()
        return None, (f"node process not assigned to a Job Object ({e}): CPU time is sampled "
                      "only")
    return job, None


def end_job(job: Any, timeout: float, *, poll_s: float = 0.02,
            clock: Callable[[], float] = time.monotonic,
            sleep: Callable[[float], None] = time.sleep) -> bool:
    """Terminate every process in ``job`` (a :class:`WinJob`) and wait, at most ``timeout``
    seconds, until none is left: ``TerminateJobObject`` only starts the termination, as
    ``TerminateProcess`` does. True once the job is empty; False when processes remain at the
    deadline or the job cannot be queried. ``clock``/``sleep`` are seams for tests."""
    job.terminate()
    deadline = clock() + timeout
    while True:
        n = job.active_processes()
        if n == 0:
            return True
        remaining = deadline - clock()
        if n is None or remaining <= 0:
            return False
        sleep(min(poll_s, remaining))


def job_cpu_exceeded(job: Any, exitcode: int | None) -> bool:
    """True if a process in ``job`` was ended by the job-wide user-time limit
    (:meth:`WinJob.set_job_cpu_limit`): a limit is set and the exit status is one the system
    sets for that termination, :data:`JOB_TIME_EXIT_STATUSES` (Windows' counterpart of POSIX
    ``-SIGXCPU``). Pure; tested with a stand-in job."""
    return (job is not None and getattr(job, "job_cpu_seconds", None) is not None
            and exitcode in JOB_TIME_EXIT_STATUSES)
