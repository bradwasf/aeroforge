"""Checks of the execution layer (docs/modules/execution.md) and of the solver
subprocess runner (docs/modules/solvers.md, "Execution"): portable locks between real
processes, process-tree sampling and killing, per-node limits with no process left behind,
the limit arithmetic, and the runner's timeout / exit / stdin / cancel / rlimit behaviour.
Process liveness is read from the OS through psutil, never from the code under test.

POSIX only: the Windows paths (msvcrt locks, Job Objects) run only on Windows, see
tests/test_windows_only.py.
"""

from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path

import _verify_ge_nodes as V
import psutil
import pytest

from aeroforge.graph import AnalysisGraph, Engine, MemoryStore, NodeLimits, NodeSpec
from aeroforge.model.canonical import exact_json
from aeroforge.portable.limits import TreeMonitor

pytestmark = pytest.mark.skipif(os.name != "posix", reason="POSIX process semantics")

TESTS = Path(__file__).resolve().parent
PY = sys.executable
MiB = 2**20


def _alive(pid: int) -> bool:
    try:
        p = psutil.Process(pid)
        return p.is_running() and p.status() != psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return False


def _gone(pids, seconds: float) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if not any(_alive(p) for p in pids):
            return True
        time.sleep(0.05)
    return not any(_alive(p) for p in pids)


def _pid(path: Path, seconds: float = 30) -> int:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            t = path.read_text().strip()
            if t:
                return int(t)
        except OSError:
            pass
        time.sleep(0.01)
    raise AssertionError(f"no pid in {path}")


def _engine(specs, **kw):
    kw.setdefault("model_loader", None)
    return Engine(AnalysisGraph(specs), MemoryStore(), **kw)


# --- portable locks between processes ------------------------------------------------------
LOCKER = textwrap.dedent("""
    import os, sys, time
    from aeroforge.portable.locks import lock, unlock
    path, log, n = sys.argv[1], sys.argv[2], int(sys.argv[3])
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    for i in range(n):
        lock(fd)
        with open(log, "a") as f:
            f.write(f"enter {os.getpid()}\\n"); f.flush()
            time.sleep(0.001)
            f.write(f"exit {os.getpid()}\\n"); f.flush()
        unlock(fd)
""")


def test_e1a_lock_gives_mutual_exclusion_between_processes(tmp_path):
    lockf, log = tmp_path / "l", tmp_path / "log"
    procs = [subprocess.Popen([PY, "-c", LOCKER, str(lockf), str(log), "50"]) for _ in range(4)]
    assert all(p.wait(120) == 0 for p in procs)
    lines = log.read_text().splitlines()
    assert len(lines) == 4 * 50 * 2
    for a, b in zip(lines[::2], lines[1::2], strict=True):  # strictly alternating, same pid
        assert a.startswith("enter ") and b == "exit " + a.split()[1], (a, b)


HOLDER = textwrap.dedent("""
    import os, sys, time
    from aeroforge.portable.locks import try_lock
    fd = os.open(sys.argv[1], os.O_RDWR | os.O_CREAT, 0o600)
    assert try_lock(fd)
    print("held", flush=True)
    time.sleep(600)
""")


def test_e1bc_try_lock_sees_a_holder_and_the_lock_frees_when_it_is_killed(tmp_path):
    from aeroforge.portable.locks import try_lock, unlock

    lockf = tmp_path / "l"
    p = subprocess.Popen([PY, "-c", HOLDER, str(lockf)], stdout=subprocess.PIPE, text=True)
    try:
        assert p.stdout.readline().strip() == "held"
        fd = os.open(lockf, os.O_RDWR)
        try:
            assert try_lock(fd) is False
            p.send_signal(signal.SIGKILL)
            p.wait(30)
            end = time.monotonic() + 5
            while not try_lock(fd):
                assert time.monotonic() < end
                time.sleep(0.01)
            unlock(fd)
        finally:
            os.close(fd)
    finally:
        p.kill()
        p.wait()


# --- TreeMonitor ----------------------------------------------------------------------------
CHURN = textwrap.dedent("""
    import subprocess, sys, time
    for _ in range(int(sys.argv[1])):
        subprocess.run([sys.executable, "-c", "import time\\nt=time.process_time()\\n"
                        "while time.process_time()-t<0.05: pass"])
    time.sleep(60)
""")


