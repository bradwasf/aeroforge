"""Per-agent compute quota for runs an AI agent starts (issue #96): cases and evaluations per
run and concurrent runs, enforced by the service for agent principals only, set by the user
in config.json and never by a tool."""

from __future__ import annotations

import json
import threading
from typing import Annotated

import _optim_nodes as N
import pytest
import service_toy_plugins as TP
from pydantic import BaseModel
from test_mc_optimisation_service import MC_CHORD, MIN_AREA

from aeroforge.ai.config import Limits
from aeroforge.ai.session import AgentSession
from aeroforge.graph import AnalysisNode, NodeContext
from aeroforge.model.quantity import Q
from aeroforge.service import AeroForgeService, InvalidRequestError
from aeroforge.service.errors import QuotaExceededError
from aeroforge.service.events import EventBus
from aeroforge.service.quota import (
    DEFAULT_MAX_CASES_PER_RUN,
    DEFAULT_MAX_CONCURRENT_JOBS,
    DEFAULT_MAX_EVALUATIONS_PER_RUN,
    AgentQuota,
)
from aeroforge.service.runs import JobManager
from aeroforge.service.tools import AgentGateway, AgentPermissions, tool_catalog

#: released by the tests; a ``test.quota.gate`` node waits for it (TEST-ONLY)
GATE = threading.Event()


class GateOut(BaseModel):
    v: Annotated[float, Q("1")]


class GateNode(AnalysisNode):
    """Blocks until :data:`GATE` is set (at most 60 s), so a run stays in progress."""

    type_id = "test.quota.gate"
    version = "1"
    produces = GateOut
    runtime_state = frozenset({"GATE"})

    def run(self, ctx: NodeContext) -> GateOut:
        GATE.wait(60)
        return GateOut(v=1.0)


def _plugins():
    p = N.plugins()
    p.node_types.register(GateNode)
    return p


@pytest.fixture
def svc(tmp_path):
    return AeroForgeService(tmp_path / "home", plugins=_plugins())


@pytest.fixture
def me(svc):
    return svc.local_session("alice")


@pytest.fixture
def project(svc, me):
    pid = svc.create_project("Quota", model=TP.model_dict(), by=me)["id"]
    svc.set_graph_definition(
        pid, {"nodes": [*N.GRAPH["nodes"], {"name": "gate", "type": "test.quota.gate"}]}, by=me)
    return pid


@pytest.fixture(autouse=True)
def _release_gate():
    GATE.clear()
    yield
    GATE.set()


def _executor(svc, **quota) -> AgentGateway:
    return AgentGateway(svc, svc.agent("a"),
                        AgentPermissions(tier="execute", run_allowlist=["*"], **quota))


def test_defaults_and_policy_validation():
    assert (DEFAULT_MAX_CASES_PER_RUN, DEFAULT_MAX_EVALUATIONS_PER_RUN,
            DEFAULT_MAX_CONCURRENT_JOBS) == (1000, 1000, 2)
    assert AgentPermissions().quota == AgentQuota(1000, 1000, 2)
    for bad in ({"max_cases_per_run": 0}, {"max_evaluations_per_run": 0},
                {"max_concurrent_jobs": 0}, {"max_cases_per_run": 10_001},
                {"max_evaluations_per_run": 10_001}, {"max_concurrent_jobs": 1.5}):
        with pytest.raises(ValueError):
            AgentPermissions(**bad)
    for bad in (0, -1, True, 2.0):
        with pytest.raises(ValueError):
            AgentQuota(max_concurrent_jobs=bad)


def test_no_tool_can_change_the_quota():
    fields = {"max_cases_per_run", "max_evaluations_per_run", "max_concurrent_jobs", "quota"}
    for t in tool_catalog():
        assert not fields & set(t.input_model.model_fields), t.name


def test_experiment_cases_over_the_quota_are_refused_before_anything_runs(svc, me, project):
    gw = _executor(svc, max_cases_per_run=5)
    big = gw.call("define_experiment", {"project": project,
                                        "definition": {**MC_CHORD, "samples": 6}})["id"]
    with pytest.raises(QuotaExceededError) as ei:
        gw.call("run_experiment", {"project": project, "experiment": big, "wait_s": 60})
    assert ei.value.code == "quota_exceeded" and ei.value.status == 429
    assert "6 cases" in ei.value.message and "max_cases_per_run" in ei.value.message
    assert svc.list_runs(project) == []  # refused before any job started
    assert svc.get_experiment(project, big)["results"] is None
    small = gw.call("define_experiment", {"project": project,
                                          "definition": {**MC_CHORD, "samples": 5}})["id"]
    job = gw.call("run_experiment", {"project": project, "experiment": small, "wait_s": 60})
    assert job["state"] == "completed", job
    # a human is never limited by an agent quota
    job = svc.run_experiment(project, big, by=me, wait=True, timeout=60)
    assert job["state"] == "completed", job
    assert len(svc.get_experiment(project, big)["results"]["rows"]) == 6


