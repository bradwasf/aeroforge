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
 *
 * Transport seams. Every HTTP request leaves through `http` (typed), `rawFetch` (discovered
 * routes, OpenAPI document, file downloads) or `streamNdjson` (the assistant chat stream), and
 * the event socket URL comes from `eventsUrl`. All HTTP seams add `Authorization: Bearer <token>` (auth.ts) and report a 401 to the auth
 * store, which shows the sign-in screen; the socket offers the token as a subprotocol
 * (live.ts). The token is never put in a URL, so files are fetched with the header and saved
 * from a `blob:` URL instead of being linked.
 */
import createClient from 'openapi-fetch';
import { authHeaders, markUnauthorized } from './auth';
import { ndjsonParser } from '../lib/ndjson';
import type { ChatEvent } from '../lib/assistant';
import type { paths } from './schema.gen';
import { componentsOf, normalizeSettings } from '../lib/settings';
import type { AssistantChatRequest, AssistantSettings, Edit, ErrorBody, ProjectExample, SettingsUpdate } from './types';

const http = createClient<paths>({ baseUrl: '' });
http.use({
  onRequest({ request }) {
    const h = authHeaders();
    if (h.Authorization) request.headers.set('Authorization', h.Authorization);
    return request;
  },
  onResponse({ response }) {
    if (response.status === 401) markUnauthorized();
    return response;
  },
});

/** Untyped same-origin GET (OpenAPI document, discovered routes, downloads); see "Transport seams". */
async function rawFetch(url: string): Promise<Response> {
  const r = await fetch(url, { headers: authHeaders() });
  if (r.status === 401) markUnauthorized();
  return r;
}

/**
 * Fetch a file with the token and hand it to the browser as a download (`blob:` URL, so the
 * token never appears in a URL and the file is not rendered with the UI's privileges).
 */
