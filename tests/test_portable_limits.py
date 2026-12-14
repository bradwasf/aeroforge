"""Portable process limits (issue #25): dispatch, Job Object fields, psutil tree monitor.

Windows Job Object code is checked here only through its pure parts (dispatch, limit fields,
structure layouts); ``tests/test_windows_only.py`` tests it on Windows.
"""

from __future__ import annotations

import ctypes
import json
import signal
import subprocess
import sys
import textwrap
import time

import pytest

from aeroforge.portable import limits as L
from aeroforge.solvers.execution import RunLimits, SubprocessResult, run_subprocess

PY = sys.executable
posix_only = pytest.mark.skipif(sys.platform == "win32", reason="POSIX process semantics")
MiB = 1024**2


# --- dispatch ------------------------------------------------------------------------------
@pytest.mark.parametrize("platform,cpu,asp", [
    ("linux", "rlimit", "rlimit"), ("darwin", "rlimit", "rlimit"), ("win32", "job", "job"),
])
def test_plan_per_platform(platform, cpu, asp):
    p = L.plan_limits(platform, cpu_seconds=2, address_space_bytes=1 << 30,
                      max_rss_bytes=1 << 28, have_psutil=True)
    assert (p.cpu, p.address_space, p.rss) == (cpu, asp, "psutil")
    assert p.uses_job == (platform == "win32") and p.uses_rlimit == (platform != "win32")
    assert p.notes == ()


@pytest.mark.parametrize("platform", ["linux", "darwin", "win32"])
def test_plan_without_psutil_falls_back_and_says_so(platform):
    p = L.plan_limits(platform, max_rss_bytes=1, have_psutil=False)
    assert p.rss == "sample-child" and "direct child only" in p.notes[0]


def test_plan_nothing_requested():
    p = L.plan_limits("win32", have_psutil=True)
    assert (p.cpu, p.address_space, p.rss, p.uses_job) == (None, None, None, False)


# --- Windows Job Object fields and layouts (pure) ------------------------------------------
def test_job_limit_fields():
    # 100-ns ticks: 3 s -> 3e7; 0.25 s -> 2.5e6; a fraction of a tick rounds up
    f = L.job_limit_fields(3, None)
    assert f["LimitFlags"] == 0x2000 | 0x2 and f["PerProcessUserTimeLimit"] == 30_000_000
    assert L.job_limit_fields(0.25, None)["PerProcessUserTimeLimit"] == 2_500_000
    assert L.job_limit_fields(1e-8, None)["PerProcessUserTimeLimit"] == 1
    g = L.job_limit_fields(None, 256 * MiB)
    assert g["LimitFlags"] == 0x2000 | 0x100 and g["ProcessMemoryLimit"] == 256 * MiB
    assert L.job_limit_fields(None, None) == {
        "LimitFlags": 0x2000, "PerProcessUserTimeLimit": 0, "ProcessMemoryLimit": 0}
    for bad in (0, -1, float("inf"), float("nan")):
        with pytest.raises(ValueError):
            L.job_limit_fields(bad, None)
    with pytest.raises(ValueError):
        L.job_limit_fields(None, 0)


@pytest.mark.skipif(ctypes.sizeof(ctypes.c_void_p) != 8, reason="64-bit layout")
def test_job_struct_layouts_match_the_x64_abi():
    # Sizes derived from the documented field lists with x64 natural alignment:
    # BASIC_LIMIT: 8+8+4(+4 pad)+8+8+4(+4 pad)+8+4+4 = 64;
    # EXTENDED_LIMIT: 64 + IO_COUNTERS 6*8 = 48 + 4*8 = 144;
    # BASIC_ACCOUNTING: 4*8 + 4*4 = 48.
    basic, ext, acc = L._job_structs()
    assert (ctypes.sizeof(basic), ctypes.sizeof(ext), ctypes.sizeof(acc)) == (64, 144, 48)
    assert ext.ProcessMemoryLimit.offset == 112 and basic.LimitFlags.offset == 16


def test_memory_counters_struct_layout():
    # PROCESS_MEMORY_COUNTERS: two DWORDs, then eight SIZE_T: 4+4+8*8 = 72 bytes on 64-bit
    # Windows, 4+4+8*4 = 40 on 32-bit; PeakWorkingSetSize at offset 8 on both.
    for size_t, size in ((ctypes.c_uint64, 72), (ctypes.c_uint32, 40)):
        pmc = L._memory_counters_struct(size_t)
        assert ctypes.sizeof(pmc) == size
        assert pmc.PeakWorkingSetSize.offset == 8 and pmc.PeakPagefileUsage.offset == size - (
            ctypes.sizeof(size_t))


