# Design: standalone 2-D airfoil workspace (T22)

Status: **proposal** — design and plan only. No product code. Feasibility probes ran outside the
repository tree (`.tools/probe/`, git-ignored, and the session scratch area); their commands and
measured outputs are summarised in [Appendix A](#appendix-a--feasibility-probes-measured-2026-12-10).
Branch `feat/airfoil-workspace` from `origin/main` 129e109. Date 2026-12-10.

Key design decisions are summarised in [§11](#11-summary-of-design-decisions).

## 0. Requirement and how this design answers it

The requirement: standalone 2-D airfoil design, analysis, comparison and optimisation are a
first-class AeroForge workspace. It integrates established open-source airfoil databases and
validated solvers, including XFOIL and optional NeuralFoil acceleration, with higher-fidelity CFD
where appropriate. It supports custom geometry import, parametric geometry generation, interactive
editing, aerodynamic polars, operating-condition sweeps, pressure distributions, boundary-layer
analysis, experimental validation, and direct integration into vehicle models. It clearly
communicates solver limitations, convergence failures, uncertainty, and applicable flow regimes.
Every capability is accessible through the GUI, CLI, Python API and MCP without requiring AI. The
aim is a comprehensive modern alternative to standalone airfoil analysis software.

| Requirement phrase | Where answered | Key decision |
|---|---|---|
| first-class workspace | §8.1 | An *airfoil project* document type that shares the airfoil schema with the aircraft model |
| databases | §3 | No bundled third-party coordinates; user-initiated download with provenance |
| XFOIL, optional NeuralFoil | §4.2–4.3 | XFOIL is the reference solver; NeuralFoil screens and never stands alone in a final result |
| higher-fidelity CFD | §4.4 | SU2 RANS (SA first, SST + transition next), Construct2D grids; OpenFOAM not integrated now |
| import, parametric, editing | §2 | Generator spec + ordered edit operations, evaluated by a graph node |
| polars, sweeps, Cp, BL | §5 | Typed analysis nodes on top of the solver adapters |
| experimental validation | §7 | Pre-registered tolerances; model-form uncertainty per solver × regime cell |
| vehicle integration | §8.3 | Copy-with-provenance into `Aircraft.airfoils`; `aeroforge.section_polar/1` contract |
| limitations, failures, uncertainty, regimes | §9 | Point-level convergence states, regime classifier, no filled-in values |
| GUI, CLI, Python, MCP without AI | §8.4 | One service use-case per capability; parity test matrix |
| optimisation | §6 | NeuralFoil screen → XFOIL verify → SU2 confirm; robustness and artefact guards |

## 1. Capability inventory versus established tools

Public documentation only. Sources: **[XF]** XFOIL 6.99 `xfoil_doc.txt` (the "6.9 User Primer",
older than 6.99) and `version_notes.txt`, https://web.mit.edu/drela/Public/web/xfoil/;
**[XL]** XFLR5 v6 Guidelines (Deperrois; v6.02 copy hosted by a third party, see SOURCES) and
http://www.flow5.tech/xflr5/xflr5.html; **[MS]** MSES user's guide 3.05,
https://web.mit.edu/drela/Public/web/mses/; **[NF]** NeuralFoil README and arXiv:2503.16323;
**[XO]** Xoptfoil2 README, https://github.com/jxjo/Xoptfoil2; **[JF]** JavaFoil,
https://www.mh-aerotools.de/airfoils/jf_about.htm; **[AT]** Airfoil Tools, http://airfoiltools.com/;
**[OV]** OpenVSP airfoil cross-section types (claim from the earlier research survey; no primary page re-read for this design, so unverified); **[ASB]** AeroSandbox 4.2.10 `Airfoil`/`KulfanAirfoil`;
**[MF]** mfoil, https://websites.umich.edu/~kfid/codes.html (live page behind a bot challenge; read via the
Wayback capture of 2025-03-18, which states the MIT licence; capability claims from that page).
Short tags map to SOURCES.md keys: [XF] → XFOIL-DOC, [XL] → XFLR5-GUIDE, [MS] → MSES-3.05,
[NF] → NF-PAPER and NF-0.3.3, [XO] → XOPTFOIL2, [JF] → JAVAFOIL, [AT] → AIRFOILTOOLS, [MF] → MFOIL,
[ASB] → ASB-4.2.10. Other bracketed keys are SOURCES.md keys; NACA-R460/R537/R824 are registered
on feat/geometry, LADSON-TM4074, JACOBS-SHERMAN-R586 and NEELY-TN1270 on feat/benchmarks.

Project status note: "The xflr5 project has been closed on June 30th, 2026"; its successor flow5
v7 "has been released to open-source on January 1st, 2026" (flow5.tech). flow5's 2-D feature set
was not reviewed. Feature claims below come from the v6.02 Guidelines [XL] unless a release-notes
version (6.60, 6.62) is named.

| Capability | Established tools (source) | AeroForge target | Match / exceed |
|---|---|---|---|
| NACA 4/5-digit generation | XFOIL `NACA` (4, 5-digit) [XF]; XFLR5 [XL]; Airfoil Tools [AT] | §2.3 | match |
| NACA 4-mod, 16, 6, 6A, reflexed 5-digit | OpenVSP lists 4/5-Mod, 16, 6-series [OV]; XFOIL/XFLR5 do not | §2.3 with report citations and documented errata | **exceed** (traceable, verified vs public-domain oracle) |
| CST/Kulfan, PARSEC, B-spline | AeroSandbox CST [ASB]; XFLR5 B-spline/splined-points design [XL]; Xoptfoil2 Bezier, Hicks–Henne, B-spline [XO]; OpenVSP CST [OV] | §2.3 | match |
| `.dat` import (Selig, Lednicer), normalise, repanel | XFOIL `LOAD`, `NORM`, `PANE`/`PPAR` [XF]; XFLR5 plain format only [XL] | §2.2 with diagnostics and raw-file reproducibility | exceed (both formats, named diagnostics) |
| Geometry modification: thickness/camber scale and set, highpoints, TE gap, LE radius, flap, derotate, point edit, corner refinement | XFOIL GDES `TFAC`, `TSET`, `HIGH`, `TGAP`, `LERA`, `FLAP`, `DERO`, `MOVP`/`ADDP`/`DELP`, `CANG`/`CADD` [XF]; XFLR5 same options [XL] | §2.4 as typed, revisioned edits | match + revision history/diff |
| Interpolate/blend two airfoils | XFOIL `INTE` [XF]; AeroSandbox `blend_with_another_airfoil` [ASB] | edit op `blend(a, b, w)` | match |
| Inverse design: full-inverse (multi-point) and mixed-inverse | XFOIL MDES/QDES [XF]; XFLR5 "virtually unchanged from the original" [XL]; MSES EDP [MS] | §4.2: XFOIL-driven, experimental until the T22-07 spike succeeds | **gap** initially (risk recorded) |
| Viscous analysis, e^N transition, forced trips | XFOIL [XF]; XFLR5 via XFOIL [XL]; JavaFoil Eppler-type BL "does not model laminar separation bubbles" [JF]; mfoil [MF] | XFOIL adapter v2 + NeuralFoil + SU2 | match; exceed with RANS + transition |
| Polar types 1/2/3, Re sweeps (type 4) | XFOIL TYPE 1–3 [XF]; XFLR5 adds type 4 (fixed α, variable Re) [XL] | §5.2 | match |
| Batch analysis of many airfoils | XFLR5 batch [XL] | sweeps as cached graph nodes, process pool (ARCHITECTURE §8) | exceed (incremental recompute, provenance) |
| Cp distributions, BL variables (δ*, θ, H, Cf, N, Cτ, Re_θ) | XFOIL CPWR, DUMP, VPLO [XF]; XFLR5 plots [XL] | §5.4–5.5 with correct column semantics | match |
| Compressibility (subsonic) | XFOIL Kármán–Tsien [XF]; JavaFoil Kármán–Tsien up to M 0.5 [JF]; NeuralFoil via AeroSandbox Laitone correction [NF] | §5.3 with sonic-Cp classification | match + explicit regime flags |
| Transonic, shocks | MSES Euler + BL (proprietary) [MS] | SU2 Euler/RANS | exceed for open tools |
| Multi-element sections | MSES [MS]; JavaFoil multi-foil [JF] | future (SU2 + gmsh) — not in this plan | gap (stated) |
| Fast surrogate | NeuralFoil [NF] | F1 screening with domain/confidence flags | match |
| RANS CFD for sections | none of the above; users hand-build SU2/OpenFOAM cases | SU2 + Construct2D pipeline, TMR-validated | **exceed** |
| Optimisation | Xoptfoil2 (PSO, multi-point, flap, curvature control) [XO]; XFLR5 "optimization module for foils" (release notes, v6.60); MSES LINDOP [MS] | §6 multi-fidelity with verification and artefact guards | match + exceed (verification, uncertainty) |
| Airfoil database | Airfoil Tools (1638 airfoils, XFOIL polars Re 5×10⁴–10⁶, M 0) [AT]; AeroSandbox ships UIUC-derived files [ASB] | §3 on-demand download with provenance | match (with licence discipline) |
| Experimental comparison | not provided by XFOIL/XFLR5 | §5.7, §7 benchmark DB overlay | **exceed** |
| Uncertainty, validity domain, convergence reporting | XFOIL prints convergence messages; no tool reports error bars | Numerical and model-form uncertainty everywhere, with `unvalidated` flags outside validated domains (§9) | **exceed** |
| Polar export | XFLR5 `.plr` [XL]; XFOIL polar files [XF] | XFOIL-format polar, CSV, `section_polar/1` | match |
| Scripting/API | XFOIL keystroke scripts; XFLR5 GUI only (landscape.md: "not integrable"); AeroSandbox Python | Python, CLI, HTTP, MCP (§8.4) | exceed |
| Vehicle integration | XFLR5 wing analysis uses its foil polars [XL]; AeroSandbox uses NeuralFoil per section | §8.3 contracts into AVL/ASB/6-DOF | match + provenance |

## 2. Geometry

Builds on `aeroforge.geometry.airfoil` (feat/geometry, PR #27), which already implements NACA
4-digit and 5-digit (simple mean line) sections from the scanned primary sources [NACA-R460],
[NACA-R537], [NACA-R824], Selig/Lednicer import, normalisation, validation, spline resampling and
properties, and records two source errata (R-1, R-2). Nothing below re-implements those.

### 2.1 Coordinate conventions
Chord-normalised, leading edge (LE) at (0, 0), trailing-edge (TE) midpoint at (1, 0), Selig order
(TE → upper → LE → lower → TE), y up on the upper surface — the convention already binding in
feat/geometry. Angles at I/O in degrees with `_deg` suffix (conventions.md).

### 2.2 Import, normalisation and repaneling
**Formats.** Selig and Lednicer `.dat` as defined by the UIUC database pages [UIUC-ADS]: Selig is
"x,y format starting from trailing edge, along the upper surface to the leading edge and back
around the lower surface to trailing edge"; Lednicer is "upper surface points leading edge to
trailing edge and then lower surface leading edge to trailing edge"; "the first line has the
airfoil name and any description" and `#` comment lines may appear (coord_database.html).
Observed in the Lednicer example file: line 2 holds the upper and lower point counts as reals
("61.0 61.0") followed by a blank line. XFOIL's labelled/plain formats are Selig order with or
without the name line. MSES/ISES multi-element files are read-only (element 1 imported, others
reported) until a multi-element solver exists.

**Robust parsing** (additions to feat/geometry `parse_dat`), each with a named diagnostic rather
than a guess:
- delimiters: spaces, tabs, commas, semicolons; CRLF/CR line ends; DOS EOF byte (the UIUC page
  notes DOS-EOF files); UTF-8 BOM; trailing junk columns;
- unit detection: coordinates in percent or millimetres are detected by chord length and scaled,
  with the factor recorded;
- duplicate consecutive points removed; a doubled LE point (Lednicer join) merged; a closed TE
  (first = last point) recognised;
- ordering: clockwise vs counter-clockwise detected and reversed (the XFOIL adapter test already
  proves reversed ordinates give identical polars);
- open TE kept as data (gap recorded), never silently closed;
- refusals: self-intersection, fewer than 5 points per surface, non-monotonic x outside the nose
  region, NaN/inf.

**Normalisation.** feat/geometry takes the LE as the input point farthest from the TE midpoint and
documents the limitation that this is the nearest sample, not the true curve point. Proposed: fit
the arc-length spline, then find the LE as the spline point where the surface tangent is normal
to the chord from the TE midpoint, i.e. `(r(s) − r_TE)·r′(s) = 0` near the farthest sample. This
is XFOIL's definition of the leading edge (XFOIL 6.99 `src/xgeom.f`, subroutine `LEFIND`; GPL
code read as a specification only, re-implemented, not copied). The original→normalised affine
map (translation, rotation, scale) is stored, so the user's raw file is always reproducible. This
also closes verify/avl-xfoil defect **D2** (the XFOIL adapter passes un-normalised coordinates):
every solver receives the normalised geometry.

**Repaneling.** Solvers repanel for themselves: XFOIL with its own `PANE` (curvature-based); its
parameters are N (number of panel nodes), P (panel bunching, "0 to ~1"), T (TE/LE panel density
ratio), R (refined-area/LE panel density ratio), XT/XB (top/bottom refined-area x/c limits),
defaults N 160, P 1.0, T 0.15, R 0.2 (XFOIL 6.99 `src/xfoil.f`, `GETPAN` prompts and defaults;
xfoil_doc lists only `PANE`/`PPAR`). AeroForge's own resampling (for display, CST fitting,
meshing input) stays the cosine-spaced spline resampler of feat/geometry. A curvature-based
resampler for geometry export re-implements the *described* behaviour (curvature-weighted spacing
with TE and refined-area ratios), not XFOIL's code.

### 2.3 Parametric families and their sources
Every family below has a public primary source that was read for this design (research pass,
2026-12-10; NTRS records checked: copyright determination `GOV_PUBLIC_USE_PERMITTED`,
distribution `PUBLIC`). **Exceptions:** PARSEC, whose original (Sobieczky 1999) is paywalled
and was not read, so the formula comes from a secondary source; and [KULFAN-2006], whose title
only was checked (CST equations come from [KULFAN-2008]).

