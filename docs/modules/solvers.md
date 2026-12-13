# Module: `aeroforge.solvers` — solver adapter framework

Status: **implemented** (unit tests pass; not yet independently verified).

## Purpose
ARCHITECTURE.md §4. Every established solver AeroForge integrates is wrapped by one adapter
object with a uniform protocol, a static manifest and typed, unit-annotated results carrying
the provenance class `solver_output`. In-process libraries (AeroSandbox, NeuralFoil) and
external executables (AVL, XFOIL, JSBSim — later tasks) share the protocol.

## Files
| File | Content |
|---|---|
| `base.py` | `SolverAdapter` protocol, `Manifest`, `Quantity`, `DomainBound`, `Availability`, `RawOutput`, `AnalysisOutput`, `check_domain`, error classes |
| `execution.py` | `ExecutionContext`, `RunLimits`, `CancelToken`, `make_run_dir`, `find_executable`, `repo_root`/`tools_dir`, `run_subprocess` |
| `registry.py` | `Registry`, `default_registry()`, `execute()` |
| `aero/` | AeroSandbox and NeuralFoil adapters, canonical-model translation, aero-table builder — see [aero-adapters.md](aero-adapters.md) |

## Protocol
```python
class SolverAdapter(Protocol):
    manifest: Manifest
    def detect(self) -> Availability                    # never raises
    def translate(self, model_view, settings) -> Any    # SolverInputError if not expressible
    def run(self, solver_input, ctx: ExecutionContext) -> RawOutput
    def normalize(self, raw: RawOutput, solver_input) -> AnalysisOutput
```
`execute(adapter, model_view, settings, project_dir=…, limits=…, cancel=…, inputs_hash=…)`
performs detect → translate → run → normalize, checks the deadline/cancel flag between steps,
creates the per-run work directory and stamps `inputs_hash` and `total_wall_time_s` on the
result. `AnalysisOutput.wall_time_s` is the adapter's own solver time.

### Manifest fields (all static data; listing never imports the solver)
`id`, `name`, `licence`, `analysis_types`, `inputs` / `outputs` (`Quantity(name, unit,
description)` — SI units, `"1"` = dimensionless), `conventions`, `valid_domain`
(`DomainBound(variable, lo, hi, unit, note)`), `fidelity` (empirical / surrogate /
potential_flow / potential_flow_viscous / cfd), `cost_class` (trivial < 10 ms, seconds,
minutes, hours), `validation_status` (the status classes in CONTRIBUTING.md),
`known_limitations`, `homepage`, `version_source`, `cost_model`. Version detection is in
`detect()` (`importlib.metadata` for packages; for executables, by running the binary and parsing its banner — AVL, XFOIL).

### Resource estimates (`ARCHITECTURE.md` §8)
`cost_model: CostModel | None` is data: named size variables plus non-negative
`CostTerm(coefficient, ((var, power), …))` sums for CPU seconds, peak memory and disk, the
benchmark it was fitted to and the machine (and host load) it was measured on.
`CostModel.estimate(**size) → ResourceEstimate(cpu_seconds, peak_memory_bytes, disk_bytes,
parallel_efficiency, cores, basis)`; adapters expose `estimate(case)` that computes the size
variables from a translated case. Fitted so far: AVL and XFOIL
(benchmarks/avl_xfoil.py → benchmarks/results/avl_xfoil-darwin-arm64.json; measured on a
loaded host, labelled as such, not for system requirements).

### Results and domain warnings
`AnalysisOutput(values, units, provenance="solver_output", warnings, domain_warnings,
settings, inputs_hash, solver_version, wall_time_s)`. `check_domain(bounds, conditions)` reports
the most extreme out-of-range value per variable once (`"mach=0.62 1 outside adapter domain
[0, 0.3] 1 (…)"`). Domain violations are warnings attached to the result, never silent clamps
and never errors. `to_json_dict()` gives a serialisable record for the result store.

### Errors
`SolverUnavailableError` (detect failed), `SolverInputError` (also a `ValueError`),
`SolverTimeoutError`, `SolverCancelledError`, all subclasses of `SolverError`; the graph maps
them to structured failure records (`blocked` downstream).

## Execution
* **Work directory**: `make_run_dir(project_dir, adapter_id)` →
  `<project>/runs/<adapter_id>/<UTC timestamp>-<8 hex>`; refuses to reuse a directory. Without a
  project a temporary directory is used and removed.
* **Binary discovery**: `find_executable(name)` searches `<repo>/.tools/bin`,
  `<repo>/.tools/<name>/bin`, `<repo>/.tools/<name>`, then `PATH`; on Windows each `PATHEXT`
  suffix is tried too (`avl.exe`). `AEROFORGE_TOOLS_DIR` and `AEROFORGE_REPO_ROOT` override the
  locations. Nothing is installed globally.