def test_e2_tree_cpu_never_decreases_rss_counts_a_session_grandchild_and_kill_clears(tmp_path):
    p = subprocess.Popen([PY, "-c", CHURN, "20"])
    holder = None
    try:
        mon = TreeMonitor(p.pid)
        last = 0.0
        for _ in range(40):
            s = mon.sample()
            assert s.cpu_seconds >= last
            last = s.cpu_seconds
            time.sleep(0.05)
        mon.kill()
        assert _gone([p.pid], 3)
    finally:
        p.kill()
        p.wait()
    pid_file = tmp_path / "gc"
    parent = subprocess.Popen([PY, "-c", textwrap.dedent(f"""
        import sys; sys.path.insert(0, {str(TESTS)!r})
        import _verify_ge_nodes as V, time
        V.start_holder({str(pid_file)!r}, 200, 60, True)
        time.sleep(60)
    """)])
    try:
        holder = _pid(pid_file)
        mon = TreeMonitor(parent.pid)
        end = time.monotonic() + 30
        rss = 0
        while time.monotonic() < end:
            rss = mon.sample().rss_bytes
            if rss >= 200 * MiB:
                break
            time.sleep(0.05)
        assert rss >= 200 * MiB, rss
        mon.kill()
        assert _gone([parent.pid, holder], 3)
    finally:
        parent.kill()
        parent.wait()
        if holder and _alive(holder):
            os.kill(holder, signal.SIGKILL)


# --- per-node limits ----------------------------------------------------------------------
def test_e3_cpu_limit_fails_the_node_typed_and_leaves_no_process(tmp_path):
    events = []
    pid_file = tmp_path / "node.pid"
    eng = _engine([NodeSpec("b", V.Burner, settings={"seconds": 30, "pid_file": str(pid_file)},
                            limits=NodeLimits(cpu_seconds=0.5))], on_event=events.append)
    t0 = time.monotonic()
    rep = eng.run({})
    assert time.monotonic() - t0 < 30
    assert rep.outcomes["b"] == "failed"
    assert rep.records["b"].error.type == "ResourceLimitExceeded"
    ev = next(e for e in events if e.kind == "failed")
    lim = ev.detail["limit"]
    assert set(lim) == {"kind", "limit", "measured", "unit", "mechanism"}
    assert lim["kind"] == "cpu_time" and lim["limit"] == 0.5
    assert 0.5 < lim["measured"] < 3.0, lim
    assert eng.store.get(rep.records["b"].key) is None
    assert _gone([_pid(pid_file)], 3)


def test_e3_memory_limit_kills_a_grandchild_in_its_own_session(tmp_path):
    events = []
    pid_file = tmp_path / "gc.pid"
    eng = _engine([NodeSpec("s", V.Spawner, settings={"pid_file": str(pid_file), "mib": 600,
                                                      "hold_s": 60},
                            limits=NodeLimits(memory_bytes=300 * MiB))], on_event=events.append)
    rep = eng.run({})
    assert rep.outcomes["s"] == "failed"
    lim = next(e for e in events if e.kind == "failed").detail["limit"]
    assert lim["kind"] == "memory" and lim["measured"] > 300 * MiB, lim
    assert eng.store.get(rep.records["s"].key) is None
    assert _gone([_pid(pid_file), _pid(Path(str(pid_file) + ".node"))], 3)


def test_e3b_within_limits_same_key_and_outputs_and_the_isolation_is_noted():
    free = _engine([NodeSpec("f", V.FoldNode, settings={"n": 20, "every": 4})], base_seed=2)
    lim = _engine([NodeSpec("f", V.FoldNode, settings={"n": 20, "every": 4},
                            limits=NodeLimits(cpu_seconds=60.0, memory_bytes=2**31))], base_seed=2)
    a, b = free.run({}), lim.run({})
    assert b.outcomes["f"] == "executed"
    assert a.records["f"].key == b.records["f"].key
    assert exact_json(a.records["f"].outputs) == exact_json(b.records["f"].outputs)
    assert any("run in its own process" in w for w in b.records["f"].warnings)


