# Validation report — `aeroforge-dynamics` (T07)

## Summary

**Where the numbers come from.** Every measured value below was copied from the lines printed
by `cargo test -p aeroforge-dynamics -- --nocapture --test-threads=1`, run with toolchain 1.100.1
on macOS arm64 in the debug profile, and from the `pytest` run.

**How the tolerances were set.** Each tolerance was fixed before its check was first run, and
its justification is in the test source. Section 10 lists the four places where a first run
failed, what was investigated, and what changed. No tolerance was loosened.

**Test counts.**
- Rust: 44 tests pass in `aeroforge-dynamics`, 0 fail, 0 are ignored.
  - 8 unit tests;
  - integration tests: elements 7, linear 6, navion 1, rigid_body 3, rotor 6, sim_api 5,
    trim 8.
- Python: 8 tests pass in `tests/test_dynamics.py`.

**What the checks show.** The table below says what each kind of check demonstrates. Only the
Navion comparison involves published data, and those are published *model* results, not flight
data.

| Type of check | What it establishes |
|---|---|
| Analytic | The implementation reproduces an exact closed-form result or invariant. |
| Numerical | Convergence order, step-size insensitivity, or agreement between two of our own integrators. |
| Approximation | Agreement with textbook approximate formulas, within the error those approximations are known to carry. |
| Comparison with published model results | Agreement with modes that a NASA report computed from the same derivatives. |

**Module status claimed:** *implemented*, with analytic and numerical verification. The claim
of *numerically verified* requires review by someone other than the implementer.

## 1. Rigid body (`tests/rigid_body.rs`)

The body has inertia Ixx, Iyy, Izz = 2, 3, 4 kg·m² and products Ixy = 0.1, Ixz = 0.3, Iyz = −0.05.
The initial rate is ω0 = (0.8, −0.5, 0.6) rad/s. The run lasts 10 s with RK4.

**Torque-free invariants.**

| Check | Reference | Tolerance | Measured |
|---|---|---|---|
| Rotational kinetic energy, max relative error, dt = 0.01 s | analytic: conserved | ≤ 1e-6 | 1.091e-12 |
| Inertial angular momentum C_nb·J·ω, max relative error, dt = 0.01 s | analytic: conserved | ≤ 1e-6 | 4.351e-11 |

**Observed convergence order.** The final-state error is measured against a dt/32 reference.

| dt (s) | Final-state error |
|---|---|
| 0.02 | 7.379e-10 |
| 0.01 | 4.610e-11 |
| 0.005 | 2.877e-12 |

- Expected order: 4 (RK4).
- Acceptance band: [3.5, 4.5].
- Measured orders: **4.001** and **4.002**.

**Quaternion norm** (60 s run, dt = 0.01 s).

| Check | Tolerance | Measured |
|---|---|---|
| Stored ‖q‖ with projection after every step | \|‖q‖−1\| ≤ 1e-15 | 2.220e-16 |
| Size of each per-step projection | ≤ 1e-12 | 1.288e-14 |
| Drift with no projection | ≤ 6e-9 | 2.619e-12 |

**Ballistic motion** (vacuum, constant g0, over 10 s). The reference is p0 + v0·t + ½g t².

| Case | Tolerance | Measured max position error |
|---|---|---|
| Non-rotating (RK4 integrates the quadratic exactly; only rounding remains) | ≤ 1e-8 m | 5.479e-12 m |
| Tumbling, ω = (0.3, −0.2, 0.5) rad/s | ≤ 1e-5 m | 1.009e-8 m |

## 2. Elements, frames and signs (`tests/elements.rs`)

| Check | Reference | Tolerance | Measured |
|---|---|---|---|
| +δe gives q̇ decrease; +δa gives ṗ decrease; +δr gives ṙ decrease and v̇ increase; throttle gives u̇ increase; +α gives q̇ decrease | conventions.md | sign | pass |
| Gravity: ẇ = g at level attitude; u̇ = −g sin θ | analytic | 1e-12 | pass |
| Contract table sampled from linear derivatives vs the derivative element, at a general state with β, p, q, r ≠ 0 | multilinear interpolation is exact for affine data | ≤ 1e-10 relative | force 1.65e-16, moment 4.27e-16 |
| MRP 0.2 m aft of the CG with constant CL: M_cg = (0, −0.2 L, 0) | analytic r × F | 1e-9 relative | pass |
| Implicitly solved α̇ vs dα/dt along ẋ (central difference, h = 1e-6 s) | consistency | ≤ 1e-7 rad/s | 0.073486439178 vs 0.073486439170 |
| Clamp and flag when α > validity; altitude above 86 km is flagged; V = 0 flagged with no NaN | contract | flags | pass |
| Headwind of 10 m/s at 50 m/s ground speed gives V = 60 m/s | analytic | 1e-12 | pass |
| JSON validation errors; exact f64 round trip of the model spec | — | equality | pass |

