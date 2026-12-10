# AeroForge for AI agents: the MCP server and the built-in assistant

AI agents reach AeroForge through one tool layer, `aeroforge.service.tools.AgentGateway`. The
MCP server (`aeroforge-mcp`) and the built-in assistant (`/api/assistant/chat`) both use it:
- The agent acts as an `ai_agent` principal, so every revision it creates is a **draft**.
- **There is no approval tool.** The agent cannot approve revisions, move the head, change the analysis graph, change execution settings, or override the memory budget.
- Every tool call runs inside `agent_scope()`. The `aeroforge-mcp` process calls `aeroforge.project.enter_agent_context()` at start-up, so no human session or `HumanApprovalCapability` can be minted in it or in its child processes. Both guards are tested, including against a tool that tries to mint a session itself.
- **Agents never get the HTTP API token** ([api.md](api.md#authentication)). No tool returns the token or the path of its file: the file lives in the per-user state directory, outside the project home that tools read, and no tool reads arbitrary files. `aeroforge.server.security.read_token()` refuses to run in an agent-context process, and `aeroforge-server` refuses to start in one. A test runs every tool at the `execute` tier with a token file present and checks that neither the token nor its path appears in any output.
- Residual risk (D-019 threat model): an agent that also has a shell under the user's own OS account can read the token file, like any other file of that user. Run agents under a separate OS user for real separation (D-019, "Deployment").

## Running the MCP server
The MCP server uses the official `mcp` SDK (MIT) and runs over stdio. Install it with `uv sync --extra mcp`, then:
```
uv run aeroforge-mcp [--home DIR] [--tier read|propose|report|execute] \
                     [--allow-run PATTERN ...] [--agent-name NAME]
```
Example client configuration (Claude Desktop, Claude Code, or any stdio MCP client):
```json
{"mcpServers": {"aeroforge": {
  "command": "uv",
  "args": ["--directory", "/path/to/AeroForge", "run", "aeroforge-mcp", "--tier", "propose"],
  "env": {"AEROFORGE_HOME": "/path/to/aeroforge-home"}}}}
```
- `AEROFORGE_HOME` (or `--home`) selects the home directory. Projects are in `<home>/projects/<id>`, and the policy is in `<home>/config.json`. The default home is `<repo>/.aeroforge`, which git ignores.
- Logs go to stderr; stdout carries the protocol.

## Permission tiers
Tiers are cumulative. The default is **`propose`**.

| Tier | Tools |
|---|---|
| `read` | `list_projects`, `get_project`, `get_model`, `get_requirements`, `get_history`, `list_solvers`, `list_node_types`, `graph_status`, `get_results`, `compare_revisions`, `check_constraints`, `impact_preview`, `estimate_run`, `get_run` |
| `propose` | `propose_change`: creates a draft revision; the head never moves |
| `report` | `generate_report` |
| `execute` | `run_analyses`, limited to nodes in `run_allowlist` |

For `run_analyses`, the allow-list holds fnmatch patterns on node names or node type ids. The selected nodes **and their ancestors** must all match. A run whose estimate exceeds the user's memory budget is refused (`over_budget`), and agents have no override.

Policy is set in `<home>/config.json`; the command-line flags override it:
```json
{
  "agent": {"tier": "execute", "run_allowlist": ["planform", "aero.*"],
            "projects": ["demo"], "max_wait_s": 300},
  "assistant": {"enabled": true, "base_url": "http://127.0.0.1:8080/v1",
                "model": "my-local-model", "api_key_env": null,
                "permissions": {"tier": "propose"}}
}
```
`projects` restricts which projects the agent can see; `null` means all. It applies to every tool: tools taking a `project` are checked before they run, `list_projects` is filtered, and `get_run` reports a run of a disallowed project as `not_found` (exactly like a missing run, so its existence is not disclosed). `list_solvers` and `list_node_types` hold no project data.

Every tool has a typed JSON input schema (pydantic, extra keys rejected). Results are returned both
as JSON text and as `structured_content`. Errors come back as `is_error` results carrying `{"error": {code, message, details}}`.

## What agents are told
Every tool description ends with the same preamble:
- Numbers carry a unit, provenance, error bars and validity, and agents must quote them only as returned.
- Results that are not fresh have no values.
- Anything the agent computes itself must be labelled `ai_hypothesis`.
- Estimates the tool reports as "no estimate available" must not be invented.

## Built-in assistant (`aeroforge.ai`)
- The assistant uses an OpenAI-compatible chat-completions client with tool calling. It is **disabled by default** and has **no default endpoint**.
- To enable it, set `assistant.enabled`, `base_url` and `model` in `config.json`.
- API keys are never stored in config. `api_key_env` names the environment variable that holds the key, and keys in the config file are rejected.
- The assistant's tools are the gateway tools at its configured tier (default `propose`).
- Replies are `{text, provenance: "ai_hypothesis", tool_calls, model}`.
- Tests use an in-process fake endpoint (httpx `MockTransport`) and never call a real model.

## Typical agent loop
1. `list_projects`, then `get_model` / `check_constraints` to see where the design stands.
2. `impact_preview` with candidate edits, which shows which analyses they invalidate.
3. `propose_change`, which creates a draft for a human to review.
4. With the `execute` tier: `estimate_run`, then `run_analyses` on the draft revision.
5. `compare_revisions` (head vs draft) and `generate_report`.
6. A human reviews and approves in the IDE or with `aeroforge approve`.
