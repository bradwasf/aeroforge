"""Analysis node types, node specs, the node execution context and result records."""

from __future__ import annotations

import copy
import enum
import functools
import hashlib
import json
import math
import re
import string
import sys
import threading
import types
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, ClassVar, Literal, Protocol

from pydantic import BaseModel, ConfigDict

from aeroforge.model import pointer as jp
from aeroforge.model.canonical import canonical_json

__all__ = [
    "RUN_PROVENANCE",
    "AnalysisNode",
    "ErrorInfo",
    "Fidelity",
    "NodeCancelledError",
    "NodeContext",
    "NodeSpec",
    "ProvenanceClass",
    "ResolvedSolver",
    "ResultRecord",
    "SolverIdentity",
    "SolverResolver",
    "SolverUnavailableError",
    "UndeclaredReadError",
    "ValidityFlag",
    "implementation_identity",
    "output_units",
]

ProvenanceClass = Literal[
    "ai_hypothesis",
    "analytical",
    "solver_output",
    "experimental_data",
    "validated",
    "human_approved",
]
#: Provenance classes a computation may claim. ``validated`` and ``human_approved`` are
#: assigned by review actions, never by running a node.
RUN_PROVENANCE: frozenset[str] = frozenset(
    {"ai_hypothesis", "analytical", "solver_output", "experimental_data"}
)
Fidelity = Literal["empirical", "low", "medium", "high"]

_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_\-]{0,63}$")
_TYPE_ID = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)*$")


class NodeCancelledError(Exception):
    """Raised inside a node by :meth:`NodeContext.check_cancelled` after cancel/timeout."""


class UndeclaredReadError(LookupError):
    """A node tried to read a model path outside its declared ``reads``."""


class SolverUnavailableError(RuntimeError):
    """No installed solver provides a required capability."""


# --- solver plumbing (adapters, ARCHITECTURE §4, plug in here) ---------------------------
@dataclass(frozen=True, slots=True)
class SolverIdentity:
    """Solver id and *detected* version; both enter the cache key."""

    id: str
    version: str


@dataclass(frozen=True, slots=True)
class ResolvedSolver:
    """A solver chosen for a node: its identity plus the adapter object handed to the node
    as ``ctx.solver`` (opaque to the graph)."""

    identity: SolverIdentity
    adapter: Any = None


class SolverResolver(Protocol):
    """Maps a capability (e.g. ``"aero.vlm"``) to an available solver.

    Implemented by the solver-adapter registry. Must raise :class:`SolverUnavailableError`
    if nothing installed provides the capability (or the preferred solver is missing).
    """

    def resolve(self, capability: str, preferred: str | None) -> ResolvedSolver: ...


# --- result records ----------------------------------------------------------------------
class ValidityFlag(BaseModel):
    """A validity-domain check, e.g. ``Mach 0.62 exceeds adapter domain 0.5``."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    parameter: str
    value: float | None = None
    domain_min: float | None = None
    domain_max: float | None = None
    severity: Literal["info", "warning", "error"] = "warning"
    message: str


class ErrorInfo(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    type: str
    message: str
    traceback: str = ""


class ResultRecord(BaseModel):
    """Persistent record of one node execution (successful or failed)."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    key: str
    """Cache key (SHA-256 of the canonical key document)."""
    node: str
    """Name of the graph node that produced the record."""
    node_type: str
    node_version: str
    status: Literal["ok", "failed"]
    outputs: dict[str, Any] | None = None
    """``produces`` model dumped to JSON (SI); ``None`` on failure."""
    units: dict[str, str]
    """SI unit per output path pattern (``/field``, ``/list/*/field``)."""
    provenance: ProvenanceClass
    fidelity: Fidelity
    solver: SolverIdentity | None = None
    input_hash: str
    """SHA-256 of the canonical JSON of the model slices read by the node."""
    inputs: dict[str, Any]
    """Key document: settings, read slices, upstream keys, seed (reproducibility)."""
    seed: int | None = None
    started_at: str
    wall_time_s: float
    warnings: list[str] = []
    validity: list[ValidityFlag] = []
    error: ErrorInfo | None = None
    uncacheable: str | None = None
    """Why the node is uncacheable (it always runs and its result is never reused), or None
    for a normal cacheable result."""


