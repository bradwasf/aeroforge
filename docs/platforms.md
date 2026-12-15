# Platforms: Windows portability (issue #25)

AeroForge targets Windows, macOS and Linux. This page lists every POSIX-only API in the Python
runtime (`python/aeroforge`) and in the Python the desktop shell launches. For each one it gives
the Windows counterpart, and it ends with how to run the Windows tests
(`.github/workflows/windows-tests.yml` and `scripts/windows/run_tests.ps1`).

## Audit: POSIX-only APIs

Action: **guarded** means a POSIX-only branch is behind a platform check; **portable** means
there is a Windows implementation; **POSIX-only** means the feature has no Windows counterpart.

| file:line | POSIX API | Windows counterpart | Action |
|---|---|---|---|
| `portable/locks.py:34`, `:38` | `fcntl.flock(LOCK_EX[\|LOCK_NB])` | `msvcrt.locking` on byte 0; `LK_NBLCK`, and `LK_LOCK` retried past its ~10 s give-up | portable |
| `project/fsutil.py:61` | `import fcntl` (project lock) | `msvcrt` through `aeroforge.portable.locks` | guarded (`try/except ImportError`) |
| `service/home_lock.py:104`, `:115` | a second `flock` on the home directory itself (`open` of a directory), `os.set_inheritable` | the lock file alone (directories cannot be opened as files; handles are not inherited unless asked) | guarded |
| `components/store.py:93` | directory `fsync` | not possible on Windows; skipped | guarded |
| `components/store.py` (`pending_index_txns`) | listing `txn/<id>/stage` and checking `commit.json` (`Path.exists`) while a writer deletes the finished transaction: `FileNotFoundError` or `False` | `ERROR_ACCESS_DENIED` (WinError 5) while the path is being deleted (delete pending); waited out with `retry_sharing` until it is gone, a lasting denial raised (#239) | portable |
| `project/fsutil.py:144` | `O_NOFOLLOW` | `os.path.islink` check before `open` (racy, documented) | guarded |
| `project/fsutil.py:94` | `rename` over an open file | `ERROR_SHARING_VIOLATION` retries (`retry_sharing`) | portable |
| `service/paths.py` (`project_dir`) | `Path.resolve` of a project folder compared with that of `projects` | `ntpath.realpath` keeps the `\\?\` prefix when its two lookups of a path fail differently (a `projects` folder created meanwhile by another request), so the prefix is dropped before comparing (#220) | portable |
| `portable/limits.py:185` | `resource.setrlimit(RLIMIT_CPU/RLIMIT_AS)` | Job Object `PerProcessUserTimeLimit` / `ProcessMemoryLimit` | portable; `resource` imported only inside the POSIX function |
| `portable/limits.py` (`peak_rss_bytes`) | `getrusage(RUSAGE_SELF).ru_maxrss` (own peak resident set) | peak working set, `PeakWorkingSetSize` of `K32GetProcessMemoryInfo` | portable; the geometry-import safety tests' child probes measure with it |
| `solvers/execution.py:476` | `preexec_fn` (rlimits between `fork` and `exec`) | Job Object assigned after `CreateProcess` | portable: the Windows runner (`:454`) never passes `preexec_fn` |
| `solvers/execution.py:475`, `:383` | `start_new_session=True`, `os.killpg(SIGTERM→SIGKILL)` | `CREATE_NEW_PROCESS_GROUP`, `CTRL_BREAK_EVENT`, `TerminateJobObject` | portable |
| `solvers/execution.py:365` | `os.waitid(WNOWAIT)` (leader not reaped) | not needed: a job handle cannot hit a recycled PID | POSIX-only branch |
| `solvers/execution.py:334` | `ps -o rss=` (watchdog without psutil) | `tasklist /FO CSV` (`:325`) | portable |
| `solvers/aero/avl.py` (`raise_for_subprocess`) | CPU-time kill reported from the signal (`SIGXCPU`) | no signal: `SubprocessResult.cpu_limit_hit` from the Job Object names `RunLimits.cpu_seconds` | portable |
| `solvers/registry.py` (`remove_work_dir`) | `shutil.rmtree` of `execute`'s temporary work directory | a solver output file another process still holds briefly (`ERROR_SHARING_VIOLATION`) is retried (`retry_sharing`); after a failed run a folder that stays held is logged, and the run's error is raised | portable |
| `graph/engine.py:824`, `:831` | `RLIMIT_CPU` backstop in the node process; `getrusage(RUSAGE_CHILDREN)` | the node process joins a kill-on-close Job Object (`:1130`); the job-wide user-time limit is the backstop, and job accounting replaces `RUSAGE_CHILDREN` | portable (#90) |
| `graph/engine.py:1113` | exit status `-SIGXCPU` | exit status `STATUS_QUOTA_EXCEEDED` (0xC0000044) or `ERROR_NOT_ENOUGH_QUOTA` (1816, documented) from the job time limit (`portable/limits.py`, `JOB_TIME_EXIT_STATUSES`) | portable |
| `graph/engine.py` (`_own_process_group`, `_kill_own_descendants`, `_kill_node_group`) | the node process leads its own session and process group (standard input: the null device); `killpg` of what is left of it on every exit path; descendants and group killed when the engine's process is gone (issue #186) | not needed: every node process is in a kill-on-close Job Object | POSIX-only (`os.name` guard) |
| `graph/engine.py` (`Engine.run`) | cancels its running nodes when the run ends with an exception (issue #186) | the same | portable |
| `project/fsutil.py` (`sweep_stale`, `ProjectLock(wait=False)`) | the staging sweep (issue #206) walks through descriptors (`openat`, `O_NOFOLLOW`, `rmtree(dir_fd=)`); the server's start-up sweep takes each project lock with `LOCK_NB` | paths and `lstat`, links and junctions skipped; `msvcrt.locking(LK_NBLCK)` | portable: runs on both |
| `graph/engine.py` (`_pipe_ready`) | `Connection.poll` true at end-of-file | `PipeConnection.poll` raises `BrokenPipeError` (`PeekNamedPipe`) | portable: treated as end-of-file |
| `graph/node.py` (`_stdlib_dirs`) | the stdlib's extension modules under `lib-dynload` | `<prefix>\DLLs` | portable: keyed as the interpreter's own files, not project binaries |
| `graph/node.py` (`_interpreter_files`) | `libpython` (`LDLIBRARY`) | the DLLs CPython ships next to its executable, by name (`python3.dll`, `python3XX.dll`, `vcruntime140*.dll`) | portable: the C runtime the interpreter ships is keyed as the interpreter's, not as a linked project library of every MSVC-built extension |
| `graph/node.py` (`_resolve_linked`) | dyld/glibc candidates, two loaded copies ambiguous | loaded modules of the import's base name, two ambiguous | portable: two loaded modules sharing a base name are ambiguous (`GetModuleHandleW` would return either) |
| `graph/_native.py` (`_pe_id_in_memory`) | loaded image vs file: Mach-O `LC_UUID`, ELF build-id or the mapped file's device and inode | the mapped file's volume and file ID (NTFS or ReFS), then a digest of everything the file maps | portable: the header alone would miss a rebuild within one second |
| `graph/engine.py:1027` | `fork` start method | `spawn` everywhere (already) | portable |
| `portable/limits.py:397` | `os.kill(pid, SIGKILL)` without psutil | `os.kill(pid, 1)` = `TerminateProcess` | portable |
| `server/parent_watch.py:53` | `os.getppid()` changes when the parent dies | `OpenProcess(SYNCHRONIZE)` + `WaitForSingleObject` on the parent | portable |
| `server/parent_watch.py` (`_win_pipe_until_eof`) | a thread blocked in `read` on the stdin pipe | `PeekNamedPipe` polling: a synchronous `ReadFile` waiting on the pipe holds its file object's lock, and the main thread would hang in `import numpy` (a DLL's C runtime calls `GetFileType` on stdin) | portable |
| `server/cli.py` (`_is_terminal`) | `isatty()` | `GetConsoleMode` (`isatty()` is true for `NUL`) | portable |
| `server/parent_watch.py:221`, `:225` | the reaper (`pass_fds`, `SIGKILL`) | none: `start_reaper` returns `None` on Windows. Limited nodes are now in kill-on-close jobs that die with the service | POSIX-only |
| `server/uitree.py:119` | `os.getuid()` in `_me()` | placeholder principal; the UI-directory checks do not run on Windows (`POSIX` flag, `:91`) | portable: `pin_ui_dir` returns before calling it on Windows |
| `server/uitree.py:287` | `os.getegid()`, POSIX ACL xattrs | not applicable | guarded (Linux only) |
| `server/security.py` (`read_token`) | token file owner and mode `0600` check | owner and DACL check through the open file (`GetSecurityInfo`): no account but the user, the owner, SYSTEM, Administrators (and OWNER RIGHTS) may access it (`portable/winacl.py`, #215) | portable |
| `server/security.py` (`write_token_file`) | `chmod 0700` on the state directory or a directory the call created, write-mode and owner checks of a chosen directory (issue #186), `O_EXCL` mode 0600 file and its mode check | `CreateFileW(CREATE_NEW)` with an owner-only DACL (`O:<user>D:P(A;;FA;;;<user>)`), no reparse point followed; a directory it creates gets an inherited owner-only DACL, an existing one is left as it is (no check of a chosen directory yet); the new file's DACL is checked | portable |
| `server/cli.py:97` | `SO_REUSEADDR` | `SO_EXCLUSIVEADDRUSE` | portable |
| `ai/shellenv.py:74` | `pwd.getpwuid(os.getuid())` | not reached: Windows reads `PATH` from the registry (`:251`) | guarded (`ImportError` caught) |
| `ai/shellenv.py:143`, `:163`, `:112` | login shell `-ilc`, `setsid`, `killpg`, `2>/dev/null` in a POSIX shell | not reached on Windows (`:251` returns first) | POSIX-only branch |
| `ai/procs.py` | `start_new_session`, `os.killpg`, `ps -A` | Start suspended, assign to a kill-on-close Job Object, then resume. If assignment fails, stop the launcher and report the error. Cancellation waits for the job to empty within the grace period. | portable |
| `ai/probe.py:186`, `:213` | `start_new_session`, `os.killpg` | `CREATE_NEW_PROCESS_GROUP`, `taskkill /T /F` | portable |
| `ai/probe.py` (`launch_argv`), used by `ai/procs.py` and `run_capture` | `exec` of the resolved file with the argument vector as given | a `.cmd`/`.bat` is run by `cmd.exe`, which re-parses the arguments (Python quotes them for the C runtime only): an npm Node shim is started as `node <script>`, any other batch file only with arguments `cmd.exe` leaves alone, else refused | portable |
| `ai/bridge.py` (`_Handler._linger_close`) | a refused request (400/401/403/413) answered with its body unread, then closed: a reset can overtake the answer for a large body | the same, and the reset overtook the answer for a 2-byte body (WinError 10053); the handler now half-closes after the answer and drains the rest (at most 2 s, 8 MiB) before closing (#273) | portable |
| `ai/bridge.py` (`read_bridge_file`), `worker/client.py` (`read_token_file`) | permission bits `& 0o077` | the DACL check of `server/security.py` (`read_token`), without the owner requirement (#215) | portable |
| `ai/assistant.py` (bridge file) | `chmod 0700` on the private folder, `O_EXCL` mode 0600 file | the folder from `tempfile.mkdtemp` (CPython restricts it to the user, SYSTEM and Administrators); the file created with an owner-only DACL (`portable/winacl.py`) | portable |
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
kill-on-close jobs, which close with the service too.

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
  `STATUS_QUOTA_EXCEEDED` (0xC0000044); the Microsoft documentation gives its Win32 code,
  `ERROR_NOT_ENOUGH_QUOTA` (1816), and both are accepted. The engine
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
| `scripts/build_xfoil.sh`, `scripts/build_avl.sh` | users who want XFOIL/AVL | run in the MSYS2 shell (UCRT64 on x64, CLANGARM64 with `FC=flang CC=clang` on arm64), which the Fortran toolchain needs anyway (`docs/install/solvers.md`); no port needed. Both run on the Windows test runners (below) |
| `scripts/check.sh`, `scripts/generate_sbom.sh`, `scripts/release.sh`, `scripts/release/*.sh`, `scripts/build_su2.sh`, `scripts/build_construct2d.sh`, `scripts/build_naca456.sh` | developers, release | not ported (developer and release gates; macOS/Linux only) |

The desktop app calls no shell script at run time. It runs the bundled Python with `-m`, so
no Python port of a `.sh` file is needed.

## Windows test plan

**On GitHub-hosted runners (Windows x64).** `.github/workflows/windows-tests.yml` runs
`scripts/windows/run_tests.ps1` on `windows-latest`. GitHub Actions is used for this workflow
only; it is read-only (`permissions: contents: read`), uses no secrets,
pins every action to a commit SHA and uploads only the test logs and JUnit XML (kept 14 days).
For a Python crash in a suite job, the Windows debugger reads the minidump on the
temporary runner. The job log can show the exception code, fault location and native
call sites. Dumps and full debugger output can contain process memory and stay out of
the uploads. A missing module or symbol leaves the diagnosis open (#263).

It runs when a branch named `windows-ci/**` is pushed (the workflow file of that commit runs,
no merge needed), or by hand once the file is on `main`:

```sh
git push origin HEAD:refs/heads/windows-ci/<topic>          # gates + step-4 report
gh workflow run windows-tests.yml --ref <branch> -f suite=false   # gates only
```

Branches named `windows-ci/online-setup-*` also run the [x64 installer smoke test](../tests/windows_online_setup_smoke.py).
It builds an unsigned test package with a throwaway updater key, verifies the download
over local HTTPS and checks the installed runtime. The runner discards all binaries.
Licence findings stay visible in the log and still block release builds.

A head commit containing `[windows-ci skip-suite]` omits the optional report.
The `gates` job runs steps 0-3. Both the gates and any requested installer test must pass. The `suite` job runs step 4 in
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
  `web/node_modules`; some live checks start a real Vite dev server. The workflow installs
  Node.js 24, the version release builds use (`docs/release.md`).
* No AI-agent CLI on `PATH` (the suite's agent-CLI sentinels are POSIX shell scripts and do not
  shadow `.exe`/`.cmd` files on Windows).
* AVL and XFOIL only with `-ToolsDir <folder>` (the workflow passes the `.tools` folder it
  builds, see "AVL and XFOIL on Windows"): the solver tests then run against them and the AVL
  and XFOIL adapter tests are part of the gate. Without it the script points
  `AEROFORGE_TOOLS_DIR` at an empty folder and the solver tests skip.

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
3. **Report: the whole suite** (`pytest -m "not slow and not network"`). Tests that assume
   POSIX (`os.setsid`, signals, shell scripts) can fail here; failures are listed and make the
   exit code non-zero, but they are not part of the gate.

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

### AVL and XFOIL on Windows

The Windows test runs build AVL and XFOIL with the same scripts users run
(`scripts/build_avl.sh`, `scripts/build_xfoil.sh`), from the upstream tarballs those scripts pin
by SHA-256, so the solver tests run on Windows instead of skipping (#169). Each job of
`.github/workflows/windows-tests.yml` restores them from the Actions cache, or builds them in
MSYS2 (`msys2/setup-msys2`, pinned to a commit) and caches them under a key of the build
inputs (the two scripts, `patches/`, the workflow file). `.tools/toolchain.txt` records the
compiler that made them, and the job prints it.

| Runner | MSYS2 environment | Compiler |
|---|---|---|
| x64 (`windows-latest`) | UCRT64 | GNU Fortran 16.2.0 and GCC (MSYS2 packages) |
| arm64 (`windows-11-arm`) | CLANGARM64 | LLVM flang and clang 23.1.5 (MSYS2 has no GNU Fortran for Windows arm64) |

Running the scripts on Windows for the first time showed three things the macOS and Linux
builds never met, now handled in the scripts:

* the AVL 3.52 tarball holds one symbolic link, `src/.#aero.f`, an editor's lock file that
  points nowhere; MSYS2 `tar` cannot create it and stops, so it is left out of the extraction;
* in MSYS2 on Windows arm64 `uname -m` reports the x86_64 MSYS runtime, so `build_xfoil.sh`
  takes the target for the x86-only `-m64` from the C compiler (`-dumpmachine`);
* flang has no `-fallow-argument-mismatch` (it is passed to GNU Fortran only), and, as Fortran
  2018 procedures are recursive, it keeps local arrays on the stack: the flang AVL overflowed
  the 1 MiB default stack of a Windows program (exit status 0xC00000FD), so a flang build for
  Windows links with a 64 MiB stack reserve (`-Wl,--stack`).

`scripts/windows/run_tests.ps1 -ToolsDir .tools` then runs the AVL and XFOIL adapter tests
(`tests/test_solvers_avl.py`, `tests/test_solvers_xfoil.py`) as part of the gate, which fails if
any of them fails or skips for a missing binary, and the step-4 report runs every other solver
test against the same builds. On arm64 the `aero` extra is not installed (above), and called
without `settings['mach']` the AVL adapter takes Mach and dynamic pressure from the AeroSandbox
ISA. So there ten AVL adapter tests skip in the gate (the AVL tests that pass Mach explicitly,
and every XFOIL adapter test, run on both architectures), and step 4 runs with XFOIL only: most
of the other AVL tests need the ISA too, and they skip there as they do without a build.

The flang build (arm64) and the GNU Fortran build (x64) run the same XFOIL tests, the E387
checks of `tests/verify_avl_xfoil_e387.py` included, against the same pre-registered tolerances.

These builds are for the tests only. The binaries stay in the job and the Actions cache; they
are never uploaded as artifacts or released, so no Windows AVL or XFOIL binary is distributed
and the notices a distributed binary would need (GPL source offer; the GCC Runtime Library
Exception for a statically linked libgfortran, or the LLVM runtime licence for a flang build)
do not arise. The release component build (`scripts/components/build_solver.py`) stays macOS and
Linux only: the desktop app on Windows bundles no solver, and users build them into their tools
folder as `docs/install/solvers.md` describes.
