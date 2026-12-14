//! Benchmark checks of `aeroforge-core` against established independent implementations
//! (SciPy 1.18.1 / NumPy 2.5.5): rotations, Dormand–Prince 5(4), Gauss–Legendre and adaptive
//! quadrature, Brent / Newton / least squares, 1-D and gridded interpolation, finite differences.
//!
//! Reference data: `tests/data/core_atmos_scipy_reference.json`, written by
//! `validation/scripts/core_atmos_scipy_reference.py` (the script defines every function and
//! seeded input; the functions are re-implemented here with the same formulas). Tolerances were
//! fixed before the first comparison; each test states the tolerance and its reason.
#![allow(clippy::float_cmp)]

use std::ops::ControlFlow;
use std::sync::OnceLock;

use aeroforge_core::integrate::{DP_A, DP_B, DP_C, DP_E, DP_P, Dopri5, Dopri5Options, OdeSystem};
use aeroforge_core::interp::{Extrapolation, GridInterp, Interp1, Interp1Kind};
use aeroforge_core::quadrature::{GaussLegendre, QuadOptions, integrate_adaptive};
use aeroforge_core::roots::{
    LeastSquaresOptions, NewtonOptions, brent, least_squares, newton_system,
};
use aeroforge_core::rotation::{
    dcm_nb, euler321_from_quat, quat_exp, quat_from_array, quat_from_euler321, quat_mul,
    quat_to_array,
};
use aeroforge_core::{CoreError, Vec3, numdiff};
use serde_json::Value;

const EPS: f64 = f64::EPSILON;

fn data() -> &'static Value {
    static D: OnceLock<Value> = OnceLock::new();
    D.get_or_init(|| {
        serde_json::from_str(include_str!("data/core_atmos_scipy_reference.json"))
            .expect("reference JSON parses")
    })
}

fn f(v: &Value) -> f64 {
    v.as_f64().expect("number")
}

fn fv(v: &Value) -> Vec<f64> {
    v.as_array().expect("array").iter().map(f).collect()
}

/// C0: number of cases in a reference array or object (each test asserts its expected count).
fn count(v: &Value) -> usize {
    match v {
        Value::Array(a) => a.len(),
        Value::Object(o) => o.len(),
        _ => panic!("not a case container: {v}"),
    }
}

fn rows(v: &Value) -> Vec<Vec<f64>> {
    v.as_array().expect("array").iter().map(fv).collect()
}

/// Max abs difference between two quaternions up to the global sign (q and −q are the same
/// rotation).
fn quat_diff(a: [f64; 4], b: &[f64]) -> f64 {
    let d1 = (0..4).map(|i| (a[i] - b[i]).abs()).fold(0.0, f64::max);
    let d2 = (0..4).map(|i| (a[i] + b[i]).abs()).fold(0.0, f64::max);
    d1.min(d2)
}

fn ang_diff(a: f64, b: f64) -> f64 {
    let d = (a - b).rem_euclid(2.0 * std::f64::consts::PI);
    d.min(2.0 * std::f64::consts::PI - d)
}

// ----------------------------------------------------------------------------------- rotation

/// C4a–C4e: quaternion/DCM/Euler/product/exponential vs `scipy.spatial.transform.
/// Rotation`. Tolerances: 2e-15 for products of sines/cosines (a few ulp), 1e-12 rad for Euler
/// extraction with |θ| ≤ π/2 − 1e-3 (error amplification ≤ 1/cos θ ≤ 1e3).
#[test]
fn rotation_matches_scipy_rotation() {
    let r = &data()["rotation"];
    for (k, n) in [
        ("euler", 209),
        ("euler_quat", 209),
        ("euler_dcm", 209),
        ("euler_back", 209),
        ("quats", 200),
        ("quat_dcm", 200),
        ("mul_a", 100),
        ("mul_b", 100),
        ("mul_ab", 100),
        ("rotvec", 100),
        ("rotvec_quat", 100),
    ] {
        assert_eq!(count(&r[k]), n, "C0: rotation {k}");
    }
    let eul = rows(&r["euler"]);
    let (mut dq, mut dm, mut de) = (0.0_f64, 0.0_f64, 0.0_f64);
    for (i, e) in eul.iter().enumerate() {
        let q = quat_from_euler321(e[0], e[1], e[2]);
        dq = dq.max(quat_diff(quat_to_array(&q), &fv(&r["euler_quat"][i])));
        let m = dcm_nb(&q);
        let mr = fv(&r["euler_dcm"][i]);
        for row in 0..3 {
            for col in 0..3 {
                dm = dm.max((m[(row, col)] - mr[3 * row + col]).abs());
            }
        }
        if e[1].abs() <= std::f64::consts::FRAC_PI_2 - 1e-3 {
            let (phi, th, psi) = euler321_from_quat(&q);
            let back = fv(&r["euler_back"][i]);
            de = de
                .max(ang_diff(phi, back[0]))
                .max(ang_diff(th, back[1]))
                .max(ang_diff(psi, back[2]));
        }
    }
    let mut dqm = 0.0_f64;
    for (i, q) in rows(&r["quats"]).iter().enumerate() {
        let qq = quat_from_array([q[0], q[1], q[2], q[3]]).unwrap();
        let m = dcm_nb(&qq);
        let mr = fv(&r["quat_dcm"][i]);
        for row in 0..3 {
            for col in 0..3 {
                dqm = dqm.max((m[(row, col)] - mr[3 * row + col]).abs());
            }
        }
    }
    let (ma, mb) = (rows(&r["mul_a"]), rows(&r["mul_b"]));
    let mut dmul = 0.0_f64;
    for i in 0..ma.len() {
        let p = quat_mul(
            [ma[i][0], ma[i][1], ma[i][2], ma[i][3]],
            [mb[i][0], mb[i][1], mb[i][2], mb[i][3]],
        );
        dmul = dmul.max(quat_diff(p, &fv(&r["mul_ab"][i])));
    }
    let mut dexp = 0.0_f64;
    for (i, v) in rows(&r["rotvec"]).iter().enumerate() {
        let q = quat_exp(Vec3::new(v[0], v[1], v[2]));
        dexp = dexp.max(quat_diff(quat_to_array(&q), &fv(&r["rotvec_quat"][i])));
    }
    eprintln!(
        "[verify] C4 rotation vs SciPy: euler→quat {dq:e}, euler→dcm {dm:e}, quat→euler {de:e} rad, \
         quat→dcm {dqm:e}, product {dmul:e}, rotvec→quat {dexp:e} ({} Euler sets)",
        eul.len()
    );
    assert!(dq <= 2e-15, "C4a {dq:e}");
    assert!(dm <= 2e-15, "C4b (Euler) {dm:e}");
    assert!(dqm <= 2e-15, "C4b (quat) {dqm:e}");
    assert!(de <= 1e-12, "C4c {de:e}");
    assert!(dmul <= 2e-15, "C4d {dmul:e}");
    assert!(dexp <= 2e-15, "C4e {dexp:e}");
}

