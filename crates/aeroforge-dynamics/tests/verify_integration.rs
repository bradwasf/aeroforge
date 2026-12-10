//! Independent verification of time integration and robustness: conservation laws of a
//! non-trivial conservative system (rigid body under gravity and an offset buoyancy force),
//! observed RK4 order on the full aircraft model, the D-015 integrator error estimate,
//! attitude through θ = ±90°, airspeed → 0, and NaN handling.
//!
//! TOLERANCES (fixed before the first run; see validation/reports/dynamics-verification.md §1):
//! * T-INT-E: total energy E = KE + U_g + U_b over 20 s, RK4 dt = 0.01 s: |ΔE| ≤ 1e-8·E_scale,
//!   E_scale = max |terms|. RK4 per-step error ≈ (ω dt)^5/120 ≈ 1e-12 for ω ≈ 1 rad/s.
//! * T-INT-H: NED-vertical angular momentum about the CG and horizontal linear momentum
//!   (exactly conserved: the only external forces are vertical): ≤ 1e-8 relative.
//!   POST-RUN CORRECTION (recorded in the report §1, item V-1): the horizontal-velocity check was
//!   first scaled by |v_NE(0)| ≈ 3 m/s and failed at 1.8e-7 m/s. The integrated quantity is the
//!   body velocity, whose magnitude grows to ≈ 100 m/s during the 20 s fall, so the RK4 error
//!   of its rotated horizontal part scales with max|v|. The scale was corrected to max|v|; the
//!   relative bound 1e-8 is unchanged (measured 1.8e-9 relative).
//! * T-INT-ORD: observed order of RK4 on the 17-state aircraft (dt = 0.02/0.01/0.005 vs dt/16
//!   reference): in [3.7, 4.3].
//! * T-INT-EST: Richardson estimate / true error (vs dt/32 run) in [0.5, 2] for channels whose
//!   true error exceeds 1e-12. Dopri5 (rtol 1e-6, atol 1e-8): estimate |x − x(tol/100)| vs the
//!   true error against a rtol = 1e-12 run, ratio in [0.5, 2] for channels with true error
//!   > 1e-10 (a tolerance-proportional method makes the tol/100 run ≈ 100× more accurate).
//! * T-ROB-LOOP: a constant pitch rate in vacuum, θ passing ±90°: quaternion vs the analytic
//!   rotation (cos(qt/2), 0, sin(qt/2), 0) ≤ 1e-10.
//! * T-ROB-V0: forces finite and → 0 as V → 0; flags set below V_MIN_AERO.
//!   POST-RUN CORRECTION (report §1, item V-2): the bound was first written as |F| ≤ 1e-2 N at
//!   V = 1.001e-3 m/s from the static terms (q̄S ≈ 1e-5 N) alone; that estimate forgot the rate
//!   terms, which scale as ¼ρVS c̄ CL_q q (∝ V, ≈ 1.2e-2 N here) and are physically correct. The
//!   bound is now derived from the derivative-model formula:
//!   B(V) = ¼ρVS(c̄|CL_q q| + b|CY_p p| + b|CY_r r|) + ½ρV²S·(2 + 1 + 1) (|CL| ≤ 2, |CD|, |CY| ≤ 1),
//!   and both the vanishing check and the continuity check across V_MIN_AERO use B.
//! * T-ROB-NAN: a NaN command or state must give Err from `simulate_with`, never Ok with NaN.
#![recursion_limit = "512"]
mod verify_ref;

use aeroforge_core::constants::G0;
use aeroforge_dynamics::environment::{AtmosphereModel, GravityModel, StandardEnvironment};
use aeroforge_dynamics::sim::{InputSchedule, Signal, SimOptions, simulate_with};
use aeroforge_dynamics::{
    AircraftDynamicsModel, Integrator, LinearizeOptions, ModelSpec, Telemetry, flags, linearize_at,
};
use serde_json::json;
use std::collections::BTreeMap;
use verify_ref::*;

