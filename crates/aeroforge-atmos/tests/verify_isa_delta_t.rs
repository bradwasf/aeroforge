//! Independent verification of the ISA+ΔT convention (`aeroforge_atmos::isa::us1976_delta_t`).
//!
//! What is checked (reviewer's derivations, not the crate's docs):
//! * perfect-gas consistency of the returned state: `P = ρ R* T / M` ([US76] eq. 1/42),
//!   `Cs² = γ R* T / M` (eq. 50 with T, M), `μ = β T^{3/2}/(T + S)` (eq. 51), `ν = μ/ρ` (eq. 52);
//! * the pressure convention: P is the standard-day value at the same input altitude (the
//!   "pressure altitude + ΔT" convention). Consequence derived here: the state is **not** in
//!   hydrostatic balance in geometric altitude — `dP/dZ = −ρ_std g = −ρ g (T/T_std)` — i.e. the
//!   mismatch ratio is exactly `T/T_std` (asserted, so a silent change of convention is caught);
//! * an independent hydrostatic ΔT atmosphere (reviewer's own RK4 integration of
//!   `dP/dZ = −P M g(Z)/(R* (T_std(Z)+ΔT))`) shows how far the two conventions differ at 10 km for
//!   ΔT = +15 K: this quantifies what callers get if they treat the input as geometric altitude.

use aeroforge_atmos::isa::{self, us1976_delta_t};
use aeroforge_atmos::{AtmosError, us1976};

const R_STAR: f64 = 8.31432e3;
const GAM: f64 = 1.40;
const BETA: f64 = 1.458e-6;
const SUTH: f64 = 110.4;
const G0: f64 = 9.80665;
const RE0: f64 = 6_356_766.0;

fn rel(a: f64, b: f64) -> f64 {
    ((a - b) / b).abs()
}

#[test]
fn delta_t_state_is_a_consistent_perfect_gas() {
    // Tolerance 1e-14 relative: each relation is 2–4 floating-point operations on the returned
    // fields (≤ 8 ulp).
    for &z in &[
        -5000.0, -1234.5, 0.0, 5000.0, 11_000.0, 20_000.0, 47_000.0, 70_000.0, 83_250.0, 86_000.0,
    ] {
        for &dt in &[-60.0, -15.0, -0.5, 0.0, 0.5, 15.0, 40.0] {
            let s = us1976_delta_t(z, dt).unwrap();
            let std = us1976(z).unwrap();
            assert_eq!(
                s.pressure, std.pressure,
                "P must be the standard-day value (z={z}, dT={dt})"
            );
            assert!((s.temperature - (std.temperature + dt)).abs() < 1e-12);
            assert!(
                rel(
                    s.pressure,
                    s.density * R_STAR * s.temperature / s.molecular_weight
                ) < 1e-14
            );
            assert!(
                rel(
                    s.speed_of_sound.powi(2),
                    GAM * R_STAR * s.temperature / s.molecular_weight
                ) < 1e-14
            );
            let mu = BETA * s.temperature.powf(1.5) / (s.temperature + SUTH);
            assert!(rel(s.dynamic_viscosity, mu) < 1e-14);
            assert!(rel(s.kinematic_viscosity, s.dynamic_viscosity / s.density) < 1e-14);
            assert!(
                rel(
                    s.molecular_scale_temperature * s.molecular_weight,
                    s.temperature * 28.9644
                ) < 1e-14
            );
            assert_eq!(s.delta_t, dt);
        }
    }
}

#[test]
fn hydrostatic_mismatch_equals_temperature_ratio() {
    // Central difference with step 1 m: truncation ≤ (1/Hs)²/6 ≈ 6e-9 rel; round-off ≤ 1e-12.
    // Tolerance 1e-7 relative on the ratio.
    for &z in &[-3000.0, 2000.0, 15_000.0, 40_000.0, 75_000.0] {
        for &dt in &[-20.0, 25.0] {
            let up = us1976_delta_t(z + 1.0, dt).unwrap().pressure;
            let dn = us1976_delta_t(z - 1.0, dt).unwrap().pressure;
            let s = us1976_delta_t(z, dt).unwrap();
            let std = us1976(z).unwrap();
            let g = G0 * (RE0 / (RE0 + z)).powi(2);
            let ratio = ((up - dn) / 2.0) / (-s.density * g);
            assert!(
                rel(ratio, s.temperature / std.temperature) < 1e-7,
                "z={z} dT={dt}: dP/dZ / (−ρg) = {ratio}, T/T_std = {}",
                s.temperature / std.temperature
            );
        }
    }
}

