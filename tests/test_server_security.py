"""Regression tests for the HTTP security fixes (D1–D4, D10, D13).

Unit level: the guard (Host, Origin, token, content type, body size) through the ASGI app,
the token file, the listener binding. Live level: a real ``aeroforge-server`` subprocess on a
free port in 47660–47679 (127.0.0.1 only), attacked with raw ``http.client`` requests and
WebSocket handshakes exactly as a rebound page, a cross-site page or another local user would
send them. Every process started here is stopped here.
"""

from __future__ import annotations

import asyncio
import contextlib
import errno
import http.client
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest
import service_toy_plugins as TP
from _live_server import run_server, start_server, stop_server
from _worker_ports import describe, worker_ports
from api_client import BASE_URL, api_client
from fastapi.testclient import TestClient
from starlette.testclient import WebSocketDenialResponse
from starlette.websockets import WebSocketDisconnect

from aeroforge.server.app import ALLOWED_ORIGINS, REPORT_HEADERS, create_app
from aeroforge.server.cli import EXIT_PORT_IN_USE, PortInUseError, bind_listener
from aeroforge.server.security import (
    DEFAULT_MAX_BODY_BYTES,
    TOKEN_SUBPROTOCOL_PREFIX,
    WS_SUBPROTOCOL,
    launch_url,
    read_token,
    token_file,
    write_token_file,
)
from aeroforge.service import AeroForgeService

UI = ALLOWED_ORIGINS[0]
EVIL = "http://evil.example"
POSIX = os.name != "nt"
AVL = Path(__file__).parent / "data" / "geometry_import" / "avl"
AIRFOIL = Path(__file__).parent / "fixtures" / "airfoil_import" / "selig_naca2412.dat"


@pytest.fixture(autouse=True)
def _isolated_agent_context(monkeypatch):
    """Tests here set AEROFORGE_AGENT_CONTEXT in-process; since PR #18 the first check latches
    the whole process into agent context, which would make every later test in the pytest run
    fail to mint human sessions. Give each test a fresh latch, restored afterwards."""
    from aeroforge.project import authority

    monkeypatch.setattr(authority, "_STATE", authority._new_state())



@pytest.fixture
def svc(tmp_path):
    return AeroForgeService(tmp_path / "home", plugins=TP.plugins())


@pytest.fixture
def app(svc):
    return create_app(svc, session=svc.local_session("alice"))


@pytest.fixture
def client(app):
    return api_client(app)


@pytest.fixture
def anon(app):
    """Loopback Host, no token, no Origin: another local process or OS user."""
    return TestClient(app, base_url=BASE_URL)


@pytest.fixture
def demo(client):
    r = client.post("/api/projects", json={"name": "Demo", "model": TP.model_dict(),
                                           "template": "toy-fixed-wing"})
    assert r.status_code == 201, r.text
    pid = r.json()["id"]
    r = client.post(f"/api/projects/{pid}/changes", json={
        "edits": [{"op": "replace", "path": "/mass/items/pilot/mass", "value": "81 kg"}],
        "message": "pilot"})
    assert r.status_code == 201
    return pid


def raw(app, method, path, headers, body=b"", chunks=None):
    """Send one request straight to the ASGI app (exact header list, optional chunked body)."""
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
             "method": method, "scheme": "http", "path": path, "raw_path": path.encode(),
             "query_string": b"", "root_path": "",
             "headers": [(k.lower().encode(), v.encode()) for k, v in headers],
             "client": ("127.0.0.1", 50000), "server": ("127.0.0.1", 47610)}
    parts = list(chunks) if chunks is not None else [body]
    out = {"status": None, "body": b"", "read": 0}

    async def receive():
        if parts:
            c = parts.pop(0)
            out["read"] += len(c)
            return {"type": "http.request", "body": c, "more_body": bool(parts)}
        await asyncio.sleep(3600)

    async def send(msg):
        if msg["type"] == "http.response.start":
            out["status"] = msg["status"]
            out["headers"] = dict(msg["headers"])
        elif msg["type"] == "http.response.body":
            out["body"] += msg.get("body", b"")

    asyncio.run(app(scope, receive, send))
    return out


# =========================================================================================
# Host allow-list (D2)
# =========================================================================================
@pytest.mark.parametrize("host", ["127.0.0.1:47610", "localhost:47610", "[::1]:47610",
                                  "LOCALHOST:47610", "127.0.0.1:47611", "localhost:47611"])
def test_loopback_and_ui_proxy_hosts_are_served(app, host):
    """UI hosts are accepted because the web IDE's dev server proxies /api with the browser's
    Host (vite ``changeOrigin: false``); a rebound page can never send them."""
    c = api_client(app, base_url=f"http://{host}")
    assert c.get("/api/projects").status_code == 200


@pytest.mark.parametrize("host", ["attacker.example:47610", "127.0.0.1", "localhost",
                                  "127.0.0.1:80", "0.0.0.0:47610", "127.1:47610", "[::ffff:127.0.0.1]:47610"])
def test_foreign_hosts_get_421_even_with_the_token(app, host):
    c = api_client(app, base_url=f"http://{host}")
    for path in ("/api/projects", "/api/health"):
        r = c.get(path)
        assert r.status_code == 421 and r.json()["error"]["code"] == "bad_host", (path, r.text)


@pytest.mark.parametrize("host", ["127.0.0.1:47610.evil.example",
                                  "127.0.0.1:47610@evil.example", "127.0.0.1:047610"])