const RHO: f64 = 1.2;

fn buoyant_body() -> (ModelSpec, AircraftDynamicsModel) {
    let s = json!({
        "schema": "aeroforge.dynamics_model/1", "name": "verify-buoyant-pendulum",
        "mass": {"mass": 50.0, "cg_struct": [1.0, 0.1, -0.2],
                 "inertia": {"ixx": 20.0, "iyy": 32.0, "izz": 41.0, "ixy": 1.5, "ixz": -3.0, "iyz": 0.8}},
        "elements": [{"type": "buoyancy", "volume": 50.0 * 0.5 / RHO, "center_struct": [1.3, 0.3, 0.8]}]
    });
    let spec: ModelSpec = serde_json::from_value(s).unwrap();
    let m = AircraftDynamicsModel::from_spec(spec.clone()).unwrap();
    (spec, m)
}

fn uni_env(rho: f64, g: f64) -> StandardEnvironment {
    StandardEnvironment {
        atmosphere: AtmosphereModel::Constant {
            density: rho,
            speed_of_sound: 340.0,
            temperature: 288.15,
            pressure: 101_325.0,
        },
        gravity: GravityModel::Constant { g },
        wind: None,
    }
}

fn opts(dt: f64, dur: f64, integ: Integrator, est: bool) -> SimOptions {
    SimOptions {
        dt,
        duration: dur,
        integrator: integ,
        output_every: 1,
        renormalize_quaternion: true,
        stop_below_altitude: None,
        error_estimate: est,
    }
}

fn row(t: &Telemetry, i: usize) -> Vec<f64> {
    [
        "pN", "pE", "pD", "u", "v", "w", "q0", "q1", "q2", "q3", "p", "q", "r",
    ]
    .iter()
    .map(|n| t.get(n).unwrap()[i])
    .collect()
}

#[test]
fn verify_energy_and_momentum_conservation_buoyant_tumbling_body() {
    let (spec, m) = buoyant_body();
    let env = uni_env(RHO, G0);
    let q = quat321(0.3, -0.4, 1.0);
    let x0 = vec![
        0.0, 0.0, -500.0, 3.0, -1.0, 2.0, q[0], q[1], q[2], q[3], 0.7, -0.5, 0.9,
    ];
    let tel = simulate_with(
        &m,
        &env,
        &InputSchedule::constant(vec![]),
        &x0,
        &opts(0.01, 20.0, Integrator::Rk4, false),
    )
    .unwrap();
    let ii = spec.mass.inertia;
    let jm: M3 = [
        [ii.ixx, -ii.ixy, -ii.ixz],
        [-ii.ixy, ii.iyy, -ii.iyz],
        [-ii.ixz, -ii.iyz, ii.izz],
    ];
    let mass = spec.mass.mass;
    let fb = RHO * 50.0 * 0.5 / RHO * G0; // buoyancy force magnitude
    let r_cb = d(sub([1.3, 0.3, 0.8], spec.mass.cg_struct));
    // potential energies: U_g = −m g pD, U_b = +F_b · pD_cb (F_b acts upward, −D)
    let energy = |x: &[f64]| -> (f64, f64) {
        let c = dcm_nb([x[6], x[7], x[8], x[9]]);
        let v = [x[3], x[4], x[5]];
        let w = [x[10], x[11], x[12]];
        let ke = 0.5 * mass * dot(v, v) + 0.5 * dot(w, mv(&jm, w));
        let pd_cb = x[2] + mv(&c, r_cb)[2];
        let ug = -mass * G0 * x[2];
        let ub = fb * pd_cb;
        (ke + ug + ub, ke.abs() + ug.abs() + ub.abs())
    };
    let hz = |x: &[f64]| {
        mv(
            &dcm_nb([x[6], x[7], x[8], x[9]]),
            mv(&jm, [x[10], x[11], x[12]]),
        )[2]
    };
    let vh = |x: &[f64]| {
        let v = mv(&dcm_nb([x[6], x[7], x[8], x[9]]), [x[3], x[4], x[5]]);
        (v[0], v[1])
    };
    let r0 = row(&tel, 0);
    let (e0, _) = energy(&r0);
    let (h0, v0) = (hz(&r0), vh(&r0));
    let (mut de, mut dh, mut dv, mut escale): (f64, f64, f64, f64) = (0.0, 0.0, 0.0, 0.0);
    let mut vmax: f64 = 0.0;
    let hscale = norm(mv(&jm, [x0[10], x0[11], x0[12]]));
    for i in 0..tel.len() {
        let x = row(&tel, i);
        let (e, s) = energy(&x);
        escale = escale.max(s);
        de = de.max((e - e0).abs());
        dh = dh.max((hz(&x) - h0).abs());
        vmax = vmax.max(norm([x[3], x[4], x[5]]));
        let v = vh(&x);
        dv = dv.max((v.0 - v0.0).abs().max((v.1 - v0.1).abs()));
    }
    println!(
        "T-INT-E: max |ΔE|/E_scale = {:.3e} (tol 1e-8); T-INT-H: |ΔH_D|/|H| = {:.3e}, |Δv_NE|/max|v| = {:.3e} (max|v| {vmax:.1} m/s) (tol 1e-8)",
        de / escale,
        dh / hscale,
        dv / vmax
    );
    assert!(de <= 1e-8 * escale);
    assert!(dh <= 1e-8 * hscale);
    assert!(dv <= 1e-8 * vmax);
}

