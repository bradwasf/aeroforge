# AI agents: the built-in assistant drives locally installed agent CLIs

Status: implemented on `feat/ai-agents` (D-049, D-049 amendment 1). Code: `python/aeroforge/ai/`.

AeroForge does not ship a model client of its own any more. It finds the coding-agent CLIs
already installed on the machine — **Claude Code, Codex, OpenCode, Antigravity** (plus Gemini
CLI, Cursor's agent CLI for detection, and a custom OpenAI-compatible endpoint) — and drives
them headlessly with their own logins, giving them **AeroForge's MCP tools and nothing else**.
The detection and invocation are ported from T3 Code (see [Credits](#credits)).

## Behaviour (D-049 amendment 1)

- **Always present.** There is no enable switch and nothing to configure. `assistant.enabled`
  from older configs is dropped by the migration.
- **Automatic choice.** New chats use the user's chosen provider if it is usable; otherwise the
  first usable provider in the fixed preference order

  `claude → codex → opencode → antigravity → gemini → custom`

  *Usable* = found, enabled, turns supported, and signed in (or sign-in not checkable). The
  panel's provider picker saves the choice as a preference (`assistant.provider`).
- **Quiet when nothing is found.** One line in the panel — "No AI agent found. Install Codex,
  Claude Code, Antigravity or OpenCode, or set a custom endpoint." — and a Re-scan button. No
  modal, toast, banner or badge; detection logs at debug/info only. Nothing else in AeroForge
  depends on an agent.
- **Picked up without restart.** Nothing is probed when the server starts; opening the panel
  probes (versions cached by fingerprint); Re-scan re-reads the login-shell PATH and re-runs
  sign-in checks.
- **Local-only probing.** Detection runs `--version` and each CLI's own sign-in status command;
  nothing reaches the network until the user sends a chat message.
- **Agent mode on by default** in the built-in assistant, with a per-chat toggle to drop to
  propose-only. External MCP clients keep their tier from `config.json` (default `propose`):
  see [mcp.md](../mcp.md#external-mcp-clients-vs-the-built-in-assistant).

## Architecture

```
web panel ──NDJSON── POST /api/assistant/chat ── Assistant (aeroforge.ai.assistant)
                                                   │  detection, choice, AgentSession (limits, undo)
                                                   │  per turn: empty temp cwd + 0700 private dir
                                                   ▼
                                     agent CLI subprocess (own process group)
                                     claude -p … | codex exec … | opencode serve … | agy acp
                                                   │ MCP over stdio (the only server it gets)
                                                   ▼
                                     aeroforge-mcp --bridge <private>/bridge.json
                                                   │ HTTP 127.0.0.1:<ephemeral>, Bearer per-turn token
                                                   ▼
                       ToolBridge ──► the chat's AgentGateway (tier, observer = AgentSession)
                                                   ▼
                                     AeroForgeService (run queue, budget, event bus)
```

- **One MCP entry point.** Every CLI is given AeroForge's existing stdio MCP server. In bridge
  mode it holds no service of its own: it forwards `tools/list` and `tools/call` to the
  **ToolBridge** in the server process, so every call goes through the chat's
  `AgentGateway` — the same tiers, run queue, memory budget, event bus and session accounting
  as everything else. The bridge listens on `127.0.0.1` (ephemeral port), checks
  `Host`, refuses any `Origin` (no browser can reach it), caps bodies at 4 MiB, logs nothing,
  and accepts only the per-turn token (32 random bytes, constant-time compare, revoked when
  the turn ends). The token reaches the MCP server in a 0600 file in a 0700 private temporary
  folder; only the file's *path* is on a command line.
- **Identity.** The agent acts as the `assistant` `AgentPrincipal`. The agent process gets
  `AEROFORGE_AGENT_CONTEXT=1` (nothing below it can mint a human session) and no
  `AEROFORGE_*` variables.
- **Working directory.** An empty temporary folder per turn, deleted afterwards.
- **Streaming.** The turn runs in a worker thread; events are streamed as NDJSON:
  `session`, `text` (deltas), `agent_tool` (what the CLI says it is calling; display only),
  `tool_call` (the authoritative call through the gateway, including refusals), `revision`,
  `project`, `head`, `run` (started/finished), `limit`, `status`, `error`, `done`.
  `done.provenance` is always `ai_hypothesis`.
- **Process trees.** Each CLI starts in its own session/process group. Cancel, timeout and
  limits kill the whole tree: descendants (found with `ps`) and the group get SIGTERM, then
  SIGKILL after a grace period; on Windows `taskkill /T /F`. Closing the HTTP stream cancels
  the turn too.

## Providers

| Provider | Detected by | Sign-in check | Invocation (per turn) | Tool restriction | Default |
|---|---|---|---|---|---|
| Claude Code | `claude` on the login-shell PATH, vendor folders, custom path | `claude auth status --json` → `loggedIn` only | `claude -p --input-format stream-json --output-format stream-json --verbose --tools "" --mcp-config <private>/claude-mcp.json --strict-mcp-config --allowedTools mcp__aeroforge --permission-mode dontAsk --settings {"disableAllHooks":true} --disable-slash-commands --no-session-persistence --append-system-prompt …` (retry without `--no-session-persistence` for older versions; host-session `CLAUDE_*` variables removed) | **full**: built-ins off, only AeroForge's server, others refused; the `init` tool list is checked and any non-`mcp__aeroforge__*` tool kills the turn | on |
| Codex | `codex` | `codex login status` (exit code) | `codex exec --json` with the user's MCP servers switched off (`codex mcp list --json`, then per-server `enabled=false`), connectors/plugins/apps/hooks off, AeroForge's server added, `--ephemeral --skip-git-repo-check -s read-only`, prompt on stdin | **partial**: Codex's shell cannot be switched off; it runs read-only-sandboxed and AeroForge stops the turn on any `command_execution`, `file_change`, `web_search` or other-server MCP call | off |
| OpenCode | `opencode` | none usable without reading credentials → `unknown` | `opencode serve --hostname=127.0.0.1 --port=<free>` with `OPENCODE_SERVER_PASSWORD` (random, env only) and `OPENCODE_CONFIG_CONTENT` (`tools {"*":false,"aeroforge_*":true}`, `permission {"*":"deny","aeroforge_*":"allow"}`, AeroForge as a local MCP server, autoupdate/share off); HTTP session with deny-all-but-AeroForge rules, prompt, SSE events; session deleted, server killed | **full** by OpenCode's wildcards; any non-`aeroforge_*` tool part kills the turn. Servers from the user's own OpenCode config are still started (their tools are denied) | on |
| Antigravity | `agy` (name-checked, per PATH entry; Windows `%LOCALAPPDATA%\agy\bin\agy.exe`); `agy acp --help` must succeed. `Antigravity.app` is reported as a separate application | not probed (would create agent sessions) → `unknown`; an auth error on first use shows `agy` as the sign-in command | `agy acp` (ACP JSON-RPC over stdio): `initialize` with no fs/terminal capability, `session/new` with only AeroForge's MCP server, `session/set_model`, `session/prompt`; permission requests granted only for AeroForge tools; fs/terminal requests refused | **partial**: ACP agents keep their own built-in tools; any non-AeroForge tool call kills the turn, but a read-only built-in may already have run | off |
| Gemini CLI | `gemini` | `unknown` | `gemini --experimental-acp`, same ACP client as Antigravity | **partial** (as Antigravity); **not verified against a real Gemini CLI** | off |
| Cursor agent | `cursor-agent` | — | none | **unsupported**: no verified way to restrict its built-in tools, so it is detected and listed but never run | — |
| Custom endpoint | `assistant.custom` set | `api_key_env` present (never read into logs) | AeroForge's own tool loop over `/chat/completions`; tools are the gateway's | **full** (there are no built-ins) | on when set |

Providers with partial restriction start **off** and are switched on with the "use" checkbox
in the panel, which shows the restriction note. Live checks on the development machine
(2026-12-10): Claude Code 2.1.337 ran one tiny prompt end to end (it loaded only AeroForge's
tools, called `list_projects` through the bridge and answered "ok 0"); OpenCode 2.4.5 and
Antigravity 1.5.25 were detected but not run live (their sign-in state cannot be checked
without reading credentials); Codex, Gemini CLI and Cursor were not installed.

### Detection

- **PATH.** The service may be started from a GUI with a minimal environment, so the
  login-shell PATH is captured once (`$SHELL -ilc` printing marked values; a slow shell is
  retried with a longer timeout; macOS falls back to `launchctl getenv PATH`; Windows reads
  the user and machine PATH from the registry) and merged with vendor folders
  (`~/.local/bin`, `~/.opencode/bin`, Homebrew, …). Re-scan re-reads it.
  `AEROFORGE_AGENT_PATH`, if set, replaces all of this with one fixed PATH (packaging, tests).
- **Version cache.** `--version` results are cached by a fingerprint of the resolved binary
  (real path, size, mtime, inode): native binaries persist across restarts in
  `<home>/cache/ai-probes/`; launchers (shebang scripts, shims, Windows non-`.exe`) are cached
  in memory for 5 minutes with the PATH in the key; failures retry after 60 s.
- **Sign-in** results are cached for 60 s and re-run on Re-scan. Only the CLI's own status
  command is used; AeroForge never reads, prints or copies credential files, and never runs a
  login: a signed-out provider shows its own login command for the user to run.

## Agent mode (D-049)

Tier `agent`, above `execute` ([mcp.md](../mcp.md#permission-tiers)): create projects (from
scratch, a model or a template), commit changes (`apply_change`, `set_model`), edit the graph,
import files from inside a project, run any analysis (budget still enforced), generate
reports, `revert_to`.

1. **Labels.** Agent commits move the head and get status **`agent_applied`** (a marker file
   `agent_applied/<rev>.json` with agent and session; the revision hash is unchanged). It is
   never `human_approved`; `model_provenance` maps it to `ai_hypothesis`. A human approves it
   later in the Explorer (`approved` > `agent_applied` > `draft`). The UI labels it
   "agent-applied · unreviewed" everywhere a status appears, and reports list the agent-applied,
   unreviewed revisions in their history (`agent_applied_unreviewed` in the evidence JSON).
2. **Default.** Agent mode is on by default in the built-in assistant only (amendment 1). The
   MCP server reads its tier from config and never defaults to `agent`.
3. **Reversible.** Before a chat first changes a project, its `AgentSession` records the head
   and analysis graph. **Undo this agent session** (`POST …/sessions/{id}/undo`) restores every
   touched project in one call, as a human head move: history is kept. Projects the chat
   created are listed and moved to `<home>/trash/` only after a confirmation
   (`…/delete-created`).
4. **Bounded.** Per chat: `max_tool_calls` (200), `max_wall_s` (3600, active time), `max_runs`
   (50), `max_wait_s` (600 per blocking run) — `assistant.limits`. A call over a limit is
   refused with `limit_reached` and the turn is stopped; cancel kills the process tree and
   cancels the chat's running jobs through the normal run machinery.
5. **Visible.** Every tool call (including refusals), revision, project, head move, run
   start/finish and failure is an event in the chat stream and in the session record
   (`GET …/sessions/{id}`), with links to the project and revision.
6. **Scope.** AeroForge tools only. The system prompt limits the domain to fixed-wing aircraft
   (civil and military) and multicopters, and tells the agent to decline weapon guidance,
   targeting, interception or engagement.
7. **Unchanged.** No approval tool; the agent cannot change tiers, the budget or its limits.
8. **Runs** go through the normal run queue and budget.

Sessions live in memory: after a restart the chat, its activity log and its undo record are
gone (revisions, their labels and the project logs remain).

## Settings

Everything is optional and normally written by the panel (`PUT /api/assistant/settings`),
in `<home>/config.json` section `assistant`:

```json
{"assistant": {
  "provider": "claude",
  "tier": "agent",
  "providers": {"claude": {"model": "claude-opus-5-5", "effort": "high"},
                "codex": {"enabled": true, "binary_path": "/opt/codex/bin/codex"}},
  "custom": {"base_url": "http://127.0.0.1:8080/v1", "model": "local", "api_key_env": "MY_KEY"},
  "limits": {"max_tool_calls": 200, "max_wall_s": 3600, "max_runs": 50}
}}
```

Keys that look like secrets (`api_key`, `token`, `password`, …) are refused anywhere in the
section. **Migration:** the old single-endpoint shape (`enabled`, `base_url`, `model`,
`api_key_env`, `timeout_s`, `max_tool_rounds`, `temperature`, `permissions`) becomes `custom`
(selected if it was enabled); `enabled` is dropped; an old explicit `permissions.tier` below
`agent` becomes `tier: "propose"`. A broken section never breaks the app: defaults are used
and the panel says why.

## Security notes and limitations

- **Partial-restriction providers run as the user.** A CLI that keeps its own shell or file
  tools (Codex, Antigravity, Gemini CLI) could read anything the user can, including the
  AeroForge API token file — the D-019 residual risk in [mcp.md](../mcp.md). That is why they
  start off and why the panel shows the restriction note; run agents under a separate OS user
  for real separation.
- **OpenCode** still starts MCP servers from the user's own OpenCode config (their tools are
  denied by the wildcard rules, but the processes run).
- **Model lists** come from a snapshot of T3 Code's model manifest; OpenCode takes a free-text
  `provider/model` (default: OpenCode's own).
- **Gemini CLI** and the ACP path were tested only against the fake; Antigravity's real ACP
  tool titles were not observed live, so AeroForge identifies AeroForge tools by name.
- **Unreadable projects** are `422 project_unreadable` on the assistant routes as on every
  project route: a chat naming one is refused before anything streams; Undo restores the
  other projects, answers 422 with what it restored in `details`, and can be run again once
  the project is repaired; delete-created refuses it. Inside a turn the agent gets the same
  typed error as a tool result.
- **Unwritable projects and dangling heads.** `AgentGateway` turns a planted or unusable
  `.lock` (`LockFileError`) into `project_unwritable` (409) and a store-level
  `RevisionNotFoundError` into `not_found`, worded as the HTTP API words them, so every write
  tool answers with a typed error on every route (bridge, MCP stdio, custom endpoint), never
  `internal`. A head that names no revision is `project_unreadable` for every agent tool,
  `revert_to` included: only a human moves the head to repair it. A run started on a project
  whose lock is unusable is accepted and fails in its worker (state `failed`, error names the
  lock), like a human's run. Undo answers 409/422 the same way and stays retryable.
- **Logs are escaped.** Everything logged through `aeroforge.ai` (detection, bridge, turns,
  with tracebacks) passes `textsafe.PrintableLogFilter` on the logger itself, so agent output
  or shell text cannot drive the terminal. Agent stdout/stderr are piped, never inherited.
- **No secret on any command line**: the bridge token is in a 0600 file, OpenCode's password in
  the environment, custom-endpoint keys in a header to the configured URL only.

## Desktop (port note for `feat/desktop`)

The packaged desktop app starts the service from the GUI, where `PATH` is minimal. Nothing has
to change there: detection captures the login-shell PATH itself (`aeroforge.ai.shellenv`) and
falls back to `launchctl getenv PATH` on macOS. If the desktop launcher sanitises `SHELL` or
`HOME`, it must keep them (the login shell is read from `SHELL`, else the passwd entry). A
bundled build that wants a fixed search path can set `AEROFORGE_AGENT_PATH`.

## Tests

- `tests/test_ai_agents.py` — fake `claude`, `codex`, `opencode` and `agy` CLIs
  (`tests/fake_agents/fake_agent.py`) speaking each real protocol and calling AeroForge's real
  MCP server through the bridge: detection, version cache by fingerprint, signed-out status
  and login command, the stream protocol of each, tool calls through the gateway, propose-mode
  refusal of agent tools, built-in tool use stopping the turn, tool-call/run/wall-time limits,
  cancel and timeout killing the process tree (including a grandchild in its own session),
  no token in argv/events/logs, the end-to-end "build a plane, run, report" flow with every
  number traced to run results, and undo across projects.
- `tests/test_ai.py` — settings, migration, secrets, quiet no-agent state, custom endpoint.
- `tests/test_ai_api.py` — HTTP routes and NDJSON streaming, cancel, undo, delete-created.
- `tests/test_ai_detect.py` — login-shell PATH capture and merging, version parsing, command
  resolution on POSIX and Windows (npm shims), the probe cache, process-tree kill, and the
  bridge's token/Host/Origin guards.
- `web/tests/unit/assistant.test.ts` — NDJSON parser and event reducer;
  `web/e2e/assistant.spec.ts` — Playwright with a fake provider: Agent mode default, live
  activity, agent-applied label, undo, confirmed delete, propose-only refusal.

## Credits

Detection, PATH capture, the version-probe cache, each CLI's headless invocation and sign-in
check, and the model list are ported from **T3 Code** (https://github.com/pingdotgg/t3code,
commit `90840d7f`), MIT License, Copyright (c) 2026 T3 Tools Inc. AeroForge is unofficial and
not affiliated with or endorsed by T3 Tools Inc.; no T3 names, logos or branding are used. The
ported files and their upstream sources are listed in `licenses/ported-sources.toml` and
THIRD_PARTY_NOTICES.md Part D, which carries the full licence text. The bridge, sessions,
limits, undo, agent tier and UI are AeroForge's own.
