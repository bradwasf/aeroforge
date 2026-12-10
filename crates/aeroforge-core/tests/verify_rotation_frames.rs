//! Independent verification of `rotation` and `frames` against conventions.md.
//!
//! Every reference here is derived independently of the implementation:
//! * DCM from the textbook quaternion→matrix formula (Hamilton, active rotation) and from the
//!   explicit passive 3-2-1 product `C_bn = R1(φ)R2(θ)R3(ψ)` multiplied out by hand;
//! * kinematics from `Ċ_nb = C_nb [ω×]` (Poisson equation for body rates in body axes);
//! * WGS 84 inverse from a 40-digit bisection solution (tests/data, see common/mod.rs);
//! * NED axes from the ellipsoid normal (geodetic latitude = angle of the normal).
#![allow(clippy::float_cmp)]

mod common;

use aeroforge_core::frames::*;
use aeroforge_core::rotation::*;
use aeroforge_core::{CoreError, Mat3, Vec3};
use common::{EPS, num, nums, reference};
use proptest::prelude::*;
use std::f64::consts::{FRAC_PI_2, PI};

fn max_abs(m: &Mat3) -> f64 {
    m.iter().fold(0.0_f64, |a, v| a.max(v.abs()))
}

/// Textbook DCM of a (not necessarily unit) Hamilton quaternion as an *active* rotation,
/// `v' = q v q*`: C = (q0² − |q_v|²) I + 2 q_v q_vᵀ + 2 q0 [q_v×]. Quadratic in q.
fn dcm_from_quat_textbook(q: [f64; 4]) -> Mat3 {
    let [a, b, c, d] = q;
    Mat3::new(
        a * a + b * b - c * c - d * d,
        2.0 * (b * c - a * d),
        2.0 * (b * d + a * c),
        2.0 * (b * c + a * d),
        a * a - b * b + c * c - d * d,
        2.0 * (c * d - a * b),
        2.0 * (b * d - a * c),
        2.0 * (c * d + a * b),
        a * a - b * b - c * c + d * d,
    )
}

/// Passive 3-2-1 DCM `C_bn` (NED → body), Stevens–Lewis form, multiplied out by hand.
fn cbn_321(phi: f64, theta: f64, psi: f64) -> Mat3 {
    let (sf, cf) = phi.sin_cos();
    let (st, ct) = theta.sin_cos();
    let (ss, cs) = psi.sin_cos();
    Mat3::new(
        ct * cs,
        ct * ss,
        -st,
        sf * st * cs - cf * ss,
        sf * st * ss + cf * cs,
        sf * ct,
        cf * st * cs + sf * ss,
        cf * st * ss - sf * cs,
        cf * ct,
    )
}

fn skew(w: Vec3) -> Mat3 {
    Mat3::new(0.0, -w.z, w.y, w.z, 0.0, -w.x, -w.y, w.x, 0.0)
}

fn unskew(m: &Mat3) -> Vec3 {
    Vec3::new(
        0.5 * (m[(2, 1)] - m[(1, 2)]),
        0.5 * (m[(0, 2)] - m[(2, 0)]),
        0.5 * (m[(1, 0)] - m[(0, 1)]),
    )
}

const ANGLE_SET: [(f64, f64, f64); 9] = [
    (0.0, 0.0, 0.0),
    (0.1, 0.2, 0.3),
    (-1.2, 0.7, 2.9),
    (3.0, -1.5, -2.0),
    (-3.1, 1.4, 3.1),
    (2.2, -0.3, -3.1),
    (PI, 0.5, -PI),
    (0.4, FRAC_PI_2 - 1e-3, 1.0),
    (-0.7, -FRAC_PI_2 + 1e-3, -2.0),
];

#[test]
fn v_rot_dcm_matches_textbook_quaternion_and_stevens_321() {
    // Tolerance 4e-15: each entry is a sum of ≤ 4 products of unit-bounded, correctly-rounded
    // factors (trig ≤ 1 ulp) → ≤ ~8 roundings of size ε/2 ≈ 9e-16; 4e-15 leaves ×4 margin.
    let mut worst_q: f64 = 0.0;
    let mut worst_s: f64 = 0.0;
    for &(phi, theta, psi) in &ANGLE_SET {
        let q = quat_from_euler321(phi, theta, psi);
        let c = dcm_nb(&q);
        worst_q = worst_q.max(max_abs(&(c - dcm_from_quat_textbook(quat_to_array(&q)))));
        worst_s = worst_s.max(max_abs(&(dcm_bn(&q) - cbn_321(phi, theta, psi))));
    }
    eprintln!("[verify] rotation dcm vs textbook-quaternion max|ΔC| = {worst_q:e}");
    eprintln!("[verify] rotation dcm_bn vs Stevens 3-2-1 max|ΔC| = {worst_s:e}");
    assert!(worst_q < 4e-15 && worst_s < 4e-15);
}