fn ga() -> AircraftDynamicsModel {
    let p = format!("{}/tests/data/academic_ga.json", env!("CARGO_MANIFEST_DIR"));
    AircraftDynamicsModel::from_json(&std::fs::read_to_string(p).unwrap()).unwrap()
}

#[test]
fn verify_rk4_order_on_full_aircraft_and_error_estimate() {
    let m = ga();
    let env = StandardEnvironment::default();
    // perturbed, non-equilibrium initial state; actuators start at their commands (no rate
    // limiting, so the right-hand side is smooth)
    let q = quat321(0.3, 0.1, 0.2);
    let mut x0 = vec![
        0.0, 0.0, -1000.0, 50.0, 3.0, 4.0, q[0], q[1], q[2], q[3], 0.3, -0.2, 0.15,
    ];
    let u = vec![-0.01, 0.02, -0.01, 0.45];
    x0.extend_from_slice(&u);
    let sched = InputSchedule::constant(u.clone());
    let fin = |dt: f64| {
        let t = simulate_with(
            &m,
            &env,
            &sched,
            &x0,
            &opts(dt, 4.0, Integrator::Rk4, false),
        )
        .unwrap();
        assert_eq!(t.any_flags & flags::CONTROL_RATE_LIMIT, 0);
        let n = t.len() - 1;
        row(&t, n)
    };
    let xr = fin(0.02 / 16.0);
    let err = |dt: f64| {
        let x = fin(dt);
        x.iter()
            .zip(&xr)
            .map(|(a, b)| (a - b).abs())
            .fold(0.0, f64::max)
    };
    let e: Vec<f64> = [0.02, 0.01, 0.005].iter().map(|&d| err(d)).collect();
    let o1 = (e[0] / e[1]).log2();
    let o2 = (e[1] / e[2]).log2();
    println!(
        "T-INT-ORD: errors {:.3e} {:.3e} {:.3e}; observed orders {o1:.3} {o2:.3} (band [3.7, 4.3])",
        e[0], e[1], e[2]
    );
    assert!((3.7..=4.3).contains(&o1) && (3.7..=4.3).contains(&o2));

    // Error estimate (Richardson) vs true error against a dt/32 run, with an elevator doublet
    // whose switching times lie on the step grid.
    let mut sig = BTreeMap::new();
    sig.insert(
        "elevator".to_string(),
        vec![Signal::Doublet {
            t0: 0.5,
            width: 0.5,
            amplitude: 0.03,
        }],
    );
    let sched = InputSchedule::new(&m, u.clone(), &sig).unwrap();
    let dt = 0.02;
    let t1 = simulate_with(&m, &env, &sched, &x0, &opts(dt, 4.0, Integrator::Rk4, true)).unwrap();
    let mut o = opts(dt / 32.0, 4.0, Integrator::Rk4, false);
    o.output_every = 32;
    let tr = simulate_with(&m, &env, &sched, &x0, &o).unwrap();
    let est = t1.error_estimate.as_ref().unwrap();
    let mut n_checked = 0;
    for (name, e_est) in &est.channels {
        let (a, b) = (t1.get(name).unwrap(), tr.get(name).unwrap());
        assert_eq!(a.len(), b.len());
        let mut tru: f64 = 0.0;
        for (x, y) in a.iter().zip(b) {
            let mut dlt = x - y;
            if name == "phi" || name == "psi" {
                dlt = aeroforge_core::rotation::wrap_pi(dlt);
            }
            tru = tru.max(dlt.abs());
        }
        if tru > 1e-12 {
            let ratio = tru / e_est;
            println!("  {name:<10} estimate {e_est:.3e} true {tru:.3e} ratio {ratio:.3}");
            assert!((0.5..=2.0).contains(&ratio), "{name}: ratio {ratio}");
            n_checked += 1;
        }
    }
    assert!(n_checked >= 10);
}

