//! Exact discretisation of linear time-invariant Gauss–Markov processes (private helper).
//!
//! Continuous model: `dx = A x dt + B dW`, `W` a standard Wiener process (E[dW dWᵀ] = I dt).
//! For a sample interval `dt` the exact discrete model is `x[k+1] = Φ x[k] + w[k]`,
//! `Φ = exp(A dt)`, `w[k] ~ N(0, Qd)`, `Qd = ∫₀^dt e^{Aτ} B Bᵀ e^{Aᵀτ} dτ`. For a stable `A`,
//! with `P∞` the stationary covariance (`A P∞ + P∞ Aᵀ + B Bᵀ = 0`), stationarity of the exact
//! discrete model gives `Qd = P∞ − Φ P∞ Φᵀ`, which is what is computed here.

use nalgebra::{DMatrix, SymmetricEigen};

use crate::error::{AtmosError, Result};

/// Discrete-time form of a stable continuous Gauss–Markov model.
#[derive(Debug, Clone)]
pub(crate) struct DiscreteGaussMarkov {
    /// State transition Φ = exp(A dt).
    pub phi: DMatrix<f64>,
    /// Symmetric square root of the process-noise covariance Qd.
    pub noise_sqrt: DMatrix<f64>,
    /// Stationary covariance P∞.
    pub p_inf: DMatrix<f64>,
    /// Symmetric square root of P∞ (for drawing a stationary initial state).
    pub p_inf_sqrt: DMatrix<f64>,
}

/// Solves `A P + P Aᵀ + Q = 0` for symmetric `P` via the Kronecker form
/// `(I⊗A + A⊗I) vec(P) = −vec(Q)` (column-major vec). Intended for small n (≤ 4).
pub(crate) fn lyapunov(a: &DMatrix<f64>, q: &DMatrix<f64>) -> Result<DMatrix<f64>> {
    let n = a.nrows();
    let eye = DMatrix::<f64>::identity(n, n);
    let k = eye.kronecker(a) + a.kronecker(&eye);
    let rhs = -DMatrix::from_column_slice(n * n, 1, q.as_slice());
    let sol = k.lu().solve(&rhs).ok_or_else(|| {
        AtmosError::Numerical("singular Lyapunov operator (A not stable?)".into())
    })?;
    let p = DMatrix::from_column_slice(n, n, sol.as_slice());
    Ok(0.5 * (&p + p.transpose()))
}

/// Symmetric positive-semidefinite square root `S` (S·S = M) by eigen-decomposition. Eigenvalues
/// below `−1e-10·max|λ|` are an error; smaller negative values (round-off) are set to zero.
pub(crate) fn psd_sqrt(m: &DMatrix<f64>) -> Result<DMatrix<f64>> {
    let sym = 0.5 * (m + m.transpose());
    let eig = SymmetricEigen::new(sym);
    let scale = eig
        .eigenvalues
        .iter()
        .fold(0.0f64, |acc, &l| acc.max(l.abs()));
    let tol = 1e-10 * scale;
    let mut d = eig.eigenvalues.clone();
    for l in d.iter_mut() {
        if *l < -tol {
            return Err(AtmosError::Numerical(format!(
                "covariance not positive semi-definite (eigenvalue {l:e}, scale {scale:e})"
            )));
        }
        *l = l.max(0.0).sqrt();
    }
    let v = &eig.eigenvectors;
    Ok(v * DMatrix::from_diagonal(&d) * v.transpose())
}

