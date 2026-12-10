# Independent verification: `aeroforge.geometry` (T16, PR #27)

Verifier: independent agent (not the implementer). Branch `verify/geometry`, created from
`feat/geometry` at `0c86dcc`. Date: 2026-12-10. Platform: macOS arm64, CPython 3.13,
cadquery-ocp 8.0.1.1.0, vtk 9.6.2 (installed by `uv sync --all-extras`).

The implementation was **not modified**. The verifier added independent tests
(`tests/verify_geometry_{airfoil,loft,export,cad,nodes}.py`, 87 passed + 9 strict xfail), this
report and `SOURCES.md` entries. Confirmed defects are `pytest.mark.xfail(strict=True)` tests:
they turn into failures (XPASS) the moment a fix lands, so the fix must remove the marker.
`scripts/check.sh --fast` on this branch: **All checks passed** (pytest: 502 passed, 9 xfailed;
0 skipped — the `cad` extra is installed by the gate).

## 1. Tolerances (fixed in writing before any check was run)

| ID | Check | Tolerance | Justification |
|---|---|---|---|
| T1 | [NACA-R460] Fig. 1 basic ordinates (20 %, % c to 3 dp) | 5e-6 c | half a unit of the last printed digit |
| T2 | [NACA-R460] Fig. 2 NACA 6321 worked example (5 dp) | 2e-5 c | four half-units: the report rounds y_t, y_c, sin θ, cos θ before combining |
| T3 | [NACA-R824] NACA 2412 / 23012 ordinates (% c to 2 dp at standard stations) | 1e-4 c | two half-units: rounding plus NACA's interpolation to standard stations |
| T4 | [NACA-R460] coefficients, [NACA-R537] Table I | exact | transcription |
| T5 | max-thickness location x* (Brent on dy/dx, xtol 1e-15) vs implementer's 0.299828 / 1.000288 | 5e-7 | 6 printed decimals |
| T6 | LE radius coefficient ½(a₀/0.2)² vs 1.10 | 5e-3 | 3 printed significant figures |
| T7 | five-digit mean line vs verifier's transcription; continuity at x = m | 1e-14 (y), 1e-13 (slope) | round-off |
| T8 | library area/volume vs verifier's integrals (Kahan–Heron area; flux of F = (x, 0, 0) volume) | rel 1e-12 | round-off |
| T9 | cylinder / circular body volume vs exact polygon-prismatoid volume | rel 1e-12 | exact in exact arithmetic |
| T10 | reproduction of the implementer's convergence table | errors to 4 printed s.f. (rel 6e-4); orders ± 0.0015 | printed precision |
| T11 | file round trips (float32) | 1e-6 m | float32 half-ulp at 16 m = 9.5e-7 m |
| T12 | glTF matrix vs `web/src/lib/frames.ts` (origin/feat/web) | exact | — |
| T13 | STEP volumes vs exact solids | rel 1e-5 | cubic-spline section error ~1e-5; "≈ 20 % low" claim accepted if default/adaptive ∈ [0.75, 0.85] |
| T14 | frame/sense (twist, dihedral, sweep, mirroring, rotor sense) | signs exact; points 1e-12 m | exact constructions |
| T15 | determinism | identical SHA-256 in-process, fresh interpreter, permuted dict order | — |

