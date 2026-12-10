//! Independent verification (verifier, not the implementer) of the equations of motion, the
//! implicit α̇ solve, the force elements and the linearisation, against the independent
//! reference right-hand side in `verify_ref/mod.rs`.
//!
//! TOLERANCES (fixed in writing before the first run; see
//! validation/reports/dynamics-verification.md §1):
//! * T-RHS: |ẋ_impl − ẋ_ref|_i ≤ 1e-10 · max(1, s_i), s_i = magnitude of the terms summed in
//!   component i (the two codes evaluate the same formulas in a different order, so only
//!   rounding × the conditioning of J should separate them).
//! * T-AD1: implicit α̇ vs the reference secant solve: ≤ 1e-10 · max(1, |α̇|).
//! * T-AD2: α̇ vs a central difference of α along ẋ (h = 1e-5 s; truncation O(h²) ≈ 1e-10):
//!   ≤ 1e-7 rad/s.
//! * T-LIN: A, B of `linearize_at` vs the verifier's own central-difference Jacobian of the
//!   reference RHS (own Euler↔quaternion map, own step h = 1e-5·max(1,|x|)):
//!   |ΔA_ij| ≤ 1e-6·(1 + |A_ij|); same for B; every eigenvalue matched within 1e-6·(1 + |λ|).
#![recursion_limit = "512"]
mod verify_ref;

use aeroforge_dynamics::environment::{
    AtmosphereModel, GravityModel, StandardEnvironment, WindModel,
};
use aeroforge_dynamics::{
    AircraftDynamicsModel, LinearizeOptions, ModelSpec, VelocityStates, flags, linearize_at,
};
use serde_json::json;
use verify_ref::*;

