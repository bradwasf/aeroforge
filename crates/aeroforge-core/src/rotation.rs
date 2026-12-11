//! Attitude representations: Hamilton unit quaternions (scalar-first), direction cosine
//! matrices and aerospace 3-2-1 Euler angles.
//!
//! Conventions (binding, `docs/conventions.md`):
//! * The attitude quaternion `q = [q0, q1, q2, q3]` (scalar first, Hamilton product) is the
//!   rotation **body → NED**: `v_ned = q ⊗ v_body ⊗ q*`, i.e. it represents `C_nb`.
//! * Euler angles are the 3-2-1 sequence (yaw ψ, pitch θ, roll φ) with
//!   `C_nb = Rz(ψ) · Ry(θ) · Rx(φ)` where `R·` are the **active** elementary rotations below.
//! * Kinematics: `q̇ = ½ q ⊗ [0, ω_b]`, `ω_b = [p, q, r]` (rad/s, body axes).
//!
//! All angles are radians. Derivations are in `docs/modules/core.md` §1.

use crate::{CoreError, Mat3, Quat, Result, Vec3};
use nalgebra::{Quaternion, UnitQuaternion};

/// Threshold on `cos θ` below which [`euler321_rates`] reports gimbal lock.
/// At this value the Euler-rate kinematics amplify body rates by `1/cos θ = 1e6`.
pub const EULER_RATE_MIN_COS: f64 = 1e-6;

/// Threshold on the magnitudes `|cos(θ/2 ∓ π/4)|·√2` used by [`euler321_from_quat`] to detect
/// gimbal lock (|θ| within ≈ 1.4e-12 rad of π/2). In that branch φ is set to 0; the rotation
/// represented by the returned angles then differs from the input by at most ≈ 3e-12 rad.
pub const EULER_GIMBAL_TOL: f64 = 1e-12;

/// Active rotation about the x axis by angle `a` (rad): rotates a vector by +a following the
/// right-hand rule, `Rx(a) = [[1,0,0],[0,c,−s],[0,s,c]]`.
/// The passive (frame-change) matrix for a frame rotated by `a` is the transpose,
/// see [`frame_rot_x`].
pub fn rot_x(a: f64) -> Mat3 {
    let (s, c) = a.sin_cos();
    Mat3::new(1.0, 0.0, 0.0, 0.0, c, -s, 0.0, s, c)
}

/// Active rotation about the y axis by `a` (rad): `Ry(a) = [[c,0,s],[0,1,0],[−s,0,c]]`.
pub fn rot_y(a: f64) -> Mat3 {
    let (s, c) = a.sin_cos();
    Mat3::new(c, 0.0, s, 0.0, 1.0, 0.0, -s, 0.0, c)
}

/// Active rotation about the z axis by `a` (rad): `Rz(a) = [[c,−s,0],[s,c,0],[0,0,1]]`.
pub fn rot_z(a: f64) -> Mat3 {
    let (s, c) = a.sin_cos();
    Mat3::new(c, -s, 0.0, s, c, 0.0, 0.0, 0.0, 1.0)
}

/// Passive rotation about x: coordinates in a frame rotated by `a` about x, i.e.
/// `v_new = frame_rot_x(a) · v_old = rot_x(a)ᵀ · v_old` (Stevens–Lewis `R1(a)`).
pub fn frame_rot_x(a: f64) -> Mat3 {
    rot_x(a).transpose()
}

/// Passive rotation about y (`R2(a)`), `= rot_y(a)ᵀ`.
pub fn frame_rot_y(a: f64) -> Mat3 {
    rot_y(a).transpose()
}

/// Passive rotation about z (`R3(a)`), `= rot_z(a)ᵀ`.
pub fn frame_rot_z(a: f64) -> Mat3 {
    rot_z(a).transpose()
}

