//! Issue #26: the least-squares solver ([`least_squares`]) and multi-array grid evaluation
//! ([`RectGrid`] / [`GridWeights`]).
//!
//! References and tolerances (fixed before running):
//! * least squares: analytic solutions (stated per test); a stopped run must be an `Err`
//!   carrying its last iterate, whose residual norm is recomputed here and must equal the
//!   reported one exactly (same arithmetic);
//! * multi-array grids: bit equality (`f64::to_bits`) with the single-array path
//!   [`GridInterp::eval`] on every array, every query and every extrapolation mode.
use aeroforge_core::interp::{Extrapolation, GRID_MAX_DIMS, GridInterp, GridWeights, RectGrid};
use aeroforge_core::roots::{LeastSquaresOptions, least_squares};
use aeroforge_core::{CoreError, LeastSquaresStop};

fn norm(r: &[f64]) -> f64 {
    // the solver's residual norm (nalgebra's Euclidean norm, as documented)
    nalgebra::DVector::from_column_slice(r).norm()
}

fn opts(ftol: f64, max_iter: usize) -> LeastSquaresOptions {
    LeastSquaresOptions { ftol, max_iter }
}

#[test]
fn consistent_overdetermined_system_converges() {
    // r = (x0 − 1, x1 − 2, x0 + x1 − 3): unique zero at (1, 2)
    let f = |x: &[f64], r: &mut [f64]| {
        r[0] = x[0] - 1.0;
        r[1] = x[1] - 2.0;
        r[2] = x[0] + x[1] - 3.0;
    };
    let s = least_squares(f, &[10.0, -7.0], 3, &opts(1e-12, 50)).unwrap();
    assert!(s.residual_norm <= 1e-12);
    assert!(
        (s.x[0] - 1.0).abs() < 1e-11 && (s.x[1] - 2.0).abs() < 1e-11,
        "{:?}",
        s.x
    );
}

#[test]
fn underdetermined_system_converges() {
    // one equation x0 + x1 + x2 = 6 in three unknowns: any point of the plane is a solution
    let f = |x: &[f64], r: &mut [f64]| r[0] = x[0] + x[1] + x[2] - 6.0;
    let s = least_squares(f, &[0.0, 0.0, 0.0], 1, &opts(1e-12, 50)).unwrap();
    assert!((s.x.iter().sum::<f64>() - 6.0).abs() <= 1e-12);
}

#[test]
fn inconsistent_system_is_an_error_with_the_last_iterate() {
    // r = (x − 1, x − 3): min ‖r‖ = √2 at x = 2 (normal equation 2x − 4 = 0), so ftol = 1e-10
    // is unreachable. The solver must not present the minimiser as converged.
    let f = |x: &[f64], r: &mut [f64]| {
        r[0] = x[0] - 1.0;
        r[1] = x[0] - 3.0;
    };
    match least_squares(f, &[7.0], 2, &opts(1e-10, 200)) {
        Err(CoreError::LeastSquaresStopped {
            stop,
            iterations,
            residual,
            last_iterate,
        }) => {
            assert!(matches!(
                stop,
                LeastSquaresStop::NoDescent | LeastSquaresStop::MaxIterations
            ));
            assert!(iterations >= 1);
            assert!((last_iterate[0] - 2.0).abs() < 1e-6, "{last_iterate:?}");
            let mut r = [0.0; 2];
            f(&last_iterate, &mut r);
            assert_eq!(residual.to_bits(), norm(&r).to_bits());
            assert!(residual >= 2f64.sqrt() * (1.0 - 1e-15));
        }
        other => panic!("expected LeastSquaresStopped, got {other:?}"),
    }
}

