"""TEST-ONLY toy analysis nodes for exercising the graph engine.

These are not discipline analyses and must not be shipped as product features. They live in
an importable module (not a test file) so ``executor = "process"`` nodes can be unpickled in
spawned child processes.
"""

from __future__ import annotations

import collections
import threading
import time
from typing import Annotated, ClassVar

from pydantic import BaseModel

from aeroforge.graph import AnalysisNode, NodeContext
from aeroforge.model import Wing, planform_area, span
from aeroforge.model.quantity import Q

COUNTS: collections.Counter[str] = collections.Counter()
_LOCK = threading.Lock()
#: Test instrumentation that the nodes' code references (through ``bump``) but that never
#: affects outputs: declared as ``runtime_state`` so it is not hashed into cache keys.
RUNTIME_STATE = frozenset({"COUNTS", "_LOCK"})


def bump(name: str) -> None:
    with _LOCK:
        COUNTS[name] += 1


class PlanformOut(BaseModel):
    area: Annotated[float, Q("m^2")]
    span: Annotated[float, Q("m")]


class PlanformNode(AnalysisNode):
    """Planform of one wing, selected by the ``wing`` setting."""

    type_id = "test.planform"
    runtime_state = RUNTIME_STATE
    version = "1"
    reads = ("/geometry/wings/{wing}",)
    produces = PlanformOut
    fidelity = "empirical"

    def run(self, ctx: NodeContext) -> PlanformOut:
        bump("planform")
        w = Wing.model_validate(ctx.read(f"/geometry/wings/{ctx.settings['wing']}"))
        return PlanformOut(area=planform_area(w), span=span(w))


class MassOut(BaseModel):
    total: Annotated[float, Q("kg")]


class MassNode(AnalysisNode):
    type_id = "test.mass_sum"
    runtime_state = RUNTIME_STATE
    version = "1"
    reads = ("/mass/items/*/mass",)
    produces = MassOut

    def run(self, ctx: NodeContext) -> MassOut:
        bump("mass")
        return MassOut(total=sum(ctx.match("/mass/items/*/mass").values()))


class LoadingOut(BaseModel):
    wing_loading: Annotated[float, Q("kg/m^2")]


class LoadingNode(AnalysisNode):
    type_id = "test.wing_loading"
    runtime_state = RUNTIME_STATE
    version = "1"
    needs = ("planform", "mass")
    produces = LoadingOut

    def run(self, ctx: NodeContext) -> LoadingOut:
        bump("loading")
        return LoadingOut(wing_loading=ctx.input("mass").total / ctx.input("planform").area)


class PowerOut(BaseModel):
    total_power: Annotated[float, Q("W")]


class PowerNode(AnalysisNode):
    type_id = "test.power_sum"
    runtime_state = RUNTIME_STATE
    version = "1"
    reads = ("/propulsion/engines",)
    produces = PowerOut

    def run(self, ctx: NodeContext) -> PowerOut:
        bump("power")
        engines = ctx.read("/propulsion/engines")
        return PowerOut(total_power=sum(e.get("max_power", 0.0) for e in engines.values()))


class ValueOut(BaseModel):
    value: Annotated[float, Q("1")]


class FailingNode(AnalysisNode):
    type_id = "test.failing"
    runtime_state = RUNTIME_STATE
    version = "1"
    reads = ("/meta/name",)
    produces = ValueOut

    def run(self, ctx: NodeContext) -> ValueOut:
        bump("failing")
        raise ArithmeticError("deliberate failure")


class DownstreamNode(AnalysisNode):
    type_id = "test.downstream"
    runtime_state = RUNTIME_STATE
    version = "1"
    needs = ("source",)
    produces = ValueOut

    def run(self, ctx: NodeContext) -> ValueOut:
        bump("downstream")
        return ValueOut(value=1.0)


