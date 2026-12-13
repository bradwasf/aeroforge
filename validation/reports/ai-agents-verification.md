# AI agents (T25, PR #47) — independent verification

Verifier: independent review sub-agent. Branch `verify/ai-agents`, based on `feat/ai-agents` @ 0d1cb7f.

## Decisions this report relies on

- **Local agent-CLI discovery and port from T3 Code:** AeroForge detects locally installed agent CLIs via login-shell PATH, known install paths, and fingerprint-cached version probes, drives them as subprocesses using the user's own logins with only AeroForge MCP tools and `ai_hypothesis`-labelled output, keeps a custom OpenAI-compatible endpoint, stays local-only with no telemetry or credential reading, and credits the MIT-licensed T3 Code port factually without T3 branding.
- **Autonomous `agent` tier and always-present assistant:** Adds an `agent` tier above `execute` (`create_project`, `apply_change`, graph editing, `run_analyses`, `generate_report`, file import, `revert_to`) with `agent_applied` revisions (never `human_approved`, no self-approval, per-session undo, round/time/run limits, process-tree cancel, no weapon-specific functionality). The assistant has no `enabled` gate: it is always present, auto-picks the first detected signed-in provider (persisted via picker), shows one calm inline line and re-scan button when unconnected, starts built-in chats in Agent mode with a propose-only toggle, keeps external MCP clients on configured tier (default `propose`), and leaves the rest of the app working without an agent.
- **Provider restriction and consent policy (Round 2):** ACP drivers (Antigravity, Gemini CLI) never grant `session/request_permission` (always cancel) and decide stops from structure (`kind`, MCP server identity, `rawInput`) on both `tool_call` and `tool_call_update`; every driver uses an allow-list of AeroForge MCP tools only. Providers whose built-in tools can all be disabled via documented flags (Claude Code, OpenCode, Codex, Gemini CLI) have `full` restriction and fail closed when flags/versions are missing; `partial` providers (Antigravity) launch sandboxed in an empty temp folder with telemetry off and require one-time per-binary-fingerprint in-panel consent stating what can run and that it can read AeroForge's token. Tests never execute real agent CLIs.

## 0. Expectations and pass/fail criteria (committed before any test was run)

Each criterion is PASS only if it is demonstrated by an executed check (test or probe) or, where
marked *(code read)*, by a cited line of code. Anything else is FAIL or NOT VERIFIED; it is never
assumed.

### E1 Detection
- E1.1 Login-shell PATH capture works for zsh, bash and fish (each one present on this host).
  It uses markers, so rc-file noise is ignored.
- E1.2 A broken rc file (non-zero exit or syntax error) still gives a usable PATH, or falls back
  cleanly: no exception, and no hang.
- E1.3 A slow rc file is bounded by a timeout. Detection never blocks longer than the documented
  bound (including the retry).
- E1.4 A missing or empty `SHELL` falls back to the passwd entry or the process PATH, with no
  exception.
- E1.5 `AEROFORGE_AGENT_PATH` replaces the PATH entirely. No CLI outside it is found.
- E1.6 The version cache is invalidated when the binary is replaced: same path, new
  content/mtime/inode. A stale version is a FAIL.
- E1.7 Version parsing is correct on real-world `--version` strings for each CLI, plus garbage.
- E1.8 Sign-in detection only runs the CLI's own status command. No AeroForge code opens files
  under `~/.claude`, `~/.codex`, `~/.config/opencode`, `~/.gemini` or Antigravity data
  *(code read + grep)*.
- E1.9 Non-executable files are not detected. Symlinks resolve. Paths with spaces work.
  Windows `.cmd`/`.exe` handling is correct *(code read)*.

### E2 Launch arguments
- E2.1 For each provider, the argv matches the T3 Code source at 90840d7f wherever it claims to
  port it. Every flag used exists in the real CLI's `--help` (where installed).
- E2.2 Claude: built-in tools off, only AeroForge's MCP server, strict MCP config, no user
  hooks, plugins or settings beyond what the CLI cannot disable.
- E2.3 OpenCode: the serve port is bound to 127.0.0.1 and needs a password. Wildcard
  deny-all-but-aeroforge rules are present.
- E2.4 ACP: fs and terminal capabilities are not advertised, and fs/terminal requests are
  refused.
- E2.5 A turn stops on ANY non-AeroForge tool use, for every provider. Checked with fakes that
  emit a built-in tool event.
- E2.6 The test suite never executes a real agent CLI. Checked with sentinel fakes placed ahead
  of a PATH that also contains the real CLIs.

### E3 Agent tier
- E3.1 Every write tool goes through `AgentGateway` and the tier check *(code read + probe)*.
- E3.2 Agent commits carry `agent_applied` and never `human_approved`.
- E3.3 No tool, argument, project content or setting lets the agent approve its own work or
  raise its tier, budget or limits.
- E3.4 Session undo restores every touched project to its starting head and graph after many
  changes. It handles partial failure: one project unreadable or unwritable, then retry.
- E3.5 The round limit (200) and the wall limit (3600 s) are enforced. Cancel during a running
  tool kills the process tree and leaves no orphan.
- E3.6 The activity log reports exactly the calls made, including refusals, in order.
- E3.7 409 `project_unwritable`, 422 `project_unreadable` and the dangling head give typed
  errors on every agent route. No 500s, and no traceback in a body.

### E4 Security
- E4.1 The bridge needs the per-turn token, checks Host, refuses Origin, caps the body size and
  is bound to loopback.
- E4.2 The assistant HTTP routes have the same auth, Host, Origin and CSRF protection as the
  rest of the API.
- E4.3 No request smuggling or keep-alive desync on the bridge: Content-Length, chunked and
  pipelined requests.
- E4.4 Injected instructions in project data cannot widen tool access, because tools are fixed
  by tier and not by prompt.
- E4.5 No secrets (bridge token, OpenCode password, API key) appear in argv, events or logs.
  Logged text is escaped.
- E4.6 There is no telemetry and no outbound network call from AeroForge code *(code read +
  grep)*.

### E5 Always-present assistant (no enable switch)
- E5.1 There is no `enabled` flag in config, API schema or UI that gates the assistant.
- E5.2 When nothing is installed or signed in, the UI shows one quiet line. There is no
  modal, toast or banner, and the rest of the app works (Playwright).
- E5.3 The built-in chat defaults to Agent mode (Playwright + API).

### E6 Licensing and attribution
- E6.1 The MIT notice text is verbatim and complete, with the correct copyright line, in
  THIRD_PARTY_NOTICES Part D, `licenses/texts/t3code-MIT.txt`, SOURCES.md and the file headers.
- E6.2 Three spot-checked ported files match their declared upstream sources.
- E6.3 No "T3" names or branding appear in any UI string or product string (grep of web/src
  and of the Python user-facing strings).

### E7 Regression
- E7.1 All suites inherited from feat/web pass, with no tolerance loosened and no test
  removed. Every changed assertion is justified.
- E7.2 The 3 tests rewritten for the removed assistant API: the change keeps the original
  security intent.
- E7.3 `scripts/check.sh` passes in full.

### Assessment requested by the maintainer
- A1 For Codex, Antigravity and Gemini in the mode AeroForge launches them in: what built-in
  tools can still run (file read, shell, network), as which user, and can it be restricted
  further with public flags? Evidence: `--help` of the installed CLIs, the T3 Code source,
  public docs.

Defects: each one gets a strict `xfail` with a minimal reproducer, in
`tests/verify_ai_agents.py`.

---

## 1. Verdict

**Status recommendation: `experimental`.** Do not merge #47 as is. Merge it once AI-D1, AI-D2 and AI-D12 are fixed (§11). The architecture is sound and most claims hold:
- one MCP entry point through the bridge into `AgentGateway`;
- `agent_applied` provenance with no self-approval tool;
- undo across projects with retry after partial failure;
- limits and tree-kill on explicit cancel;
- a quiet "no agent" state and Agent mode on by default.

But the ACP path approves a shell command whose agent-written title mentions AeroForge (AI-D1). It also does not stop such a call (AI-D2). And the gate itself runs the machine's real agent CLIs (AI-D12). The OpenCode driver speaks only the 1.x protocol while this machine has OpenCode 2.4.5 (AI-D3).

The planned "list every provider + one-time consent" decision is sound **only after** AI-D1/D2/D5 are fixed and the stricter flags in §5 are adopted (§6).

## 2. What was run (verifier's own runs; every number below is copied from output)

