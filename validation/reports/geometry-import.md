# Validation report: `aeroforge.io` — geometry import and export (T24, D-043)

This is the implementer's report. Status: **implemented**; independent verification follows.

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
| Import → `export_avl` (with hints) → import | identity | geometry and mass identical (airfoil ids compared by content) | pass, 0 losses |
| **Oracle:** AVL run on the original files vs AVL run on the files written from the canonical model (α = 3°, β = 2°, four controls deflected) | AVL 3.52 stability-derivative output | every printed value identical | **98 of 98 values identical** |
| **Oracle:** control signs, canonical → AVL *without* import hints | AeroForge sign convention (docs/conventions.md) | sign | CL_δflap > 0, Cl_δail < 0, Cm_δelev < 0, Cn_δrud < 0: pass |

## OpenVSP (`tests/test_geometry_import_formats.py`)
The OpenVSP 3.51.2 surface points in `oracle.json` are compared with the AeroForge lofted section rings (`build_mesh`):

- **LE:** distance from OpenVSP's w = 0.5 point to the ring polyline.
- **TE:** distance from the midpoint of the w = 0 and w = 1 points to the ring's TE midpoint.

| Check | Tolerance | Result |
|---|---|---|
| The 7 of 14 sections the import reports as mapped exactly | 1e-8 m | max LE 1.1e-16 m, max TE 5.5e-09 m |
| MainWing s1 (FileAirfoil at a twisted dihedral break) | ≤ reported bound 0.0017 m | LE 9.15e-04, TE 8.85e-04 |
| MainWing s2 (twist at the tip of a 12° panel) | ≤ 0.0004 m | TE 3.99e-04 |
| HTail s0, s1 (component pitched 2°) | ≤ 0.000294 / 0.000196 m | TE 1.60e-05 / 1.96e-04 |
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
| Tip TE vs the hand-computed XFLR5 TE | the reported orientation bound (1.94e-05 m) | ≤ bound | 1.93e-05 m |
| Tip twist | −2° | 1e-4° (section-plane difference) | −1.999981° |
| Zero-length panel merged (3 sections); "NACA 2412" foil name → NACA 2412; elevator tilt → twist −1.5° | fixture | exact / 1e-4° | pass |
| Fin foil inverted (XFLR5 fin upper side = +y) | [XFLR5] | — | pass |
| Point masses in grams; plane origin and wing-relative positions | fixture | 1e-15 | pass |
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

The CPACS import report has 20 mapped, 9 approximated, 4 assumed, 0 dropped and 0 unsupported entries.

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
| Seeded fuzzing (truncation, byte corruption, chunk removal) of the 9 text/mesh/glTF fixtures | **531 mutants**: 62 imported, 469 clean `GeometryImportError`, 0 other exceptions; slowest 0.03 s |
| Fuzzing of STEP and IGES (8 mutants each) | 3 imported, 13 clean errors. One IGES mutant killed the OCP reader with a signal; the isolated worker turned it into `GeometryImportError`. In-process reading crashed the interpreter (exit 139) on a STEP mutant during development, which is why the worker exists. |

## Full suite
`uv run pytest -q`: 1075 passed, 7 xfailed (pre-existing reference findings R-1/R-2 and defect RC1 of other modules), in 160 s. `bash scripts/check.sh` (cargo fmt/clippy/test, ruff, pytest, cargo deny, licence audit, notices, pip-audit): all checks passed; its pytest step took 450 s at a load average of about 100.

## Not checked (limitations)
- XFLR5 double, symmetric and tilted fins have no XFLR5-generated oracle.
- CPACS has no TiGL-evaluated oracle; the values are derived by hand from the schema definitions.
- OpenVSP versions other than 3.51.2 were not tested.
- No real third-party aircraft files were imported. All fixtures are self-authored (D-043: downloads are untrusted data, and there is no licence to redistribute them).
