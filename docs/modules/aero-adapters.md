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
`database.build_aero_table` (→ `aeroforge.aero_table/1`).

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

Gains are recorded per AeroSandbox surface in the result settings
(`control_gains_deg_per_rad[key][surface]`) and in the table notes. Channels derived from a
canonical model that cannot be bound only block runs that command them (warning otherwise);
explicit `control_surfaces` entries are always strict. Tests check the gains and the physical
outcome: Cm_δe < 0, Cl_δa < 0, Cn_δr < 0, CY_δr > 0, through both the native and the
canonical paths, plus twin, canted and V-tail fins and two-half wings
(tests/test_solvers_control_channels.py).

**Mixed surfaces.** `ruddervator` = elevator + rudder channels, `elevon` = elevator + aileron
channels. Each panel carries two co-located AeroSandbox surfaces `<id>:<channel>` with the
channel's parity; role commands drive both (e.g. `elevator` deflects every elevator and the
elevator channel of every ruddervator/elevon), `<id>:<channel>` addresses one. AeroSandbox adds
the effective-α shifts of co-located surfaces (exact superposition of δ) but multiplies their
drag factors (kulfan_airfoil.py), so a run commanding both channels of one surface warns that
section profile drag is approximate. Single-channel commands (all table increments) are exact.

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
ruddervators). Rotors are reported as warnings. Reference values:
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
| `provenance.solver, solver_version, inputs_hash, notes` | adapter id/version; sha256 of model hash (canonical) or geometry fingerprint + sweep settings; notes list frames, control gains, omissions, all warnings, and "provenance class: solver_output" |
| `provenance.flags, unvalidated` (optional keys) | model-form flags of the adapter runs (`AnalysisOutput.flags`, DECISIONS D-015), each with the table blocks it affects (`controls.flap`, …) |
| `provenance.extrapolated_deflections` (optional key) | δ values outside the canonical model's `deflection_min/max`, present only with `allow_extrapolated_deflections=True` (otherwise such δ raise) |

**Budget.** `limits.timeout_s` is the wall-clock budget of the whole build: each adapter
execution gets the time still remaining and the build raises `SolverTimeoutError` when it is
spent (fix of D3; before, it bounded each execution). CPU/memory limits apply per execution.

Arrays are flat, row-major, last axis fastest. Base CL/CD are stability-axis (equal to wind
axis at β = 0); the consumer reconstructs body forces with `F_b = qS·C_sbᵀ[−CD, CY, −CL]`.
LiftingLine tables have no damping entries (notes say why); VLM tables cannot have control
entries (VLM ignores deflections).

## Valid domains (declared in manifests; out-of-domain → warning on the result)
| Adapter | α | β | Mach | Reynolds (c̄) | Basis |
|---|---|---|---|---|---|
| `asb.vlm` | ±10° | ±10° | 0–0.3 | — | AeroForge policy for a linear inviscid method; incompressible: at M = 0.3 the isentropic stagnation density rise (1 + 0.2M²)^2.5 − 1 = 4.6 % |
| `asb.aerobuildup`, `asb.liftingline` | ±20° | ±20° | 0–0.3 | 3.1e2–3.0e8 | α: AeroSandbox's post-stall blend threshold; Mach: AeroForge-verified range only (AeroSandbox models more); Re: ±2σ of NeuralFoil's training inputs in ln Re (from the shipped npz; a moment interval, not a support bound) |
| `neuralfoil` | ±20° | — | 0–0.3 | 3.1e2–3.0e8 | as above; plus per-point warnings when `analysis_confidence` < 0.5 (AeroForge policy) or M > M_crit |

## Known limitations (all also in the manifests)
1. **VLM**: inviscid/incompressible; no fuselage; control deflections not modelled (rejected).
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
   `asb.control_section_moment_missing` for the moments about the deflected panels' hinge axes
   (hinge-axis component ≥ sin 15° along body y → Cm, z → Cn, x → Cl).
8. **LiftingLine — coplanar control wakes** (verification D4). Trailing legs run along +x from
   every strip edge with a 1e-8 m core; a downstream lifting line lying on the edge legs of a
   deflected surface sees a near-singular downwash. Flap ΔCm with the tail 4 c̄ aft (α 2°, 5°):

   | tail offset / c̄ | 0 | 0.005 | 0.01 | 0.02 | 0.05 | 0.1 | 0.2 | 0.5 | 1 |
   |---|---|---|---|---|---|---|---|---|---|
   | resolution 8 (default) | 0.1531 | 0.1456 | 0.1300 | 0.1047 | 0.0812 | 0.0718 | 0.0657 | 0.0580 | 0.0476 |
   | resolution 16 | 0.1380 | 0.0596 | 0.0574 | 0.0602 | 0.0634 | 0.0633 | 0.0614 | 0.0554 | 0.0459 |

   (scratch sweep, 2026-12-10, AeroSandbox 4.2.10). Below ≈0.1 c̄ the result depends on the
   discretisation; from 0.1 c̄ up the two resolutions agree within 13 %. Runs with a deflection
   whose edge legs pass within 0.1 c̄ (y–z distance) of another surface's quarter-chord line
   downstream carry the `unvalidated` flag `asb.liftingline_coplanar_control_wake` on all six
   coefficients. The upstream behaviour itself is not changed.
9. **AeroBuildup elevator power unverified**: 5° elevator ΔCm −0.295 vs −0.224 from a
   thin-airfoil-effectiveness × lifting-line-tail estimate (+32 %; verification report §1).
7. All three 3-D methods are quasi-steady: no α̇ derivatives; no propeller slipstream; no
   ground effect; Mach > 0.3 not verified by AeroForge.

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
