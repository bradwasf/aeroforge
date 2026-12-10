//! Dryden continuous random turbulence (MIL-F-8785C, 5 Nov 1980, §3.7), with exact
//! discretisation for a given sample interval and airspeed.
//!
//! # Model (MIL-F-8785C §3.7.1.2, §3.7.5)
//! One-sided spatial power spectral densities, Ω in rad/m, `∫₀^∞ Φ dΩ = σ²`:
//! * `Φu(Ω) = σu² (2Lu/π) / (1 + (Lu Ω)²)`
//! * `Φv(Ω) = σv² (Lv/π) (1 + 3(Lv Ω)²) / (1 + (Lv Ω)²)²`
//! * `Φw(Ω) = σw² (Lw/π) (1 + 3(Lw Ω)²) / (1 + (Lw Ω)²)²`
//! * `Φp(Ω) = (σw²/Lw) · 0.8 (π Lw/(4b))^{1/3} / (1 + (4bΩ/π)²)`
//! * `Φq(Ω) = Ω² / (1 + (4bΩ/π)²) · Φw(Ω)`, with `q_g = ∂w_g/∂x`
//! * `Φr(Ω) = Ω² / (1 + (3bΩ/π)²) · Φv(Ω)`, with `r_g = −∂v_g/∂x`
//!
//! u, v, w and p are mutually independent; q is correlated with w and r with v (as stated in
//! §3.7.5). The angular-rate spectra are, in the words of the specification, approximations
//! "precisely at very low frequencies only".
//!
//! # Assumptions of the implementation
//! * Taylor's frozen-turbulence hypothesis: the field is sampled along a straight path at
//!   constant true airspeed `V`, so `Ω = ω/V` and `Φ_t(ω) = Φ(ω/V)/V`, `∂/∂x = (1/V) d/dt`.
//! * Parameters (σ, L, V, b) are constant over the generator's lifetime. When altitude or
//!   airspeed change, construct a new generator (its state is not carried over).
//! * Each channel is realised as a linear Gauss–Markov process whose output PSD equals the
//!   Dryden form exactly. Its states are scaled to unit variance and the output is multiplied
//!   by σ, so the matrices depend only on the dimensionless step ratios `V·dt/L` and `V·dt/b`.
//! * Each channel is discretised **exactly** for the sample interval `dt`: `Φ = e^{A dt}` and
//!   `Qd = ∫₀^dt e^{Aτ}BBᵀe^{Aᵀτ}dτ`, evaluated by a Taylor series on `dt/2ˢ` followed by `s`
//!   doublings, with `Φ − I` carried explicitly (an `expm1` analogue). No step cancels, so the
//!   result is accurate to a few ε for any `dt/T` in the domain (derivation in `linear.rs`).
//!   The sampled sequence therefore has exactly the autocovariance of the continuous process at
//!   lags `k·dt` (no Euler/Tustin error).
//! * The initial state is drawn from the stationary distribution, so the output is stationary
//!   from the first sample.
//!
//! # Validity domain (checked; outside it the constructors return an error)
//! | Quantity | Domain | Reason |
//! |---|---|---|
//! | σu, σv, σw | `0 ≤ σ ≤` [`DRYDEN_SIGMA_MAX`] = 1000 m/s | about three times the sea-level speed of sound (340.3 m/s, [`crate::isa::us1976`] at Z = 0); larger values are not atmospheric turbulence, and the bound keeps every output finite |
//! | Lu, Lv, Lw, b | [`DRYDEN_LENGTH_MIN`] = 1 mm … [`DRYDEN_LENGTH_MAX`] = 10 000 km | numerical guard far outside physical scale lengths and spans (MIL-F-8785C's smallest is Lw = h = 10 ft); keeps σp, q, r finite |
//! | `V·dt/L` (each L), `V·dt/b` | [`DRYDEN_STEP_RATIO_MIN`] = 10⁻¹² … [`DRYDEN_STEP_RATIO_MAX`] = 10⁶ | lower: the per-step decay `(V dt/L)·x` must stay well above the rounding of `x` (10⁻¹²/ε ≈ 4500 ulp); upper: samples 10⁶ scale lengths apart are already uncorrelated (e^{−10⁶}), and the bound limits the doubling count |
//!
//! `V` and `dt` must be finite and positive. For example `dt ∈ [10⁻⁵, 1] s` with
//! `L/V ∈ [10⁻², 10³] s` gives `V·dt/L ∈ [10⁻⁸, 10²]`, well inside the domain. As `V → 0` the
//! frozen-turbulence picture itself loses meaning (the aircraft does not traverse the field);
//! the generator then returns `OutOfDomain` once `V·dt/L < 10⁻¹²`.
//!
//! # Axes and use in a 6-DOF model
//! Components are expressed in **turbulence axes**: x along the mean flight path (for the
//! MIL-F-8785C low-altitude model, along the relative mean wind), y to the right, z down.
//! Mapping to body or NED axes is the caller's responsibility.
//!
//! The velocities and the angular rates enter the aerodynamics with **opposite signs**. With
//! `C_bt` the rotation from turbulence to body axes:
//!
//! ```text
//! v_rel  = [u, v, w] − C_bn·w_ned_mean − C_bt·[u_g, v_g, w_g]      (air-relative velocity)
//! ω_aero = [p, q, r] + C_bt·[p_g, q_g, r_g]                         (rates seen by the aero model)
//! ```
//!
//! The velocity sign is the project convention (`v_rel = v − wind`, `docs/conventions.md`): the
//! gust is an air velocity. The rate sign follows from MIL-F-8785C §3.7.5, which defines
//! `q_g = ∂w_g/∂x`, `p_g = −∂w_g/∂y`, `r_g = −∂v_g/∂x` as angular velocities "equivalent in
//! effect to airplane angular velocities". Derivation (body FRD axes, point `ρ` on the airframe,
//! air-relative velocity `[v_g + (ρ·∇)v_g] − [v + ω × ρ]`):
//! * nose `ρ = (l, 0, 0)` in pitch: the z-component of the relative flow is
//!   `w_g + l ∂w_g/∂x − w + q l`. The gradient term `l·∂w_g/∂x = l·q_g` has the same effect
//!   as an airplane pitch rate `+q_g`, whereas the uniform gust acts like a velocity `−w_g`;
//! * right tip `ρ = (0, l, 0)` in roll: the z-component of the relative flow (uniform parts
//!   aside) is `l ∂w_g/∂y − p l = −(p + p_g) l` with `p_g = −∂w_g/∂y`, i.e. the effect of an
//!   airplane roll rate `p + p_g`;
//! * nose `ρ = (l, 0, 0)` in yaw: the y-component is `l ∂v_g/∂x − r l = −(r + r_g) l` with
//!   `r_g = −∂v_g/∂x`, i.e. an airplane yaw rate `r + r_g`.
//!
//! So the aerodynamic model sees `ω + ω_g` but `v − v_g`. (Derivation by the independent
//! verifier, `tests/verify_dryden.rs`, reproduced here; the signs of the generated `q_g` and
//! `r_g` are confirmed statistically there.) Only the rate *effect* is added: the rigid-body
//! kinematics (`q̇ = ½ q ⊗ ω`) still use the inertial body rates `ω`, never `ω + ω_g`.
//!
//! The medium/high-altitude intensity versus probability-of-exceedance chart (MIL-F-8785C
//! Figure 7) is a graph only; it is **not** encoded — supply σ explicitly
//! ([`DrydenParams::isotropic`]).

