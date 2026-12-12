//! Root finding: Brent's bracketing method for scalar equations and damped Newton /
//! Levenberg–Marquardt for square nonlinear systems. Algorithms: `docs/modules/core.md` §5.

use crate::numdiff;
use crate::{CoreError, Result};
use nalgebra::{DMatrix, DVector};

/// Result of [`brent`].
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct RootResult {
    /// Root estimate.
    pub root: f64,
    /// `f(root)`.
    pub f_root: f64,
    /// Iterations (function evaluations after the two endpoint evaluations).
    pub iterations: usize,
}

/// Brent's method: find `x ∈ [a, b]` with `f(x) = 0` given `f(a)·f(b) ≤ 0`.
///
/// Combines bisection, secant and inverse quadratic interpolation; each iteration keeps a
/// bracket `[b, c]` with a sign change, and falls back to bisection whenever interpolation would
/// not shrink it fast enough, so convergence is guaranteed. Terminates when the half-bracket
/// `|c − b|/2 ≤ tol1 = 2ε|b| + xtol/2`; the returned root then satisfies
/// `|root − x*| ≤ 2·tol1` for the bracketed root `x*`.
///
/// Errors: `InvalidInput` (`xtol ≤ 0`, non-finite endpoints or `f` values),
/// `BadBracket` (no sign change), `NoConvergence` after `max_iter` iterations.
// `a == c` is an exact identity test (c was copied from a), not a tolerance comparison.
#[allow(clippy::float_cmp)]
pub fn brent<F: FnMut(f64) -> f64>(
    mut f: F,
    a: f64,
    b: f64,
    xtol: f64,
    max_iter: usize,
) -> Result<RootResult> {
    if !(xtol > 0.0 && a.is_finite() && b.is_finite()) {
        return Err(CoreError::InvalidInput(
            "brent needs finite a, b and xtol > 0".into(),
        ));
    }
    let (mut a, mut b) = (a, b);
    let mut fa = f(a);
    let mut fb = f(b);
    if !(fa.is_finite() && fb.is_finite()) {
        return Err(CoreError::InvalidInput("f(a) or f(b) is not finite".into()));
    }
    if fa == 0.0 {
        return Ok(RootResult {
            root: a,
            f_root: 0.0,
            iterations: 0,
        });
    }
    if fb == 0.0 {
        return Ok(RootResult {
            root: b,
            f_root: 0.0,
            iterations: 0,
        });
    }
    if fa.signum() == fb.signum() {
        return Err(CoreError::BadBracket { fa, fb });
    }
    let mut c = a;
    let mut fc = fa;
    let mut d = b - a;
    let mut e = d;
    for iter in 0..=max_iter {
        if fb.signum() == fc.signum() {
            // Re-establish the bracket [b, c].
            c = a;
            fc = fa;
            d = b - a;
            e = d;
        }
        if fc.abs() < fb.abs() {
            // Make b the best estimate.
            a = b;
            b = c;
            c = a;
            fa = fb;
            fb = fc;
            fc = fa;
        }
        let tol1 = 2.0 * f64::EPSILON * b.abs() + 0.5 * xtol;
        let xm = 0.5 * (c - b);
        if xm.abs() <= tol1 || fb == 0.0 {
            return Ok(RootResult {
                root: b,
                f_root: fb,
                iterations: iter,
            });
        }
        if iter == max_iter {
            break;
        }
        if e.abs() >= tol1 && fa.abs() > fb.abs() {
            let s = fb / fa;
            let (mut p, mut q);
            if a == c {
                // Secant.
                p = 2.0 * xm * s;
                q = 1.0 - s;
            } else {
                // Inverse quadratic interpolation.
                let qq = fa / fc;
                let r = fb / fc;
                p = s * (2.0 * xm * qq * (qq - r) - (b - a) * (r - 1.0));
                q = (qq - 1.0) * (r - 1.0) * (s - 1.0);
            }
            if p > 0.0 {
                q = -q;
            } else {
                p = -p;
            }
            let min1 = 3.0 * xm * q - (tol1 * q).abs();
            let min2 = (e * q).abs();
            if 2.0 * p < min1.min(min2) {
                e = d;
                d = p / q;
            } else {
                d = xm;
                e = d;
            }
        } else {
            d = xm;
            e = d;
        }
        a = b;
        fa = fb;
        b += if d.abs() > tol1 { d } else { tol1.copysign(xm) };
        fb = f(b);
        if !fb.is_finite() {
            return Err(CoreError::InvalidInput(format!("f({b}) is not finite")));
        }
    }
    Err(CoreError::NoConvergence {
        iterations: max_iter,
        residual: fb.abs(),
    })
}

