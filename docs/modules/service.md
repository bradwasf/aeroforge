# Module: `aeroforge.service`: use-cases behind the API, CLI and MCP server

Status: **implemented** (unit, HTTP, WebSocket and MCP tests pass; not yet independently verified).
Clients: `aeroforge.server` (HTTP, [docs/api.md](../api.md)), `aeroforge.cli`, `aeroforge.mcp`
and `aeroforge.ai` ([docs/mcp.md](../mcp.md)).

This layer is the only place where use-cases are implemented. HTTP, CLI and MCP are thin
adapters over `AeroForgeService`. Node types, graph templates and solvers are discovered
through registries (`plugins.discover()`), never hard-coded.

## Public API
| Entry point | Purpose |
|---|---|
| `AeroForgeService(home=None, *, plugins=None, max_workers=None, clock=None, bus=None)` | facade; projects live under `<home>/projects/<id>` |
| `local_session(user=None)` → `HumanSession` | verified human identity; **only** HTTP/CLI call it |
| `agent(name)` → `AgentPrincipal` | identity for MCP / assistant |
| `create_project`, `open_project`, `list_projects` | project lifecycle (`template="auto"` picks by vehicle class) |
| `get_model(project, revision, path=)`, `get_requirements`, `history`, `list_revisions`, `get_revision` | read revisions (head, full id or unique prefix of 8 or more hex characters) |
| `create_revision`, `propose_change(edits, message, by)` | new revisions; edits are validated through `load_aircraft`; an agent's revision is a draft and never moves the head |
| `approve_revision(project, rev, by=HumanSession)`, `set_head(by=HumanSession)` | human-only; mints a `HumanApprovalCapability` per approval |
| `get/set_graph_definition`, `apply_template`, `list_node_types`, `list_templates`, `list_solvers` | analysis graph (`graph.json`); changing it is human-only |
| `graph_status`, `impact_preview(edits)` | staleness with reasons; what an edit would invalidate (stores nothing) |
| `estimate_run(project, revision, targets=)` | pre-run resource estimate and budget check (D-018) |
| `run_analyses(..., by, wait, timeout, override_budget)` | background job; `graph.*` progress events; cancellable |
| `get_results`, `check_constraints`, `compare_revisions` | fresh results only, with error bars; uncertainty-aware compliance; diffs |
| `define/list/get/run_experiment`, `export_*` | sweeps (grid, zip, random); JSON/CSV/Parquet export |
| `generate_report(..., background=)`, `list_reports`, `report_file` | HTML, Markdown and JSON evidence, with optional SVG plots |
| `get_settings`, `update_settings(changes, by=HumanSession)` | worker count, memory budget, and hardware facts |
| `get_run`, `list_runs`, `cancel_run`, `wait_run` | jobs of every kind (`run`, `experiment`, `report`) |
| `tools.AgentGateway`, `tools.tool_catalog()` | the agent-facing tool layer shared by MCP and the assistant |

Errors are `ServiceError` subclasses carrying `code` and `status`:

| Class | Status | Code |
|---|---|---|
| `NotFoundError` | 404 | |
| `InvalidRequestError` | 422 | |
| `PermissionDeniedError` | 403 | |
| `ConflictError` | 409 | |
| `OverBudgetError` | 409 | `over_budget` |
| `UnavailableError` | 503 | |

## Numbers shown to users
Every number the service returns carries:
- its SI unit;
- a provenance class (`analytical`, `solver_output`, `experimental_data`, `validated`, `human_approved`, `ai_hypothesis`);
- error bars (D-015), which are `numerical_error` (+ method), `model_uncertainty` (+ source), `total_uncertainty` and `uncertainty_status` (`quantified`, `partial` or `unquantified`; `null` means unquantified and is never 0);
- `validity` (`validated` or `unvalidated`, with its basis).

A validity-domain flag of severity warning or error forces `unvalidated`. Results that are not
`fresh` have no values: stale values are never returned.

Constraint compliance (`check_constraints`) evaluates every constraint expression in SI, with
these rules:
- The uncertainty U of the constraint function is propagated by central secants over the inputs' total half-widths.
- The outcome is `met` if margin − U ≥ 0, `violated` if margin + U < 0, and otherwise `indeterminate`.
- If any input is unquantified, the result is the nominal comparison with basis `nominal_only`.

Requirements aggregate the statuses of their constraints.

## Identity and approval (M5)
- `HumanSession` is HMAC-tagged with a per-process key. `verify` rejects forged sessions.
- `require_human` refuses `AgentPrincipal`s, and refuses any call made inside `agent_scope()` or after `aeroforge.project.enter_agent_context()`.
- `approve_revision` mints the store's `HumanApprovalCapability` from the verified session, so the capability is never stored or passed around.
- `AgentGateway.call` runs every tool inside `agent_scope()`.
- `aeroforge-mcp` calls `enter_agent_context()` at start-up.

