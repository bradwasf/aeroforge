//! Re-check (second independent verifier) of D4 (trim spec handling), O3 (multi-seed trim),
//! O4 (telemetry at an input switch) and O7 (α̇ in near-pure sideslip).
//!
//! EXPECTATIONS (written before the first run; the two-branch model was explored first with
//! a draft of this file, whose output is quoted in the report §10):
//! * RC-T1 (D4): a guess for a fixed control or for a non-free default control never changes
//!   the value it is held at (exact equality) and produces a warning naming the control; a
//!   control both free and fixed is `InvalidInput`; a non-finite guess is `InvalidInput`; a
//!   guess for a free control leaves the solution unchanged (1e-8, both solved to 1e-10).
//! * RC-T2 (O3): on a model with two level-flight equilibria (pre- and post-stall), a seed near
//!   each branch converges to it from the requested seed without a warning; a requested seed
//!   that fails and lands on the other branch through a fallback seed must say so (warning
//!   naming the requested and the used seed; `seed_attempts` > 1; `initial_alpha_used`
//!   reported). Both branches must be genuine equilibria: |v̇|/g0 ≤ 1e-8 and |ω̇| ≤ 1e-8 at the
//!   returned state.
//! * RC-T3 (O4): with lagged actuators, the sample at a switch shows the post-switch command,
//!   a continuous actuator state (equal, to the last bit, to the run without the switch), and
//!   forces from that state. With ideal actuators (implementer's test) the forces jump.
//! * RC-T4 (O7): near-pure sideslip (u_r² + w_r² ≤ V_MIN², V ≥ V_MIN) with α̇ terms present is
//!   flagged `alpha_dot_singular`; without α̇ terms it is not.
mod common;
use aeroforge_dynamics::sim::{InputSchedule, SimOptions, simulate_with};
use aeroforge_dynamics::{
    AircraftDynamicsModel, DynamicsError, Integrator, Signal, TrimSpec, flags, trim,
};
use common::*;
use serde_json::json;
use std::collections::BTreeMap;

/// Two-branch model: CL(α) peaks at α = 0.25 (table), Cm linear in α; level flight at the
/// speed where CL_req ≈ 1.0 has a pre-stall (α ≈ 0.17) and a post-stall (α ≈ 0.4) equilibrium.
pub fn two_branch() -> AircraftDynamicsModel {
    let al = [-0.2, 0.0, 0.25, 0.6, 1.0];
    let cl = [-0.7, 0.3, 1.3, 0.6, 0.2];
    let cd = [0.05, 0.03, 0.08, 0.3, 0.8];
    let mut arr: [Vec<f64>; 6] = Default::default();
    for (i, &a) in al.iter().enumerate() {
        for &b in &[-0.3, 0.3] {
            for _m in 0..2 {
                let c = [cl[i], cd[i], -0.3 * b, -0.08 * b, 0.05 - 1.0 * a, 0.07 * b];
                for k in 0..6 {
                    arr[k].push(c[k]);
                }
            }
        }
    }
    let ctl = |d: [f64; 6]| {
        json!({"axes": {"alpha": [0.0], "mach": [0.0], "delta": [-0.5, 0.5]},
        "dCL": [-d[0]*0.5, d[0]*0.5], "dCD": [0.0, 0.0], "dCY": [-d[2]*0.5, d[2]*0.5],
        "dCl": [-d[3]*0.5, d[3]*0.5], "dCm": [-d[4]*0.5, d[4]*0.5], "dCn": [-d[5]*0.5, d[5]*0.5]})
    };
    let s = json!({
        "schema": "aeroforge.dynamics_model/1", "name": "recheck-two-branch",
        "mass": {"mass": 1000.0, "cg_struct": [2.0, 0.0, 0.0], "inertia": {"ixx": 1200.0, "iyy": 1700.0, "izz": 2600.0}},
        "controls": [{"name": "elevator"}, {"name": "aileron"}, {"name": "rudder"}, {"name": "throttle", "default": 0.5, "min": 0.0, "max": 1.0}],
        "elements": [{"type": "aero_table", "table": {
            "schema": "aeroforge.aero_table/1",
            "reference": {"S": 16.0, "b": 10.0, "cbar": 1.6, "moment_ref_struct": [2.0, 0.0, 0.0]},
            "base": {"axes": {"alpha": al, "beta": [-0.3, 0.3], "mach": [0.0, 0.5]},
                     "CL": arr[0], "CD": arr[1], "CY": arr[2], "Cl": arr[3], "Cm": arr[4], "Cn": arr[5]},
            "controls": {"elevator": ctl([0.3, 0.0, 0.0, 0.0, -1.2, 0.0]),
                         "aileron": ctl([0.0, 0.0, 0.0, -0.18, 0.0, 0.005]),
                         "rudder": ctl([0.0, 0.0, 0.19, 0.015, 0.0, -0.07])},
            "damping": {"axes": {"alpha": [0.0], "mach": [0.0]},
                "CL_q": [3.9], "Cm_q": [-12.0], "CY_p": [0.0], "Cl_p": [-0.45], "Cn_p": [-0.03],
                "CY_r": [0.2], "Cl_r": [0.1], "Cn_r": [-0.1], "CL_alphadot": [0.0], "Cm_alphadot": [-5.0]},
            "validity": {"alpha": [-0.2, 1.0], "beta": [-0.3, 0.3], "mach": [0.0, 0.5]}}},
          {"type": "propulsion_table", "table": {"schema": "aeroforge.propulsion_table/1",
            "engines": [{"id": "e", "position_struct": [2.0, 0.0, 0.0], "thrust_axis_struct": [-1.0, 0.0, 0.0],
              "axes": {"throttle": [0.0, 1.0], "airspeed": [0.0], "altitude": [0.0]},
              "thrust": [0.0, 4000.0], "fuel_flow": [0.0, 0.0], "power_draw": [0.0, 0.0]}]}}]
    });
    AircraftDynamicsModel::from_json(&s.to_string()).unwrap()
}

