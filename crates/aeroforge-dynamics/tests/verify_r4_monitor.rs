//! Round-4 re-check of the along-trajectory fixed-step stability monitor after the R3-1
//! redesign (fix e9faad9 / fc99253). validation/reports/dynamics-verification.md §14.
//!
//! EXPECTATIONS AND TOLERANCES: copied from §14.1 (written and committed before the first run).
//!
//! Oracle (own): on the crate's own RK4 trajectory (telemetry every step, full state rebuilt
//! from the channels), at every step k my own central-difference Jacobian of the 13 rigid-body
//! components of the public `AircraftDynamicsModel::rhs` (actuators at x_k, command held at
//! `cmd(t_k)`, step 1e-6·max(|x_j|, 1)); eigenvalues by nalgebra's Schur decomposition; `g_k`
//! = max over Re λ < 0 of |R_RK4(dt·λ)| (own polynomial); `E(k) = Σ_{i≤k} max(0, ln g_i)`.
//! This is the monitor's contract evaluated at every step instead of at held linearisations.
//! * false negative (too late): an accepted run with `E(end) > ln 4` (twice the contract's 2);
//! * false positive (too early): a refusal at step k_r with `E(k_r) < ln √2`.
//! * R4-M0 oracle self-check: initial-check λ (dt 0.04) to 1e-3 relative; RC-A4 dive refusal
//!   with `ln √2 ≤ E(k_r) ≤ ln 4`.
//! * R4-M1 speed of sound (Mach-axis damping table) not watched: expected FAIL.
//! * R4-M2 sub-threshold (4.5 %) airspeed step right after a linearisation, roll mode at
//!   dt·λ ≈ −2.76: expected FAIL; control without the step: E = 0, Ok.
//! * R4-M3 slow ramps 0.5 … 4 m/s²: reported per ramp; criterion as above.
//! * R4-M4 gusts at every phase of the 8-step deferral window: expected FAIL when the gust
//!   starts and ends inside the window; no false positive anywhere.
//!
//! Corrections after the first run (§14.7): R4-M2 chose dt from the worst-|R| mode at dt 0.01
//! (a near-neutral mode) instead of the stiffest decaying mode (test bug, fixed); R4-M0 was split
//! into the eigenvalue check (a) and the RC-A4 refusal check (b, criterion unchanged, failed).
#![recursion_limit = "512"]
mod common;

use aeroforge_core::Vec3;
use aeroforge_dynamics::aero::{
    AeroTable, BaseAxes, BaseBlock, ControlAxes, ControlBlock, DampingAxes, DampingBlock,
    ReferenceGeometry, Validity,
};
use aeroforge_dynamics::environment::AtmosphereSample;
use aeroforge_dynamics::model::ElementSpec;
use aeroforge_dynamics::sim::{CommandSource, InputSchedule, SimOptions, simulate_with};
use aeroforge_dynamics::{
    AircraftDynamicsModel, DynamicsError, Environment, Integrator, ModelSpec, Signal,
    StandardEnvironment, Telemetry, TrimSpec, trim,
};
use common::*;
use std::collections::BTreeMap;

const LN4: f64 = 1.386_294_361_119_890_6; // ln 4
const LN_SQRT2: f64 = 0.346_573_590_279_972_6; // ln √2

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

const DP: Integrator = Integrator::Dopri5 {
    rtol: 1e-9,
    atol: 1e-11,
};

fn sched(m: &AircraftDynamicsModel, base: Vec<f64>, sig: &[(&str, Signal)]) -> InputSchedule {
    let mut map: BTreeMap<String, Vec<Signal>> = BTreeMap::new();
    for (n, s) in sig {
        map.entry(n.to_string()).or_default().push(s.clone());
    }
    InputSchedule::new(m, base, &map).unwrap()
}

fn stiff_roll_spec() -> ModelSpec {
    let mut s = ga_spec();
    for e in &mut s.elements {
        if let ElementSpec::Derivatives { derivatives, .. } = e {
            derivatives.Cl_p *= 10.0;
        }
    }
    s
}

