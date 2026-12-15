"""Windows portability checks that run on every host (issue #25, #90 Windows items).

On POSIX nothing here runs Windows code; the Job Object and ``msvcrt`` paths themselves are
tested on Windows by ``tests/test_windows_only.py`` (``docs/platforms.md``,
``scripts/windows/run_tests.ps1``), and this file runs there too, in the portable-code gate.
What is checked here:

* every ``aeroforge`` module imports when the interpreter looks like Windows (``sys.platform``
  ``"win32"``, ``os.name`` ``"nt"``, no ``fcntl``/``resource``/``pwd``/``grp``/``termios``/
  ``pty``/``tty``, no POSIX-only ``os``/``signal`` names);
* the platform-selection logic (:func:`open_tree_job`, :func:`job_cpu_exceeded`,
  :func:`job_limit_fields`) and the job bound of :class:`TreeMonitor`, with stand-in jobs;
* the engine's wiring of a node's Job Object, with a stand-in job;
* the ctypes layouts of the Job Object structures against the Windows SDK (winnt.h)
  definitions published on Microsoft Learn;
* the UI-directory pinning path the desktop shell takes, without ``os.getuid``.
"""

from __future__ import annotations

import ctypes
import math
import os
import subprocess
import sys
import textwrap
import time

import _execution_nodes as E
import pytest

from aeroforge.graph import AnalysisGraph, Engine, MemoryStore, NodeLimits, NodeSpec
from aeroforge.portable import limits as L

PY = sys.executable

# --------------------------------------------------------------------------------------------
# simulated-Windows import of every module
# --------------------------------------------------------------------------------------------
SIMULATE = textwrap.dedent(r"""
    import importlib, importlib.abc, os, pkgutil, signal, sys, types, traceback
    import pathlib._local as _pathlib_local

    import aeroforge

    # 1. import every module normally, so third-party packages are loaded with the host's
    #    (POSIX) view: this test is about aeroforge's own import-time code, not theirs
    names = []
    for m in pkgutil.walk_packages(aeroforge.__path__, "aeroforge."):
        if m.name.rsplit(".", 1)[-1] == "__main__":
            continue  # runs a CLI on import
        importlib.import_module(m.name)
        names.append(m.name)

    # 2. make the interpreter look like Windows
    BLOCK = {"fcntl", "resource", "pwd", "grp", "termios", "pty", "tty"}

    class Blocker(importlib.abc.MetaPathFinder):
        def find_spec(self, name, path=None, target=None):
            if name.split(".")[0] in BLOCK:
                raise ModuleNotFoundError(f"No module named {name!r} (simulated Windows)",
                                          name=name)
            return None

    for k in list(sys.modules):
        # aeroforge._core (the Rust extension) cannot be initialised twice in one process
        if k.split(".")[0] in BLOCK or (k.startswith("aeroforge") and k != "aeroforge._core"):
            del sys.modules[k]
    sys.meta_path.insert(0, Blocker())
    for name in ("getuid", "geteuid", "getgid", "getegid", "getgroups", "killpg", "setsid",
                 "getpgid", "setpgrp", "fork", "forkpty", "waitid", "wait3", "wait4",
                 "sysconf", "getloadavg", "mkfifo", "chown", "lchown", "WNOHANG", "WNOWAIT",
                 "P_PID", "WEXITED", "O_NOFOLLOW", "O_NONBLOCK"):
        if hasattr(os, name):
            delattr(os, name)
    for name in ("SIGKILL", "SIGXCPU", "SIGCHLD", "SIGHUP", "SIGUSR1", "SIGUSR2", "SIGALRM",
                 "SIGPIPE", "SIGQUIT"):
        if hasattr(signal, name):
            delattr(signal, name)
    signal.CTRL_C_EVENT, signal.CTRL_BREAK_EVENT = 0, 1

    # pathlib picks its flavour from os.name at Path() time: keep the host's for the stdlib
    class _HostOs(types.ModuleType):
        def __getattr__(self, k):
            return getattr(os, k)

    _host = _HostOs("os")
    _host.name = "posix"
    _pathlib_local.os = _host
    sys.platform = "win32"
    os.name = "nt"

    # 3. import every module again under the simulated platform
    failed = {}
    for n in ["aeroforge", *names]:
        try:
            importlib.import_module(n)
        except BaseException:
            failed[n] = traceback.format_exc(limit=-3)
    for n, tb in failed.items():
        print(f"FAILED {n}\n{tb}")
    print(f"IMPORTED {len(names) + 1 - len(failed)} OF {len(names) + 1}")

    # 4. the Windows branches were taken, and the desktop shell's UI-pinning path runs
    from aeroforge.portable import limits, locks
    from aeroforge.project import fsutil
    from aeroforge.server import uitree

    assert fsutil._WINDOWS is True
    assert uitree.POSIX is False
    assert locks.backends() == (None, None)  # no fcntl; msvcrt is absent on this host
    assert limits.plan_limits(sys.platform, cpu_seconds=1, address_space_bytes=2**30,
                              have_psutil=True).uses_job
    assert uitree._me() == ("user", "current Windows user")
    pinned = uitree.pin_ui_dir(sys.argv[1], full_tree=True)
    pinned.check(os.path.join(pinned.path, "index.html"))
    print("WINDOWS BRANCHES OK")
""")


