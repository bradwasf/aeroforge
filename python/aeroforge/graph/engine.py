"""Analysis graph and execution engine (ARCHITECTURE.md §3). Design notes: docs/modules/graph.md."""

from __future__ import annotations

import contextlib
import dataclasses
import functools
import hashlib
import logging
import math
import multiprocessing
import operator
import os
import secrets
import shutil
import signal
import sys
import tempfile
import threading
import time
import traceback
from collections.abc import Callable, Iterable, Mapping
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from datetime import UTC, datetime
from datetime import time as dtime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict
from pydantic_core import SchemaValidator, core_schema

from aeroforge.graph.checkpoint import Checkpoint, CheckpointError, ref_name, verify_doc
from aeroforge.graph.node import (
    _NAME,
    Accuracy,
    AnalysisNode,
    ErrorInfo,
    NodeCancelledError,
    NodeContext,
    NodeLimits,
    NodeSpec,
    ResolvedSolver,
    ResultRecord,
    SolverResolver,
    SolverUnavailableError,
    ValidityFlag,
    _identity_pass,
    identity_after_lazy_links,
    implementation_identity,
    load_project_extensions,
    loaded_project_extension_files,
)
from aeroforge.graph.store import GraphStore, MemoryStore
from aeroforge.model import pointer as jp
from aeroforge.model.canonical import exact_json, normalize, sha256_hex
from aeroforge.model.migrations import load_aircraft
from aeroforge.portable.limits import (
    ResourceLimitExceeded,
    TreeMonitor,
    apply_rlimits,
    kill_tree,
    process_ended,
    process_started,
)
from aeroforge.project.diff import diff_documents
from aeroforge.project.results import CorruptResultError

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
    "OutputRoundTripError",
    "RunReport",
    "StaleReason",
    "explain",
    "restore_outputs",
]

log = logging.getLogger(__name__)

KEY_SCHEMA = "aeroforge.graph.key/13"
"""Version of the cache-key document layout; changing the layout invalidates all keys.

History: ``/2`` added ``impl`` (class name + source hash, fixed at class creation). ``/3``
(2026-12-10) recomputes ``impl`` when keys are computed, from the methods actually resolved
across the MRO (code objects, defaults and closure values hashed canonically) plus the defining
modules' source, and gives *uncacheable* nodes a one-off nonce. ``/2`` keys could be shared by
factory-made classes with different closure values, by ``type()``-built classes differing only
in ``run``, and by a class whose ``run`` was replaced after creation, so no ``/2`` result may
be reused. ``/4`` (2026-12-10) changes what ``impl.code`` hashes: classes and modules reached
from a node are hashed by content (project code) or by origin (stdlib: interpreter version;
installed distributions: name, version and ``RECORD`` hash; AeroForge itself: a digest of its
package tree) instead of by name; enum and pydantic classes include their methods, validators
and core schema; values are tagged by exact type (subclasses of builtins and of
``numpy.ndarray`` carry their class and state); dicts keep insertion order. ``/3`` keys could
be shared by code that behaves differently, so no ``/3`` result may be reused. ``/5``
(2026-12-10) changes no key field but how outputs are produced: under ``/4`` a returned
``produces`` instance was validated a second time before it was stored, and every stored output
again when it was loaded, so a value-transforming validator could be applied two or three
times. Outputs are now validated exactly once; ``/4`` records may hold values transformed
twice, so no ``/4`` result may be reused. ``/6`` (2026-12-10) changes what ``impl.code``
hashes: a module counts as installed only when its file is listed in its distribution's
``RECORD`` with a matching hash (a stale ``*.egg-info`` made project code look installed); C
functions, numpy ufuncs and extension heap types are keyed by the digest of the extension
binary that defines them (they were keyed by name); ``set``/``frozenset``,
``dict``/``mappingproxy`` and the sign of NaN get distinct tags; frozen pydantic models and
``PrivateAttr`` default factories no longer make a node uncacheable. ``/5`` keys could be
shared by code that behaves differently, and ``/5`` records may hold dict outputs in sorted
instead of produced key order and ``-0.0`` stored as ``0.0``, so no ``/5`` result may be
reused. ``/7`` (2026-12-10) changes what ``impl.code`` hashes: compiled code is keyed by the
binaries that hold its code, read from the object (its ``PyMethodDef``, slot and getset
functions, or the address of a static type), never by the module it names (``/6`` keyed a type
named ``builtins.X``, which is PyO3's default, by the interpreter version); every distribution
whose ``RECORD`` lists a file enters the key; a NaN is keyed by its exact bit pattern. ``/6``
keys could be shared by code that behaves differently, so no ``/6`` result may be reused.
``/8`` (2026-12-10) changes what ``impl.code`` hashes: a heap type is never keyed by the
interpreter's generic code in it (``/7`` keyed every ``type()``-made class of an extension,
hence every Cython-compiled Python class, by the Python version alone) but by the binaries
holding its slots, methods and members, the modules of its Cython methods and the extension
module that exposes it; a C type's bases enter its key; the non-system shared libraries an
extension links enter its key; a complex number is keyed by the bits of its two parts. ``/7``
keys could be shared by code that behaves differently, so no ``/7`` result may be reused.
``/9`` (2026-12-10) changes what ``impl.code`` hashes: compiled code of a project extension
module carries the Python code its module namespace holds (functions, classes, modules:
Cython's ``from helper import h``), and a compiled class the Python functions in its own
namespace; every class reached carries its metaclass (``/8`` keyed only the node class's own);
a linked library matched both by file name and by ``DT_SONAME`` to two files is ambiguous.
``/8`` keys could be shared by code that behaves differently, so no ``/8`` result may be
reused. ``/10`` (2026-12-10) changes what ``impl.code`` hashes: a project extension's namespace
and a project compiled class's namespace are keyed by value (``/9`` kept only plain functions,
classes and modules, so an ``lru_cache`` helper, a ``partial``, imported data or another
extension's compiled function was left out); a node reaching compiled code of any project
extension carries every loaded project extension (binary and namespace), because a Cython
``cimport`` calls another module's code through a capsule that no namespace shows; the node
class's metaclass carries its own metaclass. ``/9`` keys could be shared by code that behaves
differently, so no ``/9`` result may be reused. ``/11`` (2026-12-10) changes what
``project_extensions`` holds: a loaded project extension that the walk did not reach and that
exports no capsule is keyed by its binary only (``/10`` read its namespace, so a ``Path`` or a
logger there made unrelated nodes uncacheable); a project extension image whose module left
``sys.modules`` is keyed by its image id; ``ModuleType`` subclasses are listed; below a project
extension's namespace a function inside a container carries the globals it reads; paths,
compiled patterns and bare ``object()`` sentinels have canonical forms. ``/10`` keys could be
shared by code that behaves differently, so no ``/10`` result may be reused. ``/12`` (issue
#50): numpy's array-function dispatchers (``np.sum``, ``np.interp``, ...) have a canonical
form; every loaded project extension is keyed by binary and namespace, also when the walk did
not reach it; a bare ``object()`` sentinel is keyed by the order in which the walk met it; a
project extension image whose module left ``sys.modules`` makes the node uncacheable. ``/11``
keys could be shared by code that behaves differently, so no ``/11`` result may be reused.
``/13`` (issue #185): an attribute chain through a submodule of the stdlib, AeroForge or an
installed distribution that is not imported yet is keyed by that submodule's origin, read from
its file (``/12`` keyed it as unresolved), and ``impl.not_imported`` names such submodules so a
node process or a worker that has imported them keys the chain the same way; once imported, a
submodule is followed by value as before, so the key changes once when it loads. A project
submodule not imported yet, or a name only a module's ``__getattr__`` provides, makes the node
uncacheable. A ``/12`` key computed before a lazily loaded project submodule was imported did
not cover its code, so ``/12`` keys could be shared by code that behaves differently, and no
``/12`` result may be reused.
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
    impl_not_imported: list[str] = field(default_factory=list)
    """Installed submodules the engine's process had not imported when it keyed the node
    (``impl.not_imported``): the node process keys them the same way."""
    extensions: list[tuple[str, str | None]] = field(default_factory=list)
    """Project extension modules loaded in the engine's process, ``(name, file)``: a spawned
    child loads them before checking the identity, which covers them."""
    orphans: list[str] = field(default_factory=list)
    """Project extension binaries loaded in the engine's process whose module left
    ``sys.modules`` and that the node reaches: a child cannot load them."""
    key: str | None = None
    """Cache key, for checkpoints; ``None`` for an uncacheable node (no checkpoint)."""
    resume: tuple[int, Any] | None = None
    """Verified checkpoint ``(seq, state)`` to resume from."""
    limits: NodeLimits | None = None
    """Run-time limits (``None``: none); a node with limits runs in a process."""


@dataclass
class _Running:
    name: str
    payload: _Payload
    timeout: float | None
    executor: str = "thread"
    on_checkpoint: Callable[[dict[str, Any]], None] | None = None
    notes: list[str] = field(default_factory=list)
    """Warnings the engine adds to the node's record (checkpoint resumed or ignored, ...)."""
    limit_poll_s: float = 0.05
    start_grace_s: float = 10.0
    """Wall-clock time a limited process node has to send ``start`` before the engine's
    first sample, taken at spawn, becomes its CPU baseline (issue #101)."""
    remote: Any = None
    """:class:`aeroforge.worker.client.WorkerClient` for ``executor == "remote"``."""
    uncacheable: str | None = None
    """Why the node is uncacheable (no remote job can then be built), for the error."""
    job: tuple[str, dict[str, Any]] | None = None
    """``(spec_id, spec)`` sent to the remote worker."""
    cancel: threading.Event = field(default_factory=threading.Event)
    future: Future[Any] | None = None
    started_mono: float | None = None
    started_at: str = ""
    deadline: float | None = None
    started_emitted: bool = False
    input_hash: str = ""


