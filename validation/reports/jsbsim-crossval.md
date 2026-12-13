# JSBSim cross-validation of the AeroForge 6-DOF (T18)

Oracle: JSBSim 1.3.3 (PyPI wheel `jsbsim==1.3.3`, oracle dependency group, LGPL-2.0-or-later,
never imported by the library). Subject: the Rust dynamics core (`crates/aeroforge-dynamics`,
`PHYSICS_REVISION` 2) through `aeroforge.dynamics`. Policy: DECISIONS D-015 item 1
("Disagreements are reported, not hidden"). The task brief cites D-012 for this; the sentence is in
D-015.

Part A (pre-registration) was written and committed **before any comparison was run**. It
fixes the cases, the matched assumptions, the step sizes, the metrics and the tolerance rules.
Part B (results) is added afterwards and copies its numbers from the harness output.

---

## Part A — Pre-registration

### A.1 What JSBSim does differently (from reading the 1.3.3 source, not from runs)
Read in `src/` of `jsbsim-1.3.3.tar.gz` (sha256 `7b2b1f5d…f899`, the PyPI sdist of the wheel's
version):

1. **Earth.** `FGInertial` models a rotating WGS-84 ellipsoid with J2 gravity by default. A
   `<planet>` element in the aircraft file can set `semimajor_axis`, `semiminor_axis`,
   `rotation_rate`, `GM` and `J2`. `simulation/gravity-model` = 0 selects central gravity
   `GM/r²` ("standard"), and then local "down" is radial. AeroForge has a flat, non-rotating
   Earth with NED as the inertial frame, and gravity is `constant` or `inverse_square` in −pD.
2. **Integrators** (`FGPropagate::Integrate`). There is no Runge–Kutta method. Each of four state
   groups (rotational rate, translational rate, attitude quaternion, position) gets one of
   Euler, trapezoidal, or Adams–Bashforth 2/3/4/5. Attitude can also use Buss 1/2 or local
   linearisation. The 1.3.3 defaults are Euler (rotational rate), AB2 (translational rate),
   Euler (attitude) and AB3 (position). `RunIC` fills the multistep history with the initial
   derivative (cold start). Expected consequence: the global order is at most 2 from the start-up
   steps, and at most 1 after a step input, because the history then mixes derivatives from
   both sides of the jump. Each tool's error is **measured** here (A.4), not assumed.
3. **α̇** (`FGAuxiliary::Run`) uses `vUVWdot` from the previous frame's `FGAccelerations`, so it
   lags by one step. AeroForge solves the implicit α̇ equation exactly. Expected consequence:
   JSBSim is first order in h whenever `CL_α̇` or `Cm_α̇` is non-zero.
4. **Aero axes.** In the `DRAG/SIDE/LIFT` system the forces are in wind axes (`Tw2b`, rotated
   by α and β). AeroForge takes CL and CD in stability axes and CY along body y
   (docs/modules/dynamics.md §4). Expected consequence: they differ at O(β) when β ≠ 0, and are
   identical when β = 0.
5. **Inertia.** `<ixy>, <ixz>, <iyz>` are read through `negated_crossproduct_inertia` (default
   true), which gives the body tensor `[[Ixx, −ixy, ixz], [−ixy, Iyy, −iyz], [ixz, −iyz, Izz]]`.
   AeroForge uses `J = [[Ixx, −Ixy, −Ixz], …]` with `Ixz = ∫xz dm` in body axes. Mapping used:
   `ixy = Ixy_AF`, `ixz = −Ixz_AF`, `iyz = Iyz_AF`. Cases (a2) and (b) test this mapping with a
   full, non-diagonal tensor.
6. **Units.** JSBSim works in ft, slug and lbf. The harness uses exact factors
   (ft = 0.3048 m; slug = 0.45359237 kg × 9.80665 / 0.3048 = 14.593902937206… kg;
   lbf = slug·ft/s²). JSBSim converts `<emptywt unit="LBS">` to slugs with its constant
   `slugtolb = 32.174049`, so the harness writes `W = m_slug × 32.174049` and the mass is
   exact up to round-off.
7. **Atmosphere.** The JSBSim standard atmosphere uses P_sl = 2116.228 psf and M = 28.9645.
   AeroForge's US76 uses 101 325 Pa and M0 = 28.9644. So the densities differ at the
   10⁻⁶–10⁻⁵ level. That is an atmosphere-constant difference, not a 6-DOF one, and case (d)
   removes it (A.3, d).

### A.2 Matched assumptions (never silent)
- **Flat-matched planet P_flat** (cases a, b, c2, d): a sphere with a = b = R_flat = 1.0·10¹⁰ m,
  `rotation_rate` 0, J2 0, gravity model 0. GM = g0·(R_flat + h0)², with g0 = 9.80665 m/s² and
  h0 the initial altitude, so that |g| = g0 at the start, as in AeroForge's `constant` gravity.
  - Comparison frame: the NED tangent frame at the initial point.
    `p_ned = C_ne (r_ecef − r_ecef,0)`, `v_b` from `velocities/{u,v,w}-fps`,
    `C_bn = Tec2b · C_neᵀ` (from `FGPropagate.get_Tec2b()`), and body rates from
    `velocities/{p,q,r}-rad_sec`. With zero rotation, ECEF is inertial.
  - Residual physics of the finite radius: the curvature, the turning of gravity by d/R, and the
    variation of |g| with height. It is **measured** by re-running JSBSim with R_flat/4 and taking
    `E_planet = max_t |x(R/4) − x(R)| / 3` (the effect scales as 1/R).
- **Spherical planet P_sph** (case c1): a = b = R0 = 6 356 766 m (US76 r0, AeroForge's
  `inverse_square` radius), rotation 0, J2 0, gravity model 0, GM = g0·R0². For purely radial
  motion this is the same physics as AeroForge `inverse_square`.
- **Real Earth** (case c3 only): the JSBSim defaults (WGS-84, J2, rotating). AeroForge stays
  flat with constant g0. This case **quantifies** AeroForge's model-form error; it is not an
  agreement test.
