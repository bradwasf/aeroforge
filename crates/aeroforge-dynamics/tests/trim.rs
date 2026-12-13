//! Trim verification.
mod common;
use aeroforge_core::constants::G0;
use aeroforge_dynamics::model::ElementSpec;
use aeroforge_dynamics::sim::{InputSchedule, SimOptions, simulate_with};
use aeroforge_dynamics::trim::{Lateral, TrimSpec};
use aeroforge_dynamics::{AircraftDynamicsModel, DynamicsError, Integrator, TrimResult, trim};
use common::*;

/// Trim tolerance used throughout (scaled residual 2-norm: accelerations / g0 and rad/s²).
const TOL: f64 = 1e-10;

fn sim60(m: &AircraftDynamicsModel, r: &TrimResult) -> aeroforge_dynamics::Telemetry {
    let sched = InputSchedule::constant(r.controls.iter().map(|(_, v)| *v).collect());
    simulate_with(
        m,
        &std_env(),
        &sched,
        &r.state,
        &SimOptions {
            dt: 0.01,
            duration: 60.0,
            integrator: Integrator::Rk4,
            output_every: 10,
            renormalize_quaternion: true,
            stop_below_altitude: None,
            error_estimate: false,
        },
    )
    .unwrap()
}

fn max_dev(t: &aeroforge_dynamics::Telemetry, ch: &str) -> f64 {
    let d = t.get(ch).unwrap();
    d.iter().map(|v| (v - d[0]).abs()).fold(0.0, f64::max)
}

#[test]
fn straight_level_trim_and_60s_steady() {
    let m = ga();
    let r = trim(&m, &std_env(), &TrimSpec::straight_level(50.0, 1000.0)).unwrap();
    println!(
        "level trim: alpha {:.6} rad, elevator {:.6} rad, throttle {:.6}, residual {:.3e}, iterations {}",
        r.alpha,
        r.control("elevator").unwrap(),
        r.control("throttle").unwrap(),
        r.residual_norm,
        r.iterations
    );
    assert!(r.residual_norm <= TOL);
    assert!(r.saturated.is_empty() && r.flags == 0);
    // Symmetric aircraft: lateral controls and angles are zero (rounding).
    assert!(r.beta.abs() < 1e-9 && r.phi.abs() < 1e-12);
    assert!(r.control("aileron").unwrap().abs() < 1e-9);
    assert!((r.theta - r.alpha).abs() < 1e-12); // γ = 0
    // Unaccelerated flight: specific force = −g, so body-axis load factors are
    // (n_x, n_z) = (sin θ, cos θ) and |n| = 1 (analytic; trim tolerance + rounding → 1e-9).
    // (An earlier version of this test wrongly expected n_z = 1; corrected, see validation report.)
    assert!((r.load_factors[0] - r.theta.sin()).abs() < 1e-9);
    assert!((r.load_factors[2] - r.theta.cos()).abs() < 1e-9);
    // 60 s simulation from trim (RK4, dt = 0.01, 17 states incl. actuators).
    // Drift bound (fixed before running): the trim residual (≤ 1e-10·g0 m/s², ≤ 1e-10 rad/s²)
    // acts as a constant forcing; all modes of this aircraft are stable (see linear tests), so the
    // response is bounded by |r|·T·O(1) ≈ 1e-9·60 = 6e-8 in velocity. RK4 at an equilibrium adds
    // only O(dt·|r|). Bounds: V 1e-6 m/s, α/θ/φ 1e-7 rad, altitude 1e-4 m.
    let t = sim60(&m, &r);
    let (dv, da, dth, dph, dh) = (
        max_dev(&t, "airspeed"),
        max_dev(&t, "alpha"),
        max_dev(&t, "theta"),
        max_dev(&t, "phi"),
        max_dev(&t, "altitude"),
    );
    println!(
        "level 60 s drift: V {dv:.2e} m/s, alpha {da:.2e}, theta {dth:.2e}, phi {dph:.2e} rad, h {dh:.2e} m"
    );
    assert!(dv < 1e-6 && da < 1e-7 && dth < 1e-7 && dph < 1e-7 && dh < 1e-4);
    assert_eq!(t.any_flags, 0);
}

