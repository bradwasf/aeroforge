# Independent verification — service, HTTP API, MCP, assistant, reports (T09, PR #31)

- Verified: `feat/service` at `147c6a5` (worktree `verify/service`), 2026-12-10, macOS arm64
  (Darwin 27.2), Python 3.13, FastAPI 0.166.0, Starlette 1.10.0, uvicorn 0.56.0, matplotlib 3.11.2.
- Verifier: an independent agent (not the implementer). I did not rely on the implementer's claims.
  Every result below comes from a test or command I ran.
- New tests: `tests/verify_service_http_security.py`, `tests/verify_service_agents.py`,
  `tests/verify_service_correctness.py`, `tests/verify_service_runtime.py`.
  Result: **165 passed, 20 xfailed (strict)**. Each xfail is a confirmed defect, and I re-ran each
  one with `--runxfail` to check that it fails for the stated reason.
- **I made no changes to the implementation.**
- **Fix status (added by the implementer after verification, 2026-12-10):** every defect
  D1–D11 and D13 is fixed on `feat/service`; see §8. All 20 strict xfails were removed and pass.
  Test adaptations required by the fixes are listed in §8.2; none weakens an assertion.
- Threat model: the one in the verification brief. D-019 is cited for it, but I could not find
  D-019 in `DECISIONS.md` on any branch: `git log --all -S"D-019"` returns nothing.

## 1. Expectations (written before any check)
I wrote these from code reading before running anything. The outcome column was added afterwards.

| # | Expectation | Outcome |
|---|---|---|
| E1 | A foreign `Host` (DNS rebinding) should be refused; expected FAIL (no Host check in `app.py`) | as expected: **FAIL** (D2) |
| E2 | A foreign `Origin` on a state-changing request should be refused; expected FAIL (CORS only) | as expected: **FAIL** (D1/D2) |
| E3 | A cross-site POST with no Content-Type should be refused; expected FAIL | **wrong expectation, but the risk is real**: FastAPI 0.166 refuses it (`strict_content_type`). FastAPI 0.115.0 and 0.115.14, both allowed by `fastapi>=0.115`, execute it (D1) |
| E4 | `text/plain` / form bodies are not parsed as JSON; expected PASS | PASS |
| E5 | CORS: exact origins, no wildcard, no credentials; expected PASS | PASS |
| E6 | WebSocket rejects a foreign `Origin` (and `null`); expected PASS | PASS (TestClient and live uvicorn) |
| E7 | A body over 10 MB gets 413; expected FAIL | as expected: **FAIL** (D4) |
| E8 | No path traversal in project, revision, report, report file, experiment or export names; expected PASS | PASS (raw un-normalised paths, like `curl --path-as-is`) |
| E9 | No pickle, `yaml.load` or `eval` of untrusted data; expected none | none. The constraint expressions use an AST whitelist |
| E10 | User text in `report.html` is HTML-escaped; expected PASS | PASS |
| E11 | No secrets in errors; absolute paths in `/api/health` and report summaries | as expected (informational) |
| E12 | The HTTP API has no credential at all; expected FAIL for other local users | as expected: **FAIL** (D3). Session crypto: PASS |
| E13 | MCP: no approve tool, injected arguments rejected, tiers enforced server-side, no budget override; `get_run` bypasses the project allow-list | PASS, except **D5** |
| E14 | Assistant: off by default, key from a named env var only and never exposed, `ai_hypothesis` label, no network when disabled | PASS |
| E15 | No telemetry and no outbound connections | PASS (socket guard in tests; `lsof` on the live server) |
| E16 | Secant uncertainty propagation is not a bound for non-monotonic or interacting expressions; expected FAIL | as expected: **FAIL** (D6) |
| E17 | Linear verdicts and boundaries are correct | PASS |
| E18 | Compound expressions are not unit-checked; expected FAIL | as expected: **FAIL** (D8) |
| E19 | OpenAPI file matches the code; the staleness test is real; reports POST is 202 + RunInfo | PASS |
| E20 | Settings validation | PASS. Lax coercion (`"4"` → 4, `true` → 1) is accepted; noted, not a defect |
| E21 | Over budget gives 409 `over_budget`, overridable by a human only, never by an agent | PASS |
| E22 | Cancellation stops the node and stores nothing; a cancelled report leaves no files | PASS (cooperative thread node) |
| E23 | In-memory jobs and restart behaviour are documented | PASS (`docs/modules/service.md:128`) |
| E24 | Optional-import test is real | PASS. Independent version also blocks `httpx`/`mcp_types` |
| E25 | Benchmark evidence attribution may over-match | as expected: **FAIL** (D7) |
| E26 | matplotlib closure is GPL-3.0-or-later compatible | confirmed (§5) |

