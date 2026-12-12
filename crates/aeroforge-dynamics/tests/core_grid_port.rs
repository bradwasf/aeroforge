//! Issue #26: the dynamics table grid is now an adapter over `aeroforge_core::interp::RectGrid`.
//! Reference: the former local implementation (`src/interp.rs` before the move), reproduced
//! verbatim below (with a stand-in error type). Criterion (fixed before running):
//! bit-identical results and identical clamp flags for every query, including length-1 axes,
//! knots, out-of-range, infinite and NaN coordinates.
#![allow(dead_code)]
use aeroforge_dynamics::interp::Grid;

mod old {
    #[derive(Debug)]
    pub enum DynamicsError {
        InvalidModel(String),
    }
    pub type Result<T> = std::result::Result<T, DynamicsError>;

    /// Maximum number of grid axes supported.
    pub const MAX_DIM: usize = 3;
    const MAX_CORNERS: usize = 1 << MAX_DIM;

    /// A rectilinear grid with strictly increasing axes.
    #[derive(Debug, Clone, PartialEq)]
    pub struct Grid {
        axes: Vec<Vec<f64>>,
        strides: [usize; MAX_DIM],
        size: usize,
    }

    /// Interpolation weights for one query point; reusable across arrays defined on the same grid.
    #[derive(Debug, Clone, Copy)]
    pub struct Weights {
        idx: [usize; MAX_CORNERS],
        w: [f64; MAX_CORNERS],
        n: usize,
        /// Bit `k` set when axis `k` was clamped (query outside the axis range).
        pub clamped: u8,
    }

    impl Grid {
        /// Build a grid. `name` is used in error messages.
        ///
        /// Errors: more than [`MAX_DIM`] or zero axes, an empty axis, non-finite or not strictly
        /// increasing values.
        pub fn new(name: &str, axes: Vec<Vec<f64>>) -> Result<Self> {
            if axes.is_empty() || axes.len() > MAX_DIM {
                return Err(DynamicsError::InvalidModel(format!(
                    "{name}: grid must have 1..={MAX_DIM} axes, got {}",
                    axes.len()
                )));
            }
            for (k, a) in axes.iter().enumerate() {
                if a.is_empty() {
                    return Err(DynamicsError::InvalidModel(format!(
                        "{name}: axis {k} is empty"
                    )));
                }
                if a.iter().any(|v| !v.is_finite()) {
                    return Err(DynamicsError::InvalidModel(format!(
                        "{name}: axis {k} has non-finite values"
                    )));
                }
                if a.windows(2).any(|w| w[1] <= w[0]) {
                    return Err(DynamicsError::InvalidModel(format!(
                        "{name}: axis {k} is not strictly increasing"
                    )));
                }
            }
            let mut strides = [0usize; MAX_DIM];
            let mut s = 1usize;
            for k in (0..axes.len()).rev() {
                strides[k] = s;
                s *= axes[k].len();
            }
            Ok(Self {
                axes,
                strides,
                size: s,
            })
        }

        /// Number of axes.
        pub fn ndim(&self) -> usize {
            self.axes.len()
        }

        /// Total number of grid points (required data length).
        pub fn size(&self) -> usize {
            self.size
        }

        /// Axis `k` values.
        pub fn axis(&self, k: usize) -> &[f64] {
            &self.axes[k]
        }

        /// Check that `data` has the grid size and finite entries.
        pub fn check_data(&self, name: &str, data: &[f64]) -> Result<()> {
            if data.len() != self.size {
                return Err(DynamicsError::InvalidModel(format!(
                    "{name}: expected {} values (product of axis lengths), got {}",
                    self.size,
                    data.len()
                )));
            }
            if data.iter().any(|v| !v.is_finite()) {
                return Err(DynamicsError::InvalidModel(format!(
                    "{name}: non-finite values"
                )));
            }
            Ok(())
        }

