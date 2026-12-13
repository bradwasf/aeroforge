# Module: `aeroforge.control`

Educational civilian flight-control design on top of **python-control** (BSD-3, 0.10.2 locked)
and **SciPy** (AeroForge builds on them rather than re-implementing LTI tooling; python-control is an optional extra, see Install). AeroForge adds named aircraft models, autopilot workflows, a
controller contract executed by the Rust simulator, system identification and uncertainty
sweeps. Status: **implemented** (validation/reports/control.md). Independently reviewed in
validation/reports/control-verification.md. The defects found there (D1–D10), in its re-check
(R1–R8, N1–N9, §12), in the round-3 re-check (R3-D1 … R3-D8, §14) and in the round-4 re-check
(R4-D1 … R4-D5, §16) are fixed on `feat/control`. The round-4 fixes await re-verification
(implementer resolutions: §13, §15 and §17 of that report). Scope: civilian and academic only — no guidance, targeting or
interception.

**Install.** python-control is an optional extra: `pip install 'aeroforge[control]'`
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

### Margins (`loop_margins`, `crossovers`, `disk_margin`, `peak_gain`; `frequency.py`, `exact.py`)
Negative-feedback convention: closed loop `L/(1+L)`. AeroForge **never** uses python-control's
`stability_margins` for a reported margin (see "python-control 0.10.2 defect" below). Margins
use two paths — exact arithmetic for loops of at most 20 states, and a flagged floating-point
path above 20 states; `Margins.method` / `Crossovers.method` says which one was used.

**Exact path: loops of at most 20 states** (`frequency.EXACT_MAX_STATES`; `exact.py`).
Every binary64 number is a rational, so the data handed in has an exact rational transfer
function. "Exact" refers to that binary64 data. Rounding that happened upstream (for example a
float TF→SS conversion) is a modelling error, outside this computation.
- **Transfer function.** State space: the entries are scaled by a common power of two to
  integers. `χ_A` and `χ_{A−BC}` come from Berkowitz's division-free algorithm
  [BERKOWITZ1984], and by the determinant lemma `L = D + (χ_{A−BC} − χ_A)/χ_A`. A transfer
  function is used through its own coefficients, never through a float realisation. Common
  factors (hidden modes) are cancelled by an exact gcd and kept for the internal-stability test.
  `frequency.realisation` balances the matrices by powers of two for the float evaluation only
  when that is exact, i.e. no entry overflows or becomes subnormal. Otherwise the data stay as
  handed in, so the exact transfer function is always that of the input data (R4-D5).
- **Crossings.** Continuous loops use `s = jv`. Discrete loops use `z = (1 + jv)/(1 − jv)` with
  `v = tan(w dt/2)` (`z = 1` ↔ `v = 0`, `z = −1` ↔ `v → ∞`), applied to integer polynomials.
  Writing `N(jv) = E_N(x) + jv O_N(x)` with `x = v²` (likewise for `Dn`):
  - gain crossings are the positive roots of odd multiplicity of
    `F = E_N² + x O_N² − E_D² − x O_D²`;
  - phase crossings are those of `H = O_N E_D − E_N O_D` where
    `R = E_N E_D + x O_N O_D < 0`. Roots shared by `H` and `R` (`L = 0` or a pole on the
    boundary) are divided out first.

  Square-free decomposition uses Yun's algorithm [YUN1976], skipped when a modular gcd proves
  `gcd(f, f')` constant. Root isolation uses Descartes' rule of signs [COLLINS-AKRITAS1976] on
  `(2^−k₁, 2^k₂)` (Cauchy bounds). It splits geometrically at powers of two first, so roots
  spread over thousands of binades cost a logarithmic number of steps, and then bisects each
  octave dyadically (Vincent–Collins–Akritas). Roots are refined by exact bisection. **No crossing can be missed:** every
  real root of the polynomial is isolated. `w = 0` and the Nyquist frequency are phase
  crossings when `L` is finite, real and negative there, decided exactly. Boundary poles
  (`Crossovers.axis_poles`) are excluded (Nyquist indentation).
