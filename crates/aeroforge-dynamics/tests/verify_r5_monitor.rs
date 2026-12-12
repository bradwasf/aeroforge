//! Round-5 re-check of the along-trajectory fixed-step stability monitor after the round-4
//! resolution (60a77d0: margin-scaled allowance, immediate re-linearisation, extra trigger
//! inputs). validation/reports/dynamics-verification.md §16.
//!
//! EXPECTATIONS AND TOLERANCES: §16.1 (written and committed before the first run).
//!
//! Oracle: the round-4 per-step growth oracle (§14.1), re-implemented here unchanged. On the
//! crate's own RK4 trajectory (telemetry every step), at every step k: my own central-difference
//! Jacobian of the 13 rigid-body components of the public `AircraftDynamicsModel::rhs`
//! (commands held at `cmd(t_k)`, step 1e-6·max(|x_j|, 1)), eigenvalues by nalgebra's Schur
//! decomposition, `g_k` = max over Re λ < 0 of |R_RK4(dt·λ)| (own polynomial), and
//! `E(k) = Σ_{i≤k} max(0, ln g_i)`.
//! * too late: an accepted run with `E(end) > ln 4`, or a refusal with `E(k_r − 1) > ln 4`;
//! * too early: a refusal with `E(k_r) < ln √2`.
//!
//! Every scenario family asserts 0 too late and 0 too early (§16.1 targets).
mod common;

use aeroforge_core::Vec3;
use aeroforge_dynamics::environment::AtmosphereSample;
use aeroforge_dynamics::model::ElementSpec;
use aeroforge_dynamics::sim::{CommandSource, InputSchedule, SimOptions, simulate_with};
use aeroforge_dynamics::{
    AircraftDynamicsModel, DynamicsError, Environment, Integrator, ModelSpec, Signal,
    StandardEnvironment, Telemetry, TrimSpec, trim,
};
use common::*;
use nalgebra::Complex;
use std::collections::BTreeMap;

const LN4: f64 = 1.386_294_361_119_890_6; // ln 4
const LN_SQRT2: f64 = 0.346_573_590_279_972_6; // ln √2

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

fn sched(m: &AircraftDynamicsModel, base: Vec<f64>, sig: &[(&str, Signal)]) -> InputSchedule {
    let mut map: BTreeMap<String, Vec<Signal>> = BTreeMap::new();
    for (n, s) in sig {
        map.entry(n.to_string()).or_default().push(s.clone());
    }
    InputSchedule::new(m, base, &map).unwrap()
}

fn with_derivs(f: impl Fn(&mut aeroforge_dynamics::aero::DerivativeModel)) -> ModelSpec {
    let mut s = ga_spec();
    for e in &mut s.elements {
        if let ElementSpec::Derivatives { derivatives, .. } = e {
            f(derivatives);
        }
    }
    s
}

fn stiff_roll_ga() -> AircraftDynamicsModel {
    AircraftDynamicsModel::from_spec(with_derivs(|d| d.Cl_p *= 10.0)).unwrap()
}

/// Standard atmosphere and gravity; a headwind `wind(t)` from the north (the trimmed aircraft
/// flies north, so the airspeed rises by `wind(t)`); below `h_switch` the density is multiplied
/// by `rho_factor` and the speed of sound by `a_factor`.
struct Env {
    base: StandardEnvironment,
    wind: Box<dyn Fn(f64) -> f64 + Send + Sync>,
    h_switch: f64,
    rho_factor: f64,
    a_factor: f64,
}

impl Env {
    fn wind(f: impl Fn(f64) -> f64 + Send + Sync + 'static) -> Self {
        Self {
            base: std_env(),
            wind: Box::new(f),
            h_switch: f64::NEG_INFINITY,
            rho_factor: 1.0,
            a_factor: 1.0,
        }
    }
}

