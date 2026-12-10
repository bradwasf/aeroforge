/**
 * WebSocket event stream: connects to the service, replays from the last seen `seq` after a
 * reconnect, feeds the live-state reducer, invalidates affected queries and writes the
 * console. Reconnects with capped exponential backoff.
 *
 * Lifecycle: each `startLive()` is a session that owns at most one socket and one reconnect
 * timer. Its stop function detaches the socket's handlers before closing it, so a close event
 * that arrives later (browsers fire it asynchronously; React StrictMode runs start → stop →
 * start) cannot touch the connection indicator or schedule a reconnect (verify/web D8).
 *
 * Server restarts (verify/web D2): the service's event `seq` is an in-memory counter that
 * restarts at 1 with each process, and the API exposes no instance/epoch id (checked against
 * `schemas/openapi.json` and `service/events.py` on feat/service 147c6a5). On one server, every
 * event sent on a connection opened with `since=N` has `seq > N`: the replay is filtered by
 * `seq > N` and live events are numbered after N was issued. So the first event of a
 * connection with `seq ≤ N` (N > 0) proves the counter went backwards, that is, a new server
 * process. The client then resets its high-water mark and live overlay, applies the event and
 * refetches every query from REST. A restarted server whose counter has already passed N is
 * not detectable this way; every reconnect therefore also refetches all queries from REST, so
 * displayed state is still authoritative (only console lines for events in that gap are lost).
 */
import { app, applyServerEvent, log, patch } from '../state/app';
import { clearLiveNodes, emptyLive, invalidationsFor, splitType, type ServerEvent } from '../state/events';
import { api, eventsUrl } from './client';
import { authStore, getToken, wsProtocols } from './auth';
import { queryCache } from './query';

function describe(e: ServerEvent): { level: 'info' | 'warn' | 'error'; text: string } {
  const d = e.data;
  const [domain, kind] = splitType(e.type);
  const node = typeof d.node === 'string' ? d.node : '';
  if (domain === 'graph' && node) {
    const prog = typeof d.done === 'number' && typeof d.total === 'number' ? ` [${d.done}/${d.total}]` : '';
    const det = d.detail && typeof d.detail === 'object' ? (d.detail as Record<string, unknown>) : {};
    const err = typeof det.error === 'string' ? `: ${det.error}` : det.error ? `: ${JSON.stringify(det.error)}` : '';
    const level = kind === 'failed' ? 'error' : kind === 'blocked' || kind === 'unavailable' || kind === 'cancelled' ? 'warn' : 'info';
    return { level, text: `${node} ${kind}${prog}${err}` };
  }
  if (domain === 'run') {
    const level = kind === 'failed' || kind === 'error' ? 'error' : kind === 'cancelled' ? 'warn' : 'info';
    const err = typeof d.error === 'string' && d.error ? `: ${d.error}` : '';
    return { level, text: `run ${e.run_id?.slice(0, 8) ?? ''} ${kind}${err}` };
  }
  if (domain === 'revision' && d.revision && typeof d.revision === 'object') {
    const r = d.revision as { id?: string; message?: string; author?: string; author_kind?: string };
    return { level: 'info', text: `revision ${String(r.id).slice(0, 7)} ${kind} by ${r.author} (${r.author_kind}): ${r.message}` };
  }
  if (domain === 'revision' || domain === 'head') {
    const id = typeof d.revision === 'string' ? d.revision.slice(0, 7) : '';
    return { level: 'info', text: `${e.type} ${id}${typeof d.approved_by === 'string' ? ` by ${d.approved_by}` : ''}` };
  }
  const summary = JSON.stringify(d);
  return { level: 'info', text: `${e.type}${summary && summary !== '{}' ? ' ' + (summary.length > 240 ? summary.slice(0, 240) + '…' : summary) : ''}` };
}

interface Session {
  stopped: boolean;
  ws: WebSocket | null;
  timer: ReturnType<typeof setTimeout> | null;
  attempt: number;
  /** a socket has opened in this session before (so the next open is a reconnect) */
  opened: boolean;
}

let current: Session | null = null;

export function startLive(): () => void {
  // One session at a time: a start without a matching stop must not leave a socket behind.
  if (current) stopSession(current);
  const s: Session = { stopped: false, ws: null, timer: null, attempt: 0, opened: false };
  current = s;
  connect(s);
  return () => stopSession(s);
}

