# Module: `aeroforge.control`

Educational civilian flight-control design on top of **python-control** (BSD-3, 0.10.2 locked)
and **SciPy** (DECISIONS D-009). AeroForge adds named aircraft models, autopilot workflows, a
controller contract executed by the Rust simulator, system identification and uncertainty
sweeps. Status: **implemented** (see validation/reports/control.md; not yet independently
reviewed). Scope: civilian and academic only — no guidance, targeting or interception.

Units: SI, angles rad, rates rad/s, frequencies rad/s; phase in deg and gain margins in dB only
in reported results.

## 1. LTI layer (`lti.py`)
- `LinearModel(A, B, C, D, states, inputs, outputs, dt)` — the form the Rust linearisation will
  return. Aircraft names follow simulator telemetry (`V, alpha, q, theta, h`,
  `beta, p, r, phi, psi`) and actuators (`elevator, aileron, rudder, throttle, flap`).
- `subsystem`, `longitudinal`, `lateral`: **truncation** (rows/columns selected).
  `coupling_ratio = ||A[kept, dropped]||_F / ||A[kept, kept]||_F` reports what was dropped.
  No residualisation.
- Transfer functions (`ss2tf`), step and frequency responses, `step_info` metrics,
  `ctrb`/`obsv` ranks (SVD rank, tolerance `max(m,n) eps s_max`) plus PBH eigenvalue tests,
  `place`, `lqr`/`dlqr`, discretisation (`sample_system`, default ZOH): python-control.
- **LQI**: LQR on the integrator-augmented model. Continuous
  `[x; z]' = [[A, 0], [-Ct, 0]][x; z] + [[B], [0]] u` with `z' = r - Ct x`; discrete with a
  forward-Euler integrator `z+ = z + dt (r - Ct x)`. Control `u = -Kx x - Ki z`.
- Discrete poles are reported with continuous equivalents `s = ln(z)/dt`.

### Margins (`loop_margins`, `crossovers`, `disk_margin`, `peak_gain`)
Negative-feedback convention: closed loop `L/(1+L)`.
- **Crossovers.** python-control 0.10.2 `stability_margins` (default `method='best'`, polynomial
  roots) returned spurious gain/phase crossovers on a lightly damped 5th-order *discrete* loop
  (pitch-attitude hold on the synthetic model: it reported crossovers at 0.82, 1.87, 1.88 rad/s
  and PM −171° where a 10⁶-point evaluation shows a single crossover at 4.60 rad/s with PM 72°).
  `crossovers` therefore evaluates `L` with python-control's state-space frequency evaluation on
  a 20 000-point log grid and refines every sign change of `|L| − 1` and of `Im L` (with
  `Re L < 0`) by Brent's method (`xtol = 1e-12 w`); `w = 0` and the Nyquist frequency are checked
  for real negative `L`. Limitation: a resonance narrower than the relative grid spacing
  (≈7e-4 for six decades) could hide a crossover pair, i.e. damping ratios below ≈3e-4.
- **Gain margin**: `1/|L(w_pc)|`, the phase crossover closest to 1 in log terms is reported
  (`< 1` ⇒ a gain *reduction* destabilises, typical of conditionally stable loops with integrators).
- **Phase margin**: `180° + arg L(w_gc)` wrapped to (−180°, 180°]; the crossover with the
  smallest `|PM|` is reported. A negative value means the destabilising rotation at that
  crossover is a phase *lead*; it does **not** by itself mean instability (check `stable`).
- **Delay margin**: `min_i lag_i / w_gc,i` with `lag_i = PM_i mod 360°` in rad — the smallest
  pure delay that rotates a crossover onto −1 (0 if the closed loop is unstable).
- **Ms, Mt**: `sup|1/(1+L)|`, `sup|L/(1+L)|` (python-control evaluation on a log grid, refined
  with bounded scalar minimisation); only for stable closed loops.
- **Disk margin** (balanced, skew σ = 0; Seiler, Packard & Gahinet 2020): python-control
  `disk_margins` on a grid, refined at the worst frequency. `α = 1/sup|S + (σ−1)/2|`; for σ = 0
  `S − 1/2 = (S − T)/2`, gain range `[(2−α)/(2+α), (2+α)/(2−α)]`, phase `±2 atan(α/2)`.
  SISO only (MIMO needs slycot, not installed).