@pytest.mark.skipif(sys.platform == "win32", reason="simulation for non-Windows hosts; on "
                    "Windows tests/test_windows_only.py imports every module natively")
def test_every_module_imports_when_the_platform_looks_like_windows(tmp_path):
    ui = tmp_path / "ui"
    ui.mkdir()
    (ui / "index.html").write_text("<!doctype html>", encoding="utf-8")
    r = subprocess.run([PY, "-c", SIMULATE, str(ui)], capture_output=True, text=True,
                       timeout=300)
    out = r.stdout + r.stderr
    assert r.returncode == 0, out[-6000:]
    assert "FAILED" not in out, out[-6000:]
    line = next(x for x in out.splitlines() if x.startswith("IMPORTED "))
    n, total = int(line.split()[1]), int(line.split()[3])
    assert n == total and total > 200, line  # 237 modules on 2026-12-12
    assert "WINDOWS BRANCHES OK" in out


# --------------------------------------------------------------------------------------------
# platform selection
# --------------------------------------------------------------------------------------------
class FakeJob:
    """Stand-in for :class:`WinJob` (same duck type)."""

    def __init__(self, used=(0.0,), *, assign_error: OSError | None = None):
        self.used = list(used)
        self.assign_error = assign_error
        self.assigned: list = []
        self.closed = 0
        self.job_cpu_seconds: float | None = None

    def assign(self, proc):
        if self.assign_error is not None:
            raise self.assign_error
        self.assigned.append(proc)

    def cpu_seconds_used(self) -> float:
        return self.used.pop(0) if len(self.used) > 1 else self.used[0]

    def set_job_cpu_limit(self, seconds: float) -> None:
        self.job_cpu_seconds = seconds

    def close(self) -> None:
        self.closed += 1


@pytest.mark.parametrize("platform", ["linux", "darwin", "cygwin"])
def test_open_tree_job_is_windows_only(platform):
    def never():
        raise AssertionError("no job outside Windows")

    assert L.open_tree_job(object(), platform=platform, factory=never) == (None, None)


def test_open_tree_job_on_windows_assigns_or_explains():
    proc = object()
    job = FakeJob()
    assert L.open_tree_job(proc, platform="win32", factory=lambda: job) == (job, None)
    assert job.assigned == [proc] and job.closed == 0

    def refuse():
        raise OSError(5, "CreateJobObjectW failed")

    j, note = L.open_tree_job(proc, platform="win32", factory=refuse)
    assert j is None and "no Job Object" in note and "sampled only" in note

    bad = FakeJob(assign_error=OSError(5, "AssignProcessToJobObject failed"))
    j, note = L.open_tree_job(proc, platform="win32", factory=lambda: bad)
    assert j is None and bad.closed == 1 and "not assigned" in note

    def broken():
        raise AttributeError("ctypes has no WinDLL")  # never propagates to the engine

    j, note = L.open_tree_job(proc, platform="win32", factory=broken)
    assert j is None and "WinDLL" in note


