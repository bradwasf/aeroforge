# Release documentation (desktop app)

For the maintainer. Design (Tauri v2 shell, bundled Python service, signed updates, offline
release signing and key management): `docs/design/desktop-updater.md`.

**Releases are built locally with `scripts/release.sh` ([../release.md](../release.md)).** It
supersedes `.github/workflows/release.yml`, which is kept until the maintainer decides whether to
delete it; where the documents below describe "the workflow", the local script now performs the same
build steps on the maintainer's machine.

| Document | Contents |
|---|---|
| [../release.md](../release.md) | **the local release pipeline**: preflight, builds (macOS arm64 native, Linux in Docker, Windows on the VM), artifacts, signing with maintainer-supplied keys, draft publishing |
| [process.md](process.md) | cutting a release: version bump, tag, the workflow (unsigned draft, no secrets), signing on the maintainer's machine (`scripts/release/sign_release.py`), checking and publishing the draft, beta channel, download counts |
| [key-management.md](key-management.md) | the updater (minisign) key: offline generation, encrypted backups, local-only use (never a GitHub secret), rotation, compromise |
| [code-signing.md](code-signing.md) | Apple, Windows (SignPath and alternatives) and Linux signing, on the maintainer's machine once certificates exist; what users see while builds are unsigned |
| [recovery.md](recovery.md) | rollback to the previous app version and to pre-migration data |
| [privacy.md](privacy.md) | no telemetry: exactly what the updater sends (measured), the guard, maintainer download counts |
| [third-party.md](third-party.md) | what each installer contains, licences, GPL source, notices and SBOM, the AeroSandbox modification |
| [sizes.md](sizes.md) | measured installer and update sizes |
| [testing.md](testing.md) | the lifecycle test (macOS, Windows VM, workflow), what was and was not tested |
| [notes/](notes/) | release notes, one file per version (`notes/<version>.md`, required by the workflow) |

## Public repository, no release yet (status 2026-12-13)

The repository `bradwasf/aeroforge` became public on 2026-12-13. Nothing in the app changes: the
URLs compiled into it (`github.com/bradwasf/aeroforge/releases/...`) are now reachable without
credentials, and the app still never sends any (`privacy.md`). Consequences until the first
release is published:

- **The update check finds no manifest.** No release exists yet, so
  `releases/latest/download/latest.json` answers 404. The check fails silently (the Updates window
  shows the error; nothing else happens), exactly like being offline.
- Testers install by hand from a draft or published release, check `SHA256SUMS`, and install over
  the previous version. Data is migrated with backups on first start like any update.
- Nothing has been published. The release workflow creates unsigned drafts only, and it has not
  been run.

Before the first release:
1. commit the production public key (`key-management.md`) and cut the first release with it —
   only apps built with that key can verify later updates;
2. development checks keep running locally (`scripts/check.sh`); GitHub-hosted runners are used for
   the Windows tests (x64 and arm64). The updater private key stays offline and off GitHub;
3. the maintainer decides on code signing (`code-signing.md`); SignPath Foundation for Windows needs
   a public repository and signs in CI, so it needs the maintainer's explicit authorisation.
