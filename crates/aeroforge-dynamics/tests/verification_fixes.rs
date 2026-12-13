//! Regression tests for the fixes of the independent verification (validation/reports/
//! dynamics-verification.md): D1 rotor descent, D2 stiff actuators and fixed-step stability,
//! D3 low-airspeed aero, D4 trim spec handling, and observations O3 (trim seeds), O4
//! (telemetry at input switches) and O7 (α̇ in near-pure sideslip).
//!
//! TOLERANCES (stated before the first run):
//! * Closed-form identities evaluated in floating point (BET, inflow law, momentum relation,
//!   exact actuator solution, stability polynomial vs one integrator step): 1e-12 relative
//!   (a handful of roundings of O(1e-16) each).
//! * Branch-boundary continuity of the rotor thrust: relative change ≤ 1e-5 for a relative
//!   change of V_c of 1e-7 on either side of an analytic boundary (the thrust is Lipschitz in
//!   V_c; a branch mismatch would be an O(1) jump).
//! * Aero force at low airspeed: |F| ≤ q̄S·C_max with C_max = 4.85 derived from the GA data
//!   and the clamps (see `d3_aero_force_bounded_by_qbar`).
//! * Trim solutions compared with each other: 1e-8 (both solved to the default 1e-10 residual
//!   tolerance; the numerical sensitivity of the unknowns is O(1)).
mod common;
use aeroforge_core::integrate::{FixedMethod, FixedWorkspace, OdeSystem, step_fixed};
use aeroforge_dynamics::mass::{Inertia, MassProperties};
use aeroforge_dynamics::model::{ControlSpec, actuator_exact};
use aeroforge_dynamics::rotor::{
    InflowRegime, Param, RotationSense, RotorElement, RotorSpec, axial_inflow_ratio,
    vrs_baseline_coefficients,
};
use aeroforge_dynamics::sim::{InputSchedule, SimOptions, simulate_with, stability_function};
use aeroforge_dynamics::{
    AircraftDynamicsModel, DynamicsError, Integrator, ModelSpec, Signal, TrimSpec, flags, trim,
};
use common::*;
use nalgebra::Complex;
use std::collections::BTreeMap;
use std::f64::consts::PI;

// ---------------------------------------------------------------------------------------------
// D1 — rotor in axial descent
// ---------------------------------------------------------------------------------------------

const RHO: f64 = 1.225;
const OM: f64 = 30.0;
const TH0: f64 = 0.2;

fn rotor() -> RotorElement {
    let s = RotorSpec {
        id: "r".into(),
        hub_struct: [0.0; 3],
        axis_struct: [0.0, 0.0, 1.0],
        rotation: RotationSense::RightHanded,
        radius: 5.0,
        blades: 4,
        chord: 0.3,
        lift_slope: 5.73,
        cd0: 0.0,
        kappa: 1.0,
        twist: -0.14,
        collective: Param::Value(TH0),
        omega: Param::Value(OM),
        polar_inertia: 0.0,
        mu_max: 0.1,
        cl_max: None,
    };
    RotorElement::new(&s, &|_| unreachable!(), &aeroforge_core::Vec3::zeros()).unwrap()
}

fn sa_te() -> (f64, f64) {
    let sigma = 4.0 * 0.3 / (PI * 5.0);
    (sigma * 5.73, TH0 / 3.0 - 0.14 / 4.0)
}

