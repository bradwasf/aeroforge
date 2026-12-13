# Testing the desktop app and its updater

## Lifecycle test

`desktop/scripts/lifecycle_test.py` drives the real app end to end: two test versions, N = 0.0.1
and N+1 = 0.0.2 (with a synthetic settings migration), signed with **throwaway** keys generated
for the run, served over local HTTPS with a **throwaway** CA that only the test binaries trust
(`AEROFORGE_TEST_EXTRA_CA`, read only by test builds). The system trust store, keychains and
certificate stores are never touched. Scenario definitions and pass criteria:
`docs/design/desktop-updater.md` §6.2.

```
python3 desktop/scripts/lifecycle_test.py [--keep] [--report out.json]       # build, prepare, run
python3 desktop/scripts/lifecycle_test.py --stages build,prepare --work W --keep # build machine
python  lifecycle_test.py --stages run --work W                                 # VM / guest
```

Without `--keep` the work directory (keys, certificates, app copies, data) is deleted at the end.
With `--keep`, delete it yourself: it holds throwaway private keys.

The update artifact is released through the same offline signing path as a real release: `make_release.py --unsigned`
writes the draft (template + `SHA256SUMS`), then `scripts/release/sign_release.py --from-dir …
--no-upload` checks it, signs with the throwaway key, writes `latest.json` and verifies the result.
The build stage applies `chmod -R go-w` to the runtime and the UI like the release workflow (MH-3).

L12 (macOS) installs the app in an `Applications` folder of mode 0775, as `/Applications` is, and
requires that the service starts with the bundled UI and the IDE signs in (L12a), and that no
bundled UI or runtime file is group/other-writable (L12b). **Merge-order dependency:** L12a passes on
feat/desktop alone; #28 (feat/web) adds `pin_ui_dir`, which refuses a 0775 ancestor, so L12a fails on
a tree that merges #28 before its MH-1 fix. Merge #28 only once it carries that fix and run L12
on the merged tree.

L13 checks that the service never outlives the app: the app is ended by SIGTERM (L13a: it
drains and stops its service, then exits 0), SIGKILL (L13b) and a crash (L13c: test-build mode
`crash`, `abort()`; macOS writes a crash report to `~/Library/Logs/DiagnosticReports` and a
crash-history marker under `~/Library/Application Support/CrashReporter`, so the next ordinary
launch of an app with this bundle ID asks whether to reopen its windows; the lifecycle launches
the app with `-ApplePersistenceIgnoreState YES`, which skips that prompt). In each case the service
process must be gone and the port free within `STOP_GRACE` (15 s) + 5 s, with no token,
launch-link, origin or redirect file left. On Windows L13a does not apply (a GUI process gets
no SIGTERM); L13b/L13c run there.

L13d (DV-20) kills the app (SIGKILL) while a job is running (a test-build hold graph that runs
until released): the service must cancel it and be gone within `STOP_GRACE` + 5 s with no file
left, and the restarted app must come up with exactly one new service, then stop with exit 0.
`tests/test_service_lifetime.py` covers the service alone: a cooperative and a stubborn
(cancellation-ignoring) node, with exit bounded at 1 + 10 + 2 s after the parent is killed, a
second service refused (exit 4) while the first runs, a restart that waits for the old service,
the datastore migration waiting for the lock, and the lock released when its holder is killed.
`tests/test_home_lock_robust.py` (fix round 5) covers a deleted lock file (DV-34), homes where
one or neither lock can be taken (DV-26), the reaper ending a GIL-holding orphan within its
bound and exiting with a healthy service (DV-28), and the ready line (DV-31). The live
second-instance tests are `verify_desktop_orphans_live.py::test_o8a/o8b` (a second app on the
same data folder, started later or at the same instant) and
`verify_desktop_r4_live.py::test_dv31_*`; they run against a kept lifecycle work directory
(`AEROFORGE_VERIFY_DESKTOP_WORK`).

L14 (platform-floor check) measures every file of the freshly built N and N+1 bundles with
`desktop/scripts/os_floor.py` (Mach-O `minos`, ELF `GLIBC_*` needs, PE version fields, wheel tags)
and requires that nothing needs a newer OS than `desktop/platform-minimums.json` and that the bundle
declares exactly that macOS minimum (`LSMinimumSystemVersion`). The release workflow runs the same
measurement on every target's build (on Linux: the runtime, the shell and the deb/rpm payloads), and
`tests/test_platform_minimums.py` keeps every statement of the minimums equal to that file.

With a kept work directory, the verifier's live tests run against the real test build:
`AEROFORGE_VERIFY_DESKTOP_WORK=W uv run pytest -m slow tests/verify_desktop_live.py`.

### Running it in a Windows VM

What the VM run needs, exactly:

