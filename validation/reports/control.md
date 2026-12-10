# Validation report: `aeroforge.control`

Branch `feat/control`. Environment: python-control 0.10.2, SciPy 1.18.1, NumPy 2.5.5, CPython
3.13.7 (uv.lock). Measured values below are copied from
`uv run python validation/scripts/control_metrics.py` (run 2026-12-10); pass/fail from
`uv run pytest -q` (all control tests pass). Tolerances are those stated (with justification)
in the test files and were fixed before the checks were run. Plants are the **synthetic**
models in `tests/control_models.py` (not data for any aircraft).

Proposed status: **implemented** (unit tests with analytic/independent references; awaiting
independent review before "numerically verified").

## LTI layer — `tests/test_control_lti.py`
| Check | Reference | Tolerance | Measured |
|---|---|---|---|
| Subsystem extraction of block-diagonal model | exact block copy | bitwise | equal |
| `coupling_ratio` | `c/‖A_long‖_F` | 1e-15 rel | pass |
| θ/δe, q/δe, V/δt transfer functions | resolvent `C(sI−A)⁻¹B` (NumPy) | `1e4 eps cond(sI−A)` rel | pass |
| Frequency response φ/δa | NumPy resolvent | `1e3 eps cond` rel | pass |
| Step θ/δe, 0–10 s | Van Loan `expm` integral | 1e-10 × max\|y\| | 4.63e-14 |
| Step metrics, ωn = 2, ζ = 0.3, dt = 1e-3 | analytic OS 37.232610 %, tp 1.6466 s; rise/settling by Brent on the analytic response | OS 3e-4 %-pt; times 1–2 dt | OS 37.232601 %, tp 1.6470 s |
| `K/(s(s+1))`, K = 2: PM, ωgc, delay margin | `ωgc² = (−1+√(1+4K²))/2`, `PM = 90° − atan ωgc` | 1e-9 rel | PM 38.668282492534° (err 1.8e-16); DM err 2.1e-16 |
| `4/(s+1)³`: GM, ωpc, PM | ωpc = √3, GM = 8/K = 2 | 1e-9 rel | errors 0 |
| Discrete `Kh/(z−1)`, K = 5, h = 0.05 | `ω = (2/h) asin(Kh/2)`, `PM = 90° − ωh/2`, GM = 2/(Kh) at Nyquist | 1e-9 rel | errors 0 |
| Margins vs python-control `stability_margins` (3 loops, oracle) | python-control | 1e-6 rel | errors 0 |
| Mt of `ωn²/(s(s+2ζωn))` | `1/(2ζ√(1−ζ²))` = 1.747141394537 | 1e-9 rel | err 1.3e-16 |
| Ms of same loop | independent 2·10⁵-point grid + refinement | 1e-9 rel | pass |
| Disk margin `k/s` | α = 2, DPM = 90° (Seiler et al.) | 1e-12 rel | α = 1.9999999999999991, DPM = 89.99999999999997° |
| Disk margin `1/(s(s+1))` | independent grid of `(1−L)/(2(1+L))`, DGM/DPM formulas | 1e-9 rel | α 0.894427191000, DGM 8.359506 dB, DPM 48.189685° |
| Crossovers on pitch-hold discrete loop | 10⁶-point brute-force count, \|L\| at each crossover via NumPy | count exact, \|\|L\|−1\| ≤ 1e-9 | pass (1 crossover) |
| Controllability/observability + PBH | constructed uncontrollable/unobservable modes | exact | pass |
| Pole placement | requested poles | 1e-8 rel | pass |
| LQR (CARE) / DLQR (DARE) | Riccati residual, `K = R⁻¹BᵀP`, stability, P ≻ 0 | 1e-9 | residual 4.28e-15 / 9.28e-14 |
| LQI continuous / discrete | DC gain r → θ = 1 (integral action) | 1e-10 abs | pass |
| ZOH discretisation (lateral, h = 0.05) | eigendecomposition `V e^{Λh} V⁻¹`; `quad_vec` of `∫e^{Aτ}dτ B` | `1e3 cond(V) eps`; 1e-12 | Ad err 5.05e-15 |

Finding: python-control 0.10.2 `stability_margins(method='best')` returned spurious crossovers
on the pitch-attitude-hold loop (PM −171° at 0.82 rad/s, GM 1.14 at 0.263 rad/s) where the
brute-force evaluation shows one crossover at 4.60 rad/s, PM 72°, no phase crossover below
Nyquist. `method='frd'` agreed with brute force. AeroForge uses its grid-and-Brent locator.

## PID — `tests/test_control_pid.py`
| Check | Reference | Tolerance | Measured |
|---|---|---|---|
| First three outputs (kp 2, ki 1, kd 0.5, tf 0.1, h 0.1) | hand computation in test: 2.0, 1.65, 0.965 | 1e-14 abs | max err 3.3e-16 |
| Derivative on measurement, set-point step | analytic 10 vs 0 | 1e-14 | pass |
| State-space form vs recursion (3 derivative modes, 500 random steps) | same recursion | 1e-11 abs | pass |
| Transfer function | `kp + ki h/(z−1) + kd(z−1)/((tf+h)z − tf)` | 1e-12 rel | pass |
| Anti-windup, plant 1/(s+1), \|u\| ≤ 1, r = 0.9, kp 0.5, ki 4 | naive integrator | AW overshoot ≤ ½ naive and 2 % settling ≤ 0.7× naive | naive 11.07 % / 10.13 s; back-calculation 3.48 % / 3.55 s; conditional 3.36 % / 3.54 s |
| Bumpless engage / retune | output continuity | 1e-15 | pass |

