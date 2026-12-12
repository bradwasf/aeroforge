"""Per-node limits through the service (T19): settings, graph-definition limits, pre-run
refusal per node (never a downgrade), human-only override, run-time kill in a job."""

from __future__ import annotations

import json

import _execution_nodes as E
import pytest
import service_toy_plugins as TP
from api_client import api_client
from test_execution import GRAPH, TEST_CPU_S, TEST_PEAK_B, MiB, _plugins

from aeroforge.server.app import create_app
from aeroforge.service import AeroForgeService, PermissionDeniedError
from aeroforge.service.errors import InvalidRequestError, OverBudgetError


@pytest.fixture
def svc(tmp_path):
    p = _plugins()
    p.node_types.register(E.BurnCPU)
    return AeroForgeService(tmp_path / "home", plugins=p)


@pytest.fixture
def me(svc):
    return svc.local_session("alice")


@pytest.fixture
def project(svc, me):
    pid = svc.create_project("Limits", model=TP.model_dict(), by=me)["id"]
    svc.set_graph_definition(pid, GRAPH, by=me)
    return pid


def test_settings_validate_node_limits(svc, me):
    for bad in ({"node_cpu_seconds": 0}, {"node_cpu_seconds": -1},
                {"node_memory_bytes": 1024}):
        with pytest.raises(InvalidRequestError):
            svc.update_settings(bad, by=me)
    s = svc.update_settings({"node_cpu_seconds": 2.5, "node_memory_bytes": 512 * MiB}, by=me)
    assert s["execution"]["node_cpu_seconds"] == 2.5
    with pytest.raises(PermissionDeniedError):
        svc.update_settings({"node_cpu_seconds": 99}, by=svc.agent())


def test_node_limits_over_http_and_unset_limits_are_not_written(svc, me, project):
    c = api_client(create_app(svc, session=me))
    for bad in ({"node_cpu_seconds": 0}, {"node_memory_bytes": 1024}):
        assert c.put("/api/settings", json={"execution": bad}).status_code == 422
    r = c.put("/api/settings", json={"execution": {"max_workers": 2}})
    assert r.status_code == 200
    ex = r.json()["execution"]
    assert ex["node_cpu_seconds"] is None and ex["node_memory_bytes"] is None
    # unset limits are left out of config.json: the file is as it was before they existed
    cfg = json.loads((svc.home / "config.json").read_text())
    assert cfg["execution"] == {"max_workers": 2, "memory_budget_bytes": None}
    r = c.put("/api/settings", json={"execution": {"node_cpu_seconds": 0.25,
                                                   "node_memory_bytes": 128 * MiB}})
    assert r.status_code == 200
    assert c.get("/api/settings").json()["execution"]["node_cpu_seconds"] == 0.25
    cfg = json.loads((svc.home / "config.json").read_text())
    assert cfg["execution"]["node_memory_bytes"] == 128 * MiB
    est = c.post(f"/api/projects/{project}/estimate", json={}).json()
    by = {n["node"]: n for n in est["nodes"]}
    assert by["costed"]["limits"] == {"cpu_seconds": 0.25, "memory_bytes": 128 * MiB}
    assert {(o["node"], o["kind"], o["unit"]) for o in est["totals"]["nodes_over_limit"]} == {
        (n, k, u) for n in ("costed", "costed2") for k, u in (("cpu_time", "s"), ("memory", "B"))}
    assert est["totals"]["budget_status"] == "exceeds"
    r = c.post(f"/api/projects/{project}/runs", json={})
    assert r.status_code == 409 and r.json()["error"]["code"] == "over_budget"
    r = c.put("/api/settings", json={"execution": {"node_cpu_seconds": None,
                                                   "node_memory_bytes": None}})
    assert r.json()["execution"]["node_cpu_seconds"] is None
    assert "node_cpu_seconds" not in json.loads((svc.home / "config.json").read_text())["execution"]


def test_node_estimate_over_its_limit_is_refused_and_nothing_is_downgraded(svc, me, project):
    svc.update_settings({"node_cpu_seconds": 0.25, "node_memory_bytes": 128 * MiB}, by=me)
    est = svc.estimate_run(project, targets=["costed"])
    t = est["totals"]
    assert t["budget_status"] == "exceeds"
    assert {(o["node"], o["kind"]) for o in t["nodes_over_limit"]} == {
        ("costed", "cpu_time"), ("costed", "memory")}
    by = {n["node"]: n for n in est["nodes"]}
    assert by["costed"]["limits"] == {"cpu_seconds": 0.25, "memory_bytes": 128 * MiB}
    with pytest.raises(OverBudgetError) as ei:
        svc.run_analyses(project, targets=["costed"], by=me)
    msg = ei.value.message
    assert f"node 'costed': estimated CPU time {TEST_CPU_S:g} s exceeds its limit 0.25 s" in msg
    assert f"estimated peak memory {TEST_PEAK_B:g} B" in msg
    # the definition was not touched (no settings changed to make it fit)
    assert svc.get_graph_definition(project)["definition"]["nodes"][0]["settings"] == {
        "wing": "main_wing"}
    with pytest.raises(PermissionDeniedError):
        svc.run_analyses(project, targets=["costed"], by=svc.agent(), override_budget=True)