fn stiff_roll_ga() -> AircraftDynamicsModel {
    AircraftDynamicsModel::from_spec(stiff_roll_spec()).unwrap()
}

/// Standard atmosphere and gravity; a headwind `wind(t)` from the north (air moving south, the
/// trimmed aircraft flies north, so airspeed rises by `wind(t)` and inertial speed does not);
/// below `h_switch` the density is multiplied by `rho_factor` and the speed of sound by
/// `a_factor` (`Environment::atmosphere` has no time argument, so these steps are in altitude).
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
// Own oracle
// ---------------------------------------------------------------------------------------------

/// Own RK4 stability polynomial.
fn r_rk4(z: nalgebra::Complex<f64>) -> nalgebra::Complex<f64> {
    let one = nalgebra::Complex::new(1.0, 0.0);
    one + z + z * z / 2.0 + z * z * z / 6.0 + z * z * z * z / 24.0
}

/// Own rigid-body Jacobian eigenvalues at full state `x` with commands `cmd` held.
fn eigs(
    m: &AircraftDynamicsModel,
    env: &dyn Environment,
    t: f64,
    x: &[f64],
    cmd: &[f64],
) -> Vec<nalgebra::Complex<f64>> {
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

/// (g, λ) of the worst decaying mode at step size `dt`.
fn worst(lams: &[nalgebra::Complex<f64>], dt: f64) -> (f64, nalgebra::Complex<f64>) {
    lams.iter()
        .filter(|l| l.re < 0.0)
        .map(|l| (r_rk4(l * dt).norm(), *l))
        .fold((0.0, nalgebra::Complex::new(0.0, 0.0)), |a, b| {
            if b.0 > a.0 { b } else { a }
        })
}

/// Full state at telemetry sample `k` (telemetry recorded every step).
fn state_at(m: &AircraftDynamicsModel, tel: &Telemetry, k: usize) -> Vec<f64> {
    m.state_names()
        .iter()
        .map(|n| tel.get(n).unwrap_or_else(|| panic!("channel {n}"))[k])
        .collect()
}

/// Cumulative own exposure E(k) over the samples 0..=k_last of `tel` (sample k is the state at
/// the start of step k).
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
    /// Accepted run; own exposure at its last sample.
    Ok { e_end: f64, dp: Option<f64> },
    /// Refused at step `k_r`; own exposure at k_r and at k_r − 1 (end of the last Ok run).
    Refused { t_r: f64, e_kr: f64, e_prev: f64 },
}

impl Outcome {
    fn false_negative(&self) -> bool {
        match self {
            Outcome::Ok { e_end, .. } => *e_end > LN4,
            Outcome::Refused { e_prev, .. } => *e_prev > LN4,
        }
    }
    fn false_positive(&self) -> bool {
        matches!(self, Outcome::Refused { e_kr, .. } if *e_kr < LN_SQRT2)
    }
}

/// Run with RK4 to `t_end`; classify with the own oracle (when refused, re-run to the refusal
/// time, which is accepted because the checks precede each step). With `dp`, also report max
/// |Δp| vs Dopri5 of the accepted run (informative).
fn classify(
    m: &AircraftDynamicsModel,
    env: &dyn Environment,
    s: &InputSchedule,
    x0: &[f64],
    dt: f64,
    t_end: f64,
    dp: bool,
) -> Outcome {
    match simulate_with(m, env, s, x0, &opts(dt, t_end, Integrator::Rk4)) {
        Ok(tel) => {
            let e = exposure(m, env, s, &tel, dt);
            let dp = dp.then(|| {
                let r = simulate_with(m, env, s, x0, &opts(dt, t_end, DP)).unwrap();
                tel.get("p")
                    .unwrap()
                    .iter()
                    .zip(r.get("p").unwrap())
                    .map(|(a, b)| (a - b).abs())
                    .fold(0.0, f64::max)
            });
            Outcome::Ok {
                e_end: *e.last().unwrap(),
                dp,
            }
        }
        Err(DynamicsError::Simulation { t, .. }) => {
            let k_r = (t / dt).round() as usize;
            let tel = simulate_with(m, env, s, x0, &opts(dt, k_r as f64 * dt, Integrator::Rk4))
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

fn parse_after<'a>(s: &'a str, key: &str) -> &'a str {
    &s[s.find(key).unwrap_or_else(|| panic!("{key} not in {s}")) + key.len()..]
}

fn dive_sched(m: &AircraftDynamicsModel, base: Vec<f64>) -> InputSchedule {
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
                    t0: 1.0,
                    width: 0.1,
                    amplitude: 0.01,
                },
            ),
        ],
    )
}