#[test]
fn v_rot_physical_meaning_of_angles() {
    // Body → NED: nose (x_b) direction in NED for yaw ψ, pitch θ is
    // [cθcψ, cθsψ, −sθ] (heading ψ clockwise from north seen from above, pitch up = −z_NED).
    let (phi, theta, psi) = (0.3, 0.4, 1.1);
    let q = quat_from_euler321(phi, theta, psi);
    let nose = q * Vec3::x();
    let exp = Vec3::new(
        theta.cos() * psi.cos(),
        theta.cos() * psi.sin(),
        -theta.sin(),
    );
    assert!((nose - exp).norm() < 4e-16 * 8.0);
    // Positive roll puts the right wing down: z_NED component of y_b is cθ sφ > 0.
    let wing = q * Vec3::y();
    assert!((wing.z - theta.cos() * phi.sin()).abs() < 4e-15);
    // Applying C_nb then C_bn is the identity (quaternion conjugate convention consistent).
    let v = Vec3::new(1.0, -2.0, 3.0);
    assert!((dcm_bn(&q) * (q * v) - v).norm() < 1e-14);
    assert!((q.inverse() * (q * v) - v).norm() < 1e-14);
}

#[test]
fn v_rot_quaternion_kinematics_poisson_equation() {
    // Independent relation: for C_nb(q) and q̇ = f(q, ω_b), Ċ_nb must equal C_nb [ω_b×].
    // Ċ is computed by a central difference of the *quadratic* textbook map along q̇; for a
    // quadratic map the central difference is exact (no truncation), leaving rounding
    // ≈ ε·|C|/s with s = 1e-3 → ~2e-13. Tolerance 2e-12 (|ω| ≤ 3 rad/s).
    let mut worst: f64 = 0.0;
    for &(phi, theta, psi) in &ANGLE_SET {
        for w in [
            Vec3::new(0.5, -1.0, 2.0),
            Vec3::new(-3.0, 0.1, 0.0),
            Vec3::new(0.0, 0.0, -1.5),
        ] {
            let q = quat_to_array(&quat_from_euler321(phi, theta, psi));
            let qd = quat_derivative(q, w);
            let s = 1e-3;
            let qp = [0, 1, 2, 3].map(|i| q[i] + s * qd[i]);
            let qm = [0, 1, 2, 3].map(|i| q[i] - s * qd[i]);
            let cdot = (dcm_from_quat_textbook(qp) - dcm_from_quat_textbook(qm)) / (2.0 * s);
            let c = dcm_from_quat_textbook(q);
            worst = worst.max(max_abs(&(cdot - c * skew(w))));
        }
    }
    eprintln!("[verify] rotation q̇ vs Poisson Ċ=C[ω×] max residual = {worst:e}");
    assert!(worst < 2e-12);
}

