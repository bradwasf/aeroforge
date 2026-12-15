/**
 * API types — aliases of the schemas generated from schemas/openapi.json
 * (`npm run gen:api` → src/api/schema.gen.ts). Never hand-edit shapes here: regenerate, and let
 * the compiler show every place an API change affects.
 */
import type { components } from './schema.gen';

type S = components['schemas'];

export type ProvenanceClass = S['ResultQuantity']['provenance'];
export type InputProvenance = S['ModelResponse']['provenance'];

export type Health = S['Health'];
export type ProjectExample = NonNullable<S['CreateProject']['example']>;
export type ProjectSummary = S['ProjectSummary'];
export type ProjectDetail = S['ProjectDetail'];
export type RevisionInfo = S['RevisionInfo'];
export type ModelDoc = S['ModelResponse'];
export type ModelChange = S['Change'];
export type StaleReason = S['StaleReason'];
export type CommitResult = S['ChangeResult'];
export type Edit = S['Edit'];
export type ImpactPreview = S['ImpactResponse'];
export type GraphStatus = S['GraphStatus'];
export type GraphNodeStatus = S['NodeStatus'];
export type NodeStateName = GraphNodeStatus['state'];
export type SolverIdentity = S['SolverIdentity'];
export type Quantity = S['ResultQuantity'];
export type ResultEntry = S['ResultEntry'];
export type Results = S['ResultsResponse'];
export type ValidityFlag = S['ValidityFlag'];
export type RunInfo = S['RunInfo'];
export type ConstraintReport = S['ComplianceResponse'];
export type ConstraintEval = S['ConstraintOut'];
export type RequirementTrace = S['RequirementCompliance'];
export type Comparison = S['CompareResponse'];
export type OutputDelta = S['OutputDelta'];
export type ConstraintPair = S['ConstraintDelta'];
export type Template = S['TemplateInfo'];
export type NodeTypeInfo = S['NodeTypeInfo'];
export type SolverInfo = S['SolverOut'];
/** `result` of a completed report job (aeroforge.service.report.generate). */
export interface ReportJobResult {
  id: string;
  revision: string;
  compare_to: string | null;
  content_sha256: string;
  files: string[];
}
export type ReportSummary = S['ReportSummary'];
export type ExperimentSummary = S['ExperimentSummary'];
export type ExperimentDoc = S['ExperimentOut'];
export type ExperimentStatistics = S['ExperimentStatistics'];
export type OptimisationSummary = S['OptimisationSummary'];
export type OptimisationDoc = S['OptimisationOut'];
export type ProposeOptimumResult = S['ProposeOptimumOut'];
export type AssistantStatus = S['AssistantStatus'];
export type ProviderInfo = S['ProviderInfo'];
export type AssistantSettings = S['AssistantSettings'];
export type AssistantChatRequest = S['AssistantChat'];
export type SessionSummary = S['SessionSummary'];
export type UndoResult = S['UndoResult'];
export type ErrorBody = S['ErrorBody'];
export type SettingsResponse = S['SettingsResponse'];
export type SettingsUpdate = S['SettingsUpdate'];
