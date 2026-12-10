# Updater signing key (minisign / Tauri)

Every update artifact is signed with one Ed25519 key (minisign format, `tauri signer`). The app
embeds the matching **public** key and refuses any update not signed by it
(`docs/design/desktop-updater.md` §3.4). Whoever holds the private key can ship code to every
installed copy, so the key is handled only by the maintainer, offline.

Nobody else generates, sees or stores the production key: not an agent, not CI except the `sign`
job's secret, not this repository. Test keys are generated at test time, marked
`AEROFORGE THROWAWAY TEST KEY`, and refused by release builds.

## 1. Generate (once, offline)

On a machine you trust, with the network disabled, in a directory that is **not** synced to a
cloud service, in a checkout of this repository (for the project-local Tauri CLI):

```
cd desktop && npm ci
npx tauri signer generate -w /path/offline/aeroforge-updater.key
```

Choose a strong password when asked (store it in your password manager). This writes
`aeroforge-updater.key` (encrypted private key) and `aeroforge-updater.key.pub`.

Commit the public key:

```
cp /path/offline/aeroforge-updater.key.pub desktop/updater/pubkey.txt
cargo build --manifest-path desktop/src-tauri/Cargo.toml --release   # build.rs validates it
git add desktop/updater/pubkey.txt && git commit -m "updater: production public key"
```

`build.rs` refuses a missing, empty, placeholder, malformed, test-marked or documentation key, so a
mistake here fails the build rather than shipping.

## 2. Back up

Two encrypted copies on two offline media (for example two USB drives kept in different places):

```
age -p -o aeroforge-updater.key.age /path/offline/aeroforge-updater.key      # passphrase
# or
gpg --symmetric --cipher-algo AES256 -o aeroforge-updater.key.gpg /path/offline/aeroforge-updater.key
```

Keep the backup passphrase separate from the key password. Test a restore once
(`age -d aeroforge-updater.key.age > /tmp/check && cmp /tmp/check /path/offline/aeroforge-updater.key`,
then delete `/tmp/check`). Losing the key means installed apps can no longer be updated
automatically: users must install the next version by hand.

## 3. Repository secrets (restricted CI)

```
gh secret set TAURI_SIGNING_PRIVATE_KEY --repo bradwasf/aeroforge < /path/offline/aeroforge-updater.key
gh secret set TAURI_SIGNING_PRIVATE_KEY_PASSWORD --repo bradwasf/aeroforge     # paste when prompted
```

(Reading from a file or prompt keeps the key out of shell history.) Then remove the key from the
online machine.

Only the `sign` job references these secrets. It runs only for a pushed version tag, after every
build and lifecycle job passed, installs npm packages with `--ignore-scripts`, and verifies its own
output. Remaining exposure, and how to keep it small:
- Anyone with write access can push a tag, or change the workflow on a branch and tag that commit:
  the workflow at the tagged commit is what runs. Keep write access to the maintainer; review every
  change to `.github/workflows/` before tagging.
- Where the plan allows (public repository or Enterprise), move both secrets into an environment
  `release` with required reviewers and reference it from the `sign` job (`process.md`), and protect
  `v*` tags with a ruleset.
- Rotate the key password if a collaborator with access leaves.

## 4. Rotation (planned)

The app trusts exactly one public key, compiled in. To change keys without stranding users:

1. Generate the new key pair (§1, §2). Keep the old one.
2. **Transitional release R_t**: commit the *new* public key in `desktop/updater/pubkey.txt`, but
   sign R_t with the *old* private key (the secrets still hold the old key). Installed apps verify
   R_t with the old key they embed, and R_t itself now embeds the new key.
3. Wait until most users run R_t (download counts, `process.md`). Say in R_t's notes that a key
   change is in progress.
4. Replace the secrets with the new private key. R_t+1 and later are signed with the new key.
5. Users who skipped R_t cannot verify R_t+1: their app reports a signature failure and offers the
   manual download. For a while, keep R_t available and mention it in the notes.

## 5. Compromise (unplanned)

If the private key (or both the key and its password) may be exposed:
1. Delete the repository secrets immediately; revoke any token that could write releases.
2. Check every published release with `verify_release.py` and against your own records; delete
   assets you did not produce.
3. Generate a new key. The only automatic path to users is still a release signed with the
   compromised key that embeds the new one (§4), and an attacker can sign too. So also publish an
   advisory on the repository and the website asking users to reinstall manually from a verified
   download, and verify the new installers' SHA-256 sums out of band.
4. Record the incident in `SECURITY.md`.
