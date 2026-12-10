"""Analysis graph: keys, invalidation, scheduling, failure, timeout, cancellation, persistence."""

from __future__ import annotations

import copy
import threading
import time
from typing import Annotated

import graph_toy_nodes as T
import pytest
from pydantic import BaseModel

from aeroforge.graph import (
    AnalysisGraph,
    AnalysisNode,
    Engine,
    GraphCycleError,
    GraphError,
    MemoryStore,
    NodeSpec,
    ResolvedSolver,
    SolverIdentity,
    SolverUnavailableError,
)
from aeroforge.model import Aircraft
from aeroforge.model.quantity import Q
from aeroforge.project import Project
from aeroforge.testing import example_aircraft_dict


@pytest.fixture(autouse=True)
def _reset_counts():
    T.COUNTS.clear()
    yield


def base_graph() -> AnalysisGraph:
    return AnalysisGraph(
        [
            NodeSpec("planform", T.PlanformNode, settings={"wing": "main_wing"}),
            NodeSpec("htail_planform", T.PlanformNode, settings={"wing": "htail"}),
            NodeSpec("mass", T.MassNode),
            NodeSpec("loading", T.LoadingNode),
            NodeSpec("power", T.PowerNode),
        ]
    )


def model(**edits) -> Aircraft:
    d = example_aircraft_dict()
    if "tip_y" in edits:
        d["geometry"]["wings"]["main_wing"]["sections"][1]["leading_edge"][1] = edits["tip_y"]
    if "pilot" in edits:
        d["mass"]["items"]["pilot"]["mass"] = edits["pilot"]
    if "htail_chord" in edits:
        d["geometry"]["wings"]["htail"]["sections"][0]["chord"] = edits["htail_chord"]
    return Aircraft.model_validate(d)


# --- graph structure ----------------------------------------------------------------------
def test_topological_order_is_deterministic():
    g = base_graph()
    assert g.order.index("loading") > g.order.index("planform")
    assert g.order.index("loading") > g.order.index("mass")
    assert AnalysisGraph(reversed(list(g.specs.values()))).order == g.order


def test_cycle_detection():
    class A(AnalysisNode):
        type_id = "test.cyc_a"
        version = "1"
        needs = ("b",)
        produces = T.ValueOut

    class B(AnalysisNode):
        type_id = "test.cyc_b"
        version = "1"
        needs = ("c",)
        produces = T.ValueOut

    with pytest.raises(GraphCycleError) as ei:
        AnalysisGraph([NodeSpec("a", A), NodeSpec("b", B), NodeSpec("c", A, inputs={"b": "a"})])
    assert ei.value.cycle[0] == ei.value.cycle[-1] and set(ei.value.cycle) == {"a", "b", "c"}


def test_graph_validation_errors():
    with pytest.raises(GraphError, match="unknown node"):
        AnalysisGraph([NodeSpec("loading", T.LoadingNode)])
    with pytest.raises(GraphError, match="duplicate"):
        AnalysisGraph([NodeSpec("mass", T.MassNode), NodeSpec("mass", T.MassNode)])
    with pytest.raises(GraphError, match="setting 'wing'"):
        AnalysisGraph([NodeSpec("p", T.PlanformNode)])
    with pytest.raises(GraphError, match="setting 'wing'"):
        AnalysisGraph([NodeSpec("p", T.PlanformNode, settings={"wing": "../x"})])
    with pytest.raises(GraphError, match="unknown roles"):
        AnalysisGraph([NodeSpec("mass", T.MassNode, inputs={"x": "mass"})])


def test_node_type_declarations_are_checked():
    class NoUnit(BaseModel):
        x: float

    with pytest.raises(TypeError, match="without unit metadata"):

        class Bad(AnalysisNode):
            type_id = "test.bad"
            version = "1"
            produces = NoUnit

    with pytest.raises(TypeError, match="may only claim"):

        class Overclaim(AnalysisNode):
            type_id = "test.overclaim"
            version = "1"
            produces = T.ValueOut
            provenance = "validated"

    class Out(BaseModel):
        y: Annotated[float, Q("m")]

    class Solver(AnalysisNode):
        type_id = "test.solver_default"
        version = "1"
        produces = Out
        solver = "x.y"

    assert Solver.provenance == "solver_output"
    assert T.MassNode.provenance == "analytical"


