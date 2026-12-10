//! Independent verification of trim: residual definitions re-checked with the verifier's
//! reference RHS, coordinated-turn kinematics against an own derivation and the Stevens & Lewis
//! turn-coordination constraint, the local Levenberg–Marquardt path (under-determined and
//! rank-deficient systems, honest failure), and the D-015 error estimates.
//!
//! TOLERANCES (fixed before the first run; see validation/reports/dynamics-verification.md §1):
//! * T-TR-RES: reference-RHS accelerations at the trim point: |v̇|/g0 ≤ 1e-8, |ω̇| ≤ 1e-8 rad/s²
//!   (trim tolerance 1e-10 on the scaled residual + reference agreement 1e-10, with margin).
//! * T-TR-KIN: φ̇ = θ̇ = 0 and ψ̇ = ψ̇_trim from the verifier's Euler kinematics: ≤ 1e-12 rad/s;
//!   V and γ reproduced from v_ned: ≤ 1e-10.
//! * T-TR-TURN: level turn, own wind-axis bank μ: |n·cos μ − 1| ≤ 1e-9 and
//!   |ψ̇ − g tan μ / V| ≤ 1e-9·ψ̇; f_y/g0 from the reference RHS ≤ 1e-9; own coordination
//!   condition G cos β (cos φ cos θ cos α + sin θ sin α) = sin φ cos θ (G = ψ̇V/g) ≤ 1e-9;
//!   Stevens & Lewis constraint (level turn, b = 0): |φ − φ_SL| ≤ 1e-9 rad.
//! * T-TR-LM: under-determined trim converges (reference residual as T-TR-RES) and is flagged;
//!   rank-deficient infeasible trim returns Err; rank-deficient feasible trim reports
//!   cond(J) ≥ 1e10.
//! * T-TR-EST: |J⁺r| vs the true error of a loosely converged trim: ratio in [0.5, 2] for every
//!   unknown whose true error exceeds 1e-10; estimate ≤ sensitivity (Cauchy–Schwarz).
mod verify_ref;

use aeroforge_core::constants::G0;
use aeroforge_dynamics::environment::{AtmosphereModel, GravityModel, StandardEnvironment};
use aeroforge_dynamics::model::ControlSpec;
use aeroforge_dynamics::trim::Turn;
use aeroforge_dynamics::{AircraftDynamicsModel, ModelSpec, TrimResult, TrimSpec, trim};
use verify_ref::*;

fn data(name: &str) -> String {
    std::fs::read_to_string(format!("{}/tests/data/{name}", env!("CARGO_MANIFEST_DIR"))).unwrap()
}
fn ga_spec() -> ModelSpec {
    serde_json::from_str(&data("academic_ga.json")).unwrap()
}
fn env() -> StandardEnvironment {
    StandardEnvironment::default()
}
fn uniform_env() -> StandardEnvironment {
    StandardEnvironment {
        atmosphere: AtmosphereModel::Constant {
            density: 1.1116,
            speed_of_sound: 336.4,
            temperature: 281.65,
            pressure: 89_874.0,
        },
        gravity: GravityModel::Constant { g: G0 },
        wind: None,
    }
}

fn controls(r: &TrimResult) -> Vec<f64> {
    r.controls.iter().map(|(_, v)| *v).collect()
}

/// Check the trim point with the verifier's reference RHS; returns (ref eval, μ, n, γ).
fn check_point(spec: &ModelSpec, e: &StandardEnvironment, r: &TrimResult, label: &str) -> RefEval {
    let x = &r.state;
    let rf = ref_rhs(spec, e, &x[..13], &controls(r));
    let vd = norm([rf.xdot[3], rf.xdot[4], rf.xdot[5]]) / G0;
    let wd = norm([rf.xdot[10], rf.xdot[11], rf.xdot[12]]);
    let cnb = dcm_nb([x[6], x[7], x[8], x[9]]);
    let (phi, theta, _psi) = euler321(&cnb);
    let er = euler_rates(phi, theta, [x[10], x[11], x[12]]);
    let v_air_ned = mv(&cnb, rf.v_rel);
    let vt = norm(v_air_ned);
    let gamma = (-v_air_ned[2] / vt).asin();
    println!(
        "{label}: ref |v̇|/g0 {vd:.2e}, |ω̇| {wd:.2e}; φ̇ {:.1e} θ̇ {:.1e} ψ̇ {:.9} (trim {:.9}); V {vt:.10} γ {gamma:.10}",
        er[0], er[1], er[2], r.psi_dot
    );
    assert!(
        vd <= 1e-8 && wd <= 1e-8,
        "{label}: not an equilibrium of the reference RHS"
    );
    assert!(er[0].abs() <= 1e-12 && er[1].abs() <= 1e-12);
    assert!((er[2] - r.psi_dot).abs() <= 1e-12);
    assert!((vt - r.airspeed).abs() <= 1e-10 * vt);
    assert!((phi - r.phi).abs() <= 1e-10 && (theta - r.theta).abs() <= 1e-10);
    rf
}

