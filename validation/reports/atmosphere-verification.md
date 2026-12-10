# Independent verification — `aeroforge-atmos` (PR #19)

Reviewer: independent verification agent (not the implementer). Reviewed head: `4077f0b`
(branch `feat/atmos`), verification branch `verify/atmos`. Date: 2026-12-10.

The crate's own docs, comments, `validation/reference/us1976_table.csv` and
`validation/reports/atmosphere.md` were **not** used as references. Every reference value below
comes from (a) a primary source the reviewer opened and read, (b) a derivation shown in the test,
or (c) an independent implementation executed by the test or script.

## Verdict and recommended status

| Module | Recommended status | Blocking issues |
|---|---|---|
| `isa` (US 1976, ISA+ΔT) | **benchmark validated** | none (D5 low) |
| `gravity` | **numerically verified** | none (D3 doc, fixed in `a23b438`) |
| `wind` | **numerically verified** | none |
| `uncertainty` | **numerically verified** | none (D4 low) |
| `turbulence` (Dryden) | **implemented**. It becomes **numerically verified** once D1 is fixed and `valid_small_dt_or_low_speed_configurations_construct` passes. | **D1 (high)** |

The physics and mathematics are correct everywhere I checked:
* the layer equations, the M/M0 correction, ISA+ΔT, Somigliana, eq. 4-3, the Dryden forms;
* the frozen-turbulence mapping, the exact discretisation, and the p/q/r forms and signs.

The one high-severity problem is numerical robustness: the Dryden constructor rejects common
valid configurations (D1).

## Sources (read by the reviewer)

* **[US76]** NASA-TM-X-74335, NTRS 19770009539, scanned PDF
  (`https://ntrs.nasa.gov/api/citations/19770009539/downloads/19770009539.pdf`). Read from page
  images: Table 2, the Table 4 layers (pp. 3–4), eqs. 17–19 (p. 8), §1.2.4 and Table 8 (p. 9),
  eqs. 33a/33b (p. 12), §1.3.10/1.3.11 (pp. 18–19, γ = 1.40, S = 110.4 K), Table I and Table III
  rows listed below.
* **[TR8350.2]** NIMA TR8350.2, 3rd ed. with Amendment 1 (copy from gis-lab.info, which has a
  text layer). Read: Tables 3.1, 3.3 and 3.4; eqs. 4-1, 4-2, 4-3, and the exact formulas
  4-4 … 4-15 (eq. 4-9 as amended).
* **[MIL-F-8785C]** everyspec.com scan. Read from page images:
  * §3.7.1.1/3.7.1.2 spectra (p. 47);
  * §3.7.2/3.7.2.1, L = 1750 ft (p. 48);
  * §3.7.3.2 log wind (p. 51) and §3.7.3.4 (p. 53);
  * Figures 10/11 (pp. 55–56);
  * §3.7.5 rate definitions `−α̇g = qg = ∂wg/∂x, pg = −∂wg/∂y, rg = −∂vg/∂x` and the Φp, Φq, Φr
    spectra (p. 58);
  * the independence and correlation statement (p. 60).
* **Oracle** `ambiance` 1.3.1 (PyPI, Apache-2.0), which implements ICAO 1993. Used via
  `uv run --no-project --with ambiance==1.3.1`. It is not added to the project's dependencies.

## Tests and scripts added

| File | Content |
|---|---|
| `crates/aeroforge-atmos/tests/verify_us1976.rs` | sweep vs two independent references, boundaries, M/M0 region, table values, adversarial inputs |
| `crates/aeroforge-atmos/tests/verify_isa_delta_t.rs` | perfect-gas consistency, convention, hydrostatic mismatch, D5 |
| `crates/aeroforge-atmos/tests/verify_gravity.rs` | Somigliana (classical form), eq. 4-3, exact eqs. 4-4…4-15 |
| `crates/aeroforge-atmos/tests/verify_dryden.rs` | spec-PSD integrals, ACF at lags, signs and independence, edge inputs, D1, D2 |
| `crates/aeroforge-atmos/tests/verify_env_inputs.rs` | wind conventions, density-factor moments, D4 |
| `crates/aeroforge-atmos/examples/atmos_dump.rs` + `validation/scripts/verify_atmos_ambiance.py` | oracle cross-check |

