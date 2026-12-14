"""TEST-ONLY nodes and oracles for the independent graph / execution / worker checks
(``tests/verify_graph_exec_*.py``). Importable by spawned node processes, by restarted
engine processes and by a worker started with ``--plugins _verify_ge_nodes:plugins``.

Nothing here calls the code under test to compute an expected value: :func:`fingerprint`
is the behavioural oracle of the cache-key checks (two values with different fingerprints
make node code behave differently), and :class:`FoldNode` is a computation whose
uninterrupted result is compared bit for bit with a resumed one.
"""

from __future__ import annotations

import dataclasses
import enum
import hashlib
import json
import math
import os
import struct
import subprocess
import sys
import time
from typing import Annotated, Any

import numpy as np
import numpy.random

# loaded submodule changes when it loads (issue #185; verify_graph_exec_keys.py::test_g7*); the checks in
# this module that are not about that must not depend on import timing
from pydantic import BaseModel

from aeroforge.graph import AnalysisNode, NodeContext
from aeroforge.graph.node import ResolvedSolver, SolverIdentity, SolverUnavailableError
from aeroforge.model.quantity import Q

U = Annotated[float, Q("1")]


# --- behavioural fingerprint (oracle of the key-soundness check) --------------------------
def fingerprint(v: Any) -> str:
    """A string that differs whenever ordinary Python code can tell two values apart by
    type, value, float bits, element order (lists, tuples, dicts) or array layout."""
    t = type(v)
    tag = f"{t.__module__}.{t.__qualname__}"
    if isinstance(v, enum.Enum):
        return f"{tag}:{v.name}={fingerprint(v.value)}"
    if isinstance(v, bool) or v is None:
        return f"{tag}:{v!r}"
    if isinstance(v, np.ndarray):
        mask = fingerprint(np.ma.getmaskarray(v).tobytes()) if isinstance(v, np.ma.MaskedArray) \
            else ""
        return f"{tag}:{v.dtype.str}:{v.shape}:{v.tobytes().hex()}:{mask}"
    if isinstance(v, np.generic):
        return f"{tag}:{v.dtype.str}:{v.tobytes().hex()}"
    if isinstance(v, float):
        return f"{tag}:{struct.pack('>d', v).hex()}"
    if isinstance(v, complex):
        return f"{tag}:{struct.pack('>dd', v.real, v.imag).hex()}"
    if isinstance(v, int | str | bytes | bytearray | range):
        return f"{tag}:{v!r}"
    if dataclasses.is_dataclass(v) and not isinstance(v, type):
        return f"{tag}:" + ",".join(f"{f.name}={fingerprint(getattr(v, f.name))}"
                                    for f in dataclasses.fields(v))
    if isinstance(v, dict):
        extra = ""
        if hasattr(v, "default_factory"):
            extra = f"df={getattr(v.default_factory, '__qualname__', v.default_factory)!r}:"
        return f"{tag}:{extra}{{" + ",".join(f"{fingerprint(k)}:{fingerprint(x)}"
                                             for k, x in v.items()) + "}"
    if isinstance(v, set | frozenset):
        return f"{tag}:{{" + ",".join(sorted(fingerprint(x) for x in v)) + "}"
    if isinstance(v, list | tuple):
        fields = getattr(v, "_fields", None)
        return f"{tag}:{fields}:[" + ",".join(fingerprint(x) for x in v) + "]"
    return f"{tag}:{v!r}"  # Fraction, Decimal: repr shows every distinguishing digit


class FPOut(BaseModel):
    fp: str


class FPBase(AnalysisNode):
    """Variants are made by subclassing (they inherit ``type_id``, so only ``impl`` can
    separate their keys)."""

    type_id = "verify.ge.fingerprint"
    version = "1"
    produces = FPOut

    def run(self, ctx: NodeContext) -> FPOut:  # overridden by every variant
        raise NotImplementedError


# --- generic DAG node (invalidation and determinism checks) -------------------------------
class VOut(BaseModel):
    v: U


