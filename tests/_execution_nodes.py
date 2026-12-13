"""TEST-ONLY nodes for ``test_execution_limits.py`` and ``test_checkpoint.py`` (T19):
importable by spawned node processes and by restarted engine processes.

Not discipline analyses. ``MonteCarloNode`` and ``SweepNode`` are small but real
computations (a Monte Carlo mean with Welford's running variance; a Newton solve per sweep
point) so that resumed and uninterrupted runs can be compared bit for bit.
"""

from __future__ import annotations

import contextlib
import os
import subprocess
import sys
import threading
import time
from typing import Annotated

import numpy as np
import numpy.random

# attribute access, and the graph key of a node reading ``np.random`` differs before and after
# that (pre-existing key-stability defect, reported as a T19 follow-up)
from pydantic import BaseModel

from aeroforge.graph import AnalysisNode, NodeContext
from aeroforge.model.quantity import Q

U = Annotated[float, Q("1")]

#: Test instrumentation, never affects outputs: inject a crash after item ``CRASH[0]``.
CRASH: list[int | None] = [None]
RUNTIME_STATE = frozenset({"CRASH"})


class BurnOut(BaseModel):
    cpu_s: Annotated[float, Q("s")]


class BurnCPU(AnalysisNode):
    """Burns ``seconds`` of CPU time in a busy loop."""

    type_id = "test.exec.burn_cpu"
    version = "1"
    produces = BurnOut

    def run(self, ctx: NodeContext) -> BurnOut:
        t0 = time.process_time()
        x = 0
        while time.process_time() - t0 < float(ctx.settings["seconds"]):
            for _ in range(200_000):  # user time (macOS counts only user time for RLIMIT_CPU)
                x += 1
        return BurnOut(cpu_s=time.process_time() - t0)


class ProcessBurn(BurnCPU):
    """:class:`BurnCPU` with ``executor = "process"``: a node process without limits."""

    type_id = "test.exec.process_burn"
    executor = "process"


class MemOut(BaseModel):
    mib_touched: U