def test_job_cpu_exceeded_needs_the_limit_and_error_not_enough_quota():
    job = FakeJob()
    assert not L.job_cpu_exceeded(job, 1816)  # no job-wide limit set
    job.job_cpu_seconds = 2.0
    assert L.job_cpu_exceeded(job, 1816) and L.ERROR_NOT_ENOUGH_QUOTA == 1816
    # the exit status Windows actually sets (observed on Server 2025): the NTSTATUS whose Win32
    # code is ERROR_NOT_ENOUGH_QUOTA
    assert L.job_cpu_exceeded(job, 0xC0000044) and L.STATUS_QUOTA_EXCEEDED == 0xC0000044
    assert L.JOB_TIME_EXIT_STATUSES == {1816, 0xC0000044}
    assert not L.job_cpu_exceeded(job, 1) and not L.job_cpu_exceeded(job, None)
    assert not L.job_cpu_exceeded(None, 1816)


class EndingJob:
    """Stand-in job whose member count falls as the given sequence after terminate()."""

    def __init__(self, counts):
        self.counts = list(counts)
        self.terminated = 0
        self.closed = 0

    def terminate(self):
        self.terminated += 1

    def active_processes(self):
        return self.counts.pop(0) if len(self.counts) > 1 else self.counts[0]

    def close(self):
        self.closed += 1


def _fake_clock():
    now = [0.0]

    def sleep(dt):
        now[0] += dt

    return (lambda: now[0]), sleep


def test_end_job_terminates_and_waits_until_the_job_is_empty():
    clock, sleep = _fake_clock()
    job = EndingJob([3, 2, 0])
    assert L.end_job(job, 5.0, poll_s=0.1, clock=clock, sleep=sleep)
    assert job.terminated == 1 and job.counts == [0]
    assert clock() == pytest.approx(0.2)  # returned as soon as the count was 0


def test_end_job_gives_up_at_the_deadline_or_when_the_count_is_unreadable():
    clock, sleep = _fake_clock()
    assert not L.end_job(EndingJob([1]), 1.0, poll_s=0.25, clock=clock, sleep=sleep)
    assert clock() == pytest.approx(1.0)
    clock, sleep = _fake_clock()
    assert not L.end_job(EndingJob([None]), 1.0, clock=clock, sleep=sleep)
    assert clock() == 0.0


def test_job_limit_fields_optional_limits():
    f = L.job_limit_fields(None, None, job_cpu_seconds=2.5, job_memory_bytes=1 << 30,
                           active_processes=4)
    assert f["LimitFlags"] == 0x2000 | 0x4 | 0x200 | 0x8
    assert (f["PerJobUserTimeLimit"], f["JobMemoryLimit"], f["ActiveProcessLimit"]) == (
        25_000_000, 1 << 30, 4)
    # existing callers see exactly the old keys
    assert set(L.job_limit_fields(1, 2)) == {"LimitFlags", "PerProcessUserTimeLimit",
                                             "ProcessMemoryLimit"}
    for kw in ({"job_cpu_seconds": 0}, {"job_cpu_seconds": math.inf},
               {"job_cpu_seconds": math.nan}, {"job_memory_bytes": 0},
               {"job_memory_bytes": 1.5}, {"active_processes": 0},
               {"active_processes": True}, {"active_processes": -2}):
        with pytest.raises(ValueError):
            L.job_limit_fields(None, None, **kw)


def test_flag_values_match_winnt_h():
    # Microsoft Learn, "JOBOBJECT_BASIC_LIMIT_INFORMATION structure (winnt.h)", LimitFlags:
    # https://learn.microsoft.com/en-us/windows/win32/api/winnt/ns-winnt-jobobject_basic_limit_information
    assert (L.JOB_OBJECT_LIMIT_PROCESS_TIME, L.JOB_OBJECT_LIMIT_JOB_TIME,
            L.JOB_OBJECT_LIMIT_ACTIVE_PROCESS, L.JOB_OBJECT_LIMIT_PROCESS_MEMORY,
            L.JOB_OBJECT_LIMIT_JOB_MEMORY, L.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE) == (
        0x2, 0x4, 0x8, 0x100, 0x200, 0x2000)
    # JOBOBJECTINFOCLASS values used with Query/SetInformationJobObject
    assert (L.JobObjectBasicAccountingInformation, L.JobObjectExtendedLimitInformation) == (1, 9)