def output_units(produces: type[BaseModel]) -> dict[str, str]:
    """``{pointer pattern: unit}`` for every numeric leaf of an output model.

    Raises ``TypeError`` if a numeric leaf has no unit metadata.
    """
    schema = produces.model_json_schema(mode="serialization")
    defs = schema.get("$defs", {})
    out: dict[str, str] = {}
    missing: list[str] = []

    def walk(node: dict[str, Any], path: str, seen: frozenset[str]) -> None:
        if "$ref" in node:
            name = node["$ref"].rsplit("/", 1)[-1]
            if name not in seen:
                walk(defs[name], path, seen | {name})
            return
        if "unit" in node:
            out[path] = node["unit"]
            return
        if node.get("type") in ("number", "integer"):
            missing.append(path or "/")
            return
        for b in node.get("anyOf", []) + node.get("oneOf", []):
            walk(b, path, seen)
        for k, v in node.get("properties", {}).items():
            walk(v, f"{path}/{k}", seen)
        for v in node.get("patternProperties", {}).values():
            walk(v, f"{path}/*", seen)
        if isinstance(node.get("additionalProperties"), dict):
            walk(node["additionalProperties"], f"{path}/*", seen)
        for i, v in enumerate(node.get("prefixItems", [])):
            walk(v, f"{path}/{i}", seen)
        if isinstance(node.get("items"), dict):
            walk(node["items"], f"{path}/*", seen)

    walk(schema, "", frozenset())
    if missing:
        raise TypeError(f"{produces.__name__}: numeric outputs without unit metadata: {missing}")
    return out


# --- node types --------------------------------------------------------------------------
_TYPE_ID_OWNERS: dict[str, str] = {}
"""type_id -> ``module.qualname`` of the first class that declared it."""


class UncacheableNodeError(Exception):
    """Internal: a value that determines a node's behaviour cannot be canonicalised."""


#: Class-dict entries that are interpreter or framework bookkeeping, not behaviour.
_IDENTITY_SKIP = frozenset(
    {
        "__module__",
        "__qualname__",
        "__doc__",
        "__dict__",
        "__weakref__",
        "__annotations__",
        "__annotate__",
        "__annotate_func__",
        "__annotations_cache__",
        "__firstlineno__",
        "__static_attributes__",
        "__orig_bases__",
        "__parameters__",
        "__type_params__",
        "__abstract__",
        "__slots__",
        "__classcell__",
        "_units",
        "_impl",
        "_duplicate_of",
    }
)
#: Framework attributes: plain data that must canonicalise (``produces``/``settings_model``
#: are hashed through their JSON Schema).
_DECLARED = frozenset(
    {
        "type_id",
        "version",
        "reads",
        "needs",
        "solver",
        "fidelity",
        "provenance",
        "executor",
        "timeout_s",
        "uses_seed",
    }
)
_IMMUTABLE_SCALARS = (type(None), bool, int, float, complex, str, bytes)
_module_digest_cache: dict[str, tuple[Any, Any, str | None]] = {}
_module_digest_lock = threading.Lock()


def _const_repr(c: Any) -> Any:
    """Deterministic form of a code-object constant (nested code objects are digested)."""
    if isinstance(c, types.CodeType):
        return {"code": _code_digest(c)}
    if isinstance(c, tuple):
        return {"tuple": [_const_repr(x) for x in c]}
    if isinstance(c, frozenset):
        items = [_const_repr(x) for x in c]
        return {"frozenset": sorted(items, key=lambda x: json.dumps(x, sort_keys=True))}
    if isinstance(c, float):
        return {"float": c.hex()}  # distinguishes -0.0, keeps nan/inf representable
    return {type(c).__name__: repr(c)}


