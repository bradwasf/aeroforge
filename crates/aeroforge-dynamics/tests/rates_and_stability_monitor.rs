//! Implementer regression tests for the resolution of re-check finding R4 (along-trajectory
//! fixed-step stability) and of the D3 rate-bound recommendation (validated-data flag at
//! 0.25, numerical clamp kept at 0.5); validation/reports/dynamics-verification.md §11.
//!
//! EXPECTATIONS AND TOLERANCES (written before the first run):
//! * F1 rate flags on the GA model at V = 50 m/s: p̂ = 0.2 → neither `nondim_rate_unvalidated`
//!   nor `nondim_rate_clamped`; p̂ = 0.3 → unvalidated only, and force/moment bit-identical to
//!   the same model with both bounds at 1e6 (the value is not changed below the clamp);
//!   p̂ = 0.6 → both flags, and the result differs from the unbounded model.
//! * F2 α̇̂: with zero body rates, `nondim_rate_unvalidated` is set iff |α̇|c̄/(2V) > 0.25
//!   (band 1e-9), over a speed sweep that covers both sides.
//! * F3 contract: `validity.nondim_rate_validated` optional (default 0.25), explicit value used,
//!   0 rejected.
//! * F4 normal manoeuvre (GA trimmed at 50 m/s, elevator doublet + aileron pulse, RK4 dt = 0.01,
//!   10 s): Ok, and neither rate flag set (RC-C1 measured |p̂| ≤ 0.119).
//! * F5 R4: the stiff-roll dive of RC-A4 (dt = 0.025) is refused with a `Simulation` error
//!   whose time t_r is after the start (the t = 0 check passes); a run ending one second
//!   before t_r returns Ok and agrees with Dopri5 (rtol 1e-9) to |Δp| ≤ 1e-6 rad/s (RK4 error
//!   of a stable run; no silently wrong results before the refusal). With dt = 0.0125 the full
//!   11 s run is Ok and agrees with Dopri5 to |Δp| ≤ 1e-3 rad/s.
//!   CORRECTION after the first run (measured 3.6e-4 rad/s): the 1e-6 bound had no basis. In
//!   this run dt·λ ≈ −2.5 for the roll subsidence from the start (the case is built to sit just
//!   inside RK4's real-axis limit −2.785), where RK4 is stable but inaccurate for that mode
//!   (R(−2.5) = 0.648 vs e^{−2.5} = 0.082 per step). The bound is now 1e-2 rad/s, the
//!   "silently wrong" threshold of the verifier's RC-A4 for the same scenario; after the
//!   refusal time the unrefused run reached |Δp| up to 4.5 rad/s (§10, RC-A4).
#![recursion_limit = "512"]
mod common;

use aeroforge_dynamics::model::ElementSpec;
use aeroforge_dynamics::sim::{InputSchedule, SimOptions, simulate_with, state_from_euler};
use aeroforge_dynamics::{
    AircraftDynamicsModel, DynamicsError, Integrator, ModelSpec, Signal, TrimSpec, flags, trim,
};
use common::*;
use std::collections::BTreeMap;

const UNVAL: u32 = flags::NONDIM_RATE_UNVALIDATED;
const CLAMP: u32 = flags::NONDIM_RATE_CLAMPED;

fn ga_with_bounds(clamp: f64, validated: f64) -> AircraftDynamicsModel {
    let mut s: ModelSpec = ga_spec();
    for e in &mut s.elements {
        if let ElementSpec::Derivatives { derivatives, .. } = e {
            derivatives.validity.nondim_rate_max = clamp;
            derivatives.validity.nondim_rate_validated = validated;
        }
    }
    AircraftDynamicsModel::from_spec(s).unwrap()
}

#[test]
fn f1_roll_rate_flag_and_clamp() {
    let m = ga();
    let m_inf = ga_with_bounds(1e6, 1e6);
    let env = std_env();
    let u = m.default_controls();
    let v = 50.0;
    for (ph, expect) in [(0.2, 0), (0.3, UNVAL), (0.6, UNVAL | CLAMP)] {
        let p = ph * 2.0 * v / 10.9;
        let x = state_from_euler(
            &m,
            [0.0, 0.0, -1000.0],
            [v, 0.0, 0.0],
            [0.0; 3],
            [p, 0.0, 0.0],
            &u,
        );
        let ev = m.evaluate(&env, 0.0, &x, &u);
        let ev_inf = m_inf.evaluate(&env, 0.0, &x, &u);
        println!(
            "F1: p̂ = {ph}: flags {:?}",
            aeroforge_dynamics::sim::flag_names(ev.flags)
        );
        assert_eq!(ev.flags & (UNVAL | CLAMP), expect, "p̂ = {ph}");
        assert_eq!(ev_inf.flags & (UNVAL | CLAMP), 0);
        if expect & CLAMP == 0 {
            assert_eq!(ev.force_b, ev_inf.force_b);
            assert_eq!(ev.moment_b, ev_inf.moment_b);
        } else {
            assert!((ev.moment_b - ev_inf.moment_b).norm() > 0.0);
        }
    }
}

#[test]
fn f2_alpha_dot_flag() {
    let m = ga();
    let env = std_env();
    let u = m.default_controls();
    let mut seen = [0usize; 2];
    for k in 0..=200 {
        let v = 2.0 + 0.2 * k as f64; // 2 … 42 m/s, level attitude, zero rates: α̇ ≈ g/V
        let x = state_from_euler(
            &m,
            [0.0, 0.0, -100.0],
            [v, 0.0, 0.0],
            [0.0; 3],
            [0.0; 3],
            &u,
        );
        let ev = m.evaluate(&env, 0.0, &x, &u);
        let adh = ev.alpha_dot.abs() * 1.5 / (2.0 * ev.airspeed);
        if (adh - 0.25).abs() < 1e-9 {
            continue;
        }
        assert_eq!(ev.flags & UNVAL != 0, adh > 0.25, "V {v}: α̇̂ {adh}");
        seen[usize::from(adh > 0.25)] += 1;
    }
    println!("F2: [within 0.25, above 0.25] = {seen:?}");
    assert!(seen[0] > 0 && seen[1] > 0);
}