def digest_float(obj: Any) -> float:
    """A deterministic float in [0, 1) from JSON-able data (sorted keys)."""
    h = hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).digest()
    return int.from_bytes(h[:7], "big") / 2.0**56


class DagBase(AnalysisNode):
    """``reads`` and ``needs`` are set per subclass; the output digests every read slice and
    every upstream output, and the seed for ``uses_seed`` variants."""

    type_id = "verify.ge.dag"
    version = "1"
    produces = VOut

    def run(self, ctx: NodeContext) -> VOut:
        slices = {p: ctx.match(p) for p in type(self).reads}
        ups = {r: ctx.input(r).v for r in type(self).needs}
        extra = 0.0
        if type(self).uses_seed:
            extra = float(np.random.default_rng(ctx.seed).random())
        sleep = float(ctx.settings.get("sleep_s", 0.0))
        if sleep:
            time.sleep(sleep)
        return VOut(v=digest_float([slices, ups]) + extra)


class SetConst(FPBase):
    """Constants whose iteration order depends on ``PYTHONHASHSEED`` (cross-process key check)."""

    C = frozenset({"alpha", "beta", "gamma", "delta", "epsilon"})
    S = {"x", "y", "z", "w"}  # noqa: RUF012 - deliberately a mutable class-level set

    def run(self, ctx: NodeContext) -> FPOut:
        return FPOut(fp=fingerprint(sorted(self.C | self.S)))


class Seed0(DagBase):
    reads = ("/x",)
    uses_seed = True


class Seed1(DagBase):
    reads = ("/y",)
    needs = ("a",)
    uses_seed = True


class Seed2(DagBase):
    needs = ("a", "b")
    uses_seed = True


class Seed1P(Seed1):
    executor = "process"


class Seed2P(Seed2):
    executor = "process"


class Sleeper(AnalysisNode):
    type_id = "verify.ge.sleeper"
    version = "1"
    produces = VOut

    def run(self, ctx: NodeContext) -> VOut:
        time.sleep(float(ctx.settings["sleep_s"]))
        return VOut(v=float(ctx.settings.get("v", 1.0)))


FAIL: list[str | None] = [None]
"""Test instrumentation (never affects outputs): the node name that :class:`Failer` fails."""


class Failer(AnalysisNode):
    type_id = "verify.ge.failer"
    version = "1"
    produces = VOut
    runtime_state = frozenset({"FAIL"})

    def run(self, ctx: NodeContext) -> VOut:
        if FAIL[0] == ctx.settings.get("tag"):
            raise RuntimeError("injected failure")
        return VOut(v=2.0)


class SurrogateFail(AnalysisNode):
    """Fails with a message holding a lone surrogate (it cannot be encoded as UTF-8)."""
    type_id = "verify.ge.surrogate_fail"
    version = "1"
    produces = VOut

    def run(self, ctx: NodeContext) -> VOut:
        raise RuntimeError("bad \ud800 text")


class ListOut(BaseModel):
    xs: list[U]


class Producer(AnalysisNode):
    type_id = "verify.ge.producer"
    version = "1"
    reads = ("/data",)
    produces = ListOut

    def run(self, ctx: NodeContext) -> ListOut:
        return ListOut(xs=[float(x) for x in ctx.read("/data")["xs"]])


class Mutator(AnalysisNode):
    """Mutates its read slice and its upstream output in place, then reports what it saw."""

    type_id = "verify.ge.mutator"
    version = "1"
    reads = ("/data",)
    needs = ("src",)
    produces = ListOut

    def run(self, ctx: NodeContext) -> ListOut:
        d = ctx.read("/data")
        d["xs"].append(99.0)
        d["new"] = 1
        up = ctx.input("src")
        up.xs.append(77.0)
        up.xs[0] = -1.0
        time.sleep(float(ctx.settings.get("sleep_s", 0.0)))
        return ListOut(xs=list(up.xs))


class MutatorProc(Mutator):
    executor = "process"


class Reader(AnalysisNode):
    type_id = "verify.ge.reader"
    version = "1"
    needs = ("src",)
    produces = ListOut

    def run(self, ctx: NodeContext) -> ListOut:
        time.sleep(float(ctx.settings.get("sleep_s", 0.0)))
        return ListOut(xs=list(ctx.input("src").xs))


