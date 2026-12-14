"""Web UI sign-in and UI-origin configuration (feat/web token bootstrap, docs/api.md).

* Launch codes: single use, limited lifetime, bounded count; the exchange hands out the token
  only to a request whose ``Origin`` is a UI origin, never caches, and is the only token-less
  ``POST``.
* Configurable UI origins (``--ui-origin``): exact loopback origins only; they replace the
  defaults for CORS, HTTP Origin checks, the WebSocket and the Host allow-list.
* Served UI (``--ui-dir``): static files are public but Host-checked, get a strict CSP header;
  the API behind them still needs the token; the app's own origin becomes a UI origin.
* Report HTML carries its own CSP meta tag (holds when opened from disk).

Expected values are the rules stated in docs/api.md, fixed before running.
"""

from __future__ import annotations

import pytest
import service_toy_plugins as TP
from api_client import BASE_URL, api_client
from fastapi.testclient import TestClient
from starlette.testclient import WebSocketDenialResponse
from starlette.websockets import WebSocketDisconnect

from aeroforge.server.app import ALLOWED_ORIGINS, REPORT_HEADERS, create_app, ui_csp
from aeroforge.server.security import (
    EXCHANGE_PATH,
    TOKEN_SUBPROTOCOL_PREFIX,
    WS_SUBPROTOCOL,
    LaunchCodes,
    mint_launch_code,
    validate_ui_origin,
)
from aeroforge.service import AeroForgeService

UI = ALLOWED_ORIGINS[0]
EVIL = "http://evil.example"


@pytest.fixture
def svc(tmp_path):
    return AeroForgeService(tmp_path / "home", plugins=TP.plugins())


@pytest.fixture
def app(svc):
    return create_app(svc, session=svc.local_session("alice"))


def _anon(app, origin: str | None = UI) -> TestClient:
    return TestClient(app, base_url=BASE_URL, headers={"Origin": origin} if origin else {})


def _mint(app) -> str:
    r = api_client(app).post("/api/auth/launch-code")
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    body = r.json()
    assert body["url"] == f"{app.state.launch_origin}/#launch={body['code']}"
    assert app.state.api_token not in body["url"]
    return body["code"]


# =========================================================================================
# launch codes
# =========================================================================================
def test_launch_code_is_single_use_and_does_not_reveal_the_token():
    tok = "T" * 43
    codes = LaunchCodes(tok)
    c = codes.mint()
    assert len(c) == 75 and tok not in c
    assert codes.redeem(c) is True
    assert codes.redeem(c) is False


def test_cli_minted_code_is_accepted_once_by_the_server_holding_the_token():
    tok, other = "A" * 43, "B" * 43
    c = mint_launch_code(tok)
    assert not LaunchCodes(other).redeem(c)  # another server (token) refuses it
    codes = LaunchCodes(tok)
    assert codes.redeem(c) and not codes.redeem(c)


def test_launch_code_expires_and_long_lived_codes_are_refused():
    now = [1_000_000.0]
    codes = LaunchCodes("T" * 43, ttl_s=5, clock=lambda: now[0])
    c1, c2 = codes.mint(), codes.mint()
    now[0] += 4.0
    assert codes.redeem(c1)
    now[0] += 1.5  # 5.5 s after minting
    assert not codes.redeem(c2)
    far = mint_launch_code("T" * 43, ttl_s=3600, now=now[0])
    assert not codes.redeem(far)


def test_tampered_or_junk_codes_are_refused():
    codes = LaunchCodes("T" * 43)
    c = codes.mint()
    flipped = c[:-2] + ("A" if c[-2] != "A" else "B") + c[-1]
    for junk in (None, 1, "", "x" * 75, "x" * 257, ["a"], {"code": c}, flipped, c + "A",
                 c[:-1], "*" * 75):
        assert codes.redeem(junk) is False
    assert codes.redeem(c)