Run them with `cargo test -p aeroforge-atmos`. The defect tests are `#[ignore = "defect Dn …"]`;
run them with `-- --ignored`. All non-ignored tests pass, and `clippy -D warnings` is clean. Debug
build: 57 s for the whole crate (most of it is the implementer's PSD test).

## 1. U.S. Standard Atmosphere 1976

### 1.1 Sweep against two independent references (`sweep_matches_independent_closed_form_and_quadrature`)

The sweep uses 336 altitudes:
* 200 seeded uniform altitudes in [−5, 86] km;
* every layer boundary Z(Hb) at −1 mm, 0 and +1 mm;
* −5 … 0 km every 100 m;
* 80 … 86 km every 100 m.

The references are:
* **Closed form**: eqs. 18, 23, 33a/33b, 22, 42, 50, 51 and 52, re-typed from the PDF.
* **Quadrature**: `ln P = ln P0 − (g0′M0/R*)∫₀^H dH/TM`, using 16-point Gauss–Legendre per layer
  segment. This integrates the hydrostatic equation and does **not** use eq. 33a/33b.

| Quantity | Tolerance (derivation in test) | Measured max |
|---|---|---|
| P vs closed form | 1e-12 rel. | 0 (bit-identical) |
| P vs quadrature | 1e-11 rel. | 5.86e-15 |
| T, TM | 1e-10 K | 2.84e-14 K |
| ρ / Cs / μ | 1e-12 / 1e-13 / 1e-13 rel. | 3.3e-16 / 2.1e-16 / 4.1e-16 |

### 1.2 Layer boundaries (`layer_boundaries_continuity_and_one_sided_derivatives`)

At each Z(Hb), b = 1…6, and also at Z(H7) = 85 999.94 m:

| Check | Expected | Tolerance | Result |
|---|---|---|---|
| T, P, ρ continuity at ±1 mm | continuous | ≤ \|X′\|max·2 mm | pass |
| one-sided dT/dZ | LM,b·dH/dZ on each side | 1e-8 K/m | pass |
| dP/dZ on each side | −ρg (continuous) | 1e-8 rel. | pass |
| jump in dlnρ/dZ | −ΔLM·(dH/dZ)/T (TM kink; P smooth) | 1e-7 /m | pass |

### 1.3 80–86 km molecular-weight region (`molecular_weight_region_80_to_86_km`)

* The reviewer read the 13 Table 8 nodes (geometric columns). All 13 equal the crate's values.
* The ratio is monotone and continuous at 1 m spacing.
* `T = TM·M/M0` holds, and ρ and Cs do not depend on M/M0.
* Linear interpolation between nodes is the crate's documented choice; the standard gives only
  the nodes.

### 1.4 Table values read by the reviewer (`reviewer_read_table_values`)

How the rows were chosen:
* Python `random.Random(20261210).sample(alts, 26)` over the 693 Table I geometric altitudes
  ≤ 86 km (−5000…10950 every 50 m, 11000…31900 every 100 m, 32000…49800 every 200 m,
  50000…86000 every 500 m);
* plus `random.Random(20261211).sample(80…86 km, 4)` for the M/M0 region, plus the 86 km row;
* plus 5 Table III rows (Cs, μ, ν).

They were read by eye from 220-dpi crops. Exponents come from each 10-row block's first row.

| Z (m) | T (K) | TM | P (mb) | ρ (kg/m³) | pdf idx |
|---|---|---|---|---|---|
| −2050 | 301.479 | 301.479 | 1.2850e3 | 1.4850 | 65 |
| −1800 | 299.853 | 299.853 | 1.2490e3 | 1.4512 | 65 |
| 550 | 284.575 | 284.575 | 9.4890e2 | 1.1616 | 67 |
| 1650 | 277.428 | 277.428 | 8.3015e2 | 1.0424 | 67 |
| 2500 | 271.906 | 271.906 | 7.4691e2 | 9.5695e-1 | 67 |
| 3450 | 265.737 | 265.737 | 6.6204e2 | 8.6791e-1 | 69 |
| 7550 | 239.133 | 239.133 | 3.8027e2 | 5.5399e-1 | 71 |
| 7700 | 238.161 | 238.161 | 3.7221e2 | 5.4446e-1 | 71 |
| 9550 | 226.168 | 226.168 | 2.8370e2 | 4.3699e-1 | 71 |
| 10400 | 220.660 | 220.660 | 2.4922e2 | 3.9346e-1 | 71 |
| 10800 | 218.069 | 218.069 | 2.3422e2 | 3.7417e-1 | 71 |
| 16000 | 216.650 | 216.650 | 1.0352e2 | 1.6647e-1 | 73 |
| 21600 | 218.177 | 218.177 | 4.3070e1 | 6.8771e-2 | 75 |
| 25000 | 221.552 | 221.552 | 2.5492e1 | 4.0084e-2 | 75 |
| 26800 | 223.337 | 223.337 | 1.9378e1 | 3.0227e-2 | 75 |
| 27100 | 223.635 | 223.635 | 1.8517e1 | 2.8845e-2 | 77 |
| 28500 | 225.023 | 225.023 | 1.4989e1 | 2.3206e-2 | 77 |
| 30500 | 227.004 | 227.004 | 1.1109e1 | 1.7049e-2 | 77 |
| 37200 | 242.604 | 242.604 | 4.2134 | 6.0503e-3 | 77 |
| 37800 | 244.264 | 244.264 | 3.8769 | 5.5293e-3 | 77 |
| 39400 | 248.690 | 248.690 | 3.1141 | 4.3623e-3 | 79 |
| 39800 | 249.797 | 249.797 | 2.9499 | 4.1141e-3 | 79 |
| 43800 | 260.851 | 260.851 | 1.7392 | 2.3228e-3 | 79 |
| 64000 | 236.036 | 236.036 | 1.2605e-1 | 1.8605e-4 | 81 |
| 75000 | 208.399 | 208.399 | 2.3881e-2 | 3.9921e-5 | 81 |
| 79000 | 200.590 | 200.590 | 1.2437e-2 | 2.1600e-5 | 81 |
| 80500 | 197.663 | 197.663 | 9.6761e-3 | 1.7054e-5 | 81 |
| 81000 | 196.688 | 196.688 | 8.8923e-3 | 1.5750e-5 | 81 |
| 82000 | 194.739 | 194.739 | 7.5009e-3 | 1.3418e-5 | 81 |
| 83500 | 191.815 | 191.815 | 5.7930e-3 | 1.0521e-5 | 81 |
| 86000 | 186.87 | 186.95 | 3.7338e-3 | 6.958e-6 | 82 |

Table III rows (Z: Cs m/s, μ Pa·s, ν m²/s):
* −1800: 347.14, 1.8453e-5, 1.2716e-5 (idx 113)
* 3450: 326.79, 1.6792e-5, 1.9347e-5 (idx 117)
* 27100: 299.79, 1.4597e-5, 5.0606e-4 (idx 125)
* 64000: 307.99, 1.5262e-5, 8.2029e-2 (idx 129)
* 83500: 277.64, 1.2816e-5, 1.2182 (idx 129)

**Tolerance**: 1 printed ulp, fixed before running. That is 0.5 ulp for the table's rounding plus
0.5 ulp for the unknown arithmetic of the 1976 program.

**Handling of 80–86 km**, per §1.2.4 (p. 9):
* Printed T = TM in these rows, so the reference for the crate's T is *printed T × M/M0*, with an
  extra 0.5e-6·T for the rounding of Table 8.
* At 83.5 km the reviewer first confirmed that the printed μ is Sutherland(printed, uncorrected
  T) to within 1 ulp. The printed μ and ν were then scaled by the Sutherland ratio for the
  corrected T.

**Result**: all 36 rows × 3–4 quantities pass. The worst deviation is **0.975 printed ulp**
(P at −2050 m).

**Observation O3 (about the source, not the crate)**: in 28 of the 31 rows, printed P(mb) equals
the crate's value *truncated* to the printed digits. The other three deviate by between −0.02 and
−0.22 ulp. The P column therefore looks truncated rather than rounded. This is why a 0.5-ulp
tolerance would be wrong and the 1-ulp tolerance is needed.

**Cross-check with the committed CSV** (`reviewer_readings_agree_with_committed_csv_where_overlapping`):
* The CSV was not used as a reference.
* Only 3 rows (16, 75 and 86 km) appear in both transcriptions, and they agree exactly.

### 1.5 Independent implementation: `ambiance` 1.3.1 (ICAO 1993), Z ∈ [−5, 80] km

Command: `uv run --no-project --with ambiance==1.3.1 python validation/scripts/verify_atmos_ambiance.py`.
It compares 321 altitudes (300 seeded, layer boundaries at ±1 mm, and the domain ends).

| Quantity | Max deviation |
|---|---|
| T | 5.7e-14 K |
| μ | 4.4e-16 rel. |
| P | 9.06e-6 rel. |
| ρ, ν | 8.36e-6 rel. |
| Cs | 3.52e-7 rel. |

Exit status 0.

**Explanation.** The P, ρ and Cs deviations come from the oracle's own constants (read in its
source):
* **R = 287.05287** (rounded), against 287.05307 for US76's R*/M0. The ratio dR = 7.04e-7 gives
  Cs exactly dR/2. In the troposphere, where the oracle's base pressure is P0 and exact, the
  deviation in P equals dR·ln(P0/P) to four digits.
