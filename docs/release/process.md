# Release process (maintainer)

The workflow is `.github/workflows/release.yml`. It runs **only** when the maintainer pushes a
version tag, or starts it by hand (`workflow_dispatch`: verify, build and lifecycle tests only; it
never signs or creates a release). Actions minutes may be billed for this private repository; no
run happens unless the maintainer starts one.

## Prerequisites (once)

- The production updater public key is committed as `desktop/updater/pubkey.txt` and the private
  key is stored as repository secrets (`key-management.md`). Without the file, `build.rs` fails
  every release build, by design.
- Optional platform signing secrets (`code-signing.md`). Without them the workflow builds unsigned
  installers.

## Cutting a release

1. Choose the version: `X.Y.Z` (stable) or `X.Y.Z-beta.N` / `X.Y.Z-rc.N` (beta channel).
2. `uv run python scripts/version.py set X.Y.Z` — rewrites every version field (VERSION is the
   single source of truth); `uv run python scripts/version.py check` must pass.
3. Write `docs/release/notes/X.Y.Z.md` (the workflow fails without it). Say what changed, any data
   migration it performs, and known issues.
4. Run the gate: `bash scripts/check.sh`. Optionally run the lifecycle test locally
   (`testing.md`).
5. Commit, merge to `main`, then tag the merge commit and push the tag:
   `git tag -s vX.Y.Z -m "AeroForge X.Y.Z" && git push origin vX.Y.Z`.

## What the workflow does

| Job | Runs on | Secrets it can read | Output |
|---|---|---|---|
| `verify` | ubuntu-22.04 | none | version = tag, public key present, no-telemetry check, the full `scripts/check.sh` |
| `build` × 5 targets | macos-15, macos-15-intel, ubuntu-22.04, ubuntu-22.04-arm, windows-2022 | optional platform code-signing secrets only | installers, **unsigned** update artifacts, notices + SBOM per target |
| `lifecycle` | macos-15, windows-2022 | none (throwaway keys generated in the job) | lifecycle report (L0–L11) |
| `sign` (tags only) | ubuntu-22.04 | `TAURI_SIGNING_PRIVATE_KEY`, `TAURI_SIGNING_PRIVATE_KEY_PASSWORD` | `.sig` files, `latest.json`, `SHA256SUMS`, then independent verification (`verify_release.py`) |
| `release` (tags only) | ubuntu-22.04 | `GITHUB_TOKEN` with `contents: write` | a **draft** release |

`permissions: {}` at the top, `contents: read` per job, `contents: write` only for `release`. Every
action is pinned to a full commit SHA. No caches. Build jobs never see the minisign key: a
compromised build dependency cannot sign anything.

## Approval: checking and publishing the draft

CI never publishes. The draft is visible only to people with write access, and the stable manifest
(`releases/latest/download/latest.json`) does not change until a human publishes.

Why a draft and not an environment with required reviewers: GitHub documents that "If you are on a
GitHub Free, GitHub Pro, or GitHub Team plan, required reviewers are only available for public
repositories", and that "Users with GitHub Free plans can only configure environments for public
repositories" (docs.github.com, "Deployments and environments" and "Managing environments for
deployment", read 2026-12-10). This repository is private on the Free plan, so the draft is the
approval gate. Where the plan allows it (public repository, or GitHub Enterprise), add
`environment: release` with required reviewers to the `sign` and `release` jobs and move the
minisign secrets into that environment.

Checklist before publishing:
1. Workflow: every job green, including both `lifecycle` jobs (download their reports).
2. Download all assets of the draft into an empty directory:
   `gh release download vX.Y.Z --dir /tmp/vX.Y.Z` (works on drafts for users with write access).
3. Verify: `uv run python desktop/scripts/verify_release.py --dir /tmp/vX.Y.Z --version X.Y.Z`
   — checks every minisign signature against the committed public key, the manifest URLs and
   signatures, and `SHA256SUMS`.
4. Smoke-install on at least one platform: install over the previous version, check that projects
   open, then look at `licenses/THIRD_PARTY_NOTICES.md` inside the app.
5. Publish: in the web UI, or `gh release edit vX.Y.Z --draft=false`. For a stable release this is
   the moment installed apps can see it (once the repository is public).

If anything is wrong: delete the draft (`gh release delete vX.Y.Z`), delete the tag
(`git push origin :refs/tags/vX.Y.Z`), fix, and tag again. Never re-sign or replace assets of a
published release; publish a new version instead.

## Beta channel

Beta releases are GitHub *prereleases*, which `releases/latest` ignores. Apps on the beta channel
read a second manifest from a fixed pointer release, `channel-beta`. After publishing a beta:

```
uv run python desktop/scripts/promote_beta.py vX.Y.Z-beta.N          # dry run: verifies, compares
uv run python desktop/scripts/promote_beta.py vX.Y.Z-beta.N --yes    # uploads latest.json
```

It refuses a draft or non-prerelease, re-verifies the assets, and refuses a version that is not
newer than the channel's current one. The first `--yes` creates `channel-beta` as a prerelease that
is never marked latest. Beta apps also read the stable manifest and take whichever is newer.

## Download counts (the only usage information)

The app reports nothing (`privacy.md`). GitHub counts asset downloads; to read them:

```
gh api repos/bradwasf/aeroforge/releases --paginate \
  --jq '.[] | {tag: .tag_name, assets: [.assets[] | {name, download_count}]}'
```

Counts include manifest fetches (`latest.json`) by update checks and are approximate (proxies,
retries). They are aggregate per file and carry no user information.
