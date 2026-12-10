/**
 * WebSocket event stream: connects to the service, replays from the last seen `seq` after a
 * reconnect, feeds the live-state reducer, invalidates affected queries and writes the
 * console. Reconnects with capped exponential backoff.
 */
import { app, applyServerEvent, log, patch } from '../state/app';
import { clearLiveNodes, invalidationsFor, splitType, type ServerEvent } from '../state/events';
import { eventsUrl } from './client';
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

let ws: WebSocket | null = null;
let timer: ReturnType<typeof setTimeout> | null = null;
let attempt = 0;
let stopped = false;

export function startLive(): () => void {
  stopped = false;
  connect();
  return () => {
    stopped = true;
    if (timer) clearTimeout(timer);
    ws?.close();
  };
}

function connect() {
  if (stopped) return;
  patch({ connection: 'connecting' });
  let sock: WebSocket;
  try {
    sock = new WebSocket(eventsUrl(app.get().live.lastSeq));
  } catch {
    schedule();
    return;
  }
  ws = sock;
  sock.onopen = () => {
    if (attempt > 0) log('info', 'events', 'event stream reconnected');
    attempt = 0;
    patch({ connection: 'open' });
    // anything may have changed while disconnected
    queryCache.invalidate('status');
    queryCache.invalidate('results');
  };
  sock.onmessage = (m) => {
    let e: ServerEvent;
    try {
      e = JSON.parse(String(m.data)) as ServerEvent;
    } catch {
      log('warn', 'events', `unparseable event: ${String(m.data).slice(0, 200)}`);
      return;
    }
    if (typeof e.seq !== 'number' || typeof e.type !== 'string') return;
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
      void Promise.all(refetches).then(() => app.set((s) => ({ ...s, live: clearLiveNodes(s.live, project, rev) })));
    }
  };
  sock.onclose = () => {
    if (ws === sock) ws = null;
    patch({ connection: 'closed' });
    schedule();
  };
}

function schedule() {
  if (stopped) return;
  attempt++;
  const delay = Math.min(10_000, 500 * 2 ** Math.min(attempt, 5));
  timer = setTimeout(connect, delay);
}
