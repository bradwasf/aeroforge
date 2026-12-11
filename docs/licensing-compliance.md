# Licence compliance

AeroForge is fully open source (DECISIONS.md D-011). GPL-3.0-or-later is the primary
*candidate* project licence; the owner has not yet approved it, so Cargo manifests stay
`UNLICENSED` and the repository has no LICENSE file. Everything below is written so that it
holds for GPL-3.0-or-later and still works if a more permissive licence is chosen.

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
| Gate | `scripts/check.sh` (local; hosted CI removed, D-017) | runs the audits and notices check; SBOMs via `scripts/generate_sbom.sh`ports` |

## 2. Policy in short

- **Allowed** in every scope: permissive (MIT, MIT-0, Apache-2.0, BSD-2/3-Clause, ISC, Zlib,
  BSL-1.0, Unicode-3.0, Unlicense, CC0-1.0, PSF-2.0, …), weak copyleft compatible with GPLv3
  (MPL-2.0, LGPL-2.1-*, LGPL-3.0-*), strong copyleft compatible with GPLv3
  (GPL-2.0-or-later, GPL-3.0-*). Exceptions: LLVM-exception, GCC-exception-3.1,
  Classpath-exception-2.0.
- **Review** (needs an `[[override]]` with `accepted = true` before it may ship): AGPL-3.0-*
  (network clause would reach a hosted AeroForge server), EPL-2.0 (GPL-compatible only with a
  designated Secondary License), CC-BY-4.0 / CC-BY-SA-4.0, OFL-1.1, HPND, public-domain
  statements, Python-2.0.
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

These apply once the owner adopts the licence and AeroForge publishes wheels, binaries or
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
5. **Third-party copyleft.** LGPL/MPL components keep their own licences; because AeroForge
   provides complete source, LGPL relinking requirements are met. Statically linked LGPL Rust
   crates must still be listed with their licence texts (Part A does this).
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
   components (D-011).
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
6. Record the dependency and its licence in `DEPENDENCIES.md`.

Version bumps of a package with a pinned override fail the audit until someone re-reads the
licence files and adds the new version to `versions` — deliberate, because the evidence was
checked for specific versions.

## 7. Release checklist

- `uv run python scripts/license_audit.py --strict` passes (no open review items in
  distributed scopes) and `cargo deny check licenses` passes.
- `THIRD_PARTY_NOTICES.md` is current; the wheel/sdist contain it and the project LICENSE.
- SBOMs from the release build are attached to the release.
- Bundled distributions include the Python full-text notices for their platform.
- `licenses/data-and-models.md` has no **needs-review** row for an asset the release ships.

## 8. Local tool setup

- `cargo-deny`: already required by the security workflow; locally use your existing install.
- `cargo-cyclonedx`: `cargo install --locked --root .tools cargo-cyclonedx` (git-ignored
  `.tools/`; `generate_sbom.sh` finds it there). 
- `cyclonedx-py`: dev dependency (`cyclonedx-bom`), available after `uv sync`.
