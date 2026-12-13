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
| Trim numerical error estimates | **Pass.** \|J⁺r\| equals the true error |
| Linearisation, body and wind axes | **Pass.** Matches the verifier's own Jacobian to 1.2e-9 |
| Navion | **Pass.** Claims reproduced. The cause of the spiral offset was found; the report's explanation of it is wrong (O1) |
| Integration: energy, angular momentum, RK4 order, error estimates, θ = ±90° | **Pass** |
| Robustness | **Pass**, except D3 |
| Python error mapping and GIL release | **Pass** |

**Defects.** Five were found:

| ID | Severity | Status |
|---|---|---|
| D1 | medium | **fixed by the implementer** (§9); **fix verified by the re-check (§10)**; follow-ups R1–R3 open |
| D2 | medium | **fixed by the implementer** (§9); **fix verified by the re-check (§10)**; follow-up R4 open |
| D3 | medium | **fixed by the implementer** (§9); **fix verified by the re-check (§10)** |
| D4 | low | **fixed by the implementer** (§9); **fix verified by the re-check (§10)**; follow-up R6 (Python) open |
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

**For the maintainer.** The project's internal rules require an entry in the maintainers' internal progress log
(not in the repository) for every ignored test. The verifier does not edit that log, so the maintainer needs to add entries for D1 to D4.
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

The status classes are defined in CONTRIBUTING.md.

| Component | Recommended status |
|---|---|
| Rigid-body EOM, quaternion kinematics, navigation, inertia and products, rotor gyroscopic term | **numerically verified** |
| α̇ implicit solve | **numerically verified** for V ≫ V_MIN_AERO; D3 open at low speed |
| Aero table and derivative elements (frames, MRP, damping, clamping) | **numerically verified** (D5 fixed; D3 caveat) |
| Propulsion table | **numerically verified** |
| Buoyancy | **numerically verified** |
| Rotor BEMT | **implemented** until D1 is fixed. Hover and climb alone would qualify as numerically verified |
| Actuators | **numerically verified** for dt < 2.785τ; D2 open |
| Trim (level, climb, turn, hover; LM; numerical error estimates) | **numerically verified** (D4 low, open) |
| Linearisation and modes | **numerically verified**; agreement with published *model* results (Teper) demonstrated, so **benchmark validated** against published model results, not flight data |
| Simulation, integrators and numerical error estimate | **numerically verified** |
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
  docs/contracts/aero-table.md).

## 10. Re-check of fixes (second independent verifier)

- **Re-check verifier:** a review agent that is neither the implementer nor the first verifier.
  It did not reuse the implementer's numbers, and it replaced the implementer-written part of the
  verifier reference (see 10.1).
- **Date:** 2026-12-10.
- **Branch:** `verify/dynamics-fixes`, created from `feat/dynamics` at ce9ded2.
- **Environment:** a fresh worktree with no copied `target/` or `.venv`. The venv was built with
  `uv sync --locked --all-extras --all-groups`; macOS arm64.
- **Where the numbers come from:** every number below is copied from the output of
  `cargo test -p aeroforge-dynamics --test 'verify_recheck_*' -- --include-ignored --nocapture`
  and `uv run pytest -rxX tests/verify_dynamics_recheck_bindings.py`.
- **How expectations were fixed:** the expectations and tolerances were written in each test
  header before the test's first run. Corrections made after a first run are recorded in the
  header and in 10.8.

### 10.1 Sources read and the reference that was replaced

**Johnson (2004).** I fetched and read [JOHNSON2004] myself. The text was extracted with
pdfminer.six, and minus signs and radicals are legible in it:

- p. 2 gives the momentum branches, including the windmill-brake root
  `v = −V_z/2 − √((V_z/2)² − v_h²)` "for V_z < −2v_h". It defines the four flow states and says
  "only in these regions is momentum theory valid".
- p. 14 gives the "simpler baseline model" `V_z + v = V_z(a V_z² − b + c V_x²)` "for
  (1.5V_x² + (2V_z + 3)²) < 1". At V_x = 0 this is −2 < V_z < −1, with
  "a = √5/6 = 0.373 and b = (4√5–3)/6 = 0.991".

The implementer's description of these passages is correct, including the page and the domain.

**Reference replaced.** In `tests/verify_ref/mod.rs` I removed the implementer's extension of
`bemt` and replaced it with my own code:

- `johnson_g` is written from Johnson's printed expressions.
- `descent_ct_lambda` solves the whole descent range by bisection on **C_T**. The crate bisects on
  λ_h and uses per-branch closed forms.
- The climb root is still the first verifier's.

I also added the D3 rate clamp to the reference: p̂, q̂ and r̂ are clamped, and the
piecewise-linear α̇ equation is solved by bracketing bisection. The reference reports whether a
clamp was active.

All original verifier tests pass against the new reference (T-RHS: max scaled |Δẋ| = 7.0e-16 on 400 random states).

**Stall and damping-rate sources:**
- [MCCROSKEY1987] Fig. 13: NACA 0012 C_l,max ≤ ≈ 1.7 for Re = 2·10⁵ to 2·10⁷. The PDF is a scan;
  I read the page images.
- [BRANDON2004], [HOE-FASER-FO], [DENHAM-FASER-RB] and [NACA-R755]: text extracted and the quoted
  passages checked by me. A research sub-agent found these documents; I re-read every quote used
  here.

All are added to SOURCES.md.

### 10.2 Expectations and results

| ID | Check (expectation fixed before the run) | Result | Measured |
|---|---|---|---|
| RC-R1 | Johnson's a, b equal the momentum-matching solution (own derivation) to 1e-15 and round to 0.373/0.991; crate `axial_inflow_ratio` = own `johnson_g` to 1e-14 on [−6, 3] | **pass** | a = 0.3726779962499649 both ways; b differs by 1 ulp; max \|ΔG\| 1.08e-16 |
| RC-R2/R3 | Crate `operating_point` vs own reference, 5457 points over 3 × 4 × 3 rotors and λ_c ∈ [+0.1, −0.5]: C_T and λ to 1e-10; regime labels; momentum identity per branch to 1e-12; windmill flow upward at disk and far wake; VRS and turbulent wake flagged, windmill brake not | **pass** | ΔC_T 4.91e-14; Δλ 2.97e-14; momentum 6.81e-14; regimes [normal 657, VRS 457, turbulent wake 1560, windmill 2783] |
| RC-R4 | Continuity at x = −1 and −2 (points built exactly on the boundary; λ_c × (1 ± 1e-8)): ΔC_T/C_T ≤ 1e-6 | **pass** | ≤ 3.4e-9 at x = −1; ≤ 2.0e-8 at x = −2 |
| RC-R5 | Uniqueness: f(C_T) strictly increasing on a 4000-point log grid with exactly one sign change, for 300 random (σa, θe, λ_c); crate root inside the bracketing cell | **pass** | all 300 |
| RC-R6 | Extreme and boundary-hugging inputs (chord 1e-5…3, θ0 1e-8…0.6, λ_c −1e3…5, ±1 ulp around x = −1, −2): finite; BET residual ≤ 1e-12 × summed-term scale; vs reference ≤ 1e-9 | **pass** (after scale correction, 10.8) | max 5.27e-16 |
| RC-R7 | Thrust non-increasing in V_c (−60…0 m/s) at fixed collective | **pass** | — |
| RC-R8 | Implementer's claim of 49.8 kN at −6 v_h,hover (to 0.1 %); then flagged unless 6C_T/σ ≤ 1.7 ([MCCROSKEY1987]) | claim **reproduced**; **FAIL: defect R1** | T = 49840.6 N, x = −2.100 (windmill brake), C_T/σ = 0.3014, 6C_T/σ = 1.808, α_75 = 16.68°, **not flagged** |
| RC-R8b | (informative) Windmill brake reachable with attached flow at low collective | **pass** | θ0 = 0.11: windmill brake at V_c = −17.4 m/s with 6C_T/σ = 0.528, α_75 = 4.73° |
| RC-R9 | Edgewise flight μ ≤ mu_max (unflagged): axial-only thrust within 10 % of BET + Glauert momentum ([JOHNSON2004] p. 2; 10 % ≈ Johnson's κ = 1.10–1.15), or flagged | **FAIL: defect R2** (pre-existing) | μ = 0.02: −5.4 %; μ = 0.05 (V_x/v_h = 1.33): **−21.7 %**, unflagged |
| RC-R10 | Thrust continuous in collective across θe = 0 in descent (a unique positive-thrust solution exists while θe − λ_c/2 > 0) | **FAIL: defect R3** (pre-existing, flagged) | λ_c = −0.04: T = 2125.0 N at θe = +1e-6 and 0 N (flagged) at −1e-6; own-law solution 2124.8 N |
| RC-A1 | `actuator_exact` vs own piecewise solution to 1e-15; flow property φ(s₁+s₂) = φ(s₂)∘φ(s₁) (splits across the slew → linear switch) to 1e-14; fine RK4 (h = τ/4000) to 1e-10 | **pass** | 1.11e-16; 1.11e-16; 5.55e-14 |
| RC-A2 | `simulate_with` act_elevator vs own piecewise solution, dt/τ = 2, switches inside steps: 1e-14 | **pass** | 2.78e-17 |
| RC-A3 | Coupling: rigid states vs own full-state RK4 oracle (h = dt/64). Lag only: observed order in [3.7, 4.3] | **pass** | errors 2.12e-5, 1.51e-6, 9.96e-8; orders **3.81, 3.93** |
| RC-A3b | Coupling with rate limits: e·h⁻³ bounded, max/min ≤ 2.5 over dt = 1/32…1/256 (criterion corrected, 10.8) | **pass** | e/h³ = 3.45, 2.31, 3.67, 2.40 (max/min 1.59) |
| RC-A4 | A run stable at t = 0 that leaves the RK4 stability region later (dive, roll subsidence ∝ V) must be refused, flagged or fail | **FAIL: defect R4** | dt = 0.025 accepted; t_end = 6 s returns **Ok** with p_end = −2.07 rad/s vs 2.2e-6 (Dopri5); only `control_rate_limit` (0x400) set; t_end = 8–10 s likewise Ok and unflagged with \|Δp\| up to 4.5 rad/s; at 11 s (V = 574 m/s) it is flagged only indirectly, through α/Mach/rate clamps (0xc05) |
| RC-A4b | (mitigation) A requested numerical error estimate exposes it | **pass** | estimate 2.46 vs true 2.31 rad/s |
| RC-C1 | Normal flight unchanged by the clamp: bit-identical telemetry with default vs 1e12; flag never set; rates < 0.25 | **pass** | doublet: max \|p̂\| 0.0070; full-aileron roll + pull: \|p̂\| 0.119, \|r̂\| 0.059, \|q̂\| 0.0068, \|α̇̂\| 0.0035; identical |
| RC-C2 | \|F_aero\| ≤ q̄S·C_max (own bound C_max = 4.636) at V = 1…1.001e-3 m/s; cutoff jump ≤ ½ρV_MIN²S·C_max | **pass** | max \|F\|/(q̄S C_max) = 0.422; jump ≤ 3.5e-6 N (bound 4.2e-5 N); the unclamped model gives 109 N at V = 1e-3 |
| RC-C3 | Contract: field optional (default 0.5); explicit value used; 0 and negative rejected | **pass** | a misspelt key (`nondim_rate_mx`) is silently ignored (observation O9) |
| RC-E1 | T-RHS at 1e-10 on 900 random states including low-airspeed clamp states and axial rotor flows over all regimes; crate flag = reference clamp detection; ≥ 20 cases per regime and clamped | **pass** | 6.57e-16; α̇ 1.86e-14; clamp active in 330; regimes [27, 44, 152, 77] |
| RC-E2 | Implementer's claim that errors are "2–60× smaller" after the exact actuator advance: old/new ≥ 1.8 for w, q, p, θ, α, altitude (own old-scheme integrator, dt = 1/64) | **FAIL: defect R5** (report) | w 4.80, q 58.2, p 19.8, θ 5.73, α 4.81, **altitude 0.39** (larger after the change; the implementer's own table shows the same, 1.576e-7 → 3.656e-7) |
| RC-T1 | D4: guess for a fixed or default (non-free) control ignored (exact), with a warning; free + fixed and NaN guess are InvalidInput; free-control guess gives the same solution | **pass** | warning "initial guess 0.3 for 'rudder' ignored: the control is not free (held at 0)" |
| RC-T2 | O3 on a model with two level-flight equilibria (α = 0.18024 pre-stall, 0.39203 post-stall): each is found from a nearby seed without a warning, and both are equilibria (\|v̇\|/g, \|ω̇\| ≤ 1e-8); a failing requested seed that lands on the other branch says so | **pass** | requested 0.6 → α = 0.18024 from fallback 0.05, attempts 2, warning "converged from fallback α seed 0.05 rad … requested 0.6 rad; check that this is the intended equilibrium" |
| RC-T3 | O4 with lagged actuators: post-switch command at the switch sample; actuator state, forces, u, w, q, M, Fz, nz bit-identical to the run without the switch | **pass** | — |
| RC-T4 | O7: near-pure sideslip flagged `alpha_dot_singular` when α̇ terms exist, not flagged without them | **pass** | — |
| RC-PY1/2 | Python: D4 warning present in `raw`; `nondim_rate_clamped` = 1 << 11; old JSON without the field trims | **pass** | — |
| RC-PY3 | Python `TrimResult` exposes warnings, seed_attempts and initial_alpha_used | **xfail (strict): defect R6** | only in `.raw` |
| Regression | All original verifier tests, the implementer's tests, and `scripts/check.sh` (full) | **pass** | see 10.9 |

### 10.3 Defects found in the re-check

| ID | Severity | Location | Finding | Test |
|---|---|---|---|---|
| R1 | medium | `src/rotor.rs:437` (flag logic); `docs/modules/dynamics.md:292` | Blade stall is not flagged. The windmill-brake branch is unflagged, and at positive collective it returns thrust above any attainable lift: 49.8 kN at −6 v_h,hover is 8.2× the hover thrust, with mean c_l = 6C_T/σ = 1.81 above every NACA 0012 C_l,max in [MCCROSKEY1987] Fig. 13. `alpha_75` = 16.7° is reported but not flagged. Under AeroForge's accuracy policy a result outside the model's domain (linear lift, no stall) must be flagged `unvalidated` | `verify_recheck_rotor.rs::rc_r8_blade_stall_region_is_flagged` (`#[ignore = "defect R1 …"]`) |
| R2 | medium, **pre-existing** | `src/rotor.rs:417` and `:133` (`mu_max` default 0.1) | Edgewise speed is ignored in the inflow, and only μ > 0.1 is flagged. For the test rotor (v_h/ΩR = 0.038), μ = 0.05 means V_x/v_h = 1.33. There the axial-only thrust is 21.7 % below BET + Glauert momentum ([JOHNSON2004] p. 2), which is translational lift, and the sample is unflagged | `rc_r9_edgewise_inflow_error_is_flagged_below_mu_max` (`#[ignore = "defect R2 …"]`) |
| R3 | low, **pre-existing** (flagged) | `src/rotor.rs:418` | For θe ≤ 0 the thrust is set to 0 even in descent, where the BET + inflow law has a unique positive-thrust solution (the doc §6 argument needs only θe − λ_c/2 > 0). Thrust jumps from 2125 N to 0 as θ_75 crosses 0, which matters when lowering collective at autorotation entry. The sample is flagged, so the result is not silent | `rc_r10_thrust_continuous_in_collective_across_zero_pitch_in_descent` (`#[ignore = "defect R3 …"]`) |
| R4 | medium | `src/sim.rs:774` (check), `:864` (initial state only) | The fixed-step stability check uses the initial-state linearisation only. A run that becomes unstable later because speed builds up in a dive (roll subsidence ∝ V) returns `Ok` with wrong results and no flag: p = −2.07 rad/s against 2e-6 at 6 s. It is detectable only if the user requested `error_estimate` | `verify_recheck_actuator.rs::rc_a4_step_size_instability_entered_after_start_is_not_silent` (`#[ignore = "defect R4 …"]`) |
| R5 | low (report accuracy) | `validation/reports/dynamics.md:332` | "errors are 2–60× smaller" is false for altitude: the error is 2.6× **larger** (0.39×). The implementer's own table shows altitude estimate 1.576e-7 (db38a29) → 3.656e-7 (ce9ded2). The error estimate itself is unaffected | `verify_recheck_eom.rs::rc_e2_claimed_error_reduction_from_exact_actuators` (`#[ignore = "defect R5 …"]`) |
| R6 | low | `python/aeroforge/dynamics.py:92` | The D4/O3 notes (`warnings`, `seed_attempts`, `initial_alpha_used`) reach Python only through `TrimResult.raw`. A Python user never sees "guess ignored" or "converged from fallback seed" | `tests/verify_dynamics_recheck_bindings.py::test_rc_py3_trim_notes_are_typed_fields` (`xfail(strict=True)`) |
| R7 | medium (process); **fixed by the re-check verifier** | `pyproject.toml` | pytest's default pattern (`test_*.py`) did not collect `tests/verify_*.py`. The first verifier's 19 Python tests had therefore **never run in `scripts/check.sh`**: `--collect-only` found 0. Added `python_files = ["test_*.py", "verify_*.py"]`. This is a trivial config fix and changes no implementation code. All 19 pass, plus the 3 new ones | — |

**For the maintainer.** The project's internal rules require an entry in the maintainers' internal progress log
(not in the repository) for every ignored or xfail test. The verifier does not edit that log, so entries are needed for R1–R6.

### 10.4 Per-item verdicts

**D1, rotor descent: the fix is correct.**
- The inflow law matches Johnson's printed model and momentum branches exactly. Its coefficients
  re-derive to 1 ulp.
- The solution is unique, continuous at x = −1 and −2, and robust at extreme inputs.
- The crate matches my independent C_T-bisection reference to 5e-14 over all regimes.
- The proof in module doc §6 checks: on each branch G − xG' equals `1/√(x²/4+1)`, `−2ax³` and
  `1/√(x²/4−1)` respectively. R(0+) = −(σa/2)(θe − λ_c/2) < 0.
- Open: R1 (stall unflagged) and the pre-existing R2 and R3.

**D2, actuators: the fix is correct.**
- The exact solution and its switching inside a step are exact to rounding.
- Forces are evaluated with mid-step actuator positions: the rigid body keeps order 4 with lags,
  and the error is O(h³) only at the C¹ kink of a rate-limit switch.
- The stability check is correct at t = 0 but not sufficient (R4). Recommendation: re-run the
  check on the Jacobian every N steps, or monitor |R(dt·λ)| along the trajectory and flag; at
  minimum, flag runs whose dt is within a factor 2 of the initial stability limit.

**D3, rate clamp: the fix is correct and backward compatible in schema.**
- Normal flight is bit-identical with and without the clamp.
- The force is bounded by q̄S·C_max, so it vanishes as V², and the cutoff jump is bounded.
- Results change only for old tables evaluated at |rate| > 0.5, which are now clamped and flagged.
- The contract id `aeroforge.aero_table/1` was kept, which is acceptable because the field is
  optional.

**D4: the fix is correct** (RC-T1). R6 concerns the Python surface only.

**O-items:**

| Item | Verdict | Evidence |
|---|---|---|
| O1 | done | the report §5 now carries the verifier's explanation |
| O2 | done | the check is labelled informative |
| O3 | passes | the fallback is never silent. With two equilibria, a branch change through a fallback seed carries a warning naming both seeds. The solver does not enumerate equilibria and stops at the first converged seed, so "different seeds, different solutions" cannot arise within one call. The warning would be more useful if it also stated \|α − requested seed\| |
| O4 | passes | including with lagged actuators |
| O5 | done | `linear.rs:645` |
| O6 | done | module doc §8.3 |
| O7 | passes | — |

**New observations (no defect):**
- **O8.** In the crate's climb/hover closed form, C_T = (σa/2)(θe − λ/2) cancels catastrophically
  at tiny collective: about 9 digits are lost at θ0 = 1e-8 rad, where T = 2e-10 N. This has no
  practical effect. Evaluating C_T = 2λ_iλ instead would avoid the cancellation.
- **O9.** `validity` accepts unknown keys, so a misspelt `nondim_rate_max` silently gives the
  default 0.5.
- **O10.** With several aero elements, the smallest α̇ bound applies to all of them. This is
  documented and is the conservative choice.

### 10.5 Recommendations

**Blade stall (R1).** Based on AeroForge's accuracy policy (flag results outside any validated domain) and on what the model represents:

- **Do not flag the windmill-brake regime as such.** Johnson p. 2 states that momentum theory is
  valid there. RC-R8b shows it can be entered with attached flow (mean c_l 0.53 at low
  collective).
- **Do flag outputs whose blade loading leaves the linear-lift domain.** The model is linear-lift
  BET: the T&θ inflow method in [JOHNSON2004] p. 3 explicitly "depends on the assumptions of no
  stall and constant lift-curve slope".
  - Add an optional `cl_max` (or `alpha_stall`) to `RotorSpec`.
  - Flag `rotor_validity`, i.e. `unvalidated`, when the mean blade lift coefficient
    6C_T/σ exceeds it. Optionally also flag when the 0.75R section c_l = a·α_75 exceeds it, or
    when |λ|/0.75 leaves the small-angle range.
  - Without a producer value, use **1.7**. That is the highest NACA 0012 C_l,max in
    [MCCROSKEY1987] Fig. 13 (Re up to 2·10⁷, M < 0.25), so it flags only states no conventional
    section can reach.
  - Producers should supply the section- and Mach-specific value, which is lower at rotor Mach
    numbers.
- **The 49.8 kN is not physically meaningful.** It comes from extrapolating linear lift to
  c̄_l = 1.81. Real blades stall, so thrust saturates or drops.

**Edgewise flight (R2).** Flag when V_edge > k·v_h rather than on μ alone, or implement Glauert's
forward-flight momentum, which the module already cites, in place of the axial law.

**Rate clamp (D3).**
- No public source gives a validity limit for linear damping derivatives in nondimensional rate.
  The value 0.5 is therefore not sourceable.
- The sourced evidence:
  - Linear damping derivatives are measured by forced oscillation at |p̂| ≤ 0.113 (transport) and
    ≤ 0.238 (fighter) [BRANDON2004], and at |r̂| ≤ 0.133 [HOE-FASER-FO].
  - Flight values are pb/2V ≥ 0.07 for satisfactory roll [NACA-R755] and up to 0.22 for a small
    UAV [HOE-FASER-FO].
  - Rotary-balance tests go to ±0.5 because the data become nonlinear there at high α
    [DENHAM-FASER-RB].
- Under the accuracy policy an unsourced default is acceptable only as documented and flagged. The implementer
  did document it. However, the flag should fire where the linear data stop being measured, not
  at 2× that.
- **Recommendation: default `nondim_rate_max` = 0.25**, justified as just above the largest
  forced-oscillation \|p̂\| (0.238) in [BRANDON2004]. Producers should set it from their own data.
  RC-C1 shows normal manoeuvres stay below it: a full-aileron roll reaches \|p̂\| = 0.119.
- If a separate numerical safeguard is wanted for D3, keep 0.5 as the clamp and 0.25 as the
  flag threshold.

### 10.6 Regression evidence

- **Original verifier tests** (`verify_eom`, `verify_elements`, `verify_trim`,
  `verify_integration`) and the implementer's `verification_fixes.rs`: all pass with the
  re-check verifier's reference. T-RHS: 7.0e-16, with α̇ at 1.1e-15.
- **Navion:** the original verifier tests T-NAV-DIM/PUB/IMPL/REP are now actually collected and
  pass. Eigenvalues match the verifier's own implementation to 6.9e-12, so the modes are unchanged.
- **RK4 error-estimate table:**
  - true/estimate stays within the gate's [0.5, 2] check. The implementer's table reports 0.990–1.000, which I did not re-measure;
  - the claimed reductions are reproduced for w, q, p, θ and α (4.8–58×);
  - the claim is false for altitude (R5).
- **Full gate:** `scripts/check.sh` (full, not `--fast`) passed; see 10.9.

### 10.7 Recommended status per component

| Component | Recommended status |
|---|---|
| Rigid-body EOM, kinematics, inertia, gyroscopic term | **numerically verified** (unchanged; RC-E1) |
| α̇ implicit solve, including the clamped fixed point | **numerically verified** (RC-E1: 330 clamped states) |
| Aero table and derivative elements, including the rate clamp and the low-speed bound | **numerically verified** (D3 closed). Recommend default 0.25 (10.5) |
| Rotor BEMT, hover and climb, μ = 0 | **numerically verified** |
| Rotor BEMT, axial descent inflow law (D1) | **numerically verified** as an implementation of Johnson's baseline model and momentum theory |
| Rotor element as a whole | **implemented**, until R1 (stall flag) and R2 (edgewise flag) are fixed. Not benchmark validated in any regime |
| Actuators (exact lag and rate limit) | **numerically verified** (D2 closed) |
| Simulation and fixed-step stability guard | **numerically verified** for the integrators. The guard is partial (R4, open) |
| Trim (D4, O3) | **numerically verified** |
| Python bindings | **numerically verified**. R6 (low) is open |
| Linearisation and Navion | unchanged: **numerically verified**, and benchmark validated against published model results |

### 10.8 Corrections made by the re-check verifier after a first run

Each correction is also recorded in the header of its test.