/// A random model exercising every element type except aero tables: derivative aero (with α̇
/// terms and a 3-D moment-reference offset), a tilted, offset engine with torque, a tilted,
/// offset rotor with polar inertia, and buoyancy with an offset centre. All controls ideal.
fn random_model(rng: &mut Rng) -> ModelSpec {
    let ii = random_inertia(rng);
    let cg = [rng.u(1.0, 3.0), rng.u(-0.1, 0.1), rng.u(-0.2, 0.2)];
    let mut r = || rng.u(-1.0, 1.0);
    let mrp = [cg[0] + 0.4 * r(), cg[1] + 0.2 * r(), cg[2] + 0.3 * r()];
    let axis = {
        let a = [-1.0, 0.1 * r(), 0.15 * r()];
        let n = norm(a);
        [a[0] / n, a[1] / n, a[2] / n]
    };
    let raxis = {
        let a = [0.2 * r(), 0.1 * r(), 1.0];
        let n = norm(a);
        [a[0] / n, a[1] / n, a[2] / n]
    };
    let rot = if r() > 0.0 {
        "right_handed"
    } else {
        "left_handed"
    };
    let z12 = vec![0.0; 12];
    let s = json!({
        "schema": "aeroforge.dynamics_model/1",
        "name": "verify-random",
        "reference": {"S": 16.0, "b": 11.0, "cbar": 1.5, "moment_ref_struct": mrp},
        "mass": {"mass": 1000.0 + 500.0 * r(), "cg_struct": cg,
                 "inertia": {"ixx": ii[0], "iyy": ii[1], "izz": ii[2], "ixy": ii[3], "ixz": ii[4], "iyz": ii[5]}},
        "controls": [
            {"name": "elevator"}, {"name": "aileron"}, {"name": "rudder"},
            {"name": "throttle", "default": 0.5}, {"name": "omega_1", "default": 400.0}
        ],
        "elements": [
            {"type": "derivatives", "derivatives": {
                "CL0": 0.2 + 0.1 * r(), "CL_alpha": 4.8 + r(), "CL_q": 4.0 + r(), "CL_alphadot": 1.5 + r(),
                "CD0": 0.03, "CD_alpha": 0.1 * r(), "CD_k": 0.05,
                "CY_beta": -0.3 + 0.1 * r(), "CY_p": 0.05 * r(), "CY_r": 0.2 + 0.05 * r(),
                "Cl_beta": -0.09 + 0.02 * r(), "Cl_p": -0.45 + 0.1 * r(), "Cl_r": 0.1 + 0.05 * r(),
                "Cm0": 0.03 * r(), "Cm_alpha": -0.8 + 0.2 * r(), "Cm_q": -12.0 + 2.0 * r(), "Cm_alphadot": -5.0 + r(),
                "Cn_beta": 0.07 + 0.02 * r(), "Cn_p": -0.03 + 0.02 * r(), "Cn_r": -0.1 + 0.03 * r(),
                "controls": {
                    "elevator": {"CL": 0.4, "CD": 0.02 * r(), "CY": 0.01 * r(), "Cl": 0.01 * r(), "Cm": -1.2, "Cn": 0.01 * r()},
                    "aileron": {"CL": 0.01 * r(), "CD": 0.01 * r(), "CY": 0.02 * r(), "Cl": -0.18, "Cn": 0.01 * r(), "Cm": 0.01 * r()},
                    "rudder": {"CL": 0.0, "CD": 0.01 * r(), "CY": 0.19, "Cl": 0.015, "Cm": 0.01 * r(), "Cn": -0.07}
                },
                "validity": {"alpha": [-1.0, 1.0], "beta": [-1.0, 1.0], "mach": [0.0, 0.9]}
            }},
            {"type": "propulsion_table", "table": {
                "schema": "aeroforge.propulsion_table/1",
                "engines": [{"id": "e1",
                    "position_struct": [cg[0] - 2.0, 0.3 * r(), 0.2 * r()],
                    "thrust_axis_struct": axis,
                    "axes": {"throttle": [0.0, 0.4, 1.0], "airspeed": [0.0, 100.0], "altitude": [0.0, 4000.0]},
                    // multilinear data f = (t-dependent, piecewise) ⊗ affine in V and h
                    "thrust": [0.0, 0.0, 0.0, 0.0, 1200.0, 900.0, 1000.0, 700.0, 3000.0, 2400.0, 2600.0, 2000.0],
                    "fuel_flow": z12.clone(), "power_draw": z12.clone(),
                    "torque": [0.0, 0.0, 0.0, 0.0, 40.0, 30.0, 35.0, 25.0, 90.0, 70.0, 80.0, 60.0]}]}},
            {"type": "rotor", "id": "r1", "hub_struct": [cg[0] + 0.5 * r(), 0.8 * r(), 0.5 + 0.2 * r()],
             "axis_struct": raxis, "rotation": rot, "radius": 0.6, "blades": 3, "chord": 0.06,
             "lift_slope": 5.7, "cd0": 0.011, "kappa": 1.15, "twist": -0.15, "collective": 0.3,
             "omega": {"control": "omega_1"}, "polar_inertia": 0.4, "mu_max": 10.0},
            {"type": "buoyancy", "volume": 0.5 + 0.2 * r(),
             "center_struct": [cg[0] + 0.3 * r(), 0.1 * r(), cg[2] + 0.5 + 0.2 * r()]}
        ]
    });
    serde_json::from_value(s).unwrap()
}

fn env_with_wind(w: [f64; 3]) -> StandardEnvironment {
    StandardEnvironment {
        atmosphere: AtmosphereModel::Us1976 { delta_t: 5.0 },
        gravity: GravityModel::InverseSquare,
        wind: Some(WindModel::Constant { wind_ned: w }),
    }
}

