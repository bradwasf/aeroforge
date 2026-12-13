"""Execution controls: settings (workers, memory budget), the memory budget enforced at run
time, background report jobs with cancellation, and the base install (no optional extras)."""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
import threading
from pathlib import Path

import graph_toy_nodes as T
import pytest
import service_toy_plugins as TP
from api_client import api_client

from aeroforge.server.app import create_app
from aeroforge.service import (
    AeroForgeService,
    PermissionDeniedError,
    StaticSolver,
    StaticSolverCatalog,
)
from aeroforge.service.errors import InvalidRequestError
from aeroforge.service.identity import agent_scope
from aeroforge.service.runs import JobCancelled
from aeroforge.service.settings import DEFAULT_NODE_TIMEOUT_S, ExecutionSettings, hardware
from aeroforge.service.tools import AgentGateway, AgentPermissions

ROOT = Path(__file__).resolve().parents[1]
MiB = 1024**2


def _plugins():
    p = TP.plugins()
    p.node_types.register(T.SolverNode)  # already registered: same class is accepted
    p.solvers = StaticSolverCatalog([
        StaticSolver("toy-solver", "1.2.3", ("test.capability",), adapter=lambda: 0.5),
    ])
    return p


GRAPH = {
    "format": "aeroforge-graph", "format_version": 1, "base_seed": 0,
    "nodes": [
        {"name": "wing", "type": "test.planform", "settings": {"wing": "main_wing"}},
        {"name": "tail", "type": "test.planform", "settings": {"wing": "htail"}},
        {"name": "plain", "type": "test.planform", "settings": {"wing": "main_wing"}},
        {"name": "solver", "type": "test.solver_backed"},
    ],
}


@pytest.fixture
def svc(tmp_path):
    return AeroForgeService(tmp_path / "home", plugins=_plugins())


@pytest.fixture
def me(svc):
    return svc.local_session("alice")


@pytest.fixture
def project(svc, me):
    pid = svc.create_project("Exec", model=TP.model_dict(), by=me)["id"]
    svc.set_graph_definition(pid, GRAPH, by=me)
    return pid


# --- settings -----------------------------------------------------------------------------
def test_settings_defaults_persist_and_hardware(svc, me, tmp_path):
    s = svc.get_settings()
    assert s["execution"]["memory_budget_bytes"] is None
    assert 1 <= s["execution"]["max_workers"] <= max(1, os.cpu_count() or 1)
    hw = s["hardware"]
    assert hw["cpu_count"] is None or hw["cpu_count"] >= 1
    assert (hw["total_memory_bytes"] is None) == ("unavailable" in hw["total_memory_source"]
                                                  or "failed" in hw["total_memory_source"]
                                                  or "does not expose" in hw["total_memory_source"])
    out = svc.update_settings({"max_workers": 3, "memory_budget_bytes": 512 * MiB}, by=me)
    assert out["execution"] == {"max_workers": 3, "memory_budget_bytes": 512 * MiB,
                                "node_timeout_s": DEFAULT_NODE_TIMEOUT_S}
    assert svc.max_workers == 3
    again = AeroForgeService(tmp_path / "home", plugins=_plugins())  # persisted
    assert again.settings == ExecutionSettings(max_workers=3, memory_budget_bytes=512 * MiB)
    # explicit constructor argument overrides for this process only
    assert AeroForgeService(tmp_path / "home", plugins=_plugins(), max_workers=1).max_workers == 1
    assert again.settings.max_workers == 3
    with pytest.raises(InvalidRequestError):
        svc.update_settings({"max_workers": 0}, by=me)
    with pytest.raises(InvalidRequestError):
        svc.update_settings({"memory_budget_bytes": 10}, by=me)


def test_hardware_matches_os():
    hw = hardware()
    n = getattr(os, "process_cpu_count", os.cpu_count)()
    assert hw["cpu_count"] == n


def test_agents_cannot_change_settings(svc, me):
    with pytest.raises(PermissionDeniedError):
        svc.update_settings({"max_workers": 2}, by=svc.agent())
    with agent_scope(), pytest.raises(PermissionDeniedError):
        svc.update_settings({"max_workers": 2}, by=me)
    names = {t.name for t in AgentGateway(svc, permissions=AgentPermissions(tier="execute")).tools()}
    assert not any("setting" in n for n in names)


