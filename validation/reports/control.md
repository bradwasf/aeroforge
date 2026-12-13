# Validation report: `aeroforge.control`

Branch `feat/control`. Environment: python-control 0.10.2, SciPy 1.18.1, NumPy 2.5.5, CPython
3.13.7 (uv.lock). Measured values below are copied from
`uv run python validation/scripts/control_metrics.py` (run 2026-12-10); pass/fail from
`uv run pytest -q` (all control tests pass; the two verifier tests disputed in §15 were
retargeted by the round-4 verifier, §16.2). Tolerances are those stated (with justification)
in the test files and were fixed before the checks were run. Plants are the **synthetic**
models in `tests/control_models.py` (not data for any aircraft).

Proposed status:
- crossovers, GM and PM for n ≤ 20: numerically verified by the round-4 verifier (§16.9); this
  round changes their internals, so re-verification is requested;
- Ms, Mt and the disk margin: **implemented** (R4-D1…D5 fixed and re-checked in round 5;
  R5-D1…D6 fixed in round 6, not yet re-verified);
- LQR/LQI, system identification and the executor: **numerically verified** (rounds 1–4).

The independent review is validation/reports/control-verification.md. Its round-3 and round-4
defects are addressed on this branch: § "Exact margins path", § "Round-4 fixes" and
§ "Round-5 fixes" below, and control-verification.md §15, §17 and §19.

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
| Margins vs python-control `stability_margins` (3 low-order loops, oracle; **known-faulty reference**, see below) | python-control | 1e-6 rel | errors ≤ 1.05e-15 |
| Mt of `ωn²/(s(s+2ζωn))` | `1/(2ζ√(1−ζ²))` = 1.747141394537 | 1e-9 rel | err 1.3e-16 |
| Ms of same loop (now Bruinsma–Steinbuch H∞) | independent 2·10⁵-point grid + refinement | 1e-9 rel | pass |
| Disk margin `k/s` | α = 2, DPM = 90° (Seiler et al.) | 1e-12 rel | α = 1.9999999999999991, DPM = 89.99999999999997° |
| Disk margin `1/(s(s+1))` | independent grid of `(1−L)/(2(1+L))`, DGM/DPM formulas | 1e-9 rel | α 0.894427191000, DGM 8.359506 dB, DPM 48.189685° |
| Crossovers on pitch-hold discrete loop | 10⁶-point brute-force count, \|L\| at each crossover via NumPy | count exact, \|\|L\|−1\| ≤ 1e-9 | pass (1 crossover) |
| Controllability/observability + PBH | constructed uncontrollable/unobservable modes | exact | pass |
| Pole placement | requested poles | 1e-8 rel | pass |
| LQR (CARE) / DLQR (DARE) | scaled residual `are_residual` (‖ΣTᵢ‖/Σ‖Tᵢ‖; not a structured backward error, N7), after Newton refinement; `K = R⁻¹BᵀP`, stability, P ≻ 0 | 1e-9 | 4.73e-17 / 5.81e-17 |
| LQI continuous / discrete | DC gain r → θ = 1 (integral action) | 1e-10 abs | pass |
| ZOH discretisation (lateral, h = 0.05) | eigendecomposition `V e^{Λh} V⁻¹`; `quad_vec` of `∫e^{Aτ}dτ B` | `1e3 cond(V) eps`; 1e-12 | Ad err 5.05e-15 |

Finding: python-control 0.10.2 `stability_margins(method='best')` returned spurious crossovers
on the pitch-attitude-hold loop (PM −171° at 0.82 rad/s, GM 1.14 at 0.263 rad/s) where the
brute-force evaluation shows one crossover at 4.60 rad/s, PM 72°, no phase crossover below
Nyquist. The independent verifier confirmed it (control-verification.md §1). A standalone
transfer-function reproducer is in docs/modules/control.md and pinned by
`test_python_control_margin_reproducer`; from that TF the default call also reports GM 9.535
at ω = 0, which is a pole of L. AeroForge never uses `stability_margins` for a reported
margin.

