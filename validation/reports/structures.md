# Validation report: `aeroforge.analyses.structures` (M3 preliminary structures)

This is the implementer's report. No independent verification report exists for this module.
PR #72 was reviewed by an independent reviewer before merge; that review is recorded only as its
non-blocking findings in issue #86 (the wing-box error estimate, mirrored mass items, material
key names, the openaerostruct bundling flag, the 0.577 shear-ratio citation), outside the
repository, and does not state which section or beam checks it re-ran. Those findings were fixed
in PR #115 (§4, "Fix (issue #86)").

- **Tolerances** were fixed in each test module's docstring before the first run, and none was
  loosened afterwards. One assertion was corrected after the first run: it checked a
  non-existent `unit` key of an estimate, a test-code error unrelated to any tolerance.
- **Measured values** come from `uv run python validation/scripts/structures_measure.py`, which
  reuses the test fixtures, and from the end-to-end graph run in §6.
- **Run:** 2026-12-11 on branch feat/structures, with openaerostruct 2.12.2, OpenMDAO 3.45.2,
  numpy 2.5.5 and scipy 1.18.1.
- **Tests:** `tests/test_structures_{section,beam,wingbox,nodes,oas_oracle}.py`, 83 tests.

Status (verification status classes): every part is **implemented**; with no independent verification record,
no class above implemented is claimed. Section and beam are candidates for **numerically
verified** (closed forms, a NASA worked example and OpenAeroStruct as an independent oracle,
§1, §2, §5). The wing-box sizing's internal identities (load balance, sizing optimality, the
closed-form cap area, first-order spanwise convergence) pass with stated tolerances (§3, §4).
Nothing is **benchmark validated**: no measured structure has been compared.

## 1. Section: thin-walled single cell

| Check | Reference | Tolerance | Measured |
|---|---|---|---|
| NASA worked example: rectangular tube, mean line 5.8 × 2.8 in, t = 0.2 in, M_t = 1e5 in-lb, L = 60 in, G = 4e6 psi | [ASM-B8.3] Example Problem 1, pp. 20–21: A = 16.24 in², C = 17.2 in, K = 12.27 in⁴, τ = 15,394 psi, φ = 0.122 rad | half a unit in the last printed digit | A = 16.240000, C = 17.200000, K = 12.266865, τ = 15394.0887, φ = 0.122281 |
| Thin-walled rectangle with booms: Izz, Ixx, Ixz = 0, centroid, A, J, σ = −Mz̃/Izz, w'' = M/(EIzz) | closed forms in the test docstring | 1e-12 rel | Izz 2.2e-16, Ixx 0, J 0 |
| Booms-only box: web flow S/(2h), covers 0, shear centre b/2, f_s = 1/(2ht_w) | joint equilibrium [LAGACE-U15 p. 17] | 1e-12 rel | pass |
| Walls carrying direct stress: parabolic web flow, peak q_c + S t_w (h/2)²/(2Izz), shear centre b/2 | derived in the test | 1e-12 rel | pass |
| 12 random convex polygons (3–8 walls, both orientations, with/without booms): flow resultants equal (0, S, −x_S S + T) | equilibrium | 1e-10 rel | worst 8.9e-16 |
| 12 random polygons: θ' from ∮q/t ds equals T_sc/(GJ) with J from Bredt–Batho; pure torsion q = T/(2A) | [LAGACE-U15 pp. 21, 30], [ASM-B8.3 p. 10] | 1e-10 rel (1e-12 pure torsion) | worst 6.4e-16 |
| 8 random unsymmetric polygons: ∫σz̃ dA = −M, ∫σx̃ dA = 0 by independent Simpson quadrature | [LAGACE-U14 pp. 19–21] | 1e-10 rel | pass |
| Invalid sections (zero area, zero thickness, negative boom) rejected | — | — | pass |

## 2. Beam integration