def test_lookalike_host_values_get_421(app, host):
    hdrs = [("host", host), ("authorization", f"Bearer {app.state.api_token}")]
    assert raw(app, "GET", "/api/projects", hdrs)["status"] == 421


def test_missing_or_repeated_host_is_400(app):
    tok = ("authorization", f"Bearer {app.state.api_token}")
    assert raw(app, "GET", "/api/projects", [tok])["status"] == 400
    r = raw(app, "GET", "/api/projects", [("host", "127.0.0.1:47610"),
                                          ("host", "attacker.example"), tok])
    assert r["status"] == 400


def test_host_allow_list_follows_the_configured_port(svc):
    a = create_app(svc, session=svc.local_session("alice"), port=47662)
    assert api_client(a, base_url="http://127.0.0.1:47662").get("/api/projects").status_code == 200
    assert api_client(a, base_url="http://127.0.0.1:47610").get("/api/projects").status_code == 421


# =========================================================================================
# token (D3)
# =========================================================================================
def test_every_non_public_endpoint_needs_the_token(app, anon, demo):
    for path in ("/api/projects", f"/api/projects/{demo}/model", "/api/session",
                 "/api/settings", f"/api/projects/{demo}/compliance", "/api/assistant"):
        r = anon.get(path)
        assert r.status_code == 401, path
        assert r.headers["www-authenticate"].startswith("Bearer")
        assert r.json()["error"]["code"] == "unauthorized"
    for method, path, body in (("post", f"/api/projects/{demo}/revisions/head/approve", {}),
                               ("put", "/api/settings", {"execution": {"max_workers": 1}}),
                               ("put", f"/api/projects/{demo}/head", {"revision": "head"}),
                               ("post", f"/api/projects/{demo}/runs", {}),
                               ("post", "/api/projects", {"name": "X"})):
        assert getattr(anon, method)(path, json=body).status_code == 401, path


def test_public_endpoints_need_no_token(anon):
    assert anon.get("/api/health").status_code == 200
    spec = anon.get("/openapi.json")
    assert spec.status_code == 200 and "apiToken" in spec.json()["components"]["securitySchemes"]


@pytest.mark.parametrize("auth", ["Bearer wrong", "Bearer ", "Basic Zm9vOmJhcg==", "Bearer",
                                  "bearer {tok}x", "Token {tok}", "Bearer {tok} extra"])
def test_wrong_or_malformed_token_is_401(app, demo, auth):
    c = TestClient(app, base_url=BASE_URL,
                   headers={"Authorization": auth.format(tok=app.state.api_token)})
    r = c.post(f"/api/projects/{demo}/revisions/head/approve", json={})
    assert r.status_code == 401
    assert api_client(app).get(f"/api/projects/{demo}/revisions/head").json()["status"] == "draft"


def test_token_is_not_accepted_in_the_query_string_or_a_cookie(app, demo):
    c = TestClient(app, base_url=BASE_URL, cookies={"token": app.state.api_token})
    assert c.get("/api/projects", params={"token": app.state.api_token}).status_code == 401


def test_scheme_name_is_case_insensitive(app):
    c = TestClient(app, base_url=BASE_URL,
                   headers={"Authorization": f"bearer {app.state.api_token}"})
    assert c.get("/api/projects").status_code == 200


def test_each_app_has_its_own_random_token(svc):
    a, b = create_app(svc), create_app(svc)
    assert a.state.api_token != b.state.api_token and len(a.state.api_token) >= 43
    assert api_client(a, headers={"Authorization": f"Bearer {b.state.api_token}"}).get(
        "/api/projects").status_code == 401


def test_guard_compares_tokens_in_constant_time():
    import inspect

    from aeroforge.server import security

    src = inspect.getsource(security.LocalApiGuard._token_ok)
    assert "hmac.compare_digest" in src and "==" not in src
    assert "secrets.token_urlsafe(32)" in inspect.getsource(security.new_token)


# =========================================================================================
# Origin (D1)
# =========================================================================================
@pytest.mark.parametrize("origin", [EVIL, "null", "http://localhost:47612", "https://127.0.0.1:47611",
                                    "http://127.0.0.1:47611.evil.example", "http://127.0.0.1:47610"])
def test_foreign_origin_is_403_with_a_valid_token_for_reads_and_writes(client, demo, origin):
    h = {"Origin": origin}
    assert client.get("/api/projects", headers=h).status_code == 403
    r = client.post(f"/api/projects/{demo}/revisions/head/approve", json={}, headers=h)
    assert r.status_code == 403 and r.json()["error"]["code"] == "forbidden_origin"
    assert client.get(f"/api/projects/{demo}/revisions/head").json()["status"] == "draft"


def test_two_origin_headers_are_refused(app):
    r = raw(app, "GET", "/api/projects", [("host", "127.0.0.1:47610"), ("origin", UI),
                                          ("origin", EVIL),
                                          ("authorization", f"Bearer {app.state.api_token}")])
    assert r["status"] == 403


def test_missing_origin_is_allowed_only_with_the_token(client, anon, demo):
    assert anon.post(f"/api/projects/{demo}/revisions/head/approve", json={}).status_code == 401
    r = client.post(f"/api/projects/{demo}/revisions/head/approve", json={"note": "cli"})
    assert r.status_code == 200 and r.json()["status"] == "approved"


