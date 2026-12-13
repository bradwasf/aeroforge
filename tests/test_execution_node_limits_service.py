"""Per-node limits through the service (T19): settings, graph-definition limits (tighten
only), human-only override, run-time kill in a job (never a downgrade)."""

from __future__ import annotations

import json

import _execution_nodes as E
import pytest
import service_toy_plugins as TP
from api_client import api_client
from test_execution import GRAPH, MiB, _plugins

from aeroforge.server.app import create_app
from aeroforge.service import AeroForgeService, PermissionDeniedError
from aeroforge.service.errors import InvalidRequestError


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
    # (and only the setting that was changed is written)
    cfg = json.loads((svc.home / "config.json").read_text())
    assert cfg["execution"] == {"max_workers": 2}
    r = c.put("/api/settings", json={"execution": {"node_cpu_seconds": 0.25,
                                                   "node_memory_bytes": 128 * MiB}})
    assert r.status_code == 200
    assert c.get("/api/settings").json()["execution"]["node_cpu_seconds"] == 0.25
    cfg = json.loads((svc.home / "config.json").read_text())
    assert cfg["execution"]["node_memory_bytes"] == 128 * MiB
    r = c.put("/api/settings", json={"execution": {"node_cpu_seconds": None,
                                                   "node_memory_bytes": None}})
    assert r.json()["execution"]["node_cpu_seconds"] is None
    assert "node_cpu_seconds" not in json.loads((svc.home / "config.json").read_text())["execution"]


def _records(svc, project):
    return {r["node"]: r for r in svc.get_results(project)["results"]}


def _failure_warnings(svc, project, rec):
    """The engine's notes on a failed node (effective limits, lowered values) from the store."""
    return svc._open(project).results.get_failure(rec["key"])["warnings"]


def test_settings_node_limits_are_enforced_at_run_time_and_nothing_is_downgraded(svc, me,
                                                                                  project):
    svc.update_settings({"node_cpu_seconds": 0.25, "node_memory_bytes": 4096 * MiB}, by=me)
    g = {**GRAPH, "nodes": [{"name": "burn", "type": E.BurnCPU.type_id,
                             "settings": {"seconds": 60}}]}
    svc.set_graph_definition(project, g, by=me)
    job = svc.run_analyses(project, by=me, wait=True, timeout=120)
    assert job["state"] == "completed" and job["result"]["failed"] == ["burn"], job
    rec = _records(svc, project)["burn"]
    assert rec["error"]["type"] == "ResourceLimitExceeded"
    assert "CPU time limit of 0.250 s" in rec["error"]["message"]
    w = _failure_warnings(svc, project, rec)
    assert any("own process to enforce" in x and "cpu_seconds=0.25" in x
               and f"memory_bytes={4096 * MiB}" in x for x in w), w
    # the definition was not touched (no settings changed to make it fit)
    assert svc.get_graph_definition(project)["definition"]["nodes"][0]["settings"] == {
        "seconds": 60}
    with pytest.raises(PermissionDeniedError):
        svc.run_analyses(project, by=svc.agent(), override_budget=True)


