# Module: `aeroforge.control`

Educational civilian flight-control design on top of **python-control** (BSD-3, 0.10.2 locked)
and **SciPy** (DECISIONS D-009). AeroForge adds named aircraft models, autopilot workflows, a
controller contract executed by the Rust simulator, system identification and uncertainty
sweeps. Status: **implemented** (validation/reports/control.md). Independently reviewed in
validation/reports/control-verification.md. The defects found there (D1–D10) and in its re-check
(R1–R8, N1–N9, §12) are fixed on `feat/control` and await re-verification (implementer
resolution: §13 of that report). Scope: civilian and academic only — no guidance, targeting or
interception.

**Install.** python-control is an optional extra (DECISIONS D-021): `pip install 'aeroforge[control]'`
(or `uv sync --extra control`). It hard-requires matplotlib (≈58 MB with its dependencies) and
imports `matplotlib.pyplot` on import, so it is kept out of the base install; importing
`aeroforge.control` without it raises `ImportError` naming the extra. Licences of the whole
closure were reviewed and accepted (`licenses/policy.toml`, matplotlib override).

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
- Discrete poles are reported with continuous equivalents `s = ln(z)/dt` (principal branch).
  A pole exactly at `z = 0` (deadbeat, e.g. the `x[k−1]` state of an unfiltered PID derivative)
  has no finite equivalent; it is reported as `s = −∞`, `ωn = ∞`, `ζ = 1`, time constant 0 —
  the limit of `ln(z)/dt` as `z → 0` from any direction, since `ln|z| → −∞` dominates the
  bounded `arg z` (verification D5).

### Margins (`loop_margins`, `crossovers`, `disk_margin`, `peak_gain`; `frequency.py`)
Negative-feedback convention: closed loop `L/(1+L)`. AeroForge **never** uses python-control's
`stability_margins` for a reported margin (see "python-control 0.10.2 defect" below). `L` is
always evaluated from a balanced state-space realisation (`scipy.linalg.matrix_balance`, powers
of two, exact) by a dense complex LU solve; no transfer-function polynomial is formed.

- **Evaluation error** (`frequency.evaluate_with_error`). Every value of `L − D` comes with a
  first-order bound on its rounding error, from the backward stability of LU
  (`|ΔM| ≤ γ₃ₙ |L̂||Û|`, Higham 2002, Thm 9.4) and componentwise perturbation of
  `C (pI − A)⁻¹ B` through an adjoint solve `yᵀ = C (pI − A)⁻¹` [HIGHAM2002]:
  `err = γ (|y|ᵀ(|A| + |p| I)|x| + |y|ᵀ|B| + |C||x|) + 2u|G|`, `γ = 4(3n + 4)u`, `u = 2⁻⁵³`.
  It is a model, not interval arithmetic, so it is checked against exact rational evaluation
  of the same realisation on 60 random modal and 40 companion-form loops with poles clustered
  near `z = 1` (`tests/test_control_recheck_margins_resolution.py`); the worst actual/estimate
  ratio measured was 0.23. For companion-form loops of that kind the relative error of `L` can
  be O(1) (re-check R4); the bound then says so instead of the result being silently wrong.
