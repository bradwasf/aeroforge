"""Analysis graph and execution engine (ARCHITECTURE.md §3). Design notes: docs/modules/graph.md."""

from __future__ import annotations

import hashlib
import logging
import multiprocessing
import secrets
import shutil
import tempfile
import threading
import time
import traceback
from collections.abc import Callable, Iterable, Mapping
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from aeroforge.graph.node import (
    _NAME,
    AnalysisNode,
    ErrorInfo,
    NodeCancelledError,
    NodeContext,
    NodeSpec,
    ResolvedSolver,
    ResultRecord,
    SolverResolver,
    SolverUnavailableError,
    ValidityFlag,
    implementation_identity,
)
from aeroforge.graph.store import GraphStore, MemoryStore
from aeroforge.model import pointer as jp
from aeroforge.model.canonical import normalize, sha256_hex
from aeroforge.model.migrations import load_aircraft
from aeroforge.project.diff import diff_documents

__all__ = [
    "KEY_SCHEMA",
    "AnalysisGraph",
    "Engine",
    "GraphCycleError",
    "GraphError",
    "GraphEvent",
    "NodeExecutionError",
    "NodeInputs",
    "NodeState",
    "RunReport",
    "StaleReason",
    "explain",
]

log = logging.getLogger(__name__)

KEY_SCHEMA = "aeroforge.graph.key/4"
"""Version of the cache-key document layout; changing the layout invalidates all keys.

History: ``/2`` added ``impl`` (class name + source hash, fixed at class creation). ``/3``
(2026-12-10, re-check finding C1) recomputes ``impl`` when keys are computed, from the
methods actually resolved across the MRO (code objects, defaults and closure values hashed
canonically) plus the defining modules' source, and gives *uncacheable* nodes a one-off
nonce. ``/2`` keys could be shared by factory-made classes with different closure values,
by ``type()``-built classes differing only in ``run``, and by a class whose ``run`` was
replaced after creation, so no ``/2`` result may be reused. ``/4`` (2026-12-10, round-4
findings R4-1 to R4-3) changes what ``impl.code`` hashes: classes and modules reached from a
node are hashed by content (project code) or by origin (stdlib: interpreter version;
installed distributions: name, version and ``RECORD`` hash; AeroForge itself: a digest of
its package tree) instead of by name; enum and pydantic classes include their methods,
validators and core schema; values are tagged by exact type (subclasses of builtins and of
``numpy.ndarray`` carry their class and state); dicts keep insertion order. ``/3`` keys could
be shared by code that behaves differently, so no ``/3`` result may be reused.
"""

Outcome = Literal["cached", "executed", "failed", "blocked", "cancelled", "unavailable"]
_OK: frozenset[str] = frozenset({"cached", "executed"})


class GraphError(ValueError):
    """Invalid graph definition."""


class GraphCycleError(GraphError):
    def __init__(self, cycle: list[str]) -> None:
        self.cycle = cycle
        super().__init__("dependency cycle: " + " -> ".join(cycle))


