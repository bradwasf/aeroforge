# AeroForge HTTP API

`aeroforge-server` (install extra `server`) serves a local, single-user API on
**127.0.0.1:47610**. It never binds any other interface. It refuses to start if the port is in use.

```
uv sync --extra server
uv run aeroforge-server [--home DIR] [--port 47610] [--workers N]
curl http://127.0.0.1:47610/api/health
```

- The machine-readable contract is [`schemas/openapi.json`](../schemas/openapi.json). Regenerate it with `uv run python -m aeroforge.server.openapi`; a test fails if it is stale. The live server also serves `/openapi.json` and `/docs`.
- CORS allows only the web IDE origins `http://127.0.0.1:47611` and `http://localhost:47611`. The WebSocket also rejects any other `Origin`.

## Conventions
- **Identity:** every request acts as the verified human session of the OS user running the server, minted at start-up. Request bodies never carry an author. AI agents do not use these endpoints: the built-in assistant and MCP go through the agent tool gateway ([mcp.md](mcp.md)).
- **Errors:** `{"error": {"code", "message", "details"}}`. The status-to-code mapping is:

  | Status | Code |
  |---|---|
  | 403 | `permission_denied` |
  | 404 | `not_found` |
  | 409 | `conflict` / `over_budget` |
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
| GET | `…/compliance?revision` | requirements and constraints: met, violated or indeterminate within uncertainty |
| GET / POST | `…/experiments`; GET `…/experiments/{e}` | define and list sweeps |
| POST | `…/experiments/{e}/runs?override_budget` | run a sweep → 202 job |
| GET | `…/experiments/{e}/export?format=json\|csv\|parquet` | experiment table |
| GET | `…/export/model`, `…/export/results?format` | downloads (Parquet needs extra `io`; without it the response is 503) |
| POST | `…/reports` | generate a report `{revision?, compare_to?}` → 202 job; `result` = `{id, files, content_sha256, …}` |
| GET | `…/reports`, `…/reports/{id}/{file}` | list reports; fetch an allow-listed file |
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

## Events (`/api/events`)
On connect, the server replays events with `seq > since` and then sends `{"type": "subscribed", "seq"}`. Every event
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
`aeroforge [--home DIR] [--json] <command>` acts as the OS user's human session. The commands are:
- `init`, `list`, `status`, `results`, `check`, `diff`, `export`, `approve`;
- `estimate`, and `run [--override-budget]` (Ctrl-C cancels the run);
- `report`;
- `settings [--max-workers N] [--memory-budget 8GiB|none]`.

It exits with 0 on success, 1 for a failed or incomplete run, and 2 for a service error.
