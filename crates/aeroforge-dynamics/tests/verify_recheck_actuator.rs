//! Re-check (second independent verifier) of the D2 fix: exact actuator advance, coupling with
//! the rigid-body integration, and the initial-state fixed-step stability check.
//!
//! EXPECTATIONS AND TOLERANCES (written before the first run):
//! * RC-A1 `actuator_exact` vs the verifier's own piecewise solution of δ̇ = sat_R((u − δ)/τ)
//!   (derived in the report §10: slew at −sgn(e₀)R until |e| = Rτ, then exponential): 1e-15
//!   absolute (a few roundings of O(1) quantities). Flow (semigroup) property
//!   φ(s₁ + s₂) = φ(s₂)∘φ(s₁) for splits that put the rate-limit → linear switch inside either
//!   piece: 1e-14. Oracle: classical RK4 at h = τ/4000 on the ODE itself: 1e-10 (local error at
//!   the C¹ switch O(h³R/τ) ≈ 1e-14; elsewhere O((h/τ)⁵)).
//! * RC-A2 in `simulate_with` (GA, τ = 0.05 s, R = 1 rad/s, RK4, dt = 0.1 s > 2.785τ): the
//!   act_elevator channel equals the own piecewise solution at every sample to 1e-14, through a
//!   step and a reversal whose rate-limited → linear switches fall inside steps.
//! * RC-A3 coupling: rigid-body states from `simulate_with` (RK4 with exact actuators) vs the
//!   verifier's own full-state RK4 oracle at h = dt/64 (lags integrated with the rigid body,
//!   same zero-order-hold commands). Lag only (no rate limit): observed order between
//!   dt = 1/32, 1/64 and 1/128 s in [3.7, 4.3] — forces evaluated with start-of-step
//!   actuator positions would give order 1. With rate limits (switches inside steps, δ only C¹
//!   there): observed order ≥ 2.7. CORRECTION after the first run (measured orders 3.58 and
//!   2.33; e/h³ = 3.45, 2.31, 3.67): the error is O(h³) from the C¹ kink, but the switch
//!   instant moves inside the step as dt changes, so the constant fluctuates and a pairwise
//!   order is not a robust measure. Replaced by: e·h⁻³ bounded, max/min ≤ 2.5 over
//!   dt = 1/32 … 1/256 s (a first-order coupling error would grow it 64× over that range,
//!   a second-order one 8×).
//! * RC-A4 stability check: a run that is stable at the initial state but whose decaying roll
//!   mode leaves the RK4 stability region later (speed builds up in a dive) must be refused,
//!   flagged, or produce an error. Otherwise it is DEFECT R4. Reference: Dopri5 (rtol 1e-9).
//!   The run is "wrong" if max |p − p_ref| > 10 × the trimmed-roll-rate scale 1e-3 rad/s.
mod common;
use aeroforge_core::integrate::{FixedMethod, FixedWorkspace, OdeSystem, step_fixed};
use aeroforge_dynamics::model::actuator_exact;
use aeroforge_dynamics::sim::{CommandSource, InputSchedule, SimOptions, simulate_with};
use aeroforge_dynamics::{AircraftDynamicsModel, Environment, Integrator, Signal, TrimSpec, trim};
use common::*;
use std::collections::BTreeMap;

/// Verifier's own solution of δ̇ = sat_R((u − δ)/τ), δ(0) = x0, written from the case analysis:
/// e = δ − u; |e| > Rτ ⇒ ė = −sgn(e)R (constant slew) until |e| = Rτ at s* = (|e₀| − Rτ)/R;
/// |e| ≤ Rτ ⇒ ė = −e/τ (stays inside, since |e| decreases).
fn own_lag(x0: f64, u: f64, tau: f64, r: f64, s: f64) -> f64 {
    let e0 = x0 - u;
    let band = r * tau;
    if e0.abs() <= band {
        return u + e0 * (-s / tau).exp();
    }
    let sg = if e0 > 0.0 { 1.0 } else { -1.0 };
    let s_star = (e0.abs() - band) / r;
    if s <= s_star {
        u + sg * (e0.abs() - r * s)
    } else {
        u + sg * band * (-(s - s_star) / tau).exp()
    }
}

