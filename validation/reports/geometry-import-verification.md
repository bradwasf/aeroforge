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
- **Regression.** Every round-1 verifier test passes or is a strict xfail with a justified reason. The diff of `tests/verify_geometry_import_*.py` between bf307a3 and 489f898 removes markers only and changes no assertion or tolerance. `cpu-slot.sh bash scripts/check.sh` passes.
