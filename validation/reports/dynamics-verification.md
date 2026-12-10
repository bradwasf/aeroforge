# Independent verification report — `aeroforge-dynamics` (T07)

- **Verifier:** an independent review agent, not the implementer. It recomputed the results and
  did not reuse the implementer's numbers.
- **Date:** 2026-12-10.
- **Branch:** `verify/dynamics`, created from `feat/dynamics` at a87aff3.
- **Scope:** `crates/aeroforge-dynamics`, the Python `aeroforge.dynamics` bindings, and their tests.

**Where the numbers come from.** Every number below was copied from the output of two commands
on macOS arm64 with toolchain 1.100.1:

- `cargo test -p aeroforge-dynamics --test verify_eom --test verify_elements --test verify_trim
  --test verify_integration -- --include-ignored --nocapture --test-threads=1` (debug profile);
- `uv run pytest -s tests/verify_dynamics_navion.py tests/verify_dynamics_bindings.py`.

**How independent the reference is.** The verifier wrote its own reference right-hand side,
`crates/aeroforge-dynamics/tests/verify_ref/mod.rs`, from the equations derived in §2. It does not
use the crate's source or helpers:

- plain `[f64; 3]` arithmetic, with no nalgebra and no `aeroforge_core::rotation`;
- its own quaternion↔DCM and Euler maps;
- its own Cramer inverse of J;
- its own N-d multilinear interpolation;
- its own BEMT solved by bisection;
- its own α̇ solve by secant iteration.

It shares two things with the crate: the JSON field names, and the atmosphere and gravity samples,
which come from the separately verified `aeroforge-atmos` crate.

## Summary