# --- node outputs: validated exactly once ----------------------------------------------
# A node's output is validated once, where it is produced: a returned mapping goes through
# ``produces.model_validate``; a returned instance was validated when the node constructed
# it and is not validated again. The record stores that instance's JSON dump. Every later
# instance (the upstream value handed to consumers, a cache hit, a restart, a result read in
# another process) is rebuilt from the stored JSON by ``restore_outputs``. It uses the
# ``produces`` core schema with every user-written validator removed, so pydantic still
# converts JSON forms back to Python types and enforces types, constraints, per-model config
# and ``extra`` (a tampered record is validated), while value-transforming validators are not
# applied a second time. The rebuilt instance must dump to exactly the stored JSON. At the
# node boundary it must also equal the returned instance (same types and values, including
# private attributes), or the node fails: the cache can then never hand a consumer an
# instance that differs from the one the node produced.

_WRAPPING_VALIDATORS = frozenset({"function-before", "function-after", "function-wrap"})
_NO_RECURSE = frozenset({"metadata", "serialization", "function", "cls", "config"})
_LIBRARY_TOPS = frozenset({"pydantic", "pydantic_core", *sys.stdlib_module_names})
_restorers: dict[type[BaseModel], SchemaValidator] = {}
_restorers_lock = threading.Lock()


class OutputRoundTripError(ValueError):
    """A ``produces`` instance cannot be rebuilt exactly from its own JSON dump without
    re-running its validators (for example a plain validator, ``model_post_init`` or custom
    ``__init__`` that changes values, or state that is not serialised)."""


def _library_function(fn: Any) -> bool:
    """True for pydantic, pydantic-core and standard-library callables (type conversions such
    as ``Path`` or ``use_enum_values``); False for user-written validators. A wrong guess is
    safe: a stripped type conversion or a re-run transform makes the rebuilt instance differ,
    which the node-boundary check rejects."""
    while isinstance(fn, functools.partial):
        fn = fn.func
    mod = getattr(fn, "__module__", None)
    return isinstance(mod, str) and mod.partition(".")[0] in _LIBRARY_TOPS


def _fields_as_typed_dict(fields: dict[str, Any], config: Any) -> core_schema.CoreSchema:
    """A ``model-fields`` schema as a ``typed-dict`` one carrying the model's own config
    (pydantic-core reuses a model class's prebuilt validator for ``model`` nodes, which would
    run every validator again; a typed dict keeps the per-model config scope instead)."""
    td_fields = {}
    for name, f in fields["fields"].items():
        td_fields[name] = core_schema.typed_dict_field(
            f["schema"],
            required=f["schema"].get("type") != "default",
            validation_alias=f.get("validation_alias"),
            serialization_alias=f.get("serialization_alias"),
        )
    return core_schema.typed_dict_schema(
        td_fields,
        extras_schema=fields.get("extras_schema"),
        extra_behavior=fields.get("extra_behavior"),
        strict=fields.get("strict"),
        config=config,
    )


def _constructor(cls: type[BaseModel], root: bool) -> Callable[[Any], BaseModel]:
    """Build a ``cls`` instance from already-validated values with ``model_construct`` (no
    validators, no custom ``__init__``; ``model_post_init`` and private-attribute defaults
    run as for any ``model_construct``)."""

    def build(v: Any) -> BaseModel:
        return cls.model_construct(v) if root else cls.model_construct(**v)

    return build


def _without_user_validators(s: Any) -> Any:
    """Copy of a core schema without user-written before/after/wrap validators; ``model``
    nodes become their field schema followed by ``model_construct``."""
    if isinstance(s, list):
        return [_without_user_validators(v) for v in s]
    if not isinstance(s, dict):
        return s
    kind = s.get("type")
    if not isinstance(kind, str):  # a mapping of names (e.g. a model field called "type")
        return {k: _without_user_validators(v) for k, v in s.items()}
    if kind in _WRAPPING_VALIDATORS:
        fn = s.get("function", {}).get("function")
        inner = s.get("schema")
        if not _library_function(fn) and isinstance(inner, dict):
            if "ref" not in s or "ref" not in inner:
                out = _without_user_validators(inner)
                return {**out, "ref": s["ref"]} if "ref" in s else out
    if kind == "model":
        root = bool(s.get("root_model"))
        inner = _without_user_validators(s["schema"])
        if not root and inner.get("type") == "model-fields":
            inner = _fields_as_typed_dict(inner, s.get("config"))
        out = core_schema.no_info_after_validator_function(_constructor(s["cls"], root), inner)
        return {**out, "ref": s["ref"]} if "ref" in s else out
    if kind == "dataclass" and "generic_origin" not in s:
        # same reason (prebuilt validator); a ``__post_init__`` that changes values is caught
        # by the round-trip checks
        s = {**s, "generic_origin": s["cls"]}
    return {k: (v if k in _NO_RECURSE else _without_user_validators(v)) for k, v in s.items()}