- **Crossovers** (`frequency.crossings`). Every `|L| = 1` and `Im L = 0, Re L < 0` crossing is
  bracketed by a sign change between grid points whose sign is **verified** (`|value| > err`)
  and polished with Brent's method (`brentq`, `xtol = 1e-15 w`) on re-evaluated `L`. The gain
  function is `f = (D − 1)(D + 1) + 2D Re G + |G|²` with `G = L − D`, which, unlike `|L| − 1`,
  keeps the information in `G` when `|D| ≈ 1` (re-check R3). The grid is the union of:
  1. a log grid (`n_grid = 20000` points) whose upper end is at least the **gain-crossover
     bound** and at least 100 × the largest pole/zero magnitude. For `|D| ≠ 1` the bound is
     `w_max = ||A|| + ||B|| ||C|| / |1 − |D||` (continuous; from
     `|L(jw) − D| ≤ ||C|| ||B||/(w − ||A||)` for `w > ||A||`). For `|D| = 1` it is a
     second-order bound: with Markov parameters `h₁ = CB`, `h₂ = CAB`, `f(jw) = c₂/w² + E`,
     `c₂ = h₁² − 2D h₂`, `|E| ≤ 4K/w³ + (|h₂|/w² + 2K/w³)² + 4|h₁|K/w⁴`, `K = ||C|| ||B|| ||A||²`;
     `w` is doubled from `2||A||` until `|E| < |c₂|/w²`, and beyond it `sign f = sign c₂`
     (derivation in `frequency.gain_crossover_bound`). If `c₂ = 0` no bound exists and the tail
     is flagged. Beyond the grid the analytic sign (`sign(D² − 1)` or `sign c₂`) is the
     right-hand flank. Discrete loops end at the Nyquist frequency `π/dt`, evaluated at
     exactly `z = −1` (re-check R2); `w = 0` is evaluated at exactly `s = 0` / `z = 1`;
  2. **resonance refinement**: around every pole and zero `λ` with `ζ < 0.5` (continuous
     equivalent `ln(z)/dt` for discrete loops), points at `|Im λ| ± |Re λ| u`,
     `u ∈ {0} ∪ [1e-2, 1e4]` (121 log-spaced values). The spacing is set by `|Re λ| ≈ ζ ωn`,
     the resonance's half-power half-bandwidth, so a ζ = 1e-7 resonance is resolved as well
     as a ζ = 0.1 one;
  3. **grid-free seeds**: all imaginary-axis zeros of `1 − L(−s)L(s)` and of `L(s) − L(−s)`,
     computed as finite generalised eigenvalues of Rosenbrock pencils. The first is the SISO
     case of the Hamiltonian singular-value test of Boyd, Balakrishnan & Kabamba (1989)
     [BBK1989]; the second (points where `L(jw)` is real) is a direct construction derived in
     the `frequency` module docstring, not taken from that paper. Discrete loops are mapped
     exactly by the Cayley transform `z = (1+s)/(1−s)`, or `z = −(1+s)/(1−s)` when `L` has a
     pole at `z = −1`. Each seed adds points at relative offsets `1e-2 … 1e-10`. Seeds are only
     grid points; a crossing is reported only after a verified sign change and Brent polish.

  **Verified bracketing** (re-check R1, R4). Unverified points (exact zeros of `Im L`, float
  noise) between two verified points of opposite sign cannot split a crossing into several:
  exactly one is reported. Its uncertainty bracket (`Crossovers.omega_gc_bounds` /
  `omega_pc_bounds`) is the tightest pair of verified points of the right signs found by probing
  at relative offsets `1e-15 … 1` around the root. A crossing is flagged
  `crossing_ill_conditioned` (severity `warning`) when the bracket is wider than `1e-6`
  relative, or the margin it defines changes across the bracket by more than `1e-4°` (PM) or
  `1e-6` relative (GM). Between verified flanks of **equal** sign with unverified points of
  both computed signs, an even number of crossings may hide; that interval is flagged
  `crossing_unresolved` (severity `error`) and nothing is reported in it. A phase crossing is
  reported if, at the polished root, `|Im L| ≤ max(1e-6 |L|, err)` and `Re L < −err`, and
  ignored if `Re L > err` (positive real axis). If neither is verified, it is ignored only
  when the root is within `1e-6` relative of an invariant zero of `L` on the boundary (`L`
  passes through the origin there); otherwise the bracket is flagged `crossing_unresolved`.
- **Flags and status** (D-015). `Crossovers` and `Margins` carry `flags` (each with `code`,
  `severity`, `message`), `eval_error` (largest evaluation-error bound used) and, for
  `Margins`, `status` (`"unvalidated"` if any flag has severity `error`). `crossovers` emits a
  `NumericalConditioningWarning` per flag; `analyse` merges the flags with `channel` set to the
  broken actuator, appends the messages to `warnings` and reports `status` per loop in
  `summary()`.
- **Poles on the stability boundary** (imaginary axis, or unit circle for discrete loops):
  eigenvalues of `A` with `|Re λ| ≤ 1e-10 |λ|` (`||z| − 1| ≤ 1e-10`) — tested for each
  eigenvalue and for the mean of each cluster of up to 4 eigenvalues (a pole of multiplicity
  `m` is perturbed by `O(u^(1/m))`, so its individual eigenvalues can miss the test; the cluster
  is then reported once, at its mean) — that pass the PBH controllability and observability
  tests. Their frequencies are **excluded**: no bracket may contain one, and the `w = 0` /
  Nyquist endpoints are not used as flanks there. This is equivalent to indenting the Nyquist
  contour around the pole with an infinitesimal semicircle, on which `|L| = ∞`, so the
  indentation contributes no finite gain or phase crossover. `Crossovers.axis_poles` lists the
  excluded frequencies. Before this fix, Brent converged onto such a pole and reported a
  "phase crossover" with GM 2e-12 (verification D9).