def test_exchange_gives_the_token_once_to_a_ui_origin(app):
    code = _mint(app)
    r = _anon(app).post(EXCHANGE_PATH, json={"code": code})
    assert r.status_code == 200 and r.json() == {"token": app.state.api_token}
    assert r.headers["cache-control"] == "no-store"
    r = _anon(app).post(EXCHANGE_PATH, json={"code": code})
    assert r.status_code == 401 and r.json()["error"]["code"] == "invalid_launch_code"
    assert app.state.api_token not in r.text


@pytest.mark.parametrize("origin", [None, EVIL, "null", "http://localhost:47612",
                                    "http://127.0.0.1:47611.evil.example"])
def test_exchange_refuses_requests_without_a_ui_origin(app, origin):
    code = _mint(app)
    r = _anon(app, origin).post(EXCHANGE_PATH, json={"code": code})
    # no Origin: the ordinary rule (token required) → 401; a foreign Origin → 403
    assert r.status_code == (401 if origin is None else 403)
    assert app.state.api_token not in r.text
    # the refused attempt did not burn the code
    assert _anon(app).post(EXCHANGE_PATH, json={"code": code}).status_code == 200


def test_exchange_needs_json_and_a_code(app):
    code = _mint(app)
    c = _anon(app)
    r = c.post(EXCHANGE_PATH, content=code.encode(), headers={"Content-Type": "text/plain"})
    assert r.status_code == 415
    assert c.post(EXCHANGE_PATH, json={}).status_code == 422
    assert c.post(EXCHANGE_PATH, json={"code": "wrong"}).status_code == 401


def test_exchange_is_post_only_and_minting_needs_the_token(app):
    assert _anon(app).get(EXCHANGE_PATH).status_code == 401  # not a public GET
    assert _anon(app).post("/api/auth/launch-code").status_code == 401
    assert _anon(app, None).post("/api/auth/launch-code").status_code == 401
    r = api_client(app, headers={"Origin": EVIL}).post("/api/auth/launch-code")
    assert r.status_code == 403


def test_exchange_from_a_rebound_host_is_421(app):
    code = _mint(app)
    c = TestClient(app, base_url="http://attacker.example:47610",
                   headers={"Origin": "http://attacker.example:47610"})
    assert c.post(EXCHANGE_PATH, json={"code": code}).status_code == 421


# =========================================================================================
# configurable UI origins
# =========================================================================================
@pytest.mark.parametrize("origin", ["http://127.0.0.1:5173", "http://localhost:1",
                                    "https://localhost:8443", "http://[::1]:5173",
                                    "http://127.0.0.2:5173"])
def test_valid_ui_origins(origin):
    assert validate_ui_origin(origin) == origin


@pytest.mark.parametrize("origin", [
    "*", "http://*:5173", "http://127.0.0.1:*", "http://127.0.0.1", "http://localhost",
    "http://127.0.0.1:5173/", "http://127.0.0.1:5173/path", "http://127.0.0.1:5173?x",
    "http://127.0.0.1:5173#x", "http://u@127.0.0.1:5173", "http://example.com:5173",
    "http://192.168.1.2:5173", "http://0.0.0.0:5173", "ws://127.0.0.1:5173",
    "file:///tmp", "null", "", " http://127.0.0.1:5173", "http://LOCALHOST:5173",
    "http://localhost.:5173", "http://127.0.0.1:0", "http://127.0.0.1:70000",
    "http://2130706433:5173",
])
def test_invalid_ui_origins_are_refused(origin, svc):
    with pytest.raises(ValueError):
        validate_ui_origin(origin)
    with pytest.raises(ValueError):
        create_app(svc, ui_origins=[origin])


