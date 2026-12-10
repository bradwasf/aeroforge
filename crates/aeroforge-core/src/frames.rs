//! Reference-frame transformations: WGS 84 geodetic ↔ ECEF, ECEF ↔ local NED, and the
//! body / stability / wind aerodynamic frames.
//!
//! Units: metres, radians. Frames per `docs/conventions.md`. Derivations: core.md §2.

use crate::constants::{WGS84_A, WGS84_B, WGS84_E2};
use crate::rotation::{rot_y, rot_z};
use crate::{CoreError, Mat3, Result, Vec3};

/// Geodetic coordinates on the WGS 84 ellipsoid.
#[derive(Debug, Clone, Copy, PartialEq, serde::Serialize, serde::Deserialize)]
pub struct Geodetic {
    /// Geodetic latitude φ (rad), [−π/2, π/2].
    pub lat: f64,
    /// Longitude λ (rad), positive east.
    pub lon: f64,
    /// Height above the ellipsoid along the normal (m).
    pub h: f64,
}

/// Minimum distance from the Earth's centre (m) accepted by [`ecef_to_geodetic`].
/// The evolute of the WGS 84 meridian ellipse (where the normal foot point stops being unique)
/// lies within (a²−b²)/b ≈ 42.9 km of the centre; 50 km keeps every accepted point outside it.
pub const ECEF_MIN_RADIUS: f64 = 50_000.0;

/// WGS 84 geodetic → ECEF (m). Exact closed form (core.md §2.1):
/// `N = a/√(1 − e² sin²φ)`, `x = (N+h)cosφ cosλ`, `y = (N+h)cosφ sinλ`, `z = (N(1−e²)+h) sinφ`.
pub fn geodetic_to_ecef(g: &Geodetic) -> Vec3 {
    let (sl, cl) = g.lat.sin_cos();
    let (so, co) = g.lon.sin_cos();
    let n = WGS84_A / (1.0 - WGS84_E2 * sl * sl).sqrt();
    Vec3::new(
        (n + g.h) * cl * co,
        (n + g.h) * cl * so,
        (n * (1.0 - WGS84_E2) + g.h) * sl,
    )
}

/// ECEF (m) → WGS 84 geodetic.
///
/// Method: Newton iteration on the parametric (reduced) latitude β of the normal foot point
/// `(a cosβ, b sinβ)` in the meridian plane, solving
/// `f(β) = a·p·sinβ − b·z·cosβ − (a² − b²) sinβ cosβ = 0` (derived in core.md §2.2),
/// started from `β0 = atan2(a z, b p)` (exact for points on the ellipsoid). Then
/// `φ = atan2(a sinβ, b cosβ)` and `h` is the projection of the offset from the foot point
/// onto the ellipsoid normal. Iterates until `|Δβ| ≤ 1e-15` (≤ 10 iterations; 2–3 for
/// terrestrial points).
///
/// Accuracy: geodetic → ECEF → geodetic round trip reproduces the position to < 1e-7 m for
/// heights −100 km … 40 000 km (validation/reports/core.md). Longitude at the poles is
/// returned as `atan2(y, x)` (0 when `x = y = 0`).
///
/// Errors: `InvalidInput` if non-finite; `OutOfDomain` if `|r| < ECEF_MIN_RADIUS`;
/// `NoConvergence` if Newton fails (not observed in the tested domain).
pub fn ecef_to_geodetic(r: &Vec3) -> Result<Geodetic> {
    if !(r.x.is_finite() && r.y.is_finite() && r.z.is_finite()) {
        return Err(CoreError::InvalidInput("non-finite ECEF position".into()));
    }
    if r.norm() < ECEF_MIN_RADIUS {
        return Err(CoreError::OutOfDomain(format!(
            "ECEF position within {ECEF_MIN_RADIUS} m of the Earth's centre"
        )));
    }
    let (a, b) = (WGS84_A, WGS84_B);
    let p = r.x.hypot(r.y);
    let z = r.z;
    let lon = r.y.atan2(r.x);
    let c = a * a - b * b;
    let mut beta = (a * z).atan2(b * p);
    let mut converged = false;
    let mut last = f64::INFINITY;
    for _ in 0..10 {
        let (sb, cb) = beta.sin_cos();
        let f = a * p * sb - b * z * cb - c * sb * cb;
        let fp = a * p * cb + b * z * sb - c * (cb * cb - sb * sb);
        let d = f / fp;
        beta -= d;
        last = d.abs();
        if last <= 1e-15 {
            converged = true;
            break;
        }
    }
    if !converged {
        return Err(CoreError::NoConvergence {
            iterations: 10,
            residual: last,
        });
    }
    let (sb, cb) = beta.sin_cos();
    let lat = (a * sb).atan2(b * cb);
    let (sl, cl) = lat.sin_cos();
    let h = (p - a * cb) * cl + (z - b * sb) * sl;
    Ok(Geodetic { lat, lon, h })
}