/// Random state inside the aero validity box (|α|, |β| < 0.6), with a slightly non-unit raw
/// quaternion (‖q‖ ∈ [0.995, 1.005]) to check that C_nb normalises and q̇ is linear in raw q.
fn random_state(rng: &mut Rng) -> Vec<f64> {
    let v = rng.u(20.0, 90.0);
    let (a, b) = (rng.u(-0.5, 0.5), rng.u(-0.5, 0.5));
    let q = quat321(rng.u(-3.0, 3.0), rng.u(-1.4, 1.4), rng.u(-3.0, 3.0));
    let k = rng.u(0.995, 1.005);
    vec![
        rng.u(-500.0, 500.0),
        rng.u(-500.0, 500.0),
        -rng.u(50.0, 6000.0),
        v * a.cos() * b.cos(),
        v * b.sin(),
        v * a.sin() * b.cos(),
        q[0] * k,
        q[1] * k,
        q[2] * k,
        q[3] * k,
        rng.u(-1.5, 1.5),
        rng.u(-1.0, 1.0),
        rng.u(-1.0, 1.0),
    ]
}

fn random_controls(rng: &mut Rng) -> Vec<f64> {
    vec![
        rng.u(-0.3, 0.3),
        rng.u(-0.3, 0.3),
        rng.u(-0.3, 0.3),
        rng.u(0.0, 1.0),
        rng.u(200.0, 600.0),
    ]
}

#[test]
fn verify_rhs_matches_independent_reference_at_random_states() {
    let mut rng = Rng(0x5EED_0001);
    let mut worst: f64 = 0.0;
    let mut worst_ad: f64 = 0.0;
    let n_cases = 400;
    for case in 0..n_cases {
        let spec = random_model(&mut rng);
        let m = AircraftDynamicsModel::from_spec(spec.clone()).unwrap();
        let wind = [rng.u(-15.0, 15.0), rng.u(-15.0, 15.0), rng.u(-3.0, 3.0)];
        let env = env_with_wind(wind);
        let x = random_state(&mut rng);
        let u = random_controls(&mut rng);
        let ev = m.evaluate(&env, 0.0, &x, &u);
        let rf = ref_rhs(&spec, &env, &x, &u);
        for i in 0..13 {
            let e = (ev.xdot[i] - rf.xdot[i]).abs() / rf.scale[i].max(1.0);
            worst = worst.max(e);
            assert!(
                e <= 1e-10,
                "case {case} component {i}: impl {} ref {} (scaled err {e:.3e})",
                ev.xdot[i],
                rf.xdot[i]
            );
        }
        let e_ad = (ev.alpha_dot - rf.alpha_dot).abs() / rf.alpha_dot.abs().max(1.0);
        worst_ad = worst_ad.max(e_ad);
        assert!(
            e_ad <= 1e-10,
            "case {case}: alpha_dot impl {} ref {}",
            ev.alpha_dot,
            rf.alpha_dot
        );
        // specific force (load factors) and α/β
        for k in 0..3 {
            let sf = [
                ev.specific_force_b.x,
                ev.specific_force_b.y,
                ev.specific_force_b.z,
            ];
            assert!((sf[k] - rf.specific_force[k]).abs() <= 1e-10 * rf.scale[3 + k].max(1.0));
        }
        assert!((ev.alpha - rf.alpha).abs() <= 1e-13 && (ev.beta - rf.beta).abs() <= 1e-13);
    }
    println!(
        "T-RHS: {n_cases} random models/states/controls/winds: max scaled |Δẋ| = {worst:.3e} (tol 1e-10); \
         max rel |Δα̇| = {worst_ad:.3e} (tol 1e-10)"
    );
}