- **Brackets and margin intervals** (R3-D6).
  - Frequency brackets are `√x` of the isolating interval, rounded outwards. This is proven
    for continuous loops. For discrete loops it is `2 atan(√x)/dt`, widened by 4 ulps; libm
    `atan` is assumed accurate to within those 4 ulps, not proven.
  - GM at a phase crossing is `|Dn|²/(−R)`, enclosed exactly on the isolating interval and
    rounded outwards (proven). The enclosure uses the Taylor form at the interval's left end,
    which is tight once the bracket is narrower than the distance to the nearest root of `R`
    (R4-D3; the earlier monomial-basis enclosure needed hundreds of extra bisections on
    clustered loops).
  - PM is `atan2(−vH, −R)`. The box of `(−R, −vH)` is exact; its corner angles are taken in
    binary64 and widened by `1e-12°` (libm `atan2` assumed).

  These intervals are `Margins.gain_margin_bounds` / `phase_margin_bounds` and
  `Crossovers.gm_bounds` / `pm_bounds`.
- **Degenerate crossing sets** are flagged `crossing_unresolved` (severity `error`, field
  `reason`) and not reported as crossings. Three cases count:
  - `|L|` touches 1 without crossing (`tangency`: even multiplicity of `F`), or `L` touches the
    negative real axis (even multiplicity of `H` with `R < 0`);
  - `|L| ≡ 1` (all-pass: `identically_one`);
  - `L` real at every frequency (`identically_real`).

  The crossing set is computed exactly, but it changes under an arbitrarily small
  perturbation of the loop, so the margin is not a continuous function of the model there.
- **Closed-loop stability** (`frequency.closed_loop_stable`) is decided on the exact
  characteristic polynomial `hidden·(N + Dn)`. It uses the Routh array in rational arithmetic,
  or, for discrete loops, the bilinear map followed by Routh (a degree drop means a root at
  `z = −1`) [HURWITZ1895]. No tolerance is involved, so a closed loop with damping `1e-11`
  is stable and gets its (large) peak (R3-D5).
- **Ms, Mt, disk margin** (`frequency.hinf_norm` → `exact.exact_peak`): H∞ norms of
  `S = Dn/(Dn + N)`, `T = N/(Dn + N)` and `S − 1/2`. With `|P/Q|² = U(x)/V(x)`, the level-set
  iteration of Bruinsma & Steinbuch [BRUINSMA-STEINBUCH1990] is run exactly:
  1. For a level `g`, test `gV − U` for positive roots of odd multiplicity (Descartes, then
     exact isolation).
  2. Evaluate `U/V` exactly at the midpoints of the intervals where `gV − U < 0`; the largest
     value becomes the new lower bound.
  3. Stop when `g = best·(1 + 2·10⁻¹⁰)²` has no such root. This proves `U/V ≤ g` everywhere;
     `x = 0` and `x → ∞` are compared directly.

  Step 3 is a proof only if `gV − U > 0` at a known point, which holds because `g > best` and
  `best` is an attained sample. So `best` must be positive (R4-D1). Up to `5583c1c` the start
  was `U/V` at `x = 0` and `x → ∞` plus float pole hints. An integrator gives `S(0) = 0`, a
  pole at `z = −1` gives 0 at Nyquist, and real discrete closed-loop poles give no hint, so
  `0/(1+…) = 0` was accepted as a "proven" upper bound: `0.2/(z²−1)` returned Ms = ms_upper = 0
  instead of 1/0.9. The search now also starts from exact samples at `x = 4^k`
  (`k = −12…12`). If all samples are 0, it uses one of any `deg U + 1` positive integers, and it
  checks `upper ≥ value > 0`.

  `value` (`Margins.ms`, `mt`) is `√best` rounded down, attained at an exact boundary point;
  `upper` (`ms_upper`, `mt_upper`) is `√g` rounded up. Both are **proven**. Float pole
  frequencies are only starting points, so a resonance they miss is found by the exact test
  (R3-D3: true Ms 6962.9955, previously reported as 1.0). `DiskMargin.alpha_bounds` is
  `(1/upper, 1/value)` rounded outwards (R3-D7).
