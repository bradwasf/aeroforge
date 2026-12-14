# AeroForge for AI agents: the MCP server and the built-in assistant

AI agents reach AeroForge through one tool layer, `aeroforge.service.tools.AgentGateway`. The
MCP server (`aeroforge-mcp`) and the built-in assistant (`/api/assistant/chat`, which drives
locally installed agent CLIs: [design/ai-agents.md](design/ai-agents.md)) both use it:
- The agent acts as an `ai_agent` principal. Below the `agent` tier every revision it creates is a **draft**; at the autonomous `agent` tier its revisions move the head and are labelled **`agent_applied`**, which is never `human_approved` (a human can approve them later).
- **There is no approval tool.** No tier lets an agent approve revisions, change permission tiers, execution settings, its session limits, or override the memory budget.
- Every tool call runs inside `agent_scope()`. The `aeroforge-mcp` process calls `aeroforge.project.enter_agent_context()` at start-up, so no human session or `HumanApprovalCapability` can be minted in it or in its child processes.
- **Agents never get the HTTP API token** ([api.md](api.md#authentication)). No tool returns the token or the path of its file: the file lives in the per-user state directory, outside the project home that tools read, and no tool reads arbitrary files. `aeroforge.server.security.read_token()` refuses to run in an agent-context process, and `aeroforge-server` refuses to start in one. A test runs every tool at the `execute` tier with a token file present and checks that neither the token nor its path appears in any output.
- Residual risk (see the approval-integrity threat model in [modules/graph.md](modules/graph.md#deployment-separating-ai-agents-from-approval-power)): an agent that also has a shell under the user's own OS account can read the token file, like any other file of that user. Run agents under a separate OS user for real separation.

## Running the MCP server
The MCP server uses the official `mcp` SDK (MIT) and runs over stdio. Install it with `uv sync --extra mcp`, then:
```
uv run aeroforge-mcp [--home DIR] [--tier read|propose|report|execute|agent] \
                     [--allow-run PATTERN ...] [--import-root DIR ...] [--agent-name NAME]
```
Settings → Advanced → *External AI clients (MCP)* → **Connect a client** shows this entry for
your installation and home, ready to copy. Its shape (Claude Desktop, Claude Code, or any stdio
MCP client):
```json
{"mcpServers": {"aeroforge": {
  "command": "uv",
  "args": ["--directory", "/path/to/AeroForge", "run", "aeroforge-mcp",
           "--home", "/path/to/aeroforge-home"]}}}
```
- **Lines that are no message** (JSON-RPC 2.0 sections 4, 5, 5.1 and 6), answered by
  `aeroforge-mcp` itself: its own reader checks each stdin line before the SDK's stdio
  transport reads it, since that transport (2.3.0) drops such lines unanswered.
  - A line that is not JSON gets `-32700` Parse error with `id: null`. Only space, tab, CR and
    LF are JSON whitespace (RFC 8259): a line of them alone is no message and gets no answer,
    while a line of other whitespace (form feed, U+2028) is not JSON.
  - JSON that is no valid message gets `-32600` Invalid Request. It carries the object's `id`
    only when the object is shaped as a request (a `method` member, no `result` or `error`)
    and the id is a string or an integer; otherwise `id: null`. A malformed *response*
    (`result` or `error`) gets `id: null`, because its id names one of the server's requests:
    an error with that id would read as the answer to the client's own request with the same
    id. A message nested too deeply to read is also `-32600` with `id: null`.
  - A request whose `id` is `null`, an object, a fraction or a boolean gets `-32600` with
    `id: null`. MCP requires a string or integer id, and the SDK would otherwise take it as a
    notification and never answer.
  - **Batches are refused:** a JSON array gets one `-32600` with `id: null` and none of its
    items runs. MCP 2025-06-18 removed JSON-RPC batching. The SDK still negotiates 2024-11-05
    and 2025-03-26, whose clients may send batches (2025-03-26 asks servers to accept them),
    but it cannot dispatch a batch's items and answer them as one array, so such a client gets
    this refusal instead.
- `--home` selects the home directory: projects are in `<home>/projects/<id>`. Without it the
  default home is `<repo>/.aeroforge`, which git ignores.
- **What the client may do is set in AeroForge, not here**: Settings → Advanced → *External AI
  clients (MCP)* (permission level, analyses it may run, projects it may see, longest wait)
  and *AI agent limits* (compute quota, import folders). Only a person can change them; the
  next connection uses the new values.
- `--tier`, `--allow-run` and `--import-root` may only **narrow** those settings for one client,
  never widen them: a `--tier` above the level set in Settings is lowered to it, an
  `--allow-run` pattern that is not allowed in Settings is dropped, and an `--import-root`
  outside the folders approved in Settings is dropped, each with a note on stderr. (Behaviour
  change: they used to replace the policy. A client that relied on that needs its level raised
  once in Settings.)
- **Keep the client's configuration out of agents' reach.** Tighten-only covers those three
  flags and nothing else. An agent that can edit the MCP client's configuration (for example a
  project's `.mcp.json` in its working folder) can also change `--home`, the environment
  (`AEROFORGE_HOME`) or the command itself, and so run any program as you; AeroForge cannot
  prevent that. Register AeroForge in the client's per-user configuration rather than in a
  project file an agent can write, and run agents under a separate OS user for real
  separation (SECURITY.md).
- Logs go to stderr; stdout carries the protocol.

## Permission tiers
Tiers are cumulative. For external MCP clients the tier is the *Permission level* in Settings
(`agent.tier`; a client's `--tier` may only lower it) and the default is **`propose`**;
`agent` is never a default there.

| Tier | Tools |
|---|---|
| `read` | `list_projects`, `get_project`, `get_model`, `get_model_schema`, `get_requirements`, `get_history`, `list_solvers`, `list_node_types`, `list_templates`, `get_graph`, `graph_status`, `get_results`, `compare_revisions`, `check_constraints`, `impact_preview`, `get_run`, `airfoil_import` (returns the `AirfoilDefinition`; stores nothing), `list_experiments`, `get_experiment`, `experiment_statistics`, `list_optimisations`, `get_optimisation` |
| `propose` | `propose_change` and `import_geometry`: each creates a draft revision; the head never moves. `define_experiment`, `define_optimisation` (study definitions; no revision). `propose_optimum`: the optimum of a finished run as a draft revision (agents: only with KKT `satisfied` and no failed evaluation). Re-running an interrupted optimisation replays cached evaluations, which assumes the analyses are deterministic |
| `report` | `generate_report` |
| `execute` | `run_analyses`, `run_experiment` and `run_optimisation`, limited to nodes in `run_allowlist` (for studies: the nodes of the study's outputs) |
| `agent` | autonomous: `create_project` (from scratch, a model or a template), `apply_change` and `set_model` (commit an `agent_applied` revision that becomes the head), `set_graph`, `add_analysis_node`, `remove_analysis_node`, `connect_nodes`, `set_node_parameters`, `apply_graph_template`, `import_file` (geometry/airfoil files **inside the project folder**, through a registered importer), `revert_to` (move the head to an existing revision); `run_analyses` for any node (no allow-list; the memory budget and node limits still apply) |

For `run_analyses` below the `agent` tier, the allow-list holds fnmatch patterns on node names or node type ids. The selected nodes **and their ancestors** must all match. At every tier a run is held to the user's memory budget and per-node limits while it executes (a node over one is killed and fails with `ResourceLimitExceeded`), and agents have no override. Every run goes through the normal run queue.

A node's `timeout_s` (in `graph.json`, `add_analysis_node`, `set_node_parameters`) must be a finite JSON number: `inf`, `NaN`, `true` or a string such as `"3600"` is refused (`invalid_request`; the same for a node's `limits`). Like the per-node CPU and memory limits, it may only tighten the user's `node_timeout_s` setting (default 3600 s): a larger value is lowered to it and the node's record notes the lowered value. Only a human run with `override_budget` keeps it; experiments and optimisations follow the same rule (graph-authored limits can never loosen a human-configured ceiling).

### Compute quota (`run_analyses`, `run_experiment`, `run_optimisation`)
Every agent is held to a compute quota, enforced by the service for agent principals (a human
is never limited by it) and refused with `quota_exceeded` before anything runs. A per-run cap
(cases, evaluations, nodes) answers status 409, since the same call can never succeed by being
retried; only the concurrency cap answers 429, as it clears once a run finishes:

| Setting (`agent.…`) | Default | Bounds |
|---|---|---|
| `max_cases_per_run` | 1000 | the cases of one `run_experiment` (1–10 000) |
| `max_evaluations_per_run` | 1000 | the `max_evaluations` of one `run_optimisation` (driver, gradient and KKT evaluations together; 1–10 000) |
| `max_nodes_per_run` | 100 | the analysis nodes one graph run may select (1–10 000): a `run_analyses`' targets and their ancestors (every node without targets), and each case or evaluation of a `run_experiment` or `run_optimisation`; cached nodes count |
| `max_concurrent_jobs` | 2 | runs (analysis, experiment, optimisation) one agent may have in progress at once (1–64); counted per agent name (`aeroforge-mcp --agent-name`, default `ai-agent`; the built-in assistant's chats share `assistant`) |

The defaults come from what the repository's own studies need: the largest experiment in the
tests and validation has 400 cases; gradient-based optimisations there need 25–579
evaluations, and 1000 is the default `max_evaluations` of an SLSQP, COBYLA or differential
evolution definition; differential evolution on the two-variable Rosenbrock function needed
3765, so it is a human run or needs a raised quota. A trust-constr definition defaults to
10 000 evaluations (it runs until its barrier parameter is below tolerance), so an agent with
the default quota sets `max_evaluations` to 1000 or less for it. The largest built-in graph (the `fixed_wing` template) has 11 nodes; 100 leaves room
for hand-built graphs. Nodes are a quota of their own rather than counted against
`max_cases_per_run`: a case is a whole graph run, so counting nodes as cases would refuse
every graph larger than the case cap. The quota keys take JSON integers only (`true`, `"5"`
or `5.0` is refused). Nothing is shortened to fit: lower `max_evaluations` or the sample count, wait for a
run to finish (`get_run`), or ask the user. Only a person sets the quota, in Settings →
Advanced → *AI agent limits*; raising a value there asks for confirmation and is recorded in
the settings audit log. No tool changes it, and the built-in assistant is held to the same
keys (and to `max_study_definitions`, below). If the stored limits cannot be read, no agent
runs until a person repairs them in Settings: the assistant starts no chat (`invalid_config`)
and `aeroforge-mcp` refuses to start, because falling back to the defaults could loosen them.

### Study definitions (`define_experiment`, `define_optimisation`)
These `propose`-tier tools run nothing, but each new study writes a definition file into the
project. An agent may add one only while the project holds fewer than
`max_study_definitions` definitions (experiments and optimisations together; default 200,
1–100 000), else `quota_exceeded` and nothing is written. Defining an existing study again
(the same definition, so the same id) writes nothing new and is always allowed. A
definition is a few KiB, and the repository's tests and validation define a handful per
project, so 200 is generous and keeps what an agent can write to a few MB. Only a person
sets it, in Settings → Advanced → *AI agent limits* (*Study definitions per project*); it
binds external clients and the built-in assistant alike, and humans are not limited.

Every revision message is limited to 10 000 characters (`invalid_request`): `propose_change`,
`apply_change`, `set_model`, `create_project`, `import_geometry` and `propose_optimum` (issue #101).
A blank message is refused, too.

### External MCP clients vs the built-in assistant
| | External MCP client (`aeroforge-mcp`) | Built-in assistant (web panel) |
|---|---|---|
| Tier | Settings → *External AI clients (MCP)* (`agent.tier`); `--tier` may only lower it; default `propose` | per chat: **Agent mode on by default** (`agent`), a toggle drops to propose-only |
| Who chooses | the user, in Settings; the client's configuration can only narrow it | the user, in the panel; *New chats start in* (`assistant.tier`) sets the default of new chats |
| Limits | `max_wait_s`; the compute quota | per chat: tool calls (200), active wall time (60 min), runs (50) — Settings → *Assistant chat limits*; the compute quota from *AI agent limits* |
| Undo | revisions and `revert_to`; history is kept | "Undo this agent session" restores every touched project in one call |

The policy is set in Settings (the web screen; `aeroforge settings set agent.tier execute` on
the command line; `PUT /api/settings` for scripts). Every key is listed, with its bounds, in
`GET /api/settings` and in [design/settings.md](design/settings.md). The built-in assistant
needs no settings; its preferences are in Settings → *Assistant*.

`projects` restricts which projects the agent can see; `null` means all. It applies to every tool: tools taking a `project` are checked before they run, `list_projects` is filtered, and `get_run` reports a run of a disallowed project as `not_found` (exactly like a missing run, so its existence is not disclosed). `list_solvers` and `list_node_types` hold no project data.

### Importing files (`airfoil_import`, `import_geometry`)
An agent gives either the content (`text` or `content_base64`; `import_geometry` takes
`files: [{name, text | content_base64}]`, the imported file first, then the files it
references) or a `path`. A path is read only inside the **approved directories**: the
project folder (relative paths are taken from it; `airfoil_import` needs its `project`
argument for that, and without it takes a relative path from the first `import_roots` entry)
and the directories the user approved in Settings → Advanced → *AI agent limits* (*Folders
agents may import from*, `agent.import_roots`; a client's `--import-root` may only narrow
them). The built-in assistant uses the same folders. If the AI agent limits cannot be read
(an invalid folder list included), nothing falls back to defaults: no chat starts and
`aeroforge-mcp` refuses to start until a person repairs them in Settings. Agents cannot change
the list. Approved folders may not be nested (Settings refuses a folder inside another), and
an approved folder's parent folders must not be writable by agents: an agent that can write
the parent can replace the approved folder itself with a link. Every file an import reads is
judged on its open descriptor, not on its path: the operating system reports which file is
open (macOS, Linux, Windows), that file must be inside the folders approved in Settings (and
inside the narrower `--import-root` folders, if any), and its bytes are read from that same
descriptor. A folder or link an agent swaps while the import runs therefore cannot make it
return an outside file; on a system that cannot report a descriptor's path, path imports by
agents are refused (send the content instead). A path
is refused with `path_not_allowed` when:
- it contains `..`, a NUL byte, or is a URL;
- after resolving symbolic links it is outside every approved directory. Containment is
  decided by file identity (device and inode), so another spelling of an approved folder on
  a case-insensitive file system is recognised, and `/data/approved-evil` is not inside
  `/data/approved`;
- a component below the approved directory starts with `.` (hidden files such as `.ssh`,
  `.env`);
- it is inside the AeroForge home (other projects, the settings file) or the server state
  directory (the API token, the saved API key), except for the importing project's own folder;
- it is not a regular file (FIFO, device, folder);
- it is the same file (device and inode) as a file in the server state directory or the
  home's settings file (a hard link to the token), or it has more than one hard link at all:
  a hard link can name a file anywhere on the volume without showing it in its path, and such
  files are rare outside package stores and backups, so the error asks for a plain copy.

The files the imported file references (AVL `AFILE` and `.mass`, glTF buffers, XFLR5 foils)
follow the same rules when they are opened (hidden components, home and state directory,
hard links), and importers open only regular files, without blocking: a reference to a FIFO
is refused at once, never waited on. Such a refusal is `unsafe_input`. The revision `message`
is limited to 10 000 characters.

Paths outside the approved directories are refused the same way whether or not they exist
(no existence oracle). Importer options that name other local files or widen the safety rules
(`allow_outside_paths`, `mass_file`, `airfoil_files`, `limits`) are not offered: the size
limits are the user's (Settings → Advanced → *Imports*) for every caller. Limits and
error codes are those of the HTTP API ([api.md](api.md#imports-56-57)): `limit_exceeded`,
`import_failed`, `unsafe_input`, `component_required` (the `cad` component is not installed;
`details` holds the install offer for the human user: agents cannot install components),
`invalid_request`. `import_geometry` creates a draft authored
by `ai_agent` at every tier (also `agent`); it never approves and never moves the head.

Every tool has a typed JSON input schema (pydantic, extra keys rejected). Results are returned both
as JSON text and as `structured_content`. Errors come back as `is_error` results carrying `{"error": {code, message, details}}`.

## What agents are told
Every tool description ends with the same preamble:
- Numbers carry a unit, provenance, error bars and validity, and agents must quote them only as returned.
- Results that are not fresh have no values.
- Anything the agent computes itself must be labelled `ai_hypothesis`.
- The agent must never present its own estimates or arithmetic as AeroForge results.

## Built-in assistant (`aeroforge.ai`)
- Always present; nothing to enable. It drives an agent CLI already installed and signed in on this machine (Claude Code, Codex, OpenCode, Antigravity, Gemini CLI) or a custom OpenAI-compatible endpoint. The agent gets exactly one MCP server: this one, started as `aeroforge-mcp --bridge FILE`, which forwards to the chat's gateway in the running service. Details, per-provider invocation and limits: [design/ai-agents.md](design/ai-agents.md).
- API keys are never stored with the other settings: agent CLIs use their own logins, and a custom endpoint's key is entered in Settings → Advanced → *Custom endpoint*, which keeps it in the per-user state directory (owner-only file), never shows it again, and sends it only to the server it was entered for. A key placed in the settings file is rejected.
- Everything the agent writes is labelled `ai_hypothesis`; events stream as NDJSON.
- Tests use fake CLIs speaking each CLI's protocol and an in-process fake endpoint; they never call a real model.

## Typical agent loop
1. `list_projects`, then `get_model` / `check_constraints` to see where the design stands.
2. `impact_preview` with candidate edits, which shows which analyses they invalidate.
3. `propose_change`, which creates a draft for a human to review.
4. With the `execute` tier: `run_analyses` on the draft revision.
5. `compare_revisions` (head vs draft) and `generate_report`.
6. A human reviews and approves in the IDE or with `aeroforge approve`.

At the `agent` tier the loop can start from nothing: `get_model_schema` and `list_node_types`,
`create_project`, graph tools, `apply_change`, `run_analyses`, `get_results`,
`generate_report`. Every revision it commits is `agent_applied` and the report lists them as
agent-applied and unreviewed until a human approves them.
