/**
 * Study runs (experiments and optimisations) as background jobs: `POST …/runs` answers 202 with
 * a job, which is polled through `GET /api/runs/{id}` until it leaves `running`. State lives in
 * this module, keyed by study, so a run keeps being followed while the Studies tab is hidden,
 * and a run started elsewhere (another window, an agent) is followed once the panel sees it.
 *
 * The UI never sends `override_budget`: the service enforces the execution limits.
 */
import { api, pollJob } from '../api/client';
import { queryCache } from '../api/query';
import type { RunInfo } from '../api/types';
import { createStore } from '../lib/store';
import { studiesKey, type StudyKind } from '../lib/studies';
import { log } from './app';

export interface StudyJobState {
  /** The latest known state of the study's last job (null while the run request is pending). */
  job: RunInfo | null;
  starting: boolean;
  error: unknown;
}

export const studyJobs = createStore<Record<string, StudyJobState>>({});

export const studyJobKey = (kind: StudyKind, project: string, id: string) => `${kind}:${project}:${id}`;

const polling = new Set<string>();

function put(key: string, next: Partial<StudyJobState>): void {
  studyJobs.set((s) => ({ ...s, [key]: { job: null, starting: false, error: null, ...s[key], ...next } }));
}

export function studyBusy(s: StudyJobState | undefined): boolean {
  return !!s && (s.starting || s.job?.state === 'running');
}

/** Follow a study job until it ends, then refetch the study (its results are written at the end). */
export async function followStudyJob(kind: StudyKind, project: string, id: string, job: RunInfo): Promise<void> {
  const key = studyJobKey(kind, project, id);
  if (polling.has(job.id)) return;
  polling.add(job.id);
  put(key, { job, starting: false, error: null });
  try {
    const final = await pollJob(job.id, { onProgress: (j) => put(key, { job: j }) });
    put(key, { job: final });
    if (final.state === 'completed') log('info', project, `${kind} ${id} run ${final.id.slice(0, 8)} completed`);
    else if (final.state === 'cancelled') log('warn', project, `${kind} ${id} run ${final.id.slice(0, 8)} cancelled`);
    else log('error', project, `${kind} ${id} run failed: ${final.error ?? 'unknown error'}`);
  } catch (e) {
    put(key, { error: e });
  } finally {
    polling.delete(job.id);
    await Promise.all([queryCache.invalidate(studiesKey(kind, project)), queryCache.invalidate(`runs:${project}`)]);
  }
}

export async function runStudy(kind: StudyKind, project: string, id: string): Promise<void> {
  const key = studyJobKey(kind, project, id);
  if (studyBusy(studyJobs.get()[key])) return;
  put(key, { job: null, starting: true, error: null });
  let job: RunInfo;
  try {
    job = kind === 'experiment' ? await api.runExperiment(project, id) : await api.runOptimisation(project, id);
  } catch (e) {
    put(key, { starting: false, error: e });
    log('error', project, `${kind} ${id} failed to start: ${e instanceof Error ? e.message : String(e)}`);
    return;
  }
  log('info', project, `${kind} ${id} run ${job.id.slice(0, 8)} started`);
  void queryCache.invalidate(`runs:${project}`);
  await followStudyJob(kind, project, id, job);
}

export async function cancelStudy(kind: StudyKind, project: string, id: string): Promise<void> {
  const key = studyJobKey(kind, project, id);
  const job = studyJobs.get()[key]?.job;
  if (!job || job.state !== 'running') return;
  try {
    await api.cancelRun(job.id);
    log('warn', project, `cancel requested for ${kind} ${id} run ${job.id.slice(0, 8)}`);
  } catch (e) {
    put(key, { error: e });
  }
}