# --- keys and invalidation -------------------------------------------------------------
def test_first_run_executes_everything_then_everything_is_cached():
    e = Engine(base_graph())
    r1 = e.run(model())
    assert r1.ok and sorted(r1.executed) == sorted(base_graph().order)
    r2 = e.run(model())
    assert r2.executed == [] and sorted(r2.cached) == sorted(base_graph().order)
    assert T.COUNTS == {"planform": 2, "mass": 1, "loading": 1, "power": 1}
    rec = r2.records["loading"]
    # independent check: total mass / main-wing planform area of the fixture
    m = 750 + 80 + 144
    assert rec.outputs["wing_loading"] == pytest.approx(m / r2.records["planform"].outputs["area"])
    assert rec.units == {"/wing_loading": "kg/m^2"}
    assert rec.provenance == "analytical"


def test_changing_span_reruns_exactly_the_dependents():
    e = Engine(base_graph())
    e.run(model())
    T.COUNTS.clear()
    new = model(tip_y="6 m")
    st = e.status(new)
    assert {n for n, s in st.items() if s.state == "stale"} == {"planform", "loading"}
    [reason] = st["planform"].reasons
    assert reason.kind == "model_changed"
    assert reason.paths == ["/geometry/wings/main_wing/sections/1/leading_edge/1"]
    assert [r.kind for r in st["loading"].reasons] == ["upstream_changed"]
    assert st["loading"].reasons[0].detail == "planform"
    r = e.run(new)
    assert sorted(r.executed) == ["loading", "planform"]
    assert sorted(r.cached) == ["htail_planform", "mass", "power"]
    assert T.COUNTS == {"planform": 1, "loading": 1}  # htail planform instance reused


def test_change_outside_reads_reuses_everything_and_upstream_only_changes_propagate():
    e = Engine(base_graph())
    e.run(model())
    T.COUNTS.clear()
    d = example_aircraft_dict()
    d["meta"]["description"] = "edited"
    d["requirements"]["REQ-RANGE"]["target"] = "600 nmi"
    r = e.run(Aircraft.model_validate(d))
    assert r.executed == [] and T.COUNTS == {}
    r = e.run(model(pilot="95 kg"))
    assert sorted(r.executed) == ["loading", "mass"]


def test_impact_is_pure_and_matches_execution():
    e = Engine(base_graph(), MemoryStore())
    imp = e.impact(model(), model(htail_chord="1.0 m"))
    assert list(imp) == ["htail_planform"]
    assert imp["htail_planform"][0].paths == ["/geometry/wings/htail/sections/0/chord"]
    assert T.COUNTS == {}


def test_reverting_the_model_hits_the_cache():
    e = Engine(base_graph())
    e.run(model())
    e.run(model(tip_y="6 m"))
    T.COUNTS.clear()
    r = e.run(model())
    assert r.executed == [] and T.COUNTS == {}


def test_version_bump_invalidates_node_and_descendants():
    e = Engine(base_graph())
    e.run(model())

    class PlanformV2(T.PlanformNode):
        version = "2"

    g2 = AnalysisGraph(
        [
            NodeSpec("planform", PlanformV2, settings={"wing": "main_wing"}),
            NodeSpec("htail_planform", T.PlanformNode, settings={"wing": "htail"}),
            NodeSpec("mass", T.MassNode),
            NodeSpec("loading", T.LoadingNode),
            NodeSpec("power", T.PowerNode),
        ]
    )
    e2 = Engine(g2, e.store)
    st = e2.status(model())
    assert st["planform"].reasons[0].kind == "node_version"
    assert {n for n, s in st.items() if s.state == "stale"} == {"planform", "loading"}


def test_result_never_returns_stale_values():
    e = Engine(base_graph())
    e.run(model())
    assert e.result(model(), "planform") is not None
    assert e.result(model(tip_y="6 m"), "planform") is None
    assert e.result(model(tip_y="6 m"), "mass") is not None


