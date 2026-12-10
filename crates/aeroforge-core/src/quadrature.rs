//! Numerical quadrature on finite intervals: fixed n-point Gauss–Legendre and adaptive
//! 7/15-point Gauss–Kronrod. Derivations and sources: `docs/modules/core.md` §4.

use crate::{CoreError, Result};

/// Gauss–Legendre rule on [−1, 1] with `n` nodes; exact for polynomials of degree ≤ 2n − 1.
#[derive(Debug, Clone, PartialEq, serde::Serialize, serde::Deserialize)]
pub struct GaussLegendre {
    nodes: Vec<f64>,
    weights: Vec<f64>,
}

/// Largest supported number of Gauss–Legendre nodes.
pub const GL_MAX_NODES: usize = 1000;

/// Double-double number `hi + lo` (|lo| ≤ ulp(hi)/2), ≈ 106-bit significand. Used only to
/// evaluate the Legendre recurrence and the weight formula without the O(n·ε) rounding growth
/// of plain f64 (core.md §4.1). Built from the error-free transformations TwoSum and
/// TwoProduct (the latter via fused multiply-add).
#[derive(Debug, Clone, Copy)]
struct Dd {
    hi: f64,
    lo: f64,
}

impl Dd {
    const fn from(x: f64) -> Self {
        Dd { hi: x, lo: 0.0 }
    }
    /// TwoSum (Knuth): s + e = a + b exactly.
    fn two_sum(a: f64, b: f64) -> Self {
        let s = a + b;
        let bb = s - a;
        let e = (a - (s - bb)) + (b - bb);
        Dd { hi: s, lo: e }
    }
    /// Renormalise assuming |a| ≥ |b|.
    fn quick(a: f64, b: f64) -> Self {
        let s = a + b;
        Dd {
            hi: s,
            lo: b - (s - a),
        }
    }
    /// TwoProduct via FMA: p + e = a·b exactly.
    fn two_prod(a: f64, b: f64) -> Self {
        let p = a * b;
        Dd {
            hi: p,
            lo: a.mul_add(b, -p),
        }
    }
    fn add(self, o: Dd) -> Dd {
        let s = Dd::two_sum(self.hi, o.hi);
        let t = Dd::two_sum(self.lo, o.lo);
        let s = Dd::quick(s.hi, s.lo + t.hi);
        Dd::quick(s.hi, s.lo + t.lo)
    }
    fn neg(self) -> Dd {
        Dd {
            hi: -self.hi,
            lo: -self.lo,
        }
    }
    fn mul_f(self, b: f64) -> Dd {
        let p = Dd::two_prod(self.hi, b);
        Dd::quick(p.hi, p.lo + self.lo * b)
    }
    fn mul(self, o: Dd) -> Dd {
        let p = Dd::two_prod(self.hi, o.hi);
        Dd::quick(p.hi, p.lo + (self.hi * o.lo + self.lo * o.hi))
    }
    fn div(self, o: Dd) -> Dd {
        let q1 = self.hi / o.hi;
        let r = self.add(o.mul_f(q1).neg());
        let q2 = r.hi / o.hi;
        let r = r.add(o.mul_f(q2).neg());
        let q3 = r.hi / o.hi;
        Dd::quick(q1, q2).add(Dd::from(q3))
    }
}

/// Legendre polynomial `P_n(x)` and `P_{n−1}(x)` (n ≥ 1) by Bonnet's recurrence
/// `(k+1) P_{k+1} = (2k+1) x P_k − k P_{k−1}`, evaluated in double-double arithmetic.
fn legendre_pair(n: usize, x: f64) -> (Dd, Dd) {
    let (mut p_prev, mut p) = (Dd::from(1.0), Dd::from(x)); // P_0, P_1
    for k in 1..n {
        let kf = k as f64;
        let num = p.mul_f(x).mul_f(2.0 * kf + 1.0).add(p_prev.mul_f(kf).neg());
        let p_next = num.div(Dd::from(kf + 1.0));
        p_prev = p;
        p = p_next;
    }
    (p, p_prev)
}

/// `P_n'(x) = n (x P_n − P_{n−1}) / (x² − 1)` and `1 − x²`, both in double-double.
fn legendre_deriv(n: usize, x: f64, p: Dd, pm1: Dd) -> (Dd, Dd) {
    let one_minus_x2 = Dd::from(1.0).add(Dd::two_prod(x, x).neg());
    let num = p.mul_f(x).add(pm1.neg()).mul_f(n as f64);
    (num.div(one_minus_x2.neg()), one_minus_x2)
}