#[test]
fn f3_contract_field() {
    let mut s: ModelSpec = ga_spec();
    for e in &mut s.elements {
        if let ElementSpec::Derivatives { derivatives, .. } = e {
            assert_eq!(derivatives.validity.nondim_rate_validated, 0.25);
            assert_eq!(derivatives.validity.nondim_rate_max, 0.5);
            derivatives.validity.nondim_rate_validated = 0.0;
        }
    }
    assert!(AircraftDynamicsModel::from_spec(s).is_err());
    let m = ga_with_bounds(0.5, 0.1);
    let env = std_env();
    let u = m.default_controls();
    let p = 0.15 * 2.0 * 50.0 / 10.9;
    let x = state_from_euler(
        &m,
        [0.0, 0.0, -1000.0],
        [50.0, 0.0, 0.0],
        [0.0; 3],
        [p, 0.0, 0.0],
        &u,
    );
    assert_ne!(m.evaluate(&env, 0.0, &x, &u).flags & UNVAL, 0);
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
fn f4_normal_manoeuvre_not_flagged() {
    let m = ga();
    let env = std_env();
    let tr = trim(&m, &env, &TrimSpec::straight_level(50.0, 1000.0)).unwrap();
    let mut map: BTreeMap<String, Vec<Signal>> = BTreeMap::new();
    map.insert(
        "elevator".into(),
        vec![Signal::Doublet {
            t0: 1.0,
            width: 0.5,
            amplitude: 0.02,
        }],
    );
    map.insert(
        "aileron".into(),
        vec![Signal::Pulse {
            t0: 2.0,
            width: 0.5,
            amplitude: 0.02,
        }],
    );
    let s = InputSchedule::new(&m, tr.control_vector(&m), &map).unwrap();
    let tel = simulate_with(&m, &env, &s, &tr.state, &opts(0.01, 10.0, Integrator::Rk4)).unwrap();
    println!(
        "F4: flags {:?}",
        aeroforge_dynamics::sim::flag_names(tel.any_flags)
    );
    assert_eq!(tel.any_flags & (UNVAL | CLAMP), 0);
}

fn stiff_roll_ga() -> AircraftDynamicsModel {
    let mut s = ga_spec();
    for e in &mut s.elements {
        if let ElementSpec::Derivatives { derivatives, .. } = e {
            derivatives.Cl_p *= 10.0;
        }
    }
    AircraftDynamicsModel::from_spec(s).unwrap()
}

#[test]
fn f5_late_instability_refused_before_results_go_wrong() {
    let m = stiff_roll_ga();
    let env = std_env();
    let tr = trim(&m, &env, &TrimSpec::straight_level(50.0, 1000.0)).unwrap();
    let mut map: BTreeMap<String, Vec<Signal>> = BTreeMap::new();
    map.insert(
        "elevator".into(),
        vec![Signal::Step {
            t0: 0.0,
            amplitude: 0.06,
        }],
    );
    map.insert(
        "throttle".into(),
        vec![Signal::Step {
            t0: 0.0,
            amplitude: 0.5,
        }],
    );
    map.insert(
        "aileron".into(),
        vec![Signal::Pulse {
            t0: 1.0,
            width: 0.1,
            amplitude: 0.01,
        }],
    );
    let s = InputSchedule::new(&m, tr.control_vector(&m), &map).unwrap();
    let dp = Integrator::Dopri5 {
        rtol: 1e-9,
        atol: 1e-11,
    };
    let reference = simulate_with(&m, &env, &s, &tr.state, &opts(0.025, 11.0, dp)).unwrap();
    let p_ref = reference.get("p").unwrap();
    let t_r = match simulate_with(&m, &env, &s, &tr.state, &opts(0.025, 11.0, Integrator::Rk4)) {
        Err(DynamicsError::Simulation { t, reason }) => {
            println!("F5: refused at t = {t:.3} s: {reason}");
            assert!(reason.contains("along the trajectory"));
            t
        }
        other => panic!("expected a Simulation error, got {other:?}"),
    };
    assert!(t_r > 0.0);
    let t_ok = ((t_r - 1.0) / 0.025).floor() * 0.025;
    let tel = simulate_with(&m, &env, &s, &tr.state, &opts(0.025, t_ok, Integrator::Rk4)).unwrap();
    let dpm = tel
        .get("p")
        .unwrap()
        .iter()
        .zip(p_ref)
        .map(|(a, b)| (a - b).abs())
        .fold(0.0, f64::max);
    println!("F5: run to t = {t_ok:.3} s Ok, max |Δp| vs Dopri5 = {dpm:.2e} rad/s (tol 1e-2)");
    assert!(dpm <= 1e-2);
    let fine = simulate_with(
        &m,
        &env,
        &s,
        &tr.state,
        &opts(0.0125, 11.0, Integrator::Rk4),
    )
    .unwrap();
    let dpf = fine
        .get("p")
        .unwrap()
        .iter()
        .step_by(2)
        .zip(p_ref)
        .map(|(a, b)| (a - b).abs())
        .fold(0.0, f64::max);
    println!("F5: dt = 0.0125 full run Ok, max |Δp| vs Dopri5 = {dpf:.2e} rad/s (tol 1e-3)");
    assert!(dpf <= 1e-3);
}