# --- memory budget: a hard limit while the run executes ----------------------------------------
def _records(svc, project):
    return {r["node"]: r for r in svc.get_results(project)["results"]}


def test_memory_budget_caps_every_node_at_run_time(svc, me, project):
    # 2 GiB over 2 workers: every node is capped at 1 GiB and runs in its own process, so
    # the nodes that run together never hold more than the budget
    svc.update_settings({"max_workers": 2, "memory_budget_bytes": 2048 * MiB}, by=me)
    job = svc.run_analyses(project, targets=["wing"], by=me, wait=True, timeout=120)
    assert job["state"] == "completed" and job["result"]["executed"] == ["wing"], job
    assert job["params"]["memory_budget_bytes"] == 2048 * MiB
    assert job["params"]["max_workers"] == 2 and job["params"]["override_budget"] is False
    w = _records(svc, project)["wing"]["warnings"]
    assert any(f"memory_bytes capped at {1024 * MiB}" in x and "max_workers 2" in x for x in w), w
    assert any("own process to enforce" in x and f"memory_bytes={1024 * MiB}" in x for x in w), w


def test_a_run_picks_up_the_memory_budget_saved_in_settings(svc, me, project):
    # the Settings screen saves by key over HTTP; the next run starts under that budget,
    # with no restart, and clearing it ("No limit") takes effect the same way
    client = api_client(create_app(svc, session=me))
    r = client.put("/api/settings", json={"changes": {"execution.max_workers": 2,
                                                      "execution.memory_budget_bytes": 2048 * MiB}})
    assert r.status_code == 200, r.text
    assert r.json()["values"]["execution.memory_budget_bytes"] == 2048 * MiB
    job = svc.run_analyses(project, targets=["wing"], by=me, wait=True, timeout=120)
    assert job["state"] == "completed", job
    assert job["params"]["memory_budget_bytes"] == 2048 * MiB
    w = _records(svc, project)["wing"]["warnings"]
    assert any(f"memory_bytes capped at {1024 * MiB}" in x for x in w), w
    p = svc._open(project)
    eng = svc._engine(p, svc._graph(p))
    assert eng.memory_budget_bytes == 2048 * MiB and eng.max_workers == 2
    r = client.put("/api/settings", json={"changes": {"execution.memory_budget_bytes": None}})
    assert r.status_code == 200 and r.json()["values"]["execution.memory_budget_bytes"] is None
    job = svc.run_analyses(project, targets=["wing"], by=me, wait=True, timeout=60)
    assert job["params"]["memory_budget_bytes"] is None


def test_a_stored_budget_stays_valid_whatever_max_workers_becomes(svc, me, project, tmp_path):
    # the smallest budget the setting accepts covers the largest worker count, so neither a
    # later max_workers change nor a --workers override leaves a budget the engine refuses
    from aeroforge.service.settings import MAX_WORKERS_LIMIT, MIN_MEMORY_BUDGET

    svc.apply_settings({"execution.max_workers": 1,
                        "execution.memory_budget_bytes": MIN_MEMORY_BUDGET}, by=me)
    svc.apply_settings({"execution.max_workers": MAX_WORKERS_LIMIT}, by=me)
    p = svc._open(project)
    assert svc._engine(p, svc._graph(p)).memory_budget_bytes == MIN_MEMORY_BUDGET
    over = AeroForgeService(svc.home, plugins=_plugins(), max_workers=MAX_WORKERS_LIMIT)
    p = over._open(project)
    eng = over._engine(p, over._graph(p))
    assert (eng.max_workers, eng.memory_budget_bytes) == (MAX_WORKERS_LIMIT, MIN_MEMORY_BUDGET)