- **Gain margin**: `1/|L(w_pc)|`; the phase crossover closest to 1 in log terms is reported
  (`< 1` ⇒ a gain *reduction* destabilises, typical of conditionally stable loops with
  integrators). Exact ties go to the lowest frequency.
- **Phase margin**: `180° + arg L(w_gc)` wrapped to (−180°, 180°]; the crossover with the
  smallest `|PM|` is reported; crossovers whose `|PM|` is within `PM_TIE_DEG = 1e-9` of the
  smallest are ties and go to the lowest frequency (re-check N5). A negative value means the
  destabilising rotation at that crossover is a phase *lead*; it does **not** by itself mean
  instability (check `stable`).
- **Delay margin**: `min_i lag_i / w_gc,i` with `lag_i = PM_i mod 360°` in rad — the smallest
  pure delay that rotates a crossover onto −1 (0 if the closed loop is unstable). For a discrete
  loop this is a continuous-time delay; the executor can only realise whole-sample delays.
- **Ms, Mt, disk margin**: H∞ norms of `S = 1/(1+L)`, `T = L/(1+L)` and `S + (σ−1)/2`, computed
  from state-space realisations of `S` and `T` with **no frequency range to choose**
  (`frequency.hinf_norm`). The iteration is a level-set iteration in the style of Bruinsma &
  Steinbuch (1990) [BRUINSMA-STEINBUCH1990]: given a lower bound `g`, the frequencies where
  `|G| = (1 + 2·10⁻¹⁰) g` are the imaginary-axis pencil zeros of `1 − G~G/g²` (the [BBK1989]
  test); `|G|` is evaluated at the midpoints between consecutive frequencies (including
  `[0, ν₁]`) and at the frequencies themselves, and the maximum becomes the new `g`. This
  variant differs from the published algorithm, and no convergence-rate property of the paper
  is claimed for it. Discrete systems use the Cayley map, which preserves boundary values.
  `S`, `T` must be stable (otherwise Ms = Mt = ∞, α = 0).

  **Certificate** (re-check R5). The result is an interval `value ≤ sup|G| ≤ upper`
  (`PeakGain`; `Margins.ms`/`ms_upper`, `mt`/`mt_upper`, `DiskMargin.alpha_bounds`).
  `value` is `|G|` at the reported frequency minus its evaluation-error bound. When that bound
  exceeds `1e-12` relative (closed-loop poles very close to the stability boundary) and the
  system has at most 20 states, `|G|` is instead evaluated in exact rational arithmetic at an
  exactly representable boundary point (`s = jν`, or `z = (1 + jν)/(1 − jν)`, which lies
  exactly on the unit circle) and rounded down (`PeakGain.exact = True`). `upper` is the level
  at which the pencil has no imaginary-axis eigenvalue plus the error bound at the peak. Near
  the peak that pencil is numerically degenerate; the levels `(1 + 10⁻⁸ … 10⁻⁴) g` are then
  tried, each accepted only if every frequency the pencil returns is verifiably not a crossing
  (float with error bound, else exact). The pencil test itself is floating point, so `upper`
  is a computed bound and `value` the rigorous side. On the re-check's R5 loop (discrete, poles at radius `1 − 1e-9`):
  exact peak 1042.9138188497639, `value` 1042.913818849674, `upper` 1042.9416.
- **Disk margin** (skew σ, default 0; Seiler, Packard & Gahinet 2020): `α = 1/‖S + (σ−1)/2‖∞`;
  for σ = 0, `S − 1/2 = (S − T)/2`. The real-axis intercepts of the disk are
  `γmin = (2 − α(1−σ))/(2 + α(1+σ))` and `γmax = (2 + α(1−σ))/(2 − α(1+σ))`. Then
  DGM = `20 log10 min(1/γmin, γmax)` (∞ if the disk contains every positive gain) and
  DPM = `arccos((1 + γmin γmax)/(γmin + γmax))` (`disk_gain_phase`); σ = 0 gives
  `[(2−α)/(2+α), (2+α)/(2−α)]` and `±2 atan(α/2)`. SISO only (MIMO needs slycot).
- **Limitations.** A tangency (`|L|` touches 1 without crossing) is not a crossover; within the
  evaluation error it is flagged `crossing_unresolved`. Crossings hidden in such an interval are
  reported as unresolved, not located: on the re-check's 6-state companion-form R4 loop two
  phase crossovers (0.057, 0.368 rad/s) lie in flagged intervals and the result is
  `unvalidated` (the remedy is a better-conditioned realisation, e.g. modal form). If
  `|D| = 1` and `c₂ = 0` the high-frequency tail is flagged. If a discrete loop has poles at
  both `z = 1` and `z = −1`, no real Cayley centre exists and only the grid and resonance
  refinement are used (tested analytically on `K/(z² − 1)`).