Closed forms ([ASM-B4] Table B4.1.1-2, Vol. I §B4 pp. 3–4; signs flipped for an upward load):

| Check | Closed form | Meshes | Tolerance | Measured worst |
|---|---|---|---|---|
| Uniform load: S₀, M₀, tip deflection, slope; interior M and w | wL, wL²/2, wL⁴/8EI, wL³/6EI | 1, 3, 16, 64 elements | 1e-11 rel | 6.7e-16 (tip deflection) |
| Tip point load: deflection, slope, constant shear | PL³/3EI, PL²/2EI | 1, 5, 32 | 1e-11 | 2.2e-16 (n = 32) |
| Intermediate point load at L/4 | Pa²(3L − a)/6EI | 4, 20, 64 | 1e-11 | 4.4e-16 (n = 20) |
| Partial uniform load on [0, L/2] | wa³(4L − a)/24EI | 4, 12, 64 | 1e-11 | pass |
| Triangular load (degree-1 polynomial, non-constant) | w₀L/2, w₀L²/6, w₀L⁴/30EI | 1, 7, 64 | 1e-11 | 2.2e-16 |
| Stepped stiffness (EI₁ to EI₂ at a node) | superposition, test docstring | 5 | 1e-11 | pass |
| Shear deflection of a tip load; twist from tip torque with a shear-centre offset; distributed torque | PLf_s/G; (T − (x_ref − x_sc)P)L/GJ; tL²/2GJ | 8 | 1e-11 | pass |
| Load balance and superposition (cubic load plus point loads) | Σ applied | 10 | 1e-11 | pass |

**Elliptic load (not polynomial; √ singularity at the tip).** The predicted order was 1.5
from the 6-point Gauss error on the tip element, pre-registered as observed order in
[1.4, 1.6] with an error < 1e-4 at n = 64. Measured:

| n | root shear rel. error | root moment rel. error |
|---|---|---|
| 16 | 1.069e-5 | 2.521e-5 |
| 32 | 3.778e-6 | 8.908e-6 |
| 64 | 1.336e-6 | 3.148e-6 |
| observed order | 1.5002, 1.5001 | 1.5011, 1.5006 |

## 3. Wing-box sizing

Synthetic case: a planar trapezoid with half span 5 m and chord 2.0 → 1.0 m, a 12 % symmetric
box between the 15 % and 60 % chord lines, and 2024-T3. Design mass 1000 kg, q = 2500 Pa,
S_ref = 15 m². Cases: limit +3.8, limit −1.52, ultimate +5.7. Minimum gauges 0.8 mm,
n = 20 elements unless stated.