impl Environment for Env {
    fn atmosphere(&self, h: f64) -> AtmosphereSample {
        let mut a = self.base.atmosphere(h);
        if h < self.h_switch {
            a.density *= self.rho_factor;
            a.speed_of_sound *= self.a_factor;
        }
        a
    }
    fn gravity_ned(&self, p: &Vec3) -> Vec3 {
        self.base.gravity_ned(p)
    }
    fn wind_ned(&self, t: f64, _p: &Vec3) -> Vec3 {
        Vec3::new(-(self.wind)(t), 0.0, 0.0)
    }
}

// ---------------------------------------------------------------------------------------------
// Own oracle (round-4 oracle, §14.1)
// ---------------------------------------------------------------------------------------------

/// Own RK4 real-axis boundary: `|R(x)| = 1`, x < 0, by bisection on the polynomial.
fn rk4_boundary() -> f64 {
    let (mut lo, mut hi) = (-3.0, -2.0);
    for _ in 0..200 {
        let mid = 0.5 * (lo + hi);
        if r_rk4(Complex::new(mid, 0.0)).norm() > 1.0 {
            lo = mid;
        } else {
            hi = mid;
        }
    }
    hi
}

fn r_rk4(z: Complex<f64>) -> Complex<f64> {
    let one = Complex::new(1.0, 0.0);
    one + z + z * z / 2.0 + z * z * z / 6.0 + z * z * z * z / 24.0
}

fn eigs(
    m: &AircraftDynamicsModel,
    env: &dyn Environment,
    t: f64,
    x: &[f64],
    cmd: &[f64],
) -> Vec<Complex<f64>> {
    let n = m.n_states();
    let mut jac = nalgebra::SMatrix::<f64, 13, 13>::zeros();
    let (mut xp, mut xm) = (x.to_vec(), x.to_vec());
    let (mut fp, mut fm) = (vec![0.0; n], vec![0.0; n]);
    for j in 0..13 {
        let h = 1e-6 * x[j].abs().max(1.0);
        xp[j] = x[j] + h;
        xm[j] = x[j] - h;
        m.rhs(env, t, &xp, cmd, &mut fp);
        m.rhs(env, t, &xm, cmd, &mut fm);
        for i in 0..13 {
            jac[(i, j)] = (fp[i] - fm[i]) / (2.0 * h);
        }
        xp[j] = x[j];
        xm[j] = x[j];
    }
    match nalgebra::linalg::Schur::try_new(jac, f64::EPSILON, 100 * 13) {
        Some(s) => s.complex_eigenvalues().iter().copied().collect(),
        None => panic!("own Schur did not converge at t = {t}"),
    }
}

fn worst(lams: &[Complex<f64>], dt: f64) -> (f64, Complex<f64>) {
    lams.iter()
        .filter(|l| l.re < 0.0)
        .map(|l| (r_rk4(l * dt).norm(), *l))
        .fold(
            (0.0, Complex::new(0.0, 0.0)),
            |a, b| if b.0 > a.0 { b } else { a },
        )
}

fn state_at(m: &AircraftDynamicsModel, tel: &Telemetry, k: usize) -> Vec<f64> {
    m.state_names()
        .iter()
        .map(|n| tel.get(n).unwrap_or_else(|| panic!("channel {n}"))[k])
        .collect()
}

fn exposure(
    m: &AircraftDynamicsModel,
    env: &dyn Environment,
    s: &InputSchedule,
    tel: &Telemetry,
    dt: f64,
) -> Vec<f64> {
    let t = tel.get("t").unwrap();
    let mut cmd = vec![0.0; m.controls().len()];
    let mut e = 0.0;
    let mut out = Vec::with_capacity(t.len());
    for (k, &tk) in t.iter().enumerate() {
        let x = state_at(m, tel, k);
        s.commands(tk, &mut cmd);
        let (g, _) = worst(&eigs(m, env, tk, &x, &cmd), dt);
        if g > 1.0 {
            e += g.ln();
        }
        out.push(e);
    }
    out
}

