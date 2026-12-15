"""Registries the service discovers analyses and solvers through (never hard-coded).

Three registries make up :class:`Plugins`:

* **node types** — :class:`~aeroforge.graph.AnalysisNode` subclasses by ``type_id``;
* **graph templates** — named functions ``build(model_dict) -> list[node definition]``
  producing a default analysis graph for a model (e.g. per vehicle class);
* **solvers** — a :class:`SolverCatalog` that lists adapters with availability/manifests and
  resolves node solver capabilities (the graph's ``SolverResolver``).

:func:`discover` fills them from

1. the entry-point group ``aeroforge.plugins`` — each entry point is a callable
   ``register(plugins: Plugins) -> None``;
2. built-in conventions, if the packages are installed: ``aeroforge.analyses.nodes``
   (a ``register(plugins)`` function, else every ``AnalysisNode`` subclass defined in that
   module, plus an optional ``GRAPH_TEMPLATES`` mapping ``name -> callable``) and
   ``aeroforge.solvers.default_registry()`` (wrapped by :class:`AdapterRegistryCatalog`).

Discovery failures are recorded in :attr:`Plugins.problems` (shown by ``/api/health``) rather
than raised, so one broken plugin cannot take the service down.
"""

from __future__ import annotations

import dataclasses
import enum
import importlib
import importlib.metadata
import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any, Protocol

from aeroforge.graph import (
    AnalysisNode,
    ResolvedSolver,
    SolverIdentity,
    SolverResolver,
    SolverUnavailableError,
)

__all__ = [
    "AdapterRegistryCatalog",
    "EmptySolverCatalog",
    "FileImporter",
    "GraphTemplate",
    "NodeTypeRegistry",
    "Plugins",
    "SolverCatalog",
    "SolverInfo",
    "StaticSolverCatalog",
    "discover",
    "node_type_info",
]

log = logging.getLogger(__name__)

ENTRY_POINT_GROUP = "aeroforge.plugins"


# --- node types ----------------------------------------------------------------------------
class NodeTypeRegistry:
    """``type_id → AnalysisNode subclass``."""

    def __init__(self, types: Iterable[type[AnalysisNode]] = ()) -> None:
        self._types: dict[str, type[AnalysisNode]] = {}
        for t in types:
            self.register(t)

    def register(self, node_type: type[AnalysisNode]) -> None:
        if not (isinstance(node_type, type) and issubclass(node_type, AnalysisNode)):
            raise TypeError(f"{node_type!r} is not an AnalysisNode subclass")
        existing = self._types.get(node_type.type_id)
        if existing is not None and existing is not node_type:
            raise ValueError(f"node type {node_type.type_id!r} registered twice")
        self._types[node_type.type_id] = node_type

    def get(self, type_id: str) -> type[AnalysisNode] | None:
        return self._types.get(type_id)

    def __contains__(self, type_id: str) -> bool:
        return type_id in self._types

    def ids(self) -> list[str]:
        return sorted(self._types)

    def all(self) -> list[type[AnalysisNode]]:
        return [self._types[i] for i in self.ids()]


def node_type_info(t: type[AnalysisNode]) -> dict[str, Any]:
    """JSON description of a node type (for UIs and agents)."""
    return {
        "type_id": t.type_id,
        "version": t.version,
        "description": (t.__doc__ or "").strip().split("\n\n")[0],
        "reads": list(t.reads),
        "needs": list(t.needs),
        "solver_capability": t.solver,
        "fidelity": t.fidelity,
        "provenance": t.provenance,
        "executor": t.executor,
        "uses_seed": t.uses_seed,
        "outputs": dict(sorted(t._units.items())),
        "output_schema": t.produces.model_json_schema(mode="serialization"),
        "settings_schema": None
        if t.settings_model is None
        else t.settings_model.model_json_schema(),
        "module": t.__module__,
    }


# --- graph templates -------------------------------------------------------------------------
@dataclass(frozen=True)
class GraphTemplate:
    """Builds a default graph definition (list of node dicts, see ``graphdef``) for a model."""

    name: str
    description: str
    build: Callable[[dict[str, Any]], list[dict[str, Any]]]
    vehicle_classes: tuple[str, ...] = ()
    """Vehicle classes the template applies to (empty: any)."""


# --- solvers -------------------------------------------------------------------------------
@dataclass(frozen=True)
class SolverInfo:
    id: str
    name: str
    available: bool
    version: str | None
    reason: str
    capabilities: tuple[str, ...]
    manifest: dict[str, Any]


class SolverCatalog(Protocol):
    def list(self) -> list[SolverInfo]: ...
    def resolver(self) -> SolverResolver | None: ...


class EmptySolverCatalog:
    """No solver adapters installed."""

    def list(self) -> list[SolverInfo]:
        return []

    def resolver(self) -> SolverResolver | None:
        return None