use aeroforge_core::Vec3;
use aeroforge_core::units::FT;
use nalgebra::DMatrix;
use rand::RngExt;
use rand::SeedableRng;
use rand_chacha::ChaCha8Rng;
use rand_distr::StandardNormal;
use serde::{Deserialize, Serialize};

use crate::error::{AtmosError, Result, require_finite, require_non_negative, require_positive};
use crate::linear::discretise;

/// Upper limit of the gust intensities σu, σv, σw, m/s (module docs, validity domain).
pub const DRYDEN_SIGMA_MAX: f64 = 1.0e3;
/// Lower limit of the scale lengths and the wing span, m (module docs, validity domain).
pub const DRYDEN_LENGTH_MIN: f64 = 1.0e-3;
/// Upper limit of the scale lengths and the wing span, m (module docs, validity domain).
pub const DRYDEN_LENGTH_MAX: f64 = 1.0e7;
/// Lower limit of the dimensionless step ratios `V·dt/L` and `V·dt/b` (module docs).
pub const DRYDEN_STEP_RATIO_MIN: f64 = 1.0e-12;
/// Upper limit of the dimensionless step ratios `V·dt/L` and `V·dt/b` (module docs).
pub const DRYDEN_STEP_RATIO_MAX: f64 = 1.0e6;