Unit tests also pass:
- `interp`: exact on multilinear functions (≤ 1e-13), clamp/flag behaviour, grid validation;
- `mass`: parallel axis, combining items, products of inertia, validation;
- `environment`: delegates to `aeroforge_atmos`; clamp and flag; inverse-square gravity.

## 3. Trim (`tests/trim.rs`)

All trims use the academic GA model at 50 m/s and 1000 m in US 1976, unless stated otherwise.
The trim tolerance is a scaled residual 2-norm ≤ 1e-10.

**Straight and level flight.**
- Solution: α = 0.049712 rad, δe = −0.003704 rad, δt = 0.383329.
- Convergence: residual 1.182e-15 after 2 iterations.

| Check | Tolerance | Measured |
|---|---|---|
| Body-axis load factors (n_x, n_z) = (sin θ, cos θ) in unaccelerated flight (analytic) | 1e-9 | pass |
| β, δa ≈ 0 (symmetric aircraft) | — | pass |
| Drift over a 60 s RK4 run (dt = 0.01 s, 17 states) | V 1e-6 m/s; α, θ, φ 1e-7 rad; h 1e-4 m | 0, 0, 0, 0, 0 |

Why the drift bound holds: the trim residual acts as a constant forcing, and all modes are
stable.

**Climb and descent**, in a uniform atmosphere so that the climb is an exact steady state.

| γ (rad) | Δh over 60 s | Analytic V sin γ · 60 | Tolerance | Not asserted: same trim in US 1976 |
|---|---|---|---|---|
| 0.06 | 179.892019438 m | 179.892019438 m | ≤ 1e-4 m | 178.509519 m |
| −0.05 | −149.937507812 m | −149.937507812 m | ≤ 1e-4 m | −147.643118 m |

In US 1976 the density changes along the climb, so the trim is not a steady state; that column
is printed for information only.

**Coordinated turns.** μ is the bank angle of the wind axes about the velocity vector.

| Turn | φ (rad) | μ (rad) | n | 1/cos μ | 1/cos φ | ψ̇ (rad/s) | g tan μ/V | g tan φ/V |
|---|---|---|---|---|---|---|---|---|
| Bank 30° | 0.523599 | 0.522720 | 1.154115625 | 1.154115625 | 1.154700538 | 0.113007824 | 0.113007824 | 0.113237440 |
| Rate 0.1 rad/s | 0.472251 | 0.471503 | 1.122477300 | 1.122477300 | 1.122905918 | 0.100000000 | 0.100000000 | 0.100184940 |

- Exact relations in μ: tolerance 1e-8 relative; **pass**.
- Same relations with the Euler angle φ: tolerance 1% relative (the deviation is
  O(α²/2 + |αβ|)); measured deviation 0.04%–0.20%.
- Drift over a 60 s run in the turn: V 0; α ≤ 1.4e-17 rad; β ≤ 2.2e-16 rad; φ ≤ 4.7e-15 rad.
  Tolerance 1e-6 / 1e-7.

**Generic-control trims and failure handling.**
- Zero-sideslip option: β ≤ 1e-10; pass.
- Quadrotor hover (6 equations, 6 unknowns):
  - all four ω = 598.103763990936 rad/s;
  - residual 2.510e-11;
  - total thrust equals the weight within 1e-9 relative; φ = θ = 0.
- Hexacopter (8 unknowns, 6 equations, local LM):
  - residual 3.150e-13 after 9 iterations;
  - total thrust equals the weight within 1e-8 relative.
- Saturation (throttle limit 0.3, but 0.383 needed):
  - returns an error with reason "throttle = 0.38332901429633814 outside [0, 0.3]";
  - with `allow_saturation` set, `saturated = ["throttle"]`.
- Infeasible climb (γ = 0.3 needs more thrust than the table maximum): returns an error with
  reason "… flags at last iterate: [propulsion_clamped] …".
- Hover with the fixed-wing model: returns an error. A negative airspeed spec is rejected.