# --- process-lifetime nodes (orphan checks) ------------------------------------------------
_HOLDER = ("import os, sys, time\n"
           "open(sys.argv[1], 'w').write(str(os.getpid()))\n"
           "b = bytearray(int(sys.argv[2]) * 2**20)\n"
           "for i in range(0, len(b), 4096): b[i] = 1\n"
           "time.sleep(float(sys.argv[3]))\n")


def start_holder(pid_file: str, mib: int, hold_s: float, own_session: bool) -> subprocess.Popen:
    """A grandchild that writes its PID, touches ``mib`` MiB and sleeps ``hold_s``."""
    p = subprocess.Popen([sys.executable, "-c", _HOLDER, pid_file, str(mib), str(hold_s)],
                         start_new_session=own_session)
    deadline = time.monotonic() + 30
    while not (os.path.exists(pid_file) and open(pid_file).read().strip()):
        if time.monotonic() > deadline:
            break
        time.sleep(0.01)
    return p


class SpawnOut(BaseModel):
    n: U


class Spawner(AnalysisNode):
    """Starts a grandchild (own session unless ``same_session``), then either returns at
    once (``leave``: the grandchild keeps running) or waits for it."""

    type_id = "verify.ge.spawner"
    version = "1"
    executor = "process"
    produces = SpawnOut

    def run(self, ctx: NodeContext) -> SpawnOut:
        s = ctx.settings
        p = start_holder(s["pid_file"], int(s.get("mib", 1)), float(s.get("hold_s", 60)),
                         not s.get("same_session", False))
        with open(s["pid_file"] + ".node", "w") as f:
            f.write(str(os.getpid()))
        if s.get("leave"):
            return SpawnOut(n=1.0)
        p.wait()
        return SpawnOut(n=2.0)


class Leaver(AnalysisNode):
    """Leaves a grandchild in its own process group that the engine can no longer find as one
    of its descendants (issue #186). ``how``: ``"orphan"`` starts it through an intermediate
    process that exits at once (the grandchild is re-parented), then returns; ``"exit"``
    starts it directly, then ends the node process with ``os._exit(0)`` (no result)."""

    type_id = "verify.ge.leaver"
    version = "1"
    executor = "process"
    produces = SpawnOut

    def run(self, ctx: NodeContext) -> SpawnOut:
        s = ctx.settings
        with open(s["pid_file"] + ".node", "w") as f:
            f.write(str(os.getpid()))
        if s["how"] == "orphan":
            starter = ("import subprocess, sys\n"
                       "subprocess.Popen([sys.executable, '-c', sys.argv[1], sys.argv[2], '1', "
                       "'60'])\n")
            subprocess.run([sys.executable, "-c", starter, _HOLDER, s["pid_file"]], check=True)
            deadline = time.monotonic() + 30
            while not (os.path.exists(s["pid_file"]) and open(s["pid_file"]).read().strip()):
                if time.monotonic() > deadline:
                    break
                time.sleep(0.01)
            return SpawnOut(n=1.0)
        start_holder(s["pid_file"], 1, 60, False)
        os._exit(0)


_TTY_PROBE = ("import os, sys, termios\n"
              "fd = int(sys.argv[1])\n"
              "try:\n"
              "    termios.tcsetattr(fd, termios.TCSANOW, termios.tcgetattr(fd))\n"
              "except termios.error:\n"
              "    sys.exit(3)\n")


