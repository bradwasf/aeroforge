# Independent verification: `aeroforge.io` geometry import (T24, D-043, PR #42)

Verifier's report. Subject: feat/geometry-import c0b7e9d (top commit only; stacked on
feat/geometry 666356c). Branch: verify/geometry-import.

## 1. Pre-registered expectations and tolerances (written before running anything)

This section was committed before any check was run. The values below are derived from the
published format definitions, not from the implementer's code, tests or report. Sources:
- **AVL 3.52:** `avl_doc-AVL350-04242025.txt` and `src/amass.f`, from the tarball fetched by
  the project's own recipe (`scripts/build_avl.sh` on feat/avl-xfoil, SHA-256 checked).
- **OpenVSP 3.51.2:** used as an executable oracle through `vspscript`.
- **XFLR5:** its published plane-XML format and documented geometry semantics.
- **CPACS 3.x:** the schema documentation, with TiGL 3.5.0 (Apache-2.0) as an executable oracle.
- **glTF 2.0 specification:** §3.4 coordinate system and units, §5 accessors and GLB.

A tolerance is never loosened after a run. A failing check is either investigated as a
verifier error, with the cause stated, or recorded as a defect with a strict xfail.

### AVL

| ID | Expectation (source) | Tolerance |
|---|---|---|
| A1 | `SCALE` is applied before `TRANSLATE`: LE = (s ⊙ p + t)·Lunit; chord = s_x·c·Lunit; twist = Ainc + dAinc ([AVL doc] SCALE, TRANSLATE, ANGLE/AINC). | 1e-12·max(1, \|x\|) m; twist 1e-12 rad |
| A2 | `YDUPLICATE` with Ydupl ≠ 0: the image half lies at y′ = 2·Ydupl − y. It must be represented as such, or refused, and reported. It must never be silently mirrored about y = 0. | 1e-12 m |
| A3 | `CONTROL`: chord fraction = 1 − Xhinge; the η range spans the sections that carry the control; SgnDup = −1 → antisymmetric, +1 → symmetric; several CONTROL lines per section are all mapped. Anything the canonical model cannot hold must appear in the report, never be dropped silently: gain ≠ ±1, \|SgnDup\| ≠ 1, a hinge vector not along the hinge line, Xhinge < 0 (LE surface). | 1e-12 |
| A4 | **AVL oracle** (α = 3°, β = 2°, every control deflected in turn, stability derivatives from `ST`). Compare AVL run on (a) my original file with (b) `export_avl(model, hints)` and (c) my own minimal writer of the canonical model, which emits absolute LEs, chords, Ainc = twist and controls, with no SCALE/TRANSLATE/ANGLE. (c) is the independent check that the importer folded the surface transforms in correctly. | every printed value within 2 units of its last printed digit. If an export changes the surface/component structure, rel 1e-4, reported separately with the reason. |
| A5 | `.mass`: Lunit and Munit are a number times the named unit; "Lunit = 1 in" means 0.0254 m and is never read as 1 m. Data lines are `FAC·v + ADD` (AVL `amass.f`). Columns are m, x, y, z, Ixx, Iyy, Izz, Ixy, Ixz, Iyz, with Ixy = ∫xy dm. Inertia scales by Munit·Lunit². | rel 1e-14 |
| A6 | `BODY`, `CDCL`, `DESIGN`, `CLAF`, `NOWAKE`/`NOALBE`/`NOLOAD`, airfoil x/c ranges and `COMPONENT` each appear in the report (dropped, unsupported or approximated) or in `solver_hints` with a report entry. Silently absent = defect. | presence |
| A7 | No `.mass` and no `units=` → error. A `.mass` Lunit that contradicts `units=` → error. | error type |

### OpenVSP (.vsp3, OpenVSP 3.51.2 as the oracle)

| ID | Expectation | Tolerance |
|---|---|---|
| V1 | On models I build with `vspscript`: twist at a dihedral break, relative dihedral and twist, pitched, yawed and rolled components, CST and file airfoils, sub-surfaces. Sections reported **mapped**: canonical loft LE and TE equal OpenVSP's surface points. | 1e-8 m (scaled by the model size, ≤ 10 m) |
| V2 | Sections reported **approximated** with bound B: measured deviation ≤ B. | ≤ B |
| V3 | Bound tightness: B ≤ 10 × measured + 1e-6 m. A looser bound is a minor finding (not meaningless, but uninformative). | ratio 10 |
| V4 | Sub-surface u range → η: the OpenVSP surface point at the sub-surface's u limits lies at the canonical η. | 1e-9 (η) |
| V5 | `units=` required; "ft", "in" and "mm" scale every length exactly. If the file's own length-unit parameter contradicts `units=`, this is refused or reported. | rel 1e-14 |
| V6 | CST airfoils: the sampled coordinates deviate from OpenVSP's CST surface by no more than the reported bound, or no bound is claimed and the item is reported approximated. | ≤ bound |

