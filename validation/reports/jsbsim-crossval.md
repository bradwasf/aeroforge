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

*(Written after the runs; numbers are copied from the harness output.)*
