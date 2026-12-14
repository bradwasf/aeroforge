"""Focused re-check of RW1-RW6 (web-verification.md §8): in-process tests.

Expectations F1-F3, F9, F10 and F12 are in ``validation/reports/web-verification.md`` §8.1,
written and committed before these tests ran. A confirmed defect is a strict xfail named with
its ``RW`` id. No test prints a token.
"""

from __future__ import annotations

import asyncio
import base64
import os
import random
import secrets
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from aeroforge.server.app import create_app
from aeroforge.server.cli import choose_ui_dir, default_ui_dir
from aeroforge.server.security import (
    LAUNCH_CODE_TTL_S,
    LaunchCodes,
    LocalApiGuard,
    mint_launch_code,
)
from aeroforge.service import AeroForgeService

POSIX = os.name != "nt"
TOK = "v" * 43
LIFE = LAUNCH_CODE_TTL_S + LaunchCodes.SKEW_S  # 305 s


# =========================================================================================
# F1/F2 — RW1: a property test of "at most once" that is sensitive to the floor
# =========================================================================================
class Clocks:
    def __init__(self) -> None:
        self.wall = 1_800_000_000.0
        self.mono = 1_000.0


def _nonce(code: str) -> bytes:
    return base64.urlsafe_b64decode(code + "=")[8:24]


# Mutants of LaunchCodes._retire. Each is a plausible weaker fix; a property test that cannot
# tell them from the real class does not test RW1.
class _NoFloor(LaunchCodes):
    """Retires on both clocks but never raises the floor (the floor removed)."""

    def _retire(self, now: float, mono: float) -> None:
        for n in [n for n, (e, u) in self._used.items() if e <= now and mono - u >= LIFE]:
            self._used.pop(n)


class _FloorOffByOne(LaunchCodes):
    """Raises the floor to expiry - 1, i.e. the check behaves as ``expiry < floor``."""

    def _retire(self, now: float, mono: float) -> None:
        for n in [n for n, (e, u) in self._used.items() if e <= now and mono - u >= LIFE]:
            self._floor = max(self._floor, self._used.pop(n)[0] - 1)


class _WallOnly(LaunchCodes):
    """The original RW1 defect: purge by wall-clock expiry, no floor."""

    def _retire(self, now: float, mono: float) -> None:
        for n in [n for n, (e, _u) in self._used.items() if e <= now]:
            self._used.pop(n)


class _MonoOnly(LaunchCodes):
    """Purge after ``LIFE`` on the monotonic clock, no floor."""

    def _retire(self, now: float, mono: float) -> None:
        for n in [n for n, (_e, u) in self._used.items() if mono - u >= LIFE]:
            self._used.pop(n)


MUTANTS = [_NoFloor, _FloorOffByOne, _WallOnly, _MonoOnly]


def _run_program(cls: type[LaunchCodes], seed: int, steps: int = 80) -> str | None:
    """Run one random program against ``cls``; return a description of a double acceptance,
    or None. Steps are biased towards the dangerous region: real time passing around one code
    lifetime, wall steps back by up to two lifetimes, sleep (wall moves, monotonic paused, as
    ``mach_absolute_time`` behaves on macOS), and redeems of codes already accepted."""
    rnd = random.Random(seed)
    c = Clocks()
    lc = cls(TOK, clock=lambda: c.wall, monotonic=lambda: c.mono)
    pool: list[str] = []
    used: list[str] = []
    accepted: set[bytes] = set()
    trace: list[str] = []
    for i in range(steps):
        r = rnd.random()
        if r < 0.22:  # mint, by the server or by `aeroforge ui` with up to SKEW of clock skew
            pool.append(mint_launch_code(TOK, LAUNCH_CODE_TTL_S,
                                         now=c.wall + rnd.uniform(-5, 5)))
            trace.append("mint")
        elif r < 0.55:  # redeem: half the time a code already accepted
            if used and rnd.random() < 0.5:
                code = rnd.choice(used)
            elif pool:
                code = rnd.choice(pool[-4:])
            else:
                continue
            ok = lc.redeem(code)
            trace.append(f"redeem={ok}")
            if ok:
                n = _nonce(code)
                if n in accepted:
                    return f"seed {seed} step {i}: a used code was accepted again ({trace})"
                accepted.add(n)
                used.append(code)
        elif r < 0.70:  # real time passes: both clocks move
            dt = rnd.choice([rnd.uniform(0, 20), rnd.uniform(LIFE - 15, LIFE + 15),
                             rnd.uniform(0, 2 * LIFE)])
            c.wall += dt
            c.mono += dt
            trace.append(f"tick {dt:.0f}")
        elif r < 0.88:  # the wall clock is stepped (NTP, by hand), either direction
            dt = rnd.choice([-1, 1]) * rnd.uniform(0, 2 * LIFE)
            c.wall += dt
            trace.append(f"wall {dt:+.0f}")
        else:  # sleep/suspend: the wall clock advances, the monotonic clock is paused
            dt = rnd.uniform(0, 2 * LIFE)
            c.wall += dt
            trace.append(f"sleep {dt:.0f}")
    return None


