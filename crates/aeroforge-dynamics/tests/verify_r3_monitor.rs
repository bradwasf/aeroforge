//! Round-3 re-check of the along-trajectory fixed-step stability monitor (finding R4, fix
//! 129986c). validation/reports/dynamics-verification.md §12.
//!
//! EXPECTATIONS AND TOLERANCES: copied from §12.1 (written before the first run).
//! * R3-M1 no false positives in normal flight: GA 600 s doublet + 3-2-1-1 (RK4, dt 0.01); GA
//!   30° bank turn 120 s; GA in a 15 m/s constant wind; quad hover with rotor-speed doublets
//!   (RK4, dt 0.005 and 0.01); Euler and Heun at dt 0.002 on GA (60 s): all Ok.
//! * R3-M2 late, slow instability (RC-A4 dive): the last accepted run (ending at the refusal
//!   time), with an aileron pulse placed just before the refusal, must agree with Dopri5 to
//!   |Δp| ≤ 1e-2 rad/s (RC-A4's "silently wrong" threshold).
//! * R3-M3 an airspeed change without an inertial-speed change (headwind gust step via a custom
//!   `Environment`) near the end of a run: refused, or |Δp| ≤ 1e-2 rad/s vs Dopri5. Expected to
//!   fail (the re-linearisation trigger uses inertial speed).
//! * R3-M4 reported dt bound: |R(dt_b·λ)| ≤ 1 < |R(1.001·dt_b·λ)| for the reported λ; a re-run
//!   at 0.999·dt_b is expected to be refused again later in the dive (local bound).
#![recursion_limit = "512"]
mod common;

use aeroforge_core::Vec3;
use aeroforge_core::integrate::FixedMethod;
use aeroforge_dynamics::environment::AtmosphereSample;
use aeroforge_dynamics::sim::{InputSchedule, SimOptions, simulate_with, stability_function};
use aeroforge_dynamics::{
    AircraftDynamicsModel, DynamicsError, Environment, Integrator, Signal, StandardEnvironment,
    Telemetry, TrimSpec, trim,
};
use common::*;
use std::collections::BTreeMap;

fn opts(dt: f64, dur: f64, integ: Integrator, every: usize) -> SimOptions {
    SimOptions {
        dt,
        duration: dur,
        integrator: integ,
        output_every: every,
        renormalize_quaternion: true,
        stop_below_altitude: None,
        error_estimate: false,
    }
}

fn sched(m: &AircraftDynamicsModel, base: Vec<f64>, sig: &[(&str, Signal)]) -> InputSchedule {
    let mut map: BTreeMap<String, Vec<Signal>> = BTreeMap::new();
    for (n, s) in sig {
        map.entry(n.to_string()).or_default().push(s.clone());
    }
    InputSchedule::new(m, base, &map).unwrap()
}

const DP: Integrator = Integrator::Dopri5 {
    rtol: 1e-9,
    atol: 1e-11,
};

// ---------------------------------------------------------------------------------------------
// R3-M1 false positives
// ---------------------------------------------------------------------------------------------