def _code_digest(co: types.CodeType) -> str:
    """SHA-256 over the behaviour-relevant fields of a code object, recursively.

    Includes the bytecode, constants (nested code objects digested recursively), referenced
    global/attribute names, local and free/cell variable names, argument counts, flags and the
    exception table. Excludes file names, line numbers and the function's own name, so moving
    code without changing it keeps the digest. Bytecode is interpreter-version specific, so
    keys change when the Python minor version changes (results are recomputed, never reused
    across bytecode versions).
    """
    doc = {
        "bytecode": co.co_code.hex(),
        "consts": [_const_repr(c) for c in co.co_consts],
        "names": list(co.co_names),
        "varnames": list(co.co_varnames),
        "freevars": list(co.co_freevars),
        "cellvars": list(co.co_cellvars),
        "argcount": [co.co_argcount, co.co_posonlyargcount, co.co_kwonlyargcount],
        "flags": co.co_flags,
        "exceptiontable": getattr(co, "co_exceptiontable", b"").hex(),
    }
    return hashlib.sha256(json.dumps(doc, sort_keys=True).encode("utf-8")).hexdigest()


def _canon(v: Any, stack: tuple[int, ...]) -> Any:
    """Canonical JSON-compatible form of a value that can influence a node's behaviour.

    Plain data maps to tagged JSON; functions to their code digest plus defaults and closure
    values (recursively); classes and modules to their qualified names (pydantic models also
    to their JSON Schema; local classes to their full identity). Anything else raises
    :class:`UncacheableNodeError`.
    """
    if isinstance(v, bool) or v is None or isinstance(v, int | str):
        return v
    if isinstance(v, float):
        return v if math.isfinite(v) and v != 0.0 else {"float": v.hex()}
    if isinstance(v, enum.Enum):
        return {"enum": _qualname(type(v)), "value": _canon(v.value, stack)}
    if isinstance(v, complex | bytes | bytearray):
        return {type(v).__name__: repr(v)}
    if isinstance(v, type):
        if issubclass(v, BaseModel):
            return {"model": _qualname(v), "schema": _schema_digest(v)}
        if issubclass(v, AnalysisNode) and v is not AnalysisNode:
            return {"node": _identity_doc(v, stack)}  # cycle-checked there
        if "<locals>" not in v.__qualname__:
            return {"class": _qualname(v)}
        if id(v) in stack:
            return {"recursive": _qualname(v)}
        return {
            "class": _qualname(v),
            "attrs": _class_attrs(v, (*stack, id(v)), node=False),
        }
    if id(v) in stack:
        return {"recursive": type(v).__name__}
    stack = (*stack, id(v))
    if isinstance(v, list):
        return {"list": [_canon(x, stack) for x in v]}
    if isinstance(v, tuple):
        return {"tuple": [_canon(x, stack) for x in v]}
    if isinstance(v, set | frozenset):
        items = [_canon(x, stack) for x in v]
        return {"set": sorted(items, key=lambda x: json.dumps(x, sort_keys=True))}
    if isinstance(v, dict):
        pairs = [[_canon(k, stack), _canon(x, stack)] for k, x in v.items()]
        return {"dict": sorted(pairs, key=lambda kv: json.dumps(kv[0], sort_keys=True))}
    if isinstance(v, types.FunctionType):
        cells = []
        for name, cell in zip(v.__code__.co_freevars, v.__closure__ or (), strict=True):
            try:
                val = cell.cell_contents
            except ValueError:  # cell not yet bound
                cells.append([name, {"unbound": True}])
                continue
            cells.append([name, _canon(val, stack)])
        return {
            "function": _code_digest(v.__code__),
            "defaults": _canon(v.__defaults__, stack),
            "kwdefaults": _canon(v.__kwdefaults__, stack),
            "closure": cells,
        }
    if isinstance(v, staticmethod | classmethod):
        return {type(v).__name__: _canon(v.__func__, stack)}
    if isinstance(v, property):
        return {"property": [_canon(f, stack) for f in (v.fget, v.fset, v.fdel)]}
    if isinstance(v, functools.partial):
        return {
            "partial": _canon(v.func, stack),
            "args": _canon(v.args, stack),
            "keywords": _canon(v.keywords, stack),
        }
    if isinstance(v, types.MethodType):
        return {"method": _canon(v.__func__, stack), "self": _canon(v.__self__, stack)}
    if isinstance(v, types.BuiltinFunctionType | types.BuiltinMethodType):
        owner = getattr(v, "__self__", None)
        out: dict[str, Any] = {"builtin": f"{getattr(v, '__module__', None)}.{v.__qualname__}"}
        if owner is not None and not isinstance(owner, types.ModuleType | type):
            out["self"] = _canon(owner, stack)
        return out
    if isinstance(v, types.ModuleType):
        return {"module": v.__name__}
    raise UncacheableNodeError(f"cannot canonicalise a {type(v).__module__}.{type(v).__name__}")