- **Cost.** The adjoint solve roughly doubles the evaluation cost: `loop_margins` on 12
  benchmark loops (every actuator loop of the 7 workflows, plus 2 analytic loops) took 0.55 s
  against 0.28 s before the re-check fixes, `crossovers` 0.48 s against 0.19 s (median of 5,
  same process, host load 9–11). The verifier measured 2.7 s for `loop_margins` before the
  D-fixes on a similar set.

#### python-control 0.10.2 `stability_margins` defect (known-faulty; not used)
`stability_margins(method='best')` uses the `poly` path unless its
`_likely_numerical_inaccuracy` heuristic fires. That path forms `num(z)num(1/z) −
den(z)den(1/z)` from transfer-function coefficients, solves it with `np.roots`, and accepts any
root with `||z| − 1| < eps^(1/deg)` **without re-evaluating `L`** there. It also excludes
`z = −1`, so a phase crossover at the Nyquist frequency is never reported. The independent
verifier read the source and confirmed this in validation/reports/control-verification.md §1.
Minimal standalone reproducer: the pitch-attitude-hold loop of the synthetic model, with
coefficients printed to 17 significant digits. Rounding further moves the poles of this
ill-conditioned polynomial and changes the system.
```python
import numpy as np, control as ct                      # python-control 0.10.2
num = [0.0540363832141546, -0.2108406153285607, 0.30842609262775333,
       -0.2004751020435842, 0.04885324238480149]
den = [1.0, -4.952542830756819, 9.81382041094739, -9.726200934355944,
       4.821112054616064, -0.9561887004506904]
L = ct.tf(num, den, 0.02)
gm, pm, sm, wpc, wgc, wsm = ct.stability_margins(L, returnall=True)
z = np.exp(1j * np.asarray(wgc) * 0.02)
print(wgc, np.abs(np.polyval(num, z) / np.polyval(den, z)))
# wgc = [0.8208 1.869 1.8783 4.6059]; |L| = [2.2047 1.7822 1.7853 0.9984]
print(ct.stability_margins(L))   # GM 9.535 at w = 0 (a pole of L), PM 71.888 at 4.6059
```
Truth (grid-free oracle and `loop_margins`): one gain crossover at 4.6021066 rad/s with
PM 71.90734°, and one phase crossover at the Nyquist frequency 157.08 rad/s with GM 38.012.
The reproducer is pinned in `tests/test_control_margins_robust.py::test_python_control_margin_reproducer`.
The remaining cross-checks against `stability_margins` (`tests/test_control_lti.py`,
`validation/scripts/control_metrics.py`) use only low-order, well-conditioned continuous
loops and are labelled known-faulty. Nothing has been filed upstream.

### Riccati accuracy (`lqr`, `lqi`, `are_residual`)
python-control's Schur-method solution is refined by Newton steps in defect-correction form,
which is the Newton iteration of Kleinman (1968) [KLEINMAN1968] for the CARE and Hewer (1971)
[HEWER1971] for the DARE. With `K` from the current `P` and `Ac = A − BK`, the correction
solves `Acᵀ Δ + Δ Ac = −res` (continuous) or `Acᵀ Δ Ac − Δ = −res` (discrete), where `res` is
the Riccati residual. That operator is the Fréchet derivative of the Riccati map. A step is
accepted only while the backward error decreases (at most 4 steps). `K` and the closed-loop
poles are recomputed from the refined `P`. The cross term `N` is supported.
`are_residual` is the **scaled residual**
`‖Σ Tᵢ‖_F / Σ ‖Tᵢ‖_F` over the residual's terms (`AᵀP, PA, −(PB+N)R⁻¹(BᵀP+Nᵀ), Q`, or their
discrete analogues). It is invariant to scaling the whole equation and is not inflated by
`‖P‖ ≫ ‖Q‖`. It is a normwise residual measure, **not** a rigorous structured backward error
of the Riccati equation (re-check N7); the field names `backward_error*` are kept for
compatibility. `LQRResult` reports `backward_error`, `backward_error_initial` and
`refinement_steps`. Measured on the altitude-weighted 5-state model (`Q = diag(1…3)`,
`R = 0.5`, cond P ≈ 9.5e7):

| | backward error, Schur | after refinement | steps | ‖P − P_Schur‖/‖P‖ |
|---|---|---|---|---|
| CARE | 1.69e-7 | 9.1e-13 | 1 | 1.05e-7 |
| DARE (ZOH, h = 0.02) | 8.4e-12 | 6.3e-17 | 3 | 3.6e-7 |

