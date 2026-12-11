//! Implementer tests for the round-3 resolution (validation/reports/dynamics-verification.md §13).
//!
//! EXPECTATIONS AND TOLERANCES (fixed before the first run):
//! * M-a (R3-1, deferred trigger): on the stiff-roll GA (RK4, dt 0.025) a 3 m/s headwind step
//!   forces a re-linearisation, and a 12 m/s step follows 0 … 8 steps later (inside the 8-step
//!   minimum gap for 1 … 7); every run ending 16 steps after the 12 m/s step is refused or
//!   agrees with Dopri5 to |Δp| ≤ 1e-2 rad/s (the verifier's R3-M3 threshold); when refused,
//!   the run ending at the refusal time is Ok and meets the same bound.
//! * M-b (R3-1, density): a density step (×1.3 at unchanged altitude, inertial and airspeed)
//!   through a custom `Environment`; same criterion. Roll damping scales with ρV, so this moves
//!   the roll mode outside RK4's region; the old trigger (speed, altitude) cannot see it.
//!   When refused, the run ending at the refusal time is Ok and meets the same bound.
//! * M-c (no false positive): the unmodified GA in the same headwind step, RK4 dt 0.01, 60 s: Ok.
//! * L-a (O-R3-1): `reynolds_75` = ρ·0.75ΩR·c/μ(T) with the test's own Sutherland law
//!   (US 1976 eq. 51, β = 1.458e-6, S = 110.4 K; SOURCES.md [US76]): relative difference
//!   ≤ 1e-12 (rounding only).
//! * L-b: the academic quad (no `cl_max`) in hover is flagged `ROTOR_CL_MAX_DEFAULT_LOW_RE`; with
//!   `cl_max` = `LOW_RE_CL_MAX_NACA0009` it is not; the flag switches at Re_75 = 2e5 to within
//!   a relative 1e-6 in Ω (own Sutherland law with β = 1.458e-6, S = 110.4 K).
//! * L-c: with `cl_max` = 0.84 the stall flag switches where the own closed-form hover loading
//!   `max(6C_T/σ, a|α_75|)` crosses 0.84, to a relative 1e-9 in θ0.
//! * P-a (R3-2): telemetry and trim results carry `PHYSICS_REVISION`; a trim result saved
//!   without the field reads back as 0 (unknown).
#![recursion_limit = "512"]
mod common;

use aeroforge_core::Vec3;
use aeroforge_dynamics::environment::AtmosphereSample;
use aeroforge_dynamics::model::ElementSpec;
use aeroforge_dynamics::rotor::{
    CL_MAX_DEFAULT_MIN_RE, LOW_RE_CL_MAX_NACA0009, RotorElement, RotorSpec,
};
use aeroforge_dynamics::sim::{InputSchedule, SimOptions, simulate_with};
use aeroforge_dynamics::{
    AircraftDynamicsModel, DynamicsError, Environment, Integrator, ModelSpec, PHYSICS_REVISION,
    Signal, StandardEnvironment, Telemetry, TrimResult, TrimSpec, flags, trim,
};
use common::*;
use std::collections::BTreeMap;

const DP: Integrator = Integrator::Dopri5 {
    rtol: 1e-9,
    atol: 1e-11,
};

fn opts(dt: f64, dur: f64, integ: Integrator) -> SimOptions {
    SimOptions {
        dt,
        duration: dur,
        integrator: integ,
        output_every: 1,
        renormalize_quaternion: true,
        stop_below_altitude: None,
        error_estimate: false,
    }
}

fn pulse_sched(m: &AircraftDynamicsModel, base: Vec<f64>, t0: f64) -> InputSchedule {
    let mut map: BTreeMap<String, Vec<Signal>> = BTreeMap::new();
    map.insert(
        "aileron".into(),
        vec![Signal::Pulse {
            t0,
            width: 0.1,
            amplitude: 0.01,
        }],
    );
    InputSchedule::new(m, base, &map).unwrap()
}

/// The verifier's stiff-roll GA (Cl_p × 10), roll mode near RK4's limit at dt 0.025, 50 m/s.
fn stiff_roll_ga() -> AircraftDynamicsModel {
    let mut s = ga_spec();
    for e in &mut s.elements {
        if let ElementSpec::Derivatives { derivatives, .. } = e {
            derivatives.Cl_p *= 10.0;
        }
    }
    AircraftDynamicsModel::from_spec(s).unwrap()
}