# --------------------------------------------------------------------------------------------
# Job Object structure layouts
# --------------------------------------------------------------------------------------------
# Field lists from the Windows SDK definitions on Microsoft Learn (retrieved 2026-12-12):
#   JOBOBJECT_BASIC_LIMIT_INFORMATION
#     https://learn.microsoft.com/en-us/windows/win32/api/winnt/ns-winnt-jobobject_basic_limit_information
#   JOBOBJECT_EXTENDED_LIMIT_INFORMATION
#     https://learn.microsoft.com/en-us/windows/win32/api/winnt/ns-winnt-jobobject_extended_limit_information
#   JOBOBJECT_BASIC_ACCOUNTING_INFORMATION
#     https://learn.microsoft.com/en-us/windows/win32/api/winnt/ns-winnt-jobobject_basic_accounting_information
#   IO_COUNTERS
#     https://learn.microsoft.com/en-us/windows/win32/api/winnt/ns-winnt-io_counters
# Offsets follow from those lists with natural alignment (LARGE_INTEGER/ULONGLONG 8 bytes,
# 8-aligned; DWORD 4; SIZE_T/ULONG_PTR 8 on x64 and arm64, 4 on x86), which is the MSVC
# default packing of winnt.h. Worked out by hand, not read from the struct under test.
BASIC_64 = {"PerProcessUserTimeLimit": 0, "PerJobUserTimeLimit": 8, "LimitFlags": 16,
            "MinimumWorkingSetSize": 24, "MaximumWorkingSetSize": 32,
            "ActiveProcessLimit": 40, "Affinity": 48, "PriorityClass": 56,
            "SchedulingClass": 60}
BASIC_32 = {"PerProcessUserTimeLimit": 0, "PerJobUserTimeLimit": 8, "LimitFlags": 16,
            "MinimumWorkingSetSize": 20, "MaximumWorkingSetSize": 24,
            "ActiveProcessLimit": 28, "Affinity": 32, "PriorityClass": 36,
            "SchedulingClass": 40}
EXT_64 = {"BasicLimitInformation": 0, "IoInfo": 64, "ProcessMemoryLimit": 112,
          "JobMemoryLimit": 120, "PeakProcessMemoryUsed": 128, "PeakJobMemoryUsed": 136}
EXT_32 = {"BasicLimitInformation": 0, "IoInfo": 48, "ProcessMemoryLimit": 96,
          "JobMemoryLimit": 100, "PeakProcessMemoryUsed": 104, "PeakJobMemoryUsed": 108}
ACCOUNTING = {"TotalUserTime": 0, "TotalKernelTime": 8, "ThisPeriodTotalUserTime": 16,
              "ThisPeriodTotalKernelTime": 24, "TotalPageFaultCount": 32,
              "TotalProcesses": 36, "ActiveProcesses": 40, "TotalTerminatedProcesses": 44}


def _offsets(struct: type) -> dict[str, int]:
    return {name: getattr(struct, name).offset for name, _t in struct._fields_}


@pytest.mark.parametrize("bits,size_t,basic,ext,sizes", [
    (64, ctypes.c_uint64, BASIC_64, EXT_64, (64, 144, 48)),
    (32, ctypes.c_uint32, BASIC_32, EXT_32, (48, 112, 48)),
])
def test_job_struct_offsets_match_the_sdk_definitions(bits, size_t, basic, ext, sizes):
    if ctypes.alignment(ctypes.c_longlong) != 8:
        pytest.fail("this host aligns long long to 4 bytes; the 8-byte LARGE_INTEGER "
                    "alignment of winnt.h cannot be reproduced here")
    b, e, a = L._job_structs(size_t)
    assert list(_offsets(b)) == list(basic)  # field order as documented
    assert _offsets(b) == basic and _offsets(e) == ext and _offsets(a) == ACCOUNTING
    io = e.IoInfo.size
    assert io == 48  # IO_COUNTERS: six ULONGLONG
    assert (ctypes.sizeof(b), ctypes.sizeof(e), ctypes.sizeof(a)) == sizes