| Check | Reference | Tolerance | Measured |
|---|---|---|---|
| Root shear = lift − inertia relief, per case | load balance | 1e-11 rel | limit + 19201.551448 N both sides (2.2e-16); limit − −7666.620579 N (2.2e-16); ult + 28797.327173 N (4.4e-16) |
| Beam total load = root shear; relief = n g × box mass; case C_L = n m g/(qS) | identities | 1e-11 (C_L 1e-14) | pass |
| Lift integral equals an independent piecewise-linear integral of q(a + C_L b) | exact | 1e-11 | pass |
| Direct-stress margins ≥ 0 and the governing case at 0 | sizing optimality | ≥ −1e-9; min ≤ 1e-9 | ult +: −1.554e-15 (round-off: the final evaluation uses the last relief iterate); limit +: 0.502; limit −: 2.69 |
| Shear margins ≥ 0 | sizing | ≥ −1e-9 | 1.37, 4.95, 1.74 |
| Cap area equals the doubly symmetric box closed form A = max(0, (\|M\|max h/(2F_y) − I_walls)/h²) | engineering beam theory | 1e-9 rel | worst 9.2e-15 (3 of 20 elements need caps; elsewhere the 0.8 mm walls carry the moment) |
| Each cover/web group at minimum gauge or exactly at τ = τ_allow | sizing optimality | 1e-9 rel | pass |
| Relief fixed point: mass per span = ρ × section area; relief reduces the root moment | fixed point | 1e-9 rel | 4 iterations, box half mass 19.258218 kg |
| Point mass (35 kg at y = 2 m, x_ref + 0.4 m) and distributed mass (6 kg/m on 1–3 m, x_ref − 0.1 m): ΔS₀ = −ng m, ΔM₀ = −ng Σm y, ΔT₀ = ng Σm (x − x_ref) | superposition | 1e-10 rel | pass |
| Lift ahead of the shear centre twists the tip nose-up; positive n deflects up | sign check | — | pass |
| Basic/additional fit recovers exactly affine data; one condition → a = 0 | least squares | 1e-12 rel | pass |
| Box depth of the example's NACA 0012 tail at x/c = 0.15 and 0.6 equals 2y_t c | thickness coefficients as printed in [NASA-TM4741] p. 3 | 1e-4 rel | pass |
| Handbook materials (MIL-HDBK-5J B-basis allowables; keys `*_mil5j_b`, earlier keys kept as aliases) validate as canonical `Material` and equal the transcribed values (1 ksi = 6.894757293168e6 Pa, 1 lb/in³ = 27679.9047102 kg/m³) | [MIL-HDBK-5J] Tables 3.2.3.0(b1), 3.7.6.0(b1) | 1e-12 rel (density 1e-10) | pass |

## 4. Convergence of the spanwise discretisation

Each element is sized at mid-span for the worst load over its length, so the scheme is first
order. Pre-registered: successive differences decrease, the observed order is ≥ 0.8, and the
node's estimate |m(40) − m(20)| lies within a factor 2 of the first-order Richardson estimate
|m(40) − (2m(80) − m(40))|.

| n | box half mass (kg) | limit + tip deflection (m) |
|---|---|---|
| 10 | 19.490001 | 0.182465 |
| 20 | 19.258218 | 0.186193 |
| 40 | 19.164639 | 0.187960 |
| 80 | 19.123380 | 0.188810 |
| successive differences | 0.23178, 0.09358, 0.04126 | 0.003729, 0.001767, 0.000850 |
| observed order | 1.31, 1.18 | 1.08, 1.06 |

