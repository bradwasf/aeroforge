"""HTTP API via FastAPI's TestClient, including the WebSocket event stream."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import service_toy_plugins as TP
from api_client import api_client

from aeroforge.server.app import ALLOWED_ORIGINS, create_app
from aeroforge.server.openapi import render
from aeroforge.service import AeroForgeService

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def svc(tmp_path):
    return AeroForgeService(tmp_path / "home", plugins=TP.plugins())


@pytest.fixture
def client(svc):
    return api_client(create_app(svc, session=svc.local_session("alice")))


@pytest.fixture
def demo(client):
    r = client.post("/api/projects", json={"name": "Demo", "model": TP.model_dict(),
                                           "template": "toy-fixed-wing"})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def wait_run(client, run_id):
    import time

    for _ in range(600):
        r = client.get(f"/api/runs/{run_id}").json()
        if r["state"] != "running":
            return r
        time.sleep(0.05)
    raise AssertionError("run did not finish")


def test_openapi_schema_is_current():
    committed = (ROOT / "schemas" / "openapi.json").read_text(encoding="utf-8")
    assert render() == committed, "run: uv run python -m aeroforge.server.openapi"


def test_health_and_meta(client):
    h = client.get("/api/health").json()
    assert h["status"] == "ok" and h["node_types"] == len(TP.NODE_TYPES)
    assert client.get("/api/session").json() == {"user": "alice", "kind": "human"}
    assert {t["type_id"] for t in client.get("/api/node-types").json()} >= {"test.planform"}
    solvers = client.get("/api/solvers").json()
    assert h["solvers"] == len(solvers)
    assert solvers[0]["id"] == "toy-solver" and solvers[0]["available"]


def test_project_model_change_approve_flow(client, demo):
    assert [p["id"] for p in client.get("/api/projects").json()] == [demo]
    m = client.get(f"/api/projects/{demo}/model").json()
    assert m["units"]["/mass/items/pilot/mass"] == "kg"
    r = client.post(f"/api/projects/{demo}/changes", json={
        "edits": [{"op": "replace", "path": "/mass/items/pilot/mass", "value": "180 lb"}],
        "message": "pilot"})
    assert r.status_code == 201, r.text
    rev = r.json()["revision"]
    assert rev["author"] == "alice" and rev["author_kind"] == "human" and rev["is_head"]
    assert set(r.json()["impacted_nodes"]) == {"mass", "loading"}
    # identity comes from the server session, not the request body
    r = client.post(f"/api/projects/{demo}/changes", json={
        "edits": [{"op": "replace", "path": "/mass/items/pilot/mass", "value": "81 kg"}],
        "message": "x", "author": "mallory"})
    assert r.status_code == 422
    r = client.post(f"/api/projects/{demo}/revisions/{rev['id']}/approve", json={"note": "ok"})
    assert r.status_code == 200 and r.json()["status"] == "approved"
    assert r.json()["approval"]["approved_by"] == "alice"
    h = client.get(f"/api/projects/{demo}/history").json()
    assert len(h) == 2 and h[0]["id"] == rev["id"]
    cmp = client.get(f"/api/projects/{demo}/compare", params={"a": h[1]["id"], "b": h[0]["id"]}).json()
    assert cmp["changes"][0]["unit"] == "kg"


def test_errors_are_structured(client, demo):
    r = client.get("/api/projects/nope")
    assert r.status_code == 404 and r.json()["error"]["code"] == "not_found"
    r = client.post(f"/api/projects/{demo}/changes", json={
        "edits": [{"op": "replace", "path": "/geometry/wings/main_wing/sections/0/chord", "value": "2 kg"}],
        "message": "bad unit"})
    assert r.status_code == 422 and r.json()["error"]["details"]
    r = client.post("/api/projects", json={"name": "x", "id": "../../evil"})
    assert r.status_code == 422
    for path in ("/api/projects/..%2F..%2Fetc/model", f"/api/projects/{demo}/reports/..%2F..%2F/report.html"):
        assert client.get(path).status_code in (404, 422)


def test_run_results_compliance_and_events(client, demo):
    with client.websocket_connect(f"/api/events?project={demo}") as ws:
        first = ws.receive_json()
        while first["type"] != "subscribed":
            first = ws.receive_json()
        r = client.post(f"/api/projects/{demo}/runs", json={})
        assert r.status_code == 202
        run_id = r.json()["id"]
        seen = []
        while True:
            ev = ws.receive_json()
            assert ev["project"] == demo
            seen.append(ev)
            if ev["type"] in ("run.completed", "run.failed", "run.cancelled"):
                break
    kinds = [e["type"] for e in seen if e["run_id"] == run_id]
    assert kinds[0] == "run.started" and kinds[-1] == "run.completed"
    assert kinds.count("graph.finished") == 5
    fin = [e for e in seen if e["type"] == "graph.finished"]
    assert fin[-1]["data"]["total"] == 5
    assert wait_run(client, run_id)["result"]["ok"]
    res = client.get(f"/api/projects/{demo}/results", params={"nodes": ["acc"]}).json()
    (acc,) = res["results"]
    q = acc["quantities"][0]
    assert q["unit"] == "m^2" and q["provenance"] == "analytical"
    assert q["model_uncertainty"] == TP.TEST_AREA_UNCERTAINTY and q["uncertainty_status"] == "quantified"
    comp = client.get(f"/api/projects/{demo}/compliance").json()
    assert {r["id"]: r["status"] for r in comp["requirements"]} == {"REQ-CRUISE": "met", "REQ-RANGE": "met"}
    st = client.get(f"/api/projects/{demo}/graph/status").json()
    assert st["counts"] == {"fresh": 5}
    assert {"from": "planform", "to": "loading", "role": "planform"} in st["edges"]


def test_events_replay_since(client, demo):
    with client.websocket_connect(f"/api/events?since=0&project={demo}") as ws:
        ev = ws.receive_json()
    assert ev["type"] == "project.created" and ev["project"] == demo


def test_websocket_rejects_foreign_origin(client):
    from starlette.websockets import WebSocketDisconnect

    with pytest.raises(WebSocketDisconnect), client.websocket_connect(
        "/api/events", headers={"origin": "http://evil.example"}
    ) as ws:
        ws.receive_json()


def test_cors_only_for_ide_origin(client):
    pre = {"Access-Control-Request-Method": "GET"}
    for origin in ALLOWED_ORIGINS:
        r = client.options("/api/health", headers={"Origin": origin, **pre})
        assert r.status_code == 200 and r.headers["access-control-allow-origin"] == origin
    r = client.options("/api/health", headers={"Origin": "http://localhost:3000", **pre})
    assert "access-control-allow-origin" not in r.headers
    r = client.get("/api/health", headers={"Origin": "http://evil.example"})
    assert "access-control-allow-origin" not in r.headers


def test_cancel_run(client, svc, demo):
    import graph_toy_nodes as T

    T.CooperativeSlowNode.started.clear()
    r = client.put(f"/api/projects/{demo}/graph", json={"nodes": [{"name": "slow", "type": "test.slow"}]})
    assert r.status_code == 200
    run_id = client.post(f"/api/projects/{demo}/runs", json={}).json()["id"]
    assert T.CooperativeSlowNode.started.wait(10)
    assert client.post(f"/api/runs/{run_id}/cancel").status_code == 200
    assert wait_run(client, run_id)["state"] == "cancelled"


def test_reports_experiments_exports(client, demo):
    wait_run(client, client.post(f"/api/projects/{demo}/runs", json={}).json()["id"])
    r = client.post(f"/api/projects/{demo}/reports", json={})
    assert r.status_code == 202 and r.json()["kind"] == "report"  # background job
    job = wait_run(client, r.json()["id"])
    assert job["state"] == "completed", job
    rid = job["result"]["id"]
    html = client.get(f"/api/projects/{demo}/reports/{rid}/report.html")
    assert html.status_code == 200 and html.headers["content-type"].startswith("text/html")
    ev = client.get(f"/api/projects/{demo}/reports/{rid}/evidence.json").json()
    assert ev["schema"] == "aeroforge.evidence/1"
    e = client.post(f"/api/projects/{demo}/experiments", json={
        "name": "sweep", "outputs": ["planform.area"],
        "parameters": [{"path": "/geometry/wings/main_wing/sections/0/chord", "values": ["1.5 m", "1.7 m"]}]})
    assert e.status_code == 201, e.text
    eid = e.json()["id"]
    j = client.post(f"/api/projects/{demo}/experiments/{eid}/runs")
    assert wait_run(client, j.json()["id"])["state"] == "completed"
    csv = client.get(f"/api/projects/{demo}/experiments/{eid}/export", params={"format": "csv"})
    assert csv.status_code == 200 and len(csv.text.strip().splitlines()) == 3
    model = client.get(f"/api/projects/{demo}/export/model")
    assert json.loads(model.content)["schema_version"] == 1
    assert "attachment" in model.headers["content-disposition"]


def test_assistant_is_always_present_and_quiet_without_agents(client):
    """Always-present assistant: no enable switch; with no agent CLI found the status says so in one
    line and a chat ends with ``no_provider`` (no 503, nothing else breaks)."""
    st = client.get("/api/assistant").json()
    assert "enabled" not in st and st["available"] is False and st["provider"] is None
    assert st["message"].startswith("No AI agent found")
    r = client.post("/api/assistant/chat", json={"message": "hi"})
    assert r.status_code == 200
    ev = [json.loads(x) for x in r.text.splitlines() if x.strip()]
    assert [e["type"] for e in ev] == ["error", "done"] and ev[0]["reason"] == "no_provider"
