//! Rigid-body verification: torque-free invariants, ballistic motion, quaternion norm.
mod common;
use aeroforge_core::Vec3;
use aeroforge_dynamics::mass::{Inertia, MassProperties};
use aeroforge_dynamics::sim::{InputSchedule, SimOptions, simulate_with, state_from_euler};
use aeroforge_dynamics::{AircraftDynamicsModel, Integrator, Telemetry};
use common::*;

fn body() -> AircraftDynamicsModel {
    // Asymmetric body with all products of inertia non-zero (exercises full J and J⁻¹).
    AircraftDynamicsModel::new_rigid_body(
        "torque-free",
        MassProperties {
            mass: 10.0,
            cg_struct: [0.0; 3],
            inertia: Inertia {
                ixx: 2.0,
                iyy: 3.0,
                izz: 4.0,
                ixy: 0.1,
                ixz: 0.3,
                iyz: -0.05,
            },
        },
        vec![],
    )
    .unwrap()
}

fn run(
    m: &AircraftDynamicsModel,
    env: &dyn aeroforge_dynamics::Environment,
    x0: &[f64],
    dt: f64,
    t: f64,
    renorm: bool,
) -> Telemetry {
    let sched = InputSchedule::constant(vec![]);
    simulate_with(
        m,
        env,
        &sched,
        x0,
        &SimOptions {
            dt,
            duration: t,
            integrator: Integrator::Rk4,
            output_every: 1,
            renormalize_quaternion: renorm,
            stop_below_altitude: None,
            error_estimate: false,
        },
    )
    .unwrap()
}

fn row(t: &Telemetry, i: usize) -> Vec<f64> {
    [
        "pN", "pE", "pD", "u", "v", "w", "q0", "q1", "q2", "q3", "p", "q", "r",
    ]
    .iter()
    .map(|n| t.get(n).unwrap()[i])
    .collect()
}

fn invariants(m: &AircraftDynamicsModel, x: &[f64]) -> (f64, Vec3) {
    let w = v3(x, 10);
    let jw = m.inertia() * w;
    (0.5 * w.dot(&jw), quat(x) * jw)
}

#[test]
fn torque_free_invariants_and_order() {
    let m = body();
    let env = space_env();
    let x0 = state_from_euler(
        &m,
        [0.0; 3],
        [0.0; 3],
        [0.2, -0.4, 1.0],
        [0.8, -0.5, 0.6],
        &[],
    );
    let (e0, h0) = invariants(&m, &x0);
    let tf = 10.0;
    // Tolerance (fixed before running): RK4 global error ≈ C·T·|ω|⁵·dt⁴ with |ω| ≈ 1.1 rad/s,
    // T = 10 s, dt = 0.01 → ≈ 1.6e-7·C; we require relative invariant errors ≤ 1e-6.
    let tel = run(&m, &env, &x0, 0.01, tf, true);
    let mut max_e: f64 = 0.0;
    let mut max_h: f64 = 0.0;
    for i in 0..tel.len() {
        let (e, h) = invariants(&m, &row(&tel, i));
        max_e = max_e.max((e - e0).abs() / e0);
        max_h = max_h.max((h - h0).norm() / h0.norm());
    }
    println!(
        "torque-free dt=0.01: max rel energy err {max_e:.3e}, max rel |H_ned| err {max_h:.3e}"
    );
    assert!(max_e <= 1e-6 && max_h <= 1e-6);

    // Observed order of the final-state error vs a dt/16 reference. Expected 4 (RK4); the
    // quaternion projection is an O(local error) smooth correction and does not change it.
    // Acceptance band [3.5, 4.5] (asymptotic regime: |ω|dt ≤ 0.022).
    let xref = row(
        &run(&m, &env, &x0, 0.000625, tf, true),
        (tf / 0.000625) as usize,
    );
    let err = |dt: f64| {
        let t = run(&m, &env, &x0, dt, tf, true);
        let x = row(&t, (tf / dt).round() as usize);
        x.iter()
            .zip(&xref)
            .map(|(a, b)| (a - b).abs())
            .fold(0.0, f64::max)
    };
    let (e1, e2, e3) = (err(0.02), err(0.01), err(0.005));
    let (p1, p2) = ((e1 / e2).log2(), (e2 / e3).log2());
    println!(
        "torque-free state error: dt=0.02 {e1:.3e}, 0.01 {e2:.3e}, 0.005 {e3:.3e}; order {p1:.3}, {p2:.3}"
    );
    assert!((3.5..=4.5).contains(&p1) && (3.5..=4.5).contains(&p2));
}