/// Standard atmosphere and gravity with a headwind of `pre` m/s from `t_pre` and `wind` m/s from
/// `t_g` (air moving south, aircraft flying north: airspeed rises, inertial speed does not) and
/// the density
/// multiplied by `density` below the altitude `h_switch` (`Environment::atmosphere` has no time
/// argument, so the density step is placed in altitude).
struct Step {
    base: StandardEnvironment,
    t_pre: f64,
    pre: f64,
    t_g: f64,
    wind: f64,
    density: f64,
    h_switch: f64,
}

impl Environment for Step {
    fn atmosphere(&self, h: f64) -> AtmosphereSample {
        let mut a = self.base.atmosphere(h);
        if h < self.h_switch {
            a.density *= self.density;
        }
        a
    }
    fn gravity_ned(&self, p: &Vec3) -> Vec3 {
        self.base.gravity_ned(p)
    }
    fn wind_ned(&self, t: f64, _p: &Vec3) -> Vec3 {
        if t >= self.t_g {
            Vec3::new(-self.wind, 0.0, 0.0)
        } else if t >= self.t_pre {
            Vec3::new(-self.pre, 0.0, 0.0)
        } else {
            Vec3::zeros()
        }
    }
}

fn max_dp(a: &Telemetry, b: &Telemetry) -> f64 {
    let (pa, pb) = (a.get("p").unwrap(), b.get("p").unwrap());
    pa.iter()
        .zip(pb)
        .map(|(x, y)| (x - y).abs())
        .fold(0.0, f64::max)
}

/// Run to `t_end` with RK4; Ok(|Δp| vs Dopri5) or Err(refusal time).
fn refused_or_dp(
    m: &AircraftDynamicsModel,
    env: &dyn Environment,
    s: &InputSchedule,
    x0: &[f64],
    dt: f64,
    t_end: f64,
) -> Result<f64, f64> {
    match simulate_with(m, env, s, x0, &opts(dt, t_end, Integrator::Rk4)) {
        Ok(tel) => {
            let r = simulate_with(m, env, s, x0, &opts(dt, t_end, DP)).unwrap();
            Ok(max_dp(&tel, &r))
        }
        Err(DynamicsError::Simulation { t, .. }) => Err(t),
        Err(e) => panic!("unexpected error {e}"),
    }
}

#[test]
fn m_a_gust_while_relinearisation_is_deferred() {
    let m = stiff_roll_ga();
    let still = std_env();
    let tr = trim(&m, &still, &TrimSpec::straight_level(50.0, 1000.0)).unwrap();
    let dt = 0.025;
    let mut bad = Vec::new();
    // A 3 m/s headwind step (6 % airspeed, still inside RK4's region: dt·λ ≈ −2.65) forces a
    // re-linearisation at step 200; the 12 m/s step follows j = 0 … 8 steps later, so for
    // 1 ≤ j < 8 it is detected while re-linearisation is deferred by MONITOR_MIN_GAP = 8.
    for j in 0..=8 {
        let t_pre = 200.0 * dt;
        let t_g = (200 + j) as f64 * dt;
        let env = Step {
            base: std_env(),
            t_pre,
            pre: 3.0,
            t_g,
            wind: 12.0,
            density: 1.0,
            h_switch: f64::NEG_INFINITY,
        };
        let s = pulse_sched(&m, tr.control_vector(&m), t_g);
        let t_end = t_g + 16.0 * dt;
        let r = refused_or_dp(&m, &env, &s, &tr.state, dt, t_end);
        println!("M-a: 3 m/s at {t_pre:.3} s, 12 m/s at {t_g:.3} s, run to {t_end:.3} s: {r:?}");
        match r {
            Ok(d) if d > 1e-2 => bad.push((t_g, t_end, d)),
            Ok(_) => {}
            Err(t_r) => {
                // the last accepted run ends at the refusal time (checks precede each step)
                let t_last = (t_r / dt).round() * dt;
                let last = refused_or_dp(&m, &env, &s, &tr.state, dt, t_last);
                println!("     run to the refusal time {t_last:.3} s: {last:?}");
                match last {
                    Ok(d) if d <= 1e-2 => {}
                    Ok(d) => bad.push((t_g, t_last, d)),
                    Err(t) => panic!("run to the refusal time refused at {t}"),
                }
            }
        }
    }
    assert!(bad.is_empty(), "accepted but wrong: {bad:?}");
}

