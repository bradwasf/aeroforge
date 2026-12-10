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
//!   Dryden form exactly; it is discretised **exactly** for the sample interval `dt`
//!   (`Φ = e^{A dt}`, `Qd = P∞ − Φ P∞ Φᵀ`), so the sampled sequence has exactly the
//!   autocovariance of the continuous process at lags `k·dt` (no Euler/Tustin error).
//! * The initial state is drawn from the stationary distribution, so the output is stationary
//!   from the first sample.
//!
//! Components are expressed in **turbulence axes**: x along the mean flight path (for the
//! MIL-F-8785C low-altitude model, along the relative mean wind), y to the right, z down.
//! Mapping to body or NED axes is the caller's responsibility.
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
    /// Explicit parameters (validated: σ ≥ 0, L > 0, b > 0).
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
        require_non_negative("sigma_u", self.sigma_u)?;
        require_non_negative("sigma_v", self.sigma_v)?;
        require_non_negative("sigma_w", self.sigma_w)?;
        require_positive("length_u", self.length_u)?;
        require_positive("length_v", self.length_v)?;
        require_positive("length_w", self.length_w)?;
        if let Some(b) = self.wingspan {
            require_positive("wingspan", b)?;
        }
        Ok(())
    }

    /// Stationary RMS roll-rate disturbance σp (rad/s), from integrating Φp:
    /// `σp² = 0.8 (σw²/Lw)(π Lw/(4b))^{1/3} · π²/(8b)`. `None` without wing span.
    pub fn sigma_p(&self) -> Option<f64> {
        self.wingspan.map(|b| {
            let k = self.sigma_w * self.sigma_w / self.length_w
                * 0.8
                * (std::f64::consts::PI * self.length_w / (4.0 * b)).cbrt();
            (k * std::f64::consts::PI.powi(2) / (8.0 * b)).sqrt()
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
    phi: Vec<f64>,
    noise: Vec<f64>,
    outputs: Vec<Vec<f64>>,
    p_inf: DMatrix<f64>,
    x: Vec<f64>,
    tmp: Vec<f64>,
    z: Vec<f64>,
}

impl Channel {
    fn new(
        a: DMatrix<f64>,
        b: DMatrix<f64>,
        c: DMatrix<f64>,
        dt: f64,
        rng: &mut ChaCha8Rng,
    ) -> Result<Self> {
        let n = a.nrows();
        let d = discretise(&a, &b, dt)?;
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
            phi: row_major(&d.phi),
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
        for r in 0..n {
            let mut acc = 0.0;
            for k in 0..n {
                acc += self.phi[r * n + k] * self.x[k] + self.noise[r * n + k] * self.z[k];
            }
            self.tmp[r] = acc;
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

    fn output_std(&self, i: usize) -> f64 {
        let c = &self.outputs[i];
        let mut v = 0.0;
        for r in 0..self.n {
            for k in 0..self.n {
                v += c[r] * self.p_inf[(r, k)] * c[k];
            }
        }
        v.max(0.0).sqrt()
    }
}

/// First-order (Dryden longitudinal / roll) channel with variance σ² and time constant T:
/// `dx = −x/T dt + sqrt(2σ²/T) dW`, output x. Its one-sided PSD is `σ² (2T/π)/(1 + (Tω)²)`.
fn first_order(sigma: f64, t: f64) -> (DMatrix<f64>, DMatrix<f64>, DMatrix<f64>) {
    (
        DMatrix::from_element(1, 1, -1.0 / t),
        DMatrix::from_element(1, 1, (2.0 * sigma * sigma / t).sqrt()),
        DMatrix::from_element(1, 1, 1.0),
    )
}

/// Second-order Dryden lateral/vertical channel with optional rate output.
///
/// With `T = L/V`, `a = 1/T`, Jordan states `dx1 = (−a x1 + x2) dt`, `dx2 = −a x2 dt + dW`,
/// output `y = (K/T²)[(1 − √3) x1 + √3 T x2]`, `K = σ √T`. Transfer function
/// `K (1 + √3 T s)/(1 + T s)²`, whose two-sided PSD equals π·Φ_t with
/// `Φ_t(ω) = σ² (T/π)(1 + 3T²ω²)/(1 + T²ω²)²` (one-sided, = Φ(ω/V)/V).
///
/// Rate (if `rate = Some((T_r, sign))`): extra state `dz = (y − z)/T_r dt`, rate output
/// `sign · (y − z)/(V T_r) = sign · (1/V) s/(1 + T_r s) · y`, i.e. `sign·∂y/∂x` low-passed with
/// time constant `T_r`.
fn second_order(
    sigma: f64,
    t: f64,
    v: f64,
    rate: Option<(f64, f64)>,
) -> (DMatrix<f64>, DMatrix<f64>, DMatrix<f64>) {
    let a = 1.0 / t;
    let k = sigma * t.sqrt();
    let s3 = 3f64.sqrt();
    let c1 = k / (t * t) * (1.0 - s3);
    let c2 = k / (t * t) * s3 * t;
    match rate {
        None => (
            DMatrix::from_row_slice(2, 2, &[-a, 1.0, 0.0, -a]),
            DMatrix::from_column_slice(2, 1, &[0.0, 1.0]),
            DMatrix::from_row_slice(1, 2, &[c1, c2]),
        ),
        Some((tr, sign)) => {
            let g = sign / (v * tr);
            (
                DMatrix::from_row_slice(
                    3,
                    3,
                    &[-a, 1.0, 0.0, 0.0, -a, 0.0, c1 / tr, c2 / tr, -1.0 / tr],
                ),
                DMatrix::from_column_slice(3, 1, &[0.0, 1.0, 0.0]),
                DMatrix::from_row_slice(2, 3, &[c1, c2, 0.0, g * c1, g * c2, -g]),
            )
        }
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
        let mut rng = ChaCha8Rng::seed_from_u64(seed);
        rng.set_stream(stream);
        let pi = std::f64::consts::PI;
        let vel = airspeed;
        let (a, b, c) = first_order(params.sigma_u, params.length_u / vel);
        let u = Channel::new(a, b, c, dt, &mut rng)?;
        let p = match params.wingspan {
            Some(span) => {
                let sigma_p = params.sigma_p().unwrap_or(0.0);
                let (a, b, c) = first_order(sigma_p, 4.0 * span / (pi * vel));
                Some(Channel::new(a, b, c, dt, &mut rng)?)
            }
            None => None,
        };
        let rate_w = params.wingspan.map(|span| (4.0 * span / (pi * vel), 1.0));
        let (a, b, c) = second_order(params.sigma_w, params.length_w / vel, vel, rate_w);
        let w = Channel::new(a, b, c, dt, &mut rng)?;
        let rate_v = params.wingspan.map(|span| (3.0 * span / (pi * vel), -1.0));
        let (a, b, c) = second_order(params.sigma_v, params.length_v / vel, vel, rate_v);
        let v = Channel::new(a, b, c, dt, &mut rng)?;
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
