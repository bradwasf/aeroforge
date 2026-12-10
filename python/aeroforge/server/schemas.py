"""Typed request/response models of the HTTP API (they define ``schemas/openapi.json``).

Models mirror the dicts returned by :class:`aeroforge.service.AeroForgeService`. Numbers
that are analysis results are :class:`ResultQuantity` (value, unit, provenance, error bars,
validity).
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from aeroforge.service.edits import Edit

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
    head_status: Literal["draft", "approved"] | None = None
    revision_count: int | None = None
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
    message: str = "initial model"


class Approval(_M):
    revision: str
    approved_by: str
    approver_kind: Literal["human"]
    session: str
    timestamp: str
    note: str = ""


class RevisionInfo(_M):
    id: str
    parent: str | None
    timestamp: str
    author: str
    author_kind: Literal["human", "ai_agent"]
    message: str
    model_hash: str
    schema_version: int
    status: Literal["draft", "approved"]
    approval: Approval | None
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
    message: str = Field(min_length=1)
    base: str | None = Field(default=None, description="Base revision (default head)")
    move_head: bool | None = None


class ImportModel(BaseModel):
    model_config = ConfigDict(extra="forbid")
    model: dict[str, Any]
    message: str = Field(min_length=1)
    base: str | None = "head"
    move_head: bool | None = None


class ChangeResult(_M):
    revision: RevisionInfo
    changes: list[Change]
    impacted_nodes: dict[str, list[StaleReason]]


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
        default=None, description="How the verdict was obtained (D-015)"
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
        description="Start even if the pre-run estimate exceeds the memory budget",
    )


class EstimateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: str | None = None
    targets: list[str] | None = Field(default=None, description="Node names; default all")


class EstimateQuantity(_M):
    value: float
    unit: Literal["s", "B", "1"]
    provenance: str
    basis: str


class NodeEstimate(_M):
    source: str
    basis: str
    cpu_seconds: EstimateQuantity | None
    peak_memory_bytes: EstimateQuantity | None
    disk_bytes: EstimateQuantity | None
    parallel_efficiency: EstimateQuantity | None


class NodeEstimateEntry(_M):
    node: str
    state: str
    will_run: bool
    estimate: NodeEstimate | None
    reason: str = Field(description="Why there is no estimate ('no estimate available: …')")


class EstimateTotals(_M):
    nodes_to_run: int
    nodes_without_estimate: list[str]
    complete: bool
    cpu_seconds: EstimateQuantity | None
    disk_bytes: EstimateQuantity | None
    peak_memory_bound_bytes: EstimateQuantity | None
    known_peak_memory_bound_bytes: EstimateQuantity | None
    max_workers: int
    memory_budget_bytes: EstimateQuantity | None
    budget_status: Literal["no_budget", "within", "incomplete", "exceeds"]


class EstimateResponse(_M):
    revision: str
    nodes: list[NodeEstimateEntry]
    totals: EstimateTotals


class ExecutionSettingsOut(_M):
    max_workers: int
    memory_budget_bytes: int | None


class Hardware(_M):
    platform: str
    cpu_count: int | None
    cpu_count_source: str
    total_memory_bytes: int | None
    total_memory_source: str


class SettingsResponse(_M):
    execution: ExecutionSettingsOut
    hardware: Hardware


class ExecutionSettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    max_workers: int | None = Field(default=None, ge=1, le=256)
    memory_budget_bytes: int | None = Field(
        default=None, ge=64 * 1024**2, description="Peak-memory budget per run; null clears it"
    )


class SettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    execution: ExecutionSettingsUpdate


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


class AssistantMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: Literal["user", "assistant"]
    content: str


class AssistantRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    messages: list[AssistantMessage] = Field(min_length=1)
    project: str | None = None


class AssistantReply(_M):
    text: str
    provenance: Literal["ai_hypothesis"]
    tool_calls: list[dict[str, Any]]
    model: str | None


class AssistantStatus(_M):
    enabled: bool
    base_url: str | None
    model: str | None
    api_key_env: str | None
    api_key_present: bool
    tier: str