- Forces and moments act at the CG unless a case says otherwise. Positions in the JSBSim
  structural frame are in inches (x aft, z up), which is also AeroForge's structural
  convention.

### A.3 Cases
Every case starts both tools from the same state. AeroForge uses `initial.type = "state"` or
`"euler"`; JSBSim uses `ic/*`.

**(a) Constant forces and moments — closed form for both tools.**
- a1, point mass: m = 50 kg, J = diag(4, 6, 8) kg·m², constant body force
  F_b = (30, −20, 15) N at the CG, no moment. Attitude (φ, θ, ψ) = (0.3, 0.2, −0.5) rad,
  v_b0 = (20, 3, −4) m/s, ω = 0, 10 s, h0 = 1000 m. Closed form:
  `p = v_n0 t + ½(C_nb F/m + g)t²`, with C_nb constant.
- a2, constant moment about a principal axis of a **non-diagonal** tensor: J_b = R J_p Rᵀ with
  J_p = diag(2, 3, 4.5) kg·m² and R = R_z(0.4) R_y(−0.3) R_x(0.25). The moment is
  M_b = 0.8 N·m along the body direction e = R ê₃. ω0 = 0.5 e rad/s, F = 0, m = 10 kg,
  attitude (0.1, −0.2, 0.3) rad, 10 s. Closed form: ω_b(t) = (0.5 + (0.8/4.5) t) e, and
  `q(t) = q0 ⊗ [cos(ϑ/2), sin(ϑ/2) e]` with ϑ = 0.5t + 0.4/4.5·t². The translation is free fall.
  In AeroForge the force and moment are applied through `propulsion_table` engines (one engine
  at the CG with constant thrust along F̂ for the force, one zero-thrust engine with constant
  torque along M̂ for the moment). In JSBSim they are `<external_reactions>` `force`/`moment`
  elements in the BODY frame.

**(b) Torque-free asymmetric rigid body.** The same J_b as in a2 (principal moments 2 < 3 < 4.5
kg·m²). Initial ω_p = (0, 2.0, 0.02) rad/s in principal axes (spin about the intermediate axis,
slightly perturbed), mapped to the body as ω_b = R ω_p. 30 s, no forces, gravity on.
- Closed form: ω_p(t) = (A1 cn τ, A2 sn τ, A3 dn τ), τ = λt + K(k), the Jacobi-elliptic solution
  of Euler's equations for M² > 2E·I2. The harness obtains A_i, λ and k from E and M (see the
  harness docstring). It **verifies the closed form itself** by substituting it into Euler's
  equations: the residual must be ≤ 1e-9 rad/s² (central differences, step 1e-5 s).
- Invariants: rotational energy E = ½ωᵀJω and the **inertial** angular-momentum vector
  H_n = C_nb J ω (all three components, which tests attitude propagation too).
- Intermediate-axis behaviour: the sign changes of ω_2 (flips). Their count and times are
  compared between the two tools and with the closed form (zeros of sn).

**(c) Gravity and the Earth model.**
- c1, radial launch on P_sph: v0 = 500 m/s upward from h = 0, 60 s. AeroForge uses
  `inverse_square`. Invariant: specific energy ½v² − GM/r. The trajectories are compared.
- c2, flat-planet check on P_flat: a horizontal throw, v_b0 = (60, 0, 0) m/s, level attitude,
  20 s. Closed form: a parabola with constant g0. This case also measures E_planet.
- c3, real Earth (JSBSim defaults) against flat AeroForge: release at rest relative to the
  Earth at geodetic latitude 45°, h = 1000 m, 10 s. **Predictions** for the JSBSim − AeroForge
  difference, expressed in JSBSim's initial local NED frame:
  - vertical: `½(g_eff − g0)t² + g_eff²t⁴/(12 r0)`, where g_eff is JSBSim's own initial ẇ
    (gravitation plus centrifugal) and r0 is the initial geocentric radius. The second term is the
    free-air gradient 2g/r acting over the fall. Pass if within 1 % of the prediction + 1 mm.
    *Amendment, made before any run:* the first version of this line omitted the gradient
    term (about 13 mm over 10 s), which is larger than the 1 % band. It was found while writing
    the harness;
  - east: `(1/3)Ω g_eff t³ cos φ` (first-order Coriolis). Pass if within 5 % of the prediction.
  The outcome is reported as AeroForge's flat-Earth model-form error. It is expected to be
  non-zero.

**(d) One aircraft with identical aerodynamics.** The vehicle is the fictional academic GA
(`crates/aeroforge-dynamics/tests/data/academic_ga.json`: derivative model, m = 1100 kg,
Ixz = 50 kg·m²), with these documented test modifications:
- the moment reference point is at struct (2.3, 0, 0.1) m against the CG at (2.4, 0, 0), to test
  the r × F transfer;
- the thrust acts at struct (2.4, 0, −0.25) m along struct −x, with T = 2500·δt N, to test the
  thrust moment arm;
- elevator, aileron and rudder are first-order lags with τ = 0.05 s and no rate limit; the
  throttle is ideal (τ = 0).

The aerodynamics are written once in the harness and emitted to both tools: an AeroForge
`derivatives` element, and JSBSim `<aerodynamics>` functions that implement the same algebra
(docs/modules/dynamics.md §4, including `CD = CD0 + k·CL_s²` with CL_s excluding the rate terms).
Neither tool's own α, β, V or rate definitions are replaced. JSBSim uses `aero/alpha-rad`,
`aero/beta-rad`, `aero/ci2vel`, `aero/bi2vel`, `velocities/{p,q,r}-aero-rad_sec` and
`aero/alphadot-rad_sec`.
- **Atmosphere matched:** constant density ρ0 = AeroForge US76 ρ(1000 m) in both tools. The
  AeroForge environment uses `atmosphere: constant`; JSBSim's force functions use
  `0.5·ρ0·vt²` with `velocities/vt-fps` instead of `aero/qbar-psf`. JSBSim's US76 density is
  compared with AeroForge's separately, for information only (A.1 item 7).
