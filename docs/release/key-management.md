# Updater signing key (minisign / Tauri)

Every update artifact is signed with one Ed25519 key (minisign format, `tauri signer`). The app
embeds the matching **public** key and refuses any update not signed by it
(`docs/design/desktop-updater.md` §3.4). Whoever holds the private key can ship code to every
installed copy, so the key is handled only by the maintainer, offline.

Nobody else generates, sees or stores the production key: not an agent, not CI, not GitHub in any
form (no repository, environment or organisation secret), not this repository.
It is used only on the maintainer's machine by `scripts/release/sign_release.py` (`process.md`).
Test keys are generated at test time, marked `AEROFORGE THROWAWAY TEST KEY` (the public key file
the Tauri CLI writes is overwritten with the marked one, so no unmarked copy exists), and refused
by release builds.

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

## 3. Using the key (local signing only)

The key never goes to GitHub. Why: when this was decided the repository was private on GitHub
Free, where environments with required reviewers are not available, and anyone or anything holding
a token with the `repo` and `workflow` scopes (an agent, a leaked CLI login) can push a workflow
change or a tag that runs with the repository's secrets. A secret "read only by one job" is
therefore not an approval boundary here. Keeping the key offline also means no build step, npm
install script or compromised action can ever run next to it.

To sign a release, put the key file where `sign_release.py` can read it for the session (an
encrypted volume or the offline medium), run the script (`process.md`), and remove it again. The
script takes the key as a file path and the password from a prompt; it never reads them from the
environment and never prints or logs them. Do not run it through a plain `uv run` in the checkout
(that builds the project, including third-party build scripts, while the password is in reach);
use `uv run --no-project --with cryptography`.

Hygiene: sign on a machine you trust with an up-to-date OS; prefer a separate user account for
releases; review every change since the previous release (in particular `.github/`, `desktop/`
and `scripts/release*`) before tagging and signing (you are vouching for the bytes the pipeline
built; `sign_release.py --compare` against a second build helps); keep write access to the
repository to the maintainer.

## 4. Rotation (planned)

The app trusts exactly one public key, compiled in. To change keys without stranding users:

1. Generate the new key pair (§1, §2). Keep the old one.
2. **Transitional release R_t**: commit the *new* public key in `desktop/updater/pubkey.txt`, but
   sign R_t with the *old* private key (`sign_release.py --key <old key>`). Installed apps verify
   R_t with the old key they embed, and R_t itself now embeds the new key.
3. Wait until most users run R_t (download counts, `process.md`). Say in R_t's notes that a key
   change is in progress.
4. Sign R_t+1 and later with the new private key.
5. Users who skipped R_t cannot verify R_t+1: their app reports a signature failure and offers the
   manual download. For a while, keep R_t available and mention it in the notes.

## 5. Compromise (unplanned)

If the private key (or both the key and its password) may be exposed:
1. Revoke any token that could write releases; delete any draft you did not create.
2. Check every published release with `verify_release.py` and against your own records; delete
   assets you did not produce.
3. Generate a new key. The only automatic path to users is still a release signed with the
   compromised key that embeds the new one (§4), and an attacker can sign too. So also publish an
   advisory on the repository and the website asking users to reinstall manually from a verified
   download, and verify the new installers' SHA-256 sums out of band.
4. Record the incident in `SECURITY.md`.
