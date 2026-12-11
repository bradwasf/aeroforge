# Execution layer (T19: D-018, ARCHITECTURE §8)

Portable locks and process limits, per-node resource limits, checkpointing, and the remote
worker. The audit this work started from is in `docs/execution/t19-audit.md`, and the checks
with their measured results are in `validation/reports/execution.md`.

| Part | Module | Status |
|---|---|---|
| Portable file locks | `aeroforge.portable.locks` | implemented (POSIX); **Windows branch untested on Windows until the VM run** (dispatch-tested with a POSIX stand-in) |
| Portable process limits | `aeroforge.portable.limits`, `aeroforge.solvers.execution` | implemented (POSIX); **Windows Job Object paths untested on Windows until the VM run** (dispatch, limit fields and structure layouts tested) |
| Per-node CPU/memory limits | `aeroforge.graph` (`NodeLimits`), service settings | implemented |
| Pre-run per-node refusal | `aeroforge.service.estimate` | implemented |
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

`TreeMonitor` sums the resident set and the CPU time (user + system, plus reaped children)
of a process and all its descendants. That includes descendants that left the process group
(`setsid`), which the old `ps -o rss= -p <child>` watchdog could not see. `kill_tree` kills
descendants first, then the root. psutil checks each process's creation time before
signalling it, so a recycled PID is never hit. Without psutil, the resident-set watchdog falls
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

* A node with any limit **runs in its own spawned process**, whatever its `executor`. That
  is what makes it killable and its memory attributable. It has the same key and the same
  outputs as a run without limits (tested). The record notes the isolation.
* **CPU time** is the user + system time of the node's process tree after the node process
  started. The interpreter start-up and imports are excluded: the child reports its own CPU
  time when the node begins, and that value is subtracted. In the child, `RLIMIT_CPU`, set to
  that baseline + limit + 1 s, is an OS backstop for when sampling lags (POSIX; see the macOS
  note above).
* **Memory** is the resident set of the node's process tree, its interpreter included
  (≈ 50–150 MB with NumPy loaded).
* When a limit is exceeded, the whole tree is killed. That includes solver subprocesses in
  their own sessions, which cancellation now also reaches. The node fails with
  **`ResourceLimitExceeded`**, whose message names the limit, the measured value and the
  mechanism. The `failed` event carries `limit: {kind, limit, measured, unit, mechanism}`.
  No result is stored, nothing is truncated, and nothing is retried at lower fidelity.
* Limits are **not part of the cache key**: they decide whether a result exists, never its
  value.

### Pre-run refusal

The pre-run estimate (`POST /api/projects/{id}/estimate`) lists each node's effective
`limits`. A node whose estimated CPU time or peak memory exceeds its limit appears in
`totals.nodes_over_limit`, and the status becomes `exceeds`. A run is then refused with 409
`over_budget`; the message names the node, the estimate and the limit. Only a human session
can override (the same rule as for the memory budget). Override lifts only the refusal: the
limits are still enforced while the run executes. Nothing is ever changed to make a run fit.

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
  scalars as raw little-endian bytes with dtype and shape. NaN payloads, signed zeros and
  subnormals therefore survive (`float.hex` would lose NaN payloads; a property test found
  that).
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

## Remote worker

See `docs/execution/worker.md`. Status: experimental.

## Known limitations

* Windows: every Job Object and `msvcrt` path is untested on Windows until the VM run. The
  per-node limits rely on psutil sampling there, with no OS backstop.
* The engine's per-node limits sample every `Engine.limit_poll_s` (0.05 s by default), so the
  overshoot is bounded by what the node does in that time.
* A grandchild that exits before it is sampled is not counted. A descendant re-parented
  before the first sample is not killed by `kill_tree` (POSIX: solver subprocesses stay
  children of the node process while it lives).
