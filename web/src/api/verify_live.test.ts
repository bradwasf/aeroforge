/**
 * Independent verification (verify/web) of the WebSocket event client (src/api/live.ts).
 * A scripted WebSocket stands in for the browser API; the module code is unmodified.
 *
 * Server contract (python/aeroforge/server/app.py `events`, service/events.py EventBus):
 *   `?since=N` replays buffered events with seq > N, then streams live ones; `seq` comes from an
 *   in-memory counter that starts at 1 for every server process.
 *
 * Expectations (fixed before running):
 *  E-W1 Events are applied once each, in seq order; duplicates and older seqs are ignored.
 *  E-W2 After the socket closes, the client reconnects with backoff (first retry ≤ 1 s) and asks
 *       for `since=<last seen seq>`.
 *  E-W3 After stop(), no reconnect is attempted.
 *  E-W4 After the API process restarts (seq restarts at 1), new events are still applied.
 *       Otherwise the UI silently stops reacting to runs/revisions until the new server's seq
 *       exceeds the old high-water mark.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

class FakeWS {
  static all: FakeWS[] = [];
  onopen: (() => void) | null = null;
  onmessage: ((m: { data: string }) => void) | null = null;
  onclose: (() => void) | null = null;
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
  close() {
    if (this.closed) return;
    this.closed = true;
    this.onclose?.();
  }
}

const ev = (seq: number, type = 'revision.created', project = 'p1') => ({ seq, ts: '2026-12-10T00:00:00Z', type, project, run_id: null, data: { revision: 'abcdef0' } });

async function load() {
  vi.resetModules();
  const live = await import('./live');
  const state = await import('../state/app');
  return { ...live, ...state };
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

const eventLines = (s: { console: { source: string }[] }) => s.console.filter((l) => l.source === 'p1').length;

describe('live event stream', () => {
  it('E-W1: dedupe and ordering', async () => {
    const { startLive, app } = await load();
    const stop = startLive();
    const ws = FakeWS.all[0]!;
    expect(ws.url).toBe('ws://127.0.0.1:47611/api/events?since=0');
    ws.open();
    ws.send(ev(1));
    ws.send(ev(2));
    ws.send(ev(2));
    ws.send(ev(1));
    ws.send({ type: 'subscribed', project: null, seq: null });
    expect(app.get().live.lastSeq).toBe(2);
    expect(eventLines(app.get())).toBe(2);
    stop();
  });

  it('E-W2/E-W3: reconnect with since=<last seq>, none after stop', async () => {
    const { startLive } = await load();
    const stop = startLive();
    const ws = FakeWS.all[0]!;
    ws.open();
    ws.send(ev(7));
    ws.close();
    expect(FakeWS.all).toHaveLength(1);
    vi.advanceTimersByTime(1000);
    expect(FakeWS.all).toHaveLength(2);
    expect(FakeWS.all[1]!.url).toBe('ws://127.0.0.1:47611/api/events?since=7');
    stop();
    FakeWS.all[1]!.close();
    vi.advanceTimersByTime(60_000);
    expect(FakeWS.all).toHaveLength(2);
  });

  // E-W5 (expectation fixed before running): React StrictMode (src/main.tsx) runs the App effect
  // start → stop → start in development. A browser WebSocket's close event is asynchronous, so
  // the first socket's onclose arrives after the second start. Afterwards exactly one socket may
  // be live and the connection indicator must say "open".
  it('defect D8 (fixed): start/stop/start (StrictMode) leaks a second live socket and flips the indicator to "closed"', async () => {
    const { startLive, app } = await load();
    FakeWS.prototype.close = function (this: FakeWS) {
      if (this.closed) return;
      this.closed = true;
      setTimeout(() => this.onclose?.(), 0); // browsers fire close asynchronously
    };
    try {
      const stop1 = startLive();
      stop1();
      const stop2 = startLive();
      FakeWS.all[1]!.open();
      vi.advanceTimersByTime(0); // first socket's close event
      vi.advanceTimersByTime(10_000); // any scheduled reconnect
      const live = FakeWS.all.filter((s) => !s.closed);
      stop2();
      expect(live).toHaveLength(1);
      expect(app.get().connection).toBe('open');
    } finally {
      FakeWS.prototype.close = function (this: FakeWS) {
        if (this.closed) return;
        this.closed = true;
        this.onclose?.();
      };
    }
  });

  it('defect D2 (fixed): after an API restart (seq restarts at 1) new events are silently dropped', async () => {
    const { startLive, app } = await load();
    const stop = startLive();
    const a = FakeWS.all[0]!;
    a.open();
    for (let s = 1; s <= 50; s++) a.send(ev(s));
    a.close(); // server process stops
    vi.advanceTimersByTime(1000);
    const b = FakeWS.all[1]!; // new server process, fresh EventBus
    b.open();
    const before = eventLines(app.get());
    b.send(ev(1, 'revision.created'));
    b.send(ev(2, 'head.changed'));
    stop();
    expect(eventLines(app.get())).toBe(before + 2);
  });
});