## 2. Closed-loop analysis (`analysis.py`)
`analyse(plant, spec)`: continuous plants are ZOH-discretised at `spec.base_ts` (exact for the
piecewise-constant commands the executor produces); the controller is
`controller_statespace(spec)`; signals are connected **by name** (`control.interconnect`).
Free kinematic integrators the loop does not read (`A[:, j] = 0`, e.g. `h`, `psi`) are pruned —
they only add an unobservable pole at z = 1 that would make every loop look marginally stable.
Margins are given for the loop broken at each actuator the controller drives, with all other
loops closed. Warnings flag `|PM| < 30°` or `|GM| < 6 dB` (educational heuristics, not a
certification criterion). Measured plant outputs must have no direct feedthrough.

## 3. Autopilot workflows (`autopilot.py`)
All designs are in **discrete time** on the ZOH plant at the controller sample time (default
0.02 s), so the spec executed by the simulator is the one analysed. Sign conventions are checked
on `B` (`B[q, elevator] < 0`, `B[p, aileron] < 0`, `B[r, rudder] < 0`, `B[V, throttle] > 0`).
Two transparent rules are used; they are textbook-style starting points, not tuned flight
software:
1. **Mode targeting (SAS gains)**: a scalar gain `k` is swept on a log grid; the targeted
   closed-loop pole is followed from its open-loop position by nearest-neighbour continuity; the
   first crossing of the target is refined with Brent's method. If the target is not reachable
   the error reports the best value found along the locus.