- **Range** (R4-D4). Rationals are converted to binary64 by directed rounding with no
  intermediate float (integer square roots for `√`). A value above `DBL_MAX` gets the bounds
  `[DBL_MAX, inf]`, never an exception or a false lower bound of `inf`. Crossovers up to `DBL_MAX`
  rad/s and peaks up to `DBL_MAX` are handled (`1e155/(s+1)`; a closed-loop damping of 1e-160
  gives Ms ≈ 5e156).
  **Convention (R5 N2/N3):** a margin, peak or crossover frequency above `DBL_MAX` is *reported*
  as `DBL_MAX`, with bounds `(DBL_MAX, inf)`. `inf` as a reported value is reserved for "does not
  exist": `gain_margin = inf` means no phase crossing, `phase_margin_deg = inf` no gain crossing.
  Example: `1e-310/(s+1)³` has GM = 8e310, reported `gain_margin = DBL_MAX`
  (`gain_margin_db` = 20·log10(`DBL_MAX`) = 6165.09, N7), `gain_margin_bounds = (DBL_MAX, inf)`.
  One exception: `ms` / `mt` (and their upper bounds) are `inf` when the closed loop is
  unstable, because the H-infinity norm of an unstable system is infinite; there `inf` means
  "unbounded", not "does not exist" (N11).
- **Transfer functions whose realisation overflows** (R5-D1). `1e300/(1e-300 s + 1)` has finite
  coefficients, but python-control's realisation is monic and has `C = inf`. The exact path needs
  only the coefficients, so such a loop is handled exactly (its gain crossover, near 1e600 rad/s,
  is reported as `DBL_MAX`). Only the floating-point path needs finite matrices; if it runs
  (budget fallback), it returns `crossing_unresolved` / `peak_failed` with
  `reason = "float_failed"`.