def test_graph_limits_only_tighten_the_default_and_a_human_override_keeps_them(svc, me, project):
    svc.update_settings({"node_cpu_seconds": 0.25}, by=me)
    g = {**GRAPH, "nodes": [dict(n) for n in GRAPH["nodes"]]}
    g["nodes"][0]["limits"] = {"cpu_seconds": 30}   # above the 0.25 s default: lowered
    g["nodes"][1]["limits"] = {"cpu_seconds": 0.1}  # below it: tightens
    svc.set_graph_definition(project, g, by=me)
    job = svc.run_analyses(project, targets=["wing", "tail"], by=me, wait=True, timeout=120)
    assert job["state"] == "completed", job
    recs = _records(svc, project)
    w = recs["wing"]["warnings"]
    assert any("limit cpu_seconds=30.0 lowered to the default 0.25" in x for x in w), w
    assert any("own process to enforce" in x and "cpu_seconds=0.25" in x for x in w), w
    w = recs["tail"]["warnings"]
    assert not any("lowered to the default" in x for x in w), w
    assert any("own process to enforce" in x and "cpu_seconds=0.1" in x for x in w), w
    # a human override keeps the graph's 30 s (a new chord: the node runs again)
    svc.propose_change(project, [{"op": "replace", "path": CHORD0, "value": "1.7 m"}],
                       message="new chord", by=me)
    job = svc.run_analyses(project, targets=["wing"], by=me, override_budget=True,
                           wait=True, timeout=120)
    assert job["state"] == "completed" and job["params"]["override_budget"] is True
    assert job["result"]["executed"] == ["wing"], job
    rec = _records(svc, project)["wing"]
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
    res = gw.call("run_analyses", {"project": project, "wait_s": 120})
    assert res["state"] == "completed", res
    rec = {r["node"]: r for r in svc.get_results(project)["results"]}["burn"]
    w = _failure_warnings(svc, project, rec)
    assert any("limit cpu_seconds=1000000000.0 lowered to the default 0.5" in x for x in w), w
    assert any(f"limit memory_bytes={2**50} lowered to the default {4096 * MiB}" in x
               for x in w), w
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


# --- node wall-clock timeout (issue #90: tighten-only rule for timeout_s) -------------------
CHORD0 = "/geometry/wings/main_wing/sections/0/chord"


def _burn_graph(seconds: float, timeout_s: float | None) -> dict:
    # a CPU limit far above the burn runs the node in its own process: killed at the timeout
    node = {"name": "burn", "type": E.BurnCPU.type_id, "settings": {"seconds": seconds},
            "limits": {"cpu_seconds": 500}}
    if timeout_s is not None:
        node["timeout_s"] = timeout_s
    return {**GRAPH, "nodes": [node]}


def test_node_timeout_setting_default_validation_and_storage(svc, me):
    from aeroforge.service.settings import DEFAULT_NODE_TIMEOUT_S

    assert DEFAULT_NODE_TIMEOUT_S == 3600.0
    assert svc.get_settings()["execution"]["node_timeout_s"] == DEFAULT_NODE_TIMEOUT_S
    for bad in (float("inf"), float("nan"), 0, -5, "inf"):
        with pytest.raises(InvalidRequestError):
            svc.update_settings({"node_timeout_s": bad}, by=me)
    with pytest.raises(PermissionDeniedError):
        svc.update_settings({"node_timeout_s": 1e9}, by=svc.agent())
    svc.update_settings({"max_workers": 2}, by=me)
    # left out of config.json at its default; an explicit null (no ceiling) is kept
    assert "node_timeout_s" not in json.loads((svc.home / "config.json").read_text())["execution"]
    svc.update_settings({"node_timeout_s": None}, by=me)
    assert json.loads((svc.home / "config.json").read_text())["execution"]["node_timeout_s"] is None
    assert AeroForgeService(svc.home, plugins=_plugins()).settings.node_timeout_s is None
    svc.update_settings({"node_timeout_s": 12.5}, by=me)
    assert AeroForgeService(svc.home, plugins=_plugins()).settings.node_timeout_s == 12.5
    c = api_client(create_app(svc, session=me))
    for bad in (0, -1, "inf", "NaN"):
        assert c.put("/api/settings", json={"execution": {"node_timeout_s": bad}}).status_code == 422
    assert c.get("/api/settings").json()["execution"]["node_timeout_s"] == 12.5


