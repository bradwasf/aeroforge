# Validation report: `aeroforge.geometry` (airfoils, lofting, mesh properties, export)

Implementer's report (T16). Independently verified afterwards
(`validation/reports/geometry-verification.md`); the fixes for its defects are reported below. Tolerances were fixed (and are
justified in the test comments) before the checks were run; measured values below are copied
from runs on 2026-12-10 (`uv run pytest tests/test_geometry_*.py`, plus a measurement script
that evaluates the same quantities and prints them), macOS arm64, CPython 3.13, NumPy 2.x,
cadquery-ocp 8.0.1.1.0 for the STEP rows.

Sources: [NACA-R460], [NACA-R537], [NACA-R824], [GLTF2] (see `SOURCES.md`).

## Airfoils (`tests/test_geometry_airfoil.py`)
| Check | Reference | Tolerance | Result |
|---|---|---|---|
| NACA 0006/0012/0021/2412/4415 half-thickness normal to the mean line vs polynomial | independent transcription of [NACA-R460] p. 4 | 1e-15 abs (operation-order round-off) | pass |
| Defining conditions of the thickness form (20 % section) | [NACA-R460] p. 4, printed to 3 decimals | 5e-4 abs (half a unit of the printed digit) | y(0.3)−0.1 = 2.878e-05; y′(0.3) = −1.296e-04; y(1)−0.002 = 1.000e-04; y′(1)+0.234 = 1.500e-04; y(0.1)−0.078 = 4.617e-05 |
| Max thickness at the specified fraction (4-digit: x = 0.3, value t) | condition (1); oracle: bounded scalar maximisation | \|x*−0.3\| ≤ 5e-3, \|t_max/t − 1\| ≤ 5e-3 | x* = 0.299828, t_max/t = 1.000288 (exact placement is not possible with the published rounded coefficients) |
| LE radius coefficient ½(a₀/0.2)² | 1.10 [NACA-R460] p. 5 | 5e-3 | 1.1019 |
| 4-digit mean line y_c(p) = m, y_c′(p) = 0, branch continuity, y_c(0) = y_c(1) = 0 | construction [NACA-R460] p. 5 | 8 ulp of m | pass |
| 5-digit 210–250: nose/tail ordinate, slope and curvature continuity at x = m | algebra of [NACA-R537] p. 521 equations | 1e-14 abs | pass |
| 5-digit library vs transcribed branches, 101 points | [NACA-R537] | 1e-15 abs | pass |
| 5-digit max-camber position m(1−√(m/3)) vs Table I p | [NACA-R537] Table I | 5e-4 | 210: −6.5e-05; 220: +1.8e-04; 230: −1.1e-04; 240: −1.6e-04; 250: −1.6e-04 |
| 430 line = 2 × 230 line | [NACA-R824] p. 5 | rel 1e-15 | pass |
| Selig vs Lednicer parse of the same section | format definitions | identical arrays | pass |
| Malformed `.dat` and invalid coordinates rejected (6 + 3 cases) | — | raises `AirfoilError` | pass |
| Normalisation of a rotated (7°), scaled (×1.7), shifted section | inverse transform | 1e-12 | pass |
| Spline resampling of a 200-interval NACA 0012 at 60 stations | polynomial | 1e-6 (a-priori spline bound ≈1e-8) | max \|Δy\| = 2.62e-08 |
| `airfoil_properties` NACA 0012 max thickness / location | bounded maximisation of the polynomial | 1e-6 / 1e-5 | 0.120034546 vs 0.120034546; 0.299828 vs 0.299828 |
| Polygon area convergence, n = 25/50/100/200 | closed-form integral A = 0.08221 | order ∈ [1.8, 2.2]; err(200) < 1e-4 | rel. err 2.589e-03 / 6.477e-04 / 1.620e-04 / 4.049e-05; orders 1.999 / 2.000 / 2.000 |
| Camber of a vertically-built 4-digit section | m = 0.02 at p = 0.4 | 1e-7 / 1e-3 | pass |