def test_targets_run_only_ancestors():
    e = Engine(base_graph())
    r = e.run(model(), targets=["loading"])
    assert sorted(r.outcomes) == ["loading", "mass", "planform"]


# --- failures ----------------------------------------------------------------------------
def failing_graph() -> AnalysisGraph:
    return AnalysisGraph(
        [
            NodeSpec("source", T.FailingNode),
            NodeSpec("child", T.DownstreamNode),
            NodeSpec("grandchild", T.DownstreamNode, inputs={"source": "child"}),
            NodeSpec("mass", T.MassNode),
        ]
    )


def test_failure_is_recorded_and_blocks_descendants():
    events = []
    e = Engine(failing_graph(), on_event=events.append)
    r = e.run(model())
    assert r.outcomes == {
        "source": "failed",
        "child": "blocked",
        "grandchild": "blocked",
        "mass": "executed",
    }
    assert r.blocked_by == {"child": ["source"], "grandchild": ["child"]}
    rec = r.records["source"]
    assert rec.status == "failed" and rec.outputs is None
    assert rec.error.type == "ArithmeticError" and "deliberate" in rec.error.message
    assert "child" not in r.records and T.COUNTS["downstream"] == 0
    st = e.status(model())
    assert st["source"].state == "failed" and st["child"].state == "stale"
    assert e.result(model(), "source") is None
    # failures are not cached: the next run retries
    e.run(model())
    assert T.COUNTS["failing"] == 2
    kinds = [(ev.kind, ev.node) for ev in events]
    assert ("failed", "source") in kinds and ("blocked", "grandchild") in kinds


def test_undeclared_read_fails_the_node():
    e = Engine(AnalysisGraph([NodeSpec("sneaky", T.SneakyNode)]))
    r = e.run(model())
    assert r.records["sneaky"].error.type == "UndeclaredReadError"


def test_invalid_outputs_fail_the_node():
    class Liar(AnalysisNode):
        type_id = "test.liar"
        version = "1"
        produces = T.ValueOut

        def run(self, ctx):
            return {"value": float("nan")}

    r = Engine(AnalysisGraph([NodeSpec("liar", Liar)])).run(model())
    assert r.outcomes == {"liar": "failed"}


# --- timeout and cancellation ------------------------------------------------------------
def test_thread_timeout_is_cooperative_and_blocks_dependents():
    T.CooperativeSlowNode.exited.clear()
    g = AnalysisGraph(
        [
            NodeSpec("slow", T.CooperativeSlowNode, timeout_s=0.2),
            NodeSpec("after", T.DownstreamNode, inputs={"source": "slow"}),
        ]
    )
    t0 = time.monotonic()
    r = Engine(g).run(model())
    assert time.monotonic() - t0 < 5.0
    assert r.outcomes == {"slow": "failed", "after": "blocked"}
    assert r.records["slow"].error.type == "TimeoutError"
    assert T.CooperativeSlowNode.exited.wait(5.0), "cancelled node did not stop"


def test_process_node_timeout_kills_the_child():
    g = AnalysisGraph([NodeSpec("sleepy", T.SleepyProcessNode, timeout_s=3.0)])
    t0 = time.monotonic()
    r = Engine(g).run(model())
    # killed at ~3 s instead of sleeping 60 s (generous bound for spawn start-up)
    assert time.monotonic() - t0 < 20.0
    assert r.outcomes == {"sleepy": "failed"}
    assert r.records["sleepy"].error.type == "TimeoutError"


def test_process_node_success():
    r = Engine(AnalysisGraph([NodeSpec("sq", T.SquareProcessNode)])).run(model())
    rec = r.records["sq"]
    assert r.ok and rec.outputs == {"value": 1.6 * 1.6}
    assert rec.warnings == ["computed in a child process"]


