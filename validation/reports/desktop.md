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

## Application footprint on Apple silicon, 2026-12-15

Compared `f3272ca2` and `395566b7` on macOS 27.2.1 arm64 with CPython
3.13.18. Both runtime manifests listed the same 59 package names and versions.
The requirement for each metric is `50 × new ≤ old`, with no rounding allowance.
**None of the three application metrics reached 50×.**

| Application metric | Before (bytes) | After (bytes) | Reduction | 50× ceiling (bytes) |
|---|---:|---:|---:|---:|
| Installed files | 34,420,677 | 22,355,784 | 35.1% | 688,413 |
| Normalized gzip tar | 11,128,182 | 9,012,520 | 19.0% | 222,563 |
| Live allocations traced to AeroForge at service health | 2,388,508 | 2,047,753 | 14.3% | 47,770 |

The [probe](../../desktop/scripts/app_footprint.py) counts regular files and
uses a sorted gzip tar at level 9 with normalized metadata. Each total archive
was compressed as one stream. Installed bytes are logical file lengths.
Separately installed dependencies, interpreter, external tools and installer
files are excluded. Shell, extension and web files include statically linked
or bundled library code. Archive sizes estimate the app contribution in
isolation. They cannot predict a DMG or NSIS download exactly.

| Artifact | Installed before | Installed after | gzip tar before | gzip tar after |
|---|---:|---:|---:|---:|
| AeroForge package, metadata and five launchers | 13,702,941 | 13,265,284 | 5,215,270 | 5,146,145 |
| Web distribution | 6,123,496 | 1,107,972 | 1,398,125 | 303,092 |
| Release shell with throwaway key, before bundling | 14,594,240 | 7,982,528 | 4,514,719 | 3,556,787 |

The remaining Python sources alone occupy 4,813,931 bytes, above the entire
688,413-byte target. Their paths and contents enter graph provenance. The
6,473,841 bytes of precompiled code keep the interpreter from compiling those
sources on every launch. The native extension went from 1,975,696 to 1,533,856
bytes. HTML, CSS, licence notices and JavaScript matched byte for byte after
removing the old trailing source map reference. No production map remained.

### Live desktop launch

The original shell, UI and runtime were staged in a copy of the macOS app
layout with the same tools and an ad hoc signature. The updated app was
copied from the Tauri build. Both used isolated data folders and the
throwaway-key lifecycle harness. Signature checks passed before launch and
after exit. Three seconds after the UI handoff, one RSS sample per build
gave the following results. These include dependencies, exclude separate
WebKit processes and can count shared pages more than once.

| Process | Before (bytes) | After (bytes) |
|---|---:|---:|
| Desktop shell | 108,855,296 | 111,886,336 |
| Python service | 256,819,200 | 138,280,960 |

The desktop calls health before loading the IDE. The previous implementation
probed each solver to count it. The updated implementation counts registered
IDs. Opening the solver catalog still runs detection. The service memory
saving at launch therefore depends on which features are subsequently used.
The trace in the first table is the median of three separate fresh processes
after garbage collection. It counts Python allocations whose allocating
frame is under `site-packages/aeroforge`. Allocations attributed to the
import machinery and native libraries are outside that measure. An exact
dependency-free RAM count for the whole desktop was unavailable.

The local test packaging run produced a 206,066,284-byte DMG with XFOIL and
AVL and a 1,533,684-byte online setup ZIP (134.36× initial reduction).
The ZIP passed the existing exact size rule. The loopback HTTPS smoke test
verified the downloaded DMG, including its quarantine marker, and
`hdiutil verify` accepted its checksum. The DMG SHA-256 was
`2b49f86d05f819920f80f1f4b52e3b07531495566deb5ca832500a84d2f7eee0`.
This build used a throwaway updater key and no signed components bundle.

### Performance and functional checks