- **Initial state:** AeroForge trim at V = 50 m/s, h0 = 1000 m, level flight. JSBSim starts from
  that trim state and those controls.
  - **Trim check:** JSBSim's accelerations at that state (`accelerations/{u,v,w}dot-ft_sec2`,
    `{p,q,r}dot-rad_sec2`, after `run_ic`) must be within 1e-8 (SI) of AeroForge's trim
    residuals.
- **Inputs:** both tools see the same continuous control positions δ(t). AeroForge integrates
  its lag exactly (D2). JSBSim's `fcs/*-pos-rad` properties are set before each step to the
  exact first-order-lag response at that step's time. The command switch times are on every
  grid.
- d1: elevator step −0.02 rad at t = 1 s, `CL_α̇ = Cm_α̇ = 0`, 20 s, JSBSim native
  `DRAG/SIDE/LIFT` axes (exact at β = 0).
- d2: as d1 with the academic `CL_α̇ = 1.7`, `Cm_α̇ = −5.2`. JSBSim is expected to be first order
  (A.1 item 3).
- d3a: aileron doublet, 0.05 rad, 1 s per half, starting at t = 1 s, α̇ terms 0, 10 s. JSBSim
  forces are written in **body axes** with AeroForge's stability-axis convention:
  `X = q̄S(−CD cos α + CL sin α)`, `Y = q̄S·CY`, `Z = q̄S(−CD sin α − CL cos α)`.
- d3b: d3a with JSBSim native `DRAG/SIDE/LIFT` axes. A disagreement of O(β) is **predicted**
  (A.1 item 4). It is reported with its root cause, and d3a is the control experiment.
- AeroForge telemetry must carry no flags in any d run (no clamping; inside the validity box).
  A flagged run is invalid.

### A.4 Step sizes, convergence and metrics
- AeroForge: RK4, dt ∈ {0.02, 0.01, 0.005} s; compared at 0.005 s.
- JSBSim "AB4" configuration: all four integrators = 5 (Adams–Bashforth 4); h ∈ {1/250, 1/500,
  1/1000} s; compared at 1/1000 s. The JSBSim default integrators are run on the same ladder
  for information (their observed order is reported).
- Common output grid: every 0.02 s. The state is resampled at the grid times, with no
  interpolation, because 0.02 s is a multiple of every step.
- **State groups and errors:**
  - position: |Δp_ned|, m;
  - velocity: |Δv_b|, m/s;
  - attitude: the rotation angle of C_bn,1 C_bn,2ᵀ, rad;
  - rates: |Δω_b|, rad/s.
  - Metrics: e_max = max over the grid, and e_rms = RMS over the grid.
- **Measured numerical error (Richardson).** For each tool and group, on the ladder h, h/2, h/4:
  - D1 = max_t|x_h − x_{h/2}| and D2 = max_t|x_{h/2} − x_{h/4}|;
  - observed order p = log2(D1/D2), clipped to [1, p_nom] (p_nom = 4 for RK4 and 4 for AB4);
    if D2 is at the round-off floor, p = 1;
  - error of the compared (finest) solution: E = D2/(2^p − 1).
- **Tolerance (fixed rule):** `tol_g = 3·(E_AF,g + E_JSB,g + E_planet,g) + ε_g`, with the
  round-off floors ε_pos = 1e-6 m, ε_vel = 1e-9 m/s, ε_att = 1e-10 rad and
  ε_rate = 1e-10 rad/s, each plus 1e-12 × the group's maximum magnitude. The factor 3 covers the
  asymptotic nature of the Richardson estimate. The closed-form checks use the same rule with
  only the tool's own E terms.
- **Sharpness caps:** a comparison counts as *agreement demonstrated* only if e_max ≤ tol
  **and** tol ≤ cap. If tol > cap, it is *inconclusive* (the oracle or the step was not
  precise enough).
  - (a), (b), c1, c2: pos 1e-3 m, vel 1e-4 m/s, att 1e-6 rad, rate 1e-6 rad/s;
  - d1, d3a: pos 1e-2 m, vel 1e-3 m/s, att 1e-5 rad, rate 1e-5 rad/s;
  - d2: no cap. It is reported with JSBSim's measured order, and a pass needs only e_max ≤ tol;
  - d3b and c3: predictions as stated above, no agreement cap.
- Invariants (b, c1): the maximum drift of E, |H_n| components and specific energy over the run
  is reported per tool. Each tool's drift must be ≤ 3·its E-based bound (the change of the
  invariant between ladder levels, propagated the same way) + 1e-12 relative.

### A.5 Status rule
- If every **primary** case passes with agreement demonstrated (a1, a2, b, c1, c2, d1, d3a and
  the trim check): AeroForge's rigid-body propagation, frames, quaternion convention, inertia
  convention, moment transfer and aero force assembly agree with an independent established
  implementation within measured numerical error. The recommendation to the orchestrator is then
  **benchmark validated** for that scope. The scope excludes rotors, buoyancy, propulsion
  tables beyond constant thrust, atmosphere and Earth rotation.
- A failed primary case blocks that recommendation and is reported with its root cause.
- d2, d3b and c3 are characterisation cases. They explain disagreements; they do not grade
  AeroForge.

---

## Part B — Results

Every number below comes from `uv run python validation/scripts/jsbsim_crossval.py`, run at
commit 68433fb (JSBSim 1.3.3, AeroForge `PHYSICS_REVISION` 2). It is stored in
`validation/results/jsbsim-crossval.json`; a second run reproduced that file byte for byte. The
tables are the script's output, pasted unedited. Machine: Apple M5 Pro, macOS 27.2.1 arm64,
load average about 10 from other jobs. Total run time about 3.5 s.
`tests/verify_jsbsim_crossval.py` (36 tests: 29 marked `oracle`, 7 helper tests that run without JSBSim) asserts every verdict below.

Table columns: e_max and e_rms are the AeroForge − JSBSim differences on the 0.02 s grid. tol is
the pre-registered rule of A.4. E_AF and E_JSB are each tool's measured Richardson error of its
finest solution, with the observed order p_obs (a negative or near-zero p_obs means that group
is at round-off). E_planet is the measured flat-planet residual. Units: m, m/s, rad, rad/s.

