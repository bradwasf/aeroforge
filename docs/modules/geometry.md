# Module: `aeroforge.geometry` — airfoils, lofting, mesh properties, export

Status: **implemented** (unit, analytic and convergence tests pass; not yet independently
reviewed). Provenance class of all outputs: `analytical`.

## Public API
| Entry point | Purpose |
|---|---|
| `naca4(code, stations, closed_te=)`, `naca5(...)`, `naca(...)` | NACA 4-digit / 5-digit (simple mean line) sections at given chordwise stations |
| `naca_thickness`, `naca4_camber`, `naca5_camber`, `NACA5_SIMPLE_MEAN_LINES` | defining equations and Table I constants |
| `cosine_stations(n, insert=)` | `x = (1 − cos(πi/n))/2` plus inserted stations (hinge lines) |
| `parse_dat`, `read_dat` | strict Selig and Lednicer `.dat` parsing (→ Selig order); thin wrappers over `aeroforge.airfoil.parse_text`. Robust import of all formats with diagnostics: `aeroforge.airfoil.import_airfoil` ([airfoil-import.md](airfoil-import.md)) |
| `normalize_coordinates(coords, le="sample"\|"spline")`, `validate_coordinates`, `sample_coordinates` | normalisation (LE (0,0), TE midpoint (1,0)), validation, spline resampling |
| `airfoil_properties` | max thickness/camber and locations, area, TE gap |
| `MeshSettings`, `build_mesh(aircraft)`, `build_geometry_mesh(geometry, airfoils)` | loft the canonical model into a `Mesh` |
| `Mesh` | vertices (m, structural frame), triangles (CCW outward), per-triangle component index, `components`, `markers`, `lines`, `sections`; `area`, `volume`, `projected_area`, `topology`, `face_normals`, `vertex_normals`, `sha256` |
| `component_properties`, `planform_checks` | wetted area, volume, watertightness; planform vs `aeroforge.model.derived` |
| `stl_bytes`, `obj_text`, `glb_bytes`, `mesh_payload`, `export_mesh`, `export_geometry` | writers (NumPy only) and the on-demand export operation |
| `GeometryMeshNode` (`geometry.mesh`), `GeometryPropertiesNode` (`geometry.properties`) | graph nodes |
| `aeroforge.geometry.cad`: `cad_available`, `build_solids`, `write_step` | optional B-rep/STEP (`cad` component or extra) |

## Airfoils
Coordinates are chord-normalised, LE at (0, 0), TE midpoint at (1, 0), `y` up on the upper
surface. Equations transcribed from scanned primary sources (see `SOURCES.md`):

- **Thickness** [NACA-R460, p. 4]:
  `±y_t = (t/0.20)(0.29690√x − 0.12600x − 0.35160x² + 0.28430x³ − 0.10150x⁴)`.
  The report states the conditions it satisfies *approximately* (20 % section): maximum
  ordinate 0.1 at x = 0.3 with dy/dx = 0; y(1) = 0.002; dy/dx(1) = −0.234; y(0.1) = 0.078.
  Because the coefficients are rounded, the polynomial's maximum is at x* = 0.299828 and
  2·y_t(x*) = 1.000288 t (measured, see the validation report). LE radius `1.10 t²` (p. 5).
- **Four-digit mean line** [NACA-R460, p. 5]: `y_c = m/p²(2px − x²)` for `x ≤ p`,
  `y_c = m/(1−p)²[(1 − 2p) + 2px − x²]` for `x ≥ p` (continuous slope, curvature jump at p).
- **Five-digit simple mean line** [NACA-R537, p. 521]: `y_c = (k₁/6)[x³ − 3mx² + m²(3−m)x]`
  for `0 ≤ x ≤ m`, `y_c = (k₁/6)m³(1 − x)` for `m ≤ x ≤ 1`, with (m, k₁) from Table I
  (210: 0.0580/361.4; 220: 0.1260/51.64; 230: 0.2025/15.957; 240: 0.2900/6.643;
  250: 0.3910/3.230). Designation `LPQTT`: design C_l = 0.15·L, camber scaled by L/2
  relative to the 2P0 line [NACA-R824, p. 5]; P ∈ 1..5 → p = P/20. Reflexed lines (Q = 1)
  raise `AirfoilError`.
- **Combination** [NACA-R460 p. 5; NACA-R824 eqs. (1)–(4)]: thickness laid off normal to
  the mean line, `x_U = x − y_t sin θ`, `y_U = y_c + y_t cos θ`, `x_L = x + y_t sin θ`,
  `y_L = y_c − y_t cos θ`, `θ = atan(dy_c/dx)`.
- **Closed TE option** (`closed_te=True`): `y_t(x) − x·y_t(1)`. This is an **AeroForge
  construction, not a NACA definition** (the NACA trailing edge is open, gap
  `2·y_t(1) = 0.0021·t/0.1`).
