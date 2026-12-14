# Licence compliance

AeroForge is fully open source: copyleft (GPL/LGPL) dependencies are permitted when their terms are met, while proprietary, non-commercial-only and research-only components are excluded for essential functionality. GPL-3.0-or-later is the project
licence: the Cargo manifests and `pyproject.toml` declare it, and `LICENSE` holds the GPL-3.0 text.

This document is guidance for contributors, not legal advice.

## 1. Moving parts

| Piece | File | Role |
|---|---|---|
| Policy (single source of truth) | `licenses/policy.toml` | allowed / review / denied SPDX ids, dual-licence elections, per-package overrides with evidence, Rust release targets |
| Rust gate | `deny.toml` `[licenses]` | `cargo deny check licenses`; the allow list mirrors the policy (unit-tested) |
| Python gate | `scripts/license_audit.py` | audits the installed `.venv` against the policy, report in `licenses/python-licenses.json` |
| Notices | `scripts/generate_notices.py` → `THIRD_PARTY_NOTICES.md` (committed) | Rust crates compiled into AeroForge with licence texts; Python runtime dependency list |
| SBOMs | `scripts/generate_sbom.sh` → `sbom/` (generated locally, not committed) | CycloneDX 1.5 JSON for Python (runtime, full env) and Rust (per crate) |
| Data / weights / docs | `licenses/data-and-models.md` | registry with evidence; not covered by the code tools |
| Gate | `scripts/check.sh` (local quality gate; development checks run locally rather than on hosted CI) | runs the audits and notices check; SBOMs via `scripts/generate_sbom.sh`ports` |

## 2. Policy in short

- **Allowed** in every scope: permissive (MIT, MIT-0, Apache-2.0, BSD-2/3-Clause, ISC, Zlib,
  BSL-1.0, Unicode-3.0, Unlicense, CC0-1.0, PSF-2.0, …), weak copyleft compatible with GPLv3
  (MPL-2.0, LGPL-2.0-or-later, LGPL-2.1-*, LGPL-3.0-*), strong copyleft compatible with GPLv3
  (GPL-2.0-or-later, GPL-3.0-*). Exceptions: LLVM-exception, GCC-exception-3.1,
  Classpath-exception-2.0, OCCT-exception-1.0 (conditional on a notice of OCCT use).
- **Review** (needs an `[[override]]` with `accepted = true` before it may ship): AGPL-3.0-*
  (network clause would reach a hosted AeroForge server), EPL-2.0 (GPL-compatible only with a
  designated Secondary License), CC-BY-4.0 / CC-BY-SA-4.0, OFL-1.1, HPND, public-domain
  statements, Python-2.0, and the permissive-with-notice codec/font licences FTL, IJG,
  libtiff and libpng-2.0. **FTL is GPLv3-compatible** (FSF; FreeType's LICENSE.TXT); it is
  incompatible only with GPLv2.
- **Accepted with conditions**: an override with `status = "accepted-with-conditions"` records
  a package reviewed *together with the third-party code bundled in its wheel*: `bundled`
  (SPDX expression evaluated with the same elections), `conditions` (obligations that bind when
  AeroForge itself distributes the package) and `pinned = true` with exact `versions`. The audit
  passes it, prints the conditions and writes them to the report; any other installed version
  is an unacknowledged needs-review that fails the gate until re-reviewed. See §9.
- **Denied**:
  - *absolute* — proprietary, non-commercial (CC-BY-NC-*, PolyForm-Noncommercial), research-only,
    no-derivatives, source-available (SSPL, BUSL, Elastic), JSON licence. Excluded for essential
    functionality in every scope, including development tooling.
  - *linking-only* — GPL-2.0-only, GPL-1.0-only, LGPL-2.0-only, EPL-1.0, MPL-1.1, CDDL-1.0,
    BSD-4-Clause. Incompatible with GPLv3 when combined into one work. Allowed only as a
    **separate program** (a solver executable driven through files or pipes — "mere
    aggregation"): add an override with `aggregate = true`; such components are flagged in every
    report.
- **Scopes (Python).** `runtime` (base dependencies) and `extra:<name>` (optional dependencies)
  are *distributed*: users install them with AeroForge. `group:<name>` (dev, oracle, notebooks)
  is never distributed, so linking-only and review-list licences pass there; absolute denials
  and unknown licences still fail.
- **Dual licences.** For `A OR B` the first option in `[elections].preference` whose licences
  are all allowed is elected (fewest obligations first, e.g. MIT over Apache-2.0). The elected
  expression is recorded per package in the audit report and in `THIRD_PARTY_NOTICES.md`.

## 3. How detection works (Python)

`scripts/license_audit.py` never guesses:

1. `License-Expression` (PEP 639) is authoritative when present.
2. Otherwise the `License` field (SPDX, or an exact entry in an alias table such as
   "BSD 3-Clause License"), the licence classifiers and the bundled licence files must agree.
   A classifier such as "BSD License" or "GPLv3" names a *family*; it is narrowed only by a
   fingerprint of a single-licence file in `*.dist-info` (files that bundle several licences
   are too long to match).
3. Conflicts, unmatched text and unresolved families → **needs-review**. Resolve them with an
   `[[override]]` in `policy.toml` that cites what was read (`evidence`), pinned to the exact
   versions checked. If the metadata later states something different, the override stops
   applying and the package is flagged again.

Exit codes: `0` clean; `1` violations or unacknowledged needs-review; `2` environment error.
An override with `status = "needs-review"` is an *acknowledged* open question: it is printed
but does not fail the normal run. `--strict` fails on acknowledged items in distributed scopes
and must be used for releases.

Rust: crates declare SPDX in `Cargo.toml`; cargo-deny evaluates them (`private.ignore = true`
skips AeroForge's own `publish = false` crates). A crate with a review-list or missing licence
needs an `[[licenses.exceptions]]` / `[[licenses.clarify]]` entry in `deny.toml` **and** a
matching `[[override]]` (ecosystem `"rust"`) with evidence in `policy.toml`.

## 4. Notices and SBOMs — what is committed and why

- `THIRD_PARTY_NOTICES.md` is **committed** and `scripts/check.sh` fails if it is stale
  (`generate_notices.py --check`). Part A covers every crate statically linked into AeroForge
  binaries (normal + build dependencies for all release targets): declared and elected licence,
  copyright lines, NOTICE files verbatim (Apache-2.0 §4(d)) and the complete licence texts from
  the crate source. Part B lists the Python runtime dependencies and their licences.
- Python packages are **not** bundled in AeroForge wheels or sdists (pip/uv install them from
  PyPI with their own licence files), so their full texts are not in the committed file.
  Any distribution that bundles a Python environment (container image, frozen app, offline
  installer) must ship `sbom/THIRD_PARTY_NOTICES-python.md`, generated on the target platform
  with `generate_notices.py --python-full-texts …` — wheel contents (e.g. bundled OpenBLAS or
  GCC runtime libraries) differ by platform.
- SBOMs are **generated, not committed**: Rust bom-refs contain absolute paths, Python wheel
  contents are platform-specific, and a committed copy could not match every machine.
  `SOURCE_DATE_EPOCH` is set to the HEAD commit time. Releases attach the SBOMs from the
  release build.

## 5. Obligations when distributing under GPL-3.0-or-later

These apply once the project adopts the licence and AeroForge publishes wheels, binaries or
images.

1. **Licence and notices.** Ship the GPL-3.0 text (`LICENSE`), keep every copyright notice,
   and include `THIRD_PARTY_NOTICES.md` in the sdist and every wheel (maturin
   `include`/PEP 639 `license-files` — to be wired when the licence is chosen). Bundled
   distributions add the Python full-text bundle.
2. **Corresponding Source (GPLv3 §6).** Object code (wheels with the compiled `_core`
   extension, binaries, images) must be accompanied by, or offer from the same place, the
   complete corresponding source: the tagged repository state, `Cargo.lock`, `uv.lock` and the
   build scripts needed to reproduce it. Publishing the sdist next to the wheels on PyPI and a
   tagged source archive on the release page satisfies "equivalent access from the same
   place". For container images, also provide source (or a written offer) for GPL/LGPL
   components inside the image.
3. **Modification notices (GPLv3 §5(a)).** Modified files must carry prominent notices that
   they were changed and the relevant date. Keep the git history, and when vendoring
   third-party files keep their headers and add a "Modified by AeroForge, <date>: <what>" line
   (Apache-2.0 §4(b) requires the same for Apache files).
4. **No further restrictions (§10).** Do not add terms (e.g. field-of-use or "civilian use
   only" licence conditions) to the licence itself; scope restrictions belong in project
   governance, not in the licence.
5. **Third-party copyleft.** LGPL/MPL components keep their own licences. AeroForge's own
   source does not cover them: object code of a third-party GPL/LGPL/MPL component needs *its*
   corresponding source too. Under GPL-3.0 §6, which LGPL-3.0 incorporates, that means the source
   accompanies the object code, or equivalent access is offered "through the same place" (§6(d)).
   LGPL-2.1 §4 and MPL-2.0 §3.2(a) say the same. Statically linked LGPL Rust crates must still
   be listed with their licence texts (Part A does this).
   For the desktop installers (issue #94, item 1), the installer notices generate the
   "Corresponding source and written offer" from `[[copyleft]]` in `licenses/policy.toml`. Each
   entry names the package, version and upstream archives with their SHA-256, and the release
   attaches those archives as `aeroforge-<version>-third-party-source-<target>.tar`. The notices
   add a written offer for three years and say how each LGPL library can be replaced. Elections
   are recorded in the same table, for example FreeType under FTL in matplotlib and Pillow, as for
   the cad component. The build fails if copyleft object code is uncovered. The obligation table,
   the cited licence sections and the check: [docs/release/third-party.md](release/third-party.md)
   ("Corresponding source").
6. **Network use.** GPLv3 has no network clause; serving AeroForge over HTTP does not trigger
   source obligations. An AGPL dependency would — this is why AGPL is on the review list.
7. **Project-local CFD programs (SU2, Construct2D; T22-05).** Built from pinned source by
   `scripts/build_su2.sh` / `scripts/build_construct2d.sh` (docs/modules/airfoil-cfd-builds.md)
   and run as separate programs. Any distributed binary must travel with its
   `.tools/dist/*-source.tar` (upstream archives, patches, recipe) and the licence texts in its
   `share/licenses/`. Components excluded from those builds on licence grounds — SU2's bundled
   ParMETIS (non-commercial/evaluation-only terms) and TecIO (Tecplot licence agreement), Open
   MPI's TreeMatch (CeCILL-B) — must stay excluded; see `licenses/policy.toml`. AeroForge's own
   SU2 patches (`patches/su2/`) modify LGPL-2.1-or-later code and are distributed in the source
   tar under that licence.

## 6. Adding a dependency

1. Check the licence on the upstream repository and package metadata before adding it.
   Essential functionality must not depend on proprietary, non-commercial or research-only
   components.
2. Add it (`uv add …` / `cargo add …`), then run locally:
   ```sh
   uv sync --all-extras --all-groups
   cargo deny check licenses
   uv run python scripts/license_audit.py
   uv run python scripts/generate_notices.py      # commit THIRD_PARTY_NOTICES.md
   ```
3. If the audit reports **needs-review**, read the package's licence files and add an
   `[[override]]` to `licenses/policy.toml` with `expression`, pinned `versions` and `evidence`
   (what you read, where). Mark `status = "needs-review"` if the question stays open.
4. GPL-2.0-only or another linking-only licence: only as a separate program, with
   `aggregate = true` and a note in the PR describing the process boundary.
5. If the dependency ships data, trained weights, fonts or 3-D assets, add a row to
   `licenses/data-and-models.md`.
5a. External solver executables built from source (AVL 3.52, XFOIL 6.99 via
   `scripts/build_avl.sh` / `scripts/build_xfoil.sh`): record an `[[override]]` with
   `ecosystem = "external"`, `aggregate = true`, the licence read from the source headers and
   the tarball hash. They run as separate processes driven through files and stdin; nothing is
   linked into AeroForge and the binaries (in the git-ignored `.tools/`) are not
   redistributed. Local patches (`patches/`) carry the licence of the code they modify.
6. Record the dependency and its licence in `DEPENDENCIES.md`.

Version bumps fail the audit until someone re-reads the licence files and adds the new version
to `versions` — deliberate, because the evidence was checked for specific versions. This holds
for every override whose package metadata alone does not resolve the licence, and for every
override with `pinned = true` even when it does (bundled binaries can change between builds
without any change to the metadata).

## 7. Release checklist

- `uv run python scripts/license_audit.py --strict` passes (no open review items in
  distributed scopes) and `cargo deny check licenses` passes.
- `THIRD_PARTY_NOTICES.md` is current; the wheel/sdist contain it and the project LICENSE.
- SBOMs from the release build are attached to the release.
- Bundled distributions include the Python full-text notices for their platform.
- A bundled distribution that contains an `accepted-with-conditions` package (today: the `cad`
  extra) meets every condition in §9 first.
- `licenses/data-and-models.md` has no **needs-review** row for an asset the release ships.

## 8. Local tool setup

- `cargo-deny`: required by the local gate (`scripts/check.sh`); use your existing install.
- `cargo-cyclonedx` (0.5.2 or later; 0.5.10 is the version checked): `cargo install --locked --root .tools --version 0.5.10 cargo-cyclonedx` (git-ignored
  `.tools/`; `generate_sbom.sh` finds it there). 
- `cyclonedx-py`: dev dependency (`cyclonedx-bom`), available after `uv sync`.

## 9. The optional `cad` extra (cadquery-ocp, vtk)

Status: **accepted with conditions** (`licenses/policy.toml`), following the independent
licence review of 2026-12-10. The reviewer inspected cadquery-ocp 8.0.1.1.0 and vtk 9.6.2 (macOS arm64 wheels): 78 libraries bundled in
`OCP/.dylibs` and VTK's third-party libraries in `vtkmodules/.dylibs`, none with licence or
notice files in the wheel. It identified each library's licence from upstream sources and
conda-forge recipes, and measured which libraries are loaded into the AeroForge process by
`write_step`: all 78 OCP libraries and 57 vtk libraries (OCP links vtk). matplotlib, a vtk
dependency, is installed but not loaded. With the elections below, no component is
GPL-incompatible or non-free.

**1. How it is distributed (project decision 2026-12-11, issue #60).**
- **The base installer.** It does not contain cadquery-ocp or vtk:
  `desktop/scripts/build_runtime.py` lists `cad` in `EXCLUDED_EXTRAS`, and the licence gate
  refuses a runtime that still holds a package of an excluded extra.
- **The component.** AeroForge redistributes the two wheels only as the on-demand T23 component
  `cad` (`packaging/components/cad.json`; docs/release/sizes.md §4). The user installs it with
  `aeroforge components install cad`, from the signed index, with every artifact verified
  against its SHA-256.
- **Developers.** They may still install the extra from PyPI (`uv sync --extra cad`).

Under the T23 rule "Never sacrifice engineering functionality or solver fidelity to reduce
installer size", STEP export and STEP/IGES import stay available, one consented download away.
Without the component, a typed error offers that download, and nothing downloads on its own.

**2. How the component meets the obligations.** These are the override `conditions`.
`build_wheelset.py` accepts the wheels only because `cad.json` states how each condition is met
(`build.licence_conditions_met`). The obligations hold for anything that contains the OCP or vtk
binaries.

- *Notices.* `packaging/components/cad/notices/`, shipped inside the wheel set as `NOTICES/` and
  installed next to `site-packages` (manifest `licence.notice_files`), contains:
  - `NOTICES.md`;
  - 149 verbatim licence and notice texts (`texts/`), with the SHA-256 and exact origin of each
    in `PROVENANCE.tsv`;
  - `inventory.json`, which maps each of the 449 native files of the macOS arm64 cp313 wheels to
    its project, version, licence and texts.

  That covers 52 OCCT libraries and 26 other libraries in `OCP/.dylibs`, and VTK with all its
  vendored libraries and its 41 per-module notices. It also covers code compiled in without a
  library of its own: RapidJSON and pybind11, OCCT's embedded third-party code, and VTK's
  header-only Eigen (MPL-2.0), utfcpp and nanorange (BSL-1.0), exprtk, fast_float,
  nlohmann_json, PEGTL and DIY2.
- *Licence elections*, recorded in `NOTICES.md`:

  | Component | Offered under | AeroForge elects |
  |---|---|---|
  | FreeImage 3.18.0 | GPL-2.0-or-later OR GPL-3.0-or-later OR FreeImage Public Licence | **GPL-3.0-or-later** (the FIPL is MPL-1.1-based and GPL-incompatible) |
  | LibRaw 0.22.2 | LGPL-2.1-only OR CDDL-1.0 | **LGPL-2.1-only** (CDDL is GPL-incompatible) |
  | gl2ps 1.4.2 (VTK) | LGPL-2.0-or-later OR GL2PS Licence | **LGPL-2.0-or-later** |
  | FreeType 2.12.1 (OCP) and 2.13.3 (vtkfreetype) | FTL OR GPL-2.0-or-later | **FTL**, with the FreeType credit. The source is published too, so the GPL option's obligations are met as well. The tooling's mechanical election records GPL-2.0-or-later |

  The FIPL, CDDL and GL2PS options are never relied on.
- *Corresponding source.* The component's `role: source` artifact is published next to the
  payload in the same signed index and fetched with `aeroforge components source cad`. It holds
  these archives, each downloaded over HTTPS and SHA-256-checked at build time:
  - the OCCT 8.0.1 tag archive;
  - the CadQuery ocp-build-system scripts, which hold the build patch applied to OCCT
    (`patches/occt-8.0.1/switch-vtk-freetype-cmake-order.patch`);
  - FreeImage 3.18.0, LibRaw 0.22.2 (with its CMake files) and FreeType 2.12.1;
  - the conda-forge packages whose binaries the wheel bundles, whose `info/recipe/` holds the
    build scripts and patches;
  - VTK 9.6.2, the source of gl2ps, vtkfreetype and the Eigen headers.

  The libraries are shared libraries loaded through `@loader_path`, so they can be replaced.
- *OCCT usage notice.* `NOTICES.md` opens with it: "This software makes use of, and is based
  on, facilities provided by the Open CASCADE Technology software". The desktop about box should
  show it once the desktop UI offers the component (follow-up).
- *Patent notices.* libwebp `PATENTS`, the LERC `NOTICE` and the theora/On2 statement.

Known limits of the review are listed in `NOTICES.md`:
- the jxrlib header excerpt, the KISS FFT text from Kitware's fork, and the stand-in GPLv2 and
  0BSD texts;
- the unconfirmed pybind11 and RapidJSON patch levels;
- Kitware's wheel build configuration, which was not examined;
- FreeType 2.12.1's likely exposure to CVE-2025-27363, which is a security follow-up.

Only macOS arm64 cp313 was inventoried. A component for any other wheel needs its own
inventory first.

**3. Pinned review (version and wheel).** The `cadquery-ocp` and `vtk` overrides are `pinned`
to 8.0.1.1.0 and 9.6.2, and to the reviewed wheels (`wheels`: tag and sha256 from `uv.lock`).
The bundled native libraries differ per platform, so a review of one wheel says nothing about
another. If `uv.lock` resolves another version, or the installed wheel's `WHEEL` tag is not
listed, `scripts/license_audit.py` (and so `scripts/check.sh`) reports an unacknowledged
needs-review and fails until those wheels are inspected the same way and the override is
updated. The extra's range (`cadquery-ocp>=7.9.3.1,<9`) is wider than the review on purpose:
the lock decides what is installed, and the audit catches the change.

What the wheel pin checks:

- *When the policy is loaded*: `versions` is a TOML list of exact version strings (a string,
  wildcard or other type is a policy error; there is no substring matching); a pinned package
  has exactly one override (a second one, for any version, with or without `wheels`, is a
  policy error, not a merge); and each `wheels` entry `{tag, sha256}` is a wheel of the pinned
  version in `uv.lock` whose file name carries that tag. A policy error fails the audit, and
  no override of that package is applied, so every installed version of it is an
  unacknowledged needs-review: no path drops its conditions.
- *Against the installed package*: one of its `WHEEL` `Tag:` lines is listed in `wheels`; and,
  since every listed wheel also carries a `record` digest (sha256 of the reviewed wheel's own
  `RECORD` rows, sorted, with installer-written entries removed; computed from the wheel by
  `license_audit.py --wheel-record WHEEL`), the installed `RECORD` must have the same digest,
  every file it lists must exist with the recorded size and sha256, and the package's own
  top-level directories may hold no file that `RECORD` does not list. The walk follows
  symbolic links to directories (each real directory once, so a link cycle ends) and reports
  every symlinked directory (a top-level package directory that is itself a link included)
  as well as the unlisted files behind it. A directory the walk cannot list (for example
  mode 0300: traversable, not listable, so a loader can still open a file in it by path) is
  reported as a problem, never skipped. Under `__pycache__` only
  bytecode of a listed, verified source is accepted: a `<module>.<cache tag>[.opt-N].pyc`
  whose source is listed in `RECORD` with matching content, with this interpreter's magic
  number, and whose code object equals that source compiled now (file names are not
  compared); any other file there, which CPython could load in place of the reviewed source,
  is reported. A distribution installed more than once is a needs-review (only one copy is
  imported, depending on `sys.path`). Any mismatch is a needs-review that fails the audit. (An entry without `record` would be matched by tag only,
  and the report says so; `tests/test_license_audit.py` requires a `record` on every wheel in
  the real policy.) For a package with `bundle_exclude` paths (casadi, matplotlib) the digest is
  that of its `RECORD` without the rows under those paths, so the same pin holds for the reviewed
  wheel, an ordinary installation and the bundle, which removes those files with their rows
  (`license_audit.py --wheel-record WHEEL` prints it). Measured: cadquery-ocp 420 files in 0.22 s, vtk 583 files in 0.42 s.
- *Not checked*: the sha256 of the wheel file itself, which an installed environment no
  longer has (uv verifies it against `uv.lock` when it installs); the `record` digest binds the
  installed files to the reviewed wheel's content instead. Files outside the package's own
  directories (for example a library placed elsewhere on the loader path), and the build
  provenance of the reviewed wheel beyond its hash, are out of scope.

Platform coverage (2026-12-10). Wheels were
downloaded from the `uv.lock` URLs into an empty temporary directory and checked against the
lock's sha256. They were read as zip archives only (`WHEEL` tags, and the name, size and CRC-32
of each native file), never installed or executed.

| Wheel | cadquery-ocp 8.0.1.1.0 | vtk 9.6.2 |
|---|---|---|
| macOS arm64 cp313 (the reviewed wheel) | accepted | accepted |
| macOS arm64 cp312, cp314 | accepted: 78/79 native files byte-identical, only the OCP extension module differs | accepted: same third-party set; byte-identical except libvtknetcdf (same name) |
| macOS x86_64 cp312–cp314 | accepted: same library file names and versions as the reviewed wheel | accepted: same library set |
| manylinux x86_64 / aarch64 | **needs-review**: a different library set (adds libgomp, jasper, fontconfig, libuuid, bzip2, FreeImage 3.17.0, OpenEXR 2.2, fmt 6.2.1, LibRaw 0.19.2, older jpeg/png/tiff/webp; lacks libc++, zstd, libdeflate, Lerc, OpenJPH) | cp313 accepted: same library set, all under `vtkmodules/`, no grafted system libraries; other interpreters not inspected → needs-review |
| win_amd64 | **needs-review**: adds the MSVC runtime (msvcp140.dll, vcomp140.dll); library names carry no versions | **needs-review**: adds msvcp140.dll and openxr_loader.dll |

x64 inventory (2026-12-13; docs/release/third-party.md, "Windows x64 and Linux x86_64 wheels"):
the cp313 win_amd64 wheels of both packages and the cadquery-ocp manylinux_2_28 x86_64 wheel were
inventoried file by file (record digests in the policy evidence). They stay needs-review for
questions the policy does not answer: the bundled Microsoft Visual C++ runtime, vtk's
openxr_loader.dll (no licence text), and the JasPer, fontconfig and bzip2 licences of the
libraries grafted into the cadquery-ocp Linux wheel.

To accept a needs-review wheel, identify its bundled libraries and versions (and the licence of
each, as in obligation 2), record the result in the override's evidence, and add the wheel's
tag, sha256 (from `uv.lock`) and `record` digest (`license_audit.py --wheel-record WHEEL`) to
`wheels`.

**4. Known gaps** (from the licence review): the bundled libraries were identified from
upstream sources and recipes read at feedstock `main`, not from per-version licence files; the
loaded VTK third-party libraries were identified without per-file notices in the wheel. Close
these when obligation 2 is first exercised.

**5. Detector correction.** vtk's `licenses/LICENSE` is the three-clause VTK BSD text ("Neither
name of Ken Martin, … may be used to endorse or promote …"); the BSD-3-Clause fingerprint used
to require the words "neither the name" and misread it as BSD-2-Clause. It now keys on the
non-endorsement clause itself. Texts wrapped in C, C++, shell or Lisp comments (`/* … */`, leading
`*`, `//`, `#`, `;`, `--`) are normalised before fingerprinting. Over the 247 licence texts installed on 2026-12-10, only two detections changed, both
from unrecognised to correct: numpy `ma/LICENSE` to BSD-3-Clause, and pyzmq
`LICENSE.libsodium.txt` to ISC.

