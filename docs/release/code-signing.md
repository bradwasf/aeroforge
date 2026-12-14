# Platform code signing

Separate from the updater signature (minisign, `key-management.md`), which protects *updates*.
Platform signing tells the *operating system* who published the installer.

**Status: not set up.** Nothing has been bought, and no GitHub workflow holds a secret of any
kind (all signing runs offline on the maintainer's machine): the local pipeline builds unsigned installers (macOS: ad-hoc signature). Releases are
distributed through GitHub Releases on `bradwasf/aeroforge` and may be published unsigned;
the [unsigned path](#unsigned-builds-what-users-do) below is what users follow then. Certificates
may be bought later (Apple Developer Program: US$99 per year; Windows: Azure Artifact Signing or an
OV certificate), so platform signing is **optional and conditional on the credentials being
present**: when they exist, platform signing and notarisation run **on the maintainer's machine**,
like the updater signature, unless the maintainer explicitly authorises another arrangement; when
they do not, the release goes out unsigned. The updater signature (minisign) is required either
way. A public repository with SignPath Foundation signing (below) is an option only after the
maintainer authorises a public release.

Order on the maintainer's machine once certificates exist: download the unsigned draft
(`sign_release.py` does this and checks `SHA256SUMS`), platform-sign the installers and the update
artifacts' contents, *then* create the minisign signatures over the final bytes, so the update
signature covers the platform-signed files. `sign_release.py` does not do platform signing yet;
add that step to it when a certificate is bought, and test it on a draft before the first real
release.

## macOS

| | |
|---|---|
| Needs | Apple Developer Program membership (paid, yearly), a "Developer ID Application" certificate in the maintainer's login keychain, an App Store Connect API key for notarisation |
| On the maintainer's Mac | `scripts/release/macos_sign.py --app <AeroForge.app> --identity "Developer ID Application: …"` (first with `--dry-run`): every Mach-O file of the bundle inside-out ([below](#signing-order)), then the app; build the `.dmg` and the `.app.tar.gz` update artifact from the signed app, then `xcrun notarytool submit <dmg> … --wait` and `xcrun stapler staple`. Tauri's own signing (`APPLE_SIGNING_IDENTITY`, …) signs only the app and its main executable, not the runtime's files, so it is not enough on its own |

**Unsigned (now)**: Apple silicon refuses to run unsigned code, so the build is *ad-hoc* signed
(`APPLE_SIGNING_IDENTITY=-`). Gatekeeper blocks a downloaded ad-hoc app ("cannot be opened because
Apple cannot check it for malicious software"). On the supported macOS (26.0 or later, the stated minimum)
the Control-click → Open bypass no longer exists (removed in macOS 15): users try to open the app
once, then choose System Settings → Privacy & Security → "Open Anyway" and confirm. Updates
installed by the app are not quarantined.
No free alternative to the Developer Program exists for distribution outside the App Store.

**Hardened runtime and loaded libraries.** Notarisation requires the hardened runtime
(`--options runtime`), and the hardened runtime turns on *library validation*: a process then loads
only libraries signed by Apple or with its own Team ID. The bundled Python
(`Contents/Resources/runtime/bin/python3*`) loads libraries that are neither: the extension modules
of installed components (`cad`: OCP and VTK, verified and installed by the component manager, not
part of the signed app), and a library a user rebuilds and puts in place of an LGPL one (casadi),
which the LGPL requires to stay possible. The interpreter is therefore signed with
[`desktop/macos/runtime.entitlements`](../../desktop/macos/runtime.entitlements), which sets only
`com.apple.security.cs.disable-library-validation`
([Apple: Disable Library Validation Entitlement](https://developer.apple.com/documentation/bundleresources/entitlements/com.apple.security.cs.disable-library-validation)).
The shell itself keeps library validation. No `DYLD_*` entitlement is needed: the shell removes
`DYLD_*` and `LD_*` from the environment it starts Python with.

### Signing order

Notarisation rejects the app unless *every* Mach-O file in it carries a Developer ID signature with
a secure timestamp, and every executable the hardened runtime. The bundle holds far more than the
shell. The runtime under `Contents/Resources/runtime` has about a thousand `.so`/`.dylib` files
(extension modules and the libraries wheels bundle) and the executables wheels ship (casadi's
`casadi-cli` and `highs`). It also holds the interpreter as three separate files: Tauri copies
`bin/python, python3 and python3.13` without keeping the symlinks, and the shell starts
`bin/python3` (`bundled_python` in desktop/src-tauri/src/service.rs). `codesign` signs one file at
a time, so `scripts/release/macos_sign.py` signs inside-out, and checks before it starts that
every Mach-O file is in its plan exactly once:

1. every library and loadable bundle (`.so`, `.dylib`): `codesign --force --timestamp --sign
   "Developer ID Application: …" <file>`;
2. every executable except the shell's: `codesign --force --timestamp --sign … --options runtime
   <file>`; the three interpreter copies also get `--entitlements
   desktop/macos/runtime.entitlements`;
3. the app: `codesign --force --timestamp --sign … --options runtime AeroForge.app` (no
   entitlements), then `codesign --verify --strict`.

Do not use `--deep` to sign, and do not sign an interpreter copy without the entitlements. Either
one turns library validation back on for Python, and components and replaced libraries then fail
to load. The script finds Mach-O files by their header, not by name, so a new library in a wheel
is covered. Check on the signed draft that `aeroforge components install cad` followed by a STEP
export works before the first signed release.

**Residual risk.** With library validation off, the interpreter loads whatever libraries the
component store holds. That store is user-writable, and Python runs with the privacy permissions
(TCC) the user has granted the app. A process running as the user could put a library there and
have it run with those privacy permissions. The component manager checks a component against the
signed index's SHA-256 pins when it installs it, and `aeroforge components verify` re-hashes the
installed files on request, but loading a component does not re-check its files. A user who rebuilds an LGPL library (or changes one with `install_name_tool` or
`strip`, which invalidates its signature) must re-sign it ad hoc before Apple silicon will load
it: `codesign -s - --force <library>`.

## Windows

Options, cheapest first:
1. **SignPath Foundation** (free for qualifying open-source projects): code signing through
   SignPath's service with a certificate issued to the Foundation, after an application and a
   review of the project and its build. Requirements include an OSI licence (GPL-3.0 qualifies), a
   public repository and builds on a public CI (GitHub Actions). So this becomes possible only once
   the maintainer authorises making the repository public. It signs in CI by design, so it would
   need the maintainer's explicit approval of that exception to "signing happens on the maintainer's
   machine". Integration then: the build job submits the unsigned installer
   (`signpath/github-action-submit-signing-request`, pinned by SHA) and downloads the signed one,
   before `package_updates.py` collects it.
2. **Azure Artifact Signing** (formerly Trusted Signing; monthly fee): cloud signing with
   identity validation, called from the maintainer's machine (`signtool` with the Artifact Signing
   dlib, or Tauri's `bundle.windows.signCommand` in a local build).
3. **OV/EV certificate** from a CA (yearly fee; the key lives on a hardware token or a cloud HSM):
   `signtool sign /fd sha256 /tr <timestamp URL> /td sha256 …-setup.exe` on the maintainer's
   Windows machine.

**Unsigned (now)**: SmartScreen shows "Windows protected your PC" for a new, unsigned installer;
users choose "More info" → "Run anyway". The per-user installer needs no administrator rights.
SmartScreen reputation builds over time even for signed files.

## Unsigned builds: what users do

Until certificates exist, every release says this in its notes (`docs/release/notes/`):

| | |
|---|---|
| macOS (26.0 and later) | Open the app once (Gatekeeper refuses it), then System Settings → Privacy & Security → "Open Anyway", and confirm. The older Control-click (right-click) → Open bypass was removed in macOS 15, so it does not work on any supported macOS. Only the first launch needs this. |
| Windows | SmartScreen shows "Windows protected your PC": choose "More info" → "Run anyway". The per-user installer needs no administrator rights. |
| Linux | Nothing to bypass; check `SHA256SUMS` (and the minisign signatures with `verify_release.py`). |

Updates installed by the app are verified with the updater signature and are not quarantined, so
the bypass is needed once per manual install, not per update.

## Linux

No OS-level gate. Offered integrity paths:
- `SHA256SUMS` and the minisign signatures on every release (`verify_release.py`);
- detached GPG signatures the maintainer can add locally (`gpg --detach-sign --armor` on the
  `.deb` and `.rpm`) and upload to the draft;
- a package repository (apt/rpm) is out of scope until the project is public.

## Checklist when a certificate arrives

1. Keep it on the maintainer's machine (keychain, hardware token or cloud HSM); never add it to
   GitHub unless the maintainer has authorised that.
2. Extend `sign_release.py` with the platform step (before the minisign step) and run it on a
   test draft; check the results with `codesign -dv --verbose=4`, `spctl -a -vv`,
   `xcrun stapler validate`, `Get-AuthenticodeSignature`.
3. Note in the release notes that installers are now signed.