/// Body→NED quaternion from 3-2-1 Euler angles roll `phi`, pitch `theta`, yaw `psi` (rad).
///
/// `q = q_z(ψ) ⊗ q_y(θ) ⊗ q_x(φ)`, which represents `C_nb = Rz(ψ)Ry(θ)Rx(φ)`.
/// Expanded with half angles (derivation in core.md §1.2):
/// `q0 = cφcθcψ + sφsθsψ`, `q1 = sφcθcψ − cφsθsψ`, `q2 = cφsθcψ + sφcθsψ`,
/// `q3 = cφcθsψ − sφsθcψ`. Valid for all finite angles.
pub fn quat_from_euler321(phi: f64, theta: f64, psi: f64) -> Quat {
    let (sp, cp) = (0.5 * phi).sin_cos();
    let (st, ct) = (0.5 * theta).sin_cos();
    let (ss, cs) = (0.5 * psi).sin_cos();
    let q0 = cp * ct * cs + sp * st * ss;
    let q1 = sp * ct * cs - cp * st * ss;
    let q2 = cp * st * cs + sp * ct * ss;
    let q3 = cp * ct * ss - sp * st * cs;
    // Exact unit norm up to rounding; renormalise to remove it.
    UnitQuaternion::from_quaternion(Quaternion::new(q0, q1, q2, q3))
}

/// Wrap an angle to (−π, π].
pub fn wrap_pi(a: f64) -> f64 {
    let two_pi = std::f64::consts::TAU;
    let mut w = a.rem_euclid(two_pi); // [0, 2π)
    if w > std::f64::consts::PI {
        w -= two_pi;
    }
    w
}

/// 3-2-1 Euler angles `(phi, theta, psi)` (rad) of a body→NED quaternion.
///
/// Ranges: `phi ∈ (−π, π]`, `theta ∈ [−π/2, π/2]`, `psi ∈ (−π, π]`.
///
/// Method (derivation in core.md §1.3): with half angles, the quaternion components satisfy
/// `q0+q2 = A cos((ψ−φ)/2)`, `q3−q1 = A sin((ψ−φ)/2)`, `q0−q2 = B cos((ψ+φ)/2)`,
/// `q3+q1 = B sin((ψ+φ)/2)` with `A = √(1+sinθ)`, `B = √(1−sinθ)`. Hence
/// `θ = 2·atan2(A, B) − π/2` and ψ∓φ follow from `atan2`. This avoids `asin` and stays
/// accurate (rotation reproduced to ~1e-15) arbitrarily close to gimbal lock.
///
/// Gimbal lock: when `B < EULER_GIMBAL_TOL` (θ → +π/2) only ψ−φ is defined; when
/// `A < EULER_GIMBAL_TOL` (θ → −π/2) only ψ+φ is defined. In both cases this function returns
/// `phi = 0` and puts the whole defined combination into `psi`.
pub fn euler321_from_quat(q: &Quat) -> (f64, f64, f64) {
    let (q0, q1, q2, q3) = (q.w, q.i, q.j, q.k);
    let a = (q0 + q2).hypot(q3 - q1);
    let b = (q0 - q2).hypot(q3 + q1);
    let theta = 2.0 * a.atan2(b) - std::f64::consts::FRAC_PI_2;
    let (phi, psi);
    if b < EULER_GIMBAL_TOL {
        // θ = +π/2: only d = ψ − φ is observable.
        let d = 2.0 * (q3 - q1).atan2(q0 + q2);
        phi = 0.0;
        psi = wrap_pi(d);
    } else if a < EULER_GIMBAL_TOL {
        // θ = −π/2: only s = ψ + φ is observable.
        let s = 2.0 * (q3 + q1).atan2(q0 - q2);
        phi = 0.0;
        psi = wrap_pi(s);
    } else {
        let d = 2.0 * (q3 - q1).atan2(q0 + q2);
        let s = 2.0 * (q3 + q1).atan2(q0 - q2);
        psi = wrap_pi(0.5 * (s + d));
        phi = wrap_pi(0.5 * (s - d));
    }
    (phi, theta, psi)
}

