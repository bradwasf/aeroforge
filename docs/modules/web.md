# Module: web (engineering IDE)

`web/` is the browser IDE for AeroForge: React 19, TypeScript, Vite, three.js and uPlot. It talks
only to the HTTP and WebSocket API of `aeroforge.service`. It has no data or computation of its
own: every number on screen comes from a service response, shown with its unit and provenance class.

## Architecture

```
web/src
  api/        schema.gen.ts (generated), client.ts (typed calls, ApiError, route discovery),
              query.ts (keyed cache + useQuery), hooks.ts (one hook per resource), live.ts (WebSocket)
  state/      app.ts (single store: project, revision, selection, layout, console, live overlay)
              events.ts (pure reducer for service events → node overlay + cache invalidations)
              edit.ts (staged edits, preview, commit), runs.ts (run/cancel, budget refusal),
              reports.ts (report job + polling): module state, so shortcuts work from any panel
  lib/        units.ts (unit table mirroring python/aeroforge/units.py), format.ts, frames.ts,
              model.ts (JSON-pointer helpers), dag.ts (layered layout), keys.ts, commands.ts, fuzzy.ts
  components/ bits.tsx (Provenance, QuantityText, Unavailable, …), Split.tsx, CommandPalette.tsx,
              NewProjectDialog.tsx
  panels/     Explorer, Parameters, GraphView + GraphEditor, Results, Plots, Compare, Requirements,
              Report, Runs, Console, Assistant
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
  process. The API exposes no instance or epoch id: `schemas/openapi.json`, `/api/health` and
  `service/events.py` on feat/service were checked. The client therefore detects a **sequence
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
- **Transport seams.** HTTP leaves through `http` (typed) or `rawFetch` (the OpenAPI document and
  discovered routes) in `api/client.ts`. The socket URL comes from `eventsUrl`, and the socket is
  opened in `live.ts` `connect`. The per-start API token (docs/api.md, "Web UI token bootstrap") is
  implemented in `api/auth.ts` (added on feat/desktop, T21): at start-up `main.tsx` moves `#token=…`
  from the URL fragment to `sessionStorage` and clears it from the address bar; an
  `http.use({ onRequest })` middleware and `rawFetch` send `Authorization: Bearer`, and the socket
  offers the subprotocols `aeroforge.v1, aeroforge.token.<token>`. **Still open:** the blocking 401
  message, and report/export links, which are plain `<a href>` downloads that cannot carry a header
  (docs/api.md item 5: fetch with the header and show a sandboxed `srcdoc` or a `blob:` download).
- **Unsaved work.** `state/dirty.ts` reports staged, uncommitted parameter edits to
  `PUT /api/activity/clients/{id}` (refreshed every 30 s, expiring after 120 s), so the desktop app
  never installs an update that would lose them (docs/design/desktop-updater.md §3.8).
- **Background jobs.** `POST …/reports` returns 202 with a job of kind `report`. `pollJob` polls
  `GET /api/runs/{id}` from 250 ms, doubling up to 2 s, until the job leaves `running`. The job's
  `result` is the report summary. The Report tab shows the job and its stage and can cancel it. The
  state lives in `state/reports.ts`, so a job keeps going while the tab is hidden.
- **Run budget.** `POST …/runs` can refuse with 409 `over_budget` when the pre-run estimate exceeds the
  memory budget. The graph view then shows:
  - the service's message and estimate: known peak-memory bound, budget, node count, workers, and the
    nodes without an estimate;
  - that only a human can override the budget, here in the UI.
  
  "Run anyway" is enabled only after an explicit confirmation checkbox, and it resends the same run with
  `override_budget: true`. The service also accepts that flag only from a human session. No command,
  shortcut or assistant path sends it, and a unit test checks the call sites.
- **Units.** The service stores SI. `lib/units.ts` mirrors the Python unit table, and a parity test
  compares the two. You can type input such as `36 ft`, `1.2 m`, `250 kt` or a bare number. A bare
  number takes the display unit chosen for that quantity. The text is sent unchanged to
  `POST /changes`, which validates it on the backend. Its errors (`error.details[].loc/msg`) are shown
  next to the field. The chosen display unit applies per dimension and is saved in `localStorage`.
- **Provenance.** `<Provenance>` shows the class reported by the service. The possible classes are
  `ai_hypothesis`, `analytical`, `solver_output`, `experimental_data`, `validated` and
  `human_approved`, and model-level `unreviewed`. The UI never infers or upgrades a class.
- **Approval is human-only.** Revision approval goes from the Explorer to
  `POST …/revisions/{r}/approve`. The HTTP layer mints the human capability from the local session.
  The Assistant panel cannot call approve, change graphs or commit edits.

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
has no horizontal overflow (e2e `S3`, verifier `V8b`).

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
  - **Production header (recommended).** Serve the same policy as a `Content-Security-Policy` response
    header and add `frame-ancestors 'none'`, which a meta tag cannot set:

    ```
    Content-Security-Policy: default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:;
      font-src 'self'; connect-src 'self' wss://<ui-host>; manifest-src 'self'; object-src 'none';
      base-uri 'none'; form-action 'none'; frame-ancestors 'none'
    ```

    The report HTML (`/api/projects/…/reports/…/report.html`) is a separate document served by the
    API, which sets no CSP of its own yet. That header is a service change.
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
- **Assistant.** It shows "not configured" with the service's configuration hints unless
  `GET /api/assistant` reports `enabled`.
- **Results, plots and requirements.** These show "no results for this revision" until a run
  completes.

## Running

You need Node ≥ 22 and `uv`. Nothing is installed globally.

```sh
uv sync --all-extras                         # repo root: service + websockets
uv run aeroforge-server --port 47610 --home ~/.aeroforge-dev   # API (binds 127.0.0.1)
cd web && npm ci && npm run dev              # UI on http://127.0.0.1:47611 (strictPort)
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

1. Checks that ports 47610 and 47611 are free. `AEROFORGE_E2E_API_PORT` and `AEROFORGE_E2E_UI_PORT`
   select others. The service accepts WebSocket connections only from the origin
   `127.0.0.1:47611` (`ALLOWED_ORIGINS`), so with another UI port the event stream is refused until
   the service makes that configurable.
2. Creates a fresh service home in `web/.cache/e2e-home`.
3. Exports the reference aircraft fixture with `uv run`.
4. Installs Chromium into `web/.cache/ms-playwright` if missing. This location is set by
   `PLAYWRIGHT_BROWSERS_PATH` and is git-ignored.
5. Lets Playwright start the real API and UI on the reserved ports.

Nothing is mocked. The flow is:
1. Create a project.
2. Run all.
3. Edit the main-wing root chord to `5.5 ft`. The API must store exactly `5.5 × 0.3048`.
4. See the affected nodes go stale with their reasons.
5. Re-run.
6. Check that every scalar result of every fresh node matches the API: SI value (`data-value-si`,
   exact), unit and provenance.
7. Compare revisions.

`e2e/shortcuts.spec.ts` checks the keyboard map from unmounted panels, Mod+Enter commits, and the
390 px layout.

The analysis steps need the service to report at least one node type and a graph template. With an
analyses plugin missing, the test stops at the first graph assertion, and the UI shows the
corresponding unavailable state.
