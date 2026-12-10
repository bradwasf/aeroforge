"""Independent combined re-check (web + service): token bootstrap, in-process.

Expectations C1-C9, C14-C16 and C19 are in ``validation/reports/web-verification.md`` §6.1,
written and committed before these tests ran. A confirmed defect is a strict xfail named with
its ``RW`` id.

The oracle for the launch-code format is an independent re-implementation of the formula in
``docs/api.md`` ("Launch codes"), built from :mod:`hmac`/:mod:`hashlib` here, not imported from
the implementation.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import inspect
import json
import os
import re
import stat
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from aeroforge.server import security as SEC
from aeroforge.server.app import ALLOWED_ORIGINS, create_app
from aeroforge.server.security import (
    LAUNCH_CODE_TTL_S,
    LaunchCodes,
    mint_launch_code,
    read_launch_origin,
    token_file,
    validate_ui_origin,
    write_launch_origin,
    write_token_file,
)
from aeroforge.service import AeroForgeService

ROOT = Path(__file__).resolve().parents[1]
UI = ALLOWED_ORIGINS[0]
P = 47610  # create_app's default port
POSIX = os.name != "nt"
TOK = "verify-recheck-token-" + "x" * 22  # 43 chars, like token_urlsafe(32); a test value
CTX = b"aeroforge-launch-code-v1"  # docs/api.md


def _b64d(code: str) -> bytes:
    return base64.urlsafe_b64decode(code + "=" * (-len(code) % 4))


def _oracle_code(token: str, expiry: int, nonce: bytes) -> str:
    """docs/api.md: base64url(expiry ‖ nonce ‖ HMAC-SHA256(K, context ‖ expiry ‖ nonce)),
    K = HMAC-SHA256(token, context); no padding."""
    k = hmac.new(token.encode(), CTX, hashlib.sha256).digest()
    head = expiry.to_bytes(8, "big") + nonce
    return base64.urlsafe_b64encode(head + hmac.new(k, CTX + head, hashlib.sha256).digest()
                                    ).rstrip(b"=").decode()


class Clock:
    def __init__(self, t: float = 1_000_000.0):
        self.t = t

    def __call__(self) -> float:
        return self.t


@pytest.fixture
def svc(tmp_path):
    return AeroForgeService(tmp_path / "home")


@pytest.fixture
def app(svc):
    return create_app(svc, session=svc.local_session("alice"))


def _client(app, origin=UI, tok=None):
    h = {"Content-Type": "application/json"}
    if origin:
        h["Origin"] = origin
    if tok:
        h["Authorization"] = f"Bearer {tok}"
    return TestClient(app, base_url=f"http://127.0.0.1:{P}", headers=h)


def _exchange(app, code, origin=UI):
    return _client(app, origin).post("/api/auth/exchange", json={"code": code})


# =========================================================================================
# C1 / C2 — format, key derivation, no leak
# =========================================================================================
def test_c1_code_matches_an_independent_implementation_of_the_documented_formula():
    code = mint_launch_code(TOK, now=1_000_000.0)
    assert len(code) == 75 and re.fullmatch(r"[A-Za-z0-9_-]{75}", code)
    raw = _b64d(code)
    assert len(raw) == 56
    expiry, nonce = int.from_bytes(raw[:8], "big"), raw[8:24]
    assert expiry == 1_000_300
    assert _oracle_code(TOK, expiry, nonce) == code  # bit-identical MAC


def test_c1_key_derivation_is_plain_hmac_sha256():
    src = inspect.getsource(SEC._launch_key) + inspect.getsource(SEC.mint_launch_code)
    assert "hmac.new(" in src and "hashlib.sha256" in src
    assert SEC._launch_key(TOK) == hmac.new(TOK.encode(), CTX, hashlib.sha256).digest()


def test_c2_codes_do_not_contain_the_token_or_the_key_and_nonces_are_unique():
    key = hmac.new(TOK.encode(), CTX, hashlib.sha256).digest()
    nonces = set()
    for _ in range(1000):
        code = mint_launch_code(TOK)
        raw = _b64d(code)
        assert TOK not in code and TOK.encode() not in raw and key not in raw
        nonces.add(raw[8:24])
    assert len(nonces) == 1000


def test_c2_launch_code_endpoint_returns_no_token(app):
    tok = app.state.api_token
    r = _client(app, origin=None, tok=tok).post("/api/auth/launch-code")
    assert r.status_code == 200 and tok not in r.text
    assert r.headers["cache-control"] == "no-store"
    body = r.json()
    assert body["url"].endswith("#launch=" + body["code"]) and body["expires_in_s"] == 300


# =========================================================================================
# C3 — replay, including base64 variants that decode to the same bytes
# =========================================================================================
_ALPHA = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"


def _variants(code: str) -> list[str]:
    """Other spellings of the same 56 bytes: the last character carries 2 unused bits, and the
    lenient decoder also takes the standard alphabet's ``+``/``/``."""
    last = _ALPHA.index(code[-1])
    out = [code[:-1] + _ALPHA[(last & ~3) | b] for b in range(4)]
    out += [code.replace("-", "+").replace("_", "/")]
    return [v for v in dict.fromkeys(out) if v != code]