fn assert_equilibrium(m: &AircraftDynamicsModel, r: &aeroforge_dynamics::TrimResult) {
    let env = std_env();
    let u = r.control_vector(m);
    let ev = m.evaluate(&env, 0.0, &r.state, &u);
    let vd = (ev.xdot[3].powi(2) + ev.xdot[4].powi(2) + ev.xdot[5].powi(2)).sqrt();
    let wd = (ev.xdot[10].powi(2) + ev.xdot[11].powi(2) + ev.xdot[12].powi(2)).sqrt();
    assert!(
        vd / 9.80665 <= 1e-8 && wd <= 1e-8,
        "not an equilibrium: {vd:e}, {wd:e}"
    );
}

#[test]
fn rc_t1_d4_spec_handling() {
    let m = ga();
    let env = std_env();
    let base = trim(&m, &env, &TrimSpec::straight_level(50.0, 1000.0)).unwrap();
    // fixed control with a guess
    let mut ts = TrimSpec::straight_level(50.0, 1000.0);
    ts.free_controls = Some(vec!["elevator".into(), "throttle".into(), "aileron".into()]);
    // (first draft fixed the rudder at 0.01: infeasible wings-level with β = 0 — test-setup error)
    ts.fixed_controls.insert("rudder".into(), 0.0);
    ts.initial_controls.insert("rudder".into(), 0.2);
    let r = trim(&m, &env, &ts).unwrap();
    assert_eq!(
        r.control("rudder").map(f64::to_bits),
        Some(0.0f64.to_bits())
    );
    assert!(
        r.warnings
            .iter()
            .any(|w| w.contains("rudder") && w.contains("ignored"))
    );
    // non-free, non-fixed (default) control with a guess
    let mut ts = TrimSpec::straight_level(50.0, 1000.0);
    ts.free_controls = Some(vec!["elevator".into(), "throttle".into(), "aileron".into()]);
    ts.initial_controls.insert("rudder".into(), 0.3);
    let r = trim(&m, &env, &ts).unwrap();
    assert_eq!(r.control("rudder"), Some(0.0));
    assert!(
        r.warnings
            .iter()
            .any(|w| w.contains("rudder") && w.contains("ignored"))
    );
    println!("RC-T1: warnings {:?}", r.warnings);
    // free + fixed
    let mut ts = TrimSpec::straight_level(50.0, 1000.0);
    ts.free_controls = Some(vec!["elevator".into(), "throttle".into(), "rudder".into()]);
    ts.fixed_controls.insert("rudder".into(), 0.0);
    assert!(matches!(
        trim(&m, &env, &ts),
        Err(DynamicsError::InvalidInput(_))
    ));
    // non-finite guess
    let mut ts = TrimSpec::straight_level(50.0, 1000.0);
    ts.initial_controls.insert("elevator".into(), f64::NAN);
    assert!(matches!(
        trim(&m, &env, &ts),
        Err(DynamicsError::InvalidInput(_))
    ));
    // guess for a free control: same solution
    let mut ts = TrimSpec::straight_level(50.0, 1000.0);
    ts.initial_controls.insert("throttle".into(), 0.9);
    let r = trim(&m, &env, &ts).unwrap();
    assert!((r.control("throttle").unwrap() - base.control("throttle").unwrap()).abs() <= 1e-8);
    assert!(r.warnings.is_empty(), "{:?}", r.warnings);
}