#[test]
fn v_rot_euler_rate_kinematics_from_dcm_derivative() {
    // ω_b = unskew(C_nbᵀ Ċ_nb), with C_nb(E) from the hand-expanded Stevens matrix and Ċ by a
    // central difference along Ė (h = 1e-5 s): truncation ≤ h²|C'''||Ė|³/6 ≈ 1e-10·|Ė|³,
    // rounding ≈ ε/h ≈ 2e-11. Tolerance 1e-9 rad/s for |Ė| ≤ 1.
    let mut worst_fwd: f64 = 0.0;
    let mut worst_inv: f64 = 0.0;
    for &(phi, theta, psi) in &ANGLE_SET {
        for ed in [
            Vec3::new(0.3, -0.2, 0.5),
            Vec3::new(-0.9, 0.4, 0.1),
            Vec3::new(0.0, 0.0, 1.0),
        ] {
            let h = 1e-5;
            let cnb =
                |k: f64| cbn_321(phi + k * ed.x, theta + k * ed.y, psi + k * ed.z).transpose();
            let cdot = (cnb(h) - cnb(-h)) / (2.0 * h);
            let w_ref = unskew(&(cnb(0.0).transpose() * cdot));
            let w = body_rates_from_euler321_rates(phi, theta, ed);
            worst_fwd = worst_fwd.max((w - w_ref).norm());
            if theta.cos().abs() > 1e-2 {
                let ed2 = euler321_rates(phi, theta, w_ref).unwrap();
                // Inverse amplifies by ≤ 1/cosθ ≈ 1e3 near the test's ±(π/2 − 1e-3) points.
                worst_inv = worst_inv.max((ed2 - ed).norm() * theta.cos().abs());
            }
        }
    }
    eprintln!(
        "[verify] rotation body rates vs Ċ: max |Δω| = {worst_fwd:e}; inverse (×cosθ) = {worst_inv:e}"
    );
    assert!(worst_fwd < 1e-9);
    assert!(worst_inv < 1e-9);
}

#[test]
fn v_rot_wrap_pi_range_and_congruence() {
    // Contract: result in (−π, π] and differs from the input by a multiple of 2π.
    // Congruence tolerance: rem_euclid is exact, the subtraction of the rounded 2π constant
    // contributes ≤ ε·|a| + 2ε·2π.
    for &a in &[
        0.0,
        -0.0,
        PI,
        -PI,
        3.0 * PI,
        -3.0 * PI,
        1e-300,
        -1e-300,
        7.0,
        -7.0,
        1e6,
        -1e6,
        1e15,
    ] {
        let w = wrap_pi(a);
        assert!(w > -PI && w <= PI, "wrap_pi({a}) = {w}");
        let k = ((a - w) / std::f64::consts::TAU).round();
        let tol = EPS * a.abs() * 4.0 + 8.0 * EPS * std::f64::consts::TAU;
        assert!((a - w - k * std::f64::consts::TAU).abs() <= tol, "{a}");
    }
}

#[test]
fn v_rot_quat_from_array_large_but_finite_input() {
    // A quaternion scaled by 1e200 represents the same rotation; the docs only reject
    // non-finite input or norm < 1e-12. Squaring overflows to inf in the naive norm.
    let r = quat_from_array([1e200, 0.0, 0.0, 0.0]);
    assert!(r.is_ok(), "finite quaternion rejected: {r:?}");
}

proptest! {
    #![proptest_config(ProptestConfig::with_cases(3000))]

    #[test]
    fn v_rot_prop_round_trip_near_gimbal_lock(
        phi in -PI..PI, psi in -PI..PI, log_d in -16.0..-1.0f64, sign in prop::bool::ANY
    ) {
        // θ = ±(π/2 − δ), δ log-uniform in [1e-16, 0.1]. Contract (rotation module docs):
        // rotation reproduced to ≲ 3e-12 rad in the gimbal branch. Independent tolerance:
        // 1e-11 rad, derived as |φ|·B ≤ π·1e-12·√2 for dropping φ when B < 1e-12, plus rounding.
        let d = 10f64.powf(log_d);
        let theta = if sign { FRAC_PI_2 - d } else { -FRAC_PI_2 + d };
        let q = quat_from_euler321(phi, theta, psi);
        let (f, t, s) = euler321_from_quat(&q);
        prop_assert!(f > -PI - 1e-15 && f <= PI && s > -PI - 1e-15 && s <= PI);
        prop_assert!((-FRAC_PI_2..=FRAC_PI_2).contains(&t));
        let q2 = quat_from_euler321(f, t, s);
        prop_assert!(q.angle_to(&q2) < 1e-11, "angle {}", q.angle_to(&q2));
        // Independent: DCM from the returned angles equals the textbook DCM of q.
        prop_assert!(max_abs(&(cbn_321(f, t, s).transpose()
            - dcm_from_quat_textbook(quat_to_array(&q)))) < 2e-11);
    }
}

// ------------------------------------------------------------------------------------------
// frames
// ------------------------------------------------------------------------------------------