def _jsonable(x: Any) -> Any:
    if dataclasses.is_dataclass(x) and not isinstance(x, type):
        return {f.name: _jsonable(getattr(x, f.name)) for f in dataclasses.fields(x)}
    if isinstance(x, enum.Enum):
        return x.value
    if isinstance(x, dict):
        return {str(k): _jsonable(v) for k, v in x.items()}
    if isinstance(x, list | tuple | set | frozenset):
        return [_jsonable(v) for v in x]
    if x is None or isinstance(x, str | int | float | bool):
        return x
    return repr(x)


def solver_identity_version(version: str, executable_sha256: str | None) -> str:
    """``SolverIdentity.version`` of a resolved solver: the detected version banner, plus
    ``+sha256:<digest>`` of the executable for external solvers (AVL, XFOIL; PR #34).
    Two builds that print the same banner, e.g. AVL 3.52 compiled with
    other flags or patches, then give different node cache keys. In-process solvers have no
    executable and keep the bare banner."""
    return f"{version}+sha256:{executable_sha256}" if executable_sha256 else version


def display_solver_version(version: str) -> str:
    """Short form for human-readable output: the executable digest trimmed to 12 hex digits."""
    head, sep, digest = version.partition("+sha256:")
    return f"{head}+sha256:{digest[:12]}…" if sep and len(digest) > 12 else version


class _CatalogResolver:
    def __init__(self, catalog: AdapterRegistryCatalog) -> None:
        self._c = catalog

    def resolve(self, capability: str, preferred: str | None) -> ResolvedSolver:
        return self._c.resolve(capability, preferred)


class AdapterRegistryCatalog:
    """Wraps an ``aeroforge.solvers`` adapter registry (duck-typed: ``ids()``,
    ``manifest(id)``, ``get(id).detect()``). A node's ``solver`` capability is matched
    against manifest ``analysis_types``; the preferred id (``NodeSpec.solver``) wins if it
    provides the capability and is available, otherwise the first available adapter in id
    order is used (deterministic)."""

    def __init__(self, registry: Any) -> None:
        self.registry = registry

    def _availability(self, adapter_id: str) -> tuple[bool, str | None, str, str | None]:
        """(available, version banner, reason, SHA-256 of the executable or None)."""
        try:
            av = self.registry.get(adapter_id).detect()
            return (bool(av.available), av.version, str(getattr(av, "reason", "") or ""),
                    getattr(av, "executable_sha256", None) or None)
        except Exception as e:  # adapter construction/detection must not break listing
            return False, None, f"detection failed: {type(e).__name__}: {e}", None

    def list(self) -> list[SolverInfo]:
        out = []
        for i in self.registry.ids():
            m = self.registry.manifest(i)
            ok, version, reason, _ = self._availability(i)
            out.append(
                SolverInfo(
                    id=i,
                    name=str(getattr(m, "name", i)),
                    available=ok,
                    version=version,
                    reason=reason,
                    capabilities=tuple(getattr(m, "analysis_types", ())),
                    manifest=_jsonable(m),
                )
            )
        return out

    def resolve(self, capability: str, preferred: str | None) -> ResolvedSolver:
        candidates = [
            i
            for i in self.registry.ids()
            if capability in tuple(getattr(self.registry.manifest(i), "analysis_types", ()))
        ]
        if preferred is not None:
            if preferred not in candidates:
                raise SolverUnavailableError(
                    f"preferred solver {preferred!r} does not provide {capability!r}"
                )
            candidates = [preferred]
        reasons = []
        for i in candidates:
            ok, version, reason, digest = self._availability(i)
            if ok and version is not None:
                return ResolvedSolver(SolverIdentity(i, solver_identity_version(version, digest)),
                                      self.registry.get(i))
            reasons.append(f"{i}: {reason or 'unavailable'}")
        raise SolverUnavailableError(
            f"no available solver for {capability!r}" + (f" ({'; '.join(reasons)})" if reasons else "")
        )

    def resolver(self) -> SolverResolver:
        return _CatalogResolver(self)


@dataclass(frozen=True)
class StaticSolver:
    id: str
    version: str | None
    capabilities: tuple[str, ...]
    adapter: Any = None
    name: str = ""
    reason: str = ""
    manifest: dict[str, Any] = field(default_factory=dict)


class StaticSolverCatalog:
    """Explicit list of solvers (embedding and tests). ``version=None`` means unavailable."""

    def __init__(self, solvers: Iterable[StaticSolver]) -> None:
        self._s = {s.id: s for s in solvers}

    def list(self) -> list[SolverInfo]:
        return [
            SolverInfo(
                id=s.id,
                name=s.name or s.id,
                available=s.version is not None,
                version=s.version,
                reason=s.reason,
                capabilities=s.capabilities,
                manifest=dict(s.manifest),
            )
            for s in (self._s[k] for k in sorted(self._s))
        ]

    def resolve(self, capability: str, preferred: str | None) -> ResolvedSolver:
        ids = [k for k in sorted(self._s) if capability in self._s[k].capabilities]
        if preferred is not None:
            ids = [i for i in ids if i == preferred]
        for i in ids:
            s = self._s[i]
            if s.version is not None:
                return ResolvedSolver(SolverIdentity(s.id, s.version), s.adapter)
        raise SolverUnavailableError(f"no available solver for {capability!r}")

    def resolver(self) -> SolverResolver:
        return self  # type: ignore[return-value]