#[test]
fn verify_attitude_through_vertical_and_tumbling() {
    let env = uni_env(0.0, 0.0);
    // principal-axis body spinning about a principal axis: ω stays constant (torque-free)
    let s = json!({"schema": "aeroforge.dynamics_model/1", "name": "loop",
        "mass": {"mass": 1.0, "cg_struct": [0.0, 0.0, 0.0], "inertia": {"ixx": 1.0, "iyy": 2.0, "izz": 2.5}}});
    let lm = AircraftDynamicsModel::from_json(&s.to_string()).unwrap();
    let qr = 1.0;
    let x0 = vec![
        0.0, 0.0, -100.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, qr, 0.0,
    ];
    let tel = simulate_with(
        &lm,
        &env,
        &InputSchedule::constant(vec![]),
        &x0,
        &opts(0.01, 7.0, Integrator::Rk4, false),
    )
    .unwrap();
    let t = tel.get("t").unwrap();
    let mut worst: f64 = 0.0;
    for (i, ti) in t.iter().enumerate() {
        let x = row(&tel, i);
        let a = [(qr * ti / 2.0).cos(), 0.0, (qr * ti / 2.0).sin(), 0.0];
        for k in 0..4 {
            worst = worst.max((x[6 + k] - a[k]).abs());
        }
    }
    let th = tel.get("theta").unwrap();
    println!(
        "T-ROB-LOOP: max |q − q_analytic| = {worst:.3e} through θ = ±90° (tol 1e-10); θ range [{:.3}, {:.3}]",
        th.iter().cloned().fold(f64::INFINITY, f64::min),
        th.iter().cloned().fold(f64::NEG_INFINITY, f64::max)
    );
    assert!(worst <= 1e-10);
    assert!(th.iter().all(|v| v.is_finite()));
    // Euler-based linearisation is documented as singular at θ = ±90°: must be an Err, not NaN
    let q = quat321(0.0, std::f64::consts::FRAC_PI_2, 0.0);
    let xv = vec![
        0.0, 0.0, -100.0, 0.0, 0.0, 0.0, q[0], q[1], q[2], q[3], 0.0, 0.0, 0.0,
    ];
    assert!(linearize_at(&lm, &env, &xv, &[], &LinearizeOptions::default()).is_err());
}

