//! Finite-difference derivatives: central first derivative, gradient, Jacobian and Hessian.
//!
//! Step selection (core.md §7): for a central difference the error is
//! `E(h) ≈ h²|f'''|/6 + ε|f|/h` (truncation + rounding of the two function values), minimised
//! at `h ∝ (3ε|f|/|f'''|)^(1/3)`. Without knowledge of `f'''` we use
//! `h = ε^(1/3) · max(|x|, 1)` (≈ 6.06e-6 for |x| ≤ 1), giving an error of order `ε^(2/3)`
//! (≈ 4e-11) relative to the function's scale. The `max(|x|,1)` factor makes the step relative
//! for large |x| (so `x + h ≠ x` in floating point) and absolute near zero. The step is then
//! rounded so that `(x + h) − x` is exactly representable.
//!
//! For the Hessian (second differences, error `h²|f''''|/12 + 4ε|f|/h²`) the analogous
//! choice is `h = ε^(1/4) · max(|x|, 1)`.

use nalgebra::{DMatrix, DVector};

/// Default central-difference step for coordinate value `x`: `ε^(1/3)·max(|x|, 1)`, adjusted to
/// be exactly representable as `(x + h) − x`.
pub fn central_step(x: f64) -> f64 {
    let h = f64::EPSILON.cbrt() * x.abs().max(1.0);
    (x + h) - x
}

fn hessian_step(x: f64) -> f64 {
    let h = f64::EPSILON.powf(0.25) * x.abs().max(1.0);
    (x + h) - x
}

/// Central difference `(f(x+h) − f(x−h)) / (2h)` with an explicit step `h`.
pub fn derivative_with_step<F: FnMut(f64) -> f64>(mut f: F, x: f64, h: f64) -> f64 {
    (f(x + h) - f(x - h)) / (2.0 * h)
}

/// Central-difference derivative of a scalar function with the default step
/// [`central_step`]. Two function evaluations.
pub fn derivative<F: FnMut(f64) -> f64>(f: F, x: f64) -> f64 {
    derivative_with_step(f, x, central_step(x))
}

/// Central-difference gradient of `f: Rⁿ → R` at `x`. `2n` evaluations.
pub fn gradient<F: FnMut(&[f64]) -> f64>(mut f: F, x: &[f64]) -> DVector<f64> {
    let mut xw = x.to_vec();
    let mut g = DVector::zeros(x.len());
    for i in 0..x.len() {
        let h = central_step(x[i]);
        xw[i] = x[i] + h;
        let fp = f(&xw);
        xw[i] = x[i] - h;
        let fm = f(&xw);
        xw[i] = x[i];
        g[i] = (fp - fm) / (2.0 * h);
    }
    g
}

/// Central-difference Jacobian `J_ij = ∂f_i/∂x_j` of `f: Rⁿ → Rᵐ` (`f(x, out)` writes `m`
/// values). Returns an `m × n` matrix. `2n` evaluations.
pub fn jacobian<F: FnMut(&[f64], &mut [f64])>(mut f: F, x: &[f64], m: usize) -> DMatrix<f64> {
    let n = x.len();
    let mut xw = x.to_vec();
    let mut fp = vec![0.0; m];
    let mut fm = vec![0.0; m];
    let mut j = DMatrix::zeros(m, n);
    for c in 0..n {
        let h = central_step(x[c]);
        xw[c] = x[c] + h;
        f(&xw, &mut fp);
        xw[c] = x[c] - h;
        f(&xw, &mut fm);
        xw[c] = x[c];
        for r in 0..m {
            j[(r, c)] = (fp[r] - fm[r]) / (2.0 * h);
        }
    }
    j
}