// ---------------------------------------------------------------------------------------------
// R4-M0 oracle self-check
// ---------------------------------------------------------------------------------------------

#[test]
fn r4_m0_oracle_self_check() {
    let m = stiff_roll_ga();
    let env = std_env();
    let tr = trim(&m, &env, &TrimSpec::straight_level(50.0, 1000.0)).unwrap();
    let s = dive_sched(&m, tr.control_vector(&m));
    // (a) initial-check eigenvalue at dt 0.04 (refused at t = 0)
    let err = simulate_with(&m, &env, &s, &tr.state, &opts(0.04, 4.0, Integrator::Rk4))
        .expect_err("dt 0.04 must be refused by the initial check");
    let msg = err.to_string();
    let lam_s = parse_after(&msg, "λ = ");
    let mut it = lam_s.split_whitespace();
    let re: f64 = it.next().unwrap().parse().unwrap();
    let im: f64 = it.next().unwrap().trim_end_matches('i').parse().unwrap();
    let mut cmd = vec![0.0; m.controls().len()];
    s.commands(0.0, &mut cmd);
    let (g, lam) = worst(&eigs(&m, &env, 0.0, &tr.state, &cmd), 0.04);
    let rel = ((lam.re - re).powi(2) + (lam.im - im).powi(2)).sqrt() / lam.norm();
    println!(
        "R4-M0 (a): crate λ = {re:.4e}{im:+.4e}i, own λ = {:.6e}{:+.6e}i (|R| {g:.4}), rel {rel:.2e}",
        lam.re, lam.im
    );
    assert!(rel <= 1e-3);
}

/// R4-M0 (b), split from the self-check after the first run (§14.7): the criterion is the one
/// fixed in §14.1 (`ln √2 ≤ E(k_r) ≤ ln 4`) and is unchanged. It failed (E(k_r) = 1.64), the
/// same held-linearisation lag as R4-M2.
#[test]
#[ignore = "defect R4-1 (medium): the monitor's 5 % re-linearisation thresholds are not tied to the stability margin; a sub-threshold change near the boundary, or a trend between triggers, leaves growth uncounted until the next trigger, the 64-step check or the rate backstop, so accepted runs exceed the factor-2 contract (own growth up to e^4.75) (validation/reports/dynamics-verification.md §14)"]
fn r4_m0b_rc_a4_dive_refusal_vs_per_step_contract() {
    let m = stiff_roll_ga();
    let env = std_env();
    let tr = trim(&m, &env, &TrimSpec::straight_level(50.0, 1000.0)).unwrap();
    let s = dive_sched(&m, tr.control_vector(&m));
    let o = classify(&m, &env, &s, &tr.state, 0.025, 11.0, false);
    println!("R4-M0 (b): RC-A4 dive dt 0.025: {o:?}");
    // informative: the crate's printed λ is that of its last linearisation; find the step at
    // which the own worst λ matches it
    if let Err(DynamicsError::Simulation { reason, .. }) =
        simulate_with(&m, &env, &s, &tr.state, &opts(0.025, 11.0, Integrator::Rk4))
    {
        let re: f64 = parse_after(&reason, "λ = ")
            .split_whitespace()
            .next()
            .unwrap()
            .parse()
            .unwrap();
        let g: f64 = parse_after(&reason, "|R(dt·λ)| = ")
            .split_whitespace()
            .next()
            .unwrap()
            .parse()
            .unwrap();
        let v: f64 = parse_after(&reason, "(airspeed ")
            .split_whitespace()
            .next()
            .unwrap()
            .parse()
            .unwrap();
        println!("R4-M0 (b): crate message λ = {re:.4e}, |R| = {g}, airspeed {v} m/s");
    }
    match o {
        Outcome::Refused { e_kr, .. } => assert!((LN_SQRT2..=LN4).contains(&e_kr), "{e_kr}"),
        Outcome::Ok { .. } => panic!("RC-A4 dive must be refused"),
    }
}

