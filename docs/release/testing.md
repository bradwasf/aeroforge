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

The update artifact is released exactly as a real release is (D-023): `make_release.py --unsigned`
writes the draft (template + `SHA256SUMS`), then `scripts/release/sign_release.py --from-dir …
--no-upload` checks it, signs with the throwaway key, writes `latest.json` and verifies the result.
The build stage applies `chmod -R go-w` to the runtime and the UI like the release workflow (MH-3).

L12 (macOS) installs the app in an `Applications` folder of mode 0775, as `/Applications` is, and
requires that the service starts with the bundled UI and the IDE signs in (L12a), and that no
bundled UI or runtime file is group/other-writable (L12b). **Merge-order dependency:** L12a passes on
feat/desktop alone; #28 (feat/web) adds `pin_ui_dir`, which refuses a 0775 ancestor, so L12a fails on
a tree that merges #28 before its MH-1 fix. Merge #28 only once it carries that fix and run L12
on the merged tree.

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
| macOS arm64, full lifecycle L0–L12 (24 checks) on fresh builds, D-023 signing path (unsigned draft → `sign_release.py` with a throwaway key) | **tested, 24/24 pass** | 2026-12-10, macOS 27.2 arm64, feat/desktop fix round (verify/desktop merged, feat/web not merged); work directory with the throwaway keys deleted after the run. An earlier run of the same round failed (shell panicked building its manifest client without a TLS provider); fixed and covered by a unit test |
| Verifier live tests (`verify_desktop_live.py`, 32) against that lifecycle's builds | **tested, 32/32 pass** | same run; E1-7b inverted with the precedence fix |
| macOS arm64, `run` stage alone from a copied `prepared/` dir with a bare Python (VM-style) | **tested, 22/22 pass** | same day, earlier build; no keys in the guest copy |
| Desktop unit tests (Rust, 34), clippy incl. test features, fmt; cargo-deny on release targets | **tested** (macOS) | `scripts/check.sh` |
| Python tests for activity (drain), datastore (journal, links), version, no-telemetry, runtime policy (UIUC, AeroSandbox package data R5/R6), release verifier, `sign_release.py`; service security tests | **tested** (macOS) | `scripts/check.sh` |
| Linux arm64 in Docker (Ubuntu 22.04, glibc 2.35): desktop fmt/clippy/tests, 127 Python tests, version and no-telemetry checks, runtime build, notices + SBOM, deb + AppImage bundling (throwaway key), deb smoke test (bundled runtime imports the service; notices present; no UIUC data) | **tested, pass** | `desktop/docker/` (2026-12-10); the image was removed afterwards |
| Linux arm64: XFOIL/AVL build (`build_solvers.py --strict`) | **fails — finding for feat/avl-xfoil**: upstream `Makefile_gfortran` passes `-m64`, which gfortran on aarch64 Linux rejects ("unrecognized command-line option '-m64'"). Affects the `aarch64-unknown-linux-gnu` release job; macOS arm64 builds fine | same run |
| Release verifier against real `tauri signer` output (good dir passes; wrong key fails) | **tested** (lifecycle work dir) | |
| DMG build and sizes | **measured** | `sizes.md` |
| Windows (install, update, refusals, deferral, migration, rollback, uninstall) | **not tested** — script ready, needs a Windows build machine/VM or the workflow | above |
| macOS x86_64, Linux x86_64/arm64 lifecycle, Windows arm64 | **not tested** (no Linux lifecycle driver; others need the workflow) | |
| `release.yml` | **never run** (owner decides; private repo minutes); `actionlint` clean | |
| Real code signing / notarisation | **not tested** (no certificates) | `code-signing.md` |
| Real GitHub endpoints | **not tested** (private repository; nothing published) | `README.md` |
| Guided solver install on Windows (MSYS2) | **not tested** | `docs/install/solvers.md` |
| T23 components import on first start | unit-tested marker logic only; T23 is not merged on this branch | |