- **.dat import**: Selig (name line, then TE upper → LE → TE lower) and Lednicer (name line,
  `N_upper. N_lower.` line, upper block LE → TE, lower block LE → TE) are detected
  automatically. Errors: non-numeric rows, count mismatch, < 5 points, non-finite values.
  Since T22-06 the parser is `aeroforge.airfoil.parse_text(strict=True)`; behaviour and
  errors (`AirfoilError`) are unchanged. Other formats, repairs, diagnostics, limits for
  untrusted files and the spline normaliser: `aeroforge.airfoil.import_airfoil`
  ([airfoil-import.md](airfoil-import.md)).
- **Normalisation**: LE = input point farthest from the TE midpoint; translate, rotate and
  scale so the LE is (0,0) and the TE midpoint (1,0). With discrete data the LE is the
  nearest sample, not the true curve point (limitation). `le="spline"` uses the true LE of
  the arc-length spline (XFOIL `LEFIND` definition, `aeroforge.airfoil.normalise`); the
  default stays `"sample"` so existing lofts and their verified results are unchanged.
- **Validation**: duplicates, LE not interior, surfaces non-monotonic in x (beyond the nose
  region x < 0.05), upper below lower (negative thickness) raise; TE gap > 2 % and x outside
  [0, 1] warn.
- **Resampling**: each surface is a cubic spline in cumulative chord length; stations are
  located by Newton iteration on x(s) = x_target.
- **Properties**: thickness and camber measured perpendicular to the chord at equal x
  (`t = y_U − y_L`, `camber = (y_U + y_L)/2`) on a 4000-interval cosine resampling with
  parabolic refinement of the maxima; area by the shoelace formula on the given points (TE
  closed by a straight segment). For NACA cambered sections these vertical measures differ
  slightly from the defining parameters (thickness is applied normal to the mean line).
- **Reference data: the defining equations are the reference.** Two published tables disagree
  with their own equations; these are source findings, not code defects, and the verifier's
  strict-xfail checks against the tables stay on record:
  - **R-1** — [NACA-R460] Fig. 1 (basic 20 % ordinates) prints 5.925 % at x = 0.05; the
    report's equation gives 5.92447 % (rounds to 5.924), a last-digit error in the 1933 table
    (|d| = 5.24e-6 c > the 5e-6 half-unit tolerance; every other station agrees to ≤ 4.96e-6).
    `tests/verify_geometry_airfoil.py::test_t1_r460_fig1_basic_ordinates`.
  - **R-2** — [NACA-R824] supplementary ordinate tables deviate from the defining equations by
    up to 1.84e-4 c (NACA 2412, lower surface, x = 0.60) and 2.99e-4 c (NACA 23012, lower
    surface, x = 0.0125); the library reproduces the equations to ≤ 1.2e-7 c (interpolation).
    `tests/verify_geometry_airfoil.py::test_t3_r824_published_ordinates`.

## Lofting (structural frame, metres)
**Lifting surfaces.** Chord, LE point, twist and airfoil ordinates vary linearly in the y–z
arc-length coordinate η between model sections (the model's convention). Each panel (between
two model sections) is lofted in its own frame: every section of the panel lies in the plane
spanned by x̂ and the section up vector `û₀ = σ (x̂ × ŝ)`, where ŝ is the panel's y–z
direction, root → tip, and σ = ±1 is fixed once per surface so that "up" does **not** depend
on the sign of the span direction:

- σ = sign(ŝ_y) of the first panel that is not vertical (|ŝ_y| > 1e-12). Then `û₀` has a
  positive z component on that panel for dihedral, anhedral and canted (V-tail) panels,
  whether the surface is defined toward +y or −y. A single surface defined toward −y is
  therefore the exact mirror image of the same surface defined toward +y, and equal to the
  port half of the corresponding symmetric surface (`tests/test_geometry_orientation.py`).
- If every panel is vertical (fins), σ = sign(ŝ_z), giving `û₀ = −ŷ`: the airfoil's upper
  side faces port for a fin pointing up or down (a convention; a vertical surface has no
  intrinsic "up").
- σ is constant along a surface, so a surface that folds past the vertical (winglet, C-wing)
  keeps a continuous section orientation instead of flipping its rings.

Twist θ (model: "positive leading edge up, about the section's local spanwise axis") rotates
the section about σŝ through the LE, so positive twist moves the LE toward `û₀`:
`ĉ = cos θ x̂ − sin θ û₀`, `û = sin θ x̂ + cos θ û₀`, point `r = r_LE + c(X ĉ + Y û)`, and
`(r_LE − r_TE)·û₀ = c sin θ`. Before the fix of verification defect D1, σ was implicitly +1, which built −y-defined single surfaces upside
down (camber down; positive twist lowered the LE). Symmetric surfaces are
mirrored about y = 0; if the root LE is on y = 0 the halves form one closed shell (otherwise
two shells, each with a root cap). The mirrored half uses the mirrored quad diagonal so the
triangulation itself is mirror-symmetric. Tips are closed by planar caps; an open TE is
closed by a TE-base strip.

