# Licence recommendation for AeroForge

Status: **historical recommendation** (superseded by the adoption of GPL-3.0-or-later below; the
documentation and data recommendations were superseded on 2026-12-13: documentation and the
benchmark compilation are GPL-3.0-or-later, the examples CC0-1.0, see
`licenses/data-and-models.md`). Written 2026-12-10 under the
policy that AeroForge is **completely open source**. Copyleft solvers are acceptable when
their terms are met, and keeping proprietary reuse possible is not a goal. This is engineering
analysis, not legal advice.

## Recommendation

**GPL-3.0-or-later** for all AeroForge code (Rust crates, Python package, web UI).
**CC-BY-4.0** for documentation. **CC0-1.0** for project-compiled reference *data* files, keeping
per-value source citations.

Reasons:
1. **It can absorb every planned dependency.** Apache-2.0, MIT, BSD, MPL-2.0, LGPL-2.1+/3.0,
   GPL-2.0-or-later and GPL-3.0 code may all be combined into a GPL-3.0 work. AGPL-3.0 may also be
   linked, under GPLv3 §13 (table below). A permissive AeroForge licence would make in-process
   GPL components (OptVL, FAST-OAD, a future Python-bound AVL/XFOIL) unusable without relicensing.
2. **It matches the intent.** Strong copyleft keeps derivatives open. Under the directive, the
   cost of GPL (no proprietary forks) is accepted.
3. **"or-later"** keeps AeroForge compatible with GPL-2.0-or-later solvers (AVL, XFOIL, Gmsh,
   FlightGear code) and with future GPL versions.

