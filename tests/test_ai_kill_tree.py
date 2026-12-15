"""AgentProcess.kill_tree returns only once the agent's whole process tree has exited (#251).

On Windows ``taskkill /T /F`` (``TerminateProcess``) only starts each process's termination,
and an agent CLI started through a launcher (``opencode.exe`` -> ``python.exe`` -> the
interpreter, as the fakes are) is the launcher's grandchild. kill_tree used to wait for the
launcher alone, so a turn could end with the CLI itself still running (Windows arm64 run
49399301818).

The tests check the property directly, with no sleep. When kill_tree returns, every process
it saw before the kill has exited. If one has not, the message names it and its state. The
Windows kill also never ends a process outside the agent's tree that names a reused PID as
its parent, and still ends the orphans of an agent that has already exited.
"""

from __future__ import annotations

import contextlib
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from _fake_exe import write_fake
from ai_fakes import alive, describe_process, wait_gone

import aeroforge.ai.procs as procs_mod
from aeroforge.ai.procs import AgentProcess
from aeroforge.portable.procs import process_alive


class Tree:
    """A fake agent started the way the assistant starts a CLI (the launcher chain on
    Windows), with the psutil handles of its processes taken while they were alive, so the
    cleanup kills those processes and never a later holder of their PIDs."""

    def __init__(self, p: AgentProcess, pids: list[int], handles: list) -> None:
        self.p, self.pids, self.handles = p, pids, handles

    def cleanup(self) -> None:
        import psutil

        for h in self.handles:
            try:
                h.kill()
            except psutil.Error:
                pass


def _tree_agent(tmp_path: Path, *, trigger: Path | None = None,
                then_exit: bool = False) -> Tree:
    """An agent whose interpreter starts a child that sleeps. With ``trigger`` it starts the
    child only once that file exists; with ``then_exit`` it exits after starting it (the
    child is left as an orphan). ``pids`` are the agent's interpreter and its child (both
    descendants of the started process on Windows; the interpreter is the started process
    itself elsewhere)."""
    import psutil

    marker = tmp_path / "tree.json"
    wait = (f"while not os.path.exists({str(trigger)!r}):\n    time.sleep(0.02)\n"
            if trigger else "")
    src = ("import json, os, subprocess, sys, time\n" + wait +
           "c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(300)'])\n"
           f"open({str(marker)!r} + '.part', 'w').write(json.dumps([os.getpid(), c.pid]))\n"
           f"os.replace({str(marker)!r} + '.part', {str(marker)!r})\n"
           + ("sys.exit(0)\n" if then_exit else "time.sleep(300)\n"))
    exe = write_fake(tmp_path / "bin" / "treeagent", src)
    p = AgentProcess([str(exe)], env=dict(os.environ), cwd=str(tmp_path), stdin=False)
    handles = []
    with contextlib.suppress(psutil.Error):
        handles.append(psutil.Process(p.pid))
    if trigger is not None:
        return Tree(p, [], handles)
    return _await_child(Tree(p, [], handles), marker, then_exit)


def _await_child(t: Tree, marker: Path, then_exit: bool = False) -> Tree:
    import psutil

    end = time.monotonic() + 60
    while not marker.exists():
        assert time.monotonic() < end, "the fake agent did not start its child"
        assert then_exit or t.p.proc.poll() is None, t.p.stderr_tail
        time.sleep(0.05)
    t.pids = json.loads(marker.read_text())
    for pid in t.pids:
        with contextlib.suppress(psutil.Error):
            t.handles.append(psutil.Process(pid))
    return t


def _still_running(pids: list[int]) -> list[str]:
    import psutil

    out = []
    for pid in pids:
        if process_alive(pid):
            try:
                pr = psutil.Process(pid)
                out.append(f"{pid} ({pr.name()}, {pr.status()})")
            except psutil.Error as e:
                out.append(f"{pid} ({type(e).__name__})")
    return out


def _leader_only(monkeypatch) -> list[int]:
    """Replace ``taskkill /T /F`` with a stand-in that ends only the started process: what
    the agent's descendants see when their termination has not completed, or when ``/T`` no
    longer finds them."""
    import psutil

    ended: list[int] = []

    def leader_only(pid: int) -> None:
        ended.append(pid)
        with contextlib.suppress(psutil.Error):
            psutil.Process(pid).kill()

    monkeypatch.setattr(procs_mod, "_taskkill", leader_only)
    return ended


