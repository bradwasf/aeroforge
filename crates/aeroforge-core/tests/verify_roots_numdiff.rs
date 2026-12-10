//! Independent verification of `roots` (Brent, damped Newton / Levenberg–Marquardt) and
//! `numdiff` (central differences, step rule).
//!
//! References: an independent bisection solver written here (run to an exhausted f64
//! bracket), analytic roots, residuals recomputed by the test, analytic derivatives, and
//! a-priori truncation/rounding error bounds.
#![allow(clippy::float_cmp)]

mod common;

use aeroforge_core::CoreError;
use aeroforge_core::numdiff::*;
use aeroforge_core::roots::*;
use common::EPS;
use nalgebra::DMatrix;

/// Independent oracle: plain bisection until the bracket cannot be split in f64.
fn bisect(f: &dyn Fn(f64) -> f64, mut a: f64, mut b: f64) -> f64 {
    let mut fa = f(a);
    loop {
        let m = 0.5 * (a + b);
        if m <= a.min(b) || m >= a.max(b) {
            return m;
        }
        let fm = f(m);
        if fm == 0.0 {
            return m;
        }
        if (fm < 0.0) == (fa < 0.0) {
            a = m;
            fa = fm;
        } else {
            b = m;
        }
    }
}

#[test]
fn v_roots_brent_vs_independent_bisection() {
    // Contract (brent docs): |root − x*| ≤ 2·tol1 = 4ε|root| + xtol. Reference x* from the
    // bisection oracle (exact to the last representable bracket; its own error ≤ 1 ulp, added).
    #[allow(clippy::type_complexity)]
    let cases: Vec<(&str, Box<dyn Fn(f64) -> f64>, f64, f64)> = vec![
        ("cos x − x", Box::new(|x: f64| x.cos() - x), 0.0, 1.0),
        (
            "x³−2x−5",
            Box::new(|x: f64| x * x * x - 2.0 * x - 5.0),
            2.0,
            3.0,
        ),
        (
            "(x−1)³ triple root",
            Box::new(|x: f64| (x - 1.0).powi(3)),
            -2.0,
            3.5,
        ),
        (
            "x^(1/9)-like",
            Box::new(|x: f64| x.signum() * x.abs().powf(1.0 / 9.0) - 0.5),
            -1.0,
            1.0,
        ),
        (
            "step at 1/3",
            Box::new(|x: f64| if x < 1.0 / 3.0 { -1.0 } else { 1.0 }),
            0.0,
            1.0,
        ),
        ("tiny root", Box::new(|x: f64| x - 1e-300), -1.0, 1.0),
        (
            "reversed bracket",
            Box::new(|x: f64| x.exp() - 2.0),
            3.0,
            -3.0,
        ),
        (
            "flat-steep",
            Box::new(|x: f64| (20.0 * (x - 0.7)).tanh().powi(3)),
            0.0,
            10.0,
        ),
        ("1e8 scale", Box::new(|x: f64| x * x - 2e16), 0.0, 1e9),
    ];
    for (name, f, a, b) in cases {
        for xtol in [1e-6, 1e-12, 1e-300] {
            let r = brent(&f, a, b, xtol, 2000).unwrap_or_else(|e| panic!("{name}: {e}"));
            let xs = bisect(&f, a, b);
            let err = (r.root - xs).abs();
            let bound = 4.0 * EPS * r.root.abs() + xtol + EPS * xs.abs();
            if xtol == 1e-12 {
                eprintln!(
                    "[verify] roots brent {name} (xtol 1e-12): |root − bisection| = {err:e}, iterations {}",
                    r.iterations
                );
            }
            assert!(err <= bound, "{name} xtol {xtol}: err {err:e} > {bound:e}");
        }
    }
}