### XFLR5 and CPACS

| ID | Expectation | Tolerance |
|---|---|---|
| X1 | Expected values derived by me from the XFLR5 format semantics (developed span `y_position`, `xOffset` LE, per-panel dihedral, twist about c/4, Position, Tilt, fins, unit factor), recomputed in my test code. | exact items 1e-12 m; approximated ≤ reported bound |
| C1 | TiGL 3.5.0 oracle on my own CPACS files: chained positionings, scaled/rotated/translated section and element transforms, wing rotation, `parentUID`. Section LE and TE points come from the TiGL loft at the section (segment η = 0/1, ξ = 0/1). | 1e-6 m (TiGL interpolates the profile with B-splines) |
| C2 | Component-segment η → segment η: TiGL `tiglWingComponentSegmentPointGetSegmentEtaXsi`. The importer's ≈ value lies within its reported bound. | ≤ bound |
| C3 | `units=` other than metres on CPACS → error. | error type |

### Tier 2 (reference geometry)

| ID | Expectation | Tolerance |
|---|---|---|
| R1 | Box, cylinder, sphere and torus meshes I generate, written as STL (ASCII and binary), OBJ, glTF and GLB. Area, volume, centroid and inertia equal the exact polyhedral values from my own independent integration. | rel 1e-12 (float64 files), rel 1e-6 (float32 STL/glTF) |
| R2 | The same polyhedral values against the analytic solid, within my derived discretisation error. | stated per case |
| R3 | STEP and IGES (OCP primitives): the exact B-rep volume and area against analytic values; the tessellated values within the documented/reported chord-sag bound. | rel 1e-9 (B-rep); ≤ bound |
| R4 | Watertightness. Open, non-manifold and inconsistently oriented meshes → no volume or inertia, with the reason reported. An all-inward closed mesh → never a silent negative volume. Two disjoint closed shells → valid. | exact |
| R5 | glTF +Y up, +Z forward, −X right (spec §3.4) → x_s = −z_g, y_s = −x_g, z_s = y_g; node TRS and matrix transforms applied. | 1e-12 m (float64 inputs) |
| R6 | `units=` required for STL and OBJ; `units=` contradicting a declared unit (glTF metres, STEP file unit) → error. | error type |

### Safety

| ID | Expectation | Tolerance |
|---|---|---|
| S1 | Billion laughs, quadratic blow-up, XXE (file and http), external DTD, parameter entities, depth > limit, element and size limits: a typed `GeometryImportError` subclass, never another exception. | ≤ 5 s, RSS growth ≤ 200 MB |
| S2 | Referenced files (AVL AFILE/BFILE, XFLR5 foils, glTF buffers): `..`, absolute, URL, NUL, symlink escape → refused; FIFO or device → refused or bounded, never a hang. | ≤ 5 s |
| S3 | Malformed binary STL and GLB (counts, chunk lengths, strides, offsets), huge declared counts, non-finite numbers → clean errors, with no allocation proportional to a declared count. | ≤ 5 s, RSS ≤ 200 MB |
| S4 | My own seeded fuzzer over my own fixtures in every format: only success or `GeometryImportError`. | per case ≤ 10 s, run in a subprocess |
| S5 | OCP worker. A crash (signal) or a timeout → `GeometryImportError`. Afterwards none of my process's child processes remain; I check only by PIDs I started. | worker gone ≤ 5 s after the error |

### Units, frames, honesty

- **U1:** a file with no unit and no `units=` → error naming the argument, in every unit-less format.
- **H1:** "not implemented" items raise cleanly and are labelled as such in the docs: `slice_wing_sections` raises `NotImplementedError`; no HTTP/MCP route is registered or claimed as working.
- **H2:** every numeric claim in the implementer's report that I re-measure agrees with my measurement.

## 2. Results

(Filled in after the runs.)