class TtyUser(AnalysisNode):
    """Issue #186 review: what a node's code can do with the terminal and its session, run in
    a node process. ``n`` packs, per standard descriptor 0, 1, 2, whether a child process
    could set that descriptor's terminal attributes (1 set, 0 not a terminal there), then
    (``* 10``) whether ``os.setsid()`` in a child process worked (1) and (``* 10``) whether
    the node process itself could (1) or could not (0) call it. A node in a background
    process group of the terminal's session stops at the first ``tcsetattr``."""

    type_id = "verify.ge.ttyuser"
    version = "1"
    executor = "process"
    produces = SpawnOut

    def run(self, ctx: NodeContext) -> SpawnOut:
        n = 0
        for fd in (0, 1, 2):
            r = subprocess.run([sys.executable, "-c", _TTY_PROBE, str(fd)], timeout=60)
            n = n * 10 + (1 if r.returncode == 0 else 0)
        r = subprocess.run([sys.executable, "-c", "import os; os.setsid()"], timeout=60)
        n = n * 10 + (1 if r.returncode == 0 else 0)
        try:
            os.setsid()
            own = 1
        except OSError:
            own = 0
        return SpawnOut(n=float(n * 10 + own))


class Burner(AnalysisNode):
    """Burns user CPU time for ``seconds`` (thread executor: limits move it to a process)."""

    type_id = "verify.ge.burner"
    version = "1"
    produces = SpawnOut

    def run(self, ctx: NodeContext) -> SpawnOut:
        if ctx.settings.get("pid_file"):
            with open(ctx.settings["pid_file"], "w") as f:
                f.write(str(os.getpid()))
        t0 = time.process_time()
        x = 0
        while time.process_time() - t0 < float(ctx.settings["seconds"]):
            for _ in range(100_000):
                x += 1
        return SpawnOut(n=float(ctx.settings["seconds"]))


# --- checkpointed fold (resume equivalence) ------------------------------------------------
class FoldOut(BaseModel):
    k: U
    s: U
    dsum: U
    order: str
    arr: list[U]


FOLD_FAIL: list[int | None] = [None]
"""Test instrumentation (never affects outputs): fail at this item index."""


class FoldNode(AnalysisNode):
    """Folds ``n`` items into a dict accumulator: a left-to-right float sum, a dict whose
    iteration order is the item order (summed in that order at the end) and a NumPy state
    vector. Item ``i`` depends only on ``(seed, i)``. Saves every ``every`` items."""

    type_id = "verify.ge.fold"
    version = "1"
    uses_seed = True
    produces = FoldOut
    runtime_state = frozenset({"FOLD_FAIL"})

    def run(self, ctx: NodeContext) -> FoldOut:
        n, every = int(ctx.settings["n"]), int(ctx.settings["every"])
        sleep_s = float(ctx.settings.get("sleep_s", 0.0))
        seed = ctx.seed

        def step(acc: dict, i: int) -> dict:
            if FOLD_FAIL[0] is not None and i == FOLD_FAIL[0]:
                raise RuntimeError(f"injected failure at item {i}")
            x = np.random.default_rng([seed, i]).standard_normal(3)
            y = float(x[0]) * 10.0 ** float(np.floor(x[1] * 6))  # wide dynamic range
            d = dict(acc["d"])
            d[f"k{(i * 7919) % 1009:04d}"] = y  # insertion order != sorted order
            if sleep_s:
                time.sleep(sleep_s)
            return {"k": acc["k"] + 1, "s": acc["s"] + y, "d": d,
                    "arr": acc["arr"] * 0.5 + x}

        init = {"k": 0, "s": 0.0, "d": {}, "arr": np.zeros(3)}
        cp = ctx.checkpoint
        acc = cp.fold(n, step, init, every=every) if cp is not None else None
        if acc is None:
            acc = init
            for i in range(n):
                acc = step(acc, i)
        dsum = 0.0
        for v in acc["d"].values():
            dsum += v
        return FoldOut(k=float(acc["k"]), s=acc["s"], dsum=dsum, order=",".join(acc["d"]),
                       arr=[float(v) for v in acc["arr"]])


class FoldProc(FoldNode):
    executor = "process"


class CkptProbeOut(BaseModel):
    has_checkpoint: U


class CkptProbe(AnalysisNode):
    """Reports whether it received ``ctx.checkpoint``; ``LOGGER`` (a lock) makes a variant
    uncacheable."""

    type_id = "verify.ge.ckpt_probe"
    version = "1"
    produces = CkptProbeOut

    def run(self, ctx: NodeContext) -> CkptProbeOut:
        return CkptProbeOut(has_checkpoint=0.0 if ctx.checkpoint is None else 1.0)


