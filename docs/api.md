# AeroForge HTTP API

`aeroforge-server` (install extra `server`) serves a local, single-user API on
**127.0.0.1:47610**. It never binds any other interface.

```
uv sync --extra server
uv run aeroforge-server [--home DIR] [--port 47610] [--workers N (1–256)] [--max-body-bytes N] [--state-dir DIR]
                        [--ui-origin ORIGIN ...] [--ui-dir web/dist | --no-serve-ui]
curl http://127.0.0.1:47610/api/health                                   # public
curl -H "Authorization: Bearer $(cat "<state dir>/server/api-token-47610")" \
     http://127.0.0.1:47610/api/projects                                # everything else
```

- At start-up the server publishes a **launch URL** for the web IDE and prints the path of the **token file** (see [Authentication](#authentication)). The URL holds a single-use launch code that expires after 5 minutes. It never holds the token. Nothing the server prints or logs contains the token.
  - When stdout is a **terminal**, the URL is printed.
  - Otherwise (a log file, a pipe, a supervisor) the URL is **not printed**: a log gets the launcher's umask, often 0644, so other users could read a live code from it. The server writes the URL to the owner-only file `<state dir>/server/launch-url-<port>` (0600 in the 0700 state directory, created with `O_EXCL | O_NOFOLLOW` after removing whatever was there, deleted at shutdown while it is still this server's file) and prints only that path. `aeroforge ui` works in both cases.
- **Port in use.** The server binds the port itself before anything else and exits with `aeroforge-server: 127.0.0.1:<port> is already in use by another listener` (exit code 5, so the desktop app knows to try another free port) only if another socket is really listening there. On macOS and Linux it sets `SO_REUSEADDR` (as uvicorn does), so connections left in `TIME_WAIT` by a previous server never block a restart; `SO_REUSEPORT` is never used, so two servers can never share the port. On **Windows** the socket uses `SO_EXCLUSIVEADDRUSE` instead (there `SO_REUSEADDR` would let another process take over the port).
- **Supervised mode (`--exit-with-parent-pipe`, opt-in; the desktop app passes it).** The server shuts down gracefully (cleanup included: token, launch-link, origin and redirect files) when its stdin reaches end-of-file, which happens when the supervising parent exits for any reason, including SIGKILL or a crash, because the parent holds the pipe's only write end. A watchdog thread also checks the parent process (POSIX: `getppid()` changes; Windows: a handle to the parent opened at start-up becomes signalled); it is armed first thing at start-up, and `--parent-pid <pid>` (the desktop app passes its own) lets it notice a parent that died while the server was still starting. Every shutdown (signal, end-of-file, dead parent) waits at most `SHUTDOWN_GRACE_S` = 10 s for open connections and tasks (uvicorn `timeout_graceful_shutdown`), then cancels them and exits; the cleanup runs either way and removes only the files this server wrote, so a newer server's files on the same port survive. Without the flag stdin is never read. Code: `aeroforge.server.parent_watch`.
  - **Reaper (macOS and Linux).** The watchdog runs on Python threads, which a node stuck in a C call that holds the GIL would stop. So the server also starts a small reaper process (its own interpreter, so not blocked by that lock; its command line does not contain `aeroforge.server.cli`). It watches the same pipe and, if the server is still running `REAPER_BOUND_S` = `SHUTDOWN_GRACE_S` + 1.5 = 11.5 s after the parent is gone, kills it with SIGKILL. A server that can run always ends within its 10 s bound first. The reaper exits as soon as the server does. On **Windows** there is no reaper: the 10 s bound holds only for nodes that release the GIL.
  - **Ready line.** Once its token file is written, the server prints one line on stdout: `aeroforge-server: ready pid=<pid> token-sha256=<first 16 hex digits of the SHA-256 of the token>` (never the token itself). The desktop shell reads it from its own child's stdout pipe and takes the token file only when the PID is its child's and the file holds a token with that digest, so it never adopts another process's service or token.
- **Running jobs at shutdown.** Every shutdown first cancels the running jobs (each job's cancel event; nodes stop at their next cancellation check, and process nodes are killed) and refuses new ones. The server then waits for them, together with the connections, until `SHUTDOWN_GRACE_S` = 10 s after the shutdown began. A node that ignores cancellation does not hold the process: after the bound the server prints `… did not stop within 10 s; exiting without them` and exits with code 1, its cleanup already done.
- **One service per home.** The server holds an exclusive lock on `<home>.lock`, a file beside the home directory (not inside it), from start-up until the process ends; the OS releases it even on SIGKILL or a crash. On macOS and Linux it also locks the home directory itself, so deleting `<home>.lock` does not let a second server in; on Windows an open lock file cannot be deleted. `<home>.lock` is never followed if it is a symlink.
  - **When a lock cannot be taken.** If only one of the two can be taken (a parent directory that is not writable, such as a home at a volume root; a symlink at `<home>.lock`), the other still keeps a second server out, and the server prints `aeroforge-server: note: <reason>; the other home lock is held`. Homes on read-only volumes are locked through the directory. If neither can be taken (a filesystem without lock support, `ENOTSUP`/`ENOLCK`), the server prints one line, `aeroforge-server: warning: no lock can be taken on the AeroForge home (<reason>); serving without the one-service-per-home check`, and serves as it did before the lock existed (no traceback, no new exit code). `aeroforge-datastore migrate`/`restore` print a similar warning and continue. The desktop app's own home (`<app data>/home`) always supports locks. A second server on the same home waits up to `--home-lock-wait` seconds (default `SHUTDOWN_GRACE_S` + 10 = 20 s, so a predecessor still shutting down can finish), printing `waiting up to … for the AeroForge home …`, and otherwise exits with code 4: `the AeroForge home <path> is in use by another AeroForge service (PID <n>); stop it first`. In supervised mode it stops waiting as soon as its parent is gone. `aeroforge-datastore migrate` and `restore` take the same lock (they wait up to 20 s, then exit 4 with `{"ok": false, "error": "home_in_use"}`). **A holder that reports progress is waited for longer (issue #152).** `migrate` and `restore` report their progress in `<home>.lock.activity` while they hold the lock: a counter that advances only when the work makes progress (each file, and each 4 MiB of a large file), with what they do, e.g. `restoring backup: 1200 of 20000 files` (written after progress, at most every 2 s). A server or datastore command waiting for the lock keeps waiting past its 20 s while that holder is alive and its work makes progress, for at most an hour in all. **Stale** means no progress for 120 s (`PROGRESS_STALE_S`): a holder whose process is alive but whose work is stuck (a dead network share, a hung disk) is then given up on with exit 4. A holder that is gone is given up on at once (a killed holder's lock is freed by the OS, so the waiter goes ahead). The activity file is only a hint, never a lock, and is read only if it is a small regular file (not a symlink, FIFO or device, at most 4 KiB). While waiting, the datastore prints `aeroforge-datastore: waiting: <progress> (PID <n>)` to stderr for each report (the desktop app shows it in its starting window; a closed stderr never stops the datastore) and the server prints `aeroforge-server: still waiting: …` at most every 10 s. The `home_in_use` result then names what the holder was doing (`"activity": {"kind": "restore", "progress": …, "state": "running"|"stale"}`; `null` for a holder that reports nothing, such as a running service, which still gets the 20 s only). Code: `aeroforge.service.home_lock`.
- The machine-readable contract is [`schemas/openapi.json`](../schemas/openapi.json), including the `apiToken` bearer security scheme. Regenerate it with `uv run python -m aeroforge.server.openapi`; a test fails if it is stale. The live server also serves `/openapi.json`. FastAPI's Swagger UI and ReDoc pages (`/docs`, `/redoc`) are **disabled**, because their defaults load unpinned JavaScript from a CDN, without SRI, onto the API origin, where a user would paste the token. To browse the API, open `schemas/openapi.json` in any OpenAPI viewer you trust, and call it with `curl` and the token file (above).
- CORS allows only the web IDE origins, with the `Authorization` and `Content-Type` request headers and no credentials (cookies are never used). The UI origins default to `http://127.0.0.1:47611` and `http://localhost:47611` in dev mode. A server that serves its own UI accepts only its own origin unless `--ui-origin` is given.
- **UI origins (`--ui-origin`, repeatable).** These replace the defaults, for example for a UI dev server on another port: `--ui-origin http://127.0.0.1:5173`. They apply everywhere an origin is checked:
  - CORS;
  - the Origin check of HTTP requests and of the `/api/events` WebSocket;
  - the `Host` allow-list.

  Each must be an exact loopback origin: `http(s)://`, host `127.0.0.1` (any `127.0.0.0/8` literal), `localhost` or `[::1]`, an explicit port written the way browsers serialise it (decimal, no leading zero: `:05173` is refused), and nothing else. Wildcards, paths, userinfo and non-loopback hosts are refused at start-up (`aeroforge.server.security.validate_ui_origin`), because a UI origin's host joins the `Host` allow-list and a non-loopback name would reopen DNS rebinding.
- **Served UI (`--ui-dir web/dist`).** The server serves the built web IDE from its own origin, `http://127.0.0.1:<port>` and `http://localhost:<port>`. Those origins become UI origins, and the first one becomes the launch origin. Without `--ui-origin` they are the only UI origins (the 47611 dev defaults are dropped).
  - **Checks (POSIX).** The served directory is checked and pinned (`aeroforge.server.uitree`): for the default `web/dist`, the tree must belong to the user and not be group- or world-writable, and its ancestors must belong to the user or root and not be writable by others unless sticky. An explicit `--ui-dir` (an installed bundle) and its ancestors may be writable only by the user, root, or whoever can already modify the server's code (`uitree.code_writers`). Each file is checked again before it is served (no symlink on the way, same rule; a path through a symlink gets 404). A replaced directory gets 503, an unsafe file 403. A `--ui-dir` that fails exits 2.
  - **Default.** Without `--ui-dir` and without `--ui-origin`, the server serves the source checkout's built UI (`<repo>/web/dist`, after `cd web && npm run build`) this way, if it exists and, on POSIX, the whole tree (no symlinks inside), `web/` and the checkout root belong to the user and are not group- or world-writable (`aeroforge.server.cli.default_ui_dir`); otherwise the server prints why and starts in dev mode. The launch link then targets a port the server itself holds. An installed wheel has no `web/dist`, so it starts in dev mode.
  - **Dev mode.** `--ui-origin` without `--ui-dir`, or `--no-serve-ui`, serves no UI: the launch link targets the first UI origin, a separate UI server such as Vite (see the residual risk in [web.md](modules/web.md#token-bootstrap)).
  - Static files are public (`GET`/`HEAD` of an origin-form path outside `/api`, still Host-checked). They hold no secrets. An absolute-form request target (`GET http://host/…`) is never public.
  - Everything under `/api` keeps every check.
  - Each file, and each static error response (404 for a missing file or a refused path), is sent with the headers below. `aeroforge.server.app.ui_csp` holds the CSP: the `web/csp.ts` build policy plus `frame-ancestors`, which a unit test keeps in step with that file.

    ```
    Content-Security-Policy: default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:;
      font-src 'self'; connect-src 'self' ws://<host>; manifest-src 'self'; object-src 'none';
      base-uri 'none'; form-action 'none'; frame-ancestors 'none'
    X-Content-Type-Options: nosniff
    Referrer-Policy: no-referrer
    Cross-Origin-Opener-Policy: same-origin
    ```

## Authentication
The API is reachable by every local process of every OS user, and by every web page in the user's browser. Every request passes these checks, in this order (pure ASGI middleware `aeroforge.server.security.LocalApiGuard`):

| Check | Rule | Refusal |
|---|---|---|
| **Host** (DNS rebinding) | exactly one `Host`, equal (case-insensitive) to `127.0.0.1:<port>`, `localhost:<port>` or `[::1]:<port>` for the configured port, or to a UI origin's host (`127.0.0.1:47611`, `localhost:47611`, because the web IDE's dev server proxies `/api` with the browser's `Host`). Applies to HTTP and the WebSocket, public paths included. | 421 `bad_host` (400 if `Host` is missing or repeated) |
| **Body size** | a declared `Content-Length` above `--max-body-bytes` (default **10 MiB** = 10485760 B) is refused at once; a streamed body is counted after the Origin and token checks below, so an unauthenticated client never makes the server read its body | 413 `payload_too_large` |
| **Origin** (CSRF, cross-site WebSocket) | if `Origin` is present it must be one of the UI origins exactly; `null` and look-alikes are refused. A request **without** `Origin` (CLI, curl, scripts) is accepted only with a valid token. | 403 `forbidden_origin` |
| **Token** (other local users and processes) | `Authorization: Bearer <token>`, compared in constant time (`hmac.compare_digest`). Never accepted in a query string or a cookie. The one exception is `POST /api/auth/exchange` (below), which needs no token but **requires** an `Origin` that is a UI origin. | 401 `unauthorized` with `WWW-Authenticate: Bearer` |
| **JSON only** | a non-empty request body must be `Content-Type: application/json` (parameters such as `charset` allowed) | 415 `unsupported_media_type` |

Public paths (no token, no Origin check, still Host-checked, `GET` only): `/api/health`, `/openapi.json`, and with `--ui-dir` every path outside `/api` (the static UI). `POST /api/auth/exchange` needs no token but does need a UI `Origin`. They hold no project data. CORS preflights (`OPTIONS`) are answered by the CORS layer.

**The token.** `aeroforge-server` mints a new token at every start with `secrets.token_urlsafe(32)` (256 bits). It writes it to `<state dir>/server/api-token-<port>`:
- The file is created with `os.open(…, O_CREAT | O_EXCL | O_NOFOLLOW, 0o600)` after removing any previous file, so it is owner-only from the moment it exists and never written through a planted symlink. The `server` directory is made 0700. The file is deleted at shutdown if it still holds this server's token (and is the file it wrote). At shutdown the server waits at most 10 s for open HTTP requests (`timeout_graceful_shutdown`); analysis, experiment and report jobs run on job threads, not in requests, so the limit does not cut them short. They do not outlive the process, though: when it exits, in-flight jobs are abandoned and after a restart their ids answer `404`. Results of nodes that finished before the exit are stored and reused by a re-run; nothing else of the job is.
- `<state dir>` is `$AEROFORGE_STATE_DIR` if set, else `~/Library/Application Support/AeroForge` (macOS), `$XDG_STATE_HOME/aeroforge` or `~/.local/state/aeroforge` (Linux), `%LOCALAPPDATA%\AeroForge` (Windows). It is per user and deliberately **not** the project home, so no agent tool ever returns its path.
- **Windows:** the token file is created with an access control list (DACL) that names only you, set as the file is created, and a `server` folder the server creates for it gets the same, inherited by its files. Clients that read it (`aeroforge ui`) refuse it unless you own it and its DACL lets no other account than you, `SYSTEM` and `Administrators` read, write, run or re-permission it (the Windows counterpart of the owner and mode 0600 check; `docs/execution/worker.md` gives the exact rule). `%LOCALAPPDATA%` is by default readable only by the user, administrators and SYSTEM; do not point `AEROFORGE_STATE_DIR` at a shared directory.
- Readers: `aeroforge ui` (below) and `aeroforge.server.security.read_token(port)`, which refuses inside AI-agent processes and, on POSIX, refuses a file not owned by the user or readable by others. AI agents (MCP, the built-in assistant) never receive the token ([mcp.md](mcp.md)).
- The token is never printed, logged or put in a URL. Browsers get it through a launch code (next section).

**Errors** from these checks use the normal error body `{"error": {"code", "message", "details": null}}`.

### Web UI token bootstrap (launch codes)
The design rationale is in [modules/web.md](modules/web.md#token-bootstrap).

| Endpoint | Auth | Result |
|---|---|---|
| `POST /api/auth/launch-code` | token | `{code, url, expires_in_s}`: a new launch code and the URL `<launch origin>/#launch=<code>` (for scripts and tests) |
| `POST /api/auth/exchange` `{"code"}` | **no token** if `Origin` is a UI origin (a foreign `Origin` → 403); without `Origin` the token is required, as everywhere (401) | `{"token"}`, or 401 `invalid_launch_code` |

Both responses carry `Cache-Control: no-store`.
- **Launch codes** (`aeroforge.server.security.mint_launch_code`, `LaunchCodes`):
  - A code is `base64url(expiry ‖ nonce ‖ HMAC-SHA256(K, context ‖ expiry ‖ nonce))`, with `K = HMAC-SHA256(token, "aeroforge-launch-code-v1")` and a 128-bit random nonce. It is 75 characters long.
  - Only a holder of the token can mint one, and a code does not reveal the token.
  - The server accepts each nonce **once**, and only while `now < expiry ≤ now + 300 s + 5 s`. A code expires after **300 s**, and a code minted for a longer life is refused.
  - *Once* holds across wall-clock steps. A used nonce is forgotten only when it is dead on **both** clocks: its wall-clock expiry has passed and 305 s have passed on the monotonic clock since its use. It is then put under a floor: every code whose expiry is at or below the floor is refused. A forward jump alone forgets nothing, and a later backward step cannot revive a forgotten code. Cost: if the wall clock is stepped back by `D > 300 s`, codes minted in the next `D − 300 s` are refused (run `aeroforge ui` again later, or restart the server).
  - A refused exchange (foreign Origin, no Origin) does not use up the code.
- **Who mints them.** The server mints one at start-up and publishes its URL (printed to a terminal, otherwise written to the owner-only `launch-url-<port>` file, see above). `aeroforge ui` mints one per call, **offline** from the token file, with no network client. It writes the redirect page from the launch origin the server records in `<state dir>/server/ui-origin-<port>` (owner-only, validated, removed at shutdown while it is still this server's file). Without a valid origin file it refuses (exit 2) instead of guessing an origin.
- **The launch origin.** It is the served UI (`--ui-dir`, or the default `web/dist`) if there is one, else the first UI origin.

The UI (`web/src/api/auth.ts`):
1. **At start-up, before any API call**, it reads `location.hash`, and on `hashchange` when a launch link is opened in a tab that is already loaded. It removes the fragment from the address bar and the history entry with `history.replaceState(null, "", location.pathname + location.search)`, before any request leaves the page. A legacy `#token=` fragment is stripped and ignored.
2. It sends `POST /api/auth/exchange {"code"}` same-origin, as JSON, with `credentials: "omit"` and `referrerPolicy: "no-referrer"`. It stores the token in `sessionStorage` under `aeroforge.apiToken`. Never in `localStorage`, a cookie, a URL or a log.
3. It sends `Authorization: Bearer <token>` on every `/api` request (an openapi-fetch middleware plus the raw-fetch seam).
4. It opens the WebSocket with `new WebSocket(url, ["aeroforge.v1", "aeroforge.token." + token])`. The server selects `aeroforge.v1`. The URL carries no token.
5. **On 401**, from any request, from an exchange, or from a WebSocket handshake that never opened (checked with `GET /api/session`), the UI does three things:
   - it forgets the token;
   - it unmounts the IDE;
   - it shows "Open the link printed by `aeroforge-server`, or run `aeroforge ui`".

   Nothing retries in a loop.
6. **Report and export files** are fetched with the header and saved from a `blob:` URL. `report.html` is not rendered inside the UI: an `about:srcdoc` or `blob:` document would inherit the UI's CSP, and that policy strips the report's inline styles. When the file is opened from disk, it enforces its own CSP meta tag (see `/reports` below).

The vite dev proxy (`changeOrigin: false`) forwards `Host`, `Origin`, `Authorization` and `Sec-WebSocket-Protocol` unchanged. Vite's own CORS is switched off (`server.cors: false`), so preflights reach the API, which grants them only to UI origins.

Non-browser clients send the token as `Authorization: Bearer …` (the WebSocket accepts that header too) and normally send no `Origin`.

## Conventions
- **Identity:** every authenticated request acts as the verified human session of the OS user running the server, minted at start-up. Request bodies never carry an author. AI agents do not use these endpoints: the built-in assistant and MCP go through the agent tool gateway ([mcp.md](mcp.md)).
- **HEAD** is served wherever GET is under `/api` (RFC 9110 section 9.1): the same status and header fields as the GET, with no content.
- **Errors:** `{"error": {"code", "message", "details"}}`, for every path under `/api`: a route's own errors and the router's (a path no route serves, a method it does not route). Only 422 from request validation keeps FastAPI's format (see the table). The status-to-code mapping is:

  | Status | Code |
  |---|---|
  | 400 | `bad_host` (missing/repeated `Host`), `bad_request` |
  | 401 | `unauthorized` (missing or wrong token) |
  | 403 | `forbidden_origin`, `permission_denied`, `path_not_allowed` (a server-side file path in an import request: HTTP callers send content only) |
  | 404 | `not_found` (also a path under `/api` that no route serves) |
  | 405 | `method_not_allowed` (a method the path is not served with; `Allow` lists every method some route serves at that path, HEAD with GET, RFC 9110 section 15.5.6) |
  | 408 | `request_timeout` (a large upload did not deliver its body within 30 s plus its length at 512 KiB/s of getting the large-body slot; the connection is closed) |
  | 409 | `conflict`; `quota_exceeded` (agent tool calls only: a run over a per-run cap of the agent's compute quota, or an agent `define_*` over `max_study_definitions`); `project_unwritable` (the project cannot be written: its lock file `.lock` is a symlink, FIFO or directory, cannot be opened or cannot be locked (`ENOLCK`); the file system refuses the write (no permission, read-only, full disk); the event log cannot be written or recovered, in which case nothing was changed (the event is written before the change); or the event log failed its integrity check, until a human reseals it. Reads work, writes are refused; a change is never made without its log event) |
  | 413 | `payload_too_large` (request body above the limit, refused before parsing), `limit_exceeded` (an import above the upload size, file count or an importer limit) |
  | 415 | `unsupported_media_type` |
  | 421 | `bad_host` |
  | 422 | `invalid_request`, or FastAPI validation; `import_failed` (an importer refused the content: malformed or unsupported) and `unsafe_input` (refused for safety: DTDs or entities, a reference leaving the upload, a URL); `component_required` (STEP or IGES import without the on-demand `cad` component, over HTTP and as the MCP `import_geometry` error alike: `details` is the install offer, with `error` (`component_required`), `component`, `name`, `feature`, `features` (every feature the component enables), `size`, `install_command`, `dev_install_command` (the source-checkout equivalent, `uv sync --extra …`), `requires_user_action` (always `true`) and `message` (the human-readable text); nothing is downloaded); `project_unreadable` (the project's `project.json` does not load: unsupported format version, invalid JSON or fields, or a `head` that names no revision or an unreadable one; or a revision the request needs is unreadable: empty, truncated, not JSON, not its hash, a FIFO or a directory; the message has control characters escaped and never echoes a revision reference). A project whose `approvals/` or `revisions/` cannot be read is also a 422 `project_unreadable`, not a 500. With a dangling or corrupt `head`, listing revisions (unreadable files are skipped) and reports and `PUT …/head` (the repair) still work; `PUT …/head` reads and verifies its target before it writes the head |
  | 429 | `quota_exceeded` (agent tool calls only, never HTTP: the agent already has `max_concurrent_jobs` runs in progress; a run over a per-run cap of the agent's compute quota, cases, evaluations or nodes, is 409 `quota_exceeded`, since retrying cannot succeed; see [mcp.md](mcp.md#compute-quota-run_analyses-run_experiment-run_optimisation)) |
  | 503 | `unavailable` |
- **Revisions:** `?revision=` accepts `head` (the default), a full id, or a unique prefix of 8 or more hex characters.
- **Numbers:** SI values with `unit` and `provenance`. Error bars (`numerical_error`, `model_uncertainty`, `total_uncertainty`, `uncertainty_status`) use `null` for unquantified. `validity` is `validated` or `unvalidated`.
- **Long work never blocks a request:** `POST …/runs`, `POST …/experiments/{id}/runs`, `POST …/optimisations/{id}/runs` and `POST …/reports` return **202** with a job (`RunInfo`):
  - Progress streams on `/api/events`.
  - Poll with `GET /api/runs/{id}`.
  - Cancel with `POST /api/runs/{id}/cancel`.
  - When the job completes, its `result` holds the outcome.

## Endpoints
| Method | Path | Purpose |
|---|---|---|
| GET | `/api/health` | status, version, home, counts of node types, templates and solvers, plugin problems |
| GET | `/api/session` | `{user, kind: "human"}` |
| GET / PUT | `/api/settings` | every setting: its description, value, overrides and problems (see [Settings](#settings)); also, as before, `execution` (the execution settings in force) and `hardware` (CPU count, physical memory, with their sources). Human session only for `PUT`; `Cache-Control: no-store` |
| GET | `/api/solvers`, `/api/node-types`, `/api/graph-templates` | registries (availability, manifests, output units) |
| GET | `/api/components?available`, `/api/components/verify?id&smoke`, `/api/components/{id}` | the component manager's read tier: installed components (with the program and version of each registered external tool), those available from verified indexes, re-hash results (smoke tests only with `smoke=true`), one component's details (see [Components](#components)) |
| POST | `/api/components/confirm`; `/api/components/{action}` | install, update, remove, import or export a bundle, lock, register an external tool, gc: human session only, each with a one-time confirmation (see [Components](#components)) |
| GET / POST | `/api/projects` | list projects; create `{name, id?, model?, template?, example?, message?}`. The [bundled Navion](modules/yaw-transfer.md) takes `example` set to `navion` or `navion-unassisted`. Either supplies the model and graph, so combining it with a non-null `model` or `template` returns 422. Each summary has `log_integrity` (`ok`/`broken`) and `log_problem`: the event log's hash-chain check after the crash recovery done on open ([service.md](modules/service.md)). A project that cannot be loaded or read is listed as `{id, error}`; the error names no path. Creating a name (id) that exists answers 409 `conflict`. The project directory is claimed with an exclusive `mkdir`, so of two concurrent creates of the same name exactly one answers 201 and the other 409 `conflict`, and the 201 project is kept. A create refused part-way removes only the directory it made itself. If the creating process is killed after the claim and before `project.json` is written, the leftover directory under the projects directory blocks that id: the project is not listed, GET answers 404 and a new create answers 409 `conflict` until the directory is removed by hand |
| GET | `/api/projects/{p}` | summary, head and graph summary |
| GET | `…/model?revision&path` | canonical model plus `units` (JSON pointer → unit) and `provenance` |
| GET | `…/requirements`, `…/revisions`, `…/history`, `…/revisions/{r}` | revisions and traceability |
| GET | `…/mesh?revision` | viewport mesh of the revision's geometry (`aeroforge.mesh-payload/1`: structural frame, metres, base64 float32 positions and uint32 indices per component; rebuilt on request, identified by `mesh_sha256`; 404 if the geometry package is absent) |
| POST | `…/changes` | edits `[{op, path, value}]` (values may carry units, for example `"36 ft"`) → new revision |
| POST | `…/revisions` | import a full model as a new revision |
| POST | `…/imports` | import geometry files as a new **draft** revision (201; see [Imports](#imports-56-57)) |
| POST | `/api/airfoils/import` | import an airfoil file; returns its `AirfoilDefinition`, diagnostics and properties; stores nothing |
| POST | `…/revisions/{r}/approve` | human approval `{note, set_head, force}` |
| PUT | `…/head` | move the head `{revision}` |
| GET | `…/compare?a&b` | diff, invalidated analyses, result deltas, constraint deltas |
| POST | `…/impact` | which analyses edits would invalidate, and why (stores nothing) |
| GET / PUT | `…/graph`; POST `…/graph/template` | analysis graph definition |
| GET | `…/graph/status?revision` | node states (fresh, stale, failed, blocked, unavailable) with reasons |
| POST / GET | `…/runs` | start a run `{revision?, targets?, override_budget?}` → 202 job; list runs |
| GET | `/api/runs/{id}`; POST `/api/runs/{id}/cancel` | job status and cancellation (all job kinds) |
| GET | `…/results?revision&nodes` | fresh results with quantities, error bars, solver, input hash and seed |
| GET | `…/compliance?revision` | requirements and constraints: met, violated or indeterminate within uncertainty (see [Compliance](#compliance)) |
| GET / POST | `…/experiments`; GET `…/experiments/{e}` | define and list sweeps. Random mode takes `scheme` (`iid` default, `lhs`, `sobol`), `replicates` (lhs/sobol only; `samples` a multiple of it; Sobol points per replicate a power of 2) and `statistics` `{confidence, quantiles}` ([mc-optimisation.md](modules/mc-optimisation.md)) |
| POST | `…/experiments/{e}/runs?override_budget` | run a sweep → 202 job |
| GET | `…/experiments/{e}/export?format=json\|csv\|parquet` | experiment table |
| GET | `…/experiments/{e}/statistics?confidence&quantiles` | Monte Carlo statistics of a finished random-mode run, per output: mean, sample s.d., min/max, quantiles with distribution-free intervals (iid only), a labelled Student t interval of the mean, failures by reason, convergence history (repeat `quantiles` for several) |
| GET / POST | `…/optimisations`; GET `…/optimisations/{o}` | define and list optimisation studies `{name, revision?, design_variables: [{path, lower, upper, initial?}], objective: {output, sense, ref?}, constraints: [{output, comparator, bound, ref?}], driver: {method, maxiter, tol, popsize, seed, rhobeg}, finite_difference: {scheme, relative_step?}, max_evaluations, constraint_tolerance, kkt_check, kkt_tolerance, seed}`; values may carry units; `maxiter` and `max_evaluations` default by method (100 and 1000; trust-constr 1000 and 10 000); GET returns the definition and the last result; the list gives each study's last `status` (`unknown`, with `stored_status`, for a stored value this version does not define) |
| POST | `…/optimisations/{o}/runs?override_budget` | run a study → 202 job (`kind: optimisation`); never writes a revision. The result's `status` (also in the list) is `converged` only when the driver reported success and the KKT check is `satisfied`; else `solver_stopped_kkt_not_satisfied`, `solver_stopped_kkt_not_checked`, `not_converged`, `stopped` or `cancelled`, with `status_reason` ([mc-optimisation.md](modules/mc-optimisation.md)) |
| POST | `…/optimisations/{o}/draft` | offer the feasible optimum of the last finished run as a **draft** revision `{message?}` → 201; the head never moves |
| GET | `…/export/model`, `…/export/results?format` | downloads (Parquet needs extra `io`; without it the response is 503) |
| POST | `…/reports` | generate a report `{revision?, compare_to?}` → 202 job; `result` = `{id, files, content_sha256, …}` |
| GET | `…/reports`, `…/reports/{id}/{file}` | list reports (a report is built aside and swapped in whole, so a regeneration cut short leaves the previous version; `complete: false` and `missing: [files]` flag a report damaged afterwards, whose missing files answer 404: generate it again; a report whose `evidence.json` does not parse into a report's fields is left out of the listing instead of failing it); fetch an allow-listed file (served with `Content-Security-Policy: sandbox; default-src 'none'; img-src data:; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'` and `X-Content-Type-Options: nosniff`). `report.html` also embeds `<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; img-src data:; base-uri 'none'; form-action 'none'">`, so the exported file runs no script and loads nothing when opened from disk. The inline styles are the page's own `<style>` and matplotlib's SVG attributes. |
| GET | `/api/activity` | what an update would interrupt: `{busy, active_jobs: [{id, kind, project, created, progress}], dirty, dirty_clients: [{client_id, detail, expires_in_s}], client_ttl_s, draining}`; `busy` is true while any job runs or any client reports unsaved work (used by the desktop app to defer updates until idle) |
| POST | `/api/activity/drain` | `{draining}`: while true, starting a run answers 503 `unavailable` (the flag expires after 60 s unless set again); answers the activity, with `draining`, after the change. The desktop app drains, installs only if that answer is idle, and otherwise undrains and waits so no run can start between the check and service stop. Human sessions only |
| PUT | `/api/activity/clients/{client_id}` | a UI client reports unsaved work `{dirty, detail?}` (`client_id` 8–64 of `[A-Za-z0-9_-]`, `detail` ≤ 200 characters); a report expires after `ttl_s` (120 s) unless refreshed; `dirty: false` clears it |
| POST | `/api/auth/launch-code`, `/api/auth/exchange` | web UI sign-in (see [Web UI token bootstrap](#web-ui-token-bootstrap-launch-codes)) |
| GET | `/api/assistant` | agent providers found on this machine (local probes, cached), the one in use, limits; `available: false` + a one-line `message` when none |
| POST | `/api/assistant/providers/refresh` | re-scan (login-shell PATH, sign-in checks) |
| PUT | `/api/assistant/settings` | panel preferences: provider, default mode, per-provider model/effort/enable/binary path, custom endpoint, limits; saved like `PUT /api/settings` (field-addressed errors; raising a limit needs `confirm_loosen`; secrets refused, 422) |
| POST | `/api/assistant/chat` | one agent turn, streamed as NDJSON events (`session`, `text`, `agent_tool`, `tool_call`, `revision`, `project`, `head`, `run`, `limit`, `status`, `error`, `done`); body `{message, session?, project?, mode?: agent\|propose, provider?, model?, effort?}` |
| GET | `/api/assistant/sessions/{id}` | a chat's activity, revisions, runs, limits (in memory until restart) |
| POST | `/api/assistant/sessions/{id}/cancel` | stop the agent (process tree killed) and the chat's runs |
| POST | `/api/assistant/sessions/{id}/undo` | restore every project the chat changed (head and graph; history kept) |
| POST | `/api/assistant/sessions/{id}/delete-created` | move projects the chat created to `<home>/trash/` (body `{projects}`) |
| WS | `/api/events?project&since` | event stream |

(`…` = `/api/projects/{p}`.)

## Experiments and optimisations: assumptions (#96)
Details and derivations: [mc-optimisation.md](modules/mc-optimisation.md).

- **Replay determinism.** Every graph evaluation is cached by input hash. A repeated
  experiment case costs nothing, and an interrupted optimisation run again retraces the same
  points, takes the ones already evaluated from the result store and continues (SciPy's
  drivers expose no state to checkpoint). The resumed result equals an uninterrupted run
  only if the analyses are **deterministic**: the same inputs (and graph seed) give the same
  outputs. The drivers themselves are (DE: seeded, one worker, immediate updating). An
  analysis whose output varies from run to run makes a resumed run follow a different path
  from the cached points on.
- **Finite-difference step.** Gradient drivers (SLSQP, trust-constr) and the KKT check use
  finite differences whose step is a **fraction of each variable's bound range**:
  `step = relative_step × (upper − lower)`, with `relative_step` = ε^(1/3) ≈ 6.06e-6
  (central, the default) or ε^(1/2) ≈ 1.49e-8 (forward). Very wide bounds therefore give a
  coarse step and coarse gradients. For example, `sin(x)` on `[−5e3, 5e3]` gets a step of
  6.06e-2 in `x`, and the central difference `cos(x)·sin(H)/H` is off by `1 − sin(H)/H ≈
  H²/6 ≈ 6.1e-4` (relative) at every `x`. On `[−1, 1]` the same rule is off by 2.4e-11.
  Give tight bounds or set `finite_difference.relative_step`. The result reports the step in
  SI units per variable (`finite_difference.steps_si`).
- **Failures in Monte Carlo statistics** are counted by reason and the statistics are
  conditional on success (`warning`). With `lhs`/`sobol`, a replicate with failed points
  has its mean taken over its successful points only, which breaks the design's
  stratification (LHS) or balance (Sobol), and replicates keep equal weight. The warning
  says so and `replicates_with_failures` lists them. A case in flight when the run is
  cancelled is recorded with status `cancelled` and listed in `cancelled_cases`. It is not
  a sample and not a failure, and the run is `complete: false`.
- **Agents** may add a study definition (`define_experiment`, `define_optimisation`) only
  while the project holds fewer than the user's `max_study_definitions` (default 200;
  [mcp.md](mcp.md)). Human requests are not limited.

## Imports (#56, #57)
HTTP callers send **content only**; a `path` field is always refused with 403
`path_not_allowed`, so no request can make the server read a local file. Bodies stay
`application/json` (multipart is answered 415 like any non-JSON body): files travel as
base64 (`content_base64`) or UTF-8 `text`.

- **Geometry** `POST /api/projects/{p}/imports`:
  `{files: [{name, content_base64 | text}], format?, units?, mass_units?, frame?, mass?,
  vehicle_class?, name?, reference_id?, control_kinds?, deflection_limits_deg?,
  attach_to_head?, message?}`. The first file is imported; the others are the files it
  references (AVL `AFILE`/`BFILE` and `.mass`, XFLR5 foils, glTF buffers), under the names it
  uses for them. Names are plain file names (no folders, no leading dot, no reserved or
  control characters), unique ignoring case and Unicode normalisation.
  - OpenVSP, AVL, XFLR5 and CPACS become the canonical model; STEP, IGES, STL, OBJ and glTF
    are attached as reference geometry (STEP/IGES are read in an isolated worker process with
    a timeout, `Limits.cad_timeout_s`).
  - The result is a **draft** revision committed through the project store; a human's
    import moves the head, as in the CLI. The response: `{revision, status: "draft", tier,
    import_dir, stored_files, report_file, report, provenance: {sha256, size, format,
    format_version, importer, referenced_files}, warnings}`. The source files and the import
    report are kept in the project (`imports/<sha256>/`), and a `geometry_imported` log event
    links the revision to them.
  - The upload is written to a private temporary directory that is deleted when the import
    ends, successful or not; nothing of it is kept outside the project store. A refused
    import leaves the project unchanged.
  - Limits: at most `AeroForgeService.max_upload_bytes` decoded bytes in all (default 64 MiB,
    the importers' text-format limit) and 1001 files, else 413 `limit_exceeded`; this route's
    request-body limit is sized from it (base64 plus 1 MiB) and applies to this route only.
    The importers' own limits (`aeroforge.io.Limits`: sizes, element, vertex and triangle
    counts) apply as well, with the mesh and CAD limits from Settings → Advanced → Imports.
    Larger CAD or mesh files are imported with `aeroforge import`, which reads the same
    Settings (its limit flags may only lower them).
  - **One large upload at a time.** A request to this route whose body may exceed
    `--max-body-bytes` (declared larger, or sent without `Content-Length`) waits for the
    server's single large-body slot before any of its body is read, for at most 10 s, and is
    then answered 503 `unavailable` with `Retry-After: 10`; retry it then. Smaller uploads
    never wait. A request with both `Content-Length` and `Transfer-Encoding` is refused
    (400), as is a body longer than its `Content-Length`, so a declared length always
    bounds what is read. A request holding the slot must deliver its whole body within 30 s
    plus its `Content-Length` at 512 KiB/s of getting it (`LocalApiGuard.large_body_read_s`
    and `large_body_min_rate`; #91, #101), or it is answered 408 `request_timeout` with
    `Connection: close` and the slot is released (uvicorn itself has no body-read timeout).
    A body without `Content-Length` gets 30 s plus what it has delivered so far at
    512 KiB/s. A trickle slower than that cannot extend the deadline. A 64 MiB upload over
    loopback takes about 0.03 s. While a stalled client holds the slot, other large uploads
    get 503 for at most its deadline: about 203 s for the largest import body (86.3 MiB of JSON for a 64 MiB file: 30 s + 86.3 MiB at 512 KiB/s). The cap bounds memory: one 64 MiB upload (85 MiB of JSON) raised the live
    server's peak RSS by 298 MiB, and 4 or 8 concurrent ones (served one after another) by
    446–450 MiB (`aeroforge-server` in its own process, random port, Apple silicon laptop;
    random bytes refused by the STL reader after decoding, so this is the transport and
    staging cost; a successful import adds the importer's own memory, see
    [geometry-import.md](modules/geometry-import.md)).
  - **End to end**, a successful import of a 64 MiB binary STL (1 342 175 triangles) raised
    the live server's peak RSS by **856 MiB** (median of 3 runs, minus a warm-up-only
    baseline; Apple M5 Pro, 48 GiB, macOS; the upload's base64 text and bytes are released as soon
    as they are staged). Most of it is the importer's own mesh memory.
    The figure above is the transport-only part.
  - `message` is limited to 10 000 characters (422), as is every revision message
    (`POST …/changes`, `POST /api/projects`, `POST …/revisions`, and `aeroforge import
    --message`; issue #101); a blank message is refused. Error
    messages about an upload name its temporary directory `<upload>`, also when the server
    prints it with forward slashes on Windows (`C:/…`).
- **Airfoil** `POST /api/airfoils/import`: an `ImportAirfoilRequest` (`text` or
  `content_base64`, `filename?`, `format?`, normalisation and repanel options). Returns
  `{schema: "aeroforge.airfoil_import/1", definition, result}`; nothing is stored (the
  canonical model has no airfoil documents yet). Limit: `ImportLimits.max_bytes` (2 MB).

## Execution limits and budgets
AeroForge makes no pre-run estimate of time or memory. The execution settings are hard limits, enforced while a run executes:
- `node_cpu_seconds` and `node_memory_bytes`: the default CPU-time and resident-memory limits of every node (its whole process tree). A node with any limit runs in its own process.
- `node_timeout_s` (default 3600 s, one hour: four times the longest timeout a built-in node declares, 900 s): the wall-clock ceiling of every node, including those that declare no timeout; `null` removes it. A node over its timeout fails with `TimeoutError` (a process node is killed).
- `memory_budget_bytes`: the resident-memory budget of one run's nodes together (64 MiB to 2^62 bytes, or `null` for no limit). Every node's memory limit is capped at `memory_budget_bytes // max_workers`; at most `max_workers` nodes run at once, so the nodes that run together stay within the budget. `override_budget` never lifts this cap: raise the budget or lower `max_workers`. With a budget set, every node runs in its own process, so its inputs and outputs must be picklable (a node class defined inside a function fails with `AttributeError`).

A node's own limits or `timeout_s` in `graph.json` can only tighten the per-node defaults: a larger value is lowered to the default, and the node's record notes each lowered field. Passing `override_budget: true` (human sessions only) keeps such graph values; the job's `params` record `override_budget`, `max_workers` and `memory_budget_bytes`. `timeout_s` must be finite (`inf`/`NaN` are refused) in `graph.json` and in the setting. The engine measures a limited node's CPU baseline itself (psutil) when the node process reports that it started, never trusting the reported value; the CPU limit stays a lower bound. A node that exceeds a limit fails with `ResourceLimitExceeded`, and its `graph.node.failed` event carries `limit: {kind, limit, measured, unit, mechanism}`. Change the budget and the default per-node limits in Settings → Advanced → Run limits, or with:
```
PUT /api/settings  {"changes": {"execution.memory_budget_bytes": 8589934592}}
PUT /api/settings  {"execution": {"max_workers": 8, "memory_budget_bytes": 8589934592}}
PUT /api/settings  {"execution": {"memory_budget_bytes": null}}     # no budget
PUT /api/settings  {"execution": {"node_cpu_seconds": 600, "node_memory_bytes": 4294967296}}
PUT /api/settings  {"execution": {"node_timeout_s": 7200}}          # null: no ceiling
```

## Settings
Every user setting is described once, in a registry (`aeroforge.service.settings_schema`), and
`GET /api/settings` sends it with the values, so a client renders the Settings screen without
knowing the fields in advance ([design/settings.md](design/settings.md)):

```json
{"execution": {"max_workers": 4, ...}, "hardware": {...},
 "schema_version": 1, "revision": "sha256:…",
 "sections": [{"id": "agent_limits", "level": "advanced", "title": "AI agent limits",
               "fields": [{"key": "agent.max_cases_per_run", "label": "Experiment cases per run",
                           "type": "int", "minimum": 1, "maximum": 10000, "default": 1000,
                           "apply": "next_chat", "guard": "agent_limit", ...}]}],
 "values": {"agent.max_cases_per_run": 1000,
            "assistant.custom.api_key": {"set": true, "origin": "https://llm.example:443",
                                         "updated": "…", "matches": true}},
 "overrides": {"execution.max_workers": {"value": 8, "source": "--workers"}},
 "errors": [{"section": "agent", "message": "…", "fields": [...],
             "effect": "AI agents cannot start until this is repaired."}],
 "context": {"host_app": "desktop", "home": "…", "state_dir": "…",
             "components_dir": "…", "official_source_url": "https://…/index.json",
             "tools_dir": "…", "api_port": 47610,
             "mcp_client": {"command": "uv", "args": ["--directory", "…", "run",
                            "aeroforge-mcp", "--home", "…"], "available": true}}}
```

`context` is read-only: the data and state folders, the component store, the official component
source's index address, the tools folder searched first for solver programs (`null` where there
is none), `api_port`, the port this server answers on (the desktop app prefers 47610 and
falls back to a free loopback port when that one is taken; About shows it), and `mcp_client`, the command
an MCP client uses to start this installation's MCP server for this home (`available` is false
when the server is not installed). It holds paths and a command line only, never a key or the
token.

`PUT /api/settings` takes changes by key, or the older `{"execution": {...}}` body:

```json
{"changes": {"agent.max_cases_per_run": 2000},
 "expected": {"agent.max_cases_per_run": 1000},
 "reset": ["execution.node_timeout_s"],
 "repair": ["imports"],
 "confirm_loosen": true, "dry_run": false}
```

- Only a human session may change a setting (`403 permission_denied` otherwise).
- Errors name each key in `details.fields[].field`: `422 unknown_setting`, `422
  invalid_settings` (wrong type, out of range: strict, so `true`, `"5"` and `5.0` are not whole
  numbers). Nothing is saved unless every change is valid.
- `expected` holds the values the client last saw: a key whose stored value has changed since
  is refused with `409 settings_conflict` (`details.fields[] = {field, expected, current}`) and
  nothing is saved. Changes to different keys never conflict.
- Raising a field whose `guard` is `agent_limit` (the AI agent limits, the MCP permission level
  and lists, the assistant's chat limits, the default chat mode) needs `confirm_loosen: true`,
  else `409 confirmation_required` with `details.fields[] = {field, label, old, new,
  consequence}`. Lowering never needs it. Every change to such a field is appended to
  `<home>/settings-audit.jsonl`.
- `reset` puts keys back to their defaults, or a whole section (`execution`, `agent`,
  `assistant`, `imports`, `ui`, `components`). Before a section that cannot be read is replaced, the file's
  bytes are kept beside it as `config.json.invalid-<UTC time>`.
- `repair` names sections listed in `errors` and keeps their valid keys: only the keys that do
  not validate (unknown keys, values of the wrong type or out of range, single bad list items)
  are dropped, and a dropped key falls back to its default. The answer's `repaired` lists them
  per section (also with `dry_run`). Like any write over an invalid section, it lets AI agents
  run again under that section's limits, so every AI agent limit in it needs `confirm_loosen`.
  The dropped keys are written to the audit log, and the old bytes are kept as for `reset`. A file that is not JSON at all cannot be
  repaired key by key (`422`); reset it instead.
- `components.*` (update checks, the official source, other sources) are kept in the component
  store itself (the document `aeroforge components sources` also writes), under the store's
  lock, and shared by every home on the computer; source addresses must be `https://` with a
  host and no credentials or fragment, at most 20. They can be reset and repaired like a
  section (`components`).
- `assistant.custom.api_key` is write-only: a string saves the key for the origin of the
  current `assistant.custom.base_url`, `null` removes it; it is never returned, never in an
  event and never logged.
- A successful change publishes `settings.updated` with `{fields, by, execution}` (plus
  `repaired`, the sections repaired; no secret values) and answers the full `GET` body; `dry_run` answers the values the change would
  produce and saves nothing.

## Components
The component manager's routes (`aeroforge.components.service_api`, wired in
`aeroforge.server.app`) pass the same guard as every route: the API token, the `Host` and
`Origin` checks and the JSON content type. Listing, inspecting and verifying are open to the
session. Every action that changes installed software is refused unless it is made by the human
session in a process outside any AI-agent context (`403 permission_denied`), and it needs a
one-time confirmation: `POST /api/components/confirm {action, arguments}` shows the request (the
plan, sizes and the full text of every licence to accept) on the server's own confirmation
prompt and returns `{confirmation}` only if the person answers yes there; the action then sends
`{…arguments, confirmation}`. The token works once, for a few minutes, for exactly that request;
an install or update runs only the plan the prompt showed, and a licence is accepted only for
the terms the prompt displayed. `aeroforge-server` started in a terminal asks on that terminal; a
server without one (the desktop app's sidecar) has no prompt and refuses every such action
(`403`, "use aeroforge components in a terminal"). Only one prompt is open at a time: while
the person answers one, every other `confirm` is refused at once with `409 conflict` (never
queued, so a typed answer cannot reach another request and no request thread waits). A prompt
that gets no answer within 300 s counts as declined (`403`, no confirmation). A component id must
match `[a-z0-9][a-z0-9._-]{0,63}` (`400 invalid_request`). `GET /api/components/verify`
re-hashes the installed components and starts nothing; `?smoke=true` also runs each component's
detection smoke test, which starts the installed programs. Errors use the usual
`{"error": {code, message}}` body, request validation errors included
(`422 invalid_request`, with `details.fields`).

## Compliance
Each constraint input `x_i ± u_i` (`total_uncertainty`) spans the interval `[x_i − u_i, x_i + u_i]`. The expression is evaluated with **interval arithmetic** over that box (exact rational endpoints, outward rounding where an operation is not exact; `abs`, even powers and division handled exactly; Moore, Kearfott & Cloud, *Introduction to Interval Analysis*, SIAM 2009). The result encloses every value the expression can take. It may be wider than the true range, never narrower.
- `status`: `met` if the whole margin enclosure is ≥ 0, `violated` if it is entirely < 0, otherwise `indeterminate`. A division by an interval containing 0, `sqrt` of an interval reaching below 0, or a non-integer power of an interval reaching 0 gives `indeterminate` with a `reason`, never `met`.
- `method`: `interval_arithmetic`, or `nominal` when some input is unquantified (`basis: nominal_only`).
- `value` / `margin`: `{value (nominal), interval: [lo, hi], uncertainty, unit, provenance, validity}`. `uncertainty` is the half-width of the smallest interval centred on the nominal value that contains the enclosure; `interval` and `uncertainty` are `null` when unquantified or unbounded.
- `linearised_estimate`: `{uncertainty, unit, label}`, the first-order secant estimate, shown for information only. It is **not a bound** and never decides a status.
- **Reports** print enclosures rounded **outward**: lower ends toward −∞, upper ends and ± half-widths (also quantity error bars) toward +∞, at 6 significant digits (`decimal.ROUND_FLOOR`/`ROUND_CEILING` on the exact float). A printed enclosure or error bar is never narrower than the computed one.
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
| `optimisation.evaluation` | `{optimisation, evaluation}` per graph evaluation of an optimisation job |
| `report.*`, `report.progress` (`{stage}`), `report.generated` | report jobs |
| `project.created`, `revision.created`, `revision.approved`, `head.moved`, `graph.changed`, `settings.updated` | state changes |

The server needs a WebSocket implementation: the `server` extra includes `websockets`.

## CLI (`aeroforge`)
`aeroforge [--home DIR] [--json] <command>` acts in-process as the OS user's human session (it does not use HTTP, so it needs no token). The commands are:
- `init`, `list`, `status`, `results`, `check`, `diff`, `export`, `approve`;
- `run [--override-budget]` (Ctrl-C cancels the run);
- `report`;
- `settings get [KEY]`, `settings set KEY VALUE [KEY VALUE ...] [--yes]` (several pairs are one write, validated together and all or nothing; for example a custom endpoint's `assistant.custom.base_url` and `.model`, which need each other), `settings reset KEY|SECTION`, `settings repair SECTION` (drop only the invalid keys of a section): the same settings as the Settings screen, through the same checks (`--yes` confirms raising an AI agent limit; without it the CLI asks on a terminal and refuses otherwise). VALUE is read by the setting's type (a text setting keeps `123` as the text "123"). `settings set assistant.custom.api_key -` reads the key without echo, or from standard input; a key written on the command line is refused, since it would stay in the shell history and the process list. The key goes to the state directory (`--state-dir DIR`, default `$AEROFORGE_STATE_DIR` or the per-user directory); to save it where a server with its own state directory reads it (the desktop app's, shown under `context.state_dir` in `GET /api/settings`), give that directory. The older `settings [--max-workers N] [--memory-budget 8GiB|none]` still works;
- `ui [--port 47610] [--state-dir DIR]`: reads the running server's token file, mints a new launch code from it **offline** (no request to the server; see [launch codes](#web-ui-token-bootstrap-launch-codes)) and opens the web IDE signed in. The browser is pointed at an owner-only local redirect page (`<state dir>/server/open-ui-<port>.html`), because other users can read process command lines. The page holds only the launch code, which works once and expires within 5 minutes. The server deletes the page at shutdown if its code was minted for that server. Exit 2 if the server has recorded no UI origin (`ui-origin-<port>` missing or invalid). Without a token for the port it says so, names the ports of other servers that left a token in the same state folder, and points to `--port`: the desktop app may run its service on another port and shows it in Settings → About.

It exits with 0 on success, 1 for a failed or incomplete run, and 2 for a service error or a usage error (for example a malformed `--memory-budget`).