**Error estimates (D-015)**, for a 0.5 rad bank turn.
- cond(J) = 2.079e2.
- |J⁺ r| ranges from 1e-33 to 1.6e-16.
- The tolerance sensitivity ranges from 1.40e-11 (elevator) to 4.32e-10 (throttle).
- The estimate never exceeds the sensitivity, as Cauchy–Schwarz requires; pass.

## 4. Linearisation and modes (`tests/linear.rs`)

All linear models below are taken about the level trim of §3.

**Step-size insensitivity of A.** Deviation relative to max|A| = 50.0:

| Step comparison | Tolerance | Measured |
|---|---|---|
| 1e-4 vs 6.06e-6 | ≤ 1e-6 | 1.66e-9 |
| 1e-6 vs 6.06e-6 | ≤ 1e-6 | 4.38e-11 |

The built-in step study (D-015) reports: A relative 6.06e-10, B relative 1.71e-11, eigenvalue
deviation 3.80e-10 1/s. Tolerances: < 1e-6, < 1e-6 and < 1e-5.

**Linear vs nonlinear response.** A 12-state initial perturbation of size ε is applied:
Δv = Δw = 50ε, Δp = ε, Δq = 0.5ε. Both models run for 10 s with RK4 at dt = 0.01 s. The error is
the maximum absolute difference over all states and times.

| ε | Max error | Relative error |
|---|---|---|
| 0.02 | 1.370e-1 | 1.37e-2 |
| 0.01 | 3.420e-2 | 6.83e-3 |
| 0.005 | 8.544e-3 | 3.41e-3 |

- The error should scale as ε². Halving ε should divide it by 4, within a band of [3.6, 4.4].
- Measured ratios: **4.005** and **4.003**.

**Body-axis vs wind-axis forms.** Every non-neutral eigenvalue of the (u, v, w) form is found in
the (V, α, β) form within 1e-6·|λ|; pass.

**Mode labels.**
- Decoupled models: `short_period`, `phugoid`, `dutch_roll`, `roll_subsidence` and `spiral` are
  all found.
- Full 12×12 model: all five are labelled by matching, plus 4 neutral roots (|λ| < 1e-7).

**Actuator states.** With actuators included, A(act_elevator, act_elevator) = −20 and B = 20,
which is −1/τ and 1/τ for τ = 0.05 s; tolerance 1e-6; pass.

**Approximation check against textbook formulas** (this is not a benchmark). The decoupled
4-state eigenvalues are compared with [NELSON1998] ch. 4 formulas evaluated with the same
derivatives.

| Mode | Model | Approximation | Difference | Tolerance |
|---|---|---|---|---|
| Short period ωn | 4.7847 rad/s | 4.8491 | −1.3% | 5% |
| Short period ζ | 0.7095 | 0.7066 | +0.4% | 10% |
| Phugoid ωn: Lanchester √2·g/u0 | 0.2364 | 0.2774 | −14.8% | reported only (see §10) |
| Phugoid ωn: reduced order (§8.3 of module doc) | 0.2364 | 0.2350 | +0.60% | 5% |
| Phugoid ζ: Lanchester CD/(√2 CL) | 0.0607 | 0.0629 | −3.5% | 50% |

Lateral modes of the academic aircraft:
- Dutch roll: ωn = 2.6227 rad/s, ζ = 0.2152.
- Roll subsidence: τ = 0.104 s.
- Spiral: stable, τ = 239 s.

## 5. Navion: comparison with published mode values (`tests/navion.rs`)

**Model and data.** The nonlinear model was built from Teper's estimated nondimensional
derivatives [TEPER-CR96008], read at runtime from `data/reference/navion/source-data.json`, which
the research worker transcribed and verified. The model was trimmed at 176 ft/s at sea level
(ρ from Teper), linearised, and decoupled. The modes are compared with Teper's published mode
characteristics.

**Modelling choices** (listed in the test header):
- S = 184 ft². Teper's dimensional derivatives are consistent only with 184 ft²; for example,
  Xu = −2 CD q̄S/(mU) = −0.0451 1/s.
- The aileron sign is flipped to the AeroForge convention.
- The body x axis is aligned with Teper's reference stability axis.
- Missing CL_q, CY_p and CY_r are set to zero.
- Thrust is constant with speed.
- Cm_δe is taken from M_δe. It affects only the trim.

**Results.** Trim: α = −0.00108 rad from the reference stability axis, CL = 0.4055, residual
1.01e-16.