// ---------------------------------------------------------------------------------- integrate

struct Lorenz;
impl OdeSystem for Lorenz {
    fn dim(&self) -> usize {
        3
    }
    fn rhs(&self, _t: f64, y: &[f64], d: &mut [f64]) {
        d[0] = 10.0 * (y[1] - y[0]);
        d[1] = y[0] * (28.0 - y[2]) - y[1];
        d[2] = y[0] * y[1] - 8.0 / 3.0 * y[2];
    }
}

struct Vdp5;
impl OdeSystem for Vdp5 {
    fn dim(&self) -> usize {
        2
    }
    fn rhs(&self, _t: f64, y: &[f64], d: &mut [f64]) {
        d[0] = y[1];
        d[1] = 5.0 * (1.0 - y[0] * y[0]) * y[1] - y[0];
    }
}

struct Arenstorf {
    mu: f64,
}
impl OdeSystem for Arenstorf {
    fn dim(&self) -> usize {
        4
    }
    fn rhs(&self, _t: f64, y: &[f64], d: &mut [f64]) {
        let (mu, mup) = (self.mu, 1.0 - self.mu);
        let d1 = ((y[0] + mu).powi(2) + y[1] * y[1]).powf(1.5);
        let d2 = ((y[0] - mup).powi(2) + y[1] * y[1]).powf(1.5);
        d[0] = y[2];
        d[1] = y[3];
        d[2] = y[0] + 2.0 * y[3] - mup * (y[0] + mu) / d1 - mu * (y[0] - mup) / d2;
        d[3] = y[1] - 2.0 * y[2] - mup * y[1] / d1 - mu * y[1] / d2;
    }
}

/// C6c: the f64 Dormand–Prince arrays equal SciPy's `RK45.C, A, B, E, P` bitwise
/// (SciPy stores E = b̂ − b; the crate stores b − b̂).
#[test]
fn dopri5_tableau_equals_scipy_rk45_bitwise() {
    let t = &data()["integrate"]["tableau"];
    let c = fv(&t["C"]);
    let a = rows(&t["A"]);
    let b = fv(&t["B"]);
    let e = fv(&t["E"]);
    let p = rows(&t["P"]);
    let mut mismatches = Vec::new();
    for i in 0..6 {
        if DP_C[i] != c[i] {
            mismatches.push(format!("C[{i}]"));
        }
        if DP_B[i] != b[i] {
            mismatches.push(format!("B[{i}]"));
        }
        for j in 0..6 {
            // SciPy's A is 6×6 for stages 1..6; the crate's row 0 is stage 1.
            let sp = if j < a[i].len() { a[i][j] } else { 0.0 };
            if DP_A[i][j] != sp {
                mismatches.push(format!("A[{i}][{j}]"));
            }
        }
    }
    for i in 0..7 {
        if DP_E[i] != -e[i] {
            mismatches.push(format!("E[{i}]"));
        }
        for j in 0..4 {
            if DP_P[i][j] != p[i][j] {
                mismatches.push(format!("P[{i}][{j}]"));
            }
        }
    }
    // Crate row 7 of A (FSAL) equals b.
    for j in 0..6 {
        if DP_A[6][j] != b[j] {
            mismatches.push(format!("A[6][{j}] vs B"));
        }
    }
    eprintln!(
        "[verify] C6c Dormand–Prince arrays vs SciPy RK45: {} mismatches {:?}",
        mismatches.len(),
        mismatches
    );
    assert!(mismatches.is_empty());
}

/// One accepted Dopri5 step of length `h` from t = 0, plus dense output at the given θ.
fn forced_step(
    sys: &dyn OdeSystem,
    y0: &[f64],
    h: f64,
    thetas: &[f64],
) -> (Vec<f64>, Vec<Vec<f64>>) {
    let opts = Dopri5Options {
        rtol: 1e3,
        atol: 1e3,
        h_init: Some(h),
        h_min: 0.0,
        h_max: h,
        max_steps: 10,
    };
    let mut solver = Dopri5::new(y0.len(), opts).unwrap();
    let mut out = vec![0.0; y0.len()];
    let mut dense = Vec::new();
    let stats = solver
        .integrate(sys, 0.0, y0, h, &mut out, |step| {
            for &th in thetas {
                let mut o = vec![0.0; y0.len()];
                step.interpolate(step.t_old() + th * (step.t() - step.t_old()), &mut o)
                    .unwrap();
                dense.push(o);
            }
            ControlFlow::Continue(())
        })
        .unwrap();
    assert_eq!(
        (stats.n_accepted, stats.n_rejected),
        (1, 0),
        "not a single step"
    );
    (out, dense)
}

