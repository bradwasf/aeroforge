# Validation report: `aeroforge-atmos`

Generated from actual test output (`cargo test -p aeroforge-atmos -- --nocapture`, rustc 1.100.1,
debug profile, macOS) on branch `feat/atmos`. Tolerances were fixed in the test sources before the
checks were run. Each one is justified in a comment next to the assertion. Measured values are
copied from the test printout.

Overall result: **all checks pass**. One discrepancy in the source (Table 8, Z = 81.5 km) is
documented in §1.4 and asserted explicitly. Its tolerance was not widened.

## 1. U.S. Standard Atmosphere 1976 against the printed tables

Reference: NASA-TM-X-74335 (NTRS 19770009539), scanned PDF. The scan has no usable text layer,
so values were transcribed by hand from page images rendered at 150–220 dpi into
`validation/reference/us1976_table.csv`. That file records the table, printed page and PDF page
for every value.

* **Table I**: 27 geometric altitudes, −5 km to 86 km, all seven layers, including three negative
  altitudes. Values come from the "Geometric Altitude" pages (pp. 51–68).
* **Table II**: 6 gravity values.
* **Table III**: 8 rows of sound speed, μ and ν.
* **Table 8**: 13 M/M0 rows.

**Tolerance policy (all table checks):** one unit in the last printed digit (1 ulp of the printed
value). Half of it covers the rounding of the printed number. The other half allows for the
unspecified arithmetic of the 1976 table-generating program. For T between 80 and 86 km the
reference is *printed T × M/M0* (Part 1 §1.2.4), and the 0.5×10⁻⁶ relative rounding of the M/M0
node is added to the tolerance.

### 1.1 Table I (`table_i_temperature_pressure_density`): 108 comparisons, all pass

| Quantity | n | Worst error | at Z | Notes |
|---|---|---|---|---|
| H (eq. 18) | 27 | 0.44 ulp (1 m′ printed) | 31 km | |
| T | 27 | 0.57 ulp (0.001 K; 0.01 K at 86 km) | 61 km | 80–86 km rows compared with T×M/M0 |
| P | 27 | 0.83 ulp (5 significant figures) | 16 km | 25 of 27 errors are positive (see below) |
| ρ | 27 | 0.99 ulp (5 s.f.; 4 s.f. at 86 km) | 85 km | |

Selected lines from the test output (ours vs. printed):

```
   P z=       0 p. 53  ours=1.0132500e5    ref=1.013250e5   err=+0.000e0 (0.00 ulp) tol=1.00e0
 rho z=       0 p. 53  ours=1.2249992e0    ref=1.225000e0   err=-8.441e-7 (0.01 ulp) tol=1.00e-4
   T z=   83000 p. 67  ours=1.9276446e2    ref=1.927649e2   err=-4.812e-4 (0.48 ulp) tol=1.10e-3
   T z=   85000 p. 67  ours=1.8883537e2    ref=1.888352e2   err=+1.736e-4 (0.17 ulp) tol=1.09e-3
 rho z=   85000 p. 67  ours=8.2195005e-6   ref=8.219600e-6  err=-9.950e-11 (0.99 ulp) tol=1.00e-10
   T z=   86000 p. 68  ours=1.8686720e2    ref=1.868700e2   err=-2.796e-3 (0.28 ulp) tol=1.00e-2
   P z=   86000 p. 68  ours=3.7338046e-1   ref=3.733800e-1  err=+4.618e-7 (0.05 ulp) tol=1.00e-5
Table I: 108 comparisons, worst error 0.99 ulp
```

* **M/M0 correction confirmed.** At 83 and 85 km the printed T (192.790 K and 188.893 K) equals
  our molecular-scale temperature TM. Applying the source-mandated factor M/M0 gives agreement
  within 0.48 ulp. Without the factor the errors would be 25 ulp and 58 ulp.
* **Observation (within tolerance).** Our pressures are higher than the printed ones in 25 of 27
  rows, with a mean signed error of +0.43 ulp (range −0.17 to +0.83). This suggests a tiny systematic difference in the 1976
  program, such as rounded intermediate constants. It was not investigated further because the
  largest deviation is 0.83 ulp.

