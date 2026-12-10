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
`key = sha256(canonical_json({schema: "aeroforge.graph.key/1", node_type, version,
solver: {id, version} | null, settings, reads: {pattern: {concrete pointer: value}},
needs: {role: upstream key}, seed}))`.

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
* `ctx.workdir` is a per-execution scratch directory under the engine `workdir` (`runs/` for
  projects), created on first use and deleted after success; kept after failure for debugging.

## Result records
`ResultRecord`: key, node name/type/version, status, outputs (SI JSON), units per output
pointer, provenance class, fidelity, solver identity, input hash (sha256 of the read slices),
full key document (`inputs`, for reproducibility), seed, start time, wall time, warnings,
validity-domain flags (`ctx.flag_domain`), error info.

## Invariants (tested)
1. Same model + graph + solver versions ⇒ same keys ⇒ zero executions on re-run, also across
   engine restarts (persistent store).
2. Changing a value re-executes exactly the nodes whose read slices contain it and their
   descendants (execution counts asserted); reverting the model hits the cache.
3. `result()` never returns a value computed for different inputs.
4. A failed, timed-out or unavailable node blocks all descendants.
5. Topological order and seeds are deterministic and independent of `max_workers`.
6. Independent nodes really run concurrently (barrier test).

## Limits
* Thread nodes that ignore `check_cancelled()` keep their pool thread until they return; the
  run still completes (they are marked failed/cancelled), but the interpreter waits for them
  at exit. Long or untrusted work belongs in `executor = "process"` or a subprocess adapter.
* Process nodes pay spawn start-up (hundreds of ms); node classes, settings, upstream outputs
  and solver adapters must be picklable/importable.
* Two engines may execute the same stale node concurrently (no cross-engine work claiming);
  results are identical by construction and the store is write-once, so this only costs time.
  The heads ref is last-writer-wins and affects only explanations.
* Process-level safety of the filesystem store relies on atomic renames and advisory `flock`
  (POSIX, local filesystems).
* Resource limits (memory/CPU) for subprocess solvers are the adapter's responsibility; the
  engine provides `ctx.deadline` and cancellation.