1. **RC-R6:** the BET residual and the reference comparison were scaled by C_T or T. At
   θ0 = 1e-8 those quantities are 8e6× smaller than the terms they are the difference of. The
   scale is now the summed-term magnitude, as in T-RHS. The bounds 1e-12 and 1e-9 are unchanged.
   The crate matched the reference to 1e-16 in C_T there.
2. **RC-A3:** the first switch times (multiples of 0.04 s) were not on every floating-point
   grid, which shifted the zero-order hold by one step. This was a test-design error. The test
   now uses binary step sizes and switch times; expectations are unchanged.
3. **RC-A3b:** the pairwise observed order (3.58, 2.33) is not a robust measure for an O(h³)
   kink whose position inside the step moves with dt. The criterion is replaced by "e·h⁻³
   bounded, max/min ≤ 2.5". A first- or second-order coupling error would grow it 64× or 8×.
4. **RC-E1:** the first sampling gave 17 windmill-brake cases, below my own coverage minimum of
   20. The sampled range was widened and the case count raised to 900. The tolerance is
   unchanged.
5. **RC-R2 and RC-R4 setup:** the first sweep included climb points with θe − λ_c/2 ≤ 0, where
   the documented thrust is 0. Boundary points at x = −2 with θe ≤ 0 led to finding R3. These
   points are now handled separately.
6. **RC-T1:** fixing the rudder at 0.01 in a wings-level trim is infeasible, so it now uses 0.0.

### 10.9 Files added or changed by the re-check verifier

- **Added:**
  - `crates/aeroforge-dynamics/tests/verify_recheck_rotor.rs`
  - `crates/aeroforge-dynamics/tests/verify_recheck_actuator.rs`
  - `crates/aeroforge-dynamics/tests/verify_recheck_aero.rs`
  - `crates/aeroforge-dynamics/tests/verify_recheck_eom.rs`
  - `crates/aeroforge-dynamics/tests/verify_recheck_trim.rs`
  - `tests/verify_dynamics_recheck_bindings.py`
- **Changed:**
  - `crates/aeroforge-dynamics/tests/verify_ref/mod.rs`: own descent branch and rate clamp;
    the implementer's extension was removed;
  - `pyproject.toml`: R7;
  - `SOURCES.md`: [JOHNSON2004] re-verification; [MCCROSKEY1987], [BRANDON2004],
    [HOE-FASER-FO], [DENHAM-FASER-RB] and [NACA-R755] added;
  - this section.
- **Not changed:** no implementation code.

**Full gate:** `scripts/check.sh` (full) passed on this branch (exit 0; `All checks passed.`): fmt, clippy `-D warnings`, all cargo tests (re-check defect tests ignored), pytest 80 passed + 1 xfailed (before R7 the verifier's 19 Python tests were not collected), ruff, licences, notices, pip-audit.

**Merge recommendation.**
- The D1–D4 fixes and O1–O7 are verified correct, with no regressions.
- Merging `feat/dynamics` is acceptable, provided that:
  1. R1, R2, R4, R5 and R6 are recorded in the maintainers' internal progress log (not in the repository) with their ignored or xfail tests;
  2. the rotor element is labelled **implemented**, not numerically verified as a whole, until
     R1 and R2 are fixed;
  3. the R7 collection fix is merged with it, so the verifier's Python tests run in the gate.
- R1 and R2 should be fixed before the rotor element is used for any VTOL, multirotor or
  helicopter analysis that reports results to users.

## 11. Implementer resolution of §10 (added by the implementer, not by a verifier)

This section answers §10 finding by finding. Physics was changed where a sourced model exists.
Where none exists, the output is flagged. Tolerances in new tests were set before the first run;
the two corrections made after the first run are listed in 11.4.

Outputs of unchanged models and inputs change, so `aeroforge_dynamics::PHYSICS_REVISION` was
introduced at **2**. It is exposed in Python as `aeroforge.dynamics.PHYSICS_REVISION`.
Revision 1 is the state verified in §10. No input schema id changed: the new fields `cl_max`
and `nondim_rate_validated` are optional with defaults, and older files load unchanged.

### 11.1 Per finding

**R1, blade stall: fixed as recommended in 10.5.**
- `RotorSpec.cl_max` is optional. The default is 1.7 (`rotor::DEFAULT_CL_MAX`), from
  [MCCROSKEY1987] Fig. 13, which I read from the page image (upper curve ≈ 1.72, highest point
  ≈ 1.69). Non-finite or non-positive values are rejected.
- `RotorState` reports `cl_mean`, the mean blade lift coefficient 6C_T/(σ(1 + 1.5μ²)); at μ = 0
  this is the 6C_T/σ of §10. It also reports `stall`.
- `rotor_validity` (`unvalidated`) is set when `cl_mean > cl_max` or a·|α_75| > cl_max.
- The windmill-brake regime is **not** flagged as such ([JOHNSON2004] p. 3, momentum valid).
- Evidence:
  - RC-R8 passes: −6 v_h gives c̄_l = 1.808 and is flagged.
  - RC-R8b passes: windmill brake at c̄_l = 0.528 is not flagged.
  - `rotor_edgewise::e7`: 242 attached / 58 flagged at 1.7, and 191 / 109 at 1.2; serde round
    trip and rejection.
- Thrust is still linear-lift. Post-stall thrust is not modelled, and the flag is the only
  safeguard there.

**R2, edgewise inflow: fixed by implementing forward-flight momentum (Glauert), continuously in μ.**
- Blade-element thrust with edgewise flow (uniform inflow, no flapping):
  C_T = (σa/2)(θe − λ/2) with θe = θ0/3·(1 + 1.5μ²) + θ_tw/4·(1 + μ²). This is the standard
  ψ-averaged BET result. It was re-derived in module doc §6 and checked against the 3-point ×
  8-point quadrature in `verify_ref::bet_ff_quadrature`.
- Inflow uses Glauert's relation v = v_h²/√(V_x² + (V_z + v)²) ([JOHNSON2004] printed p. 3) in
  the normal-working and windmill-brake states. Johnson's simpler baseline model
  `V_z + v = V_z(aV_z² − b + cV_x²)` for 1.5V_x² + (2V_z + 3)² < 1 (p. 14, c = 0.598) covers the
  rest. In between, outside the ellipse with −2 < V_z < −1.5, the momentum root is used, as in
  the axial law.
- At V_x = 0 every branch reduces exactly to the twice-verified axial law: RC-R1 to RC-R7 are
  unchanged and pass.
- Uniqueness: the momentum root on the normal branch is unique for V_x ≥ y* v_h
  (y* = √(2/(3√3))). Below that, the turning points are computed and the branch is chosen as in
  Johnson (largest root for x > −1.5, smallest otherwise). The thrust solve is a bracketed
  Illinois iteration with a bisection safeguard. Its fast path is Newton on a strictly
  monotone residual, valid whenever λ_c ≥ 0 or 3μ² ≥ λ_c².
- **Where no valid model exists, the result is flagged:**
  - vortex ring (V_c < 0 with −2 ≤ V_z/v_h and V_x < 0.95 v_h, [JOHNSON2004] Table 4 V_xM);
  - μ > `mu_max`;
  - stall;
  - a solution that lands on Johnson's own jump at the ellipse edge (`root_on_law_jump`). The
    jump is at most 0.0625 v_h and is inherent in the printed model ("small jumps at transitions
    for V_x > 0"); measured in E3.
- Evidence:
  - RC-R9 passes. Its own Glauert reference agrees with the crate to the printed digits at
    μ = 0.02, 0.05 and 0.09. The test's "axial-only" label now refers to the crate output.
  - `rotor_edgewise` E1–E9 (report §6 table): inflow vs reference 4.87e-15 on 271 201 points;
    operating point vs reference 2.03e-13 on 7085 samples over all four regimes; continuity in
    μ 2.9e-15.
  - Translational lift: 6106.6 N at hover → 9982.6 N at μ = 0.1, same collective.
- **The reference is implementer-written and must be re-checked.** `verify_ref::ff_momentum_roots`,
  `johnson_g_ff`, `bet_ff_quadrature` and `bemt_ff` were added to the verifier's reference
  module by the implementer, marked as such in a header comment. They use a different method
  from the crate:
  - the momentum roots come from the quartic's critical points (−3x ± √(x² − 8y²))/4 plus
    bisection, not Newton;
  - the BET is by numerical quadrature, not closed form;
  - the outer solve is bisection on C_T, not on λ.
  They were not written independently of the crate's design, so the next verifier should
  re-derive or replace them.
- Not modelled: Johnson's continuous Table 3 baseline model (it would change the verified axial
  law and his own tests), flapping, H-force, inflow skew, the μ² profile-power terms, reverse
  flow and ground effect. These are documented in module doc §13.

**R3, thrust at θe ≤ 0 in descent: fixed.**
- The positive-thrust solution exists if and only if θe − λ_c/2 > 0. This is proved in module
  doc §6 and tested in E9: the residual at λ = 0⁺ is −(σa/2)(θe − λ_c/2), and it grows without
  bound.
- The old `θe ≤ 0` cut-off was not physical. It is replaced by that condition, and below it the
  thrust is zero and flagged (no negative-thrust state is modelled).
- Hover v_h for the flags uses θe at V = 0. When that is ≤ 0, v_h = 0 and the sample is flagged.
- Evidence:
  - RC-R10 passes: 2125.0 N → 2124.8 N across θe = 0.
  - E8: relative jumps ≤ 4e-4 per 1e-6 rad.
- `verify_ref::bemt` was changed accordingly. It had the same cut-off, `te <= 0.0 ||`, which was
  removed; marked R3 in the code.

**R4, instability entered after the start: fixed by an along-trajectory monitor that errors.**
- Fixed-step runs re-linearise:
  - every 64 steps;
  - or after ≥ 8 steps if the speed changed by > 5 % or the altitude by > 500 m.
- The monitor holds ln|R(dt·λ)| of the worst decaying mode and accumulates its positive part.
  Above ln 2 the run fails with `DynamicsError::Simulation`, naming the time, mode, |R| and the
  largest stable dt. An error was chosen over a flag, consistent with the existing initial-state
  check.
- Evidence:
  - RC-A4 passes. Every t_end ≥ 4 s is refused at t = 3.925 s, with V = 60.5 m/s,
    λ = −112.1 s⁻¹ and |R| = 1.026, and "use dt ≤ 2.4846e-2 s".
  - RC-A4b: see 11.3.
  - `rates_and_stability_monitor::f5`: the run to 2.925 s is accepted and matches Dopri5 within
    3.6e-4 rad/s; dt = 0.0125 runs to the end within 6.4e-6.
- Eigenvalues now use a bounded Schur iteration. nalgebra's `complex_eigenvalues` hung, at 100 %
  CPU, on a torque-free Jacobian in `rigid_body.rs` once the monitor started re-linearising.
- Limitation: the eigenvalues are frozen between re-linearisations, so instability entered and
  left within fewer than 8 steps is missed. The Richardson error estimate remains the backstop.

**R5, the "2–60× smaller" claim: withdrawn and replaced.**
- Report §7 now gives the per-state table, altitude included. The estimate before → after, and
  the true ratio of errors:

  | State | Before | After | True ratio |
  |---|---|---|---|
  | w | 1.593e-5 | 3.154e-6 | 5.0 |
  | q | 6.633e-6 | 1.077e-7 | 61 |
  | p | 6.691e-6 | 3.393e-7 | 19.7 |
  | θ | 3.398e-7 | 5.576e-8 | 6.0 |
  | α | 3.186e-7 | 6.297e-8 | 5.0 |
  | **altitude** | 1.576e-7 | 3.656e-7 | **0.43, i.e. 2.4× larger** |

  It also gives RC-E2's own ratios (4.80 / 58.2 / 19.8 / 5.73 / 4.81 / 0.39).
- Why the altitude error grew was not investigated. RC-E2 still asserts the false claim; it
  stays `#[ignore]` with its reason updated to "R5 resolved by withdrawing the claim … fails by
  design; kept as evidence". **It needs an entry in the maintainers' internal progress log (not in the repository)** (maintainer).

**R6, trim notes in Python: fixed.**
- `TrimResult` has typed `warnings: list[str]`, `seed_attempts: int` and
  `initial_alpha_used: float`.
- `test_rc_py3_trim_notes_are_typed_fields` passes, and its strict xfail was removed.
- `tests/test_dynamics_recheck_resolution.py` checks that the fields equal `raw`.

**R7:** already fixed by the verifier. Not touched.

**Rate clamp (10.5): fixed as recommended.**
- The new `validity.nondim_rate_validated` (default 0.25, `aero::DEFAULT_NONDIM_RATE_VALIDATED`)
  sets the new flag `nondim_rate_unvalidated` (bit 12, marking the result `unvalidated`). It applies when
  |p̂|, |q̂| or |r̂| exceeds the limit, and when |α̇̂| exceeds it (checked in the α̇ solve).
  Values are unchanged.
- Sources: [BRANDON2004] Table 2 and [HOE-FASER-FO].
- `nondim_rate_max` = 0.5 is kept as the D3 clamp and documented as an unsourced numerical
  safeguard.
- Evidence (`rates_and_stability_monitor`):
  - f1: p̂ 0.2 → no flag; 0.3 → UNVALIDATED only, with forces bit-identical to the unflagged
    evaluation; 0.6 → both flags.
  - f2: α̇̂ flag (184 within / 17 above).
  - f3: contract field and rejection of ≤ 0.
  - f4: a GA doublet raises no rate flags.

**Error-estimate ratios (10.6: "not re-measured").** I re-measured them on this branch:
true/estimate lies in **0.990–1.000 for all 20 channels**, the same as before. Examples: p 0.990,
pN 0.993, q1 0.994, φ 0.994, w 0.998, altitude 1.000.

**Observations.** O8 (C_T cancellation at tiny collective) and O9 (unknown `validity` keys
accepted) were not addressed. O10 is unchanged and documented.

### 11.2 Verifier tests changed by the implementer, and why
- `verify_recheck_rotor.rs`:
  - `cl_max: None` added to the struct literal.
  - `#[ignore]` removed from RC-R8, RC-R9 and RC-R10, which pass.
  - RC-R2/R3: the expected flag was extended from `x ≥ −2` to `x ≥ −2 || stall`. The stall value
    is computed from the reference solution itself: c_l = 6C_T,ref/σ and
    a·|θ0 + 0.75θ_tw − λ_ref/0.75| against 1.7, with a 1e-9 band at the threshold excluded. This
    is the R1 flag the verifier asked for. The thrust comparison is unchanged.
- `verify_recheck_actuator.rs`:
  - `#[ignore]` removed from RC-A4, which passes.
  - RC-A4b asserted that the user-requested error estimate exposes the late instability. With
    R4 the run now returns `Err` before that, so `Err` is accepted as "instability exposed";
    otherwise the original assertion applies unchanged.
- `verify_recheck_eom.rs`: RC-E2 is still ignored, with the reason text updated (R5).
- `verify_elements.rs`: `cl_max: None`.
- `verify_ref/mod.rs`: R3 cut-off removed; `ref_rhs` passes the edgewise speed; forward-flight
  reference added (R2, see above).
- `tests/verify_dynamics_recheck_bindings.py`: strict xfail removed from RC-PY3.

No tolerance in a verifier test was loosened.

### 11.3 Tests added
- `crates/aeroforge-dynamics/tests/rotor_edgewise.rs` (E1–E9)
- `crates/aeroforge-dynamics/tests/rates_and_stability_monitor.rs` (F1–F5)
- `tests/test_dynamics_recheck_resolution.py`
- `verification_fixes.rs` D1 test extended with the stall flag.

### 11.4 Corrections to my own test expectations after the first run
- E3, at y = 0: the continuity bound was 1e-6 for a 1e-9 step. That ignores the square-root
  singularity of the windmill-brake root at x = −2, where G' is unbounded. The bound is now
  10h + √(2h), the one RC-R1 uses for the same check. This was a test-design error, not a model
  change.
- F5: the pre-refusal run was expected to match Dopri5 to 1e-6. At dt·λ ≈ −2.5 RK4 is stable but
  not accurate for the fast roll mode, so the bound became 1e-2. Measured: 3.64e-4. The
  accuracy claim is carried by the dt = 0.0125 run (6.35e-6).

### 11.5 Open items for the maintainer
- The maintainers' internal progress log (not in the repository): RC-E2 is still `#[ignore]` (R5, kept as evidence). R1–R4 and R6 no longer have
  ignored or xfail tests.
- Not modelled: post-stall rotor thrust, negative thrust, Johnson's Table 3 VRS model,
  flapping, H-force and μ² power terms.
- O8 and O9 are open.
- The forward-flight reference in `verify_ref` is implementer-written and should be re-checked
  independently.

## 12. Round-3 re-check (third independent verifier)

- **Verifier:** a review agent that is neither the implementer nor either earlier verifier. It
  did not reuse the implementer's numbers or the implementer-written forward-flight reference
  (`verify_ref::ff_momentum_roots`, `johnson_g_ff`, `bet_ff_quadrature`, `bemt_ff`).
- **Date:** 2026-12-10.
- **Branch:** `verify/dynamics-r3`, created from `origin/feat/dynamics` at 129986c (the fix
  commit under review).
- **Environment:** fresh worktree, no copied `target/` or `.venv`; `uv sync --all-extras
  --all-groups`; macOS arm64.
- **Rule followed:** §12.1 (expectations and tolerances) was written and committed to this file
  before any new test was run against the crate. Corrections after a first run are listed in
  §12.8.

### 12.1 Expectations and tolerances (written before running)

Sources were read by this verifier (§12.2) before the expectations were fixed. Probe values
below that come from this verifier's own Python exploration of its *own* reference (not of the
crate) are marked "(own exploration)".

**R2, forward-flight inflow (`tests/verify_r3_rotor.rs`)**

| ID | Check | Expectation / tolerance |
|---|---|---|
| R3-A1 | Johnson's coefficients from the source; c re-derived by solving Glauert's relation at V_x = 1, V_z = −1.5 with own bisection | a = √5/6, b = (4√5−3)/6 to 1e-15; own c rounds to the printed 0.598 (\|c − 0.598\| ≤ 5e-4); `VRS_BASELINE_C` = 0.598, `VRS_EDGEWISE_LIMIT` = 0.95 = V_xM (Table 4) |
| R3-A2 | Blade-element thrust vs the source: Johnson p. 3, rigid rotor, `3/2(B²−r_c²)λ = −6C_T/(σa) + θ75(B³−r_c³)(1 + 3/2 μ²)` with B = 1, r_c = 0 | untwisted blade: crate (C_T, λ) satisfies it to 1e-12 relative; twisted blade: the crate is the exact linear-twist integral, so it must differ from the θ75 form by exactly σa·θ_tw·μ²/16 (own derivation) to 1e-12; crate closed form = own exact (r, ψ) quadrature to 1e-13 |
| R3-A3 | Operating point vs own reference: own G(x, y) (momentum roots by dense scan + bisection of Glauert's relation, branch by Johnson's construction, cubic inside the ellipse) and own outer solve (scan of the consistency residual in λ for **all** roots, then bisection) | relative ΔT ≤ 1e-9 wherever own reference has exactly one root and the crate does not report `root_on_law_jump`; ≥ 1 sample per regime; quadcopter rotor (R = 0.12 m, 2 blades) and helicopter-size rotor; μ ∈ [0, 0.3], λ_c ∈ [−0.5, 0.15] |
| R3-A4 | Uniqueness | every sample whose own scan finds more than one consistent λ or a sign change across a law jump is flagged `invalid`; unflagged samples have exactly one root |
| R3-A5 | Continuity: (i) at the solver switch 3μ² = λ_c² (fast path ↔ bracketed path); (ii) across μ = mu_max (flag only); (iii) μ → 0 at generic points and exactly at x = −1, −2; (iv) V_c sweeps through VRS into windmill at V_x/v_h,hover ∈ {0, 0.3, 0.6, 0.9, 1.2} | (i), (ii): \|ΔT\|/T ≤ 1e-9; (iii): \|ΔC_T\|/C_T → 0 as μ → 0 (≤ 1e-6 at μ = 1e-9; monotone decrease over μ = 1e-3 … 1e-9); (iv): thrust continuous (relative step change ≤ 1e-3 for a 1e-5·v_h step) except at the ellipse edge, and every such jump is inside the flagged range |
| R3-A6 | Own maximum jump of G on the ellipse edge | (own exploration: 0.0625 at (−1.937, 0.398)); crate's printed claim 0.0625 at (−1.94, 0.40) agrees to 1e-3 |
| R3-A7 | Windmill and normal branches exist at the ellipse edges (own turning points by golden-section search on x(u)) | left edge ≤ local max of x(u), right edge ≥ local min, for all y ∈ (0, 0.8165) |
| R3-A8 | Quadcopter regimes on the academic quad rotor: hover; forward flight with disk tilt, μ = 0.05 … 0.3; vertical descent 0 … 3 v_h | hover thrust = own reference to 1e-12; forward flight: own reference to 1e-9, thrust increases with μ at fixed Ω and tilt (translational lift), flagged iff μ > 0.1 or stall; descent: flagged from x = 0⁻ to x = −2, windmill unflagged unless stall |
| R3-A9 | Public test data | attempt a comparison with NASA multicopter tests [RUSSELL2016]; done only if the data needed (blade geometry and tabulated rotor loads) are available |

**R1, blade stall flag**

| ID | Check | Expectation |
|---|---|---|
| R3-B1 | McCroskey 1987 Fig. 13 read by this verifier | upper curve ≈ 1.7 at Re ≈ 10⁷ – 2·10⁷; 1.7 is a fair upper bound |
| R3-B2 | `cl_mean` and `alpha_75` vs own formulas from own reference solution; `stall` = (c̄_l > cl_max) ∨ (a\|α_75\| > cl_max) | exact outside a 1e-9 band; default `cl_max` = 1.7 when absent; values ≤ 0 or non-finite rejected |
| R3-B3 | Flag boundary in collective (bisection on θ0) | the flag switches where own c̄_l (or a\|α_75\|) crosses cl_max, to 1e-9 in θ0 |
| R3-B4 | Relevance for quadcopters (active scope) | report the section Reynolds number of the academic quad rotor and Fig. 13's C_l,max at the lowest plotted Re (observation, not asserted) |

**R3, thrust > 0 ⇔ θe − λ_c/2 > 0**

| ID | Check | Expectation |
|---|---|---|
| R3-C1 | Proof check (own, §12.4) plus the lemma it needs: λ_i > 0 on every piece of the law | λ_i/v_h > 0 on a grid x ∈ [−6, 3], y ∈ [0, 3] (cubic piece: also analytically) |
| R3-C2 | margin ≤ 0 ⇒ thrust 0 and flagged; margin > 0 ⇒ thrust > 0; own scan finds no consistent λ when margin ≤ 0 | exact (sign) |
| R3-C3 | C_T → 0 continuously as margin → 0⁺ | C_T ≤ (σa/2)·margin (own bound from λ > λ_c) |

**R4, stability monitor (`tests/verify_r3_monitor.rs`)**