#[test]
fn m_b_density_step_at_constant_speed_and_altitude() {
    let m = stiff_roll_ga();
    let still = std_env();
    let tr = trim(&m, &still, &TrimSpec::straight_level(50.0, 1000.0)).unwrap();
    let dt = 0.025;
    // The run starts at 1000 m (trim, initial check passes) with body w raised by 1 m/s, so the
    // aircraft sinks through 999.8 m after a fraction of a second; below it the density is
    // ×1.3. Altitude changes by ≪ 500 m and speed by ≪ 5 %: the old trigger never fires.
    let mut x0 = tr.state.clone();
    x0[5] += 1.0;
    let env = Step {
        base: std_env(),
        t_pre: f64::INFINITY,
        pre: 0.0,
        t_g: f64::INFINITY,
        wind: 0.0,
        density: 1.3,
        h_switch: 999.8,
    };
    let s = pulse_sched(&m, tr.control_vector(&m), 0.1);
    let mut bad = Vec::new();
    for k in [16usize, 32, 48] {
        let t_end = k as f64 * dt + 0.5;
        let r = refused_or_dp(&m, &env, &s, &x0, dt, t_end);
        println!("M-b: density × 1.3 below 999.8 m, run to {t_end:.3} s: {r:?}");
        match r {
            Ok(d) if d > 1e-2 => bad.push((t_end, d)),
            Ok(_) => {}
            Err(t_r) => {
                let t_last = (t_r / dt).round() * dt;
                let last = refused_or_dp(&m, &env, &s, &x0, dt, t_last);
                println!("     run to the refusal time {t_last:.3} s: {last:?}");
                match last {
                    Ok(d) if d <= 1e-2 => {}
                    Ok(d) => bad.push((t_last, d)),
                    Err(t) => panic!("run to the refusal time refused at {t}"),
                }
            }
        }
    }
    assert!(bad.is_empty(), "accepted but wrong: {bad:?}");
}

#[test]
fn m_c_gust_on_the_normal_ga_is_not_refused() {
    let m = ga();
    let still = std_env();
    let tr = trim(&m, &still, &TrimSpec::straight_level(50.0, 1000.0)).unwrap();
    let env = Step {
        base: std_env(),
        t_pre: f64::INFINITY,
        pre: 0.0,
        t_g: 5.0,
        wind: 12.0,
        density: 1.0,
        h_switch: f64::NEG_INFINITY,
    };
    let s = pulse_sched(&m, tr.control_vector(&m), 5.0);
    let r = simulate_with(&m, &env, &s, &tr.state, &opts(0.01, 60.0, Integrator::Rk4));
    println!(
        "M-c: normal GA, 12 m/s headwind step at 5 s, RK4 dt 0.01, 60 s: {}",
        match &r {
            Ok(t) => format!("Ok, flags {:#x}", t.any_flags),
            Err(e) => format!("Err {e}"),
        }
    );
    assert!(r.is_ok());
}

// ---------------------------------------------------------------------------------------------
// O-R3-1: low-Reynolds cl_max
// ---------------------------------------------------------------------------------------------

fn quad_spec() -> ModelSpec {
    serde_json::from_str(&data("academic_quad.json")).unwrap()
}

fn rotor_specs(s: &ModelSpec) -> Vec<RotorSpec> {
    s.elements
        .iter()
        .filter_map(|e| match e {
            ElementSpec::Rotor(r) => Some((**r).clone()),
            _ => None,
        })
        .collect()
}

fn with_cl_max(mut s: ModelSpec, v: Option<f64>) -> ModelSpec {
    for e in &mut s.elements {
        if let ElementSpec::Rotor(r) = e {
            r.cl_max = v;
        }
    }
    s
}

/// Own Sutherland law (US 1976 eq. 51; β = 1.458e-6 kg/(s·m·K^½), S = 110.4 K).
fn mu_own(t: f64) -> f64 {
    1.458e-6 * t.powf(1.5) / (t + 110.4)
}

#[test]
fn l_a_section_reynolds_number() {
    let rs = rotor_specs(&quad_spec());
    let r = RotorElement::new(&rs[0], &|_| Ok(0), &Vec3::zeros()).unwrap();
    assert!(r.cl_max_is_default());
    let re = r.reynolds_75(1.225, 600.0, 288.15);
    let own = 1.225 * 0.75 * 600.0 * 0.12 * 0.02 / mu_own(288.15);
    println!("L-a: Re_75 (ρ 1.225, T 288.15 K, Ω 600) crate {re:.3}, own {own:.3}");
    assert!((re / own - 1.0).abs() <= 1e-12);
}