/// Step strategy for [`newton_system`].
#[derive(Debug, Clone, Copy, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
pub enum NewtonMethod {
    /// Newton step `J δ = −r` (LU) with backtracking line search on `‖r‖₂`; falls back to a
    /// Levenberg–Marquardt step if `J` is singular or the line search fails.
    DampedNewton,
    /// Levenberg–Marquardt: `(JᵀJ + μ·diag(JᵀJ)) δ = −Jᵀr` (Cholesky) with adaptive μ.
    LevenbergMarquardt,
}

/// Options for [`newton_system`].
#[derive(Debug, Clone, Copy, PartialEq, serde::Serialize, serde::Deserialize)]
pub struct NewtonOptions {
    /// Step strategy.
    pub method: NewtonMethod,
    /// Converged when `‖r‖₂ ≤ ftol` (residual units).
    pub ftol: f64,
    /// Maximum number of Jacobian evaluations (outer iterations).
    pub max_iter: usize,
}

impl Default for NewtonOptions {
    fn default() -> Self {
        Self {
            method: NewtonMethod::DampedNewton,
            ftol: 1e-10,
            max_iter: 100,
        }
    }
}

/// Result of [`newton_system`].
#[derive(Debug, Clone, PartialEq)]
pub struct NewtonResult {
    /// Solution.
    pub x: Vec<f64>,
    /// Outer iterations (Jacobian evaluations).
    pub iterations: usize,
    /// Final residual 2-norm `‖r(x)‖₂`.
    pub residual_norm: f64,
    /// Residual function evaluations (including those for finite-difference Jacobians).
    pub n_evals: usize,
}

/// Solve the square system `r(x) = 0` (`f(x, r)` writes `n = x0.len()` residuals) with a
/// central-difference Jacobian ([`numdiff::jacobian`]).
///
/// Errors: `InvalidInput` (empty or non-finite `x0`, bad options, non-finite residual at `x0`),
/// `NoConvergence` (max_iter reached, or no step reduces `‖r‖₂`, e.g. at a stationary point of
/// `‖r‖₂` that is not a root).
pub fn newton_system<F: FnMut(&[f64], &mut [f64])>(
    mut f: F,
    x0: &[f64],
    opts: &NewtonOptions,
) -> Result<NewtonResult> {
    let n = x0.len();
    let mut jac = |x: &[f64], f: &mut F| numdiff::jacobian(f, x, n);
    solve_system(&mut f, &mut jac, 2 * n, x0, opts)
}

/// As [`newton_system`] with a user-supplied Jacobian `jac(x) → n × n` matrix.
/// Additionally returns `InvalidInput` if `jac` returns a matrix that is not `n × n`.
pub fn newton_system_with_jacobian<F, J>(
    mut f: F,
    mut jac: J,
    x0: &[f64],
    opts: &NewtonOptions,
) -> Result<NewtonResult>
where
    F: FnMut(&[f64], &mut [f64]),
    J: FnMut(&[f64]) -> DMatrix<f64>,
{
    let mut j = |x: &[f64], _f: &mut F| jac(x);
    solve_system(&mut f, &mut j, 0, x0, opts)
}

/// Options for [`least_squares`].
#[derive(Debug, Clone, Copy, PartialEq, serde::Serialize, serde::Deserialize)]
pub struct LeastSquaresOptions {
    /// Converged when `‖r‖₂ ≤ ftol` (residual units).
    pub ftol: f64,
    /// Maximum number of Jacobian evaluations (outer iterations).
    pub max_iter: usize,
}

impl Default for LeastSquaresOptions {
    fn default() -> Self {
        Self {
            ftol: 1e-10,
            max_iter: 100,
        }
    }
}

/// Converged result of [`least_squares`].
#[derive(Debug, Clone, PartialEq)]
pub struct LeastSquaresResult {
    /// Solution (`‖r(x)‖₂ ≤ ftol`).
    pub x: Vec<f64>,
    /// Outer iterations (Jacobian evaluations).
    pub iterations: usize,
    /// `‖r(x)‖₂`.
    pub residual_norm: f64,
}