/// Direction cosine matrix `C_nb` (body → NED): `v_ned = C_nb · v_body`.
pub fn dcm_nb(q: &Quat) -> Mat3 {
    q.to_rotation_matrix().into_inner()
}

/// Direction cosine matrix `C_bn = C_nbᵀ` (NED → body): `v_body = C_bn · v_ned`.
pub fn dcm_bn(q: &Quat) -> Mat3 {
    dcm_nb(q).transpose()
}

/// Scalar-first array `[q0, q1, q2, q3]` of a unit quaternion.
pub fn quat_to_array(q: &Quat) -> [f64; 4] {
    [q.w, q.i, q.j, q.k]
}

/// Unit quaternion from a scalar-first array, normalising it.
///
/// Errors: `InvalidInput` if any component is non-finite or the norm is below `1e-12`
/// (no meaningful direction).
pub fn quat_from_array(q: [f64; 4]) -> Result<Quat> {
    let mut qq = q;
    normalize_quat(&mut qq)?;
    Ok(UnitQuaternion::new_unchecked(Quaternion::new(
        qq[0], qq[1], qq[2], qq[3],
    )))
}

/// Normalise a scalar-first quaternion array in place; returns the norm before normalisation.
///
/// Used after each integrator step as a projection back onto the unit sphere
/// (conventions.md, "Attitude"). If `Σq²` overflows (or underflows) the norm is recomputed
/// with `hypot`, so large finite inputs such as `[1e200, 0, 0, 0]` are accepted. Errors: `InvalidInput` if non-finite (including a
/// norm that exceeds f64::MAX) or norm < 1e-12.
pub fn normalize_quat(q: &mut [f64; 4]) -> Result<f64> {
    // Plain √(Σq²) whenever the sum of squares is a finite normal number (the common case:
    // bit-identical to the original formula, measured ≤ 1.3 ulp vs a 60-digit oracle, whereas
    // chained hypot drifts up to 3 ulp; validation/reports/core-verification.md, re-check of
    // #24). Otherwise fall back to hypot, which avoids intermediate overflow/underflow: its
    // result is infinite only if the true norm exceeds f64::MAX, which is rejected below.
    let s = q[0] * q[0] + q[1] * q[1] + q[2] * q[2] + q[3] * q[3];
    let n = if s.is_finite() && s >= f64::MIN_POSITIVE {
        s.sqrt()
    } else {
        q[0].hypot(q[1]).hypot(q[2].hypot(q[3]))
    };
    if !n.is_finite() || n < 1e-12 {
        return Err(CoreError::InvalidInput(format!(
            "quaternion cannot be normalised (norm = {n:e})"
        )));
    }
    for c in q.iter_mut() {
        *c /= n;
    }
    Ok(n)
}

/// Hamilton product `a ⊗ b` of scalar-first quaternion arrays.
pub fn quat_mul(a: [f64; 4], b: [f64; 4]) -> [f64; 4] {
    [
        a[0] * b[0] - a[1] * b[1] - a[2] * b[2] - a[3] * b[3],
        a[0] * b[1] + a[1] * b[0] + a[2] * b[3] - a[3] * b[2],
        a[0] * b[2] - a[1] * b[3] + a[2] * b[0] + a[3] * b[1],
        a[0] * b[3] + a[1] * b[2] - a[2] * b[1] + a[3] * b[0],
    ]
}