Tests show that an MCP or assistant path cannot approve, cannot move the head, cannot change the graph or the settings, and cannot override a budget. This holds even with a malicious tool that tries to mint a session.

## Execution, resources and budgets (D-018)
- **Non-blocking:** analysis runs, experiments and (from HTTP) reports run as background jobs on their own threads. Progress goes to the event bus, which feeds `/api/events`. Every job can be cancelled with `cancel_run(id)`:
  - Graph runs: the engine stops scheduling and cooperative nodes stop.
  - Experiments: stop between cases.
  - Reports: stop between stages, raising `JobCancelled`.
- **Settings** (`<home>/config.json`, section `execution`, written atomically):
  - `max_workers` is 1–256. The default is min(4, CPUs).
  - `memory_budget_bytes` is ≥ 64 MiB, or `null` for no budget.
  - The constructor's `max_workers` overrides the setting for one process without saving it.
  - `hardware()` reports the CPU count (`os.process_cpu_count`) and physical memory (`GlobalMemoryStatusEx` on Windows, `sysconf` elsewhere). If the OS does not provide a value, it is `null` with a reason.
- **Estimates:**
  - A node type may provide a cost model: `@classmethod estimate_resources(model, settings) -> {cpu_seconds, peak_memory_bytes, disk_bytes, parallel_efficiency, basis, provenance}`.
  - Without one, the node reports `estimate: null` and a reason starting `no estimate available`.
  - If the resolved solver adapter has an `estimate(problem)` cost model, the reason says so. The adapter's problem is only built inside the node, so it cannot be priced before the run.
  - Fresh nodes are listed as `will_run: false`.
  - Totals: CPU and disk are sums, given only when every node that will run has an estimate. Peak memory is bounded by the sum of the `max_workers` largest per-node peaks.
- **Budget check** (runs and experiments):
  - `budget_status` is one of `no_budget`, `within`, `incomplete` (the known part fits but some nodes cannot be checked) or `exceeds`.
  - `exceeds` is refused with `OverBudgetError` unless a human session passes `override_budget`. Agents never can.
  - A refused job is never downgraded.
  - The job's `params` record `budget_status`, `budget_overridden` and `nodes_without_estimate`.
  - Experiments are checked against their base revision; variation between cases is not re-estimated.
- **Lazy optional dependencies:**
  - matplotlib (`report`), pyarrow (`io`), mcp (`mcp`), httpx (`ai`) and solver packages are imported only when used.
  - A missing package means no plots (the report says why), a 503 for Parquet export, or a plugin problem listed by `/api/health`.
  - `tests/test_execution.py` runs the server with these packages blocked from import.
- **Portability:**
  - No POSIX-only calls in this layer.
  - The port check treats any bind error as "in use".
  - The OS user comes from `getpass` (Windows `USERNAME`).
  - Paths go through `pathlib`; report-relative paths are written with `/`.
  - Store locking is `aeroforge.project`'s concern (issue #25).

## Reports
`reports/<rev12>[-vs-<rev12>]/` contains:
- `evidence.json` (`aeroforge.evidence/1`);
- `report.md`;
- `report.html` (self-contained);
- `plots/*.svg`, only when matplotlib is installed. Plots are never placeholders.

The evidence covers:
- the revision, approval and diff;
- the derived configuration (provenance `analytical`);
- compliance, with the requirement → constraint → output → value ± U chain;
- each analysis, with its error bars, validity, solver and seed;
- **validation evidence**: each solver used, linked to the files in `validation/benchmarks/results` that name it (by sha256), or "no benchmark evidence";
- reproducibility: git commit and dirty state, Python, platform, package versions, seeds and rerun commands.

`content_sha256` hashes everything except the `volatile` block (generation time, author and timings). Regenerating a report from the same inputs therefore gives identical content, which is tested.

## Paths and safety
- Project and report ids match `[a-z0-9][a-z0-9_-]{0,63}`.
- Every resolved path is checked to lie inside `<home>/projects`.
- Report files are served from an allow-list: `report.html`, `report.md`, `evidence.json` and `plots/<slug>.svg`.

## Limits
- Estimates are advisory. No OS-level memory or CPU limit is applied to in-process nodes, and ARCHITECTURE §8 psutil/Job Objects enforcement is not implemented here.
- No adapter or node in the tree ships a cost model yet, so real projects currently show "no estimate available".
- Jobs live in memory (the most recent 200). A server restart forgets running and finished jobs; their results stay in the store.
- One server process per home is assumed for job bookkeeping. The store itself is safe across processes.
- No mesh route yet: it will be added when `aeroforge.geometry` provides `aeroforge.mesh-payload/1`.
