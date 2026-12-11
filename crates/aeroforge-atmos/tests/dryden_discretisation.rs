//! Regression tests for the Dryden discretisation fix (verification defects D1 and D2).
//!
//! References are analytic: the stationary standard deviations are the spatial quantities σ and
//! σp (MIL-F-8785C, closed forms in `turbulence.rs` and checked by the verifier against
//! quadrature of the specification's spectra), which by frozen turbulence and exact
//! discretisation must not depend on V or dt; the one-step increment variances follow from the
//! autocovariances `R_u(τ) = σ² e^{−τ/T}` and `R_w(τ) = σ²(1 − τ/(2T)) e^{−τ/T}` (derived in the
//! module docs and confirmed by the verifier, `tests/verify_dryden.rs`).

use aeroforge_atmos::AtmosError;
use aeroforge_atmos::turbulence::{
    DRYDEN_LENGTH_MAX, DRYDEN_LENGTH_MIN, DRYDEN_SIGMA_MAX, DRYDEN_STEP_RATIO_MAX,
    DRYDEN_STEP_RATIO_MIN, DrydenParams, DrydenTurbulence,
};
use aeroforge_core::units::FT;

fn rel(a: f64, b: f64) -> f64 {
    ((a - b) / b).abs()
}

/// The stationary statistics of the six outputs, as an array.
fn stds(t: &DrydenTurbulence) -> [f64; 6] {
    let s = t.stationary_std();
    let r = s.rates.unwrap();
    [s.velocity.x, s.velocity.y, s.velocity.z, r.x, r.y, r.z]
}

#[test]
fn required_dt_and_time_constant_range_constructs_with_invariant_statistics() {
    // Required domain: dt ∈ [1e-5, 1] s, T = L/V ∈ [1e-2, 1e3] s (dt/T from 1e-8 to 1e2).
    // L = 1750 ft and V = L/T; spans b = 1 m (small UAV) and b = 10 m.
    // Reference: the same parameters at V = 50 m/s, dt = 0.01 s, a configuration that also
    // worked before the fix. Tolerance 1e-12 relative, fixed before running: both sides are
    // computed to a few ε·(number of doublings ≤ 70) by the discretisation (linear.rs), so any
    // V/dt dependence above that is a defect.
    let l = 1750.0 * FT;
    for b in [1.0, 10.0] {
        let p = DrydenParams::new([1.3, 0.9, 1.1], [l, l, l], Some(b)).unwrap();
        let reference = stds(&DrydenTurbulence::new(p, 50.0, 0.01, 1).unwrap());
        assert!(rel(reference[0], 1.3) < 1e-12 && rel(reference[2], 1.1) < 1e-12);
        assert!(rel(reference[3], p.sigma_p().unwrap()) < 1e-12);
        for dt in [1e-5, 1e-4, 1e-3, 1e-2, 0.1, 1.0] {
            for t_l in [1e-2, 1e-1, 1.0, 10.0, 100.0, 1e3] {
                let v = l / t_l;
                let t = DrydenTurbulence::new(p, v, dt, 2)
                    .unwrap_or_else(|e| panic!("b={b} dt={dt} L/V={t_l}: {e}"));
                let got = stds(&t);
                for (k, (g, r)) in got.iter().zip(reference.iter()).enumerate() {
                    assert!(
                        rel(*g, *r) < 1e-12,
                        "b={b} dt={dt} L/V={t_l} output {k}: {g} vs {r}"
                    );
                }
            }
        }
    }
}

/// Mean and batch-means standard error of `f(k)` over `n − 1` consecutive pairs.
fn batch_mean(x: &[[f64; 6]], f: impl Fn(&[f64; 6], &[f64; 6]) -> f64) -> (f64, f64) {
    let nb = 64;
    let len = (x.len() - 1) / nb;
    let means: Vec<f64> = (0..nb)
        .map(|b| {
            (0..len)
                .map(|i| f(&x[b * len + i], &x[b * len + i + 1]))
                .sum::<f64>()
                / len as f64
        })
        .collect();
    let m = means.iter().sum::<f64>() / nb as f64;
    let var = means.iter().map(|a| (a - m).powi(2)).sum::<f64>() / (nb as f64 - 1.0);
    (m, (var / nb as f64).sqrt())
}

