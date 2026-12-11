# Validation report: `aeroforge.analyses`

This is the implementer's report for T08. It was independently verified
(validation/reports/analyses-verification.md). The implementer then fixed defects D1–D11; §9
lists the fixes and their regression tests.

- Tolerances were set before each test was first run, and the reasoning for each is in the test
  source. No tolerance was loosened after a run.
- Measured errors come from `uv run python validation/scripts/analyses_measure.py`.
- Navion comparisons come from `uv run python validation/scripts/analyses_navion_reference.py`.
- Run date: 2026-12-10, on branch feat/analyses after merging main; defect fixes re-run the same
  day.
- "Pass" means the test in `tests/test_analyses_*.py` passed at the stated tolerance.

## 1. Closed forms against numerical integration (verification)

| Check | Reference | Tolerance | Measured relative error |
|---|---|---|---|
| Breguet propeller range vs integrated constant-C_L cruise | `breguet_range_prop` | 1e-8 (DOP853 rtol 1e-10) | 2.00e-15 |
| Jet range at constant altitude and C_L vs integration | `jet_range_constant_altitude_cl` | 1e-8 | 5.33e-15 |
| Propeller endurance closed form vs loiter integration | `breguet_endurance_prop` | 1e-8 | 4.44e-16 |
| Jet endurance closed form vs loiter integration | `breguet_endurance_jet` | 1e-8 | 6.66e-16 |
| Electric range: mission integration + root find vs Hepperle eq. 8 | [HEPPERLE-2012] | 2e-5 (Brent xtol 1 m on ~1e5 m) | 1.11e-15 |
| Ground roll: quadrature vs constant-thrust closed form | `ln(A/(A−BV²))/(2B)` | 1e-9 (quad epsrel 1e-12) | 0 |
| Ground roll with no aero and no friction | `s = V²/2a`, `t = V/a` | 1e-12 | pass |

The integration errors in the first rows sit near machine precision because these integrands
are smooth. Each tolerance is the a-priori bound, not the measured value.

## 2. Analytic optima and limits

| Check | Reference | Tolerance | Result |
|---|---|---|---|
| C_L at maximum L/D | `√(C_D0/K)` | 1e-6 (bounded minimiser, xatol 1e-12 on a flat optimum) | 4.97e-9 |
| C_L at minimum power | `√(3C_D0/K)` | 1e-6 | 1.49e-8 |
| C_L at jet-range optimum | `√(C_D0/(3K))` | 1e-6 | 1.52e-8 |
| (L/D)max | `1/(2√(C_D0 K))` | 1e-14 | pass |
| Envelope minimum-power speed | `K C_L² = 3 C_D0` | 1e-6 | 3.86e-12 |
| V_y = V_min-power for constant-power, constant-η propeller | analytic | 1e-6 | pass |
| Best glide ratio and minimum sink | `(L/D)max`; `V C_D/C_L` at `√(3C_D0/K)` | 1e-10 | pass |
| Ceilings: 0 < service < absolute; best RC at the absolute ceiling ≈ 0 | definition | ordering; \|RC\| < 2e-3 m/s (bisection xtol 0.1 m) | pass |
| Constraint design point, cruise curve only | `T/W = 2√(C_D0 K)` at `W/S = q√(C_D0/K)` | T/W 1e-7; W/S 2e-3 (flat minimum: second-order in W/S) | pass |
| Design point at the stall limit when it binds | `½ρV_S²C_Lmax` | 1e-12 | pass |

## 3. Constraint equations reproduce hand-derived values

| Check | Tolerance | Result |
|---|---|---|
| Stall W/S limit `½ρ0 V² C_Lmax/β` | 1e-14 | pass |
| Jet cruise `T/W = q C_D0/(W/S) + K (W/S)/q` (β = α = 1) | 1e-14 | pass |
| Propeller loading = jet loading × V/η_p | 1e-14 | pass |
| Climb gradient with `n = cos γ` | 1e-13 | pass |
| Best-rate climb (propeller) at V_min-power | 1e-9 | pass |
| Jet takeoff: required T/W inverts the closed-form ground roll | 1e-8 (Brent xtol 1e-12 + quad) | pass |
| Landing W/S limit from the quadratic in V_S | 1e-10 / 1e-12 | pass |
| Feasibility margin −10 % when 10 % over the stall limit | 1e-12 | pass |
| Propeller takeoff T/W increases with W/S | strict monotonicity | pass |