| Item | Where it comes from | Notes |
|---|---|---|
| `prepared/` | `--stages build,prepare --keep` on a **Windows** build machine, or the workflow's `lifecycle` job (run all stages there) | contains the two NSIS test installers, the signed manifests and update artifact, the throwaway CA certificates and a 2-day localhost TLS certificate/key. **No signing keys.** Copy it to the guest (shared folder or `scp`). |
| `lifecycle_test.py` | this repository | the only file needed in the guest; standard library only |
| Python 3.11+ | python.org installer, per-user ("Install for all users" off) | no packages |
| A manifest server | **none needed on the host**: the run stage serves `prepared/serve` on the guest's own `127.0.0.1:47690`, the port baked into the signed manifests | so no host↔guest networking, no firewall rules |
| Free ports | 47610 (service), 47690 (manifests) in the guest | |
| A clean user profile | the test installs and uninstalls the per-user AeroForge under `%LOCALAPPDATA%\AeroForge` | it refuses to run if an AeroForge other than its 0.0.1/0.0.2 test builds is installed |

In the guest (PowerShell): `py -3 lifecycle_test.py --stages run --work C:\lc --report C:\lc\report.json`
where `C:\lc\prepared` is the copied directory. Scenarios on Windows: install (silent NSIS `/S`,
per-user), update N→N+1 through the app's updater (NSIS installer in passive update mode),
tampered/wrong-key/version-mismatch/HTTP refusals, deferral with a running job and unsaved work,
settings migration with backup, failed migration, rollback (uninstall + install N; downgrade
guards; restore), offline behaviour, uninstall that keeps user data.

The Windows driver (`WinDriver`) follows Tauri's NSIS template (per-user install directory,
`HKCU\Software\Microsoft\Windows\CurrentVersion\Uninstall\AeroForge` with `DisplayVersion`,
`InstallLocation`, `DisplayIcon`; `uninstall.exe /S`) but **has not run yet**: expect to adjust it
on the first VM or workflow run.

## Results so far (honest status)