def _restorer(cls: type[BaseModel]) -> SchemaValidator:
    with _restorers_lock:
        v = _restorers.get(cls)
        if v is None:
            if not cls.__pydantic_complete__:
                cls.model_rebuild()
            v = SchemaValidator(_without_user_validators(cls.__pydantic_core_schema__))
            _restorers[cls] = v
        return v


def restore_outputs(cls: type[BaseModel], data: Mapping[str, Any]) -> BaseModel:
    """Instance of ``cls`` from stored, already validated JSON outputs ``data``.

    User-written validators are not run again. Types, constraints, per-model config and
    ``extra`` are enforced by pydantic, and the instance must dump to exactly ``data``;
    otherwise this raises pydantic's ``ValidationError`` or :class:`OutputRoundTripError`
    (both ``ValueError``).

    The comparison is exact: object key order and float bit patterns (``-0.0``) must
    match too, so a stored dict is served in the order it was produced."""
    want = normalize(dict(data), keep_negative_zero=True)
    inst = _restorer(cls).validate_python(want, by_alias=True, by_name=True)
    if type(inst) is not cls:  # pragma: no cover - the top-level node always builds ``cls``
        raise OutputRoundTripError(f"{cls.__name__}: restored a {type(inst).__name__}")
    got = normalize(inst.model_dump(mode="json"), keep_negative_zero=True)
    if exact_json(got) != exact_json(want):
        paths = [c.path for c in diff_documents(want, got, with_units=False)][:5]
        where = f"differs at {paths}" if paths else "differs in key order or the sign of zero"
        raise OutputRoundTripError(
            f"{cls.__name__}: the stored outputs do not reproduce themselves without "
            f"re-running validators ({where})"
        )
    return inst


def _same_tz(a: Any, b: Any) -> bool:
    """Same time zone object: same type and equal (``ZoneInfo`` by key, fixed offsets by
    offset). A ``ZoneInfo`` or ``datetime.timezone`` is not the pydantic ``TzInfo`` that JSON
    restores, even at the same offset: other dates and ``tzname()`` can differ."""
    if a is None or b is None:
        return a is b
    return type(a) is type(b) and (a is b or a == b)


def _same(a: Any, b: Any) -> bool:
    """Deep equality that also requires identical types at every level, float bit patterns
    (``-0.0`` is not ``0.0``), dict key order, and for datetimes and times the same wall
    fields, ``fold`` and time-zone object."""
    if type(a) is not type(b):
        return False
    if isinstance(a, float):
        return a.hex() == b.hex()
    if isinstance(a, datetime | dtime):
        return (
            a.replace(tzinfo=None) == b.replace(tzinfo=None)
            and a.fold == b.fold
            and _same_tz(a.tzinfo, b.tzinfo)
        )
    if isinstance(a, BaseModel):
        return _same_model_state(a, b)
    if isinstance(a, dict):
        return list(a) == list(b) and all(_same(a[k], b[k]) for k in a)
    if isinstance(a, list | tuple):
        return len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b, strict=True))
    if dataclasses.is_dataclass(a):
        return all(_same(getattr(a, f.name), getattr(b, f.name)) for f in dataclasses.fields(a))
    if getattr(a, "shape", None) != getattr(b, "shape", None):
        return False
    if getattr(a, "dtype", None) != getattr(b, "dtype", None):
        return False
    try:
        eq = a == b
        return eq if isinstance(eq, bool) else bool(eq.all())
    except Exception:
        return False


def _same_model_state(a: BaseModel, b: BaseModel) -> bool:
    return (
        _same(a.__dict__, b.__dict__)
        and _same(a.__pydantic_extra__, b.__pydantic_extra__)
        and _same(a.__pydantic_private__, b.__pydantic_private__)
    )


def _validate_outputs(node: type[AnalysisNode], result: Any) -> dict[str, Any]:
    """Validate a node's return value once and return its JSON outputs."""
    produces = node.produces
    if isinstance(result, BaseModel):
        if not isinstance(result, produces):
            raise TypeError(
                f"{node.__name__} returned {type(result).__name__}, expected {produces.__name__}"
            )
        inst = result  # validated when the node constructed it: not validated again
    else:
        inst = produces.model_validate(dict(result))
    # exact form: key order and -0.0 kept; rejects non-finite values
    out = normalize(inst.model_dump(mode="json"), keep_negative_zero=True)
    # the stored form must rebuild exactly this instance without re-running validators (this
    # also type-checks an instance the node built with ``model_construct``); a failure here
    # is the node's failure, never a bad record
    rebuilt = restore_outputs(produces, out)
    if not _same_model_state(inst, rebuilt):
        raise OutputRoundTripError(
            f"{node.__name__}: the {produces.__name__} instance rebuilt from the stored outputs "
            "differs from the one the node returned (types, values or private attributes); "
            "keep every value in serialised fields and compute derived state in "
            "model_post_init or a computed_field; a datetime must carry the tzinfo JSON "
            "restores (naive, or pydantic's TzInfo from parsing an ISO string), not a "
            "ZoneInfo or datetime.timezone"
        )
    return out


_Outcome = tuple[dict[str, Any], list[str], list[dict[str, Any]], dict[str, dict[str, Any]]]


def _execute_payload(
    p: _Payload,
    cancel: threading.Event | None,
    deadline: float | None,
    sink: Callable[[dict[str, Any]], None] | None = None,
) -> _Outcome:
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
    if p.key is not None and sink is not None:
        ctx.checkpoint = Checkpoint(p.key, p.resume, sink, ctx.check_cancelled)
    result = p.node().run(ctx)
    out = _validate_outputs(p.node, result)
    if ctx._workdir is not None:  # success: scratch space is no longer needed
        shutil.rmtree(ctx._workdir, ignore_errors=True)
    unknown = sorted(set(ctx.accuracy) - set(p.node._units))
    if unknown:
        raise ValueError(f"accuracy reported for unknown outputs {unknown}")
    return (
        out,
        ctx.warnings,
        [v.model_dump(mode="json") for v in ctx.validity],
        {k: a.model_dump(mode="json") for k, a in ctx.accuracy.items()},
    )