fn require_in(name: &str, x: f64, lo: f64, hi: f64, unit: &str) -> Result<()> {
    if (lo..=hi).contains(&x) {
        Ok(())
    } else {
        Err(AtmosError::OutOfDomain(format!(
            "{name} = {x:e} {unit} is outside the Dryden validity domain [{lo:e}, {hi:e}] {unit}"
        )))
    }
}

/// Dryden scale length for the medium/high-altitude model, `Lu = Lv = Lw = 1750 ft` (in m),
/// MIL-F-8785C §3.7.2.1 (isotropic turbulence above 2000 ft).
pub const MIL_F_8785C_DRYDEN_SCALE_LENGTH_HIGH_ALTITUDE: f64 = 1750.0 * FT;

/// Lower limit of the MIL-F-8785C low-altitude scale-length formula, 10 ft (in m).
pub const LOW_ALTITUDE_H_MIN: f64 = 10.0 * FT;
/// Upper limit of the MIL-F-8785C low-altitude formulas, 1000 ft (in m).
pub const LOW_ALTITUDE_H_MAX: f64 = 1000.0 * FT;

/// Dryden model parameters. Intensities σ in m/s, scale lengths L in m, wing span `b` in m.
/// When `wingspan` is `None`, angular-rate components (p, q, r) are not generated.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
pub struct DrydenParams {
    /// RMS longitudinal intensity σu, m/s.
    pub sigma_u: f64,
    /// RMS lateral intensity σv, m/s.
    pub sigma_v: f64,
    /// RMS vertical intensity σw, m/s.
    pub sigma_w: f64,
    /// Longitudinal scale length Lu, m.
    pub length_u: f64,
    /// Lateral scale length Lv, m.
    pub length_v: f64,
    /// Vertical scale length Lw, m.
    pub length_w: f64,
    /// Wing span b, m (enables p, q, r).
    pub wingspan: Option<f64>,
}

impl DrydenParams {
    /// Explicit parameters, validated against the module's validity domain:
    /// `0 ≤ σ ≤ DRYDEN_SIGMA_MAX`, `DRYDEN_LENGTH_MIN ≤ L, b ≤ DRYDEN_LENGTH_MAX`.
    pub fn new(sigma: [f64; 3], length: [f64; 3], wingspan: Option<f64>) -> Result<Self> {
        let p = Self {
            sigma_u: sigma[0],
            sigma_v: sigma[1],
            sigma_w: sigma[2],
            length_u: length[0],
            length_v: length[1],
            length_w: length[2],
            wingspan,
        };
        p.validate()?;
        Ok(p)
    }

    /// Isotropic turbulence (MIL-F-8785C §3.7.2: σu = σv = σw, Lu = Lv = Lw), e.g. with
    /// `length = MIL_F_8785C_DRYDEN_SCALE_LENGTH_HIGH_ALTITUDE` above ~2000 ft.
    pub fn isotropic(sigma: f64, length: f64, wingspan: Option<f64>) -> Result<Self> {
        Self::new([sigma; 3], [length; 3], wingspan)
    }

    /// MIL-F-8785C low-altitude model (§3.7.3.4, Figures 10 and 11), valid for
    /// `10 ft ≤ h_agl ≤ 1000 ft`, with `u20` the mean wind speed at 20 ft (m/s):
    /// * `σw = 0.1 u20`, `σu = σv = σw / (0.177 + 0.000823 h)^0.4`
    /// * `Lu = Lv = h / (0.177 + 0.000823 h)^1.2`, `Lw = h` (h and L in ft in the formulas)
    ///
    /// `Lw = h` is the straight line labelled Lw in Figure 10 (the figure gives no formula
    /// for it). Outside the height range returns [`AtmosError::OutOfDomain`]; use
    /// [`DrydenParams::isotropic`] with user-specified σ and L there.
    pub fn mil_f_8785c_low_altitude(h_agl: f64, u20: f64, wingspan: Option<f64>) -> Result<Self> {
        require_finite("h_agl", h_agl)?;
        require_non_negative("u20", u20)?;
        if !(LOW_ALTITUDE_H_MIN..=LOW_ALTITUDE_H_MAX).contains(&h_agl) {
            return Err(AtmosError::OutOfDomain(format!(
                "MIL-F-8785C low-altitude Dryden model valid for 10..1000 ft AGL, got {} ft",
                h_agl / FT
            )));
        }
        let h_ft = h_agl / FT;
        let base = 0.177 + 0.000823 * h_ft;
        let sigma_w = 0.1 * u20;
        let sigma_uv = sigma_w / base.powf(0.4);
        let l_uv = h_ft / base.powf(1.2) * FT;
        Self::new([sigma_uv, sigma_uv, sigma_w], [l_uv, l_uv, h_agl], wingspan)
    }

