"""Agent tool catalog shared by the MCP server and the built-in AI assistant.

Agents act through an :class:`AgentGateway`: it holds an :class:`AgentPrincipal` (every
revision it creates is authored by ``ai_agent``) and an :class:`AgentPermissions` policy.
There is no approval tool, and the gateway never exposes session minting, so an agent can
never approve a revision, change permission tiers, the memory budget or its own limits.

Permission tiers (cumulative; default ``propose``)::

    read     list_projects, get_project, get_model, get_model_schema, get_requirements,
             get_history, list_solvers, list_node_types, list_templates, get_graph,
             graph_status, get_results, compare_revisions, check_constraints,
             impact_preview, get_run, airfoil_import (stores nothing),
             list_experiments, get_experiment, experiment_statistics, list_optimisations,
             get_optimisation
    propose  + propose_change, import_geometry (DRAFTS; the head does not move),
             define_experiment, define_optimisation (study definitions; nothing runs),
             propose_optimum (the optimum of a finished optimisation as a DRAFT)
    report   + generate_report
    execute  + run_analyses, run_experiment, run_optimisation, only for nodes matching
             ``run_allowlist`` (node name or type id, fnmatch patterns); the selected nodes
             *and their ancestors* must all match. An agent can never override the user's
             memory budget or node limits (they are enforced while the run executes: a node
             over one is killed and fails), and every run is held to the agent's compute quota
             (``max_cases_per_run``, ``max_evaluations_per_run``,
             ``max_nodes_per_run``, ``max_concurrent_jobs``;
             :mod:`aeroforge.service.quota`), refused with ``quota_exceeded``.
    agent    autonomous: + create_project, apply_change, set_model, set_graph,
             add_analysis_node, remove_analysis_node, connect_nodes, set_node_parameters,
             apply_graph_template, import_file, revert_to; run_analyses for any node (no
             allow-list; limits still enforced). Revisions it commits move the head and are
             labelled ``agent_applied`` — never ``human_approved``.

Policy: Settings → Advanced → *AI agent limits* and *External AI clients (MCP)* (stored in
section ``"agent"`` of the home's settings file; see docs/mcp.md). Only a human session can
change it. The tier, ``run_allowlist`` and ``projects`` are for *external* MCP clients, whose
launch flags may only tighten them (:func:`tighten`); the built-in assistant sets its tier per
chat and takes ``import_roots`` and the compute quota from it.

File paths: the import tools read a ``path`` only inside the project folder and the
directories the user approved in ``import_roots``
(:func:`aeroforge.service.importing.resolve_import_path`: symbolic links resolved, no ``..``,
no hidden files, never the AeroForge home or the server state directory). Without a path an
agent sends the content itself.
"""

from __future__ import annotations

import fnmatch
import functools
import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from aeroforge.service.edits import Edit
from aeroforge.service.errors import (
    ConflictError,
    InvalidRequestError,
    NotFoundError,
    PermissionDeniedError,
    ServiceError,
    from_store_error,
)
from aeroforge.service.experiments import DEFAULT_MAX_STUDY_DEFINITIONS, MAX_CASES
from aeroforge.service.identity import AgentPrincipal, agent_scope
from aeroforge.service.importing import (
    MAX_IMPORT_MESSAGE_CHARS,
    MAX_UPLOAD_FILES,
    GeometryImportOptions,
    UploadedFile,
    check_root,
)
from aeroforge.service.optimisations import MAX_EVALUATIONS
from aeroforge.service.quota import (
    DEFAULT_MAX_CASES_PER_RUN,
    DEFAULT_MAX_CONCURRENT_JOBS,
    DEFAULT_MAX_EVALUATIONS_PER_RUN,
    DEFAULT_MAX_NODES_PER_RUN,
    AgentQuota,
)

if TYPE_CHECKING:
    from aeroforge.service.service import AeroForgeService

__all__ = [
    "TIERS",
    "AgentGateway",
    "AgentPermissions",
    "GatewayObserver",
    "ToolSpec",
    "load_agent_permissions",
    "tighten",
    "tool_catalog",
]

#: upper bound of the user's ``max_nodes_per_run`` (the case and evaluation caps have the
#: server's own study limits as theirs)
MAX_NODES_PER_RUN_LIMIT = 10_000