def _code_with_dash(lc: LaunchCodes) -> str:
    for _ in range(2000):
        c = lc.mint()
        if "-" in c or "_" in c:
            return c
    raise AssertionError("no code with - or _ in 2000 tries")


def test_c3_variants_decode_to_the_same_bytes():
    lc = LaunchCodes(TOK)
    code = _code_with_dash(lc)
    vs = _variants(code)
    assert len(vs) >= 4
    for v in vs:
        assert len(v) == 75 and base64.urlsafe_b64decode(v + "=") == _b64d(code)


def test_c3_a_used_code_and_all_its_spellings_are_refused():
    lc = LaunchCodes(TOK)
    code = _code_with_dash(lc)
    assert lc.redeem(code) is True
    assert lc.redeem(code) is False
    for v in _variants(code):
        assert lc.redeem(v) is False, v


def test_c3_a_variant_used_first_burns_the_original():
    lc = LaunchCodes(TOK)
    code = _code_with_dash(lc)
    v = _variants(code)[0]
    assert lc.redeem(v) is True
    assert lc.redeem(code) is False


def test_c3_padding_and_whitespace_forms_are_refused():
    lc = LaunchCodes(TOK)
    code = lc.mint()
    for bad in (code + "=", " " + code, code + "\n", code[:37] + " " + code[38:]):
        assert lc.redeem(bad) is False, repr(bad)
    assert lc.redeem(code) is True


def test_c3_refused_exchanges_do_not_burn_the_code(app):
    code = app.state.launch_codes.mint()
    assert _exchange(app, code, origin=None).status_code == 401  # no Origin: token required
    assert _exchange(app, code, origin="http://evil.example").status_code == 403
    assert _exchange(app, code, origin="null").status_code == 403
    r = _exchange(app, code)
    assert r.status_code == 200 and r.json() == {"token": app.state.api_token}
    assert _exchange(app, code).status_code == 401


# =========================================================================================
# C4 — race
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


def test_c4_concurrent_redeems_of_one_code_succeed_exactly_once():
    for _ in range(20):
        lc = LaunchCodes(TOK)
        code = lc.mint()
        wins = _race(lambda lc=lc, code=code: lc.redeem(code), 64)
        assert len(wins) == 64 and wins.count(True) == 1, wins.count(True)


# =========================================================================================
# C5 / C6 — expiry boundaries and clock changes
# =========================================================================================
def test_c5_expiry_boundaries():
    clk = Clock(1_000_000.0)
    lc = LaunchCodes(TOK, clock=clk)
    a, b, c = lc.mint(), lc.mint(), lc.mint()  # expiry 1_000_300
    assert int.from_bytes(_b64d(a)[:8], "big") == 1_000_300
    clk.t = 1_000_299.999
    assert lc.redeem(a) is True
    clk.t = 1_000_300.0
    assert lc.redeem(b) is False  # now == expiry: dead
    clk.t = 1_000_300.001
    assert lc.redeem(c) is False


