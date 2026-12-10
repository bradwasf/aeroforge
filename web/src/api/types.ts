/**
 * Response shapes of the AeroForge service (python/aeroforge/service/service.py).
 *
 * Request paths, parameters and bodies are typed by the generated OpenAPI client
 * (src/api/schema.gen.ts). Several service responses are free-form JSON objects in the OpenAPI
 * document, so their shapes are written down here, field-for-field from the service code; the
 * client validates the few fields the UI depends on at runtime (see `client.ts`) rather than
 * trusting a cast.
 */

export type ProvenanceClass =
  | 'ai_hypothesis'
  | 'analytical'
  | 'solver_output'
  | 'experimental_data'
  | 'validated'
  | 'human_approved';

/** Model-input provenance adds `unreviewed` (a human draft not yet approved). */
export type InputProvenance = ProvenanceClass | 'unreviewed';

export interface Health {
  status: string;
  version: string;
  home: string;
  node_types: number;
  templates: number;
  solvers: number;
  plugin_problems: string[];
  [k: string]: unknown;
}

export interface ProjectSummary {
  id: string;
  name?: string;
  created?: string;
  head?: string | null;
  head_status?: string | null;
  revision_count?: number;
  error?: string;
  graph?: { template: string | null; base_seed: number; nodes: number; unavailable: string[] };
}

export interface Approval {
  approved_by: string;
  [k: string]: unknown;
}

export interface RevisionInfo {
  id: string;
  parent: string | null;
  timestamp: string;
  author: string;
  author_kind: 'human' | 'ai_agent';
  message: string;
  model_hash: string;
  schema_version: number;
  status: 'draft' | 'approved';
  approval: Approval | null;
  is_head: boolean;
}

export interface ModelDoc {
  revision: RevisionInfo;
  path: string;
  model: Record<string, unknown>;
  /** JSON pointer → SI unit symbol, for every numeric leaf. */
  units: Record<string, string>;
  provenance: InputProvenance;
  unit_system: string;
}

export interface ModelChange {
  path: string;
  kind: string;
  old: unknown;
  new: unknown;
  unit: string | null;
}

export interface StaleReason {
  kind: 'never_run' | 'model_changed' | 'upstream_changed' | 'node_version' | 'settings' | 'solver' | 'seed' | 'other';
  detail: string;
  paths: string[];
}

export interface CommitResult {
  revision: RevisionInfo;
  changes: ModelChange[];
  impacted_nodes: Record<string, StaleReason[]>;
}

export type NodeStateName = 'fresh' | 'stale' | 'failed' | 'unavailable' | 'blocked';

export interface SolverIdentity {
  id: string;
  version: string;
  [k: string]: unknown;
}

export interface GraphNodeStatus {
  node: string;
  node_type: string;
  node_version: string | null;
  state: NodeStateName;
  key: string | null;
  reasons: StaleReason[];
  detail: string;
  needs: Record<string, string>;
  solver_capability: string | null;
  preferred_solver: string | null;
  provenance: ProvenanceClass | null;
  fidelity: string | null;
  error: unknown;
  solver: SolverIdentity | null;
}

export interface GraphStatus {
  revision: string;
  nodes: GraphNodeStatus[];
  edges: { from: string; to: string; role: string }[];
  counts: Partial<Record<NodeStateName, number>>;
  order: string[];
}

/** Error bars of one output (DECISIONS D-015); magnitudes are absolute, in the SI unit. */
export interface ErrorBars {
  numerical_error?: number | null;
  numerical_error_method?: string;
  model_uncertainty?: number | null;
  model_uncertainty_source?: string;
  total_uncertainty?: number | null;
  uncertainty_status?: 'unquantified' | 'partial' | 'quantified';
  validity?: 'validated' | 'unvalidated';
  validity_basis?: string;
}

export interface Quantity extends ErrorBars {
  path: string;
  value: number | number[];
  unit: string;
  provenance: ProvenanceClass;
}

export interface ValidityCheck {
  [k: string]: unknown;
}

export interface ResultEntry {
  node: string;
  node_type: string;
  state: NodeStateName;
  key: string | null;
  detail: string;
  reasons: StaleReason[];
  error: unknown;
  quantities: Quantity[];
  outputs: Record<string, unknown> | null;
  node_version?: string;
  provenance?: ProvenanceClass;
  fidelity?: string;
  solver?: SolverIdentity | null;
  input_hash?: string;
  seed?: number | null;
  warnings?: string[];
  validity?: ValidityCheck[];
  units?: Record<string, string>;
  started_at?: string;
  wall_time_s?: { value: number; unit: 's' };
}

export interface Results {
  revision: string;
  results: ResultEntry[];
}

export interface RunInfo {
  id: string;
  kind: string;
  project: string;
  actor: string;
  params: Record<string, unknown>;
  state: 'running' | 'completed' | 'failed' | 'cancelled';
  created: string;
  finished: string | null;
  progress: { done?: number; total?: number; [k: string]: unknown };
  result: Record<string, unknown> | null;
  error: string | null;
}

export interface QuantityValue {
  value: number;
  unit: string;
  provenance?: string[] | string;
}

export interface ConstraintInput {
  name: string;
  node: string;
  output: string;
  state?: string;
  key?: string;
  provenance?: ProvenanceClass;
  solver?: SolverIdentity | null;
  value?: number;
  unit?: string;
}

export interface ConstraintEval {
  id: string;
  expression: string;
  comparator: string;
  bound: { value: number; unit: string };
  description?: string;
  requirements: string[];
  inputs: ConstraintInput[];
  status: 'pass' | 'fail' | 'unknown' | 'error';
  reason?: string;
  value: QuantityValue | null;
  margin: QuantityValue | null;
}

export interface RequirementTrace {
  id: string;
  kind: string;
  title: string;
  comparator?: string | null;
  target?: unknown;
  status: 'verified' | 'violated' | 'unverified' | 'no_constraint';
  constraints: string[];
}

export interface ConstraintReport {
  revision: string;
  constraints: ConstraintEval[];
  requirements: RequirementTrace[];
  counts: Record<string, number>;
}

export interface OutputDelta {
  path: string;
  unit: string | null;
  a: number | number[] | null;
  b: number | number[] | null;
  provenance_a: ProvenanceClass | null;
  provenance_b: ProvenanceClass | null;
  delta?: number | number[] | null;
  rel_delta?: number | null;
  max_abs_delta?: number;
  note?: string;
}

export interface Comparison {
  a: RevisionInfo;
  b: RevisionInfo;
  changes: ModelChange[];
  invalidated: Record<string, StaleReason[]>;
  result_deltas: { node: string; state_a: string; state_b: string; same_key: boolean; outputs: OutputDelta[] }[];
  constraints: ConstraintPair[];
}

export interface ConstraintPair {
  id: string;
  status_a: string | null;
  status_b: string | null;
  margin_a: number | null;
  margin_b: number | null;
  unit: string | null;
  margin_delta?: number;
}

export interface Template {
  name: string;
  description: string;
  vehicle_classes: string[];
}

export interface SolverInfo {
  id: string;
  name: string;
  available: boolean;
  version: string | null;
  reason: string | null;
  capabilities: string[];
  manifest: Record<string, unknown>;
}

export interface ReportInfo {
  id: string;
  files?: string[];
  [k: string]: unknown;
}

export interface Edit {
  op: 'replace' | 'add' | 'remove';
  path: string;
  value?: unknown;
}

export interface ImpactPreview {
  base: string;
  changes: ModelChange[];
  invalidated: Record<string, StaleReason[]>;
  unaffected: string[];
  unavailable: Record<string, string>;
}
