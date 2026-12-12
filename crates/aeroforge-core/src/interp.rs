//! Interpolation: 1-D ([`Interp1`]: linear, natural cubic spline, PCHIP) and N-D multilinear on
//! rectilinear grids ([`GridInterp`]). Both validate their data at construction (including
//! deserialisation) and evaluate without heap allocation. Methods: `docs/modules/core.md` §6.

use crate::{CoreError, Result};
use serde::{Deserialize, Serialize};

/// Behaviour for queries outside the data range.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum Extrapolation {
    /// Return `CoreError::OutOfDomain`.
    Error,
    /// Use the value at the nearest end of the range (per axis for grids).
    Clamp,
    /// Extend linearly: 1-D uses the end value and end slope of the interpolant; grids extend
    /// the multilinear form of the end cell.
    Linear,
}

/// 1-D interpolation method.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum Interp1Kind {
    /// Piecewise linear (C⁰).
    Linear,
    /// Natural cubic spline (C², zero second derivative at both ends).
    NaturalCubic,
    /// Piecewise cubic Hermite with Fritsch–Carlson monotonicity limiter (C¹; preserves
    /// monotonicity of monotone data).
    Pchip,
}

fn validate_axis(x: &[f64], name: &str) -> Result<()> {
    if x.len() < 2 {
        return Err(CoreError::InvalidInput(format!(
            "{name}: need at least 2 points, got {}",
            x.len()
        )));
    }
    if x.iter().any(|v| !v.is_finite()) {
        return Err(CoreError::InvalidInput(format!("{name}: non-finite value")));
    }
    if let Some(i) = x.windows(2).position(|w| w[1] <= w[0]) {
        return Err(CoreError::InvalidInput(format!(
            "{name}: not strictly increasing at index {}",
            i + 1
        )));
    }
    // Strictly increasing finite values can still have a span (and spacings) that overflow,
    // e.g. [−1e308, 1e308]; local coordinates would then be 0 or NaN.
    let span = x[x.len() - 1] - x[0];
    if !span.is_finite() {
        return Err(CoreError::InvalidInput(format!(
            "{name}: axis span {span} overflows f64"
        )));
    }
    Ok(())
}

/// Interval index `i ∈ [0, n−2]` and local coordinate `t = (x − a_i)/(a_{i+1} − a_i)`
/// (outside [0,1] when `x` is outside the axis range).
#[inline]
fn locate(a: &[f64], x: f64) -> (usize, f64) {
    let n = a.len();
    let i = a.partition_point(|v| *v <= x).saturating_sub(1).min(n - 2);
    (i, (x - a[i]) / (a[i + 1] - a[i]))
}

#[derive(Serialize, Deserialize)]
struct Interp1Spec {
    x: Vec<f64>,
    y: Vec<f64>,
    kind: Interp1Kind,
    extrapolation: Extrapolation,
}

/// 1-D interpolant `y(x)` through points `(x_i, y_i)` with strictly increasing `x`.
///
/// Cubic kinds are stored in Hermite form (node values and node slopes `d_i`), so both share
/// one evaluation routine. Serialises as `{x, y, kind, extrapolation}`; slopes are recomputed
/// and data re-validated on deserialisation.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(try_from = "Interp1Spec", into = "Interp1Spec")]
pub struct Interp1 {
    x: Vec<f64>,
    y: Vec<f64>,
    kind: Interp1Kind,
    extrapolation: Extrapolation,
    d: Vec<f64>,
}

impl TryFrom<Interp1Spec> for Interp1 {
    type Error = CoreError;
    fn try_from(s: Interp1Spec) -> Result<Self> {
        Interp1::new(s.x, s.y, s.kind, s.extrapolation)
    }
}

impl From<Interp1> for Interp1Spec {
    fn from(i: Interp1) -> Self {
        Interp1Spec {
            x: i.x,
            y: i.y,
            kind: i.kind,
            extrapolation: i.extrapolation,
        }
    }
}