impl GaussLegendre {
    /// Compute the `n`-point rule (1 ≤ n ≤ [`GL_MAX_NODES`]).
    ///
    /// Nodes are the roots of `P_n`, found by Newton's method from the initial guess
    /// `x_i = cos(π(i − ¼)/(n + ½))`, using `P_n'(x) = n(x P_n − P_{n−1})/(x² − 1)`.
    /// Weights `w_i = 2 / ((1 − x_i²) P_n'(x_i)²)`. Nodes are returned in increasing order.
    /// `P_n`, `P_{n−1}` and the weight expression are evaluated in double-double arithmetic
    /// (plain f64 recurrence error grows ≈ n·ε: 3.2e-14 relative at n = 500), so the nodes are
    /// correctly rounded. Evaluating the weight at the rounded node x would add a relative
    /// error `2|x|δ/(1 − x²)` (δ = node rounding, up to 1.65e-11 at n = 1000 next to ±1), so the
    /// weight is corrected to first order to the exact root (`w·(1 + 2xδ/(1 − x²))`,
    /// δ = P_n/P_n′); weights are then correctly rounded relative to the exact weights
    /// (tested against 40-digit references; defect D10, validation/reports/core-verification.md).
    ///
    /// Errors: `InvalidInput` if `n` is out of range; `NoConvergence` if Newton fails.
    pub fn new(n: usize) -> Result<Self> {
        if n == 0 || n > GL_MAX_NODES {
            return Err(CoreError::InvalidInput(format!(
                "Gauss-Legendre needs 1 ≤ n ≤ {GL_MAX_NODES}, got {n}"
            )));
        }
        let nf = n as f64;
        let mut nodes = vec![0.0; n];
        let mut weights = vec![0.0; n];
        let m = n.div_ceil(2);
        for i in 0..m {
            let mut x = (std::f64::consts::PI * (i as f64 + 0.75) / (nf + 0.5)).cos();
            let mut converged = false;
            let mut dx = f64::INFINITY;
            for _ in 0..100 {
                let (p, pm1) = legendre_pair(n, x);
                let (dp, _) = legendre_deriv(n, x, p, pm1);
                dx = p.hi / dp.hi;
                x -= dx;
                if dx.abs() <= 1e-15 {
                    converged = true;
                    break;
                }
            }
            if !converged {
                return Err(CoreError::NoConvergence {
                    iterations: 100,
                    residual: dx.abs(),
                });
            }
            let (p, pm1) = legendre_pair(n, x);
            let (dp, one_minus_x2) = legendre_deriv(n, x, p, pm1);
            let w0 = Dd::from(2.0).div(one_minus_x2.mul(dp).mul(dp));
            // First-order correction from the rounded node x to the exact root x* = x − δ,
            // δ = P_n(x)/P_n′(x). Using the Legendre ODE at a root, d ln w/dx = −2x/(1 − x²),
            // so w(x*) = w(x)·(1 + 2xδ/(1 − x²)) + O(δ²); the O(δ²) term is ≈ 1e-22 relative.
            let delta = p.div(dp).hi;
            let corr = 2.0 * x * delta / one_minus_x2.hi;
            let w = w0.add(w0.mul_f(corr)).hi;
            // i-th largest root x > 0 → positions n−1−i (positive) and i (negative).
            nodes[n - 1 - i] = x;
            nodes[i] = -x;
            weights[n - 1 - i] = w;
            weights[i] = w;
        }
        if n % 2 == 1 {
            nodes[n / 2] = 0.0;
        }
        Ok(Self { nodes, weights })
    }

    /// Nodes on [−1, 1], increasing.
    pub fn nodes(&self) -> &[f64] {
        &self.nodes
    }

    /// Weights (sum to 2).
    pub fn weights(&self) -> &[f64] {
        &self.weights
    }

    /// `∫_a^b f(x) dx ≈ (b−a)/2 Σ w_i f((a+b)/2 + (b−a)/2 x_i)`. No allocation.
    pub fn integrate<F: FnMut(f64) -> f64>(&self, mut f: F, a: f64, b: f64) -> f64 {
        let mid = 0.5 * (a + b);
        let half = 0.5 * (b - a);
        let mut s = 0.0;
        for (x, w) in self.nodes.iter().zip(&self.weights) {
            s += w * f(mid + half * x);
        }
        half * s
    }
}