#[test]
fn v_roots_brent_edge_cases() {
    // Root exactly at either endpoint, including −0.0 values; both endpoints roots.
    assert_eq!(brent(|x| x, 0.0, 1.0, 1e-12, 10).unwrap().root, 0.0);
    assert_eq!(brent(|x| x - 1.0, -1.0, 1.0, 1e-12, 10).unwrap().root, 1.0);
    assert_eq!(brent(|x| -x, -0.0, 1.0, 1e-12, 10).unwrap().iterations, 0);
    assert!(brent(|x: f64| x * (x - 1.0), 0.0, 1.0, 1e-12, 10).is_ok());
    // a == b: no bracket.
    assert!(matches!(
        brent(|x| x - 5.0, 1.0, 1.0, 1e-12, 10),
        Err(CoreError::BadBracket { .. })
    ));
    // Bad inputs.
    assert!(brent(|x| x, -1.0, 1.0, 0.0, 10).is_err());
    assert!(brent(|x| x, -1.0, 1.0, f64::NAN, 10).is_err());
    assert!(brent(|x| x, f64::NEG_INFINITY, 1.0, 1e-9, 10).is_err());
    // NaN inside the bracket → InvalidInput (not Ok).
    assert!(matches!(
        brent(
            |x: f64| if x > 0.2 && x < 0.9 {
                f64::NAN
            } else {
                x - 0.5
            },
            0.0,
            1.0,
            1e-12,
            100
        ),
        Err(CoreError::InvalidInput(_))
    ));
    // max_iter = 0 with a non-converged bracket → NoConvergence.
    assert!(matches!(
        brent(|x| x - 0.3, 0.0, 1.0, 1e-12, 0),
        Err(CoreError::NoConvergence { .. })
    ));
}

fn residual_norm(f: &mut dyn FnMut(&[f64], &mut [f64]), x: &[f64]) -> f64 {
    let mut r = vec![0.0; x.len()];
    f(x, &mut r);
    r.iter().map(|v| v * v).sum::<f64>().sqrt()
}

#[test]
fn v_roots_newton_lm_standard_problems() {
    // Standard nonlinear-system test problems (Moré, Garbow & Hillstrom 1981 definitions;
    // only the *definitions* are used — success is judged by recomputing ‖r(x)‖ here, never by
    // comparing to published solution digits).
    // Spec: Ok and recomputed ‖r(x)‖ ≤ ftol = 1e-10, for both methods.
    type Sys = Box<dyn FnMut(&[f64], &mut [f64])>;
    #[allow(clippy::type_complexity)]
    let problems: Vec<(&str, fn() -> Sys, Vec<f64>)> = vec![
        (
            "Rosenbrock",
            || {
                Box::new(|x: &[f64], r: &mut [f64]| {
                    r[0] = 10.0 * (x[1] - x[0] * x[0]);
                    r[1] = 1.0 - x[0];
                })
            },
            vec![-1.2, 1.0],
        ),
        (
            "Powell badly scaled",
            || {
                Box::new(|x: &[f64], r: &mut [f64]| {
                    r[0] = 1e4 * x[0] * x[1] - 1.0;
                    r[1] = (-x[0]).exp() + (-x[1]).exp() - 1.0001;
                })
            },
            vec![0.0, 1.0],
        ),
        (
            "Powell singular (singular J at root)",
            || {
                Box::new(|x: &[f64], r: &mut [f64]| {
                    r[0] = x[0] + 10.0 * x[1];
                    r[1] = 5f64.sqrt() * (x[2] - x[3]);
                    r[2] = (x[1] - 2.0 * x[2]).powi(2);
                    r[3] = 10f64.sqrt() * (x[0] - x[3]).powi(2);
                })
            },
            vec![3.0, -1.0, 0.0, 1.0],
        ),
        (
            "Helical valley",
            || {
                Box::new(|x: &[f64], r: &mut [f64]| {
                    // MGH definition: θ = atan(x2/x1)/(2π) (+ ½ if x1 < 0). (A first version used
                    // atan2/(2π), whose branch cut passes through the start point (−1, 0, 0) and
                    // made the test's own residual discontinuous there — a test bug, corrected.)
                    let th = (x[1] / x[0]).atan() / std::f64::consts::TAU
                        + if x[0] < 0.0 { 0.5 } else { 0.0 };
                    r[0] = 10.0 * (x[2] - 10.0 * th);
                    r[1] = 10.0 * (x[0].hypot(x[1]) - 1.0);
                    r[2] = x[2];
                })
            },
            vec![-1.0, 0.0, 0.0],
        ),
        (
            "rank-deficient consistent",
            || {
                Box::new(|x: &[f64], r: &mut [f64]| {
                    r[0] = x[0] + x[1] - 2.0;
                    r[1] = 2.0 * x[0] + 2.0 * x[1] - 4.0;
                })
            },
            vec![5.0, -7.0],
        ),
        (
            "sqrt with NaN region",
            || Box::new(|x: &[f64], r: &mut [f64]| r[0] = x[0].sqrt() - 0.1),
            vec![4.0],
        ),
    ];
    for (name, mk, x0) in problems {
        for method in [NewtonMethod::DampedNewton, NewtonMethod::LevenbergMarquardt] {
            let opts = NewtonOptions {
                method,
                ftol: 1e-10,
                max_iter: 200,
            };
            let res = newton_system(mk(), &x0, &opts);
            match res {
                Ok(r) => {
                    let rn = residual_norm(&mut *mk(), &r.x);
                    eprintln!(
                        "[verify] roots {name} {method:?}: ‖r‖ = {rn:e}, iterations {}, evals {}",
                        r.iterations, r.n_evals
                    );
                    assert!(rn <= 1e-10, "{name} {method:?}: ‖r‖ = {rn:e}");
                    assert_eq!(rn, r.residual_norm);
                }
                Err(e) => panic!("{name} {method:?}: {e}"),
            }
        }
    }
}

