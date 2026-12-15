# Local release pipeline

Releases are built, checked, signed and uploaded locally: `scripts/release.sh`.
Development builds and tests run locally via `scripts/check.sh` rather than cloud CI. Releases go to
GitHub Releases on `bradwasf/aeroforge`.

**`scripts/release.sh` is the only release path.** The former GitHub Actions release workflow
(`.github/workflows/release.yml`) was removed; no release is built, signed or uploaded in the
cloud. Background, keys and approval: [release/README.md](release/README.md),
[release/key-management.md](release/key-management.md), [release/code-signing.md](release/code-signing.md).

## What the script does

```
scripts/release.sh [--tag vX.Y.Z] [--gate-log FILE] [--targets LIST] [--import DIR]...
                   [--components-bundle FILE] [--sign | --no-sign]
                   [--publish (--lifecycle-report FILE | --skip-lifecycle REASON)]
                   [--plan] [--test-key [--no-gate]] [--dist DIR] [--force] [--keep-work]
```

| Step | What happens | Stops the run when |
|---|---|---|
| 1. Preflight | `uv sync` (all extras and groups, from the lock); clean working tree; the tag exists **locally** and points at `HEAD`; the tag equals `v` + `VERSION` and VERSION = `Cargo.toml` = `pyproject.toml` (PEP 440 spelling) = `tauri.conf.json` (read directly by `scripts/release/release_tools.py versions`), plus `scripts/version.py check` (every other location, lock files included); `docs/release/notes/<version>.md`; `desktop/updater/pubkey.txt`; issue #60's bundling check; a components bundle when the component manager is in the tree; `THIRD_PARTY_NOTICES.md` up to date (`generate_notices.py --check`); key paths exist if given; each `--import` directory's build metadata (`release_tools.py import-dir`: version, the tag's commit, clean tree, components bundle), also with `--plan`; each `--lifecycle-report FILE` (`release_tools.py lifecycle-report`: a complete, passing `lifecycle_test.py` run on this commit from a clean tree, checked again before the upload); `cargo-cyclonedx` 0.5.2 or later for the source SBOMs (`generate_sbom.sh --check-tool`; a TEST build only warns); with `--publish`, the tag on `origin` at `HEAD` (`release_tools.py remote-tag`, checked again before the upload) | anything fails (all failures are listed first); `--publish` without `--lifecycle-report` or `--skip-lifecycle REASON` stops at once |
| 2. Source SBOMs | `scripts/generate_sbom.sh` into `dist/<tag>/meta/sbom-source` (Python runtime and environment, each Rust crate; CycloneDX 1.5), right after the preflight and before the gate and the builds, so a failure costs minutes, not hours. A release requires `cargo-cyclonedx` 0.5.2 or later (preflight: `generate_sbom.sh --check-tool`; install with `cargo install --locked --root .tools --version 0.5.10 cargo-cyclonedx`); a TEST build without it warns. The source SBOMs are local build records: they stay in `dist/<tag>/meta`, are **not uploaded** by `--publish` and are **not in `SHA256SUMS`**, which covers exactly the uploaded assets (the per-installer SBOMs `sbom-<target>.cdx.json` are assets, so they are uploaded and summed) | a release's SBOM step fails (log `dist/<tag>/logs/sbom-source.log`, its last lines printed) |
| 3. Licence report | `scripts/license_audit.py --output dist/<tag>/meta/python-licenses.json` | the audit fails |
| 4. Gate | the full `scripts/check.sh`, run through `scripts/release/gate.sh` (log in `dist/<tag>/logs/gate.log`), or `--gate-log FILE`. `gate.sh` clears `PYTEST_ADDOPTS`, `PYTEST_PLUGINS` and `PYTEST_DISABLE_PLUGIN_AUTOLOAD`, which change what pytest runs, and its log says so (`# pytest-env: cleared`) | the gate fails, or the log is not a passing full gate of this exact commit |
| 5. Builds | each target from a fresh `git archive` of the tag, with `scripts/release/build_target.sh` | a build fails (its log is named) |
| 6. Artifacts | per-target outputs collected into `dist/<tag>/assets`; `make_release.py --unsigned` writes `latest.unsigned.json`, the notes copy and `SHA256SUMS`; `release_tools.py verify-sums` re-checks that `SHA256SUMS` covers the directory exactly | two targets produce the same file name, or the sums do not verify |
| 7. Signing | only with keys the maintainer supplies now (below); otherwise a loud **UNSIGNED ARTIFACTS** banner | a given key does not work or the result does not verify |
| 8. Report | `dist/<tag>/meta/REPORT.txt`: commit, gate, lifecycle test (passed, or skipped with the reason), bundling check, targets built and not built, signing state, every asset with size and SHA-256 | — |
| 9. `--publish` | a **draft** release, after you type the tag to confirm (below) | anything is not as expected |

