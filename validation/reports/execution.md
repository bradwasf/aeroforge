# Validation report: execution layer (T19)

Branch `feat/execution`. Module doc: [docs/modules/execution.md](../../docs/modules/execution.md).
Worker: [docs/execution/worker.md](../../docs/execution/worker.md).

This is an implementer's report. The numbers below are copied from runs on 2026-12-11 on
`macOS-27.2.1-arm64-arm-64bit-Mach-O`, CPython 3.13.18, psutil 7.2.2. The host was loaded
(load average 9–10 on 18 cores), so wall times are upper bounds. No Windows run was made for
these numbers: here the Windows paths (`msvcrt` locks, Job Objects) are tested only for
dispatch, limit fields and structure layout. They have since passed on Windows x64 and arm64;
see "Windows run (2026-12-13)" below.

Nothing in this layer computes a physical quantity, so there are no reference solutions.
The checks below are about behaviour. Each one either holds exactly or fails, with a bound
fixed in the test before it was run.

## Summary

| Part | Status |
|---|---|
| Portable locks (POSIX) | implemented, tested |
| Portable locks (Windows `msvcrt`) | implemented; dispatch tested; **tested on Windows x64 and arm64** ([run 49197995476](https://github.com/bradwasf/aeroforge/actions/runs/49197995476)) |
| Process limits (POSIX `RLIMIT_CPU`/`RLIMIT_AS`, psutil tree sampling) | implemented, tested |
| Process limits (Windows Job Object) | implemented; fields and layouts tested; **tested on Windows x64 and arm64** ([run 49197995476](https://github.com/bradwasf/aeroforge/actions/runs/49197995476)), except the end of node processes when the service itself is killed |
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
| `EatMemory` 600 MiB held 30 s | RSS 400 MiB | `ResourceLimitExceeded`; measured > 400 MiB | 660.97, 661.28, 660.63 MiB; wall 0.33, 0.31, 0.31 s. Re-run 2026-12-12 (5 runs, load ≈ 14): 660.95, 574.06, 661.02, 570.11, 552.53 MiB | psutil process-tree sampling |
| `SpawnBurners`: 15 sequential subprocesses × 0.3 s CPU (2026-12-12, after review B2) | CPU 1.0 s | `ResourceLimitExceeded`; measured ∈ (1, 3) s | 1.0044, 1.0493, 1.0514 s; wall 1.22, 1.26, 1.27 s (before the fix it ran to completion with 5.12 s of child CPU) | psutil process-tree sampling + the node process's `RUSAGE_CHILDREN` |
| `MonteCarloNode` n = 50 | CPU 60 s, RSS 2048 MiB | executes normally | `{'m': 'executed'}`, wall 0.24 s | — |

Reading the numbers:

* CPU overshoot past the limit was 0.015–0.054 s. That is within one 0.05 s sampling period
  plus the time to kill. The bound the test fixes is 5 s.
* The memory node allocates 600 MiB and touches one byte per 4 KiB page in a loop, so its
  resident set grows gradually. It is killed at the first sample after the resident set
  crosses 400 MiB. The measured values are 552–661 MiB in these runs, and the independent
  review saw 450–661 MiB. 661 MiB is the whole allocation plus the interpreter with NumPy
  (≈ 60 MiB): all of it was touched within one sampling period. The overshoot is what the
  node touches in one period (0.05 s) plus the time to kill it. A limit does not stop an
  allocation that crosses it within one period. This is documented as a limitation.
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
| Locks: Windows branch locks byte 0 at offset 0 and maps `EACCES`/`EDEADLOCK` to held | `test_windows_branch_locks_byte_0_and_reports_held` (stand-in `msvcrt`) | exact; the stand-in test is POSIX-only; the real `msvcrt` branch is tested on Windows ("Windows run (2026-12-13)") |
| Locks: other Windows errors propagate | `test_windows_branch_other_errors_propagate` | exact |
| Locks: every call site goes through `aeroforge.portable`; no direct `flock`/`msvcrt.locking`/`setrlimit` elsewhere | `test_call_sites_use_the_portable_module`, `test_no_direct_flock_or_msvcrt_calls_outside_the_portable_module` | source scan, exact |
| Limits: mechanism plan per platform, and psutil fallback said out loud | `test_plan_per_platform`, `test_plan_without_psutil_falls_back_and_says_so` | exact |
| Limits: Job Object limit fields and flags | `test_job_limit_fields` | exact |
| Limits: Job Object structure sizes match the x64 ABI (64/144/48 B) | `test_job_struct_layouts_match_the_x64_abi` | exact; also passed on Windows x64 and arm64 ("Windows run (2026-12-13)") |
| Limits: `RLIMIT_CPU` kills a busy child with SIGXCPU | `test_apply_rlimits_cpu_kills_a_busy_child_with_sigxcpu` | exact |
| Limits: a grandchild's memory counts, and `kill_tree` reaches it | `test_tree_monitor_counts_a_grandchild_and_kill_tree_reaches_it` | exact |
| Limits: the solver runner's RSS watchdog sees a grandchild that left the process group | `test_runner_rss_watchdog_sees_a_grandchild_that_left_the_group` | exact |
| Node limits: CPU breach → `ResourceLimitExceeded`, no result stored | `test_cpu_limit_kills_the_node_with_a_typed_failure` | measured ∈ (0.5, 5) s; wall < 30 s |
| Node limits: RLIMIT_CPU backstop | `test_rlimit_cpu_backstop_when_sampling_is_too_slow` | exact; wall < 30 s |
| Node limits: memory breach | `test_memory_limit_kills_the_node` | measured > 400 MiB; wall < 25 s |
| Node limits: a grandchild in its own session counts and is killed | `test_memory_of_a_grandchild_in_its_own_session_counts_and_it_is_killed` | exact (process gone or zombie) |
| Node limits: within limits, same key and bit-identical outputs as without limits | `test_within_limits_same_outputs_and_key_as_unlimited` | `exact_json` equality |
| Node limits: engine defaults fill unset fields; a node field may only tighten a default | `test_engine_default_limits_fill_unset_fields_and_node_fields_only_tighten`, `test_a_node_limit_above_the_default_is_lowered_to_it` | exact |
| Node limits: `allow_limits_above_default` keeps a larger node field | `test_allow_limits_above_default_keeps_the_nodes_own_limit` | exact |
| Node limits: CPU time of sequential subprocesses that exited counts (review B2) | `test_cpu_of_sequential_subprocesses_that_exited_counts` | measured ∈ (1, 3) s; wall < 30 s |
| Node limits: the PID of a reaped node process is never resolved again (review B4) | `test_a_reaped_node_process_pid_is_never_resolved_again` | exact |
| Limits: per-PID tracking keeps the CPU time of exited descendants | `test_tree_monitor_keeps_the_cpu_time_of_descendants_that_exited` | ≥ 0.6 s of 1.2 s (lower bound) |
| Limits: the root's own `RUSAGE_CHILDREN` report is used, never decreases | `test_tree_monitor_uses_the_roots_own_reaped_children_report` | exact |
| Limits: after a reap, `TreeMonitor.kill` spares the tree of a reused PID (simulated) | `test_monitor_kill_after_reap_spares_the_tree_of_a_reused_pid` | exact |
| Node limits: cancellation kills a limited node promptly | `test_cancel_kills_a_limited_node_promptly` | wall < 20 s |
| Service: settings validate node limits | `test_settings_validate_node_limits` | exact |
| Service: an estimate over a node's limit is refused; nothing is downgraded (settings unchanged) | `test_node_estimate_over_its_limit_is_refused_and_nothing_is_downgraded` | exact |
| Service: `graph.json` limits only tighten the settings; a human override keeps a larger one | `test_graph_limits_only_tighten_the_default_and_a_human_override_keeps_them` | exact |
| Service: an agent cannot raise a node limit through the graph (review B1) | `test_an_agent_cannot_raise_a_node_limit_through_the_graph` | exact |
| Service: a graph `memory_bytes` has the 64 MiB floor | `test_graph_memory_limit_has_the_settings_floor` | exact |
| Service: run-time breach → failed node, typed error | `test_run_time_limit_fails_the_node_with_a_typed_error` | exact |
| Checkpoint: float round trip bit-exact (NaN payloads, ±0, subnormals; hypothesis) | `test_float_round_trip_is_bit_exact` | bytes equal |
| Checkpoint: arrays, scalars, tuples, dicts, big ints round-trip exactly | `test_values_round_trip_exactly` | bytes equal |
| Checkpoint: tampering detected (state edited, other key, schema, sequence number) | `test_documents_verify_and_tampering_is_detected` | exact |
| Checkpoint: `fold` resumes after the last save | `test_fold_resumes_after_the_last_save` | exact |
| Checkpoint: crash then resume is bit-identical (Monte Carlo `fold` and sweep `map`) | `test_crash_then_resume_is_bit_identical` | `exact_json` + float hex equality; checkpoint deleted after |
| Checkpoint: a corrupt checkpoint is ignored with a warning | `test_corrupt_checkpoint_is_ignored_with_a_warning` | exact |
| Checkpoint: uncacheable nodes get none | `test_uncacheable_nodes_get_no_checkpoint` | exact |
| Checkpoint: dict order round-trips through the result store (review B3) | `test_dict_order_round_trips_through_the_result_store`, `test_malformed_dict_pairs_are_refused` | exact |
| Checkpoint: an order-dependent dict fold resumed through the result store equals the uninterrupted run | `test_dict_fold_resumed_through_the_result_store_matches_uninterrupted` | float hex equality |
| Checkpoint: a checkpoint in the earlier encoding is ignored with a warning | `test_checkpoint_in_the_earlier_encoding_is_ignored_with_a_warning` | exact |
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
| Worker: outputs that fail the node's schema (wrong type, missing or extra field) are not stored (review F1) | `test_remote_outputs_that_fail_the_node_schema_are_not_stored` | exact |

## Windows portability (issue #25, #90; 2026-12-12)

Branch `fix/windows-portability`. Module doc: [docs/platforms.md](../../docs/platforms.md).
Run on `macOS-27.2.1-arm64-arm-64bit-Mach-O`, CPython 3.13.18, psutil 7.2.2. **No Windows run
was made.** These checks cover only what can be checked on a POSIX host. The Windows-only tests
are written and skipped here, and their reason names the VM plan.

`uv run pytest -q -p no:cacheprovider tests/test_windows_portability.py tests/test_windows_only.py
tests/test_portable_limits.py tests/test_portable_locks.py tests/test_execution_limits.py`:

```
60 passed, 16 skipped in 47.89s
```

The 16 skipped tests are all of `tests/test_windows_only.py`.

| Check | Test | Bound |
|---|---|---|
| Every `aeroforge` module imports under a simulated Windows interpreter (`sys.platform`/`os.name`, no `fcntl`/`resource`/`pwd`/`grp`/`termios`/`pty`/`tty`, POSIX-only `os`/`signal` names removed); the Windows branches are taken, and `pin_ui_dir` runs | `test_every_module_imports_when_the_platform_looks_like_windows` | 237 of 237 modules; exact. It failed before the `uitree._me()` fix (`AttributeError: module 'os' has no attribute 'getuid'`) |
| `open_tree_job`: no job outside Windows; on Windows it assigns, or returns a note and closes the job on any failure | `test_open_tree_job_is_windows_only`, `test_open_tree_job_on_windows_assigns_or_explains` | exact |
| `job_cpu_exceeded` needs a job-wide limit and exit status 1816 | `test_job_cpu_exceeded_needs_the_limit_and_error_not_enough_quota` | exact |
| Optional limit fields (`PerJobUserTimeLimit`, `JobMemoryLimit`, `ActiveProcessLimit`) and their validation; existing callers get the old keys | `test_job_limit_fields_optional_limits` | exact |
| `LimitFlags` and information-class values equal winnt.h ([MS-JOBOBJECTS]) | `test_flag_values_match_winnt_h` | exact |
| Every field offset and size of the three job structures, 64- and 32-bit, equals the hand-derived SDK layout | `test_job_struct_offsets_match_the_sdk_definitions`, `test_job_structs_default_to_the_host_pointer_size` | exact (64-bit: 64/144/48 bytes; 32-bit: 48/112/48) |
| `TreeMonitor(job=)` takes the job's accounting, ignores a failed query (`nan`, `OSError`) and never decreases | `test_tree_monitor_takes_the_job_bound_and_ignores_failed_queries` | exact |
| Engine with a stand-in job: the job bound stops a node whose sampled CPU stays low; the backstop is armed at limit + 1 s after the baseline; the job is closed | `test_engine_puts_a_limited_node_in_a_job_and_counts_its_accounting` | stopped in < 20 s (node would burn 30 s); measured ≥ 45 s |
| Engine maps a job-time kill to `ResourceLimitExceeded` (`Job Object PerJobUserTimeLimit`); a node without a job runs and says why | `test_engine_reports_a_job_time_kill_as_a_cpu_limit`, `test_engine_records_why_a_node_has_no_job` | exact (the exit status is a POSIX stand-in, 24) |

## Windows run (2026-12-13)

[Run 49197995476](https://github.com/bradwasf/aeroforge/actions/runs/49197995476) of `.github/workflows/windows-tests.yml` (`scripts/windows/run_tests.ps1`)
at commit `67f90e230a5dfe88eeafdab81e99e322ea0f414e`, on GitHub-hosted runners. No solver was
installed (`AEROFORGE_TOOLS_DIR` empty). The `summary.txt` lines:

```
Windows: Microsoft Windows Server 2025 Datacenter build 26100 (AMD64)
logical CPUs: 4
python: 3.13.17 Windows-2025Server-10.0.26100-SP0 win-amd64
windows-only : exit 0; tests 22, failures 0, errors 0, skipped 0
portable : exit 0; tests 91, failures 0, errors 0, skipped 19
result-store-sharing : exit 0; tests 96, failures 0, errors 0, skipped 2
component-store-sharing : exit 0; tests 90, failures 0, errors 0, skipped 2
suite (3 shards): tests 15920, failures 0, errors 0, skipped 1394
suite-serial (3 shards): tests 6, failures 0, errors 0, skipped 5

Windows: Microsoft Windows 11 Enterprise build 26200 (ARM64)
logical CPUs: 4
Windows arm64: not installed (no win_arm64 build): extras aero, cad, io; groups oracle
python: 3.13.17 Windows-11-10.0.26200-SP0 win-arm64
windows-only : exit 0; tests 22, failures 0, errors 0, skipped 0
portable : exit 0; tests 91, failures 0, errors 0, skipped 19
result-store-sharing : exit 0; tests 96, failures 0, errors 0, skipped 2
component-store-sharing : exit 0; tests 90, failures 0, errors 0, skipped 2
suite (3 shards): tests 15086, failures 0, errors 0, skipped 1581
suite-serial (3 shards): tests 40, failures 0, errors 0, skipped 39
```

The suite lines are the sums of the three shards' lines. A shard whose serial tests were all
skipped reports pytest's exit status 5 (no test ran). The 19 portable-code skips are the
POSIX-only tests of those files (the `flock` and stand-in `msvcrt` tests, `RLIMIT_CPU`,
`setsid`, re-parenting).

What this layer's Windows paths were tested with, on both architectures:

| Windows path | Tests that passed |
|---|---|
| `msvcrt` lock: exclusion between processes, a blocking lock past `LK_LOCK`'s 10 s give-up, release by a killed holder | `test_msvcrt_lock_excludes_another_process_and_is_released`, `test_msvcrt_blocking_lock_waits_past_lk_lock_give_up`, `test_a_dead_holder_releases_the_lock` |
| The lock's call sites: home lock, project lock, component store lock | `test_home_lock_robust.py::test_a_second_holder_is_refused_and_the_lock_ends_with_its_holder`, `test_home_lock_heartbeat.py`, `test_graph.py::test_concurrent_engines_share_a_project_store`, the component-store-sharing gate |
| Job Object: kill-on-close, accounting of exited processes, `ActiveProcessLimit`, `JobMemoryLimit`, `PerProcessUserTimeLimit`, `PerJobUserTimeLimit`, `open_tree_job` with a `multiprocessing` process | `test_kill_on_close_ends_the_whole_tree`, `test_job_accounting_counts_children_that_started_and_exited`, `test_active_process_limit_refuses_a_second_process`, `test_job_memory_limit_fails_an_allocation_beyond_it`, `test_per_process_cpu_limit_ends_a_busy_child`, `test_job_cpu_limit_ends_the_job_with_error_not_enough_quota`, `test_open_tree_job_assigns_a_multiprocessing_process` |
| Job Object `ProcessMemoryLimit`, through the solver runner | `test_solvers_framework.py::test_run_subprocess_address_space_limit_platform_behaviour`, `verify_aero_framework.py::test_address_space_limit_platform_behaviour` |
| Solver runner: timeout with a grandchild, CPU limit, resident-set watchdog, cancellation, no grandchild after a normal exit | `test_runner_timeout_kills_the_grandchild`, `test_runner_cpu_limit_via_the_job`, `test_run_subprocess_rss_watchdog`, `test_run_subprocess_cancel`, `test_no_orphan_left_after_normal_exit` |
| Engine: node CPU counted through the job, the job backstop, memory limit by the psutil sampler, cancellation of a limited node | `test_short_lived_descendants_count_towards_a_node_cpu_limit`, `test_job_cpu_backstop_when_sampling_is_too_slow`, `test_execution_limits.py::test_memory_limit_kills_the_node`, `test_memory_budget_kills_a_node_over_its_share`, `test_cancel_kills_a_limited_node_promptly` |
| Job structure layouts and limit fields on a real 64-bit Windows interpreter | `test_job_struct_layouts_match_the_x64_abi`, `test_job_struct_offsets_match_the_sdk_definitions`, `test_job_limit_fields` |
| Checkpointing, including a bit-identical resume after the engine process or a node process is killed | `test_checkpoint.py` (result-store-sharing gate), among them `test_kill_9_of_the_engine_process_then_resume_is_bit_identical` and `test_kill_9_of_a_node_process_then_resume_is_bit_identical` |

## Not validated

* Windows: the end of node processes when the service itself is killed (`TerminateProcess`;
  no test kills the service with nodes running), the `tasklist` fallback without psutil, and
  the desktop shell. The full list is in `docs/platforms.md`, "Windows test status
  (2026-12-13)".
* Simulation checkpointing: not implemented (the Rust 6-DOF scenario has no resume API yet).
* Real analysis nodes do not use `ctx.checkpoint` yet; only the test nodes do.
* `solver_mismatch` is tested only for a key that names a solver the node does not use. The
  test nodes use no solver, so the "solver unavailable" and "other solver identity" branches
  have no test.
* Linux: these tests were not run in the linux/arm64 container for this report.