    fn validate(&self) -> Result<()> {
        for (name, sigma) in [
            ("sigma_u", self.sigma_u),
            ("sigma_v", self.sigma_v),
            ("sigma_w", self.sigma_w),
        ] {
            require_non_negative(name, sigma)?;
            require_in(name, sigma, 0.0, DRYDEN_SIGMA_MAX, "m/s")?;
        }
        let lengths = [
            ("length_u", Some(self.length_u)),
            ("length_v", Some(self.length_v)),
            ("length_w", Some(self.length_w)),
            ("wingspan", self.wingspan),
        ];
        for (name, length) in lengths {
            if let Some(l) = length {
                require_positive(name, l)?;
                require_in(name, l, DRYDEN_LENGTH_MIN, DRYDEN_LENGTH_MAX, "m")?;
            }
        }
        Ok(())
    }

    /// Stationary RMS roll-rate disturbance σp (rad/s), from integrating Φp:
    /// `σp² = 0.8 (σw²/Lw)(π Lw/(4b))^{1/3} · π²/(8b)`. `None` without wing span.
    pub fn sigma_p(&self) -> Option<f64> {
        let pi = std::f64::consts::PI;
        self.wingspan.map(|b| {
            let k = 0.8 / self.length_w * (pi * self.length_w / (4.0 * b)).cbrt();
            self.sigma_w * (k * pi * pi / (8.0 * b)).sqrt()
        })
    }
}

/// One turbulence sample in turbulence axes.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
pub struct DrydenSample {
    /// Gust velocity `[u_g, v_g, w_g]`, m/s.
    pub velocity: Vec3,
    /// Gust angular velocity `[p_g, q_g, r_g]`, rad/s (`None` if no wing span was given).
    pub rates: Option<Vec3>,
}

/// One independent linear Gauss–Markov channel with dense small matrices.
#[derive(Debug, Clone)]
struct Channel {
    n: usize,
    /// `Φ − I`, row-major.
    phi_minus_i: Vec<f64>,
    noise: Vec<f64>,
    outputs: Vec<Vec<f64>>,
    p_inf: DMatrix<f64>,
    x: Vec<f64>,
    tmp: Vec<f64>,
    z: Vec<f64>,
}

impl Channel {
    /// `a_dt = A·dt`, `q_dt = B Bᵀ·dt` (dimensionless / unit-variance), `c` the output rows.
    fn new(
        a_dt: DMatrix<f64>,
        q_dt: DMatrix<f64>,
        c: DMatrix<f64>,
        rng: &mut ChaCha8Rng,
    ) -> Result<Self> {
        let n = a_dt.nrows();
        let d = discretise(&a_dt, &q_dt)?;
        let row_major = |m: &DMatrix<f64>| -> Vec<f64> {
            (0..n)
                .flat_map(|r| (0..n).map(move |col| (r, col)))
                .map(|(r, col)| m[(r, col)])
                .collect()
        };
        let outputs = (0..c.nrows())
            .map(|r| (0..n).map(|col| c[(r, col)]).collect())
            .collect();
        let mut ch = Self {
            n,
            phi_minus_i: row_major(&d.phi_minus_i),
            noise: row_major(&d.noise_sqrt),
            outputs,
            p_inf: d.p_inf.clone(),
            x: vec![0.0; n],
            tmp: vec![0.0; n],
            z: vec![0.0; n],
        };
        // Stationary initial state x0 = sqrt(P∞) z.
        let s0 = row_major(&d.p_inf_sqrt);
        for zi in ch.z.iter_mut() {
            *zi = rng.sample(StandardNormal);
        }
        for r in 0..n {
            ch.x[r] = (0..n).map(|k| s0[r * n + k] * ch.z[k]).sum();
        }
        Ok(ch)
    }