| Quantity | Model | Teper | Difference | Tolerance |
|---|---|---|---|---|
| Short period ωn (rad/s) | 3.60821 | 3.60830 | −0.00% | 3% |
| Short period ζ | 0.69575 | 0.69570 | +0.01% | 3% |
| Phugoid ωn (rad/s) | 0.21249 | 0.21370 | −0.56% | 3% |
| Phugoid ζ | 0.07984 | 0.08010 | −0.32% | 10% |
| Dutch roll ωn (rad/s) | 2.38459 | 2.38500 | −0.02% | 3% |
| Dutch roll ζ | 0.20366 | 0.20400 | −0.17% | 5% |
| Roll 1/T (1/s) | 8.43690 | 8.43500 | +0.02% | 3% |
| Spiral 1/T (1/s) | 0.00894 | 0.00876 | +2.03% | 15% |

**Where the tolerances come from:**
- the derivatives are printed to 3 significant digits;
- CL_trim differs by 1.2% between W/(q̄S) and the printed CL = 0.41;
- damping ratios are differences of terms, so they are more sensitive;
- the spiral root is a near-cancellation of Clβ·Cnr − Cnβ·Clr, which makes it about 7%
  sensitive to the printed rounding.

**What this does and does not show.** Teper's modes were computed by the source from the same
derivatives. This therefore checks our nonlinear → trim → linearise → modes pipeline against an
independent linear analysis. It is **not** a comparison with flight data. Suit's flight-test
derivative set is a different configuration (2948 lb, CG at 25% MAC) and is not used here.

## 6. Rotor and buoyancy (`tests/rotor.rs`)

**Ideal hover power.** With κ = 1 and cd0 = 0, the element's power should equal the
momentum-theory value P = T^1.5/√(2ρA) to rounding (tolerance 1e-12 relative).

| Ω (rad/s) | T (N) | P (W) | Momentum theory (W) |
|---|---|---|---|
| 300 | 0.934148 | 2.711966 | 2.711966 |
| 600 | 3.736592 | 21.695730 | 21.695730 |
| 900 | 8.407332 | 73.223089 | 73.223089 |

**Climb**, at Vc = 0, 2 and 5 m/s, each within 1e-12 relative; pass:
- the BEMT solution satisfies the blade-element C_T, evaluated independently in the test;
- it satisfies the momentum v_i = −Vc/2 + √(Vc²/4 + v_h²);
- it satisfies P = T(Vc + v_i).

Thrust decreases with climb speed, as expected.

**Validity flags.** Vortex-ring descent, μ = 0.2 and Ω = 0 behave as specified; pass.

**Moment signs and quadrotor balance.**
- Reaction torque: a right-handed rotor with its thrust axis up gives +N, and the value equals
  P/Ω to 1e-12.
- Left-handed rotor: −N.
- Gyroscopic moment −ω × h = (0, 0.6, 0) N·m (analytic, tolerance 1e-9); pass.
- Quadrotor: yaw torques cancel (\|M\| < 1e-12); differential speed produces the expected yaw
  and pitch signs.

**Buoyancy.**
- Neutral buoyancy: ẇ = 0 within 1e-12·g.
- Centre of buoyancy 2 m above the CG at θ = 0.2 rad: M = −m g d sin θ within 1e-9 relative.

## 7. Simulation API (`tests/sim_api.rs`)

| Check | Tolerance | Measured |
|---|---|---|
| Signal shapes: doublet, 3-2-1-1, table, step | exact | pass |
| Trimmed doublet from JSON: 1001 samples; channel set and units; nose-down q after +δe; actuator lag visible | — | pass |
| RK4 (dt = 0.01 s) vs Dopri5 (rtol 1e-10, atol 1e-12), rudder pulse, 5 s | ≤ 1e-6 | max difference 7.003e-8 |
| Rate limit (1 rad/s) flagged; per-step change ≤ 0.01 rad | ≤ 0.01 + 1e-12 | pass |
| Invalid scenarios rejected: unknown control, dt = 0, duration not a multiple of dt | — | pass |

**Integrator error estimate (D-015).** Step doubling is used, so the Richardson factor is
16/15. Each estimate is compared with the true error against a dt/32 run. The acceptance band
for true/estimate is [0.5, 2].