**Joints: mitre trim (kinks and the symmetric root).** Where two panels meet — an interior
model section (kink), or the root of a symmetric surface whose root LE lies on y = 0 and whose
first panel runs toward +y (the joint with the mirrored half) — the panels are cut by the
**mitre plane** through the section LE: its normal is the normalised bisector of the two
panels' y–z directions (ŷ at the symmetric root). Each chordwise point's spanwise curve
(generator) is cut where it crosses the plane, found by Newton's method on the exact loft
formula (extended beyond the panel end for points on the outside of the bend); station points
beyond the plane are moved to the crossing. So the inside of the bend is cut back and the
outside extended, the panels meet in the plane without overlapping, and the surface is
continuous and **piecewise smooth with the joints always at loft stations** — the property the
Richardson estimate relies on. Properties of the construction:

- For panels whose sections do not change along the span (constant chord and twist, no
  sweep), it is the exact mitre of two prisms: a surface point at section offset `b` along
  `û₀` gets the spanwise length `L − σ b tan(κ/2)` on each side (κ: signed turn from the
  inboard to the outboard panel about +x̂; at the symmetric root κ/2 = the dihedral Γ). The
  joint section is the panel section with its û₀ offsets stretched by `1/cos(κ/2)` and laid
  along û₀ of the bisector (`M`). Mesh area and volume equal the closed-form mitre formulas to
  7e-16 (`tests/test_geometry_kinks.py`, 56 cases: both kink directions, σ = ±1, fold-over,
  vertical first panel, symmetric V, cambered and twisted sections).
- With taper, sweep or varying twist, the two panels' cuts C₁ and C₂ differ slightly; the
  gap between them is closed by a planar **step face** in the mitre plane. The step face is
  the exposed part of the plane, `D₁ △ D₂` (D₁, D₂: the regions bounded by C₁ and C₂, closed
  by the TE base), computed as a polygon boolean of the two ring polygons and triangulated
  (`step_face.py`, verification R4-G2): the arrangement of both outlines (crossings and
  touching points inserted, points within 4 nm merged), its faces by a half-edge walk, each
  face classified from the orientation of its own boundary edges, and the faces inside exactly
  one outline ear-clipped. The skin edges carrying a crossing are split there, so the shell
  stays watertight; the face is oriented as the ruled strip C₁ → C₂ it replaces, so the
  enclosed volume is unchanged (to 4e-16 relative on the verifier's 33 cases; ≤ 8e-12 where
  outline points within 4 nm are merged). The strip covered `D₁ ∩ D₂` as well and could fold:
  on the verifier's 150° kink (A4) it was 0.063 m² (0.6 % of the wetted area, 42× the reported
  error) above the exposed 0.2808305 m². The computed face is checked (the faces inside each
  outline add up to its area, each face's triangles to the face, no two arrangement edges
  cross, the arrangement is connected); if a check fails, the strip is kept, a warning is
  given, and the wing is tagged `mitre_step_fallback` with an `unquantified` area error (never
  seen on 1 018 + 4 246-joint random sweeps, §14). Control-surface labels: a step triangle
  belongs to a control surface when all three of its points do (ring points carry the labels
  of their two quads). The CAD export builds the same exposed face (verification R5-G3; see
  STEP below).
- **Whole-wing validity** (verification R4-G1). The joint checks below see only adjacent
  panels, so after lofting every wing is checked for transversal intersections between
  triangles that share no vertex (`mesh.self_intersections`: uniform grid of cells twice the
  median triangle size, box overlap, plane-side rejection, then edge–triangle tests with a
  1e-9 × size margin; coplanar contact is not an intersection). A wing that intersects itself
  (a panel passing through a non-adjacent one, or through the mirrored half) is warned ("the
  surface intersects itself"), tagged `self_intersecting` (number of crossing triangle pairs)
  and built as an open shell: no volume, no numerical error, excluded from the total wetted
  area. Measured against the verifier's brute-force edge–triangle test on 1 402 high-camber
  wings with valid joints (NACA 6–9 % camber, kinks to ±170°): 19 self-intersecting wings,
  all flagged, no false positive.
- **Mirror plane** (verification R5-G1). The port half of a symmetric wing is the exact
  mirror image (y → −y) of the starboard half S, so a triangle that dips below y = 0 and its
  own mirror image meet only on y = 0, edge on edge: the triangle test cannot see that the
  halves overlap. The criterion is exact instead: if S lies in y ≥ 0, S ∩ mirror(S) lies in
  y = 0 (contact, not a crossing); if a point of S has y < 0, the starboard solid reaches into
  the port one and they overlap with positive volume. Since y is linear on each triangle, its
  minimum over S is attained at a vertex (the ring points and the step-face points; no edge or
  face can dip lower), so the test is `min y < −ε` over those vertices, with
  ε = 64 u · scale (u = 2⁻⁵³, scale ≥ 1 m the largest ring coordinate) the bound on the
  round-off of a computed vertex `y` derived in `loft.mirror_tolerance` (≤ 10 rounded
  operations on magnitudes ≤ 3 × scale, factor 2). The root ring of a surface rooted on y = 0
  is set to y = 0 exactly. Such a wing is tagged `self_intersecting` and
  `mirror_plane_overlap` (the depth, m) and treated as above. The verifier's symmetric family:
  76 wings judged, 12 overlapping, all 12 flagged, no false flag (`tests/test_geometry_round5.py`).
- **No prefilter.** Skipping the triangle test when no two non-adjacent panels have
  overlapping boxes is not sound: a single panel whose twist changes by about 70° or more
  within one spanwise slab intersects itself (the exact oracle confirms every pair, e.g. 545
  pairs for 9405 → 6440 with −137.5° over one slab); no cheap certificate that a panel is
  embedded was found, so every wing is checked in full. The check's verdict is memoised by
  the SHA-256 of the triangles' vertex ids and coordinates (`mesh.checked_self_intersections`,
  64 entries), so `geometry.properties` reuses the verdict on the base mesh that
  `geometry.mesh` already checked; a verdict cannot go stale because any change of geometry,
  settings or triangulation changes the key.