def test_configured_origin_replaces_the_defaults_for_http_and_websocket(svc):
    alt = "http://127.0.0.1:5173"
    a = create_app(svc, session=svc.local_session("alice"), ui_origins=[alt])
    tok = a.state.api_token
    protos = [WS_SUBPROTOCOL, TOKEN_SUBPROTOCOL_PREFIX + tok]
    c = TestClient(a, base_url=BASE_URL)
    with c.websocket_connect("ws://127.0.0.1:47610/api/events", headers={"Origin": alt},
                             subprotocols=protos) as ws:
        assert ws.accepted_subprotocol == WS_SUBPROTOCOL
        assert ws.receive_json()["type"] == "subscribed"
    for origin in [*ALLOWED_ORIGINS, "http://127.0.0.1:5174", EVIL]:
        with pytest.raises((WebSocketDisconnect, WebSocketDenialResponse)), \
                c.websocket_connect("ws://127.0.0.1:47610/api/events",
                                    headers={"Origin": origin}, subprotocols=protos) as ws:
            ws.receive_json()
        r = api_client(a, headers={"Origin": origin}).get("/api/projects")
        assert r.status_code == 403, origin
    assert api_client(a, headers={"Origin": alt}).get("/api/projects").status_code == 200
    # the alternate UI's dev proxy forwards its Host; the default UI hosts are gone
    assert api_client(a, base_url="http://127.0.0.1:5173").get("/api/health").status_code == 200
    assert api_client(a, base_url="http://127.0.0.1:47611").get("/api/health").status_code == 421
    r = TestClient(a, base_url=BASE_URL).options("/api/settings", headers={
        "Origin": alt, "Access-Control-Request-Method": "PUT"})
    assert r.headers["access-control-allow-origin"] == alt
    assert a.state.launch_origin == alt


def test_default_origins_are_unchanged(app):
    assert app.state.ui_origins == ALLOWED_ORIGINS
    assert app.state.launch_origin == "http://127.0.0.1:47611"


# =========================================================================================
# served UI
# =========================================================================================
@pytest.fixture
def ui_dir(tmp_path):
    d = tmp_path / "dist"
    (d / "assets").mkdir(parents=True)
    (d / "index.html").write_text("<!doctype html><title>t</title>")
    (d / "assets" / "app.js").write_text("console.log(1)")
    (tmp_path / "secret.txt").write_text("outside")
    return d


@pytest.fixture
def served(svc, ui_dir):
    return create_app(svc, session=svc.local_session("alice"), ui_dir=ui_dir)


def test_served_ui_is_public_with_a_strict_csp(served):
    c = TestClient(served, base_url=BASE_URL)
    for path, ctype in (("/", "text/html"), ("/assets/app.js", "javascript")):
        r = c.get(path)
        assert r.status_code == 200 and ctype in r.headers["content-type"], path
        csp = r.headers["content-security-policy"]
        assert csp == ui_csp("127.0.0.1:47610")
        assert "'unsafe-inline'" not in csp and "'unsafe-eval'" not in csp
        assert "script-src 'self';" in csp and "frame-ancestors 'none'" in csp
        assert "connect-src 'self' ws://127.0.0.1:47610;" in csp
        assert r.headers["x-content-type-options"] == "nosniff"
        assert r.headers["referrer-policy"] == "no-referrer"
    assert c.get("/").headers["cache-control"] == "no-cache"


def test_served_ui_does_not_open_the_api_or_other_files(served):
    c = TestClient(served, base_url=BASE_URL)
    assert c.get("/api/projects").status_code == 401
    assert c.get("/api").status_code == 401
    assert c.get("/api/").status_code == 401
    assert c.post("/", json={}).status_code == 401  # only GET/HEAD are public
    assert c.get("/../secret.txt").status_code == 404
    assert c.get("/%2e%2e/secret.txt").status_code == 404
    assert "outside" not in c.get("/assets/../../secret.txt").text
    evil = TestClient(served, base_url="http://attacker.example:47610")
    assert evil.get("/").status_code == 421


def test_served_ui_origin_is_a_ui_origin_and_the_launch_origin(served):
    assert served.state.launch_origin == "http://127.0.0.1:47610"
    assert served.state.ui_origins[:2] == ["http://127.0.0.1:47610", "http://localhost:47610"]
    code = _mint(served)
    r = _anon(served, "http://127.0.0.1:47610").post(EXCHANGE_PATH, json={"code": code})
    assert r.json() == {"token": served.state.api_token}
    tok = served.state.api_token
    c = TestClient(served, base_url=BASE_URL)
    with c.websocket_connect("ws://127.0.0.1:47610/api/events",
                             headers={"Origin": "http://127.0.0.1:47610"},
                             subprotocols=[WS_SUBPROTOCOL, TOKEN_SUBPROTOCOL_PREFIX + tok]) as ws:
        assert ws.receive_json()["type"] == "subscribed"