/// Levenberg–Marquardt least squares for `m` residuals in `n = x0.len()` unknowns (`m` may
/// differ from `n`: over- and under-determined systems), with a central-difference Jacobian
/// ([`numdiff::jacobian`]).
///
/// Step: `(JᵀJ + μ diag(JᵀJ) + (μ·10⁻¹² + 10⁻³⁰⁰) I) δ = −Jᵀr` (Cholesky; Marquardt scaling,
/// the small identity term keeps the system positive definite where a column of `J` is zero),
/// accepted only if `‖r(x + δ)‖₂ < ‖r(x)‖₂`. Damping schedule: `μ₀ = 10⁻³`, `μ ← max(μ/3,
/// 10⁻¹⁵)` after an accepted step, `μ ← 4μ` after a rejected one, at most 30 trials per
/// iteration. Converged when `‖r‖₂ ≤ ftol` (nalgebra's Euclidean norm).
///
/// The solver never presents a non-converged point as a solution: stopping early is the error
/// [`CoreError::LeastSquaresStopped`] with the reason ([`crate::LeastSquaresStop`]), the
/// iteration count, the residual norm and the **last iterate** (the best point found, since
/// every accepted step lowers `‖r‖₂`), e.g. for a caller that explains the failure from the
/// state there. Reasons: `max_iter` reached; no step lowers `‖r‖₂` within 30 trials (a local
/// minimum of `‖r‖₂` above `ftol`, such as an inconsistent system); a non-finite residual at
/// `x0` (iterations 0, last iterate `x0`).
///
/// Errors: `InvalidInput` for an empty or non-finite `x0`, `m == 0`, `ftol ≤ 0` or NaN, or
/// `max_iter == 0`; `LeastSquaresStopped` as above.
pub fn least_squares<F: Fn(&[f64], &mut [f64])>(
    f: F,
    x0: &[f64],
    m: usize,
    opts: &LeastSquaresOptions,
) -> Result<LeastSquaresResult> {
    let n = x0.len();
    if n == 0
        || m == 0
        || x0.iter().any(|v| !v.is_finite())
        || opts.ftol.is_nan()
        || opts.ftol <= 0.0
        || opts.max_iter == 0
    {
        return Err(CoreError::InvalidInput(
            "least_squares needs non-empty finite x0, m > 0, ftol > 0, max_iter > 0".into(),
        ));
    }
    let stopped = |stop, iterations, residual, x: Vec<f64>| CoreError::LeastSquaresStopped {
        stop,
        iterations,
        residual,
        last_iterate: x,
    };
    let mut x = x0.to_vec();
    let mut r = vec![0.0; m];
    f(&x, &mut r);
    let mut rn = DVector::from_column_slice(&r).norm();
    if !rn.is_finite() {
        return Err(stopped(crate::LeastSquaresStop::NonFiniteStart, 0, rn, x));
    }
    let mut mu = 1e-3;
    let mut xt = vec![0.0; n];
    let mut rt = vec![0.0; m];
    for it in 0..opts.max_iter {
        if rn <= opts.ftol {
            return Ok(LeastSquaresResult {
                x,
                iterations: it,
                residual_norm: rn,
            });
        }
        let j = numdiff::jacobian(&f, &x, m);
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
            return Err(stopped(crate::LeastSquaresStop::NoDescent, it, rn, x));
        }
    }
    if rn <= opts.ftol {
        Ok(LeastSquaresResult {
            x,
            iterations: opts.max_iter,
            residual_norm: rn,
        })
    } else {
        Err(stopped(
            crate::LeastSquaresStop::MaxIterations,
            opts.max_iter,
            rn,
            x,
        ))
    }
}

fn norm2(v: &[f64]) -> f64 {
    v.iter().map(|x| x * x).sum::<f64>().sqrt()
}