| Family | Defining source (read) | Equations | Notes and errata found |
|---|---|---|---|
| NACA 4-digit | [NACA-R460] printed pp. 4–5; [NASA-TM4741] p. 3 | `±y_t = (t/0.20)(0.29690√x − 0.12600x − 0.35160x² + 0.28430x³ − 0.10150x⁴)`; mean line `m/p²(2px − x²)` / `m/(1−p)²[(1−2p) + 2px − x²]`; combination normal to the mean line | already implemented (feat/geometry). The often-quoted closed-TE coefficient −0.1036 has **no primary source** found; feat/geometry's documented `y_t(x) − x·y_t(1)` closure stays an AeroForge construction |
| NACA 4-digit-modified (e.g. 0012-64) | [NACA-R492] eqs. 1–2, printed pp. 341–342; [NASA-TM4741] pp. 3–4; closed forms in the [NASA-TMX3284] FORTRAN listing (lines A790–A910) | `±y = a₀√x + a₁x + a₂x² + a₃x³` to max thickness, `±y = d₀ + d₁(1−x) + d₂(1−x)² + d₃(1−x)³` aft; y = 0.1, dy/dx = 0 at x = m; LE radius a₀²/2; d₀ = 0.002; d₁(m) table 0.200/0.234/0.315/0.465/0.700 for m = 0.2…0.6; LE index I = 0, 3, 6, 9 ↔ a₀ = 0, 0.148450, 0.296900, 0.514246 | TM-4741: I = 9 does not follow the radius formula (a₀ = 0.2969√3). The research pass checked numerically that the TM X-3284 closed forms satisfy the defining conditions; the implementing task repeats that check as a test |
| NACA 16-series | [NASA-TM4741]: 16-series ≡ 4-digit-modified with I = 4, m = 0.5 (NACA 16-012 ≡ 0012-45); mean line a = 1.0 | as above; a = 1 mean line `y = −(c_li/4π)[(1−x)ln(1−x) + x ln x]` | **TM-4741 p. 8 misprints the a = 1 mean line** (its form does not reproduce the R824 a = 1.0 table). The correct form above was taken from the public-domain naca456 code and checked against the R824 a = 1.0 table (research read: 5.515 % c at x = 0.5 for c_li = 1; the formula gives 5.5159 %, so the table value is to be re-read by T22-01) |
| NACA 5-digit, simple | [NACA-R537] printed p. 521, Table I p. 522 | already implemented | — |
| NACA 5-digit, reflexed (Q = 1) | [NACA-R537] printed pp. 521–522 | nose `y = (k₁/6)[(x−m)³ − (k₂/k₁)(1−m)³x − m³x + m³]`, tail `y = (k₁/6)[(k₂/k₁)(x−m)³ − (k₂/k₁)(1−m)³x − m³x + m³]`, `k₂/k₁ = [3(m−p)² − m³]/(1−m)³` (m = junction, p = max-camber position) | **TM-4741 p. 8 and TM X-3284 p. 9 misprint k₂/k₁**; the TM X-3284 *code* is correct (`(1.-CM)**3`). R537 Table I prints k₂/k₁ × 10⁴ (7.64/67.70/303.0/1355 vs formula 0.000764/0.00677/0.0303/0.1355). Notation differs between reports (R460 m = camber, TM-4741 m = position) — the module documents a single mapping |
| NACA 6- and 6A-series thickness | conformal mapping: [NACA-R411] (Theodorsen), [NACA-R452] eqs. 13–14 (Theodorsen & Garrick), [NACA-R824] eqs. 7–13 printed pp. 8–9; **algorithm and data: [NASA-TMX3069] full FORTRAN IV listing with the ψ/ε arrays per family (appendix from printed p. 11)**; [NASA-TM4741] pp. 4–6 procedure | `ζ = z′ + a²/z′`, `x = 2a cosh ψ cos θ`, `y = 2a sinh ψ sin θ`, `ε = Σ Aₙ sin nφ − Σ Bₙ cos nφ`, `ψ − ψ₀ = Σ Aₙ cos nφ + Σ Bₙ sin nφ`, `θ − φ = −ε` (R824 eqs. 7–13); TM-4741 procedure: stored ψ(φ), ε(φ), spline to 201 points, scale ψ and ε with thickness ratio and iterate to 0.01 % (≤ 10 iterations), tilted-ellipse LE fit tangent at the 12th of 201 points | TM X-3069 states accuracy 5×10⁻⁵ c (6-series) and up to 3.5×10⁻⁴ c near the LE (6A); TM-4741 says 6A output is not useful aft of x/c = 0.95. TM-4741 itself has **no listing**; its "Langley Software Server" never operated (PDAS). Published 6-series LE radii were hand-faired (TM-4741 p. 5) |
| NACA 6-series mean lines (a-series) | equation in [NASA-TM4741] p. 8; R824 gives tables only (pp. 93–101) and the loading definition (p. 6) | `y/c = c_li/[2π(a+1)]·{1/(1−a)[½(a−x)² ln\|a−x\| − ½(1−x)² ln(1−x) + ¼(1−x)² − ¼(a−x)²] − x ln x + g − h x}`, `g = −1/(1−a)[a²(½ ln a − ¼) + ¼]`, `h = 1/(1−a)[½(1−a)² ln(1−a) − ¼(1−a)²] + g` | **TM-4741 prints the first logarithm as log₂; it is the natural log** (TM X-3069 code uses `ALOG`; only ln reproduces the R824 a = 0 table, research read 5.516 % c at x = 0.5; the formula gives 5.5159 %). 6A "a = 0.8 (modified)": tables in [NACA-R903]; implemented in the TM X-3284 listing (A3270–A3420) as a = 0.8 × 0.97948, replaced by `y = 0.24521 c_li (1−x)` where the slope ≤ −0.24521 c_li |
| CST (Kulfan) | [KULFAN-2008] eqs. 1, 4–9 (author's posted copy); [KULFAN-2006] | `ζ(ψ) = C(ψ)S(ψ) + ψζ_T`, `C(ψ) = ψ^{N1}(1−ψ)^{N2}` (N1 = 0.5, N2 = 1 round nose/sharp TE), `S(ψ) = Σ Aᵢ K_{i,n} ψⁱ(1−ψ)^{n−i}`, `K = n!/(i!(n−i)!)`, `S(0) = √(2R_LE/c)`, `S(1) = tan β + Δz_TE/c` | journal eq. 2 typesets ξ_T for ζ_T. Papers are © Boeing/AIAA: cite and link, do not redistribute. NeuralFoil's 8+8-weight CST variant adds an LE-modification term and TE thickness (AeroSandbox `KulfanAirfoil`); compatibility is a conversion, not an identity |
| PARSEC | original: Sobieczky, "Parametric Airfoils and Wings", Vieweg 1999 (doi 10.1007/978-3-322-89952-1_4) — **paywalled, not read**; formula from [GREY-CONSTANTINE-2017] eq. 8, Table 1, App. A | `z(x) = Σ_{j=1}^{6} a_j x^{j−1/2}` per surface; 11 parameters (LE radius, upper/lower crest x, z, curvature, TE offset, TE half-thickness, wedge angle and half-angle) | secondary source only: the module doc must say so; parameter names follow the secondary source until the primary is read |
| B-spline / NURBS | [SAMAREH-1999] eqs. 5–6 (US-government work); applied example [LI-PADULA-2003] | `R(u) = Σ Pᵢ N_{i,p}(u)`; NURBS with weights | standard; SciPy's `BSpline` evaluates the basis |
| Coordinates | §2.2 | data | — |

**Independent oracle for the NACA families.** The Public Domain Aeronautical Software program
`naca456` [PDAS-NACA456] (R. Carmichael, 2001; covers 4-digit, 4-digit-modified, 5-digit, 6 and 6A; ships the ψ/ε
data and both Ladson–Brooks programs) states "All of the source code is public domain and open
source", and the PDAS legal page says individual programs are "specifically NOT copyrighted and are
public domain" (the CD-ROM *compilation* is copyrighted). It is used as a **test oracle** built
project-local like XFOIL (T22-01), never as the implementation — AeroForge implements the
equations from the reports so that each formula has a report citation, and the oracle checks it.

### 2.4 Interactive editing semantics
An airfoil is `generator + ordered edits`. Edits are pure, typed, invertible-where-possible
functions on coordinates (or on parameters, for parametric families); the GUI's drag gestures
produce the same typed edits that the CLI/Python/MCP issue, so every change is a reviewable
revision diff.

| Edit op | Semantics | Source of definition |
|---|---|---|
| `scale_thickness(f)`, `scale_camber(f)` | split into thickness/camber at equal x, scale, recombine | XFOIL GDES `TFAC` (xfoil_doc GDES menu) as behavioural reference |
| `set_thickness(t)`, `set_camber(c)` | scale to reach a target | XFOIL GDES `TSET` |
| `move_highpoints(x_t, x_c)` | move max-thickness / max-camber x | XFOIL GDES `HIGH` (implementation from the CST/B-spline parameters for parametric families; coordinate airfoils via a monotone x-remap — documented as an AeroForge construction) |
| `set_te_gap(gap, blend)` | gap ds = √(dx²+dy²) between the TE end points; if the gap is non-zero the base keeps its orientation, if zero it is set perpendicular to the TE bisector; exponential blending over a length `blend` | xfoil_doc, `TGAP` description (the exact blending function to be taken from `xgdes.f` as a specification and re-derived) |
| `set_le_radius(factor, blend)` | scale LE radius with blending | XFOIL GDES `LERA` |
| `deflect_flap(x_hinge, y_hinge, δ)` | geometric flap rotation with gap/overlap handling | XFOIL GDES `FLAP` |
| `move_control_point(i, Δ)` | for CST/B-spline/PARSEC definitions | §2.3 |
| `smooth(region)` | curvature smoothing in a marked region | — (AeroForge construction, stated) |
| `derotate`, `normalise`, `rotate(deg)`, `scale`, `translate` | as XFOIL GDES `DERO`, `UNIT`, `ADEG`, `SCAL`, `TRAN` | xfoil_doc |

Constraints are declared on the definition and enforced at edit time (an edit that violates a
hard constraint is rejected with the violated constraint named) and in optimisation (§6):
max t/c and its x; t/c at given x (spar depth); camber and its x; TE gap and TE angle; LE radius;
cross-section area; closure.

### 2.5 Geometric checks (always computed by `airfoil.geometry`)
| Check | Rule | Severity |
|---|---|---|
| self-intersection / negative thickness | segment intersection test; `t(x) < 0` anywhere | error |
| non-monotonic surface away from the nose | x must be monotonic on each surface beyond the nose region (feat/geometry rule) | error |
| panel corner angles | max corner angle between adjacent segments; XFOIL's `CANG`/`CADD` list and refine corners above a threshold (xfoil_doc: 10° tolerance, adjustable) | warning above 10° (configurable) |
| curvature reversals | count sign changes of curvature on each surface outside designed reflex regions | warning (wiggles) |
| tiny panels / far from origin / too thin | xfoil_doc lists these as round-off risks giving a "ragged" Cp | warning |
| TE gap, TE angle, LE radius | reported values; open TE flagged for solvers that need a closed TE (meshers) | info |
| blunt TE topology | Construct2D recommends an O-grid for a blunt TE (probe A.4 log) | info for CFD |

### 2.6 Derived properties
t/c max and x, camber max and x, area, LE radius (osculating circle of the spline at the LE),
TE angle and gap, thickness at user stations, section moments of area (XFOIL GDES `BEND` lists
structural properties; implemented independently with the polygon formulas already used for
area), all with the numerical-error estimate from resampling-density refinement (the existing
feat/geometry approach).

## 3. Databases and licences

Licence evidence was read from primary sources on 2026-12-10 (pages fetched as text, `LICENSE`
files read through the GitHub API, source headers read as text). **Nothing was downloaded and
executed.** Where only a secondary source or an archive capture could be reached, the table says
so. The compatibility statements are engineering readings of the licence texts for the project's
GPL-3.0-or-later distribution, **not legal advice**; items marked *Maintainer decision* need a
maintainer decision.

### 3.1 Policy
1. AeroForge generates the analytic families (§2.3) locally. These are the built-in catalogue.
2. AeroForge does not bundle or commit third-party airfoil coordinates or test data unless the
   source's own terms, read at the source, permit redistribution. None of the coordinate
   databases below meets that test today.
3. Third-party coordinates arrive only through a user-initiated **fetch**. Each fetched file gets
   a provenance record (§3.3). The UI and CLI show the source's own credit and terms link next to
   any fetched airfoil.
4. Validation data (§7) comes from US-government reports (public use permitted per NTRS record)
   and the CC0 TMR repository, or from other sources only once the maintainer approves their terms
   under §3.2 (UIUC LSAT, S809: §12 questions 3–4). Test fixtures store the **digitised numbers with their citation**,
   never the report PDFs.
5. AeroSandbox's bundled UIUC-derived `.dat` files (2 174 files in the repo; already in the locked
   environment) are **not used** by AeroForge code paths. `licenses/data-and-models.md` keeps that
   row as needs-review, and an import-lint test (T22-04) forbids `asb.Airfoil(name)` lookups
   outside oracle tests.

