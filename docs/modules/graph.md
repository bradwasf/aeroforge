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
`key = sha256(canonical_json({schema: "aeroforge.graph.key/3", node_type, version,
impl: {class: module.qualname, code: sha256 | null[, uncacheable, nonce]},
solver: {id, version} | null, settings, reads: {pattern: {concrete pointer: value}},
needs: {role: upstream key}, seed}))`.

* **Implementation identity (policy, key schema /3).** `impl` is recomputed by
  `implementation_identity(cls)` every time keys are computed, from the code that will
  actually run, not frozen at class creation. `impl.code` hashes:
  * every attribute resolved across the MRO up to `AnalysisNode` (mixins that do not derive
    from `AnalysisNode` included). Methods, static/class methods, properties and nested
    classes are hashed by a canonical digest of their code objects: bytecode, constants
    (nested code objects recursively), referenced names, variable names, argument counts,
    flags and exception table — not file names or line numbers — plus default values,
    keyword defaults and closure-cell values;
  * framework attributes (`type_id`, `version`, `reads`, `needs`, `solver`, …), immutable
    class-level data, and the JSON Schemas of `produces` and `settings_model`;
  * the source of every module that defines a class in that MRO, **as loaded**. The digest
    is taken when the module is (re)loaded (in practice at node-class creation) and cached
    for that module object, so it covers module-level constants and same-module helpers
    (`\r\n` is normalised, so checkouts on different platforms agree).

  Closure and default values are canonicalised as tagged JSON (plain data, including the
  *current* value of mutable containers), functions by their code digest (recursively),
  classes by qualified name (pydantic models also by schema; local classes by their own
  identity), modules by name. **Uncacheable nodes:** if any such value cannot be
  canonicalised (a lock, an arbitrary object), `impl.code` is `null`, `impl.uncacheable`
  says why, and a one-off random `impl.nonce` makes the key unique. The node then always
  runs, is never served from the cache, its `ResultRecord.uncacheable` carries the reason,
  and `status()` reports `StaleReason(kind="uncacheable")`. Because its key is unique, its
  descendants re-run too.

  Consequences: factory-made classes with different closure values, `type()`-built classes
  that differ only in `run`, and a `run` replaced after class creation (monkeypatching) all
  get different keys (`StaleReason(kind="implementation")`). Bytecode is specific to the
  Python minor version, so a Python upgrade re-runs nodes (deliberately: results are never
  reused across bytecode versions). A spawned process node re-imports its class from disk.
  If that code's identity differs from the key's (the source was edited after the engine
  imported it), the child refuses to run and the node fails.

  **Still not covered — bump `version`:** code in *other* modules reached through attribute
  access (`helpers.f()`; a function imported by name *into a closure* is hashed, a module
  global is covered only through its own module's source), mutable class-level state (lists,
  dicts and arbitrary objects in the class body are treated as runtime state and recorded by
  type only; their *definition* is still covered by the module digest), and solver
  internals (covered by the solver id/version). The digest of the node's own module was
  chosen over hashing referenced globals: it is cheap (one read per module load),
  deterministic, and conservative. Editing any line of a module, even an unrelated node,
  re-runs every node defined there.

  Why the schema went from `/2` to `/3`: `/2` hashed class source once at class creation
  and let the three cases above share keys (re-check finding C1), so no `/2` result may be
  reused.
* **Unique type_ids.** The first class that declares a `type_id` owns it; a graph containing
  a *different* class that declares the same `type_id` is rejected with `GraphError`.
  Subclasses that inherit the `type_id` (e.g. a version bump) are allowed and keyed
  separately through `impl`.
* **Validated inputs.** Mappings passed to `run/status/compute_inputs/impact/result` are
  validated and migrated through `model_loader` (default `load_aircraft`), so a dict and the
  equivalent `Aircraft` give identical keys and nodes only see canonical SI values.
  `model_loader=None` declares mappings already canonical (generic documents, tests).
  Pydantic model instances are dumped and **re-validated through their own class**, so an
  unvalidated instance (`Aircraft.model_construct(...)`) cannot inject raw values such as
  `"80 kg"`: they are converted, or rejected with a validation error.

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
`upstream_changed` (roles), `node_version`, `implementation` (same type and version, different
code), `uncacheable` (always runs), `settings` (paths), `solver`, `seed`, `other`.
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
validity-domain flags (`ctx.flag_domain`), error info, and `uncacheable` (reason, or null).

## Invariants (tested)
1. Same model + graph + node code + solver versions ⇒ same keys ⇒ zero executions on re-run, also across
   engine restarts (persistent store).
2. Changing a value re-executes exactly the nodes whose read slices contain it and their
   descendants (execution counts asserted); reverting the model hits the cache.
3. `result()` never returns a value computed for different inputs.
4. A failed, timed-out or unavailable node blocks all descendants.
5. Topological order and seeds are deterministic and independent of `max_workers`.
6. Independent nodes really run concurrently (barrier test).
7. Distinct node implementations never share cached results (within the identity rules of
   key schema /3; uncacheable nodes never share a key at all); nodes cannot corrupt their
   recorded inputs or other nodes' upstream values (verify_* suites, `test_graph_key3.py`).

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
Threat model: DECISIONS **D-019**.