def test_the_largest_budget_starts_a_run_without_overflowing_a_limit(svc, me, project):
    # the largest budget the setting accepts, on one worker: the node's limit is the whole
    # budget, and nothing passes it to a limit too narrow to hold it
    from aeroforge.service.settings import MAX_MEMORY_BUDGET

    svc.apply_settings({"execution.max_workers": 1,
                        "execution.memory_budget_bytes": MAX_MEMORY_BUDGET}, by=me)
    job = svc.run_analyses(project, targets=["wing"], by=me, wait=True, timeout=120)
    assert job["state"] == "completed", job
    assert job["params"]["memory_budget_bytes"] == MAX_MEMORY_BUDGET


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX rlimits")
def test_an_address_space_limit_too_large_for_the_kernel_is_a_note_not_a_crash():
    from aeroforge.portable.limits import apply_rlimits

    code = ("from aeroforge.portable.limits import apply_rlimits;"
            "print(apply_rlimits(None, 2**70))")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                         timeout=60)
    assert out.returncode == 0, out.stderr
    assert "RLIMIT_AS not applied" in out.stdout
    assert apply_rlimits(None, None) == []


def test_no_memory_budget_leaves_nodes_unlimited(svc, me, project):
    job = svc.run_analyses(project, targets=["wing"], by=me, wait=True, timeout=60)
    assert job["state"] == "completed" and job["params"]["memory_budget_bytes"] is None
    w = _records(svc, project)["wing"]["warnings"]
    assert not any("capped" in x or "own process" in x for x in w), w


def test_human_override_never_lifts_the_memory_budget(svc, me, project):
    svc.update_settings({"max_workers": 2, "memory_budget_bytes": 2048 * MiB}, by=me)
    g = {**GRAPH, "nodes": [dict(n) for n in GRAPH["nodes"]]}
    g["nodes"][0]["limits"] = {"memory_bytes": 4096 * MiB}  # above the 1 GiB share
    svc.set_graph_definition(project, g, by=me)
    job = svc.run_analyses(project, targets=["wing"], by=me, override_budget=True,
                           wait=True, timeout=120)
    assert job["state"] == "completed" and job["params"]["override_budget"] is True
    w = _records(svc, project)["wing"]["warnings"]
    assert any(f"memory_bytes capped at {1024 * MiB}" in x and f"node limit {4096 * MiB}" in x
               for x in w), w


def test_agents_cannot_override_and_the_budget_binds_their_runs(svc, me, project):
    svc.update_settings({"max_workers": 2, "memory_budget_bytes": 2048 * MiB}, by=me)
    gw = AgentGateway(svc, permissions=AgentPermissions(tier="execute", run_allowlist=["*"]))
    with pytest.raises(PermissionDeniedError):
        svc.run_analyses(project, targets=["wing"], by=svc.agent(), override_budget=True)
    assert "override_budget" not in gw.tools()[-1].input_schema()["properties"]
    assert "estimate_run" not in {t.name for t in gw.tools()}
    res = gw.call("run_analyses", {"project": project, "targets": ["wing"], "wait_s": 120})
    assert res["state"] == "completed", res
    w = _records(svc, project)["wing"]["warnings"]
    assert any(f"memory_bytes capped at {1024 * MiB}" in x for x in w), w


def test_http_settings_and_runs(svc, project):
    c = api_client(create_app(svc, session=svc.local_session("alice")))
    assert c.get("/api/settings").json()["execution"]["memory_budget_bytes"] is None
    r = c.put("/api/settings", json={"execution": {"memory_budget_bytes": 2048 * MiB}})
    assert r.status_code == 200 and r.json()["execution"]["memory_budget_bytes"] == 2048 * MiB
    assert c.put("/api/settings", json={"execution": {"max_workers": 0}}).status_code == 422
    assert c.put("/api/settings", json={"execution": {"bogus": 1}}).status_code == 422
    # the pre-run estimate endpoint is gone
    assert c.post(f"/api/projects/{project}/estimate", json={}).status_code in (404, 405)
    r = c.post(f"/api/projects/{project}/runs", json={"targets": ["wing"]})
    assert r.status_code == 202 and r.json()["params"]["memory_budget_bytes"] == 2048 * MiB
    assert svc.wait_run(r.json()["id"], 120)["state"] == "completed"
    r = c.post(f"/api/projects/{project}/runs", json={"targets": ["wing"], "override_budget": True})
    assert r.status_code == 202 and r.json()["params"]["override_budget"] is True
    assert svc.wait_run(r.json()["id"], 120)["state"] == "completed"
    # null clears the budget
    r = c.put("/api/settings", json={"execution": {"memory_budget_bytes": None}})
    assert r.json()["execution"]["memory_budget_bytes"] is None
    assert svc.settings.memory_budget_bytes is None