# --- limit arithmetic -----------------------------------------------------------------------
@pytest.mark.parametrize(("default", "own", "allow", "want", "lowered"), [
    (None, (1.0, 100), False, (1.0, 100), ()),
    ((2.0, 200), (None, None), False, (2.0, 200), ()),
    ((2.0, 200), (1.0, 300), False, (1.0, 200), ("memory_bytes",)),
    ((2.0, 200), (3.0, 100), False, (2.0, 100), ("cpu_seconds",)),
    ((2.0, 200), (3.0, 300), False, (2.0, 200), ("cpu_seconds", "memory_bytes")),
    ((2.0, 200), (3.0, 300), True, (3.0, 300), ()),
    ((None, 200), (3.0, None), False, (3.0, 200), ()),
    ((2.0, None), (None, 300), False, (2.0, 300), ()),
])
def test_e4_a_node_limit_only_tightens_the_default(default, own, allow, want, lowered):
    d = None if default is None else NodeLimits(*default)
    eff, low = NodeLimits(*own).within(d, may_exceed=allow)
    assert (eff.cpu_seconds, eff.memory_bytes) == want
    assert set(low) == set(lowered)


@pytest.mark.parametrize("bad", [
    {"cpu_seconds": True}, {"cpu_seconds": False}, {"cpu_seconds": float("nan")}, {"cpu_seconds": float("inf")},
    {"cpu_seconds": 0}, {"cpu_seconds": -1.0}, {"cpu_seconds": "1"},
    {"memory_bytes": 1.0e9}, {"memory_bytes": True}, {"memory_bytes": 0}, {"memory_bytes": -5},
    {"memory_bytes": "100"},
])
def test_e4_invalid_limit_values_are_refused(bad):
    """execution.md: limits are numbers, never a bool (``cpu_seconds=True`` would otherwise
    mean 1 s, while ``memory_bytes`` refuses bools)."""
    with pytest.raises(ValueError):
        NodeLimits(**bad)


@pytest.mark.parametrize("bad", [0, -1.0, float("inf"), float("nan")])
def test_e4_invalid_timeouts_are_refused(bad):
    with pytest.raises(ValueError):
        NodeSpec("s", V.Sleeper, timeout_s=bad)
    with pytest.raises(ValueError):
        Engine(AnalysisGraph([NodeSpec("s", V.Sleeper)]), default_timeout_s=bad)


@pytest.mark.parametrize("bad", [True, 1.0e9, "100000000"])
def test_e4_the_memory_budget_must_be_an_integer(bad):
    with pytest.raises(ValueError):
        Engine(AnalysisGraph([NodeSpec("s", V.Sleeper)]), memory_budget_bytes=bad)


def test_e4_timeout_ceiling_and_memory_budget_cap_are_applied_and_noted():
    # timeout: the node's own 10 s above the 0.5 s default is lowered to it, and noted
    eng = _engine([NodeSpec("s", V.Sleeper, settings={"sleep_s": 2.0}, timeout_s=10.0)],
                  default_timeout_s=0.5)
    rep = eng.run({})
    assert rep.outcomes["s"] == "failed"
    assert any("lowered to the default 0.5" in w for w in rep.records["s"].warnings)
    # memory budget: 2 GiB // 4 workers = 512 MiB, below the node's own 1 GiB, even with
    # allow_limits_above_default (the cap is not lifted)
    eng = _engine([NodeSpec("f", V.FoldNode, settings={"n": 4, "every": 2},
                            limits=NodeLimits(memory_bytes=2**30))],
                  memory_budget_bytes=2**31, max_workers=4, allow_limits_above_default=True)
    events = []
    eng.on_event = events.append
    rep = eng.run({})
    assert rep.outcomes["f"] == "executed"
    started = next(e for e in events if e.kind == "started")
    assert started.detail["limits"]["memory_bytes"] == 2**31 // 4
    assert any("memory_bytes capped at 536870912" in w for w in rep.records["f"].warnings)


