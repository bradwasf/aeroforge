/**
 * Study runs (experiments and optimisations) as background jobs: `POST …/runs` answers 202 with
 * a job, which is polled through `GET /api/runs/{id}` until it leaves `running`. State lives in
 * this module, so a run keeps being followed while the Studies tab is hidden, and a run started
 * elsewhere (another window, an agent) is followed once the panel sees it.
 *
 * Jobs are kept by job id, each with the study it belongs to: two runs of one study (one from
 * here, one from elsewhere) are both shown, and each is cancelled on its own. A job already
 * known to have finished is never followed again, whatever a stale job list says. A poll that
 * fails (a network blip) is retried; if the job cannot be read any more, it is marked lost
 * instead of being left "running".
 *
 * The UI never sends `override_budget`: the service enforces the execution limits.
 */
import { ApiError, api, pollJob } from '../api/client';
import { queryCache } from '../api/query';
import type { RunInfo } from '../api/types';
import { createStore } from '../lib/store';
import { studiesKey, type StudyKind } from '../lib/studies';
import { log } from './app';

export interface TrackedJob {
  /** `studyJobKey` of the study the job runs */
  study: string;
  /** latest state read from the service */
  job: RunInfo;
  /** the job could not be read any more (its last known state is `job.state`) */
  lost: unknown;
}

export interface StudyJobsState {
  /** job id → tracked job */
  jobs: Record<string, TrackedJob>;
  /** study key → a run request is pending */
  starting: Record<string, boolean>;
  /** study key → why the last run request was refused */
  startError: Record<string, unknown>;
}

export const studyJobs = createStore<StudyJobsState>({ jobs: {}, starting: {}, startError: {} });

export const studyJobKey = (kind: StudyKind, project: string, id: string) => `${kind}:${project}:${id}`;

/** Retries of a failed poll before the job is marked lost (delays double from `RETRY_MS`). */
export const POLL_RETRIES = 4;
export const RETRY_MS = 1000;

const polling = new Set<string>();

/** Jobs of one study, oldest first. */
export function jobsOfStudy(s: StudyJobsState, key: string): TrackedJob[] {
  return Object.values(s.jobs)
    .filter((t) => t.study === key)
    .sort((a, b) => a.job.created.localeCompare(b.job.created) || a.job.id.localeCompare(b.job.id));
}

/** Jobs of the study that are running as far as this client knows (lost ones are not). */
export function activeJobs(s: StudyJobsState, key: string): TrackedJob[] {
  return jobsOfStudy(s, key).filter((t) => t.job.state === 'running' && !t.lost);
}

/** A run request is pending or a job of the study is running. */
export function studyBusy(s: StudyJobsState, key: string): boolean {
  return !!s.starting[key] || activeJobs(s, key).length > 0;
}

function putJob(key: string, job: RunInfo, lost: unknown = null): void {
  studyJobs.set((s) => ({ ...s, jobs: { ...s.jobs, [job.id]: { study: key, job, lost } } }));
}

function setStarting(key: string, starting: boolean, error: unknown = null): void {
  studyJobs.set((s) => ({ ...s, starting: { ...s.starting, [key]: starting }, startError: { ...s.startError, [key]: error } }));
}

const sleep = (ms: number) => new Promise<void>((r) => setTimeout(r, ms));

/** Follow a study job until it ends, then refetch the study (its results are written at the end). */
export async function followStudyJob(kind: StudyKind, project: string, id: string, job: RunInfo): Promise<void> {
  const key = studyJobKey(kind, project, id);
  const known = studyJobs.get().jobs[job.id];
  // already followed, or already known to have finished (a stale job list must not revive it)
  if (polling.has(job.id) || (known && known.job.state !== 'running')) return;
  polling.add(job.id);
  putJob(key, known && known.job.state === 'running' && !known.lost ? known.job : job);
  try {
    let final: RunInfo | null = null;
    for (let attempt = 0; final === null; attempt++) {
      try {
        final = await pollJob(job.id, { onProgress: (j) => putJob(key, j) });
      } catch (e) {
        // the job is gone (e.g. the service restarted), or the service stays unreachable
        const gone = e instanceof ApiError && e.status === 404;
        if (gone || attempt >= POLL_RETRIES) {
          putJob(key, studyJobs.get().jobs[job.id]?.job ?? job, e);
          log('error', project, `${kind} ${id} run ${job.id.slice(0, 8)}: state unknown (${e instanceof Error ? e.message : String(e)})`);
          return;
        }
        await sleep(RETRY_MS * 2 ** attempt);
      }
    }
    putJob(key, final);
    if (final.state === 'completed') log('info', project, `${kind} ${id} run ${final.id.slice(0, 8)} completed`);
    else if (final.state === 'cancelled') log('warn', project, `${kind} ${id} run ${final.id.slice(0, 8)} cancelled`);
    else log('error', project, `${kind} ${id} run failed: ${final.error ?? 'unknown error'}`);
  } finally {
    polling.delete(job.id);
    await Promise.all([queryCache.invalidate(studiesKey(kind, project)), queryCache.invalidate(`runs:${project}`)]);
  }
}

export async function runStudy(kind: StudyKind, project: string, id: string): Promise<void> {
  const key = studyJobKey(kind, project, id);
  if (studyBusy(studyJobs.get(), key)) return;
  setStarting(key, true);
  let job: RunInfo;
  try {
    job = kind === 'experiment' ? await api.runExperiment(project, id) : await api.runOptimisation(project, id);
  } catch (e) {
    setStarting(key, false, e);
    log('error', project, `${kind} ${id} failed to start: ${e instanceof Error ? e.message : String(e)}`);
    return;
  }
  putJob(key, job);
  setStarting(key, false);
  log('info', project, `${kind} ${id} run ${job.id.slice(0, 8)} started`);
  void queryCache.invalidate(`runs:${project}`);
  await followStudyJob(kind, project, id, job);
}

/** Ask the service to stop one job (the one the panel shows the button for). */
export async function cancelStudyJob(project: string, jobId: string): Promise<void> {
  const t = studyJobs.get().jobs[jobId];
  if (!t || t.job.state !== 'running') return;
  try {
    await api.cancelRun(jobId);
    log('warn', project, `cancel requested for run ${jobId.slice(0, 8)}`);
  } catch (e) {
    studyJobs.set((s) => ({ ...s, startError: { ...s.startError, [t.study]: e } }));
  }
}
