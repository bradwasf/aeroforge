//! Gravity models: constant, inverse-square with altitude, and WGS 84 normal gravity.
//!
//! Sources:
//! * constant `g0 = 9.80665 m/s²` and inverse-square `g = g0 (r0/(r0+Z))²` with
//!   `r0 = 6 356 766 m`: U.S. Standard Atmosphere 1976, Part 1, eq. 17 and Table 2B.
//! * WGS 84 normal gravity on the ellipsoid (Somigliana closed form) and its second-order Taylor
//!   continuation above the ellipsoid: NIMA TR8350.2 (3rd ed., 2000), eqs. 4-1 and 4-3, constants
//!   from Tables 3.1 and 3.4.
//!
//! All accelerations are magnitudes in m/s². Latitude is **geodetic** latitude in radians;
//! height `h` is ellipsoidal (geodetic) height in metres for the WGS 84 functions and
//! geometric altitude for the inverse-square law.

use aeroforge_core::constants::{
    G0 as CORE_G0, WGS84_A, WGS84_B, WGS84_E2, WGS84_F, WGS84_GAMMA_E, WGS84_GM, WGS84_OMEGA,
    WGS84_SOMIGLIANA_K,
};

use crate::error::{AtmosError, Result, require_finite, require_positive};
use crate::isa::R0;

/// Standard acceleration of gravity g0, m/s² (exact; [US76] Table 2B).
pub const G0: f64 = CORE_G0;

/// Lower limit of the height domain accepted by [`wgs84_normal_gravity`], m.
pub const WGS84_H_MIN: f64 = -5_000.0;
/// Upper limit of the height domain accepted by [`wgs84_normal_gravity`], m.
pub const WGS84_H_MAX: f64 = 86_000.0;

/// `m = ω² a² b / GM` (NIMA TR8350.2 eq. 4-3 definition; Table 3.4 lists 0.00344978650684).
pub fn wgs84_m() -> f64 {
    WGS84_OMEGA * WGS84_OMEGA * WGS84_A * WGS84_A * WGS84_B / WGS84_GM
}

/// Constant gravity: always returns g0 = 9.80665 m/s².
pub fn constant() -> f64 {
    G0
}

/// Inverse-square gravity of the 1976 standard, `g = g0 (r0/(r0+Z))²` ([US76] eq. 17), with
/// `r0 = 6 356 766 m` (an effective radius consistent with g0 at latitude 45°32′33″).
///
/// Domain: finite `h_geometric > −r0`.
pub fn inverse_square(h_geometric: f64) -> Result<f64> {
    inverse_square_with(G0, R0, h_geometric)
}

/// General inverse-square law `g = g_surface (radius/(radius+h))²`.
///
/// Domain: `g_surface > 0`, `radius > 0`, finite `h > −radius`.
pub fn inverse_square_with(g_surface: f64, radius: f64, h: f64) -> Result<f64> {
    require_positive("g_surface", g_surface)?;
    require_positive("radius", radius)?;
    require_finite("h", h)?;
    if h <= -radius {
        return Err(AtmosError::InvalidInput(format!(
            "h must exceed -radius = {}, got {h}",
            -radius
        )));
    }
    let r = radius / (radius + h);
    Ok(g_surface * r * r)
}

fn check_latitude(lat: f64) -> Result<()> {
    require_finite("latitude", lat)?;
    if lat.abs() > std::f64::consts::FRAC_PI_2 {
        return Err(AtmosError::OutOfDomain(format!(
            "geodetic latitude must be within ±π/2 rad, got {lat}"
        )));
    }
    Ok(())
}

/// WGS 84 normal gravity on the ellipsoid, Somigliana closed form (NIMA TR8350.2 eq. 4-1):
/// `γ = γe (1 + k sin²φ) / sqrt(1 − e² sin²φ)`.
///
/// `lat_geodetic` in radians, `|φ| ≤ π/2`.
pub fn wgs84_normal_gravity_ellipsoid(lat_geodetic: f64) -> Result<f64> {
    check_latitude(lat_geodetic)?;
    let s2 = lat_geodetic.sin().powi(2);
    Ok(WGS84_GAMMA_E * (1.0 + WGS84_SOMIGLIANA_K * s2) / (1.0 - WGS84_E2 * s2).sqrt())
}

/// WGS 84 normal gravity at ellipsoidal height `h` (m) above the ellipsoid, by the truncated
/// Taylor series of NIMA TR8350.2 eq. 4-3:
/// `γh = γ [1 − (2/a)(1 + f + m − 2 f sin²φ) h + (3/a²) h²]`.
///
/// The source presents eq. 4-3 for "near-surface" heights "when sub-microgal precision is not
/// necessary". It is accepted here on `h ∈ [−5 km, 86 km]` (the atmosphere domain). Measured
/// against the exact ellipsoidal formulas (TR8350.2 eqs. 4-4…4-15, `tests/verify_gravity.rs`), the
/// truncation error is ≈ 1.0×10⁻⁵ relative (≈ 1×10⁻⁴ m/s²) at 86 km, dominated by the neglected
/// point-mass cubic term 4(h/a)³, and up to ≈ 7×10⁻⁷ m/s² near the surface (h = −5 km, equator)
/// from the neglected O(f²) part of the linear coefficient.
pub fn wgs84_normal_gravity(lat_geodetic: f64, h: f64) -> Result<f64> {
    let gamma = wgs84_normal_gravity_ellipsoid(lat_geodetic)?;
    require_finite("h", h)?;
    if !(WGS84_H_MIN..=WGS84_H_MAX).contains(&h) {
        return Err(AtmosError::OutOfDomain(format!(
            "WGS 84 eq. 4-3 accepted for h in [{WGS84_H_MIN}, {WGS84_H_MAX}] m, got {h}"
        )));
    }
    let s2 = lat_geodetic.sin().powi(2);
    let a = WGS84_A;
    let lin = 2.0 / a * (1.0 + WGS84_F + wgs84_m() - 2.0 * WGS84_F * s2);
    Ok(gamma * (1.0 - lin * h + 3.0 / (a * a) * h * h))
}