# --- no orphan processes --------------------------------------------------------------------
def test_e5a_cancel_kills_the_node_and_its_session_grandchild(tmp_path):
    pid_file = tmp_path / "gc.pid"
    eng = _engine([NodeSpec("s", V.Spawner, settings={"pid_file": str(pid_file), "hold_s": 60})])
    cancel = threading.Event()

    def trigger():
        # Spawner records its own PID after the grandchild publishes its PID.
        # Wait for both before cancellation can interrupt that second write.
        _pid(pid_file)
        _pid(Path(str(pid_file) + ".node"))
        cancel.set()

    threading.Thread(target=trigger, daemon=True).start()
    rep = eng.run({}, cancel=cancel)
    assert rep.outcomes["s"] == "cancelled"
    assert _gone([_pid(pid_file), _pid(Path(str(pid_file) + ".node"))], 3)


def test_e5b_timeout_kills_the_node_and_its_session_grandchild(tmp_path):
    pid_file = tmp_path / "gc.pid"
    eng = _engine([NodeSpec("s", V.Spawner, settings={"pid_file": str(pid_file), "hold_s": 60},
                            timeout_s=3.0)])
    rep = eng.run({})
    assert rep.outcomes["s"] == "failed"
    assert _gone([_pid(pid_file), _pid(Path(str(pid_file) + ".node"))], 3)


@pytest.mark.parametrize("same_session", [False, True], ids=["own-session", "same-session"])
def test_e5c_a_node_that_returns_leaving_a_child_running(tmp_path, same_session):
    """A process node (no limits) that returns while a child it started keeps running."""
    pid_file = tmp_path / "gc.pid"
    eng = _engine([NodeSpec("s", V.Spawner, settings={
        "pid_file": str(pid_file), "hold_s": 60, "leave": True, "same_session": same_session})])
    rep = eng.run({})
    assert rep.outcomes["s"] == "executed"
    gc = _pid(pid_file)
    try:
        assert _gone([gc], 3), "the node's child outlived the node"
    finally:
        if _alive(gc):
            os.kill(gc, signal.SIGKILL)


def _kill_left(*paths: Path) -> None:
    for path in paths:
        try:
            pid = int(path.read_text().strip())
        except (OSError, ValueError):
            continue
        if _alive(pid):
            os.kill(pid, signal.SIGKILL)


@pytest.mark.parametrize("same_session", [False, True], ids=["own-session", "same-session"])
def test_e5d_leftovers_are_killed_when_the_engine_sees_the_node_process_already_exited(
        tmp_path, monkeypatch, same_session):
    """Issue #186: the engine reads the node's messages only after the node process has
    exited (forced here), so it finds no live node process whose tree it could kill."""
    import aeroforge.graph.engine as engine_mod

    pid_file = tmp_path / "gc.pid"
    node_file = Path(str(pid_file) + ".node")
    real = engine_mod._pipe_ready

    def late(conn, timeout):
        ready = real(conn, timeout)
        if ready and node_file.exists() and node_file.read_text().strip():
            node = int(node_file.read_text())
            end = time.monotonic() + 20
            while _alive(node) and time.monotonic() < end:
                time.sleep(0.01)
        return ready

    monkeypatch.setattr(engine_mod, "_pipe_ready", late)
    eng = _engine([NodeSpec("s", V.Spawner, settings={
        "pid_file": str(pid_file), "hold_s": 60, "leave": True, "same_session": same_session})])
    try:
        rep = eng.run({})
        assert rep.outcomes["s"] == "executed"
        assert _gone([_pid(pid_file)], 3), "the node's child outlived the node"
    finally:
        _kill_left(pid_file, node_file)


@pytest.mark.parametrize("how", ["orphan", "exit"])
def test_e5e_the_node_process_group_is_killed_whatever_the_node_process_did(tmp_path, how):
    """Issue #186: a grandchild that is no longer a descendant of the node process (its
    parent exited first, or the node process itself exited without a result) is still in
    the node's process group, and is killed with it."""
    pid_file = tmp_path / "gc.pid"
    eng = _engine([NodeSpec("s", V.Leaver, settings={"pid_file": str(pid_file), "how": how})])
    try:
        rep = eng.run({})
        assert rep.outcomes["s"] == ("executed" if how == "orphan" else "failed")
        assert _gone([_pid(pid_file)], 3), "a process left in the node's group outlived it"
    finally:
        _kill_left(pid_file, Path(str(pid_file) + ".node"))