def test_peak_rss_bytes_sees_touched_memory_in_bytes():
    """A fresh child's peak resident set, read before and after it writes 100 MiB, grows by
    about 100 MiB: the unit is bytes on every platform (kibibytes or bytes from the kernel)."""
    code = textwrap.dedent("""
        import json
        from aeroforge.portable.limits import peak_rss_bytes
        p0 = peak_rss_bytes()
        block = b"\\x01" * (100 * 2**20)
        p1 = peak_rss_bytes()
        print(json.dumps([p0, p1, peak_rss_bytes() >= p1, len(block)]))
    """)
    out = subprocess.run([PY, "-I", "-c", code], capture_output=True, text=True, timeout=60,
                         check=True)
    p0, p1, monotonic, _ = json.loads(out.stdout)
    assert 1 * MiB < p0 < 1024 * MiB, p0
    assert 90 * MiB <= p1 - p0 <= 200 * MiB, (p0, p1)
    assert monotonic


def test_cpu_exceeded_property():
    sigxcpu = getattr(signal, "SIGXCPU", None)
    base = dict(args=[], stdout="", stderr="", wall_time_s=0.0)
    if sigxcpu is not None:
        assert SubprocessResult(returncode=-sigxcpu, **base).cpu_exceeded
    assert not SubprocessResult(returncode=-9, **base).cpu_exceeded
    assert SubprocessResult(returncode=1816, cpu_limit_hit=True, **base).cpu_exceeded


def test_resource_limit_exceeded_message():
    e = L.ResourceLimitExceeded("memory", 100 * MiB, 150 * MiB, "psutil process-tree sampling",
                                subject="node 'mc'")
    s = str(e)
    assert "node 'mc' exceeded its resident memory limit of 104857600 bytes (100.0 MiB)" in s
    assert "measured 157286400 bytes" in s and "never run at lower fidelity" in s
    assert (e.kind, e.unit) == ("memory", "bytes")


# --- POSIX rlimits -------------------------------------------------------------------------
@posix_only
def test_apply_rlimits_cpu_kills_a_busy_child_with_sigxcpu():
    code = textwrap.dedent("""
        from aeroforge.portable.limits import apply_rlimits
        assert apply_rlimits(0.5, None) == []   # rounded up to 1 s
        import resource
        # hard = soft + 1 s: with equal limits Linux sends SIGKILL, not SIGXCPU
        assert resource.getrlimit(resource.RLIMIT_CPU) == (1, 2)
        while True:
            pass
    """)
    r = subprocess.run([PY, "-c", code], timeout=60, capture_output=True, text=True)
    assert r.returncode == -signal.SIGXCPU, r.stderr


# --- psutil tree monitor -------------------------------------------------------------------
TREE = textwrap.dedent("""
    import subprocess, sys, time
    kid = ("import os, sys, time\\n"
           "os.setsid()\\n"           # leaves the process group: only a tree walk finds it
           "b = bytearray(%d)\\n"
           "for i in range(0, len(b), 4096): b[i] = 1\\n"
           "open(sys.argv[1], 'w').close()\\n"
           "time.sleep(60)\\n")
    subprocess.Popen([sys.executable, "-c", kid % int(sys.argv[2]), sys.argv[1]])
    time.sleep(60)
""")


def _wait_file(p, proc, timeout=30):
    end = time.monotonic() + timeout
    while not p.exists():
        assert time.monotonic() < end and proc.poll() is None
        time.sleep(0.02)


@posix_only
def test_tree_monitor_counts_a_grandchild_and_kill_tree_reaches_it(tmp_path):
    import psutil

    ready = tmp_path / "ready"
    proc = subprocess.Popen([PY, "-c", TREE, str(ready), str(200 * MiB)])
    try:
        _wait_file(ready, proc)
        m = L.TreeMonitor(proc.pid)
        s = m.sample()
        assert s.processes == 2 and s.rss_bytes >= 200 * MiB
        kids = m.descendants()
        assert len(kids) == 1
        L.kill_tree(proc.pid, known=kids)
        assert proc.wait(10) == -signal.SIGKILL
        kids[0].wait(10)
        assert not psutil.pid_exists(kids[0].pid) or kids[0].status() == psutil.STATUS_ZOMBIE
    finally:
        proc.kill()


def test_tree_monitor_fallback_without_psutil(monkeypatch):
    monkeypatch.setitem(sys.modules, "psutil", None)  # import psutil -> ImportError
    m = L.TreeMonitor(12345, fallback_rss=lambda pid: 7 * MiB if pid == 12345 else None)
    assert not m.psutil
    s = m.sample()
    assert (s.rss_bytes, s.cpu_seconds, s.processes) == (7 * MiB, 0.0, 0)
    assert m.peak_rss == 7 * MiB and m.descendants() == []
    assert not L.psutil_available()


