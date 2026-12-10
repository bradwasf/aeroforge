"""``/api/activity``: running jobs and unsaved client work for desktop update deferral (T21, U6).

Acceptance criteria (docs/design/desktop-updater.md §6.1 U6): running jobs of every kind are
listed; dirty client reports expire after the TTL and can be cleared; the endpoints keep the
service's security model (token 401, Host 421, Origin 403); agents cannot report state.
"""

from __future__ import annotations

import threading

import pytest
import service_toy_plugins as TP
from api_client import BASE_URL, api_client
from fastapi.testclient import TestClient

from aeroforge.server.app import create_app
from aeroforge.service import AeroForgeService
from aeroforge.service.activity import ActivityRegistry
from aeroforge.service.errors import InvalidRequestError, PermissionDeniedError

CID = "tab-0123456789"


@pytest.fixture
def svc(tmp_path):
    return AeroForgeService(tmp_path / "home", plugins=TP.plugins())


@pytest.fixture
def app(svc):
    return create_app(svc, session=svc.local_session("alice"))


@pytest.fixture
def client(app):
    return api_client(app)


def _blocking_job(svc: AeroForgeService, kind: str) -> threading.Event:
    release = threading.Event()

    def fn(job, emit):
        release.wait(30)
        return {}

    svc.jobs.start(kind, "demo", "alice", {}, fn)
    return release


def test_idle_service_is_not_busy(client):
    body = client.get("/api/activity").json()
    assert body == {"busy": False, "active_jobs": [], "dirty": False, "dirty_clients": [],
                    "client_ttl_s": 120.0}


@pytest.mark.parametrize("kind", ["run", "experiment", "report"])
def test_running_jobs_of_every_kind_make_it_busy(client, svc, kind):
    release = _blocking_job(svc, kind)
    try:
        body = client.get("/api/activity").json()
        assert body["busy"] is True and body["dirty"] is False
        assert [j["kind"] for j in body["active_jobs"]] == [kind]
    finally:
        release.set()
    svc.jobs.wait(svc.jobs.list()[0].id, 10)
    assert client.get("/api/activity").json()["busy"] is False


def test_dirty_client_report_set_and_clear(client):
    r = client.put(f"/api/activity/clients/{CID}", json={"dirty": True, "detail": "2 staged edits"})
    assert r.status_code == 200 and r.json() == {"client_id": CID, "dirty": True, "ttl_s": 120.0}
    body = client.get("/api/activity").json()
    assert body["busy"] and body["dirty"]
    assert body["dirty_clients"][0]["client_id"] == CID
    assert body["dirty_clients"][0]["detail"] == "2 staged edits"
    client.put(f"/api/activity/clients/{CID}", json={"dirty": False})
    assert client.get("/api/activity").json()["busy"] is False


def test_client_reports_expire():
    now = [1000.0]
    reg = ActivityRegistry(clock=lambda: now[0], ttl_s=120)
    reg.report(CID, True, "x")
    now[0] += 119.9
    assert reg.snapshot([])["dirty"] is True
    now[0] += 0.2
    assert reg.snapshot([])["dirty"] is False


def test_bad_client_ids_and_bodies_are_rejected(client):
    assert client.put("/api/activity/clients/short", json={"dirty": True}).status_code == 422
    assert client.put(f"/api/activity/clients/{CID}", json={"dirty": True, "x": 1}).status_code == 422
    assert client.put(f"/api/activity/clients/{CID}",
                      json={"dirty": True, "detail": "x" * 201}).status_code == 422
    with pytest.raises(InvalidRequestError):
        ActivityRegistry().report("bad id!", True)


def test_registry_is_bounded():
    reg = ActivityRegistry()
    for i in range(64):
        reg.report(f"client-{i:04d}", True)
    with pytest.raises(InvalidRequestError, match="too many"):
        reg.report("client-9999", True)


def test_security_model_applies(app):
    raw = TestClient(app, base_url=BASE_URL)
    assert raw.get("/api/activity").status_code == 401
    assert raw.put(f"/api/activity/clients/{CID}", json={"dirty": True}).status_code == 401
    authed = api_client(app)
    assert authed.get("/api/activity", headers={"Host": "evil.example:47610"}).status_code == 421
    assert authed.get("/api/activity", headers={"Origin": "http://evil.example"}).status_code == 403
    assert authed.get("/api/activity", headers={"Origin": "http://127.0.0.1:47611"}).status_code == 200


def test_agents_cannot_report_client_state(svc):
    with pytest.raises(PermissionDeniedError):
        svc.report_client_state(CID, True, by=svc.agent("assistant"))  # type: ignore[arg-type]
    from aeroforge.service.tools import tool_catalog

    names = {t.name for t in tool_catalog()}
    assert not any("activity" in n for n in names)