The [reproduction instructions](../../docs/modules/desktop.md#application-footprint)
use the same offline solver directory for both builds. Each pair alternated
launch order, ten pairs without tracing and three additional pairs for
allocation tracing. The timers start inside a fresh interpreter. They exclude
process creation, explicit garbage collection, RSS sampling and desktop
window creation. A preliminary copy changed the timestamps on 89 standard
library sources. These files matched the rebuilt runtime byte for byte.
The reported runs used timestamps restored from the original bytecode
headers so both builds could reuse their caches.

The preselected investigation threshold was a 5% increase in median startup,
combined or warmed time to allow for host scheduling variation. The first
sweep is reported separately to expose deferred loading. All 100 output
values had to match exactly across builds. Each process returned 19 node
types and six registered solvers. The SHA-256 of the Python representation
of the thrust vector was identical across all 20 timed runs,
`ec26b161f0fcd93b24ef695fe431e8e1e0b32d2663a41ec449968d0284df6c10`.

| Median measure | Before | After |
|---|---:|---:|
| Import, create app and run health (ms) | 908.945 | 320.563 |
| First 100-point sweep after health (ms) | 0.617 | 118.745 |
| Startup plus first sweep (ms) | 909.547 | 435.804 |
| 200 additional sweeps (ms) | 109.014 | 106.851 |
| Service RSS after health (bytes) | 234,242,048 | 93,085,696 |
| Service RSS after first sweep (bytes) | 234,242,048 | 124,641,280 |

The first sweep now imports SciPy. Startup plus that sweep was faster and
the warmed measurement stayed within the threshold. This measurement covers one
workload. Other analyses may differ. The medians are computed
independently, so their sums can differ from the median combined time.

The [regression tests](../../tests/test_runtime_footprint.py) exercise
discovery through health without SciPy, first solver use, unavailable adapter
counts, field-specific bounds on shared validators, exact package hashing
with CRLF normalization, and file attribution on both directory layouts.

### Windows and local checks

The [Windows x64 installer job](https://github.com/bradwasf/aeroforge/actions/runs/49660032362/job/152955801967)
passed on GitHub at `395566b7`. The initial ZIP was 1,705,314 bytes and the
NSIS installer was 150,390,846 bytes (88.19× initial reduction). The installed
shell was 12,525,568 bytes. The smoke test verified the download digest and
Internet zone marker, rejected a changed file, installed silently, found no
UI maps, loaded the native extension, ran health and node discovery without
SciPy, and then executed a SciPy solve. The job used a throwaway key and
kept binaries on the runner. The outstanding Windows redistribution reviews
still block release. These Windows sizes include different content from the
macOS application-only measurements. No Windows RAM benchmark was run.

In [attempt 1](https://github.com/bradwasf/aeroforge/actions/runs/49660032362/attempts/1)
the separate ARM64 gate observed an unsignalled descendant handle after
agent shutdown. The x64 gate recorded 24 successful component-store operations
against a requirement of more than 50 in three seconds. Both checks were
rerun without changing code or thresholds. The optional full Windows suite
was disabled for these installer tests.

On [attempt 2](https://github.com/bradwasf/aeroforge/actions/runs/49660032362/attempts/2),
[x64](https://github.com/bradwasf/aeroforge/actions/runs/49660032362/job/152966713754)
passed (343 passes, 23 skips). [ARM64](https://github.com/bradwasf/aeroforge/actions/runs/49660032362/job/152966714288)
had 331 passes, 34 skips and one failure. In
`test_agent_kill_tree_ends_a_descendant_whose_parent_has_exited`, the handle
was still unsignalled about 1.4 ms after cancellation began. The test permits
late exit only after 1.95 seconds. The workflow remains red. The agent process
implementation and this test were unchanged. The Windows installer job
covers x64 only.

The local `scripts/check.sh --fast` gate passed with `TMPDIR` under
`.tools/check/tmp`. The first attempt used a directory under `runs/`, which
the test-signing policy rejects inside a checkout. No test or signing rule
was changed. Python reported 17,730 parallel passes, 108 skips, 89 expected
failures and six serial passes. The web build, 306 web tests, Rust workspace
and desktop tests, Clippy, formatting, Ruff and telemetry check passed.
The separate web licence check passed. The full release gate was not run.