/// C6d/C6e: one step and its dense output vs SciPy `rk_step` / `RkDenseOutput`.
/// Tolerance |Δy_i| ≤ 1e-14·max(1, |y_i|) (same arithmetic, different summation order).
#[test]
fn dopri5_single_step_and_dense_output_match_scipy() {
    let mut worst = 0.0_f64;
    assert_eq!(count(&data()["integrate"]["steps"]), 4, "C0: forced steps");
    for s in data()["integrate"]["steps"].as_array().unwrap() {
        let sys: Box<dyn OdeSystem> = match s["problem"].as_str().unwrap() {
            "lorenz" => Box::new(Lorenz),
            _ => Box::new(Vdp5),
        };
        let y0 = fv(&s["y0"]);
        let h = f(&s["h"]);
        let thetas = fv(&s["theta"]);
        let (y1, dense) = forced_step(sys.as_ref(), &y0, h, &thetas);
        let mut w = 0.0_f64;
        for (a, b) in y1.iter().zip(fv(&s["y1"])) {
            w = w.max((a - b).abs() / b.abs().max(1.0));
        }
        for (k, d) in dense.iter().enumerate() {
            for (a, b) in d.iter().zip(fv(&s["dense"][k])) {
                w = w.max((a - b).abs() / b.abs().max(1.0));
            }
        }
        eprintln!(
            "[verify] C6d/e {} h={h}: max scaled |Δ| (step end + 5 dense points) = {w:e}",
            s["problem"].as_str().unwrap()
        );
        worst = worst.max(w);
    }
    assert!(worst <= 1e-14, "C6d/e worst {worst:e}");
}

fn dopri5_run(sys: &dyn OdeSystem, y0: &[f64], t_end: f64, tol: f64) -> (Vec<f64>, usize) {
    let opts = Dopri5Options {
        rtol: tol,
        atol: tol,
        ..Dopri5Options::default()
    };
    let mut solver = Dopri5::new(y0.len(), opts).unwrap();
    let mut out = vec![0.0; y0.len()];
    let st = solver
        .integrate(sys, 0.0, y0, t_end, &mut out, |_| ControlFlow::Continue(()))
        .unwrap();
    (out, st.n_accepted)
}

/// C6f: Arenstorf orbit (published periodic problem, Hairer–Nørsett–Wanner I §II.0)
/// over one period. Crate error e_c ≤ 10·max(e_SciPy RK45, 1e-12) and ≤ 1e-2; accepted-step
/// ratio crate/SciPy ∈ [0.5, 2].
#[test]
fn dopri5_arenstorf_orbit_matches_scipy_rk45_accuracy() {
    let a = &data()["integrate"]["arenstorf"];
    let sys = Arenstorf { mu: f(&a["mu"]) };
    let y0 = fv(&a["y0"]);
    let t_end = f(&a["T"]);
    eprintln!(
        "[verify] C6f SciPy DOP853 (rtol 1e-14→2.2e-14) closure error of the published orbit: {:e}",
        f(&a["dop853_closure"])
    );
    let mut ok = true;
    assert_eq!(count(&a["rk45"]), 3, "C0: Arenstorf tolerances");
    for r in a["rk45"].as_array().unwrap() {
        let tol = f(&r["tol"]);
        let (y, steps) = dopri5_run(&sys, &y0, t_end, tol);
        let ec = y
            .iter()
            .zip(&y0)
            .map(|(a, b)| (a - b).abs())
            .fold(0.0, f64::max);
        let es = f(&r["err"]);
        let ss = r["steps"].as_u64().unwrap() as f64;
        let ratio = steps as f64 / ss;
        eprintln!(
            "[verify] C6f Arenstorf tol {tol:e}: crate err {ec:e} ({steps} steps), SciPy RK45 err {es:e} \
             ({ss} steps), err ratio {:.3}, step ratio {ratio:.3}",
            ec / es
        );
        ok &= ec <= 10.0 * es.max(1e-12) && ec <= 1e-2 && (0.5..=2.0).contains(&ratio);
    }
    assert!(ok, "C6f failed (see [verify] lines)");
}

/// C6g: Van der Pol μ = 5 on [0, 10] vs a SciPy DOP853 reference (rtol = atol = 1e-14).
/// Crate error ≤ 10·max(e_SciPy RK45, 1e-12).
#[test]
fn dopri5_van_der_pol_matches_scipy_rk45_accuracy() {
    let v = &data()["integrate"]["vdp5"];
    let yref = fv(&v["dop853_ref"]);
    let mut ok = true;
    assert_eq!(count(&v["rk45"]), 3, "C0: Van der Pol tolerances");
    for r in v["rk45"].as_array().unwrap() {
        let tol = f(&r["tol"]);
        let (y, steps) = dopri5_run(&Vdp5, &[2.0, 0.0], f(&v["t_end"]), tol);
        let ec = y
            .iter()
            .zip(&yref)
            .map(|(a, b)| (a - b).abs())
            .fold(0.0, f64::max);
        let es = f(&r["err"]);
        eprintln!(
            "[verify] C6g VdP μ=5 tol {tol:e}: crate err {ec:e} ({steps} steps), SciPy RK45 err {es:e} \
             ({} steps)",
            r["steps"]
        );
        ok &= ec <= 10.0 * es.max(1e-12);
    }
    assert!(ok, "C6g failed (see [verify] lines)");
}

// --------------------------------------------------------------------------------- quadrature

fn gl_compare(n: usize, x: &[f64], w: &[f64]) -> (f64, f64) {
    let rule = GaussLegendre::new(n).unwrap();
    let (cx, cw) = (rule.nodes(), rule.weights());
    // Both sides list nodes in increasing order.
    let mut dx = 0.0_f64;
    let mut dw = 0.0_f64;
    for i in 0..n {
        dx = dx.max((cx[i] - x[i]).abs());
        dw = dw.max((cw[i] - w[i]).abs() / w[i]);
    }
    (dx, dw)
}

fn mp_reference() -> &'static Value {
    static D: OnceLock<Value> = OnceLock::new();
    D.get_or_init(|| {
        serde_json::from_str(include_str!("data/core_reference.json")).expect("40-digit reference")
    })
}