#[test]
fn v_frames_ecef_to_geodetic_vs_40_digit_reference() {
    // Reference: 40-digit bisection on the parametric latitude from the exact f64 ECEF input
    // (validation/cross_checks/core_cross_check.py), 1020 points: lat −90…90° (incl. 1e-9° and
    // 1e-7° from the poles/equator), 5 longitudes, h from −6200 km to 1e8 m.
    // Tolerances (set before running):
    // * lat: 4e-15 rad (≈ 10 roundings in f, f′ and atan2; 4e-15 rad ≈ 26 nm on the surface);
    // * lon: 2ε (one atan2 of exact inputs, ≤ 1 ulp of π);
    // * h:   8ε·max(|r|, a) — h is a difference of terms of size |r|; tangential foot-point
    //   error does not enter h to first order.
    let cases = reference()["wgs84"].as_array().unwrap();
    let (mut wl, mut wlon, mut wh, mut wh_rel) = (0.0_f64, 0.0_f64, 0.0_f64, 0.0_f64);
    let mut fails = Vec::new();
    for c in cases {
        let e = nums(&c["ecef"]);
        let r = Vec3::new(e[0], e[1], e[2]);
        let g = ecef_to_geodetic(&r).unwrap();
        let (lat, lon, h) = (num(&c["lat"]), num(&c["lon"]), num(&c["h"]));
        let dl = (g.lat - lat).abs();
        // Longitude is undefined on the polar axis; compare only when p > 1 mm.
        let dlon = if e[0].hypot(e[1]) > 1e-3 {
            (g.lon - lon).abs()
        } else {
            0.0
        };
        let dh = (g.h - h).abs();
        let tol_h = 8.0 * EPS * r.norm().max(6_378_137.0);
        wl = wl.max(dl);
        wlon = wlon.max(dlon);
        wh = wh.max(dh);
        wh_rel = wh_rel.max(dh / tol_h);
        if dl > 4e-15 || dlon > 2.0 * EPS * PI || dh > tol_h {
            fails.push(format!("{e:?}: dlat {dl:e} dlon {dlon:e} dh {dh:e}"));
        }
    }
    eprintln!(
        "[verify] frames ecef→geodetic vs mpmath ({} pts): max|Δlat| = {wl:e} rad, \
         max|Δlon| = {wlon:e} rad, max|Δh| = {wh:e} m (max ratio to tol {wh_rel:.3})",
        cases.len()
    );
    assert!(
        fails.is_empty(),
        "{} failures, e.g. {:?}",
        fails.len(),
        &fails[..fails.len().min(5)]
    );
}

#[test]
fn v_frames_geodetic_to_ecef_vs_40_digit_reference() {
    // Forward closed form evaluated in 40 digits from the same f64 inputs. Tolerance
    // 8ε·(|N| + |h|) per point (≈ 6 correctly rounded operations on quantities ≤ N + |h|).
    let mut worst_ratio: f64 = 0.0;
    let mut worst: f64 = 0.0;
    for c in reference()["wgs84"].as_array().unwrap() {
        let gi = nums(&c["geo_in"]);
        let refv = nums(&c["ecef_from_geo_in"]);
        let r = geodetic_to_ecef(&Geodetic {
            lat: gi[0],
            lon: gi[1],
            h: gi[2],
        });
        let d = (r - Vec3::new(refv[0], refv[1], refv[2])).norm();
        let tol = 8.0 * EPS * (6_399_594.0 + gi[2].abs());
        worst = worst.max(d);
        worst_ratio = worst_ratio.max(d / tol);
    }
    eprintln!(
        "[verify] frames geodetic→ecef vs mpmath: max |Δr| = {worst:e} m (ratio {worst_ratio:.3})"
    );
    assert!(worst_ratio <= 1.0);
}