#[test]
fn l_b_low_re_default_is_flagged_and_explicit_value_is_not() {
    let env = std_env();
    let bit = flags::ROTOR_CL_MAX_DEFAULT_LOW_RE;
    let q = quad();
    let th = trim(&q, &env, &TrimSpec::hover(100.0)).unwrap();
    let u = th.control_vector(&q);
    let ev = q.evaluate(&env, 0.0, &th.state, &u);
    println!("L-b: academic quad hover flags {:#x}", ev.flags);
    assert!(ev.flags & bit != 0);
    assert!(th.flags & bit != 0, "trim result carries the flag");
    let q2 =
        AircraftDynamicsModel::from_spec(with_cl_max(quad_spec(), Some(LOW_RE_CL_MAX_NACA0009)))
            .unwrap();
    let ev2 = q2.evaluate(&env, 0.0, &th.state, &u);
    assert!(ev2.flags & bit == 0);
    // switch at Re_75 = 2e5 in rotor speed (all four rotors at the same Ω)
    let atm = env.atmosphere(-th.state[2]);
    let om_star =
        CL_MAX_DEFAULT_MIN_RE * mu_own(atm.temperature) / (atm.density * 0.75 * 0.12 * 0.02);
    let at = |om: f64| {
        let mut c = u.clone();
        for i in 0..4 {
            c[q.control_index(&format!("omega_{}", i + 1)).unwrap()] = om;
        }
        let mut x = th.state.clone();
        for (i, ctl) in q.controls().iter().enumerate() {
            if let Some(k) = ctl.state_index {
                x[k] = c[i];
            }
        }
        q.evaluate(&env, 0.0, &x, &c).flags & bit != 0
    };
    let (lo, hi) = (at(om_star * (1.0 - 1e-6)), at(om_star * (1.0 + 1e-6)));
    println!("L-b: switch at Ω* = {om_star:.3} rad/s: flagged below {lo}, above {hi}");
    assert!(lo && !hi);
}

#[test]
fn l_c_stall_flag_with_low_re_cl_max() {
    let rs = rotor_specs(&with_cl_max(quad_spec(), Some(LOW_RE_CL_MAX_NACA0009)));
    let mut spec = rs[0].clone();
    let (sigma, a, om, rho) = (
        2.0 * 0.02 / (std::f64::consts::PI * 0.12),
        5.7,
        600.0,
        1.225,
    );
    // own closed-form hover loading: C_T = (σa/2)(θ0/3 − λ/2), λ = √(C_T/2)
    let load = |th0: f64| {
        let sa = sigma * a;
        let (qa, qb, qc) = (2.0, sa / 4.0, -sa / 2.0 * th0 / 3.0);
        let lam = (-qb + (qb * qb - 4.0 * qa * qc).sqrt()) / (2.0 * qa);
        let ct = 2.0 * lam * lam;
        (6.0 * ct / sigma).max(a * (th0 - lam / 0.75).abs())
    };
    let (mut lo, mut hi) = (0.05, 0.6);
    for _ in 0..200 {
        let mid = 0.5 * (lo + hi);
        if load(mid) > LOW_RE_CL_MAX_NACA0009 {
            hi = mid;
        } else {
            lo = mid;
        }
    }
    let th_star = 0.5 * (lo + hi);
    let mut stall = |th0: f64| {
        spec.collective = aeroforge_dynamics::rotor::Param::Value(th0);
        let r = RotorElement::new(&spec, &|_| Ok(0), &Vec3::zeros()).unwrap();
        r.operating_point(rho, om, th0, 0.0, 0.0).stall
    };
    let (below, above) = (stall(th_star * (1.0 - 1e-9)), stall(th_star * (1.0 + 1e-9)));
    println!(
        "L-c: cl_max 0.84: stall boundary θ0* = {th_star:.6} rad ({:.2}°), load(0.25) = {:.4}",
        th_star.to_degrees(),
        load(0.25)
    );
    assert!(!below && above);
}

// ---------------------------------------------------------------------------------------------
// R3-2: PHYSICS_REVISION recorded
// ---------------------------------------------------------------------------------------------

#[test]
fn p_a_physics_revision_recorded() {
    let m = ga();
    let env = std_env();
    let tr = trim(&m, &env, &TrimSpec::straight_level(50.0, 1000.0)).unwrap();
    assert_eq!(tr.physics_revision, PHYSICS_REVISION);
    let s = pulse_sched(&m, tr.control_vector(&m), 0.0);
    let tel = simulate_with(&m, &env, &s, &tr.state, &opts(0.01, 0.1, Integrator::Rk4)).unwrap();
    assert_eq!(tel.physics_revision, PHYSICS_REVISION);
    let mut v = serde_json::to_value(&tr).unwrap();
    assert_eq!(v["physics_revision"], PHYSICS_REVISION);
    v.as_object_mut().unwrap().remove("physics_revision");
    let old: TrimResult = serde_json::from_value(v).unwrap();
    assert_eq!(old.physics_revision, 0);
}
