# Validation report: `aeroforge.io` — geometry import and export (two-tier parametric and reference import)

This is the implementer's report. Status: **implemented**. The independent verification is
`validation/reports/geometry-import-verification.md` (verify/geometry-import, changes requested);
the section *Fix round 1* at the end lists each defect it found, the fix and the test that
proves it. Claims in this report that the verification contradicted have been corrected.

- **Tolerances** were fixed before each check was run and are justified in the test docstrings.
- **Measured values** are copied from runs on 2026-12-10, on macOS arm64 with CPython 3.13, NumPy 2.x and cadquery-ocp 8.0.1.1. The runs were `uv run pytest tests/test_geometry_import_*.py` (86 tests, all passing) plus a measurement script that evaluates the same quantities and prints them.
- **Oracles:** AVL 3.52 (local build, `.tools/bin/avl`) and OpenVSP 3.51.2 (`vspscript`), both executed by the tests marked `oracle`.
- **Sources:** [AVL-DOC], [AVL-SRC], [OPENVSP-3.51], [XFLR5], [CPACS], [TIGL], [GLTF2], [LOC-STL], [OBJ-SPEC] (see `SOURCES.md`).
- **Fixtures:** `tests/data/geometry_import/PROVENANCE.md`.

## AVL (`tests/test_geometry_import_formats.py`)
| Check | Reference | Tolerance | Result |
|---|---|---|---|
| Section LEs, chords, twist = ANGLE + Ainc, TRANSLATE, η of controls, SgnDup → mirror, hinge → chord fraction | the fixture text, by hand | exact / 1e-12 deg / 1e-15 | pass |
| Units from `.mass` Lunit; `units="in"` without a `.mass` scales every length by 0.0254 | [AVL-DOC] | rel 1e-15 | pass |
| Import → `export_avl` (with hints) → import | identity | geometry and mass identical (airfoil ids compared by content) | pass, 0 losses on this fixture. This is not a general lossless round trip: the export lists its losses (see *Fix round 1*, GI-V1/GI-V2) |
| **Oracle:** AVL run on the original files vs AVL run on the files written from the canonical model (α = 3°, β = 2°, four controls deflected) | AVL 3.52 stability-derivative output | every printed value identical | **98 of 98 values identical** |
| **Oracle:** control signs, canonical → AVL *without* import hints | AeroForge sign convention (docs/conventions.md) | sign | CL_δflap > 0, Cl_δail < 0, Cm_δelev < 0, Cn_δrud < 0: pass |
| **Oracle (round 1):** the verifier's port-side cambered NACA 4412 surface and its YDUPLICATE 0.5 pair, exported without the hints that re-join pairs or restore the NACA keyword, same lattice | AVL 3.52 on the original files | every non-control value identical as printed | pass (NACA 4412 recognised from its coordinates; the split pair is written in one COMPONENT) |
| **Oracle (round 1):** NACA 23012 and a 401-point airfoil exported without hints | AVL loads it with no warning; 201 vs 281 points | AIRFOIL blocks ≤ 299 points; CL, CDind, Cm, CLa, Cma rel 2e-4 | pass: blocks 201 points |

## OpenVSP (`tests/test_geometry_import_formats.py`)
The OpenVSP 3.51.2 surface points in `oracle.json` are compared with the AeroForge lofted section rings (`build_mesh`):

- **LE:** distance from OpenVSP's w = 0.5 point to the ring polyline.
- **TE:** distance from the midpoint of the w = 0 and w = 1 points to the ring's TE midpoint.

| Check | Tolerance | Result |
|---|---|---|
| The 7 of 14 sections the import reports as mapped exactly | 1e-8 m | max LE 1.1e-16 m, max TE 5.5e-09 m |
| MainWing s1 (FileAirfoil at a twisted dihedral break) | ≤ reported bound 0.0017 m | LE 9.15e-04, TE 8.85e-04 |
| MainWing s2 (twist at the tip of a 12° panel) | ≤ 0.0004 m | TE 3.99e-04 |
| HTail s0, s1 (component pitched 2°) | ≤ 1.6e-05 / 0.000196 m (s0 bound tightened in round 1 from 0.000294: exact root cut at y = 0) | TE 1.595e-05 / 1.96e-04 |
| Vane s0, s1 (component rotated 10°/20°/30°) | ≤ 0.156 / 0.104 m | TE 1.553e-01 / 1.035e-01 |
| Wing2 s0 (root of a 3° dihedral panel, twisted) | ≤ 0.00128 m | TE 1.279e-03 |
| Bodies (Fuselage ellipse/superellipse/point, Boom with its x–z mirror copy): centre, width, height | 1e-12 m | max 4.4e-16 m |
| Control surfaces: η from u (t = u(N+2) − 1, linear in the LE y–z arc), chord fraction | 1e-12 | pass |
| `units="ft"` vs `units="m"` | rel 1e-14 | pass |
| FiveDigit with IdealCl = 0 → NACA 00tt; lofts | — | pass |
| Export → import round trip | LE, chord 1e-12 m; η 1e-12 | LE 2.2e-16 m, chord 0. The twist changes only where the export reports a loss: MainWing s1 4.0e-3°, HTail s0 8.7e-5°, Vane s0 0.28°, Wing2 s0 2.7e-3° |
| **Oracle:** export → OpenVSP reads it → its points vs the canonical loft | LE 1e-9 m; TE 1e-8 m except sections with a reported loss | LE 2.2e-16 m; TE ≤ 5.5e-09 m except MainWing s1 8.6e-04, HTail s0 1.6e-05, Vane s0 1.8e-02, Wing2 s0 1.3e-03 (all reported losses); bodies 4.4e-16 m |

