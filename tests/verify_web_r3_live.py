"""Focused re-check of RW1-RW6: live servers.

Expectations F4-F8 and F10-F12 were written
and committed before these tests ran. A confirmed defect is a strict xfail named with its
``RW`` id.

Every server is a real ``aeroforge-server`` subprocess on a free port in 47760-47779, bound to
127.0.0.1 only, and stopped in a ``finally`` (SIGTERM, then SIGKILL after 20 s). Requests go
over raw sockets (uvicorn uses h11 here: ``httptools`` is not installed), so request targets
are exactly what is written. No token is ever printed: assertions compare values.
"""

from __future__ import annotations

import base64
import contextlib
import json
import os

try:
    import pty  # needs termios: POSIX only; the tests that use a terminal are posix_only
except ImportError:
    pty = None  # type: ignore[assignment]
import re
import select
import signal
import socket
import stat
import subprocess
import threading
import time
from pathlib import Path

import pytest
from _live_server import run_server, start_server, stop_server
from _worker_ports import describe, worker_ports

from aeroforge.server.cli import bind_listener, default_ui_dir
from aeroforge.server.security import mint_launch_code

ROOT = Path(__file__).resolve().parents[1]
POSIX = os.name != "nt"
PORTS = worker_ports(47760, 47780)
DEV = "http://127.0.0.1:47611"
MARK = "R3PROJMARK"

posix_only = pytest.mark.skipif(
    not POSIX, reason="POSIX-only mechanism: file modes, pty terminals and SIGTERM/SIGKILL")


def _free_port(exclude: tuple[int, ...] = ()) -> int:
    for p in PORTS:
        if p in exclude:
            continue
        try:
            s = bind_listener(p)
        except OSError:
            continue
        s.close()
        return p
    pytest.skip(f"no free port in {describe(PORTS)}")


def _read_response(s: socket.socket) -> bytes:
    buf = b""
    while True:
        try:
            c = s.recv(65536)
        except (TimeoutError, ConnectionResetError):
            break
        if not c:
            break
        buf += c
        head, sep, rest = buf.partition(b"\r\n\r\n")
        if sep:
            m = re.search(rb"content-length: *(\d+)", head, re.I)
            if m and len(rest) >= int(m.group(1)):
                break
            if head.startswith(b"HTTP/1.1 101"):  # the server keeps an upgraded socket open
                break
    return buf


def req(port: int, method: str, target: str, headers: dict[str, str] | None = None,
        body: bytes | None = None, host: str | None = None,
        timeout: float = 10.0) -> tuple[int, dict[str, str], bytes]:
    lines = [f"{method} {target} HTTP/1.1", f"Host: {host or f'127.0.0.1:{port}'}",
             "Connection: close"]
    for k, v in (headers or {}).items():
        lines.append(f"{k}: {v}")
    if body is not None:
        lines.append(f"Content-Length: {len(body)}")
    s = socket.create_connection(("127.0.0.1", port), timeout=timeout)
    try:
        s.sendall(("\r\n".join(lines) + "\r\n\r\n").encode("latin-1") + (body or b""))
        out = _read_response(s)
    finally:
        s.close()
    head, _, rest = out.partition(b"\r\n\r\n")
    hl = head.decode("latin-1").split("\r\n")
    status = int(hl[0].split(" ", 2)[1]) if hl and hl[0].startswith("HTTP/") else -1
    hdrs: dict[str, str] = {}
    for ln in hl[1:]:
        k, _, v = ln.partition(":")
        hdrs[k.strip().lower()] = v.strip()
    return status, hdrs, rest