def test_graph_limits_only_tighten_the_default_and_a_human_override_keeps_them(svc, me, project):
    svc.update_settings({"node_cpu_seconds": 0.25}, by=me)
    g = {**GRAPH, "nodes": [dict(n) for n in GRAPH["nodes"]]}
    g["nodes"][0]["limits"] = {"cpu_seconds": 30}   # above the 0.25 s default: lowered
    g["nodes"][1]["limits"] = {"cpu_seconds": 0.1}  # below it: tightens
    svc.set_graph_definition(project, g, by=me)
    est = svc.estimate_run(project)
    by = {n["node"]: n for n in est["nodes"]}
    assert by["costed"]["limits"]["cpu_seconds"] == 0.25
    assert by["costed"]["limits_above_default"] == {"cpu_seconds": 30}
    assert by["costed2"]["limits"]["cpu_seconds"] == 0.1
    assert "limits_above_default" not in by["costed2"]
    assert {o["node"] for o in est["totals"]["nodes_over_limit"]} == {"costed", "costed2"}
    with pytest.raises(OverBudgetError):
        svc.run_analyses(project, targets=["costed"], by=me)
    # a human override keeps the graph's 30 s (the toy node needs far less CPU than its
    # fake estimate: it completes within the limit)
    job = svc.run_analyses(project, targets=["costed"], by=me, override_budget=True,
                           wait=True, timeout=120)
    assert job["state"] == "completed" and job["params"]["budget_overridden"] is True
    assert job["result"]["executed"] == ["costed"]
    rec = {r["node"]: r for r in svc.get_results(project)["results"]}["costed"]
    assert not any("lowered to the default" in w for w in rec["warnings"])
    assert any("own process to enforce" in w and "cpu_seconds=30" in w for w in rec["warnings"])


def test_an_agent_cannot_raise_a_node_limit_through_the_graph(svc, me, project):
    # review B1: the settings' node limits are human-only; graph.json is agent-writable.
    # An agent writing huge graph limits must not lift the human's 0.5 s default
    from aeroforge.service.tools import AgentGateway, AgentPermissions

    svc.update_settings({"node_cpu_seconds": 0.5, "node_memory_bytes": 4096 * MiB}, by=me)
    g = {**GRAPH, "nodes": [{"name": "burn", "type": E.BurnCPU.type_id,
                             "settings": {"seconds": 2}}]}
    svc.set_graph_definition(project, g, by=me)
    gw = AgentGateway(svc, permissions=AgentPermissions(tier="agent"))
    g2 = {**g, "nodes": [{**g["nodes"][0], "limits": {"cpu_seconds": 1e9,
                                                       "memory_bytes": 2**50}}]}
    gw.call("set_graph", {"project": project, "definition": g2})
    assert svc.get_graph_definition(project)["definition"]["nodes"][0]["limits"] == {
        "cpu_seconds": 1e9, "memory_bytes": 2**50}
    est = svc.estimate_run(project)
    assert est["nodes"][0]["limits"] == {"cpu_seconds": 0.5, "memory_bytes": 4096 * MiB}
    assert est["nodes"][0]["limits_above_default"] == {"cpu_seconds": 1e9,
                                                        "memory_bytes": 2**50}
    res = gw.call("run_analyses", {"project": project, "wait_s": 120})
    assert res["state"] == "completed", res
    rec = {r["node"]: r for r in svc.get_results(project)["results"]}["burn"]
    assert rec["state"] == "failed"
    assert rec["error"]["type"] == "ResourceLimitExceeded"
    assert "CPU time limit of 0.500 s" in rec["error"]["message"]
    # and the agent cannot ask for the human override
    with pytest.raises(PermissionDeniedError):
        svc.run_analyses(project, by=svc.agent(), override_budget=True)


def test_graph_memory_limit_has_the_settings_floor(svc, me, project):
    # review F6: the same 64 MiB floor as node_memory_bytes in the settings
    g = {**GRAPH, "nodes": [{"name": "burn", "type": E.BurnCPU.type_id,
                             "settings": {"seconds": 0.1},
                             "limits": {"memory_bytes": 64 * MiB - 1}}]}
    with pytest.raises(InvalidRequestError):
        svc.set_graph_definition(project, g, by=me)
    g["nodes"][0]["limits"]["memory_bytes"] = 64 * MiB
    svc.set_graph_definition(project, g, by=me)


def test_run_time_limit_fails_the_node_with_a_typed_error(svc, me, project):
    g = {**GRAPH, "nodes": [{"name": "burn", "type": E.BurnCPU.type_id,
                             "settings": {"seconds": 60}, "limits": {"cpu_seconds": 0.5}}]}
    svc.set_graph_definition(project, g, by=me)
    job = svc.run_analyses(project, by=me, wait=True, timeout=120)
    assert job["state"] == "completed" and job["result"]["failed"] == ["burn"]
    res = {r["node"]: r for r in svc.get_results(project)["results"]}
    rec = res["burn"]
    assert rec["state"] == "failed"
    err = rec["error"]
    assert err["type"] == "ResourceLimitExceeded" and "CPU time limit" in err["message"]