def _is_immutable_data(v: Any) -> bool:
    if isinstance(v, (*_IMMUTABLE_SCALARS, enum.Enum)):
        return True
    if isinstance(v, tuple | frozenset):
        return all(_is_immutable_data(x) for x in v)
    return isinstance(v, type) and issubclass(v, BaseModel)


def _is_behaviour(v: Any) -> bool:
    return isinstance(
        v,
        types.FunctionType
        | staticmethod
        | classmethod
        | property
        | functools.partial
        | types.MethodType
        | types.BuiltinFunctionType
        | types.BuiltinMethodType
        | type,
    )


def _qualname(t: type) -> str:
    return f"{t.__module__}.{t.__qualname__}"


def _schema_digest(model: type[BaseModel]) -> str:
    return hashlib.sha256(
        json.dumps(model.model_json_schema(), sort_keys=True).encode("utf-8")
    ).hexdigest()


def _class_attrs(cls: type, stack: tuple[int, ...], *, node: bool) -> dict[str, Any]:
    """Resolved attributes of ``cls`` across its MRO up to (excluding) the framework base.

    Callables (methods, static/class methods, properties, nested classes) and framework
    attributes are always canonicalised; a failure raises :class:`UncacheableNodeError`.
    Other class-level data is hashed when it is immutable plain data; mutable containers and
    arbitrary objects are treated as runtime state and recorded by type only (their
    *definition* is still covered by the module source digest).
    """
    base_mro = set(AnalysisNode.__mro__) if node else {object}
    resolved: dict[str, Any] = {}
    for c in reversed(cls.__mro__):
        if c in base_mro:
            continue
        for k, v in c.__dict__.items():
            if k not in _IDENTITY_SKIP:
                resolved[k] = v
    out: dict[str, Any] = {}
    for k in sorted(resolved):
        v = resolved[k]
        if k in ("produces", "settings_model"):
            out[k] = None if v is None else _canon(v, stack)
        elif k in _DECLARED or _is_behaviour(v) or _is_immutable_data(v):
            out[k] = _canon(v, stack)
        else:
            out[k] = {"state": f"{type(v).__module__}.{type(v).__qualname__}"}
    return out


def _module_source_digest(modname: str) -> str | None:
    """SHA-256 of the source of module ``modname`` *as loaded*, or None if it has no readable
    ``.py`` file (``exec``-created or ``-c`` code, extension modules).

    The digest is taken the first time it is needed after the module was (re)loaded (in
    practice while the module executes, because node classes compute their identity at
    creation) and then cached for that module object and spec. Editing the file afterwards
    therefore does not change the key of the code still loaded in memory; a spawned process
    node that loads the edited file computes a different identity and refuses to run.
    ``\r\n`` is normalised to ``\n`` so checkouts on different platforms agree.
    """
    mod = sys.modules.get(modname)
    if mod is None:
        return None
    spec = getattr(mod, "__spec__", None)
    with _module_digest_lock:
        hit = _module_digest_cache.get(modname)
        if hit is not None and hit[0] is mod and hit[1] is spec:
            return hit[2]
    path = getattr(mod, "__file__", None)
    digest: str | None = None
    if path and str(path).endswith(".py"):
        try:
            with open(path, "rb") as f:
                digest = hashlib.sha256(f.read().replace(b"\r\n", b"\n")).hexdigest()
        except OSError:
            digest = None
    with _module_digest_lock:
        _module_digest_cache[modname] = (mod, spec, digest)
    return digest