#[test]
fn d1_baseline_curve_coefficients_and_continuity() {
    let (a, b) = vrs_baseline_coefficients();
    println!("Johnson baseline: a = {a:.6}, b = {b:.6} (printed 0.373, 0.991)");
    // Johnson (2004) prints 3 decimals: half a unit of the last digit.
    assert!((a - 0.373).abs() <= 5e-4 && (b - 0.991).abs() <= 5e-4);
    // the cubic meets the momentum branches at x = −1 and x = −2
    let g_n = |x: f64| x / 2.0 + (x * x / 4.0 + 1.0).sqrt();
    let g_w = |x: f64| x / 2.0 - (x * x / 4.0 - 1.0).sqrt();
    let cubic = |x: f64| x * (a * x * x - b);
    assert!((cubic(-1.0) - g_n(-1.0)).abs() <= 1e-15);
    assert!((cubic(-2.0) - g_w(-2.0)).abs() <= 1e-15);
    // G strictly increasing on [−8, 3], with no jump: each branch is continuous, and its
    // increment over a step h is bounded by the Lipschitz constant of the cubic on [−2, −1]
    // (max |3ax² − b| < 3.5) or, for the momentum branches, by h/2 + √(4.01 h)
    // (|√A − √B| ≤ √|A − B| and |Δ(x²/4)| ≤ 4.01 h for |x| ≤ 8). A jump at a branch
    // boundary would be O(0.1) or more.
    let h: f64 = 1e-3;
    let bound = (3.5 * h).max(h / 2.0 + (4.01 * h).sqrt());
    let mut prev = axial_inflow_ratio(-8.0);
    for k in 1..=11_000 {
        let x = -8.0 + h * k as f64;
        let g = axial_inflow_ratio(x);
        assert!(g > prev, "G not increasing at x = {x}");
        assert!(g - prev <= bound, "jump of G at x = {x}: {}", g - prev);
        prev = g;
    }
}

#[test]
fn d1_descent_branches_satisfy_their_equations() {
    let r = rotor();
    let (sa, te) = sa_te();
    let vt = OM * 5.0;
    let area = r.disk_area();
    let hover = r.operating_point(RHO, OM, TH0, 0.0, 0.0);
    let vh0 = hover.v_induced;
    let mut prev_t = hover.thrust;
    let mut counts = [0usize; 4];
    for k in 1..=200 {
        let vc = -0.04 * k as f64 * vh0; // down to −8 v_h,hover
        let st = r.operating_point(RHO, OM, TH0, vc, 0.0);
        let lc = vc / vt;
        let rel = |x: f64, y: f64| (x - y).abs() / y.abs().max(1e-300);
        // blade element
        assert!(rel(st.ct, sa / 2.0 * (te - st.lambda / 2.0)) <= 1e-12);
        // inflow law in scaled form
        let lh = (st.ct / 2.0).sqrt();
        let x = lc / lh;
        assert!(rel(st.descent_ratio, x) <= 1e-12);
        assert!((st.lambda - lh * axial_inflow_ratio(x)).abs() <= 1e-12 * lh);
        assert!(rel(st.v_hover, vh0) <= 1e-14);
        // regime, flag, and the momentum relation of each momentum branch
        let flow = vc + st.v_induced;
        match st.regime {
            InflowRegime::VortexRingMomentum => {
                counts[0] += 1;
                assert!(x >= -1.0 - 1e-9);
                let t = 2.0 * RHO * area * st.v_induced * flow;
                assert!(rel(st.thrust, t) <= 1e-12);
            }
            InflowRegime::TurbulentWakeEmpirical => {
                counts[1] += 1;
                assert!((-2.0 - 1e-9..=-1.0 + 1e-9).contains(&x));
            }
            InflowRegime::WindmillBrake => {
                counts[2] += 1;
                assert!(x <= -2.0 + 1e-9);
                // windmill brake: flow upward at the disk and in the far wake
                assert!(flow <= 0.0 && vc + 2.0 * st.v_induced <= 1e-12);
                let t = -2.0 * RHO * area * st.v_induced * flow;
                assert!(rel(st.thrust, t) <= 1e-12);
            }
            other => panic!("unexpected regime {other:?} at V_c = {vc}"),
        }
        if !st.invalid {
            counts[3] += 1;
        }
        // flagged exactly on the vortex-ring / turbulent-wake range (−2 ≤ x < 0), or when the
        // blade loading exceeds c_l,max = 1.7 (R1: mean c_l 6C_T/σ or a·|α_75|)
        let cl = (6.0 * st.ct / r.solidity()).max(5.73 * st.alpha_75.abs());
        assert_eq!(st.stall, cl > 1.7, "V_c = {vc}: c_l {cl}");
        assert_eq!(st.invalid, x >= -2.0 || cl > 1.7, "V_c = {vc}: x = {x}");
        // thrust rises with descent rate at fixed collective, so |x(T)| ≤ |V_c/v_h,hover|
        assert!(st.thrust >= prev_t * (1.0 - 1e-12));
        assert!(x >= vc / vh0 - 1e-12);
        prev_t = st.thrust;
    }
    println!(
        "D1 sweep: VRS-momentum {}, turbulent-wake empirical {}, windmill brake {}, unflagged {}",
        counts[0], counts[1], counts[2], counts[3]
    );
    assert!(counts[0] > 0 && counts[1] > 0 && counts[2] > 0);
}

