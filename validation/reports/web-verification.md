# Independent verification — `web/` engineering IDE (PR #28)

Verifier: an independent review sub-agent, not the implementer. Branch `verify/web`, from the
`feat/web` PR head `a3efb39`. Binding references: the project's internal contributor instructions (not in the repository), `docs/conventions.md`,
`ARCHITECTURE.md` and `docs/modules/web.md`.

**Method.** I did not rely on the PR description or the implementer's tests. Each check below
has its expectation and tolerance written in the test source before it was first run. The reference
values come from:
- the backend's own unit parser (`python/aeroforge/model/units.py`), run in the test as an oracle;
- exact integer arithmetic, for the frame matrix;
- `aeroforge.geometry.export` on `origin/feat/geometry` at `0c86dcc`;
- the live service, launched from this branch, read back through its API in the e2e tests;
- the WCAG 2.x contrast formula.

**Reproduce** (from `web/`):
```
npm ci
npm test                    # unit tests, incl. src/**/verify_*.test.ts
npm run e2e                 # real API + UI on 127.0.0.1:47610/47611 (Playwright starts and stops both)
npm run check:api && npm run licenses && npm audit
```

**Result.**
- **Unit tests.** 162 tests: 150 pass, and 12 are `it.fails` expected failures. Those 12 confirm
  defects D1 (×3), D2, D3, D4, D5, D6, D7, D8, D9 and D10. The verification tests are in
  `web/src/**/verify_*.test.ts`. The implementer's 55 tests still pass.
- **e2e tests.** `e2e/verify_web.spec.ts` has 5 tests. 2 pass and 3 are `test.fail` expected
  failures (D10, D11, D12). The implementer's `e2e/workflow.spec.ts` fails. Its only cause is
  that no analyses plugin is installed: see §3.
- **Quality gate.** `typecheck`, `lint`, `build`, `check:api` and `licenses` pass. `npm audit`
  reports 0 vulnerabilities. `scripts/check.sh --fast` passes.
- **Implementation changes.** None. I changed only test configuration:
  - `vitest.config.ts` now also includes `src/**/verify_*.test.ts`.
  - `tsconfig.app.json` now excludes `src/**/*.test.ts`, so Node-typed tests stay out of the app
    build.

  The production bundle hash is unchanged (`index-BHEt_RyU.js`).

---

## 1. Defects

Severity:
- **high**: wrong engineering value or a security hole.
- **medium**: wrong or missing behaviour a user will hit.
- **low**: robustness, hardening or compliance.
- **nit**: documentation or test quality.

| ID | Sev. | Location | Defect | Test |
|---|---|---|---|---|
| D1 | medium | `web/src/viewport/mesh.ts:64-71` | A mesh payload with **no** `frame` declaration, a `frame` without `to_three_js`, or no `units` is accepted. It is silently assumed to be structural/metres. Only *declared* mismatches are refused, although the docs say the decoder "refuses the mesh instead of guessing". | `src/viewport/verify_mesh.test.ts` E-M3 (3× `it.fails`) |
| D2 | medium | `web/src/api/live.ts:82`, `web/src/state/events.ts:61` | The client never resets `lastSeq`, but the service's `EventBus` seq is in memory and restarts at 1 with every server process (`service/events.py:33`). After an API restart, every event is dropped as a duplicate until the new seq passes the old high-water mark. In that window there are no run progress updates, no stale overlays and no cache invalidation. | `src/api/verify_live.test.ts` "defect D2" |
| D3 | low | `web/src/lib/units.ts:329` | `parseQuantity("1e308 km","m")` returns `ok` with `valueSi = Infinity`. The backend rejects it ("quantity overflows after unit conversion"). The UI previews `∞` instead of an error, though the commit is still rejected server-side. | `src/lib/verify_units.test.ts` "defect D3" |
| D4 | medium | `web/index.html`, `web/vite.config.ts` | There is no Content-Security-Policy, neither as a meta tag nor as a header. The API also sets none. Report HTML (`/api/projects/…/reports/…/report.html`) is served under the same origin through the dev proxy, so it relies only on `html.escape` in `service/report.py`. | `src/verify_static.test.ts` E-S4 |
| D5 | low | `web/src/lib/keys.ts:40-42` | On macOS, Option+letter changes `KeyboardEvent.key` (Option+P → `π`; Option+I is a dead key). Only digits fall back to `e.code`, so the documented **Alt+P / Alt+I** never match on a Mac. | `src/verify_static.test.ts` E-K2 |
| D6 | low | `web/src/lib/frames.ts:69` | `sameFrameMatrix` compares `Number(v)`, so `null` and `"0"` entries coerce to 0 and pass the frame check. | `src/viewport/verify_mesh.test.ts` E-M4 |
| D7 | low | `web/src/styles/tokens.css:45-46,58,62,88-89,101,105` | WCAG 1.4.3 requires 4.5:1 contrast, and UI text is 10.5–14 px. These fail it: `.faint` text (`--fg-3`) at 2.54–2.87 light and 3.04–3.46 dark; `--st-unavailable` at 2.85–4.30; light `--st-stale` (the "stale" state) at 3.72–4.20; and light `.dim` on inputs (`fg-2`/`bg-2`) at 4.35. `.faint` carries real information, such as the SI preview "→ 1.6764 m" and revision ids. | `src/verify_static.test.ts` E-A1 |
| D8 | low | `web/src/api/live.ts:39,96-100` | React StrictMode (`main.tsx`) runs start → stop → start in development. The first socket's `close` event arrives after the restart, which shows "events closed" and schedules a reconnect. That leaves **two** live sockets, and `stop()` closes only one. This was observed live: the server log shows `since=0` and `since=1` both accepted with no close between them. The seq dedupe hides the duplicate events. | `src/api/verify_live.test.ts` "defect D8" |
| D9 | low | `THIRD_PARTY_NOTICES.md`, build | The bundle redistributes React, react-dom, scheduler, three, uPlot, openapi-fetch and openapi-typescript-helpers (all MIT). It keeps no `@license` banners (0 in `dist/assets/*.js`), and `THIRD_PARTY_NOTICES.md` has no npm section. `scripts/license_audit.py` and `generate_notices.py` do not cover npm. | `src/verify_static.test.ts` E-L1 |
| D10 | low | `web/src/state/events.ts:138`, `web/src/panels/Explorer.tsx:69` | Revision events do not invalidate `projects`, so the project list's "N rev" stays stale. It showed "1 rev" after 2 commits (screenshot `ide-1600-light.png`). Separately, `revision_count ?? 0` would show a made-up "0 rev" when the API returns `null`. | `src/state/verify_events.test.ts`; e2e V9 (`test.fail`) |
| D11 | low | `web/src/App.tsx:226-229` | The layout is a fixed three-pane layout. At 390 px the page overflows horizontally by 57 px, and the centre workspace collapses to zero width (`ide-390.png`). | e2e V8b (`test.fail`) |
| D12 | medium | `web/src/App.tsx:147-151,163-165,177`; `panels/*.tsx` `useCommands` | Tab panels are mounted only while visible, and each registers its own shortcuts. As a result **Alt+2…Alt+6, Alt+P, Alt+I and Alt+0 do nothing unless that panel is already shown**. Mod+Enter (commit) only works while Parameters is shown. Mod+Shift+Enter, Mod+R and Mod+. only work while the Graph tab is shown. The palette also hides those commands. Only Alt+1 works everywhere, because the viewport stays mounted. | e2e V10b (`test.fail`) |
| D13 | low | `python/aeroforge/server/cli.py:14-22` (service, outside web/) | `port_is_free` binds without `SO_REUSEADDR`. On macOS, a just-closed connection (TIME_WAIT) makes it report "already in use" when nothing is listening. This broke two of my e2e runs. Reproduced on port 47625 (`port-check-timewait.txt`). | not encoded (service code) |
| D14 | nit | `web/e2e/workflow.spec.ts:62-70` | Even once analyses exist, the results step asserts only that *some* `q-*` element with *a* provenance tag is visible. No value is compared with the API. `.check().catch(() => undefined)` swallows a failure. The `5.5 ft` check reads only the UI field, never the stored value. V2 in `verify_web.spec.ts` covers that. | review |
| D15 | nit | `web/src/lib/units.ts:302-306` | The doc comment says the backend "parses compound expressions". It does not: `units.parse_quantity` accepts table symbols only. Both sides reject `5 lbf*s^2/ft`, as checked in the E-U2 corpus. | review |
| D16 | nit | `scripts/check.sh:16-27` | `--fast` skips the whole web gate (typecheck, lint, test, build), so the requested gate does not exercise `web/` at all. I ran the web steps separately. | review |

**Integration risk.** This is not a defect on this branch. Service PR #31 (from the T09 session)
changes two things:
- `POST …/reports` will return **202 with a background job**. `Report.tsx:27` expects the
  summary synchronously.
- `POST …/runs` can return **409 `over_budget`** (retry with `override_budget`).
  `GraphView.tsx:26` only shows this as an error.

`check:api` will flag the type change once `schemas/openapi.json` is regenerated.

## 2. Expectations, tolerances and results

| # | Check | Expectation / tolerance (fixed before running) | Result | Evidence |
|---|---|---|---|---|
| U1 | `5.5 ft` → m | `|x − 1.6764| ≤ 1 ulp(1.6764) = 2⁻⁵²`. The exact decimal is not a double. One rounded multiplication plus the rounding of 0.3048 is ≤ 1 ulp. | pass: `x = 1.6764000000000001`, 1 ulp above the nearest double of 1.6764. Bit-identical to Python `5.5*0.3048`. | `verify_units.test.ts` E-U1 |
| U2 | UI parser vs backend `parse_quantity` | 32-input corpus: compound expressions, aliases, case, whitespace, affine, wrong dimension, non-finite, overflow. Both must accept with `===` SI values, or both must reject. | 31/32 agree; `1e308 km` → D3 | E-U2 (oracle executed) |
| U3 | Display round-trip | Text typed with ≤ 8 significant digits is shown back verbatim. SI → display → SI is within 2 ulp relative for every table unit. | pass (8 cases; 110 symbols incl. aliases × 6 values) | E-U3 |
| U4 | Invalid input | It is rejected with a message, never coerced. | pass | E-U4; e2e V4: `5.5 kg` gives `aria-invalid`, the service error is shown and no revision is created |
| U5 | One conversion site | Only `lib/units.ts` holds factors. `fromSi` is used only in `format.ts`, `Parameters.tsx` and `Plots.tsx`. The factors are bit-identical to `units.py` (the implementer's parity test, re-run). | pass | grep of `src/`; `units-parity.test.ts` |
| U6 | Rounding never written back | With display unit ft, focusing and leaving every main-wing length field (Enter, blur) stages nothing. After committing an unrelated edit, the whole model is deep-equal to the parent except the edited pointer. | pass | e2e V3 (API read-back) |
| U7 | Backend-stored value | `5.5 ft` committed in the UI is read back from `GET …/model` as `=== 5.5*0.3048`. The field shows `1.6764`, and with ft selected `5.5 ft`. | pass | e2e V2 |
| F1 | Frame matrix | Derived independently: `R = [[0,−1,0],[0,0,1],[−1,0,0]]`; nose → +Z, starboard → −X, up → +Y. Tolerance 0 (integers). | pass | `verify_frames.test.ts` |
| F2 | Handedness | `det R = +1`, `RᵀR = I`, and `R(a×b) = Ra×Rb`. | pass | E-F1/E-F2 |
| F3 | Matches the geometry glTF export | The column-major 4×4 equals `_mat4_colmajor(GLTF_FROM_STRUCTURAL)`. | pass: both `[0,0,−1,0, −1,0,0,0, 0,1,0,0, 0,0,0,1]`; Python det = 1.0 | E-F3; `geo/gltf-colmajor.txt` |
| F4 | Mismatched meshes refused | Other frame, row-major/transposed matrix, left-handed matrix, identity, wrong length and non-m units are all refused. Undeclared frame/units must be refused too. | declared mismatches: pass; undeclared: **D1**; null coercion: **D6** | `verify_mesh.test.ts` |
| F5 | Exactly one transform | Buffers go through `structBufferToThree` once, with no root matrix also applied in `scene.ts`. This is bit-exact in f32. | pass | E-F4; grep of `viewport/` |
| C1 | 4xx/5xx/network | 403/404/409/422/503 become `ApiError` with status, message, code and details. FastAPI 422 `detail[]` is parsed. A 500 text body gives "HTTP 500". A network failure gives status 0, "API unreachable". | pass (real openapi-fetch runtime, scripted transport) | `verify_client.test.ts` |
| C2 | URL safety | Everything goes to same-origin `/api/`. Path params are encoded (`p 1/../x` → `p%201%2F..%2Fx`). | pass | C-E6 |
| C3 | Drift detection | `check:api` exits 1 after `schemas/openapi.json` is changed, and 0 after restore. The committed `openapi.json` equals the live `create_app().openapi()` (35 paths). | pass | `check-api-drift.log` |
| W1 | Ordering / dedupe | Each event is applied once, in order. Duplicates and older seqs are ignored. | pass | `verify_live.test.ts` |
| W2 | Reconnect | The first retry comes ≤ 1 s later with `since=<last seq>`. There is no reconnect after stop. | pass | E-W2/3 |
| W3 | Server restart | New events are still applied after the server restarts. | **D2** | E-W4 |
| W4 | Start/stop/start | Exactly one live socket remains, and the indicator says "open". | **D8** | E-W5 |
| W5 | Cancellation | Stale fetch responses are dropped (implementer's `query.test.ts`, re-run). Run cancellation is not verifiable: §4. | partial | — |
| S1 | Approval only by human UI | `api.approveRevision` is called only from `Explorer.tsx` (a button and a palette command). `Assistant.tsx` calls only `assistantChat` and `assistantStatus` and imports no command registry. Live: the Assistant shows "not configured" with no approve control. Approve → API `status: approved` with an approval record. Server side, every HTTP request acts as the startup human session, and the assistant goes through the agent gateway (`server/app.py:1-8`). | pass | E-S2; e2e V6 |
| S2 | No secrets | No keys, tokens, `AEROFORGE_*` env values, `import.meta.env` or absolute paths in the bundle or sourcemap. | pass | grep of `dist/` |
| S3 | No external requests | `index.html` references only `/` and `data:` URLs. The bundle has no fetchable external URLs; the only `http(s)` strings are XML namespace identifiers and React's error-doc URL. The CSS has no `url()`, `@import` or `@font-face`. Live: 0 requests to any origin other than `127.0.0.1:47611` during e2e V1–V7. | pass | E-S3; e2e V7 |
| S4 | CSP | A CSP is declared. | **D4** | E-S4 |
| S5 | XSS | No raw-HTML sinks in `src/`. A project named `verify <img src=x onerror=…>` and a commit message containing `<script>` render as text, with no script and no dialog. | pass | E-S1; e2e V5 |
| S6 | Localhost only | The dev and preview servers use `host: '127.0.0.1'` and `strictPort` (×2). The API binds 127.0.0.1. | pass | E-S3 |
| A1 | Keyboard map | The documented map equals the set of registered shortcuts, with no duplicates. Mod+K focuses the palette input. Escape closes it and returns focus. Alt+1 works from another tab. | pass | E-K1; e2e V10a |
| A2 | Documented shortcuts usable | Alt+2 from the Viewport and Alt+P from the Assistant switch tabs. | **D12**; on macOS also **D5** | e2e V10b |
| A3 | Contrast | ≥ 4.5:1 for text tokens on `bg-0/1/2`, light and dark. | `fg-0`, `fg-1`, `accent`, `err`, `warn` and `ok` pass; **D7** | E-A1 |
| A4 | Narrow width | No horizontal scroll at 390 px. | **D11** (57 px overflow) | e2e V8b |
| D1 | Lock and pinning | `package-lock.json` is committed. All 20 direct dependencies are exact versions. All 247 lock entries have `integrity`. | pass | `licenses-crosscheck.txt` |
| D2 | Licences | Runtime closure: 7 packages, all MIT. Dev-only: MPL-2.0 (lightningcss), CC-BY-4.0 (caniuse-lite data), Python-2.0 (argparse) and BlueOak-1.0.0 (minimatch). All are GPL-3.0-compatible, and none is in the bundle. The lock's `license` fields match the 216 installed `package.json` files exactly. `scripts/license_audit.py` does not cover npm. | pass (notices: **D9**) | `web-licenses.log`, `licenses-crosscheck.txt` |
| D3 | `npm audit` | 0 vulnerabilities. | pass | `npm-audit.log` |

## 3. End-to-end test against the live service

The service was launched from this branch by Playwright: `uv run aeroforge-server --port 47610`,
with a fresh home under `web/.cache/e2e-home`, and Vite on 47611. Nothing is mocked or routed.

- **`workflow.spec.ts` (implementer).** It **fails loudly**, with no skip, at line 33
  (`[data-testid^="node-"]` not found). The steps before it pass: the connection opens, the
  project is created from the fixture and the component tree appears. The UI shows the honest
  state "This project has no analysis graph — Missing capability: graph definition"
  (`e2e-baseline-graph-failure.png`).
  - The service, queried in-process, reports `node_types: 0`, `templates: 0`, `solvers: 0` and
    `plugin_problems: []` (`capabilities.txt`).
  - The missing analyses plugin is therefore the only cause. With no templates, the New-Project
    dialog selects "none".
- **`verify_web.spec.ts` (this verification).**
  - V1–V7 pass: capabilities, XSS, unit round-trip read back from the API, rounding not written
    back, wrong-dimension rejection, approval and assistant, and no foreign requests.
  - V10a passes.
  - V8b, V9 and V10b are `test.fail` and fail as expected (D11, D10, D12).
- **Does the e2e assert real backend-computed values?** The implementer's spec does not (D14).
  Mine checks the backend's stored SI values bit-exactly, through the API. No analysis result
  could be checked, because no analysis runs.

## 4. Not verified

- Analysis runs, stale reasons, results, plots, compare result deltas and run cancellation (Mod+.)
  in a live system. These need an analyses plugin, and none is installed.
- The 3-D viewport with a real mesh. The service has no mesh route, and `feat/geometry` is not
  merged. Decoding and the frame gate were checked at unit level against the geometry module's
  payload shape and matrix.
- Assistant chat in its enabled state. No endpoint is configured, and none should be for a test.
- Report HTML escaping and serving: this is backend code. It uses `html.escape`, but I did not
  test it under XSS input (see D4).
- Real-browser macOS Option-key behaviour for D5. Playwright synthesizes US-layout keys. D5 rests
  on the documented `KeyboardEvent.key` semantics, encoded as a unit test.
- Screen-reader behaviour, and contrast of non-text UI (state dots, focus ring).

---

## 5. Fix round (implementer, `feat/web`)

This section was written by the implementer, not the verifier. Sections 1–4 above are unchanged.
For each fixed defect, the verifier's `it.fails` / `test.fail` marker was flipped, so the original
test now runs as a normal test and passes. No verifier assertion was changed. The e2e specs read the
UI port from `AEROFORGE_E2E_UI_PORT` (default 47611), so they can run on other ports.

`origin/feat/service` (147c6a5) merged cleanly, so the client now targets its schema:
- `npm run gen:api` was re-run, and `check:api` passes.
- Reports are polled as 202 jobs.
- Runs show the 409 `over_budget` refusal, with a human-only override behind an explicit
  confirmation.

| ID | Status | Fix | Regression tests |
|---|---|---|---|
| D1 | fixed | `normalizeMesh` requires `units`, `frame` and `frame.to_three_js`. A missing declaration throws `MeshMetadataError` ("unavailable: mesh lacks frame/units metadata …"), which the viewport shows as an `<Unavailable>` state. | verifier E-M3 ×3; `tests/unit/mesh.test.ts` (7 undeclared variants). The implementer's "plain nested arrays" test now declares a frame and units. |
| D2 | fixed | The API has no instance/epoch id, so the client detects a **sequence regression**: the first event on a connection opened with `since=N` has `seq ≤ N`. It then resets the high-water mark and live overlay and refetches every query from REST. Every reconnect also refetches all queries, which covers a restart the regression cannot reveal. | verifier "defect D2"; `tests/unit/live.test.ts` (restart; no false positive on the same server; first connection) |
| D3 | fixed | `parseQuantity` rejects a non-finite SI result with the backend's message. | verifier "defect D3" (oracle corpus); `tests/unit/units.test.ts` |
| D4 | fixed | CSP meta tag in `index.html`, filled from `csp.ts` by a Vite plugin. The build policy is strict (no inline code, no external origins) and limits `connect-src` to the UI origin (http + ws). The dev-only policy adds inline allowances for Vite. The docs give the production header, with `frame-ancestors 'none'`. Report HTML served by the API still has no CSP header; that is a service change. | verifier E-S4; `tests/unit/csp.test.ts`; e2e V7 passes under the dev CSP |
| D5 | fixed | Alt+letter combos also match `KeyboardEvent.code`. | verifier E-K2; `tests/unit/keys.test.ts` |
| D6 | fixed | `sameFrameMatrix` requires finite JS numbers equal to ours. Mesh vertex and index entries must be numbers too. | verifier E-M4; `tests/unit/frames.test.ts`, `mesh.test.ts` |
| D7 | fixed | `fg-2`, `fg-3`, `muted`, `st-stale` and `st-unavailable` were darkened (light) or lightened (dark). The new tokens are ≥ 4.5:1 on bg-0/1/2 in both themes; fg-2/fg-3/stale/unavailable are ≥ 4.5:1 on bg-3 as well. | verifier E-A1; `tests/unit/contrast.test.ts` (every text token, both themes) |
| D8 | fixed | `startLive` sessions: stopping detaches handlers before close, and handlers ignore sockets they no longer own. | verifier "defect D8"; `tests/unit/live.test.ts` |
| D9 | fixed | `generate_notices.py` Part C covers the `web/package-lock.json` production closure, with copyrights and texts from `web/node_modules` (it refuses if out of sync with the lock), and `--check` covers it. The build keeps `@license` comments, adds a banner and emits `dist/THIRD_PARTY_LICENSES.md`. `check.sh` runs the notices check after `npm ci`. | verifier E-L1; `tests/test_generate_notices.py` (3 new) |
| D10 | fixed | Revision/head events (and local commits and approvals) invalidate `projects`. An unknown count shows "—". | verifier E-E1 and e2e V9; `tests/unit/events.test.ts`, `format.test.ts` |
| D11 | fixed | At ≤ 760 px the regions become tabs (Explorer, Workspace, Inspector, Output). All stay mounted. | verifier V8b; e2e `shortcuts.spec.ts` S3 |
| D12 | fixed | View, commit, run and cancel commands are registered globally in `App.tsx`. The actions live in `state/edit.ts`, `state/runs.ts` and `state/reports.ts`, and each opens its panel. | verifier V10b; e2e S1 (every view shortcut from unmounted panels), S2 (Mod+Enter with Parameters hidden, checked through the API) |
| D13 | **open** (service) | `port_is_free` on feat/service still binds without `SO_REUSEADDR`. That is service code, outside this round. | — |
| D14 | fixed | `workflow.spec.ts` checks the stored chord (`=== 5.5 × 0.3048`) through the API. It compares every scalar result of every fresh node with `GET …/results`: SI value exactly (`data-value-si`), unit and provenance. The `.catch` was removed. | — |
| D15 | fixed | The comment now says neither side parses compound expressions. | — |
| D16 | fixed | `--fast` runs `npm ci`, typecheck, lint and unit tests when `web/package-lock.json` exists. The full gate adds `check:api`, `licenses` and `build`. | — |

**Fix-round results** (measured on this branch after the fixes):
- **Unit tests.** `npm test`: 21 files, 191 tests, all passing, with no `it.fails` left. The
  verifier's 12 expected failures (D1 ×3, D2, D3, D4, D5, D6, D7, D8, D9, D10) now run and pass.
- **Python.** `pytest`: 437 passed, including 3 new `test_generate_notices.py` tests.
- **e2e.** `npm run e2e` against the live service from this branch (which includes
  `origin/feat/service` 147c6a5) on 127.0.0.1:47610/47611 ran 9 tests: 8 passed and 1 failed.
  - The passes are `shortcuts.spec.ts` S1–S3 and `verify_web.spec.ts` V1–V7, V8b, V9, V10a and
    V10b.
  - The failure is `workflow.spec.ts`, at its first graph assertion (`[data-testid^="node-"]` not
    found). The service reports `node_types: 0`, `templates: 0`, `solvers: 0` and no plugin problems,
    and the UI shows "Missing capability: graph definition". The cause is the same as in §3: no
    analyses plugin is merged yet. The D14 assertions come after that point and have not yet run
    against real results.
- **Gate.** `scripts/check.sh` (full) and `scripts/check.sh --fast` both end "All checks passed."

---

## 6. Combined re-check (web + service)

- Re-checked: `feat/web` at `7dedf16`, which includes `feat/service` (PR #31) and the service
  re-check branch `verify/service-fixes`. Worktree `.worktrees/recheck-web`, branch
  `verify/web-recheck`, 2026-12-10, macOS arm64 (Darwin 27.2), Python 3.13.18, FastAPI 0.166.0,
  Starlette 1.10.0, uvicorn 0.56.0, Vite 8.3.8, Node 24.22.2. Fresh `uv sync --all-extras
  --all-groups` and `npm ci` in this worktree (no copied `.venv`, `target/` or `node_modules`).
- Verifier: an independent agent, not the implementer. I did not change the implementation.
  New tests: `tests/verify_web_recheck_*.py` and `web/e2e/verify_recheck_*.spec.ts`. I also
  changed two verifier-side tests in `tests/verify_service_recheck_http.py` (§6.4).
- Threat model: the one in `SECURITY.md` and service-verification §9, so other OS users and other
  local web origins are in scope. Code running as the same OS user is out of scope, except where
  the design itself claims to protect against it, for example the "worthless once used" claim
  about copies of the launch code.

### 6.1 Expectations (written before running anything)

I wrote these from reading `server/security.py`, `server/app.py`, `server/cli.py`,
`aeroforge/cli.py`, `web/src/api/{auth,client,live}.ts`, `web/src/panels/Report.tsx`,
`web/vite.config.ts`, `web/csp.ts`, `docs/api.md`, `docs/modules/web.md` and `SECURITY.md`.
"Expected FAIL" marks a suspected defect. Outcomes are in §6.2.

| # | Expectation | Pass rule |
|---|---|---|
| C1 | **Code format and KDF.** A code is 75 base64url characters and decodes to 56 bytes, laid out as `expiry(8) ‖ nonce(16) ‖ mac(32)`. An independent re-implementation of the documented formula reproduces the MAC bit for bit: `K = HMAC-SHA256(key=token, msg="aeroforge-launch-code-v1")` and `mac = HMAC-SHA256(K, context ‖ expiry ‖ nonce)`. That is a standard HMAC-as-PRF key derivation, not custom crypto. Expected PASS. | exact bytes |
| C2 | **Minting does not leak the token.** No code, decoded code, `/api/auth/launch-code` response or redirect page contains the token or `K`. 1000 nonces are all distinct. Expected PASS. | exact |
| C3 | **Replay.** A used code is refused, including every base64 variant that decodes to the same bytes: the other values of the 2 unused trailing bits, `+`/`/` in place of `-`/`_`, an `=` pad, whitespace. A variant used first burns the original. Refused exchanges (no Origin, foreign Origin) do not burn the code. Expected PASS, because the replay set is keyed on the decoded nonce. | exactly one success per nonce |
| C4 | **Race.** 64 threads redeem one code at the same time: exactly one wins. Live: 24 concurrent HTTP exchanges of one code give exactly one 200, and the rest 401. Expected PASS (the check and the insert run under one lock). | exactly 1 |
| C5 | **Expiry boundaries** (fake clock). Accepted at `expiry − 1 ms`; refused at `expiry` and later. A code with `expiry = now + 305` is accepted; one with `now + 305 + 1` is refused. Expected PASS. | exact |
| C6 | **Clock changes.** The wall clock jumps forward past a used code's expiry, so the replay set is purged, then steps back. Replaying the used code must still fail. Expected **FAIL**: the replay set is purged by wall-clock expiry and nothing ties it to monotonic time. | used code refused |
| C7 | **Forged or truncated codes.** Every refusal is a 401 or 422, never a 500: a flipped bit in each of the 56 bytes, codes of 74 and 76 characters, non-ASCII, a non-string `code` (number, list, null, object), `code` over 256 characters, a missing `code`, extra fields, and a code minted under another token. Expected PASS. | exact |
| C8 | **Timing.** The MAC is compared with `hmac.compare_digest`, and only after public checks (length, base64). The expiry and nonce are checked after the MAC. A source check plus a spy on `compare_digest` confirm this. Expected PASS. No statistical timing measurement: loopback jitter far exceeds a 32-byte comparison. | static + spy |
| C9 | **Origin-forging local process without a code.** It gets 401 for every junk code, and junk never grows the replay set (no memory DoS). Without `Origin` → 401; with a foreign `Origin` → 403. The token-free exchange still enforces the body limit (413 above `--max-body-bytes`) and JSON only (415). Expected PASS. | exact; `len(_used)` unchanged |
| C10 | **Printed launch code.** stdout holds a code and never the token. A log redirected with the default umask is 0644. While the code is live, any process (another OS user included) that reads it can redeem it with a forged `Origin`. That is a 300 s window that exists even when the user signs in with `aeroforge ui` instead. Expected: works as designed, but **FAIL** against the RS2 concern (other users reading a redirected log): the documented residual names only "a same-user process". | code not live in a non-terminal log, or the risk documented |
| C11 | **UI-port squatting.** Without `--ui-dir`, the launch origin is a port the server does not hold (47611 by default). A process that holds that port when the user opens the link gets the code from the fragment and can redeem it, because its `Origin` is a UI origin. This is inherent in a separate-port UI, and it was worse before (the token itself went to 47611). Expected: not mentioned in the residual risks → **FAIL** (doc, Low). | documented |
| C12 | **sessionStorage and XSS.** `src/` has no raw-HTML sinks: no `dangerouslySetInnerHTML`, `innerHTML`, `outerHTML`, `insertAdjacentHTML`, `document.write`, `eval`, `new Function`, string `setTimeout`, or `href`/`src` taken from API data. The only `href` assignment is the `blob:` URL. In the served UI (build CSP header plus meta), an injected inline `<script>`, an `onerror` attribute, `eval` and a `javascript:` URL do not run, and each raises a `securitypolicyviolation` event. Under the Vite dev CSP, inline script runs, as documented. Expected PASS. | 0 executions in `served`; violations reported |
| C13 | **WebSocket token.** The handshake response selects only `aeroforge.v1` and never echoes `aeroforge.token.*`. The token is not in the uvicorn log, including WebSocket lines. A foreign origin is refused before any data is sent. Expected PASS. | exact |
| C14 | **`aeroforge ui` and its files.** `ui-origin-<port>` and `open-ui-<port>.html` are 0600 in a 0700 directory. The first holds only the validated origin. A tampered origin file (non-loopback, a path, junk) makes `read_launch_origin` return `None`, and the CLI falls back to the default. A symlink planted at either path is replaced, not followed. Both files are removed at shutdown. Expected PASS. | exact |
| C15 | **`--ui-origin` validation.** Refused: wildcards, a path or `/`, a query, a fragment, userinfo, no port, port 0 or 65536, a non-loopback host, `0.0.0.0`, `127.1`, `2130706433`, `[::ffff:127.0.0.1]`, `[0:0:0:0:0:0:0:1]`, `localhost.`, upper case, `ws://`, `file://`, `null`, surrounding whitespace, and a `%25` zone id. Accepted: `http(s)://127.0.0.1:P`, `127.0.0.2:P`, `localhost:P` and `[::1]:P`. Expected PASS; a leading-zero port (`:05173`) is a possible nit. | exact |
| C16 | **One list.** With `ui_origins=[X]`, X is accepted, and the defaults refused, by the Host check (421), the HTTP Origin check (403), the CORS preflight grant, the guard's WebSocket check, the WebSocket handler's own check, and the exchange. Neither `PUT /api/settings` (extra fields → 422) nor any agent or MCP tool can change the list. Expected PASS. | exact |
| C17 | **Static serving (`--ui-dir`).** None of these leaves the directory: encoded, double-encoded, backslash, NUL, absolute or `//` variants, or a symlink inside the directory pointing outside. `//api/…`, `/./api/…` and `/API/…` never reach an API route without the token. A foreign `Host` gets 421 on static files. Every static response, 404s included, has the CSP with `frame-ancestors 'none'`, `nosniff`, `no-referrer` and COOP. `.js` is served as `text/javascript`, `.css` as `text/css` and `.html` as `text/html`. A file in the directory named like an API route (`openapi.json`, `api/health`) never shadows that route. A non-GET method on a static path needs the token. Expected PASS. | exact |
| C18 | **Vite dev server.** With `cors: false`, there is no `Access-Control-Allow-Origin` for a foreign origin. DNS rebinding against Vite: `Host: rebind.example:<ui>` gets 403 from Vite's default `allowedHosts`, both for `/` and for the `/api` proxy. The proxy forwards `Host`/`Origin` unchanged, so the API refuses a foreign `Origin` (403) and an unlisted `Host`. `/@fs/` with a foreign `Host` → 403. Expected PASS. | exact |
| C19 | **RS1–RS5.** RS1: `/docs`, `/redoc` and `/docs/oauth2-redirect` → 404, and no served HTML references an external script. RS2: the token is not printed, and the printed launch link works exactly once. RS3: the outward-rounding test passes. RS4: premise gone (no Swagger page); retargeted. RS5: `SECURITY.md` lists every token-free path. Expected PASS. | exact |
| C20 | **Earlier web items D1–D16.** The verifier unit tests `src/**/verify_*.test.ts` and e2e `verify_web.spec.ts` V1–V10 pass after the merges. Expected PASS (D13 was fixed on the service side). | all pass |
| C21 | **Implementer test adaptations.** `test_launch_url_carries_only_a_launch_code_in_the_fragment`, `test_cli_ui_opens_an_owner_only_redirect_page`, `fixtures.ts`, and the import-only changes to `verify_web`/`workflow`/`shortcuts`: no assertion weaker than before. Expected PASS. | review + diff |
| C22 | **`workflow.spec.ts`.** It fails at its first graph assertion only, because the service reports 0 node types and 0 templates. Expected as stated. | failure line + `/api/health` counts |
| C23 | **Reports as `blob:` downloads.** Clicking a report file triggers a download from a `blob:` URL on the UI origin. It opens no new page and renders nothing in the UI. The blob is revoked. A project name with markup appears escaped in the downloaded `report.html`, and the file opened from disk runs no script (meta CSP plus escaping). Expected PASS. | 0 popups, 0 dialogs |

### 6.2 Results against the expectations

Tests:
- `tests/verify_web_recheck_bootstrap.py`: in-process, crypto oracle, TestClient and raw ASGI;
- `tests/verify_web_recheck_live.py`: real `aeroforge-server` subprocesses and a real Vite dev
  server, on free ports in 47720–47739, 127.0.0.1 only, raw sockets;
- `web/e2e/verify_recheck_browser.spec.ts`: Chromium against the live API and UI.

Python result: **150 passed, 9 xfailed (strict)** in the two new files (110 in-process tests, 49 live). With the retargeted `verify_service_recheck_http.py`: 257 passed, 9 xfailed. I re-ran every strict xfail with `--runxfail`, and each fails for
the reason in its marker (quoted in §6.3). e2e result: `npm run e2e` on 127.0.0.1:47740/47741 ran 28 tests: **26 passed, 1 failed, 1 skipped**. The failure is `workflow.spec.ts`, C22. The skip is B7 in `dev`, by design: it runs in `served` and passes there. Included: `verify_recheck_browser.spec.ts` RC1–RC5, 5/5 pass. Full gate: `bash scripts/check.sh` (full): **All checks passed**. That covers cargo fmt, clippy and tests; ruff; web typecheck, lint and 209 unit tests; pytest **1154 passed, 9 xfailed** (exactly the nine above); cargo-deny; licences; notices; pip-audit; API types; npm licences; build.

| # | Outcome | Evidence |
|---|---|---|
| C1 | **PASS** | An independent re-implementation of the documented formula reproduces a minted code bit for bit. The code is 75 characters, decodes to 56 bytes, and `expiry = mint time + 300`. `K = HMAC-SHA256(key=token, msg=context)` is HMAC used as a PRF-based KDF, a single-block HKDF-Expand style derivation and a standard construction: no custom primitive, no bare hash of the key. The MAC is HMAC-SHA256 under `K` over `context ‖ expiry ‖ nonce`. |
| C2 | **PASS** | 1000 codes: none contains the token or `K`, as text or as decoded bytes, and all 1000 nonces are distinct. The `/api/auth/launch-code` body holds no token and sends `Cache-Control: no-store`. Minting needs the token (401 without it). `aeroforge ui` mints offline, from the token file only. |
| C3 | **PASS** | Each code has 4 other spellings of the same bytes, from the 2 unused trailing bits and the `+`/`/` alphabet that the lenient decoder accepts. After use, all of them are refused, and a variant used first burns the original: the replay set is keyed on the decoded nonce. `=` padding and whitespace are refused by the length check. Exchanges refused for a missing `Origin` (401) or a foreign or `null` `Origin` (403) do not burn the code. |
| C4 | **PASS** | In-process: 20 rounds of 64 threads behind a barrier, exactly one winner each round. Live: 3 rounds of 24 concurrent HTTP exchanges, each `[200] + [401]×23`. |
| C5 | **PASS** | With a fake clock: accepted at `expiry − 1 ms`, refused at `expiry` and at `expiry + 1 ms`. `ttl = 305` accepted, `306` and `10⁹` refused. A small backward step (−10 s) refuses a fresh code (expiry > now + 305) rather than extending its life; once the clock is back, the code works. |
| C6 | **FAIL as expected** → **RW1** | Clock moved forward 400 s, then any redeem (which purges the replay set), then the clock moved back 400 s: the used code is accepted a second time. |
| C7 | **PASS** | All 112 single-bit flips (bits 0 and 7 of each of the 56 bytes) are refused. Codes of 74 and 76 characters, empty, non-ASCII, non-string types and a code from another token are refused. Over HTTP, 13 malformed bodies (number, null, list, object, empty, 257 characters, missing field, extra field, non-ASCII, JSON array or scalar) all give 401 or 422, never 500, and never the token. |
| C8 | **PASS** | `redeem` compares the MAC with `hmac.compare_digest(mac, want)` before it reads the expiry or touches the replay set. There is no `==` on MAC values. A spy shows exactly one 32-byte/32-byte `compare_digest` call for a forged code. The steps before it (type, length 75, base64, length 56) depend only on public input. The bearer check uses `compare_digest` too. |
| C9 | **PASS** | 300 junk codes with a forged UI `Origin`: all 401, and the replay set did not grow (only authentic codes are stored, so there is no memory DoS). The token-free path still enforces 413 (body over `max_body_bytes`) and 415 (`text/plain`). GET/PUT/DELETE/PATCH on the exchange path → 401, so only a UI-Origin POST is token-free. Without a code, an Origin-forging local process gains nothing. |
| C10 | **FAIL as expected** → **RW2** | stdout holds a code (75 characters) and never the token. The code works once (200, then 401). A stdout file created under umask 022 is 0644, and the server does not tighten it. A no-token process that reads it redeems the code with a forged `Origin: http://localhost:47611` and gets the token. The documented residual covers only "a same-user process that reads the server's terminal output". |
| C11 | **FAIL as expected** → **RW3** | With `--ui-origin http://127.0.0.1:Q`, where Q was already bound by another socket, the server starts without a warning and prints `http://127.0.0.1:Q/#launch=…`. The holder of Q, with that `Origin`, redeems the code → 200 with the token. Not in the residual risks. |
| C12 | **PASS** | `src/` audit: no `dangerouslySetInnerHTML`, `innerHTML`, `outerHTML`, `insertAdjacentHTML`, `document.write`, `eval`, `new Function`, `srcdoc`, iframe, markdown renderer, or `href`/`src` from data. The only `href` is the `blob:` URL in `downloadFile`. **Served UI** (RC1): an injected inline `<script>`, an `onerror` handler, `eval`, `new Function`, a string `setTimeout`, a `javascript:` URL, a `data:` script and an external script all fail to run. A `fetch` carrying `sessionStorage` to another origin is blocked, and the external script load fails with Chrome's `csp` block. `securitypolicyviolation` events report `script-src-elem`, `script-src-attr`, `script-src` and `connect-src`. **Dev UI** (RC2, fact): inline script, inline handlers and `javascript:` URLs run, as `SECURITY.md` says. `eval` and exfiltration stay blocked. Harness note: `eval` called synchronously inside `page.evaluate` *did* run in both modes. Chrome's `Runtime.evaluate` allows eval for that call (`allowUnsafeEvalBlockedByCSP`, default true). Moved to a later event-loop task, it is blocked, so it is not a page defect. |
| C13 | **PASS** | The live handshake answers `101` with exactly one `Sec-WebSocket-Protocol: aeroforge.v1`, whatever the offer order. The token is not in the response head. A foreign `Origin` → 403 with nothing echoed. The uvicorn log (WebSocket lines included) never contains the token. A WebSocket is not subject to CORS, so other origins see only the handshake refusal. |
| C14 | **PASS** | `ui-origin-<port>` and `open-ui-<port>.html` are 0600 in a 0700 directory. The origin file holds only the validated origin and a newline. A planted symlink at either path is removed and replaced; its target is untouched. 7 tampered origin files (foreign host, path, junk, empty, two lines, `0.0.0.0`, `javascript:`) give `read_launch_origin → None`, and `aeroforge ui` falls back to `http://127.0.0.1:47611`. The page holds the code, never the token. Both files are removed at shutdown (live, served case). The redirect page embeds the URL with `json.dumps` in a `<script>`. The URL is a validated origin plus base64url, so it cannot break out of the script. |
| C15 | **PASS**, plus nit **RW5** | 7 loopback forms accepted. 50 bad forms refused, including `127.1`, `2130706433`, `0x7f000001`, `127.000.000.001`, `[::ffff:127.0.0.1]`, `[0:…:1]`, a `%25` zone, `[::]`, `localhost.`, mixed case, `+80`, `0x50`, embedded tab or newline, backslashes and scheme-relative forms. The CLI exits 2 with `--ui-origin: …` before binding, and writes no token file. A leading-zero port (`:05173`, `:0080`) is accepted verbatim (RW5). |
| C16 | **PASS** | With `ui_origins=[X]`, the guard's `origins`, CORS `allow_origins`, the Host allow-list (+ `127.0.0.1:5173`), `ui_origins` and `launch_origin` all come from the same list. X works, and the defaults are refused: Origin 403, Host `127.0.0.1:47611` → 421, no CORS grant on the preflight, exchange 403. The WebSocket handler's own check, driven through `app.router` with the guard bypassed, closes for the old default and accepts X with `aeroforge.v1`. `PUT /api/settings` with `ui_origins` at either level → 422, and the list is unchanged. No agent tool schema mentions origin, host, token, launch or ui_dir. Outside `server/`, only `aeroforge/cli.py` (`aeroforge ui`, read-only) uses these names. |
| C17 | **PASS**, plus nit **RW4** | `.js` → `text/javascript`, `.css` → `text/css`, `.html` → `text/html`. The CSP ends with `frame-ancestors 'none'`, plus nosniff, `no-referrer` and COOP on every served file. 22 traversal variants (encoded, double-encoded, overlong UTF-8, backslash, `;`, symlinked file and directory) and 7 absolute, NUL or `//` forms → 404, never the outside file, never a 500. `/openapi.json` and `/api/health` answer from the API even with same-named files in the directory. `/api/nothere`, `/api/projects/`, `/api` and `/api/` without the token → 401. 9 path variants (`//api/…`, `/./api/…`, `/API/…`, `%61pi`, `%2f`, …) never return project data. A foreign `Host`, `127.0.0.1.:P` or a junk port → 421. POST/PUT/DELETE/PATCH on `/` → 401. The served origin is a UI origin and the launch origin. **RW4:** a static 404 is FastAPI's JSON without the UI headers. **Observation:** *with* the token, an unknown `/api/<x>` falls through to the static mount, so a file `dist/api/<x>` would be served. A real build has no `api/` directory, and no API route is shadowed, so this is not a defect. |
| C18 | **PASS** | Vite 8.3.8 on a free port, in front of a live API: `Host: rebind.example:<v>` → 403 for `/`, `/api/health`, `/api/projects`, `/@fs/etc/passwd` and `/src/main.tsx` (default `allowedHosts`), so the proxy is never reached. No `Access-Control-Allow-Origin` from Vite for a foreign `Origin`, on a GET or a preflight (`cors: false`). Through the proxy, the API decides: UI `Origin` → 200; foreign `Origin` and the API's own origin → 403. `Host: localhost:<v>` is accepted by Vite but → 421 from the API, which shows that `Host` is forwarded unchanged. The exchange through the proxy: foreign `Origin` → 403, UI `Origin` → token. `/@fs` outside the root, `..` forms and `.env` do not leak `/etc/passwd`, `pyproject.toml` or `pyvenv.cfg`. |
| C19 | **PASS** | RS1: `/docs`, `/redoc` and `/docs/oauth2-redirect` → 404. The served HTML references no external script (RC1 saw no third-party request), and `/openapi.json` holds no CDN URL. RS2: the token is not printed, and the printed link works exactly once (retargeted test). RS3: `test_printed_enclosure_is_not_narrower_than_the_real_one` passes. RS4: retired and retargeted (§6.4). RS5: `SECURITY.md` names `/api/health`, `/openapi.json`, `/api/auth/exchange`, the `--ui-dir` static files and the disabled `/docs`. |
| C20 | **PASS** | `npm test`: 22 files, 209 tests, all pass, including the 107 first-round verifier tests in `src/**/verify_*.test.ts` (D1–D10), with no `it.fails` left. e2e `verify_web.spec.ts`: V1–V7, V8b, V9, V10a and V10b pass (D10, D11, D12, D14 hold). D13 holds: immediate restarts on the same port in every live suite. D16: `check.sh --fast` runs `npm ci`, typecheck, lint and unit tests. D4 is superseded by the stronger served CSP (C12, C17). |
| C21 | **PASS**, plus doc nit **RW6** | `test_launch_url_carries_only_a_launch_code_in_the_fragment` checks the new format exactly and adds `"token" not in u`. Single use and lifetime are covered in `test_server_ui_auth.py` and the new live test. `test_cli_ui_opens_an_owner_only_redirect_page` is **stronger** than before: it runs a live server and checks that the page holds no token, the code is 75 characters, the page mode is 0600, no `Origin` → 401, foreign → 403, UI → token, replay → 401, both files removed at shutdown, and the agent context is refused. Its docstring wrongly says the CLI "asks the running server" (RW6). `verify_web.spec.ts`, `workflow.spec.ts` and `shortcuts.spec.ts` differ only in the import (`./fixtures`) plus a one-line comment (`git diff 43aa9ff 7dedf16`). `fixtures.ts` signs in through the real bootstrap: it opens `#launch=<code>` with no injected storage, and its `request` carries the bearer header and no `Origin`. No assertion was removed or loosened. |
| C22 | **as expected** | `workflow.spec.ts:57`: `[data-testid^="node-"]` not found after 30 s. The steps before it pass (sign-in, project creation, Graph tab). `/api/health` on this branch: `node_types 0, templates 0, solvers 0, plugin_problems []`. The missing analyses plugin is the only cause; every other spec in the same run passes against the same server. |
| C23 | **PASS** | RC3: the project name `rc3 <img src=x onerror=alert(1)><script>alert(2)</script>`. Clicking `report.html` fires a download whose URL is `blob:http://127.0.0.1:<api>/…` (the UI origin). No new page, no iframe, no dialog. The file contains `&lt;script&gt;alert(2)&lt;/script&gt;` and no `<script` or `<img … onerror`. Its CSP meta comes before `<title>`. After 11 s the blob URL can no longer be fetched (revoked). Opened from disk (`file://`), no dialog. **Assessment:** dropping the in-UI rendering removes the risk that a report document inherits the UI's privileges. A `blob:` document would share the UI origin and its `sessionStorage`. The download attribute keeps it from being navigated to. Defence in depth: if a `blob:` document were ever rendered, it would inherit the UI's CSP (`script-src 'self'`) and its own meta CSP, and the report HTML is escaped (`html.escape`). The served report file keeps `sandbox` and `frame-ancestors 'none'`. Trade-off: the user can no longer preview the report inside the IDE. |

### 6.3 Defects found in this round

No Critical, High or Medium defect. Each test below is a strict xfail. Re-run with `--runxfail`,
each fails with the message quoted.

| ID | Sev. | Location | Defect | Test (strict xfail) |
|---|---|---|---|---|
| RW1 | Low | `python/aeroforge/server/security.py:294` (`LaunchCodes.redeem`) | The replay set is purged by **wall-clock** expiry. Suppose the clock jumps forward past a used code's expiry, any later redeem then purges the set, and the clock steps back. The used code is then accepted again ("a used launch code was accepted a second time"). An attacker needs a used code (from a log, the history, the redirect page) plus a forward-then-back clock step, which is rare but can happen with manual or NTP step corrections. **Fix:** drop an entry only when its wall-clock expiry has passed **and** it is older than `ttl_s + 5` s on `time.monotonic()`. | `verify_web_recheck_bootstrap.py::test_c6_used_code_stays_used_across_a_forward_then_backward_clock_jump` |
| RW2 | Low | `python/aeroforge/server/cli.py:160-162`; `docs/modules/web.md:165-171`; `SECURITY.md` "Known limits" | The start-up link carries a **live** code for 300 s even when stdout is not a terminal. A redirected log (`> server.log`, a supervisor) gets the launcher's umask, 0644 under umask 022. Any process that reads the log in that window, **including another OS user**, redeems the code with a forged `Origin` and gets the token. This is the RS2 scenario narrowed from "server lifetime" to 300 s and single use, but not closed. The code is live even if the user signs in with `aeroforge ui` instead. The residual-risk list names only "a same-user process that reads the server's terminal output". **Fix (either):** print a live code only when `sys.stdout.isatty()` (otherwise print "run `aeroforge ui`"); or document the log-file case and advise an owner-only log. | `verify_web_recheck_live.py::test_c10_printed_code_in_a_log_file_is_not_a_cross_user_credential` |
| RW3 | Low | `python/aeroforge/server/app.py:177` (launch origin = first UI origin, `:45` defaults to 47611); `docs/modules/web.md:165`; `SECURITY.md` | Without `--ui-dir`, the launch link points at a port the API does not hold (47611 by default). Whatever holds that port when the user opens the link (for example another OS user's process started before Vite, which then fails on `strictPort`) receives the fragment. Its `Origin` is a UI origin, so it can redeem the code and get the token. It is inherent in a separate-port UI and was worse before this change (the token itself went to 47611). The design is sound; the gap is that the residual risks do not say so. **Fix:** add it to the residual risks next to "prefer `--ui-dir`". Optionally make the served UI the default when `web/dist` exists. | `verify_web_recheck_live.py::test_c11_ui_port_squatting_is_a_documented_residual` |
| RW4 | Nit | `python/aeroforge/server/app.py:76-110` (`_UiFiles`) | A 404 from the static mount (missing file, refused traversal) is rendered by FastAPI's exception handler outside the header wrapper. It is `application/json` `{"detail":"Not Found"}` with no CSP or `frame-ancestors`, no `nosniff`, no `Referrer-Policy` and no COOP. The body is inert JSON, so this is hardening and consistency only. **Fix:** catch the `HTTPException` in `_UiFiles` and send the 404 through `send_with_headers`, or add the headers in an exception handler for non-`/api` paths. | `verify_web_recheck_live.py::test_c17_static_404s_carry_the_ui_headers` (×3) |
| RW5 | Nit | `python/aeroforge/server/security.py:304-335` (`validate_ui_origin`) | `http://127.0.0.1:05173` and `http://localhost:0080` are accepted verbatim. Browsers serialise the origin as `:5173`, so the entry never matches a real `Origin`. It adds `127.0.0.1:05173` to the `Host` list, which is still loopback, so this is harmless. It is not the "exact origin" the docs promise. **Fix:** require `u.netloc` to end in `f":{u.port}"` with no leading zero. | `verify_web_recheck_bootstrap.py::test_c15_leading_zero_port_is_refused` (×2) |
| RW6 | Nit | `docs/api.md:199`; `tests/test_server_security.py:740` (docstring) | The CLI section says `aeroforge ui` "asks the server for a new launch code". It mints offline from the token file (`aeroforge/cli.py` `_open_ui`), as `docs/api.md`'s own auth section and `docs/modules/web.md` say. | `verify_web_recheck_bootstrap.py::test_rw6_docs_describe_how_aeroforge_ui_gets_its_code` |

Observations (not defects, no test):
- **Dev-mode CSP.** The default launch origin without `--ui-dir` is 47611, usually the Vite dev server. Its CSP allows inline script (RC2), so in dev mode an XSS could read `sessionStorage`. This is documented in `SECURITY.md`. C12 found no XSS sink, and the served UI blocks every vector tested.
- **`/api/<unknown>` with the token falls through to the static mount** (C17). Harmless with a real build, which has no `api/` directory.
- **Harness note:** a CSP test must not call `eval` synchronously inside Playwright's `page.evaluate`, because DevTools lifts the eval restriction for that call. RC1 and RC2 defer it to a page task.

### 6.4 Verifier-side test changes (justification)

- `verify_service_recheck_http.py::test_r3_swagger_try_it_out_post_from_docs_page_works` (strict
  xfail RS4) is **retired**. Its premise was that docs/api.md recommends Swagger UI on `/docs`
  with Authorize, and that a POST from there is refused. That premise no longer exists: RS1
  removed `/docs` (`docs_url=None`) and the advice. Kept as a strict xfail, it would only be
  testing the guard, and it would keep "passing" as an xfail for a reason unrelated to RS4.
  Replaced by two passing tests that pin what still matters:
  - `test_r3_rs4_swagger_page_and_its_advice_are_gone`: `/docs`, `/redoc` and
    `/docs/oauth2-redirect` → 404; no "Authorize" advice in `docs/api.md`.
  - `test_r3_rs4_api_origin_post_refused_unless_the_api_serves_the_ui`: the API's own origin is
    still 403 without `--ui-dir`, and passes the guard with `--ui-dir`, where it is a UI origin.
- `verify_service_recheck_http.py::test_live_r6_launch_url_token_is_one_time` (strict xfail RS2)
  is **retargeted** as `test_live_r6_launch_link_is_one_time`. The old test searched the log for
  `#token=`. With the launch-code URL there is no match, so it failed at `assert m`, not because
  of RS2: a strict xfail satisfied vacuously. The new test checks the real printed link:
  - no `#token=`;
  - the code is not the token and is refused as a bearer;
  - the UI-Origin exchange gives the token once, then 401.

  It passes.
- `verify_service_recheck_http.py::test_live_r5_token_absent_from_access_log_and_error_bodies` is
  **tightened** from `log.count(token) <= 1` (which allowed the RS2 launch line) to `== 0`.
- Test config: `/// <reference lib="dom" />` at the top of `verify_recheck_browser.spec.ts`, for
  the in-page code. `npm run typecheck` checks `e2e/` with `lib: ES2023`. The implementation and
  the implementer's tests are unchanged.

### 6.5 Status of the earlier findings

| ID | Status | Basis |
|---|---|---|
| D1–D12, D14–D16 (web) | **fixed, holding** after the merges | C20: 107 verifier unit tests and V1–V10b pass |
| D13 (service port check) | **fixed** | live restarts on the same port in every suite |
| RS1 | **fixed** | C19, RC1 |
| RS2 | **fixed** (token never printed; link single use, 300 s), residual **RW2** | C10, retargeted test |
| RS3 | **fixed** | the verifier test passes in the gate |
| RS4 | **moot**, test retired and retargeted | §6.4 |
| RS5 | **fixed** | C19 |
| D-items of service-verification §8 | unchanged by this branch; the gate re-ran their tests | gate |

### 6.6 Recommended status and merge recommendation

- **Recommended status:**
  - web IDE: **implemented**, with its security layer (token bootstrap, origin list, served UI,
    CSP) independently verified at the depth above;
  - service/HTTP layer: stays **numerically verified** (§9 of the service report).

  The web UI's engineering numbers cannot go further while no analysis node types ship
  (C22).
- **Merge recommendation:** merge **#31**, then **#28** back to back, right after #18.
  - **Blockers:** none. No Critical, High or Medium defect is open.
  - **The bootstrap holds** against replay, races, forged or truncated codes, timing, a missing
    or foreign `Origin`, rebinding (API and Vite) and cross-origin reads.
  - **The served UI** blocks every injected-script vector tested.
  - **Order:** #31 without #28 leaves the IDE with 401 on every call, because the bootstrap
    lives on `feat/web`. Do not leave a gap between them.
  - **Follow-ups, in priority order:**
    1. **RW2**: print the live code only to a terminal (one `isatty()` check), or document it.
    2. **RW3**: one residual-risk paragraph.
    3. **RW1**: a monotonic guard on the replay-set purge.
    4. The nits **RW4–RW6**.

### 6.7 What I could not verify

- Browsers other than Playwright's Chromium 159, including Firefox's and Safari's CSP and
  `blob:` download handling, and Chrome's Private/Local Network Access prompts.
- Windows: the ACL on the token, origin and redirect files, and `SO_EXCLUSIVEADDRUSE`.
- A statistical timing measurement of the MAC check. C8 is a code and spy check: on loopback,
  jitter is orders of magnitude above a 32-byte comparison.
- Real multi-user exploitation. RW2 and RW3 were shown in one account by playing the other
  process. Cross-user access relies on the measured 0644 log mode and on any user being able to
  bind an unprivileged loopback port. I did not create a second OS account, because that needs
  sudo.
- Analyses, results and the D14 assertions in `workflow.spec.ts`: no analyses plugin (C22).
- A real `vite preview` instance. Only its config (`cors: false`, `127.0.0.1`, `strictPort`) was
  read.

### 6.8 Process hygiene

- Servers I started:
  - `aeroforge-server` subprocesses on 47720–47739 and Vite on the same range, all on
    127.0.0.1, each stopped in a `finally` (SIGTERM; Vite's process group);
  - Playwright's API and UI on 47740/47741, started and stopped by Playwright.

  47610 and 47611 were not used. `lsof -iTCP -sTCP:LISTEN` afterwards: none of mine left (`pgrep` empty). One listener on 47610 belongs to another session (`.worktrees/desktop`, started 13:23) and was left untouched.
- Environment: a fresh `uv sync --all-extras --all-groups` and `npm ci` in this worktree
  (`.venv/bin/pytest` shebang checked). Chromium went into the project-local
  `web/.cache/ms-playwright`. Nothing was installed globally and no global config was changed.
- No implementation file changed: `git diff 7dedf16 -- python web/src web/csp.ts
  web/vite.config.ts web/index.html` is empty.

## 7. Implementer resolution of the combined re-check (RW1–RW6)

- Implementer, not the verifier. Branch `feat/web` (PR #28), worktree `.worktrees/fix-web`, after
  merging `verify/web-recheck` at `5bf15f4`. 2026-12-10, macOS arm64, this worktree's own `.venv`
  and `node_modules` (the `.venv/bin/pytest` shebang points into this worktree).
- New regression tests: `tests/test_server_web_recheck_fixes.py` (43 tests).

### 7.1 Per item

| ID | Fix | Verifier test | Own tests |
|---|---|---|---|
| RW1 | `LaunchCodes` (`security.py`) keeps `nonce → (expiry, monotonic time of use)` and a floor. A used nonce is retired only when it is dead on **both** clocks: its wall-clock expiry has passed **and** `ttl_s + 5` s have passed on `time.monotonic()` since its use. A retired code's expiry raises the floor, and every code with `expiry ≤ floor` is refused. Invariant: a used code is in the set or under the floor, so it is refused whatever either clock does. The upper bound `expiry ≤ now + ttl + 5` is kept. Cost (documented in docs/api.md): after a wall-clock step back by `D > 300 s`, codes minted in the next `D − 300 s` are refused (fail closed). | `test_c6_used_code_stays_used_across_a_forward_then_backward_clock_jump`: strict xfail removed, **passes unchanged**. | `test_rw1_*` (9). These include the two cases a weaker fix gets wrong: a monotonic-only purge followed by a 200 s step back, and a both-clocks purge with no floor followed by a later step back. A 2000-step random walk of both clocks found no nonce accepted twice. Mutation check: with the floor check removed, `test_rw1_retired_code_stays_refused_after_any_later_backward_step` and `test_rw1_documented_cost_of_a_large_backward_step` fail. The random walk alone did not catch that mutation. |
| RW2 | `aeroforge-server` prints the launch link only when `sys.stdout.isatty()`. Otherwise it writes the link to `<state dir>/server/launch-url-<port>` and prints only that path plus `aeroforge ui --port P`. The file is written by `write_launch_link`, i.e. `write_token_file`: 0600, `O_CREAT \| O_EXCL \| O_NOFOLLOW` after unlinking what was there, in the 0700 directory. It is removed at shutdown with the token file. Residual risks updated in docs/modules/web.md and SECURITY.md (other OS users and logs; a recorded terminal session). | `test_c10_printed_code_in_a_log_file_is_not_a_cross_user_credential`: strict xfail removed. It does **not** pass literally unchanged; see §7.2. | `test_rw2_launch_link_file_is_owner_only_and_replaces_a_planted_symlink`; live `test_rw2_live_log_holds_no_code_and_file_link_works_once` (stdout to a file: no `#launch=` in the log, the file is 0600, its code works once, and the file is gone after shutdown); live `test_rw2_live_terminal_gets_the_link_and_no_file_is_written` (stdout on a pty: the link is printed and no file is written). |
| RW3 | Mitigated in code for the default path. Without `--ui-dir` **and** without `--ui-origin`, `aeroforge-server` serves the source checkout's built UI (`<repo>/web/dist`, `cli.default_ui_dir`) same-origin. On POSIX that UI is used only if the directory and `index.html` are owned by the user and not group- or world-writable. The launch link then targets the API's own port. The new `--no-serve-ui` (excludes `--ui-dir`), or `--ui-origin` without `--ui-dir`, selects dev mode. In dev mode the server prints that the link targets a separate UI server. The remaining dev-mode squatting risk is documented precisely: who can squat, the `--strictPort` sign, and why the API cannot detect it. An installed wheel has no `web/dist`, so it starts in dev mode. | `test_c11_ui_port_squatting_is_a_documented_residual`: strict xfail removed, **passes unchanged**. | `test_rw3_*` (10): `default_ui_dir` with built, unbuilt, non-checkout and group- or world-writable trees, `choose_ui_dir` precedence, `--no-serve-ui` with `--ui-dir` → exit 2 before any state is written, and a live served launch origin. |
| RW4 | `_UiFiles` catches StaticFiles' `HTTPException` (404 and 405; StaticFiles raises them in `get_response`, before any response starts). It answers through the same header wrapper, so error responses carry the CSP with `frame-ancestors 'none'`, nosniff, `no-referrer`, COOP and CORP. Error responses are `Cache-Control: no-cache`, no longer `public, max-age=3600`. | `test_c17_static_404s_carry_the_ui_headers` (×3): strict xfail removed, **pass unchanged**. | `test_rw4_*` (6): 404s, a 405 with the token, and unchanged 200 caching. |
| RW5 | `validate_ui_origin` requires the port text after the last `:` to equal `str(port)`, so there are no leading zeros and no signs. | `test_c15_leading_zero_port_is_refused` (×2): strict xfail removed, **pass unchanged**. | `test_rw5_*` (11), including `[::1]:05173`, `:00443`, `:+5173`, and the accepted `:1`/`:65535`. |
| RW6 | docs/api.md's CLI section says `aeroforge ui` mints the code **offline** from the token file. The docstring of `test_cli_ui_opens_an_owner_only_redirect_page` is corrected. | `test_rw6_docs_describe_how_aeroforge_ui_gets_its_code`: strict xfail removed, **passes unchanged**. | none |
| (found while fixing RW3) | With a served UI, `LocalApiGuard._is_public` treated an absolute-form request target (`GET http://host/api/projects`, which uvicorn passes as `scope["path"]`) as a public static path. It then hit no route (404, no data), but it skipped the token check. Only origin-form paths (`/…`) are public now. The verifier's `test_live_r1_host_forms_at_the_socket` caught this once the default server served the UI. | covered by `verify_service_recheck_http.py` R1 (pinned to dev mode, see §7.2) | `test_served_ui_absolute_form_targets_need_the_token` (×4) |

### 7.2 Verifier tests I changed, and why

The RW2 fix asked for (no live code in a non-terminal stdout) removes the premise of several
verifier tests that read the code from the redirected log. RW3's default served UI removes the
premise of tests that assume a no-argument server has a separate UI. Every change is marked
`RW2 retarget` or `RW3 retarget (implementer, …§7)` in the source. No assertion was dropped or
loosened. **The verifier should re-check these changes.**

- `verify_web_recheck_live.py`:
  - **`Server.printed_code`**: now reads the code from `launch_link()`. That is the link in
    the log if one is printed there, otherwise the file whose path the log names; the helper
    asserts the file is 0600. New `log_code()`: the code in the log itself, or None.
  - **RW2 test**: computes `redeemable` from `log_code()`, not `printed_code()`. The original
    asserted that the log holds a code, which after the fix it does not, so the unchanged
    test would still have failed, now for the wrong reason (a vacuous strict xfail).
  - **`test_c10_fact_…`**: all original assertions kept. Added `log_code() is None`, and the
    docstring notes that the forged-Origin redemption now needs the 0600 file.
  - **`test_c11_fact_…`, `test_c17_launch_origin_…`**: the `…/#launch=` prefix is checked on
    `launch_link()` instead of the raw log text. The "no warning / in use" checks on the log
    are unchanged.
- `verify_service_recheck_http.py`:
  - **`Live`**: adds `--no-serve-ui`. R1/R2 assert dev-mode facts (the API's own origin is
    403, everything is token-gated), which stop holding once a built `web/dist` is served by
    default. The pin also makes those tests independent of whether the gate's build step has
    already produced `web/dist`.
  - **`test_live_r6_launch_link_is_one_time`**: reads the code from the `launch-url-<port>`
    file. It now also asserts that the log has no `#launch=` and names that file. The
    one-time assertions are unchanged.
- `verify_web_recheck_bootstrap.py`: only the RW1, RW5 and RW6 strict-xfail markers are
  removed.
- Implementer-owned tests: `test_server_security.py` (`_start_server` pins `--no-serve-ui`; the
  start-up link test reads the file and checks that the log holds no code; the RW6
  docstring) and `web/e2e/security.spec.ts` B9 (the log holds neither the token nor `#launch=`;
  the link file is 0600 and holds a 75-character code).

### 7.3 Results

- **Full gate** `bash scripts/check.sh` (full): **All checks passed** (exit 0). That covers cargo fmt, clippy and test; ruff; web typecheck, lint and unit tests (**22 files, 209 passed**); pytest **1206 passed, 0 xfailed** (§6.2 had 1154 passed + 9 xfailed; the 9 now pass, plus 43 new); cargo-deny; licences; notices; pip-audit; API types; npm licences; build. `web/dist` was already built (by the e2e run) when pytest ran, so the default-served-UI path was live for the unpinned verifier servers in `verify_web_recheck_live.py`, and they passed in that mode.
- **Server and verifier files on their own** (`tests/test_server_*.py tests/verify_web_recheck_*.py tests/verify_service_*.py` plus the new file): 717 passed, before the gate.
- **e2e** `npm run e2e` on 127.0.0.1:47750/47751: 28 tests, **26 passed, 1 failed, 1 skipped**, the same as §6.2. The failure is `workflow.spec.ts:57` (`[data-testid^="node-"]` not found; C22, no analyses plugin). The skip is B7 in `dev`, by design (it passes in `served`). B9 passes in both projects with the new assertions, and `verify_recheck_browser.spec.ts` RC1–RC5 pass. Both the `dev` project (Vite + API with `--ui-dir` and `--ui-origin`) and the `served` project ran.

### 7.4 Process hygiene

- I started: the e2e run on 127.0.0.1:47750/47751 (ports checked free first; Playwright
  started and stopped its API and Vite), the live tests' servers (47660–47699, 47720–47739,
  each stopped in a `finally`), and one throwaway uvicorn probe on 47725 (stopped). 47610 and
  47611 were not used. Afterwards no listener of mine was left on those ports.
- Nothing installed globally, no global config changed, no sudo.

## 8. Focused re-check of RW1–RW6

- Re-checked: `feat/web` at `775e293` (commits `8f739a2` and `775e293`). Worktree
  `.worktrees/recheck-web3`, branch `verify/web-r3`, 2026-12-10, macOS arm64 (Darwin 27.2),
  Python 3.13, uvicorn 0.56.0 with **h11 0.16.0** (no `httptools` installed, so uvicorn's
  `http="auto"` uses h11) and websockets 17.4, Starlette 1.10.0, Node 24.22.2. Fresh
  `uv sync --locked --all-extras --all-groups` and `npm ci` in this worktree (no copied `.venv`,
  `target/` or `node_modules`; the `.venv/bin/pytest` shebang points into this worktree).
- Verifier: an independent agent, not the implementer. I do not change the implementation.
  New tests: `tests/verify_web_r3_*.py`. Live servers on free ports in 47760–47779 (127.0.0.1
  only), e2e on 47790/47791. 47610/47611 are not used (another session holds 47610).
- Threat model: as in §6 (other OS users and other local web origins in scope; same-user code
  out of scope except where the design claims otherwise).

### 8.1 Expectations (written before running anything)

Written from reading `git diff 5bf15f4 775e293` (implementation, docs and tests),
`server/security.py`, `server/app.py`, `server/cli.py`, `aeroforge/cli.py` (`_open_ui`),
uvicorn's `server.py` (`shutdown`) and Starlette's `staticfiles.py`. "Expected FAIL" marks a
suspected defect.

| # | Expectation | Pass rule |
|---|---|---|
| F1 | **RW1 replay safety is unconditional.** An entry leaves `_used` only by raising `_floor` to at least its expiry, and `_floor` never decreases, so a used code is refused whatever either clock does (forward/backward wall steps, a paused monotonic clock during sleep: on macOS `time.monotonic` is `mach_absolute_time()`, which stops during sleep). A paused monotonic clock only delays retirement. Expected PASS. | no nonce accepted twice |
| F2 | **A property test that catches the floor's removal.** A seeded random-program generator with steps biased towards the dangerous region (ticks around 305 s, wall steps back by 0–2×305 s, wall-only advances for sleep, redeems biased to used codes) finds no double acceptance in the real class, and finds one in each of four mutants: no floor; `expiry < floor` instead of `<=`; wall-only purge (the original RW1); monotonic-only purge without a floor. Expected PASS (the real class) and 4/4 mutants caught. | real: 0; mutants: ≥ 1 counterexample each |
| F3 | **Memory.** 10 000 junk or forged codes never grow `_used` (MAC first). Valid codes: the set is bounded by the codes used in the last 305 s once both clocks pass; with the wall clock stepped back by D it holds them up to D + 305 s more (only a token holder can mint, so this is not an unauthenticated DoS). Each redeem scans the set (O(n)); not a defect at the token holder's rate. Expected PASS. | exact counts |
| F4 | **Restart.** The replay set is in memory only, but every start mints a new token and the code's MAC key derives from it, so a code minted before a restart (used or not) is refused after it, on the same port. Expected PASS. | 401 |
| F5 | **RW2 file.** Non-terminal stdout: the log holds no `#launch=`; `launch-url-<port>` is 0600 in a 0700 directory and holds exactly one 75-character code link; a planted symlink or hardlink at that path is replaced, its target untouched; a directory planted there makes the server exit before serving and leaves no token file (fail closed); the file is removed at shutdown. Another OS user cannot plant anything in the 0700 directory, so "a pre-created file owned by someone else" needs a mis-set `--state-dir`; then the server either replaces it (dir writable by the user) or fails to start. Expected PASS. | exact |
| F6 | **RW2 terminal.** stdout on a pty (as `script` gives): the link is printed and no file is written. A pty cannot be "owned by another user" for the server's stdout unless the launcher chose that, which is outside the threat model. A recorded session holds the code (documented). Expected PASS. | exact |
| F7 | **RW2 crash and concurrency.** After SIGKILL the token, origin and link files remain, but the code in the stale link is dead once a new server starts on that port (new token). Two servers on different ports keep separate files; stopping one leaves the other's file. Expected PASS. | exact |
| F8 | **Shutdown cleanup vs. a newer server on the same port.** uvicorn closes the listening socket at the *start* of shutdown and then waits for open requests (no graceful timeout). An unauthenticated client can hold that wait open (a UI-`Origin` `POST /api/auth/exchange` with a body that never completes). A new server can bind the port meanwhile. When the old one finishes, `remove_token_file` deletes the `ui-origin-`, `launch-url-` and `open-ui-` files unconditionally (only the token file is content-checked), so it deletes the **new** server's files. `aeroforge ui` then falls back to `http://127.0.0.1:47611`, which stays a UI origin even when the server serves its own UI, so whoever holds 47611 gets a code that the new server redeems. Expected **FAIL** (new defect). | the newer server's files survive, or `aeroforge ui` refuses rather than targeting an origin it was not told about |
| F9 | **RW3 check depth.** `default_ui_dir` checks `dist` and `index.html` only. It is expected to **accept** a `dist` whose `assets/` directory or a script inside it is world-writable, and one whose parent `web/` is world-writable (another user could rename `dist` and plant a UI after the check). The served UI loads those scripts, which then read the launch code. Expected **FAIL** against the stated purpose ("so another user cannot plant the UI that receives the launch code"), Low (a normal build under umask 022 or 002 does not produce these modes). A symlinked `dist` or `index.html` is judged by its target (`stat` follows links): a world-writable target is refused. Expected PASS for that part. | refused |
| F10 | **RW3 mode selection.** `choose_ui_dir`: `--ui-dir` wins; `--no-serve-ui` or any `--ui-origin` gives dev mode; else `default_ui_dir()`. Live: no flags with a built `web/dist` → launch origin is the server's own; `--no-serve-ui` → `http://127.0.0.1:47611` and the dev-mode notice; `--ui-origin X` → X; `--no-serve-ui --ui-dir` → exit 2. The dev-mode squatting residual is in web.md and SECURITY.md. Expected PASS. | exact |
| F11 | **RW4–RW6.** Every static error status carries the UI headers (CSP with `frame-ancestors 'none'`, nosniff, `no-referrer`, COOP, CORP, `no-cache`): 404 (missing, traversal, NUL, name too long), 405 (non-GET with the token; lower-case `get`), 401 (unreadable file), 400 (malformed `Range`), 416, and the 307 directory redirect. RW5: leading zeros, signs refused. RW6: docs say "offline". Expected PASS. | exact |
| F12 | **Absolute-form and other target forms (h11 as deployed).** With a served UI and no token: absolute-form (`http://h/api/…`, `HTTP://`, `https://`, a foreign authority) for every API route and every method → 401 (OPTIONS excepted, see below); `OPTIONS *`, authority-form `CONNECT h:p` → no data; percent-encoded (`/api%2Fprojects`, `/%61pi/…`), `//api/…`, `/./api/…`, `/x/../api/…`, backslashes, `;` → never project data (401, or a static 404); the guard on a raw ASGI scope with a path without a leading slash (`api/projects`, `""`, `*`) → 401. WebSocket absolute-form → refused without the token. The router never matches a path the guard treated as public, because the only non-`/api` route is `/openapi.json`. `OPTIONS` skips the Origin and token checks for every path but no route answers `OPTIONS` (405, or the CORS preflight with no data). Expected PASS. | 0 responses carrying project data |
| F13 | **Test retargets (§7.2).** `launch_link()`/`printed_code()`/`log_code()`, C10/C11/C17, `Live --no-serve-ui`, R6. Expected: no assertion weakened, **except** that `test_c10_printed_code_in_a_log_file_is_not_a_cross_user_credential` now passes on its `documented` branch alone: the new docs contain "log", "other users" and "launch", so the test would still pass if the server wrote the code to the log again. Expected **FAIL** (vacuous); I tighten it (§8.4). `Live --no-serve-ui` drops served-mode coverage from R1/R2; F12 restores it. | review + mutation |
| F14 | **Docs.** The project's internal command notes (not in the repository), web.md "Running", api.md and SECURITY.md describe the new defaults (served UI when built, `--no-serve-ui`/`--ui-origin` for dev mode, the link file). Expected PASS. | review |

### 8.2 Results against the expectations

Tests:
- `tests/verify_web_r3_unit.py`: in-process (the property test and its mutants, memory,
  `default_ui_dir` on synthetic checkouts, the guard on raw ASGI scopes);
- `tests/verify_web_r3_live.py`: real `aeroforge-server` subprocesses on 47760–47779, raw
  sockets, a pseudo-terminal for F6.

Python result for the two new files: **190 passed, 5 xfailed (strict)**: 167 + 3 in-process, 23 + 2 live. I re-ran each strict xfail with
`--runxfail`; each fails with the message quoted in §8.3. Full gate `bash scripts/check.sh` (full, after `npm run build` had produced `web/dist`): **All checks passed**, exit 0. That covers cargo fmt, clippy and test; ruff; web typecheck, lint and unit tests (**22 files, 209 passed**); pytest **1396 passed, 5 xfailed** (exactly RW7 ×2 and RW8 ×3; §7.3 had 1206 passed, and the difference is the 190 new tests); cargo-deny; licences; notices; pip-audit; API types; npm licences; build. e2e: `npm run e2e` with `AEROFORGE_E2E_API_PORT=47790 AEROFORGE_E2E_UI_PORT=47791`, 28 tests: **26 passed, 1 failed, 1 skipped**, the same as §6.2 and §7.3. The failure is `workflow.spec.ts:57` (`[data-testid^="node-"]` not found; C22, no analyses plugin). The skip is B7 in `dev`, by design. B9 (no token and no `#launch=` in the log) and RC1–RC5 pass.

| # | Outcome | Evidence |
|---|---|---|
| F1 | **PASS** | The safety argument holds by construction: an entry leaves `_used` only in `_retire`, which raises `_floor` to at least its expiry, and `_floor` never decreases. Nothing in the replay decision depends on clock values being sane. Sleep (wall +1 h, monotonic paused) retires nothing; a later wall step back into the used code's window still refuses it (`test_f1_replay_refused_after_sleep_with_paused_monotonic_clock`). On this host `time.get_clock_info('monotonic')` is `mach_absolute_time()`, which does not advance during sleep, so a pause only delays retirement. |
| F2 | **PASS** | `test_f2_property_no_code_is_accepted_twice`: 2000 seeded random programs of 80 steps, no double acceptance in `LaunchCodes`. The same programs catch every mutant (`test_f2_property_test_catches_each_weaker_fix`). Programs with a double acceptance, out of 2000: no floor **29**; floor off by one (`expiry < floor`) **25**; wall-only purge (the original RW1) **58**; monotonic-only purge without a floor **334**. For comparison, I ran the implementer's `test_rw1_invariant_under_random_clock_steps` with each mutant patched into `LaunchCodes._retire`: it caught only the monotonic-only mutant. It missed the floor's removal, the off-by-one and **the original RW1 defect itself**. Its steps rarely produce "used → retired on both clocks → wall stepped back into the code's live window → replay"; my generator biases ticks to around 305 s, wall steps to within ±610 s, and replays to codes already accepted. |
| F3 | **PASS** | 10 000 junk, foreign-token and forged-MAC codes: `_used` stays empty and the floor 0. 2000 valid codes: the set holds 2000; after the wall is stepped back 1000 s and one lifetime passes on both clocks it holds 2001 (held up to D + 305 s, as documented); after the wall catches up it holds 1. Only a token holder can mint, so growth is bounded by the token holder's own rate. `_retire` is O(n) per redeem; not a concern at that rate. |
| F4 | **PASS** | Live, same port and state directory: after a restart, the previous server's unused start-up code, a code minted offline from its token (as `aeroforge ui` does) and a used code all get 401; the new server's own code gets 200. The replay set is in memory only, but each start mints a new token and the MAC key derives from it. |
| F5 | **PASS** | The log holds neither `#launch=` nor the token, only the file's path. `launch-url-<port>` is 0600, owned by the user, one link, in a 0700 directory, and holds exactly `http://127.0.0.1:47611/#launch=<75 chars>\n`. It is removed at shutdown with the token and origin files. A planted **symlink** or **hardlink** at the path is replaced: the target keeps its content and its link count goes back to 1. A pre-existing 0777 `server/` directory is tightened to 0700. A **directory** planted at the path makes the server exit non-zero before serving, and it leaves no token file (fail closed). Another OS user cannot plant anything in the user's 0700 directory. "A pre-created file owned by someone else" therefore needs a `--state-dir` in a shared location. Then `chmod` of a directory owned by someone else fails, and so does the start, which fails closed. I did not test this, because it needs a second account (sudo). |
| F6 | **PASS** | On a pseudo-terminal (what `script` gives), the link is printed, no file is written, and the code works once. Fooling the TTY check needs the launcher to point stdout at someone else's terminal. Terminal devices are not writable by other users without group `tty`, and the launcher chooses its own stdout, so this is outside the threat model. A recorded session (`script file`, tmux logging) holds the code, as documented in web.md and SECURITY.md. |
| F7 | **PASS** | After SIGKILL, the token and link files stay (no cleanup can run). The stale link's code gets 401 from the next server on that port (new token). A next server on a terminal does not rewrite the stale file, so it stays until that server's shutdown removes it (observation: harmless, a dead code). Two servers on two ports keep separate files. Stopping one leaves the other's file, and each code works only on its own server. |
| F8 | **FAIL as expected** → **RW7** | Server A (served UI) gets SIGTERM while a client **without a token** holds an unfinished UI-`Origin` `POST /api/auth/exchange`. uvicorn closes A's listener at once, but A stays alive. Measured: still alive 45 s after SIGTERM, and it exits only when the client closes (`timeout_graceful_shutdown` is unset). B starts on the same port with the same state directory. When A finishes, its `remove_token_file` deletes B's `ui-origin-<port>` and `launch-url-<port>` (B's token file survives, because it is content-checked). `aeroforge ui --port P` then falls back to `http://127.0.0.1:47611`. B serves its own UI but still accepts 47611 as a UI origin, so the code from that link is redeemed at B with `Origin: http://127.0.0.1:47611` → 200 with the token. |
| F9 | **FAIL as expected** → **RW8**; the rest PASS | A normal build (0755/0644) is served. A group- or world-writable `dist` or `index.html` is refused. A symlinked `dist` or `index.html` is judged by its target (refused when the target is world-writable). **Accepted although they defeat the check's purpose:** a world-writable `dist/assets/` (0777), a world-writable `dist/assets/app.js` (0666), and a world-writable parent `web/` (0777). With a writable `web/`, renaming `dist` after the start-up check and planting another one makes the running server serve the planted `index.html` on its own origin, the launch origin (`test_f9_fact_…`, in-process). |
| F10 | **PASS** | `choose_ui_dir`: `--ui-dir` wins (also over `--ui-origin`); `--no-serve-ui` and any `--ui-origin` give dev mode; otherwise the default. Live, with this worktree's `web/dist` built and qualifying: no flags → `Serving the built web UI from …/web/dist`, link `http://127.0.0.1:<port>/#launch=`, `/` is 200 with the UI CSP and `/api/projects` is 401. `--no-serve-ui` → link to `http://127.0.0.1:47611` and the "separate UI server" notice; `--ui-origin http://127.0.0.1:5173` → link to that origin; in both, `/` is 401. `--no-serve-ui --ui-dir` exits 2 before creating the state directory. The squatting residual (another OS user, `--strictPort`) is in web.md and SECURITY.md. |
| F11 | **PASS** | All carry the CSP ending in `frame-ancestors 'none'`, nosniff, `no-referrer`, COOP and CORP, and errors carry `Cache-Control: no-cache`. Covered: 404 (missing file, HEAD, `/../`, NUL, a 300-character name), 401 (a directory without search permission), 405 (lower-case `get` without a token; POST/PUT/DELETE/PATCH with the token), 400 (malformed `Range`), 416, the 307 directory redirect, and 304. RW5: the strict xfails now pass (`:05173`, `:0080`). RW6: passes. Observations: (a) the guard's own 401 for a token-less non-GET on a static path is the guard's JSON without UI headers; that is outside the static mount, and the body is inert. (b) A file the server cannot read (mode 000) returns 200 with headers, then the connection drops mid-body (StaticFiles only `stat`s before answering). That is not a leak. |
| F12 | **PASS** | No token. **1435** absolute-form requests: 41 API paths, every route, × 5 forms (`http://127.0.0.1:P`, `HTTP://`, `https://`, `http://localhost:P`, a foreign authority `http://evil.example`) × 7 methods. None returned project data or the token, and every non-OPTIONS request got 401. With h11 the absolute target arrives as `scope["path"]` verbatim (`http://…`), which no route matches and which the guard no longer treats as public. 26 other target forms × GET/HEAD/POST/OPTIONS returned no data: percent-encoded `/api%2Fprojects`, `/%61pi/…`, `//api/…`, `///api/…`, `/./api/…`, `/x/../api/…`, `%2e%2e`, backslashes, `;`, upper case, no leading slash, NUL, `%20`, `//`, `/.`. `OPTIONS *`, `CONNECT 127.0.0.1:P` and `CONNECT evil.example:443` returned no 2xx and no data. On raw ASGI scopes, the guard refuses (401, app not called) 14 path shapes × 10 methods (`api/projects`, `""`, `*`, `http://…`, `HTTP://…`, `https://…`, authority-form, backslashes, `http:/api…`, `/api`, `/api/`, `/api/…`, including `get`, `Get`, `CONNECT`, `TRACE`). WebSocket handshakes without a token never get 101, absolute-form included. With the token, origin-form gets 101 and absolute-form does not. **Other routes to a public-path bypass:** none found. Besides the static mount, every route is `/openapi.json` or under `/api/` (`test_f12_only_openapi_and_api_routes_…`), so a path the guard calls public can reach only the mount, which serves files. `OPTIONS` skips the Origin and token checks for every path (pre-existing, by design for CORS preflights), but no route answers `OPTIONS`. `root_path` is empty, and uvicorn's proxy-header handling changes only the client and scheme. `httptools` (absent here) would normalise an absolute target to its path; the guard would then see `/api/…` and require the token. |
| F13 | **FAIL as expected** (one test vacuous), fixed on the verifier side | See §8.4. The other retargets are not weakened. |
| F14 | **PASS** | The project's internal command notes (not in the repository): `aeroforge-server` "serves web/dist if built; `--no-serve-ui` for the Vite dev UI on 47611". web.md "Running": dev mode with `--no-serve-ui`, the built UI "the default once web/dist exists", `--ui-origin` for another dev port. api.md: the default, dev mode, origin-form-only public paths, and the link file. SECURITY.md: the token-free list includes the default served UI, and the dev-mode residual. All match the code (F10). The one claim that RW7 qualifies is web.md's "The served UI … has no such hop": true of the start-up link, but a served-UI server still honours 47611. |

### 8.3 Defects found in this round

No Critical or High. Each test below is a strict xfail; with `--runxfail` each fails with the
message quoted.

| ID | Sev. | Location | Defect | Test (strict xfail) |
|---|---|---|---|---|
| RW7 | **Low** (Medium impact, low likelihood) | `python/aeroforge/server/security.py:158-171` (`remove_token_file`); `python/aeroforge/server/cli.py:235-239`; `python/aeroforge/cli.py:92` (`_open_ui` fallback); `python/aeroforge/server/app.py:158-163` (served mode keeps `ALLOWED_ORIGINS`) | uvicorn closes the listener at the start of shutdown, and then waits without limit for open requests. A local client **without a token** can hold that wait open indefinitely with an unfinished UI-`Origin` exchange. A second server can bind the port meanwhile. When the first one finishes, its cleanup unlinks `ui-origin-<port>`, `launch-url-<port>` and `open-ui-<port>.html` unconditionally (only the token file is content-checked), so it deletes the **new** server's files. Then (1) a non-terminal user loses the start-up link, and (2) `aeroforge ui` silently falls back to `http://127.0.0.1:47611`, which a served-UI server (now the default) still accepts as a UI origin. Whoever holds 47611 (another OS user can bind it) receives the code and redeems it for the token: "`aeroforge ui` sent the code to http://127.0.0.1:47611, and B redeemed it". Preconditions: the user starts a second server on the same port while the first is still draining, and later signs in with `aeroforge ui`, while the attacker holds 47611. **Fix (any one breaks the chain; all three recommended):** remove each extra file only if it still holds this server's content (as for the token file), or clean up before uvicorn closes the listener; make `aeroforge ui` refuse (exit 2) when the origin file is missing, instead of guessing; drop the default 47611 origins when the server serves its own UI and no `--ui-origin` is given. Also set `timeout_graceful_shutdown` and a body-read timeout on the token-free exchange. | `verify_web_r3_live.py::test_f8_rw7_old_cleanup_spares_the_newer_servers_files`, `::test_f8_rw7_aeroforge_ui_never_hands_a_squattable_code` |
| RW8 | Low | `python/aeroforge/server/cli.py:71-89` (`default_ui_dir`) | The ownership and mode check covers `web/dist` and `index.html` only. Its stated purpose is "so another user cannot plant the UI that receives the launch code". It accepts a world-writable `dist/assets/`, a world-writable script in it (the code the page runs), and a world-writable parent `web/`, through which `dist` can be swapped after the one-time start-up check (TOCTOU, shown in-process). A build under umask 022 or 002 does not create these modes, so this needs a mis-set permission, which is exactly what the check exists to catch. **Fix:** walk `dist` (no symlinks out, every entry owned by the user and not group- or world-writable), and check `web/` and the checkout root the same way; or copy the checked tree into a private directory at start-up and serve that copy. | `verify_web_r3_unit.py::test_f9_rw8_writable_scripts_or_parent_are_refused` (×3) |

Observations (no test, not defects): the stale `launch-url-<port>` file after a SIGKILL (F7);
`OPTIONS` passing the guard on every path (F12); the guard's 401 without UI headers, and the
mid-body drop for an unreadable file (F11).

### 8.4 Verifier-side test changes (justification) and review of the §7.2 retargets

Reviewed with `git diff 5bf15f4 775e293 -- tests web/e2e`:

- **`Server.launch_link()`, `printed_code()`, `log_code()`** (`verify_web_recheck_live.py`):
  not weakened. `launch_link()` takes a link from the log if there is one, otherwise it follows
  the printed path and asserts the file is 0600. So `printed_code()` would also pass if a
  regression printed the code again. That regression is pinned elsewhere: the C10 fact test
  (`log_code() is None`), R6, the implementer's live test and e2e B9 (`#launch=` not in the
  log), and now the tightened RW2 test below.
- **`test_c10_printed_code_in_a_log_file_is_not_a_cross_user_credential`: vacuous, tightened.**
  It asserted `not redeemable or documented`. The new SECURITY.md sentence "The server never
  writes a live launch code to a log or pipe, because a log may be readable by other users"
  contains every keyword of `documented`, which now evaluates to True. **Mutation check:** I ran
  a server with `_is_terminal` patched to return True and stdout redirected to a file. The log
  then held a live, redeemable code, and the old assertion still held (`True`). The docs now
  promise the fix rather than documenting the risk, so the test asserts the fix:
  `log_code() is None`, not redeemable, and the promise present in the docs. Against the same
  mutant the new assertion is False; against the real server it passes.
- **C10 fact, C11 fact, C17 launch origin:** the original assertions are kept. Reading the link
  through `launch_link()` is equivalent; the C11 "no warning / in use" checks on the log are
  unchanged.
- **`Live` with `--no-serve-ui`** (`verify_service_recheck_http.py`): it is justified, because R1
  and R2 assert dev-mode facts. But R1 is the test that caught the absolute-form bypass, and it
  no longer runs against a served UI. F12 restores that coverage more thoroughly (every route,
  method and form, with a served UI).
- **R6:** stronger than before. It adds "no `#launch=` in the log" and "the log names the file",
  and keeps the one-time assertions.
- **Implementer-owned tests** (`test_server_security.py`, e2e B9): stronger (file and directory
  modes, the file removed at shutdown). `_start_server` pins dev mode for the same reason as
  `Live`.

### 8.5 Status and merge recommendation

| ID | Status after this round |
|---|---|
| RW1 | **fixed, verified**: unconditional by construction, and a mutation-sensitive property test (F1–F4) |
| RW2 | **fixed, verified** (F5–F7); the RW2 test was tightened so that it pins the fix |
| RW3 | **fixed for the default path, verified** (F10); residual check-depth gap **RW8** (Low) |
| RW4 | **fixed, verified** on every static error status (F11) |
| RW5, RW6 | **fixed, verified** |
| Absolute-form bypass | **fixed, verified** (F12); no other public-path bypass found |
| RW7, RW8 | **new, open, Low** |

**Merge recommendation: merge #31, then #28 back to back, right after #18.**
- No Critical, High or Medium defect is open. RW7 and RW8 are Low, have narrow preconditions,
  and do not regress anything that worked before.
- RW7's chain uses the same fallback and the same kept 47611 origin as the `--ui-dir` mode that
  #28 already had, but the default served UI makes that mode common.
- Fix RW7 first, in a follow-up: content-checked cleanup plus no silent fallback in
  `aeroforge ui`, a few lines each. Then fix RW8.
- The order constraint from §6.6 stands: #31 without #28 leaves the IDE unable to sign in.

### 8.6 What I could not verify

- A real second OS account (sudo): the other-user cases of F5 (a file or directory owned by
  someone else in a shared `--state-dir`) and of RW7/RW8 (a squatter on 47611 run by another
  user, a world-writable `assets/` written by another user). I played the other process in one
  account. I did not bind 47611, which another session may need: the RW7 test shows that the
  code is sent to that origin and is redeemable with its `Origin`.
- Linux and Windows: `time.monotonic` behaviour across suspend (Linux `CLOCK_MONOTONIC` also
  stops in suspend), the 0600/0700 modes, and Windows ACLs.
- `httptools` (not installed here). Its absolute-form handling was reasoned from uvicorn's
  source, not run.

### 8.7 Process hygiene

- I started:
  - `aeroforge-server` subprocesses on 47760–47779 (the new tests, and three one-off probes on
    47765 and 47766 for the §8.4 mutation check and the shutdown-hold measurement), each
    stopped by SIGTERM or SIGKILL in a `finally`;
  - the existing verifier and implementer live suites inside the gate (their own ranges);
  - Playwright's API and Vite on 47790/47791.

  I checked the ports free before use. 47610 and 47611 were never bound. Afterwards
  `lsof -iTCP -sTCP:LISTEN` shows no listener of mine on 477xx, and `pgrep` for
  `aeroforge.server` or `vite` is empty.
- Environment: a fresh `uv sync --locked --all-extras --all-groups` and `npm ci` in this
  worktree. Chromium is in the project-local `web/.cache`. No sudo, no global install, no
  global config change.
- No implementation file changed: `git diff 775e293 -- python web/src web/csp.ts web/vite.config.ts web/index.html docs SECURITY.md` (plus the local instructions file) is empty. Changed: this report, the two new test files, and the one verifier test in `tests/verify_web_recheck_live.py` (§8.4).

## 9. Implementer resolution of RW7–RW8

- Implementer, not the verifier. Branch `feat/web` (PR #28), worktree `.worktrees/fix-web`, after
  merging `verify/web-r3` at `4f667cd` (a fast-forward from `775e293`). 2026-12-10, macOS arm64,
  this worktree's own `.venv` (the `.venv/bin/pytest` shebang points into this worktree) and
  `node_modules`; `web/dist` rebuilt with `npm run build` before the gate.
- New regression tests: `tests/test_server_web_r3_fixes.py` (22 tests; live servers on
  47740–47759, a range no other suite uses).
- New module: `python/aeroforge/server/uitree.py` (the served-tree check and the pin).

### 9.1 Per item

| ID | Fix | Verifier test | Own tests |
|---|---|---|---|
| RW7 (a) | **Cleanup removes only this server's own files.** `write_token_file` (and so `write_launch_origin` and the link file) now returns a `FileStamp` `(st_dev, st_ino, st_mtime_ns)` taken with `fstat` after the write. `aeroforge-server` records `path → (stamp, text)` for each file it writes. `remove_token_file(path, token, written)` removes a file through `_unlink_if`, a compare-then-unlink: it opens the file with `O_NOFOLLOW \| O_NONBLOCK`, `fstat`s it and requires a regular file with the recorded stamp. It reads the content and requires exactly the text written. Just before `unlink`, it `lstat`s the path and requires the same `(dev, ino)`. Identity matters because content alone cannot tell two servers apart: two servers on one port that both serve their own UI write the **same** origin text. Without `written` (the old two-argument call, still used by tests), the origin and link files are removed only while the token file still holds this server's token: a newer server replaces the token file first. The `aeroforge ui` redirect page is removed only if its launch code is MAC'd under this server's token. **Residual race** (documented in `_unlink_if`, SECURITY.md and web.md): a process could replace the entry between the last `lstat` and the `unlink`. The directory is 0700, so only the user's own processes can, and a server writes these files only during its start-up, a microseconds-long window. | `test_f8_rw7_old_cleanup_spares_the_newer_servers_files`: strict xfail removed, **passes unchanged**. | `test_rw7_cleanup_spares_a_newer_servers_identical_files` (same origin text, new inode), `…_removes_its_own_files`, `…_spares_a_file_rewritten_in_place` (same inode, new content), `…_without_stamps_spares_files_once_the_token_file_is_not_ours`, `test_rw7_redirect_page_removed_only_when_its_code_is_ours`, `test_rw7_compare_then_unlink_never_follows_a_symlink` |
| RW7 (b) | **`aeroforge ui` never guesses an origin.** `_open_ui` no longer falls back to `ALLOWED_ORIGINS[0]`. With `ui-origin-<port>` missing or invalid, it prints which file is missing and tells the user to restart the server. It exits 2, writes no redirect page and opens no browser. | `test_f8_rw7_aeroforge_ui_never_hands_a_squattable_code`: strict xfail removed, **passes unchanged**. It passes because of (a) (B's origin file survives); (b) and (c) are each a further break in the chain. | `test_rw7_aeroforge_ui_refuses_without_an_origin_file` |
| RW7 (c) | **A served UI accepts only its own origin.** When `aeroforge-server` serves a UI (the default `web/dist` or `--ui-dir`) and no `--ui-origin` is given, it passes `ui_origins=[]`, so the UI origins (CORS, the Origin check and the Host allow-list) are `http://127.0.0.1:<port>` and `http://localhost:<port>` only. `--ui-origin` still adds origins explicitly. It is done in the server CLI, the only production caller. `create_app(ui_dir=…)` with `ui_origins=None` keeps its documented library default; its docstring now says to pass `[]`. That keeps the verifier's `test_f10_served_mode_keeps_the_dev_origins`, a fact about `create_app`, true and unchanged. | (the chain in `test_f8_rw7_aeroforge_ui_…`) | live `test_rw7_a_served_ui_does_not_accept_the_dev_origins` (47611 and localhost:47611 → 403, own origin → 200); live `test_rw7_an_explicit_ui_origin_is_still_accepted_with_a_served_ui` |
| RW7 (d) | **Bounded graceful shutdown: 10 s** (`SHUTDOWN_GRACE_S`, uvicorn `timeout_graceful_shutdown`). Evidence that it interrupts no legitimate work: (1) every endpoint that starts long work answers 202 at once and runs the work as a job. That covers `POST …/runs` (`svc.run_analyses`, `wait=False`), `…/experiments/{e}/runs` and `…/reports` (`background=True`). (2) `JobManager.start` (`service/runs.py`) runs each job on a **daemon thread**, not an asyncio task, so uvicorn's timeout never sees or cancels it. Only `server_state.tasks` (request cycles) are cancelled. (3) The event WebSocket is closed by uvicorn's own `connection.shutdown()` at the start of shutdown. (4) The other endpoints are short, in-process reads and writes. Daemon job threads end when the process exits, timeout or not. That is pre-existing behaviour, independent of this change: before it, a stuck client merely delayed the exit by chance. Graceful job draining at shutdown would be a separate feature for the job runner; it is not added here. A second Ctrl+C still forces an immediate exit (uvicorn `force_exit`). A body-read timeout on the exchange was not added: after shutdown starts, the 10 s bound covers the RW7 hold. Before that, one held connection is a generic local nuisance, outside this defect. | `test_f8_fact_an_unauthenticated_client_holds_shutdown_open` still **passes unchanged** (A is still draining when B starts) | live `test_rw7_an_unfinished_request_cannot_hold_shutdown_open`: with the §8 hold, the server exited 10.1 s after SIGTERM (bound: ≥ 9 s and ≤ 20 s, tolerance stated in the test), and it removed its own token file. In §8.2 F8 the same hold kept the server alive more than 45 s. |
| RW8 | **Whole-tree check, ancestors, and a per-request pin** (`server/uitree.py`). *Start-up* (`pin_ui_dir`): the directory is resolved (`realpath`) and `stat`ed. On POSIX the following must belong to the user and must not be group- or world-writable: the resolved directory; for the default `web/dist`, its ancestors up to and including the checkout root; the configured path `root`, `web/` (judged by target if symlinked); and the whole tree. The tree is walked with `os.walk` and `lstat`; it may hold no symlinks and only directories and regular files. Every ancestor above the root, up to `/`, must belong to the user or root and must not be group- or world-writable unless it is a sticky directory (others cannot rename entries in it; this is how `/tmp` works). An explicit `--ui-dir` gets the directory and ancestor checks at start-up (exit 2 with the reason); its tree is checked file by file at request time. The verifier's §6 live tests put symlinks inside a `--ui-dir`, which StaticFiles already refuses to follow out. A refused default prints the reason and starts in dev mode. *Swap window:* the check returns a `PinnedUiDir` (resolved path, `st_dev`, `st_ino`, the ancestor chain), and that object, not a path, goes to `create_app`. The server serves the resolved path, so re-pointing a `dist` symlink changes nothing. A `StaticFiles.lookup_path` override calls `PinnedUiDir.check` for every file found. The check requires that the directory is still the pinned inode (otherwise **503**), that the ancestors still pass, and that every component from the directory down to the file is a strict, non-symlink entry (otherwise **403**). A rebuild in place keeps the inode and is served: Vite empties `outDir` and writes into it. Of the three options I chose "pin the realpath and inode and re-validate per request": serving relative to a directory descriptor is not portable (macOS has no `/proc/self/fd/N/…` path walk), and StaticFiles opens by path. A copy at start-up would stop in-place rebuilds from being served. **Residual risk:** the per-request check and FileResponse's `open` are separate calls. In between, only an entry in the checked chain could change, and the check has just shown that no other user can write any of them, so only the user's own processes and root could (outside the threat model). On Windows only the inode pin applies (no mode or owner bits; ACLs are not inspected). | `test_f9_rw8_writable_scripts_or_parent_are_refused` (×3): strict xfail removed, **pass unchanged**. | `test_rw8_every_strict_entry_is_checked` (×5: root, web, assets, a script), `…_a_symlink_inside_the_default_dist_is_refused`, `…_ancestors_above_the_root_may_be_sticky_but_not_open`, `…_explicit_ui_dir_is_checked_too` (incl. the CLI's exit 2), `…_a_replaced_dist_is_not_served` (503 with the UI headers, never the planted content), `…_a_rebuild_in_place_is_served`, `…_a_file_or_ancestor_loosened_after_start_is_refused`, `…_repointing_a_symlinked_dist_changes_nothing` |

### 9.2 Verifier tests I changed, and why

Only the five strict-xfail markers were removed from `tests/verify_web_r3_*.py`, with one
exception that the fix makes unavoidable. Four older tests (§6) pinned behaviour that RW7 (b)
and (c) remove by design. Each change is marked `RW7 retarget` or `RW8 retarget (implementer,
web-verification.md §9)` in the source. **The verifier should re-check these.**

- **`verify_web_r3_unit.py::test_f9_fact_a_writable_parent_lets_dist_be_swapped_after_the_check`.**
  This fact asserted the defect itself. Its first step is `default_ui_dir(root)` with a 0777
  `web/` and `assert dist is not None`, which directly contradicts the RW8 xfail case
  `("web", 0o777)` → `None`. No fix can pass both. The test is inverted, keeping its name and
  steps: the 0777 `web/` is refused. With `web/` back at 0755, the same rename-and-plant (the
  user can always write `web/`) is no longer served: `GET /` returns 503, not `PLANTED-UI`. No
  other line changed.
- **`verify_web_recheck_bootstrap.py::test_c14_tampered_origin_file_is_ignored_and_ui_falls_back`
  (×7).** This asserted that `aeroforge ui` falls back to 47611 (exit 0) when the origin file
  is invalid, which is exactly the RW7 fallback. Now it asserts exit 2, no page and no browser.
  The C14 property (a tampered origin is never used) is kept.
- **`…::test_c14_redirect_page_symlink_is_not_followed`.** This had no origin file, so it relied
  on the fallback. It now writes a valid origin file first. The symlink assertions are
  unchanged.
- **`…::test_c16_no_agent_tool_takes_an_origin_or_host_argument`.** `hits == ["…/cli.py"]` became
  `set(hits) <= {"…/cli.py"}`. `aeroforge ui` no longer imports `ALLOWED_ORIGINS`, so outside
  `server/` nothing matches at all, which is stricter than before.
- **`verify_web_recheck_live.py`, the `server` fixture** (used by C10 ×3, C4 and C13). It now
  starts the server with `--no-serve-ui`. These tests exercise the dev-mode flow with the 47611
  origin. With `web/dist` built, a plain server serves its own UI and now refuses 47611 (fix
  (c)), so they got 403. This is the same pin to dev mode as `Live` in §7.2. Before this round,
  they passed in served mode only because of the RW7 precondition.

### 9.3 Results

- **Gate** `bash scripts/check.sh` (full, after `npm run build`; at `15a3a36`'s content, before
  this report section was appended): **All checks passed**, exit 0. That covers cargo fmt,
  clippy and test; ruff; web `npm ci`, typecheck, lint and unit tests (**22 files, 209 passed**);
  pytest **1423 passed**, 0 xfailed (§8.2 had 1396 passed + 5 xfailed; +5 former xfails, +22 new
  tests); cargo-deny, licences, notices, pip-audit, API types, npm licences, build.
- **Verifier's strict xfails:** all five pass with only the marker removed:
  `test_f8_rw7_old_cleanup_spares_the_newer_servers_files`,
  `test_f8_rw7_aeroforge_ui_never_hands_a_squattable_code`,
  `test_f9_rw8_writable_scripts_or_parent_are_refused[web/dist/assets-511 | …app.js-438 | web-511]`.
- **e2e** `npm run e2e` with `AEROFORGE_E2E_API_PORT=47794 AEROFORGE_E2E_UI_PORT=47795` (both
  checked free first), 28 tests: **26 passed, 1 failed, 1 skipped**, the same as §6.2, §7.3 and
  §8.2. The failure is `workflow.spec.ts` (`[data-testid^="node-"]` not found; C22, no analyses
  plugin). The skip is B7 in `dev`, by design. B7 and B9 `served`, and RC1–RC5, pass.
- **Mutation checks** (each applied to the committed code alone, then reverted with
  `git checkout`):

  | Mutation | Tests that fail |
  |---|---|
  | `_unlink_if` ignores the stamp and content | 4 of 5 (`test_f8_rw7_old_cleanup_…` and 3 `test_rw7_cleanup_spares_…`; the one that passes is "removes its own files") |
  | `aeroforge ui` falls back to 47611 again | `test_rw7_aeroforge_ui_refuses_without_an_origin_file` |
  | the served UI keeps the dev origins (`ui_origins = args.ui_origin`) | `test_rw7_a_served_ui_does_not_accept_the_dev_origins` |
  | no per-request `pinned.check` | 3 (replaced dist, loosened file, verifier `test_f9_fact_…` inverted) |
  | `timeout_graceful_shutdown=None` | `test_rw7_an_unfinished_request_cannot_hold_shutdown_open` (no exit within 20 s) |
- **Merge note (T21, desktop).** During e2e I saw another session's packaged-app test start
  `aeroforge.server.cli --ui-dir <bundle>/Contents/Resources/web`. With this change, an explicit
  `--ui-dir` and every file served from it must be owned by the user running the server. A
  bundle installed root-owned (e.g. by a `.pkg` installer into `/Applications`) would then get
  exit 2 or 403. Root-owned and not writable by others is safe in this threat model, so
  allowing root as owner for an explicit `--ui-dir` would be a sound follow-up if the desktop
  installer produces root-owned files. I did not test the desktop branch.

### 9.4 Status

| ID | Status |
|---|---|
| RW7 | **fixed** (a, b, c) and shutdown bounded (d); verifier tests pass unchanged; awaiting verifier re-check |
| RW8 | **fixed** (whole tree, ancestors, per-request pin); verifier tests pass unchanged; one fact test inverted (§9.2); awaiting verifier re-check |

### 9.5 Process hygiene

- I started: the gate's own servers (every suite in its own port range), my live tests on
  47740–47759, and the e2e API and Vite on 47794/47795 (checked free first). 47610 and 47611 were
  never bound. Each server was stopped by its test or by Playwright, and afterwards no listener
  of mine remained (`lsof -iTCP:47794,47795 -sTCP:LISTEN` empty; `pgrep` shows no `aeroforge` server or Vite process of mine).
- No sudo, no global install, no global config change. No `.venv`, `target/` or `node_modules`
  copied from another worktree.

### 9.6 Follow-up: a root-owned explicit `--ui-dir` (maintainer decision)

- **Decision (maintainer).** For an explicit `--ui-dir`, every directory and file in the
  served tree may be owned by the current user **or root**. It must still not be group- or
  world-writable and must contain no symlinks. Installed app bundles are usually root-owned, and
  root can change anything anyway, so this adds no attacker. The default `web/dist` checkout tree
  stays user-owned only. This resolves the T21 merge note in §9.3.
- **Implementation** (`server/uitree.py`):
  - `pin_ui_dir` sets `PinnedUiDir.root_owner_ok` exactly when no checkout `root` is given (an
    explicit `--ui-dir`, or `create_app(ui_dir=path)`).
  - The owner rule for strict entries (`_problem(..., root_ok=...)`) then admits uid 0, both at
    start-up (the directory itself, and the whole tree when `full_tree`) and in the per-request
    re-check of every component down to the served file.
  - The default `web/dist` passes `root`, so its tree, `web/` and the checkout root stay
    user-only. The ancestor rule above the tree is unchanged.
  - The owner is read through `_owner(path, st)`, a seam for tests, which cannot create
    root-owned files without sudo.
- **No symlinks, per request.** `PinnedUiDir.passes_symlink`, called first in `lookup_path`,
  `lstat`s each component of the requested path below the served directory and answers 404 if
  one is a symlink. Until now a symlink inside an explicit tree that pointed inside it was served
  through its resolved target. An explicit tree is still not walked at start-up: the verifier's
  §6 C17 fixture starts a `--ui-dir` that contains symlinks and expects 404 for them, and
  per-request refusal gives exactly that.
- **New tests** (`tests/test_server_web_r3_fixes.py`, `test_followup_*`, 6):
  - a root-owned explicit tree is accepted at start-up and served (200);
  - a root-owned subtree in the default `web/dist` is refused;
  - another user's explicit tree is refused at start-up, and another user's file inside an
    explicit tree gets 403 per request;
  - a root-owned tree with a group-writable file gets 403 per request, and with a
    group-writable directory is refused at start-up;
  - symlinks inside an explicit tree (to a file and to a directory, both inside the tree) get
    404.
- **Mutation checks** (each reverted afterwards):

  | Mutation | Tests that fail |
  |---|---|
  | root never allowed in the tree | 3 |
  | root allowed everywhere (the default included) | 1 (the default `web/dist` test) |
  | no per-request symlink check | 1 (the symlink test) |

- **Gate** `bash scripts/check.sh` (full, before this subsection was appended): **All checks passed**, exit 0. That covers cargo fmt, clippy and test; ruff; web `npm ci`, typecheck, lint and unit tests (**22 files, 209 passed**); pytest **1429 passed**, 0 xfailed (1423 + the 6 follow-up tests); cargo-deny, licences, notices, pip-audit, API types, npm licences, build. e2e was not re-run for this follow-up: the change touches only the served-tree owner rule and symlink handling, which the unit and live pytest suites cover, and the gate builds `web/dist`.

### 9.7 Follow-up: MH-1 and MH-2 from the desktop verification (`--ui-dir` no more writable than the code)

- **Found by** the desktop verifier (`verify/desktop`, desktop-verification.md §2.5).
  - **MH-1, High:** `/Applications` is `drwxrwxr-x root:admin`. `pin_ui_dir` refused it as an
    ancestor of an explicit `--ui-dir`, so an app drag-installed in the standard macOS location
    exited 2 and got no IDE. The root-owner follow-up (§9.6) did not help, because the problem
    is the mode.
  - **MH-2, Medium:** a bundle installed by user A was refused for user B.
  - Confirmed here on the real host: `stat /Applications` gives uid 0, gid 80 (admin),
    mode 0775.
- **Decision (maintainer).** An explicit `--ui-dir` must be no more writable than the
  server's own code. The default `web/dist` checkout rule is unchanged (user-only).
- **Implementation** (`server/uitree.py`, rewritten around *writers*):
  - **`writers(path, st, sticky_protects=…)`** returns `("uid", owner)`, plus `("gid", group)`
    if group-writable and `EVERYONE` if world-writable. For a directory in the ancestor role, a
    sticky bit drops the group and everyone: non-owners cannot rename or remove others'
    entries there. This extends the maintainer's "everyone when world-writable without
    sticky" to the group bit for the same reason. In the code-writer set it only removes a
    principal, so it is never more permissive.
  - **`code_writers(code_dir=None)`** is the union of the writers of the imported `aeroforge`
    package directory, its containing directory and every ancestor to `/`.
  - **Explicit `--ui-dir`:** the tree (start-up: the directory; per request: every component
    down to the file) and every ancestor pass if `writers ⊆ code_writers ∪ {user, root}`. Tree
    entries get no sticky exemption, because a sticky directory inside the UI still lets others
    add files.
  - **Default `web/dist`:** expressed in the same terms and unchanged. The tree, `web/` and the
    root allow `{user}` with no sticky exemption; ancestors above the root allow `{user, root}`
    with the sticky exemption.
  - **Per request:** `PinnedUiDir` stores each ancestor's rule and the tree's writer set from
    start-up. Per-request checks use exactly those sets; the code is not re-read.
  - **Test seam:** `_meta(path, st) → (uid, gid, mode)` replaces the §9.6 owner-only `_owner`
    hook.
  - **`dry_run_ui_dir(path, code_dir=None)`** is read-only (`lstat` only). It checks an install
    location that need not exist yet, judging the existing prefix and its ancestors.
  - In a source checkout, `code_writers` is `{user, root}`. An explicit `--ui-dir` there behaves
    exactly as after §9.6.
- **Residual risk:** group membership is not resolved. A gid is one principal, so a
  group-writable code location trusts every member of that group (on macOS, `admin` for
  `/Applications`) for the UI as for the code. This is stated in SECURITY.md.
- **New tests** (`tests/test_server_web_r3_fixes.py`, `test_mh*`, 6). They use the `_meta`
  injection; nothing is created as root, admin or another user, and there is no sudo.
  - **`/Applications`-like 0775 `root:admin` ancestor, code in the same bundle:** passes at
    start-up and is served. Per request, a file writable by another group gets 403, and so does
    the ancestor once it becomes writable by another group.
  - **The same, with the code in a user-only directory:** refused, both for the admin-writable
    ancestor and for an admin-writable UI tree.
  - **Bundle owned by an installer uid** (not the running user), with the code owned by the same
    installer: passes and is served. With only the UI owned by the installer: refused.
  - **World-writable non-sticky ancestor:** refused. The sticky 1777 variant passes.
  - **Real `/Applications`, read-only dry run:** `dry_run_ui_dir` for a bundle path that does
    not exist and has its code in the same bundle returns `[]`. With this checkout's code it
    reports "/Applications is group- or world-writable". Measured: uid=0 gid=80 mode=0o775.
- **§9.6 tests updated:** they use the new seam, and their messages now read "owned by a user
  other than you…".
- **Mutation checks** (each reverted afterwards):

  | Mutation | `mh`/`followup` tests that fail |
  |---|---|
  | code writers ignored (`{user, root}` only) | 3 |
  | the sticky bit never protects | 1 |
  | the group-write bit ignored | 4 |
  | ancestors not re-checked per request | 1 (added for this: the ancestor case in the `/Applications` test) |

- **Gate** `bash scripts/check.sh` (full, before this subsection was appended): **All checks passed**, exit 0. That covers cargo fmt, clippy and test; ruff; web `npm ci`, typecheck, lint and unit tests (**22 files, 209 passed**); pytest **1435 passed**, 0 xfailed (1429 + the 6 MH tests); cargo-deny, licences, notices, pip-audit, API types, npm licences, build. e2e was not re-run: only the `--ui-dir` writer rule changed, and the e2e `served` project uses this checkout's `web/dist` with user-owned 0755/0644 modes. That is the same set as before for a checkout (`code_writers` = `{user, root}`). `verify/web-r4` was not touched.

## 10. Verifier re-check of RW7–RW8 (round 4)

- Independent verifier, not the implementer. Branch `verify/web-r4`, worktree
  `.worktrees/recheck-web4`, created from `origin/feat/web` at `8fd881f`. Scope: the commits
  after `4f667cd` (`7019c5c`, `15a3a36`, `b0b2149`, `8fd881f`). 2026-12-10, macOS arm64 (APFS,
  case-insensitive). This worktree's own `.venv` (fresh `uv sync --locked --all-extras
  --all-groups`; the `.venv/bin/pytest` shebang points into this worktree), `node_modules`
  (`npm ci`) and `web/dist` (`npm run build`). Nothing was copied from another worktree.
- New tests: `tests/verify_web_r4_*.py`. Each open defect has a strict xfail naming its ID.
  Live servers use 47800–47819, checked free first. 47610 and 47611 are never bound.

### 10.1 Expectations (written and committed before running anything)

From reading the diff, `uitree.py`, `security.py`, `server/cli.py`, `aeroforge/cli.py`,
`service/runs.py`, `project/store.py`/`fsutil.py` and `origin/feat/desktop:desktop/src-tauri`:

| # | Item | Expectation |
|---|---|---|
| E1 | RW7 (a) cleanup | **PASS**. `_unlink_if` checks stamp `(dev, ino, mtime_ns)`, exact content and a final `lstat` `(dev, ino)`. Files rewritten in place, replaced with identical content, replaced by symlinks or re-created are spared. The race left is `lstat` → `unlink` (µs), open only to same-user processes. Its worst outcome now is losing a newer server's file: `aeroforge ui` then exits 2 (no fallback). It is an availability nuisance, not a code leak. Same-user processes can read the token anyway, so I expect no abuse beyond the documented residual. Redirect page: removed only when it holds a code MAC'd under this server's token. Expect PASS, including a page holding a code under another token, a page with junk, and a page with a truncated code. |
| E2 | RW7 (b) `aeroforge ui` | **PASS** for missing, empty, malformed, non-loopback and oversize-with-junk origin files (exit 2, no page, no browser). **Observation expected:** `read_launch_origin` uses `read_text()`, which follows symlinks and reads without a size bound. A same-user symlink to a valid origin file is used. A FIFO at the path blocks, and `/dev/zero` could exhaust memory. Only the user's own processes can plant either (0700 directory), so I expect at most an Info note, not a defect. |
| E3 | RW7 (c) served origins | **PASS**. The only production caller of `create_app` with `ui_dir` is `server/cli.py`, which passes `[]`. `openapi.py` passes no `ui_dir` (dev mode). The MCP server never builds the HTTP app. The desktop sidecar runs the CLI with `--ui-dir` and `--ui-origin http://127.0.0.1:<port>` (its own origin). No shipped entry point gets 47611 in served mode. The library default (`ui_origins=None` with `ui_dir`) still includes 47611. It is documented and reachable only from code. |
| E4 | RW7 (d) shutdown | The 10 s bound holds, and jobs run on daemon threads untouched by it. **Expected finding (pre-existing, not caused by RW7 (d)):** when the process exits while a job thread is between `append_line(log.jsonl)` (its `fsync` drops the GIL) and `atomic_write(log.head)`, `log.head` is left stale. Every later `_log` then chains from the stale head, so `verify_log`/`events()` raise `LogIntegrityError` for good. Results and reports are written with `atomic_write`, so I expect no truncated file, only orphaned `.tmp` files and possibly a report directory without `report.md`. Jobs are in memory only. After a restart the job id is unknown (404), not "running". This is documented in `docs/modules/service.md` ("a server restart forgets running and finished jobs"). SECURITY.md and web.md do not say that an in-flight job dies at shutdown. |
| E5 | RW8 tree rules | **PASS** for the documented rules: the default tree is user-only; an explicit `--ui-dir` may be user- or root-owned; 503 on a replaced directory; 403 on an unsafe file; 404 on an in-tree symlink. **Expected findings / notes:** (i) **check→open TOCTOU:** neither `O_NOFOLLOW` nor `openat`; FileResponse re-opens by path. Only a writer of a checked component, that is the user or root, can win it. As documented. (ii) **Hardlinks:** not detected (`st_nlink` unused). They are harmless: owner and mode are per inode, and planting a link needs write on a strict directory. (iii) **Case and Unicode (APFS):** `lstat` resolves case and normalisation variants to the same entry, so the symlink and owner checks still bite. Expect PASS. (iv) `..` is removed lexically by Starlette's `get_path` before the check. With no symlinks inside the tree, lexical equals physical. Expect PASS. (v) **macOS extended ACLs:** `_problem` checks only mode bits. An ACE such as `everyone allow write` on a user-owned 0644 file in `dist` lets every user rewrite the script the page runs, and the check still passes. **Expect a new Low defect (RW9)**, the same class as RW8. On Linux, POSIX ACLs show in the group bits (mask), so they are caught there. (vi) Sticky world-writable ancestors (`/tmp`) are correctly allowed above the tree only. (vii) A non-default `--ui-dir` with symlinks: no start-up walk, 404 per request. Consistent with the default (refused at start-up) in effect; expect PASS. (viii) The owner seam `_owner` is a module function. It is reachable only by monkeypatching in-process, not from config, environment or CLI. Expect PASS. |
| E6 | Desktop (#36) | **Expect a hazard, probably High for the packaged macOS app:** `/Applications` is `root:admin 0775`, group-writable and not sticky. The ancestor rule refuses it, so `aeroforge-server --ui-dir /Applications/AeroForge.app/Contents/Resources/web` exits 2 at start-up, and the desktop shell reports "the service exited during start-up". §9.6 claimed the T21 note was resolved, but it covered only the owner of the tree, not this ancestor. Linux `/usr/lib` and `/opt` (0755 root) pass, and Windows has only the inode pin. Shutdown: the shell sends SIGTERM and SIGKILLs after 10 s, equal to the server's own 10 s grace. With a held request the SIGKILL can win and skip cleanup (stale files only; the next start deletes the token file before it spawns). Expect an Info note. `--ui-origin` = own origin: compatible. |
| E7 | §9.2 retargets | The inverted `test_f9_fact_…` is legitimate and strictly stronger (503, not planted). The C14 ×7 retarget is legitimate: a tampered origin is never used, and now there is no page at all. C14 symlink: legitimate. **C16:** `set(hits) <= {cli.py}` can pass with an empty file list, so I will check that it still scans the agent-facing modules (non-vacuity). **`server` fixture `--no-serve-ui`:** justified for the 47611 flow, but C10 ×3, C4 and C13 lose served-mode coverage. I will restore them in served mode (own origin) in new tests. |
| E8 | e2e | Same as §9.3: 26 passed, 1 failed (`workflow.spec.ts`, C22), 1 skipped (B7 `dev`). Note: the `served` project passes `--ui-origin` for the Vite port, so e2e never runs the new default (served, no `--ui-origin`). I will cover that in a live pytest. |
| E9 | Gate | `bash scripts/check.sh` passes with `web/dist` built, apart from my strict xfails. |

**Scope extension (maintainer, mid-round): c6160f8.** It implements the MH-1/MH-2 rule for an
explicit `--ui-dir` (§9.7): the tree and its ancestors may be written only by
`code_writers() ∪ {user, root}`. It was merged into `verify/web-r4` at `9fa7e01`, after the
8fd881f results below had been recorded. Expectations, written and committed before running
anything on it:

| # | Item | Expectation |
|---|---|---|
| X1 | My round-4 suites | The test for the `_owner` seam and `root_owner_ok` and the directory-ACL test use names that c6160f8 replaced (`_meta`, `tree_writers`). These are verifier-owned tests, so I retarget them to the new names and state that here. RW9 stays open: `writers()` reads only mode bits. |
| X2 | Package dir via a symlink | `_code_dir()` resolves the path, so whoever writes the directory holding the symlink is not counted. That makes the trusted set narrower, which is safe. A symlinked `--ui-dir` is resolved and judged by its target. Expect PASS. |
| X3 | Code dir inside a writable parent | The parent's group (or everyone) joins `code_writers`, so a UI they can write is accepted. They could already rename and replace the code, so no new attacker is admitted. Sound; expect PASS. |
| X4 | Sticky group-writable ancestor (deviation) | Sound. In a sticky directory only the entry's owner, the directory's owner (already a writer) and root can rename or remove entries. Group members can only add new names, which never change how an existing path resolves. Case and Unicode variants resolve to the existing name on APFS. Expect PASS. |
| X5 | `dry_run_ui_dir` | Read-only (`lstat`/`stat`). **Expected Info:** for a path that does not exist yet, it checks the lexical ancestors without resolving them, so a symlinked ancestor such as macOS `/tmp` or `/var` is reported as "is a symlink", although `pin_ui_dir` would resolve it and pass (a false positive). |
| X6 | Per-request ancestor checks | Each ancestor is re-checked with its start-up rule. An ancestor or file that becomes writable by a principal outside the set gets 403; expect PASS. |
| X7 | Influencing `code_writers` | `PYTHONPATH`, a `.pth` file or the start directory (`python -m` puts it first on `sys.path`) can place a fake `aeroforge` where an attacker can write, which widens the set. Anyone who can do that already runs code in the server, so no new attacker is admitted. Expect no defect. The set covers only `aeroforge`'s own location, not the interpreter or the dependencies, which is narrower and therefore safe. RW9 (ACLs) applies to the code side too: an ACL that lets others write the code is not counted. |
| X8 | e2e, gate | Same as at 8fd881f (26/1/1). The gate passes apart from my strict xfails. |

### 10.2 Results

Tests: `tests/verify_web_r4_unit.py` (58), `verify_web_r4_live.py` (7, live on 47800–47819),
`verify_web_r4_store.py` (6, child processes), and `verify_web_r4_codewriters.py` (16, c6160f8
only). Strict xfails name their defect. With `--runxfail`, each fails on its stated assertion;
I checked the RW9 messages explicitly, and fixed one RW9 test whose precondition was wrong
before committing.

| State | My suites | Full pytest | e2e (`npm run e2e`, API 47818, UI 47819, both checked free) |
|---|---|---|---|
| 8fd881f (+ my tests, `66bced6`) | unit 55 passed, 3 xfailed (RW9); live 7 passed; store 4 passed, 2 xfailed (RW10, RW11) | **1495 passed, 5 xfailed**, exit 0 (1429 + 66 new) | **26 passed, 1 failed, 1 skipped**: `workflow.spec.ts` (C22, no analyses plugin; as in §6.2–§9.3); B7 `dev` skipped by design; B7/B9 `served` and RC1–RC5 pass |
| c6160f8 merged (`9fa7e01`, + `3d707f4`) | unit 55 passed, 3 xfailed; live 7 passed; store 4 passed, 2 xfailed; codewriters 16 passed | **1517 passed, 5 xfailed** in the full gate, exit 0 (§10.6) | **26 passed, 1 failed, 1 skipped**: identical to 8fd881f |

e2e caveat: its `served` project passes `--ui-origin` for the Vite port, so it never runs the
new default (served UI, no `--ui-origin`, own origin only). `verify_web_r4_live.py` covers that
default live: C10, C4 and C13 in served mode, the RW7 chain, and the desktop argv.

**Mutation checks** (each applied alone to the implementation, then `git checkout`; afterwards
`git diff --quiet -- python` was clean):

| Mutation | At | Tests that fail |
|---|---|---|
| no per-request `PinnedUiDir.check` | 8fd881f | 5 (inverted `test_f9_fact_…` and 4 of mine) |
| `aeroforge ui` falls back to 47611 again | 8fd881f | C14 ×7; my E2 tests (13); the live RW7 chain |
| `_unlink_if` ignores stamp and content | 8fd881f | 9 of my E1 tests |
| no per-request symlink check | 8fd881f | 4 of my E5 tests |
| served mode keeps the dev origins (`ui_origins = args.ui_origin`) | 8fd881f | 4 of 7 live tests (served C10 ×2, C13, RW7 chain) |
| sticky bit never protects | c6160f8 | 3 codewriters tests |
| ancestors not re-checked per request | c6160f8 | 1 (X6) |
| `_code_dir()` not resolved | c6160f8 | 1 (X2) |

### 10.3 Pass/fail against the expectations

| # | Verdict | Evidence |
|---|---|---|
| E1 RW7 (a) cleanup | **PASS**, as expected | These are all spared: a replacement with identical content on a new inode, a rewrite in place with the same length, a symlink replacement, and a rewrite with the mtime restored. The documented `lstat`→`unlink` race, played deterministically, loses B's origin file. Its only effect is that `aeroforge ui` exits 2 with no page (no code goes to a guessed origin). Redirect page, 7 cases: removed only for a code MAC'd under this server's token (an expired one of ours too); kept for another token, junk, truncated, other-then-own, or empty; a symlinked page is neither followed nor removed. I found no same-user abuse beyond availability: a same-user process can read the token file anyway. **O1** (below) widens the window slightly for the unstamped link file. |
| E2 RW7 (b) `aeroforge ui` | **PASS**, as expected | Exit 2, no page and no browser for every case: empty, newline, garbage, non-loopback, no port, `:0`, path, two lines, non-UTF-8, `javascript:`, userinfo, 16 MiB oversize junk, and a directory at the path. Live: with the origin file removed from a running served server, exit 2 with the message, and a code minted from its token is refused with `Origin: …47611` (403). **O2:** a symlink to a valid origin is followed, and a FIFO blocks the command (same user only). |
| E3 RW7 (c) served origins | **PASS** | Production `create_app` calls: `server/cli.py` only (passes `[]` when serving without `--ui-origin`) and `openapi.py` (`create_app(svc)`, no `ui_dir`). The MCP package never imports `aeroforge.server`. The desktop sidecar (feat/desktop `service.rs`) passes `--ui-dir` plus `--ui-origin http://127.0.0.1:<port>`, its own origin. The library default with `ui_dir` still contains 47611 (recorded test; code only, documented in the docstring). Live: in the served default, 47611 and localhost:47611 get 401/403 on exchange, 403 on the API and on the WebSocket, and no CORS grant. |
| E4 RW7 (d) shutdown | **PASS for the bound; two findings as expected** | Live: with the §8 hold the server exits **10.23 s** after SIGTERM and removes its files. Killed mid-write of `report.html`: the earlier files are complete, `report.html` is missing (never truncated), and an orphan `.tmp` is left. Killed after `evidence.json`: the report is listed, but its HTML and Markdown return 404 (**O4**). Exit (the main thread returns) while the job thread sits between `append_line` and the `log.head` update: `verify_log` → "log.head does not match the last log line", and after a fresh process logs one more event → "line 5: broken hash chain", for good (**RW10**). The abandoned job is not left "running": after a restart `get_run` → NotFoundError and `list_runs` → `[]`, as docs/modules/service.md documents. SECURITY.md still says jobs "are not affected" (**RW11**). |
| E5 RW8 tree rules | **PASS except (v) → RW9** | (i) check→open is not atomic (no `O_NOFOLLOW`, no `openat`): shown by a swap inside the check hook. Documented residual; only the user and root can do it, or others where RW9 applies. (ii) Hardlinks: judged per inode. A link to a safe file outside is served; a link to a 0666 file is refused at start-up (default) and gets 403 (explicit). `st_nlink` is not needed. (iii) Case variants (APFS, case-insensitive) of a symlink → 404; of an unsafe file → 403. (iv) NFC and NFD names → 404/403, never 200. (iv) 12 `..` and `//` shapes via raw ASGI scopes → 404 and never the outside file. (An HTTP client rewrites `//lnk` to `/`; that artefact misled my first run.) (v) **RW9:** an ACL `everyone allow write,append` on `app.js` (mode still 0644) passes the start-up walk and is served (200). An ACL added after start-up is served too, and so is a file that inherits an ACL in a rebuild. ACLs on directories that only add or delete entries are caught by the owner check and the pin. (vi) Sticky world-writable ancestors are allowed above the tree only; refused inside the checkout and on the served directory. (vii) An explicit tree with symlinks (to a file or directory, inside or outside) → 404 for every path shape, and a symlinked `index.html` fails closed (404). That is consistent with the default's start-up refusal. (viii) Owner seam: referenced only in `uitree.py`; no environment variable, CLI option or configuration reaches it. Re-checked after c6160f8 (`_meta`, `code_dir`). Bind mounts and `mount` (reasoning, no sudo): macOS lets a non-root user mount only on a directory they own, so another user cannot cover the user's tree. A same-user mount over `dist` or an ancestor changes `st_dev`/`st_ino` → 503. Linux unprivileged mounts live in the attacker's own namespace and are not seen by the server. |
| E6 Desktop | **Hazards confirmed; MH-1 to MH-3 known** | At 8fd881f, `/Applications` (root:admin 0775) fails the ancestor rule (MH-1, found by the desktop verifier; not re-derived). c6160f8 admits it when the code is in the same bundle: 3 implementer tests, plus my X3/X7 reasoning. The live test of the desktop argv passes: it serves, accepts its own origin only, writes a 0600 link file, and SIGTERM cleans up. **O3:** the shell's SIGKILL grace (10 s) equals the server's own; with a held request the server needs 10.23 s, so the SIGKILL lands first and the cleanup is skipped (stale files; the shell removes the token file before the next spawn). |
| E7 §9.2 retargets | **All legitimate** | See §10.4. |
| E8 e2e | **PASS** (26/1/1, unchanged) at both 8fd881f and c6160f8 | §10.2 |
| X1 | As expected | 3 verifier-owned tests retargeted to `_meta` and `tree_writers` (marked `c6160f8 retarget (verifier, §10)`). RW9 is still open at c6160f8: `writers()` reads only mode bits. |
| X2 symlinked code dir | **PASS** | `_code_dir()` resolves. The writers of a symlink's directory are not counted, which is narrower and safe. Mutation "not resolved" → 1 failure. **O5:** `code_writers(code_dir)` does not resolve an explicit `code_dir`. On Linux (symlink mode 0777) a symlinked `code_dir` given to `dry_run_ui_dir` adds "everyone", and the dry run passes anything (shown with `_meta`). It affects the dry run only. |
| X3 writable parent of the code | **PASS (sound)** | The group of a 0775 parent joins `code_writers` and a UI it can write is accepted. The test shows that the same group can rename the code away. Without that group write, the UI is refused. |
| X4 sticky cancels group | **Sound** | In a sticky ancestor only the entry's owner, the directory's owner (already a writer) and root can rename or remove. Group members can only add names, and a case variant gets EEXIST on APFS. 1775 passes, 0775 is refused; sticky inside the tree is refused (start-up walk) or gets 403 per request. In `code_writers` the sticky bit only removes principals, so it is conservative. Note: group members of a sticky *package* directory could still add files (such as a missing `__pycache__`), so they could arguably modify the code. Leaving them out makes the set narrower, so it is still safe. |
| X5 `dry_run_ui_dir` | **PASS (read-only); 2 Info** | Modes and mtimes are unchanged after dry runs on existing and missing paths. **O6:** a missing path below a symlinked ancestor (macOS `/tmp`, `/var`) is reported as "is a symlink", although `pin_ui_dir` passes (a false positive). **O7:** an existing tree is not walked, so a world-writable file inside gives `[]`, while the server answers that file with 403. The dry run under-reports and never causes an unsafe file to be served. |
| X6 per-request ancestors | **PASS** | An ancestor at 0775 (a gid outside the set) → 403; at 1775 → 200; at 0757 → 403; restored → 200. Writer sets are frozen at start-up: loosening the code directory later does not widen the UI rule. |
| X7 influencing `code_writers` | **No defect** | `PYTHONPATH` pointing at a copy of the package in a world-writable directory → "everyone" ∈ `code_writers`. That same "everyone" can rewrite the module being run, so no new attacker is admitted. `-I` ignores `PYTHONPATH`, and the desktop runs `python -I -B` and removes `PYTHONPATH`/`PYTHONHOME`. In production the rule uses the imported package (`tree_writers == code_writers(pkg) ∪ {user, root}`). Not counted: the interpreter, the dependencies, and ACLs on the code (RW9). Each of these makes the set narrower, never wider. |
| X8 / E9 gate | §10.6 | |

### 10.4 Review of the §9.2 test changes (`git diff 4f667cd 8fd881f -- tests/`)

| Change | Verdict |
|---|---|
| Five strict-xfail markers removed (`test_f8_rw7_…` ×2, `test_f9_rw8_…` ×3) | Legitimate: the bodies are unchanged and they pass. |
| `test_f9_fact_a_writable_parent_lets_dist_be_swapped_after_the_check`, inverted | **Legitimate and stronger.** It keeps the same steps and now asserts that the 0777 `web/` is refused and that the swap gets 503, not the planted UI. Mutation (no per-request check) → it fails. |
| C14 ×7 (`tampered_origin_file_is_ignored_and_ui_falls_back`) → exit 2, no page, no browser | Legitimate: the property "a tampered origin is never used" holds more strongly, and it is mutation-sensitive (the restored fallback → 7 failures). The test name is now stale ("falls back"); cosmetic. |
| C14 symlink test writes a valid origin file first | Legitimate: needed to reach the symlink logic; the symlink assertions are unchanged. |
| C16 `hits == [cli.py]` → `set(hits) <= {cli.py}` | Legitimate, **not vacuous**: the scan covers `cli.py`, `mcp/server.py` and `service/tools.py` (all non-server modules), and the regex still matches the removed `ALLOWED_ORIGINS` import (`test_e7_c16_scan_is_not_vacuous`). |
| `server` fixture → `--no-serve-ui` (C10 ×3, C4, C13) | Justified for the 47611 dev flow, but served-mode coverage was lost. **Restored** in `verify_web_r4_live.py` against the default served UI with no `--ui-origin` (own origin only; dev origins refused). Mutation (served keeps the dev origins) → 4 failures. |

### 10.5 Defects (this round)

No Critical, High or Medium defect is open in #28 at 8fd881f or at c6160f8.

| ID | Sev. | At | Location | Defect | Test (strict xfail) |
|---|---|---|---|---|---|
| RW9 | **Low** | 8fd881f and c6160f8 | `python/aeroforge/server/uitree.py` (`_problem` at 8fd881f, `writers` at c6160f8) | On macOS the tree rule reads only `st_mode`. An extended ACL (`chmod +a "everyone allow write,append" app.js`, mode still 0644) lets every local user rewrite the script the page runs. The page receives the launch code, so that user can take the token. Start-up accepts it, the per-request check serves it (200), and an inheritable ACL on `dist` carries over to rebuilt files. It is the same class as RW8: it needs a mis-set permission, which is exactly what the check exists to catch. On Linux the ACL mask shows in the group bits, so it is caught. **Fix:** on macOS, refuse any entry that has an ACL with an `allow` entry granting write, append, add_file, add_subdirectory or delete_child to anyone other than the owner (read it via `acl_get_link_np` with ctypes, or `ls -led` at start-up only), or refuse any extended ACL on tree entries. | `verify_web_r4_unit.py::test_e5_rw9_an_acl_writable_script_is_refused_at_start_up`, `::test_e5_rw9_an_acl_added_after_start_up_gets_403`, `::test_e5_rw9_an_inherited_acl_is_refused` |
| RW10 | **Low**, pre-existing (service store, not #28's diff) | both | `python/aeroforge/project/store.py:389-394` (`_log`); `service/runs.py` (daemon job threads) | A job writes its final event with `append_line(log.jsonl)` (which calls `fsync`) and then `atomic_write(log.head)`. If the process exits between the two (the main thread returns after shutdown while the job thread is in the window, a SIGKILL, or the desktop's SIGKILL after its grace), `log.head` lags one line behind. `verify_log` then reports tampering, and every later event chains from the stale head, so the chain stays broken for good. No production code calls `verify_log`/`events()` today, so nobody is told and the API keeps working. **Fix:** on open (or in `_log`), treat a head that is exactly one line behind, where that line's `prev` equals the head, as crash recovery and advance the head; or write the head before the line and accept a head one line ahead. | `verify_web_r4_store.py::test_e4_rw10_exit_during_a_job_leaves_a_verifiable_log` |
| RW11 | Info (docs) | both | `SECURITY.md:39` | "analysis jobs are not requests and are not affected" suggests that jobs survive the shutdown. They are abandoned when the process exits right after it. api.md ("does not cut them short") is accurate only about the 10 s limit. **Fix:** say that in-flight jobs stop when the server exits and must be re-run, as service.md says. | `verify_web_r4_store.py::test_e4_rw11_security_md_does_not_claim_jobs_survive_shutdown` |

Observations (recorded facts, no xfail):
- **O1:** a server on a terminal has no stamp for `launch-url-<port>`. It removes that file if its token file was still its own when the cleanup started, so a same-user B that starts within that microsecond-to-millisecond window loses its link file (B's token and origin survive).
- **O2:** `read_launch_origin` follows symlinks and reads without bound or `O_NONBLOCK`: a FIFO hangs `aeroforge ui`. Same user only.
- **O3 (hazard for #36):** see E6. Recommend a shell grace above `SHUTDOWN_GRACE_S`, for example 15 s.
- **O4:** a report is listed from `evidence.json` alone, so a job killed before `report.html` leaves a listed report whose HTML answers 404.
- **O5, O6, O7:** `dry_run_ui_dir` limits (see X2 and X5).
- **MH-1 to MH-3** (desktop verifier): known and in progress. MH-1 and MH-2 are addressed by c6160f8 and verified here (X2–X7). MH-3 (a umask-002 bundle) is still refused unless the code is equally group-writable. On Ubuntu (umask 002 by default) a source checkout's default `web/dist` is also refused and falls back to dev mode (availability only).

### 10.6 Gate

`bash scripts/check.sh` (full), with `web/dist` built, at `3d707f4` (c6160f8 merged plus all my
tests; before §10.2–§10.8 were appended, and only this report changed after it). It ran in the
foreground of my session to completion: **All checks passed, exit 0.** That covers cargo fmt,
clippy and test; `uv sync`; ruff; web `npm ci`, typecheck, lint and unit tests (**22 files, 209
passed**); pytest **1517 passed, 5 xfailed** (§9.7's 1435 + 82 new passing + the 5 strict
xfails RW9 ×3, RW10, RW11); cargo-deny, Python licences, notices, pip-audit ("No known
vulnerabilities found"), API types, npm licences and the web build. At 8fd881f the full pytest
run (outside the gate) was 1495 passed, 5 xfailed (§10.2).

### 10.7 Merge recommendation

**Merge #31, then #28 back to back, right after #18, with c6160f8 included in #28.**
- RW7 (a–d) and RW8 are **fixed and verified**: tests from §8 pass unchanged, and the
  mutations are caught. No Critical, High or Medium defect is open.
- At 8fd881f alone, #28 would break the packaged macOS app in `/Applications` (MH-1) once #36
  lands. c6160f8 fixes that, and its rule is sound (X2–X7; the sticky deviation holds). Merge
  c6160f8 as part of #28.
- RW9 (macOS ACLs, Low): fix in a follow-up before a public macOS release. RW10 (store, Low,
  pre-existing): a separate issue for the service. RW11: a one-line doc fix, which can land
  with #28.
- For #36 (do not merge from here): raise `service::stop`'s grace above 10 s (O3). Keep
  `--ui-origin` set to the service's own origin, `-I -B`, and the explicit `--ui-dir`.
- The order constraint from §6.6 stands: #31 without #28 leaves the IDE unable to sign in.

### 10.8 Process hygiene

- I started:
  - `aeroforge-server` subprocesses on 47800–47819 (my live tests), each stopped by SIGTERM
    or SIGKILL in a `finally`;
  - one-off `aeroforge ui` and Python children (FIFO test killed after 5 s);
  - Playwright's API and Vite on 47818/47819 (twice; free before each run);
  - the gate's own suites in their own ranges.
- 47610 and 47611 were never bound. After each run, `lsof -iTCP:47800-47819 -sTCP:LISTEN` and
  `pgrep -f "vite|aeroforge.server"` were empty.
- Environment: fresh `uv sync --locked --all-extras --all-groups`, `npm ci` and `npm run build`
  in this worktree. Nothing copied. No sudo, no global install or config. Nothing was written
  outside this worktree, my scratch directory and pytest's `tmp_path`. `/Applications` was not
  touched.
- The implementation was not changed. Mutations were applied one at a time and reverted with
  `git checkout`; `git diff --quiet -- python` was clean afterwards. c6160f8 was merged as
  instructed. Changed: this report, four new `tests/verify_web_r4_*.py`, and three of my own
  tests retargeted to c6160f8's seam names (marked in the source).

## 11. Implementer resolution of RW9–RW11 and O4–O7

Base: `origin/verify/web-r4` at 305a87b, merged into `feat/web` (fast-forward from c6160f8).
My regression tests are in `tests/test_server_web_r4_fixes.py`.

### 11.1 Defect → fix → test

| ID | Fix | Tests |
|---|---|---|
| RW9 (Low) | `uitree.writers` = mode writers ∪ **ACL writers** (`_acl_writers`). **macOS:** the extended ACL is read with the libc API via ctypes (`acl_get_link_np`, or `acl_get_file` when following; `acl_get_entry`, `acl_get_tag_type`, `acl_get_permset_mask_np`, `acl_get_qualifier`, `mbr_uuid_to_id`). Every `allow` entry with any of write, append, delete, add_file, add_subdirectory, delete_child, writeattr, writeextattr, writesecurity, chown (bits checked against the SDK's `sys/acl.h`/`kauth.h`) adds its user, group or everyone (gid 12) as a writer; deny entries are ignored; an unresolvable qualifier becomes an "unresolved principal", which no rule allows. **Linux:** `system.posix_acl_access` is parsed (version 2; `ACL_USER`/`ACL_GROUP` entries with write after `ACL_MASK`). Verified in a `python:3.13-slim` container: a named user with `rw` shows in the mode only as `g+w` (0664), so the mask bounds *whether* anyone gets write but not *who*, and a trusted group could hide an untrusted named user; hence the parse. The mode check runs first, then the ACL check, at start-up, for every ancestor and per request. ACL writers get no sticky exemption. An ACL that cannot be read (or parsed) makes the entry unsafe (`cannot be checked`, 403/503 per request); in `code_writers` an unreadable ACL only narrows the set. Docs: SECURITY.md, web.md, the module docstring. | verifier: the 3 RW9 strict xfails now pass (markers removed). Mine: every modifying right for everyone refused (10 rights, parametrised); read-only rights accepted (7); deny entries ignored; named user (me accepted, nobody refused) and group; an ancestor ACL refused despite the sticky bit; an ancestor ACL added after start-up gives 403 and then 200 once removed; the real API reads what `chmod +a` wrote; unreadable ACL fails closed (start-up and 503 per request); Linux parser on synthetic blobs (mask, named group, owner/other ignored, malformed blobs refused); the Linux code path through a patched `os.getxattr` (no ACL, a named-user write grant, garbage). |
| RW10 (Low, pre-existing) | `store.py`: `_log` = `_recover_log()` + `_append()`, under the project lock; `Project.open` runs the same check, lock-free when the end of the log is consistent, otherwise it takes the lock and checks again (a live writer may be between its append and its head update). The check is O(1): it reads the end of `log.jsonl` (64 KiB, growing until it holds 3 newlines). It repairs only two states. **Head one record behind:** the last line is a complete record in canonical form whose `prev` is the head, and the line before it hashes to the head (or it is the only line and the head is missing). The head is replaced atomically and a `log_head_recovered` event is appended. **Torn last line:** bytes after the last newline while the head matches the last complete line. They are written to `log.torn-<sha256 prefix>`, cut off (`truncate` + `fsync`), and a `log_tail_quarantined` event is appended. Anything else is untouched, and `verify_log` now also reports an incomplete or non-JSON line as a `LogIntegrityError` instead of a `JSONDecodeError`. Both repairs log a warning on `aeroforge.project`. **Surfaced:** `ProjectSummary`/`ProjectDetail` gain `log_integrity` (`ok`/`broken`) and `log_problem`. The full chain check is cached per project and keyed on the log's inode, size, mtime, ctime and the head, so it is not run per request. `aeroforge-server` prints `WARNING: project '…': event log integrity check failed: …` at start-up for each broken log (`AeroForgeService.log_problems`). The web explorer shows a `log` tag on such projects. | verifier: `test_e4_rw10_exit_during_a_job_leaves_a_verifiable_log` passes (marker removed). Mine: head one behind is advanced on open (event, warning, chain verifies after a later event); a missing head after the first record; the next append also recovers; 7 damages (two behind, wrong `prev`, non-canonical, not JSON, an edited middle line, a garbage head, a fork chained onto the head after another record) are left byte-for-byte untouched and reported; torn tail quarantined; a torn tail after a stale head left alone; a reader opening while a writer is mid-append waits and does not "recover"; logs above 64 KiB; the service field, its cache and `/api/projects`; the live server's start-up warning. |
| RW11 (docs) | SECURITY.md now says: the 10 s limit does not apply to jobs, but they run on threads in the process and die with it; an in-flight job is abandoned, its results are not stored, and after a restart it is unknown (404). It also covers atomic files, incomplete reports and log recovery. api.md and service.md say the same. | verifier: `test_e4_rw11_security_md_does_not_claim_jobs_survive_shutdown` passes (marker removed). |
| O4 | Reports are listed with an explicit state: `ReportSummary.complete` and `missing` (report.md, report.html and every plot named in evidence.json). A regeneration first removes the old report.md and report.html, so a job cut short leaves an incomplete report rather than a mix of old and new files. A missing file's 404 says the report is incomplete and must be generated again. The web Report panel shows an `incomplete` tag (listing the missing files) and hides their download buttons. Writing through a temporary directory and renaming it was rejected because a regeneration would have to replace a non-empty directory, which is not atomic on POSIX. | Mine: a complete report lists `complete: true`; deleted html and plot files are listed as missing and the 404 explains why; a regeneration stopped at report.md is incomplete, not mixed. The verifier's kill tests still pass unchanged. |
| O5 | `code_writers(code_dir)` resolves `code_dir`, like the production `_code_dir()`. | Mine: `code_writers(link) == code_writers(real)`; the verifier fact was retargeted (below). |
| O6 | `dry_run_ui_dir` resolves the longest existing prefix before judging it and its ancestors, as `pin_ui_dir` will after installing. | Mine: a missing path under a symlink passes, and a world-writable target is reported by its real path; the verifier fact was retargeted. |
| O7 | For an existing directory, `dry_run_ui_dir` judges the resolved directory, its ancestors and every entry below it, and reports every problem. It includes symlinks and special files, which the server would not serve. With a single problem it equals a `full_tree=True` pin's error. A file path gives "is not a directory". | Mine: three problems in one tree are all reported; it agrees with a full-tree pin; a file path is refused. The verifier fact was retargeted. |

### 11.2 Verifier tests I changed, and why

Each change is marked in the source with "RWx/Ox retarget (implementer, web-verification.md §11)".
- The 5 strict xfail markers (RW9 ×3, RW10, RW11) were removed, because the fixes make those tests pass. Their bodies are unchanged.
- `verify_web_r4_unit.py::test_e5_directory_acls_alone_only_deny_service` asserted 200 for
  `dist` with "everyone allow add_file,delete_child". The maintainer's RW9 list makes those
  rights unsafe, so the test now expects 403, removes the ACL (`chmod -N`), and expects 200
  again. The planted-file part is unchanged.
- `verify_web_r4_store.py::test_e4_fact_the_broken_chain_is_permanent_and_invisible_to_the_service`
  pinned the RW10 facts. It now asserts that the log verifies before and after a later event,
  and that the service checks the chain (`service.py` joins `store.py` among the callers). The
  "job unknown after restart" part is unchanged.
- `verify_web_r4_store.py::test_e4_docs_say_whether_in_flight_jobs_survive_shutdown` recorded the
  old SECURITY.md sentence. It now records the new one. The api.md and service.md assertions are
  unchanged, because those sentences still exist.
- `verify_web_r4_codewriters.py`: the facts for O5 (`test_x2_fact_unresolved_symlink_code_dir_in_dry_run`),
  O6 (`test_x5_fact_dry_run_reports_a_symlinked_ancestor_of_a_missing_path`) and O7
  (`test_x5_fact_dry_run_does_not_walk_an_existing_tree`) now assert the fixed behaviour. Their
  setup is unchanged.

### 11.3 Mutation checks

Applied one at a time to the implementation and restored from a copy (`cmp` clean afterwards).
Each was run against `test_server_web_r4_fixes.py` plus the matching verifier files.

| Mutation | Caught by |
|---|---|
| M1 no ACL check in `_check` | 18 tests |
| M2 writesecurity bit dropped from `DARWIN_WRITE_BITS` | 1 |
| M3 Linux mask ignored | 1 |
| M4 deny entries counted as writers | 1 |
| M5 O6: prefix not resolved | 2 |
| M6 O7: tree not walked | 3 |
| M7 O5: `code_dir` not resolved | 1 |
| M8 recovery without the "line before hashes to the head" check | 1 (fork) |
| M9 recovery without the canonical-form check | 1 |
| M10 no recovery on open | 7 |
| M11 no re-check under the lock | 1 (live writer) |
| M12 torn tail quarantined without the head check | 1 |
| M13 integrity cache never invalidated | 1 |
| M14 O4: old documents not removed before regenerating | 1 |
| M15 O4: never incomplete | 2 |
| M16 no recovery on append | 1 |

### 11.4 Results

- **Gate:** `bash scripts/check.sh` (full, `web/dist` built), run in the background and waited
  for to completion: **All checks passed, exit 0.** That covers cargo fmt, clippy and test;
  `uv sync`; ruff; web `npm ci`, typecheck, lint and unit tests (**22 files, 209 passed**);
  pytest **1575 passed, 0 xfailed** (§10.6's 1517 passed + 5 xfailed, with those 5 now
  passing, plus 53 new tests in `test_server_web_r4_fixes.py`); cargo-deny; Python licences;
  notices; pip-audit ("No known vulnerabilities found"); API types (regenerated
  `schemas/openapi.json` and `web/src/api/schema.gen.ts`); npm licences; and the web build.
- **mypy** on the five changed modules: the same error set as before the change (no new errors;
  mypy is not part of the gate).
- **e2e:** `AEROFORGE_E2E_API_PORT=47794 AEROFORGE_E2E_UI_PORT=47795 npm run e2e`. Both ports
  were checked free first; 47610/47611 were not used. Result: **26 passed, 1 failed, 1
  skipped.** The failure is `workflow.spec.ts:57`, C22 (no analyses plugin, as in every earlier
  round). The skip is B7 in `dev`, by design.
- **Real-system checks (read-only):** no ACL write grant on the real path chains
  (`/Applications`, home, the checkout, the temporary directory). `code_writers()` for this
  checkout is {uid 501, root}. Linux behaviour was checked in a throw-away `python:3.13-slim`
  container (`--rm`, offline).

### 11.5 Process hygiene

- I started:
  - Playwright's API and Vite on 47794/47795;
  - one `aeroforge-server` per run of `test_rw10_the_server_warns_at_start_up`, on a free port in
    47743–47759 checked by binding first, stopped with SIGTERM in a `finally`;
  - the gate's own suites.
- Afterwards `lsof -iTCP:47794-47795 -sTCP:LISTEN` and `pgrep -f "vite|aeroforge.server"`
  were empty.
- No sudo and no global config. Nothing was copied from other worktrees. ACLs were set only
  inside pytest's `tmp_path`, and an autouse fixture strips them so that pytest can clean up.
- `verify/*` branches were not touched. The merge of 305a87b was a fast-forward.

## 12. Verifier re-check of RW9–RW11 and O4–O7 (round 5)

- Independent verifier, not the implementer. Branch `verify/web-r5`, worktree
  `.worktrees/recheck-web5`, created from `origin/feat/web` at `876f21e`. Scope: `876f21e`
  against `305a87b`. 2026-12-10, macOS 27.2.1 arm64 (APFS). This worktree's own `.venv`
  (fresh `uv sync --locked --all-extras --all-groups`; `.venv/bin/pytest` points into this
  worktree), `node_modules` (`npm ci`) and `web/dist` (`npm run build`). Nothing copied.
- New tests: `tests/verify_web_r5_*.py`. Open defects get strict xfails naming their ID. Live
  servers and e2e use ports in 47880–47899, checked free first; 47610/47611 are never bound.
- Linux: the local `python:3.13-slim` image (offline, `--network none`, `--rm`, container
  names `af-r5-*`). It has no `setfacl`, so real POSIX ACLs are written with
  `os.setxattr("system.posix_acl_access" / "system.posix_acl_default", …)`, which the kernel
  validates and enforces; enforcement is checked by writing as the named uid.

### 12.1 Expectations (written and committed before running anything)

From reading `git diff 305a87b 876f21e`, `uitree.py`, `store.py`, `fsutil.py`,
`service.py`, `report.py`, `server/cli.py`, the web panels, SECURITY.md, api.md, service.md,
web.md, and the SDK headers (`MacOSX.sdk/usr/include/sys/acl.h`, `membership.h`):

| # | Item | Expectation |
|---|---|---|
| F1 | RW9 ctypes bindings | **PASS.** Signatures match the SDK: `acl_get_file`/`acl_get_link_np(const char *, acl_type_t) → acl_t`; `acl_get_entry(acl_t, int, acl_entry_t *)` with `ACL_FIRST_ENTRY` 0 / `ACL_NEXT_ENTRY` -1; `acl_get_tag_type(…, acl_tag_t *)` (int enum; ALLOW 1, DENY 2); `acl_get_permset_mask_np(…, acl_permset_mask_t *)` (`u_int64_t`); `acl_get_qualifier → void *` (a `guid_t`, freed with `acl_free`); `mbr_uuid_to_id(const uuid_t, id_t *, int *)` (`ID_TYPE_UID` 0, `ID_TYPE_GID` 1); `ACL_TYPE_EXTENDED` 0x100. No structs are laid out by hand. The bits in `DARWIN_WRITE_BITS` equal the header's WRITE_DATA/ADD_FILE 1<<2, DELETE 1<<4, APPEND_DATA/ADD_SUBDIRECTORY 1<<5, DELETE_CHILD 1<<6, WRITE_ATTRIBUTES 1<<8, WRITE_EXTATTRIBUTES 1<<10, WRITE_SECURITY 1<<12, CHANGE_OWNER 1<<13; the omitted bits (READ_*, EXECUTE, SYNCHRONIZE) do not modify. `acl_free` runs on every path once the ACL is obtained (`finally`), and on the qualifier. ENOENT = "no extended ACL". Expect no leak over 10^5 calls and no crash on errors. **Expected Info:** `acl_get_entry` returning -1 is treated as the end of the list without checking errno, so an error mid-iteration would end the scan silently (not reachable in practice). **Expected finding to check:** `membership.h` says "A UID will always be returned even if the UUID is not found", so the "unresolved principal" branch may be dead and an unknown UUID may come back as some temporary uid. It is safe unless that uid can equal the user, root or a code writer; I will measure it. |
| F2 | RW9 macOS attacks (real `chmod +a`) | **PASS** for: `everyone allow write`; each modifying right alone; a named other user (`nobody`); a group I am in but whose other members are not code writers (`staff`, `admin`), refused; the same group accepted only when it already writes the code (explicit `--ui-dir` with a group-writable code dir); `deny` entries ignored; inherited entries (file_inherit/directory_inherit on `dist`, then a rebuilt file) refused at start-up and 403 per request; `only_inherit` entries counted conservatively (refused, though they grant nothing on the directory itself); ACLs on ancestors refused, sticky or not; an ACL added after start-up → 403, removed → 200. Check→open race: only principals who can already change the ACL (owner, root, writesecurity holders, all already writers) can add one, so no new attacker; the documented residual stands. **Unreadable ACL:** as the owner I cannot make my own ACL unreadable (the owner keeps readsecurity), so I expect to need a fault-injected `acl_get_link_np` (real class, one call replaced) for EACCES/EIO; expect "cannot be checked" at start-up and 403/503 per request, never 200. |
| F3 | RW9 Linux (real xattrs in a container) | **PASS:** a named user or group with `w` under a mask with `w` is refused; with the mask lacking `w` it is accepted (the kernel enforces the same); owner/owning group/other entries are left to the mode. Parser matches `struct posix_acl_xattr_header {__le32 a_version}` (2) + `posix_acl_xattr_entry {__le16 e_tag; __le16 e_perm; __le32 e_id}`, tags USER 0x02, GROUP 0x08, MASK 0x10. **Expected Info:** default ACLs (`system.posix_acl_default`) are not read, so a `dist` whose default ACL grants another uid write passes at start-up and in the dry run; every file a rebuild creates then inherits that grant and gets 403 per request (fails closed, availability only). **Expected Info:** `EINVAL` from `getxattr` is treated as "no ACL" rather than "cannot be checked". NFSv4/rich ACLs are not read (out of scope; noted). |
| F4 | RW10 repair rules | **PASS for the two allowed repairs** ("head exactly one complete canonical record behind → advance", "torn tail with head matching → quarantine"), and every other state left byte-for-byte: a valid JSON line that fails the chain, two records behind, a fork, a non-canonical line, a garbage head. **Crash at every byte offset** of an append: k = 0 → ok; 0 < k < len → torn → quarantined, chain verifies; k = len → advanced. **Expected findings:** (a) `_is_record` catches only `ValueError` around `json.loads`, and calls `canonical_json` outside the `try`. A last line chained onto the head that holds `NaN`/`Infinity` (`allow_nan=False` raises) or is nested deeply enough for `RecursionError` should make `Project.open` raise, so the project cannot be opened at all instead of being reported `broken` (open never read the log before 876f21e; new). (b) A record forged by anyone who can append to `log.jsonl` and chained onto the head is accepted by "advance" (by design: the chain is an unkeyed SHA-256, so such a writer can forge a whole chain anyway; the repair is itself logged). Info. (c) Repairs follow a symlinked `log.jsonl` (`open(…, "r+b")` + `truncate`, then `append_line`), so a project folder whose `log.jsonl` points outside it can have the outside file truncated/appended when the project is merely *opened* (e.g. listed at server start). It needs a crafted project folder and a known last line of the target; expect Low/Info. (d) A FIFO at `log.jsonl` now blocks `Project.open` (and therefore server start-up via `log_problems`). Same-user/crafted folder only; Info. |
| F5 | RW10 concurrency | **PASS on POSIX:** the lock-free check only decides whether to take the `flock`; the re-check under the lock means a reader never repairs a live writer's in-flight append. Many concurrent writer and reader processes: no spurious `log_head_recovered`/`log_tail_quarantined`, final chain verifies. **Expected Info/Low:** `verify_log` (behind `log_integrity`) reads the log and then the head without the lock, so a summary taken while another thread or process appends can transiently report `broken` (and the start-up warning can fire spuriously if another process writes during start-up). **Expected Low (Windows/no-flock):** where `fcntl` is unavailable (Windows) or `flock` is ignored (some NFS), `Project.open` in one process can now *write* (repair) while another process is mid-append, which the old read-only open never did. Simulated on macOS with `fsutil.fcntl = None`. |
| F6 | RW10 > 64 KiB, quarantine collision | **PASS:** a last record > 64 KiB and a torn tail > 64 KiB are handled (the window grows until 3 newlines or the start). Quarantine names are `log.torn-<sha256(torn)[:16]>`; the same torn bytes give the same name (idempotent); `atomic_write` replaces a planted symlink rather than following it. A planted *directory* with that name makes the repair fail: `open` logs "recovery skipped" and reports, `_log` raises, so writes to that project fail (same-user only; Info). |
| F7 | RW10 surfacing | **PASS:** start-up prints `WARNING: project '…': event log integrity check failed: …` on stderr for a broken log; `/api/projects` and `/api/projects/{p}` carry `log_integrity: "broken"` and `log_problem`; the Explorer shows the `log` tag (`data-testid=log-broken-<id>`). The cache is keyed on inode/size/mtime/ctime/head, so an in-place edit is noticed. **Expected Info:** the warning prints `problem` text that can come from project files (e.g. `format_version` in a crafted `project.json`) without escaping control characters. |
| F8 | RW11 docs | **PASS** for "jobs die with the process" (SECURITY.md, api.md, service.md agree). **Expected Info:** SECURITY.md says an abandoned job's "results are not stored", but the graph engine stores each node's result as it finishes (`graph/engine.py` `store.put`), so the nodes completed before the exit are stored (and reused by a re-run). |
| F9 | O4 reports | **PASS** for the single-writer crash window: md and html are removed before anything is rewritten, so every crash point gives `complete: false` with the right `missing`, never a complete mixed set. **Expected Info:** two regenerations of the same report running at once are not serialised; their writes can interleave so that the final set is `complete: true` but mixes files from both runs (for one revision the content is the same apart from `volatile`, unless results changed in between). **Listing/path traversal:** `read_file` is confined (allow-list, regex, `resolve` + parents); `_missing_files` probes `evidence.json`-supplied plot names with `is_file()` and echoes the missing ones, so a crafted `evidence.json` (write access to the project) can probe file existence (`../../…`, absolute paths) through `missing`, and a malformed `plots` entry makes the whole listing fail. Expect Info, no traversal on the read path. |
| F10 | O5–O7 dry run | **PASS:** read-only; `code_writers` resolves `code_dir`; a missing path below a symlinked ancestor is judged by its target; an existing tree is walked and agrees with `pin_ui_dir(full_tree=True)` on a set of differential trees. **Expected Info:** unreachable code after the final `return problems` in `dry_run_ui_dir` (dead leftover). **Expected Info:** a dangling symlink as the last existing component is skipped by `exists()`, so the dry run judges its parent and can say `[]` for a location the server would then refuse (false negative; the server's own check still refuses). |
| F11 | Retargets | Six tests carry "retarget (implementer, web-verification.md §11)" (the brief says five; §11.2 lists six). Expect all legitimate: the directory-ACL test is stronger (403, then 200 after `chmod -N`); the RW10 fact asserts the opposite of the defect and is non-vacuous only if `events`/`events_after` are present (I will check); the RW11 docs fact records the new sentence; O5/O6/O7 facts assert the fixed behaviour with unchanged setup. The 5 strict-xfail removals change no test body (to be checked by AST comparison, not only by reading the diff). |
| F12 | e2e, gate | e2e as in §11.4: 26 passed, 1 failed (`workflow.spec.ts`, C22), 1 skipped (B7 `dev`). Gate: `bash scripts/check.sh` passes apart from my strict xfails. |

### 12.2 Results

New tests (commit `e58000c`):

| File | Tests | What |
|---|---|---|
| `tests/verify_web_r5_acl.py` | 32 passed, 1 skipped (opt-in) | RW9: SDK constants, a 64-bit kernel sweep, unknown UUIDs, `acl_free` accounting with fault injection, memory growth, real `chmod +a` attacks, a real unreadable ACL, an ACL toggled during requests, Linux parser on kernel-stored bytes, and an opt-in container run (`AEROFORGE_VERIFY_DOCKER=1`, passes) |
| `tests/verify_web_r5_store.py` | 27 passed, 6 xfailed (RW12 ×3, RW13, RW14, RW15) | RW10: every byte offset, forged/invalid lines, padding, >64 KiB, quarantine names, symlink/FIFO, processes with and without `flock` |
| `tests/verify_web_r5_live.py` | 1 passed, 1 opt-in (passes with `AEROFORGE_VERIFY_BROWSER=1`) | RW10 surfacing on a live server (port 47880–47899, checked free) and in Chromium |
| `tests/verify_web_r5_reports.py` | 19 passed, 1 xfailed (RW16) | RW11 docs, O4 crash points, concurrent regeneration, report path confinement |
| `tests/verify_web_r5_dryrun.py` | 83 passed | O5–O7: 80 random trees, dry run vs `pin_ui_dir(full_tree=True)`; symlinks |

All 7 strict xfails were run with `--runxfail`: each fails on its stated assertion
(`ValueError: canonical JSON cannot contain NaN or infinity` ×2, `RecursionError`, the padded log
gaining `log.head`, the outside file truncated plus a JSON line appended, `log_head_recovered`
written by the reader, and the SECURITY.md sentence).

**macOS facts (real ACLs, macOS 27.2.1, APFS):**
- **Kernel sweep.** The kernel accepts exactly bits 1–13 and 20. A grant to `everyone` makes
  `everyone` a writer if and only if the bit is in {2, 4, 5, 6, 8, 10, 12, 13}, which is
  `DARWIN_WRITE_BITS`. The constants equal the SDK's `sys/acl.h` and `membership.h`, parsed in
  the test.
- **Unknown UUID.** `mbr_uuid_to_id` returns `ENOENT` and leaves its out-parameters untouched,
  despite the header's "a UID will always be returned". Because `uitree` zero-initialises them,
  ignoring the return code would read the principal as uid 0 (root). It does check the code, and
  the entry is refused as "an unresolved principal" (mutation M2 is caught).
- **Synthesised principals.** Synthesised root and my uid are accepted, and uid 4242 is refused.
- **Allocation accounting.** `acl_free` is called once per ACL and once per qualifier on every
  path, including injected failures of `acl_get_tag_type`, `acl_get_permset_mask_np`,
  `acl_get_qualifier` and `mbr_uuid_to_id`.
- **Memory.** 10 000 reads of a 3-entry ACL: RSS growth stays under the 8 MiB bound (dropping
  `acl_free` breaks it: M1).
- **Groups I belong to.** `staff` (gid 20) and `admin` (gid 80) are refused. Each is accepted
  only once the code directory is made group-writable by that group, which puts the group in
  `code_writers`.
- **Named users and `everyone`.** `user:nobody` is refused; my user and root are accepted. On
  the default checkout, `everyone allow writeattr` on `index.html` is refused at start-up, and
  `everyone allow chown` added after start-up gives 403.
- **Deny and read-only entries.** These are ignored. An `allow` placed after a `deny` still
  counts, which is conservative.
- **Inheritance.** An `only_inherit` entry on the tree is counted, although it grants nothing on
  the directory itself (conservative). A file that inherits `allow write` in a rebuild gets 403.
- **Ancestors.** `add_file`, `add_subdirectory`, `delete_child` and `delete` for `staff` on an
  ancestor are refused, with or without the sticky bit.
- **A real unreadable ACL.** `everyone deny readsecurity` also denies the owner. On this macOS
  it makes `lstat`/`stat` fail with EACCES too, not only `acl_get_link_np`. Start-up says
  "cannot be checked". Per request, Starlette's own `stat` answers **401** before
  `PinnedUiDir.check` runs (EACCES injected into the ACL read alone gives 503). It is never
  served. In `code_writers` the component is skipped, which narrows the set.
- **Race.** With `everyone allow write` toggled during 300 requests, the answers are only 200
  and 403, never a 500.

**Linux facts (real kernel ACLs, `python:3.13-slim`, overlayfs; container tmpfs has no ACL
support, EOPNOTSUPP → treated as no ACL):**
- **Named user or group with `w`.** The kernel let uid 2000 / gid 3000 write, and full-tree
  start-up refused the file. The mask shows in the group bits, so the refusal comes from the
  mode check.
- **Named user `rw` under mask `r--`.** The kernel refused the write, and start-up accepted the
  file.
- **"Hide" case.** The owning group is a code writer (mode 0664 shows only that group) and a
  named uid 2000 has `rw`. The kernel let uid 2000 write. The mode writers are
  {uid 1000, gid 3000}, so the mode check alone would accept the file. The ACL parse refuses it:
  "has an access control list that lets uid 2000 write it", at start-up and with 403 per request.
  **This is the case RW9's Linux half exists for, and it works.**
- **Ancestors.** A named grant on an ancestor is refused, and on a sticky ancestor too (by the
  ACL check, since there is no sticky exemption).
- **Default ACL on the tree.** It passes start-up and the dry run (`[]`). A file the rebuild
  creates inherits `user:2000:rwx` (mask `rw-`), the kernel lets uid 2000 write it, and the
  server answers **403** (O9).
- **ACL added after start-up.** It gives 403. After `removexattr` the mode stays 0664 (the mask
  remains in the group bits), so the answer stays 403 until `chmod 644`; then it is served.
- **Parser.** It agrees with the kernel's stored bytes. Five blobs are captured in the unit test.

**RW10 facts:**
- **Crash at every byte offset** of an append, for a small record (every k) and a record over
  64 KiB (k around 0, 64 KiB and the end): k = 0 is untouched; 0 < k < len quarantines exactly
  the written bytes; k = len advances. The original records are intact and the chain verifies,
  also after a later event.
- **A stop inside the repair's own event append** is quarantined at the next open.
- **Never advanced over**, left byte-for-byte and reported:
  - a valid JSON line with a wrong `prev`;
  - duplicate keys, spaces or trailing whitespace;
  - a numeric `ts` or `event`;
  - an array;
  - a lone surrogate;
  - a 5000-digit integer;
  - a BOM;
  - `\r`.
- **RW12, RW13 and RW14**: see §12.4.
- **Concurrency:**
  - **Processes with `flock`.** 4 writer processes × 60 events and 4 reader processes (45 263
    opens): no spurious repair, all 240 events present, and the final chain verifies. The
    readers saw `log_integrity` "broken" transiently in **131 of 45 263** checks (0.29 %; O10).
  - **A reader during an append.** A reader process opening the project while another process
    is between its append and its head update waits (with `flock`). Without a cross-process lock
    it writes a spurious repair (RW15).
- **Large records.** A previous record of 300 KB and a torn tail of 200 KB are handled.
- **Quarantine names.** The same torn bytes twice give one file. A planted symlink at the
  quarantine name is replaced, not followed (the target is unchanged). A planted *directory*
  there makes `open` log "recovery skipped", and every later append raises (O12).
- **Surfacing (live server).** At start-up stderr has `WARNING: project 'tampered': event log
  integrity check failed: log.jsonl line 2: broken hash chain`. There is no warning for the
  healthy project, nor for the crashed one, whose stale head is repaired at start-up
  (`report_generated`, `log_head_recovered`). `/api/projects` and `/api/projects/tampered` carry
  `log_integrity: "broken"` and `log_problem`. The crafted project is listed with `error`, and
  its warning line reaches the terminal with raw `ESC ]0;…BEL` and `ESC [2J` (O15). In Chromium
  the Explorer shows the `log` tag (`data-testid=log-broken-tampered`), titled with the problem,
  only on that project.

**RW11 and O4:**
- **RW11.** The three documents agree that jobs die with the process. A toy-graph run killed
  after its first node finished leaves that node's result in the `ResultStore`, so SECURITY.md's
  "its results are not stored" is not accurate (RW16, Info).
- **O4, single writer.** A regeneration stopped at each step (unlink html, unlink md, evidence,
  md, html) is never listed as a complete mixed set. When stopped, it is either the old complete
  set or `complete: false` with `missing` ⊆ {report.md, report.html}, and those files answer 404
  "incomplete". There are no plots without an analyses plugin (C22), so the plot step was not
  exercised.
- **O4, two concurrent regenerations.** A is paused before `report.md` while B regenerates; then
  A finishes. The report is listed `complete: true` with evidence from B and md/html from A
  (O13).
- **Listing.** `missing` echoes evidence-supplied paths tested with `is_file()` (an outside file
  and `/etc/hosts` are not listed, a non-existent path is), and a non-dict `plots` entry makes
  the listing raise `TypeError` (O14).
- **Reading.** `read_file` stayed confined for `../`, absolute paths, encoded and doubled
  slashes, `x.svg/../..`, and a symlinked plot; `../<id>` is refused by `validate_id`.

**O5–O7:**
- **Differential check.** On 80 random trees (21 accepted; 59 refused, for mode 56, special
  files 17, ACLs 13 and symlinks 14 problems), the dry run is `[]` exactly when the full-tree pin
  accepts. Its first problem starts with the pin's error, and nothing on disk changes.
- **Symlinks.** A missing path under a symlinked ancestor is judged by the real path, and a
  symlinked `code_dir` equals the real one.
- **Dangling symlink.** A dangling symlink at the install location gives `[]`, while the pin
  after installing through it refuses the world-writable target's parent (O16).
- **Dead code.** `dry_run_ui_dir` has dead statements after its final `return` (O8).

**Mutation checks.** Each mutation was applied alone to the implementation and reverted with
`git checkout`; afterwards `git diff --quiet -- python` was clean. All 14 were caught:

| Mutation | Caught by |
|---|---|
| M1 `acl_free(acl)` dropped | 6 (accounting, memory) |
| M2 `mbr_uuid_to_id` return code ignored | 2 (unknown UUID → root) |
| M3 writeattr bit dropped | 3 (SDK, sweep, default checkout) |
| M4 deny entries counted | 1 |
| M5 Linux mask ignored | 1 (kernel blobs) |
| M6 no ACL check in `_check` | 14 (incl. the retargeted r4 directory-ACL test) |
| M7 unreadable ACL treated as none | 5 |
| M8 `_is_record` without the canonical check | 6 |
| M9 no recovery on open | 19 (incl. the retargeted r4 RW10 fact and the live test) |
| M10 open repairs without taking the lock | 2 (concurrency) |
| M11 O4 old documents not removed | 2 |
| M12 O5 `code_dir` not resolved | 1 (r4 retarget; on macOS symlinks are 0755, so mine cannot see it) |
| M13 O6 prefix not resolved | 2 |
| M14 O7 tree not walked | 46 |

**e2e:** `AEROFORGE_E2E_API_PORT=47890 AEROFORGE_E2E_UI_PORT=47891 npm run e2e`, both ports
checked free first: **26 passed, 1 failed, 1 skipped** (1.7 min). The failure is
`workflow.spec.ts:37`, C22 (no analyses plugin), as in every round. The skip is B7 in `dev`, by
design.

### 12.3 Pass/fail against the expectations

| # | Verdict | Evidence / deviation from §12.1 |
|---|---|---|
| F1 bindings | **PASS** | Signatures, constants and bits equal the SDK. `acl_free` is called on every path. No memory growth. *Deviation:* the "unresolved principal" branch is live on this macOS (ENOENT), not dead as the header suggested. Info stands: `acl_get_entry` -1 ends the scan without checking errno (by reading; not reachable). |
| F2 macOS attacks | **PASS** | All attacks refused, or accepted only for code writers. *Deviation:* a real unreadable ACL exists (`deny readsecurity`); it also breaks `stat`, so the per-request answer is 401 from Starlette, not 503 (fail closed either way, O17). |
| F3 Linux | **PASS**; O9 Info as expected | The "hide" case is the decisive one and is refused. Default ACLs are not read (O9). `EINVAL` → "no ACL" (read, not exercised; O18). |
| F4 repair rules | **PASS for the two repairs; 3 new defects** | Every byte offset is correct. (a) confirmed → **RW12**. (b) by design, Info. (c) confirmed → **RW14**. (d) FIFO confirmed → O11. *Not expected:* **RW13** (blank padding). |
| F5 concurrency | **PASS with `flock`**; **RW15** without; O10 Info | 0.29 % transient "broken" in the summaries. |
| F6 sizes, quarantine | **PASS**; O12 Info | |
| F7 surfacing | **PASS**; O15 Info | Live and in a browser. |
| F8 RW11 docs | **PASS**; **RW16** Info | |
| F9 O4 | **PASS** single-writer; O13, O14 Info | |
| F10 O5–O7 | **PASS**; O8, O16 Info | |
| F11 retargets | **All legitimate** | §12.5. |
| F12 e2e / gate | e2e **PASS** (26/1/1); gate §12.6 | |

### 12.4 Defects (this round)

No Critical, High or Medium defect is open in #28 at 876f21e. RW9, RW10 (the crash states) and
RW11 are fixed. RW12 to RW15 arise because `Project.open` now reads and writes the log: they are
new in 876f21e, and they are hardening gaps in the repair rather than regressions of the fix.

| ID | Sev. | Location | Defect | Test (strict xfail) |
|---|---|---|---|---|
| RW12 | **Low** | `project/store.py` `_is_record` (and `verify_log`) | `json.loads` is guarded only for `ValueError`, and `canonical_json(rec)` (`allow_nan=False`) runs outside the `try`. A last line chained onto the head that holds `NaN`/`Infinity`, or is nested deeply enough for `RecursionError`, makes `Project.open` raise. The project then cannot be opened at all: it is listed with `error`, every route fails, and the start-up warning shows the exception. It should instead be reported `log_integrity: broken`. It needs write access to the project folder, or a crafted folder. **Fix:** catch `(ValueError, RecursionError)` around both, treat any failure as "not a record", and catch `RecursionError` in `verify_log` too. | `verify_web_r5_store.py::test_f4_rw12_a_malformed_last_line_is_reported_not_fatal` [NaN, Infinity, deeply-nested] |
| RW13 | **Low** | `store.py` `_log_tail`/`_log_repair` | Blank lines in the 64 KiB window are dropped, and `before` defaults to zeros when only one non-blank line remains. With the head missing, a log padded with ≥ 64 KiB of blank lines and a first-record-shaped last line is "advanced over": `log.head` is written and an event appended. The state is not "exactly one record behind", so the rule "anything else is reported, never altered" is broken. The log stays reported. **Fix:** keep growing the window until 2 *non-blank* complete lines or the start of the file. | `::test_f4_rw13_a_padded_log_with_a_missing_head_is_not_altered` |
| RW14 | **Low** | `store.py` `_recover_log` (`open(…, "r+b")` + `truncate`; `append_line`) | The repair follows a symlinked `log.jsonl`. If a crafted project folder's `log.jsonl` points to a user file and `log.head` holds the SHA-256 of that file's last complete line (the file not ending in a newline), then merely *listing* projects, as `aeroforge-server` does at start-up, truncates that file and appends a JSON event to it. The cut bytes are copied into the project. Before 876f21e, opening never wrote. Explicit event appends already followed the symlink (pre-existing). **Fix:** open the log with `O_NOFOLLOW` and refuse anything but a regular file in both the repair and `append_line` (report it as broken). | `::test_f4_rw14_opening_a_project_never_writes_outside_it` |
| RW15 | **Low** (Windows; NFS) | `store.py` `_recover_log_if_needed`; `fsutil.ProjectLock` | Without a cross-process lock (`fcntl` is None on Windows; `flock` is ignored on some NFS), a process that only opens or lists a project while another process is between its append and its head update "recovers" the live record. It writes a spurious `log_head_recovered`, and the writer's head update then lands behind it, so the log reads broken until the next open. A torn read could quarantine part of a live record. Before 876f21e a read-only open never wrote, so this is new exposure for the desktop server plus CLI/MCP processes on Windows. Simulated on macOS with `fsutil.fcntl = None`. **Fix:** on platforms without `fcntl`, do not repair on open (report only), or add a Windows lock (`msvcrt.locking`/`LockFileEx`). | `::test_f5_rw15_without_flock_a_reader_process_never_repairs_a_live_append` |
| RW16 | Info (docs) | `SECURITY.md` | "an in-flight job is abandoned, its results are not stored": the engine stores each node's result as it finishes, so the finished part of an abandoned run is stored and reused. **Fix:** "results of nodes that had not finished are not stored". | `verify_web_r5_reports.py::test_f8_rw16_security_md_says_what_an_abandoned_job_leaves` |

Observations (recorded facts, no xfail):
- **By design (F4 b):** a canonical record chained onto the head is advanced over (the chain is
  an unkeyed SHA-256; the repair is logged).
- **O8:** dead code after `return problems` in `dry_run_ui_dir` (`uitree.py`, end of the
  function).
- **O9:** Linux default ACLs are not read. Start-up and the dry run pass, and the rebuilt files
  get 403 (fails closed; availability only).
- **O10:** `log_integrity` runs `verify_log` without the lock, so it is transiently "broken"
  during appends (0.29 % of checks under load). A start-up warning can fire spuriously if
  another process writes during start-up.
- **O11:** a FIFO at `log.jsonl` blocks `Project.open`, the listing and start-up (crafted folder
  or same user).
- **O12:** a directory at the quarantine name blocks every later write to that project.
- **O13:** concurrent regenerations of one report are not serialised and can end `complete:
  true` but mixed. For one revision only the volatile part differs, unless results changed in
  between.
- **O14:** `missing` probes evidence-supplied paths (an existence oracle for whoever can write
  `evidence.json`), and a malformed `plots` entry breaks the whole listing (as a missing key did
  before).
- **O15:** the start-up warning prints problem text from project files without escaping control
  characters (terminal escape injection from a crafted `project.json`).
- **O16:** `dry_run_ui_dir` skips a dangling symlink at the install path (a false negative; the
  server still refuses).
- **O17:** with `deny readsecurity`, `stat` fails and Starlette answers 401 rather than the
  documented 503. It is never served.
- **O18:** Linux `getxattr` `EINVAL` is treated as "no ACL". `acl_get_entry` errors end the scan
  silently (both found by reading).

### 12.5 Review of the §11.2 test changes (`git diff 305a87b 876f21e -- tests/`)

Only `verify_web_r4_{unit,store,codewriters}.py` changed, plus the new
`test_server_web_r4_fixes.py`. An AST comparison of every function between the two commits
shows the following.

| Change | Verdict |
|---|---|
| 5 strict-xfail markers removed (RW9 ×3, RW10, RW11) | **Legitimate:** the bodies are AST-identical and only the decorator changed. They pass. |
| `test_e5_directory_acls_alone_only_deny_service`: 200 → 403, then `chmod -N` → 200 | **Legitimate and stronger** (mutation M6 → fails). |
| `test_e4_fact_the_broken_chain_is_permanent_and_invisible_to_the_service` | **Legitimate, not vacuous:** the child sets either `events` or `log_error` (and either `events_after` or `log_error_after`), or exits non-zero, which fails `_reopen`. So "no `log_error`" means the log verified. Mutation M9 → fails. The name and docstring are now stale (cosmetic). |
| `test_e4_docs_say_whether_in_flight_jobs_survive_shutdown` | **Legitimate:** it records the new sentence; the api.md and service.md assertions are unchanged. The docstring is stale (cosmetic). |
| O5, O6, O7 facts (`verify_web_r4_codewriters.py`) | **Legitimate:** the setup is unchanged and they assert the fixed behaviour. Each is caught by its mutation (M12, M13, M14). |

The brief counted five retargets; there are **six** marked "retarget (implementer,
web-verification.md §11)", and §11.2 lists all six.

### 12.6 Gate

I ran `bash scripts/check.sh` (full) with `web/dist` built, at `e58000c` (876f21e plus my
tests; only this report changed afterwards). It ran in the background and I waited for it to
finish: **All checks passed, exit 0.**

It covered:
- cargo fmt, clippy and test;
- `uv sync` and ruff;
- web `npm ci`, typecheck, lint and unit tests (**22 files, 209 passed**);
- pytest: **1737 passed, 2 skipped, 7 xfailed** in 206.74 s. That is §11.4's 1575, plus my 162
  passing tests. The 2 skips are my opt-in container and browser tests, both run and passed
  separately (§12.2). The 7 xfails are my strict xfails: RW12 ×3, RW13, RW14, RW15 and RW16;
- cargo-deny, Python licences, notices and pip-audit ("No known vulnerabilities found");
- API types, npm licences and the web build.

### 12.7 Merge recommendation

**Merge #31, then #28 back to back, right after #18, with 876f21e included in #28.**
- No Critical, High or Medium defect is open.
- **RW9 is fixed and verified** on real ACLs on both platforms:
  - macOS: a kernel bit sweep, named and unknown principals, groups, inheritance, ancestors, an
    unreadable ACL and a race;
  - Linux: real kernel xattrs, including the "named user hidden behind a trusted group" case
    that the mode bits cannot see.
- **RW10's two crash states are repaired correctly at every byte offset** and surfaced at
  start-up, in the API and in the UI.
- **RW11 is fixed**, and O4–O7 are fixed: the dry run agrees with the full-tree pin on 80 random
  trees.
- **RW12 to RW15 (Low) need no merge block.** They come from the new "open repairs the log"
  behaviour and need a crafted or same-user project folder, or a second process on Windows.
  Fix them in a follow-up before projects are shared between users, or before the Windows
  desktop app runs alongside CLI/MCP processes. RW14 (`O_NOFOLLOW`, regular files only) and
  RW12 (catch the decode errors) are small, and could land with #28 if convenient.
- RW16 is a one-line documentation fix.
- The order constraint from §6.6 stands: #31 without #28 leaves the IDE unable to sign in.

### 12.8 Process hygiene

- **What I started:**
  - `aeroforge-server` subprocesses on 47880–47899 (my live tests; checked free by binding;
    stopped with SIGTERM in a `finally`);
  - Playwright's API and Vite for e2e on 47890/47891 (checked free with `lsof` first);
  - the gate's own suites;
  - throw-away `python:3.13-slim` containers (`--rm --network none`, names `af-r5-*`).
- **Afterwards:**
  - `lsof -iTCP:47880-47899 -sTCP:LISTEN` was empty;
  - no `vite` process was left;
  - `docker ps -a` shows no `af-r5-*` container.
  - One `aeroforge.server` on 47610 belongs to another session; I did not touch it. 47610 and
    47611 were never bound by me.
- **Environment:**
  - a fresh `uv sync --locked --all-extras --all-groups`, `npm ci` and `npm run build` in this
    worktree; nothing was copied;
  - no sudo, no global configuration, and no other container or image touched;
  - ACLs were set only inside pytest's `tmp_path` and my scratch directory, and stripped
    afterwards (an autouse fixture, and `chmod -R -N` for scratch).
- **Implementation unchanged.** Mutations were applied one at a time and reverted with
  `git checkout`; `git diff --quiet -- python` was clean afterwards.
- **What changed:** this report, five new `tests/verify_web_r5_*.py` files and the container
  script `tests/verify_web_r5_linux_acl.txt`. The local-only state files were
  not modified.

## 13. Implementer resolution of RW12–RW16 and the §12.4 observations

Base: `origin/verify/web-r5` at 31866c0, merged into `feat/web` (fast-forward from 876f21e).
My regression tests are in `tests/test_server_web_r6_fixes.py` (41 tests). Local-only project
state files were not edited on this branch; relevant design rationale is recorded in this section
and in the PR description.

### 13.1 Defect → fix → test

| ID | Fix | Tests |
|---|---|---|
| RW12 (Low) | `_is_record` wraps both `json.loads` and `canonical_json` and treats `ValueError`, `RecursionError` and `TypeError` as "not a record". `json.loads` gets a `parse_constant` that refuses `NaN`, `Infinity` and `-Infinity`. `verify_log` catches `RecursionError` too and refuses those constants on any line ("line N: not a JSON record"). The project opens and is reported `broken`. | The verifier xfail (×3) passes. Mine: 6 odd values (NaN, ±Infinity, 50 000-deep nesting, `1e400`, a lone surrogate) are left untouched and reported; the constants are refused anywhere in the log; the service lists the project as broken, not as an error, and keeps serving it. |
| RW13 (Low) | `_log_tail` keeps blank lines, so the last two lines it returns are exactly adjacent. It also says whether they are the whole file. The head is advanced only if the last line is a record chained onto the head **and** directly follows a non-blank line that hashes to the head, or the file holds exactly one line and there is no head. A blank last line, or a blank line before it, means "not provably one behind": nothing is repaired, including a torn tail after a blank line. | The verifier xfail passes. Mine: a blank line before a stale record; a missing head with a blank line before the only record; a trailing blank line plus torn bytes; the two genuine states are still repaired. |
| RW14 (Low) | New `fsutil.open_regular`: `O_NOFOLLOW \| O_NONBLOCK \| O_BINARY`, then `fstat`, and anything but a regular file is refused. Everything the log code touches goes through it: the tail read, the head read, the truncate (`ftruncate` on the same descriptor), `verify_log`, `events` and `append_line`. The quarantine file and `log.head` are written by `atomic_write` (rename, so a planted symlink is replaced, not followed). A symlinked, FIFO or directory `log.jsonl`/`log.head` is reported ("is not a regular file"); appends to it raise. | The verifier xfail passes. Mine: `log.jsonl` symlinked to a file, to a directory and dangling, with the target unchanged and appends refused; a symlinked head; a FIFO at either name returns at once; `append_line` refuses a symlink. |
| RW15 (Low) | **Choice:** a real Windows lock, plus degrade where there is none. `ProjectLock` now uses `msvcrt.locking` on byte 0 of `.lock` on Windows, polling with `LK_NBLCK` and backoff (`LK_LOCK` gives up after 10 s). The OS releases it when the process dies, so a crash leaves no stale lock. An O_EXCL lock file was rejected: a crash leaves it behind, and telling a stale lock from a live one needs PIDs, which are unreliable across hosts. `LockFileEx` through ctypes would work equally well, but `msvcrt` is in the standard library. `ProjectLock.cross_process` is true with `flock` or `msvcrt`. When it is false, neither `open` nor an append repairs anything (report only). So a process that only opens or lists a project never writes while another may be appending, and an appending process does not "recover" another's live record. **Interpretation:** with a cross-process lock, `open` still repairs, because RW10 requires it; the brief's "a process that only opens or lists a project must never write" is applied where no such lock exists. **Residual:** NFS that silently ignores `flock` cannot be detected (documented in `fsutil`). The Windows branch was run here against a stand-in `msvcrt` built on `lockf` (it seeks to byte 0, waits across processes, and releases), not on real Windows. | The verifier xfail passes. Mine: without a lock, `open` and `log_event` never repair and the log stays reported; the Windows branch excludes a second process and still lets `open` repair; `cross_process` follows the platform. |
| RW16 (docs) | SECURITY.md: the finished nodes of an abandoned job have their results stored and reused by a re-run; unfinished nodes do not. api.md says the same. | The verifier xfail passes. |

### 13.2 §12.4 observations

| Obs. | Status | Fix | Tests |
|---|---|---|---|
| O15 control characters | **fixed** (required) | New `aeroforge.textsafe.printable`: escapes C0, DEL, C1 and the Unicode bidi controls (`\xNN`/`\uNNNN`); it keeps tabs, and newlines only for multi-line terminal output. It is used for: the server's start-up warning (project id and problem); the refused-UI message and the `--ui-dir` error (paths from the UI tree); every store warning (project paths and errors); and every line the `aeroforge` CLI prints (`_say`; JSON output is already escaped by `json.dumps`). uvicorn's access log percent-quotes request paths, so it needed no change. | Mine: `printable` unit test; `aeroforge list` with an ESC/BEL project name; a store warning for a project directory named with ESC; a live server whose crafted `project.json` puts OSC/CSI sequences into the warning. |
| O13 concurrent regeneration | **fixed** (required) | The report is built in `reports/.build-<id>-<random>` and swapped in under the project lock: the old directory is renamed to `.old-<id>-*`, the new one into place, and the old one removed. Dot directories are never listed or served (`validate_id` refuses them as ids). A crash while building leaves only the hidden directory, so the previous version stays listed. A crash between the two renames leaves the report unlisted, with its files in `.old-*`, until the next generation clears it. `rename(2)` cannot replace a non-empty directory, so the one-rename swap (`renameat2(RENAME_EXCHANGE)`/`renamex_np`) would be platform-specific; not done. | The verifier's concurrent fact (retargeted) shows the last swap winning entirely. Mine: a stop between the renames (report hidden, old version kept, cleared next time); hidden directories never listed or served; the r4 O4 test now keeps the previous report. |
| O9 Linux default ACLs | **fixed** (required) | `linux_default_acl_writers`: who a later-created file would let write. That is the new file's group (the directory's gid if setgid, else the creator's egid) if the group class allows write (the mask, or the owning-group entry without one), everyone if "other" does, and named users and groups after the mask. A default ACL replaces the umask, so these entries alone decide. `_check` applies it to every directory judged with the tree rule (no sticky exemption: the served tree, and the checkout's `web/` and root), at start-up, in the dry run and per request. Ancestors are not judged by it: entries created there are not served. **Real Linux kernel, `python:3.13-slim` (`--rm --network none`):** the verifier's `dflt` tree is now refused at start-up and in the dry run ("would let gid 1000, uid 2000 write files created in it"). A file created there got 0664, and the kernel let uid 2000 write it, so the prediction matches. A benign default ACL (group, other and named entries `r-x`) passes, and its new file got 0644. A default mask with `w` is refused. | The verifier's default-ACL fact and container assertions (retargeted). The opt-in container test was run and passes (`AEROFORGE_VERIFY_DOCKER=1`). Mine: the parser on 6 synthetic ACLs; a tree directory refused at start-up, in the dry run and per request, while an ancestor is not; setgid gives the directory's group. |
| O8 dead code | fixed | The leftover statements after `return problems` were removed. | The verifier fact (retargeted). |
| O10 transient "broken" | fixed | `log_integrity` re-checks a failure under the project lock (re-entrant), so an append in progress is waited for. If the lock cannot be taken (read-only), the lock-free answer stands. | The verifier fact (retargeted: the reader waits, then says ok). Mine: a real break is still reported after the re-check. |
| O11 FIFO log | fixed | `O_NONBLOCK` plus the regular-file check (RW14). | The verifier fact (retargeted). Mine: a FIFO at either name. |
| O12 directory at the quarantine name | fixed | The next free name `log.torn-<sha>-<n>` is used; a regular file or symlink at the name is still replaced. | The verifier fact (retargeted: writes continue). Mine: two planted directories are skipped. |
| O14 `missing` probes | fixed | Only plot names the read path would serve (`plots/<name>.svg`) are probed; other entries are ignored, so a malformed entry no longer breaks the listing. | The verifier fact (retargeted). |
| O16 dangling symlink in the dry run | fixed | `os.path.realpath` (non-strict) first, so a dangling link is followed to where installing through it would write. | The verifier fact (retargeted). |
| O17 401 for an unreadable entry | fixed | A `PermissionError` from Starlette's own lookup is answered 503 ("cannot be checked"), as documented. | The verifier's real `deny readsecurity` test (retargeted 401 → 503). |
| O18 `EINVAL` = no ACL | fixed | Only ENODATA (61) and EOPNOTSUPP (95) mean "no ACL"; every other `getxattr` error refuses the entry. These are Linux numbers, because the branch is Linux-only (macOS has different values). | Mine: EINVAL, EIO and EACCES fail closed; 61 and 95 mean no ACL. |
| O18 `acl_get_entry` errors | **left** | On macOS `acl_get_entry` returns -1 with `EINVAL` at the end of the list as well as on an error, so the two cannot be told apart. The verifier found it unreachable in practice. | — |
| F4 (b) forged canonical record | **left (by design)** | The chain is an unkeyed SHA-256: anyone who can append can rewrite it whole. The repair is recorded as an event. | — |

**Also changed:** `open_regular` opens with `O_BINARY`, so on Windows `append_line` no longer
writes through a text-mode descriptor (which would turn `\n` into `\r\n` and break the hashes;
pre-existing, found while reading).

### 13.3 Verifier tests I changed, and why

Every change is marked in the source with "… retarget (implementer, web-verification.md §13)".
- **5 strict-xfail markers removed** (RW12, which is parametrised ×3, RW13, RW14, RW15 and
  RW16): their bodies are unchanged and they pass.
- **Facts that pinned a fixed observation now assert the fixed behaviour.** The setup is
  unchanged.
  - `verify_web_r5_store.py`:
    - RW12 service fact: listed as broken, not as an error;
    - RW13 fact: the head is not written;
    - O12: writes continue;
    - O11: open returns;
    - O10: the reader waits, then says ok.
  - `verify_web_r5_reports.py`:
    - O13: the last swap wins whole;
    - O14: no probe outside `plots/<name>.svg`, and no `TypeError`.
  - `verify_web_r5_dryrun.py`: O16 and O8.
  - `verify_web_r5_acl.py`:
    - O17: 401 → 503;
    - O9: the default ACL is read, and the opt-in container assertions now expect refusals.
- **`verify_web_r5_linux_acl.txt`** (the container script): `check_req` now runs the
  "rebuild" setup even when start-up refuses the tree. Otherwise the later facts about the
  rebuilt file have nothing to inspect.
- **`verify_web_r4_store.py`** (O13): a first generation killed mid-write is not listed at all.
  Before, it was listed and incomplete.
- **`verify_web_r3_live.py`** (F11, O17): the unreadable `lockdir` case now expects 503, not
  401. The headers check on every status is unchanged.
- **`verify_web_r5_live.py`** (F7, O15): the crafted project's warning now carries the escaped
  `\x1b]0;owned\x07` text, and the start-up stderr holds no raw ESC or BEL.

### 13.4 Mutation checks

Each mutation was applied alone and the file restored afterwards
(`scratchpad/mut6.py`, which restores in a `finally`). All 21 were caught:

| Mutation | Caught by |
|---|---|
| M1 `RecursionError` not caught in `_is_record` | 3 |
| M2 `verify_log` accepts `NaN` | 4 |
| M3 blank lines ignored by the repair | 2 |
| M4 no `O_NOFOLLOW` | 5 |
| M5 no regular-file check | 3 |
| M6 `open` repairs without a cross-process lock | 2 |
| M7 append repairs without a cross-process lock | 1 |
| M8 no locked re-check in `log_integrity` | 1 |
| M9 fixed quarantine name | 2 |
| M10 hidden report directories listed | 2 |
| M11 report written in place (no swap) | 19 |
| M12 plot names not filtered | 1 |
| M13 default ACL not checked | 1 |
| M14 mask ignored for the group class | 1 |
| M15 CLI output not escaped | 1 |
| M16 start-up warning not escaped | 1 |
| M17 dry run without `realpath` | 1 |
| M18 `PermissionError` not mapped to 503 | 1 |
| M19 `EINVAL` treated as no ACL | 1 |
| M20 Windows lock not at byte 0 | 2 |
| M21 dead code restored | 1 |

### 13.5 UI layout defects (maintainer addition)

| ID | Defect | Fix | Test |
|---|---|---|---|
| L1 | Parameters panel: each value field and its unit select sat a row above their label. The `dd` wrapped in the narrow inspector (the 130 px input on one line, the unit select on the next), so the row grew to about 50 px. The `dt` was centred in that taller row, a line below the field. | `dl.props.params` grid: `grid-template-columns: fit-content(50%) minmax(0, 1fr)` and `align-items: start`. The label is a `span` cut with an ellipsis (full path in the `dt` title). The input and the unit picker sit in a `.field-row` that never wraps. The input shrinks (`flex: 0 1 130px`, min 56 px). The unit select keeps its natural width (`flex: none`), so its text (`rad`) is never clipped. The inline grid and width styles were removed from `Parameters.tsx`. | `web/e2e/layout.spec.ts` L1, on `main_wing`, `htail` and `fuselage`. For every `param-*` input, the input's box overlaps its label's box vertically, and their centres are within a third of a row. The unit select is on the same row, is not narrower than its natural width, and is not cut off by any clipping ancestor. All labels start at one x. |
| L2 | Console: the 80 px source column wrapped `demo-aircraft-test-fixture` onto five lines. | `.k` is a fixed `18ch` column with `nowrap` and an ellipsis, and carries a `title` with the full source. The message (`.m`) takes the rest of the line. | L2 in the same spec. A project named with more than 20 characters is created. Every source's text lays out as one line box (counted with a DOM `Range`, because a long message wraps and the flex row stretches the source cell with it), and its `title` equals its text. Timestamps share one x, and sources share one x. Each message starts on its source's row. |

Both tests run in the `dev` and `served` Playwright projects. The `served` project's `testMatch`
now also takes `layout.spec.ts`; the two projects share one service home, so each run names its
projects after the Playwright project. Mutation checks: the original CSS fails L1 (the centre
check) and L2 (the source laid out on 7 lines). Removing the select's `flex: none` fails L1 (the
unit select is squeezed). Screenshots taken after the fix confirm aligned rows, an unclipped
`rad` and one-line sources.

### 13.6 Results

- **Gate:** `bash scripts/check.sh` with `web/dist` built: exit 0. pytest: 1785 passed and 2
  skipped (the opt-in Docker and browser checks), with 0 xfailed. cargo: 92 passed and 8
  ignored. Web unit tests: 209 passed. Typecheck and lint are clean.
- **Opt-in container check:** `AEROFORGE_VERIFY_DOCKER=1` (`python:3.13-slim`,
  `--rm --network none`) passes (§13.2, O9).
- **e2e** on 47794/47795: 30 passed, 1 failed and 1 skipped.
  - The failure is `workflow.spec.ts` (C22), which is pre-existing: no analyses plugin.
  - The skip is B7 in the `dev` project.
  - The 4 new runs (L1 and L2, `dev` and `served`) pass.
- **Not run here:** real Windows (the `msvcrt` lock branch ran only against a stand-in) and NFS.

## 14. Verifier re-check of RW12–RW16, the §12.4 observations, L1/L2 and the merge (round 6)

- Independent verifier, not the implementer. Branch `verify/web-r6`, worktree
  `.worktrees/recheck-web6`, at `feat/web` `66559df` (fix round 6 `741ed2a` plus the
  maintainer's merge of `main` `93f4696`). 2026-12-10, macOS 27.2.1 arm64 (APFS). This
  worktree's own `.venv` (`uv sync --all-extras --all-groups`; `.venv/bin/pytest` points into this
  worktree) and `node_modules` (`npm ci`). Nothing copied.
- New tests: `tests/verify_web_r6_*.py`. Open defects get strict xfails naming their ID. Live
  servers, Vite and e2e use ports in 47880–47899, checked free first; 47610/47611 are never bound.
- Linux: throw-away containers from the local `gcc:14` image (`--rm --network none`, names
  `af-r6-*`), whose Debian CPython 3.13.5 runs `uitree.py`/`fsutil.py`/`store.py` probes. Real
  POSIX ACLs are written as root with `os.setxattr`. Every CPU-heavy command runs under
  the host's shared CPU-job limit.

### 14.1 Expectations (written and committed before running anything)

From reading `git diff 31866c0 741ed2a`, `git diff <auto-merge> 66559df`, `fsutil.py`,
`store.py`, `report.py`, `uitree.py`, `textsafe.py`, both CLIs, `app.py`, SECURITY.md, api.md,
service.md, web.md, §12–§13 and the "Round 6" section of the PR description.

| # | Item | Expectation |
|---|---|---|
| G1 | RW12 | **PASS.** A last line chained onto the head holding `NaN`, `Infinity`, `-Infinity`, nesting from just below to far above the recursion limit (arrays and objects), `1e400`, a 5000-digit integer, a lone surrogate or invalid UTF-8: `Project.open` returns, nothing on disk changes, `log_integrity` is "broken", the service lists the project as broken (not `error`) and keeps serving it. **Expected Info:** `verify_log` refuses the literal constants but not `1e400` (Python maps it to `inf`), so a *middle* record with `1e400` verifies and `events()` yields `inf`; `events()` has no caller in the service, so no route is affected. |
| G2 | RW13 | **PASS.** Exhaustive check on small logs (every sequence of up to 4 lines drawn from {chained record, unchained record, blank, junk}, with and without a torn tail, the head missing / naming each line / junk) against an independent oracle: the head is advanced **iff** the file is `X + L\n` where L is a canonical record with `prev` = head and either X is empty with no head, or X's last line is non-blank and hashes to the head; the tail is quarantined **iff** the file is `X + T` (T without newline) with X's last line non-blank and hashing to the head, or X empty with no head. Every other state is byte-for-byte unchanged. Blank padding ≥ 64 KiB (before L, after L, around a torn tail) is never repaired. |
| G3 | RW14 | **PASS** for `log.jsonl` and `log.head` as a symlink to a file, to a directory, dangling (outside the project), a FIFO, and (in a container, as root) a character device: open/list/append/verify never modify or create the target, never block (< 1 s), and report "not a regular file". A thread swapping `log.jsonl` between a regular file and a symlink to an outside file while other processes open, list and append: the outside file is never modified. **Expected findings:** (a) `ProjectLock` opens `<project>/.lock` with `O_CREAT` and follows symlinks; since O10 makes `log_integrity` take the lock for every broken log, merely *listing* a crafted project (broken log + `.lock` → dangling symlink) creates an empty file at the link's target outside the project (Low; new exposure in 741ed2a, explicit writes did it before). (b) A symlinked, FIFO or directory `log.head` makes `_log_state` raise from `_log_head()`, so the project is listed with `error`, not `log_integrity: broken`, and its summary routes fail (Low/Info; the brief for RW12 asked for "broken, not error"). (c) On Windows `open_regular` checks `islink` and then opens (check-then-use; symlinks need privilege there): by reading, Info. |
| G4 | RW15 | **PASS** by reading: byte 0 (`lseek(0)` before lock and unlock), the same 1-byte range unlocked, `LK_NBLCK` polled with backoff, the fd closed on any failure, `cross_process` true with `flock` or `msvcrt`. Stand-in `msvcrt` (`lockf` on the byte at the current offset) with `fcntl` cleared: a second process is excluded and `open` still repairs. With neither lock: a process that opens, lists or checks integrity while another is between its append and its head update writes **nothing** (snapshot of every path, size and mtime in the project, `.lock` included). Real `flock` with 4 writer and 4 reader processes: no spurious repair, the final chain verifies, and (O10) the readers never see "broken". **Expected Info (by reading, pre-existing):** on Windows `os.replace` onto `log.head` fails with a sharing violation while another process has it open for a lock-free read. |
| G5 | RW16 and docs | **PASS.** SECURITY.md, api.md and service.md agree that finished nodes' results are stored and reused and unfinished ones are not; the RW12–RW15 and O13 descriptions match the code. |
| G6 | O15 | **PASS** for the paths §13.2 names (start-up warning, `--ui-dir` error, refused-UI line, store warnings, every `aeroforge` CLI line), checked live and by a sweep that puts ESC/BEL/CSI/OSC/C1/bidi into every project text field and exercises every GET route while capturing the server's stdout/stderr. **Expected findings:** (a) `_say` keeps newlines for every CLI line, so a project name holding `\n` forges a row in `aeroforge list` (Low/Info). (b) `aeroforge export` to stdout writes the data raw (JSON escapes C0 but not C1/bidi; CSV escapes nothing): by design for a data export, Info. (c) `printable` misses U+061C (a bidi control) and does not escape lone surrogates (non-UTF-8 names on Linux) or the backslash (an escaped `\x1b` cannot be told from a literal one): Info. (d) uvicorn's access log percent-quotes the path; I will send raw control bytes in the path and query to see what reaches the log. |
| G7 | O13 | **PASS.** Many concurrent regenerations (threads and processes) with readers listing and fetching: never `complete: true` with mixed files; the final directory is one build whole. A process killed between the two renames: the report is unlisted, `.old-*` holds the previous version, the next generation lists a complete report and removes `.old-*`. **Expected Info:** a crash while building leaves `.build-*` forever (only `.old-*` is cleaned); the `.old-{id}-*` glob also matches `.old-{id}-vs-…` of another report. |
| G8 | O9 | **PASS.** Real Linux kernel (gcc:14 container): for a matrix of default ACLs (mask with/without w, owning group w, other w, named user w under mask r/rw, setgid directory) the predicted writers include every uid/gid the kernel lets write a newly created file (no false accept). **Expected Info:** the group class uses the mask alone when there is one, so `group::r-x` + `mask::rwx` predicts a group writer the kernel does not allow (false refusal; availability only). |
| G9 | O8, O10–O12, O14, O16–O18 | **PASS** each (dead code gone; O10 readers wait; FIFO returns; directories at the quarantine name skipped; `missing` probes only `plots/<name>.svg`; dangling link followed; `deny readsecurity` → 503; EINVAL fails closed). **Expected Info:** O12 is bounded: 100 planted directories still block writes. |
| G10 | Items left open | O18 `acl_get_entry`, F4(b) and NFS: expect them documented in the report and PR; I will check whether SECURITY.md/service.md state the NFS and forged-record limits to users. |
| G11 | L1/L2 | **PASS.** `layout.spec.ts` passes in `dev` and `served`. My own screenshots at 1600×1000 and 1100×800: labels and fields share rows, the unit select is unclipped, console sources stay one line in an 18ch column with an ellipsis. |
| G12 | Merge 66559df | The tree equals `git merge-tree 741ed2a 93f4696` except a local-only instructions file (dropped; its one feat/web line is in the local copy), SOURCES.md, pyproject.toml, THIRD_PARTY_NOTICES.md and the four dynamics tests, whose ASTs are identical (one blank line each). **Expected finding:** the SOURCES.md "union" is malformed: main's longer `[SLJ2016]` text (the 6-DOF use cited by docs/modules/dynamics.md) is left as an orphaned continuation after `[MKC2009]` and a blank line, so `[SLJ2016]` reads as before main (Low, provenance docs). Notices: the gate's freshness check passes. |
| G13 | #36 port note | It applies to 66559df: the conflicts are exactly cli.py, security.py, api.md and a local-only state file; with the three cli.py/security.py steps applied, `tests/test_parent_watch.py` passes, and `SHUTDOWN_GRACE_S == 10`, `timeout_graceful_shutdown=SHUTDOWN_GRACE_S` and `PARENT_GONE_GRACE_S == SHUTDOWN_GRACE_S` hold. |
| G14 | e2e | 30 passed, 1 failed (`workflow.spec.ts`, C22), 1 skipped (B7 `dev`). |
| G15 | Gate | `scripts/check.sh` with `web/dist` built passes apart from my strict xfails. |

### 14.2 Results

New tests (commit `9406f6c`):

| File | Tests | What |
|---|---|---|
| `tests/verify_web_r6_store.py` | 36 passed, 4 xfailed (RW17, RW18 ×3) | RW12 value matrix; RW13 exhaustive oracle and ≥ 64 KiB padding; RW14 symlinks, FIFOs and a swap race; RW15 stand-in `msvcrt`, the no-lock snapshot and real `flock` processes; O12 |
| `tests/verify_web_r6_reports.py` | 11 passed, 1 xfailed (RW19) | O13: six threads and four processes regenerating at once, crashes between the renames and while building, hidden ids |
| `tests/verify_web_r6_text.py` | 4 passed, 2 xfailed (RW20, RW21) | O15: `printable`, the `aeroforge` CLI, and a live server sweep |
| `tests/verify_web_r6_merge.py` | 5 passed, 1 xfailed (M1) | 66559df: the ASTs of the re-sorted tests; SOURCES.md |
| `tests/verify_web_r6_linux.txt` | container probe (run by hand, below) | O9 against a real Linux kernel; RW14 device nodes |

All 8 strict xfails were run with `--runxfail`. Each fails on its stated assertion:
- RW17: the file outside the project exists;
- RW18 ×3: the project is listed with `error: OSError …` (symlink: ELOOP; FIFO and directory: "not a regular file");
- RW19: `[False] == [True]`;
- RW20: two rows printed for one project;
- RW21: raw `ESC ]0;owned BEL ESC [2J`, C1 CSI and bidi bytes in the server's stderr;
- M1: an "orphaned continuation" line.

**RW12.** A last line chained onto the head never breaks `open`. Nothing on disk changes, and the log is reported. Values tried:
- `NaN`, `Infinity`, `-Infinity`, `[1,NaN]`;
- arrays nested 990, 5 000 and 10⁶ deep, and objects nested 5 000 deep;
- `1e400`, `-1e400`, a 5 000-digit integer;
- invalid UTF-8, a `\ud800` escape, and UTF-8-encoded surrogates.

The service lists a NaN project as `broken`, not as `error`, and `open_project` works. **Info (fact):** `verify_log` refuses the NaN/Infinity literals, but `1e400` parses to `inf`. A chained middle record holding it verifies, and `events()` yields `inf`. `events()` has no caller in the service.

**RW13.** The exhaustive check covers 1 192 synthetic logs: every sequence of up to three lines drawn from {chained record, record chained onto the head value, unchained record, blank line, junk}, with and without a torn tail, and with the head missing, junk, or naming each line that does not depend on it. Each log is opened and compared with the independent oracle of §14.1 G2. **Every case matches.** The oracle expects 32 advances, 64 quarantines and 1 096 untouched logs, so it is not vacuous. Padding of 70 000 blank lines is never repaired, and a later append does not repair it either, in four placements:
- before a lone record with no head (the round-5 reproducer);
- between the head's line and a chained record;
- after a record;
- before a torn tail.

**The exactly-one-behind rule now holds as stated.** One consequence: a log that already contains blank lines, which `verify_log` tolerates, is no longer repaired after a crash next to them. It stays reported. This is conservative, and blank lines only come from external edits.

**RW14.** `log.jsonl` and `log.head` were each replaced by a symlink to a file, to a directory and to a missing path, all outside the project. The file case is the round-5 attack: a target whose last line the head names, plus a torn tail. Open, list and append never changed or created anything outside: every path, size, mtime and hash was snapshotted. Appends raise. A FIFO at either name returns at once in a subprocess, open, list and append included, and the append is refused. In the gcc:14 container, as root, character devices (1,3) and (1,5) at a log path are refused by `open_regular` for read, read-write and `append_line` (EINVAL).

**Swap race.** A thread swapped `log.jsonl` between the real file and a symlink to an outside victim, using single `rename(2)` steps so the name always exists. It made more than 100 swaps (asserted) in 4 s while the main thread opened, listed, verified and appended. The victim never changed. Dropping `O_NOFOLLOW` from `os.open` fails 5 tests (V1b).

By reading:
- `open_regular` opens before it checks, so a device's open has its side effects before the refusal. `O_NOCTTY` is not set. Creating a device needs root, so this is Info.
- The Windows path checks `islink` and then opens, a check-then-use race. My swap test does not hit that window in 4 s on POSIX (V1c), so this stays a residual by reading. Info, since Windows symlinks need privilege.

**New:**
- **RW17.** `.lock` is followed. Listing a crafted project with a broken log and a `.lock` symlink to a missing path creates that file. Confirmed live with `AeroForgeService.list_projects()`.
- **RW18.** A non-regular `log.head` makes the summary raise. `/api/projects` lists the project with `error`, and `GET /api/projects/{p}` answers **500**; `…/revisions` still answers 200.

**RW15.** Checked by reading:
- `_win_lock` seeks to 0, locks 1 byte with `LK_NBLCK`, and backs off from 5 ms to 100 ms.
- `_win_unlock` seeks to 0 and unlocks the same byte.
- The fd is closed on any failure, `KeyboardInterrupt` included.
- `cross_process` is `fcntl or msvcrt`, and the module globals are read once per acquisition.
- Locking past EOF is allowed by `LockFile`, so an empty `.lock` works.

Info, by reading:
- `_win_lock` retries *any* `OSError` forever. An `EBADF` would spin.
- Windows releases a dead process's byte-range locks "eventually", not at once.
- (Pre-existing) `os.replace` onto `log.head` fails with a sharing violation while another process holds it open for a lock-free read, because `os.open` gives no `FILE_SHARE_DELETE`. The append is then done and the head not updated, which the next open repairs.

**Stand-in.** The stand-in `msvcrt` uses `lockf` on the byte at the current offset, and `fcntl` is cleared. A holder process appended a record and then held the lock for 0.5 s before updating the head. A second process's `open` waited (≥ 0.4 s), repaired nothing, and found `log_integrity` ok. Every `locking` call was at offset 0 with length 1: `LK_NBLCK`, then `LK_UNLCK`. Changing the length to 2 is caught (V7).

**No lock at all.** With both `fcntl` and `msvcrt` cleared, a process opened, checked and listed the project while another was mid-append (head one behind, and torn). It wrote **nothing**: the whole home snapshot was unchanged, with no `.lock` created. Repairing without the lock is caught (V6).

**Real `flock`.** 4 writer processes × 50 events ran alongside 4 reader processes (open + `log_integrity` in a loop). There was no `log_head_recovered` or `log_tail_quarantined`, all 200 events are present, and the chain verifies. **The readers saw "broken" 0 times** (O10 fixed; round 5 measured 0.29 %). Removing the locked re-check is caught (V5).

**RW16 and the docs.**
- SECURITY.md, api.md and service.md agree with the engine: finished nodes are stored and reused, unfinished ones are not.
- The RW12–RW15 and O13 text in service.md and SECURITY.md matches the code, with two exceptions:
  - service.md says a non-regular `log.head` is "reported", but the summary raises (RW18);
  - SECURITY.md says "Text from project files is printed with control characters escaped", which RW20 and RW21 qualify.

**O15.**
- `printable` escapes all of C0 (except tab), DEL, C1 and the 11 listed bidi controls.
- `aeroforge list` with ESC/BEL/CSI/C1/bidi in a name prints no raw control character.
- **Live sweep.** The server was started with control characters in:
  - a project name and a revision message;
  - a `project.json` whose `format_version` and name do not load;
  - a project directory's name.

  It requested every GET route in the OpenAPI document for each project, adding `?q=<controls>`. It also sent raw requests whose paths and queries held ESC, BEL and C1 bytes. Start-up warnings, routes and the access log wrote no raw control character: h11 refuses or uvicorn quotes the raw targets.

**New:**
- **RW21.** Every route of the crafted project (`/api/projects/crafted`, `/model`, `/revisions`, `/requirements`, …) answers **500**, which is pre-existing. uvicorn's error log then prints the traceback, whose `ValueError: unsupported project format_version …` holds the raw sequences. The UI selecting the project is enough to trigger it.
- **RW20.** `_say` keeps `\n`, so a crafted name prints a forged second row in `aeroforge list`.

Info (facts):
- `printable` keeps U+061C (a Bidi_Control character) and lone surrogates. On Linux, a non-UTF-8 directory name printed to a strict UTF-8 stdout raises `UnicodeEncodeError`.
- `printable` keeps the backslash, so an escaped `\x1b` reads like a literal one.
- `aeroforge export` to stdout writes the data raw. That is by design for an export: JSON escapes C0, but C1 and bidi pass, and CSV is raw.

**O13.**
- **Six threads.** Six threads × 4 regenerations ran while two readers listed the report and read its three documents through one directory descriptor each. Every consistent read named one author (no mixed set), the final directory is one build, and no hidden directory is left.
- **Four processes.** Four processes × 3 regenerations ended the same way, with 13 `report_generated` events.
- **Killed between the two renames.** The report is unlisted, its files answer 404, `.old-*` holds the previous version (author alice), and `.old-*` itself is refused as an id. The next generation lists a complete report and removes `.old-*`.
- **Killed while building.** The previous version is still listed, complete.
- **The build is outside the lock.** It completes while another thread holds the project lock; only the swap waits.
- **Mutations caught:** swapping without the lock (V8) and listing dot directories (V9).
- **New, RW19.** A listing that races a swap reports a whole report as `complete: false` with both documents "missing". It is reproduced deterministically: the listing pauses after reading `evidence.json`, and the regeneration pauses between its renames. The stress run did not hit it (0 incomplete listings), so it is transient and rare.
- **Info (facts):**
  - a `.build-*` directory left by a crash while building is never removed (disk only);
  - the `.old-{id}-*` glob also removes `.old-{id}-vs-…` leftovers of the comparison report, which only ever get removed anyway.

**O9 (real Linux kernel; gcc:14, `--network none`, container `af-r6-o9`, removed by `--rm`).** For each of 10 default ACLs, the "builder" (uid 1000) created `index.html` and `assets/app.js` the way a rebuild does (`O_CREAT` with 0666, or 0644 for one case; `mkdir` with 0777). Each file was then probed with a forked `setuid` child for a named uid, a member of the new file's group, a member of a named group, and "other". **No false accept:** every principal the kernel let write was predicted.

| Default ACL | Predicted | Kernel let write | Note |
|---|---|---|---|
| `group::rwx`, no mask | gid 1000 | group 1000 | exact |
| `group::r-x`, no mask | — | — | accepted |
| `group::r-x`, `mask::rwx` | gid 1000 | — | over-prediction; mode 0664 makes the per-request check refuse too |
| `user:2000:rw-`, `mask::r-x` | — | — | accepted |
| `user:2000:rw-`, `mask::rw-` | uid 2000, gid 1000 | uid 2000 | |
| `group:3000:rw-`, `mask::rw-` | gid 3000, gid 1000 | group 3000 | |
| `other::rwx` | everyone | everyone outside the owning group | |
| setgid dir, gid 3000, `group::rwx` | gid 3000 | group 3000 | setgid handled |
| creator mode 0644, `group::rwx` | gid 1000 | — | false refusal |
| all read-only | — | — | accepted |

Info:
- When the creator's mode lacks group write, the start-up check refuses a tree that the per-request check would serve. The code assumes 0666, as npm and Vite use.
- `_check` predicts the new files' group from the **server's** egid (in the container, root's gid 0 appeared in the messages), not the builder's. When they differ, only the start-up prediction is off: the per-request check still judges the real files, so the result fails closed.

**O8, O10–O12, O14, O16–O18.**
- O10 (above) passes.
- O11: a FIFO returns.
- O12: three planted directories are skipped, and the repair writes `…-3`. **Info:** 100 directories still block every later write ("no free quarantine name").
- O8, O14, O16 and O17 (503 for `deny readsecurity`, a real ACL) and O18 (EINVAL fails closed) pass in the implementer's and round-5 retargeted tests, which run in the gate.
- The O18 claim checked live on macOS 27.2.1: `acl_get_entry` returns -1/EINVAL at the end of a 1-entry list, so the end and an error cannot be told apart. Leaving it open is justified.

**Items left open (G10).** All three are honestly stated in §13.2 and the PR, but only partly to users:
- **O18 `acl_get_entry`:** see above.
- **NFS:** only the `fsutil` docstring says it. service.md and SECURITY.md say repairs need the cross-process lock without saying that NFS may silently not provide one. Info (docs).
- **F4(b):** the store docstring still says edits are "detected", and no user document says the chain is an unkeyed SHA-256 that anyone who can write the folder can rebuild. Info (docs).

**L1/L2.**
- `layout.spec.ts` passes in `dev` and `served` (4 of 4).
- **My own screenshots.** The built UI was served by `aeroforge-server` on 47892, signed in through its launch-link file, with the test-fixture model, at 1600×1000 and 1100×800, on `main_wing`, `htail` and `fuselage`. Results:
  - for each of 83 rows, the label and the field centres differ by 0.0 px;
  - no unit select is narrower than its natural width;
  - no field row overflows its cell;
  - long control-surface labels (`control_surfaces.aileron.chord_fraction`, …) are ellipsized, with the full path in the title, as designed;
  - Console: every source is one line box in an 18ch (125 px) column with an ellipsis and a full title; timestamps share one x, sources share one x, and each message starts on its source's row.
- **Nit:** at 1100 px a long value (`-0.0349065850…`) is cut inside its shrunken input; it is readable on focus.
- Screenshots: `scratchpad/shots/` (not committed).

**Merge 66559df.**
- **Auto-merge comparison.** `git merge-tree 741ed2a 93f4696` gives tree `b0f1d76` with conflicts in exactly a local-only instructions file, SOURCES.md, THIRD_PARTY_NOTICES.md and pyproject.toml. `git diff b0f1d76 66559df` touches only those four files plus the four dynamics tests.
- **Local-only instructions file:** dropped. feat/web's one change (the `aeroforge-server` comment line) is present in the local copy.
- **pyproject.toml:** main's `python_files` comment kept. Correct.
- **Notices:** regenerated (Part A 60 crates, Part B 47, Part C 7). The gate's freshness check passes (§14.6).
- **The four dynamics tests:** each AST is identical to main's; the only change is one blank line between third-party and first-party imports.
- **SOURCES.md:** no entry id of either side is lost. **New, M1:** the "union" is malformed. The `[SLJ2016]` entry keeps feat/web's one-line use. Main's longer text, which names the 6-DOF equations, the stability→body transform and the inertia convention in `aeroforge-dynamics` that docs/modules/dynamics.md cites `[SLJ2016]` for, is left as a headless continuation after `[MKC2009]` and a blank line.

**#36 port note (head 4ad6e88) against 66559df.**
- **Conflicts.** `git merge-tree 66559df 4ad6e88` conflicts in exactly cli.py, security.py, docs/api.md and a local-only state file (modify/delete), as the note says.
- **Scratch tree (not a worktree).** The merged tree was exported to a scratch directory, with feat/web's security.py and cli.py and the local-only state file deleted. The two cli.py edits were applied at their exact anchors. The parent watch is armed straight after `parse_args`; `server = _Server(…)`, then `parent_watch.attach(server)`, then `server.run(sockets=[sock])`.
- **Grace contract:**
  - `SHUTDOWN_GRACE_S = 10`, parsed the way the desktop's Rust test parses it;
  - `timeout_graceful_shutdown=SHUTDOWN_GRACE_S` is present;
  - `PARENT_GONE_GRACE_S == 10.0`;
  - the desktop's `SERVER_SHUTDOWN_GRACE` is `from_secs(10)`.

  **The contract holds.**
- **Tests on the scratch tree.** Run there (`PYTHONPATH` pointed at the scratch `python/`, confirmed by `aeroforge.__file__`): `test_parent_watch.py`, `test_activity.py`, the server, security and web-fix suites, `verify_desktop_activity.py`, `verify_service_http_security.py`, and the `verify_web_r3/r4/r5` unit, store and reports suites. **698 passed, 1 failed.**

Two gaps in the note (Info, for #36's description; nothing in #28 to fix):
- **P1:** step 4 says "keep feat/web's text and add the Supervised mode bullet". At 66559df the Supervised-mode bullet merges cleanly; the actual api.md conflict is feat/web's new reports row against #36's three `/api/activity` rows. Taking feat/web's side as written drops those three rows. The correct resolution is feat/web's reports row plus the three activity rows.
- **P2:** `verify_web_r4_unit.py::test_e5_owner_seam_is_unreachable_from_config_env_or_cli` pins the server CLI's exact option set. It fails once `--exit-with-parent-pipe` and `--parent-pid` are added. The allow-list needs the two options, which do not feed `code_dir`. This is the 1 failure above.

**Mutation checks of my tests** (`scratchpad/mut.py`; each mutation applied alone and the file restored; `git diff --quiet -- python` clean afterwards). Every mutation was caught except as noted:

| Mutation | Caught by |
|---|---|
| V1b `O_NOFOLLOW` dropped from `os.open` | 5 (symlinks, swap race) |
| V2 no regular-file check | 2 |
| V3 blank last line not refused | 1 (exhaustive) |
| V4 blank line before the record ignored | 1 (exhaustive) |
| V5 no locked re-check in `log_integrity` | 1 (real `flock` readers) |
| V6 repairs without a cross-process lock | 2 |
| V7 Windows lock of 2 bytes | 1 |
| V8 report swap without the project lock | 1 |
| V9 dot directories listed | 2 |
| V10 C1 not escaped | 2 |
| V1c `islink`-then-open (the Windows path) on POSIX | **not caught**: the race window is too narrow in 4 s (residual by reading) |
| V11 `verify_log` accepts NaN | **not caught** by mine: those logs also fail on the head; the implementer's M2 covers it |

**e2e:** `AEROFORGE_E2E_API_PORT=47890 AEROFORGE_E2E_UI_PORT=47891 npm run e2e`, both ports checked free first: **30 passed, 1 failed, 1 skipped** (2.0 min).
- The failure is `workflow.spec.ts:37` (C22, no analyses plugin: no `node-*`).
- The skip is B7 in `dev`.
- The 4 layout runs pass.

### 14.3 Pass/fail against the expectations

| # | Verdict | Evidence / deviation |
|---|---|---|
| G1 RW12 | **PASS**; 1e400 Info as expected | |
| G2 RW13 | **PASS** | 1 192 cases match the oracle |
| G3 RW14 | **PASS**; **RW17**, **RW18** new (as expected (a), (b)); (c) Info | (b) is worse than expected: `GET /api/projects/{p}` answers 500 |
| G4 RW15 | **PASS** | Stand-in, no-lock and real-`flock` runs; O10 0 of N. Windows notes are Info |
| G5 RW16/docs | **PASS** | Two sentences are qualified by RW18 and RW20/RW21 |
| G6 O15 | **PASS** for the paths named in §13.2; **RW20** (as expected (a)); **RW21** new, not expected | (b) and (c) Info as expected; (d): the access log is clean |
| G7 O13 | **PASS**; **RW19** new (Info); the two Info facts as expected | |
| G8 O9 | **PASS**: no false accept | Info: false refusals for creator 0644; the server's egid is used |
| G9 O8, O10–O12, O14, O16–O18 | **PASS**; the O12 bound Info as expected | |
| G10 left open | **Honest in the report and PR** | NFS and F4(b) are not in the user docs (Info) |
| G11 L1/L2 | **PASS** | Specs 4/4; my screenshots at both sizes |
| G12 merge | **PASS** apart from **M1** (as expected) | |
| G13 #36 | **Applies; the grace contract holds** | Two note gaps, P1 (api.md) and P2 (E5 option list) |
| G14 e2e | **PASS** (30/1/1, only C22) | |
| G15 gate | §14.6 | |

### 14.4 Defects (this round)

No Critical, High or Medium defect is open in #28 at 66559df. RW12 to RW16 are fixed, and so are the required observations O9, O13 and O15, apart from RW21. RW17, RW18, RW19 and RW21 come from the round-6 changes or are exposed by them.

| ID | Sev. | New / pre-existing | Location | Defect | Test (strict xfail) |
|---|---|---|---|---|---|
| RW17 | **Low** | New exposure in 741ed2a: O10 made every listing of a broken log take the lock. Explicit writes already did this. | `fsutil.ProjectLock` (`os.open(".lock", O_RDWR \| O_CREAT)`) | `.lock` is opened following symlinks, with `O_CREAT`. Listing a crafted project (any broken log, `.lock` → a path that does not exist) creates that file, empty and mode 0644, outside the project. `aeroforge-server` lists projects at start-up. **Fix:** open `.lock` with `open_regular` (`O_NOFOLLOW`, regular files only). If it is not one, treat the project as unlockable: report only, never repair. | `verify_web_r6_store.py::test_g3_rw17_listing_a_project_never_creates_a_file_outside_it` |
| RW18 | **Low** | New in 741ed2a: `_log_head` now raises for a non-regular file | `service._log_state` (`p._log_head()` outside any `try` for `OSError`) | A symlinked, FIFO or directory `log.head` makes the summary raise. `/api/projects` lists the project with `error`, `GET /api/projects/{p}` answers 500, and the start-up warning shows the `OSError`. RW12's rule, and service.md's text, say "reported, never fatal". **Fix:** in `_log_state`, treat an `OSError` from `_log_head()` as part of the stamp (e.g. `("bad head", errno)`), and let `log_integrity` report "log.head is not a regular file". | `::test_g3_rw18_a_non_regular_head_is_listed_broken_not_error` [symlink, fifo, dir] |
| RW19 | Info | New in 741ed2a (the swap) | `report.list_reports` | Listing runs without the lock. If a swap moves the directory aside between reading `evidence.json` and checking the files, a report that was whole before and after is listed `complete: false` with both documents "missing". Transient and rare: 0 times in the stress run. **Fix:** check through a directory fd opened once, or re-check a failure under the project lock, as O10 does. | `verify_web_r6_reports.py::test_g7_rw19_a_listing_during_a_swap_never_calls_a_whole_report_incomplete` |
| RW20 | **Low** | New in 741ed2a (O15's `_say`) | `cli._say` (`printable(…, newlines=True)` for every line) | A newline in project text survives in one-line records. A crafted `project.json` name prints a forged row in `aeroforge list`, e.g. a fake approved project. **Fix:** `newlines=True` only for the multi-line JSON output; escape newlines inside fields. | `verify_web_r6_text.py::test_g6_rw20_a_project_name_cannot_forge_a_row_in_aeroforge_list` |
| RW21 | **Low** | O15 incomplete. The 500 is pre-existing. | `server/app.py` error handling; uvicorn's error log | A project whose `project.json` does not load answers 500 on its routes. uvicorn logs the traceback, and its `ValueError` message carries the crafted `format_version` raw (`ESC ]0;…BEL`, `ESC [2J`, C1 CSI, bidi) to the server's terminal on every such request. This is the O15 attack through another path. **Fix:** answer a project that fails to load with a structured error (as `list_projects` already does), not a 500; and/or escape the messages of exceptions raised from project data before they reach a log (`printable` in an exception handler). | `verify_web_r6_text.py::test_g6_live_server_writes_no_raw_control_characters[rw21-crafted-project-json-routes]` |
| M1 | **Low** (provenance docs) | New in 66559df (the merge) | `SOURCES.md`, Textbooks | The union left main's `[SLJ2016]` text (its use in `aeroforge-dynamics`) as a headless continuation after `[MKC2009]`. The entry no longer records the dynamics use that docs/modules/dynamics.md cites. **Fix:** replace feat/web's one-line `[SLJ2016]` with main's entry, and remove the orphaned lines. | `verify_web_r6_merge.py::test_g12_m1_sources_textbook_entries_are_well_formed_and_keep_main_s_slj2016` |

Port-note gaps for #36 (no test here, because nothing in #28 changes; reproducer: `git merge-tree --write-tree 66559df 4ad6e88`):
- **P1** (Info): step 4 drops the three `/api/activity` rows from api.md.
- **P2** (Info): `verify_web_r4_unit` E5's CLI-option allow-list needs `--exit-with-parent-pipe` and `--parent-pid`.

Observations (Info, facts or by reading; no xfail):
- `1e400` in a middle record verifies (`events()` yields `inf`; no caller).
- `open_regular` opens a device before refusing it (no `O_NOCTTY`).
- Windows: `islink` is checked and then the file opened (check-then-use race).
- Windows: `_win_lock` retries any `OSError` forever.
- Windows (pre-existing): `os.replace` of `log.head` fails while another process reads it.
- O12 is bounded at 100 names.
- `.build-*` directories are never cleaned.
- The `.old-{id}-*` glob also matches comparison reports.
- O9 false refusals: a creator mode without group write, and the server's egid used for the new files' group.
- `printable` keeps U+061C, lone surrogates and the backslash.
- `aeroforge export` to stdout is raw.
- NFS and the unkeyed chain are not stated in the user documents.
- A long value is cut in a shrunken input at 1100 px.

### 14.5 Review of the §13.3 test changes

I did not re-run an AST comparison of the round-5 files. I read `git diff 31866c0 741ed2a -- tests/`.
- The 5 strict-xfail removals change only the decorator.
- The retargets marked "(implementer, web-verification.md §13)" keep their setup and assert the fixed behaviour.

Each retarget's fix is independently confirmed above:
- O10: 0 of N "broken" with real processes;
- O11: FIFO;
- O12: skipped directories;
- O13: threads, processes and crashes;
- O14: plot-name filter;
- O16 and O8: dry run;
- O17: 503;
- O9: the container.

The container-script change (`check_req` runs the rebuild setup even when start-up refuses) is needed for the later facts and is legitimate. No retarget weakens a security assertion.

### 14.6 Gate

I ran `bash scripts/check.sh` (full) with `web/dist` built, at `9406f6c` (66559df plus my tests; only this report changed afterwards). It ran in the background and I waited for it to finish: **All checks passed, exit 0.**

It covered:
- cargo fmt and clippy;
- cargo test: **356 passed, 0 failed, 3 ignored**;
- `uv sync` and ruff;
- web `npm ci`, typecheck, lint and unit tests (**22 files, 209 passed**);
- pytest: **1881 passed, 2 skipped, 8 xfailed** in 226.86 s:
  - 1881 is the merge commit's 1825 plus my 56 passing tests;
  - the 2 skips are round 5's opt-in container and browser checks;
  - the 8 xfails are my strict xfails: RW17, RW18 ×3, RW19, RW20, RW21 and M1;
- cargo-deny, Python licences, **notices up to date**, and pip-audit ("No known vulnerabilities found");
- API types, npm licences and the web build.

### 14.7 Merge recommendation

**Merge #28 (66559df).** No Critical, High or Medium defect is open.
- **RW12–RW16 are fixed and verified adversarially:**
  - RW13 against an exhaustive oracle (1 192 cases);
  - RW14 with symlinks, FIFOs, devices and a swap race;
  - RW15 with a stand-in Windows lock, a no-lock snapshot and real `flock` processes. O10's transient "broken" went from 0.29 % to 0.
- **The required observations are fixed:**
  - O9: no false accept against a real Linux kernel;
  - O13: threads, processes, and crashes at both points;
  - O15: for every path the round named.
- **L1/L2 hold** in the specs and in my screenshots at 1600×1000 and 1100×800.
- **The merge of main is sound** apart from M1.

**Before or right after merging** (all Low, each a few lines):
- **M1:** restore main's `[SLJ2016]` entry in SOURCES.md. Best fixed in #28 itself, since it is the merge's own text.
- **RW17:** open `.lock` with `open_regular`.
- **RW18:** catch `OSError` from `_log_head` in `_log_state`.
- **RW20:** no `newlines=True` for one-line CLI records.
- **RW21:** answer an unloadable project with a structured error, not a 500 whose traceback carries project text. This completes O15.

RW19 is Info (a transient "incomplete" in a listing). None of these blocks the merge: each needs a crafted or same-user project folder, or is cosmetic and transient.

**For #36:** its port note applies to 66559df, and the shutdown-grace contract holds (10 s everywhere; test_parent_watch and 698 related tests pass). Fix the two note gaps before using it:
- **P1:** in api.md keep #36's three `/api/activity` rows next to feat/web's reports row;
- **P2:** add `--exit-with-parent-pipe` and `--parent-pid` to E5's option allow-list in `verify_web_r4_unit.py`.

The order constraint from §6.6 stands.

### 14.8 Process hygiene

- **What I started:**
  - Playwright's API and Vite for e2e on 47890/47891 (checked free first);
  - my screenshot server on 47892 (stopped by its script's `trap`);
  - live-test servers on free ports in 47880–47899 (stopped in `finally`);
  - the gate's own suites;
  - one throw-away `gcc:14` container (`--rm --network none --platform linux/arm64`, name `af-r6-o9`).
- **Afterwards:**
  - `lsof -iTCP:47880-47899 -sTCP:LISTEN` is empty;
  - `docker ps -a` shows no `af-r6-*` container;
  - the other containers (`af-t2205-*`) and the server on 47610 belong to other sessions and were not touched; 47610 and 47611 were never bound by me.
- **Environment:**
  - a fresh `uv sync --all-extras --all-groups`, `npm ci` and `npm run build` in this worktree; nothing was copied;
  - Chromium was installed by `npm run e2e` into the project-local `web/.cache/ms-playwright`;
  - this venv's base interpreter is the uv-managed CPython 3.13.18 that lives in `.worktrees/desktop/desktop/.cache/python` (uv's choice; noted because deleting that worktree breaks this venv);
  - no sudo, no global configuration, no other worktree or container touched;
  - every CPU-heavy command ran under the host's shared CPU-job limit.
- **#36 trial:** run in a scratch export (`git archive` of the merge-tree result), not in a worktree.
- **Implementation unchanged.** Mutations V1–V11 were applied one at a time and restored by the script; `git diff --quiet -- python` was clean afterwards.
- **What changed:** this report, `tests/verify_web_r6_{store,reports,text,merge}.py` and the container probe `tests/verify_web_r6_linux.txt`. The local-only state files were read only.

## 15. Implementer resolution of round 6 (RW17–RW21, M1)

- Implementer, not the verifier. Branch `feat/web` at 66559df plus `verify/web-r6` (057da78,
  fast-forward). Kept small: the changes touch only the listed functions, and add one error
  class, one log filter and one test file.
- Verifier tests: only the strict-xfail markers were removed (RW17, RW18 ×3, RW19, RW20, RW21,
  M1). Each test passes with its body unchanged.
- New tests: `tests/test_web_r7_fixes.py` (22, in-process).

| ID | Fix | Verifier test (unchanged body) | Own tests |
|---|---|---|---|
| RW17 | `ProjectLock` opens `.lock` with `open_regular(…, O_RDWR \| O_CREAT)`: `O_NOFOLLOW`, `O_NONBLOCK`, regular files only. A symlinked, FIFO or directory `.lock` raises `OSError` and nothing is created or opened through it. `log_integrity` already keeps the lock-free answer on `OSError`, so listing only reports. A write to such a project fails. | `test_g3_rw17_…` passes | symlink to a missing or an existing target (not created, not truncated), FIFO, directory, re-entrant normal use, and a failing write with no side effect |
| RW18 | `_log_state` catches `OSError` from `_log_head()`. Its cache stamp then holds `("not regular", inode, mode, mtime)` of `log.head`, and `log_integrity` reports "log.head is not a regular file". | `test_g3_rw18_…` [symlink, fifo, dir] pass | the verdict returns to `ok` when `log.head` is regular again (the stamp follows the file), and `log_problems` reports it |
| RW19 (Info, fixed) | `list_reports` re-reads a row under the project lock when, without the lock, the report looks incomplete or its directory vanished. The swap holds that lock. If the lock cannot be taken, the lock-free answer stands. A report that is really damaged stays `complete: false`; one deleted meanwhile is left out. | `test_g7_rw19_…` passes | real damage stays reported; first look "gone" is re-read once; deleted → left out |
| RW20 | `_say` escapes newlines by default. `multiline=True` is used only for `json.dumps` output (`--json`, `aeroforge settings`, error details), whose strings are already JSON-escaped. | `test_g6_rw20_…` passes | `aeroforge list` prints one line per project with `\x0a`/`\x0d`/ESC/C1/bidi escaped, and `--json` keeps its layout and round-trips the name exactly |
| RW21 | `AeroForgeService._open` turns a `project.json` that does not load (format, format version, invalid JSON, non-object, missing or mistyped `name`/`created`/`head`, `OSError`) into `ProjectUnreadableError`: 422 `project_unreadable`, message passed through `printable`. It is no longer a 500 with a traceback. Safety net: `aeroforge.textsafe.PrintableLogFilter`, installed on uvicorn's handlers after `uvicorn.Config`, escapes control characters in every message, argument (with newlines) and traceback the server logs. | `test_g6_live_server_writes_no_raw_control_characters[rw21-…]` passes (and `[sweep]`) | 7 broken `project.json` forms → 422 on 3 routes and `error` in the listing; the filter on arguments, dict arguments and tracebacks; uvicorn access-log argument types kept; filter installed once per handler |
| M1 | `SOURCES.md`: the one-line `[SLJ2016]` is replaced by main's full entry (dynamics use), and the orphaned continuation is removed. | `test_g12_m1_…` passes | (the verifier's test is the check) |

Not changed (#36 port notes P1/P2 belong to the desktop PR; the §14.4 Info observations are
unchanged).

Docs: docs/api.md (422 `project_unreadable`), docs/modules/service.md (`.lock`, unreadable
projects, escaped logs and CLI rows).

## 16. Verifier re-check of round 7 (RW17–RW21, M1) at 3a35833

- Independent verifier, not the implementer. Branch `verify/web-r7`, worktree
  `.worktrees/recheck-web7`, at `feat/web` `3a35833`. Scope: `git diff 66559df 3a35833` only.
  2026-12-10, macOS 27.2 arm64 (APFS). This worktree's own `.venv`
  (`uv sync --all-extras --all-groups`; `.venv/bin/pytest` points into this worktree) and
  `node_modules` (`npm ci`). Nothing copied.
- New tests: `tests/verify_web_r7.py`. Open defects get strict xfails naming their ID. Live
  servers and e2e use ports in 47870–47879, checked free first; 47610/47611 are never bound.
  Every CPU-heavy command runs under the host's shared CPU-job limit.

### 16.1 Expectations (written and committed before running anything)

From reading the diff, `fsutil.py`, `store.py` (`_log_head`, `log_integrity`, `verify_log`),
`service.py` (`_open`, `list_projects`, `_log_state`), `report.py` (the swap and
`list_reports`), `textsafe.py`, both CLIs, `app.py`'s routes and error handler, §14 and §15
and the "Round 7" section of the PR description.

| # | Item | Expectation |
|---|---|---|
| H1 | RW17 | **PASS.** A `.lock` that is a symlink (to a missing path, an existing file, a directory), a directory or a FIFO: `ProjectLock` raises `OSError` at once (ELOOP/EISDIR/EINVAL), creates and truncates nothing, never blocks. A `.lock` swapped to a symlink after any check cannot be followed, because `O_NOFOLLOW` acts at the `open` itself (no check-then-open window). Listing every such project creates nothing anywhere outside it. Real processes still exclude each other. **Expected Info (pre-existing, not from this diff):** a `.lock` unlinked while held lets a second process lock a new inode at the same time (`flock` on a path that can be unlinked). **Expected (to check):** a write route on such a project answers 500 (an unhandled `OSError`), not a typed error; reads stay 200. |
| H2 | RW18 | **PASS** for a symlink, FIFO and directory `log.head`: listed `broken`, the reason names `log.head`, no 500 on `GET /api/projects/{p}`, and a FIFO does not block (`O_NONBLOCK`). **Risk:** a regular but unreadable (`chmod 000`) `log.head` is stamped `"not regular"` and may be reported as "not a regular file", which is the wrong reason (cosmetic). |
| H3 | RW19 | **PASS.** No deadlock: the listing takes only the project lock, and the swap holds only that lock, with no nesting either way. The lock is held only for one re-read of a small `evidence.json`. Concurrent regenerations and listings (threads and processes) finish, and no whole report is listed incomplete. **Info (expected):** a report that is really damaged makes every listing take the lock, so a listing waits behind any writer, and `flock` has no timeout. |
| H4 | RW20 | **PASS** for every `_say` row. **Expected defect:** `printable` escapes DEL (0x7F), which `json.dumps` leaves raw, so `multiline=True` still sends JSON through `printable`. A DEL in project text then turns `--json` output into invalid JSON (`\x7f` is not a JSON escape). This is pre-existing (66559df also passed JSON through `printable`) but falls under "JSON output round-trips". **Expected Info:** `export` to stdout writes the payload raw (data, like `cat`). |
| H5 | RW21 routes | **PASS** for every `/api/projects/{project}/…` route that goes through `AeroForgeService._open`: 422 `project_unreadable`, message escaped. I enumerate the routes from `/openapi.json` (GET, POST, PUT) rather than trusting a list. **Risk:** a `project.json` whose fields have the right types but a bad value (e.g. a `head` naming no revision, or a path) passes the new check and may still 500 on some routes. |
| H6 | RW21 log filter | **PASS** for uvicorn's own handlers: messages, tuple and dict arguments and tracebacks are escaped; access-log argument types are kept (`%d` status). Installed once per handler, after `uvicorn.Config` (which is the only `dictConfig`). **Expected gaps:** (a) `aeroforge.*` loggers have no handler in the server, so their warnings and `log.exception` tracebacks go to `logging.lastResort`, which has no filter; (b) non-`str` arguments (exceptions, paths) and a non-`str` `msg` are not escaped; (c) a traceback keeps its newlines, so an exception message can still start a forged line. Whether any of these carries project text in practice decides the severity. |
| H7 | M1 | **PASS**: SOURCES.md `[SLJ2016]` equals main's entry byte for byte; no orphaned continuation lines. |
| H8 | feat/ai-agents | `origin/feat/ai-agents` is checked with `git merge-tree --write-tree`; if it is not on the remote, the local branch is used and that is said. Expected: no conflict (round 7 touches files ai-agents is unlikely to change), apart from possibly the report and SOURCES.md. |
| H9 | Regression | Gate passes with my tests (strict xfails only for new defects). e2e: 30 passed, 1 failed (C22, `workflow.spec.ts:57`), 1 skipped. |

### 16.2 Results

`tests/verify_web_r7.py`: **27 passed, 9 xfailed** (strict: RW22, RW23, RW24, RW25, RW26 ×4, I1).

- **RW17 (H1).**
  - Every `.lock` kind was tried in a subprocess: a symlink to a missing path, an existing file, a directory, and a path in a missing directory; a directory; a FIFO. Each raises `OSError` in under 2 s, with no hang on the FIFO.
  - Nothing is created anywhere: the whole `tmp_path` tree is compared before and after. An existing target keeps its bytes.
  - **Swap race:** one thread swaps `.lock` between a regular file and a symlink to an outside path, about 3 s of continuous swaps. Both outcomes were hit (> 50 each). The outside path never appeared, because `O_NOFOLLOW` acts at the `open` itself, so there is no check-then-open window.
  - **Exclusivity:** 8 processes × 25 read-sleep-write increments under the lock end at exactly 200.
  - **Listing:** a fresh service lists a project with a broken log (so listing re-checks under the lock) and a `.lock` symlink. It is reported `broken`, not `error`. `log_problems` and `list_reports` work, and nothing changes in the project or outside it.
  - **Writes:** every write route answers **500** (unhandled `OSError`, RW22), while all reads answer 200. Enumerated from OpenAPI: `POST …/revisions`, `…/approve`, `PUT …/head` and `PUT …/graph`. The traceback reaches uvicorn's log escaped, and the `OSError` text shows the path as a `repr`.
  - **Deleted while held:** a second process locks a new `.lock` inode while the first still holds the unlinked one (I1). This is pre-existing (`flock` on a path), and no AeroForge code deletes `.lock`.
- **RW18 (H2).** For a symlink to a copy of the real head, a symlink to a missing path, a FIFO, a directory, and a regular file with mode 000:
  - `list_projects` reports `broken` with a reason naming `log.head`, with no `error`, in well under 5 s (FIFO included).
  - `/api/projects`, `/api/projects/demo` and `…/revisions` answer 200.
  - `log_problems` matches the summary.
  - The mode-000 file is reported as "log.head is not a regular file", which is the wrong reason (RW23, cosmetic). It comes from `verify_log`'s catch-all for `OSError`, which is round-6 code that this round now reaches.
- **RW19 (H3).**
  - **No deadlock.** Three processes and two threads each regenerated one report 4 times while three threads listed it continuously. Everything finished, and no listing raised. Same-thread re-entry works. A listing that meets a lock held by another thread waits for it and then answers.
  - **The lock is held for one re-read only.** A healthy listing never takes it: under 1 s while another process holds the lock. A listing with a really damaged report waits behind the holder, and `flock` has no timeout (Info, as expected). Writers hold the lock only for short metadata writes and the swap, so the wait is short in practice.
  - **RW19 itself is fixed:** 0 incomplete rows in 618 and 614 listings over two stress runs, and the round-6 deterministic reproducer passes.
  - **New, RW25 (Info).** In those runs 3 and 6 listings returned **no report at all**. The cause, reproduced deterministically: if `iterdir()` runs between the swap's `out → .old-*` and `.build-* → out`, the report's name is not in the directory, and only hidden names are. The RW19 re-read only covers names that `iterdir` returned. It has existed since the swap (741ed2a). Round 7's text ("vanished … is checked again") claims more than the fix covers. By reading `_report_dir`, a file fetch in the same window answers 404.
- **RW20 (H4).**
  - **Text commands.** The project name was `a\nb\rc\x7f`, then ESC/BEL/C1/RLO, then `\nFAKE  approved`. `list`, `status`, `results`, `check`, `estimate` and `settings` print no raw control byte, `\r` or DEL, and `list` prints exactly one row.
  - **Error path.** A `format_version` holding `\n` and the same control sequences gives one escaped line from `status` (the `project_unreadable` error) and one from `list` (the `error` row).
  - **Bypasses.** Every other print in `cli.py` goes through `_say`. The only exception is `export` to stdout, which writes the payload raw (data, like `cat`).
  - **JSON.** `--json` for `list`/`status`/`results`/`check`/`settings`, and plain `settings`, all parse, and the name round-trips exactly. My expected DEL defect is **wrong**: `json.dumps` escapes DEL as `\u007f` (its ASCII-only set is space to `~`), so `printable` finds nothing to escape in JSON.
- **RW21 routes (H5).** I enumerated every `{project}` route from `/openapi.json` (31 method+path pairs), with valid bodies so that FastAPI validation does not answer first. Three variants: `format_version` = ESC…, `head` = 5, and invalid JSON.
  - All 30 answer **422 `project_unreadable`**, and no response body holds a raw control character.
  - `POST …/experiments` answers 422 `invalid_request`, because it validates its body before `_open`; with a valid body it reaches `_open` (by reading).
  - **New, RW26 (Low, pre-existing).** A `head` that is a string naming no revision passes `_open`'s new type check. Tried: `"zz"`, `"../../x"`, `""`, 64 zeros, and `"a\nb\x1b[2J"`.
    - The listing shows `error: RevisionNotFoundError …`.
    - 9 (64-zero head) to 11 (non-hex head) of 15 GET routes answer **500**: `/model`, `/requirements`, `/history`, `/compare`, `/graph/status`, `/results`, `/compliance`, `/export/model` and `/export/results`, plus `/` and `/runs` for a non-hex head.
    - `RevisionNotFoundError` subclasses `KeyError` and no handler maps it.
    - There is no path traversal (`_REV_ID` guards `_revision_path`), and the exception text is a `repr`, which the log filter also escapes.
    - 66559df behaves the same. A user deleting a revision file reaches this without any crafting.
    - A first draft of this section said "typed errors". My first probe had answered 421 (wrong Host port), so I re-probed before writing it.
- **RW21 log filter (H6).**
  - **Formatting.** Escaping keeps the layout:
    - with uvicorn's `AccessFormatter` (status `int` kept, "404 Not Found" appended);
    - with `%d`, `%.1f` and `None` arguments;
    - with dict arguments;
    - with the colour formatter (uvicorn's `color_message` template, arguments escaped).
  - **Idempotence and tracebacks.** A second filter pass changes nothing. Tracebacks and `stack_info` are escaped.
  - **Live server, with a positive control.** A thread inside a real `aeroforge-server` logs a probe on `uvicorn.error` (an argument, an exception) and on `uvicorn.access` after the server is up. With the filter, nothing raw reaches stdout or stderr. With `_escape_server_logs` disabled, the same run shows raw bytes and a forged line, so the check is sensitive and the filter survives uvicorn's start-up. `Config` is the only `dictConfig`, and the filter is installed once per handler.
  - **Request targets.** The same run sends raw ESC, BEL and C1 bytes in request targets. h11 rejects them ("Invalid HTTP request received."), and a percent-encoded target is logged as sent. With h11, the only HTTP implementation installed (no httptools or zttp), request text reaches the logs only as `str` arguments.
  - **Gaps (Info):**
    - non-`str` arguments and a non-`str` `msg` are not escaped (RW24). No uvicorn call on the h11 path passes request text that way.
    - a traceback keeps its newlines, so an exception message can still start a line of its own, with its controls escaped. This is shown live and documented in the filter's docstring.
    - `aeroforge.*` loggers have no handler in the server and reach `logging.lastResort` without the filter. Their call sites pass project text through `printable` themselves.
- **M1 (H7).** The `[SLJ2016]` entry is byte-identical to `origin/main` (93f4696). `git diff origin/main 3a35833 -- SOURCES.md` is only feat/web's added `[MKC2009]` entry, and no orphaned lines remain.
- **feat/ai-agents (H8).** `feat/ai-agents` is **not on the remote**, so `git ls-remote` has no such head. The local branch is exactly `66559df`. `git merge-tree --write-tree feat/ai-agents 3a35833` exits 0 with no conflicts. Its tree (`18b90f9`) is 3a35833's own tree, because the branch is an ancestor. I did not open the ai-agents worktree, so any uncommitted work there was not checked.
- **Regression (H9).**
  - **e2e** on 47876/47877 (checked free first), with `web/dist` built first: **30 passed, 1 failed** (`workflow.spec.ts:57`, C22, pre-existing), **1 skipped**. This is the same as rounds 6 and 7.
  - **Gate:** see §16.5.
- **Seen in passing (Info, cosmetic).** At start-up the server prints an unloadable `project.json` as "event log integrity check failed: ProjectUnreadableError …" (escaped). The text is right, but the label is wrong.

### 16.3 Pass/fail against the expectations

| # | Item | Result | Note |
|---|---|---|---|
| H1 | RW17 | **PASS**; RW22 (Info) and I1 (Info, pre-existing) as expected | the write 500 is on every write route |
| H2 | RW18 | **PASS**; RW23 (Info) as expected | FIFO never blocks |
| H3 | RW19 | **PASS** (no deadlock; 0 incomplete); **RW25** new (Info) | the lock-wait Info as expected |
| H4 | RW20 | **PASS** | my DEL expectation was wrong: `json.dumps` escapes DEL |
| H5 | RW21 routes | **PASS** (30/30 + experiments by reading); **RW26** (Low) as risked | a well-typed, dangling `head` still gives 500 on 9–11 GET routes |
| H6 | RW21 filter | **PASS**; RW24 and two other gaps (Info) as expected | live positive control proves it is active |
| H7 | M1 | **PASS** | byte-identical to main |
| H8 | ai-agents | **PASS** (no conflicts) | branch is local-only, at 66559df |
| H9 | regression | **PASS** | e2e 30/1 (C22)/1; gate below |

### 16.4 Defects (this round)

No Critical, High or Medium defect is open in #28 at 3a35833. RW17, RW18, RW20, RW21 (for a `project.json` that does not load) and M1 are fixed, and RW19's "incomplete" is fixed. One Low, RW26, is pre-existing and in RW21's class; the rest are Info.

| ID | Severity | Origin | Where | What | Fix (suggested) |
|---|---|---|---|---|---|
| RW26 | **Low** | Pre-existing; RW21's type check does not cover it | `service._open`; `store.RevisionNotFoundError` (a `KeyError`) unmapped in `app.py` | A `project.json` whose `head` is a string naming no revision (crafted, or a deleted revision file): 9–11 GET routes answer 500. No traversal, and the logged text is a `repr` and filtered. `test_h5_rw26_…` | In `_open`, require `head` to be `None` or an existing revision id (`_REV_ID` plus file), else `ProjectUnreadableError`; or map `RevisionNotFoundError` to 404/422 |
| RW25 | Info | Pre-existing since 741ed2a's swap; the RW19 fix does not cover it | `report.list_reports` | A listing whose `iterdir()` falls between `out → .old-*` and `.build-* → out` leaves the report out (3/618 and 6/614 listings under stress), and a file fetch in that window answers 404. Deterministic reproducer: `test_h3_rw25_…` | If `iterdir` shows `.old-<id>-*` without `<id>`, re-list under the lock (or list under the lock whenever a `.old-*` exists) |
| RW22 | Info | Exposed by RW17 (intended refusal) | write routes; `fsutil.ProjectLock` | A write to a project whose `.lock` is not a regular file answers 500 (unhandled `OSError`); its traceback is logged escaped | Map `OSError` from the lock to a typed error, e.g. 409/422 `project_locked` or `project_unwritable` |
| RW23 | Info | Round-6 `verify_log` text, now reached | `store.verify_log` | A regular `log.head` with mode 000 is reported "not a regular file" | Distinguish `PermissionError` ("log.head is not readable") |
| RW24 | Info | New in 3a35833 (`PrintableLogFilter`) | `textsafe.PrintableLogFilter` | Non-`str` arguments and a non-`str` `msg` are passed raw. No uvicorn/h11 call uses them with request text today | Escape `str(a)` for arguments that are not `int`/`float`/`bool`/`None`; escape `str(msg)` when `msg` is not a `str` |
| I1 | Info | Pre-existing (`flock` on a path) | `fsutil.ProjectLock` | A `.lock` unlinked while held lets another process lock a new inode at the same time; nothing in AeroForge unlinks it | Optional: after `flock`, check that `fstat(fd)` and `lstat(.lock)` name the same inode, retry if not |

Also Info, without tests: a traceback keeps its newlines; `aeroforge.*` loggers bypass the filter (their call sites escape); the start-up label "event log integrity check failed" is used for an unloadable `project.json`.

### 16.5 Gate

I ran `bash scripts/check.sh` (full, under the host's shared CPU-job limit) with `web/dist` built, at `e87c375`: 3a35833 plus my expectations and tests, before RW26 was found. I waited for it to finish: **All checks passed, exit 0.**

It covered:
- cargo fmt and clippy;
- cargo test: **356 passed, 0 failed, 3 ignored**;
- `uv sync` and ruff;
- web `npm ci`, typecheck, lint and unit tests (**209 passed**);
- pytest: **1938 passed, 2 skipped, 5 xfailed** in 196 s:
  - 1938 is the implementer's 1911 plus my 27 passing tests;
  - the 5 xfails are my strict xfails RW22, RW23, RW24, RW25 and I1;
- cargo-deny, Python licences, **notices up to date**, and pip-audit ("No known vulnerabilities found");
- API types, npm licences and the web build.

**After the gate**, only one test changed: the RW26 strict xfail (`test_h5_rw26_…`, 4 cases) was added to `tests/verify_web_r7.py`. I did not re-run the full gate for it. Instead:
- the file was re-run: 27 passed, 9 xfailed;
- with `--runxfail` the 4 RW26 cases fail, with 500s in the assertion;
- `ruff check` passes.

### 16.6 Merge recommendation

**Merge #28 at 3a35833.** Nothing above Low is open, and the one Low (RW26) is pre-existing:
- **Fixed and verified adversarially:**
  - RW17: every `.lock` kind, a swap race, real processes;
  - RW18: every `log.head` kind, FIFO included, no 500;
  - RW19: no deadlock, no false "incomplete";
  - RW20: every CLI text path, JSON round-trips;
  - RW21: all 31 project routes, and the filter live with a positive control;
  - M1.
- **e2e matches the baseline**, and the feat/ai-agents merge is clean.

**RW26 (Low)** is pre-existing (66559df behaves the same) and needs a damaged project folder. Its traceback text is a `repr` and is filtered, so no log injection. It should be fixed right after the merge (a few lines in `_open`), as RW21 was. RW22 to RW25 and I1 are Info: each needs a crafted or same-user project folder, or is cosmetic and transient, so they can be follow-ups. Of those, RW25 is the only one with user-visible effect: a report missing from one listing while it is being regenerated.

### 16.7 Process hygiene

- **Environment:**
  - a fresh `uv sync --all-extras --all-groups`, `npm ci` and `npm run build` in this worktree, with nothing copied;
  - `.venv/bin/pytest` points into this worktree.
- **Ports and processes:**
  - the live tests used the first free port in 47870–47879, and e2e used 47876/47877, all checked free first;
  - 47610/47611 were never bound;
  - every server I started was stopped in `finally` or by Playwright;
  - afterwards `lsof -iTCP:47870-47879 -sTCP:LISTEN` is empty.
- **CPU:** every pytest, build, e2e and gate run was made under the host's shared CPU-job limit.
- **Probe scratch files:** my ad-hoc probes left five `tmp*` directories at the worktree root (`mkdtemp(dir=".")`). They were mine; I removed them before the gate, and none was committed.
- **No side effects elsewhere:** no sudo, nothing installed globally, no other worktree or container touched, and the ai-agents worktree was not opened. The local-only state files were read only.
- **Probe slip:** one later probe (RW26) again used `mkdtemp(dir=".")` while the gate ran, putting a `tmp*` directory at the worktree root for a few seconds. That root is outside `ruff`'s and pytest's paths. I removed it, and `git status` was clean.
- **What changed:** this report (§16) and `tests/verify_web_r7.py`. The implementation is unchanged.

## 17. Implementer resolution of round 7 (RW22–RW26)

- Implementer, not the verifier. Branch `feat/web` at 3a35833 plus `verify/web-r7` (25a7586,
  merged). New tests: `tests/test_web_r8_fixes.py` (15, in-process).
- Verifier tests:
  - the strict-xfail markers of RW22, RW23, RW24, RW25 and RW26 (×4) were removed, and their
    bodies are unchanged;
  - **I1 is not fixed** (not in this round's list) and keeps its strict xfail;
  - **one assertion changed** (below).

| ID | Fix | Verifier test | Own tests |
|---|---|---|---|
| RW26 (Low) | `_open` gains `need_head` (default True). With it, a `head` that is not a 64-hex id with a revision file gives `ProjectUnreadableError` (422 `project_unreadable`). The message is fixed text and never echoes the head. The four uses that do not need the head pass `need_head=False`: list revisions, list reports, read a report file, and `PUT …/head`. The last of these is the repair, since `set_head` already accepts a dangling head as the expected value. Defence in depth: `app.py` maps any `RevisionNotFoundError` to 404 `not_found` with the escaped text, and the CLI prints one line. | `test_h5_rw26_dangling_head_is_never_a_500` ×4 passes | 5 heads (including control characters) → 422, revisions and reports 200, the listing shows `error`, `PUT …/head` repairs it; the global 404 handler with escaped text |
| RW22 | `ProjectLock` raises `LockFileError` (an `OSError` subclass, so "report only" callers are unchanged) when `.lock` cannot be opened as a regular file. `app.py` maps it to 409 `project_unwritable`, with no path in the message, and the CLI prints one line and exits 2. | `test_h1_rw22_…` passes | the error type, the API 409 with reads still 200, the CLI's one line |
| RW23 | `verify_log` reports a `PermissionError` as "log.jsonl/log.head is not readable (permission denied)". | `test_h2_rw23_…` passes | both files, and the verdict returns to `ok` once readable |
| RW24 | `PrintableLogFilter` replaces every argument that is not `None`/`bool`/`int`/`float` with its escaped `str()`, and escapes a non-`str` message. Numbers keep `%d`/`%f`. | `test_h6_rw24_…` passes | an exception, a `Path`, an object, `bytes` with `%r`; numbers; a non-`str` message; dict arguments |
| RW25 (Info, fixed) | If `iterdir()` shows a `.old-*` name, `list_reports` lists the whole directory under the project lock, which the swap holds. Without the lock (for example a planted `.lock`) the lock-free answer stands. A `.old-*` left by a crash only makes listings take the lock until the next regeneration cleans it. | `test_h3_rw25_…` passes | a crash-left `.old-*` with and without a usable lock |

**Verifier test changed (RW22 retarget).** `test_h6_live_server_logs_are_escaped_and_the_filter_survives_startup`
asserted `codes == {"crafted": 422, "locked-write": 500}`. It used RW22's 500 to make uvicorn
log a traceback. Fixing RW22 as `test_h1_rw22_…` requires (no 500 for the same request)
contradicts that assertion, so no implementation can satisfy both.
- **Changed:** `500` → `409` in that one assertion, marked `RW22 retarget (implementer, §17)`.
- **Unchanged:** every other assertion. The test still asserts
  `b"Traceback (most recent call last)" in blob`, which now holds through the in-server probe's
  `err.exception("PROBE traceback")`, and that check also runs in the control case.
- **The verifier should confirm this retarget.**

Docs: docs/api.md (409 `project_unwritable`; dangling `head` under 422), docs/modules/service.md.

## 18. Verifier re-check of round 8 (RW22–RW26, the RW22 retarget) at 1d68808

- I am an independent verifier, not the implementer. Branch `verify/web-r8`, worktree
  `.worktrees/recheck-web8`, at `feat/web` `1d68808`. Scope: `git diff 25a7586 1d68808`.
  2026-12-10, macOS 27.2 arm64 (APFS).
- Environment: this worktree's own `.venv` (`uv sync --locked --all-extras --all-groups`;
  `.venv/bin/pytest` points into this worktree) and `node_modules` (`npm ci`). Nothing was copied.
- New tests go in `tests/verify_web_r8.py`. Every open defect gets a strict xfail naming its ID.
- Live servers and e2e use ports in 47880–47889, checked free first; 47610/47611 are never bound.
- Every CPU-heavy command runs under the host's shared CPU-job limit.

### 18.1 Expectations (written and committed before running anything)

These come from reading the diff, `ProjectLock`, `Project.set_head`/`_revision_path`/`_read_revision_doc`,
`service._open`/`_resolve`/`list_projects`, `report.list_reports`, `textsafe.PrintableLogFilter`,
`mcp/server.py` and `service/tools.py`, `cli.main`'s handlers, §16 and §17, and the PR's "Round 8"
section.

| # | Item | Expectation |
|---|---|---|
| E1 | RW22 retarget | **Legitimate.** RW22's own test forbids a 500 for the same request, so the old `== 500` could not hold together with that test. The retargeted test still proves its title: the probe's `err.exception` runs after start-up and carries ESC/BEL/C1/RLO, and the control case shows raw bytes. **What it lost:** it no longer drives a real request-triggered unhandled exception through uvicorn's own "Exception in ASGI application" logging, which is the path by which project text actually reaches a traceback. Its docstring and the `# the 500 was logged` comment are now stale. **Plan:** add a live replacement in which the server process makes one route raise an exception carrying controls, so that a real request is a real 500. The filtered case must be escaped and the control case must be raw. |
| E2 | RW26 `_open` | **PASS** for the heads `_open` checks: empty, control characters, a 63/65-char or uppercase hex string, `../` traversal, 10 kB, unicode (Arabic-Indic digits and fullwidth hex do not match `[0-9a-f]`), a 64-hex id with a trailing `\n` (`\Z`, not `$`), a valid-looking 64-hex id with no file, a deleted revision file, and a `revisions/<head>.json` that is a directory. Every non-allowed `{project}` route answers 422 `project_unreadable` with no head echo, and the four allowed endpoints answer 200. **Risks (expected defects):** (a) a head naming a revision file that exists but is **truncated, corrupt or not its hash** passes `_open` (`is_file` only), so `/model`, `/history` and similar routes answer **500** (`JSONDecodeError` or `RuntimeError` "failed its integrity check"), and `list_revisions` (an allowed endpoint) answers 500 for **any** corrupt revision file; (b) `PUT …/head {"revision": "head"}` on a dangling head resolves to the dangling head and answers the new 404 handler, which **echoes the head** (escaped, at most 200 characters); (c) **`PUT …/head` can write a dangling head:** `_resolve`'s prefix glob and `set_head`'s `must_exist` (`exists()`) accept a `revisions/<id>.json` that is a directory, so a prefix makes the project unreadable again. |
| E3 | RW26 MCP | Every project tool answers a typed `project_unreadable` error with no head in the text, because `gateway.call` → service → `_open`. No tool uses `need_head=False`. |
| E4 | RW26 CLI | Every project command prints one escaped line and exits 2. |
| E5 | RW22 | **PASS** for API writes with a `.lock` that is a symlink, a FIFO or a directory, or that has mode 000, or for a write in a read-only project directory with no `.lock`: 409 `project_unwritable` with no path, and reads 200. The CLI exits 2 with one line. **Risks:** (a) `LockFileError(errno, …)` is a plain `OSError` subclass and not `PermissionError`/`FileNotFoundError`, so any `except PermissionError`/`FileNotFoundError` around a lock changes meaning; grep shows none around `ProjectLock`, so I expect no change. (b) **MCP** write tools (`propose_change`, `generate_report`, `run_analyses`) catch only `ServiceError`, so a planted `.lock` gives `{"code": "internal", "message": "LockFileError: …"}`, which is not a typed refusal, and logs a traceback on stderr with no filter. (c) A `flock` failure (e.g. ENOLCK) or an ENOSPC when creating `.lock` is or is not a `LockFileError` depending on where it is raised: `open` errors are, `flock` errors are not (→ 500). (d) A read-only project directory whose `.lock` already exists locks fine, and the write itself then fails with `PermissionError` → **500**. |
| E6 | RW23 | **PASS**: mode 000 on `log.jsonl` or `log.head` reports "not readable (permission denied)", and restoring the mode gives `ok` in a fresh listing and in the same service, because the stamp cache keys on mode via `("not regular", …, st_mode, …)` for the head. **Risk:** for `log.jsonl`, the stamp has no `st_mode`, so a `chmod` that changes nothing else might keep a stale `broken` verdict in a long-lived service until another change (ctime changes on chmod, so I expect no staleness). |
| E7 | RW24 | Strings, exceptions, paths, objects and bytes are escaped. **Expected defects:** (a) an argument whose `__str__` raises, or returns a non-`str`, now raises **out of the `logger.*()` call** into the caller, because `Handler.filter` is not wrapped by `handleError`. Before round 8 the same record failed inside `emit`, which logging contains. (b) A numeric type that is not a Python `int`/`float` subclass (`numpy.int64`, `Decimal`, `Fraction`) is turned into `str`, so `%d` fails ("--- Logging error ---") and the message is lost. Mismatched `%` arguments are contained by `handleError` as before. Applying the filter twice should change nothing. |
| E8 | RW25 | **PASS**: no listing during concurrent regenerations misses or tears a report (0 in N). The `.old-*` path runs under the lock, and an unusable lock (planted `.lock`) falls back to the lock-free answer without raising. **Risk:** a crash-left `.old-*` makes every listing take the lock, so a listing waits behind any writer (no timeout). |
| E9 | I1 | Still a strict xfail; it passes as xfailed, and `--runxfail` fails it. |
| E10 | Regression | The gate passes with nothing loosened. The round-7 file passes with only the 500→409 change, and the strict xfails are I1 plus my new ones. e2e: 30 passed, 1 failed (`workflow.spec.ts:57`, C22: no analyses plugin in the e2e fixture), 1 skipped. |

### 18.2 Results

`tests/verify_web_r8.py`: **57 passed, 23 xfailed** (strict). The xfails are RW27 ×8, RW28, RW29 ×3, RW30 ×4, RW31 ×2, RW32 ×2, RW33, RW34, RW35 and RW36.
- With `--runxfail`, each of the 23 fails with the defect its reason names.
- **Mutation check.** I reverted each round-8 fix in turn and ran the matching tests. Each reversion was caught: the `need_head` check, the `LockFileError` handler, `_arg`, RW23's `PermissionError` branch, and RW25's `.old-*` lock path. The code was restored with `git checkout` after each one.
- `tests/verify_web_r7.py` + `tests/test_web_r8_fixes.py`: **50 passed, 1 xfailed (I1)**.

**E1, the RW22 retarget.**
- **Is it legitimate? Yes.** `test_h1_rw22_…` requires that the planted-`.lock` write is not a 500. The live test asserted that the same request *is* a 500, so no implementation could pass both. Changing `500` to `409` is the only consistent reading. It did not loosen anything: the new value is stricter, a specific typed code, and I re-ran the test against 1d68808.
- **Does the test still prove what it was written for? Mostly.**
  - It still shows that the filter survives uvicorn's start-up: the probe logs after the port answers, and the control run shows raw bytes. It still shows that tracebacks carrying ESC, BEL, C1 and RLO are escaped, through the probe's `err.exception`.
  - It **no longer** drives a real request-triggered unhandled exception through uvicorn's own `"Exception in ASGI application"` call. That call is how project text actually reaches a traceback in production.
  - Its docstring ("a write answers 500") and the `# the 500 was logged` comment had become wrong. I corrected both; only comments changed.
- **Replacement: `test_e1_live_request_500_traceback_is_escaped`** (filter and control-no-filter).
  - A live `aeroforge-server` subprocess replaces `AeroForgeService.open_project` with a function that raises `RuntimeError("UNHANDLED project text\nFORGED LINE " + ESC/BEL/C1/RLO + project id)`. A real `GET /api/projects/demo` then answers 500, and uvicorn logs the traceback itself.
  - **With the filter:** no raw byte, and `FORGED LINE \x1b]0;owned…` is escaped.
  - **Without it:** raw bytes. So the check is sensitive.
  - The same run asserts the planted-`.lock` write is **409 `project_unwritable`**, and that nothing was created at the symlink's target.
  - Both cases pass.

**E2, RW26 (the dangling head), API.**
- **`_open` holds for every head it is meant to catch** (`test_e2_rw26_every_route_refuses_…`, 14 kinds). The kinds:
  - empty; control characters and RLO, with a newline;
  - 64 zeros (a valid-looking id); 63 and 65 hex characters; upper-case;
  - a valid id plus `\n`, which `\Z` rejects (`$` would accept it);
  - `../../../../etc/passwd`; `../revisions/<id>`;
  - 100 kB; 64 Arabic-Indic digits; 64 full-width `ａ`;
  - the revision file deleted; the revision file a dangling symlink.
- **Each kind is swept over every `{project}` route in `/openapi.json`, except `PUT …/head`.** That route is tested on its own, because sending it mid-sweep repairs the project: my first sweep showed exactly that artefact. Results:
  - **26 routes** answer 422 `project_unreadable`;
  - `POST …/experiments` answers 422 `invalid_request` (it validates its body first);
  - the allowed reports list and report-file endpoints answer 200;
  - no response is a 500 or a 421, none echoes the marker inside the head, and none holds a raw control character.
- **The revision list** answers 200, except for a dangling symlink, where `store.revisions()` gives a typed 404 `not_found` (Info).
- **The listing** shows `error: ProjectUnreadableError … head names no revision`, without echoing the head.
- **The repair works.** `PUT …/head` to a good revision answers 200 for all 7 dangling kinds tried. Afterwards `/`, `/model`, `/history`, `/results` and `/compliance` answer 200, the last log event is `head_moved`, and the log verifies.
- **Bad references are refused.** 14 bad `revision` values (empty, `zz`, 64 zeros, an unmatched prefix, traversal, 100 kB, controls, Arabic digits, id + `\n`, upper case, `null`, a number, a list, an object) each answer 4xx, with no raw characters. The dangling head stays as it was.
- **Where it does not hold:**
  - **RW27:** the revision file *exists* but is truncated, empty or not its own hash. `_open` checks only `is_file()`.
    - **18 routes answer 500**, `GET …/revisions` and `PUT …/head` among them, and the listing says `ok`.
    - One corrupt or directory revision file that is *not* the head is enough to make `GET …/revisions` a 500. That is the list a repair needs.
    - A `PUT …/head` to another revision whose id is known still repairs it (200).
  - **RW28:** a FIFO named like a revision makes `GET …/revisions` block indefinitely (more than 20 s in a subprocess). It hangs even with a healthy head, because `revisions()` → `read_bytes()` uses no `open_regular`. Each such request holds a worker thread.
  - **RW29:** the repair path **can write an unreadable head.**
    - `_resolve`'s prefix glob matches a directory or FIFO named `<hex>.json`, and `set_head`'s `must_exist` uses `exists()`.
    - So `PUT …/head {"revision": "dddddddddd"}` moves the head to a directory (then answers 500) or to a FIFO (then hangs), and a prefix of a truncated revision moves the head to it (500).
    - The head is written before the response fails, and the project is unreadable afterwards.
  - **RW34 (Info):** `PUT …/head {"revision": "head"}` on a dangling head resolves to that head. The new 404 handler then echoes it: `revision not found: QQHEADQQ\x0a\x1b[2J`, escaped and cut to 200 characters. `_open`'s own message never echoes it.

**E3, MCP.**
- With a dangling head (control characters, 64 zeros, 100 kB), all **13 project tools** answer `project_unreadable`, with no echo and no raw characters. `list_projects` works. That is a **PASS**.
- With a truncated head revision, 13 tools answer `{"code": "internal", "message": "JSONDecodeError: …"}`, and each logs a traceback (RW27).
- With a planted `.lock`, `propose_change` and `generate_report` answer `internal` `LockFileError: [Errno 62] …: '.lock'` and log a traceback (**RW33**). The 409 exists only in `app.py`, and MCP catches only `ServiceError`. `run_analyses` starts a job, which then fails with the same text.

**E4, CLI.**
- **Dangling head:** `status`, `results`, `check`, `estimate`, `report`, `export`, `run`, `diff` and `approve` each print one escaped `project_unreadable` line and exit 2, with no echo (**PASS**).
- **RW27:** a truncated head revision makes every command exit 1 with a ~25-line `JSONDecodeError` traceback.
- **RW35 (Info, pre-existing):** `aeroforge list` prints an unreadable project as `demo  head=None (None)`, dropping its `error`, so it looks like an empty project.
- **Planted `.lock`** (symlink, directory, mode 000): `report` and `approve` print one line, `aeroforge: project_unwritable: … .lock is unusable (…)`, and exit 2, with no path. Reads exit 0 (**PASS**). `run` reports `run failed: LockFileError: … '.lock'` and exits 1 (the run-failure code).
- **No CLI command moves the head**, so repair is through the API/UI only. That is not a defect, but the `_open` message points at `PUT /api/…`.

**E5, RW22.**
- **Every failure to *open* `.lock` answers 409 `project_unwritable` with no path, and reads stay 200** (`test_e5_rw22_…`, 10 kinds). The kinds: a symlink, a FIFO, a directory, a directory with mode 555, mode 000, mode 444, a read-only project directory without `.lock`, and ENOSPC, EIO and EACCES (simulated in `open_regular` with a fake absolute path, which never appears).
- The routes are `POST …/revisions`, `POST …/changes`, `PUT …/head`, `…/approve` and `PUT …/graph`.
- `project.json` and `log.jsonl` are byte-identical afterwards.
- `LockFileError` keeps `errno` and `filename='.lock'` and is an `OSError`. Every `except OSError` site around the lock keeps its "report only" behaviour:
  - `log_integrity` returns the lock-free answer (tested);
  - `_recover_log_if_needed` logs "skipped" (seen);
  - `list_reports` falls back (E8).
- No site catches `PermissionError`/`FileNotFoundError` around `ProjectLock`, so the new type changes nothing there (grep).
- **RW31 (Low, pre-existing):**
  - In a **read-only project directory whose `.lock` already exists**, the lock succeeds. Every write then fails in `atomic_write`'s temporary file with `PermissionError`, giving **500** on all 5 routes.
  - `PUT …/graph` in a read-only directory without `.lock` also fails there first (500).
  - An `flock` failure (simulated ENOLCK, as on some network file systems) is a plain `OSError`, giving 500.
  - A report job in a read-only directory fails with `PermissionError: … '<absolute path>'` in its `error` field.

**E6, RW23.**
- **PASS.** With mode 000 on `log.jsonl`, `log.head` or both, the listing reports "`<file>` is not readable (permission denied)", both from the long-lived service (cached) and from a fresh one, and `log_problems()` agrees.
- Restoring the mode gives `ok` and no problems **in the same service** (the stamp changes with ctime). Reads answer 200 throughout.
- **RW32 (Low, pre-existing):**
  - A write whose log append fails answers 500 but has **already taken effect without a log record**. The cause is either an unreadable `log.head` or `log.jsonl`, or **ENOSPC** in `append_line`.
  - `PUT …/head` moves the head, and `POST …/changes` writes a revision and moves the head. No event is added, and `log_integrity` still says `ok`.
  - The cause is `_set_head`, which writes `project.json` before `_log`.
  - The hash-chained log is the provenance record, and a full disk is enough to reach this.

**E7, RW24.**
- **PASS** for escaping. `ValueError`, `Path`, `bytes`, an object, a list, a dict, a tuple and a string with `\r\n` all come out as one line with nothing raw, and logging reports no error.
- `%d`, `%.1f`, `%x`, `%c`, `None` and `True` keep their formats. The filter is idempotent. Mismatched `%` arguments are still contained by logging ("--- Logging error ---"), as before.
- **RW30 (Info, new in round 8):**
  - The filter now calls `str()` itself, so an argument whose `__str__` raises (or returns a non-`str`) makes **`logger.warning()` raise into its caller**. `Handler.filter` is not covered by `handleError`; without the filter, logging contains it.
  - `numpy.int64`, `Decimal` and `Fraction` are not `int`/`float`, so they become strings and `%d`/`%f` **lose the whole message**.
  - An `int` subclass with its own `__str__` passes through raw.
  - The filter is only on uvicorn's handlers, whose call sites pass `str`/`int`, so none of this is reachable today.

**E8, RW25.**
- **PASS** for the case it fixes:
  - **Processes:** 2 processes regenerated one report 1,679 times while 2 processes listed it **183,550** times, with **0** missed and 0 torn.
  - **Threads:** `test_e8_rw25_…` runs 8 s of the same with threads, with 0 missed. It fails when the `.old-*` lock path is removed (mutation).
  - **Lock unavailable:** a crash-left `.old-*` with a planted `.lock` lists the report at once, without raising, through both the service and the API.
- **RW36 (Info):** with **600** other reports in `reports/`, the same race missed the report in **80 of 2,397** listings. The cause is that APFS `readdir` is not atomic for large directories.
  - A minimal reproducer renames one entry back and forth while listing. In a 600-entry directory, a listing saw **neither name in 19,153 of 39,458** listings. In an empty directory it was 0 of 371,972.
  - So the `.old-*` trigger never fires.
  - `test_e8_rw36_…` reproduces it deterministically: a real rename and back, inside the first `iterdir`.
  - Suggested fix: compare `reports/`'s `st_mtime_ns`/`st_ctime_ns` before and after `iterdir`, and re-list under the lock if it changed.

**E9, I1.** **PASS.** I1 is still a strict xfail: it is reported xfailed in the r7 run, and the gate counts it.

**E10, regression.**
- **e2e** ran on 47886/47887 (checked free first; `npm run e2e`, which builds `web/dist`). It did **not** match the 30/1/1 baseline, because of **RW37**:
  - **Run 1** (load about 8–10): 28 passed, **3 failed**, 1 skipped. The failures were `workflow.spec.ts` (C22, at line 57), **V9** (`verify_web.spec.ts:216`) and **L2** (`layout.spec.ts:102`, served).
  - **Run 2** (my RW37 spec added): 30 passed (the RW37 expected failure counted as a pass), **2 failed**, 1 skipped. The failures were C22 and **`verify_web.spec.ts:75`**. V9 and L2 passed.
  - **Every extra failure is the same pre-existing UI defect (RW37).** `NewProjectDialog.onFile` reads `name` from the render in which the file was chosen. After `await f.text()` it calls `if (!name && n) setName(n)`, which replaces a name typed in the meantime with the model's `meta.name`.
  - The error contexts show it:
    - V9's project was created as "TEST-ONLY straight-wing fixture", not "verify rev count";
    - L2's dialog stayed open with `project 'test-only-straight-wing-fixture' already exists`;
    - run 2's `:75` created another "TEST-ONLY…" project instead of the XSS-named one.
  - Under load the file read finishes after Playwright's `fill`, so which spec fails depends on timing. Round 8 changed no `web/` file, so this is pre-existing.
  - **Deterministic reproducer:** `web/e2e/verify_web_r8.spec.ts` delays `File.prototype.text` by 1.5 s and asserts the typed name survives. It is strict (`test.fail()`). With the one-line fix `setName((cur) => cur || n)` Playwright reports "Expected to fail, but passed", so the test is sensitive. The source was restored.
- **C22 (`workflow.spec.ts:57`) is a genuine fixture limitation, not a masked defect.**
  - Its project is created and listed: line 52's `expect(pid)` passes.
  - Line 57 waits for a graph node. feat/web has no `aeroforge.analyses` package (it is on `feat/analyses`), no `aeroforge.plugins` entry point is installed, and `list_node_types()` is empty in this environment. `plugins._discover_analyses` skips the absent package by design.
  - So the auto-template graph has no nodes, and the spec cannot pass until the analyses code is on the branch. That happens through the merge chain.
- **Gate:** see §18.5.

### 18.3 Pass/fail against the expectations

| # | Item | Result | Note |
|---|---|---|---|
| E1 | RW22 retarget | **PASS, legitimate**; coverage gap closed | the replacement live test drives uvicorn's own exception log |
| E2 | RW26 `_open` + repair | **PASS** for all 14 dangling kinds and the repair; **RW27, RW28, RW29** (Low), **RW34** (Info) | (a), (b), (c) risks confirmed, plus the FIFO hang |
| E3 | RW26 MCP | **PASS** (dangling); RW27 on MCP | no echo |
| E4 | RW26 CLI | **PASS** (dangling, one line, exit 2); RW27 on the CLI; **RW35** (Info) | no CLI repair path |
| E5 | RW22 | **PASS** for every lock-open failure (10 kinds); **RW31** (Low), **RW33** (Info) | (b), (c), (d) risks confirmed |
| E6 | RW23 | **PASS**, recovery included; **RW32** (Low) | no stale cache |
| E7 | RW24 | **PASS** for escaping; **RW30** (Info) | (a), (b) confirmed, plus the int-subclass bypass |
| E8 | RW25 | **PASS** (0/183,550); **RW36** (Info) for large directories | fallback works |
| E9 | I1 | **PASS** (strict xfail) | |
| E10 | regression | gate **PASS** (§18.5); e2e **not** at the 30/1/1 baseline: 1–2 extra failures per run, all **RW37** (pre-existing, timing-dependent); C22 is a genuine fixture limitation | strict e2e reproducer added |

### 18.4 Defects (this round)

No Critical, High or Medium defect is open. **RW22, RW23, RW24 and RW26 are fixed as specified.** RW37 is a pre-existing UI defect that the e2e runs exposed. RW25 is fixed for normal directories. The new findings:
- RW30, RW34, RW36 and part of RW29 come from round-8 code or claims;
- the rest are pre-existing, and the round's new paths reach them.

| ID | Severity | Origin | Where | What | Fix (suggested) | Test |
|---|---|---|---|---|---|---|
| RW27 | **Low** | Pre-existing; RW26's check covers the name, not the content | `service._open` (`is_file` only); `store._read_revision_doc`/`revisions()` | A head revision file that is truncated, empty or not its hash: 18 API routes answer 500 (`GET …/revisions` and `PUT …/head` among them), 13 MCP tools answer `internal`, and every CLI command prints a traceback. One corrupt or directory revision file makes `GET …/revisions` a 500. The listing says `ok`. | Map `json.JSONDecodeError`/the integrity `RuntimeError`/`IsADirectoryError` from revision reads to `ProjectUnreadableError` (422), and in `revisions()` skip and report unreadable files rather than raising | `test_e2_rw27_…` ×5, `test_e3_rw27_…`, `test_e4_rw27_…` |
| RW28 | **Low** | Pre-existing (RW18's class, for revisions) | `store._read_revision_doc` (`read_bytes`) | A FIFO `revisions/<hex>.json` makes `GET …/revisions` block indefinitely, even with a healthy head, holding a worker thread per request | Read revisions with `open_regular` (`O_NOFOLLOW`, `O_NONBLOCK`, regular-file check) | `test_e2_rw28_…` |
| RW29 | **Low** | Round 8 made `PUT …/head` the repair; `_resolve`/`set_head` are older | `service._resolve` (prefix glob), `Project.set_head` (`exists()`) | `PUT …/head` can write a head naming a directory, a FIFO or a corrupt revision. It writes `project.json`, then answers 500 or hangs, and the project becomes unreadable | Resolve only regular files whose content verifies; read and verify the target revision before `_set_head`, under the lock | `test_e2_rw29_…` ×3 |
| RW31 | **Low** | Pre-existing; outside RW22's open-only mapping | `fsutil.atomic_write` in a read-only directory; `ProjectLock`'s `flock` | A read-only project directory whose `.lock` exists, `PUT …/graph` in one without it, or an `flock` failure: writes answer 500, not 409. A report job's `error` carries the absolute path | Map `PermissionError`/`EROFS` from project writes, and `OSError` from `flock`, to `ProjectUnwritableError` | `test_e5_rw31_…` ×2 |
| RW32 | **Low** | Pre-existing | `Project._set_head` (and `commit`): `project.json` is written before `_log` | If the log append fails (unreadable `log.head`/`log.jsonl`, or ENOSPC), the write answers 500 but has moved the head or written the revision, with no log event, and the log still verifies `ok` | Append the log record first, or roll `project.json` back when `_log` fails | `test_e6_rw32_…` ×2 |
| RW30 | Info | New in 1d68808 (`PrintableLogFilter._arg`) | `textsafe.PrintableLogFilter` | A raising or non-`str` `__str__` raises out of the logging call. `numpy.int64`/`Decimal` lose `%d` messages. An `int` subclass's `__str__` passes raw. Not reachable from uvicorn's call sites | Wrap the `str()` in `try/except` (falling back to `repr`/a placeholder); keep `numbers.Number` as is; escape the `str()` of `int`/`float` subclasses that override `__str__` | `test_e7_rw30_…` ×4 |
| RW33 | Info | RW22 covers the API and CLI, not MCP | `mcp/server.py` `call_tool` | A planted `.lock`: `propose_change`/`generate_report` answer `internal` `LockFileError …` and log a traceback, instead of `project_unwritable` | Map `LockFileError` (and RW27's errors) to typed MCP errors, as `app.py` does | `test_e3_rw33_…` |
| RW34 | Info | New in 1d68808 (the 404 handler) | `app._revision_error` | `PUT …/head {"revision":"head"}` on a dangling head echoes the head, escaped and at most 200 characters | Refuse `"head"` as a target when the head is not a revision, or use fixed text | `test_e2_rw34_…` |
| RW35 | Info | Pre-existing | `cli.main` `list` | `aeroforge list` prints an unreadable project as `head=None (None)` and drops its `error` | Print the `error` field for error rows | `test_e4_rw35_…` |
| RW36 | Info | The RW25 fix is incomplete | `report.list_reports` | In a large `reports/` (600 entries) a listing during a swap misses the report in 80/2,397, because APFS `readdir` can miss a renamed entry under both names, so no `.old-*` is seen | Re-list under the lock if `reports/`'s mtime/ctime changed across the `iterdir` | `test_e8_rw36_…` |
| RW37 | **Low** | Pre-existing (web; round 8 changed no `web/` file) | `web/src/components/NewProjectDialog.tsx` `onFile` (stale closure over `name`) | A project name typed while the chosen model file is still being read is replaced by the model's `meta.name`. The project is created under the wrong name, or refused as "already exists". It makes the e2e suite fail one or two specs per run under load (V9, L2, `verify_web:75`) | `if (n) setName((cur) => cur \|\| n)` | `web/e2e/verify_web_r8.spec.ts` (`test.fail`) |
| I1 | Info | Pre-existing | `fsutil.ProjectLock` | unchanged (round 7) | unchanged | `test_h1_i1_…` (r7) |

### 18.5 Gate

I ran `bash scripts/check.sh` (full, under the host's shared CPU-job limit) at `af82f52`: 1d68808 plus my expectations, tests and e2e reproducer. I waited for it to finish.

- **First run: exit 1, for environmental reasons only.** `tests/verify_web_recheck_live.py` gave 1 failed (C18) and 4 setup errors (C17), all on port 47720.
  - The file picks a free port in 47720–47739, but another session's server took 47720 between the check and the bind ("127.0.0.1:47720 is already in use by another listener").
  - C18's request was answered by that foreign server: `<title>ui</title><p>INDEX</p>`, which no AeroForge code serves.
  - Re-run alone, the file passed **49/49**. Everything else in that run passed: pytest 2013 passed, 2 skipped, 24 xfailed.
- **Second run: All checks passed, exit 0.** It covered:
  - cargo fmt and clippy;
  - cargo test: **356 passed, 0 failed, 3 ignored**;
  - `uv sync` and ruff;
  - web `npm ci`, typecheck, lint and unit tests (**209 passed**);
  - pytest: **2018 passed, 2 skipped, 24 xfailed** in 243 s:
    - 2018 is the implementer's 1961 plus my 57;
    - the 24 xfails are I1 plus my 23 strict xfails;
  - cargo-deny, Python licences, **notices up to date**, and pip-audit ("No known vulnerabilities found");
  - API types, npm licences and the web build.
- **e2e is not part of the gate.** Its two runs are in §18.2, E10.

### 18.6 Merge recommendation

**Merge #28 at 1d68808, in its place in the chain (after #18 → #31).** The verifier commits on `verify/web-r8` (tests, the RW37 e2e reproducer and this report) can be merged with it. Nothing above Low is open:
- **Fixed and verified adversarially:**
  - **RW26:** 14 dangling-head kinds over all 31 project routes, 13 MCP tools and 9 CLI commands; the `PUT …/head` repair works for every kind.
  - **RW22:** 10 lock-open failure kinds give 409 with no path; the CLI exits 2.
  - **RW23:** with recovery in the same service.
  - **RW24:** escaping, including with a live request-triggered 500.
  - **RW25:** 0 misses in 183,550 listings.
  - The gate passes.
- **The RW22 retarget is legitimate.** The coverage it lost (a real request-triggered 500 through uvicorn's own logging) is restored by `test_e1_…`.
- **The new Lows (RW27, RW28, RW29, RW31, RW32, RW37) are mostly pre-existing.** Five need a damaged or read-only project folder, a full disk, or a fast typist. Two touch round-8 claims:
  - **RW29:** the new repair path can itself write an unreadable head;
  - **RW36:** RW25's fix misses large directories.
- **Follow-ups, in this order:**
  1. **RW37.** A one-line UI fix; it also removes the e2e flakiness that made this round's e2e miss its baseline.
  2. **RW32.** An unlogged change on a full disk undermines the provenance log.
  3. **RW27, RW28 and RW29 together.** Read revisions with `open_regular` and verify them in one place, and resolve only verified revisions.
  4. **RW31** and the Info items.
- **e2e:** the only failure *not* explained by RW37 is C22 (`workflow.spec.ts:57`), a genuine fixture limitation until the analyses code is on the branch.

### 18.7 Process hygiene

- **Environment:**
  - a fresh `uv sync --locked --all-extras --all-groups` and `npm ci` in this worktree, with nothing copied;
  - `.venv/bin/pytest` points into this worktree;
  - this venv's base CPython is uv's 3.13.18, in another worktree's cache (known; see the venv note).
- **Ports and processes:**
  - in-process probes used `create_app(port=47880)` with a matching `base_url`, and every sweep asserts no 421;
  - live servers used 47880–47889, and e2e used 47886/47887, all checked free first;
  - 47610/47611 were never bound;
  - one of my probes hung on a FIFO, and I stopped it by its PID;
  - afterwards no listener is left on 47880–47889.
- **CPU:**
  - every pytest, e2e, gate and race run was made under the host's shared CPU-job limit. All 6 of its slots were often held by other sessions, and waits were up to 50 s.
  - Short single-process probes (seconds each) ran directly.
- **Probe scratch:** all ad-hoc probes and their temporary projects lived in the session scratchpad, not in the worktree, and were removed. `git status` was clean apart from my commits.
- **No side effects elsewhere:**
  - no sudo, and nothing installed globally;
  - no other worktree touched;
  - the local instructions file was read only;
  - local-only state files were not committed.
- **Temporary code mutations:** for the sensitivity checks (§18.2) I edited `service.py`, `app.py`, `textsafe.py`, `store.py`, `report.py` and `NewProjectDialog.tsx`, one at a time and only while no gate was running. Each was restored with `git checkout`, and none was committed.
- **What changed:**
  - this report (§18);
  - `tests/verify_web_r8.py` (new);
  - `web/e2e/verify_web_r8.spec.ts` (new);
  - two comments in `tests/verify_web_r7.py`.
- The implementation is unchanged.

## 19. Implementer resolution of round 8 (RW27–RW37)

- Implementer, not the verifier. Branch `feat/web` at 1d68808 plus `verify/web-r8` (cd76d18,
  merged). New tests: `tests/test_web_r9_fixes.py` (24, in-process).
- Verifier tests:
  - the 16 strict-xfail markers in `tests/verify_web_r8.py` (RW27 ×4, RW28, RW29, RW30 ×3,
    RW31 ×2, RW32, RW33, RW34, RW35, RW36) and the `test.fail` of RW37 in
    `web/e2e/verify_web_r8.spec.ts` were removed. Their bodies are unchanged, and each test
    passes.
  - **I1 is not fixed** (not in this round's list) and keeps its strict xfail.
  - No verifier assertion was changed.
- One of my own assertions changed: `test_rw26_revision_not_found_is_a_typed_404_with_escaped_text`
  (`tests/test_web_r8_fixes.py`) asserted the escaped echo that RW34 removes. It now asserts the
  fixed text `revision not found`.

| ID | Fix | Verifier test | Own tests |
|---|---|---|---|
| RW37 (Low) | `NewProjectDialog.onFile`: `if (n) setName((cur) => cur \|\| n)`, so a name typed while the file is read is kept. | `verify_web_r8.spec.ts` RW37 spec passes (e2e: two runs, 31 passed / 1 failed / 1 skipped each, against the 30/1/1 baseline; the failure is the known `workflow.spec.ts:57` C22, no analyses plugin) | (the e2e spec) |
| RW32 (Low) | A change and its log event are one step, under the project lock. Before the change, `_log_ready` reads `log.head`, and an unreadable head refuses with nothing written. After the change, `_log_change` appends the event; if that fails, it undoes the change (restores `project.json`, removes the new revision or approval, restores `graph.json`/experiment files, reverses a report swap) and raises `LogWriteError`, which is 409 `project_unwritable` ("…; nothing was changed"). `_append` cuts `log.jsonl` back to its length before the append if the `log.head` update fails, so no later recovery advances over the event of an undone change. If the undo fails too, `log_integrity` (and so `log_problem`/`log_integrity: broken`) reports the unlogged change in this process, and the next successful append records it as `unlogged_change_recorded`. Writers covered: `create`, `commit`, `set_head`, `approve`, `PUT …/graph` and templates, experiment definition and results, report generation. Residual (pre-existing): a process killed between a change and its append still leaves the change unlogged. | `test_e6_rw32_…` ×2 pass | all five API writes leave every project file byte-identical under ENOSPC; report swap undone; cut-back of a record whose head update failed; failed undo reported, then recorded; unreadable `log.head` refused before any change |
| RW27/RW28/RW29 (Low) | One checked reader, `Project._read_revision_doc`: `open_regular` (`O_NOFOLLOW`/`O_NONBLOCK`, regular files only, so a FIFO or directory is refused without blocking), non-empty, JSON object with `revision` and `model` objects, hash equal to the id, valid `Revision` metadata. Anything else is `RevisionUnreadableError`. `_open` reads the head through it, so a corrupt head is 422 `project_unreadable` with RW26's repair paths. `revisions()` skips unreadable files and logs a warning, and a broken symlink keeps RW26's 404. `set_head` reads and verifies its target under the lock before it writes, and `_resolve`'s prefix match takes only 64-hex names. `app.py`, MCP `call_tool` and the CLI map the error to `project_unreadable` through one function (`service.errors.from_store_error`). | `test_e2_rw27_…` ×5, `test_e3_rw27_…`, `test_e4_rw27_…`, `test_e2_rw28_…`, `test_e2_rw29_…` ×3 pass | crafted files that hash to their own name but are no revision (422, `PUT …/head` refused, listing skips them); four corrupt contents; skip-and-log; the CLI's one line |
| RW31 (Low) | `ProjectWriteError(OSError)` is the base of `LockFileError` and `LogWriteError`. An `flock` failure (for example `ENOLCK`) is a `LockFileError`. Inside the project lock, an `OSError` whose errno means "cannot write here" (`EACCES`, `EPERM`, `EROFS`, `ENOSPC`, `EDQUOT`, `ENOLCK`, `EFBIG`) becomes a `ProjectWriteError` with the errno kept and the base name only. `PUT …/graph` now writes under the lock (`write_logged`). A report build that fails on a read-only or full `reports/` raises the same typed error, so the job's `error` names no path. All of these are 409 `project_unwritable`. | `test_e5_rw31_…` ×2 pass | `ENOLCK` errno; the conversion with no path and `ENOENT` unchanged; read-only `reports/` |
| RW33 (Info) | MCP `call_tool` maps store errors through `from_store_error`, so the code is `project_unwritable` (the same as HTTP) or `project_unreadable`, never `internal`. | `test_e3_rw33_…` passes | `propose_change` with a failing log → `project_unwritable` |
| RW34 (Info) | The `RevisionNotFoundError` answer is the fixed text `revision not found`. `_resolve("head")` on a dangling head answers 404 "the project's head names no revision; give a revision id". | `test_e2_rw34_…` passes | `from_store_error` codes and messages |
| RW35 (Info) | `aeroforge list` prints an error row as `<id> unreadable: <reason>` (escaped). | `test_e4_rw35_…` passes | — |
| RW30 (Info) | `PrintableLogFilter`: `str()` is wrapped, so one that raises becomes `<unprintable T>` and never raises out of the logging call. Any `numbers.Number` whose `str()` needs no escaping stays a number (`numpy.int64`, `Decimal` keep `%d`/`%f`). Otherwise, including an `int` subclass with its own `__str__`, the argument becomes its escaped text. | `test_e7_rw30_…` ×4 pass | `Decimal` with `%.1f`, `bool` with `%s`/`%d`, a raising message object, dict arguments |
| RW36 (Info) | `list_reports` stamps `reports/` (inode, mtime, ctime) before and after `iterdir`; if it changed, the listing is taken under the lock, as for a `.old-*` name. | `test_e8_rw36_…` passes | (the verifier's) |

Docs: docs/api.md (409 `project_unwritable`, 422 `project_unreadable`), docs/modules/service.md.

Gate: `bash scripts/check.sh` (full, under the host's shared CPU-job limit) passed on this tree. pytest: 2065 passed, 2 skipped (opt-in Docker and browser checks), 1 xfailed (I1). cargo: 356 passed, 3 ignored. web unit tests: 209 passed. ruff, typecheck, lint, cargo-deny, licences, notices, pip-audit, API types and build all pass. e2e (`npm run e2e`, ports 47794/47795), two runs: 31 passed, 1 failed (`workflow.spec.ts:57`, the known C22: no analyses plugin), 1 skipped, each.

## 20. Verifier re-check of round 9 (RW27–RW37) at a5f15e8

- I am an independent verifier, not the implementer. Branch `verify/web-r9`, worktree
  `.worktrees/recheck-web9`, at `feat/web` `a5f15e8`. Scope: `git diff cd76d18 a5f15e8`.
  2026-12-10, macOS 27.2 arm64 (APFS).
- Environment: this worktree's own `.venv` (`uv sync --all-extras --all-groups`) and
  `node_modules` (`npm ci`). Nothing was copied.
- New tests go in `tests/verify_web_r9.py`. Every open defect gets a strict xfail naming its ID.
- In-process probes use `create_app(port=47890)` with a matching `base_url`. Live servers and
  e2e use ports in 47890–47899, checked free first. 47610/47611 are never bound.
- Every CPU-heavy command runs under the host's shared CPU-job limit.

### 20.1 Expectations (written and committed before running anything)

These come from reading the round-9 diff: `Project._log_ready`/`_log_change`/`_append`/`_cut_log`/
`write_logged`/`log_change`, `_read_revision_doc`/`revision`/`revisions`/`set_head`,
`ProjectLock`'s errno conversion, `as_write_error`, `from_store_error`, `report.generate`/
`list_reports`, `experiments.define`/`run`, `service._open`/`_resolve`/`create_project`/
`set_graph_definition`, MCP `call_tool`, `cli.main`, `NewProjectDialog.onFile`, §19 and the
PR's "Round 9" section.

| # | Item | Expectation |
|---|---|---|
| F1 | RW32, logged-or-undone | **PASS** when the log append, the `log.head` update or the pre-append recovery fails (injected `OSError`/ENOSPC) for `commit`, `set_head`, `approve`, `PUT …/graph`, experiment definition and results, and the report swap: every project file is byte-identical, or the change is logged, and the answer is 409 `project_unwritable` with no path. An unreadable `log.head` is refused before any change. When the undo fails too, `log_integrity` names the unlogged change and the next append records `unlogged_change_recorded` before its own event. **Risks (expected defects):** (a) **`create`** undoes only `project.json`. The project directory it made stays (`revisions/`, `approvals/`, `results/`, `reports/`, `.lock`, maybe an empty `log.jsonl`): it is not listed, yet `create_project` then answers "already exists" for that name for ever. (b) **experiment definition** leaves the `experiments/<id>/` directory it made outside the lock. (c) **the report swap**: if `os.replace(build, out)` fails after `os.replace(out, old)`, the previous report is left only as a hidden `.old-*` (deleted by the next generation), with nothing logged. (d) A non-`OSError` from `_log` would leave the change in place, unlogged (I expect none is reachable). (e) **On a real full disk** the undo of a head move needs a new temporary file (`atomic_write`), so it is likely to fail as well; the unlogged change is then known only to this process (lost on restart, invisible to the CLI). (f) A lock-free reader during the change-to-undo window can see the change (a dirty read), e.g. a head whose revision file the undo then removes. |
| F2 | RW32, the kill window | A process killed after the change is durable and before its record is appended leaves an unlogged change, and nothing detects it later. The window is the log append (`write`+`fsync`) plus the `log.head` update (temporary file, `fsync`, rename, directory `fsync`): milliseconds, not microseconds. A write-ahead marker (an `fsync`ed intent record written before the change and removed after the append, checked by recovery under the lock) closes it for about one extra `fsync`. |
| F3 | RW27/28/29, the checked reader | **PASS**: a symlink, FIFO, socket, directory, empty file, truncated file, wrong hash and well-formed JSON with bad metadata are all `RevisionUnreadableError` (422, or skipped and logged by `revisions()`); nothing blocks; a swap between the existence check and `open_regular` is caught by `O_NOFOLLOW` + `fstat`. `PUT …/head` reads its target under the lock and never writes an unreadable head. Devices cannot be made without root, so I test them through a symlink to `/dev/zero`. **Risks:** (a) a revision that hashes to its id and has valid metadata but an **invalid model** passes `_open` (which checks metadata only), so model routes may answer 500. (b) No size cap: `_open` now reads and hashes the whole head revision on every request, so a huge head file costs that on each call (Info). (c) `_summary`'s `revision_count` still counts unreadable files (Info). |
| F4 | RW31 | **PASS**: ENOLCK from `flock` and a write refused inside the lock (EACCES/EROFS/ENOSPC) answer 409 `project_unwritable` with no path, on every project write route; a read-only `reports/` gives a typed job error with no path. **Risks:** writes that fail **outside** the project lock stay 500: `create_project` in a read-only projects directory, and `experiments.define`'s `mkdir` in a read-only project. A read refused with EACCES inside the lock (for example an unreadable approval file during `approve`) becomes "cannot be written" (Info). |
| F5 | RW33 | `from_store_error` gives the same code and message on HTTP, MCP and the CLI for `LockFileError`, `ProjectWriteError`, `LogWriteError`, `RevisionUnreadableError` and `RevisionNotFoundError`. **Risk:** background jobs (report, run, experiment) carry `"<Type>: <message>"` in the job's `error` rather than the typed code, and the CLI's `run` prints its own format (Info). |
| F6 | RW30, RW34, RW35, RW36 | **PASS.** RW36: the 600-report stress gives **0** misses. |
| F7 | RW37 | **PASS**: e2e twice on ports I check myself gives 31 passed / 1 failed (`workflow.spec.ts:57`, C22) / 1 skipped. |
| F8 | Changed implementer assertion | **Legitimate**: RW34 forbids the echo that the old assertion required, so both could not hold; the new assertion (exact fixed text) is stricter. |
| F9 | Regression | The gate passes with nothing loosened. `verify_web_r7.py`, `verify_web_r8.py` and the round-8 and round-9 implementer files pass; the only strict xfails are I1 and my new ones. The verifier diff in `verify_web_r8.py` removes only xfail markers. |

### 20.2 Results

`tests/verify_web_r9.py`: **49 passed, 11 xfailed** (strict). The xfails are RW38 ×3, RW39 ×2, RW40, RW41, RW42, RW43, RW44 and RW45.
- With `--runxfail`, each of the 11 fails with the defect its reason names.
- **Mutation check.** I reverted four round-9 fixes in turn and ran the matching tests. Each reversion was caught:
  - the undo call in `_log_change` (`test_f1_rw32_…[approve-append]` fails);
  - the hash check in `_read_revision_doc` (`[wrong-hash]` fails);
  - the `flock` → `LockFileError` mapping (`test_f4_rw31_enolck_…` fails);
  - MCP's `from_store_error` (`test_f5_rw33_…[lock-directory]` fails).
  - Each was restored with `git checkout`, and none was committed.
- Implementer and earlier verifier files: see F9.

**F1, RW32 (logged-or-undone), the main new logic.**
- **The designed paths hold.** `test_f1_rw32_every_write_…` covers 9 writers × 3 faults, 27 cases, all passing:
  - the writers: commit, change, head move, approve, graph, experiment definition, experiment results, report swap, and two-file `write_logged`;
  - the faults: the append fails; `log.head` cannot be replaced before its rename; the pre-append recovery fails;
  - in every case every project file is byte-identical, no event is added, the log verifies, the answer is `project_unwritable` with "nothing was changed", and `_UNLOGGED` is empty.
- **A failed undo is reported, then recorded** (`test_f1_rw32_a_failed_undo_…`).
  - `log_integrity` is `broken` and names the `head_moved` change, with no path.
  - The next write appends `unlogged_change_recorded` and then its own event, and the log verifies again.
- **Two writers** (2 threads × 25 rounds of commit, head move and approve, with a third of the appends failing at random). Every revision and approval file has its event, the head is the last logged head, and the log verifies.
- **A reader during undone writes** (`/model`, `/revisions`, `/history`, while 300 writes are undone) never gets a 500.
  - It does see undone changes: in a separate probe, **56 of 342** lock-free project reads returned a head that was then undone. That is a dirty read, inherent to lock-free readers (Info, no ID).
- **Exhaustive fault injection (scratch harness, 1,222 cases).**
  - Method: for each of 12 write paths, fail the *N*-th call of `os.open`/`write`/`fsync`/`replace`/`rename`/`unlink`/`ftruncate`/`mkdir`/`fdopen`, for every *N*. Each *N* is run twice: once failing only that call, and once failing every call from then on (a disk that stays full).
  - Each outcome is classified as identical, logged, reported (`_UNLOGGED`) or a violation. The `results/` analysis cache is outside the logged scope and excluded.
  - Outcomes: **521** identical, **500** logged, **103** reported, and **98 violations**. One violation is a harness artefact (a `results/` cache entry the filter missed). The other 97 have one of four causes:
    - **RW38 (32 cases): `atomic_write` raises *after* its rename.** `_fsync_dir`'s `os.open(dir)` can fail (no read permission on the directory, EMFILE), and the exception propagates once the file is already in place.
      - **On the change step** (project.json, a revision, an approval, graph.json, results.json): the change stands, `_log_change` is never reached, and nothing undoes or records it (20 cases).
      - **On the `log.head` step**: `_append` believes the head was not updated and **cuts off the record that `log.head` now names**. The log is broken for good (12 cases) while the answer says "nothing was changed".
      - **Deterministic without injection.** Make the project directory mode `0o300` (write and search, no read).
        - `PUT …/head` answers 409 "cannot be written", but the head has moved, with no event, and the log still says `ok`.
        - `approve` answers 409 "…nothing was changed", and the log is then permanently `broken` ("log.head does not match the last log line"). Later writes still succeed on top of the broken chain.
        - A commit into a `0o300` `revisions/` leaves a revision file with no event.
      - **At cd76d18** the same `approve` answered 500, with the approval kept, logged, and the log `ok`. **The broken log is new in a5f15e8** (from `_cut_log`); the unlogged change on the change step is older, but it is now hidden behind a typed refusal.
    - **RW39 (57 cases): a refused create or experiment definition leaves what it made.**
      - `Project.create` undoes only `project.json`. Its directory (`revisions/`, `approvals/`, `results/`, `reports/`, `.lock`) stays: it is not listed, and `create_project` answers "already exists" for that name for ever (32).
      - `experiments.define` leaves an empty `experiments/<id>/` (25).
      - Both were reproduced on a real full disk (below).
    - **RW40 (2 cases): the report swap's second rename.** If `os.replace(build, out)` fails after `os.replace(out, old)`, the previous report survives only as a hidden `.old-*`. It is not listed, the next generation deletes it, and nothing is logged.
    - **Info (6 cases): multi-file `write_logged`.** When a write fails part-way and its restore also fails, the result is only logged to stderr; it is not recorded in `_UNLOGGED`, so `log_integrity` says nothing. No product caller passes more than one file.
- **A real full disk.** I attached an 8 MB HFS+ image with 512-byte blocks (`hdiutil`, no sudo) and filled it to leave *k* × 512 bytes free, for *k* = 0…63, before each of 7 writes.
  - There was no silent unlogged change and no broken log.
  - One head move had its **undo fail for lack of space** (risk (e)). It was "reported", so it is known only to that process.
  - The create and experiment-definition leftovers (RW39) appeared, with the answer "nothing was changed".
- **F2, the kill window (documented residual).**
  - **Measured in process on APFS** (400 head moves):
    - from the change being in place to its record being durable: **0.16 ms** p50 (0.38 ms max);
    - to `log.head` being updated: 0.35 ms;
    - a whole head move: 0.79 ms;
    - so the window is about **20%** of a write's duration.
  - **SIGKILL test.** A child process moved the head back and forth in a loop and was SIGKILLed at random **200** times. After recovery, **54** kills (27%) left a head that the log does not explain. Nothing detects these later.
  - **A write-ahead marker costs:**
    - **0.20 ms** p50 as a small `atomic_write` plus unlink, about +25% per write;
    - **0.023 ms** as an fsynced in-place record in a pre-created file, about +3%.
  - Recommendation: §20.6.

**F3, RW27/RW28/RW29 (the checked reader).**
- **PASS for 13 kinds** (`test_f3_rw27_the_checked_reader_…`): a socket, a symlink to `/dev/zero` (no device can be made without root), a symlink to a good revision, a directory, a FIFO, empty, whitespace only, truncated, the wrong hash, NaN, 100,000-deep nesting, a JSON list, and UTF-16.
  - As the head, the project, `/model`, `/history`, `/results`, `/compliance` and `/graph/status` answer 422 `project_unreadable`, with no path and no hang.
  - `GET …/revisions` answers 200, skips the file, and logs "skipped an unreadable revision".
  - `PUT …/head` refuses it, by full id (404/422) and by prefix (422), and the head never moves.
- **TOCTOU.** A thread renamed a FIFO, a symlink and a directory in and out of the head revision's name for 6 s while requests read it: no 500 and no hang.
- **The check is under the lock.** Corrupting the target between `_resolve` and `set_head` gives 422, and the head is unchanged.
- **A huge head** (a 50 MB revision): `_open` costs 0.12 s per request (Info, no ID).
- **RW41 (Low):** a revision that **hashes to its own id with valid metadata but a model that does not validate** passes `_open` (which checks metadata only) and `PUT …/head` (200, head moved). `/model`, `/results`, `/compliance` and `/graph/status` then answer **500**. The same path would be hit by an old revision that a later model schema rejects without migration.

**F4, RW31.**
- **PASS for ENOLCK** on every synchronous write route: `POST /projects`, revisions, changes, `PUT …/head`, approve, `PUT …/graph`, the graph template and experiments. Each answers 409 `project_unwritable` with no path.
- **PASS** in a read-only project whose `.lock` exists: revisions, changes, head, approve, graph and template answer 409 "Permission denied", and a report job's error names only `.build-…`.
- **RW45 (Low, pre-existing):** writes that fail *outside* the project lock still answer **500**: `POST /projects` in a read-only projects directory, and `POST …/experiments` (its `mkdir`) in a read-only project.
- **RW44 (Info):** job errors do not go through `from_store_error`.
  - Report, run and experiment jobs carry `"LockFileError: [Errno 77] No locks available: '.lock'"` rather than the typed message.
  - Analysis and experiment runs in a read-only project fail with `PermissionError: … '<absolute path>/results/07'`.
- **RW42 (Info, pre-existing):** a `project.json` with mode 000 gives a 422 (and a listing `error`) that carries its **absolute path** (`str(PermissionError)` in `_open`).

**F5, RW33.** **PASS.**
- For a `.lock` that is a directory (a write), `log.head` with mode 000 (a write) and a truncated non-head revision (a compare/diff), HTTP, MCP and the CLI give **the same code and the same message**, and the CLI's single line is `aeroforge: <code>: <message>` with exit 2 (`test_f5_rw33_…` ×3).
- The only difference is in jobs (RW44).

**F6, RW30/RW34/RW35/RW36.**
- RW30, RW34 and RW35: the round-8 reproducers pass.
- **RW36:** see §20.5 for the 600-report stress.
- **RW43 (Low, pre-existing), found while checking RW36:** the baseline run of `tests/verify_web_r8.py` failed `test_e8_rw25_…` once, missing the report in 1 of 4,419 listings.
  - Instrumenting it shows a different cause from RW36. The lock-free listing sees the report directory, but `_report_row` finds no `evidence.json` and returns `None`. That happens when a swap and the old copy's `rmtree` fall between the two path lookups.
  - `None` is not re-checked under the lock (only `_GONE` and `missing` are), so the report is dropped.
  - Rates: **3 in 72,275** listings at a5f15e8, and **7 in 72,663** with cd76d18's `report.py`. So it is pre-existing, and round 8's threaded RW25 test is flaky.
  - Deterministic reproducer: `test_f6_rw43_…`. Fix: treat `None` for a listed entry like `_GONE`.

**F6, continued: RW36 (600 reports).**
- I repeated round 8's stress: 600 other reports in `reports/`, and 2 threads regenerating one report for 150 s while the main thread listed.
- **RW36 itself: 0 misses** in 1,508 listings, against round 8's 80 in 2,397. In every listing the report's entry was present.
- There was **1 miss, and it is RW43:** both directory stamps were equal, and `_report_row` returned `None`.
- So "0 misses" holds for the RW36 mechanism but not for the listing as a whole, until RW43 is fixed.

**F7, RW37.** **PASS.**
- `NewProjectDialog.onFile` now sets the name with `setName((cur) => cur || n)`, which is correct: a typed name is never replaced, and an empty one takes the model's name.
- **e2e run 1** (47892/47893, checked free) and **e2e run 2** (47894/47895, checked free): each gave **31 passed, 1 failed, 1 skipped**.
  - The one failure is `workflow.spec.ts:57`, the known C22 (no analyses plugin on this branch).
  - The RW37 spec (`verify_web_r8.spec.ts:16`) passes in both runs. None of V9, L2 or `verify_web:75` failed.

**F8, the changed implementer assertion.** **Legitimate.**
- `test_rw26_revision_not_found_is_a_typed_404_with_escaped_text` used to require the escaped reference (`"\\x1b" in message`). RW34 requires that the reference is **not** echoed, so the two cannot both hold.
- The new assertion (`message == "revision not found"`) is stricter: an exact fixed string.
- The status and code checks are unchanged, and the verifier's RW34 test passes.
- The test's name ("…with_escaped_text") is now stale (cosmetic).

**F9, regression.**
- The verifier diff in `tests/verify_web_r8.py` only removes the 16 xfail markers (23 parametrised cases). No assertion changed, and RW37's `test.fail` line is the only change in the spec file.
- **Baseline run** of `test_web_r9_fixes.py`, `test_web_r8_fixes.py`, `verify_web_r8.py` and `verify_web_r7.py`: **153 passed, 1 xfailed (I1), 1 failed**.
  - The failure is round 8's statistical `test_e8_rw25_listings_racing_regenerations_never_miss_the_report`: 1 miss in 4,743 listings. An earlier run with `-x` also failed it, at 1 in 4,419.
  - Both misses are RW43 (pre-existing; see F6). Under this load, round 8's threaded RW25 test fails in most runs.
  - I did not loosen it. The deterministic RW43 reproducer is my strict xfail.
- The gate is in §20.5.

### 20.3 Pass/fail against the expectations

| # | Item | Result | Note |
|---|---|---|---|
| F1 | RW32, logged-or-undone | **PASS** for every designed path: 27 fault cases, a failed undo reported then recorded, two writers, readers with no 500. **RW38 (Medium)**, **RW39**, **RW40** (Low) | risks (a), (b), (c) and (e) confirmed; (d) none found; (f) dirty reads in 56/342 |
| F2 | RW32 kill window | confirmed: 0.16 ms p50 to a durable record (about 20% of a write); 54/200 SIGKILLs left an unlogged head | marker cost measured; §20.6 |
| F3 | RW27/28/29 | **PASS** for 13 kinds, TOCTOU and the under-lock target check; **RW41** (Low) | risk (a) confirmed; (b) 0.12 s for 50 MB (Info) |
| F4 | RW31 | **PASS** for ENOLCK on every synchronous write route, and for a read-only project; **RW45** (Low), **RW44**, **RW42** (Info) | the outside-the-lock risks confirmed |
| F5 | RW33 | **PASS**: same code and message on HTTP, MCP and the CLI in 3 states | jobs differ (RW44) |
| F6 | RW30/34/35/36 | **PASS**; RW36: 0 misses from its own mechanism with 600 reports; **RW43** (Low) found | one listing miss, from RW43 |
| F7 | RW37 | **PASS**: e2e 31/1/1 twice (C22 only) | |
| F8 | changed assertion | **Legitimate**, and stricter | test name stale |
| F9 | regression | gate **PASS** (§20.5); round 8's statistical RW25 test failed 2 of 3 runs (RW43) | nothing loosened |

### 20.4 Defects (this round)

**One Medium is open, RW38, and it is partly a regression in round 9's own logic.**
- Every other finding is Low or Info. Most are pre-existing; round 9's new paths reach them, or they are gaps in what the round claimed to cover.
- Round 9's own logic contributed: the broken-log half of RW38, RW39's create leftover (before round 9 a project was left in place, unlogged, rather than a hidden directory), and RW40's ordering.

| ID | Severity | Origin | Where | What | Fix (suggested) | Test |
|---|---|---|---|---|---|---|
| RW38 | **Medium** | The broken log is **new in a5f15e8** (`_cut_log`); the unlogged change on the change step is pre-existing | `fsutil.atomic_write` → `_fsync_dir` (`os.open(dir)` raises after `os.replace`); `Project._append`/`_set_head`/`commit`/`approve`/`write_logged` | When the directory cannot be opened for its fsync (no read permission; EMFILE), `atomic_write` raises after the file is in place. **(a) The change step:** the head move, revision, approval, graph or results stays, with no event, no undo and no report; the API answers 409 "cannot be written". **(b) The `log.head` step:** `_append` cuts off the record that `log.head` already names, so the **log is broken for good** while the API says "nothing was changed". At cd76d18 the same request was a 500 with the change logged and the log `ok`. Deterministic: a project directory of mode `0o300` | Make `_fsync_dir` best-effort, as its `fsync` already is: catch the `open` error too. Or have `atomic_write` report "replaced" and let callers treat a post-rename error as done | `test_f1_rw38_…` ×3 |
| RW39 | Low | Create: partly new (round 9 removes `project.json` but not the directory). Experiment directory: pre-existing | `Project.create`; `experiments.define` | A create whose event cannot be logged leaves its directory, which is unlisted, and the name answers "already exists" for ever (seen on a real full disk). A refused experiment definition leaves an empty `experiments/<id>/` (Info) | Undo the whole directory the create made (create it under a temporary name and rename it into place after the event); `mkdir` the experiment directory inside `write_logged`'s undo | `test_f1_rw39_…` ×2 |
| RW40 | Low | Round 9's swap undo covers the log failure, not this step | `report.generate` | If `os.replace(build, out)` fails after `os.replace(out, old)`, the previous report survives only as a hidden `.old-*`, unlisted, deleted by the next generation, and not logged | In the `except` path, if `old` is set and `out` is missing, `os.replace(old, out)` | `test_f1_rw40_…` |
| RW41 | Low | RW27's checked reader stops at the metadata | `_read_revision_doc`/`revision`; `service._open`; `set_head` | A revision that hashes to its own id with valid metadata but a model that does not validate passes `_open` and `PUT …/head` (200, head moved); `/model`, `/results`, `/compliance` and `/graph/status` answer 500 | Validate the model in the checked reader (or in `_open` and `set_head`) and map the `ValidationError` to `RevisionUnreadableError` | `test_f3_rw41_…` |
| RW43 | Low | Pre-existing (RW19/RW25 listing) | `report.list_reports` lock-free path | `_report_row` returns `None` when the directory is seen but `evidence.json` is not (a swap and the old copy's `rmtree` between the lookups); only `_GONE`/`missing` are re-checked under the lock, so the report is dropped: 3/72,275 at a5f15e8, 7/72,663 at cd76d18, and 1 in 1,508 with 600 reports. **It makes round 8's `test_e8_rw25_…` flaky** (it failed 2 of 3 runs here) | Re-check a `None` row of a listed entry under the lock, like `_GONE` | `test_f6_rw43_…` |
| RW45 | Low | Pre-existing; RW31 covers inside the lock only | `service.create_project` (`mkdir`), `experiments.define` (`mkdir`) | In a read-only tree, `POST /projects` and `POST …/experiments` answer 500, not 409 | Map write errnos from these `mkdir`s with `as_write_error` | `test_f4_rw45_…` |
| RW44 | Info | Pre-existing | `runs.Job` error text | Job errors bypass `from_store_error`: `"LockFileError: [Errno 77] No locks available: '.lock'"` rather than the typed message; analysis and experiment runs in a read-only project carry `PermissionError: … <absolute path>` | Format job errors with `from_store_error` (and `as_write_error` for `OSError`) | `test_f4_rw44_…` |
| RW42 | Info | Pre-existing (RW21) | `service._open` | An unreadable `project.json` gives a 422 (and a listing `error`) whose message holds its absolute path | Use `strerror` and the base name | `test_f4_rw42_…` |
| — | Info | Round 9 | `write_logged` | A multi-file write whose restore fails is only logged, not put in `_UNLOGGED`; no product caller passes more than one file | Record it as `_log_change` does | (injector) |
| — | Info | By design | `_UNLOGGED` | The record of an unlogged change after a failed undo is per process: lost on restart, and not seen by the CLI. It happened once on a real full disk (a head move's undo needs a new temporary file) | The §20.6 marker | (full-disk run) |
| I1 | Info | Pre-existing | `fsutil.ProjectLock` | unchanged | unchanged | `test_h1_i1_…` (r7) |

### 20.5 Gate

I ran `bash scripts/check.sh` (full, under the host's shared CPU-job limit) on this tree: a5f15e8 plus my expectations, `tests/verify_web_r9.py` and this report. I waited for it to finish.

**Result: All checks passed, exit 0, on the first run.** It covered:
- cargo fmt and clippy;
- cargo test: **356 passed, 0 failed, 3 ignored**;
- `uv sync` and ruff;
- web `npm ci`, typecheck, lint and unit tests (**209 passed**);
- pytest: **2114 passed, 2 skipped, 12 xfailed** in 224 s:
  - 2114 is the implementer's 2065 plus my 49;
  - the 12 xfails are I1 plus my 11;
  - round 8's RW25 race test passed in this run;
- cargo-deny, Python licences, notices up to date, and pip-audit ("No known vulnerabilities found");
- API types, npm licences and the web build.

No live test met a port collision. e2e is not part of the gate; it ran twice (F7), with 31/1/1 each time.

### 20.6 The write-ahead marker (recommendation)

**Recommended, as a follow-up after the RW38 fix. It does not block merging.**

**Why:**
- The kill window is real: 0.16 ms at p50 from a durable change to a durable record (0.35 ms to the `log.head` update), about 20% of a write's duration.
- 54 of 200 random SIGKILLs during a write loop left a head the log does not explain, and nothing detects it afterwards.
- A marker also makes RW32's "undo failed" state **durable**: today it lives only in this process's `_UNLOGGED`, which a restart or the CLI never sees. It happened once on a real full disk.

**Design:**
1. Keep a `log.intent` file in each project, created once.
2. Under the lock, **before the change**, write into it (`pwrite` + `fsync`) one record: the event, its data, and what undo needs. For example, `project.json`'s previous sha, or "created `revisions/<id>.json`".
3. After the append succeeds, clear the record. Clearing needs no `fsync`: a stale record is harmless, because recovery finds its event already in the log.
4. Recovery under the lock (`_recover_log`) finds an armed record:
   - if its event is the last record in the log, clear it;
   - otherwise, if the change is visible, append the event with `"recovered": true`, or an `unlogged_change_recorded` naming it;
   - otherwise, clear it.
5. `log_integrity` reports an armed intent that the lock-free check cannot settle, as O10 does today.

**Cost:**
- **0.023 ms** p50 for one `pwrite`+`fsync` into the pre-created file, about **+3%** per write;
- or 0.20 ms (+25%) if it is written with `atomic_write`.

**Alternative:** make `log.jsonl` itself the write-ahead log (append first, then change, with recovery redoing or compensating). This also removes RW32's dirty reads of changes that are later undone, but it is a larger change to the log's meaning.

### 20.7 Merge recommendation

**Not merge-ready at a5f15e8. Merge after a small round 10 (RW38, then RW43) and a narrow re-check.**
- **RW38 (Medium) is a regression in round 9's own transactional logic.**
  - A deterministic, non-exotic trigger (a project directory without read permission; EMFILE under load) turns what was a 500 with a consistent log at cd76d18 into a **permanently broken provenance log**, together with an API answer that says "nothing was changed".
  - The head-move half shows the API answering a typed refusal while the change stands.
  - The fix is a few lines: make `_fsync_dir` best-effort.
- **RW43 (Low, pre-existing) makes the gate unreliable.** Round 8's own RW25 race test failed 2 of my 3 runs under load (it passed in the gate run). The fix is one line, and the deterministic reproducer is in place.
- **Everything else round 9 claims holds under adversarial testing:**
  - RW32's designed undo paths: 27 fault cases plus 1,222 injected faults outside the four causes above;
  - the checked reader: 13 kinds, TOCTOU, the target read under the lock;
  - RW31 for ENOLCK on every route;
  - RW33 parity;
  - RW34, RW35 and RW30;
  - RW36's own mechanism: 0 misses with 600 reports;
  - RW37: e2e 31/1/1 twice.
- **Suggested order:**
  1. RW38 (Medium);
  2. RW43 (the gate flake);
  3. RW39 and RW40 (undo completeness);
  4. RW41;
  5. RW45, RW44 and RW42;
  6. then the §20.6 marker.
- After RW38 and RW43 are fixed (with their strict xfails passing), #28 can merge in its place in the chain, after #18 → #31. The other Lows can follow.

### 20.8 Process hygiene

- **Environment:**
  - a fresh `uv sync --all-extras --all-groups` and `npm ci` in this worktree, with nothing copied;
  - `.venv/bin/pytest` points into this worktree.
- **Ports and processes:**
  - in-process probes used `create_app(port=47890)` with a matching `base_url`, and no route sweep saw a 421;
  - e2e used 47892/47893 and 47894/47895, each checked free first and free afterwards;
  - 47610/47611 were never bound;
  - the kill test's children were started and SIGKILLed by PID by my own script, and none is left.
- **CPU:**
  - every pytest, gate, e2e, injector, race and kill run was made under the host's shared CPU-job limit. All 6 of its slots were often held by other sessions, with waits of several minutes;
  - short single-process probes ran directly.
- **Disk image:** an 8 MB HFS+ image under the session scratchpad, attached with `hdiutil` (no sudo) for the real full-disk tests, and detached afterwards.
- **Scratch:** ad-hoc probes, the injector and their projects lived in the session scratchpad, not in the worktree.
- **Temporary code changes:**
  - for the mutation checks (§20.2) I edited `store.py`, `fsutil.py` and `mcp/server.py`, one at a time, while no gate was running, and restored each with `git checkout`;
  - for the cd76d18 comparison I checked out `python/` at cd76d18 for one probe and restored it at a5f15e8;
  - none of this was committed.
- **No side effects elsewhere:**
  - no sudo, and nothing installed globally;
  - no other worktree touched (`fix-web` included);
  - the local instructions file was read only;
  - local-only state files were not committed.
- **What changed:**
  - this report (§20);
  - `tests/verify_web_r9.py` (new).
- The implementation is unchanged.

## 21. Implementer resolution of round 9 (RW38–RW45)

- Implementer, not the verifier. Branch `feat/web` at a5f15e8 plus `verify/web-r9` (048523d,
  fast-forward). New tests: `tests/test_web_r10_fixes.py` (11, in-process).
- Verifier tests: 10 of the 11 strict-xfail markers in `tests/verify_web_r9.py` were removed;
  their bodies are unchanged and each passes. No verifier assertion was changed.
- **One marker is kept**, on `test_f1_rw38_a_commit_into_a_write_only_revisions_dir_is_logged_or_not_made`.
  - The fix that was specified (and that §20 suggests) makes the directory fsync best-effort.
    With it, a commit into a `0o300` `revisions/` succeeds and logs `revision_created`. The
    test's final assertion (`not new or "revision_created" in logged`) holds.
  - However, its `with pytest.raises(ProjectWriteError):` requires the commit to be refused,
    which contradicts the specified fix.
  - The strict xfail therefore still fails, now on `DID NOT RAISE`.
  - A comment above the marker points here, and its replacement is
    `test_rw38_commit_into_a_write_only_revisions_dir_is_made_and_logged`. (Main merge: now
    `…_is_refused_before_any_write`. Main's m3 check lists `revisions/` before the append, so
    the commit is refused, typed, before any write. The verifier's test then passes as
    written, and its strict xfail marker was removed.)
  - **The verifier should retarget the `pytest.raises`**, for example to accept either a typed
    refusal or a logged success, as its sibling `test_f1_rw38_put_head_…` already does.
- **One of my own assertions changed (RW40).** `test_o13_a_stop_between_the_two_renames_hides_the_report_until_regenerated`
  (`tests/test_server_web_r6_fixes.py`, round 6) pinned the old behaviour: the previous report
  hidden as `.old-*` until regenerated. That contradicts `test_f1_rw40_…`. It is renamed
  `…_restores_the_previous_report` and now asserts that the previous, complete report is listed
  and that no `.old-*` or `.build-*` is left.
- **Found by this round's first gate run and fixed.** With `_write_landed`, moving the head to
  itself in a read-only project rewrote identical bytes. The failed write looked landed, the
  undo then failed, and an unlogged change that never happened was reported. Through the
  module-level registry this also failed 27 `test_f1_rw32_…` cases later in the same run.
  `_write_landed` now writes nothing when the file already holds the bytes, and the undo is
  then a no-op. Regression test:
  `test_rw38_a_no_op_head_move_in_a_read_only_project_is_never_an_unlogged_change`.
- `test_e8_rw25_listings_racing_regenerations_never_miss_the_report` passed 5 of 5 runs in a
  row after RW43 (each run is 8 s of listings racing two regenerators).

| ID | Fix | Verifier test | Own tests |
|---|---|---|---|
| RW38 (Medium) | `fsutil._fsync_dir` is best-effort. If the directory cannot be opened (no read permission, `EMFILE`) it logs a warning and returns, so `atomic_write` never raises once the rename is done. Writes also decide on the state on disk: `store._write_landed` (used for `project.json`, approvals, `write_logged` files and `create`) and `commit`'s `write_once` treat an error raised while the new bytes are in place as a write that happened, so the change is logged rather than left unlogged. `_append` checks `log.head` after a failed head update; if it already names the new record, the record is committed and is never cut. The RW32 cut-back applies only when the head was not replaced. | `test_f1_rw38_put_head_…`, `test_f1_rw38_a_head_update_…` pass; `test_f1_rw38_a_commit_…` see above | commit into a `0o300` `revisions/` made and logged; an error after the rename of `project.json`/`log.head`, an approval and a revision; a head update that never landed is still cut |
| RW43 (Low) | `list_reports` re-checks a `None` row (directory seen, `evidence.json` not) under the lock, as it does a vanished or incomplete one. | `test_f6_rw43_…` passes; `test_e8_rw25_…` 5/5 | a stray directory without evidence is re-checked and still not listed |
| RW39 (Low/Info) | `create_project` removes the directory if `Project.create` fails. `define_experiment` removes the directory it created (`experiments/` itself for the first one) if the definition is refused. | `test_f1_rw39_…` ×2 pass | — |
| RW40 (Low) | If the swap's second rename fails, the previous report is renamed back from `.old-*` before the error is raised. | `test_f1_rw40_…` passes | — |
| RW41 (Low) | `Project.model` raises `RevisionUnreadableError` for a model that does not validate. The new `Project.check_revision` (read, verify, validate the model once per id, cached by content hash) is used by `_open`'s head check and by `set_head`. | `test_f3_rw41_…` passes | validated once per id; an explicit read of an invalid model is unreadable |
| RW45 (Low) | `create_project` and `define_experiment` turn a write errno raised outside the lock into `ProjectWriteError` (409 `project_unwritable`). | `test_f4_rw45_…` passes | — |
| RW44 (Info) | Job errors go through `from_store_error`, after a write errno is made a `ProjectWriteError`, so they name no path. | `test_f4_rw44_…` passes | the message for `PermissionError` with a path; other errors unchanged |
| RW42 (Info) | `_open`'s 422 uses an `OSError`'s `strerror` only, so it names no path. | `test_f4_rw42_…` passes | — |

Not in this round: the write-ahead intent marker for the kill window (§20 F2), which the maintainer is filing as an issue.

Docs: docs/modules/service.md.

Gate: `bash scripts/check.sh` (full, under the host's shared CPU-job limit) passed on the final tree. pytest: 2135 passed, 2 skipped (opt-in), 2 xfailed (I1 and the kept RW38 commit marker above). cargo: 356 passed, 3 ignored. web unit tests: 209 passed. All other steps pass. e2e, two runs on the final tree: 31 passed, 1 failed (`workflow.spec.ts:57`, the known C22), 1 skipped, each. The first gate run on an earlier tree failed 28 tests; both causes are described above.

## 22. Verifier re-check of round 10 (RW38–RW45) on main d7ba84a

- I am an independent verifier, not the implementer. Branch `verify/recheck-web-components`,
  worktree `.worktrees/recheck-web-components`, at `origin/main` **d7ba84a**. 2026-12-12,
  macOS 27.2 arm64 (APFS).
- **What is checked is main, not `feat/web`.** Round 10 was merged onto main's #18/#51
  write-ahead store. There, the event is announced in `log.head` and appended first, and the
  change runs inside the announcement window. Staged files and swaps are described in
  `log.intent`. `_write_landed`, `_cut_log` and `_UNLOGGED`, which §21 describes, do not exist
  on main. Their roles are taken by `store._land`, the announce/append/advance protocol and
  `_settle_failed`. Each RW claim is therefore tested against main's code.
- Environment: this worktree's own `.venv` (`uv sync --locked --all-extras --all-groups`) and
  `web/node_modules` (`npm ci`). For e2e, AVL 3.52 and XFOIL 6.99 were built into this
  worktree's `.tools` from the SHA-checked cache (`scripts/build_avl.sh`,
  `scripts/build_xfoil.sh`). Nothing was copied from another worktree's environment.
- New tests: `tests/verify_web_r10_recheck.py`. Every confirmed defect is a strict xfail naming
  its ID (RW46–RW50). In-process probes use `create_app(port=47890)` with a matching
  `base_url`, and no socket is bound. e2e ran on random free ports, checked first.
- Every pytest, e2e and build command ran under the host's shared CPU-job limit.

### 22.1 Expectations (from reading main's code before running the new probes)

| # | Item (§21) | Expectation on main |
|---|---|---|
| G1 | RW38 | `fsutil.fsync_dir` is best-effort, so `atomic_write` never raises after its rename. `_land` decides a post-rename error from what is on disk, and the final `log.head` advance is best-effort. **PASS** expected for EMFILE on every directory open, for a post-rename error (also a non-write errno, EIO) on every write, for a `0o300` project directory on four routes, and for the final `log.head` advance failing. **Risk:** with write-ahead, an effect that fails *before* its bytes land, after the event is appended, is refused to the caller but completed by the next recovery (head move). |
| G2 | RW38 kept marker and retarget | `verify_web_r9 test_f1_rw38_a_commit_…` passes unmarked on main, because main's m3 check lists `revisions/` before the append, so the commit is refused before any write. The retargeted form (typed refusal with nothing written, or a logged success) holds. |
| G3 | `_write_landed` no-op fix | On main a head move to the same head in a read-only project is refused at the announcement (append), so every file, log files included, is byte-identical. |
| G4 | RW39 | `create_project` removes the directory on any failure of `Project.create`, and `experiments.define` removes what it made. **PASS** expected at every step. **Risk (read in the code):** the free-name check is outside any lock, and `Project.create` checks `project.json` before it takes the project lock. So the loser of a same-name race fails, and **the rollback `shutil.rmtree(root)` then deletes the winner's project**. |
| G5 | RW40 | Swaps go through `store._swap_in`/`swap_logged`. The second rename failing restores the backup, and the settled intent records "not applied". **PASS.** |
| G6 | RW41 | `check_revision` validates the model under the lock (`set_head`, `_open`). **PASS:** `PUT …/head` is refused, and the model routes answer 422. |
| G7 | RW42 | `_open` uses `strerror` for an `OSError`. **Risk:** non-`OSError` messages that hold a path (for example `Project.open`'s ``f"{root} is not an AeroForge project"``) are still echoed, and the listing's `error` is `str(e)`. |
| G8 | RW43 | A `None` row of a listed report is re-checked under the lock. **PASS**, deterministic and under a short race. |
| G9 | RW44 | `runs._job_error` maps write errnos and store errors. **Risk:** any other `OSError` is formatted with `str(e)`. |
| G10 | RW45 | Write errnos raised outside the lock (create, experiment `mkdir`) become 409 `project_unwritable`. **PASS.** |
| G11 | RW40 changed implementer assertion | Legitimate: §20's RW40 asks for exactly the new behaviour. |
| G12 | Security surface | Token, Host, Origin, CSP and the loopback bind are unchanged. **PASS.** |

### 22.2 Results

**The reproducers from §20 and the implementer's tests.**
`uv run pytest -q -n 4 tests/verify_web_r9.py tests/test_web_r10_fixes.py tests/test_server_web_r6_fixes.py`
gives **112 passed** in 16.03 s, with no xfail left in `verify_web_r9.py`.

**This round's file.** `uv run pytest -q -n 4 tests/verify_web_r10_recheck.py` gave
**43 passed, 6 xfailed** (strict) in 3 runs out of 3. With `--runxfail` it gives
**6 failed, 43 passed**, and each failure is the defect its reason names.

**Mutation check.** A pytest plugin in the scratchpad patched one function at session start. No
product file was edited. Each mutation was caught:
- M1, `fsync_dir` raising again (pre-RW38): `test_rw38_emfile_…[report]` fails.
- M2, `_land` without the on-disk decision: `test_rw38_an_error_after_any_rename_…` fails for
  set_head, approve, commit and change.
- M5, `_job_error` back to `str(e)`: `test_rw44_every_job_kind_…` fails.
- M6, `check_revision` without model validation: `test_rw41_…` fails.

**G1, RW38: fixed.**
- **EMFILE on every directory `fsync`:** `os.open(dir, O_RDONLY)` raises EMFILE, and the
  injection fired in every case.
  - The 7 writes are commit, change, head move, approve, graph, experiment definition and
    report.
  - All 7 succeed, their event is in the log, and a fresh service reports `log_integrity`
    `ok`.
- **A post-rename error with a non-write errno (EIO):**
  - Setup: every rename of a project file lands and then raises. The exceptions are the log
    files and anything inside a hidden `.build-*`/`.old-*` directory.
  - The 7 writes succeed. Their change is on disk, their event is logged, and the log
    verifies.
  - For the swap, `_settle_failed` records the outcome as applied and the write returns.
- **A project directory of mode `0o300`:**
  - Routes: `PUT …/head`, approve, `POST …/revisions` and `PUT …/graph`.
  - Each either answers 2xx with its event logged, or 409 `project_unwritable` with every
    file byte-identical, no event and no path.
  - The log is `ok` afterwards in every case. The permanently broken log that §20 measured
    is gone.
- **The final `log.head` advance fails** (ENOSPC, once): `set_head` returns without error,
  `log.jsonl` is only extended, `head_moved` is logged, the head moved, and the log is `ok`.
  The record is never cut.
- **Observation O1 (Info, the write-ahead design, no ID):**
  - Setup: during `PUT …/head`, `project.json` cannot be written (ENOSPC before the rename).
  - The answer is 409 `project_unwritable`, and it does **not** say "nothing was changed".
    The `head_moved` event is already appended and announced.
  - The next recovery (the next open) completes the move. So the head moves after a refusal,
    with a consistent log.
  - This is honest under write-ahead, but a client that retries a different head in between
    is refused (the m3/R4-5 checks). Worth one line in docs/modules/service.md.

**G2, the RW38 marker and the retarget: fixed.**
- `verify_web_r9 test_f1_rw38_a_commit_…` passes unmarked on main, because the commit is
  refused before any write.
- Its `pytest.raises` is correct for main. I did not edit `verify_web_r9.py`. The retarget §21
  asks for is `test_rw38_retargeted_commit_into_a_write_only_revisions_dir`, which accepts
  either outcome. On main it observes the refusal: `filename == "revisions"`, nothing
  written, no event, log `ok`.

**G3, the no-op head move: fixed.** In a read-only project (`0o555`, `.lock` present),
`PUT …/head` to the current head answers 409 `project_unwritable`. Every file in the project
root, `log.jsonl` and `log.head` included, is byte-identical, and the log is `ok`.

**G4, RW39: fixed for the single-writer cases. A new Medium (RW46) comes from its rollback.**
- **A create refused at any of 5 steps** answers 409 `project_unwritable` with no path, leaves
  no directory and no listing row, and the name can be created again (201).
  - The steps are: the staged creation record, `project.json`, `log.jsonl`, `log.head`, and
    the `mkdir` of `reports/`.
- **A refused first experiment definition** answers 409 and leaves the project byte-identical,
  with no `experiments/` directory and the log `ok`. The 3 faults were the append, the
  staging `mkstemp` and the `mkdir` of `exp-*`.
- **RW46 (Medium, data loss; a regression in the RW39 fix, on top of a pre-existing race).**
  - The race: `create_project` checks `root.exists()` outside any lock, and `Project.create`
    checks `project.json` before it takes the project lock.
  - What the loser does: it writes its own staged record and `project.json` inside the lock,
    and `_complete_creation` then raises `LogIntegrityError`, or `FileExistsError` if the
    winner was already done.
  - RW39's `except BaseException: shutil.rmtree(root)` then **deletes the winner's
    project**.
  - Measured:
    - **in process, no model, 2 threads behind a barrier:** in 298 of 300 trials one call
      returned success and the project was gone afterwards. The other 2 were `ConflictError`
      + success, which is correct.
    - **over HTTP, no model** (`POST /api/projects` ×2 concurrently, two `TestClient`s on one
      app): **20 of 20** answered (201, 409), and the 201 project did not exist afterwards.
    - **over HTTP, with a model:** 50 of 50 answered (409, 409), and no project exists. The
      loser's rollback removes the winner's directory while the winner commits its initial
      model, so the winner fails too. There is no silent loss, but both creates are refused.
  - Deterministic reproducer: `test_rw46_a_losing_same_name_create_…`.
  - Before round 10, the loser left the directory, with the winner's `project.json`
    overwritten by the loser's, so the project was corrupt rather than deleted. The race is
    pre-existing; the deletion is new.
  - Fix (suggested):
    - create the project under a hidden temporary name, and rename it into place with
      `os.rename`, which fails if the target exists; or
    - make `Project.create` re-check `project.json` under the lock, and have the rollback
      remove only a directory this call created (for example a `mkdir` without `exist_ok`,
      then `rmtree` only on that).
  - A related code-read risk, not reproduced: `experiments.define` decides `made` before it
    takes the lock. A definition that fails with an `OSError` could remove an `experiments/`
    directory that a concurrent definition has just filled.

**G5, RW40: fixed.**
- Setup: the swap's second rename (`.build-*` → report id) fails with ENOSPC (typed
  `ProjectWriteError`) or EIO (raised as is). The injection fired in both cases.
- The previous report stays listed and byte-identical, and no hidden `.build-*`/`.old-*` is
  left.
- If `report_generated` was appended, a `log_recovered` record follows with the swap's outcome
  not applied. The log is `ok`, and there is no path in the error.

**G6, RW41: fixed.**
- A hash-valid revision whose model does not validate is refused by `PUT …/head`, by full id
  and by a 12-character prefix (404/422), and the head never moves.
- If it is planted as head behind the store's back, `GET` on the project, `/model`,
  `/results`, `/compliance`, `/graph/status` and `/history` all answer 422
  `project_unreadable`, with no path and no 500.

**G7, RW42: partially fixed.**
- An unreadable `project.json` names no path in `GET …` or in the listing, whether it has
  mode 000, is a directory or is a symlink loop.
- **RW47 (Low; RW42 covers `OSError` only):** a `project.json` whose `format` is foreign makes
  `Project.open` raise ``ValueError(f"{root} is not an AeroForge project")``. Both the 422
  and the listing's `error` then carry the **absolute path** of the project directory.
- **RW48 (Low, pre-existing):** with `approvals/` at mode 000:
  - `list_projects` puts ``f"{type(e).__name__}: {e}"`` into the row's `error`, which holds
    the absolute path of the approval file;
  - `GET /api/projects/demo` answers **500**, not a typed 422.

**G8, RW43: fixed.**
- The deterministic probe: `evidence.json` unseen at the first lookup. The report is listed,
  and the row was looked at a second time, under the lock.
- **The race:** two regenerators ran for 6 s while the main thread listed. There were
  hundreds of listings and **0 misses** (the test asserts more than 50 listings and 0 misses).
  It passed in 3 of 3 runs, and in the 1,526-test regression run.
- **RW49 (Info, pre-existing, found on the way):** `_report_row` calls `json.loads` on
  `evidence.json` unguarded. One report whose `evidence.json` is not JSON makes
  `GET …/reports` answer **500** for every report of the project.

**G9, RW44: fixed within its stated scope.**
- In a read-only project, the errors of analysis-run, experiment-run and report jobs name no
  path (`ProjectWriteError: the project cannot be written: Permission denied`).
- **RW50 (Info):** `_job_error` formats any other `OSError` (ENOENT, ENOTDIR, EIO, EEXIST) with
  `str(e)`, which includes its absolute filename.
  - I found no job-level trigger. Breaking `results/` (a file, or 256 two-character files)
    fails in the synchronous estimate first, which is a 500 with the traceback only in the
    server log.
  - So the risk is pinned at the unit level only.

**G10, RW45: fixed.** In a read-only projects directory, `POST /projects` answers 409. In a
read-only project and in a read-only `experiments/`, `POST …/experiments` answers 409. None of
the answers names a path.

**G11, the changed implementer assertion (RW40): legitimate.**
- `test_o13_…_restores_the_previous_report` now requires what §20's RW40 asks for: the
  previous, complete report listed, and no `.old-*` or `.build-*` left.
- The old assertion (report hidden until regenerated) was the defect.
- The test passes on main.

**G12, the security surface: holds.**
- My probe:
  - `aeroforge.server.cli.HOST == "127.0.0.1"`, and there is no `--host` option;
  - no token, or a wrong token, gives 401;
  - Host headers `evil.example`, `127.0.0.1.evil.example:<port>` and `localhost:<port+1>`
    are refused (400/421).
- Existing suites, with `web/dist` built: `tests/verify_web_r4_live.py`,
  `tests/test_server_security.py` and `tests/verify_service_http_security.py` give
  **150 passed**, 0 skipped. The CSP checks are in `verify_web_r4_live`.
- e2e `security.spec.ts` B1–B9 passed in both the `dev` and `served` projects. That includes
  B8 (the CSP on the served UI, and on reports) and B9 (no token in the server log).

**Regression run.**
- Command: `uv run pytest -q -n 4 tests/verify_web_*.py tests/test_web_*.py tests/test_server_*.py tests/verify_service_http_security.py tests/verify_service_recheck_http.py`.
- Result: **1526 passed, 9 skipped, 7 xfailed** in 138.5 s.
  - The 7 xfails are I1 plus my 6.
  - 7 of the skips are "web/dist not built", in a fresh tree before e2e built it. 1 is the
    opt-in browser check. 1 is another opt-in.
  - `verify_web_r8 test_e8_rw25_…` passed.

**Web unit tests.** `cd web && npm test` gives **Test Files 24 passed (24), Tests 221 passed
(221)**.

**e2e** (`npm run e2e`):
- **Run 1** (ports 54397/58292, before AVL and XFOIL were built into this worktree):
  **35 passed, 2 failed, 1 skipped**. The failures:
  - `navion_slice.spec.ts:33`: `node-derivatives` is `unavailable`, not `stale`;
  - `workflow.spec.ts:37`: 8 of 11 nodes are stale, the other 3 unavailable.
  - Both are the solver-backed nodes with no solver present. This is environmental, the
    same class as C22.
- **Run 2** (ports 49899/57116, after building AVL 3.52 and XFOIL 6.99 into `.tools`):
  **37 passed, 0 failed, 1 skipped**, exit 0. The skip is `security.spec.ts:217` B7 in the
  `dev` project, which passed in `served`. The known C22 failure no longer occurs on main.

### 22.3 Verdict per item

| Item (§21) | Verdict | Evidence |
|---|---|---|
| RW38 (Medium) | **fixed** | EMFILE ×7 writes, post-rename EIO ×7, `0o300` ×4 routes, the final `log.head` advance; log `ok` in every case; M1/M2 caught |
| RW38 kept marker and retarget | **fixed** (marker removed legitimately; retarget added as a verifier test) | `verify_web_r9 …a_commit_…` passes unmarked; `test_rw38_retargeted_…` |
| `_write_landed` no-op fix | **fixed** (as `_land` plus write-ahead on main) | read-only no-op `PUT …/head`: 409, files byte-identical |
| RW39 create | **fixed** (single writer), **but its rollback introduces RW46 (Medium)** | 5 fault steps; RW46 race reproducers |
| RW39 experiment | **fixed** | 3 fault steps |
| RW40 | **fixed** | ENOSPC and EIO on the second rename |
| RW40 changed assertion | **legitimate** | — |
| RW41 | **fixed** | full id and prefix refused; 6 routes give 422; M6 caught |
| RW42 (Info) | **partially fixed** | `OSError` kinds clean; RW47, RW48 |
| RW43 | **fixed** | deterministic re-check, a 6 s race with 0 misses |
| RW44 (Info) | **fixed** within its scope | 3 job kinds clean; RW50 residual |
| RW45 | **fixed** | 3 read-only trees, all 409 |

### 22.4 Defects (this round)

| ID | Severity | Origin | Where | What | Fix (suggested) | Test |
|---|---|---|---|---|---|---|
| RW46 | **Medium** (data loss) | Regression from RW39's rollback, on a pre-existing check-then-act race | `service.create_project` (free-name check outside a lock; `rmtree(root)` on any failure); `Project.create` (checks `project.json` before the lock) | Concurrent same-name creates: the loser's rollback deletes the winner's project. No model: 20/20 HTTP races left a 201 answer and no project. With a model: 50/50 gave both 409 and no project | Create under a hidden temporary name and `rename` it into place; or re-check under the lock and remove only a directory this call created | `test_rw46_…` ×2 |
| RW47 | Low | RW42 covers `OSError` only | `Project.open` → `service._open`, `list_projects` | A `project.json` with a foreign `format`: the 422 and the listing `error` carry the absolute project path | Raise without the path (base name), or have `_open` map `ValueError` text through a path-free message | `test_rw47_…` |
| RW48 | Low | Pre-existing | `service.list_projects` (`str(e)` in the row), `_summary`/`_status` | `approvals/` unreadable: the listing row's `error` holds the absolute path; `GET …/demo` answers 500 | Map `OSError` in `_summary` with `strerror`/`as_write_error`; type the 500 as 422 | `test_rw48_…` |
| RW49 | Info | Pre-existing | `report._report_row` | An unparsable `evidence.json` makes the whole report listing a 500 | Treat it like an incomplete row (listed as damaged, or skipped and logged) | `test_rw49_…` |
| RW50 | Info | Residual of RW44 | `runs._job_error` | Non-write `OSError`s are formatted with their absolute filename; no reachable job trigger found | Use `strerror` and the base name for every `OSError` | `test_rw50_…` |
| O1 | Info (design) | #18/#51 write-ahead | `_set_head` effect without an intent | A head move whose `project.json` write fails before landing answers 409, and is completed by the next recovery | Document it; or give head moves an intent and roll them back on in-process failure | `test_rw38_head_move_whose_project_json_write_never_lands_…` (passes; it pins the honest message) |

None of these is a hole in the security boundary. Token, Origin and Host checks, the CSP, the
loopback-only bind and path confinement all hold (G12). RW47, RW48 and RW50 disclose the user's
own projects path to an authenticated local client, or to an agent tier through the same
messages. That is the RW21/RW42 class, Low/Info.

### 22.5 Status recommendation

- **Web/service module: "implemented"**, and it stays there.
  - Round 10's RW38–RW45 hold on main under adversarial fault injection: RW42 partially, and
    RW44 within its scope.
  - The unit, verifier, web and e2e suites pass.
- "Numerically verified" and "benchmark validated" do not apply to this software module.
- **Round 10 is not closed, because of RW46 (Medium).** It is a data-loss regression on a
  realistic trigger: a double submit, or a human and an agent creating the same name. The
  rollback added by RW39 turns a pre-existing race into deletion of a project the API answered
  201 for.
- Recommended: a small round 11 for RW46, then RW47 and RW48 (path disclosure and a 500), with
  RW49, RW50 and an O1 doc line as follow-ups. Then a narrow re-check of RW46 with the two
  strict xfails above.

### 22.6 Process hygiene

- Product code was not edited, not even temporarily. Mutations were applied in process by a
  scratchpad pytest plugin.
- **Files in the worktree:** only this section and `tests/verify_web_r10_recheck.py`. The
  build outputs `.tools/` (AVL and XFOIL), `web/dist` and `web/.cache` (e2e home, Chromium)
  are git-ignored.
- **Ports:** 47610/47611 were never bound. e2e used 54397/58292 and then 49899/57116, picked
  at random and checked free; Playwright started and stopped its servers.
- **Processes:** `pgrep -fl recheck-web-components` printed nothing afterwards.
- **No side effects elsewhere:** no `git stash`, no git state changed, no other worktree
  touched, no sudo.
- **Note for the maintainer:** this worktree's `.venv` (created by `uv sync`) uses a
  uv-managed CPython 3.13.18 whose install directory is under `.worktrees/desktop/desktop/.cache/python`.
  That is uv's interpreter cache location on this host, not a copied environment, but it ties
  venvs to that worktree's directory.

## 23. Implementer resolution of the round-10 re-check (RW46–RW50)

- Implementer, not the verifier. Branch `fix/web-round-11` from main ab3c381. New tests:
  `tests/test_web_r11_fixes.py` (14, in-process; each fails on main and passes with the fix).
- Verifier tests: the 6 strict-xfail markers in `tests/verify_web_r10_recheck.py` (RW46 ×2,
  RW47, RW48, RW49, RW50) were removed. Their bodies are unchanged, and each passes.
  `tests/verify_web_r10_recheck.py`: **49 passed**.

| ID | Root cause | Fix | Verifier test | Own tests |
|---|---|---|---|---|
| RW46 (Medium) | `create_project` checked that the name was free outside any lock, and `Project.create` used `mkdir(exist_ok=True)` and checked `project.json` before its lock. The losing same-name creator then failed, and RW39's rollback (`rmtree(root)`) removed a directory it had not made: the winner's project. | `Project.create(..., exclusive=True)` claims the project directory with an exclusive `mkdir`. Any existing directory, even an empty one or another creator's half-made one, raises `ProjectExistsError` (a `FileExistsError`) before anything is written. A create that fails after the claim removes the directory, which this call made. `create_project` uses the exclusive create and maps `ProjectExistsError` to the same `ConflictError` (409 `conflict`) as its free-name check. Its later rollback (commit or graph failure) also removes only the directory this call claimed. The non-exclusive `Project.create` is unchanged for other callers. | `test_rw46_…` ×2 pass | exclusive create refuses an existing directory and leaves it as it was; non-exclusive create still fills an empty directory; a directory claimed between the free check and the create is a conflict and is kept; a duplicate name answers 409 `conflict`, sequentially and in 8 two-thread races (one 201, one 409, project intact) |
| RW47 (Low) | `Project.open` raised `ValueError(f"{root} is not an AeroForge project")`, and that text reached `_open`'s 422 and the listing row. | The message names no path: "project.json is not an AeroForge project (unknown 'format')". The `FileExistsError` texts of `Project.create` are path-free too. | `test_rw47_…` passes | `Project.open` on a foreign format |
| RW48 (Low) | `_summary` let an `OSError` from `approvals/` (via `_status`) escape: GET answered 500, and `list_projects` put `str(e)`, which holds the absolute filename, into the row. | `_summary` maps any `OSError` to `ProjectUnreadableError` (422 `project_unreadable`) using only its `strerror`. A listing row keeps only an `OSError`'s `strerror`. | `test_rw48_…` passes | the row's text is typed and path-free, a second project is still listed, and GET answers 422 |
| RW49 (Info) | `_report_row` called `json.loads` on `evidence.json` and indexed the result with no guard. | A row whose `evidence.json` does not parse, or lacks the string fields a row needs, is `None`. Like any other row that looks incomplete, it is checked again under the lock, then left out. The other reports are still listed. | `test_rw49_…` passes | 6 damaged shapes (not JSON, a list, wrong field types, a missing field, a non-string `compare_to`) |
| RW50 (Info) | `runs._job_error` formatted an `OSError` that is neither a write errno nor a store error with `str(e)`. | Such an `OSError` is reported as its type and `strerror`, or as `os.strerror(errno)` when there is no `strerror`. | `test_rw50_…` passes | EEXIST with a filename, an `OSError` with no strerror, and a plain `ValueError` (unchanged) |

RW39 and RW38 hold: `test_rw39_…` (5 fault steps and the experiment variants), the RW38 suite in
`tests/verify_web_r10_recheck.py`, `test_f1_rw39_…` in `tests/verify_web_r9.py` and
`tests/test_web_r10_fixes.py` all pass. No API schema changed: `schemas/openapi.json` is
byte-identical after regeneration.

Docs: `docs/api.md` (the `/api/projects` row, the 422 row and the reports row) and
`docs/modules/service.md` (Limits).

Checks (all under the host's shared CPU-job limit, 8 slots):
- Every `tests/verify_web_r*.py`, `tests/verify_web_recheck_*.py`, `tests/verify_ai_agents*.py`
  and `tests/verify_components*.py`: **1508 passed, 12 skipped, 1 xfailed**. The xfail is I1, which
  is pre-existing. The skips are opt-in (`web/dist`, browser, Docker, the rsign oracle, a local
  AVL build). The two C18 Vite checks need `npm ci` in `web/` first; with it they pass.
- Fast gate `pytest -n 8 -m "not slow"`: **14312 passed, 544 skipped, 64 xfailed, 1 failed**. The
  one failure, `verify_geometry_import_r3_safety.py::test_r3_b3_per_triangle_cost_claim_after_49`,
  is an RSS-per-triangle bound that read low (95.5 MB for 347 140 triangles) under 8-way load.
  It passes on its own and touches no code changed here.
- `ruff check` is clean. `ruff format --check` reports only files that were already unformatted
  on main; the new test file is formatted.
