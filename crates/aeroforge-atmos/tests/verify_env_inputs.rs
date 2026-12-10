//! Independent checks of `wind` and `uncertainty`, focused on conventions and adversarial input.
//!
//! * Wind direction: meteorological "from" direction, NED air velocity (reviewer's derivation:
//!   wind from ψ blows toward ψ + π, so v_ned = −U (cos ψ, sin ψ, 0)).
//! * Log profile: MIL-F-8785C §3.7.3.2 (p. 51, idx 50): u_w = u20 ln(h/z0)/ln(20/z0),
//!   z0 = 0.15 ft (Category C), 2.0 ft (other) — read by the reviewer.
//! * Density factor: f = exp(sZ − s²/2), Z ~ N(0,1): E f = 1, median e^{−s²/2},
//!   Var f = e^{s²} − 1 (log-normal moments, reviewer-derived).

use aeroforge_atmos::uncertainty::{
    EnvironmentSample, EnvironmentUncertainty, perturbed_atmosphere,
};
use aeroforge_atmos::us1976;
use aeroforge_atmos::wind::{ConstantWind, LogWind, PowerLawWind, WindField};
use aeroforge_core::Vec3;
use aeroforge_core::units::FT;

#[test]
fn wind_direction_and_profiles() {
    // Tolerance 1e-12 m/s (a few ulp of 10 m/s through sin/cos/ln).
    for deg in [0.0f64, 45.0, 90.0, 180.0, 270.0, 333.0] {
        let psi = deg.to_radians();
        let w = ConstantWind::from_direction(10.0, psi)
            .unwrap()
            .wind_ned(0.0, Vec3::zeros());
        let expect = Vec3::new(-10.0 * psi.cos(), -10.0 * psi.sin(), 0.0);
        assert!((w - expect).norm() < 1e-12, "{deg}");
    }
    for (cat_c, z0_ft) in [(true, 0.15), (false, 2.0)] {
        let lw = LogWind::mil_f_8785c(8.0, cat_c, 0.0, -100.0).unwrap();
        for h_ft in [1.0f64, 20.0, 100.0, 1000.0] {
            // Spec formula is negative for h < z0; the crate documents 0 there (continuation).
            let expect = if h_ft <= z0_ft {
                0.0
            } else {
                8.0 * (h_ft / z0_ft).ln() / (20.0f64 / z0_ft).ln()
            };
            // ground at NED down = −100 m → position z = −100 − h
            let got = -lw.wind_ned(0.0, Vec3::new(0.0, 0.0, -100.0 - h_ft * FT)).x;
            assert!(
                (got - expect).abs() < 1e-12,
                "h={h_ft} ft cat_c={cat_c}: {got} vs {expect}"
            );
        }
    }
    let pw = PowerLawWind::new(6.0, 10.0, 1.0 / 7.0, 0.0, 0.0).unwrap();
    assert!((pw.speed(80.0) - 6.0 * 8f64.powf(1.0 / 7.0)).abs() < 1e-12);
}

#[test]
fn wind_adversarial_inputs() {
    assert!(ConstantWind::from_direction(-1.0, 0.0).is_err());
    assert!(ConstantWind::from_direction(f64::NAN, 0.0).is_err());
    assert!(ConstantWind::from_direction(1.0, f64::INFINITY).is_err());
    assert!(PowerLawWind::new(1.0, 0.0, 0.1, 0.0, 0.0).is_err());
    assert!(PowerLawWind::new(1.0, 10.0, f64::NAN, 0.0, 0.0).is_err());
    assert!(PowerLawWind::new(1.0, 10.0, -0.1, 0.0, 0.0).is_err());
    assert!(LogWind::new(1.0, 0.1, 0.1, 0.0, 0.0).is_err());
    assert!(LogWind::new(1.0, 10.0, 0.0, 0.0, 0.0).is_err());
    assert!(LogWind::new(1.0, 10.0, 0.1, 0.0, f64::NAN).is_err());
    // The trait returns Vec3 (no Result): a NaN position propagates to NaN (IEEE), no panic.
    let lw = LogWind::new(5.0, 10.0, 0.03, 0.0, 0.0).unwrap();
    let w = lw.wind_ned(0.0, Vec3::new(0.0, 0.0, f64::NAN));
    assert!(w.x.is_nan() || w.x == 0.0);
    // Below/at ground and inside z0: zero (documented continuation), never negative speed.
    assert_eq!(lw.speed(0.0), 0.0);
    assert_eq!(lw.speed(0.03), 0.0);
    assert!(lw.speed(0.031) > 0.0);
}