## 4. Propulsion

| Check | Reference | Tolerance | Result |
|---|---|---|---|
| Actuator disk `η_i → 1` as T → 0 | limit | 1e-12 abs | pass |
| `η_i = 0` at V = 0; `η_i = 2/3` at T/(qA) = 3 | algebra | exact; 1e-14 | pass |
| `η_i = TV/P_i`; thrust from power inverts power from thrust (hypothesis) | identity | 1e-12; 1e-9 (Brent) | pass |
| Static power `T^{3/2}/√(2ρA)` | momentum theory | 1e-13 | pass |
| Shaft power = P_i/k_loss vs AeroSandbox `propeller_shaft_power_from_thrust` | [ASB-4.2.10] oracle | 1e-12 | pass |
| Map: J, T, η = J C_T/C_P, Q·2πn = P; rotation speed for a given power | definitions | 1e-14; 1e-9 | pass |
| Gagg–Ferrar: σ = 1 → 1; σ = 0.5 → (0.5−0.117)/0.883 | [SUAVE]/[RCAIDE] | 1e-15 | pass |
| Electric draw, battery endurance, Hepperle range | definitions, [HEPPERLE-2012] | 1e-15 | pass |
| Propulsion table layout, contract fields, row-major order | docs/contracts/aero-table.md | exact keys; 1e-15 | pass |
| ISA stand-in vs AeroSandbox `Atmosphere(method="isa")`, p/T/ρ (hypothesis 0–32 km) | [ASB-4.2.10] | 1e-10 | pass |
| ISA sea level and tropopause temperature 216.65 K | US 1976 defining values | 1e-15; 1e-9 abs | pass |

## 5. Rotorcraft (momentum theory)

| Check | Tolerance | Result |
|---|---|---|
| Hover `v_h`, `P = T^{3/2}/√(2ρA)` | 1e-15 / 1e-14 | pass |
| Climb power equals actuator-disk ideal power at FM = 1 (hypothesis); V_c = 0 gives hover / FM; descent rejected | 1e-12 / 1e-13 | pass |
| Climb power with FM < 1: `T(V_c+v_i) + T v_h(1/FM − 1)` (constant hover profile power; D6). At V_c = v_h, FM = 0.7: 2.0465 T v_h (the former form gave 2.311). The increment over hover is independent of FM. | 1e-12 | pass |
| Edgewise induced power: V = 0 gives hover; `T v_h²/V` at V = 50 v_h (difference ~(v_h/V)⁴/4); Glauert fixed point | 1e-14 / 1e-6 / 1e-12 | pass |
| Multirotor hover power and endurance; 8 rotors draw less than 4 | 1e-14 / 1e-15 | pass |

## 6. Mass, conservation and monotonicity