struct LagOde(f64, f64, f64);
impl OdeSystem for LagOde {
    fn dim(&self) -> usize {
        1
    }
    fn rhs(&self, _t: f64, y: &[f64], d: &mut [f64]) {
        d[0] = ((self.0 - y[0]) / self.1).clamp(-self.2, self.2);
    }
}

#[test]
fn rc_a1_exact_lag_vs_own_solution_flow_property_and_fine_rk4() {
    let cases = [
        (0.0, 0.2, 0.01, 0.5),
        (0.4, -0.3, 0.05, 2.0),
        (0.1, 0.12, 0.02, 1.0), // inside the band from the start
        (-0.2, 0.3, 0.05, 1.0), // 0.5 > Rτ = 0.05
        (0.0, 0.05, 0.05, 1.0), // exactly on the band edge
        (0.3, 0.3, 0.05, 1.0),  // at rest
        (0.0, 0.3, 0.05, f64::INFINITY),
    ];
    let mut w_own: f64 = 0.0;
    let mut w_flow: f64 = 0.0;
    let mut w_rk: f64 = 0.0;
    for &(x0, u, tau, r) in &cases {
        for k in 0..=200 {
            let s = k as f64 * 0.005;
            let a = actuator_exact(x0, u, tau, r, s);
            let b = own_lag(x0, u, tau, r, s);
            w_own = w_own.max((a - b).abs());
            assert!(
                (a - b).abs() <= 1e-15,
                "{x0},{u},{tau},{r} s={s}: {a} vs {b}"
            );
            for f in [0.1, 0.37, 0.5, 0.83] {
                let s1 = f * s;
                let c = actuator_exact(actuator_exact(x0, u, tau, r, s1), u, tau, r, s - s1);
                w_flow = w_flow.max((c - a).abs());
                assert!((c - a).abs() <= 1e-14, "flow property at s={s}, split {f}");
            }
        }
        if r.is_finite() {
            let h = tau / 4000.0;
            let mut y = vec![x0];
            let mut ws = FixedWorkspace::new(1);
            let n = (1.0 / h).round() as usize;
            for i in 0..n {
                step_fixed(
                    &LagOde(u, tau, r),
                    FixedMethod::Rk4,
                    i as f64 * h,
                    &mut y,
                    h,
                    &mut ws,
                )
                .unwrap();
            }
            let e = (y[0] - actuator_exact(x0, u, tau, r, n as f64 * h)).abs();
            w_rk = w_rk.max(e);
            assert!(e <= 1e-10, "fine RK4 {e}");
        }
    }
    println!(
        "RC-A1: max |exact − own| = {w_own:.2e} (tol 1e-15); flow property {w_flow:.2e} (tol 1e-14); \
         fine RK4 oracle {w_rk:.2e} (tol 1e-10)"
    );
}

fn sched(m: &AircraftDynamicsModel, base: Vec<f64>, sig: &[(&str, Signal)]) -> InputSchedule {
    let mut map: BTreeMap<String, Vec<Signal>> = BTreeMap::new();
    for (n, s) in sig {
        map.entry(n.to_string()).or_default().push(s.clone());
    }
    InputSchedule::new(m, base, &map).unwrap()
}

fn opts(dt: f64, dur: f64, integ: Integrator, renorm: bool) -> SimOptions {
    SimOptions {
        dt,
        duration: dur,
        integrator: integ,
        output_every: 1,
        renormalize_quaternion: renorm,
        stop_below_altitude: None,
        error_estimate: false,
    }
}