    fn step(&mut self, rng: &mut ChaCha8Rng) {
        let n = self.n;
        for zi in self.z.iter_mut() {
            *zi = rng.sample(StandardNormal);
        }
        // x ← x + (Φ − I) x + Qd^{1/2} z: the increment is formed first so that a small decay
        // (‖Φ − I‖ ≈ dt/T ≪ 1) is not lost to rounding.
        for r in 0..n {
            let mut dx = 0.0;
            for k in 0..n {
                dx += self.phi_minus_i[r * n + k] * self.x[k] + self.noise[r * n + k] * self.z[k];
            }
            self.tmp[r] = self.x[r] + dx;
        }
        std::mem::swap(&mut self.x, &mut self.tmp);
    }

    fn output(&self, i: usize) -> f64 {
        self.outputs[i]
            .iter()
            .zip(&self.x)
            .map(|(c, x)| c * x)
            .sum()
    }

    /// `√(cᵀ P∞ c)`, evaluated as `m·√(ĉᵀ P∞ ĉ)` with `m = max|cᵢ|`, `ĉ = c/m`, so that tiny or
    /// large output gains (e.g. σ = 10⁻³⁰⁰) do not underflow or overflow in `c²`.
    fn output_std(&self, i: usize) -> f64 {
        let c = &self.outputs[i];
        let m = c.iter().fold(0.0f64, |acc, x| acc.max(x.abs()));
        if m == 0.0 {
            return 0.0;
        }
        let mut v = 0.0;
        for r in 0..self.n {
            for k in 0..self.n {
                v += (c[r] / m) * self.p_inf[(r, k)] * (c[k] / m);
            }
        }
        m * v.max(0.0).sqrt()
    }
}

/// First-order (Dryden longitudinal / roll) channel with variance σ² and time constant T, in
/// unit-variance form: `dx = −x/T dt + √(2/T) dW`, output `σ x`. Its one-sided PSD is
/// `σ² (2T/π)/(1 + (Tω)²)`. Arguments: `r = dt/T`. Returns `(A·dt, BBᵀ·dt, C)`.
fn first_order(sigma: f64, r: f64) -> (DMatrix<f64>, DMatrix<f64>, DMatrix<f64>) {
    (
        DMatrix::from_element(1, 1, -r),
        DMatrix::from_element(1, 1, 2.0 * r),
        DMatrix::from_element(1, 1, sigma),
    )
}

