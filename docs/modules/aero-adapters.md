# Module: `aeroforge.solvers.aero` — AeroSandbox and NeuralFoil adapters

Status: **implemented** (unit, analytic and cross-method tests pass; not yet independently
verified). Install: `uv sync --extra aero`. Framework: [solvers.md](solvers.md). Validation
numbers: [validation/reports/aero-adapters.md](../../validation/reports/aero-adapters.md).

| Adapter id | Wraps (AeroSandbox 4.2.10 / NeuralFoil 0.3.3) | Fidelity | Outputs |
|---|---|---|---|
| `neuralfoil` | `asb.Airfoil.get_aero_from_neuralfoil` | surrogate | 2-D cl, cd, cm(c/4), confidence, transition, M_crit |
| `asb.vlm` | `asb.VortexLatticeMethod` | potential flow | CL, CD(induced), CY, Cl, Cm, Cn, derivatives, span loading |
| `asb.aerobuildup` | `asb.AeroBuildup` | empirical buildup | same coefficients incl. profile drag, CDi/CDp split, derivatives |
| `asb.liftingline` | `asb.LiftingLine` | potential flow + viscous sections | coefficients, α/β derivatives (no rate derivatives) |

Builders: `translate.aircraft_to_asb` (canonical model → AeroSandbox) and
`database.build_aero_table` (→ `aeroforge.aero_table/1`). The subprocess adapters `avl` (AVL
3.52) and `xfoil` (XFOIL 6.99) live in the same package and are documented in
[avl-xfoil.md](avl-xfoil.md); `avl` is also an aero-table source (below).

## Sources consulted
Everything below about AeroSandbox and NeuralFoil was read from the installed package source
and metadata (aerosandbox 4.2.10: `aerodynamics/aero_3D/{vortex_lattice_method,aero_buildup,
lifting_line}.py`, `performance/operating_point.py`, `geometry/{wing,fuselage}.py`,
`geometry/airfoil/{airfoil,kulfan_airfoil}.py`, `library/aerodynamics/inviscid.py`;
neuralfoil 0.3.3: `main.py`, `nn_weights_and_biases/scaled_input_distribution.npz`, README in
`METADATA`). References *cited by* AeroSandbox (Drela, Raymer/DATCOM, Jorgensen NASA TR R-474,
Hoerner) were not consulted and are named only to say where AeroSandbox says its models come
from. See SOURCES.md.

## Methods (what each wrapped solver actually does)
### NeuralFoil (`neuralfoil`)
Neural-network surrogate of XFoil trained on ~8 million XFoil runs (README), physics-informed
architecture (Sharpe & Hansman, arXiv:2503.16323). The airfoil is re-fitted to 8+8 CST (Kulfan)
weights plus leading-edge and TE-thickness parameters; inputs include sin 2α, cos α, ln Re,
N_crit and forced transition (no Mach). AeroSandbox's wrapper (used here) adds:
compressibility (Laitone-type correction and a fitted critical-Mach relation), a post-stall
blend beyond |α| ≈ 20°, and for flaps an *effective-α* shift with a drag multiplier.
`analysis_confidence` ∈ [0, 1] is NeuralFoil's self-assessed confidence; the README describes it
only qualitatively. Published accuracy vs. XFoil (README test-set MAE, model `xlarge`, the
adapter default): cl 0.013, ln cd 0.024, cm 0.002.

### VLM (`asb.vlm`)
Horseshoe vortices (bound leg at panel ¼-chord, collocation at ¾-chord) on the camber surface
(airfoil camber included, thickness not), trailing legs along +x (geometry) by default; dense
influence matrix solved with `np.linalg.solve`; forces by Kutta–Joukowski on each bound leg with
the local (induced + freestream + rotational) velocity, so CD is near-field induced drag. No
compressibility, viscosity, stall or fuselage. AeroSandbox's VLM does **not** deflect control
surfaces (the mesh uses airfoil camber only) → the adapter rejects deflections.

### AeroBuildup (`asb.aerobuildup`)
Workbook-style component buildup. Per wing section: geometric angle from the local velocity
(freestream + rotation about the reference point), an empirical finite-wing reduction of the
effective angle using the Raymer/DATCOM CL/Cl ratio (`inviscid.CL_over_Cl`), sectional cl, cd,
cm from NeuralFoil at the section Reynolds and normal Mach (control surfaces via the
effective-α fit), lift ⟂ local flow, drag ∥ local flow. Induced drag for the whole aircraft
from one effective span (softmax over components, Oswald factors from fits). Fuselage: slender
body model AeroSandbox attributes to Jorgensen (NASA TR R-474). Components are summed
**without interference or downwash**: the horizontal tail does not see the wing downwash, so
tail contributions to CL_α and Cm_α are larger than with dε/dα (compare VLM in the report).

### LiftingLine (`asb.liftingline`)
One spanwise row of horseshoe vortices at ¼-chord; NeuralFoil section data at the geometric
angle are linearised with a fixed 2π slope and the circulation is found in **one** linear solve;
then sectional cd and cm from NeuralFoil at the corrected angle. Fuselages via AeroBuildup's
model. The body rates enter only the Kutta–Joukowski force evaluation, not the circulation
solve (`alpha_geometrics` uses the steady freestream) — rate derivatives would be wrong, so the
adapter rejects non-zero rates and reports rate derivatives as NaN.

## Conventions and normalisation
* **Frames.** Canonical structural frame (x aft, y right, z up) = AeroSandbox geometry axes;
  AeroSandbox body axes = AeroForge body FRD. `moment_ref_struct` passes through.
* **Coefficients** are recomputed from AeroSandbox's body-axis force `F_b` and moment `M_b`:
  `CL = −F_s,z/qS`, `CD = −F_s,x/qS` (stability axes, `C_sb` = rotation by α), `CY = F_b,y/qS`
  (body), `Cl, Cm, Cn = M_b/(qS·{b, c̄, b})`. Also `CD_wind`, `CY_wind`
  (`C_wb = R(β)R(−α)`). AeroSandbox's own `CY`/`CD` keys are wind-axis; a test checks that our
  `CL`, `Cl`, `Cm`, `Cn`, `CY_wind`, `CD_wind` equal its keys to 1e-12 and that body `CY`
  differs at β ≠ 0. With body `CY`, stability `CL/CD` form an orthogonal decomposition:
  `F_b = qS·C_sbᵀ[−CD, CY, −CL]`.
* **Rates about the reference point.** AeroSandbox's VLM and LiftingLine compute `ω × r` about
  the geometry origin; AeroBuildup about `xyz_ref`. The adapter translates the configuration so
  the moment reference is the origin before every solve; a test checks that translating
  geometry + reference together changes nothing (incl. p, q, r) to 1e-9.
* **Altitude.** Geometric (conventions.md) → geopotential `H = r0 Z/(r0 + Z)`,
  r0 = 6 356 766 m (the U.S. Standard Atmosphere 1976 effective radius) → AeroSandbox
  `Atmosphere(method="isa", temperature_deviation=ΔISA)`. The constant is to be cross-checked
  against the T03 atmosphere module.
* **Derivatives.** Central differences `(f(x+h) − f(x−h))/2h`; default half-steps 1e-3 rad for
  α, β and 1e-3 for p̂ = pb/2V, q̂ = qc̄/2V, r̂ = rb/2V. Names `<C>_<v>`, v ∈ {alpha, beta, p, q,
  r} (per rad / per unit non-dimensional rate). Halving h changes CL_α and Cm_q by < 1e-3
  (test).
* **Neutral point.** `x_np = x_ref − Cm_α c̄ / CN_α` with
  `CN_α = CL_α cos α − CL sin α + CD_α sin α + CD cos α` (normal-force slope), which is exactly
  reference-independent under rigid moment transfer. (AeroSandbox's own `x_np` uses CL_α, the
  small-angle approximation.)

### Control-surface sign mapping (AeroSandbox ↔ conventions.md)
AeroSandbox documents `ControlSurface.deflection` in degrees, "downwards-positive", i.e. the TE
moves along −z of the section frame (`Wing._compute_frame_of_section`: z = chord direction ×
span/hinge direction, the local surface normal); for mirrored wings the port half gets
−deflection unless the surface is `symmetric` (aero_buildup.py, lifting_line.py). AeroForge
signs: elevator/flap TE down, right aileron TE down, rudder TE left.

**Parity** (docs/conventions.md, "Mirrored control surfaces"; fix of verification defect D1).
On a mirrored wing the AeroSandbox `symmetric` flag must equal the channel's parity
(`CHANNEL_SYMMETRIC`): elevator/flap `True`, aileron/rudder `False`. This follows from the x–z
reflection alone and holds for horizontal tails, twin fins, canted fins and V-tails alike; a
mismatch is rejected (the moment would cancel). Before the fix a rudder on mirrored twin fins
inherited the canonical default `mirror="symmetric"`, the rudders splayed and ΔCn was 0.

**Sign per surface.** `infer_binding` computes, for every AeroSandbox surface (per panel), the
TE motion `t` of a positive AeroSandbox deflection and the gain `sign(t·d)·180/π` against the
required direction `d`; it rejects `|t·d| < sin 15°` as ambiguous (e.g. a rudder on a
horizontal surface, an elevator on a vertical fin). The port half of a mirrored wing follows
from the parity; on an unmirrored wing every panel is checked on its own side (fix of D6):

| Channel | Required TE motion `d` (structural) | Typical AeroSandbox gain |
|---|---|---|
| elevator, flap | −z | +180/π deg per rad |
| aileron | −z on a right-hand panel, +z on a left-hand panel (a panel on y = 0 is ambiguous) | +180/π on the right; −180/π on a left-hand panel whose sections run tip→root (span direction +y, normal +z) |
| rudder (fin built root→tip along +z) | −y (left) | **−180/π** (section normal is −y) |
| rudder on a ventral fin (built root→tip along −z) | −y (left) | +180/π (AeroSandbox section normal is +y; the section itself is mirrored, see "Section orientation") |

Gains are recorded per AeroSandbox surface in the result settings
(`control_gains_deg_per_rad[key][surface]`) and in the table notes. Channels derived from a
canonical model that cannot be bound only block runs that command them (warning otherwise);
explicit `control_surfaces` entries are always strict. Tests check the gains and the physical
outcome: Cm_δe < 0, Cl_δa < 0, Cn_δr < 0, CY_δr > 0, through both the native and the
canonical paths, plus twin, canted and V-tail fins and two-half wings
(tests/test_solvers_control_channels.py).

**Hinge-axis δ → streamwise deflection** (#81; docs/conventions.md, "Hinge-axis deflection
in streamwise-section methods"). What AeroSandbox 4.2.10 does with `ControlSurface.deflection`
(read from its source): AeroBuildup (`aero_buildup.py`, `wing_aero`) and LiftingLine
(`lifting_line.py`) pass the panel's surfaces (those of its inboard cross-section; LiftingLine
copies them onto its subdivided strips) to `Airfoil.get_aero_from_neuralfoil`, which
(`kulfan_airfoil.py`) adds `deflection · (1 − x_h^2.7514)` to the section α (an XFOIL-fitted
effectiveness of a 2-D flap rotated by `deflection`) and multiplies the section CD by a Hoerner
factor. No geometry is rotated. The section α is the angle between the local velocity and the
section surface, for an airfoil in the plane spanned by the section's chord and normal
(`Wing._compute_frame_of_section`; that plane contains x). So `deflection` is the flap angle of
the streamwise section. The VLM (`vortex_lattice_method.py`) ignores control surfaces
(asb.vlm rejects deflections). AeroForge's δ is a rotation about the hinge axis (`docs/conventions.md`), so
`apply_controls` sets `deflection = degrees(atan2(cos Λ_h sin δ', cos δ'))` with
δ' = sign(gain)·δ. cos Λ_h comes from `hinge_sweep_cos`, computed from AeroSandbox's own
geometry: the hinge points are LE + x_h·(TE − LE), twist included, projected into the surface
plane of the section frame. It is exactly 1.0 for a hinge with no chordwise component, so
unswept hinges are bitwise unchanged. Commands on one surface add before the conversion, a
mixed panel is converted on each half's physical angle (below), and a physical |δ| > 90° is
rejected. Before #81 δ was passed directly. On a swept hinge that overstated
every AeroBuildup/LiftingLine control derivative by 1/cos Λ_h: 5.8 % on the tapered fixture
(cos Λ_h = 0.9452), 1.7 % for the `conventional` fixture's rudder (0.9832). The result settings record
`control_hinge_cos[key][surface]`. Test against AVL: the ratio of hinge-axis to streamwise
CL_δf agrees with AVL's (hinge line vs hinge vector ⟂ x) to 0.13 % for both methods
(pre-registered ≤ 0.5 %; tests/test_asb_hinge_deflection.py).

**Mixed surfaces.** `ruddervator` = elevator + rudder channels, `elevon` = elevator + aileron
channels. Each panel carries two co-located AeroSandbox surfaces `<id>:<channel>` with the
channel's parity; role commands drive both (e.g. `elevator` deflects every elevator and the
elevator channel of every ruddervator/elevon), `<id>:<channel>` addresses one. AeroSandbox adds
the effective-α shifts of co-located surfaces (exact superposition of δ) but multiplies their
drag factors (kulfan_airfoil.py), so a run commanding both channels of one surface warns that
section profile drag is approximate. Single-channel commands (all table increments) are exact.
The hinge-axis conversion of a mixed panel uses its physical angle on each half: with S the
symmetric-channel and A the antisymmetric-channel command, the starboard flap is at S + A and
the port flap at S − A (AeroSandbox negates a `symmetric=False` surface on the mirrored half),
so the two surfaces receive (conv(S+A) ± conv(S−A))/2. Converting each channel and adding
would be off at third order (−1.2 % at 20° + 20°, cos Λ_h = 0.945); the ±90° limit applies to
S ± A.

