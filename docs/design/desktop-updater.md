# Design: desktop application, secure updater and release pipeline (T21)

Status: design fixed before implementation (2026-12-10), then revised during implementation for the
feat/web launch-code model (§2), the installer scope (§3.12–3.14) and the Windows test plan (§6.5).
Module status: **implemented** (`docs/modules/desktop.md`; independent verification in `validation/reports/desktop-verification.md`). Covers the desktop shell, bundled
service, signed updater architecture, and release approval / key-management model.
Evidence sources are listed in §9 and recorded in `SOURCES.md`. Facts marked *(source)* were read
in the dependency source code at the pinned version, under `~/.cargo/registry/src/*/`.

## 1. Requirements (binding) and where each is met

| # | Requirement | Where |
|---|---|---|
| R1 | Native Tauri v2 updater; Python service as sidecar with a packaged Python; licences; desktop Rust kept out of the main workspace | §2, §3.1–3.3, §7 |
| R2 | Release-only GitHub Actions (tags + `workflow_dispatch`), least privilege, SHA-pinned, never triggered by us | §5 |
| R3 | GitHub Releases host installers, signed update artifacts, SHA-256 sums, notes, `latest.json` per channel | §3.5, §5 |
| R4 | One SemVer source of truth and a consistency check; stable and beta; notifications, progress, manual check, manual install | §3.5, §3.9, §3.10 |
| R5 | minisign signature verification, HTTPS only; release builds refuse a missing, test or placeholder key | §3.4, §3.6 |
| R6 | We never see a production key; maintainer procedures; throwaway test keys only | §3.4, `docs/release/` |
| R7 | Explicit maintainer approval before publishing | §5.3 |
| R8 | Data preserved across updates: versioned migrations, automatic backup, recovery, rollback, tests | §3.7 |
| R9 | Never interrupt jobs or unsaved work; ask the service; defer until the user confirms when idle | §3.8 |
| R10 | Auto-check can be disabled; manual install; fully offline; silent failures | §3.9 |
| R11 | No telemetry; document exactly what is sent; guard check | §3.10 |
| R12 | Full lifecycle tested locally (macOS arm64); Linux partly in Docker; the rest in the workflow | §6 |
| R13 | Platform code-signing and notarisation documented; workflows work unsigned and hold no secrets (signing runs offline on the maintainer's machine) | §5.4, `docs/release/code-signing.md` |
| R14 | Private repository: the updater endpoint is unreachable without auth | §3.5, §8 |
| R15 | Conventional install: no Python, compiler or essential solver installed by hand; GPL source; notices + SBOM; per-user, no global changes; uninstall keeps data; offline variant; measured sizes | §3.12–3.14, `docs/release/third-party.md`, `docs/release/sizes.md` |

## 2. Architecture

```
 AeroForge.app / .exe / .deb / .rpm  (Tauri v2 shell, desktop/src-tauri, Rust)
 ├── startup
 │    1. desktop settings: load → (backup → migrate) or downgrade guard        [Rust, settings.rs]
 │    2. AeroForge home: python -m aeroforge.project.datastore migrate         [Python, datastore.py]
 │       (downgrade guard, backup, migrate, verify; restore on failure)
 │    3. first start of this installer only: import the bundled components (T23 adapter, §3.13)
 │    4. spawn sidecar: <runtime>/python -I -B -m aeroforge.server.cli --port 47610
 │         --home <data>/home --state-dir <data>/state
 │         --ui-dir <resources>/web --ui-origin http://127.0.0.1:47610
 │       stdout is filtered line by line into <data>/logs/service.log: any line holding a
 │       launch URL ("launch=") is replaced by a placeholder, so no code reaches a log
 │    5. read the per-start token (<data>/state/server/api-token-47610), mint a one-time launch
 │       code (POST /api/auth/launch-code, 300 s, single use) and navigate the main window to
 │       http://127.0.0.1:47610/ (no code, token or fragment in the URL)
 │    6. after the page's `load` event: evaluate a script in the page that dispatches
 │       CustomEvent("aeroforge:launch", {detail: code}); the IDE exchanges it
 │       (POST /api/auth/exchange, UI Origin required) for its session  (web IDE, NO Tauri IPC)
 ├── Updates window (local page desktop/ui, IPC allowed): status, channel, auto-check toggle,
 │    "Check for updates", download progress, install (deferred while busy), manual-install link,
 │    data backups and restore, bundled solvers and guided install for missing ones
 └── updater.rs: tauri-plugin-updater (minisign, HTTPS, requireSignedVersion), channel logic,
      deferral via GET /api/activity (token, no Origin), restart
```

- **Served UI, launch code** (feat/web 7dedf16, which replaced the earlier token-in-fragment design
  and this branch's UI proxy): the service serves the built IDE itself (`--ui-dir`), so the IDE runs
  on the service's own origin and the service's Host allow-list, Origin check and token rules apply
  unchanged. `--ui-origin` replaces the default UI origins (47611), so no other local origin is
  accepted. The shell holds the token; the IDE receives only a one-time code, delivered in-page by
  the shell (never in a URL, a log or IPC the page can call). The IDE window has **no Tauri
  capability** (capabilities are granted only to the local `updates` window).
- **Why wait for `load`**: WebKit reports `PageLoadEvent::Finished` while `readyState` is still
  `interactive`, before the IDE's module script has installed its listener (measured: the first
  implementation lost the event). The script waits for `readyState === "complete"` or `load`.
- Port 47610 is preferred, not fixed. If it is busy (for example a dev service), the shell starts
  the service on a free loopback port instead (`service::choose_port`; the diagram shows the
  preferred port) and everything in steps 4–5 uses that port. Settings → About shows the port in
  use. A second instance of the app never starts a service: the instance lock comes first
  (`instance.rs`), and the service's own home lock refuses a second service on the same data.
- Environment hardening of the sidecar: `-I` (isolated: no user site, no `PYTHON*` variables),
  `-B` (no bytecode writes into the signed bundle: the runtime is precompiled with
  `--invalidation-mode unchecked-hash`), `PYTHONPATH`/`PYTHONHOME` and every `OTEL_*` /
  `FASTAPI_OTEL*` variable removed, `OTEL_SDK_DISABLED=true` (§3.10).

## 3. Decisions and evidence

### 3.1 Tauri v2 and tauri-plugin-updater (R1)
- Pinned: `tauri =2.13.0`, `tauri-build =2.8.0`, `tauri-plugin-updater =2.14.1`, `@tauri-apps/cli 2.13.0`.
  All are `Apache-2.0 OR MIT` (crates.io metadata), both compatible with GPL-3.0-or-later.
- The plugin verifies a minisign signature over the downloaded bytes against the embedded public key
  before `install` *(source: `updater.rs` `Update::verify` → `verify_signature`)*.
- `requireSignedVersion: true`: the version in the signature's trusted comment (written by
  `tauri signer sign --app-version`) must equal the version announced by the manifest. This blocks a
  tampered manifest from pairing a new version number with an older, validly signed artifact
  *(source: `config.rs` doc comment and `verify_signed_version`)*.
