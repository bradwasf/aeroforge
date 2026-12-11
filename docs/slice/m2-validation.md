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
pipeline against handbook and flight estimates. It is not "benchmark validated" in the AGENTS.md
sense: the references carry no stated uncertainty, and part of the geometry is scaled from a
drawing. The module status claimed for the slice stays **implemented**.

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