# =========================================================================================
# graph definition
# =========================================================================================
class AnalysisGraph:
    """A validated DAG of :class:`NodeSpec` with a deterministic topological order."""

    def __init__(self, specs: Iterable[NodeSpec]) -> None:
        self.specs: dict[str, NodeSpec] = {}
        for s in specs:
            if s.name in self.specs:
                raise GraphError(f"duplicate node name {s.name!r}")
            if not isinstance(s.node, type) or not issubclass(s.node, AnalysisNode):
                raise GraphError(f"{s.name}: node must be an AnalysisNode subclass")
            if getattr(s.node, "_duplicate_of", None):
                raise GraphError(
                    f"{s.name}: type_id {s.node.type_id!r} of {s.node._impl['class']} is already "
                    f"declared by {s.node._duplicate_of}; type_ids must be unique"
                )
            self.specs[s.name] = s
        self.settings: dict[str, dict[str, Any]] = {}
        self.patterns: dict[str, tuple[str, ...]] = {}
        self.upstream: dict[str, dict[str, str]] = {}
        for name, s in self.specs.items():
            if not _NAME.match(name):
                raise GraphError(f"invalid node name {name!r}")
            extra = set(s.inputs) - set(s.node.needs)
            if extra:
                raise GraphError(f"{name}: inputs bind unknown roles {sorted(extra)}")
            try:
                if s.node.settings_model is not None:
                    settings = s.node.settings_model.model_validate(dict(s.settings)).model_dump(
                        mode="json"
                    )
                else:
                    settings = normalize(dict(s.settings))
                self.patterns[name] = s.node.read_patterns(settings)
            except (ValueError, TypeError) as e:
                raise GraphError(f"{name}: invalid settings: {e}") from e
            self.settings[name] = settings
            ups = s.upstream()
            for role, target in ups.items():
                if target not in self.specs:
                    raise GraphError(f"{name}: role {role!r} needs unknown node {target!r}")
            self.upstream[name] = ups
        self.order: list[str] = self._toposort()

    def _toposort(self) -> list[str]:
        color: dict[str, int] = {}
        stack: list[str] = []

        def visit(n: str) -> None:
            color[n] = 1
            stack.append(n)
            for u in sorted(set(self.upstream[n].values())):
                if color.get(u) == 1:
                    raise GraphCycleError([*stack[stack.index(u) :], u])
                if u not in color:
                    visit(u)
            stack.pop()
            color[n] = 2

        for n in sorted(self.specs):
            if n not in color:
                visit(n)
        # Kahn with a sorted ready list -> deterministic order
        indeg = {n: len(set(self.upstream[n].values())) for n in self.specs}
        children: dict[str, set[str]] = {n: set() for n in self.specs}
        for n, ups in self.upstream.items():
            for u in set(ups.values()):
                children[u].add(n)
        ready = sorted(n for n, d in indeg.items() if d == 0)
        order: list[str] = []
        while ready:
            n = ready.pop(0)
            order.append(n)
            for c in sorted(children[n]):
                indeg[c] -= 1
                if indeg[c] == 0:
                    ready.append(c)
            ready.sort()
        return order

    def ancestors(self, names: Iterable[str]) -> set[str]:
        out: set[str] = set()
        todo = list(names)
        while todo:
            n = todo.pop()
            if n not in self.specs:
                raise GraphError(f"unknown node {n!r}")
            for u in self.upstream[n].values():
                if u not in out:
                    out.add(u)
                    todo.append(u)
        return out

    def descendants(self, name: str) -> set[str]:
        out: set[str] = set()
        frontier = {name}
        while frontier:
            nxt = {n for n, ups in self.upstream.items() if set(ups.values()) & frontier}
            frontier = nxt - out
            out |= nxt
        return out


# =========================================================================================
# keys and staleness
# =========================================================================================
@dataclass(frozen=True)
class NodeInputs:
    """Everything that determines a node's result; ``doc`` is the cache-key document."""

    name: str
    key: str
    doc: dict[str, Any]
    solver: ResolvedSolver | None
    seed: int | None


class StaleReason(BaseModel):
    """Why a node must be (re)computed."""

    model_config = ConfigDict(frozen=True)
    kind: Literal[
        "never_run",
        "model_changed",
        "upstream_changed",
        "node_version",
        "settings",
        "solver",
        "seed",
        "implementation",
        "uncacheable",
        "other",
    ]
    detail: str = ""
    paths: list[str] = []
    """Changed model (or settings) JSON-pointer paths."""


class NodeState(BaseModel):
    model_config = ConfigDict(frozen=True)
    name: str
    key: str | None
    state: Literal["fresh", "stale", "failed", "unavailable", "blocked"]
    """fresh: result stored for the current key; stale: must run; failed: the last attempt
    for this exact key failed (it will be retried); unavailable: solver missing; blocked:
    an upstream node is unavailable."""
    reasons: list[StaleReason] = []
    detail: str = ""


def _derive_seed(base_seed: int, name: str) -> int:
    """Per-node u64 seed from ``(base_seed, node name)`` — independent of scheduling."""
    h = hashlib.sha256(f"aeroforge.seed/1:{base_seed}:{name}".encode()).digest()
    return int.from_bytes(h[:8], "big")


def _changed_paths(prev: Mapping[str, Any], cur: Mapping[str, Any]) -> list[str]:
    paths: set[str] = set()
    for pat in set(prev) | set(cur):
        a, b = prev.get(pat, {}), cur.get(pat, {})
        for ptr in set(a) | set(b):
            if ptr not in a or ptr not in b:
                paths.add(ptr)
            else:
                paths.update(ptr + c.path for c in diff_documents(a[ptr], b[ptr], with_units=False))
    return sorted(paths)