/// Node slopes of the natural cubic spline. Solves the tridiagonal system for the second
/// derivatives `M_i` (`M_0 = M_{n−1} = 0`):
/// `h_{i−1} M_{i−1} + 2(h_{i−1}+h_i) M_i + h_i M_{i+1} = 6(δ_i − δ_{i−1})`
/// by the Thomas algorithm (strictly diagonally dominant → stable without pivoting), then
/// `d_i = δ_i − h_i(2M_i + M_{i+1})/6`, `d_{n−1} = δ_{n−2} + h_{n−2}(M_{n−2} + 2M_{n−1})/6`.
fn natural_spline_slopes(x: &[f64], y: &[f64]) -> Vec<f64> {
    let n = x.len();
    let h: Vec<f64> = x.windows(2).map(|w| w[1] - w[0]).collect();
    let del: Vec<f64> = (0..n - 1).map(|i| (y[i + 1] - y[i]) / h[i]).collect();
    let mut m = vec![0.0; n];
    if n > 2 {
        let k = n - 2; // unknowns M_1..M_{n−2}
        let mut diag = vec![0.0; k];
        let mut rhs = vec![0.0; k];
        for j in 0..k {
            let i = j + 1;
            diag[j] = 2.0 * (h[i - 1] + h[i]);
            rhs[j] = 6.0 * (del[i] - del[i - 1]);
        }
        // Forward elimination (sub-diagonal h[i−1], super-diagonal h[i]).
        for j in 1..k {
            let w = h[j] / diag[j - 1];
            diag[j] -= w * h[j];
            rhs[j] -= w * rhs[j - 1];
        }
        m[k] = rhs[k - 1] / diag[k - 1];
        for j in (0..k - 1).rev() {
            m[j + 1] = (rhs[j] - h[j + 1] * m[j + 2]) / diag[j];
        }
    }
    let mut d = vec![0.0; n];
    for i in 0..n - 1 {
        d[i] = del[i] - h[i] * (2.0 * m[i] + m[i + 1]) / 6.0;
    }
    d[n - 1] = del[n - 2] + h[n - 2] * (m[n - 2] + 2.0 * m[n - 1]) / 6.0;
    d
}

/// PCHIP node slopes (Fritsch & Carlson 1980, see core.md §6.2):
/// 1. initial slopes: interior `d_k = (δ_{k−1} + δ_k)/2` if `δ_{k−1} δ_k > 0`, else 0;
///    ends `d_0 = δ_0`, `d_{n−1} = δ_{n−2}`;
/// 2. per interval: if `δ_k = 0` set `d_k = d_{k+1} = 0`; otherwise with `α = d_k/δ_k`,
///    `β = d_{k+1}/δ_k`, if `α² + β² > 9` scale both by `τ = 3/√(α² + β²)`.
///
/// The region `α, β ≥ 0, α² + β² ≤ 9` lies inside the monotonicity region of the cubic
/// Hermite interpolant, so monotone data give a monotone interpolant.
fn pchip_slopes(x: &[f64], y: &[f64]) -> Vec<f64> {
    let n = x.len();
    let del: Vec<f64> = (0..n - 1)
        .map(|i| (y[i + 1] - y[i]) / (x[i + 1] - x[i]))
        .collect();
    let mut d = vec![0.0; n];
    d[0] = del[0];
    d[n - 1] = del[n - 2];
    for k in 1..n - 1 {
        d[k] = if del[k - 1] * del[k] > 0.0 {
            0.5 * (del[k - 1] + del[k])
        } else {
            0.0
        };
    }
    for k in 0..n - 1 {
        if del[k] == 0.0 {
            d[k] = 0.0;
            d[k + 1] = 0.0;
            continue;
        }
        let a = d[k] / del[k];
        let b = d[k + 1] / del[k];
        // Sign mismatch (possible only at ends after a neighbour was zeroed) → zero the slope.
        let a = a.max(0.0);
        let b = b.max(0.0);
        d[k] = a * del[k];
        d[k + 1] = b * del[k];
        let s = a * a + b * b;
        if s > 9.0 {
            let tau = 3.0 / s.sqrt();
            d[k] = tau * a * del[k];
            d[k + 1] = tau * b * del[k];
        }
    }
    d
}

impl Interp1 {
    /// Build an interpolant. Errors: `InvalidInput` if `x` has < 2 points, is not strictly
    /// increasing, has a span that overflows f64, lengths differ, or any value is non-finite.
    pub fn new(
        x: Vec<f64>,
        y: Vec<f64>,
        kind: Interp1Kind,
        extrapolation: Extrapolation,
    ) -> Result<Self> {
        validate_axis(&x, "Interp1 x")?;
        if y.len() != x.len() {
            return Err(CoreError::InvalidInput(format!(
                "Interp1: x has {} points but y has {}",
                x.len(),
                y.len()
            )));
        }
        if y.iter().any(|v| !v.is_finite()) {
            return Err(CoreError::InvalidInput(
                "Interp1 y: non-finite value".into(),
            ));
        }
        let d = match kind {
            Interp1Kind::Linear => Vec::new(),
            Interp1Kind::NaturalCubic => natural_spline_slopes(&x, &y),
            Interp1Kind::Pchip => pchip_slopes(&x, &y),
        };
        Ok(Self {
            x,
            y,
            kind,
            extrapolation,
            d,
        })
    }

    /// Abscissae.
    pub fn x(&self) -> &[f64] {
        &self.x
    }
    /// Ordinates.
    pub fn y(&self) -> &[f64] {
        &self.y
    }
    /// Method.
    pub fn kind(&self) -> Interp1Kind {
        self.kind
    }
    /// Extrapolation mode.
    pub fn extrapolation(&self) -> Extrapolation {
        self.extrapolation
    }

    fn end_slope(&self, right: bool) -> f64 {
        let n = self.x.len();
        match self.kind {
            Interp1Kind::Linear => {
                let i = if right { n - 2 } else { 0 };
                (self.y[i + 1] - self.y[i]) / (self.x[i + 1] - self.x[i])
            }
            _ => self.d[if right { n - 1 } else { 0 }],
        }
    }

