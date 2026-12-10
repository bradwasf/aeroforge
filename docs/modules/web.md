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
- **Typed client.** `openapi-typescript` generates types only, from the committed
  `schemas/openapi.json`. `openapi-fetch` (about 6 kB, MIT) is the runtime. The two together check
  paths, path and query parameters, bodies and responses at compile time, without a generated runtime
  or a code generator that needs Java. When the service changes its contract, `tsc` breaks. To
  regenerate, run `npm run gen:api`. `npm run check:api` fails if the generated file is stale.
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

So the nose points to three +Z and the right wing to three −X. The decoder `viewport/mesh.ts` checks
that `frame.to_three_js` in the payload matches this matrix (`sameFrameMatrix`). If it does not, the
decoder refuses the mesh instead of guessing. The Vitest suite tests the conversion, its inverse,
handedness, and the buffer transform.

## Keyboard map

`Mod` is ⌘ on macOS and Ctrl elsewhere. Every command is also in the palette.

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
| `npm run typecheck` / `lint` / `test` / `build` | The gate run by `scripts/check.sh` |
| `npm run e2e` | Playwright against the real API and UI (see below) |
| `npm run gen:api` / `check:api` | Regenerate / verify the OpenAPI types |
| `npm run licenses` | Check that every locked npm package has an allowed licence |

### End-to-end test

`npm run e2e` (`scripts/e2e.mjs`) runs these steps:

1. Checks that ports 47610 and 47611 are free.
2. Creates a fresh service home in `web/.cache/e2e-home`.
3. Exports the reference aircraft fixture with `uv run`.
4. Installs Chromium into `web/.cache/ms-playwright` if missing. This location is set by
   `PLAYWRIGHT_BROWSERS_PATH` and is git-ignored.
5. Lets Playwright start the real API and UI on the reserved ports.

Nothing is mocked. The flow is: create project → run all → edit the main-wing root chord to `5.5 ft` →
see the affected nodes go stale with their reasons → re-run → see results with provenance → compare
revisions.

The analysis steps need the service to report at least one node type and a graph template. With an
analyses plugin missing, the test stops at the first graph assertion, and the UI shows the
corresponding unavailable state.