def test_c5_codes_minted_for_a_longer_life_are_refused():
    clk = Clock(1_000_000.0)
    lc = LaunchCodes(TOK, clock=clk)
    assert lc.redeem(mint_launch_code(TOK, ttl_s=LAUNCH_CODE_TTL_S + 5, now=clk.t)) is True
    assert lc.redeem(mint_launch_code(TOK, ttl_s=LAUNCH_CODE_TTL_S + 6, now=clk.t)) is False
    assert lc.redeem(mint_launch_code(TOK, ttl_s=10**9, now=clk.t)) is False


def test_c6_clock_moving_backwards_does_not_extend_a_fresh_code_beyond_its_bound():
    clk = Clock(1_000_000.0)
    lc = LaunchCodes(TOK, clock=clk)
    code = lc.mint()
    clk.t -= 10  # small step back (NTP): expiry is now > now + 305 → refused, not extended
    assert lc.redeem(code) is False
    clk.t += 10
    assert lc.redeem(code) is True


@pytest.mark.xfail(strict=True, reason="RW1: LaunchCodes purges used nonces by wall-clock "
                   "expiry; after the clock jumps forward past a used code's expiry and then "
                   "steps back, the used code is accepted again (replay)")
def test_c6_used_code_stays_used_across_a_forward_then_backward_clock_jump():
    clk = Clock(1_000_000.0)
    lc = LaunchCodes(TOK, clock=clk)
    used = lc.mint()
    assert lc.redeem(used) is True
    clk.t += 400  # wall clock jumps forward past the code's expiry
    assert lc.redeem(lc.mint()) is True  # any later redeem purges the replay set
    clk.t -= 400  # … and is stepped back
    assert lc.redeem(used) is False, "a used launch code was accepted a second time"


# =========================================================================================
# C7 — forged, truncated and malformed codes (never 500, never the token)
# =========================================================================================
def test_c7_every_flipped_bit_is_refused():
    lc = LaunchCodes(TOK)
    raw = bytearray(_b64d(lc.mint()))
    for i in range(len(raw)):
        for bit in (0, 7):
            f = bytearray(raw)
            f[i] ^= 1 << bit
            assert lc.redeem(base64.urlsafe_b64encode(bytes(f)).rstrip(b"=").decode()) is False


def test_c7_code_from_another_token_and_odd_lengths_are_refused():
    lc = LaunchCodes(TOK)
    assert lc.redeem(mint_launch_code(TOK + "y")) is False
    code = lc.mint()
    for bad in (code[:-1], code + "A", code[:74], "", "é" * 75, None, 12, [code], {"c": code}):
        assert lc.redeem(bad) is False, repr(bad)[:40]


@pytest.mark.parametrize("body", [
    {"code": 123}, {"code": None}, {"code": ["x"]}, {"code": {"a": 1}}, {"code": ""},
    {"code": "A" * 257}, {}, {"code": "A" * 75, "extra": 1}, {"code": "é" * 75},
    {"code": "A" * 75}, [], "x", 1,
])
def test_c7_exchange_bodies_never_500_and_never_leak(app, body):
    r = _client(app).post("/api/auth/exchange", content=json.dumps(body))
    assert r.status_code in (401, 422), (r.status_code, r.text)
    assert app.state.api_token not in r.text