/// Second-order Dryden lateral/vertical channel with optional rate output, in scaled
/// (unit-σ) states. Returns `(A·dt, BBᵀ·dt, C)`; arguments `r = dt/T`, `T = L/V`.
///
/// Derivation. The transfer function `H(s) = K (1 + √3 T s)/(1 + T s)²`, `K = σ√T`, has
/// `|H(iω)|² = π Φ_t(ω)` with `Φ_t(ω) = σ² (T/π)(1 + 3T²ω²)/(1 + T²ω²)²` (one-sided,
/// `= Φ(ω/V)/V`). With the partial fractions `1 + √3Ts = √3T(s + 1/T) + (1 − √3)` it is realised
/// by the Jordan pair `dx₁ = (−x₁/T + x₂)dt`, `dx₂ = −x₂/T dt + dW`,
/// `y = (K/T²)[(1 − √3)x₁ + √3 T x₂]`, whose stationary covariance is
/// `[[T³/4, T²/4], [T²/4, T/2]]`. The scaled states `z₁ = σx₁/T^{3/2}`, `z₂ = σx₂/T^{1/2}`
/// (here with σ = 1; σ multiplies the output) give
///
/// ```text
/// dz₁ = (−z₁ + z₂)/T dt,   dz₂ = −z₂/T dt + T^{−1/2} dW,   y = (1 − √3) z₁ + √3 z₂,
/// P∞ = [[1/4, 1/4], [1/4, 1/2]],   Var y = (4 − 2√3)/4 + (2√3 − 6)/4 + 6/4 = 1.
/// ```
///
/// Rate (if `rate = Some((r_r, gain))`, `r_r = dt/T_r`, `gain = sign/(V T_r)`): the
/// specification's `sign·(1/V)·s/(1 + T_r s)·y` is realised with one extra state built on
/// `ζ = y/(1 + T_r s)` (`dζ = (y − ζ)/T_r dt`), since `sign·(1/V)·dζ/dt = gain·(y − ζ)`. Which
/// third state is carried depends on the stiffness ratio, so that neither the rate output nor
/// the discretisation cancels:
///
/// * `T_r ≥ T` (`r_r ≤ r`): the state is `ζ` itself, and `rate = gain·(y − ζ)`.
///   `ζ` is the slow mode and receives no direct noise, so rounding in the fast `z` block does
///   not leak into it; `y − ζ` keeps a large fraction of `Var y` (most of `y`'s power is at
///   `ω ≳ 1/T ≥ 1/T_r`), so forming the difference loses little precision.
///
///   ```text
///   dζ = ((1 − √3) z₁ + √3 z₂ − ζ)/T_r dt,   BBᵀ·dt = r·[[0, 0, 0], [0, 1, 0], [0, 0, 0]]
///   ```
///
/// * `T_r < T`: the state is `e = y − ζ`, and `rate = gain·e`. Here `ζ ≈ y` and `y − ζ` would
///   cancel; `e` is small and fast and is carried directly. With
///   `dy = (1 − √3)dz₁ + √3 dz₂`:
///
///   ```text
///   de = [((√3 − 1) z₁ + (1 − 2√3) z₂)/T − e/T_r] dt + √3 T^{−1/2} dW,
///   BBᵀ·dt = r·[[0, 0, 0], [0, 1, √3], [0, √3, 3]]
///   ```
///
///   (In the other regime `e` would be a slow state carrying the fast `z` noise, and rounding of
///   that noise accumulates in the slow direction: a 60-digit re-computation showed a
///   7.8·10⁻⁶ relative error in `Var e` at `T_r/T = 10¹⁰`, against 8·10⁻¹⁶ with `ζ`.)
fn second_order(
    sigma: f64,
    r: f64,
    rate: Option<(f64, f64)>,
) -> (DMatrix<f64>, DMatrix<f64>, DMatrix<f64>) {
    let s3 = 3f64.sqrt();
    let (c1, c2) = (sigma * (1.0 - s3), sigma * s3);
    match rate {
        None => (
            DMatrix::from_row_slice(2, 2, &[-r, r, 0.0, -r]),
            DMatrix::from_row_slice(2, 2, &[0.0, 0.0, 0.0, r]),
            DMatrix::from_row_slice(1, 2, &[c1, c2]),
        ),
        Some((r_r, gain)) if r_r <= r => (
            DMatrix::from_row_slice(
                3,
                3,
                &[-r, r, 0.0, 0.0, -r, 0.0, (1.0 - s3) * r_r, s3 * r_r, -r_r],
            ),
            DMatrix::from_row_slice(3, 3, &[0.0, 0.0, 0.0, 0.0, r, 0.0, 0.0, 0.0, 0.0]),
            DMatrix::from_row_slice(2, 3, &[c1, c2, 0.0, gain * c1, gain * c2, -sigma * gain]),
        ),
        Some((r_r, gain)) => (
            DMatrix::from_row_slice(
                3,
                3,
                &[
                    -r,
                    r,
                    0.0,
                    0.0,
                    -r,
                    0.0,
                    (s3 - 1.0) * r,
                    (1.0 - 2.0 * s3) * r,
                    -r_r,
                ],
            ),
            DMatrix::from_row_slice(3, 3, &[0.0, 0.0, 0.0, 0.0, r, s3 * r, 0.0, s3 * r, 3.0 * r]),
            DMatrix::from_row_slice(2, 3, &[c1, c2, 0.0, 0.0, 0.0, sigma * gain]),
        ),
    }
}

/// Seeded Dryden turbulence generator with exact discretisation.
#[derive(Debug, Clone)]
pub struct DrydenTurbulence {
    params: DrydenParams,
    airspeed: f64,
    dt: f64,
    steps: u64,
    rng: ChaCha8Rng,
    u: Channel,
    p: Option<Channel>,
    w: Channel,
    v: Channel,
}

impl DrydenTurbulence {
    /// Generator for true airspeed `airspeed` (m/s, > 0) and sample interval `dt` (s, > 0), seeded
    /// with `seed` on ChaCha8 stream 0.
    ///
    /// Errors: [`AtmosError::InvalidInput`] for non-finite or non-positive `airspeed`/`dt` or
    /// invalid parameters; [`AtmosError::OutOfDomain`] when a parameter or a step ratio
    /// `V·dt/L`, `V·dt/b` is outside the validity domain in the module docs.
    pub fn new(params: DrydenParams, airspeed: f64, dt: f64, seed: u64) -> Result<Self> {
        Self::with_stream(params, airspeed, dt, seed, 0)
    }