/// DCM `C_ne` from ECEF to local NED at geodetic latitude `lat` and longitude `lon` (rad):
/// `v_ned = C_ne · v_ecef`. Rows are the north, east and down unit vectors in ECEF:
/// `N = [−sφcλ, −sφsλ, cφ]`, `E = [−sλ, cλ, 0]`, `D = [−cφcλ, −cφsλ, −sφ]` (D is the
/// inward ellipsoid normal). Derivation: core.md §2.3.
pub fn dcm_ned_from_ecef(lat: f64, lon: f64) -> Mat3 {
    let (sl, cl) = lat.sin_cos();
    let (so, co) = lon.sin_cos();
    Mat3::new(
        -sl * co,
        -sl * so,
        cl,
        -so,
        co,
        0.0,
        -cl * co,
        -cl * so,
        -sl,
    )
}

/// Position of an ECEF point in the NED frame whose origin is the geodetic point `origin` (m).
pub fn ecef_to_ned_point(r_ecef: &Vec3, origin: &Geodetic) -> Vec3 {
    let r0 = geodetic_to_ecef(origin);
    dcm_ned_from_ecef(origin.lat, origin.lon) * (r_ecef - r0)
}

/// ECEF position (m) of a point given in the NED frame with origin `origin`.
pub fn ned_to_ecef_point(r_ned: &Vec3, origin: &Geodetic) -> Vec3 {
    let r0 = geodetic_to_ecef(origin);
    r0 + dcm_ned_from_ecef(origin.lat, origin.lon).transpose() * r_ned
}

/// Rotate a free vector from ECEF to NED axes at (`lat`, `lon`).
pub fn ecef_to_ned_vector(v_ecef: &Vec3, lat: f64, lon: f64) -> Vec3 {
    dcm_ned_from_ecef(lat, lon) * v_ecef
}

/// Rotate a free vector from NED to ECEF axes at (`lat`, `lon`).
pub fn ned_to_ecef_vector(v_ned: &Vec3, lat: f64, lon: f64) -> Vec3 {
    dcm_ned_from_ecef(lat, lon).transpose() * v_ned
}

/// DCM `C_bw` (wind → body): `v_body = C_bw · v_wind`, `C_bw = Ry(−α) · Rz(β)` (active
/// rotations), equivalently `C_wb = R3(β)·R2(−α)` in passive form (conventions.md).
/// First column is the relative-wind direction in body axes `[cαcβ, sβ, sαcβ]`.
/// `alpha`, `beta` in rad.
pub fn dcm_body_from_wind(alpha: f64, beta: f64) -> Mat3 {
    rot_y(-alpha) * rot_z(beta)
}

/// DCM `C_bs` (stability → body): `C_bs = Ry(−α)`; the stability x axis is the projection of
/// the relative wind on the body x–z plane, `[cα, 0, sα]` in body axes. `alpha` in rad.
pub fn dcm_body_from_stability(alpha: f64) -> Mat3 {
    rot_y(-alpha)
}

/// Minimum airspeed (m/s) for which [`aero_angles`] defines α and β.
pub const AERO_ANGLES_MIN_SPEED: f64 = 1e-6;