* **Hard-coded 6-digit base pressures** (ICAO 1993 tabulation).

**Honesty note.** The tolerance history:
1. The first a-priori tolerance was based only on the M0 difference and was exceeded by 1.9× in P.
2. A second version added per-layer rounding of the hard-coded base pressures and was still
   exceeded by 1.4×.
3. The final bound uses *chained* rounding of the tabulated bases. This is a post-hoc explanation
   of the oracle's tabulation, not an a-priori bound.

The oracle therefore confirms agreement within an explained ≈1e-5 envelope. The primary evidence
for P is §1.1 (≤ 1e-11) and §1.4.

### 1.6 Adversarial altitude inputs (`adversarial_altitude_inputs`)

* NaN and ±inf give `InvalidInput` for `us1976`, `molecular_weight_ratio` and the H/Z conversions.
* Values just outside the domain, ±1e300 and ±f64::MAX give `OutOfDomain`.
* −0.0, ±subnormal, −5000 and 86000 return finite positive states.
* No panics.

## 2. ISA+ΔT (`verify_isa_delta_t.rs`)

| Check | Result |
|---|---|
| P = ρR*T/M, Cs² = γR*T/M, μ = Sutherland(T), ν = μ/ρ, TM·M = T·M0. 10 altitudes × 7 ΔT, tolerance 1e-14 rel. | pass |
| P is exactly the standard-day value (pressure-altitude convention, as documented) | pass |
| Hydrostatic mismatch: (dP/dZ)/(−ρg) = T/T_std, tolerance 1e-7 | pass. The state is **not** hydrostatic in geometric altitude, as the docs state. |
| Reviewer's RK4 hydrostatic ΔT column, ΔT = +15 K, Z = 10 km, vs the crate. Estimated beforehand at ≈ 7.4 %, window [5 %, 10 %]. | measured **+7.79 %** |
| NaN/inf ΔT → `InvalidInput`; ΔT ≤ −T_std → `OutOfDomain` | pass |

