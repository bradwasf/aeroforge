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
from aeroforge.ai.session import AgentSession, InvalidAgentConfigError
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
    fields = {"max_cases_per_run", "max_evaluations_per_run", "max_concurrent_jobs",
              "max_nodes_per_run", "max_study_definitions", "quota"}
    for t in tool_catalog():
        assert not fields & set(t.input_model.model_fields), t.name


def test_experiment_cases_over_the_quota_are_refused_before_anything_runs(svc, me, project):
    gw = _executor(svc, max_cases_per_run=5)
    big = gw.call("define_experiment", {"project": project,
                                        "definition": {**MC_CHORD, "samples": 6}})["id"]
    with pytest.raises(QuotaExceededError) as ei:
        gw.call("run_experiment", {"project": project, "experiment": big, "wait_s": 60})
    # 409 since issue #101 (429 before): a per-run cap is not cleared by retrying
    assert ei.value.code == "quota_exceeded" and ei.value.status == 409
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
    # an invalid policy fails closed (PR #109 review): the defaults would loosen the limit
    # the user meant ("3" as a string became 1000); no session starts until it is fixed
    for bad in ({"max_cases_per_run": 0}, {"max_cases_per_run": "3"},
                {"max_nodes_per_run": True}, {"max_study_definitions": 1.5}):
        (svc.home / "config.json").write_text(json.dumps({"agent": bad}))
        with pytest.raises(InvalidAgentConfigError, match="agent"):
            AgentSession(svc, provider="custom", mode="agent", limits=Limits())
    (svc.home / "config.json").write_text("{not json")
    with pytest.raises(InvalidAgentConfigError):
        AgentSession(svc, provider="custom", mode="agent", limits=Limits())
    (svc.home / "config.json").unlink()  # absent: the defaults
    s = AgentSession(svc, provider="custom", mode="agent", limits=Limits())
    assert s.gateway.permissions.quota == AgentQuota()
    # an agent cannot pass a quota in a tool call (inputs forbid unknown fields)
    gw = AgentGateway(svc, svc.agent(), AgentPermissions(tier="execute", run_allowlist=["*"]))
    with pytest.raises(InvalidRequestError):
        gw.call("run_analyses", {"project": "x", "max_concurrent_jobs": 99})


# --- issue #101 -------------------------------------------------------------------------
def _wide_graph(n: int) -> dict:
    return {"nodes": [{"name": f"p{i}", "type": "test.planform", "settings": {"wing": "main_wing"}}
                      for i in range(n)]}


def test_issue_101_an_agent_tier_400_node_graph_is_held_to_the_node_quota(svc, me):
    # PR #98 review: an agent-tier agent wrote a 400-node graph and ran all 400 nodes in one
    # run_analyses with max_cases_per_run=3; the graph size was outside the quota
    gw = AgentGateway(svc, svc.agent("a"),
                      AgentPermissions(tier="agent", max_cases_per_run=3))
    pid = gw.call("create_project", {"name": "Wide", "model": TP.model_dict()})["id"]
    gw.call("set_graph", {"project": pid, "definition": _wide_graph(400)})
    with pytest.raises(QuotaExceededError) as ei:
        gw.call("run_analyses", {"project": pid, "wait_s": 60})
    assert ei.value.code == "quota_exceeded" and ei.value.status == 409
    assert "400 nodes" in ei.value.message and "max_nodes_per_run" in ei.value.message
    assert svc.list_runs(pid) == []  # refused before any job started
    # a selection within the cap runs; so does the whole graph under a raised cap
    job = gw.call("run_analyses", {"project": pid, "targets": [f"p{i}" for i in range(50)],
                                   "wait_s": 60})
    assert job["state"] == "completed", job
    big = AgentGateway(svc, svc.agent("b"),
                       AgentPermissions(tier="agent", max_nodes_per_run=400))
    assert big.call("run_analyses", {"project": pid, "wait_s": 120})["state"] == "completed"
    # a human is never limited by it
    assert svc.run_analyses(pid, by=me, wait=True, timeout=120)["state"] == "completed"


