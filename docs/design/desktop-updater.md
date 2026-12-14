# Design: desktop application, secure updater and release pipeline (T21)

Module documentation: `docs/modules/desktop.md`. Covers the desktop shell, bundled
service, signed updater architecture, and release approval / key-management model.
Evidence sources are listed in §9 and recorded in `SOURCES.md`. Facts marked *(source)* were read
in the dependency source code at the pinned version, under `~/.cargo/registry/src/*/`.

## 1. Requirements (binding) and where each is met

| # | Requirement | Where |
|---|---|---|
| R1 | Native Tauri v2 updater; Python service as sidecar with a packaged Python; licences; desktop Rust kept out of the main workspace | §2, §3.1–3.3, §7 |
| R2 | Releases are built only by the local pipeline `scripts/release.sh` on the maintainer's machine; no GitHub Actions workflow builds, signs or publishes a release (the only workflow, `windows-tests.yml`, runs tests on `windows-ci/**` branch pushes and by hand, read-only, never triggered by us) | §5 |
| R3 | GitHub Releases host installers, signed update artifacts, SHA-256 sums, notes, `latest.json` per channel | §3.5, §5 |
| R4 | One SemVer source of truth and a consistency check; stable and beta; notifications, progress, manual check, manual install | §3.5, §3.9, §3.10 |
| R5 | minisign signature verification, HTTPS only; release builds refuse a missing, test or placeholder key | §3.4, §3.6 |
| R6 | We never see a production key; maintainer procedures; throwaway test keys only | §3.4, `docs/release/` |
| R7 | Explicit maintainer approval before publishing | §5.3 |
| R8 | Data preserved across updates: versioned migrations, automatic backup, recovery, rollback, tests | §3.7 |
| R9 | Never interrupt jobs or unsaved work; ask the service; defer until the user confirms when idle | §3.8 |
| R10 | Auto-check can be disabled; manual install; fully offline; silent failures | §3.9 |
| R11 | No telemetry; document exactly what is sent; guard check | §3.10 |
| R12 | An end-to-end lifecycle test of install, update, refusal, migration, rollback and uninstall | §6 |
| R13 | Platform code-signing and notarisation documented; the pipeline works unsigned and no workflow holds a secret (signing runs offline on the maintainer's machine) | §5.4, `docs/release/code-signing.md` |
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

The runtime installs every extra of `pyproject.toml` except those listed in
`EXCLUDED_EXTRAS` of `desktop/scripts/build_runtime.py`, each with its reason and the on-demand
component that provides it instead. Today that is only `cad` (cadquery-ocp and vtk), the T23
component `cad` (`packaging/components/cad.json`), installed when the user asks; without it only
STEP export and STEP/IGES import are unavailable (`docs/release/sizes.md` §4). Every package that ships is judged by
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
    "TEST BUILD — not for distribution", accepts loopback endpoints (`127.0.0.1`, `localhost`,
    `[::1]`; `endpoints::loopback_allowed()`) **in addition to** the GitHub release hosts a
    release build accepts, and may load an extra test CA. `scripts/release.sh` builds with this
    feature only for `--test-key`, marks such a build `TEST-BUILD-NOT-FOR-RELEASE.txt`, and
    `--publish` refuses it.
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
3. if it is older → **backup** to a new folder `<UTC timestamp>-v<from>-to-v<to>-<app version>/`
   (for example `20261214T120000Z-v1-to-v2-9.8.7`; desktop settings under
   `<data>/backups/desktop-settings/`, `settings.rs`; the home under its backups directory,
   `aeroforge.project.datastore`, where the app version is omitted when unknown) with
   a `manifest.json` holding the SHA-256 of every file → **migrate** each step (pure functions) →
   write atomically (temp file + rename) → **verify** (re-read and validate);
4. if any step fails → **restore** from the backup and verify the hashes; start with the
   pre-migration data and show the error.

Rollback:
- *App version*: reinstall the previous version (installers stay on GitHub Releases). The shell does
  not keep the previous app's update artifact (there is no such setting).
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
    30 s while edits are staged, and also for every draft the IDE registers.
  - `POST /api/activity/drain` with `{draining}` (human session only): while draining, new runs
    are refused with 503; the state expires after 60 s unless renewed.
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
     contract checked by a unit test), installs and restarts. A failed install restarts the
     service and reports only what is known.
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
- Running jobs do not extend a shutdown: it cancels them first, and the 10 s bound
  covers jobs and connections together; a node that ignores cancellation is abandoned and the
  service exits with code 1 after its cleanup. One service per home: the service holds an OS
  lock on `<home>.lock` (beside the home) until it exits, released by the OS even on SIGKILL;
  a second service waits up to `SHUTDOWN_GRACE_S` + 10 s for it, then exits with code 4, and
  `aeroforge-datastore migrate`/`restore` take the same lock. On POSIX the service also locks
  the home directory, so a deleted lock file never lets a second service in; a home
  where neither lock can be taken (no lock support) is served with a one-line warning.
  On POSIX a reaper process outside the service's interpreter kills a service still
  running 11.5 s after the shell is gone (a node holding the GIL); on Windows the 10 s
  bound holds only for nodes that release the GIL.
