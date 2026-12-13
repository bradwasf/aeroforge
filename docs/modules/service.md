# Module: `aeroforge.service`: use-cases behind the API, CLI and MCP server

Status: **implemented** (unit, HTTP, WebSocket and MCP tests pass; not yet independently verified).
Clients: `aeroforge.server` (HTTP, [docs/api.md](../api.md)), `aeroforge.cli`, `aeroforge.mcp`
and `aeroforge.ai` ([docs/mcp.md](../mcp.md)).

This layer is the only place where use-cases are implemented. HTTP, CLI and MCP are thin
adapters over `AeroForgeService`. Node types, graph templates and solvers are discovered
through registries (`plugins.discover()`), never hard-coded.

A solver resolved from the adapter registry (`AdapterRegistryCatalog`) has the identity
`SolverIdentity(id, version)`. `version` is the detected version banner. For external
executables whose `Availability` carries `executable_sha256` (AVL, XFOIL) it is
`<banner>+sha256:<digest>`, so two builds that print the same banner get different node cache
keys (PR #34, verification finding K1). Reports trim the digest to 12 hex digits for display;
the result records and CSV export keep it whole.

## Public API
| Entry point | Purpose |
|---|---|
| `AeroForgeService(home=None, *, plugins=None, max_workers=None, clock=None, bus=None)` | facade; projects live under `<home>/projects/<id>` |
| `local_session(user=None)` → `HumanSession` | verified human identity; **only** HTTP/CLI call it |
| `agent(name)` → `AgentPrincipal` | identity for MCP / assistant |
| `create_project`, `open_project`, `list_projects` | project lifecycle (`template="auto"` picks by vehicle class) |
| `get_model(project, revision, path=)`, `get_requirements`, `history`, `list_revisions`, `get_revision` | read revisions (head, full id or unique prefix of 8 or more hex characters) |
| `create_revision`, `propose_change(edits, message, by)` | new revisions; edits are validated through `load_aircraft`; an agent's proposal is a draft and never moves the head |
| `approve_revision(project, rev, by=HumanSession)`, `set_head(by=HumanSession)` | human-only; mints a `HumanApprovalCapability` per approval |
| `get/set_graph_definition`, `apply_template`, `list_node_types`, `list_templates`, `list_solvers` | analysis graph (`graph.json`); changing it is human-only except through the agent-tier methods |
| `graph_status`, `impact_preview(edits)` | staleness with reasons; what an edit would invalidate (stores nothing) |
| `estimate_run(project, revision, targets=)` | pre-run resource estimate and budget check |
| `run_analyses(..., by, wait, timeout, override_budget)` | background job; `graph.*` progress events; cancellable |
| `get_results`, `check_constraints`, `compare_revisions` | fresh results only, with error bars; uncertainty-aware compliance; diffs |
| `define/list/get/run_experiment`, `export_*`, `experiment_statistics` | sweeps (grid, zip, random; i.i.d., LHS or Sobol replicates); JSON/CSV/Parquet export; Monte Carlo statistics ([mc-optimisation.md](mc-optimisation.md)) |
| `define/list/get/run_optimisation`, `propose_optimum` | optimisation studies through the graph (SciPy drivers); the optimum only as a draft revision |
| `generate_report(..., background=)`, `list_reports`, `report_file` | HTML, Markdown and JSON evidence, with optional SVG plots |
| `get_settings`, `apply_settings(changes, by=HumanSession, expected=, confirm_loosen=, dry_run=, reset=)`, `update_settings(changes, by=HumanSession)` | every setting by key (registry: `settings_schema`, storage and checks: `settings_manager`, see [design/settings.md](../design/settings.md)); `update_settings` is the older execution-only entry point; hardware facts |
| `get_run`, `list_runs`, `cancel_run`, `wait_run` | jobs of every kind (`run`, `experiment`, `optimisation`, `report`) |
| `tools.AgentGateway`, `tools.tool_catalog()` | the agent-facing tool layer shared by MCP and the assistant; tiers `read` … `execute` and autonomous `agent` ([mcp.md](../mcp.md#permission-tiers)) |
| `agent_apply_change`, `agent_commit_model`, `agent_create_project`, `agent_set_graph_definition`, `agent_apply_template`, `agent_set_head` | agent-tier operations (AI principals only): commits move the head and are marked `agent_applied` (`Project.mark_agent_applied`), never approved |
| `import_file(project, path, by, kind=)` | import a geometry/airfoil file **inside the project folder** with a registered `Plugins.add_importer` importer |
| `import_geometry(project, by, files=, path=, allow_paths=False, path_roots=, message=, options=)` | import geometry content (or, for agents, a path inside approved directories) as a **draft** revision with provenance ([geometry-import.md](geometry-import.md#integration-service-http-mcp-issue-57)) |
| `import_airfoil(request, by, allow_paths=False, path_roots=, project=)` | import an airfoil file; returns its `AirfoilDefinition`; stores nothing ([airfoil-import.md](airfoil-import.md#integration)) |
| `trash_project(project, by=HumanSession)`, `head_of`, `project_exists` | move a project to `<home>/trash/` (human-only; refuses while jobs run) |

Errors are `ServiceError` subclasses carrying `code` and `status`:

| Class | Status | Code |
|---|---|---|
| `NotFoundError` | 404 | |
| `InvalidRequestError` | 422 | |
| `PermissionDeniedError` | 403 | |
| `ConflictError` | 409 | |
| `OverBudgetError` | 409 | `over_budget` |
| `QuotaExceededError` | 409 | `quota_exceeded` (an agent principal's compute quota, `aeroforge.service.quota`: a per-run cap or the study-definition cap; retrying cannot succeed) |
| `ConcurrencyQuotaError` | 429 | `quota_exceeded` (the agent already has `max_concurrent_jobs` runs in progress) |
| `UnavailableError` | 503 | |

## Numbers shown to users
Every number the service returns carries:
- its SI unit;
- a provenance class (`analytical`, `solver_output`, `experimental_data`, `validated`, `human_approved`, `ai_hypothesis`);
- error bars, which are `numerical_error` (+ method), `model_uncertainty` (+ source), `total_uncertainty` and `uncertainty_status` (`quantified`, `partial` or `unquantified`; `null` means unquantified and is never 0);
- `validity` (`validated` or `unvalidated`, with its basis).

A validity-domain flag of severity warning or error forces `unvalidated`. Results that are not
`fresh` have no values: stale values are never returned.

Constraint compliance (`check_constraints`) evaluates every constraint expression in SI, with
these rules (`aeroforge.service.constraint_math`, `service.evaluate_constraint`):
- **Range bound.** Each input `x_i ± u_i` (total half-width) spans the interval `[x_i − u_i, x_i + u_i]`. The expression is evaluated with interval arithmetic over that box: Moore, R. E., Kearfott, R. B. & Cloud, M. J., *Introduction to Interval Analysis*, SIAM, 2009 (ch. 2–4; inclusion property, Thm 5.1). The enclosure contains every value the expression takes over the box; it can be wider than the true range (dependency problem: `x*x` over `[−1, 1]` gives `[−1, 1]`), never narrower.
- **Rounding.** Endpoints are exact rationals (every float is one), so the box, `+ − × ÷` and integer powers are exact. Rounding happens only where needed and always outward (`math.nextafter`): `sqrt` (correctly rounded IEEE result, direction checked exactly), endpoints above 4096 bits, the float endpoints reported, and non-integer powers (platform `pow` widened by 4 ulp, an assumption on the libm documented in the module).
- **Special cases.** `abs` and even powers over intervals containing 0 are exact (`[0, max(|lo|, |hi|)ⁿ]`). Division by an interval containing 0, `sqrt` of an interval reaching below 0 and non-integer powers of intervals reaching 0 have no finite enclosure: the status is `indeterminate`, never `met`.
- **Verdict.** `met` if the whole margin enclosure is ≥ 0, `violated` if it is entirely < 0, otherwise `indeterminate`. The reported `uncertainty` is the half-width of the smallest interval centred on the nominal value that contains the enclosure.
- **Linearised estimate.** The first-order secant sum `Σ|f(x + u_i e_i) − f(x − u_i e_i)|/2` (the method used before the D6 fix) is reported only as `linearised_estimate`, labelled "not a bound", and never decides a verdict. It is 0 for `abs(x)` or `x²` at `x = 0`, which is why it cannot be used as a bound.
- If any input is unquantified, the result is the nominal comparison with basis `nominal_only`.
- **Units (D8).** The dimension of every `analysis.output` (from its unit, via the unit registry) is propagated through the expression tree; `+`, `−`, `min`, `max` need equal dimensions, `×`/`÷` combine them, `**` needs a constant dimensionless exponent and integer resulting exponents, `sqrt` even exponents. Bare numbers are SI values. A mismatch, inside the expression or against the bound, gives status `error` with a readable reason.
- **Limits (D11).** Expressions are limited at validation time to 2000 characters, depth 64 and 400 syntax nodes; `abs`/`sqrt` take one argument, `min`/`max` two to 64. Evaluation also maps `RecursionError`/`TypeError` to status `error`, so no stored model can make compliance fail with HTTP 500.

Requirements aggregate the statuses of their constraints.

## Identity and approval (M5)
- `HumanSession` is HMAC-tagged with a per-process key. `verify` rejects forged sessions.
- `require_human` refuses `AgentPrincipal`s, and refuses any call made inside `agent_scope()` or after `aeroforge.project.enter_agent_context()`.
- `approve_revision` mints the store's `HumanApprovalCapability` from the verified session, so the capability is never stored or passed around.
- `AgentGateway.call` runs every tool inside `agent_scope()`.
- `aeroforge-mcp` calls `enter_agent_context()` at start-up.

Tests show that an MCP or assistant path cannot approve, change the settings or override a budget at any tier, and below the `agent` tier cannot move the head or change the graph. This holds even with a malicious tool that tries to mint a session. At the autonomous `agent` tier the head moves only to `agent_applied` revisions (a separate marker file, so revision hashes are unchanged); `status` is `approved` > `agent_applied` > `draft`, and `model_provenance` maps `agent_applied` to `ai_hypothesis`. Reports list the agent-applied, unreviewed revisions in their history (`agent_applied_unreviewed` in the evidence).

## Execution, resources and budgets
- **Non-blocking:** analysis runs, experiments and (from HTTP) reports run as background jobs on their own threads. Progress goes to the event bus, which feeds `/api/events`. Every job can be cancelled with `cancel_run(id)`:
  - Graph runs: the engine stops scheduling and cooperative nodes stop.
  - Experiments: stop between cases.
  - Reports: stop between stages, raising `JobCancelled`.
- **Agent compute quota** (`aeroforge.service.quota`, issue #96): `run_analyses`,
  `run_experiment` and `run_optimisation` take `quota: AgentQuota | None`. For an agent
  principal the given quota (the gateway passes its `AgentPermissions.quota`), else the
  default `AgentQuota()`, is enforced; a human session is never limited. Cases
  (`max_cases_per_run`, default 1000) and an optimisation's `max_evaluations`
  (`max_evaluations_per_run`, default 1000) are checked before anything runs, and so is
  the number of nodes one graph run selects (`max_nodes_per_run`, default 100, issue #101:
  a `run_analyses`' targets and their ancestors, or every node without targets; each case
  or evaluation of a study, its outputs' nodes and their ancestors; cached nodes count).
  Running jobs per agent name (`max_concurrent_jobs`, default 2) are counted under the job
  registry's lock (`JobManager.start(admit=...)`), so concurrent starts cannot both pass.
  Over a per-run cap: `QuotaExceededError` (409, like `over_budget`: retrying cannot
  succeed); over the concurrency cap: its subclass `ConcurrencyQuotaError` (429). Both have
  the code `quota_exceeded`. The quota comes only from the user's settings (Settings →
  Advanced → AI agent limits, section `agent`; integers only, `true` or `"5"` is refused); see
  [mcp.md](../mcp.md#compute-quota-run_analyses-run_experiment-run_optimisation).
- **Every job ends in a terminal state**: a job function that raises a `BaseException`
  (`SystemExit`, a `KeyboardInterrupt` raised by job code) ends `failed` with its error,
  not `running` (issue #101).
- **Execution settings** (Settings → Performance and Run limits; stored in section `execution`
  of the home's settings file through `ConfigFile`, one lock for every writer). An invalid
  section never stops the service: the defaults apply, `get_settings()["errors"]` reports it,
  and agent runs are refused (`settings_invalid`, 409) until a person repairs it:
  - `max_workers` is 1–256. The default is min(4, CPUs).
  - `memory_budget_bytes` is ≥ 64 MiB, or `null` for no budget.
  - `node_cpu_seconds` (> 0) and `node_memory_bytes` (≥ 64 MiB), each `null` by default: the default per-node limits (T19), enforced while each node runs. A node's own `limits` in `graph.json` (`{"cpu_seconds": …, "memory_bytes": …}`, `memory_bytes` ≥ 64 MiB) may only tighten them: a larger value is lowered to the setting (`limits_above_default` in the estimate) unless a human session starts the run with `override_budget`, because `graph.json` is agent-writable and these settings are not. Unset limits are left out of `config.json` and of `get_settings()`, so a configuration written before T19 is unchanged; HTTP returns them as `null`. See [execution.md](execution.md#per-node-limits-nodelimits).
  - `node_timeout_s` (> 0, finite; default 3600 s, `null` = no ceiling): the wall-clock ceiling of every node's timeout, by the same rule (issue #90). A node without its own timeout gets it; a node type's or `graph.json`'s `timeout_s` may only tighten it unless a human runs with `override_budget`. Left out of `config.json` at its default; `get_settings()` always reports it.
  - The constructor's `max_workers` (`aeroforge-server --workers`) overrides the setting for one process; it is never saved, and `get_settings()["overrides"]` reports it.
  - **Import settings** (section `imports`): `max_upload_bytes`, `max_triangles`, `max_vertices`, `cad_timeout_s`, applied to every import (`import_limits()`); fixed ceilings, derived in `aeroforge.service.settings`. Agent imports are refused while the section is invalid.
  - `hardware()` reports the CPU count (`os.process_cpu_count`) and physical memory (`GlobalMemoryStatusEx` on Windows, `sysconf` elsewhere). If the OS does not provide a value, it is `null` with a reason.
- **Estimates:**
  - A node type may provide a cost model: `@classmethod estimate_resources(model, settings) -> {cpu_seconds, peak_memory_bytes, disk_bytes, parallel_efficiency, basis, provenance}`.
  - Without one, the node reports `estimate: null` and a reason starting `no estimate available`.
  - If the resolved solver adapter has an `estimate(problem)` cost model, the reason says so. The adapter's problem is only built inside the node, so it cannot be priced before the run.
  - Fresh nodes are listed as `will_run: false`.
  - Totals: CPU and disk are sums, given only when every node that will run has an estimate. Peak memory is bounded by the sum of the `max_workers` largest per-node peaks.
  - Each node also lists its effective `limits`. A node whose estimated CPU time or peak memory is over its limit is listed in `totals.nodes_over_limit` (`{node, kind, unit, estimate, limit}`).
- **Budget check** (runs and experiments):
  - `budget_status` is one of `no_budget`, `within`, `incomplete` (the known part fits but some nodes cannot be checked) or `exceeds` (over the memory budget, or any node over its own limit).
  - `exceeds` is refused with `OverBudgetError` unless a human session passes `override_budget`. Agents never can.
  - A refused job is never downgraded.
  - An override lifts only the refusal. The per-node limits are still enforced at run time: a node that really exceeds one is killed (its whole process tree) and fails with `ResourceLimitExceeded`; no result is stored.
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
- **validation evidence**: each solver used, linked (by sha256) to the JSON files in `validation/benchmarks/results` whose structured metadata names exactly that solver id (`solver`, `solver_id`, `adapter` or `adapter_id`, a string or `{id}`), or "no benchmark evidence". File and directory names are never used for attribution (D7);
- reproducibility: git commit and dirty state, Python, platform, package versions, seeds and rerun commands.

`content_sha256` hashes everything except the `volatile` block (generation time, author and timings). Regenerating a report from the same inputs therefore gives identical content, which is tested.

## Paths and safety
- Project and report ids match `[a-z0-9][a-z0-9_-]{0,63}`.
- Every resolved path is checked to lie inside `<home>/projects`.
- Report files are served from an allow-list: `report.html`, `report.md`, `evidence.json` and `plots/<slug>.svg`, with `Content-Security-Policy: sandbox; default-src 'none'; img-src data:; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'`, `X-Content-Type-Options: nosniff` and `Cross-Origin-Resource-Policy: same-origin` (D10).
- The HTTP layer (Host and Origin allow-lists, per-start token, JSON-only bodies, body-size limit) is described in [docs/api.md](../api.md#authentication).

## Limits
- Estimates are advisory; the per-node limits are what is enforced. A node with a limit runs in its own process (psutil sampling plus `RLIMIT_CPU` on POSIX, see [execution.md](execution.md)). Without any limit, a node runs as before with no OS limit. The Windows paths are untested on Windows until the VM run.
- No adapter or node in the tree ships a cost model yet, so real projects currently show "no estimate available".
- Jobs live in memory (the most recent 200). A server restart forgets running and finished jobs; their results stay in the store. A job running when the process exits is abandoned (its thread dies with the process) and is unknown after the restart; start it again.
- Project summaries carry `log_integrity` (`ok`/`broken`) and `log_problem`. Opening, reading and writing a project run the crash recovery of the project log (write-ahead, [graph.md](graph.md) "Tamper-evident, crash-consistent log"): only a line announced in `log.head` is adopted, and every repair (a head rolled forward, a torn tail cut, with its size and SHA-256) is recorded by a `log_recovered` event. Anything else is reported, never repaired: a line that is not JSON (`NaN`/`Infinity`, nesting deep enough to exhaust the parser, an integer over the digit limit), a line `log.head` does not announce, a `log.jsonl` or `log.head` that is a symlink, FIFO or directory (opened with `O_NOFOLLOW`/`O_NONBLOCK`, regular files only). A consistent log is read without the lock, so reads do not wait for a writer. Repairs happen only under the cross-process project lock (`flock` on POSIX, `msvcrt.locking` on Windows); without one a process that only opens or lists projects never writes, and a write that would need a repair is refused (`ProjectWriteError`). A failure seen without the lock is checked again under it, so an append in progress is not reported. `aeroforge-server` prints a warning at start-up for every broken log, with control characters in project text escaped. The project lock opens `.lock` the same way, so a planted `.lock` symlink is never followed or created through; a project whose `.lock` is not a regular file can be listed and read, and a write answers 409 `project_unwritable`. A project whose `project.json` does not load, or whose `head` names no revision, is listed with `error` and answers 422 `project_unreadable` on its routes, never 500; with a dangling `head`, revisions and reports can still be listed. If the revision file under an unchanged head was deleted, `PUT …/head` repairs it; a `head` edited into `project.json` without a `head_moved` event is log damage, so writes answer 409 `project_unwritable` (the head's text is never echoed) until a human runs `python -m aeroforge.project reseal-log`, and then `PUT …/head` repairs it. An unreadable `log.jsonl` or `log.head` (no permission) is reported as "not readable". A report listing that sees a regeneration's `.old-*` directory, or during which `reports/` changed (its mtime or ctime moved: APFS `readdir` can miss a renamed entry), is taken under the project lock, so a report being swapped is never left out. Every change and its log event are one step, write-ahead: under the project lock the event is announced in `log.head` and appended, then the change is made. If the recovery or the append fails (a full disk, a file system that refuses the write) nothing was changed and the write answers 409 `project_unwritable` (`LogWriteError`); an unreadable or damaged log refuses the write the same way (`LogIntegrityError`). Once the event is appended the change stands: a crash before `log.head` moves is rolled forward by the next recovery. Any write the file system refuses inside the project lock (no permission, read-only, full, `ENOLCK`) is a `ProjectWriteError`, answered 409 `project_unwritable` on HTTP, MCP and the CLI alike. Revision files are read through one checked reader (`O_NOFOLLOW`/`O_NONBLOCK`, regular files only, non-empty, JSON, hashing to their id); anything else is `RevisionUnreadableError`, answered 422 `project_unreadable`, and skipped (with a warning) when revisions are listed. A corrupt head (its revision file damaged) makes the project 422 `project_unreadable`; `PUT …/head` repairs it. `aeroforge list` prints an unreadable project as `unreadable: <reason>`. Writes decide on the state on disk, not on an exception: the directory `fsync` after a rename is best-effort (a warning if the directory cannot be opened), a write whose bytes are in place counts as made and is logged, and a log record that `log.head` already names is never cut. A head must also hold a model that validates (checked once per revision id). A refused create or experiment definition leaves no directory behind; a refused report swap puts the previous report back. `create_project` claims the project directory with an exclusive `mkdir` (`Project.create(..., exclusive=True)`), so of two concurrent creates of the same name exactly one owns it and the other is a `ConflictError` (409 `conflict`); a create removes only a directory it made itself, never another creator's project (RW46). Job errors (for any `OSError`, only its errno text), project listing rows and the 422 for an unreadable `project.json` (a foreign `format` included) name no path; a project whose `approvals/` or `revisions/` cannot be read is a 422 `project_unreadable`, not a 500 (RW47, RW48, RW50). A report whose `evidence.json` does not parse into a report's fields is left out of the report listing instead of failing it (RW49). Everything the server's log handlers write (uvicorn's request log and tracebacks included) and every row the `aeroforge` CLI prints has control characters and, within a field, newlines escaped (`aeroforge.textsafe`); `--json` output is JSON-escaped.
- Reports are built in a hidden `reports/.build-<id>-*` directory and swapped in whole under the project lock, so a regeneration cut short leaves the previous version and two concurrent regenerations cannot mix files (the last swap wins). A stop between moving the old version aside and moving the new one in leaves the report unlisted until it is generated again, with the old files kept in `reports/.old-<id>-*` (removed by the next generation).
- One server process per home is assumed for job bookkeeping. The store itself is safe across processes.
- No mesh route yet: it will be added when `aeroforge.geometry` provides `aeroforge.mesh-payload/1`.