class EatMemory(AnalysisNode):
    """Allocates and touches ``mib`` MiB, then holds it ``hold_s`` seconds. With
    ``in_child`` the allocation happens in a grandchild process started in its own session
    (as solver subprocesses are), which writes its PID to ``pid_file``."""

    type_id = "test.exec.eat_memory"
    version = "1"
    produces = MemOut

    def run(self, ctx: NodeContext) -> MemOut:
        n = int(ctx.settings["mib"]) * 2**20
        hold = float(ctx.settings.get("hold_s", 30))
        if ctx.settings.get("in_child"):
            code = ("import os, sys, time\n"
                    "open(sys.argv[1], 'w').write(str(os.getpid()))\n"
                    f"b = bytearray({n})\n"
                    "for i in range(0, len(b), 4096): b[i] = 1\n"
                    f"time.sleep({hold})\n")
            p = subprocess.Popen([sys.executable, "-c", code, ctx.settings["pid_file"]],
                                 start_new_session=True)
            p.wait()
            return MemOut(mib_touched=float(n // 2**20))
        b = bytearray(n)
        for i in range(0, n, 4096):
            b[i] = 1
        time.sleep(hold)
        return MemOut(mib_touched=float(len(b) // 2**20))


class MCOut(BaseModel):
    n: Annotated[float, Q("1")]
    mean: U
    variance: U
    first: list[U]


class MonteCarloNode(AnalysisNode):
    """Monte Carlo estimate of E[exp(-X²)], X ~ N(0, 1) (exact value 1/√3), with Welford's
    running variance. Sample ``i`` is drawn from ``default_rng([seed, i])``, so it does not
    depend on where a run was interrupted. Checkpoints every ``every`` samples."""

    type_id = "test.exec.monte_carlo"
    version = "1"
    uses_seed = True
    produces = MCOut
    runtime_state = RUNTIME_STATE

    def run(self, ctx: NodeContext) -> MCOut:
        n, every = int(ctx.settings["n"]), int(ctx.settings["every"])
        sleep_s = float(ctx.settings.get("sleep_s", 0.0))

        def step(acc: dict, i: int) -> dict:
            if CRASH[0] is not None and i == CRASH[0]:
                raise RuntimeError(f"injected crash at sample {i}")
            x = np.random.default_rng([ctx.seed, i]).standard_normal(4)
            y = float(np.exp(-x[0] ** 2))
            k = acc["k"] + 1
            d = y - acc["mean"]
            mean = acc["mean"] + d / k
            m2 = acc["m2"] + d * (y - mean)
            first = acc["first"] if len(acc["first"]) >= 8 else np.append(acc["first"], y)
            if sleep_s:
                time.sleep(sleep_s)
            return {"k": k, "mean": mean, "m2": m2, "first": first}

        init = {"k": 0, "mean": 0.0, "m2": 0.0, "first": np.zeros(0)}
        cp = ctx.checkpoint
        if cp is None:
            acc = init
            for i in range(n):
                acc = step(acc, i)
        else:
            acc = cp.fold(n, step, init, every=every)
        return MCOut(n=float(acc["k"]), mean=acc["mean"], variance=acc["m2"] / (acc["k"] - 1),
                     first=[float(v) for v in acc["first"]])


class SweepOut(BaseModel):
    x: list[U]
    root: list[U]


class SweepNode(AnalysisNode):
    """Sweep of ``a`` over ``[a0, a1]`` (``n`` points): Newton's root of ``x³ + a·x − 1``
    from ``x = 1`` per point. Checkpoints every ``every`` points (``ctx.checkpoint.map``)."""

    type_id = "test.exec.sweep"
    version = "1"
    produces = SweepOut
    runtime_state = RUNTIME_STATE

    def run(self, ctx: NodeContext) -> SweepOut:
        a0, a1, n = float(ctx.settings["a0"]), float(ctx.settings["a1"]), int(ctx.settings["n"])
        a = np.linspace(a0, a1, n)
        sleep_s = float(ctx.settings.get("sleep_s", 0.0))

        def point(i: int) -> float:
            if CRASH[0] is not None and i == CRASH[0]:
                raise RuntimeError(f"injected crash at point {i}")
            x = 1.0
            for _ in range(60):
                x -= (x**3 + a[i] * x - 1.0) / (3 * x**2 + a[i])
            if sleep_s:
                time.sleep(sleep_s)
            return x

        roots = ctx.checkpoint.map(n, point, every=int(ctx.settings["every"]))
        return SweepOut(x=[float(v) for v in a], root=roots)


class ProbeOut(BaseModel):
    has_checkpoint: Annotated[float, Q("1")]


_PROBE_LOCK = threading.Lock()  # not runtime_state: makes the probe uncacheable


class CheckpointProbe(AnalysisNode):
    """Reports whether it was given a checkpoint (uncacheable nodes are not)."""

    type_id = "test.exec.probe"
    version = "1"
    produces = ProbeOut

    def run(self, ctx: NodeContext) -> ProbeOut:
        with _PROBE_LOCK:
            return ProbeOut(has_checkpoint=float(ctx.checkpoint is not None))


class ScaleOut(BaseModel):
    twice_mean: U


class ScaleNode(AnalysisNode):
    """Downstream of ``mc``: twice its mean. Prints to stdout (a remote worker must keep
    that off its protocol channel)."""

    type_id = "test.exec.scale"
    version = "1"
    needs = ("mc",)
    produces = ScaleOut

    def run(self, ctx: NodeContext) -> ScaleOut:
        print("scale node output on stdout", flush=True)
        return ScaleOut(twice_mean=2.0 * ctx.input("mc").mean)


class FoldOut(BaseModel):
    total: U


class DictFoldNode(AnalysisNode):
    """Folds into a dict built in non-sorted key order, then sums its values in iteration
    order: the sum depends on that order (1 + 1e16 - 1e16 + 0 is 0.0, while sorted keys
    give -1e16 + 0 + 1e16 + 1 = 1.0), so a resumed dict must keep it (review B3)."""

    type_id = "test.exec.dict_fold"
    version = "1"
    produces = FoldOut
    runtime_state = RUNTIME_STATE

    ITEMS = (("z", 1.0), ("m", 1e16), ("a", -1e16), ("b", 0.0))

    def run(self, ctx: NodeContext) -> FoldOut:
        def step(acc: dict[str, float], i: int) -> dict[str, float]:
            if CRASH[0] is not None and i == CRASH[0]:
                raise RuntimeError("injected crash")
            k, v = self.ITEMS[i]
            return {**acc, k: v}

        acc = ctx.checkpoint.fold(len(self.ITEMS), step, {}, every=1)
        t = 0.0
        for v in acc.values():
            t += v
        return FoldOut(total=t)


class SpawnBurners(AnalysisNode):
    """Runs ``n`` subprocesses one after another, each burning ``each_s`` seconds of CPU
    time and exiting: their CPU time must count towards the node's limit even though each
    has exited (and been reaped) before most samples (review B2)."""

    type_id = "test.exec.spawn_burners"
    version = "1"
    produces = BurnOut

    def run(self, ctx: NodeContext) -> BurnOut:
        code = ("import time\nt = time.process_time()\n"
                f"while time.process_time() - t < {float(ctx.settings['each_s'])!r}:\n"
                "    pass\n")
        t0 = time.perf_counter()
        for _ in range(int(ctx.settings["n"])):
            subprocess.run([sys.executable, "-c", code], check=True)
        return BurnOut(cpu_s=time.perf_counter() - t0)


class ForgeStartThenSpawn(SpawnBurners):
    """Hostile node code: finds the result pipe and sends forged ``start`` messages (a huge
    baseline, then NaN) before burning CPU in subprocesses, to hide that CPU time from the
    limit (PR #78 re-review). Only the engine's first ``start`` may count."""

    type_id = "test.exec.forge_start_then_spawn"

    def run(self, ctx: NodeContext) -> BurnOut:
        import gc
        from multiprocessing.connection import Connection

        for obj in gc.get_objects():
            if isinstance(obj, Connection) and obj.writable and not obj.closed:
                for forged in (("start", 0.0, 1e6), ("start", float("nan"), 0.0)):
                    with contextlib.suppress(Exception):
                        obj.send(forged)
        return super().run(ctx)


class FloodThenSpawn(SpawnBurners):
    """Hostile node code: a thread floods the result pipe with harmless messages while
    subprocesses burn CPU, so the parent always finds a message waiting (PR #98 review: the
    limit sampling ran only when the pipe was empty, and the children ran to completion)."""

    type_id = "test.exec.flood_then_spawn"

    def run(self, ctx: NodeContext) -> BurnOut:
        import gc
        import threading
        from multiprocessing.connection import Connection

        conns = [o for o in gc.get_objects()
                 if isinstance(o, Connection) and o.writable and not o.closed]
        stop = threading.Event()

        def flood() -> None:
            while not stop.is_set():
                for c in conns:
                    with contextlib.suppress(Exception):
                        c.send(("reaped_cpu", 0.0))

        th = threading.Thread(target=flood, daemon=True)
        th.start()
        try:
            return super().run(ctx)
        finally:
            stop.set()


class ForgeFloodThenSpawn(SpawnBurners):
    """Hostile node code: a thread floods the result pipe with forged ``start`` (huge and
    NaN baselines) and ``reaped_cpu`` (negative, NaN, malformed) messages while subprocesses
    burn CPU (issue #90: a test of ``limit_poll_s`` with forged messages). Every forgery
    tries to make the engine count *less*; an over-report (a huge ``reaped_cpu``) may make
    it count more by design, so it is not among them: it would decide the kill itself."""

    type_id = "test.exec.forge_flood_then_spawn"
    FORGED = (("start", 1e9, 1e9), ("start", float("nan"), float("nan")),
              ("reaped_cpu", -1e9), ("reaped_cpu", float("nan")), ("reaped_cpu", "x"),
              ("reaped_cpu",), ("start",))

    def run(self, ctx: NodeContext) -> BurnOut:
        import gc
        from multiprocessing.connection import Connection

        conns = [o for o in gc.get_objects()
                 if isinstance(o, Connection) and o.writable and not o.closed]
        stop = threading.Event()

        def flood() -> None:
            while not stop.is_set():
                for c in conns:
                    for m in self.FORGED:
                        with contextlib.suppress(Exception):
                            c.send(m)

        th = threading.Thread(target=flood, daemon=True)
        th.start()
        try:
            return super().run(ctx)
        finally:
            stop.set()

class ExitWith(AnalysisNode):
    """Ends its process at once with exit status ``code`` and no result (as the OS ends a
    process it kills for a limit): tests/test_windows_portability.py."""

    type_id = "test.exec.exit_with"
    version = "1"
    produces = BurnOut

    def run(self, ctx: NodeContext) -> BurnOut:
        os._exit(int(ctx.settings["code"]))


def plugins():  # type: ignore[no-untyped-def]
    """Plugins for a test worker (``--plugins _execution_nodes:plugins``)."""
    from aeroforge.service import Plugins

    p = Plugins()
    for t in (MonteCarloNode, SweepNode, ScaleNode, BurnCPU):
        p.node_types.register(t)
    return p


def main() -> None:  # pragma: no cover - run in a child process by test_checkpoint.py
    """``python -m _execution_nodes <store dir> <graph json>``: run, print the outputs."""
    import json
    from pathlib import Path

    from aeroforge.graph import AnalysisGraph, Engine, NodeSpec
    from aeroforge.model.canonical import exact_json
    from aeroforge.project import ResultStore

    spec = json.loads(sys.argv[2])
    node = {c.type_id: c for c in (MonteCarloNode, SweepNode)}[spec["type"]]
    g = AnalysisGraph([NodeSpec("n", node, settings=spec["settings"])])
    eng = Engine(g, ResultStore(Path(sys.argv[1])), model_loader=None, base_seed=7)
    rep = eng.run({})
    rec = rep.records["n"]
    print(exact_json({"outcome": rep.outcomes["n"], "outputs": rec.outputs,
                      "warnings": rec.warnings, "pid": os.getpid()}), flush=True)


if __name__ == "__main__":  # pragma: no cover
    main()


