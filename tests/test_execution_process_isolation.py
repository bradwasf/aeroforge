"""Nodes run in their own process when they have a resource limit, and every node does when a
memory budget is set (``Engine(memory_budget_bytes=...)``). Their inputs and outputs then cross
a process boundary by pickle, so a real template graph must give the same results, under the
same keys, as the in-thread run (review B1 of the performance-benchmark removal).

The run-time ``Estimate_<unit>`` classes of :mod:`aeroforge.analyses.accuracy` are built with
pydantic ``create_model`` and cannot be found by name; they pickle through ``__reduce__``.
"""

from __future__ import annotations

import pickle
import sys
from pathlib import Path
from typing import Annotated

import pytest
from pydantic import BaseModel

from aeroforge.analyses.accuracy import estimate, estimate_type
from aeroforge.graph import AnalysisGraph, AnalysisNode, Engine, MemoryStore, NodeSpec
from aeroforge.model.quantity import Q
from aeroforge.service import AeroForgeService
from aeroforge.solvers.aero import avl

ROOT = Path(__file__).resolve().parents[1]
GiB = 1024**3


@pytest.mark.parametrize("unit", ["kg", "1", "m/s", "N*m", "kg*m^2"])
def test_estimate_instances_pickle_to_an_equal_instance_of_the_same_class(unit):
    e = estimate(unit, 3.25, numerical_error=-0.1, method="m", model_uncertainty=0.05,
                 basis="source", validity="outside_domain", mc=[1.0, 2.0, 4.0], notes=["n"])
    for proto in range(2, pickle.HIGHEST_PROTOCOL + 1):
        b = pickle.loads(pickle.dumps(e, protocol=proto))
        assert type(b) is type(e) is estimate_type(unit)
        assert b == e and b.model_dump() == e.model_dump()
        assert b.model_fields_set == e.model_fields_set
    # the pickling hook adds nothing to what the graph hashes or stores
    assert "estimate_unit" not in e.model_dump()
    assert "estimate_unit" not in str(type(e).model_json_schema())


def _navion_run(settings: dict, tmp: Path) -> tuple[dict, dict]:
    sys.path.insert(0, str(ROOT / "data" / "reference" / "navion"))
    try:
        import build_model
    finally:
        sys.path.pop(0)
    svc = AeroForgeService(home=tmp / "home")
    me = svc.local_session()
    if settings:
        svc.update_settings(settings, by=me)
    pid = svc.create_project("n", model=build_model.build(), template="auto", by=me)["id"]
    job = svc.run_analyses(pid, by=me, wait=True, timeout=1800)
    return job, {r["node"]: r for r in svc.get_results(pid)["results"]}


@pytest.fixture(scope="module")
def unlimited(tmp_path_factory):
    job, res = _navion_run({}, tmp_path_factory.mktemp("unlimited"))
    assert job["state"] == "completed" and job["result"]["ok"], job
    return job, res


# the Navion template graph runs AVL: without a supported AVL build its AVL nodes fail in
# every run, so the comparison below would test nothing (as for the other AVL tests)
needs_avl = pytest.mark.skipif(not avl.AvlAdapter().detect().available,
                               reason="no supported AVL build (scripts/build_avl.sh)")


@needs_avl
@pytest.mark.parametrize("settings", [
    {"memory_budget_bytes": 16 * GiB},  # 4 GiB per node at the default max_workers = 4
    {"node_memory_bytes": 4 * GiB},
], ids=["memory_budget", "node_memory"])
def test_template_graph_under_memory_limits_matches_the_unlimited_run(unlimited, settings,
                                                                     tmp_path):
    base_job, base = unlimited
    job, res = _navion_run({"max_workers": 4, **settings}, tmp_path)
    r = job["result"]
    assert job["state"] == "completed" and r["ok"], job
    assert r["failed"] == [] and r["blocked"] == []
    assert sorted(r["executed"]) == sorted(base_job["result"]["executed"])
    assert set(res) == set(base)
    for node, a in base.items():
        b = res[node]
        assert (b["state"], b["key"]) == (a["state"], a["key"]), node
        assert b["outputs"] == a["outputs"] and b["quantities"] == a["quantities"], node
    # the nodes really ran in their own processes, Estimate outputs included
    ran = [n for n in base if base[n]["state"] == "fresh"]
    assert ran
    assert any("own process to enforce" in w for n in ran for w in res[n]["warnings"])


def test_a_node_class_defined_in_a_function_fails_cleanly_under_a_budget():
    class Out(BaseModel):
        x: Annotated[float, Q("1")]

    class Local(AnalysisNode):
        type_id = "test.local_class"
        version = "1"
        produces = Out

        def run(self, ctx):  # pragma: no cover - never reached: it cannot be pickled
            return Out(x=1.0)

    eng = Engine(AnalysisGraph([NodeSpec("l", Local)]), MemoryStore(), model_loader=None,
                 max_workers=2, memory_budget_bytes=2 * GiB)
    rep = eng.run({})
    assert rep.outcomes["l"] == "failed"
    err = rep.records["l"].error
    assert err.type == "AttributeError" and "local object" in err.message
