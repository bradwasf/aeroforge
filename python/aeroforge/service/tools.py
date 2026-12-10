"""Agent tool catalog shared by the MCP server and the built-in AI assistant.

Agents act through an :class:`AgentGateway`: it holds an :class:`AgentPrincipal` (every
revision it creates is a draft authored by ``ai_agent``) and an :class:`AgentPermissions`
policy. There is no approval tool, and the gateway never exposes session minting, so an agent
cannot approve revisions, move the head or edit the analysis graph.

Permission tiers (cumulative; default ``propose``)::

    read     list_projects, get_project, get_model, get_requirements, get_history,
             list_solvers, list_node_types, graph_status, get_results, compare_revisions,
             check_constraints, impact_preview, estimate_run, get_run
    propose  + propose_change
    report   + generate_report
    execute  + run_analyses, only for nodes matching ``run_allowlist`` (node name or type
             id, fnmatch patterns); the selected nodes *and their ancestors* must all match.
             An agent can never override the user's memory budget (runs over budget are
             refused with ``over_budget``).

Policy file: ``<AEROFORGE_HOME>/config.json`` section ``"agent"`` (see docs/mcp.md).
"""

from __future__ import annotations

import fnmatch
import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from aeroforge.service.edits import Edit
from aeroforge.service.errors import InvalidRequestError, NotFoundError, PermissionDeniedError
from aeroforge.service.identity import AgentPrincipal, agent_scope

if TYPE_CHECKING:
    from aeroforge.service.service import AeroForgeService

__all__ = [
    "TIERS",
    "AgentGateway",
    "AgentPermissions",
    "ToolSpec",
    "load_agent_permissions",
    "tool_catalog",
]

Tier = Literal["read", "propose", "report", "execute"]
TIERS: dict[str, int] = {"read": 0, "propose": 1, "report": 2, "execute": 3}

PREAMBLE = (
    "AeroForge engineering tool. Every number it returns carries a unit (SI) and a "
    "provenance class (analytical, solver_output, experimental_data, validated, "
    "human_approved, ai_hypothesis) plus error bars (numerical_error, model_uncertainty; "
    "null = unquantified) and validity (validated/unvalidated). Quote numbers only as "
    "returned, with unit, provenance, uncertainty and validity. Never present your own "
    "estimates or arithmetic as AeroForge results; label anything you compute yourself as "
    "ai_hypothesis. Results that are not 'fresh' have no values — do not fill them in."
)


