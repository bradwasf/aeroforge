/**
 * Live event state derived from the service's WebSocket stream.
 *
 * Envelope (aeroforge.service.events): `{seq, ts, type, project, run_id, data}`.
 * Graph progress during a run arrives as `graph.<kind>` with
 * `data = {node, key, detail, done, total, revision}` where kind ∈ stale | cached | started |
 * finished | failed | blocked | cancelled | unavailable (aeroforge.graph.GraphEvent).
 * Job lifecycle: `run.started`, `run.completed | run.failed | run.cancelled`, `run.error`.
 *
 * The authoritative node state is the server's graph status; the live overlay only says what
 * happened *during* a run (e.g. "running") until the status is refetched at run end.
 */

export interface ServerEvent {
  seq: number;
  ts: string;
  type: string;
  project: string | null;
  run_id: string | null;
  data: Record<string, unknown>;
}

export type LiveNodeState = 'queued' | 'running' | 'fresh' | 'failed' | 'blocked' | 'cancelled' | 'unavailable';

export interface RunProgress {
  runId: string;
  project: string;
  revision: string | null;
  state: 'running' | 'completed' | 'failed' | 'cancelled';
  done: number;
  total: number;
  error: string | null;
}

export interface LiveState {
  lastSeq: number;
  /** run_id → progress */
  runs: Record<string, RunProgress>;
  /** `${project}/${revision}` → node → live state (only during/after a run, until reset) */
  nodes: Record<string, Record<string, { state: LiveNodeState; detail: Record<string, unknown>; seq: number }>>;
}

export const emptyLive: LiveState = { lastSeq: 0, runs: {}, nodes: {} };

const GRAPH_KIND_TO_STATE: Record<string, LiveNodeState> = {
  stale: 'queued',
  started: 'running',
  cached: 'fresh',
  finished: 'fresh',
  failed: 'failed',
  blocked: 'blocked',
  cancelled: 'cancelled',
  unavailable: 'unavailable',
};

const str = (v: unknown): string | null => (typeof v === 'string' ? v : null);
const num = (v: unknown): number | null => (typeof v === 'number' && Number.isFinite(v) ? v : null);

/** Pure reducer. Events with seq ≤ lastSeq are ignored (replay after reconnect is idempotent). */
export function reduceEvent(s: LiveState, e: ServerEvent): LiveState {
  if (e.seq <= s.lastSeq) return s;
  const next: LiveState = { ...s, lastSeq: e.seq };
  const [domain, kind] = splitType(e.type);
  if (domain === 'graph' && kind && kind in GRAPH_KIND_TO_STATE && e.project) {
    const node = str(e.data.node);
    const rev = str(e.data.revision);
    if (node && rev) {
      const k = `${e.project}/${rev}`;
      const detail = (e.data.detail && typeof e.data.detail === 'object' ? e.data.detail : {}) as Record<string, unknown>;
      next.nodes = { ...s.nodes, [k]: { ...(s.nodes[k] ?? {}), [node]: { state: GRAPH_KIND_TO_STATE[kind] as LiveNodeState, detail, seq: e.seq } } };
    }
    if (e.run_id && e.project) {
      const prev = s.runs[e.run_id];
      const done = num(e.data.done);
      const total = num(e.data.total);
      next.runs = {
        ...s.runs,
        [e.run_id]: {
          runId: e.run_id,
          project: e.project,
          revision: rev ?? prev?.revision ?? null,
          state: prev?.state ?? 'running',
          done: done ?? prev?.done ?? 0,
          total: total ?? prev?.total ?? 0,
          error: prev?.error ?? null,
        },
      };
    }
    return next;
  }
  if (domain === 'run' && e.run_id && e.project) {
    const prev = s.runs[e.run_id];
    const params = (e.data.params ?? {}) as Record<string, unknown>;
    const base: RunProgress = prev ?? {
      runId: e.run_id,
      project: e.project,
      revision: str(params.revision),
      state: 'running',
      done: 0,
      total: 0,
      error: null,
    };
    let state = base.state;
    if (kind === 'started') state = 'running';
    else if (kind === 'completed' || kind === 'failed' || kind === 'cancelled') state = kind;
    const error = str(e.data.error) ?? base.error;
    next.runs = { ...s.runs, [e.run_id]: { ...base, state, error } };
    return next;
  }
  return next;
}

export function splitType(t: string): [string, string | undefined] {
  const i = t.indexOf('.');
  return i < 0 ? [t, undefined] : [t.slice(0, i), t.slice(i + 1)];
}

/** Drop the live overlay for one project revision (after the authoritative status is refetched). */
export function clearLiveNodes(s: LiveState, project: string, revision: string): LiveState {
  const k = `${project}/${revision}`;
  if (!(k in s.nodes)) return s;
  const nodes = { ...s.nodes };
  delete nodes[k];
  return { ...s, nodes };
}

export function activeRun(s: LiveState, project: string): RunProgress | null {
  const rs = Object.values(s.runs).filter((r) => r.project === project && r.state === 'running');
  return rs.at(-1) ?? null;
}

/** Which query-cache prefixes an event should invalidate. */
export function invalidationsFor(e: ServerEvent): string[] {
  const p = e.project;
  const [domain, kind] = splitType(e.type);
  if (domain === 'project') return ['projects', ...(p ? [`project:${p}`] : [])];
  // a setting changed (this window, another one, or the CLI): the assistant reports some of them
  if (e.type === 'settings.updated') return ['settings', 'assistant'];
  if (!p) return [];
  // `projects` too: the project list shows each project's revision count (verify/web D10).
  if (domain === 'revision' || domain === 'head')
    return ['projects', `project:${p}`, `revisions:${p}`, `model:${p}`, `status:${p}`, `results:${p}`, `constraints:${p}`, `mesh:${p}`];
  if (domain === 'graph' && kind === 'changed') return [`graphdef:${p}`, `status:${p}`];
  if (domain === 'run' && kind !== 'started') return [`status:${p}`, `results:${p}`, `runs:${p}`, `constraints:${p}`, `mesh:${p}`];
  if (domain === 'graph' && (kind === 'finished' || kind === 'failed')) return [`results:${p}`];
  if (domain === 'report') return [`reports:${p}`];
  // Study jobs (`experiment.*`, `optimisation.*`): results are written when the job ends, so
  // only the lifecycle events refetch; per-case / per-evaluation progress is polled from the
  // job (state/studies.ts) instead of refetching the study on every event.
  if (domain === 'experiment' || domain === 'optimisation') {
    if (kind === 'case' || kind === 'evaluation') return [];
    return [`${domain}s:${p}`, `runs:${p}`];
  }
  return [];
}

export type DisplayState = 'fresh' | 'stale' | 'running' | 'blocked' | 'failed' | 'unavailable' | 'cancelled';

/** Server state, overridden by a newer live event for the same revision. */
export function displayState(server: 'fresh' | 'stale' | 'failed' | 'unavailable' | 'blocked', live: LiveNodeState | undefined): DisplayState {
  if (!live) return server;
  if (live === 'queued') return server === 'fresh' ? 'fresh' : 'stale';
  return live;
}