## 2. Pass/fail table with evidence
All tests are in `tests/verify_service_*.py`. "live" means a real `aeroforge-server` on
127.0.0.1:47640, driven with curl and websockets. 47610 was occupied by a process I did not start.

| Area | Check | Result | Evidence |
|---|---|---|---|
| CSRF | untyped cross-site POST: approve `head`, forge change, create project, assistant chat | PASS on FastAPI 0.166; **FAIL on 0.115.x** (D1) | `test_csrf_untyped_body_*`; live: `no-CT cross-site approve: 422`; probe on fastapi 0.115.0/0.115.14: `200 executed: ['csrf']` |
| CSRF | `text/plain`, form-urlencoded | PASS | `test_text_plain_body_is_not_parsed_as_json`, `test_form_urlencoded_body_is_not_parsed` |
| Origin | foreign Origin + JSON refused server-side | **FAIL** (D1) | `test_foreign_origin_state_change_is_refused_server_side` (xfail: 200) |
| Rebinding | foreign Host refused | **FAIL** (D2) | `test_foreign_host_header_is_rejected[*]`, `test_dns_rebinding_cannot_read_and_approve`; live: `rebinding GET revisions: 200`, `rebinding approve: 200 head: a279ef23ea22 approved` |
| Local users | approval needs a credential | **FAIL** (D3) | `test_approval_needs_a_credential_not_just_loopback_access` (xfail: 200) |
| CORS | foreign preflight gets no ACAO; allowed origins echoed exactly; no credentials; look-alikes refused | PASS | `test_cors_*`, `test_allowed_origins_are_exact_literals` |
| WebSocket | foreign, `null` and rebinding origins closed; IDE origin accepted | PASS | `test_ws_*`; live: evil → 403, null → 403, rebinding page → 400, `:47611` → accepted |
| Size | 413 for >10 MB | **FAIL** (D4) | `test_oversized_body_is_refused_with_413`; live: 30 MB body parsed, 422 |
| Traversal | project, revision, report id, report file, experiment, export filename | PASS | `test_*_traversal_*` (raw ASGI paths), `test_export_filename_header_is_safe`; live `--path-as-is` → 404/422 |
| Deserialisation | no pickle, yaml or eval | PASS | grep of `python/aeroforge`; constraint AST whitelist (`model/aircraft.py:709`) |
| XSS | project name, revision message, requirement title, constraint description in HTML and SVG | PASS | `test_report_html_escapes_user_text` |
| Report headers | CSP/sandbox and nosniff on report files | **FAIL** (D10) | `test_report_responses_are_sandboxed` |
| MCP tools | no human-only tool at any tier; hidden or mangled names unknown | PASS | `test_no_human_only_tool_is_listed_at_any_tier`, `test_hidden_or_mangled_tool_names_are_unknown` (15 names) |
| MCP args | `move_head`, `by`, `author_kind`, `approve`, `status`, `override_budget`, `background` injections rejected | PASS | `test_propose_change_rejects_injected_fields`, `test_other_tools_reject_injected_fields` |
| MCP paths | `../`, `*`, absolute paths, JSON-pointer escape | PASS | `test_path_tricks_in_tool_arguments` |
| MCP tiers | unlisted tools refused server-side; run allow-list covers ancestors | PASS | `test_unlisted_tool_calls_are_refused_server_side`, `test_run_allowlist_covers_ancestors` |
| MCP projects | allow-list on `get_model` and `list_projects` | PASS | `test_project_allowlist_blocks_other_projects` |
| MCP projects | allow-list on `get_run` | **FAIL** (D5) | `test_get_run_respects_project_allowlist` |
| Budget | agent cannot override via MCP or in-process; human override recorded | PASS | `test_agent_cannot_override_budget_via_mcp`, `test_agent_principal_cannot_override_budget_even_in_process` |
| Sessions | forged tag, tampered user or session id, other-instance session, fresh authority: all rejected | PASS | `test_forged_and_tampered_sessions_are_rejected` |
| Sessions | a real session replayed inside agent scope cannot approve, move head, change settings or mint | PASS | `test_replaying_a_real_session_inside_agent_scope_is_refused` |
| Sessions | `secrets.token_bytes(32)` HMAC-SHA256 key per instance; `hmac.compare_digest`; no custom crypto | PASS | `test_session_tags_are_hmac_sha256_with_per_instance_random_keys`, `test_identity_module_uses_secrets_and_constant_time_compare` |
| Assistant | disabled by default, 503, no HTTP client constructed | PASS | `test_assistant_disabled_by_default_makes_no_network_call` |
| Assistant | approve, set_head, move_head, bad JSON, list args and update_settings tool calls all fail; text labelled `ai_hypothesis` | PASS | `test_assistant_cannot_approve_by_any_tool_call` |
| Assistant | key absent from `/api/assistant`, `/api/settings`, `/api/health`, error bodies, `config.json`, reports and every file under home; sent only as Bearer to the configured URL | PASS | `test_api_key_is_never_exposed` |
| Assistant | config rejects key fields, bad env names, non-http URLs | PASS | `test_assistant_config_rejects_secrets_and_bad_values` |
| Network | a full run + report + compliance flow opens no socket; no network client outside `aeroforge/ai` | PASS | `test_full_flow_makes_no_outbound_connection`, `test_library_has_no_network_client_outside_the_assistant`; live `lsof -p` shows loopback only |
| D-015 | linear verdicts vs exact interval, including the met and indeterminate edges | PASS | `test_linear_constraints_match_exact_interval` (8 cases) |
| D-015 | non-monotonic / interacting expressions | **FAIL** (D6) | `test_nonlinear_constraints_are_not_reported_met_when_range_crosses_bound` (5 cases) |
| D-015 | unquantified → `nominal_only` + reason; partial → total null; linear-sum total; domain flags → `unvalidated` | PASS | `test_unquantified_*`, `test_error_bar_combination_*`, `test_validity_*` |
| D-015 | stale inputs → `unknown`, never a number | PASS | `test_stale_inputs_give_unknown_never_a_number` |
| D-015 | single-output unit mismatch → `error` | PASS | `test_single_output_unit_mismatch_is_an_error` |
| D-015 | compound-expression unit mismatch | **FAIL** (D8) | `test_compound_expression_with_inconsistent_units_is_an_error` |
| D-015 | results carry unit, provenance, error bars, validity | PASS | `test_results_quantities_carry_the_full_d015_contract` |
| Reports | evidence links only existing files with correct sha256; honest when there is no benchmark dir; plots are real SVG paths | PASS | `test_validation_evidence_lists_only_*`, `test_no_benchmarks_dir_*`, `test_plots_are_real_svgs_from_data` |
| Reports | another solver's benchmark not attributed | **FAIL** (D7) | `test_validation_evidence_does_not_attribute_other_solvers_results` |
| Reports | `validation/benchmarks/results` does not exist on this branch, so real reports link nothing | fact | `test_repo_has_no_benchmark_results_yet_so_reports_link_none` |
| Robustness | deeply nested constraint (agent draft) contained | **FAIL** (D11) | `test_deeply_nested_constraint_from_agent_draft_is_contained` (HTTP 500) |
| D-018 | settings validation (10 bad bodies, including `agent`/`assistant` injection); other config sections preserved | PASS | `test_settings_validation_rejects_bad_values`, `test_settings_write_preserves_other_config_sections` |
| D-018 | no cost model → `estimate: null`, reason "no estimate available", status `incomplete`, run allowed | PASS | `test_no_cost_model_means_no_estimate_and_no_fake_numbers` |
| D-018 | 409 `over_budget` with `details.estimate`; human override → 202, `budget_overridden` | PASS | `test_over_budget_is_409_with_estimate_and_human_override_is_recorded` |
| D-018 | cancel stops the running node; downstream nodes not run; nothing stored; thread gone | PASS | `test_cancel_stops_running_node_skips_downstream_and_stores_nothing` |
| D-018 | a cancelled report job writes nothing | PASS | `test_report_job_cancel_leaves_no_partial_report` |
| D-018 | restart behaviour documented | PASS | `test_job_restart_behaviour_is_documented` |
| Imports | server, run, report and export with httpx, mcp, mcp_types, matplotlib, pyarrow, aerosandbox, neuralfoil, casadi blocked; none imported | PASS | `verify_service_runtime.py` (raw ASGI, plus a control showing the blocker works) |
| OpenAPI | committed file == `render()`; every `/api` route and method present; the staleness test detects an added route | PASS | `test_openapi_file_matches_code_and_covers_every_route`, `test_staleness_check_detects_a_changed_schema` |
| Breaking change | `POST …/reports` documented as 202 + `RunInfo` in schema and `docs/api.md` | PASS | `test_reports_post_is_202_job_in_schema_and_docs` |
| CLI | exit codes 0 / 1 (failed node) / 2 (service error) | PASS | `test_cli_exit_codes`, `test_cli_run_with_failing_node_exits_1` |
| CLI | malformed `--memory-budget` | **FAIL** (D9) | `test_cli_malformed_memory_budget_is_a_clean_error` |

