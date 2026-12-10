//! Rotor (BEMT, momentum theory) and buoyancy verification.
mod common;
use aeroforge_core::Vec3;
use aeroforge_core::constants::G0;
use aeroforge_dynamics::model::ElementSpec;
use aeroforge_dynamics::rotor::{BuoyancySpec, Param, RotorElement, RotorSpec};
use aeroforge_dynamics::sim::state_from_euler;
use aeroforge_dynamics::{AircraftDynamicsModel, flags};
use common::*;

fn rotor_spec() -> RotorSpec {
    match &serde_json::from_str::<aeroforge_dynamics::ModelSpec>(&data("academic_quad.json"))
        .unwrap()
        .elements[0]
    {
        ElementSpec::Rotor(r) => (**r).clone(),
        _ => unreachable!(),
    }
}

fn ideal_rotor() -> RotorElement {
    let mut s = rotor_spec();
    s.kappa = 1.0;
    s.cd0 = 0.0;
    s.collective = Param::Value(0.25);
    s.omega = Param::Value(600.0);
    RotorElement::new(&s, &|_| Ok(0), &Vec3::zeros()).unwrap()
}

#[test]
fn ideal_hover_power_matches_momentum_theory() {
    // Momentum theory (analytic): ideal hover power P = T^{3/2}/√(2ρA). With κ = 1 and
    // cd0 = 0 the element's power must equal it to rounding (tolerance 1e-12 relative).
    let r = ideal_rotor();
    let rho = 1.225;
    for omega in [300.0, 600.0, 900.0] {
        let st = r.operating_point(rho, omega, 0.25, 0.0, 0.0);
        let p_mt = st.thrust.powf(1.5) / (2.0 * rho * r.disk_area()).sqrt();
        println!(
            "hover Ω={omega}: T {:.6} N, P {:.6} W, momentum theory {:.6} W",
            st.thrust, st.power, p_mt
        );
        assert!(!st.invalid);
        assert!((st.power - p_mt).abs() < 1e-12 * p_mt);
    }
}

#[test]
fn bemt_solution_satisfies_both_theories_in_climb() {
    // At the returned inflow λ the blade-element thrust C_T = (σa/2)(θ0/3 + θtw/4 − λ/2)
    // (independently evaluated here) and the momentum result v_i = −Vc/2 + √((Vc/2)² + v_h²),
    // v_h = √(T/(2ρA)), must both hold (rounding: 1e-12 relative).
    let s = rotor_spec();
    let r = ideal_rotor();
    let (rho, omega, theta0) = (1.1, 650.0, 0.22);
    for vc in [0.0, 2.0, 5.0] {
        let st = r.operating_point(rho, omega, theta0, vc, 0.0);
        let vt = omega * s.radius;
        let ct_bet =
            r.solidity() * s.lift_slope / 2.0 * (theta0 / 3.0 + s.twist / 4.0 - st.lambda / 2.0);
        assert!((st.ct - ct_bet).abs() < 1e-12 * ct_bet);
        assert!((st.thrust - ct_bet * rho * r.disk_area() * vt * vt).abs() < 1e-12 * st.thrust);
        let vh = (st.thrust / (2.0 * rho * r.disk_area())).sqrt();
        let vi_mt = -vc / 2.0 + ((vc / 2.0).powi(2) + vh * vh).sqrt();
        assert!((st.v_induced - vi_mt).abs() < 1e-12 * vi_mt);
        // ideal power in climb P = T (Vc + v_i)
        assert!((st.power - st.thrust * (vc + st.v_induced)).abs() < 1e-12 * st.power);
    }
    // Thrust decreases with climb speed at fixed pitch (analytic: λ increases with λc).
    let t0 = r.operating_point(rho, omega, theta0, 0.0, 0.0).thrust;
    let t1 = r.operating_point(rho, omega, theta0, 5.0, 0.0).thrust;
    assert!(t1 < t0);
}

#[test]
fn rotor_validity_flags() {
    let r = ideal_rotor();
    // Descent inside the vortex-ring range (−2 v_h ≤ Vc < 0) is flagged.
    let st = r.operating_point(1.225, 600.0, 0.25, -1.0, 0.0);
    assert!(st.invalid);
    // Edgewise flight above μ_max = 0.1 is flagged.
    let st = r.operating_point(1.225, 600.0, 0.25, 0.0, 0.2 * 600.0 * 0.12);
    assert!(st.invalid);
    // Zero rotor speed: no thrust, no torque, no NaN.
    let st = r.operating_point(1.225, 0.0, 0.25, 0.0, 0.0);
    assert!(st.thrust == 0.0 && st.torque == 0.0);
}