## Canonical model → AeroSandbox (`translate.aircraft_to_asb`)
Wings → `asb.Wing` (sections 1:1, `twist` rad → deg; both define twist LE-up about the local
spanwise axis through the LE — verified: +5° puts the TE 0.087 c below the LE), airfoils NACA
4/5-digit or coordinates, bodies → `asb.Fuselage` (ellipse → superellipse exponent 2,
superellipse → its exponent, rectangle → 10 with a warning). Control surfaces are given on an
η range of the y–z arc length; AeroSandbox attaches them to whole panels, so cross-sections are
inserted at `eta_start`/`eta_end` by linear interpolation (LE, chord, twist; airfoil blended
when neighbours differ) and the surface is attached to every panel inside the range with
`hinge_point = 1 − chord_fraction` and, on mirrored wings, the channel parity above (on
unmirrored wings `symmetric = (mirror == "symmetric")` is passed through; it has no effect).
A rudder whose `mirror` is `"symmetric"` (the schema-v1 default fill for rudders) on a mirrored
surface is translated antisymmetric with a warning; explicit contradictions for
elevator/flap/aileron are kept and rejected when bound. Controls can be addressed by role (all
channels of that role) or by canonical surface id (`<id>:<channel>` for elevons and
ruddervators).

**Section orientation (geometry re-check RC1; `translate.up_sign`).** Aero and geometry describe
the same section shape. The geometry module (docs/modules/geometry.md "Lofting", branch
`feat/geometry`) puts each section in the plane of x̂ and `û₀ = σ (x̂ × ŝ)`, ŝ the panel's unit
y–z direction (root → tip as entered), σ = sign(ŝ_y) of the first panel with |ŝ_y| > 1e-12, else
sign(ŝ_z); positive twist moves the LE toward û₀ and the airfoil's upper side faces û₀. So a
single surface defined toward −y is the mirror image of the same surface defined toward +y,
and fins pointing up or down both have their upper side to port (û₀ = −ŷ). AeroSandbox's
section normal is `zg = x̂ × ŝ` with no σ (`Wing._compute_frame_of_WingXSec`), i.e. −û₀ when
σ = −1. Before the fix every σ = −1 surface (single surfaces toward −y, ventral fins, wings
entered starboard tip → port tip) was therefore analysed upside down: opposite camber and
twist, TE 2c sin θ away from the geometry's (0.347 m at c = 1 m, θ = 10°). Measured
consequences (tests/test_solvers_orientation.py): a cambered, +3°-twisted −y wing gave
CL = −0.737 instead of its +y mirror's +2.923 (VLM, α = 3°); a cambered ventral fin at β = 4°
gave CY = +0.012 instead of −0.324 (VLM).

