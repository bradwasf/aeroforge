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
- Threat model: at `147c6a5` the formal approval-integrity threat model had not yet been written on any branch, so this round checks against the verification scope only. The threat model was written later the same day (PR #18): approval integrity holds against any actor using AeroForge's APIs, MCP tools or project files through normal operations (reading, writing, copying, renaming, symlinking and text-editing files in the project directory, and copying files or log lines from another project); an adversary executing arbitrary code under the same OS account as the human-facing process is out of scope, and an actor who computes hashes over project files counts as such code. Approvals are valid only with a matching entry in the project's hash-chained log that names the project. Public statement: `docs/modules/graph.md` ("Companion: project store trust and integrity", "In and out of scope") and `docs/mcp.md`.

## Decisions this report relies on

- **Error bars and validity (accuracy policy):** Every analysis result carries units, provenance, numerical error bars where computable, model-form uncertainty from benchmark statistics, and an explicit validity status (`unvalidated` outside any validated domain); constraint verdicts must honestly bound input uncertainty rather than silently reporting `met` when the range crosses a bound.
- **Resource budgets and cancellation (hardware/cross-platform policy):** Expensive analyses expose pre-run resource estimates (`estimate()`) or honestly report `null` when no cost model exists, enforce configurable worker/memory/CPU budgets with human-only overrides, support cancellation without leaving partial results, and load heavy optional dependencies on demand.
- **GPL-3.0-or-later plugin boundary:** Runtime licence compliance is verified by inspecting mapped shared libraries (`lsof -p` / `/proc/self/maps`) during execution.
- **Approval-integrity threat model:** Summarised in the header above; see `docs/modules/graph.md` and `docs/mcp.md`.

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
| Error bars | linear verdicts vs exact interval, including the met and indeterminate edges | PASS | `test_linear_constraints_match_exact_interval` (8 cases) |
| Error bars | non-monotonic / interacting expressions | **FAIL** (D6) | `test_nonlinear_constraints_are_not_reported_met_when_range_crosses_bound` (5 cases) |
| Error bars | unquantified → `nominal_only` + reason; partial → total null; linear-sum total; domain flags → `unvalidated` | PASS | `test_unquantified_*`, `test_error_bar_combination_*`, `test_validity_*` |
| Error bars | stale inputs → `unknown`, never a number | PASS | `test_stale_inputs_give_unknown_never_a_number` |
| Error bars | single-output unit mismatch → `error` | PASS | `test_single_output_unit_mismatch_is_an_error` |
| Error bars | compound-expression unit mismatch | **FAIL** (D8) | `test_compound_expression_with_inconsistent_units_is_an_error` |
| Error bars | results carry unit, provenance, error bars, validity | PASS | `test_results_quantities_carry_the_full_uncertainty_contract` |
| Reports | evidence links only existing files with correct sha256; honest when there is no benchmark dir; plots are real SVG paths | PASS | `test_validation_evidence_lists_only_*`, `test_no_benchmarks_dir_*`, `test_plots_are_real_svgs_from_data` |
| Reports | another solver's benchmark not attributed | **FAIL** (D7) | `test_validation_evidence_does_not_attribute_other_solvers_results` |
| Reports | `validation/benchmarks/results` does not exist on this branch, so real reports link nothing | fact | `test_repo_has_no_benchmark_results_yet_so_reports_link_none` |
| Robustness | deeply nested constraint (agent draft) contained | **FAIL** (D11) | `test_deeply_nested_constraint_from_agent_draft_is_contained` (HTTP 500) |
| Budgets/cancel | settings validation (10 bad bodies, including `agent`/`assistant` injection); other config sections preserved | PASS | `test_settings_validation_rejects_bad_values`, `test_settings_write_preserves_other_config_sections` |
| Budgets/cancel | no cost model → `estimate: null`, reason "no estimate available", status `incomplete`, run allowed | PASS | `test_no_cost_model_means_no_estimate_and_no_fake_numbers` |
| Budgets/cancel | 409 `over_budget` with `details.estimate`; human override → 202, `budget_overridden` | PASS | `test_over_budget_is_409_with_estimate_and_human_override_is_recorded` |
| Budgets/cancel | cancel stops the running node; downstream nodes not run; nothing stored; thread gone | PASS | `test_cancel_stops_running_node_skips_downstream_and_stores_nothing` |
| Budgets/cancel | a cancelled report job writes nothing | PASS | `test_report_job_cancel_leaves_no_partial_report` |
| Budgets/cancel | restart behaviour documented | PASS | `test_job_restart_behaviour_is_documented` |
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
- **Accepted residual risk under the threat model:** an AI agent that also has a shell under the user's account can run `aeroforge approve` or `curl` the API. That is "arbitrary code under the same OS account" and out of scope. It should be stated explicitly when the approval-integrity threat model is written. (It now is: see the threat model in the header, `docs/mcp.md` and `docs/modules/graph.md`.)
- **Informational:** `/api/health` (`home`) and report summaries (`path`) return absolute paths. MCP internal errors return the exception text. All of this goes only to the local user or agent.

## 4. Correctness findings

| ID | Severity | Location | Finding | Test |
|---|---|---|---|---|
| D6 | **High** (error-bar core claim) | `service/service.py:1290-1313` | **Uncertainty propagation can give a false "met".** The expression half-width is a sum of per-input secants, `Σ|f(x+uᵢeᵢ) − f(x−uᵢeᵢ)|/2`. That is a first-order estimate, not a bound, but the result is labelled `basis: within_uncertainty` and reported `met`. Measured (exact range from a dense grid over the input box):<br>• `abs(x) ≤ 0.5`, x = 0 ± 1 → `met`, U = 0; true range [0, 1]<br>• `x*x` and `x**2 ≤ 0.5` → same<br>• `x*y ≥ −0.5`, x, y = 0 ± 1 → `met`, U = 0; true range [−1, 1]<br>• `1/x ≤ 10`, x = 0.5 ± 0.6 → `met`, U = 5.45; the interval contains the pole<br>The expression language explicitly allows `abs`, `min`, `max`, `sqrt`, `*`, `/` and `**`. Linear expressions are correct (8 cases, including both edges). **Fix:** evaluate the AST with interval arithmetic: outward rounding, a division-by-zero check, even powers and abs handled exactly; this gives a true bound and stays cheap. Alternatively, return `indeterminate` (or a distinct basis such as `linearised`) whenever the expression is not affine. | `test_nonlinear_constraints_are_not_reported_met_when_range_crosses_bound` |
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
used to verify the GPL-3.0-or-later plugin boundary.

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
- Replace the note with the evidence above and keep the `needs-review/ack` status until the maintainer signs off. I did not edit `policy.toml`; the maintainer owns licence policy.

## 6. What I could not verify
- **Real browsers.** The CSRF and rebinding analysis uses the Fetch standard plus curl/TestClient emulation of the requests a browser sends. Chrome's Private/Local Network Access may block some of these in Chrome. Firefox and Safari were not tested.
- **Other platforms.** Only macOS was tested; Windows and Linux were not. On Windows, loopback is also reachable by other users, so D3 applies there too.
- **Process-node cancellation.** Only cooperative thread-node cancellation was tested independently. Killing process nodes was not re-tested (the implementer's graph tests cover it).
- **Real cost models and benchmarks.** None ship on this branch, so "no estimate available" was the only real-world path. There is no `validation/benchmarks/results`.
- **The assistant against a real model endpoint.** Not run (calls to external model APIs were not permitted). I used scripted `httpx.MockTransport` endpoints.
- **Approval-integrity threat model.** Not yet written on any branch at `147c6a5`, so I could not check the implementation against its text (its content, written later, is summarised in the header).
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
regenerated (status column). The approval-integrity threat model (summarised in the header) was written on
`feat/model-graph`; the residual risk in §3 ("an agent with a shell under the user's account") is stated in
`docs/mcp.md` against it.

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


## 9. Re-check of fixes (independent verifier, second round)

- Re-checked: `feat/service` at `4af2b20` (worktree `.worktrees/recheck-service`, branch
  `verify/service-fixes`), 2026-12-10, macOS arm64 (Darwin 27.2). Fresh `uv sync --all-extras
  --all-groups` in the worktree (no copied `.venv` or `target/`).
- Verifier: an independent agent, not the implementer and not the first-round verifier. I did
  not change the implementation. New tests: `tests/verify_service_recheck_*.py`.
- Threat model: the approval-integrity threat model as written on `feat/model-graph` (PR #18): approval
  integrity holds against any actor using AeroForge's APIs, MCP tools or project files; code
  running under the user's own OS account is out of scope.

### 9.1 Expectations (written before running anything)
Written from reading `server/security.py`, `server/app.py`, `server/cli.py`, `aeroforge/cli.py`,
`service/constraint_math.py`, `service/service.py`, `service/tools.py`, `docs/api.md`,
`SECURITY.md` and §3–§4/§8 of this report. "Expected FAIL" marks a suspected defect. The outcome
column is filled in §9.2 after the runs.

| # | Expectation | Tolerance / pass rule |
|---|---|---|
| R1 | **D2 Host**: only `127.0.0.1:P`, `localhost:P`, `[::1]:P` (any case) and the two UI hosts are served. Refused (421): foreign names, trailing dot (`localhost.:P`, `127.0.0.1.:P`), missing port, wrong port, `0.0.0.0:P`, `127.1:P`, `2130706433:P`, `[::ffff:127.0.0.1]:P`, userinfo (`evil@127.0.0.1:P`), a rebinding host with a valid token. Missing Host (HTTP/1.0) or two Host headers → 400. Absolute-form request target with a foreign authority but a loopback `Host` is still token-gated (401 without token). Expected PASS. | exact status codes; state unchanged (head not approved) |
| R2 | **D1 Origin**: with a valid token, `null`, foreign, `https://127.0.0.1:47611`, `http://127.0.0.1:47612`, `http://127.0.0.1:<API port>`, a trailing-slash or upper-case variant of a UI origin, and two `Origin` headers → 403 on reads, writes and the WebSocket. Missing `Origin` + token → allowed. Expected PASS. | exact status; no state change |
| R3 | **D1 side effect**: the API's own origin is not allowed, so Swagger UI "Try it out" on `/docs` (which `docs/api.md` recommends: "use **Authorize** with the token") cannot send POST/PUT: browsers attach `Origin` to same-origin POSTs. Expected FAIL (doc vs behaviour). | 403 for a same-origin POST from `/docs` |
| R4 | **Non-preflight `OPTIONS`** skips the Origin and token checks (`security.py:288`). Expected harmless: no route accepts OPTIONS, so 405 with no state change; a foreign preflight gets no `Access-Control-Allow-Origin`. Expected PASS. | 405 / 400; head unchanged |
| R5 | **D3 token**: required on every route and method (enumerated from `app.routes`, plus HEAD), `hmac.compare_digest`, 256-bit `token_urlsafe(32)`, never accepted in query or cookie, not echoed in 401 bodies, never selected/echoed as the WS subprotocol, not in the uvicorn access log, rotated at every start, file 0600 in a 0700 dir and removed on SIGTERM and SIGINT. Expected PASS. | exact; two live starts give different tokens |
| R6 | **Token handling claims**: `SECURITY.md`/`docs/api.md` call the launch URL "one-time", but the fragment carries the long-lived bearer token itself, valid for the whole server lifetime, and `aeroforge-server` prints it on stdout (so it lands in any redirected log, created with the default umask). Expected FAIL (low; doc accuracy and log exposure). | the same URL token works after first use; stdout contains it |
| R7 | **`/docs` third-party script**: FastAPI's Swagger UI page loads JavaScript from `cdn.jsdelivr.net` (floating major, no SRI) and the docs tell users to paste the token into it. Expected FAIL (low; supply-chain exposure of the bearer token; contradicts "no outbound connections" for that page). | the served `/docs` HTML references an external script origin |
| R8 | **Body before auth** (final change): unauthenticated POST with a chunked, slow or huge body gets 401/403 without the server reading the body; a declared `Content-Length` over the limit gets 413 before anything; an authenticated streamed body over the limit gets 413 once the limit is crossed; non-JSON body with token → 415. Expected PASS. | raw ASGI: 0 body bytes received before the 401; live: response before the slow body completes |
| R9 | **WebSocket**: no token / wrong token / token in query → 401; foreign or `null` Origin with token → closed (403); rebinding Host → 421; valid token as subprotocol or Bearer → accepted with `aeroforge.v1` selected. Expected PASS (TestClient and live). | exact |
| R10 | **MCP / agent tools**: no tool returns the token, the token file path or the state dir; no tool approves, moves the head or overrides the budget; every project-scoped tool honours the `projects` allow-list (`get_run` included, D5). Expected PASS. | exact |
| R11 | **Real computation**: every tool's handler calls a service method; results, compliance and estimates change when the model changes (no hard-coded outputs). Expected PASS. | outputs differ after an edit and equal an independent recomputation |
| R12 | **D6 soundness**: for random expression trees over `+ − × ÷ **` (integer and non-integer exponents), `abs`, `min`, `max`, `sqrt`, the enclosure contains the exact value at every sampled point of the input box (corners, edges, interior). Oracle: exact `Fraction` arithmetic for rational sub-expressions and a `decimal` 110-digit evaluation with directed rounding (correctly rounded `sqrt`/`**` widened by one unit in the last place) for the rest. mpmath is not installed in the locked environment, so `decimal` replaces it. Expected PASS. | zero tolerance: a violation is any oracle enclosure lying wholly outside `[lo, hi]` |
| R13 | **D6 verdicts at the boundary**: margin interval touching 0 from above → `met`; touching from below (`hi == 0`) → `indeterminate`; strictly below → `violated`; one ulp either side of the bound flips exactly as the exact rational says; division/sqrt/non-integer power at a domain edge → `indeterminate`, never `met`; non-finite constants → never `met` within uncertainty. Expected PASS. | exact |
| R14 | **D6 report display**: the HTML/Markdown report prints the "enclosure" endpoints with `%.6g` (round-to-nearest), so a printed enclosure can be narrower than the real one (e.g. a value interval whose lower end is 0.30000000000000004 printed as 0.3). Expected FAIL (low, display only; the JSON intervals are rounded outward). | printed lower end > true lower end |
| R15 | **D4/D5/D7/D8/D9/D10/D11/D13** variants: body limit (above), `get_run` not-found parity (D5), evidence attribution by exact id only (D7), compound unit errors for `min`, `sqrt`, `**` with a dimensioned exponent or fractional result (D8), memory-budget edge strings (`1e309GiB`, `nanGiB`, `GiB`, `0x10GiB`, huge finite) exit 2 or 0 without a traceback (D9), sandbox/nosniff headers on every report file type (D10), depth/length/node limits and constant-only power towers contained (D11), restart on the same port (D13). Expected PASS. | exact |
| R16 | **Docs vs behaviour**: `SECURITY.md` says the token is required on every endpoint "except `/api/health` and the OpenAPI document"; `/docs` and `/redoc` are public too, and `HEAD` is accepted on public paths although `docs/api.md` says "`GET` only". Expected minor mismatch (nit). | text comparison |

### 9.2 Results against the expectations
Tests: `tests/verify_service_recheck_http.py`, `tests/verify_service_recheck_intervals.py`,
`tests/verify_service_recheck_agents.py`. Result: **186 passed, 6 xfailed (strict)**. With the
first-round verifier suites, the implementer's `test_server_security.py` and
`test_constraint_math.py` in the same run: 505 passed, 6 xfailed. I re-ran every xfail with
`--runxfail`, and each one fails for its stated reason (quoted in §9.3). "Live" means a real
`aeroforge-server` subprocess on a free port in 47690–47699 (127.0.0.1 only), driven with raw
sockets and the `websockets` client. 47610 was free during this run and I did not use it.
Full gate `bash scripts/check.sh` on this tree: **All checks passed**: ruff; Rust tests; pytest
939 passed, 6 xfailed (the six strict xfails below); cargo-deny; licences; notices; pip-audit.

| # | Outcome | Evidence |
|---|---|---|
| R1 Host | **PASS** | Loopback forms are served (8, including `LocalHost`, `[::1]` in upper case, padded). 22 foreign and look-alike values get 421 even with the token, including `localhost.:P`, `127.0.0.1.:P`, a missing port, `0.0.0.0`, `127.1`, `2130706433`, `[::ffff:127.0.0.1]`, `[0:…:1]`, userinfo, `:0P`, a trailing `/`, empty, `127.0.0.2`. Missing, duplicate or mixed `Host` → 400. Public paths are Host-checked too. Live: an absolute-form target naming another authority with a loopback `Host` → 401 (token still required); a loopback absolute-form target with a rebinding `Host` → 421; HTTP/1.0 without `Host` → 400; duplicate `Host` → 400. A rebinding approve with and without the token → 421, and the head stays unapproved. |
| R2 Origin | **PASS** | 13 origins get 403 on a read and on approve, with the token and 0 body bytes read: `null`, `file://`, empty, foreign, `https://` UI, ports 47612 and the API's own, trailing `/`, upper-case scheme or host, a look-alike suffix, no port, `[::1]` UI. Duplicate `Origin` → 403. The UI origins and a missing `Origin` work with the token. Live: untyped, `text/plain` and form cross-site approves → 403; `null`, `https` and same-API-origin → 403; the head stays unapproved, and the UI origin with the token then approves (200). |
| R3 Swagger POST | **FAIL as expected** → RS4 | `POST /impact` with `Origin: http://127.0.0.1:47610` and the token → 403 `forbidden_origin` |
| R4 OPTIONS | **PASS** | Every enumerated route (≥ 40 path templates from `app.routes`) gets OPTIONS with no Origin, an evil Origin or `null`: always 405 or 404, never an `Access-Control-Allow-Origin`, head unchanged. A foreign preflight → 400 with no grant; a UI preflight → 200 with the exact origin and no credentials header. |
| R5 Token | **PASS** | Every route × method (+HEAD for GET routes): no token → 401 with `WWW-Authenticate: Bearer` and 0 body bytes read; wrong token (one character changed) → 401; foreign Host → 421; `null` Origin + token → 403. Public GET paths → 200 (HEAD → 405 from FastAPI, no data). 11 malformed `Authorization` forms → 401. Lower-case `bearer` is accepted (RFC 7235: the scheme is case-insensitive). The token is never echoed. It is refused in the query (`token=`, `access_token=`) and in a cookie, and two `Authorization` headers → 401. It appears in no public or authenticated response (`/openapi.json`, `/docs`, `/redoc`, health, session, settings, assistant, project). `_token_ok` uses `hmac.compare_digest` and no `==`. The token is 43 URL-safe characters (`token_urlsafe(32)`). Live: token file 0600, directory 0700, owned by me. It is removed after SIGTERM and after SIGINT. A restart on the same port at once (D13) gives a different token, and the old token → 401. The uvicorn access log never contains the token. |
| R6 Token claims | **FAIL as expected** → RS2 | The live log contains the launch URL with the token. Its `#token=` value equals the token file, and it still works after first use (200, 200), so it is not "one-time". |
| R7 `/docs` script | **FAIL as expected** → RS1 | `/docs` references `https://cdn.jsdelivr.net/npm/swagger-ui-dist@5/swagger-ui-bundle.js`, `…/swagger-ui.css` and `https://fastapi.tiangolo.com/img/favicon.png`. It has no `integrity=` attribute. |
| R8 Body before auth | **PASS** | Raw ASGI: an unauthenticated chunked body (65 chunks) → 401 with 0 bytes pulled; a foreign Origin → 403 with 0 bytes; a declared 64 MiB → 413 with 0 bytes. With the token and a 4096 B limit, a 50 kB stream → 413 after 5000 B (within one chunk of the limit). Odd `Content-Length` values (`-1`, `abc`, `1e3`, …) → 200/400/422, never 500. 8 non-JSON content types (including none, `application/json5`, `text/json`, `application/ld+json`) → 415, head unchanged. Live: a 1 MB declared body that stalls after 10 bytes → 401 in < 3 s; a trickled chunked body → 401 in < 3 s; a declared 64 MiB → 413; an authenticated 12 MiB chunked stream → 413. |
| R9 WebSocket | **PASS** | TestClient: the token subprotocol is accepted and `aeroforge.v1` selected. A token-only offer → accepted with no subprotocol selected (the token entry is never echoed). No token, `v1` only, a wrong token, an empty token or a token in the query → 401. `null`, evil, API-origin and `https` origins with the token → close 1008. A rebinding Host → refused. Live: a subprotocol or Bearer header → `subscribed`, and the token is not in the response headers. No token → 401; evil or `null` Origin with the token → 403; `?token=` → 401; a rebinding Host handshake → 421. |
| R10 Agent tools | **PASS** | All 17 tools were called on a project at tier `execute`. The token (minted in-process and written to the state dir), the state-dir path and `api-token-` appear in no output and in no generated report file. The MCP `list_tools` equals the gateway's list, which contains no human-only name; 10 human-only names → `not_found`. All 13 project-scoped tools refuse a project outside the allow-list (and create no revision there). D5: a foreign run id and a missing run id give the same `not_found` message. `move_head`, `approve` and `by` injections → error, and the head is unchanged. |
| R11 Real computation | **PASS** | Planform area and span from the tools equal an independent y–z-arc-length trapezoid recomputation from `get_model` (rel. 1e-12); wing loading = mass/area. After an agent draft changes the tip chord to 1.5 m: area 15.4101784545 → 17.0612690032 m², recomputed independently. `C-AREA` value and margin follow it. `C-ACC` (`acc.area ≥ 16.2 m²`, ±0.25 test error bar) → `met`, `within_uncertainty`, interval [16.8112690032131, 17.3112690032131] ⊇ area ± 0.25. `estimate_run` without cost models gives "no estimate available" and `cpu_seconds: null`. Static check: every handler calls the service or the gateway policy wrapper, with no literal returns. No built-in analysis node types ship on this branch (0 node types, 0 templates by default), so this exercises the plumbing on test fixtures, not discipline solvers. |
| R12 D6 soundness | **PASS** | 1500 random expression trees (depth ≤ 3; `+ − × ÷`, integer, negative, ½ and non-integer powers, `abs`, `sqrt`, `min`, `max`, unary minus, variable exponents): 1367 finite enclosures (133 reported `indeterminate` via `Unbounded`), 21 872 sampled points (corners, edges, random interior, nominal), **0 violations, 0 undecided**. Extreme magnitudes (±1e300, subnormal, exact `Fraction` oracle), 600 examples: 0 violations; enclosures that overflow doubles are correctly turned into `indeterminate`. End to end through `evaluate_constraint`, 600 examples with random bounds and comparators: no `met` with a violating sample and no `violated` with a satisfying sample. **Oracle sensitivity (control):** a `sqrt` rounded to nearest instead of outward and a `pow` without the 4-ulp widening, each at most 1 ulp inward, are both detected (`(sqrt(0.5)) + a.x`, `((0.5) ** (0.5)) + a.x`); the first is a committed test. |
| R13 D6 boundaries | **PASS** | Margin [0, 1] → `met`; [−1, 0] → `indeterminate`; one ulp beyond the box → `violated`; one ulp inside → `indeterminate`. Double semantics: `a.x ≤ 0.3` with 0.1 ± 0.2 → `indeterminate` (the exact double sum is 0.30000000000000004…); `a.x + b.y ≤ 0.30000000000000004` → `met`, `≤ 0.3` → `violated`. Dependency cases (`x*x ≥ 0`, `x − x ≤ 0`) → `indeterminate`, which is sound. `x**2` → exact. `sqrt(2) ≥ 1.4142135623730951` → `indeterminate` (truth: violated; sound). `≤` → `met`. Poles and domain edges (`1/x` over [0, 2], `sqrt` over [−1e-300, 1e-300], `x**1.5` at 0) → `indeterminate`. `min(x, 1e309)` → `indeterminate`. `u = inf`, `nan` or −0.1 → `error`. Reported float intervals contain the exact enclosure and the nominal ± half-width. |
| R14 Report display | **FAIL as expected** → RS3 | `_cq` prints `0.1 ± 0.2 1 (enclosure [-0.1, 0.3])`; the true upper end is 0.30000000000000004 and the bound 0.3, so the printed "enclosure" suggests `met` while the status is `indeterminate`. |
| R15 D4–D13 variants | **PASS** | D8: 12 inconsistent compound expressions → `UnitMismatch`, including `min`/`max` across dimensions, `abs(m² − kg/m²)`, `0·m + kg`, dimensioned exponent or base with a variable exponent, `m²^(1/3)`, `m²^0.25`, `sqrt(sqrt(m²))`, `sqrt(m)` and `m^(2^0.5)`; 6 consistent ones → the right dimension. D11: limits hold (depth, 2000 chars, 400 nodes, arity 64). `9**9**9`, `10**400`, `x**1e308`, `(x**64)**64**64`, `/0`, `sqrt(-1)` → `error` or `indeterminate`, never 500. The worst-case valid expression (30 × `(x/3)**64` in `max`) took 0.004 s (tolerance < 5 s). D9: 10 edge strings in a subprocess (`1e309GiB`, `nanGiB`, `GiB`, `0x10GiB`, `-0GiB`, `1_000MiB`, `1e30TiB`, `" 8 GiB "`, `8gib`, `8 GB`) exit 0 or 2, never with a traceback (`-0GiB` is below the 64 MiB minimum: exit 2, clean message). D10: every file of a generated report served with the full `REPORT_HEADERS`. D5, D13: see R10 and R5. D4, D7: first-round tests and implementer tests re-run, pass. |
| R16 Docs | **partly FAIL** → RS5 | `SECURITY.md` omits `/docs` and `/redoc` from the token-free list. My HEAD expectation was wrong: the guard passes HEAD on public paths, but FastAPI answers it with 405, so the docs' "`GET` only" holds in effect. |

### 9.3 Defects found in this round
None of the original findings is open. The new defects are Low or Nit.

| ID | Severity | Location | Finding | Test (strict xfail) |
|---|---|---|---|---|
| RS1 | Low | `server/app.py:78` (FastAPI default `docs_url`/`redoc_url`); `docs/api.md:16` | `/docs` (Swagger UI) and `/redoc` load JavaScript and CSS from `cdn.jsdelivr.net` (`swagger-ui-dist@5`, a floating major version, no SRI) and a favicon from `fastapi.tiangolo.com`. `docs/api.md` tells users to paste the bearer token into Swagger's **Authorize** there. A compromised or hijacked CDN script would get the token, and with it every human capability (approve, set head, settings), defeating the D3 fix for that user. Opening the page also makes the browser contact third parties, which the "no outbound connections" stance does not mention. **Fix:** disable both pages (`FastAPI(docs_url=None, redoc_url=None)`) or serve vendored, pinned assets via `get_swagger_ui_html(swagger_js_url=…)`; drop the Authorize advice. | `test_r7_docs_page_loads_no_third_party_script` → `['https://cdn.jsdelivr.net/npm/swagger-ui-dist@5/swagger-ui-bundle.js']` |
| RS2 | Low | `server/cli.py:135-141`; `SECURITY.md`; `docs/api.md:14,41` | `aeroforge-server` prints the bearer token on stdout inside a "one-time" launch URL. It is not one-time: it is the long-lived token, valid until the server stops (the live test used it twice). Running `aeroforge-server > server.log` with the default umask (log 0644), or under a supervisor or launcher that keeps stdout, gives the token to anyone who can read that log. On a multi-user host that re-opens D3 for that setup. The token file itself is 0600, so the file is not the problem; the console copy is. **Fix:** print only the token-file path and let `aeroforge ui` open the browser (it already avoids the command line), or make printing opt-in. Call it a "launch link valid until the server stops", not "one-time". | `test_live_r6_token_not_printed_on_stdout`, `test_live_r6_launch_url_token_is_one_time` |
| RS3 | Low | `service/report.py:101-107, 124-133` (`_fmt`, `_cq`) | The HTML/Markdown report prints the interval "enclosure" endpoints and the ± half-width with `%.6g`, which rounds to nearest. The printed enclosure can therefore be narrower than the real one. Example: 0.1 ± 0.2 vs a bound of 0.3 prints `enclosure [-0.1, 0.3]`, which reads as `met`; the true upper end is 0.30000000000000004 and the status is `indeterminate`. The JSON API is correct (outward-rounded floats). This is display only, but it is the accuracy-policy evidence document. **Fix:** round lower ends toward −∞ and upper ends and half-widths toward +∞ when formatting, e.g. `Decimal` with `ROUND_FLOOR`/`ROUND_CEILING` at 6 significant digits. | `test_printed_enclosure_is_not_narrower_than_the_real_one` |
| RS4 | Nit | `docs/api.md:16` vs `server/security.py:236` | The docs recommend Swagger UI with Authorize, but a same-origin POST or PUT from `/docs` carries `Origin: http://127.0.0.1:<API port>`, which is not on the allow-list → 403. GETs work. This is the correct security behaviour, so the doc should change, or the point disappears with the RS1 fix. | `test_r3_swagger_try_it_out_post_from_docs_page_works` |
| RS5 | Nit | `SECURITY.md:5` | The token-free list names `/api/health` and "the OpenAPI document" only; `/docs`, `/docs/oauth2-redirect` and `/redoc` are public too. They hold no data, but see RS1. | `test_r16_security_md_lists_every_public_path` |

Observations (not defects, no test needed):
- **Float cancellation in the nominal value.** `a.x + 1e16 + 1 - 1e16 ≤ 0.5` with x = 0 ± 0 reports value 0.0 and margin +0.5 (double arithmetic) with `uncertainty` 1.0, interval [1, 1] and status `violated`. The verdict follows the exact value (1), and value ± uncertainty still covers it, so the error-bar contract holds. Only the nominal margin's sign disagrees with the status. Worth one sentence in `docs/modules/service.md`.
- **Double semantics of decimal literals.** `0.1 ± 0.2 ≤ 0.3` is `indeterminate` because 0.1 + 0.2 in exact double arithmetic exceeds the double 0.3. This is correct under the documented semantics and may surprise users; worth documenting.
- **Non-SI plugin outputs.** The compound-expression unit check compares dimensions only, not scale factors. It relies on the node contract that outputs are SI (`graph/node.py` `output_units`). This is latent: no node types ship on this branch.
- **`Interval.pow`** trusts the platform `pow` to within 4 ulp (documented). Validated here on macOS libm only.
- **Slow request headers** (slowloris on the header phase) are handled by uvicorn/h11, not the guard. Not tested; this is a local-only DoS, out of the guard's scope.

### 9.4 Status of the original findings
| ID | Status after re-check | Basis |
|---|---|---|
| D2 | **fixed** | R1, R9; live rebinding approve with and without the token → 421 |
| D1 | **fixed** | R2, R4, R8; independent of FastAPI's `strict_content_type` (415 at the guard) |
| D3 | **fixed**, with residual RS2 (console/log copy of the token) and RS1 (`/docs`) | R5, R6, R7, R10 |
| D4 | **fixed** | R8, raw and live |
| D5 | **fixed** | R10 (message parity, unrestricted agent still sees all) |
| D6 | **fixed and sound** | R12, R13 (independent oracle, 0 violations; mutation control); display issue RS3 |
| D7 | **fixed** | first-round and implementer tests re-run; no new variant found |
| D8 | **fixed** | R15 (18 compound cases) |
| D9 | **fixed** | R15 (10 edge strings in a subprocess) |
| D10 | **fixed** for served files | R16 report headers on every file; on-disk `report.html` has no CSP (see 9.6) |
| D11 | **fixed** | R15 |
| D13 | **fixed** | live immediate restart on the same port |

### 9.5 Recommended status and merge recommendation (PR #31)
- **Recommended status:**
  - Service/HTTP/MCP layer: **numerically verified**. Independent reviewer; every original defect re-tested with variants; D6 checked against an independent high-precision oracle with stated (zero) tolerance.
  - Not "benchmark validated": no shipped solver nodes or benchmark data on this branch.
  - RS1–RS3 stay open as Low.
- **Merge recommendation: merge PR #31.** No Critical, High or Medium defect is open, and the CRITICAL D2 and the High D1, D3 and D6 are fixed and hold under the variants above. Before or right after merging, I recommend:
  1. RS1: one line, disable `/docs` and `/redoc` or vendor their assets.
  2. RS2: stop printing the token, or say "valid until the server stops".
  3. RS3: outward formatting in the report.
- **Integration caveat:** `feat/web` at `9f14a94` does not implement the token bootstrap yet (no `Authorization` header, no WS subprotocol). After #31 lands, the web IDE gets 401 on every `/api` call until `feat/web` adds the `docs/api.md` "Web UI token bootstrap". Merge #31 together with, or just before, that `feat/web` change.

### 9.6 Assessment of the planned follow-ups
**Configurable WebSocket origin allow-list for alternate UI ports.** The need is real: `web/vite.config.ts` on `feat/web` already honours `AEROFORGE_UI_ORIGIN`, while the API hard-codes `ALLOWED_ORIGINS`. Conditions for it to be safe:
1. It must be **one list feeding all four consumers**:
   - the Host allow-list (`allowed_hosts`);
   - the HTTP Origin check;
   - CORS `allow_origins`;
   - the WebSocket handler's own defence-in-depth check (`app.py:394`), which compares against the module constant.
   A WebSocket-only list would leave HTTP returning 403 for the same UI. A guard-only list would still be closed with 1008 by the handler.
2. **Validate each entry at start-up**:
   - scheme `http` (or `https`);
   - host exactly `127.0.0.1`, `localhost` or `[::1]`, with an explicit port;
   - no path, userinfo or wildcard, and never `null`.
   `allowed_hosts()` adds each origin's host to the Host allow-list, so a non-loopback origin such as `http://mybox.local:5173` would re-open DNS rebinding (D2) for that name; only the token would still stand.
3. Set it **only at start-up by the human** (CLI flag or `config.json`), never through `PUT /api/settings` or any agent tool.
4. The launch URL and `aeroforge ui` should use the configured origin.

The R2/R9 matrices in `verify_service_recheck_http.py` parametrize over `ALLOWED_ORIGINS` and can be reused. Done this way, it is low risk.

**Report CSP header.** Served report files already carry `CSP: sandbox; default-src 'none'; …`, `nosniff` and CORP (D10; checked on every file type here). The gap is a report opened **from disk** (`file://`) or rendered from `srcdoc`/`blob:` in the IDE. Neither path gets HTTP headers.
- A `<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">` as the first element of `<head>` in `report.html` is worthwhile defence in depth.
- Browsers ignore `sandbox` and `frame-ancestors` in a `<meta>` CSP. The IDE must therefore keep the `<iframe sandbox>` (no `allow-scripts`, no `allow-same-origin`) that `docs/api.md` step 5 prescribes.
- Inline SVG plots are unaffected (no external fetches).
- It does not conflict with the existing header: both apply and the stricter wins.

Low priority; not a merge blocker.

### 9.7 What I could not verify
- Real browsers (Chrome Private/Local Network Access, Firefox, Safari): the request forms are emulated with raw sockets, TestClient and the `websockets` client.
- Windows: the token-file ACL and `SO_EXCLUSIVEADDRUSE` restart.
- The web UI token bootstrap: not implemented on `feat/web`.
- An mpmath oracle: mpmath is not in the locked environment, and I did not add dependencies. The `decimal` oracle (110 digits, directed rounding) replaces it and is shown to detect 1-ulp errors.
- Slow request headers at the uvicorn layer.
- FastAPI versions other than the locked 0.166.0.

### 9.8 Process hygiene
- Servers I started: one `aeroforge-server` subprocess per live test, on ports from 47690–47699 (127.0.0.1 only). Each was stopped in a `finally` (SIGTERM, SIGINT for the rotation test, kill only after a 20 s timeout). `pgrep -fl aeroforge.server.cli` after the runs: none left.
- I touched no process that I did not start. I did not use 47610 or 47611.
- I made no implementation changes. Only `tests/verify_service_recheck_*.py` and this section were added.
