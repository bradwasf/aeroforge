/**
 * Studies panel (issue #110): pure helpers (lib/studies.ts), event invalidations, the typed API
 * calls of the experiment and optimisation routes, and the study job follower
 * (state/studies.ts). fetch is scripted; the real openapi-fetch runtime is used.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { RunInfo } from '../../src/api/types';
import {
  caseStatusCounts,
  intervalText,
  jobProgress,
  kktEntries,
  parseConfidence,
  parseDefinition,
  parseQuantileLevels,
  runningJobOf,
  studiesKey,
  valueText,
} from '../../src/lib/studies';
import { invalidationsFor, type ServerEvent } from '../../src/state/events';

const job = (extra: Partial<RunInfo> = {}): RunInfo => ({
  id: 'job1', kind: 'experiment', project: 'p', actor: 'h', params: {}, state: 'running', created: '2026-12-14T10:00:00Z',
  finished: null, progress: {}, result: null, error: null, ...extra,
});

describe('jobProgress', () => {
  it('reads cases for experiments and evaluations for optimisations', () => {
    expect(jobProgress(job({ progress: { done: 3, total: 20 } }))).toEqual({ done: 3, total: 20, unit: 'cases' });
    expect(jobProgress(job({ kind: 'optimisation', progress: { evaluations: 7, max: 1000 } }))).toEqual({ done: 7, total: 1000, unit: 'evaluations' });
  });
  it('reports nothing before the job has reported progress', () => {
    expect(jobProgress(job())).toBeNull();
    expect(jobProgress(job({ kind: 'optimisation', progress: { done: 3 } }))).toBeNull();
  });
});

describe('runningJobOf', () => {
  it('finds the newest running job of this study only', () => {
    const runs = [
      job({ id: 'a', params: { experiment: 'e1' }, created: '2026-12-14T10:00:00Z' }),
      job({ id: 'b', params: { experiment: 'e1' }, created: '2026-12-14T11:00:00Z' }),
      job({ id: 'c', params: { experiment: 'e1' }, state: 'completed', created: '2026-12-14T12:00:00Z' }),
      job({ id: 'd', params: { experiment: 'e2' }, created: '2026-12-14T13:00:00Z' }),
      job({ id: 'e', kind: 'optimisation', params: { optimisation: 'e1' }, created: '2026-12-14T14:00:00Z' }),
      job({ id: 'f', kind: 'analysis', params: { targets: null }, created: '2026-12-14T15:00:00Z' }),
    ];
    expect(runningJobOf(runs, 'experiment', 'e1')?.id).toBe('b');
    expect(runningJobOf(runs, 'optimisation', 'e1')?.id).toBe('e');
    expect(runningJobOf(runs, 'experiment', 'nope')).toBeNull();
    expect(runningJobOf(undefined, 'experiment', 'e1')).toBeNull();
  });
});

describe('parsing user input', () => {
  it('quantile levels: separators, range and count', () => {
    expect(parseQuantileLevels('0.05, 0.5 0.95')).toEqual({ levels: [0.05, 0.5, 0.95] });
    expect(parseQuantileLevels('')).toHaveProperty('error');
    expect(parseQuantileLevels('0.5, 1')).toHaveProperty('error');
    expect(parseQuantileLevels('0')).toHaveProperty('error');
    expect(parseQuantileLevels('half')).toHaveProperty('error');
    expect(parseQuantileLevels(Array(51).fill('0.5').join(','))).toHaveProperty('error');
  });
  it('confidence in (0, 1)', () => {
    expect(parseConfidence(' 0.9 ')).toEqual({ value: 0.9 });
    for (const t of ['', '1', '0', '-0.5', 'x']) expect(parseConfidence(t)).toHaveProperty('error');
  });
  it('definition: JSON object only', () => {
    expect(parseDefinition('{"name": "x"}')).toEqual({ definition: { name: 'x' } });
    expect(parseDefinition('{name: x}')).toHaveProperty('error');
    expect(parseDefinition('[1]')).toHaveProperty('error');
    expect(parseDefinition('null')).toHaveProperty('error');
  });
});

describe('intervalText', () => {
  const f = (v: number) => String(v);
  it('two-sided, one-sided (the service names the unbounded side) and none', () => {
    expect(intervalText({ lower: 1, upper: 2 }, f)).toBe('[1, 2]');
    expect(intervalText({ lower: null, upper: 2, unbounded: 'lower' }, f)).toBe('(−∞, 2]');
    expect(intervalText({ lower: 1, upper: null, unbounded: 'upper' }, f)).toBe('[1, +∞)');
    expect(intervalText({ lower: null, upper: null, reason: 'no interval: lhs points are not independent' }, f)).toBeNull();
    expect(intervalText(null, f)).toBeNull();
  });
});

describe('caseStatusCounts', () => {
  it('counts rows by status, cancelled ones included', () => {
    expect(caseStatusCounts([{ status: 'ok' }, { status: 'ok' }, { status: 'invalid' }, { status: 'cancelled' }, {}])).toEqual([
      ['cancelled', 1],
      ['invalid', 1],
      ['ok', 2],
      ['unknown', 1],
    ]);
  });
});

describe('kktEntries', () => {
  it('lists every field as returned: verdict first, unknown fields and statuses kept verbatim', () => {
    const kkt = {
      method: 'first-order KKT …',
      relative_residual: 2.5e-9,
      status: 'a_status_this_client_does_not_know',
      a_new_field: 'kept',
      feasible: true,
      active_constraints: ['loading.wing_loading'],
      bound_multipliers: { '/geometry/x': { bound: 'lower', multiplier: 0.25 } },
      tolerance: 1e-4,
    };
    const e = kktEntries(kkt);
    expect(e.map(([k]) => k)).toEqual(['status', 'feasible', 'relative_residual', 'tolerance', 'active_constraints', 'bound_multipliers', 'method', 'a_new_field']);
    expect(Object.fromEntries(e)).toMatchObject({
      status: 'a_status_this_client_does_not_know',
      a_new_field: 'kept',
      feasible: 'yes',
      relative_residual: '2.5e−09',
      active_constraints: 'loading.wing_loading',
      bound_multipliers: '/geometry/x: {bound: lower; multiplier: 0.25}',
    });
  });
  it('a check that did not run shows its reason', () => {
    expect(kktEntries({ status: 'not_checked', reason: 'run stopped: cancelled' })).toEqual([
      ['status', 'not_checked'],
      ['reason', 'run stopped: cancelled'],
    ]);
    expect(kktEntries(null)).toEqual([]);
  });
  it('valueText never hides a missing value', () => {
    expect(valueText(null)).toBe('—');
    expect(valueText([])).toBe('(none)');
    expect(valueText({})).toBe('(none)');
  });
});

describe('event invalidations of study jobs', () => {
  let seq = 0;
  const ev = (type: string): ServerEvent => ({ seq: ++seq, ts: '', type, project: 'p', run_id: 'j', data: {} });
  it('lifecycle events refetch the studies and the job list; progress events do not', () => {
    for (const k of ['started', 'completed', 'failed', 'cancelled']) {
      expect(invalidationsFor(ev(`experiment.${k}`))).toEqual([studiesKey('experiment', 'p'), 'runs:p']);
      expect(invalidationsFor(ev(`optimisation.${k}`))).toEqual([studiesKey('optimisation', 'p'), 'runs:p']);
    }
    expect(invalidationsFor(ev('experiment.case'))).toEqual([]);
    expect(invalidationsFor(ev('optimisation.evaluation'))).toEqual([]);
  });
});

// --- HTTP: requests the panel sends --------------------------------------------------------------

// Node's Request needs an absolute URL; browsers resolve the client's relative /api paths.
class RelRequest extends Request {
  constructor(input: RequestInfo | URL, init?: RequestInit) {
    super(typeof input === 'string' ? new URL(input, 'http://127.0.0.1:47611') : input, init);
  }
}

let replies: { status?: number; body: unknown }[] = [];
const sent: { method: string; url: string; body: string }[] = [];
beforeEach(() => {
  replies = [];
  sent.length = 0;
  vi.stubGlobal('Request', RelRequest);
  vi.stubGlobal('fetch', async (req: Request) => {
    const u = new URL(req.url, 'http://x');
    sent.push({ method: req.method, url: u.pathname + u.search, body: req.method === 'GET' ? '' : await req.text() });
    const r = replies.shift() ?? { body: job() };
    return new Response(JSON.stringify(r.body), { status: r.status ?? 200, headers: { 'content-type': 'application/json' } });
  });
  vi.resetModules();
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe('study API calls', () => {
  it('statistics: confidence and repeated quantile parameters', async () => {
    const { api } = await import('../../src/api/client');
    replies = [{ body: { experiment: 'e1', outputs: {} } }, { body: { experiment: 'e1', outputs: {} } }];
    await api.experimentStatistics('p 1', 'e1', { confidence: 0.9, quantiles: [0.25, 0.75] });
    await api.experimentStatistics('p 1', 'e1');
    expect(sent.map((s) => s.url)).toEqual(['/api/projects/p%201/experiments/e1/statistics?confidence=0.9&quantiles=0.25&quantiles=0.75', '/api/projects/p%201/experiments/e1/statistics']);
  });

  it('runs are started without override_budget (the service enforces the limits)', async () => {
    const { api } = await import('../../src/api/client');
    replies = [{ status: 202, body: job() }, { status: 202, body: job({ kind: 'optimisation' }) }];
    await api.runExperiment('p', 'e1');
    await api.runOptimisation('p', 'o1');
    expect(sent.map((s) => [s.method, s.url])).toEqual([
      ['POST', '/api/projects/p/experiments/e1/runs'],
      ['POST', '/api/projects/p/optimisations/o1/runs'],
    ]);
  });

  it('definitions are sent as written; validation errors keep their locations', async () => {
    const { api, ApiError } = await import('../../src/api/client');
    const def = { name: 'x', mode: 'random', samples: 10, parameters: [], outputs: ['a.b'] };
    replies = [{ status: 422, body: { error: { code: 'invalid_request', message: 'invalid experiment definition', details: [{ loc: ['parameters'], msg: 'too short' }] } } }];
    const err = await api.defineExperiment('p', def).catch((e: unknown) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect((err as InstanceType<typeof ApiError>).details).toEqual([{ loc: 'parameters', msg: 'too short' }]);
    expect(sent[0]).toMatchObject({ method: 'POST', url: '/api/projects/p/experiments' });
    expect(JSON.parse(sent[0]!.body)).toEqual(def);
  });

  it('propose: optional message, the service default otherwise', async () => {
    const { api } = await import('../../src/api/client');
    const out = { optimisation: 'o1', revision: { id: 'r', status: 'draft' }, changes: [], impacted_nodes: {} };
    replies = [{ status: 201, body: out }, { status: 201, body: out }];
    await api.proposeOptimum('p', 'o1', 'review this');
    await api.proposeOptimum('p', 'o1', null);
    expect(sent.map((s) => [s.url, JSON.parse(s.body)])).toEqual([
      ['/api/projects/p/optimisations/o1/draft', { message: 'review this' }],
      ['/api/projects/p/optimisations/o1/draft', {}],
    ]);
  });
});

describe('study job follower', () => {
  it('starts a run, follows its progress until it ends, then refetches the study', async () => {
    vi.useFakeTimers();
    const { runStudy, studyJobs, studyJobKey } = await import('../../src/state/studies');
    const { queryCache } = await import('../../src/api/query');
    const inv = vi.spyOn(queryCache, 'invalidate');
    const k = studyJobKey('optimisation', 'p', 'o1');
    const opt = (state: RunInfo['state'], evaluations: number) => ({ body: job({ kind: 'optimisation', state, progress: { evaluations, max: 50 } }) });
    replies = [{ status: 202, ...opt('running', 0) }, opt('running', 4), opt('completed', 9)];
    const done = runStudy('optimisation', 'p', 'o1');
    await vi.advanceTimersByTimeAsync(0);
    expect(studyJobs.get()[k]?.job?.progress).toEqual({ evaluations: 4, max: 50 });
    await vi.advanceTimersByTimeAsync(300);
    await done;
    expect(studyJobs.get()[k]?.job?.state).toBe('completed');
    expect(sent.map((s) => s.url)).toEqual(['/api/projects/p/optimisations/o1/runs', '/api/runs/job1', '/api/runs/job1']);
    expect(inv.mock.calls.map((c) => c[0])).toEqual(expect.arrayContaining(['optimisations:p', 'runs:p']));
  });

  it('a refused start is shown, and cancel asks the service to stop the running job', async () => {
    vi.useFakeTimers();
    const { cancelStudy, runStudy, studyJobs, studyJobKey } = await import('../../src/state/studies');
    replies = [{ status: 409, body: { error: { code: 'quota_exceeded', message: 'too many cases', details: null } } }];
    await runStudy('experiment', 'p', 'e1');
    expect((studyJobs.get()[studyJobKey('experiment', 'p', 'e1')]?.error as Error).message).toBe('too many cases');

    replies = [{ status: 202, body: job({ params: { experiment: 'e2' } }) }];
    const p = runStudy('experiment', 'p', 'e2');
    await vi.advanceTimersByTimeAsync(0);
    replies = [{ body: job({ state: 'running' }) }];
    await cancelStudy('experiment', 'p', 'e2');
    expect(sent.at(-1)).toMatchObject({ method: 'POST', url: '/api/runs/job1/cancel' });
    replies = [{ body: job({ state: 'cancelled' }) }];
    await vi.advanceTimersByTimeAsync(2000);
    await p;
    expect(studyJobs.get()[studyJobKey('experiment', 'p', 'e2')]?.job?.state).toBe('cancelled');
  });
});
