# Atmosphere and environment (`aeroforge-atmos`)

Status: **implemented**, with numerical checks against primary-source tables and analytic results
(`validation/reports/atmosphere.md`). An independent verification
(`validation/reports/atmosphere-verification.md`) found defects D1–D5. D1, D2, D4 and D5 are fixed
on this branch, and D3 was fixed by the verifier. The fixes have not yet been independently
re-checked. Module status is set by the orchestrator in `VALIDATION.md`.

Units are SI. Altitude is **geometric** altitude above mean sea level unless a name says
otherwise. Every function that can leave its validity domain returns `Result<_, AtmosError>`.

| Module | Contents | Primary source |
|---|---|---|
| `isa` | U.S. Standard Atmosphere 1976, −5 km … 86 km, ISA+ΔT | [US76] |
| `gravity` | constant g0, inverse-square, WGS 84 normal gravity | [US76], [NIMA-TR8350.2] |
| `wind` | `WindField` trait; constant, power-law, logarithmic profiles | [MIL-F-8785C] (log profile) |
| `turbulence` | Dryden u, v, w, p, q, r; seeded; exact discretisation | [MIL-F-8785C] |
| `uncertainty` | seeded ΔT and density-factor sampling | (user-specified distributions) |

---

## 1. U.S. Standard Atmosphere 1976 (`isa`)

API: `us1976(h_geometric) -> Result<AtmosphereState>`, `us1976_delta_t(h_geometric, delta_t)`,
`geopotential_from_geometric`, `geometric_from_geopotential`, `molecular_weight_ratio`,
`sutherland_viscosity`. `AtmosphereState` holds Z, H, the layer index, ΔT, T, TM, P, ρ, Cs, μ, ν
and M.

### Constants
All constants were read from the scanned NTRS copy of [US76] (Part 1, Tables 2 and 4, §1.2.4,
§1.3.11):

| Symbol | Value | Where |
|---|---|---|
| r0 | 6 356 766 m | Table 2B |
| g0 = g0′ | 9.80665 m/s² (m²/(s²·m′)) | Table 2B |
| R* | 8 314.32 J/(kmol·K) | Table 2A |
| M0 | 28.9644 kg/kmol | §1.2.4 |
| P0, T0 | 101 325 Pa, 288.15 K | Table 2B |
| γ | 1.40 | Table 2B |
| β, S | 1.458×10⁻⁶ kg/(s·m·K^½), 110.4 K | Table 2B, §1.3.11 (see note) |
| Hb (km′) | 0, 11, 20, 32, 47, 51, 71, 84.8520 | Table 4 |
| LM,b (K/km′) | −6.5, 0, +1.0, +2.8, 0, −2.8, −2.0 | Table 4 |

Note on S: Table 2B prints "S = 110 K", but the text under eq. 51 (§1.3.11) gives 110.4 K. The
implementation uses 110.4 K. Table III is reproduced within 0.40 ulp for μ and 0.65 ulp for ν.
With S = 110 K, μ at sea level would be (288.15 + 110.4)/(288.15 + 110) − 1 = 0.10 % higher,
about 18 units in the last printed digit of μ0 = 1.7894×10⁻⁵ Pa·s.

### Equations (Part 1 equation numbers)
* Geopotential altitude: `H = r0 Z / (r0 + Z)` (eq. 18, Γ = 1), with inverse `Z = r0 H/(r0 − H)`
  (eq. 19).
* Molecular-scale temperature: `TM = TM,b + LM,b (H − Hb)` (eq. 23). Layer 0 is extended
  below H = 0. The source says pressures "from 0 to −5 km′ may also be computed" with the same
  equations.
* Pressure: for gradient layers, `P = Pb [TM,b / (TM,b + LM,b (H − Hb))]^(g0′M0/(R* LM,b))`
  (eq. 33a). For isothermal layers, `P = Pb exp(−g0′M0 (H − Hb)/(R* TM,b))` (eq. 33b). The base
  pressures Pb come from applying eq. 33a/33b recursively from P0 (as stated in §1.3.1).
