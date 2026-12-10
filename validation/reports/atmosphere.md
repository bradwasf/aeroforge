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

| Check | Reference | Tolerance | Result |
|---|---|---|---|
| OU: Φ, P∞, Qd | e^{−dt/T}, σ², σ²(1−e^{−2dt/T}) | 1e-13 / 1e-13 / 1e-11 rel. | pass |
| Jordan block: Φ and Qd | closed-form integrals I0, I1, I2 (in test) | 1e-13 / 1e-11 abs. | pass |
| Stationary std of u, v, w, p equals σ (or σp) | exact discretisation preserves P∞ | 1e-10 rel. | pass |
| Low-altitude parameters at 1000 ft and 100 ft | MIL-F-8785C Figs. 10/11 formulas evaluated in ft | 1e-9 ft / 1e-12 | pass |
| Unstable A, invalid inputs, σ = 0 | — | — | pass |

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
| v | 3.975275 | 4.0 | −0.0062 | 0.0273 |
| w | 1.005165 | 1.0 | +0.0052 | 0.0193 |
| p | 5.710906e-3 | 5.736448e-3 | −0.0045 | 0.0195 |
| q | 3.145814e-3 | 3.132503e-3 | +0.0042 | 0.0131 |
| r | 1.177942e-2 | 1.186606e-2 | −0.0073 | 0.0130 |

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
| v | 0.0632 | 0.0057 |
| w | 0.0653 | 0.0062 |
| p | 0.0356 | 0.0078 |
| q | 0.0653 | 0.0062 |
| r | 0.0648 | 0.0058 |

**Reproducibility.** Two generators with the same (seed, stream) produce bitwise-identical
6-component sequences over 1000 steps. Changing the seed or the stream changes the sequence.
`new` is identical to stream 0. Result: pass.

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

## 6. Not verified / open items

* The p, q, r rate spectra are checked only for internal consistency with the MIL-F-8785C
  formulas. They were not compared against an independent turbulence implementation.
* Gravity eq. 4-3 was not compared against the exact ellipsoidal formula (eq. 4-16), which is not
  implemented.
* No independent oracle (for example an external atmosphere library) was run. Agreement is with
  the primary-source tables only.
* Status should stay **implemented** until an independent reviewer has checked this work.