**When to choose AGPL-3.0-or-later instead:** if the project wants hosted or SaaS deployments of the
AeroForge server and UI to be required to publish their source, choose AGPL. AeroForge is
local-first today (127.0.0.1), so GPL-3.0 is recommended. RCAIDE (AGPL-3.0) can still be used from
a GPL-3.0 AeroForge (FSF FAQ #AGPLGPL). The AGPL network clause then applies to the RCAIDE part of
the combination.

## Alternatives considered

| Licence | Effect on AeroForge | Can absorb GPL code in-process? | Verdict |
|---|---|---|---|
| **GPL-3.0-or-later** | Strong copyleft; derivatives must stay open | Yes: GPLv3, GPLv2-or-later, LGPL, Apache-2.0, MPL-2.0 | **Recommended** |
| AGPL-3.0-or-later | As GPL, plus source offer to network users | Yes (and links with GPLv3 code) | Good if hosting matters |
| LGPL-3.0-or-later | Weak copyleft; proprietary apps may link | No: in-process GPL code makes the combination GPL | Library-oriented; does not fit an integrated app |
| MPL-2.0 | File-level copyleft; §3.3 allows a GPL "Larger Work" | No (GPL parts would govern the whole) | Middle ground; still blocks in-process GPL |
| Apache-2.0 | Permissive, patent grant | No. GPL solvers only as separate processes. | Contradicts the directive (allows closed forks) |

## Dependency compatibility (planned architecture)

Licences were taken from LICENSE files, source headers or PyPI metadata, as listed in
`landscape.md`. "In-process" means imported or linked into the AeroForge process. "Subprocess"
means a separate executable driven through files, pipes or the command line.

| Component | Licence (SPDX) | Mode | Compatible with GPL-3.0-or-later? | Obligation / note |
|---|---|---|---|---|
| nalgebra, serde, thiserror, rand*, rayon, pyo3 | Apache-2.0 / MIT (dual) | in-process (Rust) | Yes. Apache-2.0 → GPLv3 is one-way (FSF; Apache Software Foundation). | Keep copyright notices; propagate NOTICE files (Apache §4d) |
| numpy, scipy, python-control | BSD-3-Clause (numpy compound: BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0) | in-process | Yes | Keep notices |
| AeroSandbox, NeuralFoil (code **and** shipped `.npz` weights) | MIT | in-process | Yes | NeuralFoil weights ship inside the MIT repo (`neuralfoil/nn_weights_and_biases/*.npz`); no separate weights licence was found. Training data is not published. The weights were trained on XFOIL output, and the FSF FAQ (#GPLOutput) says copyright generally does not extend to a program's output. |
| CasADi (AeroSandbox dependency) | LGPL-3.0 | in-process (shared library) | Yes | If AeroForge **conveys** CasADi binaries, it must convey their source or an offer of it, and allow relinking (FSF FAQ #LGPLStaticVsDynamic) |
| JSBSim (Python wheel) | LGPL-2.1-or-later (headers: "version 2 … or any later") | in-process or CLI | Yes | As CasADi |
| SU2 | LGPL-2.1-or-later | subprocess | Yes | Source offer only if AeroForge redistributes binaries |
| OpenCascade (OCCT) via OCP/CadQuery | LGPL-2.1 + "Open CASCADE exception 1.0" (OCP and CadQuery: Apache-2.0) | in-process | Yes | The exception requires a "prominent notice" that AeroForge uses OCCT facilities |
| **AVL 3.52, XFOIL 6.99** | **GPL-2.0-or-later** (file headers); Xplot11 plotlib LGPL-2.0-or-later | subprocess (built into `.tools/`) | Yes (or-later) | Our X11-stub/build patch is a modified version: mark the change (GPLv3 §5a), ship source with any binary, keep notices |
| OptVL (AVL fork, wheels) | GPL-3.0 (README: AVL "updated … to version 3") | in-process | Yes | Combined work must be GPL-3.0 (a reason to prefer GPL-3.0 for AeroForge) |
| Gmsh | `GPL-2.0-or-later WITH Gmsh-exception` (SPDX) | in-process (API) or CLI | Yes | Ship source with binaries |
| OpenFOAM (Foundation) | GPL-3.0-or-later (COPYING) | subprocess | Yes | — |
| Code_Aster | GPL-3.0 (LICENSE; "or later" not checked) | subprocess | Yes | — |
| CalculiX | GPL-2.0-or-later (calculix.de) | subprocess | Yes | — |
| FlightGear (visualisation, optional) | GPL-2.0-or-later (SPDX headers) | separate program (UDP/FDM socket) | Yes | Separate program |
| RCAIDE | AGPL-3.0 | in-process (optional, later) | Yes (FSF FAQ #AGPLGPL) | The AGPL §13 network source offer applies to the combination if RCAIDE is in it |
| FAST-OAD | GPL-3.0-only | in-process (optional) | Yes (the combination becomes GPL-3.0-only in practice) | Loses "or-later" flexibility for that combination |
| **OpenVSP / VSPAERO** | **NASA-1.3 (NOSA)** | **user-installed external program only** | **No.** The FSF says NOSA 1.3 "is not a free software license" because changes must be the contributor's "original creation"; the GPL cannot be combined with it. OSI lists NASA-1.3 as OSI-approved. | Never bundle or link OpenVSP, and never import its Python API into the AeroForge process. Invoke a user-installed `vsp`/`vspaero` binary through files only. Do not make OpenVSP essential. |
| CEASIOMpy (2026 licence) | Proprietary, evaluation/academic only | — | **No** | Excluded (noncommercial/research-only) |

### GPL-2.0-only flags
No *candidate* solver surveyed was found to be GPL-2.0-**only**:
- AVL, XFOIL, XROTOR, QPROP, DFDC, Gmsh, CalculiX, Tornado and FlightGear say "or later".
- JSBSim and SU2 say "or any later".
- XFLR5 is GPLv3.

**Unknown "only" vs "or-later":** Code_Aster (GPL-3.0; fine either way), RCAIDE (AGPL-3.0) and
OptVL (GPL-3.0). This does not matter for a GPL-3.0 AeroForge. It would block a future move to
GPL-4 if one of them is "only".

**Excluded for licence reasons:**
- CEASIOMpy (proprietary).
- RotCFD (proprietary).
- Cart3D and CBAERO (NASA US-government/US-only release, not open source).
- python-datcom (no licence declared).
- Tornado (needs proprietary MATLAB).

The rule for any GPL-2.0-only component that turns up later:
- **Medium risk.** It cannot be combined in-process with GPL-3.0 or Apache-2.0 code (FSF: GPLv2 "is,
  by itself, not compatible with GPLv3"; Apache-2.0 is incompatible with GPLv2).
- **Allowed** as a separate program that communicates through files, pipes or the command line. The
  FSF GPL FAQ calls these "communication mechanisms normally used between two separate programs",
  provided AeroForge does not exchange "complex internal data structures".
- Keep such adapters as subprocess-only, and never vendor their code.

## Obligations AeroForge must implement (with GPL-3.0-or-later)
1. `LICENSE` with the full GPL-3.0 text. Set `license = "GPL-3.0-or-later"` in `Cargo.toml` and
   `pyproject.toml` (replacing `UNLICENSED`), plus an SPDX header in every source file.
2. `THIRD_PARTY_LICENSES.md`, generated in CI (e.g. `cargo about` / `pip-licenses`):
   - every dependency's licence text and copyright notice;
   - Apache NOTICE files carried forward;
   - the OCCT "prominent notice".
3. For any distributed binary bundle (wheel, desktop installer, container) that contains GPL or
   LGPL components (AVL/XFOIL builds, CasADi, JSBSim, Gmsh), provide the **Corresponding Source**
   (GPLv3 §6) or a written offer. That includes our build scripts and patches (e.g. the AVL/XFOIL
   headless plot stub) and the relink ability for LGPL libraries.
4. Mark modified third-party files with a prominent change notice and date (GPLv3 §5a).
5. Solver manifests (ARCHITECTURE §4) must carry the solver's licence and mode (in-process or
   subprocess). CI should fail if an in-process adapter declares a GPL-incompatible licence
   (NASA-1.3, proprietary, noncommercial).
6. Extend `deny.toml` with a `[licenses]` allow-list (Apache-2.0, MIT, BSD-2/3-Clause, ISC,
   Unicode-3.0, Zlib, MPL-2.0, LGPL-*, GPL-*) so cargo-deny enforces item 5 for Rust.
7. Data provenance: reference data stay CC0-1.0, but each value keeps its source citation.
   The cited NASA reports were downloaded from NTRS with distribution "PUBLIC". They are not
   redistributed; only the transcribed facts are.
8. Documentation under CC-BY-4.0, with an attribution line in the docs footer.
9. If AGPL is chosen instead: add a "Source" link in the web UI that serves the running version's
   source (AGPL §13).

## Primary sources (accessed 2026-12-10)
- FSF licence list: entries for NASA Open Source Agreement 1.3, Apache-2.0, MPL-2.0, GPLv2, LGPLv3
  and AGPLv3. Read from the Internet Archive snapshot 20261209225212 of
  https://www.gnu.org/licenses/license-list.html (the live site returned 403/429 to automated access).
- FSF GPL FAQ (#MereAggregation, #LGPLStaticVsDynamic, #AGPLGPL, #GPLOutput). Read from Internet
  Archive snapshot 20261209192039 of https://www.gnu.org/licenses/gpl-faq.html.
- Apache Software Foundation, https://www.apache.org/licenses/GPL-compatibility.html: "Apache 2
  software can therefore be included in GPLv3 projects"; the FSF considers Apache-2.0 incompatible
  with GPLv2.
- OSI, https://opensource.org/license/nasa1-3-php: NASA-1.3 shown as OSI-approved.
- Licence files and headers for each dependency: see landscape.md.

## Addendum (2026-12-10): CasADi's bundled components and a GPLv3 §7 additional permission

**Evidence.** The compliance audit (PR #17; `licenses/policy.toml`, casadi marked needs-review) found:
- CasADi's wheels are LGPL-3.0-or-later.
- They bundle solver plugins and libraries under EPL-1.0 and EPL-2.0.
- AeroSandbox imports CasADi unconditionally, so using the AeroSandbox adapters loads those components
  into the AeroForge process.

**Compatibility.**
- The FSF lists EPL-1.0 as GPL-incompatible.
- EPL-2.0 is GPL-compatible only when the contributor designates a Secondary License. This must be
  checked for each bundled component.
- If AeroForge were plain GPL-3.0-or-later, a combined work containing AeroForge and EPL-1.0 code could
  not be *conveyed*. This matters for installers, container images, wheelhouses and app bundles.
- Source-only distribution of AeroForge, with users installing CasADi from PyPI themselves, is lower
  risk but not risk-free: the program is designed to be combined with these libraries.

**Options.**

| Option | Effect |
|---|---|
| A. GPL-3.0-or-later **plus a §7 additional permission** naming specific GPL-incompatible open-source libraries or licences (EPL-1.0, EPL-2.0, NASA-1.3) that AeroForge may be combined with. This is the mechanism described in the FSF GPL FAQ "What legal issues come up if I use GPL-incompatible libraries with GPL software?" (https://www.gnu.org/licenses/gpl-faq.html#GPLIncompatibleLibs). | Keeps strong copyleft. Allows in-process AeroSandbox/CasADi now and in-process OpenVSP later. The permission can only be granted by AeroForge's copyright holders: it does not cover third-party GPL code copied into AeroForge, and it must be kept on every file and by every contributor (contribution terms must say so). |
| B. Plain GPL-3.0-or-later, with CasADi-dependent adapters strictly optional and never bundled. | Simplest licence text. Bundled distributions with AeroSandbox are blocked, and in-process OpenVSP is blocked permanently. |
| C. LGPL-3.0-or-later or MPL-2.0 for AeroForge. | No conflict. Weaker copyleft than the project's stated intent. |

**Recommendation (maintainer decides):** option A, GPL-3.0-or-later with a narrowly worded §7
additional permission that lists the specific libraries or licences. Before adoption:
1. Verify each bundled CasADi component's licence and EPL-2.0 Secondary License designation from the
   wheel's own licence files.
2. Have the exact permission wording reviewed. A licence text is legal language; this analysis is not
   legal advice.

**Outcome (2026-12-10):** GPL-3.0-or-later **without** an additional
permission was adopted on measured evidence. AeroForge's adapter paths load only
casadi's own LGPL libraries; the EPL components load only for CasADi NLP solves, which AeroForge does
not use. So option B is sufficient, and that is enforced by a regression test.
