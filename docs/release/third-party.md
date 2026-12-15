# Third-party components in the installers

Every installer is inventoried from its own built contents and checked against
`licenses/policy.toml` with the repository's licence tooling, by
`desktop/scripts/installer_notices.py` (a release build step; it fails the build on a problem).
The results ship **inside the app** as `licenses/` and are attached to each release:

- `THIRD_PARTY_NOTICES.md` — every component, its version, licence and check result, and the
  licence texts;
- `sbom.cdx.json` — CycloneDX 1.5 SBOM with package URLs;
- `LICENSE` — AeroForge's own licence (GPL-3.0-or-later);
- `source-offer.json` — the source archives the notices offer (not shipped in the app; the release
  turns it into `aeroforge-<version>-third-party-source-<target>.tar`, see below).

Measured for aarch64-apple-darwin (2026-12-10): 346 components — 288 Rust crates, 48 Python
distributions, 7 npm packages, CPython, the solvers — and no violation or unacknowledged review.

## Contents and licences

| Part | Components | Licences (examples) | Source of the inventory |
|---|---|---|---|
| desktop shell | Tauri, wry, tao, reqwest, rustls, … | MIT / Apache-2.0 / BSD / ISC / Zlib / MPL-2.0 / Unicode-3.0 | `cargo metadata` of `desktop/src-tauri` for the target, normal + build dependencies |
| Python runtime | CPython 3.13 (python-build-standalone) and the libraries built into it (OpenSSL, SQLite, libedit, …, as its licence file lists) | PSF-2.0 and the texts in that file | the interpreter's own `LICENSE.txt`, reproduced verbatim |
| Python packages | AeroForge (with its Rust extension) and the locked dependencies of every extra | mostly BSD, MIT, Apache-2.0; each judged against the policy | each installed `dist-info`, judged by `scripts/license_audit.py` |
| web IDE | React, three.js, uPlot, openapi-fetch | MIT | npm production closure + the bundle's emitted licence file |
| solvers | XFOIL 6.99, AVL 3.52 (M. Drela, H. Youngren) with the statically linked GCC runtime (libgfortran, libgcc, libquadmath where available, plus libgomp for macOS AVL) | GPL-2.0-or-later; plotlib LGPL-2.0-or-later; GCC runtime GPL-3.0 with the GCC Runtime Library Exception, libquadmath LGPL-2.1 | `runtime/tools/SOLVERS.json` |

AeroForge is GPL-3.0-or-later (no additional permissions), so GPL-2.0-*or-later* solvers and LGPL libraries combine
with it; permissive licences are compatible.

## Bundling gate (#60)

An installer redistributes every package in its runtime, so the bundle rule is stricter than the
repository audit (`license_audit.bundle_blockers`, applied by both `build_runtime.py`, which stops
before compiling the runtime, and `installer_notices.py`, which fails the release step). A bundle
may not contain a package whose verdict is:

- `violation`, or `needs-review` (acknowledged in the policy or not);
- `accepted-with-conditions` (the conditions bind when AeroForge redistributes the package, and no
  tool here can show they are met);
- `accepted`/`pass` but whose override has `bundling = "needs-review"` (accepted for pip
  installation only; matplotlib's bundled DejaVu fonts and Adobe AFM files remain needs-review
  for redistribution). Before #60 the notices step let this through;
- any verdict, if the package belongs only to an extra listed in `build_runtime.EXCLUDED_EXTRAS`.

Each failure names the package, its version, the extras that bring it in, and what clears it. A
misspelt `bundling` value is a policy load error, so it cannot clear a package by accident. Test
builds (lifecycle test, Docker checks) pass `--allow-licence-blockers` to `build_runtime.py`; the
blockers are then recorded in `RUNTIME.json` and `installer_notices.py` still refuses the runtime.
The release pipeline (`scripts/release.sh`, `scripts/release/build_target.sh`) never passes it.