def test_issue_101_the_node_quota_also_bounds_each_graph_run_of_a_study(svc, me, project):
    # an experiment case or an optimisation evaluation runs the graph: its selection (the
    # outputs' nodes and their ancestors) is held to the same per-run node cap
    gw = _executor(svc, max_nodes_per_run=1)
    e = gw.call("define_experiment", {"project": project,
                                      "definition": {**MC_CHORD, "samples": 2,
                                                     "outputs": ["loading.wing_loading"]}})["id"]
    with pytest.raises(QuotaExceededError) as ei:
        gw.call("run_experiment", {"project": project, "experiment": e, "wait_s": 0})
    assert "max_nodes_per_run" in ei.value.message and ei.value.status == 409
    o = gw.call("define_optimisation", {"project": project,
                                        "definition": {**MIN_AREA, "max_evaluations": 20}})
    with pytest.raises(QuotaExceededError) as ei:
        gw.call("run_optimisation", {"project": project, "optimisation": o["id"]})
    assert "max_nodes_per_run" in ei.value.message
    assert svc.list_runs(project) == []


def test_issue_101_per_run_caps_answer_409_and_only_concurrency_answers_429(svc, me, project):
    # a per-run cap can never be met by retrying the same request (409, like over_budget);
    # the concurrency cap can (429)
    gw = _executor(svc, max_evaluations_per_run=10, max_concurrent_jobs=1)
    o = gw.call("define_optimisation", {"project": project,
                                        "definition": {**MIN_AREA, "max_evaluations": 11}})
    with pytest.raises(QuotaExceededError) as ei:
        gw.call("run_optimisation", {"project": project, "optimisation": o["id"]})
    assert ei.value.status == 409
    first = gw.call("run_analyses", {"project": project, "targets": ["gate"], "wait_s": 0})
    with pytest.raises(QuotaExceededError) as ei:
        gw.call("run_analyses", {"project": project, "targets": ["planform"], "wait_s": 0})
    assert ei.value.status == 429 and ei.value.code == "quota_exceeded"
    GATE.set()
    assert svc.wait_run(first["id"], 60)["state"] == "completed"


@pytest.mark.parametrize("field", ["max_cases_per_run", "max_evaluations_per_run",
                                   "max_concurrent_jobs", "max_nodes_per_run"])
@pytest.mark.parametrize("bad", [True, "5", 5.0])
def test_issue_101_quota_fields_refuse_bool_numeric_strings_and_floats(field, bad):
    # PR #98 review: true became 1 and "5" became 5
    with pytest.raises(ValueError):
        AgentPermissions(**{field: bad})
    with pytest.raises(ValueError):
        AgentPermissions.model_validate_json(json.dumps({field: bad}))
    assert getattr(AgentPermissions.model_validate_json(json.dumps({field: 2})), field) == 2


@pytest.mark.parametrize("bad", [True, "3600", " 12 "])
def test_issue_101_timeout_s_refuses_bool_and_numeric_strings(svc, me, project, bad):
    # PR #98 review: timeout_s: true became 1.0 and "3600" was accepted
    node = {"name": "t", "type": "test.planform", "settings": {"wing": "main_wing"},
            "timeout_s": bad}
    with pytest.raises(InvalidRequestError):
        svc.set_graph_definition(project, {"nodes": [node]}, by=me)
    gw = AgentGateway(svc, svc.agent("a"), AgentPermissions(tier="agent"))
    with pytest.raises(InvalidRequestError):
        gw.call("add_analysis_node", {"project": project, "name": "t", "type": "test.planform",
                                      "settings": {"wing": "main_wing"}, "timeout_s": bad})
    with pytest.raises(InvalidRequestError):
        gw.call("set_node_parameters", {"project": project, "name": "planform",
                                        "timeout_s": bad})
    for ok in (30, 2.5):  # a JSON number, int or float, is accepted
        svc.set_graph_definition(project, {"nodes": [{**node, "timeout_s": ok}]}, by=me)


def test_issue_101_a_job_raising_base_exception_ends_failed_not_running():
    jm = JobManager(EventBus())

    def boom(job, emit):
        raise SystemExit(3)  # a BaseException, not an Exception

    job = jm.start("run", "p", "a", {}, boom)
    assert job.done.wait(30)
    assert job.state == "failed" and job.finished is not None
    assert job.error == "SystemExit: 3"