export async function downloadFile(url: string, filename: string): Promise<void> {
  let r: Response;
  try {
    r = await rawFetch(url);
  } catch (e) {
    throw new ApiError(0, `API unreachable (${e instanceof Error ? e.message : String(e)})`, null);
  }
  if (!r.ok) {
    const text = await r.text();
    let body: unknown = text;
    try {
      body = JSON.parse(text);
    } catch {
      /* keep text */
    }
    throw new ApiError(r.status, messageOf(r.status, body), body);
  }
  const blob = await r.blob();
  const href = URL.createObjectURL(blob);
  try {
    const a = document.createElement('a');
    a.href = href;
    a.download = filename;
    a.rel = 'noreferrer';
    document.body.append(a);
    a.click();
    a.remove();
  } finally {
    setTimeout(() => URL.revokeObjectURL(href), 10_000);
  }
}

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
  /** Report whether this tab has unsaved work (desktop updates wait for it; expires in 120 s). */
  reportClientState: (clientId: string, dirty: boolean, detail: string | null) =>
    call(http.PUT('/api/activity/clients/{client_id}', { params: { path: { client_id: clientId } }, body: { dirty, detail } })),
  /** Cheap authenticated call: confirms the token still works (401 → sign-in screen). */
  session: () => call(http.GET('/api/session')),
  listSolvers: () => call(http.GET('/api/solvers')),
  /** Components installed by the component manager (read-only here; installing is in Updates & Data). */
  listComponents: () => call(http.GET('/api/components', {})).then((d) => componentsOf(d)),
  /** Every setting: the registry (labels, help, bounds, placement), values, overrides, problems. */
  getSettings: () => call(http.GET('/api/settings')).then(normalizeSettings),
  /**
   * Change settings in one batch (`changes` by key with `expected`; `reset`, `repair`,
   * `confirm_loosen`, `dry_run`). Errors: 422 `invalid_settings` / `unknown_setting` with
   * `details.fields`, 409 `settings_conflict` / `confirmation_required`.
   */
  putSettings: (body: SettingsUpdate) => call(http.PUT('/api/settings', { body })).then(normalizeSettings),
  listTemplates: () => call(http.GET('/api/graph-templates')),

  listProjects: () => call(http.GET('/api/projects')),
  createProject: (body: { name: string; example?: ProjectExample; model?: Record<string, unknown> | null; template?: string | null; message?: string }) =>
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
  /**
   * Start a run. The service enforces the execution limits while it runs; the UI never sends
   * `override_budget` (keeping graph limits above the defaults), so it is always false here.
   */
  runAnalyses: (project: string, body: { revision: string | null; targets: string[] | null }) =>
    call(http.POST('/api/projects/{project}/runs', { params: { path: { project } }, body: { ...body, override_budget: false } })),
  getRun: (run_id: string) => call(http.GET('/api/runs/{run_id}', { params: { path: { run_id } } })),
  listRuns: (project: string) => call(http.GET('/api/projects/{project}/runs', { params: { path: { project } } })),
  cancelRun: (run_id: string) => call(http.POST('/api/runs/{run_id}/cancel', { params: { path: { run_id } } })),

  checkConstraints: (project: string, revision: string | null) =>
    call(http.GET('/api/projects/{project}/compliance', { params: { path: { project }, query: revQ(revision) } })),
  compare: (project: string, a: string, b: string) =>
    call(http.GET('/api/projects/{project}/compare', { params: { path: { project }, query: { a, b } } })),

  /** Start report generation: 202 with a background job (kind `report`); poll with `pollJob`. */
  generateReport: (project: string, body: { revision: string | null; compare_to: string | null }) =>
    call(http.POST('/api/projects/{project}/reports', { params: { path: { project } }, body })),
  listReports: (project: string) => call(http.GET('/api/projects/{project}/reports', { params: { path: { project } } })),
  reportFileUrl: (project: string, id: string, name: string) =>
    `/api/projects/${encodeURIComponent(project)}/reports/${encodeURIComponent(id)}/${name.split('/').map(encodeURIComponent).join('/')}`,
  exportUrl: (project: string, what: 'model' | 'results', revision: string | null, format?: 'json' | 'csv') => {
    const q = new URLSearchParams({ ...(revision ? { revision } : {}), ...(format ? { format } : {}) }).toString();
    return `/api/projects/${encodeURIComponent(project)}/export/${what}${q ? `?${q}` : ''}`;
  },

  // --- studies: Monte Carlo / sweep experiments and optimisations (docs/modules/mc-optimisation.md)
  listExperiments: (project: string) => call(http.GET('/api/projects/{project}/experiments', { params: { path: { project } } })),
  /** Store a definition (the service validates it: 422 with `details` locations on errors). */
  defineExperiment: (project: string, definition: Record<string, unknown>) =>
    call(http.POST('/api/projects/{project}/experiments', { params: { path: { project } }, body: definition })),
  getExperiment: (project: string, experiment: string) =>
    call(http.GET('/api/projects/{project}/experiments/{experiment}', { params: { path: { project, experiment } } })),
  /** Run every case: 202 with a job of kind `experiment` (never sends `override_budget`). */
  runExperiment: (project: string, experiment: string) =>
    call(http.POST('/api/projects/{project}/experiments/{experiment}/runs', { params: { path: { project, experiment } } })),
  /** Statistics of a finished random-mode run, recomputed at another confidence or other quantiles. */
  experimentStatistics: (project: string, experiment: string, opts: { confidence?: number | null; quantiles?: number[] | null } = {}) =>
    call(
      http.GET('/api/projects/{project}/experiments/{experiment}/statistics', {
        params: {
          path: { project, experiment },
          query: { ...(opts.confidence != null ? { confidence: opts.confidence } : {}), ...(opts.quantiles?.length ? { quantiles: opts.quantiles } : {}) },
        },
      }),
    ),
  experimentExportUrl: (project: string, experiment: string, format: 'json' | 'csv') =>
    `/api/projects/${encodeURIComponent(project)}/experiments/${encodeURIComponent(experiment)}/export?format=${format}`,
  listOptimisations: (project: string) => call(http.GET('/api/projects/{project}/optimisations', { params: { path: { project } } })),
  defineOptimisation: (project: string, definition: Record<string, unknown>) =>
    call(http.POST('/api/projects/{project}/optimisations', { params: { path: { project } }, body: definition })),
  getOptimisation: (project: string, optimisation: string) =>
    call(http.GET('/api/projects/{project}/optimisations/{optimisation}', { params: { path: { project, optimisation } } })),
  /** Run the study: 202 with a job of kind `optimisation`; never writes a revision. */
  runOptimisation: (project: string, optimisation: string) =>
    call(http.POST('/api/projects/{project}/optimisations/{optimisation}/runs', { params: { path: { project, optimisation } } })),
  /** Offer the optimum of the last finished run as a draft revision (the head never moves). */
  proposeOptimum: (project: string, optimisation: string, message: string | null) =>
    call(
      http.POST('/api/projects/{project}/optimisations/{optimisation}/draft', {
        params: { path: { project, optimisation } },
        body: message ? { message } : {},
      }),
    ),

  /**
   * Capability discovery for routes this client does not know at compile time (e.g. the
   * geometry mesh, delivered by the geometry module): reads the live service's OpenAPI
   * document and returns the GET path template matching `test`, or null if none exists.
   */
  findRoute: async (test: (path: string) => boolean): Promise<string | null> => {
    const r = await rawFetch('/openapi.json');
    if (!r.ok) throw new ApiError(r.status, `cannot read the service OpenAPI document (HTTP ${r.status})`, null);
    const doc = (await r.json()) as { paths?: Record<string, Record<string, unknown>> };
    return Object.entries(doc.paths ?? {}).find(([p, ops]) => 'get' in ops && test(p))?.[0] ?? null;
  },
  /** GET a discovered route template (`{project}` substituted, revision as a query parameter). */
  getDiscovered: async (template: string, project: string, revision: string | null): Promise<unknown> => {
    const url = template.replace('{project}', encodeURIComponent(project)) + (revision ? `?revision=${encodeURIComponent(revision)}` : '');
    const r = await rawFetch(url);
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

  /** Providers found on this machine (the service re-probes with cached results). */
  assistantStatus: () => call(http.GET('/api/assistant')),
  /** Re-scan: login-shell PATH and each CLI's sign-in check (local only). */
  assistantRefresh: () => call(http.POST('/api/assistant/providers/refresh')),
  assistantSettings: (body: AssistantSettings) => call(http.PUT('/api/assistant/settings', { body })),
  /** One-time consent to a partially restricted provider, for the binary the panel showed. */
  assistantConsent: (provider: string, installId: string) =>
    call(http.POST('/api/assistant/providers/{provider}/consent', { params: { path: { provider } }, body: { install_id: installId } })),
  assistantWithdrawConsent: (provider: string) =>
    call(http.DELETE('/api/assistant/providers/{provider}/consent', { params: { path: { provider } } })),
  /** One agent turn; events stream to `onEvent` until `done`. */
  assistantChat: (body: AssistantChatRequest, onEvent: (e: ChatEvent) => void, signal?: AbortSignal) =>
    streamNdjson('/api/assistant/chat', body, onEvent, signal),
  assistantSession: (id: string) => call(http.GET('/api/assistant/sessions/{session}', { params: { path: { session: id } } })),
  assistantCancel: (id: string) => call(http.POST('/api/assistant/sessions/{session}/cancel', { params: { path: { session: id } } })),
  assistantUndo: (id: string) => call(http.POST('/api/assistant/sessions/{session}/undo', { params: { path: { session: id } } })),
  assistantDeleteCreated: (id: string, projects: string[]) =>
    call(http.POST('/api/assistant/sessions/{session}/delete-created', { params: { path: { session: id } }, body: { projects } })),
};