The documentation states the convention precisely. See O1 for an API-naming remark and D5 for the
missing upper bound on ΔT.

## 3. Gravity (`verify_gravity.rs`)

The constants were re-typed from TR8350.2. m = ω²a²b/GM and e² = f(2−f) reproduce Table 3.4/3.3
to 1e-14.

| Check | Tolerance | Result |
|---|---|---|
| Somigliana: crate vs classical form `(aγe cos²φ + bγp sin²φ)/√(a²cos²φ + b²sin²φ)` at 0, ±45°, ±90°, 0.3, 1.2 rad | 1e-10 m/s² | pass; γ(45°) = 9.8061977694 m/s² (classical form …693) |
| Equator = γe, pole = γp | 1e-15 / 1e-10 | pass |
| Reviewer's exact eqs. 4-4…4-15 at h = 0 vs Somigliana (validates the oracle) | 1e-9 m/s² | pass |
| eq. 4-3: crate vs reviewer's evaluation | 1e-12 m/s² | pass |
| eq. 4-3 vs exact, φ ∈ {0…89.9°}, h ∈ {−5…86 km} | derived bound, see below | pass. Max **9.92e-5 m/s² (1.04e-5 rel.)** at 86 km; 6.9e-7 m/s² at h = −5 km, equator. |
| US76 eq. 17 inverse square | 2 ulp | pass |
| NaN/inf, \|φ\| > π/2, h outside [−5, 86] km, g ≤ 0, r ≤ 0 | → Err | pass |