    /// As [`DrydenTurbulence::new`] with an explicit ChaCha8 stream (e.g. a Monte Carlo run index),
    /// per the project randomness convention (`set_stream`).
    pub fn with_stream(
        params: DrydenParams,
        airspeed: f64,
        dt: f64,
        seed: u64,
        stream: u64,
    ) -> Result<Self> {
        params.validate()?;
        require_positive("airspeed", airspeed)?;
        require_positive("dt", dt)?;
        // Dimensionless spatial step per length; every matrix below depends only on these.
        let step = airspeed * dt;
        let ratio = |name: &str, length: f64| -> Result<f64> {
            let r = step / length;
            if (DRYDEN_STEP_RATIO_MIN..=DRYDEN_STEP_RATIO_MAX).contains(&r) {
                Ok(r)
            } else {
                Err(AtmosError::OutOfDomain(format!(
                    "step ratio V·dt/{name} = {r:e} (V = {airspeed:e} m/s, dt = {dt:e} s) is \
                     outside the Dryden validity domain [{DRYDEN_STEP_RATIO_MIN:e}, \
                     {DRYDEN_STEP_RATIO_MAX:e}]"
                )))
            }
        };
        let r_u = ratio("Lu", params.length_u)?;
        let r_v = ratio("Lv", params.length_v)?;
        let r_w = ratio("Lw", params.length_w)?;
        let r_b = params.wingspan.map(|b| ratio("b", b)).transpose()?;
        let mut rng = ChaCha8Rng::seed_from_u64(seed);
        rng.set_stream(stream);
        let pi = std::f64::consts::PI;
        let (a, q, c) = first_order(params.sigma_u, r_u);
        let u = Channel::new(a, q, c, &mut rng)?;
        // Rate filters: T_p = T_q = 4b/(πV), T_r = 3b/(πV), so dt/T = (π/4)·V dt/b, (π/3)·V dt/b,
        // and the rate gains sign/(V T) are +π/(4b) (q) and −π/(3b) (r).
        let p = match (params.wingspan, r_b) {
            (Some(_), Some(rb)) => {
                let sigma_p = params.sigma_p().unwrap_or(0.0);
                let (a, q, c) = first_order(sigma_p, pi / 4.0 * rb);
                Some(Channel::new(a, q, c, &mut rng)?)
            }
            _ => None,
        };
        let rate_w = params
            .wingspan
            .zip(r_b)
            .map(|(span, rb)| (pi / 4.0 * rb, pi / (4.0 * span)));
        let (a, q, c) = second_order(params.sigma_w, r_w, rate_w);
        let w = Channel::new(a, q, c, &mut rng)?;
        let rate_v = params
            .wingspan
            .zip(r_b)
            .map(|(span, rb)| (pi / 3.0 * rb, -pi / (3.0 * span)));
        let (a, q, c) = second_order(params.sigma_v, r_v, rate_v);
        let v = Channel::new(a, q, c, &mut rng)?;
        Ok(Self {
            params,
            airspeed,
            dt,
            steps: 0,
            rng,
            u,
            p,
            w,
            v,
        })
    }

    /// Model parameters.
    pub fn params(&self) -> &DrydenParams {
        &self.params
    }

    /// True airspeed used for the frozen-turbulence mapping, m/s.
    pub fn airspeed(&self) -> f64 {
        self.airspeed
    }

    /// Sample interval, s.
    pub fn dt(&self) -> f64 {
        self.dt
    }

    /// Time of the current sample, s (`steps · dt`).
    pub fn time(&self) -> f64 {
        self.steps as f64 * self.dt
    }

    /// Current sample (at [`DrydenTurbulence::time`]).
    pub fn current(&self) -> DrydenSample {
        let velocity = Vec3::new(self.u.output(0), self.v.output(0), self.w.output(0));
        let rates = self
            .p
            .as_ref()
            .map(|p| Vec3::new(p.output(0), self.w.output(1), self.v.output(1)));
        DrydenSample { velocity, rates }
    }