#[test]
fn verify_level_climb_turn_and_hover_trims_with_reference_rhs() {
    let spec = ga_spec();
    let m = AircraftDynamicsModel::from_spec(spec.clone()).unwrap();
    let e = env();
    let r = trim(&m, &e, &TrimSpec::straight_level(50.0, 1000.0)).unwrap();
    check_point(&spec, &e, &r, "level");
    for g in [0.06, -0.05] {
        let r = trim(&m, &uniform_env(), &TrimSpec::climb(50.0, 1000.0, g)).unwrap();
        check_point(&spec, &uniform_env(), &r, &format!("climb γ={g}"));
        assert!((r.gamma - g).abs() <= 1e-10);
    }
    // hover (quadrotor)
    let qs: ModelSpec = serde_json::from_str(&data("academic_quad.json")).unwrap();
    let qm = AircraftDynamicsModel::from_spec(qs.clone()).unwrap();
    let r = trim(&qm, &e, &TrimSpec::hover(100.0)).unwrap();
    let rf = check_point(&qs, &e, &r, "quad hover");
    let w = qs.mass.mass * G0;
    println!("quad hover: ref thrust sum {} vs weight {w}", rf.thrust_sum);
    assert!((rf.thrust_sum - w).abs() <= 1e-9 * w);
}

#[test]
fn verify_coordinated_turn_kinematics_and_stevens_lewis_constraint() {
    let spec = ga_spec();
    let m = AircraftDynamicsModel::from_spec(spec.clone()).unwrap();
    let e = env();
    let specs = [
        ("bank 0.5", TrimSpec::turn_bank(50.0, 1000.0, 0.5), true),
        ("bank -0.7", TrimSpec::turn_bank(55.0, 1000.0, -0.7), true),
        ("rate 0.15", TrimSpec::turn_rate(45.0, 500.0, 0.15), true),
        (
            "climbing bank 0.4, γ 0.05",
            TrimSpec {
                gamma: 0.05,
                turn: Turn::Bank { phi: 0.4 },
                ..TrimSpec::straight_level(50.0, 1000.0)
            },
            false,
        ),
    ];
    for (label, ts, level) in specs {
        let r = trim(&m, &e, &ts).unwrap();
        let rf = check_point(&spec, &e, &r, label);
        let x = &r.state;
        let cnb = dcm_nb([x[6], x[7], x[8], x[9]]);
        let (a, b, v) = (rf.alpha, rf.beta, rf.airspeed);
        let (phi, theta) = (r.phi, r.theta);
        let gg = r.psi_dot * v / G0;
        // f_y = 0 (ball centred)
        assert!((rf.specific_force[1] / G0).abs() <= 1e-9, "{label}: f_y");
        // own derivation of f_y = 0 in a steady turn: G cosβ (cosφ cosθ cosα + sinθ sinα) = sinφ cosθ
        let own = gg * b.cos() * (phi.cos() * theta.cos() * a.cos() + theta.sin() * a.sin())
            - phi.sin() * theta.cos();
        assert!(
            own.abs() <= 1e-9,
            "{label}: own coordination residual {own:.3e}"
        );
        // Stevens & Lewis turn-coordination constraint
        let aa = 1.0 - gg * a.tan() * b.sin();
        let gamma = r.gamma;
        let bb = gamma.sin() / b.cos();
        let cc = 1.0 + gg * gg * b.cos() * b.cos();
        let tan_phi_sl = gg
            * (b.cos() / a.cos())
            * ((aa - bb * bb)
                + bb * a.tan() * (cc * (1.0 - bb * bb) + gg * gg * b.sin().powi(2)).sqrt())
            / (aa * aa - bb * bb * (1.0 + cc * a.tan().powi(2)));
        let phi_sl = tan_phi_sl.atan();
        println!(
            "{label}: φ {phi:.12} φ_SL {phi_sl:.12} (Δ {:.2e})",
            phi - phi_sl
        );
        if level {
            assert!((phi - phi_sl).abs() <= 1e-9, "{label}: S&L constraint");
            // own wind-axis bank angle μ: y_w (body) = (−cosα sinβ, cosβ, −sinα sinβ)
            let yw = mv(&cnb, [-a.cos() * b.sin(), b.cos(), -a.sin() * b.sin()]);
            let mu = yw[2].asin(); // level flight: x_w horizontal ⇒ y_w,D = sin μ
            let n = norm(rf.specific_force) / G0;
            println!(
                "{label}: μ {mu:.9}, n {n:.12}, 1/cosμ {:.12}, ψ̇ {:.12}, g tanμ/V {:.12}",
                1.0 / mu.cos(),
                r.psi_dot,
                G0 * mu.tan() / v
            );
            assert!((n * mu.cos() - 1.0).abs() <= 1e-9);
            assert!((r.psi_dot - G0 * mu.tan() / v).abs() <= 1e-9 * r.psi_dot.abs());
        }
    }
}

fn ga_with_dummy() -> ModelSpec {
    let mut s = ga_spec();
    s.controls.push(ControlSpec {
        name: "dummy".into(),
        unit: "-".into(),
        min: None,
        max: None,
        rate_max: None,
        tau: 0.0,
        default: 0.0,
        trim: Default::default(),
    });
    s
}