/// α̇ reported by the model equals dα/dt along the trajectory: central difference of α over
/// x ± h·ẋ (the state moves along its own derivative; commands fixed; wind constant).
#[test]
fn verify_alpha_dot_equals_time_derivative_of_alpha() {
    let mut rng = Rng(0x5EED_0002);
    let mut worst: f64 = 0.0;
    for _ in 0..100 {
        let spec = random_model(&mut rng);
        let m = AircraftDynamicsModel::from_spec(spec.clone()).unwrap();
        let env = env_with_wind([rng.u(-15.0, 15.0), rng.u(-15.0, 15.0), 0.0]);
        let mut x = random_state(&mut rng);
        // unit quaternion here (the trajectory of a raw non-unit q is not a physical motion)
        let n = (x[6] * x[6] + x[7] * x[7] + x[8] * x[8] + x[9] * x[9]).sqrt();
        for v in &mut x[6..10] {
            *v /= n;
        }
        let u = random_controls(&mut rng);
        let ev = m.evaluate(&env, 0.0, &x, &u);
        let h = 1e-5;
        let alpha_at = |s: f64| {
            let xs: Vec<f64> = (0..13).map(|i| x[i] + s * ev.xdot[i]).collect();
            m.evaluate(&env, 0.0, &xs, &u).alpha
        };
        let fd = (alpha_at(h) - alpha_at(-h)) / (2.0 * h);
        let e = (fd - ev.alpha_dot).abs();
        worst = worst.max(e);
        assert!(
            e <= 1e-7,
            "alpha_dot {} vs d(alpha)/dt {fd} (|Δ| = {e:.3e})",
            ev.alpha_dot
        );
    }
    println!("T-AD2: max |α̇ − dα/dt (FD)| over 100 cases = {worst:.3e} rad/s (tol 1e-7)");
}

// ---------------------------------------------------------------------------------------------
// Linearisation cross-check
// ---------------------------------------------------------------------------------------------

/// Verifier's own 12-state map: x_e = [pN,pE,pD, (u,v,w)|(V,α,β), φ,θ,ψ, p,q,r].
fn own_f12(
    spec: &ModelSpec,
    env: &StandardEnvironment,
    xe: &[f64],
    u: &[f64],
    wind_axes: bool,
) -> Vec<f64> {
    use aeroforge_dynamics::Environment;
    let q = quat321(xe[6], xe[7], xe[8]);
    let cbn = tr(&dcm_nb(q));
    let mut x = vec![0.0; 13];
    x[..3].copy_from_slice(&xe[..3]);
    if wind_axes {
        let (vv, a, b) = (xe[3], xe[4], xe[5]);
        let p = aeroforge_core::Vec3::new(xe[0], xe[1], xe[2]);
        let w = env.wind_ned(0.0, &p);
        let wb = mv(&cbn, [w.x, w.y, w.z]);
        let vr = [
            vv * a.cos() * b.cos() + wb[0],
            vv * b.sin() + wb[1],
            vv * a.sin() * b.cos() + wb[2],
        ];
        x[3..6].copy_from_slice(&vr);
    } else {
        x[3..6].copy_from_slice(&xe[3..6]);
    }
    x[6..10].copy_from_slice(&q);
    x[10..13].copy_from_slice(&xe[9..12]);
    let r = ref_rhs(spec, env, &x, u);
    let mut f = vec![0.0; 12];
    f[..3].copy_from_slice(&r.xdot[..3]);
    if wind_axes {
        let (vr, vd) = (r.v_rel, r.v_rel_dot);
        let vt = norm(vr);
        let vdot = dot(vr, vd) / vt;
        let uw = (vr[0] * vr[0] + vr[2] * vr[2]).sqrt();
        // β = atan2(v, √(u²+w²)): β̇ = (uw·v̇ − v·(u u̇ + w ẇ)/uw) / V²
        let bdot = (uw * vd[1] - vr[1] * (vr[0] * vd[0] + vr[2] * vd[2]) / uw) / (vt * vt);
        f[3] = vdot;
        f[4] = r.alpha_dot;
        f[5] = bdot;
    } else {
        f[3..6].copy_from_slice(&r.xdot[3..6]);
    }
    let er = euler_rates(xe[6], xe[7], [xe[9], xe[10], xe[11]]);
    f[6..9].copy_from_slice(&er);
    f[9..12].copy_from_slice(&r.xdot[10..13]);
    f
}