#[test]
fn rc_a2_simulated_actuator_matches_own_piecewise_solution_with_switches_inside_steps() {
    let m = ga();
    let env = std_env();
    let tr = trim(&m, &env, &TrimSpec::straight_level(50.0, 1000.0)).unwrap();
    let base = tr.control_vector(&m);
    let de0 = base[m.control_index("elevator").unwrap()];
    // +0.2 at t = 0.5, then −0.3 (net −0.1) at t = 1.0: each slews 0.15–0.25 rad at 1 rad/s,
    // switching to the linear phase 0.15 s / 0.25 s later, i.e. inside a 0.1 s step.
    let s = sched(
        &m,
        base.clone(),
        &[
            (
                "elevator",
                Signal::Step {
                    t0: 0.5,
                    amplitude: 0.2,
                },
            ),
            (
                "elevator",
                Signal::Step {
                    t0: 1.0,
                    amplitude: -0.3,
                },
            ),
        ],
    );
    let tel = simulate_with(
        &m,
        &env,
        &s,
        &tr.state,
        &opts(0.1, 2.0, Integrator::Rk4, true),
    )
    .unwrap();
    let t = tel.get("t").unwrap();
    let a = tel.get("act_elevator").unwrap();
    let mut worst: f64 = 0.0;
    for (ti, ai) in t.iter().zip(a) {
        let ti = *ti;
        let r = if ti < 0.5 - 1e-9 {
            de0
        } else if ti < 1.0 - 1e-9 {
            own_lag(de0, de0 + 0.2, 0.05, 1.0, ti - 0.5)
        } else {
            let d1 = own_lag(de0, de0 + 0.2, 0.05, 1.0, 0.5);
            own_lag(d1, de0 - 0.1, 0.05, 1.0, ti - 1.0)
        };
        worst = worst.max((ai - r).abs());
    }
    println!(
        "RC-A2: max |act_elevator − own piecewise| over the run = {worst:.2e} (tol 1e-14), dt/τ = 2"
    );
    assert!(worst <= 1e-14);
}

/// Verifier's own oracle: classical RK4 on the full state (rigid body + lags, the crate's
/// `rhs`) at step h, commands held over each outer step of length `dt_hold`.
fn oracle(
    m: &AircraftDynamicsModel,
    env: &dyn Environment,
    cmd: &dyn CommandSource,
    x0: &[f64],
    dt_hold: f64,
    sub: usize,
    t_end: f64,
) -> Vec<f64> {
    let n = m.n_states();
    let mut x = x0.to_vec();
    let mut c = vec![0.0; m.controls().len()];
    let h = dt_hold / sub as f64;
    let n_outer = (t_end / dt_hold).round() as usize;
    let f = |t: f64, x: &[f64], c: &[f64], d: &mut [f64]| {
        m.rhs(env, t, x, c, d);
    };
    let (mut k1, mut k2, mut k3, mut k4, mut tmp) = (
        vec![0.0; n],
        vec![0.0; n],
        vec![0.0; n],
        vec![0.0; n],
        vec![0.0; n],
    );
    for i in 0..n_outer {
        let t0 = i as f64 * dt_hold;
        cmd.commands(t0, &mut c);
        for j in 0..sub {
            let t = t0 + j as f64 * h;
            f(t, &x, &c, &mut k1);
            for q in 0..n {
                tmp[q] = x[q] + 0.5 * h * k1[q];
            }
            f(t + 0.5 * h, &tmp, &c, &mut k2);
            for q in 0..n {
                tmp[q] = x[q] + 0.5 * h * k2[q];
            }
            f(t + 0.5 * h, &tmp, &c, &mut k3);
            for q in 0..n {
                tmp[q] = x[q] + h * k3[q];
            }
            f(t + h, &tmp, &c, &mut k4);
            for q in 0..n {
                x[q] += h / 6.0 * (k1[q] + 2.0 * k2[q] + 2.0 * k3[q] + k4[q]);
            }
        }
    }
    x
}

fn final_rigid(tel: &aeroforge_dynamics::Telemetry) -> Vec<f64> {
    [
        "pN", "pE", "pD", "u", "v", "w", "q0", "q1", "q2", "q3", "p", "q", "r",
    ]
    .iter()
    .map(|n| *tel.get(n).unwrap().last().unwrap())
    .collect()
}

