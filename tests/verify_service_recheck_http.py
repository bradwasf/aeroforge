"""Independent re-check (PR #31, second round): HTTP/WebSocket guard (D1, D2, D3, D4).

Expectations R1–R9 and R16 are in ``validation/reports/service-verification.md`` §9.1, written
before these tests ran. Confirmed defects are ``xfail(strict=True)`` with their RS id.

Three levels:
* raw ASGI scopes (exact header lists, chunked bodies, a counter of body bytes read);
* ``TestClient`` over every route enumerated from ``app.routes`` (nothing hand-picked);
* a live ``aeroforge-server`` subprocess on a free port in 47690–47699, 127.0.0.1 only, driven
  with raw sockets (absolute-form targets, HTTP/1.0, duplicate headers, slow bodies) and real
  WebSocket handshakes. Every process started here is stopped here (``finally``).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import signal
import socket
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest
import service_toy_plugins as TP
from _worker_ports import describe, worker_ports
from fastapi.routing import APIRoute, APIWebSocketRoute
from fastapi.testclient import TestClient
from starlette.testclient import WebSocketDenialResponse
from starlette.websockets import WebSocketDisconnect

from aeroforge.server.app import ALLOWED_ORIGINS, REPORT_HEADERS, create_app
from aeroforge.server.cli import bind_listener
from aeroforge.server.security import PUBLIC_PATHS, LocalApiGuard
from aeroforge.service import AeroForgeService

ROOT = Path(__file__).resolve().parents[1]
UI = ALLOWED_ORIGINS[0]
P = 47610  # default port of create_app
POSIX = os.name != "nt"


# =========================================================================================
# fixtures and raw helpers
# =========================================================================================
@pytest.fixture
def svc(tmp_path):
    return AeroForgeService(tmp_path / "home", plugins=TP.plugins())


@pytest.fixture
def app(svc):
    return create_app(svc, session=svc.local_session("alice"))


@pytest.fixture
def tok(app):
    return app.state.api_token


@pytest.fixture
def good(app, tok):
    return TestClient(app, base_url=f"http://127.0.0.1:{P}",
                      headers={"Authorization": f"Bearer {tok}"})


@pytest.fixture
def pid(good):
    r = good.post("/api/projects", json={"name": "Demo", "model": TP.model_dict(),
                                         "template": "toy-fixed-wing"})
    assert r.status_code == 201, r.text
    p = r.json()["id"]
    r = good.post(f"/api/projects/{p}/changes", json={
        "edits": [{"op": "replace", "path": "/mass/items/pilot/mass", "value": "82 kg"}],
        "message": "draft"})
    assert r.status_code == 201, r.text
    return p


def head_status(good, p):
    revs = good.get(f"/api/projects/{p}/revisions").json()
    head = good.get(f"/api/projects/{p}").json()
    return revs, head


def asgi(app, method, path, headers, chunks=(b"",), query=b""):
    """One request straight into the ASGI app. Returns status, headers, body and the number
    of body bytes the app pulled through ``receive``."""
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
             "method": method, "scheme": "http", "path": path, "raw_path": path.encode(),
             "query_string": query, "root_path": "",
             "headers": [(k.lower().encode("latin-1"), v.encode("latin-1")) for k, v in headers],
             "client": ("127.0.0.1", 50001), "server": ("127.0.0.1", P)}
    parts = list(chunks)
    out = {"status": None, "headers": {}, "body": b"", "read": 0}

    async def receive():
        if parts:
            c = parts.pop(0)
            out["read"] += len(c)
            return {"type": "http.request", "body": c, "more_body": bool(parts)}
        await asyncio.sleep(3600)

    async def send(msg):
        if msg["type"] == "http.response.start":
            out["status"] = msg["status"]
            out["headers"] = {k.decode(): v.decode() for k, v in msg["headers"]}
        elif msg["type"] == "http.response.body":
            out["body"] += msg.get("body", b"")

    async def run():
        await asyncio.wait_for(app(scope, receive, send), 30)

    asyncio.run(run())
    return out


def H(host=f"127.0.0.1:{P}", tok=None, origin=None, extra=()):
    h = [("host", host)] if host is not None else []
    if tok:
        h.append(("authorization", f"Bearer {tok}"))
    if origin is not None:
        h.append(("origin", origin))
    return h + list(extra)


# =========================================================================================
# R1 — D2 Host allow-list variants
# =========================================================================================
@pytest.mark.parametrize("host", [f"127.0.0.1:{P}", f"localhost:{P}", f"[::1]:{P}",
                                  f"LocalHost:{P}", f"[::1]:{P}".upper(), "127.0.0.1:47611",
                                  "localhost:47611", f" 127.0.0.1:{P} "])
def test_r1_loopback_hosts_are_served(app, tok, host):
    assert asgi(app, "GET", "/api/projects", H(host, tok))["status"] == 200


@pytest.mark.parametrize("host", [
    "attacker.example", f"attacker.example:{P}", f"localhost.:{P}", f"127.0.0.1.:{P}",
    "127.0.0.1", "localhost", f"127.0.0.1:{P + 2}", f"0.0.0.0:{P}", f"127.1:{P}",
    f"2130706433:{P}", f"[::ffff:127.0.0.1]:{P}", f"evil@127.0.0.1:{P}", f"127.0.0.1:{P}@evil",
    f"127.0.0.1:0{P}", f"localhost:{P}.", f"127.0.0.1:{P}/", "", f"127.0.0.2:{P}",
    f"localhost:{P} evil", f"xn--localhost:{P}", f"[0:0:0:0:0:0:0:1]:{P}",
])
def test_r1_foreign_and_lookalike_hosts_get_421_even_with_the_token(app, tok, host):
    r = asgi(app, "GET", "/api/projects", H(host, tok))
    assert r["status"] == 421, (host, r)
    assert json.loads(r["body"])["error"]["code"] == "bad_host"


def test_r1_missing_or_repeated_host_is_400(app, tok):
    assert asgi(app, "GET", "/api/projects", H(None, tok))["status"] == 400
    two = H(f"127.0.0.1:{P}", tok, extra=[("host", f"127.0.0.1:{P}")])
    assert asgi(app, "GET", "/api/projects", two)["status"] == 400
    mixed = H(f"127.0.0.1:{P}", tok, extra=[("host", "attacker.example")])
    assert asgi(app, "GET", "/api/projects", mixed)["status"] == 400


def test_r1_host_checked_on_public_paths_too(app):
    for path in sorted(PUBLIC_PATHS):
        assert asgi(app, "GET", path, H("attacker.example"))["status"] == 421, path


def test_r1_rebinding_cannot_approve_even_with_a_stolen_token(app, tok, good, pid):
    before = head_status(good, pid)
    r = asgi(app, "POST", f"/api/projects/{pid}/revisions/head/approve",
             H(f"attacker.example:{P}", tok, f"http://attacker.example:{P}",
               [("content-type", "application/json")]), [b"{}"])
    assert r["status"] == 421 and r["read"] == 0
    assert head_status(good, pid) == before


# =========================================================================================
# R2/R3 — D1 Origin allow-list variants
# =========================================================================================
BAD_ORIGINS = ["null", "http://evil.example", "https://127.0.0.1:47611",
               "http://127.0.0.1:47612", f"http://127.0.0.1:{P}", "http://127.0.0.1:47611/",
               "HTTP://127.0.0.1:47611", "http://LOCALHOST:47611", "file://", "",
               "http://127.0.0.1:47611.evil.example", "http://127.0.0.1", "http://[::1]:47611"]


@pytest.mark.parametrize("origin", BAD_ORIGINS)
def test_r2_foreign_origins_are_403_on_reads_and_writes_with_the_token(app, tok, good, pid,
                                                                      origin):
    before = head_status(good, pid)
    assert asgi(app, "GET", f"/api/projects/{pid}/model", H(tok=tok, origin=origin)
                )["status"] == 403
    r = asgi(app, "POST", f"/api/projects/{pid}/revisions/head/approve",
             H(tok=tok, origin=origin, extra=[("content-type", "application/json")]), [b"{}"])
    assert r["status"] == 403 and r["read"] == 0, r
    assert head_status(good, pid) == before


def test_r2_two_origin_headers_are_403(app, tok):
    h = H(tok=tok, origin=UI, extra=[("origin", UI)])
    assert asgi(app, "GET", "/api/projects", h)["status"] == 403


@pytest.mark.parametrize("origin", [*ALLOWED_ORIGINS, None])
def test_r2_ui_origins_and_no_origin_work_with_the_token(app, tok, origin):
    assert asgi(app, "GET", "/api/projects", H(tok=tok, origin=origin))["status"] == 200


# RS4 retargeted in the combined web + service re-check (web-verification.md §6.4). Its premise
# (docs/api.md recommending Swagger UI on /docs with Authorize, from where a same-origin POST got
# 403) no longer exists: RS1 removed the page (docs_url=None) and the advice. What is still worth
# pinning: no Swagger page is served, the docs no longer advise it, the API's own origin stays
# refused while it serves no UI, and becomes a UI origin exactly when it serves one (--ui-dir).
def test_r3_rs4_swagger_page_and_its_advice_are_gone(good):
    for path in ("/docs", "/redoc", "/docs/oauth2-redirect"):
        assert good.get(path).status_code == 404, path
    api_md = (ROOT / "docs" / "api.md").read_text()
    assert "Authorize" not in api_md
    assert "**disabled**" in api_md


def test_r3_rs4_api_origin_post_refused_unless_the_api_serves_the_ui(app, tok, pid, svc, tmp_path):
    body = [json.dumps({"edits": []}).encode()]
    hdr = H(tok=tok, origin=f"http://127.0.0.1:{P}", extra=[("content-type", "application/json")])
    assert asgi(app, "POST", f"/api/projects/{pid}/impact", hdr, list(body))["status"] == 403
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<!doctype html><title>ui</title>")
    served = create_app(svc, session=svc.local_session("alice"), token=tok, ui_dir=dist)
    r = asgi(served, "POST", f"/api/projects/{pid}/impact", hdr, list(body))
    # past the guard: the route itself answers (422: an empty edit list is invalid)
    assert r["status"] not in (401, 403, 421) and b"forbidden_origin" not in r["body"], r


# =========================================================================================
# R4 — OPTIONS skips Origin/token: must be harmless
# =========================================================================================
def _routes(app):
    out = []
    for r in app.routes:
        if isinstance(r, APIRoute | APIWebSocketRoute):
            path = re.sub(r"\{([^}:]+)(:path)?\}", "x", r.path)
            methods = sorted(getattr(r, "methods", None) or {"WEBSOCKET"})
            out.append((r.path, path, methods))
    return out


def test_r4_every_route_enumerated(app):
    rs = _routes(app)
    assert len(rs) >= 40, len(rs)  # sanity: the enumeration sees the whole API
    assert any(p == "/api/events" for p, _, _ in rs)


def test_r4_non_preflight_options_never_executes_a_route(app, good, pid):
    before = head_status(good, pid)
    for tmpl, path, _ in _routes(app):
        path = path.replace("/x/", f"/{pid}/", 1) if path.startswith("/api/projects/x") else path
        for origin in (None, "http://evil.example", "null"):
            r = asgi(app, "OPTIONS", path, H(origin=origin))
            assert r["status"] in (405, 404), (tmpl, origin, r["status"], r["body"][:200])
            assert "access-control-allow-origin" not in r["headers"], (tmpl, origin)
    assert head_status(good, pid) == before


def test_r4_foreign_preflight_gets_no_cors_grant(app):
    r = asgi(app, "OPTIONS", "/api/projects",
             H(origin="http://evil.example",
               extra=[("access-control-request-method", "POST"),
                      ("access-control-request-headers", "authorization,content-type")]))
    assert r["status"] == 400 and "access-control-allow-origin" not in r["headers"]
    r = asgi(app, "OPTIONS", "/api/projects",
             H(origin=UI, extra=[("access-control-request-method", "POST"),
                                 ("access-control-request-headers", "authorization")]))
    assert r["status"] == 200 and r["headers"]["access-control-allow-origin"] == UI
    assert "access-control-allow-credentials" not in r["headers"]


# =========================================================================================
# R5 — D3 token on every route and method
# =========================================================================================
def test_r5_every_route_and_method_needs_the_token_and_checks_host_and_origin(app, tok):
    checked = 0
    for tmpl, path, methods in _routes(app):
        if methods == ["WEBSOCKET"]:
            continue
        for m in [*methods, "HEAD"] if "GET" in methods else methods:
            body = (b"{}",) if m in ("POST", "PUT", "PATCH", "DELETE") else (b"",)
            ct = [("content-type", "application/json")]
            no_tok = asgi(app, m, path, H(extra=ct), body)
            if tmpl in PUBLIC_PATHS and m in ("GET", "HEAD"):
                # public: no token; FastAPI GET routes answer HEAD with 405 (no data)
                assert no_tok["status"] == (200 if m == "GET" else 405), (tmpl, m)
                continue
            assert no_tok["status"] == 401, (tmpl, m, no_tok["status"])
            assert no_tok["read"] == 0, (tmpl, m)
            assert no_tok["headers"]["www-authenticate"].startswith("Bearer")
            wrong = asgi(app, m, path, H(tok=tok[:-1] + ("A" if tok[-1] != "A" else "B"),
                                         extra=ct), body)
            assert wrong["status"] == 401 and wrong["read"] == 0, (tmpl, m)
            assert asgi(app, m, path, H("evil.example", tok, extra=ct), body)["status"] == 421
            assert asgi(app, m, path, H(tok=tok, origin="null", extra=ct), body
                        )["status"] == 403
            checked += 1
    assert checked >= 40, checked


@pytest.mark.parametrize("auth", ["Bearer", "Bearer ", "Basic {t}", "Token {t}", "{t}",
                                  "Bearer {t} extra", "Bearer {t}\x00", "Bearer {T}",
                                  "Bearer {t}=", "Bearer\t{t}", "bearer {t}"])
def test_r5_malformed_authorization_variants(app, tok, auth):
    value = auth.format(t=tok, T=tok.upper())
    r = asgi(app, "GET", "/api/projects", H(extra=[("authorization", value)]))
    expect = 200 if auth == "bearer {t}" else 401
    assert r["status"] == expect, (auth, r["status"])
    assert tok not in r["body"].decode("latin-1")


def test_r5_token_never_in_query_cookie_or_responses(app, tok, good, pid):
    for q in (f"token={tok}".encode(), f"access_token={tok}".encode()):
        assert asgi(app, "GET", "/api/projects", H(), query=q)["status"] == 401
    assert asgi(app, "GET", "/api/projects",
                H(extra=[("cookie", f"token={tok}")]))["status"] == 401
    two = H(tok=tok, extra=[("authorization", f"Bearer {tok}")])
    assert asgi(app, "GET", "/api/projects", two)["status"] == 401  # ambiguous → refused
    for path in ("/openapi.json", "/api/health", "/api/session", "/api/settings",
                 "/api/assistant", f"/api/projects/{pid}", "/docs", "/redoc"):
        r = good.get(path)
        assert tok not in r.text, path


def test_r5_guard_uses_constant_time_compare_and_256_bit_tokens(app, tok):
    import inspect

    from aeroforge.server import security

    src = inspect.getsource(LocalApiGuard._token_ok)
    assert "hmac.compare_digest" in src and "==" not in src
    assert re.fullmatch(r"[A-Za-z0-9_-]{43}", tok)  # token_urlsafe(32): 32 bytes, 43 chars
    assert "secrets.token_urlsafe(32)" in inspect.getsource(security.new_token)
    # per-start rotation is checked on the live server (test_live_r5_token_file_rotation...)


# =========================================================================================
# R8 — bodies before authentication (the final change)
# =========================================================================================
def test_r8_unauthenticated_bodies_are_never_read(app, pid):
    path = f"/api/projects/{pid}/revisions/head/approve"
    ct = [("content-type", "application/json")]
    # chunked (no Content-Length), many chunks: 401 and zero bytes pulled
    r = asgi(app, "POST", path, H(extra=ct), [b"{" * 1024] * 64 + [b"}"])
    assert r["status"] == 401 and r["read"] == 0
    # foreign Origin, no token: 403 before reading
    r = asgi(app, "POST", path, H(origin="http://evil.example", extra=ct), [b"{}"] * 8)
    assert r["status"] == 403 and r["read"] == 0
    # declared oversize: 413 before anything, even without a token
    big = H(extra=[*ct, ("content-length", str(64 * 2**20))])
    r = asgi(app, "POST", path, big, [b"{}"])
    assert r["status"] == 413 and r["read"] == 0


def test_r8_authenticated_streamed_body_stops_at_the_limit(svc, pid):
    app = create_app(svc, session=svc.local_session("alice"), max_body_bytes=4096)
    t = app.state.api_token
    chunks = [b" " * 1000] * 50  # 50 kB streamed, no Content-Length
    r = asgi(app, "POST", f"/api/projects/{pid}/impact",
             H(tok=t, extra=[("content-type", "application/json")]), chunks)
    assert r["status"] == 413
    assert 4096 < r["read"] <= 4096 + 1000  # stopped within one chunk of the limit


@pytest.mark.parametrize("cl", ["-1", "abc", "1e3", " 10", "+10", "0x10"])
def test_r8_odd_content_length_never_crashes(app, tok, pid, cl):
    r = asgi(app, "POST", f"/api/projects/{pid}/impact",
             H(tok=tok, extra=[("content-type", "application/json"), ("content-length", cl)]),
             [json.dumps({"edits": []}).encode()])
    assert r["status"] in (200, 400, 422), (cl, r["status"])


@pytest.mark.parametrize("ctype", [None, "text/plain", "application/x-www-form-urlencoded",
                                   "multipart/form-data; boundary=x", "application/json5",
                                   "application/jsonx", "text/json", "application/ld+json"])
def test_r8_non_json_bodies_are_415_with_the_token(app, tok, good, pid, ctype):
    before = head_status(good, pid)
    extra = [] if ctype is None else [("content-type", ctype)]
    r = asgi(app, "POST", f"/api/projects/{pid}/revisions/head/approve",
             H(tok=tok, extra=extra), [b"{}"])
    assert r["status"] == 415, (ctype, r["status"])
    assert head_status(good, pid) == before


# =========================================================================================
# R9 — WebSocket (TestClient)
# =========================================================================================
def _ws(app, headers, subprotocols=None, url=f"ws://127.0.0.1:{P}/api/events"):
    c = TestClient(app, base_url=f"http://127.0.0.1:{P}")
    return c.websocket_connect(url, headers=headers, subprotocols=subprotocols)


def test_r9_ws_token_subprotocol_accepted_and_never_echoed(app, tok):
    with _ws(app, {"origin": UI}, ["aeroforge.v1", f"aeroforge.token.{tok}"]) as ws:
        assert ws.accepted_subprotocol == "aeroforge.v1"
        assert ws.receive_json()["type"] == "subscribed"
    with _ws(app, {"origin": UI}, [f"aeroforge.token.{tok}"]) as ws:
        assert ws.accepted_subprotocol is None  # never selects the token entry
        ws.receive_json()


@pytest.mark.parametrize("protos,headers,url_q", [
    (None, {"origin": UI}, ""),
    (["aeroforge.v1"], {"origin": UI}, ""),
    (["aeroforge.v1", "aeroforge.token.WRONG"], {"origin": UI}, ""),
    (["aeroforge.v1"], {"origin": UI}, "?token={t}"),
    (["aeroforge.v1", "aeroforge.token."], {"origin": UI}, ""),
])
def test_r9_ws_without_a_valid_token_is_refused(app, tok, protos, headers, url_q):
    url = f"ws://127.0.0.1:{P}/api/events" + url_q.format(t=tok)
    with pytest.raises((WebSocketDenialResponse, WebSocketDisconnect)) as ei:
        with _ws(app, headers, protos, url):
            pass
    if isinstance(ei.value, WebSocketDenialResponse):
        assert ei.value.status_code == 401


@pytest.mark.parametrize("origin", ["null", "http://evil.example", f"http://127.0.0.1:{P}",
                                    "https://127.0.0.1:47611"])
def test_r9_ws_foreign_origin_with_token_is_closed(app, tok, origin):
    with pytest.raises(WebSocketDisconnect) as ei:
        with _ws(app, {"origin": origin}, ["aeroforge.v1", f"aeroforge.token.{tok}"]):
            pass
    assert ei.value.code == 1008


def test_r9_ws_rebinding_host_is_refused(app, tok):
    c = TestClient(app, base_url=f"http://attacker.example:{P}")
    with pytest.raises((WebSocketDenialResponse, WebSocketDisconnect)) as ei:
        with c.websocket_connect(f"ws://attacker.example:{P}/api/events",
                                 headers={"origin": f"http://attacker.example:{P}"},
                                 subprotocols=["aeroforge.v1", f"aeroforge.token.{tok}"]):
            pass
    if isinstance(ei.value, WebSocketDenialResponse):
        assert ei.value.status_code == 421


# =========================================================================================
# R7 / R16 — docs page and docs-vs-behaviour
# =========================================================================================
def test_r7_docs_page_loads_no_third_party_script(good):
    html = good.get("/docs").text
    ext = re.findall(r"<script[^>]+src=[\"'](https?://[^\"']+)", html)
    assert not ext, ext


def test_r7_fact_docs_page_script_sources(good):
    """Record what /docs actually references (fact for the report)."""
    html = good.get("/docs").text
    srcs = re.findall(r"(?:src|href)=[\"'](https?://[^\"']+)", html)
    print("\n/docs external references:", srcs)
    assert all("integrity=" not in html for _ in [0])  # no SRI attribute anywhere


def test_r16_security_md_lists_every_public_path():
    text = (ROOT / "SECURITY.md").read_text()
    # the policy names /api/health and "the OpenAPI document"; the guard also serves these
    for p in ("/docs", "/redoc"):
        assert p in text, p


def test_r16_report_headers_still_present_on_every_report_file_type(good, svc, pid):
    me = svc.local_session("alice")
    svc.run_analyses(pid, by=me, wait=True)
    info = svc.generate_report(pid, by=me)
    rid = info["id"]
    names = sorted(p.name for p in Path(info["path"]).iterdir() if p.is_file())
    assert any(n.endswith(".html") for n in names)
    for n in names:
        r = good.get(f"/api/projects/{pid}/reports/{rid}/{n}")
        assert r.status_code == 200, n
        for k, v in REPORT_HEADERS.items():
            assert r.headers[k] == v, (n, k)


# =========================================================================================
# live server (R1, R5, R6, R8, R9 at the socket level)
# =========================================================================================
def _free_port() -> int:
    for p in worker_ports(47690, 47700):
        try:
            s = bind_listener(p)
        except OSError:
            continue
        s.close()
        return p
    raise RuntimeError(f"no free port in {describe(worker_ports(47690, 47700))} (not skipping: this check is required)")


class Live:
    def __init__(self, tmp: Path, tag: str, port: int | None = None):
        self.port = port or _free_port()
        self.state = tmp / "state"
        self.log = tmp / f"server-{tag}.log"
        env = {k: v for k, v in os.environ.items() if not k.startswith("AEROFORGE_")}
        env["AEROFORGE_STATE_DIR"] = str(self.state)
        self.proc = subprocess.Popen(
            # RW3 retarget (implementer, web-verification.md §7): a server without --ui-dir
            # now serves a built web/dist by default; these tests were written for (and keep
            # testing) the separate-UI mode, so they pin it with --no-serve-ui.
            [sys.executable, "-c", "from aeroforge.server.cli import main; main()",
             "--port", str(self.port), "--home", str(tmp / "home"), "--no-serve-ui"],
            stdout=self.log.open("wb"), stderr=subprocess.STDOUT, env=env, cwd=tmp,
        )
        self.tfile = self.state / "server" / f"api-token-{self.port}"
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            assert self.proc.poll() is None, self.log.read_text()
            if self.tfile.exists():
                with contextlib.suppress(OSError):
                    if self.raw(b"GET /api/health HTTP/1.1\r\nHost: 127.0.0.1:%d\r\n"
                                b"Connection: close\r\n\r\n" % self.port).startswith(
                                    b"HTTP/1.1 200"):
                        self.token = self.tfile.read_text().strip()
                        return
            time.sleep(0.1)
        raise AssertionError("server did not start")

    def raw(self, data: bytes, *, timeout=10.0, then: bytes | None = None,
            pause: float = 0.0) -> bytes:
        s = socket.create_connection(("127.0.0.1", self.port), timeout=timeout)
        try:
            s.sendall(data)
            if then is not None:
                time.sleep(pause)
                with contextlib.suppress(OSError):
                    s.sendall(then)
            buf = b""
            while True:
                try:
                    c = s.recv(65536)
                except TimeoutError:
                    break
                if not c:
                    break
                buf += c
                if b"\r\n\r\n" in buf:
                    head, _, rest = buf.partition(b"\r\n\r\n")
                    m = re.search(rb"content-length: *(\d+)", head, re.I)
                    if m and len(rest) >= int(m.group(1)):
                        break
            return buf
        finally:
            s.close()

    def req(self, method, path, *, host=None, tok=True, origin=None, body=None,
            extra=b"") -> tuple[int, bytes]:
        host = host or f"127.0.0.1:{self.port}"
        lines = [f"{method} {path} HTTP/1.1", f"Host: {host}", "Connection: close"]
        if tok:
            lines.append(f"Authorization: Bearer {self.token if tok is True else tok}")
        if origin:
            lines.append(f"Origin: {origin}")
        data = b""
        if body is not None:
            data = json.dumps(body).encode()
            lines += ["Content-Type: application/json", f"Content-Length: {len(data)}"]
        out = self.raw(("\r\n".join(lines) + "\r\n").encode() + extra + b"\r\n" + data)
        status = int(out.split(b" ", 2)[1]) if out.startswith(b"HTTP/") else -1
        return status, out

    def stop(self, sig=signal.SIGTERM):
        if self.proc.poll() is None:
            self.proc.send_signal(sig)
            try:
                self.proc.wait(20)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(10)


@pytest.fixture
def live(tmp_path):
    srv = Live(tmp_path, "a")
    try:
        yield srv
    finally:
        srv.stop()


def _project(live) -> str:
    from aeroforge.testing import example_aircraft_dict

    st, out = live.req("POST", "/api/projects", body={"name": "Live",
                                                      "model": example_aircraft_dict()})
    assert st == 201, out[-500:]
    pid = json.loads(out.partition(b"\r\n\r\n")[2])["id"]
    st, out = live.req("POST", f"/api/projects/{pid}/changes", body={
        "edits": [{"op": "replace", "path": "/mass/items/pilot/mass", "value": "83 kg"}],
        "message": "draft", "move_head": True})
    assert st == 201, out[-500:]
    return pid


def _head_approved(live, pid) -> bool:
    st, out = live.req("GET", f"/api/projects/{pid}/revisions/head")
    assert st == 200
    return json.loads(out.partition(b"\r\n\r\n")[2])["status"] == "approved"


def test_live_r1_host_forms_at_the_socket(live):
    pid = _project(live)
    p = live.port
    cases = {
        f"attacker.example:{p}": 421, f"localhost.:{p}": 421, f"127.0.0.1.:{p}": 421,
        f"LOCALHOST:{p}": 200, f"[::1]:{p}": 200, "127.0.0.1": 421, f"127.0.0.1:{p + 1}": 421,
    }
    for host, want in cases.items():
        st, _ = live.req("GET", "/api/projects", host=host)
        assert st == want, (host, st)
    # absolute-form target naming another authority; Host is loopback → token still needed
    t = (f"GET http://attacker.example:{p}/api/projects HTTP/1.1\r\nHost: 127.0.0.1:{p}\r\n"
         "Connection: close\r\n\r\n").encode()
    assert live.raw(t).startswith(b"HTTP/1.1 401")
    # absolute-form naming loopback but a rebinding Host header → 421
    t = (f"GET http://127.0.0.1:{p}/api/projects HTTP/1.1\r\nHost: attacker.example:{p}\r\n"
         f"Authorization: Bearer {live.token}\r\nConnection: close\r\n\r\n").encode()
    assert live.raw(t).startswith(b"HTTP/1.1 421")
    # HTTP/1.0 without Host → 400; duplicate Host → 400 (or refused by the HTTP parser)
    out = live.raw(f"GET /api/projects HTTP/1.0\r\nAuthorization: Bearer {live.token}\r\n\r\n"
                   .encode())
    assert out.split(b" ", 2)[1] == b"400", out[:200]
    out = live.raw((f"GET /api/projects HTTP/1.1\r\nHost: 127.0.0.1:{p}\r\nHost: "
                    f"attacker.example\r\nAuthorization: Bearer {live.token}\r\n"
                    "Connection: close\r\n\r\n").encode())
    assert out.split(b" ", 2)[1] == b"400", out[:200]
    # rebinding approve without and with the token: refused, head unchanged
    for tok in (False, True):
        st, _ = live.req("POST", f"/api/projects/{pid}/revisions/head/approve",
                         host=f"attacker.example:{p}", origin=f"http://attacker.example:{p}",
                         tok=tok, body={})
        assert st == 421
    assert not _head_approved(live, pid)


def test_live_r2_csrf_variants_cannot_approve(live):
    pid = _project(live)
    path = f"/api/projects/{pid}/revisions/head/approve"
    # what a cross-site page can send without a preflight: no token, text/plain or no type
    for ctype in (None, "text/plain", "application/x-www-form-urlencoded"):
        extra = b"" if ctype is None else f"Content-Type: {ctype}\r\n".encode()
        lines = (f"POST {path} HTTP/1.1\r\nHost: 127.0.0.1:{live.port}\r\nOrigin: "
                 f"http://evil.example\r\nContent-Length: 2\r\nConnection: close\r\n").encode()
        out = live.raw(lines + extra + b"\r\n{}")
        assert out.split(b" ", 2)[1] == b"403", out[:200]
    for origin in ("null", "https://127.0.0.1:47611", f"http://127.0.0.1:{live.port}"):
        st, _ = live.req("POST", path, origin=origin, body={})
        assert st == 403, origin
    assert not _head_approved(live, pid)
    st, _ = live.req("POST", path, origin=UI, body={})  # the legitimate UI path still works
    assert st == 200 and _head_approved(live, pid)


def test_live_r8_slow_and_huge_bodies_before_auth(live):
    pid = _project(live)
    p = live.port
    path = f"/api/projects/{pid}/revisions/head/approve"
    # declares 1 MB, sends 10 bytes, then stalls: the 401 must arrive without the body
    head = (f"POST {path} HTTP/1.1\r\nHost: 127.0.0.1:{p}\r\nContent-Type: application/json\r\n"
            "Content-Length: 1000000\r\nConnection: close\r\n\r\n{\"note\":\"").encode()
    t0 = time.monotonic()
    out = live.raw(head, timeout=5)
    dt = time.monotonic() - t0
    assert out.startswith(b"HTTP/1.1 401") and dt < 3, (out[:100], dt)
    # chunked, trickled, no token
    head = (f"POST {path} HTTP/1.1\r\nHost: 127.0.0.1:{p}\r\nContent-Type: application/json\r\n"
            "Transfer-Encoding: chunked\r\nConnection: close\r\n\r\n5\r\n{\"a\":\r\n").encode()
    t0 = time.monotonic()
    out = live.raw(head, timeout=5)
    assert out.startswith(b"HTTP/1.1 401") and time.monotonic() - t0 < 3
    # declared 64 MiB without a token: 413 at once
    head = (f"POST {path} HTTP/1.1\r\nHost: 127.0.0.1:{p}\r\nContent-Type: application/json\r\n"
            f"Content-Length: {64 * 2**20}\r\nConnection: close\r\n\r\n").encode()
    assert live.raw(head, timeout=5).startswith(b"HTTP/1.1 413")
    # authenticated, streamed 12 MiB chunked: 413 once the 10 MiB limit is crossed
    s = socket.create_connection(("127.0.0.1", p), timeout=20)
    try:
        s.sendall((f"POST /api/projects/{pid}/impact HTTP/1.1\r\nHost: 127.0.0.1:{p}\r\n"
                   f"Authorization: Bearer {live.token}\r\nContent-Type: application/json\r\n"
                   "Transfer-Encoding: chunked\r\nConnection: close\r\n\r\n").encode())
        chunk = b" " * 2**20
        sent = 0
        with contextlib.suppress(OSError):
            for _ in range(12):
                s.sendall(b"%x\r\n" % len(chunk) + chunk + b"\r\n")
                sent += 1
        s.settimeout(10)
        out = s.recv(4096)
    finally:
        s.close()
    assert out.startswith(b"HTTP/1.1 413"), out[:200]
    assert not _head_approved(live, pid)


def test_live_r9_websocket_handshakes(live):
    from websockets.exceptions import InvalidStatus
    from websockets.sync.client import connect

    url = f"ws://127.0.0.1:{live.port}/api/events"
    with connect(url, origin=UI, subprotocols=["aeroforge.v1", f"aeroforge.token.{live.token}"],
                 open_timeout=10) as ws:
        assert ws.subprotocol == "aeroforge.v1"
        assert live.token not in str(ws.response.headers)
        assert json.loads(ws.recv(timeout=10))["type"] == "subscribed"
    with connect(url, additional_headers={"Authorization": f"Bearer {live.token}"},
                 open_timeout=10) as ws:
        assert json.loads(ws.recv(timeout=10))["type"] == "subscribed"
    for kw, want in (
        ({"origin": UI, "subprotocols": ["aeroforge.v1"]}, 401),
        ({"origin": "http://evil.example",
          "subprotocols": ["aeroforge.v1", f"aeroforge.token.{live.token}"]}, 403),
        ({"origin": "null", "subprotocols": ["aeroforge.v1", f"aeroforge.token.{live.token}"]},
         403),
    ):
        with pytest.raises(InvalidStatus) as ei:
            with connect(url, open_timeout=10, **kw):
                pass
        assert ei.value.response.status_code == want, kw
    with pytest.raises(InvalidStatus) as ei:
        with connect(f"ws://127.0.0.1:{live.port}/api/events?token={live.token}", origin=UI,
                     open_timeout=10):
            pass
    assert ei.value.response.status_code == 401
    # rebinding Host on the handshake
    raw = (f"GET /api/events HTTP/1.1\r\nHost: attacker.example:{live.port}\r\n"
           "Upgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Version: 13\r\n"
           "Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n"
           f"Sec-WebSocket-Protocol: aeroforge.v1, aeroforge.token.{live.token}\r\n"
           f"Origin: http://attacker.example:{live.port}\r\n\r\n").encode()
    assert live.raw(raw, timeout=5).startswith(b"HTTP/1.1 421")


def test_live_r5_token_file_rotation_and_cleanup(tmp_path):
    a = Live(tmp_path, "rot1")
    try:
        t1, port = a.token, a.port
        st = a.tfile.stat()
        if POSIX:
            assert stat.S_IMODE(st.st_mode) == 0o600
            assert stat.S_IMODE(a.tfile.parent.stat().st_mode) == 0o700
            assert st.st_uid == os.getuid()
        assert a.req("GET", "/api/projects")[0] == 200
    finally:
        a.stop(signal.SIGTERM)
    assert not a.tfile.exists(), "token file left behind after SIGTERM"
    b = Live(tmp_path, "rot2", port=port)  # immediate restart on the same port (D13)
    try:
        assert b.token != t1
        assert b.req("GET", "/api/projects", tok=t1)[0] == 401  # old token dead
        assert b.req("GET", "/api/projects")[0] == 200
    finally:
        b.stop(signal.SIGINT)
    assert not b.tfile.exists(), "token file left behind after SIGINT"


def test_live_r5_token_absent_from_access_log_and_error_bodies(live):
    pid = _project(live)
    for path in ("/api/projects", f"/api/projects/{pid}/model", "/api/nope"):
        live.req("GET", path)
    st, out = live.req("GET", "/api/projects", tok=live.token + "x")
    assert st == 401 and live.token.encode() not in out
    live.stop()
    log = live.log.read_text()
    access = [ln for ln in log.splitlines() if '"GET ' in ln or '"POST ' in ln]
    assert access, "uvicorn access log expected at log level info"
    assert not any(live.token in ln for ln in access)
    # RS2 is fixed: tightened in the combined re-check (was "<= 1", the launch line)
    assert log.count(live.token) == 0


def test_live_r6_token_not_printed_on_stdout(live):
    live.stop()
    assert live.token not in live.log.read_text(), "the bearer token is in the server log"



# RS2 retargeted in the combined web + service re-check (web-verification.md §6.4). The original
# test looked for ``#token=`` in the log. The URL now carries a launch code, so the old assertion
# failed for a reason unrelated to RS2 (no match at all), which would have kept the strict xfail
# "passing" forever. The "one-time" claim is now tested on what the server really prints.
def test_live_r6_launch_link_is_one_time(live):
    log = live.log.read_text()
    assert "#token=" not in log
    # RW2 retarget (implementer, web-verification.md §7): stdout is a file, so the server
    # prints no code, only the path of the owner-only file that holds the link.
    assert "#launch=" not in log
    lfile = live.state / "server" / f"launch-url-{live.port}"
    assert str(lfile) in log
    m = re.search(r"#launch=([A-Za-z0-9_-]+)", lfile.read_text())
    assert m and m.group(1) != live.token and live.token not in m.group(1)
    code = m.group(1)
    assert live.req("GET", "/api/projects", tok=code)[0] == 401  # a code is not a bearer token
    hdr = b"Origin: " + UI.encode() + b"\r\n"
    st, out = live.req("POST", "/api/auth/exchange", tok=False, body={"code": code}, extra=hdr)
    assert st == 200 and json.loads(out.split(b"\r\n\r\n", 1)[1]) == {"token": live.token}
    assert live.req("POST", "/api/auth/exchange", tok=False, body={"code": code}, extra=hdr)[0] == 401