## 3. Security findings (rated)

| ID | Severity | Location | Finding | Test |
|---|---|---|---|---|
| D2 | **Critical** | `python/aeroforge/server/app.py:61` (no Host check anywhere in `create_app`) | **DNS rebinding.** The API accepts any `Host` header. A web page the user visits can rebind its own hostname to 127.0.0.1; its requests are then same-origin, so JSON bodies need no preflight and responses are readable. It can then read every project and revision and **approve the head revision as the human user**. I confirmed this on a live uvicorn server: `Host: attacker.example:47640` + `Origin: http://attacker.example:47640` → approve returned 200 and the head became `approved`. The WebSocket is not affected (its Origin check refuses the rebinding origin). **Fix:** a Host allow-list (`127.0.0.1:<port>`, `localhost:<port>`; Starlette `TrustedHostMiddleware` or a check that also covers the port) on HTTP and WS. | `test_foreign_host_header_is_rejected`, `test_dns_rebinding_cannot_read_and_approve` |
| D1 | **High** | `app.py:61-67`; `pyproject.toml:20` (`fastapi>=0.115`) | **No server-side Origin/CSRF defence.** `CORSMiddleware` only hides responses; it does not stop requests. The only thing that stops a cross-site "simple" POST (untyped Blob body, no `Content-Type`, no preflight) is FastAPI's `strict_content_type` default. I ran the same request against FastAPI 0.115.0 and 0.115.14, both allowed by the declared floor, and **the handler executed** (`200 executed: ['csrf']`). With such an install, any web page can `POST …/revisions/head/approve`, forge human-authored changes that move the head, or create projects, without even rebinding. **Fix:** reject state-changing requests (POST/PUT/DELETE and the WS) whose `Origin` is present and not in `ALLOWED_ORIGINS`; require `Content-Type: application/json` explicitly; raise the FastAPI floor to a version with `strict_content_type`. | `test_foreign_origin_state_change_is_refused_server_side`; probe output quoted in §2 |
| D3 | **High** (on multi-user hosts; n/a for single-user machines) | `app.py:48` (`me = session or svc.local_session()`) | **No credential.** Every TCP client of 127.0.0.1:47610 is treated as the verified human session. Any other OS user (adversary d) on the machine can approve, change settings and run over budget. "Verified local user session" is only an in-process object; nothing ties a request to it. Project files are 0600 (`atomic_write` uses `mkstemp`), so the disk is fine; the socket is the gap. **Fix:** mint a random per-start token with `secrets.token_urlsafe(32)`, write it to a 0600 file under `<home>` (or hand it to the UI through the launcher), require it on every request (header, not cookie), compare it with `hmac.compare_digest`, and send it in the WS subprotocol or the first message. This also closes D1 and D2 for writes. | `test_approval_needs_a_credential_not_just_loopback_access` |
| D10 | Low | `app.py:333-335` | Report HTML and SVG are served from the API origin, with no `Content-Security-Policy: sandbox` and no `X-Content-Type-Options: nosniff`. Escaping is correct today (I tested it), but any future escaping bug in a report would run with full API access. **Fix:** add `CSP: sandbox; default-src 'none'; style-src 'unsafe-inline'; img-src data:` and `nosniff` to report responses. | `test_report_responses_are_sandboxed` |
| D4 | Low | `server/cli.py:41`, `app.py` | No request-body size limit. A 30 MB body was read and parsed (live). This is only a local DoS. **Fix:** an ASGI middleware that rejects `Content-Length` above a limit (e.g. 16 MiB) and caps streamed bodies. | `test_oversized_body_is_refused_with_413` |
| D5 | Low | `service/tools.py:135,304` | The `get_run` tool takes no project, so it bypasses the agent's `projects` allow-list. `docs/mcp.md` says the allow-list "restricts which projects the agent can see". Exploiting it requires knowing a uuid4 run id. **Fix:** check `job.project` against `permissions.projects` in the handler. | `test_get_run_respects_project_allowlist` |
| D11 | Low | `service/service.py:1314`; `model/aircraft.py:712,779` | A constraint expression with about 5000 nested unary minus signs passes model validation but raises `RecursionError` during evaluation. `evaluate_constraint` only catches `ArithmeticError`/`ValueError`, so `/compliance` returns HTTP 500 and report generation fails for that revision. An AI agent can create such a draft through `propose_change`. **Fix:** cap expression length/depth at validation time and catch `RecursionError`, returning status `error`. | `test_deeply_nested_constraint_from_agent_draft_is_contained` |