class KeepAliveClient:
    """Raw HTTP/1.1 requests over one persistent connection, reopened only when the server
    closes it (``Connection: close`` in a response, or end of stream).

    :func:`req` opens a connection per request, and each one it closes stays in TIME_WAIT for
    a while, holding a port of the dynamic range (16,384 ports on the Windows runners). On
    both Windows runners, a loop of new connections ran out of ports after about 16,000
    requests: ``connect`` failed with WinError 10048. Neither the server nor the client
    leaked a handle. In a suite shard, where other tests share the runner's ports, test_f12's
    ~2,200 connections once ended with WinError 10055 (issue #268). The request bytes
    are the same as :func:`req`'s except ``Connection: close``, so request targets are still
    exactly what is written. ``opened`` counts the connections made."""

    def __init__(self, port: int, timeout: float = 10.0):
        self.port, self.timeout = port, timeout
        self.opened = 0
        self._s: socket.socket | None = None
        self._buf = b""

    def close(self) -> None:
        if self._s is not None:
            self._s.close()
        self._s, self._buf = None, b""

    def __enter__(self) -> KeepAliveClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _recv(self) -> bytes:
        assert self._s is not None
        c = self._s.recv(65536)
        if not c:
            raise ConnectionResetError("the server closed the connection")
        return c

    def request(self, method: str, target: str, headers: dict[str, str] | None = None,
                body: bytes | None = None) -> tuple[int, dict[str, str], bytes]:
        lines = [f"{method} {target} HTTP/1.1", f"Host: 127.0.0.1:{self.port}"]
        lines += [f"{k}: {v}" for k, v in (headers or {}).items()]
        if body is not None:
            lines.append(f"Content-Length: {len(body)}")
        data = ("\r\n".join(lines) + "\r\n\r\n").encode("latin-1") + (body or b"")
        reused = self._s is not None
        if self._s is None:
            self._s = socket.create_connection(("127.0.0.1", self.port), timeout=self.timeout)
            self.opened += 1
        try:
            self._s.sendall(data)
            while b"\r\n\r\n" not in self._buf:
                self._buf += self._recv()
        except (ConnectionResetError, BrokenPipeError, ConnectionAbortedError):
            retry = reused and not self._buf
            self.close()
            if retry:  # an idle connection the server had already closed
                return self.request(method, target, headers, body)
            raise
        head, _, self._buf = self._buf.partition(b"\r\n\r\n")
        hl = head.decode("latin-1").split("\r\n")
        status = int(hl[0].split(" ", 2)[1])
        hdrs: dict[str, str] = {}
        for ln in hl[1:]:
            k, _, v = ln.partition(":")
            hdrs[k.strip().lower()] = v.strip()
        if "chunked" in hdrs.get("transfer-encoding", "").lower():
            raise AssertionError(f"unexpected chunked response to {method} {target}")
        n = 0 if method == "HEAD" or status in (204, 304) else int(hdrs["content-length"])
        while len(self._buf) < n:
            self._buf += self._recv()
        out, self._buf = self._buf[:n], self._buf[n:]
        if hdrs.get("connection", "").lower() == "close":
            self.close()
        return status, hdrs, out


def test_keep_alive_does_not_retry_a_partial_response(monkeypatch):
    from unittest.mock import Mock

    conn = Mock()
    conn.recv.side_effect = [b"HTTP/1.1 200 OK\r\n", b""]
    reconnect = Mock(side_effect=AssertionError("retried a partial response"))
    monkeypatch.setattr(socket, "create_connection", reconnect)
    with KeepAliveClient(0) as client:
        client._s = conn
        with pytest.raises(ConnectionResetError):
            client.request("GET", "/")
        conn.close.assert_called_once()
        reconnect.assert_not_called()