def test_unauthenticated_body_is_never_read(app, demo):
    hdrs = [("host", "127.0.0.1:47610"), ("content-type", "application/json")]
    r = raw(app, "POST", f"/api/projects/{demo}/impact", hdrs, chunks=[b"x" * 1024] * 4)
    assert r["status"] == 401 and r["read"] == 0


def test_csrf_untyped_body_without_token_is_refused_even_from_the_ui_origin(anon, demo):
    """The FastAPI-0.115 attack shape (no Content-Type, no preflight): no token → 401."""
    r = anon.post(f"/api/projects/{demo}/revisions/head/approve", content=b'{"note": "x"}',
                  headers={"Origin": UI})
    assert r.status_code == 401


# =========================================================================================
# content type and body size (D1, D4)
# =========================================================================================
@pytest.mark.parametrize("ctype", [None, "text/plain", "application/x-www-form-urlencoded",
                                   "multipart/form-data; boundary=x", "application/jsonx",
                                   "text/json"])
def test_bodies_must_be_json(client, demo, ctype):
    headers = {"Origin": UI} | ({"Content-Type": ctype} if ctype else {})
    r = client.post(f"/api/projects/{demo}/revisions/head/approve", content=b'{"note": "x"}',
                    headers=headers)
    assert r.status_code == 415 and r.json()["error"]["code"] == "unsupported_media_type"
    assert client.get(f"/api/projects/{demo}/revisions/head").json()["status"] == "draft"


def test_json_with_charset_and_empty_bodies_are_accepted(client, demo):
    r = client.post(f"/api/projects/{demo}/revisions/head/approve", content=b'{"note": "x"}',
                    headers={"Content-Type": "Application/JSON; charset=utf-8"})
    assert r.status_code == 200
    run = client.post(f"/api/projects/{demo}/runs", json={}).json()
    assert client.post(f"/api/runs/{run['id']}/cancel").status_code == 200  # no body, no type


def test_declared_oversized_body_is_413_before_reading(app, demo):
    hdrs = [("host", "127.0.0.1:47610"), ("authorization", f"Bearer {app.state.api_token}"),
            ("content-type", "application/json"),
            ("content-length", str(DEFAULT_MAX_BODY_BYTES + 1))]
    r = raw(app, "POST", f"/api/projects/{demo}/impact", hdrs, chunks=[b"x" * 10])
    assert r["status"] == 413 and r["read"] == 0


def test_streamed_oversized_body_is_413(app, demo):
    hdrs = [("host", "127.0.0.1:47610"), ("authorization", f"Bearer {app.state.api_token}"),
            ("content-type", "application/json")]  # chunked: no Content-Length
    chunk = b" " * (1024 * 1024)
    r = raw(app, "POST", f"/api/projects/{demo}/impact", hdrs, chunks=[chunk] * 12)
    assert r["status"] == 413 and json.loads(r["body"])["error"]["code"] == "payload_too_large"
    assert r["read"] <= DEFAULT_MAX_BODY_BYTES + len(chunk)


def test_body_limit_is_configurable(svc, demo):
    small = create_app(svc, session=svc.local_session("alice"), max_body_bytes=2048)
    c = api_client(small)
    assert c.post(f"/api/projects/{demo}/impact", json={"edits": []}).status_code != 413
    big = {"edits": [{"op": "replace", "path": "/meta/description", "value": "x" * 4096}]}
    assert c.post(f"/api/projects/{demo}/impact", json=big).status_code == 413


def test_body_at_the_limit_is_accepted(svc, demo):
    body = json.dumps({"edits": [{"op": "replace", "path": "/meta/description",
                                  "value": "x"}]}).encode()
    a = create_app(svc, session=svc.local_session("alice"), max_body_bytes=len(body))
    r = api_client(a).post(f"/api/projects/{demo}/impact", content=body,
                           headers={"Content-Type": "application/json"})
    assert r.status_code == 200, r.text


# =========================================================================================
# WebSocket (D1–D3)
# =========================================================================================
def test_ws_token_in_subprotocol_is_accepted_and_v1_selected(app):
    c = TestClient(app, base_url=BASE_URL)
    with c.websocket_connect(
        "ws://127.0.0.1:47610/api/events", headers={"Origin": UI},
        subprotocols=[WS_SUBPROTOCOL, TOKEN_SUBPROTOCOL_PREFIX + app.state.api_token],
    ) as ws:
        assert ws.accepted_subprotocol == WS_SUBPROTOCOL
        assert ws.receive_json()["type"] == "subscribed"


def test_ws_bearer_header_works_for_non_browser_clients(client):
    with client.websocket_connect("/api/events") as ws:
        assert ws.receive_json()["type"] == "subscribed"


@pytest.mark.parametrize("protos", [[WS_SUBPROTOCOL], [WS_SUBPROTOCOL, TOKEN_SUBPROTOCOL_PREFIX],
                                    [WS_SUBPROTOCOL, TOKEN_SUBPROTOCOL_PREFIX + "wrong"]])
def test_ws_without_valid_token_is_denied_401(app, protos):
    c = TestClient(app, base_url=BASE_URL)
    with pytest.raises(WebSocketDenialResponse) as ei, c.websocket_connect(
        "ws://127.0.0.1:47610/api/events", headers={"Origin": UI}, subprotocols=protos
    ):
        pass
    assert ei.value.status_code == 401


