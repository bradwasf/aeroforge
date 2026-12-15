# Module: `aeroforge.solvers.aero` — AeroSandbox and NeuralFoil adapters

Install: `uv sync --extra aero`. Framework: [solvers.md](solvers.md).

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
blend (`include_360_deg_effects`, on by default), and for flaps an *effective-α* shift with a
drag multiplier. The blend starts before |α| = 20°: on NACA 0012 at Re 8.86e6, M 0.15 it changes
cm from +0.021 to −0.041 at α 17.4°. The adapter therefore also
evaluates NeuralFoil without the blend and flags `neuralfoil.post_stall_blend` (`unvalidated`,
on whichever of cl, cd, cm the blend moves by more than 3 × the README MAE below; the message
lists the α values); the returned values are still the blended ones.
`analysis_confidence` ∈ [0, 1] is NeuralFoil's self-assessed confidence; the README describes it
only qualitatively. Published accuracy vs. XFoil (README test-set MAE, model `xlarge`, the
adapter default): cl 0.013, ln cd 0.024, cm 0.002.

Compared regime flags (`unvalidated`). NeuralFoil has been compared with XFOIL 6.99 at Mach 0,
Re 5e5–6e6, NACA 4-digit sections 00tt and m4tt (m ≤ 6, tt 06–18), N_crit 9, free transition,
model `xlarge`, no flap, α −2…4° (cd at cl 0.2, 0.4, 0.6). Each result carries:
- `neuralfoil.outside_benchmark_regime` on every predicted output when any setting, the airfoil
  (coordinate input included), or any point's Re or Mach lies outside that regime; the message
  names which;
- otherwise `neuralfoil.quantity_not_benchmarked` on top_xtr, bot_xtr, cpmin, mach_crit and
  mach_dd, and `neuralfoil.alpha_outside_benchmarked_range` on cl, cd, cm listing the α values
  outside −2…4°.