    /// Evaluate `(value, derivative)` at `xq`. No allocation.
    ///
    /// Errors: `InvalidInput` for NaN; `OutOfDomain` outside `[x_0, x_{n−1}]` with
    /// `Extrapolation::Error`, and for an infinite query (or a non-finite result) with
    /// `Extrapolation::Linear`.
    pub fn eval_with_deriv(&self, xq: f64) -> Result<(f64, f64)> {
        if xq.is_nan() {
            return Err(CoreError::InvalidInput("Interp1: NaN query".into()));
        }
        let n = self.x.len();
        let (x0, x1) = (self.x[0], self.x[n - 1]);
        if xq < x0 || xq > x1 {
            let right = xq > x1;
            let (xe, ye) = if right {
                (x1, self.y[n - 1])
            } else {
                (x0, self.y[0])
            };
            return match self.extrapolation {
                Extrapolation::Error => Err(CoreError::OutOfDomain(format!(
                    "Interp1: x = {xq} outside [{x0}, {x1}]"
                ))),
                Extrapolation::Clamp => Ok((ye, 0.0)),
                Extrapolation::Linear => {
                    let s = self.end_slope(right);
                    let v = ye + s * (xq - xe);
                    // An infinite query (or overflow) has no meaningful linear extension
                    // (inf·0 = NaN for a zero end slope).
                    if !v.is_finite() || xq.is_infinite() {
                        return Err(CoreError::OutOfDomain(format!(
                            "Interp1: linear extrapolation to x = {xq} is not finite"
                        )));
                    }
                    Ok((v, s))
                }
            };
        }
        let (i, t) = locate(&self.x, xq);
        let h = self.x[i + 1] - self.x[i];
        let (y0, y1) = (self.y[i], self.y[i + 1]);
        match self.kind {
            Interp1Kind::Linear => Ok((y0 + t * (y1 - y0), (y1 - y0) / h)),
            _ => {
                let (d0, d1) = (self.d[i], self.d[i + 1]);
                let t2 = t * t;
                let t3 = t2 * t;
                let h00 = 2.0 * t3 - 3.0 * t2 + 1.0;
                let h10 = t3 - 2.0 * t2 + t;
                let h01 = -2.0 * t3 + 3.0 * t2;
                let h11 = t3 - t2;
                let v = h00 * y0 + h10 * h * d0 + h01 * y1 + h11 * h * d1;
                let dh00 = 6.0 * t2 - 6.0 * t;
                let dh10 = 3.0 * t2 - 4.0 * t + 1.0;
                let dh01 = -dh00;
                let dh11 = 3.0 * t2 - 2.0 * t;
                let dv = (dh00 * y0 + dh01 * y1) / h + dh10 * d0 + dh11 * d1;
                Ok((v, dv))
            }
        }
    }

    /// Evaluate at `xq` (see [`Interp1::eval_with_deriv`]).
    pub fn eval(&self, xq: f64) -> Result<f64> {
        self.eval_with_deriv(xq).map(|v| v.0)
    }
}

/// Maximum number of dimensions of a [`GridInterp`] (bounds the stack work arrays and the
/// 2^N corner loop).
pub const GRID_MAX_DIMS: usize = 8;

#[derive(Serialize, Deserialize)]
struct GridSpec {
    axes: Vec<Vec<f64>>,
    values: Vec<f64>,
    extrapolation: Extrapolation,
}

/// Rectilinear grid (axes only) with an extrapolation mode: the cell location of a query,
/// [`GridWeights`], is shared by any number of value arrays defined on the grid (issue #26;
/// e.g. the six coefficient arrays of an aerodynamic table).
///
/// Axis rules, value layout (row-major, last axis fastest) and arithmetic are those of
/// [`GridInterp`], which evaluates through this type: [`GridWeights::apply`] and
/// [`GridWeights::apply_many`] are bit-identical to [`GridInterp::eval`] on each array.
///
/// Serialises as `{"axes": [...], "extrapolation": ...}` (issue #85 F4); deserialising
/// re-validates through [`RectGrid::new`], so an invalid grid is rejected, never built.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(try_from = "RectGridSpec", into = "RectGridSpec")]
pub struct RectGrid {
    axes: Vec<Vec<f64>>,
    extrapolation: Extrapolation,
    strides: Vec<usize>,
    size: usize,
}

#[derive(Serialize, Deserialize)]
struct RectGridSpec {
    axes: Vec<Vec<f64>>,
    extrapolation: Extrapolation,
}

impl TryFrom<RectGridSpec> for RectGrid {
    type Error = CoreError;
    fn try_from(s: RectGridSpec) -> Result<Self> {
        RectGrid::new(s.axes, s.extrapolation)
    }
}

impl From<RectGrid> for RectGridSpec {
    fn from(g: RectGrid) -> Self {
        RectGridSpec {
            axes: g.axes,
            extrapolation: g.extrapolation,
        }
    }
}