class CooperativeSlowNode(AnalysisNode):
    """Polls for cancellation; ``EVENTS['slow_exited']`` is set when it returns."""

    type_id = "test.slow"
    version = "1"
    produces = ValueOut
    runtime_state = RUNTIME_STATE | {"exited", "started"}
    exited = threading.Event()
    started = threading.Event()

    def run(self, ctx: NodeContext) -> ValueOut:
        bump("slow")
        type(self).started.set()
        try:
            for _ in range(2000):  # at most ~20 s
                ctx.check_cancelled()
                time.sleep(0.01)
            return ValueOut(value=0.0)
        finally:
            type(self).exited.set()


class SleepyProcessNode(AnalysisNode):
    """Non-cooperative: sleeps far beyond any test timeout; must be killed."""

    type_id = "test.sleepy_process"
    runtime_state = RUNTIME_STATE
    version = "1"
    produces = ValueOut
    executor = "process"

    def run(self, ctx: NodeContext) -> ValueOut:
        time.sleep(60)
        return ValueOut(value=0.0)


class SquareProcessNode(AnalysisNode):
    """Runs in a child process; squares the main-wing root chord."""

    type_id = "test.square_process"
    runtime_state = RUNTIME_STATE
    version = "1"
    reads = ("/geometry/wings/main_wing/sections/0/chord",)
    produces = ValueOut
    executor = "process"

    def run(self, ctx: NodeContext) -> ValueOut:
        c = ctx.read("/geometry/wings/main_wing/sections/0/chord")
        ctx.warn("computed in a child process")
        return ValueOut(value=c * c)


class SeededNode(AnalysisNode):
    type_id = "test.seeded"
    runtime_state = RUNTIME_STATE
    version = "1"
    produces = ValueOut
    uses_seed = True

    def run(self, ctx: NodeContext) -> ValueOut:
        import random

        return ValueOut(value=random.Random(ctx.seed).random())


class SneakyNode(AnalysisNode):
    """Reads outside its declaration."""

    type_id = "test.sneaky"
    runtime_state = RUNTIME_STATE
    version = "1"
    reads = ("/meta/name",)
    produces = ValueOut

    def run(self, ctx: NodeContext) -> ValueOut:
        ctx.read("/mass/items")
        return ValueOut(value=0.0)


class DomainNode(AnalysisNode):
    """Flags a cruise speed outside a declared validity domain."""

    type_id = "test.domain"
    runtime_state = RUNTIME_STATE
    version = "1"
    reads = ("/operating_conditions/{condition}/true_airspeed",)
    produces = ValueOut

    def run(self, ctx: NodeContext) -> ValueOut:
        v = ctx.read(f"/operating_conditions/{ctx.settings['condition']}/true_airspeed")
        ctx.flag_domain("true_airspeed", v, 0.0, 50.0)
        return ValueOut(value=v)


class BarrierNode(AnalysisNode):
    """Succeeds only if ``PARTIES`` instances run concurrently (barrier rendezvous)."""

    type_id = "test.barrier"
    runtime_state = RUNTIME_STATE
    version = "1"
    produces = ValueOut
    barrier: threading.Barrier | None = None

    def run(self, ctx: NodeContext) -> ValueOut:
        assert type(self).barrier is not None
        type(self).barrier.wait(timeout=10)
        return ValueOut(value=float(ctx.settings["i"]))


class SolverOut(BaseModel):
    cl: Annotated[float, Q("1")]


class SolverNode(AnalysisNode):
    type_id = "test.solver_backed"
    runtime_state = RUNTIME_STATE
    version = "1"
    reads = ("/meta/name",)
    produces = SolverOut
    solver = "test.capability"

    def run(self, ctx: NodeContext) -> SolverOut:
        bump("solver")
        assert ctx.solver is not None
        return SolverOut(cl=ctx.solver.adapter())


class WorkdirNode(AnalysisNode):
    """Writes a scratch file; records the directory it used."""

    type_id = "test.workdir"
    runtime_state = RUNTIME_STATE
    version = "1"
    produces = ValueOut
    used: ClassVar[list] = []

    def run(self, ctx: NodeContext) -> ValueOut:
        (ctx.workdir / "scratch.txt").write_text("x")
        type(self).used.append(ctx.workdir)
        return ValueOut(value=1.0)
