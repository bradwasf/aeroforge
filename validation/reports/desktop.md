# Desktop workspace and home lock verification

## Rust minimum

The desktop dependency graph was read with `cargo metadata --offline --locked`
on the separate [desktop manifest](../../desktop/src-tauri/Cargo.toml). The
largest declared Rust minimum reachable by normal and build edges is **1.92**,
including Tauri 2.13.0, tauri-build 2.8.0 and wry 0.58.2. The manifest now
matches that minimum. The check compares version tuples without tolerance.
The compiler used for project builds remains separately pinned. This check
does not establish that a complete desktop release builds with Rust 1.92.

## POSIX home locks

The [round 5 verification](../../tests/verify_desktop_r5.py) ran real server
processes with simulated directory-only `flock` errors. The companion file lock
used the real operating system. Expectations follow the one-lock behaviour
documented in the [API](../../docs/api.md).

| Case | Required and observed result |
| --- | --- |
| First directory attempt raises EBADF or EIO after file lock | Server ready, one note naming the error, no traceback. A second server exits 4 without a token. |
| The same errors with a symlink preventing the file lock | Server exits 1 before issuing a token. No traceback or warning about serving unlocked. |
| Lock file deleted and recreated with ordinary directory locking | Second server exits 4 without a token after its configured wait. |

The [unit probes](../../tests/test_home_lock_robust.py) also injected EIO after
directory contention and after replacing the file before the directory lock.
Both operations had to fail and a fresh acquisition had to succeed immediately
afterward. These tests exercise error handling on POSIX. They do not certify
filesystem behaviour on a physical network mount. With directory locking
unavailable, the file must stay in place for the exclusion to hold.

## Reproduction

The selected round 5 checks passed 6 of 6. All 41 home-lock, heartbeat and
portable-lock tests passed, including both injected EIO cases.

```sh
python -m pytest -q tests/verify_desktop_r5.py -k 'msrv or unexpected_errno or directory_lock_error or deleted_and_recreated'
python -m pytest -q tests/test_home_lock_robust.py tests/test_home_lock_heartbeat.py tests/test_portable_locks.py
```