#[derive(Debug, Clone)]
#[allow(dead_code)] // fields are printed with {:?}
enum Outcome {
    Ok { e_end: f64 },
    Refused { t_r: f64, e_kr: f64, e_prev: f64 },
}

impl Outcome {
    fn too_late(&self) -> bool {
        match self {
            Outcome::Ok { e_end } => *e_end > LN4,
            Outcome::Refused { e_prev, .. } => *e_prev > LN4,
        }
    }
    fn too_early(&self) -> bool {
        matches!(self, Outcome::Refused { e_kr, .. } if *e_kr < LN_SQRT2)
    }
}

fn classify(
    m: &AircraftDynamicsModel,
    env: &dyn Environment,
    s: &InputSchedule,
    x0: &[f64],
    dt: f64,
    t_end: f64,
) -> Outcome {
    match simulate_with(m, env, s, x0, &opts(dt, t_end)) {
        Ok(tel) => Outcome::Ok {
            e_end: *exposure(m, env, s, &tel, dt).last().unwrap(),
        },
        Err(DynamicsError::Simulation { t, .. }) => {
            let k_r = (t / dt).round() as usize;
            let tel = simulate_with(m, env, s, x0, &opts(dt, k_r as f64 * dt))
                .unwrap_or_else(|e| panic!("run to the refusal time {t} refused: {e}"));
            let e = exposure(m, env, s, &tel, dt);
            Outcome::Refused {
                t_r: t,
                e_kr: e[k_r],
                e_prev: if k_r > 0 { e[k_r - 1] } else { 0.0 },
            }
        }
        Err(e) => panic!("unexpected error {e}"),
    }
}

/// Collects outcomes of one scenario family and asserts the §16.1 targets at the end.
#[derive(Default)]
struct Tally {
    n: usize,
    late: Vec<String>,
    early: Vec<String>,
    refusals: usize,
    e_kr: (f64, f64),
    e_ok_max: f64,
}

impl Tally {
    fn new() -> Self {
        Self {
            e_kr: (f64::INFINITY, 0.0),
            ..Default::default()
        }
    }
    fn add(&mut self, tag: &str, o: &Outcome) {
        println!("{tag}: {o:?}");
        self.n += 1;
        match o {
            Outcome::Ok { e_end } => self.e_ok_max = self.e_ok_max.max(*e_end),
            Outcome::Refused { e_kr, e_prev, .. } => {
                self.refusals += 1;
                self.e_kr = (self.e_kr.0.min(*e_kr), self.e_kr.1.max(*e_kr));
                self.e_ok_max = self.e_ok_max.max(*e_prev);
            }
        }
        if o.too_late() {
            self.late.push(format!("{tag}: {o:?}"));
        }
        if o.too_early() {
            self.early.push(format!("{tag}: {o:?}"));
        }
    }
    fn finish(&self, family: &str) {
        println!(
            "{family}: {} runs, {} too late, {} too early; {} refusals with E(k_r) in \
             [{:.3}, {:.3}]; max E of accepted runs (incl. the run ending at k_r − 1) {:.3}",
            self.n,
            self.late.len(),
            self.early.len(),
            self.refusals,
            self.e_kr.0,
            self.e_kr.1,
            self.e_ok_max
        );
        assert!(self.early.is_empty(), "too early: {:#?}", self.early);
        assert!(self.late.is_empty(), "too late: {:#?}", self.late);
    }
}