#[test]
fn climb_and_descent_trim() {
    let m = ga();
    for gamma in [0.06, -0.05] {
        let r = trim(&m, &std_env(), &TrimSpec::climb(50.0, 1000.0, gamma)).unwrap();
        assert!(r.residual_norm <= TOL);
        // γ reproduced (exact up to the solver tolerance) and θ = α + γ for β = φ = 0.
        assert!((r.gamma - gamma).abs() < 1e-9);
        assert!((r.theta - r.alpha - gamma).abs() < 1e-9);
        // A climb is only an exact steady state if the density does not change with altitude,
        // so the 60 s check uses a uniform atmosphere with the US 1976 values at 1000 m (the
        // trim is recomputed in that environment). Then ḣ = V sin γ exactly; drift bound as in
        // the level case: 1e-4 m over 60 s. (An earlier version used US 1976 with a 1 % bound
        // that had no derivation; replaced — see validation report.)
        let a = aeroforge_dynamics::environment::us1976_sample(1000.0, 0.0);
        let env = aeroforge_dynamics::StandardEnvironment {
            atmosphere: aeroforge_dynamics::environment::AtmosphereModel::Constant {
                density: a.density,
                speed_of_sound: a.speed_of_sound,
                temperature: a.temperature,
                pressure: a.pressure,
            },
            ..std_env()
        };
        let r = trim(&m, &env, &TrimSpec::climb(50.0, 1000.0, gamma)).unwrap();
        let sched = InputSchedule::constant(r.control_vector(&m));
        let t = simulate_with(
            &m,
            &env,
            &sched,
            &r.state,
            &SimOptions {
                dt: 0.01,
                duration: 60.0,
                integrator: Integrator::Rk4,
                output_every: 10,
                renormalize_quaternion: true,
                stop_below_altitude: None,
                error_estimate: false,
            },
        )
        .unwrap();
        let h = t.get("altitude").unwrap();
        let dh = h[h.len() - 1] - h[0];
        let expect = 50.0 * gamma.sin() * 60.0;
        println!(
            "climb γ={gamma}: Δh = {dh:.9} m (analytic {expect:.9}), throttle {:.5}",
            r.control("throttle").unwrap()
        );
        assert!((dh - expect).abs() < 1e-4);
        // Informational: the same trim in US 1976 (density varies along the climb).
        let r = trim(&m, &std_env(), &TrimSpec::climb(50.0, 1000.0, gamma)).unwrap();
        let t = sim60(&m, &r);
        let h = t.get("altitude").unwrap();
        println!(
            "  (US 1976, not asserted) Δh = {:.6} m",
            h[h.len() - 1] - h[0]
        );
    }
}

