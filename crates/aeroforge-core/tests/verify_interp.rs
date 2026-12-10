//! Independent verification of `interp`.
//!
//! References: an independent natural-spline implementation (dense LU of the full
//! (n × n) system for the second derivatives, evaluated in the classical M-form), an
//! independent multilinear evaluator (recursive 1-D lerps with linear search), algebraic
//! Hermite identities, and IEEE edge cases.
#![allow(clippy::float_cmp, clippy::needless_range_loop)]

use aeroforge_core::interp::*;
use nalgebra::{DMatrix, DVector};

/// Classical natural cubic spline (M-form), solved densely.
fn natural_spline_oracle(x: &[f64], y: &[f64]) -> impl Fn(f64) -> f64 {
    let n = x.len();
    let mut a = DMatrix::<f64>::zeros(n, n);
    let mut rhs = DVector::<f64>::zeros(n);
    a[(0, 0)] = 1.0;
    a[(n - 1, n - 1)] = 1.0;
    for i in 1..n - 1 {
        let (h0, h1) = (x[i] - x[i - 1], x[i + 1] - x[i]);
        a[(i, i - 1)] = h0 / 6.0;
        a[(i, i)] = (h0 + h1) / 3.0;
        a[(i, i + 1)] = h1 / 6.0;
        rhs[i] = (y[i + 1] - y[i]) / h1 - (y[i] - y[i - 1]) / h0;
    }
    let m = a.lu().solve(&rhs).unwrap();
    let (x, y) = (x.to_vec(), y.to_vec());
    move |t: f64| {
        let i = (0..n - 1)
            .rev()
            .find(|&i| x[i] <= t)
            .unwrap_or(0)
            .min(n - 2);
        let h = x[i + 1] - x[i];
        let (l, r) = (x[i + 1] - t, t - x[i]);
        m[i] * l.powi(3) / (6.0 * h)
            + m[i + 1] * r.powi(3) / (6.0 * h)
            + (y[i] / h - m[i] * h / 6.0) * l
            + (y[i + 1] / h - m[i + 1] * h / 6.0) * r
    }
}

fn pseudo_random(seed: u64, n: usize) -> Vec<f64> {
    // Small deterministic LCG (Knuth MMIX constants) → [0, 1).
    let mut s = seed;
    (0..n)
        .map(|_| {
            s = s
                .wrapping_mul(6364136223846793005)
                .wrapping_add(1442695040888963407);
            (s >> 11) as f64 / (1u64 << 53) as f64
        })
        .collect()
}

#[test]
fn v_interp_natural_spline_vs_dense_oracle() {
    // Non-uniform knots (spacing ratio up to ~50), random data. Tolerance 1e-12·max|y|:
    // both solve a diagonally dominant system (condition ≲ 3·max h/min h ≈ 150) and evaluate
    // cubics of O(max|y|) terms → ≲ 150·ε·few ≈ 1e-13 relative.
    for seed in 1..=5u64 {
        let r = pseudo_random(seed, 40);
        let mut x = vec![0.0];
        for k in 0..19 {
            x.push(x[k] + 0.02 + r[k]); // spacings in [0.02, 1.02)
        }
        let y: Vec<f64> = r[20..39]
            .iter()
            .chain(std::iter::once(&r[39]))
            .map(|v| 10.0 * v - 5.0)
            .collect();
        let s = Interp1::new(
            x.clone(),
            y.clone(),
            Interp1Kind::NaturalCubic,
            Extrapolation::Error,
        )
        .unwrap();
        let o = natural_spline_oracle(&x, &y);
        let ymax = y.iter().fold(0.0_f64, |m, v| m.max(v.abs()));
        let mut worst: f64 = 0.0;
        for k in 0..=2000 {
            let t = x[0] + (x[19] - x[0]) * k as f64 / 2000.0;
            worst = worst.max((s.eval(t).unwrap() - o(t)).abs());
        }
        eprintln!("[verify] interp natural spline seed {seed} vs dense oracle: max|Δ| = {worst:e}");
        assert!(worst <= 1e-12 * ymax);
    }
}