def _windows_kill(p: AgentProcess, grace: float = 2.0) -> None:
    with p._kill_lock:
        p._killed = True
        p._kill_tree_windows(grace)


def test_kill_tree_returns_once_the_whole_tree_has_exited(tmp_path):
    t = _tree_agent(tmp_path)
    try:
        t.p.kill_tree()
        assert t.p.killed and t.p.proc.poll() is not None
        assert _still_running(t.pids) == [], "kill_tree returned with these still running"
    finally:
        t.cleanup()


def test_windows_kill_waits_for_descendants_the_terminate_did_not_reach(tmp_path, monkeypatch):
    """The Windows path, run on every platform. kill_tree must return with the descendants
    gone even when the terminate reached only the started process. Waiting only for the
    started process, as before, leaves the grandchild running here every time."""
    ended = _leader_only(monkeypatch)
    t = _tree_agent(tmp_path)
    try:
        tree = procs_mod._descendants_of(t.p.pid, t.p._created)
        assert {pr.pid for pr in tree} >= set(t.pids) - {t.p.pid}
        _windows_kill(t.p)
        assert ended == [t.p.pid]
        assert t.p.proc.poll() is not None
        assert _still_running(t.pids) == [], "the Windows kill returned with these running"
    finally:
        t.cleanup()


def test_windows_kill_never_follows_a_link_to_a_reused_pid(tmp_path, monkeypatch):
    """Windows keeps an orphan's parent PID. An unrelated process U whose parent exited names
    that PID as its parent; if a process D of the agent's tree later gets that PID, U looks
    like D's child. U is older than D, so it is not D's child, and it must not be killed.
    (psutil's ``children(recursive=True)`` compares U only with the agent, which U is younger
    than, and so took it.) Simulated on every platform by rewriting the parent map psutil
    reads."""
    import psutil

    trigger = tmp_path / "go"
    t = _tree_agent(tmp_path, trigger=trigger)  # the agent starts first
    unrelated = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(300)"])
    try:
        time.sleep(0.05)  # creation times are compared, so U must be older than D
        trigger.touch()
        _await_child(t, tmp_path / "tree.json")  # D: the agent's child, younger than U
        d = t.pids[1]
        assert psutil.Process(unrelated.pid).create_time() < psutil.Process(d).create_time()
        real = psutil._ppid_map

        def relinked():
            m = dict(real())
            m[unrelated.pid] = d  # U names D's PID as its parent
            return m

        monkeypatch.setattr(psutil, "_ppid_map", relinked)
        tree = {pr.pid for pr in procs_mod._descendants_of(t.p.pid, t.p._created)}
        assert d in tree and unrelated.pid not in tree, tree
        _leader_only(monkeypatch)
        _windows_kill(t.p)
        assert unrelated.poll() is None, "an unrelated process was killed"
        assert _still_running(t.pids) == []
    finally:
        unrelated.kill()
        unrelated.wait(60)
        t.cleanup()


def test_windows_kill_ends_the_orphans_of_an_agent_that_already_exited(tmp_path, monkeypatch):
    """An agent that exited leaves its child running. On Windows the child still names the
    agent as its parent, and the agent's PID cannot be reused while Popen holds its handle, so
    kill_tree still finds and ends it. Simulated on every platform (POSIX re-parents an
    orphan; on Windows the fake's orphan names the launcher's child) by rewriting the parent
    map psutil reads, so the orphan names the started process, as a native CLI's would."""
    import psutil

    t = _tree_agent(tmp_path, then_exit=True)
    try:
        t.p.proc.wait(60)  # the agent has exited
        orphan = t.pids[1]
        real = psutil._ppid_map

        def as_windows():
            m = dict(real())
            m[orphan] = t.p.pid  # the orphan still names the exited agent as its parent
            return m

        monkeypatch.setattr(psutil, "_ppid_map", as_windows)
        _leader_only(monkeypatch)
        assert process_alive(orphan)
        _windows_kill(t.p)
        assert _still_running([orphan]) == [], "the exited agent's orphan is still running"
    finally:
        t.cleanup()