#[test]
fn iteration_limit_reports_max_iterations_and_a_descent_iterate() {
    // Rosenbrock residuals r = (10 (x1 − x0²), 1 − x0), zero at (1, 1); from (−1.2, 1) two
    // iterations cannot reach 1e-12. The last iterate has a smaller residual than x0 (only
    // residual-decreasing steps are accepted).
    let f = |x: &[f64], r: &mut [f64]| {
        r[0] = 10.0 * (x[1] - x[0] * x[0]);
        r[1] = 1.0 - x[0];
    };
    let x0 = [-1.2, 1.0];
    let mut r0 = [0.0; 2];
    f(&x0, &mut r0);
    let e = least_squares(f, &x0, 2, &opts(1e-12, 2)).unwrap_err();
    let CoreError::LeastSquaresStopped {
        stop,
        iterations,
        residual,
        last_iterate,
    } = e
    else {
        panic!("{e:?}")
    };
    assert_eq!(stop, LeastSquaresStop::MaxIterations);
    assert_eq!(iterations, 2);
    let mut r = [0.0; 2];
    f(&last_iterate, &mut r);
    assert_eq!(residual.to_bits(), norm(&r).to_bits());
    assert!(residual < norm(&r0));
    // and with enough iterations it converges to (1, 1)
    let s = least_squares(f, &x0, 2, &opts(1e-12, 200)).unwrap();
    assert!((s.x[0] - 1.0).abs() < 1e-10 && (s.x[1] - 1.0).abs() < 1e-10);
}

#[test]
fn non_finite_start_is_reported_with_the_start() {
    let f = |x: &[f64], r: &mut [f64]| r[0] = (x[0] - 2.0).sqrt();
    let e = least_squares(f, &[1.0], 1, &opts(1e-10, 10)).unwrap_err();
    assert!(
        matches!(&e, CoreError::LeastSquaresStopped { stop: LeastSquaresStop::NonFiniteStart,
            iterations: 0, last_iterate, .. } if last_iterate == &vec![1.0]),
        "{e:?}"
    );
    assert!(e.to_string().contains("non-finite residual"));
}

#[test]
fn least_squares_rejects_invalid_input() {
    let f = |_x: &[f64], r: &mut [f64]| r[0] = 0.0;
    for (x0, m, o) in [
        (vec![], 1, opts(1e-10, 10)),
        (vec![f64::NAN], 1, opts(1e-10, 10)),
        (vec![1.0], 0, opts(1e-10, 10)),
        (vec![1.0], 1, opts(0.0, 10)),
        (vec![1.0], 1, opts(f64::NAN, 10)),
        (vec![1.0], 1, opts(1e-10, 0)),
    ] {
        assert!(
            matches!(
                least_squares(f, &x0, m, &o),
                Err(CoreError::InvalidInput(_))
            ),
            "{x0:?} {m}"
        );
    }
}

// ---------------------------------------------------------------------------------------------
// multi-array grid evaluation
// ---------------------------------------------------------------------------------------------