| ID | Check | Expectation |
|---|---|---|
| R3-M1 | False positives in normal flight: GA 600 s doublet + 3-2-1-1 (RK4, dt 0.01); GA 30° bank turn 120 s; GA in 15 m/s constant wind; quad hover with rotor-speed doublets (RK4, dt 0.005 and 0.01); Euler and Heun at dt = 0.002 on GA (60 s) | all Ok |
| R3-M2 | Late slow instability (RC-A4 dive): the last run that is accepted (t_end = refusal time − dt), with an aileron pulse placed just before the refusal | Ok runs must agree with Dopri5 to \|Δp\| ≤ 1e-2 rad/s (RC-A4's "silently wrong" threshold), otherwise a false negative |
| R3-M3 | Instability caused by an airspeed change without an inertial-speed change (headwind gust step through a custom `Environment`) near the end of a run | refused or \|Δp\| ≤ 1e-2 rad/s vs Dopri5; expected to **fail**: the re-linearisation trigger uses inertial speed |
| R3-M4 | Reported dt bound: \|R(dt_b·λ)\| ≤ 1 < \|R(1.001·dt_b·λ)\| (public `stability_function`); a re-run at 0.999·dt_b | the bound is exact for the reported mode; the re-run is expected to be refused again later in a dive (the bound is local to the linearisation) |
| R3-M5 | Cost of the monitor (A/B: same commit with the monitor disabled in a scratch copy, interleaved runs of the existing bench and of the dive) | measured, not asserted |

**R5, R6, rate flag, revision, test changes**

| ID | Check | Expectation |
|---|---|---|
| R3-E1 | Per-state table (dt = 0.02, true error vs dt/32): own old-scheme full-state RK4 vs crate | old/new within ±10 % of the implementer's 5.0, 61, 19.7, 6.0, 5.0, 0.43 |
| R3-E2 | Why the altitude error grew: (a) order of the new altitude error (dt = 0.04, 0.02, 0.01); (b) signed decomposition e_old = e_new + d, d = actuator-integration contribution | (a) observed order in [3.6, 4.4] (a coupling defect would show ≤ 3); hypothesis (b): at the time of the largest new altitude error, d has the opposite sign (cancellation in the old scheme) |
| R3-P1 | Python `TrimResult.warnings/seed_attempts/initial_alpha_used` typed and equal to `raw` | pass |
| R3-P2 | `PHYSICS_REVISION` = 2 in Rust and Python; recorded in result provenance (telemetry `meta`) | exposed: pass; recorded: expected **fail** (no code writes it) |
| R3-P3 | Files without `cl_max` / `nondim_rate_validated` load, with the defaults | pass |
| R3-F1 | Rate flag: p̂, q̂, r̂, α̇̂ each at 0.25·(1 ± 1e-9); values bit-identical to an unbounded model below the clamp; default 0.25; ≤ 0 rejected | flag iff > 0.25 |
| R3-F2 | `nondim_rate_validated` > `nondim_rate_max` | either rejected, or a clamped sample is also flagged unvalidated |

### 12.2 Sources read by this verifier

All PDFs were downloaded from NTRS into fresh empty temporary directories and treated as
untrusted data (text extracted with PyMuPDF, scanned pages read as rendered images).

- [JOHNSON2004] W. Johnson, *Model for Vortex Ring State Influence on Rotorcraft Flight
  Dynamics*, NASA/TM-2005-213477 (NTRS 20060024029).
  - p. 3: Glauert's relation `v = v_h²/√(V_x² + (V_z + v)²)`. The rigid-rotor T&θ relation
    `3/2(B² − r_c²)λ = −6C_T/(σa) + θ75(B³ − r_c³)(1 + 3/2 μ²)` (flapping rotor: factors
    `1 − ½μ²` and `1 − μ² + 9/4 μ⁴`), and "This result depends on the assumptions of no stall
    and constant lift-curve slope".
  - p. 14: the baseline model `(V_z + v)/v_h = V_z(a V_z² − b + c V_x²)` inside
    `1.5V_x² + (2V_z + 3)² < 1`, with `a = √5/6 = 0.373` and `b = (4√5 − 3)/6 = 0.991`, and
    `c = 0.598` matched at `V_x = 1`, `V_z = −1.5`. It says there are "small jumps at the
    transitions … for V_x > 0". Table 4 gives `V_xM = 0.95` (VRS boundary closes) and
    `V_zD = −0.2`, `V_zN = −0.45`, `V_zX = −1.5`, `V_zE = −2.0`.
  - Every coefficient the crate uses is in the source. `VRS_BASELINE_C = 0.598` and
    `VRS_EDGEWISE_LIMIT = 0.95` are the printed values. My own solution of Glauert's relation
    at (1, −1.5) gives c = 0.598020 (R3-A1).
- [MCCROSKEY1987] W. J. McCroskey, *A Critical Assessment of Wind Tunnel Results for the NACA
  0012 Airfoil*, NASA TM-100019 (NTRS 19880002254), Fig. 13 (scan, read from the page image).
  - The upper curve reaches ≈ 1.72 at Re ≈ 2·10⁷, and the highest data point is ≈ 1.69, so
    1.7 is in the figure as its upper bound.
  - At the lowest plotted Re (2·10⁵), C_l,max ≈ 0.87–1.0 (my reading).
- [BRANDON2004] NTRS 20040110349, Table 2: maximum |p̂| per configuration is 0.018–0.113
  (transport) and 0.005–0.238 (fighter). The text says the variation between configurations
  is large. The default 0.25 is just above 0.238, as the crate's doc comment states.
- [HOE-FASER-FO] NTRS 20120014506, Table 3: forced-oscillation |p̂| from 0.01 to 0.098 and
  |r̂| from 0.01 to 0.133. Flight data reached p̂ ≈ ±0.1, some ±0.22. This is consistent with
  0.25.
- [RUSSELL2016] C. Russell et al., *Wind Tunnel and Hover Performance Test Results for
  Multicopter UAS Vehicles*, NASA/TM-2016-219071 (NTRS 20160007399).
  - Isolated-rotor forward-flight data are given only as plots and without blade geometry
    (chord, twist), so a quantitative comparison is not possible (R3-A9).

### 12.3 Results

Commands:
- `cargo test --release -p aeroforge-dynamics --test 'verify_r3_*' -- --include-ignored
  --nocapture`
- `uv run pytest -rxX tests/verify_dynamics_r3_bindings.py`

All values below are printed by those runs.

| ID | Result | Measured |
|---|---|---|
| R3-A1 | pass | a = 0.37267799625, b = 0.99071198500; own c = 0.598020; crate constants 0.598 and 0.95 |
| R3-A2 | pass | untwisted vs Johnson's T&θ 3.4e-16; twisted vs θ75 form − σaθ_twμ²/16: 9.6e-16; vs own (r, ψ) quadrature 9.5e-16 |
| R3-A3 | pass | 3996 unique-root samples, max relative ΔC_T **2.6e-11** (tol 1e-9). Regimes [normal, VRS-momentum, turbulent/cubic, windmill] = [593, 749, 693, 1961]. Own law vs brute-force scan: 3.9e-14 on 2730 points |
| R3-A4 | pass | 0 own multi-root samples; the 17 crate `root_on_law_jump` samples are exactly own jump crossings; 0 unflagged non-unique samples |
| R3-A5 | pass | (i) solver switch 2.5e-12; (ii) mu_max 9.5e-13; (iii) μ → 0 is O(μ) everywhere (quad x = −1: 4.4e-5 at μ = 1e-3, down to 2e-16), see §12.8 item 2; (iv) see below |
| R3-A5 (iv) | pass | Quad descent sweeps: thrust steps > 1e-3 occur only at the ellipse edges and are all flagged. V_x/v_h,hover = 0: none (max step 4.6e-6). 0.3: one step of 1.44e-3 at x = −1.180. 0.6: one step of 2.18e-3 at x = −1.333. 0.9: none above 1e-3 (12 samples on a law jump, flagged). 1.2: 101 steps up to 0.70 % in x ∈ [−2.1065, −2.1042] (root alternates across the left-edge jump; 230 samples flagged `root_on_law_jump`) |
| R3-A6 | pass | own max jump 0.06251 at (−1.9367, 0.3977); crate law 0.06251 |
| R3-A7 | pass | left margin min 1.25e-9 (→ 0 as y → 0, the branch exists), right margin 0.5798 |
| R3-A8 | pass | Hover: T = 3.7366 N, v_h = 5.806 m/s, c̄_l = 0.736, a·α75 = 0.812; matches own closed form to 0 (bit-equal). Forward flight matches own reference to 1e-9 and is flagged iff μ > 0.1. Thrust at tilt 0° rises 3.776 → 6.573 N (μ 0.02 → 0.3); at tilt 20° it falls to 2.818 N (§12.8 item 5). Descent: flagged from x = 0⁻ to −2; no unflagged windmill point within 3 v_h |
| R3-A9 | not done | [RUSSELL2016] has no tabulated isolated-rotor loads or blade geometry (§12.2) |
| R3-B1 | pass | Fig. 13 upper curve ≈ 1.72, highest data point ≈ 1.69 |
| R3-B2 | pass | flag = (c̄_l > cl_max) ∨ (a\|α75\| > cl_max) exact on 2520 samples (896 attached, 1624 stalled); defaults and rejection as specified |
| R3-B3 | pass | quad boundary θ0* = 0.456211 rad (26.14°; c̄_l 1.587, a·α75 triggers first); heli 0.536399 rad (30.73°; c̄_l 1.604) |
| R3-B4 | observation | academic quad Re_75 = 73 935, below Fig. 13's lowest Re (2·10⁵, C_l,max ≈ 0.87–1.0); see O-R3-1 |
| R3-C1 | pass | min (G − x) = 0.15215 (crate and own); cubic piece analytically: max(ax² + cy²) on the ellipse 1.4929 < 1 + b = 1.9907 |
| R3-C2/C3 | pass | 900 samples with margin ≤ 0 → T = 0 and flagged; 900 with margin > 0 → 0 < C_T ≤ (σa/2)·margin; includes θe < 0 in descent |
| R3-M1 | pass | All Ok, no monitor refusal: GA 600 s RK4 dt 0.01 (flags 0); Euler and Heun dt 0.002 60 s; 30° bank turn 120 s; 15 m/s wind 60 s. Quad doublets at dt 0.005 and 0.01: Ok. ROTOR_VALIDITY is set from t = 1.1 s, at near-zero climb rate (presumably local rotor descent from the body rates; not isolated); the open-loop quad then diverges (58 m/s sink by 20 s), so most flagged samples are a real fall |
| R3-M2 | pass | dive refused at 3.925 s for every pulse time. The run to 3.925 s is accepted and matches Dopri5 to \|Δp\| = 8.6e-4, 1.98e-3, 1.08e-3, 1.70e-3 rad/s (pulse 3.725, 3.525, 3.325, 2.925 s; tol 1e-2): no false negative |
| R3-M3 | **FAIL, defect R3-1** | 12 m/s headwind step at 5 s (airspeed 50 → 62 m/s, inertial speed unchanged), dt 0.025. Runs ending 8, 16, 24, 32, 40, 48 steps after the gust all return Ok with flags 0 and \|Δp\| vs Dopri5 of 3.9e-3, **4.5e-2, 0.49, 1.68, 1.68, 1.68 rad/s**. The same run to 9 s is refused at 6.45 s (58 steps after the gust) |
| R3-M4 | pass (bound local) | refusal at 3.925 s, λ = −112.10, hint 2.4846e-2: \|R(dt_b λ)\| = 0.999914, \|R(1.001 dt_b λ)\| = 1.004121 (exact for that mode). Re-run at 0.999·dt_b is refused again at 4.046 s with λ = −117.82 and a new hint of 2.3641e-2 (O-R3-3) |
| R3-M5 | measured | see §12.5 |
| R3-E1 | pass | old/new = 5.009, 61.08, 19.70, 6.040, 5.017, 0.425 (w, q, p, θ, α, altitude); all within 1.1 % of the implementer's table |
| R3-E2 | pass | see §12.6 |
| R3-F1 | pass | p̂, q̂, r̂ at ±0.25(1 ± 1e-9), 0.4 and 0.5(1 ± 1e-9): 30 samples, flags exact, force and moment bit-identical below the clamp. α̇̂ threshold at V = 5.3756071 m/s is exact. 0, −0.1 and NaN rejected; default 0.25 |
| R3-F2 | **FAIL, defect R3-3** | validated 0.6 > max 0.5 is accepted; at p̂ = 0.55 the sample is clamped but not flagged unvalidated |
| R3-P1 | pass | typed annotations and runtime types; equal to `raw`. A far α seed (0.6, 0.9, 1.2, −0.9) converges from the fallback seed 0.05 with `seed_attempts` 2 and the fallback warning; a direct convergence has neither |
| R3-P2 | exposed: pass; recorded: **FAIL, defect R3-2** | `PHYSICS_REVISION` = `_core.dynamics_physics_revision()` = 2. Telemetry `meta` keys are any_flags, error_estimate, flag_names, max_quat_norm_error, steps, stopped_early, trim; trim `raw` keys do not contain it either |
| R3-P3 | pass | test data last changed in f53ca6e (before the new fields) load in Rust and Python with the defaults; `nondim_rate_unvalidated` = 1 << 12, and p̂ = 0.3 is flagged through `simulate` |

### 12.4 R3: proof that thrust > 0 ⇔ θe − λ_c/2 > 0

Notation: BET `C_T(λ) = (σa/2)(θe − λ/2)`, `λ = λ_c + λ_i`. The inflow law is
`λ_i = λ_h·(G(x, y) − x)`, with `λ_h = √(C_T/2)`, `x = λ_c/λ_h`, `y = μ/λ_h`.
Let `m = θe − λ_c/2`. Positive thrust requires `λ < 2θe`.

1. **Lemma: λ_i > 0 whenever C_T > 0.**
   - Momentum pieces: Glauert's relation gives `v = v_h²/√(…) > 0`.
   - Cubic piece: `G − x = x(ax² + cy² − (1 + b))`. On the ellipse `x ∈ (−2, −1)`, and
     `ax² + cy² ≤ 1.4929 < 1 + b`, so the product is positive.
   - Numerically, min(G − x) = 0.152 on x ∈ [−6, 3], y ∈ [0, 3] (R3-C1).
2. **If m ≤ 0:** a consistent solution needs `λ > λ_c` (lemma) and `λ < 2θe ≤ λ_c`. The
   interval is empty, so there is no positive-thrust solution. The crate returns T = 0,
   flagged (R3-C2).
3. **If m > 0:** let `F(λ) = λ − λ_c − λ_i(C_T(λ))` on `(λ_c, 2θe)`.
   - At `λ_c⁺`: `C_T = (σa/2)m > 0`, so `F = −λ_i < 0`.
   - As `λ → 2θe⁻`: `C_T → 0` and `λ_i → 0`. The cases are:
     - climb: `λ_i ≈ λ_h²/λ_c`;
     - windmill: `λ_i ≈ λ_h²/|λ_c|`;
     - `λ_c = 0`: `λ_i ≤ λ_h`.

     So `F → 2m > 0`.
   - F changes sign. Where the law is continuous, there is a root with
     `C_T ∈ (0, (σa/2)m)` (R3-C3 bound).
   - Where the sign change is across a jump of the empirical law at the ellipse edge, there is
     no exact root. The crate returns the jump point and flags it `root_on_law_jump` (R3-A4,
     R3-A5 iv).

The equivalence therefore holds in this sense: positive thrust ⇔ m > 0, and the result is a
consistent root or a flagged jump point. The implementer's E9 test and §11 statement are
correct. The implementer removed the `θe ≤ 0` cut-off from the predecessor's reference `bemt`.
That is consistent with step 3, because θe ≤ 0 < m is possible in descent; R3-C2 covers θe < 0.

### 12.5 R4 monitor cost (R3-M5)

**Method.**
- Interleaved A/B of `git archive 129986c`, built twice in separate target directories under
  `target/r3-ab/`. A shared target directory reused the first binary for both, so that attempt
  was discarded.
- The "off" copy differs in one line only: `filter(|_| false && n > 0)` on the monitor
  construction in `simulate_once`.
- Release builds, macOS arm64. The host was heavily loaded (load average 14–18), so treat the
  absolute numbers with caution. The on/off ratios were stable across rounds.

The project's `sim_throughput` bench (2 interleaved rounds; µs per step, median of 5):

| Case | Monitor on | Monitor off | Overhead |
|---|---|---|---|
| Derivative aero, telemetry every step | 0.993 / 0.985 | 0.848 / 0.844 | +17 % |
| Derivative aero, no telemetry | 0.650 / 0.644 | 0.528 / 0.550 | +19–23 % |
| Aero table, telemetry every step | 1.951 / 1.932 | 1.701 / 1.735 | +11–15 % |
| Aero table, no telemetry | 1.425 / 1.431 | 1.186 / 1.185 | +20 % |

A scratch example (not committed; min of 9 runs, 4 interleaved rounds):

| Case | On (ms) | Off (ms) | Overhead |
|---|---|---|---|
| GA, 60 s | 3.83–4.16 | 3.02–3.24 | +27 % |
| GA dive, speed change, 10 s | 0.643–0.647 | 0.510–0.520 | +26 % |
| Quad hover doublet, dt 0.005, 10 s | 8.56–9.59 | 7.46–7.53 | +15 % |

The monitor costs 0.12–0.24 µs per step, or 15–27 % of run time on these models. The
implementer's §11 reported this cost as "not measured"; it is now measured, and it is not
negligible. A cheaper trigger, or an opt-out for runs that request `error_estimate`, could be
considered. This is not a defect.

### 12.6 R5: why the altitude error grew (R3-E2)

**Hypothesis.**
- The new scheme integrates the rigid body by RK4 with the actuator positions exact at the
  stage times, so its error is `E_rigid`.
- The old scheme integrates the lags by RK4 as well, so its error is `E_rigid + E_act`.
- For altitude, the two terms have opposite signs.

**Evidence.** Max-over-time error against a 0.0125/32 s reference. Orders are log₂ of the
ratios between successive dt values:

| Channel | New: dt 0.05 / 0.025 / 0.0125 (order) | Old (order) | \|d\| = \|x_old − x_new\| (order) |
|---|---|---|---|
| w | 1.29e-4 / 7.77e-6 / 4.71e-7 (4.05, 4.04) | 1.03e-3 / 4.26e-5 / 2.17e-6 (4.60, 4.30) | 9.35e-4 / 3.66e-5 / 1.80e-6 |
| q | 4.46e-6 / 2.66e-7 / 1.61e-8 (4.07, 4.05) | 4.32e-4 / 1.77e-5 / 8.99e-7 | 4.35e-4 / 1.79e-5 / 9.08e-7 |
| altitude | 1.39e-5 / 8.89e-7 / 5.61e-8 (**3.96, 3.99**) | 8.43e-6 / 4.16e-7 / 2.01e-8 (4.34, 4.37) | 9.67e-6 / 6.35e-7 / 4.07e-8 (3.93, 3.96) |

1. **The new scheme is fourth order in altitude** (3.96, 3.99) and converges to the same
   solution as the old scheme. A defect in the coupling between the exact actuator advance and
   the kinematics would show order ≤ 3 or a different limit. There is none.
2. **Cancellation.**
   - At dt = 0.025, the largest new altitude error is at t = 1.750 s, during the elevator
     doublet: `e_new = +8.89e-7` and `d = −6.28e-7`, so `e_old = +2.61e-7`.
   - Over the whole run, the correlation of e_new and d is −0.742.
   - In the old scheme, the RK4 error of the elevator lag partly cancelled the rigid-body
     error in the altitude integral. The sign relation is measured (correlation −0.742);
     the mechanism behind it was not analysed further.
   - Removing the lag error therefore exposes the larger rigid-body error. For w, q, p, θ and
     α, the lag error dominated (|d| ≈ |e_old|), so those errors shrank.
3. The implementer's table is reproduced to ≤ 1.1 % (R3-E1).

**Conclusion.** The larger altitude error is expected behaviour, not a defect. The withdrawn
claim and the new per-state table in report §7 are correct.

### 12.7 Implementer changes to earlier tests (items 9 and 10 of the brief)

| Test | Change | Verdict |
|---|---|---|
| `verification_fixes.rs::d1` | invalid ⇔ VRS ∨ c_l > 1.7 (stall added) | legitimate: the R1 fix extends the flag contract. It uses the crate's `alpha_75` output, which R3-B2 checks independently |
| `verify_recheck_rotor.rs` RC-R2/R3 | stall expectation from the reference solution, with a 1e-9 band, in the windmill branch | legitimate. The band is the solver's agreement (1e-10) with margin |
| `verify_recheck_actuator.rs` RC-A4b | an Err (monitor refusal) is an acceptable outcome | legitimate: a refusal is not a silent wrong result, which is what RC-A4b guards against |
| `verify_ref::bemt` | `θe ≤ 0` cut-off removed | legitimate (§12.4 step 3; R3-C2 covers θe < 0) |
| `rotor_edgewise.rs` E3 at y = 0 | bound 10h + √(2h) | legitimate: the √ singularity of the law at x = −2, y → 0 (R3-A5 iii shows the O(y) jump at the left edge) |
| `rates_and_stability_monitor.rs` F5 | 1e-6 → 1e-2 rad/s | Acceptable as a reclassification: RK4 is stable but inaccurate at hλ ≈ −2.5. The new bound is post hoc and loose, and F5 checks a run that ends 1 s before the refusal. R3-M2 independently checks the last accepted run (up to the refusal time) and finds ≤ 2.0e-3 rad/s, so the loose bound hides nothing |
| `verify_recheck_eom.rs` RC-E2 | kept `#[ignore]` as evidence of the withdrawn claim | **Not appropriate as is.** The test asserts a claim that is now known to be false, so it can never pass. Its ignore reason cites a report, not an issue (project's internal rule: no `#[ignore]` on a failing test without an issue reference). Recommendation: replace it with a passing test of the corrected table. `verify_r3_eom.rs::r3_e1` now does that (±10 %), and `r3_e2` documents the cause. Then delete RC-E2 or rewrite it to assert the corrected ratios |
| `verify_dynamics_recheck_bindings.py` | R6 strict xfail removed | legitimate: the defect is fixed (R3-P1) |

### 12.8 Corrections after the first run

Tolerances were not loosened. The changes below are corrections to test design or to
expectations that were wrong.

1. **R3-A5 (ii), mu_max sub-test.** The zero-thrust case was skipped (relative difference NaN
   at T = 0); it is covered by R3-C2.
2. **R3-A5 (iii), μ → 0.**
   - The expectation of a monotone decrease was wrong. The law has an O(y) jump at the left
     ellipse edge x = −2, of size ≈ y/√8.
   - In the heli case at x = −2, the solution sits on that jump (flagged `root_on_law_jump`
     at μ = 1e-3, 1e-4, 1e-5 and 1e-7), so the difference is non-monotone: 1.7e-3, 1.8e-4,
     1.8e-5, 4.6e-12, 1.8e-7, then 3e-16.
   - The criterion is now an O(μ) bound, `1.1·μ/(√8(2θe − λ))` (derivation in the test).
     The ≤ 1e-6 requirement at μ = 1e-9 is kept and met (≤ 1.7e-15).
3. **R3-B3, heli bisection.** The lower bracket gave θe < 0 (no thrust). It now starts at
   θ0 = 0.15 rad. This is a test-design change.
4. **R3-A5 (iv).** Reporting of `root_on_law_jump` counts and the jump band was added. The
   assertion is unchanged.
5. **R3-A8.**
   - The expectation "thrust increases with μ at fixed tilt" was wrong for large forward disk
     tilts. The tilt adds an axial inflow `V sin τ` that grows with μ and outweighs
     translational lift: at 20°, thrust peaks near μ = 0.08 and falls to 2.818 N at μ = 0.3.
   - The monotonicity assertion now applies to tilt ≤ 5° and μ ≤ 0.1. The comparison with my
     own reference (1e-9) is asserted for all tilts.
6. **R3-E2 (set when writing the test, before it first ran; it differs from §12.1).** The
   grid dt = 0.04/0.02/0.01 puts the doublet switch at 1.5 s off the step grid, so
   zero-order-hold sampling would add an O(dt) error. I used 0.05/0.025/0.0125 instead. The
   tolerance [3.6, 4.4] is unchanged.
7. **R3-M2 (clarification).** The monitor checks before each step, so the last accepted run
   ends at the refusal time t_r, not at t_r − dt. The test runs to t_r, and those runs return
   Ok.

### 12.9 Defects and observations

| ID | Severity | Location | Description | Test |
|---|---|---|---|---|
| R3-1 | medium | `src/sim.rs` (`StabilityMonitor` re-linearisation trigger) | The trigger watches *inertial* speed (> 5 %) and altitude (> 500 m), not airspeed. A wind change (gust) that raises airspeed from 50 to 62 m/s moves the roll mode outside RK4's region, but it is not re-checked for up to 64 steps. Runs ending in that window return Ok with flags 0 and \|Δp\| up to 1.68 rad/s. **Fix:** trigger on airspeed (and dynamic pressure) changes as well, or re-check at the last step | `verify_r3_monitor.rs::r3_m3_…` (`#[ignore = "defect R3-1 …"]`) |
| R3-2 | low | `crates/aeroforge-py/src/dynamics.rs` (meta), `src/sim.rs`, `src/trim.rs` | `PHYSICS_REVISION` is exposed but not recorded in telemetry `meta` or trim results, so saved results do not carry the revision that produced them. The docs ask users to put it in cache keys themselves | `tests/verify_dynamics_r3_bindings.py::test_r3_p2_…_recorded_…` (strict xfail) |
| R3-3 | low | `src/aero.rs` `Validity::validate` | `nondim_rate_validated > nondim_rate_max` is accepted. Clamped samples are then flagged `nondim_rate_clamped` but not `nondim_rate_unvalidated`. **Fix:** reject the combination, or set both flags when clamping | `verify_r3_aero.rs::r3_f2_…` (`#[ignore = "defect R3-3 …"]`) |

Observations (no test asserts them as defects):
- **O-R3-1 (important for the active quadcopter scope).**
  - The default `cl_max` = 1.7 is in [MCCROSKEY1987] Fig. 13, but only at Re ≈ 10⁷.
  - The academic quad rotor runs at Re_75 ≈ 7.4·10⁴, below the figure's range. At the lowest
    plotted Re (2·10⁵), C_l,max ≈ 0.87–1.0.
  - The quad's stall flag first triggers at θ0 = 26° (c̄_l 1.59), so it is nearly inert for
    small rotors.
  - Recommendation: require `cl_max` for rotors (no default), or document that 1.7 is a
    high-Re upper bound that producers must override for small rotors.
- **O-R3-2.** The VRS flag fires for any descent at the rotor hub (x < 0). In a quad doublet
  it is set at near-zero climb rate, from the local descent caused by body rates.
  - This is conservative and documented.
  - A threshold based on Johnson's Table 4 boundary parameters (for example V_zD = −0.2 or
    V_zN = −0.45) would make the flag more specific. This is not evaluated here.
- **O-R3-3.** The monitor's dt hint applies to the reported mode at the current linearisation
  only. A re-run at 0.999× the hint is refused again 0.12 s later (R3-M4).
  - My exploration of the RK4 polynomial found that, when the hint comes from the worst-|R|
    mode only, another complex mode can need a step ≈ 0.1 % smaller.
  - Recommendation: word the hint as "at least below" and suggest Dopri5 for accelerating
    trajectories.
- **O-R3-4.** Near x ≈ −2.1 at V_x ≈ 1.2 v_h,hover, the operating point alternates across the
  left-edge jump: 101 thrust steps of up to 0.70 % in a 0.002 v_h band. Every sample is
  flagged.
- **O-R3-5.** No tip loss and no root cut-out (B = 1, r_c = 0 in Johnson's T&θ). This is
  consistent with the documented model, but κ = 1.15 is the only loss factor.

### 12.10 Status per component (recommended)

| Component | Status |
|---|---|
| Rotor forward-flight inflow (R2): Glauert + Johnson baseline VRS | **verified** against an independent reference (2.6e-11), source coefficients confirmed, non-uniqueness and jumps flagged |
| Blade stall flag (R1) | **verified** (logic and source); default value not representative for small rotors (O-R3-1) |
| Positive-thrust condition (R3) | **verified** (proof §12.4 and R3-C2/C3) |
| Along-trajectory stability monitor (R4) | **verified with defect R3-1 (medium)**: no false positives found; late slow instability caught; gust-induced instability near the end of a run missed. Cost 15–27 % |
| Error table / exact actuators (R5) | **verified**: table reproduced to ≤ 1.1 %; altitude growth explained by cancellation in the old scheme, no defect |
| Typed TrimResult fields (R6) | **verified** |
| Rate-validity flag (0.25 / 0.5) | **verified**; sources confirmed; defect R3-3 (low) |
| PHYSICS_REVISION | **exposed, verified**; not recorded in results (R3-2, low) |

### 12.11 Merge recommendation for PR #30

**Merge, with follow-up issues.**
- No defect found here produces wrong results in the normal use the round-2 fixes targeted:
  - R2, R1, R3, R5 and R6 are verified;
  - the monitor is a strict improvement over round 2, which had no along-trajectory check.
- Before merge or immediately after:
  1. open an issue for R3-1 and reference it from the `#[ignore]`;
  2. open issues for R3-2 and R3-3;
  3. replace RC-E2 as described in §12.7 (it violates the project's internal issue-reference rule for
     ignored tests as it stands).
- Before reporting quadcopter results to users, resolve O-R3-1 (per-rotor `cl_max`).
  Fix R3-1 before any gust or turbulence work with fixed-step integrators. Until then, users
  should request `error_estimate` or use Dopri5 for runs with wind changes.

Files added by this re-check:
- `crates/aeroforge-dynamics/tests/verify_r3_rotor.rs`
- `crates/aeroforge-dynamics/tests/verify_r3_monitor.rs`
- `crates/aeroforge-dynamics/tests/verify_r3_eom.rs`
- `crates/aeroforge-dynamics/tests/verify_r3_aero.rs`
- `tests/verify_dynamics_r3_bindings.py`

## 13. Implementer resolution of round 3 (added by the implementer, not by a verifier)

- **Date:** 2026-12-10. **Branch:** `feat/dynamics`, on top of 129986c merged with
  `verify/dynamics-r3` (b40d911).
- **Environment:** this worktree's own `target/` and `.venv` (neither copied); macOS arm64.
- **Rule followed:** verifier tests were changed only to remove the markers of the defects
  fixed here (`#[ignore]` on `r3_m3` and `r3_f2`, strict xfail on `test_r3_p2_…_recorded…`) and
  to delete RC-E2 as §12.7 recommends. No verifier assertion or tolerance was changed.

### 13.1 Summary

| Item | Fix | Test status |
|---|---|---|
| R3-1 (medium) | The monitor re-linearises on the quantities its Jacobian depends on: air-relative body velocity (so wind and gusts), rates, density, body-axis gravity direction and effective controls. A change detected inside the 8-step minimum gap is credited back to the step where it was detected | `verify_r3_monitor::r3_m3` passes (ignore removed): every run is refused at 5.050 s, 2 steps after the gust. New `round3_resolution::m_a`, `m_b`, `m_c` pass |
| R3-2 (low) | `physics_revision` field on `Telemetry` and `TrimResult` (serde default 0 = unknown for old saved results), key in the Python telemetry `meta`, typed `TrimResult.physics_revision` in Python | `test_r3_p2_physics_revision_recorded_in_results` passes (strict xfail removed); new `round3_resolution::p_a` passes |
| R3-3 (low) | A clamped rate (p̂, q̂, r̂ in `aero.rs`, α̇̂ in `model.rs`) always also sets `nondim_rate_unvalidated`. `validated > max` is **accepted, not rejected** (see 13.4) | `verify_r3_aero::r3_f2` passes (ignore removed): "accepted; p̂ = 0.55 flags: clamped true, unvalidated true" |
| RC-E2 | Deleted, with its helpers. It asserted the withdrawn claim; `verify_r3_eom::r3_e1` (corrected table, ±10 %) and `r3_e2` (cause) cover it. The module doc says so | No `#[ignore]` is left in `aeroforge-dynamics` (`grep` finds none) |
| O-R3-1 (quad `cl_max`) | Sourced low-Re value `rotor::LOW_RE_CL_MAX_NACA0009` = 0.84 [SELIG1995]. New flag `rotor_cl_max_default_low_re` (bit 13) on rotors that leave `cl_max` out and run at Re_75 < 2·10⁵. Default 1.7 and the quad data file are unchanged (see 13.5) | New `round3_resolution::l_a`, `l_b`, `l_c` pass |
| O-R3-2 (VRS flag) | Documented (docs/modules/dynamics.md §6), no threshold | — |
| O-R3-3 (dt hint) | Documented (§9) and the refusal message rewritten, no safety factor | `r3_m4` passes unchanged |

### 13.2 R3-1: trigger design and evidence

**What the Jacobian depends on.** `max_amplification` differentiates the rigid-body right-hand
side `f(t, x_rigid)`, with commands held and the actuators on their exact solution. Inside `f`:

- the air-relative velocity `v_r = v_b − C_bn·w(t, p)`, which sets airspeed, α, β, q̄ and rotor
  hub velocities;
- the density ρ(h) and temperature of the environment's atmosphere;
- the rates ω (rate damping, gyroscopic and kinematic terms, rotor hub velocity `ω × r`);
- the attitude, only through the body-axis gravity direction (heading enters through the wind
  only, which `v_r` already contains);
- the effective control positions (rotor speed, deflections, throttle).

**Thresholds.** All are 5 % relative changes, with these scales:

- velocity and rates together: `|Δv_r| + ℓ|Δω| > 5 %·max(|v_r|, 1 m/s)`, with `ℓ = √(3I_max/m)`;
- ρ: 5 % of its value;
- ĝ_b: 0.05;
- each control: 5 % of `min(range, max(|u|, range/10))`.

The 8- and 64-step gaps are unchanged. The `sim.rs` doc on `Schedule` and §9 of the module
docs give the reasoning for each.

**Evidence** (`cargo test --release -p aeroforge-dynamics --test verify_r3_monitor --test
round3_resolution -- --nocapture`):

- **`r3_m3`, verifier, 12 m/s headwind step at 5 s.** All six runs, ending 8 … 48 steps after
  the gust, are refused at t = 5.050 s. The mode is λ = −119.9 s⁻¹ at 62.0 m/s airspeed, with
  |R| = 1.372. Round 2 accepted them with |Δp| up to 1.68 rad/s.
- **`m_a`, deferred trigger.** A 3 m/s step at 5.000 s forces a re-linearisation. A 12 m/s step
  follows 0 … 8 steps later.
  - All runs are refused, at 5.050 s (j = 0), 5.200 s (j = 1 … 6) and 5.225 / 5.250 s
    (j = 7, 8). 5.200 s is the deferred re-linearisation, with the retroactive credit.
  - Each run that ends at its refusal time is Ok, with |Δp| vs Dopri5 = 1.0e-3 … 2.8e-3 rad/s
    (tol 1e-2).
- **`m_b`, density step.** Density ×1.3 below 999.8 m, crossed by a slow sink from 1000 m, so
  speed and altitude barely change.
  - Refused at 0.400 s. The run to 0.400 s is Ok with |Δp| = 2.3e-3 rad/s.
  - By construction, the round-2 trigger (speed > 5 %, altitude > 500 m) cannot fire here. This
    was not run against the old build.
- **`m_c`, no false positive.** The normal GA in the 12 m/s gust, RK4 at dt 0.01 for 60 s,
  returns Ok with flags 0.
- **The verifier's R3-M1 cases (`r3_m1`)** all still return Ok.
- **The RC-A4 dive** (`r3_m2`, `r3_m4`, `f5`) is now refused earlier: at 3.700 s instead of
  3.925 s, with λ = −112.7 and |R| = 1.049. The wider trigger re-linearises sooner in the dive.
  - Every run ending at the refusal time agrees with Dopri5 to ≤ 6.5e-4 rad/s.
  - `r3_m4`: |R(dt_b λ)| = 1.000098 and |R(1.001 dt_b λ)| = 1.004306. The re-run at 0.999·dt_b is
    refused again at 4.074 s.
  - The verifier's printed 3.925 s numbers in §12.3 belong to 129986c.

**Cost (R3-M5 re-measured).**

*Method.*
- Three release builds in separate target directories (`target/r3ab/`, not committed):
  - "old" is `git archive 129986c`;
  - "new" is this working tree;
  - "off" is this working tree with the monitor construction disabled
    (`filter(|_| false && n > 0)`), the same one-line change the verifier used.
- Runs were interleaved: 4 rounds of a scratch example (min of 9 runs per case), then 2 rounds of
  the project bench `sim_throughput` (median of 5 per case).
- "off" still has the initial-state check and the new low-Re flag (one Sutherland evaluation per
  rotor evaluation), so new − off is the monitor alone.
- **The host was heavily loaded throughout** (other workers building): load average 17–26 on
  18 cores during the first A/B and 18.5–19.6 during the second. Absolute times are unreliable;
  the interleaved ratios were stable to about ±10 %.
- The second A/B below includes the last code change (no trigger sampling while a deferred
  re-linearisation waits). The first A/B, run before that change, gave the same ranges within
  that noise.

*Bench* (µs per step, rounds 1 / 2):

| Case | old (129986c) | new | off | new − off | new overhead |
|---|---|---|---|---|---|
| Derivative aero, telemetry every step | 1.189 / 1.159 | 1.160 / 1.164 | 0.947 / 1.043 | 0.12–0.21 | +12–23 % |
| Derivative aero, no telemetry | 0.783 / 0.764 | 0.792 / 0.810 | 0.613 / 0.621 | 0.18–0.19 | +29–30 % |
| Aero table, telemetry every step | 2.224 / 2.220 | 2.244 / 2.268 | 1.964 / 2.041 | 0.23–0.28 | +11–14 % |
| Aero table, no telemetry | 1.607 / 1.615 | 1.676 / 1.634 | 1.390 / 1.457 | 0.18–0.29 | +12–21 % |

*Scratch example* (ms, min of 9 runs per round, range over 4 rounds):

| Case | old | new | off | new / off |
|---|---|---|---|---|
| GA doublet + 3-2-1-1, 60 s, dt 0.01 | 4.04–4.62 | 4.46–4.84 | 3.24–3.41 | 1.31–1.49 |
| GA 12 m/s gust at 5 s, 10 s, dt 0.01 | 0.69–0.78 | 0.89–1.05 | 0.55–0.57 | 1.58–1.83 |
| Stiff-roll GA dive, 3.5 s, dt 0.025 | 0.14–0.19 | 0.21–0.26 | 0.11–0.12 | 1.74–2.37 |
| Quad hover rotor-speed doublets, 10 s, dt 0.005 | 12.4–12.7 | 13.4–13.9 | 9.3–9.7 | 1.43–1.50 |

*Reading.*
- On the steady bench cases the new trigger costs about as much as round 2's: 0.1–0.3 µs per
  step, +11–30 %.
- It costs more than round 2 on manoeuvring runs. The gust, the doublets and the dive move the
  watched quantities, so it re-linearises every 8 steps while they change: 26 RHS evaluations
  plus an eigenvalue solve per re-linearisation, against 4 RHS evaluations per RK4 step. The
  dive case is short (140 steps), so the initial check and the frequent re-linearisations
  dominate it.
- This is the price of R3-1. Making the trigger cheaper would mean watching fewer quantities.
  An opt-out (for runs that request `error_estimate` or use Dopri5) is left for the maintainer
  to decide; Dopri5 runs already skip the monitor.

### 13.3 R3-2

- `Telemetry.physics_revision` and `TrimResult.physics_revision` are set from
  `PHYSICS_REVISION`.
- The PyO3 `meta` JSON has `physics_revision`, and the embedded trim result carries it too.
- `TrimResult` deserialises old JSON without the field as 0, meaning "unknown". `p_a` checks
  this.

**The value stays 2.**
- The crate's rule is to bump it when outputs change. This round changes outputs: refusals,
  flags, and a new flag bit.
- However, revision 2 has never left the unmerged PR #30 branch, and the verifier's
  `test_r3_p2_physics_revision_exposed` asserts `== 2`. Bumping it would mean editing a verifier
  assertion, which this round is not allowed to do.
- The round-3 changes are therefore recorded under revision 2 in the `lib.rs` history. The note
  there says the next change after merge must bump to 3.
- **Decision for the maintainer:** if a bump to 3 is preferred, `test_r3_p2_physics_revision_exposed`
  must be updated with it.

### 13.4 R3-3: why the combination is not rejected

I first implemented the rejection the brief asked for, then ran the existing tests.
- The second verifier's `verify_recheck_eom.rs::rc_e1` builds 900 random models with
  `nondim_rate_max` ∈ [0.2, 1.0] and the default `nondim_rate_validated` 0.25. It failed at once:
  `InvalidModel("aero: validity.nondim_rate_validated (0.25) must not exceed
  validity.nondim_rate_max (0.2390570801982133) …")`.
- A clamp lowered below the default validated bound is a legitimate configuration, and that
  test is a verifier test.
- So the other remedy that §12.9 lists was implemented instead: every clamped sample is also
  flagged unvalidated. This covers the p̂, q̂, r̂ clamp in `aero.rs` and the α̇̂ clamp in
  `model.rs`.
- The `Validity::nondim_rate_validated` doc states the rule.
- `r3_f2` accepts either remedy and passes.
- A rejection limited to explicitly set inconsistent pairs would need `nondim_rate_validated`
  to become an `Option`. That would break the public field and verifier tests that compare it
  with 0.25, so I did not do it.

### 13.5 O-R3-1: low-Reynolds `cl_max` for the quadcopter

**Source.** A research sub-agent of this implementer searched the public sources the brief
named; I re-checked the key numbers myself.
- UIUC low-speed tests [SELIG1995], NACA 0009, clean model, turbulence < 0.1 %. Rising-α
  C_l,max: 0.852, 0.837, 0.838 and 0.836 at Re = 40 600, 60 900, 79 900 and 100 700. The
  falling-α value at Re 79 900 is 0.841.
- I re-read the Re 79 900 and 100 700 blocks of `LIFT01.TXT` (SHA-256 recorded in SOURCES.md),
  and confirmed from the file's FORMAT01.TXT that the run id line closes each block.
- The sub-agent also read Fig. 4.64 in the book; the plot is consistent.
- NACA Report 586 gives 0.83 at test Re 84 400 for the same section (sub-agent reading; not
  used).
- McCroskey Fig. 13 does not reach this Reynolds number.
- **Recommended value: 0.84**, `rotor::LOW_RE_CL_MAX_NACA0009`, cited in SOURCES.md.
- It is a thin symmetric section whose lift slope (≈ 5.7 /rad) matches the academic quad's.
  Thin cambered sections reach 1.0–1.25 at the same Re, so 0.84 errs towards flagging earlier.

**Why it is not written into the quad file, and why the default stays 1.7.** Verifier tests pin
both:
- `verify_r3_aero.rs` (R3-F1/P3) and `verify_dynamics_r3_bindings.py::test_r3_p3` assert that
  `academic_quad.json` contains no `cl_max`. They use the file as the "old file loads with
  defaults" case.
- `verify_r3_rotor.rs::r3_b2` asserts `DEFAULT_CL_MAX == 1.7`, and that a rotor without
  `cl_max` (quad geometry included) has `cl_max() == 1.7`.
- `r3_b3` bisects the quad's stall boundary against 1.7.
- A Reynolds-dependent default, or a value in the file, would break these tests. So the brief's
  fallback was applied instead: runs that rely on the default below a Reynolds threshold are
  flagged, and the sourced value is offered for users to set.

**Flag.** `rotor_cl_max_default_low_re` (bit 13, separate from `rotor_validity`) is set on every
sample where a rotor without `cl_max` runs at `Re_75 = ρ(0.75ΩR)c/μ(T) < 2·10⁵`. Here μ comes
from Sutherland's law in `aeroforge_atmos`.
- The threshold is the lowest Re of McCroskey Fig. 13. There, C_l,max is already ≈ 0.87–1.0,
  about half the default (§12.2).
- The academic quad in hover is flagged: flags 0x2000, Re_75 = 73 936 at ρ 1.225 and Ω 600.
- With `cl_max` = 0.84 the quad is not flagged. Its stall flag then switches at θ0 = 14.71°, just
  above its 14.3° hover collective (a·α_75 = 0.812).
- Tests `l_a` (Reynolds number vs own Sutherland, 1e-12), `l_b` (flag present/absent; switch at
  Re_75 = 2e5 within 1e-6 in Ω, at Ω* = 1635.8 rad/s for the trimmed hover state) and `l_c`
  (stall boundary vs own closed-form hover loading, 1e-9 in θ0).

**Licence note.**
- The UIUC data files are distributed under the GNU GPL. Their README asks that products using
  the data state that it was produced under the UIUC Low-Speed Airfoil Tests program, and cite
  the volume.
- Only one cited value is used, and no data is copied into the repository. The constant's doc
  comment, the module docs and SOURCES.md carry the attribution.
- THIRD_PARTY_NOTICES.md is generated and was not edited. The maintainer may want a licensing
  review of whether one cited measurement needs a notice entry.

### 13.6 Observations documented

- **O-R3-2: VRS flag on any descent.**
  - Kept conservative and documented in §6. The flag means "descent-branch inflow, low
    confidence", not "in vortex-ring state".
  - Evidence for not adding a threshold: Johnson's Table 4 boundary is built from helicopter and
    tiltrotor flight tests (his Fig. 2), and has not been checked for small multirotors here.
    Also, inside −1 < x < 0 the model is momentum theory, whose wake assumption fails in
    descent.
  - `descent_ratio` and `edgewise_ratio` let users apply a narrower boundary.
- **O-R3-3: dt hint.**
  - Documented in §9. The refusal message now states that the bound is exact for that mode at
    that linearisation only, and recommends Dopri5 when the flight condition keeps changing.
  - No safety factor: no single factor is justified for both fast-changing and steady
    trajectories.
  - Computing the hint as the minimum over all decaying modes would make the reported λ
    inconsistent with the hint, and verifier test `r3_m4` checks that pair. So the hint still
    belongs to the worst-amplified mode.

### 13.7 Verifier tests I believe need attention (left unchanged)

- `verify_dynamics_r3_bindings.py::test_r3_p2_physics_revision_exposed` pins
  `PHYSICS_REVISION == 2` (see 13.3).
- `verify_r3_aero.rs` (R3-F1/P3) and `test_r3_p3` require `academic_quad.json` to have no
  `cl_max`. That is legitimate as a backward-compatibility check, but it prevents the reference
  quad from carrying the sourced value. A separate "legacy" copy of the file for those tests
  would remove the conflict.
- None of these tests is wrong about the behaviour it checks.

### 13.8 Files changed in this round

- `crates/aeroforge-dynamics/src/`:
  - `sim.rs`: `Schedule`, the monitor trigger, retroactive credit, message, docs;
  - `rotor.rs`: `CL_MAX_DEFAULT_MIN_RE`, `LOW_RE_CL_MAX_NACA0009`, `reynolds_75`,
    `cl_max_is_default`, the flag;
  - `element.rs`: flag bit 13;
  - `aero.rs` and `model.rs`: R3-3;
  - `trim.rs`: `physics_revision`;
  - `lib.rs`: revision history.
- `crates/aeroforge-py/src/dynamics.rs` and `python/aeroforge/dynamics.py`: R3-2.
- Tests:
  - new: `crates/aeroforge-dynamics/tests/round3_resolution.rs`;
  - markers removed: `verify_r3_monitor.rs`, `verify_r3_aero.rs`,
    `tests/verify_dynamics_r3_bindings.py`;
  - RC-E2 deleted: `verify_recheck_eom.rs`.
- Docs: `docs/modules/dynamics.md` (§6, §9, limitations) and `SOURCES.md` ([SELIG1995]).

## 14. Round-4 re-check (fourth independent verifier)

- **Verifier:** a review agent that is neither the implementer nor any earlier verifier.
- **Date:** 2026-12-10.
- **Branch:** `verify/dynamics-r4`, created from `origin/feat/dynamics` at fc99253.
- **Scope:** e9faad9 and fc99253 against 129986c.
- **Environment:** fresh worktree with its own `.venv` (`uv sync --locked --all-extras
  --all-groups`) and `target/`, neither copied; macOS arm64.
- **Rule followed:** §14.1 (expectations and tolerances) was written and committed before any
  new test was run. Corrections made after a first run are listed in §14.7.

### 14.1 Expectations and tolerances (written before running)

**Sources read before writing this section (§14.2):**
- the code diff `129986c..fc99253`;
- [SELIG1995]: `LIFT01.TXT` and Fig. 4.64;
- [MCCROSKEY1987]: Figs. 13 and 14.

**Monitor oracle (own, used by R4-M1 … R4-M4).**
- The monitor's contract (module docs §9): a fixed-step run is refused once the accumulated
  growth `Σ ln|R(dt·λ_worst)|` of a physically decaying mode exceeds ln 2. The monitor
  approximates this with linearisations held between triggers.
- My oracle evaluates the same quantity at **every** step, on the crate's own RK4 trajectory:
  - the telemetry is recorded every step, and the full state (rigid body and actuators) is
    rebuilt from its channels;
  - at each step k, I take my own central-difference Jacobian of the 13 rigid-body components
    of the public `AircraftDynamicsModel::rhs`, with the actuators at x_k, the held command
    `cmd(t_k)` and the step `1e-6·max(|x_j|, 1)`;
  - I take its eigenvalues (nalgebra Schur), keep Re λ < 0, and take
    `g_k = max |R_RK4(dt·λ)|`;
  - `E(k) = Σ_{i ≤ k} max(0, ln g_i)`. Contraction is not credited, as in the crate.
- **False negative (too late):** a run returns Ok with `E(end) > ln 4`. That is twice the
  contract's factor, a margin for the difference between per-step and held linearisations.
- **False positive (too early):** a run is refused at step k_r with `E(k_r) < ln √2`, i.e. the
  crate's exposure is more than 2× the oracle's.
- **Oracle self-check (R4-M0):** on the RC-A4 dive (stiff-roll GA, dt 0.025), the crate's
  refusal step k_r must satisfy `ln √2 ≤ E(k_r) ≤ ln 4`. My Jacobian eigenvalue at t = 0 must
  match the λ in the crate's initial-check message (dt 0.04, refused) to 1e-3 relative.

**R3-1 monitor redesign (`tests/verify_r4_monitor.rs`)**

| ID | Check | Expectation / tolerance |
|---|---|---|
| R4-M0 | Oracle self-check (above) | pass |
| R4-M1 | Trigger completeness. Jacobian inputs derived from `Model::evaluate` and the elements (§14.3): v_r, ω, ĝ_b, ρ(h), effective controls, and also **speed of sound a(h)** (Mach in tables and Mach-axis damping), **altitude** (propulsion tables read `ctx.altitude` directly), **\|g\| and the NED direction of g(p)** (custom gravity), and the **spatial wind gradient** ∂w/∂p (position columns). Test: a custom atmosphere that halves a(h) at unchanged ρ below a switch altitude, with a Mach-dependent rate-damping table that moves the roll mode outside RK4's region | code: trigger ignores a, h, \|g\|, ∂w/∂p (defect, low: only reachable with non-physical custom atmospheres or gravity, since in any gas-law atmosphere a 5 % ρ change comes long before a comparable change in a). Test, if a Mach-axis damping table can be built from the public spec: expected **FAIL** (Ok with `E > ln 4`) |
| R4-M2 | Threshold worst case: a sub-threshold headwind step (4.5 % of airspeed) right after a linearisation, on the stiff-roll GA at a dt that puts the roll mode at dt·λ ≈ −2.76 (\|R\| ≈ 0.96) before the step. Runs end 16, 32, 48 and 63 steps after it. Control: the same runs without the step | control: all Ok, E = 0. With the step: expected **FAIL**, i.e. Ok with E > ln 4. Own estimate: \|R\| ≈ 1.10–1.18 per step, \|R\|^63 ≈ e⁶–e¹⁰. A backstop is possible: the ω criterion fires once the spurious p reaches ≈ 0.1 rad/s, so the result depends on how strongly roll is excited (initial p = 0.002 rad/s). Also combined: airspeed +4.5 % with density ×1.045, expected **FAIL** |
| R4-M3 | Slow ramp: headwind ramp at 0.5, 1, 2 and 4 m/s² from 50 m/s through the boundary. Reference held or drifting (code reading) | code: the reference is updated only at a re-linearisation, so it is held and does not drift. Test: every Ok run before the refusal has `E ≤ ln 4`, and the refusal is not a false positive. Expected: **pass at the slowest ramps; may fail when a check falls just before the boundary crossing** (worst case: up to one 5 % band of growth uncounted, ≈ e⁵ by my estimate). Reported per ramp |
| R4-M4 | Credit-back and gusts at every phase. A 3 m/s headwind step at step 200 forces a re-linearisation; a further +12 m/s rectangular gust of D ∈ {2, 4, 7, 10} steps starts at phase j ∈ {0 … 10, 16, 32, 63} steps after it; runs end 0, 8 and 40 steps after the gust ends. Also a 1 − cos gust (peak +12 m/s) of 8 and 16 steps at the same phases | (a) **too late**: a gust that starts *and ends* inside the 8-step deferral window (j ≥ 1, j + D ≤ 8) is linearised only after it has passed, so its growth is never counted. Expected **FAIL** for D = 4 and 7 (\|R\| ≈ 1.6 at 65 m/s, \|R\|^4 ≈ e²), with Ok runs having E > ln 4. A gust still active at the deferred check is credited back: pass. (b) **too early**: no refusal with E(k_r) < ln √2. Expected pass: the credit is (step − detection) × the new ln\|R\|, which can double-count at most 7 steps |
| R4-M5 | Cost. Interleaved A/B/C of release builds `git archive` 129986c ("old"), fc99253 ("new"), and fc99253 with the monitor disabled (`filter(\|_\| false && n > 0)`, "off"), in separate target directories. Cases: the project bench `sim_throughput`, and a scratch timing example (GA doublet + 3-2-1-1, 60 s, dt 0.01; GA 12 m/s gust, 10 s; stiff-roll dive 3.5 s, dt 0.025; quad doublets 10 s, dt 0.005). Also re-linearisations per run, from a fourth counting copy | measured, not asserted. Expected near the implementer's +11–30 % (bench) and +31–137 % (manoeuvres); the manoeuvre overhead should be explained by the re-linearisation count (26 RHS + Schur each). Propose cheaper equal-coverage triggers, without implementing them |

**R3-3 (`tests/verify_r4_aero.rs`)**

| ID | Check | Expectation |
|---|---|---|
| R4-F1 | validated 0.6 > max 0.5: p̂, q̂ and r̂ at ±0.45 (no flag) and ±0.55 (clamped and unvalidated) | pass |
| R4-F2 | α̇̂ clamp with validated 0.3 > max 0.2 (unmodified GA, low speed as in R3-F1): clamped ⇒ unvalidated; α̇̂ below 0.2 has neither flag | pass |
| R4-F3 | Is validated > max self-contradictory? Is RC-E1's generator realistic? | judgement in §14.4; expected: not contradictory (the validated range of the data and the numerical clamp are independent), and flagging is correct |

**Quad low-Re stall (`tests/verify_r4_rotor.rs`)**

| ID | Check | Expectation |
|---|---|---|
| R4-Q1 | 0.84 vs UIUC: `LIFT01.TXT` NACA 0009, Re 79 900 (run MS00281), and Fig. 4.64 (cont.), p. 142 | (read before writing this section) rising-α max 0.838 at 10.79°, falling 0.841 at 9.85°; plot peak ≈ 0.84 at ≈ 10°: **0.84 confirmed**. The zip and book SHA-256 match SOURCES.md. Own lift-slope fit −2° … 6° (rising) = 5.65 /rad, inside the implementer's 5.6–5.8 |
| R4-Q2 | Hover collective and stall switch | own closed form: θ0 = 0.25 rad = 14.324°, λ = 0.080643, c̄_l = 0.7355, a·α_75 = 0.8121, switch at 14.714° (crate printed 14.71°, within 1e-9 rad of mine). The crate's operating point must equal my closed form to 1e-12 relative |
| R4-Q3 | Plausibility of a 0.39° margin | own: for an untwisted blade (`twist` = 0 in the file) with uniform inflow, c_l(r) = a(θ0 − λ/r) rises to the tip. c_l,tip = 0.965 > 0.84, and c_l > 0.84 outboard of r = 0.786R. **Not plausible** as a real NACA 0009 rotor: the outer 21 % of the blade would be past C_l,max in hover. Suspect inputs: the zero twist (real propellers are strongly twisted) and the choice of a symmetric section's cl_max for a blade loaded at C_T/σ = 0.123. Lift slope 5.7 is consistent with the data. Test: the crate's stall flag stays false in hover with cl_max 0.84 although the own tip c_l exceeds it (observation; the flag's 0.75 R definition is documented) |
| R4-Q4 | Does the quad's blade section resemble NACA 0009? | the data file says "FICTIONAL … values chosen by the dynamics worker; no source; not a real vehicle". It has **no section**, so there is nothing to compare: 0.84 is a sourced value for *a* thin symmetric section, not for this blade |
| R4-Q5 | Re_75 = 2·10⁵ threshold | it is the lowest Re plotted in McCroskey Fig. 13, which is a data-range boundary, not a physical one. Fig. 13 (read by me) gives C_l,max ≈ 0.88–1.0 at 2·10⁵, ≈ 1.1–1.25 at 10⁶ and ≈ 1.4–1.55 at 3·10⁶. The upper curve approaches 1.7 only near 10⁷. So 1.7 is unrepresentative up to ≈ 3·10⁶, and rotors with 2·10⁵ ≤ Re_75 < 10⁶ are unflagged although their default is ≥ 35 % too high. Test: a rotor without `cl_max` at Re_75 = 10⁶ should carry the flag. Expected **FAIL** (defect, low) |
| R4-Q6 | UIUC licence: nothing committed | `git rev-list --all --objects` and `git log --all -S` for data-file names and run ids: no data file in history. README01.TXT (read): products using the data must "conspicuously state that it was produced under the UIUC Low-Speed Airfoil Test program". Attribution is in a doc comment, the module docs and SOURCES.md; I judge whether that is conspicuous |

**Tests, revision, docs**

| ID | Check | Expectation |
|---|---|---|
| R4-T1 | Every hunk of `git diff 129986c fc99253 -- crates/aeroforge-dynamics/tests/ tests/` and of `b40d911..fc99253` (implementer changes to verifier files) | (read) only: RC-E2 deleted with its helpers and imports, module header updated; `#[ignore]` removed from `r3_m3` and `r3_f2`; strict xfail and `import pytest` removed from `test_r3_p2_…_recorded…`. No assertion or tolerance changed. Run: those tests pass without the markers; no `#[ignore]`/xfail left in the dynamics tests |
| R4-P1 | PHYSICS_REVISION stays 2 | search of the repo (all worktrees), `origin/main` and every branch: no persisted result, fixture or cache carries a revision. Before R3-2 nothing recorded it, so no saved result can carry "2" from 129986c. Defensible; judgement in §14.5 |
| R4-D1 | VRS-flag docs (§6): the flag fires on the local descent caused by body rates at zero climb rate; "any axial descent" | test: academic quad at hover trim with p = 0.3 rad/s and zero translational velocity is flagged `rotor_validity`, and with p = 0 it is not (pass expected). Code: the flag needs −2 ≤ x < 0, so a windmill descent x < −2 is unflagged. "Any axial descent" is slightly too broad (nit) |
| R4-D2 | Suggested-dt and monitor docs (§9, limitations): refusal 3.700 s, 58.1 m/s, λ −112.7, \|R\| 1.049; re-run refused 0.37 s later; f5 to 2.700 s within 3.6e-4 rad/s; cost "10–40 % … ≈ 45 % quad"; "a sub-threshold change … is caught at the next scheduled check" | numbers reproduced from test output, to the printed digits. The cost sentence omits the gust and dive cases (+58–137 %, §13.2): inaccurate (nit). The "caught at the next check" sentence is incomplete if R4-M2 fails: a run that ends before that check is never refused, and the growth before it is not credited |

### 14.2 Sources read by this verifier

Every download went into its own empty directory in the session scratchpad and was treated as
untrusted data. Text was read with PyMuPDF and figures from rendered page images. Nothing was
committed.

- **[SELIG1995]**
  - Book PDF: SHA-256 `da6e1b71…089de8`. Data zip: `124b990a…03ab`. `LIFT01.TXT`:
    `dd952c36…6df51`. All three match SOURCES.md.
  - `LIFT01.TXT`, block `N0009.LFT` (builder M. Nankivil, "clean"). The run id line follows each
    block (FORMAT01.TXT).
  - Re = 79 900 (MS00281): rising sweep maximum 0.838 at 10.79°, falling sweep 0.841 at 9.85°,
    isolated post-stall point 0.849 at 17.94°.
  - Re = 40 600: 0.852. Re = 60 900: 0.837 (falling 0.823). Re = 100 700: 0.836 (falling
    0.844).
  - Fig. 4.64 (continued), printed p. 142, Re = 80 000 panel: peak ≈ 0.84 at α ≈ 10°.
  - My least-squares slope of the rising-sweep points from −2° to 6° at Re 79 900 is
    5.65 /rad.
  - README01.TXT: the data are distributed under the GNU GPL v2 (GPL.TXT). It also says: "All
    products that make use of this data must conspicuously state that it was produced under
    the UIUC Low-Speed Airfoil Test program".
- **[MCCROSKEY1987]**, NTRS 19880002254 (SHA-256 `9d392eb4…99ef`).
  - Fig. 13 (M < 0.25): C_l,max ≈ 0.88–1.0 at 2·10⁵, ≈ 1.1–1.25 at 10⁶, ≈ 1.3–1.45 at 2·10⁶,
    ≈ 1.4–1.55 at 3·10⁶, ≈ 1.58–1.7 at 10⁷.
  - The text says "A monotonic increase in maximum lift with Reynolds number is evident".
  - Fig. 14 (2·10⁶ < Re < 10⁷): C_l,max falls from ≈ 1.5 at M 0.2 to ≈ 0.9 at M 0.6.

### 14.3 Jacobian inputs vs the trigger (R4-M1, code derivation)

`max_amplification` differentiates `RigidExactActuators::rhs` at `t_start = t`, so the
actuators stay at x and the controls are the effective controls. That is
`AircraftDynamicsModel::evaluate` (`model.rs`) plus every element. It reads:

| Input | Where | Watched? |
|---|---|---|
| `v_r = v_b − C_bn w(t, p)` (airspeed, α, β, q̄) | `evaluate` | yes (`v_air`) |
| ω | `evaluate`, elements, gyroscopic terms | yes |
| `C_bn` through `gravity_b = C_bn g_ned` | `evaluate`, buoyancy | direction only, as `C_bn ẑ` |
| ρ(h) | q̄, rotor, buoyancy | yes |
| **speed of sound a(h)** | `mach = V/a`, the Mach axes of every table (base, control and damping blocks) | **no** |
| **altitude h** | propulsion tables (`propulsion.rs:154`, `[control, airspeed, altitude]`) | only through ρ |
| **g(p) magnitude and NED direction** | `env.gravity_ned(p)` | **no** (assumes g ∥ ẑ_ned and constant \|g\|) |
| **∂w/∂p, ∂ρ/∂h** | position columns of the Jacobian | **no** (only w and ρ at the current point) |
| effective controls | elements | yes |
| actuator states | not perturbed (13 columns) | n/a |

**Which gaps matter:**
- With any gas-law atmosphere, a 5 % change of a needs ≈ a 10 % change of T, and ρ moves
  sooner. So the missing a only matters for custom atmospheres. R4-M1 shows that case.
- The altitude input of the propulsion tables, |g| and the wind gradient enter slow modes.
  I did not construct a case for them.
- **Verdict: defect R4-3 (low).** The trigger set is incomplete, but only in ways that need
  non-physical or unusual environments.

### 14.4 Results

**Commands:**
- `cargo test --release -p aeroforge-dynamics --test 'verify_r4_*' -- --include-ignored
  --nocapture`
- the existing round-3 and implementer tests:
  `--test verify_r3_monitor --test round3_resolution --test rates_and_stability_monitor
  --test verify_r3_aero --test verify_recheck_eom`.

All values are printed by these runs. E is the own exposure (§14.1). ln 4 = 1.386.

| ID | Result | Measured |
|---|---|---|
| R4-M0 (a) | pass | λ from the crate's initial-check message (dt 0.04) is −9.6727e1; own −9.672705e1 (rel 5.0e-7) |
| R4-M0 (b) | **FAIL, defect R4-1** | RC-A4 dive refused at 3.700 s (crate: λ −112.69, \|R\| 1.0491, airspeed 58.10 m/s). Own E(k_r) = 1.640 and E(k_r − 1) = 1.487. **The last accepted run (to 3.700 s) has own growth e^1.49 = 4.4**, against the contract's 2. Cause: the linearisation is held while λ grows in the dive |
| R4-M1 | **FAIL, defect R4-3** | Mach-axis damping table (Cl_p −4.7 → −5.78 when a halves at unchanged ρ). Runs to steps 16 and 32 are **Ok with E = 2.25 and 7.46** (\|Δp\| vs Dopri5 9.7e-4 and 1.33e-2 rad/s). Refused only at 1.150 s (step 46), with E(k_r − 1) = 11.76 |
| R4-M2 | **FAIL, defect R4-1** | dt = 0.028534 s (λ₀ = −96.727, dt·λ₀ = −2.76). After the +4.5 % headwind step, own \|R\| = 1.160. Runs to 16 and 32 steps after the step are **Ok with E = 2.49 and 4.75, \|Δp\| = 0.021 and 0.207 rad/s**. Refused at 0.970 s (step 34, presumably the rate backstop). With airspeed +4.5 % and density ×1.045 (own \|R\| 1.407): refused at 0.457 s, and the last accepted run has **E = 4.33 (growth ×76)**. Control (no step): Ok, E = 0, \|Δp\| 1.8e-3 |
| R4-M3 | **FAIL at 4 m/s², defect R4-1** | 0.5 and 1 m/s²: Ok, E = 0 (the aircraft returns to its trim airspeed and never reaches the boundary). 2 m/s²: Ok, E = 0.69. **4 m/s²: refused at 3.250 s, but the last accepted run has E = 2.30 (×10)**. Reference: held, with no drift. In the code, `reference` is assigned only in `relinearise` |
| R4-M4 | **FAIL, defect R4-2** | 78 scenarios: **34 false negatives, 0 false positives** (minimum E(k_r) over refusals 0.364 > ln √2 = 0.347). Breakdown below |
| R4-M5 | measured | §14.5 |
| R4-F1 | pass | validated 0.6 > max 0.5: 12 samples (p̂, q̂, r̂ at ±0.45, ±0.55) flagged exactly as expected |
| R4-F2 | pass | validated 0.3 > max 0.2: α̇̂ 0.20–0.46 (V 4–6 m/s) is clamped and flagged unvalidated; α̇̂ ≤ 0.112 (V ≥ 8 m/s) has neither flag |
| R4-Q1 | pass | 0.84 confirmed from `LIFT01.TXT` and Fig. 4.64 (§14.2) |
| R4-Q2 | pass | crate T 3.7365918567 N, c̄_l 0.7355032472, α_75 0.1424761399, equal to own to every printed digit (≤ 1e-12). Own switch θ0* = 0.256813405 rad = 14.7143°; hover 14.3239°; **margin 0.390°**. Crate flag switches within 1e-9 of θ0* |
| R4-Q3 | observation (asserted) | own c_l(r) = a(θ0 − λ/r): **tip 0.965 > 0.84 outboard of r/R = 0.786**. The crate's hover stall flag is false (it checks c̄_l and 0.75 R only) |
| R4-Q4 | finding | `academic_quad.json`: "FICTIONAL … values chosen by the dynamics worker; no source; not a real vehicle". It has no blade section, so there is nothing to compare with NACA 0009 |
| R4-Q5 | **FAIL, defect R4-4** | same rotor family (R 0.6 m, c 0.15 m, no `cl_max`): Re_75 = 1.6e5 is flagged; **Re_75 = 1.0e6 is not**, although Fig. 13 gives C_l,max ≈ 1.1–1.25 there |
| R4-Q6 | pass | `git rev-list --all --objects`: no file named like a UIUC data file. `git log --all -S` for `MS00281`, `Nankivil`, `N0009.LFT` finds only citations (SOURCES.md, rotor.rs, this report); `Tabulated from data in file` finds nothing |
| R4-T1 | pass | §14.6 (d) |
| R4-P1 | pass | §14.6 (c) |
| R4-D1 | pass | academic quad at hover trim, zero velocity: `rotor_validity` false; with p = 0.3 rad/s, true |
| R4-D2 | numbers pass; wording 2 nits | all quoted numbers reproduced: refusal 3.700 s, 58.10 m/s, λ −112.69, \|R\| 1.0491; re-run refused at 4.074 s (0.374 s later); `f5` to 2.700 s, \|Δp\| 3.64e-4. Wording: §14.6 (e) |
| existing tests | pass | `r3_m1`–`r3_m4`, `round3_resolution` (7), `f5`, `r3_f*`, `rc_e1` all pass. `r3_m3`: all six runs refused at 5.050 s (λ −119.94, \|R\| 1.3719) |

**R4-M4 breakdown.**
- Setup: a 3 m/s step at step 200 forces a linearisation, then the gust starts j steps later.
  Own \|R\| at 65 m/s ≈ e^0.52 = 1.69 per step.
- **Rectangular gust, 12 m/s:**
  - j = 0 or j ≥ 7: refused one step after onset (correct).
  - 1 ≤ j and j + D ≤ 8: **never counted**. Runs are Ok with E = 0.52·D:
    - D = 2: 1.05 (×2.8, inside the ln 4 margin);
    - D = 4: 2.09 (FN for j = 1 … 4);
    - D = 7: 3.64 (FN for j = 1).
  - When the gust lasts past the deferred check at step 208, the credit-back counts it, but the
    refusal comes only at step 208 (5.200 s). Every run ending before that is accepted, with
    E(k_r − 1) = 0.52·(8 − j). This is a FN for j ≤ 5: D = 4, j = 5; D = 7, j = 2 … 5;
    D = 10, j = 1 … 5, up to 3.645.
- **1 − cos gust:**
  - D = 8, every phase except j = 3 … 5: the onset triggers a linearisation at a small
    amplitude, and the peak falls inside the following deferral window. The peak is never
    linearised, and the last accepted runs reach E = 1.39–1.52.
  - D = 16, j ≥ 4: last accepted runs reach E = 1.64–2.65 (up to ×14).
- **Credit-back "too early":** the smallest E(k_r) is 0.364 (cos, D = 16, j = 3), so the crate
  refused when the true growth was 1.44, within the criterion. The double count (old credit
  plus new) is visible but bounded.

### 14.5 Cost of the monitor (R4-M5)

**Method.**
- Builds: `git archive` 129986c ("old"), fc99253 ("new") and fc99253 with
  `filter(|_| false && n > 0)` ("off"). Each is a release build in its own target directory
  under `target/r4ab/` (not committed), and the binaries' MD5 sums differ.
- A fourth copy ("cnt") adds only a static counter in `relinearise`.
- Scratch timing example: min of 9 runs per case, 4 interleaved rounds, telemetry every 10
  steps.
- **The host load average was 40–43 on 18 cores throughout**, so absolute times are not
  reliable. The project bench (median of 5, 2 rounds) was too noisy to use: old/off came out
  at 0.92–1.83 on identical work. It is not reported.

| Case (steps) | Re-linearisations (new) | old / off | **new / off** | new / old |
|---|---|---|---|---|
| GA doublet + 3-2-1-1, 60 s, dt 0.01 (6000) | 109 (94 from the 64-step rule) | 1.22–1.31 | **1.21–1.52** | 0.92–1.21 |
| GA trimmed, no input, 60 s (6000) | 94 | 1.07–1.21 | 1.17–1.40 | 1.03–1.15 |
| GA 12 m/s gust at 5 s, 10 s, dt 0.01 (1000) | 18 (16 periodic) | 1.20–1.29 | 1.17–1.50 | 0.91–1.24 |
| Stiff-roll dive, 3.5 s, dt 0.025 (140) | 11 | 1.39–1.59 | **1.97–2.36** | 1.24–1.70 |
| Quad rotor-speed doublets, 10 s, dt 0.005 (2000) | 113 (32 periodic) | 1.23–1.63 | **1.44–1.61** | 0.91–1.18 |
| Quad trimmed hover, 10 s, dt 0.005 (2000) | 32 | 0.99–1.09 | 1.19–1.23 | 1.12–1.21 |

**Reading.**
- **GA.** The manoeuvre costs about the same as steady flight (1.21–1.52 against 1.17–1.40).
  86 % of the re-linearisations (94 of 109) come from the unconditional 64-step check, not
  from the R3-1 trigger. The new trigger's own cost is the per-step sampling (one wind, one
  atmosphere, one effective-controls evaluation and a quaternion-to-DCM conversion): new/old
  is 1.03–1.15 on the trimmed GA and 1.12–1.21 on the trimmed quad.
- **Quad doublets.** 81 of 113 re-linearisations are trigger-driven. Each costs 26 RHS
  evaluations with four edgewise rotor solves (bench: 0.6–1.0 µs per rotor call). That is
  about 4.4–5.8 ms of new − off per 10 s run.
- **Dive.** A short run (140 steps) is dominated by the fixed cost: the initial check and the
  first linearisation, plus 8 more.
- **The implementer's +31–137 % is reproduced in shape:** +21–52 % on GA and quad manoeuvres,
  and ×2.0–2.4 on the 140-step dive. Their explanation, "re-linearises every 8 steps while they
  change", holds for the quad and the dive but not for the GA.

**Proportionate?**
- About 0.1–0.3 µs per step on the GA models and ≈ +20–50 % on realistic runs is acceptable
  for a check that guards fixed-step results.
- However, R4-1 and R4-2 show that this cost does not buy the coverage the docs claim.

**Cheaper triggers with equal or better coverage (proposed, not implemented):**
1. **Margin-scaled threshold.** Replace the fixed 5 % with an allowed change
   `δ = −ln g_ref / S`, where `S = d ln|R|/d ln|λ|` at the last linearisation (≈ 4.2 for RK4
   at the real-axis boundary).
   - Modes deep inside the region (most normal runs) then tolerate large changes, so fewer
     trigger-driven and periodic re-linearisations are needed.
   - Modes near the boundary trigger on a fraction of a percent.
   - This addresses R4-1, and costs a few flops per step.
2. **No deferral when the predicted state is unstable.** Scale the stored critical λ by the
   change in the watched quantities, e.g. `ρ|v_r|` for aerodynamic damping and Ω for rotors.
   If the prediction gives \|R\| > 1, re-linearise at once instead of waiting for
   `MONITOR_MIN_GAP`.
   - This closes R4-2.
   - It fires only near the boundary, so its cost is bounded.
3. **Forward-difference Jacobian.** 14 instead of 26 RHS evaluations per re-linearisation, which
   removes 46 % of its RHS evaluations; the Schur step is unchanged. The stability check needs only one or two
   significant digits of λ.
4. **Longer periodic interval when far inside.** The 64-step rule produces 86 % of the GA's
   re-linearisations. With option 1 in place, it could be relaxed when g_ref ≪ 1.

### 14.6 Judgements

**(a) R3-3: is validated > max self-contradictory? Recommendation.**
- It is not self-contradictory. `nondim_rate_validated` describes the data (the range over
  which the rate derivatives were checked). `nondim_rate_max` is a numerical safeguard (the
  docs call 0.5 "unsourced"). They are independent, and a user may clamp below the validated
  range on purpose.
- **Flagging is correct and complete:**
  - a clamped sample uses an altered rate, so it is never "validated";
  - when validated ≤ max, every clamped sample was already above the validated bound, so the
    change adds information only in the inverted case;
  - R4-F1 and R4-F2 show the flags for p̂, q̂, r̂ and α̇̂.
- **RC-E1's generator** (max ∈ [0.2, 1.0], validated left at its default 0.25) predates the
  `nondim_rate_validated` field (added in 129986c). It is not unrealistic: a producer who
  tightens the clamp and does not know the new field produces exactly this.
- Rejecting the combination would turn that into a load error for a harmless configuration.
- **Recommendation: keep the implementer's choice (flag, do not reject).**

**(b) Quad stall.**
- **0.84 is correctly sourced.**
- **The 0.39° margin is not physically plausible for a real rotor.** Its cause:
  - the fictional quad hovers at C_T/σ = 0.123 (c̄_l 0.736);
  - its blade is untwisted, so under the model's own uniform-inflow assumption the outer 21 %
    of the blade is above 0.84 in hover (R4-Q3);
  - the stall flag only sees c̄_l and 0.75 R.
- Suspect inputs, in order:
  1. `twist` = 0 (real propellers are strongly twisted, which evens out c_l(r));
  2. `cl_max` = 0.84 from a *symmetric* section applied to a blade whose section is unknown.
     The BET measures θ from zero lift, so a cambered section with the same lift slope would
     be modelled identically and would reach ≈ 1.0–1.25 (SD7003, E387 in the same source);
  3. chord and collective, which set C_T/σ.
- The lift slope 5.7 agrees with the NACA 0009 data (own fit 5.65).
- **The quad has no real section to compare** (R4-Q4).
- Because the quad is a fixed-pitch rotor in hover, α_75 does not depend on Ω or weight. Every
  hover of this quad sits at a·α_75 = 0.812, whatever its mass.
- Recommendation:
  - give the reference quad a sourced twist and section, or document it as an untwisted test
    rotor;
  - do not call it "0.4° below stall" in results meant for users.

**(c) PHYSICS_REVISION = 2: defensible.**
- I searched every worktree under the project root, `origin/main` and all branches. No fixture,
  cache or JSON result carries `physics_revision`.
- `origin/main` has no dynamics crate.
- Before fc99253, nothing recorded the revision (R3-2). So every result that carries "2"
  necessarily comes from fc99253 or later physics. A result produced by 129986c cannot claim
  revision 2.
- Only the pushed `verify/dynamics-r3` branch and this report's §12 text describe 129986c's
  behaviour under the number 2, and §13 says so.
- Keeping 2 is therefore safe. Bumping to 3 at merge would also be clean; it needs
  `test_r3_p2_physics_revision_exposed` and `test_dynamics_recheck_resolution.py:83` updated.
  This is the maintainer's choice; there is no defect either way.

**(d) Test changes (R4-T1).**
- `git diff 129986c fc99253 -- crates/aeroforge-dynamics/tests/ tests/` adds
  `round3_resolution.rs` and the four `verify_r3_*` files and `verify_dynamics_r3_bindings.py`
  (verifier files from b40d911). It also changes `verify_recheck_eom.rs`.
- `b40d911..fc99253`, the implementer's edits to verifier files, has exactly 5 hunks:
  1. `verify_r3_monitor.rs`: the `#[ignore]` line on `r3_m3` removed;
  2. `verify_r3_aero.rs`: the `#[ignore]` line on `r3_f2` removed;
  3. `verify_dynamics_r3_bindings.py`: the strict xfail decorator and the now-unused
     `import pytest` removed;
  4. `verify_recheck_eom.rs`: the RC-E2 header paragraph replaced by a removal note, and the
     imports trimmed;
  5. `verify_recheck_eom.rs`: RC-E2, `old_scheme` and `chans` deleted.
- `rc_e1`'s body is untouched.
- **No assertion was weakened, no tolerance loosened, and no test made vacuous.** The three
  un-marked tests pass for the right reason: `r3_m3` is refused at 5.050 s, `r3_f2` sets both
  flags, and R3-P2 has `physics_revision` in `meta`.
- **RC-E2 deletion is appropriate.** It asserted a withdrawn claim and could never pass.
  `verify_r3_eom::r3_e1` (the corrected table, ±10 %) and `r3_e2` (the cause) replace it, as
  §12.7 recommended.
- Nit: the module docstring of `verify_dynamics_r3_bindings.py` (line 12) still says "(strict
  xfail, defect R3-2)".
- Observation:
  - the implementer's own `m_a` and `m_b` use the \|Δp\| ≤ 1e-2 criterion with a small
    aileron excitation;
  - on the same scenario family, R4-M4's oracle finds accepted runs with growth e^3.6
    (D = 10, j = 1), which \|Δp\| with that excitation cannot see;
  - growth-based criteria are the better test of this contract.

**(e) Documentation.**
- VRS flag (§6): accurate. R4-D1 confirms that a body rate alone sets the flag at zero climb.
- Nit, VRS flag: "any axial descent" is slightly broad. The code requires −2 ≤ x < 0 (or the
  hover-v_h test). A windmill descent with x < −2 at both scalings is not flagged by the VRS
  rule, although in practice the stall rule fires there.
- Suggested-dt text (§9): accurate, and every number reproduces (R4-D2).
- Two inaccuracies in §9 and the limitations list:
  - **Cost sentence.** "10–40 % of the run time of the GA bench models and ≈ 45 % on the quad
    hover doublet" omits the gust and dive cases of §13.2 (+58 % to ×2.4) and the short-run
    fixed cost. Nit.
  - **"A change smaller than the thresholds that still crosses the stability boundary is caught
    at the next scheduled check."** This is incomplete and gives false comfort:
    - a run that ends before that check is accepted (R4-M2: growth ×116, \|Δp\| 0.21 rad/s);
    - the growth before the check is never credited;
    - a change inside the 8-step window that has passed by the deferred check is never caught
      (R4-M4).
    - **Part of defect R4-1/R4-2:** the docs must state this limit until the code closes it.

**(f) UIUC licence and attribution.**
- Nothing was committed (R4-Q6).
- Using one measured value, rounded and cited, does not distribute the data, so the GPL-v2
  conditions on redistribution of the data files do not arise.
- README01.TXT asks products that use the data to "conspicuously state" that it came from the
  UIUC Low-Speed Airfoil Test program. The statement is in a doc comment, the module docs and
  SOURCES.md. That satisfies the letter of a citation but is arguably not "conspicuous" for
  the end product.
- Recommendation (not a defect): add one line to `NOTICE`, or a hand-maintained section of
  the notices, e.g. "Includes a value from the UIUC Low-Speed Airfoil Tests program (Selig et
  al., Summary of Low-Speed Airfoil Data, Vol. 1, 1995; https://m-selig.ae.illinois.edu/)".
  Maintainer's call.

### 14.7 Corrections after the first run

No tolerance or criterion was changed. These changes are corrections of test code.

1. **R4-M2: test bug.** dt was chosen from the worst-\|R\| mode at dt 0.01, which is a
   near-neutral mode (λ ≈ 0), so dt became 2.85·10¹⁵ s and the run was refused by the initial
   check. Fixed to use the stiffest decaying mode (λ₀ = −96.727), as §14.1 intended.
2. **R4-M0: split.**
   - The §14.1 self-check had two parts. Part (a), the eigenvalue check, passed and validates
     the oracle's Jacobian and eigenvalues.
   - Part (b), the RC-A4 refusal at E(k_r) ∈ [ln √2, ln 4], failed with E(k_r) = 1.64.
   - I had expected (b) to pass. Its failure is the same held-linearisation lag as R4-M2, so it
     is a finding about the crate, not about the oracle. It is now a separate test,
     `r4_m0b_…`, with the criterion unchanged, under defect R4-1.
3. **R4-M0 (b): informative print added.** It shows the crate's message λ, \|R\| and airspeed.
   No assertion changed.

### 14.8 Defects and observations

| ID | Severity | Location | Description | Test |
|---|---|---|---|---|
| R4-1 | medium | `src/sim.rs` `Schedule::moved`, `MONITOR_REL_CHANGE`, `MONITOR_MAX_GAP` | The fixed 5 % thresholds are not tied to the stability margin. Near the boundary, \|R\| changes ≈ 4× faster than λ, so a sub-threshold change, or a trend between triggers, leaves growth uncounted until the next trigger, the 64-step check or the rate backstop. Accepted runs exceed the factor-2 contract: ×116 with \|Δp\| 0.21 rad/s (4.5 % headwind step), ×76 (4.5 % airspeed plus 4.5 % density), ×10 (4 m/s² ramp), ×4.4 (the RC-A4 dive itself). **Fix:** a margin-scaled threshold (§14.5, option 1), or a cheap per-step prediction of \|R\| | `verify_r4_monitor.rs::r4_m0b_…`, `r4_m2_…`, `r4_m3_…` (`#[ignore = "defect R4-1 …"]`) |
| R4-2 | medium | `src/sim.rs` `StabilityMonitor::before_step` (`pending_since`, `MONITOR_MIN_GAP`) | A change detected inside the 8-step gap is linearised only at the 8th step, at that step's state. (i) A gust that starts and ends inside the window is never counted: E up to 3.64 accepted. (ii) The credit-back counts a lasting change correctly, but it can refuse only at the deferred check, so runs ending before it are accepted: E up to 3.645. (iii) A 1 − cos gust peak inside the window is never linearised: E up to 2.65. 34 of 78 phase/shape scenarios fail; no false positive. **Fix:** re-linearise at once when the predicted \|R\| exceeds 1 (§14.5, option 2) | `r4_m4_gusts_at_every_phase` (`#[ignore = "defect R4-2 …"]`) |
| R4-3 | low | `src/sim.rs` `Schedule` | The trigger omits Jacobian inputs: the speed of sound (Mach axes), altitude in propulsion tables, \|g\| and the NED direction of g, and the wind and density gradients. Reachable only with custom environments. Demonstrated: a ×0.5 speed-of-sound change at unchanged ρ is accepted with E = 7.46 | `r4_m1_…` (`#[ignore = "defect R4-3 …"]`) |
| R4-4 | low | `src/rotor.rs` `CL_MAX_DEFAULT_MIN_RE` | The 2·10⁵ threshold is the lowest Re of McCroskey Fig. 13, a data-range edge and not where 1.7 becomes representative. Fig. 13 reaches ≈ 1.7 only near 10⁷. Rotors with 2·10⁵ ≤ Re_75 ≲ 3·10⁶ (larger drones, eVTOL propellers) use the default unflagged, ≥ 26 % too high at 10⁶. **Fix:** raise the threshold (e.g. to where the upper curve reaches 1.5, ≈ 3·10⁶), or flag every rotor without `cl_max` | `verify_r4_rotor.rs::r4_q5_…` (`#[ignore = "defect R4-4 …"]`) |

Observations (no defect):
- **O-R4-1.** The fictional reference quad is untwisted and loaded at C_T/σ = 0.123. With
  0.84, its tip is stalled in hover under the model's own assumptions, and the 0.75 R stall
  flag cannot see it (§14.6 b).
- **O-R4-2.** Since R3-1, any control change re-linearises. The R3-M2 refusal time now depends
  on the timing of an unrelated aileron pulse (3.600–3.725 s). This is expected, and the runs
  ending at the refusal time stay within 6.5e-4 rad/s.
- **O-R4-3.** UIUC attribution is a citation, not a conspicuous notice (§14.6 f).
- **O-R4-4.** Monitor documentation (§9 and limitations) overstates coverage (§14.6 e). It
  should be corrected together with R4-1 and R4-2, or before merge if they are deferred.
- **O-R4-5.** Environment: `uv sync` placed this worktree's `.venv` on a uv-managed CPython
  inside another worktree's cache (`.worktrees/desktop/desktop/.cache/python/…`). The venv
  breaks if that worktree is removed.

### 14.9 Status and merge recommendation for PR #30

| Component | Status |
|---|---|
| Monitor redesign (R3-1) | **R3-1 itself fixed** (`r3_m3` refused 2 steps after the gust; density and control triggers work). The trigger set is incomplete only for custom environments (R4-3, low). **Coverage gaps R4-1 and R4-2 (medium)**: the factor-2 contract is not met within a 5 % band or the 8-step window, so accepted runs reach ×4–×116 growth. Cost +17–52 % on realistic runs (×2–2.4 on very short runs), mostly from the 64-step rule and per-step sampling |
| R3-3 (clamped ⇒ unvalidated) | **verified** (R4-F1, R4-F2); keep flagging, do not reject |
| R3-2 (revision recorded) | **verified** (round-3 tests pass); keeping 2 is defensible |
| Low-Re `cl_max` (O-R3-1) | **0.84 verified** against the source. The flag threshold is mis-justified (R4-4, low). The reference quad's hover margin is an artefact of its fictional untwisted blade (O-R4-1) |
| Test changes | **legitimate**: no weakening, and RC-E2's removal is correct |
| Docs | numbers accurate. The monitor-coverage sentence must be corrected (O-R4-4) |

**Recommendation: merge, after a documentation correction, with follow-up issues.**
- R4-1 and R4-2 are coverage gaps of a safety check that round 2 did not have at all, and
  they are of the same kind as R3-1, which round 3 accepted with a follow-up issue.
- No defect here changes the physics of a run that is accepted for the right reasons. All
  round-3 and implementer tests pass.
- Before merge:
  1. **Correct docs §9 and the limitations list.** State that a fixed-step run can be accepted
     with up to ≈ 63 steps of uncounted growth after a sub-threshold change, and with up to 7
     after a change inside the 8-step gap. State that `error_estimate` or Dopri5 is required
     for gusty or accelerating runs.
  2. Open issues for R4-1 … R4-4, and reference them from the four `#[ignore]` reasons.
- Before any gust, turbulence or Monte Carlo work that uses fixed-step integrators:
  fix R4-1 and R4-2 (§14.5 options 1–2). Those options would also reduce the cost.

Files added by this re-check:
- `crates/aeroforge-dynamics/tests/verify_r4_monitor.rs`
- `crates/aeroforge-dynamics/tests/verify_r4_aero.rs`
- `crates/aeroforge-dynamics/tests/verify_r4_rotor.rs`

## 15. Implementer resolution of round 4 (added by the implementer, not by a verifier)

- **Date:** 2026-12-10. **Branch:** `feat/dynamics`, fc99253 fast-forwarded to
  `verify/dynamics-r4` (446365f), then the changes below.
- **Environment:** this worktree's own `target/` and `.venv` (neither copied); macOS arm64.
  Timing copies were made with `git archive` / `git ls-files` into `target/r4ab/` with
  separate `CARGO_TARGET_DIR`s.
- **Rule followed:** verifier tests were changed only to remove the `#[ignore]` lines of the
  defects fixed here (R4-1 on `r4_m0b`, `r4_m2`, `r4_m3`; R4-2 on `r4_m4`; R4-3 on `r4_m1`;
  R4-4 on `r4_q5`). No verifier assertion, tolerance or test body was changed. One round-1
  verifier test now fails because of an inherent conflict with `r4_q5`; it was **not** edited
  (§15.7).

### 15.1 Summary

| Defect | Fix | Tests |
|---|---|---|
| R4-1 (medium) | Margin-scaled re-linearisation allowance: the summed relative change of the watched quantities may not exceed a third of each decaying mode's radial distance to the stability boundary (stable modes), or `ln|R|/(3|S|)` (amplified modes), capped at 5 % (§15.3) | `verify_r4_monitor::r4_m0b`, `r4_m2`, `r4_m3` pass (ignores removed); new unit test `sim::monitor_tests::r4_1_margin_scaled_allowance` |
| R4-2 (medium) | No minimum gap: re-linearisation happens at once, at the step where the change is seen; `pending_since` and the credit-back are removed | `r4_m4_gusts_at_every_phase` passes: 0 of 78 too late, 0 too early (ignore removed) |
| R4-3 (low) | Trigger also watches speed of sound, altitude (scale = smallest propulsion-table altitude spacing, else 10 km), gravity in body axes including magnitude, and the spatial wind gradient (§15.4) | `r4_m1` passes (ignore removed); new `sim::monitor_tests::r4_3_trigger_inputs`, `r4_3_altitude_scale_from_propulsion_breakpoints` |
| R4-4 (low) | `CL_MAX_DEFAULT_MIN_RE` = 2.5·10⁶, read from McCroskey Fig. 13: the Re at which 1.7 comes within 10 % of the upper bounding curve (§15.7) | `verify_r4_rotor::r4_q5` passes (ignore removed); `round3_resolution::l_b` passes at the new switch. **Conflict:** `verify_eom::verify_linearisation_against_own_jacobian_body_and_wind_axes` now fails (§15.7) |
| Cost | Forward-difference Jacobian (14 instead of 26 evaluations), eigenvalue error shown in §15.5 | Cost table §15.6 |
| O-R4-1 (quad) | Documented in docs §6: the 0.39° margin is an artefact of zero twist and the assumed symmetric section; geometry unchanged | — |
| O-R4-3 (UIUC) | Conspicuous line added to `NOTICE` (hand-maintained; `THIRD_PARTY_NOTICES.md` is generated from third-party files only and is unchanged) | notices check in the gate |
| O-R4-4 (docs) | §9 and the limitations list rewritten: the new rule, what can still go uncounted, `error_estimate` or Dopri5 for gusty or accelerating runs, corrected cost sentence; VRS wording nit fixed in §6 | — |

### 15.2 Oracle acceptance table (verifier's per-step growth oracle, criteria of §14.1)

Too late = accepted with `E(end) > ln 4`, or refused with `E(k_r − 1) > ln 4`.
Too early = refused with `E(k_r) < ln √2`. Before = fc99253 (as in §14.4, re-run here);
after = this resolution (forward-difference Jacobian).

| Case | Runs | Before: too late / too early | After: too late / too early | After: E range |
|---|---|---|---|---|
| M0b RC-A4 dive, dt 0.025 | 1 | 1 / 0 (refused at 3.700 s, E(k_r) 1.64) | 0 / 0 (refused at 3.525 s, E(k_r) 0.73) | 0.73 |
| M1 speed of sound ×0.5 below 999.8 m | 4 | 4 / 0 (E up to 12.1) | 0 / 0 | 0.96 |
| M2 control (no change) | 4 | 0 / 0 | 0 / 0 | 0 |
| M2 airspeed +4.5 % | 4 | 4 / 0 (E up to 4.89) | 0 / 0 | 0.74 |
| M2 airspeed +4.5 %, density ×1.045 | 4 | 4 / 0 (E 4.67) | 0 / 0 | 0.94 |
| M3 ramp 0.5 m/s² | 1 | 0 / 0 | 0 / 0 | 0 |
| M3 ramp 1 m/s² | 1 | 0 / 0 | 0 / 0 | 0 |
| M3 ramp 2 m/s² | 1 | 0 / 0 | 0 / 0 | 0.69 (accepted) |
| M3 ramp 4 m/s² | 1 | 1 / 0 (E 2.46) | 0 / 0 | 0.77 |
| M4 gusts, 6 shapes × 13 phases | 78 | 34 / 0 | **0 / 0** | 0.74–1.15 (refusals) |

Every refusal after the fix has own growth E(k_r) in [0.73, 1.15], inside [ln √2, ln 4] =
[0.35, 1.39]; the accepted runs end with E ≤ 0.69 (M3 at 2 m/s², < ln 2).

### 15.3 R4-1 / R4-2: the two approaches, evaluated by the oracle

Three variants were built behind a temporary switch (removed before commit) and run on all of
`verify_r4_monitor` with the central-difference Jacobian:

| Variant | M0b | M1 | M2 (8 runs with a change) | M3 | M4 (78) | Result |
|---|---|---|---|---|---|---|
| (a) margin-scaled allowance, immediate re-linearisation | ok (0.73) | ok | 0 too late | 0 too late | 0 / 0, refusals E 0.74–1.15 | **pass** |
| (b) fixed 5 % per quantity, immediate, plus per-step re-linearisation while the held \|R\| > 1 or the accumulated growth > ln 2 / 2 | ok (0.73) | ok | **8 too late** (E 2.49–4.89) | 0 too late | 0 / 0, refusals E 0.95–1.26 | fail |
| (a) + (b) | identical to (a) in every case | | | | | pass |

Why (b) cannot work alone: in R4-M2 the held linearisation predicts |R| = 0.96 (< 1), the
4.5 % step is under every 5 % threshold, and so nothing triggers until the 64-step check. A
prediction from the held linearisation cannot see a change that the held linearisation does
not contain. (a) sees it because near the boundary (dt·λ = −2.76) the allowance is 0.3 %.
(a) + (b) gave exactly the same oracle results as (a), so the extra rule was not kept.

The allowance (`mode_allowance` in `src/sim.rs`), for each decaying mode `z = dt·λ`:
- stable mode: `(s* − 1)/3`, `s*` the radial scale at which `|R(s*z)| = 1`, by bisection on
  [1, 1.15] (a mode still stable at 1.15 does not constrain). Radial, because aerodynamic
  eigenvalues scale roughly with V, ρV, √ρ·V or Ω; this is exactly the margin the verifier's
  M2/M3 cases probe. The bisection uses `ln|R|` computed as `½ ln1p(2 Re w + |w|²)`,
  `w = R − 1`, which stays accurate for |z| → 0 (a naive `ln|R|` returns 0 at z = −10⁻¹⁷ and
  would make the allowance 0);
- amplified mode: `ln|R| / (3 |Re(z R'(z)/R(z))|)` — the true growth then stays within a
  third of the held growth (first order), so a refusal at a held ln 2 means a true growth in
  ≈ [0.46, 0.92] (*corrected for issue #85 F3*: first stated as ≈ [0.52, 1.04], which takes the
  error as a third of the true growth); measured by the oracle: 0.73–1.15 at refusal (the held
  exposure at refusal exceeds ln 2 by up to one step's growth, and the bound is first order);
- at most `MONITOR_REL_CHANGE` = 5 %. Far from the boundary (GA at dt 0.01, |dt·λ| ≤ 0.1) the
  cap applies and the rule behaves like round 3 without the gap.

The changes are **summed** (velocity/rates, ρ, a, g_b, h, wind gradient, largest control):
changes in the same direction (airspeed and density both scale the roll subsidence) add.
Unit test `r4_1_margin_scaled_allowance` checks the allowance against an own real-axis RK4
boundary (bisection on the polynomial, −2.785293563), an own finite difference of
`ln|R(sz)|`, and the small-|z| limit.

### 15.4 R4-3: added trigger inputs

`Schedule` now records ρ and a from the environment's atmosphere, the altitude, `C_bn·g(p)`
and `∂w/∂p` (three forward differences of the wind field, 1 m). Their relative changes are
`|Δa|/a`, `|Δh|/h_s` (`AircraftDynamicsModel::altitude_scale`: the smallest
altitude-breakpoint spacing of the propulsion tables, which are multilinear in altitude, else
10 km = 500 m per 5 %, about the density's own 5 % near sea level), `|Δg_b|/|g_b|` (replaces
the unit-direction test; it also sees magnitude) and `‖ΔG‖_F/|λ_crit|` (the gradient adds to
the Jacobian, so it is measured against the eigenvalue it could move). Custom force elements
and other time-varying environment parameters remain covered by the 64-step check only (docs
§9 says so). R4-M1 now refuses with own growth 0.96 (was accepted at up to e^7.5).

### 15.5 Forward-difference Jacobian: eigenvalue error

Own comparison (scratch test, not committed), the crate's model `rhs` over the 13 rigid
states, forward step `√ε·max(|x|,1)` against central step `ε^{1/3}·max(|x|,1)`; for scale, the
central result is also compared with a central step ten times smaller.

| State (dt) | max \|λ_fwd − λ_cen\|/\|λ\| (\|λ\| > 10⁻³) | central vs central(h/10) | max \|Δ\|R(dt·λ)\|\| | stiffest decaying λ (central) |
|---|---|---|---|---|
| GA trim 50 m/s, 1000 m (0.01) | 1.3·10⁻⁸ | 7.6·10⁻¹¹ | 6.0·10⁻¹⁰ | −9.6247 |
| stiff-roll GA RC-A4 dive at t = 3.5 s (0.025) | 4.8·10⁻⁷ | 2.5·10⁻⁹ | 5.5·10⁻¹¹ | −112.669 (error 2.4·10⁻¹⁵) |
| quad hover 100 m (0.005) | 2.3·10⁻⁶ | 3.3·10⁻⁸ | 2.5·10⁻⁹ | −0.8449 |

The smallest margin the rule must resolve is ≈ 10⁻² in `ln|R|` (R4-M2, dt·λ = −2.76:
ln|R| = −0.038), so the forward-difference error is ≈ 10⁶ times smaller than what matters.
The worst relative errors are on slow modes, not on the stiff modes that set the step limit.
`r4_m0` (a) (crate λ vs own λ to 10⁻³) still gives 4.97·10⁻⁷, and every oracle result of §15.2
is identical with central and forward differences. Adopted for both the initial check and the
monitor.

### 15.6 Cost

Interleaved: 4 rounds × {fc99253 = old, new with central differences, new with forward
differences, new with the monitor disabled = off}, each a minimum of 9 runs; release builds
from separate source copies, binaries checked to differ (MD5). Host load average 14.6–14.7
(1 min) during the runs; ratios are the range over the 4 rounds.

| Case | off (ms) | old/off | new-central/off | **new (forward)/off** | new/old | forward/central |
|---|---|---|---|---|---|---|
| GA trimmed, 60 s, dt 0.01 | 3.04 | 1.15–1.39 | 1.13–1.51 | **1.13–1.40** | 0.97–1.03 | 0.92–1.00 |
| GA doublet + 3211, 60 s, dt 0.01 | 3.08 | 1.30–1.44 | 1.49–1.72 | **1.36–1.54** | 0.99–1.07 | 0.79–0.95 |
| GA 12 m/s gust at 5 s, 10 s | 0.52 | 1.35–1.68 | 1.83–2.46 | **1.71–2.24** | 1.21–1.38 | 0.83–1.01 |
| stiff-roll GA dive, 3.5 s, dt 0.025 | 0.10 | 1.42–1.88 | 4.22–6.07 | **3.68–4.57** | 2.38–3.10 | 0.75–1.05 |
| quad hover, 10 s, dt 0.005 | 1.44 | 1.02–1.29 | 1.17–1.37 | **0.93–1.24** | 0.90–0.97 | 0.76–1.00 |
| quad hover doublets, 10 s | 8.79 | 1.42–1.49 | 1.57–1.69 | **1.36–1.44** | 0.93–0.99 | 0.82–0.88 |

Re-linearisations after t = 0 (instrumented copy, one run each): GA trimmed 93 periodic / 0
triggered; GA manoeuvre 87 / 51; gust 5 / 60; dive 0 / 49 (of 140 steps: it approaches the
boundary, where the allowance shrinks, by design); quad hover 31 / 0; quad doublets 3 / 144.
With forward differences the new monitor costs about what round 3 cost on steady and
manoeuvring runs, more on the gust run (immediate re-linearisation during the gust instead of
a deferred one) and ×2.4–3.1 of round 3 on the 0.1 ms dive, which is the case it exists for.
The 64-step rule was kept unchanged.

### 15.7 R4-4: Fig. 13 re-read, threshold, and a verifier-test conflict

**Reading.** [MCCROSKEY1987] PDF (SHA-256 9d392eb4…5f99ef, as the verifier's), page index 11
rendered at 300 dpi with PyMuPDF; Fig. 13 ("Maximum lift vs. Reynolds number; Groups 1-2, no
trip; M < 0.25"). Axes calibrated on the printed ticks (C_L 0 … 1.75: 8 ticks, linear fit
residual ≤ 2.1 px at 614 px per unit; Re: 10⁶ and 10⁷ ticks 553 px apart, minor ticks at 3·10⁵
and 4·10⁵ fall where the log scale puts them). Both bounding curves were traced column by
column where no data symbol overlaps them:

| Re | 2·10⁵ | 10⁶ | 2·10⁶ | 2.5·10⁶ | 3·10⁶ | 4·10⁶ | 5·10⁶ | 7·10⁶ | 10⁷ |
|---|---|---|---|---|---|---|---|---|---|
| upper curve | ≈ 1.00 | ≈ 1.28 | 1.49 | 1.55 | 1.58 | 1.63 | 1.66 | 1.69 | 1.71 |
| lower curve | ≈ 0.87 | ≈ 1.16 | 1.35 | ≈ 1.41 | ≈ 1.45 | 1.50 | 1.53 | 1.56 | 1.58 |

(≈: symbols overlap the curve; ±0.03.) The verifier's readings (§14) agree within 0.05; mine
are ≈ 0.04 higher on the upper curve at 2–3·10⁶.

**Threshold.** Tolerance stated before choosing: the default 1.7 may exceed the upper curve
by at most **10 %**. 1.7/1.10 = 1.545 is reached at Re = **2.50·10⁶** (traced). Below it the
default exceeds every Fig. 13 value by more than 10 % (14–26 % at 2·10⁶, 33–47 % at 10⁶,
70–95 % at 2·10⁵). Above it, up to ≈ 8·10⁶, the default still exceeds the upper curve by up to
10 % and the lower curve by up to ≈ 20 %, unflagged; docs §6 state this. Recorded in
`rotor::CL_MAX_DEFAULT_MIN_RE`, `flags::ROTOR_CL_MAX_DEFAULT_LOW_RE`, docs §6 and SOURCES.md
[MCCROSKEY1987].

**Conflict (not edited).** `verify_eom.rs::verify_linearisation_against_own_jacobian_body_and_wind_axes`
(round 1) asserts `ev.flags & !ROTOR_VALIDITY == 0` at its operating point as a precondition
("away from θ = ±90° and from the rotor's zero-thrust switch"). Its random model has a rotor
with R = 0.6 m, c = 0.06 m, Ω = 600 rad/s, no `cl_max`, at 1500 m: Re_75 ≈ 9.7·10⁵. The
round-4 test `r4_q5` requires exactly this situation (a rotor without `cl_max` at
Re_75 = 10⁶) to be flagged. No threshold can satisfy both: any threshold above 10⁶ flags the
round-1 rotor. The flag is advisory (it changes no force or moment), so the round-1 test's
purpose — a smooth operating point — is unaffected; its mask predates the flag. I believe the
round-1 precondition is stale and should also mask `ROTOR_CL_MAX_DEFAULT_LOW_RE` (one line).
Per the rules I did not edit it; it is the only failing test, and the gate fails on it
(§15.10).

### 15.8 Documentation and notices

- docs §9: the trigger, the allowance, the evaluation pointer, **what can still go uncounted**
  (non-radial motion beyond the allowance; eigenvalues moving faster than the watched
  quantities, e.g. at table breakpoints or switches; unwatched inputs such as custom elements
  or other time-varying environment parameters, caught only by the 64-step check, so a run
  ending before it is accepted; disturbances shorter than one step), and that gusty or
  accelerating runs should use `error_estimate: true` or Dopri5. The cost sentence was
  replaced by the §15.6 numbers including the gust and dive cases. RC-A4 example updated
  (3.525 s). The limitations list says the same in short.
- docs §6: VRS wording "any axial descent" → "−2 ≤ x < 0 (or the hover-v_h test)" with the
  windmill-descent remark; the quad stall-margin note (0.39° = artefact of twist 0 and the
  assumed symmetric section, outer ≈ 21 % above 0.84, geometry unchanged, do not quote as
  "0.4° below stall").
- `NOTICE`: a UIUC Low-Speed Airfoil Tests line naming the value, the source and the URL.
- Not changed: the verifier's docstring nit in `tests/verify_dynamics_r3_bindings.py`
  line 12 ("strict xfail") — a verifier file.

### 15.9 PHYSICS_REVISION

Kept at 2, history extended in `lib.rs`: the round-4 changes (refusal times; the low-Re flag
now below 2.5·10⁶) are folded in before the merge, as round 3's were. Unlike round 3, results
produced at fc99253 on the PR branch also carry 2 with the round-3 behaviour; if any were
kept, bump to 3 at merge (this needs the round-3 verifier's `test_r3_p2_physics_revision_exposed`
and `test_dynamics_recheck_resolution.py:83` updated). Maintainer's call.

### 15.10 Gate

`bash scripts/check.sh` **fails** at `cargo test`, on the single round-1 verifier test of
§15.7 (`set -e` stops the script there). fmt and clippy passed before it. The steps after it
were run separately with the same commands: `cargo test --workspace --locked --no-fail-fast`
286 passed, 1 failed (that test), 8 ignored (pre-existing `aeroforge-core` defect markers
D1, D3, D5–D9; none in `aeroforge-dynamics`); uv sync, ruff, pytest (91 passed), cargo deny,
licence audit, notices check and pip-audit (no known vulnerabilities) all passed. The gate
turns green once the maintainer resolves the §15.7 conflict, e.g. by adding
`flags::ROTOR_CL_MAX_DEFAULT_LOW_RE` to that test's mask.

## 16. Round-5 re-check (fifth independent verifier)

- **Verifier:** a review agent that is neither the implementer nor any earlier verifier.
- **Date:** 2026-12-10.
- **Branch:** `verify/dynamics-r5`, created from `origin/feat/dynamics` at 60a77d0.
- **Scope:** 60a77d0 against fc99253 (§15).
- **Environment:** fresh worktree; its own `target/` and `.venv` were built here and not copied;
  macOS arm64.
- **Rule followed:** §16.1 (expectations and tolerances) was written and committed before any
  crate test or timing was run. The only things run before it were the build and an own
  scratch script that evaluates the stability polynomials (numbers in §16.1 (A)). Corrections
  made after a first run are listed in §16.8.

### 16.1 Expectations and tolerances (written before running)

**Oracle.** The round-4 per-step growth oracle (§14.1) is reused unchanged:
- own central-difference Jacobian of the public `rhs` at every step;
- `E(k) = Σ max(0, ln g_i)`;
- **too late:** accepted with `E(end) > ln 4`, or refused with `E(k_r − 1) > ln 4`;
- **too early:** refused with `E(k_r) < ln √2`.

Targets for every scenario: 0 too late, 0 too early. Tests go in
`crates/aeroforge-dynamics/tests/verify_r5_monitor.rs` and `verify_r5_fd.rs`.

**(A) Is "a third" justified? Own derivation (code reading and own polynomial evaluation).**

The monitor holds `ln|R(z)|`, with `z = dt·λ`, between linearisations. Under a relative change
`ε` of λ in direction `e^{iφ}`, to first order,

  `Δ ln|R| = Re( (R'(z)/R(z)) · z · ε · e^{iφ} )`.

The radial sensitivity is `S = Re(z R'/R)`. The worst direction gives `|z R'/R| = |S|/cos θ`,
with `θ = arg(z R'/R)`.

**RK4 on the real axis.**
- At the boundary `z* = −2.785293563`, `R(z*) = +1` and `R' = R − z⁴/24`, so
  `S = z*·R'(z*) = 4.1993`. This is the "≈ 4× faster" of §14.
- Heun and Euler have `S = 2` at their real boundary `−2`.

**What the rule guarantees.** Let `k` be the ratio `|Δλ|/|λ|` over the watched relative change
`r`.
- **Stable mode.** The allowance is `δ = (s* − 1)/3 ≈ |ln g|/(3S)`, so a mode cannot reach the
  boundary before the trigger fires as long as the radial motion satisfies `k < 3`.
- **Amplified mode.** The allowance is `δ = ln g/(3|S|)`, so `true/held ≤ 1 + k/3` and
  `≥ 1 − k/3` (first order).
- The oracle's **too-late** criterion (true ≤ 2 × the held refusal level) therefore holds for
  `k ≤ 3`.
- The **too-early** criterion (true ≥ ½ × held) holds only for `k ≤ 1.5`, a tighter margin.
- Own numerical check on a polar grid of amplified modes, exact `ln|R|`, radial motion within
  the allowance (`k = 1`): `true/held ∈ [0.640, 1.336]`. With `k = 3` the maximum is 2.02.

**Arbitrary direction of eigenvalue motion (complex modes, non-radial change).**
- Near the boundary the effective safety factor is `3 cos θ`.
- Own boundary trace of RK4 over the left half-plane (20 001 rays, bisection): the minimum of
  `3 cos θ` is **2.40**, at the imaginary-axis crossing `z = 2.828i`. There `z R'/R` is
  7.11 + 5.34i, with radial `S` = 7.11 and worst `|·|` = 8.89. The maximum is 3.00, on the
  real axis.
- So for RK4, "a third" guarantees the too-late criterion for any direction of motion with
  `|Δλ| ≤ 2.4·r·|λ|` (first order).
- **For Euler and Heun this does not hold.** Their boundary is tangent to the imaginary axis
  at the origin, and `3 cos θ → 0` (min 3·10⁻⁴ and 0 on the traced rays). The radial
  allowance gives no protection there against non-radial motion of lightly damped modes.
  This is expected to be a documentation point, not a reachable defect at realistic
  dt·|λ|, because those modes are amplified anyway for Euler.

**Allowance at representative points (own).**

| z = dt·λ (real) | −2.5 | −2.7 | −2.76 | −2.78 | z* | −2.79 | −2.85 | −2.9 | −3.0 |
|---|---|---|---|---|---|---|---|---|---|
| allowance | 3.80 % | 1.05 % | 0.305 % | 0.063 % | **0** | 0.056 % | 0.76 % | 1.33 % | 2.43 % |

**Consequence (expected thrashing).**
- The allowance goes to 0 at the boundary from both sides.
- A run at exactly the largest stable dt that the refusal message suggests puts the critical
  mode on `|R| = 1`, so the allowance is ≈ 0 (bisection resolution 1.4·10⁻¹⁰).
- Any numerical drift then gives `r > allowed`, so the monitor re-linearises **every step** of
  a steady, trimmed run.
- This is expected to be reproducible and to be a cost defect, low (§16.1 E).

**(B) R4-1 checks (`verify_r5_monitor.rs`).** The stiff-roll GA (`Cl_p` ×10) unless stated
otherwise.

| ID | Check | Expectation |
|---|---|---|
| R5-M0 | Re-run the round-4 oracle tests `verify_r4_monitor` (M0–M4) at 60a77d0 | reproduce §15.2: 0 too late and 0 too early. Refusal E in [0.73, 1.15]; M3 at 2 m/s² accepted with E 0.69 |
| R5-M1 | Headwind ramps 0.25, 0.5, 1, 2, 4, 8, 16 m/s², from t = 0.5 s, up to +20 m/s and then held. Run at dt 0.025 (trim z = −2.42) and at dt with trim z = −2.70 | pass (radial, k ≈ 1). At 8 and 16 m/s² the mode moves 0.4–0.8 % per step, more than the allowance, so it is re-linearised every step. The oracle also samples at step starts, so expect pass |
| R5-M2 | Mode crosses the boundary and returns: sinusoidal headwind ±3 m/s (±6 %) with period T ∈ {2, 5, 10, 20} s, trim z = −2.70; runs end at ¼, ½, 1 and 2 periods | pass |
| R5-M3 | Combined changes, each at 0.9 × its own allowance, right after a linearisation, at trim z = −2.76 (allowance 0.305 %): airspeed, density, speed of sound, and an elevator step. Also airspeed up with density down, where λ ∝ ρV is unchanged | pass. The terms are summed, so the trigger fires; the opposite-sign case triggers too (conservative, cost only) |
| R5-M4 | Complex pair near the boundary: GA with `Cm_alpha` × K and `Cm_q` scaled so that the short-period pair sits near the RK4 boundary at a near-imaginary angle. Attack 1: density-only step (non-radial: damping ∝ ρ, frequency ∝ √ρ). Attack 2: airspeed step | pass (non-radial factor ≥ 2.4 > the ≈ 1.1–1.3 that density gives) |
| R5-M5 | Several modes near the boundary at once: the M4 model with `Cl_p` scaled so that roll and the short period are both at \|R\| ≈ 0.97; a 1-cos gust and a ramp | pass (the allowance is the minimum over modes) |
| R5-M6 | Run at the refusal's suggested dt (largest stable dt), trimmed, no input | oracle pass (E = 0, or a refusal that is not too early). The thrash itself is measured in (E) |

**(C) R4-2 and R4-3 (code reading, then tests where reachable).**
- **R4-2.** There is no minimum gap now. The remaining deferral paths I expect from the code:
  1. a disturbance shorter than one step (documented);
  2. a failed Schur iteration, which holds `ln g = 0` and a 5 % allowance until the next
     trigger or 64 steps (documented "no check is made at that point");
  3. the 64-step rule for unwatched inputs (documented).

  Expected: no undocumented deferral.
- **R4-3, own derivation of the Jacobian's inputs** from `AircraftDynamicsModel::evaluate`
  and the elements (`aero.rs`, `propulsion.rs`, `rotor.rs`):
  - v_r (wind at p, t), ω, `C_bn g(p)`, ρ(h), a(h) (Mach, aero tables, validity clamp);
  - h (propulsion only, `propulsion.rs:154`);
  - temperature (rotor Re: a flag only, no force);
  - effective controls.

  The position columns also contain `∂w/∂p`, `∂g/∂p`, `∂ρ/∂h` and `∂a/∂h`. Of these, only
  `∂w/∂p` is watched, so a custom atmosphere or gravity whose gradient changes without its
  value changing is unwatched. These enter slow (position) modes only. Expected: an
  observation, not a defect. No element reads `ctx.t`.
- **Altitude scale with uneven spacing.**
  - Using the minimum spacing is conservative in spacing. It over-triggers in coarse
    intervals, which costs only time.
  - It is not tied to how much the tabulated derivatives change between breakpoints. Within
    an interval, `∂T/∂V` is linear in h, so its relative change over Δh is
    `(Δh/Δh_i)·|T'_{i+1} − T'_i|/|T'|`, which can exceed `Δh/Δh_i` by the breakpoint ratio.
  - Thrust derivatives enter only slow modes, so this is expected to be an observation.
  - A pathological spacing (for example two breakpoints 1 m apart) makes every climb
    re-linearise often (cost only).
- **Wind gradient.**
  - `‖ΔG‖_F/|λ_crit|` is the right scale for the critical mode: the eigenvalue shift caused by
    the gradient coupling is O(‖ΔG‖).
  - It is not the right scale for a slower mode that does not set the allowance. That is
    harmless unless that slow mode is near the boundary, in which case it would set the
    allowance.
  - Expected: sound.
- **|g|.** Watched through `|Δg_b|/|g_b|`. Expected: sound.

**(D) Forward differences (`verify_r5_fd.rs`).**
- Own reimplementation of the crate's forward scheme (step `(x + √ε·max(|x|,1)) − x`, 14
  evaluations of the public `rhs`) against a central reference (step `ε^{1/3}·max(|x|,1)`),
  with central at h/10 for scale.
- The reimplementation is validated against the λ printed in the crate's initial-check
  message, to the printed digits.
- Cases:
  1. GA trim;
  2. RC-A4 dive state at 3.5 s;
  3. quad hover;
  4. quad in edgewise forward flight at 8 m/s (regula-falsi inflow solve, converged to
     rounding);
  5. quad in slow descent (VRS branch);
  6. a state at an aero validity clamp (kink).
- Expected:
  - smooth cases (1–5): max relative eigenvalue error ≤ 1·10⁻⁵ (|λ| > 10⁻³), and
    `|Δ|R(dt·λ)||` ≤ 1·10⁻⁷. The implementer's claims (≤ 2.3·10⁻⁶ and ≤ 2.5·10⁻⁹) should
    reproduce on 1–3;
  - kink case (6): O(0.1–1) relative on the affected modes for **both** schemes, so
    "eigenvalue" is undefined there. This falls under the documented "switch" limitation and
    is not a forward-difference defect;
  - near-boundary relevance: an eigenvalue error of 10⁻⁵ relative is ≈ 4·10⁻⁵ in `ln|R|`. That
    is ≥ 100× below the 0.3 % allowance at z = −2.76, but it is comparable to the allowance
    within ≈ 10⁻⁵ of the boundary, where the rule re-linearises every step anyway.

**(E) Cost (scratch, not committed).**
- Release copies made with `git archive` in separate `CARGO_TARGET_DIR`s, with MD5 checked:
  - fc99253 ("old");
  - 60a77d0 ("new");
  - 60a77d0 with `filter(|_| false && n > 0)` ("off");
  - 60a77d0 with a static counter in `relinearise` ("cnt").
- Interleaved over 4 rounds, minimum of 9 per case.
- Cases:
  - the implementer's six (§15.6);
  - GA in sum-of-sines turbulence (σ ≈ 1.5 m/s per axis), dt 0.01;
  - stiff-roll GA in the same turbulence at dt 0.025;
  - stiff-roll GA trimmed at the suggested boundary dt (R5-M6).
- Expected:
  - new/off within ±30 % of the implementer's ranges on their cases;
  - turbulence at dt 0.01: frequent triggers, because the 5 % cap is comparable to
    σ/V ≈ 3 %, so ≥ 1 re-linearisation per 10 steps (new/off ≈ 1.5–3);
  - boundary dt: **one re-linearisation per step**, so new/off ≈ 5–15 (a cost defect, low).
- Also a microbenchmark of one re-linearisation's parts (14 RHS evaluations vs the 13 × 13
  Schur), to size cheaper alternatives. Expected: Schur dominates for the GA, RHS for the
  quad.

**(F) R4-4: re-digitise McCroskey 1987 Fig. 13.**
- Source: NTRS 19880002254, own download, its own empty directory, SHA-256 compared with
  §14.2 and §15.7; rendered with pypdfium2 via `uv run --no-project --with`. The axes are
  calibrated on the printed ticks.
- Expected: the upper curve at 2.5·10⁶ is 1.50–1.58. 1.7/1.1 = 1.545 is reached between
  2·10⁶ and 3.2·10⁶.
- If my reading puts the 10 % crossing above 3.2·10⁶, the threshold is too low (defect, low).

**(G) Gate conflict (item 7).**
- Expected adjudication: change `verify_eom::verify_linearisation_…` to also mask
  `ROTOR_CL_MAX_DEFAULT_LOW_RE`. Justification to be confirmed from code:
  - `rotor.rs:893–901` sets only a bit;
  - force and moment are computed independently of it;
  - `linear.rs` does not read flags;
  - the test's own Jacobian `own_jacobians` does not read flags.
- The A, B and eigenvalue assertions and their 1·10⁻⁶ tolerances must stay unchanged and pass.

**(H) PHYSICS_REVISION.**
- Search every local branch, every remote branch and every worktree's working tree for
  persisted results (JSON, CSV, NPZ, Parquet, fixtures, caches) that carry
  `physics_revision`.
- Expected: none outside tests and docs.

**(I) Docs.** §9 and the limitations list must state everything that can still go uncounted.
Expected gaps:
1. Euler and Heun: non-radial safety;
2. thrashing at the boundary dt and its cost;
3. unwatched position-gradient terms (`∂g/∂p`, `∂ρ/∂h`, `∂a/∂h`).

Each of these is a nit.

### 16.2 Sources read by this verifier

- **[MCCROSKEY1987]**, NTRS 19880002254.
  - Own download into its own empty directory in the session scratchpad, treated as untrusted
    data. SHA-256 `9d392eb460a927dff295dda3d11f2a3042eba3b5a85e6b518be6e231fd5f99ef`, the
    same file as in §14.2 and §15.7. Not committed.
  - Page index 11 rendered at 300 dpi with pypdfium2
    (`uv run --no-project --with pypdfium2 --with pillow python -I`, script outside the
    download directory).
  - Fig. 13 cropped and digitised by pixel analysis (§16.3, R5-R1).

### 16.3 Results

**Commands:**
- `cargo test --release -p aeroforge-dynamics --test verify_r4_monitor -- --include-ignored
  --nocapture`
- `--test verify_r5_monitor -- --include-ignored --nocapture`
- `--test verify_r5_fd -- --nocapture`
- `--test verify_eom`, `--test verify_r4_rotor`, `--test round3_resolution`
- the cost copies of §16.5

Every value below is copied from those outputs. ln 4 = 1.386, ln √2 = 0.347.

| ID | Result | Measured |
|---|---|---|
| R5-M0 | pass | The round-4 oracle suite at 60a77d0 reproduces §15.2 exactly. M0 (a): crate λ −9.6727e1, own −9.672705e1 (rel 4.97·10⁻⁷). M0b: refused at 3.525 s, E(k_r) 0.726 (crate: λ −114.08, \|R\| 1.1054, 58.80 m/s, as in docs §9). M1: refused at 0.300 s, E(k_r) 0.962. M2: refused at 0.143 s, E(k_r) 0.739 and 0.941; control Ok, E = 0. M3: 0.5 and 1 m/s² Ok, E = 0; 2 m/s² Ok, E 0.688; 4 m/s² refused at 2.925 s, E(k_r) 0.771. M4: 78 scenarios, 0 too late, 0 too early, E(k_r) 0.736–1.149 |
| R5-M1 | pass | 18 runs: headwind ramps at 0.25–16 m/s² at trim z −2.418 (dt 0.025) and −2.700, plus four dives (elevator +0.02 … +0.10). 0 too late, 0 too early. 13 refusals with E(k_r) 0.719–0.890; accepted runs E ≤ 0.731. At z −2.418, 0.25–1 m/s² never reach the boundary (E = 0) and 2 m/s² is accepted with E 0.687 |
| R5-M2 | pass | ±3 m/s sinusoids, T = 2, 5, 10 and 20 s, at trim z −2.70: 16 runs, all refused on the first crossing (E(k_r) 0.741–0.820; last accepted E ≤ 0.736). A sinusoid of 0.9 × the allowance (±0.069 m/s) at z −2.76 stays inside: Ok, E = 0 |
| R5-M3 | pass | z −2.76, allowance 0.00305 (own; §16.1 predicted 0.00305). Airspeed, density, speed of sound alone and combined, each at 0.9 × the allowance, and airspeed up with density down: 12 runs, all Ok with E = 0. As derived, with λ ∝ ρV two sub-allowance changes move λ by at most 1.8 × the allowance, below the 3 × that would reach the boundary, so even an un-summed rule would hold. The summation is conservative (cost only) |
| R5-M4 | pass | Short-period pair, Cm_α × 25 (Cm0 rebalanced, §16.8), λ = −3.392 + 20.07i, z at 99.6°, \|R\| 0.97 (dt 0.14469) and 0.995 (dt 0.14514). Attacks: density-only change at 0.9 × allowance and ×1.03 (non-radial), ramps 0.5, 2 and 8 m/s², 1 − cos gusts. 20 runs, 0 too late, 0 too early, E(k_r) 0.705–1.558, accepted E ≤ 0.693 |
| R5-M5 | pass | Same model with Cl_p × 1.98: roll (−19.11) and the pair both at \|R\| 0.970, plus the Dutch roll at 0.920. 10 runs, 0 too late, 0 too early, E(k_r) 0.710–1.558, accepted E ≤ 0.693 |
| R5-M6 | pass (oracle) | The suggested dt (printed 2.8795e-2, rel −1.37·10⁻⁵ against the own boundary 2.87954e-2) and the exact boundary dt: trimmed 10 s runs both Ok, E 0 and 4.2·10⁻⁵. Thrash: §16.5 |
| R5-T1 | **FAIL, defect R5-1** | A trimmed run at the exact boundary dt costs 7.12 × the identical run at 0.999 × that dt (criterion ≤ 3). The scratch counter gives 302 of 347 steps re-linearised, against 6 |
| R5-FD1 | pass | The own reimplementation of the forward scheme prints exactly the crate's message λ (`-9.6727e1`); own value −96.72704803 |
| R5-FD2 | pass | Forward vs central, max relative λ error (\|λ\| > 10⁻³) and max \|Δ\|R\|\|: GA trim 1.30·10⁻⁸ and 6.0·10⁻¹⁰; RC-A4 dive at 3.5 s 5.39·10⁻⁷ and 5.4·10⁻¹⁰; quad hover 2.31·10⁻⁶ and 2.51·10⁻⁹; quad edgewise 8 m/s 6.26·10⁻⁷ and 6.9·10⁻¹⁰; quad axial descent 2 m/s 1.61·10⁻⁶ and 3.74·10⁻⁹. For scale, central against central(h/10) is ≤ 3.3·10⁻⁸. Stiffest-mode errors are ≤ 1.0·10⁻⁶ (dive: 1.9·10⁻¹⁴). **Kink** (GA on the α clamp, reported only): 0.906 relative on a pitch mode and \|Δ\|R\|\| 1.84·10⁻², while the stiffest mode is unaffected (1.7·10⁻¹³) |
| R5-R1 | pass | Fig. 13 re-digitised (table below). The upper curve reaches 1.7/1.1 = 1.545 at **Re = 2.50·10⁶** (2.46–2.54·10⁶ within the calibration uncertainty). This confirms `CL_MAX_DEFAULT_MIN_RE` = 2.5·10⁶ and the implementer's table to within 0.005 |
| R5-G1 | adjudicated, changed, pass | §16.6 |
| R5-P1 | pass | §16.6 (c) |
| R5-D1 | pass with nits | §16.9 |

**R5-R1, own Fig. 13 reading.**

Calibration:
- **C_L axis:** eight printed ticks, 0 to 1.75. Linear fit 614.3 px per unit, largest residual
  1.66 px (0.0027).
- **Re axis:** 19 printed ticks, 2·10⁵ to 2·10⁷. Log fit 552.7 px per decade, largest residual
  1.30 px.
- **Curves:** centres of runs at most 7 px thick in columns where no symbol touches the curve.
  The value at a target Re is interpolated linearly between the nearest clean columns.

| Re | 2.5·10⁵ | 5·10⁵ | 10⁶ | 2·10⁶ | 2.5·10⁶ | 3·10⁶ | 4·10⁶ | 5·10⁶ | 7·10⁶ | 10⁷ | 2·10⁷ |
|---|---|---|---|---|---|---|---|---|---|---|---|
| upper | 1.00 | 1.06 | 1.28 | 1.493 | **1.545** | 1.582 | 1.629 | 1.659 | 1.686 | 1.706 | 1.725 |
| lower | 0.87 | — | — | — | ≈ 1.38 | — | 1.498 | 1.528 | 1.557 | 1.579 | 1.603 |

(—: symbols overlap the curve and no clean column lies within ±10 px.)

- Against the implementer (§15.7): the upper curve agrees within 0.005 at every listed Re, and
  the lower curve agrees at 4·10⁶ and above.
- Round 4's reading (§14.2: ≈ 1.4–1.55 at 3·10⁶) was low by ≈ 0.03 on the upper curve.
- Below 2.5·10⁶ the default exceeds the upper curve by more than 10 %. Individual symbols just
  below 2.5·10⁶ reach ≈ 1.50–1.53, which the default exceeds by 11–13 %. The highest
  off-curve symbol below 10⁶ is Ladson's □ ≈ 1.40 at 10⁶ (+21 %). The source statement in
  `rotor.rs` holds.
- Fig. 13 is for M < 0.25. Docs §6 already say that higher tip Mach numbers stall earlier.

### 16.4 R4-1 to R4-3: judgement

**Is "a third" justified analytically?** Yes for RK4 (§16.1 A).
- Near the boundary, `Δ ln|R| ≈ S·Δ ln|λ|`, with S = 4.199 on the real axis (the "≈ 4×" of
  round 4). For any direction of motion the worst case is `|z R'/R|`, which is ≤ 8.89 at the
  imaginary-axis crossing, where the radial S is 7.11.
- The rule `δ = |ln g|/(3S)` therefore keeps a stable RK4 mode inside the region, and keeps the
  held growth within the factor of 2 the oracle allows, as long as λ moves at most 3× the
  watched relative change radially, or 2.40× in any direction.
- The too-early side is tighter. The held value can exceed the truth by `1 − k/3`, so the
  criterion `E(k_r) ≥ ln √2` holds for k ≤ 1.5. Measured minimum: 0.705 (R5-M4).
- Every eigenvalue in the scenarios above scales like V, ρV or √ρ·V, so k ≤ 1. That is why the
  oracle finds no failure.
- The rule is a margin, not a proof. It fails for k > 3, for example a steep Mach table or a
  clamp, which docs §9 lists. It also fails for non-radial motion under Euler or Heun, whose
  boundary is tangent to the imaginary axis, so `3 cos θ` → 0 (O-R5-1).

**R4-2.**
- The gap is gone. `before_step` samples on every step after step 0 and re-linearises when
  `r > allowed`, or when 64 steps have passed.
- Remaining paths where growth is not counted (code reading; all documented):
  1. a disturbance shorter than one step;
  2. a failed Schur iteration, which holds `ln g = 0` and a 5 % allowance until the next
     trigger;
  3. unwatched inputs, which only the 64-step rule catches.
- **Thrashing exists**:
  - at the exact boundary dt, 302 of 347 trimmed steps re-linearise (R5-1);
  - in the dive, 53 of 140 steps (by design);
  - for the quad hovering in σ = 1.5 m/s wind, 768 of 2000 steps (O-R5-2). The modes are far
    from the boundary there (|z| ≪ 1), but the speed floor `max(|v_r|, 1 m/s)` makes
    0.05 m/s of wind change a 5 % change.

  The cost is bounded at one re-linearisation per step.

**R4-3, Jacobian inputs.** Own derivation from `model.rs::evaluate`, `aero.rs`,
`propulsion.rs` and `rotor.rs`:

| Input | Enters | Watched |
|---|---|---|
| wind w(t, p) | through v_r | yes |
| ω | rate terms and gyroscopic terms | yes |
| `C_bn·g(p)` | weight and buoyancy | yes, including magnitude |
| ρ(h) | aerodynamics, rotor, buoyancy | yes |
| a(h) | Mach axes and the validity clamp | yes |
| h | propulsion tables (`propulsion.rs:154`) | yes |
| temperature | rotor Re, which is a flag only (no force) | not needed |
| effective controls | elements | yes |
| `ctx.t` | read by no element | not needed |

- The position columns also contain `∂w/∂p` (watched), and `∂g/∂p`, `∂ρ/∂h` and `∂a/∂h`
  (not watched). These enter only slow position and height modes, and change only in custom
  environments with layered atmospheres or gravity (O-R5-3).
- **Altitude scale** (the minimum propulsion breakpoint spacing).
  - It is conservative with respect to spacing: with uneven spacing the finest interval sets
    the scale everywhere, which only adds cost.
  - It does not measure how much the tabulated derivative changes between breakpoints.
    Within an interval, `∂T/∂V` changes by `(Δh/Δh_i)·|T'_{i+1} − T'_i|/|T'|`, which exceeds
    `Δh/Δh_i` when the breakpoint values differ by more than a factor of about 2.
  - Thrust derivatives set only slow modes, so this is sound in practice (O-R5-4).
- **Gravity magnitude:** sound.
- **Wind gradient** `‖ΔG‖_F/|λ_crit|`: sound for the mode that sets the allowance.

### 16.5 Cost (scratch copies, not committed)

**Method.**
- `git archive` copies under `target/r5ab/src/`:
  - fc99253 ("old");
  - 60a77d0 ("new");
  - 60a77d0 with `filter(|_| false && n > 0)` ("off": the initial check is kept, the monitor
    is off);
  - 60a77d0 with a static counter in `relinearise` ("cnt").
- Each copy is a release build in its own `CARGO_TARGET_DIR`. The MD5 sums of the four
  binaries differ.
- One scratch example runs every case 9 times and reports the minimum. Telemetry every 10
  steps.
- 4 rounds, with the order rotated: old-new-off, new-off-old, off-old-new, new-old-off.
- Host load average 19.3–19.7 (1 min) and 37–39 (5 min). **Only the ranges of the ratios are
  meaningful.**
- The cases are mine. GA manoeuvre: elevator doublet 0.05 rad and aileron 3211. Gust: 1 − cos,
  12 m/s over 2 s. These are not identical to the implementer's, so the gust and doublet rows
  are not directly comparable.

| Case (steps) | Re-linearisations (cnt, incl. t = 0) | off (ms) | old/off | **new/off** | new/old |
|---|---|---|---|---|---|
| GA trimmed 60 s, dt 0.01 (6000) | 94 | 3.43 | 1.28–1.34 | **1.24–1.39** | 0.93–1.05 |
| GA doublet + 3211 60 s (6000) | 190 | 3.52 | 1.24–1.42 | **1.36–1.64** | 1.09–1.16 |
| GA 1 − cos gust 12 m/s, 10 s (1000) | 22 | 0.57 | 1.25–1.46 | **1.26–1.47** | 0.95–1.05 |
| GA sum-of-sines turbulence σ 1.5 m/s, 60 s (6000) | 219 | 5.17 | 1.35–1.57 | **1.64–1.81** | 1.12–1.21 |
| Stiff-roll dive 3.5 s, dt 0.025 (140) | 53 | 0.09 | 1.81–2.08 | **5.00–5.59** | 2.45–2.87 |
| Stiff-roll turbulence 30 s, dt 0.025 (1200) | 80 | 1.10 | 1.55–1.82 | **1.78–2.09** | 1.14–1.19 |
| Stiff-roll trimmed, **exact boundary dt** (347) | **302** | 0.21 | 1.17–1.42 | **10.52–11.98** | 8.19–8.96 |
| Stiff-roll trimmed, suggested dt 2.8795e-2 (347) | 14 | 0.21 | 1.15–1.42 | 1.53–1.75 | 1.23–1.33 |
| Stiff-roll trimmed, 0.999 × boundary dt (347) | 6 | 0.21 | 1.16–1.33 | 1.25–1.35 | 0.98–1.08 |
| Quad hover 10 s, dt 0.005 (2000) | 32 | 1.60 | 1.11–1.34 | **1.12–1.25** | 0.93–1.01 |
| Quad rotor doublets 10 s (2000) | 124 | 10.15 | 1.28–1.35 | **1.29–1.34** | 0.99–1.01 |
| Quad hover in turbulence 10 s (2000) | **768** | 8.00 | 1.78–1.89 | **2.47–2.60** | 1.37–1.39 |

Microbenchmark, minimum of 9 × 1000, one re-linearisation:

| Model | 14 RHS evaluations | Schur 13 × 13 + eigenvalues |
|---|---|---|
| GA | 1.58 µs | 4.52 µs (74 % of the total) |
| quad | 7.18 µs (89 %) | 0.85 µs |

**Against the implementer's claims (§15.6, docs §9).**

| Case | Implementer | This re-check | Verdict |
|---|---|---|---|
| GA trimmed | ×1.13–1.40 | ×1.24–1.39 | reproduced |
| GA manoeuvre | ×1.36–1.54 | ×1.36–1.64 | consistent |
| quad hover | ×0.93–1.24 | ×1.12–1.25 | reproduced |
| quad doublets | ×1.36–1.44 | ×1.29–1.34 | consistent, different inputs |
| gust | ×1.71–2.24 | ×1.26–1.47 | not comparable: different gust |
| stiff dive | ×3.68–4.57 | ×5.00–5.59 | **not reproduced** |

On the dive, 0.09 ms of work at load 19–38 against ≈ 15 in §15.6. The cause is the same:
53 re-linearisations in 140 steps. Docs nit O-R5-5.

**Proportionate?**
- **Yes on realistic runs.** The cost is +12–64 % on steady and manoeuvring GA and quad runs,
  and +64–109 % in turbulence. Most of it is the per-step sampling (new/old ≈ 1 on the trimmed
  runs) and the 64-step rule. That is acceptable for a check that guards the result.
- **Not proportionate in two places:**
  - **R5-1:** ×10.5–12 for a steady trimmed run whose critical mode sits on the boundary.
    The run is benign, yet one re-linearisation happens per step, and the cost is bounded
    only by that.
  - **O-R5-2:** ×2.5 for a hovering quad in wind, whose modes are nowhere near the boundary,
    because of the 1 m/s speed floor.

**Cheaper methods with equal oracle coverage.** These are proposals and are not implemented.
P1, P3 and P4 have not been run against the oracle.

1. **P1: track the critical mode per step instead of re-linearising.**
   - Keep the right and left eigenvectors `v`, `w` of the mode that sets the allowance.
   - Every step, update `λ ≈ wᴴ J(x_k) v / wᴴ v` with one directional forward difference
     `J v ≈ (f(x + h v) − f(x))/h`. The base `f(x_k)` is RK4's first stage, which is already
     computed. A complex pair needs two real directions.
   - Re-linearise fully only when the tracked λ has moved by more than the cap (5 %), or every
     64 steps.
   - Cost: 1–2 RHS per step (GA ≈ 0.1–0.2 µs) instead of 6.1 µs per triggered
     re-linearisation.
   - **Coverage is at least equal for the critical mode.** It measures λ directly, to first
     order in ΔJ, and so also covers k > 3: steep tables and Mach.
   - It removes R5-1 and most dive and gust re-linearisations. Other modes keep the
     r-allowance.
2. **P2: reuse RK4's `f(x_k)` as the base of the forward Jacobian.** This saves 1 of 14 RHS.
   It is identical in coverage and trivial, but small: 7 % of the RHS part.
3. **P3: speed floor from the vehicle.**
   - Use `max(|v_r|, v_ref)` with `v_ref` = the rotors' hover induced velocity, or 5 % of the
     trim speed, instead of 1 m/s.
   - The rotor Jacobian varies on the scale of v_h, not of |v_r|.
   - Expected to remove most of the 768 hover-in-wind triggers. Coverage needs an oracle run
     on gusty hover before adoption.
4. **P4: allowance floor at the boundary.** Fewer re-linearisations are possible only if the
   uncounted growth inside the floor band is bounded and credited. Crediting
   `S·3·δ_floor` per step refuses a run sitting on the boundary after about
   `ln 2/(S·3δ_floor)` steps, which is too early. So P1 is the better fix for R5-1.

### 16.6 Adjudications

**(a) Gate conflict (item 7): the round-1 test is changed.**
- `verify_eom::verify_linearisation_against_own_jacobian_body_and_wind_axes` now masks
  `flags::ROTOR_CL_MAX_DEFAULT_LOW_RE` in its precondition, together with `ROTOR_VALIDITY`.
- **Justification.**
  - The precondition exists to exclude non-smooth operating points: clamps, switches and the
    α̇ singularity, under which a finite-difference Jacobian comparison is meaningless.
  - `ROTOR_CL_MAX_DEFAULT_LOW_RE` is set in `rotor.rs` (`evaluate`) as a bit only. Thrust and
    torque come from `state_at` independently of it. `linear.rs` reads no flags, and the
    verifier's own `ref_rhs` and `own_jacobians` read no flags.
  - The failing case had exactly the flags `1 << 13`, that one bit and nothing else.
  - The flag is new since round 1. The mask predates it, so the precondition is stale, not
    violated in spirit.
- **Strengthened, not only relaxed.** When the flag fires, the test now rebuilds the same
  random model with `cl_max = Some(DEFAULT_CL_MAX)` and asserts:
  - **bitwise-identical ẋ**;
  - the same flags without that bit.

  So the claim "advisory, no force change" is tested at the very operating point.
- **Purpose preserved.** All 12 comparisons run (6 random models × body and wind axes), with
  the 1·10⁻⁶ tolerances unchanged. Measured: max rel |ΔA| ≤ 1.20·10⁻⁹, |ΔB| ≤ 3.74·10⁻¹⁰,
  eigenvalues ≤ 1.84·10⁻¹⁰.
- **The alternatives are wrong:**
  - lowering the threshold below 9.7·10⁵ would reintroduce R4-4;
  - giving the random rotor a `cl_max` would weaken the round-1 coverage of the default path.

**(b) R4-4.** The threshold is confirmed by the own digitisation (R5-R1).

**(c) PHYSICS_REVISION = 2.**
- **Branches.** `git grep -i physics_revision` over all 151 local and remote refs, excluding
  `*.rs` and `*.md`, finds only:
  - `python/aeroforge/dynamics.py`, where the field is read from the core;
  - two test files.
- **Working trees.** A search of every worktree's working tree (excluding `target`, `.venv`,
  `node_modules`, `.git` and `.cache`) for files that mention it finds only
  `.pytest_cache/v/cache/nodeids`. Those files hold test *names*, not results.