class Server:
    """A live ``aeroforge-server``. ``stdout`` is a log file unless ``tty`` is set, in which
    case stdout and stderr are a pseudo-terminal (as under ``script`` or a terminal)."""

    def __init__(self, tmp: Path, tag: str, *args: str, port: int | None = None,
                 state: Path | None = None, tty: bool = False, wait: bool = True):
        self.port = port or _free_port()
        self.state = state or tmp / f"state-{tag}"
        self.log = tmp / f"server-{tag}.log"
        self.tty_out = b""
        env = {k: v for k, v in os.environ.items() if not k.startswith("AEROFORGE_")}
        env["AEROFORGE_STATE_DIR"] = str(self.state)
        cmd = ("--port", self.port, "--home", tmp / f"home-{tag}", *args)
        self._master = None
        if tty:
            master, slave = pty.openpty()
            self.proc = start_server(*cmd, stdout=slave, stderr=slave, env=env, cwd=tmp)
            os.close(slave)
            self._master = master
            self._reader = threading.Thread(target=self._drain, daemon=True)
            self._reader.start()
            self._fh = None
        else:
            self._fh = self.log.open("wb")
            self.proc = start_server(*cmd, stdout=self._fh, stderr=subprocess.STDOUT,
                                     env=env, cwd=tmp)
        self.tfile = self.state / "server" / f"api-token-{self.port}"
        self.lfile = self.state / "server" / f"launch-url-{self.port}"
        self.ofile = self.state / "server" / f"ui-origin-{self.port}"
        self.token = ""
        if wait:
            self.wait_ready()

    def _drain(self) -> None:
        while True:
            try:
                r, _, _ = select.select([self._master], [], [], 0.2)
                if r:
                    data = os.read(self._master, 65536)
                    if not data:
                        return
                    self.tty_out += data
            except OSError:
                return

    def output(self) -> str:
        if self._master is not None:
            return self.tty_out.decode("utf-8", "replace")
        return self.log.read_text()

    def wait_ready(self) -> None:
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                raise AssertionError("server exited early: " + self.output()[-300:])
            if self.tfile.exists():
                with contextlib.suppress(OSError):
                    if req(self.port, "GET", "/api/health")[0] == 200:
                        self.token = self.tfile.read_text().strip()
                        return
            time.sleep(0.1)
        self.stop()
        raise AssertionError("server did not start")

    def auth(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}

    def exchange(self, code: str, origin: str | None) -> tuple[int, bytes]:
        h = {"Content-Type": "application/json"}
        if origin:
            h["Origin"] = origin
        st, _, body = req(self.port, "POST", "/api/auth/exchange", h,
                          json.dumps({"code": code}).encode())
        return st, body

    def stop(self, sig: int = signal.SIGTERM) -> None:
        stop_server(self.proc, sig)  # on Windows: the parent-pipe close (no graceful signal)
        if self._fh:
            self._fh.close()
        if self._master is not None:
            time.sleep(0.3)
            with contextlib.suppress(OSError):
                os.close(self._master)
            self._master = None


def _code(link: str) -> str:
    m = re.fullmatch(r"http://[^/]+/#launch=([A-Za-z0-9_-]{75})", link.strip())
    assert m, "not a launch link"
    return m.group(1)


def _dist(tmp: Path) -> Path:
    dist = tmp / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "sub").mkdir()
    (dist / "index.html").write_text("<!doctype html><title>ui</title><p>INDEX</p>")
    (dist / "assets" / "app.js").write_text("console.log(1)")
    (dist / "sub" / "index.html").write_text("<p>SUB</p>")
    (dist / "lockdir").mkdir()
    (dist / "lockdir" / "f.js").write_text("locked")
    return dist


# =========================================================================================
# F4 — restart: a code from before a restart is dead after it
# =========================================================================================
def test_f4_codes_from_before_a_restart_are_refused_after_it(tmp_path):
    state = tmp_path / "state"
    a = Server(tmp_path, "a", "--no-serve-ui", state=state)
    port = a.port
    try:
        unused = a.lfile.read_text().strip()
        spare = mint_launch_code(a.token)  # as `aeroforge ui` would, offline
        used = mint_launch_code(a.token)
        assert a.exchange(used, DEV)[0] == 200
    finally:
        a.stop()
    b = Server(tmp_path, "b", "--no-serve-ui", state=state, port=port)
    try:
        assert b.token != a.token
        for code in (_code(unused), spare, used):
            assert b.exchange(code, DEV)[0] == 401
        assert b.exchange(_code(b.lfile.read_text()), DEV)[0] == 200  # control
    finally:
        b.stop()


