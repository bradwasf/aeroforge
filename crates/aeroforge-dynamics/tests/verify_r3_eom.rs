//! Round-3 re-check of finding R5 (per-state RK4 error table after the exact actuator advance,
//! and why the altitude error grew). validation/reports/dynamics-verification.md §12.
//!
//! EXPECTATIONS AND TOLERANCES: copied from §12.1 (written before the first run).
//! * R3-E1 per-state table (dt = 0.02, true error against a dt/32 run, scenario of
//!   `sim_api.rs::integrator_error_estimate_is_consistent_with_true_error`): the verifier's own
//!   old-scheme full-state RK4 vs the crate; old/new within ±10 % of the implementer's 5.0, 61,
//!   19.7, 6.0, 5.0, 0.43 (w, q, p, θ, α, altitude).
//! * R3-E2 why the altitude error grew: (a) observed order of the new scheme's altitude error
//!   (dt halved twice) in [3.6, 4.4]; a coupling defect between the exact actuator advance and
//!   the kinematics would show ≤ 3. (b) Signed decomposition e_old = e_new + d with
//!   d = x_old − x_new (the RK4 actuator-integration contribution): at the time of the largest
//!   new altitude error, d has the opposite sign of e_new (cancellation in the old scheme).
//!
//! Scenario step note: dt = 0.04 does not put the doublet switch at 1.5 s on the step grid
//! (zero-order hold would add an O(dt) command-sampling error), so the order study uses
//! dt = 0.05, 0.025, 0.0125 (all switch times on the grid) against a 0.0125/32 reference.
#![recursion_limit = "512"]
mod common;

use aeroforge_dynamics::sim::{CommandSource, InputSchedule, SimOptions, simulate_with};
use aeroforge_dynamics::{
    AircraftDynamicsModel, Environment, Integrator, Signal, Telemetry, TrimSpec, trim,
};
use std::collections::BTreeMap;

const DUR: f64 = 6.0;
const NAMES: [&str; 6] = ["w", "q", "p", "theta", "alpha", "altitude"];

/// The verifier's own full-state RK4 (old scheme: actuator lags integrated with the rigid
/// body), commands held over each step. Written independently of `verify_recheck_eom.rs`.
fn old_scheme(
    m: &AircraftDynamicsModel,
    env: &dyn Environment,
    cmd: &dyn CommandSource,
    x0: &[f64],
    h: f64,
    n: usize,
) -> Vec<Vec<f64>> {
    let ns = m.n_states();
    let mut x = x0.to_vec();
    let mut c = vec![0.0; m.controls().len()];
    let mut hist = Vec::with_capacity(n + 1);
    hist.push(x.clone());
    let mut k = vec![vec![0.0; ns]; 4];
    let mut y = vec![0.0; ns];
    for i in 0..n {
        let t = i as f64 * h;
        cmd.commands(t, &mut c);
        for s in 0..4 {
            let (ts, w) = match s {
                0 => (t, 0.0),
                1 | 2 => (t + 0.5 * h, 0.5 * h),
                _ => (t + h, h),
            };
            for q in 0..ns {
                y[q] = if s == 0 { x[q] } else { x[q] + w * k[s - 1][q] };
            }
            let (_, rest) = k.split_at_mut(s);
            m.rhs(env, ts, &y, &c, &mut rest[0]);
        }
        for q in 0..ns {
            x[q] += h / 6.0 * (k[0][q] + 2.0 * k[1][q] + 2.0 * k[2][q] + k[3][q]);
        }
        hist.push(x.clone());
    }
    hist
}

/// (w, q, p, θ, α, altitude) from a state vector [pN pE pD u v w q0 q1 q2 q3 p q r …].
fn chans(x: &[f64]) -> [f64; 6] {
    let (q0, q1, q2, q3) = (x[6], x[7], x[8], x[9]);
    let n2 = q0 * q0 + q1 * q1 + q2 * q2 + q3 * q3;
    let theta = (2.0 * (q0 * q2 - q1 * q3) / n2).clamp(-1.0, 1.0).asin();
    [x[5], x[11], x[10], theta, x[5].atan2(x[3]), -x[2]]
}

fn state_at(tel: &Telemetry, k: usize) -> Vec<f64> {
    [
        "pN", "pE", "pD", "u", "v", "w", "q0", "q1", "q2", "q3", "p", "q", "r",
    ]
    .iter()
    .map(|c| tel.get(c).unwrap()[k])
    .collect()
}

struct Setup {
    m: AircraftDynamicsModel,
    env: aeroforge_dynamics::StandardEnvironment,
    s: InputSchedule,
    x0: Vec<f64>,
}

fn setup() -> Setup {
    let m = common::ga();
    let env = common::std_env();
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
    Setup {
        x0: tr.state.clone(),
        m,
        env,
        s,
    }
}

fn run(su: &Setup, dt: f64) -> Telemetry {
    simulate_with(
        &su.m,
        &su.env,
        &su.s,
        &su.x0,
        &SimOptions {
            dt,
            duration: DUR,
            integrator: Integrator::Rk4,
            output_every: 1,
            renormalize_quaternion: false,
            stop_below_altitude: None,
            error_estimate: false,
        },
    )
    .unwrap()
}