Fix: when σ = −1 the translation mirrors each section about its chord line — airfoil y → −y
(`Airfoil.scale(1, −1)`, name `<name>~flipped`) and twist → −twist — and keeps the xsec order.
With `xg = cos(−θ) x̂ − sin(−θ)(−û₀) = ĉ` and `zg = −û`, every airfoil point
`LE + c(X xg + (−Y) zg) = LE + c(X ĉ + Y û)` is the geometry module's. Reversing the xsec
order (the re-check's suggested fix) gives the same section shapes but is wrong for
AeroBuildup, which takes the taper ratio (`xsecs[-1].chord / xsecs[0].chord`) and the mean
sweep (`xsecs[0]` → `xsecs[-1]`) of a wing from its first and last xsec: measured ΔCm = −0.56 on
a 31°-swept, tapered −y wing. NeuralFoil evaluates every airfoil together with its flipped
twin (exact antisymmetry in α), so the mirrored representation reproduces the +y mirror image
to round-off in all three 3-D methods (max |Δ| ≤ 1.1e-13). Control signs need no change: the
deflection sign is inferred from AeroSandbox's frame (`infer_binding`), which the flip does not
alter.

Agreement with the geometry module, measured on a local merge with `feat/geometry` (36
configurations of the geometry re-check: ±y planar, dihedral 7°, anhedral −15°, canted ±10,
±45, ±80, ±89.9° on both sides, winglet folding through vertical on both sides, first panel
vertical up or down then ±y, dorsal and ventral fin, V-tail and inverted V with the root on
and off y = 0, twin fins, a mirrored surface running inboard; both halves of mirrored
surfaces): LE ≤ 6.7e-16 m at every loft station; TE ≤ 5.6e-17 m at every model section
except the y = 0 root of a mirrored surface with dihedral (item 3); TE and hinge (NACA 4412
mean line, x/c = 0.5) ≤ 8.9e-16 m at every loft station of the 28 surfaces without a kink or
such a root. Three differences remain; none is orientation and each is the same for σ = +1
and σ = −1:

1. *Kinks* (updated in the round-3 fix N5, against geometry 3ea0146, whose joint is the
   mitre section `M`: in-panel offsets along û stretched by s = 1/cos(κ/2) and laid along
   the bisector's û). The translation writes the equivalent xsec twist and chord,
   `tan θ' = s tan θ`, `c' = c √(cos²θ + s² sin²θ)` (`_asb.mitre_section`), so LE and TE
   equal `M` exactly. One residual remains: AeroSandbox stretches the whole section normal by
   s, the mitre only its in-panel part, so a cambered section's mean-line point is off by
   `c y_c sin θ (s² − 1)` along x̂ (zero without twist).
2. *Panels next to a kink, with twist.* The geometry module lofts each panel in its own frame
   (chord, twist linear in the panel parameter) and trims it at the mitre plane.
   AeroSandbox's own spanwise subdivision interpolates the *xsec* twist, so with the mitre
   twist θ' at the kink it would over-twist the adjacent panels (winglet κ 75°, θ −2°: TE up
   to 7.1 mm off the loft). VortexLatticeMethod and LiftingLine therefore get stations made
   by the adapter (`asb3d.presubdivided_wing`): AeroSandbox's own count and cosine spacing,
   each station interpolated from the panel-frame sections, the mitre section at the kink and
   no station inside the trim length; on the merge every station's TE equals the geometry
   loft to 1e-15 m. AeroBuildup reads the xsecs themselves (one strip per xsec pair).
3. *Root of a mirrored surface on y = 0 with dihedral Γ.* Geometry joins the halves in the
   plane y = 0 (mitre with κ = 2Γ); AeroSandbox keeps each half's root section normal to the
   panel: the root TE differs by `2 c sin θ sin(Γ/2)` and a cambered root crosses into the
   other half. The translation keeps AeroSandbox's form; VortexLatticeMethod and LiftingLine
   unfold such a wing tip to tip with the geometry joint (round-3 N3, below); AeroBuildup
   flags the root area difference.

Items 1 and 3 are AeroSandbox representation limits; the vortex solvers' stations follow the
geometry exactly apart from the camber residual of 1. See "Round-3 fixes" below and
validation/reports/aero-adapters-verification.md ("Implementer resolution of the round-3
re-check").

**Translation version.** `translate.TRANSLATION_VERSION` (now 3: kink mitre sections, round-3
N5; 2: RC1; 1 before RC1) is part of the canonical-model key of the aero-table `inputs_hash`,
is named in the table notes ("canonical model translated by aeroforge translate/3") and is reported as
`settings["translation_version"]` of every 3-D result computed from a canonical model (None for
native AeroSandbox input), so results of the old mapping are never mistaken for new ones.

**Surfaces in the plane of symmetry (re-check R1).** A wing with `symmetric: true` (the schema
default) whose leading-edge trace lies in y = 0 — every section with |y_LE| ≤ 1e-6 × its
largest chord (`translate.IN_PLANE_TOL_REL`), e.g. a centre-line fin entered without
`symmetric: false` — is its own mirror image; passing the flag on would make AeroSandbox
analyse two coincident surfaces (measured before the fix: side force and rudder yaw ×2.0 in
AeroBuildup, ×1.31 in LiftingLine). `translate.mirroring` translates such a surface
**unmirrored**, adds a warning and a structured flag `translate.symmetric_ignored_in_plane`
(status `"warning"`: the result is not invalidated). A mirrored surface with some panels in
the plane and some out of it, or with a leading edge at y < 0, is rejected
(`SolverInputError`): which part was meant to be mirrored cannot be inferred. A mirrored
surface whose whole trace is within 5 % of its largest chord of the plane (but outside the
in-plane tolerance) is rejected as well (round-3 N1; before: translated with a warning and
analysed twice, CY ×2.00 in AeroBuildup): it would be mirrored into two nearly coincident
copies, and whether one centre-line surface or a twin pair is meant cannot be inferred; the
message names both remedies (`symmetric: false`, or move the copy). Trailing edges are not
tested (twist can move a root trailing edge across y = 0 on a dihedral surface). The canonical
model is unchanged (PR #18 owns it); a model-level validation warning for in-plane mirrored
surfaces is a recommended follow-up there. Rotors are reported as warnings. Reference values:
`geometry.reference`, else main wing (`derived.span`, `planform_area`,
`mean_aerodynamic_chord`); moment reference: argument, else `geometry.reference`, else the
main-wing MAC quarter chord (warning). Named operating conditions supply altitude, TAS or Mach,
ΔISA and fixed deflections. A test runs the same geometry through both paths and gets identical
coefficients (1e-12).

## Aero table (`database.build_aero_table`) → docs/contracts/aero-table.md
The builder emits the contract exactly (`"schema": "aeroforge.aero_table/1"`); no other table
schema exists. Mapping:

| Contract field | Produced by |
|---|---|
| `reference.S, b, cbar, moment_ref_struct` | `Reference` (model or airplane), structural frame |
| `base.{CL,CD,CY,Cl,Cm,Cn}` f(α, β, M) | one adapter run over the grid (controls 0, rates 0); airspeed = M·a(h) |
| `controls.<role>.d<C>` f(α, M, δ) | `C(α, β=0, M, δ) − C(α, β=0, M, 0)`; δ in rad, conventions.md sign; δ = 0 rows are exactly 0 |
| `damping.{CL_q, Cm_q, CY_p, Cl_p, Cn_p, CY_r, Cl_r, Cn_r}` f(α, M) | central differences in p̂, q̂, r̂ at β = 0 |
| `damping.CL_alphadot, Cm_alphadot` | **omitted** (= 0 per contract): quasi-steady methods; stated in notes |
| `validity` | grid extents ∩ adapter `valid_domain` (clipping noted) |
| `provenance.solver, solver_version, inputs_hash, notes` | adapter id/version; sha256 of translation version + model hash (canonical) or geometry fingerprint + sweep settings; notes list frames, control gains, omissions, all warnings, and "provenance class: solver_output" |
| `provenance.flags, unvalidated` (optional keys) | model-form flags of the adapter runs (`AnalysisOutput.flags`; results outside any validated domain carry status `"unvalidated"`): one entry per code with the table blocks it affects (`controls.flap`, …), `quantities` = the union over those blocks and `quantities_by_block` = each block's own list (re-check R6; before, the first block's quantities were kept) |
| `provenance.extrapolated_deflections` (optional key) | δ values outside the canonical model's `deflection_min/max`, present only with `allow_extrapolated_deflections=True` (otherwise such δ raise) |

**Budget.** `limits.timeout_s` is the wall-clock budget of the whole build: each adapter
execution gets the time still remaining and the build raises `SolverTimeoutError` when it is
spent (fix of D3; before, it bounded each execution). CPU/memory limits apply per execution.

Arrays are flat, row-major, last axis fastest. Base CL/CD are stability-axis (equal to wind
axis at β = 0); the consumer reconstructs body forces with `F_b = qS·C_sbᵀ[−CD, CY, −CL]`.
LiftingLine tables have no damping entries (notes say why); VLM tables cannot have control
entries (VLM ignores deflections).

**AVL as the source** (`build_aero_table("avl", aircraft, …)`, canonical `Aircraft` only):
base coefficients and control increments come from AVL runs (one process for the whole grid,
conditions ordered by Mach so AVL refactors its influence matrix once per Mach number); the
damping entries are AVL's analytic body-axis rate derivatives (SB matrix, per p̂, q̂, r̂), not
finite differences. NACA 5-digit sections are passed to AVL as XFOIL-generated ordinates.
All surfaces of a role are driven together (AVL control variable per surface, gain ±1 so the
AVL variable equals the AeroForge deflection in degrees). The notes record these choices.

## Valid domains (declared in manifests; out-of-domain → warning on the result)
| Adapter | α | β | Mach | Reynolds (c̄) | Basis |
|---|---|---|---|---|---|
| `asb.vlm` | ±10° | ±10° | 0–0.3 | — | AeroForge policy for a linear inviscid method; incompressible: at M = 0.3 the isentropic stagnation density rise (1 + 0.2M²)^2.5 − 1 = 4.6 % |
| `asb.aerobuildup`, `asb.liftingline` | ±20° | ±20° | 0–0.3 | 3.1e2–3.0e8 | α: AeroSandbox's post-stall blend threshold; Mach: AeroForge-verified range only (AeroSandbox models more); Re: ±2σ of NeuralFoil's training inputs in ln Re (from the shipped npz; a moment interval, not a support bound) |
| `neuralfoil` | ±20° | — | 0–0.3 | 3.1e2–3.0e8 | as above; plus per-point warnings when `analysis_confidence` < 0.5 (AeroForge policy) or M > M_crit |

## Known limitations (all also in the manifests)
1. **VLM**: inviscid/incompressible; no fuselage; control deflections not modelled (rejected).
   Cambered surfaces converge at first order in the chordwise panel size (D12, below): the
   error is estimated and flagged (`asb.vlm_camber_discretisation`), not corrected. An
   ill-conditioned influence matrix is flagged (`asb.vlm_lattice_ill_conditioned`) and a
   non-physical result raises `SolverError`.
2. **AeroBuildup — induced drag acts at the reference point.** `run()` adds `D_induced` to the
   force but not the moment, so moments do not transfer rigidly:
   `Cm2 = Cm1 + Δx/c̄ (CL cos α + CD sin α − CDi sin α cos β)`, `Cn2 = Cn1 + Δx/b (CY + CDi sin β)`
   (test reproduces this to 1e-9). Consequence: the neutral point depends slightly on the
   reference (measured 14.3 mm NP shift for a 1.75 m reference move on the test aircraft at
   α = 4°; the derived prediction Δx·∂(CDi sin α)/∂α / CN_α gives 14.3 mm).
3. **AeroBuildup — sideslip symmetry defect.** For the mirrored half, the section sweep is
   computed from the starboard quarter-chord direction, so under β the normal Mach passed to
   NeuralFoil is wrong on swept/tapered surfaces. With `include_wave_drag=False` (Mach 0 to
   NeuralFoil) symmetry is exact; with the default it is broken at the 6e-5 relative level at
   M ≈ 0.12 (grows with Mach). Candidate upstream bug report.
4. **AeroBuildup** has no wing–tail downwash or interference; empirical finite-wing factors.
5. **LiftingLine** ignores body rates in the circulation solve (rates rejected; rate
   derivatives NaN); one linear solve with fixed 2π slope.
6. **Flaps via NeuralFoil** (2-D adapter, AeroBuildup, LiftingLine): effective-α shift only —
   the flap's own nose-down Δcm is absent (measured Δcm = +0.0007 for 5° on a 25 % flap vs
   thin-airfoil −0.057). Flap/elevator Δcm in tables therefore comes only from lift × arm.
   3-D consequence (verification D5): a TE-down flap on a tailless wing gives ΔCm ≥ 0 about
   c/4 (+0.00203 AeroBuildup, +0.00051 LiftingLine, 5° flap η 0.05–0.45). Every AeroBuildup /
   LiftingLine run with a deflection carries the `unvalidated` flag
   `asb.control_section_moment_missing` on the body moments the missing section moment
   reaches (**Missing section moment** below; re-check R5).

   **Missing section moment — which body moments it reaches.** AeroSandbox applies a section
   pitching moment along each strip's axis `h`, the y–z projection of the panel's quarter-chord
   line (`Wing._compute_frame_of_section`; AeroBuildup `M_direction_g`, LiftingLine
   `bound_leg_YZ`), so `h_x = 0` for every orientation, sweep and taper. The missing moment of
   a deflected panel of the defined half is `M_s = m h`. The port half of a mirrored surface is
   the reflection `R = diag(1, −1, 1)`; a moment is a pseudovector (`M → det(R) R M = −R M` for
   a mirror image), so the port moment is `M_p = −s R M_s`, with `s = +1` for a symmetric
   (mirror-image) pair and `s = −1` for an antisymmetric pair. The pair sums to
   `(I − s R) m h`:
   * symmetric pair (elevator, flap, elevator channel of an elevon or ruddervator):
     `diag(0, 2, 0) m h` → **Cm** only (`2 m h_y`);
   * antisymmetric pair (aileron, rudder, their channels on mixed surfaces):
     `diag(2, 0, 2) m h` → **Cn** (`2 m h_z`; Cl would need `h_x`, which is 0);
   * unmirrored panel: `m h` → **Cm** (`h_y`) and **Cn** (`h_z`).
   Structural → body axes is `diag(−1, 1, −1)` (signs only). A body moment is flagged when
   its per-half component is ≥ 0.01 (1 % of the section moment;
   `asb3d.SECTION_MOMENT_REACH_MIN`). So an aileron on a 10° dihedral wing flags Cn (0.17)
   and not Cm (0), a flap flags Cm, a fin rudder Cn, and an aileron on a flat wing nothing
   (the halves cancel exactly). Re-check estimate for the 10° case: the missing Cn is ≈ 25 %
   of the solver's aileron ΔCn, scaling with sin Γ, so the 1 % cut corresponds to ≈ 1.5 % of
   that ΔCn (Γ ≈ 0.6°).
8. **LiftingLine — coplanar control wakes** (verification D4, band re-derived for re-check
   R4). Trailing legs run along +x from every strip edge with a 1e-8 m core; a downstream
   lifting line near the edge legs of a deflected surface sees a steep (on the leg: singular)
   downwash, and the control cross-coupling then depends on the discretisation. Runs with a
   deflection whose edge legs pass (y–z distance) within **0.75 × max(the deflected surface's local
   chord at the leg's origin, the downstream surface's local chord at the closest point)** (0.5 ×
   the deflected chord before the round-3 fix N6; the downstream chord since round 5, Q7) of another surface's quarter-chord line downstream carry the
   `unvalidated` flag `asb.liftingline_coplanar_control_wake` on all six coefficients
   (`asb3d.COPLANAR_WAKE_BAND_CHORD`). The upstream behaviour itself is not changed.

   *Why that length scale.* The edge leg's strength is ΔΓ = ½ V c Δc_l, so the induced angle
   at distance d is ≈ c Δc_l / (4π d): a function of d/c. The previous band, 0.1 × the
   *reference* chord, flipped with a pure normalisation change (re-check). The strip spacing
   is not the scale either (below).

   *Resolution sweep* (`validation/scripts/aero_coplanar_wake_sweep.py`, 2026-12-10,
   AeroSandbox 4.2.10; flap 5°, α 2°; reference = spanwise resolution 128; offsets in wing
   chords). Re-check geometry A (wing chord 1 m, flap η 0.05–0.45, tail chord 0.8 m 4 m aft),
   flap ΔCm:

   | offset / c | res 4 | res 8 (default) | 16 | 32 | 64 | 128 | err 8 | err 16 | err 32 |
   |---|---|---|---|---|---|---|---|---|---|
   | 0 | 0.01832 | 0.15310 | 0.13795 | 0.03296 | 0.03906 | 0.03704 | +313 % | +273 % | −11.0 % |
   | 0.01 | 0.02713 | 0.12997 | 0.05744 | 0.06742 | 0.06220 | 0.05948 | +119 % | −3.4 % | +13.4 % |
   | 0.05 | 0.05606 | 0.08123 | 0.06341 | 0.06181 | 0.06008 | 0.05929 | +37.0 % | +7.0 % | +4.2 % |
   | 0.1 | 0.06860 | 0.07177 | 0.06332 | 0.06081 | 0.05942 | 0.05870 | +22.3 % | +7.9 % | +3.6 % |
   | 0.2 | 0.07206 | 0.06573 | 0.06135 | 0.05915 | 0.05798 | 0.05737 | +14.6 % | +6.9 % | +3.1 % |
   | 0.5 | 0.06253 | 0.05800 | 0.05536 | 0.05387 | 0.05307 | 0.05265 | +10.2 % | +5.1 % | +2.3 % |
   | 1 | 0.05039 | 0.04760 | 0.04589 | 0.04492 | 0.04439 | 0.04412 | +7.9 % | +4.0 % | +1.8 % |

   Away from the leg the convergence is first order (error halves per doubling). Criterion,
   fixed by the re-check before it ran: an offset is converged at resolution N when its error
   is ≤ 2× the error at 1 chord. Smallest converged offset d* (every larger offset up to 1
   chord also converged) and the largest error ratio at offsets ≥ 0.5 chord, seven geometries:

   | geometry | d*/c at N = 8 / 16 / 32 | d* in strip widths at the leg | max ratio at ≥ 0.5 c |
   |---|---|---|---|
   | A re-check | 0.20 / 0.01 / 0.10 | 0.82 / 0.04 / 1.83 | 1.29 |
   | B leg mid-tail (flap η 0.15–0.45) | 0.50 / 0.50 / 0.50 | 1.74 / 3.42 / 6.80 | 1.71 |
   | C = A scaled ×2 | 0.20 / 0.01 / 0.10 | 0.82 / 0.04 / 1.83 | 1.29 |
   | D tail chord 0.4 m | 0.20 / 0.02 / 0.10 | 0.82 / 0.18 / 1.83 | 1.27 |
   | E wing chord 2 m | 0.15 / 0.10 / 0.10 | 1.23 / 1.76 / 3.67 | 1.25 |
   | F = B, offsets to 2 c | 0.40 / 0.40 / 0.40 | 1.39 / 2.73 / 5.44 | 1.71 |
   | G tail chord 1.6 m | 0.20 / 0.15 / 0.15 | 0.82 / 1.32 / 2.75 | 1.29 |

   So d* ≤ 0.5 c in every case, independent of resolution, while in strip widths it ranges
   0.04–6.8: the band is set at 0.5 c. Caveats: (i) the 1-chord reference is itself 6–9 % off
   at the default resolution 8; relative to a 2-chord reference, geometry F reaches 2.9× at
   0.5 c (14.6 % vs 5.1 %), i.e. the mid-tail case keeps a smooth, converging but larger
   discretisation error out to about 1 c; (ii) below 0.5 c the results are erratic at low
   resolution (geometry B res 8 changes sign below 0.04 c); (iii) seven synthetic geometries,
   one flap size and one angle of attack.
9. **AeroBuildup elevator power unverified**: 5° elevator ΔCm −0.295 vs −0.224 from a
   thin-airfoil-effectiveness × lifting-line-tail estimate (+32 %; verification report §1).
10. **Mixed-channel commands** (re-check R2). An elevon or ruddervator commanded on both
   channels at once is two co-located AeroSandbox surfaces per section. AeroSandbox
   (kulfan_airfoil.py) adds their effective-α shifts (exact superposition) but multiplies their
   profile-drag factors `2 + (δ/11.5)² − √(1 + (δ/11.5)²)` instead of evaluating the factor at
   the combined deflection; the two halves then carry different drag errors. Measured by the
   re-check (rectangular elevon wing, δe 4°, δa 2°, against the same deflection entered on
   explicit halves): ΔCn off by 19 % (LiftingLine) and 14 % (AeroBuildup); CL, Cl, Cm within
   1e-3. Such runs carry the `unvalidated` flag `asb.control_mixed_channel_drag` on CD and on
   the moments a drag error at the section reaches (`r × ΔD x̂ = ΔD (0, r_z, −r_y)`: Cm if
   |r_z| ≥ 0.01 |r_yz|, Cn if |r_y| ≥ 0.01 |r_yz|). Tables are not affected: they command one
   channel per block. A superposition fix (one surface per half at the combined deflection)
   is exact only on explicit halves, which AeroBuildup misreads for swept wings (item 11), so
   the result is flagged rather than re-represented.
11. **AeroBuildup and explicitly two-sided wings** (re-check R3). AeroBuildup computes the
   wing-level MAC, taper, mean sweep and mean dihedral from the first to the last
   cross-section (aero_buildup.py `wing_aero`), so a swept or tapered wing entered tip to tip
   was analysed as unswept and untapered (20.6° LE sweep, taper 0.4, α 3°: CL +2.6 %, CD
   +3.8 %, Cm +1.7 %, aileron ΔCl +0.5 %). The AeroBuildup adapter now re-represents such a
   wing as a mirrored wing before solving when this is exact (`asb3d.as_mirrored_wing`): the
   cross-sections, read left tip → right tip, are pairwise mirror images (LE reflected; chord,
   twist and airfoil equal; tolerance 1e-9 of the wing size) and every deflected surface has a
   partner with the same hinge and equal (symmetric pair) or opposite (antisymmetric pair)
   AeroSandbox deflection. This holds because a left panel's local normal is the reflection of
   its right partner's on a wing entered left → right, which is AeroSandbox's `symmetric`
   semantics; undeflected surfaces are dropped (factor exactly 1, α shift exactly 0). A centre
   panel crossing y = 0 is split at its midpoint (linear loft, mirror-image ends: exact).
   Measured: identical coefficients to round-off for the swept, tapered wing, base and
   aileron (tests). When no exact mirrored form exists (one aileron deflected alone, an
   asymmetric planform) and the wing crosses y = 0 and is not straight (constant chord, LE x
   and LE z, for which both representations give the same parameters), the result carries the
   `unvalidated` flag `asb.aerobuildup_unmirrored_wing_planform` on all six coefficients.
   LiftingLine and VLM build the same vortex system either way and are not affected (1e-9).
   A converted wing is then subject to the mirrored-half sideslip limitation (item 3), like
   any mirrored wing.
7. All three 3-D methods are quasi-steady: no α̇ derivatives; no propeller slipstream; no
   ground effect; Mach > 0.3 not verified by AeroForge.

## Round-3 fixes (N1–N6, implementer, 2026-12-10)
Defects from the round-3 re-check (validation/reports/aero-adapters-verification.md, "Round-3
re-check"). Measured numbers are in the report, "Implementer resolution of the round-3
re-check"; regression tests in `tests/test_solvers_r3_fixes.py`.

**N1 — mirrored surface near y = 0.** Rejected with `SolverInputError` when the whole
leading-edge trace is within 5 % of the largest chord of y = 0 and outside the in-plane
tolerance (1e-6 c). See "Surfaces in the plane of symmetry" above. Consistent with the model
layer of `feat/model-graph` (934b878), which rejects the exactly-in-plane case at validation.

**N2 — result identity.** `_asb.ADAPTER_VERSION` (2) and `_asb.implementation_fingerprint`
are reported in every 3-D result's `settings` and enter the aero-table `inputs_hash` (also
for native AeroSandbox input, whose hash had no adapter component). The fingerprint is a
sha256 over the bytecode, names and constants of the adapter class hierarchy and of the
modules `_asb`, `asb3d`, `translate`, `database`, computed at call time, so any change of
adapter behaviour (including a monkeypatch) changes the hash; the version is bumped by hand
for changes that bytecode does not show.

**N3 — mirrored root on y = 0 with dihedral.** For a canonical model, VortexLatticeMethod and
LiftingLine solve such a wing tip to tip (`asb3d.unfold_mirrored_root`): port xsecs are the
x–z reflections (equal chord, twist, airfoil; port control deflections: symmetric controls
keep the value, others change sign — AeroSandbox's own port-half rule), and the root becomes
an interior xsec whose section is the geometry module's joint (mitre with κ = 2Γ). The
mirrored and the tip-to-tip model then give identical coefficients (1e-9, tested at two
resolutions, both solvers), and VLM converges monotonically (cambered AR-10 wing, 4°: CL
0.42802 / 0.42328 / 0.42090 / 0.41996 at 10 / 20 / 40 / 80 strips; before: +0.40 / +1.09 /
+7.77 / −6.23 % against the tip-to-tip form). Native AeroSandbox input is solved as given
and flagged unvalidated (`asb.mirrored_root_overlap`, all six coefficients) when the root is
cambered or twisted. AeroBuildup analyses every wing as mirrored, so the exact form is not
available there; its residual is the root wedge (¼ c_r² |sin θ_r| tan Γ, relative to the
half area), flagged unvalidated above 0.1 % (`asb.aerobuildup_mirrored_root_area`; −2°
V-tail at 35°: 0.51 %). Camber alone gives no AeroBuildup error (it reads sections, not a
mesh).

**N4 — LiftingLine on swept surfaces (upstream).** AeroSandbox's LiftingLine (4.2.10,
`lifting_line.py`) puts the collocation points on the bound vortex and runs the trailing legs
along +x from the bound-vortex nodes. On a swept bound vortex the neighbouring legs pass at a
distance ∝ |d| sin Λ from each collocation point; their induced downwash sums like
sin Λ · ln N, so refinement does not converge at large sweep. *Correction (round 5, after the
round-4 re-check E-N4.2):* that is a heuristic, not a measurement. Measured: at 30° sweep CL is
−7.9 % (resolution 8) → −18.6 % (128) against VLM and still falling at 256; at 1.5° the change
128 → 256 is −0.28 % (AR 6) / −0.18 % (AR 10) and 256 → 512 −0.07 % / −0.06 %, decelerating
(5°: −1.04 % then −0.61 %). Unbounded growth is not visible at small sweep up to 512. No adapter-side fix keeps LiftingLine's model
(moving the collocation points off the bound vortex makes it a different method, which is what
VLM is), so the limitation is declared and flagged: quarter-chord sweep above
`LL_SWEEP_LIMIT_DEG` = 1.5° on any panel → `asb.liftingline_swept_unconverged`, unvalidated,
all six coefficients. Study (`validation/scripts/aero_r3_ll_sweep_study.py`, result
`validation/reports/aero-r3-ll-sweep-study.json`; NACA 0012, α 4°): CL drift between
resolution 8 and 128:

| quarter-chord sweep | AR 3 | AR 4 | AR 6, λ 0.4 | AR 10 |
|---|---|---|---|---|
| 0° | 3.68 % | 3.27 % | 1.70 % | 2.12 % |
| 1.5° | 4.54 % | 3.95 % | 2.34 % | 2.40 % |
| 2° | 4.91 % | 4.24 % | 2.61 % | 2.52 % |
| 5° | — | 6.54 % | 4.67 % | 3.44 % |
| 30° | — | — | 23.69 % | 13.20 % |
| −10° | 8.22 % | 6.71 % | 4.18 % | 3.28 % |

Unswept, the drift is ordinary discretisation error (128 → 256 changes CL by ≤ 0.13 %);
with sweep it keeps growing (30°, AR 10: 0.2785 / 0.2613 / 0.2460 / 0.2394 at 8 / 32 / 128 /
256 against VLM 0.304 at 40 × 12). The sweep-induced part (drift minus the unswept drift of the
same planform) is ≤ 0.86 % of CL at 1.5° on the four planforms sampled there (AR 3–10) and up
to 1.23 % at 2° (AR 3; AR 8 and 12, sampled at 1° and 2° only: ≤ 0.63 % at 2°), so 1.5° is
the limit. Use `asb.vlm` for swept surfaces. Nothing was reported upstream.

**N5 — twisted kinks.** The translation writes the geometry module's mitre section at kinks
(item 1 of the geometry agreement above), and VortexLatticeMethod / LiftingLine re-mesh the
panels from the panel-frame sections (item 2). Winglet (κ 75°, θ −2°, α 4°): AeroBuildup CL
0.55704 → 0.54127 (−2.8 %, the mitre section's larger incidence); VLM at the default
resolution 0.46465 → 0.46417, and it now converges monotonically. *Correction (round 5):* the
sequence first given here (0.46033 / 0.45779 / 0.45664 / 0.45626 at 8 / 16 / 32 / 64 strips)
does not reproduce at chordwise 10 or 4 (round-4 re-check) and is withdrawn. Measured at the
default chordwise resolution 10, α 4°, after the round-5 fixes: 0.46525 / 0.46266 / 0.46154 /
0.46112 / 0.46104 at 8 / 16 / 32 / 64 / 128 strips (see "Round-5 fixes", Q6, for 160–256).
The re-check's reference for this case (the mitre xsecs solved by AeroSandbox's own
subdivision, VLM CL 0.44133) carries the subdivision leak of item 2 (−4.9 %). A kink station
closer to its neighbour than the mitre's trim length `c |−X sin θ + y_c cos θ| tan(κ/2)` is
dropped (the geometry module trims those panel ends to the mitre plane).

**N6 — coplanar-wake band.** Re-derived with the round-2 criterion (error at every unflagged
offset ≤ 2 × the error at one chord, resolutions 8, 16, 32 against 128) on nine unswept
geometries: the implementer's A–G and the re-check's K and L
(`validation/scripts/aero_r3_band_study.py`, `validation/reports/aero-r3-band-study.json`).
A–G need no more than 0.5 local chords; L needs 0.63, K 0.714 (resolution 32: the error ratio
at 0.85 c_e is 1.77, at 0.8 c_e 2.09). The band is now 0.75 local chords. On K the first
unflagged offset is 0.9 c_e (inboard leg chord 1.41 m): error 0.342 % against 0.271 % at
1 c_e (resolution 16 vs 64, ratio 1.26); the old first unflagged offset 0.6 c_e (ratio 2.44)
is now flagged. The swept re-check geometries H–J are covered by the N4 flag.

## D12: AeroSandbox VLM on cambered wings (implementer, 2026-12-10)
Reported by the AVL/XFOIL round-2 verification (`verify/avl-xfoil-r2`, report §14, test
`verify_avl_xfoil_r2_crossval.py::test_asb_vlm_cambered_wing_converges_under_chordwise_refinement`).
The report found two things: CL does not converge under chordwise refinement, and it goes
singular on fine lattices (CL 629–8844) with no warning. They have different causes. Measured
on the verifier's wing (rectangular, chord 1.3 m, span 10 m, 3° dihedral, NACA 2412, α 2°,
the verifier's reference), AeroSandbox 4.2.10. Scripts are in the session scratch, and the
regression tests are in `tests/test_solvers_r3_fixes.py` (`test_d12_*`).

**1. Singular lattices are re-check N3, now fixed.** Before the fix the canonical mirrored
wing was passed to AeroSandbox with its root section on y = 0. The mirrored copy's root
panels then coincide with the originals. On a cambered, dihedral wing a collocation point
falls next to another horseshoe's trailing leg (core 1e-8 m), and the influence matrix becomes
near-singular. Since N3 the adapter unfolds the canonical wing tip to tip, so the overlap
cannot reach the solver from a canonical model.

| n × n panels per section | 16 | 26 | 28 | 30 | 32 |
|---|---|---|---|---|---|
| CL before (717f4bf), canonical model | 0.32901 | 628.72 | 896.16 | 222.89 | 8844.4 |
| CL after, canonical model | 0.32467 | 0.32757 | 0.32791 | 0.32822 | 0.32849 |
| Native mirrored input after: result | 0.32901 (N3 flag) | `SolverError` | `SolverError` | `SolverError` | `SolverError` |
| Native, guard disabled: κ₁ | — | 9.64e5 | 1.49e6 | 4.29e5 | 4.6e7 |

**2. Detection.** This covers native AeroSandbox input and any other route to a singular
lattice.
* **Non-physical guard.** Every VLM solve raises `SolverError` when CL, CD or CY is non-finite
  or exceeds 4π × lifting area / S_ref, or when a moment coefficient is non-finite. A potential-
  flow lattice cannot exceed that bound, because a flat plate's sectional cl is at most 2π
  per radian over a ±10° domain.
* **Condition check.** Each base solve (perturbed derivative solves excluded) rebuilds the
  influence matrix with AeroSandbox's own kernel, trailing direction and core. It factorises
  the matrix and estimates the 1-norm condition number κ₁ with LAPACK `dgecon`. Above 3e5 the
  result carries `asb.vlm_lattice_ill_conditioned` (unvalidated).
* **Strip / offset check (round 5, Q6).** The same flag is set when the smallest ratio of a
  horseshoe's bound-leg width to its collocation point's offset from the trailing-leg plane is
  below 0.25 (`asb3d.LATTICE_STRIP_RATIO_MIN`), the measured onset of the near-singularity,
  which κ₁ does not show (see "Round-5 fixes", Q6).
* **Why κ₁ and not the residual.** The residual of the solved system is tiny even for the
  garbage results, so it does not separate the cases. κ₁ does: regular lattices stay below
  5.7e4, and the pathological ones measured 4.3e5 or more (table below).
* **Cost.** One extra influence-matrix build and LU factorisation per base solve; see the
  measurements below.

Condition numbers κ₁ on regular lattices (α 4°, n × n panels per section; the AeroSandbox
kernel; maximum over the configurations in each column):

| n | 4 | 8 | 16 | 32 |
|---|---|---|---|---|
| Conventional wing + tail + fin | 661 (N 208) | 1.39e3 (832) | 6.26e3 (3328) | 2.63e4 (13 312) |
| Same, twin fins | 634 | 1.30e3 | 7.14e3 | 2.43e4 |
| Example aircraft | 7.59e3 (240) | 7.89e3 (960) | 2.31e4 (3840) | **5.65e4** (15 296) |
| Coplanar-tail band geometry K (tail at 0 / 0.9 c_e) | 142 / 115 | 464 / 281 | 3.97e3 / 510 | 8.02e3 / 1.65e3 |
| Winglet, V-tail −2°, 30° sweep, dihedral 2412, D12 wing, four orientation cases | ≤ 67 | ≤ 324 | ≤ 443 | ≤ 2.23e3 |

The singular D12 lattices measured 4.29e5 to 4.6e7 (table in 1), so the 3e5 threshold sits
between the two groups with a factor of 5 on the regular side. κ₁ grows roughly linearly with
N, so very large regular lattices could eventually cross it; the flag message says so
implicitly ("change the resolution or the geometry").

The diagnostic costs another dense build and factorisation of the N × N matrix. Measured under
machine load 10–20: 0.02 s at N 832, 0.46 s at N 3840, 28 s at N 13 312 and 123 s at N 15 296.
*Correction (round 5, after the round-4 re-check):* the 123 s is not the diagnostics' cost but
swapping. AeroSandbox's own `run()` holds about 30 N² float64 temporaries (≈ 58 GiB at
N 15 296, on a 48 GiB machine); the re-check measured the diagnostics at 0.82 × `run()` at
N 8192. Since round 5 the adapter's own VLM (`lean_vortex_lattice_class`, identical results)
holds one N × N matrix and the diagnostics reuse its LU factors: N 832 / 3840 / 8192 → solve
0.12 / 2.18 / 11.0 s, diagnostics +0.05 / +0.74 / +2.79 s, peak RSS 0.35 / 1.21 / 2.94 GiB
(NACA 0012 AR-10 wing, 16 chordwise panels, load ≈ 50).