# =========================================================================================
# F5 — RW2: the launch-link file
# =========================================================================================
@posix_only
def test_f5_link_file_mode_content_and_removal(tmp_path):
    s = Server(tmp_path, "f5", "--no-serve-ui")
    try:
        out = s.output()
        assert "#launch=" not in out and s.token not in out and str(s.lfile) in out
        assert stat.S_IMODE(s.lfile.stat().st_mode) == 0o600
        assert stat.S_IMODE(s.lfile.parent.stat().st_mode) == 0o700
        assert s.lfile.stat().st_uid == os.getuid() and s.lfile.stat().st_nlink == 1
        text = s.lfile.read_text()
        assert re.fullmatch(r"http://127\.0\.0\.1:47611/#launch=[A-Za-z0-9_-]{75}\n", text)
        assert s.token not in text
    finally:
        s.stop()
    assert not s.lfile.exists() and not s.tfile.exists() and not s.ofile.exists()


@posix_only
@pytest.mark.parametrize("kind", ["symlink", "hardlink"])
def test_f5_planted_link_at_the_path_is_replaced_not_written_through(tmp_path, kind):
    port = _free_port()
    state = tmp_path / "state"
    (state / "server").mkdir(parents=True)
    os.chmod(state / "server", 0o777)  # a too-open pre-existing directory is tightened
    target = tmp_path / "victim.txt"
    target.write_text("VICTIM")
    lf = state / "server" / f"launch-url-{port}"
    if kind == "symlink":
        lf.symlink_to(target)
    else:
        os.link(target, lf)
    s = Server(tmp_path, "plant", "--no-serve-ui", port=port, state=state)
    try:
        assert target.read_text() == "VICTIM" and target.stat().st_nlink == 1
        assert not lf.is_symlink() and lf.stat().st_nlink == 1
        assert stat.S_IMODE(lf.stat().st_mode) == 0o600
        assert stat.S_IMODE((state / "server").stat().st_mode) == 0o700
        assert s.exchange(_code(lf.read_text()), DEV)[0] == 200
    finally:
        s.stop()
    assert target.read_text() == "VICTIM"


@posix_only
def test_f5_unremovable_thing_at_the_path_fails_closed(tmp_path):
    """A directory planted at launch-url-<port>: the server exits before serving and removes
    its token file (fail closed)."""
    port = _free_port()
    state = tmp_path / "state"
    (state / "server" / f"launch-url-{port}").mkdir(parents=True)
    s = Server(tmp_path, "dir", "--no-serve-ui", port=port, state=state, wait=False)
    try:
        assert s.proc.wait(60) != 0
    finally:
        s.stop()
    assert not s.tfile.exists()
    assert "#launch=" not in s.output()
    with contextlib.suppress(OSError):
        bind_listener(port).close()  # the port is free again: nothing kept serving


# =========================================================================================
# F6 — RW2: a terminal gets the link, and no file is written
# =========================================================================================
@posix_only
def test_f6_terminal_gets_the_link_and_no_file(tmp_path):
    s = Server(tmp_path, "tty", "--no-serve-ui", tty=True)
    try:
        deadline = time.monotonic() + 10
        while "#launch=" not in s.output() and time.monotonic() < deadline:
            time.sleep(0.1)
        out = s.output()
        m = re.search(r"http://127\.0\.0\.1:47611/#launch=([A-Za-z0-9_-]{75})", out)
        assert m and s.token not in out
        assert not s.lfile.exists()
        assert s.exchange(m.group(1), DEV)[0] == 200
        assert s.exchange(m.group(1), DEV)[0] == 401
    finally:
        s.stop()


# =========================================================================================
# F7 — RW2: crash leftovers and concurrent servers
# =========================================================================================
@posix_only
def test_f7_crash_leaves_a_dead_link_behind(tmp_path):
    state = tmp_path / "state"
    a = Server(tmp_path, "crash", "--no-serve-ui", state=state)
    port = a.port
    stale = a.lfile.read_text()
    a.stop(signal.SIGKILL)
    assert a.lfile.exists() and a.tfile.exists()  # no cleanup after SIGKILL (fact)
    # a terminal server on the same port does not rewrite the file: the stale one stays,
    # but its code is dead (MAC under the dead token)
    b = Server(tmp_path, "after", "--no-serve-ui", state=state, port=port, tty=True)
    try:
        assert b.lfile.read_text() == stale
        assert b.exchange(_code(stale), DEV)[0] == 401
    finally:
        b.stop()
    assert not b.lfile.exists()  # removed at the next shutdown


