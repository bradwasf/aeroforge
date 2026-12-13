# M2 vertical slice: Navion validation plan and results

Part 1 (pre-registration) was written and committed **before** the slice pipeline produced
any Navion number. Part 2, the results, is appended later and does not edit Part 1. A
tolerance that a result fails is reported as a disagreement and analysed. It is never widened,
and no model input is tuned to move a result toward a reference.

## Part 1: pre-registration (written 2026-12-11, before any run)

### What is compared

The slice computes the Navion from **geometry, mass and propulsion** through the graph:
- AVL vortex lattice for the derivatives;
- the Rust 6-DOF for trim, linearisation, modes and simulation;
- the analyses nodes for mass and performance.

That result is compared with two published sets. Neither is used as an input to the
aerodynamics:

| Key | Source (as transcribed and verified in `data/reference/navion/source-data.json`) | Nature |
|---|---|---|
| **TEPER** | G. L. Teper, NASA CR-96008 (STI TR-176-1), 1969, Section X: Table X-A (condition, mass), X-B/X-C (nondimensional derivatives), X-D (Mδe), X-F/X-G (modes), printed pp.101–103 (PDF pp.107–109) | handbook estimates of unstated origin; the modes are computed from them, not measured |
| **SUIT** | W. T. Suit, NASA TN D-6643, 1972: Table VII(a) (longitudinal, condition I) and Table XIII "Present study", flap 0 (lateral), printed pp.26 and 32 (PDF pp.28 and 34) | flight-extracted (maximum likelihood) for N91566, a different configuration: 2948 lb, 285 hp, CG 25 % c̄, 5000 ft, 240 ft/s |

The slice's flight condition and mass case are Teper's:
- sea level, V = 176 ft/s (Table X-A);
- W = 2750 lb, m = 85.4 slug, CG at 29.5 % MAC;
- I_x, I_y, I_z = 1048, 3000, 3530 slug·ft², I_xz = 0 (Table X-A).

The coefficient references are S = 184 ft², c̄ = 5.7 ft and b = 33.4 ft (Fig. X-1). The
verifier found that Teper's derivatives are normalised with S = 184 ft²
(`validation/reports/navion-data-verification.md`, F1).

Sign conventions:
- Teper and Suit define δa > 0 as a positive rolling moment (Teper App. A p.A-4). AeroForge's
  convention is the opposite, so the reference `*_δa` are **negated**.
- δe and δr agree with AeroForge.
- Teper gives no Cm_δe in Table X-B. It is formed from Table X-D as
  `Cm_δe = M_δe I_y / (q̄ S c̄) = −11.1892 × 3000 / (36.8 × 184 × 5.7) = −0.86972`.

### Status classes used in the results

- **agree**: the slice value is inside the band below, with the reference's sign.
- **disagree**: outside the band, or the opposite sign. Each disagreement gets an analysis.
  None is hidden.
- **not comparable**: the slice does not compute the quantity. Each is named, with the reason.

Agreement with these references is a **plausibility comparison** of a conceptual-design
pipeline against handbook and flight estimates. It is not "benchmark validated" in the sense of
the status classes in CONTRIBUTING.md: the references carry no stated uncertainty, and part of the
geometry is scaled from a drawing. The module status claimed for the slice stays **implemented**.

### Tolerances (fixed now)

**D. Stability and control derivatives** (per rad; rates per unit p̂ = pb/2V, q̂ = qc̄/2V,
r̂ = rb/2V; stability axes at the CG; AeroForge signs).

Band: `max(0.25·|TEPER|, |TEPER − SUIT|)`.
- The 25 % term is our acceptance choice for a conceptual-design slice. It is a judgement, not
  a sourced error statistic: neither source states an uncertainty for Teper's estimates.
- The second term is the measured disagreement between the two published sets. A model cannot be
  asked to agree with one source more closely than the sources agree with each other.

Where SUIT is not comparable, the band is the 25 % term alone:
- Suit's Cm_α is at an unknown or different CG (source-data `conflicts`).
- SUIT −CZ_α stands in for CL_α, because CZ_α ≈ −(CL_α + C_D) and C_D ≈ 0.05 is small against
  the band.

The bands below were computed from source-data.json alone, before any slice run:

| Derivative | TEPER | SUIT (I, flap 0) | Band |
|---|---|---|---|
| CL_α | 4.44 | 4.33 (−CZ_α) | 1.11 |
| Cm_α | −0.683 | — (CG differs) | 0.171 |
| Cm_q | −9.96 | −18.1 | 8.14 |
| CL_δe | 0.355 | 0.511 (−CZ_δe) | 0.156 |
| Cm_δe | −0.86972 (from Mδe) | −1.42 | 0.550 |
| CY_β | −0.564 | −0.6 | 0.141 |
| Cl_β | −0.074 | −0.07 | 0.0185 |
| Cn_β | 0.0701 | 0.073 | 0.0175 |
| Cl_p | −0.41 | −0.49 | 0.1025 |
| Cn_p | −0.0575 | −0.04 | 0.0175 |
| Cl_r | 0.107 | 0.11 | 0.0268 |
| Cn_r | −0.125 | −0.09 | 0.035 |
| Cl_δa | −0.1342 | −0.154 | 0.0336 |
| Cn_δa | 0.00346 | 0.004 | 0.000865 |
| CY_δr | 0.157 | 0.33 | 0.173 |
| Cl_δr | 0.0118 | 0.026 | 0.0142 |
| Cn_δr | −0.0717 | −0.063 | 0.0179 |

**Not comparable** (named in advance):
- **Cm_α̇.** The slice's AVL derivatives are quasi-steady (vortex lattice, no wake lag), so the
  slice has Cm_α̇ = 0 against Teper's −4.36.
- CL_α̇, CD_α, Cm_M and CL_M: not produced.

**M. Modes** (TEPER Tables X-F/X-G):

| Quantity | TEPER | Tolerance |
|---|---|---|
| short-period ωn | 3.6083 rad/s | relative 25 % |
| short-period ζ | 0.6957 | absolute 0.10 |
| phugoid ωn | 0.2137 rad/s | relative 25 % |
| phugoid ζ | 0.0801 | absolute 0.05 |
| Dutch-roll ωn | 2.385 rad/s | relative 25 % |
| Dutch-roll ζ | 0.204 | absolute 0.10 |
| roll 1/T | 8.435 1/s | relative 25 % |
| spiral 1/T | 0.00876 1/s | same sign (stable) and within a factor 3 |

Basis: the same 25 % acceptance choice for frequencies and time constants. Damping ratios get
absolute bands because ζ is a difference quantity. The phugoid band is tighter because the
reference ζ is small. The spiral root is a small difference of products: the verifier's
reconstruction from Teper's own printed nondimensional derivatives already needed 25 %
(navion-data-verification.md, Check B). A model whose derivatives each sit inside 25 % can
therefore move it by much more, and the band is the stability class plus a factor 3.

**Expected disagreements, stated before running:**
- **Short-period ζ low.** The slice has Cm_α̇ = 0 against Teper's −4.36, and Teper's Cm_α̇
  supplies about a third of his Mq + Mα̇·U₀ damping term (Table X-D:
  Mẇ·U₀ = −0.005165 × 176 = −0.909 against Mq = −2.077).
- **Phugoid differs.** The slice's thrust comes from the propulsion table (power-limited
  propeller: thrust falls with speed). Teper's X_u = −2 C_D q̄S/(mU) corresponds to thrust
  independent of speed (verifier test T-NAV-DIM).
- **Cm_α and Cn_β.** AVL does not model the fuselage, which is destabilising in pitch and yaw.
  Expect Cm_α more negative and Cn_β larger than the references.

**T. Trim** (Teper Table X-A: α₀ = 0.6°):
- **CL_trim**, check: equals W/(q̄S) with S = 184 ft² to 1e-6 relative. This is a trim
  identity, not validation.
- **α_trim**: |α_trim − 0.6°| ≤ 1.0°. The datum of Teper's α is not stated, and the slice's α is
  measured from the structural x axis (the thrust line of the drawing). Suit's wing incidences
  are printed to whole degrees (±0.5°). Teper's α₀ is printed to 0.1°.

**N. Pipeline numerical checks** (implementation correctness; tight, with their reasons):
- **N1.** The `stability.dynamic` node's longitudinal and lateral eigenvalues equal those of an
  independent NumPy small-perturbation model built from the node's own derivatives at the same
  trim. Tolerance: 1e-4 relative per eigenvalue. The same check on Teper's derivatives
  (T-NAV-IMPL) used 1e-5. This one is looser because the slice trims at α ≠ 0, where the
  body/stability axis rotation and the CL₀ term add round-off. Each path is linearised at the
  same state.
