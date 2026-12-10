# Module: `aeroforge.graph` — analysis dependency graph

Status: **implemented** (unit tests pass; not yet independently verified).
Companion: `aeroforge.project` (revision store, diff, result store).

## Public API
| Entry point | Purpose |
|---|---|
| `AnalysisNode` | base class for node *types* (subclass; set class attributes, implement `run(ctx)`) |
| `NodeSpec(name, node, settings, inputs, solver, timeout_s)` | node *instance* in a graph |
| `AnalysisGraph(specs)` | validates names, settings, bindings; detects cycles; deterministic `order` |
| `Engine(graph, store, solvers=, base_seed=, max_workers=, workdir=, graph_id=, on_event=)` | planning and execution |
| `Engine.for_project(project, graph)` | persistent results in `project/results`, scratch in `project/runs` |
| `engine.status(model)` → `{name: NodeState}` | fresh / stale / failed / unavailable / blocked, with `StaleReason`s |
| `engine.impact(old, new)` | pure: which nodes a model change invalidates, and why |
| `engine.run(model, targets=, cancel=)` → `RunReport` | bring targets (and ancestors) up to date |
| `engine.result(model, name)` | stored result for exactly this model, else `None` |
| `NodeContext` | `read`, `match`, `input(role)`, `settings`, `seed`, `solver`, `check_cancelled`, `deadline`, `workdir`, `warn`, `flag_domain` |
| `SolverResolver` protocol, `ResolvedSolver`, `SolverIdentity`, `SolverUnavailableError` | adapter registry plug-in point (ARCHITECTURE §4) |
| `GraphStore` protocol, `MemoryStore`; `aeroforge.project.ResultStore` | result persistence |
| `GraphEvent` | `stale`, `cached`, `started`, `finished`, `failed`, `blocked`, `cancelled`, `unavailable` |

## Node type declaration
```python
class Polar(AnalysisNode):
    type_id = "aero.polar"            # dotted lowercase
    version = "3"                     # bump when the computation changes
    reads = ("/geometry/wings/*", "/operating_conditions/{condition}")  # {setting} placeholders
    needs = ("mass",)                 # upstream roles; NodeSpec.inputs binds role -> node name
    produces = PolarOut               # pydantic model; every numeric leaf has a unit (Q types)
    solver = "aero.vlm"               # capability, resolved by the SolverResolver (optional)
    fidelity = "low"                  # empirical | low | medium | high
    provenance = "solver_output"      # default: solver_output if solver else analytical
    executor = "thread"               # or "process" (spawned, killable)
    timeout_s = 120.0
    uses_seed = False
    settings_model = PolarSettings    # optional pydantic validation of NodeSpec.settings
```
Declarations are checked at class creation: output units present, provenance limited to
`ai_hypothesis | analytical | solver_output | experimental_data` (`validated` and
`human_approved` come from review actions, never from running code).

## Cache key
`key = sha256(canonical_json({schema: "aeroforge.graph.key/2", node_type, version,
impl: {class: module.qualname, code: sha256}, solver: {id, version} | null, settings,
reads: {pattern: {concrete pointer: value}}, needs: {role: upstream key}, seed}))`.

* **Implementation identity (policy).** `impl.class` is the node class's `module.qualname`;
  `impl.code` hashes the source of the class and of its AnalysisNode-derived bases plus the
  JSON Schemas of `produces` and `settings_model`. Any edit to a node class body (even a
  comment) therefore invalidates its results and its descendants — stale code can never
  serve cached results. Code outside the class (helper modules) is *not* hashed: changing it
  still requires bumping `version`; solver changes are covered by the solver id/version.
  Classes without retrievable source (built with `type()`) hash their qualified name and own
  simple attributes.
* **Unique type_ids.** The first class that declares a `type_id` owns it; a graph containing
  a *different* class that declares the same `type_id` is rejected with `GraphError`.
  Subclasses that inherit the `type_id` (e.g. a version bump) are allowed and keyed
  separately through `impl`.
* **Validated inputs.** Mappings passed to `run/status/compute_inputs/impact/result` are
  validated and migrated through `model_loader` (default `load_aircraft`), so a dict and the
  equivalent `Aircraft` give identical keys and nodes only see canonical SI values.
  `model_loader=None` declares mappings already canonical (generic documents, tests).

* Read patterns are expanded against the model's canonical JSON; each matched subtree is
  included verbatim, so a change anywhere inside a read subtree, or a new match (e.g. a new
  wing under `/geometry/wings/*`), changes the key. Changes elsewhere do not.
* Upstream *keys* (not outputs) enter the key, so the entire stale set is computable before
  executing anything, and a change propagates exactly to descendants.
* `seed` is included only for `uses_seed` nodes; it is derived from `(base_seed, node name)`
  by SHA-256 (u64), independent of scheduling and worker count.
* The node *name* is not in the key: identical computations share one stored result.

## Staleness and explanations
`status()` and the `stale` event explain *why* by comparing the current key document with the
one stored in the node's previous record (`results/refs/graph.<graph_id>.heads.json` remembers
the last key per node name, so explanations survive restarts): `never_run`, `model_changed`
(exact changed JSON-pointer paths, found by structurally diffing each read slice),
`upstream_changed` (roles), `node_version`, `settings` (paths), `solver`, `seed`, `other`.
`impact(old, new)` gives the same explanation between two models without touching the store.

## Execution
* Topological scheduling; up to `max_workers` nodes run concurrently on a
  `ThreadPoolExecutor`. `executor = "process"` nodes run in a dedicated spawned child process
  (managed by their pool thread) so timeouts and cancellation can kill them; a
  `ProcessPoolExecutor` cannot kill a single task.
