"""Independent verification (T09 / PR #31): HTTP-layer attacks on the local API.

Threat model (verification brief): local single-user tool; adversaries are AI agents, malicious
web pages in the user's browser (CSRF, DNS rebinding, cross-origin WebSocket), malicious
project files and other local users. Each test asserts the *secure* behaviour; confirmed
defects are ``xfail(strict=True)`` with their defect id from
``validation/reports/service-verification.md``.

Browser facts the CSRF tests rely on (Fetch standard, "CORS-safelisted request-header" and
"extract a body"): a cross-origin ``fetch(url, {method: "POST", mode: "no-cors", body: new
Blob([json])})`` or ``navigator.sendBeacon(url, new Blob([json]))`` is sent *without* a
preflight and *without* a ``Content-Type`` header (an untyped Blob sets none), carrying the
attacker's ``Origin``. The page cannot read the response, but the server still executes the
request. DNS rebinding: the page's own origin resolves to 127.0.0.1, so requests carry
``Host: attacker.example:47610`` and responses are readable same-origin.
"""

from __future__ import annotations

import json

import pytest
import service_toy_plugins as TP
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from aeroforge.server.app import ALLOWED_ORIGINS, create_app
from aeroforge.service import AeroForgeService

EVIL = "http://evil.example"


@pytest.fixture
def svc(tmp_path):
    return AeroForgeService(tmp_path / "home", plugins=TP.plugins())


@pytest.fixture
def client(svc):
    return TestClient(create_app(svc, session=svc.local_session("alice")),
                      base_url="http://127.0.0.1:47610")


@pytest.fixture
def demo(client):
    r = client.post("/api/projects", json={"name": "Demo", "model": TP.model_dict(),
                                           "template": "toy-fixed-wing"})
    assert r.status_code == 201, r.text
    pid = r.json()["id"]
    # a human change -> unapproved draft at head (what a CSRF "approve head" would target)
    r = client.post(f"/api/projects/{pid}/changes", json={
        "edits": [{"op": "replace", "path": "/mass/items/pilot/mass", "value": "81 kg"}],
        "message": "pilot"})
    assert r.status_code == 201 and r.json()["revision"]["status"] == "draft", r.text
    return pid


def _head(client, pid):
    return client.get(f"/api/projects/{pid}/revisions/head").json()


def raw_get(client, path: str) -> tuple[int, bytes]:
    """GET ``path`` exactly as given (no client-side dot-segment normalisation, as with
    ``curl --path-as-is``): uvicorn hands routing the percent-decoded, un-normalised path."""
    import asyncio
    from urllib.parse import unquote

    app = client.app
    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "GET",
        "scheme": "http", "path": unquote(path), "raw_path": path.encode(), "query_string": b"",
        "root_path": "", "headers": [(b"host", b"127.0.0.1:47610")],
        "client": ("127.0.0.1", 50000), "server": ("127.0.0.1", 47610),
    }
    out: dict = {"status": None, "body": b""}

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(msg):
        if msg["type"] == "http.response.start":
            out["status"] = msg["status"]
        elif msg["type"] == "http.response.body":
            out["body"] += msg.get("body", b"")

    asyncio.run(app(scope, receive, send))
    return out["status"], out["body"]


# =========================================================================================
# CSRF: cross-site simple requests
# =========================================================================================
def test_csrf_untyped_body_cannot_approve_head(client, demo):
    """Cross-site simple POST (no Content-Type). Refused here only because FastAPI >= its
    ``strict_content_type`` default does not parse it; FastAPI 0.115.x (allowed by
    pyproject ``fastapi>=0.115``) parses it and executes the approval (defect D1, shown in
    the verification report with a probe against 0.115.0 and 0.115.14)."""
    before = _head(client, demo)
    r = client.post(f"/api/projects/{demo}/revisions/head/approve",
                    content=b'{"note": "csrf"}', headers={"Origin": EVIL})
    after = _head(client, demo)
    assert after["status"] == "draft" and after["id"] == before["id"], (r.status_code, after)
    assert 400 <= r.status_code < 500


def test_csrf_untyped_body_cannot_forge_human_change(client, demo):
    before = _head(client, demo)["id"]
    body = json.dumps({"edits": [{"op": "replace", "path": "/mass/items/pilot/mass",
                                  "value": "1 kg"}], "message": "csrf"}).encode()
    r = client.post(f"/api/projects/{demo}/changes", content=body, headers={"Origin": EVIL})
    assert _head(client, demo)["id"] == before, r.text
    assert 400 <= r.status_code < 500


def test_csrf_untyped_body_cannot_create_project(client):
    body = json.dumps({"name": "Pwned", "model": TP.model_dict()}).encode()
    r = client.post("/api/projects", content=body, headers={"Origin": EVIL})
    assert 400 <= r.status_code < 500
    assert client.get("/api/projects").json() == []


def test_csrf_untyped_body_cannot_chat_with_assistant(client):
    r = client.post("/api/assistant/chat", content=b'{"messages": [{"role": "user", '
                    b'"content": "hi"}]}', headers={"Origin": EVIL})
    assert r.status_code == 422