fn coupling_errors(rate_limited: bool, dts: &[f64]) -> Vec<f64> {
    let mut spec = ga_spec();
    if !rate_limited {
        for c in &mut spec.controls {
            c.rate_max = None;
        }
    }
    let m = AircraftDynamicsModel::from_spec(spec).unwrap();
    let env = std_env();
    let tr = trim(&m, &env, &TrimSpec::straight_level(50.0, 1000.0)).unwrap();
    let base = tr.control_vector(&m);
    // Switch times and step sizes are binary fractions, so every switch lies exactly on every
    // grid (CORRECTION after the first run: with dt = 0.02/0.01/0.005 and switches at
    // multiples of 0.04 s, floating-point grid times put some switches one step late, which
    // the zero-order hold turns into an O(dt_hold) input shift — a test-design error, not a
    // crate error; expectations unchanged). Amplitudes make the rate limit (R = 1 rad/s,
    // Rτ = 0.05 rad) active for ≈ 0.1–0.25 s after each switch.
    let s = sched(
        &m,
        base,
        &[
            (
                "elevator",
                Signal::Doublet {
                    t0: 0.25,
                    width: 0.375,
                    amplitude: 0.15,
                },
            ),
            (
                "aileron",
                Signal::Doublet {
                    t0: 0.5,
                    width: 0.75,
                    amplitude: 0.3,
                },
            ),
            (
                "rudder",
                Signal::Pulse {
                    t0: 0.75,
                    width: 0.5,
                    amplitude: -0.2,
                },
            ),
            (
                "throttle",
                Signal::Step {
                    t0: 0.0,
                    amplitude: 0.3,
                },
            ),
        ],
    );
    let t_end = 2.5;
    let x_ref = oracle(&m, &env, &s, &tr.state, 0.03125, 256, t_end);
    let mut errs = Vec::new();
    for &dt in dts {
        let tel = simulate_with(
            &m,
            &env,
            &s,
            &tr.state,
            &opts(dt, t_end, Integrator::Rk4, false),
        )
        .unwrap();
        let x = final_rigid(&tel);
        // scaled max error over the rigid states (position in m / 100, others as is)
        let e = (0..13)
            .map(|i| (x[i] - x_ref[i]).abs() / if i < 3 { 100.0 } else { 1.0 })
            .fold(0.0, f64::max);
        errs.push(e);
    }
    errs
}

#[test]
fn rc_a3_rigid_body_order_with_exact_actuators_lag_only() {
    let e = coupling_errors(false, &[0.03125, 0.015625, 0.0078125]);
    let p1 = (e[0] / e[1]).log2();
    let p2 = (e[1] / e[2]).log2();
    println!(
        "RC-A3 (lag only): errors {e:?}, observed orders {p1:.3}, {p2:.3} (expected [3.7, 4.3])"
    );
    assert!((3.7..=4.3).contains(&p1) && (3.7..=4.3).contains(&p2));
}

#[test]
fn rc_a3b_rigid_body_order_with_rate_limited_actuators() {
    let dts = [0.03125, 0.015625, 0.0078125, 0.00390625];
    let e = coupling_errors(true, &dts);
    let c: Vec<f64> = e.iter().zip(dts).map(|(e, h)| e / h.powi(3)).collect();
    let (lo, hi) = c
        .iter()
        .fold((f64::INFINITY, 0.0f64), |(a, b), v| (a.min(*v), b.max(*v)));
    println!(
        "RC-A3b (rate limited): errors {e:?}; e/h³ = {c:?} (max/min = {:.2}, expected ≤ 2.5)",
        hi / lo
    );
    assert!(hi / lo <= 2.5);
}