/// Signed error histories (per step k of the coarse grid) of the new and old schemes.
fn errors(
    su: &Setup,
    dt: f64,
    fine: &Telemetry,
    fine_stride: usize,
) -> (Vec<[f64; 6]>, Vec<[f64; 6]>) {
    let n = (DUR / dt).round() as usize;
    let new = run(su, dt);
    let old = old_scheme(&su.m, &su.env, &su.s, &su.x0, dt, n);
    let mut en = Vec::new();
    let mut eo = Vec::new();
    for (k, xo_state) in old.iter().enumerate() {
        let xf = chans(&state_at(fine, fine_stride * k));
        let xn = chans(&state_at(&new, k));
        let xo = chans(xo_state);
        en.push(std::array::from_fn(|i| xn[i] - xf[i]));
        eo.push(std::array::from_fn(|i| xo[i] - xf[i]));
    }
    (en, eo)
}

fn max_abs(e: &[[f64; 6]], i: usize) -> f64 {
    e.iter().map(|v| v[i].abs()).fold(0.0, f64::max)
}

#[test]
fn r3_e1_per_state_error_table() {
    let su = setup();
    let dt = 0.02;
    let fine = run(&su, dt / 32.0);
    let (en, eo) = errors(&su, dt, &fine, 32);
    let claimed = [5.0, 61.0, 19.7, 6.0, 5.0, 0.43];
    let mut bad = Vec::new();
    for i in 0..6 {
        let (n, o) = (max_abs(&en, i), max_abs(&eo, i));
        let r = o / n;
        let rel = r / claimed[i] - 1.0;
        println!(
            "R3-E1 {:>8}: old {o:.4e}, new {n:.4e}, old/new {r:.3} (claimed {}; {:+.1} %)",
            NAMES[i],
            claimed[i],
            100.0 * rel
        );
        if rel.abs() > 0.10 {
            bad.push(NAMES[i]);
        }
    }
    assert!(bad.is_empty(), "ratios outside ±10 % of the table: {bad:?}");
}

#[test]
fn r3_e2_why_the_altitude_error_grew() {
    let su = setup();
    let dts = [0.05, 0.025, 0.0125];
    let fine = run(&su, dts[2] / 32.0);
    let mut new_max = [[0.0; 6]; 3];
    let mut old_max = [[0.0; 6]; 3];
    let mut d_max = [[0.0; 6]; 3];
    let mut decomposition = None;
    for (j, &dt) in dts.iter().enumerate() {
        let stride = (dt / (dts[2] / 32.0)).round() as usize;
        let (en, eo) = errors(&su, dt, &fine, stride);
        for i in 0..6 {
            new_max[j][i] = max_abs(&en, i);
            old_max[j][i] = max_abs(&eo, i);
            d_max[j][i] = en
                .iter()
                .zip(&eo)
                .map(|(a, b)| (b[i] - a[i]).abs())
                .fold(0.0, f64::max);
        }
        if j == 1 {
            // dt = 0.025: signed decomposition at the time of the largest new altitude error
            let (k, _) = en
                .iter()
                .enumerate()
                .max_by(|a, b| a.1[5].abs().total_cmp(&b.1[5].abs()))
                .unwrap();
            let (e_new, e_old) = (en[k][5], eo[k][5]);
            let d = e_old - e_new;
            // correlation of e_new and d over the run (altitude)
            let num: f64 = en.iter().zip(&eo).map(|(a, b)| a[5] * (b[5] - a[5])).sum();
            let na: f64 = en.iter().map(|a| a[5] * a[5]).sum::<f64>().sqrt();
            let nd: f64 = en
                .iter()
                .zip(&eo)
                .map(|(a, b)| (b[5] - a[5]).powi(2))
                .sum::<f64>()
                .sqrt();
            decomposition = Some((k as f64 * dt, e_new, d, e_old, num / (na * nd)));
        }
    }
    for i in 0..6 {
        let ord = |e: &[[f64; 6]; 3], a: usize| (e[a][i] / e[a + 1][i]).log2();
        println!(
            "R3-E2 {:>8}: max error new {:.3e} {:.3e} {:.3e} (order {:.2}, {:.2}); old {:.3e} {:.3e} \
             {:.3e} (order {:.2}, {:.2}); |d| {:.3e} {:.3e} {:.3e} (order {:.2}, {:.2})",
            NAMES[i],
            new_max[0][i],
            new_max[1][i],
            new_max[2][i],
            ord(&new_max, 0),
            ord(&new_max, 1),
            old_max[0][i],
            old_max[1][i],
            old_max[2][i],
            ord(&old_max, 0),
            ord(&old_max, 1),
            d_max[0][i],
            d_max[1][i],
            d_max[2][i],
            ord(&d_max, 0),
            ord(&d_max, 1),
        );
    }
    let (t, e_new, d, e_old, corr) = decomposition.unwrap();
    println!(
        "R3-E2 altitude, dt 0.025, at t = {t:.3} s (largest new error): e_new {e_new:.4e}, \
         d = e_old − e_new {d:.4e}, e_old {e_old:.4e}; correlation(e_new, d) over the run {corr:.3}"
    );
    // (a) the new scheme converges at fourth order in altitude
    for a in 0..2 {
        let o = (new_max[a][5] / new_max[a + 1][5]).log2();
        assert!((3.6..=4.4).contains(&o), "altitude order {o}");
    }
    // (b) cancellation: d opposes e_new where the new error peaks
    assert!(e_new * d < 0.0, "d does not oppose e_new");
}
