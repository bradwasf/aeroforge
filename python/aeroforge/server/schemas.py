"""Typed request/response models of the HTTP API (they define ``schemas/openapi.json``).

Models mirror the dicts returned by :class:`aeroforge.service.AeroForgeService`. Numbers
that are analysis results are :class:`ResultQuantity` (value, unit, provenance, error bars,
validity).
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from aeroforge.service.edits import Edit
from aeroforge.service.importing import (
    MAX_IMPORT_MESSAGE_CHARS,
    MAX_UPLOAD_FILES,
    GeometryImportOptions,
    UploadedFile,
)
from aeroforge.service.optimiser import RunStatus

Provenance = Literal[
    "ai_hypothesis", "analytical", "solver_output", "experimental_data", "validated", "human_approved"
]


class _M(BaseModel):
    model_config = ConfigDict(extra="allow")


# --- common --------------------------------------------------------------------------------
class ErrorBody(_M):
    code: str
    message: str
    details: Any = None


class ErrorResponse(_M):
    error: ErrorBody


class LaunchCode(_M):
    code: str = Field(description="single-use launch code (not the token)")
    url: str = Field(description="UI launch URL with the code in its fragment")
    expires_in_s: float


class LaunchExchange(_M):
    code: str = Field(min_length=1, max_length=256)


class TokenGrant(_M):
    token: str = Field(description="the per-start API token, for Authorization: Bearer")


class Health(_M):
    status: str
    version: str
    home: str
    node_types: int
    templates: int
    solvers: int
    plugin_problems: list[str]


class ScalarQuantity(_M):
    value: float
    unit: str


# --- projects and revisions -------------------------------------------------------------------
class ProjectSummary(_M):
    id: str
    name: str | None = None
    created: str | None = None
    head: str | None = None
    #: "agent_applied": committed by an AI agent in agent mode, not reviewed by a human
    head_status: Literal["draft", "agent_applied", "approved"] | None = None
    revision_count: int | None = None
    #: "broken" if the project's event log fails its hash-chain check (after the crash
    #: recovery in ``Project.open``); ``log_problem`` then says why
    log_integrity: Literal["ok", "broken"] | None = None
    log_problem: str | None = None
    error: str | None = None


class GraphSummary(_M):
    template: str | None
    base_seed: int
    nodes: int
    unavailable: list[str]


class ProjectDetail(ProjectSummary):
    graph: GraphSummary


class CreateProject(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=200)
    id: str | None = Field(default=None, description="Project id; default: slug of name")
    model: dict[str, Any] | None = Field(default=None, description="Initial aircraft model")
    template: str | None = Field(default=None, description="Graph template name or 'auto'")
    example: Literal["navion", "navion-unassisted"] | None = Field(
        default=None, description="Built-in model and graph. Omit model and template."
    )
    message: str = Field(default="initial model", min_length=1,
                         max_length=MAX_IMPORT_MESSAGE_CHARS)


class Approval(_M):
    revision: str
    approved_by: str
    approver_kind: Literal["human"]
    session: str
    timestamp: str
    note: str = ""


class AgentAppliedInfo(_M):
    revision: str
    agent: str
    session: str | None = None
    timestamp: str


class RevisionInfo(_M):
    id: str
    parent: str | None
    timestamp: str
    author: str
    author_kind: Literal["human", "ai_agent"]
    message: str
    model_hash: str
    schema_version: int
    #: approved > agent_applied > draft. ``agent_applied`` is never human approval
    status: Literal["draft", "agent_applied", "approved"]
    approval: Approval | None
    agent_applied: AgentAppliedInfo | None = None
    is_head: bool


class ModelResponse(_M):
    revision: RevisionInfo
    path: str
    model: Any
    units: dict[str, str] = Field(description="SI unit per numeric-leaf JSON pointer")
    provenance: Literal["human_approved", "ai_hypothesis", "unreviewed"] = Field(
        description="Review status of the model's input numbers"
    )
    unit_system: str


class RequirementOut(_M):
    id: str
    kind: str
    title: str
    comparator: str | None = None
    target: ScalarQuantity | None = None
    constraints: list[str]


class RequirementsResponse(_M):
    revision: RevisionInfo
    provenance: str
    requirements: list[RequirementOut]


class Change(_M):
    path: str
    kind: Literal["added", "removed", "changed"]
    old: Any
    new: Any
    unit: str | None


class StaleReason(_M):
    kind: str
    detail: str = ""
    paths: list[str] = []


class ProposeChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    edits: list[Edit] = Field(min_length=1)
    message: str = Field(min_length=1, max_length=MAX_IMPORT_MESSAGE_CHARS)
    base: str | None = Field(default=None, description="Base revision (default head)")
    move_head: bool | None = None


class ImportModel(BaseModel):
    model_config = ConfigDict(extra="forbid")
    model: dict[str, Any]
    message: str = Field(min_length=1, max_length=MAX_IMPORT_MESSAGE_CHARS)
    base: str | None = "head"
    move_head: bool | None = None


class ChangeResult(_M):
    revision: RevisionInfo
    changes: list[Change]
    impacted_nodes: dict[str, list[StaleReason]]


class GeometryImportRequest(GeometryImportOptions):
    """Upload for ``POST /api/projects/{project}/imports``: the file content (base64 or
    text) plus importer options. Server-side paths are never read for HTTP callers."""

    files: list[UploadedFile] | None = Field(
        default=None, min_length=1, max_length=MAX_UPLOAD_FILES, description=(
            "The file to import first, then the files it references (AVL AFILE airfoils and "
            ".mass, XFLR5 foils, glTF buffers) under the names it uses. Required."))
    path: str | None = Field(default=None, description=(
        "Not accepted over HTTP: any value is refused with 403 path_not_allowed"))
    message: str | None = Field(default=None, min_length=1, max_length=MAX_IMPORT_MESSAGE_CHARS,
                                description="Revision message (default 'Import <file> (<format>)')")


class ImportProvenance(_M):
    sha256: str
    size: int
    format: str
    format_version: str | None
    importer: str = Field(description="Importer id and version, e.g. aeroforge.io.avl/1")
    referenced_files: list[dict[str, Any]]


class GeometryImportResult(_M):
    revision: RevisionInfo
    status: Literal["draft"] = Field(description="Imports are never approved")
    tier: Literal["parametric", "reference"]
    import_dir: str = Field(description="Project-relative folder with the stored copies")
    stored_files: list[str]
    report_file: str
    report: dict[str, Any] = Field(description="The import report (counts, entries, units, "
                                   "frame, provenance)")
    provenance: ImportProvenance | None
    warnings: list[str]


class AirfoilImportResult(_M):
    model_config = ConfigDict(extra="allow", populate_by_name=True)
    schema_id: str = Field(alias="schema", description="aeroforge.airfoil_import/1")
    definition: dict[str, Any] = Field(description="The airfoil definition document (contract defined in aeroforge.airfoil)")
    result: dict[str, Any] = Field(description="Diagnostics, normalisation, properties, sha256")


class ApproveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note: str = ""
    set_head: bool = True
    force: bool = False


class SetHead(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: str


class ImpactRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    edits: list[Edit] = Field(min_length=1)
    base: str | None = None


class ImpactResponse(_M):
    base: str
    changes: list[Change]
    invalidated: dict[str, list[StaleReason]]
    unaffected: list[str]
    unavailable: dict[str, str]


# --- graph ----------------------------------------------------------------------------------
class SolverIdentity(_M):
    id: str
    version: str


class NodeStatus(_M):
    node: str
    node_type: str
    node_version: str | None
    state: Literal["fresh", "stale", "failed", "unavailable", "blocked"]
    key: str | None
    reasons: list[StaleReason]
    detail: str
    needs: dict[str, str]
    solver_capability: str | None
    preferred_solver: str | None
    provenance: str | None
    fidelity: str | None
    error: dict[str, Any] | None
    solver: SolverIdentity | None = None


class Edge(_M):
    from_: str = Field(alias="from")
    to: str
    role: str


class GraphStatus(_M):
    revision: str
    nodes: list[NodeStatus]
    edges: list[Edge]
    counts: dict[str, int]
    order: list[str]


class GraphDefinitionResponse(_M):
    definition: dict[str, Any]
    unavailable: dict[str, str]
    order: list[str]


class ApplyTemplate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    template: str
    revision: str | None = None


class NodeTypeInfo(_M):
    type_id: str
    version: str
    description: str
    reads: list[str]
    needs: list[str]
    solver_capability: str | None
    fidelity: str
    provenance: str
    executor: str
    uses_seed: bool
    outputs: dict[str, str]
    output_schema: dict[str, Any]
    settings_schema: dict[str, Any] | None
    module: str


class TemplateInfo(_M):
    name: str
    description: str
    vehicle_classes: list[str]


class SolverOut(_M):
    id: str
    name: str
    available: bool
    version: str | None
    reason: str
    capabilities: list[str]
    manifest: dict[str, Any]


# --- results --------------------------------------------------------------------------------
class ResultQuantity(_M):
    path: str
    value: float | list[float]
    unit: str
    provenance: Provenance
    numerical_error: float | None = Field(description="Absolute half-width; null = unquantified")
    numerical_error_method: str
    model_uncertainty: float | None = Field(description="Absolute half-width; null = unquantified")
    model_uncertainty_source: str
    total_uncertainty: float | None
    uncertainty_status: Literal["quantified", "partial", "unquantified"]
    validity: Literal["validated", "unvalidated"]
    validity_basis: str


class ValidityFlag(_M):
    parameter: str
    value: float | None = None
    domain_min: float | None = None
    domain_max: float | None = None
    severity: str
    message: str


class ResultEntry(_M):
    node: str
    node_type: str
    state: str
    key: str | None
    detail: str
    reasons: list[StaleReason]
    error: dict[str, Any] | None
    quantities: list[ResultQuantity]
    outputs: dict[str, Any] | None
    node_version: str | None = None
    provenance: Provenance | None = None
    fidelity: str | None = None
    solver: SolverIdentity | None = None
    input_hash: str | None = None
    seed: int | None = None
    warnings: list[str] = []
    validity: list[ValidityFlag] = []
    accuracy: dict[str, Any] = {}
    units: dict[str, str] = {}
    started_at: str | None = None
    wall_time_s: ScalarQuantity | None = None


class ResultsResponse(_M):
    revision: str
    results: list[ResultEntry]


class ConstraintValue(_M):
    value: float = Field(description="Nominal value (inputs at their nominal values)")
    unit: str
    uncertainty: float | None = Field(
        description="Half-width of the smallest interval centred on the nominal value that "
        "contains the rigorous interval enclosure; null = unquantified or unbounded"
    )
    interval: list[float] | None = Field(
        default=None, min_length=2, max_length=2,
        description="[lo, hi]: outward-rounded interval-arithmetic enclosure over the input "
        "uncertainty box (contains every possible value; may be wider than the true range); "
        "null when an input is unquantified or no finite enclosure exists",
    )
    provenance: list[str]
    validity: Literal["validated", "unvalidated"]


class LinearisedEstimate(_M):
    uncertainty: float = Field(description="First-order secant sum; NOT a bound")
    unit: str
    label: str


class ConstraintInput(_M):
    name: str
    node: str
    output: str
    state: str | None = None
    key: str | None = None
    provenance: str | None = None
    value: float | None = None
    unit: str | None = None
    total_uncertainty: float | None = None
    validity: str | None = None


class ConstraintOut(_M):
    id: str
    expression: str
    comparator: Literal["<=", ">="]
    bound: ScalarQuantity
    description: str
    requirements: list[str]
    inputs: list[ConstraintInput]
    status: Literal["met", "violated", "indeterminate", "unknown", "error"]
    basis: Literal["within_uncertainty", "nominal_only"] | None = None
    method: Literal["interval_arithmetic", "nominal"] | None = Field(
        default=None, description="How the uncertainty-aware verdict was obtained"
    )
    validity: Literal["validated", "unvalidated"] | None = None
    value: ConstraintValue | None
    margin: ConstraintValue | None
    linearised_estimate: LinearisedEstimate | None = Field(
        default=None,
        description="Displayed for information only; never the basis of met/violated",
    )
    reason: str | None = None


class RequirementCompliance(_M):
    id: str
    kind: str
    title: str
    comparator: str | None
    target: ScalarQuantity | None
    status: Literal["met", "violated", "indeterminate", "unverified", "no_constraint"]
    basis: Literal["within_uncertainty", "nominal_only"] | None
    validity: Literal["validated", "unvalidated"]
    constraints: list[str]


class ComplianceResponse(_M):
    revision: str
    constraints: list[ConstraintOut]
    requirements: list[RequirementCompliance]
    counts: dict[str, int]


class OutputDelta(_M):
    path: str
    unit: str | None
    a: float | list[float] | None
    b: float | list[float] | None
    provenance_a: str | None
    provenance_b: str | None
    delta: float | list[float] | None = None
    rel_delta: float | None = None
    rel_delta_reason: Literal["zero_baseline", "within_resolution", "overflow"] | None = Field(
        default=None, description="Why a scalar relative change cannot be reported"
    )
    rel_delta_floor: float | None = Field(
        default=None, gt=0, description="Relative change requires |A| above this value in output units"
    )
    max_abs_delta: float | None = None


class NodeDelta(_M):
    node: str
    state_a: str
    state_b: str
    same_key: bool
    outputs: list[OutputDelta]


class ConstraintDelta(_M):
    id: str
    status_a: str | None
    status_b: str | None
    margin_a: float | None
    margin_b: float | None
    unit: str | None
    margin_delta: float | None = None


class CompareResponse(_M):
    a: RevisionInfo
    b: RevisionInfo
    changes: list[Change]
    invalidated: dict[str, list[StaleReason]]
    result_deltas: list[NodeDelta]
    constraints: list[ConstraintDelta]


# --- runs, experiments, reports ---------------------------------------------------------------
class RunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: str | None = None
    targets: list[str] | None = Field(default=None, description="Node names; default all")
    override_budget: bool = Field(
        default=False,
        description="Keep node limits and timeouts in the graph that exceed the execution "
                    "settings' defaults (human sessions only); every limit is still enforced "
                    "at run time and the memory budget is never lifted",
    )


class ExecutionSettingsOut(_M):
    max_workers: int
    memory_budget_bytes: int | None
    node_cpu_seconds: float | None = None
    node_memory_bytes: int | None = None
    node_timeout_s: float | None = Field(
        default=None, description="Wall-clock timeout ceiling of every node [s]; null: none")


class Hardware(_M):
    platform: str
    cpu_count: int | None
    cpu_count_source: str
    total_memory_bytes: int | None
    total_memory_source: str


class SettingOption(_M):
    value: Any
    label: str
    description: str = ""


class SettingFieldOut(_M):
    """One setting, as the registry describes it (``aeroforge.service.settings_schema``)."""

    key: str = Field(description="The setting's address, e.g. agent.max_cases_per_run")
    section: str
    level: Literal["basic", "advanced"]
    label: str
    help: str
    type: Literal["int", "float", "bool", "enum", "string", "path", "path_list",
                  "string_list", "project_list", "duration", "bytes", "secret", "unit_map"]
    unit: str | None = Field(default=None, description="SI unit of the stored value (s, B)")
    nullable: bool
    null_label: str | None = None
    options: list[SettingOption] = Field(default_factory=list)
    default: Any = None
    apply: Literal["live", "next_chat", "mcp_reconnect", "restart"]
    guard: Literal["human", "agent_limit"] = Field(
        description="agent_limit: raising it needs confirm_loosen and is audited")
    restart_required: bool
    human_only: bool
    visible_if: str | None = None
    minimum: float | None = None
    maximum: float | None = None
    exclusive_minimum: float | None = None
    exclusive_maximum: float | None = None
    max_items: int | None = None
    max_length: int | None = None


class SettingsSectionOut(_M):
    id: str
    level: Literal["basic", "advanced"]
    title: str
    description: str
    fields: list[SettingFieldOut]


class SettingsFieldError(_M):
    field: str
    message: str
    label: str | None = None


class SettingsProblem(_M):
    section: str = Field(description="Config section that cannot be used, or 'file'")
    message: str
    fields: list[SettingsFieldError] = Field(default_factory=list)
    effect: str


class SettingsOverride(_M):
    value: Any
    source: str


class McpClientConfig(_M):
    command: str
    args: list[str]
    available: bool = Field(description="Whether the MCP server is installed with this copy")


class SettingsContext(_M):
    host_app: str | None = Field(default=None, description="'desktop' inside the desktop app")
    home: str
    state_dir: str
    components_dir: str | None = Field(
        default=None, description="Component store (solvers and databases)")
    official_source_url: str | None = Field(
        default=None, description="Index address of the official component source (shown "
        "read-only; Settings turns it on or off with components.official_source)")
    tools_dir: str | None = Field(
        default=None, description="Folder searched first for solver programs")
    api_port: int | None = Field(
        default=None, description="Port this service answers on, on 127.0.0.1 (the desktop "
        "app prefers 47610 and picks a free port by itself when that one is taken)")
    mcp_client: McpClientConfig | None = Field(
        default=None, description="How an MCP client starts this installation's MCP server")


class SettingsResponse(_M):
    execution: ExecutionSettingsOut = Field(
        description="Execution settings in force (legacy block; also in values)")
    hardware: Hardware
    schema_version: int | None = None
    revision: str | None = Field(
        default=None, description="Changes whenever any setting (or the saved key) changes")
    sections: list[SettingsSectionOut] = Field(default_factory=list)
    values: dict[str, Any] = Field(
        default_factory=dict, description="Value of every setting by key; a secret appears "
        "only as {set, origin, updated, matches}")
    overrides: dict[str, SettingsOverride] = Field(default_factory=dict)
    errors: list[SettingsProblem] = Field(default_factory=list)
    context: SettingsContext | None = None
    dry_run: bool | None = None
    repaired: dict[str, list[str]] | None = Field(
        default=None, description="After a repair: per section, the keys that were dropped")


class ExecutionSettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    max_workers: int | None = Field(default=None, ge=1, le=256)
    memory_budget_bytes: int | None = Field(
        default=None, ge=64 * 1024**2,
        description="Resident-memory budget of one run's nodes together [B], enforced at run "
                    "time as a per-node cap of memory_budget_bytes // max_workers; null clears it"
    )
    node_cpu_seconds: float | None = Field(
        default=None, gt=0, allow_inf_nan=False,
        description="Default CPU-time limit of every node [s], enforced at run time; null clears it",
    )
    node_memory_bytes: int | None = Field(
        default=None, ge=64 * 1024**2,
        description="Default resident-memory limit of every node [B], enforced at run time; "
        "null clears it",
    )
    node_timeout_s: float | None = Field(
        default=None, gt=0, allow_inf_nan=False,
        description="Wall-clock timeout ceiling of every node [s] (default 3600); a node's "
        "own timeout may only tighten it; null removes the ceiling",
    )


class SettingsUpdate(BaseModel):
    """Either the legacy ``{"execution": {...}}`` body, or changes by setting key."""

    model_config = ConfigDict(extra="forbid")
    execution: ExecutionSettingsUpdate | None = None
    changes: dict[str, Any] | None = Field(
        default=None, description="{setting key: new value}; validated against the registry, "
        "every error names its key. assistant.custom.api_key: the key (null removes it)")
    expected: dict[str, Any] | None = Field(
        default=None, description="{setting key: value last seen}: a stale one is refused "
        "with 409 settings_conflict and nothing is written")
    reset: list[str] | None = Field(
        default=None, description="Setting keys to put back to their defaults, or whole "
        "sections (execution, agent, assistant, imports, ui) to reset")
    repair: list[str] | None = Field(
        default=None, description="Invalid sections (execution, agent, assistant, imports, "
        "ui) to repair: the keys that do not validate are dropped and the others kept; "
        "dropping a key that falls back to a looser default needs confirm_loosen")
    confirm_loosen: bool | None = Field(
        default=None, description="Needed to raise an AI agent limit (else 409 "
        "confirmation_required, listing each change and its consequence)")
    dry_run: bool | None = Field(default=None, description="Validate only; nothing is saved")


class RunInfo(_M):
    id: str
    kind: str
    project: str
    actor: str
    params: dict[str, Any]
    state: Literal["running", "completed", "failed", "cancelled"]
    created: str
    finished: str | None
    progress: dict[str, Any]
    result: dict[str, Any] | None
    error: str | None


class ActiveJob(_M):
    id: str
    kind: str
    project: str
    created: str
    progress: dict[str, Any]


class DirtyClient(_M):
    client_id: str
    detail: str | None
    expires_in_s: float


class ActivityOut(_M):
    """What would be interrupted right now: running jobs and unsaved client work."""

    busy: bool
    active_jobs: list[ActiveJob]
    dirty: bool
    dirty_clients: list[DirtyClient]
    client_ttl_s: float
    draining: bool = False
    """New runs are refused because the desktop app is about to install an update."""


class DrainIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    draining: bool


class ClientStateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dirty: bool
    detail: str | None = Field(default=None, max_length=200)


class ClientStateOut(_M):
    client_id: str
    dirty: bool
    ttl_s: float


class ExperimentOut(_M):
    id: str
    definition: dict[str, Any]
    results: dict[str, Any] | None


class ExperimentSummary(_M):
    id: str
    name: str
    mode: str
    revision: str
    has_results: bool


class ExperimentStatistics(_M):
    """Monte Carlo statistics of a random-mode experiment (``aeroforge.service.mc_stats``)."""

    experiment: str
    scheme: str
    replicates: int | None
    confidence: float
    assumption: str
    note: str
    cancelled_cases: list[int] = Field(default_factory=list, description=(
        "Cases cancelled while running: not samples, neither successes nor failures"))
    outputs: dict[str, Any]


class OptimisationOut(_M):
    id: str
    definition: dict[str, Any]
    results: dict[str, Any] | None


class OptimisationSummary(_M):
    id: str
    name: str
    revision: str
    method: str
    has_results: bool
    status: RunStatus | Literal["unknown"] | None = Field(description=(
        "Status of the last run (null before the first): 'converged' only when the driver "
        "reported success and AeroForge's KKT check of the final point is satisfied; "
        "'solver_stopped_kkt_not_satisfied' / 'solver_stopped_kkt_not_checked' when the "
        "driver reported success but the KKT check is not satisfied / did not run; "
        "'not_converged' (no success, or success after a failed evaluation or without an "
        "optimum), 'stopped' (evaluation budget, or a failed evaluation under a gradient "
        "driver) or 'cancelled'; 'unknown' when the stored value is none of these (see "
        "stored_status)"))
    stored_status: str | None = Field(default=None, description=(
        "The stored status when it is not a known value (status 'unknown'), else null"))


class ProposeOptimumRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    message: str | None = Field(default=None, min_length=1, max_length=MAX_IMPORT_MESSAGE_CHARS)


class ProposeOptimumOut(_M):
    optimisation: str
    revision: dict[str, Any]
    changes: list[dict[str, Any]]
    impacted_nodes: dict[str, Any]


class ReportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: str | None = None
    compare_to: str | None = None


class ReportInfo(_M):
    id: str
    revision: str
    compare_to: str | None
    content_sha256: str
    files: list[str]
    path: str
    compliance_counts: dict[str, int]


class ReportSummary(_M):
    id: str
    revision: str
    compare_to: str | None
    content_sha256: str
    generated_at: str
    #: False if the job writing the report stopped part-way: ``missing`` lists the files that
    #: are not there (they answer 404); generate the report again
    complete: bool = True
    missing: list[str] = Field(default_factory=list)


class ModelChoice(_M):
    id: str
    name: str
    default: bool = False
    efforts: list[str] = Field(default_factory=list)
    default_effort: str | None = None


class ProviderInfo(_M):
    """One agent provider as detected on this machine (local probes only)."""

    id: str
    name: str
    kind: Literal["cli", "endpoint"]
    found: bool
    path: str | None
    version: str | None
    #: from the CLI's own status command; ``unknown`` if it has none we can use
    auth: Literal["signed_in", "signed_out", "unknown", "not_required"]
    #: the provider's own sign-in command, for the user to run (AeroForge never runs it)
    login_command: str | None
    enabled: bool
    enabled_by_default: bool
    #: "full": only AeroForge tools; "partial": the CLI keeps some built-in tools
    tools_restricted: Literal["full", "partial", "none"]
    restriction_note: str
    turns_supported: bool
    unsupported_reason: str | None
    usable: bool
    models: list[ModelChoice]
    model: str | None
    effort: str | None
    message: str
    notes: list[str]
    checked_at: float
    #: partial restriction: usable only after the user's one-time consent (per installation)
    consent_required: bool = False
    #: what the user consents to (shown verbatim in the panel)
    consent_text: str | None = None
    consented: bool = False
    #: short id of the installed binary; consent is tied to it (a changed binary asks again)
    install_id: str | None = None
    #: the provider wire protocol AeroForge speaks to this version (OpenCode: "1" or "2")
    api: str | None = None


class AssistantStatus(_M):
    """Always present (no enable switch). ``available`` false → ``message`` says why, quietly."""

    available: bool
    provider: str | None = Field(description="Provider new chats use (chosen or automatic)")
    chosen: str | None = Field(description="The user's saved choice, if any")
    automatic: bool
    preference_order: list[str]
    default_mode: Literal["agent", "propose"]
    message: str
    providers: list[ProviderInfo]
    custom: dict[str, Any] | None
    limits: dict[str, Any]
    settings_error: str | None
    provenance: Literal["ai_hypothesis"]


class AssistantSettings(BaseModel):
    """Panel preferences (the assistant settings, saved like every setting). No secrets."""

    model_config = ConfigDict(extra="forbid")
    confirm_loosen: bool | None = Field(
        default=None, description="Needed to raise a chat limit or make new chats start "
        "in agent mode")
    provider: str | None = None
    tier: Literal["agent", "propose"] | None = None
    providers: dict[str, dict[str, Any] | None] | None = None
    custom: dict[str, Any] | None = None
    limits: dict[str, Any] | None = None


class AssistantChat(BaseModel):
    model_config = ConfigDict(extra="forbid")
    message: str = Field(min_length=1, max_length=100_000)
    session: str | None = Field(default=None, description="Continue this chat")
    project: str | None = None
    mode: Literal["agent", "propose"] | None = Field(
        default=None, description="Agent mode (autonomous, default) or propose-only")
    provider: str | None = None
    model: str | None = Field(default=None, max_length=200)
    effort: str | None = Field(default=None, max_length=40)


class SessionSummary(_M):
    id: str
    provider: str
    mode: Literal["agent", "propose"]
    state: Literal["idle", "running", "cancelled", "undone"]
    created_at: float
    tool_calls: int
    active_s: float
    runs: list[dict[str, Any]]
    revisions: list[dict[str, Any]]
    created_projects: list[str]
    touched_projects: list[str]
    limit_hit: str | None
    limits: dict[str, Any]
    activity: list[dict[str, Any]]


class UndoResult(_M):
    session: str
    restored: list[dict[str, Any]]
    errors: list[dict[str, Any]]
    #: projects this chat created: delete them separately (confirmed) if unwanted
    created: list[str]


class ProviderConsent(BaseModel):
    model_config = ConfigDict(extra="forbid")
    install_id: str = Field(pattern=r"^[0-9a-f]{16}$",
                            description="The install_id shown with the consent text")


class DeleteCreated(BaseModel):
    model_config = ConfigDict(extra="forbid")
    projects: list[str] = Field(min_length=1)