## Controller contract — `tests/test_control_contract.py`
| Check | Reference | Tolerance | Measured |
|---|---|---|---|
| Validation rejects 8 malformed documents | contract rules | — | pass |
| Executor vs python-control `forced_response` of the interconnected discrete closed loop: altitude hold (+autothrottle, 3 PID blocks, `sig_theta_cmd`), 3000 steps | python-control | 1e-9 × max\|signal\| | 2.14e-14 |
| Same, heading hold (2 PID + state-space yaw damper, `sig_phi_cmd`) | python-control | 1e-9 × max\|signal\| | 1.50e-14 |
| JSON round trip, multi-rate hold, schedule (linear/hold), limits | hand values | 1e-15 | pass |
| Bumpless engagement through a cascade | current commands / θ | 1e-15 | pass |

## Autopilot workflows — `tests/test_control_autopilot.py`
Targets re-verified with an independent SciPy ZOH (not python-control):
pitch-damper short-period ζ = 0.7 and yaw-damper Dutch-roll ζ = 0.4 (1e-8 abs), roll pole at
−1/τ (1e-8 rel), pitch-loop `|L(e^{jωc h})| = 1` (1e-10), unit DC tracking for every hold mode
(1e-9). Measured closed-loop properties (ts = 0.02 s; margins at the actuator break):

| Design | Stable | min ζ | Margins | Step |
|---|---|---|---|---|
| pitch damper | yes | 0.065 (phugoid) | elevator GM 31.6 dB, PM −30.3°*, DM 0.557 s, disk α 0.52, Ms 2.15 | — |
| pitch-attitude hold | yes | 0.462 | elevator GM 31.6 dB, PM 71.9°, DM 0.273 s, α 1.40, Ms 1.07 | θ: tr 1.46 s, ts 35.42 s, OS 5.3 % |
| altitude hold (+autothrottle) | yes | 0.458 | throttle GM 46.2 dB, PM 82.0°; elevator GM −25.8 dB, PM 72.7°, DM 0.278 s, α 1.31 | h: tr 3.44 s, ts 9.82 s, OS 7.2 % |
| airspeed on throttle (+pitch hold) | yes | 0.462 | throttle GM 46.2 dB, PM 90.0°, DM 3.044 s, α 1.84 | V: tr 4.10 s, ts 21.78 s, OS 3.2 % |
| yaw damper | yes | 0.400 | rudder GM 39.2 dB, PM −117.2°*, DM 1.194 s, α 1.68 | — |
| roll-attitude hold | yes | 0.245 | aileron GM 25.3 dB, PM 81.3°, DM 0.269 s, α 1.65 | φ: tr 0.42 s, ts 4.08 s, OS 13.0 % |
| heading hold (+yaw damper) | yes | 0.127 | aileron GM −19.4 dB, PM 82.2°; rudder GM 21.3 dB, PM −38.5°*, α 0.67, Ms 1.78 | ψ: tr 1.30 s, ts 21.92 s, OS 22.5 % |
| heading hold without yaw damper | yes | 0.019 | aileron PM 12.0°, α 0.21, Ms 4.82 (warning raised) | ψ: OS 40.8 %, not settled in horizon |

\* Negative PM: the destabilising rotation at that crossover is a phase lead; the loop is
stable (see docs/modules/control.md). Negative GM: gain reduction margin.

## System identification — `tests/test_control_sysid.py`
| Check | Reference | Tolerance | Measured |
|---|---|---|---|
| ARX(2,2,1) noise-free | true coefficients | 1e-10 abs | 1.55e-15 |
| OE(2,2,1) noise-free, perturbed start | true coefficients | 1e-8 abs | 0 |
| ARX 95 % CI coverage, 300 seeded trials, N = 1000, σ = 0.1 | 0.95 ± 3·0.0126 | [0.912, 0.988] | 0.933, 0.930, 0.960, 0.927 |
| OE 95 % CI coverage, 200 trials (`slow`) | 0.95 ± 3·0.0154 | [0.904, 0.996] | 0.950, 0.950, 0.935, 0.925 |
| Whiteness / independence size, correct model, α = 0.05, 300 trials | ≤ α + 3 sd = 0.088 | — | 0.067 / 0.003 |
| Power, under-modelled ARX(1,1) | ≥ 0.9 | — | 1.00 / 1.00 |
| H1 FRF, periodic multisine, rectangular window | exact `H(e^{jωh})` | 1e-10 rel | 1.78e-15; coherence 1 within 1.1e-15 |

## Robustness — `tests/test_control_robustness.py`
Elevator effectiveness scaled by k ~ U(0.2, 1.5 k_up) with the pitch-hold controller fixed, so
the loop is exactly `k L₁`: nominal GM 31.5984 dB ⇒ k_up = 38.0120. Over 24 samples:
0 stability misclassifications vs `k < k_up`; max |GM(k) − |GM₁ − 20 log₁₀ k|| = 8.4e-15 dB
(tolerance 1e-7 dB); stable fraction 0.750. Seeded runs reproduce bit-for-bit; different seeds differ.
