/**
 * Report generation as a background job (service: `POST …/reports` → 202 + job of kind
 * `report`). The job is polled through `GET /api/runs/{id}` until it completes; state lives in
 * this module so generation continues, and stays visible, while the Report tab is not shown.
 */
import { ApiError, api, pollJob } from '../api/client';
import { queryCache } from '../api/query';
import type { ReportJobResult, RunInfo } from '../api/types';
import { createStore } from '../lib/store';
import { log } from './app';

export interface ReportJobState {
  project: string | null;
  job: RunInfo | null;
  /** completed report summary (job.result) */
  done: ReportJobResult | null;
  error: unknown;
}

export const reportStore = createStore<ReportJobState>({ project: null, job: null, done: null, error: null });

let abort: AbortController | null = null;

export function reportBusy(s: ReportJobState, project: string | null): boolean {
  return s.project === project && s.job?.state === 'running';
}

export async function generateReport(project: string, revision: string | null, compareTo: string | null): Promise<void> {
  if (reportBusy(reportStore.get(), project)) return;
  abort?.abort();
  const ctl = new AbortController();
  abort = ctl;
  reportStore.set({ project, job: null, done: null, error: null });
  try {
    const job = await api.generateReport(project, { revision, compare_to: compareTo });
    reportStore.set((s) => ({ ...s, job }));
    const final = await pollJob(job.id, { signal: ctl.signal, onProgress: (j) => reportStore.set((s) => ({ ...s, job: j })) });
    reportStore.set((s) => ({ ...s, job: final }));
    if (final.state === 'completed') {
      const r = final.result as ReportJobResult | null;
      reportStore.set((s) => ({ ...s, done: r }));
      log('info', project, `report ${r?.id ?? final.id} generated`);
    } else if (final.state === 'cancelled') {
      log('warn', project, `report job ${final.id.slice(0, 8)} cancelled`);
    } else {
      const msg = final.error ?? 'report generation failed';
      reportStore.set((s) => ({ ...s, error: new ApiError(500, msg, null) }));
      log('error', project, `report failed: ${msg}`);
    }
    await queryCache.invalidate(`reports:${project}`);
  } catch (e) {
    if (e instanceof DOMException && e.name === 'AbortError') return;
    reportStore.set((s) => ({ ...s, error: e }));
  } finally {
    if (abort === ctl) abort = null;
  }
}

export async function cancelReport(): Promise<void> {
  const { job, project } = reportStore.get();
  if (!job || job.state !== 'running') return;
  try {
    await api.cancelRun(job.id);
    if (project) log('warn', project, `cancel requested for report job ${job.id.slice(0, 8)}`);
  } catch (e) {
    reportStore.set((s) => ({ ...s, error: e }));
  }
}