def test_ws_token_in_query_string_is_not_accepted(app):
    c = TestClient(app, base_url=BASE_URL)
    with pytest.raises(WebSocketDenialResponse) as ei, c.websocket_connect(
        f"ws://127.0.0.1:47610/api/events?token={app.state.api_token}", headers={"Origin": UI}
    ):
        pass
    assert ei.value.status_code == 401


def test_ws_rebinding_host_is_denied_421(app):
    c = TestClient(app)
    with pytest.raises(WebSocketDenialResponse) as ei, c.websocket_connect(
        "ws://attacker.example:47610/api/events",
        headers={"Origin": "http://attacker.example:47610"},
        subprotocols=[WS_SUBPROTOCOL, TOKEN_SUBPROTOCOL_PREFIX + app.state.api_token],
    ):
        pass
    assert ei.value.status_code == 421


def test_ws_foreign_origin_with_token_is_closed_1008(client):
    with pytest.raises(WebSocketDisconnect) as ei, client.websocket_connect(
        "/api/events", headers={"Origin": EVIL}
    ) as ws:
        ws.receive_json()
    assert ei.value.code == 1008


# =========================================================================================
# report headers (D10) and OpenAPI
# =========================================================================================
def test_report_files_are_sandboxed_and_nosniff(client, svc, demo):
    job = client.post(f"/api/projects/{demo}/reports", json={}).json()
    rep = svc.wait_run(job["id"], 120)
    assert rep["state"] == "completed", rep
    for f in rep["result"]["files"]:
        r = client.get(f"/api/projects/{demo}/reports/{rep['result']['id']}/{f}")
        assert r.status_code == 200
        csp = r.headers["content-security-policy"]
        assert csp.startswith("sandbox;") and "default-src 'none'" in csp
        assert "script-src" not in csp  # default-src 'none' covers scripts
        assert r.headers["x-content-type-options"] == "nosniff"
    assert REPORT_HEADERS["X-Content-Type-Options"] == "nosniff"


def test_openapi_declares_the_bearer_scheme_and_public_paths():
    spec = json.loads((Path(__file__).resolve().parents[1] / "schemas" / "openapi.json")
                      .read_text())
    assert spec["components"]["securitySchemes"]["apiToken"] == {
        "type": "http", "scheme": "bearer",
        "description": spec["components"]["securitySchemes"]["apiToken"]["description"]}
    assert spec["security"] == [{"apiToken": []}]
    assert spec["paths"]["/api/health"]["get"]["security"] == []
    approve = spec["paths"]["/api/projects/{project}/revisions/{revision}/approve"]["post"]
    assert "security" not in approve and {"401", "413", "415"} <= set(approve["responses"])


def test_fastapi_floor_is_the_tested_version():
    import fastapi

    py = (Path(__file__).resolve().parents[1] / "pyproject.toml").read_text()
    assert '"fastapi>=0.166"' in py
    major, minor = (int(x) for x in fastapi.__version__.split(".")[:2])
    assert (major, minor) >= (0, 166)


# =========================================================================================
# token file
# =========================================================================================
@pytest.mark.skipif(not POSIX, reason="POSIX mode bits (Windows relies on the profile ACL)")
def test_token_file_is_owner_only_from_creation_even_with_umask_0(tmp_path):
    path = token_file(47660, tmp_path / "state")
    old = os.umask(0)
    try:
        write_token_file(path, "t0k")
    finally:
        os.umask(old)
    assert path.stat().st_mode & 0o777 == 0o600
    assert path.parent.stat().st_mode & 0o777 == 0o700
    assert path.read_text().strip() == "t0k"


@pytest.mark.skipif(not POSIX, reason="POSIX mode bits (Windows relies on the profile ACL)")
def test_token_file_keeps_aeroforges_own_directory_owner_only(tmp_path):
    # issue #186: the state directory's server/ is AeroForge's own: made 0700 even if it
    # existed with another mode; a directory the caller chose keeps its mode
    path = token_file(47665, tmp_path / "state")
    path.parent.mkdir(parents=True, mode=0o755)
    path.parent.chmod(0o755)
    write_token_file(path, "t0k")
    assert path.parent.stat().st_mode & 0o777 == 0o700
    mine = tmp_path / "mine"
    mine.mkdir()
    mine.chmod(0o750)
    write_token_file(mine / "tok", "t0k", private_dir=False)
    assert mine.stat().st_mode & 0o777 == 0o750
    assert (mine / "tok").stat().st_mode & 0o777 == 0o600
    mine.chmod(0o770)
    with pytest.raises(PermissionError, match="writable by other users"):
        write_token_file(mine / "tok", "t0k", private_dir=False)
    assert (mine / "tok").read_text().strip() == "t0k"  # the previous file is left alone
    mine.chmod(0o700)