Output (`dist/` is git-ignored):

```
dist/<tag>/assets/    exactly what --publish uploads
dist/<tag>/meta/      REPORT.txt, licence report, RUNTIME/SOLVERS per target, artifacts-*.json, source SBOMs
dist/<tag>/logs/      gate.log, build-<target>.log, license-audit.log
dist/<tag>/targets/   per-target outputs before collection
```

Each target's assets: the installers, the unsigned update artifact, `sbom-<target>.cdx.json`
(CycloneDX 1.5, from `installer_notices.py`), `THIRD_PARTY_NOTICES-<target>.md`,
`os-floor-<target>.json` (measured OS platform-floor check) and `aeroforge-<version>-third-party-source-<target>.tar`.
That tar holds the corresponding source of the third-party GPL/LGPL/MPL object code the installer
carries. Each archive is downloaded and SHA-256-verified by
`scripts/release/third_party_source.py` from the `source-offer.json` the notices step writes,
so the release offers the source from the same place as the installers (issue #94;
docs/release/third-party.md "Corresponding source"). Keep it for at least three years after the
installers are last offered. `--dl-cache DIR` may pre-seed the archives in
`DIR/third-party-source/`. Release-wide: `latest.unsigned.json` (or `latest.json` +
`*.sig` when signed), `RELEASE_NOTES_<version>.md`, `SHA256SUMS`, and `SHA256SUMS.minisig` when signed.

### Online setup ZIPs

For each native installer, `build_target.sh` runs `desktop/scripts/online_setup.py` to
build a standalone Rust executable. Each `*-online.zip` must fit in 1/50 of its full
installer's bytes, including notices. The build log reports both downloads and their sum.
The release checksums cover these ZIPs. Only the normal update artifacts enter the updater
manifest. The macOS app-only build has no DMG and therefore no starter.

If you sign or staple an installer after building, regenerate its ZIP on the target host
with `python desktop/scripts/online_setup.py --out DIR --target TRIPLE` before generating
release checksums. Use the target's asset directory with its `artifacts-<target>.json` and
the original build tree with `desktop/notices-out`. Any change to the installer invalidates
the embedded digest. Test-key builds require a loopback HTTPS server on
`AEROFORGE_TEST_SETUP_PORT` with the test CA in `AEROFORGE_TEST_EXTRA_CA`. They cannot
download production installers. See [online setup](modules/desktop.md#online-setup).

### Targets

| Target | Where | Default |
|---|---|---|
| `macos-arm64` (`aarch64-apple-darwin`; app, dmg) | natively, on an Apple-silicon Mac | built |
| `linux-arm64` (`aarch64-unknown-linux-gnu`; deb, rpm) | in the existing local image `aeroforge-desktop-linux-test:22.04` (desktop/docker/Dockerfile: Ubuntu 22.04, the Linux baseline) through `scripts/release/linux_docker.sh` | built when the image is present; full test-key build and install smoke test pass (2026-12-12, deb from 7353b40); the merged tree (3175853) was rebuilt cleanly, deb + rpm, without repeating the install smoke test |
| `linux-x64` (`x86_64-unknown-linux-gnu`) | the same, in a local **amd64** image (`AEROFORGE_RELEASE_LINUX_X64_IMAGE`, default `aeroforge-desktop-linux-test:22.04-amd64`) | built only if that image exists; **blocked** until the x86_64 wheels have their own licence inventory (below) |

**Linux: deb and rpm only.** `build_target.sh` refuses an AppImage for Linux: Tauri's linuxdeploy
step rewrites the bundled runtime's libraries and fails on them (details and evidence:
`docs/release/third-party.md`, "Linux AppImage"). Each `.deb`/`.rpm` is also its own update artifact
(`linux-<arch>-deb`/`-rpm`). tauri-plugin-updater 2.14.1 installs it with `dpkg -i` / `rpm -U`
through pkexec or sudo, so a Linux update asks for administrator rights.