* Kinetic temperature: `T = TM · M/M0` (eq. 22). M/M0 = 1 up to 80 km. From 80 to 86 km it is
  interpolated linearly in Z between the 0.5 km nodes of **Table 8**, using the geometric-altitude
  columns from 1.000000 at 80 km to 0.999579 at 86 km. The standard tabulates only the nodes,
  so linear interpolation is our choice.
* Density: `ρ = P M0/(R* TM) = P M/(R* T)` (eq. 42).
* Speed of sound: `Cs = (γ R* TM / M0)^½ = (γ R* T / M)^½` (eq. 50).
* Dynamic viscosity (Sutherland): `μ = β T^{3/2}/(T + S)` (eq. 51). Kinematic viscosity:
  `ν = μ/ρ` (eq. 52).

### The 80–86 km molecular-weight issue
§1.2.4 (p. 9) states that the M/M0 values "were not included in the program used for computing
the tables of this Standard below 86 km". Tabulated T, M, L must be multiplied by M/M0 and N, ν
divided by it. The tabulated μ, ν and thermal conductivity would have to be recomputed. This
implementation applies M/M0 correctly. P and ρ depend only on TM and are unaffected; Cs is
unaffected because `γR*T/M = γR*TM/M0`; T, μ and ν include the correction. The tests compare T
between 80 and 86 km with *tabulated T × M/M0*. Without that factor the 83 km and 85 km rows
would differ by 0.025 K and 0.058 K (25 and 58 printed units). The 86 km row comes from the
upper-atmosphere tabulation and already includes the factor (T7 = 186.8673 K, p. 10).

### ISA+ΔT convention
`us1976_delta_t(Z, ΔT)` sets `T = T_std(Z) + ΔT` and keeps **pressure at the given geopotential
altitude equal to the standard-day value**. It then recomputes ρ, Cs, μ and ν from T. This is the
"pressure altitude + temperature deviation" convention used in aircraft performance work. A
standard altimeter maps to the same static pressure as on a standard day, so a ΔT study isolates
the effect of temperature on density, Mach number and Reynolds number. It is **not**
hydrostatically re-integrated: in reality, a uniformly warmer column has a higher pressure aloft
at a given geometric altitude. Callers who need that effect must integrate the hydrostatic
equation with their own temperature profile.

**Temperature domain.** `TEMPERATURE_MIN = 100 K ≤ T_std(Z) + ΔT ≤ TEMPERATURE_MAX = 500 K`; outside, `OutOfDomain`
(NaN/inf ΔT: `InvalidInput`).
* The upper limit is an engineering bound derived from the model's own assumptions, not a value
  from the standard. ISA+ΔT keeps the 1976 thermodynamic model: dry air of fixed composition, a
  perfect gas with **constant** γ = 1.40 (Table 2B, §1.3.10), and Sutherland's law, which §1.3.11
  says "fails for conditions of very high and very low temperatures". The warmest temperature in
  the standard's domain is 320.65 K (Z = −5 km), so 500 K leaves ≈ 180 K for hot-day and
  sensitivity studies. Above it, vibrational excitation of N₂ and O₂ raises the specific heats,
  so a constant γ (and `Cs = (γR*T/M)^½`) is no longer an appropriate model. The bound also
  keeps `T^{3/2}` finite (verification defect D5: ΔT = 10³⁰⁰ K returned μ = ν = ∞).