### B.1 Verdicts

| case | kind | verdict | notes |
|---|---|---|---|
| a1 | primary | **pass** | both tools also match the closed form |
| a2 | primary | **pass** | both match the closed form; non-diagonal inertia mapping confirmed |
| b | primary | **inconclusive** | attitude and rates pass; position and velocity agree within tol, but tol > cap (B.3.3) |
| c1 | primary | **pass** | specific energy conserved by both |
| c2 | primary | **pass** | both match the parabola |
| d1 | primary | **pass** | |
| d3a | primary | **inconclusive** | every group within tol; the rate tol is 1.09e-5 against a cap of 1e-5 (B.3.4) |
| trim check (d) | primary | **pass** | JSBSim accelerations at the AeroForge trim are within 4.4e-15 of AeroForge's |
| d2 | characterisation | pass (no cap) | JSBSim first order, as predicted (α̇ lag) |
| d3b | characterisation | **disagreement, as predicted** | wind-axis vs stability-axis drag/side force, O(β) (B.3.5) |
| c3 | characterisation | predictions met | AeroForge's flat-Earth model-form error quantified (B.3.6) |
| atm | information | predicted difference | US76 constants of the two tools (B.3.7) |
| d1-vt, d2-vt, d3a-vt, d3b-vt | supplementary, post-hoc (deviation D-A) | same verdicts as d1, d2, d3a, d3b | harness lag removed (B.3.1) |
| b-0g | **post-hoc** supplement | pass | b with gravity off in both tools |
| d3a-fine | **post-hoc** supplement | pass | d3a with a 4× finer JSBSim ladder |

**No primary case failed.** Two primary cases are *inconclusive* under the pre-registered
caps. In both, each group agrees within its measured tolerance, but the tolerance is not
sharp enough. Each cause is identified (B.3.3, B.3.4), and a post-hoc supplement that removes
the cause passes. The post-hoc supplements do **not** change the pre-registered verdicts.

### B.2 Agreement tables

#### a1 — point mass, constant body force (pass)
| group | e_max | e_rms | tol | cap | E_AF (p_obs) | E_JSB (p_obs) | E_planet |
|---|---|---|---|---|---|---|---|
| pos | 1.9e-05 | 7.11e-06 | 6.21e-05 | 0.001 | 5.91e-12 (0.03) | 1.53e-05 (0.00) | 5.11e-06 |
| vel | 2.75e-06 | 1.03e-06 | 8.26e-06 | 0.0001 | 1.06e-12 (-0.05) | 5.32e-13 (-0.14) | 2.75e-06 |
| att | 2.97e-16 | 2.97e-16 | 1.03e-10 | 1e-06 | 1.05e-17 (0.00) | 7.53e-18 (0.00) | 2.51e-18 |
| rate | 0 | 0 | 1e-10 | 1e-06 | 0 (nan) | 0 (nan) | 0 |

Closed form (parabola), max error: AeroForge pos 5.99e-12 m and vel 1.40e-12 m/s (RK4 is exact
for this polynomial); JSBSim pos 1.90e-05 m and vel 2.75e-06 m/s, both within their tolerances.
JSBSim's horizontal error converges at order 2 (cold-started multistep). In an exploratory
run during development (not stored in the results JSON), the north error at t = 1 s was
4.3e-7 → 1.1e-7 → 3e-8 m for h = 1/250, 1/500, 1/1000 s. Its vertical error is ECEF round-off: the position magnitude is 3.3·10¹⁰ ft
at R_flat = 10¹⁰ m, so one ulp is 1.2e-6 m. That is why p_obs ≈ 0 for pos; the rule then uses
p = 1, which is conservative.

#### a2 — constant moment on a principal axis of a non-diagonal tensor (pass)
| group | e_max | e_rms | tol | cap | E_AF (p_obs) | E_JSB (p_obs) | E_planet |
|---|---|---|---|---|---|---|---|
| pos | 3.99e-06 | 1.59e-06 | 5.63e-05 | 0.001 | 7.73e-07 (4.00) | 7.63e-06 (1.00) | 1e-05 |
| vel | 3.3e-06 | 1.3e-06 | 1.21e-05 | 0.0001 | 3.05e-08 (4.00) | 7.95e-07 (2.00) | 3.21e-06 |
| att | 1.48e-08 | 1.48e-08 | 4.46e-08 | 1e-06 | 4.26e-11 (4.00) | 1.48e-08 (2.00) | 1.44e-17 |
| rate | 1.77e-13 | 1.13e-13 | 1.03e-10 | 1e-06 | 4.9e-14 (-1.99) | 9.96e-14 (0.48) | 0 |

Closed form: AeroForge att 4.28e-11 rad and rate 4.93e-14 rad/s; JSBSim att 1.48e-08 rad and rate
2.13e-13 rad/s. The spin stays on the principal axis e to round-off in both tools. A sign error in
any product of inertia would couple the spin into the other axes at O(1). This confirms the
mapping `ixy = Ixy`, `ixz = −Ixz`, `iyz = Iyz` (A.1 item 5) and AeroForge's
`J = [[Ixx, −Ixy, −Ixz], …]`.

#### b — torque-free asymmetric body, intermediate-axis spin (inconclusive)
| group | e_max | e_rms | tol | cap | E_AF (p_obs) | E_JSB (p_obs) | E_planet |
|---|---|---|---|---|---|---|---|
| pos | 0.000646 | 0.000215 | 0.002 | 0.001 | 7.39e-06 (4.00) | 9.54e-06 (1.00) | 0.00065 |
| vel | 8.82e-05 | 3.35e-05 | 0.000351 | 0.0001 | 8.21e-07 (4.00) | 2.97e-05 (2.00) | 8.66e-05 |
| att | 1.65e-07 | 5.1e-08 | 4.97e-07 | 1e-06 | 3.67e-10 (4.01) | 1.65e-07 (2.00) | 1.5e-17 |
| rate | 3.33e-07 | 1.05e-07 | 9.99e-07 | 1e-06 | 6.96e-11 (4.02) | 3.33e-07 (2.00) | 0 |