### 3.2 Database and dataset verdicts
| Source | Terms found (primary evidence) | Verdict |
|---|---|---|
| **UIUC Airfoil Coordinates Database** (Selig; ≈ 1 600+ airfoils; `coord_seligFmt.zip`, page "Last updated 2/23/2026") [UIUC-ADS] | **No licence** on `coord_database.html`, `ads.html`, `ads_faq.html`, in the files, or inside the zip listing (1 673 `.dat` entries). Only a site footer "© 1994 - 2026 UIUC Applied Aerodynamics Group". The GPL wording on `ads.html` refers to **XFOIL**, not to the coordinates. Wayback captures 2003–2020 show the same. The collection merges contributed files (e.g. Lednicer) from many original sources. | **Do not bundle.** On-demand fetch of individual files by the user, with attribution to UIUC/Selig and to the original source named in the file header. Asking Selig for written redistribution terms is an open question (§12). |
| **UIUC Low-Speed Airfoil Tests (LSAT) data**, vols 1–6 [UIUC-LSAT] | `pd.html`: "The airfoil performance data is copyrighted, and restrictions are placed on its use… must conspicuously state that it was produced under the UIUC Low-Speed Airfoil Test program". A copy of the licence, the copyright notice and `manifest.html` must accompany each distribution. `pd/pub/lsat/GPL.TXT`: "distributed under the GNU GENERAL PUBLIC LICENSE below… Michael Selig, July 14, 1995", followed by GPL **v2** text with **no "or later"**. | Usable as **separate data files** with `GPL.TXT`, the notice, the manifest and the credit. Not merged into code. GPL-2.0-only data next to GPL-3.0-or-later code is treated as mere aggregation (maintainer to confirm, §12). Initially fetch-on-demand like the coordinates. |
| **Airfoil Tools** (airfoiltools.com) [AT] | Footer of the airfoil pages: "No content or images on this web site should be reproduced without permission." No terms page exists, only a privacy page. | **Do not use as a data source.** Cross-reference in the capability survey only. Its data derives from UIUC and others, so the originals are used instead. |
| **NASA/NACA reports via NTRS** (R460, R537, R824, R492, TM X-3069, TM X-3284, TM-4741, TM-4074, TM-4062, TP-1861, …) | [NTRS-TERMS] `sti.nasa.gov/disclaimers`: US-government works "are not protected by copyright in the U.S. (17 U.S.C. §105)", with copyright status per record in the metadata. Records checked via `ntrs.nasa.gov/api/citations/<id>` show `GOV_PUBLIC_USE_PERMITTED` (Ladson 19880019495, McCroskey 19880002254, R824 19930090976, and the records listed in App. A.5). | **Usable** for formulas, ordinates and digitised data with citation. Check every new record's copyright field, because contractor or grantee reports can be copyrighted. No NASA endorsement implied. |
| **NASA Turbulence Modeling Resource** (moved to tmbwg.github.io/turbmodels) [TMR] | NASA page (updated 2026-05-19): "The website for the Turbulence Modeling Resource has moved!" Repository `TMBWG/turbmodels` licence: **CC0-1.0** (committed 2025-08-12). | **Usable and bundleable**, with citation as good practice. Third-party experimental data hosted there (e.g. digitised Gregory & O'Reilly) is not relicensed by CC0; each such dataset follows its own row. |
| **SU2 TestCases** grids (probe A.4) | Repository licence LGPL-2.1 (research pass §4.4) | Usable for project-local validation runs. Not committed (size); fetched by the validation task with hashes. |
| **Abbott & von Doenhoff**, *Theory of Wing Sections* (Dover) | Copyrighted ("Copyright © 1949, 1959 by Ira H. Abbott and Albert E. von Doenhoff", seen only in a secondary scan; Dover's own page was unreachable, HTTP 429) | **Reference only.** Its data appendices come from NACA R824, which is used instead. |
| **Gregory & O'Reilly**, ARC R&M 3726 (NACA 0012 with roughness) | **Not found.** The Cranfield AERADE record returned HTTP 502. CDPA 1988 s.163(3) [CDPA-163] gives 50-year Crown copyright from commercial publication, but whether that applies has **not been verified**. | **Hold**: cite, don't digitise into fixtures, until rights are established. The TMR-hosted digitisation is subject to the same caveat. |
| **NREL S809** (Somers, NREL/SR-440-6918; OSTI 437668) | Contractor report (Airfoils, Inc.), so probably not a US-government work. NLR (formerly NREL) disclaimer [NLR-DISCLAIMER]: documents "may be subject to U.S. and foreign Copyright Laws"; data terms require the notice in all copies and credit to DOE/NLR/Alliance, plus an indemnity clause. | **Maintainer decision.** Cite and don't bundle the PDF. Digitised values only after the maintainer accepts the data terms (§12). |
| **AeroSandbox `airfoil_database/`** (2 174 `.dat`) | Package is MIT; the data directory has no licence or provenance file and is described as the "UIUC airfoil database". | **needs-review / not-used** (existing row in `licenses/data-and-models.md`). Shipping a dependency's files is not evidence that UIUC permits it. |
| **NeuralFoil weights** | MIT (package `LICENSE.txt`; weights are package data). Training data is not published ("not (yet) uploaded"). | Usable (existing verified row). Training-set provenance remains needs-review for *accuracy* claims only. |

### 3.3 On-demand fetcher (T22-04)
- **Trigger.** Only an explicit user action: GUI "Fetch from UIUC…", `aeroforge airfoil fetch
  uiuc <name>`, `afs.airfoils.fetch(...)`, or MCP `airfoil_fetch` with a confirmation flag.
  Nothing fetches at install time, import time or in CI.
- **Scope.** Individual files only; no bulk mirroring or zip download by default. Requests are
  rate-limited and use a generic User-Agent with no personal data.
- **Storage.** `AEROFORGE_HOME/airfoil-cache/<source>/<sha256>.dat`, outside any project.
  Importing into a project copies the coordinates **as data** together with the provenance record
  below. Exporting a project that contains fetched coordinates warns that third-party terms apply.
- **Provenance record** (`aeroforge.airfoil_source/1`): source id, URL, retrieval time (UTC),
  HTTP `Last-Modified`/ETag, SHA-256, file header line, licence-evidence id (a key into the §3.2
  table, versioned), and the parser's normalisation map (§2.2).
- **Index.** The searchable index is built **only from files the user has fetched**. No
  third-party index is shipped. Analytic families are always available offline.
- **Untrusted input.** Files are parsed as text by the §2.2 importer with size and line limits.
  Never executed; never passed to a shell.

### 3.4 Licence verdicts: solvers, meshers, optimisers
Columns: (a) bundle/redistribute with AeroForge, (b) import or link in-process, (c) call as a
separate program. AeroForge is GPL-3.0-or-later (no additional permissions; see `docs/licensing-compliance.md`).

| Component | Licence (evidence) | (a) | (b) | (c) | Role in this design |
|---|---|---|---|---|---|
| XFOIL 6.99 | GPL-2.0-or-later: `xfoil.f` header "either version 2… or (at your option) any later version"; 28 of 41 `src/*.f` carry it, 13 have no notice; plotlib GNU Library GPL v2-or-later. The web page also lists `xfoil6.996.tgz` (2026-01-01), not inspected. | yes, with source | yes (as GPL-3) | yes | F0/F2 reference, subprocess (existing) |
| NeuralFoil 0.3.3 | MIT (`LICENSE.txt`) | yes | yes | — | F1 screening |
| AeroSandbox 4.2.10 | MIT (code); bundled data see §3.2 | yes | yes | — | wrapper, CST utilities |
| mfoil | MIT, per the author's codes page (Wayback 2025-03-18: "distributed under the open-source MIT license"). The licence check did not find the licence text inside the file. | yes, adding the MIT text | yes | — | F2′ cross-check candidate |
| SU2 v8.6.0 [SU2-8.6.0] | LGPL-2.1-or-later (`LICENSE.md`; `SU2_CFD.cpp` header) | yes | yes | yes | F3 RANS, separate program |
| Construct2D 2.1.4 [CONSTRUCT2D-2.1.4] | GPL-3.0-or-later (`src/main.f90` header; SourceForge lists GPLv3) | yes | yes | yes | structured O/C grids, separate program |
| Gmsh 4.15 | GPL-2.0-or-later with a linking exception (Netgen, METIS, OpenCASCADE, ParaView) — gmsh.info read via Wayback 2026-12-09 | yes | yes (as GPL-3) | yes | later: unstructured/multi-element |
| pyHyp | Apache-2.0 | yes | yes | — | not planned (quasi-2-D strip) |
| OpenFOAM (.org / .com) | GPL-3.0-or-later (Foundation `COPYING`; ESI COPYING via Wayback 2023) | yes | yes | yes | not integrated now (no native macOS/Windows route) |
| DAFoam | GPL-3.0 (`LICENSE.md`, no "or later"; OpenFOAM-derived files are or-later) | — | combination becomes GPL-3.0-only | yes | not planned |
| MSES | Proprietary: "licensed for commercial use by the MIT Technology Licensing Office" | **no** | **no** | only the user's own licensed copy | reference only |
| XFLR5 / flow5 | XFLR5: SourceForge GPLv3, headers GPL-2.0-or-later (via a third-party mirror); flow5 GPL-3.0-or-later | yes | yes | yes | survey only |
| QBlade CE | "intended for non-commercial use and evaluation only" (current); old SourceForge builds GPLv2 | **no** | **no** | user-installed copy only | survey only |
| JavaFoil | **No software licence found**; page: "You may use the data given in this document for your personal use." | **no** | **no** | user-installed copy only | survey only |
| Xoptfoil2 | Top-level MIT, but bundled modified-XFOIL files are GPL-3.0-or-later, so the whole is treated as GPL-3.0-or-later | yes | yes | yes | survey; ideas only |
| Xoptfoil (Prosser) | GPL-3.0 | yes | yes | yes | survey |
| SciPy | BSD-3-Clause | yes | yes | — | base optimisers |
| pymoo | Apache-2.0 (repo now `the-dual-space/pymoo`) | yes | yes | — | optional `optim` extra |
| pycma | BSD-3-Clause (© 2014 Inria) | yes | yes | — | optional `optim` extra |
| Nevergrad | MIT | yes | yes | — | not planned |
| NLopt | LGPL-2.1-or-later by default (luksan code); MIT if built without it | yes | yes | — | not planned |
| pyOptSparse | LGPL-3.0; optional SNOPT/NLPQLP proprietary | yes (open parts) | yes | — | not planned |
| OpenMDAO | Apache-2.0 | yes | yes | — | not planned |
| BoTorch | MIT | yes | yes | — | not planned (heavy PyTorch dependency) |
| scikit-optimize | BSD-3-Clause (archived 2024-02) | yes | yes | — | not planned (unmaintained) |

Unverified items: Construct2D and XFLR5 headers were read through third-party mirrors (the
SourceForge code browser blocked automated access). The Construct2D headers were **re-read
directly** from the 2.1.4 source zip during probe A.4, so that item is closed. ESI OpenFOAM and
gmsh were read through Wayback captures. None of these changes a verdict, and the implementing
task re-reads each from the artefact it builds.

## 4. Solvers and the fidelity ladder

### 4.1 Ladder
| Level | Solver | Method | Integration | Licence (§3.4) | Measured cost (this host, probes) |
|---|---|---|---|---|---|
| F0 | XFOIL inviscid | linear-vorticity panel + Kármán–Tsien | subprocess (existing build) | GPL-2.0-or-later | ms |
| F1 | NeuralFoil 0.3.3 (via AeroSandbox wrapper) | neural surrogate of XFOIL | in-process (existing adapter) | MIT | 41-point polar < 1 ms warm (probe A.3) |
| F2 | **XFOIL 6.99** viscous | panel + two-equation integral BL, envelope e^N, strong VII | subprocess (existing build and adapter) | GPL-2.0-or-later | 0.7 s for a 53-point 0–26° sweep (probe A.2) |
| F2′ | mfoil (candidate) | XFOIL-like VII re-implementation in Python | in-process, as an **independent cross-check** of XFOIL | §3.4 | not measured |
| F3 | **SU2 8.6.0** RANS (SA, SST; LM and SA-BCM transition), Euler | finite-volume | subprocess, project-local build | LGPL-2.1-or-later measured 0.7–7 min to cl within 10⁻⁵ and 2–8 min to full convergence on 3.6k–57k-cell grids, serial, on a loaded host (probe A.4); indications, not cost-model data |
| — | OpenFOAM | finite-volume toolbox | not integrated now (§4.4.5) | GPL-3.0-or-later | — |
| — | MSES | Euler + integral BL, multi-element, transonic | reference only: "licensed for commercial use by the MIT Technology Licensing Office" (MSES page) | proprietary | — |

**Recommendation:** integrate in this order — (1) XFOIL adapter v2 and NeuralFoil v2
(both exist; the work is outputs, states and uncertainty); (2) SU2 SA via TMR grids for
validation and Construct2D grids for user airfoils; (3) SU2 SST and SU2 transition (LM with
SST, SA-BCM); (4) SU2 Euler for transonic sections. mfoil as cross-check (MIT per the author's page,
§3.4; the implementing task re-reads the terms from the file it vendors). OpenFOAM only via the remote-worker backend later, if ever.

### 4.2 XFOIL 6.99
- **Applicable regime** (xfoil_doc): "subsonic isolated airfoils"; viscous analysis with
  "forced or free transition", "transitional separation bubble(s)", "limited trailing edge
  separation", "lift and drag predictions just beyond CLmax"; Kármán–Tsien compressibility
  "all the way to sonic conditions", trustworthy while the maximum local Mach number ≤ 1.05.
  The e^N model applies only where Tollmien–Schlichting growth dominates (not crossflow,
  attachment-line or bypass transition). version_notes 6.4 claims "reasonable answers for chord
  Reynolds numbers down to about 1000" for reasonably thin airfoils [XF]; AeroForge's
  validated range is set by §7, not by that claim.
- **Failure modes** (xfoil_doc "Caveats"): massive separation (thickness, flap, α), inherently
  unsteady flow, poor resolution of the LE pressure spike or of bubbles, Reynolds number too low;
  for QDES, re-entrant shapes; round-off problems from tiny panels, distant airfoils, very thin
  airfoils. Observable signals: `VISCAL:  Convergence failed` (point not added to the polar),
  `MRCHDU: Convergence failed at … side …` (local BL march failures, also inside converged
  points), `CPCALC: Local speed too large. Compressibility corrections invalid.`,
  "Supersonic freestream not allowed", type-2 Mach limiting messages. Convergence depends on the
  sweep path (xfoil_doc recommends gradual α changes and `INIT` after a blow-up).
- **Outputs used**: polar file (α, cl, cd, cdp, cm, top/bottom xtr and transition panel index),
  `CPWR` (x, Cp), `DUMP` (12/8 columns, §5.5), VPLO `N` and `CT` dumps, `CPMN`/`CINC` (Cp_min),
  `HINC` (hinge moment), `BEND` (section properties, for cross-checking §2.6).
- **Inverse design**: MDES is the full-inverse (complex-mapping, "allows multi-point design"),
  QDES the mixed-inverse ("relatively strict geometry control over parts of the airfoil")
  (xfoil_doc). Both are cursor-driven; MDES has a `READ` of a V/V∞-vs-s file (source `xmdes.f`,
  `GETVOV`), which crashed with SIGSEGV in the headless build (probe A.2). Scripted inverse
  design is therefore an experimental item behind a spike (T22-07).
- **Uncertainty**: numerical — paneling triple (80/160/320 nodes) Richardson estimate, already
  measured in cross-validation-aero §2.3 (cl ≤ 5e-4, cd ≤ 0.7 %, cm ≤ 2e-4 between 160 and 320
  nodes, attached range); model-form — validation cells (§7). Current evidence (verify/avl-xfoil
  §5.3, NACA 0012, M 0.15, free transition, Ncrit 9 untuned): cl_α +3.6 … +10.1 %, cd_min
  −16 … −22 % (consistent with elevated tunnel turbulence in TM-4074), cl_max +5.5 … +17.1 %
  with the peak 1.2–2.2° late at Re ≥ 1.2×10⁷. These become the first cells of the XFOIL
  manifest (closing defect D4).

### 4.3 NeuralFoil 0.3.3
- **Training domain** (research pass, paper arXiv:2503.16323 §3.5 and the training-data
  generator): α sampled around ±15° with noise (converged subset spans −27.9° … +28.6°),
  Re = 10^(5.5 + 1.5·N(0,1)) (abstract: "Reynolds numbers from 10² to 10¹⁰"), Ncrit ~ U(0, 18),
  free transition with probability 0.8, **Mach 0** ("No mach parameter in this version", source
  comment). 7.9 M samples, 56 % converged in XFOIL. Geometry enters as an 8+8 CST fit plus LE
  modification and TE thickness (18 parameters) — fine detail beyond that is lost (adapter note).
- **`analysis_confidence`**: trained on whether XFOIL converged for those inputs, with the logit
  penalised by the squared Mahalanobis distance from the training distribution (paper §3.4,
  source comment). It is a **convergence-likelihood and novelty** score, not an accuracy
  estimate. Probe A.3: 0.39 at Re 10³, 0.99 at 10⁴, 0.94 at 10⁸ (NACA 2412, α 5°), so it does not
  flag the low-Re regime where XFOIL itself is least reliable. AeroForge uses it only as a
  trigger for `unvalidated` (below the threshold) and never as an error bar.
- **Accuracy vs XFOIL** (README, test-set MAE): xxsmall cl 0.040, ln cd 0.078, cm 0.007;
  large cl 0.016, ln cd 0.030, cm 0.003; xxxlarge cl 0.012, ln cd 0.020, cm 0.002. These are
  *surrogate* errors; the model-form uncertainty of a NeuralFoil result relative to the real flow
  is (surrogate error) ⊕ (XFOIL's model-form uncertainty in that cell), and §7 measures it
  directly against experiment as well.
- **Compressibility**: none in the network; AeroSandbox applies a Laitone correction to lift and
  moment and empirical critical-Mach/drag-rise fits (README; paper §3.4.1). The adapter keeps
  M ≤ 0.3 as its verified domain (feat/adapters-aero manifest).
- **Outputs**: cl, cd, cm, top/bottom xtr, confidence, θ, H, Ue/V∞ at 32 stations per side
  (probe A.3).
- **Role**: screening, interactive previews and optimisation inner loops. A NeuralFoil-only
  result is always labelled "surrogate (NeuralFoil)" and the UI offers the XFOIL run.

### 4.4 Higher fidelity: SU2 (recommended), meshing, OpenFOAM
**4.4.1 SU2 capabilities** (SU2 docs, research pass): RANS with SA (`SA_OPTIONS`: default is
SA-noft2, plus WITHFT2, NEGATIVE, EDWARDS, ROTATION, COMPRESSIBILITY, QCR2000, BCM) and SST
(V2003m default, V1994m and others; "only the m forms"); transition with `KIND_TRANS_MODEL= LM`
(with SST or SA) and the SA-BCM option ("SA-BCM intermittency output is zero", so it cannot
locate transition; "LM has no discrete adjoint"); Euler; compressible and incompressible
solvers; native `.su2` and CGNS meshes ("for 2D simulations … a truly 2D mesh"). Licence:
LGPL-2.1, headers "either version 2.1 of the License, or (at your option) any later version"
(read in `SU2_CFD/src/SU2_CFD.cpp` of the v8.6.0 checkout; `LICENSE.md` is the LGPL-2.1 text).
Run as a separate program through files: no linking.

**4.4.2 Project-local build — measured.** v8.6.0 (tag commit 7048fd3) cloned with `--depth 1` into
`.tools/probe/su2/src`; only the two header-only submodules the serial build needs (Eigen at
d71c30c, MEL at 46205ab) were initialised at their pinned commits. SU2's `preconfigure.py` and
`meson.py` were **read, not run**: the meson build refuses to configure without the
`su2preconfig.timestamp` that `preconfigure.py` writes after initialising submodules, so the probe
initialised the submodules itself and created the file. Meson 1.9.1 came from a scratch
virtual environment, ninja 1.13.2 from Homebrew (already present). Configure:
`-Dwith-mpi=disabled -Dwith-omp=false --buildtype=release`. **Build + install: 52 s wall,
349 s CPU, `ninja -j 8`**, host load 5–13 from other agents; install tree 52 MB (SU2_CFD 15.8 MB),
build tree 126 MB, source 136 MB. Bundled CGNS and TecIO built without extra system libraries;
only zlib was found from the system. A `scripts/build_su2.sh` can therefore follow the
`build_xfoil.sh` pattern: pinned source archive hash, fresh extract, no execution of shipped
scripts, project-local meson/ninja (from the `uv` dev group, or SU2's own pinned submodules after
review). Linux is expected to work the same way (SU2 publishes `linux64` release assets; a Linux build was
not run here); **Windows**: SU2 documents
a MinGW-w64 (+ MS-MPI) build and publishes `win64-*` release assets — not tested here, so
Windows support is an open item, not a claim (Windows, macOS and Linux are all targeted, and untested platforms are never claimed).

**4.4.3 Meshing.**
| Option | Licence | Fit | Probe |
|---|---|---|---|
| **Construct2D 2.1.4** | GPL-3.0-or-later (every source header read; includes XFOIL paneling code modified by its author, GPL); `license/gpl.txt` | true-2-D structured O- and C-grids, hyperbolic and elliptic, y⁺-based wall spacing, Plot3D + boundary-map output | compiled from source with gfortran in **6 s** (warnings only; the zip's prebuilt Linux/Windows binaries were not run); NACA 2412 (200 points from XFOIL) → 250 × 100 O-grid in **0.18 s**, first-cell height 1.04×10⁻⁵ c, max skew 17.3° |
| NASA TMR NACA 0012 grids | US-government site; terms in §3 | validation only (5 nested 2-D grids, 113×33 … 1793×513; also a separate 7-level verification family) | SU2-format copies of the 113×33 … 897×257 validation grids from the SU2 TestCases repository (LGPL-2.1) used for probe A.4 |
| Gmsh | GPL-2.0-or-later with exception (§3.4) | unstructured/hybrid; writes `.su2`, Plot3D, CGNS (research pass, source `DefaultOptions.h`); repository has NACA 0012/2412 example `.geo` files | not run — candidate for multi-element and unstructured cases later |
| pyHyp | §3.4 | hyperbolic extrusion of surface meshes; its NACA 0012 example is a one-cell-span 3-D strip (quasi-2-D) | not suitable for SU2's true-2-D requirement without extra work |
| in-house generator | — | possible later; not needed while Construct2D works | — |

Recommendation: **Construct2D as a project-local subprocess** (same pattern as XFOIL; ~0.2 s per
grid), with an in-house Plot3D → SU2 converter (the probe's converter is 50 lines: drops the
duplicated O-grid seam column, orients cells counter-clockwise, writes `airfoil` and `farfield`
markers; 24 651 cells, no negative areas). Construct2D's **defaults are not acceptable**: its
far field came out at 12–13.6 chords, and the SU2 result on that grid (probe A.4: NACA 2412,
SA fully turbulent, Re 3×10⁶, M 0.15, α 4°: cl 0.639, cd 0.01338) differs from XFOIL tripped at
1–5 % chord (cl 0.683–0.687, cd 0.0098–0.0103) by −6 % in cl and +30–37 % in cd. This is not a
validation of either code; it shows that the mesh node must enforce a large far field (TMR uses
≈ 500 c), wall spacing for y⁺ ≲ 1, and a grid triplet before a result can be `validated`.

**4.4.4 Measured run cost** (probe A.4; serial SU2, SA-noft2, NACA 0012, M 0.15, Re 6×10⁶,
α 10°, adaptive CFL 10 → 1000, target ρ-residual 10⁻¹¹; four runs **concurrently** on a host with
load 11–13 from other work, so these are upper-bound indications, not cost-model data):

| Grid (cells) | s/iter | iterations to cl within 10⁻⁵ (final) | wall to that point | full run | peak RSS | cl | cd |
|---|---|---|---|---|---|---|---|
| 113×33 (3 584) | 0.009 | 4 361 | ≈ 39 s | 15 000 cap, residual floor 10⁻¹⁰·⁵⁵, 136 s | 31 MB | 1.0051 | 0.03609 |
| 225×65 (14 336) | 0.042 | 7 591 | ≈ 316 s | 10⁻¹¹ at 10 254 it., 434 s | 89 MB | 1.0805 | 0.01754 |
| 449×129 (57 344) | 0.178 | 2 202 | ≈ 393 s | 10⁻¹¹ at 2 681 it., 485 s | 320 MB | 1.0964 | 0.01343 |
| 897×257 (229 376) | 0.62 (0.71 while the other three ran) | 3 281 | ≈ 2 031 s | 10⁻¹¹ at 3 311 it., 2 072 s | 1.24×10⁹ B | 1.0966 | 0.01256 |

For reference, TMR's SA results on the 897×257 grid are cl 1.0909 (CFL3D) and 1.0983 (FUN3D),
cd 0.01231 and 0.01242; seven SA codes agreed to "max 1% difference in lift, 4% difference in
drag" (TMR validation page). SU2's default SA variant is SA-noft2, which must be reconciled with
the TMR model definition by the implementing task before a code-to-code tolerance is asserted.
A first attempt at fixed CFL 1000 (the SU2 regression-test setting, which restarts from a
converged solution) **limit-cycled** on the 113×33 grid from a cold start (cl 0.67–1.01, residual
stalled at 10⁻⁵ after 12 475 iterations): the adapter must start with CFL ramping and must treat
a stalled residual with oscillating forces as `failed`, not as converged.

**4.4.5 OpenFOAM.** GPL-3.0-or-later; ESI v2606 and Foundation v14 (2026). Official routes on
macOS and Windows are Docker, WSL or Multipass (plus MinGW cross-compilation for ESI) — no native
build path comparable to SU2's (research pass, openfoam.com/download, openfoam.org/download).
`kOmegaSSTLM` exists; the `airFoil2D` tutorial is incompressible SA. Given AeroForge's cross-platform
policy (Windows, macOS and Linux; nothing mandatory beyond CPU and free software) and that SU2 already covers RANS,
transition and Euler for 2-D sections, OpenFOAM is **not integrated now**; it remains possible
as a remote-worker backend.

**4.4.6 Published validation cases for the CFD route.** NASA TMR NACA 0012 validation and
verification cases (now at https://tmbwg.github.io/turbmodels/, relocated 2026-02-24 per the site's news as read by the solver research pass [TMR]): §7.1.
SU2 tutorials and V&V pages provide transition cases (T3A/T3B flat plates, NLF(1)-0416, E387 with
LM) whose experimental sources must be traced to public primary reports before use (§7.3).

### 4.5 Uncertainty reporting, by solver
| Solver | Numerical error estimate | Model-form uncertainty | `unvalidated` when |
|---|---|---|---|
| NeuralFoil | none (deterministic surrogate); surrogate error vs XFOIL from README MAE (stated, not ours) | measured vs experiment per cell (§7) | outside cells; confidence < threshold; outside shipped input distribution; M > 0.3 |
| XFOIL | paneling triple Richardson; hysteresis spread; type-2/3 iteration residual | measured per cell (§7), first cells from verify/avl-xfoil §5.3 | outside cells; regime tags `post-stall`, `transonic`, `laminar-bubble dominated` beyond the cell; any `converged_with_warnings` widens the numerical error |
| SU2 | grid triplet Richardson (observed order in [0.5, 4]) + iterative error (last-N force band) | TMR code-to-code band and experiment cells (§7) | no grid triplet; far field < policy; y⁺ > policy; regime outside cells |

## 5. Analyses

Every analysis is an `AnalysisNode` type (ARCHITECTURE §3) with a pydantic settings model and a
typed output whose numeric leaves carry units and an `Accuracy` record (feat/service
`graph/node.py`: `numerical_error`, `model_uncertainty`, `validity`, `validity_basis`). Solver
choice is a node setting resolved through the solver registry; the node never hard-codes a solver.

### 5.1 Node types

| Node type | Reads | Output (per point unless noted) | Solvers |
|---|---|---|---|
| `airfoil.geometry` | `/airfoils/{id}` | coordinates (Selig order), derived properties (§2.6), check report | native |
| `airfoil.polar` | geometry + `/conditions/{set}` | α, cl, cd, cdp, cdf, cm_c/4, xtr_u, xtr_l, convergence state, per-output `Accuracy` | neuralfoil, xfoil, su2 |
| `airfoil.sweep` | geometry + condition grid | polars over a Cartesian or listed grid of (Re, M, Ncrit, xtr, α or cl) | as polar |
| `airfoil.cp` | geometry + one condition | x, y, Cp (and Cp_inviscid for VII), Cp*, M_local_max | xfoil, su2 |
| `airfoil.boundary_layer` | geometry + one condition | per surface/wake station: s, x, Ue/V∞, δ*, θ, H, H*, Cf, N (amplification), Cτ (and equilibrium Cτ), Re_θ; transition and separation locations | xfoil (full), neuralfoil (θ, H, Ue at 32 stations), su2 (Cf, Cp; integral quantities post-processed) |
| `airfoil.characteristics` | a polar | α_L0, cl_α, cm_ac, x_ac, cd_min, cl at cd_min, (cl/cd)_max, cl_max, α_stall, drag bucket bounds; each with the fit range used | native post-processing |
| `airfoil.compare` | several polars/characteristics | aligned tables and differences with combined uncertainty | native |
| `airfoil.experiment_overlay` | a polar + benchmark case ids | solver − experiment errors per point, inside/outside the combined band | native + benchmark DB |
| `airfoil.inverse` | geometry + target speed distribution | new geometry (as a derived airfoil definition, draft) | xfoil MDES (after the spike in T22-07) |
| `airfoil.optimise` | §6 | Pareto set or optimum + verification record | §6 |
| `airfoil.section_polar_table` | polars over Re (and M) | `aeroforge.section_polar/1` document (§8.3) | native |

### 5.2 Polars and sweep types
The XFOIL/XFLR5 polar taxonomy (§1) is kept, with SI names:

- **Type 1 (fixed Re, fixed M)** — the default α sweep.
- **Type 2 (fixed M·√cl and Re·√cl)** — "an aircraft in level flight at a given altitude
  undergoing trim speed changes … the most useful airfoil polar form for determining a drag polar
  for an aircraft at 1-g" (xfoil_doc, "Re, Mach dependence", `TYPE` command). The solver runs at
  Re = (Re√cl)/√cl and M = (M√cl)/√cl. XFOIL implements types 2 and 3 natively; the NeuralFoil and
  SU2 drivers solve for them by fixed-point iteration on cl and report the iteration residual as
  a numerical error. xfoil_doc's `M√cl` and `Re√cl` relations from W/S, p, ρ, μ and AR are offered
  as a calculator.
- **Type 3 (fixed M and Re·cl)** — "a wing of rubber chord with a given lift at a given speed"
  (same section). xfoil_doc warns that types 2 and 3 must not let cl go negative, nor (type 2,
  M > 0) let the implied Mach number exceed one; the drivers refuse such points as `not_run`.
- **Re sweep at fixed α or fixed cl.**
- **cl-specified points** (XFOIL `CL`/`CSEQ`), needed for design-point work and the AVL CDCL fit.

Sweep order is part of the result. Viscous–inviscid codes are path-dependent near stall, so
every viscous α sweep runs outward from α_L0 on both branches (the existing XFOIL adapter does
this) and, near stall, **also downward from the highest converged α**. If the up and down
branches differ by more than the numerical error the points are flagged `hysteresis` (§9.1);
neither branch is discarded.

### 5.3 Operating conditions
A condition set is a named list or grid of `(Re, M, Ncrit or Tu, xtr_upper, xtr_lower, α | cl)`.

- **Reynolds number** from (V, c, altitude, ISA±ΔT) is computed by the existing atmosphere crate
  (US76 + Sutherland viscosity, [US76]); the user may also give Re directly.
- **Mach and compressibility.** XFOIL applies the Kármán–Tsien correction to the panel solution:
  `Cp = Cp_inc / (β + M²/(1+β)·Cp_inc/2)`, `β = √(1−M²)` (XFOIL 6.99 `src/xfoil.f`, subroutine
  `CPCALC`, read 2026-12-10) and computes the sonic pressure coefficient
  `Cp* = 2/(γM²)·[((1 + (γ−1)M²/2)/(1 + (γ−1)/2))^(γ/(γ−1)) − 1]` (same file, `COMSET`). xfoil_doc
  states the correction is good "all the way to sonic conditions", degrades rapidly once the
  flow is supersonic, and gives the rule of thumb that results are trustworthy if the maximum
  local Mach number does not exceed 1.05 (§4.2). AeroForge therefore computes `M_local_max` from
  the converged Cp with the isentropic relation and classifies each point (§9.2):
  `subcritical` (Cp_min > Cp*), `supercritical-weak` (M_local_max ≤ 1.05: XFOIL result kept,
  flagged), `transonic` (> 1.05: XFOIL result marked `unvalidated`, escalation to SU2 Euler/RANS
  recommended). XFOIL's own message "CPCALC: Local speed too large. Compressibility corrections
  invalid." makes a point `failed` regardless.
- **Transition.** `Ncrit` is entered directly or derived from a freestream turbulence level.
  XFOIL's table of typical Ncrit values (sailplane 12–14, motorglider 11–13, clean tunnel 10–12,
  average tunnel 9, dirty tunnel 4–8; xfoil_doc "Transition criterion") is shown as guidance.
  For the Tu ↔ Ncrit conversion AeroForge uses the relation XFOIL itself prints in VPAR,
  `Tu[%] = 100·exp(−(Ncrit + 8.43)/2.4)` (XFOIL 6.99 `src/xoper.f` lines 2506–2507), i.e.
  `Ncrit = −8.43 − 2.4 ln(Tu[%]/100)`, labelled as "XFOIL's correlation"; it is commonly
  attributed to Mack, whose paper was not read, so the attribution is not made. Forced
  transition uses `xtr_upper/xtr_lower`; the UI warns when a trip lies upstream of the stagnation
  point (probe A.2: XFOIL then ignores it and reports free transition on that side).
- **Bypass, crossflow and attachment-line transition** are outside the e^N model (xfoil_doc lists
  them); the regime classifier cannot detect them, so the condition editor states the limit and
  offers trips.

### 5.4 Pressure distributions
`airfoil.cp` returns surface Cp with Cp* drawn when M > 0, the inviscid Cp of the same geometry
(for VII codes), and the stagnation and transition points. XFOIL's `CPWR` file (x, Cp) is used
for XFOIL (probe A.2); SU2 surface CSV (coordinates, pressure, skin friction) for SU2 (probe A.4).
Several Cp curves (airfoils, conditions or solvers) overlay on one chord axis; experimental
pressure data overlay when a benchmark case has them (none in the current database).

### 5.5 Boundary-layer analysis
XFOIL exposes two outputs (probe A.2, XFOIL 6.99 as built by `scripts/build_xfoil.sh`):

- OPER `DUMP`: the header lists 14 columns (`s x y Ue/Vinf Dstar Theta Cf H H* P m K tau Di`),
  but surface rows carry **12** values and wake rows **8** (probe). The 6.99 source explains it:
  the write statement emits `S, X, Y, UE, DS, TH, CF, HK, HS, TH·UE², DS·UE, TS·UE³` with the τ and
  dissipation terms commented out, and the "H" column is the **kinematic** shape parameter Hk
  (`src/xoper.f` lines 1938–1996). The parser keys on the row count, not the header, labels
  column 8 `Hk`, and records τ and Di as *not available* from DUMP. Cf is normalised by the
  freestream dynamic pressure (xfoil_doc).
- VPLO `N` + `DUMP f` writes the amplification ratio N(x) per surface; VPLO `CT` + `DUMP f`
  writes Cτ (with a second column, read in the probe but not yet identified from the source; the
  implementing task identifies it from `blplot.f` before exposing it).

Derived BL quantities: transition location (first station where N ≥ Ncrit, cross-checked against
the polar's xtr), laminar-separation and reattachment (Cf sign change), bubble length, turbulent
separation, H at the trailing edge. XFOIL's own resolution rule of thumb is turned into a numerical
check: after transition, Hk should not fall by more than 1.0 per point and Ue/V∞ should not change
by more than 0.05 per point, otherwise "there may be significant numerical errors in the drag"
(xfoil_doc "Panel density requirements"). Points failing it are flagged `under-resolved bubble`
and re-run at 1.5× and 2× panel density, which also feeds the numerical-error estimate.

NeuralFoil returns θ, H and Ue/V∞ at 32 stations per side (probe A.3: 6 groups × 32 keys) with no
Cf, N or δ* — the BL view labels those as unavailable for NeuralFoil rather than deriving them.
SU2 gives Cf and Cp on the wall; integral quantities from the RANS field are a later extension.

### 5.6 Multi-airfoil comparison
`airfoil.compare` aligns polars on a common abscissa (α, cl or Re) by interpolation inside the
converged range only (never across a failed point) and reports differences with the root-sum
of the two numerical errors and **without** model-form uncertainty when both results come from
the same solver (shared model-form error largely cancels for ranking — stated on the plot), and
with it when solvers differ. Geometry comparison (thickness, camber, curvature, Δy) shares the
view.

### 5.7 Experimental overlay with uncertainty bands
Experimental points come from `validation/benchmarks/cases` (feat/benchmarks, PR #32) and from
user-imported experimental files (stored as `experimental_data` provenance, with a mandatory
source citation and stated measurement uncertainty, or flagged "uncertainty not stated").
The plot shows: solver curve with ±(numerical error + model-form uncertainty) band; experiment
with its stated uncertainty bars; and per-point error = solver − experiment, inside/outside the
combined band. Wind-tunnel corrections are not re-applied: the case file states which
corrections the source applied (as the benchmark schema already does).

## 6. Optimisation

### 6.1 Parametrisation
| Parametrisation | Use | Why |
|---|---|---|
| **CST/Kulfan**, 6–12 weights per side + LE-modification and TE-thickness terms (§2.3) | default for shape optimisation | smooth by construction; NeuralFoil's own input is an 8+8 CST fit (adapter limitation note, feat/adapters-aero), so NeuralFoil screening sees exactly the design variables; analytic thickness/camber constraints |
| **Perturbation of a seed airfoil** (CST of the difference, or Hicks–Henne-type bumps if a primary source is verified) | redesign of an existing section | keeps the seed exactly at zero design vector |
| **B-spline control points** | user-driven interactive design and local edits | local support |
| **PARSEC** | low-dimensional studies with geometric meaning | 11 interpretable parameters |
| NACA family parameters | catalogue studies (e.g. best 4-digit for a cl range) | discrete-continuous, trivially valid |

### 6.2 Objectives and constraints
Objectives are functions of `airfoil.polar` outputs at named design points: min cd at cl
(single or weighted multi-point), max (cl/cd), max cl^{3/2}/cd (endurance), max cl_max, min
|cm| at design cl, max drag-bucket width, or a user expression over named outputs (parsed by a
safe expression evaluator — no `eval`). Constraints: geometric (§2.5: t/c at stations, max t/c,
area, LE radius, TE angle and gap, curvature-reversal count, no self-intersection) and
aerodynamic (cm bound, cl_max ≥, α at design cl in a range, transition location ≥ x for laminar
designs, `M_local_max` ≤ 1.0 for subcritical designs).

### 6.3 Optimisers (open-source; licence verdicts in §3.4)
- **SciPy** `minimize` (SLSQP, trust-constr, COBYQA where available) and
  `differential_evolution` — already a base dependency; optimisation in AeroForge
  uses SciPy and excludes CasADi `nlpsol`/`Opti` so no GPL-incompatible CasADi plugins load.
- **pymoo** (NSGA-II/III) for multi-objective Pareto fronts and **pycma** (CMA-ES) for
  noisy/multimodal single-objective problems — optional `optim` extra, pure Python; §3.4 records
  Apache-2.0 (pymoo) and BSD-3-Clause (pycma), both compatible.
- Gradients: NeuralFoil is differentiable inside AeroSandbox/CasADi, but using that path
  requires the CasADi NLP machinery that AeroForge excludes to stay GPL-3.0-or-later clean; AeroForge uses finite differences on
  NeuralFoil (cheap: probe A.3 measured 41 points in < 1 ms warm) and gradient-free methods on
  XFOIL. SU2 adjoints exist (SU2_CFD_AD, discrete adjoint) but are a later option.

### 6.4 Multi-fidelity strategy
1. **Screen with NeuralFoil** across the design space (population methods; thousands of
   evaluations are cheap). Designs whose points fall outside NeuralFoil's domain or below the
   confidence threshold are penalised, not trusted.
2. **Verify with XFOIL** every candidate that enters the final population/Pareto set and every
   SLSQP iterate after the first, at the same design points, with the paneling refinement triple
   at the final design. The optimiser's reported optimum is the **XFOIL-verified** value; the
   NeuralFoil–XFOIL difference at the optimum is reported.
3. **Correct and continue** if they disagree beyond the NeuralFoil model-form band: an additive
   correction (XFOIL − NeuralFoil, a Gaussian-process or simple local model in the design space)
   is fitted and the optimisation is re-run on the corrected surrogate; iterate until the XFOIL
   value at the new optimum agrees with the corrected prediction within the XFOIL numerical error.
4. **Confirm with SU2** (optional, offered when the optimum's operating points are in regimes
   where XFOIL is `unvalidated`, or when the user requests it): one RANS polar at the design
   points on a grid triplet. Disagreement beyond the combined bands is reported as a finding, not
   averaged away.

### 6.5 Robustness: multi-point and off-design
- Multi-point objectives with weights, and **worst-case** (min–max) formulations over a set of
  conditions (Re range, Ncrit range e.g. 5–11 to cover tunnel-to-flight turbulence, forced vs
  free transition for contamination, ±Δα).
- Off-design checks are always run on the final design: full α sweep at each design Re, a
  roughness case (forced transition near the leading edge), Re ± 30 %, and the hysteresis sweep.
  Results go in the verification record; a design that loses more than the user's stated margin
  is flagged.

### 6.6 Uncertainty and solver-artefact guards
Optimisers exploit errors. The design rules:
- **Report optima with error bars.** The optimum's objective carries numerical error (paneling
  triple) and model-form uncertainty (validation cell of the verifying solver); if the
  improvement over the seed is smaller than the combined uncertainty, the result says
  "improvement not resolved" rather than presenting it as a gain.
- **Convergence-aware objective.** Failed or `converged_with_warnings` points at design
  conditions make the candidate infeasible (never NaN-skipped, never interpolated).
- **Artefact detectors** on every verified candidate: paneling sensitivity (objective change
  between 160 and 320 panels larger than 3× the Richardson estimate → reject); NeuralFoil–XFOIL
  disagreement beyond the band → re-evaluate; curvature-reversal and wiggle checks (§2.5); thin
  TE / cusped-TE checks (XFOIL accuracy degrades with tiny panels, xfoil_doc numerical-roundoff
  list); laminar-bubble-dominated design points (`regime` tag) flagged because e^N/Ncrit
  uncertainty dominates there.
- **Out-of-domain penalty** rather than extrapolation: a candidate outside the verifying
  solver's validated domain is allowed only if the user explicitly accepts `unvalidated`
  results for that study, and the final result is labelled so.
- **Provenance**: optimised airfoils get `provenance.kind = "optimised"` with the study id, the
  verifying solver and the verification record; they enter projects as draft revisions.

## 7. Validation plan

All tolerances in this section are **fixed now, before any of the checks run** (pre-registered
acceptance bounds). If a check fails, the defect is investigated and either fixed or recorded with the
failing value; tolerances are not loosened. Numbers marked *policy* are AeroForge acceptance
thresholds (judgement, with the rationale given), not measurements.

### 7.1 Verification (is the code solving its equations?)
| Item | Reference | Tolerance | Rationale |
|---|---|---|---|
| NACA 6/6A thickness (T22-01) | naca456 / TM X-3069 program output (public domain, project-local oracle build) on identical stations | ≤ 1×10⁻⁶ c max \|Δy\| | same algorithm and ψ/ε data; remaining difference is interpolation detail |
| NACA 6 thickness vs printed tables | R824 tabulated 6-series ordinates | ≤ 5×10⁻⁵ c + ½ unit of the last printed digit | TM X-3069's stated program accuracy 5×10⁻⁵ c; tables are printed in % c |
| NACA 6A near the LE (x/c < 0.05) | same | ≤ 3.5×10⁻⁴ c | TM X-3069's stated 6A accuracy near the LE |
| a-series mean lines | R824 mean-line tables pp. 93–101 | ≤ 1 unit of the last printed digit | closed-form equation (natural log; §2.3 erratum) |
| 4-digit-modified, 16-series, reflexed 5-digit | defining conditions (y(m) = 0.1 t-scaled, slopes, LE radius a₀²/2, curvature continuity at m) and the naca456 oracle | conditions to 1×10⁻¹² (analytic); oracle ≤ 1×10⁻⁶ c | equations, not tables, are the reference (as R-1/R-2) |
| CST | weights → shape → least-squares fit → weights | recovered weights to 1×10⁻¹⁰ | exact representability (analytic) |
| XFOIL adapter states | XFOIL's own per-point log verdicts | exact equality | as E-X1 of verify/avl-xfoil |
| XFOIL BL dump | invariants: θ > 0, δ* > 0, Hk ≥ 1 on the surface, Cf = 0 in the wake, s monotonic | exact | definitions |
| SU2 iterative convergence | force history | last 500 iterations: \|Δcl\| ≤ 1×10⁻⁵·\|cl\|, \|Δcd\| ≤ 1×10⁻⁴·cd (policy) | probe A.4 reached the cl band on all four grids: within 7 min on the three coarser grids, ≈ 34 min on 897×257 (cd band and the 500-iteration window not tracked by the probe) |
| SU2 grid convergence (TMR **verification** case, α 10°) | TMR SA verification band: cl 1.0912–1.0913, cd 0.01221–0.01222, Cm 0.00677–0.00679 (with point vortex) | \|extrapolated − band\| ≤ U_num(SU2) + 1×10⁻⁴ (cl), + 1×10⁻⁵ (cd), + 1×10⁻⁵ (cm) | the existing "tol + u" rule, with tol = 1 unit in the last published digit of the band; U_num from the triplet |
| SU2 code-to-code (TMR **validation** grids, 897×257, α 0/10/15°, SA) | CFL3D cl 1.0909/1.5461, cd 0.00819/0.01231/0.02124; FUN3D cl 1.0983/1.5547, cd 0.00812/0.01242/0.02159 | \|Δcl\| ≤ 1 %, \|Δcd\| ≤ 4 % of the CFL3D value | TMR: seven SA codes within "max 1% difference in lift, 4% difference in drag"; SA variant reconciled first (§4.4.4) |

### 7.2 Validation against experiment — datasets per regime
| Regime | Dataset (public primary source) | Status |
|---|---|---|
| symmetric section, attached → stall, Re 2–19×10⁶, M 0.15, free transition | Ladson NASA TM-4074 Table I [LADSON-TM4074] | in the benchmark DB (feat/benchmarks) |
| same, fixed transition (No. 80 grit at 0.05c) | TM-4074 Table IX | in the DB; **cross-check our transcription against TMR's `CLCD_Ladson_expdata.dat`** (independent second source for the same tables) |
| cambered NACA 4/5-digit, Re 0.1–8.4×10⁶ (effective) | Jacobs & Sherman NACA Report 586 Table I [JACOBS-SHERMAN-R586] | in the DB (usage rules by Re band already encoded) |
| fully turbulent RANS comparison | Ladson tripped data as used by TMR | via TMR file + TM-4074 Table IX |
| NACA 6-series | NACA R824 section-characteristic **plots** (no tables) | candidate: digitisation under the benchmark protocol (≥ 2 calibration ticks per axis, stated uncertainty) |
| low Re (10⁵–5×10⁵), laminar bubbles | McGhee, Walker, Millard, *Experimental results for the Eppler 387 airfoil at low Reynolds numbers in the Langley Low-Turbulence Pressure Tunnel*, NASA TM-4062, 1988 (NTRS 19890001471, `GOV_PUBLIC_USE_PERMITTED`) [MCGHEE-TM4062]; UIUC low-speed tests | candidates: TM-4062 record checked, tables not yet read; UIUC test data subject to §3 |
| natural-laminar-flow sections, transition location | Somers, *Design and Experimental Results for a Natural-Laminar-Flow Airfoil for General Aviation Applications*, NASA TP-1861, 1981 (NTRS 19810015487, `GOV_PUBLIC_USE_PERMITTED`) [SOMERS-TP1861] | candidate; record checked, tables not yet read |
| wind-turbine sections, thick, roughness | NREL S809 (Somers, NREL/SR-440-6918; terms [NLR-DISCLAIMER]) | candidate; §3 licence row |
| transonic | RAE 2822 (AGARD AR-138; no source read for this design) | candidate; **public status of AGARD data not established** — not used until verified |

Candidates enter only through the benchmark protocol (feat/benchmarks): primary PDF hash,
licence evidence, page/table locators, first read + 30 % blind second read + third read of
disagreements.

### 7.3 Model-form uncertainty: generalising the XFOIL-vs-Ladson result
verify/avl-xfoil §5.3 compared XFOIL with TM-4074 against **pre-registered per-quantity
bounds** (|cl_α error| ≤ 10 %, |cd_min error| ≤ 25 %, |cl_max error| ≤ 15 %) and found three
exceedances (D4), but the manifest records neither the errors nor a domain. The generalisation:

1. **Cells.** A validation cell is (solver + settings class, quantity, regime tag §9.2, Re band
   [decades, split at 10⁵, 3×10⁵, 10⁶, 3×10⁶, 10⁷], Mach band [≤ 0.3, 0.3–0.6, > 0.6],
   transition mode [free with Ncrit band, forced], section class [symmetric, cambered,
   laminar-flow, thick > 18 %]). The settings class matters: an XFOIL cell scored at Ncrit 9
   applies only to runs with Ncrit in the cell's band.
2. **Statistic.** For each cell with n scored points: bias, RMS, max |e| and, for n ≥ 20, the
   95th percentile of |e|. The **model-form uncertainty** attached to results is
   `U_mf = max |e|` for 3 ≤ n < 20 and `U_mf = P95(|e|)` for n ≥ 20 (*policy*: conservative for
   small samples; no distributional assumption). Errors are relative for cd and cl_α, absolute
   for cl, cm, α_L0. Measurement uncertainty is **not** subtracted (conservative); it is shown
   alongside. Cells with n < 3 are `unquantified`.
3. **Validity.** A cell is `validated` when its errors satisfy pre-registered acceptance bounds;
   for XFOIL and NeuralFoil the bounds are the E-EXP bounds above plus |α_L0| ≤ 0.5° and
   |cm_ac| ≤ 0.01 (*policy*: R586's estimated uncertainties are ±0.2° and ±0.005 per
   validation/benchmarks, doubled to allow for model-form); for SU2 RANS vs Ladson tripped data
   |cl| ≤ 3 % (α ≤ 10°) and |cd| ≤ 15 % (*policy*: TMR notes drag "greatly affected by
   tripping"). A cell whose errors exceed its bounds keeps its quantified U_mf but is
   `unvalidated`, with the exceedance stated (this is how D4's cl_max at Re ≥ 1.2×10⁷ is carried).
4. **Where it lives.** `validation/benchmarks/score.py` (feat/benchmarks) is extended to XFOIL and
   SU2; its output generates a `validated_cells` table in each adapter manifest, stamped with the
   benchmark DB commit. Nodes look up the cell for each point and fill `Accuracy`.
5. **NeuralFoil** is scored directly against experiment (it is not inherited from XFOIL), and the
   NeuralFoil–XFOIL difference is kept as an independent cross-validation statistic.
6. **Review.** Cells and their bounds are reviewed by someone other than the implementer before
   they set any domain (validation/benchmarks/README rule).

## 8. Integration

### 8.1 Canonical model: airfoil definitions and airfoil projects
Today `Aircraft.airfoils` holds `Airfoil{naca: 4|5 digits} | {coordinates}` plus a free-text
`source` (feat/model-graph `model/aircraft.py`). The workspace needs generators, edits and
provenance, and a project that holds airfoils **without** an aircraft (`Meta.vehicle_class` is
required and class checks demand e.g. a main wing).

Proposal:
1. **`AirfoilDefinition`** (pydantic, schema-versioned) replaces the body of `Airfoil` and is
   shared by both documents:
   ```jsonc
   {
     "generator": {"family": "naca4", "params": {"m": 0.02, "p": 0.4, "t": 0.12}},
        // or naca4_modified | naca5 | naca5_reflexed | naca6 | naca6a | naca16 | cst | parsec |
        //    bspline | coordinates (data: [[x,y],…], Selig order) | derived (parent id)
     "edits": [ {"op": "set_te_gap", "gap": 0.002, "blend": 0.8}, … ],   // ordered, §2.4
     "constraints": [ {"kind": "thickness_min", "x": 0.30, "value": 0.11}, … ],
     "provenance": {
        "kind": "generated | imported | database | derived | optimised | inverse_design",
        "dataset": {"id": "uiuc-coord", "url": "...", "retrieved": "2026-…", "sha256": "...",
                    "licence_record": "licenses/data-and-models.md#…"} | null,
        "parents": [{"project": "…", "revision": "…", "airfoil": "…"}],
        "notes": ""
     }
   }
   ```
   The existing `{naca}` and `{coordinates}` forms migrate losslessly (`naca` 4-digit →
   `naca4`, 5-digit → `naca5`; `coordinates` → `coordinates`; `source` → `provenance.notes`)
   through the model's `migrations.py` mechanism with a `schema_version` bump.
2. **Evaluated coordinates are not stored** for generated airfoils. `airfoil.geometry` evaluates
   generator + edits deterministically; its cache key is the definition slice (ARCHITECTURE §3).
   Imported coordinates are data and are stored verbatim (plus the normalisation record).
3. **Airfoil project document** `aeroforge.airfoil_project/1`:
   `{meta{name, description, sources}, airfoils{id: AirfoilDefinition}, conditions{id: ConditionSet},
   studies{id: Study}, experiments{id: ExperimentRef}}`, where a `Study` is the saved setup of a
   polar/sweep/comparison/optimisation (inputs only; results live in the result store).
   The project store gains a `document_type` in `project.json` (default `aircraft`) and the
   engine is created with that type's `model_loader` (feat/model-graph `Engine._model_dict` already
   accepts a loader), so revisions, approval, diff, provenance and caching are reused unchanged.

### 8.2 Analysis graph and caching
- Cache keys follow ARCHITECTURE §3 unchanged: an XFOIL polar re-runs only when its airfoil's
  definition slice, its condition set, its solver id+version or its settings change.
- Sweeps are decomposed into one node per (airfoil, condition block) so that adding a Reynolds
  number re-runs one block, not the sweep. The block size is a setting (default: one α sweep).
- Paneling (XFOIL `npan`, bunching) and grid level (SU2) are **settings**, so a refinement study
  is three cached nodes plus an `airfoil.numerical_error` node that combines them (Richardson
  with observed order in [0.5, 4], else the last change — the rule already used in
  validation/reports/cross-validation-aero.md §1.2).
- NeuralFoil results are cheap and are cached like any other node; their key includes the model
  size and the NeuralFoil version.
- Provenance: every result records the solver identity, the exact solver input (stdin script /
  config file content hash), the definition hash, and for database airfoils the dataset record.

### 8.3 Vehicle-model integration
**Sections → wing loft.** "Use in aircraft" copies an `AirfoilDefinition` into
`Aircraft.airfoils` as a *draft revision* (ARCHITECTURE §2: AI or tool-proposed changes are
drafts) with `provenance.parents` pointing at the airfoil project and revision. Copy, not live
link: the aircraft's cache keys then depend only on its own document, and a changed airfoil in
the airfoil project never silently changes an approved aircraft. An `airfoil.link_status` check
reports "newer revision available" so the user can re-import deliberately. The loft
(feat/geometry `loft.py`) already consumes `Aircraft.airfoils`; it gains a call to the shared
evaluator for non-NACA generators.

**Polars → vehicle tables.** A new contract `aeroforge.section_polar/1`
(`docs/contracts/section-polar.md`, written in T22-02):
```jsonc
{
  "schema": "aeroforge.section_polar/1",
  "airfoil": {"definition_hash": "…", "name": "…"},
  "axes": {"alpha": [...], "reynolds": [...], "mach": [...]},     // rad, 1, 1
  "transition": {"n_crit": 9.0, "xtr_upper": 1.0, "xtr_lower": 1.0},
  "cl": [...], "cd": [...], "cm": [...],                             // row-major, NaN = failed
  "state": [...],                                                    // §9.1 per point
  "accuracy": {"cl": {"numerical_error": [...], "model_uncertainty": [...],
                      "validity": [...]}, "cd": {...}, "cm": {...}},
  "validity": {"alpha": [lo, hi], "reynolds": [lo, hi], "mach": [lo, hi]},
  "provenance": {"solver": "xfoil", "solver_version": "6.99", "inputs_hash": "…", "notes": "…"}
}
```
Consumers:
- **AVL**: AVL accepts a per-surface or per-section `CDCL CL1 CD1 CL2 CD2 CL3 CD3` profile-drag
  function, parabolic between the three points with rapid increases outside (`avl_doc-AVL350-04242025.txt` as shipped inside the [AVL-3.52] tarball,
  `CDCL` keyword, read 2026-12-10). The AVL adapter (PR #34) gains a translation that fits the
  three points from the section polar at each section's Reynolds number and reports the fit
  residual over the attached range as a model-form addition.
- **AeroSandbox**: its AeroBuildup computes section aerodynamics through NeuralFoil internally;
  AeroSandbox 4.2.10 marks the `CL_function`/`CD_function` airfoil arguments as deprecated
  (`geometry/airfoil/airfoil.py`, read in probe A.3). AeroForge therefore does not inject
  XFOIL polars into AeroSandbox; instead the comparison is made explicit (NeuralFoil-in-ASB vs
  the XFOIL section polar at the same section conditions) and reported.
- **6-DOF tables (`aeroforge.aero_table/1`)**: section polars enter only through a wing-level
  analysis. The proposed `aero.strip_viscous` node combines AVL strip loads (inviscid strip cl,
  already returned by the AVL adapter) with the section polar evaluated at each strip's cl and
  Re to add profile drag and flag strips beyond the section's cl_max (local stall warning). Its
  outputs fill `base.CD` and the stall-related `validity` bounds of the aero table. Strip theory is
  a model-form assumption and is labelled as such; its error enters the benchmark model-form statistics through
  the existing 3-D benchmark cases (Neely TN 1270 wings [NEELY-TN1270], feat/benchmarks).
- **Rotors**: the same section polar feeds the planned blade-element rotor force element (ROADMAP
  M3), with the 360° extension flagged `post-stall model` (§9.2).

### 8.4 Front-end parity (no AI required)
Every capability is one `AeroForgeService` use-case; the HTTP API, MCP tools, CLI and Python API
are thin callers (ARCHITECTURE §6). The table is the acceptance checklist for T22-14:

| Capability | Python (`aeroforge.airfoil`) | CLI (`aeroforge airfoil …`) | MCP tool | GUI |
|---|---|---|---|---|
| create/import/generate | `Airfoil.naca("2412")`, `.cst(...)`, `read_dat(path)` | `new`, `import f.dat`, `generate naca 64-212` | `airfoil_create` (propose tier: draft revision) | Library panel |
| fetch from database | `fetch("uiuc", name)` | `fetch uiuc NAME` | `airfoil_fetch` (needs network permission tier) | Database browser |
| edit (ops, constraints) | `af.edit(op, …)` | `edit ID set-te-gap 0.002` | `propose_change` (existing) | Editor canvas |
| check geometry | `af.check()` | `check ID` | `airfoil_check` (read) | Checks panel |
| polar / sweep / Cp / BL | `polar(af, conditions, solver=)` | `polar ID --re 3e6 --alpha -4:16:0.5 --solver xfoil` | `run_analyses` (existing, execute tier) + `get_results` | Polar, Cp, BL views |
| compare | `compare([...])` | `compare A B` | `airfoil_compare` (read) | Compare view |
| experimental overlay | `overlay(polar, case)` | `overlay ID --case ladson1988…` | `airfoil_overlay` (read) | Polar view toggle |
| optimise | `optimise(problem)` | `optimise STUDY` | `run_analyses` | Optimisation view |
| export (.dat, section polar, AVL CDCL, report) | `export(...)` | `export ...` | `generate_report` / `airfoil_export` | Export menu |
| use in aircraft | `use_in(aircraft_project, …)` | `use-in PROJECT --as ID` | `propose_change` | "Use in aircraft" |

Parity is tested by a matrix test that calls each use-case through all four routes on one
fixture and compares the canonical JSON results (T22-14). The AI assistant is optional and never
needed for any row (ARCHITECTURE §6: it only calls the same tools).

### 8.5 Web IDE panels
Built on feat/web (React + uPlot + three.js): Library (tree of airfoil projects, definitions,
studies), Editor canvas (2-D SVG/canvas with control-point handles for CST/B-spline, numeric
constraint fields, live geometric checks and curvature plot), Polar view (cl–α, cl–cd, cm–α,
cl/cd–α, with bands, state markers and experiment overlay), Cp and BL views, Compare, Sweep
heat-maps (e.g. cd vs Re and cl), Optimisation (history, Pareto, verification record), Solver
cards. All long runs go through the existing run/progress WebSocket.

## 9. Communicating limitations (UX)

The UX rule makes AeroForge's accuracy policy visible: **no number without its error bar, provenance and
validity; no gap silently filled.** Each element below is produced by the service, so the GUI,
CLI, Python and MCP show the same words and the same flags.

### 9.1 Point-level convergence states (all solvers)
| State | Meaning | Shown as | Value returned |
|---|---|---|---|
| `converged` | solver's own criterion met, all numerical checks pass | solid marker | yes |
| `converged_with_warnings` | met, but a check failed: XFOIL `MRCHDU` local marching failures inside the final Newton iterations, under-resolved bubble (§5.5), SU2 residual stalled above target while the force coefficients met the Cauchy criterion | hollow marker + tooltip naming the check | yes, with widened numerical error |
| `hysteresis` | up/down sweep branches disagree beyond numerical error | both branches drawn, shaded between | both values |
| `retried` | converged only from a neighbouring converged point (existing adapter flag) | marker ring | yes |
| `failed` | solver did not converge (XFOIL "VISCAL: Convergence failed" for that point; SU2 iteration cap reached with forces still varying; NaN) | gap in curve + red tick on the axis at that α | **NaN, never interpolated** |
| `not_run` | outside the solver's hard input domain, or blocked upstream | grey tick | none |

Probe A.2 shows why `MRCHDU` must be a separate signal: a NACA 0012 Re 10⁶ sweep 0–26° printed
371 `MRCHDU` messages while only 3 points (21–22°) failed with `VISCAL`, and XFOIL still reported
converged points at 22.5–26° deep in stall. Those post-stall points are kept but classified by the
regime classifier (§9.2) as `post-stall`, which XFOIL's documentation itself treats as
unreliable ("lift and drag predictions just beyond CLmax"; failure scenario "massive separation").

### 9.2 Regime classifier
A pure function of the inputs and the converged solution, run for every point and every solver:

| Regime tag | Test (all quantities from the solution) | Consequence |
|---|---|---|
| `attached` | α inside [α_L0-side stall, α at cl_max − margin], no turbulent separation upstream of 0.95c | normal |
| `trailing-edge separation` | turbulent separation (Cf < 0) upstream of 0.95c | XFOIL and NeuralFoil `unvalidated` unless the validation cell covers it |
| `post-stall` | α beyond the α of the polar's cl_max | `unvalidated` for every solver; CFD URANS not offered as validated either |
| `laminar-bubble dominated` | bubble length > 5 % c or Re < 2×10⁵ (initial thresholds, to be set from validation data in T22-12) | flagged; Ncrit sensitivity shown |
| `low-Re` | Re below the solver's validated range | `unvalidated` |
| `supercritical-weak` / `transonic` | §5.3 | §5.3 |
| `outside training domain` (NeuralFoil) | any input outside the shipped input distribution bounds (adapter `NF_RE_RANGE`) or `analysis_confidence` < threshold | `unvalidated`; recommendation to run XFOIL |

The classifier's thresholds are versioned settings; they are part of the node's cache key.

### 9.3 Uncertainty display
- Every plotted curve has its band; hovering a point shows
  `value ± numerical ± model-form [provenance, validity, basis]` exactly as the CLI's `_fmt_q`
  already prints quantities (feat/service `cli.py`).
- `uncertainty_status` (`quantified | partial | unquantified`) is shown in words, never hidden
  by a zero band. An unquantified model-form uncertainty is drawn as a dashed band edge labelled
  "model-form not quantified for this regime".
- Escalation hints follow the fidelity-escalation policy: when a point is `unvalidated` for the current solver and a
  higher-fidelity solver has a validated cell covering it, the UI offers that solver with its
  pre-run resource estimate (adapter `estimate()`, `ARCHITECTURE.md` §8).

### 9.4 Solver cards
Each solver has a card (also returned by MCP `list_solvers` and `aeroforge airfoil solvers`)
generated from its manifest: method, licence, version detected, validated domain table with the
benchmark cells that define it, known limitations (quoted from the solver's own documentation
where it states them, e.g. xfoil_doc's failure scenarios), cost model and its basis. The text is
data in the manifest, not UI copy, so the four front-ends cannot drift.

### 9.5 Failure reporting for whole runs
Runs that fail (binary missing, mesh generation failed, SU2 diverged) produce a structured
failure record (graph `ErrorInfo`), propagate `blocked` downstream, and show the solver's last
log lines plus the reproduction command (the exact stdin/config the adapter sent). Partial polars
are stored with their failed points; nothing is retried silently beyond the documented retry
pass.

## 10. Work breakdown

### 10.1 Dependencies on unmerged branches
| Branch (PR) | What this workspace needs from it |
|---|---|
| feat/model-graph (#18) | `Airfoil` schema to extend; migrations; project store (`document_type`); engine `model_loader` |
| feat/geometry (#27) | `geometry.airfoil` (NACA 4/5, `.dat` parse, normalise, validate, resample, properties); loft consumes airfoils |
| feat/adapters-aero (#20) | solver framework (`Manifest`, `DomainBound`, `execute`), NeuralFoil adapter |
| feat/avl-xfoil (#34, verified on verify/avl-xfoil) | XFOIL/AVL builds and adapters; D2 (coordinate normalisation) and D4 (model-form) findings to fix first |
| feat/benchmarks (#32) | benchmark case schema, Ladson/Jacobs cases, scorer |
| feat/service (#31) | `Accuracy`, quantities/error bars, MCP tools, CLI, plugin discovery |
| feat/web (#28) | panels, uPlot plots, run/progress plumbing |

### 10.2 Tasks
Effort is a rough size class (S ≤ 1 day, M 2–4 days, L ≥ 1 week of one worker), an estimate.
"Now" = can start from `origin/main` without touching files the open PRs change.

| ID | Task | Depends on | Now? | Size | Verification (independent verifier) |
|---|---|---|---|---|---|
| T22-01 | **NACA 6/6A-series generator** (conformal mapping, §2.3) as a new standalone module `python/aeroforge/airfoil/naca6.py` | — | **yes** | L | vs naca456 / [NASA-TMX3069]-program outputs and R824 6-series ordinate tables (tolerances §7.1); symmetry, closure, thickness/camber invariants |
| T22-02 | **Contracts**: `docs/contracts/section-polar.md` (`aeroforge.section_polar/1`), `airfoil_project/1` and `AirfoilDefinition` JSON Schema drafts | — | **yes** | S | schema round-trip tests on fixtures |
| T22-03 | **CST / PARSEC / B-spline / NACA 4-modified / 16-series** generators and least-squares fitting (`airfoil/families/`) | — | **yes** | M | analytic identities (CST class function limits, PARSEC parameter recovery), fit residual bounds (§7.1) |
| T22-04 | **Database fetcher** (UIUC on demand, provenance records, cache under `AEROFORGE_HOME`, offline index from the fetched files only) | licence verdict §3; on-demand-only database policy (§11) | after §3 policy | M | network-free tests with a recorded fixture of *our own* synthetic files; hash and provenance checks; refusal paths |
| T22-05 | **SU2 + Construct2D project-local builds** (`scripts/build_su2.sh`, `scripts/build_construct2d.sh`; pinned hashes, fresh extract, no shipped binaries executed, Windows route documented) | — | **yes** (scripts only) | M | build on macOS + Linux (container), smoke run, hash pinning test |
| T22-06 | Geometry core: robust `.dat` import extensions, normaliser fix (true-LE by spline), edit operations, constraints, checks (§2) | #27, #18 | after | M | property tests (round trip, invariants), import corpus of synthetic malformed files |
| T22-07 | **XFOIL adapter v2**: BL dump/VPLO parsing, CPWR, polar types 2/3, cl-specified points, up/down hysteresis sweeps, MRCHDU/VISCAL state, paneling triple; fixes D2 (normalise coordinates) and D4 (manifest model-form); **spike** on scripted MDES/QDES (probe A.2 crash) | #34 | after | L | log-vs-state equality (as E-X1), DUMP column parser on all row kinds, BL invariants (θ, δ* > 0; H ≥ 1), Cp integration vs reported cl |
| T22-08 | NeuralFoil adapter v2: BL outputs (θ, H, Ue at 32 stations), confidence policy, domain flags | #20 | after | S | vs XFOIL on the cross-validation set (existing tolerances) |
| T22-09 | **SU2 adapter + mesh pipeline**: Construct2D driver (or TMR grids for validation), Plot3D→SU2 converter, config templates (SA, SST, SA-BCM/LM transition per §4.4), grid-triplet runner, history parsing, Cauchy/residual convergence states, cost model | T22-05, #20 | after | L | TMR NACA 0012 grid family vs published CFL3D/FUN3D values (§7.1); iterative-convergence and grid-convergence checks |
| T22-10 | Analysis nodes (§5.1) + numerical-error node + regime classifier (§9.2) | #18, #31, T22-07/08 | after | L | graph invalidation tests; classifier unit tests on synthetic polars |
| T22-11 | Airfoil project document type + migrations + store `document_type` | #18 | after | M | migration of existing fixtures; diff/approval unchanged |
| T22-12 | **Validation campaign** (§7): extend benchmark DB with further 2-D cases, score XFOIL/NeuralFoil/SU2, derive model-form cells, write manifests | #32, T22-07/08/09 | after | L | double transcription; pre-registered tolerances; verifier re-runs |
| T22-13 | Optimisation (§6): problem schema, SciPy/pymoo/pycma drivers, multi-fidelity loop, artefact guards | T22-03, T22-10 | after | L | known-optimum test problems (e.g. inverse-fit to a known airfoil), guard tests that inject artefacts |
| T22-14 | Service use-cases, CLI `aeroforge airfoil`, MCP tools, Python API facade; parity matrix test | #31, T22-10 | after | M | parity test (§8.4) |
| T22-15 | Web IDE airfoil workspace panels (§8.5) | #28, T22-14 | after | L | Playwright e2e against the live API |
| T22-16 | Vehicle integration: copy-with-provenance, `section_polar` → AVL CDCL, `aero.strip_viscous` node | #34, T22-10/11 | after | M | Neely TN 1270 wings re-scored with strip viscous drag; CDCL fit residual reported |

Recommended order:
1. **Now, in parallel:** T22-01, -02, -03, -05 (pure additions, no shared files).
2. **After confirming the on-demand-only database policy (§3):** T22-04.
3. **As the M2 PRs merge:** T22-06 and -11 (after #18/#27); T22-07 (after #34); T22-08 (after
   #20); T22-09 (after T22-05 and #20, so it can run alongside -06…-08).
4. **After #31:** T22-10 (also needs #18 and T22-07/08), then T22-14.
5. **After #32 and T22-07/08/09:** T22-12 (validation campaign).
6. **Last:** T22-13 (needs -03, -10), T22-16 (needs #34, -10, -11), T22-15 (needs #28, -14).

### 10.3 Test and verification strategy (all tasks)
- Every reference value cites an analytic derivation, a primary source read by the implementer,
  or an executed independent oracle (CONTRIBUTING.md, "Every formula and dataset is cited").
  Tolerances are written **before** the first run, in the test, with the justification
  (CONTRIBUTING.md, "Tolerances are pre-registered").
- Solver adapters: (a) log-to-state equality tests (no silent fill-in), (b) physics invariants,
  (c) cross-code checks, (d) experiment checks in the validation campaign only.
- Each task gets an independent verification branch (`verify/airfoil-*`), as for the existing
  modules.
- Probes in Appendix A are *not* tests; tasks re-measure on a quiet host before any cost model
  or requirement is published (`docs/system-requirements.md`).

### 10.4 Risks
| Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|
| NACA 6-series conformal-mapping implementation does not reproduce published ordinates | medium | 6-series unavailable or wrong | T22-01 first; acceptance against program output and tables (§7.1); fall back to "not available" rather than an approximation |
| Third-party database terms forbid redistribution or are unclear | — (§3 verdict) | no built-in catalogue | on-demand download only (§3); analytic families cover the common sections |
| XFOIL inverse design not scriptable headless (probe A.2: SIGSEGV on MDES `READ`) | high | inverse design delayed | spike in T22-07; options: small GPL patch (as for the polar append), or a native Qspec→geometry implementation from a public source; feature flagged experimental until verified |
| XFOIL convergence failures at isolated attached points (cross-validation §2.2) | certain | gaps in polars | retries, paneling triple, hysteresis sweep; gaps are shown, never filled |
| Coarse/default CFD grids give wrong answers that look converged (probe A.4, §4.4.3: 12–13.6 c far field, cl −6 to −7 %, cd +30–37 % vs XFOIL tripped at 1–5 % chord) | high without guards | misleading CFD | grid triplet mandatory for `validated`; far-field and y⁺ checks in the mesh node; TMR-family validation before exposing SU2 results as validated |
| SU2 build or run fails on Windows | medium | CFD missing on Windows | SU2 publishes Windows support routes (§4.4); document and test in a Windows VM before claiming support |
| NeuralFoil exploited by optimiser outside its accurate range | high | false optima | §6.6 guards; XFOIL verification mandatory |
| Model-form statistics too sparse for some regimes (few public tables beyond NACA 0012) | high | many results `unvalidated` | honest labelling; campaign adds cases (§7.3); regime cells merge only with a stated rationale |
| Scope creep vs vertical slice priority (ROADMAP M2) | medium | delays M2 | tasks that start now are isolated additions; integration tasks wait for the M2 PRs |

## 11. Summary of design decisions

| Area | Decision | Evidence |
|---|---|---|
| Airfoil projects | Airfoil projects are a second document type (`aeroforge.airfoil_project/1`) in the existing project/revision store; `AirfoilDefinition` (generator + edits + constraints + provenance) is shared with `Aircraft.airfoils` via a schema migration | §8.1; engine already accepts a `model_loader`; `Meta.vehicle_class` is mandatory for aircraft |
| Database policy | Third-party airfoil databases are never bundled; user-initiated download with a provenance record per file; analytic families generated locally | §3 licence verdicts |
| Fidelity ladder & CFD | Fidelity ladder NeuralFoil → XFOIL → SU2; SU2 (project-local build) + Construct2D (project-local build) are the CFD route; OpenFOAM not integrated now; MSES reference only | §4; probes A.4 (52 s build, 6 s build, measured runs) |
| Geometry & edits | Airfoil geometry = generator + ordered typed edits; evaluated coordinates are derived (graph node), imported coordinates are data; GPL solver code (XFOIL, Construct2D) is read as specification only and re-implemented when needed in AeroForge code | §2.4 |
| Uncertainty & states | Model-form uncertainty per validation cell (solver settings class × quantity × regime × Re/M bands × transition × section class), `U_mf = max|e|` (3 ≤ n < 20) or P95 (n ≥ 20); point-level convergence states; regime classifier; no filled-in values | §7.3, §9 |
| Vehicle integration | Vehicle integration by copy-with-provenance (draft revision) and the `aeroforge.section_polar/1` contract; AVL CDCL fit and an AVL-strip viscous build-up feed `aeroforge.aero_table/1` | §8.3 |
| Optimisation | Optimisation: CST default; SciPy (base) + optional pymoo/pycma; NeuralFoil screening must be XFOIL-verified before any result is reported; artefact guards mandatory | §6 |
| NACA test oracle | The public-domain PDAS `naca456` program is used as a project-local **test oracle** for NACA families (never shipped, never the implementation) | §2.3; PDAS statements |

## 12. Open design questions

1. **Design-decision sign-off (§11).** T22-01, -02, -03 and -05 do not depend on the store/database
   decisions. T22-04 depends on the on-demand database policy (§3), and the integration tasks depend
   on the airfoil-project and vehicle-integration contracts (§8.1, §8.3).
2. **UIUC coordinates.** Is on-demand fetch of individual files with attribution sufficient
   (§3.1)? Or should written redistribution terms be requested from the UIUC Applied Aerodynamics
   Group? A written grant would allow a bundled catalogue; without one, the built-in catalogue is
   analytic families only.
3. **UIUC LSAT data** is GPL-2.0 *without* "or later". May AeroForge distribute or fetch it as
   separate data files next to GPL-3.0-or-later code, keeping `GPL.TXT`, the notice, the manifest
   and the credit? Or should it stay user-fetched only?
4. **NREL S809 data terms** (notice in all copies, credit, indemnity). Accept them for digitised
   validation values, or leave S809 out of the validation set?
5. **Gregory & O'Reilly R&M 3726.** Rights could not be established (archive unreachable). Should
   someone check with Cranfield/AERADE, or should the NACA 0012 validation rely on Ladson and the
   CC0 TMR material only?
6. **AeroSandbox's bundled UIUC files.** AeroForge already installs 2 174 UIUC-derived `.dat`
   files through AeroSandbox and will not use them (§3.1 rule 5). Is that acceptable, or should
   distribution builds (desktop packaging) strip that directory?
7. **GPL programs as separate executables.** Building Construct2D (GPL-3.0-or-later) and SU2
   (LGPL-2.1-or-later) project-locally and calling them as subprocesses, as is already done for
   XFOIL/AVL: confirm this for desktop packaging under GPL-3.0-or-later, including shipping their sources.
8. **SU2 platform support.** macOS was measured here; Linux and Windows were not run. Should
   Windows CFD be a release requirement across supported platforms, or documented as "where SU2 builds"?
9. **SA variant.** SU2's default is SA-noft2, while TMR's reference results are for standard SA.
   Validate SA-noft2 as is (with its own cells), or configure the TMR variant for code-to-code
   tolerances?
10. **Optional optimisers.** Add pymoo (Apache-2.0) and pycma (BSD-3-Clause) as an `optim` extra,
    or stay SciPy-only for now?
11. **Inverse design priority.** Headless XFOIL MDES crashed in probe A.2. Is QDES/MDES-class
    inverse design needed for the first release, or after the analysis and optimisation features?
12. **Scope.** Multi-element sections (slats and flaps as separate elements), transonic
    sections beyond SU2 Euler/RANS (no MSES-class coupled solver is open source), rotating and
    cascade sections are proposed **out of scope** for T22. Confirm.
13. **XFOIL 6.996.** MIT now lists `xfoil6.996.tgz` (2026-01-01). Should the build move to it
    (re-verifying the licence headers, the hash and the existing XFOIL tests), or stay on 6.99
    for now?
14. **Experimental data in the repository.** Digitised values from NTRS reports are proposed as
    test fixtures with citations, without committing the PDFs. Confirm, and confirm that fetched
    or user-imported experimental files carry the same provenance record as coordinates.

## Appendix A — feasibility probes (measured 2026-12-10)

Host: Apple M5 Pro, 18 cores, 48 GiB, macOS (Darwin 27.2), Apple clang 21, gfortran (Homebrew),
**loaded by other agents' work (load average 3–13 during the probes)**. All probe material lives
in git-ignored `.tools/probe/` of this worktree or the session scratch area; nothing is
committed. Downloaded archives were inspected as data (zip/tar listings, headers read as text);
no downloaded script was executed; shipped prebuilt binaries were not run. Numbers below are
copied from the probe outputs.

### A.1 Environment
XFOIL 6.99 binary from `scripts/build_xfoil.sh` on feat/avl-xfoil (worktree `fix-avl`, run in
place, read-only). NeuralFoil 0.3.3 + AeroSandbox 4.2.10 in a scratch virtual environment.

### A.2 XFOIL
| Probe | Result |
|---|---|
| NACA 2412, 160 nodes, Re 3×10⁶, α 4°: `DUMP`, `CPWR` | 0.01 s; DUMP 160 surface rows × 12 values, 23 wake rows × 8 values (header names 14); CPWR 2 columns (x, Cp); cl 0.6773, cd 0.00570, cm −0.0496, xtr 0.286/0.979 |
| VPLO `N`/`CT` + `DUMP` | N(x) and Cτ files written headless (header: airfoil, α, M, Re, Ncrit) |
| NACA 0012, Re 10⁶, α 0 → 26° step 0.5° | 0.70 s; 50 of 53 points in the polar; 3 `VISCAL: Convergence failed` (21, 21.5, 22°); 371 `MRCHDU` messages in total; "converged" points at 22.5–26° with cl ≈ 1.0, cd ≈ 0.30 (post-stall) |
| Forced transition, NACA 2412, M 0.15, Re 3×10⁶, α 4° | xtr 0.0001 both sides → lower side still reports *free* transition at 0.983 (trip ahead of the stagnation point); xtr 0.01/0.02/0.05 → cl 0.6833/0.6841/0.6868, cd 0.01025/0.01014/0.00982; free: cl 0.6864, cd 0.00578 |
| MDES `READ` of a V/V∞–s file, `EXEC` | filename must be given at the prompt (the command argument is ignored); with it, XFOIL terminated with **SIGSEGV** (headless build). Not investigated further (T22-07 spike) |

### A.3 NeuralFoil 0.3.3
41-point α sweep, NACA 2412 (Kulfan fit from AeroSandbox's analytic NACA generator, no database
file), Re 3×10⁶, `xlarge`: 0.9 ms (warm); 198 output keys = 6 scalars + 6 BL groups × 32 stations
(θ, H, Ue/V∞ per side); α 5°: cl 0.780, cd 0.00686, cm −0.0510, xtr_upper 0.174, confidence 0.946;
confidence at α 5° vs Re 10³…10⁸: 0.390, 0.992, 0.989, 0.971, 0.957, 0.936.

### A.4 SU2 and Construct2D
- SU2 v8.6.0 build: 52 s wall / 349 s CPU (8 jobs), peak RSS of the build 0.98 GB, outputs as in
  §4.4.2.
- Grids: SU2 TestCases commit 4d2b372, `rans/naca0012/n0012_{113-33,225-65,449-129,897-257}.su2`
  (sha256 9a872a3d…, 20dfc968…, 2e7d2fee…, 2588fe11…).
- Runs: §4.4.4 table; fixed-CFL cold start limit cycle on 113×33 recorded there.
- 897×257: ρ-residual 10⁻¹¹ at 3 311 iterations, 2 072 s wall (2 045 s user), peak RSS 1.24×10⁹ B;
  cl 1.0966, cd 0.01256, cm −0.00530. Against TMR SA: cl +0.52 % vs CFL3D (1.0909), −0.15 % vs
  FUN3D (1.0983); cd +2.1 % vs CFL3D (0.01231), +1.2 % vs FUN3D (0.01242). Inside TMR's
  "1 % lift, 4 % drag" spread, **but** with SU2's default SA-noft2 rather than TMR's SA, one α,
  and a loaded host, so it is an indication, not the §7.1 code-to-code check. Grid sequence
  113 → 897: cl 1.0051, 1.0805, 1.0964, 1.0966; cd 0.03609, 0.01754, 0.01343, 0.01256 (cd is not
  yet in the asymptotic range on the coarser grids).
- Construct2D 2.1.4 zip sha256 9926dd6c…3159; compiled from `src/` only; NACA 2412 grid and
  SU2 run as in §4.4.3 (SU2 on that grid: all convergence criteria met at 1 703 iterations,
  117 s, 145 MB RSS).

### A.5 Primary-source reads done for this design (besides the research passes)
XFOIL 6.99 `xfoil_doc.txt` (sections cited inline), `src/xfoil.f` (`COMSET`, `CPCALC`, `GETPAN`),
`src/xoper.f` (DUMP writer, VPAR turbulence print), `src/xmdes.f` (`READ`/`GETVOV`), `src/xgeom.f`
(`LEFIND` header comment read: tangent normal to the chord from the TE point), all from the tarball the project build verified by hash; AVL doc (file labelled 3.50, shipped in the AVL 3.52 tarball) `CDCL`
section; SU2 v8.6.0 `meson.build`, `meson_options.txt`, `preconfigure.py`, `LICENSE.md`,
`SU2_CFD/src/SU2_CFD.cpp` header and the NACA 0012 SA test config; Construct2D 2.1.4 source
headers and Makefile; AeroSandbox 4.2.10 `geometry/airfoil/airfoil.py` (deprecation of
`CL_function` arguments); NTRS records of TM X-3069, TM X-3284, TM-4741, Samareh 1999, R492,
TM-4074, TM-4062, TP-1861 (copyright determination and distribution fields).
