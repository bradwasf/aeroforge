"""Execution controls: settings (workers, memory budget), pre-run estimates, budget refusal,
background report jobs with cancellation, and the base install (no optional extras)."""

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
from aeroforge.service.errors import InvalidRequestError, OverBudgetError
from aeroforge.service.estimate import NO_ESTIMATE
from aeroforge.service.identity import agent_scope
from aeroforge.service.runs import JobCancelled
from aeroforge.service.settings import DEFAULT_NODE_TIMEOUT_S, ExecutionSettings, hardware
from aeroforge.service.tools import AgentGateway, AgentPermissions

ROOT = Path(__file__).resolve().parents[1]
MiB = 1024**2

#: made-up cost-model numbers for the toy node — test values only, not a real cost model
TEST_CPU_S = 0.5
TEST_PEAK_B = 300 * MiB


class CostedPlanformNode(T.PlanformNode):
    """Toy planform node with a (fake, test-only) cost model scaled by a setting."""

    type_id = "test.planform_costed"

    @classmethod
    def estimate_resources(cls, model, settings):
        k = float(settings.get("scale", 1))
        return {"cpu_seconds": TEST_CPU_S * k, "peak_memory_bytes": TEST_PEAK_B * k,
                "disk_bytes": 0, "parallel_efficiency": 1.0,
                "basis": "test-only constant", "provenance": "analytical"}


class _CostedAdapter:
    """Solver adapter exposing an ``estimate(problem)`` cost model (shape only)."""

    def __call__(self) -> float:
        return 0.5

    def estimate(self, problem):  # pragma: no cover - never called pre-run
        raise AssertionError("adapter estimate needs a problem; must not be called pre-run")


def _plugins():
    p = TP.plugins()
    p.node_types.register(CostedPlanformNode)
    p.node_types.register(T.SolverNode)  # already registered: same class is accepted
    p.solvers = StaticSolverCatalog([
        StaticSolver("toy-solver", "1.2.3", ("test.capability",), adapter=_CostedAdapter()),
    ])
    return p


GRAPH = {
    "format": "aeroforge-graph", "format_version": 1, "base_seed": 0,
    "nodes": [
        {"name": "costed", "type": "test.planform_costed", "settings": {"wing": "main_wing"}},
        {"name": "costed2", "type": "test.planform_costed",
         "settings": {"wing": "htail", "scale": 2}},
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


# --- estimates ------------------------------------------------------------------------------
def test_estimate_reports_cost_models_and_honest_gaps(svc, project):
    est = svc.estimate_run(project)
    by = {n["node"]: n for n in est["nodes"]}
    c = by["costed"]["estimate"]
    assert c["cpu_seconds"] == {"value": TEST_CPU_S, "unit": "s", "provenance": "analytical",
                                "basis": "test-only constant"}
    assert by["costed2"]["estimate"]["peak_memory_bytes"]["value"] == 2 * TEST_PEAK_B
    assert by["plain"]["estimate"] is None and by["plain"]["reason"].startswith(NO_ESTIMATE)
    assert by["solver"]["estimate"] is None
    assert "solver adapter" in by["solver"]["reason"] and "cannot be priced" in by["solver"]["reason"]
    t = est["totals"]
    assert t["budget_status"] == "no_budget" and not t["complete"]
    assert sorted(t["nodes_without_estimate"]) == ["plain", "solver"]
    assert t["cpu_seconds"] is None  # never a partial sum presented as the total
    # with 4 workers all peaks may coincide: bound = sum of peaks
    assert t["known_peak_memory_bound_bytes"]["value"] == 3 * TEST_PEAK_B
    assert t["known_peak_memory_bound_bytes"]["unit"] == "B"


def test_estimate_bound_uses_max_workers_and_skips_fresh(svc, me, project):
    svc.update_settings({"max_workers": 1}, by=me)
    t = svc.estimate_run(project, targets=["costed", "costed2"])["totals"]
    assert t["complete"] and t["peak_memory_bound_bytes"]["value"] == 2 * TEST_PEAK_B
    assert t["cpu_seconds"]["value"] == pytest.approx(3 * TEST_CPU_S)
    job = svc.run_analyses(project, targets=["costed"], by=me, wait=True, timeout=30)
    assert job["state"] == "completed"
    nodes = {n["node"]: n for n in svc.estimate_run(project)["nodes"]}
    assert nodes["costed"]["will_run"] is False and nodes["costed"]["estimate"] is None


# --- budget -------------------------------------------------------------------------------
def test_over_budget_run_refused_unless_human_overrides(svc, me, project):
    svc.update_settings({"memory_budget_bytes": 256 * MiB}, by=me)
    with pytest.raises(OverBudgetError) as ei:
        svc.run_analyses(project, targets=["costed"], by=me)
    assert ei.value.code == "over_budget" and ei.value.status == 409
    assert ei.value.details["estimate"]["totals"]["budget_status"] == "exceeds"
    # an agent can neither run over budget nor override
    gw = AgentGateway(svc, permissions=AgentPermissions(tier="execute", run_allowlist=["*"]))
    with pytest.raises(OverBudgetError):
        gw.call("run_analyses", {"project": project, "targets": ["costed"], "wait_s": 0})
    with pytest.raises(PermissionDeniedError):
        svc.run_analyses(project, targets=["costed"], by=svc.agent(), override_budget=True)
    assert "override_budget" not in gw.tools()[-1].input_schema()["properties"]
    job = svc.run_analyses(project, targets=["costed"], by=me, override_budget=True,
                           wait=True, timeout=30)
    assert job["state"] == "completed" and job["params"]["budget_overridden"] is True
    svc.update_settings({"memory_budget_bytes": 1024 * MiB}, by=me)
    job = svc.run_analyses(project, targets=["costed2"], by=me, wait=True, timeout=30)
    assert job["params"]["budget_status"] == "within" and not job["params"]["budget_overridden"]
    # unknown estimate: cannot be checked, run proceeds and says so
    job = svc.run_analyses(project, targets=["plain"], by=me, wait=True, timeout=30)
    assert job["params"]["budget_status"] == "incomplete"
    assert job["params"]["nodes_without_estimate"] == ["plain"]


def test_http_settings_estimate_and_budget(svc, project):
    c = api_client(create_app(svc, session=svc.local_session("alice")))
    assert c.get("/api/settings").json()["execution"]["memory_budget_bytes"] is None
    r = c.put("/api/settings", json={"execution": {"memory_budget_bytes": 256 * MiB}})
    assert r.status_code == 200 and r.json()["execution"]["memory_budget_bytes"] == 256 * MiB
    assert c.put("/api/settings", json={"execution": {"max_workers": 0}}).status_code == 422
    assert c.put("/api/settings", json={"execution": {"bogus": 1}}).status_code == 422
    e = c.post(f"/api/projects/{project}/estimate", json={"targets": ["costed"]})
    assert e.status_code == 200 and e.json()["totals"]["budget_status"] == "exceeds"
    r = c.post(f"/api/projects/{project}/runs", json={"targets": ["costed"]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "over_budget"
    r = c.post(f"/api/projects/{project}/runs", json={"targets": ["costed"], "override_budget": True})
    assert r.status_code == 202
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
    assert c.post(f"/api/projects/{{pid}}/estimate", json={{}}).status_code == 200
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
