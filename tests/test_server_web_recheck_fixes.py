"""Implementer regression tests for the combined web + service re-check, RW1-RW6
(``validation/reports/web-verification.md`` §6.3 and §7).

The verifier's own tests for these items are in ``tests/verify_web_recheck_*.py``. The tests
here pin the fixes beyond them: the replay state's invariant under arbitrary clock steps (RW1),
the launch-link file and the terminal check (RW2), the default served UI and its fallback
(RW3), the headers of static error responses (RW4), the port spelling (RW5) and the guard's
handling of absolute-form request targets with a served UI.

Live servers run on free ports in 47680-47699 (127.0.0.1 only) and are stopped in a
``finally``. No test prints a token.
"""

from __future__ import annotations

import base64
import contextlib
import http.client
import json
import os
import re
import select
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest
from _worker_ports import describe, worker_ports
from fastapi.testclient import TestClient

from aeroforge.server.app import create_app
from aeroforge.server.cli import bind_listener, choose_ui_dir, default_ui_dir
from aeroforge.server.security import (
    LAUNCH_CODE_TTL_S,
    LaunchCodes,
    launch_link_file,
    mint_launch_code,
    remove_token_file,
    token_file,
    validate_ui_origin,
    write_launch_link,
    write_token_file,
)
from aeroforge.service import AeroForgeService

POSIX = os.name != "nt"
TOK = "t" * 43
LIFE = LAUNCH_CODE_TTL_S + LaunchCodes.SKEW_S  # 305 s: how long a code can be live after use


class Clocks:
    """A wall clock and a monotonic clock that tests move independently."""

    def __init__(self, wall: float = 1_000_000.0, mono: float = 50.0) -> None:
        self.wall, self.mono = wall, mono

    def codes(self) -> LaunchCodes:
        return LaunchCodes(TOK, clock=lambda: self.wall, monotonic=lambda: self.mono)

    def tick(self, s: float) -> None:  # real time passes: both clocks move
        self.wall += s
        self.mono += s


def _expiry(code: str) -> int:
    return int.from_bytes(base64.urlsafe_b64decode(code + "=")[:8], "big")


# =========================================================================================
# RW1: a used code stays used whatever the wall clock does
# =========================================================================================
def test_rw1_forward_jump_alone_retires_nothing():
    c = Clocks()
    lc = c.codes()
    used = lc.mint()
    assert lc.redeem(used) is True
    c.wall += 10_000  # wall clock jumps far forward, no real time passes
    assert lc.redeem(lc.mint()) is True  # a redeem runs the retirement pass
    assert len(lc._used) == 2  # nothing retired: the used code is not dead on the monotonic clock
    c.wall -= 10_000
    assert lc.redeem(used) is False


def test_rw1_backward_step_after_monotonic_expiry_but_before_wall_expiry():
    """The case a monotonic-only purge gets wrong: 305 s of real time pass, then the wall clock
    is stepped back 200 s, so the code is live on the wall clock again."""
    c = Clocks()
    lc = c.codes()
    used = lc.mint()
    assert lc.redeem(used) is True
    c.tick(LIFE)
    c.wall -= 200
    assert lc.redeem(lc.mint()) is True  # retirement pass: wall expiry not passed → kept
    assert lc.redeem(used) is False


def test_rw1_retired_code_stays_refused_after_any_later_backward_step():
    """The case a 'both clocks' purge without a floor gets wrong: the code is retired once
    dead on both clocks, then the wall clock is stepped back into its live window."""
    c = Clocks()
    lc = c.codes()
    used = lc.mint()
    e = _expiry(used)
    assert lc.redeem(used) is True
    c.tick(LIFE + 1)
    assert lc.redeem(lc.mint()) is True
    assert all(n != base64.urlsafe_b64decode(used + "=")[8:24] for n in lc._used)  # retired
    assert lc._floor >= e
    for back in (1, 10, 100, 300, 306, 1000):
        c.wall = e - back  # live again on the wall clock (back <= 305) or not yet live
        assert lc.redeem(used) is False, back