SEEDS = range(2000)


def test_f2_property_no_code_is_accepted_twice():
    """F1/F2: the real class never accepts a nonce twice in 2000 random programs."""
    bad = [m for s in SEEDS if (m := _run_program(LaunchCodes, s))]
    assert not bad, bad[0]


@pytest.mark.parametrize("mutant", MUTANTS, ids=lambda m: m.__name__)
def test_f2_property_test_catches_each_weaker_fix(mutant):
    """F2: the same programs find a double acceptance in each mutant, the floor's removal
    included (which the implementer's random walk did not catch, §7.1)."""
    found = next((m for s in SEEDS if (m := _run_program(mutant, s))), None)
    assert found is not None, f"{mutant.__name__} survived {len(SEEDS)} programs"


def test_f1_replay_refused_after_sleep_with_paused_monotonic_clock():
    """Sleep: wall +1 h, monotonic unchanged. Nothing retires (conservative), then a wall step
    back makes the used code live again on the wall: still refused."""
    c = Clocks()
    lc = LaunchCodes(TOK, clock=lambda: c.wall, monotonic=lambda: c.mono)
    used = lc.mint()
    assert lc.redeem(used)
    c.wall += 3600  # asleep: monotonic paused
    assert lc.redeem(lc.mint())  # triggers _retire
    assert len(lc._used) == 2 and lc._floor == 0  # nothing retired: monotonic has not moved
    c.wall -= 3600 - 10
    assert lc.redeem(used) is False


# =========================================================================================
# F3 — memory
# =========================================================================================
def test_f3_junk_and_forged_codes_never_grow_the_set():
    c = Clocks()
    lc = LaunchCodes(TOK, clock=lambda: c.wall, monotonic=lambda: c.mono)
    other = "w" * 43
    for i in range(10_000):
        kind = i % 3
        if kind == 0:
            code = base64.urlsafe_b64encode(secrets.token_bytes(56)).rstrip(b"=").decode()
        elif kind == 1:
            code = mint_launch_code(other, now=c.wall)  # authentic format, other token
        else:
            raw = bytearray(base64.urlsafe_b64decode(mint_launch_code(TOK, now=c.wall) + "="))
            raw[-1] ^= 1  # a forged MAC
            code = base64.urlsafe_b64encode(bytes(raw)).rstrip(b"=").decode()
        assert lc.redeem(code) is False
    assert len(lc._used) == 0 and lc._floor == 0


def test_f3_valid_codes_are_bounded_by_both_clocks():
    c = Clocks()
    lc = LaunchCodes(TOK, clock=lambda: c.wall, monotonic=lambda: c.mono)
    for _ in range(2000):
        assert lc.redeem(lc.mint())
    assert len(lc._used) == 2000
    # wall stepped back by D = 1000 s, then one lifetime passes on both clocks: the wall has
    # not reached the expiries yet, so nothing retires (held up to D + 305 s, documented)
    c.wall -= 1000
    c.wall += LIFE
    c.mono += LIFE
    assert lc.redeem(lc.mint())
    assert len(lc._used) == 2001
    c.wall += 1000
    c.mono += 1000
    assert lc.redeem(lc.mint())
    assert len(lc._used) == 1  # all 2001 earlier entries retired under the floor


