//! Exact discretisation of linear time-invariant Gauss–Markov processes (private helper).
//!
//! # Problem
//! Continuous model `dx = A x dt + B dW`, `W` a standard Wiener process (`E[dW dWᵀ] = I dt`),
//! `Q = B Bᵀ`. For a sample interval `h` the exact discrete model is
//! `x[k+1] = Φ(h) x[k] + w[k]`, `w[k] ~ N(0, Qd(h))`, with
//!
//! ```text
//! Φ(h)  = e^{A h},
//! Qd(h) = ∫₀^h e^{Aτ} Q e^{Aᵀτ} dτ                                   (1)
//! ```
//!
//! This is the standard exact discretisation; integrals of this form, and how to evaluate them,
//! are the subject of C. F. Van Loan, *Computing integrals involving the matrix exponential*,
//! IEEE Trans. Automatic Control 23(3), 395–404, 1978. **That paper was not consulted for this
//! implementation** (no open full-text copy could be retrieved); every formula used below is
//! derived here from (1) and checked in the unit tests against independent closed forms.
//!
//! # Why not `Qd = P∞ − Φ P∞ Φᵀ`
//! That identity is exact, but when `h ≪` the slowest time constant `T`, `Φ ≈ I` and the
//! subtraction cancels: the result carries an absolute error ≈ ε‖P∞‖ while `‖Qd‖ ≈ ‖P∞‖·h/T`,
//! i.e. a relative error ≈ ε·T/h. For `T/h ≳ 10⁶` this made small negative eigenvalues that
//! failed the semi-definiteness check (verification defect D1). Every quantity below is
//! instead formed from sums of terms that do not cancel.
//!
//! # Method (derivation)
//! Work with the dimensionless products `Ā = A·dt` and `Q̄ = Q·dt` (so that huge or tiny
//! `A` never meets huge or tiny `dt` in a product that could overflow).
//!
//! 1. **Scaling.** Pick `s ≥ 0` with `‖Ā‖₁/2ˢ ≤ θ = 1/8` and set `h = dt/2ˢ`, `Ah = Ā/2ˢ`,
//!    `Qh = Q̄/2ˢ` (exact: powers of two).
//! 2. **Taylor series on the small interval.** With `F(τ) = e^{Aτ} Q e^{Aᵀτ}` we have
//!    `F′ = A F + F Aᵀ`, so `F⁽ᵏ⁾(0) = ℒᵏ(Q)` with `ℒ(X) = A X + X Aᵀ`. Integrating the Taylor
//!    series of `F` term by term in (1):
//!
//!    ```text
//!    Qd(h) = Σ_{k≥0} hᵏ⁺¹ ℒᵏ(Q)/(k+1)! = Σ_{k≥0} Tₖ,
//!    T₀ = Qh,  Tₖ = (Ah·Tₖ₋₁ + Tₖ₋₁·Ahᵀ)/(k+1)                           (2)
//!    ```
//!
//!    and for the transition matrix we keep `D = Φ − I` (the matrix analogue of `expm1`)
//!
//!    ```text
//!    D(h) = Σ_{k≥1} Ahᵏ/k!.                                              (3)
//!    ```
//!
//!    Since `‖Tₖ‖ ≤ (2θ)ᵏ/(k+1)!·‖Qh‖`, the tail after `T₀` is below 14 % of `‖T₀‖`; the sum
//!    is dominated by its first term, so no cancellation occurs. The same holds for (3) with
//!    `‖Ah‖ ≤ θ`. Both series use a fixed `K = 18` terms rather than a norm-based stopping
//!    rule: an entry whose series starts only at term `m` (e.g. `Qd₀₀ ∝ h³` of a Jordan block)
//!    still has a truncation error ≤ `(2θ)^{K−m}(m+1)!/(K+1)!` relative to its own leading
//!    term, below 10⁻²³ for `m ≤ 4`, so small entries are accurate entrywise, not only normwise.
//! 3. **Doubling.** From `e^{A(2h)} = e^{Ah}e^{Ah}` and splitting the integral (1) over
//!    `[0, 2h]` at `h` (substituting `τ = h + τ′` in the second half):
//!
//!    ```text
//!    D(2h)  = 2 D(h) + D(h)²
//!    Qd(2h) = Qd(h) + Φ(h) Qd(h) Φ(h)ᵀ,   Φ(h) = I + D(h)                 (4)
//!           = 2 Qd + D Qd + Qd Dᵀ + D Qd Dᵀ
//!    ```
//!
//!    Applied `s` times this gives `D(dt)` and `Qd(dt)`. The `Qd` recursion adds two positive
//!    semi-definite matrices, so it cannot cancel. It is evaluated in the expanded form on the
//!    last line: forming `I + D` explicitly would round `D` to an absolute ε, i.e. a relative
//!    error ε/‖D‖ in the decay per step, which is the ε·T/dt amplification this method avoids.
//!    (This is the familiar scaling-and-squaring idea for the matrix exponential, extended to
//!    the integral (1) through identity (4), which follows directly from (1).)
//! 4. **Stationary covariance** by the same doubling (Smith's iteration for the discrete
//!    Lyapunov equation `P = Φ P Φᵀ + Qd`): with `P ← Qd(dt)`, `Φₜ ← Φ(dt)`, repeat
//!    `P ← P + Φₜ P Φₜᵀ`, `Φₜ ← Φₜ²`. After `j` steps `P = Qd(2ʲ dt)`, which converges to
//!    `P∞ = ∫₀^∞ e^{Aτ} Q e^{Aᵀτ} dτ` (the solution of `A P + P Aᵀ + Q = 0`) when `A` is
//!    Hurwitz. As in step 3, `Φₜ` is carried as `Dₜ = Φₜ − I` (`Dₜ ← 2Dₜ + Dₜ²`) and `P` is
//!    updated in the expanded form. It is stopped when `‖I + Dₜ‖₁ ≤ 10⁻¹⁰` (the neglected tail
//!    `Φₜ P∞ Φₜᵀ` is then below 10⁻²⁰‖P∞‖). Because `P` is assembled from the same `D` and `Qd`
//!    used for stepping, the initial-state covariance is the stationary covariance of the
//!    discrete chain.
//!
//! Accuracy: each operation in (2)–(4) contributes a rounding error of a few ε relative to the
//! matrices it combines, independent of `dt/T`; there is no `T/dt` amplification. The stepping
//! formula `x ← x + D x + G z` (`G Gᵀ = Qd`, see [`psd_factor`]) keeps the per-step decay `D x`
//! exact to rounding even when `‖D‖ ≈ dt/T ≪ 1`.
//!
//! One caveat concerns the choice of state coordinates, not this algorithm. If a **slow** state
//! is driven by noise of the size of a **fast** state's (large `Q` entries that cancel in the
//! slow direction only through the dynamics), the rounding of that noise in each of the `2ˢ`
//! sub-steps falls partly in the slow direction and accumulates, giving errors of order
//! `ε·(dt/T_fast)·(T_slow/dt)`. The Dryden realisation (`turbulence.rs`, `second_order`) picks
//! coordinates in which the slow mode receives no such noise. That choice was checked against a
//! 60-digit re-computation (`validation/reports/atmosphere.md` §4.3).