**3. No convergence option.** AeroSandbox's `VortexLatticeMethod` has no lattice-convergence
option or check (its constructor takes resolutions, spacing functions, the trailing-leg
alignment and the core radius only). AVL is different: its adapter has one. The adapter
therefore reports non-convergence through the two flags above and through the estimate in 4.

**4. Root cause of the slow chordwise convergence (AeroSandbox source).**
`vortex_lattice_method.py` (4.2.10), `run()`:
* Lines 219–223 take each panel's normal from the cross product of its diagonals, so the
  normal follows the mean camber slope over the panel.
* Lines 231–233 put the collocation point at the panel's ¾ chord, where the boundary condition
  uses that normal.

On a curved camber line the slope at the ¾ point differs from the panel mean by O(h) in the
chordwise panel size h. The boundary-condition error, and with it the CL error, is therefore
first order. On a flat camber line the two slopes are equal, which is why NACA 0012 converges
at second order.

**Proof.** AeroSandbox's own lattice and kernel were re-solved with every normal taken from
the analytic camber slope at the collocation point (`test_d12_camber_estimate_matches_an_exact_re_solve`;
flat AR-10 rectangle, chord 1 m, NACA 2412, α 2°, 8 spanwise, cosine chordwise spacing):

| Chordwise panels | 4 | 8 | 10 | 16 | 32 | 64 |
|---|---|---|---|---|---|---|
| AeroSandbox CL | 0.31758 | 0.34011 | 0.34459 | 0.35123 | 0.35677 | 0.35972 |
| Adapter estimate ΔCL | +0.04775 | +0.02219 | +0.01732 | +0.01085 | +0.00494 | +0.00197 |
| CL + ΔCL | 0.36533 | 0.36230 | 0.36191 | 0.36208 | 0.36171 | 0.36169 |
| Re-solve with slope at the collocation point | 0.36546 | 0.36254 | — | 0.36221 | 0.36185 | 0.36182 |