impl RectGrid {
    /// Build a grid.
    ///
    /// Errors: `InvalidInput` if there are 0 or more than `GRID_MAX_DIMS` axes, or any axis
    /// has < 2 points / is not strictly increasing / is non-finite / has a span that overflows
    /// f64, or the number of grid points overflows `usize`.
    pub fn new(axes: Vec<Vec<f64>>, extrapolation: Extrapolation) -> Result<Self> {
        let nd = axes.len();
        if nd == 0 || nd > GRID_MAX_DIMS {
            return Err(CoreError::InvalidInput(format!(
                "GridInterp: need 1..={GRID_MAX_DIMS} axes, got {nd}"
            )));
        }
        for (k, a) in axes.iter().enumerate() {
            validate_axis(a, &format!("GridInterp axis {k}"))?;
        }
        let size = axes
            .iter()
            .try_fold(1usize, |acc, a| acc.checked_mul(a.len()))
            .ok_or_else(|| CoreError::InvalidInput("GridInterp: grid too large".into()))?;
        let mut strides = vec![1usize; nd];
        for k in (0..nd - 1).rev() {
            strides[k] = strides[k + 1] * axes[k + 1].len();
        }
        Ok(Self {
            axes,
            extrapolation,
            strides,
            size,
        })
    }

    /// Number of dimensions.
    pub fn ndim(&self) -> usize {
        self.axes.len()
    }
    /// Axis breakpoints.
    pub fn axes(&self) -> &[Vec<f64>] {
        &self.axes
    }
    /// Extrapolation mode.
    pub fn extrapolation(&self) -> Extrapolation {
        self.extrapolation
    }
    /// Number of grid points (the required length of a value array).
    pub fn size(&self) -> usize {
        self.size
    }

    /// Cell location and local coordinates of the query `q` (length `ndim()`). No heap
    /// allocation.
    ///
    /// Errors: `InvalidInput` on wrong length or NaN; `OutOfDomain` if a coordinate is outside
    /// its axis with `Extrapolation::Error`, or is infinite with `Extrapolation::Linear`.
    pub fn locate(&self, q: &[f64]) -> Result<GridWeights> {
        let nd = self.axes.len();
        if q.len() != nd {
            return Err(CoreError::InvalidInput(format!(
                "GridInterp: query has {} coordinates, grid has {nd}",
                q.len()
            )));
        }
        let mut w = GridWeights {
            nd,
            idx: [0; GRID_MAX_DIMS],
            t: [0.0; GRID_MAX_DIMS],
            strides: [0; GRID_MAX_DIMS],
            size: self.size,
            outside: 0,
        };
        for k in 0..nd {
            let a = &self.axes[k];
            let mut x = q[k];
            if x.is_nan() {
                return Err(CoreError::InvalidInput("GridInterp: NaN query".into()));
            }
            let (lo, hi) = (a[0], a[a.len() - 1]);
            if x < lo || x > hi {
                match self.extrapolation {
                    Extrapolation::Error => {
                        return Err(CoreError::OutOfDomain(format!(
                            "GridInterp: coordinate {k} = {x} outside [{lo}, {hi}]"
                        )));
                    }
                    Extrapolation::Clamp => x = x.clamp(lo, hi),
                    Extrapolation::Linear => {
                        if x.is_infinite() {
                            return Err(CoreError::OutOfDomain(format!(
                                "GridInterp: linear extrapolation to coordinate {k} = {x}"
                            )));
                        }
                    }
                }
                w.outside |= 1 << k;
            }
            let (i, tt) = locate(a, x);
            w.idx[k] = i;
            w.t[k] = tt;
            w.strides[k] = self.strides[k];
        }
        Ok(w)
    }
}

/// Cell location of one query on a [`RectGrid`]: per axis the interval index and the local
/// coordinate `t` (outside `[0, 1]` when linearly extrapolated). Reusable across every value
/// array of the grid; holds no reference to the grid.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct GridWeights {
    nd: usize,
    idx: [usize; GRID_MAX_DIMS],
    t: [f64; GRID_MAX_DIMS],
    strides: [usize; GRID_MAX_DIMS],
    size: usize,
    outside: u32,
}

impl GridWeights {
    /// Bit `k` is set when coordinate `k` was outside its axis range (clamped with
    /// `Extrapolation::Clamp`, extrapolated with `Extrapolation::Linear`).
    pub fn outside(&self) -> u32 {
        self.outside
    }

    /// Weight and flat offset of each of the `2^N` cell corners, in the fixed corner order
    /// (bit `k` of the corner index selects the upper end of axis `k`).
    #[inline]
    fn corners(&self, mut visit: impl FnMut(f64, usize)) {
        let nd = self.nd;
        for corner in 0..(1usize << nd) {
            let mut w = 1.0;
            let mut off = 0;
            for k in 0..nd {
                if corner >> k & 1 == 1 {
                    w *= self.t[k];
                    off += (self.idx[k] + 1) * self.strides[k];
                } else {
                    w *= 1.0 - self.t[k];
                    off += self.idx[k] * self.strides[k];
                }
            }
            visit(w, off);
        }
    }