/// Central-difference Hessian of `f: Rⁿ → R` (symmetric `n × n`).
///
/// Diagonal: `(f(x+hᵢeᵢ) − 2f(x) + f(x−hᵢeᵢ))/hᵢ²`; off-diagonal:
/// `(f(++) − f(+−) − f(−+) + f(−−)) / (4 hᵢ hⱼ)`; steps `ε^(1/4)·max(|xᵢ|,1)`.
/// `1 + 2n + 4·n(n−1)/2` evaluations. Accuracy ≈ `√ε` relative (≈ 1e-8).
pub fn hessian<F: FnMut(&[f64]) -> f64>(mut f: F, x: &[f64]) -> DMatrix<f64> {
    let n = x.len();
    let mut xw = x.to_vec();
    let f0 = f(&xw);
    let hs: Vec<f64> = x.iter().map(|&v| hessian_step(v)).collect();
    let mut hm = DMatrix::zeros(n, n);
    for i in 0..n {
        xw[i] = x[i] + hs[i];
        let fp = f(&xw);
        xw[i] = x[i] - hs[i];
        let fm = f(&xw);
        xw[i] = x[i];
        hm[(i, i)] = (fp - 2.0 * f0 + fm) / (hs[i] * hs[i]);
        for j in 0..i {
            let mut e = [0.0; 4];
            for (k, (si, sj)) in [(1.0, 1.0), (1.0, -1.0), (-1.0, 1.0), (-1.0, -1.0)]
                .iter()
                .enumerate()
            {
                xw[i] = x[i] + si * hs[i];
                xw[j] = x[j] + sj * hs[j];
                e[k] = f(&xw);
            }
            xw[i] = x[i];
            xw[j] = x[j];
            let v = (e[0] - e[1] - e[2] + e[3]) / (4.0 * hs[i] * hs[j]);
            hm[(i, j)] = v;
            hm[(j, i)] = v;
        }
    }
    hm
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn central_difference_error_scaling_is_second_order() {
        // f = sin at x = 1: truncation error ≈ (h²/6)|cos 1| dominates for h ≥ 1e-3
        // (rounding ε/h ≤ 2e-13). Fitted slope of log|err| vs log h must be 2 ± 0.2.
        let hs = [1e-1, 5e-2, 2.5e-2, 1.25e-2];
        let errs: Vec<f64> = hs
            .iter()
            .map(|&h| (derivative_with_step(f64::sin, 1.0, h) - 1f64.cos()).abs())
            .collect();
        let xs: Vec<f64> = hs.iter().map(|h: &f64| h.ln()).collect();
        let ys: Vec<f64> = errs.iter().map(|e| e.ln()).collect();
        let mx = xs.iter().sum::<f64>() / 4.0;
        let my = ys.iter().sum::<f64>() / 4.0;
        let slope = xs
            .iter()
            .zip(&ys)
            .map(|(x, y)| (x - mx) * (y - my))
            .sum::<f64>()
            / xs.iter().map(|x| (x - mx).powi(2)).sum::<f64>();
        // Leading coefficient check: err/h² → |f'''|/6 = cos(1)/6.
        let c = errs[3] / (hs[3] * hs[3]);
        eprintln!(
            "[measure] numdiff.scaling slope {slope:.4}, err/h² = {c:.6} (theory cos1/6 = {:.6})",
            1f64.cos() / 6.0
        );
        assert!((slope - 2.0).abs() <= 0.2);
        assert!((c - 1f64.cos() / 6.0).abs() < 1e-3);
    }

    #[test]
    fn default_step_accuracy() {
        // Error bound with h ≈ 6.06e-6·max(|x|,1): (h²/6)|f'''| + ε|f|/h.
        // sin at |x| ≤ 2: h = 6.06e-6·max(|x|,1) ≤ 1.2e-5 → ≤ 2.5e-11 + 3.7e-11.
        // x³ (variation scale ∝ |x|, which is what the relative step assumes) at x up to 1e4:
        // relative to |x|³ the bound is ≈ ε^(2/3) ≈ 4e-11 (core.md §7).
        // Tolerance 1e-9 (≥ 10× margin). Note: the relative step is NOT suitable for functions
        // that vary on an O(1) scale at large |x| (e.g. sin at x = 1e4) — documented limitation.
        let mut worst: f64 = 0.0;
        for &x in &[0.0, 0.5, 1.0, -2.0] {
            let d = derivative(f64::sin, x);
            worst = worst.max((d - x.cos()).abs());
        }
        for &x in &[0.0, 0.5, -2.0, 30.0, 1e4] {
            let d = derivative(|t: f64| t.powi(3), x);
            let ex = 3.0 * x * x;
            worst = worst.max((d - ex).abs() / ex.abs().max(x.abs().powi(3)).max(1.0));
        }
        let d = derivative(f64::exp, 1.0);
        worst = worst.max((d - 1f64.exp()).abs() / 1f64.exp());
        eprintln!("[measure] numdiff.default_step worst relative error {worst:e}");
        assert!(worst < 1e-9);
    }

    #[test]
    fn gradient_jacobian_hessian_analytic() {
        // f(x,y,z) = x²y + sin z + e^{xz}; analytic gradient / Hessian derived by hand.
        let f = |v: &[f64]| v[0] * v[0] * v[1] + v[2].sin() + (v[0] * v[2]).exp();
        let x = [0.7_f64, -1.3, 0.4];
        let (a, b, c) = (x[0], x[1], x[2]);
        let e = (a * c).exp();
        let g_ex = [2.0 * a * b + c * e, a * a, c.cos() + a * e];
        let g = gradient(f, &x);
        for i in 0..3 {
            assert!((g[i] - g_ex[i]).abs() < 1e-9);
        }
        let h_ex = [
            [2.0 * b + c * c * e, 2.0 * a, e + a * c * e],
            [2.0 * a, 0.0, 0.0],
            [e + a * c * e, 0.0, -c.sin() + a * a * e],
        ];
        let h = hessian(f, &x);
        let mut worst: f64 = 0.0;
        for i in 0..3 {
            for j in 0..3 {
                worst = worst.max((h[(i, j)] - h_ex[i][j]).abs());
            }
        }
        // Hessian accuracy ~√ε·scale ≈ 1.5e-8 × O(few); tolerance 1e-6.
        eprintln!("[measure] numdiff.hessian max abs error {worst:e}");
        assert!(worst < 1e-6);
        // Jacobian of F(x,y) = (x² − y, x y³): [[2x, −1], [y³, 3xy²]].
        let jf = |v: &[f64], o: &mut [f64]| {
            o[0] = v[0] * v[0] - v[1];
            o[1] = v[0] * v[1].powi(3);
        };
        let p = [1.5, -0.5];
        let j = jacobian(jf, &p, 2);
        let j_ex = [[3.0, -1.0], [-0.125, 3.0 * 1.5 * 0.25]];
        for r in 0..2 {
            for cc in 0..2 {
                assert!((j[(r, cc)] - j_ex[r][cc]).abs() < 1e-9);
            }
        }
    }
}