// ---------------------------------------------------------------------------------------------
// R4-M1 speed of sound (Mach) is a Jacobian input that the trigger does not watch
// ---------------------------------------------------------------------------------------------

fn linspace(a: f64, b: f64, n: usize) -> Vec<f64> {
    (0..n)
        .map(|i| a + (b - a) * i as f64 / (n - 1) as f64)
        .collect()
}

/// The bench's table (benches/sim_throughput.rs, copied) with roll damping ×10 (as the
/// stiff-roll GA) and a Mach-dependent `Cl_p`: −4.7 at M ≤ 0.2, −7.0 at M = 0.4.
fn mach_damping_table() -> AeroTable {
    let (alpha, beta, mach) = (
        linspace(-0.2, 0.35, 30),
        linspace(-0.4, 0.4, 11),
        vec![0.0, 0.2, 0.4],
    );
    let mut b = BaseBlock {
        axes: BaseAxes {
            alpha: alpha.clone(),
            beta: beta.clone(),
            mach: mach.clone(),
        },
        CL: vec![],
        CD: vec![],
        CY: vec![],
        Cl: vec![],
        Cm: vec![],
        Cn: vec![],
    };
    for &a in &alpha {
        for &bb in &beta {
            for _ in &mach {
                let cl = 0.25 + 4.6 * a;
                b.CL.push(cl);
                b.CD.push(0.03 + 0.055 * cl * cl);
                b.CY.push(-0.31 * bb);
                b.Cl.push(-0.09 * bb);
                b.Cm.push(0.04 - 0.9 * a);
                b.Cn.push(0.065 * bb);
            }
        }
    }
    let delta = linspace(-0.5, 0.5, 11);
    let mut controls = BTreeMap::new();
    for (name, d) in [
        ("elevator", [0.43, 0.0, 0.0, 0.0, -1.28, 0.0]),
        ("aileron", [0.0, 0.0, 0.0, -0.18, 0.0, 0.005]),
        ("rudder", [0.0, 0.0, 0.19, 0.015, 0.0, -0.066]),
    ] {
        let mut c = ControlBlock {
            axes: ControlAxes {
                alpha: alpha.clone(),
                mach: mach.clone(),
                delta: delta.clone(),
            },
            dCL: vec![],
            dCD: vec![],
            dCY: vec![],
            dCl: vec![],
            dCm: vec![],
            dCn: vec![],
        };
        for _ in &alpha {
            for _ in &mach {
                for &x in &delta {
                    c.dCL.push(d[0] * x);
                    c.dCD.push(d[1] * x);
                    c.dCY.push(d[2] * x);
                    c.dCl.push(d[3] * x);
                    c.dCm.push(d[4] * x);
                    c.dCn.push(d[5] * x);
                }
            }
        }
        controls.insert(name.to_string(), c);
    }
    let nd = alpha.len() * mach.len();
    let k = |v: f64| Some(vec![v; nd]);
    let mut clp = Vec::with_capacity(nd);
    for _ in &alpha {
        clp.extend([-4.7, -4.7, -7.0]);
    }
    AeroTable {
        schema: "aeroforge.aero_table/1".into(),
        reference: ReferenceGeometry {
            s: 16.2,
            b: 10.9,
            cbar: 1.5,
            moment_ref_struct: [2.4, 0.0, 0.0],
        },
        base: b,
        controls,
        damping: Some(DampingBlock {
            axes: DampingAxes { alpha, mach },
            CL_q: k(3.9),
            Cm_q: k(-12.4),
            CY_p: k(-0.04),
            Cl_p: Some(clp),
            Cn_p: k(-0.03),
            CY_r: k(0.21),
            Cl_r: k(0.10),
            Cn_r: k(-0.099),
            CL_alphadot: k(1.7),
            Cm_alphadot: k(-5.2),
        }),
        validity: Validity {
            alpha: [-0.17, 0.30],
            beta: [-0.35, 0.35],
            mach: [0.0, 0.4],
            nondim_rate_max: aeroforge_dynamics::aero::DEFAULT_NONDIM_RATE_MAX,
            nondim_rate_validated: aeroforge_dynamics::aero::DEFAULT_NONDIM_RATE_VALIDATED,
        },
        provenance: None,
    }
}