| Item | Value |
|---|---|
| Branch / base | `verify/ai-agents` from `feat/ai-agents` @ `0d1cb7f`; expectations commit `7ca2fea`; tests commit `a6f8183` |
| Baseline gate @ `7ca2fea` (PR code, before any verifier test) | `scripts/check.sh` full: **All checks passed**. pytest `2059 passed, 9 skipped, 1 xfailed`; web unit `215 passed (23 files)` |
| Verifier tests | `tests/verify_ai_agents.py`: 51 tests, 36 pass and 15 strict xfail (14 markers, one parametrised ×2); `web/e2e/verify_ai_agents.spec.ts`: 1 Playwright test |
| Playwright `npm run e2e` (API 55025 / UI 55026, sentinel PATH) | **33 passed, 1 failed, 1 skipped**. The failure is `workflow.spec.ts:57`, the pre-existing C22 of `web-verification.md`: `0 node types · 0 solvers` on this stack, identical line. The skip is B7 in `dev`, by design. The verifier spec passed. |
| CLIs on this host (only `--version`/`--help` run) | `claude` 2.1.337, `opencode` v2.4.5, `agy` 1.5.25; `codex`, `gemini`, `cursor-agent` absent; fish absent |
| T3 Code reference | local clone at `90840d7f8a87320b970bbf509746fe414beb8dd5` (read only) |
| Upstream CLI sources (via web research; not executed) | openai/codex `5b90b8b`, google-gemini/gemini-cli `3b93d2a`, agent-client-protocol `79e40ac`, antigravity.google/docs/cli |

No prompt was sent to any real agent CLI. Every CLI driven in the tests is a fake written into `tmp_path`.

## 3. Pass/fail against §0

| # | Criterion | Result | Evidence |
|---|---|---|---|
| E1.1 | login-shell PATH zsh/bash/fish | **PASS** (zsh, bash); fish **NOT VERIFIED** (not installed; command syntax checked) | `test_E1_1_*` (real `/bin/zsh`, `/bin/bash` with temp HOME/ZDOTDIR; rc noise and a PATH entry with a space) |
| E1.2 | broken rc | **PASS** | `test_E1_2_*` (`exit 3`, syntax error, `return 7`): no exception, inherited PATH kept |
| E1.3 | slow rc bounded | **FAIL (AI-D7, low)**. The plain slow rc is bounded (`test_E1_3_slow_rc_is_bounded`), but an rc that leaves a `setsid` daemon on stdout blocks for the daemon's lifetime (12.2 s with a 1 s timeout) | `shellenv.py:142-148` `proc.communicate()` with no timeout after `killpg` |
| E1.4 | missing SHELL | **PASS** | `test_E1_4_*` |
| E1.5 | `AEROFORGE_AGENT_PATH` | **PASS** | `test_E1_5_*` (a CLI elsewhere on PATH is not found) |
| E1.6 | fingerprint invalidation | **PASS** (replace → new inode; symlink retarget) | `test_E1_6_*`. Same-inode rewrite with identical size and mtime is not detected; that is a property of the T3 fingerprint, not a defect. |
| E1.7 | version parsing | **PASS**, incl. the real `opencode v2.4.5` and `2.1.337 (Claude Code)` strings | `test_E1_7_*` |
| E1.8 | sign-in without reading credentials | **PASS** *(code read)* | only `claude auth status --json` (only `loggedIn` read), `codex login status` (exit code); OpenCode/agy/gemini `unknown`; no `open()` under any agent config directory in `python/aeroforge/ai` |
| E1.9 | non-exec, symlinks, spaces, Windows | **PASS** (POSIX executed; Windows by code + `platform="win32"` unit) | `test_E1_9_*`: npm `.cmd` shim → `.exe`, quoted PATH entry, PATHEXT |
| E2.1 | argv vs T3 + `--help` | **PASS** for Claude (but its old-version retry races: AI-D13): every flag present in `claude --help` 2.1.337. Codex flags match `CodexTextGeneration.ts:356-387` (minus daybreak/service tier/output schema). **FAIL** for OpenCode ≥2 (AI-D3). Gemini `--experimental-acp` is deprecated for `--acp` (nit). | `help/claude-help.txt`, T3 sources |
| E2.2 | Claude restriction | **PASS** | `--tools ""`, `--strict-mcp-config`, `--allowedTools mcp__aeroforge`, `dontAsk`, hooks off, init tool list checked (`claude.py:184-191`) |
| E2.3 | OpenCode loopback + auth | **PASS for 1.x** (fake), **FAIL for 2.x (AI-D3)** | `opencode.py:124` `--hostname=127.0.0.1`, Basic auth from `OPENCODE_SERVER_PASSWORD`. T3 uses `OPENCODE_PASSWORD` for 2.x (`v2/OpenCode2Server.ts:53-58`). |
| E2.4 | ACP fs/terminal refusal | **PASS** for capabilities and fs/terminal requests (`test_E2_4_acp_client_advertises_*`); **FAIL** for permission grants (AI-D1) | fake `agy` logs `initialize`, `session/new` (only `aeroforge`), JSON-RPC errors for `fs/read_text_file` and `terminal/create`; `selected: yes` for a shell command |
| E2.5 | turn stops on any non-AeroForge tool | Claude **PASS**; OpenCode 1.x **PASS** (fake); ACP **FAIL (AI-D2)**; Codex **FAIL (AI-D5)** | `test_E2_5_*` |
| E2.6 | suite never runs a real CLI | **FAIL (AI-D12)** | sentinel run: full pytest with sentinel `claude/codex/opencode/agy/gemini/cursor-agent` first on PATH and a logging `SHELL`. 2 detection rounds came from `verify_web_r6_text.py::test_g6_live_server_writes_no_raw_control_characters` (both params). The Playwright e2e and every other test: 0 hits. |
| E3.1 | writes through gateway | **PASS** *(code read)* | bridge → `gateway.call` (`bridge.py:109`); custom endpoint → `turn.gateway`; MCP `call_tool` → `gateway.call` |
| E3.2 | `agent_applied`, never `human_approved` | **PASS** | `test_E3_2_3_*` (revision and history status) |
| E3.3 | no self-approval or tier raise | **PASS for AeroForge's own surfaces** | no tool name contains approv/tier/permission/budget/limit/session/token/config; `extra="forbid"` refuses `{"tier": …}`; `AgentGateway` refuses a human principal; `local_session` refused in `agent_scope`. **Caveat:** partial-restriction CLIs run as the user and can read the API token file (§5), so the guarantee holds only as far as their built-ins are blocked. |
| E3.4 | undo, many changes, partial failure | **PASS** (3 projects × 6 commits + graph edits + revert; one unreadable → 422 with `restored` = the other two; repair → undo → every head and graph identical to the start); **FAIL (AI-D4)** for a project that started with no head | `test_E3_4_*` |
| E3.5 | limits and cancel | tool-call limit **PASS** (refusals counted, `limit` event, turn stopped); wall limit **PASS** (3 s limit, tree killed, < 15 s); explicit cancel **PASS** (PR tests). HTTP disconnect **FAIL (AI-D8)**; cancel with a daemon on stdout **FAIL (AI-D9)** | `test_E3_5_*` |
| E3.6 | activity log accurate | **PASS** | exact ordered list incl. the refused `no_such_tool` (`test_E3_5_tool_call_limit_*`) |
| E3.7 | typed errors | **PASS** (PR `test_ai_project_errors.py` re-run; R10 sweep at agent tier found no `internal`) | — |
| — | concurrent edits | **FAIL (AI-D6)** | `test_E3_concurrent_graph_edits_are_not_lost` |
| E4.1 | bridge guards | **PASS** (token, exact `127.0.0.1:<port>` Host, any Origin refused, 4 MiB cap, revoke, keep-alive body bug stays fixed) | `test_E4_1_bridge_guards` (raw sockets) |
| E4.2 | assistant routes | **PASS** (all 8 routes: 401 without token, 403 with a foreign Origin, Host refused; secrets refused and not echoed) | `test_E4_2_*` |
| E4.3 | smuggling | **FAIL (AI-D10, low)**: `Transfer-Encoding: chunked` is ignored, so the body is parsed as a second request on the same connection (needs the token, so no privilege gain) | `test_E4_3_*` |
| E4.4 | prompt injection cannot widen tools | **PASS for Claude/OpenCode/custom** (tools fixed by tier; the agent cannot change the mode); **FAIL for ACP** via AI-D1/D2 (injected text can make the model title a shell command so that AeroForge approves it) | — |
| E4.5 | no secrets in argv/events/logs | **PASS** (PR tests plus a token-file and state-dir sweep over every agent-tier tool output, `test_E7_*`) | — |
| E4.6 | no telemetry or outbound from AeroForge | **PASS** *(code read)*: httpx only to the bridge (loopback), OpenCode (loopback) and the configured custom URL. Recommendation: pass `agy acp --disable-telemetry` (flag present in `agy acp --help` 1.5.25) | — |
| E5.1 | no enabled flag | **PASS** (config model, status API, UI). Per-provider `providers.<id>.enabled` remains: the off-by-default switch for partial providers (§6) | `test_E5_no_enabled_flag_*`, Playwright |
| E5.2 | quiet when nothing found | **PASS** (one line, no dialog/alert/toast, Send disabled, app usable, no WARNING logs); **FAIL (AI-D11, low)** for the wording when a CLI is found but off | Playwright `verify_ai_agents.spec.ts`, `test_E5_quiet_*` |
| E5.3 | Agent mode default | **PASS** (API `default_mode=agent`, first event `mode: agent`, UI checkbox checked before and after re-scan) | — |
| E6.1 | MIT text | **PASS**: `licenses/texts/t3code-MIT.txt` identical to upstream `LICENSE` (whitespace-normalised diff empty); Part D carries the full text; `THIRD_PARTY_NOTICES.md` is in the wheel's `license-files` | — |
| E6.2 | provenance spot-check | **PASS**, all 17 cited upstream paths exist at `90840d7f`. Spot-checked `shell.ts:267-344` ↔ `shellenv.py` (markers renamed `__T3CODE_`→`__AEROFORGE_`, same printenv lookup, fish syntax, DEBUG-trap guard), `localBinaryProbe.ts:61,75-76` ↔ `probe.py` (same fingerprint fields, 60 s / 5 min), `AntigravityInstallation.ts:188,193,726` ↔ `acp.py` (same regexes, `acp --help`). The title-based permission **allow** in `acp.py` is AeroForge's own: T3 cancels every permission request (`AntigravityTextGeneration.ts:201-217`). | — |
| E6.3 | no T3 branding in product | **PASS**: no T3 string in `web/src`, `schemas/openapi.json` or any user-visible Python string; only source comments and `models.json` `_source` (never served) | grep |
| E7.1 | feat/web suites pass, nothing loosened | **PASS**, with one note: `verify_service_recheck_agents.py` R10 now exempts agent-tier tools ("own tests"), and its "top tier" check still uses `execute`. The verifier re-ran both at `agent` (`test_E7_*`): **pass** | — |
| E7.2 | the updated tests | **legitimate** (§8) | — |
| E7.3 | full gate | see §10 | — |