@posix_only
def test_runner_rss_watchdog_sees_a_grandchild_that_left_the_group(tmp_path):
    """The direct child stays small; its setsid grandchild grows past the limit. The old
    ``ps``-of-the-child watchdog missed this; the psutil tree watchdog kills both."""
    import psutil

    ready = tmp_path / "ready"
    r = run_subprocess([PY, "-c", TREE, str(ready), str(300 * MiB)], cwd=tmp_path,
                       limits=RunLimits(timeout_s=60, max_rss_bytes=150 * MiB))
    assert r.rss_exceeded and r.wall_time_s < 30
    assert r.peak_rss_bytes is not None and r.peak_rss_bytes > 150 * MiB
    # the escaped grandchild is gone too (killed by the tree kill)
    time.sleep(0.2)
    leftovers = [p for p in psutil.process_iter(["cmdline"])
                 if str(ready) in " ".join(p.info["cmdline"] or [])]
    assert all(p.status() == psutil.STATUS_ZOMBIE for p in leftovers if p.is_running()), leftovers


# --- CPU time of exited descendants (review B2) ----------------------------------------------
BURNERS = textwrap.dedent("""
    import subprocess, sys
    code = ("import time\\nt = time.process_time()\\n"
            "while time.process_time() - t < 0.3:\\n    pass\\n")
    for _ in range(int(sys.argv[1])):
        subprocess.run([sys.executable, "-c", code], check=True)
""")


def test_tree_monitor_keeps_the_cpu_time_of_descendants_that_exited():
    # a parent running 4 sequential children of 0.3 s CPU each: psutil reports no
    # children_user/children_system on macOS/Windows, so only the per-PID tracking keeps the
    # time of the children that have exited. Lower bound: each child loses at most what it
    # used after its last sample (one 0.05 s period here); 0.6 s of the 1.2 s is required
    m = None
    proc = subprocess.Popen([PY, "-c", BURNERS, "4"])
    try:
        m = L.TreeMonitor(proc.pid)
        while proc.poll() is None:
            m.sample()
            time.sleep(0.05)
        assert proc.returncode == 0
        s = m.sample()
        assert s.cpu_seconds >= 0.6, s
        assert s.cpu_seconds == m.cpu_max
    finally:
        proc.kill()


def test_tree_monitor_uses_the_roots_own_reaped_children_report():
    proc = subprocess.Popen([PY, "-c", "import time; time.sleep(30)"])
    try:
        m = L.TreeMonitor(proc.pid)
        assert m.sample().cpu_seconds < 5
        m.root_reaped_cpu = 7.5  # what the root reports from getrusage(RUSAGE_CHILDREN)
        assert m.sample().cpu_seconds >= 7.5
        m.root_reaped_cpu = 0.0
        assert m.sample().cpu_seconds >= 7.5  # never decreases
    finally:
        proc.kill()
        proc.wait()


# --- a reaped PID is never resolved again (review B4) -----------------------------------------
@posix_only
def test_monitor_kill_after_reap_spares_the_tree_of_a_reused_pid(tmp_path, monkeypatch):
    """The monitored process exits and is reaped; its PID then belongs to an unrelated
    process ``b`` with a child (simulated: ``psutil.Process(old pid)`` resolves to ``b``).
    Re-resolving the PID (``kill_tree(pid)``) would kill ``b``'s child; the monitor holds the
    original process, sees that it is gone, and kills nothing of ``b``'s."""
    import psutil

    a = subprocess.Popen([PY, "-c", "pass"])
    m = L.TreeMonitor(a.pid)
    a.wait()  # reaped: a.pid is free for reuse
    ready = tmp_path / "ready"
    b = subprocess.Popen([PY, "-c", TREE, str(ready), str(1 * MiB)])
    try:
        _wait_file(ready, b)
        b_child = psutil.Process(b.pid).children()[0]
        real = psutil.Process

        class Reused(real):  # psutil.Process(a.pid) now finds b
            def __init__(self, pid=None):
                super().__init__(b.pid if pid == a.pid else pid)

        monkeypatch.setattr(psutil, "Process", Reused)
        assert not m._root.is_running()  # identity check: not the process it held
        m.kill(include_root=False)
        m.kill()
        time.sleep(0.2)
        assert b_child.is_running() and b.poll() is None
        assert m.descendants() == [] and m.sample().processes == 0
        # what re-resolving the PID does, which the engine no longer does after a reap
        L.kill_tree(a.pid, include_root=False)
        end = time.monotonic() + 10
        while time.monotonic() < end:  # killed: a zombie of b (b never waits) or gone
            try:
                if b_child.status() == psutil.STATUS_ZOMBIE:
                    break
            except psutil.NoSuchProcess:
                break
            time.sleep(0.02)
        else:
            pytest.fail("b's child was not killed")
    finally:
        monkeypatch.undo()
        L.kill_tree(b.pid)
        b.wait()