    fn check_len(&self, len: usize) -> Result<()> {
        if len != self.size {
            return Err(CoreError::InvalidInput(format!(
                "GridInterp: expected {} values (product of axis lengths), got {len}",
                self.size
            )));
        }
        Ok(())
    }

    /// Interpolated value of `values` (row-major, length = grid size): `Σ_corners w·v`, summed
    /// in the fixed corner order, so the result is bit-identical to [`GridInterp::eval`].
    ///
    /// Errors: `InvalidInput` on a wrong length; `OutOfDomain` if the result is not finite.
    pub fn apply(&self, values: &[f64]) -> Result<f64> {
        self.check_len(values.len())?;
        let mut acc = 0.0;
        self.corners(|w, off| acc += w * values[off]);
        finite_result(acc)
    }

    /// [`GridWeights::apply`] for several arrays at once (`out[j]` for `arrays[j]`), computing
    /// each corner weight once. Each `out[j]` is accumulated in the same corner order as
    /// `apply`, so it is bit-identical to `apply(arrays[j])` and to [`GridInterp::eval`].
    ///
    /// Errors: `InvalidInput` if `out.len() != arrays.len()` or an array has the wrong length;
    /// `OutOfDomain` if a result is not finite (`out` is then partly written).
    pub fn apply_many(&self, arrays: &[&[f64]], out: &mut [f64]) -> Result<()> {
        if out.len() != arrays.len() {
            return Err(CoreError::InvalidInput(format!(
                "GridInterp: {} outputs for {} arrays",
                out.len(),
                arrays.len()
            )));
        }
        for a in arrays {
            self.check_len(a.len())?;
        }
        out.fill(0.0);
        self.corners(|w, off| {
            for (o, a) in out.iter_mut().zip(arrays) {
                *o += w * a[off];
            }
        });
        for o in out.iter() {
            finite_result(*o)?;
        }
        Ok(())
    }
}

fn finite_result(acc: f64) -> Result<f64> {
    if !acc.is_finite() {
        // Only reachable through overflow in far linear extrapolation, values near f64::MAX
        // or non-finite values in an array not validated by GridInterp; report it instead of
        // returning inf/NaN.
        return Err(CoreError::OutOfDomain(format!(
            "GridInterp: result {acc} is not finite"
        )));
    }
    Ok(acc)
}

/// N-D multilinear interpolation on a rectilinear grid.
///
/// `values` are stored row-major (C order): the **last** axis varies fastest, i.e. the value
/// at indices `(i_0, …, i_{N−1})` is `values[Σ_k i_k · stride_k]` with
/// `stride_{N−1} = 1`, `stride_k = stride_{k+1} · len(axis_{k+1})`.
///
/// Evaluation is allocation-free (fixed-size stack arrays, `N ≤ GRID_MAX_DIMS`), cost
/// `O(N log n + N·2^N)`, intended for aerodynamic tables in the 6-DOF hot loop. Several arrays
/// on the same grid: [`RectGrid`] / [`GridWeights::apply_many`] (bit-identical).
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(try_from = "GridSpec", into = "GridSpec")]
pub struct GridInterp {
    grid: RectGrid,
    values: Vec<f64>,
}

impl TryFrom<GridSpec> for GridInterp {
    type Error = CoreError;
    fn try_from(s: GridSpec) -> Result<Self> {
        GridInterp::new(s.axes, s.values, s.extrapolation)
    }
}

impl From<GridInterp> for GridSpec {
    fn from(g: GridInterp) -> Self {
        GridSpec {
            axes: g.grid.axes,
            values: g.values,
            extrapolation: g.grid.extrapolation,
        }
    }
}

impl GridInterp {
    /// Build a grid interpolant.
    ///
    /// Errors: `InvalidInput` if there are 0 or more than `GRID_MAX_DIMS` axes, any axis has
    /// < 2 points / is not strictly increasing / is non-finite / has a span that overflows f64,
    /// `values.len()` differs from the
    /// product of axis lengths, or any value is non-finite.
    pub fn new(
        axes: Vec<Vec<f64>>,
        values: Vec<f64>,
        extrapolation: Extrapolation,
    ) -> Result<Self> {
        let grid = RectGrid::new(axes, extrapolation)?;
        if values.len() != grid.size {
            return Err(CoreError::InvalidInput(format!(
                "GridInterp: expected {} values (product of axis lengths), got {}",
                grid.size,
                values.len()
            )));
        }
        if values.iter().any(|v| !v.is_finite()) {
            return Err(CoreError::InvalidInput(
                "GridInterp: non-finite value".into(),
            ));
        }
        Ok(Self { grid, values })
    }