# =========================================================================================
# F9 — RW3: the default served UI's ownership/permission check
# =========================================================================================
def _checkout(tmp: Path) -> Path:
    root = tmp / "repo"
    (root / "web" / "dist" / "assets").mkdir(parents=True)
    (root / "pyproject.toml").write_text("[project]\nname='x'\n")
    (root / "web" / "dist" / "index.html").write_text(
        "<!doctype html><script type=module src=/assets/app.js></script>")
    (root / "web" / "dist" / "assets" / "app.js").write_text("/* app */")
    for p, m in ((root, 0o755), (root / "web", 0o755), (root / "web" / "dist", 0o755),
                 (root / "web" / "dist" / "assets", 0o755),
                 (root / "web" / "dist" / "index.html", 0o644),
                 (root / "web" / "dist" / "assets" / "app.js", 0o644)):
        os.chmod(p, m)
    return root


posix_only = pytest.mark.skipif(
    not POSIX, reason="POSIX permission bits and owners: the UI-directory checks run on POSIX only")


@posix_only
def test_f9_control_a_normal_build_is_served(tmp_path):
    root = _checkout(tmp_path)
    assert default_ui_dir(root) == root / "web" / "dist"


@posix_only
@pytest.mark.parametrize("rel,mode", [("web/dist", 0o775), ("web/dist", 0o757),
                                      ("web/dist/index.html", 0o664),
                                      ("web/dist/index.html", 0o646)])
def test_f9_writable_dist_or_index_is_refused(tmp_path, rel, mode):
    root = _checkout(tmp_path)
    os.chmod(root / rel, mode)
    assert default_ui_dir(root) is None


@posix_only
def test_f9_symlinked_dist_is_judged_by_its_target(tmp_path):
    root = _checkout(tmp_path)
    real = tmp_path / "elsewhere"
    (root / "web" / "dist").rename(real)
    (root / "web" / "dist").symlink_to(real)
    assert default_ui_dir(root) == root / "web" / "dist"  # user-owned, 0755 target
    os.chmod(real, 0o777)
    assert default_ui_dir(root) is None


@posix_only
def test_f9_symlinked_index_is_judged_by_its_target(tmp_path):
    root = _checkout(tmp_path)
    target = tmp_path / "index-elsewhere.html"
    target.write_text("<!doctype html>")
    os.chmod(target, 0o666)
    (root / "web" / "dist" / "index.html").unlink()
    (root / "web" / "dist" / "index.html").symlink_to(target)
    assert default_ui_dir(root) is None


@posix_only
@pytest.mark.parametrize("rel,mode", [("web/dist/assets", 0o777),
                                      ("web/dist/assets/app.js", 0o666),
                                      ("web", 0o777)])
def test_f9_rw8_writable_scripts_or_parent_are_refused(tmp_path, rel, mode):
    root = _checkout(tmp_path)
    os.chmod(root / rel, mode)
    assert default_ui_dir(root) is None


@posix_only
def test_f9_fact_a_writable_parent_lets_dist_be_swapped_after_the_check(tmp_path):
    """Impact of RW8 (TOCTOU): the check runs once at start-up; StaticFiles serves by path, so
    whoever can write web/ can rename dist and plant another UI afterwards, and the server
    serves it on its own origin (the launch origin).

    RW8 retarget (implementer, web-verification.md §9): this fact pinned the defect, so the fix
    inverts it. A world-writable web/ is now refused; with web/ restored, the same swap (done
    here by the user, who can always write web/) is no longer served: the server serves the
    pinned inode and answers 503 once dist is replaced."""
    root = _checkout(tmp_path)
    os.chmod(root / "web", 0o777)
    assert default_ui_dir(root) is None
    os.chmod(root / "web", 0o755)
    dist = default_ui_dir(root)
    assert dist is not None
    app = create_app(AeroForgeService(tmp_path / "home"), token=TOK, port=47760, ui_dir=dist)
    client = TestClient(app, base_url="http://127.0.0.1:47760")
    assert b"/assets/app.js" in client.get("/").content
    (root / "web" / "dist").rename(root / "web" / "dist.old")  # needs write on web/ only
    (root / "web" / "dist").mkdir()
    (root / "web" / "dist" / "index.html").write_text("PLANTED-UI")
    swapped = client.get("/")
    assert swapped.text != "PLANTED-UI" and swapped.status_code == 503