Tier = Literal["read", "propose", "report", "execute", "agent"]
TIERS: dict[str, int] = {"read": 0, "propose": 1, "report": 2, "execute": 3, "agent": 4}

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
    import_roots: list[str] = Field(default_factory=list, max_length=64)
    """Directories (absolute) the user approved for the import tools' ``path``, besides the
    project folder. Only the user changes them, in Settings (``aeroforge-mcp --import-root``
    may only narrow them); no tool changes them."""
    # compute quota (issue #96; :mod:`aeroforge.service.quota`): set by the user only, in
    # Settings; no tool changes it. A run over it is refused with ``quota_exceeded``.
    # Strict (issue #101): a JSON integer only; ``true`` (-> 1), ``"5"`` and ``5.0`` are
    # refused, as NodeSpec refuses them for its fields.
    max_cases_per_run: int = Field(default=DEFAULT_MAX_CASES_PER_RUN, ge=1, le=MAX_CASES,
                                   strict=True)
    """Most cases one ``run_experiment`` may have (default 1000)."""
    max_evaluations_per_run: int = Field(default=DEFAULT_MAX_EVALUATIONS_PER_RUN, ge=1,
                                         le=MAX_EVALUATIONS, strict=True)
    """Largest ``max_evaluations`` one ``run_optimisation`` may have (default 1000)."""
    max_concurrent_jobs: int = Field(default=DEFAULT_MAX_CONCURRENT_JOBS, ge=1, le=64,
                                     strict=True)
    """Most runs (analysis, experiment, optimisation) this agent may have in progress at
    once (default 2)."""
    max_nodes_per_run: int = Field(default=DEFAULT_MAX_NODES_PER_RUN, ge=1,
                                   le=MAX_NODES_PER_RUN_LIMIT, strict=True)
    """Most analysis nodes one graph run may select: a ``run_analyses``, or one case or
    evaluation of a study (default 100; issue #101)."""
    max_study_definitions: int = Field(default=DEFAULT_MAX_STUDY_DEFINITIONS, ge=1, le=100_000,
                                       strict=True)
    """Most study definitions (experiments and optimisations) a project may hold for this
    agent's ``define_*`` calls to add one (issue #96; default 200). Set by the user only, in
    Settings; no tool changes it. Binds external MCP clients and the built-in assistant. Over
    it: ``quota_exceeded``."""

    @property
    def quota(self) -> AgentQuota:
        return AgentQuota(self.max_cases_per_run, self.max_evaluations_per_run,
                          self.max_concurrent_jobs, self.max_nodes_per_run)

    @field_validator("import_roots")
    @classmethod
    def _roots(cls, v: list[str]) -> list[str]:
        out = [check_root(r) for r in v]
        # No approved folder inside another: a folder an agent may write in could otherwise
        # hold a nested approved folder that the agent swaps for a symbolic link to anywhere,
        # since every check follows the approved folders as they are at the time
        resolved = [(r, Path(r).expanduser().resolve()) for r in out]
        for i, (a, ra) in enumerate(resolved):
            for b, rb in resolved[i + 1:]:
                if ra == rb:
                    raise ValueError(f"import directory {b!r} is listed twice (as {a!r})")
                if ra.is_relative_to(rb) or rb.is_relative_to(ra):
                    inner, outer = (a, b) if ra.is_relative_to(rb) else (b, a)
                    raise ValueError(
                        f"import directory {inner!r} is inside {outer!r}; approve only the "
                        "outer folder (an approved folder may not contain another)")
        return out


def load_agent_permissions(home: Path) -> AgentPermissions:
    """The user's agent policy (section ``agent`` of the settings file under ``home``;
    defaults if the file or the section is absent). Read fresh on every call, so a change
    made in Settings applies to the next chat or MCP connection.

    Fails closed: ``ValueError`` if the file cannot be read or the section does not validate
    (the defaults could be looser than what the user wrote)."""
    from aeroforge.service.config_file import ConfigFile

    snap = ConfigFile(Path(home)).read()
    if snap.error:
        raise ValueError(snap.error)
    return AgentPermissions.model_validate(snap.doc.get("agent") or {})