`bundle_exclude` paths apply to every wheel of the override. A wheel built for another platform
names its files differently, so `platform_bundle_exclude` entries carry `wheel_tags` (a subset of
the override's pinned `wheels`) and apply only to an installed wheel with one of those tags; both
the gate and `build_runtime.py` read `Override.exclusions(wheel_tags)`. The recorded component
recipes never ship such a wheel (`tests/test_bundle_exclusions.py` E6). Current blockers and what clears each:
`docs/release/sizes.md` §3.

## Corresponding source (GPL, LGPL, MPL) — issue #94

The notices section **"Corresponding source and written offer"** is generated, never hand-written:
`desktop/scripts/installer_notices.py` builds it with `scripts/source_offer.py` from
`[[copyleft]]` in `licenses/policy.toml` and from the installer's own contents, and **fails the
build** when the installer carries copyleft object code that nothing covers (details below).

### Obligations in the base installer (macOS arm64, measured 2026-12-12)

| Component | In | Licence (as used) | Obligation (licence text) | Mechanism |
|---|---|---|---|---|
| CasADi 3.8.2 | casadi: `_casadi.so`, `libcasadi.3.7.dylib`, `libcasadi_*.dylib`, `libmatlab_ipc.dylib`, `casadi-cli` (the `*_adaptor` libraries are casadi/mockups, MIT) | LGPL-3.0-or-later | LGPL-3.0 incorporates GPL-3.0; conveying the Library's object code: GPL-3.0 §6 (corresponding source); §4(d) for combined works | **offer**: casadi sdist (uv.lock hash) + tag-commit archive with `binaries.yml` |
| qpOASES 3.2 | casadi: `libcasadi_conic_qpoases` | LGPL-2.1-or-later | LGPL-2.1 §4: accompany with the source, or equivalent access from the same place | **offer** (casadi sdist, `external_packages/qpOASES`) |
| CSparse 2.2.5 | casadi: `libcasadi_linsol_csparse*` | LGPL-2.1-or-later | LGPL-2.1 §4 | **offer** (casadi sdist, `external_packages/CSparse`) |
| Eigen 3.4.0 (templates) | casadi: ProxQP and PIQP plugins, `libpiqp*` | MPL-2.0 | MPL-2.0 §3.2(a): Source Code Form available, recipients told how | **offer** (`eigen-3.4.0.tar.gz`) |
| PIQP 0.6.3 sparse LDLt (modified SuiteSparse LDL) | casadi: `libpiqp`, `libpiqpc`, `libcasadi_conic_piqp` | LGPL-2.1-or-later | LGPL-2.1 §4 | **offer** (`piqp-0.6.3.tar.gz`; casadi's `cmake/patch_piqp.cmake` from the sdist) |
| GCC 13.4.0 runtime (Homebrew gcc@13) | scipy: `.dylibs/libquadmath.0`, `libgfortran.5`, `libgcc_s.1.1` | LGPL-2.1-or-later (libquadmath); GPL-3.0-or-later WITH GCC-exception-3.1 | LGPL-2.1 §4 for libquadmath; the Runtime Library Exception §1 frees the rest | **offer** (GCC tarball, Homebrew's two patches and formula) |
| certifi 2026.11.20, tqdm 4.70.1 | pure Python | MPL-2.0 (tqdm also MIT) | MPL-2.0 §3.1 (source form shipped) | **offer** (sdists, uv.lock hashes) |
| cssparser, cssparser-macros, dtoa-short, option-ext, selectors | the desktop executable (cssparser-macros is a proc-macro: run by the compiler, not linked; its row says so) | MPL-2.0 | MPL-2.0 §3.2(a) | **offer**, generated from `Cargo.lock` (crates.io `.crate`, SHA-256 = `checksum`) |
| FreeType 2.14.3 | matplotlib `ft2font` (static), Pillow `libfreetype.6.dylib` | FTL OR GPL-2.0-or-later | FTL §2: credit in the documentation; no source condition | **election: FTL**, with the FreeType credit and FTL.TXT, as in the cad component |
| libimagequant, FriBiDi, xz tools (Pillow); libgfortran (numpy) | not in these wheels | GPL/LGPL | none | **absent**, checked: their files must not exist, in RECORD or on disk, and the runtime's `PIL.features` must report libimagequant not compiled in |
| XFOIL, AVL | `runtime/tools/` | GPL-2.0-or-later, plotlib LGPL | GPL-2.0 §3(a) | source **in the installer** (`runtime/tools/source/`) |
| AeroForge | everything else | GPL-3.0-or-later | GPL-3.0 §6 | the tagged commit; covered by the written offer |

The macOS desktop build of AVL uses the operating system's Accelerate framework
and statically links GNU OpenMP (libgomp). The Linux desktop build uses the
upstream bundled BLAS and LAPACK. Both ship the batched-solve patch alongside
the upstream sources and the BSD-3-Clause notice in `tools/licenses/LAPACK-3.10.txt`.
The selected backend is in `SOLVERS.json`.

The solvers' statically linked GCC runtime is covered by the GCC Runtime Library Exception (the
solver code is compiled by GCC, an eligible compilation process), and libquadmath's LGPL-2.1 text
is included with its source in `runtime/tools/source/`. libquadmath is linked only where the
toolchain has it (macOS arm64 Homebrew GCC, x86_64 GCC). Ubuntu's aarch64 GCC has none, so the
linux-arm64 solvers do not contain it; `SOLVERS.json` (`gcc_runtime`) records this per binary
(issue #80).

Each `[[copyleft]]` entry records the evidence (licence files, `nm`/`otool` measurements, the
build provenance). scipy's GCC runtime carries no version string: scipy v1.18.1's `wheels.yml`
builds the macOS arm64 Accelerate wheel with the runner's Homebrew `gfortran-13`, and the three
dylibs have the same size and identical `__TEXT,__text` sections as the Homebrew gcc@13 13.4.0
arm64_sonoma bottle.

### Obligations in the base installer (Linux aarch64, measured 2026-12-12)

The Linux wheels are other builds of the same versions, so each gets its own inventory
(`[[copyleft]]` entries with Linux `wheel_tags`; `tests/data/linux-aarch64-runtime-copyleft.json`,
recorded from a runtime built in the Ubuntu 22.04 image by `scripts/release/copyleft_fixture.py`,
keeps it checked on any host, `tests/test_source_offer.py` S7). Measured on the wheels named in
`uv.lock` (hashes verified), with `readelf -d`, `nm -C`, `.comment` sections, build IDs and the
auditwheel SBOMs; a grafted library's `-<hash8>` suffix is the first 8 hex digits of the original
file's SHA-256, which identified each against its distribution package.

| Component | In | Licence (as used) | Mechanism |
|---|---|---|---|
| CasADi 3.8.2 | casadi `cp311-abi3-manylinux_2_28_aarch64`: `_casadi.so`, `casadi-cli`, `libcasadi.so.3.7`, `libcasadi_*.so*` | LGPL-3.0-or-later | **offer**, as on macOS (the wheel is built by `binaries.yml` in dockcross `manylinux_2_28-aarch64`) |
| qpOASES, CSparse 2.2.5, Eigen 3.4.0, PIQP 0.6.3 LDLt | casadi (`nm -C`: 621 qpOASES symbols in `conic_qpoases`; 40/37 `cs_*` in the CSparse plugins; Eigen in the ProxQP/PIQP/alpaqa code; `piqp::sparse::LDLt` in `libpiqp`, `libpiqpc`, `conic_piqp`) | LGPL-2.1-or-later; MPL-2.0 | **offer**, as on macOS; the CSparse licence text (absent from the Linux wheel) comes from the casadi sdist |
| GCC 14.2.0 runtime (crosstool-NG 1.27.0) | casadi `libgfortran-8de1544a.so.5.0.0`, needed by casadi's OpenBLAS | GPL-3.0-or-later WITH GCC-exception-3.1 | **offer** (GCC 14.2.0 tarball, crosstool-NG 1.27.0, the dockcross config); COPYING3 and COPYING.RUNTIME in the notices |
| GCC 8.5.0 runtime (AlmaLinux 8, `libgfortran-8.5.0-28.el8_10.alma.1`) | scipy `scipy.libs/libgfortran-e1b7dfc8.so.5.0.0` | GPL-3.0-or-later WITH GCC-exception-3.1 | **offer** (the AlmaLinux source RPM); file SHA-256 and build ID match the binary RPM |
| GCC 8.3.1 runtime (CentOS 7 `libgfortran5-8.3.1-2.1.1.el7`, via scipy-openblas32 0.3.31.22.0) | scipy `scipy.libs/libgfortran-daac5196-038a5e3c.so.5.0.0` | GPL-3.0-or-later WITH GCC-exception-3.1 | **offer** (the CentOS source RPM); file SHA-256 and build ID match |
| libquadmath | named in scipy's `LICENSE.txt`, not in the aarch64 wheel (GCC has no libquadmath on aarch64) | LGPL-2.1-or-later | **absent**, checked |
| GCC runtime code linked statically: `_gfortran_pow_r4_i8`, `_gfortran_pow_r8_i8`, `_gfortran_concat_string` (libgfortran) and libgcc's outline-atomics helpers (`__aarch64_cas8_acq_rel`, `__aarch64_swp8_acq_rel`, …) | numpy `numpy.libs/libscipy_openblas64_-1b7162d6.so` (scipy-openblas64 0.3.34.237.2) | GPL-3.0-or-later WITH GCC-exception-3.1 | **offer** (gcc-toolset-14 14.2.1-11 and gcc 8.5.0-28 source RPMs, the two compilers the library's `.comment` names: the pow functions match the former byte for byte; for `concat_string` and the atomics helpers, matched to neither build, the offer is best effort under the GCC Runtime Library Exception) |
| FreeType 2.14.3 | matplotlib `ft2font` (static); Pillow `pillow.libs/libfreetype-6d43b1fe.so.6.20.6` | FTL OR GPL-2.0-or-later | **election: FTL** |
| libimagequant, FriBiDi, xz tools (Pillow) | listed in Pillow's SBOM, not in the wheel | GPL/LGPL | **absent**, checked |

**GCC runtime code in other extension modules (no offer needed).** GCC links small parts of its
runtime library into the code it compiles, for example libgcc's aarch64 outline-atomics helpers
(`__aarch64_cas8_acq_rel`, …) in any aarch64 extension built with GCC's default
`-moutline-atomics`. Extension modules of the runtime other than numpy's OpenBLAS probably carry
such helpers too; they are not inventoried and have no `[[copyleft]]` entry, because the GCC
Runtime Library Exception 3.1 (`licenses/texts/gcc-14.2.0-COPYING.RUNTIME`, §1) permits
conveying "a work of Target Code formed by combining the Runtime Library with Independent
Modules" "under terms of your choice, consistent with the licensing of the Independent Modules",
provided "all Target Code was generated by Eligible Compilation Processes" (GCC, alone or with
GPL-compatible software, or a compiler not based on GCC). The GPL-3.0 source condition then does
not attach to that runtime code. The numpy entry above is offered voluntarily (best effort, for
the parts matched to neither compiler build); it is not a precedent that every such module needs
an offer.

Removed from the Linux casadi wheel at runtime-build time (`platform_bundle_exclude`, below): the
same METIS 4 / MUMPS / Ipopt / fatrop / Uno / blockSQP libraries and plugins as on macOS (as `.so`
files), the GCC 14.2.0 `libgomp` only `libuno` needs, alpaqa (built from the moving `develop`
branch, so no source archive can be named), and the interfaces to commercial solvers (HSL, MadNLP C,
SNOPT, CONOPT, MOSEK, Xpress, Knitro, WORHP, MATLAB IPC), which cannot load without the vendor's
library and on which linuxdeploy stops (`Could not find dependency: libhsl.so`). After this,
`ldd` finds every library of the runtime.

### Windows x64 and Linux x86_64 wheels (licence inventory only, 2026-12-13)

No installer is built for these targets yet. The locked cp313 / cp311-abi3 wheels were
inventoried the way the macOS and Linux aarch64 wheels were. Each was downloaded from its
`uv.lock` URL and its hash checked, then read as data only (RECORD, ELF `NEEDED` and PE import
tables, `nm`, strings, licence texts compared with the macOS wheel's). The results are in
`licenses/policy.toml` (the `wheels` comments and the evidence of each override).
`tests/data/casadi-3.8.2-x64-wheels.json`, written by `scripts/release/wheel_inventory.py`, keeps
the casadi results checked on any host (`tests/test_bundle_exclusions.py` E7).

| Wheel | Result |
|---|---|
| casadi `manylinux_2_28_x86_64`, `manylinux2014_x86_64` | **reviewed and pinned**. Removed (`platform_bundle_exclude`): the Linux aarch64 entries (each reason re-checked on these files), plus COIN-OR Cbc/Clp/Cgl/Osi/CoinUtils, Bonmin, SLEQP and their plugins, SPRAL, the grafted `libgomp` and the MadNLP plugin. The plugins removed are the same set as on macOS. Kept: `libgfortran` and `libquadmath`, because casadi's OpenBLAS needs them. |
| casadi `win_amd64` | **needs-review**. It is an MXE MinGW build (GCC 11.2.0, mingw-w64 v9.0.0). mingw-w64 code under ZPL-2.1, a licence the policy does not list, is compiled into every DLL, `libcasadi.dll` and `_casadi.pyd` included. The exclusion inventory is done but not applied until that is decided. |
| matplotlib `win_amd64`, `manylinux_2_17_x86_64` | **reviewed and pinned**. The files are those of the macOS wheel except the extension modules, and no library is bundled. |
| cadquery-ocp `win_amd64`, vtk `win_amd64` | **needs-review**. Both bundle the Microsoft Visual C++ runtime (`msvcp140.dll`; cadquery-ocp also `vcomp140.dll`); vtk also bundles `openxr_loader.dll`, with no licence text. |
| cadquery-ocp `manylinux_2_28_x86_64` | **needs-review**. It grafts EL8-era system libraries, among them JasPer, fontconfig and bzip2, whose licences the policy does not list. |
| vtk `manylinux_2_17_x86_64` | reviewed and pinned since 2026-12-10 (unchanged). |

No `[[copyleft]]` entry covers these tags yet. `installer_notices.py` therefore refuses a runtime
built from them until the corresponding source of their copyleft object code is identified and
recorded. That covers the Linux x86_64 casadi `libgfortran`/`libquadmath`, the GCC runtime code
linked statically by gcc-toolset, and scipy's and numpy's grafted runtimes. Two notice gaps for
that work: the casadi x86_64 wheels lack the HiGHS AMD and pdqsort licence texts, which the macOS
wheel of the same HiGHS has, and the CSparse text.

### Linux AppImage (not built)

Measured 2026-12-12 with Tauri's bundler (linuxdeploy commit 07333c6 and its GTK plugin) on the
aarch64 build. linuxdeploy treats every ELF file under `usr/lib` as part of the application, and
the Python runtime is there (`usr/lib/AeroForge/runtime`):

- it changes the runtime's own libraries in place (`casadi/libcasadi-tp-openblas.so.0` in the
  AppDir no longer has the SHA-256 of `desktop/runtime`'s copy, so `RUNTIME.json` no longer
  describes what ships);
- it copies runtime libraries a second time into `usr/lib` (`libcasadi.so.3.7`, every grafted
  `libgfortran-*`, both scipy-openblas builds, Pillow's `libXau`, …). The copy of casadi's
  `libgfortran-8de1544a.so.5.0.0` no longer loads ("unsupported version 23130 of Verneed record"),
  `ldd` fails on it, and the bundling stops (`Failed to run ldd: exited with code 1`);
- it adds about 150 libraries of the build host (GTK 3, WebKitGTK 4.1, GStreamer, ICU, Kerberos,
  …; many LGPL), which `installer_notices.py` does not inventory, so the notices and the source
  offer would not cover them.

Excluding the commercial-solver plugins cleared linuxdeploy's first failure (`Could not find
dependency: libhsl.so`). The three problems above remain, so `build_target.sh` builds deb and rpm
only and refuses `--bundles appimage` for Linux. An AppImage needs the runtime outside the tree
linuxdeploy walks and an inventory (licences and corresponding source) of the bundled system
libraries.

### How the source is provided

1. **With the release.** `scripts/release/build_target.sh` runs
   `scripts/release/third_party_source.py` after the notices step. It downloads every archive in
   `source-offer.json` over HTTPS (or takes it from the cache), refuses any whose SHA-256 differs,
   and writes `aeroforge-<version>-third-party-source-<target>.tar` (the archives, `SHA256SUMS`,
   `SOURCE-OFFER.json`; reproducible) next to the installers. The release's `SHA256SUMS` covers it
   and `--publish` uploads it with them. That is "equivalent access … through the same place"
   (GPL-3.0 §6(d); LGPL-2.1 §4, second paragraph) and makes the Source Code Form available
   (MPL-2.0 §3.2(a)). GPL-3.0 §6(d) also requires keeping it available "for as long as needed to
   satisfy these requirements": keep each release's source asset for at least three years after
   its installers were last offered, and never delete it while they are offered.
2. **Written offer**, in the notices: for at least three years from the last distribution of
   the release, the corresponding source of AeroForge and of every listed component is given to
   any third party, on a durable medium at cost or from a network server at no charge. These
   are the terms of GPL-3.0 §6(b), GPL-2.0 §3(b) and LGPL-2.1 §6(c). "Any third party" is
   GPL-2.0 §3(b)'s wording ("to give any third party"); it includes GPL-3.0 §6(b)'s "anyone who
   possesses the object code" and LGPL-2.1 §6(c)'s "the same user", so one offer meets all three
   (issue #102). For a
   download GPL-3.0 §6(b) does not apply by itself, since it is for physical products, so (1) is
   the primary mechanism.
3. **Relinking (LGPL-3.0 §4(d)(1), LGPL-2.1 §6(b)).** Every LGPL library is a separate shared
   library loaded at run time from the bundled runtime (`site-packages/casadi/`,
   `site-packages/scipy/.dylibs/`), so a user can replace it with a modified build. The notices
   say so per library. The hardened-runtime signing of a release must keep that possible
   (issue #94, item 8).

### What the check refuses (`source_offer.coverage`)

- a runtime package whose elected licence expression keeps a GPL/LGPL/AGPL/MPL/EPL/CDDL licence that
  no `offer` names and no `election` replaces. The election must replace an `OR` that the
  package's policy expression really has;
- a package whose licence texts name copyleft licences (the GPL heading, LGPL/AGPL names, SPDX
  ids, the MPL, FreeType's dual licence) with no entry. Python sources in a `licenses` directory
  are code, not licence texts;
- an entry whose `files` do not match the installed package: an offer or election that covers
  nothing, or an "absent" file that is present in RECORD or on disk (a planted file counts), or an
  "absent" `pil_features` name that the runtime's Pillow reports as compiled in (statically linked
  code has no file) or that cannot be checked;
- a package with an entry or copyleft wording but no `[[copyleft_inventory]]`, or whose entries
  differ from its inventory's `components`. The inventory lists every copyleft component of the
  package, so deleting any one entry (qpOASES, CSparse, Eigen or PIQP's LDL in casadi, Pillow's
  "absent" entry) fails the build, not only the entries that carry the package's own licence
  (issue #102);
- an entry for other wheels. `wheel_tags` pins the macOS arm64 review, and any other platform
  fails until it is inventoried;
- a source-conditioned crate without a crates.io source and `Cargo.lock` checksum, and any
  source-conditioned npm package.

`tests/test_source_offer.py` runs the same check on this environment's copies of the runtime's
packages, and shows that removing any one entry makes it fail.

**Mechanical vs. stated election.** For matplotlib, the audit's own election still records
GPL-2.0-or-later. FTL is on the review list, so the preference rank picks the allowed option.
Component fragments re-judge with the audit, so changing that would mean rebuilding them. The
installer notices and SBOM state FTL (`source_offer.redistribution_elected`), the election that
`[[copyleft]]` records and the check verifies. The cad component documents its FreeType election
the same way.

## Modification of a third-party package (AeroSandbox)

When AeroSandbox (MIT) is part of the runtime (the `aero` extra), the runtime build removes its
bundled UIUC airfoil coordinate directory, `aerosandbox/geometry/airfoil/airfoil_database/`, and the
matching `RECORD` lines. Reason: those `.dat` files carry no licence statement (policy:
needs-review), and AeroForge does not use them. Evidence that no AeroForge code path reads them:
`tests/test_desktop_runtime_policy.py` R1 (static scan of the source for the directory name and the
AeroSandbox helpers that read it) and R2 (an audit-hook process that imports every AeroForge module
and starts the service, failing on any open of that directory). The build fails if the directory
moves elsewhere in a future AeroSandbox (fail closed).

The removal is recorded as a modification of the MIT-licensed package in `RUNTIME.json`
(`package_modifications`), in `THIRD_PARTY_NOTICES.md` ("Modifications of third-party packages")
and in the SBOM (component `pedigree`/properties). MIT permits modification; the AeroSandbox
copyright and licence text are kept.

## Files removed for size (#60)

The runtime build also removes, from every third-party package, its upstream test suite, its type
stubs and the C sources of its own compiled modules, and from the interpreter pip, `ensurepip` and
an unused shared `libpython` (`docs/release/sizes.md` §2). Headers and everything else a project
extension module compiles against are kept. Licence and notice files are never removed;
AeroForge and the packages whose review is pinned to the wheel's files (cadquery-ocp, vtk) are not
modified. Each removal is listed with its file count, bytes and reason in `RUNTIME.json`, in
`THIRD_PARTY_NOTICES.md` and in the SBOM `pedigree` of the package.

## What the installers never contain

Test keys, the lifecycle test plugin or any test-only package (the notices step refuses a runtime
with test packages), development tools (pip included), third-party test
suites, or the UIUC coordinate files.