#[test]
fn v_frames_ned_axes_from_ellipsoid_normal() {
    // Independent construction: up = normalised gradient of x²/a² + y²/a² + z²/b² at the
    // surface point (h = 0); east = ẑ × up / |ẑ × up|; north = up × east; D = −up.
    // Checks both geodetic_to_ecef (normal direction ⇔ geodetic latitude) and the DCM rows.
    // Tolerance 1e-14 (normalisations and cross products of O(1) vectors, a few ε each, and the
    // gradient of a point carrying ~ε relative position error).
    use aeroforge_core::constants::{WGS84_A, WGS84_B};
    let mut worst: f64 = 0.0;
    for &lat in &[
        -FRAC_PI_2 + 1e-4,
        -1.2,
        -0.5,
        0.0,
        1e-9,
        0.3,
        0.9,
        1.4,
        FRAC_PI_2 - 1e-6,
    ] {
        for &lon in &[-3.0, -1.0, 0.0, 0.5, 2.5] {
            let r = geodetic_to_ecef(&Geodetic { lat, lon, h: 0.0 });
            let grad = Vec3::new(
                r.x / (WGS84_A * WGS84_A),
                r.y / (WGS84_A * WGS84_A),
                r.z / (WGS84_B * WGS84_B),
            );
            let up = grad.normalize();
            let east = Vec3::z().cross(&up).normalize();
            let north = up.cross(&east);
            let c = dcm_ned_from_ecef(lat, lon);
            let rows = [
                c.row(0).transpose(),
                c.row(1).transpose(),
                c.row(2).transpose(),
            ];
            worst = worst
                .max((rows[0] - north).norm())
                .max((rows[1] - east).norm())
                .max((rows[2] + up).norm());
        }
    }
    eprintln!("[verify] frames NED rows vs ellipsoid-normal construction: max = {worst:e}");
    assert!(worst < 1e-14);
}

#[test]
fn v_frames_ecef_to_geodetic_adversarial_inputs_no_panic() {
    // Contract: returns Ok with finite values or an Err; never panics, never Ok(NaN).
    let pts = [
        Vec3::new(0.0, 0.0, 50_000.0 + 1e-9),
        Vec3::new(0.0, 0.0, -60_000.0),
        Vec3::new(50_001.0, 0.0, 0.0),
        Vec3::new(30_000.0, 30_000.0, 30_000.0),
        Vec3::new(1e15, -1e15, 1e15),
        Vec3::new(1e300, 0.0, 1e300),
        Vec3::new(f64::MAX, 0.0, 0.0),
        Vec3::new(f64::INFINITY, 0.0, 0.0),
        Vec3::new(1e7, f64::NAN, 0.0),
        Vec3::new(-6.4e6, -1e-300, 0.0),
    ];
    for p in pts {
        match ecef_to_geodetic(&p) {
            Ok(g) => {
                assert!(
                    g.lat.is_finite() && g.lon.is_finite() && g.h.is_finite(),
                    "{p:?} → {g:?}"
                );
                // When accepted, the result must reproduce the point (relative 1e-12).
                let back = geodetic_to_ecef(&g);
                assert!(
                    (back - p).norm() <= 1e-12 * p.norm(),
                    "{p:?} → {g:?} → {back:?}"
                );
            }
            Err(e) => eprintln!("[verify] frames ecef_to_geodetic({p:?}) → Err({e})"),
        }
    }
    // Just inside the minimum radius → OutOfDomain.
    assert!(matches!(
        ecef_to_geodetic(&Vec3::new(0.0, 49_999.0, 0.0)),
        Err(CoreError::OutOfDomain(_))
    ));
}

#[test]
fn v_frames_wind_dcm_matches_stevens_explicit_matrix() {
    // C_wb = R3(β) R2(−α) with passive Ri multiplied out by hand:
    // C_wb = [[cαcβ, sβ, sαcβ], [−cαsβ, cβ, −sαsβ], [−sα, 0, cα]]; C_bw = C_wbᵀ.
    // Tolerance 4e-15 (products of two correctly rounded trig values).
    let mut worst: f64 = 0.0;
    for &(a, b) in &[
        (0.2, -0.1),
        (-0.5, 0.7),
        (1.4, 0.0),
        (0.0, -1.5),
        (3.0, 1.2),
    ] {
        let (sa, ca) = f64::sin_cos(a);
        let (sb, cb) = f64::sin_cos(b);
        let cwb = Mat3::new(ca * cb, sb, sa * cb, -ca * sb, cb, -sa * sb, -sa, 0.0, ca);
        worst = worst.max(max_abs(&(dcm_body_from_wind(a, b) - cwb.transpose())));
        let cbs = Mat3::new(ca, 0.0, -sa, 0.0, 1.0, 0.0, sa, 0.0, ca);
        worst = worst.max(max_abs(&(dcm_body_from_stability(a) - cbs)));
    }
    eprintln!("[verify] frames wind/stability DCM vs Stevens explicit: max = {worst:e}");
    assert!(worst < 4e-15);
}