# =========================================================================================
# F10 — RW3: mode selection
# =========================================================================================
def test_f10_choose_ui_dir_precedence(tmp_path):
    d = tmp_path / "d"

    def default() -> Path:
        return tmp_path / "default"

    assert choose_ui_dir(d, None, no_serve_ui=False, default=default) == d
    assert choose_ui_dir(d, ["http://127.0.0.1:5173"], no_serve_ui=False, default=default) == d
    assert choose_ui_dir(None, None, no_serve_ui=True, default=default) is None
    assert choose_ui_dir(None, ["http://127.0.0.1:5173"], no_serve_ui=False,
                         default=default) is None
    assert choose_ui_dir(None, [], no_serve_ui=False, default=default) is None  # [] is given
    assert choose_ui_dir(None, None, no_serve_ui=False, default=default) == tmp_path / "default"


def test_f10_served_mode_keeps_the_dev_origins(tmp_path):
    """Fact used by RW7: a server that serves its own UI (explicit or default) still accepts
    the default dev origins 47611 as UI origins, the exchange included."""
    root = _checkout(tmp_path)
    app = create_app(AeroForgeService(tmp_path / "home"), token=TOK, port=47760,
                     ui_dir=root / "web" / "dist")
    assert app.state.launch_origin == "http://127.0.0.1:47760"
    assert "http://127.0.0.1:47611" in app.state.ui_origins


# =========================================================================================
# F12 — the guard on raw ASGI scopes (paths without a leading slash, odd methods)
# =========================================================================================
def _guard_call(path: str, method: str = "GET", headers: list | None = None) -> tuple[int, bool]:
    called = False

    async def app(scope, receive, send):
        nonlocal called
        called = True
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"APP"})

    g = LocalApiGuard(app, token=TOK, hosts=["127.0.0.1:47760"],
                      origins=["http://127.0.0.1:47760"], serve_ui=True)
    status = 0

    async def send(msg):
        nonlocal status
        if msg["type"] == "http.response.start":
            status = msg["status"]

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    scope = {"type": "http", "method": method, "path": path, "raw_path": path.encode(),
             "query_string": b"", "root_path": "",
             "headers": [(b"host", b"127.0.0.1:47760"), *(headers or [])]}
    asyncio.run(g(scope, receive, send))
    return status, called


@pytest.mark.parametrize("path", [
    "api/projects", "", "*", "http://127.0.0.1:47760/api/projects",
    "HTTP://127.0.0.1:47760/api/projects", "https://x/api/projects", "127.0.0.1:47760",
    "\\api\\projects", "http:/api/projects", "/api", "/api/", "/api/projects",
    "/api/events", "/api/auth/launch-code",
])
@pytest.mark.parametrize("method", ["GET", "HEAD", "get", "Get", "POST", "PUT", "DELETE",
                                    "PATCH", "CONNECT", "TRACE"])
def test_f12_guard_needs_the_token_off_origin_form_and_under_api(path, method):
    status, called = _guard_call(path, method)
    assert status == 401 and not called


@pytest.mark.parametrize("path", ["/", "/index.html", "/assets/app.js", "//api/projects",
                                  "/API/projects", "/x/../api/projects", "/apix", "/api;x"])
def test_f12_guard_public_static_paths_are_only_origin_form_outside_api(path):
    """These pass the guard without a token (static, served UI). That they never reach an API
    route is checked live (the router only has /api/... and /openapi.json routes)."""
    status, called = _guard_call(path, "GET")
    assert called and status == 200


def test_f12_only_openapi_and_api_routes_besides_the_static_mount(tmp_path):
    """Every route that is not the static mount is /openapi.json or under /api/, so a path the
    guard treats as public (origin-form, outside /api) can only reach the mount."""
    root = _checkout(tmp_path)
    app = create_app(AeroForgeService(tmp_path / "home"), token=TOK, port=47760,
                     ui_dir=root / "web" / "dist")
    paths = [getattr(r, "path", None) for r in app.routes]
    assert paths[-1] == "" or paths[-1] == "/"  # the mount is last
    others = paths[:-1]
    assert all(p == "/openapi.json" or p.startswith("/api/") for p in others), others