**Honesty note.** My first a-priori bound for eq. 4-3 against exact was 6(h/a)³γ. It failed at
h = −5 km on the equator, where the error is 6.9e-7 m/s² and grows linearly in h. That error comes
from the O(f²) terms the source formula drops from its linear coefficient. The bound was
re-derived as `[8f²·2|h|/a + 4f(h/a)² + 6(|h|/a)³]γ + 2e-9`; the derivation is in the test. The
crate is not at fault: it reproduces eq. 4-3 to 1e-12.

## 4. Dryden turbulence (`verify_dryden.rs`)

**Forms.** I re-read the u, v, w spectra (Dryden form), Φp, Φq, Φr and the rate definitions in
MIL-F-8785C. The crate's doc table matches the specification. I derived independently:
* the transfer functions `K(1+√3Ts)/(1+Ts)²` with K² = σ²T, and the Jordan realisation output
  coefficients `(K/T²)(1−√3)` and `K√3/T`;
* the rate filter `(1/V)s/(1+T_r s)`;
* the p variance `σp² = 0.8(σw²/Lw)(πLw/4b)^{1/3}·π²/(8b)`.

All agree with `turbulence.rs:249-305` (filters) and `turbulence.rs:140-148` (σp).

| Check | Reference / tolerance | Result |
|---|---|---|
| Closed-form autocovariances `R_u = σ²e^{−ξ/L}` and `R_{v,w} = σ²(1−ξ/2L)e^{−ξ/L}` reproduce the **spec** Φ via (2/π)∫R cos Ωξ dξ, at ΩL ∈ {0 … 10} | 1e-8 rel. | pass |
| `stationary_std()` of u, v, w, p, q, r vs √∫Φ dΩ by quadrature of the spec formulas. 4 parameter sets (isotropic 1750 ft; low-altitude 100 ft; anisotropic; extreme ratios) × V ∈ {5, 50, 250} m/s × dt ∈ {0.004, 0.02, 0.2} s. This checks V and dt invariance. | 1e-7 rel. | pass for 35 of 36 combinations. The 36th (b = 2 m, V = 5, dt = 0.02) is **rejected by the constructor (D1)**. Example: σp, σq, σr = 2.535e-2, 1.463e-2, 1.696e-2 rad/s for isotropic 1750 ft with b = 10 m. |
| Sampled autocovariance vs analytic R at spatial lags 0, 50, 100, 200, 400 m. L = 100 m, coarse dt = T/2. (V=50, dt=1 s) and (V=200, dt=0.25 s): same spatial spacing. 8 streams × 250 000 samples. | 5 Bartlett SE | 30 checks pass, max \|dev\| = 1.16 SE. Lag-1 u: 0.6076 vs e^{−1/2} = 0.6065. Forward Euler would give 0.5, about 100 SE away. So the discretisation is exact and the frozen-turbulence mapping is V-invariant. |
| Sign: q_g = +∂w_g/∂x, i.e. `E[q_k(w_{k+1}−w_{k−1})] > 0` | ≥ 10 SE | **+325 SE** |
| Sign: r_g = −∂v_g/∂x, i.e. `E[r_k(v_{k+1}−v_{k−1})] < 0` | ≥ 10 SE | **−295 SE** |
| Independence of p·w, p·v, q·v, r·w, u·q, u·w (spec p. 60) | ≤ 5 SE | all ≤ 1.9 SE |
| Low-altitude σ and L formulas (Figs. 10/11, §3.7.3.4), reviewer's evaluation in ft at 7 heights; 1750 ft = 533.4 m | 1e-12 rel. | pass |
| Reproducibility per (seed, stream), including seeds 0 and u64::MAX and stream u64::MAX | bitwise | pass |
| Invalid V, dt, σ, L, b (0, negative, NaN, inf); low-altitude h outside 10–1000 ft | → Err | pass |
| 24 extreme combinations (V, dt, σ, L, b from 1e-300 to 1e300 and f64::MAX), each in a thread with a 60 s timeout | no panic, no hang | pass (no panics, no hangs); see D1 and D2 for the outcomes |