fn own_jacobians(
    spec: &ModelSpec,
    env: &StandardEnvironment,
    xe: &[f64],
    u: &[f64],
    wind_axes: bool,
) -> (Vec<Vec<f64>>, Vec<Vec<f64>>) {
    let n = 12;
    let mut a = vec![vec![0.0; n]; n];
    let mut b = vec![vec![0.0; u.len()]; n];
    for j in 0..n {
        let h = 1e-5 * xe[j].abs().max(1.0);
        let mut xp = xe.to_vec();
        let mut xm = xe.to_vec();
        xp[j] += h;
        xm[j] -= h;
        let fp = own_f12(spec, env, &xp, u, wind_axes);
        let fm = own_f12(spec, env, &xm, u, wind_axes);
        for i in 0..n {
            a[i][j] = (fp[i] - fm[i]) / (xp[j] - xm[j]);
        }
    }
    for j in 0..u.len() {
        let h = 1e-5 * u[j].abs().max(1.0);
        let mut up = u.to_vec();
        let mut um = u.to_vec();
        up[j] += h;
        um[j] -= h;
        let fp = own_f12(spec, env, xe, &up, wind_axes);
        let fm = own_f12(spec, env, xe, &um, wind_axes);
        for i in 0..n {
            b[i][j] = (fp[i] - fm[i]) / (up[j] - um[j]);
        }
    }
    (a, b)
}

