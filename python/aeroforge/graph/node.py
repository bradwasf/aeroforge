"""Analysis node types, node specs, the node execution context and result records."""

from __future__ import annotations

import copy
import hashlib
import json
import math
import re
import string
import threading
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, ClassVar, Literal, Protocol

from pydantic import BaseModel, ConfigDict

from aeroforge.model import pointer as jp

__all__ = [
    "RUN_PROVENANCE",
    "Accuracy",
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


class Accuracy(BaseModel):
    """Error bars of one output (DECISIONS D-015), reported by the node via
    :meth:`NodeContext.report_accuracy`.

    Both magnitudes are **absolute half-widths in the output's SI unit** (for array outputs
    they bound every element). ``None`` means *unquantified* — never zero by default.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)
    numerical_error: float | None = None
    """Estimated bound on discretisation/iteration/truncation error; ``None``: unquantified."""
    numerical_error_method: str = ""
    """How it was estimated, e.g. ``"Richardson extrapolation, 3 panel densities"``."""
    model_uncertainty: float | None = None
    """Model-form uncertainty from benchmark statistics for this solver and regime."""
    model_uncertainty_source: str = ""
    """Benchmark set and statistic, e.g. ``"validation/benchmarks/… CL, 95th pct |error|"``."""
    validity: Literal["validated", "unvalidated"] = "unvalidated"
    """``validated`` only if the inputs lie inside a benchmark-validated domain."""
    validity_basis: str = ""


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
    accuracy: dict[str, Accuracy] = {}
    """Error bars per output pointer (``/field`` or ``/list/*/field`` patterns of ``units``).
    Outputs without an entry have unquantified error and are unvalidated (D-015)."""
    error: ErrorInfo | None = None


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


def _implementation_hash(cls: type) -> str:
    """SHA-256 over the source of ``cls`` and of every AnalysisNode-derived base, plus the
    JSON Schemas of ``produces`` and ``settings_model``.

    Policy: any edit to a node class body (including comments) changes its cache key, so code
    changes never serve results computed by older code. Code *outside* the class (helper
    modules, adapters) is not hashed: changes there still require a ``version`` bump, and
    solver changes are covered by the solver id/version in the key. Classes without
    retrievable source (e.g. created with ``type()``) contribute their qualified name and the
    repr of their own non-callable attributes instead.
    """
    import inspect

    h = hashlib.sha256()
    for c in cls.__mro__:
        if c is AnalysisNode or not (isinstance(c, type) and issubclass(c, AnalysisNode)):
            continue
        try:
            src = inspect.getsource(c)
        except (OSError, TypeError):
            own = {
                k: repr(v)
                for k, v in sorted(c.__dict__.items())
                if not k.startswith("__") and not callable(v) and not k.startswith("_")
            }
            src = f"<no source> {c.__module__}.{c.__qualname__} {own}"
        h.update(src.encode("utf-8"))
        h.update(b"\0")
    for m in (cls.produces, getattr(cls, "settings_model", None)):
        if m is not None:
            h.update(json.dumps(m.model_json_schema(), sort_keys=True).encode("utf-8"))
    return h.hexdigest()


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
        cls._impl = {"class": ident, "code": _implementation_hash(cls)}

    _units: ClassVar[dict[str, str]]
    _impl: ClassVar[dict[str, str]]
    """Implementation identity entering the cache key (see :func:`_implementation_hash`)."""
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
        self.settings = dict(settings)
        # private deep copies: a node mutating what it reads cannot alter the cache-key
        # document, the stored record, or what other nodes see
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
        self.accuracy: dict[str, Accuracy] = {}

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

    def report_accuracy(
        self,
        output: str,
        *,
        numerical_error: float | None = None,
        numerical_error_method: str = "",
        model_uncertainty: float | None = None,
        model_uncertainty_source: str = "",
        validity: Literal["validated", "unvalidated"] = "unvalidated",
        validity_basis: str = "",
    ) -> None:
        """Attach error bars to output ``output`` (a pointer such as ``"/cl"``; it must be a
        key of the node's output units map). Magnitudes are absolute, in the output's SI
        unit, finite and ≥ 0; ``None`` means unquantified (D-015)."""
        for name, v in (("numerical_error", numerical_error), ("model_uncertainty", model_uncertainty)):
            if v is not None and not (isinstance(v, int | float) and math.isfinite(v) and v >= 0):
                raise ValueError(f"{self.name}: {name} for {output!r} must be finite and >= 0")
        if numerical_error is not None and not numerical_error_method:
            raise ValueError(f"{self.name}: numerical_error for {output!r} needs a method")
        if model_uncertainty is not None and not model_uncertainty_source:
            raise ValueError(f"{self.name}: model_uncertainty for {output!r} needs a source")
        if validity == "validated" and not validity_basis:
            raise ValueError(f"{self.name}: a validated output needs a validity_basis")
        self.accuracy[output] = Accuracy(
            numerical_error=numerical_error,
            numerical_error_method=numerical_error_method,
            model_uncertainty=model_uncertainty,
            model_uncertainty_source=model_uncertainty_source,
            validity=validity,
            validity_basis=validity_basis,
        )

    # --- workspace ---
    @property
    def workdir(self) -> Path:
        """Per-execution scratch directory (created on first access)."""
        if self._workdir is None:
            if self._workdir_factory is None:
                raise RuntimeError("this engine was created without a workdir")
            self._workdir = Path(self._workdir_factory())
        return self._workdir