/// Own implementation of the allowance stated in docs §9 (not the crate's code): a third of
/// the radial distance to |R| = 1 for a stable mode (bisection of |R(s z)| on s ∈ [1, 1.15];
/// none if still stable at 1.15), `ln|R| / (3|S|)` with `S = d ln|R(s z)|/ds` (own central
/// difference) for an amplified mode, at most 5 %.
fn own_allowance(z: Complex<f64>) -> f64 {
    let lnr = |s: f64| r_rk4(z * s).norm().ln();
    let g = lnr(1.0);
    let a = if g > 0.0 {
        let s = (lnr(1.0 + 1e-7) - lnr(1.0 - 1e-7)) / 2e-7;
        g / (3.0 * s.abs())
    } else if lnr(1.15) <= 0.0 {
        0.05
    } else {
        let (mut lo, mut hi) = (1.0, 1.15);
        for _ in 0..60 {
            let mid = 0.5 * (lo + hi);
            if lnr(mid) <= 0.0 {
                lo = mid;
            } else {
                hi = mid;
            }
        }
        (lo - 1.0) / 3.0
    };
    a.min(0.05)
}

/// Trimmed straight and level at 50 m/s, 1000 m; returns the trim state and control vector.
fn trimmed(m: &AircraftDynamicsModel) -> (Vec<f64>, Vec<f64>) {
    let tr = trim(m, &std_env(), &TrimSpec::straight_level(50.0, 1000.0)).unwrap();
    (tr.state.clone(), tr.control_vector(m))
}

/// Decaying modes at the trim state (own oracle).
fn trim_modes(m: &AircraftDynamicsModel, x: &[f64], u: &[f64]) -> Vec<Complex<f64>> {
    eigs(m, &std_env(), 0.0, x, u)
        .into_iter()
        .filter(|l| l.re < 0.0)
        .collect()
}

fn stiffest(lams: &[Complex<f64>]) -> Complex<f64> {
    *lams
        .iter()
        .max_by(|a, b| a.norm().total_cmp(&b.norm()))
        .unwrap()
}

/// dt at which `|R(dt·λ)|` = `g` (bisection; |R| increases along the ray near the boundary).
fn dt_for_gain(lam: Complex<f64>, g: f64) -> f64 {
    let (mut lo, mut hi) = (0.5 / lam.norm(), 3.2 / lam.norm());
    for _ in 0..200 {
        let mid = 0.5 * (lo + hi);
        if r_rk4(lam * mid).norm() < g {
            lo = mid;
        } else {
            hi = mid;
        }
    }
    0.5 * (lo + hi)
}

fn cos_gust(t_on: f64, len: f64, peak: f64) -> impl Fn(f64) -> f64 + Send + Sync + 'static {
    move |t| {
        if t >= t_on && t < t_on + len {
            0.5 * peak * (1.0 - (2.0 * std::f64::consts::PI * (t - t_on) / len).cos())
        } else {
            0.0
        }
    }
}

// ---------------------------------------------------------------------------------------------
// R5-M1: ramps at 0.25 … 16 m/s², and dives at several accelerations
// ---------------------------------------------------------------------------------------------

#[test]
fn r5_m1_ramps_and_dives_through_the_boundary() {
    let m = stiff_roll_ga();
    let (xt, u) = trimmed(&m);
    let s = sched(&m, u.clone(), &[]);
    let lam0 = stiffest(&trim_modes(&m, &xt, &u));
    let dt270 = 2.70 / lam0.norm();
    let mut x0 = xt.clone();
    x0[10] += 0.002;
    let mut tally = Tally::new();
    for dt in [0.025, dt270] {
        for rate in [0.25, 0.5, 1.0, 2.0, 4.0, 8.0, 16.0] {
            let env = Env::wind(move |t| (rate * (t - 0.5).max(0.0)).min(20.0));
            let t_end = ((0.5 + 20.0 / rate + 3.0) / dt).round() * dt;
            let o = classify(&m, &env, &s, &x0, dt, t_end);
            tally.add(
                &format!(
                    "R5-M1 ramp {rate} m/s², dt {dt:.6} (trim z {:.3})",
                    -dt * lam0.norm()
                ),
                &o,
            );
        }
    }
    // accelerating dives (RC-A4 family) at several elevator steps
    for de in [0.02, 0.04, 0.06, 0.10] {
        let sd = sched(
            &m,
            u.clone(),
            &[
                (
                    "elevator",
                    Signal::Step {
                        t0: 0.0,
                        amplitude: de,
                    },
                ),
                (
                    "throttle",
                    Signal::Step {
                        t0: 0.0,
                        amplitude: 0.5,
                    },
                ),
            ],
        );
        let o = classify(&m, &std_env(), &sd, &x0, 0.025, 11.0);
        tally.add(&format!("R5-M1 dive, elevator +{de}, dt 0.025"), &o);
    }
    tally.finish("R5-M1");
}