* The lower limit is 100 K (independent re-check of PR #19, defect R1). It used to be only
  T > 0, which accepted physically meaningless states such as ΔT = −186 K at 86 km
  (T ≈ 0.87 K). 100 K is the lowest temperature of the tabulated air viscosity data that the
  Sutherland constants are fitted to (NBS Circular 564), and it sits safely above the normal
  boiling points of N₂ (77.34 K) and O₂ (90.2 K) (NIST), where the perfect-gas assumption
  ends. The coldest naturally observed temperatures cited by US76 (Fig. 25, near 123 K) lie
  inside the domain. Sources are listed in `SOURCES.md`.

### Validity and limitations
* Domain Z ∈ [−5 000 m, 86 000 m]. Anything outside returns `OutOfDomain`. Above 86 km the
  standard uses geometric altitude, diffusion and number densities by species, none of which is
  implemented.
* Dry air, hydrostatic equilibrium, perfect gas and a homogeneously mixed composition, as in the
  standard's own assumptions (§1.2.2). Humidity is not modelled.
* H(86 km) = 84 852.05 m′ is 0.05 m′ above the rounded H7 = 84 852.0 m′. Layer 6 is used for that
  sliver, which changes T by 1×10⁻⁴ K.
* Thermal conductivity, number density, mean free path and collision frequency are not provided.

---

## 2. Gravity (`gravity`)

* `constant()`: g0 = 9.80665 m/s².
* `inverse_square(Z)`: `g = g0 (r0/(r0 + Z))²` ([US76] eq. 17, r0 = 6 356 766 m). It reproduces
  Table II to ≤ 0.5 ulp.
* `wgs84_normal_gravity_ellipsoid(φ)`: Somigliana closed form
  `γ = γe (1 + k sin²φ)/√(1 − e² sin²φ)` ([NIMA-TR8350.2] eq. 4-1). Constants: γe and k from
  Table 3.4, and e² = f(2 − f), derived from Table 3.1 and matching the Table 3.3 value.
* `wgs84_normal_gravity(φ, h)`: `γh = γ [1 − (2/a)(1 + f + m − 2f sin²φ) h + (3/a²) h²]`
  ([NIMA-TR8350.2] eq. 4-3), with `m = ω²a²b/GM`. The computed m = 0.00344978650684 matches
  Table 3.4.
  - φ is geodetic latitude in rad and h is ellipsoidal height in m. The accepted range is
    h ∈ [−5 km, 86 km].
  - The source introduces eq. 4-3 for "near-surface" heights "when sub-microgal precision is not
    necessary". Measured against the exact ellipsoidal formulas (eqs. 4-4…4-15, implemented in
    `tests/verify_gravity.rs` as an oracle), its error is ≈ 1.0×10⁻⁵ relative (≈ 1×10⁻⁴ m/s²) at
    86 km, dominated by the neglected point-mass cubic term 4(h/a)³, and up to ≈ 7×10⁻⁷ m/s² near
    the surface from neglected O(f²) terms of the linear coefficient.
  - The ellipsoidal-coordinate formulas (eqs. 4-4 and 4-16) and the small northward component
    γφ are **not** implemented.

---

## 3. Wind (`wind`)

```rust
pub trait WindField: Send + Sync { fn wind_ned(&self, t: f64, pos_ned: Vec3) -> Vec3; }
```
Wind is the **velocity of the air mass in NED** (m/s), consistent with
`v_rel = v_body − C_bn·w_ned` in `docs/conventions.md`. Direction parameters are meteorological
"from" directions in rad, measured clockwise from north. A wind from 270° therefore has
`wind_ned = (0, +U, 0)`. The height above ground is `h_agl = ground_down − pos_ned.z`.

* `ConstantWind`: a uniform, steady wind.
* `PowerLawWind`: `U = U_ref (h/h_ref)^α` for h > 0 and 0 otherwise. α ∈ [0, 1) is a **user
  parameter**: it depends on terrain and atmospheric stability, and no default is asserted.
* `LogWind`: `U = U_ref ln(h/z0)/ln(h_ref/z0)` for h > z0, and 0 for h ≤ z0, where the log law
  would turn negative. `LogWind::mil_f_8785c(u20, category_c, …)` is the mean-wind profile of
  [MIL-F-8785C] §3.7.3.2, `u_w = u20 ln(h/z0)/ln(20/z0)` with h in ft. It uses
  z0 = 0.15 ft for Category C flight phases and 2.0 ft otherwise.

Not implemented: the vector shear of §3.7.3.3 (heading change with height), the discrete-gust
models, carrier air-wake (§3.7.4), and the Figure 9 wind-speed probabilities, which are given as
a graph only.

---

## 4. Dryden turbulence (`turbulence`)

### Spectra ([MIL-F-8785C] §3.7.1.2, §3.7.5)
These are one-sided spatial PSDs. Ω is in rad/m, and the normalisation is `∫₀^∞ Φ dΩ = σ²`
(checked analytically and by quadrature in the tests).