def test_launch_origin_note_round_trip_and_cleanup(tmp_path):
    from aeroforge.server.security import (
        read_launch_origin,
        remove_token_file,
        token_file,
        write_launch_origin,
        write_token_file,
    )

    base = tmp_path / "state"
    tf = token_file(47667, base)
    write_token_file(tf, "tok")
    assert read_launch_origin(47667, base) is None
    write_launch_origin(tf, "http://127.0.0.1:47667")
    assert read_launch_origin(47667, base) == "http://127.0.0.1:47667"
    with pytest.raises(ValueError):
        write_launch_origin(tf, "http://evil.example:1")
    (tf.parent / "ui-origin-47667").write_text("http://evil.example:1\n")
    assert read_launch_origin(47667, base) is None  # never trusted unvalidated
    remove_token_file(tf, "tok")
    assert not (tf.parent / "ui-origin-47667").exists() and not tf.exists()


def test_served_ui_refuses_websockets_outside_the_event_stream(served):
    tok = served.state.api_token
    c = TestClient(served, base_url=BASE_URL)
    with pytest.raises(WebSocketDisconnect) as ei, c.websocket_connect(
        "ws://127.0.0.1:47610/assets/x", headers={"Origin": "http://127.0.0.1:47610"},
        subprotocols=[WS_SUBPROTOCOL, TOKEN_SUBPROTOCOL_PREFIX + tok],
    ) as ws:
        ws.receive_json()
    assert ei.value.code == 1008


def test_ui_dir_must_hold_a_build(svc, tmp_path):
    with pytest.raises(ValueError, match=r"index\.html"):
        create_app(svc, ui_dir=tmp_path)


def test_without_ui_dir_nothing_outside_the_api_is_public(app):
    assert TestClient(app, base_url=BASE_URL).get("/").status_code == 401


# =========================================================================================
# report CSP
# =========================================================================================
def test_report_html_carries_its_own_csp_and_the_header_forbids_framing(app, svc):
    me = svc.local_session("alice")
    pid = svc.create_project("R", model=TP.model_dict(), template="toy-fixed-wing", by=me)["id"]
    c = api_client(app)
    job = c.post(f"/api/projects/{pid}/reports", json={}).json()
    rep = svc.wait_run(job["id"], 120)
    assert rep["state"] == "completed", rep
    r = c.get(f"/api/projects/{pid}/reports/{rep['result']['id']}/report.html")
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
    assert r.headers["content-security-policy"] == REPORT_HEADERS["Content-Security-Policy"]
    head = r.text.split("</head>", 1)[0]
    assert ('<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; '
            "style-src 'unsafe-inline'; img-src data:; base-uri 'none'; form-action 'none'\">"
            in head)
    assert "<script" not in r.text


def test_router_errors_under_api_use_the_envelope_with_the_ui_served(served):
    # issue #182: with the UI mounted at "/", a path or method no API route serves still
    # answers the documented envelope; Allow lists every method routed at the path
    c = api_client(served)
    r = c.delete("/api/projects")
    assert r.status_code == 405, r.text
    assert r.json()["error"]["code"] == "method_not_allowed"
    assert r.headers["allow"] == "GET, HEAD, POST"
    r = c.delete("/api/settings")
    assert r.status_code == 405 and r.headers["allow"] == "GET, HEAD, PUT"
    r = c.head("/api/settings")  # RFC 9110 9.1: HEAD wherever GET is served
    assert r.status_code == 200 and r.content == b""
    r = c.get("/api/no-such-route")
    assert r.status_code == 404 and r.json()["error"]["code"] == "not_found"
    assert set(r.json()["error"]) == {"code", "message", "details"}
    # the UI's own paths are not API paths: their 404 stays FastAPI's
    assert TestClient(served, base_url=BASE_URL).get("/assets/missing.js").status_code == 404