### 1.2 Table III (`table_iii_sound_speed_and_viscosity`): 24 comparisons, all pass

Rows: −5, 0, 12, 31, 50, 61, 65, 75 km, all below 80 km, where the M/M0 issue does not arise.
The worst errors are Cs 0.41 ulp (0.01 m/s printed), μ 0.40 ulp and ν 0.65 ulp (5 s.f.).

These results use S = 110.4 K (§1.3.11), while Table 2B prints "110 K". With 110 K, μ would be
0.10 % higher, about 18 ulp at sea level, so the tables confirm S = 110.4 K.

### 1.3 Table II gravity (`table_ii_gravity`): 6 comparisons, all pass

Rows: 0, 12, 50, 61, 75, 85 km. g = g0(r0/(r0+Z))² gives a worst error of 0.50 ulp. At Z = 0 the
printed 9.8066 corresponds to the exact 9.80665.

### 1.4 Table 8 (`table_8_geopotential_column_and_ratio`): 25 comparisons pass, plus 1 documented discrepancy

* The M/M0 column agrees with the crate's own copy at all 13 rows (error 0). This guards against
  a transcription mismatch between the CSV and the code.
* The H column (0.1 m′ printed) is an independent check of eq. 18. The worst error is 0.97 ulp
  over 12 rows.
* **Discrepancy in the source:** at Z = 81 500 m Table 8 prints H = 80468.2 m′. Eq. 18 gives
  6356766·81500/6438266 = 80468.3169 m′, which rounds to 80468.3.
  - The print was re-read at 400 dpi and is unambiguous.
  - Table I (p. 67) lists H = 80468 for the same Z, which is consistent with both values.
  - Several other Table 8 H entries look truncated rather than rounded (for example
    79980.858 → 79980.8), but 80468.2 lies below even the truncated value.
  - The test asserts this row separately (deviation +0.1169 m′ = 1.17 ulp) instead of widening
    the tolerance. Test output:
    `KNOWN SOURCE DISCREPANCY: ours=80468.3169 printed=80468.2 dev=+0.1169`.

### 1.5 Analytic checks (unit tests in `isa.rs`)

| Check | Reference | Tolerance | Result |
|---|---|---|---|
| Layer base TM | 288.15, 216.65, 216.65, 228.65, 270.65, 270.65, 214.65, 186.946 K (Table 4 + eq. 23, by hand) | 1e-10 K | pass |
| T(86 km) | 186.8673 K (p. 10) | 2.4e-4 K (node rounding + H7 rounding; derivation in test) | pass |
| Pressure continuity at 6 internal boundaries | evaluation from the layer below | 1e-12 rel. (1e-9 for H − 1 µm′) | pass |
| Sea level | T0, P0 exact; ρ0 = P0M0/(R*T0) | exact; 1e-14 rel. | pass |
| Hydrostatic dP/dZ = −ρ g(Z) at 9 altitudes (−4 km … 83 km) | eqs. 4, 17 | 1e-7 rel. (central difference, truncation < 1e-8) | pass |
| ISA+ΔT: P unchanged, ρ ∝ 1/T, Cs ∝ √T | perfect gas | exact; 1e-14 rel. | pass |
| Geopotential round trip Z→H→Z (proptest, −5 km … 1000 km) | eqs. 18/19 | 1e-9·max(|Z|, 1) | pass |
| Domain errors: ±0.1 m outside, NaN, ΔT → T ≤ 0 | — | — | pass |
| ISA+ΔT upper limit T ≤ 500 K (D5 fix): accepted at 500 K − 1 nK with finite μ, ν; `OutOfDomain` at 500 K + 1 nK, ΔT = 1e3, 1e300, f64::MAX; at Z = 0 and Z = −5 km (`delta_t_upper_temperature_limit`) | domain in `isa::TEMPERATURE_MAX` docs | exact | pass |

## 2. Gravity (unit tests in `gravity.rs`)