What holds (no finding):
- **Approval is unreachable from MCP and the assistant.** I tried every path in the brief: the tool list, hidden names, argument injection, path tricks, forged, replayed and cross-instance sessions, and a real session inside agent scope. None worked.
- **No route from MCP to HTTP.** No MCP or assistant tool makes HTTP requests. The assistant endpoint comes only from `config.json`.
- **Accepted residual risk under the brief's threat model:** an AI agent that also has a shell under the user's account can run `aeroforge approve` or `curl` the API. That is "arbitrary code under the same OS account" and out of scope. It should be stated explicitly when D-019 is written.
- **Informational:** `/api/health` (`home`) and report summaries (`path`) return absolute paths. MCP internal errors return the exception text. All of this goes only to the local user or agent.

## 4. Correctness findings

| ID | Severity | Location | Finding | Test |
|---|---|---|---|---|
| D6 | **High** (D-015 core claim) | `service/service.py:1290-1313` | **Uncertainty propagation can give a false "met".** The expression half-width is a sum of per-input secants, `Σ|f(x+uᵢeᵢ) − f(x−uᵢeᵢ)|/2`. That is a first-order estimate, not a bound, but the result is labelled `basis: within_uncertainty` and reported `met`. Measured (exact range from a dense grid over the input box):<br>• `abs(x) ≤ 0.5`, x = 0 ± 1 → `met`, U = 0; true range [0, 1]<br>• `x*x` and `x**2 ≤ 0.5` → same<br>• `x*y ≥ −0.5`, x, y = 0 ± 1 → `met`, U = 0; true range [−1, 1]<br>• `1/x ≤ 10`, x = 0.5 ± 0.6 → `met`, U = 5.45; the interval contains the pole<br>The expression language explicitly allows `abs`, `min`, `max`, `sqrt`, `*`, `/` and `**`. Linear expressions are correct (8 cases, including both edges). **Fix:** evaluate the AST with interval arithmetic: outward rounding, a division-by-zero check, even powers and abs handled exactly; this gives a true bound and stays cheap. Alternatively, return `indeterminate` (or a distinct basis such as `linearised`) whenever the expression is not affine. | `test_nonlinear_constraints_are_not_reported_met_when_range_crosses_bound` |
| D8 | Medium | `service/service.py:1027` | Only single-output expressions are unit-checked. `planform.area + loading.wing_loading ≥ 1 m^2` (m² + kg/m²) is evaluated and reported `met`. **Fix:** propagate dimensions through the AST (the unit parser already exists) and return `error` on a mismatch. | `test_compound_expression_with_inconsistent_units_is_an_error` |
| D7 | Low (latent: no benchmark DB exists yet) | `service/report.py:161` | A benchmark file is attributed to a solver when the solver id is a substring of its path. `not-toy-solver-v2/case.json`, a result for `other-solver`, is linked as validation evidence for `toy-solver`. This contradicts "links only real benchmark results" once the DB exists. **Fix:** match on a path segment equal to the id, or on the JSON `solver`/`adapter` field only. | `test_validation_evidence_does_not_attribute_other_solvers_results` |
| D9 | Low | `cli.py:46` | `aeroforge settings --memory-budget abc` (or `GiB`, or `1.2.3GiB`) ends in an uncaught `ValueError` traceback instead of a usage error. **Fix:** wrap `float(num)` and raise `SystemExit` with a message. | `test_cli_malformed_memory_budget_is_a_clean_error` |