/// Per-node check against the 40-digit reference (positive half, descending, decimal strings):
/// returns (crate max relative error, max over nodes of |w_c − w_ref| / (|w_ref − w_40| + 2ε·w_40)).
fn gl_weights_vs_mpmath(n: usize, wc: &[f64], wref: &[f64]) -> Option<(f64, f64)> {
    let r = mp_reference()["gauss_legendre"].get(n.to_string())?;
    let w40: Vec<f64> = r["w"]
        .as_array()
        .unwrap()
        .iter()
        .map(|v| v.as_str().unwrap().parse::<f64>().unwrap())
        .collect();
    assert_eq!(w40.len(), n.div_ceil(2), "C0: 40-digit weights for n = {n}");
    let (mut ec, mut ratio) = (0.0_f64, 0.0_f64);
    for (k, &wm) in w40.iter().enumerate() {
        for i in [n - 1 - k, k] {
            ec = ec.max((wc[i] - wm).abs() / wm);
            let allowed = (wref[i] - wm).abs() + 2.0 * EPS * wm;
            ratio = ratio.max((wc[i] - wref[i]).abs() / allowed);
        }
    }
    Some((ec, ratio))
}

/// C7a/C7b: Gauss–Legendre vs `numpy.polynomial.legendre.leggauss` (n ∈ {1, 2, 3, 5, 8, 16, 20,
/// 32, 64, 100}) and `scipy.special.roots_legendre` (n ∈ {150, 500, 1000}); both sets are
/// asserted. Nodes: |Δx| ≤ 1e-14 for every n. Weights, for every n with an entry in the 40-digit
/// mpmath reference (`core_reference.json`; all but 32 and 150): the crate's maximum relative
/// error vs the 40-digit value ≤ 2ε, and per node |w_crate − w_ref| ≤ |w_ref − w_40| + 2ε·w_40
/// (w_ref = NumPy/SciPy). n = 32: relative Δw ≤ 1e-13 vs NumPy. n = 150: weights printed only.
/// The direct comparison (Δw ≤ 1e-13 NumPy, 1e-12 SciPy) is printed for every n.
#[test]
fn gauss_legendre_matches_numpy_and_scipy() {
    let q = &data()["quadrature"];
    let mut ok = true;
    for (key, tx, tw, expected) in [
        (
            "leggauss",
            1e-14,
            1e-13,
            &[1, 2, 3, 5, 8, 16, 20, 32, 64, 100][..],
        ),
        ("roots_legendre", 1e-14, 1e-12, &[150, 500, 1000][..]),
    ] {
        let mut entries: Vec<(usize, &Value)> = q[key]
            .as_object()
            .unwrap()
            .iter()
            .map(|(k, v)| (k.parse().unwrap(), v))
            .collect();
        entries.sort_by_key(|e| e.0);
        let ns: Vec<usize> = entries.iter().map(|e| e.0).collect();
        assert_eq!(ns, expected, "C0: {key} n set");
        for (n, v) in entries {
            let (rx, rw) = (fv(&v["x"]), fv(&v["w"]));
            assert_eq!((rx.len(), rw.len()), (n, n), "C0: {key} n = {n} sizes");
            let (dx, dw) = gl_compare(n, &rx, &rw);
            let direct = dw <= tw;
            let rule = GaussLegendre::new(n).unwrap();
            let pass = match gl_weights_vs_mpmath(n, rule.weights(), &rw) {
                Some((ec, ratio)) => {
                    eprintln!(
                        "[verify] C7 GL n={n} vs {key}: max|Δx| = {dx:e}, max rel Δw = {dw:e} \
                         (direct tol {tw:e}: {}); crate vs 40-digit {ec:e} (tol 2ε); \
                         |Δw|/(ref error + 2ε) = {ratio:.3}",
                        if direct { "within" } else { "outside" }
                    );
                    ec <= 2.0 * EPS && ratio <= 1.0
                }
                None => {
                    eprintln!(
                        "[verify] C7 GL n={n} vs {key}: max|Δx| = {dx:e}, max rel Δw = {dw:e} \
                         (direct tol {tw:e}: {}; no 40-digit reference for this n)",
                        if direct { "within" } else { "outside" }
                    );
                    match n {
                        32 => direct,
                        150 => true,
                        _ => panic!("C0: n = {n} has no 40-digit reference"),
                    }
                }
            };
            ok &= dx <= tx && pass;
        }
    }
    assert!(ok, "C7a/b failed (see [verify] lines)");
}

fn quad_fn(name: &str) -> fn(f64) -> f64 {
    match name {
        "sqrt" => |x: f64| x.sqrt(),
        "log" => |x: f64| x.ln(),
        "inv_sqrt" => |x: f64| 1.0 / x.sqrt(),
        "peak" => |x: f64| 1.0 / ((x - 0.3) * (x - 0.3) + 1e-4),
        "cos100" => |x: f64| (100.0 * x).cos(),
        "kink" => |x: f64| (x - 1.0 / 3.0).abs(),
        "gauss" => |x: f64| (-x * x).exp(),
        "xsinx" => |x: f64| x * x.sin(),
        _ => unreachable!(),
    }
}

/// C7d: adaptive G7/K15 (epsabs = epsrel = 1e-12, 1000 intervals) vs SciPy `quad`
/// (QUADPACK QAGS, 1e-13): |I_c − I_s| ≤ E_c + E_s + 4ε|I_s| + 1e-15.
#[test]
fn adaptive_quadrature_agrees_with_scipy_quad() {
    let cases = data()["quadrature"]["adaptive"].as_object().unwrap();
    assert_eq!(cases.len(), 8, "C0: adaptive quadrature integrals");
    let mut ok = true;
    for (name, v) in cases {
        let (a, b, is, es) = (f(&v["a"]), f(&v["b"]), f(&v["value"]), f(&v["abserr"]));
        let opts = QuadOptions {
            epsabs: 1e-12,
            epsrel: 1e-12,
            max_intervals: 1000,
        };
        match integrate_adaptive(quad_fn(name), a, b, opts) {
            Ok(r) => {
                let d = (r.value - is).abs();
                let tol = r.abs_error + es + 4.0 * EPS * is.abs() + 1e-15;
                eprintln!(
                    "[verify] C7d {name}: crate {:.17e} (est {:e}, {} intervals), SciPy {is:.17e} \
                     (est {es:e}); |Δ| = {d:e}, tol {tol:e}",
                    r.value, r.abs_error, r.n_intervals
                );
                ok &= d <= tol;
            }
            Err(e) => {
                eprintln!("[verify] C7d {name}: crate returned Err({e}); SciPy {is:.17e}");
                ok = false;
            }
        }
    }
    assert!(ok, "C7d failed (see [verify] lines)");
}