/// GA with Cl_p × 10 (as the implementer's `stiff_roll_ga`): roll subsidence λ ∝ ρV.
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
fn rc_a4_step_size_instability_entered_after_start_is_not_silent() {
    let m = stiff_roll_ga();
    let env = std_env();
    let tr = trim(&m, &env, &TrimSpec::straight_level(50.0, 1000.0)).unwrap();
    let base = tr.control_vector(&m);
    // nose-down elevator and full throttle: the aircraft dives and accelerates; a small aileron
    // pulse excites the roll mode
    let s = sched(
        &m,
        base,
        &[
            (
                "elevator",
                Signal::Step {
                    t0: 0.0,
                    amplitude: 0.06,
                },
            ),
            (
                "throttle",
                Signal::Step {
                    t0: 0.0,
                    amplitude: 0.5,
                },
            ),
            (
                "aileron",
                Signal::Pulse {
                    t0: 1.0,
                    width: 0.1,
                    amplitude: 0.01,
                },
            ),
        ],
    );
    // dt·λ(50 m/s) ≈ −2.5 (inside RK4's real-axis interval [−2.785, 0]): accepted at t = 0.
    // Runs of several durations: a run that ends before the divergence becomes non-finite
    // returns Ok; it must then agree with the reference (or carry a flag).
    let dt = 0.025;
    let dp = Integrator::Dopri5 {
        rtol: 1e-9,
        atol: 1e-11,
    };
    let reference = simulate_with(&m, &env, &s, &tr.state, &opts(dt, 11.0, dp, true)).unwrap();
    let p_ref = reference.get("p").unwrap();
    let v_ref = reference.get("airspeed").unwrap();
    let mut silent_wrong = Vec::new();
    for t_end in [4.0, 6.0, 8.0, 9.0, 10.0, 11.0] {
        let run = simulate_with(
            &m,
            &env,
            &s,
            &tr.state,
            &opts(dt, t_end, Integrator::Rk4, true),
        );
        match run {
            Err(e) => println!("RC-A4: t_end = {t_end}: error (not silent): {e}"),
            Ok(tel) => {
                let p = tel.get("p").unwrap();
                let v = tel.get("airspeed").unwrap();
                let worst = p
                    .iter()
                    .zip(p_ref)
                    .map(|(a, b)| (a - b).abs())
                    .fold(0.0, f64::max);
                let n = p.len() - 1;
                println!(
                    "RC-A4: t_end = {t_end}: Ok; V {:.1} → {:.1} m/s (ref {:.1}); p_end {:.3e} vs ref {:.3e}; \
                     max |Δp| = {worst:.3e} rad/s; flags OR = {:#x}",
                    v[0], v[n], v_ref[n], p[n], p_ref[n], tel.any_flags
                );
                if worst > 1e-2 {
                    silent_wrong.push((t_end, worst));
                }
            }
        }
    }
    // no flag bit marks integrator instability; an Ok run must not be wrong
    assert!(
        silent_wrong.is_empty(),
        "silently wrong runs (t_end, max |Δp|): {silent_wrong:?}"
    );
}

/// Mitigation check (informative, expected to pass): when the numerical error estimate is requested,
/// the step-doubling estimate for `p` exposes the instability of RC-A4 (estimate ≥ 0.1 × the true
/// error against Dopri5 at rtol 1e-9).
#[test]
fn rc_a4b_requested_error_estimate_exposes_late_instability() {
    let m = stiff_roll_ga();
    let env = std_env();
    let tr = trim(&m, &env, &TrimSpec::straight_level(50.0, 1000.0)).unwrap();
    let base = tr.control_vector(&m);
    let s = sched(
        &m,
        base,
        &[
            (
                "elevator",
                Signal::Step {
                    t0: 0.0,
                    amplitude: 0.06,
                },
            ),
            (
                "throttle",
                Signal::Step {
                    t0: 0.0,
                    amplitude: 0.5,
                },
            ),
            (
                "aileron",
                Signal::Pulse {
                    t0: 1.0,
                    width: 0.1,
                    amplitude: 0.01,
                },
            ),
        ],
    );
    let mut o = opts(0.025, 6.0, Integrator::Rk4, true);
    o.error_estimate = true;
    // IMPLEMENTER CHANGE (R4 resolution, dynamics-verification.md §11): the along-trajectory
    // stability monitor now refuses this run (RC-A4), so the instability cannot be hidden
    // whether or not an estimate is requested. A refusal satisfies the purpose of this check
    // ("the late instability is exposed"); an Ok run must still carry an estimate that exposes
    // it, with the original bound.
    let tel = match simulate_with(&m, &env, &s, &tr.state, &o) {
        Err(e) => {
            println!("RC-A4b: run refused (instability exposed): {e}");
            return;
        }
        Ok(tel) => tel,
    };
    let dp = Integrator::Dopri5 {
        rtol: 1e-9,
        atol: 1e-11,
    };
    let r = simulate_with(&m, &env, &s, &tr.state, &opts(0.025, 6.0, dp, true)).unwrap();
    let true_err = tel
        .get("p")
        .unwrap()
        .iter()
        .zip(r.get("p").unwrap())
        .map(|(a, b)| (a - b).abs())
        .fold(0.0, f64::max);
    let est = tel
        .error_estimate
        .as_ref()
        .unwrap()
        .channels
        .iter()
        .find(|(n, _)| n == "p")
        .unwrap()
        .1;
    println!("RC-A4b: true max |Δp| = {true_err:.3e}, requested estimate = {est:.3e}");
    assert!(est >= 0.1 * true_err);
}
