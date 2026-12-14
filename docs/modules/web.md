# Module: web (engineering IDE)

`web/` is the browser IDE for AeroForge: React 19, TypeScript, Vite, three.js and uPlot. It talks
only to the HTTP and WebSocket API of `aeroforge.service`. It has no data or computation of its
own: every number on screen comes from a service response, shown with its unit and provenance class.

## Architecture

```
web/src
  api/        auth.ts (token bootstrap: launch code → token, sessionStorage, 401 → sign-in screen),
              schema.gen.ts (generated), client.ts (typed calls, ApiError, route discovery, downloads),
              query.ts (keyed cache + useQuery), hooks.ts (one hook per resource), live.ts (WebSocket)
  state/      app.ts (single store: project, revision, selection, layout, console, live overlay)
              events.ts (pure reducer for service events → node overlay + cache invalidations)
              edit.ts (staged edits, preview, commit), runs.ts (run/cancel, budget refusal),
              reports.ts (report job + polling), studies.ts (study jobs + polling): module state, so
              shortcuts work from any panel and jobs are followed while their tab is hidden
              uiprefs.ts (theme and display units kept by the service, cached locally)
  lib/        units.ts (unit table mirroring python/aeroforge/units.py), format.ts, frames.ts,
              model.ts (JSON-pointer helpers), dag.ts (layered layout), keys.ts, commands.ts, fuzzy.ts,
              settings.ts (Settings: registry helpers, unit conversions, drafts, save outcomes),
              studies.ts (Studies panel: job progress, intervals, KKT fields, input parsing)
  components/ bits.tsx (Provenance, QuantityText, Unavailable, …), Split.tsx, CommandPalette.tsx,
              NewProjectDialog.tsx, Settings.tsx + settings/controls.tsx (the Settings sheet)
  panels/     Explorer, Parameters, GraphView + GraphEditor, Results, Plots, Compare, Requirements,
              Report, Studies, Runs, Console, Assistant
  viewport/   scene.ts (three.js scene), mesh.ts (payload decoder), Viewport.tsx
```

- **Data flow.** The panels read through `useQuery(key, fetcher)`. Keys are namespaced, for example
  `model:<project>:<rev|head>` and `status:<project>:…`. `live.ts` keeps one WebSocket on
  `/api/events?since=<seq>`, reconnects with backoff and replays from the last `seq` it saw. Each
  event goes to the pure reducer `state/events.ts`, which is idempotent by `seq`. The reducer does two
  things:
  - It updates a transient overlay of node states (`running` and progress).
  - It names the query prefixes to invalidate, so the next render refetches.

  Authoritative state always comes from REST. The overlay is cleared once the post-run status refetch
  settles.
- **Socket lifecycle.** Each `startLive()` session owns one socket and one reconnect timer. Stopping it
  detaches the socket's handlers before closing it. A late `close` event therefore cannot flip the
  indicator or schedule a reconnect, which matters because React StrictMode runs start → stop → start.
- **API restarts.** The service's event `seq` is an in-memory counter that restarts at 1 with each
  process. The API exposes no instance or epoch id (neither `schemas/openapi.json`, `/api/health`
  nor the events of `service/events.py` carry one). The client therefore detects a **sequence
  regression**:
  - On one server, every event sent on a connection opened with `since=N` has `seq > N`.
  - So when the first event on a new connection has `seq ≤ N` (with N > 0), a new process is running.
  - The client then resets its high-water mark and live overlay, applies the event and refetches every
    query from REST.
  - A restarted server whose counter has already passed N is not detectable this way. Every reconnect
    therefore refetches all queries anyway, so the displayed state stays authoritative. Only console
    lines for events in that gap are lost.
  - If the service adds an instance id, compare it instead.
- **Typed client.** `openapi-typescript` generates types only, from the committed
  `schemas/openapi.json`. `openapi-fetch` (about 6 kB, MIT) is the runtime. The two together check
  paths, path and query parameters, bodies and responses at compile time, without a generated runtime
  or a code generator that needs Java. When the service changes its contract, `tsc` breaks. To
  regenerate, run `npm run gen:api`. `npm run check:api` fails if the generated file is stale.