def test_rw1_invariant_under_random_clock_steps():
    """Property check: under 2000 random steps of both clocks (real time passing, wall jumps
    forward and back), no nonce is ever accepted twice, and each fresh code minted at a
    plausible wall time is accepted unless the floor (a documented cost) refuses it."""
    import random

    rnd = random.Random(20261210)
    c = Clocks()
    lc = c.codes()
    pool: list[str] = []
    accepted: set[bytes] = set()
    for _ in range(2000):
        r = rnd.random()
        if r < 0.3:
            c.tick(rnd.uniform(0, 400))
        elif r < 0.45:
            c.wall += rnd.uniform(-1000, 1000)
        elif r < 0.75:
            pool.append(lc.mint())
        else:
            code = rnd.choice(pool) if pool else lc.mint()
            nonce = base64.urlsafe_b64decode(code + "=")[8:24]
            if lc.redeem(code):
                assert nonce not in accepted, "a nonce was accepted twice"
                accepted.add(nonce)
    assert accepted  # the run exercised acceptance


def test_rw1_used_set_stays_bounded_when_time_passes():
    c = Clocks()
    lc = c.codes()
    for _ in range(500):
        assert lc.redeem(lc.mint()) is True
        c.tick(10)
    # a code is retired at the latest LIFE s after use (both clocks move together here)
    assert len(lc._used) <= LIFE / 10 + 2


def test_rw1_small_backward_step_still_accepts_fresh_codes():
    c = Clocks()
    lc = c.codes()
    assert lc.redeem(lc.mint()) is True
    c.tick(LIFE + 1)
    assert lc.redeem(lc.mint()) is True  # retires the first, floor = its expiry
    c.wall -= 60  # NTP step back by a minute
    assert lc.redeem(lc.mint()) is True


def test_rw1_documented_cost_of_a_large_backward_step():
    """docs/api.md: after a step back by D > 300 s, codes minted in the next D - 300 s are
    refused (fail closed), and accepted again once the wall clock passes the floor."""
    c = Clocks()
    lc = c.codes()
    assert lc.redeem(lc.mint()) is True
    c.tick(LIFE + 1)
    assert lc.redeem(lc.mint()) is True  # floor = first code's expiry
    floor = lc._floor
    c.wall = floor - LAUNCH_CODE_TTL_S - 50  # stepped back: a fresh code expires before the floor
    assert lc.redeem(lc.mint()) is False
    c.tick(51)
    assert lc.redeem(lc.mint()) is True


def test_rw1_upper_bound_on_embedded_expiry_kept():
    c = Clocks()
    lc = c.codes()
    assert lc.redeem(mint_launch_code(TOK, ttl_s=LIFE, now=c.wall)) is True
    assert lc.redeem(mint_launch_code(TOK, ttl_s=LIFE + 1, now=c.wall)) is False


def test_rw1_real_clocks_default():
    lc = LaunchCodes(TOK)
    code = lc.mint()
    assert lc.redeem(code) is True and lc.redeem(code) is False


# =========================================================================================
# RW5: a port must be written as browsers serialise it
# =========================================================================================
@pytest.mark.parametrize("origin", [
    "http://127.0.0.1:05173", "http://localhost:0080", "http://[::1]:05173",
    "https://localhost:00443", "http://127.0.0.1:000001", "http://127.0.0.1:+5173",
])
def test_rw5_padded_or_signed_ports_are_refused(origin):
    with pytest.raises(ValueError):
        validate_ui_origin(origin)


@pytest.mark.parametrize("origin", [
    "http://127.0.0.1:1", "http://127.0.0.1:5173", "http://localhost:65535",
    "http://[::1]:10", "https://127.0.0.2:47611",
])
def test_rw5_plain_ports_are_accepted(origin):
    assert validate_ui_origin(origin) == origin


# =========================================================================================
# RW4 and guard hardening: static error responses carry the UI headers
# =========================================================================================
@pytest.fixture
def served_app(tmp_path):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<!doctype html><title>ui</title>")
    (dist / "assets" / "a.js").write_text("1")
    svc = AeroForgeService(tmp_path / "home")
    return create_app(svc, session=svc.local_session("alice"), token=TOK, port=47680,
                      ui_dir=dist)