- Closed form (Jacobi elliptic): its residual in Euler's equations is 6.7e-10 rad/s² (≤ 1e-9
  pre-registered). Max rate error: AeroForge 7.6e-11 (tol 3.1e-10); JSBSim 3.3e-7 (tol 1.0e-6).
- Intermediate-axis flips (sign changes of ω2): closed form at 6.5281115776 s and 19.5843346610 s;
  AeroForge 6.5281115776 and 19.5843346610 s; JSBSim 6.5281116456 and 19.5843348649 s.
- Invariants (max drift over 30 s, finest step; the bound is the A.4 rule):

| tool | energy drift (J, E0 = 6.0009) | bound | H_n drift (N·m·s) | bound |
|---|---|---|---|---|
| AeroForge | 9.1e-12 | 3.5e-11 | 2.2e-10 | 6.6e-10 |
| JSBSim AB4 | 1.5e-10 | 4.0e-10 | 1.0e-08 | 3.0e-08 |

#### b-0g — post-hoc: b with gravity off in both tools (pass)
| group | e_max | e_rms | tol | cap | E_AF (p_obs) | E_JSB (p_obs) | E_planet |
|---|---|---|---|---|---|---|---|
| pos | 0 | 0 | 1.01e-06 | 0.001 | 0 (nan) | 0 (nan) | 0 |
| vel | 0 | 0 | 1e-09 | 0.0001 | 0 (nan) | 0 (nan) | 0 |
| att | 1.65e-07 | 5.1e-08 | 4.97e-07 | 1e-06 | 3.67e-10 (4.01) | 1.65e-07 (2.00) | 1.5e-17 |
| rate | 3.33e-07 | 1.05e-07 | 9.99e-07 | 1e-06 | 6.96e-11 (4.02) | 3.33e-07 (2.00) | 0 |

#### c1 — radial launch, inverse-square gravity on a non-rotating sphere (pass)
| group | e_max | e_rms | tol | cap | E_AF (p_obs) | E_JSB (p_obs) | E_planet |
|---|---|---|---|---|---|---|---|
| pos | 8.18e-07 | 7.19e-07 | 3.7e-06 | 0.001 | 8.73e-11 (0.20) | 8.94e-07 (1.95) | 0 |
| vel | 1.29e-10 | 7.04e-11 | 2.66e-09 | 0.0001 | 2.16e-12 (-0.69) | 3.85e-10 (2.00) | 0 |
| att | 2.22e-16 | 2.22e-16 | 1.03e-10 | 1e-06 | 0 (nan) | 0 (nan) | 0 |
| rate | 0 | 0 | 1e-10 | 1e-06 | 0 (nan) | 0 (nan) | 0 |

Specific energy (E0 = −6.22·10⁷ J/kg): AeroForge drift 7.5e-9 J/kg (round-off), JSBSim 8.0e-6
J/kg (order 2); both within their bounds.

#### c2 — horizontal throw on P_flat (pass)
| group | e_max | e_rms | tol | cap | E_AF (p_obs) | E_JSB (p_obs) | E_planet |
|---|---|---|---|---|---|---|---|
| pos | 0.000147 | 4.99e-05 | 0.000484 | 0.001 | 2.03e-11 (0.96) | 9.54e-06 (1.00) | 0.000151 |
| vel | 2.82e-05 | 1.1e-05 | 8.47e-05 | 0.0001 | 5.31e-12 (-1.04) | 2.64e-12 (-0.16) | 2.82e-05 |
| att | 2.22e-16 | 2.22e-16 | 1.03e-10 | 1e-06 | 0 (nan) | 0 (nan) | 0 |
| rate | 0 | 0 | 1e-10 | 1e-06 | 0 (nan) | 0 (nan) | 0 |

Parabola: AeroForge pos 5.4e-11 m; JSBSim pos 1.47e-4 m. The JSBSim error is almost entirely
the measured planet residual E_planet = 1.51e-4 m: gravity turns by d/R and changes with height
on the R = 10¹⁰ m sphere.

#### d1 — elevator step, no α̇ terms (pass)
| group | e_max | e_rms | tol | cap | E_AF (p_obs) | E_JSB (p_obs) | E_planet |
|---|---|---|---|---|---|---|---|
| pos | 0.000419 | 0.000296 | 0.00133 | 0.01 | 3.91e-07 (3.99) | 0.000386 (0.57) | 5.7e-05 |
| vel | 5.91e-05 | 3.21e-05 | 0.000164 | 0.001 | 6.02e-09 (4.02) | 5.31e-05 (0.81) | 1.56e-06 |
| att | 1.88e-06 | 1.02e-06 | 5.26e-06 | 1e-05 | 1.58e-10 (4.01) | 1.66e-06 (0.77) | 9.63e-08 |
| rate | 7.83e-07 | 4.28e-07 | 2.06e-06 | 1e-05 | 2.01e-10 (4.06) | 6.77e-07 (2.09) | 9.58e-09 |

#### d2 — elevator step with CL_α̇ = 1.7, Cm_α̇ = −5.2 (characterisation; pass, no cap)
| group | e_max | e_rms | tol | cap | E_AF (p_obs) | E_JSB (p_obs) | E_planet |
|---|---|---|---|---|---|---|---|
| pos | 0.000556 | 0.000417 | 0.00158 | nan | 3.86e-07 (3.99) | 0.000503 (0.74) | 2.27e-05 |
| vel | 0.000311 | 7.33e-05 | 0.000915 | nan | 5.55e-09 (4.04) | 0.000304 (0.95) | 1.54e-06 |
| att | 8.72e-06 | 2.04e-06 | 2.58e-05 | nan | 1.34e-10 (4.02) | 8.5e-06 (0.94) | 9.55e-08 |
| rate | 3.36e-05 | 4.44e-06 | 9.94e-05 | nan | 8.63e-11 (4.07) | 3.31e-05 (0.97) | 9.33e-09 |