## Lofting and properties (`tests/test_geometry_mesh.py`)
| Check | Reference | Tolerance | Result |
|---|---|---|---|
| Rectangular NACA 0012 wing (b = 4, c = 1) wetted area, n = 20/40/80/160 | P·b + 2A, P = 2.041791633 by adaptive quadrature of the exact contour, A = 0.08221 | err(40) < 1e-3; order ∈ [1.8, 2.2] | rel. err 6.327e-04 / 1.579e-04 / 3.944e-05 / 9.860e-06; orders 2.002 / 2.001 / 2.000 |
| Rectangular wing volume | prism: A_poly·b | rel 1e-12 | pass |
| Trapezoid wing (sweep, 0° and 7° dihedral): LE-line span, LE–TE ruled area vs `aeroforge.model` span / planform_area | exact for untwisted linear loft | rel 1e-12 | span 0 / 2.2e-16; area −1.1e-16 / 0 |
| Same, shadow area on x–y (0° dihedral) | planform area | rel 1e-12 | −3.3e-16 |
| Symmetric surfaces (main wing, tailplane): reflected triangle set = triangle set (reversed orientation); port/starboard patch areas; hinge lines mirrored | reflection y → −y | exact set equality; rel 1e-12; 1e-15 | pass |
| Frames: starboard tip at +y (±5.5 m), ailerons on their sides, aileron aft of wing centroid, fin to z = 1.9 m near y = 0, nose apex at x = 0, gear markers, disk normal = spin axis | fixture geometry | 0.05 m / 1e-12 | pass |
| Rotor blades: LE leads in the rotation direction, LE toward +spin_axis, root pitch angle | model definitions (right/left hand, twist sign) | angle 1e-9 deg | pass (20°) |
| Cylinder r = 0.7, L = 3, K = 16/32/64/128 | V = L(K/2)sin(2π/K)r² exactly; vs πr²L order 2 | rel 1e-12; order 2 ± 0.01 | exact to 1e-12; rel. err vs πr²L 2.550e-02 / 6.413e-03 / 1.606e-03 / 4.015e-04; orders 1.9917 / 1.9979 / 1.9995 |
| Circular-section body with moving centres | `body_volume` × K sin(2π/K)/(2π) (planar trapezoid quads) | rel 1e-12 | pass |
| Tri-axial ellipsoid a, b, c = 2, 0.5, 0.3, n = 8/16/32/64 stations, K = 2n | 4/3 πabc | monotone; order ∈ [1.8, 2.2] | rel. err 6.259e-02 / 1.596e-02 / 4.009e-03 / 1.004e-03; orders 1.972 / 1.993 / 1.998 |
| Rectangle body (K = 64) | box volume (corners are mesh points) | rel 1e-12 | pass |
| Superellipse n = 4 body | w h L Γ(1.25)²/Γ(1.5), inscribed polygon below it | within 1 % below | pass |
| Watertightness: fixture aircraft (wings, fuselage), quadrotor (hub, 8 blades), closed-TE option, root-gap symmetric wing (2 shells), kinked/dihedral wing mixing NACA and coordinate airfoils with twist | edge test (each edge in exactly two triangles, consistent orientation, no degenerate triangles); Euler characteristic 2 per shell | exact | pass |
| Flap patch on a rectangular wing: x/c ∈ [0.7, 1], y ∈ [0.2b, 0.6b], hinge endpoints, patch area | inserted stations; polygon arcs of the same section | 1e-12 | pass |
| Mesh hash determinism and sensitivity | — | equal / different | pass |

Example (test-fixture aircraft, default settings): 2872 vertices, 5678 triangles, 0.013 s.
Fuselage mesh volume 4.61063 m³ vs analytic loft 4.64039 m³ (−0.64 %, the K = 32 polygon
factor 1 − sin(2π/32)/(2π/32) = 0.64 % for near-circular sections). Twisted surfaces: the
LE–TE ruled area exceeds the planform area by 8.4e-05 (tailplane) and 2.3e-04 (main wing),
as expected for a non-planar ruled surface.

## Export (`tests/test_geometry_export.py`)
Each file is read back by a minimal parser written in the test from the format definitions.
| Check | Tolerance | Result |
|---|---|---|
| Binary STL: size = 84 + 50·n, triangle count, vertex coordinates, bounds, outward stored normals | float32: 1e-6 m (half ulp at 8 m = 4.8e-7) | pass |
| OBJ: vertex/face counts, coordinates, faces (grouped per component), group triangle counts | 9 significant digits: 5e-8 m | pass |
| GLB: magic/version/length, chunk order/types/4-byte alignment/padding, asset version 2.0, POSITION min/max exact, indices in range, unit normals, triangle count = mesh, component set, bounds, all corners are mesh vertices, marker translations, root matrix = documented map (nose → +Z, up → +Y, starboard → −X, det +1) | float32 1e-6 m | pass |
| JSON payload: frame/units stated, `to_three_js` matrix, per-component base64 decode, counts, index ranges, `mesh_sha256`, payload hash stable | exact | pass |

## Graph nodes (`tests/test_geometry_nodes.py`)
`geometry.mesh` and `geometry.properties` run, record provenance `analytical`, units per
output pointer, mesh and payload hashes equal to a direct build; an edit outside the read
slices (pilot mass) leaves both cached; a tailplane chord edit re-executes both. Pass.