def _ui_headers_ok(h) -> None:
    assert h["content-security-policy"].endswith("frame-ancestors 'none'")
    assert "script-src 'self';" in h["content-security-policy"]
    assert h["x-content-type-options"] == "nosniff"
    assert h["referrer-policy"] == "no-referrer"
    assert h["cross-origin-opener-policy"] == "same-origin"


@pytest.mark.parametrize("path", ["/nope.js", "/assets/nope.css", "/deep/nope/", "/assets/"])
def test_rw4_static_404_has_ui_headers_and_is_not_cached(served_app, path):
    c = TestClient(served_app, base_url="http://127.0.0.1:47680")
    r = c.get(path)
    assert r.status_code == 404
    _ui_headers_ok(r.headers)
    assert r.headers["cache-control"] == "no-cache"  # an error must not be cached for an hour
    assert r.headers["content-type"].startswith("text/plain")


def test_rw4_static_405_with_token_has_ui_headers(served_app):
    c = TestClient(served_app, base_url="http://127.0.0.1:47680")
    r = c.post("/", headers={"Authorization": f"Bearer {TOK}", "Content-Type": "application/json"},
               content=b"{}")
    assert r.status_code == 405
    _ui_headers_ok(r.headers)


def test_rw4_static_200_unchanged(served_app):
    c = TestClient(served_app, base_url="http://127.0.0.1:47680")
    r = c.get("/assets/a.js")
    assert r.status_code == 200 and r.headers["cache-control"] == "public, max-age=3600"
    _ui_headers_ok(r.headers)
    r = c.get("/")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-cache"


async def _asgi(app, path: str) -> int:
    msgs: list[dict] = []
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "GET",
             "scheme": "http", "path": path, "raw_path": path.encode(), "query_string": b"",
             "root_path": "", "headers": [(b"host", b"127.0.0.1:47680")],
             "client": ("127.0.0.1", 1), "server": ("127.0.0.1", 47680)}

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(m):
        msgs.append(m)

    await app(scope, receive, send)
    return next(m["status"] for m in msgs if m["type"] == "http.response.start")


@pytest.mark.parametrize("path", ["http://attacker.example:47680/api/projects",
                                  "http://127.0.0.1:47680/", "*", "api/projects"])
def test_served_ui_absolute_form_targets_need_the_token(served_app, path):
    """uvicorn passes an absolute-form request target through as ``scope["path"]``. With a
    served UI the guard used to treat it as a public static path (it then hit no route, 404);
    only origin-form paths are static now, so it needs the token (401)."""
    import asyncio

    assert asyncio.run(_asgi(served_app, path)) == 401


# =========================================================================================
# RW3: which UI the server serves
# =========================================================================================
def _checkout(root: Path, *, built: bool = True) -> Path:
    (root / "pyproject.toml").parent.mkdir(parents=True, exist_ok=True)
    (root / "pyproject.toml").write_text("[project]\n")
    dist = root / "web" / "dist"
    dist.mkdir(parents=True)
    if built:
        (dist / "index.html").write_text("<!doctype html>")
    return dist


def test_rw3_default_ui_dir_found_in_a_built_checkout(tmp_path):
    dist = _checkout(tmp_path)
    os.chmod(dist, 0o755)
    os.chmod(dist / "index.html", 0o644)
    assert default_ui_dir(tmp_path) == dist


def test_rw3_default_ui_dir_absent_without_a_build_or_a_checkout(tmp_path):
    _checkout(tmp_path / "a", built=False)
    assert default_ui_dir(tmp_path / "a") is None
    (tmp_path / "b" / "web" / "dist").mkdir(parents=True)
    (tmp_path / "b" / "web" / "dist" / "index.html").write_text("x")
    assert default_ui_dir(tmp_path / "b") is None  # no pyproject.toml: not a source checkout


@pytest.mark.skipif(not POSIX, reason="POSIX mode bits")
@pytest.mark.parametrize("target,mode", [("dir", 0o775), ("dir", 0o757), ("index", 0o664),
                                         ("index", 0o646)])
