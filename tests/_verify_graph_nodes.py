"""TEST-ONLY nodes and helpers for the independent verification suites
(``verify_graph_*.py``, ``verify_model_*.py``).

Kept in an importable module (leading underscore so pytest does not collect it) so that
``executor = "process"`` nodes and multiprocessing helpers can be unpickled in spawned
children. Not discipline analyses; never ship as features.
"""

from __future__ import annotations

import os
import time
from typing import Annotated

from pydantic import BaseModel

from aeroforge.graph import AnalysisNode, NodeContext
from aeroforge.model.quantity import Q


class Val(BaseModel):
    value: Annotated[float, Q("1")]


class Const(AnalysisNode):
    """No reads, no needs: output depends only on settings."""

    type_id = "verify.const"
    version = "1"
    produces = Val

    def run(self, ctx: NodeContext) -> Val:
        return Val(value=float(ctx.settings.get("v", 1.0)))


class ReadPilotMass(AnalysisNode):
    type_id = "verify.pilot_mass"
    version = "1"
    reads = ("/mass/items/pilot/mass",)
    produces = Val

    def run(self, ctx: NodeContext) -> Val:
        return Val(value=ctx.read("/mass/items/pilot/mass"))


class MutatesReadSlice(AnalysisNode):
    """Mutates the dict returned by ``ctx.read`` (a plausible bug in real node code)."""

    type_id = "verify.mutates_read"
    version = "1"
    reads = ("/mass/items/pilot",)
    produces = Val

    def run(self, ctx: NodeContext) -> Val:
        item = ctx.read("/mass/items/pilot")
        item["mass"] = item["mass"] * 2.0  # e.g. "apply a load factor in place"
        return Val(value=item["mass"])


class Up(AnalysisNode):
    type_id = "verify.up"
    version = "1"
    reads = ("/mass/items/pilot/mass",)
    produces = Val

    def run(self, ctx: NodeContext) -> Val:
        return Val(value=ctx.read("/mass/items/pilot/mass"))


class MutatesUpstream(AnalysisNode):
    """Mutates the upstream output object it receives."""

    type_id = "verify.mutates_upstream"
    version = "1"
    needs = ("up",)
    produces = Val

    def run(self, ctx: NodeContext) -> Val:
        u = ctx.input("up")
        u.value = u.value + 1000.0
        return Val(value=u.value)


class ReadsUpstream(AnalysisNode):
    type_id = "verify.reads_upstream"
    version = "1"
    needs = ("up",)
    produces = Val

    def run(self, ctx: NodeContext) -> Val:
        time.sleep(0.05)  # let a sibling run first
        return Val(value=ctx.input("up").value)


class Plus1(AnalysisNode):
    type_id = "verify.plus1"
    version = "1"
    needs = ("src",)
    produces = Val

    def run(self, ctx: NodeContext) -> Val:
        return Val(value=ctx.input("src").value + 1.0)


class Seeded(AnalysisNode):
    type_id = "verify.seeded"
    version = "1"
    produces = Val
    uses_seed = True

    def run(self, ctx: NodeContext) -> Val:
        import random

        return Val(value=random.Random(ctx.seed).random())


class Boom(AnalysisNode):
    type_id = "verify.boom"
    version = "1"
    produces = Val

    def run(self, ctx: NodeContext) -> Val:
        raise ZeroDivisionError("boom")


class NaNOut(AnalysisNode):
    type_id = "verify.nan"
    version = "1"
    produces = Val

    def run(self, ctx: NodeContext) -> Val:
        return {"value": float("nan")}  # type: ignore[return-value]


class CrashProcess(AnalysisNode):
    """Hard-exits its child process (simulates a segfaulting native solver)."""

    type_id = "verify.crash_process"
    version = "1"
    produces = Val
    executor = "process"

    def run(self, ctx: NodeContext) -> Val:
        os._exit(7)


class RaiseInProcess(AnalysisNode):
    type_id = "verify.raise_process"
    version = "1"
    produces = Val
    executor = "process"

    def run(self, ctx: NodeContext) -> Val:
        raise KeyError("missing-thing")


class HangProcess(AnalysisNode):
    type_id = "verify.hang_process"
    version = "1"
    produces = Val
    executor = "process"

    def run(self, ctx: NodeContext) -> Val:
        time.sleep(120)
        return Val(value=0.0)


class PilotMassProcess(AnalysisNode):
    type_id = "verify.pilot_mass_process"
    version = "1"
    reads = ("/mass/items/pilot/mass",)
    produces = Val
    executor = "process"

    def run(self, ctx: NodeContext) -> Val:
        return Val(value=ctx.read("/mass/items/pilot/mass") * 3.0)


# --- multiprocessing helpers for the revision-store CAS race test ------------------------
def cas_commit_worker(root: str, parent: str, idx: int, barrier, q) -> None:  # pragma: no cover
    """Commit a distinct model with an explicit ``parent`` after all workers are ready."""
    from aeroforge.project import Project
    from aeroforge.project.store import HeadConflictError
    from aeroforge.testing import example_aircraft_dict

    p = Project.open(root)
    d = example_aircraft_dict()
    d["meta"]["name"] = f"writer-{idx}"
    barrier.wait(timeout=30)
    try:
        rev = p.commit(d, author=f"w{idx}", author_kind="human", message="race", parent=parent)
        q.put(("ok", idx, rev.id))
    except HeadConflictError:
        q.put(("conflict", idx, None))
    except Exception as e:  # report anything unexpected
        q.put(("error", idx, f"{type(e).__name__}: {e}"))


def chain_commit_worker(root: str, idx: int, n: int, barrier, q) -> None:  # pragma: no cover
    """Commit ``n`` revisions on top of whatever the head is (parent='head')."""
    from aeroforge.project import Project
    from aeroforge.testing import example_aircraft_dict

    p = Project.open(root)
    barrier.wait(timeout=30)
    ids = []
    for k in range(n):
        d = example_aircraft_dict()
        d["meta"]["name"] = f"chain-{idx}-{k}"
        ids.append(p.commit(d, author=f"w{idx}", author_kind="human", message="chain").id)
    q.put(ids)


def hash_in_child(doc_json: str) -> str:  # pragma: no cover
    import json

    from aeroforge.model.canonical import sha256_hex

    return sha256_hex(json.loads(doc_json))


# --- re-check of the fix round: multi-process heads-ref stress (spawned children) ----------
def heads_stress_worker(results_root: str, wid: int, runs: int, barrier) -> None:
    """Runs ``runs`` engines against one shared persistent store, each with a node name
    unique to this worker, all under graph_id "stress". Every name must end up in heads."""
    from pathlib import Path

    from aeroforge.graph import AnalysisGraph, Engine, NodeSpec
    from aeroforge.project import ResultStore
    from aeroforge.testing import example_aircraft_dict

    store = ResultStore(Path(results_root))
    barrier.wait()
    for i in range(runs):
        g = AnalysisGraph([NodeSpec(f"w{wid}_{i}", Const, settings={"v": float(wid * 1000 + i)})])
        rep = Engine(g, store, graph_id="stress").run(example_aircraft_dict())
        assert rep.ok
