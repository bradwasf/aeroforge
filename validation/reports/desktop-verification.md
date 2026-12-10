# Desktop shell, secure updater and release pipeline: independent verification (T21, PR #36)

Verifier: independent adversarial review sub-agent. Branch `verify/desktop`, from
`origin/feat/desktop` at `4a49ca3` (includes feat/web `775e293`). The implementation is not
changed; tests live in `tests/verify_desktop_*.py` and `desktop/src-tauri/tests/verify_*.rs`.
Defects are strict xfails (Python) or `#[ignore = "defect DV-n"]` (Rust).

## 1. Expectations and tolerances (written and committed BEFORE any test was run)

Everything below was fixed from reading the code, the design (`docs/design/desktop-updater.md`),
D-022/D-023, `docs/release/*` and the owner requirements. Only environment set-up (`uv sync`,
`npm ci`) had run when this section was written. Tolerances are binary unless stated: a
security property either holds for every case or it is a defect.

### 1.1 Updater trust chain (owner: signature verification + HTTPS; stable/beta; newer only)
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
| E1.9 | channel confusion: stable channel receives a manifest whose version is a pre-release (`-beta.N`), validly signed | stable must not offer a pre-release (owner: stable and beta are separate channels) |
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

### 1.2 No telemetry (owner: ABSOLUTELY none; no fingerprinting, tracking ids, analytics)
| ID | Check | Expected |
|---|---|---|
| E2.1 | requests captured by my own HTTPS recorder during: start with `auto_check` = ask; = off; = on (auto check); manual check; download; offline (endpoint down) | ask/off: **zero** requests. on/check: exactly one GET of the manifest per channel URL; download: one GET of the artifact. Offline: start-up completes, no retry storm (≤ 1 attempt per URL) |
| E2.2 | headers and query of every captured request | only `host`, `user-agent: tauri-plugin-updater/<ver>`, `accept`, and transport headers; no query string; no OS version, locale, machine/install id, app version, cookie |
| E2.3 | dependency trees (Python lock and the built runtime's dist-info, web lock and production bundle, desktop Rust lock) | no analytics/crash-reporting/telemetry SDK; `opentelemetry-api` only without SDK/exporter |
| E2.4 | `check_no_telemetry.py` robustness | a guard that misses code placed after a Rust test module, the Python sidecar, or `build.rs` is a defect (Low) because the privacy doc relies on it |
| E2.5 | the sidecar environment | `-I -B`, no `PYTHON*`, no `OTEL_*`/`FASTAPI_OTEL*`, `OTEL_SDK_DISABLED=true` (measured on the live child process) |

### 1.3 Non-interruption (owner: never interrupt simulations, optimisation, unsaved work)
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

### 1.4 Data safety (owner: preserve projects/settings/solver configs/data; safe migrations, recovery, rollback)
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

(filled in after the runs; see below)