/// Quaternion kinematics `q̇ = ½ q ⊗ [0, ω_b]` for the body→NED quaternion.
///
/// `q` scalar-first (need not be exactly unit; the formula is linear in `q`), `omega_b` the body
/// angular rate `[p, q, r]` relative to the inertial frame (rad/s, body axes). Result in 1/s.
/// Component form: `q̇0 = −½(q1 p + q2 q + q3 r)`, `q̇1 = ½(q0 p + q2 r − q3 q)`,
/// `q̇2 = ½(q0 q + q3 p − q1 r)`, `q̇3 = ½(q0 r + q1 q − q2 p)`.
pub fn quat_derivative(q: [f64; 4], omega_b: Vec3) -> [f64; 4] {
    let (p, qq, r) = (omega_b.x, omega_b.y, omega_b.z);
    [
        -0.5 * (q[1] * p + q[2] * qq + q[3] * r),
        0.5 * (q[0] * p + q[2] * r - q[3] * qq),
        0.5 * (q[0] * qq + q[3] * p - q[1] * r),
        0.5 * (q[0] * r + q[1] * qq - q[2] * p),
    ]
}

/// Euler-angle rates `[φ̇, θ̇, ψ̇]` (rad/s) from body rates `[p, q, r]` (rad/s) for the 3-2-1
/// sequence:
/// `φ̇ = p + tanθ (q sinφ + r cosφ)`, `θ̇ = q cosφ − r sinφ`, `ψ̇ = (q sinφ + r cosφ)/cosθ`.
///
/// Errors: `OutOfDomain` when `|cos θ| < EULER_RATE_MIN_COS` (gimbal lock: φ̇ and ψ̇ unbounded).
pub fn euler321_rates(phi: f64, theta: f64, omega_b: Vec3) -> Result<Vec3> {
    let ct = theta.cos();
    if ct.abs() < EULER_RATE_MIN_COS || !ct.is_finite() {
        return Err(CoreError::OutOfDomain(format!(
            "Euler-rate kinematics singular: |cos(theta)| = {:e} < {EULER_RATE_MIN_COS:e}",
            ct.abs()
        )));
    }
    let (sp, cp) = phi.sin_cos();
    let (p, q, r) = (omega_b.x, omega_b.y, omega_b.z);
    let qsr = q * sp + r * cp;
    Ok(Vec3::new(
        p + theta.sin() / ct * qsr,
        q * cp - r * sp,
        qsr / ct,
    ))
}

/// Body rates `[p, q, r]` (rad/s) from 3-2-1 Euler-angle rates `[φ̇, θ̇, ψ̇]` (rad/s):
/// `p = φ̇ − ψ̇ sinθ`, `q = θ̇ cosφ + ψ̇ cosθ sinφ`, `r = −θ̇ sinφ + ψ̇ cosθ cosφ`.
/// Defined everywhere (no singularity in this direction).
pub fn body_rates_from_euler321_rates(phi: f64, theta: f64, euler_dot: Vec3) -> Vec3 {
    let (sp, cp) = phi.sin_cos();
    let (st, ct) = theta.sin_cos();
    let (pd, td, yd) = (euler_dot.x, euler_dot.y, euler_dot.z);
    Vec3::new(
        pd - yd * st,
        td * cp + yd * ct * sp,
        -td * sp + yd * ct * cp,
    )
}

/// Rotation (quaternion) for a rotation vector `rv` (axis·angle, rad) via the exponential map:
/// `exp(rv) = [cos(|rv|/2), rv/|rv| · sin(|rv|/2)]`. Used by tests as the exact solution of
/// constant-rate kinematics: `q(t) = q(0) ⊗ exp(ω_b t)`.
pub fn quat_exp(rv: Vec3) -> Quat {
    UnitQuaternion::from_scaled_axis(rv)
}

#[cfg(test)]
mod tests {
    use super::*;
    use proptest::prelude::*;
    use std::f64::consts::{FRAC_PI_2, PI};

    fn max_abs(m: &Mat3) -> f64 {
        m.iter().fold(0.0_f64, |a, v| a.max(v.abs()))
    }

    /// Angle (rad) of the relative rotation between two quaternions.
    fn rot_dist(a: &Quat, b: &Quat) -> f64 {
        a.angle_to(b)
    }

