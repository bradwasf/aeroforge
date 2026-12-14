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
The build stage applies `chmod -R go-w` to the runtime and the UI like the release build (`scripts/release/build_target.sh`).

L12 (macOS) installs the app in an `Applications` folder of mode 0775, as `/Applications` is, and
requires that the service starts with the bundled UI and the IDE signs in (L12a), and that no
bundled UI or runtime file is group/other-writable (L12b).

L13 checks that the service never outlives the app: the app is ended by SIGTERM (L13a: it
drains and stops its service, then exits 0), SIGKILL (L13b) and a crash (L13c: test-build mode
`crash`, `abort()`; macOS writes a crash report to `~/Library/Logs/DiagnosticReports` and a
crash-history marker under `~/Library/Application Support/CrashReporter`, so the next ordinary
launch of an app with this bundle ID asks whether to reopen its windows; the lifecycle launches
the app with `-ApplePersistenceIgnoreState YES`, which skips that prompt). In each case the service
process must be gone and the port free within `STOP_GRACE` (15 s) + 5 s, with no token,
launch-link, origin or redirect file left. On Windows L13a does not apply (a GUI process gets
no SIGTERM); L13b/L13c run there.

L13d kills the app (SIGKILL) while a job is running (a test-build hold graph that runs
until released): the service must cancel it and be gone within `STOP_GRACE` + 5 s with no file
left, and the restarted app must come up with exactly one new service, then stop with exit 0.
`tests/test_service_lifetime.py` covers the service alone: a cooperative and a stubborn
(cancellation-ignoring) node, with exit bounded at 1 + 10 + 2 s after the parent is killed, a
second service refused (exit 4) while the first runs, a restart that waits for the old service,
the datastore migration waiting for the lock, and the lock released when its holder is killed.
`tests/test_home_lock_robust.py` covers a deleted lock file, homes where
one or neither lock can be taken, the reaper ending a GIL-holding orphan within its
bound and exiting with a healthy service, and the ready line. The live
second-instance tests are `verify_desktop_orphans_live.py::test_o8a/o8b` (a second app on the
same data folder, started later or at the same instant) and
`verify_desktop_r4_live.py::test_dv31_*`; they run against a kept lifecycle work directory
(`AEROFORGE_VERIFY_DESKTOP_WORK`).

L14 (platform-floor check) measures every file of the freshly built N and N+1 bundles with
`desktop/scripts/os_floor.py` (Mach-O `minos`, ELF `GLIBC_*` needs, PE version fields, wheel tags)
and requires that nothing needs a newer OS than `desktop/platform-minimums.json` and that the bundle
declares exactly that macOS minimum (`LSMinimumSystemVersion`). `scripts/release/build_target.sh`
runs the same measurement on every target's build (on Linux: the runtime, the shell and the deb/rpm payloads), and
`tests/test_platform_minimums.py` keeps every statement of the minimums equal to that file. Run
the full lifecycle on fresh builds with the stated minimum (macOS 26.0).

With a kept work directory, the live tests run against the real test build:
`AEROFORGE_VERIFY_DESKTOP_WORK=W uv run pytest -m slow tests/verify_desktop_live.py`.

### Running it in a Windows VM

What the VM run needs, exactly:

| Item | Where it comes from | Notes |
|---|---|---|
| `prepared/` | `--stages build,prepare --keep` on a **Windows** build machine (or in the Windows VM itself, then run all stages there) | contains the two NSIS test installers, the signed manifests and update artifact, the throwaway CA certificates and a 2-day localhost TLS certificate/key. **No signing keys.** Copy it to the guest (shared folder or `scp`). |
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
`InstallLocation`, `DisplayIcon`; `uninstall.exe /S`).