#[test]
fn d1_thrust_continuous_at_branch_boundaries() {
    let r = rotor();
    let (sa, te) = sa_te();
    let vt = OM * 5.0;
    // analytic boundaries: x = −1 with G = (√5 − 1)/2, and x = −2 with G = −1;
    // 2λ_h² = (σa/2)(te − λ_h G/2) ⇒ 2λ_h² + (σa/4) G λ_h − (σa/2) te = 0
    for (g, below, above) in [
        (
            (5f64.sqrt() - 1.0) / 2.0,
            InflowRegime::TurbulentWakeEmpirical,
            InflowRegime::VortexRingMomentum,
        ),
        (
            -1.0,
            InflowRegime::WindmillBrake,
            InflowRegime::TurbulentWakeEmpirical,
        ),
    ] {
        let bq = sa / 4.0 * g;
        let lh = (-bq + (bq * bq + 4.0 * sa * te).sqrt()) / 4.0;
        let x_b = if g < 0.0 { -2.0 } else { -1.0 };
        let vc = x_b * lh * vt;
        let lo = r.operating_point(RHO, OM, TH0, vc * (1.0 + 1e-7), 0.0);
        let hi = r.operating_point(RHO, OM, TH0, vc * (1.0 - 1e-7), 0.0);
        let jump = (lo.thrust - hi.thrust).abs() / hi.thrust;
        println!(
            "boundary x = {x_b}: V_c = {vc:.6} m/s, T {:.6} / {:.6} N, rel. change {jump:.2e}",
            lo.thrust, hi.thrust
        );
        assert_eq!(lo.regime, below);
        assert_eq!(hi.regime, above);
        assert!(jump <= 1e-5);
    }
}

// ---------------------------------------------------------------------------------------------
// D2 — stiff actuators and fixed-step stability
// ---------------------------------------------------------------------------------------------

#[test]
fn d2_exact_actuator_solution() {
    // pure lag (rate limit inactive): u + e0 e^{−s/τ}
    for s in [0.0, 0.001, 0.01, 0.3] {
        let v = actuator_exact(0.3, -0.1, 0.02, f64::INFINITY, s);
        let r = -0.1 + 0.4 * (-s / 0.02f64).exp();
        assert!((v - r).abs() <= 1e-15);
    }
    // rate limited: τ = 0.01, R = 0.5, 0 → 0.2: slew until |e| = Rτ = 0.005 at s = 0.39
    assert!((actuator_exact(0.0, 0.2, 0.01, 0.5, 0.2) - 0.1).abs() <= 1e-15);
    let r = 0.2 - 0.005 * (-(0.5 - 0.39) / 0.01f64).exp();
    assert!((actuator_exact(0.0, 0.2, 0.01, 0.5, 0.5) - r).abs() <= 1e-15);
    // its time derivative is the actuator RHS sat_R((u − δ)/τ) (central difference, h = 1e-7:
    // truncation ≈ h²·|δ'''| ≤ 1e-14·R/τ², rounding ≈ 1e-16/h)
    for (x0, u, tau, rr) in [
        (0.0, 0.2, 0.01, 0.5),
        (0.4, -0.3, 0.05, 2.0),
        (0.1, 0.12, 0.02, 1.0),
    ] {
        for s in [0.01, 0.1, 0.2, 0.37, 0.5] {
            let h = 1e-7;
            let d = (actuator_exact(x0, u, tau, rr, s + h) - actuator_exact(x0, u, tau, rr, s - h))
                / (2.0 * h);
            let x = actuator_exact(x0, u, tau, rr, s);
            let rhs = ((u - x) / tau).clamp(-rr, rr);
            assert!((d - rhs).abs() <= 1e-6 * (1.0 + rhs.abs()), "{d} vs {rhs}");
        }
    }
}