#[test]
fn density_factor_moments_and_reproducibility() {
    // n = 200 000 runs, s = 0.1. Standard errors: mean √((e^{s²}−1)/n) = 2.2e-4;
    // variance (log-normal, 4th central moment from closed form) ≈ √((μ4 − σ⁴)/n);
    // median: 1.2533·σ_f/√n ≈ 2.8e-4 (asymptotic, density at median ≈ normal).
    // Tolerance 5 SE each.
    let s: f64 = 0.1;
    let u = EnvironmentUncertainty::new(-3.0, 4.0, s).unwrap();
    let n = 200_000u64;
    let mut f: Vec<f64> = (0..n).map(|i| u.sample(99, i).density_factor).collect();
    let nf = n as f64;
    let mean = f.iter().sum::<f64>() / nf;
    let var = f.iter().map(|x| (x - mean).powi(2)).sum::<f64>() / (nf - 1.0);
    let w = s * s;
    let var_ref = w.exp() - 1.0;
    // μ4 of log-normal with E=1: e^{6w} − 4e^{3w} + 6e^{w} − 3
    let mu4 = (6.0 * w).exp() - 4.0 * (3.0 * w).exp() + 6.0 * w.exp() - 3.0;
    let se_var = ((mu4 - var_ref * var_ref) / nf).sqrt();
    assert!(
        (mean - 1.0).abs() <= 5.0 * (var_ref / nf).sqrt(),
        "mean {mean}"
    );
    assert!(
        (var - var_ref).abs() <= 5.0 * se_var,
        "var {var} vs {var_ref}"
    );
    f.sort_by(f64::total_cmp);
    let median = f[f.len() / 2];
    assert!(
        (median - (-w / 2.0).exp()).abs() <= 5.0 * 1.2533 * var_ref.sqrt() / nf.sqrt(),
        "median {median}"
    );
    assert!(f[0] > 0.0);
    assert_eq!(u.sample(0, u64::MAX), u.sample(0, u64::MAX));
    assert_eq!(u.sample(u64::MAX, 0), u.sample(u64::MAX, 0));
    // σ = 0 → degenerate distributions
    let d = EnvironmentUncertainty::new(2.5, 0.0, 0.0)
        .unwrap()
        .sample(1, 1);
    assert_eq!((d.delta_t, d.density_factor), (2.5, 1.0));
}

#[test]
fn uncertainty_adversarial_inputs() {
    assert!(EnvironmentUncertainty::new(f64::NAN, 1.0, 0.1).is_err());
    assert!(EnvironmentUncertainty::new(0.0, -1.0, 0.1).is_err());
    assert!(EnvironmentUncertainty::new(0.0, 1.0, f64::INFINITY).is_err());
    let nan = EnvironmentSample {
        delta_t: 0.0,
        density_factor: f64::NAN,
    };
    assert!(perturbed_atmosphere(1000.0, &nan).is_err());
    let cold = EnvironmentSample {
        delta_t: -400.0,
        density_factor: 1.0,
    };
    assert!(perturbed_atmosphere(1000.0, &cold).is_err());
    assert!(
        perturbed_atmosphere(
            f64::NAN,
            &EnvironmentSample {
                delta_t: 0.0,
                density_factor: 1.0
            }
        )
        .is_err()
    );
    let ok = perturbed_atmosphere(
        1000.0,
        &EnvironmentSample {
            delta_t: 0.0,
            density_factor: 1.0,
        },
    )
    .unwrap();
    assert_eq!(ok.density, us1976(1000.0).unwrap().density);
}

#[test]
#[ignore = "defect D4 (low): perturbed_atmosphere accepts density_factor ≤ 0 (EnvironmentSample has \
            pub fields and derives Deserialize) and returns Ok with ρ ≤ 0 and ν = ±inf — see \
            validation/reports/atmosphere-verification.md"]
fn non_positive_density_factor_is_rejected() {
    for f in [0.0, -1.0] {
        let s = EnvironmentSample {
            delta_t: 0.0,
            density_factor: f,
        };
        assert!(
            perturbed_atmosphere(1000.0, &s).is_err(),
            "density_factor {f} accepted"
        );
    }
}