def test_e5f_an_interrupted_run_stops_its_process_nodes(tmp_path):
    """A KeyboardInterrupt in the caller's thread (Ctrl-C) ends the run and its node processes
    at once: they lead process groups of their own (issue #186), so a terminal's Ctrl-C
    reaches only the engine's process."""
    pid_file = tmp_path / "gc.pid"
    node_file = Path(str(pid_file) + ".node")

    def interrupt(ev):
        if ev.kind == "started":
            _pid(node_file)
            raise KeyboardInterrupt

    eng = _engine([NodeSpec("s", V.Spawner, settings={"pid_file": str(pid_file), "hold_s": 60,
                                                       "same_session": True})],
                  on_event=interrupt)
    try:
        with pytest.raises(KeyboardInterrupt):
            eng.run({})
        assert _gone([_pid(node_file), _pid(pid_file)], 5)
    finally:
        _kill_left(pid_file, node_file)


ENGINE_SCRIPT = textwrap.dedent("""
    import sys
    sys.path.insert(0, sys.argv[1])
    import _verify_ge_nodes as V
    from aeroforge.graph import AnalysisGraph, Engine, MemoryStore, NodeSpec
    if __name__ == "__main__":
        spec = NodeSpec("s", V.Spawner, settings={"pid_file": sys.argv[2], "hold_s": 60,
                                                   "same_session": True})
        Engine(AnalysisGraph([spec]), MemoryStore(), model_loader=None).run({})
""")


def test_e5g_node_processes_end_with_a_killed_engine_process(tmp_path):
    """Issue #186: out of the engine's process group, a node process (and its group) still
    ends when the engine's process is killed outright."""
    pid_file = tmp_path / "gc.pid"
    node_file = Path(str(pid_file) + ".node")
    script = tmp_path / "engine_main.py"
    script.write_text(ENGINE_SCRIPT)
    proc = subprocess.Popen([PY, str(script), str(TESTS), str(pid_file)])
    try:
        node, gc = _pid(node_file), _pid(pid_file)
        assert os.getpgid(node) == node and os.getpgid(gc) == node
        proc.kill()
        proc.wait(10)
        assert _gone([node, gc], 5)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(10)
        _kill_left(pid_file, node_file)


PTY_SCRIPT = textwrap.dedent("""
    import os, pty, select, sys, time
    pid, fd = pty.fork()
    if pid == 0:  # the engine, with the pty as its controlling terminal and fds 0, 1, 2
        os.execv(sys.executable, [sys.executable, *sys.argv[1:]])
    out, t0 = b"", time.monotonic()
    while time.monotonic() - t0 < 60:
        if select.select([fd], [], [], 0.5)[0]:
            try:
                chunk = os.read(fd, 4096)
            except OSError:  # EIO: the engine's side is closed
                chunk = b""
            if not chunk:
                break
            out += chunk
    else:
        import psutil  # stopped: kill the engine's session and the node's
        for p in psutil.process_iter():
            try:
                if p.pid == pid or os.getsid(p.pid) == pid or p.ppid() == pid:
                    p.kill()
            except Exception:
                pass
    sys.stdout.write(out.decode("utf-8", "replace"))
    print("STATUS", os.waitpid(pid, 0)[1])
""")

TTY_ENGINE = textwrap.dedent("""
    import sys
    sys.path.insert(0, sys.argv[1])
    import _verify_ge_nodes as V
    from aeroforge.graph import AnalysisGraph, Engine, MemoryStore, NodeSpec
    if __name__ == "__main__":
        rep = Engine(AnalysisGraph([NodeSpec("t", V.TtyUser)]), MemoryStore(),
                     model_loader=None).run({})
        print("RESULT", rep.records["t"].status, rep.records["t"].outputs, flush=True)
""")


