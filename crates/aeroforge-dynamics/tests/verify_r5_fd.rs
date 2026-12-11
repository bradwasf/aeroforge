//! Round-5 re-check of the forward-difference Jacobian adopted by the stability check and the
//! monitor in 60a77d0 (26 → 14 right-hand-side evaluations).
//! validation/reports/dynamics-verification.md §16.1 (D), results in §16.
//!
//! Own reimplementation of the crate's scheme (`sim.rs::forward_jacobian`, read, not called:
//! it is private): 13 rigid columns, step `h = (x + √ε·max(|x|, 1)) − x`, one base evaluation
//! plus 13 perturbed ones of the public `AircraftDynamicsModel::rhs` with the actuators at x
//! and the commands held. Reference: central differences with step `ε^{1/3}·max(|x|, 1)`;
//! for scale, central differences with a step ten times smaller.
//!
//! Tolerances (fixed in §16.1 before running): on smooth states the largest relative
//! eigenvalue error (|λ| > 10⁻³ s⁻¹) ≤ 1·10⁻⁵ and the largest |Δ|R(dt·λ)|| ≤ 1·10⁻⁷. The state
//! on an aero validity clamp (a kink of the right-hand side) is reported, not asserted: there no
//! derivative exists and both schemes return a one-sided or averaged slope.
//! The reimplementation is tied to the crate by the λ the crate prints in its initial-check
//! refusal message (4 significant digits in the mantissa).
mod common;

use aeroforge_dynamics::sim::{CommandSource, InputSchedule, SimOptions, simulate_with};
use aeroforge_dynamics::{
    AircraftDynamicsModel, Environment, Integrator, ModelSpec, Signal, TrimSpec, trim,
};
use common::*;
use nalgebra::Complex;
use std::collections::BTreeMap;

fn r_rk4(z: Complex<f64>) -> Complex<f64> {
    let one = Complex::new(1.0, 0.0);
    one + z + z * z / 2.0 + z * z * z / 6.0 + z * z * z * z / 24.0
}

#[derive(Clone, Copy)]
enum Scheme {
    /// the crate's: forward, √ε
    Forward,
    /// central, ε^{1/3} × factor
    Central(f64),
}

fn jac_eigs(
    m: &AircraftDynamicsModel,
    env: &dyn Environment,
    x: &[f64],
    cmd: &[f64],
    scheme: Scheme,
) -> Vec<Complex<f64>> {
    let n = m.n_states();
    let mut f0 = vec![0.0; n];
    m.rhs(env, 0.0, x, cmd, &mut f0);
    let mut jac = nalgebra::DMatrix::<f64>::zeros(13, 13);
    let (mut xp, mut xm) = (x.to_vec(), x.to_vec());
    let (mut fp, mut fm) = (vec![0.0; n], vec![0.0; n]);
    for j in 0..13 {
        match scheme {
            Scheme::Forward => {
                let h = (x[j] + f64::EPSILON.sqrt() * x[j].abs().max(1.0)) - x[j];
                xp[j] = x[j] + h;
                m.rhs(env, 0.0, &xp, cmd, &mut fp);
                for i in 0..13 {
                    jac[(i, j)] = (fp[i] - f0[i]) / h;
                }
            }
            Scheme::Central(f) => {
                let h = f * f64::EPSILON.cbrt() * x[j].abs().max(1.0);
                xp[j] = x[j] + h;
                xm[j] = x[j] - h;
                m.rhs(env, 0.0, &xp, cmd, &mut fp);
                m.rhs(env, 0.0, &xm, cmd, &mut fm);
                for i in 0..13 {
                    jac[(i, j)] = (fp[i] - fm[i]) / (xp[j] - xm[j]);
                }
            }
        }
        xp[j] = x[j];
        xm[j] = x[j];
    }
    nalgebra::linalg::Schur::try_new(jac, f64::EPSILON, 1300)
        .expect("Schur")
        .complex_eigenvalues()
        .iter()
        .copied()
        .collect()
}