- **N2.** Trim holds. A 20 s simulation from the trim with no input drifts ≤ 0.05 m in altitude
  and ≤ 1e-3 m/s in airspeed. Basis: the trim residual tolerance (1e-10 g) integrated over 20 s
  gives ≪ 1e-3 m. RK4 at dt = 0.01 s on modes with |λ| ≤ 10 1/s has a local error of order
  (λdt)⁵/120 ≈ 1e-7 per step. The phugoid is lightly damped, so the bound leaves room for
  round-off excitation.
- **N3.** Incremental recompute. Changing the horizontal-tail chord re-runs only the nodes that
  read it, plus their downstream nodes. `mass.buildup` and `propulsion.table` are served from the
  cache: their result records are unchanged and none of their run events fire.
- **N4.** Reproducibility. Regenerating the report from the same inputs gives the same
  `content_sha256` (service invariant). Two clean runs of `examples/navion_slice.py` give
  identical numeric results.

## Part 2: results

(Appended after the runs; Part 1 above is not edited.)

### Run

- `uv run python examples/navion_slice.py --out <dir>` on `feat/m2-slice`, 2026-12-11, AVL
  3.52 (`.tools/bin/avl`), lattice 16 × 32 per surface (`templates.AVL_LATTICE`).
- Wall time was 16.1 s: run-all 7.8 s, incremental re-run 7.6 s, report 0.5 s.
- The table is the script's `validation.md`, unedited. The slice's lateral derivatives come out
  of AVL in body axes. They are rotated to stability axes at the slice's α_trim = −0.465°, using
  the rotation in `examples/navion_slice.py`. Reference δa signs are negated (Part 1).

| Quantity | Slice | TEPER | SUIT | Band | Status |
|---|---|---|---|---|---|
| CL_α | 4.923 | 4.44 | 4.33 | 1.11 | agree |
| Cm_α | -0.9903 | -0.683 | — | 0.1708 | disagree |
| Cm_q | -12.88 | -9.96 | -18.1 | 8.14 | agree |
| CL_δe | 0.632 | 0.355 | 0.511 | 0.156 | disagree |
| Cm_δe | -1.642 | -0.8697 | -1.42 | 0.5503 | disagree |
| CY_β | -0.1857 | -0.564 | -0.6 | 0.141 | disagree |
| Cl_β | -0.08648 | -0.074 | -0.07 | 0.0185 | agree |
| Cn_β | 0.06621 | 0.0701 | 0.073 | 0.01752 | agree |
| Cl_p | -0.4268 | -0.41 | -0.49 | 0.1025 | agree |
| Cn_p | -0.02438 | -0.0575 | -0.04 | 0.0175 | disagree |
| Cl_r | 0.125 | 0.107 | 0.11 | 0.02675 | agree |
| Cn_r | -0.08796 | -0.125 | -0.09 | 0.035 | disagree |
| Cl_δa | -0.1872 | -0.1342 | -0.154 | 0.03355 | disagree |
| Cn_δa | 0.01266 | 0.00346 | 0.004 | 0.000865 | disagree |
| CY_δr | 0.1255 | 0.157 | 0.33 | 0.173 | agree |
| Cl_δr | 0.01204 | 0.0118 | 0.026 | 0.0142 | agree |
| Cn_δr | -0.06555 | -0.0717 | -0.063 | 0.01792 | agree |
| Cm_α̇ | 0 | -4.36 | — | — | not comparable |
| short-period ωn | 4.228 | 3.608 | — | 0.9021 | agree |
| short-period ζ | 0.582 | 0.6957 | — | 0.1 | disagree |
| phugoid ωn | 0.2199 | 0.2137 | — | 0.05343 | agree |
| phugoid ζ | 0.04562 | 0.0801 | — | 0.05 | agree |
| Dutch-roll ωn | 2.22 | 2.385 | — | 0.5962 | agree |
| Dutch-roll ζ | 0.1252 | 0.204 | — | 0.1 | agree |
| roll 1/T | 8.796 | 8.435 | — | 2.109 | agree |
| spiral 1/T (−root) | -0.003707 | 0.00876 | — | — | disagree |
| α_trim (rad) | -0.008089 | 0.01047 | — | 0.01745 | disagree |
| CL_trim = W/(q̄S) identity | 0.4056 | — | — | 1e-06 | check passed |

