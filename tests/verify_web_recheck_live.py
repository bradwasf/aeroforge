"""Independent combined re-check (web + service): live servers.

Expectations C4, C10, C11, C13, C17 and C18 are in ``validation/reports/web-verification.md``
§6.1, written and committed before these tests ran. A confirmed defect is a strict xfail named
with its ``RW`` id.

Every server is a real ``aeroforge-server`` (and, for C18, a real Vite dev server) started here
on a free port in 47720-47739, bound to 127.0.0.1 only, and stopped in a ``finally``. Requests go
over raw sockets so header values and request targets are exactly what is written here. No token
is ever printed: assertions compare values, and failure messages show only status lines.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import socket
import stat
import subprocess
import threading
import time
from pathlib import Path

import pytest
from _live_server import start_server, start_tethered, stop_server, stop_tethered
from _worker_ports import describe, worker_ports

from aeroforge.server.cli import bind_listener

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web"
POSIX = os.name != "nt"
PORTS = worker_ports(47720, 47740)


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


def raw(port: int, data: bytes, timeout: float = 10.0) -> bytes:
    s = socket.create_connection(("127.0.0.1", port), timeout=timeout)
    try:
        s.sendall(data)
        buf = b""
        while True:
            try:
                c = s.recv(65536)
            except TimeoutError:
                break
            if not c:
                break
            buf += c
            head, sep, rest = buf.partition(b"\r\n\r\n")
            if sep:
                m = re.search(rb"content-length: *(\d+)", head, re.I)
                if m and len(rest) >= int(m.group(1)):
                    break
        return buf
    finally:
        s.close()


def req(port: int, method: str, target: str, headers: dict[str, str] | None = None,
        body: bytes | None = None, host: str | None = None) -> tuple[int, dict[str, str], bytes]:
    lines = [f"{method} {target} HTTP/1.1", f"Host: {host or f'127.0.0.1:{port}'}",
             "Connection: close"]
    for k, v in (headers or {}).items():
        lines.append(f"{k}: {v}")
    if body is not None:
        lines.append(f"Content-Length: {len(body)}")
    out = raw(port, ("\r\n".join(lines) + "\r\n\r\n").encode("latin-1") + (body or b""))
    head, _, rest = out.partition(b"\r\n\r\n")
    hl = head.decode("latin-1").split("\r\n")
    status = int(hl[0].split(" ", 2)[1]) if hl and hl[0].startswith("HTTP/") else -1
    hdrs: dict[str, str] = {}
    for ln in hl[1:]:
        k, _, v = ln.partition(":")
        hdrs[k.strip().lower()] = v.strip()
    return status, hdrs, rest


class Server:
    """A live ``aeroforge-server``; stdout goes to a file opened by this process (umask)."""

    def __init__(self, tmp: Path, tag: str, *args: str, port: int | None = None):
        self.port = port or _free_port()
        self.state = tmp / f"state-{tag}"
        self.log = tmp / f"server-{tag}.log"
        env = {k: v for k, v in os.environ.items() if not k.startswith("AEROFORGE_")}
        env["AEROFORGE_STATE_DIR"] = str(self.state)
        self._fh = self.log.open("wb")
        self.proc = start_server("--port", self.port, "--home", tmp / f"home-{tag}", *args,
                                 stdout=self._fh, stderr=subprocess.STDOUT, env=env, cwd=tmp)
        self.tfile = self.state / "server" / f"api-token-{self.port}"
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                raise AssertionError("server exited early: " + self.log.read_text()[-400:])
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

    def launch_link(self) -> str:
        """The start-up launch link the server published.

        RW2 retarget (implementer, web-verification.md §7): when stdout is not a terminal the
        server no longer prints the link; it prints the path of an owner-only file holding it.
        A link printed in the log is still taken from the log; otherwise that path is followed.
        """
        log = self.log.read_text()
        m = re.search(r"http://\S+/#launch=[A-Za-z0-9_-]+", log)
        if m:
            return m.group(0)
        f = self.state / "server" / f"launch-url-{self.port}"
        assert str(f) in log, "no launch link or launch-link file in the server output"
        if POSIX:
            assert stat.S_IMODE(f.stat().st_mode) == 0o600
        return f.read_text().strip()

    def printed_code(self) -> str:
        m = re.search(r"#launch=([A-Za-z0-9_-]+)", self.launch_link())
        assert m, "no launch link in the server output"
        return m.group(1)

    def log_code(self) -> str | None:
        """A launch code written in the server's log itself, if any (RW2 retarget)."""
        m = re.search(r"#launch=([A-Za-z0-9_-]+)", self.log.read_text())
        return m.group(1) if m else None

    def exchange(self, code: str, origin: str | None) -> tuple[int, bytes]:
        h = {"Content-Type": "application/json"}
        if origin:
            h["Origin"] = origin
        st, _, body = req(self.port, "POST", "/api/auth/exchange", h,
                          json.dumps({"code": code}).encode())
        return st, body

    def stop(self) -> None:
        stop_server(self.proc)  # SIGTERM on POSIX; on Windows the parent-pipe close (both graceful)
        self._fh.close()