- **Stored results.** No `*.json`, `*.csv`, `*.npz`, `*.parquet`, `*.pkl`, `*.jsonl` or
  `*.h5` file carries it.
- **Desktop app caches.** The caches under `~/Library/Caches` do not contain it (read-only
  grep).
- Conclusion: no stored result carries revision 2 with round-3 behaviour. Keeping 2 is safe.
  It must become 3 for the first change after the merge, as `lib.rs` says.

### 16.7 Defects and observations

| ID | Severity | Location | Description | Test |
|---|---|---|---|---|
| R5-1 | low (cost only) | `src/sim.rs` `mode_allowance` / `StabilityMonitor::before_step` | The margin-scaled allowance has no floor. It is 0 at \|R\| = 1 and ≤ 6.3·10⁻⁴ within 0.2 % of the boundary on either side. A run whose critical mode sits at the boundary therefore re-linearises on nearly every step even when nothing happens: 302 of 347 steps on a trimmed run at the exact boundary dt, ×10.5–12 against monitor-off and ×8.2–9.0 against the same code at 0.999 dt. Coverage is unaffected (oracle E 4·10⁻⁵). The cost is bounded at one re-linearisation per step (14 RHS + Schur). **Fix:** P1 of §16.5 | `verify_r5_monitor.rs::r5_t1_no_thrashing_at_the_boundary_dt` (`#[ignore = "defect R5-1 …"]`) |