Estimator ratio: 1.134. On this case, whose strip stations sit on every uniform mesh, the
`numerical_error` the node reported (halved mesh) was a realistic error estimate at the node's
own `n`. **It under-estimated on real span loads** (review of #72): the beam mesh also gets a
node at every VLM strip centre, so n → n/2 was not a true halving.

**Fix (issue #86).** The node's mesh is now a coarse mesh (⌈n/2⌉ uniform elements plus every
load breakpoint) with every element bisected, and the convergence check sizes on the coarse
mesh too, so the two meshes differ by exactly a factor 2 in every element length
(`wingbox._mesh(..., bisect=True)`); the estimate `|v(fine) − v(coarse)|` is then the
first-order Richardson estimate of the reported value's error. Measured at the default
`n_elements = 40`, truth = first-order Richardson extrapolation `2 v(1920) − v(960)` of the
node at 1920 and 960 elements (box half mass; limit + tip deflection). The script that produced
these numbers built the three graphs: the example aircraft with `aero.span_load` (asb.vlm,
chordwise resolution 4, spanwise 4 or 12, α = 0° and 4°) and the stub loading at 31 strip
stations `y = 0.25 + 5 (k + 0.37)/31` that lie off the uniform meshes:

| case | elements (before → after) | true ÷ estimate before #86 | after #86 |
|---|---|---|---|
| example, resolution 4 | 60 → 80 | 1.14, 1.21 | 0.967, 1.042 |
| example, resolution 12 | 100 → 160 | 1.38, 1.47 | 0.967, 1.036 |
| 31 off-grid strips | 71 → 102 | 2.01, 2.31 | 0.969, 1.013 |

(The review measured 1.06/1.12, 1.27/1.35 and 2.1/2.25 against a truth at 640 elements.) The
estimate is now within 4 % of the true error on these cases, but it remains indicative, not a
bound: the deflection's locally observed order is slightly below 1. Regression test
`tests/test_structures_nodes.py::test_wing_box_error_estimate_on_off_grid_strips`
(pre-registered true ÷ estimate in [0.5, 1.1] at n = 20, truth from the node's nested pair at
n = 320): measured 0.9716 (mass) and 1.0200 (deflection). At n = 40 the box mass is still about 0.2 %
(≈ 0.04 kg) above the extrapolated value. The scheme over-estimates mass, which is
conservative.

## 5. OpenAeroStruct evaluation (independent oracle)

**Licence.** openaerostruct 2.12.2 is Apache-2.0. The wheel's METADATA says "License: BSD-3",
but the only licence file in the wheel is the full Apache License 2.0 text (LICENSE.md, 176
lines), and the long description states "Copyright 2018 MDO Lab / Licensed under the Apache
License, Version 2.0". This is recorded as a `[[override]]` in licenses/policy.toml, with
`bundling = "needs-review"` (issue #86): the review covers pip installation for these oracle
tests, not redistribution in a bundle.
- OpenMDAO 3.45.2 declares `License-Expression: Apache-2.0`, networkx 3.7 is BSD-3-Clause, and
  the remaining dependencies (numpy, scipy, matplotlib, requests) were already in the lock.
- All are allowed under AeroForge's open-source licence policy (permissive/copyleft permitted; proprietary/noncommercial/research-only excluded), and `scripts/license_audit.py` exits 0. The group is never
  distributed (`group:oas-oracle`).

**Installability.** OAS installs project-locally through the `oas-oracle` dependency group:
`uv sync --all-groups` adds openaerostruct, openmdao and networkx. It is **not a hard
dependency**, and the library never imports it.
- Network use: the only network call in OpenMDAO is in its `find_repos` CLI command (a GitHub
  plugin search), which runs only when a user invokes it. OAS itself has none, and neither
  sends telemetry.
- The tests run OpenMDAO with `reports=False` inside a temporary directory, so nothing is
  written to the repository.

**What was compared** (`tests/test_structures_oas_oracle.py`; tolerances in its docstring):

| Check | Tolerance | Measured |
|---|---|---|
| Wingbox section (`SectionPropertiesWingbox`): flat-skinned box from airfoil points at 15 %/60 % chord, depth 12 %, t_skin 2 mm, t_spar 3 mm, against the matched midline rectangle (W − t_spar) × (H − t_skin): material area | 1e-12 rel (identical algebra) | OAS 0.002496, ours 0.002496 (0) |
| Enclosed area: OAS subtracts the spar halves over the full depth, so the difference must be exactly −t_s t_w | 1e-10 rel | −5.99999999999e-6 against −6e-6 |
| Iz (vertical bending), Iy (chordwise), J: thin-wall versus OAS thick-wall bookkeeping | ≤ 3 max(t)/min(W, H) = 0.075 | Iz −1.85e-4, Iy −6.99e-5, J +5.94e-3 |
| Shear centre of the symmetric box equals the OAS beam axis (spar-depth-weighted spar position) | 1e-12 rel | pass |
| Tube (`SectionPropertiesTube`, r_o = 0.1 m, t = 2 mm) against a 256-gon CellSection on R = r_o − t/2: A, Iz, Iy, J | ≤ 2(π/N)² + (t/2R)² = 4.03e-4 | A −2.51e-5, I −2.28e-4, J −2.78e-4 |
| OAS spatial-beam FEM against `solve_cantilever` with the same EI and GJ: tube model, 10 elements, elliptic nodal forces and linear nodal torques | 1e-8 of the maximum, every node | deflection 1.9e-13, twist 3.5e-16 (tip 0.21301529388 m, −0.00246394601862 rad) |
| Same, wingbox model (OAS wingbox section properties) | 1e-8 | deflection 8.0e-14, twist 4.6e-16 (tip 0.184308618089 m) |
| Matched wingbox case: (OAS section + OAS FEM) against (CellSection + solve_cantilever); the deflection ratio must equal the Iz ratio and the twist ratio the J ratio | 1e-8 rel | w ratio 1.000185081521 = Iz ratio 1.000185081521; θ ratio 0.994099145262 = J ratio 0.994099145262 |

**Conclusion.** The two codes agree to round-off on the beam mechanics. On the matched
section they differ only by thin-wall O(t/ℓ) terms of known origin:
- a 0.02 % stiffer box in bending for OAS;
- a 0.6 % torsion difference, because OAS uses the full chordwise skin length in ∮ds/t
  while the midline model uses the midline length.

OAS stays an oracle and is not used as the sizing engine, because:
- it would make OpenMDAO a runtime dependency;
- its wingbox sizing is driven by gradient-based optimisation inside a coupled aerostructural
  problem rather than by the requirement-driven load cases used here;
- its FEM adds nothing over the exact cantilever integration for this beam model.

## 6. End-to-end graph (example aircraft, real asb.vlm)

Setup:
- Graph: `aero.span_load` (asb.vlm, spanwise and chordwise resolution 4, α = 0°, 4°,
  V = 50 m/s, 1000 m) feeding `structures.wing_box` (EAS 60 m/s).
- Model: the example aircraft with requirements n = +3.8 and −1.52, 2024-T3, spars at 15 %/60 %,
  0.8 mm gauges, MTOM 1100 kg.
- Both nodes `ok`, in 3.8 s.

| case | n | C_L | root shear (N) | lift − relief (N) | root moment (N m) | tip deflection (m) ± est. | tip twist (rad) | margin direct / shear |
|---|---|---|---|---|---|---|---|---|
| limit + | 3.8 | 1.206 | 18593.170717 | 18593.170717 | 45093.0 | 0.3909 ± 0.0076 | +0.01469 | 0.485 / 0.674 |
| limit − | −1.52 | −0.483 | −6302.734504 | −6302.734504 | −16158.3 | −0.1448 ± 0.0028 | −0.00532 | 2.96 / 3.93 |
| ultimate + | 5.7 | 1.810 | 27484.565439 | 27484.565439 | 66968.5 | 0.5823 ± 0.0113 | +0.02183 | 0.0 / 0.133 |
| ultimate − | −2.28 | −0.724 | −9859.292393 | −9859.292393 | −24908.5 | −0.2213 ± 0.0043 | −0.00818 | 1.60 / 2.15 |

Box half mass: 24.98 ± 0.34 kg (n = 40 against n = 20). Ultimate factors come from
"1.5 × limit (14 CFR 25.303)".

All four cases are flagged `outside_domain`: their C_L lies outside the swept range
[0.195, 0.557], so the loading is extrapolated linearly. For a linear VLM that extrapolation is
exact in the solver's own terms, but it carries no stall model. The span-load sweep should
bracket the case C_L, or the flag accepted knowingly.

## Limitations of this validation

- No experimental or certified-structure benchmark: the sizing is not benchmark validated. A
  future benchmark needs a published wing-box mass or measured deflection with its load case
  and geometry.
- No buckling, so no comparison against stiffened-panel test data is meaningful yet.
- The OAS comparison covers section properties and beam mechanics, not sizing. OAS sizes by
  optimisation with KS-aggregated failure, which is a different problem statement.
- The basic/additional decomposition was checked on synthetic affine data and through the
  graph with asb.vlm. Agreement of asb.vlm strip loads with lifting-line or experiment is the
  aero adapters' report (validation/reports/aero-adapters.md), not this one.