// ---------------------------------------------------------------------------------------------
// R5-M2: slow sinusoids that move the mode across the boundary and back
// ---------------------------------------------------------------------------------------------

#[test]
fn r5_m2_sinusoids_crossing_and_returning() {
    let m = stiff_roll_ga();
    let (xt, u) = trimmed(&m);
    let s = sched(&m, u.clone(), &[]);
    let lam0 = stiffest(&trim_modes(&m, &xt, &u));
    let mut x0 = xt.clone();
    x0[10] += 0.002;
    let mut tally = Tally::new();
    let dt = 2.70 / lam0.norm();
    for period in [2.0, 5.0, 10.0, 20.0] {
        let env = Env::wind(move |t| {
            3.0 * (2.0 * std::f64::consts::PI * (t - 0.5).max(0.0) / period).sin()
        });
        for frac in [0.25, 0.5, 1.0, 2.0] {
            let t_end = ((0.5 + frac * period) / dt).round() * dt;
            let o = classify(&m, &env, &s, &x0, dt, t_end);
            tally.add(
                &format!("R5-M2 ±3 m/s, T {period} s, end at {frac} T (trim z −2.70)"),
                &o,
            );
        }
    }
    // a slow sinusoid whose excursion stays below the allowance at z = −2.76
    let dt = 2.76 / lam0.norm();
    let a = 0.9 * own_allowance(lam0 * dt) * 50.0 / 2.0;
    let env = Env::wind(move |t| a * (2.0 * std::f64::consts::PI * t / 5.0).sin());
    let o = classify(&m, &env, &s, &x0, dt, (10.0 / dt).round() * dt);
    tally.add(
        &format!("R5-M2 ±{a:.4} m/s (peak-to-peak 0.9 × allowance), T 5 s, trim z −2.76"),
        &o,
    );
    assert!(
        matches!(o, Outcome::Ok { e_end } if e_end == 0.0),
        "sub-allowance sinusoid must stay inside the region"
    );
    tally.finish("R5-M2");
}

// ---------------------------------------------------------------------------------------------
// R5-M3: combined changes, each at 0.9 × its own allowance
// ---------------------------------------------------------------------------------------------

#[test]
fn r5_m3_combined_sub_allowance_changes() {
    let m = stiff_roll_ga();
    let (xt, u) = trimmed(&m);
    let s = sched(&m, u.clone(), &[]);
    let lam0 = stiffest(&trim_modes(&m, &xt, &u));
    let dt = 2.76 / lam0.norm();
    let d = own_allowance(lam0 * dt);
    println!(
        "R5-M3: λ0 = {lam0:.4}, dt {dt:.6}, own allowance at z = −2.76: {d:.5} (§16.1: 0.00305)"
    );
    assert!((d - 0.00305).abs() < 5e-5);
    let f = 0.9 * d;
    let dv = f * 50.0;
    let mut tally = Tally::new();
    // (name, airspeed step, density factor, speed-of-sound factor)
    let cases: [(&str, f64, f64, f64); 6] = [
        ("airspeed alone", dv, 1.0, 1.0),
        ("density alone", 0.0, 1.0 + f, 1.0),
        ("airspeed + density", dv, 1.0 + f, 1.0),
        ("airspeed + density + speed of sound", dv, 1.0 + f, 1.0 + f),
        ("airspeed + density − (λ ∝ ρV unchanged)", dv, 1.0 - f, 1.0),
        ("speed of sound alone", 0.0, 1.0, 1.0 + f),
    ];
    for (name, step, rho_f, a_f) in cases {
        let env = Env {
            h_switch: 999.95,
            rho_factor: rho_f,
            a_factor: a_f,
            ..Env::wind(move |t| if t >= 0.999 * dt { step } else { 0.0 })
        };
        let mut x = xt.clone();
        x[10] += 0.002;
        x[5] += 0.5; // sink through 999.95 m within a few steps
        for k in [16usize, 64] {
            let o = classify(&m, &env, &s, &x, dt, (1 + k) as f64 * dt);
            tally.add(&format!("R5-M3 [{name}] to {k} steps"), &o);
        }
    }
    tally.finish("R5-M3");
}