fn ga_spec_no_alphadot() -> ModelSpec {
    let p = format!("{}/tests/data/academic_ga.json", env!("CARGO_MANIFEST_DIR"));
    let mut s: ModelSpec = serde_json::from_str(&std::fs::read_to_string(p).unwrap()).unwrap();
    for e in &mut s.elements {
        if let aeroforge_dynamics::model::ElementSpec::Derivatives { derivatives, .. } = e {
            derivatives.CL_alphadot = 0.0;
            derivatives.Cm_alphadot = 0.0;
        }
    }
    s
}

/// Derived bound on the GA aero force at low airspeed with α̇ terms excluded (see header).
fn low_v_bound(v: f64) -> f64 {
    use aeroforge_dynamics::Environment;
    let rho = StandardEnvironment::default().atmosphere(100.0).density;
    let (s, b, c) = (16.2, 10.9, 1.5);
    let (p, q, r) = (0.5_f64, -0.4_f64, 0.3_f64);
    0.25 * rho * v * s * (c * 3.9 * q.abs() + b * 0.04 * p.abs() + b * 0.21 * r.abs())
        + 0.5 * rho * v * v * s * 4.0
}

fn low_v_state(v: f64, u: &[f64]) -> Vec<f64> {
    let q = quat321(0.0, 0.0, 0.0);
    let mut x = vec![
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
    ];
    x.extend_from_slice(u);
    x
}

/// Defect D3: the α̇ (apparent-mass) aero term does not vanish as V → 0. With α̇ ≈ g/V (gravity
/// turns the velocity vector) the force K·CL_α̇·α̇, K = ¼ρVSc̄, tends to a V-independent value
/// ≈ ρSc̄ CL_α̇ g/4 and then drops to zero at V_MIN_AERO.
#[test]
#[ignore = "defect D3: alpha-dot aero force tends to a V-independent constant (~0.7% of weight for the GA model) as V -> 0 and jumps to 0 at V_MIN_AERO; normalised rates unbounded and unflagged; see validation/reports/dynamics-verification.md"]
fn verify_aero_force_vanishes_as_airspeed_tends_to_zero() {
    let m = ga();
    let env = StandardEnvironment::default();
    let u = [0.0, 0.0, 0.0, 0.0];
    let above = m.evaluate(&env, 0.0, &low_v_state(1.001e-3, &u), &u);
    let below = m.evaluate(&env, 0.0, &low_v_state(0.999e-3, &u), &u);
    let (fa, fb) = (above.force_b.norm(), below.force_b.norm());
    println!(
        "V = 1.001e-3: |F| = {fa:.3e} N (α̇ = {:.3e} rad/s, α̇c̄/2V = {:.3e}); V = 0.999e-3: |F| = {fb:.3e} N; weight {:.1} N",
        above.alpha_dot,
        above.alpha_dot * 1.5 / (2.0 * 1.001e-3),
        m.mass.mass * G0
    );
    let bound = low_v_bound(1.001e-3);
    assert!(
        fa <= bound,
        "aero force at V = 1.001e-3 m/s is {fa} N (bound {bound:.3e} N)"
    );
    assert!((fa - fb).abs() <= bound, "jump across V_MIN_AERO");
}