- **Budgets** (R4-D3, R5-D5). Exact arithmetic has no fixed cost, so three guards apply:
  - each public call (`loop_margins`, `crossovers`, `disk_margin`, `peak_gain`, and
    `frequency.crossings` / `hinf_norm` / `closed_loop_stable`) has **one** wall-time budget
    `exact.EXACT_TIME_BUDGET` = 20 s for all of its exact work: forming the exact transfer
    function (Berkowitz, gcd), the crossing set, closed-loop stability and every peak. Nested
    calls share the outer budget. (Round 5 gave each crossing set and each peak its own 20 s, so
    `loop_margins` could spend 4 × 20 s.) `analysis.analyse` is one public call too: all of its
    `loop_margins` calls (one per actuator channel) share one budget (N10). `robustness.monte_carlo`
    runs one `analyse` per sample, each with its own budget, so its exact work is bounded by
    `n` × (`EXACT_TIME_BUDGET` + 1 s), not by one budget: a shared budget would make which
    samples are exact depend on the samples before them and on the host load.
  - a size guard `exact.EXACT_MAX_BITS` = 60 000 bits applies to the boundary-polynomial
    coefficients;
  - bisection loops are capped by Mahler's root-separation bound [MAHLER1964], and refinement
    of an isolated root to a relative width by a proven octave bound (`log2(1/rel) + 2`
    bisections; isolating intervals are at most one octave wide). Reaching any cap raises
    `ExactBudgetExceeded` like the other guards (R6-D1: a silent cap of 4000 bisections used to
    report `1e300/(5e-324 s² + 1e300 s + 1)` exactly with ω_gc = 2.36e21 rad/s instead of 1).

  When any guard is exhausted, `ExactBudgetExceeded` is raised internally. The result then comes
  from the floating-point path and carries the flag `unverified` with `reason = "exact_budget"`
  (`kind = "peak"` for a peak, `kind = "stability"` when closed-loop stability was decided by
  floating-point eigenvalues). The fallback uses the first-order error *estimate* only: it does
  no exact arithmetic at all (R5-D5; round 5 evaluated the error exactly at every grid point
  with no budget, which ran for 366–442 s). Once the budget has run out, every later exact
  step of the same call stops at its next check. If the float path itself fails (overflow in its
  pencils, a realisation that is not finite), the result has no crossings and the flag
  `crossing_unresolved` with `reason = "float_failed"`; a failed peak search is `peak_failed`,
  in `loop_margins` and (since R5-D4) in `disk_margin`; Brent's method falls back to bisection
  on the binary64 grid (≤ 64 steps) instead of raising (R5-D6). Valid loops never raise from
  `loop_margins`, `crossovers` or `disk_margin`. `peak_gain` returns an unproven estimate with a
  `NumericalConditioningWarning` (R5-D2) and keeps its documented `ValueError` for a boundary
  pole. A budget never changes a result that is returned. The time budget depends on the host
  load, so a loop near it can come back exact on one run and flagged on another.

  **Bound on the total time** (R5-D5): one call takes at most
  `EXACT_TIME_BUDGET` + *overshoot* + *fallback*. The overshoot is the time from the deadline to
  the next budget check (the checks sit in every bisection, root-isolation, gcd, Routh and
  Berkowitz loop). The fallback's cost does not depend on the exact data: a grid of about
  `n_grid` points, at most `2n + 8` Brent polishings per crossing kind (a loop of order `n` has
  at most `n` crossings of each kind; extra brackets are noise and are flagged
  `crossing_unresolved`), and at most 60 pencil iterations per peak. Measured 2026-12-10 under
  host load 14–16 on 18 cores (`validation/scripts/control_fallback_timing.py`, wall time):
  - fallback alone (`EXACT_TIME_BUDGET = 0`), 197 loops (the round-5 families, 15 seeds each;
    dense n = 20 with entries `2^±60…2^±300`; the R5-D3/D6 reproducers): `loop_margins` at most
    **0.25 s**, `disk_margin` at most 0.024 s;
  - a budget that expires in the middle of the exact work (`EXACT_TIME_BUDGET = 1` s on dense
    n = 20 loops that need 1.3–3.8 s exactly, or more): `loop_margins` at most **1.17 s**, so
    overshoot + fallback ≤ 0.17 s;
  - the real 20 s budget, on dense n = 20 loops (`2^±600`, `2^±700`) whose exact work really
    exceeds it: totals **20.011–20.199 s** (overshoot + fallback ≤ 0.2 s). Other dense loops
    finished exactly within it (up to 19.2 s).

  The documented bound is therefore `EXACT_TIME_BUDGET` + 1 s for loops of at most 20 states
  (five times the largest overshoot + fallback measured under load).

  Worst cases of the exact path (round 5), one process each, `/usr/bin/time -l`, host load
  40–54 on 18 cores. These are effectively CPU times: at load 70–110 the `±600` loop reaches the
  20 s wall budget and falls back (round-5 verifier); the total is then bounded as above.

  | n = 20 loop | Time | Max RSS | Result |
  |---|---|---|---|
  | dense, entries `N(0,1)·2^k`, `k ∈ [−100, 100]` | 0.59 s | 138 MB | exact |
  | dense, `k ∈ [−120, 120]`, closed-loop stable | 0.76 s | 145 MB | exact |
  | dense, `k ∈ [−300, 300]` | 3.1 s | 142 MB | exact |
  | dense, `k ∈ [−600, 600]` (num/den 24 019 bits) | 8.0 s | 147 MB | exact |
  | dense, `k ∈ [−1000, 1000]` (num/den 39 298 bits) | 2.8 s | 144 MB | size guard → float, which fails (overflow) → `crossing_unresolved` / `unverified` |
  | TF, coefficients `2^±1000` | 0.75 s | 140 MB | exact |
  | subnormal dense entries | 3.3 s | 146 MB | exact |
  | 10 modes, ζ = 2^−40, clustered within 2^−40 | 0.24 s | 139 MB | exact |
  | phase crossing within 2^−600 of an axis pole | 0.07 s | 137 MB | exact |

  Before this round, the round-4 verifier's worst case was 23.6 s and then a raise, and the
  largest RSS was 428 MB. My `k ∈ [−100, 100]` construction took 11 s and 1.7 GB in the
  crossing isolation before geometric splitting was added.