**Corrections after first run (disclosed):**
* `test_t1b` (library vs verifier's transcription of the thickness polynomial) was first written
  with 1e-16; measured 1.11e-16 is the round-off of Horner (library) vs power-sum (verifier)
  evaluation of terms ≤ 0.3. Reset to 2.2e-16 (≈ 4 ops × ½ ulp(0.3)). Not an implementation
  issue.
* Verifier errors fixed, none of them a tolerance change: the sign of x_u = +0.00064 in the
  R460 Fig. 2 row (misread from the scan); NACA 12018 uses the 220 line (P = 2), not 210; the
  random-aircraft generator reused a control-surface id (the model correctly rejects that);
  the D2 test first "xfailed" for the wrong reason (model validation error) and was rewritten.
  Every strict xfail was then executed directly to confirm it fails on its intended assertion.

## 2. Pass / fail table

| # | Area | Check | Evidence (measured) | Result |
|---|---|---|---|---|
| 1 | Airfoils | R460 p. 4 coefficients 0.29690/−0.12600/−0.35160/0.28430/−0.10150; R537 Table I (210–250: p, m, k₁) | read from the scans by the verifier; exact equality (T4) | **pass** |
| 2 | Airfoils | R460 Fig. 1 basic ordinates | all 17 stations ≤ 4.96e-6 except x = 0.05: table 5.925 %, equation 5.92447 % (\|d\| = 5.24e-6) | **fail vs T1 — reference finding R-1** (library = transcription to 1.1e-16) |
| 3 | Airfoils | R460 Fig. 2 NACA 6321 worked example (x_u, y_u, x_l, y_l, y_t, y_c at 4 stations) | max \|d\| = 1.33e-5 | **pass** (T2) |
| 4 | Airfoils | R824 NACA 2412 / 23012 published ordinates | table vs **defining equations**: max 1.84e-4 / 2.99e-4 c, rms 6.4e-5 / 1.1e-4; library vs verifier's exact-equation oracle (Brent on x_U(x) = station): 1.22e-7 / 1.08e-7 (interpolation of a 2000-interval section) | **fail vs T3 — reference finding R-2** (the tables, not the code) |
| 5 | Airfoils | thickness laid off ⟂ mean line ([R824] eqs. 1–4), 4-digit (2412, 4415, 6409, 50 random x) and 5-digit (23012, 24015, 12018, 300 x) | 1e-15; thickness vector · (1, y_c′) ≤ 1e-15 | **pass** |
| 6 | Airfoils | max-thickness location claim | x* = 0.299827878, 2y_t(x*)/t = 1.000287885, y_t′(0.3) = −1.296e-4 (rounded coefficients) → implementer's 0.299828 / 1.000288 **confirmed** | **pass** (T5) |
| 7 | Airfoils | LE radius 1.10 t²; R824 23012 "L.E. radius 1.58", "slope 0.305" | 1.10187; 1.584 %; y_c′(0) = 0.30508 | **pass** (T6) |
| 8 | Airfoils | five-digit line vs R537 equations, continuity at m, max-camber position vs p, 430 = 2 × 230, invalid designations | ≤ 1e-14; \|m(1−√(m/3)) − p\| ≤ 1.8e-4 | **pass** (T7) |
| 9 | Airfoils | cosine spacing, hinge insertion, open TE gap 2y_t(1), closed-TE linear ramp | 1e-15 | **pass** |
| 10 | Airfoils | Selig ↔ Lednicer identical parse; Lednicer with and without duplicated LE; Selig with duplicated LE → explicit `AirfoilError("duplicate…")`; 7 malformed files rejected | exact | **pass** |
| 11 | Airfoils | polygon area → closed-form A = 0.08221; Richardson | orders 1.9–2.1; Richardson error < err(400)/10 | **pass** |
| 12 | Loft | library area/volume vs independent integrals (fixture, all closed components) | max rel diff 2.2e-16 | **pass** (T8) |
| 13 | Loft | wetted-area convergence, NACA 0012 wing b = 4, n = 20…160 (exact P = 2.041791633 by quadrature after x = u²) | rel err 6.3269e-4 / 1.5790e-4 / 3.9445e-5 / 9.8595e-6; orders 2.0025 / 2.0011 / 2.0003; Richardson limit error −2.3e-9 → claim "order 2.000" **confirmed** | **pass** (T10) |
| 14 | Loft | ellipsoid volume, n = 8…64, K = 2n | rel err 6.2594e-2 / 1.5959e-2 / 4.0094e-3 / 1.0036e-3; orders 1.9717 / 1.9929 / 1.9982; Richardson −1.6e-6 → claim "order 1.998" **confirmed** | **pass** (T10) |
| 15 | Loft | cylinder K = 16…128 vs L(K/2)sin(2π/K)r²; circular body with moving centres and radii vs `body_volume`·K sin(2π/K)/(2π) | ≤ 2.2e-16 | **pass** (T9) |
| 16 | Loft | dihedral 0/7/35° × twist 0/+4/−3°, swept, tapered, root off plane: LE line = model LE, TE = LE + c·R_ŝ(θ)x̂, LE up for θ > 0, port = mirror, `span_mesh` = model span, ruled area = planform area (untwisted), two shells | 1e-12 m / rel 1e-12 | **pass** (T14) |
| 17 | Loft | symmetric surfaces: triangle set invariant under y → −y; cambered section camber +z on both halves | exact | **pass** |
| 18 | Loft | **single surface defined toward −y** | positive twist: z_LE − z_TE = −0.1736 (LE **down**); NACA 2412 mean z = −0.0099 (camber **down**) | **fail — defect D1** |
| 19 | Loft | vertical fin (ŝ = +z): upper surface faces port (documented) | mean y < 0; watertight | **pass** |
| 20 | Control surfaces | flap x/c ∈ [0.7, 1], η ∈ [0.2, 0.6] (single and symmetric): patch region, patch area = arc(hinge→TE, upper + lower) + TE base, × 0.4 b; hinge end points; port mirror | rel 1e-12, 1e-12 m | **pass** |
| 21 | Control surfaces | aileron on tapered, swept, 10° dihedral, cambered wing: hinge points = LE(η) + c(η)(x_h x̂ + y_c(x_h) û₀) at η = 0.5, 0.9 | 1e-12 m | **pass** |
| 22 | Bodies | box (rectangle) exact volume; apex ends single vertices; watertight | rel 1e-12 | **pass** |
| 23 | Rotors | 3 axes × right/left hand: quarter-chord point on the radial line at r, LE leads the blade velocity ω × r, pitch = θ with LE toward +spin_axis, chord length; tags `pitch_axis_x_over_c = 0.25` + "assumption" note; 3 closed shells | 1e-12 | **pass** |
| 24 | Rotors | disk fallback (solidity only; no airfoil): `representation = "disk"`, `closed = False`, reason tag, mesh warning, volume None, planar fan of radius R ⟂ spin axis | 1e-12 | **pass** |
| 25 | Rotors | c/4 pitch-axis assumption surfaced to consumers | docs ✓, `Component.tags` ✓, viewport payload tags ✓; **not** in `geometry.mesh` results or warnings, **not** in GLB extras | **fail — defect D4** |
| 26 | Topology | 60 random aircraft (2 wings with 2–4 sections, sweep, −20…60° dihedral, twist, kinks, root on/off plane, symmetric/single, flaps; random bodies incl. apex ends, 3 shapes; random-axis rotors; 4 airfoils incl. coordinates; random settings, closed/open TE): every closed component edge-manifold, consistently oriented, Euler = 2 × shells, each shell positive volume (outward) — verifier's own dict-based edge check | 60/60 | **pass** |
| 27 | Degenerate input | body with all stations zero size | model accepts; empty component, `watertight = True`, volume 0.0, no warning | **fail — defect D3** |
| 28 | Export | binary STL: count, size, coordinates, header units/frame, stored normals vs winding, outward per closed component | 1e-6 m; normals within 1° for > 99.9 % (all > 0) | **pass** (T11) |
| 29 | Export | OBJ: vertices, groups, per-component volume from the file | 5e-8 rel coords; volume rel 1e-6 | **pass** |
| 30 | Export | GLB: container, alignment, accessor min/max exact, root `matrix` = frames.ts R (exact), no other transforms; in glTF space: nose → +Z max, starboard → −X, up → +Y, bounds = mapped structural bounds (no scaling: metres), stored normals (×R) within 40° of the winding normal at every corner, closed shells positive volume after the transform; markers | exact / 1e-6 m | **pass** (T11, T12) |
| 31 | Export | JSON payload `to_three_js` = frames.ts `structToThreeMatrix4()` (column-major) | exact | **pass** |
| 32 | Export (3rd party) | **trimesh 4.x** (scratch venv, outside repo): STL 5678 faces, area rel diff 8.9e-10 (float32), bounds equal; after merging vertices each closed body watertight, winding-consistent, volumes htail 0.159247908 / main wing 1.784659338 / vtail 0.085466559 / fuselage 4.610634568 vs library 0.1592479016 / 1.7846592832 / 0.0854665589 / 4.6106346103 (float32); GLB scene world area rel 8.9e-10, fuselage volume in glTF space 4.610634568 (> 0: winding preserved by det R = +1), world bounds X ±5.5018, Y [−0.85, 1.90], Z [−7.70, 0.10] (nose +Z) | — | **pass** |
| 33 | Export (3rd party) | **Khronos glTF-Validator 2.0.0-dev.3.10** on the fixture `.glb` | 0 errors, 0 warnings, 0 infos, 0 hints | **pass** |
| 34 | STEP | cylinder r = 0.5, L = 2 and NACA 0012 prism b = 3 → STEP → read → adaptive volume | rel −4.125e-6 and +1.734e-6 → claim "within 4e-6" **confirmed** (cylinder 4.125e-6 rounds to it); bbox x = [0, L] ± 1e-7, y, z = ±r ± 1e-4; `SI_UNIT($,.METRE.)`, AP214 schema | **pass** (T13) |
| 35 | STEP | OCP default `VolumeProperties` on the B-spline prism | default/adaptive = 0.7983 → "≈ 20 % low" **confirmed** | **pass** |
| 36 | STEP | fixture aircraft: 4 solids, each within 1 % of the mesh volume | — | **pass** |
| 37 | STEP | OCP **really** absent (import blocked in a subprocess): `cad_available()` False; `write_step` raises `CadUnavailableError("STEP export needs the optional 'cad' extra: uv sync --extra cad")` | message verified | **pass** |
| 38 | Graph | every read slice mutated (wing twist, control chord fraction, body width, rotor radius, gear position, used airfoil) → both nodes re-execute; unread (datum text, reference values, pilot mass, meta name) → both cached; settings change → re-execute; node outputs = direct `component_properties`; provenance `analytical`; units | — | **pass** |
| 39 | Graph | determinism: SHA-256 equal in-process, in a fresh interpreter, and with reversed wing dict order | identical | **pass** (T15) |
| 40 | Graph | model without lofted geometry (valid `vehicle_class: other`, empty geometry; or all-zero body) | `geometry.mesh` **fails**: `ValueError: zero-size array to reduction operation minimum` | **fail — defect D2** |
| 41 | Graph / D-015 | numerical error estimate on wetted areas / volumes | none; only a > 5 % body-volume flag | **fail — defect D5** |
| 42 | Honesty | hard-coded outputs (grep of the implementation for the reported numbers), after-the-fact tolerances, skipped tests, citations | none found; implementer tolerances are round and looser than measured; OCP tests use `importorskip` (skips are printed by `-ra`; `check.sh` installs the extra, 0 skipped in the gate); all cited pages read by the verifier and correct | **pass** (see §5 for remarks) |

## 3. Defects

> **Status (implementer, 2026-12-10):** D1–D5 are fixed on `feat/geometry`; their strict
> xfail markers are removed and the tests pass. The verifier's text below is unchanged; see §8.

| ID | Severity | Location | Expected | Actual | Test |
|---|---|---|---|---|---|
| **D1** | **major** (silently wrong geometry for valid input) | `python/aeroforge/geometry/loft.py:233-237` (`_section_frame`: `û₀ = x̂ × ŝ`), used with ŝ from `loft.py:284-298` | Model (`WingSection.twist`): "positive leading edge up". A single (non-symmetric) surface whose sections run toward −y (e.g. a port-only or oblique wing panel) should be the mirror image of the starboard case: camber toward +z, positive twist raises the LE. | ŝ = −ŷ gives û₀ = −ẑ: the section is upside down (NACA 2412 mean z = −0.0099 c), and +10° twist puts the LE 0.174 c **below** the TE. Symmetric surfaces are unaffected (the port half is a true mirror). | `tests/verify_geometry_loft.py::test_d1_port_going_single_surface_orientation` |
| **D2** | moderate | `python/aeroforge/geometry/mesh.py:185-188` (`Mesh.bounds` on an empty mesh), called from `nodes.py:114` | A valid model with no lofted components (new project, `vehicle_class: other`, or only degenerate bodies) gives an empty mesh summary or a clear domain error. | `geometry.mesh` fails with `ValueError: zero-size array to reduction operation minimum which has no identity`; `geometry.properties` is blocked. | `tests/verify_geometry_nodes.py::test_d2_empty_geometry_mesh_node[empty, all-zero-body]` |
| **D3** | minor | `python/aeroforge/geometry/loft.py:504-546` (`loft_body`), `mesh.py:251-274` (`topology` of 0 triangles), `properties.py:87` | A body whose stations all have zero width/height (accepted by the model) is rejected or flagged (warning, not watertight). | Empty component, numpy `RuntimeWarning: Mean of empty slice`, `component_properties` reports `watertight = True`, `volume = 0.0`, no mesh warning. | `tests/verify_geometry_loft.py::test_d3_all_zero_body_flagged` |
| **D4** | minor | `python/aeroforge/geometry/nodes.py:61-71` (`ComponentSummary` has no tags/assumptions), `export.py:240-251` (GLB node extras omit tags) | The c/4 pitch-axis assumption is "documented and surfaced" wherever rotor geometry is consumed. | Present in `docs/modules/geometry.md`, `Component.tags` and the viewport payload; absent from `geometry.mesh` result outputs and warnings, and from GLB extras. | `tests/verify_geometry_nodes.py::test_d4_pitch_axis_assumption_surfaced_in_node_result` |
| **D5** | moderate (policy) | `python/aeroforge/geometry/nodes.py:184-220` | D-015 §3(a): results carry a numerical error estimate where computable. The loft areas/volumes are O(h²) (verified, items 13–14) and Richardson estimates are cheap (one extra build at h/2). | No error estimate. Only bodies get a validity flag, at a 5 % volume threshold. Measured discretisation error: 1.58e-4 rel wetted area (NACA 0012 wing, default 40 intervals) and 0.64 % body volume (K = 32). | `tests/verify_geometry_nodes.py::test_d5_numerical_error_estimate_present` |

Reference findings (not implementation defects; kept as strict xfails so the a-priori checks
remain on record):

* **R-1** — [NACA-R460] Fig. 1 prints 5.925 % at x = 0.05, but its own equation gives 5.92447 %
  (a last-digit error in the 1933 table). `test_t1_r460_fig1_basic_ordinates`.
* **R-2** — [NACA-R824] supplementary ordinate tables deviate from the defining equations by up
  to 1.84e-4 c (2412, lower surface, x = 0.60) and 2.99e-4 c (23012, lower surface,
  x = 0.0125). The library reproduces the equations to the interpolation error (≤ 1.2e-7).
  Use the equations, not the tables, as the reference. `test_t3_r824_published_ordinates[...]`.

## 4. Licence of the `cad` extra (`licenses/policy.toml`: cadquery-ocp `needs-review`)

**Method.** The installed wheels were inspected: `cadquery_ocp-8.0.1.1.0` dist-info,
`OCP/.dylibs/*` (78 libraries), `otool -L`, `strings` for versions and the conda-forge build
paths, `vtk-9.6.2` dist-info and `vtkmodules/.dylibs`, and matplotlib 3.11.2. Licences come from
upstream texts ([FT-LICENSE], [OCCT-EXC], VTK v9.6.2 `ThirdParty/` files, gl2ps headers,
matplotlib `LICENSE_BAKOMA`) and the conda-forge recipes [CF-RECIPES]. GPL compatibility is
taken from [FSF-LICENSES]. The libraries that are **loaded into the AeroForge process** were
measured with `_dyld_image_count`/`_dyld_get_image_name` after a `write_step` (the D-016 method):
**all 78** OCP-bundled libraries plus `OCP.cpython-313-darwin.so`, and **57 vtk libraries**,
because `OCP.cpython-313-darwin.so` links vtk directly. matplotlib is installed (vtk
`Requires-Dist: matplotlib>=2.0.0`) but **not loaded**.

| Component (as bundled) | Licence (evidence) | GPL-3.0-or-later |
|---|---|---|
| OCP bindings (`cadquery_ocp/LICENSE`) | Apache-2.0 | compatible (FSF) |
| OpenCASCADE 8.0.1 `libTK*` (57 libs) | LGPL-2.1-only + Open CASCADE exception 1.0 (upstream; conda-forge `LGPL-2.1-only`) | compatible (LGPL-2.1 → GPL v2 "or later" per §3; FSF). The exception only adds permissions, on condition of a prominent notice of OCCT use. |
| FreeImage 3.18.0 | GPL-2.0-or-later OR GPL-3.0-or-later OR FreeImage Public License | compatible **by election of GPL-3.0-or-later** (FIPL is MPL-1.1-based and GPL-incompatible) |
| LibRaw (`libraw.25`, 0.22.x) | LGPL-2.1 (upstream: LGPL-2.1 or CDDL-1.0) | compatible by electing LGPL-2.1 (CDDL is incompatible) |
| FreeType (`libfreetype.6`) and VTK's `vtkfreetype` | FTL or GPLv2 "(any later version can be used also)" — upstream LICENSE.TXT; conda-forge's `GPL-2.0-only OR FTL` understates it | compatible either way: FTL is GPLv3-compatible (FSF, and upstream LICENSE.TXT); or elect GPL-2.0-or-later |
| libjpeg-turbo 3.2.0 (and `vtkjpeg`) | IJG AND BSD-3-Clause AND Zlib | compatible (FSF: IJG) |
| libtiff 4.x (and `vtktiff`) | libtiff/HPND-style | compatible (FSF: HPND) |
| libpng 1.6.59 (and `vtkpng`), zlib 1.3.2 (and `vtkzlib`) | libpng-2.0 / Zlib | compatible |
| OpenEXR 3.4 / Imath / Iex / IlmThread, libwebp/sharpyuv/webpmux, zstd 1.5.7, OpenJPEG 2.5.4, OpenJPH 0.31, jxrlib (jpegxr, jxrglue), xz/liblzma, Lerc 4, lcms2, libdeflate, fmt 12.2 | BSD-3-Clause; BSD-3-Clause (+ patent grant); BSD-3-Clause (GPL-2.0 dual); BSD-2-Clause; BSD-2-Clause; BSD-2-Clause; 0BSD; Apache-2.0; MIT; MIT; MIT | compatible |
| libc++ (LLVM) | Apache-2.0 WITH LLVM-exception | compatible |
| VTK 9.6.2 | BSD-3-Clause (wheel `LICENSE`, the only licence file in the wheel) | compatible |
| VTK third-party, **loaded**: expat, fmt, glad, kissfft, loguru, lz4, lzma, metaio, pugixml, scn, kwsys, token, verdict, x11 shim, DICOMParser | MIT, MIT, MIT/Apache-2.0-style generated code, BSD-3, public domain/Unlicense, BSD-2, 0BSD/PD, Apache-2.0, MIT, Apache-2.0, BSD-3, BSD-3, BSD-3, MIT-style, BSD-3 | compatible — **identified from upstream knowledge; the wheel carries no notices** (see conditions) |
| VTK third-party, shipped but **not loaded**: gl2ps, hdf5, libharu, libproj, libxml2, netcdf, ogg/theora, sqlite, cgns, exodusII, ioss, xdmf2, h5hut, jsoncpp, vpic, viskores | gl2ps: LGPL-2.0-or-later OR GL2PS License (verified in `gl2ps.c`); others BSD/MIT/Zlib/public domain | compatible (gl2ps by electing LGPL-2.0-or-later) |
| matplotlib 3.11.2 (+ contourpy, cycler, fonttools, kiwisolver, numpy, packaging, pillow, pyparsing, python-dateutil) | PSF-style Matplotlib licence; fonts: DejaVu (Bitstream Vera/PD), STIX/LastResort (OFL-1.1), BaKoMa CM (permissive: copy, modify, distribute with notice; verified LICENSE_BAKOMA); deps BSD/MIT/Apache/MIT-CMU | compatible (FSF: Python licence; fonts are separate data files) |

**GPL-incompatible components:** none, provided the elections above are made (FreeImage →
GPL-3.0-or-later, LibRaw → LGPL-2.1, gl2ps → LGPL-2.0-or-later). The FIPL, CDDL and GL2PS
options must **not** be the ones relied on.
**Non-free components:** none found (BaKoMa permits copying, modifying and distributing with notice).
**Unidentifiable from the wheels alone:** every one of OCP's 78 bundled libraries and VTK's
third-party libraries. Neither wheel ships their licence or notice files. They were identified
from upstream sources and recipes, with versions matched from `strings` (the conda-forge recipes
read were at main: occt 8.0.2 vs wheel 8.0.1, openjph 0.33 vs 0.31, zstd 1.6.0 vs 1.5.7; the
licences are unchanged across those versions as far as the verifier knows, but this was not
checked per version).

**Recommendation: allow-with-conditions.**
1. Keep `cad` an **optional extra installed from PyPI by the user**. AeroForge then does not
   redistribute these binaries, and GPL obligations attach only to distribution.
2. Before AeroForge ships any bundle that contains the extra (installer, container, frozen app),
   it must: ship licence and notice texts for the 78 OCP-bundled and ~35 VTK third-party
   libraries (the wheels lack them, so BSD/MIT notice conditions would otherwise be unmet);
   record the elections above in `THIRD_PARTY_NOTICES.md`; provide or offer the corresponding
   source for the LGPL/GPL-elected parts (OCCT 8.0.1, LibRaw, FreeImage 3.18.0, FreeType, gl2ps);
   and add the OCCT exception notice that the software "makes use of Open CASCADE Technology".
3. Extend the `[[override]]` for cadquery-ocp with this evidence and add one for **vtk**. The
   audit currently accepts vtk as plain "BSD" from its metadata and cannot see the bundled
   third-party code.
4. Pin the review to the versions inspected (cadquery-ocp 8.0.1.1.0, vtk 9.6.2). The extra's
   range `>=7.9.3.1,<9` admits unreviewed builds.
5. Correct the matplotlib override note: FTL is GPL-incompatible only with **GPLv2**; it is
   GPLv3-compatible (FSF, upstream). This does not change the outcome, because GPL-2.0-or-later
   is elected.

## 5. Other observations (no defect raised)

* **Cache identity of geometry code.** The node implementation hash covers only the node class
  source (`graph/node.py` policy). Edits to `loft.py`, `airfoil.py` or `mesh.py` therefore keep
  serving cached `geometry.mesh` results unless `version` is bumped, and nothing enforces that.
  This is a graph-wide policy, documented there, but it matters most for geometry.
* **Over-invalidation.** The nodes read all of `/airfoils`, so editing an unused airfoil (or its
  `source` string) re-runs them. This is correct but conservative.
* **LE radius.** `airfoil_properties` does not report it. Only the defining coefficient (1.10)
  is checked, by the implementer and the verifier.
* **Implementer report.** The spline-resampling row quotes an "a-priori spline bound ≈ 1e-8" but
  measures 2.62e-8, 2.6× its own estimate. That is still well inside the 1e-6 test tolerance,
  but the estimate is wrong.
* **Implementer's "OCP absent" test** monkeypatches `cad_available` rather than blocking the
  import. The real path was verified here (item 37).
* **OCCT console banners.** STEP writes print OCCT transfer statistics to stdout, which adds
  noise to test logs.
* **Duplicate LE in Selig files** is an explicit error rather than being merged. That is
  consistent with the docs and acceptable.

## 6. Not verified

* Cross-platform hash equality (Linux, Windows libm). Only one platform was available, and the
  docs already disclaim it.
* OpenVSP / AeroSandbox mesh comparison (no external lofting oracle was run). Wing and body
  geometry was checked by exact constructions and convergence instead.
* STEP files in a third-party CAD reader other than OCCT itself.
* Licence texts of each exact bundled library version. Recipes were read at feedstock `main`,
  and VTK's loaded third-party libraries were identified from upstream knowledge without
  per-file notices.
* Reflexed five-digit lines (not implemented; they correctly raise `AirfoilError`).
* Behaviour of tilted rotors (drawn at tilt 0 by design) and lighter-than-air or other vehicle
  classes beyond the generic body and rotor cases.

## 7. Recommended status per component

| Component | Recommended status |
|---|---|
| Airfoils (NACA 4/5-digit, cosine spacing, open/closed TE, `.dat` parse, normalisation, properties) | **numerically verified** (equations agree with an independent transcription to 1e-15 and with the R460 NACA 6321 worked example to 1.3e-5) |
| Wing lofting (symmetric surfaces; single surfaces with ŝ·ŷ ≥ 0) | numerically verified |
| Wing lofting (overall) | **implemented** until D1 is fixed |
| Control-surface patches and hinge lines | numerically verified |
| Bodies | numerically verified (D3 minor) |
| Rotor blades and disk fallback | numerically verified geometry; D4 (surfacing) open |
| Mesh properties (area, volume, topology) and convergence claims | numerically verified |
| STL / OBJ / GLB / JSON export | numerically verified; GLB conformance confirmed by the Khronos validator and trimesh |
| STEP export (`cad`) | numerically verified (code); licence: allow-with-conditions (§4) |
| Graph nodes `geometry.mesh` / `geometry.properties` | **implemented** until D2 and D5 are fixed (read declarations, determinism and provenance verified) |

## 8. Resolution of open items (implementer, 2026-12-10)

Fixed on `feat/geometry` after this verification. The verifier's tests are unchanged except
that the strict `xfail` markers of D1–D5 are removed (each replaced by a comment), so the
tests now run and pass. No assertion was edited.

| Item | Fix | Regression tests |
|---|---|---|
| **D1** | `loft.py`: section up vector `û₀ = σ (x̂ × ŝ)` with σ fixed per surface: σ = sign(ŝ_y) of the first non-vertical panel, or sign(ŝ_z) if every panel is vertical. Up has a positive z component for dihedral, anhedral and canted panels toward +y or −y. Vertical fins, pointing up or down, have `û₀ = −ŷ`. σ is constant along a surface, so fold-over surfaces stay continuous. Positive twist moves the LE toward `û₀`, which is the model's "positive LE up, in the local frame". Symmetric surfaces and +y single surfaces are unchanged (σ = +1, as before). | `test_d1_port_going_single_surface_orientation`; `tests/test_geometry_orientation.py`: −y surface ≡ mirror of the +y surface (7 configurations, exact vertex and triangle sets, patches, lines); −y single surface ≡ port half of the symmetric surface (6); exact twist offset `c sin θ` along `û₀` for ±y at dihedral 0/7/−15/60°; up and ventral fins; C-shaped fold-over surface watertight |
| **D2** | `Mesh.bounds()` returns None for a mesh without vertices. `geometry.mesh` output has `status` (`ok` / `no_lofted_geometry`), nullable bounds and a warning. `geometry.properties` also guards the 5 % flag against a zero analytic volume; this second crash, on the all-zero-body case, was found while fixing D2. | `test_d2_empty_geometry_mesh_node[empty, all-zero-body]`; `test_no_lofted_geometry_status` (both nodes execute) |
| **D3** | `loft_body`: if every station has zero width or zero height, the body becomes an empty component with `closed = False` and `tags.degenerate`, plus a mesh warning. `TopologyReport.watertight` requires at least one triangle. The volume is reported as exactly 0, because the verifier's test keeps that precondition and 0 is the exact value; it is still never reported watertight. | `test_d3_all_zero_body_flagged`; `test_degenerate_body_flagged_not_watertight`; `test_body_with_some_zero_stations_is_still_lofted` |
| **D4** | Structured record `ROTOR_PITCH_AXIS_ASSUMPTION` (id, parameter `pitch_axis_x_over_c`, value 0.25, unit, statement). It is held in `Component.tags["assumptions"]`, appears as `ComponentSummary.assumptions` in `geometry.mesh`, and is written to the glTF node `extras.assumptions`. The other component tags also go in `extras.tags`. | `test_d4_pitch_axis_assumption_surfaced_in_node_result`; `test_pitch_axis_assumption_is_structured_in_node_result`; `test_pitch_axis_assumption_in_glb_extras` |
| **D5** | Two-level Richardson extrapolation, on by default. One extra loft is made with every resolution count doubled (≈ 10 ms for the example aircraft). The error is estimated as `|Q(h) − Q(h/2)|·4/3`, plus the summation round-off bound, so it is never 0. Each component reports its wetted-area and volume errors, the extrapolated values and the method; the result also carries a total. Setting `numerical_error = "off"` reports `unquantified` (null). The method is documented in `docs/modules/geometry.md`. Measured estimate/true-error ratios: 0.978–1.014 against exact references, 0.984–1.023 for the example aircraft against an h/8 mesh. The fuselage estimate is 0.65 % (the verifier measured 0.64 %). | `test_d5_numerical_error_estimate_present`; `tests/test_geometry_numerical_error.py` (29 cases: estimate accuracy, nodes, D2–D4) |
| R-1, R-2 | Source findings, not code defects. Their strict xfails are kept as they are. Both are documented in `docs/modules/geometry.md` (Airfoils → reference data) and `SOURCES.md`: the defining equations are the reference. | — |
| `cad` licence (§4) | All five conditions are implemented; see the list below. | `tests/test_license_audit.py` (conditional status, pin, bundled evaluation, policy entries, VTK fingerprint) |

The five `cad` conditions are implemented as follows:

1. Policy status `accepted-with-conditions` for `cadquery-ocp` and `vtk`. The overrides carry a `bundled` SPDX expression (built from the §4 evidence), `conditions` and `pinned = true`.
2. The bundled-distribution obligations are written in `docs/licensing-compliance.md` §9: notices, elections, source offer and the OCCT notice. They are also printed by the audit and included in the full-text notices.
3. vtk now has an evidence override. Its licence text was also misdetected as BSD-2-Clause; the fingerprint is fixed, so it now reads BSD-3-Clause.
4. The review is pinned to cadquery-ocp 8.0.1.1.0 and vtk 9.6.2. Any other version is an unacknowledged needs-review and fails the gate.
5. The matplotlib note is corrected: FTL is GPLv3-compatible and incompatible only with GPLv2.

The policy now also lists LGPL-2.0-or-later as allowed (it is in `deny.toml` too) and OCCT-exception-1.0 as an allowed exception. FTL, IJG, libtiff and libpng-2.0 are added to the review list.

Status after the fixes: wing lofting (all orientations) and the graph nodes meet the criteria
the verifier gave for **numerically verified** (§7). D1 changes orientation only for single
surfaces whose first non-vertical panel runs toward −y, and for ventral fins (all-vertical
surfaces pointing down). The ventral-fin case is a convention change: `û₀` was `+ŷ` and is now
`−ŷ`, the same as for upward fins. A second review of these fixes by someone other than the
implementer is still outstanding.

Gate: `scripts/check.sh` (full) on the fix branch: **All checks passed** — pytest 570 passed, 3 xfailed (R-1, R-2 ×2), 0 skipped (`cad` extra installed); cargo test, clippy, cargo deny, licence audit, notices check and pip-audit pass.

