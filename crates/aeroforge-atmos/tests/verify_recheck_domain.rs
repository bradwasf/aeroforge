//! Re-check of the D2, D4 and D5 fixes and of the ISA+ΔT temperature domain. Verifier's tests.
//!
//! Expectations (fixed before running; `validation/reports/atmosphere-verification.md`,
//! "Re-check of fixes", E6/E7):
//! * D2: every corner of the documented Dryden domain constructs, gives finite samples and
//!   `stationary_std` equal to σ, σp and to σ·(the σ = 1 value) for q and r (1e-12 relative).
//!   The value just outside each bound (the next f64) returns `OutOfDomain`.
//! * D4: f_ρ ≤ 0, NaN or ±∞ returns `Err`; a factor that would make ρ or ν non-finite is `Err`.
//! * D5: T = 500 K is accepted and the next f64 above it is `OutOfDomain`, at every altitude.

use aeroforge_atmos::isa::{self, TEMPERATURE_MAX};
use aeroforge_atmos::turbulence::{
    DRYDEN_LENGTH_MAX, DRYDEN_LENGTH_MIN, DRYDEN_SIGMA_MAX, DRYDEN_STEP_RATIO_MAX,
    DRYDEN_STEP_RATIO_MIN, DrydenParams, DrydenTurbulence,
};
use aeroforge_atmos::uncertainty::{EnvironmentSample, perturbed_atmosphere};
use aeroforge_atmos::{AtmosError, us1976, us1976_delta_t};

fn next_up(x: f64) -> f64 {
    f64::from_bits(x.to_bits() + 1)
}
fn next_down(x: f64) -> f64 {
    f64::from_bits(x.to_bits() - 1)
}

fn six(s: aeroforge_atmos::turbulence::DrydenSample) -> [f64; 6] {
    let r = s.rates.unwrap();
    [s.velocity.x, s.velocity.y, s.velocity.z, r.x, r.y, r.z]
}

fn ood<T>(r: aeroforge_atmos::Result<T>) -> bool {
    matches!(r, Err(AtmosError::OutOfDomain(_)))
}

/// Constructs, steps 200 times with finite output and returns the stationary std.
fn run_ok(params: DrydenParams, v: f64, dt: f64, tag: &str) -> [f64; 6] {
    let mut t = DrydenTurbulence::new(params, v, dt, 9).unwrap_or_else(|e| panic!("{tag}: {e}"));
    for _ in 0..200 {
        let s = six(t.step());
        assert!(s.iter().all(|x| x.is_finite()), "{tag}: {s:?}");
    }
    six(t.stationary_std())
}

#[test]
fn dryden_domain_corners_are_finite_and_correct() {
    // Corners: σ ∈ {1e-300, 1, σmax} (σ = 0 gives exactly zero; smaller σ: subnormal probe below); L, b ∈ {Lmin, Lmax} (all four L/b pairs);
    // V·dt at the smallest and largest admissible values for that pair and at their geometric
    // mean. References: σ for u, v, w (input), σp closed form (`sigma_p`, verified against the
    // spec integral by the original verifier), q and r: σ × the σ = 1 value at the mid V·dt
    // (linearity in σ, and V·dt invariance of the exact discretisation).
    let mut n = 0;
    for l in [DRYDEN_LENGTH_MIN, DRYDEN_LENGTH_MAX] {
        for b in [DRYDEN_LENGTH_MIN, DRYDEN_LENGTH_MAX] {
            // admissible V·dt: both ratios V·dt/L and V·dt/b in [min, max]
            let lo = (DRYDEN_STEP_RATIO_MIN * l).max(DRYDEN_STEP_RATIO_MIN * b) * (1.0 + 1e-15);
            let hi = (DRYDEN_STEP_RATIO_MAX * l).min(DRYDEN_STEP_RATIO_MAX * b) * (1.0 - 1e-15);
            let mid = (lo * hi).sqrt();
            let unit = DrydenParams::isotropic(1.0, l, Some(b)).unwrap();
            let unit_std = run_ok(unit, mid, 1.0, "unit");
            for sigma in [1e-300, 1.0, DRYDEN_SIGMA_MAX] {
                let p = DrydenParams::isotropic(sigma, l, Some(b)).unwrap();
                for (step, dt) in [(lo, 1.0), (mid, 1e-3), (hi, 1.0)] {
                    let tag = format!("σ={sigma:e} L={l:e} b={b:e} V·dt={step:e}");
                    let got = run_ok(p, step / dt, dt, &tag);
                    let sp = p.sigma_p().unwrap();
                    let refs = [
                        sigma,
                        sigma,
                        sigma,
                        sp,
                        sigma * unit_std[4],
                        sigma * unit_std[5],
                    ];
                    for k in 0..6 {
                        assert!(
                            ((got[k] - refs[k]) / refs[k]).abs() <= 1e-12,
                            "{tag} output {k}: {} vs {}",
                            got[k],
                            refs[k]
                        );
                    }
                    n += 1;
                }
            }
        }
    }
    println!("{n} corner configurations pass");
}