def tighten(perms: AgentPermissions, *, tier: str | None = None,
            allow_run: list[str] | None = None,
            import_roots: list[str] | None = None) -> tuple[AgentPermissions, list[str]]:
    """Apply launch flags (``aeroforge-mcp --tier/--allow-run/--import-root``) to the user's
    policy, **tighten-only**: a flag may lower what the policy allows, never raise it. The
    flags live in the MCP client's own configuration (for example a project's ``.mcp.json``),
    which an agent may be able to write, so they can never widen the policy set in Settings.

    * ``tier``: the lower of the flag and the policy;
    * ``allow_run``: only patterns also in the policy's ``run_allowlist`` are kept;
    * ``import_roots``: only directories inside one of the policy's ``import_roots`` are kept.

    Returns the effective policy and one note per flag value that was ignored because it would
    have loosened the policy."""
    notes: list[str] = []
    update: dict[str, Any] = {}
    if tier is not None:
        if tier not in TIERS:
            raise ValueError(f"unknown tier {tier!r}")
        if TIERS[tier] > TIERS[perms.tier]:
            notes.append(f"--tier {tier} is above the level set in AeroForge Settings "
                         f"({perms.tier}); using {perms.tier}")
        else:
            update["tier"] = tier
    if allow_run is not None:
        allowed = set(perms.run_allowlist)
        kept = [p for p in allow_run if p in allowed]
        for p in allow_run:
            if p not in allowed:
                notes.append(f"--allow-run {p} is not in the analyses allowed in AeroForge "
                             "Settings; ignored")
        update["run_allowlist"] = kept
    if import_roots is not None:
        policy_roots = [Path(r).resolve() for r in perms.import_roots]
        kept_roots: list[str] = []
        for r in import_roots:
            # keep the resolved directory, never the link: a flag naming a symbolic link
            # must not follow it to wherever it points later (the service also checks every
            # import against the Settings roots, ``AeroForgeService._import_bound``)
            res = Path(r).expanduser().absolute().resolve()
            if any(res == root or res.is_relative_to(root) for root in policy_roots):
                # a flag inside (or equal to) one already kept adds nothing: keep the outer
                if not any(res == Path(k) or res.is_relative_to(k) for k in kept_roots):
                    kept_roots = [k for k in kept_roots if not Path(k).is_relative_to(res)]
                    kept_roots.append(str(res))
            else:
                notes.append(f"--import-root {r} is not inside a folder approved in AeroForge "
                             "Settings; ignored")
        update["import_roots"] = kept_roots
    out = perms if not update else AgentPermissions.model_validate(
        {**perms.model_dump(), **update})
    return out, notes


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
    message: str = Field(min_length=1, max_length=MAX_IMPORT_MESSAGE_CHARS,
                         description="Why the change is proposed")


class TargetsArg(RevArg):
    targets: list[str] | None = Field(default=None, description="Node names (default: all)")


class RunArgs(TargetsArg):
    wait_s: float = Field(default=60, ge=0, description="Seconds to wait for completion")


class RunIdArg(_In):
    run_id: str


class ReportArgs(RevArg):
    compare_to: str | None = Field(default=None, description="Optional second revision")


class CreateProjectArgs(_In):
    name: str = Field(min_length=1, max_length=200, description="Display name")
    project_id: str | None = Field(default=None, description="Id (default: derived from name)")
    model: dict[str, Any] | None = Field(
        default=None, description="Initial canonical aircraft model (see get_model_schema)")
    template: str | None = Field(
        default=None, description="Graph template name, or 'auto' (needs a model)")
    message: str = Field(default="initial model", min_length=1,
                         max_length=MAX_IMPORT_MESSAGE_CHARS)


class ApplyArgs(EditArgs):
    message: str = Field(min_length=1, max_length=MAX_IMPORT_MESSAGE_CHARS,
                         description="What the change does and why")


class SetModelArgs(ProjectArg):
    model: dict[str, Any] = Field(description="Complete canonical aircraft model")
    message: str = Field(min_length=1, max_length=MAX_IMPORT_MESSAGE_CHARS)


class SetGraphArgs(ProjectArg):
    definition: dict[str, Any] = Field(
        description="Complete graph document {nodes: [{name, type, settings, inputs, solver, "
        "timeout_s}], base_seed, template}")


class AddNodeArgs(ProjectArg):
    name: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_\-]{0,63}$")
    type: str = Field(description="Node type id (see list_node_types)")
    settings: dict[str, Any] = Field(default_factory=dict)
    inputs: dict[str, str] = Field(default_factory=dict,
                                   description="Input role -> upstream node name")
    solver: str | None = None
    timeout_s: float | None = Field(
        default=None, gt=0, allow_inf_nan=False, strict=True,  # no bool or string (#101)
        description="Wall-clock timeout [s]; may only tighten the human's node_timeout_s")


class NodeNameArg(ProjectArg):
    name: str


class ConnectArgs(ProjectArg):
    node: str = Field(description="Downstream node")
    role: str = Field(description="Input role of the downstream node")
    source: str = Field(description="Upstream node name")


class NodeParamsArgs(ProjectArg):
    name: str
    settings: dict[str, Any] = Field(
        default_factory=dict, description="Settings to merge (null value removes a key)")
    solver: str | None = Field(default=None, description="Preferred solver id ('' clears)")
    timeout_s: float | None = Field(
        default=None, gt=0, allow_inf_nan=False, strict=True,  # no bool or string (#101)
        description="Wall-clock timeout [s]; may only tighten the human's node_timeout_s")