def _identity_doc(cls: type, stack: tuple[int, ...] = ()) -> dict[str, Any]:
    if id(cls) in stack:
        return {"recursive": _qualname(cls)}
    stack = (*stack, id(cls))
    mods = sorted({c.__module__ for c in cls.__mro__ if c not in set(AnalysisNode.__mro__)})
    return {
        "class": _qualname(cls),
        "attrs": _class_attrs(cls, stack, node=True),
        "modules": {m: _module_source_digest(m) for m in mods},
    }


def implementation_identity(cls: type[AnalysisNode]) -> dict[str, Any]:
    """Implementation identity of a node class, computed from what will actually run.

    Returns ``{"class": module.qualname, "code": sha256 | None}`` and, for an uncacheable
    node, ``"uncacheable": reason``. ``code`` hashes, at call time:

    * every attribute resolved across the MRO up to :class:`AnalysisNode` (mixins included):
      methods by a canonical digest of their code objects (bytecode, constants and nested
      code objects recursively, names, defaults, closure-cell values), framework attributes
      (``type_id``, ``version``, ``reads``…) and immutable class-level data;
    * the JSON Schemas of ``produces`` and ``settings_model``;
    * the source text of every module defining a class in that MRO, as loaded (see
      :func:`_module_source_digest`), so module-level constants and same-module helpers are
      covered.

    Not covered: code in *other* modules reached by attribute access (``helpers.f()``),
    mutable class-level state, and solver internals (covered by the solver id/version).
    Changing those requires a ``version`` bump.

    If a closure value, default or method cannot be canonicalised the node is
    *uncacheable*: ``code`` is None and the engine always runs it, under a unique key.
    """
    ident = _qualname(cls)
    try:
        doc = _identity_doc(cls)
    except UncacheableNodeError as e:
        return {"class": ident, "code": None, "uncacheable": str(e)}
    except RecursionError:
        return {"class": ident, "code": None, "uncacheable": "identity nesting too deep"}
    return {"class": ident, "code": hashlib.sha256(canonical_json(doc).encode()).hexdigest()}


