"""``--exit-with-parent-pipe``: the server shuts down gracefully when its parent is gone
(pipe end-of-file, or the parent watchdog), and cleans up its owner-only files."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from _real_python import LAUNCHER_ENV, PYTHON, python_env
from _worker_ports import describe, worker_ports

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


def test_the_pipe_watch_leaves_the_pipe_usable_by_other_threads():
    # Windows: a read blocked on the pipe held its file object's lock, so other calls on it
    # waited too; the service hung in `import numpy` (a DLL's C runtime calls GetFileType on
    # stdin while loading). os.fstat calls GetFileType on Windows.
    r, w = os.pipe()
    fired = watch_parent(lambda _reason: None, pipe_fd=r, poll_s=0.05,
                         probe=lambda s: (time.sleep(s), True)[1])
    time.sleep(0.3)
    done = threading.Event()
    threading.Thread(target=lambda: (os.fstat(r), done.set()), daemon=True).start()
    try:
        assert done.wait(5), "a call on the watched pipe waited for the watch"
        assert not fired.is_set()
    finally:
        os.close(w)
    assert fired.wait(5)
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


def test_the_null_device_is_not_a_terminal():
    # On Windows isatty() is true for NUL (subprocess.DEVNULL): the server then printed the
    # launch link into it instead of writing its owner-only file
    from aeroforge.server.cli import _is_terminal

    with open(os.devnull, "w") as f:
        assert not _is_terminal(f)
    assert not _is_terminal(None)


def test_a_null_stdin_is_not_a_terminal():
    # The same on input: with stdin from NUL on Windows the settings CLI asked "Raise this
    # limit?" and died on EOFError instead of answering confirmation_required
    from aeroforge.portable.console import is_terminal

    with open(os.devnull) as f:
        assert not is_terminal(f)


def test_the_probe_sees_this_process_parent_alive():
    from aeroforge.server.parent_watch import parent_alive_probe

    assert parent_alive_probe()(0.01) is True


# ---------------------------------------------------------------------------------------
# live server
# ---------------------------------------------------------------------------------------
def _free_port() -> int:
    from aeroforge.server.cli import bind_listener

    for port in worker_ports(47640, 47660):
        try:
            sock = bind_listener(port)
        except OSError:
            continue
        sock.close()
        return port
    pytest.skip(f"no free port in {describe(worker_ports(47640, 47660))}")


def _env(tmp_path: Path) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("AEROFORGE_")}
    env["AEROFORGE_STATE_DIR"] = str(tmp_path / "state")
    # the interpreter itself (tests/_real_python.py): behind a Windows venv launcher, the
    # server's parent would be the launcher, which outlives a kill of the process that
    # started it
    out = python_env(env)
    assert out is not None
    return out


def _server_args(tmp_path: Path, port: int) -> list[str]:
    return [PYTHON, "-c", "from aeroforge.server.cli import main; main()",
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
    log = tmp_path / "server.log"
    text = log.read_text(errors="replace") if log.exists() else "(no server.log)"
    raise AssertionError(f"server did not write its files: {_state_files(tmp_path)}\n{text}")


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
        [PYTHON, "-c",
         "import os, subprocess, sys, time\n"
         f"log = open({str(tmp_path / 'server.log')!r}, 'wb')\n"
         f"env = {{**os.environ, **{LAUNCHER_ENV!r}}}\n"
         "p = subprocess.Popen(sys.argv[1:], stdin=0, stdout=log, stderr=subprocess.STDOUT, env=env)\n"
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


# ---------------------------------------------------------------------------------------
# DV-13: armed before the server exists; a parent gone during start-up
# ---------------------------------------------------------------------------------------
class _FakeServer:
    should_exit = False
    force_exit = False


def test_a_parent_gone_before_the_server_exists_stops_it_when_attached():
    from aeroforge.server.parent_watch import ParentWatch

    watch = ParentWatch(grace_s=0.3, pipe_fd=None, poll_s=0.02, probe=lambda s: False)
    assert watch.fired.wait(5)
    srv = _FakeServer()
    time.sleep(0.1)
    assert not srv.should_exit
    watch.attach(srv)
    assert srv.should_exit and not srv.force_exit
    time.sleep(0.6)
    assert srv.force_exit


def test_attach_before_the_parent_goes_stops_it_once_then():
    from aeroforge.server.parent_watch import ParentWatch

    state = {"alive": True}
    watch = ParentWatch(grace_s=5, pipe_fd=None, poll_s=0.02,
                        probe=lambda s: (time.sleep(s), state["alive"])[1])
    srv = _FakeServer()
    watch.attach(srv)
    time.sleep(0.1)
    assert not srv.should_exit
    state["alive"] = False
    assert watch.fired.wait(5)
    end = time.monotonic() + 5  # `fired` is set just before the handler runs
    while not srv.should_exit and time.monotonic() < end:
        time.sleep(0.01)
    assert srv.should_exit
    assert watch.reason == "the parent process is gone"


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX parent check")
def test_the_probe_with_a_stated_parent_pid():
    from aeroforge.server.parent_watch import parent_alive_probe

    assert parent_alive_probe(os.getppid())(0.01) is True
    # the stated parent is not our parent (it died, or was never ours): gone
    assert parent_alive_probe(os.getppid() + 1)(0.01) is False


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX re-parenting")
def test_a_process_reparented_to_pid_1_before_arming_sees_its_parent_gone(monkeypatch):
    from aeroforge.server import parent_watch

    monkeypatch.setattr(parent_watch.os, "getppid", lambda: 1)
    assert parent_watch.parent_alive_probe()(0.01) is False


def test_parent_pid_needs_the_flag(capsys):
    from aeroforge.server.cli import main

    with pytest.raises(SystemExit) as e:
        main(["--parent-pid", "123"])
    assert e.value.code == 2
    assert "--parent-pid needs --exit-with-parent-pipe" in capsys.readouterr().err


def test_the_parent_gone_bound_is_the_server_shutdown_bound():
    from aeroforge.server.cli import SHUTDOWN_GRACE_S
    from aeroforge.server.parent_watch import PARENT_GONE_GRACE_S

    assert PARENT_GONE_GRACE_S == SHUTDOWN_GRACE_S


def test_a_parent_killed_during_startup_is_noticed_through_the_stated_pid(tmp_path):
    """DV-13 with ``--parent-pid``: the middle process dies before the server has even
    started Python; another process holds the pipe, so only the parent check can notice."""
    if sys.platform == "win32":
        pytest.skip("POSIX signals")
    port = _free_port()
    r, w = os.pipe()
    middle = subprocess.Popen(
        [PYTHON, "-c",
         "import os, subprocess, sys\n"
         f"log = open({str(tmp_path / 'server.log')!r}, 'wb')\n"
         f"env = {{**os.environ, **{LAUNCHER_ENV!r}}}\n"
         "p = subprocess.Popen([*sys.argv[1:], '--parent-pid', str(os.getpid())], stdin=0, "
         "stdout=log, stderr=subprocess.STDOUT, env=env)\n"
         "print(p.pid, flush=True)\n"
         "os._exit(0)\n",  # gone at once: the server is still starting
         *_server_args(tmp_path, port)],
        stdin=r, stdout=subprocess.PIPE, env=_env(tmp_path), cwd=tmp_path, text=True)
    os.close(r)
    server_pid = int(middle.stdout.readline())
    middle.wait(10)
    try:
        end = time.monotonic() + 30
        while _pid_alive(server_pid) and time.monotonic() < end:
            time.sleep(0.1)
        assert not _pid_alive(server_pid), (tmp_path / "server.log").read_text(errors="replace")
        assert _state_files(tmp_path) == []
        assert "the parent process is gone" in (tmp_path / "server.log").read_text()
    finally:
        os.close(w)
        if _pid_alive(server_pid):
            os.kill(server_pid, 9)


# ---------------------------------------------------------------------------------------
# DV-14: the cleanup removes only what this server wrote
# ---------------------------------------------------------------------------------------
def _write_set(d: Path, port: int, token: str, origin: str, url: str):
    from aeroforge.server.security import (
        launch_link_file,
        launch_origin_file,
        token_file,
        write_launch_link,
        write_launch_origin,
        write_token_file,
    )

    t = token_file(port, d)
    write_token_file(t, token)
    write_launch_origin(t, origin)
    write_launch_link(t, url)
    # (st_dev, st_ino, st_mtime_ns): the stamp format of this branch and of feat/web (#28)
    written = {p: ((st := p.lstat()).st_dev, st.st_ino, st.st_mtime_ns) for p in
               (t, launch_origin_file(t), launch_link_file(t))}
    written = {p: (written[p], text) for p, text in
               ((t, token), (launch_origin_file(t), origin), (launch_link_file(t), url))}
    return t, written


def test_cleanup_keeps_a_newer_servers_files(tmp_path):
    from aeroforge.server.security import remove_token_file

    origin = "http://127.0.0.1:47641"
    t, a_written = _write_set(tmp_path, 47641, "a" * 43, origin, "http://127.0.0.1:47641/#a")
    time.sleep(0.01)
    _, b_written = _write_set(tmp_path, 47641, "b" * 43, origin, "http://127.0.0.1:47641/#b")
    page = t.with_name("open-ui-47641.html")
    page.write_text("b's page")
    before = sorted(p.name for p in t.parent.iterdir())
    remove_token_file(t, "a" * 43, a_written)  # A's late cleanup
    assert sorted(p.name for p in t.parent.iterdir()) == before
    assert t.read_text().strip() == "b" * 43
    remove_token_file(t, "b" * 43, b_written)
    # B's own files go (the redirect page's rule differs after #28: a launch code under the
    # token; this dummy page has none, so it is not asserted here)
    assert sorted(p.name for p in t.parent.iterdir() if p != page) == []


def test_cleanup_removes_its_own_files_even_without_the_token_file(tmp_path):
    from aeroforge.server.security import remove_token_file

    t, written = _write_set(tmp_path, 47642, "a" * 43, "http://127.0.0.1:47642", "http://x/#a")
    t.unlink()  # someone removed the token file
    remove_token_file(t, "a" * 43, written)
    assert list(t.parent.iterdir()) == []


def test_cleanup_without_a_record_still_needs_the_port(tmp_path):
    from aeroforge.server.security import launch_origin_file, remove_token_file

    t, _ = _write_set(tmp_path, 47643, "a" * 43, "http://127.0.0.1:47643", "http://x/#a")
    remove_token_file(t, "b" * 43)  # not this server's port: nothing goes
    assert len(list(t.parent.iterdir())) == 3
    remove_token_file(t, "a" * 43)
    assert not launch_origin_file(t).exists() and list(t.parent.iterdir()) == []