#[test]
fn r3_m1_no_false_positives_in_normal_flight() {
    let m = ga();
    let env = std_env();
    let tr = trim(&m, &env, &TrimSpec::straight_level(50.0, 1000.0)).unwrap();
    let s = sched(
        &m,
        tr.control_vector(&m),
        &[
            (
                "elevator",
                Signal::Doublet {
                    t0: 1.0,
                    width: 0.5,
                    amplitude: 0.02,
                },
            ),
            (
                "aileron",
                Signal::Multistep3211 {
                    t0: 5.0,
                    dt: 0.5,
                    amplitude: 0.02,
                },
            ),
        ],
    );
    let r = simulate_with(
        &m,
        &env,
        &s,
        &tr.state,
        &opts(0.01, 600.0, Integrator::Rk4, 100),
    );
    println!("R3-M1 GA 600 s RK4 dt 0.01: {}", ok_or(&r));
    assert!(r.is_ok());
    for (integ, name) in [(Integrator::Euler, "Euler"), (Integrator::Heun, "Heun")] {
        let r = simulate_with(&m, &env, &s, &tr.state, &opts(0.002, 60.0, integ, 500));
        println!("R3-M1 GA 60 s {name} dt 0.002: {}", ok_or(&r));
        assert!(r.is_ok());
    }
    // steady 30° bank turn
    let tt = trim(
        &m,
        &env,
        &TrimSpec::turn_bank(50.0, 1000.0, 30f64.to_radians()),
    )
    .unwrap();
    let s2 = sched(&m, tt.control_vector(&m), &[]);
    let r = simulate_with(
        &m,
        &env,
        &s2,
        &tt.state,
        &opts(0.01, 120.0, Integrator::Rk4, 100),
    );
    println!("R3-M1 GA 30° bank turn 120 s: {}", ok_or(&r));
    assert!(r.is_ok());
    // constant 15 m/s wind from the north-east
    let windy = StandardEnvironment {
        wind: Some(aeroforge_dynamics::environment::WindModel::Constant {
            wind_ned: [-10.6, -10.6, 0.0],
        }),
        ..std_env()
    };
    let tw = trim(&m, &windy, &TrimSpec::straight_level(50.0, 1000.0)).unwrap();
    let s3 = sched(
        &m,
        tw.control_vector(&m),
        &[(
            "elevator",
            Signal::Doublet {
                t0: 1.0,
                width: 0.5,
                amplitude: 0.02,
            },
        )],
    );
    let r = simulate_with(
        &m,
        &windy,
        &s3,
        &tw.state,
        &opts(0.01, 60.0, Integrator::Rk4, 100),
    );
    println!("R3-M1 GA 15 m/s wind 60 s: {}", ok_or(&r));
    assert!(r.is_ok());
    // quad hover with rotor-speed doublets
    let q = quad();
    let th = trim(&q, &env, &TrimSpec::hover(100.0)).unwrap();
    let sq = sched(
        &q,
        th.control_vector(&q),
        &[
            (
                "omega_1",
                Signal::Doublet {
                    t0: 1.0,
                    width: 0.2,
                    amplitude: 20.0,
                },
            ),
            (
                "omega_3",
                Signal::Doublet {
                    t0: 1.0,
                    width: 0.2,
                    amplitude: -20.0,
                },
            ),
            (
                "omega_2",
                Signal::Pulse {
                    t0: 3.0,
                    width: 0.3,
                    amplitude: 30.0,
                },
            ),
        ],
    );
    for dt in [0.005, 0.01] {
        let r = simulate_with(
            &q,
            &env,
            &sq,
            &th.state,
            &opts(dt, 20.0, Integrator::Rk4, 20),
        );
        println!(
            "R3-M1 quad hover rotor-speed doublets dt {dt}: {}",
            ok_or(&r)
        );
        assert!(r.is_ok());
        // informative: which samples carry ROTOR_VALIDITY, and how fast the quad descends there
        let tel = r.unwrap();
        let h = tel.get("altitude").unwrap();
        let t = tel.get("t").unwrap();
        let mut first = None;
        let mut fastest_flagged_descent = 0.0f64;
        let mut n_flag = 0;
        for i in 1..h.len() {
            if tel.flags[i] & aeroforge_dynamics::flags::ROTOR_VALIDITY != 0 {
                n_flag += 1;
                let sink = -(h[i] - h[i - 1]) / (t[i] - t[i - 1]);
                first.get_or_insert((t[i], sink));
                fastest_flagged_descent = fastest_flagged_descent.max(sink);
            }
        }
        println!(
            "  ROTOR_VALIDITY on {n_flag}/{} samples; first at (t, sink rate m/s) {first:?}; \
             max sink rate on flagged samples {fastest_flagged_descent:.4} m/s",
            h.len()
        );
    }
}

fn ok_or(r: &Result<Telemetry, DynamicsError>) -> String {
    match r {
        Ok(t) => format!("Ok ({} steps, flags {:#x})", t.steps, t.any_flags),
        Err(e) => format!("Err: {e}"),
    }
}

// ---------------------------------------------------------------------------------------------
// Stiff-roll GA (Cl_p × 10, the RC-A4 model) and the dive
// ---------------------------------------------------------------------------------------------

fn stiff_roll_ga() -> AircraftDynamicsModel {
    let mut s = ga_spec();
    for e in &mut s.elements {
        if let aeroforge_dynamics::model::ElementSpec::Derivatives { derivatives, .. } = e {
            derivatives.Cl_p *= 10.0;
        }
    }
    AircraftDynamicsModel::from_spec(s).unwrap()
}

fn dive_sched(m: &AircraftDynamicsModel, base: Vec<f64>, pulse_t0: f64) -> InputSchedule {
    sched(
        m,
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
                    t0: pulse_t0,
                    width: 0.1,
                    amplitude: 0.01,
                },
            ),
        ],
    )
}