# --- file importers (generic hook; geometry/airfoil importers register here) ---------------
@dataclass(frozen=True)
class FileImporter:
    """A plug-in importer for files inside a project folder.

    ``run(service, project_id, path, by=principal, session=...)`` performs the import through
    the service (e.g. a new revision or an airfoil record) and returns a JSON-able summary.
    Importers that create revisions must use the principal they are given, so an agent's
    import is labelled like any other agent action.
    """

    name: str
    kind: str
    """``geometry`` or ``airfoil`` (free text for future kinds)."""
    suffixes: tuple[str, ...]
    run: Callable[..., Any]
    description: str = ""


# --- the bundle ----------------------------------------------------------------------------
@dataclass
class Plugins:
    node_types: NodeTypeRegistry = field(default_factory=NodeTypeRegistry)
    templates: dict[str, GraphTemplate] = field(default_factory=dict)
    solvers: SolverCatalog = field(default_factory=EmptySolverCatalog)
    problems: list[str] = field(default_factory=list)
    """Discovery errors (plugin import failures), reported by health checks."""
    importers: list[FileImporter] = field(default_factory=list)
    """Geometry / airfoil file importers (``add_importer``); used by
    :meth:`AeroForgeService.import_file` and the agent tool ``import_file``."""

    def solver_count(self) -> int:
        """Count registered solvers, including unavailable ones, for the health response."""
        # Listing the standard catalog constructs adapters, imports their scientific
        # packages and probes local binaries. Health runs on every desktop launch.
        if isinstance(self.solvers, AdapterRegistryCatalog):
            return len(self.solvers.registry.ids())
        # Preserve the list/resolver protocol for custom catalogs.
        return len(self.solvers.list())

    def add_importer(self, importer: FileImporter) -> None:
        if any(i.name == importer.name for i in self.importers):
            raise ValueError(f"importer {importer.name!r} registered twice")
        self.importers.append(importer)

    def find_importer(self, filename: str, kind: str | None = None) -> FileImporter | None:
        """First importer whose suffix matches ``filename`` (case-insensitive)."""
        low = filename.lower()
        for imp in self.importers:
            if (kind is None or imp.kind == kind) and any(low.endswith(s.lower()) for s in imp.suffixes):
                return imp
        return None

    def add_template(self, template: GraphTemplate) -> None:
        if template.name in self.templates:
            raise ValueError(f"graph template {template.name!r} registered twice")
        self.templates[template.name] = template


def _discover_analyses(p: Plugins) -> None:
    try:
        mod = importlib.import_module("aeroforge.analyses.nodes")
    except ModuleNotFoundError as e:
        if e.name and e.name.startswith("aeroforge.analyses"):
            return  # analyses package not installed in this build
        p.problems.append(f"aeroforge.analyses.nodes: {e}")
        return
    except Exception as e:
        p.problems.append(f"aeroforge.analyses.nodes: {type(e).__name__}: {e}")
        return
    if callable(getattr(mod, "register", None)):
        mod.register(p)
        return
    for obj in vars(mod).values():
        if (
            isinstance(obj, type)
            and issubclass(obj, AnalysisNode)
            and obj is not AnalysisNode
            and hasattr(obj, "type_id")
            and not obj.__dict__.get("__abstract__", False)
        ):
            p.node_types.register(obj)
    for name, build in dict(getattr(mod, "GRAPH_TEMPLATES", {}) or {}).items():
        if isinstance(build, GraphTemplate):
            p.add_template(build)
        else:
            p.add_template(GraphTemplate(name, (build.__doc__ or "").strip(), build))


def _discover_solvers(p: Plugins) -> None:
    try:
        mod = importlib.import_module("aeroforge.solvers")
    except ModuleNotFoundError as e:
        if e.name and e.name.startswith("aeroforge.solvers"):
            return
        p.problems.append(f"aeroforge.solvers: {e}")
        return
    except Exception as e:
        p.problems.append(f"aeroforge.solvers: {type(e).__name__}: {e}")
        return
    factory = getattr(mod, "default_registry", None)
    if callable(factory) and isinstance(p.solvers, EmptySolverCatalog):
        try:
            p.solvers = AdapterRegistryCatalog(factory())
        except Exception as e:
            p.problems.append(f"aeroforge.solvers.default_registry: {type(e).__name__}: {e}")


def discover() -> Plugins:
    """Build :class:`Plugins` from entry points and installed AeroForge packages."""
    p = Plugins()
    for ep in importlib.metadata.entry_points(group=ENTRY_POINT_GROUP):
        try:
            ep.load()(p)
        except Exception as e:
            p.problems.append(f"entry point {ep.name}: {type(e).__name__}: {e}")
    _discover_analyses(p)
    _discover_solvers(p)
    for msg in p.problems:
        log.warning("plugin discovery: %s", msg)
    return p