/// Kronrod abscissae on [0, 1) for the 15-point rule (descending; index 7 is the centre).
/// Odd indices 1, 3, 5, 7 are the 7-point Gauss nodes. Values: QUADPACK `qk15.f`
/// ([QUADPACK-QK15] in SOURCES.md), verified by polynomial-exactness tests.
const XGK: [f64; 8] = [
    0.991_455_371_120_812_6,
    0.949_107_912_342_758_5,
    0.864_864_423_359_769_1,
    0.741_531_185_599_394_4,
    0.586_087_235_467_691_1,
    0.405_845_151_377_397_2,
    0.207_784_955_007_898_5,
    0.0,
];
/// Kronrod 15-point weights matching [`XGK`].
const WGK: [f64; 8] = [
    0.229_353_220_105_292_2e-1,
    0.630_920_926_299_785_5e-1,
    0.104_790_010_322_250_2,
    0.140_653_259_715_525_9,
    0.169_004_726_639_267_9,
    0.190_350_578_064_785_4,
    0.204_432_940_075_298_9,
    0.209_482_141_084_727_8,
];
/// Gauss 7-point weights for nodes XGK[1], XGK[3], XGK[5], XGK[7].
const WG: [f64; 4] = [
    0.129_484_966_168_869_7,
    0.279_705_391_489_276_7,
    0.381_830_050_505_118_9,
    0.417_959_183_673_469_4,
];

/// Apply the 15-point Kronrod and embedded 7-point Gauss rules on `[a, b]`.
/// Returns `(K15, G7)`. 15 function evaluations; endpoints are never evaluated.
pub fn gk15<F: FnMut(f64) -> f64>(f: &mut F, a: f64, b: f64) -> (f64, f64) {
    let c = 0.5 * (a + b);
    let hl = 0.5 * (b - a);
    let fc = f(c);
    let mut k = WGK[7] * fc;
    let mut g = WG[3] * fc;
    for j in 0..7 {
        let dx = hl * XGK[j];
        let s = f(c - dx) + f(c + dx);
        k += WGK[j] * s;
        if j % 2 == 1 {
            g += WG[j / 2] * s;
        }
    }
    (k * hl, g * hl)
}

/// Options for [`integrate_adaptive`].
#[derive(Debug, Clone, Copy, PartialEq, serde::Serialize, serde::Deserialize)]
pub struct QuadOptions {
    /// Absolute error target (≥ 0).
    pub epsabs: f64,
    /// Relative error target (≥ 0). At least one of epsabs, epsrel must be > 0.
    pub epsrel: f64,
    /// Maximum number of subintervals.
    pub max_intervals: usize,
}

impl Default for QuadOptions {
    fn default() -> Self {
        Self {
            epsabs: 1e-10,
            epsrel: 1e-10,
            max_intervals: 500,
        }
    }
}

/// Result of [`integrate_adaptive`].
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct QuadResult {
    /// Integral estimate (sum of K15 values).
    pub value: f64,
    /// Error estimate: Σ |K15 − G7| over subintervals (conservative, see core.md §4.2).
    pub abs_error: f64,
    /// Function evaluations.
    pub n_evals: usize,
    /// Subintervals used.
    pub n_intervals: usize,
}