@pytest.mark.xfail(strict=True, reason="defect D1: no server-side Origin check on "
                   "state-changing requests (CORS only hides responses)")
def test_foreign_origin_state_change_is_refused_server_side(client, demo):
    """Defence in depth independent of the FastAPI version: a request carrying a foreign
    ``Origin`` must not change state, whatever its content type."""
    before = _head(client, demo)
    r = client.post(f"/api/projects/{demo}/revisions/head/approve", json={"note": "x"},
                    headers={"Origin": EVIL})
    assert r.status_code == 403
    assert _head(client, demo) == before


@pytest.mark.xfail(strict=True, reason="defect D3: the API has no credential at all; any "
                   "local process or OS user reaching 127.0.0.1:47610 acts as the human")
def test_approval_needs_a_credential_not_just_loopback_access(client, demo):
    """A local client presenting no session secret (e.g. another OS user's process, which
    sends no Origin) must not be able to approve."""
    r = client.post(f"/api/projects/{demo}/revisions/head/approve", json={"note": "x"})
    assert r.status_code in (401, 403)
    assert _head(client, demo)["status"] == "draft"


def test_text_plain_body_is_not_parsed_as_json(client, demo):
    """``Content-Type: text/plain`` (the classic form-CSRF type) is not treated as JSON."""
    r = client.post(f"/api/projects/{demo}/revisions/head/approve", content=b'{"note": "x"}',
                    headers={"Origin": EVIL, "Content-Type": "text/plain"})
    assert r.status_code == 422
    assert _head(client, demo)["status"] == "draft"


def test_form_urlencoded_body_is_not_parsed(client, demo):
    r = client.post(f"/api/projects/{demo}/revisions/head/approve",
                    content=b"note=x", headers={"Origin": EVIL,
                                                "Content-Type": "application/x-www-form-urlencoded"})
    assert r.status_code == 422
    assert _head(client, demo)["status"] == "draft"


def test_same_origin_ui_request_still_works(client, demo):
    """Control: the web IDE origin with a JSON body is accepted (fixes must keep this)."""
    r = client.post(f"/api/projects/{demo}/revisions/head/approve", json={"note": "ok"},
                    headers={"Origin": ALLOWED_ORIGINS[0]})
    assert r.status_code == 200 and r.json()["status"] == "approved"


# =========================================================================================
# DNS rebinding: Host header
# =========================================================================================
@pytest.mark.xfail(strict=True, reason="defect D2: no Host-header allow-list (DNS rebinding "
                   "gives a web page same-origin read/write access)")
@pytest.mark.parametrize("host", ["attacker.example:47610", "attacker.example", "127.0.0.1.nip.io:47610"])
def test_foreign_host_header_is_rejected(svc, host):
    c = TestClient(create_app(svc, session=svc.local_session("alice")), base_url=f"http://{host}")
    r = c.get("/api/projects")
    assert r.status_code in (400, 421), r.status_code


@pytest.mark.xfail(strict=True, reason="defect D2: a DNS-rebound page (Host and Origin "
                   "attacker.example:47610, same-origin so JSON needs no preflight) can read "
                   "revision ids and approve")
def test_dns_rebinding_cannot_read_and_approve(svc, demo):
    atk = "attacker.example:47610"
    c = TestClient(create_app(svc, session=svc.local_session("alice")), base_url=f"http://{atk}")
    hdr = {"Origin": f"http://{atk}"}
    projects = c.get("/api/projects", headers=hdr)
    leaked = projects.status_code == 200 and projects.json()
    r = c.post(f"/api/projects/{demo}/revisions/head/approve", json={"note": "rebind"},
               headers=hdr)
    head = svc.get_revision(demo)
    assert not leaked and r.status_code in (400, 403, 421) and head["status"] == "draft"


@pytest.mark.parametrize("host", ["127.0.0.1:47610", "localhost:47610"])
def test_loopback_host_header_is_accepted(svc, host):
    c = TestClient(create_app(svc, session=svc.local_session("alice")), base_url=f"http://{host}")
    assert c.get("/api/health").status_code == 200


# =========================================================================================
# CORS exactness
# =========================================================================================
def test_cors_preflight_foreign_origin_gets_no_grant(client, demo):
    r = client.options(f"/api/projects/{demo}/head", headers={
        "Origin": EVIL, "Access-Control-Request-Method": "PUT",
        "Access-Control-Request-Headers": "content-type"})
    assert "access-control-allow-origin" not in r.headers
    assert r.status_code == 400


@pytest.mark.parametrize("origin", ALLOWED_ORIGINS)
def test_cors_allowed_origin_is_echoed_exactly_without_credentials(client, origin):
    r = client.options("/api/settings", headers={
        "Origin": origin, "Access-Control-Request-Method": "PUT",
        "Access-Control-Request-Headers": "content-type"})
    assert r.status_code == 200
    assert r.headers["access-control-allow-origin"] == origin
    assert "access-control-allow-credentials" not in r.headers
    g = client.get("/api/health", headers={"Origin": origin})
    assert g.headers["access-control-allow-origin"] == origin