#[test]
fn one_step_increment_variance_matches_analytic_value_where_d1_failed() {
    // E[(u_{k+1} − u_k)²] = 2(R_u(0) − R_u(dt)) = −2σ² expm1(−r),
    // E[(w_{k+1} − w_k)²] = 2σ²[1 − (1 − r/2)e^{−r}] = 2σ²[−expm1(−r) + (r/2)e^{−r}], r = dt/T
    // (both written without cancellation). Configurations: the verifier's D1 cases
    // (L = 1750 ft, b = 10 m, V = 12 m/s, dt = 1 ms; b = 1 m, V = 30 m/s, dt = 1 ms), the
    // extreme required ratio dt/T = 1e-8 (L/V = 1e3 s, dt = 1e-5 s) and dt/T = 1e2.
    // N = 2^17 steps; batch means with 64 batches give the SE (increments decorrelate within a
    // few steps for these r). Criterion fixed before running: |est − ref| ≤ 5 SE for each of
    // the 8 checks (family-wise false-alarm probability < 8·5.7e-7).
    let l = 1750.0 * FT;
    let cases = [
        (10.0, 12.0, 1e-3),
        (1.0, 30.0, 1e-3),
        (10.0, l / 1e3, 1e-5),
        (10.0, l / 1e-2, 1.0),
    ];
    for (case, (b, v, dt)) in cases.into_iter().enumerate() {
        let (su, sw) = (1.0, 1.4);
        let p = DrydenParams::new([su, 1.0, sw], [l, l, l], Some(b)).unwrap();
        // A different stream per case keeps the 8 checks statistically independent.
        let mut t = DrydenTurbulence::with_stream(p, v, dt, 11, case as u64).unwrap();
        let x: Vec<[f64; 6]> = (0..1usize << 17)
            .map(|_| {
                let s = t.step();
                let r = s.rates.unwrap();
                [s.velocity.x, s.velocity.y, s.velocity.z, r.x, r.y, r.z]
            })
            .collect();
        let r = v * dt / l;
        let ref_u = -2.0 * su * su * (-r).exp_m1();
        let ref_w = 2.0 * sw * sw * (-(-r).exp_m1() + 0.5 * r * (-r).exp());
        let (eu, se_u) = batch_mean(&x, |a, b| (b[0] - a[0]).powi(2));
        let (ew, se_w) = batch_mean(&x, |a, b| (b[2] - a[2]).powi(2));
        println!(
            "b={b} V={v:.4} dt={dt:e} r={r:.3e}: u {eu:.6e} vs {ref_u:.6e} ({:+.2} SE), \
             w {ew:.6e} vs {ref_w:.6e} ({:+.2} SE)",
            (eu - ref_u) / se_u,
            (ew - ref_w) / se_w
        );
        assert!((eu - ref_u).abs() <= 5.0 * se_u, "u increment, r={r:e}");
        assert!((ew - ref_w).abs() <= 5.0 * se_w, "w increment, r={r:e}");
    }
}

#[test]
fn every_accepted_corner_of_the_domain_gives_finite_correct_output() {
    // D2 regression: Ok ⇒ finite samples and stationary σ equal to the input (1e-12 relative,
    // as above) at the corners of the documented domain.
    let mut checked = 0;
    for sigma in [1e-300, 1.0, DRYDEN_SIGMA_MAX] {
        for l in [DRYDEN_LENGTH_MIN, 1.0, DRYDEN_LENGTH_MAX] {
            for b in [DRYDEN_LENGTH_MIN, 10.0, DRYDEN_LENGTH_MAX] {
                // Admissible spatial steps V·dt: both V·dt/L and V·dt/b inside the ratio range.
                let lo = DRYDEN_STEP_RATIO_MIN * l.max(b);
                let hi = DRYDEN_STEP_RATIO_MAX * l.min(b);
                if lo > hi {
                    continue;
                }
                for step in [lo, (lo * hi).sqrt(), hi] {
                    for dt in [1e-3, 1.0] {
                        let p = DrydenParams::isotropic(sigma, l, Some(b)).unwrap();
                        let mut t =
                            DrydenTurbulence::new(p, step / dt, dt, 5).unwrap_or_else(|e| {
                                panic!("σ={sigma:e} L={l:e} b={b:e} V·dt={step:e}: {e}")
                            });
                        let s = stds(&t);
                        for (k, sk) in s.iter().take(3).enumerate() {
                            assert!(rel(*sk, sigma) < 1e-12, "σ {k}: {sk} vs {sigma:e}");
                        }
                        assert!(rel(s[3], p.sigma_p().unwrap()) < 1e-12);
                        assert!(s.iter().all(|x| x.is_finite() && *x > 0.0));
                        for _ in 0..200 {
                            let o = t.step();
                            assert!(o.velocity.iter().all(|x| x.is_finite()));
                            assert!(o.rates.unwrap().iter().all(|x| x.is_finite()));
                        }
                        checked += 1;
                    }
                }
            }
        }
    }
    println!("domain corners checked: {checked}");
    assert!(checked >= 100);
}

