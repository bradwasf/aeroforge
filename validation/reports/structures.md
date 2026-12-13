# Validation report: `aeroforge.analyses.structures` (M3 preliminary structures)

This is the implementer's report. No independent verification report exists for this module.
PR #72 was reviewed by an independent reviewer before merge; that review is recorded only as its
non-blocking findings in issue #86 (the wing-box error estimate, mirrored mass items, material
key names, the openaerostruct bundling flag, the 0.577 shear-ratio citation), outside the
repository, and does not state which section or beam checks it re-ran. Those findings were fixed
in PR #115 (§4, "Fix (issue #86)").

**Update.** An independent verification report now exists:
validation/reports/structures-verification.md. Its findings SV-1 to SV-7 are fixed in the fix
round of §7, and SV-8 is accepted there as a documented limitation. The rest of this report is
unchanged from the original run.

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

## 7. Fix round: independent verification findings (SV-1 to SV-8)

The verification report (validation/reports/structures-verification.md) recorded every
confirmed defect as a strict xfail test. This round fixed SV-1 to SV-7 and removed their xfail
markers. SV-8 (low) is accepted as a documented limitation, and its strict xfail stays, with
an updated reason. The verifier's test bodies are unchanged.

- **Run:** 2026-12-12 on branch fix/structures-sv, with Python 3.13.18, numpy 2.5.5 and scipy
  1.18.1.
- **Result:** the four verifier files and the five implementer files give
  416 passed and 1 strict xfail (284 + 1 of the 285 verifier tests, 132 implementer tests) (`tests/verify_structures*.py`, slow tests included, and
  `tests/test_structures_*.py`). The one strict xfail is SV-8 case (B).