- **Evaluation error** (`frequency.evaluate_with_error`, used by the float path and as an API).
  For at most 20 states the returned error is the actual error against the exact value of the
  same realisation at the same binary64 point, rounded up, plus `2u|G|` (proven; R3-D4). For a
  discrete loop the point is the rounded `e^{jw dt}`; its distance from the unit circle is not
  included.

**Floating-point path: more than 20 states.** This is the search of the previous rounds. It
uses a log grid bounded by the loop gain:
- `w_max = ||A|| + ||B|| ||C|| / |1 − |D||`, or a second-order Markov-parameter bound when
  `|D| = 1` (`frequency.gain_crossover_bound`);
- refinement around every pole and zero with `ζ < 0.5`;
- grid-free seeds from Rosenbrock pencils: the SISO case of the Boyd–Balakrishnan–Kabamba test
  [BBK1989] for `|L| = 1`, and a direct construction for `Im L = 0`, Cayley-mapped for discrete
  loops.

Sign changes are *resolved* against the first-order error estimate
`err = γ (|y|ᵀ(|A| + |p| I)|x| + |y|ᵀ|B| + |C||x|) + 4[max((|y| + 2⁻¹⁰⁷⁴)ᵀ|r|, |C||M⁻¹r|) + 2⁻¹⁰⁷⁴‖C‖₁] + 2u|G| + 2⁻¹⁰⁷⁴`,
with `r = B − M x` and `γ = 4(3n + 4)u`, and polished with Brent's method. The first term is
from LU backward stability, Higham 2002 Thm 9.4 [HIGHAM2002].