def _child_main(conn: Any, p: _Payload, deadline: float | None,
                poll_s: float = 0.05) -> None:  # pragma: no cover
    lock = threading.Lock()  # the CPU reporter thread sends on the same pipe
    stop = threading.Event()

    def send(m: Any) -> None:
        with lock:
            if not conn.closed:
                conn.send(m)

    _own_process_group()
    try:
        # a spawned child re-imports the node class from disk: refuse to run code that
        # differs from what the cache key describes (source edited after the parent imported)
        if p.impl_code is not None:
            # the key covers the project extensions loaded in the engine's process:
            # load the same ones here, or fail (never run under a key for other code)
            load_project_extensions(p.extensions)
            # a submodule (or a name a module __getattr__ provides) the engine's process
            # had loaded: load it here too, as the node's code is about to; one it had not
            # imported is keyed here as not imported
            now = identity_after_lazy_links(
                p.node, implementation_identity(p.node, not_imported=p.impl_not_imported),
                p.impl_code, p.impl_not_imported)
            if now.get("code") != p.impl_code:
                raise RuntimeError(
                    f"{p.node.__qualname__}: the implementation loaded in the node process "
                    "differs from the one the cache key was computed for: "
                    + _identity_mismatch_cause(p.extensions, now)
                )
        if p.limits is not None and p.limits.cpu_seconds is not None and os.name == "posix":
            # OS backstop for the parent's sampling: RLIMIT_CPU counts this process's CPU
            # time since it started, so the node's budget is added to what start-up used
            for note in apply_rlimits(time.process_time() + p.limits.cpu_seconds, None,
                                      cpu_grace_s=1.0):
                send(("note", note))
            # the CPU time of this process's reaped children (RUSAGE_CHILDREN), which psutil
            # cannot read from outside on macOS: the parent adds it to its tree sample
            threading.Thread(target=_report_reaped_cpu, args=(send, stop, poll_s),
                             daemon=True, name="aeroforge-cpu-report").start()
        send(("start", time.process_time(), _reaped_cpu()))
        out = _execute_payload(p, None, deadline, lambda doc: send(("ckpt", doc)))
        _kill_own_descendants()
        send(("ok", *out))
    except BaseException as e:
        _kill_own_descendants()
        send(("err", type(e).__name__, str(e), traceback.format_exc()))
    finally:
        stop.set()
        with lock:
            conn.close()


def _own_process_group() -> None:  # pragma: no cover - runs in the node process
    """POSIX (issue #186): make this node process the leader of a session, and so of a
    process group, of its own.

    Every process it starts joins that group unless it leaves it (a new session or group,
    as the solver runner's subprocesses do), so the engine can kill what the node leaves
    behind even after the node process has exited (:func:`_kill_node_group`). A new
    session, not only a new group: a background group of the terminal's session is stopped
    (``SIGTTOU``, ``SIGTTIN``) when one of its processes sets the terminal's attributes or
    reads from it, and the engine would wait on it forever; in a session of its own the node
    has no controlling terminal. Standard input becomes the null device (the terminal is
    not the node's to read). The node process itself cannot call ``os.setsid()`` (it leads
    a group already: ``EPERM``); processes it starts can.

    Out of the engine's group, the node no longer gets the signals sent to it (a terminal's
    Ctrl-C, a ``killpg`` of the engine's group): a watcher thread kills this process's
    descendants and its group, this process included, once the engine's process has exited
    (the multiprocessing parent sentinel, confirmed by the parent PID changing), and the
    engine cancels its running nodes when :meth:`Engine.run` ends with an exception."""
    if os.name != "posix":
        return
    try:
        os.setsid()
    except OSError:
        return
    with contextlib.suppress(OSError):
        nul = os.open(os.devnull, os.O_RDONLY)
        if nul != 0:
            os.dup2(nul, 0)
            os.close(nul)
    parent = multiprocessing.parent_process()
    if parent is None or parent.pid is None:
        return
    ppid, sentinel = parent.pid, parent.sentinel

    def watch() -> None:
        from multiprocessing.connection import wait as wait_fds

        with contextlib.suppress(OSError, ValueError):
            wait_fds([sentinel])
        while os.getppid() == ppid:  # never on a spurious wake-up: the PPID changes on exit
            time.sleep(0.1)
        _kill_own_descendants()  # sessions of their own included (solver subprocesses)
        os.killpg(0, signal.SIGKILL)

    threading.Thread(target=watch, daemon=True, name="aeroforge-engine-watch").start()


def _kill_own_descendants() -> None:  # pragma: no cover - runs in the node process
    """POSIX (issue #186): kill every process this node process started that is still running,
    before it reports its result, so nothing it started outlives it whatever the engine
    sees next. Its current descendants, sessions of their own included (psutil); one
    whose parent exited first was re-parented and is no longer a descendant: if it is still
    in this process group, :func:`_kill_node_group` in the engine ends it."""
    if os.name != "posix":
        return
    try:
        import psutil

        kids = psutil.Process().children(recursive=True)
    except Exception:
        return
    for k in kids:
        with contextlib.suppress(Exception):  # psutil re-checks each process's identity
            k.kill()