## Robust margins — `tests/test_control_margins_robust.py` (fixes D1–D3, D8, D9)
Method: docs/modules/control.md "Margins" (gain-bounded log grid, pole/zero-bandwidth
refinement, pencil seeds [BBK1989], Brent polish; H∞ by Bruinsma–Steinbuch). Oracle: the
reviewer's grid-free `tests/control_verify_oracle.py`.

| Check | Reference | Tolerance | Measured |
|---|---|---|---|
| 13 adversarial loops: crossovers at 141 and 1000 rad/s (high gain), `1e-4/s`, `1e5/s`, ζ = 1e-5 and 1e-7 resonances, notch + peak, two imaginary-axis-pole loops, \|D\| = 0.999 and 3, two RHP poles | grid-free oracle | count exact, 1e-9 rel | pass |
| 120 seeded random loops (order 1–7, continuous/discrete, gains over 6 decades) | grid-free oracle | count exact, 1e-9 rel | pass |
| `2e4/(s(s+1))` PM (D1) | `90° − atan ωgc` = 0.40514065415860° | 1e-7 deg | 0.40514065415863° (err 2.8e-14°) |
| same loop, disk α (D2) | `α ≤ 1/(Ms − ½)` = 0.0070959 | — | α 0.0070710 at 141.42 rad/s, Ms 141.426 (was α 0.667) |
| `1e-4/s` PM (D3); `k/s`, k = 1e-6…1e6 | 90° | 1e-7 deg | 90.0 at ωgc 1e-4 (was inf) |
| ζ = 1e-5 resonance PM (D8) | oracle 11.537531975982° | 1e-9 rel in ω | 11.537531975982°, ωgc 9.99951009 / 10.00048988 (was inf) |
| `(s+2)/((s²+1)(s+3))` (D9) | no phase crossover (oracle; arg L ∈ (180°, 191.5°) for ω > 1) | — | GM inf, axis pole at 1 rad/s excluded (was GM 2e-12) |
| `K/(z+1)`, K = 1 (pole at Nyquist, flipped Cayley map) | ωgc = (2π/3)/h, PM = 120° | 1e-9 rel / 1e-7 deg | pass |
| `K/(z²−1)` (poles at z = ±1, grid-only path) | ωgc = asin(K/2)/h, (π − asin(K/2))/h; ωpc = (π/2)/h, GM = 2/K | 1e-9 rel | pass |
| \|D\| = 0.999 loop: crossover at 38.7 rad/s found via the gain bound | `ω² = (4 − c)/(c − 1)`, c = 1/0.999² | 1e-9 rel | pass |
| Gain-crossover bound ≥ every oracle crossover (60 random loops) | oracle | — | pass |
| H∞ peaks (Ms, disk α) on 6 adversarial loops + 60 random stable systems | attained value (LU) 1e-12 rel; oracle finds no \|G\| = (1+1e-8)·peak crossing; pole-centred dense scan ≤ (1+1e-9)·peak | as stated | pass (round 2; superseded for n ≤ 20 by the exact level-set peak below, whose upper bound is proven) |
| Disk gain/phase conversion | closed form (σ = 0); sampled disk boundary (σ ≠ 0) | 1e-12 / 1e-6 rel, 0.05° | pass |
| `loop_margins` cost, pitch-hold loop | — | — | 18 ms per call (was 197 ms) |

## Exact margins path (round-3 fixes R3-D1…D8; exact rational analysis for order ≤ 20 using stdlib integers) — `tests/test_control_exact_margins.py`, `tests/verify_control_r3_margins.py`
Method: docs/modules/control.md "Margins" — for loops of order ≤ 20 an exact rational L from the
binary64 data (Berkowitz [BERKOWITZ1984]), square-free boundary polynomials (Yun [YUN1976]),
Descartes/VCA isolation [COLLINS-AKRITAS1976], exact Routh/Schur stability [HURWITZ1895], exact
level-set H∞ [BRUINSMA-STEINBUCH1990]. Above order 20 the binary64 path is kept and every result is
flagged `unverified`. Values below from `uv run python` on this branch (2026-12-10).