```
Φu(Ω) = σu² (2Lu/π) / (1 + (LuΩ)²)
Φv(Ω) = σv² (Lv/π) (1 + 3(LvΩ)²) / (1 + (LvΩ)²)²        (Φw: same form with w)
Φp(Ω) = (σw²/Lw) · 0.8 (πLw/(4b))^{1/3} / (1 + (4bΩ/π)²)
Φq(Ω) = Ω² / (1 + (4bΩ/π)²) · Φw(Ω),   q_g =  ∂w_g/∂x
Φr(Ω) = Ω² / (1 + (3bΩ/π)²) · Φv(Ω),   r_g = −∂v_g/∂x
```
u, v, w and p are mutually independent. q is correlated with w, and r with v. The specification
calls the rate spectra approximations valid "precisely at very low frequencies only".

### Parameters
* `DrydenParams::mil_f_8785c_low_altitude(h_agl, u20, b)` implements §3.7.3.4 with Figures 10
  and 11, for 10 ft ≤ h ≤ 1000 ft (h and L in ft in these formulas):
  - `σw = 0.1 u20` and `σu = σv = σw/(0.177 + 0.000823h)^0.4`;
  - `Lu = Lv = h/(0.177 + 0.000823h)^1.2`;
  - `Lw = h`, read from Figure 10: it is the straight line labelled Lw, and the figure gives no
    formula for it.

  At h = 1000 ft the formulas give `L = 1000 ft` and `σu = σw`, which matches the vertical segments
  of the figures. Outside 10–1000 ft the constructor returns `OutOfDomain`.
* `DrydenParams::isotropic(σ, L, b)` covers medium and high altitude (§3.7.2: isotropic above
  about 2000 ft). `MIL_F_8785C_DRYDEN_SCALE_LENGTH_HIGH_ALTITUDE` = 1750 ft (§3.7.2.1, Dryden
  form).
  - **σ must be supplied by the user.** The intensity versus probability-of-exceedance data
    (Figure 7) is published only as a graph, so it is not encoded.
  - MIL-F-8785C does not specify the 1000–2000 ft transition. Users must choose σ and L there.
* `DrydenParams::new` accepts explicit σ and L for each axis.

### Time-domain realisation (derivation)
Taylor's frozen-turbulence hypothesis is used at constant true airspeed V:

* `Ω = ω/V`, `Φ_t(ω) = Φ(ω/V)/V` (one-sided per rad/s), and `∂/∂x = (1/V) d/dt`.

For white noise ξ with `E[ξ(t)ξ(t+τ)] = δ(τ)` driving a filter H(s), the output has a two-sided
PSD `|H(iω)|²`, which equals `π Φ_t(ω)` in the one-sided convention above.

* **u** (and p): this is an Ornstein–Uhlenbeck process with time constant `T = L/V`:
  `dx = −x/T dt + √(2σ²/T) dW`. Its PSD is `2σ²T/(1+T²ω²) = πΦ_t`. Its autocovariance is
  `R(τ) = σ² e^{−|τ|/T}`.
* **v, w**: `H(s) = K (1 + √3 T s)/(1 + T s)²` with `K² = σ² T`, so that `|H|² = πΦ_t`. It is
  realised with a Jordan pair `dx1 = (−a x1 + x2)dt`, `dx2 = −a x2 dt + dW` (a = 1/T) and output
  `y = (K/T²)[(1 − √3)x1 + √3 T x2]`. The partial-fraction form is
  `1 + √3Ts = √3T(s + a) + (1 − √3)`.
  - Stationary covariance: `P∞ = [[T³/4, T²/4], [T²/4, T/2]]`.
  - It gives `Var y = (K²/T⁴)·T³ = σ²` and the autocovariance
    `R(τ) = σ² (1 − |τ|/(2T)) e^{−|τ|/T}`.
* **p**: an OU process with `T_p = 4b/(πV)` and
  `σp² = ∫Φ_p,t dω = 0.8 (σw²/Lw)(πLw/(4b))^{1/3} · π²/(8b)`. The closed form is checked against
  quadrature to 1×10⁻⁶.