// ---------------------------------------------------------------------------------------------
// R5-M4 / R5-M5: a complex pair near the boundary, then two modes near it at once
// ---------------------------------------------------------------------------------------------

/// GA with the pitch stiffness ×25, so that the short-period pair is lightly damped and,
/// at a large dt, sits near the RK4 boundary at a near-imaginary angle; `cl_p` scales roll
/// damping.
fn stiff_pitch_ga(cl_p: f64) -> AircraftDynamicsModel {
    // keep the pitching-moment balance at the unmodified GA's trim α (otherwise the elevator
    // saturates): Cm0' = Cm0 − 24·Cm_α·α0
    let (x0, _) = trimmed(&ga());
    let alpha0 = x0[5].atan2(x0[3]);
    AircraftDynamicsModel::from_spec(with_derivs(|d| {
        d.Cm0 -= 24.0 * d.Cm_alpha * alpha0;
        d.Cm_alpha *= 25.0;
        d.Cl_p *= cl_p;
    }))
    .unwrap()
}

fn sp_mode(lams: &[Complex<f64>]) -> Complex<f64> {
    *lams
        .iter()
        .filter(|l| l.im > 0.0)
        .max_by(|a, b| a.im.total_cmp(&b.im))
        .unwrap()
}

fn complex_cases(m: &AircraftDynamicsModel, dt: f64, tag: &str, tally: &mut Tally) {
    let (xt, u) = trimmed(m);
    let s = sched(m, u, &[]);
    let mut x0 = xt.clone();
    x0[11] += 0.002; // pitch excitation
    x0[10] += 0.002;
    let modes = trim_modes(m, &xt, &s_cmd(&s, m));
    let d = modes
        .iter()
        .map(|l| own_allowance(l * dt))
        .fold(f64::INFINITY, f64::min);
    let f = 0.9 * d;
    let n_end = |k: usize| (1 + k) as f64 * dt;
    // density-only step at 0.9 × allowance (non-radial motion of the pair), and ×1.03
    for rho_f in [1.0 + f, 1.03] {
        let env = Env {
            h_switch: 999.95,
            rho_factor: rho_f,
            ..Env::wind(|_| 0.0)
        };
        let mut x = x0.clone();
        x[5] += 0.5;
        for k in [16usize, 64] {
            let o = classify(m, &env, &s, &x, dt, n_end(k));
            tally.add(
                &format!("{tag} density ×{rho_f:.5} to {k} steps (allowance {d:.5})"),
                &o,
            );
        }
    }
    // airspeed ramps and 1 − cos gusts
    for rate in [0.5, 2.0, 8.0] {
        let env = Env::wind(move |t| (rate * t).min(10.0));
        let o = classify(
            m,
            &env,
            &s,
            &x0,
            dt,
            ((10.0 / rate + 3.0) / dt).round() * dt,
        );
        tally.add(&format!("{tag} ramp {rate} m/s²"), &o);
    }
    for (peak, len) in [(4.0, 8.0), (8.0, 8.0), (8.0, 16.0)] {
        let env = Env::wind(cos_gust(10.0 * dt - 1e-9, len * dt, peak));
        let o = classify(m, &env, &s, &x0, dt, (10.0 + len + 40.0) * dt);
        tally.add(
            &format!("{tag} 1 − cos gust {peak} m/s over {len} steps"),
            &o,
        );
    }
}