**Behaviour as V → 0.** V must be > 0, and V = 0 gives `InvalidInput` as required. Small positive
V (≤ ~1 m/s at L = 1750 ft) gives `Err(Numerical)` from D1 rather than a usable generator. At
V = 1e-300 the constructor returns Ok, but the samples are NaN (D2). Frozen turbulence is
physically meaningless as V → 0, so an explicit documented lower bound on V/L would be the right
behaviour.

## Defects

### D1 — HIGH — Dryden constructor rejects common valid configurations

**Where**: `crates/aeroforge-atmos/src/linear.rs:73`, `crates/aeroforge-atmos/src/linear.rs:49-52`,
reached from `turbulence.rs:330-345`.

**Root cause.**
* `Qd = P∞ − ΦP∞Φᵀ` suffers catastrophic cancellation when dt ≪ T = L/V.
* The unscaled Jordan states make it worse: Var x1 = T³/4 against Var x2 = T/2.
* The rounding error, about eps·‖P∞‖, then trips `psd_sqrt`'s negative-eigenvalue test. That test
  is relative to max|λ(Qd)| (≈ dt) instead of ‖P∞‖.

**Configurations that return `Err(Numerical)`** (test `valid_small_dt_or_low_speed_configurations_construct`):

| L | b | V | dt |
|---|---|---|---|
| 1750 ft | 10 m | 12 m/s | 1 ms |
| 1750 ft | 1 m | 30 m/s | 1 ms |
| 1750 ft | 1 m | 5 m/s | 10 ms |
| 1750 ft | 10 m | 0.5 m/s | 5 ms |
| 500 m | 10 m | 50 m/s | 1 µs |

The pattern is erratic, which points to round-off. For example, with L = 1750 ft, b = 1 m and
dt = 10 ms, V = 1, 3 and 5 m/s fail but V = 2 m/s passes. These configurations are typical of
small UAVs at a 1 kHz simulation rate. The implementer's statistical test used V = 40 m/s,
L ≤ 80 m and dt = 0.01 s (dt/T ≥ 5e-3), which never reaches this regime.

The statistics are **not** wrong when the constructor succeeds:
* the stationary variance error from this cancellation is about eps·T/dt, negligible;
* the 35 of 36 passing combinations above match the spec to 1e-7.

**Suggested fix (not applied; not trivial):**
* compute Qd directly, e.g. Van Loan's block exponential `exp([[−A, BBᵀ], [0, Aᵀ]]·dt)`, or the
  closed-form integral for these small systems;
* and/or scale the states (x1/T, x2·√T);
* and make the PSD tolerance relative to ‖P∞‖.

### D2 — LOW — extreme but accepted Dryden inputs return Ok with non-finite or wrong output

**Where**: `turbulence.rs:125-137` (validate) and `turbulence.rs:330-331` (V, dt only checked
> 0 and finite).

**Affected inputs**: V = 1e300 or 1e-300; L = 1e-300 or 1e300; dt = 1e300; b = 1e-300;
σ = f64::MAX.

**What happens**: the constructor returns Ok, but the samples contain NaN or inf, and/or
`stationary_std` reports 0 for v and w instead of σ.

**Tests**: `accepted_inputs_give_finite_correct_output` (ignored) and
`extreme_inputs_never_panic_or_hang`. All of these inputs are non-physical, and there are no
panics or hangs. The fix is a documented validity domain for V·dt/L and b/L, plus an `Err`
outside it.

### D3 — LOW (documentation) — truncation error of WGS 84 eq. 4-3 understated about 4× — **fixed in `a23b438`**

**Where**: `gravity.rs:91` and `docs/modules/atmosphere.md:112`.

**What was wrong**: they stated "(h/a)³ ≈ 2.4×10⁻⁶ at 86 km". Measured against the exact formulas,
the error is 1.04e-5 relative (point-mass cubic coefficient 4), plus O(f²) linear terms near the
surface. Corrected wording only; the code was unchanged and correct.

### D4 — LOW — `perturbed_atmosphere` accepts a non-positive density factor

**Where**: `uncertainty.rs:78`. Only `require_finite` is applied, while `EnvironmentSample`
(`uncertainty.rs:38`) has pub fields and derives Deserialize.

**What happens**: `density_factor` = 0 or −1 returns Ok with ρ ≤ 0 and ν = ±inf. Test:
`non_positive_density_factor_is_rejected` (ignored).

