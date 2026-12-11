# AeroForge HTTP API

`aeroforge-server` (install extra `server`) serves a local, single-user API on
**127.0.0.1:47610**. It never binds any other interface.

```
uv sync --extra server
uv run aeroforge-server [--home DIR] [--port 47610] [--workers N] [--max-body-bytes N] [--state-dir DIR]
curl http://127.0.0.1:47610/api/health                                   # public
curl -H "Authorization: Bearer $(cat "<state dir>/server/api-token-47610")" \
     http://127.0.0.1:47610/api/projects                                # everything else
```

- At start-up the server prints a one-time **launch URL** for the web IDE and the path of the **token file** (see [Authentication](#authentication)). Both carry the secret: do not paste them into chats, issues or logs.
- **Port in use.** The server binds the port itself before anything else and exits with `aeroforge-server: 127.0.0.1:<port> is already in use by another listener` (exit code 1) only if another socket is really listening there. On macOS and Linux it sets `SO_REUSEADDR` (as uvicorn does), so connections left in `TIME_WAIT` by a previous server never block a restart; `SO_REUSEPORT` is never used, so two servers can never share the port. On **Windows** the socket uses `SO_EXCLUSIVEADDRUSE` instead (there `SO_REUSEADDR` would let another process take over the port); Windows may then refuse a restart until the previous server's connections have left `TIME_WAIT` (up to a few minutes). The Windows path is not tested yet.
- The machine-readable contract is [`schemas/openapi.json`](../schemas/openapi.json), including the `apiToken` bearer security scheme. Regenerate it with `uv run python -m aeroforge.server.openapi`; a test fails if it is stale. The live server also serves `/openapi.json` and `/docs` (Swagger UI: use **Authorize** with the token).
- CORS allows only the web IDE origins `http://127.0.0.1:47611` and `http://localhost:47611`, with the `Authorization` and `Content-Type` request headers and no credentials (cookies are never used).

## Authentication
The API is reachable by every local process of every OS user, and by every web page in the user's browser. Every request passes these checks, in this order (pure ASGI middleware `aeroforge.server.security.LocalApiGuard`):

| Check | Rule | Refusal |
|---|---|---|
| **Host** (DNS rebinding) | exactly one `Host`, equal (case-insensitive) to `127.0.0.1:<port>`, `localhost:<port>` or `[::1]:<port>` for the configured port, or to a UI origin's host (`127.0.0.1:47611`, `localhost:47611`, because the web IDE's dev server proxies `/api` with the browser's `Host`). Applies to HTTP and the WebSocket, public paths included. | 421 `bad_host` (400 if `Host` is missing or repeated) |
| **Body size** | a declared `Content-Length` above `--max-body-bytes` (default **10 MiB** = 10485760 B) is refused at once; a streamed body is counted after the Origin and token checks below, so an unauthenticated client never makes the server read its body | 413 `payload_too_large` |
| **Origin** (CSRF, cross-site WebSocket) | if `Origin` is present it must be one of the UI origins exactly; `null` and look-alikes are refused. A request **without** `Origin` (CLI, curl, scripts) is accepted only with a valid token. | 403 `forbidden_origin` |
| **Token** (other local users and processes) | `Authorization: Bearer <token>`, compared in constant time (`hmac.compare_digest`). Never accepted in a query string or a cookie. | 401 `unauthorized` with `WWW-Authenticate: Bearer` |
| **JSON only** | a non-empty request body must be `Content-Type: application/json` (parameters such as `charset` allowed) | 415 `unsupported_media_type` |

Public paths (no token, no Origin check, still Host-checked, `GET` only): `/api/health`, `/openapi.json`, `/docs`, `/redoc`. They hold no project data. CORS preflights (`OPTIONS`) are answered by the CORS layer.

**The token.** `aeroforge-server` mints a new token at every start with `secrets.token_urlsafe(32)` (256 bits). It writes it to `<state dir>/server/api-token-<port>`:
- The file is created with `os.open(…, O_CREAT | O_EXCL | O_NOFOLLOW, 0o600)` after removing any previous file, so it is owner-only from the moment it exists and never written through a planted symlink. The `server` directory is made 0700. The file is deleted at shutdown.
- `<state dir>` is `$AEROFORGE_STATE_DIR` if set, else `~/Library/Application Support/AeroForge` (macOS), `$XDG_STATE_HOME/aeroforge` or `~/.local/state/aeroforge` (Linux), `%LOCALAPPDATA%\AeroForge` (Windows). It is per user and deliberately **not** the project home, so no agent tool ever returns its path.
- **Windows:** POSIX mode bits are not enforced; the file relies on the per-user ACL of `%LOCALAPPDATA%` (by default readable only by the user, administrators and SYSTEM). Do not point `AEROFORGE_STATE_DIR` at a shared directory on Windows.
- Readers: `aeroforge ui` (below) and `aeroforge.server.security.read_token(port)`, which refuses inside AI-agent processes and, on POSIX, refuses a file not owned by the user or readable by others. AI agents (MCP, the built-in assistant) never receive the token ([mcp.md](mcp.md)).

**Errors** from these checks use the normal error body `{"error": {"code", "message", "details": null}}`.

### Web UI token bootstrap (to implement on `feat/web`)
The server prints the launch URL `http://127.0.0.1:47611/#token=<token>`, and `aeroforge ui` opens it. The token is in the URL **fragment**, which browsers never send to any server (not to the UI dev server, not in `Referer`). The UI must:
1. **At start-up, before any API call**, read `location.hash`. If it holds `token=…`, store the value in `sessionStorage` under `aeroforge.apiToken`, then remove it from the address bar and history with `history.replaceState(null, "", location.pathname + location.search)`. Never put the token in a query string, `localStorage`, a cookie, logs, telemetry or error reports.
2. Send `Authorization: Bearer <token>` on **every** `/api` request (openapi-fetch: a request middleware). `/api/health` and `/openapi.json` work without it.
3. Open the WebSocket with **two subprotocols**: `new WebSocket(url, ["aeroforge.v1", "aeroforge.token." + token])`. The server selects `aeroforge.v1` (browsers require one offered protocol to be selected). Keep the URL free of the token.
4. On **401** (no token, a new server start, or a new tab: `sessionStorage` is per tab), show a blocking message: "Open the link printed by `aeroforge-server`, or run `aeroforge ui`." Do not retry in a loop.
5. Report files need the token too, so they cannot be linked or framed directly. Fetch `report.html` with the header and show it in `<iframe sandbox srcdoc=…>` (no `allow-scripts`, no `allow-same-origin`), or offer it as a download from a `blob:` URL. Plots are inlined in the HTML, so the sandbox needs nothing else.

Minimal client snippet:
```ts
// api/auth.ts
const KEY = 'aeroforge.apiToken';
export function bootstrapToken(): string | null {
  const m = /(?:^#|&)token=([A-Za-z0-9_-]+)/.exec(location.hash);
  if (m) {
    sessionStorage.setItem(KEY, m[1]);
    history.replaceState(null, '', location.pathname + location.search);
  }
  return sessionStorage.getItem(KEY);
}
// HTTP (openapi-fetch)
http.use({ onRequest({ request }) {
  const t = sessionStorage.getItem(KEY);
  if (t) request.headers.set('Authorization', `Bearer ${t}`);
  return request;
} });
// WebSocket
const t = sessionStorage.getItem(KEY) ?? '';
const sock = new WebSocket(eventsUrl(since), ['aeroforge.v1', `aeroforge.token.${t}`]);
```
The vite dev proxy (`changeOrigin: false`) needs no change: it forwards `Host`, `Origin`, `Authorization` and `Sec-WebSocket-Protocol` unchanged.

Non-browser clients send the token as `Authorization: Bearer …` (the WebSocket accepts that header too) and normally send no `Origin`.

## Conventions
- **Identity:** every authenticated request acts as the verified human session of the OS user running the server, minted at start-up. Request bodies never carry an author. AI agents do not use these endpoints: the built-in assistant and MCP go through the agent tool gateway ([mcp.md](mcp.md)).
- **Errors:** `{"error": {"code", "message", "details"}}`. The status-to-code mapping is:

  | Status | Code |
  |---|---|
  | 400 | `bad_host` (missing/repeated `Host`), `bad_request` |
  | 401 | `unauthorized` (missing or wrong token) |
  | 403 | `forbidden_origin`, `permission_denied` |
  | 404 | `not_found` |
  | 409 | `conflict` / `over_budget` |
  | 413 | `payload_too_large` |
  | 415 | `unsupported_media_type` |
  | 421 | `bad_host` |
  | 422 | `invalid_request`, or FastAPI validation |
  | 503 | `unavailable` |
- **Revisions:** `?revision=` accepts `head` (the default), a full id, or a unique prefix of 8 or more hex characters.
- **Numbers:** SI values with `unit` and `provenance`. Error bars (`numerical_error`, `model_uncertainty`, `total_uncertainty`, `uncertainty_status`) use `null` for unquantified. `validity` is `validated` or `unvalidated`. Resource estimates use units `s` and `B`.
- **Long work never blocks a request:** `POST …/runs`, `POST …/experiments/{id}/runs` and `POST …/reports` return **202** with a job (`RunInfo`):
  - Progress streams on `/api/events`.
  - Poll with `GET /api/runs/{id}`.
  - Cancel with `POST /api/runs/{id}/cancel`.
  - When the job completes, its `result` holds the outcome.

## Endpoints
| Method | Path | Purpose |
|---|---|---|
| GET | `/api/health` | status, version, home, counts of node types, templates and solvers, plugin problems |
| GET | `/api/session` | `{user, kind: "human"}` |
| GET / PUT | `/api/settings` | execution settings `{execution: {max_workers, memory_budget_bytes}}` and `hardware` (CPU count, physical memory, with their sources) |
| GET | `/api/solvers`, `/api/node-types`, `/api/graph-templates` | registries (availability, manifests, output units) |
| GET / POST | `/api/projects` | list projects; create `{name, id?, model?, template?, message?}` |
| GET | `/api/projects/{p}` | summary, head and graph summary |
| GET | `…/model?revision&path` | canonical model plus `units` (JSON pointer → unit) and `provenance` |
| GET | `…/requirements`, `…/revisions`, `…/history`, `…/revisions/{r}` | revisions and traceability |
| POST | `…/changes` | edits `[{op, path, value}]` (values may carry units, for example `"36 ft"`) → new revision |
| POST | `…/revisions` | import a full model as a new revision |
| POST | `…/revisions/{r}/approve` | human approval `{note, set_head, force}` |
| PUT | `…/head` | move the head `{revision}` |
| GET | `…/compare?a&b` | diff, invalidated analyses, result deltas, constraint deltas |
| POST | `…/impact` | which analyses edits would invalidate, and why (stores nothing) |
| GET / PUT | `…/graph`; POST `…/graph/template` | analysis graph definition |
| GET | `…/graph/status?revision` | node states (fresh, stale, failed, blocked, unavailable) with reasons |
| POST | `…/estimate` | pre-run resource estimate `{revision?, targets?}` (see below) |
| POST / GET | `…/runs` | start a run `{revision?, targets?, override_budget?}` → 202 job; list runs |
| GET | `/api/runs/{id}`; POST `/api/runs/{id}/cancel` | job status and cancellation (all job kinds) |
| GET | `…/results?revision&nodes` | fresh results with quantities, error bars, solver, input hash and seed |
| GET | `…/compliance?revision` | requirements and constraints: met, violated or indeterminate within uncertainty (see [Compliance](#compliance-d-015)) |
| GET / POST | `…/experiments`; GET `…/experiments/{e}` | define and list sweeps |
| POST | `…/experiments/{e}/runs?override_budget` | run a sweep → 202 job |
| GET | `…/experiments/{e}/export?format=json\|csv\|parquet` | experiment table |
| GET | `…/export/model`, `…/export/results?format` | downloads (Parquet needs extra `io`; without it the response is 503) |
| POST | `…/reports` | generate a report `{revision?, compare_to?}` → 202 job; `result` = `{id, files, content_sha256, …}` |
| GET | `…/reports`, `…/reports/{id}/{file}` | list reports; fetch an allow-listed file (served with `Content-Security-Policy: sandbox; default-src 'none'; img-src data:; style-src 'unsafe-inline'; …` and `X-Content-Type-Options: nosniff`) |
| GET | `/api/assistant`; POST `/api/assistant/chat` | assistant status; chat (503 unless enabled) |
| WS | `/api/events?project&since` | event stream |

(`…` = `/api/projects/{p}`.)

## Pre-run estimates and budgets
`POST …/estimate` returns one entry per selected node: `will_run`, then `estimate` (`cpu_seconds`, `peak_memory_bytes`,
`disk_bytes`, `parallel_efficiency`, each `{value, unit, provenance, basis}`) or `null` with a
`reason` that starts `no estimate available`. It also returns `totals`:
- `budget_status` is `no_budget`, `within`, `incomplete` or `exceeds`.
- `peak_memory_bound_bytes` is the sum of the `max_workers` largest peaks.
- `nodes_without_estimate` lists the nodes that could not be estimated.

A run whose estimate exceeds `memory_budget_bytes` is refused with 409 `over_budget`, whose `details.estimate` holds the estimate. Passing `override_budget: true` starts it anyway, and the job records `budget_overridden`. Change the budget with:
```
PUT /api/settings  {"execution": {"max_workers": 8, "memory_budget_bytes": 8589934592}}
PUT /api/settings  {"execution": {"memory_budget_bytes": null}}     # no budget
```

## Compliance (D-015)
Each constraint input `x_i ± u_i` (`total_uncertainty`) spans the interval `[x_i − u_i, x_i + u_i]`. The expression is evaluated with **interval arithmetic** over that box (exact rational endpoints, outward rounding where an operation is not exact; `abs`, even powers and division handled exactly; Moore, Kearfott & Cloud, *Introduction to Interval Analysis*, SIAM 2009). The result encloses every value the expression can take. It may be wider than the true range, never narrower.
- `status`: `met` if the whole margin enclosure is ≥ 0, `violated` if it is entirely < 0, otherwise `indeterminate`. A division by an interval containing 0, `sqrt` of an interval reaching below 0, or a non-integer power of an interval reaching 0 gives `indeterminate` with a `reason`, never `met`.
- `method`: `interval_arithmetic`, or `nominal` when some input is unquantified (`basis: nominal_only`).
- `value` / `margin`: `{value (nominal), interval: [lo, hi], uncertainty, unit, provenance, validity}`. `uncertainty` is the half-width of the smallest interval centred on the nominal value that contains the enclosure; `interval` and `uncertainty` are `null` when unquantified or unbounded.
- `linearised_estimate`: `{uncertainty, unit, label}`, the first-order secant estimate, shown for information only. It is **not a bound** and never decides a status.
- **Units:** the expression is dimension-checked through the whole tree (`+`, `−`, `min`, `max` need equal dimensions; `×`, `÷`, constant powers and `sqrt` combine them; bare numbers are SI values). An inconsistent expression, or one whose unit differs from the bound's, gives `status: error` with a `unit mismatch …` reason.
- **Limits:** a constraint expression is refused at validation time (`422 invalid_request` on create, change or import) if it is longer than 2000 characters, nests deeper than 64 levels or has more than 400 syntax nodes.

## Events (`/api/events`)
Connect with the token as a subprotocol (see [Authentication](#authentication)); the server selects `aeroforge.v1`. On connect, the server replays events with `seq > since` and then sends `{"type": "subscribed", "seq"}`. Every event
is `{seq, ts, type, project, run_id, data}`. The types are:

| Type | Data |
|---|---|
| `run.started`, `run.completed`, `run.failed`, `run.cancelled`, `run.error` | job lifecycle |
| `graph.started`, `graph.cached`, `graph.finished`, `graph.failed`, `graph.blocked`, `graph.cancelled`, `graph.unavailable`, `graph.stale` | `{node, key, detail, done, total, revision}` |
| `experiment.*`, `experiment.case` | experiment jobs |
| `report.*`, `report.progress` (`{stage}`), `report.generated` | report jobs |
| `project.created`, `revision.created`, `revision.approved`, `head.moved`, `graph.changed`, `settings.updated` | state changes |

The server needs a WebSocket implementation: the `server` extra includes `websockets`.

## CLI (`aeroforge`)
`aeroforge [--home DIR] [--json] <command>` acts in-process as the OS user's human session (it does not use HTTP, so it needs no token). The commands are:
- `init`, `list`, `status`, `results`, `check`, `diff`, `export`, `approve`;
- `estimate`, and `run [--override-budget]` (Ctrl-C cancels the run);
- `report`;
- `settings [--max-workers N] [--memory-budget 8GiB|none]`;
- `ui [--port 47610] [--state-dir DIR]`: reads the running server's token file and opens the web IDE signed in. The browser is pointed at an owner-only local redirect page (`<state dir>/server/open-ui-<port>.html`), never at the token URL itself, because other users can read process command lines.

It exits with 0 on success, 1 for a failed or incomplete run, and 2 for a service error or a usage error (for example a malformed `--memory-budget`).
