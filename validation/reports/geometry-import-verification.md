# Independent verification: `aeroforge.io` geometry import (two-tier parametric and reference import, PR #42)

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

Verifier branch `verify/geometry-import`. The verifier's tests are in `tests/verify_geometry_import_{avl,vsp3,cpacs,xflr5,reference,safety}.py`, with helpers `tests/_verify_gi_avl.py` and `tests/_verify_gi_fuzz.py`. Fixtures are in `tests/data/geometry_import_verify/`. Every fixture was written by the verifier. No third-party aircraft files are used, and the fixtures were grepped for the OS user name.

Gate: `bash scripts/check.sh` on 60c45f7 passed. It ran cargo fmt, clippy and test, uv sync, ruff, then pytest (1230 passed, 1 skipped, 34 xfailed, 236 s; 27 of the xfails are this verification's), then cargo deny, the licence audit, notices and pip-audit, and ended "All checks passed."

Verifier totals: 155 passed, 1 skipped (TiGL re-run, needs `AEROFORGE_TIGL_PYTHON`), 27 strict xfails. Each xfail is a defect reproducer.

| Module | Passed | Strict xfail | Oracle |
|---|---|---|---|
| AVL | 8 | 4 | AVL 3.52 (`ST`, α 3°, β 2°, every control) |
| OpenVSP | 7 | 2 | OpenVSP 3.51.2 `vspscript` (surface points; re-reads the export) |
| CPACS | 8 (+1 skip) | 2 | TiGL 3.5.0 (Apache-2.0, scratch micromamba environment, osx-64 under Rosetta) |
| XFLR5 | 11 | 5 | the verifier's own port of XFLR5 v6 `Wing::createSurfaces`/`Surface::setTwist`/plane placement, read from the published source (nothing copied) |
| Tier 2 | 54 | 4 | independent Gauss-rule integrator, closed forms, OCP B-rep |
| Safety | 67 | 10 | subprocess probes (time, peak RSS); 3600-mutant fuzz campaign |

### 2.1 Pass/fail per expectation

| ID | Result | Evidence |
|---|---|---|
| A1, A2 | pass | SCALE before TRANSLATE, ANGLE adds, Ydupl image at 2·Ydupl − y, exact to 1e-12 |
| A3 | pass with defects | chord fraction, η and SgnDup are correct. **GI-V3**: the coupling for Ydupl ≠ 0 is lost silently |
| A4 | pass with defects | Canonical model ≡ AVL semantics: my own writer agrees within 2 printed units. One exception against the original file at rel 1e-4: CLd[aileron], an AVL-internal YDUPLICATE effect. The round trip with hints is identical (0 mismatches). **GI-V1** and **GI-V2** are export defects |
| A5 | pass | `.mass` FAC/ADD, columns, "Lunit = 1.0 in" = 0.0254 m, rel 1e-14 |
| A6 | pass with defect | BODY, DESIGN, CLAF, NOWAKE/NOALBE/NOLOAD, x/c range and COMPONENT are all reported. **GI-V5**: surface-level CDCL is not reported |
| A7 | pass | missing units and Lunit conflicts are refused |
| V1 | pass with O-1 | Fin s0/s1 and MainWing s0 exact to 1e-8. The MainWing s0 TE is off by 2.5e-8 m: **O-1**, pre-existing, in the geometry module |
| V2, V3 | pass with defect | MainWing s1–s3 and Tail s1 are within their bounds, which are 1.0–2.0× the measured value. **GI-V4**: the Tail s0 bound is exceeded |
| V4 | pass | sub-surface u → η exact (1e-16) |
| V5 | pass | ft/in/mm exact. The `LenUnit` parameter is a tool setting, so `units=` is correctly required |
| V6 | pass | CST and file airfoils within their bounds. The exported LEs are re-read by OpenVSP at ≤ 1e-9 m |
| X1 | pass with defects | Wings, elevator, fin camber side, double-fin halves, point masses and Volume_Mass (kg, unscaled) all match. LEs at 1e-12 m. **GI-V8 … GI-V12** |
| C1 | pass | All LEs and chords vs TiGL ≤ 1e-6 m. TEs are within their bounds (W1S3 bound 0.0163 m vs 0.0163 m measured; W1S2 7.31e-4 vs 7.30e-4). Profile shape in-plane ≤ 3.9e-4·c, including the non-normalised B4415. Fuselage stations lie on TiGL's rings. Chord fraction = 1 − xsi |
| C2 | fail (defects) | **GI-V6**: component-segment η has no bound, error up to 0.012 m. **GI-V7**: the orientation bound misses section roll |
| C3 | pass | `units="ft"` refused |
| R1 | pass | 4 shapes × 6 encodings (STL ASCII/binary, OBJ, glTF .bin, glTF data URI, GLB) plus OBJ quads: area, volume, centroid and full inertia tensor at rel 1e-12. For float32 files the oracle is the float32-rounded geometry, which is stricter than the pre-registered 1e-6 |
| R2 | pass | Box exact. Prism: closed-form area, volume and inertia at 1e-12, and the circle deficit equals 1 − sin x/x. Sphere between the inscribed and circumscribed balls (V, A, ∫r⊥²). Polyhedral torus V = n_M sin(2π/n_M)·R·A_m at 1e-13 |
| R3 | pass with defect | B-rep exact for box, cylinder, sphere and torus in STEP (1e-9) and IGES (5e-9; see §3). STEP tessellation: cylinder −0.43 %, torus −0.73 %, both within the derived bound δ·A/V (1.6 % and 3.2 %). **GI-V13** |
| R4 | pass | open, non-manifold, flipped, all-inward and degenerate cases are gated with the reason; two disjoint shells are valid |
| R5 | pass | glTF axes x = −z, y = −x, z = y. A parent matrix plus a child TRS with non-uniform scale gives the expected vertices to 1e-12 m. `frame="y_up"` for OBJ |
| R6 | pass | STL/OBJ without `units=` → an error naming `units=`. glTF with `units="mm"` or `frame="structural"` → error. A STEP declared in mm with `units="in"` → error |
| S1 | pass with defect | Billion laughs, quadratic blow-up, XXE file/http, external DTD, parameter entities, depth, element and size limits are all refused (typed, ≤ 5 s, ≤ 1 MB) in XFLR5, CPACS and OpenVSP. **GI-V17** |
| S2 | pass | `..`, `%2e%2e`, absolute paths, `http:`, `file:`, NUL, file and directory symlinks, /dev/zero, a FIFO reference and a FIFO main file are all refused with no hang. With `allow_outside_paths=True`, /dev/zero and FIFOs are refused as "not found" (nit: misleading wording) |
| S3 | fail (defects) | The malformed STL/GLB set (16 cases: counts, chunk lengths, offsets, strides, NaN/inf, cycles, deep JSON, huge ints) is clean. **GI-V14**, **GI-V15**, **GI-V16**, **GI-V18** |
| S4 | fail (defects) | 400 mutants × 9 formats. AVL, OpenVSP, CPACS, STL ×2 and OBJ: only ok or typed, max 0.17 s, max 3 MB, and no successful import holds a NaN/inf (model or reference properties). glTF 53/400 and GLB 42/400 raise an untyped `AttributeError` (GI-V16); XFLR5 3/400 raise `LookupError` (GI-V17). The gate runs 60 mutants per format |
| S5 | pass | A stand-in worker that SIGSEGVs → `GeometryImportError` ("signal 11"). A hanging stand-in → the `cad_timeout_s` error, and its PID is gone within 5 s. The real OCP worker with `cad_timeout_s=0.05` → error in < 5 s with no remaining child. Only PIDs started by the test were checked |
| U1 | pass | AVL, OpenVSP, STL and OBJ, and XFLR5 without `<Units>`: each is refused unless `units=` is given. CPACS and glTF are SI by specification. STEP and IGES use their declared file unit. An IGES file with no unit flag was not tested |
| H1 | pass | `slice_wing_sections` raises `NotImplementedError`. No import route or MCP tool is wired in `python/`. The PR and docs label HTTP, MCP and the IDE UI as specified but not merged |
| H2 | fail | see §2.3 |

### 2.2 Defects

Severity: **major** means a wrong result without a report entry, or a denial of service from a small file. **Moderate** means a wrong geometry or behaviour that is reported but unbounded or wrongly bounded, or an untyped error. **Minor** covers uninformative bounds or narrow cases. Every defect has a strict xfail reproducer.

| ID | Severity | Component | Defect | Reproducer |
|---|---|---|---|---|
| GI-V1 | major | `export_avl` | 5-digit NACA sections, and cambered NACA sections on a surface defined toward −y, are written as 321-point inline AIRFOIL blocks. AVL 3.52 aborts ("Airfoil array overflow. Increase IBX to 322"; ainput.f IBX = 300). The loss text ("AVL NACA reads 4-digit only") is misleading for the 4-digit case | `verify_geometry_import_avl.py::test_a4_export_of_port_side_cambered_surface_loads_in_avl` |
| GI-V2 | major | `export_avl` | A Ydupl ≠ 0 pair is written as two surfaces in different COMPONENTs with separate control variables. AVL CLtot goes from 0.274 to 0.231 (−16 %), and the export lists no loss | `…avl.py::test_a4_export_of_ydupl_nonzero_preserves_avl_results` |
| GI-V3 | moderate | AVL import | For Ydupl ≠ 0, the duplicate's controls (flap_2, aileron_2) become independent controls, so the SgnDup coupling is lost. All entries say "mapped". The duplicate also gets role main_wing while the original gets "other" | `…avl.py::test_a3_ydupl_control_coupling_loss_is_reported` |
| GI-V4 | moderate | OpenVSP import | A yawed, pitched and rolled symmetric tail exceeds its root TE bound: 0.0321 m measured vs 0.0277 m reported. OpenVSP's root TE sits at y = +0.0316 m, while the canonical root is cut at y = 0 | `verify_geometry_import_vsp3.py::test_v2_yawed_symmetric_root_within_bound` |
| GI-V5 | minor | AVL import | surface-level CDCL has no report entry (it is kept only in `solver_hints`) | `…avl.py::test_a6_surface_level_cdcl_is_reported` |
| GI-V6 | minor | CPACS import | Component-segment η is passed through as the LE-arc η and reported "approximated" with no magnitude. TiGL places the aileron's inner border 0.012 m further outboard (0.18 % of the semi-span) | `verify_geometry_import_cpacs.py::test_c2_ted_eta_approximation_is_bounded` |
| GI-V7 | minor | CPACS import | The orientation bound is measured at the TE only. A section roll about the chord leaves the TE in place, so W1S2_E reports 7.31e-4 m while TiGL's surface is 5.08e-3 m out of plane | `…cpacs.py::test_c2_orientation_bound_covers_whole_section` |
| GI-V8 | moderate | XFLR5 import | A twist jump at a zero-length panel (foil switch) is merged silently. XFLR5 ends the inboard panel at the inboard twist and chains the outboard panel to that LE, so the canonical model is off by 5.3e-3 m at the TE and 1.8e-3 m at the LE there, and every outboard section is displaced by 1.8e-3 m. The reported bounds are 2.5e-5 and 9.7e-6 m | `verify_geometry_import_xflr5.py::test_x1_zero_length_panel_twist_jump_within_bound` |
| GI-V9 | minor | XFLR5 import | Wing point masses use (x, 0, z) of the wing Position, but XFLR5's CoG adds the full Position, y included. Position.y is reported as "ignored by XFLR5", which is false for masses (0.0381 m here) | `…xflr5.py::test_x1_wing_point_mass_uses_full_position` |
| GI-V10 | moderate | XFLR5 import | The Tilt_angle of a symmetric fin (isSymFin) is dropped with no report entry. XFLR5 applies it about y after the −90° roll. Tip LE off by 0.022 m and TE by 0.026 m | `…xflr5.py::test_x1_symmetric_fin_tilt` |
| GI-V11 | minor | XFLR5 import | The root of a single or double fin is twisted about the root panel normal; XFLR5 uses (0, 0, 1). The canonical root LE moves 9.1e-5 m (fin) and 2.3e-4 m (twin fin), unreported | `…xflr5.py::test_x1_fin_root_le` |
| GI-V12 | minor | XFLR5 import | The root bound of a symmetric wing with dihedral and twist is 27× the measured deviation (main wing 4.55e-4 vs 1.68e-5 m; elevator 12×). The V3 rule allows 10× | `…xflr5.py::test_x1_root_bounds_tight` |
| GI-V13 | moderate | Tier 2 CAD | The tessellation is not watertight for a STEP sphere (pole triangles collapse after welding) and for IGES cylinder, sphere and torus (unsewn faces: 150 and 192 boundary edges). Volume and inertia are withheld although OCP has the exact B-rep values | `verify_geometry_import_reference.py::test_r3_cad_tessellation_watertight_and_bounded[step-sphere,iges-*]` |
| GI-V14 | major | glTF | Nodes that reference the same child twice (a DAG, which the spec forbids) are walked once per path. 30 levels hang the importer (2^30 visits); only cycles are detected | `verify_geometry_import_safety.py::test_s3_gltf_node_dag_does_not_hang` |
| GI-V15 | major | glTF | An accessor without a bufferView is materialised as zeros of its declared count, and TRIANGLE_STRIP indices are expanded in a Python loop. A 700-byte GLB with count 1e6 costs +0.47 GB RSS. With count 2e7 (within the limits) it costs 8.2 GB and 17.7 s | `…safety.py::test_s3_declared_count_does_not_allocate` |
| GI-V16 | moderate | glTF | JSON members of the wrong type (nodes as an object, attributes null, scene as a string, uri as a list…) raise an untyped `AttributeError`: 95 of 800 glTF/GLB mutants | `…safety.py::test_s3_wrong_json_types_are_typed` |
| GI-V17 | minor | XML (all) | An unknown encoding in the XML declaration ("UTF-1") raises an untyped `LookupError` | `…safety.py::test_s1_unknown_xml_encoding_is_typed` |
| GI-V18 | minor | OBJ | Peak RSS is about 34× the file size (16 MB → 553 MB), so the 64 MB default limit allows about 2 GB. The ≤ 10× criterion was set after the run | `…safety.py::test_s3_obj_memory_proportional` |
| O-1 | pre-existing | geometry module | The cambered-NACA LE normalisation (farthest sample) rotates NACA 2413 by 1.9e-3 rad; TE 2.5e-8 m. Not introduced by this PR | `…vsp3.py::test_v1_cambered_naca_root_te` |

Nits, not recorded as defects:
- `upper_bound_str` rounds with `ceil(x/10^e − 1e-9)`, which can print a bound marginally below the value.
- With `allow_outside_paths=True`, /dev/zero and FIFOs are reported as "not found".
- glTF accessor `count` values `3.5` and `"3"` are accepted.
- CPACS 3.5 headers trigger TiGL deprecation warnings, but the importer reads them.

### 2.3 H2: the implementer's claims against my measurements

| Claim (PR #42 / validation/reports/geometry-import.md) | My measurement |
|---|---|
| "AVL: lossless round trip"; "98/98 stability derivatives identical" | Holds for their fixture and, with hints, for mine (0 mismatches). It does **not** hold in general: GI-V1 (the export does not load in AVL) and GI-V2 (−16 % CL with no loss reported) |
| "approximated (with a bound)" | Not always. GI-V6 has no bound; GI-V7, GI-V8 and GI-V4 have bounds that the measurement exceeds |
| "Fuzzing: 531 + 16 mutants gave clean errors only" | My campaign of 3600 mutants found 98 untyped errors (GI-V16, GI-V17) |
| Safe XML, traversal-safe references, no network | Confirmed (S1, S2) |
| Size limits (no blow-up) | Not for glTF: GI-V14 (hang) and GI-V15 (8.2 GB) |
| OCP crash contained by the worker process | Confirmed (S5) |
| B-rep cylinder 5.8e-14; tessellated −0.51 % | Same order: my STEP cylinder (r 0.2, h 0.9) gives B-rep 1e-9 OK and tessellated −0.43 % |
| OpenVSP exact sections 1e-8 m; approximated within bounds | Confirmed except GI-V4 and O-1 |
| "XFLR5 and CPACS: no XFLR5 or TiGL oracle" | Accurate. With the oracles (a TiGL run, and a port of XFLR5's construction) I found GI-V6 to GI-V12 |
| HTTP/MCP/IDE "wait on #31/#28"; slicing an extension point | Confirmed (H1) |

## 3. Verifier notes and deviations

- **R3 IGES tolerance.** IGES prints coordinates to 10 significant digits, so the exact B-rep of my IGES box is only 1.3e-9 relative. The pre-registered 1e-9 was the verifier's oversight about the format's precision. IGES is checked at 5e-9 and STEP keeps 1e-9.
- **XFLR5 bound tightness.** The V3 rule was pre-registered for OpenVSP only. I apply it to XFLR5 by analogy, and the resulting GI-V12 is minor.
- **GI-V18 criterion.** The ≤ 10× criterion was chosen after the measurement; this is stated in the reproducer.
- **Retracted earlier analyses.** Before committing, I retracted a "FiveDigit 5.6e-3·c" alarm (my 2-D shape metric was wrong). I also corrected the stated GI-V4 cause from "y < 0" to y = +0.0316 m.
- **IGES writer.** OCP's IGES writer stamps the OS user name into the global section. My fixture writer replaces it with "verifier", runs in a fresh interpreter (the OCCT unit statics are process-global), and asserts the user name is absent.
- **Oracles used, nothing installed globally.**
  - AVL 3.52 (project recipe);
  - OpenVSP 3.51.2 (`/Applications/OpenVSP.app`);
  - TiGL 3.5.0, from a micromamba environment in the session scratch directory;
  - the XFLR5 source, read only (GPL), with no XFLR5 binary run.

## 4. Status recommendation

| Tier / format | Recommended status |
|---|---|
| Tier 1: AVL import | verified, with GI-V3 (moderate) and GI-V5 (minor) to fix or report |
| Tier 1: AVL export | **not verified**: GI-V1 and GI-V2 (major). "Lossless round trip" holds only with hints and for surfaces without Ydupl ≠ 0, port-side camber or 5-digit NACA |
| Tier 1: OpenVSP import/export | verified with GI-V4 (moderate). O-1 is pre-existing |
| Tier 1: XFLR5 import | partially verified: plain wings, elevators, single and double fins match XFLR5's construction. GI-V8 and GI-V10 (moderate) must be fixed or reported. GI-V9, GI-V11 and GI-V12 are minor |
| Tier 1: CPACS import | verified against TiGL for geometry. TED η (GI-V6) and the roll bound (GI-V7) are minor |
| Tier 2: STL, OBJ | verified (GI-V18 minor) |
| Tier 2: STEP, IGES | verified for B-rep values and for box/cylinder/torus STEP tessellations. GI-V13 (moderate) withholds volume and inertia for spheres and for curved IGES solids |
| Tier 2: glTF/GLB | geometry verified, but **not safe for untrusted input** until GI-V14, GI-V15 and GI-V16 are fixed |
| Safety (XML, references, worker) | verified, apart from GI-V17 (minor) |

**Merge recommendation: changes requested.** Fix the four major defects (GI-V1, GI-V2, GI-V14, GI-V15) and the untyped-error defect GI-V16 before merging. GI-V3, GI-V4, GI-V8, GI-V10 and GI-V13 should be fixed, or at least reported with correct bounds, in the same round. The minor defects can follow. Each reproducer is a strict xfail, so a fix shows up as an XPASS in `scripts/check.sh`.

---

# Round 2: re-verification of fix round 1 (d207abe) and the exact CPACS η (489f898)

Verifier's report, round 2. Subject: feat/geometry-import at 489f898. Branch:
verify/geometry-import-r2. The round-2 tests are in `tests/verify_geometry_import_r2_*.py`,
their fixtures in `tests/data/geometry_import_verify/r2/`, and the scratch campaign scripts
(fuzzers, memory probes) in `tests/data/geometry_import_verify/r2/tools/`.

## R2.1 Pre-registered expectations and pass/fail criteria (committed before running anything)

This subsection is committed before any check of round 2 is run. Oracles are the same as in
round 1: AVL 3.52 (built in this worktree with the project recipe, SHA-256-checked tarball),
OpenVSP 3.51.2 `vspscript`, TiGL 3.5.0 (osx-64 micromamba environment in a scratch directory,
run under Rosetta), the verifier's port of XFLR5's surface construction
(`tests/verify_geometry_import_xflr5.py`), and exact B-rep values (OCP `GProp`, analytic where a
closed form exists). Tolerances are never loosened after a run. Each failure is either a
verifier error (cause stated) or a defect with a strict-xfail reproducer.

### Majors

| ID | Expectation | Pass/fail criterion |
|---|---|---|
| E1 (GI-V1) | Every file `export_avl` writes loads in AVL 3.52. Seeded campaign over canonical models built by the verifier (no hints) and over AVL files written by the verifier (export with and without hints): NACA 4-digit (00xx and cambered), NACA 5-digit, cambered sections on surfaces defined toward −y, coordinate airfoils with 20 to 100 000 points (including repeated consecutive points, closed and blunt TEs), 2–6 sections, twist, dihedral, YDUPLICATE at 0 and ≠ 0. | 100 % of ≥ 200 cases: the LOAD prints no `overflow`, `Error`, `STOP`, `SEGSPL`, `LEFIND` or `SINVRT`; `OPER`/`X` gives a finite CLtot within 60 s; every AIRFOIL block has ≤ 299 points and no repeated consecutive point; a section not written as AVL's own `NACA` keyword (or the identical imported coordinates) has a `losses` entry. |
| E2 (GI-V2) | Configurations written by the verifier: (C1) YDUPLICATE 0.5 with dihedral and two controls (SgnDup −1 and +1); (C2) YDUPLICATE −0.4 on a surface defined toward −y; (C3) YDUPLICATE 1.0 on a panel spanning y 1.2–2.0, so the halves do not touch; (C4) explicit COMPONENT grouping: wing and an abutting winglet surface in component 1, tail in 2, fin in 3; (C5) two abutting SURFACEs with **no** COMPONENT keyword (AVL's default: separate components); (C6) two abutting SURFACEs with different explicit COMPONENT numbers; (C7) YDUPLICATE 0.5 with SCALE, TRANSLATE and ANGLE. | **With hints:** every printed ST value (α 3°, β 2°, each control deflected in turn, control derivatives matched by name) within 2 units of its last printed digit of AVL's output for the original file (the round-1 A4 rule). **Without hints:** the same rule for non-control values, or a `losses` entry that names the structural difference (component or YDUPLICATE). A difference beyond the rule with no loss entry is a defect (major if a total force or moment changes by > 1 %). |
| E3 (GI-V14/V15/V16) | A new seeded glTF/GLB fuzzer written by the verifier, each case in its own subprocess with a 20 s wall limit and a 2 GB RSS watchdog. Families: (F1) node graphs: DAG, self-cycle, 2- and long cycles, a scene that lists a node twice, depths 63/64/65/5000, 100 000 and 100 001 nodes, non-integer and negative indices; (F2) declared counts against the bytes present: count larger than the view, count at the limit, offsets past the end, huge integers, stride smaller than the element, byteLength larger than the data, GLB chunk lengths; (F3) sparse accessors with and without bufferView and huge counts; (F4) data URIs: wrong MIME type, invalid or whitespace base64, missing comma, percent-encoding, oversize; (F5) wrong JSON types: each member replaced by null, bool, int, float, string, list, object, a huge int or a deep nest; (F6) numerics: transform overflow (nested scales 1e200), NaN/inf in float32 data, zero or non-finite matrices, float or signed index accessors, integer POSITION accessors with and without `normalized`, MAT4 POSITION; (F7) instancing: many nodes referencing one mesh, many primitives referencing one accessor; (F8) JSON size amplification (large arrays of empty containers in `extras`). | F1–F6: only success or a `GeometryImportError` subclass, each ≤ 5 s and ≤ 200 MB peak RSS growth; a successful import never holds a non-finite vertex or property; an integer POSITION is either refused or decoded per the spec (normalized → divided by the type maximum), never silently read as raw integers. F7: refused by a limit, or ≤ 30 s and ≤ 1 GB peak RSS for a file ≤ 2 MB. F8: peak RSS growth ≤ 10 × file size + 100 MB (the round-1 GI-V18 criterion, now pre-registered). |

### Moderate and minor items

| ID | Expectation | Pass/fail criterion |
|---|---|---|
| E4 (GI-V3) | `stress.avl` and C1: every control of a Ydupl ≠ 0 duplicate has an `approximated` entry naming the lost coupling; the two halves have the same role. | presence; roles equal |
| E5 (GI-V4) | The OpenVSP symmetric-root TE bound holds for the round-1 tail and for ≥ 6 variants I build with `vspscript` (yaw ∈ {−8°, 4°, 12°}, pitch ∈ {−5°, 3°}, roll ∈ {−10°, 5°, 20°}). A bound that is 1.002× the measured value is honest only if it is computed, not tuned. | measured ≤ bound in every variant; bound ≤ 10 × measured + 1e-6 m |
| E6 (GI-V5) | Surface-level CDCL has a report entry. | presence |
| E7 (GI-V6) | Component-segment η is exact against TiGL on ≥ 3 new CPACS files: component segments over 3 segments with sweep, dihedral and taper changes, defined tip → root, starting at a middle element, segment-referenced etaLE, borders at η 0 and 1, inner and outer xsiLE that differ, rotated wing. TiGL's segment η is also sampled at xsi ∈ {0, 0.25, 0.5, 0.75, 1} at each border, to see whether an iso-CS-η line is an iso-segment-η line. | border LE spanwise position error ≤ 1e-9 m and segment η ≤ 1e-12 at the border's xsiLE; the entry is `mapped` only where that holds |
| E8 (GI-V7) | The CPACS orientation bound covers the whole section (every TiGL profile point's out-of-plane distance) on the new files, with section rolls of 3°, 10° and −8°. | measured ≤ bound |
| E9 (GI-V8) | XFLR5 zero-length panels with twist jumps of +3° and −5°, with and without a dihedral and chord change: LEs inboard and outboard of the junction exact; TEs within their bounds. | LE ≤ 1e-12 m; TE ≤ bound |
| E10 (GI-V9) | Wing point masses use the full wing Position, including for fins and Position.y ≠ 0. | ≤ 1e-12 m |
| E11 (GI-V10) | (a) The limitation is real: in the canonical loft (`geometry/loft.py::_section_frame`) the chord lies in span{x̂, x̂ × ŝ}, with ŝ in the y–z plane, so a chord with a component along ŝ cannot be represented. XFLR5's symmetric-fin Tilt gives the chord a component c·sin(Tilt) along ŝ. (b) The bound is valid for Tilt ∈ {−6°, 2°, 4°, 10°}, with and without section twist. | (a) XFLR5 chord component along ŝ = c·sin(Tilt) to 1e-12·c; (b) LE ≤ 1e-12 m, measured TE ≤ reported bound ≤ 10 × measured + 1e-6 m |
| E12 (GI-V11) | Fin root LEs are exact for single and double fins, on the round-1 files and the new variants. | ≤ 1e-12 m |
| E13 (GI-V12) | Bounds measured "on the loft, ≤ 1.01× measured" are true upper bounds against **my** XFLR5 port for every section of every wing in ≥ 6 new XFLR5 files (dihedral, twist, offsets, multi-panel, fins, double fins). | measured ≤ bound ≤ 10 × measured + 1e-6 m, every section |
| E14 (GI-V13) | STEP and IGES, 12 shapes: box, cylinder, sphere, torus, cone, truncated cone, ellipsoid (non-uniform scale), wedge, box minus cylinder (cut), two fused cylinders (T), a revolved B-spline body, and a lofted NACA wing (ThruSections). | B-rep volume and area against analytic (STEP rel 1e-9, IGES 5e-9) or, without a closed form, against OCP `GProp` in my own process (same tolerances); tessellation watertight; \|V_tess − V_B-rep\| ≤ δ·A_B-rep; inertia present |
| E15 (GI-V17) | XML encodings in all three XML formats: "UTF-1", "x-unknown", "", "cp500", a UTF-16 declaration in a UTF-8 file, "utf-32", latin-1 with high bytes, a BOM that contradicts the declaration. | success or typed error, ≤ 5 s |
| E16 (GI-V18) | OBJ memory measured end to end, separating `read_obj` from the rest: vertex-heavy, face-heavy (long polygon lines with repeated indices) and mixed files of 4 and 16 MB. Attribution to #27's mesh code is confirmed if ≥ 80 % of the peak growth after parsing is allocated in `aeroforge.geometry` (tracemalloc by file). | parse peak RSS growth ≤ 10 × file size; attribution as stated |

### The four tests pinned by the implementer

| Test | Pre-fix value it pins | New expectation |
|---|---|---|
| `test_x1_double_fin_halves` | root LE error 2.3e-4 m (GI-V11) | every LE ≤ 1e-12 m; TE ≤ bound ≤ 10 × TE + 1e-6 m |
| `test_c2_ted_eta_measured_against_tigl` | aileron border 0.012 m off | every border's spanwise error ≤ 1e-9 m |
| `test_c2_ted_eta_approximation_is_bounded` | an `approximated` span entry with a bound | the span entry is `mapped`, no `approximated` span entry, and the error ≤ 1e-9 m |
| `test_x1_symmetric_fin_tilt` (GI-V10) | TE ≤ 1e-7 m | stays a strict xfail if E11(a) holds, with its reason updated; a new passing test checks the LE and the bound |

Each is first run unchanged, to confirm that it fails only on the pinned value.

### H2 and regression

- **H2.** "Lossless round trip" appears nowhere as a claim; every `approximated` entry that states a magnitude ("up to X m") has a test against an oracle; the error-handling claims match E3.
- **Regression.** Every round-1 verifier test passes or is a strict xfail with a justified reason. The diff of `tests/verify_geometry_import_*.py` between bf307a3 and 489f898 removes markers only and changes no assertion or tolerance. `bash scripts/check.sh` (under the host's shared CPU-job limit) passes.

## R2.2 Results

Run on 489f898 plus the verifier's test commits. All round-2 suites (`tests/verify_geometry_import_r2_*.py` together with the updated round-1 CPACS and XFLR5 files, `AEROFORGE_TIGL_PYTHON` set, so the TiGL and OpenVSP regeneration tests ran too): **239 passed, 30 strict xfails, 0 XPASS, 82 s**. Every xfail is a reproducer of a defect listed in R2.3, except GI-V10, a confirmed limitation.

Oracles:
- **AVL 3.52.** Rebuilt in this worktree with the project recipe; the SHA-256 is identical to round 1's binary.
- **OpenVSP 3.51.2** `vspscript`.
- **TiGL.** The round-1 scratch micromamba environment, reused read-only; it reports "3.5.0-rc1".
- **The round-1 XFLR5 port.** It needed no new code paths.
- **OCP.** Adaptive `BRepGProp` integration (ε = 1e-12) in a fresh process.

### R2.2.1 Regression (round-1 suites, unchanged)

- **Result.** Round-1 verifier and implementer suites on 489f898, unchanged: **266 passed, 5 xfailed**. The 5 are O-1, GI-V10, and the three pinned tests below.
- **Test edits in the fix round.** Between bf307a3 and 489f898 the verifier's files changed only by:
  - removing strict-xfail markers;
  - emptying the GI-V13 `_NOT_WATERTIGHT` table;
  - adding the three implementer markers on the pinned tests.

  No assertion, tolerance or helper changed. `tests/_verify_gi_*.py` is untouched. The implementer's own `test_geometry_import_formats.py` regex changed from "differs by up to" to "differ by up to", following the new wording.

### R2.2.2 The four pinned tests

Each was first run unchanged with `--runxfail`, and each failed only on its pinned pre-fix value:

| Test | Failure on 489f898 (unchanged) | Updated expectation, now passing |
|---|---|---|
| `test_x1_double_fin_halves` | `dle[0]` = 1.39e-17 m, but the test pinned 2.3e-4 m (GI-V11) | every LE ≤ 1e-12 m; TE ≤ bound ≤ 10 × TE + 1e-6 m |
| `test_c2_ted_eta_measured_against_tigl` | aileron border error 0.0 m, but the test pinned 0.0120 m | all 6 borders ≤ 1e-9 m against TiGL |
| `test_c2_ted_eta_approximation_is_bounded` | the span entry is `mapped`, so there is no "up to" to parse | span entries for aileron, flap and rudder are all `mapped` and exact (≤ 1e-9 m) |
| `test_x1_symmetric_fin_tilt` (GI-V10) | TE 0.01745 m (root) and 0.01047 m (tip); LE 2.2e-16 m | **Stays a strict xfail.** The limitation is real (E11). The reason was rewritten; `test_e11_*` checks the LE and the bound. |

### R2.2.3 Pass/fail per expectation

| ID | Result | Evidence (measured) |
|---|---|---|
| E1 (GI-V1) | **pass** | Seeds 1000–1259 (260 cases), giving 210 imported files and 630 exports (with hints, structural hints stripped, no hints). **0 failures:** every AIRFOIL block ≤ 299 points with no repeated point; no overflow, SEGSPL, LEFIND or SINVRT; finite CLtot; a loss entry for every section not written as `NACA`. Coverage: 5-digit NACA (70 cases); cambered 4-digit toward −y (59); dense foils of 300–60 001 points (50). 50 source files with a repeated point were refused with a typed error, as AVL itself STOPs on them. Slowest case 2.7 s. GI-V1 is fixed. |
| E2 (GI-V2) | **fail** | With hints: C1, C2, C3, C4 and C6 give 0 mismatches (every printed ST value, every control). Three failures: **C5 gives 178 mismatches** (GI-R2-A1); C7 gives 38, all aileron-related (GI-R2-A3); C7 with Xscale = 1 gives 0. Without structural hints: C1, C2 and C7 differ only through the listed camber loss (0 mismatches with NACA 0012); C4 gives 0; **C6 changes CLtot by +26.7 %** (GI-R2-A2); C3 changes Cma by 0.15 % (GI-R2-A4). The YDUPLICATE pair itself (GI-V2) is fixed. |
| E3 (GI-V14/15/16) | **fail** | Seed 20261210, 1018 cases. F1–F5 (967 cases): only ok or typed, ≤ 1.4 s, ≤ 28 MB. DAGs, cycles, depth and node limits, counts to 2^64, sparse accessors, data URIs and 839 wrong-type cases are all clean, so GI-V14, V15 and V16 are fixed. F6: 8 of 34 fail (GI-R2-B1, B2). F7: 6 of 9 exceed 2 GB (GI-R2-B3). F8: 5 of 8 exceed 10× (GI-R2-B4). |
| E4 (GI-V3) | pass, with GI-R2-A5 | Every control of a Ydupl ≠ 0 duplicate has an `approximated` "YDUPLICATE coupling" entry (stress.avl, C1, C7). The halves' roles differ (`main_wing` / `other`). |
| E5 (GI-V4) | **pass** (root); GI-R2-C2 at the tip | 18 tail variants (yaw ∈ {−8, 4, 12}°, pitch ∈ {−5, 3}°, roll ∈ {−10, 5, 20}°): root LE exact, root TE ≤ bound in all 18, bound/measured 1.0001–1.0052. The bound is **computed**: `vsp3._symmetric_root_te_deviation` cuts the TE generator at y = 0 by Newton's method, then `upper_bound_str` rounds up to 3 significant figures. The round-1 margin (0.03214 vs 0.0322 m) is therefore honest. |
| E6 (GI-V5) | **pass** | One `dropped` entry "SURFACE 'Wing' CDCL" at the SURFACE line. |
| E7 (GI-V6) | **pass** except GI-R2-C3 | 3 new CPACS files, 8 devices, 16 borders. TiGL's segment η does **not** depend on xsi (identical ≤ 1e-12 at xsi 0, 0.25, 0.5, 0.75 and 1), so an xsi-independent conversion is correct. Root → tip component segments, segment-referenced borders, a rotated wing and a component segment starting mid-wing: segment η ≤ 1e-12, spanwise error ≤ 1.4e-15 m. The tip → root component segment fails (≈ 0.5 m). |
| E8 (GI-V7) | **pass** except GI-R2-C1 | Measured on every loft ring at a section (two at a kink; round 1 took the first only). Rolls of 3°, 10° and −8° and a yawed wing: bound/measured 1.0005–1.19. One kink (r2_c WCS2_E): 8.41e-3 m against 0.00793 m. |
| E9 (GI-V8) | **pass** (deviation V-R2-2) | +3° jump; −5° with dihedral, chord, offset and foil changes; anhedral with a foil switch. Every junction is within its bound (worst 0.02052 vs 0.0206 m). Every other LE ≤ 1.2e-16 m, so the round-1 outboard 1.8e-3 m shift is gone. |
| E10 (GI-V9) | **pass** | Wing, single-fin and double-fin point masses with Position.y ≠ 0: < 1e-12 m. |
| E11 (GI-V10) | **pass**: the limitation is real and the bound is valid (deviation V-R2-3) | (a) `loft._section_frame`: on 200 random frames the chord's component along ŝ is < 1e-15. An untwisted XFLR5 tilted fin has exactly c·\|sin Tilt\| along ŝ (Tilt 4°, c 0.25: 1.743912e-2 both ways). The measured TE error is 2c·sin(\|T\|/2), within 1/cos(T/2) of the irreducible minimum (0.38 % at 10°). (b) Tilt −6°, 2°, 4° and 10°, with and without twist, 32 sections: LE ≤ 2.2e-16 m; TE ≤ bound (max ratio 0.9999); bound ≤ 10 × measured. |
| E12 (GI-V11) | **pass** | Fin root LE ≤ 1.1e-16 m on 5 files: round-1 verify and double_fin; new multi, double_fin3 and fin_rootdih (15° root dihedral, 4° twist). |
| E13 (GI-V12) | **pass** | 40 sections in 6 new files, plus the 3 round-1 files: every TE ≤ its bound against **my** port. Max measured/bound 0.99996 (verify Elevator root); loosest bound 1.20× measured. The bounds are the importer's own loft measurement × (1 + 1e-6), rounded up to 3 significant figures. They are valid because its reconstruction of XFLR5 agrees with my port: LEs ≤ 2.2e-16 m on all 14 files. |
| E14 (GI-V13) | **watertightness: pass; B-rep values: fail** | 12 shapes × STEP/IGES. All 24 closed cases are watertight (0 boundary, 0 non-manifold edges), including round 1's 4 failures. Tessellated volume is within δ·A/V everywhere (worst: IGES torus at 0.40 of the bound). Inertia is present for all. An open capless tube (78 boundary edges) withholds volume and inertia and gives the reason. B-rep values: analytic shapes ≤ 1e-12 (STEP) and ≤ 1.8e-9 (IGES). **Ellipsoid, fused T and lofted wing fail** (GI-R2-E1): wing −22.1 % (STEP) and −23.1 % (IGES). |
| E15 (GI-V17) | **pass** | 117 cases (39 per XML format: UTF-1, cp500/EBCDIC, utf-32, utf-7, non-text codecs, contradicting BOMs, invalid UTF-8, a NUL…): only ok or typed, max 0.017 s. |
| E16 (GI-V18) | parse: **pass** for realistic files, **fail** for face-heavy files (GI-R2-B5); attribution **confirmed** | Parse: 2.2–3.2× for vertex-heavy, triangle-soup and sphere files (the implementer's "4.3×" is the same order). End to end on realistic meshes: 16.5× (18.6 MB sphere) to 18.9× (4.4 MB sphere). 87–97 % of the growth after parsing is allocated in `aeroforge/geometry/mesh.py`, with the peak in `Mesh.topology` (236 MB of 306 MB traced at 18.6 MB). So "~20× from #27" holds. Face-heavy files parse at 24× (GI-R2-B5). |
| H2 | **partly fail** | "Lossless round trip" is withdrawn everywhere (docs, implementer report, PR body; the only remaining uses say "not a general lossless round trip"). The round-1 fuzzer (1600 glTF/GLB and 800 XFLR5 mutants) gives 0 untyped errors and 0 non-finite values, so the claim "1600 mutants: 0 untyped" holds. Every "up to X m" entry type was enumerated over every fixture: AVL has none; OpenVSP, CPACS and XFLR5 section orientation and the XFLR5 foil switch have them, and each now has an oracle test. Three claims fail: the foil-switch bound (GI-R2-D1), `_AVL_CAMBER_NOTE` (GI-R2-A6) and "Exact B-rep volume and area" (docs l.95 and l.266; GI-R2-E1). |

### R2.2.4 Verifier notes and deviations (round 2)

- **V-R2-1, E2 "without hints".** `hints=None` changes the vortex lattice (12 × 20 defaults), so "without hints" was run with the structural hints stripped (YDUPLICATE pairing, COMPONENT, inverted-NACA bookkeeping) and the lattice hints kept. Any difference can then only be structural. `hints=None` was exercised for loading in E1 (all 210 files load).
- **V-R2-2, E9.** "LE exact inboard and outboard of the junction" was mis-derived. XFLR5 itself has two different LEs at a zero-length panel: the c/4 twist pivot and the offset jump, e.g. 10 mm in zlp_minus5_dih. There, the reported bound (which covers both) is the criterion, and every other LE is held to 1e-12 m.
- **V-R2-3, E11(a).** "Component = c·sin(Tilt) to 1e-12·c" holds only for untwisted fins. With twist the c/4 pivot tilts ŝ, giving 0.99–1.01 × c\|sin T\|. The equality is asserted untwisted; with twist the irreducible-error inequality is asserted. This is a verifier derivation error, not a looser tolerance on the importer.
- **V-R2-4, E14.**
  - The ellipsoid's GTransform B-spline is 2.1e-8 below 4πabc/3, so it is checked against adaptive GProp.
  - A first E14 run used *default* GProp as its reference: the same inaccurate integrator as the importer, which hid GI-R2-E1. All GProp references are now adaptive (ε 1e-12), and the closed forms are cross-checked against them at 1e-9.
  - The IGES writer changes the revolved body's volume by −1.6e-6. For that case the reference is the file's own adaptive B-rep.
- **V-R2-5, E1.** First run, verifier errors fixed with the criteria unchanged:
  - my generator's spanwise vortex count was too low for AVL (8 refusals that the export reproduced faithfully);
  - my loss rule wrongly required a loss for imported inverted NACA, which the exporter correctly writes back as `NACA`.
- **V-R2-6, E3/E16 extrapolations.** "~13 GB" (GI-R2-B3) and "~9 GB" (GI-R2-B5) are linear extrapolations of measured points; every larger run was stopped by the 2–2.5 GB watchdog.
- **V-R2-7, round-1 misses.**
  - GI-R2-C2 was present on round 1's OpenVSP fixture (tip LE 2.5e-4 m) but went unmeasured; round 1 never checked Tail LEs.
  - Round 1 also took only the first loft ring at a kink, which hid GI-R2-C1.
- **Scope.** All 18 OpenVSP tail variants are committed (1.8 MB; OpenVSP writes random IDs, so the files cannot be generated from one template).

## R2.3 Defects found in round 2

Severity as in round 1. Every defect has a strict-xfail reproducer.

| ID | Severity | Component | Defect | Reproducer |
|---|---|---|---|---|
| GI-R2-A1 | **major** (introduced by the GI-V2 fix) | `export_avl` | `_abutting_components` gives a COMPONENT to every abutting wing whose hint is `None`. A source with two abutting SURFACEs and **no** COMPONENT keyword (AVL default: separate components) is therefore merged **even with hints**. CLtot 0.41103 → 0.52066 (+26.7 %), Cmtot −0.10926 → −0.13514, CDind 0.0111362 → 0.0088991; no loss entry. Fix: record "no COMPONENT" as a hint distinct from "unknown"; infer only without hints. | `verify_geometry_import_r2_avl.py::test_e2_c5_abutting_surfaces_without_component_keyword_with_hints` |
| GI-R2-A2 | **major** (by the pre-registered E2 rule) | `export_avl` | Without hints, the inferred COMPONENT grouping is never listed in `losses`. C6 (explicit components 1 and 2): CLtot +26.7 % silently. The grouping follows the AVL doc's advice; what is missing is the loss line. | `…r2_avl.py::test_e2_inferred_component_grouping_is_listed` |
| GI-R2-B3 | **major** | glTF | Instancing is bounded only by `max_triangles` (20 M), not by the bytes present. A 0.69 MB GLB with one 40 000-triangle mesh costs 266, 650 and 1175 MB with 10, 25 and 50 instancing nodes; 100 nodes exceeded the 2 GB watchdog in 1.8 s. ~590–650 B per instanced triangle end to end (≈ 116 B in the reader, the rest in `Mesh.topology`). | `verify_geometry_import_r2_safety.py::test_e3_f7_instancing_bounded` |
| GI-R2-E1 | **major** (a wrong value labelled exact) | `_cad_worker` | `brep_volume` and `brep_area` use `BRepGProp.VolumeProperties_s` / `SurfaceProperties_s` with the default fixed-order integration. On B-spline and boolean faces the result is wrong, yet it is reported as "OCP exact B-rep" (`mapped`). Lofted NACA 0012 wing: V −22.1 % (STEP) and −23.1 % (IGES). The report then blames the correct tessellation (−1.25 %) as "differs by 2.7e-1". Ellipsoid: V −4.4e-4 / −2.6e-3, A +3.5e-3. Fused T: +3.9e-6. With an open mesh it is the only volume offered. Fix: pass an ε (adaptive). The files themselves read back exactly. | `verify_geometry_import_r2_cad.py::test_e14_wing_brep_volume_reported_exact`, `::test_e14_brep_exact[*-{ellipsoid,tee,wing}]` |
| GI-R2-B1 | moderate | glTF | Each TRS/matrix member is checked for finiteness, but their product is not. Two nested nodes with scale 1e200 import successfully with `area = inf`; also one scale of 1e120, nested 1e308 translations and nested matrices. This breaks the round-1 rule "no successful import holds a NaN/inf". | `…r2_safety.py::test_e3_f6_transform_overflow_is_refused` |
| GI-R2-B5 | moderate | OBJ (+ #27 mesh) | Face records are not bounded by file size: `f 1 2 3 2 3 …` gives one triangle per 2 bytes. Parse is 24× the file size (4 MB → 97.7 MB, 16 MB → 386 MB). End to end, 4 MB → 932 MB (233×, 100 % in `Mesh.topology`); 16 MB exceeded 2.5 GB in 1.8 s. GI-V18 is fixed only for vertex-heavy and realistic files. Shares its cause with GI-R2-B3. | `…r2_safety.py::test_e16_obj_face_heavy_parse_within_10x` |
| GI-R2-C1 | moderate | CPACS import | At a kink the TE bound uses the nominal untrimmed sections; the loft's mitre trim slides the TE further. r2_c WCS2_E: 8.41e-3 m against "up to 0.00793 m" (6 % over). This is the GI-V4 mechanism, which was fixed only at a symmetric root. | `verify_geometry_import_r2_cpacs.py::test_e8_orientation_bound_covers_whole_section[r2_c-1]` |
| GI-R2-C2 | moderate (pre-existing, missed in round 1) | OpenVSP import | With `RotateAirfoilMatchDideralFlag = 0`, twist and dihedral, the importer twists sections in the x–z plane, but OpenVSP twists about the dihedral-rotated normal. Tip LE 8.22e-4 m off (= 0.25·c·sin 2°·sin 6°), not reported; the tip TE bound is exceeded in the 6 yaw −8° variants (0.1111 vs 0.109 m; 0.1288 vs 0.127 m). | `verify_geometry_import_r2_vsp3.py::test_e5_twisted_tip_le_exact_or_bounded`, `::test_e5_tip_te_within_bound[tail_-8_*]` |
| GI-R2-C3 | moderate (major by the letter, but the input does not conform: CPACS's fromElement is the inner border) | CPACS import | A component segment defined tip → root: the importer measures η from the tip, TiGL from the root-most element. aileronB lands at 0.630–0.921 instead of 0.551–0.843 (≈ 0.50 m at each end), reported `mapped`. The importer's formula taken root-first reproduces TiGL exactly. | `…r2_cpacs.py::test_e7_border_eta_exact_against_tigl[r2_b-aileronB-*]` |
| GI-R2-A3 | minor | AVL import/export | With SCALE Xscale ≠ 1 and a default hinge vector, AVL 3.52 scales the chord·Xhinge term twice (`amake.f`), so AVL's hinge axis is not the geometric hinge line. The import calls it `mapped`, and the export with hints moves it. C7: CLd[aileron] −5.9e-5 → −4.6e-5; CLb at 3° aileron −2.4 %. Undeflected values are identical. | `…r2_avl.py::test_e2_c7_scale_x_default_hinge_with_hints` |
| GI-R2-A4 | minor | `export_avl` | Without hints, a YDUPLICATE pair whose halves do not touch is written as two components; AVL's image shares its parent's (`LNCOMP(NNI) = LNCOMP(NN)`). C3: Cma 0.022428 → 0.022461; CDind 3 in the last printed digit; CLtot identical. No loss entry. | `…r2_avl.py::test_e2_without_hints_gap_pair` |
| GI-R2-A5 | minor | AVL import | The halves of a Ydupl ≠ 0 pair get different roles (`main_wing` / `other`), justified by an undocumented "one main wing per model" rule; the model accepts two main wings. | `…r2_avl.py::test_e4_ydupl_pair_roles_equal` |
| GI-R2-A6 | minor (H2) | `export_avl` loss text | `_AVL_CAMBER_NOTE` claims ΔCL +0.005 (+0.8 %), ΔCm +0.0007, with no geometry given. Three wings measure ΔCL +0.0053 to +0.0064 (+0.98 to +1.09 %), and ΔCm +0.0007, +0.0007 and −0.0002, so its sign depends on the wing. | `…r2_avl.py::test_h2_camber_note_claim_holds` |
| GI-R2-B2 | minor | glTF | An integer POSITION with `normalized: true` is read as raw integers (UBYTE: 255× too large; V = 2.73e6 instead of 4/3 m³), reported as mapped. Only spec-invalid files reach this path. | `…r2_safety.py::test_e3_f6_normalized_integer_position_not_silently_raw` |
| GI-R2-B4 | minor | glTF | glTF JSON has no element limit (XML does). An `extras` array of empty arrays costs 418 MB for a 16 MB file (25×) and 1569 MB for 60 MB, before any geometry is read. | `…r2_safety.py::test_e3_f8_json_amplification` |
| GI-R2-D1 | minor (H2) | XFLR5 import | The foil-switch bound is computed between the loft-normalised foils, but XFLR5 ends the inboard panel with the .dat foil as given. The normalisation rotates af4415.dat by 0.50°. glider.xml, y = 20: 0.006986 m measured against "up to 0.00594 m" (+18 %). The same rotation affects every section that uses such a foil, which the LE/TE orientation bounds cannot see (the O-1 mechanism, #27). | `verify_geometry_import_r2_xflr5.py::test_h2_foil_switch_bound_holds[glider.xml]` |

Round-1 defects: GI-V1 to GI-V9 and GI-V11 to GI-V18 are fixed on the round-1 reproducers and on the new configurations, with the exceptions above:
- the GI-V2 fix introduced GI-R2-A1;
- GI-V18 is fixed only for non-degenerate files (GI-R2-B5).

GI-V10 is a real representational limitation with a valid, nearly optimal bound. O-1 remains (#27).

Nits:
- Messages for non-text XML codecs leak Python text ("use codecs.decode()").
- glTF files with a perspective bottom row, both matrix and TRS on one node, or a misaligned bufferView offset are accepted (all spec-invalid).
- The XFLR5 fuzz prints NumPy RuntimeWarnings (xflr5.py:728, vsp3.py:768), although no import returned a non-finite value.

## R2.4 Status recommendation (round 2)

| Tier / format | Recommended status |
|---|---|
| Tier 1: AVL import | **verified**. GI-V3 and GI-V5 are fixed; GI-R2-A3 and A5 are minor. |
| Tier 1: AVL export | **not verified**. Every export loads (GI-V1 fixed), and YDUPLICATE pairs reproduce AVL exactly with hints (GI-V2 fixed). But the GI-V2 fix merges abutting surfaces that the source left in separate components (GI-R2-A1, +26.7 % CL with hints), and an inferred grouping is not listed as a loss (GI-R2-A2). |
| Tier 1: OpenVSP import/export | **verified** for GI-V4 (computed, honest bound, 18 variants). GI-R2-C2 (moderate, pre-existing) must be fixed or reported. O-1 remains (#27). |
| Tier 1: XFLR5 import | **verified**. GI-V8, V9, V11 and V12 are fixed. GI-V10 is a documented limitation with a valid bound. GI-R2-D1 is minor. |
| Tier 1: CPACS import | **verified against TiGL** for geometry and for exact η on root → tip component segments. GI-R2-C1 and C3 (moderate) are to fix or report. |
| Tier 2: STL | verified |
| Tier 2: OBJ | verified for geometry and for realistic memory (GI-V18 fixed there). GI-R2-B5 (moderate) for face-heavy files. |
| Tier 2: STEP, IGES | **tessellation verified** (GI-V13 fixed: 24/24 watertight, volume within bound, inertia present). The "exact B-rep" values are **not verified** (GI-R2-E1, major). |
| Tier 2: glTF/GLB | geometry verified. GI-V14, V15 and V16 are fixed (1018 + 1600 cases clean). **Not safe for untrusted input** until GI-R2-B3 (major) and GI-R2-B1 (moderate) are fixed. |
| Safety (XML, references, worker) | **verified**. GI-V17 is fixed (117 encodings). |

**Merge recommendation: changes requested (fix round 2).** All four round-1 majors are fixed on their reproducers and on new configurations. Four new majors block the merge:
- **GI-R2-A1:** a regression introduced by the GI-V2 fix;
- **GI-R2-A2:** a one-line loss entry would fix it;
- **GI-R2-B3:** a triangle budget tied to the bytes present, or a lower default;
- **GI-R2-E1:** adaptive GProp, or stop calling the values exact.

The moderates (B1, B5, C1, C2, C3) should be fixed or reported with correct bounds in the same round; the minors can follow. Every reproducer is a strict xfail, so each fix shows up as an XPASS in `scripts/check.sh`.

### R2.5 Gate

`bash scripts/check.sh` (under the host's shared CPU-job limit) on 69ee752 (the round-2 tests; this report is the only change after it) passed. It ran cargo fmt, clippy and test, uv sync, ruff, pytest, cargo deny, the licence audit, notices and pip-audit, and ended "All checks passed."

pytest: **1467 passed, 4 skipped, 38 xfailed, 0 XPASS, 240 s**.
- The 4 skips are the TiGL regeneration tests (round 1: 1; round 2: 3), which need `AEROFORGE_TIGL_PYTHON`. They ran and passed in R2.2 with TiGL set.
- The 38 xfails are 7 from other modules, O-1, GI-V10 and the 29 round-2 reproducers.

# Round 3: re-verification of fix round 2 (290c43c)

Verifier's report, round 3. Subject: feat/geometry-import at 290c43c. Branch:
verify/geometry-import-r3. The round-3 tests are in `tests/verify_geometry_import_r3_*.py`, their
fixtures in `tests/data/geometry_import_verify/r3/`, and the scratch campaign scripts in
`tests/data/geometry_import_verify/r3/tools/`.

## R3.1 Pre-registered expectations and pass/fail criteria (committed before running anything)

This subsection is committed before any round-3 check is run. The oracles are the same as in
round 2:
- AVL 3.52, built in this worktree with the project recipe; same tarball SHA-256, and the binary
  SHA-256 equals the other worktrees' build;
- OpenVSP 3.51.2 `vspscript`;
- TiGL 3.5.0, from the round-1 scratch micromamba environment, used read-only under Rosetta;
- the round-1 XFLR5 port;
- OCP, in the verifier's own fresh process. The closed forms are derived in the test files.

Every input below is written by the verifier, not taken from the implementer's fixtures. A
tolerance is never loosened after a run. Each failure is either a verifier error, with its
cause stated, or a defect with a strict-xfail reproducer.

### AVL (A1–A5, A6)

| ID | Expectation | Pass/fail criterion |
|---|---|---|
| R3-A1 | **With hints, round trip of AVL files.** Files: (a) mixed: surfaces with and without `COMPONENT`, with a YDUPLICATE surface before an unlabelled one, so its default index (`LNCOMP = ISURF`, ainput.f:305) counts the image (amake.f:736, 886); (b) an explicit `COMPONENT` equal to another surface's default index, so AVL merges them by number; (c) separate but abutting surfaces with no `COMPONENT`; (d) a whole aircraft with no `COMPONENT` at all (wing YDUPLICATE, tail YDUPLICATE, fin, a separate abutting winglet); (e) YDUPLICATE at Ydupl ≠ 0 with non-touching halves. | Every printed ST value at α 3°, β 2°, and with each control deflected in turn (control derivatives matched by name), is within 2 units of its last printed digit of AVL's output on the source (the round-1 A4 rule). The effective component partition of the exported file, computed by AVL's rules from the written text, equals the source's. |
| R3-A2 | **Without hints (structural hints stripped, lattice kept: V-R2-1), and for canonical models built by the verifier.** Any `COMPONENT` number the exporter writes that does not come from a hint is an inferred grouping. Also tested: a model that mixes hinted wings (from an AVL import) with wings that have no hint. | Every inferred group has a loss line naming its members. The effective partition of the written file (AVL's default index for each surface written without `COMPONENT`, images included) equals the partition the hints and loss lines state: no surface joins a group by number collision unless a loss line names it. Otherwise ST values within 2 units. |
| R3-A3 | **Hinge vectors.** SCALE Xscale ∈ {0.7, 1.6} with the default hinge vector, an explicit hinge vector with SCALE, a three-section control run with different Xhinge per section, and controls on a YDUPLICATE surface. | With hints: within 2 units, including CLd/Cmd per control and the deflected runs. A non-zero quirk angle has an `approximated` "hinge axis" entry. |
| R3-A4 | **YDUPLICATE pairs that do not touch,** without hints: Ydupl ∈ {−0.3, 0.8}, with dihedral and twist, also defined toward −y. | Written as one component with a loss line, or within 2 units. |
| R3-A5 | **Roles of pairs.** Pairs for a wing, a horizontal tail and a fin-like canted surface, at Ydupl 0 and ≠ 0. | Both halves have the same role. |
| R3-A6 | **The camber note's range.** It is re-measured on ≥ 4 of the verifier's own NACA 4412 wings at α 3° (rectangular, tapered and swept, high AR, low AR with dihedral and twist): `export_avl` coordinates against AVL's `NACA 4412` keyword. | The range holds if every wing lies inside the note's printed range, widened by half a printed unit: ΔCL ∈ [0.00495, 0.00645], ΔCL/CL ∈ [0.765, 1.095] %, ΔCm ∈ [−0.00025, 0.00075]. If it holds, the round-2 test asserts the range and its xfail is removed. Otherwise the xfail stays and the miss is reported. |

### glTF (B1–B4) and OBJ (B5)

| ID | Expectation | Pass/fail criterion |
|---|---|---|
| R3-B3a | **The budget's derivation.** "A stored triangle needs ≥ 18 B" is checked against the cheapest encodings the glTF 2.0 spec allows: indexed TRIANGLES with UNSIGNED_BYTE indices (3 B per triangle), TRIANGLE_STRIP/FAN (1 index per triangle), and several primitives sharing one accessor (JSON only). "≈ 0.6 KB end to end per produced triangle" is measured (peak RSS growth ÷ produced triangles) on ≥ 4 meshes. | The 18 B premise holds only if no conforming encoding is cheaper. The 0.6 KB figure holds if every measurement lies within 0.4–0.9 KB. |
| R3-B3b | **Peak memory under the budget.** Adversarial files: node fan-out, deep hierarchies (depth 64 chains), one mesh with many primitives sharing accessors, UNSIGNED_BYTE strips, sparse POSITION accessors without a bufferView (count ≫ bytes), and `KHR_draco_mesh_compression` / `EXT_meshopt_compression` as required and as optional extensions. Each runs in its own subprocess, with an RSS watchdog at 2.5 GB and a 60 s limit. | The round-2 F7 criterion stands: a file ≤ 2 MB is refused by a limit, or imports in ≤ 30 s and ≤ 1 GB peak RSS. Report the largest peak any accepted file reaches (measured, or extrapolated linearly from measured points, stated as such). Compressed extensions are refused with a typed error when required, and the geometry is otherwise taken from the plain accessors. |
| R3-B1 | **Non-finite refusal.** Finite inputs whose products overflow: nested scales, matrices, translations, and derived properties (coordinates around 1e103, so volume ~ x³ overflows, and around 1e62, so inertia ~ x⁵ overflows). The same for OBJ and STL coordinates. | No successful import holds a non-finite number anywhere in the model, its hints or its properties. Each refusal is a `GeometryImportError` subclass. |
| R3-B2 | **The fixture claim.** `gltf_fuzz.py` stores 510 in UNSIGNED_BYTE and 131070 in UNSIGNED_SHORT. Separately, every integer POSITION case (signed and unsigned, normalized and not, with and without `KHR_mesh_quantization` in `extensionsUsed`/`Required`). | Confirmed if the written bytes wrap. The fixture is fixed in its own commit. Refusing normalized POSITION is correct if core glTF 2.0 (§3.7.2.1, accessor POSITION: float VEC3) does not allow it; a non-normalized integer POSITION must likewise be refused or decoded per KHR_mesh_quantization, never read raw without the extension. |
| R3-B4 | **JSON pre-count.** Amplification shapes that avoid `[`, `{` and `,` (one huge string, number literal or escape sequence); nesting; GLB JSON chunks; a legitimate scene at `max_gltf_nodes` with TRS per node. | Peak RSS growth ≤ 10 × file size + 100 MB for every file ≤ 64 MB, with a typed refusal or success. Report-only: whether a legitimate file within every other limit is refused by the value count. |
| R3-B5 | **OBJ deduplication.** Correctness: simple meshes give exactly the triangles of the plain fan; consecutive repeated corners change neither area nor topology; non-simple polygons keep each distinct fan triangle once, and a report entry gives their count. Memory: (i) round-2 repeated-vertex lines; (ii) distinct short faces `f a b c`; (iii) long simple polygon lines (one triangle per index); (iv) one giant line (no newline); (v) non-simple lines with many distinct fan triangles (the `kept` set). 4 and 16 MB each, `read_obj` alone, then end to end. | Parse peak RSS growth ≤ 10 × file size (the E16 criterion). End to end: report the cost and its attribution (`aeroforge.geometry.mesh` against `aeroforge.io`). |
| R3-#27 | **Worst case of the topology step.** For each format that reaches `Mesh.topology` (STL binary and ASCII, OBJ, glTF/GLB, STEP/IGES tessellation): the largest triangle count a file within every limit can produce, × the measured bytes per triangle. | Report per format. If any format can drive the end-to-end peak above 2 GB from a file the limits accept, that is a finding for this PR's limits; the topology code itself belongs to #27. |

### CAD (E1)

| ID | Expectation | Pass/fail criterion |
|---|---|---|
| R3-E1a | **Analytic solids, STEP and IGES,** written in a fresh `python -I` process: torus (R 0.3, r 0.07); cone and truncated cone; a box with all 12 edges filleted, with V = (a−2r)(b−2r)(c−2r) + 2r·Σ(a−2r)(b−2r) + πr²·Σ(a−2r) + 4πr³/3 and A = 2Σ(a−2r)(b−2r) + 2πr·Σ(a−2r) + 4πr²; a B-spline `ThruSections` loft through 3 circles with r(z) quadratic, which is a surface of revolution with V = ∫πr² dz. The loft is first checked by sampling its surface against r(z) to 1e-9 m. | Volume and area against the closed forms: STEP rel 1e-9, IGES 5e-9 (IGES prints 10 digits). "Exact" (`brep_exact`) must imply that the value is within 1e-9 of the file's own B-rep: closed form for STEP; for IGES, my own adaptive GProp at ε 1e-13 in a separate process. |
| R3-E1b | **Open B-reps.** A box missing one face; a box whose top face is split, with a tiny piece (area ratio ~1e-8 to 1e-6) omitted; a cylinder without caps; each also translated 100 m from the origin. | No volume for any B-rep that still has free edges after sewing, and never "exact". |
| R3-E1c | **Cost.** STEP files with 100, 1000 and ≥ 3000 B-spline faces (a compound of lofted wings). Time of the B-rep step (re-run of the worker's `brep_properties` against the whole import). | Report. It is a finding if the new step pushes a file ≤ 64 MB past `cad_timeout_s` (600 s), or more than doubles the import time of a large file. |
| R3-E1d | **SIGSEGV isolation.** Malformed STEP files (truncated entities, zero weights, NaN or huge control points, degenerate B-spline faces) that reach the new integration code. | The parent always gets a typed error or a result. It never crashes and never hangs beyond the timeout. |

### CPACS (C1, C3), OpenVSP (C2), XFLR5 (D1)

| ID | Expectation | Pass/fail criterion |
|---|---|---|
| R3-C1 | **The kink TE bound with the mitre.** New CPACS wings: a gull (+12° → −6°), an inverted gull, a sweep change with taper, a twist jump at the kink, section rolls at the kink, and a 5-element wing with 3 kinks. | On every loft ring at a section, against TiGL: measured TE ≤ reported bound ≤ 10 × measured + 1e-6 m. |
| R3-C3 | **η from the root-most element.** Component segments root → tip and tip → root over full and partial ranges (from element 4 to 2 of a 5-element wing), starting mid-wing, and a wing whose segments are listed tip → root. Both directions. | Border spanwise position against TiGL ≤ 1e-9 m and segment η ≤ 1e-12; the entry is `mapped` only where that holds. |
| R3-C2 | **OpenVSP `RotateAirfoilMatchDideralFlag = 0`.** ≥ 6 combinations from dihedral {−10°, 6°, 25°} and twist {−4°, 3°, 8°}, with Twist_Location ∈ {0, 0.25, 0.7}, multi-section, with relative and absolute dihedral/twist. Each is built with `vspscript` and sampled with `CompVecPnt01` at each section, at w ∈ {0 … 1} (≥ 21 points). | LE ≤ 1e-9 m. Every sampled airfoil point is within the section's reported bound of the canonical point. |
| R3-D1 | **XFLR5 foil switch against the `.dat` foil.** New XFLR5 files with foil switches between `.dat` foils that need normalisation: a rotated chord line, an LE not at the origin, a chord ≠ 1, an open TE, and a foil that is already normalised. | Measured with the verifier's XFLR5 port (the inboard panel ends with the `.dat` foil as given): measured ≤ bound ≤ 10 × measured + 1e-6 m. |

### Regression

- Every earlier verifier and implementer suite passes, or is a strict xfail with a justified reason.
- Between cb4054d and 290c43c, the verifier's test files change only by marker removals. A diff
  read before this commit shows that this holds.
- `bash scripts/check.sh` (under the host's shared CPU-job limit) passes.
- The 4 TiGL tests pass with `AEROFORGE_TIGL_PYTHON` set.

## R3.2 Results

Run on 290c43c plus the verifier's round-3 commits. Round-3 tests:
- `tests/verify_geometry_import_r3_avl.py`
- `tests/verify_geometry_import_r3_safety.py`
- `tests/verify_geometry_import_r3_cad.py`
- `tests/verify_geometry_import_r3_geom.py` (CPACS, OpenVSP and XFLR5)

Fixtures are in `tests/data/geometry_import_verify/r3/` and the campaign generators in its
`tools/`.

Oracles:
- **AVL 3.52.** Built in this worktree with the project recipe; binary SHA-256 e57bb29d…
  (identical to the other worktrees' build).
- **OpenVSP 3.51.2** `vspscript`.
- **TiGL.** The round-1 scratch environment, read-only; it reports "3.5.0-rc1".
- **The round-1 XFLR5 port.**
- **OCP.** In fresh `python -I` processes.

### R3.2.1 Regression

- **Earlier suites.** Every round-1, round-2 and implementer geometry-import suite on 290c43c, unchanged, with
  `AEROFORGE_TIGL_PYTHON` set: **535 passed, 3 xfailed, 0 skipped, 234 s**. The 3 xfails are
  GI-R2-A6, O-1 and GI-V10. The 4 TiGL regeneration tests ran and passed.
- **Test edits in the fix round.** Between cb4054d and 290c43c the verifier's files changed only
  by marker removals. There were also two empty tables, `_GPROP_DEFAULT` and `_KINK_TRIM`/`_TIP_EXCEEDED`,
  each with a comment. No assertion, tolerance or helper changed. Round-1 verifier files are
  untouched.
- **GI-R2-B2 fixture.** The implementer's claim holds. `gltf_fuzz.py` stored (v + 1)·255 and
  (v + 1)·65535, which wrap: 510 → 254 and 131070 → 65534; the stored values read back as
  {0, 254, 255} and {0, 65534, 65535}. Fixed in its own commit (4de48d9): normalized unsigned
  values are now (v + 1)·(scale // 2) ∈ {0, 127, 254} and {0, 32767, 65534}. A glTF §3.11
  decode of the fixed bytes gives V = 4/3·(127/255)³ = 0.164714, and the round-2 test now
  compares against that. A refusal still passes the test.

### R3.2.2 Pass/fail per expectation

| ID | Result | Evidence (measured) |
|---|---|---|
| R3-A1 (with hints) | **pass** | Five new files: mixed COMPONENT, a default index colliding with an explicit one, three abutting surfaces, a whole aircraft with no COMPONENT, and YDUPLICATE at 0.8 and −0.3. Every printed ST value at α 3° and β 2°, with each control deflected, is within 2 units: **0 mismatches**. The exported files' component partitions equal the sources', including AVL's merge of Fin and Htail by number. GI-R2-A1 is fixed. |
| R3-A2 (without hints / cross-format) | **fail** (GI-R3-A1, GI-R3-A2) | Inferred groups do get loss lines, and GI-R2-A2 is fixed. But inferred COMPONENT numbers start at 1 and collide with AVL's default index (`LNCOMP = ISURF`) of any surface written without COMPONENT. That surface silently joins the group, and the loss line does not name it. Measured: d_aircraft (fin merged into the wing): CYtot −0.98 %, Cntot −1.18 %; e_ydup_gap (wing merged into the tails): Cltot −8.76 %, CYtot −7.0 %, Cmtot −1.22 %. **Cross-format export** (`export_avl(model)`): 8 of the 69 exportable fixtures, every XFLR5 plane with a double or cruciform fin. double_fin3: Cma +26.4 %, Cmtot −1.06 %; sym_fin: Clb +4.2 %, Cntot +1.0 %. A hinted model with one unhinted wing first collides the same way. Without hints a non-default source grouping is also lost without any statement (a_mixed: 41 values, CYtot −25 %; GI-R3-A2). |
| R3-A3 | **pass** | f_hinges (Xscale 1.6 on a 3-section aileron with Xhinge 0.70/0.75/0.80, Xscale 0.7 elevator, explicit hinge with SCALE 1.3/1/1.2): 0 mismatches with hints, including every control derivative and deflected run. `approximated` "hinge axis" entries give 2.74° and 1.03°; the explicit vector has none. GI-R2-A3 is fixed. |
| R3-A4 | **pass** (on its own criterion) | Each mirror pair (Ydupl 0.8 and −0.3, toward −y, with dihedral and twist) gets one component and a "mirror images about y = …" loss line. GI-R2-A4 is fixed, but in this file GI-R3-A1 also pulls the wing into the first pair's component. |
| R3-A5 | **pass** | Both halves have equal roles in every pair (wing, tails, canard, ventral; Ydupl 0, 0.8, −0.3). GI-R2-A5 is fixed. |
| R3-A6 | **fail**: the xfail stays (GI-R2-A6 open) | Six new NACA 4412 wings, α 3°, the exporter's 201 points against `NACA 4412`. ΔCL: +0.00566, +0.00393, +0.00682, +0.00292, +0.00569, +0.00531. ΔCL/CL: +0.98, +0.95, +1.00, +0.88, +1.00, +0.64 %. ΔCm: −0.00196, +0.00077, −0.00014, +0.00022, +0.00024, +0.00068. **5 of 6 wings are outside the note's range.** |
| R3-B3a | **fail** (the premise); the 0.6 KB figure **passes** | Measured end-to-end cost per produced triangle: 501–617 B, on 12 accepted files. But a conforming file stores a triangle in **1 B** (UNSIGNED_BYTE TRIANGLE_STRIP) or 3 B (UNSIGNED_BYTE TRIANGLES), not ≥ 18 B: a 2.0 MB strip file gives 2.09 M triangles with no instancing. |
| R3-B3b | **fail** (GI-R3-B3) | Files under the budget, peak RSS growth: 0.72 MB → 601 MB; 1.0 MB → 882 MB; **1.5 MB → 1313 MB; 2.0 MB → 1812 MB** (77 instances, 3.08 M triangles, 2.6 s); 2.0 MB with 5 primitives sharing accessors → 1502 MB; 2.0 MB depth-63 chains → 1390 MB; 2.0 MB UBYTE strip → 1013 MB; **4.0 MB → > 2.5 GB** (watchdog, 2.2 s). The budget reaches `max_triangles` at 13.3 MB: ≈ 12 GB extrapolated (0.6 KB × 20 M). Draco and meshopt: refused (typed) when required, read from the plain accessors when optional. |
| R3-B1 | **pass** | glTF node scale, nested scales and offsets; OBJ and ASCII STL coordinates from 1e60 to 1e300 (60 cases). Overflow of area, volume or inertia is refused with a typed error. No successful import holds a non-finite number (3e61 imports, V = 3.6e184, finite). GI-R2-B1 is fixed. |
| R3-B2 | **pass** for normalized; **fail** for raw integers (GI-R3-B2, minor) | The fixture claim is confirmed and fixed (R3.2.1). Normalized BYTE, UBYTE, SHORT and USHORT POSITION are refused, with or without KHR_mesh_quantization in extensionsUsed; with it in extensionsRequired they are refused as an unsupported extension. Non-normalized SHORT and UNSIGNED_INT POSITION without the extension import as raw integers, `mapped`, with no entry (UNSIGNED_INT is invalid even under KHR_mesh_quantization). |
| R3-B4 | **pass** | A 60 MB string → 181 MB; a 60 MB number literal → typed, 180 MB; 60 MB of `\u` escapes → 133 MB; 999 000 nested arrays → typed (RecursionError), 7 MB. Report-only: a legitimate 100 000-node TRS scene (`max_gltf_nodes`) has 1.6 M values and is refused by `max_gltf_json_values`, so the node limit cannot be reached with such files. A 60 000-node scene imports, 6.6 MB → 401 MB (instancing, within the B3 floor). GI-R2-B4 is fixed. |
| R3-B5 | **pass** for correctness and round 2's file; **fail** on a giant line (GI-R3-B5, minor) | Simple polygons give exactly the plain fan, consecutive repeats change nothing, and a bow-tie keeps its 2 distinct triangles with a counted `approximated` entry. Round 2's `f 1 2 3 2 3 …`: parse 0.1 MB, end to end 4.6–18.7 MB (was 932 MB). Parse peak: `f 1 2 3` lines 3.1–3.8×, `f 1 … 9` lines 8.6–9.2×, non-simple lines with 1000 distinct fan triangles 6.4–7.0×. **One face line holding the whole file: 13.6–15.3×.** `max_line_length` is enforced on continued lines only. |
| R3-#27 | **finding** (GI-R3-B6) | Measured end to end. STL binary at 64 MB: 1.34 M triangles, 903 MB. ASCII STL at 64 MB: 716 MB. OBJ `f 1 2 3` (8 B per triangle): 59×, 236 MB at 4 MB, 947 MB at 16 MB, ≈ 3.8 GB at 64 MB (the implementer's figure, confirmed). **OBJ `f 1 2 … 9`** (simple polygons, 2.6 B per triangle, ≈ 444 B per triangle end to end): 622 MB at 4 MB, > 2.5 GB at 16 MB, `max_triangles` reached at ≈ 55 MB, **≈ 8.9 GB**. glTF: **≈ 10–12 GB** at 13.3 MB (instancing) or 20 MB (strip). STEP/IGES: bounded by the tessellation deflection (δ = 1e-3 × diagonal); not driven past 1 GB here. The effective worst case is `max_triangles` × 0.45–0.6 KB ≈ 9–12 GB, reachable by OBJ and glTF files within every limit. |
| R3-E1a | **fail** (GI-R3-E1) | Pass against the closed forms (STEP 1e-9, IGES 5e-9), labelled exact: torus (STEP V +8.9e-16), cone, frustum, filleted box, and a rational B-spline surface of revolution with quadratic r(z) (V −9.0e-10, A −9.4e-10). **Fail on exact rational B-spline faces, labelled "exact to 1e-09" with estimated errors ≤ 5e-15:** NURBS sphere (STEP V −1.106e-9, A −1.106e-9); GTransform ellipsoid (0.4, 0.25, 0.15): A +2.32e-7; elongated ellipsoid (5, 0.6, 0.5): **A +1.51e-4**, V −1.11e-9. The area truth is Legendre's elliptic-integral formula, cross-checked by the fork with a 2-D Gauss–Legendre quadrature and by me with scipy `ellipeinc`/`ellipkinc` and `dblquad` (agreement ≤ 4.4e-16). Runs at ε 1e-12 and 1e-13 agree to ~1e-16, so the cross-check cannot see the bias. |
| R3-E1b | **fail** (GI-R3-E2, GI-R3-E3) | No volume for: a box missing a face, a capless tube, a box with a 2 mm hole, and a box with a 0.2 mm hole placed 100 m from the origin. **A volume is reported for boxes with 0.2, 0.1 and 0.03 mm holes** (closure 5.3e-7, 1.3e-7, 1.2e-8; V = 0.029999998857, 0.029999999714, 0.029999999974 against 0.03 closed). **Every open B-rep, in both formats, has `brep_exact = True`** and the text "exact to 1e-09 relative". Whether the volume is kept depends on where the shape sits. |
| R3-E1c | **fail** (GI-R3-E4) | Ruled lofted-wing compounds of 100, 1000 and 3000 faces (1.0, 10.1, 30.8 MB): 1.2, 7.0 and 19.9 s end to end, of which the B-rep step is 0.6, 6.0 and 17.8 s (86–90 %). `_free_edges` and sewing take ≤ 0.04 s. One dense B-spline face (a 60 × 60 grid, 0.2 MB) costs 46 s in `brep_properties`, 44 s of it in the closure pass, against ≈ 1 s to read and tessellate. 14 such faces (2.4 MB): 281 s; **32 faces (5.6 MB): 566 s = 94 % of `cad_timeout_s`**. |
| R3-E1d | **pass** | 9 malformed loft variants (zero, negative and huge weights; a huge pole; coincident poles; bad multiplicities; degree 0 and 99; a truncated file): each typed or finite in ≤ 2 s; no crash or hang. Side note: bad weights, multiplicities or degrees make OCP drop the side face silently, and the caps alone then import as "exact" (the E3 mechanism). |
| R3-C1 | **pass** | 4 new CPACS wings (gull +12° → −6° with a twist jump and 6° roll at the kink; inverted gull with a sweep change and taper; 5 elements with 3 kinks; a reversed chain). 19 sections, every loft ring, against TiGL: worst measured/bound 0.9993 (6.985e-4 against 6.99e-4 m), loosest bound 1.098× measured. GI-R2-C1 is fixed. |
| R3-C3 | **pass** | 26 borders: root → tip, tip → root (full, and 4 → 2 partial), mid-wing start 3 → 5, and 5 → 1. Spanwise error ≤ 9e-16 m, LE ≤ 4.5e-16 m, segment η ≤ 1e-12; all `mapped`. Oracle fact: on a segment chain listed tip → root, TiGL measures η from the chain's first element (the tip) whichever way the component segment is written, and so does the importer. GI-R2-C3 is fixed. |
| R3-C2 | **pass** | 6 OpenVSP wings, 16 sections: dihedral −10°, 6° and 25°; twist −4°, 3° and 8°; Twist_Location 0, 0.25 and 0.7; 1–3 panels; absolute and relative; one yawed 10°. LE ≤ 8.9e-16 m from OpenVSP's. All 121 points per section are within the section's bound (worst 0.9974 of it). At a symmetric root the bound is valid but loose (measured 0; bound 0.0105–0.0446 m). GI-R2-C2 is fixed. |
| R3-D1 | **pass** | 2 files (m and mm), 4 switches each between `.dat` foils that need normalisation: a 3° chord rotation, an LE offset, a 1.3 chord and an open TE. Measured against the round-1 port with the inboard `.dat` foil as given: ratios to the bound 0.198, 0.972, 0.861 and 0.710; each within 10×. GI-R2-D1 is fixed. |

### R3.2.3 Verifier notes and deviations (round 3)

- **V-R3-1, B1.** My first B1 run wrote NumPy reprs (`np.float64(1e+60)`) into the OBJ and STL
  text, so the importer correctly refused those cases as non-numeric. Fixed with `float()`
  before any case was judged; the criterion is unchanged.
- **V-R3-2, B3.** The 2.0 MB UNSIGNED_BYTE strip peaked at 1013 MB, under the 1024 MB
  criterion, so it XPASSed as a reproducer. It was replaced by the 1.5 MB instancing case
  (1313 MB). Its figure stays in the reason as evidence for the false 18 B premise.
- **V-R3-3, B4.** The 60 000-node TRS scene (6.6 MB → 401 MB) exceeds 10× + 100 MB, but its
  cost is produced geometry (480 000 triangles, under the 1 M floor), not JSON. It is counted
  under B3/B6, not B4.
- **V-R3-4, E1a IGES reference.** I pre-registered my own GProp at ε 1e-13 as the IGES
  reference. That integrator carries the same bias on rational faces, so it cannot certify
  anything. IGES is held to the closed form at 5e-9. The "exact implies within 1e-9" test is
  STEP-only, where 17-digit files make the closed form the file's own B-rep.
- **V-R3-5, correction to round 2 (V-R2-4).** The GTransform ellipsoid is an exact rational
  NURBS: its implicit residual, sampled, is 4.4e-16. Its "2.1e-8 below 4πabc/3" was GProp
  error. Round 2's `test_e14_brep_exact[*-ellipsoid]` uses adaptive GProp (ε 1e-12) as its
  reference, which is circular, so its pass does not hold. The round-3 tests replace it with
  the closed form. The round-2 file is unchanged.
- **V-R3-6, E1a loft.** A `ThruSections` loft through 3 circles is not an exact quadratic
  (8.7e-4 m off the profile), so I replaced it, as pre-registered ("first checked by
  sampling"), by a rational B-spline surface of revolution built directly. It matches r(z) to
  2e-16.
- **V-R3-7, E1b.** The pinhole box needed a hole ≤ 0.2 mm to come under the 1e-6 closure
  limit; 0.5 mm gives a spread of 3.3e-6.
- **V-R3-8, C1.** The measured value is max(TE, out of plane), as in round 2's E8, not TE
  alone. Both are within the bound.
- **V-R3-9, round-2 helper.** `foil_switch_case` in `verify_geometry_import_r2_xflr5.py` keeps
  the *last* foil-switch entry of a wing. That is right only for one-switch files, which every
  round-2 fixture is. The round-3 test parses the claim per station; the round-2 file is
  unchanged.
- **V-R3-10, A6.** As in round 2, the coordinates are `naca("4412", 100).selig()`, which is
  what `export_avl` writes (`_AVL_RESAMPLE_INTERVALS = 100`).

## R3.3 Defects found in round 3

Severity as in rounds 1 and 2: major if a total force or moment changes by > 1 %, if a wrong
value is labelled exact, or if a pre-registered safety criterion fails by a large factor. Every
defect has a strict-xfail reproducer.

| ID | Severity | Component | Defect | Reproducer |
|---|---|---|---|---|
| GI-R3-A1 | **major** | `export_avl` (`_abutting_components`) | Inferred COMPONENT numbers start at max(hinted) + 1, which is 1 with no hints. They ignore the default index `LNCOMP = ISURF` (ainput.f:305) of every surface written **without** COMPONENT, so such a surface silently joins the inferred group, and the loss line names only the inferred members. This hits the cross-format path: every XFLR5 plane with a double or cruciform fin exported to AVL merges the main wing into the fin pair (double_fin3 Cma +26.4 %, Cmtot −1.06 %; sym_fin Clb +4.2 %, Cntot +1.0 %). AVL files without hints: fin into wing (CYtot −0.98 %, Cntot −1.18 %); wing into tails (Cltot −8.8 %, CYtot −7.0 %, Cmtot −1.2 %). A hinted model with one unhinted wing collides the same way. Fix: write an explicit COMPONENT on every surface (fresh numbers for singletons), or number inferred groups above the count of surfaces written, images included. | `verify_geometry_import_r3_avl.py::test_r3_a2_inferred_groups_are_what_the_loss_lines_say[d_aircraft_nocomp, e_ydup_gap]`, `::test_r3_a2_cross_format_export_fin_pair_does_not_capture_the_wing[*]`, `::test_r3_a2_unhinted_wing_in_hinted_model_keeps_its_own_component` |
| GI-R3-B3 | **major** | glTF instancing budget | max(1 M, 1.5 × bytes) still lets a file ≤ 2 MB exceed 1 GB, failing round 2's pre-registered F7 criterion: 1.5 MB → 1313 MB, 2.0 MB → 1812 MB, 4.0 MB → > 2.5 GB. Its premise "a stored triangle needs ≥ 18 B" is false: an UNSIGNED_BYTE TRIANGLE_STRIP stores 1 B per triangle. The worst case is unchanged in size (`max_triangles` × 0.6 KB ≈ 12 GB), but is now reached by a 13.3 MB file instead of a 0.7 MB one. The 0.6 KB per triangle figure itself is right (501–617 B). | `verify_geometry_import_r3_safety.py::test_r3_b3_file_under_2MB_within_1GB[*]` |
| GI-R3-E1 | moderate (the GI-R2-E1 class: a wrong value labelled exact) | `_cad_worker` | On exact rational B-spline faces, adaptive GProp at ε 1e-12 and at 1e-13 converge to the same wrong value. The cross-check and OCP's estimate (≤ 5e-15) both miss it, and the tessellation check covers volume only. "Exact to 1e-09": NURBS sphere −1.1e-9 (V and A); ellipsoid A +2.3e-7; elongated ellipsoid **A +1.51e-4**. | `verify_geometry_import_r3_cad.py::test_r3_e1a_brep_against_closed_form[{step,iges}-{nsphere,ellipsoid,ellipsoid_long}]`, `::test_r3_e1a_exact_label_implies_1e9[*]` |
| GI-R3-E2 | moderate (contradicts the fix's claim that an open B-rep has no volume) | `_cad_worker.brep_properties` | The "pinhole" rule keeps a volume with free edges when the closure spread is ≤ 1e-6, and the spread is not counted in the error. With 0.03–0.2 mm holes the volume is reported, labelled exact. Moved 100 m away, the same box gets none. | `…r3_cad.py::test_r3_e1b_open_brep_has_no_volume[pinhole_*]` |
| GI-R3-E4 | moderate | `_cad_worker` (closure pass) | The closure check integrates every face again at ε 1e-10 against two references. A dense B-spline face costs ≈ 45 s against ≈ 1 s before this step existed; a 5.6 MB file takes 566 s (94 % of `cad_timeout_s`); the B-rep step is 86–90 % of the import time on lofted compounds. | `…r3_cad.py::test_r3_e1c_brep_step_does_not_dominate` (slow) |
| GI-R3-B6 | moderate (this PR's limits × #27's `Mesh.topology`) | OBJ, glTF limits | Files within every limit drive the end-to-end peak to `max_triangles` × 0.45–0.6 KB ≈ 9–12 GB: OBJ simple-polygon lines (2.6 B per triangle) reach 20 M triangles at ≈ 55 MB (16 MB already > 2.5 GB); glTF reaches it at 13.3 MB (instancing) or 20 MB (strip). STL stays < 1 GB at 64 MB. A default produced-triangle cap of ≈ 1.5 M (≈ 1 GB), configurable, would bound every format until #27 makes topology cheaper. | `…r3_safety.py::test_r3_27_obj_worst_case_end_to_end_within_2GB` |
| GI-R3-E3 | minor (H2) | `_cad_worker.tessellate` | `exact = not notes`, and no note looks at free edges when the volume is withheld. Every open B-rep gets `brep_exact = True` and "exact to 1e-09 relative" in its text. | `…r3_cad.py::test_r3_e1b_open_brep_never_exact[*]` |
| GI-R3-A2 | minor | `export_avl` | Without component hints, surfaces that are not grouped are written with AVL's default indices, and no loss line says so. A source whose grouping was not the default changes silently: a_mixed has 41 values outside 2 units, CYtot −25 %. The cause is inherent (no hint); a single loss line would satisfy the E2 rule. | `…r3_avl.py::test_r3_a2_nohints_default_components_are_stated` |
| GI-R3-B2 | minor | glTF | A non-normalized integer POSITION (SHORT; also UNSIGNED_INT, valid under no extension) without KHR_mesh_quantization is read as raw integers, `mapped`, with no report entry. | `…r3_safety.py::test_r3_b2_integer_position_without_quantization_refused_or_reported[*]` |
| GI-R3-B5 | minor | OBJ | `Limits.max_line_length` is enforced on continued lines only. One face line holding the whole file parses at 13.6–15.3× the file size (criterion ≤ 10×). | `…r3_safety.py::test_r3_b5_giant_line_parse_within_10x` |
| GI-R2-A6 | minor (H2), still open | `export_avl` loss text | The range "four wings: ΔCL +0.0050 to +0.0064 (+0.77 % to +1.09 %), ΔCm −0.0002 to +0.0007" does not hold on 5 of 6 new wings (ΔCL +0.0029 to +0.0068, +0.64 % to +1.00 %; ΔCm −0.0020 to +0.0008). State it as "measured on these wings" with the geometry, or as an order of magnitude (≈ +1 % CL, \|ΔCm\| ≲ 0.002). | `…r3_avl.py::test_r3_a6_camber_note_range_holds_on_r3_wings` (round 2's xfail also stays) |

Nits:
- **GI-R3-C4.** A CPACS wing whose segment chain is listed tip → root, with a flap whose steps run 0 → 30°, is refused with an internal pydantic message ("flap deflections are >= 0"): the reversed chain flips the sign. The error is typed and the input is unusual. Fixture `r3_rev_flap.xml`, no test.
- **Roles of split wing panels (pre-existing).** An abutting outer panel is inferred as `horizontal_tail` and a winglet as `v_tail` (c_abut_three_nocomp), or `other` (d_aircraft_nocomp). That changes no AVL output.
- **OpenVSP flag-0 bound at a symmetric root.** It is valid but loose (0 measured against 0.0105–0.0446 m), because the up-vector term is added to a root that the y = 0 cut makes exact.

Round-2 defects fixed and confirmed on the verifier's new inputs: GI-R2-A1, A2, A3, A4, A5, B1,
B4, C1, C2, C3 and D1. GI-R2-B2: the normalized path is fixed, and the fixture is corrected.
Partly fixed:
- GI-R2-B3 (GI-R3-B3);
- GI-R2-B5: fixed for repeated vertices (GI-R3-B5 and B6 remain);
- GI-R2-E1: fixed for the fixed-order integration and the lofted wing (GI-R3-E1–E4).

Open: GI-R2-A6.

## R3.4 Status recommendation (round 3)

| Tier / format | Recommended status |
|---|---|
| Tier 1: AVL import | **verified**. Hinge quirk reported (A3); pair roles equal (A5); component indices recorded exactly (A1). |
| Tier 1: AVL export **with hints** | **verified**. 0 mismatches on round 2's and round 3's files, including component collisions, gap pairs and scaled hinges. |
| Tier 1: AVL export **without hints / cross-format** | **not verified**: GI-R3-A1 (major). Twin/cruciform-fin XFLR5 planes, and any model whose first surface is a singleton before an inferred group, get a silently merged component. GI-R3-A2 and GI-R2-A6 are minor. |
| Tier 1: OpenVSP import/export | **verified**. GI-R2-C2 is fixed against OpenVSP on 6 wings and 16 sections. O-1 remains (#27). |
| Tier 1: XFLR5 import | **verified**. GI-R2-D1 is fixed. GI-V10 is a documented limitation. |
| Tier 1: CPACS import | **verified against TiGL**. GI-R2-C1 and C3 are fixed (19 sections, 26 borders). GI-R3-C4 is a nit. |
| Tier 2: STL | **verified**. Memory is bounded by the record size (< 1 GB at 64 MB). |
| Tier 2: OBJ | geometry and deduplication **verified**. Memory is **not bounded** for face-heavy files: GI-R3-B6 (moderate, with #27) and GI-R3-B5 (minor). |
| Tier 2: glTF/GLB | geometry, B1, B2 (normalized) and B4 **verified**. **Not safe for untrusted input**: GI-R3-B3 (major) and B6. GI-R3-B2 is minor. |
| Tier 2: STEP, IGES | tessellation **verified** (all analytic shapes watertight, within δ·A). Malformed input is isolated. The B-rep "exact" label is **not verified** (GI-R3-E1, E2, E3). The B-rep step's cost is GI-R3-E4. |
| Safety (XML, references, worker) | **verified**. Unchanged since round 2; the CAD worker isolates malformed STEP (E1d). |

**Merge recommendation: changes requested (fix round 3).** #42 merges after #18 and #27 in any
case. Blocking:
- **GI-R3-A1 (major).** A small change: give every written surface an explicit COMPONENT, or
  number inferred groups above the surface count. It affects the main cross-format use of
  `export_avl`.
- **GI-R3-B3 (major), with GI-R3-B6.** The byte-proportional budget alone does not keep small
  files small. A default cap on produced triangles across all reference formats (≈ 1.5 M ≈
  1 GB at the measured 0.45–0.6 KB per triangle, configurable) would close both until #27
  makes `Mesh.topology` cheaper. The "≥ 18 B per triangle" rationale should be removed.
- **GI-R3-E1 / E2 / E3.** These are the round-2 major's class: "exact" on values that are not.
  Options:
  - call the values "adaptive integration, estimated error …" instead of exact;
  - or gate "exact" on a check independent of GProp, which would also cover area;
  - and in either case: no volume, and never "exact", while free edges remain (or a closure
    spread ≤ 1e-9).

  GI-R3-E4 (cost) should be fixed in the same change: a cheaper closure test, or a time budget
  for it.

The minors (A2, B2, B5, A6) can follow. Every reproducer is a strict xfail, so each fix shows
as an XPASS in `scripts/check.sh`.

### R3.5 Gate

`bash scripts/check.sh` (under the host's shared CPU-job limit) on c08084a passed. That commit
holds the
round-3 tests; this report is the only change after it. The gate ran cargo fmt, clippy and test,
uv sync, ruff, pytest, cargo deny, the licence audit, notices and pip-audit, and ended "All
checks passed."

pytest: **1690 passed, 8 skipped, 51 xfailed, 0 XPASS, 442 s**.
- The 8 skips are the TiGL regeneration tests (round 1: 1; round 2: 3; round 3: 4). With
  `AEROFORGE_TIGL_PYTHON` set, all 70 TiGL-dependent tests in the three CPACS files pass, the 8
  included, with 0 skips.
- The 51 xfails:
  - 10 that the implementer's gate also listed (7 other modules, O-1, GI-V10, GI-R2-A6);
  - 41 round-3 reproducers: AVL 7, safety 6 and CAD 28. The CAD count includes the slow cost
    test.
- The round-3 files alone:
  - AVL: 12 passed, 7 xfailed;
  - safety: 29 passed, 6 xfailed;
  - CAD: 49 passed, 28 xfailed;
  - CPACS/OpenVSP/XFLR5: 84 passed (with TiGL).