fn max_dp(a: &Telemetry, b: &Telemetry, stride: usize) -> f64 {
    a.get("p")
        .unwrap()
        .iter()
        .zip(b.get("p").unwrap().iter().step_by(stride))
        .map(|(x, y)| (x - y).abs())
        .fold(0.0, f64::max)
}

fn refusal(
    m: &AircraftDynamicsModel,
    env: &dyn Environment,
    s: &InputSchedule,
    x0: &[f64],
    dt: f64,
    dur: f64,
) -> Option<(f64, String)> {
    match simulate_with(m, env, s, x0, &opts(dt, dur, Integrator::Rk4, 1)) {
        Err(DynamicsError::Simulation { t, reason }) => Some((t, reason)),
        Err(e) => panic!("unexpected error {e}"),
        Ok(_) => None,
    }
}

#[test]
fn r3_m2_last_accepted_run_before_a_late_slow_instability() {
    let m = stiff_roll_ga();
    let env = std_env();
    let tr = trim(&m, &env, &TrimSpec::straight_level(50.0, 1000.0)).unwrap();
    let dt = 0.025;
    // refusal time with the RC-A4 pulse at 1 s
    let (t_r0, _) = refusal(
        &m,
        &env,
        &dive_sched(&m, tr.control_vector(&m), 1.0),
        &tr.state,
        dt,
        11.0,
    )
    .expect("RC-A4 dive must be refused");
    let mut worst: Vec<(f64, f64, f64)> = Vec::new();
    for back in [0.2, 0.4, 0.6, 1.0] {
        let pulse = ((t_r0 - back) / dt).round() * dt;
        let s = dive_sched(&m, tr.control_vector(&m), pulse);
        let Some((t_r, _)) = refusal(&m, &env, &s, &tr.state, dt, 11.0) else {
            panic!("pulse {pulse}: not refused");
        };
        let t_end = (t_r / dt).round() * dt; // checks happen before each step: last Ok run
        let ok = simulate_with(
            &m,
            &env,
            &s,
            &tr.state,
            &opts(dt, t_end, Integrator::Rk4, 1),
        )
        .unwrap_or_else(|e| panic!("run to the refusal time must be Ok: {e}"));
        let reference = simulate_with(&m, &env, &s, &tr.state, &opts(dt, t_end, DP, 1)).unwrap();
        let d = max_dp(&ok, &reference, 1);
        println!(
            "R3-M2: pulse at {pulse:.3} s, refused at {t_r:.3} s; run to {t_end:.3} s Ok with max \
             |Δp| vs Dopri5 = {d:.3e} rad/s (tol 1e-2)"
        );
        worst.push((pulse, t_end, d));
    }
    let bad: Vec<_> = worst.iter().filter(|w| w.2 > 1e-2).collect();
    assert!(
        bad.is_empty(),
        "accepted but wrong (pulse, t_end, |Δp|): {bad:?}"
    );
}

// ---------------------------------------------------------------------------------------------
// R3-M3 airspeed change without inertial-speed change
// ---------------------------------------------------------------------------------------------

/// Standard atmosphere and gravity, plus a headwind step of `w` m/s from the north at `t_g`
/// (air moving south; the aircraft flies north): airspeed rises by `w`, inertial speed does not.
struct Gust {
    base: StandardEnvironment,
    t_g: f64,
    w: f64,
}

impl Environment for Gust {
    fn atmosphere(&self, h: f64) -> AtmosphereSample {
        self.base.atmosphere(h)
    }
    fn gravity_ned(&self, p: &Vec3) -> Vec3 {
        self.base.gravity_ned(p)
    }
    fn wind_ned(&self, t: f64, _p: &Vec3) -> Vec3 {
        if t >= self.t_g {
            Vec3::new(-self.w, 0.0, 0.0)
        } else {
            Vec3::zeros()
        }
    }
}

