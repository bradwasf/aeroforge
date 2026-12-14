# Execution layer (T19; see `ARCHITECTURE.md` §8)

Portable locks and process limits, per-node resource limits, checkpointing, and the remote
worker. The audit this work started from is in `docs/execution/t19-audit.md`, and the checks
with their measured results are in `validation/reports/execution.md`.

| Part | Module | Status |
|---|---|---|
| Portable file locks | `aeroforge.portable.locks` | implemented; **Windows branch tested on Windows x64 and arm64** (run [49197995476](https://github.com/bradwasf/aeroforge/actions/runs/49197995476): `test_msvcrt_lock_excludes_another_process_and_is_released`, `test_msvcrt_blocking_lock_waits_past_lk_lock_give_up`, `test_a_dead_holder_releases_the_lock`; also dispatch-tested on POSIX with a stand-in) |
| Portable process limits | `aeroforge.portable.limits`, `aeroforge.solvers.execution` | implemented; **Windows Job Object paths tested on Windows x64 and arm64** (run [49197995476](https://github.com/bradwasf/aeroforge/actions/runs/49197995476): kill-on-close, job accounting, every limit field `WinJob` sets, `open_tree_job`, the solver runner and the engine's node jobs; `docs/platforms.md`, "Windows test status"). Untested on Windows: the end of node processes when the service itself is killed |
| Per-node CPU/memory limits | `aeroforge.graph` (`NodeLimits`), service settings | implemented |
| Run memory budget (per-node cap) | `aeroforge.graph` (`Engine(memory_budget_bytes=…)`), service settings | implemented |
| Checkpointing | `aeroforge.graph.checkpoint` | implemented (framework; adoption by analysis nodes is a follow-up) |
| Remote worker | `aeroforge.worker` | **experimental** (`docs/execution/worker.md`) |

No numerical method is implemented here, so there are no equations or sources. The claims
below are about process control and exact data handling, and each one is tested.

## Portable locks (`aeroforge.portable.locks`)

`try_lock(fd)`, `lock(fd)` and `unlock(fd)` take an exclusive inter-process lock: `fcntl.flock`
on POSIX, and `msvcrt.locking` on **byte 0** on Windows. On Windows the descriptor is moved to
offset 0 first, and `LK_LOCK` is retried past its built-in ~10 s give-up, so `lock` waits
like `flock` does. "Held by someone else" (`try_lock` returns `False`) is distinguished from
"locks unsupported" (`OSError`) in the same way at every call site. Call sites:

* the project lock `ProjectLock` (`project/fsutil.py`);
* the service home lock (`service/home_lock.py`);
* the component store lock (`components/store.py`).

A test (`test_no_direct_flock_or_msvcrt_calls_outside_the_portable_module`) fails if any
other module calls `flock`, `msvcrt.locking` or `setrlimit` directly.

## Portable process limits (`aeroforge.portable.limits`)

`plan_limits(platform, ...)` picks a mechanism for each limit:

| Limit | Linux | macOS | Windows |
|---|---|---|---|
| CPU time | `RLIMIT_CPU` | `RLIMIT_CPU`, which counts **user time only** (measured: a loop spending 0.90 s user + 3.1 s system time survived a 2 s limit) | Job Object `PerProcessUserTimeLimit` (user time only) |
| address space | `RLIMIT_AS` | refused by the kernel; reported in `limit_notes` | Job Object `ProcessMemoryLimit` (committed memory, not address space) |
| resident set | psutil process-tree sampling | psutil process-tree sampling | psutil process-tree sampling (working sets) |

`TreeMonitor` sums the resident set and the CPU time of a process and all its descendants.
That includes descendants that left the process group (`setsid`), which the old
`ps -o rss= -p <child>` watchdog could not see.

**The CPU time is a lower bound** (user + system), and it never decreases. It is the larger of
two lower bounds:

* *Sampled.* The CPU time of each live process, plus, for each process that has disappeared,
  its CPU time at its last sample. Processes are tracked by PID and creation time, so a
  recycled PID counts as a new process. A process loses at most what it used after its last
  sample, which is one sampling period. A process that starts and exits between two samples
  is not counted by this bound.
* *Reaped* (`RUSAGE_CHILDREN` accounting). Each live process's own time plus the exact time
  of its reaped descendants. psutil reports this for other processes only on Linux; on macOS
  and Windows it reports 0. The engine's node process therefore reports its own
  `getrusage(RUSAGE_CHILDREN)` over its result pipe (POSIX), which covers every subprocess it
  started and waited for, short ones included.

On Windows every node process runs in a kill-on-close Job Object (`open_tree_job`; see
"Node processes and the service's lifetime" below). For a node with limits,
`TreeMonitor(job=...)` adds a third lower bound: the job's
`TotalUserTime + TotalKernelTime`, which counts every process ever in the job, including one that
started and exited between two samples (issue #90). The job's `PerJobUserTimeLimit`, set when
`start` arrives to the limit + 1 s, is the Windows backstop. It ends the job with exit status
`STATUS_QUOTA_EXCEEDED` (0xC0000044, observed) or `ERROR_NOT_ENOUGH_QUOTA` (1816, documented),
reported as `Job Object PerJobUserTimeLimit`. **Tested on Windows x64 and arm64** (run [49197995476](https://github.com/bradwasf/aeroforge/actions/runs/49197995476):
`test_short_lived_descendants_count_towards_a_node_cpu_limit`, 30 children of 0.1 s sampled every
0.5 s under a 1.0 s limit; `test_job_cpu_backstop_when_sampling_is_too_slow`); see
`docs/platforms.md` for where this differs from POSIX. Before this was fixed, psutil's zero children
fields on macOS meant that 15 sequential 0.3 s subprocesses ran to completion under a 1.0 s
limit, using 5.1 s of CPU. They are now stopped at 1.00–1.05 s
(`test_cpu_of_sequential_subprocesses_that_exited_counts`).

`TreeMonitor.kill()` kills descendants first, then the root. It holds a psutil `Process` for
the root from the start, so after the root has exited and been reaped it walks no tree at
the root's old PID, which may belong to an unrelated process by then. It still kills the
descendants it has already seen. psutil re-checks each process's creation time before
signalling it, so a recycled PID is never hit. `kill_tree(pid)` resolves `pid` afresh, so it
is only for a PID the caller has not reaped. Without psutil, the resident-set watchdog falls
back to sampling the direct child (`ps`/`tasklist`) and says so.

Sampling is periodic. A process can overshoot a resident-set limit between two samples, and
the reported peak is the largest *sampled* value.

**psutil is a runtime dependency** (BSD-3-Clause). It was a dev dependency of the benchmark
harness.

## Per-node limits (`NodeLimits`)

`NodeSpec(limits=NodeLimits(cpu_seconds=..., memory_bytes=...))`, with
`Engine(default_limits=...)` filling the fields a node leaves unset. In the service, the
defaults come from the execution settings (`node_cpu_seconds`, `node_memory_bytes`), and a
node's own `limits` come from `graph.json`.

**A node's own limit can only tighten the default.** The effective value of each field is
`min(default, node)` (`NodeLimits.within`). A larger node value is lowered to the default,
and the record says so. The execution settings can be changed only by a human session.
`graph.json` can also be written by an AI agent (`set_graph`), so an agent can never loosen a
limit. A human keeps a larger graph limit by starting the run with `override_budget`, which
needs a human session (`require_human`). The service passes that on as
`Engine(allow_limits_above_default=True)`. The memory budget's per-node cap (below) is not
lifted by it. A graph `memory_bytes` has the same 64 MiB floor as the setting. Limit values are strict:
`memory_bytes` must be a JSON integer (`1000000000`, not `1e9` or `"1000000000"`), and `timeout_s`
and `cpu_seconds` a JSON number, never a bool or a string.

**Wall-clock timeouts follow the same rule** (issue #90). `Engine(default_timeout_s=...)` is
a ceiling for every node's timeout: a node without its own (`NodeSpec.effective_timeout()`:
the spec's `timeout_s`, else the node type's) gets it, and a node's own timeout may only
tighten it (`NodeSpec.timeout_within`), unless `allow_limits_above_default`. The service
passes the human-only setting `node_timeout_s` (default 3600 s: four times the longest
timeout a built-in node declares, 900 s for `aero.avl_database`). A lowered timeout is noted
on the record. `NodeSpec.timeout_s`, the graph's `timeout_s` and
the setting must be finite and > 0.

* A node with any limit **runs in its own spawned process**, whatever its `executor`. That
  is what makes it killable and its memory attributable. It has the same key and the same
  outputs as a run without limits (tested). The record notes the isolation.
* **CPU time** is the user + system time of the node's process tree after the node process
  started. The interpreter start-up and imports are excluded: when the engine's wrapper in
  the node process sends `start` (before any node code runs), the engine samples the tree
  itself with psutil and subtracts that baseline. It never uses the CPU time the node
  process reports, which code that runs before the wrapper (the node's module, imported
  while the payload is unpickled) could forge (issue #90). The CPU the node uses between
  the message and the sample (about one 20 ms pipe poll) is not counted. Only the reported
  `RUSAGE_CHILDREN` at start is used, as an offset so start-up children are not counted,
  and it can only decrease. In the child, `RLIMIT_CPU`, set to its own CPU time at start +
  limit + 1 s, is an OS backstop for when sampling lags (POSIX; see the macOS note above).
* **A node that never sends `start`** (issue #101): code that runs before the wrapper (its
  module, imported while the payload is unpickled) may never return, so the wrapper never
  sends `start`. Such a node used to have no CPU baseline and so no CPU limit, only its
  wall-clock timeout and the memory limit. The engine now samples the tree once right after
  the spawn; if no `start` arrives within `Engine(start_grace_s=...)` (10 s of wall time;
  a limited test node sends it about 0.2 s after the spawn), that spawn sample becomes the
  baseline. Every CPU second since the spawn then counts, start-up included (the limit
  over-counts there, never under), and the node is killed at the first sample over its
  limit; a later `start` does not move the baseline. The record notes it. The CPU used
  during the grace is counted; only its check waits for the grace. A node whose `start` does
  arrive within the grace is counted from that `start`: CPU it used before it (at most about
  the grace × the node's parallelism, e.g. a module that burns several cores while it is
  imported) is not counted (PR #109 review). `RLIMIT_CPU` is set by
  the wrapper, so such a node has no OS backstop (tested:
  `test_a_node_that_never_sends_start_is_held_to_its_cpu_limit`).
* **Memory** is the resident set of the node's process tree, its interpreter included
  (≈ 50–150 MB with NumPy loaded).
* When a limit is exceeded, the whole tree is killed. That includes solver subprocesses in
  their own sessions, which cancellation now also reaches. The node fails with
  **`ResourceLimitExceeded`**, whose message names the limit, the measured value and the
  mechanism. The `failed` event carries `limit: {kind, limit, measured, unit, mechanism}`.
  No result is stored, nothing is truncated, and nothing is retried at lower fidelity.
* Limits are **not part of the cache key**: they decide whether a result exists, never its
  value.

### Run memory budget

AeroForge makes no pre-run estimate. The execution setting `memory_budget_bytes` is enforced
while the run executes: the engine caps every local node's memory limit at
`memory_budget_bytes // max_workers`, and at most `max_workers` nodes run at once, so the
nodes that run together stay within the budget. The cap is the smaller of the share and the
node's own limit; a node capped by it gets a record note naming the budget, `max_workers` and
its own limit. Every node then runs in its own process, and one over its cap fails with
`ResourceLimitExceeded` like any other memory limit. A human `override_budget` does not lift
the cap. A budget that leaves less than an interpreter's resident set (above) per worker kills
every node: raise the budget or lower `max_workers`. Remote nodes are not capped (the remote
worker does not apply resource limits). Nothing is ever changed to make a run fit.

Because every node then runs in its own process, its inputs and outputs must be picklable, as
for any node with a limit. AeroForge's own outputs are, including the `Estimate_<unit>` classes
that `aeroforge.analyses.accuracy.estimate_type` builds at run time (they pickle through
`__reduce__`), and a template graph gives the same results under the same keys as the
in-thread run (`tests/test_execution_process_isolation.py`). A node class defined inside a
function cannot be pickled: under a budget or a limit it fails cleanly with `AttributeError`.

## Checkpointing (`aeroforge.graph.checkpoint`)

A cacheable node gets `ctx.checkpoint`. An uncacheable node gets `None`: its key is unique to
one computation, so a checkpoint could never be resumed.

* `save(state)` writes `refs/ckpt.<cache key>.json` in the result store atomically (temporary
  file, fsync, rename). The write always happens in the engine's process: a `process` node
  sends the state over its result pipe, so it survives the node process being killed.
* The next run of the **same key** loads and verifies the checkpoint (schema, key, SHA-256 of
  its state) and resumes. The same key means the same node type, version, implementation
  digest, solver, settings, inputs, upstream keys and seed. A checkpoint that does not verify
  is ignored with a warning, and the node starts over. The checkpoint is deleted once the
  result is stored. It is kept after a failure, cancellation, timeout or kill.
* **Exact encoding**: every float is stored as its IEEE 754 bit pattern, and NumPy arrays and
  scalars as raw little-endian bytes with dtype and shape. A dict is stored as a list of
  `[key, value]` pairs, not as a JSON object. The result store writes objects with sorted
  keys, so a resumed dict would otherwise iterate in a different order, and an
  order-dependent sum could change under the same cache key. A checkpoint in the earlier
  `aeroforge.checkpoint/1` encoding is ignored with a warning. NaN payloads, signed zeros and
  subnormals therefore survive (`float.hex` would lose NaN payloads; a property test found
  that). `unpack` accepts only what `pack` writes (issue #90): a JSON int within ±2^53
  (`$i` holds the canonical decimal of one outside), `$f` as 16 lowercase hex digits, `$t`
  and `$d` as lists, `$a`/`$s` with a numeric or bool dtype in pack's little-endian
  spelling, exactly their keys, a byte count that matches the shape and canonical base64.
  `{"$t": "abc"}`, `{"$i": " 12_3 "}`, `{"$i": 1.5}` and `<U1` or `|V8` arrays are refused
  (the checkpoint is then ignored with a warning). A property test checks that
  `unpack(pack(x))` is `x` bit for bit, through JSON text.
* `fold(n, step, init, every=k)` and `map(n, fn, every=k)` run items in index order and save
  every `k` items. A resumed run is **bit-identical** to an uninterrupted one when each item
  depends only on its index and the node's inputs. For example, a Monte Carlo sample drawn
  from `numpy.random.default_rng([ctx.seed, i])` meets that condition. Tested after an
  in-process crash, after `kill -9` of the engine process, and after `kill -9` of a node
  process (`tests/test_checkpoint.py`).

**Not covered yet**: the 6-DOF simulation (`aeroforge.dynamics.simulate`, Rust) runs a whole
scenario in one call, so it cannot checkpoint mid-run. Resuming it bit-identically needs a
start time and a state to resume from in the Rust scenario API, and, for dopri5, the step-size
controller state. It is listed as a follow-up. Experiments (`service/experiments.py`) already
resume at case granularity, because each finished case's results are in the content-addressed
store.

## Node processes and the service's lifetime (issue #120)

No process the service starts to run a node's work outlives it. That covers process nodes,
solver subprocesses and remote-worker subprocesses. It does not cover the processes listed
under "Gaps".

* **Any graceful stop** (the parent's pipe closed or the parent gone, `--exit-with-parent-pipe`;
  SIGTERM; SIGINT): the shutdown cancels every running job (`JobManager.cancel_all`, DV-20).
  The engine then kills each process node's whole tree on the same path as a single run's
  cancellation (`TreeMonitor.kill` / `kill_tree`, solver sessions included). This happens
  within one 20 ms pipe poll, well inside `SHUTDOWN_GRACE_S`. Tested for the closed pipe and
  for SIGTERM (`tests/test_shutdown_node_workers.py`).
* **The service killed** (SIGKILL, a crash, or the reaper ending a service that a node holding
  the GIL keeps alive, DV-28). The supervised service's reaper (POSIX,
  `aeroforge.server.parent_watch.start_reaper`) handles this case.
  * *Reports.* The service tells the reaper when each such process starts and ends
    (`aeroforge.portable.limits.process_started` / `process_ended`), as lines on the reaper's
    stdin pipe. The writes never block.
  * *Taking a report.* The reaper takes a start report only if the process's parent is the
    service and the service is alive. It records the process's start time with it. It reads
    every pending report at once, and one process-table snapshot (`ps -A`, or `/proc` on
    Linux) serves them all, so a burst of starts does not build a backlog.
  * *Proof the service is alive.* The snapshot comes first. The reaper then checks that it is
    still the service's child. Re-parenting is permanent, so that proves the service was
    alive during the snapshot.
  * *Late reports.* Reports still unread when the service died are dropped, never acted on.
    So a PID that was reused by an unrelated process is never signalled (review B1 of PR
    #122).
  * *Reaping.* When the pipe reaches end-of-file (the service is gone), the reaper takes each
    reported process whose start time still matches. It stops it (SIGSTOP), stops its
    descendants by parent PID until none is new, then kills them all (SIGKILL).
  * *Tested* for:
    * a process node with a grandchild in its own session;
    * a solver subprocess of a thread node;
    * a GIL-stuck service;
    * a child reported behind a burst;
    * three reports for a process the service did not start: one read while the service
      lives, one still unread when it dies, and one whose end report was lost. None of the
      three is signalled.
* **Windows** (Job Object process control; the job parts are **tested on Windows x64 and arm64**, the service being killed is **untested on Windows**, see below): every node process, with limits or
  without, is in a kill-on-close Job Object. The engine closes it when the node ends,
  cancelled ones included, and the system closes it when the service ends, however it ends.
  If the job cannot be made or the process cannot be assigned, *every* process node records
  a note, not only one with limits: "...: the node's process tree is not ended by the system
  if the service is killed". Solver subprocesses are in their own kill-on-close jobs
  (`run_subprocess`). Windows has no reaper. Tested on Windows x64 and arm64 (run [49197995476](https://github.com/bradwasf/aeroforge/actions/runs/49197995476)):
  closing a job ends the whole tree (`test_kill_on_close_ends_the_whole_tree`), a limited node
  is cancelled promptly (`test_cancel_kills_a_limited_node_promptly`), and the solver runner's
  job ends a grandchild on timeout and after a normal exit
  (`test_runner_timeout_kills_the_grandchild`, `test_no_orphan_left_after_normal_exit`). The
  engine's open-and-close of each node's job and its notes are tested with a stand-in job
  (`tests/test_windows_portability.py`). Untested on Windows: that the system ends these trees
  when the service itself is killed (`TerminateProcess`); no test kills the service with
  nodes running.

Gaps:

* The reaper exists only in supervised mode (`--exit-with-parent-pipe`, the desktop app). A
  service started from a terminal and then killed with SIGKILL leaves its node processes
  running until they finish.
* Some processes are not covered:
  * one started in the moment between its spawn and its report;
  * one whose start report was still unread when the service died (dropped by design, see
    above);
  * one whose start report did not fit in the pipe (reports never block a node);
  * a descendant re-parented away from the tree before the reaper walks it (a double fork).
* A lost end report leaves an entry for a process that has ended. It is harmless unless the
  PID is reused by another process within the same start-time tick (one second with macOS
  `ps`, 10 ms on Linux), which needs a full PID wrap in that tick: the PR #122 re-check took
  about three minutes of deliberate forking to get a PID back on macOS. One case
  remains: the start report is read late, after the PID went to another, unreported child of
  the service (such as `multiprocessing`'s resource tracker). The reaper then kills that
  child once the service is gone. It is a process the service itself started.
* Processes the service starts for other purposes (the assistant's agent CLIs) are not
  reported. Their own shutdown handler ends them on a graceful stop only.

## Remote worker

See `docs/execution/worker.md`. Status: experimental.

## Known limitations

* Windows: the Job Object and `msvcrt` paths are tested on Windows x64 and arm64 (run [49197995476](https://github.com/bradwasf/aeroforge/actions/runs/49197995476);
  `docs/platforms.md`, "Windows test status"); the end of node processes when the service is
  killed is not. A process a node starts in the few milliseconds before its process is
  assigned to the job is outside the job (a documented gap, not tested).
* The engine's per-node limits sample every `Engine.limit_poll_s` (0.05 s by default), so the
  overshoot is bounded by what the node does in that time. The sampling is timed, not gated
  on a quiet result pipe: a node flooding the pipe with forged `start` and `reaped_cpu`
  messages is still sampled once per period and killed within a few periods of its limit
  (`test_limit_poll_s_paces_sampling_while_the_node_forges_messages`, issue #90).
* CPU time is a lower bound (see above). A process sampled at least once loses at most one
  sampling period. A descendant that starts and exits between two samples counts only
  through `RUSAGE_CHILDREN`, and only when the process that reaped it is live and reports
  it. That is the node process itself on POSIX, and any process on Linux. On Windows the
  node's Job Object counts it (tested on Windows x64 and arm64,
  `test_short_lived_descendants_count_towards_a_node_cpu_limit`).
* A descendant re-parented before the first sample is not killed by `TreeMonitor.kill` (POSIX:
  solver subprocesses stay children of the node process while it lives).
* The limits contain runaway nodes, not hostile ones. Node code runs as the user with no
  sandbox: it can double-fork a process out of the tree (re-parented before a sample, so
  neither counted nor killed) or raise its own soft RLIMIT_CPU. The parent does refuse to let
  it hide CPU time through the baseline: the engine measures the baseline itself when the
  first `start` message arrives (a forged earlier one only makes it count more), later
  `start` messages never move it, and the reported reaped-children offset can only
  decrease. The reaped-children count itself is reported by the node process, so node code
  could still under-report it on macOS, where psutil cannot read it.