/// Exact discretisation of `dx = A x dt + B dW` for sample interval `dt` (> 0). `A` must be
/// Hurwitz (all eigenvalues with negative real part).
pub(crate) fn discretise(
    a: &DMatrix<f64>,
    b: &DMatrix<f64>,
    dt: f64,
) -> Result<DiscreteGaussMarkov> {
    let q = b * b.transpose();
    let p_inf = lyapunov(a, &q)?;
    let phi = (a * dt).exp();
    let qd = &p_inf - &phi * &p_inf * phi.transpose();
    Ok(DiscreteGaussMarkov {
        noise_sqrt: psd_sqrt(&qd)?,
        p_inf_sqrt: psd_sqrt(&p_inf)?,
        phi,
        p_inf,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn scalar_ou_matches_closed_form() {
        // OU: dx = -x/T dt + sqrt(2σ²/T) dW → P∞ = σ², Φ = e^{-dt/T}, Qd = σ²(1 - e^{-2dt/T})
        // (closed-form solution of the scalar SDE). Tolerance 1e-13 relative: Padé matrix
        // exponential and the subtraction P∞ − ΦP∞Φ lose at most a few hundred ulp here.
        let (sigma, t, dt): (f64, f64, f64) = (1.7, 3.0, 0.05);
        let a = DMatrix::from_element(1, 1, -1.0 / t);
        let b = DMatrix::from_element(1, 1, (2.0 * sigma * sigma / t).sqrt());
        let d = discretise(&a, &b, dt).unwrap();
        let rho = (-dt / t).exp();
        assert!((d.phi[(0, 0)] - rho).abs() < 1e-13 * rho);
        assert!((d.p_inf[(0, 0)] - sigma * sigma).abs() < 1e-13 * sigma * sigma);
        let qd = sigma * sigma * (1.0 - rho * rho);
        assert!((d.noise_sqrt[(0, 0)].powi(2) - qd).abs() < 1e-11 * qd);
    }

    #[test]
    fn jordan_block_matches_closed_form() {
        // A = [[-a, 1], [0, -a]], B = [0, 1]ᵀ. exp(Aτ) = e^{-aτ}[[1, τ], [0, 1]] and
        // Qd = ∫₀^dt e^{-2aτ} [[τ², τ], [τ, 1]] dτ, integrated analytically:
        // I0 = (1 - E)/(2a), I1 = (1 - E(1 + 2a dt))/(4a²), I2 = (2 - E(2 + 4a dt + 4a²dt²))/(8a³),
        // E = e^{-2a dt}.
        let (aa, dt): (f64, f64) = (0.4, 0.3);
        let a = DMatrix::from_row_slice(2, 2, &[-aa, 1.0, 0.0, -aa]);
        let b = DMatrix::from_column_slice(2, 1, &[0.0, 1.0]);
        let d = discretise(&a, &b, dt).unwrap();
        let e1 = (-aa * dt).exp();
        let phi = [[e1, e1 * dt], [0.0, e1]];
        let e = (-2.0 * aa * dt).exp();
        let i0 = (1.0 - e) / (2.0 * aa);
        let i1 = (1.0 - e * (1.0 + 2.0 * aa * dt)) / (4.0 * aa * aa);
        let i2 = (2.0 - e * (2.0 + 4.0 * aa * dt + 4.0 * aa * aa * dt * dt)) / (8.0 * aa.powi(3));
        let qd_ref = [[i2, i1], [i1, i0]];
        let qd = &d.noise_sqrt * &d.noise_sqrt;
        for r in 0..2 {
            for c in 0..2 {
                // Tolerances: Φ to 1e-13 absolute (entries O(1)); Qd entries are O(1e-3..1e-1)
                // and suffer cancellation in P∞ − ΦP∞Φᵀ with P∞ entries O(4); 1e-11 absolute.
                assert!((d.phi[(r, c)] - phi[r][c]).abs() < 1e-13, "phi {r}{c}");
                assert!(
                    (qd[(r, c)] - qd_ref[r][c]).abs() < 1e-11,
                    "qd {r}{c}: {} vs {}",
                    qd[(r, c)],
                    qd_ref[r][c]
                );
            }
        }
    }

    #[test]
    fn unstable_system_is_rejected_or_not_psd() {
        let a = DMatrix::from_element(1, 1, 0.0);
        let b = DMatrix::from_element(1, 1, 1.0);
        assert!(discretise(&a, &b, 0.1).is_err());
    }
}