def test_an_agent_principal_without_a_policy_gets_the_default_quota(svc, me, project):
    e = svc.define_experiment(project, {**MC_CHORD, "samples": DEFAULT_MAX_CASES_PER_RUN + 1},
                              by=me)["id"]
    with pytest.raises(QuotaExceededError):
        svc.run_experiment(project, e, by=svc.agent())
    o = svc.define_optimisation(
        project, {**MIN_AREA, "max_evaluations": DEFAULT_MAX_EVALUATIONS_PER_RUN + 1}, by=me)
    with pytest.raises(QuotaExceededError):
        svc.run_optimisation(project, o["id"], by=svc.agent())
    assert svc.list_runs(project) == []


def test_optimisation_evaluations_over_the_quota_are_refused(svc, me, project):
    gw = _executor(svc, max_evaluations_per_run=40)
    o = gw.call("define_optimisation", {"project": project,
                                        "definition": {**MIN_AREA, "max_evaluations": 41}})
    with pytest.raises(QuotaExceededError) as ei:
        gw.call("run_optimisation", {"project": project, "optimisation": o["id"]})
    assert "41 evaluations" in ei.value.message and "max_evaluations_per_run" in ei.value.message
    assert svc.list_runs(project) == []
    o2 = gw.call("define_optimisation", {"project": project,
                                         "definition": {**MIN_AREA, "name": "ok",
                                                        "max_evaluations": 40}})
    job = gw.call("run_optimisation", {"project": project, "optimisation": o2["id"],
                                       "wait_s": 60})
    assert job["state"] == "completed", job
    job = svc.run_optimisation(project, o["id"], by=me, wait=True, timeout=60)
    assert job["state"] == "completed", job


def test_concurrent_runs_of_an_agent_are_limited_and_humans_are_not(svc, me, project):
    gw = _executor(svc, max_concurrent_jobs=1)
    first = gw.call("run_analyses", {"project": project, "targets": ["gate"], "wait_s": 0})
    assert first["state"] == "running"
    e = svc.define_experiment(project, {**MC_CHORD, "samples": 2}, by=me)["id"]
    o = svc.define_optimisation(project, {**MIN_AREA, "max_evaluations": 20}, by=me)["id"]
    for name, args in (("run_analyses", {"targets": ["planform"]}),
                       ("run_experiment", {"experiment": e}),
                       ("run_optimisation", {"optimisation": o})):
        with pytest.raises(QuotaExceededError) as ei:
            gw.call(name, {"project": project, "wait_s": 0, **args})
        assert "max_concurrent_jobs" in ei.value.message
    # another agent principal has its own count; a human is not limited
    other = AgentGateway(svc, svc.agent("b"), AgentPermissions(tier="execute",
                                                                run_allowlist=["*"],
                                                                max_concurrent_jobs=1))
    assert other.call("run_analyses", {"project": project, "targets": ["planform"],
                                       "wait_s": 60})["state"] == "completed"
    assert svc.run_analyses(project, targets=["planform"], by=me, wait=True,
                            timeout=60)["state"] == "completed"
    GATE.set()
    assert svc.wait_run(first["id"], 60)["state"] == "completed"
    job = gw.call("run_experiment", {"project": project, "experiment": e, "wait_s": 60})
    assert job["state"] == "completed", job


def test_the_concurrency_check_is_atomic_with_starting_the_job():
    jm = JobManager(EventBus())
    release = threading.Event()
    admit = AgentQuota(max_concurrent_jobs=1).admission("a")
    barrier = threading.Barrier(8)
    started: list[str] = []
    refused: list[str] = []

    def go() -> None:
        barrier.wait()
        try:
            jm.start("run", "p", "a", {}, lambda job, emit: release.wait(30) and {},
                     actor_kind="ai_agent", admit=admit)
            started.append("x")
        except QuotaExceededError:
            refused.append("x")

    threads = [threading.Thread(target=go) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    release.set()
    assert len(started) == 1 and len(refused) == 7
    for j in jm.list():
        assert j.done.wait(30)
    # a running human job with the same name is not counted against the agent
    hold = threading.Event()
    human = jm.start("run", "p", "a", {}, lambda job, emit: hold.wait(30) and {})
    agent = jm.start("run", "p", "a", {}, lambda job, emit: {}, actor_kind="ai_agent",
                     admit=admit)
    hold.set()
    assert human.done.wait(30) and agent.done.wait(30)


def test_the_assistant_takes_the_quota_from_the_users_policy(svc):
    svc.home.mkdir(parents=True, exist_ok=True)
    (svc.home / "config.json").write_text(json.dumps({"agent": {
        "max_cases_per_run": 7, "max_evaluations_per_run": 8, "max_concurrent_jobs": 1}}))
    s = AgentSession(svc, provider="custom", mode="agent", limits=Limits())
    assert s.gateway.permissions.quota == AgentQuota(7, 8, 1)
    (svc.home / "config.json").write_text(json.dumps({"agent": {"max_cases_per_run": 0}}))
    s = AgentSession(svc, provider="custom", mode="agent", limits=Limits())
    assert s.gateway.permissions.quota == AgentQuota()  # invalid policy: the defaults
    # an agent cannot pass a quota in a tool call (inputs forbid unknown fields)
    gw = AgentGateway(svc, svc.agent(), AgentPermissions(tier="execute", run_allowlist=["*"]))
    with pytest.raises(InvalidRequestError):
        gw.call("run_analyses", {"project": "x", "max_concurrent_jobs": 99})