#### d3a — aileron doublet, JSBSim forces in AeroForge's stability-axis convention (inconclusive)
| group | e_max | e_rms | tol | cap | E_AF (p_obs) | E_JSB (p_obs) | E_planet |
|---|---|---|---|---|---|---|---|
| pos | 3.22e-05 | 1.84e-05 | 0.000102 | 0.01 | 5.34e-08 (4.05) | 2.29e-05 (0.42) | 1.07e-05 |
| vel | 6.76e-06 | 2.49e-06 | 2.48e-05 | 0.001 | 7.88e-09 (4.00) | 6.71e-06 (2.00) | 1.54e-06 |
| att | 3.46e-07 | 1.32e-07 | 1.12e-06 | 1e-05 | 7.07e-10 (4.19) | 3.46e-07 (2.00) | 2.54e-08 |
| rate | 4.72e-06 | 4.72e-07 | 1.09e-05 | 1e-05 | 5.22e-09 (4.24) | 3.62e-06 (2.32) | 6.68e-09 |

#### d3a-fine — post-hoc: d3a with JSBSim ladder 1/1000, 1/2000, 1/4000 s (pass)
| group | e_max | e_rms | tol | cap | E_AF (p_obs) | E_JSB (p_obs) | E_planet |
|---|---|---|---|---|---|---|---|
| pos | 0.000188 | 6.52e-05 | 0.00109 | 0.01 | 5.34e-08 (4.05) | 0.000301 (-0.62) | 6.17e-05 |
| vel | 1.54e-06 | 8.05e-07 | 5.94e-06 | 0.001 | 7.88e-09 (4.00) | 4.3e-07 (1.99) | 1.54e-06 |
| att | 2.96e-08 | 1.61e-08 | 1.44e-07 | 1e-05 | 7.07e-10 (4.19) | 2.17e-08 (2.00) | 2.54e-08 |
| rate | 2.93e-07 | 2.94e-08 | 9.09e-07 | 1e-05 | 5.22e-09 (4.24) | 2.91e-07 (2.01) | 6.68e-09 |

#### d3b — aileron doublet, JSBSim native DRAG/SIDE/LIFT axes (predicted disagreement)
| group | e_max | e_rms | tol | cap | E_AF (p_obs) | E_JSB (p_obs) | E_planet |
|---|---|---|---|---|---|---|---|
| pos | 0.0961 | 0.0498 | 0.000339 | nan | 5.34e-08 (4.05) | 8.8e-05 (-1.27) | 2.48e-05 |
| vel | 0.0182 | 0.00811 | 2.47e-05 | nan | 7.88e-09 (4.00) | 6.67e-06 (2.00) | 1.54e-06 |
| att | 0.000652 | 0.000304 | 1.11e-06 | nan | 7.07e-10 (4.19) | 3.45e-07 (2.00) | 2.54e-08 |
| rate | 0.00107 | 0.000494 | 1.09e-05 | nan | 5.22e-09 (4.24) | 3.61e-06 (2.32) | 6.68e-09 |

#### Supplementary variants without the harness lag (deviation D-A)
d1-vt:
| group | e_max | e_rms | tol | cap | E_AF (p_obs) | E_JSB (p_obs) | E_planet |
|---|---|---|---|---|---|---|---|
| pos | 3.45e-05 | 2.15e-05 | 0.000224 | 0.01 | 3.91e-07 (3.99) | 3.94e-05 (1.72) | 3.45e-05 |
| vel | 4.5e-06 | 2.19e-06 | 1.82e-05 | 0.001 | 6.02e-09 (4.02) | 4.51e-06 (2.00) | 1.56e-06 |
| att | 1.3e-07 | 4.8e-08 | 6.8e-07 | 1e-05 | 1.58e-10 (4.01) | 1.3e-07 (2.00) | 9.63e-08 |
| rate | 7.29e-07 | 5.75e-08 | 2.06e-06 | 1e-05 | 2.01e-10 (4.06) | 6.77e-07 (2.09) | 9.58e-09 |

d2-vt:
| group | e_max | e_rms | tol | cap | E_AF (p_obs) | E_JSB (p_obs) | E_planet |
|---|---|---|---|---|---|---|---|
| pos | 0.000393 | 0.0002 | 0.00113 | nan | 3.86e-07 (3.99) | 0.000353 (0.96) | 2.36e-05 |
| vel | 0.000311 | 6.07e-05 | 0.000915 | nan | 5.55e-09 (4.04) | 0.000303 (0.95) | 1.54e-06 |
| att | 8.72e-06 | 1.52e-06 | 2.58e-05 | nan | 1.34e-10 (4.02) | 8.5e-06 (0.94) | 9.55e-08 |
| rate | 3.36e-05 | 4.42e-06 | 9.93e-05 | nan | 8.63e-11 (4.07) | 3.31e-05 (0.97) | 9.33e-09 |

d3a-vt (inconclusive, same cause as d3a):
| group | e_max | e_rms | tol | cap | E_AF (p_obs) | E_JSB (p_obs) | E_planet |
|---|---|---|---|---|---|---|---|
| pos | 3.18e-05 | 1.84e-05 | 0.000102 | 0.01 | 5.34e-08 (4.05) | 2.29e-05 (0.44) | 1.07e-05 |
| vel | 6.66e-06 | 2.49e-06 | 2.46e-05 | 0.001 | 7.88e-09 (4.00) | 6.66e-06 (2.00) | 1.54e-06 |
| att | 3.46e-07 | 1.25e-07 | 1.12e-06 | 1e-05 | 7.07e-10 (4.19) | 3.46e-07 (2.00) | 2.54e-08 |
| rate | 4.74e-06 | 4.78e-07 | 1.09e-05 | 1e-05 | 5.22e-09 (4.24) | 3.63e-06 (2.32) | 6.68e-09 |

d3b-vt (same predicted disagreement as d3b):
| group | e_max | e_rms | tol | cap | E_AF (p_obs) | E_JSB (p_obs) | E_planet |
|---|---|---|---|---|---|---|---|
| pos | 0.0961 | 0.0498 | 0.000339 | nan | 5.34e-08 (4.05) | 8.8e-05 (-1.21) | 2.48e-05 |
| vel | 0.0182 | 0.00811 | 2.45e-05 | nan | 7.88e-09 (4.00) | 6.62e-06 (2.00) | 1.54e-06 |
| att | 0.000653 | 0.000304 | 1.12e-06 | nan | 7.07e-10 (4.19) | 3.46e-07 (2.00) | 2.54e-08 |
| rate | 0.00107 | 0.000494 | 1.09e-05 | nan | 5.22e-09 (4.24) | 3.63e-06 (2.32) | 6.68e-09 |