#[test]
fn rc_t2_o3_two_branches_and_fallback_reporting() {
    let m = two_branch();
    let env = std_env();
    let at = |seed: f64| {
        let mut ts = TrimSpec::straight_level(33.2, 1000.0);
        ts.initial_alpha = Some(seed);
        trim(&m, &env, &ts).unwrap()
    };
    let pre = at(0.05);
    let post = at(0.35);
    println!(
        "RC-T2: branches α = {:.5} (seed 0.05) and {:.5} (seed 0.35); elevator {:.4} / {:.4}",
        pre.alpha,
        post.alpha,
        pre.control("elevator").unwrap(),
        post.control("elevator").unwrap()
    );
    assert!(
        post.alpha - pre.alpha > 0.1,
        "two distinct equilibria expected"
    );
    for r in [&pre, &post] {
        assert_eq!(r.seed_attempts, 1);
        assert!(r.warnings.is_empty());
        assert_equilibrium(&m, r);
    }
    // requested seed 0.6 (post-stall side) fails; the fallback lands on the pre-stall branch
    let r = at(0.6);
    println!(
        "RC-T2: requested 0.6 → α = {:.5}, attempts {}, used {}, warnings {:?}",
        r.alpha, r.seed_attempts, r.initial_alpha_used, r.warnings
    );
    assert_equilibrium(&m, &r);
    if (r.alpha - post.alpha).abs() > 1e-6 {
        assert!(r.seed_attempts > 1 && (r.initial_alpha_used - 0.6).abs() > 1e-12);
        assert!(
            r.warnings.iter().any(|w| w.contains("fallback")
                && w.contains("0.6")
                && w.contains("intended equilibrium")),
            "branch change through a fallback seed must be reported"
        );
    }
}

fn opts(dt: f64, dur: f64) -> SimOptions {
    SimOptions {
        dt,
        duration: dur,
        integrator: Integrator::Rk4,
        output_every: 1,
        renormalize_quaternion: true,
        stop_below_altitude: None,
        error_estimate: false,
    }
}

#[test]
fn rc_t3_o4_switch_sample_with_lagged_actuators() {
    let m = ga();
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
    let s1 = InputSchedule::new(&m, base.clone(), &sig).unwrap();
    let s0 = InputSchedule::constant(base.clone());
    let dt = 1.0 / 64.0;
    let a = simulate_with(&m, &env, &s1, &r.state, &opts(dt, 1.0)).unwrap();
    let b = simulate_with(&m, &env, &s0, &r.state, &opts(dt, 1.0)).unwrap();
    let t = a.get("t").unwrap();
    // t = 32·(1/64) is exact in binary
    let k = t.iter().position(|v| (*v - 0.5).abs() < 1e-12).unwrap();
    let e0 = base[0];
    assert_eq!(a.get("cmd_elevator").unwrap()[k], e0 + 0.05);
    assert_eq!(a.get("cmd_elevator").unwrap()[k - 1], e0);
    for ch in ["act_elevator", "elevator", "u", "w", "q", "M", "Fz", "nz"] {
        assert_eq!(
            a.get(ch).unwrap()[k].to_bits(),
            b.get(ch).unwrap()[k].to_bits(),
            "{ch} must be continuous at the switch (lagged actuator)"
        );
    }
    assert_ne!(
        a.get("act_elevator").unwrap()[k + 1],
        b.get("act_elevator").unwrap()[k + 1]
    );
    println!(
        "RC-T3: switch sample at t = 0.5: post-switch command, continuous actuator state and forces"
    );
}

#[test]
fn rc_t4_o7_near_pure_sideslip() {
    let env = std_env();
    let x = |v: [f64; 3]| {
        vec![
            0.0, 0.0, -1000.0, v[0], v[1], v[2], 1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0,
        ]
    };
    let side = x([1e-4, 30.0, -1e-4]);
    let m = ga();
    let u = [0.0, 0.0, 0.0, 0.5];
    let ev = m.evaluate(&env, 0.0, &side, &u);
    assert!(ev.flags & flags::ALPHA_DOT_SINGULAR != 0);
    let mut s = ga_spec();
    for e in &mut s.elements {
        if let aeroforge_dynamics::model::ElementSpec::Derivatives { derivatives, .. } = e {
            derivatives.CL_alphadot = 0.0;
            derivatives.Cm_alphadot = 0.0;
        }
    }
    let m2 = AircraftDynamicsModel::from_spec(s).unwrap();
    assert_eq!(
        m2.evaluate(&env, 0.0, &side, &u).flags & flags::ALPHA_DOT_SINGULAR,
        0
    );
    // ordinary flight: no flag
    assert_eq!(
        m.evaluate(&env, 0.0, &x([50.0, 1.0, 2.0]), &u).flags & flags::ALPHA_DOT_SINGULAR,
        0
    );
}