- The LE, TE and hinge lines carry, at a joint, the mitre section `M` (the section's own
  definition). Its TE and hinge points are within (sweep × trim length) of the mesh's cut
  points; the LE point is exact.
- **Stations follow the trim** (verification R3-G2). Each generator's spanwise stations are
  spread over its own trimmed range `[a_i, b_i]` by a piecewise-linear map of the nominal
  stations that keeps the ends and the control-surface limits, so the extension beyond a panel
  end is subdivided with the panel and the loft converges to the documented surface under
  refinement. (Before, the extension was one segment at every resolution, and fine-mesh
  estimates drifted, e.g. ratio 0.67 at 320/32 on the verifier's short twisted panel.)
  Generators with `[a_i, b_i] = [0, 1]` are not remapped: wings whose joints need no trim
  beyond round-off were bit-identical to the loft before the remap (measured: same
  `Mesh.sha256`, rings and lines for a rectangular, a symmetric rectangular, a symmetric
  trapezoid and a tapered, twisted straight wing, at 40/4 and 12/3; a collinear crank with
  dihedral, whose crossings fall at u = 1 ± round-off, differs by 2.2e-16 m).
- **Crossing and validity checks** (verification R3-G1). Each crossing is found by a scan of
  one panel length from the panel end followed by safeguarded Newton iterated to round-off;
  a crossing whose residual `|(r − o)·n|` exceeds `1e-12 ×` the wing size is "not converged",
  and a generator with no sign change within one panel length "does not reach the joint
  plane". The trimmed panel must also pass, per joint end: the two ends' trims do not
  overlap; the chord extended to the plane is > 0; the extrapolated section does not invert;
  each generator crosses outward (not tangentially or inward); and no generator crosses the
  plane a second time inside the trimmed range, which is **certified** by an interval bound
  on the curvature of `g(u) = (r(u) − o)·n` (exact bound of the loft formula's second
  derivative; intervals are bisected until the bound proves no second root or a sign change
  is found). The trimmed rings are finally checked to lie on the plane (residual) and not
  beyond it. A joint failing any check is **invalid**: it is left untrimmed and warned
  ("the mitre at section k is invalid: <reason>"), and the wing is tagged `mitre_invalid`
  and built as an open (`closed = false`) shell, so it reports no volume and no numerical
  error, whatever its topology. Measured on a seeded random search (validity judged
  independently of these checks — verifier ring checks, watertightness, and a dense
  4097-point check of every trimmed generator against the verifier's oracle panel): no
  invalid shell reports an estimate, out of 2 000 extreme models (twist changes up to ±90°,
  3–10× inverse taper, panels down to 0.05 chord) and 1 600 realistic ones
  (validation/reports/geometry-verification.md §12).
- A trim longer than half a panel (thick section on a short panel after a sharp kink) that
  passes the checks is warned ("the mitre at section k trims a panel by …"), tagged
  `mitre_fold_risk`, and the numerical error of that wing is reported as `unquantified`.
- A trim that reaches a control-surface limit (`eta_start`/`eta_end` inside the trimmed range
  of some generator) drops that limit as a mesh station on that panel (warned, tagged
  `mitre_cs_limit`); the numerical error is `unquantified`, because the surface patch
  boundary is no longer a station at every level.
- The LE, TE and hinge lines at plain stations use the model section (the nominal ring), not
  the remapped skin ring, so their orientation and position follow the model.
- Before this change (verification RC3), the joint section lay in the bisector plane
  unstretched while the neighbouring stations used the panel frames. With twist the TE stepped
  by `2 c sin θ sin(κ/2)` within one spanwise step, and without twist the inside folded once
  `h < t c tan(κ/2)`. The wetted area did not converge under spanwise refinement (80° winglet:
  22.951 → 23.021 m² for 50 → 800 subdivisions), and the Richardson estimate was ≥ 5.4× too
  small (RC2).
- Effect on existing models (compared with the previous loft): wings without kinks whose
  root is not a symmetric root on y = 0, and symmetric roots on y = 0 without dihedral, give
  bit-identical vertices and triangles (their line points differed by ≤ 9e-16 m in r3;
  since the R3 fix they again come from the model sections). A symmetric root on y = 0 with dihedral Γ now has its
  section stretched by `1/cos Γ` in z (+0.75 % of the root thickness at 7°), the cut of the
  two halves by y = 0. The example aircraft's vertices move by ≤ 1.1e-4 m.

**Control surfaces.** The hinge station `x/c = 1 − chord_fraction` is inserted in the
chordwise stations and `eta_start`, `eta_end` in the spanwise stations; skin quads aft of the
hinge within the span range (plus the TE base) form a separate component
`<wing>.<surface>[.starboard|.port]` with `parent = <wing>`. Hinge lines (`Polyline`,
kind `hinge_line`) run through the midpoint of the upper and lower points at the hinge station.
For cambered NACA sections the hinge station is the mean-line abscissa (surface x differs by
`y_t sin θ`). Overlapping control surfaces: the first keeps the overlap (warning).

**Bodies.** Linear loft of centre, width and height between stations (with optional
`body_subdivisions`); sections `(y, z) = centre + (w/2·U(φ), h/2·V(φ))`, `φ_k = 2πk/K`, with
ellipse `(cos, sin)`, superellipse `sgn·|·|^{2/n}`, rectangle `(cos, sin)/max(|cos|, |sin|)`
(K ≡ 0 mod 8 places the corners exactly). Zero-size stations collapse to apex points (vertex
welding at 1e-9 m and removal of degenerate triangles); end stations are closed by planar fans.
A body none of whose **segments** encloses volume (every segment has zero width at both ends or
zero height at both ends; `w` and `h` are linear, so `w·h ≡ 0` on a segment exactly then) is
degenerate: it becomes an
empty component with `closed = False` and `tags.degenerate = True`, plus the mesh warning
"body <id>: degenerate, not lofted (…)"; it is never reported watertight (an empty triangle
set is not watertight), and its volume is reported as exactly 0. The test is per segment, not
per station: a body from a vertical knife edge (`w = 0`) to a horizontal one (`h = 0`) has
zero-area stations but encloses `∫ w h π/4 dx` (π/12 m³ for the 2 m example in the tests) and is
lofted watertight (RC4).

**Rotors.** With blade `stations` and an airfoil, every blade is lofted like a wing along
`ê_r`; chord direction at zero pitch opposite to the blade motion `sense·(â × ê_r)`; positive
pitch moves the LE toward `+spin_axis`; **pitch axis at the quarter chord** (AeroForge
assumption — the model has no pitch-axis field). The assumption is carried as a structured
record `ROTOR_PITCH_AXIS_ASSUMPTION` (`id = geometry.rotor.pitch_axis_quarter_chord`,
`parameter = pitch_axis_x_over_c`, `value = 0.25`, `unit = "1"`, `statement`) in
`Component.tags["assumptions"]`, in the `geometry.mesh` result
(`components[*].assumptions`) and in the glTF node `extras.assumptions`. Blade 0 lies along the projection of +z on
the disk plane (+x when |spin_axis·z| ≥ 0.9). Rotors given by `solidity` only, or without an
airfoil, become a **flagged disk** component (`representation = "disk"`, `closed = False`,
`tags.reason`, a mesh warning), excluded from volumes and from `total_wetted_area`. Tilt
rotors are drawn at tilt angle 0. Each rotor also gets a `rotor_hub` marker.

**Landing gear** contact points become `gear_contact` markers.

Components are emitted in sorted order (wings, bodies, rotors), so `Mesh.sha256()` depends
only on the model slices and the settings (on one platform's floating-point library; libm
`sin/cos` may differ in the last bit across platforms).

## Properties
- Wetted area: sum of triangle areas of a component and its patches — gross area of its own
  shell; intersections with other components (wing–body junction) are **not** removed.
- Volume: `V = (1/6) Σ v₀·(v₁ × v₂)` (divergence theorem), computed only for components that
  pass the topology check (every edge shared by exactly two triangles, consistent
  orientation, no degenerate triangles). Euler characteristic V − E + F is reported (2 per
  closed genus-0 shell).
- Topology check (`Mesh.topology`, #49): each directed edge `(a, b)` is one int64 key
  `2 (min(a, b)·n + max(a, b)) + [a > b]` (n vertices); one in-place sort makes equal edges
  consecutive runs, counted with one-byte run-start flags (undirected run of length 1 →
  boundary, > 2 → non-manifold; directed run > 1 → inconsistent orientation). Memory is about
  33 B per selected triangle plus 1 B per vertex and fixed block temporaries (was about
  360 B); 0.4 M-triangle peak is pinned at ≤ 60 B per triangle by
  `tests/test_geometry_topology_memory.py`. Limits: at most `MAX_TOPOLOGY_VERTICES` = 2³¹
  vertices (the keys must fit in int64), otherwise `MeshTopologyLimitError` (a
  `ValueError`); a selected triangle with a vertex index outside `[0, n)` raises `IndexError`
  (negative indices used to be accepted silently with meaningless counts).
- Planform: model `span`, `planform_area`, `mean_aerodynamic_chord`, `aspect_ratio` next to
  the span measured on the lofted LE line and the area of the ruled LE–TE surface (equal to
  round-off for untwisted wings). Bodies also report `aeroforge.model.body_volume` (exact
  linear-loft volume); for circular sections the mesh volume equals it times
  `K sin(2π/K)/(2π)` exactly. `geometry.properties` flags a body whose mesh volume differs
  from the analytic loft volume by more than 5 %.
- **Numerical error (D-015 §3a).** Every area and volume carries an estimate of its
  discretisation error by two-level Richardson extrapolation. The loft converges as
  `Q(h) = Q* + C h^p + O(h^{p+1})` with formal order p = 2 (piecewise-linear interpolation of a
  smooth surface; measured 2.000 for wing wetted area and 1.998 for body volume). A second mesh
  is lofted with every resolution count doubled (`refined_settings`: airfoil intervals,
  spanwise and body subdivisions, body and disk segments, blade subdivisions); with r = 2,
  `Q(h) − Q* ≈ (Q(h) − Q(h/2))·r^p/(r^p − 1) = 4/3 (Q(h) − Q(h/2))`. The reported magnitude
  is `|that| + N ε Σ|terms|` (floating-point summation bound; N triangles, ε = 2.2e-16), so it
  is never 0 for a non-empty component. The Richardson-extrapolated value is reported too.
  Measured accuracy of the estimate (ratio estimate / true error, `tests/test_geometry_numerical_error.py`):
  0.978–1.0006 for a NACA 0012 wing (n = 10…80, exact area by quadrature), 0.988–1.014 for
  ellipse and superellipse (exponent 1.5, 4, 8) bodies at K = 16…64 (exact `body_volume`),
  0.984–1.023 for the example aircraft (vs an h/8 mesh, whose own error is 1/64 of h's).
  At default settings the example aircraft's estimated relative errors are 1.5e-4–2.9e-3
  (wetted area) and 4.7e-4–6.5e-3 (volume; fuselage 0.65 %, matching the verifier's 0.64 %).
  **Piecewise-smooth geometry.** The expansion needs a smooth integrand inside every
  refinement cell. Kinks never lie inside a cell: wing sections (kinks, the symmetric root)
  are loft stations at every resolution, and each panel's trimmed surface is smooth (mitre
  trim above). Body stations are always rings, and rectangle corners and the airfoil LE/TE
  are always mesh points. So the estimate holds per smooth piece. Measured on kinked wings
  (`tests/test_geometry_kinks.py`; validation/reports/geometry-verification.md §10):
  ratio 1.0002–1.0003 (area) and 0.9999 (volume) against the analytic limit (prismatic
  NACA 2412, 80° kink and symmetric 35° V with a kink, observed order 2.000), and
  0.990–1.000 (area) and 0.995–0.998 (volume) on the verifier's tapered, swept 80° winglet
  and 36° kink with −28.6° twist (before the RC2/RC3 fix: ≤ 0.19 and 0.04).
  It is an estimate, not a bound: it assumes the asymptotic O(h²) range.
  **Asymptotic-range check (verification R3-G2).** `geometry.properties` also lofts a coarse
  mesh (`coarsened_settings`: airfoil intervals, spanwise and blade subdivisions halved) and
  reports a lifting surface's or rotor blade's estimate only if the observed ratio
  `(Q(2h) − Q(h)) / (Q(h) − Q(h/2))` of its wetted area and of its volume lies in [3, 5]
  (4 in theory); otherwise it is `unquantified: not in the asymptotic range (…)`. If a count
  the component depends on is odd or at its minimum (so it cannot be halved: e.g.
  `airfoil_intervals` 4 or 41, `spanwise_subdivisions` 1 or 3), the estimate is
  `unquantified: asymptotic range not checked …`. Measured against the verifier's
  independent oracle (`tests/verify_geometry_r3_numerics.py`, documented surface) on its 32
  wing cases × `airfoil_intervals` ∈ {8, 20, 40, 80, 160, 320, 400} ×
  `spanwise_subdivisions` ∈ {2, 4, 8, 32, 100, 200} (2 688 area and volume estimates): every
  accepted estimate has ratio 0.983–1.042, except the area of the 150° kink, where the
  oracle's own step-face integral is 8.2e-7 relative too small (a dense polygon of the
  oracle's own crossing curves gives 0.3437269 m² against its 0.3437184 m²); against that
  corrected value its accepted ratios are 0.975–1.015 (§12). Without the check, ratios went
  down to 0.07 (`spanwise_subdivisions` = 1), 0.09 (`airfoil_intervals` = 4) and 0.67
  (320/2). At default settings all 64 estimates are accepted. Bodies are not checked: their
  volume ratio is 0.971–1.026 for `body_segments` 8…1024 at every `body_subdivisions`
  (bodies change only with `body_segments`). Rotor disks are not checked and were not
  measured in this round. `richardson_errors(mesh, props, fine)` without the coarse mesh
  (library use) gives the unchecked two-level estimate, labelled `two_level_unchecked`
  (`properties.TWO_LEVEL_UNCHECKED`), never `richardson` (R4-G4).
  **Unquantified** (null, with the reason; never 0): `numerical_error = "off"`; components
  without triangles (`unquantified: no triangles`) or missing from the refined or coarse
  mesh; a closed component that is not watertight; wings tagged `mitre_invalid`,
  `self_intersecting`, `mitre_fold_risk`, `mitre_cs_limit` or `mitre_step_fallback` on any of
  the three levels; lifting surfaces and
  blades outside the asymptotic range or whose counts cannot be halved (above).
  **Another level invalid** (verification R5-G2): when the base mesh is a valid shell but the
  refined (or coarse) one is not (a self-intersection the base resolution does not resolve),
  the row keeps the base mesh's area, volume and `watertight` (as `geometry.mesh` reports
  them, so the two nodes agree) and stays in `total_wetted_area`; its error is unquantified
  with the reason, and `geometry.properties` warns that the true surface may not be a valid
  shell. Only an invalid base mesh excludes a wing from the total (R4-G3).
  **Cost** (round 5; macOS arm64, 18 cores, host load average 7–9; 4 interleaved rounds, each
  figure the minimum of 9 `build_mesh` calls or 5 graph evaluations; ratios only, ranges over
  the rounds): the whole-wing self-intersection check is 69–72 % of `build_mesh` for the
  example aircraft at default settings (3.2–3.5 × the time without it), 79–80 % at 80/8 and
  body 64/2 (4.8–5.0 ×) and 64–68 % for A4 at 160/16 (2.8–3.1 ×). A graph evaluation
  (`geometry.mesh` + `geometry.properties`: base mesh, base again, refined, coarse) costs
  2.6–2.7 ×, 3.0–3.3 × and 2.6–2.7 × the time without the check; the verdict cache (above)
  saves 9–17 % of it by not re-checking the base mesh. The check stays on (the estimates
  depend on a valid shell) and no sound prefilter was found (above). The step face costs
  nothing on the example aircraft (no trimmed joint) and 8 ms (A4, 40/4) to 74 ms (A4,
  160/16; round 4). `numerical_error = "off"` skips the extra levels.

## Export
| Format | Content | Frame / units |
|---|---|---|
| STL (binary) | all triangles, face normals | structural, m (stated in the 80-byte header) |
| OBJ | shared `v`, one `g` per component, `f` 1-based; markers as comments | structural, m (comment) |
| glTF 2.0 `.glb` | root node `aircraft` with `matrix` = structural → glTF; one node + mesh per component (POSITION/NORMAL float32, uint32 indices, crease-split normals at 40°), one material per component kind; polylines as LINE_STRIP; markers as empty nodes with `translation` and `extras` | child coordinates structural m; root matrix maps to glTF (+Y up, +Z forward, −X right [GLTF2 §3.4]) |
| JSON payload (`aeroforge.mesh-payload/1`) | per component base64 float32 positions + uint32 indices, tags; markers; lines; warnings; `mesh_sha256` | structural m, `frame.to_three_js` column-major 4×4 |

**Y-up conversion.** `GLTF_FROM_STRUCTURAL = [[0, −1, 0], [0, 0, 1], [−1, 0, 0]]`:
`X_g = −y`, `Y_g = z`, `Z_g = −x` (nose → +Z = glTF "front", up → +Y, starboard → −X = glTF
"right"; det = +1). three.js uses the same axes, so the viewport applies the same matrix to
its root object.

**STEP (optional `cad` component; developers: `cad` extra).** Since issue #60 (owner decision of
2026-12-11), the desktop installer does not bundle cadquery-ocp and vtk. Under the T23 rule
"Never sacrifice engineering functionality or solver fidelity to reduce installer size", STEP
export stays available, one consented download away: `aeroforge components install cad`
installs the signed, SHA-256-verified component `cad` (docs/release/sizes.md §4). Without it,
`write_step` raises `CadUnavailableError`, a typed `aeroforge.optional.ComponentRequiredError`.
Its message and `offer()` name the feature, the component, its size and the install command, and
say that nothing is downloaded unless the user asks. `cad_available()` activates an installed
component from the local store, offline. In a source checkout, `uv sync --extra cad` still
provides OCP directly. Evaluation 2026-12-10: `cadquery-ocp` 8.0.1.1.0 has macOS
arm64 (and x86_64, manylinux, Windows) wheels for CPython 3.11–3.14; metadata licence
Apache-2.0 (bindings); it bundles OpenCASCADE and 77 other libraries without licence files
in the wheel, and hard-depends on `vtk` (BSD-3-Clause, also with bundled third-party
libraries). Licence status: **accepted with conditions**, pinned to cadquery-ocp 8.0.1.1.0 and
vtk 9.6.2 and to the reviewed wheels: macOS arm64 and x86_64 for both packages, plus Linux cp313
for vtk. The cadquery-ocp Linux and Windows wheels, and the vtk Windows wheel, bundle other
libraries and stay **needs-review**, so the licence audit fails on those platforms until they
are reviewed. Evidence and obligations for any bundled distribution are in
`docs/licensing-compliance.md` §9; installed size ≈ 237 MB
+ 591 MB. `cadquery` itself is not used (it adds numba, casadi, trame). Implementation: the
mesh loft rings (`Mesh.sections`) become section wires — airfoils: one interpolating B-spline
from upper TE through LE to lower TE plus a straight TE-base edge; smooth bodies: periodic
interpolating B-splines; rectangles: polygons; zero-size end stations: vertices — joined
with `BRepOffsetAPI_ThruSections` (solid, ruled) and written as AP214 in metres. At a trimmed
wing joint (`SectionSet.steps`) the step face is the exposed area D₁ △ D₂, as in the mesh
(verification R5-G3): the runs of rings between joints are lofted as open shells, the two end
rings get planar caps, the planar faces bounded by C₁ and C₂ are cut against each other in
the joint plane, and all faces are sewn (tolerance 1e-6 m) into one closed shell, which must
have no free edges and pass `BRepCheck_Analyzer`; otherwise a `CadStepFaceWarning` is given
and the ruled strip is used. Measured (adaptive `BRepGProp`): CAD step faces 0.2808308,
0.1011013, 0.0417370 m² on A4, A3, A9, against the exact exposed areas 0.2808305,
0.1011012, 0.0417371 m² (ruled strip before: 0.3447, 0.1166, 0.0461 m²); volumes equal the
strip solid's to 1e-10 relative; 30–40 ms per wing. **Invalid shells** (`self_intersecting`,
`mitre_invalid`; R5-G4) are not exported: `build_solids`, `write_step` and
`export_geometry(..., fmt="step")` raise `InvalidShellError` (a `CadError`) naming each shell
and why; with `allow_invalid=True` they export it and emit `InvalidShellExportWarning`.
Disks are not exported. Without OCP, `cad_available()` is False and `write_step` raises
`CadUnavailableError`; the STEP tests are skipped.

## Graph nodes
| Type | Reads | Needs | Produces |
|---|---|---|---|
| `geometry.mesh` v6 | `/geometry/wings`, `/geometry/bodies`, `/geometry/rotors`, `/geometry/landing_gear`, `/airfoils` | — | `status` (`ok` / `no_lofted_geometry`), `mesh_sha256`, `payload_sha256`, counts, bounds (m; null without vertices), per-component kind/parent/representation/triangle count/watertight/degenerate/`assumptions`, marker count, echoed `MeshSettings` |
| `geometry.properties` v6 (setting `numerical_error`: `richardson` default / `off`) | same | `mesh` | per-component wetted area (m²), volume (m³ or null), analytic body volume, watertightness, Euler characteristic, `numerical_error_method`, `wetted_area_numerical_error` (m²), `volume_numerical_error` (m³), Richardson-extrapolated area and volume; planform checks; total wetted area (lofted components with a valid shell; invalid ones listed in `total_wetted_area_excluded`) and its error (sum of component errors); result-level `numerical_error_method` = the weakest component's |

A valid model with no lofted geometry (empty geometry, only degenerate bodies, only rotor
disks) gives `status = "no_lofted_geometry"` and a node warning instead of an error;
`geometry.properties` then reports a total wetted area of 0 with an `unquantified` error.
Node versions were bumped to 2 with these output changes (and the D1 loft fix), and to 3 with
the mitre trim at joints, the per-segment degeneracy test and the `mitre_fold_risk`
unquantified case (re-check RC2–RC4), and to 4 with the station remap of trimmed panels,
invalid joints left open and the asymptotic-range check (R3-G1, R3-G2), and to 5 with the
exposed step face, the whole-wing self-intersection check and the consistent reporting of
invalid shells (R4-G1–G3), and to 6 with the mirror-plane overlap of symmetric wings and the
warning for an invalid finer level (R5-G1, R5-G2), so cached results of older versions are
not reused. An invalid
wing (an untrimmed joint or a self-intersecting surface) has `watertight = false` in both
nodes' rows, no volume, no error, and is left out of `total_wetted_area`.

The mesh is not stored in the result store; it is rebuilt deterministically from the model
and settings (`geometry.properties` rebuilds it and fails if the hash differs). Export is an
on-demand operation (`export_geometry`) returning an `ExportRecord` (path, format, mesh and
file hashes, settings, provenance `analytical`). Changing `/geometry/reference`,
`/geometry/datum` or any non-geometry section does not invalidate the nodes.

## Validity and limitations
- Geometry is exactly the model's linear loft only at the stations; between stations twist
  and airfoil blending are linear in the point coordinates (ruled quads, triangulated).
- No surface–surface intersection between components: wetted areas are gross; overlapping
  components are not trimmed; the mesh of a wing passes through the fuselage. (Panels of the
  same wing are trimmed at their joints, see above.)
- Body sections are normal to x; inclined or cambered bodies are represented by moving
  centres only.
- Rotor blades are drawn at zero collective, zero tilt, no coning/lag/flap; pitch axis at
  c/4 is an assumption. Solidity-only rotors are disks (flagged).
- LE of coordinates lofted by this module is the farthest sample (`normalize_coordinates`
  default); the airfoil importer and `le="spline"` use the spline LE. 5-digit reflexed lines
  not implemented.
- Triangulated quads of non-planar strips: volumes and areas carry O(h²) discretisation
  error (measured second-order convergence, see `validation/reports/geometry.md`), reported
  per component by the Richardson estimate above.
- `Mesh.sha256` is bit-level: identical on one platform, not guaranteed across libm versions.