**Trim check (d).** AeroForge trim at V = 50 m/s, h = 1000 m, ρ0 = 1.1116589850558272 kg/m³:
α = θ = 0.0465887 rad, δe = 0.0300217 rad, δt = 0.383334, residual norm 1.8e-14. JSBSim's
accelerations at that state (u̇, v̇, ẇ, ṗ, q̇, ṙ) agree with AeroForge's to at most 4.4e-15 (SI) in
every d case (pre-registered: 1e-8).

### B.3 Root-cause analysis

#### B.3.1 Deviation D-A: a one-step lag in the harness's JSBSim model, not in JSBSim's EOM
In the pre-registered formulation JSBSim converged at order ≈ 0.6–0.8 in d1, even with a C∞
input. The cause is in `src/models/FGAerodynamics.cpp`: `FGAerodynamics::Run` calls
`RunPreFunctions()` **before** it updates `bi2vel` and `ci2vel` for the frame. The harness
writes its coefficients as named `<function>`s directly under `<aerodynamics>`, which are
pre-functions. So p̂, q̂, r̂ and α̇̂ used the previous frame's b/2V and c̄/2V.

The `-vt` variants take c̄/(2·vt) and b/(2·vt) from `velocities/vt-fps`, which FGAuxiliary
computes for the current state. JSBSim's own convergence, measured on d1's model during
development (att, max over 10 s, against h = 1/8000 s, at h = 1/250, 1/500, 1/1000 s; ad-hoc
runs of the harness functions, not stored in the results JSON), is then:

| input | pre-registered (ci2vel) | `-vt` | expected for AB4 |
|---|---|---|---|
| C∞ (sin²) elevator | 2.2e-6 → 1.1e-6 → 4.9e-7 (order 1) | 4.4e-11 → 2.4e-12 → 1.5e-13 (order 4) | 4 |
| lag response to a step (C⁰, kink) | order 1 | 2.1e-6 → 5.2e-7 → 1.3e-7 (order 2) | 2 (kink in the derivative history) |
| true step (jump) | order 1 | order 1 | 1 (A.1 item 2) |

This was a defect of the oracle model written by the harness. JSBSim's aircraft files normally
put such terms inside `<axis>` functions, which run after the update. It is not a defect of
JSBSim's propagation or of AeroForge. The pre-registered verdicts stand. The `-vt` variants
reach the same verdicts with tolerances 2–14× tighter (d1: att tol 5.3e-6 → 6.8e-7).

#### B.3.2 JSBSim's integration error, measured
- Cold start (`RunIC` fills the Adams–Bashforth history with the initial derivative): order 2
  where the solution is smooth (a1 horizontal, a2, b, c1).
- α̇ from the previous frame's accelerations (A.1 item 3): order 1 whenever CL_α̇ or Cm_α̇ is
  non-zero (d2, d2-vt: p_obs 0.94–0.97). d2 still passes, because its tolerance includes the
  measured error, but its α̇ path is only first-order accurate.
- JSBSim 1.3.3 default integrators (Euler for rotational rate and attitude) are first order.
  In b after 30 s at h = 1/1000 s they differ from AeroForge by 0.055 rad in attitude and
  4.4e-3 rad/s in rate, against 1.7e-7 and 3.3e-7 for AB4. Anyone using JSBSim as an oracle
  must set the integrators; the defaults are not adequate for this purpose.
- ECEF round-off at R_flat = 10¹⁰ m limits JSBSim's position to about 1e-5 m (p_obs ≤ 0 for pos
  in several cases). At h = 1/4000 s (d3a-fine) it grows to 3e-4 m, because there are more
  steps.
- AeroForge RK4 shows order 3.99–4.24 in every group that is not at round-off.

#### B.3.3 b: why position and velocity are inconclusive
The body falls 4.4 km in 30 s. On the R_flat = 10¹⁰ m sphere, |g| = GM/r² grows by 2Δh/R over
the fall. The resulting position effect is g²t⁴/(12R) = 6.5e-4 m, which equals the measured
E_planet (6.50e-4 m). The pre-registered tolerance adds 3·E_planet, so tol = 2.0e-3 m, above
the 1e-3 m cap. The physics of interest (attitude, rates, invariants, flips) passes. The
post-hoc b-0g removes gravity from both tools and passes in every group. The design error was
pre-registering a long free fall on the finite-radius planet.

#### B.3.4 d3a: why the rate group is inconclusive
The doublet's lag response has three derivative kinks, and JSBSim AB4 is order 2 across them
(p_obs 2.00–2.32). At h = 1/1000 s its measured rate error is E_JSB = 3.6e-6 rad/s, so
tol = 1.09e-5 rad/s, 9 % above the 1e-5 cap. The disagreement itself, 4.7e-6 rad/s, is within
tol. The post-hoc d3a-fine (h down to 1/4000 s) gives E_JSB = 2.9e-7 and tol = 9.1e-7, and the
disagreement drops to 2.9e-7 rad/s. That is the h² behaviour expected if the disagreement is
JSBSim's own integration error.

#### B.3.5 d3b: wind axes vs stability axes (predicted, explained)
d3a and d3b differ only in how the JSBSim model assembles the body force from the same D, S
and L. The maximum |β| is 0.033 rad. Along the d3b trajectory, the exact force difference
between JSBSim's `Tw2b(α, β)·(−D, S, −L)` and AeroForge's
`(−D cos α + L sin α, S, −D sin α − L cos α)` is up to 32.3 N (0.029 m/s²). To first order it
is ΔY ≈ −Dβ and ΔX ≈ −Sβ. Its open-loop double integral over 10 s is 0.41 m, and the measured
disagreement is 0.096 m in position, 6.5e-4 rad in attitude and 1.1e-3 rad/s in rate. In the
control experiment d3a the disagreement is 3.2e-5 m, 3000× smaller.