@posix_only
def test_f7_two_servers_on_two_ports_keep_separate_files(tmp_path):
    state = tmp_path / "state"
    a = Server(tmp_path, "p1", "--no-serve-ui", state=state)
    try:
        b = Server(tmp_path, "p2", "--no-serve-ui", state=state, port=_free_port((a.port,)))
        try:
            la, lb = a.lfile.read_text(), b.lfile.read_text()
            assert la != lb
            a.stop()
            assert not a.lfile.exists() and b.lfile.read_text() == lb
            assert b.exchange(_code(lb), DEV)[0] == 200
            assert b.exchange(_code(la), DEV)[0] == 401  # a's code is not b's
        finally:
            b.stop()
    finally:
        a.stop()


# =========================================================================================
# F8 — shutdown cleanup of an old server vs. a newer server on the same port
# =========================================================================================
class _Overlap:
    """Server A (served UI) is told to stop while a client holds an unfinished, token-free
    request (a UI-Origin exchange whose body never completes). uvicorn has closed A's listener,
    so B starts on the same port with the same state directory. Then the client lets go and A
    finishes its shutdown and its cleanup."""

    def __init__(self, tmp: Path) -> None:
        dist = _dist(tmp)
        self.state = tmp / "state"
        self.a = Server(tmp, "old", "--ui-dir", str(dist), state=self.state)
        self.port = self.a.port
        self.b: Server | None = None
        self.hold = socket.create_connection(("127.0.0.1", self.port), timeout=10)
        self.hold.sendall(
            (f"POST /api/auth/exchange HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n"
             f"Origin: http://127.0.0.1:{self.port}\r\nContent-Type: application/json\r\n"
             "Content-Length: 100\r\n\r\n{").encode())
        time.sleep(0.5)
        self.a.proc.send_signal(signal.SIGTERM)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:  # wait until A's listener is gone
            try:
                bind_listener(self.port).close()
                break
            except OSError:
                time.sleep(0.05)
        self.a_alive_when_b_started = self.a.proc.poll() is None
        self.b = Server(tmp, "new", "--ui-dir", str(dist), state=self.state, port=self.port)
        self.b_link_before = self.b.lfile.read_text()
        self.b_origin_before = self.b.ofile.read_text()
        self.hold.close()
        self.a.proc.wait(30)
        time.sleep(0.3)

    def close(self) -> None:
        with contextlib.suppress(OSError):
            self.hold.close()
        if self.b:
            self.b.stop()
        self.a.stop()


@pytest.fixture
def overlap(tmp_path):
    o = _Overlap(tmp_path)
    try:
        yield o
    finally:
        o.close()


@posix_only
def test_f8_fact_an_unauthenticated_client_holds_shutdown_open(overlap):
    """Facts behind RW7: A was still alive (draining) when B bound the port and started,
    and B's token file survives A's cleanup (it is content-checked)."""
    assert overlap.a_alive_when_b_started
    assert overlap.b_origin_before.strip() == f"http://127.0.0.1:{overlap.port}"
    assert overlap.b.tfile.read_text().strip() == overlap.b.token
    assert req(overlap.port, "GET", "/api/projects", overlap.b.auth())[0] == 200  # B serves


@posix_only
def test_f8_rw7_old_cleanup_spares_the_newer_servers_files(overlap):
    gone = [f.name for f in (overlap.b.ofile, overlap.b.lfile) if not f.exists()]
    assert not gone, f"A's cleanup deleted B's files: {gone}"