* The estimate halves at each chordwise doubling, as a first-order error should. Linear
  spacing behaves the same (+12.8 / +6.2 / +3.0 / +1.2 / +0.57 % at 4 / 8 / 16 / 32 / 64).
* For NACA 0012 the estimate is exactly zero, and CL changes by less than 2e-5 between 4 and
  64 panels.
* The re-solved CL converges to within 0.1 % from 8 panels upward.
* A small extra effect: AeroSandbox derives the camber line from the airfoil coordinates.
  That line gives a CL 0.87 % above the analytic NACA mean line, which is separate from the
  convergence order.

**The adapter's response.**
* `lattice_diagnostics` computes the first-order effect of switching to the slope at the
  collocation point, using the LU factors already built for the condition check. It returns
  ΔCL and ΔCm in the adapter's coefficient definition.
* Results with |ΔCL| > 1 % of CL or |ΔCm| > 0.002 carry `asb.vlm_camber_discretisation`
  (unvalidated), with the estimate in the message.
* The result itself is not corrected. The estimate is first order in the slope change, and
  its accuracy beyond the cases measured here is not established.

**On the verifier's wing** (spanwise 4):

| Chordwise panels | 4 | 10 | 16 | 32 |
|---|---|---|---|---|
| CL | 0.30077 | 0.32633 | 0.33260 | 0.33782 |
| Estimated ΔCL | +14.9 % | +5.0 % | +3.1 % | +1.4 % |

* The verifier's criterion (16 vs 32 within 1 %) still fails numerically, at 1.57 %. The
  defect is not removed, only reported: every one of these results is flagged.
* NACA 0012 on the same wing: 0.16422 / 0.16427 / 0.16427 / 0.16427, not flagged.
* At the default resolution (10 × 10) cambered wings are typically flagged. Cross-validation
  of cambered-wing CL against this VLM needs ≥ 64 chordwise panels or the estimate.

## Round-5 fixes (Q1–Q7, T1; implementer, 2026-12-10)
Defects of the round-4 re-check (validation/reports/aero-adapters-verification.md, "Round-4
re-check"). `ADAPTER_VERSION` 3. Tests: `tests/test_solvers_r5_fixes.py` and the verifier's
round-4 tests, whose strict-xfail markers were removed for Q1–Q6.

**Q1–Q3 — the inputs hash and the implementation fingerprint.** The fingerprint
(`_asb.implementation_fingerprint`) now hashes live values, not only bytecode: the manifest
(validity domain, limitations, every field), default arguments and keyword defaults, closures,
class hierarchies, module-level constants and the AeroForge modules the adapter reaches
(`_asb`, `asb3d`, `translate`, `database`, `solvers.base`, `solvers.execution`,
`solvers.registry`). The solver distributions enter as an identity (`_asb.dependency_identity`):
AeroSandbox and NeuralFoil with a SHA-256 over every file their RECORD lists (NeuralFoil's
weights included), CasADi, NumPy and SciPy with the SHA-256 of their RECORD. Versions are also
in the run settings and the table provenance ("dependencies"). The approach follows #18's
(RECORD-listed files, binary digests). Cost: 0.64 s on the first call of a process, then 10 ms
(the digests are cached per RECORD path, size and mtime; editing an installed file in place
during a running process is seen by the next process).

**Q4 — mirrored surfaces close to their mirror image.** The 5 % c rejection is about ambiguity
(one centre-line surface or a twin pair) and is unchanged; it is not an accuracy bound. The
accuracy criterion is now measured (`validation/scripts/aero_r5_near_plane_study.py`,
`validation/reports/aero-r5-near-plane-study.json`): error at default settings against VLM
80 × 20 (accepted if within 1 % of 40 × 20; the parallel-fin reference misses that by ≤ 0.2 pp,
and 160 × 20 moves it by 0.6 %), criterion 25 % (the re-check's Q4 requirement), on V-tails
(halves joined at y = 0, tip LE at y = d, height 1.5 c), parallel fin pairs (2d apart) and
low-aspect-ratio flat wings (semispan d), each with and without quarter-chord sweep.

CY error (α 4°, β 4°), quarter-chord-unswept families; Γ = dihedral of the half:

| V-tail d/c (Γ) | 0.051 (88°) | 0.1 (86°) | 0.25 (81°) | 0.5 (72°) | 1 (56°) | 1.5 (45°) | 2.5 (31°) | 4 (21°) | 6 (14°) | 10 (8.5°) |
|---|---|---|---|---|---|---|---|---|---|---|
| AeroBuildup | +95.9 % | +86.1 % | +69.0 % | +58.8 % | +58.4 % | +59.4 % | +52.8 % | +39.3 % | +25.1 % | +2.8 % |
| LiftingLine | +73.0 % | +68.6 % | +58.5 % | +47.4 % | +35.7 % | +28.9 % | +20.4 % | +13.4 % | +9.6 % | +8.8 % |
| VLM (10 × 10) | +6.4 % | +6.6 % | +6.5 % | +6.2 % | +6.0 % | +5.8 % | +5.1 % | +4.3 % | +3.6 % | +2.7 % |
| VLM CL (α 4°) | +105 % | +23.8 % | −1.2 % | −1.5 % | +0.6 % | +1.5 % | +1.8 % | +1.7 % | +1.4 % | +1.1 % |
| AeroBuildup CL | −93.3 % | −87.3 % | −73.4 % | −56.3 % | −31.7 % | −16.1 % | −2.2 % | +2.9 % | +3.9 % | +3.7 % |

| Parallel fins d/c (gap/height) | 0.051 (0.07) | 0.1 (0.13) | 0.25 (0.33) | 0.5 (0.67) | 1 (1.33) | 1.5 (2) | 2.5 (3.3) | 4 (5.3) |
|---|---|---|---|---|---|---|---|---|
| AeroBuildup | +81.2 % | +64.7 % | +37.2 % | +19.2 % | +10.1 % | +8.0 % | +7.0 % | +6.6 % |
| LiftingLine | +66.0 % | +60.2 % | +48.0 % | +39.3 % | +35.7 % | +35.3 % | +35.2 % | +35.3 % |
| VLM (10 × 10) | +5.0 % | +5.7 % | +6.6 % | +7.4 % | +7.9 % | +8.0 % | +8.1 % | +8.1 % |

Low-aspect-ratio flat wings: AeroBuildup within 6.6 %, VLM within 5.1 % at every semispan
0.051–4 c (LiftingLine is swept-flagged there). The swept families agree with these to ≤ 3 pp.

Derived regions (25 % crossing, linear between measured points), flagged unvalidated on all six
coefficients with the interpolated estimate in the message (`asb.*_mirrored_pair_interference`):
* AeroBuildup: gap/height < 0.6 (crossing 0.58 swept, 0.56 unswept) and Γ ≥ 13.8° (13.9°
  unswept). The re-check's +97 % at 5.1 % c and +59 % at 50 % c are inside.
* LiftingLine: gap/height < 0.6 and Γ ≥ 38.6°.
* VLM: halves joined (gap/height < 0.068, the smallest measured parallel gap, where VLM is fine)
  and Γ ≥ 86.2°: the small lift of a near-vertical V-tail at the default resolution.

Two further errors found by this study, LiftingLine on an isolated low-aspect-ratio fin
(+35 %) and AeroBuildup's V-tail CY at Γ 5.7° (−25.3 %), are measured and flagged below
("F-R5-1 … F-R5-3"). For a joined V-surface up to Γ 75° the Q4 flag's CY estimate now comes from
that study's (aspect ratio × Γ) table.

**Q5 — mirrored roots slightly off y = 0.** The fixed 1e-9 m test is replaced by the root
section's own crossing of the plane (`asb3d.root_crossing`, ≈ c |y_c cos θ − X sin θ| sin Γ,
from AeroSandbox's panel-normal root frame) plus a round-off scale
(`root_round_off` = max(1e-9 m, 64 ε × the largest coordinate)). A canonical root within that
distance is moved onto y = 0 and unfolded (warning `asb.mirrored_root_moved_to_plane`); native
input within it is flagged as overlapping. D12 wing (crossing 1.36 mm), VLM 16 × 16 / 32 × 32:

| y₀ | 0 | 2e-9 | 1e-4 | 1.3e-3 | 1.5e-3 | 3e-3 | 1e-2 | 5e-2 m |
|---|---|---|---|---|---|---|---|---|
| CL 16² | 0.32716 | 0.32716 W | 0.32717 W | 0.32726 W | 0.32535 | 0.32208 | 0.31344 | 0.29950 |
| CL 32² | 0.32946 | 0.32946 W | 0.32947 W | 0.32957 W | 0.32688 | 0.32208 | 0.31180 | 0.29793 |

(W: moved, warning.) Beyond the crossing the halves are a split wing with a real gap: a regular
lattice (1.4 mm: 0.32561 / 0.32729 / 0.32795 / 0.32841 at 16–64), whose lift falls with the gap
as two free root edges do in potential flow. The step at the crossing (−0.5 … −0.8 % at 16–64) is that
geometric difference, not a numerical one.

**Q6 — strips at twisted kinks and roots.** Mechanism (not the TE sliver): AeroSandbox's
trailing legs run straight along +x from the ¼-panel bound leg while the ¾-panel collocation
point follows the twisted or cambered surface, at an offset δ from the legs' plane. A strip much
narrower than δ makes the lattice singular, and cosine spacing makes the strips at every
section end O(1/n²) narrow; the near-null vector sits on the tip and root strips. A plain
twisted rectangle on AeroSandbox's own spacing goes singular too (NACA 0012, −4°, chordwise 4:
CL −0.07 % at 96 strips, −2.2 % at 128, sign change at 200). Fix in `presubdivided_wing`:
* a C¹ floor on the strip widths, `f(w) = w` for `w ≥ 2r`, `r + w²/(4r)` below, with
  r = `STRIP_OFFSET_RATIO_MIN` (1.0) × the collocation offset of the panel's end sections, the
  widths rescaled to the panel (AeroSandbox's cosine spacing unchanged where it does not bind:
  every default-resolution result is unchanged);
* at a twisted or cambered kink or unfolded root, a wedge strip against the mitre section
  (bisection for the smallest gap ≥ the offset), only where AeroSandbox's first cosine strip is
  narrower than the wedge.

| Strips (chordwise 10, α 4°) | 8 | 16 | 32 | 64 | 96 | 128 | 160 | 200 | 256 |
|---|---|---|---|---|---|---|---|---|---|
| V-tail −2°, before (re-check) | — | — | — | — | — | 0.07191 | 0.07177 | 0.06997 (−2.7 %, unflagged) | (240: 0.04745 F; 320: SolverError) |
| V-tail −2°, after | 0.0730612 | 0.0722401 | 0.0719647 | 0.0719236 | 0.0719132 | 0.0719086 | 0.0719063 | 0.0719048 | 0.0719040 |
| Winglet, before (re-check) | 0.46525 | 0.46267 | 0.46152 | 0.46113 | — | 0.46089 | — | 0.34161 F | SolverError |
| Winglet, after | 0.4652533 | 0.4626642 | 0.4615363 | 0.4611210 | 0.4610539 | 0.4610418 | 0.4610429 | 0.4610483 | 0.4610559 |

The V-tail converges monotonically to 256 with shrinking steps. The winglet decreases to 128
and then rises by 1.4e-5 (relative) to 256. That rise is not a lattice defect: every strip
keeps width/offset ≥ 0.5 (measured 0.94 / 0.71 at 128 / 256, κ₁ 1.8e3 / 2.1e3; V-tail 1.00 /
0.96, κ₁ 451 / 1.5e3), and with uniform spanwise spacing the same lattice reaches the same
value, 0.461072 at 320 strips. *Correction (fix round 6, R5-8):* two supporting statements made
here in round 5 do not reproduce and are withdrawn. "Uniform spacing converges monotonically":
the verifier's direct substitution (cosine replaced by uniform in `_panel_fractions` only) gives
0.4612811 / 0.4610611 / 0.4610674 / 0.4610731 / 0.4610729 / 0.4610721 at 64 … 320, i.e. +2.6e-5
(relative) from 128 to 200. "A plain twisted rectangle shows the same undershoot": the
verifier's twisted rectangle (unmirrored, NACA 2412, −2°) converges monotonically. What is
measured is a non-monotone residual of ≤ 3e-5 relative, under either spacing, around one
resolution-independent value (the cosine sequence stays below 0.461072 to 320). Accepted
(orchestrator ruling, round 5): the winglet's +1.4e-5 relative rise from 128 to 256 strips is a
residual of that size, not a singular lattice; the singular mechanism is fixed.

The lattice flag now also fires on the geometric onset (`LATTICE_STRIP_RATIO_MIN` 0.25, see D12
above). Measured on native lattices (cosine spacing, NACA 0012 θ −2°/−4°, NACA 2412 θ 0°/−2°,
chordwise 4 and 10, 8–256 strips): CL leaves the refinement trend by 0.05–0.8 % once the
ratio is ≤ 0.14 and by sign changes below 0.08; nothing measurable at ≥ 0.217. κ₁ does not
separate these (−1.1 % against 48 strips at κ₁ 5.3e3 while regular lattices reach 5.65e4), so
it cannot be thresholded by error; it stays as the gross detector (3e5).

**Q7 — coplanar band length.** `0.75 × max(c_e, c_d)` with c_d the downstream surface's local
chord at the closest point. Canard flap (c_e 0.4 m) ahead of a wing (c_d 1.5 m), LiftingLine
flap ΔCL error against resolution 128:

| d (m) | 0.30 | 0.40 | 0.80 | 1.12 | 1.20 | 1.50 | 2.0 | 3.2 | 4.8 | 8 | 16 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| res 8 | +27.5 % | +26.5 % | +15.9 % | +10.5 % | +9.6 % | +6.8 % | +4.1 % | +1.7 % | +1.0 % | +0.9 % | +1.0 % |
| res 16 | +14.2 % | +11.3 % | +6.6 % | +4.5 % | +4.1 % | +3.0 % | +1.8 % | +0.8 % | +0.5 % | +0.5 % | +0.5 % |
| res 32 | +4.9 % | +4.4 % | +2.7 % | +1.9 % | +1.7 % | +1.2 % | +0.8 % | +0.4 % | +0.2 % | +0.2 % | +0.2 % |

The excess over the far-field error decays over ≈ 0.8 m ≈ 0.5 c_d. With the band on c_e the
first unflagged offset (0.3 m) had 4.0× the error at one length (1.5 m); with max(c_e, c_d) it
is 1.125 m, at 1.54 / 1.50 / 1.58× (resolution 8 / 16 / 32), meeting the round-2 criterion
(≤ 2×). ΔCm is within 1 % everywhere. On every earlier geometry c_e ≥ c_d, so the band is
unchanged there.

**T1 — test hygiene (verifier's tests).** The N5 and N3 VLM comparisons now use an independent
geometry-faithful reference (AeroSandbox's own cosine subdivision of each panel between its
panel-frame sections, the mitre section at the kink; built in the test, no strip floor or
wedge) and no longer count the camber flag: winglet VLM 0.46448 vs 0.46459 (−0.02 %), V-tail
0.10922 vs 0.10906 (+0.14 %) at the default resolution; the old reference was −5.0 % / −19 %
off. `_N5_REF_LEAK` (no defect id) is removed with it. The N6 strict xfail tested an offset that
has been flagged since round 3; it now tests the first unflagged offset 0.9 c_e and passes.

**VLM memory.** `lean_vortex_lattice_class()` is AeroSandbox's `VortexLatticeMethod` with
`run()` re-implemented: the same functions and expressions, kernels evaluated in row blocks
(every matrix element is the same expression), one LU factorisation kept for the diagnostics.
Against AeroSandbox's `run()` over 48 cases (4 aircraft; α, β and rates; trailing legs along x
and along the wind; 6 × 5 and 10 × 10): worst relative difference 3.4e-12 in Γ, the six
coefficients and the panel forces. Memory ≈ N² instead of ≈ 30 N².

**F-R5-1 … F-R5-3: aspect ratio, shallow V-surfaces, junctions (round-5 follow-up).** Study
`validation/scripts/aero_r5_low_ar_study.py`, data `validation/reports/aero-r5-low-ar-study.json`.
It uses the same criterion as Q4, fixed before the run: error at default settings against VLM
80 × 20 ≤ 25 %. The conditions are α 4°, β 4°, NACA 0012, with the quarter-chord line unswept.
The 80 × 20 reference misses the 1 %-of-40 × 20 rule by ≤ 0.46 pp on low-aspect-ratio fins; at
160 × 20 it is within 0.7 % on five rows, including the worst one. Spanwise convergence is first
order, so against the value extrapolated from 80 / 160 / 320 the 80 × 20 reference is 1.0–1.4 %
off on these fins (+1.40 % at AR 0.5, +1.18 % at 1.25, +0.98 % at 2.9; +0.80 % on a V; round-5
re-check, E4), not 0.7 %. No flag decision changes: none of the measured errors lies within
that distance of 25 %.

Aspect ratio (`asb3d.surface_metrics`) is span² / area of the lifting surface. A mirrored wing
with gap/height < 0.6 is one surface (2ℓ, 2S); any other wing or half has span ℓ and area S. A
*junction* (`surface_junctions`) is a free end of one wing whose ¼- and ½-chord points lie
within 5 % of its chord of another wing's chord surface.

* **F-R5-1, `asb.liftingline_low_aspect_ratio`** (unvalidated; CY, Cl, Cn when every flagged
  surface is fin-like, |Γ| ≥ 60°, otherwise all six).
  LiftingLine over-predicts a low-aspect-ratio surface's normal force by about the same amount
  whatever its orientation: fins (CY), flat wings (CL), 45° surfaces and twin fins. *Correction
  (fix round 6, R5-5):* they do not agree within 2 pp. Aspect ratio is the driver, but at each
  aspect ratio 1 … 12 the four families spread 3.2 … 6.0 pp in this study (flat wings lowest),
  and 3.4 … 16 pp in the verifier's families (up to 16 pp at AR ≤ 0.6). The table takes the
  largest (fins), so it over-flags rather than under-flags: flat wings, whose own error crosses
  25 % at AR ≈ 2.3, are flagged up to 2.77. Largest error per aspect ratio:

  | AR | 0.5 | 0.75 | 1 | 1.5 | 2 | 2.5 | 3 | 4 | 6 | 8 | 12 |
  |---|---|---|---|---|---|---|---|---|---|---|---|
  | LiftingLine | +79 % | +65 % | +54 % | +41 % | +33 % | +27 % | +23 % | +18 % | +13 % | +10 % | +7 % |

  **Region:** free surface, AR < 2.77. The finding's fin (AR 1.76) has an estimate of +36 %
  against +35.3 % measured. A fin end-plated at its root (by a tailplane) is flagged from the
  junction table: +27 … +30 % at AR 1, +18 … +22 % at 1.5, so the region is AR < 1.13 … 1.29
  depending on the plate. A T-tail fin's error is ≤ +16 %, so it has no region at AR ≥ 1; below
  AR 1 the free-surface value is used. The aspect-ratio-1.5 fin of `conventional()` sits on its
  tailplane and is not flagged: aircraft CY is +10.5 … +11.8 %. (Fix round 6: the junction rows
  now reach AR 0.5, and outside their measured domain the free-surface value decides; see
  R5-4 below.)
* **F-R5-2, `asb.{aerobuildup,liftingline,vlm}_vtail_cy`** (unvalidated; CY, Cl, Cn). These
  apply to a mirrored surface with joined halves and 0 < Γ < the Q4 threshold (13.8°, 38.6°,
  86.2°); above it the Q4 flag applies.

  The surface's own CY vanishes as Γ → 0. AeroBuildup and LiftingLine keep a finite side force
  on a flat wing, where VLM gives none (AR 8, λ 0.5: CY +0.0038 and −0.0019). Their relative CY
  error therefore grows without bound towards Γ = 0 and changes sign on the way. Measured errors
  at AR 2 … 64 × Γ 1 … 75° (`VTAIL_CY_ERRORS`, λ 0.5; at AR 8, the larger of λ 0.5 and 1):

  | AeroBuildup CY | Γ 1° | 2° | 3° | 4° | 5° | 6° | 8° | 10° | 14° |
  |---|---|---|---|---|---|---|---|---|---|
  | AR 2 | −195 % | +152 % | +154 % | +149 % | +144 % | +140 % | +134 % | +130 % | +124 % |
  | AR 8 | −1586 % | −283 % | −85 % | −25 % | +8 % | +23 % | +37 % | +43 % | +48 % |
  | AR 32 | −1421 % | −325 % | −132 % | −65 % | −34 % | −18 % | −2 % | +6 % | +12 % |
  | AR 64 | −1362 % | −325 % | −137 % | −72 % | −42 % | −26 % | −9 % | −2 % | +5 % |

  **Region:** a cell of the table is flagged when any of its corners exceeds 25 %. Corners are
  used, not the interpolated value, because of the sign change. Below 1° the 1° column is used,
  plus "growing as Γ → 0". Γ = 0 is not flagged: by symmetry there is no CY contribution.

  * AeroBuildup: flagged for all Γ < 13.8° at AR ≤ 6. It is unflagged only in measured accurate
    bands: Γ 5–6° at AR 8–11, 5–12° at 16, 6–12° at 23, 6–13.8° at 32 and 7–13.8° at ≥ 45.
  * LiftingLine: flagged for Γ < 38.6° at AR ≤ 6, and for Γ < 10°, 6°, 5° and 4° at AR 8, 16,
    32 and 64.
  * VLM (default 10 × 10): flagged only for AR < 4 and Γ < 2° (+25 % at AR 2, Γ 1°).

  The finding's V (AR 35.5, Γ 5.7°) is flagged for AeroBuildup with an estimate of −24 % (cell
  −42 … −18 %) against −25.3 % measured. LiftingLine (+14.4 %) and VLM (+2.1 %) are not flagged.
  A main wing with a few degrees of dihedral is flagged too. The flag names the error of that
  surface's own CY, which is small beside a fin's: `conventional()` with 3° dihedral gives
  aircraft CY −31 % in AeroBuildup (mostly F-R5-3) and +11.8 % in LiftingLine.