#[test]
fn v_interp_spline_end_conditions_and_c2_from_slopes() {
    // Node slopes d_i are exposed through eval_with_deriv at the knots. From Hermite algebra on
    // [x_i, x_{i+1}] (h, Δ = (y_{i+1}−y_i)/h):
    //   S″(x_i⁺)     = (6Δ − 4d_i − 2d_{i+1})/h,  S″(x_{i+1}⁻) = (−6Δ + 2d_i + 4d_{i+1})/h.
    // Natural spline: S″(x_0⁺) = S″(x_{n−1}⁻) = 0 and S″ continuous at interior knots.
    // Tolerance 1e-10·max|y|/min(h)² (cancellation of O(|y|/h) terms, divided by h).
    let x = vec![0.0, 0.3, 1.1, 1.2, 2.5, 4.0, 4.05, 6.0];
    let y = vec![1.0, -2.0, 0.5, 3.0, 3.0, -1.0, 0.0, 2.0];
    let s = Interp1::new(
        x.clone(),
        y.clone(),
        Interp1Kind::NaturalCubic,
        Extrapolation::Error,
    )
    .unwrap();
    let d: Vec<f64> = x.iter().map(|&t| s.eval_with_deriv(t).unwrap().1).collect();
    let n = x.len();
    let s2 = |i: usize, left_end: bool| {
        let h = x[i + 1] - x[i];
        let del = (y[i + 1] - y[i]) / h;
        if left_end {
            (6.0 * del - 4.0 * d[i] - 2.0 * d[i + 1]) / h
        } else {
            (-6.0 * del + 2.0 * d[i] + 4.0 * d[i + 1]) / h
        }
    };
    let tol = 1e-10 * 3.0 / (0.05f64 * 0.05);
    let mut worst: f64 = s2(0, true).abs().max(s2(n - 2, false).abs());
    for i in 1..n - 1 {
        worst = worst.max((s2(i - 1, false) - s2(i, true)).abs());
    }
    eprintln!("[verify] interp spline end S″ and C² jump max = {worst:e}");
    assert!(worst <= tol);
}

#[test]
fn v_interp_pchip_properties_on_adversarial_data() {
    // Fritsch–Carlson PCHIP: (1) monotone data → monotone interpolant (checked on a dense
    // sample, tolerance 0: exact comparisons with a 1e-12·|y| rounding allowance);
    // (2) flat segment stays exactly flat; (3) zero slope at local extrema;
    // (4) C¹: derivative continuous at knots (left limit via t → 1 of previous interval).
    let x = vec![0.0, 1.0, 1.001, 2.0, 5.0, 5.0001, 9.0, 10.0];
    let y = vec![0.0, 1e-10, 1.0, 1.0, 1.0 + 1e-12, 1e6, 1e6 + 1.0, 2e6];
    let p = Interp1::new(
        x.clone(),
        y.clone(),
        Interp1Kind::Pchip,
        Extrapolation::Error,
    )
    .unwrap();
    let mut prev = f64::NEG_INFINITY;
    let mut viol: f64 = 0.0;
    for k in 0..=100_000 {
        let t = 10.0 * k as f64 / 100_000.0;
        let v = p.eval(t).unwrap();
        viol = viol.max(prev - v);
        prev = v;
    }
    eprintln!("[verify] interp PCHIP monotonicity worst decrease = {viol:e}");
    assert!(viol <= 1e-12 * 2e6);
    // Flat segment [1.001, 2] (y = 1, 1): exactly flat inside.
    for k in 0..=100 {
        let t = 1.001 + (2.0 - 1.001) * k as f64 / 100.0;
        assert_eq!(p.eval(t).unwrap(), 1.0, "t = {t}");
    }
    // Local extremum at knot 1 of non-monotone data → zero slope there.
    let q = Interp1::new(
        vec![0.0, 1.0, 2.0],
        vec![0.0, 1.0, 0.5],
        Interp1Kind::Pchip,
        Extrapolation::Error,
    )
    .unwrap();
    assert_eq!(q.eval_with_deriv(1.0).unwrap().1, 0.0);
    // C¹ at knots. The left limit is probed at δ = 1e-9 cell widths inside the previous cell,
    // so the probe itself moves the derivative by ≤ |S″|·δ·h with |S″| ≤ (6|Δ| + 6 max|d|)/h
    // (Hermite algebra) → allowance 6e-9·(|Δ| + max|d|) + rounding 1e-6·|y|max/h.
    // (A first version compared against 1e-6·max(|d|, 1) only, which ignored this probe
    // displacement on the 1e10-slope cell, nor the rounding of the probe abscissa — test
    // bugs, corrected before reporting.)
    let mut worst_ratio: f64 = 0.0;
    for i in 1..x.len() - 1 {
        let h = x[i] - x[i - 1];
        let del = (y[i] - y[i - 1]) / h;
        let d0 = p.eval_with_deriv(x[i - 1]).unwrap().1;
        let right = p.eval_with_deriv(x[i]).unwrap().1;
        // The probe abscissa is itself rounded (half an ulp of x_i is ~0.4 % of 1e-13 on the
        // [5, 5.0001] cell), so the allowance uses the offset actually realised in f64.
        let xq = x[i] - h * 1e-9;
        let delta = (x[i] - xq) / h;
        let left = p.eval_with_deriv(xq).unwrap().1;
        let allow = 6.0 * delta * (1.0 + 1e-6) * (del.abs() + d0.abs().max(right.abs()))
            + 1e-6 * 2e6 / h * f64::EPSILON;
        worst_ratio = worst_ratio.max((right - left).abs() / allow);
    }
    eprintln!(
        "[verify] interp PCHIP slope continuity at knots: max |jump|/allowance = {worst_ratio:.3e}"
    );
    assert!(worst_ratio <= 1.0);
}