#[test]
fn rotor_reaction_torque_and_gyro_signs() {
    // Single right-handed rotor with thrust axis up (structural +z → body −z): spin vector along
    // −z_b; aerodynamic drag torque opposes the spin, so the motor's reaction on the airframe is
    // along +z_b·Q·(−1)·(−1)... = −s·Q·u_b with s = +1, u_b = (0,0,−1) → +Q about body z
    // (nose right). A left-handed rotor gives the opposite sign.
    let mut spec: aeroforge_dynamics::ModelSpec =
        serde_json::from_str(&data("academic_quad.json")).unwrap();
    spec.elements.truncate(1);
    if let ElementSpec::Rotor(r) = &mut spec.elements[0] {
        r.hub_struct = [0.0, 0.0, 0.0];
        r.polar_inertia = 0.0;
    }
    let m = AircraftDynamicsModel::from_spec(spec.clone()).unwrap();
    let c = vec![600.0; 4];
    let x = state_from_euler(&m, [0.0, 0.0, -10.0], [0.0; 3], [0.0; 3], [0.0; 3], &c);
    let e = m.evaluate(&std_env(), 0.0, &x, &c);
    assert!(e.force_b.z < 0.0, "thrust must point up (−z body)");
    assert!(
        e.moment_b.z > 0.0,
        "right-handed rotor (CCW from above) yaws the airframe nose right"
    );
    assert!((e.moment_b.z - e.power / 600.0).abs() < 1e-12 * e.moment_b.z);
    if let ElementSpec::Rotor(r) = &mut spec.elements[0] {
        r.rotation = aeroforge_dynamics::rotor::RotationSense::LeftHanded;
        r.polar_inertia = 1e-3;
    }
    let m = AircraftDynamicsModel::from_spec(spec).unwrap();
    let e = m.evaluate(&std_env(), 0.0, &x, &c);
    assert!(e.moment_b.z < 0.0);
    // Gyroscopic: h = I_p Ω s u_b = 1e-3·600·(−1)·(0,0,−1) = (0,0,0.6); with p = 1 rad/s,
    // M = −ω × h = −(1,0,0) × (0,0,0.6) = (0, 0.6, 0) (analytic).
    let mut xr = x.clone();
    xr[10] = 1.0;
    let e2 = m.evaluate(&std_env(), 0.0, &xr, &c);
    let dm = e2.moment_b - e.moment_b;
    assert!((dm - Vec3::new(0.0, 0.6, 0.0)).norm() < 1e-9, "{dm:?}");
}

#[test]
fn quad_yaw_torques_cancel_and_differential_speed_yaws() {
    let m = quad();
    let c = vec![600.0; 4];
    let x = state_from_euler(&m, [0.0, 0.0, -10.0], [0.0; 3], [0.0; 3], [0.0; 3], &c);
    let e = m.evaluate(&std_env(), 0.0, &x, &c);
    assert!(e.moment_b.norm() < 1e-12);
    assert!(e.flags & flags::ROTOR_VALIDITY == 0);
    // Speed up the right-handed rotors (1, 3): net reaction yaw is positive (nose right).
    let c2 = vec![620.0, 600.0, 620.0, 600.0];
    let e = m.evaluate(&std_env(), 0.0, &x, &c2);
    assert!(e.moment_b.z > 0.0);
    // Front rotor (1, body +x) faster: pitch-up moment (positive M).
    let c3 = vec![620.0, 600.0, 600.0, 600.0];
    let e = m.evaluate(&std_env(), 0.0, &x, &c3);
    assert!(e.moment_b.y > 0.0);
}

#[test]
fn buoyancy_neutral_and_restoring() {
    // Neutral buoyancy: ρ(h)·Vol = m → zero vertical acceleration (analytic).
    let rho = aeroforge_dynamics::environment::us1976_sample(500.0, 0.0).density;
    let mass = 100.0;
    let mut spec: aeroforge_dynamics::ModelSpec =
        serde_json::from_str(&data("academic_quad.json")).unwrap();
    spec.controls.clear();
    spec.mass.mass = mass;
    spec.mass.inertia.ixx = 50.0;
    spec.mass.inertia.iyy = 60.0;
    spec.mass.inertia.izz = 70.0;
    spec.elements = vec![ElementSpec::Buoyancy(BuoyancySpec {
        id: "envelope".into(),
        volume: mass / rho,
        center_struct: [0.0, 0.0, 2.0], // 2 m above the CG
    })];
    let m = AircraftDynamicsModel::from_spec(spec).unwrap();
    let x = state_from_euler(&m, [0.0, 0.0, -500.0], [0.0; 3], [0.0; 3], [0.0; 3], &[]);
    let e = m.evaluate(&std_env(), 0.0, &x, &[]);
    assert!(e.xdot[5].abs() < 1e-12 * G0);
    // Pitched nose-up θ = 0.2 rad with CB above CG: restoring (nose-down) moment
    // M = −Vol ρ g · d · sin θ (analytic pendulum) with d = 2 m.
    let x = state_from_euler(
        &m,
        [0.0, 0.0, -500.0],
        [0.0; 3],
        [0.0, 0.2, 0.0],
        [0.0; 3],
        &[],
    );
    let e = m.evaluate(&std_env(), 0.0, &x, &[]);
    let expect = -mass * G0 * 2.0 * 0.2_f64.sin();
    assert!((e.moment_b.y - expect).abs() < 1e-9 * expect.abs());
}