#[test]
fn v_roots_newton_no_root_and_bad_inputs() {
    // No real root (stationary point of ‖r‖ at x = 0) → NoConvergence, both methods.
    for method in [NewtonMethod::DampedNewton, NewtonMethod::LevenbergMarquardt] {
        let opts = NewtonOptions {
            method,
            ..Default::default()
        };
        let r = newton_system(
            |x: &[f64], r: &mut [f64]| r[0] = x[0] * x[0] + 1.0,
            &[0.3],
            &opts,
        );
        assert!(matches!(r, Err(CoreError::NoConvergence { .. })), "{r:?}");
        // Inconsistent rank-deficient linear system.
        let r = newton_system(
            |x: &[f64], r: &mut [f64]| {
                r[0] = x[0] + x[1] - 2.0;
                r[1] = x[0] + x[1] - 3.0;
            },
            &[0.0, 0.0],
            &opts,
        );
        assert!(matches!(r, Err(CoreError::NoConvergence { .. })), "{r:?}");
    }
    let o = NewtonOptions::default();
    let f = |x: &[f64], r: &mut [f64]| r[0] = x[0];
    assert!(newton_system(f, &[], &o).is_err());
    assert!(newton_system(f, &[f64::NAN], &o).is_err());
    assert!(
        newton_system(
            f,
            &[1.0],
            &NewtonOptions {
                ftol: f64::NAN,
                ..o
            }
        )
        .is_err()
    );
    assert!(newton_system(f, &[1.0], &NewtonOptions { max_iter: 0, ..o }).is_err());
    assert!(newton_system(|_: &[f64], r: &mut [f64]| r[0] = f64::NAN, &[1.0], &o).is_err());
}

#[test]
#[ignore = "defect D4: newton_system_with_jacobian panics (nalgebra dimension assertion) when the user Jacobian has the wrong shape (see validation/reports/core-verification.md)"]
fn v_roots_user_jacobian_wrong_shape_is_an_error_not_a_panic() {
    // AGENTS.md: no panics on user-reachable input paths. A 3×3 Jacobian for a 2-unknown
    // system is a user error that must come back as Err(InvalidInput).
    let r = std::panic::catch_unwind(|| {
        newton_system_with_jacobian(
            |x: &[f64], r: &mut [f64]| {
                r[0] = x[0] - 1.0;
                r[1] = x[1] - 2.0;
            },
            |_x: &[f64]| DMatrix::<f64>::identity(3, 3),
            &[0.0, 0.0],
            &NewtonOptions::default(),
        )
    });
    match r {
        Ok(res) => assert!(res.is_err(), "{res:?}"),
        Err(_) => panic!("newton_system_with_jacobian panicked on a wrong-shape Jacobian"),
    }
}

// ------------------------------------------------------------------------------------------
// numdiff
// ------------------------------------------------------------------------------------------

#[test]
fn v_numdiff_step_rule() {
    // Documented rule: h = ε^(1/3)·max(|x|, 1), rounded so that (x + h) − x == h exactly.
    let c = EPS.cbrt();
    for &x in &[
        0.0, -0.0, 1e-300, 0.5, -1.0, 1.0, 3.7, -1e5, 1e10, 1e300, -1e300,
    ] {
        let h = central_step(x);
        assert!(h > 0.0 && h.is_finite(), "x = {x}");
        assert_eq!((x + h) - x, h, "x = {x}");
        let rel = h / (c * x.abs().max(1.0));
        assert!((0.5..=2.0).contains(&rel), "x = {x}: h/nominal = {rel}");
    }
}