| Check | Reference | Tolerance | Result |
|---|---|---|---|
| γ(0) = γe; γ(±90°) = γp = 9.8321849378 | TR8350.2 Table 3.4, eq. 4-1 | exact; 1e-10 m/s² | pass |
| m = ω²a²b/GM = 0.00344978650684 | Table 3.4 | 1e-14 | pass |
| e² = 6.69437999014e-3 | Table 3.3 | 1e-14 | pass |
| k = bγp/(aγe) − 1 = 0.00193185265241 | Table 3.4 | 1e-11 | pass |
| Eq. 4-3 at h = 0 equals eq. 4-1 | — | exact | pass |
| Eq. 4-3 versus sphere (a/(a+h))², h ∈ {−5, 1, 10, 50, 86} km | bound (2|h|/a)(f+m+2f) + 4|h/a|³ (derived in test) | bound | pass |
| Inverse square: g(0) = g0, g(r0) = g0/4 | eq. 17 | exact; 1e-15 | pass |

## 3. Wind (unit tests in `wind.rs`)

All pass:

* the meteorological "from" convention (wind from 270° gives +E);
* the power law at h_ref and 2h_ref, against the analytic value 2^α;
* the MIL-F-8785C log profile at 20 ft (= u20) and at 300 ft, evaluated independently in feet for
  z0 = 0.15 ft and 2.0 ft (tolerance 1e-12 m/s);
* zero wind at or below ground and at or below z0;
* trait objects are `Send + Sync`.

## 4. Dryden turbulence

### 4.1 Discretisation (unit tests in `linear.rs`, `turbulence.rs`)

The discretisation was replaced to fix verification defect D1 (see §4.3). The references below
are independent closed forms, written without cancellation.

| Check | Reference | Tolerance | Result |
|---|---|---|---|
| OU, unit variance, dt/T ∈ {1e-14, 1e-12, 1e-8, 1e-5, 1e-3, 0.0167, 0.4, 1, 7, 100, 1e4, 1e6}: Φ − 1, Qd, P∞, G² | `expm1(−r)`, `−expm1(−2r)`, 1 | 2e-14 rel. | pass |
| Jordan block a = 0.4, h ∈ {1e-9, 1e-6, 1e-3, 0.3, 2, 25, 400}: Qd entry by entry; Φ − I | moment integrals ∫τᵐe^{−2aτ}dτ by series (2ah ≤ 1) or closed form, implemented in the test; `expm1` | Qd 1e-13 rel. per entry; D 2e-14 rel. (ah ≤ 1), 1e-14 abs. otherwise | pass |
| Noise factor G Gᵀ = Qd, entry by entry | Qd | 1e-14·√(Qdᵢᵢ Qdⱼⱼ) | pass |
| P∞ (doubling) vs Kronecker-LU Lyapunov solution, 3-state system, dt ∈ {1e-9, 1e-4, 0.05, 3} | independent solver | 1e-12 rel. to ‖P∞‖ | pass |
| Discrete stationarity D P + P Dᵀ + D P Dᵀ + Qd = 0 | identity | 1e-11 rel. to ‖Qd‖ | pass |
| Stationary std of u, v, w, p equals σ (or σp) | exact discretisation preserves P∞ | 1e-10 rel. | pass |
| Low-altitude parameters at 1000 ft and 100 ft | MIL-F-8785C Figs. 10/11 formulas evaluated in ft | 1e-9 ft / 1e-12 | pass |
| Unstable A (0, +0.5), NaN, ‖A dt‖ = 1e300; invalid inputs; σ = 0 | — | → Err; zero output | pass |

### 4.2 Statistics (`tests/turbulence_stats.rs`)

Setup: σ = (1.5, 2.0, 1.0) m/s, L = (80, 40, 20) m, b = 10 m, V = 40 m/s, dt = 0.01 s,
N = 2²² = 4 194 304 samples, seed 20261210. The reference spectra are the MIL-F-8785C formulas,
retyped in the test independently of the library, mapped to time with Taylor's hypothesis, and
folded for sampling as G_d(f) = Σ_k G(|f + k fs|).

**Variances.** Reference values:

* u, v, w: σ².
* p: quadrature of Φp, which agrees with the closed form to better than 1e-6
  (`0.075739341` for both).
* q, r: Simpson quadrature of Φq and Φr. The model stationary std agrees with the quadrature to
  1e-6 (`5.596877103e-2` and `1.089314243e-1` for both).