#[test]
fn verify_linearisation_against_own_jacobian_body_and_wind_axes() {
    let mut rng = Rng(0x5EED_0003);
    for case in 0..6 {
        let spec = random_model(&mut rng);
        let m = AircraftDynamicsModel::from_spec(spec.clone()).unwrap();
        let env = env_with_wind([rng.u(-10.0, 10.0), rng.u(-10.0, 10.0), rng.u(-1.0, 1.0)]);
        // A general (non-equilibrium) operating point away from θ = ±90° and from the rotor's
        // zero-thrust switch (checked through the flags and λ margin below).
        let (phi, theta, psi) = (rng.u(-0.8, 0.8), rng.u(-0.6, 0.6), rng.u(-3.0, 3.0));
        let q = quat321(phi, theta, psi);
        let vv = rng.u(40.0, 70.0);
        let (a, b) = (rng.u(-0.15, 0.15), rng.u(-0.15, 0.15));
        let x0 = vec![
            10.0,
            -20.0,
            -1500.0,
            vv * a.cos() * b.cos(),
            vv * b.sin(),
            vv * a.sin() * b.cos(),
            q[0],
            q[1],
            q[2],
            q[3],
            rng.u(-0.3, 0.3),
            rng.u(-0.3, 0.3),
            rng.u(-0.3, 0.3),
        ];
        let u0 = vec![0.02, -0.01, 0.015, 0.6, 600.0];
        let ev = m.evaluate(&env, 0.0, &x0, &u0);
        // Round-5 verifier (report §16.6): `ROTOR_CL_MAX_DEFAULT_LOW_RE` (added in round 3,
        // threshold raised to Re_75 = 2.5·10⁶ in round 4) is advisory: it changes no force or
        // moment, so it does not make this operating point non-smooth. This rotor (no
        // `cl_max`, Re_75 ≈ 9.7·10⁵) carries it. The precondition still rejects every flag
        // that marks a clamp, switch or singularity; the bitwise check below shows that the
        // flag does not touch ẋ here.
        assert_eq!(
            ev.flags & !(flags::ROTOR_VALIDITY | flags::ROTOR_CL_MAX_DEFAULT_LOW_RE),
            0,
            "case {case}: flags {:b}",
            ev.flags
        );
        if ev.flags & flags::ROTOR_CL_MAX_DEFAULT_LOW_RE != 0 {
            let mut explicit: ModelSpec = spec.clone();
            for e in &mut explicit.elements {
                if let aeroforge_dynamics::model::ElementSpec::Rotor(r) = e {
                    r.cl_max = Some(aeroforge_dynamics::rotor::DEFAULT_CL_MAX);
                }
            }
            let me = AircraftDynamicsModel::from_spec(explicit).unwrap();
            let ee = me.evaluate(&env, 0.0, &x0, &u0);
            assert_eq!(ee.xdot, ev.xdot, "case {case}: the advisory flag changed ẋ");
            assert_eq!(
                ee.flags,
                ev.flags & !flags::ROTOR_CL_MAX_DEFAULT_LOW_RE,
                "case {case}"
            );
        }
        for wind_axes in [false, true] {
            let opts = LinearizeOptions {
                velocity: if wind_axes {
                    VelocityStates::Wind
                } else {
                    VelocityStates::Body
                },
                step_study: false,
                ..LinearizeOptions::default()
            };
            let lm = linearize_at(&m, &env, &x0, &u0, &opts).unwrap();
            // own x_e from x0, own Euler extraction
            let (ph, th, ps) = euler321(&dcm_nb([x0[6], x0[7], x0[8], x0[9]]));
            let mut xe = vec![x0[0], x0[1], x0[2], x0[3], x0[4], x0[5], ph, th, ps];
            if wind_axes {
                let r = ref_rhs(&spec, &env, &x0, &u0);
                xe[3] = r.airspeed;
                xe[4] = r.alpha;
                xe[5] = r.beta;
            }
            xe.extend_from_slice(&x0[10..13]);
            for (i, (p, q)) in xe.iter().zip(lm.x0.iter()).enumerate() {
                assert!(
                    (p - q).abs() <= 1e-12 * p.abs().max(1.0),
                    "x_e[{i}] {p} vs {q}"
                );
            }
            let (ao, bo) = own_jacobians(&spec, &env, &xe, &u0, wind_axes);
            let mut worst_a: f64 = 0.0;
            let mut worst_b: f64 = 0.0;
            for i in 0..12 {
                for j in 0..12 {
                    let e = (lm.a[(i, j)] - ao[i][j]).abs() / (1.0 + ao[i][j].abs());
                    worst_a = worst_a.max(e);
                    assert!(
                        e <= 1e-6,
                        "case {case} wind={wind_axes} A[{},{}]: impl {} own {}",
                        lm.state_names[i],
                        lm.state_names[j],
                        lm.a[(i, j)],
                        ao[i][j]
                    );
                }
                for j in 0..u0.len() {
                    let e = (lm.b[(i, j)] - bo[i][j]).abs() / (1.0 + bo[i][j].abs());
                    worst_b = worst_b.max(e);
                    assert!(
                        e <= 1e-6,
                        "case {case} wind={wind_axes} B[{},{}]: impl {} own {}",
                        lm.state_names[i],
                        lm.input_names[j],
                        lm.b[(i, j)],
                        bo[i][j]
                    );
                }
            }
            // eigenvalues
            let own = nalgebra::DMatrix::from_fn(12, 12, |i, j| ao[i][j]);
            let ev_own = own.complex_eigenvalues();
            let ev_imp = lm.a.clone().complex_eigenvalues();
            let mut worst_l: f64 = 0.0;
            for l in ev_imp.iter() {
                let dmin = ev_own
                    .iter()
                    .map(|k| (l - k).norm())
                    .fold(f64::INFINITY, f64::min);
                worst_l = worst_l.max(dmin / (1.0 + l.norm()));
            }
            assert!(worst_l <= 1e-6, "eigenvalue mismatch {worst_l:.3e}");
            println!(
                "T-LIN case {case} {}: max rel |ΔA| {worst_a:.2e}, |ΔB| {worst_b:.2e}, eig {worst_l:.2e} (tol 1e-6)",
                if wind_axes { "wind" } else { "body" }
            );
        }
    }
}
