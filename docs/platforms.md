# Platforms: Windows portability (issue #25)

AeroForge targets Windows, macOS and Linux. AeroForge is developed and tested on macOS (arm64),
and Linux runs in containers. Windows x64 and Windows arm64 are tested on GitHub-hosted runners
by `.github/workflows/windows-tests.yml` (below); there is no Windows desktop machine. This page
lists every POSIX-only API in the Python runtime (`python/aeroforge`) and in the Python the
desktop shell launches. For each one it gives the Windows counterpart, and it ends with the
Windows test plan.

## Status

| Part | Status |
|---|---|
| `import aeroforge` and every module, on Windows | **tested on Windows x64 and arm64** (runs 49051220216, 49197995476): every module imports natively (`test_every_module_imports_natively`); also checked by simulation on POSIX (`tests/test_windows_portability.py`) |
| File locks, Windows branch (`msvcrt.locking`, `aeroforge.portable.locks`) | **tested on Windows x64 and arm64** (runs 49051220216, 49197995476): exclusion between processes, a blocking lock waiting past `LK_LOCK`'s 10 s give-up, release by a killed holder |
| Job Objects (`WinJob`, `open_tree_job`, `aeroforge.portable.limits`) | **tested on Windows x64 and arm64** (runs 49051220216, 49197995476): kill-on-close, accounting, `ActiveProcessLimit`, `JobMemoryLimit`, both user-time limits, a `multiprocessing` process; `ProcessMemoryLimit` through the solver runner (run 49197995476, `test_run_subprocess_address_space_limit_platform_behaviour`). The job-time exit status is `STATUS_QUOTA_EXCEEDED` (0xC0000044), not the documented 1816: **fixed** (below) |
| Node CPU accounting through the job (#90) | **tested on Windows x64 and arm64** (runs 49051220216, 49197995476): short-lived descendants counted, the job backstop when sampling is too slow. A node process that died was reported as `BrokenPipeError`: **fixed** (below) |
| Solver runner on Windows (`aeroforge.solvers.execution`) | **tested on Windows x64 and arm64** (runs 49051220216, 49197995476): the timeout kills a grandchild; the CPU limit works through the job. In run 49197995476 also: the committed-memory limit fails a 400 MiB allocation under 128 MiB, the psutil resident-set watchdog kills a 400 MiB child under 100 MiB, cancellation, stdin delivery, and no grandchild left after a normal exit (`tests/test_solvers_framework.py`, `tests/verify_aero_framework.py`). No real solver ran (none is built for Windows) |
| Desktop paths: parent watch | **tested on Windows x64 and arm64** (runs 49051220216, 49197995476): the service started with `--exit-with-parent-pipe` stops when its stdin pipe closes and when its parent dies with the pipe still open. It used to **hang at start-up** on Windows (a read blocked on the stdin pipe stalled `import numpy`): **fixed** (below) |
| Desktop paths: UI-directory pinning | **tested on Windows x64 and arm64** (runs 49051220216, 49197995476): `pin_ui_dir` runs (the directory checks themselves are POSIX-only) |
| Desktop paths: token file, launch link | the launch link went into `NUL` instead of its owner-only file when stdout was `DEVNULL` (`isatty()` is true for `NUL`): **fixed** and tested on Windows x64 and arm64 (`test_the_null_device_is_not_a_terminal`, `test_a_null_stdin_is_not_a_terminal`). Token-file and launch-link clean-up when the service's stdin pipe closes: **tested on Windows x64 and arm64** (run 49197995476, `test_server_exits_and_cleans_up_when_its_stdin_closes`: the server writes both files, its stdin is closed, it exits with status 0 and leaves no state file); also when its parent dies with the pipe still open (`test_server_exits_when_its_parent_dies_even_with_the_pipe_open`). The test closes the pipe itself; the desktop shell closing it is untested (next row) |
| Desktop shell (Tauri) on Windows | **untested on Windows**: no desktop build, installer or GUI session runs on the hosted runners |
| Solvers (AVL, XFOIL) on Windows | **not available**: no Windows builds are bundled yet; users can build them in MSYS2 (`docs/install/solvers.md`) |

"Tested on Windows x64 and arm64 (runs 49051220216, 49197995476)" means the named tests passed
in the Windows-only and portable-code gates of `scripts/windows/run_tests.ps1` on GitHub-hosted
runners: first on x64 in run 49051220216, then on x64 and arm64 in run 49197995476 (both gates
and the whole suite, "Windows test status (2026-12-13)" below). Run 49051220216 was on a
`windows-latest` runner: Windows
Server 2025 Datacenter, build 26100, AMD64, 2 logical CPUs, runner image `win25-vs2026`
version 20261207.335.1, Python 3.13.17, Rust 1.100.1, at commit 05ff8fe (workflow run
49051220216). The same gates also passed on Windows arm64 (`windows-11-arm`): Windows 11
Enterprise build 26200, ARM64, 4 logical CPUs, runner image `win11-vs2026-arm64` version
20261207.238.1, native Python 3.13.17 (`win-arm64`), Rust 1.100.1 building the extension for
`aarch64-pc-windows-msvc`, at commit 711dff3 (workflow run 49102510074), without the optional
extras that have no arm64 build ("Windows arm64" below). **Untested**: Windows 10, Windows 11
Home and Pro desktop sessions, the desktop shell, and anything no Windows test exercises
(listed below). "Untested on Windows" means the code is written to the Microsoft documentation
and checked on POSIX through its pure parts only.

## Windows test status (2026-12-13)

Run [49197995476](https://github.com/bradwasf/aeroforge/actions/runs/49197995476) of
`.github/workflows/windows-tests.yml`, at commit 67f90e2 (2026-12-14 02:22 UTC), on two
GitHub-hosted runners: x64 (Windows Server 2025 Datacenter build 26100, 4 logical CPUs) and
arm64 (Windows 11 Enterprise build 26200, 4 logical CPUs), Python 3.13.17, Rust 1.100.1.
Counts are from the run's JUnit reports:

| Step | x64 | arm64 |
|---|---|---|
| Gate: Windows-only tests (`tests/test_windows_only.py`) | 22 passed, 0 skipped | 22 passed, 0 skipped |
| Gate: portable-code tests | 72 passed, 19 skipped (POSIX-only) | 72 passed, 19 skipped |
| Gate: result-store sharing (#163) | 94 passed, 2 skipped | 94 passed, 2 skipped |
| Gate: component-store sharing (#160, #161) | 88 passed, 2 skipped | 88 passed, 2 skipped |
| Report: whole suite (`-m "not slow and not network"`, three shards) | 14,527 passed, 1,399 skipped, 0 failed, 0 errors | 13,506 passed, 1,620 skipped, 0 failed, 0 errors |

The arm64 suite skips more because the extras without a `win_arm64` build are not installed
there ("Windows arm64" below). A label in this repository says "tested on Windows" only for a
code path a test named next to it exercised and passed in such a run.

Still **untested on Windows**, because no Windows test exercises it:

* the desktop shell (Tauri): no desktop build, NSIS installer or GUI session runs on the
  hosted runners, so neither the shell's start and stop of the service nor its updater has run;
* Windows 10, and Windows 11 Home and Pro desktop sessions (the runners are Windows Server 2025
  Datacenter and Windows 11 Enterprise virtual machines);
* the end of limited nodes when the service itself is killed (`TerminateProcess`): that closing
  a job handle ends the node's whole tree is tested (`test_kill_on_close_ends_the_whole_tree`),
  that the system closes those handles when the service dies is not;
* two running service instances on one home (the home-lock refusal is tested in one process,
  `test_home_lock_robust.py::test_a_second_holder_is_refused_and_the_lock_ends_with_its_holder`,
  and `msvcrt` exclusion between processes in `test_windows_only.py`);
* AVL and XFOIL on Windows: no Windows builds exist and the build scripts have not run in MSYS2
  ([#169](https://github.com/bradwasf/aeroforge/issues/169)); the suite runs with no solver;
* the Windows CFD builds (SU2 and the other CFD components;
  `docs/modules/airfoil-cfd-builds.md`);
* on Windows arm64 only: the AeroSandbox and NeuralFoil adapters, B-rep/STEP export, Parquet
  export and the JSBSim and AeroSandbox oracles (their extras are not installed; they ran on
  x64);
* in the solver runner: the `tasklist` resident-set fallback without psutil, whether a console
  child ends on `CTRL_BREAK_EVENT` within the grace period (the timeout tests check that the
  tree ends, not which step ended it), and a child that survives `TerminateJobObject`
  (reported in `limit_notes`);
* code reached only by tests that skip on Windows: symlinks (they need Developer Mode or a
  privilege), POSIX modes, FIFOs and signals.

## Audit: POSIX-only APIs

Lines are as of this change. Action: **guarded** means a POSIX-only branch was already behind a
platform check; **portable** means there is a Windows implementation; **fixed** means it was
changed here.

| file:line | POSIX API | Windows counterpart | Action |
|---|---|---|---|
| `portable/locks.py:34`, `:38` | `fcntl.flock(LOCK_EX[\|LOCK_NB])` | `msvcrt.locking` on byte 0; `LK_NBLCK`, and `LK_LOCK` retried past its ~10 s give-up | portable (tested on Windows x64) |
| `project/fsutil.py:61` | `import fcntl` (project lock) | `msvcrt` through `aeroforge.portable.locks` | guarded (`try/except ImportError`) |
| `service/home_lock.py:104`, `:115` | a second `flock` on the home directory itself (`open` of a directory), `os.set_inheritable` | the lock file alone (directories cannot be opened as files; handles are not inherited unless asked) | guarded |
| `components/store.py:93` | directory `fsync` | not possible on Windows; skipped | guarded |
| `project/fsutil.py:144` | `O_NOFOLLOW` | `os.path.islink` check before `open` (racy, documented) | guarded |
| `project/fsutil.py:94` | `rename` over an open file | `ERROR_SHARING_VIOLATION` retries (`retry_sharing`) | portable |
| `portable/limits.py:185` | `resource.setrlimit(RLIMIT_CPU/RLIMIT_AS)` | Job Object `PerProcessUserTimeLimit` / `ProcessMemoryLimit` | portable (tested on Windows x64); `resource` imported only inside the POSIX function |
| `portable/limits.py` (`peak_rss_bytes`) | `getrusage(RUSAGE_SELF).ru_maxrss` (own peak resident set) | peak working set, `PeakWorkingSetSize` of `K32GetProcessMemoryInfo` | portable (tested on Windows x64 and arm64, `test_portable_limits.py`); the geometry-import safety tests' child probes measure with it |
| `solvers/execution.py:476` | `preexec_fn` (rlimits between `fork` and `exec`) | Job Object assigned after `CreateProcess` | portable: the Windows runner (`:454`) never passes `preexec_fn` |
| `solvers/execution.py:475`, `:383` | `start_new_session=True`, `os.killpg(SIGTERM→SIGKILL)` | `CREATE_NEW_PROCESS_GROUP`, `CTRL_BREAK_EVENT`, `TerminateJobObject` | portable (timeout path tested on Windows x64) |
| `solvers/execution.py:365` | `os.waitid(WNOWAIT)` (leader not reaped) | not needed: a job handle cannot hit a recycled PID | POSIX-only branch |
| `solvers/execution.py:334` | `ps -o rss=` (watchdog without psutil) | `tasklist /FO CSV` (`:325`) | portable |
| `graph/engine.py:794`, `:828` | `RLIMIT_CPU` backstop in the node process; `getrusage(RUSAGE_CHILDREN)` | the node process joins a kill-on-close Job Object (`:894`); the job-wide user-time limit is the backstop, and job accounting replaces `RUSAGE_CHILDREN` | **fixed** (#90): portable, tested on Windows x64 |
| `graph/engine.py:964` | exit status `-SIGXCPU` | exit status `STATUS_QUOTA_EXCEEDED` (0xC0000044, observed) or `ERROR_NOT_ENOUGH_QUOTA` (1816, documented) from the job time limit (`portable/limits.py`, `JOB_TIME_EXIT_STATUSES`) | **fixed**: portable, tested on Windows x64 (it expected 1816 only) |
| `graph/engine.py` (`_pipe_ready`) | `Connection.poll` true at end-of-file | `PipeConnection.poll` raises `BrokenPipeError` (`PeekNamedPipe`) | **fixed**: treated as end-of-file; tested on Windows x64 |
| `graph/node.py` (`_stdlib_dirs`) | the stdlib's extension modules under `lib-dynload` | `<prefix>\DLLs` | **fixed**: they were keyed as project binaries; tested on Windows x64 |
| `graph/node.py` (`_interpreter_files`) | `libpython` (`LDLIBRARY`) | the DLLs CPython ships next to its executable, by name (`python3.dll`, `python3XX.dll`, `vcruntime140*.dll`) | **fixed**: the C runtime the interpreter ships was keyed as a linked project library of every MSVC-built extension; tested on Windows x64 and arm64 (`test_windows_only.py`, `test_graph_fix7.py` R7-4, `test_graph_pe_identity.py`) |
| `graph/node.py` (`_resolve_linked`) | dyld/glibc candidates, two loaded copies ambiguous | loaded modules of the import's base name, two ambiguous | **fixed**: `GetModuleHandleW` returned either of two modules sharing a base name; tested on Windows x64 and arm64 (`test_graph_fix7.py` R7-4) |
| `graph/_native.py` (`_pe_id_in_memory`) | loaded image vs file: Mach-O `LC_UUID`, ELF build-id or the mapped file's device and inode | the mapped file's volume and file ID (NTFS or ReFS), then a digest of everything the file maps; the code compared with memory at load address 0 | **fixed**: the header alone missed a rebuild within one second (a stale result); tested on Windows x64 and arm64 (`test_graph_pe_identity.py`, the graph-key suites with MSVC-built fixtures) |
| `graph/engine.py:881` | `fork` start method | `spawn` everywhere (already) | portable |
| `portable/limits.py:397` | `os.kill(pid, SIGKILL)` without psutil | `os.kill(pid, 1)` = `TerminateProcess` | portable |
| `server/parent_watch.py:53` | `os.getppid()` changes when the parent dies | `OpenProcess(SYNCHRONIZE)` + `WaitForSingleObject` on the parent | portable (tested on Windows x64) |
| `server/parent_watch.py` (`_win_pipe_until_eof`) | a thread blocked in `read` on the stdin pipe | `PeekNamedPipe` polling: a synchronous `ReadFile` waiting on the pipe holds its file object's lock, and the main thread hung in `import numpy` (a DLL's C runtime calls `GetFileType` on stdin) | **fixed**: tested on Windows x64 |
| `server/cli.py` (`_is_terminal`) | `isatty()` | `GetConsoleMode` (`isatty()` is true for `NUL`) | **fixed**: tested on Windows x64 |
| `server/parent_watch.py:221`, `:225` | the reaper (`pass_fds`, `SIGKILL`; DV-28) | none: `start_reaper` returns `None` on Windows. Limited nodes are now in kill-on-close jobs that die with the service | POSIX-only (documented gap) |
| `server/uitree.py:119` | `os.getuid()` in `_me()` | placeholder principal; the UI-directory checks do not run on Windows (`POSIX` flag, `:91`) | **fixed**: `pin_ui_dir` called it before its Windows early return, so `aeroforge.server.cli --ui-dir` (how the desktop shell starts the service) raised `AttributeError` on Windows |
| `server/uitree.py:287` | `os.getegid()`, POSIX ACL xattrs | not applicable | guarded (Linux only) |
| `server/security.py:362` | token file owner and mode `0600` check | skipped on Windows; the file sits in the per-user profile | guarded |
| `server/security.py:184`, `:190` | `chmod 0700` on the state directory, mode check of the new token file | skipped on Windows; the file sits in the per-user profile | guarded |
| `server/cli.py:97` | `SO_REUSEADDR` | `SO_EXCLUSIVEADDRUSE` | portable |
| `ai/shellenv.py:74` | `pwd.getpwuid(os.getuid())` | not reached: Windows reads `PATH` from the registry (`:251`) | guarded (`ImportError` caught) |
| `ai/shellenv.py:143`, `:163`, `:112` | login shell `-ilc`, `setsid`, `killpg`, `2>/dev/null` in a POSIX shell | not reached on Windows (`:251` returns first) | POSIX-only branch |
| `ai/procs.py:70`, `:172`, `:181` | `start_new_session`, `os.killpg`, `ps -A` | `CREATE_NEW_PROCESS_GROUP`, `taskkill /T /F` | portable |
| `ai/probe.py:186`, `:213` | `start_new_session`, `os.killpg` | `CREATE_NEW_PROCESS_GROUP`, `taskkill /T /F` | portable |
| `ai/probe.py` (`launch_argv`), used by `ai/procs.py` and `run_capture` | `exec` of the resolved file with the argument vector as given | a `.cmd`/`.bat` is run by `cmd.exe`, which re-parses the arguments (Python quotes them for the C runtime only): an npm Node shim is started as `node <script>`, any other batch file only with arguments `cmd.exe` leaves alone, else refused | **fixed**: `tests/test_ai_batch_launch.py` (real batch files on Windows) |
| `ai/bridge.py:239`, `worker/client.py:65` | permission bits `& 0o077` | skipped on Windows | guarded |
| `ai/assistant.py:425` | `chmod 0700` | read-only bit only; harmless | guarded by semantics |
| `components/publish.py:57`, `components/archive.py:293` | executable bit | ignored on Windows | guarded |
| `project/datastore.py:394` | `os.symlink` (restoring a backup that recorded symlinks) | needs Developer Mode or `SeCreateSymbolicLinkPrivilege`; fails with `OSError` otherwise | POSIX-only in practice: AeroForge never creates symlinks in a home; a restore of a home that had them fails loudly on Windows |
| `graph/_native.py:862` | `dl_iterate_phdr`, `os.sysconf` | `GetModuleHandleExW`/`GetModuleFileNameW` path (`:183`) | guarded (Linux only) |
| `cli.py:117`, `io/safety.py:152`, … | `O_NOFOLLOW`, `O_NONBLOCK` | `getattr(os, …, 0)` | guarded |

Searched for and **not found** in `python/aeroforge`: `os.fork`, `os.setsid` (outside tests),
`pty`, `termios`, `select` on pipes, `SIGCHLD` handlers, `signal.alarm`/`setitimer`,
`shell=True`, hard-coded `/tmp` paths, `:` as a path-list separator outside
platform-checked code, `AF_UNIX` sockets.

### Desktop shell (Rust)

The shell (`desktop/src-tauri/src/service.rs`) launches `python -I -B -m` for
`aeroforge.project.datastore`, `aeroforge.server.cli` and `aeroforge.components`, all with
`CREATE_NO_WINDOW` on Windows. It stops the service by closing its stdin pipe (every platform),
plus `kill -TERM` on POSIX, then `Child::kill` (`TerminateProcess`) after `STOP_GRACE`. On
Windows, `TerminateProcess` of the service does not end the processes it started. Node
processes with limits are now in kill-on-close jobs, so they end when the service's handles
close. Solver subprocesses of thread-executor nodes are in the solver runner's own
kill-on-close jobs, which close with the service too. Untested on Windows: no desktop build
runs on the hosted runners. Of the parts, closing a job handle ending the whole tree is tested
(`test_kill_on_close_ends_the_whole_tree`), and so is the service stopping when its stdin pipe
closes (`test_server_exits_and_cleans_up_when_its_stdin_closes`); the shell itself, and the
service being ended with `TerminateProcess`, are not.

## Windows Job Objects: semantics and differences

`WinJob` (ctypes, `kernel32`) creates a job with `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`. It can
also set:

| Option | Job Object field | POSIX counterpart | Used by |
|---|---|---|---|
| `cpu_seconds` | `PerProcessUserTimeLimit` (user time of each process) | `RLIMIT_CPU` | the solver runner |
| `memory_bytes` | `ProcessMemoryLimit` (**committed** memory per process) | `RLIMIT_AS` (address space; refused on macOS) | the solver runner |
| `job_cpu_seconds` / `set_job_cpu_limit` | `PerJobUserTimeLimit` (user time of the whole job, terminated processes included; counted from when it is set) | `RLIMIT_CPU` on the node process, set at its own CPU time + limit + 1 s | the engine (node backstop) |
| `job_memory_bytes` | `JobMemoryLimit` (committed memory of all processes together) | none | available, not used by default (below) |
| `active_processes` | `ActiveProcessLimit` | none (`RLIMIT_NPROC` is per user, not per tree) | available, not used by default |

Where the semantics differ:

* **CPU accounting is stronger on Windows.** The job's `TotalUserTime + TotalKernelTime`
  counts every process ever in the job, including one that started and exited between two
  samples (#90). On POSIX that time counts only through `RUSAGE_CHILDREN` reports. It is the
  third lower bound of `TreeMonitor` (`job=`), so the measured CPU time can only be larger
  than without a job. A process the node starts in the few milliseconds between
  `CreateProcess` and `AssignProcessToJobObject` is outside the job: the same gap the solver
  runner documents.
* **The backstop counts user time of the whole tree** (`PerJobUserTimeLimit`). POSIX
  `RLIMIT_CPU` counts the node process alone: user + system on Linux, user only on macOS.
  On Windows the backstop ends every process in the job with exit status
  `STATUS_QUOTA_EXCEEDED` (0xC0000044; observed on Windows Server 2025, run 49051220216); the
  Microsoft documentation gives its Win32 code, `ERROR_NOT_ENOUGH_QUOTA` (1816), and both
  are accepted. The engine
  reports that as `ResourceLimitExceeded` with mechanism `Job Object PerJobUserTimeLimit`.
  On POSIX the counterpart is `-SIGXCPU` and `RLIMIT_CPU (SIGXCPU)`. The primary enforcement
  stays the psutil sampler on every platform.
* **The node memory limit stays the psutil resident-set sampler** on every platform.
  `JobMemoryLimit` counts *committed* memory, and Windows commits at allocation. A NumPy array
  that is allocated but never touched would count on Windows and not on POSIX. Making it a
  default would change what the limit means, so it is not applied to nodes. It is available
  for callers that want a commit limit.
* **No active-process limit is applied** to nodes or solvers, because there is no POSIX
  counterpart in the engine. It is available.
* **Nested jobs** need Windows 8 / Server 2012 or later. The solver runner's job inside a
  node's job is a child job: the node job's accounting includes it, and closing either one
  ends its processes. The Windows floor in `desktop/platform-minimums.json` (10.0) is above
  Windows 8.

Sources (Microsoft Learn, retrieved 2026-12-12):
[JOBOBJECT_BASIC_LIMIT_INFORMATION](https://learn.microsoft.com/en-us/windows/win32/api/winnt/ns-winnt-jobobject_basic_limit_information),
[JOBOBJECT_EXTENDED_LIMIT_INFORMATION](https://learn.microsoft.com/en-us/windows/win32/api/winnt/ns-winnt-jobobject_extended_limit_information),
[JOBOBJECT_BASIC_ACCOUNTING_INFORMATION](https://learn.microsoft.com/en-us/windows/win32/api/winnt/ns-winnt-jobobject_basic_accounting_information),
[IO_COUNTERS](https://learn.microsoft.com/en-us/windows/win32/api/winnt/ns-winnt-io_counters),
[JOBOBJECT_END_OF_JOB_TIME_INFORMATION](https://learn.microsoft.com/en-us/windows/win32/api/winnt/ns-winnt-jobobject_end_of_job_time_information),
[AssignProcessToJobObject](https://learn.microsoft.com/en-us/windows/win32/api/jobapi2/nf-jobapi2-assignprocesstojobobject),
[Nested jobs](https://learn.microsoft.com/en-us/windows/win32/procthread/nested-jobs).

## Scripts a Windows user needs

| Script | Who runs it | On Windows |
|---|---|---|
| `scripts/build_xfoil.sh`, `scripts/build_avl.sh` | users who want XFOIL/AVL | run in the MSYS2 UCRT64 shell, which the Fortran toolchain needs anyway (`docs/install/solvers.md`); no port needed |
| `scripts/check.sh`, `scripts/generate_sbom.sh`, `scripts/release.sh`, `scripts/release/*.sh`, `scripts/build_su2.sh`, `scripts/build_construct2d.sh`, `scripts/build_naca456.sh` | developers, release | not ported (developer and release gates; macOS/Linux only) |

The desktop app calls no shell script at run time. It runs the bundled Python with `-m`, so
no Python port of a `.sh` file is needed.

## Windows test plan

**On GitHub-hosted runners (Windows x64).** `.github/workflows/windows-tests.yml` runs
`scripts/windows/run_tests.ps1` on `windows-latest`. GitHub Actions is used for this workflow
only; it is read-only (`permissions: contents: read`), uses no secrets,
pins every action to a commit SHA and uploads only the test logs and JUnit XML (kept 14 days).
It runs when a branch named `windows-ci/**` is pushed (the workflow file of that commit runs,
no merge needed), or by hand once the file is on `main`:

```sh
git push origin HEAD:refs/heads/windows-ci/<topic>          # gates + step-4 report
gh workflow run windows-tests.yml --ref <branch> -f suite=false   # gates only
```

A push whose head commit message contains `[windows-ci skip-suite]` runs the gates only. The
`gates` job runs steps 0-3 and decides the run's conclusion. The `suite` job runs step 4 in
three shards of test files (`-SuiteOnly -SuiteShard k/3 -SuiteWorkers <CPUs>`, about 30 min
each on the 2-vCPU runner); it is `continue-on-error`, a report. A full run is about 100 job
minutes, the gates alone about 5. Both jobs run on x64 (`windows-latest`) and arm64
(`windows-11-arm`) standard runners, which are free for public repositories. 32-bit Windows
(x86) is not supported.

**On a Windows machine.** The same script runs in a Windows 10 22H2 or Windows 11 machine or
VM (x86_64 or arm64) that the maintainer provides. No AeroForge task creates, downloads or
starts a VM or a Windows image.

Prerequisites, installed per user:

* Git for Windows; `uv` (docs.astral.sh/uv); Rust through rustup (the channel in
  `rust-toolchain.toml` installs on first use); the MSVC C++ build tools (for the Rust
  extension and any sdist). The hosted runner image has all of them but `uv`, which the
  workflow installs.
* For the step-4 report: Node.js 22 or later with npm (`web/package.json` "engines"). The
  script installs the web dependencies with `npm ci` from `web/package-lock.json` into
  `web/node_modules`; the C18 live checks start a real Vite dev server. The workflow installs
  Node.js 24, the version the release workflow builds with.
* No AI-agent CLI on `PATH` (the suite's agent-CLI sentinels are POSIX shell scripts and do not
  shadow `.exe`/`.cmd` files on Windows).
* No AVL or XFOIL. The script points `AEROFORGE_TOOLS_DIR` at an empty folder.

Run, in a clean checkout of the branch under test:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\windows\run_tests.ps1
```

`scripts/windows/run_tests.ps1` records the machine, runs `uv sync --locked --all-extras
--all-groups` (on arm64 without the extras and groups listed under "Windows arm64" below), and
then runs:

1. **Gate: the Windows-only tests** (`pytest -m windows_only`, `tests/test_windows_only.py`).
   It fails if any test fails, errors or is **skipped**, or if fewer than 16 ran. Elsewhere
   these tests are skipped, and the reason names this plan (`-ra` prints it). The checks:
   * every module imports natively;
   * kill-on-close ends a grandchild;
   * job accounting counts 20 children of 0.1 s that all exited (≥ 1.8 s, ≥ 21 processes);
   * `ActiveProcessLimit=1` refuses a second process;
   * `JobMemoryLimit=256 MiB` fails a 512 MiB allocation with `MemoryError`;
   * `PerProcessUserTimeLimit=1 s` ends a busy child;
   * `PerJobUserTimeLimit=1 s` ends one with exit status `STATUS_QUOTA_EXCEEDED` or 1816;
   * `open_tree_job` handles a `multiprocessing` process;
   * an `msvcrt` lock excludes another process, a blocking `lock()` waits past `LK_LOCK`'s
     10 s give-up (10 s < wait < 40 s), and a killed holder releases the lock;
   * the solver runner's timeout kills a grandchild, and its CPU limit works through the job;
   * a node's CPU limit counts 30 short-lived children with sampling every 0.5 s
     (1.0 s < measured < 3.0 s);
   * the job backstop stops a node when sampling is too slow;
   * UI-directory pinning runs;
   * graph keys: the DLLs next to the interpreter are its own, and every loaded image has the
     identity of its file;
   * component store with files in use: a replace waits for a reader to close the file, a
     remove refuses a component with a file open, removing a running component defers
     deleting its program, and so does a garbage collection of a running version, until a
     later one empties the trash.
2. **Gate: the portable-code tests** that also run on POSIX: `test_windows_portability.py`,
   `test_portable_limits.py`, `test_portable_locks.py`, `test_execution_limits.py`,
   `test_parent_watch.py`; and the tests of files one process replaces while others read
   them (#163): `test_result_store_sharing.py`, `test_checkpoint.py`,
   `test_home_lock_heartbeat.py` and `test_graph.py::test_concurrent_engines_share_a_project_store`.
3. **Report: the whole suite** (`pytest -m "not slow and not network"`). Many tests assume
   POSIX (`os.setsid`, signals, shell scripts) and are not marked yet. Their failures are
   listed for triage and make the exit code non-zero, but they are not part of this gate.

First hosted results (run 49051220216, commit 05ff8fe): both gates passed (16 of 16
Windows-only tests, none skipped; 82 portable-code tests, 0 failures, 19 POSIX-only skips).
The step-4 report: about 12,600 passed and about 710 failed or errored out of 14,509. Most
failures are tests that assume POSIX: they build C extensions with `cc -shared -fPIC`, run
fake agents, solvers or compilers that are POSIX shell scripts, use `resource`, `mkfifo`,
`os.getuid`, `signal.SIGKILL`/`SIGHUP` or `termios` (10 test modules fail at import), expect
`terminate()` to be a graceful SIGTERM, or compare paths with `/`. About 45 come from the
CRLF checkout (`* text=auto` with Git for Windows' `core.autocrlf=true`: hash-pinned text
files differ, and test helpers write logs in text mode). A few tests that pin numerical
results to the macOS values fail, or pass, depending on the runner. None of these is marked
yet; the five product bugs the gates found are fixed (status table and audit above).

A session on a Windows desktop must also check, by hand (the hosted runner cannot):

* the desktop shell starts the bundled service, and closing the shell stops it (pipe EOF)
  without leaving `python.exe` or solver processes behind;
* `TerminateProcess` of the service (Task Manager, "End task") also ends running limited
  nodes (their kill-on-close jobs close);
* two service instances on one home: the second is refused (`msvcrt` home lock).

Results of such a session go into `validation/reports/execution.md` (machine, commit, the
`summary.txt` lines). Labels change from "untested on Windows" only for what passed.

### Windows arm64

Some optional extras and dependency groups cannot be installed on Windows arm64: a locked
package they pull in has no `win_arm64` wheel on PyPI, and its source distribution cannot be
built on the machine (or there is none). `run_tests.ps1` leaves exactly these out on arm64
(`--all-extras --no-extra ... --all-groups --no-group ...`) and installs everything else:

| Left out | Locked package without a `win_arm64` build | Why it cannot be built |
|---|---|---|
| extra `aero` | `casadi` 3.8.2 (through `aerosandbox`) | wheels for `win_amd64` only; the sdist needs a full CasADi C++ build |
| extra `cad` | `cadquery-ocp` 8.0.1.1.0, `vtk` 9.6.2 | wheels for `win_amd64` only, no sdist |
| extra `io` | `pyarrow` 26.0.1 | wheels for `win_amd64` only; the sdist needs the Arrow C++ libraries |
| group `oracle` | `casadi` 3.8.2 (through `aerosandbox`), `jsbsim` 1.3.3 | wheels for `win_amd64` only |

So on Windows arm64 the AeroSandbox and NeuralFoil solvers (`asb.*`, `neuralfoil`), B-rep/STEP
export (`aeroforge.geometry.cad`), Parquet export and the JSBSim and AeroSandbox oracles are
not available; their tests skip with the reason that the extra is not installed. The required
dependencies all have `win_arm64` wheels, and the `notebooks` group installs: its one package
without a wheel, `turbohtml` (nbconvert's HTML parser), builds from its sdist on the runner in
about a minute. The extension (`aeroforge._core`) builds natively with the Rust toolchain of
`rust-toolchain.toml` for `aarch64-pc-windows-msvc`.

`tests/test_windows_arm64_extras.py` derives the list again from `uv.lock` (each package's
wheel tags, dependency markers evaluated for CPython on Windows arm64) and fails when the script
and the lock disagree: when one of these packages publishes `win_arm64` wheels, its extra goes
back in; when a new dependency has none, the list grows before the install breaks.
