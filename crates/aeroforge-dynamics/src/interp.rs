//! Multilinear interpolation of aero/propulsion tables (up to [`MAX_DIM`] axes): a thin adapter
//! over `aeroforge_core::interp::RectGrid` (issue #26), which computes the cell weights once
//! per query and applies them to every coefficient array of the table.
//!
//! Data are stored row-major with the **last axis fastest** (aero-table contract v1).
//! Queries outside an axis range are **clamped to the end point and flagged** — never
//! extrapolated (contract: "flag and clamp"; core `Extrapolation::Clamp`). An axis of length 1
//! means the data are constant along it (any query value is accepted and is *not* flagged);
//! such axes are dropped before the core grid is built, which leaves the row-major offsets
//! unchanged. A NaN coordinate (on an axis of length ≥ 2) is flagged and gives NaN for every
//! array.
//!
//! Algorithm (core): per axis find `i` with `x_i ≤ x ≤ x_{i+1}` by binary search, weight
//! `t = (x − x_i)/(x_{i+1} − x_i)`, then `f = Σ_corners Π_k w_k f(corner)` over the `2^n`
//! corners in a fixed order (tensor-product linear interpolation). Exact for functions that are
//! affine in each coordinate separately. The arithmetic is that of the former local
//! implementation: the dropped length-1 axes only contributed terms `0·f`, which never change
//! the sum (it starts at `+0.0`, so it is never `−0.0`), so results are bit-identical.
use crate::error::{DynamicsError, Result};
use aeroforge_core::interp::{Extrapolation, GridWeights, RectGrid};

/// Maximum number of grid axes supported.
pub const MAX_DIM: usize = 3;

/// A rectilinear grid with strictly increasing axes.
#[derive(Debug, Clone, PartialEq)]
pub struct Grid {
    axes: Vec<Vec<f64>>,
    /// Axes of length ≥ 2 (indices into `axes`), in order.
    kept: Vec<usize>,
    /// Core grid over the kept axes; `None` when every axis has length 1 (constant data).
    core: Option<RectGrid>,
    size: usize,
}

/// Interpolation weights for one query point; reusable across arrays defined on the same grid.
#[derive(Debug, Clone, Copy)]
pub struct Weights {
    /// `None`: constant grid, or a NaN coordinate (`nan`).
    inner: Option<GridWeights>,
    nan: bool,
    /// Bit `k` set when axis `k` was clamped (query outside the axis range) or is NaN.
    pub clamped: u8,
}

impl Grid {
    /// Build a grid. `name` is used in error messages.
    ///
    /// Errors: more than [`MAX_DIM`] or zero axes, an empty axis, non-finite or not strictly
    /// increasing values, or an axis span that overflows f64.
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
        let kept: Vec<usize> = (0..axes.len()).filter(|&k| axes[k].len() >= 2).collect();
        let core = if kept.is_empty() {
            None
        } else {
            let ax = kept.iter().map(|&k| axes[k].clone()).collect();
            Some(
                RectGrid::new(ax, Extrapolation::Clamp)
                    .map_err(|e| DynamicsError::InvalidModel(format!("{name}: {e}")))?,
            )
        };
        let size = axes.iter().map(Vec::len).product();
        Ok(Self {
            axes,
            kept,
            core,
            size,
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

    /// Compute interpolation weights at `x` (`x.len() ≥ ndim()`; extra entries ignored).
    /// Out-of-range coordinates are clamped and flagged in [`Weights::clamped`]; NaN
    /// coordinates are flagged and give NaN results.
    pub fn locate(&self, x: &[f64]) -> Weights {
        let mut q = [0.0f64; MAX_DIM];
        let mut nan = false;
        let mut flags = 0u8;
        for (i, &k) in self.kept.iter().enumerate() {
            let (a, v) = (&self.axes[k], x[k]);
            q[i] = v;
            if v.is_nan() {
                nan = true;
                flags |= 1 << k;
            } else if v < a[0] || v > a[a.len() - 1] {
                flags |= 1 << k;
            }
        }
        let inner = match (&self.core, nan) {
            (Some(g), false) => g.locate(&q[..self.kept.len()]).ok(),
            _ => None,
        };
        // the core reports the same clamped axes (bit i for kept axis i), computed above
        Weights {
            nan: nan || (self.core.is_some() && inner.is_none()),
            inner,
            clamped: flags,
        }
    }
}

impl Weights {
    /// Interpolated value of `data` (which must have been checked with [`Grid::check_data`]).
    /// NaN after a NaN coordinate (and if the core reports an error, which checked data cannot
    /// cause: a wrong length or a non-finite result).
    #[inline]
    pub fn apply(&self, data: &[f64]) -> f64 {
        match (self.inner, self.nan) {
            (_, true) => f64::NAN,
            (Some(w), false) => w.apply(data).unwrap_or(f64::NAN),
            // all axes of length 1: Σ over the corners as in the general case (+0.0 + f)
            (None, false) => 0.0 + data[0],
        }
    }

    /// [`Weights::apply`] for several arrays (`out[j]` for `data[j]`), corner weights computed
    /// once; bit-identical to calling `apply` on each.
    #[inline]
    pub fn apply_many(&self, data: &[&[f64]], out: &mut [f64]) {
        match (self.inner, self.nan) {
            (Some(w), false) if w.apply_many(data, out).is_ok() => {}
            (None, false) => {
                for (o, d) in out.iter_mut().zip(data) {
                    *o = 0.0 + d[0];
                }
            }
            _ => out.fill(f64::NAN),
        }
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