# =========================================================================================
# C8 — constant-time MAC comparison, before the secret-dependent checks
# =========================================================================================
def test_c8_mac_compared_with_compare_digest_before_expiry_and_nonce(monkeypatch):
    src = inspect.getsource(LaunchCodes.redeem)
    i_cmp = src.index("hmac.compare_digest(mac, want)")
    assert i_cmp < src.index("int.from_bytes(head[:8]") < src.index("self._used")
    assert not re.search(r"mac\s*[!=]=|want\s*[!=]=|[!=]=\s*(mac|want)\b", src)
    calls = []
    real = hmac.compare_digest
    monkeypatch.setattr(SEC.hmac, "compare_digest",
                        lambda a, b: calls.append((len(a), len(b))) or real(a, b))
    lc = LaunchCodes(TOK)
    raw = bytearray(_b64d(lc.mint()))
    raw[-1] ^= 1
    assert lc.redeem(base64.urlsafe_b64encode(bytes(raw)).rstrip(b"=").decode()) is False
    assert calls == [(32, 32)]


def test_c8_bearer_token_compare_is_constant_time_too():
    src = inspect.getsource(SEC.LocalApiGuard._token_ok)
    assert "hmac.compare_digest" in src and "==" not in src


# =========================================================================================
# C9 — an Origin-forging local process without a valid code
# =========================================================================================
def test_c9_junk_codes_with_a_forged_ui_origin_get_401_and_grow_nothing(app):
    used = app.state.launch_codes._used
    before = len(used)
    c = _client(app)
    for i in range(300):
        junk = base64.urlsafe_b64encode(os.urandom(56)).rstrip(b"=").decode()
        r = c.post("/api/auth/exchange", json={"code": junk if i % 2 else junk[:40]})
        assert r.status_code == 401 and app.state.api_token not in r.text
    assert len(used) == before


def test_c9_token_free_exchange_keeps_the_body_limit_and_json_only(svc):
    small = create_app(svc, session=svc.local_session("alice"), max_body_bytes=1024)
    c = _client(small)
    big = json.dumps({"code": "A" * 4000})
    r = c.post("/api/auth/exchange", content=big)
    assert r.status_code == 413
    r = c.post("/api/auth/exchange", content='{"code":"x"}', headers={"Content-Type": "text/plain"})
    assert r.status_code == 415


def test_c9_exchange_is_post_only(app):
    c = _client(app)
    for m in ("GET", "PUT", "DELETE", "PATCH"):
        r = c.request(m, "/api/auth/exchange")
        assert r.status_code == 401, m  # not public for anything but a UI-Origin POST


# =========================================================================================
# C14 — the recorded launch origin and the `aeroforge ui` redirect page
# =========================================================================================
def test_c14_origin_file_mode_contents_and_symlink(tmp_path):
    tfile = token_file(47721, tmp_path / "st")
    write_token_file(tfile, TOK)
    victim = tmp_path / "victim.txt"
    victim.write_text("keep")
    ofile = tfile.with_name("ui-origin-47721")
    ofile.symlink_to(victim)
    write_launch_origin(tfile, "http://127.0.0.1:5173")
    assert victim.read_text() == "keep"  # the planted symlink was replaced, not followed
    assert not ofile.is_symlink() and ofile.read_text() == "http://127.0.0.1:5173\n"
    if POSIX:
        assert stat.S_IMODE(ofile.stat().st_mode) == 0o600
        assert stat.S_IMODE(ofile.parent.stat().st_mode) == 0o700
    assert read_launch_origin(47721, tmp_path / "st") == "http://127.0.0.1:5173"
    with pytest.raises(ValueError):
        write_launch_origin(tfile, "http://evil.example:80")


@pytest.mark.parametrize("content", [
    "http://evil.example:80", "http://127.0.0.1:5173/x", "junk", "", "http://127.0.0.1:5173\nx",
    "http://0.0.0.0:5173", "javascript:alert(1)",
])
def test_c14_tampered_origin_file_is_ignored_and_ui_falls_back(tmp_path, monkeypatch, content):
    import webbrowser

    from aeroforge.cli import main

    st = tmp_path / "st"
    tfile = token_file(47722, st)
    write_token_file(tfile, TOK)
    tfile.with_name("ui-origin-47722").write_text(content)
    assert read_launch_origin(47722, st) is None
    opened: list[str] = []
    monkeypatch.setattr(webbrowser, "open", lambda u, *a, **k: opened.append(u) or True)
    monkeypatch.delenv("AEROFORGE_AGENT_CONTEXT", raising=False)
    assert main(["ui", "--port", "47722", "--state-dir", str(st)]) == 0
    page = st / "server" / "open-ui-47722.html"
    html = page.read_text()
    assert f'"{UI}/#launch=' in html and TOK not in html
    if POSIX:
        assert stat.S_IMODE(page.stat().st_mode) == 0o600