    /// Advances one sample interval and returns the new sample. Random draws per step, in order:
    /// u (1), p (1, if rates), w channel (2 or 3), v channel (2 or 3).
    pub fn step(&mut self) -> DrydenSample {
        self.u.step(&mut self.rng);
        if let Some(p) = self.p.as_mut() {
            p.step(&mut self.rng);
        }
        self.w.step(&mut self.rng);
        self.v.step(&mut self.rng);
        self.steps += 1;
        self.current()
    }

    /// Stationary standard deviations of every output implied by the discretised model
    /// (equal to the continuous-process values: exact discretisation preserves P∞).
    pub fn stationary_std(&self) -> DrydenSample {
        let velocity = Vec3::new(
            self.u.output_std(0),
            self.v.output_std(0),
            self.w.output_std(0),
        );
        let rates = self
            .p
            .as_ref()
            .map(|p| Vec3::new(p.output_std(0), self.w.output_std(1), self.v.output_std(1)));
        DrydenSample { velocity, rates }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn low_altitude_parameters_follow_mil_f_8785c_formulas() {
        // At h = 1000 ft: base = 0.177 + 0.823 = 1 → Lu = Lv = Lw = 1000 ft, σu = σv = σw
        // (continuity with the vertical segments of Figures 10/11). Exact up to rounding.
        let p = DrydenParams::mil_f_8785c_low_altitude(1000.0 * FT, 10.0, None).unwrap();
        assert!((p.length_u - 1000.0 * FT).abs() < 1e-9);
        assert!((p.length_w - 1000.0 * FT).abs() < 1e-9);
        assert!((p.sigma_w - 1.0).abs() < 1e-15);
        assert!((p.sigma_u - 1.0).abs() < 1e-12);
        // At h = 100 ft, evaluate the formulas independently in ft.
        let p = DrydenParams::mil_f_8785c_low_altitude(100.0 * FT, 10.0, None).unwrap();
        let base: f64 = 0.177 + 0.0823;
        assert!((p.length_u / FT - 100.0 / base.powf(1.2)).abs() < 1e-9);
        assert!((p.sigma_u - 1.0 / base.powf(0.4)).abs() < 1e-12);
        assert!(DrydenParams::mil_f_8785c_low_altitude(5.0 * FT, 10.0, None).is_err());
        assert!(DrydenParams::mil_f_8785c_low_altitude(1500.0 * FT, 10.0, None).is_err());
    }

    #[test]
    fn stationary_std_equals_sigma() {
        // Exact discretisation preserves the stationary covariance; output variance of the
        // u (σ²), v and w (σ², derived in docs) channels is σ². Tolerance 1e-10 relative
        // (Lyapunov solve by LU on a 9x9 system).
        let params = DrydenParams::new([1.5, 2.0, 0.7], [300.0, 150.0, 60.0], Some(12.0)).unwrap();
        let t = DrydenTurbulence::new(params, 60.0, 0.02, 1).unwrap();
        let s = t.stationary_std();
        assert!((s.velocity.x - 1.5).abs() < 1e-10 * 1.5);
        assert!((s.velocity.y - 2.0).abs() < 1e-10 * 2.0);
        assert!((s.velocity.z - 0.7).abs() < 1e-10 * 0.7);
        let sp = params.sigma_p().unwrap();
        assert!((s.rates.unwrap().x - sp).abs() < 1e-10 * sp);
    }

    #[test]
    fn invalid_inputs_are_rejected() {
        let p = DrydenParams::isotropic(1.0, 500.0, None).unwrap();
        assert!(DrydenTurbulence::new(p, 0.0, 0.01, 0).is_err());
        assert!(DrydenTurbulence::new(p, 50.0, -0.01, 0).is_err());
        assert!(DrydenParams::isotropic(-1.0, 500.0, None).is_err());
        assert!(DrydenParams::isotropic(1.0, 0.0, None).is_err());
        assert!(DrydenParams::isotropic(1.0, 10.0, Some(0.0)).is_err());
    }

    #[test]
    fn zero_intensity_gives_zero_output() {
        let p = DrydenParams::isotropic(0.0, 500.0, Some(10.0)).unwrap();
        let mut t = DrydenTurbulence::new(p, 50.0, 0.01, 3).unwrap();
        for _ in 0..10 {
            let s = t.step();
            assert_eq!(s.velocity, Vec3::zeros());
            assert_eq!(s.rates.unwrap(), Vec3::zeros());
        }
    }
}