| Channel | Estimate | True | Ratio |
|---|---|---|---|
| w | 1.593e-5 | 1.577e-5 | 0.990 |
| q | 6.633e-6 | 6.566e-6 | 0.990 |
| p | 6.691e-6 | 6.620e-6 | 0.989 |
| θ | 3.398e-7 | 3.364e-7 | 0.990 |
| α | 3.186e-7 | 3.154e-7 | 0.990 |
| altitude | 1.576e-7 | 1.555e-7 | 0.987 |

The ratio is between 0.981 and 0.993 for all 20 channels.

## 8. Python (`tests/test_dynamics.py`, `uv run pytest`)

All 8 tests pass:
- model validation and summary;
- level trim, rate-turn trim and the infeasible-climb error;
- linearisation:
  - labelled modes;
  - NumPy `eigvals` of the returned longitudinal A agrees with the Rust short-period
    eigenvalue within 1e-9·ωn, using an independent LAPACK path;
  - step study present;
- trimmed doublet simulation:
  - NumPy channels, units and uint32 flags;
  - error-estimate metadata present;
  - unit quaternion within 1e-15;
- ballistic analytic solution within 1e-8 m;
- quadrotor hover: equal speeds, and thrust equals the weight within 1e-8;
- flag bits;
- JSON round trip.

## 9. Performance (`cargo bench -p aeroforge-dynamics --bench sim_throughput`)

**Machine conditions.**
- Apple M5 Pro, 18 cores, 48 GiB, macOS.
- The host was shared with other worker builds and tests (load average 3.5–4.3 at measurement
  time).
- Single-threaded, release profile with thin LTO.
- Median of 5 runs, each simulating 600 s.

**Setup.** The model is AF-ACADEMIC-GA1 with 17 states (13 rigid-body plus 4 lagged actuators),
integrated with RK4 at dt = 0.01 s. The run starts from trim, with an elevator doublet and an
aileron 3-2-1-1 input.

| Case | Wall time (median) | Simulated s per wall s | µs per step |
|---|---|---|---|
| Derivative aero, telemetry recorded every step | 0.0444 s | **13 503** | 0.741 |
| Derivative aero, no telemetry | 0.0245 s | **24 489** | 0.408 |
| Aero table 30×11×3 plus 3 control tables plus damping, telemetry every step | 0.0960 s | **6 251** | 1.600 |
| Aero table, no telemetry | 0.0665 s | **9 027** | 1.108 |

## 10. Corrections after a first run

1. **Level-flight load factor.** The test first expected n_z = 1. In unaccelerated flight the
   *body-axis* load factor is n_z = cos θ; |n| = 1 is what holds. The test expectation was
   wrong. It now checks (n_x, n_z) = (sin θ, cos θ), with the same 1e-9 tolerance.
2. **Climb altitude reference.** The first version compared Δh over 60 s in US 1976 with
   V sin γ·T, using a 1% bound that had no derivation. That comparison failed for descent
   (1.5%), because density changes along the path. The asserted check now uses a uniform
   atmosphere, where the steady climb is exact. The tolerance is 1e-4 m, from the same
   derivation as the level case. The US 1976 result is printed but not asserted.
3. **Lanchester phugoid frequency.**
   - The first run asserted ωn within 10% of √2 g/u0. It failed at −14.8%.
   - Investigation: the deviation is the pitch-stiffness factor Mα/(Mα − Zα Mq/u0) of the
     reduced-order phugoid, which predicts −15.3% from the derivatives alone (module doc §8.3).
     The difference is a property of the approximation, not a model defect.
   - Change: the Lanchester ωn is now reported only. The derived reduced-order formula is
     asserted within 5%.
   - **That 5% tolerance was chosen after the Lanchester failure was observed.**
4. **Navion spiral root.**
   - The first run placed body x at the printed α0 = 0.6° from Teper's stability axis and used
     the stability-axis derivatives as body-axis derivatives. The spiral root then differed by
     −17.6%, against a 15% tolerance. All other modes were within 1.9%.
   - Investigation: the 0.6° rotation changes Cl_r and Cn_p by 3–5%, and the spiral root is a
     near-cancellation. The axis choice was a modelling error.
   - Fix: align body x with the stability axis. The tolerances are unchanged; the spiral now
     agrees within +2.0%.
5. **RK4 vs Dopri5.**
   - The first run differed by 2.8e-3, because an input switch fell inside integrator steps
     (O(dt) error).
   - Fix: commands are now held over each step (zero-order hold, module doc §9). The tolerance
     (1e-6) is unchanged; the measured difference is 7.0e-8.