@pytest.mark.skipif(os.name != "posix", reason="POSIX terminals and sessions")
def test_e5h_a_node_using_the_terminal_does_not_stop(tmp_path):
    """Issue #186 review: in a background process group of the terminal's session, a node
    whose code set a terminal's attributes was stopped (SIGTTOU) and the engine waited on it
    forever. In a session of its own the node has no controlling terminal: fds 1 and 2 (the
    terminal) work as on main, fd 0 is the null device, a process the node starts can call
    os.setsid() as on main; the node process itself cannot (it leads a group: EPERM)."""
    (tmp_path / "engine_main.py").write_text(TTY_ENGINE)
    (tmp_path / "pty_main.py").write_text(PTY_SCRIPT)
    r = subprocess.run([PY, str(tmp_path / "pty_main.py"), str(tmp_path / "engine_main.py"),
                        str(TESTS)], capture_output=True, text=True, timeout=120)
    assert "STATUS 0" in r.stdout, r.stdout + r.stderr
    # fd 0 not a terminal, fds 1 and 2 set, setsid in a child, none in the node process
    assert "RESULT ok {'n': 1110.0}" in r.stdout, r.stdout + r.stderr


# --- R: the solver subprocess runner -------------------------------------------------------------
from aeroforge.solvers.execution import (  # noqa: E402
    CancelToken,
    RunLimits,
    find_executable,
    make_run_dir,
    run_subprocess,
)

GROUP_SCRIPT = textwrap.dedent("""
    import os, signal, subprocess, sys, time
    signal.signal(signal.SIGTERM, signal.SIG_IGN)   # the leader ignores SIGTERM
    c = subprocess.Popen([sys.executable, "-c", "import os,sys,time\\n"
                          "open(sys.argv[1],'w').write(str(os.getpid()))\\ntime.sleep(600)",
                          sys.argv[1]])
    while not (os.path.exists(sys.argv[1]) and open(sys.argv[1]).read()):
        time.sleep(0.01)
    if sys.argv[2] == "exit":
        sys.exit(3)
    time.sleep(600)
""")


def test_r1_timeout_kills_a_sigterm_ignoring_leader_and_its_group(tmp_path):
    pid_file = tmp_path / "gc"
    t0 = time.monotonic()
    r = run_subprocess([PY, "-c", GROUP_SCRIPT, str(pid_file), "stay"], cwd=tmp_path,
                       limits=RunLimits(timeout_s=1.5), kill_grace_s=1.0)
    wall = time.monotonic() - t0
    assert r.timed_out and wall < 1.5 + 1.0 + 2.0 + 2.0, wall  # + interpreter start-up
    assert r.killed_by_signal == signal.SIGKILL
    assert _gone([_pid(pid_file)], 2)


def test_r2_normal_exit_of_the_leader_kills_what_it_left_in_its_group(tmp_path):
    pid_file = tmp_path / "gc"
    r = run_subprocess([PY, "-c", GROUP_SCRIPT, str(pid_file), "exit"], cwd=tmp_path,
                       limits=RunLimits(timeout_s=60))
    assert r.returncode == 3 and not r.timed_out
    assert _gone([_pid(pid_file)], 2)


def test_r3_stdin_to_a_child_that_never_reads_does_not_block_the_timeout(tmp_path):
    t0 = time.monotonic()
    r = run_subprocess([PY, "-c", "import time; time.sleep(600)"], cwd=tmp_path,
                       limits=RunLimits(timeout_s=1.0), stdin_text="x" * (8 * MiB),
                       kill_grace_s=0.5)
    assert r.timed_out
    assert time.monotonic() - t0 < 1.0 + 0.5 + 2.0 + 2.0


def test_r4_large_outputs_go_to_files_without_dead_lock(tmp_path):
    code = ("import sys\nsys.stdout.write('o' * (4 * 2**20))\nsys.stderr.write('e' * (4 * 2**20))"
            "\nsys.stdout.write(sys.stdin.read())")
    r = run_subprocess([PY, "-c", code], cwd=tmp_path, limits=RunLimits(timeout_s=60),
                       stdin_text="tail")
    assert r.returncode == 0
    assert r.stdout == "o" * (4 * MiB) + "tail" and r.stderr == "e" * (4 * MiB)
    assert (tmp_path / "stdout.txt").read_text() == r.stdout
    assert (tmp_path / "stderr.txt").read_text() == r.stderr


