# Platform code signing

Separate from the updater signature (minisign, `key-management.md`), which protects *updates*.
Platform signing tells the *operating system* who published the installer. Nothing has been bought;
the workflow builds unsigned installers and signs automatically once the secrets below exist (each
step runs only if its secret is set).

## macOS

| | |
|---|---|
| Needs | Apple Developer Program membership (paid, yearly), a "Developer ID Application" certificate, an App Store Connect API key for notarisation |
| Secrets | `APPLE_CERTIFICATE` (base64 `.p12`), `APPLE_CERTIFICATE_PASSWORD`, `APPLE_SIGNING_IDENTITY` (e.g. `Developer ID Application: Name (TEAMID)`); notarisation: `APPLE_API_ISSUER`, `APPLE_API_KEY` (key id), `APPLE_API_KEY_P8` (contents of the `.p8`; the workflow writes it to a temp file for Tauri's `APPLE_API_KEY_PATH`) |
| Tauri | imports the certificate into a temporary keychain, signs with the hardened runtime, notarises and staples |

**Unsigned (now)**: Apple silicon refuses to run unsigned code, so the build is *ad-hoc* signed
(`APPLE_SIGNING_IDENTITY=-`). Gatekeeper blocks a downloaded ad-hoc app ("cannot be opened because
Apple cannot check it for malicious software"). Users open it once with right-click → Open, or
System Settings → Privacy & Security → "Open Anyway" (macOS 15 removed the Control-click bypass for
some cases; the Settings button remains). Updates installed by the app are not quarantined.
No free alternative to the Developer Program exists for distribution outside the App Store.

## Windows

Options, cheapest first:
1. **SignPath Foundation** (free for qualifying open-source projects): code signing through
   SignPath's service with a certificate issued to the Foundation, after an application and a
   review of the project and its build. Requirements include an OSI licence (GPL-3.0 qualifies), a
   public repository and builds on a public CI (GitHub Actions). So this becomes possible only once
   the repository is public. Integration: the build job uploads the unsigned installer to SignPath
   (`signpath/github-action-submit-signing-request`, pin by SHA) and downloads the signed one; the
   NSIS `-setup.exe` must be signed before `package_updates.py` collects it.
2. **Microsoft Artifact Signing** (formerly Trusted Signing; monthly fee): cloud signing with
   identity validation; Tauri can call it through `bundle.windows.signCommand`.
3. **OV/EV certificate** from a CA (yearly fee; EV/OV keys now live on hardware tokens or a cloud
   HSM). With a `.pfx` usable in CI: set `WINDOWS_CERTIFICATE` (base64 `.pfx`) and
   `WINDOWS_CERTIFICATE_PASSWORD`; the workflow imports it into the runner's user store and passes
   the thumbprint to Tauri (`certificateThumbprint`, SHA-256, timestamped).

**Unsigned (now)**: SmartScreen shows "Windows protected your PC" for a new, unsigned installer;
users choose "More info" → "Run anyway". The per-user installer needs no administrator rights.
SmartScreen reputation builds over time even for signed files.

## Linux

No OS-level gate. Offered integrity paths:
- `SHA256SUMS` and the minisign signatures on every release (`verify_release.py`);
- AppImage: embedded GPG signature when `APPIMAGE_GPG_KEY` (base64 secret key),
  `APPIMAGE_GPG_KEY_ID` and `APPIMAGE_GPG_PASSPHRASE` are set (Tauri `SIGN=1`);
- `.deb`/`.rpm`: detached signatures can be added by the maintainer (`gpg --detach-sign --armor`);
  a package repository (apt/rpm) is out of scope until the project is public.

## Checklist when a certificate arrives

1. Add the secrets above (repository secrets; environment secrets where available).
2. Start the workflow by hand (`workflow_dispatch`, builds only) and check the build logs show the
   signing/notarisation steps; check the downloaded artifacts with `codesign -dv --verbose=4`,
   `spctl -a -vv`, `Get-AuthenticodeSignature`.
3. Note in the release notes that installers are now signed.
