# Third-party components in the installers

Every installer is inventoried from its own built contents and checked against
`licenses/policy.toml` with the repository's licence tooling, by
`desktop/scripts/installer_notices.py` (a release build step; it fails the build on a problem).
The results ship **inside the app** as `licenses/` and are attached to each release:

- `THIRD_PARTY_NOTICES.md` — every component, its version, licence and check result, and the
  licence texts;
- `sbom.cdx.json` — CycloneDX 1.5 SBOM with package URLs;
- `LICENSE` — AeroForge's own licence (GPL-3.0-or-later).

Measured for aarch64-apple-darwin (2026-12-10): 346 components — 288 Rust crates, 48 Python
distributions, 7 npm packages, CPython, the solvers — and no violation or unacknowledged review.

## Contents and licences

| Part | Components | Licences (examples) | Source of the inventory |
|---|---|---|---|
| desktop shell | Tauri, wry, tao, reqwest, rustls, … | MIT / Apache-2.0 / BSD / ISC / Zlib / MPL-2.0 / Unicode-3.0 | `cargo metadata` of `desktop/src-tauri` for the target, normal + build dependencies |
| Python runtime | CPython 3.13 (python-build-standalone) and the libraries built into it (OpenSSL, SQLite, libedit, …, as its licence file lists) | PSF-2.0 and the texts in that file | the interpreter's own `LICENSE.txt`, reproduced verbatim |
| Python packages | AeroForge (with its Rust extension) and the locked dependencies of every extra | mostly BSD, MIT, Apache-2.0; each judged against the policy | each installed `dist-info`, judged by `scripts/license_audit.py` |
| web IDE | React, three.js, uPlot, openapi-fetch | MIT | npm production closure + the bundle's emitted licence file |
| solvers | XFOIL 6.99, AVL 3.52 (M. Drela, H. Youngren) with the statically linked GCC runtime (libgfortran, libgcc, libquadmath) | GPL-2.0-or-later; plotlib LGPL-2.0-or-later; GCC runtime GPL-3.0 with the GCC Runtime Library Exception, libquadmath LGPL-2.1 | `runtime/tools/SOLVERS.json` |

AeroForge is GPL-3.0-or-later (D-016), so GPL-2.0-*or-later* solvers and LGPL libraries combine
with it; permissive licences are compatible. Everything the policy marks as needing review must be
acknowledged in `licenses/policy.toml` with a reason, or the build fails.

## GPL corresponding source

- **XFOIL and AVL** ship with their complete corresponding source **in the same installer**
  (`runtime/tools/source/`): the upstream tarballs (SHA-256 verified), every patch, the build
  scripts and the exact compiler flags. Licence texts are in `runtime/tools/licenses/`. Shipping the
  source with the binary satisfies GPL-2.0 §3(a); no written offer is needed for them.
- **GCC runtime**: covered by the GCC Runtime Library Exception (the solver code is compiled by
  GCC, an eligible compilation process); libquadmath's LGPL-2.1 text is included.
- **AeroForge** itself: the source of each release is the tagged commit of this repository. While
  the repository is private, the notices ("AeroForge source code") also contain a written offer,
  valid for three years, to provide the complete corresponding source on request; once public, the
  tag is the source.
- **Python packages** are shipped as installed wheels with their licence files; none is
  GPL-only in a way that requires more than the texts (checked by the policy).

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

## What the installers never contain

Test keys, the lifecycle test plugin or any test-only package (the notices step and the workflow
both refuse a runtime with test packages), development tools, or the UIUC coordinate files.