def explain(prev: Mapping[str, Any] | None, cur: Mapping[str, Any]) -> list[StaleReason]:
    """Reasons why key document ``cur`` differs from ``prev`` (``None``: never run)."""
    impl = cur.get("impl") or {}
    if impl.get("uncacheable"):
        return [StaleReason(kind="uncacheable", detail=str(impl["uncacheable"]))]
    if prev is None:
        return [StaleReason(kind="never_run")]
    if sha256_hex(prev) == sha256_hex(cur):
        return []
    out: list[StaleReason] = []
    if (prev.get("node_type"), prev.get("version")) != (cur["node_type"], cur["version"]):
        out.append(
            StaleReason(
                kind="node_version",
                detail=f"{prev.get('node_type')}@{prev.get('version')} -> "
                f"{cur['node_type']}@{cur['version']}",
            )
        )
    elif prev.get("impl") != cur.get("impl"):
        out.append(
            StaleReason(
                kind="implementation",
                detail=f"{(prev.get('impl') or {}).get('class')} code changed",
            )
        )
    if prev.get("solver") != cur["solver"]:
        out.append(StaleReason(kind="solver", detail=f"{prev.get('solver')} -> {cur['solver']}"))
    if prev.get("settings") != cur["settings"]:
        out.append(
            StaleReason(
                kind="settings",
                paths=[
                    c.path
                    for c in diff_documents(prev.get("settings"), cur["settings"], with_units=False)
                ],
            )
        )
    if prev.get("seed") != cur["seed"]:
        out.append(StaleReason(kind="seed"))
    paths = _changed_paths(prev.get("reads", {}), cur["reads"])
    if paths:
        out.append(StaleReason(kind="model_changed", paths=paths))
    pn, cn = prev.get("needs", {}), cur["needs"]
    roles = sorted(r for r in set(pn) | set(cn) if pn.get(r) != cn.get(r))
    if roles:
        out.append(StaleReason(kind="upstream_changed", detail=", ".join(roles)))
    if not out:
        out.append(StaleReason(kind="other", detail="key document changed"))
    return out


def _uncacheable(ni: NodeInputs) -> bool:
    return bool(ni.doc["impl"].get("uncacheable"))


# =========================================================================================
# events and reports
# =========================================================================================
@dataclass(frozen=True)
class GraphEvent:
    """Engine event for UI/WebSocket layers. Emitted from the thread that called
    :meth:`Engine.run`, in a consistent per-node order (stale → started → finished|failed)."""

    kind: Literal[
        "stale", "cached", "started", "finished", "failed", "blocked", "cancelled", "unavailable"
    ]
    node: str
    key: str | None = None
    detail: dict[str, Any] = field(default_factory=dict)


@dataclass
class RunReport:
    outcomes: dict[str, Outcome] = field(default_factory=dict)
    records: dict[str, ResultRecord] = field(default_factory=dict)
    blocked_by: dict[str, list[str]] = field(default_factory=dict)

    def _with(self, o: str) -> list[str]:
        return [n for n, v in self.outcomes.items() if v == o]

    @property
    def executed(self) -> list[str]:
        return self._with("executed")

    @property
    def cached(self) -> list[str]:
        return self._with("cached")

    @property
    def failed(self) -> list[str]:
        return self._with("failed")

    @property
    def blocked(self) -> list[str]:
        return self._with("blocked")

    @property
    def cancelled(self) -> list[str]:
        return self._with("cancelled")

    @property
    def ok(self) -> bool:
        return all(v in _OK for v in self.outcomes.values())


# =========================================================================================
# execution helpers
# =========================================================================================
class NodeExecutionError(RuntimeError):
    """A node failed in a child process (original type, message and traceback preserved)."""

    def __init__(self, type_name: str, message: str, tb: str) -> None:
        super().__init__(message)
        self.type_name, self.tb = type_name, tb


@dataclass
class _WorkdirFactory:
    base: Path | None
    prefix: str

    def __call__(self) -> str:
        if self.base is None:
            raise RuntimeError("this engine was created without a workdir")
        self.base.mkdir(parents=True, exist_ok=True)
        return tempfile.mkdtemp(prefix=f"{self.prefix}-", dir=self.base)