def _kill_node_group(pid: int) -> None:
    """POSIX (issue #186): SIGKILL what is left of process group ``pid``, the group the node
    process ``pid`` leads (:func:`_own_process_group`), whether or not that process is
    still running: a process the node started and left behind, re-parented when its parent
    exited, is no longer found among the node's descendants.

    Never an unrelated group: while the node process is our unreaped child (running or a
    zombie; ``waitid`` with ``WNOWAIT`` does not reap it) its PID, and so its group ID,
    cannot be reused. Once it has been reaped (by the engine, or by multiprocessing's
    clean-up of finished children when another node process starts), POSIX ``fork()``
    still never gives a new process an ID that matches an active process group ID: while
    any member of the group is alive, no other process can have PID ``pid``. So a process
    that has PID ``pid`` now means the group is gone, and nothing is sent; otherwise the
    group is ours or empty. As with psutil's identity check before a kill, a PID that is
    reused between this check and the ``killpg`` (the whole PID space cycled in that time)
    is not excluded."""
    if os.name != "posix":
        return
    try:
        os.waitid(os.P_PID, pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
    except ChildProcessError:  # reaped already: is PID ``pid`` someone else's now?
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            pass  # free: the group, if any member is left, is the node's
        except OSError:
            return  # EPERM: another user's process has that PID
        else:
            return
    try:
        os.killpg(pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        # ESRCH: no member left. EPERM: on macOS, a group whose only member is a zombie
        pass


def _arm_job_cpu_backstop(job: Any, cpu_seconds: float, notes: list[str]) -> None:
    """Windows counterpart of the node's ``RLIMIT_CPU`` backstop (issue #25;
    ``test_job_cpu_backstop_when_sampling_is_too_slow``): the job-wide user-time
    limit, set when ``start`` arrives, counts from then (the system adds the time already used)
    and allows the same 1 s grace."""
    try:
        job.set_job_cpu_limit(cpu_seconds + 1.0)
    except OSError as e:
        notes.append(f"Job Object CPU-time backstop not applied: {e}")


def _reaped_cpu() -> float:  # pragma: no cover - runs in the node process
    """User + system time of this process's reaped children [s] (0 where unavailable)."""
    if os.name != "posix":
        return 0.0
    import resource

    ru = resource.getrusage(resource.RUSAGE_CHILDREN)
    return float(ru.ru_utime + ru.ru_stime)


def _report_reaped_cpu(send: Callable[[Any], None], stop: threading.Event,
                       poll_s: float) -> None:  # pragma: no cover - runs in the node process
    while not stop.wait(poll_s):
        try:
            send(("reaped_cpu", _reaped_cpu()))
        except (OSError, ValueError):  # the pipe is closed: the run is over
            return


def _identity_mismatch_cause(
    parent: list[tuple[str, str | None]], now: dict[str, Any]
) -> str:  # pragma: no cover - runs in the node process
    """Why a node process computed another identity than the engine's process: the
    project extensions loaded here that the engine's process did not have, or had from
    another file; otherwise an uncacheable reason here, or an edit of the source."""
    mine = dict(loaded_project_extension_files())
    theirs = dict(parent)

    def real(f: str | None) -> str | None:
        return os.path.realpath(f) if f else None

    extra = sorted(n for n in mine if n not in theirs)
    moved = sorted(n for n in mine if n in theirs and real(mine[n]) != real(theirs[n]))
    parts = [
        f"project extension {n!r} is {mine[n]} here, {theirs[n]} in the engine's process"
        for n in moved
    ]
    parts += [
        f"project extension {n!r} ({mine[n]}) is loaded here but was not in the engine's process"
        for n in extra
    ]
    if parts:
        return "; ".join(parts)
    if now.get("uncacheable"):
        return f"here it is uncacheable: {now['uncacheable']}"
    return "was the source edited after the engine imported it?"


def _pipe_ready(conn: Any, timeout: float) -> bool:
    """``conn.poll(timeout)``, and also True once the node process's end of the pipe is closed,
    so the ``recv()`` that follows returns what is left or raises ``EOFError``. On POSIX
    ``poll`` reports end-of-file as readable; on Windows ``PipeConnection.poll`` calls
    ``PeekNamedPipe``, which raises ``BrokenPipeError`` instead (seen on Windows Server 2025:
    a node process that died without a final message was reported as ``BrokenPipeError``)."""
    try:
        return bool(conn.poll(timeout))
    except BrokenPipeError:
        return True


def _run_in_process(r: _Running) -> _Outcome:
    if r.payload.orphans:
        raise RuntimeError(
            f"{r.payload.node.__qualname__}: the engine's process holds the project extension "
            f"binary {r.payload.orphans[0]}, whose module was removed from sys.modules, and "
            "the node reaches compiled project code that may call it; a node process cannot "
            "load that image, so it would run other code. Run the node with "
            "executor = \"thread\", or restart the process (graph.md, 'Execution')"
        )
    mp = multiprocessing.get_context("spawn")
    recv, send = mp.Pipe(duplex=False)
    proc = mp.Process(
        target=_child_main,
        args=(send, r.payload, r.deadline, r.limit_poll_s),
        daemon=True,
        name=f"aeroforge-node-{r.name}",
    )
    proc.start()
    # the supervised server's reaper kills this tree if the server itself is killed (#120)
    process_started(proc.pid)
    send.close()
    lim = r.payload.limits
    from aeroforge.portable.limits import job_cpu_exceeded, open_tree_job

    # set up inside the ``try`` below: if this raises, its ``finally`` still kills the node
    # process and reports it ended (#120)
    job: Any = None
    monitor: TreeMonitor | None = None
    spawn_cpu = 0.0
    grace_end = time.monotonic() + r.start_grace_s
    baseline: float | None = None  # tree CPU time the engine measured when the node started [s]
    reaped0 = math.inf  # the node process's reported RUSAGE_CHILDREN when it started [s]
    reaped_raw = 0.0  # its latest reported RUSAGE_CHILDREN [s]
    last_cpu: float | None = None
    subject = f"node {r.name!r}"
    msg: Any = None
    next_sample = 0.0

    def reported(m: Any, i: int) -> float:
        """A CPU time [s] the node process reported; anything not finite and >= 0 is 0."""
        try:
            v = float(m[i])
        except (TypeError, ValueError, IndexError):
            return 0.0
        return v if math.isfinite(v) and v >= 0 else 0.0

    def set_reaped() -> None:
        # the reported reaped-children time counts only from the node's start (no double
        # counting of start-up children). reaped0 only ever decreases: a forged report can
        # make the engine count more, never less, than the genuine reports say (issue #90)
        if monitor is not None and baseline is not None:
            monitor.root_reaped_cpu = max(0.0, reaped_raw - reaped0)

    def take(m: Any) -> bool:
        """Handle one message; True if it is the final one."""
        nonlocal baseline, reaped0, reaped_raw
        if m[0] == "start":
            # The CPU baseline is measured here, in the engine's process, with psutil when the
            # first ``start`` arrives: never the value the node process reports, which code
            # that ran before the wrapper (a node module imported while the payload is
            # unpickled) could forge. Later ``start`` messages never move it (PR #78
            # re-review, issue #90). The CPU the node uses between the wrapper sending
            # ``start`` and this sample (one pipe poll, ~20 ms) is not counted: the limit
            # stays a lower bound. Only the reaped-children part of the report is used, to
            # leave start-up children out, and it can only lower that offset.
            reaped0 = min(reaped0, reported(m, 2))
            if baseline is None:
                if monitor is not None:
                    monitor.root_reaped_cpu = 0.0
                    baseline = monitor.sample().cpu_seconds
                else:
                    baseline = 0.0
                if job is not None and lim is not None and lim.cpu_seconds is not None:
                    _arm_job_cpu_backstop(job, lim.cpu_seconds, r.notes)
            set_reaped()
            return False
        if m[0] == "reaped_cpu":
            reaped_raw = reported(m, 1)
            if baseline is not None:
                # RUSAGE_CHILDREN never decreases: a genuine report bounds the start value
                reaped0 = min(reaped0, reaped_raw)
            set_reaped()
            return False
        if m[0] == "ckpt":
            if r.on_checkpoint is not None:
                r.on_checkpoint(m[1])
            return False
        if m[0] == "note":
            r.notes.append(str(m[1]))
            return False
        return True

    def died() -> BaseException:
        """The error for a node process that ended without a final message."""
        proc.join()
        sigxcpu = getattr(signal, "SIGXCPU", None)
        if (lim is not None and lim.cpu_seconds is not None and sigxcpu is not None
                and proc.exitcode == -sigxcpu):
            return ResourceLimitExceeded("cpu_time", lim.cpu_seconds, last_cpu,
                                         "RLIMIT_CPU (SIGXCPU)", subject)
        if lim is not None and lim.cpu_seconds is not None and job_cpu_exceeded(job,
                                                                              proc.exitcode):
            return ResourceLimitExceeded("cpu_time", lim.cpu_seconds, last_cpu,
                                         "Job Object PerJobUserTimeLimit", subject)
        return RuntimeError(f"node process exited with code {proc.exitcode}")

    try:
        # Windows (issues #25/#90/#120; docs/platforms.md): every node process
        # runs in a kill-on-close Job Object. Closing it below ends the node's whole tree, and
        # so does the end of the service, however it ends: the system closes the service's
        # handles. With limits, its accounting also counts every descendant, short-lived ones
        # included. None elsewhere (POSIX: the cancellation below, and the reaper).
        job, job_note = open_tree_job(proc)
        if job_note:
            r.notes.append(job_note if lim is not None else
                           f"{job_note.rsplit(':', 1)[0]}: the node's process tree is not ended "
                           "by the system if the service is killed")
        monitor = (TreeMonitor(proc.pid, job=job)
                   if lim is not None and proc.pid is not None else None)
        # the engine's first sample of the node process's tree, taken at spawn: the CPU baseline
        # of a node that sends no ``start`` within the grace (issue #101)
        spawn_cpu = monitor.sample().cpu_seconds if monitor is not None else 0.0
        while True:
            if _pipe_ready(recv, 0.02):  # also true at EOF (child died without sending)
                try:
                    m = recv.recv()
                except EOFError:
                    raise died() from None
                if take(m):
                    msg = m
                    break
                # no ``continue``: cancellation and the limit sampling below are timed, not
                # gated on a quiet pipe, so a node that floods messages cannot suspend them
                # (PR #98 review)
            if r.cancel.is_set():
                raise NodeCancelledError(r.name)
            if baseline is None and monitor is not None and time.monotonic() >= grace_end:
                # No ``start`` within the grace: code that ran before the wrapper (a node
                # module imported while the payload is unpickled) is still running, or
                # never let the wrapper start. Without a baseline such a node had no CPU
                # limit at all, only its wall-clock timeout (issue #101). The baseline is
                # now the engine's sample at spawn, so every CPU second since the spawn
                # counts (start-up included: the limit over-counts here, never under).
                # A ``start`` arriving later does not move it.
                baseline = spawn_cpu
                monitor.root_reaped_cpu = 0.0
                r.notes.append(
                    f"no start message within {r.start_grace_s:g} s of spawning the node "
                    "process: its CPU time is counted from the spawn, start-up included")
                if job is not None and lim is not None and lim.cpu_seconds is not None:
                    _arm_job_cpu_backstop(job, lim.cpu_seconds, r.notes)  # Windows (#25)
            if monitor is not None and lim is not None and time.monotonic() >= next_sample:
                next_sample = time.monotonic() + r.limit_poll_s
                smp = monitor.sample()
                if lim.memory_bytes is not None and smp.rss_bytes > lim.memory_bytes:
                    raise ResourceLimitExceeded("memory", lim.memory_bytes, smp.rss_bytes,
                                                "psutil process-tree sampling", subject)
                if baseline is not None:
                    last_cpu = smp.cpu_seconds - baseline
                    if lim.cpu_seconds is not None and last_cpu > lim.cpu_seconds:
                        raise ResourceLimitExceeded("cpu_time", lim.cpu_seconds, last_cpu,
                                                    "psutil process-tree sampling", subject)
            if not proc.is_alive():
                final = False
                while _pipe_ready(recv, 0):
                    try:
                        m = recv.recv()
                    except EOFError:
                        break
                    if take(m):
                        msg, final = m, True
                        break
                if final:
                    break
                raise died()
    finally:
        if proc.is_alive():
            # the node process and everything it started (solver subprocesses run in their
            # own sessions, so killing the node process alone would orphan them). Unreaped
            # here, so its PID is still its own
            if monitor is not None:
                monitor.kill()
            else:
                kill_tree(proc.pid)
            _kill_node_group(proc.pid)
            proc.join(2.0)
            if proc.is_alive():  # pragma: no cover
                proc.kill()
        else:
            # is_alive() has reaped the node process: its PID may already be reused, so only
            # the process the monitor holds (identity-checked) and the descendants it has
            # seen are killed, never the tree of whatever has that PID now; and what is
            # left of the node's process group, limits or not (issue #186)
            if monitor is not None:
                monitor.kill(include_root=False)
            _kill_node_group(proc.pid)
        proc.join()
        process_ended(proc.pid)
        recv.close()
        if job is not None:
            job.close()  # KILL_ON_JOB_CLOSE: nothing the node started outlives it
    if msg is None:
        raise RuntimeError(f"node process exited with code {proc.exitcode}")
    if msg[0] == "ok":
        return msg[1], msg[2], msg[3], msg[4]
    raise NodeExecutionError(msg[1], msg[2], msg[3])


def _run_remote(r: _Running) -> _Outcome:
    if r.remote is None:
        raise RuntimeError(f"node {r.name!r} is marked remote but the engine has no remote "
                           "worker (Engine(remote=...))")
    if r.job is None:
        raise RuntimeError(f"node {r.name!r} is uncacheable ({r.uncacheable}): a worker "
                           "cannot verify which code to run, so it runs only locally")
    resp = r.remote.submit(*r.job, cancel=r.cancel)
    res = resp["result"]
    if res["status"] != "ok":
        err = res.get("error") or {}
        raise NodeExecutionError(str(err.get("type")), str(err.get("message")),
                                 f"remote worker result {resp['result_id']}")
    note = f"computed by a remote worker: result {resp['result_id']}"
    # the worker's outputs pass the node's own schema like a local result (review F1), and
    # must already be in the stored form that schema produces: the record keeps the
    # verified bytes, never a different value
    try:
        outputs = _validate_outputs(r.payload.node, res["outputs"])
    except Exception as e:
        raise NodeExecutionError(
            type(e).__name__,
            f"the remote worker's outputs fail {r.payload.node.produces.__name__}: {e}",
            f"remote worker result {resp['result_id']}") from e
    if exact_json(outputs) != exact_json(res["outputs"]):
        raise NodeExecutionError(
            "OutputRoundTripError",
            f"the remote worker's outputs are not in the form {r.payload.node.produces.__name__} "
            "produces (validating them changed them)",
            f"remote worker result {resp['result_id']}")
    unknown = sorted(set(res["accuracy"]) - set(r.payload.node._units))
    if unknown:
        raise NodeExecutionError("ValueError", f"accuracy reported for unknown outputs {unknown}",
                                 f"remote worker result {resp['result_id']}")
    return outputs, [note, *res["warnings"]], res["validity"], res["accuracy"]


def _worker(r: _Running, executor: str) -> _Outcome:
    r.started_at = datetime.now(UTC).isoformat(timespec="microseconds")
    r.started_mono = time.monotonic()
    if r.timeout is not None:
        r.deadline = r.started_mono + r.timeout
    if executor == "remote":
        return _run_remote(r)
    if executor == "process":
        return _run_in_process(r)
    return _execute_payload(r.payload, r.cancel, r.deadline, r.on_checkpoint)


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
    default_limits
        Per-node CPU-time / memory limits (:class:`~aeroforge.graph.node.NodeLimits`):
        applied where a node's :attr:`NodeSpec.limits` leaves a field unset, and a ceiling
        for the fields it sets (a node's own limit can only tighten a default; see
        :meth:`NodeLimits.within`). A node with any limit runs in its own process.
    allow_limits_above_default
        Keep a node's own limit even where it exceeds ``default_limits`` (the lowered field is
        otherwise noted on the record). The service sets it only for a run a human session
        approved with ``override_budget``, so a graph edited by an AI agent can never loosen
        the user's limits. It also keeps a node's own wall-clock timeout above
        ``default_timeout_s``.
    default_timeout_s
        Wall-clock timeout ceiling of every node [s] (finite, > 0; ``None``: none). A node
        without its own timeout (:meth:`NodeSpec.effective_timeout`) gets it; a node's own
        timeout may only tighten it (:meth:`NodeSpec.timeout_within`), as for
        ``default_limits``. The service passes the human-only execution setting
        ``node_timeout_s``.
    memory_budget_bytes
        Resident-memory budget of the run's analysis nodes together [bytes] (``None``: none).
        Each local node's memory limit is capped at ``memory_budget_bytes // max_workers``:
        at most ``max_workers`` nodes run at once and each runs in its own process, whose
        tree is killed (``ResourceLimitExceeded``) when it goes over its cap, so the nodes
        that run together stay within the budget. The cap is a hard ceiling:
        ``allow_limits_above_default`` does not lift it. Any integer type is accepted (NumPy
        integers included; never bool, float or str). Every node's inputs and outputs must
        then be picklable. The service passes the human-only execution setting
        ``memory_budget_bytes``.
    limit_poll_s
        Sampling interval of the per-node limit watchdog [s].
    start_grace_s
        Wall-clock time [s] a limited process node has to send its ``start`` message. The
        CPU baseline is normally the engine's psutil sample when ``start`` arrives (start-up
        is not counted); a node that sends none within the grace (code that ran while its
        module was imported never returned) gets the engine's first sample, taken at
        spawn, as its baseline instead, so it is held to its CPU limit from the spawn on
        (issue #101). Default 10 s: a limited test node sends ``start`` about 0.2 s after
        the spawn (tests/test_execution_limits.py), heavier node modules take seconds to
        import. The CPU such a node uses during the grace is counted, only its check waits.
    remote
        Remote worker client (:class:`aeroforge.worker.client.WorkerClient`) for nodes whose
        :attr:`NodeSpec.remote` is set (experimental).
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
        default_limits: NodeLimits | None = None,
        allow_limits_above_default: bool = False,
        default_timeout_s: float | None = None,
        memory_budget_bytes: int | None = None,
        limit_poll_s: float = 0.05,
        start_grace_s: float = 10.0,
        remote: Any = None,
    ) -> None:
        if max_workers < 1:
            raise ValueError("max_workers must be >= 1")
        if not limit_poll_s > 0:
            raise ValueError("limit_poll_s must be > 0")
        if not (math.isfinite(start_grace_s) and start_grace_s > 0):
            raise ValueError(f"start_grace_s must be finite and > 0, got {start_grace_s!r}")
        self.start_grace_s = float(start_grace_s)
        if default_timeout_s is not None and not (
                math.isfinite(default_timeout_s) and default_timeout_s > 0):
            raise ValueError(f"default_timeout_s must be finite and > 0, got {default_timeout_s!r}")
        self.default_timeout_s = default_timeout_s
        if memory_budget_bytes is not None:
            try:  # any integer type (int, NumPy integers); never bool, float or str
                if isinstance(memory_budget_bytes, bool):
                    raise TypeError
                memory_budget_bytes = operator.index(memory_budget_bytes)
            except TypeError:
                raise ValueError("memory_budget_bytes must be an integer, got "
                                 f"{memory_budget_bytes!r}") from None
            if memory_budget_bytes < max_workers:
                raise ValueError(f"memory_budget_bytes must be >= max_workers ({max_workers}), "
                                 f"got {memory_budget_bytes!r}")
        self.memory_budget_bytes = memory_budget_bytes
        self.default_limits = default_limits
        self.allow_limits_above_default = bool(allow_limits_above_default)
        self.limit_poll_s = limit_poll_s
        self.remote = remote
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

        When ``model_loader`` is set, a pydantic model is dumped and goes through the loader
        like any mapping, so a model of any class (including an unvalidated instance from
        ``model_construct``, ``model_copy(update=...)`` or attribute assignment, or a loose
        or foreign pydantic model) is validated as the engine's model type (default
        :class:`~aeroforge.model.Aircraft`) or rejected, and raw values such as ``"80 kg"``
        never reach a node. The loader is the only validation on that path (O-R4-d); for an
        already validated ``Aircraft`` it re-runs validators that are idempotent on its own
        canonical dump (tested). With ``model_loader=None`` a pydantic model, which was
        validated when it was built, is not validated again (a value-transforming validator
        would be applied twice): its dump is checked against its own schema by
        :func:`restore_outputs` (types, constraints, ``extra``; no user validators), which
        rejects an unvalidated instance holding raw values. Mappings are then taken as
        already canonical (generic documents, tests).
        """
        if isinstance(model, BaseModel):
            data = model.model_dump(mode="json", warnings=False)
            if self.model_loader is None:
                return normalize(restore_outputs(type(model), data).model_dump(mode="json"))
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
        with _identity_pass():  # loaded project extensions listed once per pass
            return self._compute_inputs(model)

    def _compute_inputs(
        self, model: BaseModel | Mapping[str, Any]
    ) -> tuple[dict[str, NodeInputs], dict[str, str]]:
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
            # what a node process loads to compute the same identity: not part of the key
            impl.pop("lazy_links", None)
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
            if not _uncacheable(ni) and self._stored(name, ni.key) is not None:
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
        rec = self._stored(name, inputs[name].key)
        if rec is None:
            return None
        record = ResultRecord.model_validate(rec)
        self._restore(name, record, inputs[name].key)  # never serve outputs that do not validate
        return record

    def _stored(self, name: str, key: str) -> dict[str, Any] | None:
        """The successful record stored for ``key``, which must be that key's record
        (checked here for every store, not only by ``ResultStore``)."""
        rec = self.store.get(key)
        if rec is not None and rec.get("key") != key:
            raise CorruptResultError(
                f"stored result for {name!r} under key {key} is the record of key {rec.get('key')}"
            )
        return rec

    def _restore(self, name: str, record: ResultRecord, key: str) -> BaseModel:
        """``produces`` instance of a stored successful record (validators not re-run). The
        record must be the one stored for ``key`` (any store, not only ``ResultStore``)."""
        produces = self.graph.specs[name].node.produces
        if record.key != key:
            raise CorruptResultError(
                f"stored result for {name!r} under key {key} is the record of key {record.key}"
            )
        if record.status != "ok" or record.outputs is None:
            raise CorruptResultError(f"stored result of {name!r} is not a successful result")
        try:
            return restore_outputs(produces, record.outputs)
        except ValueError as e:
            raise CorruptResultError(
                f"stored outputs of {name!r} ({record.key}) fail validation as "
                f"{produces.__name__}: {e}"
            ) from e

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
            rec = None if _uncacheable(ni) else self._stored(name, ni.key)
            if rec is not None:
                record = ResultRecord.model_validate(rec)
                outputs[name] = self._restore(name, record, ni.key)
                report.records[name] = record
                report.outcomes[name] = "cached"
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
                        detail: dict[str, Any] = {"executor": r.executor}
                        if r.payload.resume is not None:
                            detail["resumed_from_checkpoint"] = r.payload.resume[0]
                        if r.payload.limits is not None:
                            detail["limits"] = dataclasses.asdict(r.payload.limits)
                        self._emit("started", name, inputs[name].key, **detail)
                    if r.future.done():
                        del running[name]
                        self._finish(name, r, inputs[name], outputs, report, new_heads, now)
                    elif r.deadline is not None and now > r.deadline:
                        del running[name]
                        r.cancel.set()  # cooperative for threads; kills process nodes
                        err = TimeoutError(f"node exceeded its timeout of {r.timeout} s")
                        self._fail(name, r, inputs[name], report, new_heads, now, err, "")
        except BaseException:
            # the run ends here (an error, or KeyboardInterrupt in the caller's thread):
            # nothing collects these nodes any more, so stop them. Node processes lead groups
            # of their own (issue #186) and no longer get a terminal's Ctrl-C themselves
            for r in running.values():
                r.cancel.set()
            raise
        finally:
            pool.shutdown(wait=False, cancel_futures=True)

    def _start(
        self, pool: ThreadPoolExecutor, name: str, ni: NodeInputs, outputs: dict[str, BaseModel]
    ) -> _Running:
        spec = self.graph.specs[name]
        lim, lowered = (spec.limits or NodeLimits()).within(
            self.default_limits, may_exceed=self.allow_limits_above_default)
        share = self._memory_share()
        capped = (share is not None and not spec.remote
                  and (lim.memory_bytes is None or lim.memory_bytes > share))
        if capped:
            lim_before = lim.memory_bytes
            lim = NodeLimits(lim.cpu_seconds, share)
        isolate = not spec.remote and (spec.node.executor == "process" or not lim.empty)
        notes: list[str] = []
        for f in lowered:
            notes.append(f"limit {f}={getattr(spec.limits, f)} lowered to the default "
                         f"{getattr(lim, f)}: a node's own limit may only tighten the default "
                         "(raising it needs a human override)")
        if capped:
            notes.append(f"memory_bytes capped at {share} (memory_budget_bytes "
                         f"{self.memory_budget_bytes} // max_workers {self.max_workers}"
                         + ("" if lim_before is None else f"; node limit {lim_before}")
                         + "): the run's nodes together stay within the memory budget")
        timeout, t_lowered = spec.timeout_within(
            self.default_timeout_s, may_exceed=self.allow_limits_above_default)
        if t_lowered:
            notes.append(f"timeout_s={spec.effective_timeout()} lowered to the default "
                         f"{timeout}: a node's own timeout may only tighten the default "
                         "(raising it needs a human override)")
        if isolate and spec.node.executor != "process":
            notes.append("run in its own process to enforce its resource limits "
                         f"(cpu_seconds={lim.cpu_seconds}, memory_bytes={lim.memory_bytes})")
        key = None if _uncacheable(ni) else ni.key
        resume = (self._load_checkpoint(key, notes)
                  if key is not None and not spec.remote else None)  # a worker keeps its own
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
            impl_not_imported=list(ni.doc["impl"].get("not_imported") or []),
            extensions=loaded_project_extension_files() if isolate else [],
            orphans=list(ni.doc["impl"].get("orphan_images") or []),
            key=key,
            resume=resume,
            limits=None if lim.empty else lim,
        )
        r = _Running(
            name=name,
            payload=payload,
            timeout=timeout,
            input_hash=sha256_hex(ni.doc["reads"]),
            executor="remote" if spec.remote else "process" if isolate else "thread",
            on_checkpoint=None if key is None else functools.partial(self._save_checkpoint, key),
            notes=notes,
            limit_poll_s=self.limit_poll_s,
            start_grace_s=self.start_grace_s,
            remote=self.remote,
            uncacheable=ni.doc["impl"].get("uncacheable"),
        )
        if spec.remote and key is not None:
            from aeroforge.worker.client import build_job_spec

            r.job = build_job_spec(key, ni.doc, {
                role: {"node_type": self.graph.specs[u].node.type_id,
                       "key": ni.doc["needs"][role],
                       "outputs": outputs[u].model_dump(mode="json")}
                for role, u in self.graph.upstream[name].items()
            }, node=name, solver_preference=spec.solver)
            if not lim.empty:
                notes.append("resource limits are not applied on the remote worker")
        r.future = pool.submit(_worker, r, r.executor)
        return r

    def _memory_share(self) -> int | None:
        """Per-node memory cap from the run's memory budget (``None``: no budget)."""
        if self.memory_budget_bytes is None:
            return None
        return self.memory_budget_bytes // self.max_workers

    # --- checkpoints (aeroforge.graph.checkpoint) ----------------------------------
    def _load_checkpoint(self, key: str, notes: list[str]) -> tuple[int, Any] | None:
        try:
            doc = self.store.get_ref(ref_name(key))
        except ValueError as e:  # unreadable JSON
            notes.append(f"checkpoint ignored, started from the beginning: {e}")
            return None
        if doc is None or doc == {}:
            return None
        try:
            seq, state = verify_doc(doc, key)
        except CheckpointError as e:
            notes.append(f"checkpoint ignored, started from the beginning: {e}")
            return None
        notes.append(f"resumed from checkpoint {seq}")
        return seq, state

    def _save_checkpoint(self, key: str, doc: dict[str, Any]) -> None:
        if not (isinstance(doc, dict) and doc.get("key") == key):
            raise CheckpointError("a node sent a checkpoint for another key")
        self.store.set_ref(ref_name(key), doc)

    def _drop_checkpoint(self, key: str) -> None:
        delete = getattr(self.store, "delete_ref", None)
        if delete is not None:
            delete(ref_name(key))
        elif self.store.get_ref(ref_name(key)) is not None:
            self.store.set_ref(ref_name(key), {})  # stores without delete: an empty tombstone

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
        out, warnings, validity, accuracy = r.future.result()
        record = ResultRecord(
            **self._base_record(name, r, ni, now),
            status="ok",
            outputs=out,
            warnings=[*r.notes, *warnings],
            validity=[ValidityFlag.model_validate(v) for v in validity],
            accuracy={k: Accuracy.model_validate(a) for k, a in accuracy.items()},
        )
        self.store.put(ni.key, record.model_dump(mode="json"))
        if r.payload.key is not None:
            self._drop_checkpoint(r.payload.key)
        report.records[name] = record
        report.outcomes[name] = "executed"
        # validated once by the node boundary; rebuild without re-running validators
        outputs[name] = restore_outputs(self.graph.specs[name].node.produces, out)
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
            warnings=list(r.notes),
            error=ErrorInfo(type=type_name, message=str(exc), traceback=tb),
        )
        self.store.put_failure(ni.key, record.model_dump(mode="json"))
        report.records[name] = record
        report.outcomes[name] = "failed"
        new_heads[name] = ni.key
        detail: dict[str, Any] = {"error_type": type_name, "message": str(exc)}
        if isinstance(exc, ResourceLimitExceeded):
            detail["limit"] = {"kind": exc.kind, "limit": exc.limit, "measured": exc.measured,
                               "unit": exc.unit, "mechanism": exc.mechanism}
        self._emit("failed", name, ni.key, **detail)