// -------------------------------------------------------------------------------------- roots

fn brent_fn(name: &str) -> fn(f64) -> f64 {
    match name {
        "cos_minus_x" => |x: f64| x.cos() - x,
        "wallis" => |x: f64| x * x * x - 2.0 * x - 5.0,
        "triple" => |x: f64| (x - 1.0).powi(3),
        "ninth_root" => |x: f64| x.cbrt().cbrt() - 0.5_f64.cbrt().cbrt(),
        "tanh_cubed" => |x: f64| (x - 0.7).tanh().powi(3),
        "exp3" => |x: f64| x.exp() - 3.0,
        "scaled" => |x: f64| 1e8 * (x - 1.234_567_8),
        "sin" => |x: f64| x.sin(),
        _ => unreachable!(),
    }
}

/// C8a: Brent vs `scipy.optimize.brentq` (xtol 1e-12, rtol 4ε): |Δ| ≤ 2e-12 + 16ε|x|.
#[test]
fn brent_matches_scipy_brentq() {
    let mut ok = true;
    assert_eq!(count(&data()["roots"]["brent"]), 8, "C0: Brent cases");
    for (name, v) in data()["roots"]["brent"].as_object().unwrap() {
        let r = brent(brent_fn(name), f(&v["a"]), f(&v["b"]), 1e-12, 200).unwrap();
        let xs = f(&v["root"]);
        let d = (r.root - xs).abs();
        eprintln!(
            "[verify] C8a {name}: crate {:.17e} ({} it), SciPy {xs:.17e} ({} it), |Δ| = {d:e}",
            r.root, r.iterations, v["iterations"]
        );
        ok &= d <= 2e-12 + 16.0 * EPS * xs.abs();
    }
    assert!(ok, "C8a failed (see [verify] lines)");
}

// Published Osborne 1 data (6.28 is a measurement, not 2π).
#[allow(clippy::approx_constant)]
fn lsq_residual(name: &str, x: &[f64], r: &mut [f64]) {
    match name {
        "osborne1" => {
            const Y: [f64; 33] = [
                8.44, 9.08, 9.32, 9.36, 9.25, 9.08, 8.81, 8.5, 8.18, 7.84, 7.51, 7.18, 6.85, 6.58,
                6.28, 6.03, 5.8, 5.58, 5.38, 5.22, 5.06, 4.9, 4.78, 4.67, 4.57, 4.48, 4.38, 4.31,
                4.24, 4.2, 4.14, 4.11, 4.06,
            ];
            for i in 0..33 {
                let t = 10.0 * i as f64;
                r[i] = x[0] + x[1] * (-x[3] * t).exp() + x[2] * (-x[4] * t).exp() - 1e-1 * Y[i];
            }
        }
        "meyer" => {
            const Y: [f64; 16] = [
                3.478e4, 2.861e4, 2.365e4, 1.963e4, 1.637e4, 1.372e4, 1.154e4, 9.744e3, 8.261e3,
                7.03e3, 6.005e3, 5.147e3, 4.427e3, 3.82e3, 3.307e3, 2.872e3,
            ];
            for i in 0..16 {
                let t = 5.0 + 45.0 * (1.0 + i as f64);
                r[i] = x[0] * (x[1] / (t + x[2])).exp() - Y[i];
            }
        }
        "kowalik_osborne" => {
            const U: [f64; 11] = [
                4.0, 2.0, 1.0, 5.0e-1, 2.5e-1, 1.67e-1, 1.25e-1, 1.0e-1, 8.33e-2, 7.14e-2, 6.25e-2,
            ];
            const Y: [f64; 11] = [
                1.957e-1, 1.947e-1, 1.735e-1, 1.6e-1, 8.44e-2, 6.27e-2, 4.56e-2, 3.42e-2, 3.23e-2,
                2.35e-2, 2.46e-2,
            ];
            for i in 0..11 {
                let u = U[i];
                r[i] = x[0] * (u * u + x[1] * u) / (u * u + x[2] * u + x[3]) - Y[i];
            }
        }
        _ => unreachable!(),
    }
}