## STEP (`tests/test_geometry_cad.py`, optional `cad` extra)
| Check | Reference | Tolerance | Result |
|---|---|---|---|
| Cylinder r = 0.5, L = 2 → STEP → read back → volume (adaptive integration, eps 1e-9) | πr²L | rel 1e-4 (cubic spline through 32 points, ~1e-5) | rel. err −4.13e-06 |
| Rectangular NACA 0012 wing b = 3 → STEP → volume | A·b, A = 0.08221 closed form | rel 1e-4 | rel. err 1.73e-06 |
| Fixture aircraft: 4 valid solids (`BRepCheck_Analyzer`), STEP read back with 4 solids, metre units in the file | — | exact | pass |
| `write_step` without OCP raises `CadUnavailableError` | — | — | pass |

Observation during development: OCP's default `BRepGProp.VolumeProperties` (fixed-order Gauss)
under-integrated B-spline faces with many knots by ≈ 20 %; the adaptive overload (eps) gives
the values above. Consumers computing B-rep mass properties must use the eps overload.

## Fixes after independent verification (D1–D5; `validation/reports/geometry-verification.md`)
Measured 2026-12-10 on the same platform (`tests/test_geometry_orientation.py`,
`tests/test_geometry_numerical_error.py`; the verifier's tests now run without xfail).

| Check | Reference | Tolerance | Result |
|---|---|---|---|
| D1: single surface toward −y vs toward +y (7 configurations: planar, 7° dihedral, −15° anhedral, 60° cant, 89°, gull kink, winglet; NACA 2412, twist +5/−2/+1°, flap) — vertex sets, triangle sets, per-component patches, LE/TE/hinge lines | exact mirror image (y → −y) | 1e-12 m; keys on the 1e-9 m weld grid | pass (all 7) |
| D1: −y single surface vs port half of the symmetric surface (6 configurations, root off the plane) | same triangle set and LE/TE lines | 1e-12 m | pass |
| D1: positive twist, ±y, dihedral 0/7/−15/60°: `(r_LE − r_TE)·û₀` with û₀·ẑ > 0; camber toward +û₀ | `c sin θ` (exact frame) | 1e-12 m | pass |
| D1: vertical fins up and down: LE − TE along y for twist θ; mean y of a cambered fin | `−c sin θ` (û₀ = −ŷ) | 1e-12 m | pass |
| D1: C-shaped surface folding past vertical | watertight, Euler 2, volume > 0 | exact | pass |
| D2: empty geometry; body with only zero-area stations | `status = no_lofted_geometry`, bounds null, warning; properties node executes | exact | pass |
| D3: all-zero / zero-height bodies | warning, `degenerate`, not watertight, volume 0 | exact | pass |
| D4: rotor pitch-axis assumption | structured record in `geometry.mesh` components and glTF node extras | exact | pass |
| D5: Richardson estimate / exact error, NACA 0012 wing b = 4, n = 10, 20, 40, 80 (exact area by quadrature) | 1 | 0.05 | 0.9780, 1.0006, 1.0003, 1.0001 |
| D5: Richardson estimate / exact volume error, tapered offset bodies, ellipse and superellipse (1.5, 4, 8), K = 16, 32, 64 (exact `body_volume`) | 1 | 0.05 | 0.9887 – 1.0142 |
| D5: example aircraft, estimate / (Q(h) − Q(h/8))·64/63, areas and volumes of every component | 1 | 0.05 | 0.9842 – 1.0229 |
| D5: rectangle body (exact polygon) | error = round-off bound, > 0 and < 1e-10 relative | — | pass |
| D5: `numerical_error = "off"` | all errors null, method `unquantified` | exact | pass |

Disclosure: the 0.05 tolerance on the estimate/true-error ratio was set after an exploratory
run of the same quantities (ratios 0.978–1.014 analytic, ≤ 1.023 example aircraft); the a-priori
argument is that the two-level estimate is wrong by the relative size of the next term of the
error expansion, O(h), a few per cent at these resolutions. The estimate is not a bound.

Licence-tool change found during the `cad` review: vtk's licence text ("Neither name of …")
was fingerprinted as BSD-2-Clause; it is BSD-3-Clause. The audit diff before/after the
fingerprint change touched only vtk (and cadquery-ocp through its new override).

## `Mesh.topology` memory (#49; `tests/test_geometry_topology_memory.py`)
The per-call edge copies, two `np.unique` sorts and the (m, 3, 3) vertex gather were replaced by
one int64 key per directed edge, one in-place sort and one-byte run-start flags, processed in
blocks of 8192 triangles (`docs/modules/geometry.md`, Properties). Tolerances fixed before the
first run: reports equal exactly (integers); traced peak ≤ 60 B per triangle on a
400 000-triangle torus (derivation in the test's module docstring).

| Check | Reference | Result |
|---|---|---|
| Equivalence, in-repo | Counter-of-tuples reference, 150 adversarial meshes × 4 masks × blocks 1/3/7/8192 | identical |
| Equivalence, development fuzz (not committed) | previous implementation (main 4c52b6f) and the Counter reference; 6000 seeded meshes (tori, random soups; flipped, duplicated, index- and area-degenerate triangles, second components, unreferenced vertices, non-manifold fans, int32 indices) × 4 masks (none, empty, random boolean, integer with repeats) × blocks 1/2/3/7/8192 | 120 000 comparisons identical |
| Equivalence on every mesh the geometry/import tests build | previous implementation, asserted inside each `Mesh.topology` call (pytest plugin over the 49 `tests/` files that mention topology, build_mesh or reference import) | 1924 calls identical; 1568 tests passed, 1 failed: the superseded cost-claim verifier, see below |
| Existing RC8 pair-based reference | `tests/test_geometry_recheck_fixes.py` | passes |
| Peak memory test (400 000-triangle torus) | ≤ 60 B per triangle | 34.4 B (previous implementation: 357.0 B, fails) |

Measured peak memory of one call (macOS arm64, NumPy 2.5.5; fresh process per figure; tracemalloc
peak and `ru_maxrss` rise), B per triangle, previous → new. Tori share vertices (n ≈ m/2),
soups have 3 distinct vertices per triangle (n = 3m).

| Mesh | triangles | tracemalloc | RSS rise |
|---|---|---|---|
| torus | 99 904 | 357.1 → 41.7 | 444.3 → 38.5 |
| torus | 399 618 | 357.0 → 34.3 | 441.1 → 36.9 |
| torus | 1 598 472 | 357.0 → 33.1 | 477.1 → 34.5 |
| torus | 3 197 920 | 357.0 → 33.1 | 443.6 → 34.7 |
| soup | 100 000 | 369.1 → 44.2 | 586.5 → 51.3 |
| soup | 400 000 | 369.0 → 34.4 | 564.2 → 41.0 |
| soup | 1 600 000 | 369.0 → 33.2 | 567.6 → 34.5 |
| soup | 3 200 000 | 369.0 → 33.2 | 585.9 → 33.9 |

Wall time, interleaved previous/new calls, minimum of 9 each (host load average 28–31 on 18
cores), previous → new: torus 26.8 → 14.3 ms (0.1 M), 125.4 → 58.5 ms (0.4 M), 694.4 →
245.2 ms (1.6 M), 1643.2 → 500.2 ms (3.2 M); soup 71.7 → 17.8 ms, 541.6 → 76.9 ms,
2372.6 → 328.0 ms, 4827.3 → 603.7 ms.

End to end (peak RSS rise of `import_reference` on generated OBJ files), B per triangle: face-heavy
(1000 vertices) 0.4 M triangles 489 → 293, 1.4 M 503 → 289; torus 0.2 M 698 → 486, 0.6 M
686 → 471, 1.4 M 610 → 460. The remaining peak is in `Mesh.area`, `Mesh.volume` and
`mesh_inertia` (traced peaks above their start, 1.4 M-triangle torus: 267, 203 and 203 MiB;
`Mesh.topology` 476.7 → 44.7 MiB).

Verifier conflict: `tests/verify_geometry_import_r3_safety.py::test_r3_b3_per_triangle_cost_claim`
pre-registered 0.4–0.9 KB per triangle for the old "≈ 0.6 KB" claim; after #49 its 1 MB glTF
case measures 338 B. The body is unchanged and marked strict xfail; the replacement
`test_r3_b3_per_triangle_cost_claim_after_49` checks the new documented 0.3–0.5 KB claim (band
not pre-registered for that case: 338 B was known when it was written).

## Limitations and open items
- `Mesh.area`, `Mesh.volume` and `aeroforge.io.reference.mesh_inertia` gather (m, 3, 3) vertex
  coordinates and now set the import peak (about 150–200 B per triangle above the live mesh);
  see the #49 PR follow-ups. Blocking `volume` changes its summation order, so it cannot stay
  bit-identical.
- Independently verified (`validation/reports/geometry-verification.md`); defects D1–D5 fixed
  as listed above. Status per component: see §7 of that report and its resolution section.
- No benchmark against an external lofting tool (OpenVSP/AeroSandbox meshes) yet; checks are
  analytic and convergence-based.
- Gross wetted areas (no intersection trimming); see `docs/modules/geometry.md` for all
  modelling assumptions (rotor pitch axis at c/4, zero-tilt drawing, LE of imported data).
- The `cad` extra is accepted with conditions (`licenses/policy.toml`, overrides
  `cadquery-ocp` and `vtk`, pinned to 8.0.1.1.0 and 9.6.2); obligations for any bundled
  distribution are in `docs/licensing-compliance.md` §9.
