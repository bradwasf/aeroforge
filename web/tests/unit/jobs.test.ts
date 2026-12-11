/**
 * Background job polling (reports are 202 jobs on the service): `pollJob` follows
 * GET /api/runs/{id} until the job leaves `running`, with a growing interval, and stops on abort.
 * fetch is scripted; the real openapi-fetch runtime is used.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const job = (state: string, extra: Record<string, unknown> = {}) => ({
  id: 'job1', kind: 'report', project: 'p', actor: 'h', params: {}, state, created: '', finished: null, progress: {}, result: null, error: null, ...extra,
});

// Node's Request needs an absolute URL; browsers resolve the client's relative /api paths.
class RelRequest extends Request {
  constructor(input: RequestInfo | URL, init?: RequestInit) {
    super(typeof input === 'string' ? new URL(input, 'http://127.0.0.1:47611') : input, init);
  }
}

let replies: object[] = [];
const urls: string[] = [];
beforeEach(() => {
  replies = [];
  urls.length = 0;
  vi.useFakeTimers();
  vi.stubGlobal('Request', RelRequest);
  vi.stubGlobal('fetch', async (req: Request) => {
    urls.push(new URL(req.url, 'http://x').pathname);
    const body = replies.shift() ?? job('running');
    return new Response(JSON.stringify(body), { status: 200, headers: { 'content-type': 'application/json' } });
  });
  vi.resetModules();
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe('pollJob', () => {
  it('polls until the job completes and reports progress meanwhile', async () => {
    const { pollJob } = await import('../../src/api/client');
    replies = [job('running', { progress: { stage: 'plots' } }), job('running'), job('completed', { result: { id: 'rep1' } })];
    const seen: unknown[] = [];
    const p = pollJob('job1', { onProgress: (j) => seen.push(j.progress.stage), minMs: 100, maxMs: 150 });
    await vi.advanceTimersByTimeAsync(100); // first wait: minMs
    await vi.advanceTimersByTimeAsync(150); // then doubled, capped at maxMs
    const final = await p;
    expect(final.state).toBe('completed');
    expect(final.result).toEqual({ id: 'rep1' });
    expect(seen).toEqual(['plots', undefined]);
    expect(urls).toEqual(['/api/runs/job1', '/api/runs/job1', '/api/runs/job1']);
  });

  it('returns failed and cancelled jobs as they are (the caller reports them)', async () => {
    const { pollJob } = await import('../../src/api/client');
    replies = [job('failed', { error: 'boom' })];
    expect((await pollJob('job1')).error).toBe('boom');
  });

  it('stops polling on abort', async () => {
    const { pollJob } = await import('../../src/api/client');
    const ctl = new AbortController();
    const p = pollJob('job1', { signal: ctl.signal, minMs: 1000 });
    const settled = expect(p).rejects.toMatchObject({ name: 'AbortError' });
    await vi.advanceTimersByTimeAsync(10);
    ctl.abort();
    await settled;
    const n = urls.length;
    await vi.advanceTimersByTimeAsync(10_000);
    expect(urls.length).toBe(n);
  });
});