fn act_model(tau: f64, rate: Option<f64>) -> AircraftDynamicsModel {
    AircraftDynamicsModel::new_rigid_body(
        "act",
        MassProperties {
            mass: 1.0,
            cg_struct: [0.0; 3],
            inertia: Inertia {
                ixx: 1.0,
                iyy: 1.0,
                izz: 1.0,
                ixy: 0.0,
                ixz: 0.0,
                iyz: 0.0,
            },
        },
        vec![ControlSpec {
            name: "elevator".into(),
            unit: "rad".into(),
            min: Some(-1.0),
            max: Some(1.0),
            rate_max: rate,
            tau,
            default: 0.0,
            trim: Default::default(),
        }],
    )
    .unwrap()
}

fn opts(dt: f64, dur: f64, integrator: Integrator) -> SimOptions {
    SimOptions {
        dt,
        duration: dur,
        integrator,
        output_every: 1,
        renormalize_quaternion: true,
        stop_below_altitude: None,
        error_estimate: false,
    }
}

#[test]
fn d2_stiff_lag_is_exact_for_every_integrator() {
    // τ = 2 ms, dt = 10 ms (dt/τ = 5: beyond the real-axis stability bound of every explicit
    // method here); no rate limit, so the old scheme diverged.
    let m = act_model(0.002, None);
    let mut sig = BTreeMap::new();
    sig.insert(
        "elevator".to_string(),
        vec![Signal::Step {
            t0: 0.5,
            amplitude: 0.05,
        }],
    );
    let sched = InputSchedule::new(&m, vec![0.0], &sig).unwrap();
    let mut x0 = vec![0.0; m.n_states()];
    x0[6] = 1.0;
    for integ in [
        Integrator::Euler,
        Integrator::Heun,
        Integrator::Rk4,
        Integrator::Dopri5 {
            rtol: 1e-8,
            atol: 1e-10,
        },
    ] {
        let tel = simulate_with(&m, &vacuum_g_env(), &sched, &x0, &opts(0.01, 1.0, integ)).unwrap();
        let t = tel.get("t").unwrap();
        let a = tel.get("act_elevator").unwrap();
        let mut worst: f64 = 0.0;
        for (ti, ai) in t.iter().zip(a) {
            let r = if *ti < 0.5 - 1e-12 {
                0.0
            } else {
                0.05 * (1.0 - (-(ti - 0.5) / 0.002).exp())
            };
            worst = worst.max((ai - r).abs());
        }
        println!(
            "{integ:?}: max |δ − analytic| = {worst:.2e}, steps {}",
            tel.steps
        );
        assert!(worst <= 1e-12 * 0.05);
    }
}

/// 2-D real representation of `ẏ = λy`, λ = a + ib.
struct Lin(f64, f64);
impl OdeSystem for Lin {
    fn dim(&self) -> usize {
        2
    }
    fn rhs(&self, _t: f64, y: &[f64], d: &mut [f64]) {
        d[0] = self.0 * y[0] - self.1 * y[1];
        d[1] = self.1 * y[0] + self.0 * y[1];
    }
}

#[test]
fn d2_stability_function_matches_one_step_and_rk4_bound() {
    for (m, name) in [
        (FixedMethod::Euler, "Euler"),
        (FixedMethod::Heun, "Heun"),
        (FixedMethod::Rk4, "RK4"),
    ] {
        for (a, b, h) in [(-3.0, 2.0, 0.1), (-50.0, 0.0, 0.05), (-0.2, 7.0, 0.3)] {
            let mut y = vec![1.0, 0.0];
            let mut ws = FixedWorkspace::new(2);
            step_fixed(&Lin(a, b), m, 0.0, &mut y, h, &mut ws).unwrap();
            let r = stability_function(m, Complex::new(a * h, b * h));
            assert!(
                (y[0] - r.re).abs() <= 1e-12 * r.norm().max(1.0)
                    && (y[1] - r.im).abs() <= 1e-12 * r.norm().max(1.0),
                "{name}: step {y:?} vs R {r}"
            );
        }
    }
    // RK4 real-axis bound: |R(−x)| = 1 (bisection on [2, 3])
    let (mut lo, mut hi) = (2.0, 3.0);
    for _ in 0..100 {
        let mid = 0.5 * (lo + hi);
        if stability_function(FixedMethod::Rk4, Complex::new(-mid, 0.0)).norm() <= 1.0 {
            lo = mid;
        } else {
            hi = mid;
        }
    }
    println!("RK4 real-axis stability bound = {lo:.9}");
    assert!((lo - 2.785).abs() < 1e-3);
}

