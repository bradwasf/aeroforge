# Module: desktop app (`desktop/`)

Design (Tauri v2 shell, bundled Python service, signed updates, offline release
signing): `docs/design/desktop-updater.md`; maintainer procedures: `docs/release/`.

## Layout

```
desktop/
  src-tauri/          Tauri v2 shell; its own Cargo workspace, lock and target
    src/lib.rs        start-up (settings → home migration → components → service → IDE window),
                      menu, commands of the Updates & Data window
    src/service.rs    the Python sidecar: environment hardening, spawn, token, launch codes,
                      log filtering, home migration CLI, solver tools folder, T23 import
    src/updater.rs    tauri-plugin-updater: channels, HTTPS/redirect policy, deferral, install
    src/online_setup.rs  standalone first-install downloader
    src/settings.rs   versioned desktop settings with backup, migration, downgrade guard
    src/endpoints.rs  update URLs per channel and the transport allow-list
    src/pubkey.rs     updater public-key validation (shared with build.rs)
    src/automation.rs test-only automation hook (compiled only with throwaway-test-key)
    build.rs          refuses a release build without a valid production key
    tauri.conf.json, tauri.bundle.conf.json, tauri.windows-offline.conf.json
  ui/                 the local Updates & Data window (the only window with Tauri capabilities)
  updater/            pubkey.txt (production public key; maintainer only; absent until then)
  scripts/            build_runtime, build_solvers, installer_notices, components_bundle,
                      package_updates, online_setup, make_release, verify_release, promote_beta, testkeys,
                      lifecycle_test, os_floor, runtime_sizes, app_footprint
                      (signing: scripts/release/sign_release.py, offline on maintainer machine)
  platform-minimums.json  the stated OS minimums (measured maximum across shipped artifacts: macOS, glibc, Windows)
  tests/              lifecycle test plugin (test only)
```

## Online setup

The first-install ZIP contains a terminal program, the licence and notices. Extract it and
run `AeroForge-Setup` (`.exe` on Windows). It shows the URL, transfer size and destination,
then waits for confirmation. Use `--download-only` to save the package without opening it.
Setup writes into a new folder under `Downloads` or the user's home if that folder is absent.
After verification it asks macOS to open the DMG, Windows Explorer to open the installer, or
`xdg-open` to open the Linux package. If there is no handler, install the saved file manually.

The executable embeds the installer name, byte count and SHA-256. A download has to
match all three before setup gives the file its installer extension. Failed transfers are
discarded. The trust anchor is the initial ZIP, covered by release checksums. Verify that
archive before running it. The online path needs a public release and internet access.
For an offline install, use the existing full package, including the offline WebView2
variant on Windows. Both paths install the same application. No setup code runs at app
startup or during analysis.

