# Independent verification: `aeroforge.analyses` (T08)

Verifier: an agent independent of the implementer, branch `verify/analyses` (from `feat/analyses`
at a1ba1d4), 2026-12-10. The implementation was not modified. Tests:
`tests/verify_analyses/` (39 pass, 13 `xfail(strict=True)` marking confirmed defects).

## Tolerances (fixed in writing before each check was first run)
- Analytic identities and algebra: 1e-12 relative.
- Our own quadrature (`quad`, epsrel 1e-12) against closed forms: 1e-10 relative.
- Optimal C_L from the bounded minimiser: 1e-6 relative. The optimum is flat, so the
  argument is only determined to about sqrt(eps).
- Root inversions (Brent, xtol 1e-12·T): 1e-9 relative.
- Graph bookkeeping (executed-node sets, output equality): exact.
- Source-table and report comparisons: half a unit of the last printed digit, or propagated
  printed precision where stated in the test.

## Checked items
| Item | Evidence (test) | Result |
|---|---|---|
| Unit constants vs exact NIST definitions | `test_units_module_matches_exact_definitions` | pass |
| Raymer GA eqs. 15.46, 15.47, 15.49–15.59 (all coefficients and exponents) | `test_raymer_*` (hand formulas) | pass |
| Raymer eq. 15.48, vertical tail | `test_raymer_vtail_matches_eq_15_48` | fail: D1 → **fixed** (see Resolution) |
| Gagg–Ferrar `(σ−0.117)/0.883`; agrees with `σ−(1−σ)/7.55` to < 6e-5 | `test_gagg_ferrar_matches_published_forms` | pass |
| Actuator disk: T = 2ρA(V+v_i)v_i, η_i = TV/P_i, inverse | `test_actuator_disk_momentum_and_energy_identities` | pass |
| Rotor hover, climb momentum, Glauert edgewise, multirotor | `test_rotor_hover_climb_forward_identities` | pass |
| Climb power with FM | `test_axial_climb_power_consistent_with_constant_profile_power` | fail: D6 → **fixed** (see Resolution) |
| Breguet prop/jet range, jet endurance (own quadrature) | `test_breguet_prop_and_jet_by_independent_quadrature` | pass |
| Constant-altitude, constant-C_L prop endurance and jet range | `test_constant_altitude_cl_forms_by_independent_quadrature` | pass |
| Hepperle eq. (8), checked against the PDF (p. 9-14; eqs. 2 and 6 as cited) | `test_hepperle_eq8` | pass |
| Optima: K C_L² = C_D0 / 3 C_D0 / C_D0/3 | `test_optimum_relations` | pass |
| Constraint T/W, P/W with β, α, n, climb gradient, stall | `test_constraint_equations_by_hand` | pass |
| Ground roll with thrust linear in V (closed form) | `test_ground_roll_linear_thrust_closed_form` | pass |
| Torenbeek air segments (against the documented formulas; book not available) | `test_torenbeek_air_segments_by_hand` | pass |
| Neutral point from the two-surface model, invariant to reference | `test_neutral_point_two_surface_model` | pass |
| CG, inertia, products; structural→FRD sign rule | `test_cg_and_inertia_by_hand_with_frd_transform` | pass |
| Cache invalidation: undeclared fields re-run nothing; declared fields re-run exactly their consumers | `test_cache_invalidation_matches_declared_reads` (10 cases), `test_unread_fields_do_not_change_any_output` | pass |
| Determinism; the seed affects only mass MC and its consumer | `test_determinism_and_seed_scope` | pass |
| Nodes do not mutate the model | `test_nodes_do_not_mutate_inputs` | pass |
| Every estimate carries validity and basis; no invented percentages | `test_every_estimate_has_the_uncertainty_fields` | pass |
| Inertia and static margin carry estimates | `test_inertia_and_static_margin_carry_estimates` | fail: D7 → **fixed** (see Resolution) |
| Sizing numerical error | `test_sizing_design_loading_error_is_not_a_hard_zero` | fail: D8 → **fixed** (see Resolution) |
| Mission numerical-error estimate (rtol re-run) | `test_solve_cruise_distance_forwards_rtol` | fail: D2 → **fixed** (see Resolution) |
| Mission out-of-domain flagging | `test_mission_flags_cl_outside_polar_range` | fail: D3 → **fixed** (see Resolution) |
| Envelope V_max at the search bound | `test_envelope_vmax_at_search_bound_is_flagged` | fail: D4 → **fixed** (see Resolution) |
| Envelope stall-speed flag | `test_envelope_no_spurious_flag_at_stall` | fail: D9 → **fixed** (see Resolution) |
| Navion Ixx +44.4 % / +65.7 %, recomputed and reported verbatim, radii not retuned | `test_ixx_errors_recomputed_and_honestly_reported` | pass |
| Teper derivatives normalised with S = 184 ft², not 180 | `test_teper_nondimensional_derivatives_use_184_sqft` | pass |
| The four conflicting flap-20° Suit lateral values are not used anywhere | `test_conflicting_flap20_lateral_values_not_used_as_targets` | pass |
| Suit neutral point | `test_suit_neutral_point_uses_consistent_cg_reference` | fail: D5 → **fixed** (see Resolution) |
| No literal conversion factors | `test_no_literal_conversion_factors_in_analyses` | fail: D10 → **fixed** (see Resolution) |
| `validation/scripts/analyses_measure.py` and `analyses_navion_reference.py` reproduce every number in `analyses.md` | re-run by the verifier | pass |

## Defects
| ID | Severity | Location | Expected (source) vs actual |
|---|---|---|---|
| D1 | minor | `fixed_wing/mass_ga.py:153` | Raymer eq. 15.48 has S_vt^0.873, per two public reproductions: computationaldesignlab.github.io aircraft-design "weight", and a CEST-2018 paper. The code uses 0.876, copied from AeroSandbox, so the oracle test cannot catch it. The error is (S_vt/ft²)^0.003, i.e. +0.86 % at 17 ft². |
| D2 | major | `fixed_wing/mission.py:457` (`solve_cruise_distance` → `run`) | `rtol` is not forwarded to `fly_mission`. In the default `max_range` mode, the mission node's "rtol 1e-10 vs 1e-12" error estimate therefore compares two identical runs. The range error is always exactly 1 m (xtol), and the fuel, time and energy errors are 0. The existing test `1 ≤ err ≤ 1 + 1e-6 R` passes only because of this. |
| D3 | major | `nodes/performance.py:310` (`MissionNode`) | No `flag_domain` call. With a cruise C_L outside the fitted polar range, the result still has validity `unvalidated` and no flag (results outside any validated domain must carry an explicit domain flag). |
| D4 | minor | `fixed_wing/performance.py:222`, `nodes/performance.py:144` | When T > D at `v_upper`, V_max is set to the search bound. It is then labelled "Brent root" with error 1e-10, carries no flag, and has validity `unvalidated`. |
| D5 | major (report) | `validation/scripts/analyses_navion_reference.py` (Suit cases), `validation/reports/analyses.md` §8 | Suit's Cmα of −0.63 / −0.70 refers to the unstated test CG, not 25 % MAC (source-data conflicts[4]). Using the Table VII values corrected to 25 % (−0.77 / −0.84) gives x_np 42.8 / 42.3 %MAC and SM 17.8 / 17.3 %MAC. The report states 39.5 / 39.4 and 14.5 / 14.4, so its "agree within one point" conclusion with Teper does not hold. The implied test CG is 28.2 % MAC. |
| D6 | minor | `rotorcraft/momentum.py:65` | The code divides T(V_c+v_i) by the hover FM. The docstring's own assumption (constant profile power) gives T(V_c+v_i) + P_h(1/FM−1). At V_c = v_h and FM = 0.7, the code gives +12.9 % (2.311 vs 2.047 T·v_h). |
| D7 | minor | `nodes/mass.py` (`CaseResult.ixx…iyz`), `nodes/stability.py` (`CaseMargin.static_margin`) | Plain floats with no error-bar / validity metadata. |
| D8 | minor | `nodes/sizing.py:287` | `numerical_error=0.0` is a constant, while the method text cites Brent and minimiser tolerances. |
| D9 | minor | `nodes/performance.py:126` | At V_stall, C_L = cl_max = the domain maximum. Rounding (for example 1.2000000000000002 > 1.2) raises a spurious "outside polar fit range" flag for some cl_max and altitude values. That flips validity to `outside_domain` and can mask real flags such as D4. |
| D10 | minor | `fixed_wing/performance.py:240` (`100 * 0.3048 / 60`), `propulsion/electric.py:68,100`, `rotorcraft/momentum.py:86` (`g = 9.80665`) | Literal factors instead of `aeroforge.units.FPM` and the core `G0`. The values are correct. |
| D11 | nit (no test) | `nodes/__init__.py` table | The table lists `mass.buildup` reads as `/mass, /propulsion/energy`, but the code also reads `/uncertainty`. The code is correct. |