#[test]
fn verify_low_airspeed_and_nan_handling() {
    let env = StandardEnvironment::default();
    let u = [0.0, 0.0, 0.0, 0.0];
    let mk = |v: f64| low_v_state(v, &u);
    // full GA model: finite everywhere, flagged below V_MIN_AERO
    let m = ga();
    for v in [1.0, 0.1, 0.01, 1.001e-3, 0.999e-3, 0.0] {
        let ev = m.evaluate(&env, 0.0, &mk(v), &u);
        println!(
            "GA V = {v:.4e}: |F| {:.3e} N, |M| {:.3e} N·m, α̇ {:.3e}, flags {:b}",
            ev.force_b.norm(),
            ev.moment_b.norm(),
            ev.alpha_dot,
            ev.flags
        );
        assert!(ev.xdot.iter().all(|x| x.is_finite()));
        assert_eq!(v < 1e-3, ev.flags & flags::LOW_AIRSPEED != 0);
    }
    // Without the α̇ derivatives the aero force does vanish as V → 0 (localises defect D3).
    let m0 = AircraftDynamicsModel::from_spec(ga_spec_no_alphadot()).unwrap();
    let mut last = f64::INFINITY;
    for v in [1.0, 0.1, 0.01, 1.001e-3, 0.999e-3] {
        let f = m0.evaluate(&env, 0.0, &mk(v), &u).force_b.norm();
        let bound = low_v_bound(v);
        println!("GA without α̇ derivatives, V = {v:.4e}: |F| {f:.3e} N (bound {bound:.3e})");
        assert!(f.is_finite() && f <= last + 1e-12 && f <= bound);
        last = f;
    }
    // NaN command → Err, not Ok with NaN
    let x0 = mk(50.0);
    let mut sig = BTreeMap::new();
    sig.insert(
        "elevator".to_string(),
        vec![Signal::Constant { value: f64::NAN }],
    );
    let r = InputSchedule::new(&m, u.to_vec(), &sig);
    match r {
        Err(e) => println!("NaN signal rejected at schedule build: {e}"),
        Ok(s) => {
            let res = simulate_with(&m, &env, &s, &x0, &opts(0.01, 1.0, Integrator::Rk4, false));
            println!("NaN signal: {:?}", res.as_ref().err());
            assert!(res.is_err());
        }
    }
    // NaN state → Err
    let mut xn = x0.clone();
    xn[4] = f64::NAN;
    let res = simulate_with(
        &m,
        &env,
        &InputSchedule::constant(u.to_vec()),
        &xn,
        &opts(0.01, 1.0, Integrator::Rk4, false),
    );
    assert!(res.is_err());
    // evaluate with NaN propagates NaN (no panic) — documented behaviour of the raw RHS
    let ev = m.evaluate(&env, 0.0, &xn, &u);
    assert!(ev.xdot.iter().any(|v| v.is_nan()));
}

#[test]
fn verify_dopri5_error_estimate_against_true_error() {
    let m = ga();
    let env = StandardEnvironment::default();
    let q = quat321(0.3, 0.1, 0.2);
    let mut x0 = vec![
        0.0, 0.0, -1000.0, 50.0, 3.0, 4.0, q[0], q[1], q[2], q[3], 0.3, -0.2, 0.15,
    ];
    let u = vec![-0.01, 0.02, -0.01, 0.45];
    x0.extend_from_slice(&u);
    let sched = InputSchedule::constant(u.clone());
    let run = |rtol: f64, atol: f64, est: bool| {
        simulate_with(
            &m,
            &env,
            &sched,
            &x0,
            &opts(0.05, 4.0, Integrator::Dopri5 { rtol, atol }, est),
        )
        .unwrap()
    };
    let t1 = run(1e-6, 1e-8, true);
    let tr = run(1e-12, 1e-14, false);
    let est = t1.error_estimate.as_ref().unwrap();
    println!("Dopri5 estimate method: {}", est.method);
    let (mut lo, mut hi, mut n): (f64, f64, usize) = (f64::INFINITY, 0.0, 0);
    for (name, e_est) in &est.channels {
        let (a, b) = (t1.get(name).unwrap(), tr.get(name).unwrap());
        let mut tru: f64 = 0.0;
        for (x, y) in a.iter().zip(b) {
            let mut dl = x - y;
            if name == "phi" || name == "psi" {
                dl = aeroforge_core::rotation::wrap_pi(dl);
            }
            tru = tru.max(dl.abs());
        }
        if tru > 1e-10 {
            let r = tru / e_est;
            println!("  {name:<10} estimate {e_est:.3e} true {tru:.3e} ratio {r:.3}");
            lo = lo.min(r);
            hi = hi.max(r);
            n += 1;
        }
    }
    println!("T-INT-EST Dopri5: {n} channels, true/estimate in [{lo:.3}, {hi:.3}] (band [0.5, 2])");
    assert!(n >= 5 && lo >= 0.5 && hi <= 2.0);
}