The bracket (issue #121, PR #123 review) rests on the identity
`C x − C x_exact = −y*ᵀr = −C(M⁻¹r)`, exact for the exact adjoint `y*`. It is estimated two
ways: with the computed adjoint, and with one more solve for `M⁻¹r` (a refinement step used
only for the estimate; `G` is unchanged). The `2⁻¹⁰⁷⁴` parts cover adjoint and solution
components below the binary64 range. The residual is formed row by row after exact
power-of-two shifts, so it does not under- or overflow.

The estimate is **not a bound**. Measured coverage:

| Version | Coverage |
|---|---|
| Without the bracket | actual/estimate up to 26.7 on companion forms and 1.1e14 on an all-pass (R3-D4); misses on 133 of 2300 extreme realisations (#121) |
| First residual term alone | 8 misses in about 7100 points of the review corpus |
| Now | 0 misses in four seeded corpora, 18 881 evaluated points in all (validation report) |

**Remaining limit.** The computed adjoint and the correction are accurate in equilibrated
units, not componentwise. A point where both are wrong componentwise (for example, `M` ill
conditioned in those units) can still be missed, and `G` itself can be wrong there. The fix is
componentwise refinement, a follow-up.

**Cost.** On ordinary loops the estimate grows by up to 12% at n = 6 and 6% at n = 24–40.
`evaluate_with_error` under `estimates_only` costs 2.4–2.8× what it did before #121,
`crossings` at n = 24 costs 2.5×, and `_csolve` alone 1.3–1.9× (interleaved timings under load;
validation report).
(R3-D1). The H∞ `upper` is a floating-point pencil result, and a sharp resonance can be missed
(R3-D3). Every result of this path therefore carries the flag `unverified` (severity `error`, so
`status = "unvalidated"`). Unresolvable intervals and endpoints are flagged
`crossing_unresolved`; since R3-D2 the `w = 0` and Nyquist endpoints are flagged too, never
dropped. Failures of the float peak search (no Cayley centre, a singular Cayley map) are
returned as the flag `peak_failed`, not raised (R3-D5).

- **Flags and status.** `Crossovers`, `Margins` and `DiskMargin` carry `flags` (each
  with `code`, `severity`, `kind`, `interval`, `message`; exact-path degeneracies and
  `unverified` also have `reason`: `order_above_20` or `exact_budget`; `kind` is `all`,
  `peak` or `stability`; `stability_unresolved` means the exact stability test ran out of
  budget and the floating-point one failed, so the loop is treated as unstable). `DiskMargin` also has
  `method` and `status` (R4-D2).
  `Margins.status` is `"unvalidated"` if any flag has severity `error`. `crossovers` emits a
  `NumericalConditioningWarning` per flag; `analyse` merges the flags with `channel` set to the
  broken actuator, appends the messages to `warnings` and reports `status` per loop in
  `summary()`. An ill-posed loop (`1 + L(∞) = 0`) gets `closed_loop_ill_posed` instead of an
  exception.
- **Gain margin**: `1/|L(w_pc)|`; the phase crossover closest to 1 in log terms is reported
  (`< 1` ⇒ a gain *reduction* destabilises, typical of conditionally stable loops with
  integrators). Exact ties go to the lowest frequency.
- **Phase margin**: `180° + arg L(w_gc)` wrapped to (−180°, 180°]. The crossover with the
  smallest `|PM|` is reported. Crossovers whose `|PM|` is within `PM_TIE_DEG = 1e-9` of the
  smallest are ties, and go to the lowest frequency (re-check N5). A negative value means the
  destabilising rotation at that crossover is a phase *lead*; it does **not** by itself mean
  instability (check `stable`).
- **Delay margin**: `min_i lag_i / w_gc,i` with `lag_i = PM_i mod 360°` in rad: the smallest
  pure delay that rotates a crossover onto −1 (0 if the closed loop is unstable). For a discrete
  loop this is a continuous-time delay; the executor can only realise whole-sample delays.
- **Disk margin** (skew σ, default 0; Seiler, Packard & Gahinet 2020): `α = 1/‖S + (σ−1)/2‖∞`;
  for σ = 0, `S − 1/2 = (S − T)/2`. The real-axis intercepts of the disk are
  `γmin = (2 − α(1−σ))/(2 + α(1+σ))` and `γmax = (2 + α(1−σ))/(2 − α(1+σ))`. Then
  DGM = `20 log10 min(1/γmin, γmax)` (∞ if the disk contains every positive gain) and
  DPM = `arccos((1 + γmin γmax)/(γmin + γmax))` (`disk_gain_phase`); σ = 0 gives
  `[(2−α)/(2+α), (2+α)/(2−α)]` and `±2 atan(α/2)`. SISO only (MIMO needs slycot).
- **Limitations.**
  - The exact path is exact for the binary64 data, not for the physical system. A crossing set
    that is degenerate in the data is flagged, but a nearly degenerate one is not: a phase
    crossing `1e-7` from a passage through the origin is reported exactly, with its GM
    (1.6e7).
  - Above 20 states, or when a budget is exhausted, every result is `unvalidated`.
  - Values above `DBL_MAX` are reported as `DBL_MAX`, with bounds `(DBL_MAX, inf)`; `inf`
    means the crossing does not exist (R5 N3).
  - The discrete frequency brackets and the PM interval rely on libm `atan` / `atan2`
    accuracy.
- **Cost** (measured 2026-12-10). The run used separate processes, median of 5, two runs, host
  load 9–31 on 18 cores. The set was the 10 actuator loops of the 7 autopilot workflows plus
  `2e4/(s(s+1))` and a ζ = 1e-3 resonance.

  | Measurement | This round (exact path) | `4541217` | `90c89d0` |
  |---|---|---|---|
  | `loop_margins`, all 12 loops | 0.131–0.152 s | 0.486–0.537 s | 0.234–0.269 s |
  | Slowest single loop | 28–31 ms | — | — |
  | Order-20 cascade (ζ = 2e-3) | 0.053–0.061 s | — | — |
  | Order-20 dense, cond 1e4, closed-loop stable | 0.24 s | 1.89 s | 0.21–0.25 s |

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

| | LAPACK | backward error, Schur | after refinement | steps | ‖P − P_Schur‖/‖P‖ |
|---|---|---|---|---|---|
| CARE | Accelerate (macOS arm64) | 1.69e-7 | 9.1e-13 | 1 | 1.05e-7 |
| CARE | OpenBLAS (Linux arm64) | 5.7e-8 | 3.5e-13 | 3 | 3.5e-8 |
| DARE (ZOH, h = 0.02) | Accelerate (macOS arm64) | 8.4e-12 | 6.3e-17 | 3 | 3.6e-7 |
| DARE (ZOH, h = 0.02) | OpenBLAS (Linux arm64) | 8.4e-11 | 5.3e-17 | 2 | 3.6e-6 |

The last column is the size of the correction, i.e. the forward error of the unrefined
solution to first order. SciPy's `solve_continuous_are(balanced=True)` gave the same 1.69e-7
as python-control with Accelerate; `balanced=False` gave 2.9e-6. Balancing alone therefore
does not help here.

The Schur figures are set by the LAPACK build's rounding on this ill-conditioned problem, not
by the method: Windows arm64 runners gave the OpenBLAS Schur backward errors above, Windows x64
runners 2.6e-8–3.2e-8 (CARE) and 3.7e-11–1.0e-10 (DARE), depending on the CPU. What holds on
every build is that the refined solution agrees with an exact-arithmetic Newton reference to
1e-9 (`tests/verify_control_recheck_riccati.py`), and that the Schur forward error lies within
the first-order perturbation bounds `‖res‖_F / (σ_max(L) ‖P‖_F)` and
`‖res‖_F / (σ_min(L) ‖P‖_F)`, `L` the Fréchet derivative of the Riccati map.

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
structured flags so out-of-domain or saturated trims are flagged rather than hidden:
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
the spread. Every validity and accuracy flag of every sample's `analyse` is kept in `UncertaintyResult.flags`,
each with its `sample` index. `sample_status`, `status` and `flag_counts()` aggregate them, and
none is dropped (R4-D2). Runs serially in Python (~0.1–0.2 s per sample for a 5-state plant);
large sweeps belong in the Rust Monte Carlo once linearisation is available there.

## Validity and limitations
- Linear, time-invariant, small-perturbation analysis about one trim point; limits, wrap and
  biases are ignored in analysis (the executor applies them).
- Design rules are educational defaults; results must be checked with nonlinear simulation and
  real actuator/sensor dynamics (none are modelled: no actuator lag, sensor noise or delay).
- Margins are SISO, one loop broken at a time; MIMO disk margins need slycot.
- Tests use **synthetic** linear models (`tests/control_models.py`), not data for any aircraft.

## Sources
[PYCONTROL], [ASTROM-MURRAY2021], [SEILER2020], [BBK1989], [BRUINSMA-STEINBUCH1990],
[KLEINMAN1968], [HEWER1971], [HIGHAM2002], [LJUNG1999], [BOX-PIERCE1970], [WELCH1967], [VANLOAN1978],
[BERKOWITZ1984], [YUN1976], [COLLINS-AKRITAS1976], [HURWITZ1895], [MAHLER1964] — see SOURCES.md.