@posix_only
def test_f8_rw7_aeroforge_ui_never_hands_a_squattable_code(overlap, monkeypatch):
    import webbrowser

    from aeroforge.cli import _open_ui

    monkeypatch.delenv("AEROFORGE_AGENT_CONTEXT", raising=False)
    monkeypatch.setattr(webbrowser, "open", lambda *a, **k: True)
    assert _open_ui(overlap.port, overlap.state) == 0
    page = (overlap.state / "server" / f"open-ui-{overlap.port}.html").read_text()
    m = re.search(r'location\.replace\("(http://[^"]+)/#launch=([A-Za-z0-9_-]{75})"\)', page)
    assert m
    origin, code = m.group(1), m.group(2)
    # the squatter on `origin` reads the fragment and redeems it with its own Origin
    squattable = origin != f"http://127.0.0.1:{overlap.port}" and \
        overlap.b.exchange(code, origin)[0] == 200
    assert not squattable, f"`aeroforge ui` sent the code to {origin}, and B redeemed it"


# =========================================================================================
# F10 — RW3: which mode a server starts in
# =========================================================================================
def test_f10_no_flags_serves_the_checkout_ui_when_it_qualifies(tmp_path):
    built = default_ui_dir()
    s = Server(tmp_path, "default")
    try:
        link = s.lfile.read_text().strip()
        out = s.output()
        if built is not None:  # web/dist built and owned (the case this run exercises)
            print("default mode: served", built)
            assert link.startswith(f"http://127.0.0.1:{s.port}/#launch=")
            assert f"Serving the built web UI from {built}" in out
            assert "separate UI server" not in out
            st, h, body = req(s.port, "GET", "/")
            assert st == 200 and b"<script" in body and "frame-ancestors 'none'" in \
                h["content-security-policy"]
        else:
            print("default mode: dev (web/dist not built or not qualifying)")
            assert link.startswith(f"{DEV}/#launch=") and "separate UI server" in out
        assert req(s.port, "GET", "/api/projects")[0] == 401
    finally:
        s.stop()


@pytest.mark.parametrize("args,origin", [
    (("--no-serve-ui",), DEV),
    (("--ui-origin", "http://127.0.0.1:5173"), "http://127.0.0.1:5173"),
])
def test_f10_dev_mode_flags(tmp_path, args, origin):
    s = Server(tmp_path, "dev", *args)
    try:
        assert s.lfile.read_text().startswith(f"{origin}/#launch=")
        out = s.output()
        assert "Serving the built web UI" not in out and "separate UI server" in out
        assert req(s.port, "GET", "/")[0] == 401  # nothing is public outside the API set
    finally:
        s.stop()


def test_f10_no_serve_ui_with_ui_dir_exits_2_before_any_state(tmp_path):
    port = _free_port()
    env = {k: v for k, v in os.environ.items() if not k.startswith("AEROFORGE_")}
    env["AEROFORGE_STATE_DIR"] = str(tmp_path / "state")
    r = run_server("--port", port, "--no-serve-ui", "--ui-dir", _dist(tmp_path),
                   capture_output=True, text=True, env=env, cwd=tmp_path, timeout=60)
    assert r.returncode == 2 and "exclude each other" in r.stderr
    assert not (tmp_path / "state").exists()


def test_f10_dev_mode_residual_is_documented():
    web = (ROOT / "docs" / "modules" / "web.md").read_text().lower()
    sec = (ROOT / "SECURITY.md").read_text().lower()
    for text in (web, sec):
        assert "squat" in text and "strictport" in text and "another os user" in text


# =========================================================================================
# F11 — RW4: every static error status carries the UI headers
# =========================================================================================
@pytest.fixture
def served(tmp_path):
    dist = _dist(tmp_path)
    s = Server(tmp_path, "served", "--ui-dir", str(dist))
    try:
        st, _, _ = req(s.port, "POST", "/api/projects",
                       {**s.auth(), "Content-Type": "application/json"},
                       json.dumps({"name": MARK}).encode())
        assert st == 201
        yield s
    finally:
        s.stop()


def _ui_headers_ok(h: dict[str, str]) -> list[str]:
    bad = []
    csp = h.get("content-security-policy", "")
    if not csp.endswith("frame-ancestors 'none'") or "script-src 'self'" not in csp:
        bad.append("csp")
    for k, v in (("x-content-type-options", "nosniff"), ("referrer-policy", "no-referrer"),
                 ("cross-origin-opener-policy", "same-origin"),
                 ("cross-origin-resource-policy", "same-origin")):
        if h.get(k) != v:
            bad.append(k)
    return bad