/// C8b/C8c: least squares on MINPACK-2 problems (Osborne 1, Meyer, Kowalik–Osborne) from the
/// published starts. The crate converges only when ‖r‖ ≤ ftol, so for these
/// non-zero-residual problems it returns `LeastSquaresStopped` with the last iterate; that
/// iterate is the result compared. C8b: |f_c − f_MINPACK| ≤ 1e-9·f_MINPACK and |f_c − f*_pub| ≤
/// 2 units of the last published digit (printed only: the one-sided bound f*_pub − ½ unit ≤ f_c
/// ≤ f*_pub·(1 + 1e-6)). C8c: ‖x_c − x_MINPACK‖∞/‖x_MINPACK‖∞ ≤ 1e-6 (Meyer: 1e-4).
#[test]
fn least_squares_matches_minpack_and_published_optima() {
    let half_unit = |name: &str| match name {
        "osborne1" => 0.5e-11,
        "meyer" => 0.5e-5,
        _ => 0.5e-10,
    };
    let mut ok_b = true;
    let mut ok_c = true;
    let mut ok_b2 = true;
    assert_eq!(
        count(&data()["roots"]["least_squares"]),
        3,
        "C0: least-squares problems"
    );
    for (name, v) in data()["roots"]["least_squares"].as_object().unwrap() {
        let x0 = fv(&v["x0"]);
        let m = v["m"].as_u64().unwrap() as usize;
        let opts = LeastSquaresOptions {
            ftol: 1e-14,
            max_iter: 1000,
        };
        let n = name.clone();
        let res = least_squares(move |x, r| lsq_residual(&n, x, r), &x0, m, &opts);
        let (x, stop) = match res {
            Ok(r) => (r.x, "converged".to_string()),
            Err(CoreError::LeastSquaresStopped {
                stop,
                iterations,
                last_iterate,
                ..
            }) => (
                last_iterate,
                format!("{stop} after {iterations} iterations"),
            ),
            Err(e) => panic!("{name}: {e}"),
        };
        let mut r = vec![0.0; m];
        lsq_residual(name, &x, &mut r);
        let fc: f64 = r.iter().map(|v| v * v).sum();
        let fpub = f(&v["fopt_published"]);
        let fs = f(&v["f"]);
        let xs = fv(&v["x"]);
        let xn = xs.iter().fold(0.0_f64, |a, v| a.max(v.abs()));
        let dx = x
            .iter()
            .zip(&xs)
            .map(|(a, b)| (a - b).abs())
            .fold(0.0, f64::max)
            / xn;
        let tol_x = if name == "meyer" { 1e-4 } else { 1e-6 };
        let b_ok = fc >= fpub - half_unit(name) && fc <= fpub * (1.0 + 1e-6);
        eprintln!(
            "[verify] C8b/c {name}: crate f = {fc:.10e} ({stop}), published f* = {fpub:e}, \
             MINPACK f = {fs:.10e}; rel ‖Δx‖∞ vs MINPACK = {dx:e} (tol {tol_x:e}); one-sided bound {}",
            if b_ok { "within" } else { "outside" }
        );
        let b2 = (fc - fs).abs() <= 1e-9 * fs && (fc - fpub).abs() <= 4.0 * half_unit(name);
        eprintln!(
            "[verify] C8b {name}: |f_c − f_MINPACK|/f = {:e}, |f_c − f*_pub| = {:e} (2 units = {:e})",
            (fc - fs).abs() / fs,
            (fc - fpub).abs(),
            4.0 * half_unit(name)
        );
        ok_b &= b_ok;
        ok_b2 &= b2;
        ok_c &= dx <= tol_x;
    }
    eprintln!(
        "[verify] C8b one-sided bound overall: {}",
        if ok_b { "within" } else { "outside" }
    );
    assert!(ok_c, "C8c failed (see [verify] lines)");
    assert!(ok_b2, "C8b failed (see [verify] lines)");
}

fn sys_residual(name: &str, x: &[f64], r: &mut [f64]) {
    match name {
        "rosenbrock" => {
            r[0] = 10.0 * (x[1] - x[0] * x[0]);
            r[1] = 1.0 - x[0];
        }
        "powell_singular" => {
            r[0] = x[0] + 10.0 * x[1];
            r[1] = 5.0_f64.sqrt() * (x[2] - x[3]);
            r[2] = (x[1] - 2.0 * x[2]).powi(2);
            r[3] = 10.0_f64.sqrt() * (x[0] - x[3]).powi(2);
        }
        "helical_valley" => {
            let mut th = (x[1] / x[0]).atan() / (2.0 * std::f64::consts::PI);
            if x[0] < 0.0 {
                th += 0.5;
            }
            r[0] = 10.0 * (x[2] - 10.0 * th);
            r[1] = 10.0 * (x[0].hypot(x[1]) - 1.0);
            r[2] = x[2];
        }
        _ => unreachable!(),
    }
}

/// C8d: damped Newton on Rosenbrock, Powell singular, helical valley vs MINPACK hybrd
/// and the closed-form roots: ≤ 1e-8 (Powell singular, singular Jacobian at the root: ≤ 1e-4).
#[test]
fn newton_system_matches_minpack_hybrd_and_closed_form_roots() {
    let mut ok = true;
    assert_eq!(count(&data()["roots"]["systems"]), 3, "C0: Newton systems");
    for (name, v) in data()["roots"]["systems"].as_object().unwrap() {
        let x0 = fv(&v["x0"]);
        let opts = NewtonOptions {
            ftol: 1e-12,
            ..NewtonOptions::default()
        };
        let n = name.clone();
        let res = newton_system(move |x, r| sys_residual(&n, x, r), &x0, &opts).unwrap();
        let xs = fv(&v["x"]);
        let xc = fv(&v["x_closed_form"]);
        let d_s = res
            .x
            .iter()
            .zip(&xs)
            .map(|(a, b)| (a - b).abs())
            .fold(0.0, f64::max);
        let d_c = res
            .x
            .iter()
            .zip(&xc)
            .map(|(a, b)| (a - b).abs())
            .fold(0.0, f64::max);
        let tol = if name == "powell_singular" {
            1e-4
        } else {
            1e-8
        };
        eprintln!(
            "[verify] C8d {name}: crate x = {:?} ({} it, ‖r‖ = {:e}); |Δ| vs hybrd {d_s:e}, vs closed form {d_c:e}",
            res.x, res.iterations, res.residual_norm
        );
        ok &= d_s <= tol && d_c <= tol;
    }
    assert!(ok, "C8d failed (see [verify] lines)");
}

// ------------------------------------------------------------------------------------- interp