@pytest.mark.skipif(not POSIX, reason="POSIX owners")
@pytest.mark.parametrize("caller", [0, "other"])
def test_token_file_refuses_a_directory_another_user_owns(tmp_path, monkeypatch, caller):
    # issue #186 review: a directory's owner can rename or delete its entries whatever its
    # mode, so a --token-file directory owned by someone other than the caller and root is
    # refused (here: the test user's directory, seen by root or by another user)
    mine = tmp_path / "mine"
    mine.mkdir(mode=0o700)
    me = os.geteuid()
    if me == 0:
        pytest.skip("needs an ordinary user: root owns what it makes")
    other = 0 if caller == 0 else me + 4242
    monkeypatch.setattr(os, "geteuid", lambda: other)
    with pytest.raises(PermissionError, match="belongs to another user"):
        write_token_file(mine / "tok", "t0k", private_dir=False)
    assert not (mine / "tok").exists()
    # a directory root owns (sticky, as /tmp) or the caller owns is accepted
    shared = Path(os.path.realpath("/tmp"))
    if os.stat(shared).st_uid == 0 and os.stat(shared).st_mode & 0o1000:
        monkeypatch.setattr(os, "geteuid", lambda: me)
        tok = shared / f"aeroforge-test-{os.getpid()}-{caller}.tok"
        try:
            write_token_file(tok, "t0k", private_dir=False)
            assert tok.read_text().strip() == "t0k"
        finally:
            tok.unlink(missing_ok=True)


@pytest.mark.skipif(not POSIX, reason="symlinks need privileges on Windows")
def test_token_file_never_writes_through_a_planted_symlink(tmp_path):
    victim = tmp_path / "victim"
    victim.write_text("keep")
    path = token_file(47661, tmp_path / "state")
    path.parent.mkdir(parents=True)
    path.symlink_to(victim)
    write_token_file(path, "t0k")
    assert victim.read_text() == "keep" and not path.is_symlink()
    assert path.read_text().strip() == "t0k"


def test_read_token_round_trip_and_refusals(tmp_path, monkeypatch):
    base = tmp_path / "state"
    write_token_file(token_file(47662, base), "abc")
    assert read_token(47662, base) == "abc"
    with pytest.raises(FileNotFoundError):
        read_token(47663, base)
    monkeypatch.setenv("AEROFORGE_AGENT_CONTEXT", "1")
    with pytest.raises(PermissionError):
        read_token(47662, base)


@pytest.mark.skipif(not POSIX, reason="POSIX mode bits")
def test_read_token_refuses_a_group_or_world_readable_file(tmp_path):
    p = token_file(47664, tmp_path / "state")
    write_token_file(p, "abc")
    p.chmod(0o644)
    with pytest.raises(PermissionError):
        read_token(47664, tmp_path / "state")


def test_state_dir_is_per_user_and_overridable(monkeypatch, tmp_path):
    from aeroforge.server.security import state_dir

    monkeypatch.setenv("AEROFORGE_STATE_DIR", str(tmp_path / "s"))
    assert state_dir() == tmp_path / "s"
    monkeypatch.delenv("AEROFORGE_STATE_DIR")
    assert Path.home() in state_dir().parents


def test_launch_url_carries_only_a_launch_code_in_the_fragment():
    # Adapted on feat/web (token bootstrap): the URL carries a single-use launch code, never
    # the token; tests/test_server_ui_auth.py checks the code's single use and lifetime.
    u = launch_url(UI, "c0de")
    assert u == "http://127.0.0.1:47611/#launch=c0de"
    assert "token" not in u