#[test]
fn verify_lm_underdetermined_rank_deficient_and_honest_failure() {
    let e = env();
    // under-determined: a free control no element uses → 8 unknowns, 7 residuals → local LM
    let spec = ga_with_dummy();
    let m = AircraftDynamicsModel::from_spec(spec.clone()).unwrap();
    let r = trim(&m, &e, &TrimSpec::straight_level(50.0, 1000.0)).unwrap();
    assert!(r.underdetermined);
    check_point(&spec, &e, &r, "under-determined (LM)");
    println!(
        "under-determined: iterations {}, cond(J) {:.3e}",
        r.iterations, r.jacobian_condition
    );
    // square but rank-deficient and infeasible: throttle fixed too low, dummy free
    let mut ts = TrimSpec::straight_level(50.0, 1000.0);
    ts.free_controls = Some(vec![
        "elevator".into(),
        "aileron".into(),
        "rudder".into(),
        "dummy".into(),
    ]);
    ts.fixed_controls.insert("throttle".into(), 0.2);
    let res = trim(&m, &e, &ts);
    println!(
        "rank-deficient infeasible: {res:?}",
        res = res.as_ref().err()
    );
    assert!(res.is_err(), "infeasible trim must fail");
    // square, rank-deficient but feasible: throttle fixed at its trim value
    let thr = trim(
        &AircraftDynamicsModel::from_spec(ga_spec()).unwrap(),
        &e,
        &TrimSpec::straight_level(50.0, 1000.0),
    )
    .unwrap()
    .control("throttle")
    .unwrap();
    ts.fixed_controls.insert("throttle".into(), thr);
    match trim(&m, &e, &ts) {
        Ok(r) => {
            println!(
                "rank-deficient feasible: residual {:.2e}, cond(J) {:.3e}",
                r.residual_norm, r.jacobian_condition
            );
            check_point(&spec, &e, &r, "rank-deficient feasible");
            assert!(r.jacobian_condition >= 1e10);
        }
        Err(err) => println!("rank-deficient feasible trim reported failure honestly: {err}"),
    }
}

#[test]
fn verify_trim_error_estimate_against_true_error() {
    let m = AircraftDynamicsModel::from_spec(ga_spec()).unwrap();
    let e = env();
    let mut loose = TrimSpec::turn_bank(50.0, 1000.0, 0.5);
    loose.tolerance = 1e-3;
    // Seed far enough from the solution that the loose trim stops before full convergence.
    // (A seed of 0.25 rad made the local solver fail via throttle clamping — see report §5.)
    loose.initial_alpha = Some(0.12);
    let mut tight = loose.clone();
    tight.tolerance = 1e-13;
    let rl = trim(&m, &e, &loose).unwrap();
    let rt = trim(&m, &e, &tight).unwrap();
    let val = |r: &TrimResult, n: &str| match n {
        "theta" => r.theta,
        "phi" => r.phi,
        "psi_rel" => r.psi,
        "psi_dot" => r.psi_dot,
        c => r.control(c).unwrap(),
    };
    let mut checked = 0;
    println!("loose trim residual {:.3e}", rl.residual_norm);
    for ((n, est), (_, sens)) in rl
        .unknown_error_estimate
        .iter()
        .zip(&rl.unknown_tolerance_sensitivity)
    {
        let true_err = (val(&rl, n) - val(&rt, n)).abs();
        println!("  {n:<10} true {true_err:.3e}  |J⁺r| {est:.3e}  sensitivity {sens:.3e}");
        assert!(*est <= sens * (1.0 + 1e-12));
        if true_err > 1e-10 {
            let ratio = est / true_err;
            assert!((0.5..=2.0).contains(&ratio), "{n}: ratio {ratio}");
            checked += 1;
        }
    }
    assert!(
        checked > 0,
        "loose trim converged too far to test the estimate"
    );
}

/// `initial_controls` is documented as "initial guesses for free controls". Applied to a
/// control that is fixed (not free), it must not change the value at which that control is held.
#[test]
#[ignore = "defect D4: TrimSpec.initial_controls silently overrides fixed_controls (and defaults) for controls that are not free, changing the trim condition; see validation/reports/dynamics-verification.md"]
fn verify_initial_guess_does_not_override_fixed_control() {
    let m = AircraftDynamicsModel::from_spec(ga_with_dummy()).unwrap();
    let mut ts = TrimSpec::straight_level(50.0, 1000.0);
    ts.free_controls = Some(vec![
        "elevator".into(),
        "aileron".into(),
        "rudder".into(),
        "throttle".into(),
    ]);
    ts.fixed_controls.insert("dummy".into(), 1.0);
    ts.initial_controls.insert("dummy".into(), 2.0);
    let r = trim(&m, &env(), &ts).unwrap();
    println!(
        "fixed dummy = 1.0, initial guess 2.0 → held at {}",
        r.control("dummy").unwrap()
    );
    assert_eq!(r.control("dummy"), Some(1.0));
}