The tolerance is 5 standard errors. For u, v, w and p the standard error is the exact sampling
SE of ŝ² for a Gaussian process, `sqrt((2/N) Σ R(k dt)²)`, using the analytic R(τ). For q and r it
comes from batch means over 64 batches.

| Channel | Sample variance | Reference | Relative error | Tolerance (5σ) |
|---|---|---|---|---|
| u | 2.272772 | 2.25 | +0.0101 | 0.0488 |
| v | 4.010159 | 4.0 | +0.0025 | 0.0273 |
| w | 1.003376 | 1.0 | +0.0034 | 0.0193 |
| p | 5.710906e-3 | 5.736448e-3 | −0.0045 | 0.0195 |
| q | 3.128149e-3 | 3.132503e-3 | −0.0014 | 0.0121 |
| r | 1.186005e-2 | 1.186606e-2 | −0.0005 | 0.0128 |

(Re-run after the D1 fix. The v, w, q and r samples changed because those channels now use
scaled states, which changes the noise factor and therefore the sequence for a given seed. The
u and p channels have the same sequence as before, to the printed digits.)

**Welch PSD.** Hann window, 4096-sample segments, 50 % overlap, K = 2047 segments,
Δf = 0.02441 Hz.

* **Per-bin check** at 15 bins from j = 16 to 2000. The tolerance is 5/√(K/2) + 1 % window-bias
  allowance = 0.1663.
* **65-bin band means** centred at j = 64, 128, 256, 512, 1024, 1536 and 2000. The tolerance is
  5/√(K/2·65/2) + 0.5 % = 0.0324.
* Only K/2 segments and every other bin are counted as independent, which is conservative.

| Channel | Worst per-bin \|ratio − 1\| | Worst band \|mean ratio − 1\| |
|---|---|---|
| u | 0.0335 | 0.0082 |
| v | 0.0508 | 0.0044 |
| w | 0.0456 | 0.0071 |
| p | 0.0356 | 0.0078 |
| q | 0.0460 | 0.0071 |
| r | 0.0510 | 0.0043 |

**Reproducibility.** Two generators with the same (seed, stream) produce bitwise-identical
6-component sequences over 1000 steps. Changing the seed or the stream changes the sequence.
`new` is identical to stream 0. Result: pass.

### 4.3 Fixes after independent verification (D1, D2)

The verifier's report is `validation/reports/atmosphere-verification.md`. Its defect tests
`valid_small_dt_or_low_speed_configurations_construct` (D1) and
`accepted_inputs_give_finite_correct_output` (D2) are no longer ignored, and both pass. The method
is documented in `docs/modules/atmosphere.md` §4 and derived in `linear.rs`.

**Verifier's tests** (`tests/verify_dryden.rs`), re-run after the fix:
* Stationary std vs √∫Φ dΩ by quadrature of the specification's spectra: **36 of 36**
  combinations construct and agree within 1e-7 (before the fix 35, with one rejected by D1).
* Sampled autocovariance at lags: 30 checks pass, worst deviation **1.66 SE** (tolerance 5 SE).
* Signs: C_q = **+282.9 SE**, C_r = **−309.7 SE** (≥ 10 SE required).
* Independence: all |E[·]| ≤ **2.36 SE** (≤ 5 SE).
* Extreme inputs: no panics or hangs. Every accepted case gives finite samples with σ correct.
  Every case outside the domain returns `OutOfDomain`, with a message naming the quantity and
  the limits.

**New regression tests** (`tests/dryden_discretisation.rs`):

| Check | Reference | Tolerance | Result |
|---|---|---|---|
| dt ∈ {1e-5 … 1} s × L/V ∈ {1e-2 … 1e3} s (36 combinations) × b ∈ {1, 10} m, L = 1750 ft: constructs; all six stationary σ independent of V and dt | the same parameters at V = 50 m/s, dt = 0.01 s; σ, σp closed forms | 1e-12 rel. | pass |
| One-step increment variance, u and w, in the former D1 regime | `−2σ²expm1(−r)`; `2σ²[−expm1(−r) + (r/2)e^{−r}]` | 5 SE (batch means, 2¹⁷ steps) | pass; see below |
| 162 corners of the validity domain (σ ∈ {1e-300, 1, 1000}; L, b ∈ {1 mm, 1 m or 10 m, 10 000 km}; admissible V·dt at both ends and the geometric middle; dt ∈ {1e-3, 1} s): Ok, finite samples, σ and σp equal to the input | input, closed form | 1e-12 rel. | pass |
| Rate realisation switch (ζ vs e = y − ζ) at T_rate = T: σq and σr from both branches | continuity | 1e-11 rel. | pass |
| Boundaries inclusive; violations → `OutOfDomain`; NaN, negative → `InvalidInput` | domain table | exact | pass |

