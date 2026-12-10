/**
 * AeroForge HTTP API facade. Every request the UI makes goes through this module, so route
 * strings exist in exactly one place.
 *
 * All calls go to same-origin `/api/...`; in development Vite proxies `/api` (HTTP and
 * WebSocket) to the service on 127.0.0.1:47610.
 */
import type {
  CommitResult,
  Comparison,
  ConstraintReport,
  Edit,
  GraphStatus,
  Health,
  ImpactPreview,
  ModelDoc,
  ProjectSummary,
  ReportInfo,
  Results,
  RevisionInfo,
  RunInfo,
  SolverInfo,
  Template,
} from './types';

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
    /** Structured error body from the service (e.g. validation details). */
    readonly body: unknown,
  ) {
    super(message);
  }

  /** Field-level validation messages, if the service returned any (pydantic-style `details`). */
  get details(): { loc: string; msg: string }[] {
    const b = this.body as { error?: { details?: unknown }; details?: unknown; detail?: unknown } | null;
    const raw = (b?.error as { details?: unknown } | undefined)?.details ?? b?.details ?? (Array.isArray(b?.detail) ? b?.detail : null);
    if (!Array.isArray(raw)) return [];
    return raw.map((d: { loc?: unknown[]; msg?: string; message?: string }) => ({
      loc: Array.isArray(d.loc) ? d.loc.join('/') : '',
      msg: d.msg ?? d.message ?? JSON.stringify(d),
    }));
  }
}

function messageOf(status: number, body: unknown, fallback: string): string {
  if (body && typeof body === 'object') {
    const b = body as Record<string, unknown>;
    const err = b.error;
    if (err && typeof err === 'object' && typeof (err as Record<string, unknown>).message === 'string') return (err as { message: string }).message;
    if (typeof b.message === 'string') return b.message;
    if (typeof b.detail === 'string') return b.detail;
  }
  return `${status} ${fallback}`;
}

async function request<T>(method: string, path: string, body?: unknown, query?: Record<string, string | undefined>): Promise<T> {
  const qs = query
    ? Object.entries(query)
        .filter((e): e is [string, string] => e[1] !== undefined)
        .map(([k, v]) => `${encodeURIComponent(k)}=${encodeURIComponent(v)}`)
        .join('&')
    : '';
  let res: Response;
  try {
    res = await fetch(`/api${path}${qs ? `?${qs}` : ''}`, {
      method,
      headers: body === undefined ? { Accept: 'application/json' } : { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch (e) {
    throw new ApiError(0, `API unreachable (${e instanceof Error ? e.message : String(e)})`, null);
  }
  const text = await res.text();
  let parsed: unknown = null;
  if (text) {
    try {
      parsed = JSON.parse(text);
    } catch {
      parsed = text;
    }
  }
  if (!res.ok) throw new ApiError(res.status, messageOf(res.status, parsed, res.statusText), parsed);
  return parsed as T;
}

export interface AssistantStatus {
  kind: 'ok' | 'missing';
  configured: boolean;
  model?: string | null;
  reason?: string | null;
}

const enc = encodeURIComponent;

/** FastAPI's default 404 for an unknown route is `{"detail": "Not Found"}`. */
function isRouteMissing(e: ApiError): boolean {
  const b = e.body as { detail?: unknown } | null;
  return !!b && b.detail === 'Not Found';
}
const rev = (r: string | null) => r ?? 'head';

export const api = {
  health: () => request<Health>('GET', '/health'),

  listProjects: () => request<ProjectSummary[]>('GET', '/projects'),
  createProject: (b: { name: string; model?: unknown; template?: string | null; message?: string }) =>
    request<ProjectSummary>('POST', '/projects', b),
  openProject: (p: string) => request<ProjectSummary>('GET', `/projects/${enc(p)}`),

  listRevisions: (p: string) => request<RevisionInfo[]>('GET', `/projects/${enc(p)}/revisions`),
  getModel: (p: string, r: string | null) => request<ModelDoc>('GET', `/projects/${enc(p)}/revisions/${enc(rev(r))}/model`),
  proposeChange: (p: string, b: { edits: Edit[]; message: string; base?: string | null }) =>
    request<CommitResult>('POST', `/projects/${enc(p)}/changes`, b),
  impactPreview: (p: string, b: { edits: Edit[]; base?: string | null }) =>
    request<ImpactPreview>('POST', `/projects/${enc(p)}/impact`, b),
  approveRevision: (p: string, r: string, note = '') =>
    request<RevisionInfo>('POST', `/projects/${enc(p)}/revisions/${enc(r)}/approve`, { note }),
  setHead: (p: string, r: string) => request<RevisionInfo>('POST', `/projects/${enc(p)}/head`, { revision: r }),

  graphStatus: (p: string, r: string | null) => request<GraphStatus>('GET', `/projects/${enc(p)}/revisions/${enc(rev(r))}/status`),
  listTemplates: () => request<Template[]>('GET', '/templates'),
  applyTemplate: (p: string, template: string) => request<unknown>('POST', `/projects/${enc(p)}/graph/template`, { template }),
  listSolvers: () => request<SolverInfo[]>('GET', '/solvers'),

  getResults: (p: string, r: string | null) => request<Results>('GET', `/projects/${enc(p)}/revisions/${enc(rev(r))}/results`),
  runAnalyses: (p: string, b: { revision: string | null; targets: string[] | null }) =>
    request<RunInfo>('POST', `/projects/${enc(p)}/runs`, b),
  listRuns: (p: string) => request<RunInfo[]>('GET', `/projects/${enc(p)}/runs`),
  cancelRun: (runId: string) => request<RunInfo>('POST', `/runs/${enc(runId)}/cancel`),

  checkConstraints: (p: string, r: string | null) =>
    request<ConstraintReport>('GET', `/projects/${enc(p)}/revisions/${enc(rev(r))}/constraints`),
  compare: (p: string, a: string, b: string) => request<Comparison>('GET', `/projects/${enc(p)}/compare`, undefined, { a, b }),

  generateReport: (p: string, b: { revision: string | null; compare_to: string | null }) =>
    request<ReportInfo>('POST', `/projects/${enc(p)}/reports`, b),
  listReports: (p: string) => request<ReportInfo[]>('GET', `/projects/${enc(p)}/reports`),
  /**
   * Triangulated geometry of a revision (structural frame, metres), from the geometry analysis.
   * `null` when the service has no mesh endpoint (404) — the viewport then says so.
   */
  getMesh: async (p: string, r: string | null): Promise<unknown | null> => {
    try {
      return await request<unknown>('GET', `/projects/${enc(p)}/revisions/${enc(rev(r))}/mesh`);
    } catch (e) {
      if (e instanceof ApiError && e.status === 404 && isRouteMissing(e)) return null;
      throw e;
    }
  },
  /** AI assistant status; `kind: 'missing'` when the service has no such endpoint (404). */
  assistantStatus: async (): Promise<AssistantStatus> => {
    try {
      return { kind: 'ok', ...(await request<{ configured: boolean; model?: string | null; reason?: string | null }>('GET', '/assistant')) };
    } catch (e) {
      if (e instanceof ApiError && e.status === 404) return { kind: 'missing', configured: false };
      throw e;
    }
  },
  reportFileUrl: (p: string, id: string, name: string) => `/api/projects/${enc(p)}/reports/${enc(id)}/${enc(name)}`,
};

/** WebSocket URL of the event stream (same origin; proxied in dev). */
export function eventsUrl(since: number): string {
  const proto = location.protocol === 'https:' ? 'wss' : 'ws';
  return `${proto}://${location.host}/api/events?since=${since}`;
}