2. **Crossover placement (attitude/outer loops)**: PI gain `K` such that
   `|K (1 + wi h/(z−1)) G(z)| = 1` at `z = e^{j wc h}`, `wi = wc / integral_ratio`, `ki = K wi`
   (matches the PID's forward-Euler integrator). Closed form; no iteration.

| Workflow | Structure | Gains |
|---|---|---|
| `pitch_damper` | PID(kp) `q → elevator`, ref `cmd_q` | short-period (fastest open-loop oscillatory pair) to ζ target (0.7) |
| `pitch_attitude_hold` | PID `theta → elevator`, rate feedback from `q` | kq as above; PI crossover at wc (default ½ damped SP ωn), integral ratio 5 |
| `altitude_hold` | PID `h → sig_theta_cmd` → pitch hold; autothrottle by default | P crossover at wc (default ⅕ pitch-loop wc) on the closed inner loops |
| `airspeed_hold_throttle` | PI `V → throttle` with pitch hold closed by default | crossover at 2× phugoid ωn |
| `yaw_damper` | state-space washout `K s/(s + 1/τ)` `r → rudder` (ZOH) | Dutch roll to ζ target (0.4), τ = 1 s |
| `roll_attitude_hold` | PID `phi → aileron`, rate feedback from `p` | roll pole to τ (default ½ open-loop); PI crossover 0.25/τ |
| `heading_hold` | P `psi → sig_phi_cmd` (wrapped error) → roll hold (+ yaw damper) | crossover ⅕ roll-loop wc |

Physics notes surfaced by the workflows (on the synthetic test model): an integral speed loop on
throttle with the elevator fixed cancels the zero at s = 0 of `V/throttle` (steady speed is set
by the elevator when `M_V = 0`), hence the default pitch hold; altitude hold on elevator alone
was unstable (slow real pole at ≈ +0.001 rad/s) because the trim point is close to the
speed-stability boundary — the default autothrottle removes this. A pitch damper alone leaves
the phugoid lightly damped (ζ 0.053 open loop → 0.065), so it sets the lowest closed-loop damping. Limits default to generic values (`DEFAULT_LIMITS`), not aircraft data.

## 4. Discrete PID (`pid.py`)
Parallel form, `e = r − y`. Derivative `kd s/(tf s + 1)` discretised by backward Euler
`s → (1 − z⁻¹)/h`: `D[k] = tf/(tf+h) D[k−1] + kd/(tf+h)(x[k] − x[k−1])` (derivation: multiply
`D (tf(1−z⁻¹) + h) = kd (1−z⁻¹) x` out). Derivative on error, on measurement (`x = −y`, no
set-point kick), or from a measured rate channel (`D = −kd m`). Forward-Euler integrator. The
equivalent transfer function from `e` (derivative on error) is
`C(z) = kp + ki h/(z−1) + kd (z−1)/((tf+h) z − tf)`. Anti-windup structures (back-calculation
with tracking gain `kt`, conditional integration) follow the standard forms described by
Åström & Murray (2021, chapter on PID control); the workflows use `kt = ki/kp` (tracking time constant equal to
the integral time) as a design choice. Bumpless transfer: `engage` sets `I = u_now − bias − P − D`;
`retune` keeps the unsaturated output continuous across a gain change.

## 5. Controller contract
See [docs/contracts/controller.md](../contracts/controller.md). `ControllerExecutor` is the
reference; `controller_statespace` is its linear equivalent.

## 6. System identification (`sysid.py`)
- **ARX** `A(q) y = q^{−nk} B(q) u + e` by linear least squares (`lstsq`);
  `cov = σ² (ΦᵀΦ)⁻¹`, `σ² = RSS/(M − d)` (Ljung 1999). Consistent for white equation error.
- **Output error** `y = q^{−nk} B/F u + e` by Levenberg–Marquardt (`scipy.optimize.least_squares`)
  on the simulation error from rest, started from ARX; analytic Jacobian
  `∂ŷ/∂b_i = q^{−(nk+i)}/F u`, `∂ŷ/∂f_j = −q^{−j}/F ŷ`; `cov = σ² (JᵀJ)⁻¹` (asymptotic, white
  output noise).
- Confidence intervals are asymptotic normal `θ ± z σ_θ`.
- **Whiteness** (Box & Pierce 1970): `Q = N Σ_{τ=1..M} (r_ε(τ)/r_ε(0))² ~ χ²(M)`.
  Using fitted residuals makes the test conservative (Box & Pierce reduce the degrees of
  freedom for fitted ARMA parameters); not corrected here.
- **Independence**: `r = [r_εu(0..M−1)]`, `r_εu(τ) = (1/N) Σ ε_t u_{t−τ}`. If ε is white and
  independent of a stationary u, `Cov(r_εu(τ1), r_εu(τ2)) = σ² R_u(τ1 − τ2)/N`, so
  `N rᵀ (r_ε(0) R_u)⁻¹ r ~ χ²(M)`. ARX residuals are orthogonal to the regressors by
  construction, which makes this test conservative for the lags in the model.
- **Spectral FRF**: `H1 = S_uy/S_uu` with Welch-averaged periodograms (Welch 1967) from
  `scipy.signal.csd/welch` (`csd(u, y)` averages `conj(U) Y`), coherence `|S_uy|²/(S_uu S_yy)`;
  unexcited bins are `nan`. With random excitation, windowing biases the estimate
  (leakage); periodic excitation over whole periods with a rectangular window is exact.
  No parametric fit to the FRF is provided yet.

## 7. Robustness (`robustness.py`)
Monte Carlo over user parameter distributions (`Normal`, `Uniform`), `numpy.random.default_rng(seed)`,
parameters drawn in sorted-name order. For each sample: closed-loop stability, spectral radius,
minimum damping, and per-actuator `|GM|` dB, `|PM|` deg, delay margin and disk α (zero for
unstable samples). `worst_case()` gives the extreme sample and its parameters; `percentiles()`
the spread. Runs serially in Python (~0.1–0.2 s per sample for a 5-state plant); large sweeps
belong in the Rust Monte Carlo once linearisation is available there.

## Validity and limitations
- Linear, time-invariant, small-perturbation analysis about one trim point; limits, wrap and
  biases are ignored in analysis (the executor applies them).
- Design rules are educational defaults; results must be checked with nonlinear simulation and
  real actuator/sensor dynamics (none are modelled: no actuator lag, sensor noise or delay).
- Margins are SISO, one loop broken at a time; MIMO disk margins need slycot.
- Tests use **synthetic** linear models (`tests/control_models.py`), not data for any aircraft.

## Sources
[PYCONTROL], [ASTROM-MURRAY2021], [SEILER2020], [LJUNG1999], [BOX-PIERCE1970], [WELCH1967],
[VANLOAN1978] — see SOURCES.md.
