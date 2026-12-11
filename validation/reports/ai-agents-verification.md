# AI agents (T25, PR #47) — independent verification

Verifier: independent review sub-agent. Branch `verify/ai-agents`, based on `feat/ai-agents` @ 0d1cb7f.
Decisions in scope: D-048, D-049, D-049 amendment 1.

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

### E5 D-049 amendment 1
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

### Assessment requested by the orchestrator
- A1 For Codex, Antigravity and Gemini in the mode AeroForge launches them in: what built-in
  tools can still run (file read, shell, network), as which user, and can it be restricted
  further with public flags? Evidence: `--help` of the installed CLIs, the T3 Code source,
  public docs.

Defects: each one gets a strict `xfail` with a minimal reproducer, in
`tests/verify_ai_agents.py`.
