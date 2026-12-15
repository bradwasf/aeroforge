# AI agents: the built-in assistant drives locally installed agent CLIs

Code: `python/aeroforge/ai/`.

AeroForge does not ship a model client of its own any more. It finds the coding-agent CLIs
already installed on the machine — **Claude Code, Codex, OpenCode, Antigravity** (plus Gemini
CLI, Cursor's agent CLI for detection, and a custom OpenAI-compatible endpoint) — and drives
them headlessly with their own logins, giving them **AeroForge's MCP tools and nothing else**.
The detection and invocation are ported from T3 Code (see [Credits](#credits)).

## Behaviour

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
  depends on an agent. When a CLI *is* found but cannot be used, the line says so instead
  ("No AI agent is ready. Codex: Found, but switched off …", "… needs your one-time
  consent …", "… is older than …"), never "not found".
- **Picked up without restart.** Nothing is probed when the server starts; opening the panel
  probes (versions cached by fingerprint); Re-scan re-reads the login-shell PATH and re-runs
  sign-in checks.
- **Local-only probing.** Detection runs `--version` and each CLI's own sign-in status command;
  nothing reaches the network until the user sends a chat message.
- **Agent mode on by default** in the built-in assistant, with a per-chat toggle to drop to
  propose-only. External MCP clients keep their tier from Settings (default `propose`):
  see [mcp.md](../mcp.md#external-mcp-clients-vs-the-built-in-assistant).

## Architecture

```
web panel ──NDJSON── POST /api/assistant/chat ── Assistant (aeroforge.ai.assistant)
                                                   │  detection, choice, AgentSession (limits, undo)
                                                   │  per turn: empty temp cwd + 0700 private dir
                                                   ▼
                                     agent CLI subprocess (own process group)
                                     claude -p … | codex exec … | opencode serve … | agy acp | gemini --acp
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
  `project`, `head`, `run` (started/finished), `limit`, `status`, `error`, `done`, and a
  `heartbeat` every second while the agent is silent (clients ignore it).
  `done.provenance` is always `ai_hypothesis`. Every turn ends with exactly one `done`, the
  last event, however it ends: a normal answer, an error (also in the setup before the agent
  starts, or a cleanup step that fails), a refused tool, a cancel, a limit or the wall-time
  limit, the agent process dying, or a turn thread that cannot start. Events that arrive after
  the `done` (a late agent or driver event during cleanup) are dropped, both by the assistant
  and by the HTTP route. If the event stream itself fails before its `done`, the route adds
  an `error` and the `done`; after it, nothing more is sent (#192).
- **Process trees.** Each CLI starts in its own session/process group. Cancel, timeout and
  limits kill the whole tree: descendants (found with `ps`) and the group get SIGTERM, then
  SIGKILL after a grace period; on Windows `taskkill /T /F`. Closing the HTTP stream cancels
  the turn too, even while the agent is silent: the route is async, a thread pumps the turn's
  events, and the heartbeat makes a closed connection visible. Agent output is read by
  threads and nothing waits for EOF, so a background process the agent (or the user's shell
  profile, during detection) leaves holding stdout cannot keep a turn or a probe alive
 ; stderr is read completely before it decides anything.

## Providers

| Provider | Detected by | Sign-in check | Invocation (per turn) | Tool restriction | Default |
|---|---|---|---|---|---|
| Claude Code | `claude` on the login-shell PATH, vendor folders, custom path | `claude auth status --json` → `loggedIn` only | `claude -p --input-format stream-json --output-format stream-json --verbose --tools "" --mcp-config <private>/claude-mcp.json --strict-mcp-config --allowedTools mcp__aeroforge --permission-mode dontAsk --settings {"disableAllHooks":true} --disable-slash-commands --no-session-persistence --append-system-prompt …` (retry without `--no-session-persistence` for older versions; host-session `CLAUDE_*` variables removed) | **full**: built-ins off, only AeroForge's server, others refused; the `init` tool list is checked and any non-`mcp__aeroforge__*` tool kills the turn | on |
| Codex | `codex` ≥ 0.147.0 whose `codex exec --help` lists `--json --ignore-user-config --ignore-rules --ephemeral --skip-git-repo-check --sandbox --config` | `codex login status` (exit code) | `codex exec --json --ignore-user-config --ignore-rules --ephemeral --skip-git-repo-check --sandbox read-only` with `-c features.shell_tool=false features.view_image=false features.multi_agent=false features.multi_agent_v2=false agents.enabled=false features.image_generation=false web_search="disabled" features.apps=false features.plugins=false features.hooks=false project_doc_max_bytes=0` and AeroForge's server; prompt on stdin | **full**: built-in tools switched off; the user's config and rules (so their MCP servers, plugins, hooks) not loaded; **allow-list**: any item other than an agent message, reasoning, to-do list, error or an `mcp_tool_call` whose `server` is exactly `aeroforge` stops the turn | on |
| OpenCode | `opencode` 1.x or 2.x (by `--version`; `serve --help` must list `--hostname`, `--port`); any other major is **unsupported** and labelled `none` | none usable without reading credentials → `unknown` | `opencode serve --hostname=127.0.0.1 --port=<free>`. **1.x**: `OPENCODE_SERVER_PASSWORD` and `OPENCODE_CONFIG_CONTENT` (`tools {"*":false,"aeroforge_*":true}`, `permission {"*":"deny","aeroforge_*":"allow"}`, AeroForge as a local MCP server); `/session`, `/session/{id}/message`, `/event`; text streams from `message.part.delta`, and since the message POST can return before its last deltas, the turn then reads the stream on until it covers the message's text parts, the session reports idle (`session.status` idle / `session.idle`) or 2 s pass, stops streaming, and sends only the text not yet streamed (#260). **2.x**: `OPENCODE_PASSWORD` (the 1.x variable dropped), `/api/info` proves readiness, `/api/event` (SSE) first, `PUT /api/experimental/mcp/aeroforge` (local, `codemode:false`), `POST /api/session` with rules *deny `*`, allow each `aeroforge_<tool>`*, `POST …/prompt`, `session.execution.*` ends the turn, every `permission.asked` answered `reject`; session and MCP server removed, server killed | **full**: OpenCode's permission rules deny every other tool; any tool not named `aeroforge_<one of AeroForge's tools>` stops the turn. Servers from the user's own OpenCode config are still started (their tools are denied) | on |
| Antigravity | `agy` (name-checked, per PATH entry; Windows `%LOCALAPPDATA%\agy\bin\agy.exe`); `agy acp --help` must list `--sandbox` and `--disable-telemetry`. `Antigravity.app` is reported as a separate application | not probed (would create agent sessions) → `unknown`; an auth error on first use shows `agy` as the sign-in command | `agy acp --sandbox --disable-telemetry` in an empty temporary folder deleted afterwards (ACP JSON-RPC over stdio): `initialize` with no fs/terminal capability, `session/new` with only AeroForge's MCP server, `session/set_model`, `session/prompt`; **every** permission request cancelled; fs/terminal requests refused; every `tool_call`/`tool_call_update` checked by structure | **partial**: Antigravity keeps its own built-in tools; a call whose `kind` is not `other`, whose reported MCP server is not `aeroforge` or whose input is not an AeroForge tool's stops the turn, but a built-in may already have run | listed; usable after a **one-time consent** in the panel per installation (asked again when the binary changes) |
| Gemini CLI | `gemini` ≥ 0.35.0 whose `--help` lists `--policy --admin-policy --allowed-mcp-server-names --extensions` and `--acp` (else `--experimental-acp`) | `unknown` | `gemini --acp --policy P --admin-policy P --allowed-mcp-server-names aeroforge -e none` with `GEMINI_CLI_SYSTEM_SETTINGS_PATH` → `{"tools":{"core":[]},"skills":{"enabled":false},"hooksConfig":{"enabled":false}}`; policy `P` denies `*` (priority 998) and allows `mcpName="aeroforge"` (999); same ACP client as Antigravity | **full**: no built-in tool is registered (system settings win over user/workspace), other MCP servers and extensions off, every other tool denied by user- and admin-tier policy; tested only against a fake | on |
| Cursor agent | `cursor-agent` | — | none | **unsupported**: no verified way to restrict its built-in tools, so it is detected and listed but never run | — |
| Custom endpoint | `assistant.custom` set | a key saved in Settings for this origin, or `api_key_env` present (never read into logs) | AeroForge's own tool loop over `/chat/completions`; tools are the gateway's | **full** (there are no built-ins) | on when set |

Every found provider has a "use" checkbox in the panel. Fully restricted providers are on by
default. Antigravity (partial) is listed and becomes usable after the user reads the consent
text in the panel and confirms it (`POST /api/assistant/providers/antigravity/consent` with
the `install_id` shown; `DELETE` withdraws). The consent says plainly that Antigravity can read
and write files in its working folder, can run commands the user's own Antigravity settings
already allow, runs as the user and can act before AeroForge stops the turn — including
reading AeroForge's own access token. It is stored as the binary's install id (hash of real
path, size, mtime, inode, ctime) in `assistant.providers.antigravity.consent`, written only by that
route (the settings route refuses `consent`), so a replaced or updated binary asks again. The
inode change time (ctime) is part of the id, so a `chmod` or a new hard link on the binary also
asks again, and so does the first start after upgrading to a version that added it. On Windows
`st_ctime` is the creation time (Python 3.13), so the NTFS change time (`ChangeTime`) stands in
for it. Ordinary writes move it, but unlike POSIX ctime any process that can write the file's
attributes can also set it, or freeze it for its own writes, so on Windows a deliberate in-place
rewrite that restores size, mtime and change time is not seen.

**Fail closed.** Codex and Gemini CLI ignore unknown configuration keys (Codex warns "unknown
feature key in config"), so a CLI too old to know a switch would silently keep that tool. Each
driver therefore requires a minimum version (found by bisecting upstream tags) *and* a help
text listing every flag it passes; otherwise the provider is shown as unsupported with the
reason, and nothing is run. Sources (read in the upstream code at a pinned tag):

| Switch | Source |
|---|---|
| Codex `--ignore-user-config`, `--ignore-rules`, `--ephemeral`, `--skip-git-repo-check`, `--json` | openai/codex `rust-v0.177.0` (bc9a4ef2) `codex-rs/exec/src/cli.rs:63,72,76,80,97`; `--sandbox` `utils/cli/src/shared_options.rs:44`; `-c` `utils/cli/src/config_override.rs:27` |
| Codex `features.shell_tool` / `view_image` / `hooks` / `multi_agent` / `multi_agent_v2` / `apps` / `plugins` / `image_generation` | `codex-rs/features/src/lib.rs:1319,1325,1713,1853,1859,1937,2117,2261`; shell tools registered only with `ShellTool` (`core/src/tools/spec_plan.rs:1444-1479`), `view_image` only with its feature (1712) |
| Codex `web_search="disabled"`, `agents.enabled`, `project_doc_max_bytes` | `protocol/src/config_types.rs:389`; `config_toml.rs:496,806-809,348` |
| Codex minimum 0.147.0 | `view_image` key first in 0.147.0; `--ignore-user-config`/`--ignore-rules` between 0.120 and 0.128 |
| Codex exec items | `exec/src/exec_events.rs:108-134` (item kinds), 291-299 (`McpToolCallItem.server`) |
| Gemini `GEMINI_CLI_SYSTEM_SETTINGS_PATH`, system settings win | google-gemini/gemini-cli `v0.73.0` (749d4f22) `packages/cli/src/config/settings.ts:110,266-291` |
| Gemini `tools.core: []` registers no built-in | `settingsSchema.ts:1687` (replace, no merge), `packages/cli/src/config/config.ts:1059`, core `config.ts` `maybeRegister` |
| Gemini `skills.enabled`, `hooksConfig.enabled` | `settingsSchema.ts` ~2534, 2566 |
| Gemini `--policy`, `--admin-policy`, `--acp`, `--experimental-acp`, `--allowed-mcp-server-names`, `-e` | `packages/cli/src/config/config.ts:357,365,373,377,382,397`; `-e none` `extensionEnablement.ts:147-151` |
| Gemini policy tiers and matching | `packages/core/src/policy/config.ts:90-94`, `toml-loader.ts` (rule fields; `mcpName` + `toolName="*"` → `mcp_aeroforge_*`), `policy-engine.ts:159-230` |
| Gemini minimum 0.35.0 | `--acp` from 0.33.0, `--admin-policy` from 0.35.0 (bisected by tag) |
| Antigravity `--sandbox`, `--disable-telemetry` | `agy acp --help` of agy 1.5.25 ("Run in a sandbox with terminal restrictions enabled") |
| OpenCode 2.x API | `@opencode/protocol` / `@opencode/schema` 2.4.5 (`groups/session.js`, `groups/permission.js`, `groups/event.js`, `groups/server.js`, `schema/mcp.js`, `schema/permission.js`, `schema/session-event.js`); T3 Code `packages/provider-opencode/src/server/v2/*` |

### Detection

- **PATH.** The service may be started from a GUI with a minimal environment, so the
  login-shell PATH is captured once (`$SHELL -ilc` printing marked values; a slow shell is
  retried with a longer timeout; macOS falls back to `launchctl getenv PATH`; Windows reads
  the user and machine PATH from the registry) and merged with vendor folders
  (`~/.local/bin`, `~/.opencode/bin`, Homebrew, …). Re-scan re-reads it.
  `AEROFORGE_AGENT_PATH`, if set, replaces all of this with one fixed PATH (packaging, tests).
- **Discovery off.** `AEROFORGE_AGENT_DISCOVERY=off` (also `0`, `false`, `no` or `disabled`;
  any case, surrounding space ignored; any other value leaves discovery on) switches agent-CLI
  discovery off: no agent CLI is looked up or run (no `--version` or sign-in probe, not even a
  `binary_path` set in the panel), the login shell is not read, and every CLI provider reports
  not found with a message naming the switch. The custom endpoint, which runs no program,
  still works. The desktop shell passes `AEROFORGE_*` on to the service, and the desktop test
  harness (`desktop/scripts/lifecycle_test.py`, `app_env`) sets it for every app it starts, so
  a service under test never probes the machine's own CLIs (#179).
- **Version cache.** `--version` results are cached by a fingerprint of the resolved binary
  (real path, size, mtime, inode, ctime): native binaries persist across restarts in
  `<home>/cache/ai-probes/`; launchers (shebang scripts, shims, Windows non-`.exe`) are cached
  in memory for 5 minutes with the PATH in the key; failures retry after 60 s.
- **Binary re-checks.** A turn compares the binary's fingerprint with the one detection
  probed before it launches the agent (and re-detects if it changed), and again right after
  every spawn: a binary swapped between the two is killed before it talks to AeroForge. Spawning from a file descriptor would close that window entirely but is
  not practical on macOS.
- **Windows batch files.** Windows runs a `.cmd`/`.bat` file through `cmd.exe`, which reads
  the command line again with its own rules, so an argument holding `&`, `|`, `%VAR%`, a quote
  or a line break (the project name in Claude's system prompt, a JSON setting) could be cut
  short or run as a command. Every agent process and probe is started through
  `probe.launch_argv`: an npm shim that only runs a Node script is started as
  `node <script>` (the `node.exe` beside the shim, else the first one on PATH; unlike the
  shim's own lookup, never the working folder), and any other batch file only with arguments
  `cmd.exe` leaves alone and a path without `cmd.exe` metacharacters; otherwise the launch is
  refused with an explanation (the turn ends with an error, a probe fails). Supported on
  Windows: native `.exe` agent CLIs and npm's current `.cmd` shims. Other batch wrappers (pnpm,
  yarn, npm 6, scoop or hand-written `.cmd` files) work for probes but are refused for turns,
  whose arguments always include text `cmd.exe` would re-read. An `.exe` wrapper that itself
  starts a batch file (some package-manager shims) brings `cmd.exe` back outside AeroForge's
  control; point AeroForge at the real program instead.
- **Sign-in** results are cached for 60 s and re-run on Re-scan. Only the CLI's own status
  command is used; AeroForge never reads, prints or copies credential files, and never runs a
  login: a signed-out provider shows its own login command for the user to run.

## Agent mode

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

Everything is optional. Users set it in Settings → *Assistant* (provider, model, effort,
default chat mode), *Assistant chat limits*, *Assistant providers* (program locations) and
*Custom endpoint*, or in the assistant panel (`PUT /api/assistant/settings`); both write through
the settings registry ([settings.md](settings.md)) with the same checks. The custom endpoint's
API key is a write-only setting kept outside this file (the per-user secret store, bound to the
endpoint's origin); `api_key_env` remains for managed installations.

**File format (reference).** Section `assistant` of the home's settings file:

```json
{"assistant": {
  "provider": "claude",
  "tier": "agent",
  "providers": {"claude": {"model": "claude-opus-5-5", "effort": "high"},
                "codex": {"enabled": false, "binary_path": "/opt/codex/bin/codex"},
                "antigravity": {"consent": "3f9a0c1e5b7d2a46"}},
  "custom": {"base_url": "http://127.0.0.1:8080/v1", "model": "local"},
  "limits": {"max_tool_calls": 200, "max_wall_s": 3600, "max_runs": 50}
}}
```

Keys that look like secrets (`api_key`, `token`, `password`, …) are refused anywhere in the
section. **Migration:** the old single-endpoint shape (`enabled`, `base_url`, `model`,
`api_key_env`, `timeout_s`, `max_tool_rounds`, `temperature`, `permissions`) becomes `custom`
(selected if it was enabled); `enabled` is dropped; an old explicit `permissions.tier` below
`agent` becomes `tier: "propose"`. A broken section never breaks the app: defaults are used,
the panel says why, and Settings can repair or reset it.

## Security notes and limitations

- **Never grant, judge by structure.** ACP permission requests are always cancelled (as T3
  Code does), and tool calls are judged by `kind`, reported MCP server and input — never by the
  agent-written title, which an agent can make say anything.
- **The reported MCP server is a backstop.** Every server identity in a call's ACP meta field
  (any depth: a `…server` or `…server name|id|identifier|label|uri|url|slug` key, a list, a
  name object, a name → value map, an `mcp` object mapping server names to calls) must be
  `aeroforge`, compared without case. Plural keys (`availableServers`, an `mcpServers` map,
  `server_names`) are inventories of what the agent has configured, not the server of the
  call. Their entries describe configured servers, so nothing an entry says about itself is
  read: its key or names, an alias (`{"mcpServers": {"gh": {"serverName": "GitHub"}}}`), its
  URL or id (`serverUrl`, `server_id`), attributes such as `defaultTool` or `excludeTool`
  (#101: inventories stopped legitimate turns). Inside an inventory the walk still reads a
  *call attribution* (#114): an object with an exact tool key (`tool`, `tool_name`/`toolName`,
  `tool_id`/`toolId`), whose server keys are read, or, if they name nothing (absent, null,
  empty), the name of the entry it is in (`{"availableServers": [{"server_name": "github",
  "tool_name": …}]}`, `{"mcpServers": {"github": {"server_id": null, "tool_name": …}}}`).
  Lists nested in an inventory are walked the same way. A plural key holding one string names
  one server (`{"servers": "github"}`), unless the string is blank or a written-out list
  (`"aeroforge, github"`). A plural key under a singular one (`{"server": {"servers":
  ["github"]}}`) names the call's server.
  **What the walk does not see:**
  - a server named inside an inventory entry without an exact tool key, at any depth: it
    cannot be told apart from the entry's own alias, URL or id, so
    `{"mcpServers": {"x": {"server_name": "github"}}}` and
    `{"availableServers": [{"name": "gh", "server_name": "github"}]}` pass;
  - an inventory entry that names only itself, even if the call went to it
    (`{"availableServers": [{"server_name": "github"}]}` and nothing else);
  - a tool named in an entry by any other key (`lastTool`, `defaultTool`);
  - a plural key holding a blank string or a comma/semicolon-separated list;
  - an `mcp` map inside an inventory;
  - a list inside an inventory, which is read as a nested inventory: its items are entries,
    and a map entry whose value is a list is one too;
  - a scalar under an `mcp` key (`{"mcp": {"github": "search"}}`, read as an attribute);
  - any shape it has no rule for.

  The meta field is written by the agent CLI, not the model, so the walk only adds to the
  real check, the gateway, which runs every AeroForge tool under the chat's tier.
- **Partial-restriction providers run as the user.** Antigravity keeps its own tools and could
  read anything the user can, including the AeroForge API token file — the same-OS-user residual
  risk documented in [mcp.md](../mcp.md) and [modules/graph.md](../modules/graph.md#deployment-separating-ai-agents-from-approval-power). That is why it needs the explicit consent; run agents under a
  separate OS user for real separation.
- **OpenCode** still starts MCP servers from the user's own OpenCode config (their tools are
  denied by the wildcard rules, but the processes run).
- **Model lists** come from a snapshot of T3 Code's model manifest; OpenCode takes a free-text
  `provider/model` (default: OpenCode's own).
- **Graph edits are serialised.** Agent graph tools read, edit and write the graph under the
  project lock and the graph lock (in that order); a human graph write (`PUT …/graph`) takes
  the same locks, so parallel MCP calls or an agent and a human never lose an edit.
  Both write through the project's logged-or-undone write (`write_logged`): if the
  `graph_changed` event cannot be logged, `graph.json` is restored.
- **Undo of a project that had no model** returns it to no head (`clear_head`, a human-only
  service call; revisions are kept).
- **The bridge** accepts `Content-Length` bodies only; any `Transfer-Encoding` is refused
  with 400 and the connection closed.
- **Unreadable projects** are `422 project_unreadable` on the assistant routes as on every
  project route: a chat naming one is refused before anything streams; Undo restores the
  other projects, answers 422 with what it restored in `details`, and can be run again once
  the project is repaired; delete-created refuses it. Inside a turn the agent gets the same
  typed error as a tool result.
- **Unwritable projects and dangling heads.** `AgentGateway` maps any store error raised
  below the service with the shared `from_store_error` that the HTTP API, the MCP server and
  the CLI use: a planted or unusable `.lock` or a log that cannot be written
  (`ProjectWriteError`) is `project_unwritable` (409), an unreadable revision
  (`RevisionUnreadableError`, e.g. a corrupt head) is `project_unreadable` (422) and a
  store-level `RevisionNotFoundError` is `not_found`, so every write tool answers with a
  typed error on every route (bridge, MCP stdio, custom endpoint), never `internal`. A write
  whose event cannot be logged is undone. A head that names no revision is `project_unreadable` for every agent tool,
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
- `tests/test_ai_batch_launch.py` — Windows batch-file launchers: npm Node shims started with
  Node directly (every argument unchanged), other batch files refused unless every argument
  is inert to `cmd.exe`; on Windows with real batch files.
- `tests/test_ai_fix_round1.py` — structural ACP checks, Gemini CLI launch
  (fake: settings file, policies, flags, version/flag refusal, `--experimental-acp` fallback),
  Codex allow-list and fail-closed gates, OpenCode 2.x over the v2 API (fake server) and the
  major-version split, Antigravity flags and consent, parallel MCP graph edits, undo to no
  head.
- `tests/verify_ai_agents.py` — further independent tests of the same surfaces.
- **No real agent CLI in tests**: `tests/conftest.py` puts sentinel `claude`,
  `codex`, `opencode`, `agy`, `antigravity`, `gemini` and `cursor-agent` first on `PATH` for
  the whole session and a sentinel `$SHELL` whose login PATH starts with them, so any process
  the suite starts (live servers included) resolves an agent name to a sentinel; a sentinel
  only logs, and the session fails if the log is not empty. Live servers that strip
  `AEROFORGE_*` get `AEROFORGE_AGENT_PATH` back; apps the desktop harness starts get
  `AEROFORGE_AGENT_DISCOVERY=off` (`tests/test_ai_discovery_off.py`).
- `web/tests/unit/assistant.test.ts` — NDJSON parser and event reducer;
  `web/e2e/assistant.spec.ts` — Playwright with a fake provider: Agent mode default, live
  activity, agent-applied label, undo, confirmed delete, propose-only refusal, and the
  Antigravity consent (shown, given, asked again after the binary changes, withdrawn).

## Credits

Detection, PATH capture, the version-probe cache, each CLI's headless invocation and sign-in
check, and the model list are ported from **T3 Code** (https://github.com/pingdotgg/t3code,
commit `90840d7f`), MIT License, Copyright (c) 2026 T3 Tools Inc. AeroForge is unofficial and
not affiliated with or endorsed by T3 Tools Inc.; no T3 names, logos or branding are used. The
ported files and their upstream sources are listed in `licenses/ported-sources.toml` and
THIRD_PARTY_NOTICES.md Part D, which carries the full licence text. The bridge, sessions,
limits, undo, agent tier and UI are AeroForge's own.