class AnalysisNode:
    """Base class of analysis node types. Subclass and set the class attributes.

    Class attributes
    ----------------
    type_id : str
        Dotted lowercase identifier, e.g. ``"aero.vlm_polar"``.
    version : str
        Bump whenever the computation changes; it is part of the cache key.
    reads : tuple[str, ...]
        JSON-pointer patterns into the model (``*`` wildcards; ``{setting}`` placeholders are
        filled from string settings). The node may read only these subtrees.
    needs : tuple[str, ...]
        Upstream roles; bound to node names by ``NodeSpec.inputs`` (default: same name).
    produces : type[BaseModel]
        Output model; every numeric field must carry unit metadata (``Q`` types).
    solver : str | None
        Required solver capability, resolved by the engine's :class:`SolverResolver`.
    fidelity, provenance, executor, timeout_s, uses_seed, settings_model
        See attribute docs below.
    """

    type_id: ClassVar[str]
    version: ClassVar[str]
    reads: ClassVar[tuple[str, ...]] = ()
    needs: ClassVar[tuple[str, ...]] = ()
    produces: ClassVar[type[BaseModel]]
    solver: ClassVar[str | None] = None
    fidelity: ClassVar[Fidelity] = "low"
    provenance: ClassVar[ProvenanceClass]
    """Defaults to ``solver_output`` if ``solver`` is set, else ``analytical``."""
    executor: ClassVar[Literal["thread", "process"]] = "thread"
    """``process`` runs each execution in a spawned child process that is killed on timeout
    or cancellation (for heavy pure-Python work). The class must be importable by module
    path, and its settings/outputs picklable."""
    timeout_s: ClassVar[float | None] = None
    uses_seed: ClassVar[bool] = False
    """If true the node receives ``ctx.seed`` and the seed enters the cache key."""
    settings_model: ClassVar[type[BaseModel] | None] = None
    """Optional pydantic model validating ``NodeSpec.settings``."""

    def __init_subclass__(cls, **kw: Any) -> None:
        super().__init_subclass__(**kw)
        # Abstractness is not inherited: only a class that itself sets ``__abstract__`` skips
        # validation (a concrete subclass of an abstract base must still be checked).
        if cls.__dict__.get("__abstract__", False):
            return
        for attr in ("type_id", "version", "produces"):
            if not hasattr(cls, attr):
                raise TypeError(f"{cls.__name__} must define {attr}")
        if not _TYPE_ID.match(cls.type_id):
            raise TypeError(f"{cls.__name__}.type_id {cls.type_id!r} is not dotted lowercase")
        if not (isinstance(cls.produces, type) and issubclass(cls.produces, BaseModel)):
            raise TypeError(f"{cls.__name__}.produces must be a pydantic model class")
        cls._units = output_units(cls.produces)
        for p in cls.reads:
            jp.split(p.replace("{", "").replace("}", ""))  # syntax check
        if "provenance" not in cls.__dict__ and not hasattr(cls, "provenance"):
            cls.provenance = "solver_output" if cls.solver else "analytical"
        if cls.provenance not in RUN_PROVENANCE:
            raise TypeError(
                f"{cls.__name__}.provenance {cls.provenance!r}: nodes may only claim "
                f"{sorted(RUN_PROVENANCE)}"
            )
        if cls.fidelity not in ("empirical", "low", "medium", "high"):
            raise TypeError(f"{cls.__name__}.fidelity {cls.fidelity!r} is invalid")
        ident = f"{cls.__module__}.{cls.__qualname__}"
        if "type_id" in cls.__dict__:
            # first declaration wins; a different class re-declaring the id is a duplicate
            owner = _TYPE_ID_OWNERS.setdefault(cls.type_id, ident)
            cls._duplicate_of = owner if owner != ident else None
        else:
            cls._duplicate_of = None
        # snapshot at class creation (informational); the engine recomputes the identity
        # every time it computes keys, so later method replacement is seen
        cls._impl = implementation_identity(cls)

    _units: ClassVar[dict[str, str]]
    _impl: ClassVar[dict[str, Any]]
    """Implementation identity at class creation (see :func:`implementation_identity`)."""
    _duplicate_of: ClassVar[str | None]

    def run(self, ctx: NodeContext) -> BaseModel | Mapping[str, Any]:
        """Compute outputs. Must be deterministic given ``ctx`` (and ``ctx.seed``)."""
        raise NotImplementedError

    @classmethod
    def read_patterns(cls, settings: Mapping[str, Any]) -> tuple[str, ...]:
        """``reads`` with ``{setting}`` placeholders filled."""
        out = []
        for p in cls.reads:
            names = [f[1] for f in string.Formatter().parse(p) if f[1]]
            vals = {}
            for n in names:
                v = settings.get(n)
                if not isinstance(v, str) or not _NAME.match(v):
                    raise ValueError(
                        f"{cls.type_id}: read pattern {p!r} needs setting {n!r} to be an id"
                    )
                vals[n] = v
            out.append(p.format(**vals) if names else p)
        return tuple(out)


@dataclass(frozen=True)
class NodeSpec:
    """A node instance in a graph."""

    name: str
    node: type[AnalysisNode]
    settings: Mapping[str, Any] = field(default_factory=dict)
    inputs: Mapping[str, str] = field(default_factory=dict)
    """Role (from ``node.needs``) → upstream node name; unbound roles map to themselves."""
    solver: str | None = None
    """Preferred solver id for the node's capability."""
    timeout_s: float | None = None
    """Overrides ``node.timeout_s``."""

    def upstream(self) -> dict[str, str]:
        return {role: self.inputs.get(role, role) for role in self.node.needs}

    def effective_timeout(self) -> float | None:
        return self.timeout_s if self.timeout_s is not None else self.node.timeout_s