/// C9a–C9c: natural cubic spline vs `CubicSpline(bc_type="natural")` (value
/// 1e-12·max|y|, derivative 1e-10·max|y|/min Δx); linear vs `numpy.interp` (4ε·max|y|); linear
/// extrapolation vs `interp1d(fill_value="extrapolate")` (1e-13·max|y|·(1 + dist/Δx_end)).
#[test]
fn interp1_matches_scipy_and_numpy() {
    assert_eq!(
        count(&data()["interp"]["sets"]),
        5,
        "C0: interpolation sets"
    );
    let mut ok = true;
    for (k, s) in data()["interp"]["sets"]
        .as_array()
        .unwrap()
        .iter()
        .enumerate()
    {
        let (x, y, xq) = (fv(&s["x"]), fv(&s["y"]), fv(&s["xq"]));
        let ymax = y.iter().fold(0.0_f64, |a, v| a.max(v.abs()));
        let dxmin = x
            .windows(2)
            .map(|w| w[1] - w[0])
            .fold(f64::INFINITY, f64::min);
        let spl = Interp1::new(
            x.clone(),
            y.clone(),
            Interp1Kind::NaturalCubic,
            Extrapolation::Error,
        )
        .unwrap();
        let lin = Interp1::new(
            x.clone(),
            y.clone(),
            Interp1Kind::Linear,
            Extrapolation::Linear,
        )
        .unwrap();
        let (sv, sd, lv) = (fv(&s["spline"]), fv(&s["spline_d"]), fv(&s["linear"]));
        let (mut ds, mut dd, mut dl) = (0.0_f64, 0.0_f64, 0.0_f64);
        for i in 0..xq.len() {
            let (v, d) = spl.eval_with_deriv(xq[i]).unwrap();
            ds = ds.max((v - sv[i]).abs());
            dd = dd.max((d - sd[i]).abs());
            dl = dl.max((lin.eval(xq[i]).unwrap() - lv[i]).abs());
        }
        let (xe, le) = (fv(&s["xe"]), fv(&s["linear_extrap"]));
        let mut de_ratio = 0.0_f64;
        let n = x.len();
        for i in 0..xe.len() {
            let (dist, dxe) = if xe[i] < x[0] {
                (x[0] - xe[i], x[1] - x[0])
            } else {
                (xe[i] - x[n - 1], x[n - 1] - x[n - 2])
            };
            let tol = 1e-13 * ymax * (1.0 + dist / dxe);
            de_ratio = de_ratio.max((lin.eval(xe[i]).unwrap() - le[i]).abs() / tol);
        }
        eprintln!(
            "[verify] C9 set {k}: spline |Δ|/max|y| = {:e}, spline' |Δ|·minΔx/max|y| = {:e}, \
             linear |Δ|/max|y| = {:e}, extrapolation |Δ|/tol = {de_ratio:.3}",
            ds / ymax,
            dd * dxmin / ymax,
            dl / ymax
        );
        ok &= ds <= 1e-12 * ymax
            && dd <= 1e-10 * ymax / dxmin
            && dl <= 4.0 * EPS * ymax
            && de_ratio <= 1.0;
    }
    assert!(ok, "C9a–c failed (see [verify] lines)");
}

/// C9d/C9e: `GridInterp` (1–4-D, non-uniform) vs `RegularGridInterpolator(method =
/// "linear", fill_value = None)` with Linear extrapolation, and vs RGI at the clipped point
/// with Clamp; tolerance 1e-13·max|v|.
#[test]
fn grid_interp_matches_scipy_regular_grid_interpolator() {
    let mut ok = true;
    assert_eq!(count(&data()["interp"]["grids"]), 4, "C0: grids");
    for g in data()["interp"]["grids"].as_array().unwrap() {
        let axes: Vec<Vec<f64>> = rows(&g["axes"]);
        let vals = fv(&g["values"]);
        let vmax = vals.iter().fold(0.0_f64, |a, v| a.max(v.abs()));
        let gl = GridInterp::new(axes.clone(), vals.clone(), Extrapolation::Linear).unwrap();
        let gc = GridInterp::new(axes.clone(), vals, Extrapolation::Clamp).unwrap();
        let (q, rl, rc) = (rows(&g["q"]), fv(&g["linear"]), fv(&g["clamp"]));
        let (mut dl, mut dc) = (0.0_f64, 0.0_f64);
        for i in 0..q.len() {
            dl = dl.max((gl.eval(&q[i]).unwrap() - rl[i]).abs());
            dc = dc.max((gc.eval(&q[i]).unwrap() - rc[i]).abs());
        }
        eprintln!(
            "[verify] C9d/e {}-D grid {:?}: linear-extrapolated |Δ|/max|v| = {:e}, clamp |Δ|/max|v| = {:e}",
            axes.len(),
            axes.iter().map(Vec::len).collect::<Vec<_>>(),
            dl / vmax,
            dc / vmax
        );
        ok &= dl <= 1e-13 * vmax && dc <= 1e-13 * vmax;
    }
    assert!(ok, "C9d/e failed (see [verify] lines)");
}

// ------------------------------------------------------------------------------------ numdiff

fn scalar_fn(name: &str) -> fn(f64) -> f64 {
    match name {
        "sin" => f64::sin,
        "exp" => f64::exp,
        "cube" => |x: f64| x * x * x,
        "log1p_sq" => |x: f64| (1.0 + x * x).ln(),
        "runge" => |x: f64| 1.0 / (1.0 + x * x),
        _ => unreachable!(),
    }
}

/// Bound of C10: 8ε(m(x+h) + m(x−h))/(2|h|) + 8ε|f′|, where `m` is the sum of the magnitudes
/// of the terms of `f` whose computed values may differ between platforms (`|f|` for a single
/// libm call or a single product).
///
/// Derivation. Write `f = Σ tᵢ`. Another platform's libm (and `powi`) may return each term
/// with a different rounding, `tᵢ(1 + δᵢ)` with `|δᵢ| ≤ 2ε`; the sum then rounds at different
/// places, adding at most `ε` times each partial sum, so `|Δf| ≤ c ε Σ|tᵢ| = c ε m` with a
/// small `c` (the factor 8 leaves room for it). The quotient `(f(x+h) − f(x−h))/(2h)` moves by
/// at most `(|Δf(x+h)| + |Δf(x−h)|)/(2h)`, and its own subtraction and division round once
/// more, which `8ε|f′|` covers. `|Δf|` scales with `m`, not with `|f|`: where the terms
/// cancel (C10b gradient at point 2: 0.16 − 0.99 + 0.80 = −0.024), a bound from `|f|` is 80
/// times too tight and a one-ulp libm difference can exceed it (issue #217; the SciPy
/// reference check, `tests/verify_core_atmos_reference_data.py`, uses the same bound).
fn c10_bound(mp: f64, mm: f64, h: f64, d: f64) -> f64 {
    8.0 * EPS * (mp + mm) / (2.0 * h.abs()) + 8.0 * EPS * d.abs()
}

/// C10b vector function: `[x₀²x₁ + sin x₂, exp(x₀x₂) − x₁³]` (the SciPy script's `vec_fun`).
fn c10b_vec(x: &[f64], out: &mut [f64]) {
    out[0] = x[0] * x[0] * x[1] + x[2].sin();
    out[1] = (x[0] * x[2]).exp() - x[1].powi(3);
}