- Endpoints must be `https` in release builds unless `dangerousInsecureTransportProtocol` is set
  *(source: `UpdaterBuilder::endpoints`)*. The plugin only **warns** if the *download* URL is not
  https *(source: `Update::download`, "not enforced … TODO(v3)")*. AeroForge therefore checks the
  download URL itself (https and an allow-listed host) before downloading, and installs a reqwest
  redirect policy that refuses any non-https redirect.
- TLS: the plugin's default `rustls-tls` feature uses reqwest 0.13 with `rustls-platform-verifier`,
  that is, the OS trust store *(source: reqwest `async_impl/client.rs`)*. `UpdaterBuilder::configure_client`
  allows `tls_certs_merge` (extra roots), used only by test builds (§6.2).
- The plugin supports one public key per updater instance, settable at runtime with
  `UpdaterBuilder::pubkey` *(source; the docs say "Setting the public key at runtime can be useful to
  implement a key rotation logic")*. Rotation is done with a transitional release (§4.3).
- `bundle.createUpdaterArtifacts` stays **false**: with a public key configured and no
  `TAURI_SIGNING_PRIVATE_KEY`, `tauri build` fails ("A public key has been found, but no private key",
  tauri-cli `bundle.rs`). Build jobs must not hold the key (T5), so `desktop/scripts/package_updates.py`
  produces the update artifacts in the plugin's expected formats: macOS `.app.tar.gz` with the `.app`
  as the first path component (the plugin skips it on extraction, *source*), the NSIS `-setup.exe`
  and the Linux `.deb`/`.rpm` as built (no AppImage, §3.15). The maintainer signs them on their own machine with
  `scripts/release/sign_release.py` (`tauri signer sign --app-version`; §5.2; offline signing on the maintainer's machine).
- `plugins.updater.pubkey` in `tauri.conf.json` is the empty string, because the plugin requires the
  field. The real key is injected by `build.rs` and set with `Builder::pubkey`; an empty key cannot
  verify anything, so a build that bypassed `build.rs` would refuse every update.

### 3.2 Python service packaging (R1)
Choice: **python-build-standalone (PBS) CPython 3.13 + the locked wheels installed into it**,
shipped as a Tauri *resource* directory and started by the shell as a child process ("sidecar").
It is not a Tauri `externalBin` and not the shell plugin: no shell permission is granted to any
webview.

| Criterion | PBS + wheels | PyInstaller (onedir) |
|---|---|---|
| Plugins discovered through entry points (`aeroforge.service.plugins.discover()`), lazy on-demand imports | work unchanged: real `site-packages` with `dist-info` | need hooks, `copy_metadata`, hidden imports for every plugin |
| Optional solver extras installed later (heavy solvers stay optional installs) | possible: the bundle is a real interpreter | impossible without rebuilding |
| Native extension `aeroforge._core` (maturin abi3 wheel) | installed as built | collected by analysis |
| Reproducibility | `uv python install` pins and verifies the PBS archive's SHA-256 (uv embeds the checksums); wheels from `uv.lock` | analysis-dependent |
| Licence | PBS project MPL-2.0 (its `LICENSE`); CPython PSF-2.0; PBS builds against **libedit**, not GNU readline, and disables `_gdbm` (PBS docs, running.html). Measured on this host: libedit, OpenSSL 3.5 (Apache-2.0), SQLite (public domain). Tcl/Tk is removed from the bundle | GPL-2.0-or-later with bootloader exception (compatible) |
| Size | larger (whole interpreter) | smaller |

The runtime installs **every** extra of `pyproject.toml` (the whole audited lock: no functionality is
dropped to shrink the installer). Every package that ships is judged by
`scripts/license_audit.py` again, from the built runtime's own `dist-info`
(`desktop/scripts/installer_notices.py`, §3.12). One modification: AeroSandbox's bundled UIUC
airfoil coordinate directory (`aerosandbox/geometry/airfoil/airfoil_database/`) is removed, after
`tests/test_desktop_runtime_policy.py` showed that no AeroForge code path reads it (static scan plus
an audit-hook run that imports every AeroForge module and starts the service); the removal is
recorded in the runtime's `RUNTIME.json`, the notices and the SBOM as a modification of the
MIT-licensed package.

### 3.3 Separate Cargo workspace (R1)
`desktop/src-tauri/Cargo.toml` declares its own `[workspace]`, with its own `Cargo.lock` and
`target/`. The root workspace members are explicit, so `cargo test --workspace` at the root never
builds Tauri. `scripts/check.sh` runs the desktop fmt, clippy and tests as separate steps (§7) and
the licence audit (`cargo deny`) on the desktop lock too.

### 3.4 Update signing keys (R5, R6)
- The production **public** key lives in `desktop/updater/pubkey.txt`, committed by the maintainer.
  It is absent on this branch, so a release build fails, by design.
- `build.rs` validation:
  - **Release build** (no `throwaway-test-key` feature): reads `desktop/updater/pubkey.txt` only.
    It refuses if the file is missing or empty, or contains a placeholder marker
    (`REPLACE`, `PLACEHOLDER`, `TODO`, `CHANGEME`, `EXAMPLE`). It refuses a key that is not a
    decodable minisign Ed25519 public key, a key whose untrusted comment marks it as a test key
    (`AEROFORGE THROWAWAY TEST KEY`), or a key equal to one published in Tauri documentation or
    plugin tests.
  - **Test build** (`--features throwaway-test-key`): takes the key from
    `AEROFORGE_TEST_UPDATER_PUBKEY`. The key must carry the test marker. The binary then shows
    "TEST BUILD — not for distribution", accepts only loopback endpoints, and may load an extra
    test CA. The release workflow refuses this feature.
- The runtime re-checks the embedded key with the same validator and disables the updater (with a
  visible reason) if it fails, so a binary built by other means cannot run the updater with a bad key.
- Test keys are generated at test run time in a temp directory (`tauri signer generate --ci`), are
  never committed, and are deleted afterwards.

### 3.5 Channels, manifests and hosting (R3, R4, R14)
- **Distribution**: GitHub Releases on `bradwasf/aeroforge` is the only distribution
  channel. Installers, update artifacts and the manifests are assets of its releases, and the
  updater reads them in the URL form Tauri's updater uses with GitHub Releases
  (`releases/latest/download/latest.json`). The repository becomes public later, by the maintainer's
  action; the implementation creates no release, tag or workflow run and publishes nothing.
- **Tags**: `vX.Y.Z` = stable; `vX.Y.Z-beta.N` (or `-rc.N`) = beta (GitHub prerelease).
- **Manifests** (Tauri static JSON, `platforms.<os>-<arch>` with `url` and `signature`):
  - stable: `https://github.com/bradwasf/aeroforge/releases/latest/download/latest.json`.
    `/releases/latest` is the newest *published, non-prerelease* release, so the manifest goes live
    exactly when the maintainer publishes the draft (§5.3).
  - beta: `https://github.com/bradwasf/aeroforge/releases/download/channel-beta/latest.json`, a
    pointer release that the maintainer updates explicitly after publishing a beta
    (`desktop/scripts/promote_beta.py`, which verifies signatures before uploading).
  - The beta channel checks both manifests and offers the higher version, so beta users also get
    stable releases. The version comparator is strict "greater than"; downgrades are never offered.
- **Assets per release**: installers (`.dmg`, `-setup.exe` NSIS, `.deb`, `.rpm`), update
  artifacts (`.app.tar.gz`, NSIS `-setup.exe`, `.deb`, `.rpm`) with their `.sig`, `latest.json`,
  `SHA256SUMS`, and release notes from `docs/release/notes/<version>.md`.
- **Windows installer**: NSIS only. WiX/MSI requires numeric-only pre-release identifiers, which do not
  fit `-beta.N`.
- **Private repository (R14)**: release assets of a private repository need an authenticated
  request; the updater sends none and must never carry a token. While the repository is private, the
  update check fails (silently, §3.9) and testers install manually. Nothing changes in the app
  at public release: the same URLs then work.

### 3.6 Transport (R5)
- Release builds accept only `https` endpoints and download URLs whose host is in
  `{github.com, objects.githubusercontent.com, release-assets.githubusercontent.com}`.
  GitHub redirects asset downloads to its CDN.
- Redirects must stay on https; at most 5 hops.
- Timeouts: 15 s for the check, 30 min for the download.
- `no_proxy` is not forced: the system proxy is honoured (plugin default `system-proxy`).

### 3.7 Data preservation, migrations and rollback (R8)
Two stores, one convention:

| Store | Owner | Versioned file | Mutable files backed up |
|---|---|---|---|
| desktop settings | Rust shell | `<data>/desktop-settings.json` (`schema_version`) | that file |
| AeroForge home (projects, execution settings, solver/graph configuration) | Python | `<home>/datastore.json` (`data_version`) | everything except the content-addressed, immutable `projects/*/revisions/` and `projects/*/results/` |

The protocol is the same for both:
1. read the version;
2. if it is **newer** than this build supports → **downgrade guard**: never write, start with the data
   untouched (desktop settings: in-memory defaults, read-only; home: the service is not started),
   and offer to restore a backup;
3. if it is older → **backup** to `<data>/backups/<UTC timestamp>-<from>-to-<to>-<app version>/` with
   a `manifest.json` holding the SHA-256 of every file → **migrate** each step (pure functions) →
   write atomically (temp file + rename) → **verify** (re-read and validate);
4. if any step fails → **restore** from the backup and verify the hashes; start with the
   pre-migration data and show the error.

Rollback:
- *App version*: reinstall the previous version (installers stay on GitHub Releases). On macOS and
  Linux, the shell also keeps the previous app's update artifact only if the user asks — not by default
  (size).
- *Data*: the previous version's downgrade guard detects the newer data and offers the pre-migration
  backup, which is in the old format. The restore is also available from the command line:
  `python -m aeroforge.project.datastore restore` and the Updates window. See `docs/release/recovery.md`.

The production migration chains start at version 1. The home's real step is 0 → 1: stamp an
unversioned (pre-desktop) home. Tests inject synthetic chains to exercise forward, failed, rollback
and downgrade paths. Test builds (`throwaway-test-key`) can add a synthetic desktop-settings step
1 → 2 through a compile-time feature, so that the N → N+1 lifecycle test performs a real migration.

### 3.8 No interruption of work (R9)
- New service endpoints (token-protected, so the Host, Origin, token, JSON and body-size checks
  apply unchanged):
  - `GET /api/activity` returns:
    - `busy`;
    - `active_jobs`: running jobs of every kind (analysis runs, experiments, reports);
    - `dirty`;
    - `dirty_clients`: clients that reported unsaved work and have not expired.
  - `PUT /api/activity/clients/{client_id}` with `{dirty, detail}`: the IDE reports staged
    (uncommitted) parameter edits. Each report expires after 120 s, and the IDE refreshes it every
    30 s while edits are staged, and also for every draft the IDE registers (P-3).
  - `POST /api/activity/drain` with `{draining}` (human session only): while draining, new runs
    are refused with 503; the state expires after 60 s unless renewed (P-1).
- Install flow:
  1. The user chooses "Install".
  2. The shell calls `/api/activity`.
  3. If the service is busy, has unsaved edits or is unreachable, the install is **deferred**. The
     window shows what is running.
  4. The shell polls every 30 s.
  5. When the service is idle, the shell asks the user again. It never installs without that
     confirmation.
  6. Only after the confirmation does it drain the service and check `/api/activity` again; if
     anything appeared it undrains and defers. Otherwise it stops the sidecar gracefully
     (SIGTERM; a kill only after `STOP_GRACE` = the server's `SHUTDOWN_GRACE_S` + 5 s, one
     contract checked by a unit test, O3), installs and restarts. A failed install restarts the
     service and reports only what is known (P-2).
- A shell-side unit test asserts that `install` is unreachable unless `activity.busy == false` and a
  confirmation token from the user is present.
- The service never outlives the shell: the shell catches SIGTERM/SIGINT/SIGHUP (Windows
  console events) and drains and stops the service; for SIGKILL or a crash the service,
  started with `--exit-with-parent-pipe`, notices end-of-file on the stdin pipe only the shell
  holds (or its parent watchdog fires, armed at start-up with the shell's PID from
  `--parent-pid`) and shuts down gracefully. Every service shutdown is bounded: at most
  `SHUTDOWN_GRACE_S` = 10 s for open connections (uvicorn `timeout_graceful_shutdown`), then
  they are cancelled; the cleanup always runs and removes only the files this service wrote.
  On Windows every child process starts with `CREATE_NO_WINDOW` (`service::command`): no
  console window exists that could be closed to end the service without its cleanup.
  Lifecycle L13a/b/c.
- Running jobs do not extend a shutdown (DV-20): it cancels them first, and the 10 s bound
  covers jobs and connections together; a node that ignores cancellation is abandoned and the
  service exits with code 1 after its cleanup. One service per home: the service holds an OS
  lock on `<home>.lock` (beside the home) until it exits, released by the OS even on SIGKILL;
  a second service waits up to `SHUTDOWN_GRACE_S` + 10 s for it, then exits with code 4, and
  `aeroforge-datastore migrate`/`restore` take the same lock. On POSIX the service also locks
  the home directory, so a deleted lock file never lets a second service in (DV-34); a home
  where neither lock can be taken (no lock support) is served with a one-line warning
  (DV-26). On POSIX a reaper process outside the service's interpreter kills a service still
  running 11.5 s after the shell is gone (a node holding the GIL, DV-28); on Windows the 10 s
  bound holds only for nodes that release the GIL. Lifecycle L13d;
  `tests/test_service_lifetime.py`, `tests/test_home_lock_robust.py`.
- One app instance per data folder (DV-31, the round-2 O-8 property): the shell holds an OS
  lock on `<app data>/instance.lock` (`instance.rs`). A second launch on the same data folder
  starts no service and reads no token: it asks the running instance to come to the front
  (`instance.activate`, acknowledged by removal), logs that AeroForge is already running with
  this data folder ("already in use"), and exits; without an answer within 5 s it shows that
  message in its own window. An exiting instance stops answering (the restart after an update
  starts the new process just before the old one exits), and a new instance retries the lock
  for 1 s before and 20 s after asking, so it takes over instead of handing off to an instance
  that is going away. The token handshake is bound to the shell's own child: the
  service prints `aeroforge-server: ready pid=<pid> token-sha256=<16 hex>` on the shell's
  pipe, and the shell takes the token file only if the PID is its child's and the digest
  matches. A service that finds the home held (exit 4) and a migration that does (`home_in_use`)
  are both reported as "already in use", never as data needing attention; when the holder is
  a restore or migration reporting progress (issue #152), the migration waits for it while it
  progresses (stale: no progress for 120 s), the starting window shows its progress
  ("restoring backup: x of y files"), and a wait that still ends says what that process was
  doing instead. Lifecycle
  `verify_desktop_orphans_live.py::test_o8a/o8b`, `verify_desktop_r4_live.py::test_dv31_*`.

### 3.9 User control and offline operation (R4, R10)
- `auto_check: "ask" | "on" | "off"`. The default `ask` makes **no network request**. On first run,
  the Updates window asks once. The setting is persisted in desktop settings.
- Automatic checks happen at most once per 24 h and 30 s after start. They never block start-up.
  Errors are logged locally and shown only in the Updates window.
- "Check for updates…" is in the app menu and the Updates window. "Download manually" opens the
  Releases page in the system browser (manual install path).
- When an update is found: the menu item reads "Update available: vX", the Updates window opens
  without stealing focus, and the download shows progress.
- Nothing in the app needs the network apart from the update check.

### 3.10 No telemetry (R11)
What the update check sends — nothing else, and only when checks are enabled:
1. A TLS connection to `github.com` (then GitHub's CDN for the download). The server sees the
   source IP address and the TLS client hello.
2. `GET <manifest URL>` with exactly `user-agent: tauri-plugin-updater/2.14.1`,
   `accept: application/json` and `host` — **measured** in lifecycle test L10b, which records every
   request header at the local server; nothing else is sent. No version, target or architecture:
   AeroForge URLs use no `{{…}}` variables.
3. On download: `GET <artifact URL>` with the same User-Agent and
   `Accept: application/octet-stream`.

There are no cookies, no identifiers and no tokens. The beta channel makes two manifest requests.
Guard: `scripts/check_no_telemetry.py`, run in the gate, does the following:
- fails on analytics, crash-reporting or telemetry dependencies in Cargo, npm or Python locks (a
  deny-list of known crates and packages, for example `sentry*`, `posthog*`, `segment`,
  `mixpanel`, `amplitude`, `bugsnag`, `datadog`, `opentelemetry` exporters, `tauri-plugin-aptabase`);
- fails on updater URL templates (`{{current_version}}`, `{{target}}`, `{{arch}}`,
  `{{bundle_type}}`);
- allows outbound URLs in desktop code only from an allow-list, and fails on beacon/analytics
  APIs or external fetches in the web IDE sources.
- (Custom request headers are not scanned for; the measured request in L10b is the check that
  none are added.)

A Rust unit test asserts that the configured endpoints contain no template variables and no query
string.
Maintainer analytics are limited to GitHub's aggregate download counts
(`gh api repos/bradwasf/aeroforge/releases --paginate --jq '...download_count...'`, see `docs/release/`).

### 3.11 Version: single source of truth (R4)
- The top-level `VERSION` file holds a SemVer string.
- `scripts/version.py check` verifies that all of these agree with it:
  - root `Cargo.toml` `[workspace.package].version`;
  - `pyproject.toml` `[project].version`, in its PEP 440 form (`1.2.0-beta.3` → `1.2.0b3`);
  - `web/package.json` and `web/package-lock.json`;
  - `desktop/package.json` and `desktop/package-lock.json`;
  - `desktop/src-tauri/Cargo.toml`;
  - `tauri.conf.json`.
- `scripts/version.py set X.Y.Z` rewrites them all.
- The release workflow additionally requires `tag == "v" + VERSION`.

### 3.12 Installers: what ships and how it is checked (R15)
Each installer contains, and the user installs nothing else by hand:
- the shell, the AeroForge Rust extension (in the AeroForge wheel), the private Python runtime with
  the locked dependencies (§3.2) and the built IDE;
- the essential solvers: AeroSandbox and NeuralFoil (Python, in the runtime), and **XFOIL 6.99 and
  AVL 3.52** once feat/avl-xfoil (their build scripts and adapters) is merged:
  `desktop/scripts/build_solvers.py` builds them with the project's scripts, links the Fortran
  runtime statically (`-static-libgfortran -static-libgcc`, plus `-static-libquadmath` where the
  toolchain has libquadmath, i.e. not aarch64 Linux, issue #80; the binaries then depend only on
  the OS C library, checked with `otool -L` / `readelf -d` and `ldd`), and places them in
  `<runtime>/tools/bin`, found by the service through `AEROFORGE_TOOLS_DIR` (set by the shell).
  On macOS they target the app's minimum, macOS 26.0: Homebrew's GCC runtime archives
  `libgfortran.a` and `libquadmath.a`, which are linked statically, are built for macOS 26.0
  (measured member by member; Homebrew GCC 16.2's `libgcc.a` measures 11.0), so that is the
  solvers' real floor whatever their own `minos` says. `--strict` measures each binary together with those archives (`os_floor.py`) and fails if
  anything needs more than the stated minimums (§3.15). Windows: XFOIL/AVL are not built
  yet (no Fortran toolchain in the workflow); the Updates window shows a guided install
  (`docs/install/solvers.md`) until T23 components provide them;
- **GPL compliance**: XFOIL/AVL (GPL-2.0-or-later) ship with their complete corresponding source in
  the same installer (`<runtime>/tools/source`: verified upstream tarballs, patches, build scripts,
  flags), so no written offer is needed. AeroForge itself (GPL-3.0-or-later) ships `LICENSE`; its
  source is the tagged repository (a written offer is in the notices while the repository is
  private);
- **notices and SBOM per installer** (`installer_notices.py`): Rust crates for the target
  (`cargo metadata`), every Python distribution in the built runtime, CPython and the libraries PBS
  links, the npm production closure of the IDE, the solvers and the GCC runtime (with the Runtime
  Library Exception), and the modifications. Output: `licenses/THIRD_PARTY_NOTICES.md`,
  `licenses/sbom.cdx.json` (CycloneDX 1.5) and `licenses/LICENSE` inside the app; the workflow also
  attaches the notices and SBOM to the release. The step fails on a licence violation, an
  unacknowledged needs-review, or a test-only package in the runtime.

Isolation (all platforms): no global changes. The app does not touch the system Python, `PATH`,
shell files or registry keys other than its own uninstall entry; the runtime is private and started
with `-I`. Windows: NSIS `installMode: currentUser` (per-user, no administrator), WebView2 via the
embedded bootstrapper. macOS: drag-to-Applications (or any folder). Linux: `.deb`/`.rpm`, installed
system-wide; an update installs the new package with `dpkg -i`/`rpm -U` through pkexec or sudo
(tauri-plugin-updater 2.14.1), so it asks for administrator rights. That path has not been tested
end to end on Linux. There is no AppImage: Tauri's linuxdeploy step rewrites the bundled runtime's
libraries and bundles host libraries the notices do not cover (`docs/release/third-party.md`). **Uninstall removes the app and keeps user data** (`<app data>/home`, settings,
backups, components): tested as L11 (§6.2).

Offline installer variants: macOS `.dmg`, Linux `.deb`/`.rpm` and the Windows installer
contain everything except, on Windows, the WebView2 runtime, which Windows 10/11 normally provide;
`*-offline-setup.exe` additionally embeds the WebView2 offline installer (about +127 MB,
`tauri.windows-offline.conf.json`). Measured sizes: `docs/release/sizes.md`.

### 3.13 Components pre-seeding (T23 adapter)
The component manager (T23, feat/component-manager, `docs/design/component-manager.md`) owns the
component format; this branch invents none. Its contract for installers: ship an official,
maintainer-signed bundle as `<resources>/components/components.tar` and run
`python -I -m aeroforge.components import-bundle <bundle> --json` once on first start, with the
store under the app's local data directory (`AEROFORGE_COMPONENTS_DIR` unset).
- `desktop/scripts/components_bundle.py` (release build step): T23 absent → nothing to bundle (the
  interim path is §3.12's `<runtime>/tools`); T23 present → a bundle made and signed with T23's
  tooling is required (exit 2 without one), sanity-checked (`index.json` + `index.json.minisig`) and
  placed as the resource. Signature verification stays with the manager at import time.
- `service.rs` `import_components`: runs only if the bundle exists and the runtime has the component
  manager, once per (app version, bundle size) marker; a failure is logged and the app still
  starts (the solvers are then missing, not the app).

### 3.14 Activity and launch-code integration with the service and web IDE
Service/web changes made on this branch relative to feat/web (all behind the existing
Host/Origin/token guard; the existing security tests pass):
- service: `aeroforge.service.activity` and `service.py` (activity registry), routes and schemas in
  `aeroforge.server.app` / `schemas.py` (§3.8), `aeroforge.project.datastore` (home versioning,
  backup, migrate, restore, downgrade guard, CLI) and a guard in `aeroforge.server.cli` that refuses
  to serve a home written by a newer AeroForge;
- web: `src/state/dirty.ts` (dirty-state reporting) and its call in `main.tsx`,
  `reportClientState` in `src/api/client.ts`, the `aeroforge:launch` listener in `src/api/auth.ts`,
  and `src/api/schema.gen.ts` regenerated from the new OpenAPI (`npm run check:api`).

### 3.15 Platform minimums
The supported OS minimums are the highest floor measured on anything the app ships, never an
assumption: `desktop/scripts/os_floor.py` reads Mach-O `LC_BUILD_VERSION`/`LC_VERSION_MIN_MACOSX`
(every slice of a universal file, every member of a static archive), ELF `GLIBC_*`/`GLIBCXX_*`
version needs, PE version fields and wheel platform tags. The values are stated once, in
`desktop/platform-minimums.json` (equal to #38's `packaging/components/platform-policy.json`, which
becomes the single source when it merges), and `tests/test_platform_minimums.py` keeps every
statement equal to it: `tauri.conf.json` `minimumSystemVersion`, `build_solvers.py`, the release
runners, the Linux Dockerfile, the release notes and this document.

Measured 2026-12-10 (macOS: arm64 builds on this host; Linux: aarch64 build in the Ubuntu 22.04
baseline container; Windows: the locked wheels and CPython for `x86_64-pc-windows-msvc`):

| Component | macOS | Linux glibc | Windows |
|---|---|---|---|
| Tauri shell | = the stated minimum (Rust's `MACOSX_DEPLOYMENT_TARGET` follows `minimumSystemVersion`) | 2.34 | Windows 10 (Rust ≥ 1.78 `*-windows-msvc` targets) |
| WebView | system WKWebView | WebKitGTK 4.1, the system's (deb/rpm dependency) | WebView2 ≥ 110: Windows 10 or later |
| CPython 3.13 (python-build-standalone) | 11.0 | ≤ 2.34 | PE fields ≤ 6.2 |
| Wheels | 11.0 (most), 12.0 (pyarrow), 14.0 (numpy, scipy) | ≤ 2.34; libstdc++ `GLIBCXX_3.4.22` | PE fields ≤ 6.0 |
| AeroForge native extension | 11.0 | 2.34 | (built on the runner) |
| XFOIL/AVL (`build_solvers.py`, GCC runtime linked statically) | **26.0**: every object in Homebrew GCC 16.2's `libgfortran.a` and `libquadmath.a` (its `libgcc.a`: 11.0) | ≤ the build host (2.35 on the baseline) | not built yet |
| Solver component payloads (#38) | **26.0** (same GCC runtime) | **2.38** (`gcc:14` build image) | — |
| **Minimum (maximum of the above)** | **macOS 26.0** | **glibc 2.38** | **Windows 10** |

Consequences: macOS before 26.0 is unsupported, and on Intel only
the four Intel Macs that run macOS 26 qualify (it is the last macOS for Intel); Linux needs glibc
2.38 or later (Ubuntu 24.04, Debian 13, Fedora 39, RHEL 10; not Ubuntu 22.04, Debian 12 or
RHEL 9). The Linux build host stays Ubuntu 22.04 (glibc 2.35): never newer than the floor, so the
build cannot raise it, and still maintained; no maintained image has exactly glibc 2.38 (Ubuntu 24.04 has 2.39; Ubuntu 23.10
and Fedora 39 are end-of-life). Enforcement: `build_solvers.py --strict`, the release workflow's
floor step on every target's output (on Linux the runtime, the shell and the package payloads), lifecycle L14 on
fresh macOS builds, and the Linux container's floor stage. Lowering a minimum later means
rebuilding on older toolchains, never reducing solver fidelity.

## 4. Threat model (update path)

### 4.1 Assets
- integrity of the code users run;
- the updater signing key;
- user data (projects, settings, solver configurations);
- the user's work in progress;
- user privacy.

### 4.2 Threats and mitigations

| # | Threat | Mitigation | Residual |
|---|---|---|---|
| T1 | Network attacker modifies manifest or artifact | HTTPS with OS trust store; minisign over the artifact; https-only redirects | — |
| T2 | Tampered/compromised manifest offers an *older* signed build (rollback) | strict-greater comparator; `requireSignedVersion` binds the signature to the announced version | — |
| T3 | Freeze attack (manifest withheld or kept stale) | the manifest is unsigned and has no expiry in Tauri's format; the "last successful check" time is shown | users may miss updates during an attack; documented |
| T4 | Attacker replaces a release asset on GitHub (account or token compromise) | the artifact signature fails without the offline key; the key is never on GitHub (no secret, no job) | a stolen key **and** asset write together defeat this → key hygiene (§4.3) |
| T5 | Malicious dependency or build script exfiltrates the signing key in CI | the key never reaches CI (signing runs offline on the maintainer's machine); the workflow reads no secrets. Locally, `sign_release.py` runs outside the project environment (`uv run --no-project`), with `npm ci --ignore-scripts` and the pinned CLI | the pinned tauri CLI and the maintainer's machine are trusted |
| T6 | Workflow tampering (unpinned or modified actions; a token with `workflow` scope, DV-2) | every action pinned by full commit SHA; `permissions: {}` at the top level, `contents: read` per job, `contents: write` only in `release`; tags and `workflow_dispatch` only; no secrets to steal | a tampered workflow can build tampered *unsigned* artifacts: the maintainer reviews workflow changes before signing and can `--compare` with their own build |
| T7 | CI publishes a release without approval | CI creates only a **draft**; the stable manifest is reachable only after a human publishes; the beta pointer moves only by maintainer command | — |
| T8 | Placeholder, test or missing public key shipped | `build.rs` refusal (§3.4); runtime re-check; workflow guard step | — |
| T9 | Update interrupts a simulation or loses unsaved edits | activity check, deferral, explicit confirmation, drain + re-check before the stop (P-1), restart after a failed install (P-2), every registered IDE draft reported (P-3) (§3.8) | work done outside the IDE (CLI against the same home) is not reported; a tab whose report lapsed is not seen |
| T10 | Update corrupts or migrates data irreversibly | backup + verify + restore; downgrade guard (§3.7) | disk full during backup → migration aborted, data untouched |
| T11 | Local process or web page abuses the API used for activity checks | the service's existing Host/Origin/token guard; the token never leaves the shell and the IDE tab | — |
| T12 | Telemetry or fingerprinting introduced later | no-telemetry check in the gate; documented request contents | — |
| T13 | Privilege escalation through the updater on macOS (admin prompt when the app is in a root-owned location) | plugin asks the OS for authorisation; AeroForge does not add helpers | — |
| T14 | Unsigned binaries (no Apple/Windows certificates yet) | documented Gatekeeper/SmartScreen behaviour; SHA-256 sums and minisign signatures published; platform signing will run on the maintainer's machine when certificates exist | users must verify sums manually until code signing exists |

### 4.3 Key management (summary; procedures in `docs/release/`)
- **Generation**: the maintainer generates the key offline, with a strong password:
  `npx tauri signer generate -w <offline path>`. The maintainer, not CI and not an agent, commits
  `desktop/updater/pubkey.txt`.
- **Backups**: `age` (or `gpg --symmetric`) encrypted copies on two offline media; the passphrase is
  stored separately.
- **Use**: only on the maintainer's machine, by `scripts/release/sign_release.py` (key from a
  file path, password from a prompt). Never a GitHub secret of any kind (verification report
  DV-2: on GitHub Free a private repository has no reviewer-protected environments, and a token with
  the `workflow` scope can run any workflow with the repository's secrets).
- **Rotation**: Tauri embeds one public key. Rotation steps:
  1. release **R_t**, signed with the **old** key, that embeds the **new** public key;
  2. wait until most users have R_t;
  3. release R_t+1 and later, signed with the new key.
  
  Users who skip R_t cannot verify R_t+1. They must install manually, or the maintainer keeps
  publishing old-key-signed builds for a transition period. On compromise, users cannot be told
  safely through the updater: publish a manual-install advisory.
  The detailed procedure is in `docs/release/key-management.md`.

## 5. Release pipeline (R2, R3, R7, R13)

`.github/workflows/release.yml`. It is **not run** by the implementer.

### 5.1 Triggers and permissions
- `on: push: tags: ['v[0-9]+.[0-9]+.[0-9]+', 'v[0-9]+.[0-9]+.[0-9]+-*']` and `workflow_dispatch`
  (dispatch runs verify, build and lifecycle only; it **never** signs or creates a release).
- `permissions: {}` at the workflow level; each job asks for `contents: read`; only `release` asks
  for `contents: write`.
- `concurrency` per ref. No `pull_request` or `push` to branches (development checks remain local via `scripts/check.sh`).

### 5.2 Jobs
1. `verify` (Linux): runs the following checks:
   - version consistency, and tag = VERSION;
   - production public key present and valid;
   - no-telemetry check;
   - the full `scripts/check.sh`.
2. `build` (matrix):

   | Target | Runner |
   |---|---|
   | `aarch64-apple-darwin` | `macos-26` (its Homebrew GCC targets the stated minimum, macOS 26.0) |
   | `x86_64-apple-darwin` | `macos-26-intel`. macOS 26 is the last macOS for Intel Macs, and only four Intel models run it (16-inch MacBook Pro 2019, 13-inch MacBook Pro 2020 with four Thunderbolt 3 ports, 27-inch iMac 2020, Mac Pro 2019), so with the 26.0 minimum the Intel build serves only those; it stays while GitHub offers an Intel runner |
   | `x86_64-unknown-linux-gnu` | `ubuntu-22.04` (glibc 2.35: the newest maintained image not newer than the glibc 2.38 floor; 24.04 has 2.39, and the images with exactly 2.38 are end-of-life) |
   | `aarch64-unknown-linux-gnu` | `ubuntu-22.04-arm` (same; listed for private repositories) |
   | `x86_64-pc-windows-msvc` | `windows-2022` (builds for the Windows 10 floor) |

   These are the targets of `licenses/policy.toml` `release_targets`. Each build job:
   - builds the Python runtime, the web dist and the bundles (after `chmod -R go-w` on the UI and
     runtime, so the installed UI is no more writable than the service's own code, MH-3);
   - produces installers and update artifacts that are **unsigned** (macOS: ad-hoc);
   - uploads them as workflow artifacts.

   No secrets.
3. `lifecycle` (`macos-26` and `windows-2022`): `lifecycle_test.py` with all three stages; builds
   N and N+1 with a throwaway key generated in the job, serves them over local HTTPS with a
   throwaway CA trusted only by the test binary, and runs the suite (§6). Linux has no driver yet
   (§8).
4. `release` (Linux, tags only, needs build + lifecycle): `python3 -I
   desktop/scripts/make_release.py --unsigned` (standard library, no project build) writes the
   manifest template `latest.unsigned.json` and `SHA256SUMS`; `gh release create --draft
   --verify-tag` creates a **draft** (prerelease for `-beta`/`-rc`) with every asset. No secret.
5. On the maintainer's machine, `scripts/release/sign_release.py`: downloads the draft, verifies
   `SHA256SUMS` and the template (version, URLs, platform ↔ file, hashes), optionally compares with
   a local build, signs each update artifact with `tauri signer sign --app-version`, writes
   `latest.json` and a new `SHA256SUMS`, verifies everything with `verify_release.py` against
   `desktop/updater/pubkey.txt`, and uploads after confirmation. It never publishes.

### 5.3 Maintainer approval gate (works on every plan)
- CI only ever creates an **unsigned draft** release. Drafts are visible only to users with write
  access, and nothing in an unsigned draft is accepted by an installed app.
- The maintainer:
  - signs the draft locally (§5.2 step 5);
  - downloads it again and verifies it (sums, signatures, smoke install);
  - **publishes it by hand** (web UI or `gh release edit vX --draft=false`);
  - for beta, runs `desktop/scripts/promote_beta.py vX` (verifies again, refuses a downgrade,
    dry run unless `--yes`).
- The stable manifest becomes reachable at the moment of publishing.
- The required-reviewer environment protection is optional. GitHub: "If you are on a GitHub Free,
  GitHub Pro, or GitHub Team plan, required reviewers are only available for public repositories",
  and "Users with GitHub Free plans can only configure environments for public repositories"
  (docs.github.com, Deployments and environments; Managing environments, read 2026-12-10). Where
  the plan supports it, an environment can be added to the `release` job; it does not replace
  offline signing.

### 5.4 Code signing (summary; details in `docs/release/code-signing.md`)
Not set up; nothing was purchased and the workflow holds no secrets. Releases are published unsigned
until certificates exist, and the release notes tell users how to open them: on macOS,
open the app once, then System Settings → Privacy & Security → "Open Anyway" (Control-click/right-
click → Open no longer bypasses Gatekeeper since macOS 15); on Windows, SmartScreen's "More info" →
"Run anyway". Unsigned macOS builds are ad-hoc signed, which Apple silicon requires. Certificates
may be bought later (Apple Developer Program, yearly; Windows: Azure Artifact Signing or an OV
certificate). Platform signing is therefore optional and conditional: it runs only when the
credentials are present, on the maintainer's machine, before the minisign step (Tauri signs a local
build when `APPLE_SIGNING_IDENTITY`/`APPLE_API_*` or a Windows `signCommand` are set; without them
the build is unsigned), unless the maintainer authorises otherwise; SignPath Foundation (Windows,
CI-based) is an option only after the maintainer authorises a public release. The updater signature
(minisign) is required in every case and unchanged. Linux: `SHA256SUMS`, minisign and optional
detached GPG signatures made locally.

## 6. Test plan (acceptance criteria fixed before implementation)

### 6.1 Automated in `scripts/check.sh` (every platform the gate runs on)
| ID | Test | Pass criterion |
|---|---|---|
| U1 | version consistency (`scripts/version.py check`), and its unit tests with a mismatching fixture | exit 0 on the tree; non-zero with the file and value named for each mismatch |
| U2 | public-key validator (Rust unit tests) | rejects missing, empty, placeholder, malformed, wrong algorithm, test-marked and documentation keys; accepts a freshly generated valid key |
| U3 | endpoint policy | non-https, non-allow-listed host, template variables and query strings rejected; channel URLs exact |
| U4 | desktop settings migration | forward v1→v2 (synthetic chain) with backup whose SHA-256 matches the original; failing step → original restored byte-identical; downgrade guard leaves a newer file byte-identical and reports it; restore from a backup |
| U5 | home datastore migration (pytest) | 0→1 real stamp; synthetic forward chain; failure mid-chain restores every file (hashes equal); downgrade guard refuses and the server refuses to start; `restore` CLI works; revisions/results untouched |
| U6 | activity endpoint (pytest) | lists running jobs of every kind, dirty clients with expiry; token, Host and Origin checks apply (401/421/403); agents cannot reach it |
| U7 | install gate (Rust unit) | install refused when busy, dirty, unreachable or unconfirmed; allowed only when idle **and** confirmed |
| U8 | no-telemetry check | passes on the tree; fails on a fixture with a denied dependency or a templated URL |
| U9 | desktop fmt, clippy `-D warnings`, cargo test; cargo-deny licences on the desktop lock | clean |
| U10 | web launch handoff and dirty reporting (vitest) | an `aeroforge:launch` event with a well-formed code starts the exchange, a malformed one is ignored; dirty PUT on staging/unstaging |

### 6.2 Lifecycle (`desktop/scripts/lifecycle_test.py`; macOS here and in the workflow, Windows in the workflow or a VM)
Setup:
- Generate a throwaway minisign key (marked test) and a throwaway CA plus server certificate for
  `127.0.0.1`, all in a temp dir.
- Build test version N (`0.0.1`) and N+1 (`0.0.2`, with the synthetic settings migration) with
  `--features throwaway-test-key`.
- Package the update artifact of N+1 and release it exactly as a real release is: `make_release.py
  --unsigned`, then `sign_release.py --from-dir … --no-upload` with the throwaway key.
- Serve the manifest and artifact from a local HTTPS server (Python `ssl`) on 127.0.0.1.
- The test binaries trust the CA only through `configure_client(tls_certs_merge)`, read from a path
  given by `AEROFORGE_TEST_EXTRA_CA`; that code exists only with the test feature.

**The system trust store is never touched.**

| ID | Scenario | Pass criterion |
|---|---|---|
| L0 | IDE sign-in | the IDE window exchanges a one-time launch code handed over in-page (`POST /api/auth/exchange` 200 in the service log); neither the code nor the token appears in the log |
| L1 | update N → N+1 over HTTPS | N detects 0.0.2, downloads with progress events, verifies, installs, restarts; the bundle's `CFBundleShortVersionString` = 0.0.2; N+1 reports its version |
| L2 | tampered artifact (one byte flipped, original signature) | install refused with a signature error; installed bundle unchanged (hash) |
| L3 | wrong key (artifact signed by a second throwaway key) | refused; bundle unchanged |
| L4 | signed-version mismatch (manifest says 0.0.3, artifact signed for 0.0.2) | refused (`SignedVersionMismatch`); bundle unchanged |
| L5 | HTTPS requirement | plain `http://` endpoint rejected at configuration; https server with a certificate from an untrusted CA (no extra CA) → check fails with a TLS error; download URL with `http://` rejected by AeroForge's policy |
| L6 | deferral | with a running service job, install is deferred (no install, the bundle unchanged); after the job ends and the user confirms, the install proceeds; with dirty client state likewise |
| L7 | migration + backup | N+1 migrates desktop settings v1 → v2 at first start, writes a backup whose hash equals the N-era file, and the home stays readable (projects listed by the service) |
| L8 | failed migration | N+1 with `AEROFORGE_TEST_FAIL_MIGRATION=1` restores the v1 file byte-identical and starts |
| L9 | rollback | reinstall N over N+1 (manual install path); N's downgrade guard refuses the v2 settings (file unchanged); restore of the pre-migration backup brings v1 back; N runs |
| L10 | offline | with auto-check off, no connection is attempted (the local server sees zero requests); positive control: with auto-check on, exactly one manifest request (headers recorded); with the server down, the check fails silently and start-up completes |
| L11 | uninstall | the app is removed (macOS: bundle deleted; Windows: silent NSIS uninstaller) and every user data file is still present |

The tests drive the real app through a test-only automation hook (`AEROFORGE_TEST_AUTOMATION=<script>`,
compiled only with the test feature), which writes JSON events to a log file. "User confirmation" in
L6 is given by that script, and the test asserts that the confirmation was requested.

Stages, so the same scenarios run where no toolchain exists: `build` (keys, runtime, N and N+1,
update artifact), `prepare` (throwaway CAs/certificates and the signed manifests for a fixed port,
47690, into `<work>/prepared`: **no signing keys**), `run` (serve `prepared` on 127.0.0.1 and run
the scenarios; needs only Python 3.11+ and the prepared directory). Platform drivers: macOS copies
the `.app`; Windows runs the NSIS installer silently (`/S`, per-user), reads the version from its
HKCU uninstall entry, rolls back by uninstall + install of N, and refuses to touch an AeroForge
installation that is not one of its own test versions.

### 6.3 Linux in Docker (if available)
- Container: Ubuntu 22.04 (arm64, the host's architecture; the Linux release baseline, §3.15),
  built from a Dockerfile in `desktop/docker/`. It bundles a deb and an rpm; its "OS floor" stage
  measures the deb (the rpm carries the same files) against the stated glibc minimum.
- Runs: desktop crate fmt, clippy and tests, and the Python and Rust migration unit tests.
- Only images and containers created by this task are removed.

### 6.4 Not testable here (run by the workflow, not run by us)
- Windows (NSIS install mode, app exit during install) — the Windows driver has not run yet.
- macOS x86_64 and Linux x86_64.
- Real code signing and notarisation (no certificates).
- The real GitHub endpoints (private repository; nothing published).

### 6.5 Windows lifecycle in a VM (prepared, not run here)
A Windows 11 ARM64 VM will be created later; the implementer does not create or start one.
What the run needs (procedure in `docs/release/testing.md`):
1. **Installer artifacts**: the `prepared/` directory from `--stages build,prepare` run **on
   Windows** (the NSIS test installers N and N+1 are Windows builds; they cannot be cross-built on
   macOS). Either the workflow's `lifecycle` job (its artifact) or a Windows build machine.
2. **Test keys**: none in the guest. `prepared/` holds only signatures and public data plus a
   2-day throwaway TLS certificate/key for 127.0.0.1; the minisign test keys stay on the build side
   and are deleted there.
3. **Manifest server**: none on the host. The run stage serves `prepared/serve` itself on the
   guest's own 127.0.0.1:47690 (the port baked into the signed manifests), so no host↔guest network
   path is needed.
4. In the guest: Python 3.11+ (python.org installer, per-user) and `lifecycle_test.py`; run
   `python lifecycle_test.py --stages run --work <dir containing prepared>`. Port 47610 must be free.

## 7. Gate integration
`scripts/check.sh` gains:
- `version consistency`;
- `no telemetry`;
- `desktop: fmt`, `desktop: clippy`, `desktop: test`, using a shared `desktop/src-tauri/target`, an
  incremental build of about 1–2 min warm;
- full mode only: `desktop: cargo deny` (on the release targets of `licenses/policy.toml`, so a
  wasm32-only data crate that never ships is not judged), and `desktop: clippy` with the test
  features and a throwaway key generated in a temp directory that is deleted afterwards.

The lifecycle test is too slow for every gate run (two release builds). It runs on demand with
`desktop/scripts/lifecycle_test.py` and in the release workflow.

## 8. Known limitations (accepted, documented)
- The update manifest is not signed and has no expiry (freeze attack, T3).
- The bundles are large, because the Python runtime is included.
- No delta updates.
- Private repository: no auto-update until the repository is public (R14).
- Windows and the other architectures are tested only by the workflow, which has not been run.
- Linux has no lifecycle driver: the deb/rpm self-update (pkexec or sudo) has not been run end to
  end; Linux is covered by unit tests in Docker, the local test-key build and an install smoke test.
- Windows ships without XFOIL/AVL until a Windows Fortran build or T23 components exist (guided
  install meanwhile).
- Linux aarch64: feat/avl-xfoil's XFOIL build passes `-m64` (upstream makefile) and fails with
  gfortran on aarch64 (measured in Docker); its `--strict` release step fails until that script is
  fixed.
- Unsigned builds trigger Gatekeeper and SmartScreen warnings until certificates are added.

## 9. Sources
Recorded in `SOURCES.md` (T21 block), with the URLs read and the date:
- Tauri updater plugin documentation and source;
- Tauri sidecar and resources documentation;
- Tauri signing documentation for macOS, Windows and Linux;
- GitHub documentation on environments and plan availability, hosted runners, release asset
  download, download counts, draft releases, and Actions hardening;
- Apple notarisation and Gatekeeper;
- SignPath Foundation;
- Microsoft Trusted Signing and SmartScreen;
- python-build-standalone licensing;
- PyInstaller licence;
- uv Python downloads;
- minisign;
- age.