Observations (no defect):
- **O-R5-1.** For Euler and Heun the radial allowance gives no margin against non-radial
  motion of lightly damped modes (`3 cos θ` → 0 near the imaginary axis). For RK4 the margin
  is ≥ 2.40 in any direction. Docs §9 say "the factor 3 covers moderate deviations only".
  Quantifying this per method would help (nit).
- **O-R5-2.** A quad hovering in σ = 1.5 m/s wind re-linearises on 38 % of steps (×2.5 cost),
  because of the 1 m/s speed floor. Cost only (P3).
- **O-R5-3.** `∂g/∂p`, `∂ρ/∂h` and `∂a/∂h` are not watched (only their values are). Docs §9
  lists position dependence "other than wind, gravity and atmosphere" as unwatched, which
  slightly overstates coverage for custom layered environments. These terms enter slow modes
  only. Nit.
- **O-R5-4.** The altitude scale (minimum breakpoint spacing) is conservative in spacing but
  not tied to the size of the change in the tabulated derivatives (§16.4). Propulsion sets
  slow modes only.
- **O-R5-5.** Docs §9 give the dive cost as "×3.7–4.6". Measured here: ×5.0–5.6, on the same
  53 re-linearisations in 140 steps, at about twice the host load. Nit: state it as "≈ ×4–6"
  or give the load.