#[test]
#[ignore = "defect R4-3 (low): the re-linearisation trigger does not watch Jacobian inputs other than v_r, ω, ρ, ĝ_b and controls (speed of sound, altitude in propulsion tables, |g|, wind gradient); with a custom atmosphere a speed-of-sound change is missed (own growth e^7.5 accepted) (validation/reports/dynamics-verification.md §14)"]
fn r4_m1_speed_of_sound_change_is_not_watched() {
    let mut spec = ga_spec();
    spec.elements[0] = ElementSpec::AeroTable {
        name: "aero".into(),
        table: Box::new(mach_damping_table()),
        control_map: BTreeMap::new(),
    };
    let m = AircraftDynamicsModel::from_spec(spec).unwrap();
    let still = std_env();
    let tr = trim(&m, &still, &TrimSpec::straight_level(50.0, 1000.0)).unwrap();
    // Below 999.8 m the speed of sound is halved at unchanged density (a custom atmosphere):
    // M 0.147 → 0.294, Cl_p −4.7 → −5.78. The run starts at 1000 m sinking at ≈ 1 m/s (body w
    // +1 m/s), so the switch is crossed within the first second while v_r, ρ, ĝ_b, controls
    // and rates stay inside the 5 % thresholds of the initial linearisation.
    let env = Env {
        h_switch: 999.8,
        a_factor: 0.5,
        ..Env::wind(|_| 0.0)
    };
    let mut x0 = tr.state.clone();
    x0[5] += 1.0;
    x0[10] += 0.002;
    let s = sched(&m, tr.control_vector(&m), &[]);
    let dt = 0.025;
    let mut cmd = vec![0.0; m.controls().len()];
    s.commands(0.0, &mut cmd);
    let (g0, l0) = worst(&eigs(&m, &env, 0.0, &x0, &cmd), dt);
    println!("R4-M1: at t = 0 own worst |R| = {g0:.4}, λ = {l0:.4}");
    let mut bad = Vec::new();
    for k in [16usize, 32, 48, 63] {
        let o = classify(&m, &env, &s, &x0, dt, k as f64 * dt, true);
        println!("R4-M1: a ×0.5 below 999.8 m, run to step {k}: {o:?}");
        if o.false_negative() {
            bad.push((k, o.clone()));
        }
        assert!(!o.false_positive(), "false positive {o:?}");
    }
    assert!(bad.is_empty(), "accepted with own growth > 4: {bad:?}");
}

// ---------------------------------------------------------------------------------------------
// R4-M2 sub-threshold change right after a linearisation
// ---------------------------------------------------------------------------------------------