| Area | Verdict |
|---|---|
| Equations of motion: translation, rotation with the full J and products of inertia, rotor gyroscopic term, quaternion kinematics, navigation | **Pass.** Matches the independent RHS at 400 random models, states, controls and winds to 8.2e-16 (scaled) |
| α̇ implicit solve | **Pass.** Exact (8.7e-16 against the verifier's secant solve). **Defect D3** at V → 0 |
| Aero table: frames, MRP transfer, damping normalisation, clamping | **Pass** |
| Derivative model | **Pass.** **D5** (validation gap) fixed by the verifier |
| Propulsion table | **Pass** |
| Rotor BEMT, hover and climb | **Pass** (closed form to 1e-15) |
| Rotor BEMT, fast descent | **Fail: defect D1** |
| Buoyancy | **Pass** (RHS and energy conservation) |
| Actuators: lag, rate limit, position limit | **Pass** |
| Actuators: stiff lag under RK4 | **Fail: defect D2** |
| Trim residuals, level/climb/turn/hover, coordinated-turn kinematics, Stevens & Lewis constraint | **Pass** (to 1e-15) |
| Trim LM solver: under-determined and rank-deficient cases, honest failure | **Pass** |
| Trim spec handling | **Defect D4** (low) |
| Trim D-015 estimates | **Pass.** \|J⁺r\| equals the true error |
| Linearisation, body and wind axes | **Pass.** Matches the verifier's own Jacobian to 1.2e-9 |
| Navion | **Pass.** Claims reproduced. The cause of the spiral offset was found; the report's explanation of it is wrong (O1) |
| Integration: energy, angular momentum, RK4 order, error estimates, θ = ±90° | **Pass** |
| Robustness | **Pass**, except D3 |
| Python error mapping and GIL release | **Pass** |

**Defects.** Five were found:

| ID | Severity | Status |
|---|---|---|
| D1 | medium | **fixed by the implementer** (see §9); needs independent re-verification |
| D2 | medium | **fixed by the implementer** (see §9); needs independent re-verification |
| D3 | medium | **fixed by the implementer** (see §9); needs independent re-verification |
| D4 | low | **fixed by the implementer** (see §9); needs independent re-verification |
| D5 | low | **fixed by the verifier**: a one-line, unambiguous fix |

**Observations.** There are seven (O1–O7, §5). None changes a result.

**Tests added.** All pass except the 4 defect tests, which are marked ignored:

- **Rust, 17 passing and 4 ignored:**
  - `verify_eom.rs` (3);
  - `verify_elements.rs` (5 + 2 ignored);
  - `verify_trim.rs` (4 + 1 ignored);
  - `verify_integration.rs` (5 + 1 ignored);
  - the support module `verify_ref/mod.rs`.
- **Python, 19 passing:**
  - `tests/verify_dynamics_navion.py` (4);
  - `tests/verify_dynamics_bindings.py` (15).

`scripts/check.sh --fast` passes.

## 1. Tolerances (fixed in writing before each check)

Each tolerance is also stated in the header of its test file.

| ID | Check | Tolerance and justification |
|---|---|---|
| T-RHS | ẋ (13 components): implementation vs the independent RHS | \|Δ\|_i ≤ 1e-10·max(1, s_i), where s_i is the size of the terms summed. The two codes evaluate the same formulas in a different order |
| T-AD1 | α̇ vs the verifier's secant solve | ≤ 1e-10·max(1, \|α̇\|) |
| T-AD2 | α̇ vs a central difference of α along ẋ (h = 1e-5 s) | ≤ 1e-7 rad/s, from the O(h²) truncation error |
| T-LIN | A and B vs the verifier's central-difference Jacobian (own Euler map, h = 1e-5·max(1, \|x\|)) | \|ΔA_ij\| ≤ 1e-6·(1 + \|A_ij\|); same for B; each eigenvalue within 1e-6·(1 + \|λ\|) |
| T-AT | Aero-table force and moment vs hand computation | ≤ 1e-10·(1 + \|ref\|) |
| T-ROT-H | Hover λ, T, v_i, P vs the closed form | ≤ 1e-12 relative |
| T-ROT-WB | Windmill-brake descent | flagged, or flow direction consistent |
| T-ACT-LAG | Lag response vs c(1 − e^{−t/τ}) | ≤ 1e-9 |
| T-ACT-RATE | Slew slope | = rate_max to 1e-12 |
| T-ACT-STIFF | Settled stiff lag | within 1e-6 of the command, or the step size refused or flagged |
| T-TR-RES | Reference-RHS accelerations at the trim point | \|v̇\|/g0 ≤ 1e-8 and \|ω̇\| ≤ 1e-8 |
| T-TR-KIN | φ̇, θ̇ and ψ̇ − ψ̇_trim from own Euler kinematics; V and γ | ≤ 1e-12 rad/s for the rates; 1e-10 for V and γ |
| T-TR-TURN | n·cos μ = 1 and ψ̇ = g tan μ/V; own f_y = 0 condition; S&L constraint | 1e-9 |
| T-TR-LM | LM behaviour | convergence, error, and cond ≥ 1e10 as specified in the test |
| T-TR-EST | \|J⁺r\| / true error | ratio in [0.5, 2]; estimate ≤ sensitivity |
| T-INT-E | Energy drift over 20 s, RK4, dt = 0.01 s | ≤ 1e-8·E_scale |
| T-INT-H | Vertical H and horizontal momentum | ≤ 1e-8 relative |
| T-INT-ORD | Observed RK4 order on the 17-state aircraft | in [3.7, 4.3] |
| T-INT-EST | true / estimate, RK4 Richardson and Dopri5 | in [0.5, 2] |
| T-ROB-LOOP | Quaternion vs the analytic solution through θ = ±90° | ≤ 1e-10 |
| T-ROB-V0 | Force vanishes as V → 0; no NaN; flags | derived bound B(V); see V-2 |
| T-NAV-DIM | Dimensional derivatives vs Teper Tables X-D/X-E | 0.5 %, from 3-digit rounding |
| T-NAV-PUB | NumPy model vs Teper's published modes | 0.1 % for frequencies and real roots; 0.5 % for ζ and the spiral |
| T-NAV-IMPL | AeroForge pipeline (trim α = 0) vs the NumPy model | 1e-5 relative per eigenvalue |
| T-NAV-REP | Implementer's table reproduced | half a unit of the last printed digit; see V-3 |
| T-PY-ERR | Invalid inputs | must raise `ValueError` |
| T-PY-GIL | Counter thread during `simulate` | must keep ≥ 20 % of its free-running rate |

**Corrections after a first run.** Three of the verifier's own tolerance statements were wrong and
were corrected after the first run. Each correction is recorded in the test header.

**V-1 (T-INT-H): wrong scale for the horizontal velocity.**
- I first scaled the drift in horizontal velocity by \|v_NE(0)\| ≈ 3 m/s. It failed at 1.8e-7 m/s.
- The quantity integrated is the body velocity, which reaches 100 m/s during the fall. The scale
  is now max\|v\|; the relative bound 1e-8 is unchanged.
- Measured: 1.8e-9 relative, which matches the energy error.

**V-2 (T-ROB-V0): magnitude estimate omitted the rate terms.**
- I first wrote \|F\| ≤ 1e-2 N at V = 1.001e-3 m/s, from the static terms alone (q̄S ≈ 1e-5 N).
- That estimate omitted the rate terms ¼ρVS c̄ CL_q q, which are ∝ V and physically correct
  (≈ 1.2e-2 N here).
- The bound is now derived from the model formula:
  B(V) = ¼ρVS(c̄\|CL_q q\| + b\|CY_p p\| + b\|CY_r r\|) + ½ρV²S·4.
- The defect D3 is unaffected: its force is 72.9 N, against B = 1.6e-2 N.

**V-3 (T-NAV-REP): "printed digits" coded wrongly.**
- I coded "reproduced to the printed digits" as 5e-5 relative. That is not the printed precision
  of 0.07984, which has a half-unit rounding of 6.3e-5 relative. It failed at 5.8e-5.
- The bound is now half a unit of the last printed decimal: 5e-6 absolute, since all entries
  are printed to 5 decimals.

**A seed change, not a tolerance change.** In T-TR-EST, the first seed (initial α = 0.25 rad)
made the trim fail; see O3. The seed was changed to 0.12 rad. The tolerance did not change.

## 2. Independent derivations

### 2.1 Rigid body
Newton's law in a frame rotating with ω gives:

- `m(v̇_b + ω×v_b) = F + m C_bn g`;
- `dH/dt|_b + ω×H = M`, with `H = Jω + h_r`. The rotor momentum `h_r = I_p Ω s u_b` is constant
  in body axes, so `Jω̇ = M − ω×Jω − ω×h_r`;
- `J = ∫(|r|²I − r rᵀ)dm`. With positive products `Ixz = ∫xz dm`, the off-diagonal entries are
  `−Ixy`, `−Ixz` and `−Iyz`;
- `ṗ = C_nb v_b`;
- for `v_n = q v_b q*`, `q̇ = ½ q ⊗ (0, ω_b)`.

The implementation matches all of these (T-RHS). The sign of the gyroscopic term is exercised
with I_p = 0.4 kg·m², Ω up to 600 rad/s, and both rotation senses.

### 2.2 α̇
- With a constant NED wind, `d/dt(C_bn w) = −ω×(C_bn w)`, so `v̇_r = v̇_b + ω×w_b`.
- From `α = atan2(w_r, u_r)`: `α̇ = (u_r ẇ_r − w_r u̇_r)/(u_r² + w_r²)`.
- The aero force is affine in α̇: `F = F₀ + F_a α̇`, with
  `F_a = ¼ρVS c̄ CL_α̇ (sin α, 0, −cos α)`.
- So α̇ satisfies the scalar linear equation `α̇ = α̇₀ + kα̇`, whose exact solution is
  `α̇ = α̇₀/(1 − k)`. This confirms the implementation's claim.
- A further result: `k = (u_r F_a,z − w_r F_a,x)/(m(u_r² + w_r²)) = −ρS c̄ CL_α̇/(4m cos β)`. It is
  **independent of V**: it is the classical apparent-mass ratio. For the GA model k ≈ −0.011, so
  the system is far from singular.

Measured:
- the implementation agrees with the verifier's secant solve to 8.7e-16 relative (T-AD1);
- it agrees with the central difference dα/dt to 1.3e-9 rad/s (T-AD2).

### 2.3 Stability → body transform, MRP transfer, rate normalisation
- Lift is perpendicular to the stability x axis and drag is along −x_s, which gives
  `X = −D cos α + L sin α` and `Z = −D sin α − L cos α`.
- The moments are transferred to the CG with `r_mrp × F`, where `r_mrp = D(r_mrp − r_cg)`.
- The rates are normalised as `p̂ = pb/2V`, `q̂ = qc̄/2V`, `r̂ = rb/2V` and `α̇̂ = α̇c̄/2V`.

The verifier's hand computation (T-AT) checked these at the following conditions:
- a 3-D MRP offset;
- all ten damping terms non-zero;
- α, β, Mach and δ each beyond the table.

In every case the coefficients are evaluated at the clamped values, the transform uses the true
α, and the flags are correct.

### 2.4 Coordinated turn
In a steady turn `v̇_b = 0`, so `f = ω×v − g_b`. With
`ω = ψ̇(−sθ, sφcθ, cφcθ)` and `v = V(cαcβ, sβ, sαcβ)`, setting `f_y = 0` gives

`G cosβ (cosφ cosθ cosα + sinθ sinα) = sinφ cosθ`, where `G = ψ̇V/g`.

**Level turn.** Eliminate θ with the level-flight relation
`tanθ = (sinφ sinβ + cosφ sinα cosβ)/(cosα cosβ)`. This gives
`tanφ = G cosβ/(cosα (1 − G tanα sinβ))`. That is the Stevens & Lewis turn-coordination
constraint with b = sinγ/cosβ = 0, so the implementation's "ball centred" definition is the
standard one.

**Exact relations for the velocity bank μ.** Because `f ⊥ v` and `f_y = 0` (equivalently
`f_y,wind = 0`, since f has no x_w component), f lies along −z_w. Hence `n = 1/cos μ` and
`ψ̇ = g tan μ/V` hold exactly.

Measured (T-TR-TURN) for bank 0.5, bank −0.7 and rate 0.15:
- |φ − φ_SL| ≤ 3.3e-16;
- n·cos μ = 1 and ψ̇ = g tan μ/V to 1e-12.

For a climbing turn (γ = 0.05) the full S&L formula also agrees, to 1.1e-16.

### 2.5 BEMT, hover and axial flight
- **Blade element.** `dC_T = ½σa(θ(r)r² − λr)dr`. With `θ = θ0 + θ_tw r` on r ∈ [0, 1] this gives
  `C_T = (σa/2)(θ0/3 + θ_tw/4 − λ/2)`.
- **Axial momentum.** `T = 2ρA v_i(V_c + v_i)`, so `C_T = 2λ_i λ`.
- **Hover.** Eliminating C_T gives `λ_h = (σa/16)(√(1 + 64θ.75/(3σa)) − 1)`, where
  `θ.75 = θ0 + 0.75θ_tw`.
- **Power.** `P = κT v_i + ρA(ΩR)³σc_d0/8`.

Measured (T-ROT-H): the implementation agrees with the closed form to rounding.

| Quantity | Implementation | Closed form |
|---|---|---|
| λ | 0.0375561333500368 | 0.0375561333500368 |
| T (N) | 6106.610620667952 | 6106.610620667955 |
| P (W) | 73669.86153068101 | 73669.86153068102 |

**Where the formula stops applying.** The climb momentum relation assumes that the flow passes
through the disk in one direction. In axial descent the free stream is upward. The
normal-working-state root (λ > 0, i.e. downward flow at the disk) is then physically consistent
only when it is flagged as the vortex-ring or turbulent-wake state. See D1.

### 2.6 Navion (Teper, NASA CR-96008)
The verifier built the classical stability-axis small-perturbation models directly in NumPy from
the nondimensional derivatives:

- longitudinal `[u, w, q, θ]`, including Mẇ;
- lateral `[β, p, r, φ]`;
- dimensional derivatives with the standard definitions, listed in the test docstring.

The inputs were:
- S = 184 ft²;
- Teper's **published** inertias Ix = 1048, Iy = 3000 and Iz = 3530 slug·ft², with Ixz = 0;
- none of the four conflicting Suit flap-20° lateral entries, which are not used anywhere.

### 2.7 Reduced-order phugoid (module doc §8.3)
Re-derived:

- `q̇ = 0` gives `w = −Mq q/Mw`;
- `ẇ = 0` gives `q = −Zu Mw u/(u0 Mw − Zw Mq)`;
- substituting gives `ü − Xu u̇ − g Zu Mw/(u0 Mw − Zw Mq)·u = 0`.

The module doc's final formula `ωn² = (−gZu/u0)·Mα/(Mα − ZαMq/u0)` is correct. Its intermediate
line has the wrong sign (O6).

## 3. Results (pass/fail with evidence)

| # | Check | Result | Evidence (measured) |
|---|---|---|---|
| 1 | T-RHS: 400 random models (random SPD inertia with all products non-zero, 3-D MRP offset, tilted offset engine with torque and a 3×2×2 table, tilted offset rotor with gyroscopic term, buoyancy), random states (raw ‖q‖ ∈ [0.995, 1.005]), controls and wind; US 1976 + ΔT; inverse-square gravity | **pass** | max scaled \|Δẋ\| **8.19e-16** (tol 1e-10) |
| 2 | T-AD1: α̇ exact solve | **pass** | 8.67e-16 relative |
| 3 | T-AD2: α̇ vs dα/dt (FD), 100 cases | **pass** | 1.29e-9 rad/s (tol 1e-7) |
| 4 | T-LIN: 6 random operating points × {body, wind}, A, B and eigenvalues vs own Jacobian | **pass** | max rel \|ΔA\| 1.20e-9; \|ΔB\| 3.05e-10; eigenvalues 8.4e-11 |
| 5 | T-AT: aero table frames, MRP, damping, clamping (5 cases) | **pass** | all components within 1e-10; flags exact |
| 6 | T-ROT-H: hover closed form | **pass** | see §2.5 |
| 7 | Rotor climb identity v_i = −V_c/2 + √(V_c²/4 + v_h²); slow descent flagged | **pass** | 1e-12 |
| 8 | T-ROT-WB: windmill-brake descent | **FAIL: D1** | V_c = −3, −4, −6 v_h unflagged with V_c + v_i = +2.79, +2.36, +1.78 m/s |
| 9 | T-ACT-LAG / T-ACT-RATE / position limit | **pass** | lag error 3.09e-12; slope exact; settles at 0.44 and flagged |
| 10 | T-ACT-STIFF: τ = 2 ms, dt = 10 ms, RK4 | **FAIL: D2** | limit cycle ±2.0e-3 rad; only `control_rate_limit` raised |
| 11 | Non-finite derivative rejected | **pass after fix D5** | `CD_alpha = NaN` was accepted before the fix |
| 12 | T-TR-RES / KIN: level, climb ±, hover (quad) | **pass** | \|v̇\|/g0 ≤ 2.8e-15, \|ω̇\| ≤ 2.9e-14 (quad: 2.5e-11); quad thrust = weight to 2.5e-11 relative |
| 13 | T-TR-TURN: bank 0.5, bank −0.7, rate 0.15, climbing bank | **pass** | S&L Δφ ≤ 3.3e-16; n·cosμ − 1 and ψ̇ − g tanμ/V at rounding |
| 14 | T-TR-LM: under-determined (8 unknowns, 7 equations) | **pass** | converged in 4 iterations; reference residual 5e-14; flagged `underdetermined` |
| 15 | T-TR-LM: rank-deficient and infeasible | **pass** | `TrimFailed` ("no step reduces the residual", residual 0.042) |
| 16 | T-TR-LM: rank-deficient and feasible | **pass** | converged; cond(J) reported as 5.1e18 |
| 17 | T-TR-EST: \|J⁺r\| vs true error (loose tolerance 1e-3, bank-turn trim) | **pass** | ratios 1.000 for all 7 unknowns with error > 1e-10 (e.g. throttle 3.770e-7 vs 3.770e-7); estimate ≤ sensitivity |
| 18 | Initial guess must not change a fixed control | **FAIL: D4** | fixed 1.0, guess 2.0, held at 2.0 |
| 19 | T-INT-E/H: buoyant tumbling body, 20 s | **pass** | \|ΔE\|/E 2.32e-9; \|ΔH_D\|/\|H\| 5.84e-9; \|Δv_NE\|/max\|v\| 1.80e-9 |
| 20 | T-INT-ORD: RK4 on the 17-state GA | **pass** | errors 2.44e-6, 1.45e-7, 8.85e-9; orders **4.07, 4.04** |
| 21 | T-INT-EST: RK4 Richardson (with doublet) | **pass** | true/estimate 0.937–0.995 over 20 channels |
| 22 | T-INT-EST: Dopri5 rerun at tol/100 | **pass** | true/estimate 1.01–1.22 over 13 channels |
| 23 | T-ROB-LOOP: pitch loop through θ = ±90° | **pass** | \|q − q_exact\| 1.71e-11; linearisation at θ = 90° returns `Err` |
| 24 | T-ROB-V0 without α̇ derivatives | **pass** | \|F\| ∝ V: 1.17e-2 N at V = 1.001e-3 (B = 1.6e-2); 0 below V_MIN; flags correct |
| 25 | Aero force vanishes as V → 0 with α̇ derivatives | **FAIL: D3** | 72.9 N at V = 1.001e-3 and 0 at 0.999e-3 (weight 10787 N); α̇c̄/2V = 4.4e6, unflagged |
| 26 | NaN signal or state | **pass** | NaN signal rejected when the schedule is built; NaN state gives `Err`; raw `evaluate` propagates NaN without panicking |
| 27 | T-NAV-DIM | **pass** | 14 derivatives within 0.028 % |
| 28 | T-NAV-PUB: NumPy model vs Teper's published modes | **pass** | all 8 within 0.073 % (spiral −0.019 %) |
| 29 | T-NAV-IMPL: pipeline (CL0 = W/q̄S, α_trim = 0) vs NumPy | **pass** | max eigenvalue difference 6.9e-12 (long), 5.8e-12 (lat) |
| 30 | T-NAV-REP: implementer's Navion table | **pass** | all 8 values reproduced to ≤ 5e-6 |
| 31 | Spiral +2.0 % explained | **pass** | see O1 |
| 32 | T-PY-ERR: 14 invalid inputs | **pass** | all raise `ValueError`, including NaN JSON, a zero quaternion, a bad step, an unknown control and a NaN matrix |
| 33 | T-PY-GIL: `simulate` | **pass** | ≈0.48 s call; counter thread kept 85 % (3.27e7/s vs 3.85e7/s) and 98 % (3.42e7/s vs 3.48e7/s) of its free-running rate in two runs |

**Navion: the implementer's claims.** "7 of 8 within 0.6 %, spiral +2.0 %" is reproduced exactly
(#30). The verifier's NumPy model from Teper's own derivatives reproduces all of Teper's
published modes within 0.07 % (#28). The pipeline, run with a CL consistent with the weight,
matches that NumPy model to 1e-11 (#29).

The two larger differences have the following causes:

- **Spiral, +2.0 %.** Caused by the trim angle of attack; see O1.
- **Phugoid, −0.56 %.** Caused by the same inconsistency in CL:
  - Teper's Zu uses the printed CL = 0.41;
  - the weight requires W/(q̄S) = 0.4055 at Teper's q̄;
  - with that CL, the verifier's own NumPy model also gives −0.57 % in ωn and +0.63 % in ζ.

These are properties of the source data, not of the implementation.

## 4. Defects

| ID | Severity | Location | Expected | Actual | Test |
|---|---|---|---|---|---|
| D1 | medium | `src/rotor.rs:256-276` (root selection at 261, flag at 270-271) | In fast axial descent V_c < −2v_h (windmill-brake region) the momentum relation used, `C_T = 2λ_i(λ_c + λ_i)` with downward flow, does not apply. The sample should be flagged `rotor_validity`, or the windmill-branch momentum relation should be solved | Returns the normal-working-state root with **reversed flow at the disk** (V_c + v_i > 0) and **no flag** at V_c = −3, −4, −6 v_h. Thrust *rises* with descent speed: 10.6, 11.3 and 12.2 kN, against 6.1 kN in hover. The flag test uses v_h from the current (inflated) thrust, which moves the boundary. The module doc §6 claims validity outside −2v_h ≤ V_c < 0 | `verify_elements.rs::verify_rotor_windmill_brake_descent_flagged_or_consistent` (`#[ignore = "defect D1…"]`) |
| D2 | medium | `src/model.rs:504-520` (`actuator_derivatives`) with `src/sim.rs:709-727` (no step-size check) | A lag with τ = 2 ms under RK4 at dt = 10 ms (dt/τ = 5, beyond RK4's real-axis stability limit 2.785) should be rejected or flagged; the true response settles within ~0.07 s | Spurious limit cycle of amplitude 2.0e-3 rad (= rate_max·dt), indefinitely. The only flag raised is `control_rate_limit`, which a legitimate slew also raises. Without a rate limit the state diverges until "non-finite state" | `verify_elements.rs::verify_stiff_actuator_lag_is_rejected_or_settles` (`#[ignore = "defect D2…"]`) |
| D3 | medium | `src/aero.rs:263-270` (α̇ force, `k = q̄S c̄/(2V)`), `src/model.rs:590`, `src/element.rs:60` (`V_MIN_AERO` rationale) | Aero forces should tend to 0 as V → 0, and be continuous at V_MIN_AERO, as the doc's rationale (q̄ negligible) implies | Gravity turns the velocity vector, so α̇ ≈ g/V. The α̇ force `¼ρVS c̄ CL_α̇ α̇` then tends to a **V-independent ≈ 73 N (0.7 % of weight)** for the GA model, and drops to 0 at V_MIN_AERO, a step discontinuity. α̇c̄/2V reaches 4.4e6 with no flag; p̂, q̂ and r̂ are likewise unbounded and unflagged. This matters for hover, transition and VTOL models that use aero elements | `verify_integration.rs::verify_aero_force_vanishes_as_airspeed_tends_to_zero` (`#[ignore = "defect D3…"]`) |
| D4 | low | `src/trim.rs:385-387` | `initial_controls` is documented as "initial guesses for free controls". It must not change the value at which a non-free control is held | It overwrites the fixed value: dummy fixed at 1.0 with guess 2.0 is held at **2.0**. This silently changes the trim condition | `verify_trim.rs::verify_initial_guess_does_not_override_fixed_control` (`#[ignore = "defect D4…"]`) |
| D5 | low | `src/aero.rs:628-648` | All derivatives are validated as finite | `CD_alpha` was missing from the list, so `CD_alpha = NaN` was accepted through the Rust API (JSON cannot carry NaN). **Fixed by the verifier**: `d.CD_alpha` added to the list (`src/aero.rs:634`). The fix was trivial and unambiguous | `verify_elements.rs::verify_non_finite_derivative_rejected` (passes after the fix) |

**Not fixed by the verifier.** D1 to D4 each need a design choice: solve the windmill branch or
flag the region; refuse or warn on the step size; limit or flag the reduced rates; ignore or
reject guesses for non-free controls.

**For the orchestrator.** AGENTS.md requires a PROGRESS.md entry for every ignored test. The
verifier does not edit PROGRESS.md, so the orchestrator needs to add entries for D1 to D4.
*Update (implementer, §9):* the four tests are no longer ignored; they run and pass.

## 5. Observations (no defect, or documentation only)

### O1. The report's explanation of the spiral offset is wrong
The implementer's report (§5) attributes the +2.0 % spiral difference to the near-cancellation
sensitivity to printed rounding. That is not the cause:

- Rounding of the derivatives changes the spiral by only −0.02 % (#28).
- The cause is the trim angle α = −1.08e-3 rad. It arises because the printed CL0 = 0.41 is not
  W/(q̄S) = 0.4055.
- That angle tilts the body axis 0.06° from the stability axis. The body-axis lateral matrix
  then gains two kinematic terms:
  - `v̇ += w0·p`, with A[v,p] = −0.058;
  - `φ̇ += tanθ0·r`, with A[φ,r] = −1.08e-3.
- Zeroing exactly those two terms gives 0.008758, which equals the NumPy model and is −0.02 %
  from Teper (#31).

The implementation is correct. The report's §5 explanation should be corrected.

### O2. The tolerance chosen after the fact (report §10 item 3)
The 5 % bound on the reduced-order phugoid was chosen after the Lanchester failure. My
judgement is that it is acceptable as documented, for three reasons:

- the reference formula was derived from first principles, and §2.7 re-checks it;
- the bound is about 8× the measured 0.60 %, so it was not tuned to pass;
- the failure was disclosed.

The check carries no verification weight, however. It is an approximation comparison, and the
linearisation is now verified independently to 1e-9 (#4). It should be labelled "informative".

### O3. The trim solver is local
A poor seed (initial_alpha = 0.25 rad, which is within validity) makes the GA bank-turn trim
fail, even though the condition is feasible from the default seed. The error message is honest
("did not converge"). Its hint, "a clamped table … can make the condition infeasible", is
accurate in what it says but could mislead here. There is no automatic retry from the default
seed.

### O4. Telemetry at an input switch (from reading the code, not tested)
The sample at t_{k+1} is evaluated with the command held over [t_k, t_{k+1}] (`sim.rs:773, 815`).
So `cmd_*`, the effective controls, and the outputs derived from forces at a switching instant
show the value just before the switch.

### O5. Doc mismatch in `full_modes`
The doc of `full_modes` (`linear.rs:645`) mentions a "height" label that the code never assigns.

### O6. Sign typo in the module doc
The intermediate ODE in module doc §8.3 has the wrong sign: it should read
`ü − Xu u̇ − g Zu Mw/(u0 Mw − Zw Mq)·u = 0`. The final formula is correct.

### O7. α̇ is dropped without a flag in pure sideslip
When `u_r² + w_r² ≤ V_MIN_AERO²` but V ≥ V_MIN_AERO (near-pure sideslip), α̇ terms are dropped
without a flag (`model.rs:590`). This is minor.

## 6. What could not be verified

- **Textbook equation numbers and pages.** SLJ2016, Etkin & Reid, Nelson 1998 and Leishman 2006
  were **not opened by the verifier**; no legitimate copy was accessible in this session.
  - Every relation used was re-derived from first principles (§2) and checked numerically.
  - The formulas the implementer attributes to Nelson ch. 4 are consistent with the verifier's
    knowledge of the standard results:
    - `ωn,sp² = ZαMq/u0 − Mα`;
    - `2ζωn = −(Mq + Mα̇ + Zα/u0)`;
    - `ωn,ph = √2 g/u0` and `ζph = CD/(√2 CL)`.
  - The BEMT relations attributed to Leishman ch. 2–3 match the verifier's derivation and the
    closed-form hover inflow.
  - None of this checks the citation itself. SOURCES.md correctly marks Nelson and Leishman as
    not opened, and that status should remain until someone checks the text.
- **The Teper PDF.** I did not re-open it. I relied on `data/reference/navion/source-data.json`.
  Its internal consistency is strong evidence that the transcription is correct:
  - the nondimensional derivatives reproduce the dimensional ones within 0.03 %;
  - the NumPy modes reproduce the printed modes within 0.07 %.
- **Performance figures** (report §9). Not re-measured.
- **Full gate.** `scripts/check.sh` (full) was not run; `--fast` passes.
- **Turbulence.** It is not part of the RHS, so there was nothing to verify.

## 7. Recommended status per component

The status vocabulary is defined in AGENTS.md.

| Component | Recommended status |
|---|---|
| Rigid-body EOM, quaternion kinematics, navigation, inertia and products, rotor gyroscopic term | **numerically verified** |
| α̇ implicit solve | **numerically verified** for V ≫ V_MIN_AERO; D3 open at low speed |
| Aero table and derivative elements (frames, MRP, damping, clamping) | **numerically verified** (D5 fixed; D3 caveat) |
| Propulsion table | **numerically verified** |
| Buoyancy | **numerically verified** |
| Rotor BEMT | **implemented** until D1 is fixed. Hover and climb alone would qualify as numerically verified |
| Actuators | **numerically verified** for dt < 2.785τ; D2 open |
| Trim (level, climb, turn, hover; LM; D-015 estimates) | **numerically verified** (D4 low, open) |
| Linearisation and modes | **numerically verified**; agreement with published *model* results (Teper) demonstrated, so **benchmark validated** against published model results, not flight data |
| Simulation, integrators and D-015 error estimate | **numerically verified** |
| Python bindings | **numerically verified** (error mapping, GIL release) |

## 8. Files added or changed by the verifier

- **Added:**
  - `crates/aeroforge-dynamics/tests/verify_ref/mod.rs`;
  - `crates/aeroforge-dynamics/tests/verify_eom.rs`;
  - `crates/aeroforge-dynamics/tests/verify_elements.rs`;
  - `crates/aeroforge-dynamics/tests/verify_trim.rs`;
  - `crates/aeroforge-dynamics/tests/verify_integration.rs`;
  - `tests/verify_dynamics_navion.py`;
  - `tests/verify_dynamics_bindings.py`;
  - this report.
- **Changed:** `crates/aeroforge-dynamics/src/aero.rs` (D5: one line).

## 9. Resolution of the findings (added by the implementer, not by the verifier)

This section was written by the implementer after the verification. It records how each finding
was handled; the evidence and measured values are in `validation/reports/dynamics.md` §11 and in
`crates/aeroforge-dynamics/tests/verification_fixes.rs`. **None of it has been independently
re-verified**; the statuses in §7 stay as the verifier recommended until a reviewer re-checks the
fixes.

| Item | Resolution | Verifier's test |
|---|---|---|
| D1 | Windmill-brake momentum branch for V_c/v_h ≤ −2; Johnson (2004) empirical baseline curve for −2 < V_c/v_h < −1 (coefficients re-derived from momentum matching; Leishman's fit not used because it could not be checked against a source actually read); −2 ≤ V_c/v_h < 0 flagged, tested with v_h of the self-consistent thrust and with v_h,hover | `verify_rotor_windmill_brake_descent_flagged_or_consistent` un-ignored, passes |
| D2 | Lagged actuators advanced with their exact held-command solution (rate-limited slew + exponential); new initial-state stability check refuses a fixed-step dt that makes a decaying rigid-body mode grow | `verify_stiff_actuator_lag_is_rejected_or_settles` un-ignored, passes (settles exactly) |
| D3 | Nondimensional rates (p̂, q̂, r̂, α̇̂) clamped to `validity.nondim_rate_max` (default 0.5) and flagged `nondim_rate_clamped`; implicit α̇ equation solved exactly with the clamp; V_MIN_AERO cutoff kept and justified by a bound of order ½ρV_MIN²S | `verify_aero_force_vanishes_as_airspeed_tends_to_zero` un-ignored, passes (5.6e-6 N, was 72.9 N) |
| D4 | A guess for a non-free control is ignored with a warning; free + fixed is an error | `verify_initial_guess_does_not_override_fixed_control` un-ignored, passes |
| O1 | Implementer's report §5 corrected with the verifier's explanation and numbers | — |
| O2 | Reduced-order phugoid check labelled informative | — |
| O3 | Fallback α seeds with honest reporting; failure message names both infeasibility and poor guesses | T-TR-EST seed left at 0.12 (unchanged) |
| O4 | Every sample at t_k uses the commands sampled at t_k (post-switch), documented in the module doc §9 | — |
| O5 | "height" label removed from the `full_modes` doc | — |
| O6 | Sign in module doc §8.3 corrected | — |
| O7 | Near-pure sideslip flagged `alpha_dot_singular` | — |

**Change to the verifier's support code.** After the D1 fix, T-RHS failed because the reference
`bemt` in `tests/verify_ref/mod.rs` reproduced the defective normal-working root in fast descent
(case 29, scaled error 2.4e-4). The implementer extended `bemt` for V_c/v_h < −1 only (own
bisection on λ_h, coefficients from solving the matching conditions). The case set and the 1e-10
tolerance are unchanged. That branch of the reference is not independent of the implementer and
should be re-checked by the next reviewer; it was exercised in 65 reference-RHS evaluations
(64 turbulent-wake, 1 windmill-brake).

**Open for the next reviewer.**
- Re-verify D1–D4, in particular the uniqueness argument for the rotor inflow solution
  (module doc §6), the exact actuator scheme and its effect on the rigid-body order, and the
  clamped α̇ fixed point.
- The default `nondim_rate_max = 0.5` is an engineering choice (module doc §4), not a sourced
  value.
- The rotor model has no blade stall; in fast windmill-brake descent at positive collective its
  thrust keeps rising (reported via `RotorState::alpha_75`, not flagged).
- The fixed-step stability check uses the initial-state linearisation only.
- The aero-table contract gained an optional field (`validity.nondim_rate_max`,
  docs/contracts/aero-table.md); the orchestrator may want a DECISIONS.md entry.