#[test]
fn coordinated_turn_relations() {
    let m = ga();
    for spec in [
        TrimSpec::turn_bank(50.0, 1000.0, 30f64.to_radians()),
        TrimSpec::turn_rate(50.0, 1000.0, 0.1),
    ] {
        let r = trim(&m, &std_env(), &spec).unwrap();
        assert!(r.residual_norm <= TOL);
        let e = m.evaluate(&std_env(), 0.0, &r.state, &r.control_vector(&m));
        // Coordination: zero body lateral specific force (trim residual).
        assert!(e.specific_force_b.y.abs() < 1e-9 * G0);
        // Velocity-axis bank μ: with f ⟂ v (steady level turn) and f_y = 0, f lies along −z_w,
        // so exactly n = 1/cos μ and ψ̇ = g tan μ / V (constant g = g0 here).
        let c_bw = aeroforge_core::frames::dcm_body_from_wind(r.alpha, r.beta);
        let c_nw = aeroforge_core::rotation::dcm_nb(&quat(&r.state)) * c_bw;
        let mu = c_nw[(2, 1)].atan2(c_nw[(2, 2)]);
        let n = e.specific_force_b.norm() / G0;
        println!(
            "turn: phi {:.6} mu {:.6} rad, n {:.9} (1/cos mu {:.9}, 1/cos phi {:.9}), psi_dot {:.9} (g tan mu/V {:.9}, g tan phi/V {:.9})",
            r.phi,
            mu,
            n,
            1.0 / mu.cos(),
            1.0 / r.phi.cos(),
            r.psi_dot,
            G0 * mu.tan() / r.airspeed,
            G0 * r.phi.tan() / r.airspeed
        );
        // Exact relations, tolerance 1e-8 relative (trim tolerance 1e-10 plus rounding).
        assert!((n - 1.0 / mu.cos()).abs() < 1e-8 * n);
        assert!((r.psi_dot - G0 * mu.tan() / r.airspeed).abs() < 1e-8 * r.psi_dot.abs());
        // Euler-bank form: φ differs from μ by O(α²/2 + |αβ|) (Stevens & Lewis turn-coordination
        // constraint: tan φ = tan μ / cos α for β = γ = 0); with α ≈ 0.06 rad this is < 0.5 %.
        // Tolerance 1 % relative.
        assert!((n - 1.0 / r.phi.cos()).abs() < 0.01 * n);
        assert!((r.psi_dot - G0 * r.phi.tan() / r.airspeed).abs() < 0.01 * r.psi_dot.abs());
        // 60 s in the turn: air-relative quantities stay steady (same bound rationale as the
        // level case); heading advances at ψ̇.
        let t = sim60(&m, &r);
        let (dv, da, db, dph) = (
            max_dev(&t, "airspeed"),
            max_dev(&t, "alpha"),
            max_dev(&t, "beta"),
            max_dev(&t, "phi"),
        );
        println!("turn 60 s drift: V {dv:.2e}, alpha {da:.2e}, beta {db:.2e}, phi {dph:.2e}");
        assert!(dv < 1e-6 && da < 1e-7 && db < 1e-7 && dph < 1e-7);
    }
}

#[test]
fn zero_sideslip_lateral_option() {
    let m = ga();
    let mut s = TrimSpec::straight_level(50.0, 1000.0);
    s.lateral = Lateral::ZeroSideslip;
    let r = trim(&m, &std_env(), &s).unwrap();
    assert!(r.residual_norm <= TOL && r.beta.abs() < 1e-10);
}

#[test]
fn saturation_and_failure_are_reported() {
    // Throttle position limit 0.3 (narrower than the table axis): level flight needs ≈ 0.38.
    let mut spec = ga_spec();
    spec.controls[3].max = Some(0.3);
    let m = AircraftDynamicsModel::from_spec(spec).unwrap();
    let s = TrimSpec::straight_level(50.0, 1000.0);
    match trim(&m, &std_env(), &s) {
        Err(DynamicsError::TrimFailed { reason, .. }) => {
            println!("expected saturation error: {reason}");
            assert!(reason.contains("throttle"));
        }
        other => panic!("expected saturation error, got {other:?}"),
    }
    let mut s2 = s.clone();
    s2.allow_saturation = true;
    let r = trim(&m, &std_env(), &s2).unwrap();
    assert_eq!(r.saturated, vec!["throttle".to_string()]);
    // Infeasible: a steep climb needs more thrust than the table's maximum (the throttle axis
    // ends at 1 and is clamped, never extrapolated) → no equilibrium; reason names the flag.
    let m = ga();
    match trim(&m, &std_env(), &TrimSpec::climb(50.0, 1000.0, 0.3)) {
        Err(DynamicsError::TrimFailed { reason, .. }) => {
            println!("expected infeasible: {reason}");
            assert!(reason.contains("propulsion_clamped"));
        }
        other => panic!("expected failure, got {other:?}"),
    }
    // Physically impossible: hover of a fixed-wing aircraft (horizontal thrust, no lift).
    assert!(matches!(
        trim(&m, &std_env(), &TrimSpec::hover(1000.0)),
        Err(DynamicsError::TrimFailed { .. })
    ));
    // Invalid spec.
    assert!(matches!(
        trim(&m, &std_env(), &TrimSpec::straight_level(-1.0, 0.0)),
        Err(DynamicsError::InvalidInput(_))
    ));
}