#[test]
fn dryden_values_just_outside_each_bound_are_out_of_domain() {
    let l = 100.0;
    assert!(DrydenParams::isotropic(DRYDEN_SIGMA_MAX, l, None).is_ok());
    assert!(ood(DrydenParams::isotropic(
        next_up(DRYDEN_SIGMA_MAX),
        l,
        None
    )));
    assert!(DrydenParams::isotropic(0.0, l, None).is_ok());
    assert!(matches!(
        DrydenParams::isotropic(-f64::MIN_POSITIVE, l, None),
        Err(AtmosError::InvalidInput(_))
    ));
    for bound_ok in [DRYDEN_LENGTH_MIN, DRYDEN_LENGTH_MAX] {
        assert!(DrydenParams::isotropic(1.0, bound_ok, Some(bound_ok)).is_ok());
    }
    assert!(ood(DrydenParams::isotropic(
        1.0,
        next_down(DRYDEN_LENGTH_MIN),
        None
    )));
    assert!(ood(DrydenParams::isotropic(
        1.0,
        next_up(DRYDEN_LENGTH_MAX),
        None
    )));
    assert!(ood(DrydenParams::isotropic(
        1.0,
        l,
        Some(next_down(DRYDEN_LENGTH_MIN))
    )));
    assert!(ood(DrydenParams::isotropic(
        1.0,
        l,
        Some(next_up(DRYDEN_LENGTH_MAX))
    )));
    // Struct literal (public fields) bypassing `new`: the generator re-validates.
    let raw = DrydenParams {
        sigma_u: 1.0,
        sigma_v: 1.0,
        sigma_w: next_up(DRYDEN_SIGMA_MAX),
        length_u: l,
        length_v: l,
        length_w: l,
        wingspan: None,
    };
    assert!(ood(DrydenTurbulence::new(raw, 50.0, 0.01, 0)));
    // Step ratio: with L = 100 and dt = 1, V = ratio·L. Find the f64 V for which V·1/L is the
    // first value inside/outside each bound.
    let p = DrydenParams::isotropic(1.0, l, Some(l)).unwrap();
    for (bound, inside_dir) in [(DRYDEN_STEP_RATIO_MIN, 1.0), (DRYDEN_STEP_RATIO_MAX, -1.0)] {
        let mut v = bound * l;
        // move V until V/L is strictly inside, then step back one ulp at a time to the edge
        while !((DRYDEN_STEP_RATIO_MIN..=DRYDEN_STEP_RATIO_MAX).contains(&(v / l))) {
            v = if inside_dir > 0.0 {
                next_up(v)
            } else {
                next_down(v)
            };
        }
        let mut outside = v;
        while (DRYDEN_STEP_RATIO_MIN..=DRYDEN_STEP_RATIO_MAX).contains(&(outside / l)) {
            outside = if inside_dir > 0.0 {
                next_down(outside)
            } else {
                next_up(outside)
            };
        }
        let inside = if inside_dir > 0.0 {
            next_up(outside)
        } else {
            next_down(outside)
        };
        assert!(
            DrydenTurbulence::new(p, inside, 1.0, 0).is_ok(),
            "V={inside:e}"
        );
        assert!(
            ood(DrydenTurbulence::new(p, outside, 1.0, 0)),
            "V={outside:e}"
        );
    }
    // V·dt overflow and underflow are out of domain, not panics or NaN.
    assert!(ood(DrydenTurbulence::new(p, 1e300, 1e300, 0)));
    assert!(ood(DrydenTurbulence::new(p, 1e-300, 1e-300, 0)));
    for bad in [0.0, -1.0, f64::NAN, f64::INFINITY] {
        assert!(matches!(
            DrydenTurbulence::new(p, bad, 0.01, 0),
            Err(AtmosError::InvalidInput(_))
        ));
        assert!(matches!(
            DrydenTurbulence::new(p, 50.0, bad, 0),
            Err(AtmosError::InvalidInput(_))
        ));
    }
}