* **Approval boundary.** `Project.approve(rev, capability)` requires a
  `HumanApprovalCapability` (`aeroforge.project.authority`). It cannot be constructed directly,
  pickled to another process, or minted in agent context. The HTTP API/CLI mints it from the
  authenticated local user session (identity is never a request parameter). The MCP server
  calls `enter_agent_context()` at start-up; agent context is latched for the life of the
  process (clearing the environment variable or reloading the module does not leave it, and
  no API leaves it). Refused attempts are logged as `approval_refused`.
* **Approvals are bound to the log.** `approve()` first appends a `revision_approved` event
  that carries the full record and its SHA-256 (write-ahead), then writes the readable copy
  `approvals/<rev>.json`. `approval()`/`status()` accept an approval only with a matching
  entry in the verified log. A hand-written, copied or edited approval file raises
  `ApprovalIntegrityError` (a `RuntimeError`) and the revision is never reported as approved.
  A crash after the log entry leaves the revision approved (the log is authoritative), and
  the next `approve()` restores the copy. A human re-approving replaces an unconfirmed file
  (`replaced_unverified_record` in the event). `log_event()` refuses the store's own event
  names, so the API cannot forge approval entries. Entries written before D-019 (hash only)
  still verify against their file.
* **In and out of scope (D-019).** Approval integrity holds against any actor using
  AeroForge's APIs, MCP tools or project files through normal operations. It does **not**
  hold against code executing under the same OS account: such code can mint a capability,
  reset the agent-context latch (`object.__setattr__` on the private state, which cannot be
  prevented or reliably recorded from inside the process), recompute the unkeyed log chain
  and write a matching entry, or rewrite any file.
* **Tamper-evident, crash-consistent log.** Each `log.jsonl` line carries `prev` = SHA-256
  of the previous line; `log.head` holds the hash of the last line. Every write appends and
  fsyncs the event before advancing `log.head`, and before writing the effect it describes,
  so a crash can leave an event without its effect, never the reverse. On open, read and
  write, recovery runs under the project lock. A complete last line that chains from
  `log.head` rolls the head forward; an unterminated, unparsable last line is truncated,
  only after that check. Both are recorded as `log_recovered` events. Everything else is
  damage: `verify_log()`, `events()` and `status()` raise `LogIntegrityError`, and **every
  write fails closed** with a hint naming the recovery commands. Readers without write access
  (no project lock) verify read-only and tolerate the two crash states without repairing.
* **Recovery commands.** `python -m aeroforge.project verify-log <project>`, `recover-log`
  (explicit crash recovery) and `reseal-log --yes [--note]`. Resealing is human-only and
  refused in agent context. It archives the log as `log.jsonl.broken-<UTC>` and keeps the
  trustworthy prefix: up to the line `log.head` names, minus the line before a chain break,
  or minus an unanchored last line. It then appends a `log_resealed` event that records the
  archive and adopts revision files that lack events. Approvals whose entries were dropped
  are rejected until a human re-approves them.
* **Truncation (m3).** Every revision file must have a `revision_created` event (or be
  adopted by a reseal), so truncating the log, even with a consistent `log.head` rewrite,
  or deleting both files is detected as long as it removes a revision's event. Still
  undetected: dropping trailing events that are not `revision_created` (e.g. the last
  `head_moved`, or a `revision_approved`, which only makes the approval invalid, the safe
  direction) together with a `log.head` rewrite, and deleting the log of a project that
  has no revisions. The hashes are unkeyed and not anchored outside the project, so
  anyone who can run code as the owner can rebuild a consistent chain. That case is out of
  scope (D-019).
* **Durability.** `append_line` fsyncs the file (and the directory entry when it creates
  the file), truncation fsyncs, and `atomic_write` fsyncs the temporary file and the
  directory (POSIX). `os.fsync` maps to `_commit` on Windows; Windows has no directory fsync.
  Cross-process locking uses `fcntl.flock` (POSIX) or `msvcrt.locking` (Windows; not
  exercised by the test suite).
* **Stray files** in `revisions/` (backups, sync-conflict copies) are skipped by `revisions()`
  and listed by `stray_revision_files()`.

## Deployment: separating AI agents from approval power (D-019)
Library checks cannot stop code that runs as the project owner. For real separation, use the
OS:

1. Run the AI agent's own tools (its shell, file editing, code execution) under a dedicated
   OS user, e.g. `aeroforge-agent`. That user gets **read** access to the project directory
   (or none) and **no write access** to `approvals/`, `log.jsonl`, `log.head`, `.lock`,
   `project.json` and `revisions/`.
2. Agents change projects only through the AeroForge MCP server. It runs as the project
   owner, calls `enter_agent_context()` at start-up, and exposes no tool that runs arbitrary
   code or takes an actor identity.
3. Humans approve through the HTTP UI or CLI, running as the project owner outside agent
   context.

Example (POSIX; run by the owner, adapt to your system — AeroForge installs nothing
system-level): `chmod -R go-w <project>` and, if the agent user must read the project,
`chgrp -R <group> <project> && chmod -R g+rX <project>` with `aeroforge-agent` in that
group only. On Windows, `icacls <project> /grant aeroforge-agent:(OI)(CI)RX` and no
`W`/`M` rights. A read-only agent user can still run `verify-log`: without the project lock
it verifies read-only and repairs nothing.