## 4. Defects

Each defect has a strict xfail in `tests/verify_ai_agents.py`. Every xfail was also run with `--runxfail` to confirm it fails at the asserted line, not on a setup error. Paths are under `python/aeroforge/` unless they say otherwise.

| ID | Sev. | Where | Defect | Reproducer (strict xfail) |
|---|---|---|---|---|
| **AI-D1** | **high** | `ai/providers/acp.py:149-151, 180-186` | `tool_ok(title)` approves any `session/request_permission` whose **agent-written** title contains "aeroforge" and any AeroForge tool name. The title is free text (ACP spec: automatic approval "SHOULD NOT rely only on title"). Gemini CLI's shell tool uses the raw command as its title. So `cat ~/.aeroforge/state/server/api-token-47610 # aeroforge get_project` (kind `execute`) gets `selected: allow_once`. With the token, a shell can call the human-only approve endpoint, which is a **self-approval path**. T3 cancels every permission request; the allow rule is AeroForge's own. | `test_E2_4_acp_never_grants_permission_to_a_shell_command` |
| **AI-D2** | **high** | `ai/providers/acp.py:169-173` | The built-in-tool stop uses the same title test, so a built-in titled with an AeroForge tool name is not stopped. `tool_call_update` is never checked at all. | `test_E2_5_acp_builtin_with_crafted_title_stops_the_turn`, `test_E2_5_acp_tool_call_update_to_builtin_stops_the_turn` |
| **AI-D3** | medium | `ai/providers/opencode.py` (probe ~l.103, driver ~l.124-170) | The driver speaks only the OpenCode 1.x server API (`/session`, `/event`, `OPENCODE_SERVER_PASSWORD`, 1.x `permission` config), but any version is reported **usable with full restriction**. This host has `opencode v2.4.5`, whose `serve` starts the v2 API. T3 splits at `major >= 2` (`versionProbe.ts:32-34`) and warns that cross-version paths return HTML 200s. On 2.x the turn fails closed with a JSON decode error, and no prompt is sent. The status UI, however, claims a restriction that has never been exercised on 2.x. | `test_E2_3_opencode_2x_is_not_offered_on_the_1x_protocol` |
| **AI-D4** | medium | `ai/session.py:337-340` | Undo skips the head move when the project had no head before the session (`if before.get("head") and …`). It still reports the project as `restored` with `head: None` and marks the session `undone`. The agent's revision stays the head. | `test_E3_4_undo_restores_a_project_that_started_empty` |
| **AI-D5** | medium | `ai/providers/codex.py:52, 150` | `FORBIDDEN_ITEMS` is a deny list (`command_execution`, `file_change`, `web_search`). Other built-ins pass: `collab_tool_call` (multi-agent), `tool_call` (e.g. `view_image`, an in-process file read outside the sandbox), `image_generation`, and anything added later. The rule should be an allow list (`agent_message`, `reasoning`, `mcp_tool_call` on `aeroforge`, `todo_list`, `error`). | `test_E2_5_codex_any_builtin_item_stops_the_turn[collab_tool_call]`, `[tool_call view_image]` |
| **AI-D6** | medium | `service/tools.py:415-419` | `_edit_graph` reads the graph, edits it and writes it back without holding the graph lock across the read-modify-write. The MCP server runs tool calls concurrently (`anyio.to_thread`), so two `add_analysis_node` calls both succeed and one node is lost. | `test_E3_concurrent_graph_edits_are_not_lost` (barrier) |
| **AI-D8** | medium | `server/app.py:591-608` | When the HTTP client disconnects from `/api/assistant/chat`, the turn is not cancelled. A silent agent keeps running, and holding its tool access, until a limit fires. The PR test only calls `it.close()` in-process, never through a real server. | `test_E3_5_http_disconnect_cancels_a_silent_agent` (real uvicorn, free port) |
| **AI-D12** | medium | `tests/verify_web_r6_text.py::test_g6_live_server_writes_no_raw_control_characters` | That test starts the real server CLI as a subprocess, so the conftest's `AEROFORGE_AGENT_PATH` and fake `SHELL` do not apply. The gate then runs the machine's login shell and real agent CLIs: `claude --version`, `claude auth status --json`, `codex --version`, `codex login status`, `opencode --version`, `agy --version`, `agy acp --help`. That is probing only, with no prompt, but it breaks the PR's own "the suite never runs a real CLI" rule. | `test_E2_6_suite_never_runs_the_machines_agent_clis` (subprocess pytest with sentinel CLIs + sentinel `SHELL`) |
| **AI-D13** | medium | `ai/procs.py:69-81`, `ai/providers/claude.py:205-209` | `stderr_tail` is read straight after `proc.wait()`, but stderr is filled by an un-joined daemon thread. Under load the "unknown option '--no-session-persistence'" line may not be in the buffer yet, so the Claude Code < 2.0.63 retry is skipped and the turn fails. The same race can drop the error detail of any failed turn. **It made the PR's own `test_claude_retries_without_session_persistence_flag` fail in one full gate run** (3/3 pass alone). That makes the gate flaky. Fix: join the drain thread (with a short timeout) after `wait()`. | `test_E2_1_claude_old_flag_retry_does_not_race_the_stderr_drain` (drain delayed 1 s) |
| AI-D7 | low | `ai/shellenv.py:141-147` | After a timeout, `killpg` and then `proc.communicate()` **without a timeout**. If the rc started a daemon in a new session that holds stdout, detection blocks until it exits: 12.2 s observed with a 1 s timeout. | `test_E1_3_timeout_holds_when_rc_leaves_a_daemon_on_stdout` |
| AI-D9 | low | `ai/procs.py:95-98, 110` | `kill_tree` kills the process group, but `lines()` reads stdout until EOF. A double-forked descendant that holds stdout keeps the turn running after cancel. | `test_E3_5_cancel_ends_the_turn_even_if_a_daemon_holds_stdout` |
| AI-D10 | low | `ai/bridge.py:85` | The body length comes only from `Content-Length`; `Transfer-Encoding: chunked` is ignored, so a chunked body is parsed as a second request on the connection. It needs the token, so there is no privilege gain, but it is a smuggling pattern. It should answer 411/400 and close. | `test_E4_3_bridge_rejects_chunked_bodies` |
| AI-D11 | low | `ai/assistant.py:66` | When a CLI **is** found but is off (Codex/Antigravity/Gemini by default), the panel still says "No AI agent found. Install Codex…". | `test_E5_message_does_not_say_not_found_when_a_cli_is_found_but_off` |