# --- execution context -------------------------------------------------------------------
class NodeContext:
    """What a running node can see: its declared model slices, upstream outputs, settings,
    seed, solver, cancellation state and a per-run work directory."""

    def __init__(
        self,
        *,
        name: str,
        settings: Mapping[str, Any],
        reads: Mapping[str, Mapping[str, Any]],
        upstream: Mapping[str, BaseModel],
        seed: int | None,
        solver: ResolvedSolver | None,
        cancel_event: threading.Event | None = None,
        deadline: float | None = None,
        workdir_factory: Any = None,
    ) -> None:
        self.name = name
        # private deep copies: a node mutating what it reads (or its settings) cannot alter
        # the cache-key document, the stored record, the graph, or what other nodes see
        self.settings = copy.deepcopy(dict(settings))
        self.reads = copy.deepcopy({k: dict(v) for k, v in reads.items()})
        self.upstream = {k: v.model_copy(deep=True) for k, v in upstream.items()}
        self._seed = seed
        self.solver = solver
        self._cancel = cancel_event or threading.Event()
        self.deadline = deadline
        """``time.monotonic()`` deadline or None; adapters should honour it."""
        self._workdir_factory = workdir_factory
        self._workdir: Path | None = None
        self.warnings: list[str] = []
        self.validity: list[ValidityFlag] = []

    # --- model access ---
    def read(self, pointer: str) -> Any:
        """Value at ``pointer``; it must lie inside a declared read subtree."""
        segs = jp.split(pointer)
        for matches in self.reads.values():
            for m, v in matches.items():
                ms = jp.split(m)
                if segs[: len(ms)] == ms:
                    return jp.resolve_pointer(v, jp.join(segs[len(ms) :]))
        raise UndeclaredReadError(f"{self.name}: {pointer!r} is not inside the declared reads")

    def match(self, pattern: str) -> dict[str, Any]:
        """All concrete pointers matching ``pattern`` within the declared reads."""
        q = jp.split(pattern)
        out: dict[str, Any] = {}
        covered = False
        for decl, matches in self.reads.items():
            p = jp.split(decl)
            if len(q) < len(p) or any(a != "*" and a != b for a, b in zip(p, q, strict=False)):
                continue
            if any(b == "*" and a != "*" for a, b in zip(p, q, strict=False)):
                continue
            covered = True
            rest = jp.join(q[len(p) :])
            for m, v in matches.items():
                ms = jp.split(m)
                if all(b == "*" or a == b for a, b in zip(ms, q, strict=False)):
                    for sub, val in jp.match(v, rest).items():
                        out[m + sub] = val
        if not covered:
            raise UndeclaredReadError(f"{self.name}: pattern {pattern!r} not covered by reads")
        return dict(sorted(out.items()))

    def input(self, role: str) -> BaseModel:
        """Outputs of the upstream node bound to ``role``."""
        return self.upstream[role]

    @property
    def seed(self) -> int:
        if self._seed is None:
            raise AttributeError(f"{self.name}: node type does not declare uses_seed = True")
        return self._seed

    # --- cancellation ---
    @property
    def cancelled(self) -> bool:
        return self._cancel.is_set()

    def check_cancelled(self) -> None:
        """Raise :class:`NodeCancelledError` if the run was cancelled or timed out."""
        if self._cancel.is_set():
            raise NodeCancelledError(self.name)

    # --- diagnostics ---
    def warn(self, message: str) -> None:
        self.warnings.append(str(message))

    def flag_domain(
        self,
        parameter: str,
        value: float | None,
        domain_min: float | None = None,
        domain_max: float | None = None,
        message: str | None = None,
        severity: Literal["info", "warning", "error"] = "warning",
    ) -> bool:
        """Record a validity-domain flag if ``value`` lies outside ``[min, max]``.

        Returns True if the value is inside the domain (no flag recorded).
        """
        inside = value is not None and (
            (domain_min is None or value >= domain_min)
            and (domain_max is None or value <= domain_max)
        )
        if not inside:
            self.validity.append(
                ValidityFlag(
                    parameter=parameter,
                    value=value,
                    domain_min=domain_min,
                    domain_max=domain_max,
                    severity=severity,
                    message=message
                    or f"{parameter} = {value!r} outside [{domain_min}, {domain_max}]",
                )
            )
        return inside

    # --- workspace ---
    @property
    def workdir(self) -> Path:
        """Per-execution scratch directory (created on first access)."""
        if self._workdir is None:
            if self._workdir_factory is None:
                raise RuntimeError("this engine was created without a workdir")
            self._workdir = Path(self._workdir_factory())
        return self._workdir