def test_c14_redirect_page_symlink_is_not_followed(tmp_path, monkeypatch):
    import webbrowser

    from aeroforge.cli import main

    st = tmp_path / "st"
    tfile = token_file(47723, st)
    write_token_file(tfile, TOK)
    victim = tmp_path / "victim.html"
    victim.write_text("keep")
    (st / "server" / "open-ui-47723.html").symlink_to(victim)
    monkeypatch.setattr(webbrowser, "open", lambda u, *a, **k: True)
    monkeypatch.delenv("AEROFORGE_AGENT_CONTEXT", raising=False)
    assert main(["ui", "--port", "47723", "--state-dir", str(st)]) == 0
    assert victim.read_text() == "keep"
    assert not (st / "server" / "open-ui-47723.html").is_symlink()


# =========================================================================================
# C15 — --ui-origin validation
# =========================================================================================
@pytest.mark.parametrize("origin", [
    "http://127.0.0.1:5173", "https://127.0.0.1:5173", "http://127.0.0.2:5173",
    "http://localhost:5173", "http://[::1]:5173", "http://127.0.0.1:1", "http://127.0.0.1:65535",
])
def test_c15_loopback_origins_are_accepted(origin):
    assert validate_ui_origin(origin) == origin


@pytest.mark.parametrize("origin", [
    "*", "http://*:5173", "http://127.0.0.1:*", "http://*.localhost:5173",
    "http://127.0.0.1:5173/", "http://127.0.0.1:5173/x", "http://127.0.0.1:5173?", "http://127.0.0.1:5173?a",
    "http://127.0.0.1:5173#", "http://127.0.0.1:5173#a", "http://u@127.0.0.1:5173", "http://u:p@127.0.0.1:5173",
    "http://127.0.0.1", "http://127.0.0.1:", "http://127.0.0.1:0", "http://127.0.0.1:65536",
    "http://127.0.0.1:99999", "http://127.0.0.1:-1", "http://127.0.0.1:+80", "http://127.0.0.1:0x50",
    "http://example.com:80", "http://192.168.1.2:5173", "http://10.0.0.1:5173", "http://0.0.0.0:5173",
    "http://127.1:5173", "http://2130706433:5173", "http://0x7f000001:5173", "http://127.000.000.001:5173",
    "http://[::ffff:127.0.0.1]:5173", "http://[0:0:0:0:0:0:0:1]:5173", "http://[::1%25lo0]:5173",
    "http://[::]:5173", "http://localhost.:5173", "http://LOCALHOST:5173", "HTTP://127.0.0.1:5173",
    "http://Localhost:5173", "http://localhost.localdomain:5173", "http://foo.localhost:5173",
    "ws://127.0.0.1:5173", "file://127.0.0.1:5173", "null", "", " http://127.0.0.1:5173",
    "http://127.0.0.1:5173 ", "http://127.0.0.1:51\t73", "http://127.0.0.1:5173\n",
    "http://127.0.0.1:5173\\", "http:\\\\127.0.0.1:5173", "//127.0.0.1:5173", "127.0.0.1:5173",
])
def test_c15_bad_origins_are_refused(origin):
    with pytest.raises(ValueError):
        validate_ui_origin(origin)


@pytest.mark.xfail(strict=True, reason="RW5 (nit): a leading-zero port is accepted verbatim; "
                   "browsers serialise the origin as ':5173', so the entry never matches a real "
                   "Origin (harmless, but not the 'exact origin' the docs promise)")