#[test]
fn quadrotor_hover_trim() {
    let m = quad();
    let r = trim(&m, &std_env(), &TrimSpec::hover(100.0)).unwrap();
    println!(
        "quad hover: omegas {:?}, residual {:.3e}",
        r.controls, r.residual_norm
    );
    assert!(r.residual_norm <= TOL && !r.underdetermined);
    // Symmetry: equal rotor speeds; thrust sum = weight; attitude level (analytic).
    let w: Vec<f64> = r.controls.iter().map(|(_, v)| *v).collect();
    for v in &w {
        assert!((v - w[0]).abs() < 1e-6 * w[0]);
    }
    let e = m.evaluate(&std_env(), 0.0, &r.state, &w);
    assert!((e.thrust - 1.5 * G0).abs() < 1e-9 * 1.5 * G0);
    assert!(r.phi.abs() < 1e-10 && r.theta.abs() < 1e-10);
}

#[test]
fn hexacopter_underdetermined_trim_uses_least_squares() {
    // Six rotors (alternating sense) → 6 speeds + θ + φ = 8 unknowns for 6 equations.
    let mut spec =
        serde_json::from_str::<aeroforge_dynamics::ModelSpec>(&data("academic_quad.json")).unwrap();
    let proto = match &spec.elements[0] {
        ElementSpec::Rotor(r) => r.clone(),
        _ => unreachable!(),
    };
    let ctrl = spec.controls[0].clone();
    spec.elements.clear();
    spec.controls.clear();
    for i in 0..6 {
        let a = i as f64 * std::f64::consts::PI / 3.0;
        let mut r = proto.clone();
        r.id = format!("rotor_{i}");
        r.hub_struct = [0.3 * a.cos(), 0.3 * a.sin(), 0.0];
        r.rotation = if i % 2 == 0 {
            aeroforge_dynamics::rotor::RotationSense::RightHanded
        } else {
            aeroforge_dynamics::rotor::RotationSense::LeftHanded
        };
        r.omega = aeroforge_dynamics::rotor::Param::Control {
            control: format!("w{i}"),
        };
        spec.elements.push(ElementSpec::Rotor(r));
        let mut c = ctrl.clone();
        c.name = format!("w{i}");
        spec.controls.push(c);
    }
    spec.mass.mass = 2.2;
    let m = AircraftDynamicsModel::from_spec(spec).unwrap();
    let r = trim(&m, &std_env(), &TrimSpec::hover(0.0)).unwrap();
    println!(
        "hex hover (LM): residual {:.3e}, iterations {}",
        r.residual_norm, r.iterations
    );
    assert!(r.underdetermined && r.residual_norm <= TOL);
    let e = m.evaluate(&std_env(), 0.0, &r.state, &r.control_vector(&m));
    assert!((e.thrust - 2.2 * G0).abs() < 1e-8 * 2.2 * G0);
}

#[test]
fn trim_error_estimates_reported() {
    // Numerical error estimate: |J⁺r| (actual) must not exceed the tolerance sensitivity tol·‖row(J⁺)‖ when
    // ‖r‖ ≤ tol (Cauchy–Schwarz), and both must be finite with a finite condition number.
    let m = ga();
    let r = trim(&m, &std_env(), &TrimSpec::turn_bank(50.0, 1000.0, 0.5)).unwrap();
    println!("trim condition number {:.3e}", r.jacobian_condition);
    for ((n, e), (_, s)) in r
        .unknown_error_estimate
        .iter()
        .zip(&r.unknown_tolerance_sensitivity)
    {
        println!("  {n}: error estimate {e:.2e}, tolerance sensitivity {s:.2e}");
        assert!(e.is_finite() && s.is_finite() && *e <= *s * (1.0 + 1e-9));
    }
    assert!(r.jacobian_condition.is_finite());
}