    #[test]
    fn nalgebra_from_euler_angles_equals_our_321_cnb() {
        // Conventions.md asserts C_nb = Rz(ψ)Ry(θ)Rx(φ) equals nalgebra
        // UnitQuaternion::from_euler_angles(φ, θ, ψ). Checked against our explicit active-matrix
        // product and our half-angle quaternion. Tolerance: ~10 rounded flops per entry with
        // |entries| ≤ 1 → errors ≲ 1e-15; 1e-14 allows margin.
        let mut worst: f64 = 0.0;
        for &(phi, theta, psi) in &[
            (0.1, 0.2, 0.3),
            (-1.2, 0.7, 2.9),
            (3.0, -1.5, -2.0),
            (0.0, FRAC_PI_2, 1.0),
            (2.2, -0.3, -3.1),
        ] {
            let ours = dcm_nb(&quat_from_euler321(phi, theta, psi));
            let product = rot_z(psi) * rot_y(theta) * rot_x(phi);
            let nal = UnitQuaternion::from_euler_angles(phi, theta, psi)
                .to_rotation_matrix()
                .into_inner();
            worst = worst
                .max(max_abs(&(ours - product)))
                .max(max_abs(&(ours - nal)));
        }
        eprintln!("[measure] rotation.nalgebra_equivalence max|ΔC| = {worst:e}");
        assert!(worst < 1e-14);
    }

    #[test]
    fn dcm_matches_explicit_321_formula() {
        // Analytic C_nb entries for Rz(ψ)Ry(θ)Rx(φ), multiplied out by hand (core.md §1.2).
        let (phi, theta, psi) = (0.4_f64, -0.9_f64, 2.5_f64);
        let (sf, cf) = phi.sin_cos();
        let (st, ct) = theta.sin_cos();
        let (ss, cs) = psi.sin_cos();
        let expect = Mat3::new(
            ct * cs,
            sf * st * cs - cf * ss,
            cf * st * cs + sf * ss,
            ct * ss,
            sf * st * ss + cf * cs,
            cf * st * ss - sf * cs,
            -st,
            sf * ct,
            cf * ct,
        );
        let c = dcm_nb(&quat_from_euler321(phi, theta, psi));
        assert!(max_abs(&(c - expect)) < 1e-14);
        assert!(
            max_abs(&(dcm_bn(&quat_from_euler321(phi, theta, psi)) - expect.transpose())) < 1e-14
        );
    }

    #[test]
    fn elementary_rotations_active_and_passive() {
        // Active Rz(90°) maps x̂ to ŷ (right-hand rule); passive maps x̂ to −ŷ.
        let v = Vec3::x();
        assert!((rot_z(FRAC_PI_2) * v - Vec3::y()).norm() < 1e-15);
        assert!((frame_rot_z(FRAC_PI_2) * v + Vec3::y()).norm() < 1e-15);
        assert!((rot_x(FRAC_PI_2) * Vec3::y() - Vec3::z()).norm() < 1e-15);
        assert!((rot_y(FRAC_PI_2) * Vec3::z() - Vec3::x()).norm() < 1e-15);
        assert!((frame_rot_y(0.3) - rot_y(-0.3)).norm() < 1e-15);
        assert!((frame_rot_x(0.3) * rot_x(0.3) - Mat3::identity()).norm() < 1e-15);
    }

    #[test]
    fn quaternion_rotates_body_vector_to_ned() {
        // Pure yaw of +90°: body nose (x_b) points East in NED.
        let q = quat_from_euler321(0.0, 0.0, FRAC_PI_2);
        let v_ned = q * Vec3::x();
        assert!((v_ned - Vec3::y()).norm() < 1e-15);
        // Pure pitch of +90°: nose points up = −z_NED.
        let q = quat_from_euler321(0.0, FRAC_PI_2, 0.0);
        assert!((q * Vec3::x() + Vec3::z()).norm() < 1e-15);
        // Pure roll of +90°: right wing (y_b) points down = +z_NED.
        let q = quat_from_euler321(FRAC_PI_2, 0.0, 0.0);
        assert!((q * Vec3::y() - Vec3::z()).norm() < 1e-15);
    }