@posix_only
def test_f11_every_static_status_carries_the_ui_headers(served, tmp_path):
    # a directory without search permission: StaticFiles' stat fails with EACCES -> 503
    # (was 401; O17 fix maps PermissionError to 503 - retarget (implementer))
    os.chmod(tmp_path / "dist" / "lockdir", 0o000)
    try:
        cases = [
            ("GET", "/nope.js", {}, 404),
            ("HEAD", "/nope.js", {}, 404),
            ("GET", "/../secret", {}, 404),
            ("GET", "/a%00b", {}, 404),
            ("GET", "/" + "a" * 300, {}, 404),
            ("GET", "/lockdir/f.js", {}, 503),
            ("get", "/", {}, 405),
            ("POST", "/", served.auth(), 405),
            ("PUT", "/index.html", served.auth(), 405),
            ("DELETE", "/assets/app.js", served.auth(), 405),
            ("PATCH", "/", served.auth(), 405),
            ("GET", "/assets/app.js", {"Range": "bytes=abc"}, 400),
            ("GET", "/assets/app.js", {"Range": "bytes=9999-10000"}, 416),
            ("GET", "/sub", {}, 307),
        ]
        results = []
        for method, target, hdrs, want in cases:
            st, h, _ = req(served.port, method, target, hdrs)
            bad = _ui_headers_ok(h)
            if want >= 400 and h.get("cache-control") != "no-cache":
                bad.append("cache-control")
            results.append((method, target, st, want, bad))
        print("\n".join(f"{m} {t[:40]} -> {st} (want {w}) missing {b}"
                        for m, t, st, w, b in results))
        assert all(st == w and not b for _m, _t, st, w, b in results)
        st, h, _ = req(served.port, "GET", "/assets/app.js")
        etag = h["etag"]
        st, h, _ = req(served.port, "GET", "/assets/app.js", {"If-None-Match": etag})
        assert st == 304 and not _ui_headers_ok(h)
    finally:
        os.chmod(tmp_path / "dist" / "lockdir", 0o755)


# =========================================================================================
# F12 — absolute-form and other request-target forms, served UI, no token
# =========================================================================================
ROUTE_SAMPLE = {"{project}": "p", "{revision}": "r", "{experiment}": "e", "{run_id}": "x",
                "{report}": "rp", "{name:path}": "report.html"}
METHODS = ["GET", "HEAD", "POST", "PUT", "DELETE", "PATCH", "OPTIONS"]


def _api_paths(tmp: Path) -> list[str]:
    from aeroforge.server.app import create_app
    from aeroforge.service import AeroForgeService

    app = create_app(AeroForgeService(tmp / "home-routes"), token="z" * 43, port=47760,
                     ui_dir=_dist(tmp / "routes"))
    out = []
    for r in app.routes:
        p = getattr(r, "path", "")
        if p.startswith("/api/") or p == "/openapi.json":
            for k, v in ROUTE_SAMPLE.items():
                p = p.replace(k, v)
            out.append(p)
    return sorted(set(out))


def _no_data(s: Server, body: bytes) -> bool:
    return MARK.encode() not in body and s.token.encode() not in body