#[test]
#[ignore = "defect R3-1 (medium): the stability monitor re-linearises on inertial-speed/altitude changes only; an airspeed change from wind (gust) near the end of a run is not re-checked for up to 64 steps and an unstable step returns Ok with wrong results (validation/reports/dynamics-verification.md §12)"]
fn r3_m3_gust_near_end_of_run_is_refused_or_accurate() {
    let m = stiff_roll_ga();
    let env = Gust {
        base: std_env(),
        t_g: 5.0,
        w: 12.0,
    };
    let still = std_env();
    let tr = trim(&m, &still, &TrimSpec::straight_level(50.0, 1000.0)).unwrap();
    let dt = 0.025;
    let s = sched(
        &m,
        tr.control_vector(&m),
        &[(
            "aileron",
            Signal::Pulse {
                t0: 5.0,
                width: 0.1,
                amplitude: 0.01,
            },
        )],
    );
    let mut bad = Vec::new();
    for k in [8usize, 16, 24, 32, 40, 48] {
        let t_end = 5.0 + k as f64 * dt;
        let run = simulate_with(
            &m,
            &env,
            &s,
            &tr.state,
            &opts(dt, t_end, Integrator::Rk4, 1),
        );
        match run {
            Err(e) => println!("R3-M3: gust at 5 s, t_end {t_end:.3}: refused: {e}"),
            Ok(tel) => {
                let reference =
                    simulate_with(&m, &env, &s, &tr.state, &opts(dt, t_end, DP, 1)).unwrap();
                let d = max_dp(&tel, &reference, 1);
                let v = tel.get("airspeed").unwrap();
                let n = v.len() - 1;
                println!(
                    "R3-M3: gust at 5 s, t_end {t_end:.3} ({k} steps after): Ok; airspeed {:.1} → \
                     {:.1} m/s; max |Δp| vs Dopri5 = {d:.3e} rad/s; flags {:#x}",
                    v[0], v[n], tel.any_flags
                );
                if d > 1e-2 {
                    bad.push((t_end, d));
                }
            }
        }
    }
    // the same gust far enough before the end is caught at the next re-linearisation
    let long = simulate_with(&m, &env, &s, &tr.state, &opts(dt, 9.0, Integrator::Rk4, 1));
    println!("R3-M3: same gust, t_end 9 s: {}", ok_or(&long));
    assert!(
        bad.is_empty(),
        "accepted but wrong (t_end, max |Δp|): {bad:?}"
    );
}

// ---------------------------------------------------------------------------------------------
// R3-M4 reported dt bound
// ---------------------------------------------------------------------------------------------

fn parse_after<'a>(s: &'a str, key: &str) -> &'a str {
    &s[s.find(key).unwrap_or_else(|| panic!("{key} not in {s}")) + key.len()..]
}

#[test]
fn r3_m4_reported_dt_bound() {
    let m = stiff_roll_ga();
    let env = std_env();
    let tr = trim(&m, &env, &TrimSpec::straight_level(50.0, 1000.0)).unwrap();
    let s = dive_sched(&m, tr.control_vector(&m), 1.0);
    let (t_r, reason) = refusal(&m, &env, &s, &tr.state, 0.025, 11.0).unwrap();
    // "λ = -1.1210e2 +0.0000e0i" and "Use dt ≤ 2.4846e-2 s"
    let lam_s = parse_after(&reason, "λ = ");
    let mut it = lam_s.split_whitespace();
    let re: f64 = it.next().unwrap().parse().unwrap();
    let im: f64 = it.next().unwrap().trim_end_matches('i').parse().unwrap();
    let dtb: f64 = parse_after(&reason, "Use dt ≤ ")
        .split_whitespace()
        .next()
        .unwrap()
        .parse()
        .unwrap();
    let lam = nalgebra::Complex::new(re, im);
    let g_at = stability_function(FixedMethod::Rk4, lam * dtb).norm();
    let g_above = stability_function(FixedMethod::Rk4, lam * (1.001 * dtb)).norm();
    println!(
        "R3-M4: refused at {t_r:.3} s, λ = {re:.4e}{im:+.4e}i, hint dt ≤ {dtb:.4e}: |R(dt_b λ)| = \
         {g_at:.6}, |R(1.001 dt_b λ)| = {g_above:.6}"
    );
    // printed with 5 significant digits: the bound holds to that precision
    assert!(g_at <= 1.0 + 1e-3 && g_above > 1.0);
    // re-run with the suggested step (duration a multiple of it)
    let dt2 = 0.999 * dtb;
    let n = (11.0 / dt2).floor();
    let r2 = refusal(&m, &env, &s, &tr.state, dt2, n * dt2);
    match &r2 {
        Some((t2, why)) => {
            println!("R3-M4: re-run at dt = {dt2:.5e}: refused again at {t2:.3} s: {why}")
        }
        None => println!("R3-M4: re-run at dt = {dt2:.5e}: accepted"),
    }
    // informative: the bound is local to the linearisation at the refusal point
    assert!(
        r2.is_some(),
        "expected the re-run to be refused later in the dive"
    );
}