def test_r5_cancel_from_another_thread_kills_the_group(tmp_path):
    pid_file = tmp_path / "gc"
    tok = CancelToken()

    def go():
        _pid(pid_file)
        tok.cancel()

    threading.Thread(target=go, daemon=True).start()
    t0 = time.monotonic()
    r = run_subprocess([PY, "-c", GROUP_SCRIPT, str(pid_file), "stay"], cwd=tmp_path,
                       limits=RunLimits(timeout_s=120), cancel=tok, kill_grace_s=0.5)
    assert r.cancelled and time.monotonic() - t0 < 5
    assert _gone([_pid(pid_file)], 2)


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS kernel behaviour")
def test_r6_macos_rlimit_as_is_noted_and_rlimit_cpu_kills(tmp_path):
    r = run_subprocess([PY, "-c", "pass"], cwd=tmp_path,
                       limits=RunLimits(timeout_s=60, address_space_bytes=2**31))
    assert any(n.startswith("RLIMIT_AS not applied") for n in r.limit_notes), r.limit_notes
    # user time (macOS RLIMIT_CPU counts user time only, execution.md): the inner loop keeps the
    # process_time() system calls rare
    burn = ("import time\nt=time.process_time()\nx=0\nwhile time.process_time()-t<30:\n"
            " for _ in range(100000): x+=1")
    r = run_subprocess([PY, "-c", burn], cwd=tmp_path,
                       limits=RunLimits(timeout_s=60, cpu_seconds=1))
    assert r.cpu_exceeded and r.killed_by_signal == signal.SIGXCPU


def test_r7_run_dirs_are_fresh_named_and_stay_under_runs(tmp_path):
    d = make_run_dir(tmp_path, "aero.avl")
    assert d.parent == tmp_path / "runs" / "aero.avl"
    assert re.fullmatch(r"\d{8}T\d{6}Z-[0-9a-f]{8}", d.name)
    with pytest.raises(FileExistsError):
        make_run_dir(tmp_path, "aero.avl", d.name)
    for evil in ("../../etc", "/abs/x", "a/../../b", ".."):
        e = make_run_dir(tmp_path, evil)
        assert (tmp_path / "runs").resolve() in e.resolve().parents, (evil, e)


R6B = textwrap.dedent("""
    import json, resource, sys
    from aeroforge.portable.limits import apply_rlimits
    resource.setrlimit(resource.RLIMIT_CPU, (int(sys.argv[1]), int(sys.argv[1])))
    notes = apply_rlimits(2.0, None)
    print(json.dumps({"notes": notes, "cpu": list(resource.getrlimit(resource.RLIMIT_CPU))}))
""")


@pytest.mark.parametrize(("inherited_hard", "want"), [(2, [2, 2]), (5, [2, 3])])
def test_r6b_an_inherited_hard_cpu_limit_caps_the_hard_limit(inherited_hard, want):
    """A process whose hard RLIMIT_CPU is already low cannot raise it; the limit is still
    applied (capped at the inherited hard limit), never dropped with a note."""
    r = subprocess.run([PY, "-c", R6B, str(inherited_hard)], capture_output=True, text=True,
                       timeout=60)
    assert r.returncode == 0, r.stderr[-2000:]
    got = json.loads(r.stdout)
    assert got == {"notes": [], "cpu": want}, got


def test_r7_find_executable_search_order(tmp_path, monkeypatch):
    tools = tmp_path / "tools"

    def exe(p: Path) -> Path:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("#!/bin/sh\n")
        p.chmod(0o755)
        return p

    monkeypatch.setenv("AEROFORGE_TOOLS_DIR", str(tools))
    path_dir = tmp_path / "pathbin"
    monkeypatch.setenv("PATH", str(path_dir) + os.pathsep + os.environ["PATH"])
    name = "vfyexe"
    want = [exe(path_dir / name), exe(tools / name / name), exe(tools / name / "bin" / name),
            exe(tools / "bin" / name)]
    noexec = tools / "bin" / "other"
    noexec.parent.mkdir(parents=True, exist_ok=True)
    noexec.write_text("x")
    noexec.chmod(0o644)
    assert find_executable("other") is None or find_executable("other") != noexec.resolve()
    for p in reversed(want):  # highest priority first; remove it to reveal the next
        assert find_executable(name) == p.resolve()
        p.unlink()
    assert find_executable(name) is None