Increment-variance results, copied from the test output:

| Configuration | r = V·dt/L | u: sample vs reference | w: sample vs reference |
|---|---|---|---|
| b = 10 m, V = 12 m/s, dt = 1 ms (verifier's D1 case) | 2.250e-5 | 4.542801e-5 vs 4.499387e-5 (+2.58 SE) | 1.322677e-4 vs 1.322815e-4 (−0.03 SE) |
| b = 1 m, V = 30 m/s, dt = 1 ms (verifier's D1 case) | 5.624e-5 | 1.119996e-4 vs 1.124828e-4 (−1.24 SE) | 3.303260e-4 vs 3.306963e-4 (−0.29 SE) |
| L/V = 1e3 s, dt = 1e-5 s | 1.000e-8 | 2.001978e-8 vs 2.000000e-8 (+0.33 SE) | 5.866254e-8 vs 5.880000e-8 (−0.60 SE) |
| L/V = 1e-2 s, dt = 1 s | 1.000e2 | 1.995651 vs 2.000000 (−0.46 SE) | 3.919376 vs 3.920000 (−0.03 SE) |

**Accuracy evidence for the stiff rate channel.** A 60-digit re-computation of the same
algorithm (mpmath, run by the implementer; the script is not committed) gave these errors at a
stiffness ratio of T_rate/T = 1e10:
* with the third state e = y − ζ: P∞ relative error 7.8e-6;
* with ζ itself: 8e-16.

This is why the realisation switches at T_rate = T. At a typical configuration (b = 10 m,
L = 533 m, V = 12 m/s, dt = 1 ms) both forms agree with the 60-digit result to ≤ 6e-15.

## 5. Environmental uncertainty (unit tests in `uncertainty.rs`)

* **Reproducibility.** The same (seed, run) gives the same sample. Changing the seed or the run
  changes it. Pass.
* **Moments.** n = 20 000 samples with μ_T = 2 K, σ_T = 5 K, s = 0.03. All tolerances are 5
  standard errors:
  - mean ΔT within 0.177 K;
  - var ΔT within 5 %;
  - E[f_ρ] within 1.1e-3 of 1.

  All pass.
* **Application.** The perturbed state keeps P, scales ρ by f_ρ exactly, and has ν·ρ = μ. Pass.
* **Density-factor domain (D4 fix, `density_factor_domain`).** f_ρ ∈ {0, −0, −1, NaN, ∞} →
  `InvalidInput`. f_ρ = 2.2e-318 (subnormal, ν would be ∞) and f64::MAX (ρ = ∞) → `OutOfDomain`.
  f_ρ = 1e-200 → Ok and finite. The verifier's `non_positive_density_factor_is_rejected` is no
  longer ignored and passes. Pass.

## 6. Not verified / open items

* The p, q, r rate spectra are checked only for internal consistency with the MIL-F-8785C
  formulas. They were not compared against an independent turbulence implementation.
* Gravity eq. 4-3 was not compared against the exact ellipsoidal formula (eq. 4-16), which is not
  implemented.
* An independent verification has since been performed
  (`validation/reports/atmosphere-verification.md`, which includes an `ambiance` oracle run). Its
  defects D1, D2, D4 and D5 are fixed on this branch (§1, §4.3, §5); D3 was fixed by the
  verifier. Module status is the orchestrator's decision.
* The ISA+ΔT lower temperature limit is now 100 K (`isa::TEMPERATURE_MIN`), following the
  re-check's recommendation R1. The earlier verifier test that required ΔT = −186 K at 86 km
  to be accepted was superseded by the re-check's
  `verify_recheck_domain::delta_t_below_sourced_minimum_is_rejected`, which now passes. See
  `docs/modules/atmosphere.md` §1.