use nalgebra::{DMatrix, SymmetricEigen};

use crate::error::{AtmosError, Result};

/// Taylor-series threshold θ on `‖A h‖₁` (see module docs, step 1).
const THETA: f64 = 0.125;
/// Upper limit on the number of halvings of `dt` (`‖A dt‖₁ ≤ θ·2⁶⁴`).
const MAX_SQUARINGS: u32 = 64;
/// Number of Taylor terms in (2) and (3) (module docs, step 2).
const TAYLOR_TERMS: usize = 18;
/// Convergence threshold of the stationary-covariance doubling on `‖Φₜ‖₁`.
const PHI_CONVERGED: f64 = 1e-10;
/// Upper limit on stationary-covariance doublings (2²⁵⁶ sample intervals).
const MAX_STATIONARY_DOUBLINGS: usize = 256;

/// Discrete-time form of a stable continuous Gauss–Markov model.
#[derive(Debug, Clone)]
pub(crate) struct DiscreteGaussMarkov {
    /// `D = Φ − I = e^{A dt} − I`.
    pub phi_minus_i: DMatrix<f64>,
    /// Square-root factor `G` of the process-noise covariance (`G Gᵀ = Qd`).
    pub noise_sqrt: DMatrix<f64>,
    /// Stationary covariance P∞.
    pub p_inf: DMatrix<f64>,
    /// Square-root factor of P∞ (for drawing a stationary initial state).
    pub p_inf_sqrt: DMatrix<f64>,
}