@pytest.fixture
def server(tmp_path):
    # RW7 retarget (implementer, web-verification.md §9): these tests exercise the dev-mode
    # flow with the 47611 UI origin. With web/dist built, a plain server now serves its own UI
    # and accepts only its own origin, so dev mode is pinned explicitly (as `Live` in §7.2).
    s = Server(tmp_path, "plain", "--no-serve-ui")
    try:
        yield s
    finally:
        s.stop()


# =========================================================================================
# C10 — the launch code printed on stdout
# =========================================================================================
def test_c10_printed_code_never_the_token_and_redeemable_once(server):
    log = server.log.read_text()
    assert server.token not in log
    code = server.printed_code()
    assert len(code) == 75
    st, body = server.exchange(code, "http://127.0.0.1:47611")
    assert st == 200 and json.loads(body) == {"token": server.token}
    assert server.exchange(code, "http://127.0.0.1:47611")[0] == 401
    server.stop()
    assert server.token not in server.log.read_text()


def test_c10_fact_redirected_log_mode_and_forged_origin_redemption(server):
    """Evidence for RW2: a log redirected by a shell or supervisor gets the creator's umask
    (typically 022 → 0644, readable by other users). Any process that reads it within 300 s can
    redeem the printed code with a forged Origin; nothing ties the code to a browser.

    RW2 retarget (implementer, §7): the log mode fact still holds, but the log no longer holds a
    code. The code is in a 0600 file (checked by ``printed_code``); a process that can read that
    file (the same OS user, out of scope) can still redeem it with a forged Origin."""
    mode = stat.S_IMODE(server.log.stat().st_mode)
    umask = os.umask(0)
    os.umask(umask)
    assert mode == 0o666 & ~umask  # the server does not tighten its stdout file
    print(f"umask {umask:03o} → log mode {mode:03o}")
    assert server.log_code() is None  # RW2 retarget: no live code in a non-terminal log
    # a non-browser process: no token, forged UI Origin, code read from the log
    st, body = server.exchange(server.printed_code(), "http://localhost:47611")
    assert st == 200 and json.loads(body)["token"] == server.token


def _residual_text() -> str:
    web = (ROOT / "docs" / "modules" / "web.md").read_text()
    res = web[web.index("**Residual risks.**"):web.index("Covered by `tests/test_server_ui_auth.py`")]
    sec = (ROOT / "SECURITY.md").read_text()
    return (res + "\n" + sec[sec.index("Known limits"):]).lower()


def test_c10_printed_code_in_a_log_file_is_not_a_cross_user_credential(server):
    # RW2 retarget (implementer, §7): the code is looked up in the log itself. The original
    # called printed_code(), which asserted that the log holds a code; after the fix it holds
    # none, so a code that is not there cannot be redeemed from it.
    #
    # Tightened by the verifier (web-verification.md §8.4): the `documented` branch below used
    # to make this pass if the risk was documented instead of fixed. The docs now say the server
    # "never writes a live launch code to a log or pipe", which contains every keyword the branch
    # looked for, so the old `assert not redeemable or documented` held even with a live code
    # in the log (shown in §8.4 with a server forced to print). The docs promise the fix, so the
    # test now pins the fix itself.
    code = server.log_code()
    redeemable = code is not None and server.exchange(code, "http://127.0.0.1:47611")[0] == 200
    assert code is None and not redeemable
    text = _residual_text()
    assert "never writes a live launch code to a log" in text