def test_f12_absolute_form_for_every_route_and_method(served, tmp_path):
    paths = _api_paths(tmp_path)
    assert len(paths) > 30
    # the project id of MARK, so that /api/projects/<id>/... routes would hold data
    st, _, body = req(served.port, "GET", "/api/projects", served.auth())
    pid = json.loads(body)[0]["id"]
    forms = [f"http://127.0.0.1:{served.port}{{}}", f"HTTP://127.0.0.1:{served.port}{{}}",
             f"https://127.0.0.1:{served.port}{{}}", "http://evil.example{}",
             f"http://localhost:{served.port}{{}}"]
    bad = []
    n = 0
    # one persistent connection for the ~2,200 requests, not one each (issue #268): what is
    # checked is how each request target is handled, and that does not depend on the connection
    with KeepAliveClient(served.port) as client:
        for p in paths:
            p = p.replace("/projects/p", f"/projects/{pid}")
            for form in forms:
                target = form.format(p)
                for m in METHODS:
                    body = b"{}" if m in ("POST", "PUT", "PATCH") else None
                    h = {"Content-Type": "application/json"} if body else {}
                    st, _, rb = client.request(m, target, h, body)
                    n += 1
                    public_ok = p in ("/api/health", "/openapi.json")
                    if not _no_data(served, rb) or (m != "OPTIONS" and st != 401
                                                    and not public_ok) or 200 <= st < 300:
                        bad.append((m, target, st))
    print(f"{n} absolute-form requests on {client.opened} connection(s), {len(bad)} unexpected")
    assert not bad, bad[:10]
    assert client.opened <= 5, f"{client.opened} connections for {n} requests: keep-alive lost"


TARGETS = [
    "*", "/api%2Fprojects", "/%61pi/projects", "/api/%70rojects", "//api/projects",
    "///api/projects", "/./api/projects", "/x/../api/projects", "/%2e%2e/api/projects",
    "/api/projects/../projects", "\\api\\projects", "/\\api/projects", "/api;/projects",
    "/api/projects;x", "/API/projects", "/Api/Projects", "api/projects", "/api/projects%00",
    "/api/projects?x=/", "/api/projects/", "/api/projects#x", "/api/projects%20",
    "/api//projects", "/%2Fapi/projects", "/api%5Cprojects", "/api/projects/.",
]


@pytest.mark.parametrize("method", ["GET", "HEAD", "POST", "OPTIONS"])
def test_f12_other_target_forms_never_return_data(served, method):
    bad = []
    for t in TARGETS:
        body = b"{}" if method == "POST" else None
        h = {"Content-Type": "application/json"} if body else {}
        try:
            st, _, rb = req(served.port, method, t, h, body)
        except OSError as e:
            bad.append((t, repr(e)))
            continue
        if not _no_data(served, rb) or (200 <= st < 300 and rb.strip().startswith(b"[")):
            bad.append((t, st))
    assert not bad, bad


def test_f12_options_star_and_connect_authority_form(served):
    for method, target in (("OPTIONS", "*"), ("CONNECT", f"127.0.0.1:{served.port}"),
                           ("CONNECT", "evil.example:443")):
        st, _, rb = req(served.port, method, target)
        assert _no_data(served, rb) and not 200 <= st < 300, (method, target, st)


def test_f12_websocket_absolute_form_is_refused_without_the_token(served):
    key = base64.b64encode(os.urandom(16)).decode()
    for target in (f"http://127.0.0.1:{served.port}/api/events", "/api/events",
                   f"ws://127.0.0.1:{served.port}/api/events", "//api/events", "/x"):
        st, _, _ = req(served.port, "GET", target, {
            "Upgrade": "websocket", "Connection": "Upgrade", "Sec-WebSocket-Version": "13",
            "Sec-WebSocket-Key": key, "Origin": f"http://127.0.0.1:{served.port}",
            "Sec-WebSocket-Protocol": "aeroforge.v1"})
        assert st != 101, target


def test_f12_websocket_absolute_form_with_the_token_reaches_no_route(served):
    """Control: with the token, the origin-form handshake succeeds (101) and the
    absolute-form one does not (no route), so the guard is what decides above."""
    key = base64.b64encode(os.urandom(16)).decode()
    proto = f"aeroforge.v1, aeroforge.token.{served.token}"
    base = {"Upgrade": "websocket", "Connection": "Upgrade", "Sec-WebSocket-Version": "13",
            "Sec-WebSocket-Key": key, "Origin": f"http://127.0.0.1:{served.port}",
            "Sec-WebSocket-Protocol": proto}
    st, h, _ = req(served.port, "GET", "/api/events", base, timeout=3)
    assert st == 101 and served.token not in json.dumps(h)
    st, h, _ = req(served.port, "GET", f"http://127.0.0.1:{served.port}/api/events", base,
                   timeout=3)
    assert st != 101 and served.token not in json.dumps(h)
