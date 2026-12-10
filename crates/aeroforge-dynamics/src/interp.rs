//! Allocation-free multilinear interpolation on rectilinear grids (up to [`MAX_DIM`] axes).
//!
//! Data are stored row-major with the **last axis fastest** (aero-table contract v1).
//! Queries outside an axis range are **clamped to the end point and flagged** — never
//! extrapolated (contract: "flag and clamp"). An axis of length 1 means the data are constant
//! along it (any query value is accepted and is *not* flagged).
//!
//! Algorithm: per axis find `i` with `x_i ≤ x ≤ x_{i+1}` by binary search, weight
//! `t = (x − x_i)/(x_{i+1} − x_i)`, then `f = Σ_corners Π_k w_k f(corner)` over the `2^n`
//! corners (tensor-product linear interpolation). Exact for functions that are affine in each
//! coordinate separately.
//!
//! Note (Core-math dependency): `aeroforge_core::interp::GridInterp` was not yet available on
//! `feat/core-math` when this module was written; this local, allocation-free version is
//! specialised for the table contract (shared weights for many coefficient arrays).
use crate::error::{DynamicsError, Result};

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

#[cfg(test)]
mod tests {
    use super::*;

    fn grid3() -> Grid {
        Grid::new(
            "t",
            vec![
                vec![-1.0, 0.0, 2.0],
                vec![0.0, 1.0],
                vec![0.0, 0.5, 1.0, 3.0],
            ],
        )
        .unwrap()
    }

    #[test]
    fn exact_for_multilinear_functions() {
        // f = 1 + 2x − 3y + 0.5z + xy − 2yz + 0.25xyz is affine in each coordinate separately,
        // so tensor-product linear interpolation reproduces it exactly (rounding only).
        // Tolerance 1e-13 ≈ 50 ε times |f| ≤ 20.
        let f = |x: f64, y: f64, z: f64| {
            1.0 + 2.0 * x - 3.0 * y + 0.5 * z + x * y - 2.0 * y * z + 0.25 * x * y * z
        };
        let g = grid3();
        let mut data = Vec::new();
        for &x in g.axis(0) {
            for &y in g.axis(1) {
                for &z in g.axis(2) {
                    data.push(f(x, y, z));
                }
            }
        }
        g.check_data("t", &data).unwrap();
        for &(x, y, z) in &[
            (0.3, 0.7, 2.2),
            (-0.99, 0.01, 0.1),
            (1.5, 0.5, 0.75),
            (2.0, 1.0, 3.0),
        ] {
            let w = g.locate(&[x, y, z]);
            assert_eq!(w.clamped, 0);
            assert!((w.apply(&data) - f(x, y, z)).abs() < 1e-13);
        }
    }

    #[test]
    fn clamps_and_flags() {
        let g = Grid::new("t", vec![vec![0.0, 1.0], vec![5.0]]).unwrap();
        let data = [10.0, 20.0];
        let w = g.locate(&[-3.0, 99.0]);
        assert_eq!(w.clamped, 0b01); // length-1 axis never flags
        assert_eq!(w.apply(&data), 10.0);
        let w = g.locate(&[4.0, 5.0]);
        assert_eq!(w.clamped, 0b01);
        assert_eq!(w.apply(&data), 20.0);
        let w = g.locate(&[0.25, 5.0]);
        assert_eq!(w.clamped, 0);
        assert!((w.apply(&data) - 12.5).abs() < 1e-15);
        let w = g.locate(&[f64::NAN, 5.0]);
        assert_eq!(w.clamped, 1);
        assert!(w.apply(&data).is_nan());
    }

    #[test]
    fn rejects_bad_grids() {
        assert!(Grid::new("t", vec![]).is_err());
        assert!(Grid::new("t", vec![vec![0.0, 0.0]]).is_err());
        assert!(Grid::new("t", vec![vec![1.0, 0.0]]).is_err());
        assert!(Grid::new("t", vec![vec![]]).is_err());
        assert!(Grid::new("t", vec![vec![0.0]; 4]).is_err());
        let g = Grid::new("t", vec![vec![0.0, 1.0]]).unwrap();
        assert!(g.check_data("d", &[1.0]).is_err());
        assert!(g.check_data("d", &[1.0, f64::NAN]).is_err());
    }
}