@dataclass
class _Payload:
    """Picklable description of one execution."""

    node: type[AnalysisNode]
    name: str
    settings: dict[str, Any]
    reads: dict[str, dict[str, Any]]
    upstream: dict[str, BaseModel]
    seed: int | None
    solver: ResolvedSolver | None
    workdir: _WorkdirFactory
    impl_code: str | None = None
    """Implementation digest the key was computed with (checked in spawned children)."""


@dataclass
class _Running:
    name: str
    payload: _Payload
    timeout: float | None
    cancel: threading.Event = field(default_factory=threading.Event)
    future: Future[Any] | None = None
    started_mono: float | None = None
    started_at: str = ""
    deadline: float | None = None
    started_emitted: bool = False
    input_hash: str = ""


def _validate_outputs(node: type[AnalysisNode], result: Any) -> dict[str, Any]:
    if isinstance(result, BaseModel) and not isinstance(result, node.produces):
        raise TypeError(
            f"{node.__name__} returned {type(result).__name__}, expected {node.produces.__name__}"
        )
    data = result.model_dump(mode="json") if isinstance(result, BaseModel) else dict(result)
    out = node.produces.model_validate(data).model_dump(mode="json")
    return normalize(out)  # rejects non-finite values


def _execute_payload(
    p: _Payload, cancel: threading.Event | None, deadline: float | None
) -> tuple[dict[str, Any], list[str], list[dict[str, Any]]]:
    ctx = NodeContext(
        name=p.name,
        settings=p.settings,
        reads=p.reads,
        upstream=p.upstream,
        seed=p.seed,
        solver=p.solver,
        cancel_event=cancel,
        deadline=deadline,
        workdir_factory=p.workdir,
    )
    result = p.node().run(ctx)
    out = _validate_outputs(p.node, result)
    if ctx._workdir is not None:  # success: scratch space is no longer needed
        shutil.rmtree(ctx._workdir, ignore_errors=True)
    return out, ctx.warnings, [v.model_dump(mode="json") for v in ctx.validity]


def _child_main(conn: Any, p: _Payload, deadline: float | None) -> None:  # pragma: no cover
    try:
        # a spawned child re-imports the node class from disk: refuse to run code that
        # differs from what the cache key describes (source edited after the parent imported)
        if p.impl_code is not None:
            now = implementation_identity(p.node).get("code")
            if now != p.impl_code:
                raise RuntimeError(
                    f"{p.node.__qualname__}: the implementation loaded in the node process "
                    "differs from the one the cache key was computed for (was the source "
                    "edited after the engine imported it?)"
                )
        conn.send(("ok", *_execute_payload(p, None, deadline)))
    except BaseException as e:
        conn.send(("err", type(e).__name__, str(e), traceback.format_exc()))
    finally:
        conn.close()


def _run_in_process(r: _Running) -> tuple[dict[str, Any], list[str], list[dict[str, Any]]]:
    mp = multiprocessing.get_context("spawn")
    recv, send = mp.Pipe(duplex=False)
    proc = mp.Process(
        target=_child_main,
        args=(send, r.payload, r.deadline),
        daemon=True,
        name=f"aeroforge-node-{r.name}",
    )
    proc.start()
    send.close()
    msg: Any = None
    try:
        while True:
            if recv.poll(0.02):  # also true at EOF (child died without sending)
                try:
                    msg = recv.recv()
                except EOFError:
                    msg = None
                break
            if r.cancel.is_set():
                raise NodeCancelledError(r.name)
            if not proc.is_alive():
                if recv.poll(0):
                    try:
                        msg = recv.recv()
                    except EOFError:
                        msg = None
                    break
                raise RuntimeError(f"node process exited with code {proc.exitcode}")
    finally:
        if proc.is_alive():
            proc.terminate()
            proc.join(2.0)
            if proc.is_alive():  # pragma: no cover
                proc.kill()
        proc.join()
        recv.close()
    if msg is None:
        raise RuntimeError(f"node process exited with code {proc.exitcode}")
    if msg[0] == "ok":
        return msg[1], msg[2], msg[3]
    raise NodeExecutionError(msg[1], msg[2], msg[3])


