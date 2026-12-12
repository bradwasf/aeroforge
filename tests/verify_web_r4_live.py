"""Independent re-check of RW7-RW8 (round 4), live servers.

Expectations E1-E9 are in ``validation/reports/web-verification.md`` §10.1, written and committed
before these tests ran. Every server is a real ``aeroforge-server`` started here on a free port in
47800-47819 (checked by binding it first), bound to 127.0.0.1 only and stopped in a ``finally``.
47610 and 47611 are never bound: "47611" below is only an ``Origin`` header value. No token is
printed: assertions compare values and failure messages show status lines only.

Served-mode coverage restored here (§9.2 moved the ``server`` fixture of
``verify_web_recheck_live.py`` to ``--no-serve-ui``): C10 (printed code, single use), C4 (the
exchange race) and C13 (the WebSocket subprotocol), against the default served UI with no
``--ui-origin``, which e2e never runs (its ``served`` project passes ``--ui-origin``).
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import signal
import socket
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from _worker_ports import describe, worker_ports

from aeroforge.server.cli import SHUTDOWN_GRACE_S, bind_listener, default_ui_dir

ROOT = Path(__file__).resolve().parents[1]
POSIX = os.name != "nt"
posix_only = pytest.mark.skipif(not POSIX, reason="SIGTERM cleanup and modes are POSIX here")
PORTS = worker_ports(47800, 47820)
DEV = "http://127.0.0.1:47611"
needs_dist = pytest.mark.skipif(default_ui_dir() is None,
                                reason="web/dist not built or not served by default here")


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


def req(port: int, method: str, target: str, headers: dict[str, str] | None = None,
        body: bytes | None = None, timeout: float = 10.0) -> tuple[int, dict[str, str], bytes]:
    lines = [f"{method} {target} HTTP/1.1", f"Host: 127.0.0.1:{port}", "Connection: close"]
    lines += [f"{k}: {v}" for k, v in (headers or {}).items()]
    if body is not None:
        lines.append(f"Content-Length: {len(body)}")
    s = socket.create_connection(("127.0.0.1", port), timeout=timeout)
    try:
        s.sendall(("\r\n".join(lines) + "\r\n\r\n").encode("latin-1") + (body or b""))
        buf = b""
        while True:
            try:
                c = s.recv(65536)
            except TimeoutError:
                break
            if not c:
                break
            buf += c
    finally:
        s.close()
    head, _, rest = buf.partition(b"\r\n\r\n")
    hl = head.decode("latin-1").split("\r\n")
    status = int(hl[0].split(" ", 2)[1]) if hl and hl[0].startswith("HTTP/") else -1
    hdrs = {ln.partition(":")[0].strip().lower(): ln.partition(":")[2].strip() for ln in hl[1:]}
    return status, hdrs, rest


class Server:
    def __init__(self, tmp: Path, tag: str, *args: str):
        self.port = _free_port()
        self.state = tmp / f"state-{tag}"
        self.log = tmp / f"server-{tag}.log"
        env = {k: v for k, v in os.environ.items() if not k.startswith("AEROFORGE_")}
        env["AEROFORGE_STATE_DIR"] = str(self.state)
        self._fh = self.log.open("wb")
        self.proc = subprocess.Popen(
            [sys.executable, "-c", "from aeroforge.server.cli import main; main()",
             "--port", str(self.port), "--home", str(tmp / f"home-{tag}"), *args],
            stdout=self._fh, stderr=subprocess.STDOUT, env=env, cwd=tmp)
        self.sdir = self.state / "server"
        self.tfile = self.sdir / f"api-token-{self.port}"
        self.ofile = self.sdir / f"ui-origin-{self.port}"
        self.lfile = self.sdir / f"launch-url-{self.port}"
        self.own = f"http://127.0.0.1:{self.port}"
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

    def code(self) -> str:
        m = re.search(r"#launch=([A-Za-z0-9_-]{75})$", self.lfile.read_text().strip())
        assert m, "no launch code in the launch-url file"
        return m.group(1)

    def exchange(self, code: str, origin: str | None) -> int:
        h = {"Content-Type": "application/json"}
        if origin:
            h["Origin"] = origin
        return req(self.port, "POST", "/api/auth/exchange", h,
                   json.dumps({"code": code}).encode())[0]

    def stop(self, timeout: float = 30) -> float:
        t0 = time.monotonic()
        if self.proc.poll() is None:
            self.proc.send_signal(signal.SIGTERM)
            try:
                self.proc.wait(timeout)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(10)
        self._fh.close()
        return time.monotonic() - t0


@pytest.fixture
def served(tmp_path):
    s = Server(tmp_path, "served")  # no flags: the default served web/dist, no --ui-origin
    try:
        yield s
    finally:
        s.stop()


# =========================================================================================
# C10 / C4 / C13 in served mode (coverage lost by the §9.2 fixture retarget)
# =========================================================================================
@needs_dist
@posix_only
def test_r4_c10_served_default_code_single_use_and_own_origin_only(served):
    log = served.log.read_text()
    assert "Serving the built web UI" in log and served.token not in log
    assert "#launch=" not in log  # not a terminal: the link is in the owner-only file
    assert stat.S_IMODE(served.lfile.stat().st_mode) == 0o600
    assert served.lfile.read_text().startswith(served.own + "/#launch=")
    assert served.ofile.read_text().strip() == served.own
    code = served.code()
    for o in (DEV, "http://localhost:47611", "http://127.0.0.1:47610", None,
              "http://evil.example"):
        assert served.exchange(code, o) in (401, 403), o  # never 200; the code is not spent
    st, _, body = req(served.port, "POST", "/api/auth/exchange",
                      {"Content-Type": "application/json", "Origin": served.own},
                      json.dumps({"code": code}).encode())
    assert st == 200 and json.loads(body) == {"token": served.token}
    assert served.exchange(code, served.own) == 401  # single use
    assert served.exchange(code, f"http://localhost:{served.port}") == 401


@needs_dist
@posix_only
def test_r4_c10_dev_origins_are_refused_in_cors_host_and_ws(served):
    st, hdrs, _ = req(served.port, "OPTIONS", "/api/projects",
                      {"Origin": DEV, "Access-Control-Request-Method": "GET"})
    assert hdrs.get("access-control-allow-origin") != DEV
    st, _, _ = req(served.port, "GET", "/api/projects", {**served.auth(), "Origin": DEV})
    assert st == 403
    st, _, _ = req(served.port, "GET", "/api/projects", {**served.auth(), "Origin": served.own})
    assert st == 200


def _race(fn, n: int) -> list:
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


@needs_dist
@posix_only
def test_r4_c4_served_concurrent_exchanges_of_one_code(served):
    n = 24
    for _ in range(3):
        _, _, body = req(served.port, "POST", "/api/auth/launch-code", served.auth())
        code = json.loads(body)["code"]
        out = _race(lambda code=code: served.exchange(code, served.own), n)
        assert sorted(out) == [200] + [401] * (n - 1), sorted(out)


def _ws(port: int, origin: str | None, protocols: list[str]) -> str:
    lines = ["GET /api/events HTTP/1.1", f"Host: 127.0.0.1:{port}", "Upgrade: websocket",
             "Connection: Upgrade", "Sec-WebSocket-Version: 13",
             "Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==",
             f"Sec-WebSocket-Protocol: {', '.join(protocols)}"]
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
        return buf.split(b"\r\n\r\n", 1)[0].decode("latin-1")
    finally:
        s.close()


@needs_dist
@posix_only
def test_r4_c13_served_ws_subprotocol_own_origin_only(served):
    protos = ["aeroforge.v1", f"aeroforge.token.{served.token}"]
    ok = _ws(served.port, served.own, protos)
    assert ok.startswith("HTTP/1.1 101") and served.token not in ok
    sel = [ln.split(":", 1)[1].strip() for ln in ok.split("\r\n")
           if ln.lower().startswith("sec-websocket-protocol:")]
    assert sel == ["aeroforge.v1"]
    for o in (DEV, "http://localhost:47611", "http://evil.example"):
        bad = _ws(served.port, o, protos)
        assert bad.startswith("HTTP/1.1 403") and served.token not in bad, (o, bad[:20])
    time.sleep(0.3)
    served.stop()
    assert served.token not in served.log.read_text()


# =========================================================================================
# E2 / E3 — the RW7 chain, live: a lost origin file never leads to a squattable code
# =========================================================================================
@needs_dist
@posix_only
def test_r4_rw7_chain_lost_origin_file_aeroforge_ui_exits_2(served, tmp_path):
    served.ofile.unlink()  # as the documented same-user residual could leave it
    env = {k: v for k, v in os.environ.items() if not k.startswith("AEROFORGE_")}
    env["BROWSER"] = "true"  # never start a real browser
    r = subprocess.run([sys.executable, "-c", "import sys; from aeroforge.cli import main; "
                        "sys.exit(main())", "ui", "--port", str(served.port), "--state-dir",
                        str(served.state)], env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 2, r.stderr[-300:]
    assert "has not recorded its web UI origin" in r.stderr and served.token not in r.stderr
    assert not (served.sdir / f"open-ui-{served.port}.html").exists()
    # and a code minted offline from the token (what a guess would have carried) is refused
    # with the dev origin by the served server
    from aeroforge.server.security import mint_launch_code

    code = mint_launch_code(served.token)
    assert served.exchange(code, DEV) == 403
    assert served.exchange(code, served.own) == 200


# =========================================================================================
# E4 / E6 — bounded shutdown, and the desktop sidecar's launch shape
# =========================================================================================
def _hold_exchange(port: int, origin: str) -> socket.socket:
    """An unauthenticated, unfinished UI-Origin POST /api/auth/exchange (§8 F8 hold)."""
    s = socket.create_connection(("127.0.0.1", port), timeout=5)
    s.sendall((f"POST /api/auth/exchange HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nOrigin: {origin}"
               "\r\nContent-Type: application/json\r\nContent-Length: 1000\r\n\r\n{\"co")
              .encode())
    time.sleep(0.3)
    return s


def _desktop_tree(tmp: Path) -> Path:
    """Copy of web/dist with installer-like modes (0755 dirs, 0644 files)."""
    import shutil

    dist = ROOT / "web" / "dist"
    if not (dist / "index.html").is_file():
        pytest.skip("web/dist not built")
    res = tmp / "AeroForge.app" / "Contents" / "Resources"
    res.mkdir(parents=True)
    web = res / "web"
    shutil.copytree(dist, web, symlinks=True)
    for d, _, files in os.walk(tmp / "AeroForge.app"):
        os.chmod(d, 0o755)
        for f in files:
            os.chmod(Path(d) / f, 0o644)
    return web


@posix_only
def test_r4_desktop_launch_shape_starts_serves_and_cleans_up(tmp_path):
    """The feat/desktop sidecar's argv: --port --home --state-dir --ui-dir <bundle web>
    --ui-origin http://127.0.0.1:<port>, stdout a pipe (here: a file). It starts, serves the
    bundle, accepts only its own origin, writes the link file 0600, and SIGTERM removes its
    files within the server's grace."""
    web = _desktop_tree(tmp_path)
    port = _free_port()
    st = tmp_path / "desk-state"
    proc = fh = None
    try:
        env = {k: v for k, v in os.environ.items() if not k.startswith("AEROFORGE_")}
        log = tmp_path / "desk.log"
        fh = log.open("wb")
        proc = subprocess.Popen(
            [sys.executable, "-c", "from aeroforge.server.cli import main; main()",
             "--port", str(port), "--home", str(tmp_path / "desk-home"), "--state-dir", str(st),
             "--ui-dir", str(web), "--ui-origin", f"http://127.0.0.1:{port}"],
            stdin=subprocess.DEVNULL, stdout=fh, stderr=subprocess.STDOUT, env=env, cwd=tmp_path)
        tfile = st / "server" / f"api-token-{port}"
        deadline = time.monotonic() + 60
        while not tfile.exists() and proc.poll() is None and time.monotonic() < deadline:
            time.sleep(0.1)
        assert proc.poll() is None, log.read_text()[-400:]
        while time.monotonic() < deadline:
            with contextlib.suppress(OSError):
                if req(port, "GET", "/api/health")[0] == 200:
                    break
            time.sleep(0.1)
        own = f"http://127.0.0.1:{port}"
        assert req(port, "GET", "/")[0] == 200
        token = tfile.read_text().strip()
        st_dev, _, _ = req(port, "GET", "/api/projects",
                           {"Authorization": f"Bearer {token}", "Origin": DEV})
        assert st_dev == 403
        lfile = st / "server" / f"launch-url-{port}"
        assert stat.S_IMODE(lfile.stat().st_mode) == 0o600
        assert lfile.read_text().startswith(own + "/#launch=")
        proc.send_signal(signal.SIGTERM)
        proc.wait(30)
        left = sorted(p.name for p in (st / "server").iterdir())
        assert left == [], left
    finally:
        if proc is not None and proc.poll() is None:
            with contextlib.suppress(Exception):
                proc.kill()
                proc.wait(10)
        if fh is not None:
            fh.close()


@needs_dist
@posix_only
def test_r4_fact_held_exchange_exit_time_vs_desktop_sigkill(served):
    """Observation O3 (desktop, #36): with the §8 hold open, the server exits ≈ its 10 s grace
    after SIGTERM, plus cleanup. feat/desktop's service::stop sends SIGTERM and SIGKILLs after
    the same 10 s, so with a held request the SIGKILL can land before the cleanup runs (state
    files left; the next start removes the token file first). Bounds stated before the run:
    exit no earlier than 9 s and no later than 20 s after SIGTERM."""
    held = _hold_exchange(served.port, served.own)
    try:
        dt = served.stop(timeout=40)
    finally:
        held.close()
    print(f"exit {dt:.2f} s after SIGTERM with a held exchange (grace {SHUTDOWN_GRACE_S} s)")
    assert 9.0 <= dt <= 20.0, dt
    assert not served.tfile.exists() and not served.ofile.exists()
    assert dt > SHUTDOWN_GRACE_S  # the margin a 10 s SIGKILL would race with