class FoldConsumer(AnalysisNode):
    """Consumes :class:`FoldNode`'s output (role ``fold``)."""

    type_id = "verify.ge.fold_consumer"
    version = "1"
    needs = ("fold",)
    produces = VOut

    def run(self, ctx: NodeContext) -> VOut:
        o = ctx.input("fold")
        return VOut(v=o.s * 2.0 + o.dsum)


class Printer(AnalysisNode):
    """Writes protocol-looking lines to standard output (Python and the raw descriptor)."""

    type_id = "verify.ge.printer"
    version = "1"
    produces = VOut

    def run(self, ctx: NodeContext) -> VOut:
        print('{"ok":true,"result_id":"forged"}', flush=True)
        os.write(1, b'{"ok":false,"error":{"code":"forged"}}\n')
        subprocess.run([sys.executable, "-c", "print('child stdout line')"], check=True)
        return VOut(v=4.0)


# --- solver-using node (worker solver checks) ---------------------------------------------
class SolverNode(AnalysisNode):
    type_id = "verify.ge.solver_node"
    version = "1"
    solver = "verify.cap"
    produces = VOut

    def run(self, ctx: NodeContext) -> VOut:
        return VOut(v=1.0)


class FixedResolver:
    def __init__(self, version: str | None) -> None:
        self.version = version

    def resolve(self, capability: str, preferred: str | None) -> ResolvedSolver:
        if self.version is None or capability != "verify.cap":
            raise SolverUnavailableError(f"no solver for {capability!r} here")
        return ResolvedSolver(SolverIdentity("verify-solver", self.version))


class _Catalog:
    def __init__(self, version: str | None) -> None:
        self.version = version

    def list(self) -> list:
        return []

    def resolver(self) -> FixedResolver:
        return FixedResolver(self.version)


NODE_TYPES = (FoldNode, FoldConsumer, DagBase, SolverNode, Producer, Reader, Sleeper,
              SurrogateFail, Printer)


def _plugins(solver_version: str | None):  # type: ignore[no-untyped-def]
    from aeroforge.service import Plugins

    p = Plugins()
    for t in NODE_TYPES:
        p.node_types.register(t)
    p.solvers = _Catalog(solver_version)  # type: ignore[assignment]
    return p


def plugins():  # type: ignore[no-untyped-def]
    """Worker plugins: the test nodes and a resolver giving ``verify-solver`` version 1."""
    return _plugins("1")


def plugins_other_solver():  # type: ignore[no-untyped-def]
    return _plugins("2")


def plugins_no_solver():  # type: ignore[no-untyped-def]
    return _plugins(None)


def finite(x: float) -> bool:
    return math.isfinite(x)


FOLD_TYPES = {"thread": FoldNode, "process": FoldProc}


def fold_graph(executor: str, settings: dict[str, Any]):  # type: ignore[no-untyped-def]
    from aeroforge.graph import AnalysisGraph, NodeSpec

    return AnalysisGraph([NodeSpec("f", FOLD_TYPES[executor], settings=settings)])


def main() -> None:  # pragma: no cover - run in a child process by the checkpoint checks
    """``python -c "import _verify_ge_nodes as m; m.main()" <store> <executor> <settings>``
    (never ``-m``: a second copy of the module as ``__main__`` would re-declare the type ids): run the fold
    node against a persistent store and print outcome, outputs and warnings."""
    from pathlib import Path

    import _verify_ge_nodes as m

    from aeroforge.graph import Engine
    from aeroforge.model.canonical import exact_json
    from aeroforge.project import ResultStore

    store, executor, settings = Path(sys.argv[1]), sys.argv[2], json.loads(sys.argv[3])
    eng = Engine(m.fold_graph(executor, settings), ResultStore(store), model_loader=None,
                 base_seed=11)
    rep = eng.run({})
    rec = rep.records["f"]
    print(exact_json({"outcome": rep.outcomes["f"], "outputs": rec.outputs,
                      "warnings": rec.warnings,
                      "error": None if rec.error is None else rec.error.message}), flush=True)