- One app instance per data folder: the shell holds an OS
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
  doing instead.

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
   `accept: application/json` and `host`; nothing else is sent. No version, target or architecture:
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
- (Custom request headers are not scanned for; the lifecycle test records the request headers
  the update check sends.)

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
- `scripts/release.sh` additionally requires `tag == "v" + VERSION` (`scripts/release/release_tools.py versions`).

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
  yet (no Fortran toolchain on the Windows build VM); the Updates window shows a guided install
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
  `licenses/sbom.cdx.json` (CycloneDX 1.5) and `licenses/LICENSE` inside the app; `scripts/release.sh`
  also attaches the notices and SBOM of each target to the release. The step fails on a licence violation, an
  unacknowledged needs-review, or a test-only package in the runtime.

Isolation (all platforms): no global changes. The app does not touch the system Python, `PATH`,
shell files or registry keys other than its own uninstall entry; the runtime is private and started
with `-I`. Windows: NSIS `installMode: currentUser` (per-user, no administrator), WebView2 via the
embedded bootstrapper. macOS: drag-to-Applications (or any folder). Linux: `.deb`/`.rpm`, installed
system-wide; an update installs the new package with `dpkg -i`/`rpm -U` through pkexec or sudo
(tauri-plugin-updater 2.14.1), so it asks for administrator rights. There is no AppImage: Tauri's linuxdeploy step rewrites the bundled runtime's
libraries and bundles host libraries the notices do not cover (`docs/release/third-party.md`). **Uninstall removes the app and keeps user data** (`<app data>/home`, settings,
backups, components).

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
Service/web changes made for the desktop app (all behind the existing Host/Origin/token
guard):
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
statement equal to it: `tauri.conf.json` `minimumSystemVersion`, `build_solvers.py`, the Linux
build container (the Dockerfile), the release notes and this document.

Measured 2026-12-10 (macOS: arm64 builds on this host; Linux: aarch64 build in the Ubuntu 22.04
baseline container; Windows: the locked wheels and CPython for `x86_64-pc-windows-msvc`):