* **F-R5-3, `asb.aerobuildup_surface_junction`** (unvalidated; quantities as for F-R5-1), found
  by the study's
  aircraft check. AeroBuildup analyses each wing alone and misses the end-plate effect of a
  tailplane on a fin. On `conventional()` (fin AR 1.5 on the tailplane) AeroBuildup's aircraft
  errors are CY −31.0 %, Cn −35.3 % at its default 3° dihedral and CY −35.3 %, Cn −32.1 % at
  0° (VLM at its default: +1.6 / +1.8 %). The fin on its tailplane alone (no wing) is −31.1 %
  (round-5 re-check, E3(c)); the flag's estimate is −31 %.

  Rectangular fins, by plate semispan / fin height q:

  | AeroBuildup fin CY | AR 1 | 1.5 | 2 | 3 |
  |---|---|---|---|---|
  | Root on a tailplane, q = 1.5/AR | −40 % | −31 % | −23 % | −14 % |
  | Root, plate semispan 0.75 … 6 c | −36 … −48 % | −26 … −36 % | −19 … −28 % | −10 … −18 % |
  | T-tail (tip on the tailplane), plate 0.75 … 6 c | −31 … −39 % | −23 … −28 % | −16 … −21 % | −7 … −12 % |

  **Region:** |interpolated estimate| > 25 %. For a root junction that is AR < 1.6 at q 0.5,
  < 1.9 at q 1 and < 2.3 at q ≥ 3. For a T-tail it is AR < 1.4 … 1.7. Aspect ratio and q are
  clamped to the measured range for the flag decision. (Round 5 reported "≤" below AR 1; fix
  round 6 adds rows at AR 0.5, 4 and 6 and gives no number outside the measured domain, R5-4.)
  `conventional()` is flagged with an estimate of −31 %.

All three flags are checked in `tests/test_solvers_r5_fixes.py` with geometry flags only, and
nothing is missed. Every solver result with a measured error beyond 25 % is flagged (187
results). The other 41 flagged results come from:
* the conservative cell corners;
* the existing Q4 and sweep flags at high aspect ratio;
* the tailplane of the 0.75-semispan junction cases, which is itself a low-aspect-ratio surface.

The tables are checked against the JSON value by value.

## Fix round 6 (round-5 re-check R5-1 … R5-8)

Study `validation/scripts/aero_r6_study.py`, data `validation/reports/aero-r6-study.json`; the
low-aspect-ratio study is re-merged with Cl / Cn on its V rows and junction rows at fin AR 0.5,
4 and 6. Criterion and reference rule as for F-R5 (fixed before the runs): error at default
settings against VLM 80 × 20 ≤ 25 %, the reference accepted within 1 % of 40 × 20. Tests:
`tests/test_solvers_r6_fixes.py`, and the verifier's `tests/verify_aero_r5_recheck.py`, whose
strict-xfail markers were removed for R5-1, R5-2, R5-3, R5-4 (both), R5-6 and R5-7. R5-5 stays a
strict xfail: it asserts the "within 2 pp" claim, which is false and is now corrected in the
text instead. `ADAPTER_VERSION` 4: R5-6 and R5-1 change VLM and LiftingLine outputs for an
unchanged input, so results cached under version 3 are not reused.