### VLM (`asb.vlm`)
Horseshoe vortices (bound leg at panel ¼-chord, collocation at ¾-chord) on the camber surface
(airfoil camber included, thickness not), trailing legs along +x (geometry) by default; dense
influence matrix solved with `np.linalg.solve`; forces by Kutta–Joukowski on each bound leg with
the local (induced + freestream + rotational) velocity, so CD is near-field induced drag. No
compressibility, viscosity, stall or fuselage. AeroSandbox's VLM does **not** deflect control
surfaces (the mesh uses airfoil camber only) → the adapter rejects deflections.
Options: `spanwise_resolution` (10), `chordwise_resolution` (10),
`align_trailing_vortices_with_wind` (false), `camber_normals` (`"collocation"`, the default
since adapter v7, or `"panel_mean"`, AeroSandbox's rule; "VLM: lattice checks and cambered
wings", below) and
`allow_uncored_overlap`. The AeroSandbox adapters refuse any other option key with
`SolverInputError`, so a misspelt key no longer runs the default. AVL's lattice options
(`nchord`, `cspace`, `nspan`, `sspace`, `nspan_by_surface`, `vortex_core`) are the exception:
a graph that switches its `aero_lattice` or `aero_derivatives` adapter from `avl` to an
AeroSandbox adapter still passes them, so they are accepted, ignored and named in a warning.
The same holds for the setting `convergence = False` (AVL's lattice study switched off).

**Settings keys (#275).** The AeroSandbox 3-D adapters read the top-level settings
`conditions`, `controls`, `control_surfaces`, `options`, `steps`, `derivatives`,
`derivative_vars` and `convergence` (`asb3d.SETTINGS_KEYS`). Any other key is refused with
`SolverInputError` naming it and the accepted keys. Before adapter v8 such a key was
ignored, so an option placed at the top level (`{"camber_normals": "panel_mean"}` instead of
`{"options": {"camber_normals": "panel_mean"}}`) ran the default without a word; the error
now says when a refused key is a solver option. AVL's other settings `mach`, `strips` and
`hinge_moments` (`asb3d.AVL_SETTINGS`) are accepted, ignored and named in a warning, as AVL's
lattice options are.

### AeroBuildup (`asb.aerobuildup`)
Workbook-style component buildup. Per wing section: geometric angle from the local velocity
(freestream + rotation about the reference point), an empirical finite-wing reduction of the
effective angle using the Raymer/DATCOM CL/Cl ratio (`inviscid.CL_over_Cl`), sectional cl, cd,
cm from NeuralFoil at the section Reynolds and normal Mach (control surfaces via the
effective-α fit), lift ⟂ local flow, drag ∥ local flow. Induced drag for the whole aircraft
from one effective span (softmax over components, Oswald factors from fits). Fuselage: slender
body model AeroSandbox attributes to Jorgensen (NASA TR R-474). Components are summed
**without interference or downwash**: the horizontal tail does not see the wing downwash, so
tail contributions to CL_α and Cm_α are larger than with dε/dα.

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
  (`C_wb = R(β)R(−α)`). AeroSandbox's own `CY`/`CD` keys are wind-axis; our `CL`, `Cl`,
  `Cm`, `Cn`, `CY_wind`, `CD_wind` equal its keys, and body `CY` differs from its `CY` at β ≠ 0. With body `CY`, stability `CL/CD` form an orthogonal decomposition:
  `F_b = qS·C_sbᵀ[−CD, CY, −CL]`.
* **Rates about the reference point.** AeroSandbox's VLM and LiftingLine compute `ω × r` about
  the geometry origin; AeroBuildup about `xyz_ref`. The adapter translates the configuration so
  the moment reference is the origin before every solve, so translating geometry + reference
  together changes nothing (incl. p, q, r).
* **Altitude.** Geometric (conventions.md) → geopotential `H = r0 Z/(r0 + Z)`,
  r0 = 6 356 766 m (the U.S. Standard Atmosphere 1976 effective radius) → AeroSandbox
  `Atmosphere(method="isa", temperature_deviation=ΔISA)`.
* **Derivatives.** Central differences `(f(x+h) − f(x−h))/2h`; default half-steps 1e-3 rad for
  α, β and 1e-3 for p̂ = pb/2V, q̂ = qc̄/2V, r̂ = rb/2V. Names `<C>_<v>`, v ∈ {alpha, beta, p, q,
  r} (per rad / per unit non-dimensional rate).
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

**Parity** (docs/conventions.md, "Mirrored control surfaces").
On a mirrored wing the AeroSandbox `symmetric` flag must equal the channel's parity
(`CHANNEL_SYMMETRIC`): elevator/flap `True`, aileron/rudder `False`. This follows from the x–z
reflection alone and holds for horizontal tails, twin fins, canted fins and V-tails alike; a
mismatch is rejected (the moment would cancel: rudders on mirrored twin fins with
`mirror="symmetric"` would splay and give ΔCn = 0).

**Sign per surface.** `infer_binding` computes, for every AeroSandbox surface (per panel), the
TE motion `t` of a positive AeroSandbox deflection and the gain `sign(t·d)·180/π` against the
required direction `d`; it rejects `|t·d| < sin 15°` as ambiguous (e.g. a rudder on a
horizontal surface, an elevator on a vertical fin). The port half of a mirrored wing follows
from the parity; on an unmirrored wing every panel is checked on its own side:

| Channel | Required TE motion `d` (structural) | Typical AeroSandbox gain |
|---|---|---|
| elevator, flap | −z | +180/π deg per rad |
| aileron | −z on a right-hand panel, +z on a left-hand panel (a panel on y = 0 is ambiguous) | +180/π on the right; −180/π on a left-hand panel whose sections run tip→root (span direction +y, normal +z) |
| rudder (fin built root→tip along +z) | −y (left) | **−180/π** (section normal is −y) |
| rudder on a ventral fin (built root→tip along −z) | −y (left) | +180/π (AeroSandbox section normal is +y; the section itself is mirrored, see "Section orientation") |

Gains are recorded per AeroSandbox surface in the result settings
(`control_gains_deg_per_rad[key][surface]`) and in the table notes. Channels derived from a
canonical model that cannot be bound only block runs that command them (warning otherwise);
explicit `control_surfaces` entries are always strict. With these gains a positive command
gives Cm_δe < 0, Cl_δa < 0, Cn_δr < 0 and CY_δr > 0 on twin, canted and V-tail fins and
two-half wings alike.

**Hinge-axis δ → streamwise deflection** (docs/conventions.md, "Hinge-axis deflection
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
on an unswept hinge δ is passed unchanged. Commands on one surface add before the conversion, a
mixed panel is converted on each half's physical angle (below), and a physical |δ| > 90° is
rejected. Passing δ directly would overstate every AeroBuildup/LiftingLine control derivative
on a swept hinge by 1/cos Λ_h. The result settings record `control_hinge_cos[key][surface]`.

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
spanwise axis through the LE: +5° puts the TE 0.087 c below the LE), airfoils NACA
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

**Section orientation (`translate.up_sign`).** Aero and geometry describe the same section
shape. The geometry module (docs/modules/geometry.md "Lofting") puts each section in the plane
of x̂ and `û₀ = σ (x̂ × ŝ)`, ŝ the panel's unit y–z direction (root → tip as entered), σ =
sign(ŝ_y) of the first panel with |ŝ_y| > 1e-12, else sign(ŝ_z); positive twist moves the LE
toward û₀ and the airfoil's upper side faces û₀. So a single surface defined toward −y is the
mirror image of the same surface defined toward +y, and fins pointing up or down both have
their upper side to port (û₀ = −ŷ). AeroSandbox's section normal is `zg = x̂ × ŝ` with no σ
(`Wing._compute_frame_of_WingXSec`), i.e. −û₀ when σ = −1. Passed on unchanged, every σ = −1
surface (single surfaces toward −y, ventral fins, wings entered starboard tip → port tip) would
be analysed upside down: opposite camber and twist, TE 2c sin θ away from the geometry's.

When σ = −1 the translation therefore mirrors each section about its chord line — airfoil
y → −y (`Airfoil.scale(1, −1)`, name `<name>~flipped`) and twist → −twist — and keeps the xsec
order. With `xg = cos(−θ) x̂ − sin(−θ)(−û₀) = ĉ` and `zg = −û`, every airfoil point
`LE + c(X xg + (−Y) zg) = LE + c(X ĉ + Y û)` is the geometry module's. Reversing the xsec order
instead would give the same section shapes but is wrong for AeroBuildup, which takes the taper
ratio (`xsecs[-1].chord / xsecs[0].chord`) and the mean sweep (`xsecs[0]` → `xsecs[-1]`) of a
wing from its first and last xsec. NeuralFoil evaluates every airfoil together with its flipped
twin (exact antisymmetry in α), so the mirrored representation reproduces the +y mirror image
to round-off in all three 3-D methods. Control signs need no change: the deflection sign is
inferred from AeroSandbox's frame (`infer_binding`), which the flip does not alter.

**Differences from the geometry module's loft.** Three remain; none is orientation and each is
the same for σ = +1 and σ = −1:

1. *Kinks.* The geometry module's joint is the mitre section `M`: in-panel offsets along û
   stretched by s = 1/cos(κ/2) and laid along the bisector's û. The translation writes the
   equivalent xsec twist and chord, `tan θ' = s tan θ`, `c' = c √(cos²θ + s² sin²θ)`
   (`_asb.mitre_section`), so LE and TE equal `M` exactly. One residual remains: AeroSandbox
   stretches the whole section normal by s, the mitre only its in-panel part, so a cambered
   section's mean-line point is off by `c y_c sin θ (s² − 1)` along x̂ (zero without twist).
2. *Panels next to a kink, with twist.* The geometry module lofts each panel in its own frame
   (chord, twist linear in the panel parameter) and trims it at the mitre plane.
   AeroSandbox's own spanwise subdivision interpolates the *xsec* twist, so with the mitre
   twist θ' at the kink it would over-twist the adjacent panels. VortexLatticeMethod and
   LiftingLine therefore get stations made by the adapter (`asb3d.presubdivided_wing`):
   AeroSandbox's own count and cosine spacing, each station interpolated from the panel-frame
   sections, the mitre section at the kink and no station inside the trim length. A kink
   station closer to its neighbour than the mitre's trim length
   `c |−X sin θ + y_c cos θ| tan(κ/2)` is dropped (the geometry module trims those panel ends
   to the mitre plane). AeroBuildup reads the xsecs themselves (one strip per xsec pair).
3. *Root of a mirrored surface on y = 0 with dihedral Γ.* Geometry joins the halves in the
   plane y = 0 (mitre with κ = 2Γ); AeroSandbox keeps each half's root section normal to the
   panel: the root TE differs by `2 c sin θ sin(Γ/2)` and a cambered root crosses into the
   other half. The translation keeps AeroSandbox's form; VortexLatticeMethod and LiftingLine
   unfold such a wing tip to tip with the geometry joint ("Mirrored roots on y = 0", below);
   AeroBuildup flags the root area difference.

Items 1 and 3 are AeroSandbox representation limits; the vortex solvers' stations follow the
geometry exactly apart from the camber residual of 1.

**Translation version.** `translate.TRANSLATION_VERSION` is bumped whenever the mapping can
change a result. It is part of the canonical-model key of the aero-table `inputs_hash`, is named
in the table notes ("canonical model translated by aeroforge translate/<version>") and is
reported as `settings["translation_version"]` of every 3-D result computed from a canonical
model (None for native AeroSandbox input), so results of an old mapping are never mistaken for
new ones.

**Surfaces in the plane of symmetry.** A wing with `symmetric: true` (the schema default) whose
leading-edge trace lies in y = 0 — every section with |y_LE| ≤ 1e-6 × its largest chord
(`translate.IN_PLANE_TOL_REL`), e.g. a centre-line fin entered without `symmetric: false` — is
its own mirror image; passing the flag on would make AeroSandbox analyse two coincident
surfaces. `translate.mirroring` translates such a surface **unmirrored**, adds a warning and a
structured flag `translate.symmetric_ignored_in_plane` (status `"warning"`: the result is not
invalidated). A mirrored surface with some panels in the plane and some out of it, or with a
leading edge at y < 0, is rejected (`SolverInputError`): which part was meant to be mirrored
cannot be inferred. A mirrored surface whose whole trace is within 5 % of its largest chord of
the plane (but outside the in-plane tolerance) is rejected as well: it would be mirrored into
two nearly coincident copies, and whether one centre-line surface or a twin pair is meant
cannot be inferred; the message names both remedies (`symmetric: false`, or move the copy).
This 5 % rule is about ambiguity, not accuracy. Trailing edges are not checked (twist can move a
root trailing edge across y = 0 on a dihedral surface). The canonical model itself rejects a
mirrored surface lying exactly in y = 0. The same rule is shared with the AVL adapter. Rotors are
reported as warnings. Reference values: `geometry.reference`, else main wing (`derived.span`,
`planform_area`, `mean_aerodynamic_chord`); moment reference: argument, else
`geometry.reference`, else the main-wing MAC quarter chord (warning). Named operating conditions
supply altitude, TAS or Mach, ΔISA and fixed deflections.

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
| `provenance.flags, unvalidated` (optional keys) | model-form flags of the adapter runs (`AnalysisOutput.flags`; results outside any declared domain carry status `"unvalidated"`): one entry per code with the table blocks it affects (`controls.flap`, …), `quantities` = the union over those blocks and `quantities_by_block` = each block's own list |
| `provenance.extrapolated_deflections` (optional key) | δ values outside the canonical model's `deflection_min/max`, present only with `allow_extrapolated_deflections=True` (otherwise such δ raise) |

**Budget.** `limits.timeout_s` is the wall-clock budget of the whole build: each adapter
execution gets the time still remaining and the build raises `SolverTimeoutError` when it is
spent. CPU/memory limits apply per execution.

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
| `asb.aerobuildup`, `asb.liftingline` | ±20° | ±20° | 0–0.3 | 3.1e2–3.0e8 | α: AeroSandbox's post-stall blend threshold; Mach: AeroForge policy (AeroSandbox models more); Re: ±2σ of NeuralFoil's training inputs in ln Re (from the shipped npz; a moment interval, not a support bound) |
| `neuralfoil` | ±20° | — | 0–0.3 | 3.1e2–3.0e8 | as above; plus per-point warnings when `analysis_confidence` < 0.5 (AeroForge policy) or M > M_crit |

## Known limitations (all also in the manifests)
1. **VLM**: inviscid/incompressible; no fuselage; control deflections not modelled (rejected).
   With `camber_normals = "panel_mean"` (AeroSandbox's rule; the default before adapter v7),
   cambered surfaces converge at first order in the chordwise panel size: the error is
   estimated and flagged (`asb.vlm_camber_discretisation`), not corrected; NACA 4-digit
   sections are then meshed on the mid-point camber of their ordinates, and the difference to
   the NACA mean line is estimated and flagged too (`asb.vlm_camber_definition`). The default
   `"collocation"` removes both. An ill-conditioned
   lattice is flagged (`asb.vlm_lattice_ill_conditioned`) and a non-physical result raises
   `SolverError` ("VLM: lattice checks and cambered wings", below).
2. **AeroBuildup — induced drag acts at the reference point.** `run()` adds `D_induced` to the
   force but not the moment, so moments do not transfer rigidly:
   `Cm2 = Cm1 + Δx/c̄ (CL cos α + CD sin α − CDi sin α cos β)`, `Cn2 = Cn1 + Δx/b (CY + CDi sin β)`.
   Consequence: the neutral point depends slightly on the reference, by
   Δx·∂(CDi sin α)/∂α / CN_α.
3. **AeroBuildup — sideslip symmetry defect.** For the mirrored half, the section sweep is
   computed from the starboard quarter-chord direction, so under β the normal Mach passed to
   NeuralFoil is wrong on swept/tapered surfaces. With `include_wave_drag=False` (Mach 0 to
   NeuralFoil) symmetry is exact; with the default it is broken slightly, more so with Mach.
4. **AeroBuildup** has no wing–tail downwash or interference; empirical finite-wing factors.
5. **LiftingLine** ignores body rates in the circulation solve (rates rejected; rate
   derivatives NaN); one linear solve with fixed 2π slope. On swept surfaces it does not
   converge under refinement ("LiftingLine on swept surfaces", below).
6. **Flaps via NeuralFoil** (2-D adapter, AeroBuildup, LiftingLine): effective-α shift only —
   the flap's own nose-down Δcm is absent (thin-airfoil theory gives Δcm = −0.057 for 5° on a
   25 % flap). Flap/elevator Δcm in tables therefore comes only from lift × arm. 3-D
   consequence: a TE-down flap on a tailless wing gives ΔCm ≥ 0 about c/4. Every `neuralfoil`
   run with a flap deflection carries the `unvalidated` flag
   `neuralfoil.flap_section_moment_missing` on `cm`. Every AeroBuildup /
   LiftingLine run with a deflection carries the `unvalidated` flag
   `asb.control_section_moment_missing` on the body moments the missing section moment
   reaches (**Missing section moment** below).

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
   (the halves cancel exactly).
7. **LiftingLine — coplanar control wakes.** Trailing legs run along +x from every strip edge
   with a 1e-8 m core; a downstream lifting line near the edge legs of a deflected surface sees
   a steep (on the leg: singular) downwash, and the control cross-coupling then depends on the
   discretisation. Runs with a deflection whose edge legs pass (y–z distance) within
   **0.75 × max(the deflected surface's local chord at the leg's origin, the downstream
   surface's local chord at the closest point)** of another surface's quarter-chord line
   downstream carry the `unvalidated` flag `asb.liftingline_coplanar_control_wake` on all six
   coefficients (`asb3d.COPLANAR_WAKE_BAND_CHORD`). The upstream behaviour itself is not
   changed.

   *Why that length scale.* The edge leg's strength is ΔΓ = ½ V c Δc_l, so the induced angle
   at distance d is ≈ c Δc_l / (4π d): a function of d/c, not of the reference chord or the
   strip spacing. Below about half a chord the results at low resolution are erratic (they can
   change sign); further out the discretisation error decays at first order.
8. **Mixed-channel commands.** An elevon or ruddervator commanded on both channels at once is
   two co-located AeroSandbox surfaces per section. AeroSandbox (kulfan_airfoil.py) adds their
   effective-α shifts (exact superposition) but multiplies their profile-drag factors
   `2 + (δ/11.5)² − √(1 + (δ/11.5)²)` instead of evaluating the factor at the combined
   deflection; the two halves then carry different drag errors. Such runs carry the
   `unvalidated` flag `asb.control_mixed_channel_drag` on CD and on the moments a drag error at
   the section reaches (`r × ΔD x̂ = ΔD (0, r_z, −r_y)`: Cm if |r_z| ≥ 0.01 |r_yz|, Cn if
   |r_y| ≥ 0.01 |r_yz|). Tables are not affected: they command one channel per block. A
   superposition fix (one surface per half at the combined deflection) is exact only on
   explicit halves, which AeroBuildup misreads for swept wings (item 9), so the result is
   flagged rather than re-represented.
9. **AeroBuildup and explicitly two-sided wings.** AeroBuildup computes the wing-level MAC,
   taper, mean sweep and mean dihedral from the first to the last cross-section
   (aero_buildup.py `wing_aero`), so a swept or tapered wing entered tip to tip would be
   analysed as unswept and untapered. The AeroBuildup adapter re-represents such a wing as a
   mirrored wing before solving when this is exact (`asb3d.as_mirrored_wing`): the
   cross-sections, read left tip → right tip, are pairwise mirror images (LE reflected; chord,
   twist and airfoil equal; tolerance 1e-9 of the wing size) and every deflected surface has a
   partner with the same hinge and equal (symmetric pair) or opposite (antisymmetric pair)
   AeroSandbox deflection. This holds because a left panel's local normal is the reflection of
   its right partner's on a wing entered left → right, which is AeroSandbox's `symmetric`
   semantics; undeflected surfaces are dropped (factor exactly 1, α shift exactly 0). A centre
   panel crossing y = 0 is split at its midpoint (linear loft, mirror-image ends: exact).
   When no exact mirrored form exists (one aileron deflected alone, an asymmetric planform)
   and the wing crosses y = 0 and is not straight (constant chord, LE x and LE z, for which
   both representations give the same parameters), the result carries the `unvalidated` flag
   `asb.aerobuildup_unmirrored_wing_planform` on all six coefficients. LiftingLine and VLM
   build the same vortex system either way and are not affected. A converted wing is then
   subject to the mirrored-half sideslip limitation (item 3), like any mirrored wing.
10. All three 3-D methods are quasi-steady: no α̇ derivatives; no propeller slipstream; no
   ground effect; Mach > 0.3 is outside the declared domain.

## Result identity
`_asb.ADAPTER_VERSION` and `_asb.implementation_fingerprint` are reported in every 3-D
result's `settings` and enter the aero-table `inputs_hash` (also for native AeroSandbox input).
The fingerprint is a SHA-256 computed at call time over the bytecode, names and constants and
the live values — the manifest (validity domain, limitations, every field), default arguments
and keyword defaults, closures, class hierarchies, module-level constants — of the adapter class
hierarchy and of the AeroForge modules the adapter reaches (`_asb`, `asb3d`, `translate`,
`database`, `solvers.base`, `solvers.execution`, `solvers.registry`). Any change of adapter
behaviour, including a monkeypatch, therefore changes the hash; the version is bumped by hand
for changes the fingerprint does not show (for example when VLM or LiftingLine outputs change
for an unchanged input, so that cached results are not reused).

The solver distributions enter as an identity (`_asb.dependency_identity`): AeroSandbox and
NeuralFoil with a SHA-256 over every file their RECORD lists (NeuralFoil's weights included),
CasADi, NumPy and SciPy with the SHA-256 of their RECORD. Versions are also in the run settings
and the table provenance ("dependencies"). The digests are cached per RECORD path, size and
mtime; editing an installed file in place during a running process is seen by the next process.

## Mirrored roots on y = 0
For a canonical model, VortexLatticeMethod and LiftingLine solve a mirrored wing whose root lies
on y = 0 with dihedral tip to tip (`asb3d.unfold_mirrored_root`): port xsecs are the x–z
reflections (equal chord, twist, airfoil; port control deflections: symmetric controls keep the
value, others change sign — AeroSandbox's own port-half rule), and the root becomes an interior
xsec whose section is the geometry module's joint (mitre with κ = 2Γ). The mirrored and the
tip-to-tip model then give identical coefficients.
* Passed on as a mirrored wing, the mirrored copy's root panels would coincide with the
  originals. On a cambered, dihedral wing a collocation point then falls next to another
  horseshoe's trailing leg (core 1e-8 m), and the influence matrix becomes near-singular.
* Native AeroSandbox input is solved as given and flagged `asb.mirrored_root_overlap`
  (unvalidated, all six coefficients) when the root is cambered or twisted.
* AeroBuildup analyses every wing as mirrored, so the exact form is not available there. Its
  residual is the root wedge (¼ c_r² |sin θ_r| tan Γ, relative to the half area), flagged
  `asb.aerobuildup_mirrored_root_area` (unvalidated) above 0.1 %. Camber alone gives no
  AeroBuildup error (it reads sections, not a mesh).
* *Roots slightly off y = 0.* A root counts as on the plane when it is within the root
  section's own crossing of the plane (`asb3d.root_crossing`, ≈ c |y_c cos θ − X sin θ| sin Γ,
  from AeroSandbox's panel-normal root frame) plus a round-off scale (`root_round_off` =
  max(1e-9 m, 64 ε × the largest coordinate)). A canonical root within that distance is moved
  onto y = 0 and unfolded (warning `asb.mirrored_root_moved_to_plane`); native input within it
  is flagged as overlapping. Beyond the crossing the halves are a split wing with a real gap: a
  regular lattice whose lift falls with the gap, as two free root edges do in potential flow.

## LiftingLine on swept surfaces
AeroSandbox's LiftingLine (`lifting_line.py`) puts the collocation points on the bound vortex
and runs the trailing legs along +x from the bound-vortex nodes. On a swept bound vortex the
neighbouring legs pass close to each collocation point (at a distance ∝ |d| sin Λ), and spanwise
refinement does not converge at large sweep. No adapter-side fix keeps LiftingLine's model
(moving the collocation points off the bound vortex makes it a different method, which is what
VLM is), so the limitation is declared and flagged: quarter-chord sweep above
`LL_SWEEP_LIMIT_DEG` = 1.5° on any panel → `asb.liftingline_swept_unconverged`, unvalidated, all
six coefficients. Use `asb.vlm` for swept surfaces.

## VLM: lattice checks and cambered wings
AeroSandbox's `VortexLatticeMethod` has no lattice-convergence option or check (its constructor
takes resolutions, spacing functions, the trailing-leg alignment and the core radius only). The
adapter adds the following.

**Detection of singular or non-physical lattices.**
* **Non-physical guard.** Every VLM solve raises `SolverError` when CL, CD or CY is non-finite
  or exceeds 4π × lifting area / S_ref, or when a moment coefficient is non-finite. A
  potential-flow lattice cannot exceed that bound, because a flat plate's sectional cl is at
  most 2π per radian over a ±10° domain.
* **Condition check.** Each base solve (perturbed derivative solves excluded) estimates the
  1-norm condition number κ₁ of the influence matrix (AeroSandbox's own kernel, trailing
  direction and core) with LAPACK `dgecon`. Above 3e5 (`asb3d.LATTICE_COND_MAX`) the result
  carries `asb.vlm_lattice_ill_conditioned` (unvalidated). The residual of the solved system is
  tiny even for garbage results, so it does not separate the cases; κ₁ does. κ₁ grows roughly
  linearly with N, so very large regular lattices can cross the threshold; the flag message
  then says to change the resolution or the geometry.
* **Strip / offset check.** The same flag is set when the smallest ratio of a horseshoe's
  bound-leg width to its collocation point's offset from the trailing-leg plane is below 0.25
  (`asb3d.LATTICE_STRIP_RATIO_MIN`), the geometric onset of the near-singularity, which κ₁ does
  not show.

**Strip widths at twisted kinks and roots.** AeroSandbox's trailing legs run straight along +x
from the ¼-panel bound leg while the ¾-panel collocation point follows the twisted or cambered
surface, at an offset δ from the legs' plane. A strip much narrower than δ makes the lattice
singular, and cosine spacing makes the strips at every section end O(1/n²) narrow. In
`presubdivided_wing` the adapter therefore applies:
* a C¹ floor on the strip widths, `f(w) = w` for `w ≥ 2r`, `r + w²/(4r)` below, with
  r = `STRIP_OFFSET_RATIO_MIN` (1.0) × the collocation offset of the panel's end sections, the
  widths rescaled to the panel (AeroSandbox's cosine spacing unchanged where it does not bind);
* at a twisted or cambered kink or unfolded root, a wedge strip against the mitre section
  (bisection for the smallest gap ≥ the offset), only where AeroSandbox's first cosine strip is
  narrower than the wedge.

**Vortex core on narrow strips.** AeroSandbox's horseshoe kernel regularises `|a| − a·u`
(≈ d² / 2L beside a trailing leg, L downstream of its start) with the core radius r_c = 1e-8 m,
so a leg's induction is cut off within √(2 L r_c) of it, not within r_c, and a strip narrower
than a few times that loses its own legs' induction (the error depends on absolute size). The
adapter's VLM sets r_c per lattice to 1 % of the narrowest half-strip's d²/2L
(`asb3d.core_radius_for`); it stays at 1e-8 m when the narrowest strip is
≥ 2.8e-3 √(L / 1 m) m. The adapter's solve therefore equals AeroSandbox's `run()` only at the
same core radius.

**Surfaces resting between a host's stations.** A fin rooted on a tailplane between two of its
stations has root trailing legs that run along +x *inside* the host's lattice plane, between two
host legs, and the result then changes erratically with the host's station spacing. For
canonical models the adapter inserts a host station at every free end resting on another surface
(`asb3d.split_at_junctions`; the strip count is unchanged, split in proportion to length). That
covers fins, pylons and winglets mounted inboard. A fin root is free unless it touches its own
mirror image (`asb3d.root_meets_mirror`). Native AeroSandbox input is solved as given and flagged
`asb.{vlm,liftingline}_junction_off_station` when a host lacks the station.

**Memory.** `asb3d.lean_vortex_lattice_class()` is AeroSandbox's `VortexLatticeMethod` with
`run()` re-implemented: the same functions and expressions, kernels evaluated in row blocks
(every matrix element is the same expression), one N × N matrix (memory ≈ N² instead of AeroSandbox's
≈ 30 N² temporaries), and one LU factorisation kept and reused by the diagnostics.

**Cambered wings: first-order chordwise convergence under AeroSandbox's rule.** This
paragraph and the list below describe `camber_normals = "panel_mean"`; the default,
`"collocation"` (below), does not have this error. In `vortex_lattice_method.py` (4.2.10),
`run()` takes each panel's normal from the cross product of its diagonals, so the normal follows
the mean camber slope over the panel, and puts the collocation point at the panel's ¾ chord,
where the boundary condition uses that normal. On a curved camber line the slope at the ¾ point
differs from the panel mean by O(h) in the chordwise panel size h, so the boundary-condition
error, and with it the CL error, is first order; uniform spacing does not change that. On a flat
camber line the two slopes are equal, and uncambered surfaces such as NACA 0012 converge at
second order. AeroSandbox also derives the camber line from the airfoil coordinates, which
differs slightly from the analytic mean line of a NACA section.
* `asb3d.lattice_diagnostics` computes two first-order effects with the LU factors already
  built for the condition check, as ΔCL and ΔCm in the adapter's coefficient definition:
  * `dCL`, `dCm`: switching each normal to the slope, at the collocation point, of the camber
    the lattice meshes (`_camber.meshed_camber_line`: AeroSandbox's mid-point camber of the
    ordinates, as a spline). This is the discretisation error; it tends to zero under
    refinement.
  * `dCL_camber_def`, `dCm_camber_def`: on NACA 4-digit sections, turning the normals from
    that mid-point camber to the NACA mean line the section is defined by. Refinement does not
    reduce it.
* `asb.vlm_camber_discretisation` (unvalidated) is set when |dCL| > 1 % of CL or
  |dCm| > 0.002. Its message gives the estimate and the chordwise refinement factor the
  first-order estimate predicts would meet the threshold.
* `asb.vlm_camber_definition` (unvalidated) is set when the definition difference alone
  exceeds those tolerances, or when the sum of the two does and the definition part is the
  larger. Its message gives both parts and names `camber_normals = "collocation"`, which meshes
  the mean line. The discretisation flag then names collocation too, not refinement.
* The result itself is not corrected: the estimates are first order in the slope change.
* Measured on the AR-10 NACA 2412 wing (α 2°, spanwise 4, native AeroSandbox `naca2412`, as
  `translate` builds a NACA project airfoil). At 8 / 16 / 32 / 64 / 128 panels:
  * CL was 0.34738 / 0.35876 / 0.36442 / 0.36744 / 0.37007;
  * `dCL` was +0.02227 / +0.01073 / +0.00504 / +0.00202 / −0.00054 (ratios 2.08, 2.13, 2.50);
  * `dCL_camber_def` was −0.00313 … −0.00323 (−0.9 % of CL);
  * the sum reaches the collocation solve (CL 0.36630 at 128 panels) to < 2e-4.
  
  The discretisation flag is on to 32 panels and off from 64. At 128 panels the definition
  flag is set (total −1.02 %); before this split the single estimate, taken against the mean
  line, was −1.02 % and flagged 128 panels as a discretisation error that refinement would
  halve. Beyond 64 panels the panel-mean CL rises by more than `dCL` predicts (+0.7 % from 64
  to 128 against −0.15 %): the panels near the leading edge are then about as fine as the
  ordinates, and the piecewise-linear camber AeroSandbox meshes departs from its spline. The
  sum of the two estimates still matches the collocation solve.
* At the default resolution (10 × 10 per section) cambered wings are typically flagged under
  this rule; meeting the 1 % threshold typically needs about 64 chordwise panels. The default
  resolution stays at 10 because the dense influence matrix grows with the square of the panel
  count.

**Camber slope (#118).** `_camber.camber_line` gives each section's camber line and slope:
* an airfoil whose coordinates are exactly AeroSandbox's 4-digit generator output for its name
  (`asb.Airfoil("naca2412")`, which is what `translate` builds for a NACA model airfoil) uses
  the generator's analytic mean line, the curve the coordinates were built from and the one
  AVL's `NACA` keyword uses. So does its mirror about the chord line, which `translate` builds
  for a surface toward −y (`<name>~flipped`), with the mean line negated. Before adapter v7
  such a section fell to the rule below, and collocation gave a −y wing 0.4 % more CL than its
  +y image;
* every other airfoil (coordinates, NACA 5-digit from AeroSandbox's database, the blended
  sections AeroSandbox interpolates between different airfoils) uses the mean of its two
  surfaces at equal x, the camber AeroSandbox meshes, with each surface a cubic spline in
  t = √((x − x_LE)/c) instead of linear. In t a round leading edge is smooth and the trailing
  edge regular (a θ = arccos(1 − 2x) parameter put a (1 − x)^−½ singularity at the trailing
  edge: on E387 the slope went from −0.10 to +2.6 within 1 − x < 1e-3, and CL drifted by
  0.5–0.8 % per doubling). A surface that is not single-valued in x has no slope: the
  collocation option raises `SolverInputError` and the estimate below is replaced by a flag.

The two camber definitions differ near a round leading edge, where the NACA thickness is
applied normal to the mean line: the mid-point slope of NACA 2412 coordinates is within 1e-3 of
the mean line's for x/c 0.3–0.95 and 0.006 lower at 0.1. On an AR-8 rectangular wing (α 2°,
collocation normals) NACA 2412 entered as coordinates gives CL 0.3451 against 0.3421 from the
mean line (+0.9 %); on the D12 wing below the panel-mean rule, which meshes the mid-point camber,
extrapolates (first order, 32 and 64 panels) to 0.3434 against the mean line's 0.3395 (+1.1 %).

**`camber_normals = "collocation"`** (the default since adapter v7, see "Default (#118)"
below). Each panel normal is turned
about the panel's spanwise axis from the mean-slope normal to the camber slope at its
collocation point, n' = cos δ n − sin δ ĉ with δ = atan(s·z'(x_c)) − atan(s·Δz/Δx) and
AeroSandbox's kink stretch s, the δ the estimate uses. The lattice is meshed on the same
camber line (`_camber.smooth_camber_airfoil`), so each panel's normal and geometry describe one
curve: on AeroSandbox's piecewise-linear camber of E387 (56 points) the panels near the leading
edge lie up to 30° off the smooth slope at 128 panels. Measured (CL; spanwise 4 for D12, 8 for
the AR-8 rectangular wing, α 2°):

| wing, airfoil | rule | 8 | 16 | 32 | 64 | 96 | 128 chordwise panels |
|---|---|---|---|---|---|---|---|
| D12 (NACA 2412) | panel mean | 0.32210 | 0.33260 | 0.33782 | 0.34060 | — | 0.34266 |
| D12 (NACA 2412) | collocation | 0.339664 | 0.339524 | 0.339493 | 0.339482 | — | 0.339499 |
| AR 8, NACA 2412 | collocation | 0.342292 | 0.342151 | 0.342119 | 0.342109 | 0.342116 | 0.342157 |
| AR 8, NACA 2412 as coordinates | collocation | 0.345187 | 0.345085 | 0.345086 | 0.345092 | 0.345101 | 0.345144 |
| AR 8, E387 (TM-4062) | collocation | 0.462284 | 0.461834 | 0.461549 | 0.461462 | 0.461461 | 0.461503 |

On D12 the panel-mean rule's successive differences halve (ratios 2.03, 2.01, 1.88 to
64 panels, p ≈ 1); the collocation rule's ratios are 28 and 4.45 from 4 to 32 panels
(p ≈ 2), 16 → 32 −0.009 % against the panel-mean rule's +1.57 %. From 96 to 128 panels every
row rises by about 1e-4 relative; the uncambered NACA 0012, on which both rules are identical,
rises the same way (+0.011 % at 128 and +0.028 % at 192 panels against 64), so this comes from
the lattice at very fine cosine spacing, not from the normals; it is not investigated further
here. With the option, `lattice_diagnostics` reports zero for both estimates and the result
carries no camber flag. For the panel-mean rule, the sum of the two estimates agrees with the
actual difference of the two solves to < 5 % on NACA 2412 and E387 at 10, 64 and 128 panels
(`test_panel_mean_estimate_matches_the_collocation_solve`). The former h = 1e-6 difference of
the piecewise-linear camber had the wrong sign on NACA 2412 from 64 panels (+0.0019 against
−0.0011).

A section whose camber slope is undefined (a surface not single-valued in x) has no collocation
normal. An explicit `camber_normals = "collocation"` is then refused (`SolverInputError`). Left
at the default, the run uses `"panel_mean"` instead, says so in a warning, and carries
`asb.vlm_camber_discretisation` with the estimate replaced by the reason. Such input therefore
runs as it did before the default changed.

**Default (#118).** The default was switched from `"panel_mean"` to `"collocation"` in adapter
v7 by a criterion fixed before the measurements below. All four parts had to hold, measured on
the adapter as merged with #242 (v6, with the option):
* (a) on every wing case the AeroSandbox VLM scores in validation/benchmarks, and on the D12
  wing, |CL(32) − CL(16)| / |CL(32)| ≤ 1 % at the case's α points with collocation (absolute
  ΔCL ≤ 5e-4 where |CL(32)| < 0.05);
* (b) no AeroSandbox VLM benchmark metric that passes with the old default fails with
  collocation, and the count of passing metrics does not go down;
* (c) zero-camber wings give results identical to the old default to 1e-12 relative;
* (d) solve time rises by ≤ 20 % on the Navion VLM sweep.

Measured:
* (a) The seven NACA 44xx wings of TN 1270 were run at their test Re, M 0.15, α −6…22° in
  1° steps (29 points), spanwise 10, chordwise 16 against 32. The largest relative change per
  wing was 0.089 % (2.5-10-44.20), 0.144 % (2.5-12-44.24), 0.054 % (2.5-8-44.16), 0.250 %
  (2.5-8-44.24), 0.063 % (3.5-10-44.18.4), 0.121 % (3.5-12-44.22.1) and 0.054 %
  (3.5-8-44.14.7). One point per wing had |CL| < 0.05; its absolute change was at most
  1.4e-4. On the D12 wing (α 2°, spanwise 4) CL was 0.339524 at 16 and 0.339493 at 32
  panels (0.009 %). Pass.
* (b) The scorer's acceptance on the seven wings (tolerances: c_Lα 10 %, α_L0 0.5°, C_m,L0
  0.025, dC_m/dC_L 0.03). Passing went from c_Lα 7, α_L0 1, C_m,L0 7, dC_m/dC_L 7 (22 of 28)
  to 7, 6, 7, 7 (27 of 28). No metric was lost. α_L0 error on the same wings, old default →
  collocation: +0.759 → +0.374°, +0.506 → +0.123°, +0.924 → +0.537°, +0.218 → −0.163°,
  +0.830 → +0.444°, +0.796 → +0.412°, +0.753 → +0.365°. C_m,L0 errors fell in magnitude on
  all seven; c_Lα and dC_m/dC_L changed by ≤ 1e-4. Pass.
* (c) Four zero-camber wings were run at α −4, 2, 8° × β 0, 5° at 40 m/s, all six
  coefficients: canonical NACA 0012 rectangular; NACA 0012 tapered with 3° twist and 5°
  dihedral; NACA 0009 tapered; and NACA 0012 entered as coordinates, tapered with 2° twist and
  3° dihedral. All results were bitwise identical. Pass.
* (d) Navion, canonical model, default lattice, α −4…10° in 1° steps, no derivatives; one
  warm-up and seven interleaved runs each. The median was 2.420 s with the old default and
  2.265 s with collocation (×0.936; an earlier run on a loaded machine gave 2.267 s and
  2.309 s, ×1.018). Pass.

**Found after the switch: camber kinks.** The criterion covers smooth camber lines. On a
camber line with a slope discontinuity, collocation is first order with a sign that depends on
where the kink falls: it samples the slope at one point per panel, so the panel containing the
kink takes all or none of the jump, where `"panel_mean"` averages it. The AVL ↔ AeroSandbox
cross-validation (validation/results/cross-validation-aero.json, regenerated) emulates a
control deflection as such a kink at the hinge. Four control derivatives that passed under
`"panel_mean"` now fail its pre-registered rule:
* rectangular Cl_δa: −0.373 against AVL −0.325 (panel_mean −0.334);
* tapered CL_δf: 1.412 against 1.229 (1.249);
* tapered Cm_δf: −0.065 against −0.088 (−0.090);
* wing + tail Cl_δa: −0.394 against −0.338 (−0.355).

Wing + tail Cl_p moves by 1e-4 across its tolerance. These are strict xfails in
tests/test_cross_avl_asb.py with every level's value. The asb.vlm adapter itself rejects
control deflections, so the kink arises only from airfoil coordinates that carry one. For such
a section, `camber_normals = "panel_mean"` is the better rule. A slope rule for a kinked camber
line is #265.


## Low-aspect-ratio, V-surface, junction and near-plane flags
These flags mark geometries where a method's coefficients can differ from a refined vortex-lattice
solution (VLM 80 × 20) by more than 25 %. Each carries the interpolated error estimate in its
message, or "error unquantified (outside measured domain: …)" when the surface lies outside the
tabulated shapes (below); the flag decision itself still uses the clamped table.

**Definitions.**
* Aspect ratio (`asb3d.surface_metrics`) is span² / area of the lifting surface. A mirrored
  wing with gap/height < 0.6 is one surface (2ℓ, 2S); any other wing or half has span ℓ and
  area S.
* An unmirrored wing whose trace crosses y = 0 counts as joined, and so does a pair of
  unmirrored wings that are each other's mirror image and meet at y = 0
  (`asb3d.lifting_surfaces`). A V-surface is therefore treated the same whether it is entered
  mirrored, tip to tip, or as two halves.
* A *junction* (`asb3d.surface_junctions`) is a free end of one wing whose ¼- and ½-chord
  points lie within 5 % of its chord of another wing's chord surface.

**`asb.{aerobuildup,liftingline,vlm}_mirrored_pair_interference`** (unvalidated, all six
coefficients; table `MIRROR_PAIR_ERRORS`). Mirrored surfaces close to their own image:
* AeroBuildup: gap/height < 0.6 and Γ ≥ 13.8°;
* LiftingLine: gap/height < 0.6 and Γ ≥ 38.6°;
* VLM: halves joined (gap/height < 0.068) and Γ ≥ 86.2°.

**`asb.liftingline_low_aspect_ratio`** (unvalidated; CY, Cl, Cn when every flagged surface is
fin-like, |Γ| ≥ 60°, otherwise all six; table `LL_LOW_AR_ERRORS`). LiftingLine over-predicts a
low-aspect-ratio surface's normal force whatever its orientation. The table takes the largest
error over fins, flat wings, 45° surfaces and twin fins, so it over-flags rather than
under-flags (flat wings in particular).
* Free surface: AR < 2.77 (`LL_LOW_AR_MAX`).
* A fin end-plated at its root by a tailplane: from the junction table, AR < 1.13 … 1.29
  depending on the plate.
* A T-tail fin: no region at AR ≥ 1; below AR 1 the free-surface value is used.

**`asb.{aerobuildup,liftingline,vlm}_vtail_cy`** (unvalidated; CY, Cl, Cn; tables
`VTAIL_CY_ERRORS`, `VTAIL_ROLL_ERRORS`, `VTAIL_YAW_ERRORS` over AR 2 … 64 × Γ 1 … 75°). These
apply to a joined mirrored surface with 0 < Γ < the mirrored-pair threshold (13.8°, 38.6°,
86.2°); above it the mirrored-pair flag applies. The surface's own CY vanishes as Γ → 0, while
AeroBuildup and LiftingLine keep a finite side force on a flat wing, so their relative error
grows without bound towards Γ = 0 and changes sign on the way.
* A table cell is flagged when any of its corners exceeds 25 % in any of the three channels
  (corners, not the interpolated value, because of the sign change). Below 1° the 1° column is
  used, plus "growing as Γ → 0". Γ = 0 is not flagged: by symmetry there is no CY contribution.
* The quantities and message name the channels ("CY/Cl/Cn beyond 25 %", "Affected: …"). A CY
  error carries Cl and Cn with it. Cl and Cn are the surface's own moments about its root
  quarter-chord; on an aircraft the side-force error adds CY × arm to Cn.
* AeroBuildup: flagged for all Γ < 13.8° at AR ≤ 6; unflagged only in bands where the table
  shows small errors (Γ 5–6° at AR 8–11, 5–12° at 16, 6–12° at 23, 6–13.8° at 32 and 7–13.8° at
  ≥ 45). A main wing with a few degrees of dihedral is flagged too.
* LiftingLine: flagged for Γ < 38.6° at AR ≤ 6, and for Γ < 10°, 6°, 5° and 4° at AR 8, 16, 32
  and 64.
* VLM (default 10 × 10): flagged only for AR < 4 and Γ < 2°.

**`asb.aerobuildup_surface_junction`** (unvalidated; quantities as for the low-aspect-ratio
flag; tables `JUNCTION_ERRORS`, `TIP_PLATE_ERRORS`). AeroBuildup analyses each wing alone and
misses the end-plate effect of one surface on another (for example a tailplane on a fin). The
region is |interpolated estimate| > 25 %:
* fin with its root on a plate: AR < 1.6 at plate semispan / fin height q 0.5, < 1.9 at q 1
  and < 2.3 at q ≥ 3;
* T-tail fin (tip on the plate): AR < 1.4 … 1.7;
* H- and U-tails: a flat surface whose tip rests on a vertical plate is estimated from
  `TIP_PLATE_ERRORS`, keyed by where the tip meets the plate: the middle (H) or its root (U, a
  90° winglet).
Aspect ratio and q are clamped to the tabulated range for the flag decision. The
`conventional()` example aircraft (fin AR 1.5 on its tailplane) is flagged.

**Tabulated domain.** Outside these shapes the message gives no number:
* free surfaces: AR 0.5 … 12, taper ≥ 0.5, quarter-chord sweep ≤ 1.5°;
* V tables: AR 2 … 64, Γ 1 … 75°, taper ≥ 0.5, sweep ≤ 1.5°;
* junctions: the fin end at the plate's plane of symmetry, plate dihedral ≤ 1°, fin Γ ≥ 80°,
  AR and plate size inside the rows. Taper and sweep:
  * AeroBuildup root: taper ≥ 0.5, sweep ≤ 40°;
  * AeroBuildup T-tail: taper ≥ 0.5, sweep ≤ 10°;
  * LiftingLine: rectangular, sweep ≤ 1.5°.

A fin whose shape is not the table's own family flags from 25 % − 5 pp
(`asb3d.JUNCTION_SHAPE_MARGIN`). Outside its junction domain LiftingLine decides on the
free-surface value. The exception is a surface swept beyond 1.5°, which carries the sweep flag
on every coefficient anyway.

## Folded and near-vertical surfaces
The AVL adapter's exact panel-pair overlap test within one surface (docs/modules/avl-xfoil.md,
"Coincident and overlapping surfaces") also runs on the AeroSandbox path, with the same
thresholds and the same opt-in. It is one function, `avl.surface_self_overlap`, called by both
translations (`translate.aircraft_to_asb`, `avl.aircraft_to_avl`). A surface whose sections are
entered out of order (root, tip, mid) folds back over itself, and all three AeroSandbox methods
otherwise return meaningless coefficients for it, or divide by zero for an exact fold.

**Behaviour** (canonical models; native `asb.Airplane` input is solved as given):
* a fold lying on the panel below (largest separation ≤ 1e-13 c) → `SolverInputError` naming the
  surface, before the translation;
* a y–z trace that reverses within round-off (kink 180° to round-off, so the mitre stretch
  1/cos(κ/2) is unbounded) → `SolverInputError` from `_asb.kink_stretch`;
* a fold within 0.1 c, or with near area ≥ 0.23 c² → warning flag `translate.folded_surface`,
  and the adapters raise `SolverInputError` unless `options["allow_uncored_overlap"] = True`
  (the AVL opt-in), which adds `asb.folded_surface_unverified` (status `unverified`).
* The decision is the AVL translation's, case by case.

**Near-vertical surfaces and Y-symmetry.** A mirrored surface is **not** checked against its own
image: no mirror-overlap rule exists. A straight V of dihedral Γ at the plane of symmetry has its
halves s·sin 2Γ apart at distance s from the root, and no flag is raised between Γ = 75° and the
mirrored-pair VLM threshold at 86.2°. There, side force and roll converge at first order under
spanwise refinement, while CL (about cos²Γ times the in-plane value) converges slowly. AVL's own
lattice study flags CL as unconverged in that range.

The rest of the dihedral range is handled by existing rules:
* whole leading edge within 0.05 c of y = 0 (a V at 89.5–89.99°): rejected by the shared
  mirroring rule;
* exactly in the plane (90° at y = 0): translated as one centre-line surface,
  `translate.symmetric_ignored_in_plane`;
* beyond 90° at y = 0: rejected by the model (mirrored sections must have y ≥ 0);
* offset fins: continuous through 90°, with CL = 0 at 90° (no normal freestream component on an
  x–z plane).

## Verification (analytic references used by the tests)
* **Thin-airfoil theory** (2-D, inviscid, zero thickness): cl_α = 2π; for camber line z(x),
  with x = (1 − cos θ)/2: α_L0 = −(1/π)∫₀^π z′(cos θ − 1)dθ, A_n = (2/π)∫₀^π z′ cos nθ dθ,
  cm_c/4 = (π/4)(A2 − A1); NACA 4-digit z′ = 2m/p²(p − x) (x < p), 2m/(1−p)²(p − x) (x ≥ p);
  integrated numerically in `tests/aero_checks.py`. Flap: Δcm_c/4 = −½ sin θh (1 − cos θh) δ.
  NeuralFoil is *not* expected to reproduce these exactly (viscous, finite thickness); the tests
  use bands sized by the neglected O(t/c) effects and say so.
* **Prandtl–Glauert**: cl_α(M) = cl_α(0)/√(1 − M²).
* **Elliptic wing, Prandtl lifting line** (a0 = 2π): CL_α = 2π/(1 + 2/AR), CDi = CL²/(πAR).
  Helmbold's CL_α = 2πAR/(2 + √(AR² + 4)) is used as an approximate band only (not checked
  against a primary source).
* **Moment transfer**: M2 = M1 + (r1 − r2) × F; for a reference moved aft by Δx:
  Cm2 = Cm1 + (Δx/c̄)(CL cos α + CD sin α), Cn2 = Cn1 + (Δx/b)CY, forces and Cl unchanged.
* **Symmetry**: β → −β, p → −p, r → −r flip CY, Cl, Cn and keep CL, CD, Cm for a configuration
  symmetric about the x–z plane.
