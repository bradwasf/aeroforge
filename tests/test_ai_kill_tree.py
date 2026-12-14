"""AgentProcess.kill_tree returns only once the agent's whole process tree has exited (#251).

On Windows ``taskkill /T /F`` (``TerminateProcess``) only starts each process's termination,
and an agent CLI started through a launcher (``opencode.exe`` -> ``python.exe`` -> the
interpreter, as the fakes are) is the launcher's grandchild. kill_tree used to wait for the
launcher alone, so a turn could end with the CLI itself still running (Windows arm64 run
49399301818).

The tests check the property directly, with no sleep. When kill_tree returns, every process
it saw before the kill has exited. If one has not, the message names it and its state.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from pathlib import Path

import pytest
from _fake_exe import write_fake

import aeroforge.ai.procs as procs_mod
from aeroforge.ai.procs import AgentProcess
from aeroforge.portable.procs import process_alive


def _tree_agent(tmp_path: Path) -> tuple[AgentProcess, list[int]]:
    """An agent started the way the assistant starts a CLI (a fake program: the launcher
    chain on Windows), which starts a grandchild that sleeps. Returns the agent and the PIDs
    of the agent's interpreter and of its child (both descendants of the started process on
    Windows; the interpreter is the started process itself elsewhere)."""
    marker = tmp_path / "tree.json"
    src = ("import json, os, subprocess, sys, time\n"
           "c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(300)'])\n"
           f"open({str(marker)!r} + '.part', 'w').write(json.dumps([os.getpid(), c.pid]))\n"
           f"os.replace({str(marker)!r} + '.part', {str(marker)!r})\n"
           "time.sleep(300)\n")
    exe = write_fake(tmp_path / "bin" / "treeagent", src)
    p = AgentProcess([str(exe)], env=dict(os.environ), cwd=str(tmp_path), stdin=False)
    end = time.monotonic() + 60
    while not marker.exists():
        assert time.monotonic() < end, "the fake agent did not start its child"
        assert p.proc.poll() is None, p.stderr_tail
        time.sleep(0.05)
    pids = json.loads(marker.read_text())
    return p, pids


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


def _cleanup(pids: list[int]) -> None:
    import psutil

    for pid in pids:
        try:
            psutil.Process(pid).kill()
        except psutil.Error:
            pass


def test_kill_tree_returns_once_the_whole_tree_has_exited(tmp_path):
    p, pids = _tree_agent(tmp_path)
    try:
        p.kill_tree()
        assert p.killed and p.proc.poll() is not None
        assert _still_running(pids) == [], "kill_tree returned with these still running"
    finally:
        _cleanup(pids)


def test_windows_kill_waits_for_descendants_the_terminate_did_not_reach(tmp_path, monkeypatch):
    """The Windows path, run on every platform: a stand-in for ``taskkill`` that ends only
    the started process. That is what the agent's descendants see when their termination
    has not completed (or ``/T`` no longer finds them). kill_tree must still return with
    them gone. Waiting only for the started process, as before, leaves the grandchild
    running here every time."""
    import psutil

    ended: list[int] = []

    def leader_only(pid: int) -> None:
        ended.append(pid)
        psutil.Process(pid).kill()

    monkeypatch.setattr(procs_mod, "_taskkill", leader_only)
    p, pids = _tree_agent(tmp_path)
    try:
        tree = procs_mod._windows_descendants(p.pid)
        assert {pr.pid for pr in tree} >= set(pids) - {p.pid}
        with p._kill_lock:
            p._killed = True
            p._kill_tree_windows(2.0)
        assert ended == [p.pid]
        assert p.proc.poll() is not None
        assert _still_running(pids) == [], "the Windows kill returned with these still running"
    finally:
        _cleanup(pids)


def test_concurrent_kill_tree_calls_do_not_return_early(tmp_path, monkeypatch):
    """The turn's watchdog and its cleanup both call kill_tree. The second call must not
    return while the first is still waiting for the tree it saw."""
    p, pids = _tree_agent(tmp_path)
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
        t = threading.Thread(target=p.kill_tree)
        t.start()
        assert first_inside.wait(30)
        p.kill_tree()  # the second call
        assert calls[:2] == ["first", "first done"], calls
        assert _still_running(pids) == []
        t.join(30)
    finally:
        _cleanup(pids)


@pytest.mark.skipif(sys.platform != "win32", reason="the launcher chain exists on Windows only")
def test_the_fake_agent_is_a_descendant_not_the_started_process_on_windows(tmp_path):
    """Why the leader-only wait was not enough: the interpreter the fake CLI runs in (whose
    PID the fakes log) is not the process the assistant started."""
    p, pids = _tree_agent(tmp_path)
    try:
        assert pids[0] != p.pid
        assert pids[0] in {pr.pid for pr in procs_mod._windows_descendants(p.pid)}
    finally:
        p.kill_tree()
        _cleanup(pids)