- **O-R5-6.** At a refusal the oracle's E(k_r) reaches 1.56 (R5-M4 and M5, an 8 m/s gust
  over 8 steps). That refused step has |R| ≈ 2.4 in the oracle, but the monitor refuses
  before taking it. The last accepted run has E 0.69. Not a defect.
- **O-R5-7.** Environment: `uv sync` again put this worktree's `.venv` on a uv-managed CPython
  inside `.worktrees/desktop/desktop/.cache/python/` (as O-R4-5).

### 16.8 Corrections after the first run

No tolerance or criterion was changed.

1. **R5-M4 and R5-M5, test setup.**
   - `Cm_alpha × 25` made the trim saturate the elevator (trim error, before any oracle
     result).
   - `Cm0` is now rebalanced at the unmodified trim α: `Cm0' = Cm0 − 24·Cm_α·α0`.
2. **R5-M4, test bug.**
   - The precondition "the pair is the critical mode" counted the near-neutral phugoid and
     heading modes (|R| → 1 for any dt).
   - It now ignores modes with |z| < 0.5, whose own allowance is the 5 % cap.
3. **R5-T1 was written after the scratch measurement of §16.5.**
   - §16.1 (E) predicted the thrash and called it a cost defect.
   - The ≤ 3× criterion was set to separate "a few extra re-linearisations" from "one per
     step".