/// Small deterministic generator (SplitMix64), so the test needs no extra dependency.
struct Rng(u64);
impl Rng {
    fn next(&mut self) -> u64 {
        self.0 = self.0.wrapping_add(0x9E37_79B9_7F4A_7C15);
        let mut z = self.0;
        z = (z ^ (z >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
        z = (z ^ (z >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
        z ^ (z >> 31)
    }
    fn unit(&mut self) -> f64 {
        (self.next() >> 11) as f64 / (1u64 << 53) as f64
    }
    fn range(&mut self, lo: f64, hi: f64) -> f64 {
        lo + (hi - lo) * self.unit()
    }
    fn below(&mut self, n: usize) -> usize {
        (self.next() % n as u64) as usize
    }
}

fn random_axes(rng: &mut Rng, nd: usize) -> Vec<Vec<f64>> {
    (0..nd)
        .map(|_| {
            let n = 2 + rng.below(if nd > 5 { 2 } else { 4 });
            let mut a = vec![rng.range(-3.0, 3.0)];
            for _ in 1..n {
                let last = *a.last().unwrap();
                a.push(last + rng.range(1e-3, 2.0));
            }
            a
        })
        .collect()
}

fn query(rng: &mut Rng, axes: &[Vec<f64>]) -> Vec<f64> {
    axes.iter()
        .map(|a| match rng.below(5) {
            0 => a[rng.below(a.len())], // on a knot (both ends included)
            1 => a[0] - rng.range(0.0, 2.0),
            2 => a[a.len() - 1] + rng.range(0.0, 2.0),
            _ => rng.range(a[0], a[a.len() - 1]),
        })
        .collect()
}

#[test]
fn multi_array_evaluation_is_bit_identical_to_single_array_eval() {
    let mut rng = Rng(26);
    let mut checked = 0usize;
    for case in 0..400 {
        let nd = 1 + case % GRID_MAX_DIMS;
        let axes = random_axes(&mut rng, nd);
        let size: usize = axes.iter().map(Vec::len).product();
        let k = 1 + rng.below(5);
        let arrays: Vec<Vec<f64>> = (0..k)
            .map(|_| {
                (0..size)
                    .map(|_| rng.range(-1.0, 1.0) * 10f64.powi(rng.below(7) as i32 - 3))
                    .collect()
            })
            .collect();
        for ext in [
            Extrapolation::Error,
            Extrapolation::Clamp,
            Extrapolation::Linear,
        ] {
            let grid = RectGrid::new(axes.clone(), ext).unwrap();
            let singles: Vec<GridInterp> = arrays
                .iter()
                .map(|v| GridInterp::new(axes.clone(), v.clone(), ext).unwrap())
                .collect();
            let refs: Vec<&[f64]> = arrays.iter().map(Vec::as_slice).collect();
            for _ in 0..8 {
                let q = query(&mut rng, &axes);
                let w = grid.locate(&q);
                let w2 = singles[0].weights(&q);
                match (&w, &singles[0].eval(&q)) {
                    (Ok(w), Ok(_)) => {
                        assert_eq!(w2.as_ref().ok(), Some(w));
                        let mut out = vec![f64::NAN; k];
                        w.apply_many(&refs, &mut out).unwrap();
                        for j in 0..k {
                            let e = singles[j].eval(&q).unwrap();
                            assert_eq!(out[j].to_bits(), e.to_bits(), "{q:?} {ext:?}");
                            assert_eq!(w.apply(&arrays[j]).unwrap().to_bits(), e.to_bits());
                        }
                        let outside: u32 = (0..nd)
                            .filter(|&i| q[i] < axes[i][0] || q[i] > axes[i][axes[i].len() - 1])
                            .map(|i| 1u32 << i)
                            .sum();
                        assert_eq!(w.outside(), outside);
                        checked += 1;
                    }
                    (Err(e1), Err(e2)) => {
                        assert_eq!(e1, e2);
                        assert_eq!(w2.as_ref().err(), Some(e1));
                    }
                    (a, b) => panic!("locate {a:?} vs eval {b:?}"),
                }
            }
        }
    }
    assert!(checked > 5000, "{checked}");
}

#[test]
fn grid_weights_errors() {
    let g = RectGrid::new(vec![vec![0.0, 1.0], vec![0.0, 2.0]], Extrapolation::Linear).unwrap();
    let w: GridWeights = g.locate(&[0.5, 1.0]).unwrap();
    assert!(matches!(
        w.apply(&[1.0; 3]),
        Err(CoreError::InvalidInput(_))
    ));
    let mut out = [0.0; 2];
    assert!(matches!(
        w.apply_many(&[&[1.0; 4], &[1.0; 3]], &mut out),
        Err(CoreError::InvalidInput(_))
    ));
    assert!(matches!(
        w.apply_many(&[&[1.0; 4]], &mut out),
        Err(CoreError::InvalidInput(_))
    ));
    assert!(matches!(
        w.apply(&[1.0, f64::NAN, 1.0, 1.0]),
        Err(CoreError::OutOfDomain(_))
    ));
    assert!(matches!(g.locate(&[0.5]), Err(CoreError::InvalidInput(_))));
    assert!(matches!(
        g.locate(&[f64::NAN, 0.0]),
        Err(CoreError::InvalidInput(_))
    ));
    assert!(RectGrid::new(vec![vec![0.0]], Extrapolation::Clamp).is_err());
    assert_eq!(g.size(), 4);
    assert_eq!(g.ndim(), 2);
}