**Fix**: `require_positive`.

### D5 — LOW — ISA+ΔT has no upper bound on ΔT

**Where**: `isa.rs:251-257`.

**What happens**: ΔT = 1e300 K returns Ok with μ = ν = inf (T^1.5 overflows). More generally, the
Sutherland law's validity, which its own doc gives as T ≈ 180–330 K, is not enforced for large
|ΔT|. Test: `delta_t_huge_offset_returns_error_or_finite_state` (ignored).

**Fix**: a documented ΔT range (or T range) with `OutOfDomain`.

## Observations (not defects)

* **O1 — ISA+ΔT naming.** Under ΔT ≠ 0 the input, and `AtmosphereState::h_geometric`, act as
  *pressure altitude*. At a true geometric altitude the hydrostatic column differs, by +7.8 % in P
  at 10 km for ΔT = +15 K. The docs say this, but the field name follows the "geometric unless
  named otherwise" convention. Recommendation: say so in the `h_geometric` field doc, or name the
  argument for the ΔT variant `h_pressure`.
* **O2 — gust rates and body rates.** MIL-F-8785C defines p_g, q_g, r_g as angular velocities
  "equivalent in effect to airplane angular velocities" (p. 58). Rigid-body kinematics with
  v_rel = v − v_g (conventions.md) shows the following; the derivation is in the doc comment of
  `angular_rate_signs_and_independence_follow_mil_f_8785c` in `verify_dryden.rs`:
  * a gust gradient q_g = ∂w_g/∂x produces the same relative airflow as an airplane pitch rate of
    **+q_g**;
  * likewise for p_g = −∂w_g/∂y and r_g = −∂v_g/∂x.

  So the aerodynamic rates are ω + ω_g, while the velocities are v − v_g. The crate's docs do not
  say how its rates combine with body rates. Recommend stating this explicitly before the 6-DOF
  integration to avoid a sign error. The crate's signs themselves match the specification: +325
  and −295 SE above.
* **O3** — Table I pressures appear truncated, not rounded (§1.4).
* **O4** — The implementer's committed CSV has only 3 rows in common with this independent reading,
  and they agree exactly. The CSV's other rows were not re-verified one by one. They are covered
  statistically by the independent closed form, the quadrature and the ambiance oracle.

## Addendum — defect resolution (implementer, branch `feat/atmos`)

*This addendum was written by the implementer, not the reviewer. The text above is unchanged.*

| Defect | Resolution | Defect test |
|---|---|---|
| D1 | Qd and Φ − I are computed by an 18-term Taylor series on dt/2ˢ, then s doublings in a non-cancelling expanded form; P∞ by Smith doubling from the same matrices. States are scaled to unit variance, and the rate state is ζ or e = y − ζ by stiffness ratio. The noise factor is a diagonally scaled square root. Derivation in `linear.rs`. | `valid_small_dt_or_low_speed_configurations_construct` un-ignored, passes; 36/36 combinations in `stationary_std_equals_integrals_of_the_spec_spectra_for_any_v_and_dt` |
| D2 | Documented, checked domain: 0 ≤ σ ≤ 1000 m/s; 1 mm ≤ L, b ≤ 10 000 km; 1e-12 ≤ V·dt/L, V·dt/b ≤ 1e6. Violations return `OutOfDomain`. Output std computed without c² over/underflow. | `accepted_inputs_give_finite_correct_output` un-ignored, passes |
| D4 | `perturbed_atmosphere` requires 0 < f_ρ < ∞ (`InvalidInput`), and finite positive ρ, ν (`OutOfDomain`). | `non_positive_density_factor_is_rejected` un-ignored, passes |
| D5 | `us1976_delta_t` requires T ≤ 500 K (`isa::TEMPERATURE_MAX`), justified by the constant-γ and Sutherland assumptions. The lower limit stays at T > 0 because `delta_t_adversarial` requires it. | `delta_t_huge_offset_returns_error_or_finite_state` un-ignored, passes |
| O2 | The 6-DOF combination (`v − C_bt v_g`, `ω + C_bt ω_g`, kinematics on ω) is documented in the `turbulence` module docs and `docs/modules/atmosphere.md` §4, reproducing the derivation above. | — |

Measured results are in `validation/reports/atmosphere.md` §4.3. These fixes have not been
independently re-verified.