The OpenVSP import report has 21 mapped, 30 approximated, 9 assumed, 9 dropped and 0 unsupported entries.

## XFLR5 (`tests/test_geometry_import_formats.py`)
| Check | Reference | Tolerance | Result |
|---|---|---|---|
| Tip LE: dihedral 10° on the outer panel, twist −2° about c/4, inches → m | by hand (formula in the test) | 1e-12 m | 0.0 |
| Tip TE vs the hand-computed XFLR5 TE | the reported bound, measured on the canonical loft since round 1 (4e-05 m) | ≤ bound | 1.93e-05 m |
| Tip twist | −2° | 1e-4° (section-plane difference) | −1.999981° |
| Zero-length panel (foil switch): the canonical model keeps the outboard XFLR5 section, with one bound covering both; "NACA 2412" foil name → NACA 2412; elevator tilt → twist −1.5° | fixture | exact / 1e-4° | pass |
| Fin foil inverted (XFLR5 fin upper side = +y) | [XFLR5] | — | pass |
| Point masses in grams; plane origin and wing-relative positions (full wing Position since round 1, GI-V9) | fixture | 1e-15 | pass |
| Missing foil file → clean error naming the foil | — | — | pass |

## CPACS (`tests/test_geometry_import_formats.py`)
| Check | Reference | Tolerance | Result |
|---|---|---|---|
| Wing LEs from chained positionings (sweep 6°/14°, dihedral 4°) + absLocal translation | by hand: L(sin φ, cos φ cos ν, cos φ sin ν) [CPACS], [TIGL] | 1e-12 m | 0.0, 0.0, 0.0 |
| Chords 1.6/1.2/0.7; twists 0/−1/−3° from Rx(4°)·Ry(θ) section rotations | by hand | 1e-12 m / 1e-9° | twist deviation ≤ 4.9e-15° |
| Flap η in segment 0 → whole-wing η by arc length; chord fraction 1 − xsi | by hand | 1e-12 | pass |
| Aileron limits −20/+15° (sign kept); rudder on a wing rolled 90° (sign reversed, reported) | hinge direction | exact | pass |
| Fuselage stations (x, width, z) | by hand | 1e-12 m | pass |
| `units="ft"` on a CPACS file | — | error | pass |

The CPACS import report has 23 mapped, 6 approximated, 4 assumed, 0 dropped and 0 unsupported entries (round 1; before: 20/9/4/0/0). All control-surface spans are now mapped (component-segment η converted exactly); the root element `w0_el` is approximated "up to 0.00893 m" (its Rx(4°) element plane against the y = 0 root cut, previously not reported).

The XFLR5 glider report has 8 mapped, 12 approximated, 5 assumed, 3 dropped and 1 unsupported entries (round 1; before: 12/7/5/3/1): the section bounds are now one entry per station, measured on the loft.

## Reference geometry (`tests/test_geometry_import_reference.py`)
The box is x ∈ [0, 2], y ∈ [−0.5, 0.5], z ∈ [0, 0.5] m with a mass of 10 kg. Its exact values are A = 7 m², V = 1 m³ and I = (1.041667, 3.541667, 4.166667) kg·m².

| Format | Tolerance | Area err | Volume err | Inertia rel. err |
|---|---|---|---|---|
| STL binary (mm), STL ASCII (mm), OBJ (mm, quads) | rel 1e-12 | 0 | 0 | 6.7e-16 |
| glTF (external buffer), glTF (data URI), GLB, all +Y up → structural | rel 1e-12, bounds 1e-12 m | 0 | 0 | 6.7e-16 |
| STEP (mm) via OCP | rel 1e-12 | 0 | 0 | 2.2e-16 |

| Check | Reference | Tolerance | Result |
|---|---|---|---|
| Cylinder r = 0.2 m, h = 1.5 m (STEP and IGES): B-rep volume and area | πr²h, 2πrh + 2πr² | rel 1e-9 | STEP 2.2e-16 / 5.8e-14; IGES −1.1e-16 / 2.2e-16 |
| Same, tessellated (deflection 1.6e-3 m) | same | rel 0.01 | V −5.07e-03, A −1.72e-03, Ixx −5.06e-03, Iyy −2.56e-04 |
| Open box (top removed) | 4 boundary edges | exact | area 5 m² only; volume/inertia withheld and reported |
| `frame="y_up"` on an STL | glTF rotation | 1e-12 m | pass |
| Units: required for STL/OBJ; declared and checked for STEP | — | error on conflict | pass |
| Loft of the AVL model written as STL (float32), attached and compared | `compare_with_model` | max distance ≤ 1e-6 m; area rel 1e-6 | pass |
| Project use case: byte-exact copies under `imports/<sha256>/`, draft revision, AI import leaves the head unchanged, reference file path rewritten, log chain intact | — | — | pass |
| CLI: text and JSON output, `-o` model, exit 3 on import error, 2 on usage error | — | — | pass |

