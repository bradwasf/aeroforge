# Validation report: execution layer (T19)

Branch `feat/execution`. Module doc: [docs/modules/execution.md](../../docs/modules/execution.md).
Worker: [docs/execution/worker.md](../../docs/execution/worker.md).

This is an implementer's report. The numbers below are copied from runs on 2026-12-11 on
`macOS-27.2.1-arm64-arm-64bit-Mach-O`, CPython 3.13.18, psutil 7.2.2. The host was loaded
(load average 9–10 on 18 cores), so wall times are upper bounds. **No Windows run was
made.** Every Windows path (`msvcrt` locks, Job Objects) is untested on Windows until the VM
run, and is tested here only for dispatch, limit fields and structure layout.

Nothing in this layer computes a physical quantity, so there are no reference solutions.
The checks below are about behaviour. Each one either holds exactly or fails, with a bound
fixed in the test before it was run.

## Summary

| Part | Status |
|---|---|
| Portable locks (POSIX) | implemented, tested |
| Portable locks (Windows `msvcrt`) | implemented; dispatch tested; **untested on Windows** |
| Process limits (POSIX `RLIMIT_CPU`/`RLIMIT_AS`, psutil tree sampling) | implemented, tested |
| Process limits (Windows Job Object) | implemented; fields and layouts tested; **untested on Windows** |
| Per-node CPU/memory limits | implemented, tested |
| Pre-run per-node refusal | implemented, tested |
| Checkpointing (`fold`/`map`) | implemented, tested bit-identical after crash and `kill -9` |
| Remote worker | **experimental**, tested |

## Test run

`uv run pytest -q -p no:randomly tests/test_portable_locks.py tests/test_portable_limits.py
tests/test_execution_limits.py tests/test_checkpoint.py
tests/test_execution_node_limits_service.py tests/test_worker.py`:

```
58 passed in 62.76s (0:01:02)
```

After this run, two refusals (other key schema, unused solver) were added to
`test_tampered_specs_are_refused` (`1 passed`). The full gate covers the final state.

The full gate (`scripts/check.sh`) result is in the PR.

## Limit enforcement, measured

Script: one node at a time in a fresh `Engine` (`MemoryStore`), using the test nodes in
`tests/_execution_nodes.py`, 3 repetitions each. `measured` is the value in the `failed`
event's `limit` detail.

| Case | Limit | Expected | Measured (3 runs) | Mechanism |
|---|---|---|---|---|
| `BurnCPU` (user-time loop, 60 s of work), sampling every 0.05 s | CPU 0.5 s | `ResourceLimitExceeded`; measured > 0.5 s and < 5 s (test bound) | 0.5147, 0.5201, 0.5538 s; wall 0.73, 0.72, 0.75 s | psutil process-tree sampling |
| same, sampling disabled (`limit_poll_s=3600`) | CPU 0.5 s | `ResourceLimitExceeded` from the OS backstop (RLIMIT_CPU = baseline + limit + 1 s) | killed by SIGXCPU in all 3; wall 2.04, 2.04, 2.06 s | `RLIMIT_CPU (SIGXCPU)` |
| `EatMemory` 600 MiB held 30 s | RSS 400 MiB | `ResourceLimitExceeded`; measured > 400 MiB | 660.97, 661.28, 660.63 MiB; wall 0.33, 0.31, 0.31 s | psutil process-tree sampling |
| `MonteCarloNode` n = 50 | CPU 60 s, RSS 2048 MiB | executes normally | `{'m': 'executed'}`, wall 0.24 s | — |

Reading the numbers:

* CPU overshoot past the limit was 0.015–0.054 s. That is within one 0.05 s sampling period
  plus the time to kill. The bound the test fixes is 5 s.
* The memory node allocates its 600 MiB in one step before the first sample. The measured
  661 MiB is that allocation plus the interpreter with NumPy (≈ 60 MiB). A limit stops a
  node soon after it is crossed; it does not stop one allocation that crosses it. This is
  documented as a limitation.
* The backstop fires after baseline + 0.5 s + 1 s of user time. With the spawn start-up, that
  gives the ≈ 2 s wall time.
* No result was stored in any failed case (`test_cpu_limit_kills_the_node_with_a_typed_failure`
  asserts `store.get(key) is None`).

**macOS finding, measured earlier in this work:** `RLIMIT_CPU` on macOS counts user time
only. A loop spending 0.90 s user + 3.1 s system time survived a 2 s limit, while a user-time
loop was killed by SIGXCPU. The psutil sampler counts user + system time, so it is the
primary mechanism; the rlimit is only a backstop. `RLIMIT_AS` is refused by the macOS kernel
and reported in `limit_notes`.

## Checks by test