    #[test]
    fn euler_round_trip_at_and_near_gimbal_lock() {
        // Near/at θ = ±π/2 individual φ, ψ are ill-defined but the rotation must be reproduced.
        // Tolerance 1e-11 rad: gimbal branch error bound ≈ 2·EULER_GIMBAL_TOL·√2 ≈ 3e-12 plus
        // rounding (core.md §1.3).
        let mut worst: f64 = 0.0;
        for &theta in &[
            FRAC_PI_2,
            -FRAC_PI_2,
            FRAC_PI_2 - 1e-14,
            FRAC_PI_2 - 1e-11,
            FRAC_PI_2 - 1e-8,
            -FRAC_PI_2 + 1e-13,
            -FRAC_PI_2 + 1e-7,
        ] {
            for &(phi, psi) in &[(0.3, -1.1), (-2.5, 3.0), (1.0, 1.0), (PI, -PI / 3.0)] {
                let q = quat_from_euler321(phi, theta, psi);
                let (f, t, s) = euler321_from_quat(&q);
                assert!((-FRAC_PI_2..=FRAC_PI_2).contains(&t));
                let q2 = quat_from_euler321(f, t, s);
                worst = worst.max(rot_dist(&q, &q2));
            }
        }
        // Exactly at lock: φ = 0 by convention and ψ carries ψ−φ (θ=+π/2) or ψ+φ (θ=−π/2).
        let (f, _, s) = euler321_from_quat(&quat_from_euler321(0.3, FRAC_PI_2, 1.0));
        assert!(f == 0.0 && (s - 0.7).abs() < 1e-12);
        let (f, _, s) = euler321_from_quat(&quat_from_euler321(0.3, -FRAC_PI_2, 1.0));
        assert!(f == 0.0 && (s - 1.3).abs() < 1e-12);
        eprintln!("[measure] rotation.gimbal_round_trip max angle error = {worst:e} rad");
        assert!(worst < 1e-11);
    }

    #[test]
    fn euler_rates_singular_and_inverse() {
        assert!(matches!(
            euler321_rates(0.1, FRAC_PI_2, Vec3::new(0.1, 0.2, 0.3)),
            Err(CoreError::OutOfDomain(_))
        ));
        let (phi, theta) = (0.7, -0.4);
        let w = Vec3::new(0.3, -0.2, 0.5);
        let ed = euler321_rates(phi, theta, w).unwrap();
        let w2 = body_rates_from_euler321_rates(phi, theta, ed);
        assert!((w - w2).norm() < 1e-15);
    }

    #[test]
    fn euler_rates_match_finite_difference_of_exact_attitude() {
        // Independent check: attitude under constant body rate is exactly q(t) = q0 ⊗ exp(ω t).
        // Central difference of the extracted Euler angles (h = 1e-5 s, truncation error
        // ~h²·|d³E/dt³|/6 ≈ 1e-11 for rates O(1), rounding ~ε/h ≈ 1e-11) vs euler321_rates.
        // Tolerance 1e-8 rad/s.
        let q0 = quat_from_euler321(0.3, 0.5, -1.2);
        let w = Vec3::new(0.4, -0.3, 0.7);
        let t = 0.8;
        let h = 1e-5;
        let att = |tt: f64| {
            let (f, th, s) = euler321_from_quat(&(q0 * quat_exp(w * tt)));
            Vec3::new(f, th, s)
        };
        let fd = (att(t + h) - att(t - h)) / (2.0 * h);
        let e = att(t);
        let an = euler321_rates(e.x, e.y, w).unwrap();
        assert!((fd - an).norm() < 1e-8, "fd {fd:?} analytic {an:?}");
    }