**R5-6 — surfaces resting between a host's stations (VLM, LiftingLine): fixed.** Mechanism: a
fin rooted on a tailplane between two of its stations has root trailing legs that run along +x
*inside* the host's lattice plane, between two host legs. Every host collocation point of that
row then lies at a spanwise distance |y_c − y_root| from them, and that distance changes with
the host's station spacing without any trend. Fix: for canonical models the adapter inserts a
host station at every free end resting on another surface (`split_at_junctions`, the strip
count unchanged, split in proportion to length). That covers fins, pylons and winglets mounted
inboard. Native AeroSandbox input is solved as given and flagged
`asb.{vlm,liftingline}_junction_off_station` when a host lacks the station. The round-6 study
found a second gap: a twin-fin pair with gap / height < 0.6 counts as *joined* for its aspect
ratio, and that rule also marked each fin root as not free. The root is now free unless it
touches its own mirror image (`root_meets_mirror`).

| VLM CL, chordwise 10, spanwise | 10 | 20 | 40 | 80 | 160 |
|---|---|---|---|---|---|
| Fins AR 1.2 at y ±1.2, before | 1.160 | 0.989 | 1.150 | 1.011 | — |
| … after | 1.07224 | 1.05488 | 1.04573 | 1.04144 | 1.03969 |
| Fins AR 2.5 at y ±0.6, before the joined-root fix | 1.11569 | 0.99000 | 1.05520 | 1.21672 | 1.01580 |
| … after | 1.05949 | 1.04137 | 1.03229 | 1.02817 | 1.02661 |

Both sequences are now monotone with shrinking steps; 80 → 160 is −0.17 % and −0.15 %.

**R5-1 — VLM on narrow strips (all solvers' lattices): fixed.** AeroSandbox's horseshoe kernel
regularises `|a| − a·u` (≈ d² / 2L beside a trailing leg, L downstream of its start) with the
core radius r_c = 1e-8 m. So a leg's induction is cut off within √(2 L r_c) ≈ 1.4e-4 m of it, not
within r_c. A strip narrower than a few times that loses its own legs' induction. The error
depends on absolute size: the AR-0.3 fin is regular to 200 strips at 10 × scale, and erratic
from 120 strips at 0.1 × scale. The lean VLM now sets r_c per lattice to 1 % of the narrowest
half-strip's d²/2L (`core_radius_for`; unchanged at 1e-8 m when the narrowest strip is
≥ 2.8e-3 √(L / 1 m) m). In the low-AR study's 80 × 20 references, where it binds, the shift is
≤ 0.08 % (10 rows recomputed). It also binds on ordinary models with short panels:
`conventional()` at 10 × 10 (narrowest strip 6.1 mm, r_c 4.2e-9 m) moves by 4e-9 relative. The
lean solve therefore equals AeroSandbox's `run()` only at the same core radius; the verifier's
frame test (`verify_aero_table.py::test_frames_from_geometry_axis_forces[vlm]`) now gives its
AeroSandbox reference that radius and passes at its unchanged 1e-9.

Before: the re-check's AR-0.3 fin (λ 0.3, untwisted) gave CL 1.119 at 160 × 20 (a vertical fin:
≈ 1e-4), and the lattice raised SolverError at 144 × 10 and at 240 and 320 strips. After:

| AR-0.3 fin, 20 chordwise | 40 | 80 | 160 | 240 | 320 |
|---|---|---|---|---|---|
| CY | −0.004069 | −0.004008 | −0.003978 | −0.003968 | −0.003962 |
| CL | 1.40e-4 | 1.38e-4 | 1.37e-4 | 1.37e-4 | 1.37e-4 |

At chordwise 10 and at 0.1 × scale the sequence is monotone as well, and the scaled fin gives the
same coefficients to 1e-3.

**R5-2 — Cl and Cn of V-surfaces and dihedral wings: flagged by channel.** The V rows of the
low-AR study now carry Cl and Cn, about the surface's root quarter-chord. These are the
surface's own moments; on an aircraft the side-force error adds CY × arm to Cn, which the CY
table covers. New tables `VTAIL_ROLL_ERRORS` and `VTAIL_YAW_ERRORS` use the same grid and
corner rule as CY:

| at Γ 1 … 14° | AR 2 | 4 | 8 | 16 | 32 | 64 |
|---|---|---|---|---|---|---|
| AeroBuildup Cl | +54 … +79 % | +53 … +56 % | +44 … +45 % | +17 … +18 % | +9 % | +4 % |
| AeroBuildup Cn | +93 … +117 % | +83 … +92 % | +74 … +76 % | +27 % | +12 % | +4 % |
| LiftingLine Cl | +21 … +46 % | +20 … +26 % | +14 … +15 % | +4 … +5 % | ≤ 1.1 % | ≤ 1.4 % |

LiftingLine's Cn goes beyond 25 % only at Γ ≥ 12° at AR 2 and at Γ ≥ 45° (the Q4 region). VLM
stays ≤ 7.8 % in both channels. The flag (`asb.*_vtail_cy`, code unchanged) now fires when any
channel's cell exceeds 25 %. Its quantities and message name the channels: "CY/Cl/Cn beyond
25 %" and "Affected: …". A CY error carries Cl and Cn with it. The re-check's AR-10 wing at
Γ 5° (AeroBuildup Cl +37 %, Cn +62 %) is flagged for Cl and Cn: estimate +36 % / +60 %. Γ = 0 is
recorded, not judged: its reference Cl (≈ −2e-4) is < 1 % of the Γ 1° value and not converged
(40 → 80: 2–8 %).

**R5-3 — a V-surface however it is entered.** An unmirrored wing whose trace crosses y = 0
counts as joined (`surface_metrics`), and so does a pair of unmirrored wings that are each
other's mirror image and meet at y = 0 (`lifting_surfaces`). The shallow-V flag, the Q4 flag
(gap 0) and the junction search therefore see the same surface in all three entries: mirrored,
tip to tip, or two halves. The re-check's tip-to-tip V (AR 5.7, Γ 4.5°) is now flagged in
LiftingLine (+72 % estimate, cell +45 … +106 %; measured +67 %).

**R5-4 — no number outside the measured domain.** The decision still interpolates the table,
clamped. The message, however, gives "error unquantified (outside measured domain: …)" in place
of a number when the surface lies outside the measured shapes:
* free surfaces: AR 0.5 … 12, taper ≥ 0.5, quarter-chord sweep ≤ 1.5°;
* V tables: AR 2 … 64, Γ 1 … 75°, taper ≥ 0.5, sweep ≤ 1.5°;
* junctions: the fin end at the plate's plane of symmetry, plate dihedral ≤ 1°, fin Γ ≥ 80°,
  AR and plate size inside the rows. Taper and sweep:
  * AeroBuildup root: taper ≥ 0.5, sweep ≤ 40°;
  * AeroBuildup T-tail: taper ≥ 0.5, sweep ≤ 10°;
  * LiftingLine: rectangular, sweep ≤ 1.5°.

The junction domain comes from the JS / JC rows, under a rule fixed before the run (estimate
within 5 pp of the measured error):
* tapered fins (λ 0.5) swept 10 / 20 / 40° at the root: AeroBuildup within 3.0 pp;
* the same fins at the tip: AeroBuildup 4.4 / 4.7 pp at 10°, 5.8 / 6.4 pp at 20°;
* LiftingLine: 4.9 … 6.5 pp already at 10° (three of the four rows beyond 5 pp);
* fins canted to 80° and 85°: ≤ 3.3 pp.

A fin whose shape is not the table's own family flags from 25 % − 5 pp
(`JUNCTION_SHAPE_MARGIN`): the tapered swept fins at AR 2 are −27.2 % / −26.5 % against an
estimate of −24 %. Outside its junction domain LiftingLine decides on the free-surface value,
which bounds every measured end-plated error (off-centre twin fins AR 1.2: +29 % measured
against a table value of +24 %). The exception is a surface swept beyond 1.5°, which carries
the sweep flag on every coefficient anyway; `conventional()`'s fin therefore stays without a
low-AR flag.

The verifier's four cases are now all "unquantified": the delta (λ 0.1, swept), the AR-0.3 fin,
the 60°-canted winglet and the 40°-swept T-tail fin. The AR-0.5 fins on plates of semispan 3
and 6 miss the reference rule twice (40 → 80 −1.2 / −1.9 %, 80 → 160 +1.0 / +1.4 %). They are
recorded as "unaccepted", not used as table data; their AeroBuildup and LiftingLine errors
(−58 … −74 %, +55 … +57 %) are far from 25 % against either reference.

**R5-7 — H- and U-tails: own table.** A flat surface whose tip rests on a vertical plate is
estimated from `TIP_PLATE_ERRORS` (tailplane CL, rectangular, chord 1, plate chord 1), keyed by
where the tip meets the plate: the middle (H, plate z −h/2 … h/2) or its root (U, a 90°
winglet). Round 5 used the T-tail fin table here.

| AeroBuildup tailplane CL, q = plate height / semispan | AR 2 | 3 | 4 | 6 | 8 |
|---|---|---|---|---|---|
| H, q 1 / 2 / 3 | −29 / −38 / −41 % | −22 / −27 / −29 % | −16 / −20 / −22 % | −10 / −12 / −13 % | −7 / −8 / −8 % |
| U, q 1 / 2 / 3 | −27 / −31 / −32 % | −18 / −20 / −21 % | −12 / −14 / −14 % | −6 / −7 / −7 % | −3 / −4 / −4 % |

The re-check's H-tail (AR 3, q 2.67) is flagged at −28 %, the same as the verifier's −28 %.
LiftingLine's tailplane stays within 25 % (≤ +20.5 %), and VLM within 3.9 %.

Coverage, recomputed with the current flags:
* low-AR study (220 rows): every result beyond 25 % is flagged, 206 results (Cl / Cn
  included); 43 more are flagged conservatively;
* round-6 study (68 rows): all 19 results beyond 25 % are flagged. Of the 62 others flagged,
  most are low-aspect-ratio flags on the H / U plates themselves, whose own CY the study does
  not judge.

## Folded and near-vertical surfaces (#46; implementer, 2026-12-11)
The AVL adapter's exact panel-pair overlap test (round-5 N1g, round-6 N1h; docs/modules/avl-xfoil.md,
"Coincident and overlapping surfaces") now runs on the AeroSandbox path as well, with the same
thresholds and the same opt-in. It is one function, `avl.surface_self_overlap`, called by both
translations (`translate.aircraft_to_asb`, `avl.aircraft_to_avl`).

**Evidence before the fix** (`validation/scripts/aero46_fold_asb.py`, results in
`validation/reports/aero46-fold-asb.json`; mirrored chord-1 rectangle, NACA 0012, α 5°, adapter
defaults):

| Sections (y, in entered order) | Fold height | asb.vlm CL / CD | asb.liftingline CL / CD | asb.aerobuildup CL / CD |
|---|---|---|---|---|
| 0, 2, 4 (in order) | — | 0.406 / 0.0066 | 0.423 / 0.0138 | 0.429 / 0.0159 |
| 0, 4, 2 | 0 | `ZeroDivisionError` | `ZeroDivisionError` | `ZeroDivisionError` |
| 0, 4, 2 | 0.01 c | −1.464 / −0.148 | 0.552 / −0.543 | 0.696 / 0.0214 |
| 0, 4, 2 | 0.05 c | −1.695 / −0.172 | 0.503 / 0.0074 | 0.696 / 0.0214 |
| 0, 1, 2 (in order) | — | 0.160 / 0.0040 | 0.177 / 0.0080 | 0.171 / 0.0088 |
| 0, 2, 1 | 0.01 c | −0.021 / −0.0075 | 0.242 / −1.036 | 0.298 / 0.0126 |

No result carried a flag about the fold (only the unrelated `*_vtail_cy`, and one
`asb.vlm_lattice_ill_conditioned`).

**Behaviour now** (canonical models; native `asb.Airplane` input is solved as given):
* a fold lying on the panel below (largest separation ≤ 1e-13 c) → `SolverInputError` naming the
  surface, before the translation;
* a y–z trace that reverses within round-off (fold 1e-12 … 1e-9 c above: kink 180° to
  round-off, mitre stretch 1/cos(κ/2) unbounded; was `ZeroDivisionError`) → `SolverInputError`
  from `_asb.kink_stretch`;
* a fold within 0.1 c, or with near area ≥ 0.23 c² (N1h) → warning flag
  `translate.folded_surface`, and the adapters raise `SolverInputError` unless
  `options["allow_uncored_overlap"] = True` (the AVL opt-in), which adds
  `asb.folded_surface_unverified` (status `unverified`).
* The decision is the AVL translation's, case by case (`tests/test_aero_folded_surfaces.py`:
  the verifier's N1g cases, the §22.2 hairpin, a C-fold, folds at 0.05 / 0.2 / 0.3 c).
* `translate.TRANSLATION_VERSION` 3 → 4 (folded models no longer translate as before).

**Near-vertical surfaces and Y-symmetry.** A mirrored surface is **not** checked against its own
image: no mirror-overlap rule exists (one was tried and dropped). A straight V of dihedral Γ at the
plane of symmetry has its halves s·sin 2Γ apart at distance s from the root, and no flag is raised
between Γ = 75° and the existing near-vertical flag at 86.2°. Side force and roll (CY, Cl at β 4°)
converge at clean first order under spanwise doubling from 45° to 86°; only CL drifts, by 1–4 %
per doubling, and CL there is about cos²Γ times the in-plane value. AVL's own lattice study flags
CL as unconverged from 75°. Measured
(`validation/scripts/aero46_vconv_asb.py`, `validation/reports/aero46-vconv-asb.json`; chord 1,
half span 3, NACA 0012, α 4°, 8 chordwise, CL at 8 / 16 / 32 / 64 / 128 spanwise panels):