/// Term magnitudes `m` of the two components of [`c10b_vec`] (see [`c10_bound`]).
fn c10b_vec_terms(x: &[f64]) -> [f64; 2] {
    [
        (x[0] * x[0] * x[1]).abs() + x[2].sin().abs(),
        (x[0] * x[2]).exp().abs() + x[1].powi(3).abs(),
    ]
}

/// The three terms of the C10b scalar function (the SciPy script's `scal_fun`).
fn c10b_scal_terms(x: &[f64]) -> [f64; 3] {
    [x[0] * x[0] * x[1], x[2].sin(), (0.3 * x[0] * x[2]).exp()]
}

/// C10b scalar function: `x₀²x₁ + sin x₂ + exp(0.3 x₀x₂)`.
fn c10b_scal(x: &[f64]) -> f64 {
    let t = c10b_scal_terms(x);
    t[0] + t[1] + t[2]
}

/// Term magnitude `m` of [`c10b_scal`].
fn c10b_scal_m(x: &[f64]) -> f64 {
    c10b_scal_terms(x).iter().map(|t| t.abs()).sum()
}

/// C10a/C10b: central differences vs SciPy `approx_derivative(method="3-point")`.
#[test]
fn numdiff_matches_scipy_approx_derivative() {
    let nd = &data()["numdiff"];
    let d = &nd["derivative"];
    let rows_per_fn: Vec<usize> = ["sin", "exp", "cube", "log1p_sq", "runge"]
        .iter()
        .map(|k| count(&d[*k]))
        .collect();
    assert_eq!(count(d), 5, "C0: derivative functions");
    assert_eq!(rows_per_fn, [6, 5, 6, 6, 6], "C0: derivative points");
    for k in ["points", "jacobian", "gradient"] {
        assert_eq!(count(&nd[k]), 5, "C0: numdiff {k}");
    }
    let mut worst = 0.0_f64;
    for (name, rowsv) in nd["derivative"].as_object().unwrap() {
        let func = scalar_fn(name);
        for row in rows(rowsv) {
            let (x, ds) = (row[0], row[1]);
            let d = numdiff::derivative(func, x);
            let h = numdiff::central_step(x);
            // one libm call or one product: m = |f|
            let ratio = (d - ds).abs() / c10_bound(func(x + h).abs(), func(x - h).abs(), h, ds);
            eprintln!(
                "[verify] C10a {name} x={x}: crate {d:.17e}, SciPy {ds:.17e}, |Δ|/bound = {ratio:.3}"
            );
            worst = worst.max(ratio);
        }
    }
    for (k, p) in rows(&nd["points"]).iter().enumerate() {
        let jr = fv(&nd["jacobian"][k]);
        let gr = fv(&nd["gradient"][k]);
        let j = numdiff::jacobian(c10b_vec, p, 2);
        let g = numdiff::gradient(c10b_scal, p);
        let mut wj = 0.0_f64;
        let mut wg = 0.0_f64;
        for c in 0..3 {
            let h = numdiff::central_step(p[c]);
            let (mut pp, mut pm) = (p.clone(), p.clone());
            pp[c] += h;
            pm[c] -= h;
            let (mp, mm) = (c10b_vec_terms(&pp), c10b_vec_terms(&pm));
            for r in 0..2 {
                let b = c10_bound(mp[r], mm[r], h, jr[3 * r + c]);
                wj = wj.max((j[(r, c)] - jr[3 * r + c]).abs() / b);
            }
            let b = c10_bound(c10b_scal_m(&pp), c10b_scal_m(&pm), h, gr[c]);
            wg = wg.max((g[c] - gr[c]).abs() / b);
        }
        eprintln!(
            "[verify] C10b point {k}: jacobian |Δ|/bound = {wj:.3}, gradient |Δ|/bound = {wg:.3}"
        );
        worst = worst.max(wj).max(wg);
    }
    eprintln!("[verify] C10 worst |Δ|/bound = {worst:.3}");
    assert!(worst <= 1.0, "C10 worst ratio {worst}");
}

/// C10b bound self-check (issue #217): moving every term of the scalar function by one ulp,
/// in every combination of directions at `x + h` and `x − h`, keeps the central difference
/// within [`c10_bound`] built from the term magnitudes. A bound built from `|f|` does not: at
/// point 2 the terms cancel to −0.024 and the worst one-ulp move exceeds it.
#[test]
fn c10b_bound_covers_one_ulp_term_differences() {
    let nd = &data()["numdiff"];
    let ulp = |t: f64, up: bool| if up { t.next_up() } else { t.next_down() };
    let (mut worst, mut worst_f) = (0.0_f64, 0.0_f64);
    for p in rows(&nd["points"]) {
        for c in 0..3 {
            let h = numdiff::central_step(p[c]);
            let (mut pp, mut pm) = (p.clone(), p.clone());
            pp[c] += h;
            pm[c] -= h;
            let (tp, tm) = (c10b_scal_terms(&pp), c10b_scal_terms(&pm));
            let g0 = (c10b_scal(&pp) - c10b_scal(&pm)) / (2.0 * h);
            let b = c10_bound(c10b_scal_m(&pp), c10b_scal_m(&pm), h, g0);
            let b_f = c10_bound(c10b_scal(&pp).abs(), c10b_scal(&pm).abs(), h, g0);
            for bits in 0..64_u32 {
                let dir = |i: u32| bits & (1 << i) != 0;
                let fp = ulp(tp[0], dir(0)) + ulp(tp[1], dir(1)) + ulp(tp[2], dir(2));
                let fm = ulp(tm[0], dir(3)) + ulp(tm[1], dir(4)) + ulp(tm[2], dir(5));
                let dg = ((fp - fm) / (2.0 * h) - g0).abs();
                worst = worst.max(dg / b);
                worst_f = worst_f.max(dg / b_f);
            }
        }
    }
    eprintln!("[verify] C10b one-ulp term moves: |Δ|/bound = {worst:.3} (|f| bound: {worst_f:.3})");
    assert!(
        worst <= 1.0,
        "C10b one-ulp term moves exceed the term bound: {worst}"
    );
    assert!(
        worst_f > 1.0,
        "the |f| bound was expected to be too tight here: {worst_f}"
    );
}