#[test]
fn v_frames_aero_angle_signs_from_flight_geometry() {
    // Independent physical construction through the attitude chain (conventions.md:
    // v_rel = C_bn (v_ned − w_ned)). Level flight north at 50 m/s, still air.
    let v_ned = Vec3::new(50.0, 0.0, 0.0);
    // Nose 5° up → relative wind from below → α = +5°, β = 0.
    let q = quat_from_euler321(0.0, 5f64.to_radians(), 0.0);
    let (vt, a, b) = aero_angles(&(dcm_bn(&q) * v_ned)).unwrap();
    assert!((vt - 50.0).abs() < 1e-12);
    assert!((a - 5f64.to_radians()).abs() < 1e-15 && b.abs() < 1e-15);
    // Nose yawed 4° left of the velocity (ψ = −4°) → wind arrives from the right → β = +4°.
    let q = quat_from_euler321(0.0, 0.0, -(4f64.to_radians()));
    let (_, a, b) = aero_angles(&(dcm_bn(&q) * v_ned)).unwrap();
    assert!(a.abs() < 1e-15 && (b - 4f64.to_radians()).abs() < 1e-15);
    // Wind from the east (air moving west, w_ned = [0, −10, 0]) on a north-flying, wings-level
    // aircraft: relative air arrives from the right → β > 0.
    let w_ned = Vec3::new(0.0, -10.0, 0.0);
    let q = quat_from_euler321(0.0, 0.0, 0.0);
    let (_, _, b) = aero_angles(&(dcm_bn(&q) * (v_ned - w_ned))).unwrap();
    assert!((b - (10.0f64).atan2(50.0)).abs() < 1e-15 && b > 0.0);
}

#[test]
fn v_frames_aero_angles_extreme_magnitudes() {
    // Finite input whose squared norm overflows: V must be finite (≈ 1.414e200) or an Err;
    // Ok(inf) is a silently wrong airspeed.
    match aero_angles(&Vec3::new(1e200, 1e200, 0.0)) {
        Ok((vt, a, b)) => {
            assert!(
                vt.is_finite(),
                "airspeed returned as {vt} for a finite velocity"
            );
            assert!((a - 0.0).abs() < 1e-15 && (b - FRAC_PI_2 / 2.0).abs() < 1e-15);
        }
        Err(e) => eprintln!("[verify] aero_angles(1e200,1e200,0) → Err({e})"),
    }
}

#[test]
fn v_norms_ordinary_magnitudes_use_plain_euclidean_norm() {
    // Re-check of #24: the overflow fixes for D1/D3 must not change results for ordinary
    // magnitudes. Reference: the plain formula √(Σx²) (the pre-#24 implementation), which a
    // 60-digit mpmath oracle measured at ≤ 1.29 ulp (quaternion norm) and ≤ 1.32 ulp
    // (airspeed) over 20 000 samples, versus ≤ 1.77 / 2.0 ulp for chained hypot (report,
    // "Re-check of #24"). Tolerance: 0 (bit-identical), because the plain formula is the
    // documented path whenever Σx² is a finite normal number, which holds for every sample
    // here (components in [1e-3, 1e6]).
    let mut s: u64 = 0x9E37_79B9_7F4A_7C15;
    let mut r = move || {
        s ^= s << 13;
        s ^= s >> 7;
        s ^= s << 17;
        (s >> 11) as f64 / (1u64 << 53) as f64
    };
    for _ in 0..5000 {
        let sc = 10f64.powf(-3.0 + 9.0 * r());
        let q = [0, 1, 2, 3].map(|_| (2.0 * r() - 1.0) * sc);
        let plain = (q[0] * q[0] + q[1] * q[1] + q[2] * q[2] + q[3] * q[3]).sqrt();
        let mut qq = q;
        let n = normalize_quat(&mut qq).unwrap();
        assert_eq!(n, plain, "quaternion {q:?}");
        for k in 0..4 {
            assert_eq!(qq[k], q[k] / plain, "quaternion {q:?} component {k}");
        }
        let v = Vec3::new(
            (2.0 * r() - 1.0) * sc,
            (2.0 * r() - 1.0) * sc,
            (2.0 * r() - 1.0) * sc,
        );
        let (vt, _, _) = aero_angles(&v).unwrap();
        assert_eq!(vt, v.norm(), "velocity {v:?}");
    }
}
