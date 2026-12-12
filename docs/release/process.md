# Release process (maintainer)

> **Superseded for building:** releases are now built, checked and (optionally) signed on the
> owner's machine with `scripts/release.sh` ([../release.md](../release.md)), which replaces the
> workflow described below. The workflow file is kept until the owner decides whether to delete
> it. The signing, approval, beta-channel and download-count sections below still apply.

The workflow is `.github/workflows/release.yml`. It runs **only** when the maintainer pushes a
version tag, or starts it by hand (`workflow_dispatch`: verify, build and lifecycle tests only; it
never signs or creates a release). Actions minutes may be billed for this private repository; no
run happens unless the maintainer starts one.

## Prerequisites (once)

- The production updater public key is committed as `desktop/updater/pubkey.txt`. The private
  key stays **only on the maintainer's machine and offline backups**; it is never a GitHub secret
  (`key-management.md`, DECISIONS D-023). Without the public key file, `build.rs` fails every
  release build, by design.
- On the signing machine: `gh` logged in with write access, Node 24 and `npm ci --ignore-scripts`
  in `desktop/` (the project-local Tauri CLI that signs), and `uv` (or any Python 3.11+ with
  `cryptography`) for the verifier.
- Platform code signing (Apple, Windows) is not set up; the workflow has no secrets and builds
  unsigned installers (`code-signing.md`). It is optional: when the maintainer's machine has the
  credentials, sign there before the minisign step; otherwise publish unsigned and keep the
  "unsigned build" instructions in the release notes (D-050).
- Distribution is GitHub Releases on `bradwasf/aeroforge` (D-050): the release assets are what
  users download and what the updater reads. While the repository is private, anonymous downloads
  and the update check fail; it works unchanged once the owner makes the repository public.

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

| Job | Runs on | Secrets | Output |
|---|---|---|---|
| `verify` | ubuntu-22.04 | none | version = tag, public key present, no-telemetry check, the full `scripts/check.sh` |
| `build` × 5 targets | macos-26, macos-26-intel, ubuntu-22.04, ubuntu-22.04-arm, windows-2022 (D-045 minimums; each build measures its OS floor) | none | installers, **unsigned** update artifacts (macOS: ad-hoc signature), notices + SBOM per target; the bundled UI and runtime are made `go-w` before bundling |
| `lifecycle` | macos-26, windows-2022 | none (throwaway keys generated in the job) | lifecycle report (L0–L14) |
| `release` (tags only) | ubuntu-22.04 | none; `GITHUB_TOKEN` with `contents: write` | a **draft** release: unsigned artifacts, `latest.unsigned.json` (manifest template), `SHA256SUMS`, notes |

`permissions: {}` at the top, `contents: read` per job, `contents: write` only for `release`. Every
action is pinned to a full commit SHA. No caches. **No job reads any secret**: the minisign key is
never on GitHub, so neither a compromised build dependency nor anyone who can push a workflow
change or a tag can sign anything (D-023).

## Signing: on the maintainer's machine

After the workflow has created the draft (all jobs green; download the `lifecycle` reports):

```
cd desktop && npm ci --ignore-scripts && cd ..        # project-local Tauri CLI, no install scripts
uv run --no-project --with cryptography python scripts/release/sign_release.py \
    --tag vX.Y.Z --key /path/offline/aeroforge-updater.key [--compare ./my-build/dist]
```

`sign_release.py` downloads the draft into a new temporary directory, checks every file against
`SHA256SUMS` and the template (version, URLs, platform ↔ file, per-file SHA-256), optionally compares
it with your own build (`--compare`; differences are listed: the bundles are not yet shown to be
bit-reproducible, so judge them), asks for the key's password, signs each update artifact with the
Tauri CLI (`--app-version` binds the version), writes `latest.json` and a new `SHA256SUMS`, verifies
everything against `desktop/updater/pubkey.txt`, and only then asks before uploading the `.sig`
files, `latest.json` and `SHA256SUMS` to the draft (and removing the template). It refuses a release
that is not a draft and never publishes. Use `uv run --no-project`, not a plain `uv run` in the
checkout: that would build the project while the password is in reach. The key is read from the
file path you give; nothing reads it from the environment, prints or logs it.

## Approval: checking and publishing the draft

CI never publishes. The draft is visible only to people with write access, and the stable manifest
(`releases/latest/download/latest.json`) does not change until a human publishes.

Why a draft and not an environment with required reviewers: GitHub documents that "If you are on a
GitHub Free, GitHub Pro, or GitHub Team plan, required reviewers are only available for public
repositories", and that "Users with GitHub Free plans can only configure environments for public
repositories" (docs.github.com, "Deployments and environments" and "Managing environments for
deployment", read 2026-12-10). This repository is private on the Free plan, so the draft is the
approval gate, together with the maintainer's own signature: nothing an installed app accepts can
exist before the maintainer has signed it locally. An environment with required reviewers could be
added where the plan allows it; it would not replace offline signing, because a token with the
`workflow` scope can change the workflow that names the environment (verification report DV-2).

Checklist before publishing:
1. Workflow: every job green, including both `lifecycle` jobs (download their reports).
2. Signed with `sign_release.py` (above).
3. Download all assets of the draft again into a new empty directory:
   `gh release download vX.Y.Z --dir /tmp/vX.Y.Z` (works on drafts for users with write access).
4. Verify: `uv run --no-project --with cryptography python desktop/scripts/verify_release.py
   --dir /tmp/vX.Y.Z --version X.Y.Z` — checks every minisign signature against the committed
   public key and that its signed version *equals* X.Y.Z, the manifest URLs, signatures and
   platform ↔ file names, and `SHA256SUMS`; the template must be gone. When the draft holds
   `SHA256SUMS.minisig` (signed by `scripts/release.sh`), add `--sums-pubkey aeroforge-sums.pub`
   (the published checksum key, docs/release.md "Signing"): it verifies that signature of
   `SHA256SUMS` and that its trusted comment names this version. Without the option the tool does
   not check it and says so.
5. Smoke-install on at least one platform: install over the previous version, check that projects
   open, then look at `licenses/THIRD_PARTY_NOTICES.md` inside the app.
6. Publish: in the web UI, or `gh release edit vX.Y.Z --draft=false`. For a stable release this is
   the moment installed apps can see it (once the repository is public).

If anything is wrong: delete the draft (`gh release delete vX.Y.Z`), delete the tag
(`git push origin :refs/tags/vX.Y.Z`), fix, and tag again. Never re-sign or replace assets of a
published release; publish a new version instead. `sign_release.py` refuses a draft that already
holds signing output: delete those assets (or the draft) and sign again from a clean draft.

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