# --- background reports and cancellation ---------------------------------------------------
def test_report_job_and_cancellation(svc, me, project):
    svc.run_analyses(project, by=me, wait=True, timeout=30)
    job = svc.generate_report(project, by=me, background=True)
    assert job["kind"] == "report"
    done = svc.wait_run(job["id"], 60)
    assert done["state"] == "completed" and done["progress"]["stage"] == "write"
    assert done["result"]["files"][:1] == ["evidence.json"]

    from aeroforge.service import report

    ev = threading.Event()
    ev.set()
    with pytest.raises(JobCancelled):
        report.generate(svc, project, None, None, svc._actor(me), cancel=ev)


def test_job_cancelled_exception_marks_job_cancelled(svc):
    def fn(job, emit):
        raise JobCancelled("stop")

    j = svc.jobs.start("report", "p", "alice", {}, fn)
    assert svc.jobs.wait(j.id, 10).state == "cancelled"


# --- base install: no optional extras --------------------------------------------------------
BLOCKED = ("aerosandbox", "neuralfoil", "casadi", "matplotlib", "pyarrow", "mcp", "openai")

SCRIPT = textwrap.dedent(
    """
    import importlib.abc, sys
    BLOCKED = {blocked!r}

    class Block(importlib.abc.MetaPathFinder):
        def find_spec(self, name, path=None, target=None):
            if name.split(".")[0] in BLOCKED:
                raise ModuleNotFoundError(f"blocked for test: {{name}}", name=name)
            return None

    sys.meta_path.insert(0, Block())
    sys.path[:0] = [{tests!r}]
    from api_client import api_client
    import service_toy_plugins as TP
    from aeroforge.server.app import create_app
    from aeroforge.service import AeroForgeService

    # default discovery (whatever plugins are installed) must still serve
    c = api_client(create_app(AeroForgeService({home!r})))
    h = c.get("/api/health"); assert h.status_code == 200 and h.json()["status"] == "ok", h.text
    assert c.get("/api/solvers").status_code == 200
    assert c.get("/api/node-types").status_code == 200
    assert c.get("/api/settings").status_code == 200

    svc = AeroForgeService({home!r} + "2", plugins=TP.plugins())
    c = api_client(create_app(svc, session=svc.local_session("alice")))
    pid = c.post("/api/projects", json={{"name": "Base", "model": TP.model_dict(),
                                         "template": "toy-fixed-wing"}}).json()["id"]
    run = c.post(f"/api/projects/{{pid}}/runs", json={{}}).json()
    assert svc.wait_run(run["id"], 60)["state"] == "completed"
    assert c.get(f"/api/projects/{{pid}}/results").status_code == 200
    assert c.get(f"/api/projects/{{pid}}/compliance").status_code == 200
    rep = c.post(f"/api/projects/{{pid}}/reports", json={{}}).json()
    rep = svc.wait_run(rep["id"], 60)
    assert rep["state"] == "completed", rep
    rid = rep["result"]["id"]
    ev = c.get(f"/api/projects/{{pid}}/reports/{{rid}}/evidence.json").json()
    assert ev["plots"] == []  # no matplotlib: no plots, never placeholders
    assert c.get(f"/api/projects/{{pid}}/export/results", params={{"format": "parquet"}}).status_code == 503
    loaded = sorted(m for m in sys.modules if m.split(".")[0] in BLOCKED)
    assert not loaded, loaded
    print("BASE-OK")
    """
)


def test_server_core_works_without_optional_extras(tmp_path):
    code = SCRIPT.format(blocked=BLOCKED, tests=str(ROOT / "tests"), home=str(tmp_path / "h"))
    env = {k: v for k, v in os.environ.items() if not k.startswith("AEROFORGE_")}
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                       timeout=180, env=env, cwd=tmp_path)
    assert r.returncode == 0 and "BASE-OK" in r.stdout, r.stdout + r.stderr