#[test]
#[ignore = "defect R4-1 (medium): the monitor's 5 % re-linearisation thresholds are not tied to the stability margin; a sub-threshold change near the boundary, or a trend between triggers, leaves growth uncounted until the next trigger, the 64-step check or the rate backstop, so accepted runs exceed the factor-2 contract (own growth up to e^4.75) (validation/reports/dynamics-verification.md §14)"]
fn r4_m2_sub_threshold_step_after_a_linearisation() {
    let m = stiff_roll_ga();
    let still = std_env();
    let tr = trim(&m, &still, &TrimSpec::straight_level(50.0, 1000.0)).unwrap();
    let s = sched(&m, tr.control_vector(&m), &[]);
    let mut cmd = vec![0.0; m.controls().len()];
    s.commands(0.0, &mut cmd);
    // dt such that the stiffest decaying mode (the roll subsidence, real) sits at
    // dt·λ ≈ −2.76 (|R| ≈ 0.96) in trim
    let lam0 = eigs(&m, &still, 0.0, &tr.state, &cmd)
        .into_iter()
        .filter(|l| l.re < 0.0)
        .max_by(|a, b| a.norm().total_cmp(&b.norm()))
        .unwrap();
    let dt = 2.76 / lam0.norm();
    let (g_trim, _) = worst(&eigs(&m, &still, 0.0, &tr.state, &cmd), dt);
    let mut x0 = tr.state.clone();
    x0[10] += 0.002; // roll excitation without a control input (controls are watched)
    let v0 = 50.0;
    let step = 0.045 * v0; // 4.5 % of the airspeed: below the 5 % trigger
    println!(
        "R4-M2: λ0 = {:.4}, dt = {dt:.6} s, |R| in trim {g_trim:.4}; headwind step {step} m/s at \
         step 1",
        lam0
    );
    let mut bad = Vec::new();
    let cases: Vec<(&str, Env)> = vec![
        ("control (no step)", Env::wind(|_| 0.0)),
        ("airspeed +4.5 %", {
            let d = dt;
            Env::wind(move |t| if t >= 0.999 * d { step } else { 0.0 })
        }),
        ("airspeed +4.5 % and density ×1.045", {
            let d = dt;
            Env {
                h_switch: 999.95,
                rho_factor: 1.045,
                ..Env::wind(move |t| if t >= 0.999 * d { step } else { 0.0 })
            }
        }),
    ];
    for (name, env) in &cases {
        let mut x = x0.clone();
        if name.contains("density") {
            x[5] += 0.5; // sink through 999.95 m within a few steps
        }
        let (g1, _) = {
            let mut c = vec![0.0; m.controls().len()];
            s.commands(2.0 * dt, &mut c);
            let mut xx = x.clone();
            xx[2] = -999.0; // below the density switch, after the step
            worst(&eigs(&m, env, 2.0 * dt, &xx, &c), dt)
        };
        println!("R4-M2 [{name}]: own |R| after the change ≈ {g1:.4}");
        for k in [16usize, 32, 48, 63] {
            let o = classify(&m, env, &s, &x, dt, (1 + k) as f64 * dt, true);
            println!("R4-M2 [{name}]: run to {k} steps after the change: {o:?}");
            assert!(!o.false_positive(), "false positive {o:?}");
            if o.false_negative() {
                bad.push((name.to_string(), k, o.clone()));
            }
            if name.starts_with("control") {
                assert!(matches!(o, Outcome::Ok { e_end, .. } if e_end == 0.0));
            }
        }
    }
    assert!(bad.is_empty(), "accepted with own growth > 4: {bad:?}");
}

// ---------------------------------------------------------------------------------------------
// R4-M3 slow ramp
// ---------------------------------------------------------------------------------------------