class AgentPermissions(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tier: Tier = "propose"
    run_allowlist: list[str] = Field(default_factory=list)
    """fnmatch patterns on node names or node type ids that ``run_analyses`` may execute."""
    projects: list[str] | None = None
    """Project ids the agent may access (``None``: all)."""
    max_wait_s: float = Field(default=300.0, gt=0, le=3600)
    """Upper bound for ``run_analyses`` ``wait_s``."""


def load_agent_permissions(home: Path) -> AgentPermissions:
    """``config.json`` section ``agent`` under ``home`` (defaults if absent)."""
    f = Path(home) / "config.json"
    if not f.is_file():
        return AgentPermissions()
    doc = json.loads(f.read_text(encoding="utf-8"))
    return AgentPermissions.model_validate(doc.get("agent", {}))


# --- tool inputs ----------------------------------------------------------------------------
class _In(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NoArgs(_In):
    pass


class ProjectArg(_In):
    project: str = Field(description="Project id")


class RevArg(ProjectArg):
    revision: str | None = Field(default=None, description="Revision id or unique prefix (default: head)")


class GetModelArgs(RevArg):
    path: str | None = Field(default=None, description="JSON pointer of a subtree, e.g. /geometry/wings")


class ResultsArgs(RevArg):
    nodes: list[str] | None = Field(default=None, description="Analysis node names (default: all)")


class CompareArgs(ProjectArg):
    a: str = Field(description="Base revision")
    b: str = Field(description="Revision to compare against the base")


class EditArgs(ProjectArg):
    edits: list[Edit] = Field(
        min_length=1,
        description="JSON-patch-like edits: {op: replace|add|remove, path, value}. Numbers may "
        "carry units as '36 ft' or {'value': 36, 'unit': 'ft'}; bare numbers are SI.",
    )
    base: str | None = Field(default=None, description="Base revision (default head)")


class ProposeArgs(EditArgs):
    message: str = Field(min_length=1, description="Why the change is proposed")


class TargetsArg(RevArg):
    targets: list[str] | None = Field(default=None, description="Node names (default: all)")


class RunArgs(TargetsArg):
    wait_s: float = Field(default=60, ge=0, description="Seconds to wait for completion")


class RunIdArg(_In):
    run_id: str


class ReportArgs(RevArg):
    compare_to: str | None = Field(default=None, description="Optional second revision")


@dataclass(frozen=True)
class ToolSpec:
    name: str
    tier: Tier
    description: str
    input_model: type[BaseModel]
    handler: Callable[[AgentGateway, Any], Any]
    read_only: bool = True

    def input_schema(self) -> dict[str, Any]:
        schema = self.input_model.model_json_schema()
        schema.pop("title", None)
        return schema

    def full_description(self) -> str:
        return f"{self.description}\n\n{PREAMBLE}"


# --- the gateway ----------------------------------------------------------------------------
class AgentGateway:
    """The only object agent-facing layers hold. Dispatches tool calls with policy checks."""

    def __init__(
        self,
        service: AeroForgeService,
        principal: AgentPrincipal | None = None,
        permissions: AgentPermissions | None = None,
    ) -> None:
        if not isinstance(principal or AgentPrincipal(), AgentPrincipal):
            raise TypeError("agent gateways act only as AgentPrincipal")
        self._svc = service
        self.principal = principal or AgentPrincipal()
        self.permissions = permissions or AgentPermissions()

    def tools(self) -> list[ToolSpec]:
        """Tools permitted at this gateway's tier."""
        lvl = TIERS[self.permissions.tier]
        return [t for t in tool_catalog() if TIERS[t.tier] <= lvl]

    def _project(self, pid: str) -> str:
        allowed = self.permissions.projects
        if allowed is not None and pid not in allowed:
            raise PermissionDeniedError(f"agent policy does not allow project {pid!r}")
        return pid

    def call(self, name: str, arguments: dict[str, Any] | None) -> Any:
        spec = next((t for t in tool_catalog() if t.name == name), None)
        if spec is None:
            raise NotFoundError(f"unknown tool {name!r}")
        if TIERS[spec.tier] > TIERS[self.permissions.tier]:
            raise PermissionDeniedError(
                f"tool {name!r} needs permission tier {spec.tier!r}; "
                f"this agent has {self.permissions.tier!r}"
            )
        try:
            args = spec.input_model.model_validate(arguments or {})
        except ValidationError as e:
            raise InvalidRequestError(
                f"invalid arguments for {name}", details=e.errors(include_url=False)
            ) from None
        # Project allow-list: every tool taking a project is checked here; the only tool
        # addressing project data by another key (get_run) checks the job's project itself;
        # list_projects filters; list_solvers / list_node_types hold no project data.
        if hasattr(args, "project"):
            self._project(args.project)
        with agent_scope():  # no session minting or approval inside an agent tool call
            return spec.handler(self, args)

    # --- handlers needing policy -------------------------------------------------------------
    def _get_run(self, run_id: str) -> dict[str, Any]:
        """A job, only if its project is within the agent's project allow-list. A job of a
        disallowed project is reported as not found (its existence is not disclosed)."""
        try:
            job = self._svc.get_run(run_id)
        except NotFoundError:
            raise NotFoundError(f"no run {run_id!r}") from None
        allowed = self.permissions.projects
        if allowed is not None and job.get("project") not in allowed:
            raise NotFoundError(f"no run {run_id!r}")
        return job

    def _run(self, a: RunArgs) -> dict[str, Any]:
        svc = self._svc
        graph = svc.get_graph_definition(a.project)
        names = [n["name"] for n in graph["definition"]["nodes"]]
        types = {n["name"]: n["type"] for n in graph["definition"]["nodes"]}
        if a.targets is not None:
            unknown = sorted(set(a.targets) - set(names))
            if unknown:
                raise NotFoundError(f"unknown analysis node(s) {unknown}")
        built = svc._graph(svc._open(a.project))
        selected = (
            set(built.graph.order)
            if a.targets is None
            else set(a.targets) | built.graph.ancestors([t for t in a.targets if t in built.graph.specs])
        )
        allow = self.permissions.run_allowlist
        denied = sorted(
            n
            for n in selected
            if not any(fnmatch.fnmatchcase(n, p) or fnmatch.fnmatchcase(types[n], p) for p in allow)
        )
        if not allow or denied:
            raise PermissionDeniedError(
                "run_analyses: node(s) not in the agent run allow-list: "
                + (", ".join(denied) if denied else "(allow-list is empty)")
            )
        wait = min(a.wait_s, self.permissions.max_wait_s)
        job = svc.run_analyses(
            a.project, a.revision, targets=a.targets, by=self.principal, wait=wait > 0, timeout=wait
        )
        return job


def _h(fn: Callable[..., Any]) -> Callable[[AgentGateway, Any], Any]:
    return fn


def tool_catalog() -> list[ToolSpec]:
    """All agent tools (no approval tool exists)."""

    def svc(g: AgentGateway) -> AeroForgeService:
        return g._svc

    def list_projects(g: AgentGateway, a: NoArgs) -> Any:
        allowed = g.permissions.projects
        return [p for p in svc(g).list_projects() if allowed is None or p["id"] in allowed]

    return [
        ToolSpec("list_projects", "read", "List AeroForge projects (id, name, head revision, status).",
                 NoArgs, _h(list_projects)),
        ToolSpec("get_project", "read", "Project summary including its analysis graph summary.",
                 ProjectArg, _h(lambda g, a: svc(g).open_project(a.project))),
        ToolSpec("get_model", "read",
                 "Canonical aircraft model of a revision (SI units; 'units' maps every numeric "
                 "JSON pointer to its unit; 'provenance' is the revision's review status).",
                 GetModelArgs, _h(lambda g, a: svc(g).get_model(a.project, a.revision, path=a.path))),
        ToolSpec("get_requirements", "read",
                 "Requirements of a revision with their traceability to constraints.",
                 RevArg, _h(lambda g, a: svc(g).get_requirements(a.project, a.revision))),
        ToolSpec("get_history", "read", "Revision ancestry (newest first) with draft/approved status.",
                 RevArg, _h(lambda g, a: svc(g).history(a.project, a.revision))),
        ToolSpec("list_solvers", "read",
                 "Installed solver adapters: availability, version, capabilities, manifest "
                 "(validity domain, validation status, limitations).",
                 NoArgs, _h(lambda g, a: svc(g).list_solvers())),
        ToolSpec("list_node_types", "read",
                 "Analysis node types: inputs read, outputs with units, solver capability, fidelity.",
                 NoArgs, _h(lambda g, a: svc(g).list_node_types())),
        ToolSpec("graph_status", "read",
                 "State of every analysis node for a revision: fresh/stale/failed/blocked/"
                 "unavailable, with reasons (changed model paths, upstream changes).",
                 RevArg, _h(lambda g, a: svc(g).graph_status(a.project, a.revision))),
        ToolSpec("get_results", "read",
                 "Analysis results valid for exactly this revision, as quantities with unit, "
                 "provenance, error bars and validity; plus solver id/version and inputs hash. "
                 "Stale results are never returned.",
                 ResultsArgs, _h(lambda g, a: svc(g).get_results(a.project, a.revision, nodes=a.nodes))),
        ToolSpec("compare_revisions", "read",
                 "Model diff (with units), invalidated analyses, result deltas and constraint "
                 "margin changes between two revisions.",
                 CompareArgs, _h(lambda g, a: svc(g).compare_revisions(a.project, a.a, a.b))),
        ToolSpec("check_constraints", "read",
                 "Constraint and requirement compliance: met / violated / indeterminate within "
                 "uncertainty, with the chain requirement → constraint → analysis output → value "
                 "± uncertainty and margin.",
                 RevArg, _h(lambda g, a: svc(g).check_constraints(a.project, a.revision))),
        ToolSpec("impact_preview", "read",
                 "Which analyses a proposed edit would invalidate, and why. Stores nothing.",
                 EditArgs, _h(lambda g, a: svc(g).impact_preview(a.project, a.edits, base=a.base))),
        ToolSpec("estimate_run", "read",
                 "Pre-run resource estimate (CPU seconds, peak memory, disk; units s and B) for "
                 "running analyses, and whether it fits the user's memory budget. Nodes without "
                 "a cost model say 'no estimate available' — do not invent one.",
                 TargetsArg,
                 _h(lambda g, a: svc(g).estimate_run(a.project, a.revision, targets=a.targets))),
        ToolSpec("get_run", "read", "Status and progress of an analysis run started earlier.",
                 RunIdArg, _h(lambda g, a: g._get_run(a.run_id))),
        ToolSpec("propose_change", "propose",
                 "Propose model edits. Always creates a DRAFT revision authored by ai_agent; the "
                 "project head does not move and a human must review and approve it.",
                 ProposeArgs,
                 _h(lambda g, a: svc(g).propose_change(
                     a.project, a.edits, message=a.message, by=g.principal, base=a.base)),
                 read_only=False),
        ToolSpec("generate_report", "report",
                 "Generate the engineering report (HTML, Markdown, JSON evidence) for a revision "
                 "or a comparison of two.",
                 ReportArgs,
                 _h(lambda g, a: svc(g).generate_report(
                     a.project, a.revision, compare_to=a.compare_to, by=g.principal)),
                 read_only=False),
        ToolSpec("run_analyses", "execute",
                 "Run analyses for a revision (stale ones execute; fresh ones are reused). Only "
                 "nodes in the configured allow-list may run.",
                 RunArgs, _h(lambda g, a: g._run(a)), read_only=False),
    ]