4. **Timing script.** The first interleaved run produced no data, because zsh does not split
   words in `$ord`. It was re-run under bash. No numbers were taken from the failed run.

### 16.9 Documentation (§9 and limitations)

- **Accurate:**
  - the trigger terms;
  - the allowance formula;
  - the immediate re-linearisation;
  - the cost formula (14 RHS, four wind, one atmosphere and one gravity evaluation);
  - the RC-A4 example (3.525 s, 58.8 m/s, λ −114.1, |R| 1.105, e^0.73, all reproduced in
    R5-M0);
  - the forward-difference error bounds (reproduced, R5-FD2);
  - the list of what can still go uncounted (every case found here falls in it).
- **Nits:**
  - O-R5-1: quantify the non-radial margin, RK4 2.4×, and none for Euler or Heun near the
    imaginary axis;
  - O-R5-3: gradients of gravity and atmosphere are not watched;
  - O-R5-5: the dive cost;
  - mention R5-1, that the exact boundary dt re-linearises on every step;
  - `verify_dynamics_r3_bindings.py` line 12 still says "strict xfail" (verifier-file nit
    from §14.6 d, still open).

### 16.10 Status and merge recommendation for PR #30

| Component | Status |
|---|---|
| R4-1 margin-scaled allowance | **verified.** 0 too late and 0 too early in 79 new runs, plus the 99 runs of the round-4 suite. "A third" is justified for RK4 (radial k ≤ 3, any direction ≤ 2.40×) |
| R4-2 immediate re-linearisation | **verified.** No undocumented deferral. Thrashing at the boundary is a cost defect (R5-1, low) |
| R4-3 trigger inputs | **verified** for every value input. Gradients of gravity and atmosphere are unwatched (O-R5-3, nit) |
| Forward differences | **verified:** ≤ 2.3·10⁻⁶ in λ and ≤ 3.7·10⁻⁹ in \|R\| on smooth states. Undefined at kinks for either scheme (documented) |
| Cost | measured; proportionate except R5-1 and O-R5-2 |
| R4-4 threshold 2.5·10⁶ | **verified** by own digitisation (1.545 at 2.50·10⁶) |
| Gate conflict | **resolved by the verifier** (§16.6 a) |
| PHYSICS_REVISION | no stored result anywhere; keeping 2 is safe |
| Docs | accurate, with nits |