        /// Compute interpolation weights at `x` (`x.len() == ndim()`; extra entries ignored).
        /// Out-of-range coordinates are clamped and flagged in [`Weights::clamped`]; NaN
        /// coordinates are flagged and propagate NaN weights.
        pub fn locate(&self, x: &[f64]) -> Weights {
            let nd = self.axes.len();
            let mut lo = [0usize; MAX_DIM];
            let mut t = [0.0f64; MAX_DIM];
            let mut clamped = 0u8;
            for k in 0..nd {
                let a = &self.axes[k];
                let xv = x[k];
                if a.len() == 1 {
                    lo[k] = 0;
                    t[k] = 0.0;
                    continue;
                }
                let last = a.len() - 1;
                if xv.is_nan() {
                    clamped |= 1 << k;
                    lo[k] = 0;
                    t[k] = f64::NAN;
                } else if xv <= a[0] {
                    if xv < a[0] {
                        clamped |= 1 << k;
                    }
                    lo[k] = 0;
                    t[k] = 0.0;
                } else if xv >= a[last] {
                    if xv > a[last] {
                        clamped |= 1 << k;
                    }
                    lo[k] = last - 1;
                    t[k] = 1.0;
                } else {
                    // first index with a[i] > xv, minus one
                    let i = a.partition_point(|&v| v <= xv) - 1;
                    lo[k] = i;
                    t[k] = (xv - a[i]) / (a[i + 1] - a[i]);
                }
            }
            let n = 1usize << nd;
            let mut idx = [0usize; MAX_CORNERS];
            let mut w = [0.0f64; MAX_CORNERS];
            for c in 0..n {
                let mut flat = 0usize;
                let mut wc = 1.0;
                for k in 0..nd {
                    let hi = (c >> k) & 1 == 1;
                    let single = self.axes[k].len() == 1;
                    let i = if hi && !single { lo[k] + 1 } else { lo[k] };
                    flat += i * self.strides[k];
                    wc *= if hi { t[k] } else { 1.0 - t[k] };
                }
                idx[c] = flat;
                w[c] = wc;
            }
            Weights { idx, w, n, clamped }
        }
    }

    impl Weights {
        /// Interpolated value of `data` (which must have been checked with [`Grid::check_data`]).
        #[inline]
        pub fn apply(&self, data: &[f64]) -> f64 {
            let mut s = 0.0;
            for c in 0..self.n {
                s += self.w[c] * data[self.idx[c]];
            }
            s
        }
    }

    pub(crate) fn build(axes: Vec<Vec<f64>>) -> Grid {
        Grid::new("t", axes).unwrap()
    }
    pub(crate) fn eval(g: &Grid, x: &[f64], data: &[f64]) -> (f64, u8) {
        let w = g.locate(x);
        (w.apply(data), w.clamped)
    }
}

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

#[test]
fn adapter_is_bit_identical_to_the_former_grid() {
    let mut rng = Rng(2626);
    let mut n = 0usize;
    for case in 0..3000 {
        let nd = 1 + case % 3;
        let axes: Vec<Vec<f64>> = (0..nd)
            .map(|_| {
                let len = 1 + rng.below(4);
                let mut a = vec![rng.range(-2.0, 2.0)];
                for _ in 1..len {
                    let l = *a.last().unwrap();
                    a.push(l + rng.range(1e-3, 1.5));
                }
                a
            })
            .collect();
        let size: usize = axes.iter().map(Vec::len).product();
        let data: Vec<f64> = (0..size)
            .map(|_| match rng.below(10) {
                0 => -0.0,
                1 => 0.0,
                _ => rng.range(-5.0, 5.0),
            })
            .collect();
        let g_new = Grid::new("t", axes.clone()).unwrap();
        let g_old = old::build(axes.clone());
        for _ in 0..20 {
            let x: Vec<f64> = axes
                .iter()
                .map(|a| match rng.below(9) {
                    0 => a[rng.below(a.len())],
                    1 => a[0] - rng.range(0.0, 1.0),
                    2 => a[a.len() - 1] + rng.range(0.0, 1.0),
                    3 if rng.below(10) == 0 => f64::NAN,
                    4 if rng.below(10) == 0 => f64::INFINITY,
                    5 if rng.below(10) == 0 => f64::NEG_INFINITY,
                    _ => rng.range(a[0] - 0.1, a[a.len() - 1] + 0.1),
                })
                .collect();
            let (v_old, c_old) = old::eval(&g_old, &x, &data);
            let w = g_new.locate(&x);
            let v_new = w.apply(&data);
            assert_eq!(w.clamped, c_old, "{axes:?} {x:?}");
            assert!(
                v_new.to_bits() == v_old.to_bits() || (v_new.is_nan() && v_old.is_nan()),
                "{axes:?} {x:?}: {v_new} vs {v_old}"
            );
            let mut out = [0.0; 2];
            w.apply_many(&[&data, &data], &mut out);
            assert!(
                out.iter()
                    .all(|o| o.to_bits() == v_new.to_bits() || (o.is_nan() && v_new.is_nan()))
            );
            n += 1;
        }
    }
    assert_eq!(n, 60_000);
}
