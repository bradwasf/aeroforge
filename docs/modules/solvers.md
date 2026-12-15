# Module: `aeroforge.solvers` — solver adapter framework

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
minutes, hours), `validation_status` (a `ValidationStatus` value),
`known_limitations`, `homepage`, `version_source`. Version detection is in
`detect()` (`importlib.metadata` for packages; for executables, by running the binary and parsing its banner — AVL, XFOIL).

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
  apply while the child is not reading), polls every 50 ms, and on timeout/cancel/RSS excess sends
  `SIGTERM` to the **process group**, then `SIGKILL` after `kill_grace_s`. On **every** exit
  path, including a normal exit of the leader, whatever is left in the group is killed with
  `SIGKILL` before the leader is reaped. Leader exit is detected with
  `waitid(WEXITED | WNOHANG | WNOWAIT)`, which leaves the zombie in place, so the group ID
  cannot be recycled before `killpg` (POSIX forbids reusing a PID that is still a process-group
  ID). Processes that leave the group themselves (`setsid`) are not tracked. It returns a
  `SubprocessResult` (return code, outputs, wall time, `timed_out`, `cancelled`,
  `rss_exceeded`, `limit_notes`); mapping to exceptions is the adapter's choice.
* **Bounded output** (`output_limit=OutputLimit(max_bytes, head_bytes, tail_bytes, stop_on)`,
  issue #235): stdout is read from a pipe as the child writes it, instead of being captured to
  `stdout.txt`. The runner keeps the first `head_bytes` and the last `tail_bytes` (1 MiB each by
  default) and only counts the rest (`stdout_bytes`), so memory and disk stay bounded whatever
  the child writes. It stops the child past `max_bytes` (the byte budget), or when `stop_on`,
  called with each complete line, returns True. Reading ends at the stop; the child is then
  terminated like on a timeout. The stop is reported in `output_stop` (`"max_bytes"` or
  `"stop_on"`), not raised. The XFOIL adapter uses it; the AVL adapter does not.
* **Windows**: the child is created with `CREATE_NEW_PROCESS_GROUP` and
  assigned to a Job Object with `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`; `TerminateJobObject` runs
  on every exit path, so the tree is killed, and only processes started by the runner are in
  the job. `cpu_seconds` becomes the job's `PerProcessUserTimeLimit` (user time only),
  `address_space_bytes` its `ProcessMemoryLimit` (committed memory), and `max_rss_bytes` uses
  the psutil process-tree watchdog (working sets). On timeout or cancellation the process group
  gets `CTRL_BREAK_EVENT` and `kill_grace_s` before the job is terminated. A process the child
  spawns in the instant before `AssignProcessToJobObject` would escape (a known gap).

### Resource limits
Linux behaviour follows POSIX `setrlimit`.

| Limit | Mechanism | macOS | Linux |
|---|---|---|---|
| `cpu_seconds` | `RLIMIT_CPU` in `preexec_fn` (hard limit one second above the soft one, so the kill is `SIGXCPU` on Linux too) | enforced (`SIGXCPU`) for **user time only**: system time is not counted | enforced (`SIGXCPU`; user + system time) |
| `address_space_bytes` | `RLIMIT_AS` in `preexec_fn` | **not available**: `setrlimit` raises `ValueError('current limit exceeds maximum limit')` for `RLIMIT_AS`, `RLIMIT_DATA` and `RLIMIT_RSS`; the runner records `"RLIMIT_AS not applied: …"` in `limit_notes` | enforced (`MemoryError` in the child) |
| `max_rss_bytes` | psutil process-tree watchdog (`TreeMonitor`, descendants that left the group included) every ≥ 0.1 s, kill group when exceeded; without psutil, `ps -o rss=` (`tasklist` on Windows) of the direct child | applied | applied |
| `timeout_s` | parent wall clock, process-group kill (also while stdin is blocked) | applied | applied |
| tree cleanup on normal exit | `killpg(SIGKILL)` before reaping the leader | applied | applied |

Caveats: the RSS watchdog samples periodically and can overshoot between samples (without psutil it sees only the direct child);
`preexec_fn` is not safe with threads that hold locks in the parent at fork time (CPython
documents this); it only calls `setrlimit` and `os.write`.

## Limitations
* No process pool yet: the graph engine (T04) decides parallelism; adapters are re-entrant
  (no global state besides the lazily-built default registry).
* Real subprocess adapters: AVL and XFOIL ([avl-xfoil.md](avl-xfoil.md)).
* No AVL or XFOIL build for Windows exists yet
  ([#169](https://github.com/bradwasf/aeroforge/issues/169)).