class TemplateArgs(RevArg):
    template: str = Field(description="Template name or 'auto'")


class ImportArgs(ProjectArg):
    path: str = Field(description="File inside the project folder (relative or absolute)")
    kind: str | None = Field(default=None, description="'geometry' or 'airfoil' (optional)")


@functools.cache
def airfoil_import_args() -> type[BaseModel]:
    """``ImportAirfoilRequest`` plus the project whose folder may hold ``path``. Built on first
    use: importing the airfoil package costs about 0.3 s, which modules that only import this
    one (and never list the tools) should not pay."""
    from aeroforge.airfoil.service import ImportAirfoilRequest

    class AirfoilImportArgs(ImportAirfoilRequest):
        project: str | None = Field(default=None, description=(
            "Project whose folder may hold 'path' (optional; nothing is written to it)"))

    return AirfoilImportArgs


class ImportGeometryArgs(ProjectArg, GeometryImportOptions):
    path: str | None = Field(default=None, description=(
        "File inside the project folder or a user-approved import directory (relative paths "
        "are relative to the project folder)"))
    files: list[UploadedFile] | None = Field(
        default=None, min_length=1, max_length=MAX_UPLOAD_FILES, description=(
            "Content instead of a path: the file to import first, then the files it "
            "references (e.g. AVL AFILE airfoils, a .mass file), by the names it uses"))
    message: str | None = Field(default=None, min_length=1, max_length=MAX_IMPORT_MESSAGE_CHARS,
                                description="Revision message")


class RevertArgs(ProjectArg):
    revision: str = Field(description="Existing revision to make the head")


class ExperimentArg(ProjectArg):
    experiment: str = Field(description="Experiment id (exp-…)")


class StatisticsArgs(ExperimentArg):
    confidence: float | None = Field(default=None, gt=0, lt=1,
                                     description="Interval confidence level (default 0.95)")
    quantiles: list[float] | None = Field(default=None, max_length=50,
                                          description="Quantile levels in (0, 1)")


class DefineStudyArgs(ProjectArg):
    definition: dict[str, Any] = Field(description="Study definition (see docs/api.md)")


class RunExperimentArgs(ExperimentArg):
    wait_s: float = Field(default=60, ge=0, description="Seconds to wait for completion")


class OptimisationArg(ProjectArg):
    optimisation: str = Field(description="Optimisation id (opt-…)")


class RunOptimisationArgs(OptimisationArg):
    wait_s: float = Field(default=60, ge=0, description="Seconds to wait for completion")


class ProposeOptimumArgs(OptimisationArg):
    message: str | None = Field(default=None, min_length=1, max_length=MAX_IMPORT_MESSAGE_CHARS,
                                description="Revision message (default: generated)")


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
class GatewayObserver(Protocol):
    """Session accounting hooks (the assistant's agent sessions implement this).

    ``before_call`` may raise a :class:`~aeroforge.service.errors.ServiceError` (e.g. a
    session limit) to refuse the call; ``after_call`` sees every completed call."""

    def before_call(self, gateway: AgentGateway, name: str, args: BaseModel) -> None: ...

    def after_call(self, gateway: AgentGateway, name: str, args: BaseModel, ok: bool,
                   result: Any) -> None: ...

    # optional: ``refused(gateway, name, raw_arguments, error)`` sees calls refused before
    # dispatch (unknown tool, tier, invalid arguments, project allow-list)