| Check | Reference | Tolerance | Measured |
|---|---|---|---|
| Mt of `wn²/(s(s + 2ζwn))`, ζ = 0.3, 0.1, 1e-3, 1e-7 | `1/(2ζ√(1−ζ²))` | value ≤ analytic·(1+1e-12) ≤ upper·(1+1e-12); upper ≤ value·(1+1e-9) | rel err ≤ 1.3e-15; upper − value = 2.0e-10 rel (set by `rtol` 1e-10) |
| Enclosure width and oracle agreement, 5 loops (through −1, conditionally stable, ζ = 1e-3, discrete, Tustin PID without filter) | round-3 exact oracle (`ExactLoop`) | width ≤ 1e-9 rel; ω inside enclosure ± 1e-12 rel | pass |
| `5(s²+3.0000001)/(s+1)³` (phase crossing 1e-7 from an axis zero) | exact | — | GM 16000000.040396117, enclosure 2 ulp; PM 16.320489945542° ± 1e-12° |
| `2e4/(s(s+1))` PM | `90° − atan ωgc` | inside enclosure | 0.4051406541586289° ∈ [0.4051406541576, 0.4051406541596] |
| `6/(s(s+1)(s+2))` (Nyquist through −1) | GM 1, PM 0 | exact | GM 1.0 [1, 1]; PM 0 ± 1e-12° |
| Tangency `2s/(s+1)²`; all-pass `(s−1)/(s+1)` | — | flagged, not hidden | `crossing_unresolved` (tangency / identically_one), status `unvalidated` |
| Ill-posed loop (1 + D = 0) | — | flag, no raise | `closed_loop_ill_posed` |
| Order > 20, incl. poles at z = ±1 | — | flag, no raise | `unverified`; an endpoint not proven positive or negative → `crossing_unresolved` |
| Verifier round-3 set (`verify_control_r3_margins.py`) | exact oracle | as stated there | 31 pass, 1 fail (`phase_crossing_next_to_axis_zero`: expects a flag the exact path no longer needs; see control-verification.md §15) |
| `loop_margins` cost, 12 verifier loops | — | — | 0.131–0.152 s total (was 0.486–0.537 s at 4541217) |

## Round-4 fixes (R4-D1…D5) — `tests/test_control_exact_r4.py`, `tests/verify_control_r4_margins.py`
Method: docs/modules/control.md "Margins" (peak seeding, range, budgets, balancing). Oracle:
exact rational evaluation in the test file (independent of `exact.py`), and the round-4
verifier's Sturm oracle `tests/control_r4_oracle.py`. Values from runs on 2026-12-10.

| Check | Reference | Tolerance | Measured |
|---|---|---|---|
| `0.2/(z²−1)` Ms (R4-D1) | 1/0.9 (analytic) | value ≤ 1/0.9 ≤ upper | 1.111111111111111 ≤ 1.1111111111111112 ≤ 1.1111111113333334 (was 0.0 / 0.0, status ok) |
| Tustin-PID loops, Ms/Mt bounds (R4-D1) | verifier Sturm oracle | 0 violations | 0 / 180 stable loops (was 14 / 180, all `upper = 0`) |
| Proven upper ≥ exact \|S\|, \|T\|, \|S − ½\| at ≈ 100 rational boundary points (36 stable loops, 3 families) | exact rationals in the test | no slack | pass |
| Verifier fuzz families × 150 (900 loops) | verifier oracle | 0 mismatches | 0 mismatches; 1053 peak proofs hold |
| Overflow: `1e155/(s+1)`, Ms ≈ 5e156, `sqrt`/`f_down` of `10^320`, `10^400` (R4-D4) | exact rationals | bracket property | pass, no raise |
| Caps: 6 modes ζ = 2^−40 clustered within 2^−40; crossing 2^−600 from an axis pole (R4-D3) | — | method `exact`, no raise | pass |
| Budget fallbacks (size, time, failing float path) | — | flagged, no raise, results unchanged under a budget | pass |
| Balancing underflow (R4-D5) | data handed in | equal exact TF | pass; 0 spurious crossings |
| `disk_margin` n = 21; `monte_carlo` flags (R4-D2) | — | flagged; every sample flag kept | pass |
| Worst measured case at n = 20 (guard) | — | — | 8.0 s CPU, 147 MB, exact (dense, exponents ±600; at load 70–110 it reaches the wall budget, §18.5) |
| `loop_margins` cost, 12 verifier loops (interleaved, min of 7) | — | — | 0.083–0.088 s (`5583c1c`: 0.128–0.133 s) |