fn s_cmd(s: &InputSchedule, m: &AircraftDynamicsModel) -> Vec<f64> {
    let mut c = vec![0.0; m.controls().len()];
    s.commands(0.0, &mut c);
    c
}

#[test]
fn r5_m4_complex_pair_near_the_boundary() {
    let m = stiff_pitch_ga(1.0);
    let (xt, u) = trimmed(&m);
    let modes = trim_modes(&m, &xt, &u);
    let sp = sp_mode(&modes);
    let mut tally = Tally::new();
    for g in [0.97, 0.995] {
        let dt = dt_for_gain(sp, g);
        let z = sp * dt;
        let others = modes
            .iter()
            // other modes away from the origin (near-neutral modes have |R| → 1 from below for any
            // dt and are not near the boundary in the sense of the allowance; their own
            // allowance is the 5 % cap)
            .filter(|l| (*l - sp).norm() > 1e-9 && (*l - sp.conj()).norm() > 1e-9)
            .filter(|l| (*l * dt).norm() > 0.5)
            .map(|l| r_rk4(l * dt).norm())
            .fold(0.0, f64::max);
        println!(
            "R5-M4: short period λ = {sp:.4}, dt {dt:.5}, z = {z:.4} (angle {:.1}°), |R| {g}, \
             own allowance {:.5}, largest other |R| {others:.4}",
            z.arg().to_degrees(),
            own_allowance(z)
        );
        assert!(others < g, "the pair must be the critical mode");
        complex_cases(&m, dt, &format!("R5-M4 |R|₀ {g}"), &mut tally);
    }
    tally.finish("R5-M4");
}

#[test]
fn r5_m5_several_modes_near_the_boundary() {
    let base = stiff_pitch_ga(1.0);
    let (xt, u) = trimmed(&base);
    let modes = trim_modes(&base, &xt, &u);
    let sp = sp_mode(&modes);
    let dt = dt_for_gain(sp, 0.97);
    // roll subsidence: the real mode with the largest |λ|; scale Cl_p so that it reaches
    // |R| = 0.97 at the same dt (λ_roll ∝ Cl_p; one fixed-point correction)
    let roll = modes
        .iter()
        .filter(|l| l.im.abs() < 1e-9)
        .max_by(|a, b| a.norm().total_cmp(&b.norm()))
        .copied()
        .unwrap();
    let target = dt_for_gain(roll, 0.97);
    let mut k = target / dt;
    let mut m = stiff_pitch_ga(k);
    for _ in 0..3 {
        let (x, u) = trimmed(&m);
        let r = trim_modes(&m, &x, &u)
            .into_iter()
            .filter(|l| l.im.abs() < 1e-9)
            .max_by(|a, b| a.norm().total_cmp(&b.norm()))
            .unwrap();
        k *= dt_for_gain(r, 0.97) / dt;
        m = stiff_pitch_ga(k);
    }
    let (x, u) = trimmed(&m);
    let ms = trim_modes(&m, &x, &u);
    let mut gains: Vec<(f64, Complex<f64>)> =
        ms.iter().map(|l| (r_rk4(l * dt).norm(), *l)).collect();
    gains.sort_by(|a, b| b.0.total_cmp(&a.0));
    println!("R5-M5: Cl_p ×{k:.4}, dt {dt:.5}; |R| of the decaying modes: {gains:.4?}");
    assert!(gains.iter().filter(|g| g.0 > 0.95).count() >= 3); // the pair and roll
    let mut tally = Tally::new();
    complex_cases(&m, dt, "R5-M5", &mut tally);
    tally.finish("R5-M5");
}