class AgentGateway:
    """The only object agent-facing layers hold. Dispatches tool calls with policy checks."""

    def __init__(
        self,
        service: AeroForgeService,
        principal: AgentPrincipal | None = None,
        permissions: AgentPermissions | None = None,
        *,
        session: str | None = None,
        observer: GatewayObserver | None = None,
    ) -> None:
        if not isinstance(principal or AgentPrincipal(), AgentPrincipal):
            raise TypeError("agent gateways act only as AgentPrincipal")
        self._svc = service
        self.principal = principal or AgentPrincipal()
        self.permissions = permissions or AgentPermissions()
        self.session = session
        self.observer = observer
        self._created: set[str] = set()
        """Projects this gateway created (always accessible to it, even with an allow-list)."""

    def tools(self) -> list[ToolSpec]:
        """Tools permitted at this gateway's tier."""
        lvl = TIERS[self.permissions.tier]
        return [t for t in tool_catalog() if TIERS[t.tier] <= lvl]

    def _project(self, pid: str) -> str:
        allowed = self.permissions.projects
        if allowed is not None and pid not in allowed and pid not in self._created:
            raise PermissionDeniedError(f"agent policy does not allow project {pid!r}")
        return pid

    def call(self, name: str, arguments: dict[str, Any] | None) -> Any:
        try:
            spec, args = self._admit(name, arguments)
        except ServiceError as e:
            refused = getattr(self.observer, "refused", None)
            if refused is not None:
                refused(self, name, arguments, e)
            raise
        return self._dispatch(spec, name, args)

    def _admit(self, name: str, arguments: dict[str, Any] | None) -> tuple[ToolSpec, BaseModel]:
        """Tool lookup, tier check, argument validation and project allow-list."""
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
            # JSON-safe details: a model validator's ValueError sits in ``ctx`` as an object,
            # which the MCP SDK cannot serialise (``e.json`` renders it as text)
            raise InvalidRequestError(
                f"invalid arguments for {name}", details=json.loads(e.json(include_url=False))
            ) from None
        # Project allow-list: every tool taking a project is checked here; the only tool
        # addressing project data by another key (get_run) checks the job's project itself;
        # list_projects filters; list_solvers / list_node_types hold no project data.
        if getattr(args, "project", None) is not None:
            self._project(args.project)
        return spec, args

    def _dispatch(self, spec: ToolSpec, name: str, args: BaseModel) -> Any:
        if self.observer is not None:
            self.observer.before_call(self, name, args)
        ok, result = False, None
        try:
            with agent_scope():  # no session minting or approval inside an agent tool call
                try:
                    result = spec.handler(self, args)
                except ServiceError:
                    raise
                except Exception as e:
                    # A store error below the service gets the code HTTP, MCP and the CLI give
                    # it (shared mapping), so an agent gets a typed answer on
                    # every route (bridge, MCP stdio, custom endpoint), never ``internal``.
                    typed = from_store_error(e)
                    if typed is None:
                        raise
                    raise typed from None
            ok = True
            return result
        except ServiceError as e:
            result = {"error": e.to_dict()}
            raise
        finally:
            if self.observer is not None:
                self.observer.after_call(self, name, args, ok, result)

    @property
    def autonomous(self) -> bool:
        return TIERS[self.permissions.tier] >= TIERS["agent"]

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

    def _check_allowlist(self, project: str, targets: list[str] | None, tool: str) -> None:
        """Below the agent tier, every node a run would execute (``targets`` and their
        ancestors; all nodes for ``None``) must match the run allow-list."""
        if self.autonomous:
            return
        svc = self._svc
        graph = svc.get_graph_definition(project)
        types = {n["name"]: n["type"] for n in graph["definition"]["nodes"]}
        built = svc._graph(svc._open(project))
        selected = (
            set(built.graph.order)
            if targets is None
            else set(targets) | built.graph.ancestors([t for t in targets if t in built.graph.specs])
        )
        allow = self.permissions.run_allowlist
        denied = sorted(
            n
            for n in selected
            if not any(fnmatch.fnmatchcase(n, p) or fnmatch.fnmatchcase(types.get(n, ""), p)
                       for p in allow)
        )
        if not allow or denied:
            raise PermissionDeniedError(
                f"{tool}: node(s) not in the agent run allow-list: "
                + (", ".join(denied) if denied else "(allow-list is empty)")
            )

    def _run(self, a: RunArgs) -> dict[str, Any]:
        svc = self._svc
        graph = svc.get_graph_definition(a.project)
        names = [n["name"] for n in graph["definition"]["nodes"]]
        if a.targets is not None:
            unknown = sorted(set(a.targets) - set(names))
            if unknown:
                raise NotFoundError(f"unknown analysis node(s) {unknown}")
        self._check_allowlist(a.project, a.targets, "run_analyses")
        wait = min(a.wait_s, self.permissions.max_wait_s)
        job = svc.run_analyses(
            a.project, a.revision, targets=a.targets, by=self.principal, wait=wait > 0,
            timeout=wait, quota=self.permissions.quota,
        )
        return job

    def _run_experiment(self, a: RunExperimentArgs) -> dict[str, Any]:
        d = self._svc.get_experiment(a.project, a.experiment)["definition"]
        self._check_allowlist(a.project, sorted({o.split(".")[0] for o in d["outputs"]}),
                              "run_experiment")
        wait = min(a.wait_s, self.permissions.max_wait_s)
        return self._svc.run_experiment(a.project, a.experiment, by=self.principal,
                                        wait=wait > 0, timeout=wait,
                                        quota=self.permissions.quota)

    def _run_optimisation(self, a: RunOptimisationArgs) -> dict[str, Any]:
        d = self._svc.get_optimisation(a.project, a.optimisation)["definition"]
        outs = [d["objective"]["output"], *(c["output"] for c in d["constraints"])]
        self._check_allowlist(a.project, sorted({o.split(".")[0] for o in outs}),
                              "run_optimisation")
        wait = min(a.wait_s, self.permissions.max_wait_s)
        return self._svc.run_optimisation(a.project, a.optimisation, by=self.principal,
                                          wait=wait > 0, timeout=wait,
                                          quota=self.permissions.quota)

    # --- imports (issues #56, #57) -------------------------------------------------------------
    def _airfoil_import(self, a: Any) -> dict[str, Any]:
        req = a.model_dump(exclude={"project"}, exclude_unset=True)
        return self._svc.import_airfoil(req, by=self.principal, allow_paths=True,
                                        path_roots=self.permissions.import_roots,
                                        project=a.project)

    def _import_geometry(self, a: ImportGeometryArgs) -> dict[str, Any]:
        opts = GeometryImportOptions.model_validate(
            a.model_dump(include=set(GeometryImportOptions.model_fields), exclude_unset=True))
        return self._svc.import_geometry(
            a.project, by=self.principal, files=a.files, path=a.path, allow_paths=True,
            path_roots=self.permissions.import_roots, message=a.message, options=opts)

    # --- autonomous agent tier ------------------------------------------------------------
    def _create_project(self, a: CreateProjectArgs) -> dict[str, Any]:
        out = self._svc.agent_create_project(
            a.name, by=self.principal, model=a.model, template=a.template,
            project_id=a.project_id, message=a.message, session=self.session)
        self._created.add(out["id"])
        return out

    def _edit_graph(self, project: str, edit: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
        # read, edit and write under the project lock
        return self._svc.agent_edit_graph(project, edit, by=self.principal,
                                          session=self.session)

    def _add_node(self, a: AddNodeArgs) -> dict[str, Any]:
        def edit(doc: dict[str, Any]) -> None:
            if any(n["name"] == a.name for n in doc["nodes"]):
                raise ConflictError(f"node {a.name!r} already exists")
            doc["nodes"].append({"name": a.name, "type": a.type, "settings": a.settings,
                                 "inputs": a.inputs, "solver": a.solver,
                                 "timeout_s": a.timeout_s})
        return self._edit_graph(a.project, edit)

    def _node(self, doc: dict[str, Any], name: str) -> dict[str, Any]:
        node = next((n for n in doc["nodes"] if n["name"] == name), None)
        if node is None:
            raise NotFoundError(f"no analysis node {name!r}")
        return node

    def _remove_node(self, a: NodeNameArg) -> dict[str, Any]:
        def edit(doc: dict[str, Any]) -> None:
            self._node(doc, a.name)
            users = sorted(n["name"] for n in doc["nodes"] if a.name in n["inputs"].values())
            if users:
                raise ConflictError(f"node {a.name!r} feeds {users}; disconnect them first")
            doc["nodes"] = [n for n in doc["nodes"] if n["name"] != a.name]
        return self._edit_graph(a.project, edit)

    def _connect(self, a: ConnectArgs) -> dict[str, Any]:
        def edit(doc: dict[str, Any]) -> None:
            self._node(doc, a.source)
            self._node(doc, a.node)["inputs"][a.role] = a.source
        return self._edit_graph(a.project, edit)

    def _set_params(self, a: NodeParamsArgs) -> dict[str, Any]:
        def edit(doc: dict[str, Any]) -> None:
            node = self._node(doc, a.name)
            for k, v in a.settings.items():
                if v is None:
                    node["settings"].pop(k, None)
                else:
                    node["settings"][k] = v
            if a.solver is not None:
                node["solver"] = a.solver or None
            if a.timeout_s is not None:
                node["timeout_s"] = a.timeout_s
        return self._edit_graph(a.project, edit)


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
        ToolSpec("get_model_schema", "read",
                 "JSON Schema of the canonical aircraft model (what create_project/set_model "
                 "accept).", NoArgs, _h(lambda g, a: svc(g).model_schema())),
        ToolSpec("list_templates", "read", "Registered analysis-graph templates.",
                 NoArgs, _h(lambda g, a: svc(g).list_templates())),
        ToolSpec("get_graph", "read", "The project's analysis graph definition.",
                 ProjectArg, _h(lambda g, a: svc(g).get_graph_definition(a.project))),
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
        ToolSpec("get_run", "read", "Status and progress of an analysis run started earlier.",
                 RunIdArg, _h(lambda g, a: g._get_run(a.run_id))),
        ToolSpec("airfoil_import", "read",
                 "Import an airfoil coordinate file (Selig/Lednicer .dat, XFOIL, MSES, CSV, "
                 "airfoil definition JSON) and return its airfoil definition, diagnostics, "
                 "properties and the file's SHA-256. Send the content ('text' or "
                 "'content_base64') or a 'path' inside the project folder or a user-approved "
                 "import directory. A relative 'path' is taken relative to the project folder "
                 "when 'project' is given, else to the first approved import directory. "
                 "Stores nothing.",
                 airfoil_import_args(), _h(lambda g, a: g._airfoil_import(a))),
        ToolSpec("list_experiments", "read",
                 "Parameter-sweep and Monte Carlo experiments of a project.",
                 ProjectArg, _h(lambda g, a: svc(g).list_experiments(a.project))),
        ToolSpec("get_experiment", "read",
                 "An experiment's definition and results (per-case parameters and outputs with "
                 "unit, provenance and result key; random mode adds Monte Carlo statistics).",
                 ExperimentArg, _h(lambda g, a: svc(g).get_experiment(a.project, a.experiment))),
        ToolSpec("experiment_statistics", "read",
                 "Monte Carlo statistics of a finished random-mode experiment per output: mean "
                 "with a Student t interval, sample standard deviation, quantiles with "
                 "distribution-free order-statistic intervals (i.i.d. sampling only), min/max, "
                 "failed-case counts and the convergence history. Quote intervals with their "
                 "method and assumption.",
                 StatisticsArgs,
                 _h(lambda g, a: svc(g).experiment_statistics(
                     a.project, a.experiment, confidence=a.confidence, quantiles=a.quantiles))),
        ToolSpec("list_optimisations", "read",
                 "Optimisation studies of a project, each with the status of its last run "
                 "(see get_optimisation; 'unknown' with stored_status for a value this "
                 "version does not define).",
                 ProjectArg, _h(lambda g, a: svc(g).list_optimisations(a.project))),
        ToolSpec("get_optimisation", "read",
                 "An optimisation's definition and results: optimum, constraint values and "
                 "margins, KKT check, termination status, evaluation count and history. The "
                 "run status is 'converged' only when the driver reported success and the KKT "
                 "check is satisfied; 'solver_stopped_kkt_not_satisfied' or "
                 "'solver_stopped_kkt_not_checked' mean the driver stopped with success but "
                 "optimality is not verified (status_reason says why); otherwise "
                 "'not_converged', 'stopped' or 'cancelled'.",
                 OptimisationArg,
                 _h(lambda g, a: svc(g).get_optimisation(a.project, a.optimisation))),
        ToolSpec("define_experiment", "propose",
                 "Define a parameter sweep or Monte Carlo experiment (grid/zip/random; random "
                 "mode with scheme iid, lhs or sobol). Stores the definition only; nothing "
                 "runs and the model is not changed.",
                 DefineStudyArgs,
                 _h(lambda g, a: svc(g).define_experiment(
                     a.project, a.definition, by=g.principal,
                     max_definitions=g.permissions.max_study_definitions)),
                 read_only=False),
        ToolSpec("define_optimisation", "propose",
                 "Define an optimisation study: design variables (model pointers with bounds "
                 "and units), objective and constraints (graph outputs node.output, "
                 "unit-checked), driver (SLSQP, trust-constr, COBYLA, differential_evolution). "
                 "Stores the definition only; nothing runs and the model is not changed.",
                 DefineStudyArgs,
                 _h(lambda g, a: svc(g).define_optimisation(
                     a.project, a.definition, by=g.principal,
                     max_definitions=g.permissions.max_study_definitions)),
                 read_only=False),
        ToolSpec("propose_optimum", "propose",
                 "Offer the feasible optimum of a finished optimisation as a DRAFT revision "
                 "authored by ai_agent; the head does not move and a human must approve it.",
                 ProposeOptimumArgs,
                 _h(lambda g, a: svc(g).propose_optimum(a.project, a.optimisation,
                                                        by=g.principal, message=a.message)),
                 read_only=False),
        ToolSpec("propose_change", "propose",
                 "Propose model edits. Always creates a DRAFT revision authored by ai_agent; the "
                 "project head does not move and a human must review and approve it.",
                 ProposeArgs,
                 _h(lambda g, a: svc(g).propose_change(
                     a.project, a.edits, message=a.message, by=g.principal, base=a.base)),
                 read_only=False),
        ToolSpec("import_geometry", "propose",
                 "Import an OpenVSP/AVL/XFLR5/CPACS file as a DRAFT revision, or attach "
                 "STEP/IGES/STL/OBJ/glTF as reference geometry; returns the import report "
                 "(mapped/approximated/assumed/dropped/unsupported items) and provenance. "
                 "Never approves; the head does not move. Give 'files' (content) or a 'path' "
                 "inside the project folder or a user-approved import directory.",
                 ImportGeometryArgs, _h(lambda g, a: g._import_geometry(a)), read_only=False),
        ToolSpec("generate_report", "report",
                 "Generate the engineering report (HTML, Markdown, JSON evidence) for a revision "
                 "or a comparison of two.",
                 ReportArgs,
                 _h(lambda g, a: svc(g).generate_report(
                     a.project, a.revision, compare_to=a.compare_to, by=g.principal)),
                 read_only=False),
        ToolSpec("run_analyses", "execute",
                 "Run analyses for a revision (stale ones execute; fresh ones are reused) "
                 "through the service's run queue, under the user's memory budget and node limits "
                 "(enforced while it runs). Below the 'agent' tier "
                 "only nodes in the configured allow-list may run.",
                 RunArgs, _h(lambda g, a: g._run(a)), read_only=False),
        ToolSpec("run_experiment", "execute",
                 "Run an experiment's cases through the analysis graph (cached, under the "
                 "user's memory budget and node limits). Below the 'agent' tier the output nodes and their ancestors "
                 "must be in the run allow-list.",
                 RunExperimentArgs, _h(lambda g, a: g._run_experiment(a)), read_only=False),
        ToolSpec("run_optimisation", "execute",
                 "Run an optimisation: every evaluation goes through the analysis graph on an "
                 "in-memory copy of the base model (no revision changes), under the user's "
                 "memory budget and node limits. Below the 'agent' tier the objective/constraint nodes and their "
                 "ancestors must be in the run allow-list.",
                 RunOptimisationArgs, _h(lambda g, a: g._run_optimisation(a)), read_only=False),
        # --- autonomous agent tier ------------------------------------------------------
        ToolSpec("create_project", "agent",
                 "Create a project, optionally with an initial canonical model and a graph "
                 "template. Its initial revision is labelled agent_applied (not reviewed).",
                 CreateProjectArgs, _h(lambda g, a: g._create_project(a)), read_only=False),
        ToolSpec("apply_change", "agent",
                 "Apply model edits (same vocabulary as propose_change) and COMMIT them as a "
                 "new head revision labelled agent_applied. A human can review and approve "
                 "it later; it is never human_approved by this tool.",
                 ApplyArgs,
                 _h(lambda g, a: svc(g).agent_apply_change(
                     a.project, a.edits, message=a.message, by=g.principal, base=a.base,
                     session=g.session)),
                 read_only=False),
        ToolSpec("set_model", "agent",
                 "Replace the whole model with a complete canonical document (new head "
                 "revision, agent_applied).",
                 SetModelArgs,
                 _h(lambda g, a: svc(g).agent_commit_model(
                     a.project, a.model, message=a.message, by=g.principal, session=g.session)),
                 read_only=False),
        ToolSpec("set_graph", "agent", "Replace the project's analysis graph definition.",
                 SetGraphArgs,
                 _h(lambda g, a: svc(g).agent_set_graph_definition(
                     a.project, a.definition, by=g.principal, session=g.session)),
                 read_only=False),
        ToolSpec("add_analysis_node", "agent", "Add one analysis node to the graph.",
                 AddNodeArgs, _h(lambda g, a: g._add_node(a)), read_only=False),
        ToolSpec("remove_analysis_node", "agent",
                 "Remove an analysis node (it must not feed other nodes).",
                 NodeNameArg, _h(lambda g, a: g._remove_node(a)), read_only=False),
        ToolSpec("connect_nodes", "agent",
                 "Connect an upstream node to an input role of a downstream node.",
                 ConnectArgs, _h(lambda g, a: g._connect(a)), read_only=False),
        ToolSpec("set_node_parameters", "agent",
                 "Merge settings into an analysis node; optionally set its solver/timeout.",
                 NodeParamsArgs, _h(lambda g, a: g._set_params(a)), read_only=False),
        ToolSpec("apply_graph_template", "agent",
                 "Replace the graph with a registered template built for a revision's model.",
                 TemplateArgs,
                 _h(lambda g, a: svc(g).agent_apply_template(
                     a.project, a.template, by=g.principal, revision=a.revision,
                     session=g.session)),
                 read_only=False),
        ToolSpec("import_file", "agent",
                 "Import a geometry or airfoil file that is inside the project folder with an "
                 "installed importer.",
                 ImportArgs,
                 _h(lambda g, a: svc(g).import_file(
                     a.project, a.path, by=g.principal, kind=a.kind, session=g.session)),
                 read_only=False),
        ToolSpec("revert_to", "agent",
                 "Move the project head back to an existing revision (history is kept).",
                 RevertArgs,
                 _h(lambda g, a: svc(g).agent_set_head(
                     a.project, a.revision, by=g.principal, session=g.session)),
                 read_only=False),
    ]