- **Transport seams.** HTTP leaves through `http` (typed) or `rawFetch` (the OpenAPI document,
  discovered routes and file downloads) in `api/client.ts`. Both add `Authorization: Bearer <token>`
  and report a 401 to `auth.ts`. The socket URL comes from `eventsUrl`; `live.ts` `connect` offers
  the token as a subprotocol. Report files are fetched with the header and saved from a `blob:` URL
  (`downloadFile`), because a plain link cannot carry the header. See [Token bootstrap](#token-bootstrap).
- **Unsaved work.** `state/dirty.ts` reports staged, uncommitted parameter edits to
  `PUT /api/activity/clients/{id}` (refreshed every 30 s, expiring after 120 s), so the desktop app
  never installs an update that would lose them (docs/design/desktop-updater.md §3.8).
- **Desktop launch handoff.** Besides `#launch=<code>`, `installLaunchListener` accepts the in-page
  event `aeroforge:launch` (`CustomEvent` whose `detail` is the code). The desktop shell dispatches
  it by script into its IDE window, so its launch code never appears in a URL, the history or a
  log (docs/design/desktop-updater.md §3.4). The code is exchanged exactly like a fragment code.
- **Background jobs.** `POST …/reports` returns 202 with a job of kind `report`. `pollJob` polls
  `GET /api/runs/{id}` from 250 ms, doubling up to 2 s, until the job leaves `running`. The job's
  `result` is the report summary. The Report tab shows the job and its stage and can cancel it. The
  state lives in `state/reports.ts`, so a job keeps going while the tab is hidden.
- **Studies.** The Studies tab lists a project's experiments and optimisations
  (`…/experiments`, `…/optimisations`) and defines new ones from a JSON definition, which the
  service validates (its error locations are shown). `POST …/runs` returns 202 with a job of kind
  `experiment` or `optimisation`; `state/studies.ts` polls it like a report job and shows its
  progress (`done/total` cases, or `evaluations` against the `max_evaluations` limit). Jobs are
  tracked by job id: a running job of the study started elsewhere is picked up from the
  project's job list and shown beside this window's, each with its own Cancel, and a job already
  seen to finish is not followed again from a stale list. A failed poll is retried (1 s, doubling,
  4 retries); a job that still cannot be read (404 after a service restart) is shown as "state
  unknown", not as running. Lifecycle events
  (`experiment.*`, `optimisation.*`) refetch the studies and the job list; per-case and
  per-evaluation events do not. Monte Carlo statistics show the mean with its interval, the
  quantiles with their intervals or the service's reason for none, failures by reason, the
  replicate warnings and the cancelled cases; they can be recomputed at another confidence level
  or other quantiles (`GET …/statistics`); a recomputation is shown only with the run it was
  computed from (a fingerprint of the stored result), so another run's rows replace it. Quantile
  levels are plain numbers; values are in the output's display unit. An optimisation shows its
  `status`, termination and evaluation counts, and every field of its `kkt` result under its own
  key, with values exactly as returned: strings verbatim, numbers unrounded (JavaScript's
  shortest round-trip form), `true`/`false`/`null`, arrays and objects as JSON. The panel never
  derives a verdict, so a new status or KKT field appears unchanged. Objective values, the best
  feasible one included, are shown in the display unit. "Propose optimum as draft" calls
  `POST …/draft`; the head does not move, and the draft is approved in the Explorer like any other.
- **Run limits.** The service enforces the execution limits (per-node CPU time, memory and timeout,
  and the memory budget) while a run executes; a node over one fails, and the graph view shows its
  typed error. There is no pre-run estimate. The UI never sends `override_budget` (the service accepts
  it only from a human session), and a unit test checks that no call site does.
- **Units.** The service stores SI. `lib/units.ts` mirrors the Python unit table, and a parity test
  compares the two. You can type input such as `36 ft`, `1.2 m`, `250 kt` or a bare number. A bare
  number takes the display unit chosen for that quantity. The text is sent unchanged to
  `POST /changes`, which validates it on the backend. Its errors (`error.details[].loc/msg`) are shown
  next to the field. The chosen display unit applies per dimension. It is a setting kept by the
  service (see [Settings](#settings)), so every window and origin shows the same; `localStorage`
  only caches it for the first paint.
- **Provenance.** `<Provenance>` shows the class reported by the service. The possible classes are
  `ai_hypothesis`, `analytical`, `solver_output`, `experimental_data`, `validated` and
  `human_approved`, and model-level `unreviewed`. The UI never infers or upgrades a class.
- **Approval is human-only.** Revision approval goes from the Explorer to
  `POST …/revisions/{r}/approve`. The HTTP layer mints the human capability from the local session.
  The Assistant panel cannot call approve, change graphs or commit edits itself; in Agent mode
  the *agent* changes projects through the service's agent tools, and those revisions are
  labelled `agent_applied` (shown as "agent-applied · unreviewed" in the Explorer and the
  location bar) until a human approves them there.

### Frame mapping (one place: `src/lib/frames.ts`)

Geometry is delivered in the structural frame: x aft, y right (starboard), z up, in metres. three.js
is Y-up and right-handed. We use the glTF convention, which matches
`aeroforge.geometry.export.GLTF_FROM_STRUCTURAL`:

```
three.x = −struct.y    three.y = struct.z    three.z = −struct.x       (det R = +1)
```

So the nose points to three +Z and the right wing to three −X. The decoder `viewport/mesh.ts`
requires the payload to declare all of the following:
- `units: "m"`;
- `frame.name: "structural"`;
- `frame.to_three_js`, which must equal this matrix exactly (`sameFrameMatrix`: 16 entries, each a
  finite JS number; `null` or `"0"` are refused, not coerced).

A declared mismatch is refused as a format error. A payload that does not declare its frame, matrix or
units is never assumed to be structural/metres. The viewport shows the unavailable state **"Mesh
unavailable: mesh lacks frame/units metadata"** instead. Vertex and index entries must be real numbers
too. The Vitest suite tests the conversion, its inverse, handedness, the buffer transform and these
refusals.

## Token bootstrap

The service requires a per-start bearer token on every non-public request
([api.md](../api.md#authentication)). The UI must get it into the browser such that the token never
appears in a URL, a log, a `Referer` header or `localStorage`, and no other local web origin can
read it.

### Options and evidence

| Pattern | What it does | Verdict |
|---|---|---|
| **Jupyter: token in the URL, exchanged for a cookie** | Jupyter Server puts the token in a query parameter (`/tree/?token=…`). The docs say "This token is logged to the terminal", and `jupyter server list` shows it. After the first visit "a cookie will be set in your browser" ([Jupyter Server security docs](https://jupyter-server.readthedocs.io/en/latest/operators/security.html)). | **Rejected.** The token is in a URL and in the log. The cookie also fails the "no other local origin" requirement: RFC 6265 §8.5 says "Cookies do not provide isolation by port. If a cookie is readable by a service running on one port, the cookie is also readable by a service running on another port of the same server." Every other server on 127.0.0.1 would receive it. `SameSite` does not help, because all loopback ports are the same site. `__Host-` only adds `Secure`/`Path=/`/no `Domain`, still per host, not per port ([MDN Set-Cookie](https://developer.mozilla.org/en-US/docs/Web/HTTP/Headers/Set-Cookie)). The service also refuses a token sent in the query string or a cookie. |
| **Token in the URL fragment** (the first `feat/service` design) | Fragments are not sent to servers and are removed from `Referer` (Referrer Policy, "strip url for use as a referrer": "Set url's fragment to `null`", [§8.4](https://w3c.github.io/webappsec-referrer-policy/#strip-url)). | **Rejected.** The token itself is still in a URL. It reaches the terminal output and log, the browser's address bar until stripped, and possibly global history. It stays valid for the server's whole lifetime. |
| **Serve the UI same-origin from the service** | No cross-origin hop and no proxy. | **Adopted as well, but it does not deliver the token by itself.** Static files must stay public, so the page cannot embed the token; otherwise any local process could fetch it. It is an option (`--ui-dir`), not the credential channel. |
| **One-time launch code in the fragment, exchanged for the token in a same-origin POST, kept in `sessionStorage`** | See below. | **Chosen.** |

### The design

1. The server and `aeroforge ui` produce `<ui origin>/#launch=<code>`. The code is an expiry and a
   128-bit random nonce, authenticated with an HMAC under a key derived from the token
   ([api.md](../api.md#web-ui-token-bootstrap-launch-codes)), so `aeroforge ui` mints one offline,
   with no network client. Only a token holder can mint a code, and the code does not reveal the
   token. The server accepts each nonce **once** (also across wall-clock steps: a used nonce is
   forgotten only when it is dead on both the wall and the monotonic clock, and then stays refused
   under a floor) and for at most **300 s**. The token never appears in this URL. The server
   prints its start-up link only to a terminal; otherwise it writes it to the owner-only file
   `<state dir>/server/launch-url-<port>` and prints that path. A copy of the code in a terminal, a log, the history or
   the `aeroforge ui` redirect page is worthless once used or expired. If someone else redeems the
   code first, the user sees "link expired or already used" instead of being silently signed out.
2. `bootstrapAuth()` (`src/api/auth.ts`) runs before the first render and the first request. It
   strips the fragment with `history.replaceState`, then POSTs the code to `/api/auth/exchange` as
   JSON, with `credentials: 'omit'` and `referrerPolicy: 'no-referrer'`.
   - Without a token, the server answers only if the request's `Origin` is one of the UI origins.
   - CORS grants no other origin, so no other page can read the token from the response body.
   - Vite's dev CORS is switched off (`server.cors: false`). Its default admits every localhost
     origin, so a page on another loopback port could otherwise read proxied API responses (the
     API itself refuses those requests with 403).
3. The token is kept in `sessionStorage`. That store belongs to the page's origin, and an origin
   includes the port: HTML §7.1.1, "A port (null or a 16-bit unsigned integer)"; `sessionStorage`
   returns the object "associated with that window's origin's session storage area".
   - A page on another local port therefore cannot read it. Each tab has its own copy.
   - It never goes to `localStorage`, a cookie, a URL or the console.
   - `index.html` sets `<meta name="referrer" content="no-referrer">` as defence in depth.
4. Requests carry `Authorization: Bearer`. The WebSocket offers `aeroforge.token.<token>` as a
   subprotocol.
5. A 401 forgets the token and replaces the IDE with a sign-in screen (`data-testid="auth-required"`),
   which unmounts every panel and the socket. A browser does not expose the status of a refused
   WebSocket handshake, so a socket that never opened triggers one `GET /api/session` to tell a 401
   apart from a network error. A launch link opened in an already loaded tab changes only the
   fragment, so `hashchange` re-runs the bootstrap.

**Built UI (the default when built)**: `aeroforge-server --ui-dir web/dist` serves it from the
API's own origin, which becomes the launch origin. The server adds a CSP header (below) to every
static response, error pages included. Without `--ui-dir` and without `--ui-origin`, the server
does this by itself with the source checkout's `web/dist` once it is built (`cd web && npm run
build`), so the launch link targets a port the server holds. A server that serves its own UI
accepts only its own origin as a UI origin (not the dev defaults on 47611) unless `--ui-origin`
adds others.

The served tree is checked on POSIX (`aeroforge.server.uitree`). For the default
`web/dist`, every directory and file under it (no symlinks inside), `web/` and the checkout root
must belong to the user and must not be group- or world-writable, and every ancestor above the
root must belong to the user or root and must not be writable by others unless it is sticky. An
explicit `--ui-dir` (an installed bundle, for example) must be no more writable than the
server's own code. `uitree.code_writers` collects who can modify the code: the owner,
the group if group-writable, and everyone if world-writable (an ancestor's sticky bit protects
against the group and everyone), of the `aeroforge` package directory, its containing directory
and every ancestor. The UI tree and all its ancestors may be writable only by those principals,
the user or root. So `/Applications` (`root:admin` 0775) passes when the code is installed there
too, a bundle installed by another user passes when that user owns the code as well, and a root-owned
Linux package passes. A UI that someone outside that set could write is refused. Access control
lists count as writers too: macOS extended ACL entries that allow any modifying right
(write, append, delete, add_file, add_subdirectory, delete_child, writeattr, writeextattr,
writesecurity, chown), read with `acl_get_link_np`/`acl_get_file`, and Linux named-user and
named-group entries of `system.posix_acl_access` that allow write after the mask. On Linux the
mode's group bits show the mask, so *some* ACL write grant is visible in the mode alone, but not
*whose*: a named user would hide behind a trusted group. ACL writers get no sticky exemption, and
an ACL that cannot be read refuses the entry (on Linux any `getxattr` error other than "no ACL"
or "not supported"). On Linux a directory of the served tree (and the checkout's `web/` and root)
is also judged by its default ACL (`system.posix_acl_default`), which sets the permissions of
files created in it later: the new file's group if the mask (or, without one, the owning-group
entry) allows write, everyone if "other" does, and named users and groups with write after the
mask. A default ACL replaces the umask, so these entries alone decide, and the start-up check
then agrees with the per-request check of rebuilt files. If the stat of a file fails with a
permission error (for example a macOS `deny readsecurity` entry), the answer is 503, not
Starlette's 401. Check an install location read-only with
`aeroforge.server.uitree.dry_run_ui_dir(path, code_dir=…)`: for an existing directory it lists
every problem in the tree (symlinks and special files included, which the server would not
serve), and for a path not yet installed it judges the resolved existing prefix and its
ancestors, following a dangling symlink to where installing through it would write.
The default `web/dist` must be the user's. No served tree may contain symlinks: a request whose path passes through one gets 404. A
refused default falls back to dev mode and prints why (fix with `chmod go-w`); a refused
`--ui-dir` exits 2. The server serves the resolved directory it checked and pins its inode:
before each file is served, the directory must still be that inode, and the ancestors and every
path component down to the file must still pass. A replaced `dist` gets 503 (restart the server
after replacing it); a rebuild in place (`npm run build` empties `dist` and writes into it) is
served; a file another user could write gets 403.

**Dev mode** (`npm run dev`, 127.0.0.1:47611): start the server with `--no-serve-ui`, or with
`--ui-origin` for the dev server's origin, or before `web/dist` exists. The launch URL then points
at 47611. Vite proxies `/api/auth/exchange` like every other `/api` call, with `Origin`/`Host`
unchanged. `vite preview` on 47611 works the same way.

**Residual risks.** Each is a precondition outside this design:
- Any process running as the same OS user can read the token file.
- A browser extension with access to the UI origin can read the page.
- An XSS in the UI could read `sessionStorage`. The build CSP allows no inline script, which
  mitigates this.
- **The start-up link.** It is printed only when stdout is a terminal. A same-user process that
  reads that terminal (or the owner-only `launch-url-<port>` file) within 5 minutes, before the
  user clicks, could redeem the code first. The user would then see the link fail. A log file
  or pipe never receives a live code: a log gets the launcher's umask (often 0644), so other OS
  users could read it, and they find only the path of a 0600 file. A terminal session that
  is itself recorded (`script`, tmux logging) does hold the code for 5 minutes; keep such
  recordings owner-only.
- **Dev mode: whoever holds the UI port receives the code (port squatting).** With a separate UI
  server (dev mode above, the default `http://127.0.0.1:47611` when no built UI exists), the
  launch link points at a port the API does not hold. Any process that listens on the UI port
  when the user opens the link, including another OS user's process (any user can bind an
  unprivileged loopback port), receives the fragment. Its `Origin` is a UI origin, so it can
  redeem the code and get the token. The API cannot tell who holds another port, so this is not
  mitigated in code. The served UI (the default once `web/dist` is built) has no such hop. In
  dev mode, start Vite first and open the link only if it started: Vite runs with
  `--strictPort`, so it exits with "Port 47611 is already in use" when another process holds
  the port. Before this design, the same squatter received the token itself; now it receives a
  5-minute single-use code.
- **`aeroforge ui` and a second server on the same port.** uvicorn closes the listener at the
  start of shutdown and then waits for open requests, so a newer server can start on the port
  while the old one drains. The old server's cleanup removes a state file only while it is still
  the file it wrote (same inode, mtime and content), so the newer server keeps its origin and
  launch-link files. The drain is bounded (10 s), and `aeroforge ui` refuses when the origin file
  is missing instead of falling back to 47611.
- **The served tree.** The per-request check and the file's `open` are separate calls; between
  them only a directory in the checked chain could change, which other users cannot write. So
  only the user's own processes and root could swap a file (outside the threat model). On
  Windows only the inode pin applies.

## Settings

Every setting a user may change is in Settings (`components/Settings.tsx`), a modal sheet. Open it
with the gear button in the top bar, Mod+, or the palette, which also has "Open advanced
settings" and one command per section ("AI agent limits", "Custom endpoint", …). The assistant
panel links to its section ("More settings…", and "Open Settings" when its settings cannot be
used). The sheet is rendered from the registry that `GET /api/settings` sends (labels, help,
types, bounds, Basic/Advanced placement; [design/settings.md](../design/settings.md)): the web
client keeps no list of settings.

- **Layout.** Basic | Advanced tabs, a section list, and a search over every setting's label,
  help, key and options (both tabs). At 760 px and below the sheet fills the screen and the
  section list scrolls sideways. Focus stays inside the sheet and goes back where it was on
  close (to the Settings button when the palette opened it); no workspace shortcut, Mod
  combinations included, acts behind it. Escape clears the search, then closes (asking first if
  there are unsaved changes). Group controls (option buttons, lists, the project choice, the unit
  table and its presets) are named by their row's label; each field's error is tied to it with
  `aria-describedby`, and each section has one polite summary of its errors.
- **Controls by type** (`components/settings/controls.tsx`): numbers with their unit and bounds;
  durations as a number and s / min / h, sizes as a number and MiB / GiB, both stored in SI and
  shown in the largest whole unit; a "No limit" (or other empty meaning) checkbox for settings
  that may be empty; options as buttons (up to three) or a select with each option's
  description; on/off; lists of folders or patterns; a choice of projects ("All projects" or
  some); the custom endpoint's API key, which is never filled in or read back (the page shows
  only "Key saved for <origin>", Replace and Remove; the input is uncontrolled, so a key being
  typed is in no attribute of the page); the display-unit table with SI and Imperial presets;
  read-only values with Copy (About this installation: data and state folders, component store,
  tools folder, the service address with the port the service answers on (`context.api_port`;
  in the desktop app the port it chose, see `docs/modules/desktop.md`), version, this computer).
- **Components** (Advanced): the update-check switch, the official source and other https
  sources are settings; below them, read-only, the official source's address, the component
  store and the external tools registered (`GET /api/components`). Installing, updating and
  removing components is not in the web page. **About** lists the solvers the service can use
  (`GET /api/solvers`), each available or why not.
- **External AI clients (MCP)** ends with "Connect a client": the `mcpServers` entry that starts
  this installation's `aeroforge-mcp` for this home (`context.mcp_client`), read-only, with
  Copy.
- **Each row** has its help, "Default: …" with Reset, a badge when a change takes effect later
  ("New chats", "When clients reconnect"), the lock badge on AI agent limits, a note when
  `aeroforge-server --workers N` overrides the value for this session, and its field error.
  Some help adds what the service knows: the computer's cores and memory, and for the memory
  budget per run the per-node cap the edited values give ("With 4 analyses at the same time,
  each analysis node may use at most 2 GiB"; `machineHelp` in `lib/settings.ts`).
  Errors come from the client's own checks first (Save stays disabled), then from the service's
  `details.fields`.
- **Saving.** Appearance (theme, units) applies at once. Every other section has Save / Discard
  and sends one batch with `expected`: the stored value each edit started from. Unsaved edits
  are registered as drafts (`state/drafts.ts`), so the desktop app defers an update. A
  `409 confirmation_required` opens a dialog listing each loosening as "old → new ·
  consequence", with Raise limits / Cancel. A setting changed in another window (a
  `settings.updated` event refetches `settings` and `assistant`) or a `409 settings_conflict`
  shows "Changed in another window to …" with Keep mine / Use the new value on that row.
- **A section that cannot be used** (an unknown key, a bad value) is marked in the section list
  and shows its offending fields and its effect, with Keep the valid fields (`repair`: drops only
  the bad keys; for a section with AI agent limits it asks first, since agents run again) and Reset section. An unreadable file
  offers Start from the defaults.
- **UI preferences** (`state/uiprefs.ts`): the theme and display units are the `ui` settings,
  shared by every window and origin. `localStorage` stays a cache for the first paint. The first
  time an origin syncs while the service has only the defaults, its own preferences are copied
  up once; after that the service's values win, and a local change (theme button, a unit
  picker, Settings) is sent to it. The origin counts as synced only once the copy-up is
  accepted, so a failed one is tried again; units the menus do not offer (an old cache's single
  string, an unknown symbol) are left out. The service also checks `ui.display_units`: each entry
  must map a known unit to a known unit of the same quantity, since display units decide how a
  bare number typed in Parameters is read.

## Keyboard map

`Mod` is ⌘ on macOS and Ctrl elsewhere. Every command is also in the palette.

The view shortcuts and the commit, run and cancel shortcuts are registered once, globally, in
`App.tsx`. A tab panel is mounted only while shown, so it cannot register a shortcut that shows itself.
Each shortcut works from any panel and opens the panel where its result appears:
- Mod+Enter shows Parameters.
- The run and cancel shortcuts show the graph.
- In the phone layout, the region switches too.

Alt+letter combos also match on `KeyboardEvent.code` (`KeyP`, `KeyI`), because macOS Option changes
`key` (Option+P → `π`). Shortcuts without Alt match on `key`, so they follow the keyboard layout.

| Keys | Action |
| --- | --- |
| Mod+K / Mod+Shift+P | Command palette (fuzzy search over every registered command) |
| Mod+, | Settings |
| Mod+Shift+L | Toggle light/dark theme |
| Mod+Shift+R | Refresh all data from the service |
| Mod+Alt+N | New project… |
| Mod+Shift+E | Focus the components tree |
| Mod+Enter | Commit staged parameter edits |
| Mod+Shift+Enter | Run all analyses |
| Mod+R | Run selected analysis (and upstream) |
| Mod+. | Cancel running analyses |
| Mod+Shift+K | Clear console |
| Alt+1 … Alt+6 | Viewport · Graph · Plots · Compare · Requirements · Report |
| Alt+P / Alt+I | Parameters / Results inspector (right pane) |
| Alt+0 | Console (bottom pane) |
| F / O / I / Shift+F / T / S | Viewport: fit · ortho↔persp · iso · front · top · side |
| Escape | Clear selection / close dialog or palette |
| Arrow keys on a pane gutter | Resize the pane (Shift for larger steps) |

Single-key shortcuts are ignored while a text field has focus.

## Layout

Wide screens get three resizable panes: explorer, workspace with output below, and inspector. At
760 px and below (`NARROW_QUERY` in `App.tsx`), the minimum pane widths leave no room for a centre.
The four regions then become tabs, each filling the screen: Explorer, Workspace, Inspector and Output.
All regions stay mounted, so the WebGL context and every command survive switching. At 390 px the page
has no horizontal overflow.

## Security

- **Content-Security-Policy.** `index.html` carries a CSP `<meta>` tag. `vite.config.ts` fills it from
  `csp.ts`.
  - The **build** policy is:

    ```
    default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; font-src 'self';
    connect-src 'self' ws://127.0.0.1:47611; manifest-src 'self'; object-src 'none'; base-uri 'none';
    form-action 'none'
    ```

    It has no inline code, no eval and no external origins. `img-src data:` is for the inline favicon.
    React's `style` props go through the CSSOM, which `style-src` does not restrict.
  - **Connections.** The browser reaches the API only through the UI origin (relative `/api/…` and
    `ws(s)://<page host>/api/events`, proxied to the service). `connect-src` therefore allows exactly
    that origin, over http(s) via `'self'` and over ws(s) explicitly. Set `AEROFORGE_UI_ORIGIN` at build
    time when the UI is served from another origin.
  - The **dev** policy (`vite` serve only) adds `'unsafe-inline'` to `script-src` and `style-src`, for
    the React Fast Refresh preamble and Vite's injected CSS. Its ws origin is the dev server's own.
  - **Response header.** `aeroforge-server --ui-dir web/dist` serves the build with the same policy
    as a `Content-Security-Policy` header. It adds `frame-ancestors 'none'`, which a meta tag cannot
    set:

    ```
    Content-Security-Policy: default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:;
      font-src 'self'; connect-src 'self' ws://<host>; manifest-src 'self'; object-src 'none';
      base-uri 'none'; form-action 'none'; frame-ancestors 'none'
    ```

    The header also sets `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer` and
    `Cross-Origin-Opener-Policy: same-origin`. `tests/unit/csp.test.ts` keeps the header
    (`aeroforge.server.app.ui_csp`) equal to `csp.ts` plus `frame-ancestors`.
  - **Connections when served by the API.** The build's meta policy lists the UI port's ws origin
    explicitly. On the API's own origin, the socket relies on `'self'`, which matches `ws:` on the
    same host and port in CSP Level 3. The e2e `served` project checks that the socket opens.
  - **Reports.** The API serves report files with
    `sandbox; default-src 'none'; img-src data:; style-src 'unsafe-inline'; base-uri 'none';
    form-action 'none'; frame-ancestors 'none'`. `report.html` also embeds a CSP meta tag with no
    script and no network, so the exported file stays inert when opened from disk.
- **Licences.** The production npm closure (all MIT) is listed with copyright lines and licence texts
  in `THIRD_PARTY_NOTICES.md`, Part C. `scripts/generate_notices.py` generates it from
  `web/package-lock.json` and the installed `web/node_modules`, and `--check` keeps it current. The
  build keeps the packages' `@license` comments, puts a banner pointing to the licence file at the top
  of each chunk, and emits `dist/THIRD_PARTY_LICENSES.md` (Vite `build.license`).

## Honest unavailable states

When the service lacks a capability, the UI shows `<Unavailable>` (`data-unavailable`). It names the
missing capability instead of showing an empty or fake widget. Current cases:

- **3-D viewport.** It needs a `GET /api/projects/{project}/…mesh…` route returning
  `aeroforge.mesh-payload/1`. The UI finds the route in the live `/openapi.json`, so it will light up
  without a UI change once the service adds the route.
- **Analysis graph.** The graph is empty when the project has no graph definition. The graph editor
  states when the service has **no analysis node types installed**.
- **Assistant.** Always present. With no agent CLI found it shows one calm line ("No AI agent
  found. Install Codex, Claude Code, Antigravity or OpenCode, or set a custom endpoint.") and a
  Re-scan button — no modal, toast, banner or badge. Opening the panel re-scans (cached
  probes); a provider that is not signed in shows its own login command for the user to run.
  Provider, model and effort pickers save a preference; the **Agent mode** toggle (on by
  default) is per chat. The chat streams live activity (tool calls, revisions with the
  `agent-applied · unreviewed` label, runs, failures) with links, a Stop button, "Undo this
  agent session" and, after undo, a confirmed deletion of projects the agent created
  ([design/ai-agents.md](../design/ai-agents.md)).
- **Results, plots and requirements.** These show "no results for this revision" until a run
  completes.

## Running

You need Node ≥ 22 and `uv`. Nothing is installed globally.

```sh
uv sync --all-extras                         # repo root: service + websockets
# dev mode: Vite on 47611 (strictPort), API without a served UI
uv run aeroforge-server --port 47610 --home ~/.aeroforge-dev --no-serve-ui   # API (127.0.0.1)
cd web && npm ci && npm run dev              # UI on http://127.0.0.1:47611; start it first
# open the link the server printed (single use, 5 min), or: uv run aeroforge ui

# built UI, served same-origin by the API with a CSP header (the default once web/dist exists):
(cd web && npm run build) && uv run aeroforge-server        # or: --ui-dir web/dist
# UI dev server on another port: allow its exact origin
uv run aeroforge-server --ui-origin http://127.0.0.1:5173
```

Vite proxies `/api` (including the WebSocket) and `/openapi.json` to `AEROFORGE_API_ORIGIN`, which
defaults to `http://127.0.0.1:47610`.

| Script | Purpose |
| --- | --- |
| `npm run typecheck` / `lint` / `test` | Run by `scripts/check.sh` and `scripts/check.sh --fast` |
| `npm run build` / `check:api` / `licenses` | Run by the full `scripts/check.sh` only |
| `npm run e2e` | Playwright against the real API and UI (see below) |
| `npm run gen:api` / `check:api` | Regenerate / verify the OpenAPI types |
| `npm run licenses` | Check that every locked npm package has an allowed licence |

### End-to-end test

`npm run e2e` (`scripts/e2e.mjs`) runs these steps:

1. Checks that the API and UI ports are free. They default to 47610 and 47611;
   `AEROFORGE_E2E_API_PORT` and `AEROFORGE_E2E_UI_PORT` select others. The API is started with
   `--ui-origin` for the chosen UI port, so the event stream works on alternate ports too.
2. Creates a fresh service home, `web/.cache/e2e-home`, and a fresh state directory for the token
   file, `web/.cache/e2e-state`. The tests never touch the user's own server or token.
3. Exports the reference aircraft fixture with `uv run`.
4. Builds the UI (`npm run build`). Set `AEROFORGE_E2E_SKIP_BUILD=1` to reuse `dist`.
5. Installs Chromium into `web/.cache/ms-playwright` if missing. This location is set by
   `PLAYWRIGHT_BROWSERS_PATH` and is git-ignored.
6. Lets Playwright start the real API, which also serves `dist` (`--ui-dir`), and the Vite dev UI,
   on the chosen ports. The API's output goes to `web/.cache/e2e-api.log`.

Nothing is mocked. There are two Playwright projects, and a third on request:

| Project | UI | Specs |
| --- | --- | --- |
| `dev` | Vite dev server on the UI port, proxying `/api` | all but `verify_web_desktop_engines.spec.ts` |
| `served` | the built UI on the API's own origin | `security.spec.ts`, `layout.spec.ts`, `verify_web_desktop_engines.spec.ts` |
| `served-webkit` (only with `AEROFORGE_E2E_WEBKIT=1`; needs `npx playwright install webkit`) | the built UI on the API's own origin in WebKit, the engine of the desktop app's window | `verify_web_desktop_engines.spec.ts` |

`e2e/fixtures.ts` signs every `page` in the way a user does. It mints a launch code with the token
from the token file, which is what `aeroforge ui` does, and opens `<ui>/#launch=<code>`. It also gives
`request` the bearer header. The existing specs only changed their import to `./fixtures`.

`e2e/security.spec.ts` checks the token bootstrap and access control against the live API:

| ID | Check |
| --- | --- |
| B1 | The launch link signs the tab in. The fragment is gone; the token is in `sessionStorage` only; no request URL or `Referer` carries the code or the token; the socket is open. |
| B2 | Replaying a used code gives 401. |
| B3 | Without the token: 401 over HTTP and the WebSocket is refused. With the token: 200, and the handshake returns 101 with `aeroforge.v1`. |
| B4 | A foreign `Origin` gets 403 even with the token: reads, writes, the exchange and the WebSocket. A page on another local port can read no API data, no token, and cannot open the socket. |
| B5 | The WebSocket opens from the UI origin with the token, and only from allowed origins. A rebound `Host` gets 421. |
| B6 | A tab without a token, or with a used link, shows the sign-in screen and makes no further API calls. |
| B7 | `aeroforge ui` (with `BROWSER` recording the URL) opens a redirect page holding a code, not the token, and the IDE signs in. Runs in `served` only, because the CLI opens the launch origin. |
| B8 | The served UI has the exact CSP header. A report is downloaded through the UI from a `blob:` URL and carries its CSP meta tag. Report files need the token. |
| B9 | The server log never contains the token, nor a live launch code (the start-up link goes to the owner-only `launch-url-<port>` file). |

The other specs:
- **`workflow.spec.ts`** runs this flow:
  1. Create a project.
  2. Run all.
  3. Edit the main-wing root chord to `5.5 ft`. The API must store exactly `5.5 × 0.3048`.
  4. See the affected nodes go stale with their reasons.
  5. Re-run.
  6. Check that every scalar result of every fresh node matches the API: SI value (`data-value-si`,
     exact), unit and provenance.
  7. Compare revisions.

  Its analysis steps need the service to report at least one node type and a graph template. With
  no analyses plugin installed, as on this branch, the test fails at the first graph assertion, and
  the UI shows the corresponding unavailable state.
- **`e2e/shortcuts.spec.ts`** checks the keyboard map from unmounted panels, that Mod+Enter commits,
  and the 390 px layout.
- **`e2e/settings.spec.ts`** opens Settings with the gear, Mod+, and the palette (and checks
  that shortcuts do not act behind it and where focus goes on close); saves a value and reads it
  back from the API; checks that an out-of-range value saves nothing, that raising an agent limit
  asks first, that the API key is in no attribute of the page while typed and never in any
  response, the conflict note between two writers, the repair of a section with an unknown key
  (with the confirmation for agent limits), that theme and units are kept by the service, the
  MCP client configuration and the About paths, and the full-screen sheet at 390 px. It puts the
  shared e2e home back to the defaults.