## Safety and fuzzing (`tests/test_geometry_import_safety.py`)
| Check | Result |
|---|---|
| Entity expansion ("billion laughs") in explane/cpacs/Vsp_Geometry roots | `UnsafeInputError` in < 5 s |
| XXE `SYSTEM "file://…"` | refused; the file's content never appears |
| External DTD | refused; a bare `<!DOCTYPE explane>` is accepted |
| XML depth > 128, element count limit, file size limit | `LimitExceededError` |
| References `../`, `sub/../../`, absolute, `http:`, `file:`, NUL; symlink escape; AVL AFILE `../`; glTF buffer URIs | `UnsafeInputError`; allowed only with `allow_outside_paths=True` |
| STL triangle count 2³¹ in the header; triangle limit; OBJ index out of range; OBJ relative indices and line continuation; glTF accessor out of bounds, node cycle, required extension | clean errors / correct result |
| Seeded fuzzing (truncation, byte corruption, chunk removal) of the 9 text/mesh/glTF fixtures | 531 mutants: 62 imported, 469 typed `GeometryImportError`, 0 other exceptions; slowest 0.01 s. This small campaign missed the untyped glTF and XML errors that the verifier's 3600-mutant campaign found (GI-V16, GI-V17); after round 1 the verifier's fuzzer gives only successes or typed errors (see below) |
| Fuzzing of STEP and IGES (8 mutants each) | 3 imported, 13 clean errors. One IGES mutant killed the OCP reader with a signal; the isolated worker turned it into `GeometryImportError`. In-process reading crashed the interpreter (exit 139) on a STEP mutant during development, which is why the worker exists. |

## Full suite
`uv run pytest -q`: 1075 passed, 7 xfailed (pre-existing reference findings R-1/R-2 and defect RC1 of other modules), in 160 s. `bash scripts/check.sh` (cargo fmt/clippy/test, ruff, pytest, cargo deny, licence audit, notices, pip-audit): all checks passed; its pytest step took 450 s at a load average of about 100.

## Not checked (limitations)
- This branch's own XFLR5 and CPACS tests use hand-derived values. The verifier's tests (merged into this branch) use a port of XFLR5's surface construction and TiGL 3.5.0; no XFLR5 binary output was used.
- OpenVSP versions other than 3.51.2 were not tested.
- No real third-party aircraft files were imported. All fixtures are self-authored (downloaded geometry files are treated as untrusted data and lack a redistribution licence).

## Fix round 1 (response to `geometry-import-verification.md`)

Each defect has a strict-xfail reproducer in the verifier's tests (`tests/verify_geometry_import_*.py`, merged from verify/geometry-import bf307a3). A fix shows as XPASS; the marker was then removed, and test bodies were not changed. Runs: 2026-12-10, macOS arm64, cadquery-ocp 8.0.1.1, AVL 3.52, OpenVSP 3.51.2.

