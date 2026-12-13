# Module: `aeroforge.analyses.structures` — preliminary wing-box sizing

Preliminary (conceptual-design) structural sizing of a wing box. The spanwise lift distribution
from a span-loading aero solver, together with the inertia relief, gives the shear, bending
moment and torque along a cantilever beam. A thin-walled single-cell box is then sized for
direct stress (spar caps) and shear flow (covers and webs). The module reports tip deflection,
twist and box mass.

```
analyses/structures/
  section.py    thin-walled single-cell polygon section (CellSection): bending, shear flow,
                shear centre, Bredt–Batho torsion, shear flexibility
  beam.py       cantilever integration (solve_cantilever): S, M, T, deflection, shear deflection,
                twist; exact for piecewise-polynomial loads
  wingbox.py    box geometry from the canonical wing, load cases, sizing loop, inertia relief
  materials.py  "typical" material library (MIL-HDBK-5J values)
analyses/nodes/structures.py
  aero.span_load        span loading of one wing from the asb.vlm adapter
  structures.wing_box   sizing node (needs span_load)
```

**Status.** Every part is *implemented*. An independent verification report,
validation/reports/structures-verification.md, recommends status classes per part. Its
findings SV-1 to SV-8 are fixed and tested (validation/reports/structures.md §7). This
document claims no class above implemented. `section.py` and `beam.py` are candidates for *numerically verified*:
closed forms, a NASA worked example and OpenAeroStruct as an independent oracle
(validation/reports/structures.md). The wing-box sizing's internal identities pass with stated
tolerances: load balance, sizing optimality, the closed-form cap area and first-order spanwise
convergence. It is **not benchmark validated**: no measured structure has been compared. Every estimate it outputs carries `validity = unvalidated`, or
`outside_domain` when a domain flag fires. Its `model_uncertainty` is `None` (unquantified).

## 1. Frame and sign conventions

These use the structural frame of docs/conventions.md: x aft, y right (outboard on the right
wing), z up. The model analyses the right half-wing (`y ≥ 0`). The beam is clamped at the box
root, at the first wing section or `root_y`.

| quantity | positive when |
|---|---|
| shear `S(y)` | the net force on the part outboard of `y` points up (+z) |
| bending moment `M(y)` | the upper fibres are in compression (upward bending of the wing) |
| torque `T(y)` | it acts about +y by the right-hand rule: nose-up on the right wing |
| deflection `w`, twist `θ` | the tip moves up / the tip twists nose-up |
| shear flow `q` | it runs in the direction of increasing node index around the cell |

Torques are carried about the root quarter-chord axis `x_ref` (`torque_reference_x`). The
twist uses the torque about each element's shear centre, `T_sc = T_ref − (x_ref − x_sc) S`.

## 2. Section: thin-walled single cell (`section.py`)

The section is a closed polygon of straight wall midlines. Each wall has a constant thickness
`t_i`, and optional booms (concentrated areas `B_i`) sit at the nodes. All wall integrals are
closed-form for straight walls, so the results are exact for the idealised geometry (to
round-off).

- **Valid input.** The midline must be a simple polygon. `CellSection` rejects with
  `ValueError`:
  - two non-adjacent walls that cross, touch or overlap (a bow-tie or a pentagram);
  - two adjacent walls that fold back onto each other.

  The check is an exact orientation test on the floating-point node coordinates, over every
  wall pair. Non-finite data, non-positive thickness, negative booms, zero-length walls and
  zero enclosed area are also rejected.
- **Local reference point.** Areas, the centroid, second moments, torque equivalence and the
  shear centre are computed relative to a pole `P₀`, the mean of the nodes. Only absolute
  positions (centroid, shear centre, moments about the origin) are translated back. Moments
  taken about the global origin would be small differences of large terms, and they lost
  precision quadratically with the section's distance from it: 1.3e-5 of the width at 1e5
  widths. The remaining loss is only the rounding of the absolute result, about ε × distance:
  4e-12 of the width at 1e5 widths (validation report §7, SV-2).