@pytest.mark.parametrize("origin", ["http://127.0.0.1:05173", "http://localhost:0080"])
def test_c15_leading_zero_port_is_refused(origin):
    with pytest.raises(ValueError):
        validate_ui_origin(origin)


def test_c15_cli_refuses_bad_origins_before_binding(tmp_path):
    import subprocess
    import sys

    env = {k: v for k, v in os.environ.items() if not k.startswith("AEROFORGE_")}
    env["AEROFORGE_STATE_DIR"] = str(tmp_path / "st")
    for bad in ("http://*:5173", "http://192.168.1.2:5173", "http://127.0.0.1:5173/"):
        r = subprocess.run([sys.executable, "-c", "from aeroforge.server.cli import main; main()",
                            "--port", "47724", "--home", str(tmp_path / "h"), "--ui-origin", bad],
                           env=env, capture_output=True, text=True, timeout=60)
        assert r.returncode == 2 and "--ui-origin" in r.stderr, (bad, r.stderr[-300:])
    assert not (tmp_path / "st" / "server" / "api-token-47724").exists()


# =========================================================================================
# C16 — one list feeds Host, Origin, CORS, the WebSocket guard and the WebSocket handler
# =========================================================================================
X = "http://127.0.0.1:5173"


@pytest.fixture
def xapp(svc):
    return create_app(svc, session=svc.local_session("alice"), ui_origins=[X])


def test_c16_every_consumer_uses_the_configured_list(xapp):
    tok = xapp.state.api_token
    guard = next(m for m in xapp.user_middleware if m.cls is SEC.LocalApiGuard)
    cors = next(m for m in xapp.user_middleware if m.cls.__name__ == "CORSMiddleware")
    assert list(guard.kwargs["origins"]) == [X]
    assert list(cors.kwargs["allow_origins"]) == [X]
    assert set(guard.kwargs["hosts"]) == {f"127.0.0.1:{P}", f"localhost:{P}", f"[::1]:{P}",
                                          "127.0.0.1:5173"}
    assert xapp.state.launch_origin == X and xapp.state.ui_origins == [X]
    ok = TestClient(xapp, base_url="http://127.0.0.1:5173",
                    headers={"Authorization": f"Bearer {tok}", "Origin": X})
    assert ok.get("/api/projects").status_code == 200
    # the defaults are gone everywhere
    old = TestClient(xapp, base_url=f"http://127.0.0.1:{P}",
                     headers={"Authorization": f"Bearer {tok}", "Origin": UI})
    assert old.get("/api/projects").status_code == 403
    assert TestClient(xapp, base_url="http://127.0.0.1:47611",
                      headers={"Authorization": f"Bearer {tok}"}).get("/api/projects").status_code == 421
    pre = {"Access-Control-Request-Method": "POST",
           "Access-Control-Request-Headers": "authorization,content-type"}
    r = TestClient(xapp, base_url=f"http://127.0.0.1:{P}").options(
        "/api/projects", headers={**pre, "Origin": X})
    assert r.status_code == 200 and r.headers["access-control-allow-origin"] == X
    r = TestClient(xapp, base_url=f"http://127.0.0.1:{P}").options(
        "/api/projects", headers={**pre, "Origin": UI})
    assert "access-control-allow-origin" not in r.headers
    # exchange
    code = xapp.state.launch_codes.mint()
    assert _exchange(xapp, code, origin=UI).status_code == 403
    assert _exchange(xapp, code, origin=X).json() == {"token": tok}


