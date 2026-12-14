/** Query hooks: one cache key per server resource (see query.ts for key conventions). */
import { useApp } from '../state/app';
import { api } from './client';
import { useQuery } from './query';

const r = (rev: string | null) => rev ?? 'head';

export const useHealth = () => useQuery('health', api.health);
export const useProjects = () => useQuery('projects', api.listProjects);
export const useProject = (p: string | null) => useQuery(p ? `project:${p}` : null, () => api.openProject(p as string));
export const useRevisions = (p: string | null) => useQuery(p ? `revisions:${p}` : null, () => api.listRevisions(p as string));
export const useModel = (p: string | null, rev: string | null) =>
  useQuery(p ? `model:${p}:${r(rev)}` : null, () => api.getModel(p as string, rev));
export const useStatus = (p: string | null, rev: string | null) =>
  useQuery(p ? `status:${p}:${r(rev)}` : null, () => api.graphStatus(p as string, rev));
export const useResults = (p: string | null, rev: string | null) =>
  useQuery(p ? `results:${p}:${r(rev)}` : null, () => api.getResults(p as string, rev));
export const useConstraints = (p: string | null, rev: string | null) =>
  useQuery(p ? `constraints:${p}:${r(rev)}` : null, () => api.checkConstraints(p as string, rev));
export const useRuns = (p: string | null) => useQuery(p ? `runs:${p}` : null, () => api.listRuns(p as string));
export const useReports = (p: string | null) => useQuery(p ? `reports:${p}` : null, () => api.listReports(p as string));
export const useExperiments = (p: string | null) => useQuery(p ? `experiments:${p}` : null, () => api.listExperiments(p as string));
export const useExperiment = (p: string | null, id: string | null) =>
  useQuery(p && id ? `experiments:${p}:${id}` : null, () => api.getExperiment(p as string, id as string));
export const useOptimisations = (p: string | null) => useQuery(p ? `optimisations:${p}` : null, () => api.listOptimisations(p as string));
export const useOptimisation = (p: string | null, id: string | null) =>
  useQuery(p && id ? `optimisations:${p}:${id}` : null, () => api.getOptimisation(p as string, id as string));
export const useTemplates = () => useQuery('templates', api.listTemplates);
export const useSolvers = () => useQuery('solvers', api.listSolvers);
/** Every setting (`GET /api/settings`); invalidated by `settings.updated` events. */
export const useSettings = () => useQuery('settings', api.getSettings);

/** Current project + revision selection. */
export function useCurrent(): { project: string | null; revision: string | null } {
  const project = useApp((s) => s.project);
  const revision = useApp((s) => s.revision);
  return { project, revision };
}