**6. Policy errors.** Malformed or bypassing overrides fail the audit. A blank `conditions` entry and a malformed `wheels` entry are rejected when the policy
loads. A second override for a pinned package (a `versions = ["*"]` wildcard, an unpinned
entry, or a duplicate version) is dropped so the pin still applies, and is reported as a
`policy-error` failure.

## 10. Policy exclusions and notices fields (`bundle_exclude`, `notices`, `package_notices`)

A Python `[[override]]` may say what a bundle must leave out and what it must add:

- `bundle_exclude = [{ path, reason }]`: paths relative to site-packages. A trailing `/` names a
  directory. These are kept out of **any** bundle or wheel set.
  - `build_runtime.py` removes them before the gate and records them in `RUNTIME.json` and the
    notices ("Modifications of third-party packages").
  - `build_wheelset.py` removes them from the wheel with the policy's reason.
  - `license_audit.bundle_blockers` and `licence_recheck.wheel_outcome` refuse a bundle or wheel
    that still holds one. A path added after a wheel set was built was not checked against it,
    so its fragment must be rebuilt.
- `notices = [...]`: repository files (`licenses/texts/...`) that the installer notices quote
  for the package, for texts its wheel lacks.
- `package_notices = [...]`: files inside the installed package that must travel with it and
  that the notices quote.

In use (issue #60):
- **casadi 3.8.2.** 107 exclusions keep out METIS 4.0.3, which is non-free ("may not be sold or
  redistributed without prior approval"), and everything that needs it or is EPL-incompatible:
  MUMPS, Ipopt, the COIN-OR libraries, Bonmin, fatrop, Uno, SLEQP, the GCC runtimes and their
  plugins. They also keep out blockSQP, which has no licence text. The LLVM libc++ and Eigen
  MPL-2.0 texts are `notices`. What remains is LGPL-3.0-or-later and permissive code. AeroForge
  calls no casadi solver plugin, so a user's `aerosandbox.Opti().solve()` reports the ipopt
  plugin as not found.
- **matplotlib 3.11.2.** `mpl-data/fonts/afm/` is excluded: 41 Adobe and 5 AMS metric files
  with no permission text. The core-14 AFM readme is a `package_notices` entry.

`tests/test_bundle_exclusions.py` checks that the paths exist in the reviewed wheels, that the
stripping and the gate behave correctly, and that AeroForge's AeroSandbox, NeuralFoil, report
and control paths work on stripped copies without loading an excluded library.