#[test]
fn dryden_subnormal_sigma_is_finite_with_absolutely_negligible_error() {
    // Observation probe (just inside σ ≥ 0): for σ < ~4e-301 the output gains σ·(1 − √3),
    // σ·π/(4b), … become subnormal, so 1e-12 *relative* accuracy is impossible in f64. Expected
    // and asserted: finite output, absolute error of every stationary std ≤ 1e-12·ref + 1e-306
    // (i.e. physically zero), samples finite. The q and r references σ·(σ = 1 value) are
    // themselves rounded in subnormal arithmetic, so their relative error is only indicative.
    let l = 100.0;
    for b in [DRYDEN_LENGTH_MIN, 1.0, DRYDEN_LENGTH_MAX] {
        let unit = run_ok(
            DrydenParams::isotropic(1.0, l, Some(b)).unwrap(),
            50.0,
            0.01,
            "unit",
        );
        for sigma in [5e-324, 1e-320, 1e-310, 1e-305, f64::MIN_POSITIVE] {
            let p = DrydenParams::isotropic(sigma, l, Some(b)).unwrap();
            let got = run_ok(p, 50.0, 0.01, "subnormal");
            let sp = p.sigma_p().unwrap();
            let refs = [sigma, sigma, sigma, sp, sigma * unit[4], sigma * unit[5]];
            let mut worst_rel = 0.0f64;
            for k in 0..6 {
                let err = (got[k] - refs[k]).abs();
                assert!(err <= 1e-12 * refs[k] + 1e-306, "σ={sigma:e} b={b:e} {k}");
                if refs[k] > 0.0 {
                    worst_rel = worst_rel.max(err / refs[k]);
                }
            }
            println!("σ={sigma:e} b={b:e}: worst relative error of stationary std {worst_rel:.2e}");
        }
    }
}

#[test]
fn density_factor_domain() {
    for f in [0.0, -0.0, -1.0, f64::NAN, f64::INFINITY, f64::NEG_INFINITY] {
        let s = EnvironmentSample {
            delta_t: 0.0,
            density_factor: f,
        };
        assert!(
            matches!(
                perturbed_atmosphere(1_000.0, &s),
                Err(AtmosError::InvalidInput(_))
            ),
            "f={f}"
        );
    }
    // tiny and huge positive factors: Ok with finite positive ρ, ν, or an Err; never non-finite.
    for f in [
        f64::MIN_POSITIVE,
        5e-324,
        1e-300,
        1e-30,
        1e30,
        1e300,
        f64::MAX,
    ] {
        let s = EnvironmentSample {
            delta_t: 0.0,
            density_factor: f,
        };
        match perturbed_atmosphere(1_000.0, &s) {
            Ok(a) => {
                for x in [a.density, a.kinematic_viscosity, a.dynamic_viscosity] {
                    assert!(x.is_finite() && x > 0.0, "f={f:e}: {a:?}");
                }
            }
            Err(AtmosError::OutOfDomain(_)) => {}
            Err(e) => panic!("f={f:e}: unexpected {e}"),
        }
    }
}

#[test]
fn isa_delta_t_upper_bound_is_exact_at_every_altitude() {
    for z in [-5_000.0, 0.0, 11_000.0, 47_000.0, 86_000.0] {
        let t_std = us1976(z).unwrap().temperature;
        // find the ΔT that gives exactly T ≤ 500 K at the edge
        let mut dt = TEMPERATURE_MAX - t_std;
        while us1976_delta_t(z, dt).is_err() {
            dt = next_down(dt);
        }
        let s = us1976_delta_t(z, dt).unwrap();
        assert!(s.temperature <= TEMPERATURE_MAX && s.temperature > TEMPERATURE_MAX - 1e-12);
        for x in [
            s.density,
            s.speed_of_sound,
            s.dynamic_viscosity,
            s.kinematic_viscosity,
        ] {
            assert!(x.is_finite() && x > 0.0);
        }
        // the first ΔT above the edge that changes the rounded T must be rejected
        let mut up = next_up(dt);
        while us1976_delta_t(z, up).is_ok() {
            assert!(us1976_delta_t(z, up).unwrap().temperature <= TEMPERATURE_MAX);
            up = next_up(up);
        }
        assert!(ood(us1976_delta_t(z, up)), "Z={z}");
        assert!(up - dt < 1e-12, "Z={z}: gap {}", up - dt);
        assert!(ood(us1976_delta_t(z, 1e300)) && ood(us1976_delta_t(z, f64::MAX)));
    }
    assert!(isa::sutherland_viscosity(TEMPERATURE_MAX).is_finite());
}

#[test]
#[ignore = "defect R1 (low): us1976_delta_t accepts kinetic temperatures far below any sourced \
            validity range (only T > 0 is required; T = 0.87 K is Ok). Recommended hard minimum \
            100 K (NBS Circular 564 air-viscosity table range; N2/O2 boil at 77.3/90.2 K) — see \
            validation/reports/atmosphere-verification.md, Re-check of fixes"]
fn delta_t_below_sourced_minimum_is_rejected() {
    // T = T_std(Z) + ΔT. Required: T < 100 K → OutOfDomain at every altitude; T ≥ 101 K and the
    // US76 Fig. 25 1 % cold extreme (≈ 123 K at 80 km) → Ok (they occur in the real atmosphere).
    for z in [0.0, 50_000.0, 80_000.0, 86_000.0] {
        let t_std = us1976(z).unwrap().temperature;
        for t in [0.87, 50.0, 99.0] {
            assert!(ood(us1976_delta_t(z, t - t_std)), "Z={z} T={t} accepted");
        }
        for t in [101.0, 123.0] {
            assert!(us1976_delta_t(z, t - t_std).is_ok(), "Z={z} T={t} rejected");
        }
    }
}