#[test]
fn quaternion_norm_drift_bounded() {
    let m = body();
    let env = space_env();
    let x0 = state_from_euler(
        &m,
        [0.0; 3],
        [0.0; 3],
        [0.2, -0.4, 1.0],
        [0.8, -0.5, 0.6],
        &[],
    );
    // With projection: stored quaternions are unit to a few ulp. Bound 1e-15 (≈ 4.5 ε).
    let tel = run(&m, &env, &x0, 0.01, 60.0, true);
    let mut max_dev: f64 = 0.0;
    for i in 0..tel.len() {
        let x = row(&tel, i);
        let n = (x[6] * x[6] + x[7] * x[7] + x[8] * x[8] + x[9] * x[9]).sqrt();
        max_dev = max_dev.max((n - 1.0).abs());
    }
    // Per-step projection size: for constant ω, RK4 changes the norm by ≈ y⁶/144 per step with
    // y = |ω|dt/2 ≈ 5.5e-3 (≈ 2e-16); with varying ω the local error is O(dt⁵) ≈ 1e-10·C.
    // Bound 1e-12 per step.
    println!(
        "quaternion: max stored |‖q‖−1| = {max_dev:.3e}; max per-step projection = {:.3e}",
        tel.max_quat_norm_error
    );
    assert!(max_dev <= 1e-15);
    assert!(tel.max_quat_norm_error <= 1e-12);
    // Without projection the drift over 60 s is the accumulated per-step error: ≤ 6000·1e-12.
    let tel = run(&m, &env, &x0, 0.01, 60.0, false);
    println!(
        "quaternion without projection: max |‖q‖−1| over 60 s = {:.3e}",
        tel.max_quat_norm_error
    );
    assert!(tel.max_quat_norm_error <= 6e-9);
}

#[test]
fn ballistic_matches_analytic_gravity_solution() {
    let m = body();
    let env = vacuum_g_env();
    let g = aeroforge_core::constants::G0;
    let p0 = [100.0, -50.0, -1000.0];
    let analytic = |x0: &[f64], t: f64| {
        let v0 = quat(x0) * v3(x0, 3);
        Vec3::from(p0) + v0 * t + Vec3::new(0.0, 0.0, 0.5 * g * t * t)
    };
    // Case 1: no rotation. v̇_b = C_bn g is constant → p(t) is quadratic, which RK4 integrates
    // exactly; only rounding remains: bound N·ε·|p| ≈ 1000·2.2e-16·2000 ≈ 4.4e-10 m → 1e-8 m.
    let x0 = state_from_euler(&m, p0, [50.0, 3.0, -10.0], [0.1, 0.2, 0.3], [0.0; 3], &[]);
    let tel = run(&m, &env, &x0, 0.01, 10.0, true);
    let mut e1: f64 = 0.0;
    for i in 0..tel.len() {
        let t = tel.get("t").unwrap()[i];
        e1 = e1.max((v3(&row(&tel, i), 0) - analytic(&x0, t)).norm());
    }
    // Case 2: tumbling body (ω ≠ 0): the body-axis velocity rotates, the NED trajectory must
    // not. RK4 error ≈ C·T·|v|·|ω|⁴·dt⁴ ≈ 10·50·0.15·1e-8 ≈ 7.5e-7·C m → bound 1e-5 m.
    let x0r = state_from_euler(
        &m,
        p0,
        [50.0, 3.0, -10.0],
        [0.1, 0.2, 0.3],
        [0.3, -0.2, 0.5],
        &[],
    );
    let mut e2: f64 = 0.0;
    let tel = run(&m, &env, &x0r, 0.01, 10.0, true);
    for i in 0..tel.len() {
        let t = tel.get("t").unwrap()[i];
        e2 = e2.max((v3(&row(&tel, i), 0) - analytic(&x0r, t)).norm());
    }
    println!("ballistic: max position error non-rotating {e1:.3e} m, tumbling {e2:.3e} m");
    assert!(e1 <= 1e-8);
    assert!(e2 <= 1e-5);
}