#[cfg(test)]
mod tests {
    use super::*;
    use aeroforge_core::constants::WGS84_GAMMA_P;
    use std::f64::consts::FRAC_PI_2;

    #[test]
    fn somigliana_reproduces_equator_and_pole_values() {
        // At φ=0, eq. 4-1 gives γe exactly; at φ=±π/2 it gives γe(1+k)/sqrt(1-e²) = γp by the
        // definition of k (= bγp/(aγe) - 1) and b/a = sqrt(1-e²). Reference γp = 9.8321849378 m/s²
        // (TR8350.2 Table 3.4). Tolerance 1e-10 m/s²: the tabulated constants carry 11
        // significant digits, so γp reconstructed from (γe, k, e²) agrees to ~1e-10.
        assert_eq!(wgs84_normal_gravity_ellipsoid(0.0).unwrap(), WGS84_GAMMA_E);
        for lat in [FRAC_PI_2, -FRAC_PI_2] {
            let g = wgs84_normal_gravity_ellipsoid(lat).unwrap();
            assert!((g - WGS84_GAMMA_P).abs() < 1e-10, "{g}");
        }
    }

    #[test]
    fn derived_constants_match_tr8350_table_values() {
        // m = ω²a²b/GM; TR8350.2 Table 3.4 prints 0.00344978650684 (12 sig. digits) → 1e-14 tol.
        assert!(
            (wgs84_m() - 0.003_449_786_506_84).abs() < 1e-14,
            "{}",
            wgs84_m()
        );
        // e² = f(2-f); TR8350.2 Table 3.3 prints 6.69437999014e-3 → tol 1e-14.
        assert!((WGS84_E2 - 6.694_379_990_14e-3).abs() < 1e-14);
        // k = bγp/(aγe) - 1; Table 3.4 prints 0.00193185265241 → tol 1e-13 (γ constants carry
        // 11 significant digits, relative 1e-11 → absolute 1e-11 on k; we see far better).
        let k = WGS84_B * WGS84_GAMMA_P / (WGS84_A * WGS84_GAMMA_E) - 1.0;
        assert!((k - WGS84_SOMIGLIANA_K).abs() < 1e-11, "{k}");
    }

    #[test]
    fn height_correction_limits_and_spherical_consistency() {
        let lat = 0.7;
        // h = 0 reproduces the surface value exactly.
        assert_eq!(
            wgs84_normal_gravity(lat, 0.0).unwrap(),
            wgs84_normal_gravity_ellipsoid(lat).unwrap()
        );
        // Consistency with a sphere: for f = m = 0 eq. 4-3 is the 2nd-order expansion of
        // (a/(a+h))². The WGS 84 linear coefficient differs from 2/a by (2/a)(f + m − 2f sin²φ);
        // the series differ further by the third-order term 4(h/a)³. Hence
        // |γh/γ − (a/(a+h))²| ≤ (2|h|/a)(f + m + 2f) + 4|h/a|³ + 1e-15 — checked over the domain.
        let g_surf = wgs84_normal_gravity_ellipsoid(lat).unwrap();
        let bound_coef = 2.0 / WGS84_A * (WGS84_F + wgs84_m() + 2.0 * WGS84_F);
        for &h in &[-5_000.0, 1_000.0, 10_000.0, 50_000.0, 86_000.0] {
            let ratio = wgs84_normal_gravity(lat, h).unwrap() / g_surf;
            let sphere = (WGS84_A / (WGS84_A + h)).powi(2);
            let bound = bound_coef * h.abs() + 4.0 * (h / WGS84_A).abs().powi(3) + 1e-15;
            assert!(
                (ratio - sphere).abs() <= bound,
                "h={h}: {ratio} vs {sphere}"
            );
        }
        assert!(wgs84_normal_gravity(lat, 86_001.0).is_err());
        assert!(wgs84_normal_gravity(2.0, 0.0).is_err());
    }

    #[test]
    fn inverse_square_matches_definition() {
        assert_eq!(inverse_square(0.0).unwrap(), G0);
        // Z = r0: g = g0/4 exactly.
        assert!((inverse_square(R0).unwrap() - G0 / 4.0).abs() < 1e-15);
        assert!(inverse_square(-R0).is_err());
        assert_eq!(constant(), 9.806_65);
    }
}