def _worker(r: _Running, executor: str) -> tuple[dict[str, Any], list[str], list[dict[str, Any]]]:
    r.started_at = datetime.now(UTC).isoformat(timespec="microseconds")
    r.started_mono = time.monotonic()
    if r.timeout is not None:
        r.deadline = r.started_mono + r.timeout
    if executor == "process":
        return _run_in_process(r)
    return _execute_payload(r.payload, r.cancel, r.deadline)


# =========================================================================================
# engine
# =========================================================================================
class Engine:
    """Plans, explains and executes an :class:`AnalysisGraph` against a model.

    Parameters
    ----------
    graph
        The analysis graph.
    store
        Result store (default: in-memory). Use ``project.results`` for persistence.
    solvers
        Resolves solver capabilities to installed solvers (adapter registry).
    base_seed
        Root of the per-node deterministic seeds.
    max_workers
        Maximum number of concurrently running nodes.
    workdir
        Base directory for per-execution scratch directories (``ctx.workdir``).
    graph_id
        Name under which the last computed key per node is remembered (for explanations).
    on_event
        Callback receiving :class:`GraphEvent`; exceptions in it are logged and ignored.
    model_loader
        Validates mapping inputs (default :func:`aeroforge.model.load_aircraft`); ``None``
        accepts mappings as already-canonical documents.
    """

    def __init__(
        self,
        graph: AnalysisGraph,
        store: GraphStore | None = None,
        *,
        solvers: SolverResolver | None = None,
        base_seed: int = 0,
        max_workers: int = 4,
        workdir: Path | None = None,
        graph_id: str = "default",
        on_event: Callable[[GraphEvent], None] | None = None,
        poll_interval: float = 0.005,
        model_loader: Callable[[dict[str, Any]], BaseModel] | None = load_aircraft,
    ) -> None:
        if max_workers < 1:
            raise ValueError("max_workers must be >= 1")
        self.graph = graph
        self.store: GraphStore = store if store is not None else MemoryStore()
        self.solvers = solvers
        self.base_seed = int(base_seed)
        self.max_workers = max_workers
        self.workdir = Path(workdir) if workdir is not None else None
        self.graph_id = graph_id
        self.on_event = on_event
        self.poll_interval = poll_interval
        self.model_loader = model_loader

    @classmethod
    def for_project(cls, project: Any, graph: AnalysisGraph, **kw: Any) -> Engine:
        """Engine persisting results in ``project.results`` with scratch under ``runs/``."""
        kw.setdefault("workdir", Path(project.root) / "runs")
        return cls(graph, project.results, **kw)

    # --- planning ------------------------------------------------------------------
    @property
    def _heads_ref(self) -> str:
        return f"graph.{self.graph_id}.heads"

    def _model_dict(self, model: BaseModel | Mapping[str, Any]) -> dict[str, Any]:
        """Canonical SI document of ``model``.

        Pydantic models are dumped and re-validated through their own class, so an
        unvalidated instance (``model_construct``, ``model_copy(update=...)``, attribute
        assignment) cannot inject raw values such as ``"80 kg"``. When ``model_loader`` is
        set, the result then goes through the loader like any mapping, so a model of any
        other class (a loose or foreign pydantic model) is validated as the engine's model
        type (default :class:`~aeroforge.model.Aircraft`) or rejected; nodes only ever see
        canonical SI values. With ``model_loader=None`` the caller asserts that mappings are
        already canonical (generic documents, tests).
        """
        if isinstance(model, BaseModel):
            raw = model.model_dump(mode="json", warnings=False)
            data = type(model).model_validate(raw).model_dump(mode="json")
            if self.model_loader is None:
                return data
        elif isinstance(model, Mapping):
            data = dict(model)
            if self.model_loader is None:
                return normalize(data)
        else:
            raise TypeError(f"expected a model or a mapping, got {type(model).__name__}")
        return self.model_loader(data).model_dump(mode="json")

    def compute_inputs(
        self, model: BaseModel | Mapping[str, Any]
    ) -> tuple[dict[str, NodeInputs], dict[str, str]]:
        """Cache keys for every node, and ``{name: reason}`` for unavailable/blocked nodes."""
        data = self._model_dict(model)
        g = self.graph
        out: dict[str, NodeInputs] = {}
        unavailable: dict[str, str] = {}
        for name in g.order:
            spec = g.specs[name]
            bad = sorted({u for u in g.upstream[name].values() if u in unavailable})
            if bad:
                unavailable[name] = "blocked by unavailable upstream " + ", ".join(bad)
                continue
            solver: ResolvedSolver | None = None
            if spec.node.solver is not None:
                try:
                    if self.solvers is None:
                        raise SolverUnavailableError("no solver resolver configured")
                    solver = self.solvers.resolve(spec.node.solver, spec.solver)
                except SolverUnavailableError as e:
                    unavailable[name] = f"solver capability {spec.node.solver!r}: {e}"
                    continue
            seed = _derive_seed(self.base_seed, name) if spec.node.uses_seed else None
            reads = {p: jp.match(data, p) for p in g.patterns[name]}
            impl = implementation_identity(spec.node)
            if impl.get("uncacheable"):
                # never share a key: a one-off nonce makes this node (and so its
                # descendants' keys) unique to this computation
                impl["nonce"] = secrets.token_hex(16)
            doc = {
                "schema": KEY_SCHEMA,
                "node_type": spec.node.type_id,
                "version": spec.node.version,
                "impl": impl,
                "solver": None
                if solver is None
                else {"id": solver.identity.id, "version": solver.identity.version},
                "settings": g.settings[name],
                "reads": reads,
                "needs": {role: out[u].key for role, u in sorted(g.upstream[name].items())},
                "seed": seed,
            }
            doc = normalize(doc)
            out[name] = NodeInputs(
                name=name, key=sha256_hex(doc), doc=doc, solver=solver, seed=seed
            )
        return out, unavailable

    def _previous_doc(self, name: str, heads: Mapping[str, str]) -> dict[str, Any] | None:
        key = heads.get(name)
        if key is None:
            return None
        rec = self.store.get(key) or self.store.get_failure(key)
        return None if rec is None else rec.get("inputs")

    def status(self, model: BaseModel | Mapping[str, Any]) -> dict[str, NodeState]:
        """State of every node for ``model`` with reasons for staleness."""
        inputs, unavailable = self.compute_inputs(model)
        heads = (self.store.get_ref(self._heads_ref) or {}).get("heads", {})
        out: dict[str, NodeState] = {}
        for name in self.graph.order:
            if name in unavailable:
                st = "blocked" if unavailable[name].startswith("blocked") else "unavailable"
                out[name] = NodeState(name=name, key=None, state=st, detail=unavailable[name])
                continue
            ni = inputs[name]
            if not _uncacheable(ni) and self.store.get(ni.key) is not None:
                out[name] = NodeState(name=name, key=ni.key, state="fresh")
                continue
            reasons = explain(self._previous_doc(name, heads), ni.doc)
            failed = self.store.get_failure(ni.key) is not None
            out[name] = NodeState(
                name=name, key=ni.key, state="failed" if failed else "stale", reasons=reasons
            )
        return out

    def impact(
        self, old: BaseModel | Mapping[str, Any], new: BaseModel | Mapping[str, Any]
    ) -> dict[str, list[StaleReason]]:
        """Nodes whose cache key changes from model ``old`` to ``new``, with reasons.
        Pure: does not consult the store."""
        a, _ = self.compute_inputs(old)
        b, _ = self.compute_inputs(new)
        return {
            n: explain(a[n].doc if n in a else None, b[n].doc)
            for n in self.graph.order
            if n in b and (n not in a or a[n].key != b[n].key)
        }

    def result(self, model: BaseModel | Mapping[str, Any], name: str) -> ResultRecord | None:
        """Stored result of ``name`` for exactly this model — never a stale one."""
        inputs, _ = self.compute_inputs(model)
        if name not in inputs or _uncacheable(inputs[name]):
            return None
        rec = self.store.get(inputs[name].key)
        return None if rec is None else ResultRecord.model_validate(rec)

    # --- execution -----------------------------------------------------------------
    def _emit(self, kind: str, node: str, key: str | None = None, **detail: Any) -> None:
        if self.on_event is None:
            return
        try:
            self.on_event(GraphEvent(kind=kind, node=node, key=key, detail=detail))  # type: ignore[arg-type]
        except Exception:  # pragma: no cover - UI callback bugs must not break a run
            log.exception("graph event callback failed")

    def run(
        self,
        model: BaseModel | Mapping[str, Any],
        *,
        targets: Iterable[str] | None = None,
        cancel: threading.Event | None = None,
    ) -> RunReport:
        """Bring ``targets`` (default: all nodes) and their ancestors up to date.

        Cached results are reused; stale nodes run in topological order, independent nodes in
        parallel. A failure (exception, invalid output, timeout) is recorded and every
        descendant is reported ``blocked`` — downstream nodes never run on stale inputs.
        Setting ``cancel`` stops scheduling, signals running nodes (cooperatively for thread
        nodes, by killing process nodes) and marks unfinished nodes ``cancelled``.
        """
        g = self.graph
        inputs, unavailable = self.compute_inputs(model)
        selected = set(g.order)
        if targets is not None:
            t = set(targets)
            selected = t | g.ancestors(t)
        order = [n for n in g.order if n in selected]
        heads_doc = self.store.get_ref(self._heads_ref) or {}
        heads: dict[str, str] = dict(heads_doc.get("heads", {}))
        report = RunReport()
        outputs: dict[str, BaseModel] = {}
        new_heads: dict[str, str] = {}
        pending: list[str] = []

        for name in order:
            if name in unavailable:
                blocked = unavailable[name].startswith("blocked")
                report.outcomes[name] = "blocked" if blocked else "unavailable"
                if blocked:
                    report.blocked_by[name] = sorted(
                        u for u in g.upstream[name].values() if u in unavailable
                    )
                self._emit("blocked" if blocked else "unavailable", name, reason=unavailable[name])
                continue
            ni = inputs[name]
            rec = None if _uncacheable(ni) else self.store.get(ni.key)
            if rec is not None:
                record = ResultRecord.model_validate(rec)
                report.records[name] = record
                report.outcomes[name] = "cached"
                outputs[name] = g.specs[name].node.produces.model_validate(record.outputs)
                new_heads[name] = ni.key
                self._emit("cached", name, ni.key)
            else:
                pending.append(name)
                reasons = explain(self._previous_doc(name, heads), ni.doc)
                self._emit("stale", name, ni.key, reasons=[r.model_dump() for r in reasons])

        self._schedule(pending, inputs, outputs, report, new_heads, cancel)

        if new_heads:
            update = getattr(self.store, "update_ref", None)
            if update is not None:  # merge under the store's lock (other engines may write)
                update(
                    self._heads_ref,
                    lambda doc: {"heads": {**(doc or {}).get("heads", {}), **new_heads}},
                )
            else:
                heads.update(new_heads)
                self.store.set_ref(self._heads_ref, {"heads": heads})
        return report

    def _schedule(
        self,
        pending: list[str],
        inputs: dict[str, NodeInputs],
        outputs: dict[str, BaseModel],
        report: RunReport,
        new_heads: dict[str, str],
        cancel: threading.Event | None,
    ) -> None:
        g = self.graph
        remaining = list(pending)  # topological order
        running: dict[str, _Running] = {}
        pool = ThreadPoolExecutor(max_workers=self.max_workers, thread_name_prefix="aeroforge-node")
        try:
            while remaining or running:
                if cancel is not None and cancel.is_set():
                    for name, r in running.items():
                        r.cancel.set()
                        report.outcomes[name] = "cancelled"
                        self._emit("cancelled", name, inputs[name].key)
                    for name in remaining:
                        report.outcomes[name] = "cancelled"
                        self._emit("cancelled", name, inputs[name].key)
                    return
                # propagate blocks
                for name in list(remaining):
                    ups = set(g.upstream[name].values())
                    bad = sorted(u for u in ups if report.outcomes.get(u) not in (None, *_OK))
                    if bad:
                        remaining.remove(name)
                        report.outcomes[name] = "blocked"
                        report.blocked_by[name] = bad
                        self._emit("blocked", name, inputs[name].key, blocked_by=bad)
                # submit ready nodes
                for name in list(remaining):
                    if len(running) >= self.max_workers:
                        break
                    ups = set(g.upstream[name].values())
                    if all(report.outcomes.get(u) in _OK for u in ups):
                        remaining.remove(name)
                        running[name] = self._start(pool, name, inputs[name], outputs)
                if not running:
                    if remaining:  # pragma: no cover - would indicate a scheduler bug
                        raise RuntimeError(f"scheduler stalled with {remaining}")
                    return
                futures = [r.future for r in running.values() if r.future is not None]
                wait(futures, timeout=self.poll_interval, return_when=FIRST_COMPLETED)
                now = time.monotonic()
                for name, r in list(running.items()):
                    assert r.future is not None
                    if r.started_mono is not None and not r.started_emitted:
                        r.started_emitted = True
                        self._emit("started", name, inputs[name].key)
                    if r.future.done():
                        del running[name]
                        self._finish(name, r, inputs[name], outputs, report, new_heads, now)
                    elif r.deadline is not None and now > r.deadline:
                        del running[name]
                        r.cancel.set()  # cooperative for threads; kills process nodes
                        err = TimeoutError(f"node exceeded its timeout of {r.timeout} s")
                        self._fail(name, r, inputs[name], report, new_heads, now, err, "")
        finally:
            pool.shutdown(wait=False, cancel_futures=True)

    def _start(
        self, pool: ThreadPoolExecutor, name: str, ni: NodeInputs, outputs: dict[str, BaseModel]
    ) -> _Running:
        spec = self.graph.specs[name]
        payload = _Payload(
            node=spec.node,
            name=name,
            settings=self.graph.settings[name],
            reads=ni.doc["reads"],
            upstream={role: outputs[u] for role, u in self.graph.upstream[name].items()},
            seed=ni.seed,
            solver=ni.solver,
            workdir=_WorkdirFactory(self.workdir, name),
            impl_code=ni.doc["impl"].get("code"),
        )
        r = _Running(
            name=name,
            payload=payload,
            timeout=spec.effective_timeout(),
            input_hash=sha256_hex(ni.doc["reads"]),
        )
        r.future = pool.submit(_worker, r, spec.node.executor)
        return r

    def _base_record(self, name: str, r: _Running, ni: NodeInputs, now: float) -> dict[str, Any]:
        node = self.graph.specs[name].node
        return {
            "key": ni.key,
            "node": name,
            "node_type": node.type_id,
            "node_version": node.version,
            "units": dict(node._units),
            "provenance": node.provenance,
            "fidelity": node.fidelity,
            "solver": None if ni.solver is None else ni.solver.identity,
            "input_hash": r.input_hash or sha256_hex(ni.doc["reads"]),
            "inputs": ni.doc,
            "seed": ni.seed,
            "started_at": r.started_at or datetime.now(UTC).isoformat(timespec="microseconds"),
            "wall_time_s": max(0.0, now - (r.started_mono or now)),
            "uncacheable": ni.doc["impl"].get("uncacheable"),
        }

    def _finish(
        self,
        name: str,
        r: _Running,
        ni: NodeInputs,
        outputs: dict[str, BaseModel],
        report: RunReport,
        new_heads: dict[str, str],
        now: float,
    ) -> None:
        assert r.future is not None
        exc = r.future.exception()
        if exc is not None:
            tb = getattr(exc, "tb", None) or "".join(
                traceback.format_exception(type(exc), exc, exc.__traceback__)
            )
            self._fail(name, r, ni, report, new_heads, now, exc, tb)
            return
        out, warnings, validity = r.future.result()
        record = ResultRecord(
            **self._base_record(name, r, ni, now),
            status="ok",
            outputs=out,
            warnings=warnings,
            validity=[ValidityFlag.model_validate(v) for v in validity],
        )
        self.store.put(ni.key, record.model_dump(mode="json"))
        report.records[name] = record
        report.outcomes[name] = "executed"
        outputs[name] = self.graph.specs[name].node.produces.model_validate(out)
        new_heads[name] = ni.key
        self._emit(
            "finished",
            name,
            ni.key,
            wall_time_s=record.wall_time_s,
            warnings=len(warnings),
            validity_flags=len(validity),
        )

    def _fail(
        self,
        name: str,
        r: _Running,
        ni: NodeInputs,
        report: RunReport,
        new_heads: dict[str, str],
        now: float,
        exc: BaseException,
        tb: str,
    ) -> None:
        type_name = getattr(exc, "type_name", None) or type(exc).__name__
        record = ResultRecord(
            **self._base_record(name, r, ni, now),
            status="failed",
            error=ErrorInfo(type=type_name, message=str(exc), traceback=tb),
        )
        self.store.put_failure(ni.key, record.model_dump(mode="json"))
        report.records[name] = record
        report.outcomes[name] = "failed"
        new_heads[name] = ni.key
        self._emit("failed", name, ni.key, error_type=type_name, message=str(exc))