| Γ | 0° | 45° | 60° | 75° | 80° | 85° | 87° | 88° | 89° |
|---|---|---|---|---|---|---|---|---|---|
| CL at 128 | 0.29444 | 0.16368 | 0.09237 | 0.03367 | 0.01934 | 0.00832 | 0.00498 | 0.00361 | 0.00261 |
| change 64 → 128 | −0.28 % | −0.03 % | +0.24 % | +1.05 % | +1.8 % | +3.7 % | +5.1 % | +4.0 % | −7.8 % |
| CL / cos²Γ | 0.294 | 0.327 | 0.369 | 0.503 | 0.641 | 1.10 | 1.82 | 2.96 | 8.56 |

AVL on the same V (4×12 / 8×24 / 16×48 / 16×96): converged at 80° (0.01899 → 0.01900), changes
1.1 % (85°), 4.5 % (87°), 11 % (88°) and 31 % (89°) between the two finest lattices; its default
lattice study flags CL unconverged from 75° to 89°. On the VLM the 75–86° CL drift is
reported here, not flagged.

The rest of the dihedral range is handled by existing rules, now pinned by the same test file:
* whole leading edge within 0.05 c of y = 0 (a V at 89.5–89.99°): rejected by the shared
  mirroring rule;
* exactly in the plane (90° at y = 0): translated as one centre-line surface,
  `translate.symmetric_ignored_in_plane`;
* beyond 90° at y = 0: rejected by the model (mirrored sections must have y ≥ 0);
* offset fins (y₀ = 1 c): continuous through 90° on asb.vlm and AVL (CY and Cl at β 3° equal
  within 2e-3 / 1e-2 at 89.9°, 89.99°, 90°), CL = 0 to 1e-9 at 90° (no normal freestream
  component on an x–z plane: analytic), and CL(89°) / (CL(0°) cos² 89°) in (0.5, 2), the cos²Γ
  law with changed interference.


## D12 panel-convergence study and the default chordwise resolution (#62; implementer, 2026-12-11)
#62 asked whether the D12 tolerance has a convergence basis. The tolerance is that 16 → 32
chordwise panels change CL by at most 1 % (verifier R2, the strict xfail in
`verify_avl_xfoil_r2_crossval.py`); the adapter's own D12 flag also fires above 1 % of CL. If
the tolerance has no basis, the brief is to report the evidence and set the default to a
discretisation that meets it, without loosening it.

Study (`validation/scripts/aero62_d12_study.py`, `validation/reports/aero62-d12-convergence.json`;
the verifier's wing: NACA 2412 rectangle, chord 1.3 m, span 10 m, 3° dihedral, α 2°; resolutions
per section panel):

| Chordwise (spanwise 16) | 4 | 8 | 16 | 32 | 64 | 128 |
|---|---|---|---|---|---|---|
| CL | 0.29357 | 0.31444 | 0.32467 | 0.32975 | 0.33245 | 0.33447 |
| change from previous | — | +7.1 % | +3.3 % | +1.6 % | +0.82 % | +0.61 % |
| observed order p (three levels ending here) | — | — | 1.03 | 1.01 | 0.91 | 0.43 |
| `asb.vlm_camber_discretisation` | yes | yes | yes | yes | no | no |

| Spanwise (chordwise 16) | 4 | 8 | 16 | 32 | 64 |
|---|---|---|---|---|---|
| CL | 0.33260 | 0.32748 | 0.32467 | 0.32344 | 0.32305 |
| p | — | — | 0.86 | 1.19 | 1.66 |

* **Chordwise.** The method is first order (p ≈ 1 from 4 to 64 panels; the D12 root cause above).
  Richardson on 16 / 32 / 64 (p 0.91) gives CL∞ 0.33554. The discretisation error is 3.2 % at
  16, 1.73 % at 32 and **0.92 % at 64**.
  * The 128-panel step is not in the asymptotic range (p 0.43). The airfoil is meshed from
    AeroSandbox's camber line of its coordinates, and NACA 0012 also moves at 128 (6.7e-6
    against ≤ 7e-7 before). The cause is not established; 128 is not used.
* **The tolerance therefore has a convergence basis only as an error statement.** For a first-
  order method the 16 → 32 change estimates the error at 32 (here 1.6 % against a Richardson
  error of 1.73 %). So "16 → 32 ≤ 1 %" asks for ≤ 1 % error at 32 panels, which this method
  cannot meet on a cambered wing at any spanwise resolution (1.57 % at spanwise 4).
  * The criterion is not loosened; the strict xfail stays.
* **Which default meets the 1 % tolerance: 64 chordwise panels**, the smallest power of two that
  meets it on both measured wings:
  * this wing: 0.92 % Richardson error, and 32 → 64 changes CL by 0.82 % at spanwise 4;
  * the AR-10 rectangle above: the first-order estimate is 0.55 % at 64 against 1.38 % at 32;
  * no D12 flag at 64 on either wing;
  * uncambered surfaces converge at any resolution (NACA 0012 in the same study: 4 → 64
    panels changes CL by 3.8e-4 relative, 32 → 64 by 4e-6).
* **The default was not changed (10 stays): decision for the orchestrator.** 64 was tried and
  measured:
  * Cost: `aero_canonical.conventional()` with derivatives takes 1.33 s at 10, 3.99 s at 32
    and 14.8 s at 64 (×11). CL moves 0.3326 → 0.3458 (+4.0 %); CL_α is unchanged (5.2212 →
    5.2210).
  * Memory: the dense influence matrix grows with the square of the panel count, so 64 instead
    of 10 is ×41. An existing study test (`test_solvers_r5_fixes.py::
    test_q6_twisted_v_tail_converges_monotonically_to_256_strips`, spanwise refinement to 256
    strips at the default chordwise resolution) grew past 16.9 GB RSS and was stopped. A
    default that makes ordinary spanwise refinement exhaust memory is not usable.
  * What a default run does instead: every result whose estimated chordwise error exceeds
    the tolerance carries `asb.vlm_camber_discretisation` (unvalidated). Since #62 the
    message gives the refinement factor that the first-order estimate predicts meets the
    tolerance. No result above the tolerance is reported without a typed flag.
* **Spanwise** (default 10, unchanged): p 0.86 → 1.66, limit 0.32287; error 1.43 % at 8 and
  0.56 % at 16, so about 1 % at the default 10.
  * It has the opposite sign to the chordwise error (spanwise refinement lowers CL, chordwise
    raises it), so the combined error of a default run is smaller than either part.
  * It is not part of D12's tolerance and is reported, not changed.

### D12 round 2: spacing or boundary condition? (#62, 2026-12-12)
Question: is the first-order chordwise convergence inherent to AeroSandbox's discretisation, or
due to a choice the adapter makes (its chordwise spacing)? The variants, the diagnosis rule and the
adoption rule were committed before any run (`validation/reports/aero62-r2-preregistration.md` §1,
commit 8bd1ddb). Study: `validation/scripts/aero62r2_d12_variants.py` →
`validation/reports/aero62r2-d12-variants.json`. W1 is the D12 rectangle, W2 the tapered NACA 2412
wing, W0 the NACA 0012 control. Spanwise 4 shown; spanwise 16 agrees to ±0.02 in p and ±0.01 % in
the changes.

| Variant | p(16) / p(32), CL, W1 | 16 → 32, W1 | 16 → 32, W2 | Error at 10 panels, W1 (from its own CL∞) |
|---|---|---|---|---|
| V1 AeroSandbox (cosine, panel-mean normal) | 1.01 / 0.91 | +1.569 % | +1.574 % | −5.07 % |
| V2 uniform spacing, panel-mean normal | 1.00 / 0.99 | +1.439 % | +1.442 % | −4.50 % |
| V3 cosine, normal to the slope at the collocation point † | −1.0 / 4.3 (non-monotone) | −0.098 % | −0.099 % | +0.055 % † |
| V4 uniform, collocation-point normal † | −1.9 / 2.0 (non-monotone) | −0.321 % | −0.323 % | −0.086 % † |

† Recorded data from the pre-registered run; see the post-review note below. V3 and V4 used a
faulty camber slope, so their rows say nothing about the collocation-slope method itself.

* **Diagnosis under the pre-registered rule: not identified.**
  * Spacing does not change the order: V2 is first order (p 1.00 / 0.99), so "fixable by
    spacing" does not hold.
  * "Inherent to AeroSandbox's normal rule" needs V3 or V4 to reach an observed order ≥ 1.5 at
    16 and 32 panels. They do not (V3 p(16) = −1.0). The rule therefore gives "not identified".
* **Adoption under the pre-registered rule: none.** V3 fails criterion (c). The outcome:
  * **the default stays V1**;
  * D12 is a documented limitation, measured order p ≈ 1.0 (0.91 at 32 → 64);
  * the strict xfail stays.
* **Post-review note (PR #116 fix round, 2026-12-12; not pre-registered).** The independent
  review found that V3/V4's camber slope was wrong.
  * The slope came from `_camber_bc_angles`: a central difference with h = 1e-6 on AeroSandbox's
    `local_camber`. That curve is built from the coordinate airfoil's ordinates, and near the
    leading edge it has a sharp local feature.
  * First-LE-panel δ on NACA 2412, against the analytic mean line:

    | Chordwise panels | Computed | Analytic |
    |---|---|---|
    | 32 | +1.6° | −0.009° |
    | 64 | −29.8° | −0.002° |
    | 96 | −55.5° | −0.001° |

  * So V3's non-monotone sequence, its "within 0.1 % of its limit", its +0.055 % at 10
    panels and its 128-panel jump (0.34244 → 0.34511, the same with 2000-point ordinates) are
    artefacts of that slope. Its limit is about 0.9 % high.
  * The round-2 text that called criterion (c) "badly posed for an already-converged sequence"
    was wrong and is withdrawn.
  * The opt-in option `camber_normal` that shipped V3 in this PR's first version was removed.
* **Hypothesis for the follow-up, not a finding.** The reviewer re-ran both rules with the
  **analytic** NACA 2412 mean line, in the mesh and in the normals (post hoc, not
  pre-registered).
  * The collocation-point slope gave CL 0.3395135 / 0.3394825 / 0.3394715 / 0.3394723 /
    0.339489 at 16 / 32 / 64 / 96 / 128 panels (p(16) 2.16, p(32) 1.50), with no jump at 96 or
    128.
  * The panel-mean normal stayed first order (p 1.03 / 1.04 / 1.03 / 1.00 to 128), and the two
    limits agree to 0.01 %.
  * This points to the panel-mean normal as the cause of D12's first order. It also suggests
    that V1's 64 → 128 drift (p 0.43 above) comes from the ordinate-derived camber.
  * A robust collocation-slope option (analytic mean line for NACA sections, a mesh-consistent
    slope otherwise, regression at 64/96/128 panels) needs its own pre-registration. It is
    tracked as a follow-up issue.

## Measured runtimes (macOS arm64 M5 Pro, CPython 3.13, single thread; from `validation/scripts/aero_adapters.py`)
| Operation | Wall time |
|---|---|
| NeuralFoil, 1 point (`xlarge`) | 2.1 ms (median of 5) |
| NeuralFoil, 1000-point polar (vectorised) | 8.4 ms |
| VLM, elliptic wing, 512 panels / 2048 panels, one solve | 26 ms / 306 ms |
| VLM, test aircraft (3 surfaces, default 10×10 per section), 11 solves (point + 5 derivatives) | 0.47 s |
| AeroBuildup, test aircraft, 11 solves | 0.21 s |
| LiftingLine, test aircraft, 11 solves (rate perturbations skipped) | 0.58 s |
| Aero table, 9 α × 5 β × 2 M, VLM, no controls, damping | 8.6 s |
| Aero table, same grid + elevator/aileron/rudder × 3 δ, AeroBuildup | 5.8 s |
| Aero table, same grid + controls, LiftingLine (no damping) | 25.0 s |

## Verification (analytic references used by the tests)
* **Thin-airfoil theory** (2-D, inviscid, zero thickness): cl_α = 2π; for camber line z(x),
  with x = (1 − cos θ)/2: α_L0 = −(1/π)∫₀^π z′(cos θ − 1)dθ, A_n = (2/π)∫₀^π z′ cos nθ dθ,
  cm_c/4 = (π/4)(A2 − A1); NACA 4-digit z′ = 2m/p²(p − x) (x < p), 2m/(1−p)²(p − x) (x ≥ p);
  integrated numerically in `tests/aero_checks.py`. Flap: Δcm_c/4 = −½ sin θh (1 − cos θh) δ.
  NeuralFoil is *not* expected to reproduce these exactly (viscous, finite thickness); the tests
  use bands sized by the neglected O(t/c) effects and say so.
* **Prandtl–Glauert**: cl_α(M) = cl_α(0)/√(1 − M²).
* **Elliptic wing, Prandtl lifting line** (a0 = 2π): CL_α = 2π/(1 + 2/AR), CDi = CL²/(πAR).
  Helmbold's CL_α = 2πAR/(2 + √(AR² + 4)) is used as an approximate band only (its accuracy was
  not verified from a primary source).
* **Moment transfer**: M2 = M1 + (r1 − r2) × F; for a reference moved aft by Δx:
  Cm2 = Cm1 + (Δx/c̄)(CL cos α + CD sin α), Cn2 = Cn1 + (Δx/b)CY, forces and Cl unchanged.
* **Symmetry**: β → −β, p → −p, r → −r flip CY, Cl, Cn and keep CL, CD, Cm for a configuration
  symmetric about the x–z plane.