fn solve_system<F, J>(
    f: &mut F,
    jac: &mut J,
    evals_per_jac: usize,
    x0: &[f64],
    opts: &NewtonOptions,
) -> Result<NewtonResult>
where
    F: FnMut(&[f64], &mut [f64]),
    J: FnMut(&[f64], &mut F) -> DMatrix<f64>,
{
    let n = x0.len();
    if n == 0
        || x0.iter().any(|v| !v.is_finite())
        || opts.ftol.is_nan()
        || opts.ftol <= 0.0
        || opts.max_iter == 0
    {
        return Err(CoreError::InvalidInput(
            "newton_system needs non-empty finite x0, ftol > 0, max_iter > 0".into(),
        ));
    }
    let mut x = x0.to_vec();
    let mut r = vec![0.0; n];
    let mut x_try = vec![0.0; n];
    let mut r_try = vec![0.0; n];
    f(&x, &mut r);
    let mut n_evals = 1;
    let mut phi = norm2(&r);
    if !phi.is_finite() {
        return Err(CoreError::InvalidInput("non-finite residual at x0".into()));
    }
    let mut mu = 1e-3;
    for it in 0..opts.max_iter {
        if phi <= opts.ftol {
            return Ok(NewtonResult {
                x,
                iterations: it,
                residual_norm: phi,
                n_evals,
            });
        }
        let jm = jac(&x, f);
        n_evals += evals_per_jac;
        if jm.nrows() != n || jm.ncols() != n {
            // A user-supplied Jacobian of the wrong shape would otherwise trip nalgebra's
            // dimension assertions (panic) in the LU solve / normal equations.
            return Err(CoreError::InvalidInput(format!(
                "Jacobian is {}x{}, expected {n}x{n}",
                jm.nrows(),
                jm.ncols()
            )));
        }
        let rv = DVector::from_column_slice(&r);
        let mut accepted = false;

        if opts.method == NewtonMethod::DampedNewton
            && let Some(delta) = jm.clone().lu().solve(&(-&rv))
            && delta.iter().all(|v| v.is_finite())
        {
            // Backtracking (Armijo on ‖r‖₂; the Newton direction has directional derivative
            // −‖r‖₂, so the condition is ‖r(x+λδ)‖ ≤ (1 − 1e-4 λ)‖r‖).
            let mut lam = 1.0;
            while lam >= 1e-10 {
                for i in 0..n {
                    x_try[i] = x[i] + lam * delta[i];
                }
                f(&x_try, &mut r_try);
                n_evals += 1;
                let phi_try = norm2(&r_try);
                if phi_try.is_finite() && phi_try <= (1.0 - 1e-4 * lam) * phi {
                    accepted = true;
                    break;
                }
                lam *= 0.5;
            }
        }

        if !accepted {
            // Levenberg–Marquardt step with Marquardt scaling; μ adapted ×10 / ÷10.
            let a = jm.transpose() * &jm;
            let g = jm.transpose() * &rv;
            let dmax = a.diagonal().iter().fold(0.0_f64, |m, v| m.max(*v));
            let floor = 1e-12 * dmax.max(1e-300);
            while mu <= 1e16 {
                let mut m = a.clone();
                for i in 0..n {
                    m[(i, i)] += mu * a[(i, i)].max(floor);
                }
                if let Some(ch) = m.cholesky() {
                    let delta = ch.solve(&(-&g));
                    for i in 0..n {
                        x_try[i] = x[i] + delta[i];
                    }
                    f(&x_try, &mut r_try);
                    n_evals += 1;
                    let phi_try = norm2(&r_try);
                    if phi_try.is_finite() && phi_try < phi {
                        accepted = true;
                        mu = (mu * 0.1).max(1e-12);
                        break;
                    }
                }
                mu *= 10.0;
            }
            if !accepted {
                return Err(CoreError::NoConvergence {
                    iterations: it + 1,
                    residual: phi,
                });
            }
        }
        std::mem::swap(&mut x, &mut x_try);
        std::mem::swap(&mut r, &mut r_try);
        phi = norm2(&r);
    }
    if phi <= opts.ftol {
        return Ok(NewtonResult {
            x,
            iterations: opts.max_iter,
            residual_norm: phi,
            n_evals,
        });
    }
    Err(CoreError::NoConvergence {
        iterations: opts.max_iter,
        residual: phi,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    type Case = (&'static str, Box<dyn Fn(f64) -> f64>, f64, f64, f64);

    fn brent_bound(root: f64, xtol: f64) -> f64 {
        // |root − x*| ≤ 2·tol1 = 4ε|b| + xtol (see brent docs).
        4.0 * f64::EPSILON * root.abs() + xtol
    }

    #[test]
    fn brent_known_roots() {
        // Analytic references:
        // x² − 2 → √2; eˣ − 3 → ln 3; cos x − 0 on [1, 2] → π/2;
        // x³ − 2x − 5 → Cardano: Δ = (q/2)² + (p/3)³ with p = −2, q = −5,
        // x = ∛(−q/2 + √Δ) + ∛(−q/2 − √Δ).
        let d = 6.25 + (-2.0f64 / 3.0).powi(3);
        let cardano = (2.5 + d.sqrt()).cbrt() + (2.5 - d.sqrt()).cbrt();
        let xtol = 1e-14;
        let cases: Vec<Case> = vec![
            ("sqrt2", Box::new(|x| x * x - 2.0), 0.0, 2.0, 2f64.sqrt()),
            (
                "ln3",
                Box::new(|x: f64| x.exp() - 3.0),
                -1.0,
                5.0,
                3f64.ln(),
            ),
            (
                "pi/2",
                Box::new(f64::cos),
                1.0,
                2.0,
                std::f64::consts::FRAC_PI_2,
            ),
            (
                "cubic",
                Box::new(|x: f64| x * x * x - 2.0 * x - 5.0),
                2.0,
                3.0,
                cardano,
            ),
        ];
        for (name, f, a, b, ex) in cases {
            let r = brent(f, a, b, xtol, 100).unwrap();
            let err = (r.root - ex).abs();
            eprintln!(
                "[measure] roots.brent {name}: |error| = {err:e}, {} iterations",
                r.iterations
            );
            assert!(err <= brent_bound(ex, xtol), "{name}");
        }
        // Root exactly at an endpoint.
        assert_eq!(brent(|x| x - 1.0, 1.0, 3.0, 1e-12, 10).unwrap().root, 1.0);
    }

    #[test]
    fn brent_errors() {
        assert!(matches!(
            brent(|x| x * x + 1.0, -1.0, 1.0, 1e-12, 50),
            Err(CoreError::BadBracket { .. })
        ));
        assert!(matches!(
            brent(|x: f64| x.exp() - 3.0, -10.0, 10.0, 1e-15, 2),
            Err(CoreError::NoConvergence { .. })
        ));
        assert!(brent(|x| x, -1.0, 1.0, 0.0, 10).is_err());
        assert!(brent(|x| x, f64::NAN, 1.0, 1e-9, 10).is_err());
    }

    #[test]
    fn newton_known_roots() {
        // Circle x² + y² = 4 ∩ line x = y → (√2, √2) (analytic);
        // r = (10(y − x²), 1 − x) → (1, 1) (Rosenbrock residual, analytic).
        let circle = |v: &[f64], r: &mut [f64]| {
            r[0] = v[0] * v[0] + v[1] * v[1] - 4.0;
            r[1] = v[0] - v[1];
        };
        let rosen = |v: &[f64], r: &mut [f64]| {
            r[0] = 10.0 * (v[1] - v[0] * v[0]);
            r[1] = 1.0 - v[0];
        };
        for method in [NewtonMethod::DampedNewton, NewtonMethod::LevenbergMarquardt] {
            let opts = NewtonOptions {
                method,
                ftol: 1e-12,
                max_iter: 200,
            };
            let s = newton_system(circle, &[1.0, 0.5], &opts).unwrap();
            let e1 = (s.x[0] - 2f64.sqrt())
                .abs()
                .max((s.x[1] - 2f64.sqrt()).abs());
            let s2 = newton_system(rosen, &[-1.2, 1.0], &opts).unwrap();
            let e2 = (s2.x[0] - 1.0).abs().max((s2.x[1] - 1.0).abs());
            eprintln!(
                "[measure] roots.newton {method:?}: circle err {e1:e} ({} it, |r|={:e}); rosenbrock err {e2:e} ({} it, |r|={:e})",
                s.iterations, s.residual_norm, s2.iterations, s2.residual_norm
            );
            // ‖r‖ ≤ 1e-12 and Jacobians are well conditioned at the roots (σ_min ≥ ~1), so the
            // solution error is ≲ 1e-12; tolerance 1e-10.
            assert!(s.residual_norm <= 1e-12 && e1 < 1e-10);
            assert!(s2.residual_norm <= 1e-12 && e2 < 1e-10);
        }
        // User Jacobian path.
        let jac = |v: &[f64]| DMatrix::from_row_slice(2, 2, &[2.0 * v[0], 2.0 * v[1], 1.0, -1.0]);
        let s = newton_system_with_jacobian(circle, jac, &[3.0, 1.0], &NewtonOptions::default())
            .unwrap();
        assert!((s.x[0] - 2f64.sqrt()).abs() < 1e-9);
        assert!(s.n_evals >= 1);
    }

    #[test]
    fn newton_non_convergence() {
        // x² + 1 = 0 has no real root: must report NoConvergence, not a fake solution.
        for method in [NewtonMethod::DampedNewton, NewtonMethod::LevenbergMarquardt] {
            let opts = NewtonOptions {
                method,
                ..Default::default()
            };
            let r = newton_system(|v, r| r[0] = v[0] * v[0] + 1.0, &[1.0], &opts);
            assert!(
                matches!(r, Err(CoreError::NoConvergence { .. })),
                "{method:?}: {r:?}"
            );
        }
        // Iteration budget exhausted.
        let opts = NewtonOptions {
            max_iter: 1,
            ..Default::default()
        };
        let r = newton_system(|v, r| r[0] = v[0].exp() - 1e6, &[0.0], &opts);
        assert!(matches!(
            r,
            Err(CoreError::NoConvergence { iterations: 1, .. })
        ));
        assert!(newton_system(|_, _| {}, &[], &NewtonOptions::default()).is_err());
    }
}
