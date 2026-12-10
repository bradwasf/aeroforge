//! Seeded sampling of environmental uncertainty: temperature offset and density perturbation.
//!
//! Distributions (user-specified parameters; this crate asserts no climatological values):
//! * temperature offset `ΔT ~ Normal(μ_T, σ_T²)` (K), applied with the ISA+ΔT convention of
//!   [`crate::isa::us1976_delta_t`] (pressure at a given geopotential altitude unchanged);
//! * density factor `f_ρ = exp(s·Z − s²/2)`, `Z ~ Normal(0, 1)`: log-normal with `E[f_ρ] = 1`,
//!   median `exp(−s²/2)`, and `Var[f_ρ] = exp(s²) − 1`. It multiplies the (ΔT-adjusted)
//!   density; dynamic viscosity is unchanged and kinematic viscosity is recomputed as `μ/ρ`.
//!   Pressure, temperature and speed of sound are **not** changed, so the perturbed state no
//!   longer satisfies the perfect-gas law exactly — the density factor represents density
//!   uncertainty not explained by ΔT (a modelling choice, documented in the module docs).
//!
//! Seeding follows the project convention: `ChaCha8Rng::seed_from_u64(seed)` then
//! `set_stream(run_index)`, so the sample for a run depends only on `(seed, run_index)`.
//! Draw order per sample: ΔT first, then the density normal.

use rand::{RngExt, SeedableRng};
use rand_chacha::ChaCha8Rng;
use rand_distr::StandardNormal;
use serde::{Deserialize, Serialize};

use crate::error::{AtmosError, Result, require_finite, require_non_negative, require_positive};
use crate::isa::{AtmosphereState, us1976_delta_t};

/// Parameters of the environmental uncertainty distributions.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
pub struct EnvironmentUncertainty {
    /// Mean temperature offset μ_T, K.
    pub delta_t_mean: f64,
    /// Standard deviation of the temperature offset σ_T, K (≥ 0).
    pub delta_t_sigma: f64,
    /// Log-standard deviation `s` of the density factor, dimensionless (≥ 0).
    pub density_log_sigma: f64,
}

/// One environmental sample.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
pub struct EnvironmentSample {
    /// Temperature offset ΔT, K.
    pub delta_t: f64,
    /// Multiplicative density factor f_ρ (> 0), dimensionless.
    pub density_factor: f64,
}

impl EnvironmentUncertainty {
    /// Validated constructor.
    pub fn new(delta_t_mean: f64, delta_t_sigma: f64, density_log_sigma: f64) -> Result<Self> {
        require_finite("delta_t_mean", delta_t_mean)?;
        require_non_negative("delta_t_sigma", delta_t_sigma)?;
        require_non_negative("density_log_sigma", density_log_sigma)?;
        Ok(Self {
            delta_t_mean,
            delta_t_sigma,
            density_log_sigma,
        })
    }

    /// Deterministic sample for `(seed, run_index)`.
    pub fn sample(&self, seed: u64, run_index: u64) -> EnvironmentSample {
        let mut rng = ChaCha8Rng::seed_from_u64(seed);
        rng.set_stream(run_index);
        let zt: f64 = rng.sample(StandardNormal);
        let zr: f64 = rng.sample(StandardNormal);
        let s = self.density_log_sigma;
        EnvironmentSample {
            delta_t: self.delta_t_mean + self.delta_t_sigma * zt,
            density_factor: (s * zr - 0.5 * s * s).exp(),
        }
    }
}