* **Cancellation**: `CancelToken` (thread-safe). In-process adapters call
  `ctx.check_deadline()` between solver invocations (the AeroSandbox adapters do so before
  every solve, including each finite-difference perturbation); a single in-process solve
  cannot be pre-empted.
* **Subprocess runner** `run_subprocess(args, cwd, limits, cancel, stdin_text, env)`:
  starts the child in a new session, captures stdout/stderr to `stdout.txt`/`stderr.txt` in
  the work dir (no pipe dead-lock), feeds `stdin_text` from a background thread (so limits
  apply while the child is not reading; fix of verification D2: 1 MiB stdin with a 1 s timeout
  used to return after 6.03 s), polls every 50 ms, and on timeout/cancel/RSS excess sends
  `SIGTERM` to the **process group**, then `SIGKILL` after `kill_grace_s`. On **every** exit
  path, including a normal exit of the leader, whatever is left in the group is killed with
  `SIGKILL` before the leader is reaped (fix of D8). Leader exit is detected with
  `waitid(WEXITED | WNOHANG | WNOWAIT)`, which leaves the zombie in place, so the group ID
  cannot be recycled before `killpg` (POSIX forbids reusing a PID that is still a process-group
  ID). Processes that leave the group themselves (`setsid`) are not tracked. It returns a
  `SubprocessResult` (return code, outputs, wall time, `timed_out`, `cancelled`,
  `rss_exceeded`, `limit_notes`); mapping to exceptions is the adapter's choice.
* **Windows** (cross-platform target; **untested** — no Windows host was available): the child is
  created with `CREATE_NEW_PROCESS_GROUP` and assigned to a Job Object with
  `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`; `TerminateJobObject` runs on every exit path, so the
  tree is killed, and only processes started by the runner are in the job. A process the child
  spawns in the instant before `AssignProcessToJobObject` would escape (documented, not closed).
  `cpu_seconds`, `address_space_bytes` and the `ps` RSS watchdog are POSIX-only and are reported
  in `limit_notes` when requested; timeout and cancel work.

### Resource limits — what actually works
Measured on macOS 27.2 (arm64), Python 3.13; Linux behaviour per POSIX `setrlimit`.

| Limit | Mechanism | macOS | Linux |
|---|---|---|---|
| `cpu_seconds` | `RLIMIT_CPU` in `preexec_fn` | **enforced** (`SIGXCPU`, test: busy loop with 1 s limit killed, exit −24) | enforced |
| `address_space_bytes` | `RLIMIT_AS` in `preexec_fn` | **not available**: `setrlimit` raises `ValueError('current limit exceeds maximum limit')` for `RLIMIT_AS`, `RLIMIT_DATA` and `RLIMIT_RSS` (observed); the runner records `"RLIMIT_AS not applied: …"` in `limit_notes` | enforced (`MemoryError` in the child; asserted only on Linux in CI) |
| `max_rss_bytes` | poll `ps -o rss=` of the child (POSIX only; a `tasklist` parser for Windows exists but the Windows runner does not poll it yet) every ≥ 0.1 s, kill group when exceeded | works (test: 400 MiB touch killed with 100 MiB limit) | works |
| `timeout_s` | parent wall clock, process-group kill | works (grandchild verified dead; also while stdin is blocked) | works |
| tree cleanup on normal exit | `killpg(SIGKILL)` before reaping the leader | works (grandchild verified dead) | by POSIX semantics |

Caveats: the RSS watchdog samples only the direct child and can overshoot between samples;
`preexec_fn` is not safe with threads that hold locks in the parent at fork time (CPython
documents this); it only calls `setrlimit` and `os.write`.

## Tests
`tests/test_solvers_framework.py` (18 tests): manifest completeness, registry laziness
(fresh interpreter: `aerosandbox` not imported by listing), domain checks, `execute` with a
subprocess adapter (work dir under the project, provenance, JSON round trip, unavailable /
timeout / cancel mapping), process-group kill incl. grandchild and SIGKILL escalation, CPU
limit, the platform-specific RLIMIT_AS behaviour, the RSS watchdog, tools-dir discovery.

## Limitations
* No process pool yet: the graph engine (T04) decides parallelism; adapters are re-entrant
  (no global state besides the lazily-built default registry).
* Real subprocess adapters: AVL and XFOIL ([avl-xfoil.md](avl-xfoil.md)).
* Windows branch of `run_subprocess` untested on Windows; no Job-Object CPU/memory limits.
