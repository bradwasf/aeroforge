# ruff: noqa: F811  (pytest fixtures imported from verify_desktop_orphans_live)
"""The desktop app's port fallback on the real app (docs/modules/desktop.md, "How it runs" step 4).

Opt-in like the other live desktop modules: ``AEROFORGE_VERIFY_DESKTOP_WORK=W`` (a kept
lifecycle work dir) on macOS. 127.0.0.1:47610 is held by this test's own recording listener
(another program on the preferred port); expectations were committed before this ran:

* G2a the app starts its service on another loopback port, keeps it in
  ``state/desktop/fallback-port``, uses ``api-token-<port>``, signs the IDE in on that origin,
  reports the port in ``context.api_port`` and listens on 127.0.0.1 only; the program on 47610
  never receives the token or an ``Authorization`` header;
* G2b a relaunch while 47610 is still held reuses the remembered port;
* G2c once 47610 is free again a relaunch uses it.
"""

from __future__ import annotations

import json
import signal
import socket
import subprocess
import threading
import time
import urllib.request

import pytest
from verify_desktop_orphans_live import (  # noqa: F401  (fixtures)
    T_SIG,
    L,
    _end,
    _launch,
    prepared,
)
from verify_desktop_orphans_live import pytestmark as _live_marks

pytestmark = list(_live_marks)
PREFERRED = 47610


class Squatter:
    """Another program on 127.0.0.1:47610: accepts, records every byte, answers nothing."""

    def __init__(self) -> None:
        self.sock = socket.socket()
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", PREFERRED))
        self.sock.listen(64)
        self.sock.settimeout(0.2)
        self.data = bytearray()
        self.connections = 0
        self._stop = threading.Event()
        self._t = threading.Thread(target=self._run, daemon=True)
        self._t.start()

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                c, _ = self.sock.accept()
            except OSError:
                continue
            self.connections += 1
            c.settimeout(0.5)
            try:
                while chunk := c.recv(65536):
                    self.data += chunk
            except OSError:
                pass
            c.close()

    def close(self) -> None:
        self._stop.set()
        self._t.join(5)
        self.sock.close()


def _events(L, env, log: str) -> list[dict]:
    return L.Log(env.dir / f"{log}.jsonl").events()


def _port_event(L, env, log: str) -> dict:
    ev = [e for e in _events(L, env, log) if e["event"] == "service_port"]
    assert ev, f"no service_port event in {log}"
    return ev[-1]["data"]


def _api(port: int, token: str, path: str) -> dict:
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", headers={"Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read())


def _listen_addresses(pid: int) -> list[str]:
    out = subprocess.run(["lsof", "-nP", "-a", "-p", str(pid), "-iTCP", "-sTCP:LISTEN", "-Fn"],
                         capture_output=True, text=True).stdout
    return [line[1:] for line in out.splitlines() if line.startswith("n")]


def _stop(L, env, p: subprocess.Popen) -> None:
    p.send_signal(signal.SIGTERM)
    p.wait(T_SIG)
    assert p.returncode == 0
    end = time.time() + T_SIG
    while L.service_pids(env) and time.time() < end:
        time.sleep(0.2)
    assert L.service_pids(env) == []


def _run_once(L, env, log: str) -> tuple[subprocess.Popen, dict]:
    p = _launch(L, env, log=log, wait_free=False)
    assert L.Log(env.dir / f"{log}.jsonl").wait("service_ready", L.N, 180, p), f"{log}: never ready"
    return p, _port_event(L, env, log)


def test_g2_busy_preferred_port_fallback_is_kept_and_released(L, prepared, tmp_path):
    if not L.port_free(PREFERRED):
        pytest.skip("127.0.0.1:47610 is held by another process; this test needs to hold it itself")
    env = L.Env(tmp_path, "g2", prepared["n"], prepared["ca"])
    sq = Squatter()
    procs: list[subprocess.Popen] = []
    tokens: list[str] = []
    try:
        # G2a: another program holds 47610
        p, pe = _run_once(L, env, "g2a")
        procs.append(p)
        port = pe["port"]
        print(f"\nG2a: service_port {pe}")
        assert port != PREFERRED and pe["preferred"] is False and pe["remembered"] is False
        state = env.data / "state"
        assert (state / "desktop" / "fallback-port").read_text().strip() == str(port)
        tok_file = state / "server" / f"api-token-{port}"
        assert tok_file.is_file() and not (state / "server" / f"api-token-{PREFERRED}").exists()
        token = tok_file.read_text().strip()
        tokens.append(token)
        log = env.data / "logs" / "service.log"
        end, signed_in = time.time() + 30, False
        while time.time() < end and not signed_in:
            signed_in = '"POST /api/auth/exchange HTTP/1.1" 200' in log.read_text(errors="replace")
            time.sleep(0.3)
        text = log.read_text(errors="replace")
        assert signed_in, "the IDE did not sign in on the fallback origin"
        assert "launch=" not in text and token not in text
        assert _api(port, token, "/api/settings")["context"]["api_port"] == port
        pids = L.service_pids(env)
        assert len(pids) == 1
        addrs = _listen_addresses(pids[0])
        print(f"G2a: service listens on {addrs}")
        assert addrs and all(a.startswith("127.0.0.1:") for a in addrs)
        _stop(L, env, p)

        # G2b: still held -> the remembered port again
        p, pe = _run_once(L, env, "g2b")
        procs.append(p)
        print(f"G2b: service_port {pe}")
        assert pe["port"] == port and pe["remembered"] is True
        tokens.append((state / "server" / f"api-token-{port}").read_text().strip())
        _stop(L, env, p)
    finally:
        sq.close()
        received = bytes(sq.data)
        print(f"squatter: {sq.connections} connections, {len(received)} bytes received")
    try:
        assert all(t.encode() not in received for t in tokens)
        assert b"authorization" not in received.lower()
        # G2c: 47610 free again -> preferred
        L.wait_port_free(30)
        p, pe = _run_once(L, env, "g2c")
        procs.append(p)
        print(f"G2c: service_port {pe}")
        assert pe["port"] == PREFERRED and pe["preferred"] is True
        _stop(L, env, p)
    finally:
        _end(L, env, procs)