#[test]
fn domain_boundaries_are_inclusive_and_violations_are_out_of_domain() {
    let ok = DrydenParams::isotropic(1.0, 100.0, Some(10.0)).unwrap();
    // V·dt/L at the limits (b = 10 m: V·dt/b = 10× larger, still ≤ 1e6 at the upper L limit
    // only if V·dt ≤ 1e7 — so test the upper limit without wing span).
    let no_b = DrydenParams::isotropic(1.0, 100.0, None).unwrap();
    assert!(DrydenTurbulence::new(no_b, 1.0, 100.0 * DRYDEN_STEP_RATIO_MIN, 0).is_ok());
    assert!(DrydenTurbulence::new(no_b, 1.0, 100.0 * DRYDEN_STEP_RATIO_MAX, 0).is_ok());
    for dt in [
        0.5 * 100.0 * DRYDEN_STEP_RATIO_MIN,
        2.0 * 100.0 * DRYDEN_STEP_RATIO_MAX,
    ] {
        assert!(matches!(
            DrydenTurbulence::new(no_b, 1.0, dt, 0),
            Err(AtmosError::OutOfDomain(_))
        ));
    }
    // V·dt/b > 1e6 with V·dt/L inside.
    let wide = DrydenParams::isotropic(1.0, 1e6, Some(DRYDEN_LENGTH_MIN)).unwrap();
    assert!(matches!(
        DrydenTurbulence::new(wide, 1.0, 2e3, 0),
        Err(AtmosError::OutOfDomain(_))
    ));
    assert!(DrydenTurbulence::new(ok, 50.0, 0.01, 0).is_ok());
    // Parameter limits.
    assert!(DrydenParams::isotropic(DRYDEN_SIGMA_MAX, 100.0, None).is_ok());
    assert!(matches!(
        DrydenParams::isotropic(DRYDEN_SIGMA_MAX * 1.000001, 100.0, None),
        Err(AtmosError::OutOfDomain(_))
    ));
    assert!(DrydenParams::isotropic(1.0, DRYDEN_LENGTH_MIN, Some(DRYDEN_LENGTH_MAX)).is_ok());
    for l in [DRYDEN_LENGTH_MIN * 0.999, DRYDEN_LENGTH_MAX * 1.001] {
        assert!(matches!(
            DrydenParams::isotropic(1.0, l, None),
            Err(AtmosError::OutOfDomain(_))
        ));
        assert!(matches!(
            DrydenParams::isotropic(1.0, 100.0, Some(l)),
            Err(AtmosError::OutOfDomain(_))
        ));
    }
    // Invalid (not merely out-of-domain) inputs keep their InvalidInput classification.
    assert!(matches!(
        DrydenParams::isotropic(-1.0, 100.0, None),
        Err(AtmosError::InvalidInput(_))
    ));
    assert!(matches!(
        DrydenTurbulence::new(ok, f64::NAN, 0.01, 0),
        Err(AtmosError::InvalidInput(_))
    ));
}

#[test]
fn rate_realisations_agree_across_the_stiffness_switch() {
    // The third state of the w (v) channel is ζ when T_q ≥ T_w and e = y − ζ otherwise
    // (turbulence.rs, `second_order`). T_q = 4b/(πV) equals T_w = Lw/V at b* = πLw/4. The
    // stationary statistics are continuous in b, so b*(1 ∓ 1e-12) (one per branch) must agree
    // to 1e-11 relative (1e-12 from the parameter change, plus a few ε·doublings per branch).
    // Same for r: T_r = 3b/(πV) = T_v at b* = πLv/3.
    let (lv, lw) = (200.0, 80.0);
    let pi = std::f64::consts::PI;
    for (b_star, idx) in [(pi * lw / 4.0, 4usize), (pi * lv / 3.0, 5usize)] {
        let get = |b: f64| {
            let p = DrydenParams::new([1.0, 1.0, 1.0], [300.0, lv, lw], Some(b)).unwrap();
            stds(&DrydenTurbulence::new(p, 40.0, 0.01, 1).unwrap())[idx]
        };
        let (lo, hi) = (get(b_star * (1.0 - 1e-12)), get(b_star * (1.0 + 1e-12)));
        assert!(rel(lo, hi) < 1e-11, "output {idx}: {lo} vs {hi}");
    }
}
