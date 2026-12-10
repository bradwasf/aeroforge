//! Independent verification of `units` and `constants`.
//!
//! Unit factors: the exact definitions (international foot 0.3048 m, avoirdupois pound
//! 0.45359237 kg, standard gravity 9.80665 m/s², hp = 550 ft·lbf/s, US gallon = 231 in³) are
//! evaluated here in exact integer arithmetic (u128 numerators over powers of ten) and
//! compared with the crate's f64 constants. Tolerance: 2 ulp relative (4.4e-16): the crate
//! computes products/quotients of rounded factors (≤ 3 roundings), the reference is rounded
//! once from the exact rational.
//!
//! WGS 84: the primary source (NIMA TR8350.2) could not be retrieved during this verification,
//! so the *values* of a, 1/f, GM, ω, γe, γp, k are NOT verified here; only internal
//! consistency of derived quantities is checked.
#![allow(clippy::float_cmp)]

use aeroforge_core::constants::*;
use aeroforge_core::units::*;

/// Exact rational num/den rounded to f64 via a correctly rounded decimal string.
fn rat(num: u128, den: u128) -> f64 {
    // Long division to 40 significant digits, then let Rust parse (correctly rounded).
    let int = num / den;
    let mut rem = num % den;
    let mut s = format!("{int}.");
    for _ in 0..40 {
        rem *= 10;
        s.push(char::from(b'0' + (rem / den) as u8));
        rem %= den;
    }
    s.parse().unwrap()
}

fn rel(a: f64, b: f64) -> f64 {
    ((a - b) / b).abs()
}

#[test]
fn v_units_exact_definitions() {
    let tol = 2.0 * f64::EPSILON;
    let checks: Vec<(&str, f64, f64)> = vec![
        ("FT", FT, rat(3048, 10_000)),
        ("INCH", INCH, rat(254, 10_000)),
        ("NMI", NMI, 1852.0),
        ("MILE", MILE, rat(1_609_344, 1000)),
        ("KNOT", KNOT, rat(1852, 3600)),
        ("FPM", FPM, rat(3048, 600_000)),
        ("LBM", LBM, rat(45_359_237, 100_000_000)),
        // lbf = 0.45359237 kg × 9.80665 m/s² = 45359237·980665 / 1e13 N
        ("LBF", LBF, rat(45_359_237 * 980_665, 10_000_000_000_000)),
        // slug = lbf·s²/ft = 45359237·980665 / (1e13 · 0.3048)
        (
            "SLUG",
            SLUG,
            rat(45_359_237 * 980_665 * 10_000, 10_000_000_000_000 * 3048),
        ),
        // psi = lbf / in² = 45359237·980665/1e13 / (0.0254²)
        (
            "PSI",
            PSI,
            rat(
                45_359_237 * 980_665 * 100_000_000,
                10_000_000_000_000 * 254 * 254,
            ),
        ),
        // hp = 550 ft·lbf/s
        (
            "HP",
            HP,
            rat(
                550 * 3048 * 45_359_237 * 980_665,
                10_000 * 10_000_000_000_000,
            ),
        ),
        (
            "US_GALLON",
            US_GALLON,
            rat(231 * 254 * 254 * 254, 1_000_000_000_000),
        ),
        ("RANKINE", RANKINE, rat(5, 9)),
        (
            "PSF",
            PSF,
            rat(
                45_359_237 * 980_665 * 100_000_000,
                10_000_000_000_000 * 3048 * 3048,
            ),
        ),
        (
            "SLUG_FT2",
            SLUG_FT2,
            rat(45_359_237 * 980_665 * 3048, 10_000_000_000_000 * 10_000),
        ),
        ("FT2", FT2, rat(3048 * 3048, 100_000_000)),
        ("G0", G0, rat(980_665, 100_000)),
    ];
    let mut worst: f64 = 0.0;
    for (name, v, r) in checks {
        let e = rel(v, r);
        worst = worst.max(e);
        assert!(e <= tol, "{name}: {v} vs exact {r} (rel {e:e})");
    }
    assert_eq!(HOUR, 3600.0);
    assert!(rel(DEG * 180.0, std::f64::consts::PI) <= tol);
    eprintln!("[verify] units max relative deviation from exact definitions = {worst:e}");
}

#[test]
fn v_constants_wgs84_internal_consistency() {
    // b = a(1 − f), e² = f(2 − f) = (a² − b²)/a² (identity), and the stored Somigliana constant
    // k must equal b·γp/(a·γe) − 1 to the precision of the stored γ values (11 significant
    // digits → relative ≤ 5e-11 each → |Δk| ≤ ~1.1e-10).
    assert!(rel(WGS84_B, WGS84_A * (1.0 - 1.0 / 298.257_223_563)) <= 2.0 * f64::EPSILON);
    let e2_alt = (WGS84_A * WGS84_A - WGS84_B * WGS84_B) / (WGS84_A * WGS84_A);
    assert!((WGS84_E2 - e2_alt).abs() <= 1e-15);
    let k = WGS84_B * WGS84_GAMMA_P / (WGS84_A * WGS84_GAMMA_E) - 1.0;
    eprintln!(
        "[verify] constants Somigliana k: stored {WGS84_SOMIGLIANA_K:e}, from a,b,γe,γp {k:e}, Δ = {:e}",
        (k - WGS84_SOMIGLIANA_K).abs()
    );
    assert!((k - WGS84_SOMIGLIANA_K).abs() <= 1.1e-10);
}
