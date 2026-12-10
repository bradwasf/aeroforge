/**
 * AeroForge HTTP API client.
 *
 * Typed by `openapi-typescript` (types-only generation from schemas/openapi.json, no generated
 * runtime code) + `openapi-fetch` (≈6 kB runtime, MIT): every path, path/query parameter,
 * request body and response body below is checked against the service's OpenAPI document at
 * compile time, so an API change surfaces as a type error after `npm run gen:api`.
 *
 * All calls go to same-origin `/api/...`; in development Vite proxies `/api` (HTTP and
 * WebSocket) to the service on 127.0.0.1:47610.
 */
import createClient from 'openapi-fetch';
import type { paths } from './schema.gen';
import type { Edit, ErrorBody } from './types';

const http = createClient<paths>({ baseUrl: '' });

/** Project graph document (`<project>/graph.json`, aeroforge.service.graphdef). */
export interface GraphNodeDef {
  name: string;
  type: string;
  settings: Record<string, unknown>;
  inputs: Record<string, string>;
  solver: string | null;
  timeout_s: number | null;
}
export interface GraphDefinition {
  format: string;
  format_version: number;
  base_seed: number;
  template: string | null;
  nodes: GraphNodeDef[];
}

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
    /** Structured error body from the service (`{"error": {code, message, details}}`). */
    readonly body: unknown,
  ) {
    super(message);
  }

  get code(): string | null {
    return (this.body as { error?: ErrorBody } | null)?.error?.code ?? null;
  }

  /** Field-level validation messages (service `details` or FastAPI 422 `detail`). */
  get details(): { loc: string; msg: string }[] {
    const b = this.body as { error?: ErrorBody; detail?: unknown } | null;
    const raw = b?.error?.details ?? (Array.isArray(b?.detail) ? b?.detail : null);
    if (!Array.isArray(raw)) return [];
    return raw.map((d: { loc?: unknown[]; msg?: string; message?: string }) => ({
      loc: Array.isArray(d.loc) ? d.loc.join('/') : '',
      msg: d.msg ?? d.message ?? JSON.stringify(d),
    }));
  }
}

function messageOf(status: number, body: unknown): string {
  if (body && typeof body === 'object') {
    const b = body as { error?: ErrorBody; detail?: unknown };
    if (b.error?.message) return b.error.message;
    if (typeof b.detail === 'string') return b.detail;
    if (Array.isArray(b.detail)) return 'request validation failed';
  }
  return `HTTP ${status}`;
}

/** Unwrap an openapi-fetch result, throwing ApiError on failure. */
async function call<T>(p: Promise<{ data?: T; error?: unknown; response: Response }>): Promise<T> {
  let r: { data?: T; error?: unknown; response: Response };
  try {
    r = await p;
  } catch (e) {
    throw new ApiError(0, `API unreachable (${e instanceof Error ? e.message : String(e)})`, null);
  }
  if (!r.response.ok || r.error !== undefined) throw new ApiError(r.response.status, messageOf(r.response.status, r.error), r.error ?? null);
  return r.data as T;
}

const revQ = (revision: string | null) => (revision ? { revision } : {});