/** Same-origin JSON POST whose response is NDJSON, read as it arrives (see "Transport seams"). */
async function streamNdjson(url: string, body: unknown, onEvent: (e: ChatEvent) => void, signal?: AbortSignal): Promise<void> {
  let r: Response;
  try {
    r = await fetch(url, { method: 'POST', headers: { ...authHeaders(), 'Content-Type': 'application/json' }, body: JSON.stringify(body), signal });
  } catch (e) {
    if (e instanceof DOMException && e.name === 'AbortError') throw e;
    throw new ApiError(0, `API unreachable (${e instanceof Error ? e.message : String(e)})`, null);
  }
  if (r.status === 401) markUnauthorized();
  if (!r.ok || !r.body) {
    const text = await r.text();
    let parsed: unknown = text;
    try {
      parsed = JSON.parse(text);
    } catch {
      /* keep text */
    }
    throw new ApiError(r.status, messageOf(r.status, parsed), parsed);
  }
  const reader = r.body.getReader();
  const dec = new TextDecoder();
  const parser = ndjsonParser((v) => onEvent(v as ChatEvent));
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    parser.push(dec.decode(value, { stream: true }));
  }
  parser.push(dec.decode());
  parser.end();
}

/**
 * Poll a background job (`GET /api/runs/{id}`) until it leaves `running`. The interval starts
 * at `minMs` and doubles up to `maxMs`. Rejects with an `AbortError` DOMException when `signal`
 * aborts (the job itself keeps running on the service; cancel it with `api.cancelRun`).
 */
export async function pollJob(
  id: string,
  opts: { signal?: AbortSignal; onProgress?: (job: RunInfoT) => void; minMs?: number; maxMs?: number } = {},
): Promise<RunInfoT> {
  const { signal, onProgress, minMs = 250, maxMs = 2000 } = opts;
  let delay = minMs;
  for (;;) {
    signal?.throwIfAborted();
    const job = await api.getRun(id);
    signal?.throwIfAborted();
    if (job.state !== 'running') return job;
    onProgress?.(job);
    await new Promise<void>((resolve, reject) => {
      const t = setTimeout(() => {
        signal?.removeEventListener('abort', onAbort);
        resolve();
      }, delay);
      const onAbort = () => {
        clearTimeout(t);
        reject(signal?.reason instanceof Error ? signal.reason : new DOMException('aborted', 'AbortError'));
      };
      signal?.addEventListener('abort', onAbort, { once: true });
    });
    delay = Math.min(maxMs, delay * 2);
  }
}
type RunInfoT = Awaited<ReturnType<typeof api.getRun>>;

/** WebSocket URL of the event stream (same origin; proxied in dev). See "Transport seams". */
export function eventsUrl(since: number): string {
  const proto = location.protocol === 'https:' ? 'wss' : 'ws';
  return `${proto}://${location.host}/api/events?since=${since}`;
}