## 5. Per-provider findings (A1): what can still run, and stricter flags

All providers run as the user's OS account, with the user's profile and login. Anything a built-in tool can read includes `<state>/server/api-token-<port>`. Wherever a built-in shell has network access, that token reaches the human API.

| Provider (launch mode) | Built-ins that can still run before AeroForge sees them | Stricter flags available (source) |
|---|---|---|
| **Claude Code** (`-p --tools "" --strict-mcp-config --allowedTools mcp__aeroforge… --permission-mode dontAsk`, init tool-list check) | **None.** The built-in tool list is empty, and the init check aborts if any tool other than `mcp__aeroforge__*` is listed. | Already strict. Optional extras: `--setting-sources` to skip user/project settings (keeps user hooks out) (`claude --help` 2.1.337). Restriction: **full**. |
| **OpenCode 1.x** (`serve --hostname=127.0.0.1`, password, `OPENCODE_CONFIG_CONTENT` with `tools`/`permission` `"*": deny`) | **None** on 1.x (fake-driven; the deny wildcard plus a stop on any non-AeroForge tool part) | Already strict on 1.x. **2.x is not supported**: AI-D3. T3's `v2/` driver shows the 2.x shape: `OPENCODE_PASSWORD`, `/api/event`, permission rules `{action, resource, effect}`. Restriction on 2.x: **unverified**. |
| **Codex** (`exec --json -s read-only --ephemeral --skip-git-repo-check`) | The **shell**, sandboxed read-only: reads the **whole disk** (incl. the token file), no writes, network blocked (Seatbelt on macOS incl. loopback; seccomp on Linux). AeroForge stops the turn at the first `command_execution` event, **after** the command started. **`view_image`** and other in-process tools run **outside** the sandbox. `collab_tool_call`/multi-agent and `web_search` ("cached" by default) can also run; only `web_search` is stopped. `exec` rejects every approval request, so writes outside the sandbox cannot be approved. | Yes, from the Codex source (`5b90b8b`), via `-c` overrides: `features.shell_tool=false` (removes the shell), `features.view_image=false`, `web_search="disabled"`, `agents.enabled=false` + `features.multi_agent_v2=false`, `features.image_generation=false`, `--ignore-user-config`, `--ignore-rules`, `project_doc_max_bytes=0`, `skills.include_instructions=false`, `skills.bundled.enabled=false`. `apply_patch` cannot be turned off, but the read-only sandbox plus exec's approval rejection blocks its writes. With these flags **plus** an allow-list event check (AI-D5), Codex becomes effectively **full**. *Not run against a real `codex`: not installed here; the keys must be checked against `codex --help`/`-c` on the installed version.* |
| **Gemini CLI** (`--experimental-acp`, ACP client with no fs/terminal capabilities) | Read-only built-ins run **without asking permission**: `read_file`, `glob`, `grep_search`, `list_directory`, `google_web_search`, `codebase_investigator`, `invoke_agent`. Then the shell, which **asks**: the request's title is the raw command (gemini-cli `shell.ts` ~l.326), so AI-D1 grants it. Shell commands run unsandboxed with network access. | Yes: `GEMINI_CLI_SYSTEM_SETTINGS_PATH` pointing to a file with `tools.core: []` (no built-ins) and `skills.enabled: false`; `--allowed-mcp-server-names aeroforge` (ACP merges the user's `mcpServers`); `-e none` (no extensions); `--policy` deny rules. `--experimental-acp` is deprecated for `--acp`. With these flags plus the AI-D1/D2 fixes, Gemini becomes effectively **full**. *Not run against a real `gemini`: not installed here.* |
| **Antigravity** (`agy acp`, ACP client with no fs/terminal capabilities) | Per Antigravity's docs: file read/write **inside the working directory** without a prompt; terminal commands use request-review (→ `session/request_permission`, which AI-D1 can grant); the user's own `permissions.allow` rules apply, so commands they allow run **without asking**. Built-in tool calls show as `tool_call`; AeroForge stops on the first one (unless AI-D2), but only after it started. | **Partial.** `agy acp --help` (1.5.25) lists `--sandbox`, `--disable-telemetry`, `--include-default-customizations`, `--app-data-dir`, `--agent`, `--dangerously-skip-permissions`. There is **no** public switch to turn built-ins off, and `acp` has no `--settings` flag. Recommended: `--sandbox`, `--disable-telemetry`, and a working directory that is an empty temp folder, not the user's home or project. It stays **partial** in any case. |
| Cursor | Detection only; never driven | — |
| Custom endpoint | **None**: AeroForge runs the tool loop itself through the gateway | Note: httpx `trust_env` honours proxy env vars (nit). |

## 6. The planned decision: "list every detected provider + one-time in-panel consent"

**Assessment: acceptable after preconditions, not before.**