**Recommendation: merge #30 together with this branch's verifier change (§16.6 a), which is
needed for the gate. Open a follow-up issue for R5-1 (low, cost only; fix P1) and reference it
from the `#[ignore]` reason. The docs nits can go with that issue.**

Files added or changed by this re-check:
- `crates/aeroforge-dynamics/tests/verify_r5_monitor.rs` (new);
- `crates/aeroforge-dynamics/tests/verify_r5_fd.rs` (new);
- `crates/aeroforge-dynamics/tests/verify_eom.rs` (precondition mask plus the bitwise
  advisory check, §16.6 a);
- this section.

### 16.11 Gate

`bash scripts/check.sh` at 396a73d **passed** ("All checks passed.", exit 0):
- fmt and clippy clean;
- `cargo test --workspace --locked`: 295 passed, 0 failed, 9 ignored. The ignored tests are the
  8 pre-existing `aeroforge-core` defect markers and R5-1;
- uv sync, ruff, pytest, cargo deny, the licence audit, the notices check and pip-audit all
  passed.

## 17. Implementer resolution of round 5 (issue #40, branch `fix/numerics`; added by the implementer, not by a verifier)

**R5-1 (fixed).** At `|R(dt·λ)| = 1` both margin-scaled rules give a zero allowance, so any
nonzero change of the watched quantities re-linearised. The allowance now has an absolute floor
`η/|S|` with `η = ln 2/(6N)` per step for a run of `N` steps (`sim.rs`, `MONITOR_ABS_GROWTH`;
derivation in its doc comment and in docs/modules/dynamics.md §9): the floor changes the
accumulated exposure by at most `ln 2/6` over the whole run, which keeps refusals inside the
§14.1 oracle band (not before `E = (5/9) ln 2 ≈ 0.385 > ln √2`, by `E = (14/9) ln 2 ≈ 1.078 <
ln 4`). *Corrected for issue #85 F3:* this section first stated `(5/8) ln 2` and `(7/4) ln 2`,
which takes the margin rule's error as a third of the true growth; the rule bounds it by a third
of the *held* growth, so `X ∈ [3E/4 − ln 2/6, 3E/2 + ln 2/6]` and the band is
`[5/9, 14/9]·ln 2`, still inside `[ln √2, ln 4]` (unit test
`sim::monitor_tests::f3_refusal_band_inside_the_oracle_band`). The comparison `r > allowed` is
unchanged, so the result is deterministic.
- Deterministic count (unit test `sim::monitor_tests::r5_1_no_thrashing_at_the_boundary_dt`,
  same scenario as R5-T1, boundary dt from the monitor's own linearisation, 2.8795e-2 s):
  **302** linearisations in 347 steps with the floor disabled, **6** with it, 6 at 0.999 × dt.
- `verify_r5_monitor.rs::r5_t1_no_thrashing_at_the_boundary_dt` is no longer ignored and passes;
  R5-M1 … R5-M6 (the growth oracle: 0 too late, 0 too early) pass unchanged.
- Unit test `r5_1_allowance_floor_at_the_boundary`: at the RK4 real-axis boundary the
  allowance is `η/|S|` (S by a central difference, 1e-6 relative), and a radial change of that
  size moves `ln|R|` by at most `η (1 + 10^-3)`, also for a complex mode on the boundary.

**Docs nits (fixed).** The dive cost now quotes the round-5 measurement (×5.0–5.6, before the
floor); "What can still go uncounted" adds sideways eigenvalue motion for Euler/Heun and the
unwatched spatial gradients of gravity, density and speed of sound.

**Not done (proposals of §16.5).** Tracking the critical mode every step from stored
eigenvectors, reusing RK4's first stage for the forward differences, and a hover speed floor
based on rotor induced velocity are optimisations; they are left as follow-ups.