def test_job_structs_default_to_the_host_pointer_size():
    b, e, _a = L._job_structs()
    want = BASIC_64 if ctypes.sizeof(ctypes.c_void_p) == 8 else BASIC_32
    assert _offsets(b) == want
    assert ctypes.sizeof(e) == (144 if ctypes.sizeof(ctypes.c_void_p) == 8 else 112)


# --------------------------------------------------------------------------------------------
# TreeMonitor with a job
# --------------------------------------------------------------------------------------------
def test_tree_monitor_takes_the_job_bound_and_ignores_failed_queries():
    proc = subprocess.Popen([PY, "-c", "import time; time.sleep(30)"])
    try:
        job = FakeJob(used=(0.0, 7.5, math.nan, 9.0))
        m = L.TreeMonitor(proc.pid, job=job)
        first = m.sample().cpu_seconds
        assert first < 1.0
        assert m.sample().cpu_seconds == 7.5  # short-lived descendants counted by the job
        assert m.sample().cpu_seconds == 7.5  # nan (query failed): ignored, never decreases
        assert m.sample().cpu_seconds == 9.0

        class Broken(FakeJob):
            def cpu_seconds_used(self):
                raise OSError(6, "invalid handle")

        assert L.TreeMonitor(proc.pid, job=Broken()).sample().cpu_seconds < 1.0
    finally:
        proc.kill()
        proc.wait()


# --------------------------------------------------------------------------------------------
# engine wiring (stand-in job; the real one is exercised only on Windows)
# --------------------------------------------------------------------------------------------
def _engine(spec: NodeSpec, **kw):
    events: list = []
    eng = Engine(AnalysisGraph([spec]), MemoryStore(), model_loader=None,
                 on_event=events.append, **kw)
    return eng, events


def test_engine_puts_a_limited_node_in_a_job_and_counts_its_accounting(monkeypatch):
    jobs: list[FakeJob] = []

    class ArmedJob(FakeJob):
        armed_at: float | None = None

        def assign(self, proc):
            super().assign(proc)
            self.assigned_at = time.monotonic()

        def set_job_cpu_limit(self, seconds: float) -> None:
            if self.armed_at is None:
                self.armed_at = time.monotonic()
            super().set_job_cpu_limit(seconds)

        # the job's accounting jumps past the limit once the engine has taken its baseline
        # and armed the backstop: only the job bound sees it (as for descendants that start
        # and exit between two samples, issue #90)
        def cpu_seconds_used(self) -> float:
            return 50.0 if self.job_cpu_seconds is not None else 0.0

    def fake_open(proc):
        jobs.append(ArmedJob())
        jobs[-1].assign(proc)
        return jobs[-1], None

    monkeypatch.setattr(L, "open_tree_job", fake_open)
    spec = NodeSpec("burn", E.BurnCPU, settings={"seconds": 30},
                    limits=NodeLimits(cpu_seconds=5.0))
    eng, events = _engine(spec)
    rep = eng.run({})
    finished = time.monotonic()
    # Arming follows the start message or the 10 s spawn grace (#279).
    # Bound that wait separately from the response to the 50 s usage jump.
    (job,) = jobs
    assert job.armed_at is not None and job.armed_at - job.assigned_at < 20
    assert finished - job.armed_at < 20
    err = rep.records["burn"].error
    assert err is not None and err.type == "ResourceLimitExceeded", err
    lim = next(e for e in events if e.kind == "failed").detail["limit"]
    assert lim["kind"] == "cpu_time" and lim["measured"] >= 45.0
    assert job.job_cpu_seconds == 6.0  # backstop armed at start: limit + 1 s grace
    assert job.closed == 1