/// Independent multilinear oracle: recursive lerp along axis 0 with linear search.
fn multilinear_oracle(axes: &[Vec<f64>], vals: &[f64], q: &[f64]) -> f64 {
    if axes.is_empty() {
        return vals[0];
    }
    let a = &axes[0];
    let stride: usize = axes[1..].iter().map(|v| v.len()).product();
    let mut i = 0;
    while i + 2 < a.len() && q[0] >= a[i + 1] {
        i += 1;
    }
    let t = (q[0] - a[i]) / (a[i + 1] - a[i]);
    let lo = multilinear_oracle(&axes[1..], &vals[i * stride..(i + 1) * stride], &q[1..]);
    let hi = multilinear_oracle(
        &axes[1..],
        &vals[(i + 1) * stride..(i + 2) * stride],
        &q[1..],
    );
    lo + t * (hi - lo)
}

#[test]
fn v_interp_grid_vs_independent_multilinear() {
    // 1-D to 4-D non-uniform grids, random values; interior, exact-knot and (Linear mode)
    // outside points. Tolerance 1e-13·max|v| (2^N weighted terms vs nested lerps; ≤ ~16
    // roundings of O(max|v|) quantities, extrapolation t ≤ 2.5 amplifies by ≤ 5^N... capped
    // by the chosen outside range |t| ≤ 1.5).
    let mut worst: f64 = 0.0;
    for nd in 1..=4usize {
        let r = pseudo_random(nd as u64 * 7, 400);
        let lens = [5usize, 3, 4, 2];
        let mut axes = Vec::new();
        let mut k = 0;
        for d in 0..nd {
            let mut a = vec![-1.0];
            for _ in 1..lens[d] {
                a.push(a.last().unwrap() + 0.1 + r[k]);
                k += 1;
            }
            axes.push(a);
        }
        let total: usize = axes.iter().map(|a| a.len()).product();
        let vals: Vec<f64> = (0..total)
            .map(|i| 100.0 * r[(k + i) % 400] - 50.0)
            .collect();
        let vmax = vals.iter().fold(0.0_f64, |m, v| m.max(v.abs()));
        let gi = GridInterp::new(axes.clone(), vals.clone(), Extrapolation::Error).unwrap();
        let gl = GridInterp::new(axes.clone(), vals.clone(), Extrapolation::Linear).unwrap();
        let gc = GridInterp::new(axes.clone(), vals.clone(), Extrapolation::Clamp).unwrap();
        let rq = pseudo_random(99 + nd as u64, 4 * 300);
        for s in 0..300 {
            let q: Vec<f64> = (0..nd)
                .map(|d| {
                    let (lo, hi) = (axes[d][0], *axes[d].last().unwrap());
                    lo + (hi - lo) * rq[s * 4 + d]
                })
                .collect();
            worst = worst
                .max((gi.eval(&q).unwrap() - multilinear_oracle(&axes, &vals, &q)).abs() / vmax);
            // Outside (Linear): push the first coordinate up to 1.5 cell widths beyond the end.
            let mut qo = q.clone();
            let a0 = &axes[0];
            let w = a0[a0.len() - 1] - a0[a0.len() - 2];
            qo[0] = a0[a0.len() - 1] + 1.5 * w * rq[s * 4 + 3];
            worst = worst
                .max((gl.eval(&qo).unwrap() - multilinear_oracle(&axes, &vals, &qo)).abs() / vmax);
            // Clamp equals the oracle at the clamped point.
            let qc: Vec<f64> = qo
                .iter()
                .zip(&axes)
                .map(|(v, a)| v.clamp(a[0], a[a.len() - 1]))
                .collect();
            assert_eq!(gc.eval(&qo).unwrap(), gc.eval(&qc).unwrap());
            assert!(gi.eval(&qo).is_err() || qo[0] == a0[a0.len() - 1]);
        }
        // Exact knots (including the last knot of every axis) reproduce the table bit-exactly.
        for flat in 0..total {
            let mut rem = flat;
            let mut q = vec![0.0; nd];
            for d in (0..nd).rev() {
                q[d] = axes[d][rem % axes[d].len()];
                rem /= axes[d].len();
            }
            assert_eq!(gi.eval(&q).unwrap(), vals[flat], "knot {q:?}");
        }
    }
    eprintln!("[verify] interp GridInterp vs nested-lerp oracle: max relative |Δ| = {worst:e}");
    assert!(worst <= 1e-13);
}