**linux-x64 (measured 2026-12-12).** Docker Desktop runs `--platform linux/amd64` containers
through Rosetta (`/proc/cpuinfo`: VirtualApple); a shell loop ran 2.3 times slower than natively,
so the build itself is practical. What blocks it is the licence gate: the x86_64 wheels are other
builds (the uv.lock wheels, hashes verified) and need their own inventory before
`build_runtime.py` accepts them. casadi `manylinux2014_x86_64` adds Bonmin, Cbc, Cgl, Clp,
CoinUtils, Osi (EPL), HiGHS (with METIS, rcm, zstr), SLEQP and trlib, MadNLP, LaceModelica (ANTLR 4,
TinyXML-2), ONNX Runtime adaptor with protobuf/abseil, a grafted `libquadmath` (LGPL-2.1) and other
`libgfortran`/`libgomp` builds; scipy has two `libgfortran` and two `libquadmath` builds; numpy,
Pillow and pyarrow ship other grafted libraries. Each needs `wheels` pins, exclusions or
`[[copyleft]]` entries as for aarch64, a fixture like `tests/data/linux-aarch64-runtime-copyleft.json`,
and an amd64 image built from `desktop/docker/Dockerfile`.
| `macos-x64` (`x86_64-apple-darwin`) | an Intel Mac (the runtime and the Fortran solvers are built for the host's architecture) | not built here |
| `windows-x64` (`x86_64-pc-windows-msvc`; NSIS, online and offline installers) | the Windows VM, then `--import` (below) | not built here |

**Linux solver step (issue #80, fixed 2026-12-12):** `desktop/scripts/build_solvers.py --strict`
used to fail on Ubuntu 22.04 aarch64. It always passed `-static-libquadmath`, which GCC 11 on
aarch64 rejects because it has no libquadmath. It also looked for the licence texts only next
to the compiler (the Homebrew layout). Now:

- `-static-libquadmath` is passed only where the compiler has `libquadmath.a`
  (`gfortran -print-file-name`).
- `SOLVERS.json` records, for each binary, what happens to libgfortran, libgcc and libquadmath.
  This comes from the binary's measured dependencies (`readelf -d` NEEDED and `ldd` on Linux,
  `otool -L` on macOS). A GCC runtime library linked dynamically fails `--strict`.
- On Debian and Ubuntu the GPL-2 and LGPL-2.1 texts come from `/usr/share/common-licenses`. The
  GCC Runtime Library Exception 3.1 is taken word for word from its section in the copyright file
  of the package that installed `libgfortran.a`. In the arm64 image that is
  `/usr/share/doc/libgfortran-11-dev/copyright`, a link to `gcc-11-base`'s.
- Every licence text is checked to be the licence its file name says.

The opt-in test `tests/test_build_solvers_platform.py::test_strict_build_in_the_linux_image`
(`AEROFORGE_VERIFY_DOCKER=1`) runs `build_solvers.py --strict --require` in one
`--rm --network none` container of `aeroforge-desktop-linux-test:22.04`.

Docker rules: the image is used as it is, never pulled (`--pull never`) and never rebuilt by the
script. Each Linux build starts one new container, `aeroforge-release-<target>-<pid>`, with `--rm`,
and removes only that container on interrupt; no other container is touched. The build inside it
needs the network (npm, crates, wheels, the Python runtime), like any fresh checkout. To make an
amd64 image yourself (it runs emulated on Apple silicon, slowly; needs the network):
`docker build --platform linux/amd64 -t aeroforge-desktop-linux-test:22.04-amd64 -f desktop/docker/Dockerfile desktop/docker`.

Solver tarballs: if `.tools/dl` exists in the checkout it is copied into each build as a cache;
the build scripts check every tarball's SHA-256 again before using it.

### Issue #60: installer bundling policy

When `scripts/license_audit.py` defines `bundle_blockers()` and `desktop/scripts/installer_notices.py`
calls it (merged in #66), every target build fails on a package the licence policy does not clear
for redistribution. `release.sh` checks that this code is present and **refuses a release without
it**; a `--test-key` build continues with a warning. With #66 merged the check is present, but
`build_runtime.py` still bundles every extra (`EXCLUDED_EXTRAS` is empty), so the notices step of
every target build refuses the runtime (cadquery-ocp and vtk: accepted-with-conditions; casadi:
needs-review). No release can be built until the maintainer decides which extras the installer
carries (issue #60, part 2). The pipeline was exercised past that point only in a throwaway clone
that excluded the `cad` and `aero` extras (below).

### Components bundle

Once the component manager (T23) is in the tree, a release needs the maintainer-signed bundle:
`--components-bundle FILE` (`aeroforge components export-bundle`, docs/design/component-manager.md
§9). Without it the run stops in preflight. Test builds may omit it.

## Signing (keys supplied at run time only)

The script never generates, stores, prints or logs key material. Keys are files you control
(an encrypted volume or offline medium, [release/key-management.md](release/key-management.md));
the script passes only their **paths** to the signing tools, which ask for the password on the
terminal. Supply the paths in environment variables, or pass `--sign` to be asked for them after
the builds:

| Variable | Used for |
|---|---|
| `AEROFORGE_RELEASE_UPDATER_KEY` | the Tauri updater key: `scripts/release/sign_release.py --from-dir … --no-upload` signs each update artifact (`<file>.sig`), writes `latest.json` and a new `SHA256SUMS`, and verifies them against the public key |
| `AEROFORGE_RELEASE_UPDATER_PUBKEY` | optional; default `desktop/updater/pubkey.txt` |
| `AEROFORGE_RELEASE_MINISIGN_KEY` | a minisign secret key: signs the final `SHA256SUMS` into `SHA256SUMS.minisig` with `minisign` (or `rsign` from rsign2), then the signature is verified (`release_tools.py verify-minisig`) |
| `AEROFORGE_RELEASE_MINISIGN_PUBKEY` | optional; default: the key path with its extension replaced by `.pub` |

`SHA256SUMS` changes when the update artifacts are signed, so it is signed only together with
them: the minisign key alone is refused. Without keys the artifacts are unsigned, the run prints
an **UNSIGNED ARTIFACTS** banner and the report says so; you can still sign the update artifacts
later on the draft with `sign_release.py --tag vX.Y.Z` (release/process.md).

Install a signer once: `brew install minisign` (or `cargo install rsign2 --locked`; with rsign2,
generate Ed25519 keys with `rsign generate -E`). Create the checksum key offline like the updater
key: `minisign -G -p aeroforge-sums.pub -s /path/offline/aeroforge-sums.key`. Publish the **public**
key where users can find it independently of a release (README, SECURITY.md, the website); a public
key shipped only next to the signature it checks proves nothing. Users verify with
`minisign -Vm SHA256SUMS -p aeroforge-sums.pub` and then `shasum -a 256 -c SHA256SUMS`.

The updater signing step needs the project-local Tauri CLI: `(cd desktop && npm ci --ignore-scripts)`.

### Platform signing and notarisation (maintainer steps, not automated)

Not done by the script, and nothing is bought: the installers are unsigned (macOS: ad-hoc
signature), which the release policy allows; the release notes carry the Gatekeeper and SmartScreen
instructions. When the maintainer has certificates:

- **macOS** (Apple Developer Program, Developer ID Application certificate in your keychain, an
  App Store Connect API key): run `scripts/release/macos_sign.py --app <AeroForge.app> --identity
  "Developer ID Application: …"`, first with `--dry-run`. It signs every Mach-O file of the bundle
  inside-out with `--timestamp`: all `.so`/`.dylib` files, then every executable with
  `--options runtime` (the interpreter copies `bin/python`, `python3` and `python3.13` also with
  `desktop/macos/runtime.entitlements`, which turns library validation off so installed components
  and replaced LGPL libraries still load), then the app. Never sign with `--deep`, which would
  re-sign the interpreter without its entitlements (release/code-signing.md, "Signing order").
  Build the dmg and the `.app.tar.gz` update artifact from the signed `.app`, then `xcrun
  notarytool submit <dmg> --key <AuthKey.p8> --key-id … --issuer … --wait` and `xcrun stapler
  staple`, then run the minisign step, so the update signature covers the platform-signed bytes.
- **Windows**: sign the NSIS installers with `signtool sign /fd sha256 /tr <timestamp URL> /td sha256 …`
  (Azure Artifact Signing or an OV certificate) on the machine that holds the certificate, before
  the minisign step.

Details and costs: [release/code-signing.md](release/code-signing.md). After platform signing,
re-run `make_release.py --unsigned` on the assets (new hashes), then sign.

## Windows build (on the Windows VM)

Not automated, and **not yet run**: no Windows release build has been made yet.
The script never starts a VM. The maintainer starts the Windows 11 VM (UTM) when a Windows build is
due.

1. In the VM, install once: Git for Windows (Git Bash), Visual Studio 2022 Build Tools with
   "Desktop development with C++" (MSVC v143 and the Windows SDK; on an ARM64 VM also the
   "MSVC v143 - VS 2022 C++ x64/x86 build tools"), rustup (then `rustup target add
   x86_64-pc-windows-msvc`; the pinned toolchain comes from `rust-toolchain.toml`), Node 24, uv.
2. In Git Bash, clone the repository and check out the tag: `git checkout vX.Y.Z`.
3. Build:
   ```
   bash scripts/release/build_target.sh --target x86_64-pc-windows-msvc \
       --out /c/aeroforge-win/assets --meta /c/aeroforge-win/meta [--components-bundle FILE]
   ```
   It writes the online and offline NSIS installers, `artifacts-x86_64-pc-windows-msvc.json`,
   the notices, SBOM and OS-floor report, and `meta/build-x86_64-pc-windows-msvc.txt`.
4. **ARM64 VM caveat:** `build_runtime.py` installs the Python runtime for the
   host's architecture. On an ARM64 VM check that the runtime is x86_64 before you copy anything:
   run the runtime's interpreter (`desktop/runtime/python.exe` in the python-build-standalone
   Windows layout) with `-c "import platform; print(platform.machine())"`: it must print `AMD64`.
   If it prints `ARM64`, the installer would not match its target: build on an x86_64 Windows
   machine instead.
5. Copy `C:\aeroforge-win` to the Mac (shared folder or `scp`) and include it in the release:
   `scripts/release.sh --import /path/to/aeroforge-win …`. The import refuses a directory built for
   another version, a test build (in a release) or a target also built locally. In a release it
   also refuses a build whose recorded commit is not the tag's, whose checkout was not clean
   (`git status --porcelain` non-empty when the build started) or that had no components bundle.
   These values are recorded by `build_target.sh` itself, so they catch a stale or dirty VM build,
   not a deliberately forged one.
6. Shut the VM down.

## Cutting a release

1. `uv run python scripts/version.py set X.Y.Z`; write `docs/release/notes/X.Y.Z.md`; commit;
   merge to `main` (release/process.md "Cutting a release").
2. On the merge commit, in a clean checkout: `git tag -s vX.Y.Z -m "AeroForge X.Y.Z"` (local only
   for now).
3. Optional: run the gate first and keep its log, `scripts/release/gate.sh /tmp/gate-vX.Y.Z.log`;
   then pass `--gate-log /tmp/gate-vX.Y.Z.log`.
4. Check the plan: `scripts/release.sh --plan [--gate-log …]`.
5. Build: `scripts/release.sh [--gate-log …] [--import /path/to/aeroforge-win]`, with the signing
   variables set if you sign now. Read `dist/vX.Y.Z/meta/REPORT.txt`.
6. On macOS (and on the Windows VM), in a clean checkout at the tag, run the update lifecycle test
   and keep its report: `uv run --locked python desktop/scripts/lifecycle_test.py --report
   /tmp/lifecycle-vX.Y.Z.json` (release/testing.md). `--publish` needs it (below).
7. Publish a draft (maintainer only, below), then follow release/process.md "Approval": download the
   draft into a new directory, `verify_release.py` (with `--sums-pubkey aeroforge-sums.pub` when
   `SHA256SUMS.minisig` is there), smoke-install, publish by hand.

## Publishing (`--publish`, maintainer only)

By default nothing leaves the machine. `--publish` is opt-in and creates only a **draft**:

1. Push the tag yourself: `git push origin vX.Y.Z`. The script never creates or pushes a tag.
2. `scripts/release.sh --publish --lifecycle-report lifecycle.json [--gate-log …] [...]` builds as
   usual, then:
   - refuses a `--test-key` build, a missing terminal, a logged-out `gh`, a tag that is not on
     `origin` at this commit, a lifecycle report that no longer verifies, and a tag that already
     has a release;
   - shows the tag, commit, title, notes, signing state and every file with its size and SHA-256;
   - asks you to **type the tag**; anything else stops without uploading;
   - runs `gh release create vX.Y.Z --draft --verify-tag [--prerelease] --title … --notes-file … dist/vX.Y.Z/assets/*`.
3. The draft is visible only to people with write access. The script never publishes it
   (`gh release edit --draft=false` is yours to run after the checks in release/process.md).

### The lifecycle gate

The removed CI workflow created the draft only after its lifecycle job had passed. `--publish`
keeps that rule locally. It needs one of these:
- `--lifecycle-report FILE`: the JSON report of
  `uv run --locked python desktop/scripts/lifecycle_test.py --report FILE` (release/testing.md),
  run in one go (stages build, prepare and run; no `--only`) in a clean checkout at the release
  commit, with no failed case. The report records the commit and whether the tree was clean. A
  split run (build machine plus VM guest) does not qualify, because the guest has no checkout.
  Give `--lifecycle-report` once per platform you ran (macOS, and Windows on the VM).
- `--skip-lifecycle "REASON"`, which states why the test was not run. The reason is added to the
  draft's release notes, under "Release checks", and to `REPORT.txt`. The committed notes file is
  not changed.

### Known gaps against the removed CI workflow

- **No x86_64 macOS build.** `macos-x64` is listed as not built (the plan's `skip` line). An Intel
  Mac, or an x86_64 Rust toolchain with Homebrew GCC under Rosetta, would be needed; no script
  does this yet. A release without it has no `darwin-x86_64` entry in `latest.json`, and Intel
  Macs get no installer or update.
- **cargo-deny is not pinned.** The gate runs whatever `cargo deny` is on `PATH` (0.22.2 on the
  maintainer's machine, 2026-12-14). The repository has no tools manifest to pin it in:
  `rust-toolchain.toml` pins only Rust itself. Install a fixed version with
  `cargo install --locked cargo-deny@<version>`, and note it in the release report when it
  changes. The advisory database it fetches is current at gate time either way.
- **Shared caches, not a clean runner.** The local builds start from a fresh `git archive` of the
  tag. They reuse the machine's caches, though: Cargo's registry, uv's and npm's caches, the Docker
  image and `.tools/dl`. A CI runner started empty each time. What comes out of the caches is still
  checked against the lock files (`Cargo.lock` checksums, `uv.lock` hashes, `package-lock.json`
  integrity, the SHA-256 pins of `.tools/dl`). But a tool installed on the machine and not pinned
  anywhere (cargo-deny, cargo-cyclonedx, gh, Docker itself) can differ between releases, and the
  bundles are not yet shown to be bit-reproducible (`sign_release.py --compare` reports
  differences).

## Publishing the component index (maintainer only)

Component releases and the signed index are published separately from the app, with
`scripts/components/upload_release.py DIR` after `make_index.py` and `check_release.py`
(docs/design/component-manager.md §10.1). Without `--execute` it only prints the `gh` commands.
With `--execute` it uploads one asset at a time, the rolling `components-index` last, and in it
`index.json.minisig` before `index.json`. It stops at the first failure.

Re-running it is safe. Assets already on GitHub with the same SHA-256 are skipped. An asset of
an immutable release (a component release or `components-index-v<N>`) that is there with other
content is never replaced, and the run stops: investigate before you go on.

**Recovery when the run stops between the signature and the index.** The rolling release then
serves the new `index.json.minisig` with the old `index.json`. Clients refuse that pair (after
one retry) and keep the index they already have, so nothing breaks, but nobody gets the new
index. Re-run the same command, or `upload_release.py DIR --execute --index-only` to upload only
the rolling release's assets, until it completes. Do not upload the old signature back: the
new pair is the fix.

## Test builds and the dry run

`--test-key` makes a TEST build in `dist/<tag>-test`: a throwaway updater key generated for the
build and deleted after it (`--features throwaway-test-key`), no components bundle needed, the
#60 check may be absent (warning), and `--no-gate` allowed. The assets carry
`TEST-BUILD-NOT-FOR-RELEASE.txt`; `--publish` refuses such a build.

Dry run on a throwaway tag, without touching your repository's tags (tags are shared by all
worktrees of a repository, so make the tag in a separate clone):

```
git clone -q . /tmp/af-dry && cd /tmp/af-dry && git remote remove origin
git tag -a v$(cat VERSION) -m "throwaway test tag"
(cd desktop && npm ci --ignore-scripts)          # only for the updater signing step
scripts/release.sh --test-key --no-gate          # optional: AEROFORGE_RELEASE_* with throwaway keys
```

## Helpers

| File | Role |
|---|---|
| `scripts/release.sh` | the pipeline |
| `scripts/release/build_target.sh` | one target's build steps; runs natively, inside Docker and on the Windows VM |
| `scripts/release/linux_docker.sh` | one Linux target in the existing local image |
| `scripts/release/gate.sh` | the full gate with a commit-stamped log (`--gate-log`) |
| `scripts/release/release_tools.py` | version consistency, gate-log, bundling-check, checksum and minisign checks (tests: `tests/test_release_local.py`) |
| `scripts/release/sign_release.py` | updater signing (unchanged; `--from-dir` is what the pipeline uses) |
| `desktop/scripts/make_release.py`, `verify_release.py`, `package_updates.py`, `installer_notices.py`, `os_floor.py` | building blocks the pipeline and `build_target.sh` call |

## Before the first public release (owner steps)

The code and documents are ready for these; each one publishes something or creates key
material, so each is the maintainer's own step, never an agent's:

1. **Updater key.** Generate the production updater key offline and commit its public key as
   `desktop/updater/pubkey.txt` (release/key-management.md); release builds refuse to build
   without it.
2. **Checksum key.** Generate the `SHA256SUMS` minisign key offline (above) and publish its public
   key in the README and SECURITY.md, independently of any release.
3. **Component trust root.** Generate the components key offline and commit the public keyset as
   `python/aeroforge/components/trust/keyset.json` (docs/design/component-manager.md §4.3).
   Without it a release build cannot install any component from the official source.
4. **Publish the `cad` component and the signed index** (issue #94 item 2): rebuild and commit
   the fragments, then `make_index.py`, sign, `check_release.py` and upload as
   docs/design/component-manager.md §10 describes, the `cad` payload together with its
   corresponding-source artifact. Then check, from a release build, that
   `aeroforge components install cad` and a STEP export work.
5. **Platform signing**, if certificates exist: sign the app with
   `scripts/release/macos_sign.py` (every Mach-O inside-out, the interpreter copies with
   `desktop/macos/runtime.entitlements`; above) and re-check step 4 on the signed draft.