def test_engine_reports_a_job_time_kill_as_a_cpu_limit(monkeypatch):
    # On Windows the job-wide user-time limit ends the node process with exit status
    # 0xC0000044 (STATUS_QUOTA_EXCEEDED; documented as 1816, ERROR_NOT_ENOUGH_QUOTA). POSIX
    # exit statuses are 8-bit, so the node exits with 24
    # here and the predicate is replaced by one that recognises it; the predicate itself is
    # tested in test_job_cpu_exceeded_needs_the_limit_and_error_not_enough_quota.
    monkeypatch.setattr(L, "open_tree_job", lambda proc: (FakeJob(), None))
    monkeypatch.setattr(L, "job_cpu_exceeded",
                        lambda job, code: job is not None and job.job_cpu_seconds is not None
                        and code == 24)
    spec = NodeSpec("exit", E.ExitWith, settings={"code": 24},
                    limits=NodeLimits(cpu_seconds=30.0))
    eng, _ = _engine(spec)
    rep = eng.run({})
    err = rep.records["exit"].error
    assert err.type == "ResourceLimitExceeded" and "Job Object PerJobUserTimeLimit" in err.message


def test_pipe_ready_treats_a_broken_pipe_as_end_of_file():
    import multiprocessing

    from aeroforge.graph.engine import _pipe_ready

    class Broken:
        """Windows: PipeConnection.poll after the writer closed (PeekNamedPipe fails)."""

        def poll(self, timeout):
            raise BrokenPipeError(109, "The pipe has been ended")

    assert _pipe_ready(Broken(), 0.02) is True
    recv, send = multiprocessing.Pipe(duplex=False)
    try:
        assert _pipe_ready(recv, 0) is False
        send.send(("note", "x"))
        send.close()
        assert _pipe_ready(recv, 0) is True and recv.recv() == ("note", "x")
        assert _pipe_ready(recv, 0) is True  # end-of-file
        with pytest.raises(EOFError):
            recv.recv()
    finally:
        recv.close()


def test_engine_records_why_a_node_has_no_job(monkeypatch):
    monkeypatch.setattr(L, "open_tree_job",
                        lambda proc: (None, "no Job Object for the node process (test)"))
    spec = NodeSpec("burn", E.BurnCPU, settings={"seconds": 0.05},
                    limits=NodeLimits(cpu_seconds=30))
    eng, _ = _engine(spec)
    rep = eng.run({})
    assert rep.outcomes["burn"] == "executed", rep.records["burn"].error
    assert any("no Job Object" in str(w) for w in rep.records["burn"].warnings)


def test_engine_puts_every_process_node_in_a_job_and_closes_it(monkeypatch):
    # issue #120: without limits too, so the system ends the node's tree when the service ends
    jobs: list[FakeJob] = []

    def fake_open(proc):
        jobs.append(FakeJob())
        jobs[-1].assign(proc)
        return jobs[-1], None

    monkeypatch.setattr(L, "open_tree_job", fake_open)
    eng, _ = _engine(NodeSpec("burn", E.ProcessBurn, settings={"seconds": 0.05}))
    rep = eng.run({})
    assert rep.outcomes["burn"] == "executed", rep.records["burn"].error
    (job,) = jobs
    assert len(job.assigned) == 1 and job.closed == 1
    assert job.job_cpu_seconds is None  # no limit: no CPU backstop armed
    assert not rep.records["burn"].warnings


def test_engine_records_why_a_process_node_without_limits_has_no_job(monkeypatch):
    monkeypatch.setattr(L, "open_tree_job", lambda proc: (
        None, "no Job Object for the node process (test): CPU time is sampled only"))
    eng, _ = _engine(NodeSpec("burn", E.ProcessBurn, settings={"seconds": 0.05}))
    rep = eng.run({})
    assert rep.outcomes["burn"] == "executed", rep.records["burn"].error
    assert [str(w) for w in rep.records["burn"].warnings] == [
        "no Job Object for the node process (test): the node's process tree is not ended by "
        "the system if the service is killed"]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX selection; the Windows one is "
                    "checked by tests/test_windows_only.py")
def test_no_job_outside_windows_by_default():
    # the real selection on this host: POSIX keeps RUSAGE_CHILDREN + process groups
    assert L.open_tree_job(object()) == (None, None)
    assert os.name == "posix"