- **Centroid and second moments** of the walls plus booms: `Izz = ∫z̃² dA`, `Ixx = ∫x̃² dA`,
  `Ixz = ∫x̃z̃ dA` about the centroid [LAGACE-U15 p. 9 (booms); ASM-B4 B4.5.1.4 p. 9
  (non-principal axes, tan 2θ = 2Ixy/(Iy − Ix))].
- **Direct stress (unsymmetric bending).** Under a vertical bending moment `M` with no chordwise
  moment, `σ = a x̃ + b z̃`. The coefficients solve `a Ixz + b Izz = −M` and
  `a Ixx + b Ixz = 0`, so that `∫σ z̃ dA = −M` and `∫σ x̃ dA = 0` [LAGACE-U14 pp. 19–21]. The
  vertical curvature is `w'' = M/(E I_eff)` with `I_eff = (Izz Ixx − Ixz²)/Ixx`. That is the
  `Ixz` coupling of [LAGACE-U14 pp. 19–21] with the chordwise moment set to zero. The
  chordwise curvature `u'' = −M a₁/E`, with (a₁, b₁) the coefficients of a unit moment, is
  computed (`CellSection.curvatures`) but not reported. The flexure formula holds only within the proportional limit [ASM-B4 B4.5.0 p. 1].
  `σ` is linear in (x, z), so its extremes over the polygon are at the nodes.
- **Shear flow from a vertical shear `S` acting at `x_S`.**
  - *Open part.* Cut the cell at the start of wall 0. Wall equilibrium gives
    `dq/ds = −t ∂σ/∂y`, and joint equilibrium at a boom gives `q_out − q_in = −B ∂σ/∂y`
    [LAGACE-U15 pp. 14–15]. With `dM/dy = −S`, `∂σ/∂y = −S(a₁x̃ + b₁z̃)`, where (a₁, b₁)
    belong to a unit moment. The flow is quadratic along each wall, and the open flow returns
    to zero around the cell, which is checked in code.
  - *Closing part.* A constant closing flow `q₀` comes from torque equivalence, written about
    the pole `P₀ = (x₀, z₀)`: `Σ c_i(∫q_b + q₀L_i) = −(x_S − x₀) S + T` with
    `c_i = ((P_i − P₀) × e_i)_y` [LAGACE-U15 pp. 18–23]. This is the same statement as about
    the origin, because the flow's force resultant is `(0, S)`.
- **Twist rate.** `θ' = −(1/(2 A_s G)) ∮ q/t ds` (∫τ ds = 2AG dα/dx, [LAGACE-U15 p. 21]),
  where `A_s` is the signed enclosed area, so both node orientations give the same twist.
- **Shear centre.** The `x_S` for which `∮ q/t ds = 0`, i.e. a shear that produces no twist
  [LAGACE-U15 pp. 18–22].
- **Torsion (Bredt–Batho).** `q = T/(2A)`, `τ = T/(2At)`, `J = 4A²/∮ds/t`,
  `φ = T L/(G J)` [ASM-B8.3 pp. 2, 4, 6, 10; LAGACE-U15 p. 30].
- **Shear flexibility.** The shear deflection rate is `dw_s/dy = S f_s/G` with
  `f_s = ∮ q₁²/t ds`, where `q₁` is the flow of a unit shear through the shear centre
  (Castigliano; shear stiffness `1/A_s' = ∮q²/t ds` [LAGACE-U15 p. 29]). The shear
  deflection is reported separately from the bending deflection; Lagace notes it is
  typically 10–20 % of it for box beams [LAGACE-U15 pp. 31–32].

## 3. Beam (`beam.py`)

A cantilever clamped at `y₀` and free at the tip. Elements `[y_j, y_{j+1}]` have constant
stiffness `EI_eff`, `GJ`, `f_s/G` and shear-centre position.