| Check | Test | Criterion |
|---|---|---|
| Locks: POSIX default backend is `flock` | `test_default_backend_is_flock_on_posix` | exact |
| Locks: another process holding the lock is seen; release works | `test_flock_try_lock_sees_another_process_and_release` | exact |
| Locks: "unsupported" is an `OSError`, not "held" | `test_flock_unsupported_is_an_oserror_not_held` | exact |
| Locks: Windows branch locks byte 0 at offset 0 and maps `EACCES`/`EDEADLOCK` to held | `test_windows_branch_locks_byte_0_and_reports_held` (stand-in `msvcrt`) | exact; **not run on Windows** |
| Locks: other Windows errors propagate | `test_windows_branch_other_errors_propagate` | exact |
| Locks: every call site goes through `aeroforge.portable`; no direct `flock`/`msvcrt.locking`/`setrlimit` elsewhere | `test_call_sites_use_the_portable_module`, `test_no_direct_flock_or_msvcrt_calls_outside_the_portable_module` | source scan, exact |
| Limits: mechanism plan per platform, and psutil fallback said out loud | `test_plan_per_platform`, `test_plan_without_psutil_falls_back_and_says_so` | exact |
| Limits: Job Object limit fields and flags | `test_job_limit_fields` | exact |
| Limits: Job Object structure sizes match the x64 ABI (64/144/48 B) | `test_job_struct_layouts_match_the_x64_abi` | exact; **not run on Windows** |
| Limits: `RLIMIT_CPU` kills a busy child with SIGXCPU | `test_apply_rlimits_cpu_kills_a_busy_child_with_sigxcpu` | exact |
| Limits: a grandchild's memory counts, and `kill_tree` reaches it | `test_tree_monitor_counts_a_grandchild_and_kill_tree_reaches_it` | exact |
| Limits: the solver runner's RSS watchdog sees a grandchild that left the process group | `test_runner_rss_watchdog_sees_a_grandchild_that_left_the_group` | exact |
| Node limits: CPU breach → `ResourceLimitExceeded`, no result stored | `test_cpu_limit_kills_the_node_with_a_typed_failure` | measured ∈ (0.5, 5) s; wall < 30 s |
| Node limits: RLIMIT_CPU backstop | `test_rlimit_cpu_backstop_when_sampling_is_too_slow` | exact; wall < 30 s |
| Node limits: memory breach | `test_memory_limit_kills_the_node` | measured > 400 MiB; wall < 25 s |
| Node limits: a grandchild in its own session counts and is killed | `test_memory_of_a_grandchild_in_its_own_session_counts_and_it_is_killed` | exact (process gone or zombie) |
| Node limits: within limits, same key and bit-identical outputs as without limits | `test_within_limits_same_outputs_and_key_as_unlimited` | `exact_json` equality |
| Node limits: engine defaults apply; node fields take precedence | `test_engine_default_limits_apply_and_node_fields_override` | exact |
| Node limits: cancellation kills a limited node promptly | `test_cancel_kills_a_limited_node_promptly` | wall < 20 s |
| Service: settings validate node limits | `test_settings_validate_node_limits` | exact |
| Service: an estimate over a node's limit is refused; nothing is downgraded (settings unchanged) | `test_node_estimate_over_its_limit_is_refused_and_nothing_is_downgraded` | exact |
| Service: `graph.json` limits take precedence; a human override runs | `test_graph_definition_limits_take_precedence_and_override_runs` | exact |
| Service: run-time breach → failed node, typed error | `test_run_time_limit_fails_the_node_with_a_typed_error` | exact |
| Checkpoint: float round trip bit-exact (NaN payloads, ±0, subnormals; hypothesis) | `test_float_round_trip_is_bit_exact` | bytes equal |
| Checkpoint: arrays, scalars, tuples, dicts, big ints round-trip exactly | `test_values_round_trip_exactly` | bytes equal |
| Checkpoint: tampering detected (state edited, other key, schema, sequence number) | `test_documents_verify_and_tampering_is_detected` | exact |
| Checkpoint: `fold` resumes after the last save | `test_fold_resumes_after_the_last_save` | exact |
| Checkpoint: crash then resume is bit-identical (Monte Carlo `fold` and sweep `map`) | `test_crash_then_resume_is_bit_identical` | `exact_json` + float hex equality; checkpoint deleted after |
| Checkpoint: a corrupt checkpoint is ignored with a warning | `test_corrupt_checkpoint_is_ignored_with_a_warning` | exact |
| Checkpoint: uncacheable nodes get none | `test_uncacheable_nodes_get_no_checkpoint` | exact |
| Checkpoint: `kill -9` of the engine process, then resume, is bit-identical | `test_kill_9_of_the_engine_process_then_resume_is_bit_identical` | `exact_json` equality |
| Checkpoint: `kill -9` of a node process, then resume, is bit-identical | `test_kill_9_of_a_node_process_then_resume_is_bit_identical` | `exact_json` equality |
| Worker: remote results equal local results | `test_remote_nodes_give_the_local_results` | `exact_json` equality |
| Worker: wrong or missing token refused, worker exits (status 2) | `test_wrong_or_missing_token_is_refused_and_the_worker_exits`, `test_serve_stdio_exits_with_status_2_after_a_refused_hello` | exact |
| Worker: token files are owner-only | `test_token_files_are_owner_only` | exact |
| Worker: tampered specs refused (edited after its id, key document edited, implementation digest, upstream key, upstream outputs, unknown node type, other key schema, a solver the node does not use); nothing runs | `test_tampered_specs_are_refused` | exact error codes |
| Worker: results that do not verify are rejected (edited result, recomputed id without MAC, MAC with another token, result of another spec); a corrupted stored result is reported, never served | `test_client_rejects_results_that_do_not_verify` | exact |
| Worker: a tampering relay is detected end to end | `test_a_tampering_relay_is_detected_end_to_end` | exact |
| Worker: cancellation, failures | `test_cancel_stops_the_worker`, `test_a_failing_node_gives_a_failure_result` | exact |
| Worker: opens no socket | `test_the_worker_opens_no_socket` | exact |

## Not validated

* Windows: everything specific to it (see the top of this report).
* Simulation checkpointing: not implemented (the Rust 6-DOF scenario has no resume API yet).
* Real analysis nodes do not use `ctx.checkpoint` yet; only the test nodes do.
* `solver_mismatch` is tested only for a key that names a solver the node does not use. The
  test nodes use no solver, so the "solver unavailable" and "other solver identity" branches
  have no test.
* Linux: these tests were not run in the linux/arm64 container for this report.
