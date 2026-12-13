# Desktop shell, secure updater and release pipeline: independent verification (T21, PR #36)

Verifier: independent adversarial review sub-agent. Branch `verify/desktop`, from
`origin/feat/desktop` at `4a49ca3` (includes feat/web `775e293`). The implementation is not
changed; tests live in `tests/verify_desktop_*.py` and `desktop/src-tauri/tests/verify_*.rs`.
Defects are strict xfails (Python) or `#[ignore = "defect DV-n"]` (Rust).

## Decisions this report relies on

- **Desktop architecture and updater (`docs/design/desktop-updater.md`):** Tauri v2 shell serving the bundled web UI from the bundled Python service (`--ui-dir`, `-I -B`, allow-listed environment), minisign-signed HTTPS-only updates from GitHub Releases (stable never offers pre-releases, newer-only SemVer, 1 MiB manifest / 1 GiB download caps, no test/placeholder keys in release builds), drain-before-stop deferral for running jobs and unsaved drafts, `STOP_GRACE = SHUTDOWN_GRACE_S (10 s) + 5 s`, parent-pipe exit watchdog, versioned/journalled data migration with backup and symlink handling, per-user installers, and zero telemetry (`scripts/check_no_telemetry.py`). *Service-lifetime amendment (rounds 4–5):* shutdown cancels active runs within `SHUTDOWN_GRACE_S` (10 s), an OS lock (`<home>.lock`) enforces one service per home (20 s wait, exit 4), and a parent-death reaper bounds exit at `SHUTDOWN_GRACE_S + 1.5 s`.
- **Release approval and offline signing (`docs/release/`):** The minisign updater private key never enters GitHub (no secrets in workflows). The release workflow builds unsigned artifacts into a GitHub draft release (`permissions: {}`, SHA-pinned actions, no caches, no secrets); the maintainer signs locally (`scripts/release/sign_release.py`), verifies (`verify_release.py`), and publishes manually. Code signing stays local on the maintainer's machine.
- **Platform minimums from measured dependency floors:** Supported OS minimums equal the maximum floor measured across all shipped binaries, runtimes, and wheels (`packaging/components/platform-policy.json`: macOS 26.0, glibc 2.38), enforced across desktop config, build scripts, release notes, and release runners.
- **GitHub Releases distribution:** App updates and component downloads are served from GitHub Releases on `bradwasf/aeroforge` (no separate releases repo); unsigned macOS builds document the Gatekeeper path (open once → System Settings → Privacy & Security → Open Anyway).

## 1. Expectations and tolerances (written and committed BEFORE any test was run)

Everything below was fixed from reading the code, the design (`docs/design/desktop-updater.md`),
the desktop, updater, and release-signing specifications above, and `docs/release/*`. Only environment set-up (`uv sync`,
`npm ci`) had run when this section was written. Tolerances are binary unless stated: a
security property either holds for every case or it is a defect.

### 1.1 Updater trust chain (requirement: signature verification + HTTPS; stable/beta; newer only)
Driven through the real test-build app (`throwaway-test-key`, automation mode `check`) against
a local HTTPS server with a throwaway CA, plus Rust/Python unit tests where the code is
reachable without the app. Keys: throwaway, made in a temp dir under the scratchpad, deleted
afterwards, never printed.

| ID | Attack | Expected (pass criterion) |
|---|---|---|
| E1.1 | artifact signed by a different (throwaway) key | download refused with a signature error; nothing kept (`phase` = error) |
| E1.2 | unsigned: empty or missing `signature` | refused (check or download fails) |
| E1.3 | truncated artifact (last 1 KiB cut), original signature | refused |
| E1.4 | modified artifact (1 byte flipped), original signature | refused |
| E1.5 | valid signature of a *different file* paired with the artifact | refused |
| E1.6 | rollback: manifest version lower than the running app (validly signed older build) | not offered (`found: null`) |
| E1.7 | same-version replay (manifest version = running version) | not offered |
| E1.8 | manifest announces a newer version than the signature's trusted comment | refused (`SignedVersionMismatch`) |
| E1.9 | channel confusion: stable channel receives a manifest whose version is a pre-release (`-beta.N`), validly signed | stable must not offer a pre-release (requirement: stable and beta are separate channels) |
| E1.10 | `http://` manifest endpoint | refused before any request |
| E1.11 | `http://` download URL in the manifest | refused before any request (AeroForge policy) |
| E1.12 | manifest endpoint 302 → `http://` | refused, the plain-HTTP target receives no request |
| E1.13 | manifest endpoint 302 → another https host (not allow-listed) | refused, the other host receives no request |
| E1.14 | download URL on a non-allow-listed host | refused before any request |
| E1.15 | oversize manifest (64 MiB of valid JSON) | refused or bounded (a cap exists); accepting an unbounded body is a robustness defect (Low) |
| E1.16 | malformed JSON / missing fields / non-object | check fails cleanly (error phase, app keeps running) |
| E1.17 | Unicode or non-SemVer version strings (e.g. fullwidth digits, `0.0.2​`, `v0.0.2`) | rejected, or treated exactly as the ASCII SemVer value; never "newer" by accident |
| E1.18 | SemVer pre-release ordering (`beta.2 < beta.10 < rc.1 < release`) in the shell, the plugin comparator and `promote_beta.py` | all three agree with SemVer §11 |
| E1.19 | release build with a test-marked key, a placeholder, a published key, or a missing key | `build.rs` fails the build; the runtime re-check disables the updater |
| E1.20 | release build with a *throwaway* test key that lost its marker (e.g. the unmarked `.key.pub` `testkeys.py` leaves on disk) | refused (the design says release builds refuse test keys) |
| E1.21 | `requireSignedVersion` semantics, read in tauri-plugin-updater 2.14.1 source (treated as untrusted data) | the version is read from the trusted comment only after the global signature verifies, and compared to the manifest version; a signature without a version is refused |