function stopSession(s: Session) {
  s.stopped = true;
  if (s.timer) clearTimeout(s.timer);
  s.timer = null;
  const sock = s.ws;
  s.ws = null;
  if (sock) {
    sock.onopen = null;
    sock.onmessage = null;
    sock.onclose = null;
    sock.onerror = null;
    sock.close();
  }
  if (current === s) current = null;
}

function connect(s: Session) {
  if (s.stopped) return;
  // Signed out (a 401 somewhere): no reconnect loop; the sign-in screen is shown instead.
  if (authStore.get().state === 'required') {
    patch({ connection: 'closed' });
    return;
  }
  patch({ connection: 'connecting' });
  const since = app.get().live.lastSeq;
  let sock: WebSocket;
  try {
    // The token rides in the subprotocol offer, never in the URL (docs/api.md).
    sock = new WebSocket(eventsUrl(since), wsProtocols());
  } catch {
    schedule(s);
    return;
  }
  s.ws = sock;
  /** handlers of a socket this session no longer owns do nothing */
  const mine = () => !s.stopped && s.ws === sock;
  /** whether this connection has delivered its first sequenced event yet */
  let first = true;
  let opened = false;
  sock.onopen = () => {
    if (!mine()) return;
    opened = true;
    const reconnect = s.opened;
    if (reconnect) log('info', 'events', 'event stream reconnected');
    s.attempt = 0;
    s.opened = true;
    patch({ connection: 'open' });
    // Anything may have changed while disconnected, and the bounded server history (or a
    // server restart) may not replay all of it: refetch from REST, the authoritative source.
    if (reconnect) void queryCache.invalidateAll();
    else {
      queryCache.invalidate('status');
      queryCache.invalidate('results');
    }
  };
  sock.onmessage = (m) => {
    if (!mine()) return;
    let e: ServerEvent;
    try {
      e = JSON.parse(String(m.data)) as ServerEvent;
    } catch {
      log('warn', 'events', `unparseable event: ${String(m.data).slice(0, 200)}`);
      return;
    }
    if (typeof e.seq !== 'number' || typeof e.type !== 'string') return;
    if (first) {
      first = false;
      if (since > 0 && e.seq <= since) serverRestarted(since, e.seq);
    }
    if (e.seq <= app.get().live.lastSeq) return;
    applyServerEvent(e);
    const d = describe(e);
    log(d.level, e.project ?? 'service', d.text);
    const refetches = invalidationsFor(e).map((k) => queryCache.invalidate(k));
    // When a run ends, the server status becomes authoritative again: drop the live overlay
    // for that revision once the refetched status has arrived (no flash of old state).
    const [domain, kind] = splitType(e.type);
    const rev = e.run_id ? app.get().live.runs[e.run_id]?.revision : null;
    if (domain === 'run' && kind !== 'started' && kind !== 'error' && e.project && rev) {
      const project = e.project;
      void Promise.all(refetches).then(() => app.set((st) => ({ ...st, live: clearLiveNodes(st.live, project, rev) })));
    }
  };
  sock.onclose = () => {
    if (!mine()) return;
    s.ws = null;
    patch({ connection: 'closed' });
    // A refused handshake looks like any other close to a browser (no status). If this socket
    // never opened, ask REST whether our credential still works: a 401 there signs the tab
    // out and stops the reconnects (see connect).
    if (!opened && getToken()) {
      void api.session().catch(() => undefined).finally(() => schedule(s));
      return;
    }
    schedule(s);
  };
}

/** The event counter went backwards: a new server process. Forget the old one's sequence. */
function serverRestarted(since: number, seq: number) {
  log('warn', 'events', `API server restarted (event seq ${seq} after ${since}); resynchronising from REST`);
  // Runs and node overlays of the old process are gone with it; REST is authoritative.
  app.set((st) => ({ ...st, live: emptyLive }));
  void queryCache.invalidateAll();
}

function schedule(s: Session) {
  if (s.stopped) return;
  s.attempt++;
  const delay = Math.min(10_000, 500 * 2 ** Math.min(s.attempt, 5));
  s.timer = setTimeout(() => {
    s.timer = null;
    connect(s);
  }, delay);
}