def test_cancellation():
    T.CooperativeSlowNode.started.clear()
    T.CooperativeSlowNode.exited.clear()
    g = AnalysisGraph(
        [
            NodeSpec("slow", T.CooperativeSlowNode),
            NodeSpec("after", T.DownstreamNode, inputs={"source": "slow"}),
        ]
    )
    cancel = threading.Event()
    e = Engine(g)
    out = {}
    th = threading.Thread(target=lambda: out.setdefault("r", e.run(model(), cancel=cancel)))
    th.start()
    assert T.CooperativeSlowNode.started.wait(10)
    cancel.set()
    th.join(10)
    assert not th.is_alive()
    assert out["r"].outcomes == {"slow": "cancelled", "after": "cancelled"}
    assert T.CooperativeSlowNode.exited.wait(5)
    assert e.status(model())["slow"].state == "stale"  # cancellation is not a failure


# --- persistence, concurrency, seeds, solvers, events -------------------------------------
def test_persistence_across_engine_restarts(tmp_path):
    p = Project.create(tmp_path / "proj", "graph test")
    Engine.for_project(p, base_graph()).run(model())
    T.COUNTS.clear()
    e2 = Engine.for_project(Project.open(p.root), base_graph())
    assert {s.state for s in e2.status(model()).values()} == {"fresh"}
    r = e2.run(model())
    assert r.executed == [] and T.COUNTS == {}
    # explanations survive restarts too (via the persisted heads ref)
    st = Engine.for_project(Project.open(p.root), base_graph()).status(model(tip_y="6 m"))
    assert st["planform"].reasons[0].paths == [
        "/geometry/wings/main_wing/sections/1/leading_edge/1"
    ]


def test_independent_nodes_run_in_parallel():
    T.BarrierNode.barrier = threading.Barrier(4)
    g = AnalysisGraph([NodeSpec(f"b{i}", T.BarrierNode, settings={"i": i}) for i in range(4)])
    r = Engine(g, max_workers=4).run(model())
    assert r.ok  # the barrier releases only if all 4 ran at the same time


def test_concurrent_engines_share_a_project_store(tmp_path):
    p = Project.create(tmp_path / "proj", "concurrency")
    reports, errors = [], []

    def go(tip):
        try:
            reports.append(Engine.for_project(p, base_graph()).run(model(tip_y=tip)))
        except BaseException as ex:  # pragma: no cover
            errors.append(ex)

    ths = [threading.Thread(target=go, args=(f"{5 + i % 2} m",)) for i in range(6)]
    for t in ths:
        t.start()
    for t in ths:
        t.join()
    assert errors == [] and all(r.ok for r in reports)
    e = Engine.for_project(p, base_graph())
    for tip in ("5 m", "6 m"):
        assert {s.state for s in e.status(model(tip_y=tip)).values()} == {"fresh"}


def test_seeds_are_deterministic_and_scheduling_independent():
    g = AnalysisGraph([NodeSpec(f"s{i}", T.SeededNode) for i in range(6)])
    a = Engine(g, base_seed=7, max_workers=1).run(model())
    b = Engine(g, base_seed=7, max_workers=6).run(model())
    c = Engine(g, base_seed=8).run(model())
    va = {n: r.outputs["value"] for n, r in a.records.items()}
    assert va == {n: r.outputs["value"] for n, r in b.records.items()}
    assert va != {n: r.outputs["value"] for n, r in c.records.items()}
    assert len(set(va.values())) == 6  # per-node streams differ
    assert a.records["s0"].key != c.records["s0"].key


class FakeSolvers:
    def __init__(self, version="1.0", available=True):
        self.version, self.available = version, available

    def resolve(self, capability, preferred):
        if not self.available:
            raise SolverUnavailableError("not installed")
        return ResolvedSolver(SolverIdentity("fake", self.version), adapter=lambda: 0.5)


def test_solver_identity_in_key_and_unavailable_blocks():
    g = AnalysisGraph(
        [
            NodeSpec("aero", T.SolverNode),
            NodeSpec("after", T.DownstreamNode, inputs={"source": "aero"}),
        ]
    )
    store = MemoryStore()
    r = Engine(g, store, solvers=FakeSolvers()).run(model())
    rec = r.records["aero"]
    assert rec.solver == SolverIdentity("fake", "1.0") and rec.provenance == "solver_output"
    st = Engine(g, store, solvers=FakeSolvers("1.1")).status(model())
    assert st["aero"].reasons[0].kind == "solver" and st["after"].state == "stale"
    r = Engine(g, store, solvers=FakeSolvers(available=False)).run(model())
    assert r.outcomes == {"aero": "unavailable", "after": "blocked"}