def _ws_into(asgi_app, origin, protocols):
    """A WebSocket handshake straight into an ASGI app; returns the first message it sends."""
    import asyncio

    scope = {"type": "websocket", "asgi": {"version": "3.0"}, "path": "/api/events",
             "raw_path": b"/api/events", "query_string": b"", "root_path": "", "scheme": "ws",
             "headers": [(b"host", f"127.0.0.1:{P}".encode()), (b"origin", origin.encode()),
                         (b"sec-websocket-protocol", ", ".join(protocols).encode())],
             "subprotocols": protocols, "client": ("127.0.0.1", 50001),
             "server": ("127.0.0.1", P), "extensions": {}}
    sent: list[dict] = []
    q = [{"type": "websocket.connect"}]

    async def receive():
        if q:
            return q.pop(0)
        await asyncio.sleep(0.2)
        return {"type": "websocket.disconnect", "code": 1000}

    async def send(msg):
        sent.append(msg)

    async def run():
        await asyncio.wait_for(asgi_app(scope, receive, send), 10)

    asyncio.run(run())
    return sent[0] if sent else None


def test_c16_websocket_handler_check_uses_the_same_list_without_the_guard(xapp):
    tok = xapp.state.api_token
    protos = ["aeroforge.v1", f"aeroforge.token.{tok}"]
    # app.router has no middleware: only the handler's own defence-in-depth check applies
    assert _ws_into(xapp.router, UI, protos)["type"] == "websocket.close"
    first = _ws_into(xapp.router, X, protos)
    assert first["type"] == "websocket.accept" and first.get("subprotocol") == "aeroforge.v1"


def test_c16_settings_api_cannot_change_the_origin_list(app):
    tok = app.state.api_token
    c = _client(app, origin=None, tok=tok)
    for body in ({"execution": {}, "ui_origins": ["http://127.0.0.1:1"]},
                 {"execution": {"ui_origins": ["http://127.0.0.1:1"]}},
                 {"ui_origin": "http://127.0.0.1:1"}):
        assert c.put("/api/settings", json=body).status_code == 422, body
    assert app.state.ui_origins == ALLOWED_ORIGINS


def test_c16_no_agent_tool_takes_an_origin_or_host_argument():
    from aeroforge.service.tools import tool_catalog

    for spec in tool_catalog():
        props = json.dumps(spec.__dict__, default=str).lower()
        for word in ("origin", "ui_dir", "\"host", "token", "launch"):
            assert word not in props, (spec.name, word)
    hits = []
    for f in (ROOT / "python" / "aeroforge").rglob("*.py"):
        if "server" in f.parts:
            continue
        t = f.read_text()
        if re.search(r"ui_origin|LaunchCodes|write_launch_origin|ALLOWED_ORIGINS", t):
            hits.append(str(f.relative_to(ROOT)))
    assert hits == ["python/aeroforge/cli.py"], hits  # only `aeroforge ui` (reads, never sets)


# =========================================================================================
# C19 — RS1 and RS5 (RS2 and RS4 are in verify_service_recheck_http.py, retargeted)
# =========================================================================================
def test_c19_rs1_swagger_and_redoc_are_gone(app):
    c = _client(app, origin=None, tok=app.state.api_token)
    for p in ("/docs", "/redoc", "/docs/oauth2-redirect"):
        assert c.get(p).status_code == 404, p
    assert "cdn.jsdelivr" not in json.dumps(c.get("/openapi.json").json())


def test_c19_rs5_security_md_lists_every_token_free_path():
    text = (ROOT / "SECURITY.md").read_text()
    for needle in ("/api/health", "/openapi.json", "/api/auth/exchange", "--ui-dir", "/docs"):
        assert needle in text, needle


@pytest.mark.xfail(strict=True, reason="RW6 (nit): docs/api.md's CLI section says `aeroforge ui` "
                   "'asks the server for a new launch code', but it mints the code offline from "
                   "the token file (aeroforge/cli.py `_open_ui`, and docs/api.md's own auth "
                   "section); the adapted test's docstring repeats the wrong description")
def test_rw6_docs_describe_how_aeroforge_ui_gets_its_code():
    src = inspect.getsource(__import__("aeroforge.cli", fromlist=["_open_ui"])._open_ui)
    assert "mint_launch_code(token)" in src and "urlopen" not in src and "http.client" not in src
    api_md = (ROOT / "docs" / "api.md").read_text()
    assert "asks the server for a new launch code" not in api_md
