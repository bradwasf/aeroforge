"""Independent verification: engine execution semantics.

Failure / timeout / cancellation → ``blocked`` propagation, no stale serving, parallel
correctness, process isolation and kill behaviour, persistence across restarts, and record
integrity (the stored ``inputs``/``input_hash`` must describe what the node actually saw).
"""

from __future__ import annotations

import copy
import itertools
import multiprocessing
import threading
import time
from pathlib import Path

import _verify_graph_nodes as V
import pytest

from aeroforge.graph import AnalysisGraph, AnalysisNode, Engine, NodeSpec
from aeroforge.model import Aircraft
from aeroforge.model.canonical import sha256_hex
from aeroforge.project import Project
from aeroforge.project.results import CorruptResultError
from aeroforge.testing import example_aircraft_dict

CANON = Aircraft.model_validate(example_aircraft_dict()).model_dump(mode="json")


def with_pilot(mass: float) -> dict:
    m = copy.deepcopy(CANON)
    m["mass"]["items"]["pilot"]["mass"] = mass
    return m


class FailsAbove100(AnalysisNode):
    type_id = "verify.fails_above_100"
    version = "1"
    reads = ("/mass/items/pilot/mass",)
    produces = V.Val

    def run(self, ctx):
        m = ctx.read("/mass/items/pilot/mass")
        if m > 100.0:
            raise ValueError("pilot too heavy for this toy model")
        return V.Val(value=m)


# --- failure propagation and no stale serving -------------------------------------------
def test_failure_blocks_all_descendants_and_never_serves_previous_result():
    g = AnalysisGraph(
        [
            NodeSpec("n", FailsAbove100),
            NodeSpec("d1", V.Plus1, inputs={"src": "n"}),
            NodeSpec("d2", V.Plus1, inputs={"src": "d1"}),
            NodeSpec("indep", V.Const),
        ]
    )
    eng = Engine(g)
    ok = eng.run(with_pilot(80.0))
    assert ok.ok and ok.records["d2"].outputs == {"value": 82.0}

    bad = eng.run(with_pilot(120.0))
    assert bad.outcomes == {"n": "failed", "d1": "blocked", "d2": "blocked", "indep": "cached"}
    assert bad.blocked_by == {"d1": ["n"], "d2": ["d1"]}
    assert "d1" not in bad.records and "d2" not in bad.records
    for name in ("n", "d1", "d2"):
        assert eng.result(with_pilot(120.0), name) is None  # never the 80 kg result
    st = eng.status(with_pilot(120.0))
    assert st["n"].state == "failed" and st["d1"].state == "stale"
    # going back to the old model reuses everything
    again = eng.run(with_pilot(80.0))
    assert set(again.outcomes.values()) == {"cached"}


def test_non_finite_output_is_a_failure_not_a_result():
    rep = Engine(AnalysisGraph([NodeSpec("x", V.NaNOut)])).run(CANON)
    assert rep.outcomes["x"] == "failed"
    assert rep.records["x"].outputs is None


_FLAKY_CALLS = itertools.count()


def test_failure_record_is_retried_not_cached():
    # The call counter is a module-level ``itertools.count`` declared as ``runtime_state``
    # (the documented route for run-time state that does not affect outputs). Undeclared,
    # it would enter the cache key: key schema /3 hashes closure values, class attributes
    # and referenced globals by value, so every run would get a new key (fix round 3, R1/R2).
    class Flaky(AnalysisNode):
        type_id = "verify.flaky"
        version = "1"
        produces = V.Val
        runtime_state = frozenset({"_FLAKY_CALLS"})

        def run(self, ctx):
            if next(_FLAKY_CALLS) == 0:
                raise RuntimeError("transient")
            return V.Val(value=5.0)

    eng = Engine(AnalysisGraph([NodeSpec("f", Flaky)]))
    assert eng.run(CANON).outcomes["f"] == "failed"
    assert eng.run(CANON).outcomes["f"] == "executed"
    assert eng.run(CANON).outcomes["f"] == "cached"


# --- timeout / cancellation --------------------------------------------------------------
def _children_named(prefix: str) -> list:
    return [p for p in multiprocessing.active_children() if p.name.startswith(prefix)]


def test_process_timeout_kills_child_and_blocks_downstream():
    g = AnalysisGraph(
        [
            NodeSpec("hang", V.HangProcess, timeout_s=1.0),
            NodeSpec("after", V.Plus1, inputs={"src": "hang"}),
        ]
    )
    # The timeout starts in the worker, after graph preparation (#280). Check
    # the recorded interval including spawn, and time the return independently
    # from the first started event so a delay after failure is still caught.
    started = []

    def observe(event):
        if event.kind == "started" and event.node == "hang":
            started.append(time.monotonic())

    rep = Engine(g, on_event=observe).run(CANON)
    finished = time.monotonic()
    assert rep.outcomes == {"hang": "failed", "after": "blocked"}
    record = rep.records["hang"]
    assert record.error.type == "TimeoutError"
    assert 1.0 <= record.wall_time_s < 15.0
    assert len(started) == 1 and finished - started[0] < 15.0
    deadline = time.monotonic() + 5.0
    while _children_named("aeroforge-node-hang") and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not _children_named("aeroforge-node-hang")