/// Airspeed and aerodynamic angles from the air-relative velocity in body axes `[u, v, w]` (m/s):
/// `V = |v|`, `α = atan2(w, u)`, `β = asin(v/V)` (evaluated as `atan2(v, √(u²+w²))`, which is
/// identical for V > 0 and avoids rounding outside asin's domain).
///
/// Returns `(V [m/s], α [rad] ∈ (−π, π], β [rad] ∈ [−π/2, π/2])`.
/// Errors: `OutOfDomain` if `V < AERO_ANGLES_MIN_SPEED` (angles undefined);
/// `InvalidInput` if non-finite; `OutOfDomain` if `V` itself exceeds f64::MAX.
pub fn aero_angles(v_rel_body: &Vec3) -> Result<(f64, f64, f64)> {
    let (u, v, w) = (v_rel_body.x, v_rel_body.y, v_rel_body.z);
    if !(u.is_finite() && v.is_finite() && w.is_finite()) {
        return Err(CoreError::InvalidInput(
            "non-finite relative velocity".into(),
        ));
    }
    // √(u²+v²+w²) is inf for components ≳ 1.3e154 (and loses accuracy below ~1e-154), so
    // fall back to the overflow-safe hypot there. Ordinary magnitudes keep the plain norm:
    // bit-identical to the original formula and more accurate than chained hypot (≤ 1.3 vs
    // ≤ 2.0 ulp measured; validation/reports/core-verification.md, re-check of #24).
    let s = v_rel_body.norm_squared();
    let vt = if s.is_finite() && s >= f64::MIN_POSITIVE {
        s.sqrt()
    } else {
        u.hypot(v).hypot(w)
    };
    if !vt.is_finite() {
        return Err(CoreError::OutOfDomain(format!(
            "airspeed magnitude of [{u:e}, {v:e}, {w:e}] exceeds f64::MAX"
        )));
    }
    if vt < AERO_ANGLES_MIN_SPEED {
        return Err(CoreError::OutOfDomain(format!(
            "airspeed {vt:e} m/s below {AERO_ANGLES_MIN_SPEED:e} m/s: α, β undefined"
        )));
    }
    Ok((vt, w.atan2(u), v.atan2(u.hypot(w))))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::units::DEG;
    use proptest::prelude::*;
    use std::f64::consts::FRAC_PI_2;

    #[test]
    fn geodetic_special_points() {
        // Analytic: equator φ=0 → N = a, so x = a + h. Pole φ=π/2 → z = N(1−e²) + h = b + h
        // because N(π/2) = a/√(1−e²) and b = a√(1−e²). cos(π/2) in f64 is 6.1e-17, giving
        // x ≈ 4e-10 m at the pole. Tolerance 1e-8 m (≈ 1.5 ε·a).
        let tol = 1e-8;
        for &h in &[0.0, 1000.0, -350.0, 1.0e5] {
            let r = geodetic_to_ecef(&Geodetic {
                lat: 0.0,
                lon: 0.0,
                h,
            });
            assert!((r - Vec3::new(WGS84_A + h, 0.0, 0.0)).norm() < tol);
            let r = geodetic_to_ecef(&Geodetic {
                lat: 0.0,
                lon: FRAC_PI_2,
                h,
            });
            assert!((r - Vec3::new(0.0, WGS84_A + h, 0.0)).norm() < tol);
            let r = geodetic_to_ecef(&Geodetic {
                lat: FRAC_PI_2,
                lon: 0.3,
                h,
            });
            assert!((r - Vec3::new(0.0, 0.0, WGS84_B + h)).norm() < tol);
            let r = geodetic_to_ecef(&Geodetic {
                lat: -FRAC_PI_2,
                lon: 0.0,
                h,
            });
            assert!((r - Vec3::new(0.0, 0.0, -(WGS84_B + h))).norm() < tol);

            // Inverse at the same special points.
            let g = ecef_to_geodetic(&Vec3::new(WGS84_A + h, 0.0, 0.0)).unwrap();
            assert!(g.lat.abs() < 1e-15 && g.lon.abs() < 1e-15 && (g.h - h).abs() < tol);
            let g = ecef_to_geodetic(&Vec3::new(0.0, 0.0, WGS84_B + h)).unwrap();
            assert!((g.lat - FRAC_PI_2).abs() < 1e-15 && (g.h - h).abs() < tol);
            let g = ecef_to_geodetic(&Vec3::new(0.0, 0.0, -(WGS84_B + h))).unwrap();
            assert!((g.lat + FRAC_PI_2).abs() < 1e-15 && (g.h - h).abs() < tol);
        }
    }

    #[test]
    fn geodetic_45deg_analytic() {
        // At φ = 45°, sin²φ = ½ → N = a/√(1 − e²/2) and cosφ = sinφ = 1/√2; check both
        // components against the closed form evaluated independently here.
        let h = 2500.0;
        let n = WGS84_A / (1.0 - 0.5 * WGS84_E2).sqrt();
        let s = std::f64::consts::FRAC_1_SQRT_2;
        let expect = Vec3::new((n + h) * s, 0.0, (n * (1.0 - WGS84_E2) + h) * s);
        let r = geodetic_to_ecef(&Geodetic {
            lat: 45.0 * DEG,
            lon: 0.0,
            h,
        });
        assert!((r - expect).norm() < 1e-8);
    }

    #[test]
    fn ecef_domain_errors() {
        assert!(matches!(
            ecef_to_geodetic(&Vec3::new(1000.0, 0.0, 0.0)),
            Err(CoreError::OutOfDomain(_))
        ));
        assert!(matches!(
            ecef_to_geodetic(&Vec3::new(f64::NAN, 0.0, 0.0)),
            Err(CoreError::InvalidInput(_))
        ));
    }

    #[test]
    fn geodetic_round_trip_grid_report() {
        // Deterministic sweep for the validation report: max ECEF position error of
        // geodetic → ECEF → geodetic → ECEF. Spec tolerance 1 mm.
        let mut worst: f64 = 0.0;
        let mut worst_h: f64 = 0.0;
        for i in 0..=36 {
            let lat = -FRAC_PI_2 + i as f64 * (std::f64::consts::PI / 36.0);
            for j in 0..12 {
                let lon = -3.0 + j as f64 * 0.5;
                for &h in &[-1.0e5, -1.0e4, 0.0, 1.0, 1.0e4, 1.0e5, 1.0e6, 3.6e7, 4.0e7] {
                    let g = Geodetic { lat, lon, h };
                    let r = geodetic_to_ecef(&g);
                    let g2 = ecef_to_geodetic(&r).unwrap();
                    let r2 = geodetic_to_ecef(&g2);
                    worst = worst.max((r - r2).norm());
                    worst_h = worst_h.max((g.h - g2.h).abs());
                }
            }
        }
        eprintln!(
            "[measure] frames.geodetic_round_trip max |Δr| = {worst:e} m, max |Δh| = {worst_h:e} m"
        );
        assert!(worst < 1e-3);
        assert!(worst_h < 1e-3);
    }

    proptest! {
        #![proptest_config(ProptestConfig::with_cases(5000))]
        #[test]
        fn prop_geodetic_round_trip(
            lat in -FRAC_PI_2..FRAC_PI_2, lon in -std::f64::consts::PI..std::f64::consts::PI, h in -1.0e5..4.0e7f64
        ) {
            // Spec: < 1 mm. Measured worst case is reported by geodetic_round_trip_grid_report.
            let g = Geodetic { lat, lon, h };
            let r = geodetic_to_ecef(&g);
            let g2 = ecef_to_geodetic(&r).unwrap();
            prop_assert!((geodetic_to_ecef(&g2) - r).norm() < 1e-3);
            prop_assert!((g2.lat - lat).abs() < 1e-12);
        }
    }

    #[test]
    fn ned_dcm_properties_and_directions() {
        for &(lat, lon) in &[(0.0, 0.0), (0.7, -2.0), (-1.2, 3.0), (FRAC_PI_2, 0.4)] {
            let c = dcm_ned_from_ecef(lat, lon);
            assert!((c * c.transpose() - Mat3::identity()).norm() < 1e-15 * 10.0);
            assert!((c.determinant() - 1.0).abs() < 1e-14);
            // Down axis is the inward normal: a small height increase moves along −D.
            let g = Geodetic { lat, lon, h: 100.0 };
            let dh = 1.0;
            let r1 = geodetic_to_ecef(&Geodetic { h: g.h + dh, ..g });
            let ned = ecef_to_ned_point(&r1, &g);
            // Exact: height is measured along the normal, so displacement is exactly −dh·D.
            assert!((ned - Vec3::new(0.0, 0.0, -dh)).norm() < 1e-8);
            // Increasing latitude moves north (positive N, ~zero E and D to first order).
            let r2 = geodetic_to_ecef(&Geodetic {
                lat: lat - 1e-7,
                ..g
            });
            let ned2 = ecef_to_ned_point(&r2, &g);
            if lat < 1.5 {
                assert!(ned2.x < 0.0 && ned2.y.abs() < 1e-6 && ned2.z.abs() < 1e-3);
            }
        }
        // At lat=0, lon=0: N = +z_ecef, E = +y_ecef, D = −x_ecef.
        let c = dcm_ned_from_ecef(0.0, 0.0);
        assert!((c * Vec3::z() - Vec3::x()).norm() < 1e-15);
        assert!((c * Vec3::y() - Vec3::y()).norm() < 1e-15);
        assert!((c * Vec3::x() + Vec3::z()).norm() < 1e-15);
    }

    #[test]
    fn ned_point_and_vector_round_trip() {
        let origin = Geodetic {
            lat: 0.83,
            lon: -1.9,
            h: 312.0,
        };
        let p = Vec3::new(1234.5, -987.0, -150.0);
        let r = ned_to_ecef_point(&p, &origin);
        assert!((ecef_to_ned_point(&r, &origin) - p).norm() < 1e-8);
        let v = Vec3::new(3.0, -4.0, 5.0);
        let ve = ned_to_ecef_vector(&v, origin.lat, origin.lon);
        assert!((ecef_to_ned_vector(&ve, origin.lat, origin.lon) - v).norm() < 1e-14);
        assert!((ve.norm() - v.norm()).abs() < 1e-14);
    }

    #[test]
    fn wind_and_stability_frames() {
        let (alpha, beta) = (0.2, -0.1);
        let vt = 55.0;
        let cbw = dcm_body_from_wind(alpha, beta);
        let v_body = cbw * Vec3::new(vt, 0.0, 0.0);
        // Analytic body components of the relative wind (conventions.md definitions).
        let expect = vt
            * Vec3::new(
                alpha.cos() * beta.cos(),
                beta.sin(),
                alpha.sin() * beta.cos(),
            );
        assert!((v_body - expect).norm() < 1e-13);
        let (v2, a2, b2) = aero_angles(&v_body).unwrap();
        assert!((v2 - vt).abs() < 1e-12 && (a2 - alpha).abs() < 1e-15 && (b2 - beta).abs() < 1e-15);
        // Stability frame: C_bw = C_bs · Rz(β); stability x axis is the x–z projection.
        let cbs = dcm_body_from_stability(alpha);
        assert!((cbw - cbs * rot_z(beta)).norm() < 1e-15);
        let xs = cbs * Vec3::x();
        assert!((xs - Vec3::new(alpha.cos(), 0.0, alpha.sin())).norm() < 1e-15);
        // Passive form of conventions.md: C_wb = R3(β) R2(−α).
        use crate::rotation::{frame_rot_y, frame_rot_z};
        assert!((cbw.transpose() - frame_rot_z(beta) * frame_rot_y(-alpha)).norm() < 1e-15);
    }

    #[test]
    fn aero_angles_signs_and_errors() {
        // Nose-up relative wind from below: w > 0 → α > 0; wind from the right: v > 0 → β > 0.
        let (_, a, b) = aero_angles(&Vec3::new(50.0, 5.0, 3.0)).unwrap();
        assert!(a > 0.0 && b > 0.0);
        assert!(matches!(
            aero_angles(&Vec3::zeros()),
            Err(CoreError::OutOfDomain(_))
        ));
        assert!(aero_angles(&Vec3::new(1e-7, 0.0, 0.0)).is_err());
        assert!(aero_angles(&Vec3::new(f64::INFINITY, 0.0, 0.0)).is_err());
        // Pure sideslip limit β = ±π/2 is representable.
        let (_, _, b) = aero_angles(&Vec3::new(0.0, -3.0, 0.0)).unwrap();
        assert!((b + FRAC_PI_2).abs() < 1e-15);
    }
}