| Component | macOS | Linux glibc | Windows |
|---|---|---|---|
| Tauri shell | = the stated minimum (Rust's `MACOSX_DEPLOYMENT_TARGET` follows `minimumSystemVersion`) | 2.34 | Windows 10 (Rust ≥ 1.78 `*-windows-msvc` targets) |
| WebView | system WKWebView | WebKitGTK 4.1, the system's (deb/rpm dependency) | WebView2 ≥ 110: Windows 10 or later |
| CPython 3.13 (python-build-standalone) | 11.0 | ≤ 2.34 | PE fields ≤ 6.2 |
| Wheels | 11.0 (most), 12.0 (pyarrow), 14.0 (numpy, scipy) | ≤ 2.34; libstdc++ `GLIBCXX_3.4.22` | PE fields ≤ 6.0 |
| AeroForge native extension | 11.0 | 2.34 | (built on the Windows build machine) |
| XFOIL/AVL (`build_solvers.py`, GCC runtime linked statically) | **26.0**: every object in Homebrew GCC 16.2's `libgfortran.a` and `libquadmath.a` (its `libgcc.a`: 11.0) | ≤ the build host (2.35 on the baseline) | not built yet |
| Solver component payloads (#38) | **26.0** (same GCC runtime) | **2.38** (`gcc:14` build image) | — |
| **Minimum (maximum of the above)** | **macOS 26.0** | **glibc 2.38** | **Windows 10** |

Consequences: macOS before 26.0 is unsupported, and on Intel only
the four Intel Macs that run macOS 26 qualify (it is the last macOS for Intel); Linux needs glibc
2.38 or later (Ubuntu 24.04, Debian 13, Fedora 39, RHEL 10; not Ubuntu 22.04, Debian 12 or
RHEL 9). The Linux build host stays Ubuntu 22.04 (glibc 2.35): never newer than the floor, so the
build cannot raise it, and still maintained; no maintained image has exactly glibc 2.38 (Ubuntu 24.04 has 2.39; Ubuntu 23.10
and Fedora 39 are end-of-life). Enforcement: `build_solvers.py --strict`, the floor step of
`scripts/release/build_target.sh` on every target's output (on Linux the runtime, the shell and the package payloads), lifecycle L14 on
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
| T5 | Malicious dependency or build script exfiltrates the signing key | the key never reaches GitHub (signing runs offline on the maintainer's machine); no workflow reads a secret. Locally, `sign_release.py` runs outside the project environment (`uv run --no-project`), with `npm ci --ignore-scripts` and the pinned CLI | the pinned tauri CLI and the maintainer's machine are trusted |
| T6 | Tampering with the build (modified build scripts; a token with `workflow` or `repo` scope) | no workflow builds or uploads release artifacts; release builds run only from a fresh `git archive` of the tagged commit on the maintainer's machine (`scripts/release.sh`); the remaining test workflow is read-only (`contents: read`), SHA-pinned and holds no secret | a tampered commit builds tampered artifacts: the maintainer reviews the changes since the previous release before tagging and signing |
| T7 | A release is published without approval | `scripts/release.sh --publish` creates only a **draft**, after the maintainer types the tag; the stable manifest is reachable only after a human publishes; the beta pointer moves only by maintainer command | — |
| T8 | Placeholder, test or missing public key shipped | `build.rs` refusal (§3.4); runtime re-check; preflight of `scripts/release.sh` (the key file must exist) | — |
| T9 | Update interrupts a simulation or loses unsaved edits | activity check, deferral, explicit confirmation, drain + re-check before the stop, restart after a failed install, every registered IDE draft reported (§3.8) | work done outside the IDE (CLI against the same home) is not reported; a tab whose report lapsed is not seen |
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
  file path, password from a prompt). Never a GitHub secret of any kind (a token with the
  `workflow` scope can run any workflow with the repository's secrets).
- **Rotation**: Tauri embeds one public key. Rotation steps:
  1. release **R_t**, signed with the **old** key, that embeds the **new** public key;
  2. wait until most users have R_t;
  3. release R_t+1 and later, signed with the new key.
  
  Users who skip R_t cannot verify R_t+1. They must install manually, or the maintainer keeps
  publishing old-key-signed builds for a transition period. On compromise, users cannot be told
  safely through the updater: publish a manual-install advisory.
  The detailed procedure is in `docs/release/key-management.md`.

## 5. Release pipeline (R2, R3, R7, R13)

The release pipeline is local: `scripts/release.sh`, documented step by step in
[`docs/release.md`](../release.md). It runs on the maintainer's machine and nothing in the cloud
builds, signs or publishes a release. (The GitHub Actions workflow `.github/workflows/release.yml`
that this section used to describe was removed; it had been superseded by the local pipeline.)

### 5.1 Triggers and permissions
- The maintainer starts the pipeline by hand on a clean checkout of a local tag that points at
  `HEAD`. Nothing triggers it, and it never creates or pushes a tag.
- It needs no GitHub permission until `--publish`, which uses the maintainer's own `gh` login to
  create a **draft** release (`gh release create --draft --verify-tag`), after the tag is on
  `origin` at the same commit and the maintainer has typed the tag to confirm.
- Development checks stay local (`scripts/check.sh`). The only workflow left,
  `.github/workflows/windows-tests.yml`, runs the Windows test suite on pushes to `windows-ci/**`
  branches and by hand (`workflow_dispatch`); it has a read-only token, every action pinned by
  full commit SHA, and no secret, and it builds, signs and publishes nothing.

### 5.2 Steps
1. **Preflight** (everything is checked and every failure listed before anything is built):
   - `uv sync` from the lock; a clean working tree; the tag exists locally and points at `HEAD`;
   - version consistency: tag = `v` + VERSION = `Cargo.toml` = `pyproject.toml` = `tauri.conf.json`
     (`release_tools.py versions`) plus `scripts/version.py check`;
   - the release notes `docs/release/notes/<version>.md`;
   - the production public key `desktop/updater/pubkey.txt` **exists and is not empty** (release
     builds only). The key's validity (decodable minisign Ed25519 key, no placeholder, no test
     marker, not a documentation key) is checked by `build.rs` when each target is built (§3.4), so
     a bad key stops the first build;
   - issue #60's installer bundling check, the components bundle (release builds), the third-party
     notices are up to date, each `--import` directory's build metadata, each `--lifecycle-report`,
     and, with `--publish`, the tag on `origin` at `HEAD`;
   - `cargo-cyclonedx` 0.5.2 or later for the source SBOMs (`scripts/generate_sbom.sh
     --check-tool`; release builds refuse without it, TEST builds warn). The source SBOMs are then
     written right after the preflight, before the gate and the builds, into `dist/<tag>/meta`
     (local records: not uploaded, not in `SHA256SUMS`).
2. **Licence report** (`scripts/license_audit.py`) and the **gate**: the full `scripts/check.sh`
   (which includes the no-telemetry check), run through `scripts/release/gate.sh`, or the log of a
   full gate of this exact commit (`--gate-log`).
3. **Builds**, each from a fresh `git archive` of the tagged commit, by
   `scripts/release/build_target.sh`:

   | Target | Where it is built |
   |---|---|
   | `aarch64-apple-darwin` | natively, on an Apple-silicon Mac (its Homebrew GCC targets the stated minimum, macOS 26.0) |
   | `x86_64-apple-darwin` | an Intel Mac (not built by the pipeline yet). macOS 26 is the last macOS for Intel Macs, and only four Intel models run it (16-inch MacBook Pro 2019, 13-inch MacBook Pro 2020 with four Thunderbolt 3 ports, 27-inch iMac 2020, Mac Pro 2019), so with the 26.0 minimum the Intel build serves only those |
   | `aarch64-unknown-linux-gnu` | the local Docker image `aeroforge-desktop-linux-test:22.04` (`desktop/docker/Dockerfile`, Ubuntu 22.04 with glibc 2.35: the newest maintained Ubuntu not newer than the glibc 2.38 floor; 24.04 has 2.39, and the releases with exactly 2.38 are end-of-life); deb and rpm, no AppImage |
   | `x86_64-unknown-linux-gnu` | the same Dockerfile built as a local amd64 image; blocked until the x86_64 wheels have their own licence inventory (`docs/release.md`) |
   | `x86_64-pc-windows-msvc` | the Windows VM, by hand with `build_target.sh`, then brought in with `--import` (builds for the Windows 10 floor) |

   These are the targets of `licenses/policy.toml` `release_targets`. Each build:
   - builds the Python runtime, the web dist and the bundles (after `chmod -R go-w` on the UI and
     runtime, so the installed UI is no more writable than the service's own code);
   - produces installers and update artifacts that are **unsigned** (macOS: ad-hoc), the notices
     and SBOM, the corresponding third-party source and the OS-floor report.
4. **Artifacts**: `desktop/scripts/make_release.py --unsigned` writes the manifest template
   `latest.unsigned.json` and `SHA256SUMS`, checked again by `release_tools.py verify-sums`.
5. **Signing**, only with key files the maintainer supplies at run time
   (`scripts/release/sign_release.py --from-dir … --no-upload`: signs each update artifact with
   `tauri signer sign --app-version`, writes `latest.json` and a new `SHA256SUMS`, and verifies
   everything with `verify_release.py` against `desktop/updater/pubkey.txt`; then minisign signs
   `SHA256SUMS`). Without keys the run prints an **UNSIGNED ARTIFACTS** banner; the draft can be
   signed later with `sign_release.py --tag`.
6. **`--publish`** (maintainer only): a **draft** release (prerelease for `-beta`/`-rc`) with every
   asset. It never publishes the draft, and it refuses to create one without a passing lifecycle
   report of this commit (`--lifecycle-report`) or an explicit `--skip-lifecycle REASON`, which is
   written into the draft's release notes (`docs/release.md`, "The lifecycle gate").

The lifecycle test (§6.2) is not run by `scripts/release.sh` (it needs two release builds of its
own); the maintainer runs it on macOS 26 and in the Windows VM before publishing
(`docs/release/process.md`, "Checklist before publishing") and passes its report to `--publish`.

### 5.3 Maintainer approval gate (works on every plan)
- The pipeline only ever creates a **draft** release. Drafts are visible only to users with write
  access, and nothing in an unsigned draft is accepted by an installed app.
- The maintainer:
  - signs the artifacts locally (§5.2 step 5);
  - downloads the draft again and verifies it (sums, signatures, smoke install);
  - **publishes it by hand** (web UI or `gh release edit vX --draft=false`);
  - for beta, runs `desktop/scripts/promote_beta.py vX` (verifies again, refuses a downgrade,
    dry run unless `--yes`).
- The stable manifest becomes reachable at the moment of publishing.

### 5.4 Code signing (summary; details in `docs/release/code-signing.md`)
Not set up; nothing was purchased and no workflow holds a secret. Releases are published unsigned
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

## 6. Tests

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

### 6.2 Lifecycle (`desktop/scripts/lifecycle_test.py`; macOS and Windows, locally or in a VM)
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

### 6.4 Not yet run
- Windows (NSIS install mode, app exit during install): in the Windows VM (§6.5).
- macOS x86_64 and Linux x86_64: no build host for them yet (§5.2).

### 6.5 Windows lifecycle in a VM
What a run in a Windows VM needs (procedure in `docs/release/testing.md`):
1. **Installer artifacts**: the `prepared/` directory from `--stages build,prepare` run **on
   Windows** (the NSIS test installers N and N+1 are Windows builds; they cannot be cross-built on
   macOS): a Windows build machine or the Windows VM.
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
`desktop/scripts/lifecycle_test.py`, before each release (§5.2).

## 8. Known limitations (accepted, documented)
- The update manifest is not signed and has no expiry (freeze attack, T3).
- The bundles are large, because the Python runtime is included.
- No delta updates.
- Private repository: no auto-update until the repository is public (R14).
- Linux has no lifecycle driver for the deb/rpm self-update (pkexec or sudo).
- Windows ships without XFOIL/AVL until a Windows Fortran build or T23 components exist (guided
  install meanwhile).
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
