//! Issue #26: trim's Levenberg–Marquardt iteration moved to `aeroforge_core::roots::
//! least_squares`. Reference: the former local implementation (`trim.rs` before the move),
//! reproduced verbatim below. Criterion (fixed before running): bit-identical iterates,
//! iteration counts and residual norms on every problem, converged or not; the only intended
//! difference is a non-finite residual at the start, which now stops at once with the start
//! as the last iterate (the old code then searched 30 damped steps from it and failed with
//! "no step reduces the residual" at the start as well).
use aeroforge_core::roots::{LeastSquaresOptions, least_squares};
use aeroforge_core::{CoreError, LeastSquaresStop};
use nalgebra::DVector;

struct OldFailure {
    x: Vec<f64>,
    residual: f64,
    iterations: usize,
    why: &'static str,
}

/// Verbatim copy of the removed `trim.rs::levenberg_marquardt`.
fn old_lm<F: Fn(&[f64], &mut [f64])>(
    f: F,
    x0: &[f64],
    m: usize,
    tol: f64,
    max_iter: usize,
) -> std::result::Result<(Vec<f64>, usize), OldFailure> {
    let n = x0.len();
    let mut x = x0.to_vec();
    let mut r = vec![0.0; m];
    f(&x, &mut r);
    let mut rn = DVector::from_column_slice(&r).norm();
    let mut mu = 1e-3;
    let mut xt = vec![0.0; n];
    let mut rt = vec![0.0; m];
    for it in 0..max_iter {
        if rn <= tol {
            return Ok((x, it));
        }
        let j = aeroforge_core::numdiff::jacobian(&f, &x, m);
        let rv = DVector::from_column_slice(&r);
        let jtj = j.transpose() * &j;
        let g = j.transpose() * rv;
        let mut improved = false;
        for _ in 0..30 {
            let mut a = jtj.clone();
            for i in 0..n {
                a[(i, i)] += mu * jtj[(i, i)] + mu * 1e-12 + 1e-300;
            }
            let delta = match a.clone().cholesky() {
                Some(c) => c.solve(&(-&g)),
                None => {
                    mu *= 4.0;
                    continue;
                }
            };
            for i in 0..n {
                xt[i] = x[i] + delta[i];
            }
            f(&xt, &mut rt);
            let rnt = DVector::from_column_slice(&rt).norm();
            if rnt.is_finite() && rnt < rn {
                x.copy_from_slice(&xt);
                r.copy_from_slice(&rt);
                rn = rnt;
                mu = (mu / 3.0).max(1e-15);
                improved = true;
                break;
            }
            mu *= 4.0;
        }
        if !improved {
            return Err(OldFailure {
                x,
                residual: rn,
                iterations: it,
                why: "no step reduces the residual",
            });
        }
    }
    if rn <= tol {
        Ok((x, max_iter))
    } else {
        Err(OldFailure {
            x,
            residual: rn,
            iterations: max_iter,
            why: "maximum iterations reached",
        })
    }
}

fn bits(v: &[f64]) -> Vec<u64> {
    v.iter().map(|x| x.to_bits()).collect()
}

type Res = Box<dyn Fn(&[f64], &mut [f64])>;

fn problems() -> Vec<(&'static str, Res, Vec<f64>, usize)> {
    vec![
        (
            "rosenbrock",
            Box::new(|x: &[f64], r: &mut [f64]| {
                r[0] = 10.0 * (x[1] - x[0] * x[0]);
                r[1] = 1.0 - x[0];
            }),
            vec![-1.2, 1.0],
            2,
        ),
        (
            "inconsistent",
            Box::new(|x: &[f64], r: &mut [f64]| {
                r[0] = x[0] - 1.0;
                r[1] = x[0] - 3.0;
            }),
            vec![7.0],
            2,
        ),
        (
            "exponential fit (overdetermined)",
            Box::new(|x: &[f64], r: &mut [f64]| {
                for (i, ri) in r.iter_mut().enumerate() {
                    let t = i as f64 * 0.25;
                    *ri = x[0] * (x[1] * t).exp() - 2.0 * (-0.7 * t).exp();
                }
            }),
            vec![1.0, 0.0],
            9,
        ),
        (
            "underdetermined sphere",
            Box::new(|x: &[f64], r: &mut [f64]| {
                r[0] = x[0] * x[0] + x[1] * x[1] + x[2] * x[2] - 4.0;
            }),
            vec![0.3, -0.2, 0.9],
            1,
        ),
        (
            "trim-like (more unknowns than equations)",
            Box::new(|x: &[f64], r: &mut [f64]| {
                r[0] = x[0].sin() * x[2] - 0.3 + 0.01 * x[3];
                r[1] = x[1].cos() * x[2] - 0.9 - 0.02 * x[3] * x[3];
                r[2] = x[0] - x[1] + 0.1 * x[2] * x[3];
            }),
            vec![0.1, 0.1, 1.0, 0.0],
            3,
        ),
    ]
}

#[test]
fn core_least_squares_reproduces_the_former_trim_solver_bit_for_bit() {
    let mut n = 0;
    for (name, f, x0, m) in problems() {
        for (tol, max_iter) in [(1e-12, 200), (1e-10, 3), (1e-14, 1), (1e-9, 50)] {
            let old = old_lm(&f, &x0, m, tol, max_iter);
            let new = least_squares(
                &f,
                &x0,
                m,
                &LeastSquaresOptions {
                    ftol: tol,
                    max_iter,
                },
            );
            match (old, new) {
                (Ok((x, it)), Ok(s)) => {
                    assert_eq!(bits(&x), bits(&s.x), "{name}");
                    assert_eq!(it, s.iterations, "{name}");
                }
                (
                    Err(o),
                    Err(CoreError::LeastSquaresStopped {
                        stop,
                        iterations,
                        residual,
                        last_iterate,
                    }),
                ) => {
                    assert_eq!(bits(&o.x), bits(&last_iterate), "{name}");
                    assert_eq!(o.iterations, iterations, "{name}");
                    assert_eq!(o.residual.to_bits(), residual.to_bits(), "{name}");
                    assert_eq!(o.why, stop.to_string(), "{name}");
                }
                (o, s) => panic!(
                    "{name} tol {tol} max_iter {max_iter}: old {:?} vs new {s:?}",
                    o.map(|v| v.0).map_err(|e| e.why)
                ),
            }
            n += 1;
        }
    }
    assert_eq!(n, 20);
}

#[test]
fn non_finite_start_stops_at_once_with_the_start() {
    let f = |x: &[f64], r: &mut [f64]| r[0] = (x[0] - 2.0).sqrt();
    let old = old_lm(f, &[1.0], 1, 1e-10, 10).err().unwrap();
    assert_eq!(old.x, vec![1.0]); // the old solver also failed at the start
    let new = least_squares(
        f,
        &[1.0],
        1,
        &LeastSquaresOptions {
            ftol: 1e-10,
            max_iter: 10,
        },
    );
    assert!(matches!(new, Err(CoreError::LeastSquaresStopped {
        stop: LeastSquaresStop::NonFiniteStart, ref last_iterate, .. }) if last_iterate == &vec![1.0]));
}