So the disagreement is entirely the documented convention difference
(docs/modules/dynamics.md §4: "Drag is taken along the stability x axis, not the wind x axis").
This is **not a defect in either tool**. It is a modelling choice that matters when aero data
from a wind-axis source (JSBSim, many wind-tunnel reports) are imported. In that case CD and CY
must be converted to AeroForge's stability-axis definition, or the difference reaches O(β·D).

#### B.3.6 c3: AeroForge's flat-Earth model-form error (rotating WGS-84 Earth)
A release at rest relative to the Earth at 45° latitude, h = 1000 m, falling for 10 s:

| JSBSim − AeroForge at t = 10 s | measured | pre-registered prediction | criterion | met |
|---|---|---|---|---|
| down | −0.161908 m | ½(g_eff − g0)t² + g_eff²t⁴/(12 r0) = −0.161887 m | 1 % + 1 mm | yes |
| east | +0.168495 m | (1/3)Ω g_eff t³ cos φ = +0.168494 m | 5 % | yes |
| north | −0.0011 m | not predicted | — | — |

Here g_eff = 9.803161 m/s² is JSBSim's own initial ẇ, and r0 = 6 368 489.5 m. The north
residual (0.7 % of the east deflection) was not predicted. Candidate second-order effects are
the plumb-line curvature and JSBSim defining local "down" from gravity at sea level. It is
reported, not explained.

This is AeroForge's documented flat-Earth limitation (docs/modules/dynamics.md §13), now
quantified: 0.17 m of Coriolis deflection and 0.16 m of vertical error in a 10 s, 490 m fall.

#### B.3.7 Atmosphere constants (information only)
| h (m) | ρ AeroForge US76 (kg/m³) | ρ JSBSim (kg/m³) | relative difference |
|---|---|---|---|
| 0 | 1.2249991559 | 1.2250099706 | +8.83e-6 |
| 1000 | 1.1116589851 | 1.1116683390 | +8.41e-6 |
| 5000 | 0.7364284208 | 0.7364333244 | +6.66e-6 |
| 11000 | 0.3648015642 | 0.3648029007 | +3.66e-6 |
| 20000 | 0.0889099151 | 0.0889098073 | −1.21e-6 |

At sea level the difference is exactly the ratio of the constants:
(2116.228 psf / 101 325 Pa)·(28.9645 / 28.9644) − 1 = 8.82e-6 (asserted in the tests). The
height dependence enters through the pressure exponent g0·M/(R*·L). Case (d) used a matched
constant density, so none of this enters the 6-DOF comparison.

#### B.3.8 Frames, quaternions and units: no discrepancy found
- Body FRD and NED frames, the Hamilton scalar-first quaternion, the 3-2-1 Euler construction,
  the structural→body transform `D = diag(−1, 1, −1)` (thrust offset and MRP offset in d) and
  the r × F moment transfer all agree. The evidence is the trim check (4.4e-15) and a1, a2 and
  d1. The ft, slug and lbf conversions are exact by construction; JSBSim's own approximate
  `kgtoslug = 0.06852168` is never used, because every input is written in its native units.
- No defect was found in the AeroForge dynamics core, and **no change was made to it**.

### B.4 Status (AGENTS.md vocabulary)
- **Pre-registered rule (A.5):** a recommendation of *benchmark validated* needs every primary
  case to pass. Result: 6 primary checks pass (a1, a2, c1, c2, d1, trim), 2 are inconclusive
  (b, d3a), and none fails. **The rule is not met.** This report therefore does not on its own
  recommend *benchmark validated*.
- **Evidence:** within the scope of A.5, AeroForge's rigid-body 6-DOF agrees with JSBSim 1.3.3
  everywhere the comparison is sharp. That scope covers the rigid-body EOM, attitude and
  quaternion propagation, full inertia tensors, the gravity models (constant and inverse-square),
  the aero force and moment assembly with the stability-axis convention, the moment transfer and
  the constant-thrust moment arm. The level of agreement is 1e-8–1e-6 rad in attitude and
  1e-5–1e-4 m in position over 10–30 s, limited by JSBSim's measured integration error. The two
  inconclusive cases have identified causes (a free-fall design error, and JSBSim's order-2
  error at input kinks), and post-hoc supplements that remove those causes pass. AeroForge's
  RK4 behaves as a fourth-order method throughout.
- **Status decision (orchestrator, D-058):** the 6-DOF is **not** promoted to *benchmark
  validated*. b-0g and d3a-fine were designed after the results were seen, so re-running them
  cannot complete the A.5 rule. Promotion needs a fresh pre-registration whose cases and
  tolerances are fixed before any run.
- **Independent verification record (for *numerically verified*, not for this comparison):**
  `validation/reports/dynamics-verification.md` records five rounds by independent verifiers,
  each neither the implementer nor an earlier verifier: §1–§7, §10, §12, §14 and §16. For the
  components inside A.5's scope (rigid-body EOM and quaternion kinematics, inertia and products,
  the aero table and derivative elements, trim), round 1 (§7) and round 2 (§10.7) recommend
  **numerically verified**. Rounds 3–5 re-checked later fixes (rotor flags, the stability
  monitor; §12.10, §14.9, §16.10) and did not change those recommendations; round 5 recommends
  merging PR #30 (§16.10). The rotor element as a whole stays **implemented** (§10.7). These are
  verifier recommendations. The implementer's round-5 resolution (§17) is not re-checked in that
  report; it was reviewed independently in PR #70, whose non-blocking findings are in issue #85
  (fixed in PR #115). Nothing in that record
  concerns the JSBSim comparison, so it does not change the *benchmark validated* decision
  above.
- **Out of scope / not validated here:** rotors, buoyancy, tabulated propulsion beyond constant
  thrust, aero tables (only the derivative element was exercised), the atmosphere, wind, the
  α̇ path (JSBSim's oracle is first order there: d2 passes only with a first-order tolerance),
  and Earth rotation, which AeroForge does not model (B.3.6).