def test_events_order_and_validity_flags():
    events = []
    g = AnalysisGraph([NodeSpec("dom", T.DomainNode, settings={"condition": "cruise"})])
    r = Engine(g, on_event=events.append).run(model())
    assert [e.kind for e in events] == ["stale", "started", "finished"]
    [flag] = r.records["dom"].validity
    assert flag.parameter == "true_airspeed" and flag.domain_max == 50.0
    assert flag.value == pytest.approx(120 * 1852 / 3600)
    events.clear()
    store = MemoryStore()
    Engine(g, store).run(model())
    eng = Engine(g, store, on_event=events.append)
    eng.run(model())
    assert [e.kind for e in events] == ["cached"]


def test_key_covers_only_matched_slices():
    """Adding an unrelated wing changes no key; adding the read wing's data does."""
    e = Engine(base_graph())
    k0, _ = e.compute_inputs(model())
    d = example_aircraft_dict()
    d["geometry"]["wings"]["canard"] = copy.deepcopy(d["geometry"]["wings"]["htail"])
    d["geometry"]["wings"]["canard"]["role"] = "canard"
    d["geometry"]["wings"]["canard"]["control_surfaces"] = {}
    k1, _ = e.compute_inputs(Aircraft.model_validate(d))
    assert {n: v.key for n, v in k0.items()} == {n: v.key for n, v in k1.items()}


def test_workdir_under_project_and_removed_after_success(tmp_path):
    p = Project.create(tmp_path / "proj", "workdir")
    T.WorkdirNode.used.clear()
    r = Engine.for_project(p, AnalysisGraph([NodeSpec("w", T.WorkdirNode)])).run(model())
    assert r.ok
    [wd] = T.WorkdirNode.used
    assert wd.parent == p.root / "runs" and not wd.exists()
    r = Engine(AnalysisGraph([NodeSpec("w", T.WorkdirNode)])).run(model())
    assert r.records["w"].error.type == "RuntimeError"  # no workdir configured


def test_duplicate_type_id_rejected_and_implementation_in_key():
    class Orig(AnalysisNode):
        type_id = "test.dup_original"
        version = "1"
        produces = T.ValueOut

        def run(self, ctx):
            return T.ValueOut(value=1.0)

    class Imposter(AnalysisNode):
        type_id = "test.dup_original"
        version = "1"
        produces = T.ValueOut

        def run(self, ctx):
            return T.ValueOut(value=2.0)

    AnalysisGraph([NodeSpec("a", Orig)])
    with pytest.raises(GraphError, match="already declared"):
        AnalysisGraph([NodeSpec("b", Imposter)])
    # a subclass inheriting the type_id is a distinct implementation with its own key
    sub = type("OrigTweaked", (Orig,), {})
    k = [
        Engine(AnalysisGraph([NodeSpec("n", c)])).compute_inputs(model())[0]["n"].key
        for c in (Orig, sub)
    ]
    assert k[0] != k[1]
    assert Orig._impl["class"].endswith("Orig") and len(Orig._impl["code"]) == 64


def test_unvalidated_mapping_is_validated_at_the_engine_boundary():
    d = example_aircraft_dict()  # unit strings such as "80 kg"
    e = Engine(base_graph())
    assert e.compute_inputs(d)[0]["mass"].key == e.compute_inputs(model())[0]["mass"].key
    d["mass"]["items"]["pilot"]["mass"] = "80 furlong"
    with pytest.raises(ValueError):
        e.compute_inputs(d)


def test_heads_ref_is_merged_not_overwritten(tmp_path):
    from aeroforge.project import ResultStore

    s = ResultStore(tmp_path / "results")
    s.set_ref("graph.default.heads", {"heads": {"a": "1"}})
    s.update_ref("graph.default.heads", lambda d: {"heads": {**d["heads"], "b": "2"}})
    assert s.get_ref("graph.default.heads") == {"heads": {"a": "1", "b": "2"}}
