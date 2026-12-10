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
| Every estimate carries validity and basis; no invented percentages | `test_every_estimate_has_d015_fields` | pass |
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
| D3 | major | `nodes/performance.py:310` (`MissionNode`) | No `flag_domain` call. With a cruise C_L outside the fitted polar range, the result still has validity `unvalidated` and no flag (D-015 §3). |
| D4 | minor | `fixed_wing/performance.py:222`, `nodes/performance.py:144` | When T > D at `v_upper`, V_max is set to the search bound. It is then labelled "Brent root" with error 1e-10, carries no flag, and has validity `unvalidated`. |
| D5 | major (report) | `validation/scripts/analyses_navion_reference.py` (Suit cases), `validation/reports/analyses.md` §8 | Suit's Cmα of −0.63 / −0.70 refers to the unstated test CG, not 25 % MAC (source-data conflicts[4]). Using the Table VII values corrected to 25 % (−0.77 / −0.84) gives x_np 42.8 / 42.3 %MAC and SM 17.8 / 17.3 %MAC. The report states 39.5 / 39.4 and 14.5 / 14.4, so its "agree within one point" conclusion with Teper does not hold. The implied test CG is 28.2 % MAC. |
| D6 | minor | `rotorcraft/momentum.py:65` | The code divides T(V_c+v_i) by the hover FM. The docstring's own assumption (constant profile power) gives T(V_c+v_i) + P_h(1/FM−1). At V_c = v_h and FM = 0.7, the code gives +12.9 % (2.311 vs 2.047 T·v_h). |
| D7 | minor | `nodes/mass.py` (`CaseResult.ixx…iyz`), `nodes/stability.py` (`CaseMargin.static_margin`) | Plain floats with no D-015 metadata. |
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
| D7 | fixed | Inertias carry a rounding bound, Monte Carlo spread and a basis quoting the Navion Ixx evidence. No 1σ is set from a single aircraft, which `test_every_estimate_has_d015_fields` also requires. Per-case static margins propagate the neutral-point SE and the CG bound. |
| D8 | fixed | Minimiser bracket `2(√ε|W/S| + xatol/3)`, landing-cap Brent tolerance, a perturbation study for the loading, and 2e-12 curve-evaluation error. |
| D9 | fixed | `flag_range` with 16ε relative slack (derivation in `nodes/_common.py`). |
| D10 | fixed | `FPM`, `G0`. |
| D11 | fixed | `nodes/__init__.py` table. |

Remaining open items:
- Raymer's book itself is still unread; 0.873 rests on public reproductions.
- Mach and Reynolds number are checked only where the polar's settings state a range. No
  default range is invented.
