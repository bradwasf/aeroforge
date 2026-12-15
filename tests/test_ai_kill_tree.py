"""AgentProcess.kill_tree returns only once the agent's whole process tree has exited (#251).

On Windows ``taskkill /T /F`` (``TerminateProcess``) only starts each process's termination,
and an agent CLI started through a launcher (``opencode.exe`` -> ``python.exe`` -> the
interpreter, as the fakes are) is the launcher's grandchild. kill_tree used to wait for the
launcher alone, so a turn could end with the CLI itself still running (Windows arm64 run
49399301818).

The Windows job must cover even the first child a launcher creates, including
after the intermediate launcher exits. No process is selected by parent PID.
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
    return [describe_process(pid) for pid in pids if alive(pid)]


@pytest.mark.parametrize("fail_at", [1, 2])
def test_failed_reader_start_cleans_up_unregistered_agent(tmp_path, monkeypatch, fail_at):
    real_start = threading.Thread.start
    launched = []
    real_popen = subprocess.Popen

    def capture(*args, **kwargs):
        proc = real_popen(*args, **kwargs)
        launched.append(proc)
        return proc

    count = 0

    def start(thread):
        nonlocal count
        count += 1
        if count == fail_at:
            raise RuntimeError("reader start failed")
        return real_start(thread)

    monkeypatch.setattr(threading.Thread, "start", start)
    monkeypatch.setattr(subprocess, "Popen", capture)
    try:
        with pytest.raises(RuntimeError, match="reader start failed"):
            AgentProcess([sys.executable, "-c", "import time; time.sleep(60)"],
                         env=dict(os.environ), cwd=str(tmp_path))
        proc = launched[0]
        assert proc.poll() is not None
        assert all(stream.closed for stream in (proc.stdin, proc.stdout, proc.stderr))
    finally:
        for proc in launched:
            if proc.poll() is None:
                proc.kill()
                proc.wait(10)


def test_kill_tree_returns_once_the_whole_tree_has_exited(tmp_path):
    t = _tree_agent(tmp_path)
    try:
        t.p.kill_tree()
        assert t.p.killed and t.p.proc.poll() is not None
        assert _still_running(t.pids) == [], "kill_tree returned with these still running"
    finally:
        t.cleanup()


@pytest.mark.parametrize("failure", [None, "spawn", "assign", "resume"])
def test_windows_launch_is_suspended_until_owned(monkeypatch, failure):
    from unittest.mock import Mock

    import psutil

    events = []
    job, proc = Mock(), Mock()
    proc.pid = 42

    def step(name):
        events.append(name)
        if failure == name:
            raise OSError(name)

    def spawn(argv, *, creationflags):
        assert creationflags & 4  # CREATE_SUSPENDED
        step("spawn")
        return proc

    job.assign.side_effect = lambda p: step("assign")
    handle = Mock()
    handle.resume.side_effect = lambda: step("resume")
    monkeypatch.setattr(procs_mod, "WinJob", lambda: job)
    monkeypatch.setattr(procs_mod.subprocess, "Popen", spawn)
    monkeypatch.setattr(psutil, "Process", lambda pid: handle)
    stages = ["spawn", "assign", "resume"]
    if failure:
        with pytest.raises(OSError, match=failure):
            procs_mod._start_windows_agent(["fake"])
        assert events == stages[:stages.index(failure) + 1]
        job.close.assert_called_once()
        if failure != "spawn":
            proc.kill.assert_called_once()
            proc.wait.assert_called_once()
    else:
        assert procs_mod._start_windows_agent(["fake"]) == (proc, job)
        job.assign.assert_called_once_with(proc)
        assert events == stages
        proc.kill.assert_not_called()


def test_windows_cancel_uses_owned_handles_and_reports_incomplete_exit(monkeypatch, caplog):
    from unittest.mock import Mock

    # No taskkill or PID lookup, even if the job cannot report its member count.
    import psutil

    def forbidden(*args, **kwargs):
        pytest.fail("cancellation looked up a PID or ran a subprocess")

    monkeypatch.setattr(psutil, "Process", forbidden)
    monkeypatch.setattr(procs_mod.subprocess, "run", forbidden)
    agent = Mock(pid=42)
    job = agent._job
    job.active_processes.return_value = None
    agent.proc.poll.return_value = None
    agent.wait.return_value = None
    with caplog.at_level("WARNING", logger="aeroforge.ai"):
        AgentProcess._kill_tree_windows(agent, 0.0)
    job.terminate.assert_called_once()
    job.close.assert_called_once()
    agent.proc.kill.assert_called_once()
    assert agent._job is None
    assert "did not confirm exit" in caplog.text and "still running" in caplog.text


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Job Object")
def test_windows_job_retains_child_after_launcher_chain_exits(tmp_path):
    # The fake CLI interpreter exits immediately, as does its launcher. Its
    # child has no live parent through which a PID tree walk could find it.
    t = _tree_agent(tmp_path, then_exit=True)
    try:
        t.p.proc.wait(60)
        assert alive(t.pids[1])
        assert t.p._job.active_processes() >= 1
        t.p.kill_tree()
        assert _still_running(t.pids) == []
    finally:
        t.p.kill_tree()
        t.cleanup()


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
        assert t.p._job.active_processes() >= 3  # launcher, interpreter and child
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
