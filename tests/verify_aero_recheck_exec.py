"""Re-check of fixes D2 (stdin fed from a thread) and D8 (process-group cleanup) with real
subprocesses (POSIX). Independent of tests/verify_aero_framework.py and the implementer's tests.

Expectations and tolerances (written before running):
* 8 MiB stdin to a child that never reads (sleep 30), timeout 1 s, grace 0.5 s → timed_out,
  returns within 1 + 0.5 + 1.5 s (poll interval 0.05 s, ps/kill latency, CI noise).
* Same with cancel at 0.3 s → cancelled, returns < 3 s.
* A grandchild in the child's process group is gone ≤ 1 s after return on every exit path:
  normal exit, timeout (grandchild ignores SIGTERM → needs the SIGKILL), cancel.
* Processes outside the group are untouched: an unrelated process started by this test in its
  own session, and a grandchild that left the group with setsid (documented limitation).
  The test kills those itself afterwards (it started them).
* The stdin feeder thread ends ≤ 1.5 s after return; 3 MiB are delivered byte-exact to a
  reading child.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX process groups")

PY = sys.executable
BIG = "y" * (8 << 20)


def _state(pid: int) -> str | None:
    """ps STAT of pid, or None if no such process. Zombies ('Z') count as dead."""
    r = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True)
    s = r.stdout.strip()
    return s or None


def _alive(pid: int) -> bool:
    s = _state(pid)
    return s is not None and not s.startswith("Z")


def _gone_within(pid: int, seconds: float) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if not _alive(pid):
            return True
        time.sleep(0.05)
    return not _alive(pid)


def _kill_own(pid: int) -> None:
    try:
        os.kill(pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def _spawn_gc_script(pidfile: Path, *, ignore_term: bool, leader_sleeps: float,
                     setsid: bool = False) -> str:
    """Leader starts a grandchild (sleep 60, optionally ignoring SIGTERM / in a new session),
    writes its pid, then sleeps ``leader_sleeps`` and exits 0."""
    gc = ("import os, signal, time\n"
          + ("signal.signal(signal.SIGTERM, signal.SIG_IGN)\n" if ignore_term else "")
          + ("os.setsid()\n" if setsid else "")
          + "time.sleep(60)\n")
    return (
        "import subprocess, sys, time, pathlib\n"
        f"p = subprocess.Popen([sys.executable, '-c', {gc!r}])\n"
        f"pathlib.Path({str(pidfile)!r}).write_text(str(p.pid))\n"
        "time.sleep(0.3)\n"  # let the grandchild install its handler / setsid
        f"time.sleep({leader_sleeps})\n"
    )


def _run(*a, **kw):
    from aeroforge.solvers.execution import run_subprocess

    return run_subprocess(*a, **kw)


def test_timeout_enforced_while_stdin_blocked(tmp_path: Path):
    from aeroforge.solvers.execution import RunLimits

    t0 = time.monotonic()
    r = _run(["sleep", "30"], cwd=tmp_path, stdin_text=BIG, kill_grace_s=0.5,
             limits=RunLimits(timeout_s=1.0))
    dt = time.monotonic() - t0
    assert r.timed_out and not r.cancelled
    assert dt < 3.0, dt


def test_cancel_enforced_while_stdin_blocked(tmp_path: Path):
    from aeroforge.solvers.execution import CancelToken, RunLimits

    tok = CancelToken()
    threading.Timer(0.3, tok.cancel).start()
    t0 = time.monotonic()
    r = _run(["sleep", "30"], cwd=tmp_path, stdin_text=BIG, cancel=tok, kill_grace_s=0.5,
             limits=RunLimits(timeout_s=None))
    assert r.cancelled and time.monotonic() - t0 < 3.0


def test_feeder_thread_ends_after_kill(tmp_path: Path):
    from aeroforge.solvers.execution import RunLimits

    before = {t.ident for t in threading.enumerate()}
    _run(["sleep", "30"], cwd=tmp_path, stdin_text=BIG, kill_grace_s=0.5,
         limits=RunLimits(timeout_s=0.5))
    end = time.monotonic() + 1.5
    while time.monotonic() < end:
        left = [t for t in threading.enumerate()
                if t.ident not in before and t.name.startswith("stdin-")]
        if not left:
            break
        time.sleep(0.05)
    assert not left


def test_child_closing_stdin_early_does_not_hang(tmp_path: Path):
    """Child closes stdin without reading and keeps running 0.5 s: the feeder gets EPIPE and
    the run ends normally."""
    r = _run([PY, "-c", "import os, time; os.close(0); time.sleep(0.5)"], cwd=tmp_path,
             stdin_text=BIG)
    assert r.returncode == 0 and not r.timed_out


def test_stdin_delivered_byte_exact(tmp_path: Path):
    import hashlib

    payload = "".join(f"{i:07d}\n" for i in range(3 << 17))  # 3 MiB
    code = ("import sys, hashlib; d = sys.stdin.buffer.read(); "
            "print(len(d), hashlib.sha256(d).hexdigest())")
    r = _run([PY, "-c", code], cwd=tmp_path, stdin_text=payload)
    n, h = r.stdout.split()
    assert int(n) == len(payload) and h == hashlib.sha256(payload.encode()).hexdigest()


@pytest.mark.parametrize("path", ["normal_exit", "timeout", "cancel"])
def test_grandchild_killed_on_every_exit_path(tmp_path: Path, path: str):
    from aeroforge.solvers.execution import CancelToken, RunLimits

    pidfile = tmp_path / "gc.pid"
    tok = CancelToken()
    if path == "normal_exit":
        code, lim = _spawn_gc_script(pidfile, ignore_term=True, leader_sleeps=0.0), RunLimits(
            timeout_s=20)
    elif path == "timeout":
        code, lim = _spawn_gc_script(pidfile, ignore_term=True, leader_sleeps=30), RunLimits(
            timeout_s=1.5)
    else:
        code, lim = _spawn_gc_script(pidfile, ignore_term=True, leader_sleeps=30), RunLimits(
            timeout_s=None)
        threading.Timer(1.5, tok.cancel).start()
    t0 = time.monotonic()
    r = _run([PY, "-c", code], cwd=tmp_path, limits=lim, cancel=tok, kill_grace_s=0.5)
    gc = int(pidfile.read_text())
    try:
        assert time.monotonic() - t0 < 5.0
        assert {"normal_exit": r.returncode == 0, "timeout": r.timed_out,
                "cancel": r.cancelled}[path]
        assert _gone_within(gc, 1.0), f"grandchild {gc} survived ({_state(gc)})"
    finally:
        _kill_own(gc)


def test_processes_outside_the_group_are_not_killed(tmp_path: Path):
    from aeroforge.solvers.execution import RunLimits

    bystander = subprocess.Popen(["sleep", "30"], start_new_session=True)
    pidfile = tmp_path / "gc.pid"
    code = _spawn_gc_script(pidfile, ignore_term=False, leader_sleeps=30, setsid=True)
    gc = None
    try:
        r = _run([PY, "-c", code], cwd=tmp_path, limits=RunLimits(timeout_s=1.5),
                 kill_grace_s=0.5)
        gc = int(pidfile.read_text())
        assert r.timed_out
        time.sleep(0.3)
        assert bystander.poll() is None, "unrelated process was killed"
        # documented limitation: a grandchild that called setsid has left the group
        assert _alive(gc)
    finally:
        bystander.kill()
        bystander.wait()
        if gc is not None:
            _kill_own(gc)


def test_leader_not_reaped_before_group_kill(tmp_path: Path, monkeypatch):
    """The pgid-reuse argument requires the leader to stay an unreaped zombie until the group
    has been SIGKILLed. Instrument os.killpg and os.waitid: at the final group SIGKILL the
    leader must still be waitable (WNOWAIT returns it)."""
    import aeroforge.solvers.execution as ex
    from aeroforge.solvers.execution import RunLimits

    seen: list[tuple[int, bool]] = []
    real_killpg = os.killpg

    def spy(pgid, sig):
        if sig == signal.SIGKILL:
            try:
                st = os.waitid(os.P_PID, pgid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
                waitable = True if st is not None else _alive(pgid)
            except ChildProcessError:
                waitable = False  # already reaped: pid may have been recycled
            seen.append((pgid, waitable))
        return real_killpg(pgid, sig)

    monkeypatch.setattr(ex.os, "killpg", spy)
    _run([PY, "-c", "pass"], cwd=tmp_path, limits=RunLimits(timeout_s=5))
    assert seen and all(w for _, w in seen), seen