/// GA model with a 10× roll-damping derivative: roll subsidence λ ≈ −97 1/s at 50 m/s
/// (measured from the refusal message; the RK4 bound 2.785/97 ≈ 0.029 s).
fn stiff_roll_ga() -> AircraftDynamicsModel {
    let mut s = ga_spec();
    for e in &mut s.elements {
        if let aeroforge_dynamics::model::ElementSpec::Derivatives { derivatives, .. } = e {
            derivatives.Cl_p *= 10.0;
        }
    }
    AircraftDynamicsModel::from_spec(s).unwrap()
}

#[test]
fn d2_fixed_step_refused_for_stiff_rigid_body_mode() {
    let m = stiff_roll_ga();
    let env = std_env();
    let r = trim(&m, &env, &TrimSpec::straight_level(50.0, 1000.0)).unwrap();
    let sched = InputSchedule::constant(r.control_vector(&m));
    // RK4: dt·λ ≈ −4.8 (unstable) → refused; dt = 0.02 (≈ −1.9) accepted
    let err = simulate_with(
        &m,
        &env,
        &sched,
        &r.state,
        &opts(0.05, 2.0, Integrator::Rk4),
    );
    match err {
        Err(DynamicsError::InvalidInput(msg)) => {
            println!("refused: {msg}");
            assert!(msg.contains("stability region") && msg.contains("Dopri5"));
        }
        other => panic!("expected refusal, got {other:?}"),
    }
    let ok = simulate_with(
        &m,
        &env,
        &sched,
        &r.state,
        &opts(0.02, 2.0, Integrator::Rk4),
    )
    .unwrap();
    let p = ok.get("p").unwrap();
    assert!(
        p.iter().all(|v| v.abs() < 1e-6),
        "trimmed run must stay trimmed"
    );
    // Euler: stable for dt·|λ| ≤ 2. At dt = 0.02, |1 + dt·λ| ≈ 0.93 (accepted); at
    // dt = 0.025, ≈ 1.42 (refused).
    assert!(
        simulate_with(
            &m,
            &env,
            &sched,
            &r.state,
            &opts(0.02, 2.0, Integrator::Euler)
        )
        .is_ok()
    );
    assert!(
        simulate_with(
            &m,
            &env,
            &sched,
            &r.state,
            &opts(0.025, 2.0, Integrator::Euler)
        )
        .is_err()
    );
    // Dopri5 is adaptive and never refused
    let dp = Integrator::Dopri5 {
        rtol: 1e-8,
        atol: 1e-10,
    };
    assert!(simulate_with(&m, &env, &sched, &r.state, &opts(0.05, 2.0, dp)).is_ok());
}

// ---------------------------------------------------------------------------------------------
// D3 — aero forces as V → 0; O7
// ---------------------------------------------------------------------------------------------

fn low_v_state(v: f64) -> Vec<f64> {
    let q = [1.0, 0.0, 0.0, 0.0]; // level attitude
    vec![
        0.0,
        0.0,
        -100.0,
        v * 0.6,
        0.0,
        v * 0.8,
        q[0],
        q[1],
        q[2],
        q[3],
        0.5,
        -0.4,
        0.3,
        0.0,
        0.0,
        0.0,
        0.0,
    ]
}

#[test]
fn d3_aero_force_bounded_by_qbar() {
    // C_max for the GA data with α clamped to [−0.17, 0.30], β to ±0.35 and every
    // nondimensional rate to ±0.5, zero controls:
    // |CL| ≤ 0.25 + 4.6·0.30 + 3.9·0.5 + 1.7·0.5 = 4.43; |CD| ≤ 0.03 + 0.055·1.63² ≤ 0.18;
    // |CY| ≤ 0.31·0.35 + 0.04·0.5 + 0.21·0.5 ≤ 0.234 → |F| ≤ q̄S·4.85 (thrust 0 at throttle 0).
    let m = ga();
    let env = std_env();
    let u = [0.0; 4];
    let s = 16.2;
    for v in [20.0, 2.0, 0.3, 0.05, 0.01, 2e-3, 1.001e-3] {
        let ev = m.evaluate(&env, 0.0, &low_v_state(v), &u);
        let bound = ev.qbar * s * 4.85;
        println!(
            "V = {v:.4e}: |F| {:.3e} N, bound {bound:.3e} N, α̇c̄/2V = {:.2e}, flags {:?}",
            ev.force_b.norm(),
            ev.alpha_dot * 1.5 / (2.0 * v),
            aeroforge_dynamics::sim::flag_names(ev.flags)
        );
        assert!(ev.force_b.norm() <= bound * (1.0 + 1e-12));
        if v <= 2.0 {
            assert!(ev.flags & flags::NONDIM_RATE_CLAMPED != 0);
        }
    }
}