## Not verified
- Raymer's book itself, and the fixed-gear factor (5.7−0.7)/5.7, which AeroSandbox attributes to Raymer §15.2. The book is not openly available.
- Torenbeek (1976) §5.4.5–5.4.6. Only the transcription against the documented formulas and AeroSandbox was checked.
- Gudmundsson (2014) eq. 7-16 itself. The form was confirmed by the PolyU AAE teaching page, and SUAVE/RCAIDE cite it.
- The aeromatic++ R̄ tables against JSBSim source. They were not re-fetched; the Navion check only uses R̄x = 0.27.
- Navion Iyy and Izz, because no fuselage length is published in the transcribed sources.
- The history of node version bumps. Behaviour changes before this commit cannot be reconstructed from the diff alone.

## Resolution (implementer, 2026-12-10, branch feat/analyses)

Every defect above was fixed. Each verifier test that was marked `xfail(strict=True)` now runs
without the marker and passes. Two verifier tests encoded the defective behaviour itself and
were changed by the implementer to assert the corrected behaviour, keeping the quantification:
- `test_raymer_vtail_discrepancy_is_exactly_the_exponent`: the (S_vt/ft²)^0.003 ratio is now
  asserted between a hand-written AeroSandbox 0.876 form and the implementation.
- `test_d2_consequence_identical_results_for_any_rtol`: now asserts that the rtol 1e-3 and
  1e-12 ranges differ, by ≤ 1e-3 relative.

