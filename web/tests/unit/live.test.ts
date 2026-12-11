/**
 * Regression tests for the WebSocket event client (src/api/live.ts): socket lifecycle under
 * StrictMode-style start/stop (verify/web D8) and server-restart detection (verify/web D2).
 * A scripted WebSocket stands in for the browser API.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

class FakeWS {
  static all: FakeWS[] = [];
  onopen: (() => void) | null = null;
  onmessage: ((m: { data: string }) => void) | null = null;
  onclose: (() => void) | null = null;
  onerror: (() => void) | null = null;
  closed = false;
  constructor(readonly url: string) {
    FakeWS.all.push(this);
  }
  open() {
    this.onopen?.();
  }
  send(ev: object) {
    this.onmessage?.({ data: JSON.stringify(ev) });
  }
  /** browsers fire close asynchronously */
  close() {
    if (this.closed) return;
    this.closed = true;
    setTimeout(() => this.onclose?.(), 0);
  }
  /** the server goes away: close event fires without the client asking */
  drop() {
    this.closed = true;
    this.onclose?.();
  }
}

const ev = (seq: number, type = 'revision.created', project = 'p1', data: Record<string, unknown> = { revision: 'abcdef0' }, run_id: string | null = null) => ({
  seq,
  ts: '2026-12-10T00:00:00Z',
  type,
  project,
  run_id,
  data,
});

async function load() {
  vi.resetModules();
  const live = await import('../../src/api/live');
  const state = await import('../../src/state/app');
  const query = await import('../../src/api/query');
  return { ...live, ...state, ...query };
}

beforeEach(() => {
  FakeWS.all = [];
  vi.useFakeTimers();
  vi.stubGlobal('WebSocket', FakeWS);
  vi.stubGlobal('location', { protocol: 'http:', host: '127.0.0.1:47611' });
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

const live = () => FakeWS.all.filter((s) => !s.closed);

describe('socket lifecycle (D8)', () => {
  it('start → stop → start leaves exactly one socket and an "open" indicator', async () => {
    const { startLive, app } = await load();
    startLive()();
    const stop = startLive();
    FakeWS.all[1]!.open();
    vi.advanceTimersByTime(60_000);
    expect(live()).toHaveLength(1);
    expect(FakeWS.all).toHaveLength(2);
    expect(app.get().connection).toBe('open');
    stop();
    vi.advanceTimersByTime(60_000);
    expect(live()).toHaveLength(0);
    expect(FakeWS.all).toHaveLength(2);
  });

  it('a second start without stop replaces the first session', async () => {
    const { startLive } = await load();
    startLive();
    const stop = startLive();
    vi.advanceTimersByTime(60_000);
    expect(live()).toHaveLength(1);
    stop();
  });

  it('a stale socket cannot deliver events after stop', async () => {
    const { startLive, app } = await load();
    const stop = startLive();
    const a = FakeWS.all[0]!;
    a.open();
    stop();
    a.send(ev(1)); // handlers were detached
    expect(app.get().live.lastSeq).toBe(0);
  });

  it('a server-side close still reconnects with since=<last seq>', async () => {
    const { startLive } = await load();
    const stop = startLive();
    FakeWS.all[0]!.open();
    FakeWS.all[0]!.send(ev(3));
    FakeWS.all[0]!.drop();
    vi.advanceTimersByTime(1000);
    expect(FakeWS.all).toHaveLength(2);
    expect(FakeWS.all[1]!.url).toBe('ws://127.0.0.1:47611/api/events?since=3');
    stop();
  });
});

describe('server restart (D2)', () => {
  it('a seq regression on a new connection resets the high-water mark and the live overlay, and resyncs REST', async () => {
    const { startLive, app, queryCache } = await load();
    const spy = vi.spyOn(queryCache, 'invalidateAll');
    const stop = startLive();
    const a = FakeWS.all[0]!;
    a.open();
    a.send(ev(1, 'run.started', 'p1', { params: { revision: 'r1' } }, 'old-run'));
    for (let s = 2; s <= 40; s++) a.send(ev(s));
    expect(app.get().live.runs['old-run']?.state).toBe('running');
    a.drop();
    vi.advanceTimersByTime(1000);
    const b = FakeWS.all[1]!;
    expect(b.url).toContain('since=40');
    b.open();
    expect(spy).toHaveBeenCalledTimes(1); // every reconnect resyncs
    b.send(ev(1, 'head.changed'));
    expect(app.get().live.lastSeq).toBe(1);
    expect(app.get().live.runs['old-run']).toBeUndefined(); // the old process's run is gone
    expect(spy).toHaveBeenCalledTimes(2);
    expect(app.get().console.some((l) => l.source === 'events' && /restarted/.test(l.text))).toBe(true);
    b.send(ev(2));
    b.send(ev(2)); // still deduplicated after the reset
    expect(app.get().live.lastSeq).toBe(2);
    expect(app.get().console.filter((l) => l.source === 'p1').length).toBe(40 + 2);
    stop();
  });

  it('no false restart on the same server: replayed and live events are all > since', async () => {
    const { startLive, app } = await load();
    const stop = startLive();
    FakeWS.all[0]!.open();
    for (let s = 1; s <= 5; s++) FakeWS.all[0]!.send(ev(s));
    FakeWS.all[0]!.drop();
    vi.advanceTimersByTime(1000);
    const b = FakeWS.all[1]!;
    b.open();
    b.send(ev(6)); // replay
    b.send({ type: 'subscribed', project: null, seq: null });
    b.send(ev(6)); // the same event again from the live queue (subscribe-before-replay overlap)
    b.send(ev(7));
    expect(app.get().live.lastSeq).toBe(7);
    expect(app.get().console.some((l) => /restarted/.test(l.text))).toBe(false);
    expect(app.get().console.filter((l) => l.source === 'p1').length).toBe(7);
    stop();
  });

  it('the first connection (since=0) never reports a restart', async () => {
    const { startLive, app } = await load();
    const stop = startLive();
    FakeWS.all[0]!.open();
    FakeWS.all[0]!.send(ev(1));
    expect(app.get().console.some((l) => /restarted/.test(l.text))).toBe(false);
    stop();
  });
});