The [Windows setup test](../../validation/reports/desktop.md#windows-x64-online-setup-2026-12-15)
checks the Internet zone marker and runs the NSIS installer silently. Windows treats
`lib` and `Lib` as the same directory, so cleanup matches Tcl's versioned `thread`
package to preserve the standard library's `threading.py`.

## Rust dependency minimum

The desktop workspace declares Rust 1.92, the highest minimum in its locked
normal and build dependencies, including Tauri 2.13.0 and wry 0.58.2.
The repository toolchain remains pinned separately in `rust-toolchain.toml`.
The main Rust workspace has its own dependency graph and minimum.

## Home lock errors

On POSIX, the service first locks the file beside the home and then the home
directory itself. If the directory lock raises `EBADF` or `EIO`, startup may
continue with a note only when the file is already locked, its directory entry
still identifies the locked file and the directory has shown no contention.
Otherwise startup exits with status 1 before serving. When only the file lock
is available, replacing it later can defeat exclusion. Keep that file in place.
Filesystems that explicitly report no locking support retain the documented
[unsupported filesystem behaviour](../api.md). See the
[desktop checks](../../validation/reports/desktop.md).

## How it runs

1. Desktop settings are loaded (migrated with a backup, or protected by the downgrade guard).
2. The AeroForge home is migrated with a backup (`python -m aeroforge.project.datastore migrate`).
3. On the first start of an installer that ships a T23 components bundle, it is imported.
4. The bundled Python runs `aeroforge.server.cli` on 127.0.0.1 with `--ui-dir` (the bundled
   IDE) and `--ui-origin` (its own origin) under `-I -B`. The port is 47610 when it is free;
   when something else listens there (a development service, another program), the shell picks
   a free loopback port by itself (`service::choose_port`), and if another program takes that
   port while the service starts (the service exits with code 5), it tries a new one, up to
   three times. A fallback port that worked is kept in the shell's own state
   (`<data>/state/desktop/fallback-port`, written by the shell, never by a person) and tried
   first next time, so the IDE keeps its origin, and the page state kept per origin, across
   starts. The token is only sent while the service the shell started is still running
   (`service::child_running`): once it has exited, its port may belong to another program. The token file (`api-token-<port>`), the IDE origin, the window's navigation
   allow-list and every request of the shell follow the port in use; Settings → About shows it
   read-only. Nobody edits a port: there is no port setting and no file to change. Only
   127.0.0.1 is ever bound. The service runs with an allow-listed environment (no
   `PYTHON*`, `OTEL*`, `DYLD_*` or `LD_*` variables; `service::sidecar_env`).
5. The shell mints a one-time launch code with the service token and hands it to the IDE page
   in-page after `load`; the IDE exchanges it. No code or token in URLs or logs.
6. Updates: off until the user allows checks (`ask`), at most daily; install deferred while the
   service reports running jobs or unsaved work, and always confirmed by the user.
7. On quit (or before an install) the shell closes the service's stdin pipe and sends SIGTERM,
   and kills it only after `service::STOP_GRACE`: the server's shutdown bound
   (`SHUTDOWN_GRACE_S` in `python/aeroforge/server/cli.py`, 10 s) plus 5 s, so its cleanup
   always runs first. The unit test `stop_grace_matches_the_server_contract` fails if the two
   drift apart.
8. The service never outlives the shell. On SIGTERM, SIGINT or SIGHUP (Windows: console
   Ctrl-C, close, logoff, shutdown) the shell drains and stops the service, then exits. If
   the shell cannot (SIGKILL, a crash), the service, started with `--exit-with-parent-pipe`,
   sees end-of-file on the stdin pipe only the shell held, or its parent watchdog fires (the
   shell states its PID with `--parent-pid`), and shuts down by itself within 10 s, open
   connections included, removing its token, launch-link and origin files. On Windows all
   child processes start with `CREATE_NO_WINDOW` (no console window to close).
9. A job never keeps the service alive: the shutdown cancels running jobs and exits
   within the same 10 s bound even if a node ignores cancellation. The service holds a lock
   on its home (`<home>.lock`) until it exits, so an app restarted while the old service is
   still shutting down waits for it (up to 20 s) instead of running a second service on the
   same data. On macOS
   and Linux a reaper process ends a service that a node holding the Python GIL would keep
   alive (11.5 s after the shell is gone); on Windows the bound needs nodes that release the
   GIL. No node process or solver subprocess outlives the service (issue #120). A graceful
   shutdown kills their trees through job cancellation. If the service itself is killed, the
   reaper kills the trees the service reported running. On Windows, kill-on-close Job Objects
   do this: closing a job ends its whole tree. See docs/modules/execution.md, "Node processes
   and the service's lifetime".
10. One app per data folder. A second launch of AeroForge on the same data folder brings the
   running window to the front and exits, logging "AeroForge is already running with this
   data folder" (with "already in use"); it never starts a second service or uses the first
   one's token. If the running app does not answer within 5 s, the second shows that message
   instead. The shell takes the token only from the service it started itself (the service's
   ready line names its PID and a digest of its token).

## Application footprint

The shell uses full link-time optimization, one code generation unit and symbol
stripping in release builds. The Python extension also omits private symbols.
Speed optimization, Python source, precompiled bytecode, model schemas, licence
notices and offline solver support remain in place. Native stack traces have
less symbol detail. The production web build omits source maps. For local
debugging use `npm run build -- --sourcemap` in `web/`.

The shell calls `/api/health` before it opens the IDE. Health counts registered
adapter IDs, including unavailable solvers. The solver list and actual solver
resolution still run availability detection. Node discovery registers the
schemas without importing SciPy. The first calculation that needs it pays the
import cost. The service shares conversion callbacks between fields of the
same dimension, with each field retaining its own bounds. Graph provenance
keeps its package hash and extension signatures. The one-time package scan
no longer retains individual source-file hashes.

Measure a matched pair of release builds using the same target, test-key
configuration, Python version and dependency lock. Preserve modification
times when saving a runtime copy so timestamp-based bytecode remains usable.
Run from the repository root, with the unbundled shell path in `SHELL_BINARY`.

```sh
python desktop/scripts/app_footprint.py files desktop/runtime web/dist "$SHELL_BINARY"
desktop/runtime/bin/python3 -I -B desktop/scripts/app_footprint.py service
desktop/runtime/bin/python3 -I -B desktop/scripts/app_footprint.py service --trace
```

On Windows use `desktop/runtime/python.exe`. For both samples use an isolated
`AEROFORGE_HOME` and the same `AEROFORGE_TOOLS_DIR`. Compare fresh processes
in alternating order. The service probe constructs the app and runs health
without starting a listener. It measures a first 100-point actuator-disk sweep
and 200 repeated sweeps, with setup and explicit garbage collection outside
the sweep timers. Use the separate trace mode for live Python allocations
whose allocating frame is in AeroForge. This excludes native allocations
and allocations charged to import machinery. RSS includes dependencies.

The file probe counts the AeroForge package, metadata, launchers, web assets
and shell. It excludes the interpreter, other wheels, external solvers and
installer infrastructure. Code linked into an artifact stays in its count.
The fixed-metadata gzip tar estimates an isolated compressed contribution.
Actual downloads include additional files and use platform-specific packaging.
See the [measurements](../../validation/reports/desktop.md).

## Building locally

```
cd desktop && npm ci                              # project-local Tauri CLI
uv run python desktop/scripts/build_runtime.py   # desktop/runtime (python-build-standalone + wheels)
(cd web && npm ci && npm run build)
uv run python desktop/scripts/installer_notices.py --runtime desktop/runtime \
    --target aarch64-apple-darwin --out desktop/notices-out
# a release build needs desktop/updater/pubkey.txt; for a local test build use a throwaway key:
tk=$(mktemp -d)
export AEROFORGE_TEST_UPDATER_PUBKEY=$(uv run python desktop/scripts/testkeys.py --dir "$tk")
(cd desktop && npx tauri build --features throwaway-test-key --config src-tauri/tauri.bundle.conf.json)
rm -rf "$tk"    # the throwaway private key
```

## Tests

- `scripts/check.sh`: version consistency, no-telemetry guard, desktop fmt/clippy/tests; full mode
  also cargo-deny on the release targets and clippy with the test features.
- Python: `tests/test_activity.py`, `test_datastore.py`, `test_version.py`,
  `test_no_telemetry.py`, `test_desktop_runtime_policy.py`, `test_runtime_footprint.py`,
  `test_verify_release.py`.
- Web: `web/tests/unit/auth.test.ts` (launch event), `web/src/state/verify_dirty.test.ts`.
- Lifecycle: `desktop/scripts/lifecycle_test.py` (`docs/release/testing.md`).

## Limits

- The port is not fixed: a busy 47610 means another port, shown in Settings → About. Tools that
  assume 47610 for the desktop's service (the lifecycle driver needs it free) must read it there.
- Windows bundles no XFOIL/AVL yet (guided install, `docs/install/solvers.md`).
- Unsigned installers until certificates exist (`docs/release/code-signing.md`).
- No release published yet: update checks find no manifest until the first release (`docs/release/README.md`).