**Counts:** 15 agree, 11 disagree, 1 not comparable, and the trim identity check passed. As
fixed in Part 1, no tolerance was changed and no input was tuned after the first run. The one
choice made after a run, the AVL lattice, was made on convergence alone; see "Lattice" below.

### Disagreements

Each cause below is labelled:
- **pre-registered**: Part 1 predicted it before the run;
- **verified**: the cause was checked by a computation reported here;
- **hypothesis**: a plausible cause that was not checked.

1. **Cm_α = −0.990 vs −0.683 (band 0.171). Pre-registered (fuselage); not verified.** AVL
   models lifting surfaces only: the adapter warns "bodies … not modelled" for the Navion's
   fuselage (`solvers/aero/avl.py`). A fuselage is destabilising in pitch, so a lattice
   without one should give a more negative Cm_α. The direction matches. The size of the
   fuselage term was not computed: no sourced fuselage-moment method is implemented in the
   repository. Cm_α/CL_α gives an AVL static margin of 0.20 c̄, against 0.15 c̄ from Teper's
   derivatives.
2. **CY_β = −0.186 vs −0.564 (band 0.141). Hypothesis (fuselage side force); not
   pre-registered.** Without a body, AVL's side force comes from the fin and the wing alone.
   Teper's and Suit's values agree with each other (−0.564 and −0.600), so the gap is the
   slice's. CY_β enters the Dutch roll only weakly: Dutch-roll ωn and ζ both agree.
3. **CL_δe = 0.632 vs 0.355 (band 0.156) and Cm_δe = −1.642 vs −0.870 (band 0.550).
   Hypothesis.**
   - AVL deflects the elevator as an inviscid hinged camber line, with no gap and no
     boundary-layer loss, which tends to over-predict flap effectiveness.
   - The elevator chord fraction and span are drawing-scaled assumptions
     (`docs/slice/navion-model.md`).
   - Suit's flight-extracted values (0.511 and −1.42) lie between the two. Teper's handbook
     values are the lowest.
   - Not separated further.
4. **Cl_δa = −0.187 vs −0.134 (band 0.034) and Cn_δa = 0.0127 vs 0.0035 (band 0.00087).
   Hypothesis**, the same mechanism as item 3:
   - The aileron chord and span are drawing-scaled assumptions.
   - The yaw sign agrees with both references. The magnitude is 3.7 × Teper's.
   - Cause not established.
5. **Cn_p = −0.0244 vs −0.0575 (band 0.0175) and Cn_r = −0.0880 vs −0.125 (band 0.035, missed
   by 0.002). Hypothesis.**
   - The quasi-steady inviscid lattice has no profile-drag contribution and no fuselage.
   - Cn_r is within 0.002 of Suit's flight value (−0.09). It misses only because the band is
     anchored on Teper.
6. **Short-period ζ = 0.582 vs 0.696 (absolute 0.10). Pre-registered and verified to first
   order.** The slice has Cm_α̇ = 0, as Part 1 named.
   - Teper's Cm_α̇ = −4.36 gives M_α̇ = Cm_α̇·q̄Sc̄²/(2U·I_y) = −0.909 1/s, with q̄ = 36.81 lbf/ft²
     (ISA sea level, 176 ft/s) and S, c̄, I_y as in Part 1. This equals Teper's Table X-D
     Mẇ·U₀ = −0.909.
   - In the short-period approximation, adding it raises 2ζωn by 0.909. That is +0.107 in ζ
     at the slice's ωn = 4.228, giving ζ ≈ 0.689, inside the band.
   - This is a diagnostic estimate only. The slice still uses Cm_α̇ = 0 and reports the
     disagreement.