def test_the_wait_never_raises_and_reports_what_is_left(monkeypatch, caplog):
    """kill_tree runs in a turn's cleanup and its watchdog: ``psutil.wait_procs`` raising
    (AccessDenied from OpenProcess on Windows) must not escape, and a process still running
    after the wait is logged with its PID, name and status."""
    import psutil

    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(300)"])
    try:
        h = psutil.Process(p.pid)

        def denied(*_a, **_k):
            raise psutil.AccessDenied(p.pid)

        monkeypatch.setattr(psutil, "wait_procs", denied)
        monkeypatch.setattr(psutil.Process, "kill", lambda self: None)  # it survives
        with caplog.at_level("WARNING", logger="aeroforge.ai"):
            procs_mod._end_and_wait([h], 0.1)
        msgs = [r.getMessage() for r in caplog.records]
        assert any(str(p.pid) in m and "still running" in m for m in msgs), msgs
    finally:
        p.kill()
        p.wait(60)


def test_concurrent_kill_tree_calls_do_not_return_early(tmp_path, monkeypatch):
    """The turn's watchdog and its cleanup both call kill_tree. The second call must not
    return while the first is still waiting for the tree it saw."""
    t = _tree_agent(tmp_path)
    first_inside = threading.Event()
    real = AgentProcess._kill_tree
    calls: list[str] = []

    def slow_first(self: AgentProcess, grace: float) -> None:
        if not calls:
            calls.append("first")
            first_inside.set()
            time.sleep(0.5)  # the first call is still waiting for its tree here
            real(self, grace)
            calls.append("first done")
        else:
            calls.append("second")
            real(self, grace)

    monkeypatch.setattr(AgentProcess, "_kill_tree", slow_first)
    try:
        th = threading.Thread(target=t.p.kill_tree)
        th.start()
        assert first_inside.wait(30)
        t.p.kill_tree()  # the second call
        assert calls[:2] == ["first", "first done"], calls
        assert _still_running(t.pids) == []
        th.join(30)
    finally:
        t.cleanup()


@pytest.mark.skipif(sys.platform != "win32", reason="the launcher chain exists on Windows only")
def test_the_fake_agent_is_a_descendant_not_the_started_process_on_windows(tmp_path):
    """Why the leader-only wait was not enough: the interpreter the fake CLI runs in (whose
    PID the fakes log) is not the process the assistant started."""
    t = _tree_agent(tmp_path)
    try:
        assert t.pids[0] != t.p.pid
        assert t.pids[0] in {pr.pid for pr in procs_mod._descendants_of(t.p.pid, t.p._created)}
    finally:
        t.p.kill_tree()
        t.cleanup()


def test_an_exited_process_whose_pid_is_still_held_is_not_alive(record_property):
    """#257: an agent test saw a CLI's PID "alive" after the turn ended. A process that has
    exited can still be listed: on Windows while a handle to it is open (``Popen`` keeps
    one after ``wait()``), on POSIX as a zombie until it is reaped. ``alive`` must say it
    is not running. Whether psutil still lists such a PID, and what the old check
    (``psutil.Process(pid).status() != STATUS_ZOMBIE``) said, are recorded in the JUnit
    report."""
    import psutil

    p = subprocess.Popen([sys.executable, "-c", "pass"])
    try:
        if os.name == "nt":
            p.wait(60)  # exited; p still holds its handle
        else:  # exited, not reaped: a zombie
            end = time.monotonic() + 60
            while psutil.Process(p.pid).status() != psutil.STATUS_ZOMBIE:
                assert time.monotonic() < end
                time.sleep(0.02)
        listed = psutil.pid_exists(p.pid)
        try:
            old = psutil.Process(p.pid).status() != psutil.STATUS_ZOMBIE
        except psutil.NoSuchProcess:
            old = False
        record_property("psutil_lists_the_exited_pid", listed)
        record_property("old_alive_check_said_running", old)
        assert not alive(p.pid), describe_process(p.pid)
        assert wait_gone([p.pid], timeout=0) == []
        assert describe_process(p.pid).endswith(("gone", "PID still listed"))
    finally:
        p.wait(60)


def test_wait_gone_reports_what_still_runs():
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        left = wait_gone([p.pid], timeout=0.2)
        assert len(left) == 1 and left[0].startswith(f"{p.pid}: running"), left
        assert alive(p.pid)
    finally:
        p.kill()
        p.wait(60)