def test_agent_tools_never_return_the_token_or_its_path(svc, tmp_path, monkeypatch):
    """No MCP/assistant tool output contains the token or the token file's path, nor does any
    file a tool caused to be written under the home (reports, stored imports and their import
    reports). Replaces verify_service_recheck_agents.py::test_r10_every_tool_output_is_free_of_
    the_token_and_state_dir (strict xfail: its tool inventory predates the import tools) and
    is at least as strict: the same project allow-list, every tool, and the home-wide scan of
    ``.html/.md/.json/.svg`` files, including ``imports/*/report-*.json``. As r10 did, the
    token is the one ``create_app`` mints in process (so a leak of the server's own token is
    caught, not only of a planted string), and ``compare_revisions`` compares the head with
    an agent's draft, so its diff, impact and result deltas are not empty (#91)."""
    from aeroforge.service.errors import NotFoundError, PermissionDeniedError
    from aeroforge.service.tools import AgentGateway, AgentPermissions

    state = tmp_path / "state"
    monkeypatch.setenv("AEROFORGE_STATE_DIR", str(state))
    me = svc.local_session("alice")
    tok = create_app(svc, session=me).state.api_token  # minted in process, as r10 did
    write_token_file(token_file(47610), tok)
    pid = svc.create_project("Demo", model=TP.model_dict(), template="toy-fixed-wing", by=me)["id"]
    other = svc.create_project("Other", model=TP.model_dict(), template="toy-fixed-wing",
                               by=me)["id"]
    g = AgentGateway(svc, permissions=AgentPermissions(tier="execute", run_allowlist=["*"],
                                                       projects=[pid]))
    head = svc.get_revision(pid)["id"]
    draft = g.call("propose_change", {"project": pid, "message": "draft", "edits": [
        {"op": "replace", "path": "/mass/items/pilot/mass", "value": "90 kg"}]})
    assert draft["revision"]["id"] != head
    calls = {
        "list_projects": {}, "get_project": {"project": pid}, "get_model": {"project": pid},
        "get_requirements": {"project": pid}, "get_history": {"project": pid},
        "list_solvers": {}, "list_node_types": {}, "graph_status": {"project": pid},
        "get_results": {"project": pid},
        "compare_revisions": {"project": pid, "a": head, "b": draft["revision"]["id"]},
        "check_constraints": {"project": pid},
        "impact_preview": {"project": pid, "edits": [{"op": "replace",
                                                      "path": "/mass/items/pilot/mass",
                                                      "value": "83 kg"}]},
        "propose_change": {"project": pid, "message": "m", "edits": [
            {"op": "replace", "path": "/mass/items/pilot/mass", "value": "83 kg"}]},
        "generate_report": {"project": pid},
        "get_model_schema": {}, "list_templates": {}, "get_graph": {"project": pid},
        "airfoil_import": {"text": AIRFOIL.read_text()},
        "import_geometry": {"project": pid, "files": [
            {"name": n, "text": (AVL / n).read_text()}
            for n in ("trainer.avl", "trainer.mass", "af4415.dat")]},
        "run_analyses": {"project": pid, "wait_s": 60},
    }
    studies = TP.study_tool_outputs(g, pid)
    assert set(calls) | {"get_run"} | set(studies) == {t.name for t in g.tools()}
    outs = [json.dumps(draft, default=str)]
    for name, args in calls.items():
        res = g.call(name, args)
        if name == "compare_revisions":  # a real comparison: the draft changed the model
            assert res["changes"], res
        outs.append(json.dumps(res, default=str))
    run = json.loads(outs[-1])
    outs.append(json.dumps(g.call("get_run", {"run_id": run["id"]}), default=str))
    outs.append(json.dumps(studies, default=str))
    # the import tools cannot read the token file, even when the user approved a directory
    # that contains the state directory (#56, #57)
    from aeroforge.service.errors import PathNotAllowedError

    g2 = AgentGateway(svc, permissions=AgentPermissions(tier="propose",
                                                        import_roots=[str(tmp_path)]))
    tf = str(token_file(47610))
    for name, args in (("airfoil_import", {"path": tf}),
                       ("airfoil_import", {"path": tf.upper() if sys.platform == "darwin" else tf}),
                       ("import_geometry", {"project": pid, "path": tf, "format": "avl"}),
                       ("airfoil_import", {"project": pid, "path": "../../../state/server/x"})):
        with pytest.raises(PathNotAllowedError) as ei:
            g2.call(name, args)
        outs.append(json.dumps(ei.value.to_dict(), default=str))
    # the allow-list holds for the import tools as for every other project tool
    for name, args in (("import_geometry", {"project": other, "files": calls["import_geometry"]
                                            ["files"]}),
                       ("airfoil_import", {"project": other, "text": AIRFOIL.read_text()})):
        with pytest.raises((NotFoundError, PermissionDeniedError)):
            g.call(name, args)
    assert len(svc.list_revisions(other)) == 1  # nothing imported into it
    text = "\n".join(outs)
    assert tok not in text and str(state) not in text and "api-token" not in text
    # every report file the agent caused to be written (as r10 scanned), stored import reports
    # included
    scanned = []
    for f in svc.home.rglob("*"):
        if f.is_file() and f.suffix in (".html", ".md", ".json", ".svg"):
            scanned.append(f)
            blob = f.read_text(errors="replace")
            assert tok not in blob and str(state) not in blob and "api-token-" not in blob, f
    import_reports = [f for f in scanned if f.parent.parent.name == "imports"
                      and f.name.startswith("report-")]
    assert import_reports, "the import tool stored no report to scan"
    assert any(f.suffix in (".html", ".md") for f in scanned), "no generated report was scanned"


# =========================================================================================
# listener binding (D13)
# =========================================================================================
def test_bind_listener_survives_time_wait_and_refuses_a_real_listener():
    s1 = bind_listener(0)
    port = s1.getsockname()[1]
    cli = socket.create_connection(("127.0.0.1", port))
    conn, _ = s1.accept()
    conn.close()  # server side closes first: its end of the connection enters TIME_WAIT
    time.sleep(0.05)
    cli.close()
    s1.close()
    if POSIX:  # control: without SO_REUSEADDR the port is blocked by TIME_WAIT (D13)
        probe = socket.socket()
        with pytest.raises(OSError) as ei:
            probe.bind(("127.0.0.1", port))
        probe.close()
        assert ei.value.errno == errno.EADDRINUSE
    s2 = bind_listener(port)  # the fix: binds despite TIME_WAIT
    try:
        with pytest.raises(PortInUseError):
            bind_listener(port)  # a real listener still makes it fail
    finally:
        s2.close()


def test_server_cli_never_uses_so_reuseport():
    from aeroforge.server import cli

    src = Path(cli.__file__).read_text()
    assert "SO_REUSEPORT" not in src.replace("``SO_REUSEPORT`` is never used", "")


# =========================================================================================
# live server: real uvicorn, raw attacks
# =========================================================================================
def _free_port() -> int:
    for p in worker_ports(47660, 47680):
        try:
            s = bind_listener(p)
        except OSError:
            continue
        s.close()
        return p
    pytest.skip(f"no free port in {describe(worker_ports(47660, 47680))}")