Other observations (not defects):
- If cancel is requested after the last node finished, `JobManager` marks the job `cancelled` even though its result is complete (`runs.py`, `state = "cancelled" if job.cancel.is_set()`). This is harmless.
- The CLI raises a traceback instead of exiting with 2 if it is started with `AEROFORGE_AGENT_CONTEXT=1`. It still fails closed.

## 5. Licence: matplotlib (`report` extra)
Method: read the installed distributions (`importlib.metadata`, dist-info licence files, the
bundled font licence files, and Pillow's CycloneDX SBOM). I also measured which native
libraries are mapped into the process during report generation (`lsof -p`), the same method
D-016 used.

Runtime dependency closure (non-extra `Requires-Dist`):

| Package | Version | Licence (from metadata / licence files) | GPL-3.0+ |
|---|---|---|---|
| matplotlib | 3.11.2 | Matplotlib licence agreement (PSF-style: permissive, notice retention, "summary of changes" for derivatives) | compatible: same terms as the PSF licence, which the FSF lists as GPL-compatible |
| contourpy | 1.4.0 | BSD-3-Clause | yes |
| cycler | 0.12.1 | BSD | yes |
| fonttools | 4.69.1 | MIT | yes |
| kiwisolver | 1.5.1 | BSD | yes |
| numpy | 2.5.5 | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 | yes |
| packaging | 26.4 | Apache-2.0 OR BSD-2-Clause | yes |
| pillow | 13.0.0 | MIT-CMU | yes |
| pyparsing | 3.3.3 | MIT | yes |
| python-dateutil | 4.0.0 | BSD-3-Clause | yes |
| tzdata | 2026.6 | Apache-2.0 | yes |

Bundled inside the matplotlib wheel (dist-info `LICENSE`, 1253 lines, with `Name/Files/License` sections):
- **Linked into `ft2font` (loaded by every report with plots):**
  - FreeType: FTL OR GPL-2.0-or-later. Elect GPL-2.0-or-later. FTL is also GPLv3-compatible according to the FSF.
  - HarfBuzz: MIT-Modern-Variant.
  - libraqm: MIT.
  - SheenBidi: Apache-2.0.
  - All compatible.
- **Qhull** (`_qhull.*.so`): notice and attribution conditions only. These fall within the additional terms GPLv3 §7(b)/(c) permits; I found no FSF ruling. It is **not loaded** on the report path: measured, `_qhull` is absent from the mapped libraries.
- **Fonts** are data files, not linked code:
  - DejaVu: Bitstream Vera licence, with DejaVu changes in the public domain.
  - STIX and LastResort: OFL-1.1.
  - Computer Modern: BaKoMa licence, which explicitly permits "embedding into PostScript, PDF, SVG … by using any software" with no notice.
  - The 14 PDF core-font AFMs: Adobe AFM notice.
  - Shipping fonts next to GPL code is aggregation. Glyph outlines embedded in generated SVG and HTML are output documents, which OFL, Vera and BaKoMa all permit.
- Test-only data: AMS cmr10.pfb (OFL) and Courier 10 (Bitstream-Charter). Not used.
- ColorBrewer (Apache-2.0), gist/yorick colormaps (BSD-style LLNL notice), Solarized/Qt editor (MIT), JSXTools (CC0): all permissive.

Pillow bundled libraries:
- **Loaded during report generation** (measured): libjpeg-turbo (IJG/BSD-3), liblzma (0BSD/PD), OpenJPEG (BSD-2), libtiff (libtiff), libxcb/libXau (X11), zlib-ng (Zlib). All permissive and GPLv3-compatible.
- Also bundled, per the SBOM:
  - FreeType, HarfBuzz, lcms2, libwebp, libavif, brotli: permissive.
  - FriBiDi (LGPL-2.1+, loaded only if present on the system) and libimagequant (GPL-3.0+, not in the macOS wheel's `.dylibs`): both GPLv3-compatible.

**Recommendation: accept matplotlib for the `report` extra.** No component of the closure is GPL-3.0-or-later-incompatible.
- Measured in-process native code is all permissive.
- The only custom licences are the matplotlib/PSF-style licence (compatible), Qhull (not loaded) and the font licences (data or aggregation).
- AeroForge declares matplotlib as an optional requirement and does not bundle it.

Housekeeping:
- The acknowledgement note in `licenses/policy.toml:280` is stale. It says "Not distributed today (oracle/notebooks groups)", but the audit now reports scope `extra:report`. It also calls FTL "GPL-incompatible", which is true only for GPLv2.
- Replace the note with the evidence above and keep the `needs-review/ack` status until the owner signs off. I did not edit `policy.toml`; the orchestrator owns licence policy.

## 6. What I could not verify
- **Real browsers.** The CSRF and rebinding analysis uses the Fetch standard plus curl/TestClient emulation of the requests a browser sends. Chrome's Private/Local Network Access may block some of these in Chrome. Firefox and Safari were not tested.
- **Other platforms.** Only macOS was tested; Windows and Linux were not. On Windows, loopback is also reachable by other users, so D3 applies there too.
- **Process-node cancellation.** Only cooperative thread-node cancellation was tested independently. Killing process nodes was not re-tested (the implementer's graph tests cover it).
- **Real cost models and benchmarks.** None ship on this branch, so "no estimate available" was the only real-world path. There is no `validation/benchmarks/results`.
- **The assistant against a real model endpoint.** Not run (separately billed APIs are prohibited). I used scripted `httpx.MockTransport` endpoints.
- **D-019.** Not present on any branch, so I could not check the implementation against its text.
- **Licence.** §5 is a technical assessment of the shipped licence texts, not legal advice. There is no FSF ruling on Qhull.
- **The web UI (T10).** Not present.

## 7. Process hygiene
- **Server I started:** `aeroforge-server --port 47640` (PID 9656, under `uv run` PID 9647) with a scratch home. I stopped it with `kill 9656`; afterwards 47640 was free and both PIDs were gone.
- **Ports I did not touch:** 47610 and 47611 were held by processes I did not start (PIDs 8555 and 8781). I did not touch them.
- **Probe environment:** the FastAPI 0.115.x probe ran in a throwaway `uv run --isolated` environment.

## 8. Fix status (implementer, after verification)
Added by the implementing agent on `feat/service`. The verifier's text above is unchanged. The
fixes were checked by the verifier's own tests (xfail markers removed) plus new regression
tests (`tests/test_server_security.py`, `tests/test_constraint_math.py`).

### 8.1 Defects
| ID | Status | Fix | Evidence |
|---|---|---|---|
| D2 | **fixed** | `aeroforge.server.security.LocalApiGuard`: exact `Host` allow-list (`127.0.0.1`, `localhost`, `[::1]` on the configured port, plus the UI origin hosts that the vite proxy forwards), HTTP and WebSocket, 421 (400 if missing/repeated) | `test_foreign_host_header_is_rejected`, `test_dns_rebinding_cannot_read_and_approve`, `test_foreign_hosts_get_421_even_with_the_token`, `test_lookalike_host_values_get_421`, `test_ws_rebinding_host_is_denied_421`; live: rebinding GET and approve → 421 |
| D1 | **fixed** | `Origin` allow-list on every non-public request and the WebSocket (403; `null` refused; missing `Origin` only with the token); non-empty bodies must be `application/json` (415); FastAPI floor raised to the tested `>=0.166` | `test_foreign_origin_state_change_is_refused_server_side`, `test_bodies_must_be_json`, `test_csrf_untyped_body_*`; live: untyped and `text/plain` cross-site approve → 403 |
| D3 | **fixed** | per-start `secrets.token_urlsafe(32)` token, `Authorization: Bearer` (WebSocket: subprotocol `aeroforge.token.<t>` or the header), `hmac.compare_digest`; token file `<state dir>/server/api-token-<port>` created 0600 with `O_CREAT\|O_EXCL\|O_NOFOLLOW`, removed at shutdown; one-time launch URL with the token in the fragment; `aeroforge ui`; never reachable by agent tools | `test_approval_needs_a_credential_not_just_loopback_access`, `test_every_non_public_endpoint_needs_the_token`, `test_token_file_*`, `test_agent_tools_never_return_the_token_or_its_path`; live: no-token approve → 401, file mode 0600 |
| D4 | **fixed** | body limit in the guard (`Content-Length` and streamed bodies), default 10 MiB, `--max-body-bytes`, 413 | `test_oversized_body_is_refused_with_413`, `test_declared_oversized_body_is_413_before_reading`, `test_streamed_oversized_body_is_413`; live: 64 MiB declared → 413 |
| D5 | **fixed** | `get_run` checks the job's project against `projects`; a foreign run is `not_found`, identical to a missing one. Audit: all other project-scoped tools take `project` and are checked centrally; `list_projects` filters; `list_solvers`/`list_node_types` hold no project data | `test_get_run_respects_project_allowlist`, `test_get_run_allowlist_and_no_disclosure` |
| D6 | **fixed** | verdicts from interval arithmetic with exact rational endpoints and outward rounding (`aeroforge.service.constraint_math`; Moore, Kearfott & Cloud 2009); `abs`, even powers, division by intervals containing 0 (→ `indeterminate`) handled; the secant sum is kept only as the labelled `linearised_estimate` | `test_nonlinear_constraints_are_not_reported_met_when_range_crosses_bound` (5 cases), `test_linear_constraints_match_exact_interval` (8), `test_interval_verdicts` (15), property test `test_enclosure_contains_every_exact_value` (exact rational oracle) |
| D8 | **fixed** | dimensional analysis through the whole expression tree with the unit registry; mismatches (inside the expression or against the bound) → `error` with a clear reason | `test_compound_expression_with_inconsistent_units_is_an_error`, `test_inconsistent_expressions_are_rejected_with_a_clear_message`, `test_compound_unit_check_in_compliance` |
| D7 | **fixed** | evidence attributed only by an exact solver id in JSON metadata (`solver`, `solver_id`, `adapter`, `adapter_id`; string or `{id}`); paths never used | `test_validation_evidence_does_not_attribute_other_solvers_results`, `test_benchmark_attribution_uses_exact_ids_only` |
| D9 | **fixed** | `--memory-budget` parse errors (also `inf`, `nan`, negative) → message on stderr, exit 2 | `test_cli_malformed_memory_budget_is_a_clean_error`, `test_cli_memory_budget_errors_exit_2` |
| D10 | **fixed** | report files served with `Content-Security-Policy: sandbox; default-src 'none'; img-src data:; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'`, `X-Content-Type-Options: nosniff`, `Cross-Origin-Resource-Policy: same-origin` | `test_report_responses_are_sandboxed`, `test_report_files_are_sandboxed_and_nosniff` |
| D11 | **fixed** | limits at validation time (2000 chars, depth 64, 400 nodes; function arity); evaluation also maps `RecursionError`/`TypeError` to `error` | `test_deeply_nested_constraint_from_agent_draft_is_contained` (adapted, §8.2), `test_expression_limits` |
| D13 | **fixed** | `aeroforge-server` binds the socket itself (POSIX `SO_REUSEADDR`, Windows `SO_EXCLUSIVEADDRUSE`, never `SO_REUSEPORT`) and hands it to uvicorn; clean error only if a listener really holds the port | `test_bind_listener_survives_time_wait_and_refuses_a_real_listener` (control shows the old bind fails in TIME_WAIT), live immediate restart on the same port, `test_live_server_refuses_a_port_with_a_real_listener` |

Licence housekeeping (§5): `licenses/policy.toml` now accepts matplotlib 3.11.2 for the `report`
extra (`status = "resolved"`, `accepted = true`), citing §5 as evidence; the custom licence ids
found only in the matplotlib wheel are on the review list so they stay blocked for any other
package. `scripts/license_audit.py` reports matplotlib `accepted`; `THIRD_PARTY_NOTICES.md` was
regenerated (status column). D-019 now exists on `feat/model-graph`; the residual risk in §3
("an agent with a shell under the user's account") is stated in `docs/mcp.md` against it.

### 8.2 Test adaptations (verifier tests)
Needed because the fixes add layers in front of the behaviour the tests probed. No assertion was
loosened; every security assertion about state (head unchanged, nothing created) is kept.
- All HTTP tests use `tests/api_client.py`: loopback `Host` (`127.0.0.1:47610`) and the app's
  token. Starlette's `websocket_connect` hard-codes `ws://testserver`, so the helper joins WS
  URLs with `base_url`. `raw_get` and the runtime script send the token header.
- `test_csrf_untyped_body_cannot_chat_with_assistant`, `test_text_plain_body_is_not_parsed_as_json`,
  `test_form_urlencoded_body_is_not_parsed`: expected status 422 → **403**, because the Origin
  check now refuses these cross-site requests before any parsing (and independent of FastAPI).
  `test_bodies_must_be_json` covers the content-type rule itself (415).
- `test_approval_needs_a_credential_not_just_loopback_access`: sends from a client without the
  token (the shared fixture now carries one).
- `test_dns_rebinding_cannot_read_and_approve`, `test_foreign_host_header_is_rejected`: the
  attacker client carries the valid token too, which makes them stricter (the Host check alone
  must stop them); token-less variants are in the new tests and the live test.
- `test_deeply_nested_constraint_from_agent_draft_is_contained`: the verifier's version stored the
  5000-level draft and expected compliance `error`. The required fix rejects it at validation, so
  the test now asserts `invalid_request`, no new revision, compliance 200, and `error` for the same
  expression evaluated without validation (`model_construct`).

### 8.3 Still open / not verified
- Real browsers were not driven (Chrome Private Network Access, Firefox, Safari). The web UI
  bootstrap (`docs/api.md`, "Web UI token bootstrap") is not implemented yet; it belongs to
  `feat/web`. Until then the web IDE gets 401 from this branch.
- Windows: token-file ACL reliance and `SO_EXCLUSIVEADDRUSE` restart behaviour are documented but
  untested.
- FastAPI versions other than 0.166.0 were not tested; the floor is that version. The guard's
  content-type rule does not depend on FastAPI.

