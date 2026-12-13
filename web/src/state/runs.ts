/**
 * Analysis run actions, shared by the graph view toolbar and the global shortcuts
 * (Mod+Shift+Enter, Mod+R, Mod+.), so they work whichever panel is shown (verify/web D12).
 *
 * Budget refusal (pre-run memory budget): `POST …/runs` answers 409 `over_budget` when the pre-run
 * estimate exceeds the memory budget. The refusal is kept here and shown in the graph view.
 * Overriding it is a human decision: the service accepts `override_budget` only from a human
 * session, and the UI sends it only from `overrideBudgetAndRun`, which the graph view calls
 * after an explicit confirmation. No command, shortcut or assistant path calls it.
 */
import { ApiError, api } from '../api/client';
import { queryCache } from '../api/query';
import type { EstimateTotals } from '../api/types';
import { createStore } from '../lib/store';
import { app, log, patch } from './app';
import { activeRun } from './events';

export interface BudgetRefusal {
  project: string;
  revision: string | null;
  targets: string[] | null;
  message: string;
  /** `error.details.estimate.totals` from the service, when present */
  totals: EstimateTotals | null;
}

export const runStore = createStore<{ refusal: BudgetRefusal | null }>({ refusal: null });

/** Extract the budget refusal from a service error, or null if it is another error. */
export function budgetRefusal(e: unknown, project: string, revision: string | null, targets: string[] | null): BudgetRefusal | null {
  if (!(e instanceof ApiError) || e.status !== 409 || e.code !== 'over_budget') return null;
  const details = (e.body as { error?: { details?: unknown } } | null)?.error?.details;
  const est = details && typeof details === 'object' ? (details as { estimate?: { totals?: EstimateTotals } }).estimate : undefined;
  return { project, revision, targets, message: e.message, totals: est?.totals ?? null };
}

async function start(project: string, revision: string | null, targets: string[] | null, overrideBudget: boolean): Promise<void> {
  try {
    const run = await api.runAnalyses(project, { revision, targets, override_budget: overrideBudget });
    runStore.set({ refusal: null });
    log(overrideBudget ? 'warn' : 'info', project, `run ${run.id.slice(0, 8)} started (${targets ? targets.join(', ') : 'all nodes'})${overrideBudget ? ' — memory budget overridden by a human' : ''}`);
    queryCache.invalidate(`runs:${project}`);
  } catch (e) {
    const refusal = budgetRefusal(e, project, revision, targets);
    if (refusal) {
      runStore.set({ refusal });
      patch({ center: 'graph', pane: 'workspace' });
      log('warn', project, `run refused: ${refusal.message}`);
      return;
    }
    log('error', project, `run failed to start: ${e instanceof Error ? e.message : String(e)}`);
  }
}

/** Run the given nodes (null: all) of the viewed revision. Shows the graph view. */
export function runNodes(targets: string[] | null): Promise<void> {
  const { project, revision } = app.get();
  if (!project) return Promise.resolve();
  patch({ center: 'graph', pane: 'workspace' });
  return start(project, revision, targets, false);
}

/**
 * Re-submit a refused run with `override_budget`. Call only from the graph view's explicit
 * human confirmation (see the module comment).
 */
export function overrideBudgetAndRun(r: BudgetRefusal): Promise<void> {
  return start(r.project, r.revision, r.targets, true);
}

export function dismissRefusal(): void {
  runStore.set({ refusal: null });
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