#[test]
#[ignore = "defect R4-1 (medium): the monitor's 5 % re-linearisation thresholds are not tied to the stability margin; a sub-threshold change near the boundary, or a trend between triggers, leaves growth uncounted until the next trigger, the 64-step check or the rate backstop, so accepted runs exceed the factor-2 contract (own growth up to e^4.75) (validation/reports/dynamics-verification.md §14)"]
fn r4_m3_slow_ramp_through_the_boundary() {
    let m = stiff_roll_ga();
    let still = std_env();
    let tr = trim(&m, &still, &TrimSpec::straight_level(50.0, 1000.0)).unwrap();
    let s = sched(&m, tr.control_vector(&m), &[]);
    let dt = 0.025;
    let mut x0 = tr.state.clone();
    x0[10] += 0.002;
    let mut bad = Vec::new();
    for rate in [0.5, 1.0, 2.0, 4.0] {
        let env = Env::wind(move |t| rate * (t - 0.5).max(0.0));
        let t_end = (0.5 + 20.0 / rate) / dt;
        let o = classify(&m, &env, &s, &x0, dt, t_end.round() * dt, false);
        println!("R4-M3: headwind ramp {rate} m/s²: {o:?}");
        assert!(!o.false_positive(), "false positive {o:?}");
        if o.false_negative() {
            bad.push((rate, o));
        }
    }
    assert!(bad.is_empty(), "accepted with own growth > 4: {bad:?}");
}

// ---------------------------------------------------------------------------------------------
// R4-M4 gusts at every phase of the deferral window; credit-back
// ---------------------------------------------------------------------------------------------

#[test]
#[ignore = "defect R4-2 (medium): a change detected inside the 8-step minimum gap is linearised only at the 8th step, at the state of that step; a gust that has passed by then is never counted, and runs ending before that check are accepted (own growth up to e^3.6) (validation/reports/dynamics-verification.md §14)"]
fn r4_m4_gusts_at_every_phase() {
    let m = stiff_roll_ga();
    let still = std_env();
    let tr = trim(&m, &still, &TrimSpec::straight_level(50.0, 1000.0)).unwrap();
    let s = sched(&m, tr.control_vector(&m), &[]);
    let dt = 0.025;
    let mut x0 = tr.state.clone();
    x0[10] += 0.002;
    let k_pre = 200usize; // 3 m/s step: forces a re-linearisation at step 200 (gap 8 after 192)
    let mut bad = Vec::new();
    let mut fp = Vec::new();
    let mut n = 0;
    let mut min_e_kr = f64::INFINITY;
    // (shape, duration in steps): rectangular "rect" and 1 − cos "cos"
    let shapes: [(&str, usize); 6] = [
        ("rect", 2),
        ("rect", 4),
        ("rect", 7),
        ("rect", 10),
        ("cos", 8),
        ("cos", 16),
    ];
    for (shape, d) in shapes {
        for j in [0usize, 1, 2, 3, 4, 5, 6, 7, 8, 10, 16, 32, 63] {
            let t_pre = k_pre as f64 * dt - 1e-9;
            let t_on = (k_pre + j) as f64 * dt - 1e-9;
            let len = d as f64 * dt;
            let env = Env::wind(move |t| {
                let pre = if t >= t_pre { 3.0 } else { 0.0 };
                let g = if t >= t_on && t < t_on + len {
                    match shape {
                        "rect" => 12.0,
                        _ => 6.0 * (1.0 - (2.0 * std::f64::consts::PI * (t - t_on) / len).cos()),
                    }
                } else {
                    0.0
                };
                pre + g
            });
            let t_end = (k_pre + j + d + 40) as f64 * dt;
            let o = classify(&m, &env, &s, &x0, dt, t_end, false);
            n += 1;
            println!("R4-M4 {shape} D = {d:>2}, phase j = {j:>2}: {o:?}");
            if let Outcome::Refused { e_kr, .. } = o {
                min_e_kr = min_e_kr.min(e_kr);
            }
            if o.false_positive() {
                fp.push((shape, d, j, o.clone()));
            }
            if o.false_negative() {
                bad.push((shape, d, j, o));
            }
        }
    }
    println!(
        "R4-M4: {n} scenarios, {} false negatives, {} false positives, min E(k_r) over refusals \
         {min_e_kr:.4} (ln √2 = {LN_SQRT2:.4})",
        bad.len(),
        fp.len()
    );
    assert!(fp.is_empty(), "refused with own growth < √2: {fp:?}");
    assert!(bad.is_empty(), "accepted with own growth > 4: {bad:?}");
}
