"""Verifier (round 2, report §3.1 B): the service never outlives its parent (42949f6).

Independent of ``tests/test_parent_watch.py``. Every process here is started by this module and
signalled only by its own PID. Tolerances (committed before any run, report §3.1 B):
``T_ORPHAN`` = ``PARENT_GONE_GRACE_S`` (10 s) + 5 s; "fast" = 3 s when no request is open.

POSIX only (the parent watchdog's POSIX form and SIGKILL); Windows paths were reviewed by
reading (report §3.2). Defects are strict xfails.
"""

from __future__ import annotations

import contextlib
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

from aeroforge.server.parent_watch import PARENT_GONE_GRACE_S

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals and watchdog")

T_ORPHAN = PARENT_GONE_GRACE_S + 5.0
FAST = 3.0
STATE_PREFIXES = ("api-token-", "launch-url-", "ui-origin-", "open-ui-")
#: own port range (test_parent_watch.py uses 47640-47659)
PORTS = range(47662, 47690)


# ---------------------------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------------------------
def _port_free(port: int) -> bool:
    s = socket.socket()
    try:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", port)) != 0
    finally:
        s.close()


def _free_port() -> int:
    from aeroforge.server.cli import bind_listener

    for port in PORTS:
        try:
            sock = bind_listener(port)
        except OSError:
            continue
        sock.close()
        if _port_free(port):
            return port
    pytest.skip("no free port in the verifier's range")


def _env(state: Path) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("AEROFORGE_", "PYTHON"))}
    env["AEROFORGE_STATE_DIR"] = str(state)
    return env


def _server_cmd(home: Path, port: int, *, flag: bool = True) -> list[str]:
    cmd = [sys.executable, "-c", "from aeroforge.server.cli import main; main()",
           "--port", str(port), "--home", str(home), "--no-serve-ui"]
    return [*cmd, "--exit-with-parent-pipe"] if flag else cmd


def _files(state: Path) -> list[str]:
    d = state / "server"
    return sorted(p.name for p in d.iterdir() if p.name.startswith(STATE_PREFIXES)) if d.is_dir() else []


def _token(state: Path, port: int) -> str | None:
    try:
        return (state / "server" / f"api-token-{port}").read_text().strip()
    except OSError:
        return None