| ID | Defect | Fix | Measured after the fix | Test that proves it |
|---|---|---|---|---|
| GI-V1 | `export_avl` wrote 321-point AIRFOIL blocks (5-digit NACA, cambered NACA on surfaces defined toward −y); AVL 3.52 aborted | Blocks ≤ 299 points (ainput.f IBX = 300): NACA → 201 coordinates; longer lists reduced to source points (no interpolation, which repeated the lower TE point and made AVL's SEGSPL stop); repeated points removed. The importer's "NACA xxxx inverted" airfoil is recognised (hint or exact coordinates) and written as AVL's NACA keyword again. The loss text states AVL's coordinate camber effect | Port-side case: identical AVL output. 23012 and a 401-point airfoil: 201-point blocks, no AVL warning, 201 vs 281 points within 2e-4. AVL's own coordinates-vs-NACA camber: ΔCL +0.005 for NACA 4412 (stated as a loss) | `verify_geometry_import_avl.py::test_a4_export_of_port_side_cambered_surface_loads_in_avl`; `test_geometry_import_formats.py::test_avl_export_coordinates_respect_avl_point_limit`, `::test_avl_export_port_side_cambered_and_split_pair_without_hints` |
| GI-V2 | A YDUPLICATE (y ≠ 0) pair was exported as two surfaces in separate COMPONENTs: CL −16 %, no loss | Pair recorded in `solver_hints` and re-joined as one YDUPLICATE surface when the halves are still mirror images (else a loss). Without hints, wings that join edge to edge go in one COMPONENT; this was the cause of the CL change | With hints: CLtot 0.27395 = original. Without the pair hint: every non-control value identical as printed (two surfaces, COMPONENT 1) | `…avl.py::test_a4_export_of_ydupl_nonzero_preserves_avl_results`; `…formats.py::test_avl_export_port_side_cambered_and_split_pair_without_hints` |
| GI-V3 | Ydupl ≠ 0: the control coupling was lost silently; the duplicate took the main-wing role | Every control of a pair is reported as approximated ("YDUPLICATE coupling"); the defined half carries the pair's role and the duplicate becomes "other" (reported) | — | `…avl.py::test_a3_ydupl_control_coupling_loss_is_reported` |
| GI-V5 | Surface-level CDCL had no report entry | Reported as dropped (kept in hints) | — | `…avl.py::test_a6_surface_level_cdcl_is_reported` |
| GI-V4 | OpenVSP yawed, pitched and rolled symmetric tail: root TE bound exceeded | Exact distance from the source TE to the canonical TE cut at y = 0 | Tail s0: 0.03214 m measured, bound 0.0322 m. Own trainer HTail s0 bound tightened from 2.94e-4 to 1.6e-5 m (measured 1.595e-5) | `verify_geometry_import_vsp3.py::test_v2_yawed_symmetric_root_within_bound` |
| GI-V6 | CPACS component-segment η had no bound | Component-segment η converted exactly by the CPACS definition (mid-chord-line arc length → segment η → canonical η); the entry is now "mapped" (maintainer decision: exact over bounded) | Border error against TiGL 0.0 m for aileron, flap and rudder (was 0.0120 m); segment η agrees with TiGL to 1.5e-16 | `verify_geometry_import_cpacs.py::_ted_span_errors` via `test_c2_ted_eta_measured_against_tigl` and `test_c2_ted_eta_approximation_is_bounded`: both now carry a strict xfail marker (bodies unchanged) because they pin the pre-fix 0.012 m approximation and its "span" entry; for the round-2 verifier to update |
| GI-V7 | CPACS orientation bound measured only at the TE (roll about the chord missed) | Bound = max(TE deviation, every profile point's distance from the canonical plane × 1.01) | W1S1/S2/S3: 2.47e-3 / 5.08e-3 / 1.63e-2 m vs 0.0025 / 0.00514 / 0.0165 m | `…cpacs.py::test_c2_orientation_bound_covers_whole_section` |
| GI-V8 | XFLR5 twist jump at a zero-length panel merged silently | XFLR5's construction reproduced (panel ends twisted about c/4, chained by y–z translation); one bound covering both XFLR5 sections, plus the foil change | y = 20 TE 7.09e-3 m vs bound 0.0071; next section LE 1.1e-16 m (was 1.8e-3) | `verify_geometry_import_xflr5.py::test_x1_zero_length_panel_twist_jump_within_bound` |
| GI-V9 | XFLR5 wing point masses ignored Position.y | Full Position used; false report text corrected | 5.6e-17 m (was 0.0381) | `…xflr5.py::test_x1_wing_point_mass_uses_full_position` |
| GI-V10 | XFLR5 symmetric-fin Tilt dropped with no entry | Tilt applied about y after the −90° roll; reported. The in-plane chord rotation cannot be represented (canonical sections contain x̂): TE bound c·2·sin(Tilt/2) | LE ≤ 2.2e-16 m; TE 1.745e-2 / 1.047e-2 m vs bounds 0.0175 / 0.0105 | `…xflr5.py::test_x1_symmetric_fin_tilt` **stays strict xfail** (asserts TE ≤ 1e-7, not representable) |
| GI-V11 | XFLR5 fin root twisted about the panel normal | Root twisted about (0, 0, 1) for all wings, as XFLR5 | 0.0 and 1.4e-17 m (was 9.1e-5 / 2.3e-4) | `…xflr5.py::test_x1_fin_root_le`. Note: the verifier's non-xfail `test_x1_double_fin_halves` asserts the old 2.3e-4 value; it now carries a strict xfail marker explaining this (body unchanged), for the verifier to update |
| GI-V12 | XFLR5 root bound 27× the measured deviation | Bounds measured on the canonical loft (mitre plane at joints, y = 0 at a symmetric root), rounded up | Main wing 1.684e-5 vs 1.69e-5; elevator 4.620e-5 vs 4.62e-5 (all verifier sections ≤ 1.01×) | `…xflr5.py::test_x1_root_bounds_tight` |
| GI-V13 | STEP sphere and IGES curved solids not watertight | Faces sewn before meshing (tolerance max(1e-6·diag, 2 × shape tolerance) ≤ deflection); zero-area pole triangles removed after welding; if still open, volume and inertia withheld with the reason | All 8 verifier shapes watertight. Volume error: STEP cylinder/sphere/torus −4.32e-3 / −5.06e-3 / −7.25e-3, IGES −4.34e-3 / −2.30e-3 / −1.28e-2, each within δ·A/V | `verify_geometry_import_reference.py::test_r3_cad_tessellation_watertight_and_bounded[step-sphere, iges-cylinder, iges-sphere, iges-torus]` |
| GI-V14 | glTF node DAG: exponential traversal | Disjoint trees required (cycles, shared children, repeated scene nodes refused); each node visited once | 30-level DAG refused in 3 ms, +0.3 MB | `verify_geometry_import_safety.py::test_s3_gltf_node_dag_does_not_hang` |
| GI-V15 | glTF allocation from declared counts (8.2 GB) | Byte ranges checked against the bytes present before allocating; no-bufferView and sparse accessors refused; strips and fans vectorised | Counts 1e6 and 2e7 refused in 2 ms, +0.3 MB (were 0.47 / 8.2 GB) | `…safety.py::test_s3_declared_count_does_not_allocate` |
| GI-V16 | Wrong JSON types → `AttributeError` | Member-by-member type checks (JSON integers, indices, required members); last-resort typing | Verifier fuzzer, seeds 1 and 2 (1600 glTF/GLB mutants): 74 imported, 1526 typed errors, 0 other | `…safety.py::test_s3_wrong_json_types_are_typed` |
| GI-V17 | Unknown XML encoding → `LookupError` | `LookupError`/`ValueError` from the parser → `GeometryImportError` | — | `…safety.py::test_s1_unknown_xml_encoding_is_typed[xflr5, cpacs, vsp3]` |
| GI-V18 | OBJ peak RSS 34× the file size | Stream parse into flat arrays; unused vertices dropped (reported) | 4.3× (16 MB file: 65 MB, was 553 MB). Documented: end-to-end on a dense mesh about 20×, dominated by `aeroforge.geometry.mesh` topology/area/volume (about 430 B per triangle, #27's module) | `…safety.py::test_s3_obj_memory_proportional` |
| O-1 | Cambered-NACA LE normalisation (geometry module) | Not in this PR (#27's fix round) | — | `…vsp3.py::test_v1_cambered_naca_root_te` stays xfail |

**Gate (round 1).** `bash scripts/check.sh` (under the host's shared CPU-job limit): all checks passed; pytest 1 skipped (TiGL re-run, needs `AEROFORGE_TIGL_PYTHON`), 12 xfailed (7 that were already xfail before this branch, in other modules, plus O-1, GI-V10, `test_x1_double_fin_halves` and the two CPACS η tests that pin the pre-fix approximation), 0 XPASS; 1254 passed (after the exact-η change).

**Claims corrected (H2).**
- "AVL: lossless round trip" is withdrawn. The AVL export reproduces AVL's results on the tested fixtures; in general it lists its losses.
- "Approximated (with a bound)": an entry that states "differs by up to X m" or "up to X m" carries a bound that holds against an oracle (OpenVSP, TiGL, the verifier's XFLR5 port). Other approximations (roles, spline vs linear lofting, η parametrisation without a stated offset) are reported without a bound and are not claimed as bounded. A bound that could not be measured says "not quantified".
- "Fuzzing: clean errors only" now refers to the round-1 runs above. The original 531-mutant campaign was too small to find GI-V16 and GI-V17.

## Fix round 2 (response to the round-2 verification, `geometry-import-verification.md` R2.3)

The verifier's round-2 reproducers (`tests/verify_geometry_import_r2_*.py`, merged from verify/geometry-import-r2 cb4054d) were run unchanged; a marker was removed only where its test now passes. Runs: 2026-12-10, macOS arm64, cadquery-ocp 8.0.1.1, AVL 3.52, OpenVSP 3.51.2, TiGL 3.5.0.

| ID | Defect | Fix | Measured after the fix | Test that proves it |
|---|---|---|---|---|
| GI-R2-A1 | Abutting surfaces with no COMPONENT keyword were merged into one component even with hints (CL +26.7 %) | The importer records each surface's effective AVL component index (the keyword, or AVL's default `LNCOMP = ISURF`, counting YDUPLICATE images, which share their parent's index) in `solver_hints`; the export writes it back as `COMPONENT n`. Grouping is inferred only for wings that have no hint | C5 with hints: every AVL value (all cases, every control deflected) within 2 printed units of the source file (was CLtot +26.7 %) | `verify_geometry_import_r2_avl.py::test_e2_c5_abutting_surfaces_without_component_keyword_with_hints` |
| GI-R2-A2 | An inferred COMPONENT grouping was not listed in `losses` | Each inferred group adds a loss line naming the wings, the component number and the effect (one composite surface vs AVL's default separate components) | C6 without hints: the loss line is present | `…r2_avl.py::test_e2_inferred_component_grouping_is_listed` |
| GI-R2-A3 | SCALE Xscale ≠ 1 with a default hinge vector: AVL's double-scaled hinge axis reported as `mapped` and moved on export | AVL's effective per-section hinge vectors (amake.f; explicit vector × XYZSCAL, default vector reproduced with AVL's double scaling) are stored in the hint and written explicitly; when the axis is not the geometric hinge line, "… hinge axis" is reported as approximated with the angle | C7 with hints: every AVL value, including CLd[aileron] and the deflected-aileron runs, within 2 printed units of the source file | `…r2_avl.py::test_e2_c7_scale_x_default_hinge_with_hints` |
| GI-R2-A4 | Without hints, a YDUPLICATE pair whose halves do not touch was written as two components | Mirror images about a plane y = c (a wing lying in the plane excluded) are grouped with edge-to-edge joins; the grouping is reported (A2) | C3: the pair is written in one component, as AVL's image shares its parent's, and the grouping is reported | `…r2_avl.py::test_e2_without_hints_gap_pair` |
| GI-R2-A5 | The halves of a Ydupl ≠ 0 pair got different roles | Both halves get the pair's role; the "duplicate role" entry is removed | Roles equal | `…r2_avl.py::test_e4_ydupl_pair_roles_equal` |
| GI-R2-A6 | Camber note: ΔCL +0.005 (+0.8 %), ΔCm +0.0007, no geometry | Note rewritten with the measured range: AVL 3.52, NACA 4412, α = 3°, four wings: ΔCL +0.0050 to +0.0064 (+0.77 % to +1.09 %), ΔCm −0.0002 to +0.0007 (sign depends on the wing) | — | `…r2_avl.py::test_h2_camber_note_claim_holds` **stays strict xfail**: its body asserts the old note's single figures against the verifier's wings; the note no longer makes that claim |
| GI-R2-B1 | Products of finite glTF transforms could overflow (area = inf) | Every world matrix, transformed vertex and derived area, volume, centroid and inertia is checked; non-finite → `GeometryImportError` | Nested scale 1e200, 1e120, nested 1e308 translations, nested matrices: all refused | `…r2_safety.py::test_e3_f6_transform_overflow_is_refused`; `test_geometry_import_safety.py::test_gltf_transform_overflow_refused` |
| GI-R2-B2 | Integer POSITION with `normalized: true` read raw | Refused with a typed error (normalized POSITION is KHR_mesh_quantization, not core glTF 2.0). Fixture note: `gltf_fuzz.py` writes 510 into UNSIGNED_BYTE and 131070 into UNSIGNED_SHORT, so the stored values wrap; a correct normalized reading gives 0.1647 m³, not 4/3, so a refusal is the only outcome the fixture can confirm | Refused | `…r2_safety.py::test_e3_f6_normalized_integer_position_not_silently_raw`; `test_geometry_import_safety.py::test_gltf_normalized_integer_position_refused` |
| GI-R2-B3 | glTF instancing bounded only by `max_triangles` (0.69 MB file → > 2 GB) | Triangles and vertices produced by node instancing are capped at max(`Limits.gltf_triangle_budget_floor` = 1 M, `Limits.max_gltf_triangles_per_byte` = 1.5 × bytes present), never above `max_triangles`/`max_vertices`; above it `LimitExceededError` names the field. Factor: a stored triangle needs ≥ 18 B (3 × UINT16 index + shared vertices ≈ 0.7 MB for 40 000 triangles), so 1.5/B allows ≈ 27× instancing of the densest file; at ≈ 0.6 KB end to end per produced triangle the peak stays near 1 GB at the floor and ≈ 0.9 KB per file byte above it | 0.72 MB file, 40 000 triangles: 25 nodes import in 651 MB peak; 27 in 601 MB; 28, 50 and 100 nodes are refused in 0.01 s at 41 MB | `…r2_safety.py::test_e3_f7_instancing_bounded`; `test_geometry_import_safety.py::test_gltf_instancing_peak_memory_bounded_by_bytes_present[50, 100]`, `::test_gltf_instancing_budget_names_the_limit` |
| GI-R2-B4 | glTF JSON had no element limit | Values counted with a byte scan before `json.loads`; above `Limits.max_gltf_json_values` (1 M) refused | 16 MB `extras` file refused at 16 MB peak (was 418 MB) | `…r2_safety.py::test_e3_f8_json_amplification`; `test_geometry_import_safety.py::test_gltf_json_value_limit` |
| GI-R2-B5 | OBJ face records not bounded by file size (`f 1 2 3 2 3 …`) | Repeated consecutive corners count once; a face that repeats a vertex keeps each distinct triangle once (reported). The remaining end-to-end cost is `Mesh.topology` in `aeroforge.geometry.mesh` (#27's module, not changed here) | 4 MB face-heavy file: parse 0.1 MB (was 97.7 MB), end to end 4.6 MB (was 932 MB). Note for #27: `Mesh.topology` costs ≈ 300–600 B per triangle; a 4 MB OBJ of distinct 8-byte triangles peaks at 236 MB (59×), ≈ 3.8 GB at the 64 MB file limit; `Limits.max_triangles` caps it | `…r2_safety.py::test_e16_obj_face_heavy_parse_within_10x`; `test_geometry_import_safety.py::test_obj_non_simple_polygon_keeps_each_triangle_once`, `::test_obj_face_heavy_parse_memory` |
| GI-R2-C1 | CPACS kink TE bound ignored the mitre trim | The bound includes each adjacent panel's TE where the loft trims it at the mitre plane | r2_c WCS2_E: 8.41e-3 m measured vs bound 8.42e-3 m (was 7.93e-3) | `verify_geometry_import_r2_cpacs.py::test_e8_orientation_bound_covers_whole_section[r2_c-1]` |
| GI-R2-C2 | OpenVSP `RotateAirfoilMatchDideralFlag = 0` twisted in the x–z plane | Twist about the dihedral-rotated span axis (0, cos Γ, sin Γ), as OpenVSP; orientation bound adds chord × max\|y/c\| × the change of the up vector | Tip LE ≤ 4.4e-16 m on 18 of 18 variants (was 8.22e-4); tip TE within bound in all yaw −8° variants (e.g. 0.1296 ≤ 0.134 m) | `verify_geometry_import_r2_vsp3.py::test_e5_twisted_tip_le_exact_or_bounded`, `::test_e5_tip_te_within_bound[tail_-8_*]` |
| GI-R2-C3 | Component segment defined tip → root: η measured from the tip | η measured from the root-most element whichever way the from/to elements are written (TiGL 3.5.0 behaviour) | aileronB borders equal TiGL's 0.551–0.843 in both directions | `…r2_cpacs.py::test_e7_border_eta_exact_against_tigl[r2_b-aileronB-*]` |
| GI-R2-D1 | XFLR5 foil-switch bound computed between loft-normalised foils | Bound = chord × max(point distance between the two foils as the loft samples them, two-way distance between XFLR5's inboard `.dat` foil as given and the canonical foil) + sampling allowance | glider.xml y = 20: 0.006986 m vs 0.00714 m (was 0.00594); verify.xml 0.004601 vs 0.00472; anhedral 0.010481 vs 0.0105; zlp_minus5_dih covered by its orientation bound 0.0206 m | `verify_geometry_import_r2_xflr5.py::test_h2_foil_switch_bound_holds[glider.xml]` |
| GI-R2-E1 | B-rep volume and area used OCP's default fixed-order integration, wrong on B-spline and boolean faces (wing −22 %), reported as exact; the report blamed the correct tessellation | `_cad_worker` integrates adaptively (eps 1e-12, repeated at 1e-13); each error estimate is the larger of OCP's estimate and the change between the two runs (OCP's own estimate alone is unreliable: an IGES cylinder 2.1e-5 off at eps 1e-6 claimed 4e-16). A closure check (volume referred to other points and planes, threshold 1e-6) catches open shells and gaps hidden by enlarged tolerances; an open B-rep has no volume. "Exact to 1e-9" only when every estimate, the closure check and the tessellation (within δ·A) agree; otherwise "approximate" with the reasons. The report gives the tessellation's difference against its chord-sag bound instead of blaming it | Closed forms (box, cylinder, sphere, ruled diamond-section frustum): STEP ≤ 1e-9, IGES ≤ 5e-9, all reported exact; the verifier's 24 solids: STEP ≤ 1.3e-12, IGES ≤ 1.8e-9 (IGES prints 10 digits). Lofted NACA 0012 wing: −2.6e-14 against an independent Gauss–Legendre divergence-theorem integral (old: −27.5 %); fine tessellations converge to it from below at O(δ): −1.3e-2 at δ = 1e-3 m … −1.0e-4 at 7.8e-6 m, each within δ·A. Verifier wing: STEP V −1.4e-13, A +9.8e-13; IGES V −3.0e-11, A +5.3e-10. Open-TE wing bridged by sewing: closure spread 4–6e-2, reported approximate. Cost: B-rep step 2–25 ms per shape (ellipsoid 93–260 ms) | `verify_geometry_import_r2_cad.py::test_e14_brep_exact[*-wing, *-ellipsoid, *-tee]`, `::test_e14_wing_brep_volume_reported_exact`; `test_geometry_import_cad_gprop.py` (14 tests: closed forms in STEP and IGES, wing vs Gauss integral, tessellation convergence and Richardson extrapolation, open tube has no volume, bridged-gap wing not exact) |

**Gate (round 2).** `bash scripts/check.sh` (under the host's shared CPU-job limit): all checks passed; pytest 1520 passed, 4 skipped (TiGL re-runs that need `AEROFORGE_TIGL_PYTHON`), 10 xfailed, 0 XPASS, no warnings. The 10 xfails: R-1, R-2 ×2 and RC1 ×4 (other modules, pre-existing), O-1 (#27), GI-V10 (documented limitation) and GI-R2-A6 (the test pins the old note's figures; the note now states the measured range). The round-1 pins (`test_x1_double_fin_halves`, the two CPACS η tests) were updated by the verifier in round 2 and pass.

**Not fixed here.**
- `Mesh.topology` (#27's `aeroforge.geometry.mesh`) costs ≈ 300–600 B per triangle; this PR bounds what reaches it (glTF instancing budget, OBJ deduplication, `Limits.max_triangles`) but does not change it.
- GI-R2-B2's fixture stores wrapped integer positions, so it cannot confirm a correct normalized reading; normalized POSITION is refused instead.
- Nit fixed in passing: NumPy overflow warnings are no longer emitted before a non-finite glTF import is refused.

## Fix round 3 (response to `geometry-import-verification.md` R3.3)

I merged verify/geometry-import-r3 (abb2ff3) and ran its reproducers unchanged. A marker was removed only when its test passed. Run: 2026-12-10, macOS arm64, cadquery-ocp 8.0.1.1, AVL 3.52.

| ID | Defect | Fix | Measured after the fix | Test that proves it |
|---|---|---|---|---|
| GI-R3-A1 | A surface written without COMPONENT took AVL's positional default and could collide with an inferred group (XFLR5 twin fin: Cma +26.4 %) | Every surface in every AVL export now has an explicit COMPONENT: the hinted number, or a fresh number above every hinted one for each inferred group and each single wing | AVL output: no stray members on c_abut_three, d_aircraft, e_ydup_gap, double_fin3, sym_fin; an unhinted wing added to a hinted model gets its own component | `verify_geometry_import_r3_avl.py::test_r3_a2_inferred_groups_are_what_the_loss_lines_say[*]`, `::test_r3_a2_cross_format_export_fin_pair_does_not_capture_the_wing[*]`, `::test_r3_a2_unhinted_wing_in_hinted_model_keeps_its_own_component` |
| GI-R3-A2 | Without hints, the default grouping was written silently | One loss line names the wings with no component hint: each gets its own component (AVL's default), and any other source grouping is not reproduced | a_mixed_collide (no hints): the loss line is present | `…r3_avl.py::test_r3_a2_nohints_default_components_are_stated` |
| GI-R3-B3, GI-R3-B6 | Small files could produce enough triangles to exceed 1 GB (glTF 2.0 MB → 1812 MB; OBJ worst case ≈ 8.9 GB) | `Limits.max_triangles` default lowered from 20 M to 1.5 M for every reference format (STL, OBJ, glTF/GLB, STEP/IGES tessellation). It is checked as triangles are produced, and over it a `LimitExceededError` names `Limits.max_triangles`; the CAD worker reports it as a limit error too. The false "≥ 18 B per stored triangle" premise is removed: an UNSIGNED_BYTE strip stores 1 B per triangle and an OBJ polygon line 2.6 B, so the per-byte glTF budget limits amplification only | glTF 2.0 / 1.5 MB at maximum instancing: refused in 0.01 s at 57 MB (was 1812 / 1313 MB). OBJ `f 1 2 … 9`, 4 MB: 1.47 M triangles, 623 MB, 445 B per triangle → worst case at the cap 637 MB (was ≈ 8.9 GB) | `verify_geometry_import_r3_safety.py::test_r3_b3_file_under_2MB_within_1GB[*]`, `::test_r3_27_obj_worst_case_end_to_end_within_2GB`; `test_geometry_import_safety.py::test_triangle_cap_applies_to_every_reference_format[7 formats]`, `::test_default_triangle_cap_is_about_1gb` |
| GI-R3-E1, GI-R3-E3 | GProp B-rep values were labelled "exact to 1e-9", wrongly on rational B-spline faces (ellipsoid area +1.51e-4) and on open B-reps | The label is dropped: the values are reported (status approximated) as OCP adaptive GProp values (eps 1e-12) with OCP's estimate, stated as not a bound, together with the measured accuracy (≈ 1e-12 STEP / 2e-9 IGES on analytic and polynomial B-spline faces; up to 1e-9 in volume and 1.5e-4 in area on rational B-spline faces). `brep_exact` is always False. The GProp-vs-GProp cross-check at 1e-13 is removed | "exact" no longer appears in any B-rep entry; open B-reps: `brep_exact` False | `…r3_cad.py::test_r3_e1a_exact_label_implies_1e9[*]`, `::test_r3_e1b_open_brep_never_exact[*]` |
| GI-R3-E2 | Volume kept for B-reps with pinholes (free edges) | Any free edge after sewing → `brep_volume` None (the "pinhole" rule is gone) | pinholes 3e-5 to 2e-3 m: no volume | `…r3_cad.py::test_r3_e1b_open_brep_has_no_volume[*]` |
| GI-R3-E4 | Closure check cost (dense B-spline face 45 s; 5.6 MB STEP 566 s) | Closure check removed: with E1/E2 it no longer gates anything. Each value is integrated once | Dense-face test: 5.6 s end to end (B-rep step no larger than the rest) | `…r3_cad.py::test_r3_e1c_brep_step_does_not_dominate` (slow) |

**Stays xfail.**
- GI-R3-E1 value accuracy on rational B-spline faces (`test_r3_e1a_brep_against_closed_form[step-nsphere, step/iges-ellipsoid, step/iges-ellipsoid_long]`). This is OCP's integration, so the fix is the label, not the value; the report states the measured error.
- `verify_geometry_import_r2_cad.py::test_e14_wing_brep_volume_reported_exact` now carries a strict xfail (body unchanged). It asserts the word "exact", which the GI-R3-E1 fix removes; the wing's value still agrees to 1e-9. For the verifier to update.

**Follow-ups, not fixed (strict xfails stay).**
- GI-R3-B2: integer POSITION without KHR_mesh_quantization is read raw.
- GI-R3-B5: `max_line_length` is enforced only on continued OBJ lines.
- GI-R2-A6: camber note range.

**Changed by this round.** `export_avl` without hints now always lists the component line (A2). The round-2 claim "exact to 1e-9 relative" and the "≥ 18 B per triangle" rationale above are withdrawn.

**Gate (round 3).** `bash scripts/check.sh` (under the host's shared CPU-job limit) ended "All checks passed.". pytest (slow tests included): 1729 passed, 8 skipped (TiGL re-runs), 20 xfailed, 0 XPASS, no warnings. The 20 xfails:
- 7 in other modules;
- O-1 and GI-V10;
- GI-R2-A6 ×2;
- GI-R3-B2 ×2 and GI-R3-B5;
- GI-R3-E1 values ×5;
- the superseded r2 "exact" wording test.
