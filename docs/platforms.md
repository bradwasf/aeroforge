# Platforms: Windows portability (issue #25, D-018)

D-018 asks for Windows, macOS and Linux. AeroForge is developed and tested on macOS (arm64),
and Linux runs in containers. **There is no Windows machine yet.** This page lists every POSIX-only
API in the Python runtime (`python/aeroforge`) and in the Python the desktop shell launches.
For each one it gives the Windows counterpart, and it ends with the Windows test plan for the
VM session the owner has to approve.

## Status

| Part | Status |
|---|---|
| `import aeroforge` and every module, on Windows | implemented; **checked by simulation only** (`tests/test_windows_portability.py`: `sys.platform`/`os.name` set to Windows, `fcntl`/`resource`/`pwd`/`grp`/`termios`/`pty`/`tty` unimportable, POSIX-only `os` and `signal` names removed; 237 of 237 modules import) |
| File locks, Windows branch (`msvcrt.locking`, `aeroforge.portable.locks`) | implemented, **untested on Windows** (dispatch tested with a POSIX stand-in) |
| Job Objects (`WinJob`, `open_tree_job`, `aeroforge.portable.limits`) | implemented, **untested on Windows** (flag values, limit fields and every structure offset checked against the SDK definitions; the engine wiring checked with a stand-in job) |
| Node CPU accounting through the job (#90) | implemented, **untested on Windows** |
| Solver runner on Windows (`aeroforge.solvers.execution`) | implemented, **untested on Windows** (unchanged by this work) |
| Desktop paths: parent watch, UI-directory pinning, token file | implemented, **untested on Windows**; a crash in UI pinning found by the simulation is fixed (below) |
| Solvers (AVL, XFOIL) on Windows | **not available**: no Windows builds are bundled yet; users can build them in MSYS2 (`docs/install/solvers.md`) |

"Untested on Windows" means the code is written to the Microsoft documentation and checked
on POSIX through its pure parts. It has never run on Windows. The labels change only when
`scripts/windows/run_tests.ps1` passes in a Windows VM.

## Audit: POSIX-only APIs

Lines are as of this change. Action: **guarded** means a POSIX-only branch was already behind a
platform check; **portable** means there is a Windows implementation; **fixed** means it was
changed here.

| file:line | POSIX API | Windows counterpart | Action |
|---|---|---|---|
| `portable/locks.py:34`, `:38` | `fcntl.flock(LOCK_EX[\|LOCK_NB])` | `msvcrt.locking` on byte 0; `LK_NBLCK`, and `LK_LOCK` retried past its ~10 s give-up | portable (untested on Windows) |
| `project/fsutil.py:61` | `import fcntl` (project lock) | `msvcrt` through `aeroforge.portable.locks` | guarded (`try/except ImportError`) |
| `service/home_lock.py:104`, `:115` | a second `flock` on the home directory itself (`open` of a directory), `os.set_inheritable` | the lock file alone (directories cannot be opened as files; handles are not inherited unless asked) | guarded |
| `components/store.py:93` | directory `fsync` | not possible on Windows; skipped | guarded |
| `project/fsutil.py:144` | `O_NOFOLLOW` | `os.path.islink` check before `open` (racy, documented) | guarded |
| `project/fsutil.py:94` | `rename` over an open file | `ERROR_SHARING_VIOLATION` retries (`retry_sharing`) | portable |
| `portable/limits.py:185` | `resource.setrlimit(RLIMIT_CPU/RLIMIT_AS)` | Job Object `PerProcessUserTimeLimit` / `ProcessMemoryLimit` | portable (untested on Windows); `resource` imported only inside the POSIX function |
| `solvers/execution.py:476` | `preexec_fn` (rlimits between `fork` and `exec`) | Job Object assigned after `CreateProcess` | portable: the Windows runner (`:454`) never passes `preexec_fn` |
| `solvers/execution.py:475`, `:383` | `start_new_session=True`, `os.killpg(SIGTERM→SIGKILL)` | `CREATE_NEW_PROCESS_GROUP`, `CTRL_BREAK_EVENT`, `TerminateJobObject` | portable (untested on Windows) |
| `solvers/execution.py:365` | `os.waitid(WNOWAIT)` (leader not reaped) | not needed: a job handle cannot hit a recycled PID | POSIX-only branch |
| `solvers/execution.py:334` | `ps -o rss=` (watchdog without psutil) | `tasklist /FO CSV` (`:325`) | portable |
| `graph/engine.py:794`, `:828` | `RLIMIT_CPU` backstop in the node process; `getrusage(RUSAGE_CHILDREN)` | the node process joins a kill-on-close Job Object (`:894`); the job-wide user-time limit is the backstop, and job accounting replaces `RUSAGE_CHILDREN` | **fixed** (#90): portable, untested on Windows |
| `graph/engine.py:964` | exit status `-SIGXCPU` | exit status `ERROR_NOT_ENOUGH_QUOTA` (1816) from the job time limit | **fixed**: portable, untested on Windows |
| `graph/engine.py:881` | `fork` start method | `spawn` everywhere (already) | portable |
| `portable/limits.py:397` | `os.kill(pid, SIGKILL)` without psutil | `os.kill(pid, 1)` = `TerminateProcess` | portable |
| `server/parent_watch.py:53` | `os.getppid()` changes when the parent dies | `OpenProcess(SYNCHRONIZE)` + `WaitForSingleObject` on the parent | portable (untested on Windows) |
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
kill-on-close jobs, which close with the service too. Untested on Windows.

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
  On Windows the backstop ends every process in the job with exit status 1816. The engine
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

## Windows test plan (VM session, needs the owner's approval)

**Nothing here has been run.** The session needs a Windows 10 22H2 or Windows 11 VM (x86_64;
arm64 later) that the owner creates and approves. No AeroForge task creates, downloads or
starts a VM or a Windows image.

Prerequisites, installed per user, in the VM:

* Git for Windows; `uv` (docs.astral.sh/uv); Rust through rustup (the channel in
  `rust-toolchain.toml` installs on first use); the MSVC C++ build tools (for the Rust
  extension and any sdist).
* No AI-agent CLI on `PATH` (the suite's agent-CLI sentinels are POSIX shell scripts and do not
  shadow `.exe`/`.cmd` files on Windows).
* No AVL or XFOIL. The script points `AEROFORGE_TOOLS_DIR` at an empty folder.

Run, in a clean checkout of the branch under test:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\windows\run_tests.ps1
```

`scripts/windows/run_tests.ps1` records the machine, runs `uv sync --locked --all-extras
--all-groups`, and then runs:

1. **Gate: the Windows-only tests** (`pytest -m windows_only`, `tests/test_windows_only.py`).
   It fails if any test fails, errors or is **skipped**, or if fewer than 16 ran. Elsewhere
   these tests are skipped, and the reason names this plan (`-ra` prints it). The checks:
   * every module imports natively;
   * kill-on-close ends a grandchild;
   * job accounting counts 20 children of 0.1 s that all exited (≥ 1.8 s, ≥ 21 processes);
   * `ActiveProcessLimit=1` refuses a second process;
   * `JobMemoryLimit=256 MiB` fails a 512 MiB allocation with `MemoryError`;
   * `PerProcessUserTimeLimit=1 s` ends a busy child;
   * `PerJobUserTimeLimit=1 s` ends one with exit status 1816;
   * `open_tree_job` handles a `multiprocessing` process;
   * an `msvcrt` lock excludes another process, a blocking `lock()` waits past `LK_LOCK`'s
     10 s give-up (10 s < wait < 40 s), and a killed holder releases the lock;
   * the solver runner's timeout kills a grandchild, and its CPU limit works through the job;
   * a node's CPU limit counts 30 short-lived children with sampling every 0.5 s
     (1.0 s < measured < 3.0 s);
   * the job backstop stops a node when sampling is too slow;
   * UI-directory pinning runs.
2. **Gate: the portable-code tests** that also run on POSIX: `test_windows_portability.py`,
   `test_portable_limits.py`, `test_portable_locks.py`, `test_execution_limits.py`,
   `test_parent_watch.py`.
3. **Report: the whole suite** (`pytest -m "not slow and not network"`). Many tests assume
   POSIX (`os.setsid`, signals, shell scripts) and are not marked yet. Their failures are
   listed for triage and make the exit code non-zero, but they are not part of this gate.

The session must also check, by hand:

* the desktop shell starts the bundled service, and closing the shell stops it (pipe EOF)
  without leaving `python.exe` or solver processes behind;
* `TerminateProcess` of the service (Task Manager, "End task") also ends running limited
  nodes (their kill-on-close jobs close);
* two service instances on one home: the second is refused (`msvcrt` home lock).

Results go into `validation/reports/execution.md` (machine, commit, the `summary.txt` lines).
Labels change from "untested on Windows" only for what passed.