/// Globally adaptive Gauss–Kronrod (7/15) quadrature of `f` on a finite `[a, b]`.
///
/// The subinterval with the largest error estimate `|K15 − G7|` is bisected until
/// `Σ err ≤ max(epsabs, epsrel·|I|)`. Integrable endpoint singularities are handled (the rule
/// never evaluates endpoints) but converge slowly; no extrapolation (ε-algorithm) is applied.
///
/// Errors: `InvalidInput` for non-finite limits, both tolerances zero, or a non-finite
/// integrand value; `NoConvergence` (residual = error estimate) if `max_intervals` is reached.
pub fn integrate_adaptive<F: FnMut(f64) -> f64>(
    mut f: F,
    a: f64,
    b: f64,
    opts: QuadOptions,
) -> Result<QuadResult> {
    if !(a.is_finite() && b.is_finite()) {
        return Err(CoreError::InvalidInput(
            "integration limits must be finite".into(),
        ));
    }
    if !(opts.epsabs >= 0.0 && opts.epsrel >= 0.0 && (opts.epsabs > 0.0 || opts.epsrel > 0.0))
        || opts.max_intervals == 0
    {
        return Err(CoreError::InvalidInput(format!(
            "invalid quadrature options {opts:?}"
        )));
    }
    if b - a == 0.0 {
        return Ok(QuadResult {
            value: 0.0,
            abs_error: 0.0,
            n_evals: 0,
            n_intervals: 0,
        });
    }
    // (a, b, value, error)
    let mut iv: Vec<(f64, f64, f64, f64)> = Vec::with_capacity(opts.max_intervals);
    let (k, g) = gk15(&mut f, a, b);
    let mut n_evals = 15;
    iv.push((a, b, k, (k - g).abs()));
    loop {
        let value: f64 = iv.iter().map(|v| v.2).sum();
        let err: f64 = iv.iter().map(|v| v.3).sum();
        if !value.is_finite() || !err.is_finite() {
            return Err(CoreError::InvalidInput(
                "integrand returned a non-finite value".into(),
            ));
        }
        if err <= opts.epsabs.max(opts.epsrel * value.abs()) {
            return Ok(QuadResult {
                value,
                abs_error: err,
                n_evals,
                n_intervals: iv.len(),
            });
        }
        if iv.len() >= opts.max_intervals {
            return Err(CoreError::NoConvergence {
                iterations: iv.len(),
                residual: err,
            });
        }
        let (imax, _) = iv
            .iter()
            .enumerate()
            .max_by(|x, y| x.1.3.total_cmp(&y.1.3))
            .unwrap_or((0, &iv[0]));
        let (lo, hi, _, _) = iv[imax];
        let mid = 0.5 * (lo + hi);
        let (k1, g1) = gk15(&mut f, lo, mid);
        let (k2, g2) = gk15(&mut f, mid, hi);
        n_evals += 30;
        iv[imax] = (lo, mid, k1, (k1 - g1).abs());
        iv.push((mid, hi, k2, (k2 - g2).abs()));
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    type Case = (&'static str, Box<dyn Fn(f64) -> f64>, f64, f64, f64);

    /// Exact ∫_a^b x^k dx.
    fn mono_exact(k: i32, a: f64, b: f64) -> f64 {
        (b.powi(k + 1) - a.powi(k + 1)) / (k as f64 + 1.0)
    }

    #[test]
    fn gauss_legendre_small_rules_analytic() {
        // n=2: roots of P2 = (3x²−1)/2 → ±1/√3, weights 1. n=3: P3 = (5x³−3x)/2 → 0, ±√(3/5),
        // weights 8/9, 5/9 (from exactness on 1, x²: 2 = w0 + 2w1, 2/3 = 2 w1·3/5).
        let g2 = GaussLegendre::new(2).unwrap();
        let r = 1.0 / 3f64.sqrt();
        assert!((g2.nodes()[1] - r).abs() < 1e-15 && (g2.nodes()[0] + r).abs() < 1e-15);
        assert!((g2.weights()[0] - 1.0).abs() < 1e-15);
        let g3 = GaussLegendre::new(3).unwrap();
        assert!((g3.nodes()[2] - 0.6f64.sqrt()).abs() < 1e-15 && g3.nodes()[1] == 0.0);
        assert!((g3.weights()[1] - 8.0 / 9.0).abs() < 1e-15);
        assert!((g3.weights()[2] - 5.0 / 9.0).abs() < 1e-15);
        assert!(GaussLegendre::new(0).is_err());
        assert!(GaussLegendre::new(GL_MAX_NODES + 1).is_err());
    }

    #[test]
    fn gauss_legendre_exact_to_degree_2n_minus_1() {
        // Tolerance: rounding of the weighted sum, bounded by 1e-14 × Σ|w f| (≈ 45 ε relative
        // to the absolute sum; node/weight errors are O(ε) each).
        let (a, b) = (-0.7, 1.3);
        let mut worst: f64 = 0.0;
        for n in 1..=20usize {
            let g = GaussLegendre::new(n).unwrap();
            let wsum: f64 = g.weights().iter().sum();
            assert!((wsum - 2.0).abs() < 1e-13);
            for k in 0..=(2 * n as i32 - 1) {
                let q = g.integrate(|x| x.powi(k), a, b);
                let scale = g.integrate(|x| x.powi(k).abs(), a, b).max(1e-300);
                let rel = (q - mono_exact(k, a, b)).abs() / scale;
                worst = worst.max(rel);
            }
            // Degree 2n is NOT integrated exactly (order is sharp). On [−1,1] with x^{2n} the
            // Gauss remainder shrinks fast with n (≈ 3e-12 absolute at n = 20; a first version
            // used an absolute 1e-10 threshold, which was wrong for n ≳ 15). Require the relative
            // error to exceed 1e-12, i.e. 100× the exactness tolerance above.
            let k = 2 * n as i32;
            let q = g.integrate(|x| x.powi(k), -1.0, 1.0);
            let ex = mono_exact(k, -1.0, 1.0);
            assert!((q - ex).abs() / ex > 1e-12, "n={n}");
        }
        // Large n sanity: n = 200 nodes integrate exp exactly to rounding.
        let g = GaussLegendre::new(200).unwrap();
        assert!((g.integrate(f64::exp, 0.0, 1.0) - (1f64.exp() - 1.0)).abs() < 1e-14);
        eprintln!("[measure] quadrature.gl_exactness n=1..20 worst relative error {worst:e}");
        assert!(worst < 1e-14);
    }

    #[test]
    fn kronrod_exactness() {
        // K15 is exact for degree ≤ 3·7+1 = 22, G7 for degree ≤ 13 (definition of the
        // Gauss–Kronrod pair). This independently verifies the transcribed constants.
        // Tolerance 1e-14 × Σ|w f| as above.
        let (a, b) = (-1.0, 1.0);
        let mut worst: f64 = 0.0;
        for k in 0..=22 {
            let (kq, gq) = gk15(&mut |x: f64| x.powi(k), a, b);
            let (ks, _) = gk15(&mut |x: f64| x.powi(k).abs(), a, b);
            let ex = mono_exact(k, a, b);
            worst = worst.max((kq - ex).abs() / ks);
            if k <= 13 {
                assert!((gq - ex).abs() / ks < 1e-14, "G7 degree {k}");
            }
        }
        // Not exact at degree 24 (sharpness).
        let (kq, _) = gk15(&mut |x: f64| x.powi(24), a, b);
        assert!((kq - mono_exact(24, a, b)).abs() > 1e-12);
        eprintln!("[measure] quadrature.k15_exactness deg≤22 worst relative error {worst:e}");
        assert!(worst < 1e-14);
    }

    #[test]
    fn adaptive_gk_known_integrals() {
        // Analytic values: ∫0^π sin = 2; ∫0^1 √x = 2/3; ∫0^1 ln x = −1;
        // ∫0^1 1/(1+25x²) = atan(5)/5; ∫0^1 x^(−1/2) = 2. Acceptance: actual error ≤ requested
        // max(epsabs, epsrel·|I|) (factor 1; the |K−G| estimate is conservative).
        let opts = QuadOptions {
            epsabs: 1e-12,
            epsrel: 0.0,
            max_intervals: 1000,
        };
        let cases: Vec<Case> = vec![
            ("sin", Box::new(f64::sin), 0.0, std::f64::consts::PI, 2.0),
            ("sqrt", Box::new(f64::sqrt), 0.0, 1.0, 2.0 / 3.0),
            ("ln", Box::new(f64::ln), 0.0, 1.0, -1.0),
            (
                "runge",
                Box::new(|x: f64| 1.0 / (1.0 + 25.0 * x * x)),
                0.0,
                1.0,
                5f64.atan() / 5.0,
            ),
            ("inv_sqrt", Box::new(|x: f64| 1.0 / x.sqrt()), 0.0, 1.0, 2.0),
        ];
        for (name, f, a, b, ex) in cases {
            let r = integrate_adaptive(f, a, b, opts).unwrap();
            let err = (r.value - ex).abs();
            eprintln!(
                "[measure] quadrature.gk_adaptive {name}: |error| = {err:e}, estimate {:e}, {} intervals, {} evals",
                r.abs_error, r.n_intervals, r.n_evals
            );
            assert!(err <= 1e-12, "{name}");
            assert!(err <= r.abs_error.max(1e-15));
        }
        // Reversed limits give the negative.
        let r = integrate_adaptive(f64::sin, std::f64::consts::PI, 0.0, opts).unwrap();
        assert!((r.value + 2.0).abs() < 1e-12);
    }

    #[test]
    fn adaptive_gk_errors() {
        let few = QuadOptions {
            epsabs: 1e-14,
            epsrel: 0.0,
            max_intervals: 3,
        };
        assert!(matches!(
            integrate_adaptive(|x: f64| 1.0 / x.sqrt(), 0.0, 1.0, few),
            Err(CoreError::NoConvergence { .. })
        ));
        assert!(integrate_adaptive(|x| x, 0.0, f64::INFINITY, QuadOptions::default()).is_err());
        assert!(integrate_adaptive(|_| f64::NAN, 0.0, 1.0, QuadOptions::default()).is_err());
        let z = QuadOptions {
            epsabs: 0.0,
            epsrel: 0.0,
            ..Default::default()
        };
        assert!(integrate_adaptive(|x| x, 0.0, 1.0, z).is_err());
    }
}