/// (max relative eigenvalue error over |λ_ref| > 1e-3, max |Δ|R(dt λ)||) of `a` against `r`
/// (each reference eigenvalue matched to the nearest one of `a`).
fn compare(a: &[Complex<f64>], r: &[Complex<f64>], dt: f64) -> (f64, f64) {
    let mut e = 0.0f64;
    let mut er = 0.0f64;
    for l in r {
        let near = a
            .iter()
            .min_by(|p, q| (*p - l).norm().total_cmp(&(*q - l).norm()))
            .unwrap();
        if l.norm() > 1e-3 {
            e = e.max((near - l).norm() / l.norm());
        }
        if l.re < 0.0 {
            er = er.max((r_rk4(near * dt).norm() - r_rk4(l * dt).norm()).abs());
        }
    }
    (e, er)
}

struct Case {
    name: &'static str,
    model: AircraftDynamicsModel,
    x: Vec<f64>,
    cmd: Vec<f64>,
    dt: f64,
    smooth: bool,
}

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
        if let aeroforge_dynamics::model::ElementSpec::Derivatives { derivatives, .. } = e {
            derivatives.Cl_p *= 10.0;
        }
    }
    s
}

fn cases() -> Vec<Case> {
    let env = std_env();
    let mut v = Vec::new();
    // 1. GA trim
    let m = ga();
    let tr = trim(&m, &env, &TrimSpec::straight_level(50.0, 1000.0)).unwrap();
    let u = tr.control_vector(&m);
    v.push(Case {
        name: "GA trim 50 m/s, 1000 m (dt 0.01)",
        x: tr.state.clone(),
        cmd: u.clone(),
        model: m,
        dt: 0.01,
        smooth: true,
    });
    // 6. GA on the α validity clamp (0.30 rad): a kink of the right-hand side
    let m = ga();
    let mut x = tr.state.clone();
    let vt = (x[3] * x[3] + x[5] * x[5]).sqrt();
    x[3] = vt * 0.30f64.cos();
    x[5] = vt * 0.30f64.sin();
    v.push(Case {
        name: "GA at the α clamp 0.30 rad (kink, dt 0.01)",
        x,
        cmd: u,
        model: m,
        dt: 0.01,
        smooth: false,
    });
    // 2. stiff-roll GA, RC-A4 dive state at t = 3.5 s (dt 0.025)
    let m = AircraftDynamicsModel::from_spec(stiff_roll_spec()).unwrap();
    let tr = trim(&m, &env, &TrimSpec::straight_level(50.0, 1000.0)).unwrap();
    let s = sched(
        &m,
        tr.control_vector(&m),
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
    let o = SimOptions {
        dt: 0.025,
        duration: 3.5,
        integrator: Integrator::Rk4,
        output_every: 1,
        renormalize_quaternion: true,
        stop_below_altitude: None,
        error_estimate: false,
    };
    let tel = simulate_with(&m, &env, &s, &tr.state, &o).unwrap();
    let k = tel.get("t").unwrap().len() - 1;
    let x: Vec<f64> = m
        .state_names()
        .iter()
        .map(|n| tel.get(n).unwrap()[k])
        .collect();
    let mut cmd = vec![0.0; m.controls().len()];
    s.commands(3.5, &mut cmd);
    v.push(Case {
        name: "stiff-roll GA, RC-A4 dive at t = 3.5 s (dt 0.025)",
        model: m,
        x,
        cmd,
        dt: 0.025,
        smooth: true,
    });
    // 3–5. academic quad: hover, edgewise 8 m/s, slow axial descent 2 m/s
    let q = quad();
    let tr = trim(&q, &env, &TrimSpec::hover(100.0)).unwrap();
    let u = tr.control_vector(&q);
    for (name, du, dw) in [
        ("quad hover 100 m (dt 0.005)", 0.0, 0.0),
        ("quad edgewise 8 m/s at hover controls (dt 0.005)", 8.0, 0.0),
        (
            "quad axial descent 2 m/s at hover controls (dt 0.005)",
            0.0,
            2.0,
        ),
    ] {
        let mut x = tr.state.clone();
        x[3] += du;
        x[5] += dw;
        v.push(Case {
            name,
            model: quad(),
            x,
            cmd: u.clone(),
            dt: 0.005,
            smooth: true,
        });
    }
    v
}

#[test]
fn r5_fd1_reimplementation_matches_the_crates_message() {
    // the crate's initial check (forward differences) prints λ of the worst decaying mode when
    // it refuses: stiff-roll GA trim at dt 0.04
    let m = AircraftDynamicsModel::from_spec(stiff_roll_spec()).unwrap();
    let env = std_env();
    let tr = trim(&m, &env, &TrimSpec::straight_level(50.0, 1000.0)).unwrap();
    let u = tr.control_vector(&m);
    let s = sched(&m, u.clone(), &[]);
    let o = SimOptions {
        dt: 0.04,
        duration: 1.0,
        integrator: Integrator::Rk4,
        output_every: 1,
        renormalize_quaternion: true,
        stop_below_altitude: None,
        error_estimate: false,
    };
    let msg = simulate_with(&m, &env, &s, &tr.state, &o)
        .expect_err("refused")
        .to_string();
    let i = msg.find("λ = ").unwrap() + "λ = ".len();
    let tok = msg[i..].split_whitespace().next().unwrap();
    let re: f64 = tok.parse().unwrap();
    let own = jac_eigs(&m, &env, &tr.state, &u, Scheme::Forward)
        .into_iter()
        .filter(|l| l.re < 0.0)
        .max_by(|a, b| r_rk4(a * 0.04).norm().total_cmp(&r_rk4(b * 0.04).norm()))
        .unwrap();
    let rel = (own.re - re).abs() / re.abs();
    println!("R5-FD1: crate message λ = {re:e}, own forward λ = {own:.8}, rel {rel:.2e}");
    // printed as {:.4e}: the own value must print identically
    assert_eq!(format!("{:.4e}", own.re), tok);
}

#[test]
fn r5_fd2_forward_vs_central_eigenvalue_error() {
    let env = std_env();
    let mut worst = (0.0f64, 0.0f64);
    for c in cases() {
        let fwd = jac_eigs(&c.model, &env, &c.x, &c.cmd, Scheme::Forward);
        let cen = jac_eigs(&c.model, &env, &c.x, &c.cmd, Scheme::Central(1.0));
        let cen10 = jac_eigs(&c.model, &env, &c.x, &c.cmd, Scheme::Central(0.1));
        let (e_fc, r_fc) = compare(&fwd, &cen, c.dt);
        let (e_cc, r_cc) = compare(&cen10, &cen, c.dt);
        let stiff = cen
            .iter()
            .filter(|l| l.re < 0.0)
            .max_by(|a, b| a.norm().total_cmp(&b.norm()))
            .unwrap();
        // per-mode detail for the stiffest decaying mode
        let near = fwd
            .iter()
            .min_by(|p, q| (*p - stiff).norm().total_cmp(&(*q - stiff).norm()))
            .unwrap();
        println!(
            "R5-FD2 {}: fwd vs cen max rel {e_fc:.2e}, max |Δ|R|| {r_fc:.2e}; cen(h/10) vs cen \
             {e_cc:.2e} / {r_cc:.2e}; stiffest λ {stiff:.6} (fwd rel {:.2e})",
            c.name,
            (near - stiff).norm() / stiff.norm()
        );
        if c.smooth {
            worst = (worst.0.max(e_fc), worst.1.max(r_fc));
            assert!(e_fc <= 1e-5, "{}: {e_fc:e}", c.name);
            assert!(r_fc <= 1e-7, "{}: {r_fc:e}", c.name);
        }
    }
    println!(
        "R5-FD2 smooth cases: max rel eigenvalue error {:.2e}, max |Δ|R|| {:.2e}",
        worst.0, worst.1
    );
}