    /// Number of dimensions.
    pub fn ndim(&self) -> usize {
        self.grid.ndim()
    }
    /// Axis breakpoints.
    pub fn axes(&self) -> &[Vec<f64>] {
        self.grid.axes()
    }
    /// Row-major values.
    pub fn values(&self) -> &[f64] {
        &self.values
    }
    /// Extrapolation mode.
    pub fn extrapolation(&self) -> Extrapolation {
        self.grid.extrapolation()
    }
    /// The grid (axes and extrapolation mode) without the values.
    pub fn grid(&self) -> &RectGrid {
        &self.grid
    }

    /// Cell location of `q` ([`RectGrid::locate`]), reusable for other arrays on this grid.
    pub fn weights(&self, q: &[f64]) -> Result<GridWeights> {
        self.grid.locate(q)
    }

    /// Evaluate at point `q` (length `ndim()`). No heap allocation on the success path.
    ///
    /// Errors: `InvalidInput` on wrong length or NaN; `OutOfDomain` if a coordinate is outside
    /// its axis with `Extrapolation::Error`, is infinite with `Extrapolation::Linear`, or the
    /// result is not finite (overflow).
    pub fn eval(&self, q: &[f64]) -> Result<f64> {
        // The non-finite-result error names the query point (issue #85 F4; allocation only on
        // that error path).
        self.grid
            .locate(q)?
            .apply(&self.values)
            .map_err(|e| match e {
                CoreError::OutOfDomain(m) => CoreError::OutOfDomain(format!("{m} at query {q:?}")),
                e => e,
            })
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use proptest::prelude::*;

    #[test]
    fn interp1_validation() {
        let k = Interp1Kind::Linear;
        let e = Extrapolation::Error;
        assert!(Interp1::new(vec![0.0], vec![1.0], k, e).is_err());
        assert!(Interp1::new(vec![0.0, 0.0], vec![1.0, 2.0], k, e).is_err());
        assert!(Interp1::new(vec![1.0, 0.0], vec![1.0, 2.0], k, e).is_err());
        assert!(Interp1::new(vec![0.0, 1.0], vec![1.0], k, e).is_err());
        assert!(Interp1::new(vec![0.0, f64::NAN], vec![1.0, 2.0], k, e).is_err());
        let i = Interp1::new(vec![0.0, 1.0], vec![1.0, 2.0], k, e).unwrap();
        assert!(matches!(i.eval(1.5), Err(CoreError::OutOfDomain(_))));
        assert!(matches!(i.eval(f64::NAN), Err(CoreError::InvalidInput(_))));
    }

    #[test]
    fn all_kinds_exact_on_linear_data() {
        // Linear data y = 3 − 2x on a nonuniform grid: linear interpolation is exact; the
        // natural spline has M ≡ 0 (RHS 6(δ_i − δ_{i−1}) = 0) → exact; PCHIP slopes all equal
        // δ (α = β = 1) → exact. Linear extrapolation is exact too. Tolerance 1e-13 (rounding of
        // O(10) operations on values O(10)).
        let x = vec![-1.0, -0.3, 0.2, 0.25, 1.7, 3.0];
        let y: Vec<f64> = x.iter().map(|v| 3.0 - 2.0 * v).collect();
        let mut worst: f64 = 0.0;
        for kind in [
            Interp1Kind::Linear,
            Interp1Kind::NaturalCubic,
            Interp1Kind::Pchip,
        ] {
            let f = Interp1::new(x.clone(), y.clone(), kind, Extrapolation::Linear).unwrap();
            for i in 0..=200 {
                let xq = -2.0 + i as f64 * 0.03;
                let (v, d) = f.eval_with_deriv(xq).unwrap();
                worst = worst.max((v - (3.0 - 2.0 * xq)).abs()).max((d + 2.0).abs());
            }
        }
        eprintln!("[measure] interp.linear_data_exactness max error {worst:e}");
        assert!(worst < 1e-13);
    }

    #[test]
    fn natural_spline_interior_convergence_order_4() {
        // f = exp on [0, 1], uniform n intervals, max error on the interior [0.25, 0.75]
        // (natural end conditions are wrong for exp, causing an O(h²) error that decays by a
        // factor ≈ 2 − √3 ≈ 0.27 per node into the interior; for n ≥ 40 it is < 1 % of the
        // O(h⁴) interior error at x = 0.25). Acceptance: fitted slope 4 ± 0.2.
        let mut hs = vec![];
        let mut errs = vec![];
        for &n in &[40usize, 80, 160, 320] {
            let x: Vec<f64> = (0..=n).map(|i| i as f64 / n as f64).collect();
            let y: Vec<f64> = x.iter().map(|v| v.exp()).collect();
            let f = Interp1::new(x, y, Interp1Kind::NaturalCubic, Extrapolation::Error).unwrap();
            let mut e: f64 = 0.0;
            for j in 0..=2000 {
                let xq = 0.25 + 0.5 * j as f64 / 2000.0;
                e = e.max((f.eval(xq).unwrap() - xq.exp()).abs());
            }
            hs.push(1.0 / n as f64);
            errs.push(e);
        }
        let lx: Vec<f64> = hs.iter().map(|h| h.ln()).collect();
        let ly: Vec<f64> = errs.iter().map(|e| e.ln()).collect();
        let mx = lx.iter().sum::<f64>() / 4.0;
        let my = ly.iter().sum::<f64>() / 4.0;
        let slope = lx
            .iter()
            .zip(&ly)
            .map(|(a, b)| (a - mx) * (b - my))
            .sum::<f64>()
            / lx.iter().map(|a| (a - mx).powi(2)).sum::<f64>();
        eprintln!("[measure] interp.spline_interior_order slope {slope:.4}, errors {errs:?}");
        assert!((slope - 4.0).abs() <= 0.2);
    }

    #[test]
    fn interpolants_pass_through_data_and_spline_is_c2() {
        let x = vec![0.0, 0.4, 1.0, 1.3, 2.5, 3.0];
        let y = vec![1.0, -0.5, 2.0, 2.0, 0.3, 4.0];
        for kind in [
            Interp1Kind::Linear,
            Interp1Kind::NaturalCubic,
            Interp1Kind::Pchip,
        ] {
            let f = Interp1::new(x.clone(), y.clone(), kind, Extrapolation::Clamp).unwrap();
            for (xi, yi) in x.iter().zip(&y) {
                assert!((f.eval(*xi).unwrap() - yi).abs() < 1e-14);
            }
            assert_eq!(f.eval(-5.0).unwrap(), 1.0);
            assert_eq!(f.eval(9.0).unwrap(), 4.0);
        }
        // Natural spline: second derivative continuous at knots (checked by one-sided finite
        // differences of the derivative, h = 1e-6: error O(h) ≈ 1e-5·|f'''|) and ≈ 0 at ends.
        let f = Interp1::new(
            x.clone(),
            y.clone(),
            Interp1Kind::NaturalCubic,
            Extrapolation::Error,
        )
        .unwrap();
        let h = 1e-6;
        let d = |v: f64| f.eval_with_deriv(v).unwrap().1;
        for &k in &x[1..5] {
            let left = (d(k) - d(k - h)) / h;
            let right = (d(k + h) - d(k)) / h;
            assert!((left - right).abs() < 1e-3, "knot {k}: {left} vs {right}");
        }
        assert!(((d(h) - d(0.0)) / h).abs() < 1e-3);
    }

    proptest! {
        #![proptest_config(ProptestConfig::with_cases(500))]
        #[test]
        fn prop_pchip_preserves_monotonicity(
            steps in prop::collection::vec((0.01..2.0f64, 0.0..5.0f64), 2..15),
            dense in 50usize..200
        ) {
            // Nondecreasing data (including flat segments) → nondecreasing interpolant
            // (Fritsch–Carlson theorem). Allowed decrease: rounding only, 1e-12·max|y|.
            let mut x = vec![0.0];
            let mut y = vec![0.0];
            for (dx, dy) in &steps {
                x.push(x.last().unwrap() + dx);
                // Make ~1/3 of the steps flat to exercise the δ = 0 branch.
                y.push(y.last().unwrap() + if *dy < 1.5 { 0.0 } else { *dy });
            }
            let ymax = y.last().unwrap().abs().max(1.0);
            let f = Interp1::new(x.clone(), y.clone(), Interp1Kind::Pchip, Extrapolation::Error).unwrap();
            let x1 = *x.last().unwrap();
            let mut prev = f.eval(0.0).unwrap();
            for j in 1..=dense {
                let v = f.eval((x1 * j as f64 / dense as f64).min(x1)).unwrap();
                prop_assert!(v >= prev - 1e-12 * ymax);
                prev = v;
            }
            // Also between each pair of data points the value stays within [y_i, y_{i+1}].
            for i in 0..x.len() - 1 {
                let v = f.eval(0.5 * (x[i] + x[i + 1])).unwrap();
                prop_assert!(v >= y[i] - 1e-12 * ymax && v <= y[i + 1] + 1e-12 * ymax);
            }
        }
    }

    /// General multilinear function in 3-D: Σ over subsets S of c_S Π_{k∈S} x_k.
    fn multilinear(c: &[f64; 8], q: &[f64]) -> f64 {
        let mut s = 0.0;
        for (m, ci) in c.iter().enumerate() {
            let mut p = *ci;
            for (k, qk) in q.iter().enumerate() {
                if m >> k & 1 == 1 {
                    p *= qk;
                }
            }
            s += p;
        }
        s
    }

    fn grid3(extrap: Extrapolation, c: &[f64; 8]) -> GridInterp {
        let axes = vec![
            vec![-2.0, -0.5, 0.1, 3.0],
            vec![0.0, 1.0, 1.5],
            vec![-1.0, 0.0, 0.3, 0.7, 2.0],
        ];
        let mut vals = vec![];
        for a in &axes[0] {
            for b in &axes[1] {
                for cc in &axes[2] {
                    vals.push(multilinear(c, &[*a, *b, *cc]));
                }
            }
        }
        GridInterp::new(axes, vals, extrap).unwrap()
    }

    proptest! {
        #![proptest_config(ProptestConfig::with_cases(2000))]
        #[test]
        fn prop_grid_exact_on_multilinear(
            x in -2.0..3.0f64, y in 0.0..1.5f64, z in -1.0..2.0f64,
            xo in -4.0..5.0f64, yo in -1.0..3.0f64, zo in -2.0..3.0f64
        ) {
            // A multilinear function restricted to each cell is reproduced exactly by
            // multilinear interpolation, and the end-cell extension is the same function, so
            // Linear extrapolation is also exact. Tolerance 1e-12 (values O(100), ~30 flops).
            let c = [0.5, -1.0, 2.0, 0.25, 3.0, -0.75, 1.5, -2.0];
            let g = grid3(Extrapolation::Linear, &c);
            prop_assert!((g.eval(&[x, y, z]).unwrap() - multilinear(&c, &[x, y, z])).abs() < 1e-12);
            prop_assert!((g.eval(&[xo, yo, zo]).unwrap() - multilinear(&c, &[xo, yo, zo])).abs() < 1e-12);
        }
    }

    #[test]
    fn grid_extrapolation_modes_and_validation() {
        let c = [0.5, -1.0, 2.0, 0.25, 3.0, -0.75, 1.5, -2.0];
        let g = grid3(Extrapolation::Error, &c);
        assert!(matches!(
            g.eval(&[3.5, 1.0, 0.0]),
            Err(CoreError::OutOfDomain(_))
        ));
        assert!(matches!(
            g.eval(&[0.0, 1.0]),
            Err(CoreError::InvalidInput(_))
        ));
        assert!(matches!(
            g.eval(&[0.0, f64::NAN, 0.0]),
            Err(CoreError::InvalidInput(_))
        ));
        // Boundary points are inside.
        assert!(
            (g.eval(&[3.0, 1.5, 2.0]).unwrap() - multilinear(&c, &[3.0, 1.5, 2.0])).abs() < 1e-12
        );
        let g = grid3(Extrapolation::Clamp, &c);
        let v = g.eval(&[10.0, -4.0, 0.5]).unwrap();
        assert!((v - multilinear(&c, &[3.0, 0.0, 0.5])).abs() < 1e-12);
        // Validation.
        let e = Extrapolation::Error;
        assert!(GridInterp::new(vec![], vec![], e).is_err());
        assert!(GridInterp::new(vec![vec![0.0, 1.0]], vec![1.0], e).is_err());
        assert!(GridInterp::new(vec![vec![0.0, 0.0]], vec![1.0, 2.0], e).is_err());
        assert!(GridInterp::new(vec![vec![0.0]], vec![1.0], e).is_err());
        assert!(GridInterp::new(vec![vec![0.0, 1.0]; 9], vec![0.0; 512], e).is_err());
        assert!(GridInterp::new(vec![vec![0.0, 1.0]], vec![1.0, f64::INFINITY], e).is_err());
        // 1-D grid equals Interp1 linear; row-major layout check in 2-D.
        let g2 = GridInterp::new(
            vec![vec![0.0, 1.0], vec![0.0, 10.0, 20.0]],
            vec![0.0, 1.0, 2.0, 3.0, 4.0, 5.0],
            e,
        )
        .unwrap();
        assert_eq!(g2.eval(&[1.0, 10.0]).unwrap(), 4.0); // values[1*3 + 1]
        assert_eq!(g2.eval(&[0.0, 20.0]).unwrap(), 2.0);
    }

    #[test]
    fn serde_round_trip_and_validation_on_load() {
        // Bit-exact round trip. Note: serde_json's default float parser is not guaranteed to
        // round-trip f64 (observed: 3.8499999999999996 → 3.85); the `float_roundtrip` feature
        // (enabled for these tests) is required for lossless table files (core.md §6.4).
        let f = Interp1::new(
            vec![0.0, 1.0, 2.0],
            vec![0.0, 1.0, 0.0],
            Interp1Kind::NaturalCubic,
            Extrapolation::Clamp,
        )
        .unwrap();
        let s = serde_json::to_string(&f).unwrap();
        assert!(!s.contains("\"d\""));
        let f2: Interp1 = serde_json::from_str(&s).unwrap();
        assert_eq!(f, f2);
        let bad = r#"{"x":[0.0,0.0],"y":[1.0,2.0],"kind":"Linear","extrapolation":"Error"}"#;
        assert!(serde_json::from_str::<Interp1>(bad).is_err());

        let c = [0.5, -1.0, 2.0, 0.25, 3.0, -0.75, 1.5, -2.0];
        let g = grid3(Extrapolation::Linear, &c);
        let s = serde_json::to_string(&g).unwrap();
        let g2: GridInterp = serde_json::from_str(&s).unwrap();
        assert_eq!(g, g2);
        let bad = r#"{"axes":[[0.0,1.0]],"values":[1.0],"extrapolation":"Clamp"}"#;
        assert!(serde_json::from_str::<GridInterp>(bad).is_err());
    }
}