| ID | Status | Fix |
|---|---|---|
| D1 | fixed | `S_vt^0.873`. Cites Raymer eq. 15.48 via the CODE Lab *Aircraft Design* "Weights" page (read by the implementer; 0.873 in its code) and the CEST-2018 paper (found by the verifier; the implementer's fetch was refused with HTTP 403, and only the search-result text, which shows 0.873, was seen). The oracle test now asserts the documented upstream factor. |
| D2 | fixed | `rtol` forwarded. The node runs a three-level tolerance study (rtol 1e-8/1e-10/1e-12, xtol 1/1e-2/1e-4 m) with a convergence check, and outputs `tolerance_study`. Measured: Δ 0.175 m then 1.1e-8 m; the estimate of 1e-4 m bounds the actual 2.7e-9 m against a tighter reference. The implementer's bound test was replaced. |
| D3 | fixed | Mission: every air segment (both ends) and every payload–range corner is checked for C_L in the fit range, C_L ≤ C_Lmax, and Mach and Re inside the polar's stated ranges (new optional `mach` / `reynolds` on `aero_sweep` and polar settings). The takeoff ground-roll C_L is also checked. Audit of the other nodes: polar non-parabolic fit, stability linear residual and the sizing search-range edge are now domain flags. |
| D4 | fixed | V_max at `v_upper` is reported as a lower bound (`v_max_is_lower_bound`, flag `T_avail/D ≤ 1`, no root error). The search is not extended past the input domain limit. |
| D5 | fixed | Suit C_mα −0.77 / −0.84 at 25 % MAC gives x_np 42.8 / 42.3 %MAC (σ 0.14 / 0.39) and SM 17.8 / 17.3. The "agree within one point" conclusion is withdrawn. The 2.1–2.6 %MAC gap to Teper's estimate is reported as a real source disagreement, with plausible causes (report §8). |
| D6 | fixed | `P = T(V_c+v_i) + T v_h(1/FM − 1)`, with the derivation in the docstring; FM > 1 is rejected. |
| D7 | fixed | Inertias carry a rounding bound, Monte Carlo spread and a basis quoting the Navion Ixx evidence. No 1σ is set from a single aircraft, which `test_every_estimate_has_the_uncertainty_fields` also requires. Per-case static margins propagate the neutral-point SE and the CG bound. |
| D8 | fixed | Minimiser bracket `2(√ε|W/S| + xatol/3)`, landing-cap Brent tolerance, a perturbation study for the loading, and 2e-12 curve-evaluation error. |
| D9 | fixed | `flag_range` with 16ε relative slack (derivation in `nodes/_common.py`). |
| D10 | fixed | `FPM`, `G0`. |
| D11 | fixed | `nodes/__init__.py` table. |

Remaining open items:
- Raymer's book itself is still unread; 0.873 rests on public reproductions.
- Mach and Reynolds number are checked only where the polar's settings state a range. No
  default range is invented.

## Re-check of fixes (independent verifier, branch `verify/analyses-fixes`, 2026-12-10)

Verifier: an agent independent of the implementer, working from `feat/analyses` at b034153
(PR #29). The implementation was not modified. Tests: `tests/verify_analyses/test_recheck_*.py`.
Confirmed defects are `xfail(strict=True, reason="defect Rn: …")`.

### Expectations and tolerances (written and committed before any new check was run)

**D2 — mission tolerance study.** The reference is an independent re-implementation of the
mission equations in 40-digit `decimal` arithmetic. The ODEs are integrated by classical RK4
on graded meshes with two Richardson levels. Thrust comes from the actuator-disk cubic solved
in closed form plus Newton polishing, not Brent. The end-of-cruise mass is found by a secant
iteration, and cruise and loiter are integrated in mass or time. Missions:
- M1: the node test mission, piston, `max_range`.
- M2: a climb to 6.9 km at 46 m/s, ending with RC ≈ 0.1 m/s. This is a near-ceiling,
  near-singular 1/RC integrand.
- M3: a constant-C_L cruise starting at C_L ≈ 1.40 with C_Lmax = 1.5 (near stall).
- M4: an electric climb to 12 km, which crosses the tropopause kink.
- M5: M1 in `fixed` mode.

For range, fuel_used, time and energy_used, the expectation is
`|x_node − x_ref| ≤ numerical_error + e_ref + 1e-14·|x|`. Here `e_ref` is the reference's own
Richardson error, which must be below 1e-3 of the allowance. The `1e-14·|x|` term is the
float64 evaluation floor, about 45 ε. The successive study differences must shrink, with no
"not converging" warning. Every quantity must carry a non-None error.

Prediction: range passes, because the 1e-4 m bracket dominates. Fuel, time and energy carry
no floor term, so they may fail where the middle and fine levels agree more closely than the
middle level agrees with the truth.

**D3 — domain flags.** Each probe sets a bound at the verifier's own value × (1 ± 1e-9). That
is about 4.5e6 ε, far outside the 16 ε slack and far inside any physical tolerance. Expected:
no flag at +1e-9 inside, and exactly the named flag at 1e-9 outside. The verifier's values for
C_L, Mach and Re come from its own ISA and Sutherland code, so Re must agree with the node to
better than 1e-9.

Probes:
- Mission: C_L fit max and min, C_L/C_Lmax, Mach low and high, Re low and high.
- Envelope: Mach and Re at the row extremes.
- Polar: the relative RMS limit.
- Stability: the linear-residual limit.
- Sizing: the search edge, with the optimum 1e-4 relative inside and outside the grid.
- Mass: case mass against MTOM.

Coverage expectations:
- A domain that excludes everything flags both ends of every air segment, the takeoff
  ground-roll C_L, and the payload–range corners B, C and D.
- An unstated range produces a warning on the polar, envelope and mission nodes, and leaves
  `mach_range` / `reynolds_range` as None.

Expected to fail:
- AeroForge's accuracy policy requires every reported result computed outside the polar's domain to be flagged.
  The envelope checks only V_stall and V_max, and it accepts C_L up to C_Lmax beyond the fit
  range. V_y, V_min-power and the ceilings are therefore expected to escape flagging.
- Flags are expected not to propagate from an outside-domain polar to its consumers.
- The mass node's estimates are expected not to become `outside_domain` when its MTOM flag
  fires.

**D5 — Navion.** Recomputed from the JSON with 1e-12 algebra. Predicted:
- x_np = 42.78 / 42.28 %MAC; implied test CG 28.23 / 27.88 %MAC.
- σ(x_np) from the printed σ: 0.141 / 0.392 %MAC when the corrected C_mα is used in the C_Lα
  term, or 0.141 / 0.350 when the test-CG C_mα is used, which is the correct propagation
  because x_np = x_test − C_mα,test/C_Lα.
- Gap / σ ≈ 14.9 / 6.6.
- C_mα needed to match: −0.861 / −0.966 (15.2σ / 11.5σ). C_Lα 10.6 % / 13.1 % lower.
- C_mα error explaining the gap: 0.091 / 0.126 with Suit's C_Lα, or 0.093 / 0.113 with Teper's.

Expected wording issues:
- The C_Lα ≈ −C_Zα paragraph omits the first-order `C_X cos α` term of dC_L/dα.
- "power on" for FTC I has no source in the JSON.

**D1.** `vertical_tail(2S)/vertical_tail(S) = 2^0.873` exactly (1e-12), with no hand formula
involved. The CODE Lab page was re-read by the verifier on 2026-12-10: it prints
`Svt**0.873` and the sentence "The horizontal and vertical tail weights are computed using
Raymer equation 15.47 and 15.48". SOURCES.md must not claim that the CEST paper was read.

**D6.** From momentum theory, `P(V_c) = T(V_c+v_i) + T v_h(1/FM − 1)`, checked against the
verifier's own bisection solution of `T = 2ρA(V_c+v_i)v_i` to 1e-12. Behaviour at the FM
limits:
- FM = 1 is accepted and returns the ideal power.
- FM = 1 + 1e-12 raises an error.
- FM ≤ 0 raises an error.

**D4.** Probe V_max with `v_upper = V_root·(1 ∓ 1e-9)`. Inside, the result must be a lower
bound with a flag and no error value. Outside, it must be a root with no flag. In every row,
the lower-bound marker and the `T_avail/D` flag must agree.

**D7.** The inertia rounding bound must contain the exact rational error for an adversarial
case: items at |r| ≈ 1e4 m with millimetre offsets and masses spread over 1e-3–1e3 kg.

**D8.** The W/S and loading errors must contain the exact design point in three cases:
- a kink design point, cruise meeting takeoff, with the reference from root-finding on the
  curve difference;
- a sustained-turn interior minimum, which has a closed form;
- a climb-gradient interior minimum, which has a closed form.

**D9.** Over 20 000 random (C_Lmax, altitude, mass) combinations, the C_L excursion at V_stall
must stay below 16 ε (predicted ≤ 6 ε). Excursions of 1e-12 must still be flagged.

**D10/D11.**
- No literal unit factors (0.3048, 4.44822, 745.69…, 9.80665, 9.81, 1.225, 6894.75) in the
  analyses.
- The node table must match every node's `reads`.

**Rewritten tests.** These are judged by whether each would still fail on the defective code.

**Versioning.** The verifier runs the fa82f27 and b034153 node code on identical inputs. Every
node whose JSON output differs must have a higher version. `propulsion.table` must produce
identical output and stay at version 1.

**Regressions.** The full `scripts/check.sh` must pass.

### Results

Test files are in `tests/verify_analyses/`:
- `test_recheck_d2_mission.py` (slow, about 3 min; uses the `_recheck_mission_ref.py` reference)
- `test_recheck_d3_domain.py`
- `test_recheck_d5_navion.py`
- `test_recheck_fixes.py`

Totals: 86 pass and 15 are `xfail(strict=True)`. The original verifier tests and the
implementer's tests still pass.

| Item | Evidence (test) | Result |
|---|---|---|
| D2 range: estimate bounds the true error in M1–M5 (near-ceiling, near-stall and tropopause cases included) | `test_numerical_error_bounds_true_error[*-range]` | pass |
| D2 fuel, time and energy in fixed mode (M5) and for the electric mission (M4) | same, `[M4-*]`, `[M5-*]` | pass |
| D2 fuel, time and energy in `max_range` mode (M1, M2, M3) | same | **fail: R1** |
| D2 convergence check: no spurious warning | `test_tolerance_study_converges_without_warning` | **fail on M1: R2**; M2–M5 pass |
| D3 mission: C_L fit max and min, C_L/C_Lmax, Mach low and high, Re low and high, each at ± 1e-9 | `test_mission_*_boundary` (20 probes) | pass |
| D3 mission coverage: both ends of every air segment, the payload–range corners B, C and D, and the ground-roll C_L | `test_mission_flag_coverage_every_air_segment_both_ends_and_corners` | pass |
| D3 Sutherland Re against the verifier's own ISA and Sutherland code | implicit in the Re probes: the node and the verifier agree to < 1e-9 | pass |
| D3 unstated range: warned on the polar, envelope and mission; None in the output; no invented range | `test_unstated_ranges_are_warned_on_every_consumer_and_not_invented` | pass |
| D3 envelope: Mach and Re at the row extremes at ± 1e-9 (exactly one flag outside, none inside) | `test_envelope_mach_and_reynolds_boundary` (8 probes) | pass |
| D3 envelope: speeds and ceilings computed beyond the polar fit range | `test_envelope_flags_reported_speeds_outside_polar_fit_range`, `…service_ceiling…` | **fail: R3** |
| D3 polar relative-RMS limit (exact rational fit) at ± 1e-9 | `test_polar_relative_rms_boundary` | pass |
| D3 stability linear-residual limit (exact rational fit) at ± 1e-9, including the per-case SM validity | `test_stability_linear_residual_boundary` | pass |
| D3 sizing search edge with the optimum 1e-4 inside or outside the grid, at both edges | `test_sizing_search_edge_boundary` | pass |
| D3 mass: case mass against MTOM at ± 1e-9 | `test_mass_case_vs_mtom_boundary` | pass |
| D3 mass: flag sets `outside_domain` on the estimates | `test_mass_flag_sets_outside_domain_on_estimates` | **fail: R4** |
| D3 an outside-domain polar propagates to its consumers | `test_outside_domain_polar_propagates_to_consumers` | **fail: R5** |
| D5 x_np 42.8 / 42.3, test CG 28.2 / 27.9, Teper 44.9 %MAC; x_np reference-invariant | `test_neutral_points_and_implied_test_cg` | pass |
| D5 σ 0.14 / 0.39; gap 2.1 / 2.6; ≈ 15σ / 7σ; C_mα −0.86 / −0.97 (15σ / 11σ); C_Lα 11 % / 13 % lower; ΔC_mα 0.09–0.13 | `test_sigma_and_n_sigma_statements` | pass |
| D5 σ propagation | `test_sigma_propagation_uses_the_correct_c_m_alpha_is_conservative` | pass (conservative; see O2) |
| D5 report wording | `test_report_wording_on_approximation_and_power_state` | **fail: R6 (nit)** |
| D1 `m(2S)/m(S) = 2^0.873` (no hand formula); SOURCES.md and oracle documentation | `test_d1_*` | pass |
| D6 against the verifier's bisection momentum solution (12 cases); FM ∈ {1+1e-12, 1.5, 0, −0.2} rejected | `test_d6_*` | pass |
| D4 `v_upper = V_root·(1 ∓ 1e-9)`: lower bound, flag and no error ⇔ inside | `test_d4_vmax_search_bound_boundary` | pass |
| D7 inertia rounding bound against the exact rational sum (adversarial: \|r\| ≈ 1e4 m, mm offsets, masses 1e-3–1e3 kg) | `test_d7_inertia_rounding_bound_adversarial` | pass: error 2.9e-15, bound 8.1e-12 kg·m² |
| D8 kink design point (cruise × takeoff), reference from Brent on the curve difference | `test_d8_kink_design_point_errors_contain_the_crossing` | pass: W/S error 3.9e-6 against estimate 2.5e-5 Pa; T/W 5.1e-10 against 3.3e-9 |
| D8 sustained-turn interior minimum (closed form) | `test_d8_sustained_turn_interior_minimum_contains_closed_form` | pass: W/S 1.9e-8 against 3.1e-5 Pa |
| D9 C_L at V_stall over 20 000 random cases | `test_d9_cl_at_v_stall_rounding_excursion_below_16_eps` | pass: worst 2.56 ε, against a 16 ε slack |
| D10 no literal unit factors or constants (extended list) | `test_d10_no_literal_unit_factors_or_constants` | pass |
| D11 the node table and the module doc list every `mass.buildup` read | `test_d11_node_table_lists_every_read_path` | pass |
| Rewritten tests still fail on the defective code (mutation: exponent 0.876; rtol not forwarded) | `test_rewritten_*` | pass |
| Versions: old (fa82f27) and new node code run on identical inputs; bumped ⇔ output changed | `test_node_versions_bumped_exactly_where_outputs_changed` | pass: the 6 bumped nodes changed output; `propulsion.table` identical, still v1 |
| Reported numbers: graph mission Δ 0.122 m then 1.3e-8 m; `analyses_measure.py` table | re-run by the verifier | pass (reproduced) |
| `scripts/check.sh`, full gate | re-run by the verifier | see "Regression gate" below |

### D2 measurements

The node's middle level is compared with the 40-digit reference. "estimate" is the node's
`numerical_error`.

| mission | range \|err\| / estimate (m) | fuel_used (kg) | time (s) | energy_used (J) |
|---|---|---|---|---|
| M1 node mission | 9.4e-7 / 1.0e-4 | **9.3e-11 / 0.0** | **1.7e-8 / 6.3e-10** | **1.2e-3 / 1.9e-6** |
| M2 near-ceiling | 4.3e-7 / 1.0e-4 | **2.6e-11 / 3.4e-13** | **9.0e-9 / 2.3e-9** | **3.3e-4 / 5.2e-6** |
| M3 near-stall C_L | 6.6e-7 / 1.0e-4 | **7.5e-11 / 3.4e-13** | **2.5e-8 / 8.0e-11** | **9.9e-4 / 7.6e-6** |
| M4 electric, tropopause | 0.478 / 0.4785 | 0 / 0 | 3.4e-3 / 3.4e-3 | 2.4e-7 / 2.4e-7 (+ floor) |
| M5 fixed mode | 1.08e-7 / 1.06e-7 (+ floor) | 1.20e-11 / 1.21e-11 | 2.7e-9 / 2.6e-9 (+ floor) | 1.6e-4 / 1.6e-4 (+ floor) |

Mechanism of R1, confirmed directly:
- Brent's cruise-distance root lands 0.95 µm beyond the zero of the surplus function at
  every study level, which is within xtol.
- The three levels therefore share the same root error, and |mid − fine| cannot see it.
- For range, the node adds the fine bracket (1e-4 m). For fuel, time and energy it adds
  nothing, although the fuel, time and energy errors are this root error times the cruise
  sensitivities.
- Tightening the inner actuator-disk thrust root to xtol 1e-300 changes nothing, so that root
  is not the cause.

The magnitudes are about 1e-12 relative and physically negligible. The defect is that the
estimate is presented as a bound and is not one, and on the node's own test mission it is a
hard 0.0, the same kind of fault as D8.

### Defects (re-check)

| ID | Severity | Location | Expected vs actual | Test |
|---|---|---|---|---|
| R1 | minor | `nodes/performance.py:441` (`nerr`), `:505`, `:513`, `:521` | In `max_range` mode, the fuel, time and energy errors must include the fine root bracket propagated through the cruise sensitivities (∂x/∂R · xtol_fine). Actual: \|mid − fine\| only. True errors exceed the estimates by 4× to 650×, and `fuel_used` reports 0.0 on M1. The docs state the formula, so this is not hidden, but the accuracy policy requires a numerical error that bounds. | `test_recheck_d2_mission.py::test_numerical_error_bounds_true_error[M1/M2/M3-fuel_used/time/energy_used]` |
| R2 | nit | `nodes/performance.py:441` | The convergence check has no rounding floor. M1 energy differences of 4.8e-7 J, then 1.9e-6 J (≈ 1e-15 relative), raise "tolerance study not converging" on the node's own test mission. | `test_tolerance_study_converges_without_warning[M1-node-mission]` |
| R3 | **major** | `nodes/performance.py:141–155` (`EnvelopeNode.run`) | Accuracy policy: every result computed outside the polar's domain must be flagged. The envelope checks only V_stall and V_max, with the C_L upper limit widened to max(fit max, C_Lmax). With fit max 1.03 and C_Lmax 1.5, V_x (C_L 1.48), V_min-power (1.28) and V_y, the maximum RC, and the service ceiling (computed at C_L > 1.03 above the listed altitudes) all use the polar extrapolated beyond its fit range. They carry no flag and stay `unvalidated`. The mission node flags the same conditions. | `test_recheck_d3_domain.py::test_envelope_flags_reported_speeds_outside_polar_fit_range`, `…service_ceiling_computed_outside_polar_fit_range` |
| R4 | minor | `nodes/mass.py:195` (`est`) and `:228` (inertia estimates) | docs/modules/analyses.md says domain flags "set validity = outside_domain on the node's estimates". Actual: after the MTOM flag fires, mass, CG and inertia estimates stay `unvalidated`. | `test_mass_flag_sets_outside_domain_on_estimates` |
| R5 | minor | `nodes/performance.py:175`, `:492`; no propagation in the graph engine | A polar flagged `outside_domain` (non-parabolic fit) feeds mission and envelope estimates that stay `unvalidated` with no flag. The polar's own flag is visible only on the polar record. Either propagate the flag or document that consumers do not inherit upstream validity. | `test_outside_domain_polar_propagates_to_consumers` |
| R6 | nit (report) | `validation/reports/analyses.md:199`, `:178`, `:207` | The neglected terms of C_Lα ≈ −C_Zα omit the first-order `C_X cos α` term. In size it is about −C_D, roughly 0.1–0.3 %MAC, so the conclusion stands but the stated reason is incomplete. "FTC I (flight, power on)" has no supporting value in the transcribed JSON, yet cause 1 relies on it. | `test_report_wording_on_approximation_and_power_state` |

### Observations (no defect)

- **O1 (D2).** On M4, the middle level (rtol 1e-10) is the least accurate of the three. Its
  range error is 0.48 m against 0.005 m for the coarse level, because DOP853 has a step-size
  problem across the tropopause. The check that "successive differences shrink" passed
  narrowly (0.483 → 0.478 m). The estimate bounds the error only because the fine level is
  accurate. Reporting the fine level, or checking \|coarse − fine\| as well, would be more
  robust.
- **O2 (D5).** σ(x_np) puts the corrected C_mα into the C_Lα term. Because
  x_np = x_test − C_mα,test/C_Lα, the right value is the test-CG C_mα, which gives
  0.141 / 0.350 %MAC instead of 0.141 / 0.392. The report's value is conservative, and the
  FTC II gap is 7.4σ rather than 6.6σ.
- **O3 (D5).** "15σ / 7σ" is measured against Suit's printed standard deviations. If those
  are maximum-likelihood Cramér–Rao bounds, they are usually optimistic. The verifier did not
  read Suit to find out. The report correctly limits its claim to "Suit's stated scatter".
  All the D5 numbers and the corrected conclusion check out.
- **O4 (rewritten D1 test).** Once its first assertion holds, the rest of
  `test_raymer_vtail_discrepancy_is_exactly_the_exponent` is algebraically implied. The test
  is not weakened: the mutation test shows it fails on the 0.876 exponent. It does, however,
  duplicate `test_raymer_vtail_matches_eq_15_48`, and the real upstream check is the
  AeroSandbox oracle test. The rewritten D2 test is loose (≤ 1e-3·R) but still fails when
  rtol is not forwarded.
- **O5 (D1).** On 2026-12-10 the verifier itself read the CODE Lab page. It prints
  `Svt**0.873` and the sentence "The horizontal and vertical tail weights are computed using
  Raymer equation 15.47 and 15.48". It does not label the equations "general aviation", but
  its numbering (15.46 wing, 15.49 fuselage) is the GA set. SOURCES.md honestly records the
  CEST paper as seen only in a search excerpt. 0.873 therefore rests on one public
  reproduction that was actually read. The book is still unread.
- **O6 (D8).** The W/S estimate has a margin of 2× (cruise-only), 6× (kink) and 1600× (turn).
  The bracket bound holds as SciPy's termination test predicts.
- **O7 (D3).** The Sutherland constants (β, S) come from AeroSandbox; neither party opened
  US1976. μ(288.15 K) = 1.7894e-5 kg/(m·s). When no Mach or Re range is stated, the warning
  appears only in the node warnings, not in the estimates' notes.
- **O8.** Payload–range corner ranges are plain floats with no numerical-error estimate.
  D1–D11 did not claim one.

### Recommended status per component

| Component | Recommended status | Reason |
|---|---|---|
| `performance.mission` | implemented (numerically verified once R1 is fixed) | The range error is verified against an independent reference; the fuel, time and energy errors are understated (R1). |
| `performance.envelope` | implemented | R3 (major): reported speeds and ceilings extrapolate the polar without a flag. |
| `performance.drag_polar` | numerically verified | Fit-residual and range flags are exact at ± 1e-9. |
| `sizing.constraints` | numerically verified | The D8 errors contain the true design point (analytic, kink, interior). |
| `stability.static` | numerically verified | The flag is exact. Navion §8 is a cross-source consistency check, not validation. |
| `mass.buildup` | numerically verified (arithmetic) | The rounding bounds hold. R4 is a labelling issue. |
| `rotorcraft.momentum` (climb power) | numerically verified | D6 derivation re-checked. |
| Raymer GA weights | numerically verified against the transcription | The source for 0.873 is one public reproduction; the book is unread. |
| `propulsion.table` | unchanged | Its output is bit-identical to fa82f27. |

No component is benchmark validated.

### Merge recommendation

**Request changes before merging PR #29.**
- Fix R3 first. It is the same class of fault as the original major defect D3: unflagged
  out-of-domain results, here in the envelope's headline outputs.
- R1 and R4 are small and should be fixed together with R3.
- R2, R5 and R6 can follow. If R5 is not implemented, document it instead.

D1, D2 (range), D3 (mission and the other nodes), D4, D5, D6, D7, D8, D9, D10 and D11 are
confirmed fixed, and the node version bumps are exactly right.

### Regression gate

`scripts/check.sh` (the full gate) was run by the verifier on this branch and exited 0.

| Run | Result |
|---|---|
| Baseline (b034153, before any new test) | 572 passed |
| With the re-check tests | 658 passed, 15 xfailed (= 572 + 86 new passes + 15 strict xfails) |

The other stages also passed:
- cargo fmt, clippy and test
- ruff
- cargo deny
- licence audit
- notices check
- pip-audit

The original verifier tests (`test_verify_*.py`) all pass, including the 13 that were strict
xfail before the fixes. The implementation was not modified by the verifier.

## Implementer resolution of the re-check (branch `feat/analyses`, 2026-12-10)

Implementer: the original analyses implementer, working on `feat/analyses` after merging
`verify/analyses-fixes` (23f65cf). The verifier's tests were not weakened. A strict xfail
marker was removed only where its unchanged test now passes; R6's marker stays (see below).
New regression tests are in `tests/test_analyses_recheck_fixes.py`.

**Node versions.** The outputs of four nodes change, so each is bumped:
- `mass.buildup` 3 → 4;
- `performance.envelope` 3 → 4;
- `performance.mission` 3 → 4;
- `stability.static` 3 → 4.

`propulsion.table`, `performance.drag_polar` and `sizing.constraints` are unchanged.

| ID | Resolution | Evidence |
|---|---|---|
| R3 (major) | **Fixed: flagged, not constrained.** The envelope now checks every reported speed of every row at its own flight condition: V_min, V_max, V_y, V_x, V_min-power and V_max-L/D. It also checks V_y at both ceiling altitudes. Each check covers C_L inside [fit min, fit max] and C_L ≤ C_Lmax, the same as the mission node, plus Mach and Re when the polar states them. The earlier widening of the upper C_L bound to max(fit max, C_Lmax) is removed. V_stall alone is not evaluated with the polar, so only its Mach and Re are checked. Coinciding speeds, such as V_min = V_stall, are checked once. A C_L flag there is attributed only to the quantities that use the polar. Each row gives `outside_domain`, listing its affected quantities (V_y also covers the maximum rate of climb, V_x the maximum climb gradient), and the output gives `ceilings_outside_domain`. As in the mission node, any flag marks the node's estimates `outside_domain`. The unconstrained optimum is kept and flagged. A constrained optimum would read as in-domain but would not be the aircraft's V_x. This is documented in docs/modules/analyses.md ("Envelope: flagged, not constrained"). On the graph test aircraft (fit max ≈ 1.05, C_Lmax 1.5), V_min, V_x and V_min-power are flagged at all four altitudes, and so are both ceilings (V_y ≈ 46 m/s at 6.3 / 7.0 km). V_y and V_max are not flagged. | Verifier: `test_envelope_flags_reported_speeds_outside_polar_fit_range` and `…service_ceiling_computed_outside_polar_fit_range` pass with the markers removed. The 8 envelope Mach/Re ± 1e-9 probes still give exactly one flag outside and none inside. `test_envelope_no_spurious_flag_at_stall` passes. Implementer: `test_r3_every_envelope_speed_is_checked_against_the_polar_fit_range[1.0/1.5]` checks that the listed quantities equal those whose C_L, recomputed in the test, is outside the fit range. `test_r3_ceilings_checked_at_v_y_of_the_ceiling_altitude` and `test_r3_v_stall_alone_checks_only_mach_and_reynolds` also pass. |
| R1 | **Fixed: the root error is bounded.** In `max_range` mode, each of range, fuel, time and energy adds `2·|∂x/∂R_cruise|·(xtol_fine + 4ε R_cruise)`. The bracket `xtol + 4ε|R|` is SciPy `brentq`'s termination guarantee (default rtol 4ε). `∂x/∂R_cruise` is a one-sided difference of the fine-level mission over max(1e-3 R, 1 m). The factor 2 is a margin on that slope (`cruise_root_terms`, nodes/performance.py). In `fixed` mode the term is 0. `fuel_used` on the node test mission now reads 1.77e-8 kg; it was 0.0. | Verifier: every `test_numerical_error_bounds_true_error[*]` passes (25/25), including the 9 that were strict xfails. Re-measured true error / estimate: M1 fuel 9.3e-11 / 2.0e-8 kg, time 1.7e-8 / 3.3e-6 s, energy 1.2e-3 / 0.26 J; M2 fuel 2.6e-11 / 1.6e-8, time 9.0e-9 / 4.3e-6, energy 3.3e-4 / 0.22; M3 fuel 7.5e-11 / 2.3e-8, time 2.5e-8 / 7.6e-6, energy 9.9e-4 / 0.30. Range on M1–M3: 4–9e-7 / 2.0e-4 m. M4 and M5 are unchanged in kind: M4 range 0.48 / 0.48 m, M5 time 2.7e-9 / 2.8e-9 s. Implementer: `test_r1_max_range_errors_contain_the_fine_root_bracket_effect` moves the fine root by ± its Brent bracket with an independent library re-run and checks that the change is ≤ the node's root term, and > 0. `test_r1_fixed_mode_has_no_root_term` also passes. |
| R2 | **Fixed.** Rounding floor: 64ε·max\|x\| (≈ 1.4e-14 relative), justified in `_ROUND_FLOOR_ULPS`. Convergence requires `|mid − fine| ≤ max(|coarse − mid|, floor)`. The floor is also added to every error estimate. M5's fixed-mode estimates now bound the true error without the verifier's own floor term: range 1.08e-7 / 1.12e-7 m, fuel 1.20e-11 / 1.26e-11 kg, time 2.68e-9 / 2.76e-9 s, energy 1.64e-4 / 1.68e-4 J. Before the fix, range, time and energy needed that floor. | Verifier: `test_tolerance_study_converges_without_warning[M1-node-mission]` passes with the marker removed, and so do the other cases. Implementer: `test_r2_rounding_level_differences_do_not_warn` uses the verifier's 4.8e-7 then 1.9e-6 J case. `test_r2_real_divergence_still_warns` and `test_r2_error_never_below_rounding_floor` also pass. |
| R4 | **Fixed (per case).** When a case's mass exceeds MTOM, all ten estimates of that case (mass, CG x/y/z, the six inertia components) are `outside_domain`. Other cases are unaffected. The check now uses `flag_range`, with the same 16ε slack as every other check, as the docs already stated. | Verifier: `test_mass_flag_sets_outside_domain_on_estimates` passes with the marker removed. `test_mass_case_vs_mtom_boundary[±1e-9]` still passes. Implementer: `test_r4_overweight_case_estimates_outside_domain_and_others_not`. |
| R5 | **Fixed (propagated).** `inherit_upstream_validity` raises `upstream:polar` on the envelope and mission when any polar estimate is `outside_domain`, so their estimates become `outside_domain`. The stability node does the same per mass case (`upstream:mass/<case>`), and only that case's static margin is affected. The graph engine does not propagate validity, as now documented. | Verifier: `test_outside_domain_polar_propagates_to_consumers` passes with the marker removed. Implementer: `test_r5_polar_status_propagates_to_mission_and_envelope[False/True]`, plus the stability part of the R4 test. |
| R6 | **Fixed by rewording and sourcing.** §8 now gives the exact `C_Lα = −C_Zα cos α + C_Z sin α + C_Xα sin α + C_X cos α`. It bounds the three neglected terms under stated assumptions (trim α ≤ 0.1 rad; \|C_X\| ≤ 0.1, labelled as assumed, not a Suit value), using Suit's trim C_L and C_Xα from the JSON: at most 3.5 % / 6.4 % of C_Lα, i.e. 0.5 / 0.9 %MAC, which is less than the 2.1 / 2.6 %MAC gap. "Power on" is removed. Cause 1 now rests on the transcribed Table II thrust coefficients T_c′ = 0.02255 / 0.05716 (`ftc.I.Tc_prime`, `ftc.II.Tc_prime`), so both conditions were flown with positive thrust. FTC I is labelled "flaps 0°" (`ftc.I.flap`). | Implementer: `test_r6_report_states_the_c_x_term_and_no_unsourced_power_state`. The verifier's `test_report_wording_on_approximation_and_power_state` **stays strict-xfail**. Its first assertion ("C_X cos α" in the section) now holds. Its second asserts that the string "power on" appears in source-data.json, and Suit was not re-read, so the implementer did not add a wording the transcription does not contain. Removing the claim and citing T_c′ is the "remove or source" option. The marker is left for the verifier to retire or re-target. |
| O2 (D5 σ) | **Corrected: the verifier is right.** x_np = x_test − C_mα,test/C_Lα with x_test fixed, so the C_Lα term carries the test-CG C_mα. σ(x_np) is 0.141 / 0.350 %MAC (was 0.141 / 0.392), and the FTC II gap is 7.4σ (was 6.6σ). The script (`analyses_navion_reference.py`), the §8 table, the scatter bullet (now "15σ / 7σ (14.9σ / 7.4σ)") and the method paragraph are updated. | Implementer: `test_o2_sigma_uses_test_cg_c_m_alpha` compares against a hand propagation, 1e-12. The verifier's `test_sigma_and_n_sigma_statements` recomputes its own values from the JSON, does not read the report's σ, and still passes. |

**Not changed.** O1 (M4 middle-level DOP853 accuracy across the tropopause) is outside R1–R6.
The estimate still bounds the M4 error (0.478 / 0.4785 m). Reporting the fine level, or also
checking |coarse − fine|, remains a possible hardening.

**Updated documentation:**
- docs/modules/analyses.md: the domain-check table, envelope "flagged, not constrained",
  upstream propagation, the mission error formula, and the node versions;
- validation/reports/analyses.md: §7 rows and the tolerance-study table (fuel and time added),
  and §8.

## Round-3 re-check (independent verifier, branch `verify/analyses-r3`, 2026-12-10)

Verifier: an agent independent of the implementer, working from `feat/analyses` at 782e0a3
(PR #29), scope R1–R6, the D5 σ, the node versions and the implementer's test edits. The
implementation was not modified. New tests: `tests/verify_analyses/test_recheck3_*.py`;
confirmed defects are `xfail(strict=True, reason="defect Tn: …")`.

### Expectations and tolerances (written and committed before any new check was run)

**R3 — envelope domain.** A stub polar node returns the graph test aircraft's fitted
(C_D0, K, C_L,minD) with a fit range, Mach range and Re range set per probe. The envelope's
speeds do not depend on those ranges (`ParabolicPolar.cd` ignores `cl_range`); the test
asserts that the speeds are bit-identical across probes. The verifier computes C_L, Mach and
Re at every reported speed of every row (V_min, V_max, V_y, V_x, V_min-power, V_max-L/D,
V_stall) and at V_y of both ceilings with its own 40-digit US1976 atmosphere and Sutherland
law. V_y at a ceiling is not an output, so its location comes from the library's
`best_climb_speed` (the speed the node uses); its C_L, Mach and Re are the verifier's.
- Probes: each of the six bounds (fit max, fit min, Mach hi, Mach lo, Re hi, Re lo) is put
  at each value × (1 ± 1e-9). Expected, in every probe and for every quantity at once: a
  row's `outside_domain` lists a quantity (with max RC under V_y and max gradient under V_x)
  exactly when the verifier's value is outside; `ceilings_outside_domain` likewise; V_stall
  is never listed for a C_L bound and is listed for Mach/Re. No tolerance beyond the ± 1e-9.
- C_Lmax cannot be probed at ± 1e-9 without moving the speeds. Expected instead: no reported
  speed lies below V_stall·(1 − 1e-12), so C_L ≤ C_Lmax can only fail by rounding; and
  `check_flight_condition` itself flags C_L/C_Lmax at 1e-9 outside and not at 1e-9 inside.
- Flagged, not replaced: the reported V_md, V_mp (own drag, own ISA, own golden-section in
  40 digits) and V_x (library thrust, own drag) equal the verifier's unconstrained optima to
  1e-6 relative (the optimum is flat: argument accuracy ≈ √ε·V); where C_L there exceeds the
  fit max the value is not clipped to it. The docs must state "flagged, not constrained".
- Every output field is either covered by a check or named as unchecked in the results.

**R1 — root term.** Expected:
- SciPy 1.18.1 `brentq` (the installed library): on 10 000 random monotone test functions
  with exactly known roots (rational, evaluated exactly then rounded) and xtol ∈ {1e-4, 1e-2,
  1}, `|x − root| ≤ xtol + 4ε|x|` with 0 violations. Instrumenting the node's own surplus
  calls at each study level of M1–M4: an evaluated point with the opposite sign of the
  surplus lies within `xtol + 4ε|R|` of the returned root. `maxiter` exhaustion raises (no
  silent unconverged root).
- The node's one-sided slope agrees with central differences at h = 1e-2 R, 1e-3 R, 1e-4 R
  (fine rtol) to 1e-3 relative, so the factor 2 is not consumed; x(R) is monotone across
  R ± 100 δR.
- True errors against the previous re-check's 40-digit reference (`_recheck_mission_ref.py`),
  as in that re-check: `|x_node − x_ref| ≤ numerical_error + e_ref + 1e-14·|x|` for M1–M5 and
  all four quantities (25 cases).
- M4 robustness: five variants (top of climb 10.5, 11.5 and 13 km; climb speed 60 and
  80 m/s). Prediction: the estimate bounds the error in every variant, but only because the
  fine level is accurate; the ratio estimate / true error will stay close to 1 wherever the
  middle level is the worst, and the convergence check ("|mid − fine| ≤ |coarse − mid|") does
  not detect a middle level that is less accurate than the coarse one. Per-level errors are
  recorded.

**R2 — floor.** Expected: on M1–M5 and the M4 variants, every rounding-level study difference
is ≤ 64ε|x|; a long fixed-mode ferry (≈ 4000 km cruise) raises no spurious warning; with
synthetic study values `_mission_error` warns when |mid − fine| exceeds max(|coarse − mid|,
64ε|x|) by one ulp-scale step, and the error is never below |mid − fine|.

**R4/R5.** Expected: an over-MTOM case marks exactly that case's ten mass estimates and its
static margin `outside_domain` (`upstream:mass/<case>`), and no other case; an outside-domain
polar marks every envelope and mission estimate `outside_domain` with `upstream:polar`; an
in-domain polar raises no upstream flag. The docs state that the graph engine does not
propagate validity.

**R6.** Expected: §8 names `C_X cos α`; "power on" is gone; the cited T_c′ values and flap
settings equal the JSON. Recomputing the bound from the JSON (α = 0.1 rad, |C_X| = 0.1,
C_Z ≈ −C_L): 3.5 % / 6.4 % of C_Lα, 0.5 / 0.9 %MAC (half a unit of the printed digit).
Predicted finding: the approximation also replaces `cos α` by 1 in `−C_Zα cos α`, a fourth
neglected term of up to `|C_Zα|(1 − cos 0.1)` ≈ 0.5 % of C_Lα, which the report does not
list (bounds become ≈ 4.0 % / 6.9 %, ≈ 0.6 / 1.0 %MAC; the conclusion would stand).
The earlier R6 test asserts that "power on" appears in source-data.json. Removing the
unsupported claim is a valid fix, so that assertion is expected to be judged wrong and the
test re-targeted.

**D5.** σ(x_np) = 0.141 / 0.350 %MAC with the test-CG C_mα in the C_Lα term; gap / σ =
14.9 / 7.4; the report prints 0.14 / 0.35 and "14.9σ / 7.4σ". Algebra at 1e-12.

**Versions.** Run the 23f65cf and 782e0a3 node code on identical inputs in four scenarios
(the previous re-check's fixed-mode spec; a `max_range` mission; an over-MTOM model; a
non-parabolic polar). Expected changed: `mass.buildup` and `stability.static` (over-MTOM
only), `performance.envelope` and `performance.mission` (all); unchanged:
`performance.drag_polar`, `sizing.constraints`, `propulsion.table`. Bumped ⇔ changed in at
least one scenario.

**Implementer test edits.** Mutation tests: the edited range-error assertion in
`tests/test_analyses_nodes.py` must fail if the root term or the floor is removed, or if the
slope factor is 1. `analyses_measure.py` must still reproduce the §7 numbers.

**Regressions.** The full `scripts/check.sh` must pass.

### Results

New test files in `tests/verify_analyses/` (`slow` marks the 40-digit reference runs):
- `test_recheck3_envelope.py`: R3;
- `test_recheck3_mission.py`: R1 and R2, plus the M4 variants (slow);
- `test_recheck3_propagation.py`: R4 and R5;
- `test_recheck3_navion.py`: R6 and D5;
- `test_recheck3_versions.py`: the version bumps (slow) and mutation tests of the
  implementer's edited test.

`test_recheck_d5_navion.py::test_report_wording_on_approximation_and_power_state` is
re-targeted (see R6 below). The implementation was not modified.

| Item | Evidence (test) | Result |
|---|---|---|
| R3: every row speed (V_min, V_max, V_y, V_x, V_min-power, V_max-L/D, V_stall) and V_y at both ceilings, against fit max, fit min, Mach hi/lo and Re hi/lo at the verifier's own value × (1 ± 1e-9): 28 conditions, 336 probes. The flagged set equals the predicted set exactly in every probe, every node estimate's validity follows the flags, and the speeds are bit-identical across probes. | `test_envelope_every_quantity_flagged_exactly_at_each_bound` | pass (0 mismatches) |
| R3: C_L ≤ C_Lmax. No reported speed lies below V_stall; the check itself flags at 1e-9 outside and not at 1e-9 inside. | `test_no_reported_speed_below_stall_and_cl_max_check_is_exact` | pass |
| R3: flagged, not replaced. V_md and V_mp match the verifier's closed forms to 1e-6, and V_x matches its golden section. Optima beyond the fit range are reported unclipped (C_L > 1.01 × fit max) and flagged. The docs say so. | `test_optima_are_unconstrained_and_flagged_not_replaced`, `test_docs_state_flagged_not_constrained` | pass |
| R3: output inventory. Every row and top-level field is either checked or metadata. | `test_every_envelope_output_field_is_accounted_for` | pass (see O9) |
| R1: SciPy 1.18.1 `brentq`, 10 000 random functions with an exact sign change: \|x − root\| ≤ xtol + 4ε\|x\| | `test_brentq_bracket_guarantee_on_functions_with_exact_sign` | pass (0 violations) |
| R1: maxiter exhaustion raises (no silent unconverged root) | `test_brentq_maxiter_exhaustion_raises` | pass |
| R1: every `brentq` call of the node (all levels, payload–range corners) on M1–M4 has an evaluated opposite-sign point within xtol + 4ε\|R\| of the root | `test_node_cruise_roots_are_bracketed_within_xtol` | pass |
| R1: the node's slope against central differences at h = 1e-2, 1e-3 and 1e-4 R, to 1e-3; monotone over R ± 100 δR (M1–M4) | `test_root_term_slope_matches_central_differences_and_is_monotone` | pass |
| R1: true error ≤ estimate, M1–M5 × four quantities, 40-digit reference | `test_recheck_d2_mission.py` (unchanged) | pass (25/25; table below) |
| R1: M4 tropopause variants (top 10.5, 11.5 and 13 km; climb at 60 and 65 m/s) | `test_m4_variants_estimate_bounds_true_error` | pass (5/5; see O10) |
| R2: the floor never lowers the error below \|mid − fine\|; it warns exactly above max(\|coarse − mid\|, 64ε\|x\|); a real divergence warns | `test_floor_never_hides_a_difference_and_warns_above_it` (8 cases) | pass |
| R2: no spurious warning on M1–M5 or on a 4000 km fixed-mode ferry; study differences recorded in ulps | `test_study_differences_in_ulps_recorded`, `test_long_ferry_raises_no_spurious_rounding_warning` | pass |
| R4: over-MTOM (974 kg case against an MTOM of 900 kg; 830 kg case under). Exactly that case's 10 mass estimates and its static margin are `outside_domain`, with flag `upstream:mass/<case>`. The other case and the neutral point are unaffected. | `test_over_mtom_case_marks_exactly_that_case_through_mass_and_stability` | pass |
| R5: an outside-domain polar marks all four mission estimates and both envelope estimates, with `upstream:polar`; an in-domain polar raises no upstream flag; the graph limitation is documented | `test_recheck3_propagation.py` | pass |
| R6: §8 names `C_X cos α`; "power on" is gone; T_c′ 0.02255 / 0.05716 and the flap labels equal the JSON | `test_section_8_states_the_terms_and_sources_the_power_state` | pass |
| R6: 3.5 % / 6.4 % and 0.5 / 0.9 %MAC reproduce from the three terms the report lists | `test_report_bound_reproduces_from_its_stated_terms` | pass |
| R6: the report's bound covers every neglected term | `test_report_bound_covers_every_neglected_term` | **fail: T1 (nit)** |
| R6: the conclusion holds with all four terms, and even at α = C_L/C_Lα (0.063 / 0.155 rad): ≤ 0.59 / 1.44 %MAC against the 2.1 / 2.6 gap | `test_conclusion_holds_with_every_neglected_term_and_a_larger_alpha` | pass |
| D5: σ(x_np) = 0.141 / 0.350 %MAC (test-CG C_mα); gap 14.9σ / 7.4σ; the report prints 0.14 / 0.35 and "(14.9σ / 7.4σ)" | `test_d5_sigma_uses_test_cg_c_m_alpha_and_the_report_says_so` | pass |
| Versions: 23f65cf and 782e0a3 node code in 4 scenarios. Changed: mass and stability (over-MTOM only), envelope and mission (all four). Unchanged: polar, sizing and `propulsion.table`. Bumped ⇔ changed. | `test_versions_bumped_exactly_where_outputs_changed` | pass |
| Implementer's edit of `tests/test_analyses_nodes.py`: the range-error assertion fails when the root term is removed, when the slope factor is 1, or when the floor is 0 | `test_edited_range_error_test_still_catches_mutations` (3) | pass (not weakened) |
| `validation/scripts/analyses_measure.py` reproduces the §7 tolerance-study tables digit for digit (0.1754 m, then 1.141e-08 m; estimates 2.000e-04 m, 1.820e-08 kg, 3.637e-06 s) | re-run by the verifier | pass (not weakened: same reference run, only the error columns were added) |

**R1 measurements** (true error \|x_node − x_ref\| / node estimate; reference = 40-digit
`_recheck_mission_ref`):

| mission | range (m) | fuel_used (kg) | time (s) | energy_used (J) |
|---|---|---|---|---|
| M1 node mission | 9.4e-7 / 2.0e-4 | 9.35e-11 / 1.97e-8 | 1.65e-8 / 3.33e-6 | 1.23e-3 / 0.259 |
| M2 near ceiling | 4.3e-7 / 2.0e-4 | 2.59e-11 / 1.64e-8 | 8.99e-9 / 4.26e-6 | 3.29e-4 / 0.216 |
| M3 near stall | 6.61e-7 / 2.0e-4 | 7.52e-11 / 2.29e-8 | 2.53e-8 / 7.64e-6 | 9.88e-4 / 0.301 |
| M4 electric, tropopause | 0.478 / 0.479 | 0 / 0 (no fuel) | 3.36e-3 / 3.36e-3 | 2.38e-7 / 0.269 |
| M5 fixed mode | 1.08e-7 / 1.12e-7 | 1.20e-11 / 1.26e-11 | 2.68e-9 / 2.76e-9 | 1.64e-4 / 1.68e-4 |

**M4 variants** (range; per-level \|error\| coarse / mid / fine against the reference):

| variant | coarse / mid / fine error (m) | estimate (m) | true (m) | convergence warning |
|---|---|---|---|---|
| M4 (12 km, 70 m/s) | 5.0e-3 / 0.478 / 1.5e-8 | 0.4786 | 0.4784 | none (0.483 → 0.478) |
| M4a top 10.5 km | 7.5e-5 / 1.4e-6 / 2.1e-8 | 2.0e-4 | 1.4e-6 | none |
| M4b top 11.5 km | 3.2e-3 / 8.3e-6 / **5.0e-5** | 2.6e-4 | 8.3e-6 | none |
| M4c top 13 km | 0.362 / 0.506 / 1.6e-8 | 0.5067 | 0.5065 | yes, range and time (0.144 → 0.506) |
| M4d climb 60 m/s | 1.4e-3 / 2.1e-4 / 7.4e-7 | 4.1e-4 | 2.1e-4 | none |
| M4e climb 65 m/s | 3.3e-3 / 4.9e-5 / 8.4e-8 | 2.5e-4 | 4.9e-5 | none |

Time behaves the same way: the estimate is ≥ the true error in all variants, with ratios 1.001 to 244.

**R2 study differences** (\|coarse − mid\| / \|mid − fine\| in ulps of max\|x\|): M1 energy
1.13 / 4.54 is the rounding-level case that the floor resolves. M4 energy is 0.72 / 0.72. In
every other case \|coarse − mid\| is ≥ 7e3 ulps, so the floor does not decide anything: M2
range 3.3e8 / 352, M5 range 2.6e5 / 1.3e3, ferry fuel 3.1e4 / 629.

**Assessment of R1.**
- The bracket is real: it is SciPy's documented termination criterion
  (`|x − x0| ≤ xtol + rtol|x0|`). It held with no violations on 10 000 adversarial cases,
  and it held on every root the node solves.
- The slope is safe. It agrees with central differences over two decades of step size to
  1e-3, so the factor 2 is not consumed. Each total is monotone in R_cruise around the root,
  and the slope is positive in every quantity measured.
- What the root term bounds is the distance to the sign change of the *computed* fine-level
  surplus. The integrator error of the fine level itself is not bounded by anything; the
  estimate assumes it is small. See O10.

**Assessment of R2.** The 64ε floor is empirical: measured 4–9ε, applied with a factor of 7.
It cannot hide an error, because it is added to the estimate, which is therefore always
≥ |mid − fine| + floor. It only suppresses the warning for differences below
1.4e-14 relative, which are indistinguishable from rounding. No spurious warning occurred in
the 11 missions run. Where |mid − fine| exceeds 64 ulps (up to 1.3e3), |coarse − mid| is
larger still, so no warning is due.

**R6 test decision.** The earlier verifier's test asserted that source-data.json contains
"power on". R6 asked that the label be *removed or sourced*. That assertion accepted only
"sourced", and only through a wording that the transcription of Suit does not contain, so it
could never pass without adding unread data. The test was wrong. It is re-targeted, and its
strict xfail is retired: it now asserts that no power-state label appears anywhere in the
report unless the JSON supports it, and that the power claim which remains (T_c′ > 0 for both
FTCs) quotes the JSON values. Its first assertion, the `C_X cos α` term, is unchanged. The
comment in `test_sigma_and_n_sigma_statements` ("Report prints σ 0.14 / 0.39") describes
the superseded report. That test checks the algebra of the first propagation and is still
true; the new D5 test checks the current report (0.14 / 0.35).

**Recorded deviations from the written expectations.**
- The R3 predictor first compared C_L > C_Lmax strictly. At V_min = V_stall, the verifier's
  own C_L is 1 ulp above 1.5 on two rows, which gave 196 false mismatches. It now uses a
  1e-12 slack, 1000× inside the ± 1e-9 probes; the node uses 16ε.
- `brentq`'s maxiter probe first used a linear function, which the first secant step
  solves exactly. A step function now forces bisection.
- Variant "climb 80 m/s" is infeasible: the node raises "no climb capability". It was
  replaced by 65 m/s.
- The variant test first also asserted that no convergence warning is raised. On M4c the node
  raises its documented fallback warning, so that assertion was dropped. The warning is
  recorded, and the bound is still asserted.
- The over-MTOM scenario's precondition first assumed both test cases exceed 900 kg. They
  are 974 and 830 kg, which leaves one case over and one under, the more informative case.

### Defects (round 3)

| ID | Severity | Location | Expected vs actual | Test |
|---|---|---|---|---|
| T1 | nit (report) | `validation/reports/analyses.md` §8 ("the last three terms are neglected"; the bound list) | C_Lα ≈ −C_Zα also replaces cos α by 1 in `−C_Zα cos α`. That fourth neglected term, \|C_Zα\|(1 − cos α), is 0.50 % of C_Lα at α = 0.1. With it (and \|C_Z\| ≤ C_L + \|C_X\| sin α), the bound is 4.0 % / 6.9 % of C_Lα and 0.59 / 1.00 %MAC, not 3.5 % / 6.4 % and 0.5 / 0.9. The conclusion is unchanged: 1.0 < 2.6. | `test_recheck3_navion.py::test_report_bound_covers_every_neglected_term` (strict xfail) |

No defect was found in R1–R5, the D5 σ, the version bumps or the implementer's test edits.

### Observations (no defect)

- **O9 (R3).** The rows' `outside_domain` lists record per-speed flight-condition flags only.
  An `upstream:polar` flag marks the node's estimates `outside_domain`, but leaves every
  row's list empty, although all row values then use an out-of-domain polar. The row field's
  docstring limits it to flight conditions, so this is consistent with its definition, but a
  user reading only the rows would miss it.
- **O10 (R1, the M4 question).** On M4 the range estimate (0.4786 m) only just exceeds the
  true error (0.4784 m). This is neither luck nor a guarantee:
  - When the middle level is the worst, the estimate tracks the true error by construction.
    It is ≈ \|mid − fine\| + root term, and the fine level happens to be accurate (1.5e-8 m).
    The margin is therefore the 2e-4 m root term, which was not designed to cover
    integrator error.
  - The convergence check does not test the premise that the fine level is accurate.
    Across the tropopause, the error is not monotone in rtol:
    - M4 and M4c: the middle level is worse than the coarse one;
    - M4b: the fine level (5.0e-5 m) is 6× worse than the middle level.
  - The bound held in all 10 missions measured. In `max_range` mode the fine-level errors
    were at most ¼ of the root-term margin.
  - In fixed mode (M5) the margin comes from the 64ε floor alone, and it is 3–5 %.

  Recommended hardening, as for O1:
  - estimate the fine level's own error from one extra, tighter run, or use
    max(|mid − fine|, |coarse − fine|);
  - limit the DOP853 step across the tropopause.

  This does not block a "numerically verified" status, because every measured case is
  bounded.
- **O11.** `fuel_used` on an electric mission is exactly 0 with error 0. This is correct: no
  fuel is modelled.
- **O12 (R5).** Propagation is implemented for the `polar` input (envelope, mission) and per
  mass case (stability). `aero_sweep` producers raise no domain flags today, so the absence of
  inheritance from `aero_sweep` (in the polar and stability nodes) loses nothing now. A future
  aero adapter that flags its domain would need the same `inherit_upstream_validity` call.

### Recommended status per node

| Node | Recommended status | Reason |
|---|---|---|
| `performance.envelope` | numerically verified | R3 fixed. Every reported speed and both ceilings are flagged exactly at ± 1e-9 against all six bounds, and the optima match closed forms or an independent search to 1e-6. |
| `performance.mission` | numerically verified | R1 and R2 fixed. The estimate bounds the true error in every case: 25 cases of M1–M5 and 10 of the variants, against a 40-digit reference. O10 hardening is recommended. |
| `mass.buildup` | numerically verified | R4 fixed per case, exact at ± 1e-9. |
| `stability.static` | numerically verified | R5 per case, exact. Navion §8 is a cross-source consistency check (T1 is wording only). |
| `performance.drag_polar`, `sizing.constraints` | numerically verified | Unchanged; output bit-identical to 23f65cf. |
| `propulsion.table` | unchanged | Output bit-identical. |

No node is benchmark validated.

### Merge recommendation

**Approve PR #29 for merge.**
- R1–R5 and the D5 σ are confirmed fixed with independent evidence.
- The version bumps are exactly where outputs change.
- The implementer's test edits do not weaken anything.
- T1 is a one-sentence report correction. It can go in before the merge, or immediately
  after, without blocking.
- O10's hardening is a follow-up item, not a merge blocker.

### Regression gate

The verifier ran `scripts/check.sh` (the full gate) on this branch with the round-3 tests
in place, in a fresh `uv sync --all-extras --all-groups` environment. It exited 0.
- pytest: **733 passed, 1 xfailed**. The one strict xfail is T1.
- The 47 new round-3 tests: 46 pass, 1 is the T1 xfail.
- The re-targeted R6 test now passes; its strict xfail is retired.
- The other stages also passed: cargo fmt, clippy and test, ruff, cargo deny, the licence
  audit, the notices check and pip-audit.

The pytest count before the round-3 tests was not run separately.

### Maintainer resolution of round-3 finding T1
* §8 of `validation/reports/analyses.md` now lists the fourth neglected term, −C_Zα (cos α − 1).
  It bounds |C_Z sin α| using |C_Z| ≤ C_L + |C_X| sin α, as the re-check does.
* The bound becomes 4.1 % / 7.0 % of C_Lα and 0.6 / 1.0 %MAC. These are the exact
  4.049 % / 6.928 % and 0.589 / 0.998 %MAC, rounded up to the printed digit. The conclusion is
  unchanged: 1.0 < 2.6 %MAC.
* `test_report_bound_covers_every_neglected_term` passes unchanged, so its strict xfail is removed.
* `test_report_bound_reproduces_from_its_stated_terms` had pinned the three-term numbers. It was
  retargeted to reproduce the printed four-term numbers from `_full_bound`.
* Follow-up O10 (estimating the fine level's own integration error from one extra tighter run) is
  recorded in the maintainers' internal progress log (not in the repository) as hardening. It does not block the merge.