```
S(y) = ∫_y^tip p dy' + Σ_{y_k > y} F_k
M(y) = ∫_y^tip (y' − y) p dy' + Σ F_k (y_k − y)₊
T(y) = ∫_y^tip τ dy' + Σ_{y_k > y} T_k
w'' = M/(E I_eff),  w(y₀) = w'(y₀) = 0           [ASM-B4 Table B4.1.1.1: M = EI y'', V = dM/dx]
w_s' = S f_s/G                                    [LAGACE-U14 pp. 25–26; LAGACE-U15 p. 29]
θ' = T_sc/(G J),    θ(y₀) = 0                     [ASM-B8.3 p. 10]
```

The distributed loads must be polynomials of degree ≤ 8 inside each element, so every load
breakpoint is a node. Every integral (S, M, slope, deflection, twist, and the element extremes
at Gauss points and ends) then uses 6-point Gauss–Legendre quadrature, which is exact to
degree 11. The closed-form cantilever cases are therefore reproduced to round-off at any mesh.
Point loads must sit on nodes, to `NODE_MATCH_REL × max(span, |y|, 1)` with
`NODE_MATCH_REL = 1e-12`. The validation report lists the closed forms ([ASM-B4] Table
B4.1.1-2, Vol. I §B4 pp. 3–4).

`solve_cantilever` raises `BeamInputError`, a `ValueError` whose `field` attribute and message
name the field (e.g. `y`, `point_loads[2].y`, `stiffness.ei`), for:
- nodes that are non-finite or not strictly increasing;
- a non-finite `x_ref`;
- a point load whose `y`, force or torque is non-finite, or which is off a node;
- stiffness arrays that do not have one value per element;
- `EI` or `GJ` that is not finite and > 0;
- a shear flexibility that is not finite and ≥ 0;
- a non-finite shear-centre position.

## 4. Loads (`wingbox.py`)

- **Span loading.** `aero.span_load` returns the strip `c_l c` of the right half-wing at two or
  more angles of attack. Per strip, a least-squares fit `c_l c = a(y) + C_L b(y)` separates the
  basic loading (`a`, from twist and camber) from the additional loading (`b`). The fit is exact
  for a linear solver: the asb.vlm solution is linear in α at a fixed geometry, so `c_l c` is
  affine in `C_L`. A single condition is scaled in proportion (`a = 0`), with a warning.
- **Load case `n`.** `C_L = n m g/(q S_ref)` and `L'(y) = q(a + C_L b)`. Here `m` is the design
  mass (`design_mass` or `/mass/max_takeoff_mass`) and `q` comes from `equivalent_airspeed`
  (½ρ₀V_E²) or from the span-load conditions. `L'` is constant inboard of the first strip and
  linear to zero at the tip, so it is piecewise linear and integrates exactly.