fn ga_no_alphadot() -> AircraftDynamicsModel {
    let mut s: ModelSpec = ga_spec();
    for e in &mut s.elements {
        if let aeroforge_dynamics::model::ElementSpec::Derivatives { derivatives, .. } = e {
            derivatives.CL_alphadot = 0.0;
            derivatives.Cm_alphadot = 0.0;
        }
    }
    AircraftDynamicsModel::from_spec(s).unwrap()
}

#[test]
fn d3_clamped_alpha_dot_solution_is_consistent() {
    // At V = 2 m/s gravity turns the velocity vector (α̇ ≈ g cos/V ≈ 3 rad/s, α̇c̄/2V ≈ 1.1):
    // the α̇ terms must be evaluated at |α̇̂| = 0.5, and the reported α̇ must equal the kinematic
    // α̇ of the resulting acceleration.
    let env = std_env();
    let u = [0.0; 4];
    let mut x = low_v_state(2.0);
    x[10..13].copy_from_slice(&[0.0, 0.0, 0.0]);
    let m = ga();
    let ev = m.evaluate(&env, 0.0, &x, &u);
    let ev0 = ga_no_alphadot().evaluate(&env, 0.0, &x, &u);
    let (vr, vd) = (ev.v_rel_b, ev.v_rel_dot_b);
    let kin = (vr.x * vd.z - vr.z * vd.x) / (vr.x * vr.x + vr.z * vr.z);
    println!(
        "α̇ = {:.6} rad/s (α̇c̄/2V = {:.3}), kinematic {kin:.6}",
        ev.alpha_dot,
        ev.alpha_dot * 1.5 / 4.0
    );
    assert!(ev.alpha_dot * 1.5 / 4.0 > 0.5, "case must be clamped");
    assert!(ev.flags & flags::NONDIM_RATE_CLAMPED != 0);
    assert!((ev.alpha_dot - kin).abs() <= 1e-12 * kin.abs());
    // α̇ force = q̄S·CL_α̇·0.5 along the stability-axis lift direction
    let df = (ev.force_b - ev0.force_b).norm();
    let expect = ev.qbar * 16.2 * 1.7 * 0.5;
    assert!((df - expect).abs() <= 1e-12 * expect, "{df} vs {expect}");
}

#[test]
fn o7_alpha_dot_flagged_in_near_pure_sideslip() {
    let m = ga();
    let mut x = low_v_state(1.0);
    x[3] = 1e-4;
    x[4] = 5.0;
    x[5] = 1e-4;
    let ev = m.evaluate(&std_env(), 0.0, &x, &[0.0; 4]);
    assert!(ev.flags & flags::ALPHA_DOT_SINGULAR != 0);
    assert!(ev.xdot.iter().all(|v| v.is_finite()));
}

// ---------------------------------------------------------------------------------------------
// D4 and O3 — trim
// ---------------------------------------------------------------------------------------------

#[test]
fn d4_initial_guess_for_non_free_control_is_ignored_with_warning() {
    let m = ga();
    let env = std_env();
    let base = trim(&m, &env, &TrimSpec::straight_level(50.0, 1000.0)).unwrap();
    let thr = base.control("throttle").unwrap();
    let mut ts = TrimSpec::straight_level(50.0, 1000.0);
    ts.fixed_controls.insert("throttle".into(), thr);
    ts.initial_controls.insert("throttle".into(), 0.95);
    ts.free_controls = Some(vec!["elevator".into(), "aileron".into(), "rudder".into()]);
    let r = trim(&m, &env, &ts).unwrap();
    println!("warnings: {:?}", r.warnings);
    assert_eq!(r.control("throttle"), Some(thr));
    assert!(
        r.warnings
            .iter()
            .any(|w| w.contains("throttle") && w.contains("ignored"))
    );
    // a control both free and fixed is a contradictory spec
    let mut bad = TrimSpec::straight_level(50.0, 1000.0);
    bad.free_controls = Some(vec!["elevator".into(), "throttle".into()]);
    bad.fixed_controls.insert("throttle".into(), 0.5);
    assert!(matches!(
        trim(&m, &env, &bad),
        Err(DynamicsError::InvalidInput(_))
    ));
}