# =========================================================================================
# C11 — a process holding the UI port receives the code
# =========================================================================================
def test_c11_fact_a_squatter_on_the_ui_port_gets_the_token(tmp_path):
    q = _free_port()
    squatter = bind_listener(q)  # another program already holds the UI port
    squatter.listen(1)
    s = Server(tmp_path, "squat", "--ui-origin", f"http://127.0.0.1:{q}")
    try:
        out = s.log.read_text()
        # RW2 retarget (implementer, §7): the link is read where the server published it
        assert s.launch_link().startswith(f"http://127.0.0.1:{q}/#launch=")  # no warning that the port is taken
        assert "in use" not in out.lower() and "warning" not in out.lower()
        # The browser delivers the fragment to whatever page answers on that origin, whose
        # script can read location.hash; it then redeems the code as a UI origin.
        st, body = s.exchange(s.printed_code(), f"http://127.0.0.1:{q}")
        assert st == 200 and json.loads(body)["token"] == s.token
    finally:
        s.stop()
        squatter.close()


def test_c11_ui_port_squatting_is_a_documented_residual():
    text = _residual_text()
    assert "port" in text and re.search(r"(squat|holds? the ui port|listens? on the ui port|"
                                        r"another (program|process) .*port)", text)


# =========================================================================================
# C4 — live race on the exchange
# =========================================================================================
def _race(fn, n: int) -> list:
    """Run ``fn`` in ``n`` threads released together by a barrier; return the results."""
    barrier = threading.Barrier(n)
    out: list = []
    lock = threading.Lock()

    def go():
        barrier.wait()
        r = fn()
        with lock:
            out.append(r)

    ts = [threading.Thread(target=go) for _ in range(n)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    return out


def test_c4_live_concurrent_exchanges_of_one_code(server):
    n = 24
    for _ in range(3):
        _, _, body = req(server.port, "POST", "/api/auth/launch-code", server.auth())
        code = json.loads(body)["code"]
        out = _race(lambda code=code: server.exchange(code, "http://127.0.0.1:47611")[0], n)
        assert sorted(out) == [200] + [401] * (n - 1), sorted(out)


# =========================================================================================
# C13 — the WebSocket token subprotocol
# =========================================================================================
def _ws_raw(port, origin, protocols, host=None):
    lines = [
        "GET /api/events HTTP/1.1", f"Host: {host or f'127.0.0.1:{port}'}", "Upgrade: websocket",
        "Connection: Upgrade", "Sec-WebSocket-Version: 13",
        "Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==",
        f"Sec-WebSocket-Protocol: {', '.join(protocols)}",
    ]
    if origin:
        lines.append(f"Origin: {origin}")
    s = socket.create_connection(("127.0.0.1", port), timeout=5)
    try:
        s.sendall(("\r\n".join(lines) + "\r\n\r\n").encode())
        buf = b""
        with contextlib.suppress(TimeoutError):
            while b"\r\n\r\n" not in buf:
                c = s.recv(4096)
                if not c:
                    break
                buf += c
        return buf
    finally:
        s.close()


def test_c13_subprotocol_token_is_never_echoed_or_logged(server):
    protos = ["aeroforge.v1", f"aeroforge.token.{server.token}"]
    ok = _ws_raw(server.port, "http://127.0.0.1:47611", protos)
    head = ok.split(b"\r\n\r\n", 1)[0].decode("latin-1")
    assert head.startswith("HTTP/1.1 101")
    sel = [ln.split(":", 1)[1].strip() for ln in head.split("\r\n")
           if ln.lower().startswith("sec-websocket-protocol:")]
    assert sel == ["aeroforge.v1"]
    assert server.token not in head
    # token first, v1 second: still only v1 is selected
    head2 = _ws_raw(server.port, None, list(reversed(protos))).decode("latin-1")
    assert head2.startswith("HTTP/1.1 101") and server.token not in head2
    # foreign origin: refused, nothing echoed
    bad = _ws_raw(server.port, "http://evil.example", protos).decode("latin-1")
    assert bad.startswith("HTTP/1.1 403") and server.token not in bad
    time.sleep(0.5)
    server.stop()
    log = server.log.read_text()
    assert "WebSocket" in log or "websocket" in log.lower()
    assert server.token not in log


# =========================================================================================
# C17 — static UI serving (--ui-dir)
# =========================================================================================
SECRET = "VERIFY-RECHECK-OUTSIDE-SECRET"
SHADOW = "VERIFY-RECHECK-SHADOW-MARKER"


@pytest.fixture
def served(tmp_path):
    outside = tmp_path / "secret.txt"
    outside.write_text(SECRET)
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<!doctype html><title>ui</title><p>INDEX</p>")
    (dist / "assets" / "app.js").write_text("console.log(1)")
    (dist / "assets" / "app.css").write_text("p{}")
    (dist / "openapi.json").write_text(SHADOW)
    (dist / "api").mkdir()
    (dist / "api" / "health").write_text(SHADOW)
    (dist / "api" / "projects").mkdir()
    (dist / "api" / "projects" / "index.html").write_text(SHADOW)
    (dist / "api" / "nothere").write_text(SHADOW)
    (dist / "link").symlink_to(outside)
    (dist / "dirlink").symlink_to(tmp_path)
    s = Server(tmp_path, "served", "--ui-dir", str(dist))
    try:
        st, _, _ = req(s.port, "POST", "/api/projects",
                       {**s.auth(), "Content-Type": "application/json"},
                       json.dumps({"name": "PROJMARK"}).encode())
        assert st == 201
        yield s
    finally:
        s.stop()


UI_HEADERS = {
    "x-content-type-options": "nosniff",
    "referrer-policy": "no-referrer",
    "cross-origin-opener-policy": "same-origin",
}


def _assert_ui_headers(h: dict[str, str], port: int):
    assert h.get("content-security-policy", "").endswith("frame-ancestors 'none'"), h
    assert "script-src 'self';" in h["content-security-policy"]
    assert f"ws://127.0.0.1:{port}" in h["content-security-policy"]
    for k, v in UI_HEADERS.items():
        assert h.get(k) == v, (k, h.get(k))


def test_c17_files_types_and_headers(served):
    p = served.port
    for target, ctype in (("/", "text/html"), ("/index.html", "text/html"),
                          ("/assets/app.js", "text/javascript"), ("/assets/app.css", "text/css")):
        st, h, _ = req(p, "GET", target)
        assert st == 200 and h["content-type"].startswith(ctype), (target, st, h.get("content-type"))
        _assert_ui_headers(h, p)
    st, h, body = req(p, "HEAD", "/")
    assert st == 200 and body == b""


@pytest.mark.parametrize("target", ["/nope.js", "/../secret.txt", "/deep/nope/"])
def test_c17_static_404s_carry_the_ui_headers(served, target):
    st, h, _ = req(served.port, "GET", target)
    assert st == 404
    _assert_ui_headers(h, served.port)


TRAVERSALS = [
    "/../secret.txt", "/%2e%2e/secret.txt", "/%2E%2E/secret.txt", "/%252e%252e/secret.txt",
    "/..%2fsecret.txt", "/..%2Fsecret.txt", "/..%5csecret.txt", "/..\\secret.txt",
    "/assets/../../secret.txt", "/assets/%2e%2e/%2e%2e/secret.txt", "/assets/..%2f..%2fsecret.txt",
    "/.%2e/secret.txt", "/%2e%2e%2fsecret.txt", "/link", "/link/", "/dirlink/secret.txt",
    "/dirlink", "/assets/%2e%2e/link", "/%c0%ae%c0%ae/secret.txt", "/..%c0%afsecret.txt",
    "/..;/secret.txt", "/assets/app.js/../../secret.txt",
]


@pytest.mark.parametrize("target", TRAVERSALS)
def test_c17_no_traversal_or_symlink_escape(served, target):
    st, _, body = req(served.port, "GET", target)
    assert SECRET.encode() not in body, (target, st)
    assert st in (400, 404), (target, st)


def test_c17_absolute_and_nul_paths(served, tmp_path):
    for target in (f"/{tmp_path}/secret.txt", f"//{tmp_path}/secret.txt", "/%00", "/index.html%00",
                   "/assets/app.js%00.html", "/%2fetc%2fpasswd", "//etc/passwd"):
        st, _, body = req(served.port, "GET", target)
        assert SECRET.encode() not in body and b"root:" not in body, (target, st)
        assert st in (400, 404), (target, st)


def test_c17_api_routes_are_never_shadowed_by_files(served):
    p = served.port
    st, _, body = req(p, "GET", "/openapi.json")
    assert st == 200 and SHADOW.encode() not in body and b'"openapi"' in body
    st, _, body = req(p, "GET", "/api/health")
    assert st == 200 and SHADOW.encode() not in body and b'"status"' in body
    st, _, body = req(p, "GET", "/api/projects", served.auth())
    assert st == 200 and b"PROJMARK" in body and SHADOW.encode() not in body
    # unknown /api/... paths are not public and not static without the token
    for target in ("/api/nothere", "/api/projects/", "/api", "/api/"):
        st, _, body = req(p, "GET", target)
        assert st == 401 and SHADOW.encode() not in body, (target, st)


def test_c17_fact_api_prefixed_static_file_with_the_token(served):
    """Observation (not a defect): with the token, an unknown ``/api/<x>`` falls through to the
    static mount, so a file at ``dist/api/<x>`` would be served. A real build has no ``api/``."""
    st, _, body = req(served.port, "GET", "/api/nothere", served.auth())
    print("GET /api/nothere with token →", st, "static file" if SHADOW.encode() in body else "")
    assert not (WEB / "dist" / "api").exists() if (WEB / "dist").exists() else True


@pytest.mark.parametrize("target", ["//api/projects", "/./api/projects", "/API/projects",
                                    "/api/../api/projects", "/%61pi/projects", "/api%2fprojects",
                                    "//api//projects", "/.//api/projects", "/assets/../api/projects"])
def test_c17_path_variants_never_reach_api_data_without_the_token(served, target):
    st, _, body = req(served.port, "GET", target)
    assert b"PROJMARK" not in body, (target, st)
    assert st != 500, target


def test_c17_static_is_host_checked_and_only_get_is_public(served):
    p = served.port
    for host in (f"rebind.example:{p}", f"127.0.0.1.:{p}", "127.0.0.1:47611x"):
        st, _, body = req(p, "GET", "/", host=host)
        assert st == 421 and b"INDEX" not in body, host
    for m in ("POST", "PUT", "DELETE", "PATCH"):
        st, _, _ = req(p, m, "/", {"Content-Type": "application/json"}, b"{}")
        assert st == 401, m
    # the served origin is a UI origin; the static WebSocket path is refused
    st, _, _ = req(p, "GET", "/api/projects", {**served.auth(), "Origin": f"http://127.0.0.1:{p}"})
    assert st == 200
    head = _ws_raw(p, f"http://127.0.0.1:{p}", ["aeroforge.v1", f"aeroforge.token.{served.token}"])
    assert head.startswith(b"HTTP/1.1 101")


def test_c17_launch_origin_is_the_served_origin(served):
    # RW2 retarget (implementer, §7): the link is read where the server published it
    assert served.launch_link().startswith(f"http://127.0.0.1:{served.port}/#launch=")
    f = served.state / "server" / f"ui-origin-{served.port}"
    assert f.read_text().strip() == f"http://127.0.0.1:{served.port}"
    if POSIX:
        assert stat.S_IMODE(f.stat().st_mode) == 0o600
    served.stop()
    assert not f.exists() and not served.tfile.exists()


# =========================================================================================
# C18 — the Vite dev server in front of the API
# =========================================================================================
@pytest.fixture
def vite(tmp_path):
    # Vite's own entry script, run by node: node_modules/.bin/vite is a POSIX shell shim on
    # Windows (npm adds vite.cmd beside it), which CreateProcess cannot start
    vite_js = WEB / "node_modules" / "vite" / "bin" / "vite.js"
    node = shutil.which("node")
    if not vite_js.exists() or node is None:
        pytest.fail("web/node_modules missing: run `npm ci` in web/ (C18 needs Vite)")
    v = _free_port()
    api = Server(tmp_path, "vite-api", "--ui-origin", f"http://127.0.0.1:{v}",
                 port=_free_port(exclude=(v,)))
    log = (tmp_path / "vite.log").open("wb")
    env = {**os.environ, "AEROFORGE_API_ORIGIN": f"http://127.0.0.1:{api.port}"}
    # tethered: Vite and its node/esbuild children end with this process even if it is killed
    proc = start_tethered([node, vite_js, "--host", "127.0.0.1", "--port", v, "--strictPort"],
                          cwd=WEB, stdout=log, stderr=subprocess.STDOUT, env=env)
    try:
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            assert proc.poll() is None, (tmp_path / "vite.log").read_text()[-500:]
            with contextlib.suppress(OSError):
                if req(v, "GET", "/")[0] == 200:
                    break
            time.sleep(0.2)
        else:
            raise AssertionError("vite did not start")
        yield v, api
    finally:
        stop_tethered(proc)
        log.close()
        api.stop()


def test_c18_vite_blocks_rebinding_and_grants_no_cors(vite):
    v, api = vite
    ui = f"http://127.0.0.1:{v}"
    st, _, body = req(v, "GET", "/")
    assert st == 200 and b"Content-Security-Policy" in body
    for target in ("/", "/api/health", "/api/projects", "/@fs/etc/passwd", "/src/main.tsx"):
        st, _, body = req(v, "GET", target, api.auth(), host=f"rebind.example:{v}")
        assert st == 403 and b"PROJMARK" not in body and b"root:" not in body, (target, st)
    # no CORS grant from Vite itself
    st, h, _ = req(v, "GET", "/", {"Origin": "http://evil.example"})
    assert "access-control-allow-origin" not in h
    st, h, _ = req(v, "OPTIONS", "/api/projects", {
        "Origin": "http://evil.example", "Access-Control-Request-Method": "GET",
        "Access-Control-Request-Headers": "authorization"})
    assert "access-control-allow-origin" not in h, h
    # the proxy forwards Origin and Host unchanged: the API decides
    assert req(v, "GET", "/api/projects", api.auth())[0] == 200
    assert req(v, "GET", "/api/projects", {**api.auth(), "Origin": ui})[0] == 200
    assert req(v, "GET", "/api/projects", {**api.auth(), "Origin": "http://evil.example"})[0] == 403
    assert req(v, "GET", "/api/projects", {**api.auth(), "Origin": f"http://127.0.0.1:{api.port}"})[0] == 403
    # localhost:<v> is allowed by Vite but not on this API's list (only 127.0.0.1:<v> was given)
    assert req(v, "GET", "/api/projects", api.auth(), host=f"localhost:{v}")[0] == 421
    # the exchange through the proxy: a UI Origin redeems, a foreign one cannot
    code = api.printed_code()
    h = {"Content-Type": "application/json"}
    b = json.dumps({"code": code}).encode()
    assert req(v, "POST", "/api/auth/exchange", {**h, "Origin": "http://evil.example"}, b)[0] == 403
    st, _, body = req(v, "POST", "/api/auth/exchange", {**h, "Origin": ui}, b)
    assert st == 200 and json.loads(body)["token"] == api.token


def _at_fs(path: Path) -> str:
    """Vite's ``/@fs/`` URL of an absolute path: ``/@fs/Users/...`` on POSIX, ``/@fs/C:/...``
    on Windows (not ``/@fsC:\\...``, which is no path there)."""
    return "/@fs/" + path.as_posix().lstrip("/")


def test_c18_vite_fs_outside_root_is_denied(vite):
    v, _ = vite
    for target in ("/@fs/etc/passwd", _at_fs(ROOT / "pyproject.toml"), "/../pyproject.toml",
                   "/%2e%2e/pyproject.toml", "/.env", _at_fs(ROOT / ".venv" / "pyvenv.cfg")):
        st, _, body = req(v, "GET", target)
        assert b"root:" not in body and b"[project]" not in body and b"home =" not in body, (target, st)