7. **Spiral mode: the slice is unstable (root +0.0037 1/s, time to double 187 s); Teper's is
   stable (0.00876). Verified with a sign criterion derived here.** The derivation uses the
   lateral state matrix in states [v, p, r, φ], at level trim (θ → 0) with I_xz = 0.
   - Expanding det A along the φ column gives det A = g(L_v N_r − L_r N_v).
   - With L_v = q̄Sb·Cl_β/(U·I_x), N_r = q̄Sb²·Cn_r/(2U·I_z), L_r = q̄Sb²·Cl_r/(2U·I_x) and
     N_v = q̄Sb·Cn_β/(U·I_z), this becomes det A = g(q̄S)²b³/(2U²I_xI_z)·(Cl_β·Cn_r − Cl_r·Cn_β).
   - det A is the product of the four eigenvalues. The roll root is negative and the Dutch roll
     is a complex pair. So the spiral root is negative (stable) exactly when
     Cl_β·Cn_r > Cl_r·Cn_β.
   - The slice trims at θ = −0.46°, where the neglected tan θ terms are small.

   Applied to each derivative set (stability axes):

   | Set | Cl_β·Cn_r | Cl_r·Cn_β | Criterion |
   |---|---|---|---|
   | slice | 0.00761 | 0.00828 | unstable |
   | TEPER | 0.00925 | 0.00750 | stable |
   | SUIT (flight-extracted) | 0.00630 | 0.00803 | unstable |

   - The sign follows from the slice's less negative Cn_r and larger Cl_r (items 5 and the table).
   - Suit's flight-extracted lateral derivatives give the same unstable sign under the same
     criterion. The spiral sign is therefore within the spread of the published data, though
     outside the pre-registered rule, which is anchored on Teper.
   - Part 1 already noted that this root is a small difference of products.
8. **α_trim = −0.463° vs 0.6° (band 1.0°, missed by 0.06°). Partly pre-registered (datum).**
   - The slice measures α from the structural x axis, the drawing's thrust line.
   - Teper's datum is not stated, and wing incidence is known only to ±0.5° (Part 1).
   - CL_α and CL₀ come from AVL without the fuselage (item 1).

**Not comparable:** Cm_α̇, as named in Part 1.

### Lattice

AVL reports its lattice as "not converged" at every lattice tried (12 × 24, 16 × 32, 20 × 40
per surface). Its own Richardson indicator shows some lateral quantities oscillating rather
than converging:
- The slice uses 16 × 32. It had the fewest unconverged quantities: 27 against 35 at 12 × 24.
- Between lattices the compared derivatives move by 1–3 %, small against every band above.
- The `aero.derivatives` node reports `lattice_converged = false`, warns, and leaves the
  numerical error of the derivatives **unquantified**. AVL's per-quantity values are
  indicators, not bounds (verifier R3-3), so they are not shown as error bars.

### Pipeline numerical checks (N1–N4)

| Check | Tolerance (Part 1) | Measured | Status |
|---|---|---|---|
| N1 longitudinal eigenvalues vs independent NumPy model | 1e-4 relative | 3.0e-11 | pass |
| N1 lateral eigenvalues vs independent NumPy model | 1e-4 relative | 1.4e-10 | pass |
| N2 20 s free flight from trim, altitude drift | ≤ 0.05 m | 1.3e-14 m | pass |
| N2 20 s free flight from trim, airspeed drift | ≤ 1e-3 m/s | 0 | pass |
| N3 htail-chord edit: only dependants re-run | `mass`, `propulsion` cached; the other 9 nodes re-run | exactly that | pass |
| N4 report `content_sha256` regenerated from the same inputs | identical | identical | pass |
| N4 two clean runs of the example | identical numeric results | `summary.json` byte-identical | pass |

Notes:
- N1's independent model is linearised by complex step (`tests/test_m2_navion_slice.py`).
- N4 covers the numeric summary only. Revision ids contain creation times, so they are written
  separately to `provenance.json` and differ between runs, as they should.
- N3 saves little wall time on this edit: the tail chord feeds the AVL derivatives, and AVL
  dominates the run time (7.6 s re-run against 7.8 s for the whole graph).

### Status

- **Implemented.** The slice runs end to end through the four surfaces, and its numerical
  checks N1–N4 pass.
- **Not benchmark validated.** Against the published Navion data, 15 of 26 comparable
  quantities are inside the pre-registered bands. Most of the 11 disagreements are attributed
  (a hypothesis, not verified) to two known model limits:
  - no fuselage in the lattice;
  - inviscid control effectiveness.

  Making both visible is the slice's job; fixing them is not.