def test_an_agent_cannot_set_a_non_finite_node_timeout(svc, me, project):
    from aeroforge.service.tools import AgentGateway, AgentPermissions

    gw = AgentGateway(svc, permissions=AgentPermissions(tier="agent"))
    for bad in ("inf", "Infinity", "nan", float("inf")):
        with pytest.raises(InvalidRequestError):
            gw.call("set_graph", {"project": project, "definition": _burn_graph(0.1, bad)})
        with pytest.raises(InvalidRequestError):
            gw.call("add_analysis_node", {"project": project, "name": "x", "type": E.BurnCPU.type_id,
                                 "timeout_s": bad})
        with pytest.raises(InvalidRequestError):
            gw.call("set_node_parameters", {"project": project, "name": "wing",
                                        "timeout_s": bad})
        with pytest.raises(InvalidRequestError):
            svc.set_graph_definition(project, _burn_graph(0.1, bad), by=me)


def test_an_agent_cannot_raise_a_node_timeout_through_the_graph(svc, me, project):
    from aeroforge.service.tools import AgentGateway, AgentPermissions

    svc.update_settings({"node_timeout_s": 0.5}, by=me)
    gw = AgentGateway(svc, permissions=AgentPermissions(tier="agent"))
    gw.call("set_graph", {"project": project, "definition": _burn_graph(60, 1e9)})
    res = gw.call("run_analyses", {"project": project, "wait_s": 120})
    assert res["state"] == "completed", res
    rec = {r["node"]: r for r in svc.get_results(project)["results"]}["burn"]
    assert rec["state"] == "failed" and rec["error"]["type"] == "TimeoutError"
    assert "timeout of 0.5 s" in rec["error"]["message"]
    w = _failure_warnings(svc, project, rec)
    assert any("timeout_s=1000000000.0 lowered to the default 0.5" in x for x in w), w
    # a graph value below the ceiling tightens it; a node without one gets the ceiling
    for own, effective in ((0.25, 0.25), (None, 0.5)):
        svc.set_graph_definition(project, _burn_graph(60, own), by=me)
        job = svc.run_analyses(project, by=me, wait=True, timeout=120)
        assert job["result"]["failed"] == ["burn"], job
        rec = {r["node"]: r for r in svc.get_results(project)["results"]}["burn"]
        assert rec["error"]["type"] == "TimeoutError"
        assert f"timeout of {effective} s" in rec["error"]["message"], rec["error"]
        assert not any("lowered to the default" in x
                       for x in _failure_warnings(svc, project, rec))


def test_a_human_override_keeps_a_graph_timeout_above_the_default(svc, me, project):
    svc.update_settings({"node_timeout_s": 0.5}, by=me)
    svc.set_graph_definition(project, _burn_graph(1.0, 120), by=me)
    job = svc.run_analyses(project, by=me, override_budget=True, wait=True, timeout=120)
    assert job["state"] == "completed" and job["result"]["executed"] == ["burn"], job


def test_experiment_cases_follow_the_node_timeout_rule(svc, me, project):
    # experiments run each case with the same ceiling; only a human override lifts it
    svc.update_settings({"node_timeout_s": 0.5}, by=me)
    svc.set_graph_definition(project, _burn_graph(1.0, 120), by=me)
    d = {"name": "t", "mode": "random", "seed": 1, "samples": 1, "outputs": ["burn.cpu_s"],
         "parameters": [{"path": CHORD0, "distribution": {"kind": "normal", "mean": "1.6 m",
                                                          "std": "0.01 m"}}]}
    e = svc.define_experiment(project, d, by=me)["id"]
    job = svc.run_experiment(project, e, by=me, wait=True, timeout=120)
    assert job["state"] == "completed", job
    row = svc.get_experiment(project, e)["results"]["rows"][0]
    assert row["outputs"]["burn.cpu_s"]["value"] is None
    assert row["outputs"]["burn.cpu_s"]["state"] == "failed"
    job = svc.run_experiment(project, e, by=me, wait=True, timeout=120, override_budget=True)
    assert job["state"] == "completed", job
    row = svc.get_experiment(project, e)["results"]["rows"][0]
    assert row["outputs"]["burn.cpu_s"]["value"] is not None, row