#[test]
fn v_interp_nan_and_validation() {
    let g = GridInterp::new(
        vec![vec![0.0, 1.0], vec![0.0, 2.0]],
        vec![0.0, 1.0, 2.0, 3.0],
        Extrapolation::Clamp,
    )
    .unwrap();
    assert!(g.eval(&[0.5, f64::NAN]).is_err());
    assert!(g.eval(&[f64::NAN, 0.5]).is_err());
    assert!(g.eval(&[0.5]).is_err());
    // ±inf with Clamp → end values.
    assert_eq!(g.eval(&[f64::INFINITY, f64::NEG_INFINITY]).unwrap(), 2.0);
    let i1 = Interp1::new(
        vec![0.0, 1.0],
        vec![3.0, 4.0],
        Interp1Kind::Linear,
        Extrapolation::Clamp,
    )
    .unwrap();
    assert!(i1.eval(f64::NAN).is_err());
    assert_eq!(i1.eval(f64::INFINITY).unwrap(), 4.0);
    // Construction validation.
    let k = Interp1Kind::Linear;
    let e = Extrapolation::Error;
    assert!(Interp1::new(vec![], vec![], k, e).is_err());
    assert!(Interp1::new(vec![1.0], vec![1.0], k, e).is_err());
    assert!(Interp1::new(vec![0.0, 0.0], vec![1.0, 2.0], k, e).is_err());
    assert!(Interp1::new(vec![1.0, 0.0], vec![1.0, 2.0], k, e).is_err());
    assert!(Interp1::new(vec![0.0, f64::NAN], vec![1.0, 2.0], k, e).is_err());
    assert!(Interp1::new(vec![0.0, 1.0], vec![1.0, f64::INFINITY], k, e).is_err());
    assert!(Interp1::new(vec![0.0, 1.0], vec![1.0], k, e).is_err());
    assert!(GridInterp::new(vec![], vec![], e).is_err());
    assert!(GridInterp::new(vec![vec![0.0, 1.0]; 9], vec![0.0; 512], e).is_err());
    assert!(GridInterp::new(vec![vec![0.0, 1.0]], vec![0.0; 3], e).is_err());
    // Exact ends with Error mode are inside.
    let i2 = Interp1::new(
        vec![-1.0, 0.0, 2.0],
        vec![5.0, 6.0, 7.0],
        Interp1Kind::NaturalCubic,
        e,
    )
    .unwrap();
    assert_eq!(i2.eval(-1.0).unwrap(), 5.0);
    assert_eq!(i2.eval(2.0).unwrap(), 7.0);
    assert!(i2.eval(2.0 + 1e-15).is_err());
}

#[test]
#[ignore = "defect D8: Linear extrapolation with an infinite query returns Ok(NaN) (Interp1 with zero end slope; GridInterp always) (see validation/reports/core-verification.md)"]
fn v_interp_linear_extrapolation_infinite_query() {
    // ±inf is not NaN, so it passes the NaN check; with Linear extrapolation the result is
    // inf·0 = NaN. Spec: Err (InvalidInput/OutOfDomain) or a non-NaN value.
    let i1 = Interp1::new(
        vec![0.0, 1.0, 2.0],
        vec![0.0, 1.0, 1.0],
        Interp1Kind::Linear,
        Extrapolation::Linear,
    )
    .unwrap();
    let r = i1.eval(f64::INFINITY);
    assert!(r.as_ref().map_or(true, |v| !v.is_nan()), "Interp1 → {r:?}");
    let g = GridInterp::new(vec![vec![0.0, 1.0]], vec![1.0, 2.0], Extrapolation::Linear).unwrap();
    let r = g.eval(&[f64::INFINITY]);
    assert!(
        r.as_ref().map_or(true, |v| !v.is_nan()),
        "GridInterp → {r:?}"
    );
}

#[test]
#[ignore = "defect D9: axes whose spacing overflows (e.g. [-1e308, 1e308]) are accepted and evaluate wrongly (see validation/reports/core-verification.md)"]
fn v_interp_axis_spacing_overflow() {
    // x = [−1e308, 1e308] is strictly increasing and finite, but x1 − x0 = inf, so t = 0 for
    // every interior query and the midpoint returns y0. Spec: Err at construction or the
    // correct midpoint value (y0 + y1)/2 = 1.
    match Interp1::new(
        vec![-1e308, 1e308],
        vec![0.0, 2.0],
        Interp1Kind::Linear,
        Extrapolation::Error,
    ) {
        Err(_) => {}
        Ok(i) => assert_eq!(i.eval(0.0).unwrap(), 1.0),
    }
    match GridInterp::new(
        vec![vec![-1e308, 1e308]],
        vec![0.0, 2.0],
        Extrapolation::Error,
    ) {
        Err(_) => {}
        Ok(g) => assert_eq!(g.eval(&[0.0]).unwrap(), 1.0),
    }
}
