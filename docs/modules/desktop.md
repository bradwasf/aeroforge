# Module: desktop app (`desktop/`)

Status: **implemented**. The macOS arm64 build passes its unit tests and the full update
lifecycle test (L0–L11) on this machine. Windows, Linux and macOS x86_64 builds, real code signing
and the release workflow have **not been run** (`docs/release/testing.md`).

Independent verification: five rounds by independent verifiers, recorded in
`validation/reports/desktop-verification.md` (§1–§2 round 1, §3 round 2, §4 round 3, §5 round 4,
§6 round 5). Rounds 2–4 each record the status as **implemented** ("Status and merge
recommendation" in §3.2, §4.2, §5.2); round 2 adds that "numerically verified" does not apply to
this module. Round 5 (§6.2, "Status and merge recommendation") found fix round 5 holds, recorded
merge-ready: yes, and did not change the status. Windows never ran in any round, and the release
workflow was never triggered (§2.6, §5.2).

Design and evidence (Tauri v2 shell, bundled Python service, signed updates, offline release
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
    src/settings.rs   versioned desktop settings with backup, migration, downgrade guard
    src/endpoints.rs  update URLs per channel and the transport allow-list
    src/pubkey.rs     updater public-key validation (shared with build.rs)
    src/automation.rs test-only automation hook (compiled only with throwaway-test-key)
    build.rs          refuses a release build without a valid production key
    tauri.conf.json, tauri.bundle.conf.json, tauri.windows-offline.conf.json
  ui/                 the local Updates & Data window (the only window with Tauri capabilities)
  updater/            pubkey.txt (production public key; maintainer only; absent until then)
  scripts/            build_runtime, build_solvers, installer_notices, components_bundle,
                      package_updates, make_release, verify_release, promote_beta, testkeys,
                      lifecycle_test, os_floor, runtime_sizes
                      (signing: scripts/release/sign_release.py, offline on maintainer machine)
  platform-minimums.json  the stated OS minimums (measured maximum across shipped artifacts: macOS, glibc, Windows)
  tests/              lifecycle test plugin (test only)
```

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
   child processes start with `CREATE_NO_WINDOW` (no console window to close). Lifecycle
   L13a/b/c check all three; `--only l13a --repeat 20` repeats L13a.
9. A job never keeps the service alive (DV-20): the shutdown cancels running jobs and exits
   within the same 10 s bound even if a node ignores cancellation. The service holds a lock
   on its home (`<home>.lock`) until it exits, so an app restarted while the old service is
   still shutting down waits for it (up to 20 s) instead of running a second service on the
   same data. Lifecycle L13d: the app is killed during a running job; the service must be
   gone within the bound and the restarted app must start exactly one new service. On macOS
   and Linux a reaper process ends a service that a node holding the Python GIL would keep
   alive (11.5 s after the shell is gone); on Windows the bound needs nodes that release the
   GIL. No node process or solver subprocess outlives the service (issue #120). A graceful
   shutdown kills their trees through job cancellation. If the service itself is killed, the
   reaper kills the trees the service reported running. On Windows, kill-on-close Job Objects
   do this: that closing a job ends its whole tree is tested on Windows x64 and arm64
   (`test_kill_on_close_ends_the_whole_tree`); the service being killed, and the desktop shell
   on Windows at all, are untested on Windows (no desktop build runs on the hosted runners;
   docs/platforms.md, "Windows test status"). See docs/modules/execution.md, "Node processes
   and the service's lifetime".
10. One app per data folder. A second launch of AeroForge on the same data folder brings the
   running window to the front and exits, logging "AeroForge is already running with this
   data folder" (with "already in use"); it never starts a second service or uses the first
   one's token. If the running app does not answer within 5 s, the second shows that message
   instead. The shell takes the token only from the service it started itself (the service's
   ready line names its PID and a digest of its token).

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
  `test_no_telemetry.py`, `test_desktop_runtime_policy.py`, `test_verify_release.py`.
- Web: `web/tests/unit/auth.test.ts` (launch event), `web/src/state/verify_dirty.test.ts`.
- Lifecycle: `desktop/scripts/lifecycle_test.py` (`docs/release/testing.md`).

## Limits

- The port is not fixed: a busy 47610 means another port, shown in Settings → About. Tools that
  assume 47610 for the desktop's service (the lifecycle driver needs it free) must read it there.
- Windows bundles no XFOIL/AVL yet (guided install, `docs/install/solvers.md`).
- No Linux lifecycle driver; Windows driver written but not yet executed.
- Unsigned installers until certificates exist (`docs/release/code-signing.md`).
- No release published yet: update checks find no manifest until the first release (`docs/release/README.md`).