export const api = {
  health: () => call(http.GET('/api/health')),
  listSolvers: () => call(http.GET('/api/solvers')),
  listTemplates: () => call(http.GET('/api/graph-templates')),

  listProjects: () => call(http.GET('/api/projects')),
  createProject: (body: { name: string; model?: Record<string, unknown> | null; template?: string | null; message?: string }) =>
    call(http.POST('/api/projects', { body: { ...body, message: body.message ?? 'initial model' } })),
  openProject: (project: string) => call(http.GET('/api/projects/{project}', { params: { path: { project } } })),

  listRevisions: (project: string) => call(http.GET('/api/projects/{project}/revisions', { params: { path: { project } } })),
  getModel: (project: string, revision: string | null) =>
    call(http.GET('/api/projects/{project}/model', { params: { path: { project }, query: revQ(revision) } })),
  proposeChange: (project: string, body: { edits: Edit[]; message: string; base?: string | null }) =>
    call(http.POST('/api/projects/{project}/changes', { params: { path: { project } }, body })),
  impactPreview: (project: string, body: { edits: Edit[]; base?: string | null }) =>
    call(http.POST('/api/projects/{project}/impact', { params: { path: { project } }, body })),
  approveRevision: (project: string, revision: string, note = '') =>
    call(http.POST('/api/projects/{project}/revisions/{revision}/approve', { params: { path: { project, revision } }, body: { note, set_head: true, force: false } })),
  setHead: (project: string, revision: string) => call(http.PUT('/api/projects/{project}/head', { params: { path: { project } }, body: { revision } })),

  graphStatus: (project: string, revision: string | null) =>
    call(http.GET('/api/projects/{project}/graph/status', { params: { path: { project }, query: revQ(revision) } })),
  listNodeTypes: () => call(http.GET('/api/node-types')),
  getGraph: (project: string) => call(http.GET('/api/projects/{project}/graph', { params: { path: { project } } })),
  setGraph: (project: string, definition: GraphDefinition) =>
    call(http.PUT('/api/projects/{project}/graph', { params: { path: { project } }, body: definition as unknown as Record<string, unknown> })),
  applyTemplate: (project: string, template: string) =>
    call(http.POST('/api/projects/{project}/graph/template', { params: { path: { project } }, body: { template } })),

  getResults: (project: string, revision: string | null) =>
    call(http.GET('/api/projects/{project}/results', { params: { path: { project }, query: revQ(revision) } })),
  runAnalyses: (project: string, body: { revision: string | null; targets: string[] | null }) =>
    call(http.POST('/api/projects/{project}/runs', { params: { path: { project } }, body })),
  listRuns: (project: string) => call(http.GET('/api/projects/{project}/runs', { params: { path: { project } } })),
  cancelRun: (run_id: string) => call(http.POST('/api/runs/{run_id}/cancel', { params: { path: { run_id } } })),

  checkConstraints: (project: string, revision: string | null) =>
    call(http.GET('/api/projects/{project}/compliance', { params: { path: { project }, query: revQ(revision) } })),
  compare: (project: string, a: string, b: string) =>
    call(http.GET('/api/projects/{project}/compare', { params: { path: { project }, query: { a, b } } })),

  generateReport: (project: string, body: { revision: string | null; compare_to: string | null }) =>
    call(http.POST('/api/projects/{project}/reports', { params: { path: { project } }, body })),
  listReports: (project: string) => call(http.GET('/api/projects/{project}/reports', { params: { path: { project } } })),
  reportFileUrl: (project: string, id: string, name: string) =>
    `/api/projects/${encodeURIComponent(project)}/reports/${encodeURIComponent(id)}/${name.split('/').map(encodeURIComponent).join('/')}`,
  exportUrl: (project: string, what: 'model' | 'results', revision: string | null, format?: 'json' | 'csv') => {
    const q = new URLSearchParams({ ...(revision ? { revision } : {}), ...(format ? { format } : {}) }).toString();
    return `/api/projects/${encodeURIComponent(project)}/export/${what}${q ? `?${q}` : ''}`;
  },

  /**
   * Capability discovery for routes this client does not know at compile time (e.g. the
   * geometry mesh, delivered by the geometry module): reads the live service's OpenAPI
   * document and returns the GET path template matching `test`, or null if none exists.
   */
  findRoute: async (test: (path: string) => boolean): Promise<string | null> => {
    const r = await fetch('/openapi.json');
    if (!r.ok) throw new ApiError(r.status, `cannot read the service OpenAPI document (HTTP ${r.status})`, null);
    const doc = (await r.json()) as { paths?: Record<string, Record<string, unknown>> };
    return Object.entries(doc.paths ?? {}).find(([p, ops]) => 'get' in ops && test(p))?.[0] ?? null;
  },
  /** GET a discovered route template (`{project}` substituted, revision as a query parameter). */
  getDiscovered: async (template: string, project: string, revision: string | null): Promise<unknown> => {
    const url = template.replace('{project}', encodeURIComponent(project)) + (revision ? `?revision=${encodeURIComponent(revision)}` : '');
    const r = await fetch(url);
    const text = await r.text();
    let body: unknown = text;
    try {
      body = JSON.parse(text);
    } catch {
      /* keep text */
    }
    if (!r.ok) throw new ApiError(r.status, messageOf(r.status, body), body);
    return body;
  },

  assistantStatus: () => call(http.GET('/api/assistant')),
  assistantChat: (body: { messages: { role: 'user' | 'assistant'; content: string }[]; project: string | null }) =>
    call(http.POST('/api/assistant/chat', { body })),
};

/** WebSocket URL of the event stream (same origin; proxied in dev). */
export function eventsUrl(since: number): string {
  const proto = location.protocol === 'https:' ? 'wss' : 'ws';
  return `${proto}://${location.host}/api/events?since=${since}`;
}