def test_cancel_kills_process_nodes_and_marks_unfinished_cancelled():
    g = AnalysisGraph(
        [
            NodeSpec("hang", V.HangProcess),
            NodeSpec("after", V.Plus1, inputs={"src": "hang"}),
        ]
    )
    cancel = threading.Event()
    threading.Timer(1.5, cancel.set).start()
    rep = Engine(g).run(CANON, cancel=cancel)
    assert rep.outcomes == {"hang": "cancelled", "after": "cancelled"}
    deadline = time.monotonic() + 5.0
    while _children_named("aeroforge-node-hang") and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not _children_named("aeroforge-node-hang")
    # nothing was stored for the cancelled key
    eng = Engine(g)
    assert eng.result(CANON, "hang") is None


# --- process executor --------------------------------------------------------------------
def test_process_crash_and_exception_are_structured_failures():
    rep = Engine(
        AnalysisGraph([NodeSpec("crash", V.CrashProcess), NodeSpec("raise", V.RaiseInProcess)])
    ).run(CANON)
    assert rep.outcomes == {"crash": "failed", "raise": "failed"}
    assert "exited with code 7" in rep.records["crash"].error.message
    assert rep.records["raise"].error.type == "KeyError"
    assert "missing-thing" in rep.records["raise"].error.traceback


def test_process_node_sees_same_slice_as_thread_node():
    rep = Engine(AnalysisGraph([NodeSpec("p", V.PilotMassProcess)])).run(with_pilot(77.0))
    assert rep.ok and rep.records["p"].outputs == {"value": 231.0}


# --- parallel execution correctness ------------------------------------------------------
def test_parallel_results_equal_sequential_and_are_schedule_independent():
    specs = [NodeSpec(f"s{i}", V.Seeded) for i in range(16)]
    specs += [NodeSpec(f"p{i}", V.Plus1, inputs={"src": f"s{i}"}) for i in range(16)]
    outs = []
    for workers in (1, 3, 8):
        rep = Engine(AnalysisGraph(specs), base_seed=1234, max_workers=workers).run(CANON)
        assert rep.ok
        outs.append({n: r.outputs for n, r in rep.records.items()})
    assert outs[0] == outs[1] == outs[2]
    vals = [outs[0][f"s{i}"]["value"] for i in range(16)]
    assert len(set(vals)) == 16  # per-node streams are distinct
    for i in range(16):
        assert outs[0][f"p{i}"]["value"] == pytest.approx(vals[i] + 1.0, rel=0, abs=0)


def test_targets_run_only_ancestors():
    g = AnalysisGraph(
        [
            NodeSpec("a", V.Const),
            NodeSpec("b", V.Plus1, inputs={"src": "a"}),
            NodeSpec("c", FailsAbove100),
        ]
    )
    rep = Engine(g).run(CANON, targets=["b"])
    assert set(rep.outcomes) == {"a", "b"}


# --- persistence across restarts ---------------------------------------------------------
def _graph():
    return AnalysisGraph(
        [NodeSpec("m", V.ReadPilotMass), NodeSpec("p", V.Plus1, inputs={"src": "m"})]
    )


def test_results_persist_across_restart(tmp_path: Path):
    proj = Project.create(tmp_path / "proj", "p")
    r1 = Engine.for_project(proj, _graph()).run(CANON)
    assert r1.executed == ["m", "p"]
    # "restart": new Project and Engine objects on the same directory
    proj2 = Project.open(tmp_path / "proj")
    r2 = Engine.for_project(proj2, _graph()).run(CANON)
    assert r2.cached == ["m", "p"]
    assert r2.records["p"].outputs == r1.records["p"].outputs
    st = Engine.for_project(proj2, _graph()).status(with_pilot(90.0))
    assert st["m"].reasons[0].kind == "model_changed"
    assert st["m"].reasons[0].paths == ["/mass/items/pilot/mass"]


def test_tampered_result_is_never_served(tmp_path: Path):
    proj = Project.create(tmp_path / "proj", "p")
    rep = Engine.for_project(proj, _graph()).run(CANON)
    key = rep.records["m"].key
    f = tmp_path / "proj" / "results" / key[:2] / f"{key}.json"
    f.write_bytes(f.read_bytes().replace(b'"value":80.0', b'"value":81.0'))
    with pytest.raises(CorruptResultError):
        Engine.for_project(Project.open(tmp_path / "proj"), _graph()).run(CANON)


# --- record integrity ----------------------------------------------------------------------
def test_record_inputs_cannot_be_altered_by_node():
    rep = Engine(AnalysisGraph([NodeSpec("x", V.MutatesReadSlice)])).run(CANON)
    rec = rep.records["x"]
    assert sha256_hex(rec.inputs) == rec.key
    assert rec.inputs["reads"]["/mass/items/pilot"]["/mass/items/pilot"]["mass"] == 80.0


def test_consumers_cannot_corrupt_shared_upstream_outputs():
    g = AnalysisGraph(
        [
            NodeSpec("up", V.Up),
            NodeSpec("a_mut", V.MutatesUpstream),
            NodeSpec("b_read", V.ReadsUpstream),
        ]
    )
    rep = Engine(g, max_workers=1).run(CANON)  # a_mut runs before b_read (sorted order)
    assert rep.records["up"].outputs == {"value": 80.0}
    assert rep.records["b_read"].outputs == {"value": 80.0}