| Area | Status | Evidence |
|---|---|---|
| macOS arm64, full lifecycle L0–L14 (28 checks) on fresh builds with the stated minimum (macOS 26.0), offline signing path (unsigned draft → `sign_release.py` with a throwaway key) | **tested, 28/28 pass** | 2026-12-10, macOS 27.2 arm64, feat/desktop (verify/desktop merged, feat/web not merged); L14: 251 files per bundle measured, highest floor 26.0 = stated, `LSMinimumSystemVersion` 26.0; L13a/b/c: service gone in under 1 s; work directory with the throwaway keys deleted after the run. Two earlier runs that day failed and were fixed: a missing TLS provider in the shell's manifest client, and AppKit's "reopen windows?" prompt after the L13c crash (now launched with `-ApplePersistenceIgnoreState YES`) |
| macOS arm64, fix round 3 (DV-13…DV-18): full lifecycle L0–L14 (28 checks) on fresh builds | **tested, 28/28 pass** | 2026-12-10, macOS 27.2 arm64; L13a/b/c: service gone in 0.32 / 0.38 / 0.51 s, its command line carries `--parent-pid <app pid>`, no file left; work directory with the throwaway keys deleted after the run |
| L13a (SIGTERM to the app) repeated 20× on those builds (`--only l13a --repeat 20`) | **tested, 20/20 pass** | 17 runs: service gone in 0.23–0.39 s; 3 runs: 10.29–10.31 s, a connection still open right after start (the DV-15 race), ended at the bounded shutdown (`SHUTDOWN_GRACE_S` 10 s) with the cleanup done; every run exit 0, no file left, limit 20 s |
| macOS arm64, fix round 4 (DV-19…DV-25, GitHub Releases distribution): full lifecycle L0–L14 + L13d (29 checks) on fresh builds | **tested, 29/29 pass** | 2026-12-10, macOS 27.2 arm64; L13a/b/c: service gone in 0.25 / 0.34 / 0.36 s; L13d (SIGKILL during a running job): service gone in 0.22 s, restart with exactly one new service, exit 0; no file left; work directory with the throwaway keys deleted after the run |
| L13d repeated 10× on those builds (`--only l13d --repeat 10`) | **tested, 10/10 pass** | service gone 0.22–0.34 s after the kill (limit 20 s); every restart ready with one new service and exit 0; no file left |
| macOS arm64, fix round 5 (DV-26…DV-34): full lifecycle L0–L14 + L13d (29 checks) on fresh builds | **tested, 29/29 pass** | 2026-12-10, macOS 27.2 arm64; L1 (install and restart as N+1) passes with the instance lock; L13a/b/c: service gone in 0.23 / 0.22 / 0.37 s; L13d: 0.23 s, restart with exactly one new service, exit 0; no file left; work directory with the throwaway keys deleted after the run |
| L13d repeated 5× on those builds (`--only l13d --repeat 5`) | **tested, 5/5 pass** | service gone 0.23–0.34 s after the kill (limit 20 s); every restart ready with one new service and exit 0; no file left |
| Second app instance (DV-31 / O-8): `verify_desktop_orphans_live.py` (7) and `verify_desktop_r4_live.py` (2) on those builds | **tested, 9/9 pass** | a second app on the same data folder: "AeroForge is already running with this data folder (… already in use …)" after 1.4 s, no second service, the first's service, token and files unchanged; two apps started together: one service, owned by the one shell that reports ready, the other reports "already in use" |
| Home lock, reaper, ready line (`tests/test_home_lock_robust.py`, 10 tests) | **tested, 10/10 pass** (in the gate) | deleted lock file, unwritable parent and lock-file symlink still exclude a second holder; no lock support → typed `HomeLockUnavailable`; a GIL-holding orphan killed by the reaper within its bound; the reaper ends with a healthy service |
| Service alone, DV-20 (`tests/test_service_lifetime.py`, 6 tests) | **tested, 6/6 pass** (in the gate) | parent killed during a job: cooperative node gone in 0.24–0.3 s, a node that ignores cancellation gone at 10.07–10.1 s (bound 13 s); a second service on the same home refused (exit 4) in 1.2 s while the first runs; a restart waits for the old service (0.58 s / 10.35 s after the kill), never concurrent |
| Windows: every child process started with `CREATE_NO_WINDOW` (DV-18) | **code + test written, not run** | `service::command()`; the `cfg(windows)` test `a_child_on_windows_has_no_console_window` needs a Windows host; the cross-platform test that every spawn goes through `command()` runs in the gate |
| Verifier live tests (`verify_desktop_live.py`, 32) against that lifecycle's builds | **tested, 32/32 pass** | same run; E1-7b inverted with the precedence fix |
| macOS arm64, `run` stage alone from a copied `prepared/` dir with a bare Python (VM-style) | **tested, 22/22 pass** | same day, earlier build; no keys in the guest copy |
| Desktop unit tests (Rust, 39, incl. the DV-11 size-cap tests), clippy incl. test features, fmt; cargo-deny on release targets | **tested** (macOS) | `scripts/check.sh` |
| Python tests for activity (drain), datastore (journal, links), version, no-telemetry, runtime policy (UIUC, AeroSandbox package data R5/R6), release verifier, `sign_release.py`, supervised mode (`--exit-with-parent-pipe`: pipe and parent watchdog, live server); service security tests | **tested** (macOS) | `scripts/check.sh` |
| Linux arm64 release target, 2026-12-12: `build_target.sh --target aarch64-unknown-linux-gnu --test-key` from a `git archive` of 7353b40 in a fresh container of `aeroforge-desktop-linux-test:22.04` | **tested, all steps pass** | runtime (licence gate with the Linux inventory), solvers, notices (16 source offers, 17 archives), deb + rpm (267 MiB each; no AppImage, see `docs/release/third-party.md`), OS floor glibc 2.35 / GLIBCXX 3.4.22, third-party source tar. Clean `ubuntu:24.04` container: `apt-get install ./AeroForge_0.1.0_aarch64.deb`, no unresolved library in the shell or the solvers, service started headless on a random localhost port, `/api/health` 200, one 11-node `fixed_wing` run completed (17 s). The rpm was built but not installed. After main was merged, 3175853 was rebuilt in the same way (all steps pass; deb 279,596,700 B, rpm 279,950,481 B); the install smoke test was not repeated on that build, as the merge changed no runtime code |
| Linux arm64 in Docker, measured-floor baseline (Ubuntu 22.04, glibc 2.35), 2026-12-10 | **tested, all stages pass** | desktop fmt/clippy/tests, desktop Python tests, version and no-telemetry checks, runtime build, notices + SBOM, deb + AppImage (throwaway key), deb smoke test, OS floor stage: deb needs glibc 2.34, AppImage (bundled WebKitGTK 2.50.4) 2.35, both within the 2.38 minimum |
| Linux arm64 in Docker (Ubuntu 22.04, glibc 2.35), earlier round: desktop fmt/clippy/tests, 127 Python tests, version and no-telemetry checks, runtime build, notices + SBOM, deb + AppImage bundling (throwaway key), deb smoke test (bundled runtime imports the service; notices present; no UIUC data) | **tested, pass** | `desktop/docker/` (2026-12-10); the image was removed afterwards |
| Linux arm64: XFOIL/AVL build (`build_solvers.py --strict`) | **fails — finding for feat/avl-xfoil**: upstream `Makefile_gfortran` passes `-m64`, which gfortran on aarch64 Linux rejects ("unrecognized command-line option '-m64'"). Affects the `aarch64-unknown-linux-gnu` release job; macOS arm64 builds fine | same run |
| Release verifier against real `tauri signer` output (good dir passes; wrong key fails) | **tested** (lifecycle work dir) | |
| DMG build and sizes | **measured** | `sizes.md` |
| Windows (install, update, refusals, deferral, migration, rollback, uninstall) | **not tested** — script ready, needs a Windows build machine/VM or the workflow | above |
| macOS x86_64, Linux x86_64/arm64 lifecycle, Windows arm64 | **not tested** (no Linux lifecycle driver; others need the workflow) | |
| `release.yml` | **never run** (maintainer decides); `actionlint` clean | |
| Real code signing / notarisation | **not tested** (no certificates) | `code-signing.md` |
| Real GitHub endpoints | **not tested** (nothing published yet; the repository is public since 2026-12-13) | `README.md` |
| Guided solver install on Windows (MSYS2) | **not tested** | `docs/install/solvers.md` |
| T23 components import on first start | unit-tested marker logic only; T23 is not merged on this branch | |