| Check | Reference | Tolerance | Result |
|---|---|---|---|
| Buildup conservation (hypothesis): Σm, first moment about the CG = 0, symmetric tensor | exact | 1e-14 / 1e-12·scale | pass |
| Dumbbell inertia; product-of-inertia sign convention | analytic | 1e-14 / 1e-15 | pass |
| Splitting a body into parts leaves the inertia unchanged | parallel-axis theorem | 1e-15 abs | pass |
| Radius-of-gyration formula | [JSBSIM-AEROMATIC] | 1e-15 | pass |
| All 14 Raymer GA component weights vs AeroSandbox (hydraulics fed AeroSandbox's own K_h(M) fit) | [ASB-4.2.10] oracle | 1e-10 (furnishings 1e-3; see note) | pass |
| Vertical tail: S_vt^0.873 (Raymer eq. 15.48 as publicly reproduced; D1) vs AeroSandbox's 0.876. The ratio is exactly (S_vt/ft²)^0.003, and the deviation is asserted to be present. | [RAYMER-VT-PUBLIC], [ASB-4.2.10] | 1e-10 after removing the factor | pass |
| Raymer component weights increase with gross mass | monotonicity | strict | pass |
| Mission: start mass − end mass = Σ segment fuel; segment masses chain | conservation | 1e-12; exact | pass |
| Mission: more payload at the same fuel gives shorter range | monotonicity | strict | pass |
| Payload–range corners A < B < C < D in range; payload 320/320/270/0 kg | construction | exact | pass |
| Mass node vs direct buildup | exact | 1e-14 | pass |
| Mass Monte Carlo: N(·, 5 kg) on one item, 500 samples, seed 7 | sampling theory | std within 4·3.2 %; mean within 4·0.224 kg; reproducible | pass |

Note on furnishings: AeroSandbox uses a smooth maximum with 10 lb softness where this code uses
a hard maximum. At this point the difference is below 0.01 lb, which is a relative 1e-3 bound.

## 7. Static stability and graph integration

| Check | Tolerance | Result |
|---|---|---|
| Neutral point is the same for any moment reference point | 1e-12 | pass |
| Node neutral point vs analytic stub (`x_np = x_ref − C_mα/C_Lα c̄`) | 1e-12 | pass |
| Polar node recovers the stub's C_D0 and K; noise-free data gives standard error < 1e-12 | 1e-10 | pass |
| Polar fit recovers an exact parabola; flags non-parabolic data | 1e-10 | pass |
| Torenbeek air segments vs AeroSandbox `field_length_analysis_torenbeek` | 1e-6 (AeroSandbox smooth max ≈ 4e-8) | pass |
| Graph end-to-end; incremental re-run recomputes only stale nodes; an engine change touches only propulsion consumers | exact | pass |
| Mission tolerance study (D2, R1, R2): reported value = middle level; error = \|x_mid − x_fine\| + 2·\|∂x/∂R_cruise\|·(xtol_fine + 4ε R_cruise) + 64ε\|x\|; successive differences shrink above the rounding floor. On the graph test mission the range differences are 0.122 m, then 1.3e-8 m; the estimates are 2.0e-4 m (range), 1.77e-8 kg (fuel_used, formerly 0.0), 3.3e-6 s (time) and 0.23 J (energy_used), and no "not converging" warning is raised. | exact bookkeeping (1e-6, the finite-difference slope) | pass |
| The tolerance study bounds the error against an independent tighter run (rtol 1e-13, xtol 1e-6 m); measured below | \|R_mid − R_ref\| ≤ estimate | pass |
| Sizing design point (D8): the analytic cruise-only optimum lies within the estimated W/S and T/W errors; measured below | containment | pass |
| Mass-node inertia rounding bound (D7) contains the float-vs-exact-rational error of the parallel-axis sum | containment | pass |
| Domain flags (D3, D4, D9): no flag in domain; Mach, Re, C_L > C_Lmax and payload-range corners flagged; V_max at the search bound flagged as a lower bound; rounding at V_stall does not flag | exact | pass |
| Envelope domain (R3): every reported speed (V_min, V_max, V_y, V_x, V_min-power, V_max-L/D) and V_y at each ceiling checked against the polar fit range, C_Lmax, Mach and Re; the quantities listed per row equal those whose C_L, recomputed in the test, lies outside the fit range. On the graph test aircraft (fit max ≈ 1.05, C_Lmax 1.5) V_min, V_x, V_min-power and both ceilings are flagged at every altitude; V_y and V_max are not | exact (1e-12 margin on the recomputed C_L) | pass |
| Propagation (R4, R5): an MTOM-exceeding mass case marks that case's mass, CG and inertia `outside_domain` and its static margin; an `outside_domain` polar flags `upstream:polar` on the mission and envelope | exact | pass |
| Nodes do not mutate the model or their inputs; reruns give identical recorded inputs | exact | pass |

**Tolerance studies** (`analyses_measure.py`). Mission: climb to 2500 m, max-range cruise at
55 m/s, 30 min reserve loiter, on 100 kg of fuel:

| level (rtol, xtol m) | range m | \|Δ\| to previous level m |
|---|---|---|
| (1e-08, 1) | 989913.672829 | — |
| (1e-10, 0.01) | 989913.497397 | 1.754e-01 |
| (1e-12, 0.0001) | 989913.497397 | 1.141e-08 |
| reference (1e-13, 1e-06) | 989913.497397 | \|R_mid − R_ref\| = 2.678e-09 |

| quantity | estimate | \|mid − reference\| |
|---|---|---|
| range (m) | 2.000e-04 | 2.678e-09 |
| fuel_used (kg) | 1.820e-08 | 4.547e-13 |
| time (s) | 3.637e-06 | 7.276e-10 |

The differences shrink by 7 orders of magnitude from one level to the next, so the study
converges. Each estimate is dominated by the fine root term
`2·|∂x/∂R_cruise|·(xtol + 4ε R_cruise)` and bounds the actual error. The bound is loose, by
4–5 orders of magnitude, because Brent's root lands much closer than xtol; it is a guaranteed
bracket, not a prediction of the error (defect R1).

Sizing design point, cruise curve only (analytic optimum `T/W = 2√(C_D0 K)` at `W/S* = q√(C_D0/K)`):

| quantity | actual error | estimated error |
|---|---|---|
| W/S (minimiser) | 4.463e-05 Pa | 9.028e-05 Pa |
| T/W | 1.388e-17 | 1.550e-13 |

## 8. Navion reference comparisons (data/reference/navion/source-data.json)

All reference values are read from the JSON at run time; `tests/test_analyses_navion_reference.py`
checks this.

**Roll inertia from the radius-of-gyration method.** The method is JSBSim aeromatic++ "light GA",
with R̄x = 0.27, and it is a validation check: the method is compared with flight-derived data.

| Source | Mass (kg) | Span (m) | Ixx reference (kg·m²) | Ixx estimate (kg·m²) | Error |
|---|---|---|---|---|---|
| [SUIT-TND6643] Table I | 1335.8 | 10.166 | 1742 | 2516 | **+44.4 %** |
| [TEPER-CR96008] Table X-A | 1246.3 | 10.180 | 1421 | 2354 | **+65.7 %** |

The estimate overpredicts by 44–66 %. Aeromatic applies its constants to the empty aircraft.
Here they are applied to each source's stated gross mass, because the reference inertias are
for that loading, so the comparison is not like-for-like. Even so,
the error is large: treat these estimates as order-of-magnitude only, and supply measured or
CAD inertia where available. Iyy and Izz could not be checked because the transcribed sources
do not give the fuselage length.

**Neutral point from published derivatives.** This is a consistency calculation, not
validation: `x_np = x_ref − (C_mα/C_Lα) c̄`, where `x_ref` must be the CG that C_mα refers to.
Suit gives the body-axis C_Zα, so the calculation takes C_Lα ≈ −C_Zα. The exact relation is
`C_Lα = −C_Zα cos α + C_Z sin α + C_Xα sin α + C_X cos α` (from `C_L = −C_Z cos α + C_X sin α`);
the last three terms are neglected (see the interpretation below for their size). σ(x_np)
propagates Suit's printed standard deviations of C_mα and C_Zα to first order. Those σ belong
to the flight-identified test-CG derivatives, and `x_np = x_test − C_mα,test/C_Lα` with the
test CG fixed, so the C_Lα term uses C_mα at the test CG (re-check observation O2: the first
version used the corrected C_mα there, which gave 0.39 instead of 0.35 %MAC for FTC II).

**Correction (verification defect D5).** The first version of this table paired Suit's
Table VII C_mα of −0.63 / −0.70 with x_cg = 25 % MAC, and reported x_np = 39.5 / 39.4 %MAC.
Those C_mα values refer to the flight-test CG, which Suit does not print (source conflict 4 in
the JSON). Table VII also gives C_mα "corrected to 25 % c.g.", −0.77 / −0.84, and the table
below uses those with x_ref = 25 % MAC. The earlier conclusion, that Suit and Teper agree on
static margin within one point of MAC, was wrong and is withdrawn.

| Source | C_Lα (/rad) | C_mα (/rad) | ref. CG (%MAC) | x_np (%MAC) | σ(x_np) (%MAC) | Static margin (%MAC) |
|---|---|---|---|---|---|---|
| Suit FTC I (flight, flaps 0°) | 4.33 | −0.770 | 25.0 | 42.8 | 0.14 | 17.8 |
| Suit FTC II (flight, flaps 20°) | 4.86 | −0.840 | 25.0 | 42.3 | 0.35 | 17.3 |
| Teper Table X-B (estimate) | 4.44 | −0.683 | 29.5 | 44.9 | — | 15.4 |

| Suit case | C_mα at test CG | implied test CG (%MAC) | Teper − Suit x_np (%MAC) | Suit C_mα that would match Teper | Suit C_Lα that would match Teper |
|---|---|---|---|---|---|
| FTC I | −0.63 | 28.2 | +2.1 | −0.861 | 3.87 |
| FTC II | −0.70 | 27.9 | +2.6 | −0.966 | 4.22 |

The implied test CG, 28.2 / 27.9 % MAC, is consistent between the two flight conditions. This
supports reading the 25 % values as a moment transfer of the test-CG values.

**Interpretation.** No AeroForge aerodynamic prediction enters this table. The former
39.5 / 39.4 %MAC was a CG-referencing error in the comparison script, not a method result.
There is therefore no AeroForge method to retune, and none was.

What remains is a real disagreement between the two published sources: Suit's flight-derived
neutral point lies 2.1 to 2.6 %MAC forward of Teper's estimate.
- **Not printed precision or Suit's stated scatter.** These account for 0.14 / 0.35 %MAC
  (1σ), so the difference is about 15σ / 7σ (14.9σ / 7.4σ). Matching Teper would need Suit's
  C_mα to be −0.86 / −0.97 instead of −0.77 / −0.84 (≈ 15σ / 11σ), or C_Lα to be 11 % / 13 %
  lower.
- **Not the C_Lα ≈ −C_Zα approximation.** The neglected terms are `−C_Zα (cos α − 1)` (the
  approximation also sets cos α = 1), `C_Z sin α`, `C_Xα sin α` and the first-order `C_X cos α`. A change δC_Lα moves x_np by
  `C_mα,test δC_Lα / C_Lα²`. The trim α and C_X are not transcribed, so the terms are bounded,
  not computed. Assumptions: trim α ≤ 0.1 rad, and |C_X| ≤ 0.1, the order of a light
  aircraft's drag coefficient (an assumed bound, not a Suit value). Then:
  - |C_Zα (cos α − 1)| ≤ 0.022 / 0.024 (C_Zα ≈ −C_Lα);
  - |C_Z sin α| ≤ 0.028 / 0.076, using |C_Z| ≤ C_L + |C_X| sin α and Suit's trim C_L of
    0.271 / 0.753;
  - |C_Xα sin α| ≤ 0.026 / 0.137 (Suit's C_Xα 0.262 / 1.37);
  - |C_X cos α| ≤ 0.10.

  Even with all four adding, C_Lα changes by at most 4.1 % / 7.0 %, which moves x_np by at
  most 0.6 / 1.0 %MAC (round-3 re-check T1 added the cos α term). That is less than the 2.1 / 2.6 %MAC gap, so the approximation cannot
  explain it.

Plausible causes. None can be tested with the public data, because Teper states no method and
no tail or fuselage geometry is published:
1. **Power and configuration.** Suit flew the modified variable-stability Navion N91566 with a
   285 hp engine. Suit's Table II gives an estimated thrust coefficient T_c′ of 0.02255 (FTC I)
   and 0.05716 (FTC II), so both conditions were flown with positive thrust. Propeller normal
   force and slipstream at the tail are destabilising in powered flight, and they move the
   flight neutral point forward. Teper's data are for a 2750 lb aircraft with the engine not
   stated (source conflict 2), and his table does not say whether power effects are included.
2. **Downwash.** Flaps at 20° (FTC II) increase the downwash gradient at the tail. This is
   consistent in sign with FTC II's neutral point being 0.5 %MAC forward of FTC I. An
   estimate that underpredicts dε/dα places the neutral point aft.
3. **Fuselage contribution.** The fuselage and nacelle add a destabilising C_mα (Munk-type
   moment). An estimate that underpredicts it by about 0.09–0.13 in C_mα (= C_Lα × 2.1–2.6 %
   MAC) would explain the whole difference.
4. **Tail efficiency.** An assumed q_t/q (η_t) higher than the real one inflates the tail's
   stabilising contribution in an estimate.

Causes 2–4 are the usual weak points of handbook C_mα estimates, but this data cannot separate
them. What would settle it: a tail/fuselage geometry for an AeroForge VLM or AeroBuildup
prediction, or Shivers TN D-5857 full-scale tunnel C_m(α) curves, which are not yet
digitised.

**Not compared.** These are gaps in the public Navion data, recorded in
docs/research/reference-aircraft.md:
- drag polar, performance, field lengths, engine power curve and propeller map: none are
  published in the sources read;
- a neutral point from geometry, because the tail arm and fuselage geometry are missing.

## Limitations of this validation
- Most checks are verifications against closed forms and independent implementations. They
  show the equations are implemented correctly, not that the methods are accurate for real
  aircraft. The only accuracy comparison against measured data, the Navion roll inertia, shows
  large errors.
- The neutral-point exercise compares two published sources, not an AeroForge prediction. Since
  the D5 correction, the two sources disagree by 2.1–2.6 %MAC (see §8).
- Every output therefore carries `validity = unvalidated` (or `outside_domain` when a domain
  check fires), with model-form uncertainty "unquantified".

## 9. Verification defects and their fixes

| ID | Fix | Regression evidence |
|---|---|---|
| D1 | `S_vt^0.873` with sources; the oracle test documents the 0.876 upstream factor | `test_raymer_vtail_matches_eq_15_48`, `test_raymer_ga_matches_aerosandbox` |
| D2 | `rtol` forwarded; three-level tolerance study with convergence check; implementer's bound test replaced | `test_solve_cruise_distance_forwards_rtol`, `test_d2_*`, `test_accuracy_fields_and_mass_monte_carlo` |
| D3 | Mission (all segments, payload–range corners) and envelope flag C_L, C_L > C_Lmax, Mach and Re outside the polar domain; polar, stability and sizing nodes audited (docs/modules/analyses.md, "Validity-domain checks") | `test_mission_flags_cl_outside_polar_range`, `test_d3_*`, `test_polar_non_parabolic_data_is_flagged` |
| D4 | V_max at `v_upper` reported as a lower bound with a `T_avail/D ≤ 1` flag, no root error | `test_envelope_vmax_at_search_bound_is_flagged`, `test_d4_*` |
| D5 | Suit C_mα referenced to 25 % MAC; §8 recomputed and conclusions corrected | `test_suit_neutral_point_uses_consistent_cg_reference`, `test_d5_*` |
| D6 | Constant hover profile power in climb | `test_axial_climb_power_consistent_with_constant_profile_power`, `test_d6_*` |
| D7 | Inertias and per-case static margins are Estimates; inertia basis quotes the Navion Ixx evidence | `test_inertia_and_static_margin_carry_estimates`, `test_d7_*` |
| D8 | Design-point errors from minimiser bracket / limit tolerances and a perturbation study; search-edge flag | `test_sizing_design_loading_error_is_not_a_hard_zero`, `test_d8_*` |
| D9 | Domain checks with 16ε relative slack | `test_envelope_no_spurious_flag_at_stall`, `test_d9_*` |
| D10 | `FPM` from `aeroforge.model.units`, `G0` from the core constant | `test_no_literal_conversion_factors_in_analyses` |
| D11 | Node reads table lists `/uncertainty` for `mass.buildup` | — (docstring) |

Node versions bumped for changed behaviour: `mass.buildup`, `sizing.constraints`,
`performance.drag_polar`, `performance.envelope`, `performance.mission` and `stability.static`
are now version 3.