## Round-5 fixes (R5-D1…D6, N1–N6) — `tests/test_control_exact_r5.py`, `tests/verify_control_r5_margins.py`
Method: docs/modules/control.md "Margins" (Range convention, Budgets and the bound on the total
time). References: analytic values, exact rational comparisons in the test file, and the
round-5 verifier's oracle `tests/control_r5_oracle.py`. Values from runs on 2026-12-10.

| Check | Reference | Tolerance | Measured |
|---|---|---|---|
| Verifier R5-D1…D6 reproducers | verifier oracle / stated behaviour | as in the verifier file | 6 / 6 pass (xfail markers removed) |
| Forced fallback on the verifier's dense n = 20, `2^±300` loop (R5-D5) | — | < 30 s (verifier alarm) | 0.15 s (was > 400 s) |
| Fallback alone, 197 loops (`control_fallback_timing.py`, budget 0) | — | — | `loop_margins` ≤ 0.25 s wall, `disk_margin` ≤ 0.024 s, load 14–16 |
| Budget expiring mid-computation (budget 1 s, 7 dense n = 20 loops) | — | budget + 1 s | ≤ 1.17 s wall |
| One budget per call | — | one deadline for all exact steps | crossings, stability, Ms, Mt, disk see the same deadline |
| Fallback uses no exact arithmetic | — | `_exact_errors` never called | pass |
| Root finder (R5-D6) | — | never raises; ≤ 65 evaluations in bisection | pass |
| Wide level set `balance_edge(6110180)` (R5-D3) | verifier oracle | Mt enclosure | exact, no peak flag |
| `1e300/(1e-300 s + 1)` (R5-D1) | — | exact, no raise | exact; ω_gc reported `DBL_MAX` |
| GM above `DBL_MAX` (N3) | 8e310 analytic | reported `DBL_MAX`, bounds `(DBL_MAX, inf)` | pass; no crossing → `inf` |
| Mutants M2, M3, M7, and reverts of D3/D5/D6 | — | killed by `test_control_exact_r5.py` alone | 6 / 6 killed |

## Verification defects D4–D7, D10 — `tests/test_control_fixes.py`
| Defect | Fix | Check | Measured |
|---|---|---|---|
| D4 unknown measured channel | `analysis.check_channels` raises `ValueError` | misspelt/absent measured, undriven actuator, bad step pairs | raise |
| D5 pole at z = 0 | `s = −∞`, ωn = ∞, ζ = 1, τ = 0 (limit from any direction) | `min_damping` finite; ζ(z = ±1e-300, 1e-300j) → 1 | pass |
| D6 trim on a limit | structured `trim_flags` → `flags`, `status = "unvalidated"`, warning; `trim_policy="raise"` | default altitude hold: `trim_at_limit` on throttle; with `trim={"throttle": 0.5}` no flags | pass |
| D7 NaN telemetry | `ValueError`, state (incl. k) unchanged; also for a missing channel found mid-step | continuation bit-identical to an executor that never saw the fault | pass |
| D10 ill-conditioned CARE | Newton refinement (defect correction), scaled residual `are_residual` reported (not a structured backward error, N7) | scaled residual ≤ 1e-11 (CARE, DARE, CARE with N) | CARE 1.69e-7 → 9.1e-13 (1 step, correction 1.05e-7 rel); DARE 8.4e-12 → 6.3e-17 (3 steps, correction 3.6e-7 rel) |
| A5 summation order | contract "Arithmetic" | `1e16 + 1 − 1e16` cases in SS and PID | exact 0.0 |
| A7 hold breakpoint / clamping; linear formula | contract "Schedules" | hand values | bitwise |
| A8 engage beyond limit | start value clamped | integrator = limit | bitwise |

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