| ID | Severity | Root cause | Fix | Test |
|---|---|---|---|---|
| SV-1 | low | `CellSection` documented that the midline must be a simple polygon but never checked it. | Exact orientation test on every wall pair: non-adjacent walls that cross, touch or overlap, and adjacent walls that fold back, raise `ValueError`. Plain-float path for n ≤ 8 (wing boxes have n = 4). | `verify_structures_section.py::test_S13_self_intersecting_rejected` (2); `test_structures_section.py::test_self_intersecting_midline_rejected` (5), `test_simple_non_convex_midlines_accepted` (3) |
| SV-2 | low | Torque equivalence and the shear centre took moments about the global origin, as did the area and centroid sums. Far from the origin these are small differences of large terms. | Every integral uses coordinates relative to a pole `P₀` (the mean of the nodes); only absolute positions are translated back. | `test_S7a…[36]`, `test_S9…[36]`, `test_S11_translation_shear_centre[1000.0]`; `test_structures_section.py::test_shear_centre_and_flow_far_from_the_origin` (2) |
| SV-3 | medium | `solve_cantilever` matched a point load to a node with `argmin` on distances; with a NaN `y` that picked the root, and the off-node test compared against NaN. | Point-load `y`, force and torque must be finite. The node-match tolerance is the documented `NODE_MATCH_REL = 1e-12`. Errors are `BeamInputError`, a `ValueError` with a `field` attribute (e.g. `point_loads[0].y`). | `verify_structures_beam.py::test_B8_nan_point_load_position_rejected`; `test_structures_beam.py::test_rejects_nonfinite_and_nonphysical_input[nan-point-y]`, `test_off_node_point_load_names_its_index` |
| SV-4 | low | No checks on node finiteness, `x_ref` or stiffness arrays. | Nodes and `x_ref` must be finite. Stiffness arrays need one value per element (`BeamInputError`, not `IndexError`), with EI and GJ finite and > 0, f_s/G finite and ≥ 0, and x_sc finite. | `test_B8_nonfinite_and_nonphysical_rejected` (6); `test_rejects_nonfinite_and_nonphysical_input` (9 more) |
| SV-5 | medium | `lift_half` integrated the extended lift polygon from its first node. With `root_y` outboard of strips, that node is the first strip, not the box root. | `lift_half` (`lift_half_wing`) is `∫ L' dy` over [box root, tip] of the same piecewise-linear `L'` the beam carries: the polygon is clipped at the root, with `L'(y₀)` by linear interpolation. Defined in docs/modules/structures.md §4. | `test_W1_case_C_root_cut_reported_lift` (3), `test_W1_node_root_y_lift_balance`; `test_structures_wingbox.py::test_root_cut_lift_is_the_lift_the_beam_carries`; `test_structures_nodes.py::test_wing_box_root_cut_lift_balances_root_shear` (stub) and `test_span_load_node_with_asb_vlm_root_cut_balance` (real asb.vlm strips, end to end) |
| SV-6 | medium | `size_wing_box` validated only the design mass and the spans of point and distributed masses. | `WingBoxInputError`, a `ValueError` with a `field` attribute, for: load cases (kind, load factor, q > 0); `cm_ac`; `lift_chord_fraction` in [0, 1]; point and distributed mass fields; minimum gauges; `n_elements`; the relief settings. | `test_W10_invalid_inputs_rejected` (8); `test_structures_wingbox.py::test_invalid_inputs_raise_a_typed_error_naming_the_field` (18) |
| SV-7 | low | `_mesh` merged a point-mass station within 1e-9 of the span into a neighbour node, then `solve_cantilever` refused the load as off-node. | Every point-mass station is a mesh point. Merging is clustered against the last kept node, so a merged station is always within `MESH_MERGE_REL × span` (1e-9) of a node, and the point mass is applied at that node. On meshes without chained near-duplicates the mesh is unchanged. | `test_W10_point_mass_near_node_carried`; `test_structures_wingbox.py::test_point_mass_merged_into_a_mesh_node_is_applied_at_that_node` |
| SV-8 | low | The tip-deflection `numerical_error` is the first-order Richardson value `|v(h) − v(2h)|`. At observed order p it equals (2^p − 1) times the true error. | **Accepted as a documented limitation; not fixed.** The estimate is unchanged and documented as indicative, not a bound (docs §5, this report §4, the node's method string), with the basis now stated: true ÷ estimate = 1/(2^p − 1). | `verify_structures_wingbox_convergence.py::test_W7ii_estimate_bounds_true_error`: case (A) passes; case (B) stays a **strict xfail** (pre-registered ≤ 1 check unchanged, reason updated). Drift guard: `test_structures_nodes.py::test_wing_box_error_estimates_within_indicative_range_at_default_n` |

**SV-2 measured** on exactly representable integer polygons translated by integer offsets, so
the float input itself is exact (worst of three polygons):

| offset (widths) | shear centre before | after | f_s before | after |
|---|---|---|---|---|
| 1e2 | 7.0e-12 of width | 2.7e-15 | 1.3e-14 | 0 |
| 1e3 | 1.2e-9 | 3.9e-14 | 2.3e-13 | 0 |
| 1e5 | 1.3e-5 | 4.0e-12 | 2.4e-11 | 0 |

The remaining error grows linearly with the distance. It is the rounding of the absolute result,
about ε × offset. Verifier cell 36, the near-flat triangle, went from 2.35e-10 of the width to
1.0e-14.

**SV-5 measured.** In the verifier's case (C), limit +, the reported lift went from 15611.9 N to
12412.0 N, the lift on the box span. Through the node with `root_y = 1.0` (stub loading),
limit +, it went from 20741.7 N to 16922.6 N. Lift − relief now equals the root shear to 1e-11
in both. The beam loads, sizing, deflection and twist did not change.

**SV-8: why the estimate was kept and the limitation accepted.** Measured on the issue #86
case with 31 off-grid strips at n = 40:

| estimate | true ÷ estimate |
|---|---|
| box mass | 0.9702 |
| tip twist (every case) | 0.9547 |
| tip deflection | 1.0135–1.0136 |

- **Why the deflection ratio exceeds 1.** The deflection's observed order on the node's nested
  pair is 0.990 (n = 40) and 0.981 (n = 80). The relation true ÷ estimate = 1/(2^p − 1)
  predicts 1.014 at p = 0.990, so the excess is fully explained by p being slightly below 1.
  The ratio is ≤ 1.1 only for p ≥ log₂(1 + 1/1.1) = 0.933 (1.23 at p = 0.86, 1.35 at
  p = 0.8).
- **Why the estimate is not inflated.** A safety factor (for example a grid-convergence
  index) would make the estimate conservative but not a proven bound. It would also change
  every reported `numerical_error`, and this round leaves results for valid inputs unchanged.
- **What the docs promise.** docs/modules/structures.md §5 already said "indicative, not a
  bound" before the verification was written. The verification's severity rule (Part 1 §1.5)
  grades a ratio ≤ 1.1 on an estimate documented as not a bound as a **low** finding. It
  grades the failure; it does not turn it into a pass.
- **How it is tested.** The verifier's pre-registered check, true ÷ estimate ≤ 1 for every
  reported `numerical_error` (W7(ii)), is unchanged. Case (B) remains a strict xfail, whose
  reason now records SV-8 as an accepted documented limitation. The guard against drift is a
  separate implementer test,
  `test_structures_nodes.py::test_wing_box_error_estimates_within_indicative_range_at_default_n`.
  It runs on the same off-grid node case at n = 40 and checks every estimate (mass, and the
  deflection and twist of each case) at ≤ 1.1 against a truth at n = 320. Measured: mass
  0.971, deflections 1.012, twists 0.955.

**Implementer tests corrected.** `test_structures_section.py::_random_cell` drew vertex angles
at random and sorted them. When every angle fell in an arc shorter than π, the closing wall
could cross another wall. Seeds 103, 201 and 203 gave self-intersecting cells, checked by hand,
which the SV-1 check now rejects. The generator now redraws the angles and radii only when the
draw self-intersects. The test is an independent one in the test file (segment-pair parameter
solve), not the module's check, although the two agree on 20,000 seeds.
- Of the 32 seeds the tests use, only 103, 201 and 203 change. Every other seed, including 1,
  101, 106, 107 and 207, reproduces main exactly: nodes, thicknesses and booms.
- Across 20,000 seeds, 674 first draws are redrawn, all of them self-intersecting.
- Re-measured with `validation/scripts/structures_measure.py`: equipollence worst
  1.8e-15 and twist/Bredt worst 3.2e-16, within the §1 tolerances.

**Independent re-check of this round.** The re-check asked for four changes, all made:
- The SV-8 case-(B) check had been relaxed to ≤ 1.1 after the fact. The pre-registered ≤ 1
  check is restored as a strict xfail, and the ≤ 1.1 drift guard moved to the implementer's
  tests.
- The order bound for a ratio ≤ 1.1 had been given as p ≥ 0.86. It is p ≥ 0.933.
- The random-cell generator had redrawn simple polygons that were not star-shaped. It now
  redraws only self-intersecting draws.
- `solve_cantilever` errors are now the typed `BeamInputError` with a `field` attribute.

**Results for valid inputs unchanged.** Key outputs were compared before (origin/main 8d523f86)
and after, on ten configurations:
- the verifier's synthetic box at n = 20, at n = 40, bisected, with 31 off-grid strips, cut at
  `root_y = 1.2`, and with point and distributed masses, `cm_ac = −0.05` and lift at 30 %
  chord;
- the node with the stub loading (default settings, and `root_y = 1.0`);
- the node with the off-grid loading;
- the node with real asb.vlm strips on the example aircraft, the §6 setup with the default 40
  elements.

The table gives the largest relative change per group (margins: absolute):

| configuration | mass | deflection | twist | margins | loads | t, caps | EI, GJ, x_sc | numerical_error | lift_half |
|---|---|---|---|---|---|---|---|---|---|
| synthetic n = 20 | 0 | 4e-16 | 3e-16 | 0 | 4e-16 | 0 | 9e-16 | — | 0 |
| synthetic n = 40 | 0 | 1e-16 | 2e-16 | 3e-15 | 9e-16 | 0 | 1e-15 | — | 0 |
| synthetic n = 20 bisected | 0 | 1e-16 | 2e-16 | 3e-15 | 9e-16 | 0 | 1e-15 | — | 0 |
| synthetic, off-grid strips | 0 | 2e-16 | 0 | 4e-16 | 0 | 8e-15 | 7e-16 | — | 0 |
| synthetic, root cut 1.2 m | 0 | 2e-16 | 5e-16 | 9e-16 | 5e-16 | 0 | 1e-15 | — | **−20.5 %** (SV-5) |
| synthetic with masses | 0 | 2e-16 | 4e-16 | 9e-16 | 1e-15 | 0 | 9e-16 | — | 0 |
| node, stub | 0 | 8e-16 | 2e-15 | 3e-15 | 2e-16 | 2e-14 | 1e-14 | 1e-12 | 0 |
| node, off-grid | 1e-16 | 1e-15 | 4e-16 | 1e-14 | 3e-15 | 4e-14 | 8e-15 | 5e-13 | 0 |
| node, stub, root_y 1.0 | 0 | 4e-16 | 4e-16 | 3e-15 | 0 | 1e-14 | 7e-15 | 8e-12 | **−18.4 %** (SV-5) |
| node, asb.vlm example | 0 | 2e-16 | 6e-16 | 6e-15 | 2e-16 | 4e-14 | 0 | 1e-12 | 0 |

Notes on the table:
- Every non-zero change except `lift_half` is round-off from the pole-relative section
  arithmetic.
- Cap areas come from a root-finder tolerance of 1e-14 of the bracket.
- `numerical_error` is the difference of two nearly equal values, so round-off is amplified
  there.
- The sizing of the synthetic box with off-grid strips at n = 40 takes 0.241 s, against
  0.225 s before.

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