#[test]
fn v_numdiff_derivative_error_within_a_priori_bound() {
    // Bound for (f(x+h) − f(x−h))/(2h) with correctly rounded-ish f (≤ 1 ulp, i.e. ε|f|):
    // |E| ≤ h²·max|f‴|/6 + ε·max|f|/h + |f′|·ε|x|/h (the last term from x − h not being exact).
    // Neighbourhood maxima are bounded by evaluating at x ± h (monotone factors here).
    // Spec: measured error ≤ 2 × bound.
    let mut worst_ratio: f64 = 0.0;
    for &x in &[-20.0, -3.0, -0.5, 0.0, 0.3, 1.0, 7.0, 20.0, 1e3] {
        // f = exp(x/50) keeps the scale sensible for large x.
        let s = 1.0 / 50.0;
        let f = |t: f64| (s * t).exp();
        let h = central_step(x);
        let m = f(x + h).max(f(x - h));
        let bound = h * h * s.powi(3) * m / 6.0 + EPS * m / h + s * m * EPS * x.abs() / h;
        let err = (derivative(f, x) - s * f(x)).abs();
        worst_ratio = worst_ratio.max(err / bound);
        assert!(err <= 2.0 * bound, "x = {x}: err {err:e} bound {bound:e}");
    }
    eprintln!("[verify] numdiff derivative worst err/bound = {worst_ratio:.3}");
    // Documented limitation probe (not an assertion of correctness): the relative step makes
    // the error large for functions oscillating on a scale ≪ |x|.
    let x = 1e6;
    let err = (derivative(f64::sin, x) - x.cos()).abs();
    eprintln!(
        "[verify] numdiff derivative of sin at x=1e6 (h = {:e}): |error| = {err:e}",
        central_step(x)
    );
}

#[test]
fn v_numdiff_gradient_jacobian_hessian_vs_analytic() {
    // f(x) = exp(c·x) with c = [0.7, −0.4, 0.2]; ∇f = c f, H = c cᵀ f.
    // Gradient tolerance: per component the derivative bound above (h ≈ 6e-6, |x| ≤ 1):
    // h²|c|³f/6 + εf/h ≤ 1e-11·f·… → 1e-9 absolute with f ≤ e. Hessian: diagonal error
    // h²c⁴f/12 + 4εf/h² (h = ε^(1/4) ≈ 1.2e-4) ≈ 1.6e-9·… + 6e-8·f; off-diagonal similar ⇒
    // tolerance 2e-7 absolute (f ≤ 1.6 at the test point).
    let c = [0.7, -0.4, 0.2];
    let fx = |x: &[f64]| (c[0] * x[0] + c[1] * x[1] + c[2] * x[2]).exp();
    let x = [0.3, -0.8, 0.5];
    let f0 = fx(&x);
    let g = gradient(fx, &x);
    let h = hessian(fx, &x);
    let mut ge: f64 = 0.0;
    let mut he: f64 = 0.0;
    for i in 0..3 {
        ge = ge.max((g[i] - c[i] * f0).abs());
        for j in 0..3 {
            he = he.max((h[(i, j)] - c[i] * c[j] * f0).abs());
        }
    }
    assert_eq!(h, h.transpose());
    // Jacobian of F(x) = [x0 x1, sin x2, x0 + x1² + x2³] (m = 3, n = 3).
    let jf = |x: &[f64], out: &mut [f64]| {
        out[0] = x[0] * x[1];
        out[1] = x[2].sin();
        out[2] = x[0] + x[1] * x[1] + x[2].powi(3);
    };
    let j = jacobian(jf, &x, 3);
    let ja = DMatrix::from_row_slice(
        3,
        3,
        &[
            x[1],
            x[0],
            0.0,
            0.0,
            0.0,
            x[2].cos(),
            1.0,
            2.0 * x[1],
            3.0 * x[2] * x[2],
        ],
    );
    let je = (j - ja).abs().max();
    eprintln!(
        "[verify] numdiff gradient max err = {ge:e}; hessian max err = {he:e}; jacobian max err = {je:e}"
    );
    assert!(ge <= 1e-9 && he <= 2e-7 && je <= 1e-9);
    // Non-square Jacobian shape.
    let j23 = jacobian(
        |x: &[f64], o: &mut [f64]| o.copy_from_slice(&[x[0], x[1], x[0] * x[1]]),
        &[1.0, 2.0],
        3,
    );
    assert_eq!((j23.nrows(), j23.ncols()), (3, 2));
}