#[test]
fn o3_poor_seed_recovers_from_fallback_seed() {
    let m = ga();
    let env = std_env();
    let reference = trim(&m, &env, &TrimSpec::turn_bank(50.0, 1000.0, 0.5)).unwrap();
    assert_eq!(reference.seed_attempts, 1);
    let mut ts = TrimSpec::turn_bank(50.0, 1000.0, 0.5);
    ts.initial_alpha = Some(0.25);
    let r = trim(&m, &env, &ts).unwrap();
    println!(
        "seed 0.25: attempts {}, α seed used {}, warnings {:?}",
        r.seed_attempts, r.initial_alpha_used, r.warnings
    );
    assert!((r.alpha - reference.alpha).abs() <= 1e-8);
    assert!(
        (r.control("throttle").unwrap() - reference.control("throttle").unwrap()).abs() <= 1e-8
    );
    if r.seed_attempts > 1 {
        assert!(r.warnings.iter().any(|w| w.contains("fallback")));
    }
}

#[test]
fn o3_failure_reports_seeds_and_both_causes() {
    let m = ga();
    let mut ts = TrimSpec::straight_level(50.0, 1000.0);
    ts.free_controls = Some(vec!["elevator".into(), "aileron".into(), "rudder".into()]);
    ts.fixed_controls.insert("throttle".into(), 0.0);
    ts.gamma = 0.3; // steep climb with zero throttle: infeasible
    match trim(&m, &std_env(), &ts) {
        Err(DynamicsError::TrimFailed { reason, .. }) => {
            println!("{reason}");
            assert!(reason.contains("α seeds"));
            assert!(reason.contains("initial"));
        }
        other => panic!("expected TrimFailed, got {other:?}"),
    }
}

// ---------------------------------------------------------------------------------------------
// O4 — telemetry at an input switch
// ---------------------------------------------------------------------------------------------

#[test]
fn o4_sample_at_switch_reports_post_switch_command_and_forces() {
    let m = ga_ideal();
    let env = std_env();
    let r = trim(&m, &env, &TrimSpec::straight_level(50.0, 1000.0)).unwrap();
    let base = r.control_vector(&m);
    let mut sig = BTreeMap::new();
    sig.insert(
        "elevator".to_string(),
        vec![Signal::Step {
            t0: 0.5,
            amplitude: 0.05,
        }],
    );
    let sched = InputSchedule::new(&m, base.clone(), &sig).unwrap();
    let tel = simulate_with(
        &m,
        &env,
        &sched,
        &r.state,
        &opts(0.01, 1.0, Integrator::Rk4),
    )
    .unwrap();
    let t = tel.get("t").unwrap();
    let cmd = tel.get("cmd_elevator").unwrap();
    let eff = tel.get("elevator").unwrap();
    let mm = tel.get("M").unwrap();
    let k = t.iter().position(|v| (v - 0.5).abs() < 1e-9).unwrap();
    let e0 = base[0];
    assert_eq!(cmd[k - 1], e0);
    assert_eq!(cmd[k], e0 + 0.05);
    assert_eq!(eff[k], e0 + 0.05);
    // the recorded moment at the switch is the one produced by the post-switch elevator
    let mut x = vec![0.0; m.n_states()];
    for (i, xi) in x.iter_mut().enumerate() {
        *xi = tel.get(aeroforge_dynamics::model::idx::NAMES[i]).unwrap()[k];
    }
    let mut c = base.clone();
    c[0] = e0 + 0.05;
    let ev = m.evaluate(&env, 0.5, &x, &c);
    assert!((ev.moment_b.y - mm[k]).abs() <= 1e-9 * ev.moment_b.y.abs().max(1.0));
}