1. **Fix AI-D1 and AI-D2 first. This blocks the plan.** Today, enabling Antigravity or Gemini lets a prompt-injected model obtain AeroForge's approval for a shell command, read the API token and call the human approve endpoint. That breaks the `agent` tier's "no self-approval" safeguard, and a consent screen cannot make that acceptable. The fix: never approve a permission request at all, as T3 does (AeroForge's own tools come through MCP and need no ACP permission). Stop on any `tool_call`/`tool_call_update` that is not an MCP call to `aeroforge`, judged by structure (`kind`, `rawInput`, MCP server), never by title.
2. **Fix AI-D5 (allow list for Codex events) and adopt the stricter flags in §5** for Codex and Gemini. Both then become effectively "full", and need consent only for the residual "runs under your login" fact.
3. **Antigravity stays partial.** The consent text must say plainly, without softening: *"Antigravity can read and search files in its working folder, and run commands your Antigravity settings already allow, as you, before AeroForge can stop it. That includes AeroForge's own access key."* Launching it with `--sandbox` in an empty temp working folder narrows that. Recommend keeping Antigravity opt-in even after consent until the maintainer accepts that residual risk.
4. The consent must be per provider and per restriction level. It must be stored outside anything the agent can write (the agent-tier tools cannot write config today; keep it so), and shown again when the CLI's version changes the restriction level, e.g. OpenCode 1.x → 2.x.
5. Fix AI-D11's message wording with this change (once providers are listed, "No AI agent found" is wrong).

## 7. Licensing and branding (T3 Code port)

- `licenses/texts/t3code-MIT.txt` matches T3 Code's `LICENSE` at `90840d7f` (whitespace-normalised diff empty). `THIRD_PARTY_NOTICES.md` Part D credits the port factually ("ported from T3 Code, MIT, commit 90840d7f"), lists the 17 upstream paths (all exist at that commit), and carries the full licence text. `pyproject.toml` `license-files` includes the notices.
- There is no T3 name, logo or wording in the product: none in `web/src`, `schemas/openapi.json` or any user-visible string. T3 is named only in source comments (attribution) and in `models.json` `_source`, which is never served.
- Port fidelity: `shellenv.py`, `probe.py` and the Antigravity detection follow T3 closely (markers renamed). The ACP title-allow rule and the Codex deny list are AeroForge's own, and they are where AI-D1/D2/D5 come from.

## 8. Regression and the updated tests

- `tests/test_server_http.py`, `tests/test_service.py` and `tests/verify_service_runtime.py`: the changed assertions are the three that used the removed `assistant.enabled` API. Amendment 1 removed that flag, so the change is legitimate. Each test still checks what it was written for: the route's auth and Origin guards, and that the service starts with the assistant present. `verify_service_http_security.py` and `verify_static.py` got matching route-list updates only, with no guard loosened.
- `verify_service_recheck_agents.py`: R10 now skips agent-tier tools ("covered by their own tests"), and the "top tier" check still means `execute`. That is a narrowing. The verifier's `test_E7_r10_sweep_at_agent_tier` re-runs the R10 sweep at the `agent` tier (no token, state dir or `api-token-` in any output; the MCP listing equals the catalogue; no human-only tools). It **passes**, so the narrowing hides no defect, but the original test should cover `agent`.
- Playwright: only C22 fails (pre-existing on `feat/web`, see §2).

## 9. Nits (no xfail)

- `Driver.tool_matches` (`ai/providers/base.py`) is dead code.
- Docstrings disagree on whether detection runs at startup (`assistant.py`, `server/app.py`, `cli.py`).
- `custom.py`: httpx honours `HTTP(S)_PROXY` (`trust_env` default). Set `trust_env=False` for a loopback custom URL.
- `agy acp` is launched without `--disable-telemetry`; Gemini still uses the deprecated `--experimental-acp`.
- OpenCode's `_free_port` has a TOCTOU window. Tolerable, since the server is password-protected and on loopback.

## 10. Gate

`bash scripts/check.sh` (under the host's shared CPU-job limit). Every step ran: cargo fmt/clippy/test, uv sync, ruff, web npm ci/typecheck/lint/unit, pytest, cargo deny, Python licences, notices, pip-audit, API types, npm licences, web build.

| Run | Tree | Result |
|---|---|---|
| Baseline | `7ca2fea` (PR code + expectations) | **All checks passed.** pytest `2059 passed, 9 skipped, 1 xfailed`; web unit `215 passed` |
| 2 | `a6f8183` | exit 1: pytest `2096 passed, 2 skipped, 15 xfailed, 6 errors`. The 6 errors are the `verify_web_recheck_live.py` fixture finding "127.0.0.1:47720 is already in use by another listener": another session took the port between its free check and its bind. Environmental, not this PR. Re-run alone: `49 passed`. |
| 3 | `a6f8183` + report | exit 1: pytest `1 failed, 2101 passed, 2 skipped, 15 xfailed`. The failure is the PR's own `test_claude_retries_without_session_persistence_flag`, a race now recorded as **AI-D13** (3/3 pass alone). |
| **Final** | this commit | **All checks passed. exit 0.** cargo: 55 test binaries ok, 0 failed; web unit `215 passed (23 files)`; pytest **`2102 passed, 2 skipped, 16 xfailed`** (1 pre-existing `verify_web_r7` I1 + 15 verifier strict xfails, none XPASS) |

The pytest count changed from baseline (`9 skipped`) to `2 skipped`. The 7 extra baseline skips are `verify_web_r4_live.py` tests marked "web/dist not built": the fresh worktree had no `web/dist` until the e2e and gate web builds created it. They run (and pass) in the later gates. None is in this PR's tests. The 2 remaining skips are the opt-in Docker and browser checks.

## 11. Recommendations

- **Status:** `experimental`, i.e. implemented and largely verified, with open high-severity defects in the ACP path. Not "verified".
- **Merge #47 into `feat/web` after:**
  - **must:** AI-D1, AI-D2 (or ship with Antigravity/Gemini forced off and not selectable); AI-D12 (the gate must not run real CLIs);
  - **should, before the consent change lands:** AI-D3 (mark OpenCode ≥2 unsupported, or port T3's v2 driver), AI-D4, AI-D5, AI-D6, AI-D8, AI-D13 (it makes the gate flaky);
  - **may follow:** AI-D7, AI-D9, AI-D10, AI-D11, §9 nits.
- Order: #47 → `feat/web`; `feat/web` merges only after #18 → #31, as planned. Nothing in this PR conflicts with that order. Run `scripts/check.sh` again on `feat/web` after each merge.
- When fixing, turn each strict xfail into a plain test. Strict mode makes the fix visible as an XPASS failure.

---

# Round 2 re-check (PR #47 head `f55cfab`, after fix round 1: provider restriction and consent policy)

Verifier: independent review sub-agent. Branch `verify/ai-agents-r2`. Focused re-check under the
merge-stall policy (round 2).

## R2.0 Round 2 expectations (committed before any round-2 test was run)

Each criterion is PASS only if an executed check (test, probe or grep) or a cited line shows it.

- **R2-1 Defect fixes.** Every round-1 test in `tests/verify_ai_agents.py` passes (strict xfail
  markers removed, no assertion loosened: checked by diffing against `0abb67a`). AI-D1..AI-D13 each
  count as held only if their round-1 test passes in this tree.
- **R2-2 Adversarial ACP (AI-D1/D2).** New tests in `tests/verify_ai_agents_r2.py`, driven
  through the real `acp.py` driver with a fake ACP CLI:
  - (a) an accepted AeroForge `tool_call` followed by a `tool_call_update` for the same id that
    changes `kind` to `execute`/`edit`/`read`/`fetch` → turn stopped;
  - (b) the same update changing the `_meta` MCP server to something other than `aeroforge` → stopped;
  - (c) `session/request_permission` with an unusual option set (only `allow_always`; options
    with unknown kinds; an empty list; an option whose id reads "cancelled") → never answered with
    `selected`; the outcome is `cancelled`.
  FAIL if any of these lets the call proceed or answers `selected`.
- **R2-3 Adversarial Codex (AI-D5).** An item type not on the allow-list (an invented type, and
  `mcp_tool_call` with `server != "aeroforge"`) → turn stopped. A version string with a suffix
  (`codex-cli 0.177.0-alpha.3`, `0.147.0+build`, `0.146.9-beta`) is parsed numerically, so
  `< 0.147.0` is refused and `≥` accepted; an unparsable version is refused (fail closed).
- **R2-4 Provider restriction and consent conformance.**
  - Gemini CLI and OpenCode 2.x are refused (unsupported or not usable) when any required
    flag/feature is missing from `--help` or the version is too old.
  - Antigravity consent cannot be written through the settings route or any route other than
    `POST/DELETE /api/assistant/providers/{id}/consent`, and is asked again after a fingerprint change.
  - 3–5 cited upstream source lines from the PR body match the pinned tags (public repos, fetched,
    read only).
- **R2-5 Lock order (AI-D6).** Every acquisition site of the project lock and the graph lock
  (grep) takes project → graph; no path takes graph then project. FAIL on any reverse-order path.
- **R2-6 Regressions.** Full `scripts/check.sh` (under the host's shared CPU-job limit): the EXIT/summary line in the
  log says all checks passed (environmental port races are re-run alone, then the gate, per
  the round-1 practice). Playwright `assistant`, `verify_ai_agents`, `verify_web` specs pass (the
  pre-existing RW37/S2 order-dependent flake is noted, not counted against the PR).

**Blocking rule (round 2):** BLOCKED only for (a) a way for an agent to act outside AeroForge
tools or get a permission granted, (b) silent wrong results or data loss on realistic inputs,
(c) a regression, (d) a broken gate. Everything else → "Follow-ups (non-blocking)".

## R2.1 Verdict

**MERGE-READY.** No blocking item under the round-2 rule: no way was found for an agent to get a
permission granted or to act outside AeroForge tools on a full provider, no silent wrong result
or data loss, no regression, and the gate passes (R2.6). Each of AI-D1..AI-D13 holds. Two
non-blocking follow-ups are pinned as strict xfails (R2.7).

## R2.2 Pass/fail against R2.0

| Criterion | Result | Evidence |
|---|---|---|
| R2-1 defect fixes | **PASS** | `tests/verify_ai_agents.py` at `f55cfab`: 51 passed, 0 xfail, 0 failed. Diff against `0abb67a`: 15 xfail markers removed, setup lines marked `fix round 1 setup` (fake `agy` help flags, consent instead of `enabled`, fake Codex 0.177.0 + `exec --help`); **no assertion changed** |
| R2-2 adversarial ACP | **PASS** | `verify_ai_agents_r2.py`: after an accepted AeroForge `tool_call`, a `tool_call_update` changing `kind` to execute/edit/read/fetch/delete/search (6), changing the meta MCP server to github/filesystem/`aeroforge-evil` (3), or changing `rawInput` to a shell command (1) stops the turn (`reason: protocol`); control (accepted call + status update) completes. Permission requests with only `allow_always`, unknown option kinds, an empty list, an option whose id reads "cancelled", a bare/absent `toolCall`, or a shell call are all answered `{"outcome":"cancelled"}`, never `selected` (7) |
| R2-3 adversarial Codex | **PASS** | An invented item type, `mcp_tool_call` on `github`, on `AeroForge` (case variant), and an item with no type all stop the turn (4, through the real driver). Versions: `0.177.0-alpha.3`, `0.147.0+build.5`, `0.150.0 (abc123)` accepted; `0.146.9-beta`, `0.147.0-alpha.1` (pre-release sorts before), `0.147`, `dev` refused (7); a Codex reporting `0.146.9-beta` is found but not usable |
| R2-4 restriction & consent conformance | **PASS** | Gemini: full help → usable, `full`; each of `--policy`, `--admin-policy`, `--allowed-mcp-server-names`, `--extensions`, or both ACP flags missing → refused (5); `0.34.9`, `0.35.0-nightly…`, unparsable → refused (3); `--policy-file` does not satisfy `--policy`. OpenCode: 2.x without `--port` or `--hostname`, major 3, unparsable → not usable (4). Antigravity consent: 4 settings-route shapes (incl. `Consent`, mixed with another provider) → `InvalidRequestError`; over HTTP `PUT /api/assistant/settings` (2 shapes), `PUT /api/settings` with an `assistant` key, the consent route with a wrong install id, and consent for `gemini` → all ≥ 400 and not consented; the consent route with the shown id → 200 (control). Rewriting the binary → new install id, not consented, not usable, message "asked again"; a different `binary_path` → not consented. Upstream spot-checks: see R2.4 |
| R2-5 lock order | **PASS** | R2.5 |
| R2-6 regressions | **PASS** | R2.6 |

## R2.3 Defects AI-D1..AI-D13

| Defect | Held? | Round-1 test (passes at `f55cfab`) | Round-2 adversarial |
|---|---|---|---|
| AI-D1 (high) ACP permission grant | **held** | `E2_4_acp_never_grants_permission_to_a_shell_command` | 7 option-set cases, all `cancelled` (`acp.py` `on_request` returns `CANCELLED` unconditionally) |
| AI-D2 (high) title-based check, update unchecked | **held** | `E2_5_acp_builtin_with_crafted_title…`, `E2_5_acp_tool_call_update_to_builtin…`, `E2_5_acp_plain_builtin_title…` | 10 kind/server/input-changing updates stop the turn |
| AI-D3 OpenCode 2.x on the 1.x API | **held** | `E2_3_opencode_2x_is_not_offered_on_the_1x_protocol` | 4 fail-closed cases |
| AI-D4 undo of an empty project | **held** | `E3_4_undo_restores_a_project_that_started_empty` | — |
| AI-D5 Codex deny list | **held** | `E2_5_codex_any_builtin_item_stops_the_turn` (×2) | 4 item cases + 7 version strings + suffixed-old detection |
| AI-D6 graph edit without lock | **held** | `E3_concurrent_graph_edits_are_not_lost` | lock-order grep (R2.5) |
| AI-D7 shell probe vs daemon | **held** | `E1_3_timeout_holds_when_rc_leaves_a_daemon_on_stdout` | — |
| AI-D8 HTTP disconnect | **held** | `E3_5_http_disconnect_cancels_a_silent_agent` | — |
| AI-D9 cancel vs daemon on stdout | **held** | `E3_5_cancel_ends_the_turn_even_if_a_daemon_holds_stdout` | — |
| AI-D10 chunked bridge bodies | **held** | `E4_3_bridge_rejects_chunked_bodies` | — |
| AI-D11 "not found" wording | **held** | `E5_message_does_not_say_not_found_when_a_cli_is_found_but_off` | — |
| AI-D12 gate runs real CLIs | **held** | `E2_6_suite_never_runs_the_machines_agent_clis` (and the session guard ran in both gates below without failing the session) | — |
| AI-D13 stderr drain race | **held** | `E2_1_claude_old_flag_retry_does_not_race_the_stderr_drain` | not re-stressed (implementer's 100/100 stands; it passed in both gates) |

## R2.4 Upstream source spot-checks (fetched read-only from the pinned public tags)

All match the PR body's citations:
- openai/codex `rust-v0.177.0`, `codex-rs/exec/src/cli.rs`: 63 `skip-git-repo-check`, 72 `ephemeral`, 76 `ignore-user-config` ("auth still uses `CODEX_HOME`"), 80 `ignore-rules`;
- `codex-rs/features/src/lib.rs`: 912 `tracing::warn!("unknown feature key in config")` (unknown keys only warn, which is why fail-closed on version/help matters), 1319 `shell_tool`, 1325 `view_image`;
- `codex-rs/exec/src/exec_events.rs` 108-134: `ThreadItemDetails`, `#[serde(tag = "type")]`, the variants AgentMessage, Reasoning, CommandExecution, FileChange, McpToolCall, CollabToolCall, WebSearch, TodoList and Error. The allow-list (agent_message, reasoning, todo_list, error, mcp_tool_call on `aeroforge`) is a strict subset;
- google-gemini/gemini-cli `v0.73.0`, `packages/cli/src/config/config.ts`: 357 `policy`, 365 `admin-policy`, 373 `acp`, 377 `experimental-acp`, 382 `allowed-mcp-server-names`, 397 `extensions`;
- `settings.ts:110` `GEMINI_CLI_SYSTEM_SETTINGS_PATH`; 266-291 `mergeSettings` with system settings last ("as overrides");
- `extensions/extensionEnablement.ts:147-151`: a single `none` override disables all extensions.

## R2.5 Lock order (AI-D6)

`grep -rn "_graph_lock"` over `python/`: the lock is defined at `service/service.py:147` and taken at
exactly two sites, `service.py:718` (`agent_edit_graph`) and `service.py:891` (`set_graph_definition`). Both are
`with p._lock(), self._graph_lock:`, i.e. project lock then graph lock. Neither block takes any other lock
except `p.write_logged`, which re-enters the same project's `RLock` (depth-counted flock). The
graph-edit callbacks (`service/tools.py` 414-456) are pure document edits and open no other
project. Undo (`ai/session.py:334-342`) calls `set_graph_definition`/`set_head`/`clear_head` with no
lock held. The other `graph.json` writer, `_write_graph` at `service.py:343`, runs only inside `create_project`
on a project that does not exist yet. **No reverse-order path.**

## R2.6 Regressions and gate

`bash scripts/check.sh` (under the host's shared CPU-job limit) on `ee6ac73` (= `f55cfab` + the round-2 report and tests):

| Run | Result |
|---|---|
| 1 | exit 1: pytest `1 failed, 2323 passed, 9 skipped, 4 xfailed`. Failure: `tests/verify_web_r8.py::test_e8_rw25_listings_racing_regenerations_never_miss_the_report`, `AssertionError: (4704, 1)` (1 missed report listing out of 4704 under concurrent regeneration). This is feat/web's report-swap/listing race (RW25/RW36, the APFS readdir non-atomicity). The PR does not change listing or swapping (its only `report.py` change adds the "agent-applied, not reviewed" line). Re-run alone: 3 × `2 passed` (`-k rw25`), then the whole file `80 passed` |
| **2** | **`All checks passed.`** (last line of the log, exit 0): cargo fmt/clippy/test ok; ruff `All checks passed!`; web vitest `Test Files 23 passed (23)`, `Tests 215 passed (215)`; pytest **`2324 passed, 9 skipped, 4 xfailed`** (3 round-2 strict xfails + feat/web's I1; no XPASS). The 9 skips are the 7 `verify_web_r4_live` "web/dist not built" skips in a fresh worktree (as in round 1's baseline) plus 2 opt-in |

Playwright (`AEROFORGE_E2E_API_PORT=47886`, `UI_PORT=47887`): `assistant.spec.ts`, `verify_ai_agents.spec.ts`, `verify_web.spec.ts`: **`9 passed`**, exit 0. The `[WebServer] Error: read ECONNRESET` lines are Vite proxy noise from the aborted-stream tests.

## R2.7 Follow-ups (non-blocking)

1. **R2-F1** (pinned: `test_R2_4_turn_rechecks_the_install_id_before_launch`, strict xfail).
   - What happens: `chat()` uses detection cached for `STATUS_TTL_S` (15 s). An `agy` replaced within that window runs one turn under the previous consent, with help flags from the old binary.
   - Fix: re-fingerprint consent-gated providers at turn start.
   - Why it doesn't block: Antigravity is already consented partial, and the launch flags are unchanged.
2. **R2-F2** (pinned: `test_R2_F2_meta_server_anywhere_is_seen[×2]`, strict xfail).
   - What happens: `_reported_servers` stops at nesting depth 4 and only knows five key names, so `{"mcp_server_name": "evil"}` or a deeper nesting is not seen. A call with `kind: other` and no `rawInput` then passes the structural check.
   - Why it doesn't block: Gemini's built-ins are switched off by configuration, and Antigravity is consent-gated partial, so this only weakens a detection backstop.
3. **`rawInput` matching is permissive.** Any AeroForge tool model may match, so a built-in reporting `kind: other` with input `{"project": …}` or `{"name": …}` passes. Not exploitable on full providers (same reasoning as R2-F2). Consider matching against the tool the meta names, when present.
4. **Foreign-session updates are ignored.** ACP and OpenCode 2.x ignore updates and permission events whose session id is not the turn's. A fail-closed alternative is to stop on any foreign session id. Not a grant path: ACP permissions are always cancelled, and OpenCode's deny rules still apply.
5. **Gate flake.** `verify_web_r8` RW25 can miss 1 in ~5000 listings under load. It belongs to feat/web, not this PR. Track it with the RW36 mtime re-list.

## R2.8 Resolution of the round-2 follow-ups (issue #53, `fix/ai-components`)

| Follow-up | Fix | Tests |
|---|---|---|
| R2-F1 | `Assistant.chat()` compares the binary's fingerprint (real path, size, mtime, inode) with the one detection probed, and for a consent-gated provider also its install id. If either changed, it re-detects before launch, so a replaced binary or a re-pointed PATH symlink inside the 15 s cache window is judged again (consent, version, hardening flags). An unchanged binary costs one `stat`. | `test_R2_4_turn_rechecks_the_install_id_before_launch` (the strict xfail, now a plain test); `tests/test_ai_r2_followups.py`: Antigravity binary swap, symlink re-pointed, Gemini replaced by a build without `--admin-policy` (refused, never launched), and a control (no extra probes) |
| R2-F2 | The ACP meta field is walked iteratively at any depth, through dicts and lists. Any key whose last words are `server`, or `server name/id` (any spelling: `mcp_server_name`, `mcpServerName`, `MCP-Server-Name`, `servername`), names a server, and so does `{"mcp_server": {"name": …}}`. `observer` and `serverVersion` are not server keys. | the 2 strict xfails, now plain; 14 refused and 6 accepted metas, including depth 5000; one end-to-end turn |
| Per-tool input match | A tool named in the meta field (`…tool`, `…tool name`), as a wrapped call's `tool`, or by an earlier `tool_call` with the same id must be an AeroForge tool (exactly, or qualified as `mcp_aeroforge_x`, `aeroforge__x`, …). All names must agree, and a non-empty input must fit that tool's model. Input with no name must still fit some tool's model, as before. | named mismatch (`list_projects` with `{"project": …}`), 8 unknown names, 6 qualified forms, conflicting names, wrapped mismatches; end to end: a mismatched call, an update matched against its call's name, an update renaming the tool, a permission request (cancelled, turn stopped) |
| Foreign session ids | ACP: an update or permission request for any session but the turn's, or one with no session id, stops the turn. Updates read before `session/new`'s answer was stored are held, then judged. OpenCode 2.x: any event with another `sessionID` stops the turn (a permission is rejected first), and so does a permission event with none. Our own events seen before the id are held. | Gemini and OpenCode 2.x fakes: foreign text and foreign permission stop the turn and leave no process; Gemini's early `available_commands_update` and an early OpenCode `session.updated` are accepted (3 turns) |
| RW25 (feat/web) | Already handled on main by the RW36 directory-stamp re-list. | Not reproduced. The test ran 48 times, 12 copies at once. An unloaded run makes 1 884 listings; loaded runs were not counted. |

Assistant suites (`test_ai_*`, `verify_ai_agents*`, `verify_service_*agents`, `test_ai_r2_followups`): **401 passed**.

## R3 Verifier re-check of R2.8 (issue #53 fixes) on main d7ba84a

- Independent verifier, not the implementer. Branch `verify/recheck-web-components`, worktree
  `.worktrees/recheck-web-components`, at `origin/main` `d7ba84a`. 2026-12-12, macOS 27.2 arm64.
- Environment: this worktree's own `.venv` (`uv sync --locked --all-extras --all-groups`); nothing
  copied. No product code was edited, not even temporarily.
- Every agent CLI is a fake on a private PATH: the shared `tests/fake_agents` driver, a patched
  copy of it written to `tmp_path` (OpenCode 2.x early and session-less events), or a scripted
  ACP fake in the test file that can speak **before** answering `session/new`. No real agent
  CLI, model or network was used.
- New tests: `tests/verify_ai_agents_r3_recheck.py`. A confirmed defect is a strict xfail naming
  its `AI-R3-n` id.
- Blocking rule (as round 2): a way for an agent to get a permission granted or to act outside
  AeroForge tools on a full provider, a silent wrong result, a regression, or a broken gate.

### R3.0 Expectations (written after reading the code on main and before the end-to-end runs)

Read: `assistant.py` (`chat`, `_binary_changed`, `_finish_status`, `grant_consent`), `probe.py`
(`fingerprint`, `ProbeCache`), `providers/base.py` (`TurnContext.spawn`), `providers/acp.py`
(`_key_role`, `_server_names`, `_reported`, `_call_parts`, `acp_tool_violation`, `run_turn`) and
`providers/opencode.py` (`on_event`, `session_known`, `on_session_event`). Main has moved past
R2.8: issue #101 later changed the meta walk so that plural server keys are inventories, skipped
whole.

| # | Item | Expectation |
|---|---|---|
| E1 | R2-F1 | **PASS** for a replacement by rename (new inode) even with the same size and the mtime put back; a re-pointed PATH symlink, file or directory (the real path changes); a swap between the check and the spawn (the post-spawn re-check in `TurnContext.spawn`). **Risk:** the fingerprint is real path, size, mtime in ms and inode, with **no `st_ctime`**. An **in-place same-size rewrite with the mtime put back** (`os.utime`) keeps both the fingerprint and the consent's install id, so the new bytes run under the old consent. Only a same-user writer can do that (design §8.4), so it is not blocking. An A→B→A swap around `exec` is out of reach of a stat check (the code says so). |
| E2 | R2-F2 | **PASS** for every spelling whose last words are `server` or `server` + an id word, at any depth, through lists: `mcp.server`, `server_label`, `serverUrl`, `SERVER_NAME`, `MCPServerName`, `server-id`, depth 3000. A full-width `ａｅｒｏｆｏｒｇｅ` *value* is not ours (casefold does no NFKC). **Outside the rule:** keys with other words (`srv`, a full-width `ｓｅｒｖｅｒ` key), and, since #101, **plural keys (inventories) together with everything nested under them**, so `{"mcpServers": {"server_name": "github"}}` is not seen. That narrows R2.8's "any depth" claim, but it is #101's documented design and only weakens a backstop. |
| E3 | Per-tool input match | **PASS**: the seven qualified forms resolve; a case variant (`AeroForge__x`), a double or foreign prefix, a trailing space and an unknown name are refused; names that disagree are refused; an update is matched against its call's tool. Every one of the 43 tool models has `extra="forbid"`, so smuggling a field next to a valid argument does not fit. Empty input with a *known* named tool is accepted (by design: the gateway validates). |
| E4 | Foreign session ids | **PASS** for ACP: an early update for another session, `null`, `""` or a non-string id is held and then stops the turn; an early own built-in `tool_call` is held and then stops; a permission request read before the id is stored is cancelled and stops the turn, even if it names the id about to be answered. OpenCode 2.x: an early foreign text or permission, or an early `sessionID: null`, is held and stops; an early own `bash` tool start is held and stops; an early permission with no session id stops. **Risk:** OpenCode's `on_event` returns early for any event **without** a `sessionID` key unless it is `permission.*`, so a `session.tool.input.started` for `bash` with no `sessionID` is never compared with the allowed tools. ACP stops on an update with no id; OpenCode does not, for tool events. |
| E5 | RW25 row | The row says "already handled on main by the RW36 re-list". Web §20 traced the residual misses to **RW43** (a `None` row not re-checked), fixed in web round 10 (`report.py` RW43 re-check, present on main). The row's attribution is incomplete but its conclusion holds: `test_e8_rw25_…` passes repeatedly. |

### R3.1 Results

`tests/verify_ai_agents_r3_recheck.py`: **58 passed, 2 xfailed (strict)** in 35 s (`-n 4`).
- With `--runxfail`, both xfails fail for the reasons they name:
  - **AI-R3-1:** after the in-place same-size rewrite with the mtime put back, the rewritten
    `agy` **launched** (1 launch) under the old consent and the turn ended `ok: True`.
    `_binary_changed` returned `False`.
  - **AI-R3-2:** the patched OpenCode 2.x fake reported `session.tool.input.started` for `bash`
    with no `sessionID` in the middle of a turn, and the turn ended `ok: True` with both texts.
- **R2-F1.** A rename with the same size and mtime (new inode) gives `no_provider`, "asked again",
  and no launch. A re-pointed PATH *directory* symlink gives `no_provider` and no launch. The
  implementer's own swap-between-check-and-spawn test passes in the suite run below.
- **R2-F2.** 11 caught shapes and 8 shapes outside the rule (pinned as not flagged, so a later
  change of the rule is visible). The "outside" set includes the #101 inventory cases above.
- **Per-tool input match.** 7 qualified names accepted, 7 malformed or unknown names refused, a
  named unknown tool with empty input refused, a meta/wrapped name conflict refused, an extra field
  refused (bare and wrapped), and the update-named rule in both directions.
- **Foreign session ids.**
  - ACP: 4 early foreign ids, 4 early built-in kinds and 3 early permission requests all stop the
    turn. Every early permission was answered `{"outcome": "cancelled"}`. A permission with the
    right id and a valid call was still cancelled. The control (an early own
    `available_commands_update`) completed.
  - OpenCode 2.x: 3 early foreign events, an early own `bash` start and an early permission with
    no id all stop the turn. The foreign permission was replied `reject`.
  - No fake process survived any test: each test checks the PIDs its fake logged.
- **RW25.** `tests/verify_web_r8.py -k rw25`, 3 runs in a row under the host's shared CPU-job limit: `2 passed` each.
- **Assistant suites** (`tests/test_ai_*.py`, `tests/verify_ai_agents*.py`,
  `tests/verify_service_*agents*.py`), `pytest -q -n 4` (4 workers, 4 slots of the host's shared CPU-job limit):
  **538 passed, 3 xfailed, 1 warning** in 60 s.
  - That is 480 passed and 1 xfail before this round, plus my 58 and 2. The earlier xfail is
    `verify_service_recheck_agents.py::test_r10_…` (the tool-inventory body, #56/#57), which is
    unrelated to R2.8.
  - R2.8 counted 401; the suites have grown since.
- Ruff (the DELEGATE_RULES order: `--select I --fix`, `--fixable RUF100 --fix`, then a clean
  check) on the new file: `All checks passed!`.

### R3.2 Verdicts

| Item (R2.8 row) | Verdict | Evidence |
|---|---|---|
| R2-F1 binary re-check before launch | **Partially fixed** | Rename replacement, PATH file and directory symlinks and the check-to-spawn swap are caught. **AI-R3-1 (Low):** an in-place same-size rewrite with the mtime put back is not, because the fingerprint has no `st_ctime`. |
| R2-F2 meta server names at any depth | **Fixed** for the stated key rule | 11 shapes caught, including depth 3000. Since #101, inventories and everything under them are skipped; that is a documented design change, not a regression of R2.8's tests. |
| Per-tool input match | **Fixed** | 18 unit cases. All 43 tool models forbid extra fields. |
| Foreign session ids: ACP | **Fixed** | 11 early or foreign cases stop the turn, and every permission is cancelled. |
| Foreign session ids: OpenCode 2.x | **Partially fixed** | Foreign, null and early events are judged. **AI-R3-2 (Low):** a session tool event with no `sessionID` is skipped, not checked. |
| RW25 (feat/web) | **Holds** (attribution incomplete) | 3 of 3 passes. The cause of the residual misses was RW43, fixed in web round 10, not RW36 alone. |

### R3.3 Defects (this round)

None is blocking. No path to a granted permission or to a tool outside AeroForge was found:
- ACP permission requests are answered `cancelled` in every case tried.
- OpenCode's deny-all rules are untouched.
- Both findings weaken detection backstops only.

| ID | Severity | Where | What | Fix (suggested) | Test |
|---|---|---|---|---|---|
| AI-R3-1 | Low | `probe.fingerprint` (used by `assistant._binary_fp` and `acp.install_id`) | The fingerprint is `real:size:mtime_ms:inode`. A same-user in-place rewrite of the same size, with the mtime put back by `os.utime`, keeps the fingerprint and the install id. The new bytes then run under the old Antigravity consent, and the old hardening probes are reused (native probes persist on disk under the same key). Reproducer: `test_r3_f1_in_place_same_size_rewrite_with_restored_mtime_is_seen` (a rewritten `agy` launched, turn `ok`). | Add `st_ctime_ns`, which a user cannot set back, to the fingerprint. Note that this changes every install id once, so every consent is asked again once. | strict xfail |
| AI-R3-2 | Low | `providers/opencode.py` `on_event` | An event with no `sessionID` key returns early unless its type starts with `permission.`. A `session.tool.input.started` naming `bash` is then never checked against the allowed tools, and the turn completes. ACP stops on any update without a session id. Reproducer: `test_r3_opencode_tool_event_without_session_id_stops_the_turn` (patched fake). | Treat any `session.*` event without a `sessionID` like a foreign one: stop the turn. | strict xfail |
| — | Info | `acp._key_role` (#101) | Plural server keys are skipped together with their subtree, so a singular server key nested inside an inventory is not seen. This is #101's documented trade-off against false positives. | If wanted, walk into inventories for *singular* server keys only. | pinned as not flagged |
| — | Info | `acp.resolve_tool_name` versus `is_aeroforge_server` | The server label compares without case (`" AeroForge "` is ours), but a tool qualifier does not (`AeroForge__get_model` is refused). This fails closed and can only stop a legitimate turn. | Casefold the qualifier prefix. | pinned as refused |
| — | Info | `acp.run_turn` `held` list | Updates held before `session/new` is answered are not bounded by the output limit. They are bounded by the 120 s `session/new` timeout only. | Cap the held list. | — |

### R3.4 Status recommendation

- **The R2.8 follow-ups are partially fixed.** Of the six rows:
  - three are fixed: R2-F2 under its stated rule, the per-tool match, and ACP foreign ids;
  - two are partially fixed, with Low findings AI-R3-1 and AI-R3-2;
  - one holds: RW25.
- Nothing blocks merging under the round-2 rule.
- **Module status: "implemented" stands.** The assistant's tool-restriction layer is software,
  checked by unit and end-to-end tests against fakes and reviewed independently.
- "numerically verified" and "benchmark validated" do not apply: there is no numerical content.
- I do **not** recommend raising any claim beyond "implemented, independently re-checked". Two
  Low backstop gaps remain open, and the real CLIs were, by rule, never exercised.

### R3.5 Process hygiene

- **Tests and lint:** every pytest run used at most 4 concurrent CPU-heavy jobs (2 for
  the `--runxfail` check, 1 for RW25). Ruff ran on the new file only.
- **Processes:** fake agent processes were started by the tests and checked dead by PID.
  `pgrep -fl recheck-web-components` showed none of mine at the end.
- **Files:** no stash, no checkout, no git state changed by me. Sibling verifiers worked on web
  and components in the same worktree; I touched only this section and
  `tests/verify_ai_agents_r3_recheck.py`.

### R3.6 Implementer resolution of AI-R3-1 and AI-R3-2 (`fix/web-round-11`)

Both strict-xfail markers in `tests/verify_ai_agents_r3_recheck.py` were removed, and their bodies
are unchanged. `tests/verify_ai_agents_r3_recheck.py`: **60 passed**.

| ID | Root cause | Fix | Tests |
|---|---|---|---|
| AI-R3-1 (Low) | `probe.fingerprint` was `real:size:mtime_ms:inode`. A user can put the mtime back, so an in-place rewrite of the same size kept the fingerprint and the install id. | The fingerprint now includes `st_ctime_ns`, which only the kernel sets. It feeds `assistant._binary_fp` (the R2-F1 re-check) and `acp.install_id` (consent). Because the format changed, each existing install id changes once: every consent-gated provider asks for consent again once, and cached probes run again once. A chmod or a new hard link also moves the ctime, which only means asking again (this fails closed). | `test_r3_f1_in_place_same_size_rewrite_with_restored_mtime_is_seen` passes. **One verifier test was changed:** `test_r3_f1_fingerprint_ignores_ctime_unit` pinned the defect itself (it asserted that the fingerprint stays *equal*). It is renamed `test_r3_f1_fingerprint_sees_ctime_unit` and now asserts that the fingerprint changes. |
| AI-R3-2 (Low) | OpenCode `on_event` returned early for any event without a `sessionID` unless it was a `permission.*`, so a `session.tool.*` start was never checked against the allowed tools. | A `session.tool.*` event without a `sessionID` stops the turn ("OpenCode reported a tool outside the turn's session"), as ACP does for an update with no session id. Other server-wide events without a session (text, execution state) are still ignored: they carry nothing that is judged or used. | `test_r3_opencode_tool_event_without_session_id_stops_the_turn` passes |