def _start_server(tmp_path: Path, port: int, tag: str) -> subprocess.Popen:
    """A live server in dev mode (``--no-serve-ui``: launch origin = the default UI origin,
    whether or not ``web/dist`` is built), stdout to a log file (not a terminal)."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("AEROFORGE_")}
    env["AEROFORGE_STATE_DIR"] = str(tmp_path / "state")
    log = (tmp_path / f"server-{tag}.log").open("wb")
    return start_server("--port", port, "--home", tmp_path / "home", "--no-serve-ui",
                        stdout=log, stderr=subprocess.STDOUT, env=env, cwd=tmp_path)


def _wait_ready(proc: subprocess.Popen, port: int, tfile: Path) -> str:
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
    stop_server(proc)  # graceful on every platform: the server removes its files


def _req(port, method, path, headers, body=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    c.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
    for k, v in headers.items():
        c.putheader(k, v)
    if body is not None and "Content-Length" not in headers:
        c.putheader("Content-Length", str(len(body)))
    c.endheaders(body)
    r = c.getresponse()
    data = r.read()
    c.close()
    return r.status, data


def test_live_server_attacks_and_restart(tmp_path):
    from websockets.exceptions import InvalidStatus
    from websockets.sync.client import connect

    from aeroforge.testing import example_aircraft_dict

    port = _free_port()
    host = f"127.0.0.1:{port}"
    tfile = token_file(port, tmp_path / "state")
    proc = _start_server(tmp_path, port, "1")
    try:
        tok = _wait_ready(proc, port, tfile)
        if POSIX:
            assert tfile.stat().st_mode & 0o777 == 0o600
        auth = {"Authorization": f"Bearer {tok}"}
        json_h = {"Content-Type": "application/json"}
        # a legitimate client (no Origin, token): create a project with an unapproved head
        st, b = _req(port, "POST", "/api/projects", {"Host": host, **auth, **json_h},
                     json.dumps({"name": "Live", "model": example_aircraft_dict()}).encode())
        assert st == 201, b
        pid = json.loads(b)["id"]
        st, b = _req(port, "POST", f"/api/projects/{pid}/changes",
                     {"Host": host, **auth, **json_h},
                     json.dumps({"edits": [{"op": "replace", "path": "/meta/description",
                                            "value": "draft"}], "message": "d"}).encode())
        assert st == 201, b
        approve = f"/api/projects/{pid}/revisions/head/approve"
        body = b'{"note": "attack"}'

        def head_status():
            s, hb = _req(port, "GET", f"/api/projects/{pid}/revisions/head", {"Host": host, **auth})
            assert s == 200
            return json.loads(hb)["status"]

        assert head_status() == "draft"
        # D2: DNS rebinding (same-origin page on attacker.example resolving to 127.0.0.1)
        atk = {"Host": f"attacker.example:{port}", "Origin": f"http://attacker.example:{port}"}
        assert _req(port, "GET", "/api/projects", atk)[0] == 421
        assert _req(port, "POST", approve, {**atk, **json_h}, body)[0] == 421
        # D1: cross-site simple POST (untyped body; text/plain), no token
        assert _req(port, "POST", approve, {"Host": host, "Origin": EVIL}, body)[0] == 403
        assert _req(port, "POST", approve, {"Host": host, "Origin": EVIL,
                                            "Content-Type": "text/plain"}, body)[0] == 403
        # D3: another local user / process: loopback, no Origin, no token
        assert _req(port, "POST", approve, {"Host": host, **json_h}, body)[0] == 401
        assert _req(port, "GET", "/api/projects", {"Host": host})[0] == 401
        # D4: declared oversized body refused from the headers alone
        assert _req(port, "POST", approve, {"Host": host, **auth, **json_h,
                                            "Content-Length": str(64 * 1024 * 1024)},
                    b"")[0] == 413
        assert head_status() == "draft"
        # WebSocket: browser-style token subprotocol works; foreign origin / no token refused
        uri = f"ws://{host}/api/events"
        with connect(uri, origin=UI, subprotocols=[WS_SUBPROTOCOL,
                                                   TOKEN_SUBPROTOCOL_PREFIX + tok]) as ws:
            assert ws.subprotocol == WS_SUBPROTOCOL
            types = []
            while "subscribed" not in types:  # replayed events come first
                types.append(json.loads(ws.recv(timeout=10))["type"])
            assert "project.created" in types
        for origin, protos, status in (
            (EVIL, [WS_SUBPROTOCOL, TOKEN_SUBPROTOCOL_PREFIX + tok], 403),
            ("null", [WS_SUBPROTOCOL, TOKEN_SUBPROTOCOL_PREFIX + tok], 403),
            (UI, [WS_SUBPROTOCOL], 401),
        ):
            with pytest.raises(InvalidStatus) as ei, connect(uri, origin=origin,
                                                             subprotocols=protos):
                pass
            assert ei.value.response.status_code == status, origin
        # the human with the token approves
        st, b = _req(port, "POST", approve, {"Host": host, "Origin": UI, **auth, **json_h},
                     b'{"note": "ok"}')
        assert st == 200 and json.loads(b)["status"] == "approved"
    finally:
        _stop(proc)
    assert proc.returncode is not None
    assert not tfile.exists(), "token file must be removed at shutdown"
    # D13: an immediate restart on the same port succeeds despite TIME_WAIT connections
    proc2 = _start_server(tmp_path, port, "2")
    try:
        tok2 = _wait_ready(proc2, port, tfile)
        assert tok2 != tok
        assert _req(port, "GET", "/api/projects", {"Host": host,
                                                   "Authorization": f"Bearer {tok}"})[0] == 401
    finally:
        _stop(proc2)
    assert proc2.returncode is not None
    s = bind_listener(port)  # nothing of ours is left listening
    s.close()


def test_live_start_up_launch_link_is_single_use_and_holds_no_token(tmp_path):
    """RS2 and RW2: with stdout redirected to a file,
    the log holds neither the token nor a launch code, only the path of the owner-only
    launch-link file. The link there holds a code, never the token; the code is exchanged once
    for the token (UI Origin only), then refused."""
    import re

    port = _free_port()
    tfile = token_file(port, tmp_path / "state")
    proc = _start_server(tmp_path, port, "launch")
    try:
        tok = _wait_ready(proc, port, tfile)
        log = (tmp_path / "server-launch.log").read_text()
        assert tok not in log and "#launch=" not in log
        lfile = tfile.with_name(f"launch-url-{port}")
        assert str(lfile) in log and "aeroforge ui" in log
        if POSIX:
            assert lfile.stat().st_mode & 0o777 == 0o600
            assert lfile.parent.stat().st_mode & 0o777 == 0o700
        m = re.fullmatch(r"http://127\.0\.0\.1:47611/#launch=([A-Za-z0-9_-]+)\n",
                         lfile.read_text())
        assert m
        code = m.group(1)
        hdrs = {"Host": f"127.0.0.1:{port}", "Origin": UI, "Content-Type": "application/json"}
        body = json.dumps({"code": code}).encode()
        assert _req(port, "GET", "/api/projects", {"Host": f"127.0.0.1:{port}",
                                                   "Authorization": f"Bearer {code}"})[0] == 401
        st, b = _req(port, "POST", "/api/auth/exchange", hdrs, body)
        assert st == 200 and json.loads(b) == {"token": tok}
        assert _req(port, "POST", "/api/auth/exchange", hdrs, body)[0] == 401
    finally:
        _stop(proc)
    assert tok not in (tmp_path / "server-launch.log").read_text()
    assert not lfile.exists()  # removed at shutdown


def test_live_server_refuses_a_port_with_a_real_listener(tmp_path):
    port = _free_port()
    holder = bind_listener(port)
    try:
        env = {k: v for k, v in os.environ.items() if not k.startswith("AEROFORGE_")}
        env["AEROFORGE_STATE_DIR"] = str(tmp_path / "state")
        r = run_server("--port", port, "--home", tmp_path / "home",
                       capture_output=True, text=True, timeout=60, env=env, cwd=tmp_path)
    finally:
        holder.close()
    # its own exit code, so the desktop shell knows to start it again on another free port
    assert r.returncode == EXIT_PORT_IN_USE and "already in use" in r.stderr
    assert "Traceback" not in r.stderr
    assert not token_file(port, tmp_path / "state").exists()


# =========================================================================================
# CLI: aeroforge ui reads the token file (never puts the token on a command line)
# =========================================================================================
def test_cli_ui_opens_an_owner_only_redirect_page(tmp_path, monkeypatch, capsys):
    """Adapted on feat/web (token bootstrap): ``aeroforge ui`` mints a single-use launch code
    offline from the running server's token file (no request to the server); the test runs
    against a live server to redeem it. The page must hold the code, never the token; the code
    yields the token exactly once, only to a UI Origin."""
    import webbrowser

    from aeroforge.cli import main

    opened: list[str] = []
    monkeypatch.setattr(webbrowser, "open", lambda url, *a, **k: opened.append(url) or True)
    monkeypatch.delenv("AEROFORGE_AGENT_CONTEXT", raising=False)
    port = _free_port()
    state = tmp_path / "state"
    tfile = token_file(port, state)
    assert main(["ui", "--port", str(port), "--state-dir", str(state)]) == 2  # no server yet
    proc = _start_server(tmp_path, port, "ui")
    try:
        tok = _wait_ready(proc, port, tfile)
        assert main(["ui", "--port", str(port), "--state-dir", str(state)]) == 0
        (uri,) = opened
        assert tok not in uri and uri.startswith("file://")
        page = state / "server" / f"open-ui-{port}.html"
        text = page.read_text()
        assert tok not in text
        prefix = launch_url(UI, "")
        assert prefix in text
        code = text.split(prefix, 1)[1].split('"', 1)[0]
        assert len(code) == 75 and tok not in code
        if POSIX:
            assert page.stat().st_mode & 0o777 == 0o600
        assert tok not in capsys.readouterr().err
        host = f"127.0.0.1:{port}"
        body = json.dumps({"code": code}).encode()
        json_h = {"Host": host, "Content-Type": "application/json"}
        # no Origin (another local process: token required) and a foreign Origin cannot
        assert _req(port, "POST", "/api/auth/exchange", json_h, body)[0] == 401
        assert _req(port, "POST", "/api/auth/exchange", {**json_h, "Origin": EVIL}, body)[0] == 403
        st, b = _req(port, "POST", "/api/auth/exchange", {**json_h, "Origin": UI}, body)
        assert st == 200 and json.loads(b) == {"token": tok}
        st, _ = _req(port, "POST", "/api/auth/exchange", {**json_h, "Origin": UI}, body)
        assert st == 401  # single use
    finally:
        _stop(proc)
    assert not page.exists() and not tfile.exists()  # server shutdown removes both files
    log = (tmp_path / "server-ui.log").read_text()
    # stdout is a file: the server prints neither a code nor the token, only the link file
    assert "#launch=" not in log and f"launch-url-{port}" in log and tok not in log
    monkeypatch.setenv("AEROFORGE_AGENT_CONTEXT", "1")
    write_token_file(tfile, tok)
    assert main(["ui", "--port", str(port), "--state-dir", str(state)]) == 2
    assert len(opened) == 1