The last column is the size of the correction, i.e. the forward error of the unrefined
solution to first order. SciPy's `solve_continuous_are(balanced=True)` gave the same 1.69e-7
as python-control; `balanced=False` gave 2.9e-6. Balancing alone therefore does not help here.

## 2. Closed-loop analysis (`analysis.py`)
`analyse(plant, spec)`: continuous plants are ZOH-discretised at `spec.base_ts` (exact for the
piecewise-constant commands the executor produces); the controller is
`controller_statespace(spec)`; signals are connected **by name** (`control.interconnect`).
Free kinematic integrators the loop does not read (`A[:, j] = 0`, e.g. `h`, `psi`) are pruned —
they only add an unobservable pole at z = 1 that would make every loop look marginally stable.
Margins are given for the loop broken at each actuator the controller drives, with all other
loops closed. Warnings flag `|PM| < 30°` or `|GM| < 6 dB` (educational heuristics, not a
certification criterion). Measured plant outputs must have no direct feedthrough.

**Channel validation** (`check_channels`, verification D4). `analyse` raises `ValueError` in
three cases. First, a controller reads a channel that is neither a plant output nor a
`cmd_*` / `ref_<id>` reference: a misspelt or absent measurement (e.g. `nz` on a model without
it) would otherwise become an external input and silently leave the loop open. Second, the
controller writes an actuator that is not a plant input. Third, a step pair names an
input/output that does not exist.

**Trim at a limit** (`trim_flags`, verification D6). The linear analysis ignores limits, so it
describes the executed controller only while every output can move both ways from its trim.
For each PID output (`output_bias`) and state-space output (`offset`), `analyse` records
structured flags, following the D-015 "flag, don't hide" policy:
- `trim_at_limit` (severity `error`): trim ≤ min or ≥ max. This applies to the default throttle
  trim 0 with limits [0, 1]. The result's `status` becomes `"unvalidated"`.
- `trim_near_limit` (severity `warning`): headroom `min(trim − min, max − trim)` below
  `TRIM_HEADROOM_FRACTION = 0.1` of the range.

Each flag carries `code, severity, block, channel, trim, limits, message`. The message is
also appended to `warnings`, and `summary()` includes `flags` and `status`.
`analyse(..., trim_policy="raise")` refuses instead (`ValueError`).

**Defaults.** Workflow trims default to **0**: the spec is then written in perturbation
variables, which is valid for channels whose limits bracket 0 (elevator, aileron, rudder,
`sig_*`). The throttle has no meaningful default; it is physically bounded to [0, 1], and its
trim comes from the trim solution. With trim omitted, a throttle loop is therefore flagged
`trim_at_limit` and the design is `unvalidated`. Pass `trim={"throttle": δt_trim, ...}`.
AeroForge does not invent a throttle trim.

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
the integral time) as a design choice. Bumpless transfer: `engage` clamps the start value to the
limits (`u0`) and sets `I = ((u0 − bias) − P) − D`. Clamping is comparison-based
(`clamp(v, lo, hi)`: `a = lo if lo > v else v`, then `hi if hi < a else a`), so a value already
inside the limits, including a signed zero, is returned unchanged (re-check N3); `retune` keeps the unsaturated output
continuous across a gain change. Non-finite `r`, `y` or `rate` raise `ValueError` and leave the
state unchanged (verification D7); the executor applies the same rule to every channel it reads
(contract "Faults").

## 5. Controller contract
See [docs/contracts/controller.md](../contracts/controller.md). `ControllerExecutor` is the
reference; `controller_statespace` is its linear equivalent. A step or engagement whose
**internal** result is non-finite (an overflowing integrator or state-space state, a NaN that
would reach an actuator) is a fault like a non-finite input: `ValueError`, and every block's
state is restored to its snapshot, so the next valid step continues bitwise as if the faulty
one had not happened (re-check R6, R7). At engagement every read except the bumpless start
value follows rule A3 (a value set earlier in this call, then the controller's own last
value, then the `engage()` argument); the start value comes only from the argument
(re-check R8).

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
[PYCONTROL], [ASTROM-MURRAY2021], [SEILER2020], [BBK1989], [BRUINSMA-STEINBUCH1990],
[KLEINMAN1968], [HEWER1971], [HIGHAM2002], [LJUNG1999], [BOX-PIERCE1970], [WELCH1967], [VANLOAN1978] — see SOURCES.md.