- **Reported lift and relief.** For each case:
  - `lift_half_wing` (`CaseResult.lift_half`) is `∫ L'(y) dy` from the box root `y₀` (the
    wing's first section, or `root_y`) to the tip. This is the lift the beam carries.
  - Strips inboard of `y₀` enter it only through the value of `L'` at `y₀`, which is
    interpolated linearly between the strips on either side of `y₀`.
  - `relief_half_wing` is `n g` times the mass the box carries: the box itself (when
    `box_mass_relief`), the distributed masses and the point masses.
  - So `root_shear = lift_half_wing − relief_half_wing`, to round-off.

  Before the SV-5 fix, with `root_y` outboard of the first strips, the reported lift
  integrated `L'` from the first strip instead of from `y₀`. It was 23 % above the lift the
  beam carries in the stub-loading node case, and 26 % above in the verification's synthetic
  case. The beam loads, sizing, deflection and twist were not affected.
- **Inertia relief.** `−n g m'(y)` acts on the box material itself (when `box_mass_relief`),
  on user distributed masses and on point masses (`point_masses`, or `mass_items` placed at
  their CG). The box is the right half (`y ≥ 0`) under symmetric loading, so the mirror image
  of every carried mass is implied: a `mass_items` entry at `y < 0` is rejected (issue #86;
  it used to be mirrored with `|y|`, so a box listed with both engines carried both, doubling
  the inertia relief, which is unconservative). List the starboard item of a symmetric pair.
  An item at exactly `y = 0` lies on the plane of symmetry: it is one item, not a mirrored
  pair, so the right-half box carries half of its mass, with a warning (carried whole, the
  implied mirror would count it twice). Only `y = 0` exactly is halved: an item at any
  `y > 0`, even `y = 1e-12`, is carried whole, and its mirror image is implied. `point_masses` are half-model values, taken as given.
  Every point-mass station is a beam node. Mesh points closer together than
  `MESH_MERGE_REL × (tip − root)`, with `MESH_MERGE_REL = 1e-9`, are merged as round-off
  duplicates. A point mass whose station was merged is applied at the node it was merged
  into. It moves by at most 1e-9 of the box span, so its moment about the root changes by at
  most that fraction. The box mass depends on the sizing, so a fixed-point iteration runs on the
  per-element mass until the relative change is ≤ 1e-10.
- **Torque about `x_ref`.** It has three parts:
  - the lift acting at `lift_chord_fraction` (default 0.25) of the local chord;
  - the section pitching moment `q c² c_m,ac` (setting `cm_ac`, default 0);
  - the inertia loads at the mass centroids: the box centroid, or a stated `x`.
- **Load factors.** They come from the requirement kinds `limit_load_factor` and
  `ultimate_load_factor` (dimensionless; comparator `>=` positive, `<=` negative; the most
  severe of each sign is used).
  - Without an ultimate requirement, ultimate = `factor_of_safety` (default 1.5) × limit
    [14CFR25.303].
  - Cases: `limit_positive`, `limit_negative` (if given), `ultimate_positive`,
    `ultimate_negative`.
  - The node reports where each case came from (`load_case_sources`).

**Input validation.** `size_wing_box` raises `WingBoxInputError`, a `ValueError` whose
`field` attribute and message name the field (e.g. `cases[1].dynamic_pressure`,
`point_masses[0].x`). It does so for:
- no load cases, or a case `kind` other than `limit` or `ultimate`;
- a non-finite load factor;
- a dynamic pressure that is not finite and > 0;
- a design mass that is not finite and > 0;
- a non-finite `cm_ac`, or a `lift_chord_fraction` outside [0, 1];
- a point mass whose `y` is not finite or outside the box span, whose mass is not finite or
  is negative, or whose `x` is not finite;
- a distributed mass with an invalid span, mass per span or `x`;
- minimum gauges that are not finite and > 0, or `cap_area_min` that is not finite and ≥ 0;
- `n_elements` or `max_relief_iterations` that is not an integer ≥ 1.

The node validates its own settings first, so these errors matter to direct callers of the
Python API.

## 5. Sizing

Every element is sized for the envelope of all cases, at the samples of its load (ends and
Gauss points). The section is taken at the element mid-span.

- **Allowables.**
  - *Limit cases:* yield `F_y = min(F_ty, F_cy)` in tension and compression (no detrimental
    permanent deformation at limit load [14CFR25.305] (a)).
  - *Ultimate cases* (no failure [14CFR25.305] (b)): `F_tu` in tension, `F_y` in compression.
    [ASM-A1] A1.1.1 p. 3 takes F_cu = F_tu for members not governed by instability; buckling
    is not analysed here, so the compression allowable is not raised above yield.
  - *Shear:* the von Mises yield `F_y/√3` (0.577 F_y) at limit. [ASM-A1] §A1.1.2 p. 4 (TM
    X-73305 Vol. I) gives the same ratio for the shear proportional limit of ductile
    materials; applying it to yield is the von Mises criterion. At
    ultimate it is `shear_ultimate_strength` (F_su) if set, otherwise `F_y/√3`, with a warning.
    The canonical Material has no F_su field; the library values in `materials.py` carry one.
- **Covers and webs.** `t = max(t_min, |q|max/τ_allow)` per wall group (both covers, both webs).
  The minimum gauges are the box's `skin_thickness` and `spar_web_thickness`.
- **Spar caps.** Four equal booms at the box corners, of the smallest area ≥ `cap_area_min`
  that keeps the direct stress at every node within the allowable. The search brackets by
  doubling, applies Brent's method (xtol 1e-14 of the bracket), then steps to the feasible
  side.
- **Iteration.** Caps and shear thicknesses interact (the walls carry direct stress, and the
  caps change the shear flow), so each element runs a fixed-point iteration to 1e-12
  relative. The relief iteration wraps the whole sizing.
- **Outputs.** The node reports the minimum margins of safety (`allowable/actual − 1`) for
  direct and shear stress per case. On the governing case the direct margin is 0 to round-off
  (≥ −1e-9 by the relief tolerance).

**Geometry.** The box runs between the front and rear spar chord fractions. Its webs are
vertical, and its covers are straight lines between the airfoil surface points at the spars,
inset by half the cover thickness (a midline box). Leading edge, chord and airfoil `z` are
interpolated linearly in `y` between the canonical sections (ruled loft). NACA sections are
generated by `aeroforge.geometry.airfoil`; coordinate airfoils are sampled at the spar
stations.

**Spanwise discretisation and its error estimate.** Each element is sized at mid-span for the
worst load over the element, which makes the scheme first order in the element length:
- the observed order is 1.06–1.31 (validation report §4);
- the beam mesh is a coarse mesh of `m = ⌈n_elements/2⌉` uniform elements plus a node at
  every load breakpoint (VLM strip centres, section stations, mass stations), with every
  element then bisected. The node also sizes on the coarse mesh, an exact halving of every
  element length, and reports `|value(fine) − value(coarse)|` as the `numerical_error` of the
  box mass, tip deflection and tip twist;
- for a first-order scheme this is the Richardson estimate of the error of the reported
  (fine) value. It is indicative, not a bound: measured true ÷ estimate 0.97–1.04 on the
  three cases of validation report §4 (issue #86). Before #86 the node halved only the uniform
  count, and the strip nodes stayed in both meshes, so the change was not a halving and the
  true error reached 2.3 × the estimate;
- why it is not a bound: if a quantity converges at observed order `p`, the estimate
  `|v(h) − v(2h)|` equals `(2^p − 1)` times the true error. So true ÷ estimate is
  `1/(2^p − 1)`, which is above 1 whenever `p < 1`. The tip deflection's observed order is
  about 0.99 on the 31 off-grid strips of issue #86. That predicts 1.014, against 1.0136
  measured by the independent verification (finding SV-8). The ratio is ≤ 1.1 only while
  `p ≥ log₂(1 + 1/1.1) = 0.933`; it is 1.23 at `p = 0.86` and 1.35 at `p = 0.8`. The
  estimate is kept as the unscaled Richardson value, not inflated by a safety factor: a
  factor would make it conservative but not a proven bound, and would change every reported
  `numerical_error`. SV-8 (low) is accepted as this documented limitation: the verifier's
  check that every estimate bounds its error stays in place as a strict xfail on that case.

## 6. Materials (`materials.py`)

`handbook_material(key)` returns a canonical `Material` whose `source` begins with
"MIL-HDBK-5J B-basis allowables:". Values are transcribed from [MIL-HDBK-5J], L direction,
B-basis. The keys say so (issue #86); the earlier keys `al2024_t3_sheet` / `al7075_t6_sheet`
and the earlier names `typical_material` / `TYPICAL_MATERIALS` remain as aliases:

| key | table | F_tu | F_ty | F_cy | F_su | E | G | w |
|---|---|---|---|---|---|---|---|---|
| `al2024_t3_sheet_mil5j_b` (0.010–0.128 in) | 3.2.3.0(b1), p. 3-71 | 65 ksi | 48 | 40 | 40 | 10.5e3 ksi | 4.0e3 | 0.100 lb/in³ |
| `al7075_t6_sheet_mil5j_b` (0.040–0.125 in) | 3.7.6.0(b1), p. 3-371 | 80 ksi | 72 | 71 | 48 | 10.3e3 ksi | 3.9e3 | 0.101 lb/in³ |

`yield_strength = min(F_ty, F_cy)`. MIL-HDBK-5J is superseded (by MMPDS) and public
(Distribution A). These values are for preliminary sizing only, **not certification
allowables**.

## 7. Graph nodes

| node | needs | reads | output |
|---|---|---|---|
| `aero.span_load` (solver capability `span_loading`, provenance `solver_output`) | — | `/meta`, `/geometry/{reference,wings,bodies}`, `/airfoils` | `SpanLoadOutput`: wing, strip `y`, `cl_c[cond][strip]`, `CL`, `dynamic_pressure`, `reference_area`, `alpha`, solver |
| `structures.wing_box` (provenance `analytical`) | `span_load` | `/structures`, `/geometry/wings/*`, `/airfoils`, `/requirements`, `/mass/max_takeoff_mass`, `/mass/items` | `WingBoxOutput`: thicknesses, cap areas, EI, GJ, shear centre, mass per span, box mass (estimate), per case loads, margins, deflection and twist (estimates) |

- **Span-load extraction.** It is implemented for **asb.vlm only**. AVL also offers the
  `span_loading` capability, but its strip outputs are not mapped yet, and the node refuses it
  with a clear error. Rotors, gear and engines are not read: the asb translation ignores them.
- **Wing box.** `structures.wing_box` reads the wing box from `/structures/wing_boxes` (wing,
  spar fractions, material, minimum gauges) and the material from `/structures/materials`
  (needs `yield_strength`, `ultimate_strength`, `shear_modulus`).
- **Domain flags** (every estimate becomes `outside_domain` when any fires):

  | flag | fires when | why |
  |---|---|---|
  | box sweep | > 10° | loads are projected on y; cos 10° = 0.985 |
  | dihedral | > 10° | same projection argument |
  | `C_L` of a case | outside the C_L range of the span-load sweep | the loading is extrapolated linearly |
  | wall thickness / box depth | > 0.1 | thin-walled theory |

## 8. Assumptions and limitations

- **Linear elastic, small deflection, no stability.** There is no skin, web or stringer
  buckling, no crippling and no post-buckling. Limit and ultimate sizing therefore use
  material allowables only, which is unconservative wherever a panel would buckle first.
- **No σ–τ interaction.** Direct and shear stresses are sized separately: the covers carry
  both but are checked against each allowable on its own.
- **Single closed cell,** with four equal corner caps. There are no stringers (they can be
  represented only as part of the cover gauge), no multi-cell boxes, and no cut-outs.
- **No ribs, fasteners, sealant or secondary structure** in the mass. The box mass is the
  material of covers, webs and caps only. No warping restraint at the root (St Venant torsion).
- **Planar, unswept beam.** Loads act normal to the projected span. There is no bending–torsion
  coupling from sweep and no aeroelastic feedback: the deflected shape does not change the
  loads, and twist is ignored for the section geometry.
- **Covers are flat** between the spar points. The airfoil curvature between the spars is not
  modelled, which slightly underestimates the cover inertia for highly cambered sections.
- **Loads.** The basic/additional decomposition is linear (exact for VLM, invalid near stall).
  Load cases cover symmetric manoeuvre only: no gust, roll, landing or ground loads, and no
  V–n diagram construction. `q` is a single design value.
- **Materials.** Isotropic, with "typical" handbook values.

## 9. Validity domain

The model is valid for unswept-to-mildly-swept (≤ 10°), low-dihedral metal wings with a
thin-walled box (t/h ≤ 0.1), at load cases inside the C_L range of the span-load sweep and
below the onset of panel buckling (not checked).