### 1.2 No telemetry (requirement: ABSOLUTELY none; no fingerprinting, tracking ids, analytics)
| ID | Check | Expected |
|---|---|---|
| E2.1 | requests captured by my own HTTPS recorder during: start with `auto_check` = ask; = off; = on (auto check); manual check; download; offline (endpoint down) | ask/off: **zero** requests. on/check: exactly one GET of the manifest per channel URL; download: one GET of the artifact. Offline: start-up completes, no retry storm (≤ 1 attempt per URL) |
| E2.2 | headers and query of every captured request | only `host`, `user-agent: tauri-plugin-updater/<ver>`, `accept`, and transport headers; no query string; no OS version, locale, machine/install id, app version, cookie |
| E2.3 | dependency trees (Python lock and the built runtime's dist-info, web lock and production bundle, desktop Rust lock) | no analytics/crash-reporting/telemetry SDK; `opentelemetry-api` only without SDK/exporter |
| E2.4 | `check_no_telemetry.py` robustness | a guard that misses code placed after a Rust test module, the Python sidecar, or `build.rs` is a defect (Low) because the privacy doc relies on it |
| E2.5 | the sidecar environment | `-I -B`, no `PYTHON*`, no `OTEL_*`/`FASTAPI_OTEL*`, `OTEL_SDK_DISABLED=true` (measured on the live child process) |

### 1.3 Non-interruption (requirement: never interrupt simulations, optimisation, unsaved work)
| ID | Check | Expected |
|---|---|---|
| E3.1 | install requested while a job runs | deferred; no install until idle **and** confirmed |
| E3.2 | install requested while a client reported dirty | deferred |
| E3.3 | `/api/activity` and `PUT /api/activity/clients/*` without token / wrong Host / foreign Origin / agent session | 401 / 421 / 403 / refused |
| E3.4 | a client id of another client can be cleared by any token holder | recorded as an observation (token holders are trusted) |
| E3.5 | crashed client: its dirty report expires after 120 s | expires (by design); stale-forever would be a defect |
| E3.6 | race: a job starts between the activity check and the service stop | the design must close it (re-check under a lock, or the service refuses new jobs while stopping); an open window is a defect (Low) |
| E3.7 | install fails after the service was stopped | the service is restarted (or the user told the IDE is offline); silently leaving the IDE without its service is a defect (Low) |
| E3.8 | unsaved work beyond staged parameter edits (other editors' local state) | reported as dirty; unreported in-memory edits are a defect (Low) |

### 1.4 Data safety (requirement: preserve projects/settings/solver configs/data; safe migrations, recovery, rollback)
Synthetic migration chains (the production home chain is only the 0 → 1 stamp).
| ID | Check | Expected |
|---|---|---|
| E4.1 | backup verification (hashes) and restore after a failing step | every mutable file byte-identical after restore |
| E4.2 | downgrade guard (CLI, server, desktop settings) | newer data never written; server exit 3 |
| E4.3 | interrupted migration (SIGKILL inside a step) then restart | the next start detects the interrupted migration and restores (or resumes from) the pre-migration backup; migrating the half-migrated home again with a new backup is a defect |
| E4.4 | disk full (ENOSPC injected in the backup copy) | nothing migrated, home untouched, clear error |
| E4.5 | unreadable file in the home (mode 000) | backup fails → nothing migrated, home untouched |
| E4.6 | symlinked project directory / file inside the home | either backed up (content) or the migration refuses; migrating unbacked-up data is a defect |
| E4.7 | the home itself is a symlink | works, backups land in the backups dir, no writes outside |
| E4.8 | uninstall keeps data (macOS L11) | every data file present after the app is removed |
| E4.9 | restore of a backup by name: path traversal (`..`, `/`) | refused |

### 1.5 Release workflow (static only; NO run triggered)
| ID | Check | Expected |
|---|---|---|
| E5.1 | `permissions: {}` top level; per-job least privilege | as documented |
| E5.2 | the minisign secret is exposed only to steps that execute no third-party build code | the design's T5 claim ("no build in the sign job") must hold; a project build or dependency install in the same step/job as the secret is a defect |
| E5.3 | every action pinned to a full SHA that **matches the tag named in the comment** (checked against GitHub's public API, read-only) | all match |
| E5.4 | injection: tag names, VERSION, PR titles, matrix values in `run:` | no attacker-controlled `${{ }}` expansion in shell |
| E5.5 | `workflow_dispatch` can never sign or publish | `sign` and `release` guarded by `push` + tag |
| E5.6 | draft-only; approval gate sound on GitHub Free private | draft-only holds; whether write-access holders (including agents using the maintainer's credential) can bypass it is assessed |
| E5.7 | platform code-signing secrets scoped to the steps that use them | least privilege; job-wide exposure to `npm ci` install scripts is a defect (Low) |
| E5.8 | `verify_release.py` independently binds signature, trusted-comment version, manifest and sums | a release signed for the wrong version must fail verification |

### 1.6 Shell security
| ID | Check | Expected |
|---|---|---|
| E6.1 | launch code never in a URL or a log (service.log, events, stdout) | absent (L0 plus my own grep of every log the run produced) |
| E6.2 | `--ui-origin` replaces the default origins, so RW7's 47611 fallback chain is closed for the shell's service | exchange with `Origin: http://127.0.0.1:47611` → 403 |
| E6.3 | RW8 (writable served UI) applies to the shell? | the shell's `--ui-dir` is inside the app bundle; assessed, not exploitable without write access to the app |
| E6.4 | capabilities: the IDE window has none; commands check the window label | as documented |
| E6.5 | CSP of the local Updates page; navigation allow-list | strict; only the app and `http://127.0.0.1:47610` |
| E6.6 | sidecar `-I -B` and stripped env (live `ps`/`/proc`-equivalent) | as documented |

### 1.7 Installers and licences
| ID | Check | Expected |
|---|---|---|
| E7.1 | macOS arm64 lifecycle L0–L11, fresh builds by me | 22/22 checks pass |
| E7.2 | SBOM and notices inside the built app; UIUC directory stripped and the strip verified | present; no `airfoil_database` in the runtime |
| E7.3 | XFOIL/AVL source shipped next to the binaries | complete source tarballs + build scripts present when binaries are present |
| E7.4 | per-user install, no global changes | no new files in `~/Library/LaunchAgents`, `~/Library/Preferences` (AeroForge keys), login items, shell rc files, `/Applications` |

### 1.8 Service and web changes on this branch
| ID | Check | Expected |
|---|---|---|
| E8.1 | activity routes behind the token guard; schemas bound (`detail` ≤ 200, client id regex, ≤ 64 clients) | as documented |
| E8.2 | datastore CLI exit codes and server downgrade guard | 0 / 1 / 2 / 3 as documented |
| E8.3 | dirty-state reporting in the web client | reports, refreshes every 30 s |
| E8.4 | launch listener accepts only well-formed codes | as documented |

### 1.9 Out of scope / not checkable here
Windows (no VM by instruction), macOS x86_64, Linux lifecycle (Docker only for unit-level work),
real GitHub release endpoints, real code signing/notarisation, the workflow itself (never run).

## 2. Results

Host: macOS 27.2 (Darwin 27.2.0) arm64. Everything was built fresh in this worktree (own `.venv`,
`target/`, `node_modules`, desktop target). Keys: throwaway only, in a scratch directory, never
printed, deleted at the end. No real GitHub endpoint was contacted by the app; no workflow ran.

### 2.1 Evidence

| Source | Result |
|---|---|
| Lifecycle L0–L11 (`desktop/scripts/lifecycle_test.py`, fresh N=0.0.1 and N+1=0.0.2 builds by me) | **22/22 PASS**. Build 135 s, update artefact 165,707,780 B, N+1 installed 513,281,019 B |
| `tests/verify_desktop_live.py` (real test-build app, my own HTTPS recorder and CA, `lsof` socket watch); opt-in via `AEROFORGE_VERIFY_DESKTOP_WORK`, marked `slow` | 28 passed, 3 xfailed (DV-5, DV-8, DV-11) |
| `tests/verify_desktop_release.py` | all pass except strict xfails DV-1, DV-3 (×2), DV-6 |
| `tests/verify_desktop_datastore.py` | 14 passed, 3 xfailed (DV-9, DV-10 ×2) |
| `tests/verify_desktop_telemetry.py` | 7 passed, 3 xfailed (DV-7a/b/c) |
| `tests/verify_desktop_keys.py` | 1 passed, 1 xfailed (DV-4) |
| `tests/verify_desktop_activity.py` | 3 passed, 1 xfailed (DV-12) |
| `desktop/src-tauri/tests/verify_policy.rs` | 7/7 pass |
| Workflow action pins (read-only GitHub API) | 5/5 SHAs equal their tags: checkout v7.0.1, setup-uv v10.4.2, setup-node v7.2.0, upload-artifact v7.0.2, download-artifact v8.0.2 |
| Installer notices from a clean runtime build (`build_runtime.py`, `installer_notices`) | rc 0: 288 crates, 48 Python, 7 npm, 0 solvers; clean runtime 49 packages, 433 MiB |
| feat/web `b0b2149` `uitree.py` (extracted read-only to scratch, never merged) | see §2.5 |
| `bash scripts/check.sh` (full, live tests not enabled) | **PASS** (exit 0): pytest 1293 passed, 32 skipped, 12 xfailed (exactly the non-live DV xfails); web 212/212; desktop tests incl. `verify_policy` 7/7; fmt, clippy, cargo-deny, licences, notices, pip-audit, web build all green |

### 2.2 Pass/fail per expectation

| ID | Result | Evidence / note |
|---|---|---|
| E1.1 wrong key | PASS | L3: "created with a different key"; bundle unchanged |
| E1.2 unsigned | PASS | live E1.2 (empty and missing `signature`) |
| E1.3 truncated | PASS | live E1.3 |
| E1.4 byte flip | PASS | L2 |
| E1.5 signature of another file | PASS | live E1.5. Observation: the trusted comment's file name is not bound (E1.5b), by design |
| E1.6/E1.7 rollback, same version | PASS | live E1.6/7. Observation: `0.0.1+1` counts as newer (semver crate orders build metadata; SemVer §10 says it should not) |
| E1.8 version mismatch | PASS | L4 `SignedVersionMismatch` |
| E1.9 stable gets a pre-release | **FAIL → DV-5** | stable offers a validly signed `0.0.2-beta.1` |
| E1.10 http endpoint | PASS | L5a, `verify_endpoint_policy_edge_cases` |
| E1.11/E1.14 download URL policy | PASS | L5c, live E1.11/14. Observation: any port and any path on an allow-listed host are accepted |
| E1.12/E1.13 redirects | PASS | live: plain-HTTP and foreign-host targets received **zero** requests |
| E1.15 oversize manifest | **FAIL → DV-11** | 64 MiB manifest accepted; no cap |
| E1.16 malformed | PASS | error phase, app keeps running |
| E1.17 Unicode/non-SemVer | PASS | rejected by the plugin; `v0.0.2` = 0.0.2. In `promote_beta.py` fullwidth digits and a trailing newline map to the ASCII value. That is allowed by the committed criterion ("or treated exactly as the ASCII value"). My first draft of that test was stricter than §1 and was aligned to §1 before it counted |
| E1.18 pre-release order | PASS | shell/plugin (`verify_semver_order_facts`) and `promote_beta.py` agree with SemVer §11 |
| E1.19 bad keys refused | PASS | build.rs and the runtime re-check (implementation tests plus `verify_key_validator_refuses_crafted_inputs`) |
| E1.20 unmarked throwaway key | **FAIL → DV-4** | `testkeys.py` leaves an unmarked `.key.pub`; build.rs classifies it as Production (`verify_unmarked_tauri_key_is_production`) |
| E1.21 `requireSignedVersion` | PASS | plugin 2.14.1 source: global signature first, then `version:` from the trusted comment, compared as SemVer; a missing version is refused |
| E2.1 request counts | PASS | L10a/b/c; live: first start (`ask`) makes zero requests, and the process tree and new WebKit pids open loopback sockets only; offline start completes |
| E2.2 headers | PASS | exactly `host`, `accept: application/json`, `user-agent: tauri-plugin-updater/2.14.1`; no query; beta = 2 manifest GETs + 1 artefact GET |
| E2.3 dependency trees | PASS | token audit of the venv, npm locks, Cargo locks and the web bundle; `opentelemetry-api` without SDK is a proven no-op |
| E2.4 guard robustness | **FAIL → DV-7a/b/c** | code after `#[cfg(test)] mod tests`, `build.rs` and the Python sidecar are not scanned. Constructed URLs are an inherent limit (documented, not a defect) |
| E2.5 sidecar env | **PARTIAL → DV-8** | `-I -B`, OTEL stripped, `OTEL_SDK_DISABLED=true` measured live; `PYTHONSTARTUP` (and every `PYTHON*` other than PATH/HOME) reaches the child env |
| E3.1/E3.2 deferral | PASS | L6a/L6b/L6c, `verify_install_gate_truth_table` |
| E3.3 route security | PASS | implementation tests reviewed (401/421/403, agent refusal); my tests add fail-safe behaviour when the registry is full |
| E3.4 cross-client clear | OBSERVATION | any token holder can clear any client's report (by design: one local user) |
| E3.5 TTL | PASS | 120 s expiry (implementation test reviewed) |
| E3.6 stop race | **PLAUSIBLE (code review)** | no quiesce/lock between the idle check and `stop_service`; a job started in that window is killed. Not reproduced live |
| E3.7 failed install | **PLAUSIBLE (code review)** | after `stop_service` an install error does not restart the service, but the message says "installed version was not changed" |
| E3.8 unsaved work coverage | **PLAUSIBLE (code review)** | only staged parameter edits report dirty; graph editor, requirements, open dialogs and assistant drafts do not. Confirmation is still required (L6c), so the user is the backstop. WKWebView timer throttling in a hidden window could also let a dirty report lapse (untested) |
| E4.1 restore | PASS | every mutable file byte-identical after a failing step; L8 |
| E4.2 downgrade guards | PASS | L9a/L9c, CLI and server exit 3, nothing written |
| E4.3 interrupted migration | **FAIL → DV-9** | after SIGKILL mid-step the next start migrates the half-migrated home again with a new backup (counter = 2). The original backup stays intact, so recovery is manual |
| E4.4 ENOSPC | PASS | nothing migrated, home untouched, CLI reports failure |
| E4.5 mode-000 file | PASS | aborts before any change |
| E4.6 symlinks in the home | **FAIL → DV-10** | symlinked project contents are not backed up; with a symlinked `config.json` a failed migration reports `restored: True` while `config.json` is missing (it lands in `displaced-*`) |
| E4.7 home is a symlink | PASS | |
| E4.8 uninstall keeps data | PASS | L11 |
| E4.9 traversal | PASS | by name (Python and Rust) and via a crafted manifest |
| E5.1 permissions | PASS | `permissions: {}`; per-job least privilege |
| E5.2 secret vs build code | **FAIL → DV-1** | the sign step runs `uv run --locked …` with `TAURI_SIGNING_PRIVATE_KEY` in env. `uv run` without `--no-project` syncs and builds the project (maturin/cargo build scripts, dependency install) inside that environment. The mechanism was demonstrated offline with an in-tree probe backend |
| E5.3 pins | PASS | 5/5 |
| E5.4 injection | PASS | no attacker-controlled `${{ }}` in `run:` |
| E5.5 dispatch | PASS | `sign`/`release` need `push` + tag |
| E5.6 approval gate | **DESIGN FINDING → DV-2** | draft-only holds; the gate is procedural (see §2.4) |
| E5.7 platform secrets | **FAIL → DV-6** | job-level `env` in `build` exposes them to `npm ci`/`uv sync` install scripts |
| E5.8 `verify_release.py` | **FAIL → DV-3** | the version check is a substring test: always satisfied by the file name, and `0.1.0` matches a `0.1.0-beta.1` signature. Observation: the platform key is not bound to the file architecture |
| E6.1 launch code/token | PASS | none in any log, stdout, event or WebKit/Caches store |
| E6.2 RW7 | PASS | `Origin: http://127.0.0.1:47611` → 403; no Origin → 401/403; own origin → 200. Observation: `http://localhost:47610` is also accepted, by design |
| E6.3 RW8 | PASS (assessed) | the UI lives inside the user's app bundle; writing it needs write access to the app. See §2.5 for #28 |
| E6.4 capabilities | PASS | only the `updates` window has capabilities; the IDE window has none |
| E6.5 CSP/navigation | PASS | strict CSP (`default-src 'self'`, no inline script, `connect-src ipc:`); navigation allowed for the app and `http://127.0.0.1:47610` only |
| E6.6 sidecar flags | PASS | as E2.5 (except DV-8) |
| E7.1 lifecycle | PASS | 22/22 |
| E7.2 SBOM/notices/UIUC | PASS | notices complete for the shipped set; AeroSandbox and NeuralFoil are **not shipped on this branch** (aerosandbox is only in the oracle group), so the UIUC strip is a no-op here. It is covered by `test_desktop_runtime_policy.py::test_r3`. `installer_notices` writes its files even when it fails (exits 1): observation |
| E7.3 XFOIL/AVL source | N/A | `SOLVERS.json` has `bundled: []`; feat/avl-xfoil is not merged |
| E7.4 no global changes | PASS with observation | no new LaunchAgents, Preferences, Application Support, login items, rc-file or `/Applications` entries. WKWebView writes website data and caches to the **real** `~/Library/{WebKit,Caches}/{org.aeroforge.desktop,aeroforge-desktop}` even when HOME is redirected. Each launch on a new port adds another origin directory, and the network cache keeps copies of UI resources. Uninstall docs should mention these paths |
| E8.1 activity schema | PASS / **DV-12 (nit)** | bounds hold; `CLIENT_ID_RE` uses `$`, so `abcdefgh\n` is accepted over HTTP (200) |
| E8.2 exit codes | PASS | 0/1/2/3 |
| E8.3 dirty reporting | PASS with E3.8 caveat | reports and refreshes every 30 s |
| E8.4 launch listener | PASS | `^[A-Za-z0-9_-]{16,256}$` (JS `$` has no trailing-newline gap); a dispatched code comes from same-origin script, which already holds the token |

### 2.3 Defects

| ID | Severity | Area | Finding | Test |
|---|---|---|---|---|
| DV-1 | **High** | release | Sign step runs `uv run --locked` (project build + dependency install) with the minisign private key in env; contradicts the design's T5 ("no build in the sign job"). Fix: `uv run --no-project --with minisign-deps` or a pre-built verifier, secret set only on the one command | `test_sign_step_executes_no_project_build` (xfail) |
| DV-2 | **High** (release-signing design) | release | Repository secrets + agents using the maintainer's credential (`repo`, `workflow` scopes): any agent can push a workflow or tag that reads `TAURI_SIGNING_PRIVATE_KEY`, or publish/promote a draft. On GitHub Free private the draft gate is procedural only. Fix: maintainer signs offline (key never in GitHub) or a fine-grained agent token without `workflow`/contents:write on tags plus tag protection | report only |
| DV-3 | Medium | release | `verify_release.py` version binding is a substring test | 2 xfails |
| DV-4 | Low | keys | `testkeys.py` leaves an unmarked throwaway `.key.pub` on disk, which build.rs classifies as Production | `test_no_unmarked_public_key_file_is_left_on_disk` (xfail) |
| DV-5 | Low | updater | Stable channel offers a validly signed pre-release | live E1.9 (xfail) |
| DV-6 | Low | release | Platform signing secrets are job-wide in `build` | xfail |
| DV-7a/b/c | Low | telemetry | No-telemetry guard skips code after a Rust test module, `build.rs` and the Python sidecar | 3 xfails |
| DV-8 | Low | shell | `PYTHON*` variables other than PATH/HOME are not stripped (`-I` protects the sidecar itself; solver/child processes inherit them). The desktop architecture claim "no `PYTHON*`" is inaccurate | live xfail |
| DV-9 | Low (latent; Medium once a non-idempotent step exists) | data | Interrupted migration is not detected on restart | xfail |
| DV-10 | Medium (latent) | data | Symlinks in the home: content not backed up; symlinked `config.json` missing after a "successful" restore | 2 xfails |
| DV-11 | Low | updater | No size cap on manifest (or artefact) | live xfail |
| DV-12 | Nit | service | Client-id regex accepts a trailing newline | xfail |
| P-1 | Low (plausible) | non-interruption | E3.6 stop race | code review |
| P-2 | Low (plausible) | non-interruption | E3.7 no service restart after a failed install, misleading message | code review |
| P-3 | Medium (plausible) | non-interruption | E3.8 unsaved work outside staged edits is not reported | code review |
| P-4 | Low (docs) | privacy | `docs/release/privacy.md:32` says nothing else uses the network; the AI assistant uses a user-configured endpoint | code review |

### 2.4 Desktop architecture and release-signing specifications as written

- **Desktop architecture: accept with amendments.** The architecture holds up under attack. Trust chain, HTTPS
  policy, newer-only, deferral, backups and downgrade guards, offline operation and the absence of
  telemetry were all measured. Amend: (a) "no `PYTHON*`" is not true today (DV-8): fix the code or
  the text; (b) "stable and beta channels" should state that stable never offers a pre-release, and
  the code should enforce it (DV-5); (c) "migrated with verified backups, restored automatically on
  failure" needs the interrupted-migration and symlink cases (DV-9, DV-10); (d) "work is never
  interrupted" holds only for jobs and staged edits (P-1, P-3); (e) the `--ui-dir` contract with #28
  (§2.5) must be settled before both merge.
- **Release signing: do not accept as written.** The draft gate and the workflow hygiene are sound
  (permissions, pins, dispatch cannot sign, no injection). But "stored as repository secrets read
  only by the `sign` job" is not an approval boundary when agents hold the maintainer's `repo` and
  `workflow` scopes (DV-2). The sign job also runs a project build next to the key (DV-1). Accept
  after either (i) offline signing by the maintainer, with the workflow producing unsigned drafts,
  or (ii) agents moved to a token that cannot push workflows or `v*` tags, tag protection, and DV-1
  fixed.

### 2.5 Compatibility with feat/web `b0b2149` (#28): merge hazards for #36

Method: `uitree.py` from `origin/feat/web` was extracted read-only to a scratch directory and run
with `python -I`. Nothing was merged.

| Item | Result |
|---|---|
| `--ui-origin` | **Compatible.** The shell passes `--ui-origin http://127.0.0.1:47610` explicitly, so the new empty default does not apply. The pinned own origins (127.0.0.1/localhost on the port) and the given one are de-duplicated; RW7 stays closed (E6.2) |
| Shutdown | **Compatible.** uvicorn `timeout_graceful_shutdown=10` matches the shell's 10 s SIGTERM-then-kill grace (only a benign race at exactly 10 s; jobs are threads) |
| `aeroforge ui` exit 2 | Not used by the shell |
| **MH-1 /Applications (High; blocks the default macOS install)** | `/Applications` is `drwxrwxr-x root:admin` (group-writable, not sticky). `pin_ui_dir` refuses it as an ancestor: measured `_check(/Applications, strict=False)` → "is group- or world-writable"; a model `Applications` at 0775 → REFUSED, at 0755 → ACCEPTED. The CLI turns this into `ap.error` (exit 2), so a drag-installed app in `/Applications` gets no service and no IDE. The root-owner follow-up does not help (the problem is the mode). **The lifecycle test cannot catch this**: its install path's ancestors are 0755/0700 (my built app in scratch was ACCEPTED). Fix in #28 (accept root-owned admin-group ancestors on macOS, or check ancestors only up to the bundle root) and add an L-check that installs under a 0775 root-owned-like parent |
| **MH-2 multi-user and system packages (Medium)** | Strict entries must be owned by the *current* user. An app copied by user A is refused for user B even after the root follow-up, unless root owns it. Linux `.deb`/`.rpm` (root-owned `/usr/lib/...`) is refused until the follow-up lands; the AppImage (mounted under sticky `/tmp`) is likely fine |
| **MH-3 file modes (Low)** | A build machine with umask 002 produces group-writable files, which are refused per request. Normalise modes in the bundle step (`chmod -R go-w`) |
| Per-request checks | Under MH-1 every request would return 403, not only startup |
| Windows | Only the inode pin applies; not checked (out of scope) |

### 2.6 Not checked

Windows (no VM, by instruction); macOS x86_64; Linux lifecycle (Docker was not re-run here); real
GitHub release endpoints; real Apple/Windows code signing and notarisation; the release workflow
itself (never triggered). Also: the AeroSandbox package (when it ships) contains other datasets
with unclear provenance outside `airfoil_database`: turbine-engine `.xlsx`, wind `.npy`/`.csv`, the
`talon.stl`/`yf23.stl` models, and test data including a figure `.jpg`. Re-review licences before
AeroSandbox is added to the runtime.

### 2.7 Test-harness notes (not product defects)

- The live RW7 probe first reused one launch code across exchanges. Fixed so that every attempt
  mints a fresh code; the refusals were re-confirmed.
- Live positive controls read `download.ok is True` (the log carries `{"ok": true, "error": null}`).
- The dependency audit first matched `unicode-segmentation` by substring; it now matches tokens.
- The `promote_beta` Unicode test was aligned to the committed E1.17 criterion (see E1.17).

## 3. Round 2 re-check (verify/desktop-r2; feat/desktop `42949f6`: fix rounds 2 and 2b)

Independent verifier, fresh worktree, own `.venv`, `target/`, `node_modules` and app builds. Keys:
throwaway only, in a temporary directory, deleted afterwards. No workflow run, nothing published,
no sudo, nothing installed globally; only processes started by this verifier are signalled, by
PID.

### 3.1 Expectations and tolerances (committed BEFORE any test was run)

Severity scale as in §2.3. "Mutation check" = revert the fix locally (never committed), run the
guarding test, expect it to FAIL, restore. A fix whose test still passes with the fix reverted is
recorded as a weak guard (defect of the test, severity Low).

**A. Round-1 findings: fixed, and is the test a real guard?**

| ID | Expectation (pass criterion) | Mutation check |
|---|---|---|
| R-DV1/2/6 | No workflow reads a secret: zero `secrets.` references and no signing variable (`TAURI_SIGNING_*`, `APPLE_*` other than the ad-hoc `"-"`, certificate/password names) in `.github/`; the only token is `github.token` for the draft. Signing happens in `sign_release.py` only | — |
| R-DV3 | `verify_release.py` rejects a `.sig` whose trusted-comment `version:` differs from `--version`, including a prefix (`0.1.0` vs `0.1.0-beta.1`), a version present only in `file:`, two `version:` fields, and a platform key naming another arch's file | revert `signed_version` to the substring test → my tests fail |
| R-DV4 | `testkeys.py` leaves no unmarked `*.pub`/`*.key.pub` on disk | — |
| R-DV5 | Stable never offers a pre-release; nothing offers equal, lower, or build-metadata-only versions; beta offers pre-releases; a beta user on `X-beta` gets `X` on stable | drop `remote.pre.is_empty()` → unit test fails |
| R-DV7 | Guard flags a telemetry host/package in: code after a `#[cfg(test)] mod tests {}`; `build.rs`; a Python string literal. My additional bypass attempts (braces inside strings/comments/raw strings in a test module, `#[cfg(test)]` on a single item, f-strings, implicit concatenation of whole literals) either are flagged or are recorded as documented limits. A bypass that makes the guard skip **non-test** code is a defect (Low) | revert the brace matcher → DV-7a test fails |
| R-DV8 | Sidecar env drops every `PYTHON*`, `DYLD_*`, `LD_*`, `OTEL_*`, `FASTAPI_OTEL*` (case-insensitive) and any variable not on the allow-list (e.g. `GITHUB_TOKEN`, `AWS_SECRET_ACCESS_KEY`) | drop `PYTHON` from the deny list → test fails |
| R-DV9 | SIGKILL during a migration step → next start undoes from the backup and migrates once (backup counter 1, not 2); missing/damaged backup → nothing migrated, failure reported, exit ≠ 0 | disable the journal check → test fails |
| R-DV10 | Symlinked project content is backed up; symlinked `config.json` restored and present; `restored: true` only when every file and link verifies | — |
| R-DV11 | Manifest > 1 MiB refused, with and without `Content-Length`; a download announcing or streaming > 1 GiB is abandoned (unit level; live for the manifest) | remove the cap → test fails |
| R-DV12 | `abcdefgh\n` client id → 4xx over HTTP | — |
| R-P1 | `POST /api/activity/drain` makes new runs fail (4xx) while draining; expires after 60 s; `draining:false` reopens; the install path re-checks after draining | — |
| R-P2 | A failed install restarts the service and the message makes no unverified claim | — |
| R-P3 | Graph-editor form, typed-unstaged parameter text, new-project dialog, assistant draft each report dirty | — |
| R-P4 | `docs/release/privacy.md` names the opt-in assistant and the sidecar allow-list | — |
| R-MH | Bundle step runs `chmod -R go-w` on UI and runtime (workflow and lifecycle); lifecycle L12a/L12b pass | — |
| R-O3 | `STOP_GRACE` ≥ server shutdown bound + 5 s; on this branch (no `SHUTDOWN_GRACE_S` in `cli.py`) the contract test must not silently pass in a way that also passes after a drift on the merged tree (checked on a trial merge with origin/feat/web) | change `SHUTDOWN_GRACE_S` on the trial merge → test fails |
| R-AS | AeroSandbox data stripping fails closed if a listed path is missing upstream, and the stripped set matches `licenses/data-and-models.md` | — |
| R-TLS | Building the manifest client never panics; the test fails when the provider installation is removed, also when the whole test binary runs (no order dependence) | remove `install_default` → test fails |

**B. The service never outlives the app (42949f6).** Tolerances:
`T_sig` = `SIGNAL_DRAIN_TIMEOUT` 2 s + `STOP_GRACE` 15 s + 3 s = 20 s (the shell's own fallback);
`T_orphan` = `PARENT_GONE_GRACE_S` 10 s + 5 s = 15 s. With no open request I expect ≤ 3 s in
every case; anything above that but within the bound is an observation.

| ID | Case | Pass |
|---|---|---|
| O-1 | SIGTERM / SIGINT / SIGHUP to the app (each separately) | app exits 0 within `T_sig`, service PID gone and port free within `T_sig`, no `api-token-`, `launch-url-`, `ui-origin-`, `open-ui-` file left |
| O-2 | SIGKILL to the app | service gone within `T_orphan`; no file left |
| O-3 | App crash (`abort`) | same as O-2 |
| O-4 | Write end closed while the parent lives (service level) | service shuts down within `T_orphan` (documented: EOF means "parent gone"); files removed; exit 0 |
| O-5 | Write end inherited by a grandchild that keeps it open, parent killed (service level) | watchdog fires: gone within poll 1 s + `T_orphan`; files removed |
| O-6 | A request held open (incomplete body) when the parent goes | shutdown forced within `T_orphan`; files removed |
| O-7 | Rapid cycles: 10 service start/stop cycles, and ≥ 3 app start/SIGTERM cycles back-to-back | every start succeeds; after each stop no process, port free, no file left |
| O-8 | Two app instances (second started while the first runs; and both started together) | at most one service; no instance adopts another instance's service or token; no instance deletes the other's files; nothing left after both end |
| O-9 | Stop grace bounded | `stop()` kills a service that ignores SIGTERM and EOF after `grace`, ± 0.5 s |
| O-10 | Flag off | without `--exit-with-parent-pipe` stdin EOF is ignored (a server started from a terminal is unaffected) |
| O-11 | Windows paths (reading only) | console handler covers Ctrl-C/Break/Close/Logoff/Shutdown; the parent handle is opened with SYNCHRONIZE at start-up and waited on correctly; the pipe write end is not inheritable by other children; `stop()` has a graceful path. Any path that cannot work as written is a defect (severity by impact); untested ≠ defect |

**C. Offline release-signing scripts** (throwaway keys in a temporary directory, deleted afterwards).
`sign_release.py --from-dir … --no-upload` and `verify_release.py` must reject: a tampered artifact
(1 byte), a tampered `SHA256SUMS`, a tampered template (version, URL, base, platform key, SHA-256),
an unlisted or missing file, a symlink, stale signing output, a wrong key, a wrong or prefix
version, a manifest URL outside the base. Layers for downgrade, pre-release-on-stable and
oversized input: the **client** must refuse all three (mandatory; DV-5, E1.6, DV-11). For the
**scripts**, I record whether they refuse (a) signing a version not newer than a given latest,
(b) a pre-release version that would be served on stable (draft not marked pre-release), and (c)
oversized assets/manifests; absence is a Low defect only where the client layer does not cover it,
otherwise an observation.

**D. Privacy.** Exact request headers of the manifest and artifact requests: only `host`,
`accept`, `user-agent: tauri-plugin-updater/<locked version>` (plus `range`/`accept-encoding`
only if the plugin's own code sends them); no cookie, no query, no body. No new identifier in the
shell, the sidecar environment (only allow-listed names plus `OTEL_SDK_DISABLED`, and
`AEROFORGE_TOOLS_DIR` when bundled) or the service's start-up traffic (loopback only).

**E. Port note for #28.** On a scratch trial merge of 42949f6 with origin/feat/web (current head,
not merged anywhere), applying exactly the PR's port note must give a `cli.py` where
`tests/test_parent_watch.py`, the server tests and the desktop `stop_grace_matches_the_server_contract`
pass, `PARENT_GONE_GRACE_S` = `SHUTDOWN_GRACE_S` by construction (`grace_s=SHUTDOWN_GRACE_S`), and
no other change is needed. A needed change the note does not mention = note incomplete (Low).

**Gate.** `bash scripts/check.sh` exit 0 on verify/desktop-r2 with all new xfails strict.

### 3.2 Results

Host: macOS 27.2 (Darwin 27.2.0) arm64, load average 20–33 from other workers throughout. Fresh
`uv sync --all-extras --all-groups`, `npm ci` (web, desktop), desktop `target/` and app builds in
this worktree. Throwaway keys and certificates only, in the scratch work directory, deleted at
the end. No GitHub endpoint was contacted by the app, no workflow ran, nothing was published.

#### Evidence

| Source | Result |
|---|---|
| Lifecycle build + prepare (fresh N = 0.0.1, N+1 = 0.0.2, signed through `sign_release.py` with a throwaway key) | rc 0, 3 min 28 s; update artifact 165,743,406 B; N+1 installed 513,375,712 B |
| Lifecycle run L0–L13 on those builds | **27/27 PASS**. L13a/b/c: service gone after 0.31 / 0.36 / 0.42 s, no file left; L12a (0775 Applications) and L12b (no g/o-writable file) pass |
| `tests/verify_desktop_orphans.py` (new, service level) | 5 passed, 3 strict xfails (DV-13, DV-15 ×2), 1 strict xfail DV-14 |
| `tests/verify_desktop_orphans_live.py` (new, real app) | 6 passed (SIGTERM, SIGINT, SIGHUP, 5 back-to-back cycles, two instances ×2), 1 strict xfail (DV-15 live) |
| `tests/verify_desktop_r2.py` (new) | 39 passed, 4 strict xfails (DV-16 ×3, DV-17) |
| `tests/verify_desktop_r2_live.py` (new) + round-1 `tests/verify_desktop_live.py` | **32/32** round-1 live tests pass on my builds (E1-7b inverted, DV-5/DV-8/DV-11 now pass), my exact-header test 1/1. In the first run the module's first 6 tests timed out together (environmental: the app was blocked before setup, T-2, while another session's lifecycle shared the host and port 47610); a rerun of those 8 cases passed |
| `desktop/src-tauri/tests/verify_r2.rs` (new) | 4 passed, 1 ignored (`#[ignore = "defect DV-18 …"]`; fails when run) |
| Desktop Rust unit tests (implementer) + round-1 `verify_policy.rs` | 36 + 7 passed |
| Trial merge 42949f6 + origin/feat/web `876f21e` (`git merge-tree`, extracted to scratch, never pushed) | conflicts only in `cli.py` and `docs/api.md`, as the port note says; with the note applied: 298 passed (parent-watch, server, activity suites and my orphan tests), DV-14 and both DV-15 tests **pass** (strict-xfail XPASS), DV-13 still fails |
| `bash scripts/check.sh` | **PASS** (exit 0, 6 min 40 s, at `262bbba`): pytest 1384 passed, 40 skipped, 8 xfailed (exactly the new strict xfails DV-13, DV-14, DV-15 ×2, DV-16 ×3, DV-17; live tests not enabled); vitest 214/214; desktop Rust incl. `verify_policy` and `verify_r2` (DV-18 ignored); fmt, clippy, cargo-deny, licences, notices, telemetry guard, web build green |

#### Mutation checks (fix reverted locally, never committed; restored with `git checkout`)

| Fix | Mutation | Guarding test(s) that failed |
|---|---|---|
| rustls provider | skip `install_default` (`… && false`) | `the_manifest_client_builds_with_a_tls_provider`, in the full lib test binary (no order dependence: no other test installs a provider) |
| DV-5 stable | drop `remote.pre.is_empty()` | `stable_never_offers_a_prerelease_and_nothing_offers_a_downgrade` |
| DV-5 precedence | `remote > current` | same test (build-metadata case) |
| DV-8 | drop `PYTHON` from the deny list | `sidecar_env_is_allow_listed` |
| 42949f6 pipe first | drop `drop(child.stdin.take())` in `stop()` | `stop_closes_the_pipe_first_so_the_service_can_exit_on_its_own` |
| O3 | `STOP_MARGIN` 5 s → 1 s | compile-time `const` assert (build fails) |
| O3 on the merged tree | `SHUTDOWN_GRACE_S = 12`; and `timeout_graceful_shutdown=10` literal | `stop_grace_matches_the_server_contract` fails for both (run against the merged `cli.py`) |
| DV-3 | round-1 substring test `version not in trusted` | round-1 `…signed_for_another_version` and my 6 forms. **The round-1 `…prerelease_signature_for_the_stable_version` did NOT fail** (T-1 below); tightened, now fails |
| DV-7a | cut the rest of the file at the first test module | round-1 and implementer tests |
| DV-9 | `resumed = None` (journal ignored) | 8 tests (round-1, implementer, mine) |
| DV-10 | skip re-creating links | 3 tests |
| DV-12 | back to `^…$` | round-1 test |
| AeroSandbox fail-closed | sentinel check disabled | R3, R6 |

#### Pass/fail per expectation (§3.1)

| ID | Result | Evidence / note |
|---|---|---|
| R-DV1/2/6 | PASS | no `secrets.` expression in `.github/` (2 hits, both comments); only `GH_TOKEN: ${{ github.token }}` for the draft; no signing variable; `APPLE_SIGNING_IDENTITY: "-"` (ad hoc) |
| R-DV3 | PASS | 6 malformed trusted comments rejected with the version error; mutation-checked. Observations: `"platforms": {}` verifies (offers nothing); `<base>../v0.1.0/<name>` passes the prefix test (harmless: the signature binds 0.2.0) |
| R-DV4 | PASS | round-1 test passes |
| R-DV5 | PASS | unit + live E1.9 + mutation |
| R-DV7 | PASS with **DV-16** | 7 brace-in-test-module forms (string, char, raw, comments, `'\u{7d}'`, escaped quote) do not hide later code; a raw byte / C string (`br"\"`, `cr"\"`, `br#"\"#`) does |
| R-DV8 | PASS | 22 secret/loader/Python/OTEL names dropped, case-insensitive; live E2.5 (round-1 test). Observation: every `*_API_KEY` passes to the service and its solvers |
| R-DV9 | PASS | missing backup, damaged file, damaged manifest: `MigrationFailed(restored=False)` twice in a row, home byte-identical to the interrupted state, journal kept, CLI exit 1 |
| R-DV10 | PASS | round-1 tests; mutation-checked |
| R-DV11 | PASS (live) | round-1 E1.15 passes on the real build. Observation: the caps have no unit test (`read_capped` is private); only the opt-in live test guards them, so the gate does not |
| R-DV12 | PASS | mutation-checked |
| R-P1 | PASS | drain under the job lock, 60 s expiry, install re-checks (code + implementer tests); L6a–c |
| R-P2 | PASS | code review + unit test |
| R-P3 | PASS | vitest in the gate |
| R-P4 | PASS | `docs/release/privacy.md` §assistant and the allow-list paragraph |
| R-MH | PASS | workflow step before `tauri build`; L12a/L12b |
| R-O3 | PASS | branch: the test asserts no other bound exists (no `timeout_graceful_shutdown`); merged tree: enforces equality and the `+5 s`, mutation-checked. Observation: `PARENT_GONE_GRACE_S` is not part of the Rust contract test (my `verify_o3…` pins it at 10) |
| R-AS | PASS | R3/R5/R6 pass; fail-closed mutation-checked. AeroSandbox is still not in the bundled runtime, so the strip is exercised only on test copies |
| R-TLS | PASS | mutation-checked in the full test binary |
| O-1 SIGTERM/SIGINT/SIGHUP | PASS (live) with **DV-15** | each: app exit 0, `signal_stopped` names the signal, service gone, no file left. Right after `service_ready` (IDE still loading) 1 of 5 SIGTERMs took 15.15 s and left all three files: DV-15 |
| O-2 SIGKILL / O-3 crash | PASS | L13b/c and 2 kill cycles in O-7 |
| O-4 pipe closed, parent alive | PASS | 10 cycles, every stop < 3 s, exit 0, no file; also when closed during start-up |
| O-5 grandchild holds the pipe | PASS, with **DV-13** | watchdog fires < 1 s + 3 s; but not if the parent died during the server's start-up |
| O-6 held request | **FAIL → DV-15** | orphaned server alive at 40 s; exits 0.08 s after the client closes |
| O-7 rapid cycles | PASS | service level 10 cycles; app level 5 back-to-back (term, kill, term, kill, term) |
| O-8 two instances | PASS (app) with **DV-14** (service level) | second instance reports "already in use", neither adopts nor disturbs the first; started together: exactly one service, owned by the shell that reports ready. Service level: a late cleanup deletes the next server's `launch-url`/`ui-origin` |
| O-9 stop bound | PASS | `stop()` kills after `grace` + ≤ 0.5 s; shell fallback 20 s (code) |
| O-10 flag off | PASS | EOF and a dead parent are ignored |
| O-11 Windows (reading) | PASS with **DV-18** and observations W-1…W-3 | see below |
| C release-signing scripts | PASS | round-1 + implementer + my 9 `check_draft` and 6 tag forms; **DV-17** (Nit). Downgrade / pre-release-on-stable / size: not checked by the scripts; the client refuses all three (observation, as committed) |
| D privacy | PASS | measured, exact: manifest GET `{host, accept: application/json, user-agent: tauri-plugin-updater/2.14.1}`; artifact GET `{host, accept: application/octet-stream, user-agent: tauri-plugin-updater/2.14.1}`; no cookie, query, `content-length` or body; the shell's own manifest client sends the plugin's exact headers. L10a: zero requests with auto-check off; round-1 E2.1 (loopback-only sockets at start) and E2.5 (allow-listed sidecar env, `OTEL_SDK_DISABLED=true`) pass. The shell adds only `OTEL_SDK_DISABLED` and `AEROFORGE_TOOLS_DIR`; no identifier anywhere |
| E port note | PASS | complete and correct against `876f21e`; see above |

#### Windows code paths (read, not run)

- **Console handler** (`termination_signal`, tokio `ctrl_c/break/close/logoff/shutdown`): correct
  as written, but a release build is a GUI-subsystem process without a console, so it receives
  none of these (the PR says so). W-1 (observation): at logoff/shutdown Windows ends the shell;
  the service then sees the pipe close.
- **DV-18** (Medium, pre-existing, code review): no `CREATE_NO_WINDOW` anywhere. Each `python.exe`
  started by the GUI shell gets its own visible console window; closing the service's window
  sends it CTRL_CLOSE, which ends it without the shell's drain and without the token cleanup.
  The Windows lifecycle has never run, so this was not seen.
- **Parent handle** (`OpenProcess(SYNCHRONIZE)` on `os.getppid()` at start-up): correct; a parent
  already gone gives a null handle, which is treated as gone (unlike POSIX, DV-13). W-2 (nit):
  if `WaitForSingleObject` ever returned `WAIT_FAILED` the watchdog would spin without waiting
  (unreachable with a valid handle).
- **Pipe semantics**: Rust std makes the shell's end non-inheritable, so no other child holds
  it; reading the child end after the shell's end closes fails with `ERROR_BROKEN_PIPE`, which
  `_read_until_eof` treats as end-of-file (`OSError` → return). Correct.
- **`stop()`**: pipe close is the only graceful path on Windows, then `TerminateProcess` after
  `STOP_GRACE`. Correct. W-3 (observation): on POSIX `stop()` runs `kill` through `PATH`, not
  the syscall.

#### Port note for #28

Checked against the current origin/feat/web `876f21e` (the note names `c6160f8`; `876f21e`
contains it). `git merge-tree` reports conflicts only in `python/aeroforge/server/cli.py` and
`docs/api.md`. Applying the note verbatim to feat/web's `cli.py` (one argument; the
`server = _Server(…)` / `stop_server_with_parent(server, grace_s=SHUTDOWN_GRACE_S)` /
`server.run(…)` hook) needs nothing else: `test_parent_watch.py`, all server and activity tests
and my orphan tests pass, and the desktop contract test passes and catches both drifts.
`grace_s=SHUTDOWN_GRACE_S` makes the parent-gone bound the same value by construction. It also
fixes DV-14 (feat/web's stamp-checked cleanup) and DV-15 (`timeout_graceful_shutdown` bounds
`wait_closed`), so both are branch-local. DV-13 remains after the merge.

#### Defects (round 2)

| ID | Severity | New / pre-existing | Finding | Reproducer |
|---|---|---|---|---|
| DV-15 | **Medium** (this branch; fixed by #28 on merge) | new (42949f6 claim) | "forced after 10 s" does not hold: after `force_exit` uvicorn 0.56 still awaits `Server.wait_closed()`, which on Python ≥ 3.12 waits for every open connection, and this branch sets no `timeout_graceful_shutdown`. An orphaned service with one open request lives indefinitely; with the shell alive, SIGTERM ends in the kill at `STOP_GRACE` and the token, launch-url and ui-origin files are left. Seen in the real app without any extra client (1/5 SIGTERMs right after start). The lifecycle's L13a is exposed to the same 1-in-5 race | `verify_desktop_orphans.py::test_o6…`, `::test_o9…`, `verify_desktop_orphans_live.py::test_dv15…` (strict xfails) |
| DV-18 | Medium (Windows; code review) | pre-existing | sidecar `python.exe` started without `CREATE_NO_WINDOW`: a visible console window per Python process; closing it kills the service ungracefully | `verify_r2.rs::verify_dv18…` (`#[ignore]`) |
| DV-13 | Low | new | POSIX watchdog binds to the parent PID read after the app import (seconds after spawn); a parent that died earlier is never noticed when the pipe's write end is held elsewhere (double fault: today only the shell holds it) | `verify_desktop_orphans.py::test_o5b…` |
| DV-14 | Low (this branch; fixed by #28 on merge) | new (exposed by 42949f6) | `remove_token_file` deletes the port's `ui-origin`/`launch-url`/`open-ui` files unconditionally; a late cleanup of a shutting-down server deletes the next server's | `verify_desktop_orphans.py::test_o8…` |
| DV-16 | Low | residual of DV-7a | raw byte / C strings inside a test module hide all later code from the telemetry scan | `verify_desktop_r2.py::test_dv16…` (×3) |
| DV-17 | Nit | new (sign_release.py) | `TAG_RE` uses `\d`, so non-ASCII digits are accepted as a tag | `verify_desktop_r2.py::test_sign_release_refuses_a_malformed_tag[…]` |

Round-1 defects DV-1…DV-12, P-1…P-4, MH-1/MH-3 (on this branch), O3, the AeroSandbox stripping and
the rustls provider panic are **fixed**, each guarded by a test that fails when the fix is
reverted (table above), except DV-11's caps, which only the opt-in live test guards.

#### Test-harness notes

- T-1: the round-1 test `…prerelease_signature_for_the_stable_version` asserted only that some
  error exists; since the platform/file-name binding its fixture fails for its file name, so it
  passed with the DV-3 fix reverted. It now asserts the version error.
- T-2: after a SIGKILL of the app, macOS shows "reopen windows?" (`NSPersistentUIRestorer`) on the
  next launch of the same bundle id, a modal that blocks the app before `setup`. My first live
  run lost every test to it. My live tests pass `-ApplePersistenceIgnoreState YES` (argument
  domain only; nothing written to the user's defaults). The lifecycle and round-1 live tests do
  not, and can hit the same modal after L13b/c.
- T-3: `.venv`'s base interpreter is a uv-managed CPython inside another worktree's
  `desktop/.cache/python` (uv's shared install dir), not inside this worktree.

#### Status and merge recommendation

- Status: **implemented** (unchanged). The trust chain, data safety and orphan handling are
  measured with stated tolerances and mutation-checked, but Windows, x86_64 and the release
  workflow have never run, and DV-15/DV-18 are open. "Numerically verified" does not apply to
  this module.
- Desktop architecture: accept as amended, after correcting "forced after 10 s" (true only with feat/web's
  `timeout_graceful_shutdown`). Offline release signing (rewritten): **accept**. No secret in any workflow, signing
  is local and verified, the draft gate holds.
- Merge: **merge after #28**, in the stated order (#18 → #31 → #28 → #36), applying the port
  note: on that tree DV-14 and DV-15 are fixed (measured). Do not merge #36 before #28: on its own
  it ships DV-15. Fix DV-18 before the first Windows build, and DV-13/DV-16/DV-17 at leisure.

## 4. Round 3 re-check (verify/desktop-r3; feat/desktop `4ad6e88`: measured platform minimums and fix round 3)

Independent verifier, fresh worktree, own `.venv`, `target/`, `node_modules` and app builds. Keys:
throwaway only, in a temporary directory, deleted afterwards. No workflow run, nothing published,
no sudo, nothing installed globally; only processes started by this verifier are signalled, by
PID; every CPU-heavy command runs under the host's shared CPU-job limit. Another session may
run its own app on port 47610: my live tests use other ports and never touch it.

### 4.1 Expectations and tolerances (committed BEFORE any test was run)

Written after reading the code, the PR #36 description (fix round 3, measured platform minimums, the rewritten #28
port note), the desktop, release-signing, and platform-floor specifications, and §1–§3; only `uv sync` had run. Severity scale as in §2.3.
"Mutation check" = revert the fix locally (never committed), run the guarding test(s), expect a
FAIL, restore with `git checkout`; a fix whose tests still pass when it is reverted is a weak
guard (Low). Tolerances (from the code, not from measurements): `SHUTDOWN_GRACE_S` = 10 s,
`STOP_GRACE` = 15 s, shell fallback `T_sig` = 2 + 15 + 3 = 20 s, orphan bound
`T_orphan` = 10 s + 5 s = 15 s (+ 1 s watchdog poll where the watchdog is the trigger).

**A. Fix round 3**

| ID | Expectation (pass criterion) | Mutation check |
|---|---|---|
| R3-15a | L13a (SIGTERM to the real app) repeated **25×** on my builds: every run app exit 0, service PID gone and port free within `T_sig`, none of `api-token-`/`launch-url-`/`ui-origin-`/`open-ui-` left. Any run > `STOP_GRACE` (= the shell's kill) or with a file left = FAIL. Expected distribution: most < 3 s, the rest ≤ `SHUTDOWN_GRACE_S` + 1 s (bounded path) | — |
| R3-15b | Service level: a held request (incomplete body), a held keep-alive connection, and an open event WebSocket each delay shutdown by at most `SHUTDOWN_GRACE_S` + 1 s after SIGTERM, pipe EOF or parent death; the cleanup runs (no file left), exit 0 | drop `timeout_graceful_shutdown` → round-2 `test_o6`/`test_o9` and my tests fail |
| R3-15c | An orphaned service whose analysis job is still running (graph nodes run in a `ThreadPoolExecutor`, whose non-daemon workers Python joins at exit) is gone within `T_orphan` **or** the report states how long it outlives the shell. A service process that outlives the shell by more than `T_orphan` while holding the home is recorded as a defect (severity by impact: a second app start would run a second service on the same home) | — |
| R3-13 | With `--parent-pid`: a parent that dies at any moment of the start-up (swept 0–3 s after spawn, with the pipe's write end held by a grandchild so only the PID watch can fire) is noticed: the server is gone within `T_orphan` + 1 s, no file left, never left serving. A wrong `--parent-pid` fails safe (stops). `--parent-pid` without `--exit-with-parent-pipe` → exit 2. The shell passes `--parent-pid <its own pid>` (L13 + live `ps`) | arm the watch after the imports again, or ignore `parent_pid` → round-2 `test_o5b` and the implementer's start-up tests fail |
| R3-14 | Cleanup removes only what this server wrote: (a) every file of a newer server on the same port survives the older server's cleanup; (b) a same-text replacement (new inode, same origin text) survives; (c) its own files are removed even if the token file was removed first; (d) a populated state directory (other ports, unrelated names, a symlink) is byte-identical after start/stop apart from the server's own files | unconditional unlink → round-2 `test_o8` fails |
| R3-18 | By reading: every child-process start in non-test shell code goes through `service::command()` (I list each call site); no plugin path starts a *console* program on Windows (tauri-plugin-updater 2.14.1 and tauri 2.13.0 sources read as untrusted data); the guard test fails when a direct `Command::new(` is added. A spawn that compiles but evades the textual guard (alias import) = weak guard (Nit). The `cfg(windows)` test is not run (no Windows host): "written, not run" is not a pass | add a direct spawn in `lib.rs` → guard fails |
| R3-16 | Fuzzing the Rust lexer: generated token streams with raw strings (`r`, `br`, `cr`, 0–3 `#`), byte/C strings, escaped quotes, nested block comments, lifetimes and labels vs char/byte literals (including `'{'`, `'}'`, `'\u{7d}'`), raw identifiers, number suffixes and braces inside every literal form, placed in `#[cfg(test)] mod tests { … }` and followed by a non-test URL. Oracle: `rustc` (edition 2024) accepts the file (the stream inside a `macro_rules!` sink, so lexical validity and delimiter balance are what rustc checks). Pass: for **every** rustc-accepted case the URL after the module is flagged. Also: the text `#[cfg(test)] mod x {` inside a comment, doc comment or string of non-test code must not hide later non-test code. Any miss = defect (Low, the DV-7/DV-16 class) | old matcher → round-2 `test_dv16` ×3 fail |
| R3-17 | `TAG_RE` rejects every Unicode decimal digit other than ASCII 0–9 in every numeric position, accepts ASCII tags; non-SemVer ASCII forms (leading zeros, empty pre-release identifiers) are recorded as observations, not defects (the client's SemVer parser refuses them) | `\d` → round-2 tag test fails |
| R3-11 | Cap unit tests run in the gate (not only opt-in live) and hold at the boundary | remove the streamed cap → unit tests fail |

**B. Measured platform minimums**

| ID | Expectation |
|---|---|
| M-1 | `otool -l` on **every** Mach-O file in my freshly built `AeroForge.app` (thin and every fat slice): max `minos` ≤ 26.0 = `LSMinimumSystemVersion`; `os_floor.py` agrees with `otool` on every file (same value). I tabulate the floor per component (shell, Python runtime, wheels, native extension, solvers if bundled) |
| M-2 | The 26.0 solver floor: `otool -l` on the members of the host's Homebrew GCC runtime archives (`libgfortran.a`, `libquadmath.a`, `libgcc.a`), read only; the PR's "all members 26.0" must hold |
| M-3 | Linux ELF `GLIBC_` needs of a Linux build made by me in my own container from the existing `aeroforge-desktop-linux-test:22.04` image with `--network none` (container removed afterwards): highest need ≤ 2.38, and the PR's 2.34 (deb) / 2.35 (AppImage) reproduced. If an offline build is impossible, recorded as **not measured** with the reason (no network fetch) |
| M-4 | Drift: each stated minimum, changed alone (json value; `tauri.conf.json`; one occurrence in the release notes; one in the design doc; a runner label; the Dockerfile `FROM`; `process.md`, `testing.md`, `code-signing.md`), makes `tests/test_platform_minimums.py` FAIL. A statement the PR says is kept equal whose drift passes = weak guard (Low) |
| M-5 | Runners: `macos-26` (arm64) and `macos-26-intel` are real GitHub-hosted labels whose OS is ≥ 26.0 (checked against GitHub's public documentation, read only; unverifiable = recorded as such); Linux `ubuntu-22.04`/`-arm` (glibc 2.35 ≤ 2.38); docs (design §3.15, process, testing, notes) agree with the workflow |
| M-6 | #38's `platform-policy.json` at `b6d7b39` says 26.0 / 2.38 = `desktop/platform-minimums.json`; the PR #36 "Port note for #38" that says it is still 15.0 / 2.35 is stale and is recorded as such |

**C. Lifecycle L0–L14** on fresh builds by me (N = 0.0.1, N+1 = 0.0.2, throwaway keys): every
check PASS (28/28); L13 service command lines carry `--parent-pid <app pid>`; L14 highest macOS
= 26.0.

**D. #28 port note (three steps).** Throwaway local merge of `4ad6e88` with origin/feat/web
`66559df` in a scratch worktree (never pushed): conflicts exactly `cli.py`, `security.py`,
`docs/api.md` (+ a local-only state file modify/delete); applying steps 1–4 verbatim gives a tree where
`tests/test_parent_watch.py`, the server/security/activity tests, round-2 orphan tests and the
desktop `stop_grace_matches_the_server_contract` pass. A needed change the note does not mention
= note incomplete (Low).

**E. Privacy.** Exact updater request headers: manifest GET `{host, accept: application/json,
user-agent: tauri-plugin-updater/2.14.1}`, artifact GET `{host, accept: application/octet-stream,
user-agent: …}` (plus transport headers only if the plugin's own code sends them); no cookie, no
query, no body; zero requests with auto-check `ask`/`off`; sidecar env allow-listed (+
`OTEL_SDK_DISABLED`), and `--parent-pid` is the only new argument (a PID, not an identifier
sent anywhere).

**Gate.** `bash scripts/check.sh` exit 0 on verify/desktop-r3 with every new defect a strict xfail
or `#[ignore = "defect …"]`.

### 4.2 Results

Host: macOS 27.2 (Darwin 27.2.0) arm64, load average 40–57 from other workers throughout. Fresh
`uv sync --all-extras --all-groups`, `npm ci` (web, desktop), desktop `target/` and app builds in
this worktree; every CPU-heavy command under the host's shared CPU-job limit. Throwaway keys and
certificates only, in the scratch work directory, deleted at the end. No GitHub endpoint was
contacted by the app, no workflow ran, nothing was published; the only container
(`af-recheck-desktop3-*`, `--rm`, `--network none`) is gone.

#### Evidence

| Source | Result |
|---|---|
| Lifecycle build + prepare (fresh N = 0.0.1, N+1 = 0.0.2, throwaway keys, `sign_release.py`) | rc 0, 3 min 34 s |
| Lifecycle run L0–L14 on those builds | **28/28 PASS**. L13a/b/c: service gone after 0.28 / 0.42 / 0.42 s, `parent_pid_stated: true`, no file left; L14: N and N+1 251 files each, highest macOS 26.0, `LSMinimumSystemVersion` 26.0 |
| L13a repeated (`--only l13a --repeat 25`) | **25/25 PASS**, app exit 0 every time, no file left, every command line with `--parent-pid`. 21 runs 0.23–0.45 s; **4 runs 10.30–10.36 s** (an IDE connection still open: the bounded path, ended at `SHUTDOWN_GRACE_S` with the cleanup done); none near `STOP_GRACE` |
| `tests/verify_desktop_r3.py` (new, 63 tests) | 48 passed, 15 strict xfails (DV-19 ×4, DV-20, DV-21 ×2, DV-22 ×7, DV-23), in the gate run below |
| rustc-oracle fuzz of the lexer (`scratchpad/fuzz/fuzz_lexer.py`, seeds 11–14) | 8000 token streams, 6384 accepted by rustc 1.100.1 (edition 2024), **3 misses**, all minimising to `'r"…"` or `r#r"…"` (DV-21) |
| Live tests on my builds (`AEROFORGE_VERIFY_DESKTOP_WORK`): round-1 `verify_desktop_live.py`, round-2 `verify_desktop_r2_live.py`, `verify_desktop_orphans_live.py` | 39 passed; 1 **XPASS(strict)**: the round-2 live DV-15 test still carried its xfail marker (T-r3-2; marker removed here) |
| Trial merge 4ad6e88 + origin/feat/web `66559df` (scratch worktree, own venv, never committed or pushed, removed) | conflicts exactly `cli.py`, `security.py`, `docs/api.md`, local-only state file (modify/delete). Port note applied: 803 passed, 14 xfailed, **2 failed** (feat/web's `verify_web_r4_unit.py::test_e5_…` pins the CLI argument set; round-2 `test_o5b` race, T-r3-3). Desktop `stop_grace_matches_the_server_contract` passes on the merged `cli.py` |
| Offline Linux shell build (image `aeroforge-desktop-linux-test:22.04`, aarch64, `--network none`, host crate cache copied in read-only) | debug profile (the release profile refuses to build without the production updater key, by design): highest need **GLIBC_2.34** (`__libc_start_main`, `pthread_*`, `dlopen`), no GLIBCXX |
| `gcc:14` image (offline): a Fortran program with `-static-libgfortran -static-libgcc -static-libquadmath` | needs **GLIBC_2.38** (`__isoc23_strtol`, `fmod`); build host Debian glibc 2.41 |
| `bash scripts/check.sh` (full, under the host's shared CPU-job limit; live tests not enabled) | **PASS** (exit 0): pytest 1477 passed, 40 skipped, 15 xfailed (exactly the new strict xfails); vitest 214/214; desktop Rust incl. `verify_policy` 7/7 and `verify_r2` 5/5; fmt, clippy (incl. test features), cargo-deny, licences, notices, telemetry guard, pip-audit, web build green |

#### Mutation checks (fix reverted locally, never committed; restored with `git checkout`)

| Fix | Mutation | Guarding test(s) |
|---|---|---|
| DV-15 | drop `timeout_graceful_shutdown=SHUTDOWN_GRACE_S` | **FAIL** (4 tests: round-2 `test_o6`, `test_o9`, my `r3_15b` held-request cases) |
| DV-14 | unconditional unlink (round-2 behaviour) | **FAIL** (4 tests: round-2 `test_o8`, implementer cleanup tests) |
| DV-17 | `TAG_RE` back to `\d` | **FAIL** (2: round-2 tag test, my R3-17) |
| DV-13 | probe ignores `--parent-pid` and the ppid = 1 rule, watch armed late (at attach) | **FAIL** (13 tests: round-2 `test_o5b`; 8 of my 14 R3-13 sweep cases (with `--parent-pid`: 0, 0.05, 0.15, 0.4 s; without: 0, 0.05, 0.15, 0.8 s) and the wrong-PID case; implementer `test_the_probe_with_a_stated_parent_pid`, `…reparented_to_pid_1…`, `…killed_during_startup_is_noticed_through_the_stated_pid`). The other sweep cases pass under the mutation: there the late watch still sees the PID change |
| DV-16 | round-2 `check_no_telemetry.py` (before the lexer) | **FAIL** (7 tests: round-2 `test_dv16` ×3, implementer `byte-raw-hash` and `nested-comment` forms, my `br"\"` and `cr#"\"#` forms) |
| DV-18 | a direct `std::process::Command::new` in `lib.rs` | **FAIL** (`every_child_process_starts_without_a_console_window`) |
| DV-18 | an aliased spawn (`use std::process::Command as Proc; Proc::new`) | **passes**: weak guard, DV-23 (Nit) |
| DV-18 | drop `creation_flags(CREATE_NO_WINDOW)` | not checkable here: `cfg(windows)` code is not compiled on macOS; the Windows test is written, never run |
| DV-11 | streamed manifest cap → `if false` | **FAIL** (`the_manifest_reader_refuses_a_body_over_the_cap`) |
| DV-11 | drop the received-bytes artifact cap | **FAIL** (`the_size_caps_are_one_mib_and_one_gib_and_hold_at_the_boundary`) |

#### Pass/fail per expectation (§4.1)

| ID | Result | Evidence / note |
|---|---|---|
| R3-15a | **PASS** | L13a ×25 above |
| R3-15b | **PASS** (with T-r3-1) | held request, idle keep-alive, open event WebSocket × SIGTERM / pipe EOF: all gone within `SHUTDOWN_GRACE_S` + 1 s (held request: test 11.7 s including start-up; keep-alive and WebSocket tests < 1 s in total), no file left. SIGTERM exits with −15 (uvicorn re-raises the captured signal after a complete shutdown, documented in `cli._server_class`): my "exit 0" criterion was wrong for that path, see T-r3-1 |
| R3-15c | **FAIL → DV-20** | orphan with a running analysis node: port closed and files removed within the bound, but the process stays alive until the job ends (> `T_orphan`; exits < 5 s after the node is released) |
| R3-13 | **PASS** | parent killed 0, 0.05, 0.15, 0.4, 0.8, 1.5, 3 s after spawn, pipe held by a grandchild, with and without `--parent-pid`: 14/14 gone, no file; wrong (live sibling) PID fails safe in 0.6 s; `--parent-pid` alone → exit 2; L13 command lines carry `--parent-pid <app pid>` |
| R3-14 | **PASS** | populated state dir (other port, `.bak`, unrelated names, a symlink) inode- and byte-identical after start/stop; same-text replacement of `ui-origin` survives; own files removed after the token file was deleted first |
| R3-18 | **PASS by reading**, guard **weak (DV-23)** | non-test spawns: `Sidecar::python_cmd` (migration, service, component import), `kill` in `stop()`, and `open`/`explorer`/`xdg-open` for the release page, all via `service::command()`. tauri-plugin-updater 2.14.1 on Windows starts the installer with `ShellExecuteW(SW_SHOW)` (a GUI installer, window intended); tauri 2.13.0 `restart` starts the GUI app itself; neither is a console program. Python service: no `creationflags`/`CREATE_NEW_CONSOLE`; solvers inherit the hidden console. Windows behaviour itself: **not tested** |
| R3-16 | **FAIL → DV-19, DV-21** | lexer inside test modules: 6384 valid cases, 3 misses (DV-21). Module head found by a raw-text regex: marker in a comment/string hides later code (DV-19). Round-2 DV-16 forms and the implementer's 16 forms pass |
| R3-17 | **PASS** | none of 670 non-ASCII `Nd` digits accepted in any position. Observation: `v01.2.3`, `v1.2.3-.`, `v1.2.3-a..b`, `v1.2.3-01` match (not SemVer; the client refuses such a version, fails closed) |
| R3-11 | **PASS** | both cap unit tests in the gate; both mutations fail them |
| M-1 | **PASS** | 222 Mach-O files (229 slices) in my N bundle: `otool` and `os_floor.py` agree on every file. Floors: shell 26.0 (= `minimumSystemVersion`, set by config), numpy/scipy 14.0, pyarrow 12.0, everything else 11.0 (fontTools' universal2 x86_64 slices 10.13); wheel tags and `.a` members ≤ 14.0. **No solver is bundled** (`tools/` has only `SOLVERS.json`), so nothing in this branch's own build measures above 14.0; the 26.0 floor comes from the solver payloads (#38, `build_solvers.py`) |
| M-2 | **PASS, with a doc error** | host Homebrew GCC 16.2.0: `libgfortran.a` 903/903 members minos 26.0, `libquadmath.a` 114/114 26.0, but **`libgcc.a` 414/414 at 11.0** (and `libgcc_eh.a` 11/11 at 11.0). The PR and design doc §3.15 say all three are 26.0 (DV-25, Nit). The 26.0 floor stands (libgfortran/libquadmath) |
| M-3 | **PARTIAL** | shell on 22.04 aarch64: GLIBC_2.34 (PR: 2.34) ✓; the 2.38 floor from `gcc:14` static libgfortran reproduced ✓. Runtime, wheels, deb and AppImage **not measured** (they need network downloads: python-build-standalone, manylinux wheels, npm) |
| M-4 | **FAIL → DV-22** | 16 single-statement drifts: json ×3, `tauri.conf.json`, notes' Windows line, workflow runner ×3 and Dockerfile caught; one release-notes line (macOS or glibc), the design-doc minimum row and runner table, `process.md`, `testing.md`, `code-signing.md` **not caught** (7/16) |
| M-5 | **PASS** | GitHub's changelog of 2026-02-26 lists `macos-26` (arm64) and `macos-26-intel` (x64) as GA standard runners ([changelog](https://github.blog/changelog/2026-02-26-macos-26-is-now-generally-available-for-github-hosted-runners/)); Linux `ubuntu-22.04`/`-arm` (2.35 ≤ 2.38); workflow, design §3.15, process.md, testing.md and the notes agree today |
| M-6 | **Stale note, as expected** | `b6d7b39` (origin/feat/component-manager) `platform-policy.json` `max_floor` = macOS 26.0 / glibc 2.38 = `desktop/platform-minimums.json`. The PR's "Port note for #38" ("still says macOS 15.0 / glibc 2.35 … should be raised") is stale: nothing to raise; only the equality test and the single-source follow-up remain |
| C lifecycle | **PASS** | 28/28; L13 `parent_pid_stated`; L14 26.0 |
| D port note | **FAIL → DV-24 (Low, note incomplete)** | steps 1–3 produce a working server (parent-watch, server, security, activity, web-fix suites, my orphan tests, the desktop contract test). Missing: (a) feat/web's `tests/verify_web_r4_unit.py::test_e5_owner_seam_is_unreachable_from_config_env_or_cli` pins the CLI argument set and fails with `--exit-with-parent-pipe`/`--parent-pid`: it must be updated in the merge; (b) step 4 ("keep feat/web's text") would drop this branch's three `/api/activity` rows: the only `docs/api.md` conflict hunk is those rows (the Supervised-mode bullet merges cleanly); (c) step 3's snippet elides the two `add_argument` help texts (`help=...`): take them from this branch's `cli.py` |
| E privacy | **PASS** | measured exactly: manifest GET `{accept: application/json, user-agent: tauri-plugin-updater/2.14.1, host}`, artifact GET `{accept: application/octet-stream, user-agent: …, host}`; no cookie, query, content-length or body. L10a: zero requests with auto-check off; L10b one manifest GET; round-1 E2.1/E2.5 (loopback-only start-up, allow-listed sidecar env) pass. `--parent-pid` is a local PID passed to a local child, never sent anywhere |

#### Defects (round 3)

| ID | Severity | New / pre-existing | Finding | Reproducer |
|---|---|---|---|---|
| DV-20 | **Medium** | pre-existing mechanism, newly found | An orphaned service with an analysis job running does not exit within the bound. After the parent watch fires, uvicorn shuts down, the port closes and the cleanup runs, but graph nodes run on a `ThreadPoolExecutor` (`graph/engine.py`), whose non-daemon workers Python joins at interpreter exit, and nothing cancels active runs at shutdown. The process (and any solver it started) lives until the job ends: up to the run's own timeout. Meanwhile the next app start launches a second service on the same home. The desktop specification's "the service never outlives the shell" is false while a job runs. Fix: in supervised mode, cancel active runs at shutdown (each job has `cancel`) and kill their solver children, or `os._exit` after the cleanup; and/or a home lock so a second service refuses a home in use | `verify_desktop_r3.py::test_dv20_…` (strict xfail), plus the observation test pinning what holds |
| DV-24 | Low | new (port note) | #28 port note incomplete: (a) feat/web's argument-set test must be updated; (b) step 4 would drop the `/api/activity` docs; (c) help texts elided | trial merge (report only; not reproducible on this branch) |
| DV-19 | Low | residual of DV-7a/DV-16 | Telemetry guard: the test-module head is found by a regex on the raw text, so `#[cfg(test)] mod x {` in a comment, string or raw string of non-test code hides the code after it | `verify_desktop_r3.py::test_dv19_…` ×4 |
| DV-21 | Low | residual of DV-16 | Lexer: `'r` (lifetime) or `r#r` (raw identifier) followed by a string literal is lexed as a raw string; the module's closing brace is lost and all later code is hidden. Found by the rustc-oracle fuzz | `verify_desktop_r3.py::test_dv21_…` ×2 |
| DV-22 | Low | new (platform-floor check) | Platform-floor equality test: notes and design doc only by substring presence; `process.md`, `testing.md`, `code-signing.md` not at all; 7/16 drifts pass | `verify_desktop_r3.py::test_dv22_…` ×7 |
| DV-23 | Nit | new (DV-18 guard) | The spawn guard is textual; an aliased `Command` import passes. No such spawn exists today | `verify_desktop_r3.py::test_dv23_…` |
| DV-25 | Nit | new (docs) | PR text and design doc §3.15 say Homebrew GCC's `libgcc.a` members are 26.0; measured 11.0 (414/414). The floor is unchanged | report only |

Round-2 defects DV-11 (gate guard), DV-13, DV-14, DV-15, DV-16 (its three forms), DV-17 and DV-18 (as code; Windows untested) are **fixed**. Every guarding test except DV-18's Windows half fails when its fix is reverted (table above).

#### Test-harness notes

- T-r3-1: §4.1 R3-15b said "exit 0" for every trigger. On SIGTERM the server exits with −15 after a complete shutdown (uvicorn re-raises the captured signal; documented in `cli._server_class`, and the shell does not depend on the code). My test asserts −SIGTERM for that path and 0 for pipe EOF. The timing and cleanup criteria are unchanged.
- T-r3-1b: my first `wrong --parent-pid` test passed the test process's own PID, which *is* the parent. It now uses a live sibling.
- T-r3-2: `verify_desktop_orphans_live.py::test_dv15_sigterm_with_an_open_request…` still had its strict xfail (fix round 3 removed the other DV-15 markers, but missed this one in the opt-in module). It XPASSed on my builds. Marker removed here.
- T-r3-3: round-2 `test_o5b` waits for the server to come up after the parent was already killed. Since DV-13's fix, the server may stop before it is ever "up". On the trial merge 4 of 5 runs failed waiting 90 s, although the server was gone with no file left (my R3-13 sweep). The test now waits for "up or gone"; then 5/5 pass. Its assertions (gone within the bound, no file left) are unchanged.
- The platform-floor drift and the #28 trial merge ran in scratch copies, because the full lifecycle (L14) and other live runs read the worktree at the same time.

#### Status and merge recommendation

- Status: **implemented** (unchanged). Fix round 3 holds on every measured path (L13a ×25, held connections, start-up deaths, cleanup ownership, caps), mutation-checked. Still: DV-20 is open, Windows has never run (DV-18's runtime half is untested), x86_64 macOS and the Linux bundle floors were not measured here, and the release workflow has never run.
- Desktop architecture: accept as amended, adding that a running analysis keeps an orphaned service alive until DV-20 is fixed. Measured platform floors as implemented: accept; tighten the equality test (DV-22) and fix the `libgcc.a` wording (DV-25).
- Merge: **merge after #28**, in the stated order (#18 → #31 → #28 → #36). Amend the port note first (DV-24: update feat/web's argument-set test; keep the `/api/activity` rows; take the help texts from this branch). Fix DV-20 before the first public release; DV-19/21/22/23/25 at leisure.

## 5. Round 4 re-check (verify/desktop-r4; feat/desktop `0d99bfa`: fix round 4 and GitHub Releases distribution)

Independent verifier, fresh worktree (`.worktrees/recheck-desktop4`), own `.venv`, `target/`,
`node_modules` and app builds. Keys: throwaway only, in a temporary directory, deleted afterwards.
No workflow run, nothing published, no tag, no release, no sudo, nothing installed globally; only
processes started by this verifier are signalled, by PID; every CPU-heavy command runs under the
host's shared CPU-job limit. Port 47610 may belong to another session: the lifecycle (which
needs it) runs only while it is free, and my own live tests use other ports.

### 5.1 Expectations and tolerances (committed BEFORE any test was run)

Written after reading the code diff `69613c9..0d99bfa`, the PR #36 description ("Fix round 4 +
GitHub Releases distribution", the rewritten #28 port note, the #38 note), the desktop, release-signing,
platform-floor, and GitHub Releases distribution specifications, and §1–§4; only `uv sync --all-extras --all-groups` and `npm ci` (web, desktop) had
run. Severity scale as in §2.3. "Mutation check" = revert or weaken the fix locally (never
committed), run the guarding test(s), expect a FAIL, restore with `git checkout`.

Tolerances, from the code (not from measurements): `SHUTDOWN_GRACE_S` = 10 s; parent watch poll
1 s; `BOUND` (parent gone → service process gone) = 1 + 10 + 2 = 13 s; `HOME_LOCK_WAIT_S` = 20 s
(server and `aeroforge-datastore`); `EXIT_HOME_IN_USE` = 4. Start-up time is excluded from every
bound (timed from the trigger, not from the spawn), because the host runs at load 10–60.

**A. DV-20: job cancellation and one service per home** (live, service level: a "middle" process
stands in for the shell, holds the stdin pipe and is SIGKILLed; the server gets
`--exit-with-parent-pipe --parent-pid <middle>`; my own plugin, my own ports, never 47610)

| ID | Expectation (pass criterion) |
|---|---|
| R4-20a | Kill points. The middle is SIGKILLed (i) during start-up, swept 0–2 s after spawn (before the lock, while waiting for it, before ready); (ii) right after `POST …/runs` (job starting); (iii) mid-node, cooperative thread node; (iv) mid-node, thread node that ignores cancellation; (v) mid-node, `executor = "process"` node, cooperative and one whose child ignores SIGTERM; (vi) during the cleanup (the server already shutting down after a SIGTERM with a stubborn node, then the middle killed); (vii) while `aeroforge-datastore migrate` / `restore` runs as the middle's child. For (i)–(vi): the server process is gone within `BOUND` of the kill (cooperative and process nodes: ≤ 3 s; stubborn thread node: ≥ 9 s and ≤ `BOUND`), the port is free, no `api-token-`/`launch-url-`/`ui-origin-`/`open-ui-` file is left, no node child process survives, and the home lock is free afterwards (`HomeLock.acquire(wait_s=0)` succeeds). For (vii): the home is never left half-migrated (journal recovery as DV-9), and a server or migrate started right after waits for the lock and then succeeds; never two writers at once |
| R4-20b | Exit status (the server as my direct child, so the status is observable): pipe EOF + cooperative job → 0; pipe EOF + stubborn node → **1**, printed "did not stop within", and the state files are already gone when it exits; SIGTERM + cooperative → −15 (T-r3-1); SIGTERM + stubborn → 1. Any other status, or a stubborn exit before 9 s or after `BOUND` = FAIL |
| R4-20c | Simultaneous start: 8 servers on one home released by one barrier, `--home-lock-wait 2`, repeated 10×: exactly one serves each time, every other exits 4 naming the holder's PID; never two listening at once |
| R4-20d | Stale lock: after the holder is SIGKILLed (lock file left, holding its PID), and with a lock file naming a live unrelated PID, a new server starts **without waiting** (no "waiting up to" line) |
| R4-20e | Default wait: a second server on a held home prints "waiting up to 20 s", exits 4 after 20 s (± 2 s) of waiting, names the holder's PID; the holder is untouched. With the parent gone while waiting (supervised), it gives up within 2 s (exit 4) |
| R4-20f | Read-only / unusual filesystems: (1) a home whose parent directory is not writable (`chmod 0555`, the situation of a home at a volume root such as `/Volumes/X`, where `<home>.lock` would go in `/Volumes`); (2) a home on a read-only mounted disk image (`hdiutil`, no sudo); (3) homes on FAT32 and exFAT images (common removable media); (4) a network filesystem: no NFS/SMB mount is possible here without sudo, so `flock` failing with `ENOTSUP`/`ENOLCK` is **simulated** (monkeypatched, labelled as such). Pass: the server either serves (and says the lock is unavailable) or refuses with a clear message and a documented exit status. A Python traceback, an undocumented status, or a home that served at `69613c9` (round 3, checked on the same case) and no longer starts = defect (Low; Medium if a supported default location is affected) |
| R4-20g | Symlinked home: the real path and a symlink to it share one lock (the second is refused); a symlinked parent likewise; a `<home>.lock` that is itself a symlink is refused cleanly (`O_NOFOLLOW`), never followed, never a traceback |
| R4-20h | Case and normalisation (macOS): `…/Home` and `…/home` on the default case-insensitive APFS volume, and NFC vs NFD spellings of one name, are one home → one lock (second refused). On a case-sensitive APFS image they are two homes → both serve |
| R4-20i | The lock is not inherited: no child of the server (process-node child, `multiprocessing` resource tracker) holds the lock file's descriptor (`lsof`), so an orphaned child can never block the next service |
| R4-20j | Shell integration (by reading): the shell's `wait_token` (120 s) exceeds the 20 s lock wait plus start-up; `migrate_home` maps exit 4 to a message that names the cause; the restore is offered only while the service is stopped |
| R4-20k | L13d (the real app, SIGKILL during a job) on my builds, **≥ 20 runs** (`--only l13d --repeat 20`): every run PASS, service gone ≤ limit, no file left, restart runs exactly one new service with exit 0 |

**B. DV-19/DV-21: the lexer.** My own rustc-oracle fuzz with a **different generator** from
round 3's and the implementer's (theirs: a token stream inside a `macro_rules!` sink). Mine
generates whole files of real items (functions with statements, `impl` blocks, nested modules,
labels and loops, closures, `match` with char/byte patterns, attributes, doc comments `///`,
`//!`, `/** */`), interleaved with macro sinks of random token trees, and puts a test module
marker at random code and non-code positions (comment, doc comment, string, raw string with
0–3 `#`, byte/C strings, char literal neighbours, after lifetimes `'r`/`'b`/`'c` and raw
identifiers `r#r`/`r#b`/`r#c`), possibly several test modules, with sentinel URLs in non-test
`const`s before, between and after them. Seeds **4101–4110**, at least **10,000** files. Oracle:
`rustc --edition 2024 --crate-type lib --emit=metadata` (the file must type-check, so code
positions are real code). Pass: for every accepted file, every non-test sentinel URL is reported
and none inside a test module is (a test-module URL reported = false positive, recorded, Nit).
Any miss = defect (Low).

**C. DV-22: the platform-floor equality test.** (1) The 16 statements and the sweep pass on the tree,
and `test_any_single_drift_…` passes. (2) My own drifts, outside the implementer's 64-change set:
phrasing variants of a lower minimum in a swept document ("macOS 15+", "macOS 15 and later",
"macOS 15 or newer", "at least macOS 15", "macOS ≥ 15", "requires macOS 15", "macOS **15.0** or
later", lower-case "macos 15 or later", "glibc 2.35+", "glibc ≥ 2.35", "Ubuntu 22.04 or later"
(implies glibc 2.35)); a statement in an unswept file (README, another design doc, the web UI);
a `runs-on: macos-15` job in the workflow outside the matrix; a statement value written with a
non-ASCII digit; a drifted value inside one of the 16 statements written across a line break.
Pass: a drift inside the PR's stated coverage (the 16 statements, the swept docs and the five
sweep patterns, the workflow) that is not caught = weak guard (Low); a drift outside it (other
phrasing, unswept files) = observation (Nit if a reader would take it as the minimum).

**D. DV-23: the spawn guard.** The real Rust test (`every_child_process_starts_without_a_console_window`),
on mutated copies of the source (restored with `git checkout`): aliased import, multi-line
aliased import, glob and `self` imports, type alias, fully qualified spawn, a spawn on a line that
also holds `//` inside a string literal, a spawn in non-test code placed after the `mod tests`
block, a `/* … #[cfg(test)]\nmod tests … */` comment before a spawn, `std::os::unix::process::CommandExt`
uses. Pass: every form that compiles is flagged. A compiling form the round-3 rule (DV-18) caught
and the new rule misses = regression (Low); any other miss = weak guard (Nit). The round-3
`test_dv23_…` xfail: I confirm whether it re-applies the old rule (then its reason is stale) and
retarget my test to the new rule, pinned to the Rust function's text.

**E. DV-24: the #28 port note.** Throwaway local merge of `0d99bfa` with origin/feat/web
(`1d68808` today, ≥ `3a35833`), by `git merge-tree` and `git archive` into a scratch directory,
never committed or pushed. Conflicts exactly `cli.py`, `security.py`, `docs/api.md`, local-only state file
(modify/delete). The note applied verbatim (my own application, not the implementer's script)
gives a merged `cli.py` with the DV-20 shutdown, the home lock (exit 4) and the downgrade guard
(exit 3) before `bind_listener`. In the scratch tree: the native extension **built from the merged
tree** (own scratch venv) and `npm ci` in `web/`, so the 6 dynamics modules and the 2
`verify_web_recheck_live.py::test_c18…` tests run. Pass: whole suite 0 failed (spawned servers given
the scratch `PYTHONPATH`, as the memory note requires); desktop `stop_grace_matches_the_server_contract`
passes against the merged `cli.py`. A needed change the note does not mention = note incomplete (Low).

**F. GitHub Releases distribution.** (1) `endpoints::tests::manifests_are_github_releases_assets_of_the_repository` pins
`REPO`, the stable/beta manifest URLs and the releases page, and fails when any of them is changed
(mutation). (2) Signature verification unchanged: `git diff 69613c9..0d99bfa` touches no updater
verification code (`updater.rs`, `version.rs`, the pubkey, `build.rs`, plugin config), and the
lifecycle's tampered/wrong-key/unsigned refusals pass. (3) Docs: the unsigned macOS path "open
once, then System Settings → Privacy & Security → Open Anyway" matches Apple's own documentation
(read online as untrusted data), and the docs never instruct right-click → Open as a working
bypass on the supported macOS; Windows "More info → Run anyway". (4) No `secrets.` in any
workflow; `gh release list`, `git ls-remote --tags origin` and `gh run list` show no release, tag
or run created by this round (and I create none).

**G. DV-25 and the #38 note.** Homebrew GCC on this host: `libgfortran.a`/`libquadmath.a`
members 26.0, `libgcc.a` 11.0, as the corrected design doc and PR say (re-measured with `otool`).
The #38 note matches origin/feat/component-manager's current `platform-policy.json`.

**H. Lifecycle L0–L14 + L13d** on fresh builds by me (throwaway keys in a temp directory,
deleted afterwards): **29/29 PASS**; L13 command lines carry `--parent-pid`; L14 highest macOS
26.0. Privacy as §4.1 E: manifest GET exactly `{host, accept: application/json, user-agent:
tauri-plugin-updater/2.14.1}`, artifact GET `{host, accept: application/octet-stream, user-agent}`,
no cookie, query or body; zero requests with auto-check off. The home lock adds no network
activity (it is a local file).

**I. Regression.** `bash scripts/check.sh` exit 0 with every new defect a strict xfail or
`#[ignore = "defect …"]`; every earlier verifier suite (rounds 1–3, Python and Rust) passes, and
`git diff 69613c9..0d99bfa -- tests desktop/src-tauri/tests` changes no assertion, tolerance or
bound of an earlier test (marker removals for fixed defects only).

### 5.2 Results

Host: macOS 27.2 (Darwin 27.2.0) arm64, load average about 10, shared with other workers. Fresh
`uv sync --all-extras --all-groups`, `npm ci` (web, desktop), desktop `target/` and app builds in
this worktree; every CPU-heavy command under the host's shared CPU-job limit. Throwaway keys
only, in a temporary work directory, deleted at the end (checked). No GitHub endpoint was contacted
by the app; no tag, release or workflow run exists or was created (`git ls-remote --tags origin`:
0; `gh release list`: empty; `gh run list`: only GitHub's automatic Dependency Graph runs); nothing
published; no container created. Disk images for the filesystem cases were made with `hdiutil` (no
sudo), mounted under the scratch directory and detached.

#### Evidence

| Source | Result |
|---|---|
| Lifecycle build + prepare (fresh N = 0.0.1, N+1 = 0.0.2, throwaway keys) | rc 0, 2 min 44 s |
| Lifecycle run L0–L14 + L13d on those builds | **29/29 PASS**. L13a/b/c: service gone 0.30 / 0.24 / 0.24 s, `parent_pid_stated`, no file left; **L13d 0.33 s**, job running at the kill, restart = one new service, exit 0; L14: 251 files per bundle, highest macOS 26.0 = `LSMinimumSystemVersion` |
| **L13d ×22** (`--only l13d --repeat 22`) | **22/22 PASS**, service gone 0.22–0.35 s, no file left, every restart exactly one new service, exit 0 |
| Rounds 1–3 live suites on my builds (`verify_desktop_live.py`, `verify_desktop_r2_live.py`, `verify_desktop_orphans_live.py`) | 38 passed, **2 failed: round-2 `test_o8a`/`test_o8b` (O-8)**, which passed in rounds 2 and 3 → **DV-31** (now strict xfails) |
| `tests/verify_desktop_r4_live.py` (DV-31 on the real app), run twice | 2/2 and 2/2 reproduce (strict xfail) |
| `tests/verify_desktop_r4.py` (new) | see the gate row; DV-20 rows below |
| rustc-oracle fuzz, my own whole-file generator (`scratchpad/fuzz4/gen.py`, seeds 4101–4110) | 11,000 files, all accepted by rustc 1.100.1 (edition 2024, `--emit=metadata`: they type-check). **0 misses, 0 false positives.** Control, the pre-fix lexer (`69613c9`): 7,146 misses (6,517 DV-19 class, 229 DV-21 class, 397 both) |
| DV-23 mutations on the **real Rust test** (A0–A8, restored with `git checkout`) | A0 direct, A1 alias, A2 multi-line alias, A3 glob, A4 type alias: **flagged**. A5 `("//", std::process::Command::new("x"))`: **not flagged (DV-32, regression)**. A6 spawn after the `mod tests` block, A7 marker inside a multi-line string, A8 sub-directory module: **not flagged (DV-33, pre-existing)** |
| GitHub Releases endpoint mutations on the Rust test | `REPO`, `STABLE_MANIFEST`, `BETA_MANIFEST`, `RELEASES_PAGE` each changed alone: **4/4 fail** `manifests_are_github_releases_assets_of_the_repository` |
| Trial merge `0d99bfa` + origin/feat/web **`1d68808`** (merge-tree, scratch only, never committed or pushed, removed) | conflicts exactly `cli.py`, `security.py`, `docs/api.md`, local-only state file (modify/delete); note applied by my own script (every anchor matched once); native extension **built from the merged tree**, `npm ci` + `npm run build` in `web/`, `npm ci` in `desktop/`: **2244 passed, 60 skipped (opt-in/environment), 2 xfailed (round-3 DV-23; feat/web's own I1), 0 failed**. The 6 dynamics modules (40 tests) and both `verify_web_recheck_live.py::test_c18…` **ran and passed**. Desktop `stop_grace_matches_the_server_contract` passes against the merged `cli.py` (and fails when the scratch copy's `SHUTDOWN_GRACE_S` is set to 11, so it reads the merged file) |
| `otool -l` on Homebrew GCC 16.2.0 archives | `libgfortran.a` 903/903 members minos 26.0, `libquadmath.a` 114/114 26.0, `libgcc.a` 414/414 **11.0**, `libgcc_eh.a` 11/11 11.0 (one more archive member each: the symbol table) |
| Apple documentation (read online as untrusted data) | developer.apple.com/news/?id=saqachfa (6 Aug 2024): "In macOS Sequoia, users will no longer be able to Control-click to override Gatekeeper …; they'll need to visit System Settings > Privacy & Security"; support.apple.com/en-us/102445 ("Safely open apps on your Mac"): after trying to open the app, System Settings → Privacy & Security → **Open Anyway**, then **Open** in the warning; support guide mh40616: "Open Anyway" stays available about an hour after the attempt, login password asked |
| `bash scripts/check.sh` | **PASS** (exit 0, 11 min 15 s, on `fe18cb0`; live tests not enabled): pytest **1548 passed, 42 skipped, 28 xfailed** (exactly my new strict xfails: DV-26 ×4, DV-27, DV-28, DV-29 ×5, DV-30 ×12, DV-32, DV-33 ×3, DV-34), 0 XPASS; the round-3 DV-23 test passes after retargeting; vitest 214/214; desktop Rust 41 unit + 7 `verify_policy` + 5 `verify_r2`; fmt, clippy (incl. test features), cargo-deny, licences, notices, telemetry guard, pip-audit, web build green |

#### DV-20 measurements (service level; my plugin; ports 47900–47939)

| Case (§5.1) | Result |
|---|---|
| (i) shell killed 0 / 0.1 / 0.3 / 0.6 / 1 / 2 s after spawn | gone 0.48 / 0.25 / 0.19 / 0.18 / 0.18 / 0.19 s; no file, lock free, port free |
| (ii) right after `POST …/runs` (cooperative) | 0.24 s |
| (iii) cooperative thread node | 0.23 s |
| (iv) thread node ignoring cancellation | **10.07 s** ("did not stop within"), no file, lock and port free |
| (v) process node / process node ignoring SIGTERM | 0.24 s / 2.21 s (terminate, then kill after 2 s); no node process left |
| (vi) SIGTERM with a stubborn node, shell SIGKILLed 2 s later (during the cleanup) | gone 10.1 s after the SIGTERM |
| (vii) shell killed during `migrate` (backup phase / step phase, 20,000-file home) | the orphaned migrate finishes; the next `migrate` waits for its lock (4.82 s / 0.34 s) and succeeds; home current, complete, no journal |
| (vii) `migrate` itself SIGKILLed in its backup / its step | lock released with it; next migrate (no wait) recovers (`resumed_after_interruption: true` after the step-phase kill); home complete |
| (vii) a server started while a migration runs | waits ("waiting up to"), comes up only after the migration ended |
| (vii) shell killed 0.3 / 1.0 s into a `restore` | restore goes on; the next `migrate` waits for it (10.0 / 11.4 s), succeeds, home complete |
| (vii) `restore` itself SIGKILLed 0.5 s in (home partial) | rerun restores completely, no wait |
| R4-20b exit status | EOF + cooperative **0** (0.25 s); EOF + stubborn **1** (10.08 s); SIGTERM + cooperative **−15** (0.13 s); SIGTERM + stubborn **1** (10.09 s); no file left in any |
| R4-20c 8 servers at one barrier, ×10 | every round: exactly one serves, the 7 others exit **4** naming the holder |
| R4-20d stale lock (holder SIGKILLed; file naming PID 1) | new server up in 0.30 s, never "waiting" |
| R4-20e default wait | "waiting up to 20 s … (PID n)", exit **4** 20.22 s later; supervised server whose parent dies while waiting: gone 0.22 s later |
| R4-20f filesystems | FAT32, exFAT, HFS+ (case-insensitive) images: lock works, `Home`/`home` share it, server serves. **Not-writable parent, read-only APFS image, symlinked `<home>.lock`, simulated ENOTSUP/ENOLCK: Python traceback, exit 1 (DV-26)**; round 3 served the not-writable-parent and read-only homes (HTTP 200) |
| R4-20g symlinks | real path vs symlink, symlinked parent: one lock (second refused). Lock-file symlink: never followed (target not created) but a traceback (DV-26) |
| R4-20h case / normalisation | default APFS: `Home`/`home` and NFC/NFD `café` share one lock; case-sensitive APFS image: two homes, two locks |
| R4-20i inheritance | during a process node: the lock file is open only in the server (`lsof`), not in its 2 children |
| R4-20j by reading | `wait_token` 120 s > 20 s + start-up ✓; restore offered only while the service is stopped ✓; but `migrate` exit 4 is shown as "Your AeroForge data needs attention" (DV-31) |
| GIL-holding node (`sum(range(N))`) | **alive 18 s after the kill; gone 108.9 s / 121.9 s after it, when the C call returned (DV-28)** |
| `<home>.lock` deleted while held | a second server locks a new file and serves beside the first (DV-34) |

#### Pass/fail per expectation (§5.1)

| ID | Result | Note |
|---|---|---|
| R4-20a | **PASS** (i)–(vii) | every kill point within its tolerance; see the table above. Outside: DV-28 (GIL-holding node) |
| R4-20b | **PASS** | 0 / 1 / −15 / 1 as expected |
| R4-20c | **PASS** | 10/10 rounds |
| R4-20d | **PASS** | |
| R4-20e | **PASS** | 20.22 s; give-up 0.22 s |
| R4-20f | **FAIL → DV-26** | FAT32/exFAT/HFS+ pass |
| R4-20g | **PASS** with DV-26 for the lock-file symlink | |
| R4-20h | **PASS** | |
| R4-20i | **PASS** | |
| R4-20j | **FAIL → DV-31** | second instance: misleading data error after 20 s, or adoption |
| R4-20k | **PASS** | L13d 22/22 |
| B lexer fuzz | **PASS** | 11,000 accepted, 0 misses, 0 false positives; DV-19 and DV-21 fixed |
| C DV-22 | **PASS** for the 16 statements and the 64-change self-mutation; **FAIL → DV-29** (in coverage: a version with another component, a quoted or `runs-on:` runner) and **DV-30** (Nit: other phrasings) | |
| D DV-23 | **PASS** for aliases, glob, type alias (DV-23 fixed); **FAIL → DV-32** (regression of the DV-18 rule) and **DV-33** (Nit, pre-existing) | the round-3 `test_dv23` xfail did re-apply the old rule (its reason was stale); retargeted to the new rule, pinned to the Rust text by SHA-256; marker removed |
| E DV-24 | **PASS** | note complete. Wording only (Nit, no defect number): the three imports for the lock/guard block (`DowngradeError, guard`, `HomeInUseError, HomeLock`, `default_home`) and keeping feat/web's `pinned`/`ui_origins` `create_app` arguments are implied by "copied verbatim", not stated |
| F GitHub Releases distribution | **PASS** | (1) pins mutation-checked 4/4; (2) `git diff 69613c9..0d99bfa` touches only `endpoints.rs` (a test) and `service.rs` (a test) in `desktop/src-tauri`: no verification code, no config, no key; lifecycle L2/L3/L4/L5a–c refusals pass; (3) docs (code-signing.md, notes 0.1.0, design §5.4) give "open once → Privacy & Security → Open Anyway → confirm", name Control-click only as removed, and SmartScreen "More info → Run anyway": matches Apple's pages; (4) no `secrets.` in `.github/` (one comment says "No secrets."), no tag, release or run |
| G DV-25 / #38 | **PASS** | measurements as corrected. #38's `platform-policy.json` (`0a0f8eb`) `max_floor` = macOS 26.0 / glibc 2.38 = `platform-minimums.json`. Observation: the note's "(Windows 10)" is not in #38's file, which sets no Windows floor ("No Windows artifact is built"); when `platform-minimums.json` is deleted for the single source, the Windows minimum needs a home |
| H lifecycle + privacy | **PASS** | 29/29; L10a 0 requests; L10b exactly `{accept: application/json, user-agent: tauri-plugin-updater/2.14.1, host}`; every request including the artifact GET is asserted by round-1 `verify_desktop_live.py` to carry only `{host, user-agent, accept, accept-encoding, connection}`, the fixed user-agent and no query (passed on my builds); the lock is a local file, no network |
| I regression | **PASS** apart from DV-31 and DV-32 | rounds 1–3 suites pass in the gate; the only change to an earlier test's strength is DV-18's rule now applied to comment-stripped lines (DV-32). `test_platform_minimums.py`'s substring checks were replaced by strictly stronger statements |

#### Defects (round 4)

| ID | Severity | New / pre-existing | Finding | Reproducer |
|---|---|---|---|---|
| DV-31 | **Medium** | new, **regression of O-8** (rounds 2–3 PASS) by the DV-20 lock | A second app instance is no longer refused as "already in use". Started while the first runs: its `migrate` waits 20 s for the first service's home lock, exits 4, and the shell shows "Your AeroForge data needs attention before the service can start: see Data below" (the recovery UI) although nothing is wrong. Started together: the second service waits for the lock without binding, its shell's `wait_token` reads the shared `api-token-47610` written by the **first** service and reports ready, i.e. it adopts the other instance's service (its drain/stop then act on it); its own service exits 4 about 18 s later. Fix: the shell should tell the home-in-use case apart (exit 4 / `home_in_use` → "AeroForge is already running"), and read the token only from its own child (stdout or a per-PID file), or refuse a token whose writer is not its child | `verify_desktop_r4_live.py::test_dv31_…` ×2; round-2 `test_o8a`/`test_o8b` (strict xfail, bodies unchanged) |
| DV-26 | Low | new, regression | The home lock crashes the server with a traceback (exit 1) when `<home>.lock` cannot be created or locked: a home whose parent is not writable (a home at a volume root: `/Volumes/X` → `/Volumes/X.lock`), a read-only volume, a lock-file symlink, flock `ENOTSUP`/`ENOLCK` (network filesystems; simulated). Round 3 served the same homes. The desktop's own home (`<app data>/home`) is not affected | `verify_desktop_r4.py::test_dv26_…` ×4 |
| DV-28 | Low | pre-existing mechanism, newly found | A node stuck in a C call that holds the GIL keeps an orphaned service alive until the call returns (measured 109–122 s; bound 13 s): the parent watch, the pipe reader and uvicorn are Python threads. The service-lifetime amendment's "even when a node ignores cancellation" holds only for nodes that release the GIL (sleeps, I/O, numpy, CasADi/IPOPT measured to release it). A fix needs a watcher outside the GIL (e.g. a tiny native thread, or a kernel-level timer armed when the shutdown starts) | `verify_desktop_r4.py::test_dv28_…` |
| DV-29 | Low | residual of DV-22 | Within the stated coverage: `macOS 15.0.1 or later`, `glibc 2.35.1 or later`, `Windows 8.1 or later` escape the sweep (the regexes need " or later" right after one or two numbers); the runner check reads only unquoted `os: macos-N`, so `os: "macos-15"` on one build row or a new job `runs-on: macos-15` passes | `test_dv29_…` ×5 |
| DV-32 | Low | new, regression of the DV-18 rule | `spawn_offenders` strips comments with `split("//")`, which also cuts at `//` inside a string literal, and applies DV-18's own `Command::new(` rule to the cut line: `let _ = ("//", std::process::Command::new("x"));` compiles, passes rustfmt and the guard (real Rust test, mutation A5); the round-3 rule flagged it | `test_dv32_…` |
| DV-34 | Low | new | The lock is an flock on the path, opened with `O_CREAT`: if `<home>.lock` is deleted while held, the next service locks a new file and serves beside the first (two services on one home). feat/web's own lock has the same property (its I1, Info) | `test_dv34_…` |
| DV-27 | Nit | new | With the default development home (`<repo>/.aeroforge`), the lock `<repo>/.aeroforge.lock` lands in the repository root, not ignored (`.gitignore` has `/.aeroforge/` only): `git status` shows it after `uv run aeroforge-server` | `test_dv27_…` |
| DV-30 | Nit | residual of DV-22 (outside stated coverage) | Other phrasings of a lower minimum in swept docs are not caught ("macOS 15+", "and later", "or newer", "at least", "≥", "Requires macOS 15.", bold number, lower-case, "glibc 2.35+", "Ubuntu 22.04 or later", "macOS Sequoia or later"), nor statements in unswept files | `test_dv30_…` ×12 |
| DV-33 | Nit | pre-existing (DV-18 guard) | The spawn guard reads only the text before the first `#[cfg(test)]\nmod tests` of each top-level `src/*.rs`: a spawn after the test module, after that text inside a multi-line string, or in `src/x/mod.rs` is not flagged (real Rust test, A6–A8) | `test_dv33_…` ×3 |

Round-3 defects **DV-19, DV-21, DV-22 (as specified in round 3), DV-23, DV-24, DV-25 are fixed**; **DV-20 is fixed** for every kill point and every node that releases the GIL (DV-28 is the residual) but its lock introduced DV-26, DV-31 and DV-34.

#### Test-harness notes

- T-r4-1: my first stale-lock test unlinked the dead server's files from `state/` instead of `state/server/`; fixed, then 2/2 pass.
- T-r4-2: my first DV-28 run xfailed for the wrong reason: the GIL-holding node starved the API, so `POST …/runs` timed out before the kill. The node now holds the GIL only 3 s after it starts; re-run with `--runxfail`, it fails on the intended assertion (alive at 18 s; gone at 109 s).
- T-r4-3: my first migration kill points landed after a 75 MB migration had already ended (copying is fast); the home now has 20,000 small files and the kill is keyed to the backup / journal phase.
- T-r4-4 (environment): `uv sync` in this worktree chose a managed CPython from **another worktree** (`.venv/pyvenv.cfg`: `home = …/.worktrees/desktop/desktop/.cache/python/cpython-3.13.18-…`). Not a product defect, but every venv made that way breaks if `.worktrees/desktop` is removed.
- Observation (no defect number): the telemetry guard's URL regex needs a word boundary before `https?://`, so a URL glued to a letter (`"rhttps://…"`) is not reported; no real endpoint looks like that.

#### Status and merge recommendation

- Status: **implemented** (unchanged). Fix round 4 holds on every measured DV-20 path (L13d 22/22, every kill point, exit statuses, lock races, stale locks), the lexer (11,000 fuzz files, 0 misses), the pins (mutation-checked) and the port note (0 failures on the full merged tree). Windows still never ran, and the release workflow has never run (by design here).
- **Before merge: fix DV-31** (Medium, a regression of a property verified in rounds 2 and 3: a second instance adopts the first's service, or sends a user with healthy data to the recovery UI). DV-26 (Low regression) should be fixed with it: a clear message and a documented exit, or serving without the lock where it cannot be taken. DV-28, DV-29, DV-32, DV-34 before the first public release; DV-27, DV-30, DV-33 at leisure.
- Service-lifetime (DV-20) amendment: accept, qualified: "even when a node ignores cancellation, provided it releases the GIL (DV-28)"; add that a second instance is refused as "already running" once DV-31 is fixed. GitHub Releases distribution and unsigned macOS Gatekeeper wording: confirmed as implemented (Apple's documentation agrees with the macOS path).
- Merge: **#36 merges after #18 → #31 → #28**, as stated, **once DV-31 (and DV-26) are fixed**, with the #28 port note as written (checked at feat/web `1d68808`: complete).

### 5.3 Resolution (implementer, fix round 5; not a verification)

Recorded by the implementer for the next re-check. Each round-4 marker was removed only after its test passed with `--runxfail`; the test bodies are unchanged. Details and the defect → fix → test table: PR #36, "Fix round 5".

| ID | Resolution | Evidence |
|---|---|---|
| DV-31 | One app instance per data folder: an OS lock on `<app data>/instance.lock` (`instance.rs`). A second launch starts no service and reads no token. It asks the running instance to come to the front, logs "AeroForge is already running with this data folder (… already in use …)", and exits 0. If there is no answer within 5 s it shows the message instead. An exiting instance stops answering, and a successor retries the lock, which keeps the restart after an update working (L1 passes). The token handshake is bound to the shell's own child: `aeroforge-server: ready pid=<pid> token-sha256=<16 hex>` on the child's stdout, checked against `child.id()` and the token file. Exit 4 and `home_in_use` are reported as "already in use" (`HomeState::InUse`) | `test_o8a`, `test_o8b`, `test_dv31_*` ×2 pass on fresh builds (second instance answered in 1.4 s; race: one service, owned by the ready shell) |
| DV-26 | Serve, as round 3 did. The home directory is locked as well as `<home>.lock`, so one lock is enough; a `note:` line names the one that could not be taken. With no lock support: typed `HomeLockUnavailable`, one `warning:` line, serve; migrate/restore warn and continue. No traceback, no new exit code | `test_dv26_*` ×4 pass |
| DV-34 | The POSIX home-directory lock: a recreated lock file does not admit a second service | `test_dv34_*` passes |
| DV-28 | POSIX reaper process with its own interpreter: SIGKILL if the service still runs 11.5 s after the shell is gone; it exits with the service. Windows: qualifier kept ("nodes that release the GIL") | `test_dv28_*` passes (bound 13 s) |
| DV-32, DV-33 | `mask_rust` + `strip_test_modules`; recursive walk. Python transliteration and pins updated | `test_dv32_*`, `test_dv33_*` ×3 pass; 3,000-input Rust/Python differential: 0 differences |
| DV-29, DV-30 | Sweep with any number of version components, more phrasings, macOS names, Ubuntu, README.md; runner labels from `os:`/`runs-on:`, quoted or not | `test_dv29_*` ×5, `test_dv30_*` ×12 pass |
| DV-27 | `.gitignore`: `/.aeroforge.lock` | `test_dv27_*` passes |

## 6. Round 5 re-check (verify/desktop-r5; feat/desktop `b7a6bd6`: fix round 5)

Independent verifier, fresh worktree (`.worktrees/recheck-desktop5`), own `.venv` (base: pyenv
3.13.7, not another worktree's interpreter), `target/`, `node_modules` and app builds. Throwaway
keys only, in a temporary directory, deleted afterwards. No workflow run, tag, release or sudo;
nothing installed globally; only my own processes are signalled, by PID; every CPU-heavy command
runs under the host's shared CPU-job limit; ports 47610/47611 are used only by the lifecycle and
the live app tests, and only while free. **Focused round** (project rule): block only for a
realistic user-facing failure (data loss, wrong instance or service adoption, updater/signature
weakness, hang or crash in a normal flow), a regression, or a broken gate/lifecycle; everything
else is a follow-up.

### 6.1 Expectations and tolerances (committed BEFORE any test was run)

Written after reading `git diff 1056fc5..b7a6bd6`, the PR #36 "Fix round 5" section, §5 and
§5.3, the desktop, release-signing, platform-floor, and GitHub Releases specifications, and Tauri 2.13.0's `restart` (`app.rs`, `process.rs`: the
`ExitRequested`/`Exit` events run first, the `Exit` handler stops the service, then the new
process is started with `open -n -g` and the old one calls `exit(0)`). Only `uv sync`, `npm ci`
and the lifecycle build had been started. Tolerances from the code: `RACE_WAIT` 1 s,
`HANDOFF_WAIT` 5 s, `EXITING_WAIT` 20 s, poll 250 ms; `REAPER_BOUND_S` 11.5 s; DV-20 `BOUND` 13 s.

**A. DV-31, the real app on my builds** (lifecycle work directory, `-ApplePersistenceIgnoreState YES`)

| ID | Expectation (pass criterion) |
|---|---|
| R5-31a | Second launch while the first runs: it exits 0 within `RACE_WAIT` + 1 s + start-up (≤ 10 s at this load), logs "already running … already in use", starts no service (no second `aeroforge.server.cli` process at any 100 ms sample), never runs `datastore migrate`; the first logs `activated`, its service PID, token and files are unchanged and its API answers |
| R5-31b | Simultaneous launches, 2 and 3 at once, ≥ 5 rounds each: in every round exactly one service; its parent PID is the one shell that logged `service_ready`; every other shell reports "already running" and starts no service; no shell reports ready without owning the service |
| R5-31c | Launch during shutdown: the first gets SIGTERM; a second is launched 0 / 0.5 / 2 s later. Pass: the second ends as the only instance with exactly one service (its own child) within 1 + 5 + 20 s + start-up; never a hand-off to the dying instance that leaves no app running, never "needs attention", never two services |
| R5-31d | Post-update restart: lifecycle L1 passes (restart as N+1, one service owned by the new shell); plus a launch by me during the restart window (just after `installed`) never leaves two services or zero running apps |
| R5-31e | Unanswered request: with the first shell stopped (SIGSTOP; resumed afterwards), a second shows the "did not respond" message in its own window after ≈ 1 + 5 + 20 s, starts no service, leaves no `instance.activate` |
| R5-31f | Token binding (by reading + mutation): `wait_token` accepts a token only from a ready line naming `child.id()` and a file whose digest matches; removing the PID check or the digest check makes `the_token_is_bound_to_the_shells_own_service` fail |

**B. DV-26 "serve"** (service level, my ports 47950–47989): not-writable parent (home at a
"volume root"), read-only APFS image (`hdiutil`, no sudo), lock-file symlink, FAT32/exFAT images,
simulated `ENOTSUP`/`ENOLCK` on both locks (monkeypatched, labelled). Pass: the server serves,
with exactly one `note:` line (one lock missing) or one `warning:` line (`HomeLockUnavailable`,
neither lock), no traceback, no new exit code; where one lock is still held, a second service is
refused (exit 4). Where neither lock can be taken, two services on one home **are** possible by
design; pass if that is stated in the service-lifetime amendment text and the user docs (`docs/api.md` or
desktop docs), otherwise a docs follow-up. `datastore migrate`/`restore` warn and continue.
Regression check: `HomeLock.acquire` now creates the home directory; `migrate`/`restore`/`status`
on a missing home behave as at `1056fc5` (a difference = regression).

**C. DV-34**: `<home>.lock` deleted (and recreated) while held → a second service waits and exits
4, never serves; the directory lock is held by the server only (`lsof`), not by its children or
the reaper.

**D. DV-28 reaper** (service level, shell = a "middle" process, as round 4): (1) GIL-holding node,
middle SIGKILLed → service gone ≤ 13 s, reaper gone right after; (2) normal shutdowns (pipe EOF,
SIGTERM, server SIGKILLed directly): reaper gone ≤ 1 s after the server, nobody killed; (3) PID
safety: the reaper kills only while `getppid()` is the server (server dead → reparented → no
kill); (4) no orphan after 20 cycles (process table); (5) the reaper's command line never matches
the lifecycle's service filter and it holds no lock descriptor or socket; (6) Windows qualifier
stated in the service-lifetime specification, `docs/api.md`, the design doc and `docs/modules/desktop.md`.

**E. DV-29/30/32/33**: the round-4 tests pass; my own Rust-vs-Python differential, **3,000 inputs,
seed 5501**, a different generator from the implementer's (random byte-level mixes of code,
comments, nested block comments, strings, raw strings with 0–3 `#`, byte/C strings, char
literals, lifetimes, raw identifiers, test-module shapes and spawn forms, plus `\r`, form feed and
non-ASCII letters), the four Rust functions extracted verbatim from `service.rs` and compiled
standalone. Pass: 0 differences on ASCII-only inputs; differences only from Unicode/line-break
definitions = Nit (the Python copy is a test aid). Guard mutations: a spawn after a test module and
in `src/x/mod.rs` make the real Rust test fail.

**F. MSRV 1.89**: `File::try_lock` is stable since 1.89; the declared `rust-version` must be ≥ the
highest `rust-version` of the desktop's resolved dependencies (`cargo metadata`). A dependency
needing more = understated minimum (Low, follow-up: the measured-floor policy covers OS minimums; no test checks the
toolchain minimum).

**G. #28 port note**: throwaway merge with origin/feat/web `a5f15e8` in a scratch tree (never
committed or pushed): the four expected conflicts; the note applied by me; native extension built
from the merged tree, `npm ci` + build in `web/`; the 6 dynamics modules and the 2 `test_c18…`
tests run; whole suite 0 failed.

**H. Lifecycle L0–L14 + L13d** on my fresh builds: 29/29 PASS, plus L13d ×10. **I. Gate**:
`scripts/check.sh` exit 0; every defect I find is a strict xfail.

### 6.2 Results

Host: macOS 27.2 (Darwin 27.2.0) arm64, load average 7–9, shared with other sessions (six
concurrent CPU-heavy jobs running most of the time). Fresh `uv sync` (base pyenv 3.13.7), `npm ci`
(web, desktop), desktop builds N = 0.0.1 / N+1 = 0.0.2 with throwaway keys in a scratch work
directory, deleted at the end (checked). No tag, release or workflow run; nothing published; no
sudo; disk images made with `hdiutil`, mounted with `-nobrowse` under pytest's temporary directory
and detached.

#### Evidence

| Source | Result |
|---|---|
| Lifecycle L0–L14 + L13d on my fresh builds | **29/29 PASS**. L1 (install + restart as N+1 through the instance lock) PASS; L13a/b/c service gone 0.24 / 0.23 / 0.35 s, `parent_pid_stated`, no file left; L13d 0.34 s, job running at the kill, restart = one new service, exit 0; L14 251 files per bundle, highest macOS 26.0 = `LSMinimumSystemVersion`; L2/L3/L4/L5a–c refusals and L10a (0 requests) / L10b (exact headers) PASS |
| **L13d ×10** (`--only l13d --repeat 10`) | **10/10 PASS** |
| Live suites on my builds: `verify_desktop_orphans_live.py` (7), `verify_desktop_r4_live.py` (2), **`verify_desktop_r5_live.py` (16, new)** | **25/25 PASS** (R5-31e first failed on my own harness, T-r5-2; 1/1 after the fix) |
| `tests/verify_desktop_r5.py` (new, service level, my ports 47950–47989) | 15 passed, 3 strict xfails (follow-ups FU-1 ×2, FU-2) |
| Mutations on the real Rust tests (restored with `git checkout`, never committed) | M1 PID check removed from `wait_token`, M2 digest check removed: `the_token_is_bound_to_the_shells_own_service` **fails** both; M3 a spawn after a test module in `src/r5mut/mod.rs`: `every_child_process_starts_without_a_console_window` **fails**; baseline passes |
| Rust-vs-Python guard differential, **my generator, seed 5501, 3,000 inputs** (the 4 functions extracted verbatim from `service.rs`, compiled standalone with rustc 1.100.1) | `mask_rust` and `strip_test_modules`: **identical on 3,000/3,000**. `spawn_offenders`: **0 differences on 2,000 ASCII inputs**; 160/1,000 inputs with `\r`, `\x0b`, `\x0c`, `\x1c`, `\x85`, ` ` or NBSP differ in the reported line text/numbers, 1 of them in the flagged/not-flagged verdict: Rust `lines()`/`trim()` vs Python `splitlines()`/`strip()` in the **Python copy** (FU-5, Nit). The Rust guard is the authority |
| Declared MSRV vs dependencies (`cargo metadata --locked`, aarch64-apple-darwin, x86_64-pc-windows-msvc, x86_64-unknown-linux-gnu) | declared **1.89**; highest dependency `rust-version` **1.92** on all three (tauri-runtime 2.13.0, tauri-runtime-wry 2.13.0, tauri-utils 2.11.0, wry 0.58.2, tray-icon 0.27.0; webkit2gtk 3.1.0 on Linux). Same `Cargo.lock` as round 4, so 1.88 was understated too (FU-2) |
| #28 trial merge: `b7a6bd6` + origin/feat/web **`a5f15e8`** (`git merge-tree`, `git archive` into a scratch directory, `git init` there for `check-ignore`; never committed or pushed; removed) | conflicts exactly `cli.py`, `security.py`, `docs/api.md`, local-only state file (modify/delete). The note applied **by me** (feat/web's `cli.py` + `patch` of this branch's hunks; the 5 rejected hunks resolved by the note's step 4 text, including the round-5 bullet; `security.py` feat/web's; `docs/api.md` feat/web's reports row + the three `/api/activity` rows; E5 argument set; local-only state file deleted). **Own venv** in the scratch tree, so the native extension was **built from the merged tree** (`_core.abi3.so` from `merge/python`) and spawned servers run the merged code without any `PYTHONPATH` trick; `npm ci` + `npm run build` in `web/`, `npm ci` in `desktop/`. **Whole suite: 2439 passed, 50 skipped, 1 xfailed (feat/web's own I1), 0 failed**. The 6 dynamics modules and both `verify_web_recheck_live.py::test_c18…` **ran and passed**. The 50 skips are opt-in/environment (live desktop work dir, Docker, browser, `verify_web_r6_merge` needing a commit the scratch repository lacks, L14 with no bundle). Desktop `stop_grace_matches_the_server_contract` passes against the merged `cli.py` (copied into my worktree for the run) and fails when its `SHUTDOWN_GRACE_S` is 11 |
| `bash scripts/check.sh` | **PASS** (exit 0, 970 s): pytest **1601 passed, 58 skipped, 3 xfailed** (my strict xfails FU-1 ×2, FU-2; 0 XPASS); desktop Rust 50 unit + 7 `verify_policy` + 5 `verify_r2`; vitest 214/214; fmt, clippy (incl. test features), cargo-deny, licences, notices, telemetry guard, pip-audit, web build green |

#### DV-31 on the real app (R5-31a–f)

| Case | Result |
|---|---|
| R5-31a second launch while the first runs | exit **0** after **1.3 s**; only event `service_error` "AeroForge is already running with this data folder (its data is already in use by that AeroForge window, which has been brought to the front)"; no `home_state` (no migrate), no `service_ready`; the first logged `activated`; sampled max **1** service; first's PIDs and token unchanged, API answers. Round-2 O-8a: same message after 1.5 s |
| R5-31b simultaneous launches, 2 × 5 rounds and 3 × 5 rounds | **10/10**: one service each round, its parent the one shell that logged `service_ready`; every other shell "already running … already in use"; the 100 ms sampler never saw a second service process. O-8b and `test_dv31_two_instances…` PASS |
| R5-31c launch during shutdown (first SIGTERMed; second 0 / 0.5 / 2 s later) | first exit 0; second **ready after 1.0 / 1.5 / 3.0 s** (it took the lock inside `RACE_WAIT` or `EXITING_WAIT`), one service owned by the second shell, max 1 at any sample |
| R5-31d two launches 0.2 s into the first one's shutdown (the restart window generalised: Tauri 2.13 `restart()` = `ExitRequested`/`Exit` → service stopped → `open -n -g` → `exit(0)`) | one ready (owns the one service), the other handed off ("brought to the front") and exited; max 1 service. L1 (the real update restart) PASS |
| R5-31e first shell SIGSTOPped | second shows "… which did not respond. Switch to that window, or quit it and start AeroForge again." in its own window after **26.5 s** (1 + 5 + 20 s), starts no service, leaves no `instance.activate`; the first resumes (SIGCONT) unharmed |
| R5-31f token binding | ready line read from the child's own stdout; PID = `child.id()` and digest = file token's; M1/M2 mutations make the Rust test fail. Adoption impossible, also by the 3-way race above |

#### DV-26 / DV-34 / DV-28 (service level)

| Case | Result |
|---|---|
| Home on a **read-only APFS image** | serves; exactly **one** `note:` line ("cannot open the lock file …/home.lock: Read-only file system (EROFS); the other home lock is held"); no traceback; a second server **exits 4** (the directory lock works read-only) |
| FAT32 and exFAT images | serve, no note or warning; a second server exits 4 |
| Simulated: no lock support (both `flock` calls `ENOTSUP`) | each server serves with exactly one `warning:` line; **two servers serve one home** — the documented DV-26 decision (`docs/api.md`: "serving without the one-service-per-home check"). Realistic only for CLI servers on a lockless network filesystem; the desktop app cannot reach it (fixed port: a second service is refused by the port check) |
| Simulated: `EBADF` / `EIO` on the **directory** lock only (file lock taken) | **traceback, exit 1** (FU-1; strict xfails) |
| Not-writable parent, lock-file symlink, simulated ENOTSUP/ENOLCK (round-4 tests) | PASS in the gate |
| DV-34: `<home>.lock` deleted and recreated while held | second server exits **4** after its 2 s wait; never serves |
| Descriptors (`lsof`) | lock file and home directory open only in the server; the reaper holds neither and no socket; its command line has no `aeroforge.server.cli` |
| Reaper ends with its service | shell killed / server SIGTERM / server SIGKILL: server gone 0.24 / 0.13 / 0.0 s, **reaper gone ≤ 0.05 s after**; the shell stand-in never killed; no "aeroforge reaper:" kill line |
| 20 cycles (alternating shell kill / server SIGKILL) | 20 reapers seen, **0 alive** afterwards |
| Stubborn (GIL-free) node + pipe EOF, ×5 | exit **1** after 10.08–10.11 s, "did not stop within", no file left, reaper never fired (margin to `REAPER_BOUND_S` 11.5 s: ~1.4 s; FU-4) |
| GIL-holding node (round-4 `test_dv28_…`) | PASS in the gate (gone within the 13 s bound) |
| PID safety (reading) | the reaper exits on EOF of its own stdin, whose only write end the server holds (non-inheritable; the engine's process nodes use the `spawn` context), and kills only while `os.getppid()` is the server; once the server has exited the reaper is re-parented, so a reused PID can never be targeted |
| Windows qualifier | stated in `docs/api.md`, `docs/modules/desktop.md`, `docs/design/desktop-updater.md` and the PR's service-lifetime text |

#### Pass/fail per expectation (§6.1)

| ID | Result | Note |
|---|---|---|
| R5-31a–f | **PASS** | |
| B DV-26 | **PASS** | read-only, FAT32, exFAT, unwritable parent, symlink, no lock support; lockless two-service case by design and documented. FU-1 outside the stated errno set |
| C DV-34 | **PASS** | |
| D DV-28 | **PASS** (1)–(6) | |
| E DV-29/30/32/33 | **PASS** | round-4 tests pass in the gate; my differential 0 ASCII differences; FU-5 in the Python copy only |
| F MSRV | **FAIL → FU-2** (Nit, pre-existing; not a regression) | |
| G #28 note | **PASS** | complete for round 5; 0 failures on the merged tree, the 8 previously unrun tests ran |
| H lifecycle | **PASS** | 29/29 + L13d 10/10 |
| I gate | **PASS** | |

#### Blocking defects

**None.** No realistic user-facing failure, regression, or broken gate or lifecycle was found.

#### Follow-ups (not blocking)

| ID | Severity | Finding | Pin |
|---|---|---|---|
| FU-1 | Low (simulated) | `HomeLock.acquire` re-raises any `flock` errno outside its five "unsupported" ones. An error on the **second (directory)** lock after the file lock was taken (`EBADF`, `EIO`) crashes the server with a traceback instead of a `note:` (the file lock already excludes a second service). No such filesystem was available here. Linux NFS/CIFS directories have no `.flock` operation (local lock, no error), but untested filesystems (e.g. macOS NFS/SMB directory locks) could return one. Fix: treat any error on the second lock as a problem | `verify_desktop_r5.py::test_r5_26_an_unexpected_errno_on_the_directory_lock_still_serves` ×2 |
| FU-2 | Nit, pre-existing | `rust-version = "1.89"` is below the locked dependencies' 1.92; nothing checks it (builds use 1.100.1) | `test_r5_msrv_is_at_least_every_locked_dependencys_rust_version` |
| FU-3 | Nit (reading) | A launch that loses the lock race to **another new** instance during an exit (`EXITING_WAIT` ends with `Running`) shows the "did not respond" window instead of asking the winner. Not seen in R5-31d (the loser handed off) | — |
| FU-4 | Nit | Reaper margin: a stubborn node's own exit lands at 10.1 s and the reaper fires at 11.5 s. Under heavy load the reaper could SIGKILL a server in its final cleanup (files left, status −9 instead of 1). A reaper SIGKILL also orphans that service's process-node children. Not observed (5/5 at load ~8) | — |
| FU-5 | Nit (test aid) | The Python transliteration of the guard splits lines and strips whitespace differently from Rust for `\r`, `\x0b`, `\x0c`, `\x1c`, `\x85`, ` ` and NBSP (1 verdict in 1,000 exotic inputs) | — |
| FU-6 | Nit (harness, round-4 test) | `verify_desktop_r4.py::test_r4_20i…`'s `Shell.close()` SIGKILLs the server right after closing its pipe, which orphans the `r4.proc` node (`sleep 600`) on **every gate run** (seen twice; killed by PID). Wait for the server to exit before the kill | — |
| FU-7 | Nit (docs) | Messages: a DV-34 refusal names the PID in the *recreated* lock file ("PID 1"); a read-only home's says "unknown process". `docs/api.md` could add that a home without lock support does not refuse a second server | — |

#### Test-harness notes

- T-r5-1: my first lifecycle `prepare` ran under pyenv `python3`, which has no `cryptography`, so `sign_release.py` failed. Re-run with the worktree venv: PASS. Environment only.
- T-r5-2: R5-31e first failed because my outcome helper cut the message at 110 characters, before "did not respond". Fixed; 1/1 PASS (26.5 s).
- T-r5-3: FU-6's orphans appeared after my merged-tree run and after the gate; both were killed by PID.

#### Status and merge recommendation

- Fix round 5 holds:
  - DV-31 is fixed on the real app: hand-off in 1.3 s; 10/10 simultaneous-launch rounds with one service owned by the ready shell; a launch during shutdown takes over in 1–3 s; the update restart (L1) passes; the 26.5 s fallback works; the token binding is mutation-checked.
  - DV-26 is fixed (serve, with one line).
  - DV-34 is fixed.
  - DV-28 is fixed on POSIX; the Windows qualifier is documented.
  - DV-29/30/32/33 and DV-27 are fixed.
  - The #28 port note is complete at feat/web `a5f15e8`.
- **Merge-ready: yes.** Order: **#31 → #28 → #36**, with the #28 port note as written. Then run L12a on the merged tree (#28's MH-1 merge-order note).
- FU-1 and FU-4 before the first public release; the rest at leisure.
- Service-lifetime amendment text in the PR: accept as written.