/// Matrix 1-norm (maximum absolute column sum).
fn norm1(m: &DMatrix<f64>) -> f64 {
    m.column_iter()
        .map(|c| c.iter().map(|x| x.abs()).sum::<f64>())
        .fold(0.0, f64::max)
}

fn all_finite(m: &DMatrix<f64>) -> bool {
    m.iter().all(|x| x.is_finite())
}

fn symmetrise(m: &DMatrix<f64>) -> DMatrix<f64> {
    0.5 * (m + m.transpose())
}

/// Square-root factor `G` of a positive-semidefinite covariance `M` (`G Gᵀ = M`), computed as
/// `G = S·C^{1/2}` with `S = diag(√Mᵢᵢ)`, `C = S⁻¹ M S⁻¹` (the correlation matrix) and `C^{1/2}`
/// its symmetric square root by eigen-decomposition.
///
/// Why the diagonal scaling: the covariances here have entries of very different size (e.g. a
/// Jordan block with `Qd₀₀ ∝ h³`, `Qd₁₁ ∝ h`), and an eigen-solver applied to `M` directly
/// resolves eigenvalues only to `ε·max|λ|` — nalgebra's symmetric solver was observed to drop
/// an off-diagonal 5·10⁻¹⁹ next to a diagonal 10⁻⁹ entirely, a correlation of 0.87. `C` has unit
/// diagonal, so the same backward error becomes `ε·√(Mᵢᵢ Mⱼⱼ)` per entry of `M`.
///
/// Errors: a diagonal entry below `−10⁻¹⁰·max Mᵢᵢ`, or an eigenvalue of `C` below
/// `−10⁻¹⁰·max|λ(C)|` (`max|λ(C)| ≥ 1`), is `Err(Numerical)`; smaller negative values are
/// round-off and are set to zero. For a covariance accurate to a few ε these limits leave a
/// margin of about 10⁵.
pub(crate) fn psd_factor(m: &DMatrix<f64>) -> Result<DMatrix<f64>> {
    let n = m.nrows();
    let sym = symmetrise(m);
    if !all_finite(&sym) {
        return Err(AtmosError::Numerical("non-finite covariance".into()));
    }
    let max_diag = (0..n).map(|i| sym[(i, i)]).fold(0.0f64, f64::max);
    let mut scale = vec![0.0; n];
    for (i, si) in scale.iter_mut().enumerate() {
        let v = sym[(i, i)];
        if v < -1e-10 * max_diag {
            return Err(AtmosError::Numerical(format!(
                "covariance has negative variance {v:e} (largest {max_diag:e})"
            )));
        }
        *si = v.max(0.0).sqrt();
    }
    // Correlation matrix; rows/columns with zero variance are zero (PSD ⇒ their covariances
    // vanish) and get a unit diagonal so that C stays well scaled.
    let corr = DMatrix::from_fn(n, n, |i, j| {
        if scale[i] > 0.0 && scale[j] > 0.0 {
            sym[(i, j)] / (scale[i] * scale[j])
        } else if i == j {
            1.0
        } else {
            0.0
        }
    });
    let eig = SymmetricEigen::new(corr);
    let lmax = eig
        .eigenvalues
        .iter()
        .fold(0.0f64, |acc, &l| acc.max(l.abs()));
    let mut d = eig.eigenvalues.clone();
    for l in d.iter_mut() {
        if !l.is_finite() || *l < -1e-10 * lmax {
            return Err(AtmosError::Numerical(format!(
                "covariance not positive semi-definite (correlation eigenvalue {l:e})"
            )));
        }
        *l = l.max(0.0).sqrt();
    }
    let v = &eig.eigenvectors;
    let c_half = v * DMatrix::from_diagonal(&d) * v.transpose();
    Ok(DMatrix::from_fn(n, n, |i, j| scale[i] * c_half[(i, j)]))
}