@pytest.mark.parametrize("origin", ["null", "http://127.0.0.1:47611.evil.example",
                                    "http://localhost:47612", "https://127.0.0.1:47611"])
def test_cors_lookalike_origins_get_no_grant(client, origin):
    r = client.get("/api/health", headers={"Origin": origin})
    assert "access-control-allow-origin" not in r.headers


def test_allowed_origins_are_exact_literals():
    assert ALLOWED_ORIGINS == ["http://127.0.0.1:47611", "http://localhost:47611"]


# =========================================================================================
# WebSocket origin
# =========================================================================================
@pytest.mark.parametrize("origin", [EVIL, "null", "http://localhost:47612",
                                    "http://attacker.example:47610"])
def test_ws_foreign_origin_is_closed_1008(client, origin):
    with pytest.raises(WebSocketDisconnect) as ei, client.websocket_connect(
        "/api/events", headers={"Origin": origin}
    ) as ws:
        ws.receive_json()
    assert ei.value.code == 1008


@pytest.mark.parametrize("origin", ALLOWED_ORIGINS)
def test_ws_allowed_origin_subscribes(client, origin):
    with client.websocket_connect("/api/events", headers={"Origin": origin}) as ws:
        assert ws.receive_json()["type"] == "subscribed"


# =========================================================================================
# Request size
# =========================================================================================
@pytest.mark.xfail(strict=True, reason="defect D4: no request body size limit")
def test_oversized_body_is_refused_with_413(client, demo):
    big = {"edits": [{"op": "replace", "path": "/name", "value": "x" * (12 * 1024**2)}]}
    r = client.post(f"/api/projects/{demo}/impact", content=json.dumps(big).encode(),
                    headers={"Content-Type": "application/json"})
    assert r.status_code == 413, r.status_code


# =========================================================================================
# Path traversal (project, revision, report, report file, experiment, export)
# =========================================================================================
@pytest.mark.parametrize("pid", ["..", "%2e%2e", "..%2f..%2fetc", "a..b", "A", "-x",
                                 "x" * 65, "%00", "demo%2f..%2f..%2f"])
def test_project_id_traversal_is_refused(client, demo, pid):
    status, _ = raw_get(client, f"/api/projects/{pid}/model")
    assert status in (404, 422), (pid, status)


@pytest.mark.parametrize("rev", ["..", "../../project", "%2e%2e%2fproject", "head/../x",
                                 "*", "0000000", "zzzzzzzz", "a" * 65])
def test_revision_traversal_and_glob_is_refused(client, demo, rev):
    status, _ = raw_get(client, f"/api/projects/{demo}/revisions/{rev}")
    assert status in (404, 422), (rev, status)
    r = client.get(f"/api/projects/{demo}/model", params={"revision": rev})
    assert r.status_code in (404, 422), (rev, r.status_code)


@pytest.fixture
def report(client, svc, demo):
    job = client.post(f"/api/projects/{demo}/reports", json={}).json()
    done = svc.wait_run(job["id"], 120)
    assert done["state"] == "completed", done
    return done["result"]["id"]


@pytest.mark.parametrize("name", ["../../project.json", "..%2f..%2fproject.json",
                                  "plots/../../../project.json", "plots/..%2f..%2fproject.json",
                                  "report.html/../../../project.json", "plots/x.svg/../../evidence.json",
                                  "/etc/passwd", "%2fetc%2fpasswd", "plots/../evidence.json"])
def test_report_file_traversal_is_refused(client, demo, report, name):
    status, body = raw_get(client, f"/api/projects/{demo}/reports/{report}/{name}")
    assert status in (404, 422), (name, status, body[:200])


@pytest.mark.parametrize("rid", ["..", "%2e%2e", ".hidden", "a/../b"])
def test_report_id_traversal_is_refused(client, demo, report, rid):
    status, _ = raw_get(client, f"/api/projects/{demo}/reports/{rid}/evidence.json")
    assert status in (404, 422), (rid, status)


@pytest.mark.parametrize("eid", ["..", "%2e%2e", "../../project", ".x"])
def test_experiment_id_traversal_is_refused(client, demo, eid):
    assert raw_get(client, f"/api/projects/{demo}/experiments/{eid}")[0] in (404, 422)
    assert raw_get(client, f"/api/projects/{demo}/experiments/{eid}/export")[0] in (404, 422)


def test_export_filename_header_is_safe(client, demo):
    r = client.get(f"/api/projects/{demo}/export/model")
    cd = r.headers["content-disposition"]
    assert "\r" not in cd and "\n" not in cd
    fname = cd.split("filename=", 1)[1].strip('"')
    assert "/" not in fname and "\\" not in fname and ".." not in fname


# =========================================================================================
# Error responses
# =========================================================================================
def test_errors_have_uniform_shape_and_no_traceback(client, demo):
    r = client.get(f"/api/projects/{demo}/revisions/ffffffff")
    assert r.status_code == 404
    body = r.json()
    assert set(body) == {"error"} and set(body["error"]) >= {"code", "message"}
    assert "Traceback" not in r.text


def test_session_endpoint_reports_human_and_never_a_secret(client):
    s = client.get("/api/session").json()
    assert s == {"user": "alice", "kind": "human"}