    #[test]
    fn quat_derivative_matches_hamilton_product() {
        let q = quat_to_array(&quat_from_euler321(0.2, -0.3, 1.4));
        let w = Vec3::new(0.5, -1.0, 2.0);
        let prod = quat_mul(q, [0.0, w.x, w.y, w.z]);
        let d = quat_derivative(q, w);
        for i in 0..4 {
            assert!((d[i] - 0.5 * prod[i]).abs() < 1e-15);
        }
        // nalgebra's Hamilton product agrees with ours.
        let a = quat_from_euler321(0.1, 0.2, 0.3);
        let b = quat_from_euler321(-0.4, 0.5, 2.0);
        let ab = quat_to_array(&(a * b));
        let ours = quat_mul(quat_to_array(&a), quat_to_array(&b));
        for i in 0..4 {
            assert!((ab[i] - ours[i]).abs() < 1e-15);
        }
    }

    #[test]
    fn normalisation_errors() {
        assert!(normalize_quat(&mut [0.0; 4]).is_err());
        assert!(normalize_quat(&mut [f64::NAN, 0.0, 0.0, 1.0]).is_err());
        let mut q = [2.0, 0.0, 0.0, 0.0];
        assert_eq!(normalize_quat(&mut q).unwrap(), 2.0);
        assert_eq!(q, [1.0, 0.0, 0.0, 0.0]);
        assert!(quat_from_array([0.0, 0.0, 0.0, 0.0]).is_err());
    }

    fn arb_quat() -> impl Strategy<Value = Quat> {
        // Uniform-ish random rotations from 4 components in [-1,1] (rejecting tiny norms).
        (-1.0..1.0f64, -1.0..1.0f64, -1.0..1.0f64, -1.0..1.0f64)
            .prop_filter("norm", |(a, b, c, d)| a * a + b * b + c * c + d * d > 1e-3)
            .prop_map(|(a, b, c, d)| quat_from_array([a, b, c, d]).unwrap())
    }

    proptest! {
        #![proptest_config(ProptestConfig::with_cases(2000))]

        #[test]
        fn prop_dcm_orthonormal_det_one(q in arb_quat()) {
            // Rounding-only error: entries are sums of ≤ 4 products of unit-bounded numbers.
            // Tolerance 1e-14 (≈ 45 ε).
            let c = dcm_nb(&q);
            let e = c.transpose() * c - Mat3::identity();
            prop_assert!(max_abs(&e) < 1e-14);
            prop_assert!((c.determinant() - 1.0).abs() < 1e-14);
        }

        #[test]
        fn prop_quat_euler_quat_round_trip(q in arb_quat()) {
            // Rotation reproduced to rounding; 1e-12 rad allows the gimbal branch bound
            // (≤ 3e-12 rad, reached only within 1e-12 of lock — negligible probability here).
            let (f, t, s) = euler321_from_quat(&q);
            prop_assert!((-PI..=PI).contains(&f) && (-FRAC_PI_2..=FRAC_PI_2).contains(&t)
                && (-PI..=PI).contains(&s));
            let q2 = quat_from_euler321(f, t, s);
            prop_assert!(rot_dist(&q, &q2) < 1e-12);
        }

        #[test]
        fn prop_euler_quat_euler_round_trip(
            phi in -3.1..3.1f64, theta in -1.55..1.55f64, psi in -3.1..3.1f64
        ) {
            // Away from lock (|θ| ≤ 1.55 → cosθ ≥ 0.02) angles are well conditioned:
            // error ≲ ε / cosθ ≈ 1e-14; tolerance 1e-12.
            let (f, t, s) = euler321_from_quat(&quat_from_euler321(phi, theta, psi));
            prop_assert!((f - phi).abs() < 1e-12);
            prop_assert!((t - theta).abs() < 1e-12);
            prop_assert!((s - psi).abs() < 1e-12);
        }
    }
}