def test_rw3_default_ui_dir_refuses_group_or_world_writable(tmp_path, target, mode):
    dist = _checkout(tmp_path)
    os.chmod(dist, 0o755)
    os.chmod(dist / "index.html", 0o644)
    os.chmod(dist if target == "dir" else dist / "index.html", mode)
    assert default_ui_dir(tmp_path) is None


def test_rw3_default_ui_dir_of_this_checkout_is_web_dist_or_none():
    root = Path(__file__).resolve().parents[1]
    got = default_ui_dir()
    assert got is None or got == root / "web" / "dist"


def test_rw3_choose_ui_dir():
    found = Path("/x/web/dist")
    d = lambda: found  # noqa: E731
    none = lambda: None  # noqa: E731
    assert choose_ui_dir(None, None, no_serve_ui=False, default=d) == found  # served by default
    assert choose_ui_dir(None, None, no_serve_ui=False, default=none) is None  # nothing built
    assert choose_ui_dir(None, None, no_serve_ui=True, default=d) is None  # dev mode
    assert choose_ui_dir(None, ["http://127.0.0.1:5173"], no_serve_ui=False, default=d) is None
    assert choose_ui_dir(Path("/y"), ["http://127.0.0.1:5173"], no_serve_ui=False,
                         default=d) == Path("/y")


def test_rw3_no_serve_ui_and_ui_dir_exclude_each_other(tmp_path):
    env = {k: v for k, v in os.environ.items() if not k.startswith("AEROFORGE_")}
    env["AEROFORGE_STATE_DIR"] = str(tmp_path / "st")
    r = subprocess.run([sys.executable, "-c", "from aeroforge.server.cli import main; main()",
                        "--port", "47699", "--no-serve-ui", "--ui-dir", str(tmp_path)],
                       capture_output=True, text=True, timeout=60, env=env, cwd=tmp_path)
    assert r.returncode == 2 and "exclude each other" in r.stderr
    assert not (tmp_path / "st").exists()


# =========================================================================================
# RW2: the start-up link goes to a terminal or to an owner-only file, never to a log
# =========================================================================================
def test_rw2_launch_link_file_is_owner_only_and_replaces_a_planted_symlink(tmp_path):
    tfile = token_file(47681, tmp_path)
    write_token_file(tfile, TOK)
    target = tmp_path / "victim"
    target.write_text("keep")
    lfile = launch_link_file(tfile)
    assert lfile.name == "launch-url-47681" and lfile.parent == tfile.parent
    lfile.symlink_to(target)
    assert write_launch_link(tfile, "http://127.0.0.1:47611/#launch=abc") == lfile
    assert target.read_text() == "keep" and not lfile.is_symlink()
    assert lfile.read_text() == "http://127.0.0.1:47611/#launch=abc\n"
    if POSIX:
        assert lfile.stat().st_mode & 0o777 == 0o600
        assert lfile.parent.stat().st_mode & 0o777 == 0o700
    remove_token_file(tfile, TOK)
    assert not lfile.exists() and not tfile.exists() and target.exists()


def _free_port() -> int:
    for p in worker_ports(47680, 47700):
        try:
            s = bind_listener(p)
        except OSError:
            continue
        s.close()
        return p
    pytest.fail(f"no free port in {describe(worker_ports(47680, 47700))}")


def _start(tmp_path: Path, port: int, *args: str, stdout) -> subprocess.Popen:
    env = {k: v for k, v in os.environ.items() if not k.startswith("AEROFORGE_")}
    env["AEROFORGE_STATE_DIR"] = str(tmp_path / "state")
    return subprocess.Popen(
        [sys.executable, "-c", "from aeroforge.server.cli import main; main()",
         "--port", str(port), "--home", str(tmp_path / "home"), *args],
        stdout=stdout, stderr=subprocess.STDOUT, env=env, cwd=tmp_path, start_new_session=True)


def _ready(proc: subprocess.Popen, port: int, tfile: Path) -> str:
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        assert proc.poll() is None, "server exited early"
        if tfile.exists():
            with contextlib.suppress(OSError):
                c = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
                c.request("GET", "/api/health", headers={"Host": f"127.0.0.1:{port}"})
                if c.getresponse().status == 200:
                    return tfile.read_text().strip()
        time.sleep(0.1)
    raise AssertionError("server did not become ready")


