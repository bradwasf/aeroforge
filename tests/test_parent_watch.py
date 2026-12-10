"""``--exit-with-parent-pipe``: the server shuts down gracefully when its parent is gone
(pipe end-of-file, or the parent watchdog), and cleans up its owner-only files."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from aeroforge.server.parent_watch import stop_server_with_parent, watch_parent

STATE_FILES = ("api-token-", "launch-url-", "ui-origin-", "open-ui-")


def test_pipe_eof_fires_once():
    r, w = os.pipe()
    reasons: list[str] = []
    fired = watch_parent(reasons.append, pipe_fd=r, poll_s=0.05, probe=lambda s: (time.sleep(s), True)[1])
    time.sleep(0.2)
    assert not fired.is_set()
    os.close(w)
    assert fired.wait(5)
    time.sleep(0.2)
    assert len(reasons) == 1 and "pipe" in reasons[0]
    os.close(r)


def test_watchdog_fires_when_the_parent_is_gone():
    state = {"alive": True}
    reasons: list[str] = []
    fired = watch_parent(reasons.append, pipe_fd=None, poll_s=0.05,
                         probe=lambda s: (time.sleep(s), state["alive"])[1])
    time.sleep(0.2)
    assert not fired.is_set()
    state["alive"] = False
    assert fired.wait(5)
    assert reasons == ["the parent process is gone"]


def test_shutdown_is_requested_then_forced_after_the_grace():
    class FakeServer:
        should_exit = False
        force_exit = False

    srv = FakeServer()
    r, w = os.pipe()
    stop_server_with_parent(srv, grace_s=0.3, pipe_fd=r, probe=lambda s: (time.sleep(s), True)[1])
    os.close(w)
    t = time.monotonic()
    while not srv.should_exit and time.monotonic() - t < 5:
        time.sleep(0.01)
    assert srv.should_exit and not srv.force_exit
    time.sleep(0.6)
    assert srv.force_exit
    os.close(r)


def test_the_probe_sees_this_process_parent_alive():
    from aeroforge.server.parent_watch import parent_alive_probe

    assert parent_alive_probe()(0.01) is True


# ---------------------------------------------------------------------------------------
# live server
# ---------------------------------------------------------------------------------------
def _free_port() -> int:
    from aeroforge.server.cli import bind_listener

    for port in range(47640, 47660):
        try:
            sock = bind_listener(port)
        except OSError:
            continue
        sock.close()
        return port
    pytest.skip("no free port in 47640-47659")


def _env(tmp_path: Path) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("AEROFORGE_")}
    env["AEROFORGE_STATE_DIR"] = str(tmp_path / "state")
    return env


def _server_args(tmp_path: Path, port: int) -> list[str]:
    return [sys.executable, "-c", "from aeroforge.server.cli import main; main()",
            "--port", str(port), "--home", str(tmp_path / "home"), "--no-serve-ui",
            "--exit-with-parent-pipe"]


def _state_files(tmp_path: Path) -> list[str]:
    d = tmp_path / "state" / "server"
    return sorted(p.name for p in d.iterdir() if p.name.startswith(STATE_FILES)) if d.exists() else []


def _wait_files(tmp_path: Path, timeout: float = 60) -> None:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        names = _state_files(tmp_path)
        if any(n.startswith("api-token-") for n in names) and any(n.startswith("launch-url-") for n in names):
            return
        time.sleep(0.1)
    raise AssertionError(f"server did not write its files: {_state_files(tmp_path)}")


def _pid_alive(pid: int) -> bool:
    if sys.platform == "win32":
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True)
        return str(pid) in out.stdout
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    # a zombie (exited, not yet reaped by its parent) counts as gone
    st = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout
    return bool(st.strip()) and not st.strip().startswith("Z")


def test_server_exits_and_cleans_up_when_its_stdin_closes(tmp_path):
    port = _free_port()
    log = (tmp_path / "server.log").open("wb")
    p = subprocess.Popen(_server_args(tmp_path, port), stdin=subprocess.PIPE, stdout=log,
                         stderr=subprocess.STDOUT, env=_env(tmp_path), cwd=tmp_path)
    try:
        _wait_files(tmp_path)
        assert p.poll() is None
        t = time.monotonic()
        p.stdin.close()  # what the OS does when the desktop shell dies
        p.wait(15)
        took = time.monotonic() - t
    finally:
        if p.poll() is None:
            p.kill()
            p.wait(10)
    assert p.returncode == 0, (tmp_path / "server.log").read_text()
    assert took < 12
    assert _state_files(tmp_path) == []
    assert "parent's pipe was closed" in (tmp_path / "server.log").read_text()


def test_server_exits_when_its_parent_dies_even_with_the_pipe_open(tmp_path):
    """The watchdog: the direct parent is killed while the pipe's write end stays open
    elsewhere (here: in this test process), so only the parent check can notice."""
    port = _free_port()
    r, w = os.pipe()
    middle = subprocess.Popen(
        [sys.executable, "-c",
         "import subprocess, sys, time\n"
         f"log = open({str(tmp_path / 'server.log')!r}, 'wb')\n"
         "p = subprocess.Popen(sys.argv[1:], stdin=0, stdout=log, stderr=subprocess.STDOUT)\n"
         "print(p.pid, flush=True)\n"
         "time.sleep(600)\n",
         *_server_args(tmp_path, port)],
        stdin=r, stdout=subprocess.PIPE, env=_env(tmp_path), cwd=tmp_path, text=True)
    os.close(r)
    server_pid = int(middle.stdout.readline())
    try:
        _wait_files(tmp_path)
        middle.kill()  # SIGKILL / TerminateProcess: no chance to stop its child
        middle.wait(10)
        # The watchdog polls every second and the shutdown is forced after 10 s; 30 s leaves
        # room for a heavily loaded machine (one full-suite run under load missed 15 s).
        end = time.monotonic() + 30
        while _pid_alive(server_pid) and time.monotonic() < end:
            time.sleep(0.1)
        if _pid_alive(server_pid):  # evidence before the pipe is closed in `finally`
            ps = subprocess.run(["ps", "-o", "pid=,ppid=,stat=,etime=", "-p", str(server_pid)],
                                capture_output=True, text=True).stdout.strip() if sys.platform != "win32" else ""
            raise AssertionError(f"server outlived its parent: ps={ps!r}\n"
                                 f"{(tmp_path / 'server.log').read_text(errors='replace')}")
        assert _state_files(tmp_path) == []
        assert "the parent process is gone" in (tmp_path / "server.log").read_text()
    finally:
        os.close(w)
        if _pid_alive(server_pid):
            os.kill(server_pid, 9)


def test_without_the_flag_stdin_eof_is_ignored(tmp_path):
    port = _free_port()
    args = [a for a in _server_args(tmp_path, port) if a != "--exit-with-parent-pipe"]
    p = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, env=_env(tmp_path), cwd=tmp_path)
    try:
        _wait_files(tmp_path)
        p.stdin.close()
        time.sleep(2.5)
        assert p.poll() is None
    finally:
        p.terminate()
        p.wait(20)
