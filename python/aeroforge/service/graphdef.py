"""Per-project analysis graph definition (``<project>/graph.json``).

Document::

    {"format": "aeroforge-graph", "format_version": 1, "base_seed": 0,
     "template": "<name>" | null,
     "nodes": [{"name": "planform", "type": "aero.planform", "settings": {...},
                "inputs": {"role": "node"}, "solver": null, "timeout_s": null,
                "limits": {"cpu_seconds": null, "memory_bytes": null}}, ...]}

Node types are looked up in the :class:`~aeroforge.service.plugins.NodeTypeRegistry`.
Nodes whose type is not installed are excluded from the executable graph and reported as
``unavailable``; nodes depending on them are reported ``blocked``.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from aeroforge.graph import AnalysisGraph, GraphError, NodeLimits, NodeSpec
from aeroforge.service.errors import InvalidRequestError
from aeroforge.service.plugins import NodeTypeRegistry
from aeroforge.service.settings import MIN_MEMORY_BUDGET

__all__ = ["BuiltGraph", "GraphDefinition", "NodeDefinition", "NodeLimitsDefinition",
           "build_graph"]

FORMAT = "aeroforge-graph"


class NodeLimitsDefinition(BaseModel):
    """Per-node run-time limits (:class:`aeroforge.graph.NodeLimits`); unset fields fall back
    to the execution settings' ``node_cpu_seconds`` / ``node_memory_bytes``. A set field may
    only tighten that default: a larger value is lowered to it unless a human session
    starts the run with ``override_budget`` (graph.json is agent-writable, the settings are
    not). ``memory_bytes`` has the settings' 64 MiB floor."""

    model_config = ConfigDict(extra="forbid")
    # strict (issue #101): a JSON number only, never ``true`` or ``"600"``, as NodeLimits
    cpu_seconds: float | None = Field(default=None, gt=0, allow_inf_nan=False, strict=True)
    memory_bytes: int | None = Field(default=None, ge=MIN_MEMORY_BUDGET, strict=True)


class NodeDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_\-]{0,63}$")
    type: str
    settings: dict[str, Any] = Field(default_factory=dict)
    inputs: dict[str, str] = Field(default_factory=dict)
    solver: str | None = None
    """Preferred solver adapter id for the node's capability."""
    timeout_s: float | None = Field(default=None, gt=0, allow_inf_nan=False, strict=True)
    """Wall-clock timeout [s] (a JSON number: ``true`` or ``"3600"`` is refused, issue #101,
    as :class:`~aeroforge.graph.NodeSpec` refuses them); may only tighten the execution settings' ``node_timeout_s``
    (lowered to it unless a human session runs with ``override_budget``)."""
    limits: NodeLimitsDefinition | None = None


class GraphDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid")
    format: str = FORMAT
    format_version: int = 1
    base_seed: int = Field(default=0, ge=0, lt=2**64)
    """Root of the deterministic per-node seeds (u64)."""
    template: str | None = None
    nodes: list[NodeDefinition] = Field(default_factory=list)


class BuiltGraph:
    """Executable graph plus nodes excluded because their type (or an upstream) is missing."""

    def __init__(
        self, definition: GraphDefinition, graph: AnalysisGraph, excluded: dict[str, str]
    ) -> None:
        self.definition = definition
        self.graph = graph
        self.excluded = excluded
        """``{node name: reason}``; reasons starting with ``blocked`` mean an upstream."""

    @property
    def names(self) -> list[str]:
        """All defined node names (executable in topological order, then excluded)."""
        return [*self.graph.order, *sorted(self.excluded)]


def parse_definition(doc: dict[str, Any]) -> GraphDefinition:
    try:
        d = GraphDefinition.model_validate(doc)
    except ValidationError as e:
        raise InvalidRequestError(
            "invalid graph definition", details=e.errors(include_url=False)
        ) from None
    if d.format != FORMAT or d.format_version != 1:
        raise InvalidRequestError(f"unsupported graph definition {d.format}@{d.format_version}")
    return d


def build_graph(definition: GraphDefinition, registry: NodeTypeRegistry) -> BuiltGraph:
    """Validate ``definition`` against the installed node types and build the graph."""
    names = [n.name for n in definition.nodes]
    dupes = sorted({n for n in names if names.count(n) > 1})
    if dupes:
        raise InvalidRequestError(f"duplicate node names {dupes}")
    by_name = {n.name: n for n in definition.nodes}
    excluded: dict[str, str] = {}
    for n in definition.nodes:
        if n.type not in registry:
            excluded[n.name] = f"node type {n.type!r} is not installed"
    # propagate exclusion to dependants (fixed point; graph size is small)
    changed = True
    while changed:
        changed = False
        for n in definition.nodes:
            if n.name in excluded:
                continue
            t = registry.get(n.type)
            assert t is not None
            ups = {n.inputs.get(r, r) for r in t.needs}
            bad = sorted(u for u in ups if u in excluded)
            if bad:
                excluded[n.name] = "blocked by unavailable upstream " + ", ".join(bad)
                changed = True
            missing = sorted(u for u in ups if u not in by_name)
            if missing:
                raise InvalidRequestError(f"{n.name}: needs undefined node(s) {missing}")
    specs = []
    for n in definition.nodes:
        if n.name in excluded:
            continue
        t = registry.get(n.type)
        assert t is not None
        specs.append(
            NodeSpec(
                n.name,
                t,
                settings=n.settings,
                inputs=n.inputs,
                solver=n.solver,
                timeout_s=n.timeout_s,
                limits=None if n.limits is None else NodeLimits(
                    n.limits.cpu_seconds, n.limits.memory_bytes),
            )
        )
    try:
        graph = AnalysisGraph(specs)
    except GraphError as e:
        raise InvalidRequestError(f"invalid analysis graph: {e}") from None
    return BuiltGraph(definition, graph, excluded)