#[test]
fn quantify_difference_to_hydrostatic_delta_t_column() {
    // Reviewer's RK4 integration of dP/dZ = −P M0 g(Z)/(R* (T_std(Z)+ΔT)) from P0 at Z = 0 with
    // 1 m steps (RK4 error ≪ 1e-10 rel.). Estimate before running:
    //   Δln P = (g0 M0/R*) ∫₀^Z ΔT/(T(T+ΔT)) dZ ≈ 0.03416 K/m · 15 K · 10⁴ m/(255 K · 270 K) ≈ 0.074,
    // so the hydrostatic column is ≈ 7–8 % above the standard-day pressure that the crate returns.
    // Asserted window [5 %, 10 %] (the estimate uses a mean T; window covers T ∈ [223, 288] K).
    let dt = 15.0;
    let tstd = |z: f64| us1976(z).unwrap().temperature;
    let rhs = |z: f64, p: f64| -> f64 {
        let g = G0 * (RE0 / (RE0 + z)).powi(2);
        -p * 28.9644 * g / (R_STAR * (tstd(z) + dt))
    };
    let (mut z, mut p, h) = (0.0f64, 101_325.0f64, 1.0f64);
    while z < 10_000.0 - 1e-9 {
        let k1 = rhs(z, p);
        let k2 = rhs(z + h / 2.0, p + h / 2.0 * k1);
        let k3 = rhs(z + h / 2.0, p + h / 2.0 * k2);
        let k4 = rhs(z + h, p + h * k3);
        p += h / 6.0 * (k1 + 2.0 * k2 + 2.0 * k3 + k4);
        z += h;
    }
    let crate_p = us1976_delta_t(10_000.0, dt).unwrap().pressure;
    let d = (p - crate_p) / crate_p;
    println!("ΔT=+15 K at Z=10 km: hydrostatic-column P / standard P − 1 = {d:.4}");
    assert!(d > 0.05 && d < 0.10, "{d}");
}

#[test]
fn delta_t_adversarial() {
    assert!(matches!(
        us1976_delta_t(0.0, f64::NAN),
        Err(AtmosError::InvalidInput(_))
    ));
    assert!(matches!(
        us1976_delta_t(0.0, f64::NEG_INFINITY),
        Err(AtmosError::InvalidInput(_))
    ));
    assert!(matches!(
        us1976_delta_t(f64::NAN, 0.0),
        Err(AtmosError::InvalidInput(_))
    ));
    // T_std(86 km) ≈ 186.87 K: ΔT = −186.87 K must be rejected (T ≤ 0).
    let t86 = us1976(86_000.0).unwrap().temperature;
    assert!(matches!(
        us1976_delta_t(86_000.0, -t86),
        Err(AtmosError::OutOfDomain(_))
    ));
    // ΔT = −186 K gives T ≈ 0.87 K. Re-check of fixes (verification report, "Re-check of
    // fixes", R1): this originally required the call to *succeed*, which pinned the lower limit
    // at T > 0 although no source supports Sutherland, γ = 1.40 or the ideal gas there (air
    // condenses; N2 boils at 77.3 K). The intent was "no panic, no NaN"; the test now accepts
    // either rejection (OutOfDomain) or an Ok state whose fields are all finite and positive.
    match us1976_delta_t(86_000.0, -186.0) {
        Err(AtmosError::OutOfDomain(_)) => {}
        Ok(s) => {
            for x in [
                s.temperature,
                s.density,
                s.speed_of_sound,
                s.dynamic_viscosity,
                s.kinematic_viscosity,
            ] {
                assert!(x.is_finite() && x > 0.0, "{s:?}");
            }
        }
        Err(e) => panic!("unexpected error {e}"),
    }
    assert!(isa::sutherland_viscosity(300.0) > 0.0);
}

#[test]
fn delta_t_huge_offset_returns_error_or_finite_state() {
    // Conventions: functions that can leave their valid domain return Err, never non-finite Ok.
    match us1976_delta_t(0.0, 1e300) {
        Err(_) => {}
        Ok(s) => {
            for v in [
                s.temperature,
                s.density,
                s.speed_of_sound,
                s.dynamic_viscosity,
                s.kinematic_viscosity,
            ] {
                assert!(v.is_finite(), "non-finite field in Ok state: {s:?}");
            }
        }
    }
}