* **q, r**: `q = (1/V)·s/(1 + T_q s)·w` with `T_q = 4b/(πV)`, and `r = −(1/V)·s/(1 + T_r s)·v` with
  `T_r = 3b/(πV)`. With `ζ = y/(1 + T s)` (`dζ = (y − ζ)/T dt`) the rate is `±(y − ζ)/(V T)`.
  The w (v) channel is therefore three states, so q (r) is correctly correlated with w (v).

**Scaled states (as implemented).** Every channel is realised with unit σ, and σ multiplies the
output. For v and w the Jordan states are rescaled to `z₁ = x₁/T^{3/2}`, `z₂ = x₂/T^{1/2}`:

```
dz₁ = (−z₁ + z₂)/T dt,   dz₂ = −z₂/T dt + T^{−1/2} dW,   y = (1 − √3) z₁ + √3 z₂,
P∞ = [[1/4, 1/4], [1/4, 1/2]],   Var y = 1.
```

In the unscaled Jordan form the variances were T³/4 and T/2, which spread by T² and made D1
worse. The third (rate) state depends on the stiffness ratio, so that neither the rate output
nor the discretisation cancels:
* `T_rate ≥ T`: the state is ζ (slow, no direct noise), and the output is `gain·(y − ζ)`;
* `T_rate < T`: the state is `e = y − ζ` (small, fast), with
  `de = [((√3 − 1)z₁ + (1 − 2√3)z₂)/T − e/T_rate] dt + √3 T^{−1/2} dW`, and the output is
  `gain·e`.

Here `gain = ±1/(V T_rate) = +π/(4b)` (q) or `−π/(3b)` (r). Carrying e when `T_rate ≫ T` makes it
a slow state that carries the fast z noise. A 60-digit re-computation showed that the rounding of
that noise then accumulates, giving a 7.8×10⁻⁶ relative error in Var e at `T_rate/T = 10¹⁰`.
With ζ the error is 8×10⁻¹⁶. A test checks that the two branches agree at the switch to
1×10⁻¹¹.

### Exact discretisation
Each channel is a linear SDE `dx = A x dt + B dW`, `Q = BBᵀ`. The exact discrete model for the
sample interval dt is `x[k+1] = Φ x[k] + w[k]`, with `Φ = e^{A dt}` and `w ~ N(0, Qd)`,
`Qd = ∫₀^dt e^{Aτ} Q e^{Aᵀτ} dτ`.

**Defect D1 (fixed).** The first implementation computed `Qd = P∞ − Φ P∞ Φᵀ`. That identity is
exact, but for `dt ≪ T` we have `Φ ≈ I`, so the subtraction cancels. The relative error was
≈ ε·T/dt, and the eigenvalue check then rejected common configurations, e.g. L = 1750 ft,
V = 12 m/s, dt = 1 ms.

**Method now used** (derivation in `crates/aeroforge-atmos/src/linear.rs`):
1. Work with the dimensionless `Ā = A·dt`, `Q̄ = Q·dt`. For the Dryden channels their entries
   are `V·dt/L` and `V·dt/b` times constants, so no product can overflow.
2. Halve s times so that `‖Ā‖₁/2ˢ ≤ 1/8`. On `h = dt/2ˢ` use the Taylor series of the integral,
   `Qd(h) = Σ_k h^{k+1} ℒᵏ(Q)/(k+1)!` with `ℒ(X) = AX + XAᵀ` (from `d/dτ[e^{Aτ}Qe^{Aᵀτ}] = ℒ(·)`).
   For the transition use `D(h) = Φ(h) − I = Σ_{k≥1}(Ah)ᵏ/k!`, the matrix analogue of `expm1`.
   Both series have a fixed 18 terms. The first term dominates, so nothing cancels, and an entry
   whose series starts late (e.g. `∝ h³`) is still accurate relative to itself.
3. Double s times using `D(2h) = 2D + D²` and `Qd(2h) = Qd + ΦQdΦᵀ`. These follow from
   `e^{2Ah} = (e^{Ah})²` and from splitting the integral at h. The second is evaluated as
   `2Qd + DQd + QdDᵀ + DQdDᵀ`, so Φ = I + D is never rounded. Rounding it would reintroduce an
   error of ε/‖D‖ in the per-step decay.
