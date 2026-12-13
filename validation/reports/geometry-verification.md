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
| 41 | Graph / error bars | numerical error estimate on wetted areas / volumes | none; only a > 5 % body-volume flag | **fail — defect D5** |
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
| **D5** | moderate (policy) | `python/aeroforge/geometry/nodes.py:184-220` | Accuracy policy: results carry a numerical error estimate where computable. The loft areas/volumes are O(h²) (verified, items 13–14) and Richardson estimates are cheap (one extra build at h/2). | No error estimate. Only bodies get a validity flag, at a 5 % volume threshold. Measured discretisation error: 1.58e-4 rel wetted area (NACA 0012 wing, default 40 intervals) and 0.64 % body volume (K = 32). | `tests/verify_geometry_nodes.py::test_d5_numerical_error_estimate_present` |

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
measured with `_dyld_image_count`/`_dyld_get_image_name` after a `write_step` (measuring mapped native libraries at run time for GPL-3.0-or-later compatibility):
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


## 9. Re-check of fixes (second independent verifier, 2026-12-10)

Verifier: an independent agent that is neither the implementer nor the first verifier. Branch
`verify/geometry-fixes`, created from `feat/geometry` at `3f2fc49` (PR #27). Platform: macOS
arm64, CPython 3.13, aerosandbox 4.2.10 (oracle group), cadquery-ocp 8.0.1.1.0.

The implementation was **not modified**; no fix was trivial enough to make without
re-review. New tests are in `tests/verify_geometry_recheck_{orientation,numerics,licence}.py`:
108 passed and 11 strict xfail, each executed with `--runxfail` to confirm that it fails on its
intended assertion. Exploratory probe scripts and wheel listings were kept outside the
repository. Their results are quoted below.

Gate: `scripts/check.sh` (full) on this branch: **All checks passed**. pytest: 678 passed, 14 xfailed (R-1, R-2 ×2 and the 11 RC xfails below), 0 skipped. cargo fmt, clippy, cargo test, cargo deny, the licence audit, the notices check and pip-audit all pass.

### 9.1 Expectations and tolerances (written before any check was run)

| ID | Check | Expectation / tolerance |
|---|---|---|
| E1 | û₀, measured from the LE/TE lines (NACA 0012, θ = 10°) and from the hinge line (NACA 4412, 50 % flap, θ = 0), against the verifier's oracle σ·(x̂ × ŝ) | 1e-12 (exact construction, about 10 flops) |
| E2 | y-mirrored definition → exact mirror (no exactly vertical panel) | vertex sets equal on the 1e-9 weld grid; sorted coordinates 1e-12 m |
| E3 | every shell watertight and outward | exact topology; V > 0 |
| E4 | no flip inside a surface: ∠(û₀ₖ, û₀ₖ₊₁) ≤ ∠(ŝₖ, ŝₖ₊₁) | + 1e-9 rad |
| E5 | vertical threshold (|ŝ_y| ≤ 1e-12) | inherent, one-sided jump exactly at vertical; a jump elsewhere is a defect |
| E6 | AeroSandbox translation (`translate.py` on `origin/feat/adapters-aero`) describes the same sections | TE points 1e-12 m |
| E7 | Richardson ratio ρ = estimate/|true| (true from analytic Q*; otherwise a 5-level reference) | ρ ∈ [0.95, 1.05] on smooth shapes at K ≥ 16 (reproduces the claim); a **defect** if ρ < 0.5 at default settings on a valid model |
| E8 | round-off floor vs `fractions.Fraction` evaluation of the same float vertices | |float − exact| ≤ floor |
| E9 | `numerical_error = "off"` | null, never 0; method "unquantified…" |
| E10 | cost claim "≈ 10 ms" | example within 3× of 10 ms (host loaded); not gated (timing) |
| E11–E14 | D2 status/bounds/warnings; D3 flags; D4 node + GLB; node versions | exact |
| E15–E20 | licence: conditional status soundness, per-wheel evidence, fingerprint side effects, allow/review lists vs FSF, notices, merge with `origin/feat/control` | see §9.6 |
| E21 | original verifier tests changed only by xfail-marker removal; R-1/R-2 stay strict xfail; full gate passes | exact |

**Corrections after the first run (disclosed).** E4 was first evaluated with `acos` of a dot
product. acos is ill-conditioned near 1: it returns 2.6e-8 rad for vectors that are equal to
round-off. The measurement was changed to `atan2(|a × b|, a · b)`, and the 1e-9 rad tolerance
was kept. This was a verifier error, not an implementation issue. No tolerance was loosened.

### 9.2 Pass / fail table

| # | Area | Check | Evidence (measured) | Result |
|---|---|---|---|---|
| 1 | D1 | 36 configurations: ±y planar, dihedral 7°, anhedral −15°; canted ±10/45/80/89.9° on both sides; vertical up and ventral; V-tail and inverted V (root on and off y = 0); twin vertical fins; winglet folding through vertical (0/60/90/120/150°) ±y; first panel vertical (up or down) then ±y; symmetric surface running inboard | max \|û₀ − oracle\| = 5.3e-15 (twist **and** camber); positive twist moves the LE toward û₀ everywhere; all shells watertight with V > 0; turns of û₀ equal the turns of ŝ (fold-over winglet: 30° per kink, no flip) | **pass** (E1, E3, E4) |
| 2 | D1 | mirror equivariance, canted ±10…±89.9°, 7°, −15° | identical vertex sets; 0 m after sorting | **pass** (E2) |
| 3 | D1 | vertical threshold | upward fin: δ = +1e-6, +1e-11, ±1e-13, 0 → port; δ = −1e-11, −1e-6 → starboard. Ventral fin mirrored. A jump only at \|ŝ_y\| = 1e-12 | **pass** (E5; inherent, see §9.3) |
| 4 | D1 | surface along x | model rejects ("zero y–z separation") | **pass** |
| 5 | D1 | STEP of σ = −1 surfaces (−y planar, −y dihedral, ventral, −y fold) | OCCT adaptive volume > 0, mesh + 1.02e-3 rel (spline vs polygon, as item 36) | **pass** |
| 6 | D1 × aero | geometry vs AeroSandbox frame (`WingXSec(xyz_le, chord, twist=deg)`) | σ = +1 cases: 0 m. σ = −1 cases: **0.347 / 0.345 / 0.246 / 0.347 m** (= 2c sin θ: opposite twist and camber) | **fail: RC1** |
| 7 | D1 × control parity | rudder sign | geometry û₀ = −ŷ on dorsal and ventral fins, so +δr ("TE left") is "TE toward +û₀" on both, uniform (before the fix the ventral sense was reversed). The mirrored-control convention (`docs/conventions.md`) infers the aero sign from the absolute TE direction, and geometry has no deflection model (no "deflect" in geometry or `origin/feat/web`) | **pass** (consistent) |
| 8 | D5 | superellipse prisms n = 1.05…50, K = 16/32/64 vs Γ closed form | ρ = 0.978–1.014 (K = 8: 0.934–1.029) | **pass** (E7) |
| 9 | D5 | elliptic cylinder area (4aE(e²)) and volume, K = 16…64 | ρ = 0.9981–0.9999 | **pass** |
| 10 | D5 | wing with taper 0.05 and sweep; rotor blade; example aircraft (5-level reference) | ρ = 1.000 / 1.000 / 0.975–1.025; observed orders 2.00 (main wing 1.64 at the finest levels) | **pass** |
| 11 | D5 | coarsest allowed settings (4 intervals, 1 spanwise) | area ρ = 0.855, volume ρ = 0.990 | pass (observation: pre-asymptotic, but not < 0.5) |
| 12 | D5 | **kinked surfaces** | 80° winglet, default: estimate 1.29e-2 m² vs \|A(def) − A(80 int, 200 span)\| = 7.02e-2 m² (and A keeps growing); 36° kink with −28.6° twist: ρ = 0.04; areas under spanwise-only refinement diverge (§9.4) | **fail: RC2, RC3** |
| 13 | D5 | round-off floor vs exact rational evaluation (at origin, x = 100 m, small body at 60 m with 26 k triangles) | \|A − A_exact\| ≤ 8.9e-16 vs floor ≥ 2.2e-13; \|V − V_exact\| ≤ 2.2e-16 vs floor ≥ 1.4e-14 | **pass** (E8) |
| 14 | D5 | `numerical_error = "off"` | every error field null, methods "unquantified: numerical_error = off", total null | **pass** (E9) |
| 15 | D5 | cost | refined loft alone 10.4 ms (cProfile), but the extra work of `geometry.properties` is 47 ms (graph, median of 5) or 55 ms (isolated), dominated by `topology` on the fine mesh. 0.24 M triangles: +2.6 s (×2.84); 0.48 M: +7.0 s (×3.17). Host load average 14–18 on 18 cores | **fail (doc): RC8** |
| 16 | D2 | empty geometry, all-zero body, rotor disks only | `no_lofted_geometry`, null bounds (disk case: bounds of the disk), warning, both nodes execute, properties total null, method "unquantified: no lofted geometry" | **pass** (E11) |
| 17 | D3 | all-zero and flat-plate bodies; apex bodies | degenerate, not watertight, warning; apex body watertight | **pass** (E12) |
| 18 | D3 | knife-edge body (vertical edge → horizontal edge) | analytic π/12 = 0.2618 m³. **Now: degenerate, volume 0.0. Before the fix: watertight, 0.26012** | **fail: RC4 (regression)** |
| 19 | D4 | node result + GLB extras | `assumptions == [ROTOR_PITCH_AXIS_ASSUMPTION]` in both, only on the rotor | **pass** (E13) |
| 20 | D2–D5 | node versions | `geometry.mesh` and `geometry.properties` are both at "2" | **pass** (E14) |
| 21 | Licence | conditional override loader | missing bundled, conditions or pin, wildcard version, unknown status all rejected; blank conditions accepted; a second `versions = ["*"]` override bypasses the pin | **partial: RC5** |
| 22 | Licence | other version → audit fails | needs-review, unacknowledged, `failures()` non-empty | **pass** |
| 23 | Licence | evidence per wheel | the cadquery-ocp 8.0.1.1.0 manylinux and win_amd64 wheels bundle unreviewed libraries; the audit accepts them | **fail: RC6** |
| 24 | Licence | BSD fingerprint over all 320 installed licence texts (old vs new) | vtk BSD-2 → BSD-3 (fixed); jsonpointer BSD-2 → BSD-3 (fixed; matches its metadata); numpy `licenses/numpy/ma/LICENSE` BSD-3 → **unrecognised** (C-comment `*` breaks the new phrase) | **partial: RC7** |
| 25 | Licence | LGPL-2.0-or-later allowed; OCCT-exception-1.0; FTL, IJG, libtiff, libpng-2.0 on the review list | consistent with the GPL-3.0-or-later project licence and the FSF list (§9.6) | **pass** |
| 26 | Licence | notices | `generate_notices.py --check` up to date; vtk row BSD-3-Clause; conditions note present | **pass** (cosmetic: duplicated ids in the Elected column) |
| 27 | Regression | original verifier tests | `git diff b65a270 HEAD`: only the five xfail decorators were replaced by comments; R-1/R-2 strict xfail unchanged | **pass** (E21) |

### 9.3 Defects

| ID | Severity | Location | Expected | Actual | Test |
|---|---|---|---|---|---|
| **RC1** | **major** (cross-module; blocks `feat/adapters-aero`) | `origin/feat/adapters-aero` `python/aeroforge/solvers/aero/translate.py:117` (also `avl.py:451` on `origin/feat/avl-xfoil`, which passes twist through unchanged; not run) | Aero and geometry describe the same surface. | For every σ = −1 surface (single surfaces whose first non-vertical panel runs toward −y; ventral fins), AeroSandbox's frame `zg = x̂ × ŝ` (no σ) gives opposite twist and camber to the fixed geometry. The TE differs by 2c sin θ. Fix, verified exactly (0 m on all four cases): emit the xsecs in reverse order (and remap control-surface η → 1 − η) when σ = −1. | `verify_geometry_recheck_orientation.py::test_e6_aero_translation_agrees_for_sigma_minus_one` ×4 |
| **RC2** | **major** (numerical error bars) | `python/aeroforge/geometry/properties.py:221-252` (p = 2 assumed, never checked) | ρ ≥ 0.5 at default settings | Kinked surfaces (winglets, gull wings): the area estimate is ≥ 5.4× too small (80° winglet), and ρ = 0.04 for a 36° kink with large twist. Realistic dihedral breaks (6°) still give ρ ≈ 0.98, because the chordwise error dominates there. | `verify_geometry_recheck_numerics.py::test_rc2_…` |
| **RC3** | moderate (pre-existing loft defect, exposed by D5) | `python/aeroforge/geometry/loft.py:332-342, 364, 370` | The loft converges as the spanwise step h → 0. | The kink ring uses the bisector frame, while the adjacent loft stations use the panel frames. With twist, the section's û₀ component jumps at the kink, so the TE steps by c sin θ·2 sin(κ/2) within 2h. Without twist, the inner side folds through the kink ring once h < t·c·tan(κ/2). Spanwise-only refinement: 80° winglet A = 22.951 → 22.968 → 22.985 → 23.006 → 23.021 m² (50 → 800). 36° kink with twist: +3.3 % (4 → 128). Suggested fix: interpolate the section frame between the end-section frames within each panel, as AeroSandbox does; or stretch the kink section by 1/cos(κ/2). | `test_rc3_wetted_area_converges_under_spanwise_refinement_at_a_kink` |
| **RC4** | minor (regression from the D3 fix) | `python/aeroforge/geometry/loft.py:553` | A body is degenerate only if it encloses no volume. | Each station has zero area, but a segment can still enclose volume: w·h is linear × linear. The knife-edge body has π/12 m³ (analytic, `body_volume`). It is now reported as exactly 0.0 and flagged degenerate. Before the fix it was watertight with 0.26012 m³. One-line fix: degenerate iff every consecutive pair has both widths 0 or both heights 0. | `test_rc4_knife_edge_body_enclosing_volume_is_not_degenerate` |
| **RC5** | minor | `scripts/license_audit.py:290`, `:409` | The conditional status requires real conditions, and the pin cannot be bypassed. | `conditions = ["  "]` is accepted. A second override for the same package with `versions = ["*"]` makes an unreviewed version **pass**. | `verify_geometry_recheck_licence.py::test_rc5_…` ×2 |
| **RC6** | moderate (licence evidence; cross-platform support) | `licenses/policy.toml` cadquery-ocp override; `scripts/license_audit.py:404-418` | A pinned review covers only the bytes that were reviewed. | The evidence is the macOS arm64 wheel, but the pin is by version only. Other wheels of 8.0.1.1.0 in `uv.lock`, listed from their zip central directories: **manylinux_2_28_x86_64** adds libgomp (GPL-3.0-or-later WITH GCC-exception-3.1), libjasper, libfontconfig, libuuid and libbz2, and has FreeImage **3.17.0**, LibRaw **0.19.2**, OpenEXR **2.2** (IlmImf) and fmt 6.2.1. **win_amd64** adds `msvcp140.dll` and `vcomp140.dll` (Microsoft Visual C++ runtime, a proprietary redistributable). The audit accepts all of them, and the policy's statement "no … non-free component" holds only for macOS arm64. Fix: pin to wheel tags (the dist-info `WHEEL` `Tag:`) or to file hashes from `uv.lock`, and review the other wheels or mark them needs-review. | `test_rc6_conditional_review_does_not_cover_an_unreviewed_platform_wheel` |
| **RC7** | nit (regression of the fingerprint fix) | `scripts/license_audit.py:674-682` | The fingerprint fix changes only misdetections. | A BSD-3 text inside C comments (`promote products * derived`) is no longer recognised: numpy 2.5.5 `licenses/numpy/ma/LICENSE`. No audit outcome changes, because numpy declares `License-Expression`. Fix: strip leading comment markers in `normalize_text`. | `test_rc7_bsd3_in_c_comment_still_recognised` |
| **RC8** | minor (documentation honesty) | `python/aeroforge/geometry/properties.py:27-29`, `nodes.py` (PropertiesSettings doc), `docs/modules/geometry.md` | The cost statement matches the measured extra cost. | "≈ 10 ms for the example aircraft" counts only the refined loft (10.4 ms). The measured extra of `geometry.properties` is 47–55 ms, dominated by `Mesh.topology` on every fine component (plus `triangle_areas` recomputed per component). Large models: ×2.8–3.2 wall time. Not gated: timing tests would be flaky on a shared host. | — (measurement in item 15) |

Observations (no defect raised):

* **Inherent discontinuity.** Any rule with û₀·ẑ > 0 for every non-vertical panel must jump at
  ŝ = ±ẑ. The mirror M = diag(1, −1, 1) fixes ẑ, so mirror equivariance would need
  f(ẑ) = M f(ẑ), with no y component, but f(ẑ) ⟂ x̂, ẑ forces f(ẑ) = ±ŷ. The fix puts the jump
  exactly at vertical. Dorsal fins belong to the +y branch, and ventral fins to the −y branch.
  Consequences, documented and tested: two *single* vertical fins at y = ±2 both face port,
  while a *symmetric* twin-fin pair faces inboard on both sides. A vertical first panel faces
  starboard if a later panel runs toward −y.
* **Tolerance 1e-12 on |ŝ_y|** is far below realistic input noise. A fin entered with a 3e-6
  rad cant, for example from inch rounding, flips its camber and twist side. An angular
  tolerance of about 1e-6 rad would be more robust, but any threshold keeps an
  (inherent) jump.
* **Root of a symmetric surface on y = 0 with dihedral and root twist.** Geometry rotates the
  root section about ŷ, while AeroSandbox rotates it about the panel direction. The TE differs
  by c sin θ sin Γ (1.5 cm at 5°/10°). This is pre-existing and arguably the geometry is right,
  because the two halves must close. It matters for the same cross-module comparison as RC1.
* The round-off floor (N ε Σ|terms|) is a conservative heuristic rather than a rigorous bound:
  it omits the per-term evaluation error of the triple products. Its N ε factor covers that by
  10²–10⁴× in every measured case.
* `span_mesh` and `chord_surface_area` (planform cross-checks) carry no error estimate. They
  are exact for the linear loft except for the twisted chord surface. Low priority.

### 9.4 Answers to the specific questions

**D1, exhaustively.** Twist sense, camber side and continuity agree with the documented
convention in every configuration listed in item 1. For each panel-interior station they were
measured independently from the exported lines, to 5e-15.

*Is "first non-vertical panel" robust?* Yes as a rule: σ is constant per surface, so
fold-over surfaces stay continuous (E4). The threshold is |ŝ_y| ≤ 1e-12 (absolute, on a unit
vector). The jump either side of it is the inherent one and is one-sided (item 3).

*Do ventral fins agree with the mirrored-control convention (`docs/conventions.md`)?* Yes, for control parity. The convention fixes +δr as "TE toward −y"
in absolute terms, and the aero sign is inferred from the actual TE direction. After the fix,
geometry's û₀ = −ŷ for dorsal and ventral fins, so "+δr = TE toward +û₀" holds uniformly.
Before the fix it was reversed on ventral fins. **But the section shape does not agree (RC1):**
AeroSandbox lofts a ventral fin's camber and twist toward +y. A twisted or cambered rudder fin
is therefore analysed as a different surface from the one geometry displays and exports.

**D5.**

*Asymptotic range.* Valid on smooth geometry, including bodies with sharp features
(superellipse n = 1.05…50, apex ends, rectangles, which are exact) and rotors, with
ρ = 0.978–1.014 at K ≥ 16. It is not valid on kinked lifting surfaces (RC2, RC3), where it
under-estimates badly. A three-level observed-order check (16× triangles) or a kink guard
("unquantified: kinked surface") would make the failure visible.

*Rounding floor.* Conservative, but not rigorous (§9.3 observations).

*`off`.* Reports unquantified as null, never 0.

*Cost.* The "≈ 10 ms" figure is not the cost a user pays (RC8).

**D2–D4.** D2 and D4 are fixed as claimed, and both node versions are bumped to 2. D3 is fixed
for the reported case but over-broad (RC4).

### 9.5 Licence: policy merge with `origin/feat/control` (90c89d0)

`git merge-tree --write-tree 3f2fc49 origin/feat/control` reports **conflicts** in:

- `licenses/policy.toml`, two hunks:
  - the review-list additions, both inserted after `Python-2.0`;
  - the matplotlib `notes`, rewritten on both sides.
- `pyproject.toml`: the `cad` vs `control` extras, plus a comment.
- `uv.lock`.
- `THIRD_PARTY_NOTICES.md`: generated, so regenerate it rather than merging by hand.

`scripts/license_audit.py` merges cleanly, because control does not change it.

The two branches are **semantically consistent**:

- FTL on the review list (here) does not change matplotlib's `FTL OR GPL-2.0-or-later`
  election (there). An allowed option outranks a review-list option, so GPL-2.0-or-later is
  elected for matplotlib, vtkfreetype and the OCP FreeType alike.
- Both branches put "component" licence ids on the review list behind per-package acceptance
  with evidence (the policy used when accepting matplotlib under GPL-3.0-or-later).

**Combined policy:**

- the union of the review lists: FTL, IJG, libtiff, libpng-2.0, plus LicenseRef-Matplotlib,
  LicenseRef-BaKoMa-Fonts, LicenseRef-Gist-Yorick, Bitstream-Charter, MIT-Modern-Variant and
  Qhull;
- LGPL-2.0-or-later and OCCT-exception-1.0 allowed (here);
- matplotlib from control: `status = "resolved"`, `accepted = true`, with the control note,
  plus one sentence from this branch: reachable through `cad` via vtk, not loaded by STEP
  export. Drop this branch's sentence "stays needs-review … identifiers are not yet in this
  policy's lists", which becomes false after the merge;
- the cadquery-ocp and vtk overrides from this branch, with RC6 fixed.

Built that way, the merged policy loads and the audit passes on this venv: 156 packages,
`accepted` 1, `accepted-with-conditions` 2, `needs-review` 1 (casadi, acknowledged), `pass`
150, exit 0.

Optional: give matplotlib `pinned = true` as well. Its acceptance is per version (requiring re-review on any version change).

**Allow-list check (E18).**

- LGPL-2.0-or-later is GPL-compatible per the FSF list. The "or later" reaches LGPL-2.1, and
  LGPL §3 permits conversion to GPL v2 or later.
- OCCT-exception-1.0 is an SPDX exception that only adds permissions, conditioned on a usage
  notice (docs/licensing-compliance.md §9).
- IJG, FTL (GPLv3-compatible) and libpng-2.0/libtiff (permissive notices) are GPL-3.0-compatible.
  Keeping them on the review list is conservative and consistent with the per-package review policy for matplotlib's component licences.

### 9.6 Recommended status per component

| Component | Recommended status |
|---|---|
| Wing lofting: section orientation (D1), all orientations | **numerically verified** |
| Wing lofting: surfaces with kinks | **implemented** until RC3 (no convergence under spanwise refinement) |
| Bodies | numerically verified; RC4 open (knife-edge bodies) |
| Rotor blades, pitch-axis assumption surfaced (D4) | numerically verified |
| Graph nodes: D2 status, D4 surfacing, versions | numerically verified |
| Numerical error estimates (D5) | numerically verified on smooth/unkinked geometry; **implemented** overall until RC2 |
| Licence tooling: `accepted-with-conditions` | implemented; RC5/RC6 open |
| `cad` extra licence | accepted-with-conditions **for the macOS arm64 wheels only**; needs-review on Linux and Windows (RC6) |

### 9.7 Merge recommendation

**Merge PR #27 after RC4 (one line) and RC6 (pin by wheel tag or hash, or restrict the
acceptance to the reviewed platform).**

- For RC2, either add a guard that reports kinked surfaces as "unquantified", or state the
  limitation in `properties.py` and `docs/modules/geometry.md` before claiming error bars on
  kinked wings.
- File RC3, RC5, RC7 and RC8 as issues.
- **RC1 blocks `feat/adapters-aero`** (and should be checked on `feat/avl-xfoil`). Its
  translation must adopt σ (fix verified above) before either branch is merged alongside this
  one. Neither is on main yet.
- Resolve the policy merge with `feat/control` as described in §9.5, then regenerate
  `THIRD_PARTY_NOTICES.md` and `uv.lock`.

## 10. Implementer resolution of §9