* Outputs are validated against `produces` and must be finite; invalid outputs fail the node.
* **Failure** (exception, invalid output, timeout, unresolvable solver) is recorded as a
  `ResultRecord(status="failed")` in the failure store; all descendants are reported
  `blocked` with `blocked_by`, and never run on stale inputs. Failures are not cached: the next
  run retries.
* **Timeout** (`NodeSpec.timeout_s` or `node.timeout_s`) counts from the moment the node
  actually starts. Thread nodes are cancelled cooperatively (`ctx.check_cancelled()` raises);
  process nodes are terminated.
* **Cancellation**: set the `cancel` event passed to `run`. Scheduling stops, running nodes are
  signalled (process nodes killed), and unfinished nodes are reported `cancelled` (not stored
  as failures). `run` returns without waiting for cooperative threads to exit.
* `ctx.read`/`ctx.match` only expose declared read subtrees (`UndeclaredReadError` otherwise),
  which keeps cache keys sound.
* Each context holds **private deep copies** of its read slices and of every upstream output
  (`model_copy(deep=True)`), and the input hash is computed before the node starts, so a node
  that mutates what it was given cannot alter the cache-key document, the stored record, or
  what sibling consumers see. Process nodes get copies by pickling.
* `ctx.workdir` is a per-execution scratch directory under the engine `workdir` (`runs/` for
  projects), created on first use and deleted after success; kept after failure for debugging.

## Result records
`ResultRecord`: key, node name/type/version, status, outputs (SI JSON), units per output
pointer, provenance class, fidelity, solver identity, input hash (sha256 of the read slices),
full key document (`inputs`, for reproducibility), seed, start time, wall time, warnings,
validity-domain flags (`ctx.flag_domain`), error info.

## Accuracy (D-015)
A node reports error bars per output with `ctx.report_accuracy(output, *, numerical_error=,
numerical_error_method=, model_uncertainty=, model_uncertainty_source=, validity=,
validity_basis=)`. Its arguments:
- `output` is a pointer such as `"/cl"` and must be a key of the record's units map. The engine rejects unknown keys.
- Both error values are absolute half-widths in the output's SI unit and must be ≥ 0 and finite.
- `None` means unquantified, which is never treated as 0.
- A numerical error needs a method, and a model uncertainty needs a source.
- `validity` is `validated` or `unvalidated` (default `unvalidated`). `validated` needs a `validity_basis`.

The values are stored as `ResultRecord.accuracy: {pointer: Accuracy}`. They are not part of
the cache key: they are a property of the computation, not an input. `aeroforge.service`
derives the user-facing fields from them: total uncertainty (the linear sum), uncertainty
status, and the domain-flag override to `unvalidated`. See
[service.md](service.md#numbers-shown-to-users).

## Invariants (tested)
1. Same model + graph + node code + solver versions ⇒ same keys ⇒ zero executions on re-run, also across
   engine restarts (persistent store).
2. Changing a value re-executes exactly the nodes whose read slices contain it and their
   descendants (execution counts asserted); reverting the model hits the cache.
3. `result()` never returns a value computed for different inputs.
4. A failed, timed-out or unavailable node blocks all descendants.
5. Topological order and seeds are deterministic and independent of `max_workers`.
6. Independent nodes really run concurrently (barrier test).
7. Distinct node implementations never share cached results; nodes cannot corrupt their
   recorded inputs or other nodes' upstream values (verify_* suites).

## Limits
* Thread nodes that ignore `check_cancelled()` keep their pool thread until they return; the
  run still completes (they are marked failed/cancelled), but the interpreter waits for them
  at exit. Long or untrusted work belongs in `executor = "process"` or a subprocess adapter.
* Process nodes pay spawn start-up (hundreds of ms); node classes, settings, upstream outputs
  and solver adapters must be picklable/importable.
* Two engines may execute the same stale node concurrently (no cross-engine work claiming);
  results are identical by construction and the store is write-once, so this only costs time.
  The heads ref (used only for explanations) is merged under the store lock
  (`update_ref`: thread lock + advisory `flock` on `results/.lock`).
* Process-level safety of the filesystem store relies on atomic renames and advisory `flock`
  (POSIX, local filesystems).
* Resource limits (memory/CPU) for subprocess solvers are the adapter's responsibility; the
  engine provides `ctx.deadline` and cancellation.

## Companion: project store trust and integrity (`aeroforge.project`)
* **Approval boundary.** `Project.approve(rev, capability)` requires a
  `HumanApprovalCapability` (`aeroforge.project.authority`). It cannot be constructed directly,
  pickled to another process, or minted after `enter_agent_context()`. The HTTP API/CLI mints
  it from the authenticated local user session (identity is never a request parameter); the
  MCP server calls `enter_agent_context()` at start-up, so AI tools can never obtain one.
  Records store `approved_by`, `approver_kind`, `session`; the approval event (with the
  record's SHA-256) is part of the hash-chained log. This is a capability discipline enforced
  by process separation, not cryptography: hostile code inside a human-facing process is out
  of scope.
* **Tamper-evident log.** Each `log.jsonl` line carries `prev` = SHA-256 of the previous line;
  `log.head` holds the hash of the last line. `verify_log()` (run by `events()`) detects
  edited, removed, inserted or reordered events; a crash between appending and updating
  `log.head` is also reported.
* **Stray files** in `revisions/` (backups, sync-conflict copies) are skipped by `revisions()`
  and listed by `stray_revision_files()`.