4. Compute P∞ by the same doubling (Smith's iteration, `P ← P + Φₜ P Φₜᵀ`, `Φₜ ← Φₜ²`) until
   `‖Φₜ‖₁ ≤ 10⁻¹⁰`. P∞ is therefore the stationary covariance of the discrete chain itself, built
   from the same D and Qd.
5. Take the noise and initial-state factors as `G = S·C^{1/2}`, where `S = diag(√Mᵢᵢ)` and C is
   the correlation matrix, so that `GGᵀ = M` holds entry by entry. nalgebra's symmetric
   eigen-solver applied to Qd directly was observed to drop an off-diagonal 5×10⁻¹⁹ next to a
   10⁻⁹ diagonal, a correlation of 0.87.

Each step is `x ← x + (D x + G z)` with `z ~ N(0, I)`. The increment is formed first, so a
per-step decay of order dt/T is not lost to rounding. The initial state is drawn from
`N(0, P∞)`. The sampled sequence has **exactly** the continuous-process autocovariance at lags
k·dt, for any dt and V, with no Euler or Tustin error. Its PSD is the aliased continuous PSD.

**Checks.**
* Unit tests against independent closed forms: the OU process (`expm1`, step ratios 10⁻¹⁴…10⁶,
  2×10⁻¹⁴ relative) and the Jordan block (series or closed-form moment integrals, 10⁻⁹…400,
  10⁻¹³ relative per entry).
* Against a Kronecker-LU Lyapunov solution for P∞ (10⁻¹²).
* Required range dt ∈ [10⁻⁵, 1] s × L/V ∈ [10⁻², 10³] s: every configuration constructs, and the
  six stationary σ are independent of V and dt to 10⁻¹².
* One-step increment variances against `−2σ²expm1(−r)` and
  `2σ²[−expm1(−r) + (r/2)e^{−r}]` in the former D1 regime (5 SE).
* All results are in `validation/reports/atmosphere.md`.

Background reference: C. F. Van Loan, *Computing integrals involving the matrix exponential*,
IEEE Trans. Automatic Control 23(3), 1978, treats integrals of this form. **That paper was not
consulted**, because no open full-text copy could be retrieved, so it is not listed in
`SOURCES.md`. Every formula above is derived in `linear.rs` from the integral definition and
checked against independent closed forms.

### Validity domain (checked)
| Quantity | Domain | Reason |
|---|---|---|
| σu, σv, σw | 0 … 1000 m/s (`DRYDEN_SIGMA_MAX`) | about 3 × the sea-level speed of sound (340.3 m/s); not atmospheric turbulence beyond, and keeps outputs finite |
| Lu, Lv, Lw, b | 1 mm … 10 000 km (`DRYDEN_LENGTH_MIN/MAX`) | numerical guard far outside physical values (MIL-F-8785C's smallest is Lw = 10 ft); keeps σp, q, r finite |
| V·dt/L (each L), V·dt/b | 10⁻¹² … 10⁶ (`DRYDEN_STEP_RATIO_MIN/MAX`) | lower: the per-step decay `(V dt/L)·x` stays ≥ 10⁻¹²/ε ≈ 4500 ulp of x; upper: samples 10⁶ L apart are uncorrelated (e^{−10⁶}), and the bound limits the doubling count |

V and dt must be finite and positive (`InvalidInput` otherwise). Domain violations return
`OutOfDomain` with a message that names the quantity and the limits. The required range above
(V·dt/L from 10⁻⁸ to 10²) is well inside.

**Defect D2 (fixed).** The first implementation accepted V, L or dt near 1e±300 and σ = f64::MAX,
and returned `Ok` with NaN or ∞ samples. A test checks every corner of the domain above
(σ ∈ {10⁻³⁰⁰, 1, 1000}; L, b at both limits; step ratios at both limits). Each corner gives
finite samples, and σ equal to the input to 10⁻¹².

### Combining with the 6-DOF state
The gust **velocities** and gust **angular rates** enter the aerodynamics with opposite signs.
With `C_bt` the rotation from turbulence axes to body axes:

```
v_rel  = [u, v, w] − C_bn·w_ned_mean − C_bt·[u_g, v_g, w_g]      air-relative velocity
ω_aero = [p, q, r] + C_bt·[p_g, q_g, r_g]                         rates used by the aero model
```

* The velocity sign follows the project convention `v_rel = v − wind` (`docs/conventions.md`).
* The rate sign follows from MIL-F-8785C §3.7.5. It defines `q_g = ∂w_g/∂x`, `p_g = −∂w_g/∂y`
  and `r_g = −∂v_g/∂x` as angular velocities "equivalent in effect to airplane angular
  velocities".
* Derivation, using the relative flow `[v_g + (ρ·∇)v_g] − [v + ω × ρ]` at a point ρ on the
  airframe:
  - **Pitch, at the nose `(l, 0, 0)`.** The z flow is `(w_g − w) + l(q + q_g)`.
  - **Roll, at the right tip `(0, l, 0)`.** The z flow is `l∂w_g/∂y − pl = −(p + p_g)l`.
  - **Yaw, at the nose.** The y flow is `l∂v_g/∂x − rl = −(r + r_g)l`.

  This derivation is the independent verifier's (`tests/verify_dryden.rs`), and the signs of
  the generated q_g and r_g are confirmed there statistically (+283 SE and −310 SE).
* Only the aerodynamic *effect* uses `ω + ω_g`. The rigid-body kinematics (`q̇ = ½q ⊗ ω`) and
  the moment equations keep the inertial body rates ω.

### Seeding and reproducibility
The generator uses `ChaCha8Rng::seed_from_u64(seed)` and `set_stream(stream)`, where stream is,
for example, a Monte Carlo run index. Draw order per step is: u, p, the w channel, the v channel.
For the same `(seed, stream)` the output is bitwise identical.

### Assumptions and limitations
* σ, L, V and b are constant for the lifetime of a generator. When they change (altitude or
  airspeed), build a new generator. Its state is not carried over, so the output is discontinuous
  in distribution.
* Components are in **turbulence axes**: x along the mean flight path, or along the relative mean
  wind for the low-altitude model; z is down. Rotating them into body or NED axes is the caller's
  job.
* Only the Dryden form is implemented. MIL-F-8785C §3.7.1 prefers the von Kármán form "where
  feasible", so the von Kármán spectra are **not** implemented. Discrete (1 − cos) gusts are not
  implemented either.
* The p, q, r spectra are the specification's low-frequency approximations. §3.7.5 notes that w_g
  is in fact two-dimensional over the span; this is not modelled.
* **MIL-HDBK-1797 was not consulted.** No officially distributed full-text copy was found; only
  change notices were downloadable. All turbulence content is from MIL-F-8785C, which was read
  directly.
* `DrydenTurbulence` is stateful and does not implement `WindField`. The simulation adds its
  samples to the mean wind.

---

## 5. Environmental uncertainty (`uncertainty`)

`EnvironmentUncertainty { delta_t_mean, delta_t_sigma, density_log_sigma }` has
`sample(seed, run_index) -> EnvironmentSample`, which uses ChaCha8 seeded with `seed`, stream
`run_index`, drawing ΔT first and then the density normal.

* `ΔT ~ N(μ_T, σ_T²)` (K), applied through ISA+ΔT.
* Density factor `f_ρ = exp(sZ − s²/2)` with `Z ~ N(0,1)`. This is log-normal with E[f_ρ] = 1 and
  is always positive. `perturbed_atmosphere(Z, sample)` multiplies ρ by f_ρ and recomputes ν. P,
  T and Cs are unchanged, so the perturbed state deliberately does **not** satisfy the perfect-gas
  law: f_ρ represents density uncertainty that ΔT does not explain.
* `EnvironmentSample` has public fields, so `perturbed_atmosphere` validates its input. A factor
  that is ≤ 0 or not finite is `InvalidInput` (defect D4, fixed). A factor so extreme that ρ or
  `ν = μ/ρ` is not a finite positive number, such as a subnormal factor, is `OutOfDomain`.
  ΔT is subject to the ISA+ΔT temperature domain (§1).

No climatological values are asserted. The distribution parameters are user inputs.

---

## Sources
See `SOURCES.md`: [US76], [NIMA-TR8350.2], [MIL-F-8785C].