def _stop(proc: subprocess.Popen) -> None:
    if proc.poll() is None:
        proc.send_signal(signal.SIGTERM)
        try:
            proc.wait(20)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(10)


def _exchange(port: int, code: str, origin: str) -> tuple[int, bytes]:
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    c.request("POST", "/api/auth/exchange", body=json.dumps({"code": code}),
              headers={"Host": f"127.0.0.1:{port}", "Origin": origin,
                       "Content-Type": "application/json"})
    r = c.getresponse()
    return r.status, r.read()


def _get(port: int, path: str) -> int:
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    c.request("GET", path, headers={"Host": f"127.0.0.1:{port}"})
    r = c.getresponse()
    r.read()
    return r.status


def test_rw2_live_log_holds_no_code_and_file_link_works_once(tmp_path):
    port = _free_port()
    tfile = token_file(port, tmp_path / "state")
    with (tmp_path / "server.log").open("wb") as log:
        proc = _start(tmp_path, port, "--no-serve-ui", stdout=log)
        try:
            tok = _ready(proc, port, tfile)
            out = (tmp_path / "server.log").read_text()
            assert tok not in out and "#launch=" not in out
            lfile = tfile.with_name(f"launch-url-{port}")
            assert str(lfile) in out and f"aeroforge ui --port {port}" in out
            assert "separate UI server (http://127.0.0.1:47611)" in out
            if POSIX:
                assert lfile.stat().st_mode & 0o777 == 0o600
            m = re.fullmatch(r"http://127\.0\.0\.1:47611/#launch=([A-Za-z0-9_-]{75})\n",
                             lfile.read_text())
            assert m
            assert _exchange(port, m.group(1), "http://127.0.0.1:47611")[0] == 200
            assert _exchange(port, m.group(1), "http://127.0.0.1:47611")[0] == 401
            assert _get(port, "/") == 401  # dev mode: no UI is served
        finally:
            _stop(proc)
    assert not lfile.exists() and not tfile.exists()
    assert tok not in (tmp_path / "server.log").read_text()


@pytest.mark.skipif(not POSIX, reason="needs a pseudo-terminal")
def test_rw2_live_terminal_gets_the_link_and_no_file_is_written(tmp_path):
    import pty

    port = _free_port()
    tfile = token_file(port, tmp_path / "state")
    master, slave = pty.openpty()
    out = b""
    proc = _start(tmp_path, port, "--no-serve-ui", stdout=slave)
    os.close(slave)
    try:
        tok = _ready(proc, port, tfile)
        deadline = time.monotonic() + 20
        while b"Token file" not in out and time.monotonic() < deadline:
            if select.select([master], [], [], 0.5)[0]:
                with contextlib.suppress(OSError):
                    out += os.read(master, 65536)
        text = out.decode()
        assert tok not in text
        m = re.search(r"http://127\.0\.0\.1:47611/#launch=([A-Za-z0-9_-]{75})", text)
        assert m, "no launch link printed to the terminal"
        assert not tfile.with_name(f"launch-url-{port}").exists()
        assert _exchange(port, m.group(1), "http://127.0.0.1:47611")[0] == 200
    finally:
        _stop(proc)
        os.close(master)


def test_rw3_live_served_ui_is_the_launch_origin(tmp_path):
    """With a served UI (here --ui-dir; the default web/dist works the same way through
    choose_ui_dir) the launch link targets the server's own port and no separate-UI note is
    printed."""
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<!doctype html><title>ui</title>")
    port = _free_port()
    tfile = token_file(port, tmp_path / "state")
    with (tmp_path / "server.log").open("wb") as log:
        proc = _start(tmp_path, port, "--ui-dir", str(dist), stdout=log)
        try:
            _ready(proc, port, tfile)
            out = (tmp_path / "server.log").read_text()
            assert "separate UI server" not in out and f"Serving the built web UI from {dist}" in out
            link = tfile.with_name(f"launch-url-{port}").read_text()
            assert link.startswith(f"http://127.0.0.1:{port}/#launch=")
            assert _get(port, "/") == 200
        finally:
            _stop(proc)
