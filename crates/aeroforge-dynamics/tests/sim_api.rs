//! Simulation API: signals, scenarios, telemetry, integrators.
mod common;
use aeroforge_dynamics::sim::{Scenario, Signal, flag_names};
use aeroforge_dynamics::{flags, simulate};
use common::*;

#[test]
fn signal_shapes() {
    let d = Signal::Doublet {
        t0: 1.0,
        width: 0.5,
        amplitude: 2.0,
    };
    assert_eq!(
        [
            d.value(0.99),
            d.value(1.0),
            d.value(1.49),
            d.value(1.5),
            d.value(1.99),
            d.value(2.0)
        ],
        [0.0, 2.0, 2.0, -2.0, -2.0, 0.0]
    );
    let m = Signal::Multistep3211 {
        t0: 0.0,
        dt: 1.0,
        amplitude: 1.0,
    };
    let v: Vec<f64> = (0..8).map(|k| m.value(k as f64 + 0.5)).collect();
    assert_eq!(v, vec![1.0, 1.0, 1.0, -1.0, -1.0, 1.0, -1.0, 0.0]);
    let t = Signal::Table {
        t: vec![0.0, 2.0],
        value: vec![1.0, 3.0],
    };
    assert_eq!([t.value(-1.0), t.value(1.0), t.value(5.0)], [1.0, 2.0, 3.0]);
    let s = Signal::Step {
        t0: 2.0,
        amplitude: 0.1,
    };
    assert_eq!([s.value(1.9), s.value(2.0)], [0.0, 0.1]);
}

fn scenario(json: &str) -> Scenario {
    serde_json::from_str(json).unwrap()
}

#[test]
fn trimmed_doublet_scenario_from_json() {
    let m = ga();
    let sc = scenario(
        r#"{
        "initial": {"type": "trim", "spec": {"airspeed": 50.0, "altitude": 1000.0}},
        "inputs": {"elevator": [{"type": "doublet", "t0": 1.0, "width": 0.5, "amplitude": 0.02}],
                   "aileron": [{"type": "multistep3211", "t0": 5.0, "dt": 0.3, "amplitude": 0.02}]},
        "dt": 0.01, "duration": 10.0
    }"#,
    );
    let t = simulate(&m, &sc).unwrap();
    assert_eq!(t.len(), 1001);
    assert!(t.trim.is_some());
    for ch in [
        "t",
        "u",
        "alpha",
        "beta",
        "airspeed",
        "mach",
        "nz",
        "phi",
        "theta",
        "psi",
        "Fx",
        "L",
        "cmd_elevator",
        "elevator",
        "act_elevator",
        "thrust",
        "quat_norm",
    ] {
        assert!(t.get(ch).is_some(), "missing channel {ch}");
    }
    let unit = |n: &str| {
        t.channels
            .iter()
            .find(|c| c.name == n)
            .unwrap()
            .unit
            .clone()
    };
    assert_eq!(unit("alpha"), "rad");
    assert_eq!(unit("airspeed"), "m/s");
    // Positive elevator doublet first half → pitch rate goes negative (nose down) shortly after.
    let q = t.get("q").unwrap();
    let qmin = q[100..150].iter().cloned().fold(f64::INFINITY, f64::min);
    assert!(qmin < -1e-3);
    // Actuator lag: the effective elevator lags the command (first-order, τ = 0.05 s).
    let cmd = t.get("cmd_elevator").unwrap();
    let act = t.get("elevator").unwrap();
    assert!((cmd[101] - act[101]).abs() > 1e-3);
    println!("doublet run flags: {:?}", flag_names(t.any_flags));
}

#[test]
fn dopri5_agrees_with_rk4() {
    let m = ga();
    let base = r#"{
        "initial": {"type": "trim", "spec": {"airspeed": 50.0, "altitude": 1000.0}},
        "inputs": {"rudder": [{"type": "pulse", "t0": 0.0, "width": 1.0, "amplitude": 0.02}]},
        "dt": 0.01, "duration": 5.0, "INTEG"
    }"#;
    let rk = simulate(&m, &scenario(&base.replace(", \"INTEG\"", ""))).unwrap();
    let dp = simulate(
        &m,
        &scenario(&base.replace(
            "\"INTEG\"",
            r#""integrator": {"type": "dopri5", "rtol": 1e-10, "atol": 1e-12}"#,
        )),
    )
    .unwrap();
    // Both converge to the same solution; RK4 dt = 0.01 error ≈ O(dt⁴) ~ 1e-8·C, Dopri5 with
    // rtol 1e-10. The rudder pulse ends at t = 1 s, a step boundary for both. Bound 1e-6 (m/s, rad).
    let mut e: f64 = 0.0;
    for ch in ["u", "v", "w", "p", "q", "r", "phi", "psi"] {
        let a = rk.get(ch).unwrap();
        let b = dp.get(ch).unwrap();
        e = e.max(
            a.iter()
                .zip(b)
                .map(|(x, y)| (x - y).abs())
                .fold(0.0, f64::max),
        );
    }
    println!("RK4 vs Dopri5 max state difference: {e:.3e}");
    assert!(e < 1e-6);
}