/// Atmosphere at geometric altitude `h_geometric` (m) under an environmental sample: ISA+ΔT, then
/// density multiplied by `density_factor` and kinematic viscosity recomputed.
///
/// Errors: [`AtmosError::InvalidInput`] unless `density_factor` is finite and > 0 (a density
/// must stay positive; [`EnvironmentSample`] has public fields, so this is checked here rather
/// than relied on from [`EnvironmentUncertainty::sample`], which always yields > 0);
/// [`AtmosError::OutOfDomain`] if the factor is so extreme that ρ or ν = μ/ρ is not a finite
/// positive number (e.g. a subnormal factor); otherwise as [`us1976_delta_t`].
pub fn perturbed_atmosphere(
    h_geometric: f64,
    sample: &EnvironmentSample,
) -> Result<AtmosphereState> {
    require_positive("density_factor", sample.density_factor)?;
    let mut s = us1976_delta_t(h_geometric, sample.delta_t)?;
    s.density *= sample.density_factor;
    s.kinematic_viscosity = s.dynamic_viscosity / s.density;
    if !(s.density.is_finite() && s.density > 0.0 && s.kinematic_viscosity.is_finite()) {
        return Err(AtmosError::OutOfDomain(format!(
            "density factor {} gives a non-representable state (ρ = {:e}, ν = {:e})",
            sample.density_factor, s.density, s.kinematic_viscosity
        )));
    }
    Ok(s)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::isa::us1976;

    #[test]
    fn reproducible_per_seed_and_run() {
        let u = EnvironmentUncertainty::new(2.0, 5.0, 0.03).unwrap();
        assert_eq!(u.sample(7, 3), u.sample(7, 3));
        assert_ne!(u.sample(7, 3), u.sample(7, 4));
        assert_ne!(u.sample(7, 3), u.sample(8, 3));
    }

    #[test]
    fn sample_moments_match_distributions() {
        // n = 20000 runs. ΔT mean: std error σ_T/√n = 5/141.4 = 0.035 K → 5σ = 0.177 K.
        // ΔT variance: rel. std error of s² is √(2/(n−1)) = 0.01 → 5σ = 5 %.
        // Density factor mean: std error √(e^{s²}−1)/√n = 0.0300/141.4 = 2.1e-4 → 5σ = 1.1e-3.
        let u = EnvironmentUncertainty::new(2.0, 5.0, 0.03).unwrap();
        let n = 20_000u64;
        let samples: Vec<_> = (0..n).map(|i| u.sample(42, i)).collect();
        let nf = n as f64;
        let mean_t = samples.iter().map(|s| s.delta_t).sum::<f64>() / nf;
        let var_t = samples
            .iter()
            .map(|s| (s.delta_t - mean_t).powi(2))
            .sum::<f64>()
            / (nf - 1.0);
        let mean_f = samples.iter().map(|s| s.density_factor).sum::<f64>() / nf;
        assert!((mean_t - 2.0).abs() < 0.177, "mean ΔT {mean_t}");
        assert!((var_t / 25.0 - 1.0).abs() < 0.05, "var ΔT {var_t}");
        assert!((mean_f - 1.0).abs() < 1.1e-3, "mean f {mean_f}");
    }

    #[test]
    fn density_factor_domain() {
        // D4 regression: non-positive factors are invalid; factors so extreme that ρ or ν
        // over/underflow are out of domain; the boundary of a representable state is accepted.
        let at = |f: f64| {
            perturbed_atmosphere(
                1000.0,
                &EnvironmentSample {
                    delta_t: 0.0,
                    density_factor: f,
                },
            )
        };
        for f in [0.0, -0.0, -1.0, f64::NAN, f64::INFINITY] {
            assert!(matches!(at(f), Err(AtmosError::InvalidInput(_))), "f={f}");
        }
        for f in [f64::MIN_POSITIVE / 1e10, f64::MAX] {
            assert!(matches!(at(f), Err(AtmosError::OutOfDomain(_))), "f={f}");
        }
        let s = at(1e-200).unwrap();
        assert!(s.density > 0.0 && s.kinematic_viscosity.is_finite());
    }

    #[test]
    fn perturbed_state_applies_factor_and_offset() {
        let sample = EnvironmentSample {
            delta_t: 10.0,
            density_factor: 1.02,
        };
        let p = perturbed_atmosphere(5_000.0, &sample).unwrap();
        let base = us1976_delta_t(5_000.0, 10.0).unwrap();
        assert_eq!(p.pressure, us1976(5_000.0).unwrap().pressure);
        assert!((p.density / base.density - 1.02).abs() < 1e-15);
        assert!((p.kinematic_viscosity * p.density - p.dynamic_viscosity).abs() < 1e-20);
    }
}