def _wait_up(state: Path, port: int, timeout: float = 90, not_token: str | None = None) -> None:
    """Wait until a server on ``port`` listens and wrote its files (a token other than
    ``not_token``: a previous server's files may still be there)."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        names = _files(state)
        tok = _token(state, port)
        if (tok and tok != not_token and f"api-token-{port}" in names and f"launch-url-{port}" in names
                and f"ui-origin-{port}" in names and not _port_free(port)):
            return
        time.sleep(0.05)
    raise AssertionError(f"server on {port} not up: {_files(state)}")


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:  # pragma: no cover - not ours
        return True
    st = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    return bool(st) and not st.startswith("Z")


def _wait_gone(pid: int, timeout: float) -> float | None:
    t = time.monotonic()
    while time.monotonic() - t < timeout:
        if not _alive(pid):
            return time.monotonic() - t
        time.sleep(0.05)
    return None


def _kill_own(pid: int) -> None:
    with contextlib.suppress(ProcessLookupError):
        os.kill(pid, signal.SIGKILL)


def _hold_request(state: Path, port: int) -> socket.socket:
    """An authenticated request (script client: token, no Origin) whose body never completes:
    the handler waits for the body, so uvicorn's graceful shutdown waits for the cycle. The
    hold is confirmed by checking that no answer arrives within 1 s."""
    token = (state / "server" / f"api-token-{port}").read_text().strip()
    s = socket.create_connection(("127.0.0.1", port), timeout=5)
    s.sendall(b"POST /api/activity/drain HTTP/1.1\r\nHost: 127.0.0.1:%d\r\n"
              b"Authorization: Bearer %s\r\nContent-Type: application/json\r\n"
              b"Content-Length: 100000\r\n\r\n{\"dr" % (port, token.encode()))
    s.settimeout(1.0)
    try:
        got = s.recv(1024)
    except TimeoutError:
        got = None
    assert got is None, ("the request was answered, so it holds nothing", got)
    return s


# A middle process that starts the server with the given stdin and then stays alive (sleep),
# printing the server's PID. Killing it with SIGKILL is "the desktop shell is killed".
MIDDLE = (
    "import subprocess, sys, time\n"
    "log = open(sys.argv[1], 'ab')\n"
    "p = subprocess.Popen(sys.argv[2:], stdin=0, stdout=log, stderr=subprocess.STDOUT)\n"
    "print(p.pid, flush=True)\n"
    "time.sleep(900)\n"
)


# ---------------------------------------------------------------------------------------------
# O-4 / O-7: the pipe closed by a live parent; rapid cycles
# ---------------------------------------------------------------------------------------------
def test_o7_rapid_start_stop_cycles_leave_nothing(tmp_path):
    """Ten back-to-back start → pipe close cycles on one port and state dir: every start
    succeeds, every stop is fast and clean (O-4 with a live parent, O-7)."""
    port = _free_port()
    state, home = tmp_path / "state", tmp_path / "home"
    took = []
    for i in range(10):
        log = (tmp_path / f"s{i}.log").open("wb")
        p = subprocess.Popen(_server_cmd(home, port), stdin=subprocess.PIPE, stdout=log,
                             stderr=subprocess.STDOUT, env=_env(state), cwd=tmp_path)
        try:
            _wait_up(state, port)
            t = time.monotonic()
            p.stdin.close()
            p.wait(T_ORPHAN)
            took.append(time.monotonic() - t)
        finally:
            if p.poll() is None:
                _kill_own(p.pid)
                p.wait(10)
        assert p.returncode == 0, (tmp_path / f"s{i}.log").read_text()[-2000:]
        assert _files(state) == [], (i, _files(state))
        assert _port_free(port), i
    assert max(took) < FAST, took


def test_o4_pipe_closed_during_startup_still_cleans_up(tmp_path):
    """The parent goes while the server is still importing (before the watcher starts):
    the end-of-file is still seen, and the files written afterwards are removed."""
    port = _free_port()
    state, home = tmp_path / "state", tmp_path / "home"
    log = (tmp_path / "s.log").open("wb")
    p = subprocess.Popen(_server_cmd(home, port), stdin=subprocess.PIPE, stdout=log,
                         stderr=subprocess.STDOUT, env=_env(state), cwd=tmp_path)
    p.stdin.close()
    try:
        p.wait(60 + T_ORPHAN)
    finally:
        if p.poll() is None:
            _kill_own(p.pid)
            p.wait(10)
    assert p.returncode == 0, (tmp_path / "s.log").read_text()[-2000:]
    assert _files(state) == []
    assert _port_free(port)


# ---------------------------------------------------------------------------------------------
# O-5: the write end is held by a grandchild; the watchdog must fire
# ---------------------------------------------------------------------------------------------
def _start_under_middle(tmp_path: Path, port: int, stdin_fd: int) -> tuple[subprocess.Popen, int]:
    state, home = tmp_path / "state", tmp_path / "home"
    middle = subprocess.Popen([sys.executable, "-c", MIDDLE, str(tmp_path / "s.log"),
                               *_server_cmd(home, port)],
                              stdin=stdin_fd, stdout=subprocess.PIPE, env=_env(state),
                              cwd=tmp_path, text=True)
    return middle, int(middle.stdout.readline())


def _grandchild_holding(fd: int) -> subprocess.Popen:
    """A separate process (not this test) that keeps ``fd`` open for 900 s."""
    return subprocess.Popen([sys.executable, "-c", "import time; time.sleep(900)"],
                            pass_fds=(fd,), stdin=subprocess.DEVNULL)


def test_o5_watchdog_fires_when_a_grandchild_keeps_the_pipe_open(tmp_path):
    port = _free_port()
    state = tmp_path / "state"
    r, w = os.pipe()
    middle, server_pid = _start_under_middle(tmp_path, port, r)
    os.close(r)
    holder = _grandchild_holding(w)
    os.close(w)  # only the holder process has the write end now
    try:
        _wait_up(state, port)
        middle.kill()
        middle.wait(10)
        gone = _wait_gone(server_pid, 1.0 + T_ORPHAN)
        assert gone is not None, "server outlived its parent although the watchdog should fire"
        assert gone < 1.0 + FAST, gone
        assert _files(state) == []
        assert "the parent process is gone" in (tmp_path / "s.log").read_text()
    finally:
        _kill_own(server_pid)
        holder.kill()
        holder.wait(10)


@pytest.mark.xfail(strict=True, reason="defect DV-13 (Low): on POSIX the watchdog binds to the parent PID "
                   "seen when stop_server_with_parent() runs, i.e. after the app import and create_app "
                   "(seconds after spawn). If the parent is already gone by then, getppid() is the "
                   "reaper's PID from the start and never changes, so the watchdog never fires; with the "
                   "pipe's write end held elsewhere the server then runs forever. (Windows treats a "
                   "parent gone at start-up as gone.)")
def test_o5b_parent_killed_during_startup_with_the_pipe_held_elsewhere(tmp_path):
    port = _free_port()
    state = tmp_path / "state"
    r, w = os.pipe()
    middle, server_pid = _start_under_middle(tmp_path, port, r)
    os.close(r)
    holder = _grandchild_holding(w)
    os.close(w)
    try:
        middle.kill()  # immediately: the server is still importing
        middle.wait(10)
        _wait_up(state, port)  # it comes up without a parent
        gone = _wait_gone(server_pid, 1.0 + T_ORPHAN)
        assert gone is not None, "server started after its parent died and never noticed"
        assert _files(state) == []
    finally:
        _kill_own(server_pid)
        holder.kill()
        holder.wait(10)


# ---------------------------------------------------------------------------------------------
# O-6: a request held open when the parent goes; O-2 with SIGKILL to the parent
# ---------------------------------------------------------------------------------------------
DV15 = ("defect DV-15 (Medium on this branch; feat/web's timeout_graceful_shutdown bounds it, see "
        "report §3.2 E): 'forced after 10 s' does not hold. stop_server_with_parent() sets "
        "server.force_exit after the grace, but uvicorn 0.56's shutdown then still awaits "
        "asyncio Server.wait_closed(), which on Python >= 3.12 waits for every open connection. "
        "This branch configures no timeout_graceful_shutdown, so one token-holding client with an "
        "unfinished request keeps an orphaned service (port closed, token/launch-url/ui-origin "
        "files present) alive indefinitely: measured alive at 40 s, exits 0.08 s after the client "
        "closes")


@pytest.mark.xfail(strict=True, reason=DV15)
def test_o6_held_request_shutdown_is_forced_within_the_grace(tmp_path):
    port = _free_port()
    state = tmp_path / "state"
    r, w = os.pipe()
    middle, server_pid = _start_under_middle(tmp_path, port, r)
    os.close(r)
    held = None
    try:
        _wait_up(state, port)
        held = _hold_request(state, port)
        t = time.monotonic()
        os.close(w)
        w = -1
        middle.kill()  # SIGKILL to "the shell": its pipe end is the only other one; now closed
        middle.wait(10)
        gone = _wait_gone(server_pid, T_ORPHAN + 5)
        took = time.monotonic() - t
        assert gone is not None, "held request kept the orphaned server alive"
        assert took <= T_ORPHAN, took
        assert took >= PARENT_GONE_GRACE_S - 1, ("the held request was not waited for", took)
        assert _files(state) == []
        assert _port_free(port)
    finally:
        if held is not None:
            held.close()
        if w >= 0:
            os.close(w)
        _kill_own(server_pid)


# ---------------------------------------------------------------------------------------------
# O-8 (service level): two servers on the same port and state dir, one after the other
# ---------------------------------------------------------------------------------------------
@pytest.mark.xfail(strict=True, reason="defect DV-14 (Low, this branch only; feat/web's stamp-checked "
                   "cleanup removes only files the server itself wrote): remove_token_file() deletes the "
                   "port's ui-origin-, launch-url- and open-ui- files unconditionally. An orphaned server "
                   "still in its graceful shutdown (listener already closed) when the next app instance's "
                   "server starts deletes the NEW server's files when its own cleanup finally runs")
def test_o8_a_late_cleanup_never_deletes_the_next_servers_files(tmp_path):
    port = _free_port()
    state = tmp_path / "state"
    r, w = os.pipe()
    middle, a_pid = _start_under_middle(tmp_path, port, r)
    os.close(r)
    held = b = None
    try:
        _wait_up(state, port)
        a_token = _token(state, port)
        held = _hold_request(state, port)  # keeps A in its graceful shutdown
        os.close(w)
        w = -1
        middle.kill()  # "the shell" is killed: A sees end-of-file and starts shutting down
        middle.wait(10)
        end = time.monotonic() + 5
        while not _port_free(port) and time.monotonic() < end:
            time.sleep(0.05)
        assert _port_free(port), "A did not close its listener at the start of its shutdown"
        assert _alive(a_pid), "A is expected to still be shutting down here"
        # "the next app instance" starts its own server on the same port and state dir
        b = subprocess.Popen(_server_cmd(tmp_path / "home", port), stdin=subprocess.PIPE,
                             stdout=(tmp_path / "b.log").open("wb"), stderr=subprocess.STDOUT,
                             env=_env(state), cwd=tmp_path)
        _wait_up(state, port, not_token=a_token)
        time.sleep(0.5)  # B writes ui-origin and launch-url right after its token
        b_files = _files(state)
        assert len(b_files) == 3, b_files
        held.close()  # A's shutdown completes now (at the latest after its grace)
        held = None
        assert _wait_gone(a_pid, T_ORPHAN + 5) is not None
        time.sleep(0.5)
        assert _files(state) == b_files, ("A's late cleanup removed B's files", b_files, _files(state))
    finally:
        if held is not None:
            held.close()
        if w >= 0:
            os.close(w)
        _kill_own(a_pid)
        if b is not None:
            b.stdin.close()
            try:
                b.wait(T_ORPHAN)
            except subprocess.TimeoutExpired:
                _kill_own(b.pid)
                b.wait(10)


# ---------------------------------------------------------------------------------------------
# O-10: flag off
# ---------------------------------------------------------------------------------------------
def test_o10_without_the_flag_neither_eof_nor_a_dead_parent_stops_the_server(tmp_path):
    port = _free_port()
    state = tmp_path / "state"
    r, w = os.pipe()
    state.mkdir()
    middle = subprocess.Popen([sys.executable, "-c", MIDDLE, str(tmp_path / "s.log"),
                               *_server_cmd(tmp_path / "home", port, flag=False)],
                              stdin=r, stdout=subprocess.PIPE, env=_env(state), cwd=tmp_path, text=True)
    os.close(r)
    pid = int(middle.stdout.readline())
    try:
        _wait_up(state, port)
        os.close(w)
        w = -1
        middle.kill()
        middle.wait(10)
        time.sleep(2.5)
        assert _alive(pid), "a server started without the flag must not watch its parent"
    finally:
        if w >= 0:
            os.close(w)
        with contextlib.suppress(ProcessLookupError):
            os.kill(pid, signal.SIGTERM)
        _wait_gone(pid, 20)
        _kill_own(pid)


# ---------------------------------------------------------------------------------------------
# O-9 (service side): the shell's stop() sequence against a real server with a held request
# ---------------------------------------------------------------------------------------------
STOP_GRACE_S = 15.0  # desktop service::STOP_GRACE (SERVER_SHUTDOWN_GRACE 10 s + STOP_MARGIN 5 s)


@pytest.mark.xfail(strict=True, reason=DV15 + "; with the shell alive, stop() then kills the service "
                   "at STOP_GRACE (bounded), but its cleanup never ran: token, launch-url and ui-origin "
                   "files are left behind")
def test_o9_stop_sequence_with_a_held_request_cleans_up_before_the_kill(tmp_path):
    port = _free_port()
    state = tmp_path / "state"
    p = subprocess.Popen(_server_cmd(tmp_path / "home", port), stdin=subprocess.PIPE,
                         stdout=(tmp_path / "s.log").open("wb"), stderr=subprocess.STDOUT,
                         env=_env(state), cwd=tmp_path)
    held = None
    try:
        _wait_up(state, port)
        held = _hold_request(state, port)
        t = time.monotonic()
        p.stdin.close()  # service::stop(): drop the pipe first ...
        p.send_signal(signal.SIGTERM)  # ... then SIGTERM on POSIX
        try:
            p.wait(STOP_GRACE_S)
        except subprocess.TimeoutExpired:
            p.kill()  # ... and kill after STOP_GRACE, as the shell does
            p.wait(10)
        took = time.monotonic() - t
        assert took < STOP_GRACE_S, ("the shell had to kill the service", took)
        assert _files(state) == []
    finally:
        if held is not None:
            held.close()
        if p.poll() is None:
            _kill_own(p.pid)
            p.wait(10)