// ---------------------------------------------------------------------------------------------
// R5-M6: a run at the refusal's suggested dt, and at the exact boundary dt
// ---------------------------------------------------------------------------------------------

#[test]
fn r5_m6_run_at_the_suggested_dt() {
    let m = stiff_roll_ga();
    let (xt, u) = trimmed(&m);
    let s = sched(&m, u.clone(), &[]);
    let err =
        simulate_with(&m, &std_env(), &s, &xt, &opts(0.04, 10.0)).expect_err("dt 0.04 is refused");
    let msg = err.to_string();
    let i = msg.find("Use dt ≤ ").unwrap() + "Use dt ≤ ".len();
    let dt_hint: f64 = msg[i..].split_whitespace().next().unwrap().parse().unwrap();
    let lam0 = stiffest(&trim_modes(&m, &xt, &u));
    let dt_exact = rk4_boundary() / -lam0.norm();
    println!(
        "R5-M6: suggested dt {dt_hint:e}, own exact boundary dt {dt_exact:e} (rel {:.2e})",
        dt_hint / dt_exact - 1.0
    );
    let mut x0 = xt.clone();
    x0[10] += 0.002;
    let mut tally = Tally::new();
    for (name, dt) in [("suggested", dt_hint), ("exact boundary", dt_exact)] {
        let o = classify(&m, &std_env(), &s, &x0, dt, (10.0 / dt).round() * dt);
        tally.add(&format!("R5-M6 trimmed, {name} dt {dt:e}, 10 s"), &o);
    }
    tally.finish("R5-M6");
}

// ---------------------------------------------------------------------------------------------
// R5-T1: cost at the boundary dt (thrashing; defect R5-1)
// ---------------------------------------------------------------------------------------------

/// The allowance goes to 0 at |R| = 1 from both sides (§16.1 A), so a steady, trimmed run at
/// the exact boundary dt re-linearises on almost every step (scratch counter: 302 of 347 steps;
/// 0.999 × that dt: 6, the 64-step rule only). Criterion (fixed before running, §16.1 E: one
/// re-linearisation per step expected): the run at the boundary dt may cost at most 3× the
/// identical run at 0.999 × that dt (same number of steps). Measured by the minimum of 9 runs
/// each, interleaved; the scratch A/B timing found ×8.2–9.0 (new/new, §16.5). Defect R5-1 is
/// fixed (issue #40: absolute floor of the allowance, `sim.rs` `MONITOR_ABS_GROWTH`); the
/// deterministic counterpart is `sim::monitor_tests::r5_1_no_thrashing_at_the_boundary_dt`.
#[test]
fn r5_t1_no_thrashing_at_the_boundary_dt() {
    let m = stiff_roll_ga();
    let (xt, u) = trimmed(&m);
    let s = sched(&m, u.clone(), &[]);
    let lam0 = stiffest(&trim_modes(&m, &xt, &u));
    let dt_b = rk4_boundary() / -lam0.norm();
    let mut x0 = xt.clone();
    x0[10] += 0.002;
    let env = std_env();
    let time = |dt: f64| {
        let t0 = std::time::Instant::now();
        simulate_with(&m, &env, &s, &x0, &opts(dt, 347.0 * dt)).unwrap();
        t0.elapsed().as_secs_f64()
    };
    let (mut tb, mut ti) = (f64::INFINITY, f64::INFINITY);
    for _ in 0..9 {
        tb = tb.min(time(dt_b));
        ti = ti.min(time(0.999 * dt_b));
    }
    println!(
        "R5-T1: 347 steps at the boundary dt {dt_b:e}: {:.3} ms; at 0.999 × dt: {:.3} ms; ratio {:.2}",
        tb * 1e3,
        ti * 1e3,
        tb / ti
    );
    assert!(tb / ti <= 3.0, "ratio {}", tb / ti);
}