Implementer: the geometry implementation agent (not a verifier). Branch `feat/geometry`
(PR #27), after merging `origin/verify/geometry-fixes` (464d9c9). Platform: macOS arm64,
CPython 3.13. RC1 is cross-module (`feat/adapters-aero`, `feat/avl-xfoil`) and is **not**
addressed here; it stays open for those branches.

### 10.1 Changes to verifier tests (disclosed)

- The strict-xfail decorators of RC2, RC3, RC4, RC5 (×2), RC6 and RC7 were replaced by a
  comment naming the fix. No assertion, tolerance or input of those tests was changed, and
  each one now passes.
- **E14** (`test_e14_node_versions…`, `verify_geometry_recheck_numerics.py`) asserted version
  "2". The RC2–RC4 fixes change the outputs of both nodes again, and the graph cache keys
  only the node class source (helper-module changes need a version bump). Both nodes are
  therefore at **"3"**, and the assertion now reads "3", with a comment.
- R-1 and R-2 (first verification) and the four RC1 xfails are unchanged and still strict
  xfail.

### 10.2 Tolerances, fixed before the runs

- Exact mitre identity for prismatic panels: 1e-11 relative.
- Observed order of chordwise refinement against an analytic limit: 1.8–2.2. Richardson
  ratio ρ = estimate/|true error|: [0.9, 1.1] against the quadrature reference.
- Non-prismatic kinks: spanwise differences at least halve per doubling, and ρ ∈ [0.8, 1.25]
  against a reference extrapolated from the h/4 and h/8 levels.
- Knife-edge volume: within 1 % of `body_volume`. The K = 32 polygon factor is 0.99359.
- Topology: reports identical (integers) to the pair-based reference.

### 10.3 Resolution per finding

| ID | Fix | Evidence (measured) | Tests |
|---|---|---|---|
| RC2 | Fixed at the cause: the RC3 fix makes every wing piecewise smooth, with kinks always at loft stations at every resolution, so the O(h²) estimate holds per smooth piece. Wings whose mitre trim exceeds half a panel (fold risk) are tagged `mitre_fold_risk` and reported `unquantified` (null plus reason, never a number). | Verifier's 80° winglet: ρ_A = 1.0002, ρ_V = 0.9982 (verifier: estimate ≥ 5.4× too small). 36° kink with −28.6° twist: ρ_A = 0.9896, ρ_V = 0.9954 (verifier: 0.04). Against analytic limits: prismatic 80° kink ρ_A = 1.0003, ρ_V = 0.9999; symmetric V35 with a kink ρ_A = 1.0002, ρ_V = 0.9999. | `test_rc2_…` (verifier); `test_kinked_loft_converges_…`, `test_tapered_twisted_kink_…`, `test_fold_risk_wing_is_unquantified_not_a_number` |
| RC3 | `loft.py`: each panel is lofted in its own section frame and cut at each joint's mitre plane (bisector normal at a kink; ŷ at a symmetric root on y = 0). The crossing of each chordwise generator is found by Newton's method on the exact loft formula. Taper, sweep or twist leave a gap, closed by a planar step face. The LE, TE and hinge lines carry the mitre section at joints. | Prismatic panels match the closed-form mitre area and volume to 7.25e-16 relative over 56 cases (both kink directions, σ = ±1, fold-over, vertical first panel, symmetric V, NACA 0012/2412, twist 0°/10°). Convergence to the analytic limit (80° kink, n = 40/80/160): \|A − A*\| = 1.226e-3, 3.063e-4, 7.655e-5, orders 2.001 and 2.000; volume orders 2.0. Spanwise-only refinement of the verifier's 80° winglet, 25 → 800 subdivisions: successive differences −1.94e-7, −4.60e-8, −9.94e-9, −2.98e-9, −1.08e-9 m² (before: +0.07 m² growth from 50 → 800). 36° kink with twist: 1.66e-5, 4.55e-6, 8.68e-7, 9.54e-8, −3.52e-8 m². The quadrature reference was checked against a 20 000-interval polygon to 1e-8. Effect on existing models: non-kinked wings (other than a symmetric root on y = 0 with dihedral) give bit-identical vertices and triangles; a dihedral root is stretched by 1/cos Γ; the example aircraft's vertices move by ≤ 1.1e-4 m. | `test_rc3_…` (verifier); `tests/test_geometry_kinks.py` (36 tests) |
| RC4 | `loft.py`: a body is degenerate iff **every segment** has both widths 0 or both heights 0. A partially flat body is lofted with a warning naming the flat segments; its flat part is not a closed 2-manifold, so no volume is reported. | Verifier's knife-edge body: watertight, V = 0.26012 m³ (π/12 × the polygon factor). Vertical-edge → ellipse → horizontal-edge body: watertight, within 1 % of π/4. | `test_rc4_…` (verifier); `test_body_with_knife_edges_…`, `test_partially_flat_body_…`, `test_body_with_no_volume_segment_is_degenerate` (×3) |
| RC5 | `license_audit.py`: every condition must be a non-blank string (rejected at load). For a pinned package, any second override (wildcard, unpinned, or a duplicate version) is dropped, so the pin applies, and reported in `Policy.errors`. Policy errors are audit failures (`policy-error`). | The real policy loads with no errors. A wildcard bypass now gives an unacknowledged needs-review, and `failures()` is non-empty. | `test_rc5_…` ×2 (verifier); `test_malformed_conditional_override_rejected` (×8), `test_second_override_for_pinned_package_is_a_policy_error` (×3), `test_real_policy_has_no_errors` |
| RC6 | Platform pin: new override field `wheels = [{tag, sha256}]` (requires `pinned`). An installed distribution whose dist-info `WHEEL` `Tag:` values are not listed is an **unacknowledged needs-review**. cadquery-ocp and vtk list only the wheels covered by evidence. Wheels were downloaded from the `uv.lock` URLs into an empty temporary directory, sha256-checked against the lock, and read as zip archives only (never installed or run). | cadquery-ocp: macOS arm64 cp312/cp314 have 78/79 native files byte-identical (size and CRC-32) to the reviewed cp313 wheel, and only the OCP extension module differs; macOS x86_64 cp312–314 have the same library names and versions → **accepted**. manylinux x86_64/aarch64 bundle a different set (libgomp, jasper, fontconfig, libuuid, bzip2, FreeImage 3.17.0, OpenEXR 2.2, fmt 6.2.1, LibRaw 0.19.2, …), and win_amd64 adds msvcp140/vcomp140 → **needs-review** (not listed). vtk: macOS arm64/x86_64 cp312–314 and Linux cp313 x86_64/aarch64 have the same library set as the reviewed wheel (Linux: all under `vtkmodules/`, no grafted system libraries) → **accepted**; win_amd64 adds msvcp140 and openxr_loader → **needs-review**. Every licence file in the wheels: only `cadquery_ocp/LICENSE` and vtk `licenses/LICENSE`. Every listed sha256 and tag is checked against `uv.lock` by a test. | `test_rc6_…` (verifier); `test_conditional_reviews_are_pinned_to_locked_wheels`, `test_cad_extra_unreviewed_platforms_are_not_pinned`, `test_wheel_pin` (×5), `test_wheel_tags_are_read_from_the_installed_dist` |
| RC7 | `normalize_text` strips line-leading comment markers (`/*`, `*/`, `*`, `//`, `#`, `;`, `--`) and inline `*/` before fingerprinting. | Over the 247 licence texts installed in this environment, old vs new detection: only two changed, both from unrecognised to correct: numpy `ma/LICENSE` → BSD-3-Clause, and pyzmq `LICENSE.libsodium.txt` → ISC. vtk stays BSD-3-Clause. | `test_rc7_…` (verifier) |
| RC8 | Both corrected and reduced. `Mesh.topology` counts edges with 1-D int64 keys instead of `np.unique(axis=0)` on pairs, and computes areas only for the selected triangles. The cost statement in `properties.py` and `docs/modules/geometry.md` is replaced by measurements; the `nodes.py` settings doc points to them. | Topology reports identical to the old implementation on 240 meshes, including corrupted ones; 33 → 5.5 ms on the refined example mesh. Extra cost of `geometry.properties` for the example aircraft at default settings (5 678 → 18 118 triangles): +17 ms in the graph (15 → 32 ms, median of 15), +20 ms isolated (before this change, on the same host: 43 ms and 46 ms). 54 594-triangle mesh: +207 ms, total wall time 4.2× the base loft and properties. Host: macOS arm64, 18 cores, load ≈ 10. Not gated (timing). | `test_topology_equals_the_pair_based_reference` |

### 10.4 Notices and SBOM

`scripts/generate_notices.py` was regenerated after the policy change. `THIRD_PARTY_NOTICES.md`
is unchanged, because the `cad` extra is not distributed and the changed condition texts do not
appear in it. `scripts/generate_sbom.sh` was run, with cargo-cyclonedx 0.5.10 installed into the
git-ignored `.tools/` as documented; the SBOMs are generated output and not committed.

**Gate.** `scripts/check.sh` (full) on the committed tree: **All checks passed**. pytest:
748 passed, 7 xfailed (R-1, R-2 ×2, RC1 ×4), 0 failed. cargo fmt, clippy, cargo test,
cargo deny, the licence audit (156 packages: 150 pass, 2 accepted-with-conditions,
2 acknowledged needs-review, 2 not installed), the notices check and pip-audit all pass.

### 10.5 Recommended status after the fixes (implementer's view; for re-verification)

| Component | Status |
|---|---|
| Wing lofting with kinks | numerically verified by the implementer against closed-form mitre references (pending independent re-check) |
| Numerical error estimates (D5) | valid on piecewise-smooth geometry, including kinks; unquantified on fold-risk wings |
| Bodies (RC4) | fixed |
| Licence tooling (RC5–RC7) | fixed |
| `cad` extra licence | accepted with conditions for macOS arm64/x86_64 (both packages) and Linux cp313 (vtk); needs-review for cadquery-ocp on Linux and Windows, and for vtk on Windows |
| RC1 | open (cross-module) |

## 11. Round-3 re-check (third independent verifier, 2026-12-10)

Verifier: an independent agent that is neither the implementer nor an earlier verifier.
Branch `verify/geometry-r3`, created from `origin/feat/geometry` at `3ea0146` (PR #27), the
commit that addresses RC2–RC8. Platform: macOS arm64, CPython 3.13, a fresh
`uv sync --all-extras --all-groups` in this worktree (no copied `.venv` or `target/`). The
implementation was **not modified**. New tests are in `tests/verify_geometry_r3_*.py`.

### 11.1 Expectations and tolerances (written before any check was run)

Geometry (RC2, RC3: mitre-trimmed joints):

| ID | Check | Expectation / tolerance |
|---|---|---|
| G1 | Watertightness and outward orientation on every kinked configuration of §9 (item 1 list, the 80° winglet, the 36° kink with −28.6° twist) and on adversarial ones: kinks of 0.5°, 2°, 120°, 150°, 170°; kink + twist + taper together; two or three close consecutive kinks; near-vertical winglets (89°, 89.9°, 90°, 91°); negative dihedral (anhedral) and kinks downward; −y single surfaces (σ = −1) | `TopologyReport.watertight` and consistent orientation, signed volume > 0 (exact) |
| G2 | No overlap: every station point of panel *i* lies on its own side of each of its joint planes | (r − r_LE,k)·n̂ ≤ 1e-9 m (weld grid) |
| G3 | Joint rings C₁, C₂ lie in the mitre plane (Newton residual) | \|(r − r_LE,k)·n̂\| ≤ 1e-9 m |
| G4 | No fold: along every generator the ŝ-coordinate is non-decreasing (ĉ, û ⟂ ŝ, so r·ŝ = r_LE·ŝ is exactly monotone in u on the untrimmed loft; trimming must keep that) | (r_{j+1} − r_j)·ŝ ≥ −1e-12 m |
| G5 | Area and volume against an **independent oracle** written for this check: the same specification (panel frames, linear chord/LE/twist/ordinates, mitre planes, step face) evaluated by Gauss–Legendre quadrature of the smooth NACA 4-digit surface over the trimmed parameter domain, crossings by `scipy.optimize.brentq`, volume as the sum of the closed trimmed-panel solids (step faces cancel in that sum) | oracle self-convergence ≤ 1e-9 relative; mesh → oracle with observed order 2 ± 0.2 over the finest three levels; prismatic cases also against the closed-form mitre formulas (1e-11 relative) |
| G6 | Estimate / true-error ratio ρ = estimate / \|Q(default) − Q*\| for wetted area and volume, Q* from G5, at **default settings**, on every model that is not tagged `mitre_fold_risk` | ρ ∈ [0.95, 1.05] (brief). ρ < 0.5: major defect (under-estimate); otherwise outside the band: defect, severity by size. If \|Q(default) − Q*\| is within 10× the round-off floor, only "estimate ≥ true error" is required |
| G7 | The `unquantified` path | Triggered exactly when a trim exceeds half a panel (both sides of the threshold tested). It must also cover every model on which the estimate is invalid: a number reported on a model failing G2–G4, or with ρ < 0.5, is a defect |
| G8 | Newton robustness (large twist change on short panels, sharp kinks, thick sections, near-parallel generators) | Crossings converge (G3). Expectation from reading `loft.py:432-445`: there is no convergence check after the 30 iterations, and a point whose derivative test fails is silently left unmoved. If a valid model can end non-converged without a warning or `unquantified`, that is a defect |
| G9 | Symmetric root on y = 0 with dihedral Γ | Root ring on y = 0 (≤ 1e-9 m). For an untwisted prismatic panel, root point = r_LE + cX x̂ + (cY / cos Γ) ẑ (1e-12 m). The cross-section normal to the panel is the unstretched airfoil. Documented in `docs/modules/geometry.md` and `loft.py` |

Bodies (RC4):

| ID | Check | Expectation / tolerance |
|---|---|---|
| B1 | Knife-edge bodies (vertical → horizontal edge; with a middle elliptic station; superellipse and rectangle variants) | watertight, V within 1 % of `body_volume`; with the exact K-polygon factor, 1e-12 relative where the polygon volume has a closed form |
| B2 | Partly flat bodies | warning naming the flat segment(s), never watertight, volume null, error `unquantified`; degenerate (empty, flagged) **iff** every segment is flat |

Licence tooling (RC5–RC7):

| ID | Check | Expectation / tolerance |
|---|---|---|
| L1 | Every `wheels = [{tag, sha256}]` entry against `uv.lock` | the sha256 is a wheel of the pinned version in `uv.lock`, and the tag is one of the tags in that wheel's file name (exact) |
| L2 | The weaker evidence: cadquery-ocp macOS x86_64 and vtk Linux cp313 wheels accepted on matching library names. Re-examined by downloading the wheels from the `uv.lock` URLs into a fresh empty temporary directory, checking sha256 against the lock, and reading them as zip archives only (never installed or executed) | Same bundled third-party set as the reviewed wheel, judged on names **and** on version strings read from the binaries' bytes. Name equality alone is accepted only if versions also match; any library outside the reviewed `bundled` expression is a defect |
| L3 | Bypass attempts on a pinned package: `versions = ["*"]`, unpinned second entry, duplicate version, glob-like versions, name spelt differently (case, `_`/`-`/`.`), second entry without `wheels`, an installed wheel with several tags | none makes an unreviewed version or wheel pass; each is a `policy-error` or a needs-review |
| L4 | Comment-marker stripping | over every licence text installed by `--all-extras --all-groups`, old vs new fingerprints differ only where the old one was a misdetection; synthetic texts whose lines start with `#`, `;`, `--` or `*` as content gain no false match |

Other:

| ID | Check | Expectation / tolerance |
|---|---|---|
| O1 | RC8: topology cost and properties overhead re-measured | topology reports identical to the pair-based reference (exact); timings within 2× of the documented ones (host load stated); not gated |
| O2 | The implementer's edit of E14 ("2" → "3") and removed xfail markers | legitimate iff the diff removes only markers/comments and changes no input, assertion or tolerance, except E14, and every formerly-xfail test passes |
| O3 | Node version bumps | bumped exactly on the nodes whose outputs changed between `464d9c9` and `3ea0146` (outputs compared on concrete models); no other node consumes the loft |
| O4 | Gate | `bash scripts/check.sh` passes |

### 11.2 Method

- **Independent oracle (G5, G6).** I wrote it from the specification in
  `docs/modules/geometry.md`, not from `loft.py`; it is embedded in
  `tests/verify_geometry_r3_numerics.py` as `_oracle`.
  - Construction: panel frames; chord, LE, twist and ordinates linear in u; NACA 4-digit
    sections from the R-460 equations with x = sin²(β/2); mitre planes through the joint LE.
  - Crossings: bracket scan, then `brentq`.
  - Area: Gauss–Legendre quadrature over the trimmed (t, u) domain, plus the planar caps
    (boundary vector area), the TE base and the step faces.
  - Volume: the sum of the closed trimmed-panel solids, by the divergence theorem.
  - Two limits:
    - *spec*: the exact curved generator, extended to the plane, as documented;
    - *mesh*: the extension beyond a panel end is one straight segment, which is what the loft
      builds.
  - Validation: it reproduces the implementer's closed-form prismatic limit, itself derived
    independently of the loft, to 1.5e-13 m² and 4e-15 m³.
  - Self-convergence (quadrature orders × 1.5): ≤ 3e-15 relative on prismatic cases and
    1.5e-10 on P2; **2.0e-8 on A6 and 1.1e-8 on A9, so above the 1e-9 I set in G5**. This
    comes from the TE-base and step-face strips. It moves ρ by ≤ 1e-4 (the default-setting
    errors are ≥ 1.6e-4 relative), so no conclusion depends on it.
- **G2–G4** are measured on the loft's own station rings (`Mesh.sections`, before welding).
- **Configurations:**
  - the 14 kinked configurations of §9 item 1 (P1–P6, including the RC2/RC3 cases);
  - 19 adversarial configurations, A1–A12: kinks of 0.5°, 2°, 50°, 120°, 150°, 170° and
    −60°; kink + twist (5 → −8 → 10°) + taper (2 → 1 → 0.4) + sweep + 2412 → 0012 blend;
    the same with a symmetric root on y = 0 at 6° dihedral; close consecutive kinks (0.1 m
    panels, trims ≈ 0.4 per end); near-vertical winglets at 89°, 89.9°, 90° and 91°;
    dihedral 85° and anhedral −7° roots on y = 0; σ = −1 surfaces; a short 24 %-thick panel
    with 40° twist after a 90° kink.
  - Newton and fold robustness (G8): a structured sweep (80 models), a seeded random search
    over extreme ranges (2 000 models), and a random search over realistic ranges (1 600
    models).
- **Licence (L1–L4).** A sub-agent working to this report's L-rows did the work. I
  reproduced its tests (86 passed, 7 strict xfail; each fails on its intended assertion
  under `--runxfail`). I also spot-checked L2 myself on the vtk cp313 macOS arm64 (reviewed)
  and manylinux2014 x86_64 wheels:
  - both sha256 match `uv.lock`;
  - 370 native files each, with the names compared differing only by directory
    (`.dylibs/` vs `vtkmodules/`);
  - libpng 1.6.44 and zlib 1.3.1 read from the bytes of both.

  The wheels were downloaded to a fresh empty directory, read with `zipfile` under
  `python -I`, and deleted.

### 11.3 Pass / fail table

| # | ID | Check | Evidence (measured) | Result |
|---|---|---|---|---|
| 1 | G1 | 33 kinked configurations (14 from §9, 19 adversarial), at default and at 4× resolution | all watertight, consistently oriented, V > 0 | **pass** |
| 2 | G2 | no overlap across joint planes | max (r − r_LE)·n̂_out = 1.6e-15 m | **pass** |
| 3 | G3 | joint rings in the mitre plane | max residual 1.6e-15 m | **pass** |
| 4 | G4 | no fold along generators | min Δ(r·ŝ) = −2.4e-18 m | **pass** |
| 5 | G5 | convergence to the oracle, levels n/s = 40/4 … 320/32 | <ul><li>Volume orders 1.88–2.14 on all 32 unflagged cases.</li><li>Area orders 1.91–2.01, except A4 (finest pair 2.34) and A12 (2.50, 3.89). The area error there is a difference of chordwise and spanwise errors of opposite sign, so the order is erratic while ρ stays in band.</li><li>A5 (170°, flagged) does not converge in area (orders 4.58, −2.31, −0.41) and is reported unquantified.</li><li>Mesh limit vs documented surface: ≤ 2.3e-6 relative area, ≤ 1.7e-5 relative volume (see R3-G2).</li></ul> | **pass**, except the stated area-order band on A4 and A12 (not a defect; disclosed) |
| 6 | G6 | ρ at **default settings**, 32 unflagged configurations | <ul><li>Area 0.979–1.034, volume 0.976–1.007 against the loft's limit.</li><li>Area 0.977–1.033, volume 0.976–1.011 against the documented surface.</li><li>Verifier cases: P1 1.0003 / 0.9981, P2 0.9890 / 0.9953.</li><li>A realistic twisted winglet (75°, 2412 → 0012, twist 2 → −2 → −8°): 0.997–1.007 at every level up to 640/64.</li></ul> | **pass** |
| 7 | G6 at fine settings | ρ against the documented surface on panels with curved generators and an extension | <ul><li>A12: ρ_V = 0.63 at 320/32, 0.48 at 400/200; ρ_A = 0.53 at 400/200.</li><li>A9: ρ_A = 0.69 at 320/32, 0.51 at 400/200.</li><li>Against the loft's own limit: A12 ρ_V 0.95, A9 ρ_A 1.02.</li></ul> | **fail: R3-G2** |
| 8 | G7 | threshold | 90° prismatic kink: trims 0.30/0.45/0.499 give `richardson` with ρ = 1.0002 / 0.9999; trims 0.5005/0.55/0.7 give `unquantified` (tag `[1]`, also on the refined mesh) | **pass** (exact switch; conservative above 0.5) |
| 9 | G7/G8 | no number on an invalid mesh; Newton non-convergence reported | <ul><li>Structured sweep: every non-converged case is flagged, but only because the diverged \|Δu\| exceeds 0.5. Residuals reach 8.7e7 m, the trim reported is "2872141.13 of its length", vertices sit at 1.2e6 m, and the mesh status is `ok`.</li><li>Extreme random search (1 866 valid models): 6 Newton residuals > 1e-9 m (up to 2.46 m), 4 overlaps and 37 folds **not flagged**. These have no warning, a non-watertight shell, and a wetted area **with a Richardson error**.</li><li>Realistic random search (1 600 models, 40 flagged): 0 unflagged failures.</li></ul> | **fail: R3-G1** (extreme inputs only) |
| 10 | G9 | symmetric root on y = 0, Γ = ±7°, 5°, 30°, 60° | <ul><li>Root ring \|y\| ≤ 2.1e-17 m.</li><li>Root = r_LE + cX x̂ + (cY / cos Γ) ẑ to 4.4e-16 m.</li><li>First station after the root is the unstretched airfoil (1.1e-16).</li><li>Documented in `docs/modules/geometry.md` (joints; effect on existing models) and the `loft.py` docstring.</li></ul> | **pass** |
| 11 | B1 | knife-edge bodies (V→H ellipse, V→ellipse→H, superellipse n = 4, rectangle; K = 32, 64) | <ul><li>Watertight; V equals the exact lofted-polygon volume to 1.8e-16 relative.</li><li>Against `body_volume`: −0.64 % (K = 32), −0.16 % (K = 64); rectangle exact.</li><li>ρ = 1.000 (V→H ellipse, K = 32).</li></ul> | **pass** |
| 12 | B2 | partly flat bodies | <ul><li>Warning names the flat segment(s); never watertight; volume null.</li><li>Degenerate iff every segment is flat (5 cases).</li><li>Deviation from §11.1: the *area* error is a number, not unquantified. Checked against an independent quadrature (flat sheet 2 m², line → ellipse loft, ellipse cap): ρ = 0.958, valid.</li></ul> | **pass** |
| 13 | L1 | 14 `wheels` entries vs `uv.lock` | 14/14 sha256 of the pinned version, tag in the file's expanded tag set. Unpinned: 9 cadquery-ocp wheels (manylinux_2_28, win_amd64) and 9 vtk wheels (win_amd64, Linux cp312/cp314/cp314t), as documented | **pass**; R3-L1 (sha256 never enforced by the audit) |
| 14 | L2 | weaker evidence, re-read from the bytes | <ul><li>8 wheels, sha256 matching `uv.lock`.</li><li>cadquery-ocp macOS x86_64 cp312–314: the same 79 native names as the reviewed wheel, and identical version strings in all 79 (libjpeg-turbo 3.2.0, libpng 1.6.59, LibRaw 0.22.2, libtiff 4.7.2, zlib 1.3.2, OpenEXR 3.4.15, OpenJPH 0.31.0, …).</li><li>vtk macOS x86_64 and Linux cp313 x86_64/aarch64: the same 370 native names and the same 36 third-party libraries with identical versions (libpng 1.6.44, zlib 1.3.1, libtiff 4.6.0, HDF5 1.14.6, expat 2.7.0, sqlite 3.47.2, …); the only differences are toolchain strings.</li><li>No library falls outside the reviewed `bundled` expressions.</li></ul> | **pass**. Name equality was sufficient *here*. It is confirmed by version strings wherever the bytes carry one; FreeImage itself, FreeType, OCCT TK*, gl2ps, libxml2 and a few others carry none and still rest on names |
| 15 | L3 | bypass attempts | <ul><li>Caught as a policy error or needs-review: wildcard, glob-like, `>=1` and empty versions, unpinned or duplicate entries, name and ecosystem spellings, no WHEEL file, `wheels` on an unpinned entry.</li><li>**Bypass:** a second `pinned` override for another exact version without `wheels` (R3-L2).</li><li>**Bypass:** `versions` written as a TOML string, giving substring matching; on the real policy this makes the unreviewed cadquery-ocp manylinux_2_28_x86_64 wheel pass (R3-L3).</li></ul> | **fail: R3-L2, R3-L3** |
| 16 | L4 | comment-marker stripping | <ul><li>266 installed texts (247 licence files + 19 `License` fields): 2 changes, both from no match to correct (numpy `ma/LICENSE` → BSD-3-Clause, pyzmq libsodium → ISC).</li><li>0 changes of `detect()` outcome.</li><li>Synthetic `#`, `;`, `--`, `*`, `//` content gains no false match; no words are joined.</li><li>`normalize_text` is used only by `fingerprint()`, not by notice generation.</li></ul> | **pass** |
| 17 | O1 | RC8 cost (load average 8.8–12, 18 cores) | <ul><li>`Mesh.topology` on the refined example mesh: 3.9 ms; old pair-based counting 26 ms (documented: 5.5 / 33 ms).</li><li>`geometry.properties` extra in the graph: +14.0 ms (18.2 → 32.3 ms, median of 15; documented +17 ms, 15 → 32). Isolated: +17.5 ms (documented +20).</li><li>The documented "54 594-triangle mesh: +207 ms" does not state its settings, so it could not be reproduced. An 18 070 → 63 234-triangle mesh: +60 ms.</li></ul> | **pass** (nit: state the settings of the large-mesh figure) |
| 18 | O2 | edits to the predecessor's tests | `git diff 464d9c9 3ea0146 -- tests/verify_*`: only the 7 RC2–RC7 strict-xfail decorators replaced by comments, and E14 "2" → "3" with a comment. No input, assertion or tolerance changed. All formerly-xfail tests pass (gate). R-1, R-2 and the RC1 ×4 xfails are unchanged | **pass** (legitimate) |
| 19 | O3 | node versions | <ul><li>Old (`464d9c9` `loft.py`) vs new on concrete models. Mesh hash and properties change for the example aircraft (max \|ΔA\| 8.9e-5 m²), a dihedral-5° symmetric root (3.8e-4 m²), the 80° winglet (8.9e-3 m²) and the knife-edge body (ΔV 0.26 m³); the fold-risk wing becomes `unquantified`.</li><li>Rectangular and zero-dihedral wings are bit-identical.</li><li>Only `geometry.mesh` and `geometry.properties` consume the loft, and both are at "3". `airfoil.py`, `export.py`, `cad.py` and `model/` are unchanged.</li></ul> | **pass** |
| 20 | O4 | gate | see §11.7 | see §11.7 |

### 11.4 Defects

| ID | Severity | Location | Expected | Actual | Test |
|---|---|---|---|---|---|
| **R3-G1** | minor (robustness; extreme inputs only) | `python/aeroforge/geometry/loft.py:432-445` (`_trim_panel_end`), `:543` (fold guard) | Non-convergence of the crossing, and generators that cross a joint plane twice, are detected and reported (warning, `unquantified`). | <ul><li>There is no convergence test after the 30 Newton iterations, and points failing the derivative test are left silently.</li><li>The guard `max_trim > 0.5` catches divergence only incidentally, with a nonsense trim value (2.9e6), vertices at 1.2e6 m and mesh status `ok`.</li><li>It misses moderate non-convergence (residual up to 2.46 m) and double crossings (folds). Those give no warning, a non-watertight shell, and a wetted area reported **with a Richardson error**.</li><li>Seen only with twist changes of 40–90° or 3–10× inverse taper on panels shorter than the chord. None in 1 600 realistic-range models.</li></ul> Fix: check the final residual and \|step\| after Newton, check that each crossing lies between the panel's other crossing and the next station, and route either failure to the fold-risk path with its own message. | `verify_geometry_r3_numerics.py::test_r3_g1_invalid_trim_is_detected_and_reported` ×3 |
| **R3-G2** | minor (numerical error bars at fine settings) | `loft.py:442-444`; validity claim in `properties.py` docstring and `docs/modules/geometry.md` ("the O(h²) expansion holds per smooth piece") | The loft converges to the documented surface (generator extended along the exact loft formula), so the estimate holds at every resolution. | <ul><li>On the outside of a bend, the end ring is replaced by the crossing and joined to the next station by one straight segment that is **never subdivided**. Where the generator is curved (twist or section change), the loft converges to a different surface.</li><li>A9: 2.3e-6 relative area, 1.7e-5 relative volume. A12: 8.7e-6 relative volume.</li><li>Richardson cannot see this. At default settings ρ stays in [0.95, 1.05]. At fine allowed settings ρ against the documented surface reaches 0.48–0.69 (under-estimate) or 1.5–3.6 (over-estimate).</li><li>Prismatic and untwisted single-airfoil panels are unaffected (straight generators), as is the realistic twisted winglet (< 2e-9).</li></ul> Fix: subdivide the extension at the panel's spanwise step, or state that the extension is linear and treat it as part of the definition. | `…::test_r3_g2_estimate_valid_at_fine_settings_against_the_documented_surface` |
| **R3-L1** | minor | `scripts/license_audit.py:1038-1049` (`judge`: tags only), `:351-360` | A review pinned to `{tag, sha256}` covers only the reviewed file. | The sha256 is never compared during the audit. With the reviewed cadquery-ocp sha256 replaced by `0`×64, the result is still accepted-with-conditions with `failures()` empty. Byte identity relies on uv's install-time hash check, so it holds only in environments synced from `uv.lock`. | `verify_geometry_r3_licence.py::test_l1_audit_enforces_the_recorded_wheel_sha256` |
| **R3-L2** | minor | `scripts/license_audit.py:268-296` (`_check_pins`); `licenses/policy.toml:245-246` | The policy header says "other overrides for the package are policy errors"; no second entry lets an unreviewed wheel pass. | A second `pinned = true` override for another exact version, without `wheels`, `bundled` or `conditions`, loads with no error. That version passes on every platform as plain `pass`, and the conditions and platform pin are dropped. | `…::test_l3_second_pinned_version_without_wheels_does_not_pass` ×3 |
| **R3-L3** | minor | `scripts/license_audit.py:320-364` (no type check), `:264`, `:283`, `:290-294` | `versions` must be a list of exact versions. | `versions = "8.0.1.1.0"` (a string) loads; matching becomes a substring test and the duplicate check compares characters. On the real policy, such an entry placed before the reviewed one makes the unreviewed cadquery-ocp manylinux_2_28_x86_64 wheel pass with `failures()` empty. | `…::test_l3_versions_as_string_cannot_bypass_the_pin` ×3 |

Observations (no defect raised):

* **Fold-risk wings still report values.** A wing tagged `mitre_fold_risk` reports its wetted
  area, and its volume when watertight, with only the error `unquantified`. This is the
  documented behaviour. On diverged cases those values are meaningless: one wing had
  V = 230 m³ against about 0.3 m³ expected. R3-G1's fix would cover this.
* **Cross-module.** The symmetric root on y = 0 with dihedral is now stretched by 1/cos Γ,
  and kink sections by 1/cos(κ/2). AeroSandbox and AVL place the unstretched section there,
  so wetted area and volume from geometry differ from what an aero adapter would mesh:
  +0.75 % root thickness at 7°. This is consistent, documented, and the geometry is right
  (the mitre of the panel).
* **Threshold edge.** The fold tag of the coarse mesh decides alone. A wing at exactly the
  threshold could, in principle, be tagged on the refined mesh only; this was not observed,
  because the maximum sampled thickness is equal at 40 and 80 intervals.
* **Wheel pins.** cadquery-ocp has no pinned Linux or Windows wheel. Under cross-platform support (Windows, macOS, Linux), the gate
  therefore fails on Linux and Windows hosts while the `cad` extra is installed. This is by
  design and documented.

### 11.5 Recommended status per component

| Component | Recommended status |
|---|---|
| Wing lofting with kinks (mitre trim), realistic geometry | **numerically verified** (G1–G6 against an independent oracle). R3-G1 is open for extreme inputs |
| Symmetric root on y = 0 with dihedral (1/cos Γ) | numerically verified; documented |
| Numerical error estimates (D5) on kinked wings | **numerically verified at default settings** (ρ 0.976–1.034 on 32 kinked configurations). At fine settings on panels with curved generators and an extension: implemented, until R3-G2 |
| Bodies, RC4 (knife-edge, partly flat) | numerically verified |
| `Mesh.topology` (RC8) | numerically verified (identical counts); cost statement accurate |
| Graph nodes and versions | numerically verified |
| Licence tooling (RC5–RC7, `wheels` pin) | implemented. RC6 and RC7 are fixed; RC5 is fixed for the reported cases, but R3-L2 and R3-L3 are open, as is R3-L1 |
| `cad` extra licence | accepted with conditions for the 14 listed wheels; the evidence was re-confirmed from the wheels' bytes. needs-review elsewhere |
| RC1 | open (cross-module, unchanged) |

### 11.6 Merge recommendation for PR #27

**Merge.** RC2–RC4 and RC6–RC8 are resolved, and RC5 is resolved for the cases reported in §9.
Every new defect is minor, and none affects realistic geometry at default settings or the
licence outcome of the current policy and lock.

File these as issues, preferably fixed in a follow-up before the `cad` extra or fine-mesh error
bars are relied on:

- R3-G1: a post-Newton residual check, routed to the fold-risk path. A few lines.
- R3-G2: subdivide the extension, or document it as linear.
- R3-L3: type-check `versions`. One line.
- R3-L2: reject any second override of a pinned package, as the policy header already says.
- R3-L1: compare the installed wheel's RECORD or lock hash, or document that the pin relies on
  uv's install-time hash check.

RC1 still blocks `feat/adapters-aero` and `feat/avl-xfoil`, as stated in §9.7.

### 11.7 Gate

`bash scripts/check.sh` (full), on this branch with both new test files: **All checks passed**,
exit 0.

- **pytest:** 937 passed, 18 xfailed, 0 failed, 0 skipped. The xfails are R-1, R-2 ×2, RC1 ×4,
  R3-G1 ×3, R3-G2, R3-L1, R3-L2 ×3 and R3-L3 ×3.
- **Also passing:** cargo fmt, clippy, cargo test, cargo deny, ruff, the licence audit (156
  packages: 150 pass, 2 accepted-with-conditions, 2 acknowledged needs-review, 2 not installed),
  the notices check and pip-audit.

The gate was run again on the committed tree before pushing.

## 12. Implementer resolution of §11

Implementer: the geometry implementation agent (not a verifier). Branch `feat/geometry`
(PR #27), after fast-forwarding to `origin/verify/geometry-r3` (91f0a4a). Platform: macOS
arm64, CPython 3.13. RC1 is cross-module and is **not** addressed here; its four strict xfails
are unchanged.

### 12.1 Changes to tests (disclosed)

- **Verifier tests.** The strict-xfail decorators of R3-G1 (×3), R3-G2, R3-L1, R3-L2 (×3) and
  R3-L3 (×3) were replaced by a comment naming the fix. No assertion, tolerance or input of
  those tests was changed, and each one now passes. The verifier's oracle was not modified.
- **E14** (`verify_geometry_recheck_numerics.py`) asserted version "3". The fixes below change
  the outputs of both nodes, so both are at **"4"**, and the assertion now reads "4" (still an
  exact check), with a comment, as in §10.1.
- **Implementer's own test** `test_tapered_twisted_kink_converges_and_richardson_is_valid`
  (`tests/test_geometry_kinks.py`) required spanwise-only halving to at least halve the
  differences. With the stations now following the trim, it failed on the volume. The cause is
  not the trim: the fixed quad diagonal of a twisted quad leaves an `h_t·h_s` cross term, so
  spanwise-only refinement at fixed chordwise resolution is first order in volume. This was
  measured on an untrimmed twisted panel too, i.e. it predates this change. The Richardson
  estimate refines both counts together, so the test now checks joint refinement (40·2^k /
  4·2^k, k = 0…3): successive difference ratios must lie in [3.6, 4.4] (4 ± 10 %) for area and
  volume. Measured 3.94–4.003.
- R-1, R-2 and the four RC1 xfails are unchanged and still strict xfail.

### 12.2 Tolerances

- R3-G2 acceptance: the brief's band 0.95 ≤ estimate / |true error| ≤ 1.05, against the
  verifier's oracle (`_oracle`, documented surface), fixed before the runs.
- Shell validity (R3-G1): the verifier's G2/G3 ≤ 1e-9 m and G4 ≥ −1e-12 m, and the dense
  generator check ≤ 1e-9 m, fixed before the runs.
- The asymptotic-range band [3, 5] of the observed ratio is a design parameter of the fix, not
  a test tolerance. It was chosen **after** the sweep of §12.3 was run. Every band from [3, 5]
  to [3.8, 4.2] gave the same result (no accepted estimate out of band apart from the 150°-kink
  area below); [3, 5] rejects the fewest in-band estimates.

### 12.3 Resolution per finding

| ID | Fix | Evidence (measured) | Tests |
|---|---|---|---|
| R3-G1 | `loft.py`. Each crossing: a scan of one panel length from the panel end (256 steps), then safeguarded Newton (bisection when a step leaves the bracket) iterated to round-off; a final residual above 1e-12 × wing size is "not converged", no sign change is "does not reach the joint plane within one panel length". Each trimmed panel end is then certified: trims of the two ends do not overlap; chord extended to the plane > 0; the extended section does not invert; every generator crosses outward; and no second crossing, proved by an interval bound on \|g''\| of `g = (r − o)·n` (exact bound from the loft formula, bisection until each interval is proved root-free or a sign change is found). Finally the trimmed rings are checked against the plane. A joint failing any check is **invalid**: left untrimmed, warned with its reason, the wing tagged `mitre_invalid` and built `closed = false`, so it reports no volume and no estimate. `properties.py`: shell validity (triangles; closed ⇒ watertight; no `mitre_invalid`, `mitre_fold_risk` or `mitre_cs_limit` on the base, refined or coarse mesh) is a precondition of every estimate. | The verifier's three cases: each flagged "the surface folds: a generator crosses the joint plane twice", `unquantified`, no volume. Seeded search on the final code, validity judged independently (verifier ring checks G2/G3/G4, watertightness, dense 4097-point check of every trimmed generator against the verifier's `_Panel`): **extreme** family (twist changes up to ±90°, 3–10× inverse taper, panels 0.05–3 chords, kinks up to ±170°), 2 000 seeds, 1 908 lofted: 806 report an estimate, all watertight, max G2/G3 3.5e-14 m, dense check 3.2e-14 m; 795 `mitre_invalid` (reasons over their 806 invalid joints: 749 no crossing within one panel length, 50 double crossing, 5 inverted section, 2 overlapping trims); 307 fold risk (valid: dense check ≤ 3.7e-14 m; unquantified). **No invalid shell reports an estimate.** **Realistic** family (twist changes ±15°, taper 0.3–1, panels 0.25–6 chords), 1 600 seeds, 1 599 lofted: 1 591 report an estimate (all watertight, max G2/G3 1.6e-14 m, dense 1.6e-14 m), 6 fold risk, 2 invalid (no crossing within one panel length), both genuine by the oracle's own `_crossing`: seed 174 has 51 generators with no crossing within 4 panel lengths, seed 1382 needs 1.198 panel lengths. Before the fix, the verifier found none of its failures in this family either. | `test_r3_g1_…` ×3 (verifier); `tests/test_geometry_mitre_validity.py`: overlap, no crossing, double crossing, fold risk, control-surface limit (×2), not-watertight, flags on the refined/coarse mesh (×6), seeded 60-model search |
| R3-G2 | `loft.py`: each generator's stations are spread over its own trimmed range `[a_i, b_i]` by a piecewise-linear map of the nominal stations that keeps the ends and the control-surface limits; the extension is refined with the panel, and the loft converges to the documented surface. Generators with `[a_i, b_i] = [0, 1]` keep the nominal stations. A control-surface limit inside a trimmed range is dropped on that panel (warned, `mitre_cs_limit`, unquantified). `properties.py`: **asymptotic-range check**. `geometry.properties` also lofts a coarse mesh (`coarsened_settings`: airfoil intervals, spanwise and blade subdivisions halved) and reports a lifting surface's or blade's estimate only if `(Q(2h) − Q(h)) / (Q(h) − Q(h/2))` of area and volume lies in [3, 5]; odd counts or counts at their minimum (no coarse level) give `unquantified`. | Verifier's R3-G2 case (A12, short twisted 0024 panel after a 90° kink) at 320/32: ρ_A = 0.9997, ρ_V = 1.0007 (verifier: 0.48–0.69); accepted by the check. Sweep of the verifier's 32 wing cases × `airfoil_intervals` {8, 20, 40, 80, 160, 320, 400} × `spanwise_subdivisions` {2, 4, 8, 32, 100, 200}, three levels each (2 688 area and volume estimates): **without the check** ρ 0.675–2.47 (68 out of band; at s = 1 or n = 4, ρ down to 0.07 and 0.09); **with it** 2 488 accepted, all 64 default estimates accepted (ρ_A 0.9949–1.0010, ρ_V 0.9960–1.0006); every accepted estimate has ρ 0.983–1.042, except the area of A4 (150° kink), whose accepted ρ reach 0.81–2.47 against the oracle — an oracle-side error (§12.4): against the corrected reference A4's accepted ρ are 0.975–1.015, so all accepted estimates lie in **0.9745–1.0423**. Bodies (not checked): ρ_V 0.971–1.026 for K = 8…1024 at every `body_subdivisions`. | `test_r3_g2_…` (verifier); `test_wing_estimate_needs_a_coarse_level…` (×5), `test_coarsened_settings_…`, `test_accepted_estimates_are_in_band_against_the_independent_oracle` (×3, slow), `test_untrimmed_wings_never_take_the_remap_path` |
| R3-L1 | `license_audit.py`. At load, each `wheels` `{tag, sha256}` must be a locked wheel of the pinned version in `uv.lock` whose file name carries that tag. Each entry also carries `record`: the sha256 of the reviewed wheel's own `RECORD` rows, sorted, with installer-written entries removed (`--wheel-record WHEEL` computes it from the wheel; it reads the zip only and checks every member against `RECORD`). In the audit, the installed `RECORD` must have that digest, every file it lists must exist with its recorded size and sha256, and the package's top-level directories may hold no unlisted file; otherwise needs-review (fails). Not verified, and documented: the wheel file's own sha256 (gone after install; uv checks it against `uv.lock`), files outside the package's directories. | The 14 `record` digests were computed from wheels downloaded from the `uv.lock` URLs into an empty temporary directory, each sha256-checked against the lock. Installed digests match: cadquery-ocp 420 files in 0.22 s, vtk 583 files in 0.42 s. The verifier's 0×64 sha256 is now a policy error. A synthetic wheel installed by an installer simulation: a changed file, an extra file and another build of the same version each give needs-review. | `test_l1_…` (verifier); `test_wheel_hash_must_be_the_locked_wheel_of_that_tag`, `test_every_real_wheel_pin_carries_a_record_digest`, `test_installed_files_are_compared_with_the_reviewed_wheel` |
| R3-L2 | A pinned package must have **exactly one** override; any second override (another exact version, with or without `wheels`, a wildcard or a duplicate) is a policy error, not a merge. A package with a policy error has **no** override applied, so every installed version is an unacknowledged needs-review: no path drops its conditions. | The verifier's three cases now fail the audit with a policy error and needs-review. The real policy loads with no errors. | `test_l3_second_pinned_version…` ×3 (verifier); `test_any_second_override_of_a_pinned_package_is_rejected` |
| R3-L3 | `versions` must be a TOML list of exact version strings (no wildcards); anything else is a policy error. Matching is list membership, never substring. | The verifier's three cases fail at load. | `test_l3_versions_as_string…` ×3 (verifier); `test_versions_must_be_a_list_of_exact_strings` |
| RC8 (doc) | The "54 594-triangle mesh: +207 ms" figure did not state its settings and could not be reproduced with any combination of the mesh counts for the example aircraft (default 5 678, refined 18 118). It is **withdrawn**, and the cost is re-measured with stated settings (now including the coarse level) in `properties.py` and `docs/modules/geometry.md`. | macOS arm64, 18 cores, load 8–15, median of 15, isolated: example aircraft at default settings (5 678 triangles; refined 18 118, coarse 2 238): base 11 ms, extra 32 ms (25 ms without the coarse level); at 80/8, body 64/2 (18 070; 63 234; 6 254): base 28 ms, extra 92 ms (81 ms). | — (timing) |

### 12.4 Finding against the verifier's oracle (not fixed here; for the verifier)

On A4 (150° kink) the oracle's step-face area (C₁ → C₂ in the mitre plane) is **0.3437184 m²**.
A dense polygon between the oracle's own crossing curves (`_crossing` on `_Panel`, the same
quadrilateral and end-triangle construction, N = 4 000 and 8 000 points, Richardson-extrapolated)
gives **0.3437269 m²**: the oracle is 8.6e-6 m² (8.2e-7 of A*) low. The mesh's
Richardson-extrapolated area agrees with the dense polygon, not with the oracle. On all other
cases the two agree to ≤ 8e-9 of A*, except A3 (120° kink, 7.3e-8). Raising the oracle's inner
16-point Gauss rule to 1 024 points does not change its value (0.34371837 → 0.34371836), so the
error is elsewhere in its step-face integral (probably the outer integration across the points
where C₁ and C₂ cross). This also explains why the verifier exempted A4's area from its own
order check (`_ORDER_EXEMPT_AREA`). With the step face replaced by the dense polygon, A4's
accepted ratios are 0.975–1.015.

### 12.5 Other changes and effect on outputs

- **Node versions:** `geometry.mesh` and `geometry.properties` **3 → 4**. Outputs change for
  wings with mitre-trimmed joints (stations follow the trim; invalid joints are now open shells
  with no volume), and `geometry.properties` reports `unquantified` for wings and blades
  outside the asymptotic range or with counts that cannot be halved.
- **Wings without trimmed joints are bit-identical** (read: whose joints need no trim beyond
  round-off; wording corrected in §14 after the verifier's nit) to the r3 code (91f0a4a): same
  `Mesh.sha256`, rings and lines for a rectangular, a symmetric rectangular, a symmetric
  trapezoid and a tapered, twisted straight wing at 40/4 and 12/3. Example aircraft: vertices
  move by ≤ 4.4e-16 m (round-off of the crossing, now iterated to round-off, and of the
  symmetric root ring snapped to y = 0), and every wetted area and volume is identical.
- **Line points** (LE, TE, hinge) at plain stations come from the model section, not the
  remapped skin ring, so they follow the model (the verifier's orientation tests E1/E3/E4).
- **Partly flat bodies** are built `closed = false` (tag `flat_segments`), so an open flat part
  is not reported as a non-watertight closed shell; their area estimate stays a number, as
  the verifier's B2 test expects.

### 12.6 Remaining limitations

- The "not converged" crossing (status 2) never occurred in the searches; it is handled, but
  no regression test constructs it.
- Rotor blades are subject to the asymptotic-range check but were not measured against an
  oracle. Rotor disks and bodies are not checked; disks were not measured in this round.
- `richardson_errors(mesh, props, fine)` without the coarse mesh (library use, and the
  verifier's tests) gives the unchecked two-level estimate; `geometry.properties` always
  passes the coarse mesh.
- Joints flagged invalid are left untrimmed by construction, so the shell overlaps itself
  there; the wing still reports a wetted area (no volume, no estimate), as for §11's fold-risk
  observation.

### 12.7 Recommended status after the fixes (implementer's view; for re-verification)

| Component | Status |
|---|---|
| Wing lofting with kinks, including extreme inputs | invalid trims detected and reported (R3-G1); pending independent re-check |
| Numerical error estimates (D5) | valid on accepted estimates at every allowed setting measured (0.9745–1.0423 against the oracle with the corrected A4 step face); unquantified outside the asymptotic range |
| Licence tooling (R3-L1–L3) | fixed |
| RC1 | open (cross-module) |

### 12.8 Gate

`bash scripts/check.sh` (full) on the final tree: **All checks passed**, exit 0. The tree was
identical to the commit except for this subsection's text.

- **pytest:** 989 passed, 7 xfailed, 0 failed, 0 skipped. The xfails are R-1, R-2 ×2 and
  RC1 ×4; the 11 R3 xfails are removed and their tests pass.
- **Also passing:** cargo fmt, clippy, cargo test, cargo deny, ruff, the licence audit (156
  packages: 150 pass, 2 accepted-with-conditions with installed files verified against the
  reviewed wheels, 2 acknowledged needs-review, 2 not installed), the notices check and
  pip-audit.

## 13. Round-4 re-check (fourth independent verifier, 2026-12-10)

Verifier: an independent agent that is not the implementer and was not an earlier verifier.
Branch `verify/geometry-r4`, created from `origin/feat/geometry` at `666356c` (PR #27). Scope:
`3ace7c4` (licence audit, R3-L1–L3) and `666356c` (geometry, R3-G1, R3-G2, RC8), compared with
`91f0a4a`. Platform: macOS arm64, CPython 3.13, a fresh `uv sync --locked --all-extras
--all-groups` in this worktree (no copied `.venv` or `target/`). The implementation is **not
modified**. New tests are in `tests/verify_geometry_r4_*.py`.

### 13.1 Expectations and tolerances (written and committed before any check was run)

Reading `loft.py`, `properties.py`, `nodes.py` and `license_audit.py` at `666356c` (code read,
nothing run) gives the expectations below. A row's tolerance is fixed here and is not changed
after the run.

R3-G1, joint validity:

| ID | Check | Expectation / tolerance |
|---|---|---|
| V1 | The "proved curvature bound" (`_PanelGeometry.curvature_bound`, `_certify`), re-derived step by step: (a) `g = (r − o)·n = (r_LE − o)·n + Re[N̄ e^{−iθ} c W]`, `N = n·x̂ + i n·û₀`; (b) `g'' = Re[N̄ e^{−iθ}(Z'' − 2iθ'Z' − θ'²Z)]` with θ'' = c'' = W'' = 0; (c) sup of \|c\| and \|W\| on an interval is at an end (convex); (d) the three interval upper bounds (chord interpolant + MΔ²/8, and the two one-sided Taylor bounds); (e) the certified range is the whole trimmed range, extension included; (f) units (twist in rad) and the round-off margin | Each step holds, or it is a defect (major if a bound can be exceeded on a reported shell). Numerical check: on every generator of every model in V2 that reaches `_certify`, \|g''\| sampled densely (5-point finite differences of the loft formula, independent code) ≤ M (ratio ≤ 1 + 1e-6) |
| V2 | My own seeded random search (seeds disjoint from the implementer's), validity judged by **my own oracle**: (i) exact topology (watertight, oriented, V > 0); (ii) a mesh self-intersection test (every edge against every non-incident triangle, independent of any loft formula); (iii) the r3 ring checks G2/G3/G4 at 1e-9 / −1e-12 m; (iv) every trimmed generator sampled at 8 193 points of the oracle's exact panel (`_Panel`, the r3 NACA-equation surface), g ≤ 1e-9 m. Families: extreme (twist changes to ±90°, 3–10× inverse taper, panels 0.01–3 chords, kinks to ±179°), high camber (NACA 6–9 % camber), realistic, and targeted cases straddling the certificate's decision (bisection on one parameter between "valid" and "invalid") | **No shell that fails (i)–(iv) reports an estimate.** One such case = **major** defect. Invalid shells that the loft flags are fine; valid shells flagged invalid are reported as conservatism (counted, not a defect) |
| V3 | Fallback of an invalid joint | `closed = false`, `mitre_invalid` tag, warning, volume None, area/volume error None with `unquantified: invalid mitre …` in `richardson_errors` **and** in the `geometry.properties` node row; total wetted-area error None. Expectation from reading `nodes.py:314-326`: `total_wetted_area` still **includes** the invalid wing's (self-overlapping) area, and the result-level `numerical_error_method` stays `richardson`; the `geometry.mesh` row shows the wing as not watertight, with no field naming the invalid joint (warnings only). Judged: clear if a caller reading only structured fields can tell the wing is invalid; otherwise a minor defect. Downstream: no node on the open branches (`feat/analyses`, `feat/service`, `feat/web`) consumes `geometry.properties` volume (checked by `git grep`), so no downstream mass/volume path exists to break |

R3-G2, Richardson gate:

| ID | Check | Expectation / tolerance |
|---|---|---|
| R1 | Theory | For Q(h) = Q* + C h² + D h^q, R = (Q(2h) − Q(h))/(Q(h) − Q(h/2)) → 4, and ρ = estimate / true error is a function of R alone for each q. Derived before running: q = 3 ⇒ R ∈ [3, 5] ↔ ρ ∈ [0.966, 1.037]; q = 4 ⇒ ρ ∈ [0.984, 1.017]; but a first-order contamination (q = 1) gives ρ ∈ [0.80, 1.33] on [3, 5], and ρ ∈ [0.95, 1.05] needs R ∈ [3.79, 4.19]. So [3, 5] is defensible **iff** the leading discretisation error is O(h²) with higher-order corrections only. Checked numerically in a test (pure algebra) |
| R2 | My pre-registered criterion, on wings **not** in the implementer's sweep (new seeded realistic and moderately extreme valid wings, plus odd/unbalanced settings), ρ against the r3 oracle (documented surface) | Every estimate the gate accepts has ρ ∈ [0.95, 1.05] for area and volume. ρ < 0.5 on an accepted estimate: major; otherwise outside the band: minor. Also reported: how many estimates [3.79, 4.19] would reject that [3, 5] accepts |
| R3 | Unquantified when the gate fails | `richardson_errors` row, node row and node total all null with the reason; no number anywhere |
| R4 | `richardson_errors(mesh, props, fine)` without `coarse` | Expected from the code: the unchecked two-level estimate, returned with `method = "richardson"`, identical to the gated one. Classified as a trap (minor) if a caller cannot tell an unchecked estimate from a checked one by the returned value |

Oracle dispute (§12.4):

| ID | Check | Expectation / tolerance |
|---|---|---|
| O1 | A4 step-face area re-derived independently: the step face is the ruled strip P(s, t) = (1 − s) C₁(t) + s C₂(t) in the mitre plane, so its area is ∫∫ \|α(t) + β(t) s\| ds dt with α = n·(C₁' × D), β = n·((C₂' − C₁') × D), D = C₂ − C₁. The inner integral is done **in closed form** (\|α + β/2\| without a root in [0, 1], (α² + (α + β)²)/(2\|β\|) with one), the outer by Gauss–Legendre on pieces split at every root of α and α + β (where the integrand has a kink), increasing the order until the value is stable | Self-convergence ≤ 1e-12 relative. If my value agrees with the implementer's dense polygon (0.3437269 m²) and not with the oracle (0.3437184 m²), the r3 oracle is wrong: I fix it on my side, say so, and re-check A4's ρ. If it agrees with the oracle, A4 is a defect |

Node versions and test changes:

| ID | Check | Expectation / tolerance |
|---|---|---|
| N1 | Wings without trimmed joints vs `91f0a4a` (old `loft.py` loaded as a separate module) | Bit-identical `Mesh.sha256`, rings and line points for rectangular, symmetric rectangular (root on y = 0 without dihedral), swept, tapered, twisted single-panel wings, at 40/4, 12/3 and 64/8. Expectation from the code: a **multi-panel wing whose panels are collinear in y–z** (crank in sweep or taper only) has interior joints whose crossings are at u = 1 ± round-off; if that moves a generator off [0, 1], it takes the remap path and is not bit-identical. Reported (not a defect if differences ≤ 1e-15 m and documented as such) |
| N2 | E14 ("3" → "4") | Legitimate iff outputs of both nodes changed between `91f0a4a` and `666356c` on some model and nothing else in the test changed |
| N3 | `git diff 91f0a4a 666356c -- tests/` | Verifier tests: only xfail decorators replaced by comments, E14, nothing else. Implementer tests: no test asserts nothing; the joint-refinement test can fail (checked by running it on an input where it must fail) |

Licence (R3-L1–L3):

| ID | Check | Expectation / tolerance |
|---|---|---|
| L1 | `record` digests vs the reviewed wheels | All 14 wheels downloaded from the `uv.lock` URLs to an empty temporary directory, sha256 equal to the lock, read as zip only; digest recomputed by **my own** implementation of the documented definition; equal to the policy's `record` (exact). Installed cadquery-ocp/vtk RECORD digests equal to the macOS arm64 cp313 entries |
| L2 | Exactly one override per pinned package; exact version lists | Second override in any form, `versions` not a list or containing a glob or blank → policy error, package needs-review, audit fails |
| L3 | Attacks on a **copy** of the installed package (never the real venv): tampered file, same-version other build, symlink in the package directory (to a file and to a directory), `.pth` injection, namespace package sharing a top-level directory | Tampered file and other build: caught. Expectation from reading `check_installed_record`: a **symlinked directory** inside the package is not descended by `rglob` and its files are not reported; a file in `__pycache__` is never examined; `.pth` and files outside the package's directories are out of scope (documented). A namespace directory shared with another distribution gives false "not in RECORD" problems. Each confirmed hole: minor (licence evidence, not runtime safety) |
| L4 | Merge with #22's policy | Build the combined policy of §9.5 on top of `666356c`; it must load with no policy error and pass the audit. If the "exactly one override" rule rejects it, specify the combination |

Other:

| ID | Check | Expectation / tolerance |
|---|---|---|
| C1 | RC8 cost at the stated settings | Median of 15, isolated; within 2× of the documented figures (host load stated) |
| X1 | RC1 ×4 xfails | Still strict xfail, failing on the σ orientation assertion; with `ee98a56` (#20) applied to a scratch copy of the adapter, all four pass |
| G | Gate | `bash scripts/check.sh` passes |

### 13.2 Method

- **Environment.** Fresh `uv sync --locked --all-extras --all-groups` in this worktree. The
  implementation at `666356c` is unchanged; `git diff 666356c -- python scripts licenses` is
  empty. `91f0a4a`'s `loft.py` was loaded as a separate module for N1 and N3.
- **Validity oracle** (`tests/verify_geometry_r4_oracle.py`, written for this round; it does
  not call the loft's crossing or certificate code):
  - exact topology;
  - a brute-force edge–triangle self-intersection test with AABB filtering, strict sides
    beyond 1e-9 of the model size, and barycentrics from signed heights;
  - every trimmed generator mapped back onto the r3 oracle's exact panel (`_Panel`) and
    checked against the joint plane;
  - the r3 ring checks G2–G4.
- **Step-face reference** (O1): the exact ruled-strip integral (inner integral in closed form,
  outer Gauss–Legendre split at every root of α and α + β), the triangulated limit, and the
  exposed area |D₁ △ D₂| of the joint plane.
- **Search** (V2): 3 400 seeded wings in four families, seeds disjoint from the implementer's:
  - extreme, seeds 100000–101499;
  - realistic, 200000–200799;
  - high camber (NACA 6–9 %), 300000–300599;
  - sharp (kinks ≥ 150°, short panels), 400000–400499.

  Each wing was meshed at the default settings, gated as `geometry.properties` does, and
  judged by the oracle at 160/16.
- **Gate sample** (R2): 76 further valid wings (realistic seeds 500000–500049; camber seeds
  510000–510039, the valid ones), each at 17 settings. The settings include unbalanced and
  odd ones (8/2 … 200/4, 32/32, 40/64, 160/32, 41/4, 40/3). Each wing has the full gated
  estimate and the ungated library estimate; ρ is measured against the r3 oracle at nt = 96,
  nu = 48 (self-convergence against 72/36 recorded per wing).
- **Licence** (L1–L4):
  - the 14 reviewed wheels were downloaded from the `uv.lock` URLs into an empty scratch
    directory and read as zip only;
  - attacks ran on APFS clones of the installed cadquery-ocp, never on the real venv, and on
    synthetic distributions in the tests;
  - L4 used a scratch `git merge-tree` of `origin/feat/control` (`0966ee5`).
- **X1**: a scratch merge of #27 with #20 (`ee98a56`) in a temporary worktree, since removed.
- **Changes to my own tests before commit** (disclosed):
  - The O1 test's first tolerance (1e-9 of A* between the r3 oracle and my exact strip) was set
    below the oracle's quadrature error, which I had already measured (7.3e-8 m²). I replaced it
    with the §13.1 decision itself (1e-6 m², against the 8.3e-6 m² separation of the two
    candidate values).
  - The R2 test's area reference was first the documented surface, with the check skipped on
    folded wings. Since the fold detector also fires on discretisation folds, that check never
    ran. It now uses the triangulated reading, which is the mesh's limit (O1).
  - No r3 file was changed.
- **Host**: macOS arm64; load average 12–40 during the runs (other agents' jobs, not mine).
  Timings are therefore upper bounds.

### 13.3 Results against §13.1

| ID | Result | Verdict |
|---|---|---|
| V1 | **Each step of the proof holds.** (a) and (b) re-derived: g'' = Re[N̄e^{−iθ}(Z'' − 2iθ'Z' − θ'²Z)] with Z'' = 2c'W' (c, W linear in u, so c'' = W'' = 0). (c) \|c(u)\| and \|W(u)\| are norms of affine maps, hence convex, so their maxima are at the ends. (d) Each of the three bounds is a valid upper bound on g: chord interpolant + MΔ²/8, and the two Taylor bounds g(a) + g'(a)Δ + MΔ²/2 from each end. `_certify` takes the minimum of the three, which is still an upper bound. (e) The certified interval is the whole trimmed range including the extension. (f) Twist is in radians; the round-off margin is relative 1e-9. Numerically, the exact analytic g'' (`_g2_exact`, independent code, checked against finite differences) gives max \|g''\|/M = 0.999999999 = 1/(1 + 1e-9) over 25 353 generator–plane pairs in 267 `_certify` calls. The bound is tight (attained on prismatic panels) and never exceeded | **pass** |
| V2 | No shell my oracle finds invalid reports an estimate in the extreme (1 500 wings; 69 report), realistic (800; 774 report) or sharp (500; 2 report) families. In the **high-camber family, 2 of 334 reported shells are not embedded**: seeds 300133 (490 edge–triangle crossings) and 300359 (142). Both pass every per-joint check: the joints are valid and the certificate holds. The surface penetrates itself between **non-adjacent panels** (a panel folds back through an earlier one), which no check in the loft looks at. Both report Richardson errors and a volume. A minimal reproducer is three panels at dihedral 0°, 100° and 230° (`_u_turn`, 324 crossings). Conservatism (valid shells flagged invalid) was **not measured**: a flagged joint is not trimmed, so there is no trimmed shell to judge | **fail → R4-G1** (major by the brief's rule; pre-existing, not introduced by `666356c`) |
| V3 | As expected from the code. `richardson_errors` and the node row: volume None, errors None, method `unquantified: invalid mitre …`; mesh row: watertight False plus a warning. Also: the **`geometry.properties` row says `watertight: True`, euler 2**. The invalid wing's self-overlapping 4.31 m² is in `total_wetted_area`; the total error is None but the result-level method stays `richardson`, and the properties result carries no warning. No downstream consumer of `geometry.properties` volume exists on `feat/analyses`, `feat/service` or `feat/web` (`git grep`) | **pass with a minor reporting defect → R4-G3** |
| R1 | The algebra checks out: q = 3 gives ρ ∈ [0.966, 1.037] and q = 4 gives [0.984, 1.017] on R ∈ [3, 5]. With an O(h) term the same band allows ρ ∈ [0.80, 1.33]. The band is defensible because the loft's discretisation error is O(h²) under joint refinement with no O(h) term: piecewise-smooth surface, stations nested under halving, and checked on an untrimmed twisted panel (joint ratios 4.00/4.00). The band is post hoc, but this theory justifies it | **pass** |
| R2 | **Volume:** 979 accepted estimates, ρ 0.9789–1.024, none out of [0.95, 1.05]; the gate does its job. The ungated library path gives ρ 0.4546–4.99, with 21 of 1 292 out of band. The tight band [3.79, 4.19] would reject 86 accepted volume estimates (all 86 in band) and 171 accepted area estimates (160 of them in band), so it would cost more than it saves. **Area:** 979 accepted, 34 out of band (ρ 0.0058–3.97) on 13 wings, all with folded or over-covering step faces. Against the triangulated step-face reading, the limit the mesh actually converges to (O1), see the **gate_tri2** line below. The out-of-band cases come from R4-G2, a reference-surface problem, not from the gate: ρ < 0.5 occurs only on camber 510021, where the strip folds by 1.42 rad. The pre-registered criterion is against the documented surface, so it **fails for area** | volume **pass**; area **fail → R4-G2** |
| R3 | When the gate fails, the `richardson_errors` row, the node row and the node total are all null with the reason (test `test_v3_…` and the implementer's tests) | **pass** |
| R4 | As expected: without `coarse`, the unchecked estimate comes back with `method = "richardson"`, the same as a gated one | **minor → R4-G4** |
| O1 | My exact ruled strip on A4 is 0.343424751293 m², plus TE closure 0.000293931566, total **0.3437186829 m²**; self-convergence 1e-12. The r3 oracle gives 0.3437186 (quadrature error 7.3e-8 m², 7e-9 of A*). The **triangulated** limit, ∫(\|α\| + \|α + β\|)/2, is 0.3434330733 + TE = **0.3437270**, which is the implementer's dense-polygon value. The two differ only where α(α + β) < 0, that is where the strip folds over itself, which A4 does over 0.0348 rad of t. **The r3 oracle is right about the surface it documents** (the ruled strip), and the implementer's diagnosis (outer-integration error) is wrong: raising its order changes nothing because nothing is wrong with it. The mesh converges to the triangulated reading. **Neither is the physical area**: the exposed joint-plane area \|D₁ △ D₂\| is 0.28083 m², 0.063 m² below both (R4-G2). The oracle is not changed. The triangulated reading is added on my side (`step_face_areas`). By the §13.1 rule ("if it agrees with the oracle, A4 is a defect"), A4 is a defect, filed as R4-G2 | **oracle right; A4 → R4-G2** |
| N1 | **Bit-identical** (hash, rings, lines) at 40/4, 12/3 and 64/8 for: rectangular, symmetric rectangular, trapezoid, swept tapered twisted single panel, symmetric root off the plane, with an aileron, a collinear crank without dihedral, and a symmetric crank on y = 0 without dihedral. **Not identical**: a collinear crank *with* dihedral (2.2e-16 m, hash differs), whose crossing falls at u = 1 ± round-off and takes the remap path, and the example aircraft (4.4e-16 m, disclosed in §12.5) | **pass**, nit: "without trimmed joints" should read "whose joints need no trim beyond round-off" |
| N2 | E14 ("3" → "4"): outputs of both nodes changed (trim-following stations, open invalid shells, unquantified rows), and `graph/node.py:200` requires a version bump when helper modules change outputs. Nothing else in the test changed | **pass** |
| N3 | The `tests/` diff from `91f0a4a` contains only: decorator → comment swaps on the 11 R3 xfails, E14, the joint-refinement change in `test_geometry_kinks.py`, and new files. No verifier assertion is weakened. Mutations (estimate gate off, certificate off, precondition off, crossing status ignored) each make at least one implementer test fail. The **joint-refinement** test: its stated reason is confirmed (untrimmed panel twisted 30°: spanwise-only volume ratios 2.08/2.04, first order; joint refinement 3.99/4.00), and its assertion fails on a first-order sequence. However, it **passes on `91f0a4a`'s loft too** (ratios 3.86–4.00), so it is not a regression test for the trim-following stations | **pass**, nit |
| L1 | All 14 wheels' sha256 equal `uv.lock`. Every member of every wheel is listed in its RECORD and matches its hash and size. My own digest of the documented definition equals the policy `record` 14/14, and equals the installed cadquery-ocp (`092412f4…`, 420 files verified by the audit) and vtk digests (test `test_l1_installed_record_digest_…`) | **pass** |
| L2 | A second override under a name variant (`CadQuery_OCP`, `cadquery.ocp`, `CADQUERY-OCP`) is a policy error, and the package becomes needs-review for every version. Together with the implementer's own tests (string, glob, blank, duplicate, complete second review), every bypass I tried fails the audit | **pass** |
| L3 | **Caught:** a 1-byte tamper; a same-size tamper; another build with a consistent RECORD; an extra file; a symlinked file pointing outside; a listed file replaced by a symlink to a modified copy. **Not caught:** (1) a **symlinked directory** inside the package, which `rglob` does not descend; (2) any file planted under **`__pycache__`**, which is skipped wholesale, including a crafted `.pyc` that CPython would load in place of reviewed source. A `.pth` that shadows the package is out of scope, as documented. A listed file replaced by a symlink to an identical copy passes, which is harmless. A file owned by another distribution inside the package directory is reported as "not in RECORD": a false positive, on the safe side | (1), (2) **minor → R4-L1**; namespace: nit |
| L4 | The merge with `origin/feat/control` conflicts in `policy.toml` (2 hunks), `pyproject.toml`, `uv.lock`, `SOURCES` and `THIRD_PARTY_NOTICES`. **Warning:** policy hunk 2's geometry side contains the *whole* cadquery-ocp and vtk overrides, so resolving it with "take control's side" silently drops the cad reviews. The combination below loads with no errors, and the audit then gives pass 150, accepted-with-conditions 2, accepted 1 (matplotlib), needs-review 1 (casadi, acknowledged), not-installed 2, failures none. "Exactly one override" does **not** break the merge: matplotlib has exactly one entry (control's), and duplicating it is correctly a policy error | **pass** (recipe below) |
| C1 | Median of 15 on the example aircraft, load ~13. Default settings: 5 678 / 18 118 / 2 238 triangles (base / refined / coarse), base 11 ms, extra 34 ms (26 ms without the coarse mesh). 80/8 with body 64/2: 18 070 / 63 234 / 6 254 triangles, 28 ms, extra 95 ms (77 ms). The documentation's 11/32/25 and 28/92/81 ms are within 2× | **pass** |
| X1 | The four RC1 xfails fail on the σ assertion (TE z off by 0.3473 m = 2c·sin 10°). **My expectation was wrong:** they test an *inline replica* of the old adapter translation, so they **do not flip** when #20 merges; on the scratch merge they are still XFAIL. #20 carries its own copy (`tests/verify_geometry_recheck_orientation_aero.py`), whose four σ = −1 tests pass on the merge. Also on the merge, **6 cases of #20's `test_te_and_hinge_agree_at_every_section` fail** (90° kink and folding winglet: TE off by 0.0509 / 0.0233 m). Geometry lines at kink joints carry the stretched mitre section M, and #20's expectation uses the model section. They fail with `91f0a4a`'s loft too, so this is pre-existing since RC3; #20's report tested against `3f2fc49` | expectation **not met** (no defect in #27); see §13.6 |
| G | §13.7 | §13.7 |

**gate_tri2** (area ρ against the triangulated reading, A_tri = A_spec + Σ(triangulated −
ruled) per joint, for the accepted estimates on the 13 wings above): 162 estimates, ρ
0.736–1.267, **8 out of band** (34 against A_spec). The re-referencing removes every ρ < 0.5
(camber 510021: 0.006 → 0.736–1.209), so most of the area failure is the reference definition.
The 8 that remain are all on wings with folded strips (camber 510000, 510014, 510021 ×3,
510031, 510039; realistic 500049) at fine settings (64–160 intervals). Oracle
self-convergence there is ≤ 8e-8 relative, so the misses are real: near a fold the step-face
area does not converge cleanly at O(h²), and R ∈ [3, 5] can still pass. By §13.1 that is
minor (ρ ≥ 0.5), and it is filed under R4-G2.

**L4 combination recipe** (`licenses/policy.toml` when #27 and #22 meet):

1. `[review].ids` and the other id lists: take the union of both branches.
2. The `matplotlib` override: take control's entry as it is (`resolved`/accepted, one entry).
   Do **not** also keep geometry's comment-only stub.
3. The `cadquery-ocp` and `vtk` overrides (hunk 2): keep geometry's entries **in full**, with
   `pinned`, `wheels` and `record`, `bundled` and `conditions`. Add control's one sentence on
   the cad extra to their `notes`, not as a second entry.
4. Regenerate `uv.lock` with `uv lock`. `SOURCES` and `THIRD_PARTY_NOTICES` are union plus
   regenerate.
5. Run `uv run python scripts/license_audit.py` and check for no policy errors and both cad
   packages accepted-with-conditions with installed files verified.

### 13.4 Defects

| ID | Severity | Introduced | Finding | Test (strict xfail) |
|---|---|---|---|---|
| R4-G1 | **major** (brief: an invalid shell that reports an estimate) | pre-existing (no global check in any round) | A wing whose panels interpenetrate **non-adjacently** passes every per-joint check and reports a volume and Richardson errors (camber seeds 300133 and 300359; the `_u_turn` reproducer, 0°/100°/230°). Fix options: a global self-intersection test on the built mesh (a BVH over triangles; the cost is about one extra mesh pass), or a conservative check that non-adjacent panel boxes are separated. On a hit, the wing becomes unquantified with no volume, like `mitre_invalid` | `test_r4_g1_interpenetrating_panels_get_no_estimate` |
| R4-G2 | **major** | pre-existing since the RC3 step face (`3ea0146`) | The planar step face is meshed as the ruled strip C₁(t) → C₂(t) at equal chordwise parameter. Wherever that strip covers part of the plane twice (rulings across D₁ ∩ D₂) or folds, its area exceeds the exposed area \|D₁ △ D₂\|. Over-count: A4 0.063 m² (0.6 % of A, **42×** the default-settings area error), A3 1.5e-2 (8.1×), A9 4.4e-3 (1.5×), A6 1.1e-3 (0.49×), P2 5.9e-4 (0.36×), camber 510021 0.22 + 0.50 m²; random realistic wings up to 3.4e-4 m². Richardson cannot see it because the error lives in the limit surface. Near a fold the area also converges irregularly: even against the mesh's own (triangulated) limit, 8 of 162 accepted estimates on folded wings have ρ 0.74–1.27. Volume is unaffected. The r3 oracle and the mesh use two different non-physical readings of the same strip (O1). Fix: mesh the step face as the polygon boolean D₁ △ D₂ (or C₁ and C₂ closed separately, oriented so that the overlap cancels); until then, scope the area estimate to joints without folds or over-cover | `test_r4_g2_step_face_area_is_the_exposed_area_within_the_reported_error` (slow) |
| R4-G3 | minor | `666356c` | On an invalid joint the `geometry.properties` row reports `watertight: True` (euler 2) while the mesh row says False. `total_wetted_area` includes the self-overlapping invalid wing. The result-level `numerical_error_method` stays `richardson` while the total error is None. A caller reading only the structured fields of `geometry.properties` cannot tell that a wing is invalid | `test_r4_g3_invalid_wing_is_reported_consistently_by_both_nodes` |
| R4-G4 | minor (API trap) | `666356c` | `richardson_errors(mesh, props, fine)` without the coarse mesh returns the unchecked estimate labelled `richardson`, the same label as a gated one. On the §13 sample the ungated ρ is 0.004–4.99, with 59 of 1 836 out of band. Fix: label it `richardson (unchecked)` or make `coarse` required | `test_r4_g4_ungated_estimate_is_labelled_as_such` |
| R4-L1 | minor (licence evidence) | `3ace7c4` | `check_installed_record` does not descend into symlinked directories, and ignores everything under `__pycache__` (including a non-bytecode file, or a crafted `.pyc`), while the docs promise that unlisted files are noticed. Fix: walk with `os.walk(followlinks=False)` and report any symlinked directory, and accept under `__pycache__` only `*.pyc` named after a listed `.py` | `test_r4_l1_symlinked_directory_…`, `test_r4_l1_non_bytecode_file_in_pycache_…` |
| nit | — | `666356c` | §12.5's "wings without trimmed joints are bit-identical" also needs "whose joints need no trim beyond round-off" (a collinear dihedral crank differs by 2.2e-16 m) | — |
| nit | — | `666356c` | The rewritten joint-refinement test also passes on `91f0a4a`, so it does not protect the trim-following stations | — |
| nit | — | `3ace7c4` | A namespace file shared with another distribution gives a false "not in RECORD" (safe side). `audit_environment` keeps the first distribution of a name (`setdefault`), so a second installed copy is not audited | — |
| cross-module | — | pre-existing since RC3 | #20's `test_te_and_hinge_agree_at_every_section` fails in 6 kink-with-twist cases against #27's lines, which carry the mitre section at joints. #20's expectation must be updated on merge, or the line contract documented | (in #20) |

### 13.5 Status per component

| Component | Status (verifier's view) |
|---|---|
| Joint validity (R3-G1): per-joint certificate | **sound**: proof checked step by step; bound never exceeded |
| Joint validity: whole wing | **open**: R4-G1, non-adjacent interpenetration not detected |
| Error estimates (R3-G2): volume | **valid** on every accepted estimate measured (ρ 0.979–1.024) |
| Error estimates: wetted area | **valid except at folded or over-covering step faces** (R4-G2); there the reported area itself is biased by more than its error bar |
| Fallbacks and reporting | correct numbers; inconsistent flags (R4-G3, R4-G4) |
| Node versions (E14), bit-identity | correct; wording nit |
| Licence tooling (R3-L1–L3) | **fixed**; holes in the installed-file walk (R4-L1); merge with #22 works with the recipe in §13.3 |
| RC1 | the geometry-side xfails are an inline replica and do not flip with #20 |

### 13.6 Merge recommendation

- **#27 merges after #18**, as planned, **if** the two majors are either fixed or explicitly
  scoped before merge:
  - **R4-G1:** a global self-intersection check (or a documented "wings with non-adjacent
    interpenetration are not detected" limitation, plus the xfail kept).
  - **R4-G2:** either mesh the exposed area, or report the area estimate as unquantified
    where a step strip folds or over-covers. The volume is unaffected. The two minors
    (R4-G3, R4-G4) and R4-L1 can follow in a later round.

  Both majors are pre-existing: neither is a regression from `91f0a4a`, and `666356c` is an
  improvement on it in every row measured here. If the maintainer accepts the majors as
  documented limitations, #27 can merge now with the six strict xfails as tracking.
- **When #20 merges:**
  - remove the four RC1 xfails from `tests/verify_geometry_recheck_numerics.py`. They test an
    inline replica and do not flip; #20's own copy covers σ = −1 and passes;
  - in the same change, update #20's `test_te_and_hinge_agree_at_every_section` for kink
    joints (the line carries the mitre section M), or the merge will be red in 6 cases.
- **When #22 merges with #27:** follow the policy recipe in §13.3. The pitfall is hunk 2.

### 13.7 Gate

`bash scripts/check.sh` (full) on this tree, waited to completion: **All checks passed**, exit 0
(load average about 50 from other jobs during the run). The tree was identical to the
commit except for this subsection's text.

- **pytest:** 1 019 passed, 13 xfailed, 0 failed, 0 skipped (5 min 21 s). The xfails are R-1
  and R-2 ×2 (airfoil), RC1 ×4, and the six round-4 strict xfails (R4-G1, R4-G2, R4-G3,
  R4-G4, R4-L1 ×2). Each round-4 xfail was run with `--runxfail` and fails on its intended
  assertion.
- **Also passing:** cargo fmt, clippy, cargo test, cargo deny (advisories, bans, licences,
  sources ok), ruff, the licence audit (156 packages: 150 pass, 2 accepted-with-conditions
  with installed files verified against the reviewed wheels, 2 acknowledged needs-review,
  2 not installed), the notices check, and pip-audit (no known vulnerabilities).


## 14. Implementer resolution of §13 (2026-12-10)

Base: `f62389f` (the round-4 verifier's commit, merged into `feat/geometry`). Decision text
for this round is here and in the PR #27 description (the local-only project files are not
edited on the branch).

### 14.1 Changes to tests (disclosed)

- **Strict xfail markers removed, tests unchanged** (each now passes as written, replaced by a
  `# R4-… fixed (implementer, §14)` comment): `test_r4_g1_interpenetrating_panels_get_no_estimate`,
  `test_r4_g3_invalid_wing_is_reported_consistently_by_both_nodes`,
  `test_r4_g4_ungated_estimate_is_labelled_as_such`,
  `test_r4_l1_symlinked_directory_inside_the_package_is_reported`,
  `test_r4_l1_non_bytecode_file_in_pycache_is_reported`.
- **R4-G2 marker kept** (`test_r4_g2_step_face_area_is_the_exposed_area_within_the_reported_error`,
  a comment added above it, the test untouched). The defect is fixed in the mesh, but the test
  measures the ruled strip rebuilt from the stored section rings
  (`O.mesh_step_area(m.sections[0].rings, …)`), and the rings are unchanged: they are the loft
  stations, and the CAD export lofts them. So it still fails, on its own assertion
  (strip − exposed = 0.0628 m² > 9.8e-5 m²). The same criterion on the mesh's own step
  triangles is `tests/test_geometry_step_face.py::test_a4_step_face_is_the_exposed_area_within_the_reported_error`
  (passes: |step − exposed| = 1.4e-5 m² ≤ 9.8e-5 m²). Suggested for the verifier: measure the
  triangles in the joint plane instead of the rings, then drop the marker.
- `tests/verify_geometry_r3_numerics.py::test_g7_unquantified_exactly_above_half_a_panel`:
  for the case below half a panel, `e.method == "richardson"` → `e.method == "two_level_unchecked"`,
  with a comment. The test's helper calls `richardson_errors` with three arguments (no coarse
  mesh); R4-G4 asks for exactly that call not to be labelled `richardson`. The two verifier
  tests contradict each other after any R4-G4 fix; the assertion stays exact.
- `tests/verify_geometry_recheck_numerics.py::test_e14_node_versions_bumped`: "4" → "5", with
  a comment (14.4).
- **Area references re-pointed to the exposed step face** (consequence of the R4-G2 fix; band,
  settings, cases and assertions unchanged). Three tests compared the mesh area with the r3
  oracle, whose step face is the ruled strip (`A_spec`, `A_mesh`) or its triangulated reading
  (R2). After the fix the loft converges to the surface with the exposed step face, the one
  §13 names as the wetted area, so these references now have each joint's ruled step replaced
  by the verifier's own `O.exposed_step_area` (raster, see below): the
  verifier's `test_r2_accepted_estimates_are_in_band_on_new_wings` (its comment says the
  reference is "the limit the mesh converges to"), the verifier's
  `test_g5_g6_converges_to_independent_oracle_and_richardson_ratio`, and the implementer's
  `test_accepted_estimates_are_in_band_against_the_independent_oracle`. The helper is
  `geometry_cases.exposed_area_reference`. Before the change, exactly the cases with a
  non-trivial step face failed (g5_g6: P2, A3, A4, A6, A6s, A9, A10; band: P2, A6; R2: seed
  7001 at 100/10, ρ_A 0.92), every other slow test passed. Without the re-pointing these tests
  would require the over-covering strip the verifier filed as R4-G2. Raster resolution: the helper
  first used 3000², and g5_g6 then failed on A9 only (observed orders 2.048, **2.214** > 2.2).
  Diagnosis, not tuning: the 3000² raster under-reads A9's exposed area by 4.8e-6 m² (exact
  boolean 0.041737064 m²), 3 % of A9's error at the finest level (1.5e-4 m²); against the exact
  value the orders are 2.041 and 2.177. The helper now uses 6000² (error 2.3e-7 m²; 6000² and
  12000² agree to 2.2e-8 m²; orders 2.041, 2.179). The band 1.8–2.2 is unchanged. The R2 test
  calls the raster directly; it was moved to 6000² as well (at 3000² it passed, but its finest
  accepted levels have true errors of order 1e-4 m², where 5e-6 m² is not negligible).
- Implementer tests: `tests/test_geometry_numerical_error.py` (the rectangular-wing test makes
  the three-argument call: `"richardson"` → `TWO_LEVEL_UNCHECKED`); `tests/test_geometry_kinks.py`
  (a comment, and the new N3 test).
- New: `tests/test_geometry_self_intersection.py` (42 tests), `tests/test_geometry_step_face.py`
  (90 tests, 7 slow), 8 tests in `tests/test_license_audit.py`.

### 14.2 Resolution per finding

| ID | Fix | Evidence | Test |
|---|---|---|---|
| R4-G1 (major) | `mesh.self_intersections`: transversal intersections between triangles sharing no vertex. Broad phase: a uniform grid (cells twice the median triangle extent per axis, each pair kept only in the first cell the two boxes share), then box overlap, rejection unless each triangle has vertices strictly on both sides of the other's plane, then the six edge–triangle tests (margin 1e-9 × max(size, 1 m); coplanar contact is not an intersection). Run on every wing after lofting (only when its joints are valid). On a hit: warning, tag `self_intersecting` (number of crossing pairs), `closed = false`, so no volume, no error, unquantified with the reason, out of the total | Reproducer `_u_turn`: 484 pairs (the verifier's oracle counts 324 edge crossings). The verifier's seeds 300133/300359 cannot be regenerated: the high-camber generator is not in the repository (`git show --stat f62389f b53e60e`: only the report and the three test files). Replacement: my own seeded high-camber family (NACA 6–9xx camber, 3–4 sections, kinks to ±170°, twist steps ±30°, taper 0.3–1.5, seeds 900000–901999): 1 402 wings with valid joints, judged by the verifier's brute-force oracle: **19 self-intersecting, 19 flagged, 0 false positives**. Also 0 flags on the verifier's 32 valid cases and on the example aircraft at 40/4 and 80/8. Broad phase checked against all-pairs on 400 random boxes (identical pair sets) | `test_interpenetrating_wing_is_an_invalid_shell_without_estimate` (u_turn; camber 900288: panel 3 through panel 1; camber 900997: symmetric, the outboard panel through the mirrored half), `test_valid_cases_are_not_flagged`, `test_example_aircraft_is_not_flagged`, unit tests of the check; the verifier's R4-G1 test |
| R4-G2 (major) | New `step_face.py`: the step face is meshed as **D₁ △ D₂**, a polygon boolean of the two ring polygons in the joint plane (description in §14.3). The adjacent skin edges are split at the crossings (no T-junctions). The face is oriented as the strip it replaces (vector area S(C₁) − S(C₂)), so the volume is the same. Checks: faces inside each outline add up to its area, each face's triangles to the face, no two arrangement edges cross, the arrangement is connected. On failure: the strip is kept, warning, tag `mitre_step_fallback`, area unquantified | **A4: exposed area 0.2808305 m²** (exact boolean of the oracle curves, 14.3; the verifier's raster value 0.28083 is 5.5e-6 low); mesh step face 0.280609 / 0.280775 / 0.280817 / 0.280827 m² at 40/4 … 320/32 (error ratio 4.0 per halving). Wetted area and accepted-estimate band in 14.5. Volumes identical to the strip version (A4 0.581065537 m³ before and after; ≤ 4e-16 relative on all 33 cases). The boolean agrees with shapely on the same ring polygons to ≤ 6.3e-11 m² over 4 246 joints; it converges at second order to the exact exposed area on 127 joints of random wings (14.3) | `tests/test_geometry_step_face.py` (convex pairs vs Sutherland–Hodgman, nested, near-touching, refused cases; volume and watertightness on all 33 cases; mirror symmetry; fallback; control-surface labels; convergence; A4 within the reported error; band on A3/A4/A9) |
| R4-G3 (minor) | `geometry.properties` row: `watertight = closed and edge-watertight` (the mesh row's definition). Invalid shells (`mitre_invalid` or `self_intersecting`) are left out of `total_wetted_area` and named in the new field `total_wetted_area_excluded`, with a node warning. The result-level `numerical_error_method` is the weakest lofted row's (`unquantified: <name>: <reason>`) | Two-wing model (u_turn + A3): rows `watertight` false/true in both nodes; total = A3's area exactly; excluded `["w"]` | `test_invalid_wing_is_reported_consistently_and_left_out_of_the_total`; the verifier's R4-G3 test |
| R4-G4 (minor) | Without `coarse`, the estimate is labelled `two_level_unchecked` (`properties.TWO_LEVEL_UNCHECKED`); numbers unchanged | — | `test_estimate_without_coarse_level_is_labelled_unchecked`; the verifier's R4-G4 test |
| R4-L1 (minor) | `check_installed_record` walks with `os.walk(followlinks=True)` and a real-path guard (each real directory once: a link cycle ends), reports every symlinked directory, and checks the files behind it. Under `__pycache__`, a file must be `<module>.<cache tag>[.opt-1/2].pyc` of a source listed in `RECORD` and verified, with this interpreter's magic number, and its code object must equal that source compiled now (code equality ignores `co_filename`); anything else is reported | Real environment: all 150 installed `.pyc` of the two pinned packages match; audit result unchanged (150 pass, 2 accepted with conditions, 2 acknowledged needs-review, 2 not installed) | 8 tests in `tests/test_license_audit.py` (listed and optimised bytecode accepted; changed, unlisted, wrong magic, non-bytecode, bytecode of a modified source reported; symlinked directory and a link cycle; duplicate install); the verifier's two R4-L1 tests |
| N3 (nit) | New slow test: A12 (short twisted panel past a 90° kink) at 160/16, gated estimate vs the r3 oracle, band [0.95, 1.05] for area and volume | Passes now (ρ_V 1.0004, ρ_A 0.9998). **Fails on `91f0a4a`'s loft** (swapped into the current package): ρ_V = 0.855, ρ_A = 1.38 | `test_trimmed_extension_converges_to_the_documented_surface` |
| nit §12.5 | Wording: "wings whose joints need no trim beyond round-off" (§12.5 annotated, `docs/modules/geometry.md` corrected, with the 2.2e-16 m collinear-dihedral case) | — | — |
| nit (namespace) | Kept on the safe side: a file of another distribution in a shared namespace directory is still reported "not in RECORD". Accepting it would need the other distribution's RECORD to vouch for it; not done | — | — |
| nit (duplicate copies) | `audit_environment`: a distribution installed more than once is an unacknowledged needs-review ("N installed copies … only the first found was audited") | — | `test_a_second_installed_copy_makes_the_package_need_review` |

### 14.3 The step face: method and validation

**Method.** C₁ (end ring of the inboard panel) and C₂ (start ring of the outboard panel) lie in
the joint plane. In a 2-D basis of that plane (fixed by the outlines, so a mirrored wing gets
the mirrored triangulation exactly): points within 4 nm (four times the weld tolerance) are
merged; a point within 4 nm of another outline's edge is inserted into it; every proper
crossing of an edge of C₁ with an edge of C₂ is inserted into both (and snapped to a point
within 4 nm). Edges that both outlines share stay in the arrangement but never bound the face:
the two skins meet there directly. Faces come from a half-edge walk (face on the left). Each
face is inside or outside C₁ and C₂ by the direction of its own boundary edges relative to that
outline's ring order; a point-in-polygon test is used only for a face with no edge of one
outline. The faces in exactly one region are ear-clipped (weakly simple polygons, pinch points
allowed). Orientation: the region in C₁ only along S(C₁), the region in C₂ only against
S(C₂) (S: vector area in ring order), the same edge directions as the strip triangles, so the
face joins the skin consistently and the volume is unchanged. Each skin triangle on a split
ring edge becomes a fan from its opposite vertex.

**Two bugs found and fixed during development** (both caught by the consistency checks, so
they produced the fallback, never a wrong area). (1) Crossings were first accepted only when
all four end points lay clearly off the other line; with a point of C₂ 6.5 nm from a point of
C₁ (realistic random wing 800136) a real crossing was dropped. Now crossings use strict sign
changes and are snapped. (2) Shared edges were first removed from the arrangement; one with
D₁ ∩ D₂ on one side and the outside on the other is a real face boundary, and removing it
merged the two faces. Both are regression tests (`test_nearly_touching_vertices_at_a_crossing`,
and the 4 246-joint check below).

**Validation**, independent of `step_face`:

- **Same polygons, other implementation**: shapely's symmetric difference of the two ring
  polygons (run in a throw-away environment, `uv run --with shapely`; shapely is not a project
  dependency), every joint of 2 000 random wings (1 000 high-camber, 1 000 of the verifier's
  realistic family) at 40/4 and 80/8: **4 246 joints, max |difference| 6.3e-11 m²** (snap
  tolerance level), 0 fallbacks, 0 non-simple outlines. Re-run on the final code (after both
  bugs below were fixed): **2 546 joints, max |difference| 2.6e-11 m²**, 0 fallbacks.
- **Exact surface**: the exact exposed area of the verifier's oracle curves (shapely on 4 000–16 000
  points per curve, converged to 1e-9 m²) against the mesh step face, 127 joints of 120 random
  wings: max relative error 3.0e-3 / 9.9e-4 / 2.8e-4 at 40/4 / 80/8 / 160/16, error ratio per
  halving median 4.02 (5–95 %: 2.9–4.5). Exact values: A4 0.280830549, A3 0.101101200,
  A9 0.041737064 m² (the raster oracle gives 0.280825, 0.101099, 0.041732 at 3000²).
- **Convex pairs** against Sutherland–Hodgman (40 random pairs, rotated into 3-D): to 1e-10.
- **Robustness on wings** (each wing built with the step face and with the strip; wings
  whose joints are `mitre_invalid` or whose model is rejected are left out):
  - 40/4: 1 018 wings, 0 fallbacks, all watertight, relative volume change ≤ 8e-12;
  - 80/8: 687 wings (397 realistic, 290 high-camber), 0 fallbacks, all watertight, relative
    volume change ≤ 1.4e-11; the step-face area is never above the strip's by more than
    7.7e-12 m²; 3 more wings are self-intersecting in both versions;
  - 160/16: 174 wings, 0 fallbacks, all watertight, relative volume change ≤ 4.3e-12; 1 more
    wing is self-intersecting in both versions.
  No wing is self-intersecting with the strip but not with the step face, or the reverse.

### 14.4 Effect on outputs and node versions

Both node versions bumped from "4" to "5" (`graph/node.py` requires it when helper modules
change outputs): every wing with a trimmed joint whose two cuts differ gets a different mesh
and a smaller wetted area (the strip's over-cover removed); wings that intersect themselves
become invalid shells; `geometry.properties` rows of invalid wings change `watertight`, the
total changes and gains `total_wetted_area_excluded`; the three-argument `richardson_errors`
label changes. Unchanged: volumes (to round-off), wings without trimmed joints, bodies, rotors.
The example aircraft: same vertex and triangle counts, vertices within 4.4e-16 m (26
coordinates differ by one ulp), wetted areas and volumes of all five components identical to
the printed 17 digits (its joints need no trim).

### 14.5 Wetted area before and after (A4, A3, A9)

True area: the documented surface (the verifier's r3 oracle) with its ruled strip replaced by
the exact exposed area. Before: `666356c`'s loft swapped into the current package; after: this
commit. Gated estimates.

| Case | Settings | Before: area (m²) | error / reported | ρ | After: area (m²) | error / reported | ρ |
|---|---|---|---|---|---|---|---|
| A4 (true 10.346373) | 40/4 | 10.407764 | +6.14e-2 / 1.49e-3 | 0.024 | 10.344800 | −1.573e-3 / 1.574e-3 | 1.000 |
| | 80/8 | 10.408881 | +6.25e-2 / 3.91e-4 | 0.006 | 10.345980 | −3.929e-4 / 3.930e-4 | 1.000 |
| | 160/16 | 10.409175 | +6.28e-2 / 9.44e-5 | 0.002 | 10.346275 | −9.815e-5 / 9.815e-5 | 1.000 |
| A3 (true 10.629944) | 40/4 | 10.643459 | +1.35e-2 / 1.90e-3 | 0.141 | 10.628010 | −1.934e-3 / 1.934e-3 | 1.000 |
| | 80/8 | 10.644885 | +1.49e-2 / 4.81e-4 | 0.032 | 10.629460 | −4.835e-4 / 4.835e-4 | 1.000 |
| | 160/16 | 10.645246 | +1.53e-2 / 1.20e-4 | 0.008 | 10.629823 | −1.208e-4 / 1.208e-4 | 1.000 |
| A9 (true 11.288483) | 40/4 | 11.290011 | +1.53e-3 / 2.84e-3 | 1.861 | 11.285629 | −2.854e-3 / 2.854e-3 | 1.000 |
| | 80/8 | 11.292144 | +3.66e-3 / 7.12e-4 | 0.195 | 11.287769 | −7.137e-4 / 7.137e-4 | 1.000 |
| | 160/16 | 11.292678 | +4.20e-3 / 1.78e-4 | 0.042 | 11.288304 | −1.784e-4 / 1.784e-4 | 1.000 |

ρ after, to four digits: 0.9999–1.0004 at 40/4, 64/8, 80/8, 120/12 and 160/16 (all accepted,
method `richardson`). Volumes before and after are identical to the printed nine digits.

### 14.6 Cost

Host: macOS arm64, 18 cores, load average 38–45 during the run (other agents), so absolute
times are inflated. Each figure is the minimum of 9 interleaved runs, timed with
`time.perf_counter`. "In-call" times are measured inside one `build_mesh` call; "without" builds
switch the part off.

| Case | Triangles | `build_mesh` | without the self-intersection check | check (in-call) | step face (in-call) | gated properties: base / extra |
|---|---|---|---|---|---|---|
| Example aircraft, 40/4, body 32/1 | 5 678 | 30.4 ms | 9.8 ms | 20.6 ms | 0 | 36.4 / 122.0 ms |
| Example aircraft, 80/8, body 64/2 | 18 070 | 82.7 ms | 18.5 ms | 63.7 ms | 0 | 103.1 / 391.8 ms |
| A4, 40/4 | 1 620 | 30.6 ms | 17.2 ms | 12.5 ms | 8.0 ms | 30.4 / 105.8 ms |
| A4, 160/16 | 21 828 | 342.1 ms | 122.0 ms | 215.8 ms | 74.0 ms | 357.0 / 1 553.5 ms |

The check grows roughly linearly (×3.1 for ×3.2 triangles on the example aircraft; the grid
keeps the candidate pairs proportional to the triangles). Earlier in the round, on the example
aircraft at 160/16 (about 60 000 triangles), the check took 292 ms. Before R4 (RC8, load 8–15,
median of 15) the example aircraft cost base 11 / 28 ms and extra 32 / 92 ms; the check is
most of the increase. Both cost paragraphs (`properties.py`, `docs/modules/geometry.md`) were
updated.

### 14.7 Remaining limitations

- The CAD export lofts the section rings, so its step face is still the ruled strip (same
  volume; the CAD area is not reported anywhere).
- The self-intersection check costs more than the mesh build at fine settings (14.6). It is
  not run on bodies or rotors (single smooth sections), nor between different components
  (e.g. a wing through the fuselage is normal and not an error).
- The verifier's high-camber seeds 300133/300359 were not reproduced (generator not in the
  repository); my own family is described in 14.2.
- A step face that fails its checks falls back to the strip with an unquantified area; never
  observed (14.3).

### 14.8 Gate

`bash scripts/check.sh` (full gate, including slow tests) on this commit's tree: **exit 0,
"All checks passed."** cargo fmt, clippy (-D warnings) and test ok; ruff clean; pytest **1165
passed, 8 xfailed** in 39 min 55 s (xfails: the three airfoil reference findings R-1/R-2, the
kept R4-G2 marker (14.1), the four RC1 E6 orientation tests, left as instructed); cargo deny
(advisories, bans, licences, sources ok); licence audit (156 packages: 150 pass, 2
accepted-with-conditions, 2 needs-review (acknowledged), 2 not installed); notices up to date;
pip-audit: no known vulnerabilities. Host load average 38–45 during the run.


## 15. Round-5 re-check (fifth independent verifier, 2026-12-10)

Verifier: an independent agent that is not the implementer and was not an earlier verifier.
Branch `verify/geometry-r5`, created from `feat/geometry` at `1d19e5a` (PR #27, round-4 fixes
R4-G1…G4, R4-L1, N3). Fresh `uv sync --all-extras --all-groups` in this worktree (no copied
`.venv` or `target/`). The implementation is **not modified**. New tests:
`tests/verify_geometry_r5_*.py`. All seeded generators are committed in
`tests/verify_geometry_r5_oracle.py` (seeds from `numpy.random.default_rng(seed)`; family
names and seed ranges in §15.2), so every case named here can be regenerated.

### 15.1 Expectations and tolerances (written and committed before any check was run)

Read from `1d19e5a` (`mesh.py`, `loft.py`, `step_face.py`, `properties.py`, `nodes.py`,
`cad.py`, `scripts/license_audit.py`, the §14 test diff); nothing run. A row's tolerance is
fixed here and not changed after the run.

R4-G1, whole-wing self-intersection check (`mesh.self_intersections`):

| ID | Check | Expectation / tolerance |
|---|---|---|
| S1 | Soundness against **my own exact oracle**: triangle pairs sharing no vertex; exact orientation predicates (`fractions.Fraction` of the binary64 coordinates, float filter with an exact fallback). A pair *crosses* iff the triangles are not coplanar, each has vertices strictly on both sides of the other's plane, and the two open intersection intervals on the planes' common line overlap (positive length). Adversarial triangle soups: random crossing / non-crossing pairs, near-touching (gap 1e-8…1e-3 m), grazing (vertex or edge exactly on the other triangle), coplanar overlaps, degenerate (zero-area, needle) triangles | Every pair the oracle says crosses with **depth** (smaller of the two straddle distances) **> 1e-7 m** (100× the check's ε = 1e-9 m) is counted; every pair the oracle says does not cross is not counted. Pairs with depth ≤ 1e-7 m (grazing) are reported, not judged. A missed crossing deeper than 1e-7 m on a wing = **major**; a false count on a non-crossing pair = minor (conservative) |
| S2 | Grid broad phase (`_grid_pairs`) against brute-force all pairs: huge boxes spanning many cells next to tiny ones, boxes ending exactly on cell boundaries, zero-extent boxes, the 1e-3 × size cell floor | Identical pair sets (exact). Also measured, not judged in advance: memory/time when one triangle spans the 1 000-cell floor in all three axes (expected from the code: `prod(span)` grid entries, up to 1e9). If reachable from a lofted wing: minor; if only from a direct call: nit |
| S3 | Whole wings, my seeded families (§15.2): high camber (NACA 6–9 % camber, 3–5 panels, kinks to ±175°), U-turns with a controlled gap (an outer panel folded back parallel to the inner one, gap from −5 mm to +5 mm), symmetric wings whose outboard panel crosses the mirror plane, and the V.CASES set. Judge: my exact oracle on the **same mesh triangles** | No wing whose mesh has a crossing deeper than 1e-7 m reports `closed`, a volume or an estimate (**major** if one does). No wing whose mesh has no crossing at all is tagged `self_intersecting` (minor if one is). Near-touching panels with gap ≥ 1 µm: not flagged |
| S4 | Level dependence: a U-turn whose true surfaces penetrate by less than the chordal sag of the base mesh, so the base mesh is embedded and the refined one is not (found by bisection on the gap) | Expectation from the code: the estimate is unquantified (`refined mesh: … intersects itself`), but the base row keeps `watertight = true`, a volume, and is **included** in `total_wetted_area` (exclusion reads only the base mesh's tags). Judged: pass if the estimate and the result-level method are unquantified with the reason; the volume / total inclusion is reported (minor if the base volume is reported with no warning while a finer level shows the surface intersects itself) |
| S5 | Invalid wings in the totals (R4-G3) | `self_intersecting` and `mitre_invalid` wings: `closed = false`, volume None, both nodes' `watertight` false, excluded from `total_wetted_area` and named in `total_wetted_area_excluded`, warning in both nodes, result-level method `unquantified: <name>: …` |
| S6 | Cost (maintainer's question; reported, not decided). Interleaved min-of-9 over 4 rounds, `build_mesh` with and without the check (monkeypatched to return 0, same process), example aircraft 40/4 and 80/8, A4 160/16; only ratios reported (host load) | The check's share of `build_mesh`. Expectation from §14.6: 60–75 % at 40/4 and 80/8, about 63 % on A4 160/16. Within ±15 percentage points of §14.6 = consistent |

R4-G2, exposed step face (`step_face.py`):

| ID | Check | Expectation / tolerance |
|---|---|---|
| F1 | Area against **my own exact polygon boolean**: \|D₁ △ D₂\| by vertical slab decomposition of the two ring polygons projected into the joint plane (all vertex abscissae and exact edge crossings as slab boundaries, trapezoids in `Fraction`), independent of the arrangement code and of shapely. Every trimmed joint of V.CASES and of my families at 40/4 and 80/8; compared with the mesh's step triangles (triangles in the joint plane) and `StepFace.area` | \|mesh − exact\| ≤ **1e-8 m²** per joint (merge tolerance 4 nm × perimeter ≤ 5 m / 2). Over: minor; over 1e-5 m² or > the reported area error: major |
| F2 | Watertightness after edge splitting: every edge of the wing used exactly twice, in opposite directions; no vertex within 1e-9 m of the interior of an edge it is not an end of (no T-junction), checked near every joint plane | Exact (no exception). Any failure on a wing reported closed: major |
| F3 | Orientation: for each step triangle, the generalised winding number of the closed wing mesh at centroid ± δ·n̂ (δ = 1e-6 m) | +n̂ side outside (\|w\| < 0.5), −n̂ side inside (\|w − 1\| < 0.5) for every step triangle. Any failure: major |
| F4 | Volume unchanged: the same wings lofted with `f62389f`'s `loft.py` (the strip; loaded as a separate module) | \|ΔV\| / V ≤ **1e-9** (the brief's "9 digits") on every wing with no fallback |
| F5 | ρ claims (§14.5) on A3, A4, A9 at 40/4, 80/8, 160/16. True area: the r3 oracle's documented surface with its ruled strip replaced by **my** exact exposed area of the oracle curves (slab boolean at n = 4 000, 8 000, 16 000 points per curve, Richardson in n; converged to ≤ 1e-9 m²) | Every accepted estimate ρ ∈ [0.95, 1.05] (the brief's band). The §14.5 four-digit values (0.9999–1.0004) reproduced to ±0.002. My exact exposed areas agree with `EXPOSED` (0.280830549, 0.101101200, 0.041737064) to 1e-8 m² |
| F6 | `mitre_step_fallback`: (a) `step_face` forced to fail (monkeypatch); (b) direct `step_face` calls on crafted ring pairs (nested without a common point, opposite directions, a point on an edge within the merge tolerance, collinear overlapping edges) | (a) strip kept, tag, warning, area and volume error unquantified in `richardson_errors` and both node rows, total error None, result-level method unquantified; volume the strip's. (b) Either a consistent face (F1 tolerance) or `StepFaceError`; never a wrong area without an error. A silent wrong area: major |

Kept R4-G2 xfail and CAD export:

| ID | Check | Expectation / tolerance |
|---|---|---|
| K1 | What the kept test measures | Decision rule: the R4-G2 defect is about the **reported wetted area**, which is the mesh's triangles. If F1/F5 pass, the test should measure the mesh's step triangles; I rewrite it so (disclosed), and the strict xfail is removed only if it then passes as written |
| K2 | CAD export of A3, A4, A9 at 40/4 and 160/16 (OCP B-rep, `BRepGProp` surface properties per face, in a fresh `python -I` subprocess; faces in the joint plane = step faces) | Expectation from reading `cad.py`: `ThruSections(ruled)` through the section rings, so the CAD step face is the **ruled strip** (A4 ≈ 0.343 m², mesh 0.281 m²). The brief's rule: CAD and mesh step faces differing by more than the reported area error = **defect** (severity: minor if the CAD area is documented as not reported anywhere and the solid is valid; major if the B-rep is invalid (`BRepCheck_Analyzer`) or its volume differs from the mesh's by more than the volume error). Also: whether `build_solids` / `write_step` export `self_intersecting` and `mitre_invalid` wings without any warning (expected from the code: yes; minor) |

R4-G3 / R4-G4:

| ID | Check | Expectation / tolerance |
|---|---|---|
| G3 | Two-wing model (my U-turn + A3), a model with a `mitre_invalid` wing, a model with a fallback wing (F6a), the example aircraft | Rows and totals as S5; `watertight` equal in both nodes for every component; the result-level method `richardson` iff every lofted row is |
| G3b | The weakest-component rule | Expected: total error None as soon as any lofted row is unquantified, **including an excluded invalid wing** whose area is not in the total. Reported as a design note (nit), not a defect, if documented |
| G4 | Three-argument `richardson_errors` | Lifting surfaces and blades `two_level_unchecked`; bodies `richardson` (no asymptotic check applies to them in either call). Numbers identical to the four-argument call when the gate accepts |

R4-L1, licence walk (synthetic site-packages in a temporary directory and APFS clones of the installed cadquery-ocp; never the real venv):

| ID | Check | Expectation / tolerance |
|---|---|---|
| L1 | Symlinked directories: inside the package, chained, cycle (`a → .`), pointing outside site-packages, the top-level package directory itself a symlink | Each unlisted file behind a link reported; every symlinked directory reported; a cycle ends. Expectation from the code: a **top-level** symlinked directory is walked but not reported as a symlink (nit if its files are still verified) |
| L2 | Bytecode under `__pycache__`: listed + verified source compiled now (accepted); other cache tag, other optimisation level, modified constant, source not listed, source tampered, non-bytecode file, crafted header (hash-based unchecked flag) | Accepted only when the code object equals the fresh compile; everything else reported |
| L3 | Sneak attempts: an **unreadable directory** (mode 0300: listable no, traversable yes) holding an unlisted library; a FIFO; a broken symlink; an unlisted file under a directory reached twice | Expectation from the code: `os.walk` ignores errors, so the 0300 directory is **silently skipped** and a file in it (loadable by path) is not reported → minor (licence evidence), same class as R4-L1. Others reported |
| L4 | Installed twice | Two `.dist-info` of one name (any spelling) → needs-review with the message; a second copy without `.dist-info` (a bare package directory earlier on `sys.path`) is out of scope (documented or not: reported) |
| L5 | Real environment | Audit result unchanged: 150 pass, 2 accepted-with-conditions, 2 needs-review (acknowledged), 2 not installed |

Disclosed test changes (§14.1) and N3:

| ID | Check | Expectation / tolerance |
|---|---|---|
| T1 | r3 `test_g7` → `two_level_unchecked` | Justified iff its helper makes the three-argument call (it does: `_estimate`) and the assertion stays an exact equality |
| T2 | E14 "4" → "5" | Justified iff both nodes' outputs changed between `f62389f` and `1d19e5a` (mesh hash of A4; properties fields) and nothing else in the test changed |
| T3 | The three oracle tests re-pointed to the exposed step face | Justified iff the replacement is algebraically the step-face swap only (`A_spec − step_area + exposed`), band/settings/cases unchanged, and with my exact exposed area the same tests pass |
| T4 | g5_g6 raster 3000² → 6000² | Recompute A9's observed area orders with **my exact** exposed area: expected 2.041 and 2.177 (§14.1). Justified iff the exact-reference orders are inside [1.8, 2.2] (then the 3000² failure was reference error, not mesh behaviour); if the exact orders fail, the change hides a defect |
| N3 | A12 160/16 slow test | Passes; fails with `91f0a4a`'s loft swapped in (ρ_V ≈ 0.855, ρ_A ≈ 1.38 per §14.2), so it guards the trim-following stations |
| X1 | The 4 RC1 E6 xfails | Still strict xfail, unchanged |
| G | Gate | `bash scripts/check.sh` (full, slow tests) exit 0; every xfail strict and justified |

### 15.2 Method

- **Environment.** Fresh `uv sync --all-extras --all-groups` in this worktree; the
  implementation at `1d19e5a` is unchanged (`git diff 1d19e5a -- python scripts licenses`
  is empty). Every CPU-heavy run went through the host's shared CPU-job limit.
- **Exact crossing oracle** (`verify_geometry_r5_oracle.crossing_pairs`): brute-force box
  overlap, then exact orientation signs (float determinant with a 16 ε × permanent error
  bound, `Fraction` for every sign inside it) and exact interval overlap on the planes'
  common line. It shares no code with `mesh.self_intersections` and uses a different
  criterion (open-interval overlap, not edge-through-interior).
- **Exact polygon boolean** (`sym_diff_area`): vertical slab decomposition in `Fraction`
  (vertex abscissae and exact edge crossings as boundaries; even–odd parity per polygon).
  Checked against shapely (`uv run --with shapely`, throw-away) on 200 random star-polygon
  pairs: max difference 8.9e-16 m². Exact exposed areas of the r3 oracle curves:
  `oracle_exposed_area` (n = 4 000 / 8 000 / 16 000 points per curve, extrapolated in n⁻²).
- **Seeded families** (generators committed in `verify_geometry_r5_oracle.py`,
  `numpy.random.default_rng(seed)`):
  - `camber_wing`, seeds 700000–700399: NACA 6–9 % camber, 3–5 sections, cumulative kinks
    to ±175°, twist steps ±30°, taper 0.3–1.5;
  - `symmetric_cross_wing`, seeds 710000–710199: symmetric, root LE at y = 0.05 m, inboard
    dihedral 0–40°, outboard panel turned by 100–175° (114 seeds are rejected by model
    validation because a section LE has y < 0);
  - `uturn_tilt_wing(θ)`, θ = 10.00°…12.00° in 0.01° steps (the "seed" is 100 θ): panel 3
    of a U-turn tilted up toward panel 1 until it passes through it.
  Runner scripts (observation only, not tests): `validation/scripts/verify_geometry_r5_*.py`
  (`search`, `stepface`, `cad`, `exposed`, `misc`, `timing`).
- **Old lofts for comparison:** `f62389f`'s and `91f0a4a`'s `loft.py`, loaded by the scripts
  from `git show` as separate modules (F4 volumes; N3).
- **CAD:** `cad.build_solids` in a fresh `python -I` process; face areas and volume with
  `BRepGProp` **adaptive** integration (eps 1e-9). My first CAD run used the default
  fixed-order rule and showed CAD volumes 14 % low on A3/A4/A9; that was the known
  under-integration documented in `tests/test_geometry_cad.py`, not a defect, and is not
  reported.
- **Changes to my own method after the first run (disclosed):**
  - F3 offset: the pre-registered δ = 1e-6 m is larger than the inradius of some step
    triangles (slivers down to 1.4e-8 m), so the probe point left the triangle (7 "bad" of
    780 on V.CASES). δ is now min(1e-6 m, 0.01 × inradius); 0 bad.
  - T-junction oracle: one hit (symcross 710185 at 80/8) was a vertex of a sliver triangle
    (height 6.7e-10 m, area 5.2e-13 m²) that uses that very edge, not a T-junction; such
    pairs are now excluded.
  - The first U-turn family (a third panel running back parallel under the first at a set
    gap) gave only `mitre_invalid` wings for negative gaps (the connecting panel was shorter
    than its trims), so it tested nothing; I replaced it with the tilted U-turn.
- **Changes to earlier tests (disclosed):** `verify_geometry_r4_numerics.py::
  test_r4_g2_step_face_area_is_the_exposed_area_within_the_reported_error` (§15.3 K1):
  it now measures the mesh's step triangles against my exact exposed area, two-sided, and
  its strict xfail is removed. No other earlier test was changed.
- **Host:** macOS arm64, 18 cores; load average 10–13 during most runs (other agents' jobs).

### 15.3 Results against §15.1

| ID | Result | Verdict |
|---|---|---|
| S1 | 3 seeds × 400 adversarial pairs: random, a tilted triangle whose lowest vertex is ±1e-8…±1e-3 m from a face, exact vertex/edge contact, coplanar overlap, needles of width 1e-7…1e-3 m, degenerate triangles. Every exact crossing deeper than 1e-7 m is counted; no non-crossing pair is counted. Contacts (vertex or edge exactly on the face), coplanar overlaps and degenerate triangles: not counted, as the oracle says. A crossing 1.4e-9 m deep is still counted (ε = 1e-9 m) | **pass** |
| S2 | `_grid_pairs` against brute force (2 seeds, 506 boxes: tiny, six spanning 80 % of the domain, ends exactly on cell boundaries, points): **identical pair sets**. Grid entries on real meshes: ≤ 5.6 per triangle on average, max 1 416 for one triangle (A4 at 320/32: 84 612 triangles, 434 838 entries); example aircraft at 160/16: max 90. The 1e-3 × size cell floor bounds one triangle at 10⁹ entries only for a synthetic soup (one model-sized triangle among µm-sized ones), not reached by any lofted wing I built | **pass**; nit (synthetic worst case) |
| S3 | **Non-symmetric wings:** tilted U-turn, 201 θ × 2 levels: the mesh first intersects itself between θ = 11.56° and 11.57°; 44 intersecting per level, **all 44 flagged**, count = the oracle's deep pairs every time, no false flag. High camber, 400 wings: 193 `mitre_invalid` per level (not this check's business), 207 judged per level: 8 intersect, **8 flagged**, 0 false positives (the count equals the oracle's crossing pairs; one wing has 1 shallow pair, also counted). **Symmetric wings:** 76 judged per level, **12 intersect across the mirror plane y = 0 and none is flagged** (18–166 crossing pairs each, depth up to 0.05 m). Every one of these pairs is a triangle and its own mirror image: they meet only on y = 0, where each edge crossing lies on the other triangle's boundary edge, so the strict-interior edge test cannot fire. Run on the pair alone, the check also returns 0. Minimal reproducer: one panel, root LE at y = 0.02 m, dihedral 30°, NACA 0012 (the tilted root section reaches y < 0): 74 crossing pairs at 40/4, 142 at 80/8, check 0; the wing reports `closed`, a volume and a gated estimate. Overlap counted twice (winding number ≥ 2, Monte Carlo): reproducer ≈ 1.0e-4 m³ (0.2 × the reported volume error); symcross 710012 ≈ 1.0e-3 m³ (**3.9 ×** the reported volume error). Not found in earlier rounds; the "camber 900997, outboard panel through the mirrored half" case of §14.2 is detected because there the crossings are between *different* triangles | non-symmetric **pass**; symmetric **fail → R5-G1 (major by the §15.1 rule)** |
| S4 | Bisection on θ: first intersection at θ = 11.574014° (20/2), 11.566656° (40/4 and 80/8), 11.565812° (160/16). At θ = 11.566234° and 80/8, the base mesh is embedded (oracle: 0 pairs) and the refined one is not: the row is `unquantified: refined mesh: the surface intersects itself …`, and the result-level method is `unquantified: w: refined mesh …` (**pass**). But the base volume (0.49314 m³), `watertight = true` and the area in `total_wetted_area` are still reported, and **neither node warns**. At 40/4 the same θ gives an accepted estimate: base, refined and coarse meshes are all embedded, and the 160/16 mesh is not. That is a resolution limit (penetration ≈ 2e-5 m, below the chordal sag), not a defect | estimate **pass**; reporting **minor → R5-G2** |
| S5 | One model with a valid wing (A3), a self-intersecting wing (U-turn) and a `mitre_invalid` wing, through the graph: both invalid wings `watertight = false` in both nodes, volume and errors None, excluded and named in `total_wetted_area_excluded`; total = the valid wing's area exactly; the result-level method is `unquantified: <first invalid>: …` | **pass** |
| S6 | §15.4 | reported |
| F1 | 610 joint comparisons (V.CASES 38, camber 268, symcross 304; 40/4 and 80/8): mesh step triangles against my exact boolean of the same two rings, **max \|difference\| 1.1e-15 m²**. Crafted ring pairs (nested without contact, disjoint, a point on an edge, collinear overlapping edges, identical, crossing): either exact (≤ 1e-12 m²) or `StepFaceError` | **pass** |
| F2 | Every edge of every wing used exactly twice in opposite directions (0 boundary, 0 inconsistent, 0 non-manifold) on all 187 non-invalid wings × 2 levels; 0 T-junctions near any joint plane. Step faces do contain slivers (min inradius 1.4e-8 m; one triangle 6.7e-10 m high), harmless for area and volume | **pass** |
| F3 | Winding number at 9 900 step-triangle probes (both sides): outside along +n̂, inside along −n̂, **0 failures** | **pass** |
| F4 | Same wings lofted with `f62389f`'s loft (the strip): \|ΔV\|/V ≤ **3.6e-14**. Wetted area change = minus the strip's over-cover (A4 −0.06296, A3 −0.01545, A5 −0.2949, A9 −0.00438 m²) | **pass** |
| F5 | My exact exposed areas of the oracle curves (n → ∞ extrapolation from 4 000 / 8 000 / 16 000 points): A4 **0.2808305487**, A3 **0.1011012004**, A9 **0.0417370639** m²; the implementer's `EXPOSED` (0.280830549, 0.101101200, 0.041737064) agree to ≤ 4e-10 m². The raster at 3000² is 5.1e-6 / 2.0e-6 / 4.8e-6 m² low, at 6000² 1.7e-6 / 7.9e-7 / 2.1e-7 m² low. Gated estimates against the documented surface with my exact exposed step: ρ_A A4 1.0004 / 1.0003 / 1.00001, A3 1.00001 / 1.0001 / 1.000003, A9 0.9999 / 0.99997 / 1.000003 at 40/4 / 80/8 / 160/16; ρ_V 0.9980–0.9998; all `richardson` (accepted) | **pass** (§14.5 reproduced to ±0.0003) |
| F6 | (a) `step_face` forced to fail on A4: tag `mitre_step_fallback = [1]`, warning, shell closed, volume equal to the step-face volume to 1e-9, `richardson_errors` and both node rows unquantified (`step face at section(s) [1] meshed as the ruled strip …`), total error None, result-level method `unquantified: w: step face …`. (b) crafted rings: as F1. Not reached by any natural wing in my families (0 fallbacks in 610 joints) | **pass** |
| K1 | The kept xfail measured the ruled strip rebuilt from `sections[0].rings`. R4-G2 is about the reported wetted area, which is the mesh's triangles, so the test now measures the mesh's step triangles against my exact exposed area (n = 8 000), two-sided: A4 at 160/16, step 0.2808168 m², exact 0.2808305 m², \|step − exposed\| = 1.37e-5 m² ≤ 9.8e-5 m² (the reported error). The strict xfail marker is removed; the ring/CAD part becomes R5-G3 | **pass** (test changed, disclosed) |
| K2 | CAD (`build_solids`, adaptive `BRepGProp`, `BRepCheck` valid on all): step faces A4 **0.3447 m²** against the mesh's 0.2806 / 0.2808 m² at 40/4 / 160/16 (exact 0.28083), i.e. +0.064 m² = **41 ×** / **650 ×** the reported area error; A3 0.1166 vs 0.1010 (+0.0156, 8 × / 128 ×); A9 0.0461 vs 0.0417 (+0.0044, 1.5 × / 24 ×). Whole-solid area exceeds the mesh by the same amount (A4 10.4099 vs 10.3463 m² at 160/16). Volumes agree within the volume error (A4 160/16: 0.582793 vs 0.582667 m³, error 1.1e-4; the B-spline sections are slightly fuller than the facets). Also: the U-turn (`self_intersecting`) and the R5-G1 reproducer are exported as `BRepCheck`-valid solids with no warning | **fail → R5-G3 (minor)**, **R5-G4 (minor)** |
| G3 | S5; `watertight` equal in both nodes for every component in every model I ran | **pass** |
| G3b | A total that *excludes* an invalid wing still gets total error None, because that wing's row is unquantified (S5). Documented ("None if any lofted component is unquantified"), conservative | nit (design note) |
| G4 | Example aircraft, three- vs four-argument call: identical numbers wherever the gate accepts; `lifting_surface` rows `two_level_unchecked`, bodies `richardson` | **pass** |
| L1 | Chained symlinked directories, a cycle inside the package and one outside it, a link to outside site-packages: the walk ends, every link is named, the unlisted library behind them is reported. The package directory itself replaced by a symlink to a copy with one extra library: the library is reported; the link itself is not named | **pass**; nit (top-level link not named) |
| L2 | Bytecode of the listed source at opt 0/1/2 in all three invalidation modes (incl. unchecked-hash): accepted. Reported: changed constant (same length), changed docstring only, extra statement, opt-2 code under the opt-0 name, other cache tag, `opt-3`, legacy `mod.pyc`, unlisted stem, non-bytecode file, bytecode of a tampered source, sourceless `evil.pyc` beside the sources | **pass** |
| L3 | FIFO and dangling symlink: reported. **A directory with mode 0300** (traversable, not listable) holding an unlisted library: the library is readable by path, and **nothing is reported**: `os.walk` drops directories it cannot list (`onerror` unset). The old `rglob` walk did the same (checked), so pre-existing | **fail → R5-L1 (minor)** |
| L4 | A second `.dist-info` under `Some.Pkg`, `SOME_PKG`, `some-pkg`: one package row, needs-review, "2 installed copies". A bare second package directory without `.dist-info` earlier on `sys.path` is not seen (out of scope, like the documented `.pth` case) | **pass** |
| L5 | Gate's licence audit on the real environment: 156 packages, 150 pass, 2 accepted-with-conditions (cadquery-ocp, vtk; installed files verified), 2 needs-review (acknowledged: casadi, matplotlib), 2 not installed: unchanged | **pass** |
| T1 | r3 `test_g7`: its helper `_estimate` makes the three-argument call; the assertion stays an exact equality on the new label. A contradiction between two verifier tests after R4-G4, resolved the only consistent way | **justified** |
| T2 | E14 "4" → "5": outputs of both nodes changed (A4 wetted area −0.06296 m², mesh hash, new field `total_wetted_area_excluded`); nothing else in the test changed | **justified** |
| T3 | `exposed_area_reference` and the R2 test replace exactly the ruled step (`step_area`, which both `A_spec` and `A_mesh` contain) by the exposed area; band, settings and cases unchanged. With my exact exposed areas, A3/A4/A9 pass (F5) | **justified** |
| T4 | A9 observed area orders (40/4 → 80/8 → 160/16) against `A_mesh` with the step swapped: **exact reference 2.0407, 2.1774** (the implementer's 2.041, 2.177 reproduced); 3000² raster 2.0484, **2.2135** (fails the 2.2 limit); 6000² raster 2.0411, 2.1789. A4: 2.004 / 2.009 exact (area-exempt anyway), A3: 2.000 / 2.001. The 3000² failure came from the reference (an error of 4.8e-6 m², 3 % of A9's error at 160/16), not from the mesh: with the exact reference the band [1.8, 2.2] holds. The change from 3000² to 6000² is justified; the margin is thin (0.023 below 2.2), so a future refinement of the reference should use the exact boolean rather than a finer raster | **justified** |
| N3 | `test_trimmed_extension_converges_to_the_documented_surface`: current ρ_V 1.0004, ρ_A 0.9998; with `91f0a4a`'s loft ρ_V **0.8546**, ρ_A **1.3839**, so the test fails on the old loft and guards the trim-following stations | **pass** |
| X1 | `tests/verify_geometry_recheck_numerics.py`: the 4 RC1 E6 strict xfails unchanged since `f62389f` (only E14 changed in that file) | **pass** |
| G | §15.7 | §15.7 |

### 15.4 Cost of the whole-wing check (S6; reported, not decided)

Interleaved, 4 rounds, each figure the minimum of 9 (`build_mesh`) or 5 (gated
`geometry.properties` work: base + refined + coarse meshes) runs. "Without" monkeypatches the
check to return 0 in the same process. Host load 10–13. Only ratios are given.

| Case | Check's share of `build_mesh` | `build_mesh` with / without | Check's share of the gated work |
|---|---|---|---|
| Example aircraft, 40/4, body 32/1 | 69–73 % (§14.6: 68 %) | 3.3–3.7 × | 72–76 % |
| Example aircraft, 80/8, body 64/2 | 79–81 % (§14.6: 77 %) | 4.8–5.3 × | 82–83 % |
| A4, 160/16 | 63–68 % (§14.6: 63 %) | 2.7–3.1 × | 69–70 % |

§14.6 is reproduced. The check is linear in the number of triangles (S2: ≤ 5.6 grid entries per
triangle), so it costs a constant factor, not a change of complexity, but that factor is
3–5 × on `build_mesh`. For a single evaluation it is tens of milliseconds. In an optimisation
or sweep loop it is the dominant cost of geometry, and the graph pays it more often than
needed: `geometry.properties` rebuilds and re-checks the base mesh that `geometry.mesh`
already checked, then checks two more levels. Options, for the maintainer:

1. **Exact prefilter (no loss of soundness):** when the wing has no non-adjacent panel pair
   whose ε-inflated boxes overlap, and its starboard half stays in y ≥ 0 (see R5-G1), skip
   the triangle test. That covers every wing of the example aircraft and most real planforms.
2. **Cache** the verdict by the wing's geometry hash and settings (removes the duplicate
   base-level check per graph evaluation).
3. An **opt-out setting** is the weakest option: shell validity is a precondition of every
   estimate (properties.py), so skipping the check must then make the estimate
   unquantified, not silently trusted.

My view: (1) together with the R5-G1 fix gives soundness and removes most of the cost, and
(2) is cheap to add. Making the check optional is not needed.

### 15.5 Defects

| ID | Severity | Introduced | Finding | Test (strict xfail) |
|---|---|---|---|---|
| R5-G1 | **major** (§15.1 S3 rule: an invalid shell reports a volume and an estimate) | pre-existing (no round detected it); R4-G1's check does not cover it | A symmetric wing whose halves overlap **across the mirror plane** passes the whole-wing check. Each crossing pair is a triangle and its mirror image; they meet only on y = 0, edge on edge, so the strict-interior edge test never fires. Minimal input: one panel, root LE at y = 0.02 m, dihedral 30°, NACA 0012. 12 of 76 judged wings of my symmetric family; overlap counted twice up to 3.9 × the reported volume error. Fix (cheap): for a symmetric wing, any vertex of the starboard half other than a root on the plane with y < −ε means the halves overlap (the port half is its mirror), so flag `self_intersecting`. | `verify_geometry_r5_numerics.py::test_r5_g1_halves_overlapping_across_the_mirror_plane_get_no_estimate` |
| R5-G2 | minor (reporting) | `1d19e5a` (R4-G3 reads only the base mesh's tags) | When only a finer level self-intersects, the estimate is correctly unquantified with the reason, but the base volume, `watertight = true` and the area in the total are still reported, with no warning from either node | `…::test_r5_g2_self_intersection_on_another_level_is_warned` |
| R5-G3 | minor | pre-existing since the RC3 step face; R4-G2 fixed only the mesh | The CAD export lofts the section rings (`ThruSections`, ruled), so at a trimmed joint the STEP solid keeps the over-covering ruled strip: A4 +0.064 m² (41 × / 650 × the reported area error at 40/4 / 160/16). The volume agrees and the solid is valid. The CAD area is not reported anywhere (§14.7 says so), hence minor. Fix: build the step face from `step_face` output (a planar face with the D₁ △ D₂ wires) and sew; or document that STEP areas at kinks are not the wetted area | `…::test_r5_g3_cad_step_face_is_the_mesh_step_face_within_the_reported_error` |
| R5-G4 | minor | pre-existing (`cad.py` never read mesh validity) | `build_solids` / `write_step` export `self_intersecting` and `mitre_invalid` wings (and R5-G1 wings) as solids `BRepCheck` calls valid, with no warning or error | `…::test_r5_g4_cad_export_of_an_invalid_wing_is_refused_or_warned` |
| R5-L1 | minor (licence evidence) | pre-existing (the `rglob` walk had it) | `check_installed_record` walks with `os.walk` and no `onerror`, so a directory it cannot list (mode 0300: traversable, not listable) is skipped silently; an unlisted library inside it is readable by path and not reported. Fix: `onerror` that records the directory as a problem | `verify_geometry_r5_licence.py::test_r5_l1_unlistable_directory_inside_the_package_is_reported` |
| nit | — | `1d19e5a` | Licence walk: a top-level package directory that is itself a symlink is walked and its files verified, but the link is not named | — (observed in `test_l1_top_level_directory_replaced_by_a_symlink_…`) |
| nit | — | `1d19e5a` | `_grid_pairs`: the 1e-3 × size cell floor allows up to 10⁹ grid entries for one triangle in a synthetic soup (not reached by lofted wings: max 1 416) | — |
| nit | — | `1d19e5a` | A total that excludes an invalid wing still has total error None because of that wing (documented, conservative) | — |
| nit | — | `1d19e5a` | Step faces contain slivers (inradius down to 1.4e-8 m, one 6.7e-10 m high); harmless for area and volume, worth knowing for any downstream solver that reads the triangles | — |

### 15.6 Status per component (verifier's view)

| Component | Status |
|---|---|
| Whole-wing self-intersection (R4-G1), non-symmetric wings | **sound** against an exact oracle on 3 families (0 misses, 0 false flags, counts exact) |
| Whole-wing self-intersection, symmetric wings | **open: R5-G1** (mirror-plane overlap not detected) |
| Exposed step face (R4-G2), mesh | **numerically verified**: exact boolean to 1e-15 m² on 610 joints, watertight, oriented, volume unchanged to 4e-14, ρ_A 0.9999–1.0004 on A3/A4/A9 |
| CAD export | volumes consistent; **step faces are the strip (R5-G3)**; invalid wings exported silently (R5-G4) |
| Reporting (R4-G3, R4-G4) | correct on the base level; level-dependent invalidity not warned (R5-G2) |
| Licence walk (R4-L1) | **fixed** for symlinks and bytecode; unlistable directories (R5-L1, pre-existing) |
| Disclosed test changes (§14.1) | all four **justified**; K1 test re-pointed to the mesh (by me, disclosed) |
| N3 | **guards** the trim-following stations (fails on `91f0a4a`) |

Recommended status for the geometry module: **numerically verified** for non-symmetric
wings and for the step face. Symmetric wings stay **implemented** for the validity claim
until R5-G1 is fixed.

### 15.7 Merge recommendation

- **R5-G1** is the only major. It is pre-existing, the fix is a few lines (a half-space test
  for symmetric wings), and it belongs to the same validity guarantee that R4-G1 set out to
  give. Recommendation: fix it before #27 merges, or merge with R5-G1 documented as a known
  limitation ("halves overlapping across the mirror plane are not detected") and its strict
  xfail kept. Everything else in round 4 is verified.
- R5-G2, R5-G3, R5-G4 and R5-L1 are minor and can follow in a later change; R5-G3 and R5-G4
  are CAD-only (no reported number depends on them).
- Unchanged from §13.6: the 4 RC1 E6 xfails are removed when #20 merges (they test an
  inline replica), together with #20's kink-line expectation.

### 15.8 Gate

`bash scripts/check.sh` (full, including slow tests), run under the host's shared CPU-job limit on
commit `7ba20cd` (this subsection is the only later change) and waited to completion: **exit 0, "All
checks passed."**

- **pytest:** 1 258 passed, 12 xfailed, 0 failed (32 min 18 s). The xfails are: the three
  airfoil reference findings R-1, R-2 ×2; the four RC1 E6 tests, unchanged; and the five
  round-5 strict xfails R5-G1, R5-G2, R5-G3, R5-G4, R5-L1. Each round-5 xfail was run with
  `--runxfail` and fails on its intended assertion. The kept R4-G2 xfail of §14 is gone: its
  test, now measuring the mesh's step triangles, passes (K1).
- **Also passing:** cargo fmt, clippy, cargo test, ruff, cargo deny (advisories, bans,
  licences, sources ok), the Python licence audit (L5), the notices check, and pip-audit (no
  known vulnerabilities).

## 16. Implementer resolution of §15 (2026-12-10)

Base: `7df7b82` (the round-5 verifier's branch `verify/geometry-r5`, merged into
`feat/geometry` as a fast-forward). Decision text for this round is here and in the PR #27
description (the local-only project files are not edited on the branch).

### 16.1 Changes to tests (disclosed)

- **Strict xfail markers removed, tests unchanged** (each replaced by a
  `# R5-… fixed (implementer, §16)` comment): `test_r5_g1_…`, `test_r5_g2_…`, `test_r5_g3_…`,
  `test_r5_g4_…` (`verify_geometry_r5_numerics.py`), `test_r5_l1_…`
  (`verify_geometry_r5_licence.py`).
- `verify_geometry_r5_licence.py::test_l1_top_level_directory_replaced_by_a_symlink_…`: its
  last assertion pinned the observed nit ("the link itself is not named"). The maintainer
  asked for that nit to be fixed, so the assertion is inverted (the link must now be named);
  the test's other assertion is unchanged. This makes the test stricter.
- `verify_geometry_recheck_numerics.py::test_e14_node_versions_bumped`: "5" → "6", with a
  comment (16.4).
- New: `tests/test_geometry_round5.py` (36 tests, 1 slow).

### 16.2 Resolution per finding

| ID | Fix | Evidence | Test |
|---|---|---|---|
| R5-G1 (major) | For a symmetric wing, after the triangle test: if any vertex of the starboard half (its rings and step-face points) has `y < −ε`, the wing is tagged `self_intersecting` (count + those vertices) and `mirror_plane_overlap` (depth, m), warned ("the two halves overlap across the mirror plane y = 0"), and built open (no volume, no error, out of the total). **Soundness:** the port half is the exact binary64 mirror (y → −y) of the starboard half S. If S ⊂ {y ≥ 0}, then S ∩ mirror(S) ⊂ {y = 0}: contact, never a crossing. If a point of S has y < 0, the starboard solid contains points on both sides of y = 0, so its interior meets the plane in an open set that lies in both solids: the halves overlap with positive volume. **Vertices suffice:** y is linear on every triangle, so its minimum over a triangle (edges and interior included) is attained at a vertex; there is no edge or face of the piecewise-linear mesh that dips below its vertices. The surfaces of the loft between vertices are exactly these triangles (the B-rep is a different object, 16.2 R5-G3). **ε:** `loft.mirror_tolerance(scale) = 64 u · scale` (u = 2⁻⁵³, scale ≥ 1 m the largest ring coordinate): a vertex `y = le_y + c (X ĉ_y + Y û_y)` takes at most 10 rounded operations on magnitudes of at most 3 × scale (`sin`/`cos` within one ulp), so its round-off is ≤ 30 u · scale; factor 2 for the first-order bound. A computed `y < −ε` therefore means the exact vertex is below the plane; within ±ε it is contact. The root ring of a wing rooted on y = 0 is set to y = 0 exactly (unchanged), so it never triggers | Verifier's reproducer (root LE y = 0.02 m, 30°, 0012): flagged, depth 0.0100 m (= 0.06 × sin 30° − 0.02). Verifier's symmetric family (seeds 710000–710199, 40/4): **76 judged, 12 overlapping, 12 flagged, 0 false flags**, each against the verifier's exact oracle. Lowest vertex placed at −2ε: flagged; −ε/2, 0, +ε/2, +2ε: not flagged (placement exact to 5 % of ε). All symmetric r3 cases and the example aircraft: not flagged | the verifier's R5-G1 test (marker removed); `test_mirror_plane_overlap_at_plus_minus_epsilon` (5), `test_minimal_reproducer_…`, `test_vertex_minimum_is_the_surface_minimum`, `test_symmetric_validation_cases_are_not_flagged`, `test_example_aircraft_has_no_mirror_overlap`, `test_verifier_symmetric_family_flagged_iff_the_exact_oracle_finds_a_crossing` (slow) |
| R5-G2 (minor) | Semantics kept from R4-G3 and stated: exclusion from the total, `watertight = false` and a missing volume follow the **base** mesh, which is what both nodes report (the mesh node cannot see the other levels, and its `watertight` must equal the properties node's). When the refined or coarse mesh is an invalid shell and the base mesh is not, the row's error is unquantified with the reason (as before), the total's error is None, the result-level method is unquantified, and `geometry.properties` now **warns**: "the refined mesh is an invalid shell (… the surface intersects itself …), the base mesh is not; the true surface may not be a valid shell (resolution limit …). The base mesh's area and volume are reported, without a numerical error" (coarse level: "the error estimate cannot be checked on that level") | Tilted U-turn at θ = 11.566234° and 80/8: base embedded (oracle 0 pairs), refined not; both nodes `watertight = true`, total includes the wing, errors None, warning present | the verifier's R5-G2 test (marker removed); `test_finer_level_invalidity_is_warned_and_the_estimate_unquantified` |
| R5-G3 (minor) | **Fixed in the B-rep, not only reported.** `SectionSet.steps` records the ring pairs (C₁, C₂) whose step face the mesh builds as D₁ △ D₂. For such a shell `cad._stepped_solid` lofts each run of rings between joints as an open ruled shell, caps the two end rings, cuts the planar faces bounded by C₁ and C₂ against each other in the joint plane (D₁ minus D₂, D₂ minus D₁), and sews everything (tolerance 1e-6 m) into one closed shell; it must be one shell, without free edges, valid by `BRepCheck_Analyzer`, else `CadStepFaceWarning` and the old ruled strip. (A first version fused the panel solids with `BRepAlgoAPI_Fuse`: same faces, 0.9–21 s per joint; the sewn version takes 30–40 ms per wing) | CAD step faces (adaptive `BRepGProp`): A4 **0.2808308**, A3 0.1011013, A9 0.0417370 m², against the exact exposed areas 0.2808305, 0.1011012, 0.0417371 m² (strip before: 0.3447, 0.1166, 0.0461). Volume equal to the strip solid's to 1e-10 relative (the step face adds no volume); whole-surface area drops by the strip's over-cover; all solids valid | the verifier's R5-G3 test (marker removed); `test_cad_step_face_is_the_exposed_area` (A3/A4/A9), `test_cad_step_faces_of_a_symmetric_wing_rooted_on_the_plane`, `test_cad_step_face_failure_falls_back_to_the_strip_with_a_warning` |
| R5-G4 (minor) | `build_solids`, `write_step` and `export_geometry(..., fmt="step")` raise `InvalidShellError` (a `CadError`) naming each invalid shell and why (`properties.invalid_shell_reason`), unless `allow_invalid=True`, which exports and emits `InvalidShellExportWarning`. No file is written on refusal | U-turn (`self_intersecting`), the R5-G1 reproducer (mirror overlap), a `mitre_invalid` wing: refused; with the opt-in, exported with the warning; the example aircraft: no warning | the verifier's R5-G4 test (marker removed); `test_cad_refuses_invalid_shells_unless_allowed` (3), `test_cad_exports_valid_aircraft_without_warning` |
| R5-L1 (minor) | `os.walk(..., onerror=…)` records every directory it cannot list as a problem ("directory cannot be listed (…); its files are not verified"); a top-level package directory that is itself a symlink is named (nit) | Mode-0300 directory with an unlisted library: reported; real environment unchanged (gate) | the verifier's R5-L1 test (marker removed) and its top-level-link test (inverted assertion, 16.1) |
| Cost: prefilter (option 1) | **Not implemented, because it is not sound.** A single panel (no joints, so no non-adjacent panel pairs, and no mirror) intersects itself when its twist changes by about 70° or more within one spanwise slab: 9405 → 6440 with −137.5° over one slab gives 545 crossing pairs, 9430 → 0006 with −85.9° gives 41, and the verifier's exact oracle confirms every pair; with the same airfoil at both ends the first crossing appears at 69.3° (2412) and 69.4° (0012) per slab. A prefilter that skips the triangle test when no non-adjacent panel boxes overlap would report these wings as valid. It would be sound only with a certificate that each panel is embedded, and I found none that is both cheap and rigorous (the ruled strip between two twisted, differently shaped sections has no simple bound). So every wing keeps the full check | 112 of 300 random single-panel wings (twist difference up to ±179°, one or four slabs) were flagged; the two cases above are tests | `test_single_panel_crossings_are_found` (2) |
| Cost: duplicate base check | `mesh.checked_self_intersections`: the verdict is memoised by the SHA-256 of the triangles' vertex ids and binary64 coordinates (the check depends on nothing else); least recently used beyond 64 entries; thread-safe. `geometry.properties` rebuilds the base mesh bit-identically (it already checks the mesh hash), so it reuses `geometry.mesh`'s verdict. It cannot go stale: any change of geometry, settings or triangulation changes the key | Example aircraft through the graph: 9 checks (3 wings × base, refined, coarse) instead of 12 | `test_properties_node_reuses_the_base_mesh_verdict`, `test_cached_verdict_cannot_go_stale` |

### 16.3 Cost (interleaved, minimum of N, ratios only)

Method (as the verifier's §15.4 and the timing memo): one process, 4 interleaved rounds (variant
order reversed every other round), each figure the minimum of 9 `build_mesh` calls or 5 graph
evaluations; the verdict cache is cleared before every timed call, so only reuse inside one
evaluation counts. Variants of the check inside the loft: **off** (returns 0), **uncached**
(round-4 behaviour), **cached** (this round). A graph evaluation is what `geometry.mesh` and
`geometry.properties` do: base mesh; base mesh again, refined, coarse, properties,
Richardson. Host load average 7–9 (other agents); only ratios are reported (range over the
4 rounds). Script: `scratchpad bench_r5.py` (not committed; the verifier's
`validation/scripts/verify_geometry_r5_timing.py` measures the same `build_mesh` ratio).

| Case | Check's share of `build_mesh` | `build_mesh` with / without the check | Evaluation, uncached / without | Evaluation, cached / without | Cached / uncached | Check's share of an evaluation (cached) |
|---|---|---|---|---|---|---|
| Example aircraft, 40/4, body 32/1 | 69–72 % | 3.2–3.5 × | 2.9–3.0 × | 2.6–2.7 × | 0.88–0.91 | 61–63 % |
| Example aircraft, 80/8, body 64/2 | 79–80 % | 4.8–5.0 × | 3.6–3.7 × | 3.0–3.3 × | 0.83–0.89 | 66–70 % |
| A4, 160/16 | 64–68 % | 2.8–3.1 × | 2.9–3.0 × | 2.6–2.7 × | 0.89–0.91 | 61–63 % |

The verifier's §15.4 `build_mesh` ratios (3.3–3.7 ×, 4.8–5.3 ×, 2.7–3.1 ×) are reproduced. The
cache removes the duplicate base-level check: a graph evaluation costs 9–17 % less. The check
is still 61–70 % of an evaluation, because the prefilter that would remove most of it is not
sound (16.2) and the check stays on (the brief). The mirror-plane test (R5-G1) is one `min`
over the starboard vertices: included in "off", not measurable against the rest.

### 16.4 Effect on outputs and node versions

Both node versions bumped from "5" to "6": symmetric wings whose halves overlap across y = 0
become invalid shells (`geometry.mesh` rows: `watertight` false; tags; the properties rows
lose their volume and error and leave the total), and `geometry.properties` warns when only
another level is invalid. Unchanged: every other wing, body and rotor: mesh hashes, areas, volumes and
tags of the example aircraft and of all 33 r3 cases at 40/4 and 80/8 (68 meshes) are identical
to `1d19e5a`'s (its geometry modules swapped into a scratch copy of the package). CAD: STEP files of wings with
trimmed joints change (step face D₁ △ D₂; same volume); invalid shells are refused by
default.

### 16.5 Remaining limitations

- The whole-wing check stays the dominant cost of `build_mesh` (16.3); no sound prefilter was
  found (16.2). A faster exact implementation (compiled) would be the remaining lever.
- R5-G2: a self-intersection that only a finer level resolves leaves the base values in the
  total (by design, with a warning). A finer base mesh shows it.
- The B-rep step face falls back to the ruled strip (with `CadStepFaceWarning`) if sewing does
  not give one valid closed shell; not observed on the cases above.

### 16.6 Gate

`bash scripts/check.sh` (full gate, including slow tests), run under the host's shared CPU-job
limit on this
commit's tree (this line is the only later change) and waited to completion: **exit 0, "All
checks passed."** cargo fmt, clippy (-D warnings) and test ok; ruff clean; pytest **1 299
passed, 7 xfailed** in 32 min 16 s (xfails: the three airfoil reference findings R-1, R-2 ×2
and the four RC1 E6 tests, left for #20; no round-5 xfail remains); cargo deny (advisories,
bans, licences, sources ok); licence audit unchanged (156 packages: 150 pass, 2
accepted-with-conditions, 2 needs-review (acknowledged), 2 not installed); notices up to date;
pip-audit: no known vulnerabilities.

## 17. Round-6 re-check (sixth independent verifier, 2026-12-10)

Verifier: an independent agent that is not the implementer and was not an earlier verifier.
Branch `verify/geometry-r6`, created from `feat/geometry` at `6f9054c` (PR #27, fix round 5:
R5-G1…G4, R5-L1, verdict cache). Fresh `uv sync --all-extras --all-groups` in this worktree.
The implementation is **not modified**. New tests: `tests/verify_geometry_r6_*.py`.

### 17.1 Expectations and pass/fail criteria (written and committed before any check was run)

Read from `6f9054c` (`loft.py`, `mesh.py`, `cad.py`, `properties.py`, `nodes.py`,
`scripts/license_audit.py`, `tests/test_geometry_round5.py`, §16); nothing run. A row's
criterion is fixed here and not changed after the run. Severity rule (as §15.1): an invalid
shell that reports a volume or an estimate = **major**; a valid shell refused (conservative) =
minor; wrong text or a claim in the docs that does not hold = minor/nit.

R5-G1, mirror-plane criterion (`loft_wing`: starboard ring and step-face vertices, `y < −ε`):

| ID | Check | Expectation / criterion |
|---|---|---|
| M1 | Sufficiency. (a) y is linear on a triangle (proof read). (b) **Vertex completeness**: on every symmetric wing I build, every vertex used by a starboard-half triangle is in the tested set (rings ∪ step-face points), compared exactly | (a) holds. (b) exact set inclusion on every wing; a starboard vertex outside the tested set = a gap (major if it can carry the minimum below −ε) |
| M2 | Necessity, against **my own exact oracle**: with `F = (0, y, 0)` (div F = 1, zero flux through any face in y = 0), V⁻ = Σ over starboard triangles of ∫ y n_y dA over the part with y < 0 and V⁺ likewise for y > 0, triangles clipped at y = 0 in `Fraction`. For a half whose interior is connected, the halves overlap with positive volume ⇔ V⁻ > 0 and V⁺ > 0 (proof in §17.2) | Flag ⇔ (V⁻ > 0 ∧ V⁺ > 0) on every judged wing. Expected from the proof in §16.2: the "if a point of S has y < 0, the solids overlap" step needs S to have interior points with y > 0. A starboard half lying entirely in y ≤ 0 and touching the plane (a vertical first panel rooted on y = 0 with a flat-bottom coordinate airfoil) has V⁺ = 0: **expected false flag** (minor: conservative, but the warning says the halves overlap) |
| M3 | ε = 64 u · scale against the actual round-off: every ring vertex's y (plain and trimmed stations, at the float `u` the loft used) recomputed with 60-digit `mpmath` from the binary64 inputs; spans 1e-3, 1, 1e3 m; LE offsets up to 1e5 m in x, y, z; twist to ±π; dihedral to 90° | max \|ŷ − y\| / (u · scale) ≤ **32** (the bound in `mirror_tolerance`'s docstring). Over 32 but ≤ 64 = nit (doc); over 64 = minor (a vertex exactly on the plane could be flagged). Also ±2ε placement of the lowest vertex at spans 1e-3 m and 1e3 m: flagged iff below −ε |
| M4 | Root and layout variants: root on y = 0 (merged shell) with dihedral 0–75° at 20/2…160/16; root LE at y ∈ (1e-9, 1e-2] m with dihedral; centre-section gap (root y 0.3–1 m); non-symmetric wings crossing y = 0 and vertical fins on y = 0 | Merged-root wings not flagged whenever the oracle finds V⁻ = 0. Roots just off the plane: flagged iff the oracle finds an overlap (expected: flagged when the tilted root section reaches y < 0; reported as a design note: a root LE at y = 2e-9 m behaves unlike one at 1e-9 m). Non-symmetric wings: never tagged `mirror_plane_overlap` |
| M5 | My own seeded symmetric family (generator committed, seeds named), different from §15's: 2–4 panels, roots on and off the plane, outboard panels turned back across y = 0, twist, coordinate and NACA airfoils; 40/4 and 80/8 | 0 missed overlaps (**major** if any) and 0 false flags among wings whose half is not in y ≤ 0 (minor if any) |

Prefilter refusal:

| ID | Check | Expectation / criterion |
|---|---|---|
| P1 | 9405 → 6440, −137.5° over one slab, with my exact triangle-pair oracle (shares no code with `mesh.py` or the §15 oracle) | The check's count (545) equals the count of oracle crossings deeper than 1e-7 m, and at least one crossing is between triangles of the same panel; so a skip based on non-adjacent panel boxes would miss it (the refusal is justified) |
| P2 | Is there a sound, cheap prefilter? (a) onset twist per slab for a set of airfoils and thicknesses; (b) where the check spends its time (grid, candidate pairs, narrow phase); (c) candidate certificates examined on paper | Recommend a prefilter only if it comes with a proof I can check and removes a measured share of the time. Otherwise recommend no prefilter. Not implemented |

Verdict cache (`checked_self_intersections`):

| ID | Check | Expectation / criterion |
|---|---|---|
| C1 | Key completeness: `self_intersections` reads only `vertices[tri]` and the ids; same ids/coordinates with different unreferenced vertices; 1-ulp change of one coordinate; renumbered ids | Same verdict for the first; a new key (miss) for each change; never a verdict from another input |
| C2 | Collisions and framing | SHA-256 (no practical collision); `len(tri)` fixes the byte lengths, so (ids, coordinates) framing is unambiguous |
| C3 | Memory in a sweep of 500 distinct wings | ≤ 64 entries throughout; per-entry size reported |
| C4 | Threads: 16 threads × 200 calls on 20 meshes, with and without contention | Every verdict equals the serial one; cache ≤ 64; no exception |
| C5 | Reuse | Example aircraft graph evaluation: 9 calls to `self_intersections` (claim) |

R5-G3, B-rep step face (every OCP run in a fresh `python -I` subprocess; a crash is reported with its exit code, never allowed to kill the test process):

| ID | Check | Expectation / criterion |
|---|---|---|
| B1 | CAD step-face area (faces in the joint plane, adaptive `BRepGProp`, eps 1e-12 and 1e-13) against **my exact** \|D₁ △ D₂\| of the same mesh rings (slab decomposition in `Fraction`); V.CASES, A3/A4/A9, my extreme mitres (kinks to ±170°, taper and sweep jumps); 40/4 and 80/8 | \|CAD − exact\| ≤ the wing's reported wetted-area error at that level (the §15 K2 rule); beyond it = minor (CAD only) |
| B2 | Solid: `BRepCheck_Analyzer` valid, one shell, 0 free edges (independent `ShapeAnalysis_FreeBounds`), adaptive volume vs mesh volume, vs the strip solid | Valid and closed on every wing without a warning; \|V_CAD − V_mesh\| ≤ reported volume error; \|V_CAD − V_strip\| / V ≤ 1e-8 |
| B3 | Fallback: forced failure; natural failures found in B1/B5 | `CadStepFaceWarning`, strip solid exported, still valid |
| B4 | Cost of `_stepped_solid` vs the strip loft (interleaved min-of-N, ratios) | Reported; claim 30–40 ms per wing |
| B5 | Extreme scales: spans 1e-3 m and 1e3 m with trimmed joints | Valid solid with B1/B2 met, or the warned fallback. A crash, an invalid solid without a warning, or a step face off by more than the reported error = **minor** defect |

R5-G2, R5-G4, R5-L1:

| ID | Check | Expectation / criterion |
|---|---|---|
| W1 | R5-G2 warning: fires iff the refined or coarse mesh is invalid and the base is not; names the level; absent with `numerical_error = "off"` and when the base itself is invalid | As stated, exact |
| W2 | R5-G4: `build_solids`, `write_step`, `export_geometry(fmt="step"/"stp")` with each invalid kind (crossing, mirror overlap, `mitre_invalid`) | `InvalidShellError` naming the shell; **no file** left at the path; `allow_invalid=True`: file written, `InvalidShellExportWarning`; valid aircraft: no warning |
| L1 | Licence walk: unlistable directory (0300) nested two levels down; non-traversable (0000) directory; unlistable top-level package directory; real environment | Each reported; real audit unchanged (150 / 2 / 2 / 2) |
| L2 | The inverted top-level-symlink assertion | Legitimate iff the rest of that test is unchanged and the new assertion fails on `1d19e5a` and passes on `6f9054c` (stricter) |

Unchanged outputs, cost, regression:

| ID | Check | Expectation / criterion |
|---|---|---|
| U1 | `1d19e5a`'s package (`git archive`) imported in a separate process vs `6f9054c`: mesh SHA-256, areas, volumes, tags of the example aircraft and the 33 r3 cases at 40/4 and 80/8 (68 meshes), plus my non-overlapping families | Identical (exact) for every mesh whose wings are not mirror-flagged |
| K1 | Cost re-measured (interleaved min-of-N, ratios only): `build_mesh` with/without the check; graph evaluation cached/uncached | Within ±15 percentage points / ±0.5 × of §16.3 = consistent |
| K2 | Compiled port estimate | Measured from the time split of the check (P2b) and a throw-away compiled prototype of the same algorithm (not committed) if its counts equal the Python check's on every test mesh |
| T1 | Implementer's test changes in `6f9054c` | Only the five markers, the inverted assertion and E14 "5" → "6"; any other loosening = defect |
| G | Gate: `bash scripts/check.sh` (full, slow tests) under the host's shared CPU-job limit | Exit 0; the xfails are the 3 airfoil findings, the 4 RC1 E6 and this round's strict xfails only |

### 17.2 Method

- **Environment.** Fresh `uv sync --all-extras --all-groups` in this worktree (no copied
  `.venv` or `target/`). `git diff 6f9054c -- python scripts licenses` is empty: the
  implementation is unchanged. Every CPU-heavy run went through the host's shared CPU-job limit.
- **Exact oracles** (`tests/verify_geometry_r6_oracle.py`, written for this round, no code
  shared with `mesh.py`, `step_face.py` or the §15 oracle):
  - `halfspace_volumes`: V⁻ and V⁺ of the starboard half from its outward triangles alone.
    With F = (0, y, 0), div F = 1 and F = 0 on y = 0, so V⁻ = Σ ∫ y n_y dA over the parts of
    the triangles with y < 0, and a root face lying in y = 0 (a merged root, or a cap there)
    contributes nothing. Triangles are clipped at y = 0 in `Fraction`. Checked on a unit cube
    straddling the plane (0.3 / 0.7 exactly).
  - **Overlap criterion (proof).** Let H be the starboard solid and M the mirror map. If
    int H is connected and holds points with y < 0 and points with y > 0, a path in int H
    between them meets y = 0 at a point q of int H; a ball around q lies in int H and, being
    symmetric about the plane, in int M(H): the halves overlap with positive volume.
    Conversely, if V⁻ = 0, H ∩ M(H) ∩ {y < 0} ⊂ H ∩ {y < 0} has measure zero and so has its
    mirror; if V⁺ = 0, H ∩ M(H) ∩ {y < 0} ⊂ M(H ∩ {y > 0}) has measure zero. Hence, for a
    half whose interior is connected (checked: the half has no exact self-crossing),
    **overlap ⇔ V⁻ > 0 ∧ V⁺ > 0**.
  - `starboard_triangles`: the starboard half of the mesh by flood fill over shared edges
    from the starboard tip, not crossing the root ring of a merged root; it must contain
    exactly half the wing's triangles.
  - `crossing_pairs`: exact triangle-pair crossings (non-coplanar, both straddle, the two
    open cuts on the common line overlap), sweep-and-box broad phase.
  - `sym_diff_area`: |D₁ △ D₂| by Green's theorem on the boundary of D₁ ∩ D₂, edges split
    exactly at every crossing, each piece classified by its midpoint (shared collinear
    pieces counted once if equally directed). Projection to the coordinate plane with the
    largest normal component (exact), area factor |n| / |n_k|.
- **Seeded family** `mirror_family(seed)`, seeds 720000–720599 (`numpy.random.default_rng`):
  symmetric, 1–3 panels, root on y = 0 (40 %) or at y ∈ [1e-3, 0.4] m, first leg 0–80°,
  later legs turned by 60–200° (70 % one way), chord 0.3–1.5 m, sweep, twist ±25°, seven NACA
  sections and a plano-convex coordinate section. 157 seeds are rejected by model
  validation (a section LE below y = 0).
- **Old outputs** (U1): a scratch copy of the installed package with `1d19e5a`'s five
  geometry modules swapped in (the only files of `python/` that differ), imported first on
  `sys.path` by `validation/scripts/verify_geometry_r6_hashes.py`.
- **CAD**: `validation/scripts/verify_geometry_r6_cad_obs.py`, one fresh `python -I`
  process per case; adaptive `BRepGProp` (eps 1e-12, compared with 1e-13); step faces =
  planar faces lying in a joint plane (normal within 1e-9, offset within 1e-7 × scale).
- **Compiled prototype** (K2, not committed): a ~150-line single-threaded Rust program in the
  session scratchpad implementing the same algorithm (uniform grid with the same cell size,
  shared-vertex exclusion, two-way plane-side rejection, six edge tests, ε = 1e-9 ×
  max(size, 1)), reading triangle soups dumped by `verify_geometry_r6_prefilter.py dump`.
- **Runner scripts** (observation, not tests): `validation/scripts/verify_geometry_r6_*.py`
  (`eps`, `mirror_obs`, `prefilter`, `cad_obs`, `hashes`, `timing`). Script basenames differ
  from the test files' (a same-named test module would shadow them on `sys.path`).
- **Changes to my method after the first run (disclosed):**
  - B2: "CAD volume within the mesh's reported volume error of the mesh volume" failed on
    5 cases by 1.0–1.4×. Investigated (§17.3 B2): the CAD and the mesh are two
    approximations of one surface and differ by about the mesh's own error, so that rule
    compares the wrong pair. Added: CAD vs the documented surface's volume (r3 oracle
    `V_spec`); the pre-registered result is still reported.
  - M2's expected false flag (a half entirely in y ≤ 0) cannot be built exactly: model
    validation rejects a symmetric surface whose LEs all lie on y = 0. It is reached with a
    tip LE at y = cos(π/2) = 6.1e-17 m, i.e. within ε (R6-G1).
- **Host:** macOS arm64, 18 cores, load average 6–12 during the runs (other agents' jobs).

### 17.3 Results against §17.1

| ID | Result | Verdict |
|---|---|---|
| M1 | (a) y is affine on a triangle, so its minimum is at a vertex: holds. (b) On every judged family wing (542 wing-levels) and in the gate tests, the flag equals "lowest vertex of the starboard half's **mesh** triangles below −ε" exactly, so the tested set (rings ∪ step-face points) contains the minimising vertex. The weld keeps the first coordinate of each merged group (no rounding), so mesh vertices are a subset of the computed points | **pass** |
| M2 | Family: flag ⇔ (V⁻ > 0 ∧ V⁺ > 0 ∧ min y < −ε ∧ max y > ε) on all 542 judged wing-levels. Reproducer of §15 (root LE y = 0.02 m, 30°, 0012): V⁻, V⁺ > 0, depth = −min y exactly. **Counterexample to necessity:** a symmetric fin (first panel vertical from y = 0, then a near-vertical panel to a tip LE at y = cos(π/2) = 6.1e-17 m, which validation accepts) with a plano-convex section (lower surface y/c = 0 exactly): the starboard half lies in y ≤ 6.1e-17 m < ε = 1.1e-14 m, so the halves meet face to face; exact V⁺ = 1.0e-17 m³ (a sliver at most 6.1e-17 m thick), V⁻ = 0.0706 m³; each half is an embedded closed shell (exact: 0 crossings). The loft flags it ("the two halves overlap … by up to 0.1 m", 390 vertices), drops the volume and the estimate. Same with tip LE y = 1e-300. With tip LE y = 1e-12 m (> ε) the halves do overlap, 1e-12 m thick (V⁺ = 1.7e-13 m³): a correct flag, but the reported depth 0.1 m is the dip of the half, not the overlap (whose thickness is at most min(max y, −min y)). With NACA 0012 instead (same layout) V⁻ = V⁺ = 0.0435 m³: a real overlap, flagged (a fin given with `symmetric: true` by mistake, which validation misses when an LE has y = 6e-17) | sufficiency **pass**; necessity **fail → R6-G1 (minor**, by the §17.1 rule: a valid pair of shells refused; the warning's claim is false) |
| M3 | 54 random wings, spans 1e-3 / 1 / 1e3 m, LE offsets 0 / 1e3 / 1e5 m, twist ±π, dihedral −80…90°, 405–118 179 vertex evaluations each (every `ring`/`points`/`grid` call, plain and trimmed stations, extensions included), against 60-digit `mpmath` from the same binary64 inputs: **max \|ŷ − y\| = 3.57 u · scale** (bound claimed 32, ε = 64). Step-face points never lie below the lower of their two rings (0 u · scale). Lowest vertex placed at −2ε, −ε/2, +ε/2, +2ε on wings with spans 3e-3 m and 3e3 m: flagged only at −2ε | **pass** (ε is conservative by ≈ 18×) |
| M4 | Merged roots (root LE on y = 0), NACA 0018, chord 0.8 m on a 0.6 m panel, dihedral 0/15/45/75°, 20/2 … 160/16: exact V⁻ = 0, min y ≥ 0, never flagged (16 cases). Root LE at y = 2e-9 / 1e-6 / 1e-3 m with 10° dihedral: the root cap (in the panel frame) reaches y < 0; V⁻, V⁺ > 0; flagged. At y = 1e-9 m the root is mitred in y = 0 instead: not flagged, closed. Centre-section gap (root y 0.3 / 1.0 m, dihedral 0/30°): V⁻ = 0, not flagged. Non-symmetric wings through y = 0 (straight, oblique kinked, fin, ventral fin): never tagged | **pass**; design note: the change of root treatment at \|y\| = 1e-9 m turns a root LE at 2e-9 m (with dihedral) into an invalid shell; correct (the tilted root caps do overlap) but abrupt |
| M5 | 600 seeds, 443 valid models, 271 seeds judged at 40/4 and 80/8 (338 wing-levels skipped as `mitre_invalid`, 6 whose half crosses itself): **60 true flags** (2 of them merged roots, i.e. outboard panels crossing the plane), **482 true clears, 0 misses, 0 false flags**. Slow gate test: 150 more seeds at 80/8, same rule | **pass** |
| P1 | 9405 → 6440, −137.5° over one slab, 40/1 (320 triangles): the check's 545 = my oracle's 545 crossing pairs, all deeper than 1e-7 m (min 4.6e-4 m), all within one panel | **pass**: the refusal of a whole-wing skip is justified |
| P2 | §17.4 | recommendation |
| C1 | `self_intersections` reads only `vertices[tri]` and the ids: moving every unreferenced vertex by 123 m gives a cache hit with the same verdict; a 1-ulp change of one referenced coordinate and a renumbering of the ids are misses. Two triangles that pierce each other and share a corner **position**: with one shared id the verdict is 0 (adjacent), with two ids 1; the cache keeps both apart (the exact oracle agrees) | **pass** |
| C2 | SHA-256 over a version tag, `len(tri)`, the int64 ids and the float64 coordinates of `vertices[tri]`: the length fixes both byte runs, so the framing is unambiguous; collisions are not a practical concern. `-0.0` and `0.0` give different keys (a miss, never a wrong hit) | **pass** |
| C3 | 150 distinct wings in a row: the cache never exceeds 64 entries (LRU); an entry is a 32-byte digest and a Python int. Transient cost: one copy of `vertices[tri]` for hashing | **pass** (bounded) |
| C4 | 16 threads × 200 calls on 20 meshes (both verdicts present), started on a barrier: every verdict equals the serial one, no exception, ≤ 64 entries. The lock guards every dict operation; two threads may compute the same key concurrently (harmless, same int) | **pass** |
| C5 | Example aircraft through `Engine` (`geometry.mesh` + `geometry.properties`): 9 checks with `richardson` (3 wings × base once, refined, coarse), 3 with `numerical_error = "off"` | **pass** |
| B1 | 14 cases × scales 1 / 1e-3 / 1e3 × 40/4 and 80/8 (98 runs, every one exit 0): wherever the step face is built and the error is quantified, \|CAD step − exact \|D₁ △ D₂\|\| ≤ the reported area error. E.g. A4 40/4: CAD 0.280831, exact of the mesh rings 0.280609 (+2.2e-4, error 1.6e-3); X1 (kink 160°) +4.4e-4 vs 1.4e-3; A3 80/8 +1.5e-5 vs 4.8e-4; X3 (chord jump 2 → 0.3) +1.5e-4 vs 4.6e-3. The CAD face is bounded by the B-spline sections, so it is closer to the exact exposed area of the oracle curves (A4: 0.2808305) than the polygon value | **pass** |
| B2 | All 77 exported solids (21 runs of the three `mitre_invalid` cases were refused): `BRepCheck_Analyzer` valid, one shell, 0 free edges (`ShapeAnalysis_FreeBounds`); adaptive volume equal at eps 1e-12 and 1e-13. Stepped = strip volume to ≤ 9.1e-12 relative. **Pre-registered rule \|V_CAD − V_mesh\| ≤ volume error: fails** on A3, A4, X1, X5, A7 at 40/4 and 80/8 (1.00–1.39×; A4 40/4: 2.02e-3 vs 1.71e-3). Cause: the CAD sections are B-splines through the ring points, the mesh's are the inscribed polygons, so the two differ by about the mesh's chordwise error, which the (accurate) estimate bounds only together with the spanwise error. Against the documented surface (r3 oracle `V_spec`): \|V_CAD − V_spec\| = 8.8e-5 / 3.1e-4 / 4.6e-4 / 5.6e-7 m³ (A3, A4, X1, A7 at 40/4), always within the reported error and 4–600× closer than the mesh. Unchanged by R5-G3 (the strip solid has the same volume) | validity **pass**; volume rule **fail, judged not a defect** (criterion compared two approximations; CAD is the better one) |
| B3 | Forced failure (stepped builder disabled), every case: `CadStepFaceWarning`, the strip solid (no planar face in the joint plane: the strip is ruled), valid, same volume. Natural fallbacks: none at scale 1 or 1e3; at scale 1e-3, 40/4: A9, A6, A6s, X5 ("sewing gave 1 shells and 2 free edges"), each warned, each a valid strip solid | **pass** |
| B4 | Interleaved min of 9 (`cad._solid`, stepped vs strip, same rings), 4 rounds, load 8–9: A4 40/4 **25–27 ms** (strip 4.4 ms, 5.9–6.2×); A4 160/16 73–75 ms (2.4–2.6×); A6s (symmetric, two joints) 40/4 83–87 ms (9.4–10×), 160/16 211–213 ms (4.0×) | claim (30–40 ms per wing) holds for one joint at default settings; two joints and fine meshes cost up to 0.2 s. Acceptable for an export |
| B5 | 1e3 scale: all stepped and valid, B1 holds. 1e-3 scale: the four warned fallbacks of B3 at 40/4 (stepped at 80/8). Threshold between 0.01 and 0.03 of the A-cases' size (spans ≈ 4–12 cm); a sewing tolerance scaled with the model (1e-6 × k) does not cure it. No crash | **pass** by the §17.1 rule (warned fallback); limitation (nit) |
| W1 | R5-G2 warning (the wing's check forced on one level): refined only → one warning naming "the refined mesh", coarse only → "the coarse mesh"; base row keeps `watertight`, volume and the total, errors None. All levels invalid → the invalid-shell warning, no level warning, wing excluded. `numerical_error = "off"` → no level warning | **pass** |
| W2 | U-turn (crossing), §15 reproducer (mirror overlap; message says "mirror plane"), X2 (`mitre_invalid`): `write_step`, `export_geometry(fmt="step")` and `fmt="stp"` raise `InvalidShellError` naming `w`, and **no file** exists afterwards; `allow_invalid=True` writes the file with `InvalidShellExportWarning`; the example aircraft exports without a warning. `export_geometry` is the only caller | **pass** |
| L1 | Mode 0300 two levels down, mode 0000, and the top-level package directory at 0300: each reported "directory cannot be listed" | **pass** |
| L2 | The inverted assertion fails on `1d19e5a`'s `license_audit.py` (loaded from git) and passes on `6f9054c`'s, which names the link and its target; the test's other assertion holds on both | **legitimate and stricter** |
| U1 | 68 meshes (example aircraft + 33 r3 cases at 40/4 and 80/8): SHA-256, triangle counts, components, tags, areas and volumes **identical** to `1d19e5a`. Family seeds 720000–720199 at 40/4 (136 meshes): 126 identical; the 10 that differ are exactly the mirror-flagged wings, and even there the SHA-256 (triangles) is unchanged: only tags, `closed` and the volume differ | **pass** |
| K1 | §17.5 | consistent with §16.3 |
| K2 | §17.4 | recommendation |
| T1 | `git diff 7df7b82 6f9054c -- tests`: the five round-5 markers replaced by comments (test bodies unchanged), the inverted top-level-link assertion (L2), E14 "5" → "6" (both nodes' outputs change for mirror-overlap wings, U1), and the new `tests/test_geometry_round5.py`. Nothing loosened | **pass** |
| G | §17.8 | §17.8 |

### 17.4 Prefilter and compiled port (P2, K2; recommendations, nothing implemented)

**Where the time goes** (`self_intersections` per stage, min of 7, the wings of each model):

| Case | Triangles | Grid entries | Candidate pairs | Hits | Grid broad phase | Edge tests | Rest (shared-vertex filter, plane-side rejection) |
|---|---|---|---|---|---|---|---|
| Example aircraft 40/4 | 5 438 | 25 197 | 46 026 | 0 | 66 % | 8 % | 26 % |
| Example aircraft 80/8 | 17 254 | 66 184 | 155 603 | 0 | 67 % | 7 % | 26 % |
| A4 160/16 | 21 828 | 101 259 | 419 344 | 0 | 69 % | 7 % | 24 % |

Almost all candidate pairs are neighbours: triangles of the same or adjacent slabs near the
LE and the thin TE, whose boxes overlap. A whole-wing skip based on non-adjacent panel boxes
would remove them only by not testing at all, and P1 shows that this misses real crossings.

**Onset of a single-slab crossing** (one slab, the check bisected to 0.05°, negative twist
unless stated; ∞ = no crossing below 179.9°):

| Sections | n = 20 | 40 | 80 | 160 | 40, taper 0.3 | 40, sweep 0.5 c | 40, positive twist |
|---|---|---|---|---|---|---|---|
| 0006 → 0006 | 20.9° | 38.2° | 68.7° | 94.0° | 38.2° | 38.2° | ∞ |
| 0012 → 0012 | 40.5° | 69.4° | 98.0° | 98.0° | 69.4° | 69.4° | ∞ |
| 0018 → 0018 | 58.0° | 92.2° | 101.9° | 101.9° | 92.2° | 92.2° | ∞ |
| 2412 → 2412 | 40.5° | 69.3° | 98.0° | 98.0° | 69.3° | 69.3° | ∞ |
| 4415 → 4415 | 49.2° | 81.3° | 99.9° | 99.9° | 81.3° | 81.3° | 179.9° |
| 9405 → 9405 | 16.8° | 31.0° | 57.3° | 93.2° | 31.0° | 31.0° | 178.0° |
| plano-convex → plano-convex | 21.7° | 21.8° | 21.8° | 21.8° | 21.8° | 21.8° | ∞ |
| 9405 → 6440 | 53.5° | 76.3° | 87.8° | 87.8° | 76.3° | 76.3° | 120.3° |
| 9430 → 0006 | 35.8° | 61.6° | 77.3° | 77.3° | 61.6° | 61.6° | 117.1° |
| 0006 → 0018 | 39.4° | 65.2° | 94.0° | 94.0° | 65.2° | 65.2° | 150.0° |
| 0018 → 0006 | 39.4° | 65.2° | 94.0° | 94.0° | 65.2° | 65.2° | 150.0° |

The exact oracle confirms the bisection at n = 40: 0012 → 0012 at 69.40° and 9405 → 6440 at 76.33°: 0 crossing pairs 0.1° below, 4 pairs 0.1° above. Taper and in-plane sweep do not move the onset; resolution moves it by up to 76° (9405: 17° at n = 20, 93° at n = 160); the sign of the twist matters (the quad diagonal direction): with positive twist the same slabs cross up to 147° later or not at all, and the plano-convex section crosses at 21.8° per slab at every resolution.

**Candidate certificates examined (on paper):**
- *Twist-rate bound* ("twist per slab below θ* ⇒ the panel is embedded"). The onset in the
  table ranges from 16.8° (9405 at n = 20) to 101.9° and changes with the section pair, the
  chordwise resolution and the sign of the twist, so θ* would be an empirical number, not a
  theorem. The 69° quoted in §16.2 for 2412/0012 holds only at n = 40; the plano-convex
  section crosses at 21.8°. Not sound as a general rule.
- *Per-slab monotonicity.* Within one untrimmed panel the rings lie in parallel planes, so
  a slab is embedded iff every intermediate slice polygon (rung and diagonal points, linear
  in t) is simple. If both chains of both rings were strictly monotone along one direction
  d, every slice's chains would stay d-monotone (convex combinations of increasing
  sequences), which would leave only the upper/lower separation to bound. But near the LE
  the surface tangent turns through 180°, so for any twist the two rings' chains cannot both
  be monotone along one d there; the certificate fails exactly where the dense candidate
  pairs are. Trimmed slabs (near joints) are not planar at all.
- *Similarity bound.* For two similar rings (same airfoil, chord ratio and twist only), the
  rung points of every slice form a similar copy of the ring (the map (1 − t) + t s e^{iφ}
  is invertible for |φ| < π), but the diagonal points of the triangulation break the copy,
  and section blending (2412 → 0012, 9405 → 6440) breaks the similarity itself; a proof
  would need a bound of the deviation against the local feature size, which vanishes at a
  sharp TE.

**Recommendation (prefilter):** none. No cheap certificate I found is sound for the
intra-panel part, which is where the candidate pairs are; any sound one would itself cost
about as much as the narrow phase it saves. The refusal in §16.2 is justified.

**Compiled port (K2).** A throw-away single-threaded Rust prototype of the same algorithm
(same cell size, same ε, same predicates in f64; no exact arithmetic, no SIMD, no threads)
gave **identical counts on all 41 test meshes** (the example aircraft's wings at 40/4 and
80/8, A4 at 160/16, the P1 slab with 545 hits, 33 r3 cases). Interleaved timing, min of 9,
4 rounds, Python check / compiled check:

| Meshes | Ratio per round |
|---|---|
| Example aircraft, 3 wings, 40/4 | 8.8, 10.8, 11.0, 11.4 |
| Example aircraft, 80/8 | 8.8, 8.7, 8.8, 8.9 |
| A4 160/16 | 12.6, 12.1, 11.6, 11.7 |
| P1 slab (dense crossings) | 20.3, 19.5, 18.2, 18.9 |
| 33 r3 cases | 11.2, 10.9, 10.7, 10.8 |

With the check at share s of `build_mesh` and a speed-up k, `build_mesh` with/without
becomes ((1 − s) + s / k) / (1 − s): s = 0.70–0.80 and k = 9–12 give **≈ 1.2–1.45 ×**
instead of 3.2–5.3 ×; a graph evaluation (s = 0.59–0.69) goes from 2.4–3.2 × to
**≈ 1.1–1.25 ×** (estimate from the measured shares and ratios; the PyO3 copy of the
triangle array is not included, O(n) and small next to the grid). Recommendation:
**port the check to `aeroforge-core` with a PyO3 entry in `aeroforge-py`** (≈ 200 lines,
no `unsafe`), keep the Python function as the reference, and require identical counts
on a corpus (the 41 meshes above, the §15/§17 families) in a test. Decisions are
ε-thresholded f64 comparisons, so a port that changes summation order could differ only
for pairs within ε of a threshold; the corpus test makes that visible. Multi-threading
the narrow phase is a further option, not needed for the factor above.

### 17.5 Cost of the whole-wing check (K1; ratios only)

Interleaved, 4 rounds (order reversed every other round), each figure the minimum of 9
`build_mesh` calls or 5 graph evaluations (`Engine`, `geometry.mesh` + `geometry.properties`,
fresh store); cache cleared before every timed call. Load average 6–12.

| Case | Check's share of `build_mesh` | `build_mesh` with / without | Evaluation uncached / off | Evaluation cached / off | Cached / uncached | Check's share of an evaluation (cached) |
|---|---|---|---|---|---|---|
| Example aircraft, 40/4, body 32/1 | 69–72 % | 3.23–3.58 × | 2.67–2.81 × | 2.42–2.57 × | 0.89–0.93 | 59–61 % |
| Example aircraft, 80/8, body 64/2 | 80–81 % | 4.89–5.32 × | 3.43–3.56 × | 3.08–3.23 × | 0.89–0.94 | 68–69 % |
| A4, 160/16 | 66–67 % | 2.91–3.00 × | 2.97–3.10 × | 2.66–2.72 × | 0.87–0.91 | 62–63 % |

§16.3 is reproduced within the §17.1 band (shares within 3 percentage points, ratios within
0.3 ×). Is 2.4–3.2 × on a graph evaluation acceptable? For a single evaluation it is tens to
a few hundred milliseconds, so yes. In optimisation or sweep loops geometry is then mostly
this check, and the compiled port (§17.4) is the proportionate fix; I would not make the
check optional (shell validity is a precondition of every estimate).

### 17.6 Defects

| ID | Severity | Introduced | Finding | Test (strict xfail) |
|---|---|---|---|---|
| R6-G1 | minor (conservative refusal; false warning text) | `6f9054c` (R5-G1 fix) | The mirror-plane criterion flags any starboard vertex below −ε, but §16.2's proof that this means "overlap with positive volume" needs the half to have interior points with y > 0. A half lying in y ≤ ε that only touches the plane is flagged: a symmetric fin with a plano-convex section (flat side y/c = 0), first panel vertical from y = 0 and tip LE at y = cos(π/2) = 6.1e-17 m (accepted by model validation). Exact: V⁺ = 1.0e-17 m³, both halves embedded closed shells; reported "the two halves overlap … by up to 0.1 m", no volume, no estimate. Fix: flag iff min y < −ε **and** max y > ε (then the proof holds for a half with connected interior, which the triangle test guards), and report the overlap depth as min(−min y, max y) | `verify_geometry_r6_mirror.py::test_r6_g1_half_touching_the_plane_from_the_port_side_is_not_an_overlap` |
| nit | — | `6f9054c` | `mirror_plane_overlap` reports the dip −min y, which overstates the overlap when the half's max y is smaller (e.g. 0.1 m reported for a 1e-12 m overlap) | — |
| nit | — | `6f9054c` | `self_intersecting` now adds crossing pairs and below-plane vertex counts (two different units in one number); `invalid_shell_reason` shows only the mirror text when both occur | — |
| nit | — | `6f9054c` | B-rep step face at small scale: below ≈ 10 cm span (A-cases scaled by 0.01) some joints do not sew (2 free edges) and fall back, warned, to the strip; a scale-relative sewing tolerance does not cure it (OCCT's absolute tolerances; building in normalised units is the likely fix) | — (`test_b3_b5_small_scale_falls_back_…` records it) |
| note | — | — | B2's pre-registered volume rule fails by up to 1.39× although the CAD volume is closer to the documented surface than the mesh; documentation could say that STEP volumes differ from the mesh volume by about its chordwise discretisation error | — |

The remaining §15 nits (grid worst case, total error None with an excluded invalid wing,
step-face slivers) are unchanged.

### 17.7 Status per component (verifier's view) and merge recommendation

| Component | Status |
|---|---|
| Whole-wing self-intersection, non-symmetric wings | **numerically verified** (§15, unchanged; P1 reproduced) |
| Mirror-plane criterion (R5-G1), symmetric wings | **numerically verified** for detection: 0 misses on 542 judged wing-levels against the exact half-space oracle, vertex set complete, ε conservative by ≈ 18× at spans 1e-3…1e3 m and offsets to 1e5 m. One conservative false flag in a degenerate layout (R6-G1, minor) |
| Verdict cache | **verified**: complete key, bounded (64), thread-safe, 9 checks per evaluation |
| Exposed step face, mesh (R4-G2) | numerically verified (§15, unchanged; U1) |
| CAD step face (R5-G3) | **verified** at scales 1 and 1e3 (B1 within the reported error on every joint, valid closed solids, no crash in 98 isolated runs); warned fallback at mm–cm scale (nit) |
| CAD refusal (R5-G4), R5-G2 warning | **verified** |
| Licence walk (R5-L1) | **verified**; the inverted assertion is legitimate and stricter |
| Outputs | 68 meshes identical to `1d19e5a`; only mirror-flagged wings change |
| Cost | check 59–69 % of a graph evaluation; prefilter: none recommended; compiled port: recommended (≈ 9–12 × on the check) |

**Merge recommendation.** No major finding. R6-G1 is minor and conservative (no invalid
shell gets a volume; a degenerate valid one is refused), so #27 can merge with R6-G1's
strict xfail kept, or with the two-line fix (max y > ε) and its marker removed. Order
unchanged: #27 merges after #18; its 4 RC1 E6 strict xfails are rewritten when #20 merges
(they test an inline replica), together with #20's kink-line expectation.

### 17.8 Gate

`bash scripts/check.sh` (full, including slow tests), run under the host's shared CPU-job limit on
commit `dad9dc5` (the report text is the only later change) and waited to completion: **exit 0,
"All checks passed."**

- **pytest:** 1 370 passed, 8 xfailed, 0 failed (37 min 28 s). The xfails are the three
  airfoil reference findings (R-1, R-2 ×2), the four RC1 E6 tests (unchanged), and this
  round's strict xfail R6-G1. No round-5 xfail remains.
- **Also passing:** cargo fmt, clippy, cargo test, ruff, cargo deny, the Python licence audit
  (156 packages: 150 pass, 2 accepted-with-conditions, 2 needs-review acknowledged, 2 not
  installed: unchanged), the notices check and pip-audit (no known vulnerabilities).