#[test]
fn rate_limit_flagged_and_bad_inputs_rejected() {
    let m = ga();
    let sc = scenario(
        r#"{
        "initial": {"type": "trim", "spec": {"airspeed": 50.0, "altitude": 1000.0}},
        "inputs": {"elevator": [{"type": "step", "t0": 0.5, "amplitude": 0.3}]},
        "dt": 0.01, "duration": 1.0
    }"#,
    );
    let t = simulate(&m, &sc).unwrap();
    assert!(t.any_flags & flags::CONTROL_RATE_LIMIT != 0);
    // Rate limit 1 rad/s: max |Δelevator| per 0.01 s ≤ 0.01 (+ rounding).
    let el = t.get("elevator").unwrap();
    let max_step = el
        .windows(2)
        .map(|w| (w[1] - w[0]).abs())
        .fold(0.0, f64::max);
    assert!(max_step <= 0.01 + 1e-12);
    // Unknown control in inputs, bad dt, non-multiple duration.
    for bad in [
        r#"{"initial": {"type": "trim", "spec": {"airspeed": 50.0, "altitude": 1000.0}}, "inputs": {"nope": []}, "dt": 0.01, "duration": 1.0}"#,
        r#"{"initial": {"type": "trim", "spec": {"airspeed": 50.0, "altitude": 1000.0}}, "dt": 0.0, "duration": 1.0}"#,
        r#"{"initial": {"type": "trim", "spec": {"airspeed": 50.0, "altitude": 1000.0}}, "dt": 0.3, "duration": 1.0}"#,
    ] {
        assert!(simulate(&m, &scenario(bad)).is_err());
    }
}

#[test]
fn integrator_error_estimate_is_consistent_with_true_error() {
    // D-015: the step-doubling (Richardson) estimate must track the true error of the dt run,
    // measured against a dt/32 reference. Richardson is asymptotically exact; with the fastest
    // eigenvalue |λ|·dt ≈ 0.2 (actuator τ = 0.05 s) higher-order terms are ~10–30 %, so we
    // require true/estimate ∈ [0.5, 2] for channels whose estimate exceeds rounding (1e-12).
    let m = ga();
    let json = |dt: f64, est: bool| {
        format!(
            r#"{{
        "initial": {{"type": "trim", "spec": {{"airspeed": 50.0, "altitude": 1000.0}}}},
        "inputs": {{"elevator": [{{"type": "doublet", "t0": 1.0, "width": 0.5, "amplitude": 0.02}}],
                   "aileron": [{{"type": "pulse", "t0": 2.0, "width": 0.5, "amplitude": 0.02}}]}},
        "dt": {dt}, "duration": 6.0, "output_every": {}, "error_estimate": {est}
    }}"#,
            (0.02 / dt).round() as usize
        )
    };
    let coarse = simulate(&m, &scenario(&json(0.02, true))).unwrap();
    let fine = simulate(&m, &scenario(&json(0.02 / 32.0, false))).unwrap();
    let est = coarse.error_estimate.as_ref().unwrap();
    println!("error estimate method: {}", est.method);
    let mut checked = 0;
    for (name, e) in &est.channels {
        let a = coarse.get(name).unwrap();
        let b = fine.get(name).unwrap();
        let truth = a
            .iter()
            .zip(b)
            .map(|(x, y)| (x - y).abs())
            .fold(0.0, f64::max);
        if *e > 1e-12 {
            let ratio = truth / e;
            println!("  {name}: estimate {e:.3e}, true {truth:.3e}, ratio {ratio:.3}");
            assert!((0.5..=2.0).contains(&ratio), "{name}");
            checked += 1;
        }
    }
    assert!(checked >= 8);
}
