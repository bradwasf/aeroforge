/**
 * Analysis run actions, shared by the graph view toolbar and the global shortcuts
 * (Mod+Shift+Enter, Mod+R, Mod+.), so they work whichever panel is shown (verify/web D12).
 *
 * The service enforces the execution limits (node CPU time, memory and timeout, and the memory
 * budget) while a run executes; a node over one fails with a typed error shown on the node. The UI
 * never sends `override_budget`.
 */
import { api } from '../api/client';
import { queryCache } from '../api/query';
import { app, log, patch } from './app';
import { activeRun } from './events';

async function start(project: string, revision: string | null, targets: string[] | null): Promise<void> {
  try {
    const run = await api.runAnalyses(project, { revision, targets });
    log('info', project, `run ${run.id.slice(0, 8)} started (${targets ? targets.join(', ') : 'all nodes'})`);
    queryCache.invalidate(`runs:${project}`);
  } catch (e) {
    log('error', project, `run failed to start: ${e instanceof Error ? e.message : String(e)}`);
  }
}

/** Run the given nodes (null: all) of the viewed revision. Shows the graph view. */
export function runNodes(targets: string[] | null): Promise<void> {
  const { project, revision } = app.get();
  if (!project) return Promise.resolve();
  patch({ center: 'graph', pane: 'workspace' });
  return start(project, revision, targets);
}

export async function cancelActive(): Promise<void> {
  const { project, live } = app.get();
  if (!project) return;
  const r = activeRun(live, project);
  if (!r) return;
  try {
    await api.cancelRun(r.runId);
    log('warn', project, `cancel requested for run ${r.runId.slice(0, 8)}`);
  } catch (e) {
    log('error', project, `cancel failed: ${e instanceof Error ? e.message : String(e)}`);
  }
}
