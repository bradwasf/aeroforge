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

## Online setup on Apple silicon, 2026-12-15

The acceptance criterion is the requested 50-fold reduction in the initial download,
measured as `50 × ZIP bytes ≤ full installer bytes` without rounding. The ZIP includes
the executable, licence and third-party notices. The setup payload must match the full
installer byte for byte. The test used the macOS arm64 0.1.0 DMG built from `5c689d15`
with a throwaway updater key, the locked release runtime, XFOIL, AVL and no signed
components bundle. This was a local test build.

| Measurement | Observed |
|---|---:|
| Full DMG | 208,174,220 bytes |
| Online setup ZIP | 1,928,759 bytes |
| Initial size ratio, DMG divided by ZIP | 107.93× |
| ZIP plus DMG, excluding transport overhead | 210,102,979 bytes |

The extracted starter passed `codesign --verify`. The local HTTPS server and throwaway
CA came from `desktop/scripts/lifecycle_test.py`. The starter ran with `--download-only`
and a temporary home. Declining produced zero requests. An untrusted certificate, HTTP
404 and a one-bit change to the first byte of the DMG all failed with no installer left
in Downloads. The original succeeded with the macOS quarantine attribute set. Both
input and downloaded DMG had SHA-256
`023b32bca351ca54a7c74684f207870c76ce9086f17f0bf9fc6f07cd044e0941`.
`hdiutil verify` accepted the DMG. The unsigned draft's `SHA256SUMS` verified and its
single update entry still pointed to the app tarball.

The [packaging tests](../../tests/test_desktop_online_setup.py) also exercised Windows
and Linux asset selection with fixtures. These measurements cover neither native
Windows and Linux builds nor a published release. The live test stopped before opening
the installer. Identical installer bytes establish that setup delivers the same runtime.
No runtime timing comparison was made.

## Windows x64 online setup, 2026-12-15

[GitHub Actions run 49653021950](https://github.com/bradwasf/aeroforge/actions/runs/49653021950)
passed at `a75eb135`. The [installer job](https://github.com/bradwasf/aeroforge/actions/runs/49653021950/job/152930868536)
built AeroForge 0.1.0 on a disposable Windows x64 runner. The initial download had to
satisfy the same exact requirement as macOS, `50 × ZIP bytes ≤ NSIS bytes`.

| Download | Measured bytes |
|---|---:|
| Online setup ZIP including notices | 1,880,209 |
| Full NSIS installer fetched during setup | 151,443,963 |
| Total before transport overhead | 153,324,172 |

The initial download was 80.55× smaller. The [smoke test](../../tests/windows_online_setup_smoke.py)
served the installer over loopback HTTPS. Declining sent no request. An untrusted CA,
a missing file (404) and a one-bit change at constant length all failed. No partial file
remained. Python independently verified the original and downloaded NSIS files had the same
SHA-256, `b693133121c1d5a99b17b41b376906e73b54412f64e74729ca1b49c0cfb5393b`.
The downloaded file retained the Windows Internet zone marker (`ZoneId=3`).
The client ran in download-only mode, then the test ran the verified NSIS installer
silently. The desktop executable and web entry point were present. The installed
interpreter imported the server and native core and loaded the Navion measurements.

The [first run](https://github.com/bradwasf/aeroforge/actions/runs/49652379575)
failed when Tcl cleanup deleted Python's `Lib/threading.py`. The regression test
failed before the fix and passed with the versioned Tcl directory pattern.

The regular Windows gates passed on x64 (343 passed, 23 skipped) and ARM64
(332 passed, 34 skipped), including 29 Windows-only passes on each. The full optional
suite, ARM64 installer, interactive Explorer launch, update lifecycle and performance
timings were outside this run. This test used a throwaway key and no signed component
bundle. No installer was published. The installer audit reported outstanding Windows
licence reviews for CasADi and pywin32 and incomplete copyleft records for CasADi,
Matplotlib, NumPy, Pillow, pywin32 and SciPy. Distribution remains blocked.