/// `Φ X Φᵀ` with `Φ = I + D`, in the expanded form `X + D X + X Dᵀ + D X Dᵀ` (module docs).
fn congruence_i_plus(d: &DMatrix<f64>, x: &DMatrix<f64>) -> DMatrix<f64> {
    let dx = d * x;
    let xdt = x * d.transpose();
    let dxdt = &dx * d.transpose();
    symmetrise(&(x + dx + xdt + dxdt))
}

/// Exact discretisation of `dx = A x dt + B dW` for one sample interval, given the dimensionless
/// products `a_dt = A·dt` and `q_dt = B Bᵀ·dt` (see the module docs for the method). `A` must be
/// Hurwitz (all eigenvalues with negative real part); otherwise the stationary-covariance
/// iteration does not converge and `Err(Numerical)` is returned.
pub(crate) fn discretise(a_dt: &DMatrix<f64>, q_dt: &DMatrix<f64>) -> Result<DiscreteGaussMarkov> {
    let (d, qd, p) = discretise_parts(a_dt, q_dt)?;
    Ok(DiscreteGaussMarkov {
        noise_sqrt: psd_factor(&qd)?,
        p_inf_sqrt: psd_factor(&p)?,
        phi_minus_i: d,
        p_inf: p,
    })
}

/// `(D, Qd, P∞)` for [`discretise`] (steps 1–4 of the module docs).
fn discretise_parts(
    a_dt: &DMatrix<f64>,
    q_dt: &DMatrix<f64>,
) -> Result<(DMatrix<f64>, DMatrix<f64>, DMatrix<f64>)> {
    let n = a_dt.nrows();
    if a_dt.ncols() != n || q_dt.nrows() != n || q_dt.ncols() != n {
        return Err(AtmosError::Numerical(
            "matrix dimensions do not agree".into(),
        ));
    }
    if !all_finite(a_dt) || !all_finite(q_dt) {
        return Err(AtmosError::Numerical(
            "non-finite entry in A·dt or Q·dt".into(),
        ));
    }
    let eye = DMatrix::<f64>::identity(n, n);

    // Step 1: scaling by an exact power of two.
    let norm_a = norm1(a_dt);
    let mut s: u32 = 0;
    while norm_a * 0.5f64.powi(s as i32) > THETA {
        s += 1;
        if s > MAX_SQUARINGS {
            return Err(AtmosError::Numerical(format!(
                "‖A·dt‖₁ = {norm_a:e} too large to discretise"
            )));
        }
    }
    let scale = 0.5f64.powi(s as i32);
    let ah = a_dt * scale;
    let qh = q_dt * scale;

    // Step 2: Taylor series (2) and (3).
    // Terms are summed from the smallest upwards to limit rounding in the small entries.
    let mut d_terms = Vec::with_capacity(TAYLOR_TERMS);
    let mut term = eye.clone();
    for k in 1..=TAYLOR_TERMS {
        term = &term * &ah / k as f64;
        d_terms.push(term.clone());
    }
    let mut d = DMatrix::<f64>::zeros(n, n);
    for t in d_terms.iter().rev() {
        d += t;
    }
    let mut q_terms = Vec::with_capacity(TAYLOR_TERMS);
    let mut term = qh;
    q_terms.push(term.clone());
    for k in 1..TAYLOR_TERMS {
        term = (&ah * &term + &term * ah.transpose()) / (k + 1) as f64;
        q_terms.push(term.clone());
    }
    let mut qd = DMatrix::<f64>::zeros(n, n);
    for t in q_terms.iter().rev() {
        qd += t;
    }
    qd = symmetrise(&qd);

    // Step 3: doubling (4), s times.
    for _ in 0..s {
        qd = symmetrise(&(&qd + congruence_i_plus(&d, &qd)));
        d = 2.0 * &d + &d * &d;
    }

    // Step 4: stationary covariance by Smith doubling, Φₜ carried as Dₜ = Φₜ − I.
    let mut p = qd.clone();
    let mut d_t = d.clone();
    let mut converged = false;
    for _ in 0..MAX_STATIONARY_DOUBLINGS {
        let nphi = norm1(&(&eye + &d_t));
        if !nphi.is_finite() {
            break;
        }
        if nphi <= PHI_CONVERGED {
            converged = true;
            break;
        }
        p = symmetrise(&(&p + congruence_i_plus(&d_t, &p)));
        d_t = 2.0 * &d_t + &d_t * &d_t;
    }
    if !converged {
        return Err(AtmosError::Numerical(
            "stationary covariance did not converge (A not stable?)".into(),
        ));
    }
    if !all_finite(&d) || !all_finite(&qd) || !all_finite(&p) {
        return Err(AtmosError::Numerical(
            "non-finite discretisation result".into(),
        ));
    }
    Ok((d, qd, p))
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Independent oracle for the continuous Lyapunov equation `A P + P Aᵀ + Q = 0` (Kronecker
    /// form `(I⊗A + A⊗I) vec(P) = −vec(Q)`, LU). Used only to cross-check step 4.
    fn lyapunov(a: &DMatrix<f64>, q: &DMatrix<f64>) -> DMatrix<f64> {
        let n = a.nrows();
        let eye = DMatrix::<f64>::identity(n, n);
        let k = eye.kronecker(a) + a.kronecker(&eye);
        let rhs = -DMatrix::from_column_slice(n * n, 1, q.as_slice());
        let sol = k.lu().solve(&rhs).unwrap();
        let p = DMatrix::from_column_slice(n, n, sol.as_slice());
        symmetrise(&p)
    }

    /// `∫₀^h τᵐ e^{−cτ} dτ` (c > 0) evaluated independently of the implementation: by its power
    /// series `Σⱼ (−c)ʲ h^{m+j+1}/(j!(m+j+1))` when `c h ≤ 1` (terms decrease from the first,
    /// no cancellation beyond a factor e), otherwise by the closed form
    /// `m!/c^{m+1} [1 − e^{−ch} Σ_{i≤m} (ch)ⁱ/i!]` (the bracket is ≥ 1 − 2/e ≈ 0.26 for
    /// `ch > 1`, `m ≤ 2`, so no catastrophic cancellation).
    fn moment(m: i32, c: f64, h: f64) -> f64 {
        if c * h <= 1.0 {
            let mut sum = 0.0;
            let mut fact = 1.0;
            for j in 0..60 {
                if j > 0 {
                    fact *= j as f64;
                }
                let t = (-c).powi(j) * h.powi(m + j + 1) / (fact * (m + j + 1) as f64);
                sum += t;
                if t.abs() < 1e-18 * sum.abs() {
                    break;
                }
            }
            sum
        } else {
            let x = c * h;
            let mut partial = 0.0;
            let mut term = 1.0;
            let mut mfact = 1.0;
            for i in 0..=m {
                if i > 0 {
                    term *= x / i as f64;
                    mfact *= i as f64;
                }
                partial += term;
            }
            mfact / c.powi(m + 1) * (1.0 - (-x).exp() * partial)
        }
    }

    #[test]
    fn scalar_ou_matches_expm1_closed_form_for_all_step_ratios() {
        // OU with unit variance: dx = −x/T dt + √(2/T) dW → Φ − 1 = expm1(−r), Qd = −expm1(−2r),
        // P∞ = 1, r = dt/T (closed-form solution of the scalar SDE). Tolerance 2e-14 relative,
        // fixed before running: ≤ s + 15 ≤ 40 floating-point operations, each ≤ ε/2 relative and
        // non-cancelling (module docs), gives ≤ 40·1.1e-16 = 4.4e-15; ×4 margin.
        for r in [
            1e-14,
            1e-12,
            1e-8,
            1e-5,
            1e-3,
            0.05 / 3.0,
            0.4,
            1.0,
            7.0,
            100.0,
            1e4,
            1e6,
        ] {
            let a = DMatrix::from_element(1, 1, -r);
            let q = DMatrix::from_element(1, 1, 2.0 * r);
            let (d, qd, p) = discretise_parts(&a, &q).unwrap();
            let dm = (-r).exp_m1();
            let qd_ref = -(-2.0 * r).exp_m1();
            let rel = |x: f64, y: f64| ((x - y) / y).abs();
            assert!(rel(d[(0, 0)], dm) < 2e-14, "r={r}: D {} vs {dm}", d[(0, 0)]);
            assert!(
                rel(qd[(0, 0)], qd_ref) < 2e-14,
                "r={r}: Qd {} vs {qd_ref}",
                qd[(0, 0)]
            );
            assert!(rel(p[(0, 0)], 1.0) < 2e-14, "r={r}: P∞ {}", p[(0, 0)]);
            // Factor of a 1×1 covariance: exact to rounding.
            let g = discretise(&a, &q).unwrap().noise_sqrt[(0, 0)];
            assert!(rel(g * g, qd_ref) < 2e-14, "r={r}: G² {}", g * g);
        }
    }

    #[test]
    fn jordan_block_matches_independent_integrals_for_all_step_ratios() {
        // A = [[−a, 1], [0, −a]], B = [0, 1]ᵀ: e^{Aτ} = e^{−aτ}[[1, τ], [0, 1]] and
        // Qd = ∫₀^h e^{−2aτ}[[τ², τ], [τ, 1]] dτ = [[I₂, I₁], [I₁, I₀]] with Iₘ = moment(m, 2a, h).
        // Φ − I = [[expm1(−ah), h e^{−ah}], [0, expm1(−ah)]].
        // Tolerances, fixed before running: Qd entries 1e-13 relative to each entry (reference
        // accurate to ~1e-15; implementation entrywise to ≲ 40 ops · few ε, see module docs —
        // the entries differ in scale by up to h², hence the fixed Taylor length). D entries
        // 2e-14 relative while a·h ≤ 1; beyond, 1e-14 absolute (see below).
        let a = 0.4;
        for h in [1e-9, 1e-6, 1e-3, 0.3, 2.0, 25.0, 400.0] {
            let am = DMatrix::from_row_slice(2, 2, &[-a * h, h, 0.0, -a * h]);
            let qm = DMatrix::from_row_slice(2, 2, &[0.0, 0.0, 0.0, h]);
            let (dm, qd, _) = discretise_parts(&am, &qm).unwrap();
            let e = (-a * h).exp();
            let d_ref = [[(-a * h).exp_m1(), h * e], [0.0, (-a * h).exp_m1()]];
            let i = |m| moment(m, 2.0 * a, h);
            let qd_ref = [[i(2), i(1)], [i(1), i(0)]];
            // The factor reproduces Qd entrywise: |G Gᵀ − Qd|ᵢⱼ ≤ 1e-14·√(Qdᵢᵢ Qdⱼⱼ)
            // (eigen-solver backward error on the unit-diagonal correlation matrix, ≲ 10 ε).
            let g = discretise(&am, &qm).unwrap().noise_sqrt;
            let ggt = &g * g.transpose();
            for r in 0..2 {
                for c in 0..2 {
                    let bound = 1e-14 * (qd[(r, r)] * qd[(c, c)]).sqrt();
                    let err = (ggt[(r, c)] - qd[(r, c)]).abs();
                    assert!(
                        err <= bound,
                        "h={h}: (GGᵀ − Qd){r}{c} = {err:e} > {bound:e}"
                    );
                }
            }
            for r in 0..2 {
                for c in 0..2 {
                    let dr = d_ref[r][c];
                    let got = dm[(r, c)];
                    if dr == 0.0 {
                        assert_eq!(got, 0.0);
                    } else if a * h <= 1.0 {
                        assert!(
                            ((got - dr) / dr).abs() < 2e-14,
                            "h={h} D{r}{c}: {got} vs {dr}"
                        );
                    } else {
                        // Φ far from I: Φ = I + D is represented to absolute ≈ ε (module docs),
                        // so tiny entries such as h·e^{−ah} are checked in absolute terms.
                        assert!((got - dr).abs() < 1e-14, "h={h} D{r}{c}: {got} vs {dr}");
                    }
                    let qr = qd_ref[r][c];
                    assert!(
                        ((qd[(r, c)] - qr) / qr).abs() < 1e-13,
                        "h={h} Qd{r}{c}: {} vs {qr}",
                        qd[(r, c)]
                    );
                }
            }
        }
    }

    #[test]
    fn stationary_covariance_agrees_with_continuous_lyapunov() {
        // Well-conditioned 3-state system (eigenvalues −1, −1, −0.3), compared with the
        // Kronecker-LU Lyapunov solution (an independent method). Tolerance 1e-12 relative to
        // ‖P∞‖: LU on a 9×9 system with condition number O(10) plus the doubling's few-ε error.
        let a = DMatrix::from_row_slice(3, 3, &[-1.0, 1.0, 0.0, 0.0, -1.0, 0.0, 0.5, 0.2, -0.3]);
        let b = DMatrix::from_column_slice(3, 1, &[0.0, 1.0, 0.7]);
        let q = &b * b.transpose();
        let reference = lyapunov(&a, &q);
        for dt in [1e-9, 1e-4, 0.05, 3.0] {
            let (d, qd, p) = discretise_parts(&(&a * dt), &(&q * dt)).unwrap();
            let err = (&p - &reference).abs().max();
            assert!(err < 1e-12 * reference.abs().max(), "dt={dt}: {err:e}");
            // Discrete stationarity P = Φ P Φᵀ + Qd, checked as D P + P Dᵀ + D P Dᵀ + Qd = 0
            // (forming Φ = I + D, or Φ P Φᵀ − P, would hide errors of size ε/‖D‖). Each term is
            // O(‖Qd‖); tolerance 1e-11 relative to ‖Qd‖.
            let dp = &d * &p;
            let resid = (&dp + dp.transpose() + &dp * d.transpose() + &qd)
                .abs()
                .max();
            assert!(resid < 1e-11 * qd.abs().max(), "dt={dt}: resid {resid:e}");
        }
    }

    #[test]
    fn unstable_or_non_finite_systems_are_rejected() {
        let b = DMatrix::from_element(1, 1, 1.0);
        assert!(discretise(&DMatrix::from_element(1, 1, 0.0), &b).is_err());
        assert!(discretise(&DMatrix::from_element(1, 1, 0.5), &b).is_err());
        assert!(discretise(&DMatrix::from_element(1, 1, f64::NAN), &b).is_err());
        assert!(discretise(&DMatrix::from_element(1, 1, -1e300), &b).is_err());
    }
}
