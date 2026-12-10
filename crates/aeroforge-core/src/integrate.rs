//! ODE integration. CONTRACT (other crates depend on this signature):
//!
//! ```ignore
//! pub trait OdeSystem {
//!     fn dim(&self) -> usize;
//!     fn rhs(&self, t: f64, x: &[f64], dxdt: &mut [f64]);
//! }
//! ```
//! Fixed-step methods: Euler, Heun (RK2), RK4. Adaptive: Dormand–Prince 5(4) with
//! PI step control and dense output. Implementation owned by the core-math worker.
//!
//! All routines are allocation-free per step: work vectors live in [`FixedWorkspace`] /
//! [`Dopri5`] and are reused. Time `t` is in the system's time unit (s throughout AeroForge).
//! Methods, coefficients and sources: `docs/modules/core.md` §3.

use crate::{CoreError, Result};
use std::ops::ControlFlow;

/// A first-order ODE system x' = f(t, x).
pub trait OdeSystem {
    /// State dimension.
    fn dim(&self) -> usize;
    /// Evaluate the right-hand side into `dxdt` (length `dim()`).
    fn rhs(&self, t: f64, x: &[f64], dxdt: &mut [f64]);
}

/// Explicit fixed-step Runge–Kutta methods.
#[derive(Debug, Clone, Copy, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
pub enum FixedMethod {
    /// Forward Euler, order 1.
    Euler,
    /// Heun's method (explicit trapezoid, RK2), order 2.
    Heun,
    /// Classical fourth-order Runge–Kutta, order 4.
    Rk4,
}

impl FixedMethod {
    /// Global order of accuracy.
    pub fn order(self) -> u32 {
        match self {
            FixedMethod::Euler => 1,
            FixedMethod::Heun => 2,
            FixedMethod::Rk4 => 4,
        }
    }
}

/// Reusable work vectors for [`step_fixed`].
#[derive(Debug, Clone)]
pub struct FixedWorkspace {
    k1: Vec<f64>,
    k2: Vec<f64>,
    k3: Vec<f64>,
    k4: Vec<f64>,
    tmp: Vec<f64>,
}

impl FixedWorkspace {
    /// Workspace for systems of dimension `dim`.
    pub fn new(dim: usize) -> Self {
        Self {
            k1: vec![0.0; dim],
            k2: vec![0.0; dim],
            k3: vec![0.0; dim],
            k4: vec![0.0; dim],
            tmp: vec![0.0; dim],
        }
    }

    /// Dimension this workspace was created for.
    pub fn dim(&self) -> usize {
        self.k1.len()
    }
}

fn check_dims<S: OdeSystem + ?Sized>(sys: &S, x: &[f64], ws_dim: usize) -> Result<()> {
    let n = sys.dim();
    if x.len() != n || ws_dim != n {
        return Err(CoreError::InvalidInput(format!(
            "dimension mismatch: system {n}, state {}, workspace {ws_dim}",
            x.len()
        )));
    }
    Ok(())
}

/// Advance `x` in place from `t` to `t + h` with one step of `method`. `h` may be negative.
///
/// * Euler: `x ← x + h f(t, x)`.
/// * Heun: `k1 = f(t,x)`, `k2 = f(t+h, x+h k1)`, `x ← x + h(k1+k2)/2`.
/// * RK4: classical tableau (c = 0, ½, ½, 1; b = 1/6, 1/3, 1/3, 1/6).
///
/// Errors: `InvalidInput` on dimension mismatch or non-finite `h`/`t`. No allocation.
pub fn step_fixed<S: OdeSystem + ?Sized>(
    sys: &S,
    method: FixedMethod,
    t: f64,
    x: &mut [f64],
    h: f64,
    ws: &mut FixedWorkspace,
) -> Result<()> {
    check_dims(sys, x, ws.dim())?;
    if !h.is_finite() || !t.is_finite() {
        return Err(CoreError::InvalidInput("non-finite t or h".into()));
    }
    let FixedWorkspace {
        k1,
        k2,
        k3,
        k4,
        tmp,
    } = ws;
    match method {
        FixedMethod::Euler => {
            sys.rhs(t, x, k1);
            for (xi, k) in x.iter_mut().zip(k1.iter()) {
                *xi += h * k;
            }
        }
        FixedMethod::Heun => {
            sys.rhs(t, x, k1);
            for i in 0..x.len() {
                tmp[i] = x[i] + h * k1[i];
            }
            sys.rhs(t + h, tmp, k2);
            for i in 0..x.len() {
                x[i] += 0.5 * h * (k1[i] + k2[i]);
            }
        }
        FixedMethod::Rk4 => {
            let hh = 0.5 * h;
            sys.rhs(t, x, k1);
            for i in 0..x.len() {
                tmp[i] = x[i] + hh * k1[i];
            }
            sys.rhs(t + hh, tmp, k2);
            for i in 0..x.len() {
                tmp[i] = x[i] + hh * k2[i];
            }
            sys.rhs(t + hh, tmp, k3);
            for i in 0..x.len() {
                tmp[i] = x[i] + h * k3[i];
            }
            sys.rhs(t + h, tmp, k4);
            let h6 = h / 6.0;
            for i in 0..x.len() {
                x[i] += h6 * (k1[i] + 2.0 * (k2[i] + k3[i]) + k4[i]);
            }
        }
    }
    Ok(())
}

/// Largest number of steps [`integrate_fixed`] accepts (2^53).
pub const MAX_FIXED_STEPS: f64 = 9_007_199_254_740_992.0;

/// Integrate from `t0` to `t_end` with uniform steps no longer than `h_max` (> 0).
///
/// The number of steps is `n = ⌈|t_end − t0| / h_max⌉` (with a relative slack of 1e-12 so that
/// an exact multiple is not rounded up) and the step used is `(t_end − t0)/n`, so the final
/// time is hit exactly. `t_end < t0` integrates backwards. `observer(t, x)` is called at `t0`
/// and after every step. Returns the final state.
///
/// Errors: `InvalidInput` on dimension mismatch, `h_max ≤ 0`, non-finite times, or more than
/// [`MAX_FIXED_STEPS`] steps.
pub fn integrate_fixed<S, F>(
    sys: &S,
    method: FixedMethod,
    t0: f64,
    x0: &[f64],
    t_end: f64,
    h_max: f64,
    mut observer: F,
) -> Result<Vec<f64>>
where
    S: OdeSystem + ?Sized,
    F: FnMut(f64, &[f64]),
{
    if !(h_max > 0.0 && h_max.is_finite() && t0.is_finite() && t_end.is_finite()) {
        return Err(CoreError::InvalidInput(
            "need finite t0, t_end and h_max > 0".into(),
        ));
    }
    let mut ws = FixedWorkspace::new(sys.dim());
    let mut x = x0.to_vec();
    check_dims(sys, &x, ws.dim())?;
    observer(t0, &x);
    let span = t_end - t0;
    if span == 0.0 {
        return Ok(x);
    }
    let n_f = ((span.abs() / h_max) * (1.0 - 1e-12)).ceil().max(1.0);
    // Step counts above 2^53 are not exactly representable in f64 (the step times t0 + i·h
    // would no longer be distinct) and would take effectively forever; reject them instead of
    // letting the `as usize` cast saturate.
    if n_f > MAX_FIXED_STEPS {
        return Err(CoreError::InvalidInput(format!(
            "integrate_fixed would need {n_f:e} steps (> 2^53); increase h_max"
        )));
    }
    let n = n_f as usize;
    let h = span / n as f64;
    for i in 0..n {
        let t = t0 + i as f64 * h;
        step_fixed(sys, method, t, &mut x, h, &mut ws)?;
        let t_next = if i + 1 == n {
            t_end
        } else {
            t0 + (i + 1) as f64 * h
        };
        observer(t_next, &x);
    }
    Ok(x)
}

// ---------------------------------------------------------------------------------------------
// Dormand–Prince 5(4)
// ---------------------------------------------------------------------------------------------

/// Dormand–Prince 5(4) nodes `c_i` (stages 1..7). Values as in SciPy `rk.py` (RK45),
/// see SOURCES.md [SCIPY-RK]; verified by the order-condition test in this module.
pub const DP_C: [f64; 7] = [0.0, 1.0 / 5.0, 3.0 / 10.0, 4.0 / 5.0, 8.0 / 9.0, 1.0, 1.0];

/// Dormand–Prince coupling coefficients `a_ij` (row i = stage, lower triangular).
/// Row 7 equals the 5th-order weights (FSAL property).
pub const DP_A: [[f64; 6]; 7] = [
    [0.0; 6],
    [1.0 / 5.0, 0.0, 0.0, 0.0, 0.0, 0.0],
    [3.0 / 40.0, 9.0 / 40.0, 0.0, 0.0, 0.0, 0.0],
    [44.0 / 45.0, -56.0 / 15.0, 32.0 / 9.0, 0.0, 0.0, 0.0],
    [
        19372.0 / 6561.0,
        -25360.0 / 2187.0,
        64448.0 / 6561.0,
        -212.0 / 729.0,
        0.0,
        0.0,
    ],
    [
        9017.0 / 3168.0,
        -355.0 / 33.0,
        46732.0 / 5247.0,
        49.0 / 176.0,
        -5103.0 / 18656.0,
        0.0,
    ],
    [
        35.0 / 384.0,
        0.0,
        500.0 / 1113.0,
        125.0 / 192.0,
        -2187.0 / 6784.0,
        11.0 / 84.0,
    ],
];

/// 5th-order weights `b_i` (propagated solution; local extrapolation). `b_7 = 0`.
pub const DP_B: [f64; 7] = [
    35.0 / 384.0,
    0.0,
    500.0 / 1113.0,
    125.0 / 192.0,
    -2187.0 / 6784.0,
    11.0 / 84.0,
    0.0,
];

/// Error weights `e_i = b_i − b̂_i` (5th minus embedded 4th order). SciPy stores `b̂ − b`;
/// signs are flipped here (irrelevant for the norm).
pub const DP_E: [f64; 7] = [
    71.0 / 57600.0,
    0.0,
    -71.0 / 16695.0,
    71.0 / 1920.0,
    -17253.0 / 339200.0,
    22.0 / 525.0,
    -1.0 / 40.0,
];

/// Dense-output polynomial coefficients `P` (7 stages × 4): the interpolant is
/// `y(t_old + θh) = y_old + h Σ_i k_i Σ_j P[i][j] θ^(j+1)`, a quartic (4th-order) continuous
/// extension (Shampine 1986, as tabulated in SciPy `rk.py`, [SCIPY-RK]). Verified by the
/// continuous order-condition test below.
pub const DP_P: [[f64; 4]; 7] = [
    [
        1.0,
        -8048581381.0 / 2820520608.0,
        8663915743.0 / 2820520608.0,
        -12715105075.0 / 11282082432.0,
    ],
    [0.0, 0.0, 0.0, 0.0],
    [
        0.0,
        131558114200.0 / 32700410799.0,
        -68118460800.0 / 10900136933.0,
        87487479700.0 / 32700410799.0,
    ],
    [
        0.0,
        -1754552775.0 / 470086768.0,
        14199869525.0 / 1410260304.0,
        -10690763975.0 / 1880347072.0,
    ],
    [
        0.0,
        127303824393.0 / 49829197408.0,
        -318862633887.0 / 49829197408.0,
        701980252875.0 / 199316789632.0,
    ],
    [
        0.0,
        -282668133.0 / 205662961.0,
        2019193451.0 / 616988883.0,
        -1453857185.0 / 822651844.0,
    ],
    [
        0.0,
        40617522.0 / 29380423.0,
        -110615467.0 / 29380423.0,
        69997945.0 / 29380423.0,
    ],
];

/// Options for [`Dopri5`].
#[derive(Debug, Clone, Copy, PartialEq, serde::Serialize, serde::Deserialize)]
pub struct Dopri5Options {
    /// Relative tolerance (> 0).
    pub rtol: f64,
    /// Absolute tolerance (> 0), in state units.
    pub atol: f64,
    /// Initial step; `None` selects it automatically (core.md §3.3).
    pub h_init: Option<f64>,
    /// Minimum step magnitude; a smaller required step returns `StepSizeUnderflow`.
    /// The effective minimum is never below `max(10·ε·|t|, ε²·(t_end − t0))`.
    pub h_min: f64,
    /// Maximum step magnitude.
    pub h_max: f64,
    /// Maximum number of attempted steps (accepted + rejected).
    pub max_steps: usize,
}

impl Default for Dopri5Options {
    fn default() -> Self {
        Self {
            rtol: 1e-6,
            atol: 1e-9,
            h_init: None,
            h_min: 0.0,
            h_max: f64::INFINITY,
            max_steps: 100_000,
        }
    }
}

/// Step-controller constants (core.md §3.3): safety factor, step ratio bounds, PI exponent β.
const SAFE: f64 = 0.9;
const FAC_MIN: f64 = 0.2;
const FAC_MAX: f64 = 10.0;
const BETA: f64 = 0.04;
const ALPHA: f64 = 0.2 - 0.75 * BETA;

/// Integration statistics.
#[derive(Debug, Clone, Copy, PartialEq, Default)]
pub struct Dopri5Stats {
    /// Accepted steps.
    pub n_accepted: usize,
    /// Rejected steps.
    pub n_rejected: usize,
    /// Right-hand-side evaluations.
    pub n_rhs: usize,
    /// Final time reached (= `t_end` unless stopped by the observer).
    pub t: f64,
}

/// View of one accepted step, passed to the observer; supports dense output on `[t_old, t]`.
#[derive(Debug)]
pub struct DenseStep<'a> {
    t_old: f64,
    t: f64,
    y_old: &'a [f64],
    y: &'a [f64],
    q: &'a [f64],
}

impl DenseStep<'_> {
    /// Start time of the step.
    pub fn t_old(&self) -> f64 {
        self.t_old
    }
    /// End time of the step.
    pub fn t(&self) -> f64 {
        self.t
    }
    /// State at the start of the step.
    pub fn state_old(&self) -> &[f64] {
        self.y_old
    }
    /// State at the end of the step.
    pub fn state(&self) -> &[f64] {
        self.y
    }

    /// Evaluate the 4th-order continuous extension at `t ∈ [t_old, t]` into `out`.
    ///
    /// Errors: `InvalidInput` on length mismatch, `OutOfDomain` if `t` is outside the step
    /// (relative slack 1e-12 of the step length).
    pub fn interpolate(&self, t: f64, out: &mut [f64]) -> Result<()> {
        if out.len() != self.y.len() {
            return Err(CoreError::InvalidInput("output length mismatch".into()));
        }
        let h = self.t - self.t_old;
        let slack = 1e-12 * h.abs();
        if !(t >= self.t_old - slack && t <= self.t + slack) {
            return Err(CoreError::OutOfDomain(format!(
                "dense output requested at t={t} outside step [{}, {}]",
                self.t_old, self.t
            )));
        }
        let th = (t - self.t_old) / h;
        let (p1, p2, p3, p4) = (th, th * th, th * th * th, th * th * th * th);
        for (i, o) in out.iter_mut().enumerate() {
            let q = &self.q[4 * i..4 * i + 4];
            *o = self.y_old[i] + h * (q[0] * p1 + q[1] * p2 + q[2] * p3 + q[3] * p4);
        }
        Ok(())
    }
}

/// Adaptive Dormand–Prince 5(4) integrator with FSAL, PI step-size control and dense output.
/// Holds all work vectors; reuse one instance across integrations of the same dimension.
#[derive(Debug, Clone)]
pub struct Dopri5 {
    opts: Dopri5Options,
    n: usize,
    k: [Vec<f64>; 7],
    y: Vec<f64>,
    y_new: Vec<f64>,
    tmp: Vec<f64>,
    q: Vec<f64>,
}

impl Dopri5 {
    /// Create an integrator for dimension `dim`.
    ///
    /// Errors: `InvalidInput` if tolerances are not positive and finite, `h_min < 0`,
    /// `h_max ≤ 0`, `h_init` not positive, or `max_steps == 0`.
    pub fn new(dim: usize, opts: Dopri5Options) -> Result<Self> {
        let ok = opts.rtol > 0.0
            && opts.rtol.is_finite()
            && opts.atol > 0.0
            && opts.atol.is_finite()
            && opts.h_min >= 0.0
            && opts.h_max > 0.0
            && opts.h_min <= opts.h_max
            && opts.max_steps > 0
            && opts.h_init.is_none_or(|h| h > 0.0 && h.is_finite());
        if !ok {
            return Err(CoreError::InvalidInput(format!(
                "invalid Dopri5 options {opts:?}"
            )));
        }
        let z = || vec![0.0; dim];
        Ok(Self {
            opts,
            n: dim,
            k: [z(), z(), z(), z(), z(), z(), z()],
            y: z(),
            y_new: z(),
            tmp: z(),
            q: vec![0.0; 4 * dim],
        })
    }

    /// Options in use.
    pub fn options(&self) -> &Dopri5Options {
        &self.opts
    }

    fn rms_scaled(&self, v: &[f64], y0: &[f64]) -> f64 {
        let mut s = 0.0;
        for i in 0..self.n {
            let sk = self.opts.atol + self.opts.rtol * y0[i].abs();
            s += (v[i] / sk).powi(2);
        }
        (s / self.n.max(1) as f64).sqrt()
    }

    /// Initial step heuristic (core.md §3.3). Uses `k[0] = f(t0, y)`; clobbers `k[1]`, `tmp`.
    fn initial_step<S: OdeSystem + ?Sized>(&mut self, sys: &S, t0: f64, span: f64) -> f64 {
        let d0 = self.rms_scaled(&self.y, &self.y);
        let d1 = self.rms_scaled(&self.k[0], &self.y);
        let mut h0 = if d0 < 1e-5 || d1 < 1e-5 {
            1e-6
        } else {
            0.01 * d0 / d1
        };
        h0 = h0.min(self.opts.h_max).min(span);
        for i in 0..self.n {
            self.tmp[i] = self.y[i] + h0 * self.k[0][i];
        }
        sys.rhs(t0 + h0, &self.tmp, &mut self.k[1]);
        let mut diff = 0.0;
        for i in 0..self.n {
            let sk = self.opts.atol + self.opts.rtol * self.y[i].abs();
            diff += ((self.k[1][i] - self.k[0][i]) / sk).powi(2);
        }
        let d2 = (diff / self.n.max(1) as f64).sqrt() / h0;
        let dm = d1.max(d2);
        let h1 = if dm <= 1e-15 {
            (h0 * 1e-3).max(1e-6)
        } else {
            (0.01 / dm).powf(0.2)
        };
        (100.0 * h0).min(h1).min(self.opts.h_max)
    }

    /// Integrate `sys` from `t0` (state `x0`) forward to `t_end > t0`, writing the final state
    /// into `x_out`. After every accepted step `observer` receives a [`DenseStep`]; returning
    /// `ControlFlow::Break(())` stops the integration at the end of that step (the returned
    /// statistics then have `t < t_end` and `x_out` holds the state at that time).
    ///
    /// Error norm: `err = √(mean((e_i / (atol + rtol·max(|y_i|, |y_new_i|)))²))`, where
    /// `e = h Σ (b_i − b̂_i) k_i`; a step is accepted when `err ≤ 1`.
    ///
    /// Errors: `InvalidInput` (dimensions, `t_end ≤ t0`, non-finite input),
    /// `StepSizeUnderflow`, `MaxStepsExceeded`.
    pub fn integrate<S, F>(
        &mut self,
        sys: &S,
        t0: f64,
        x0: &[f64],
        t_end: f64,
        x_out: &mut [f64],
        mut observer: F,
    ) -> Result<Dopri5Stats>
    where
        S: OdeSystem + ?Sized,
        F: FnMut(&DenseStep<'_>) -> ControlFlow<()>,
    {
        let n = self.n;
        if sys.dim() != n || x0.len() != n || x_out.len() != n {
            return Err(CoreError::InvalidInput(format!(
                "dimension mismatch: integrator {n}, system {}, x0 {}, x_out {}",
                sys.dim(),
                x0.len(),
                x_out.len()
            )));
        }
        if !(t0.is_finite() && t_end.is_finite() && t_end > t0) {
            return Err(CoreError::InvalidInput(
                "Dopri5 requires finite t0 < t_end".into(),
            ));
        }
        if x0.iter().any(|v| !v.is_finite()) {
            return Err(CoreError::InvalidInput("non-finite initial state".into()));
        }
        let mut stats = Dopri5Stats::default();
        self.y.copy_from_slice(x0);
        sys.rhs(t0, &self.y, &mut self.k[0]);
        stats.n_rhs += 1;
        let mut t = t0;
        let mut h = match self.opts.h_init {
            Some(h) => h.min(self.opts.h_max),
            None => {
                stats.n_rhs += 1;
                self.initial_step(sys, t0, t_end - t0)
            }
        };
        let mut err_old: f64 = 1e-4;
        let mut last_rejected = false;
        loop {
            if stats.n_accepted + stats.n_rejected >= self.opts.max_steps {
                return Err(CoreError::MaxStepsExceeded {
                    t,
                    steps: self.opts.max_steps,
                });
            }
            // Effective minimum step: the user's h_min, the time resolution 10ε|t|, and a floor
            // ε²·(t_end − t0) (≈ 5e-32 of the span). The floor matters only when t = 0, where
            // 10ε|t| = 0 and repeated rejections (e.g. a NaN right-hand side) would otherwise
            // shrink h to exactly 0 and retry until max_steps.
            let h_min = self
                .opts
                .h_min
                .max(10.0 * f64::EPSILON * t.abs())
                .max(f64::EPSILON * f64::EPSILON * (t_end - t0));
            // Hit t_end exactly; avoid leaving a sliver shorter than 1 % of a step (never
            // exceeding h_max).
            let last = t + 1.01 * h >= t_end && t_end - t <= self.opts.h_max;
            if last {
                h = t_end - t;
            } else if h.is_nan() || h < h_min {
                return Err(CoreError::StepSizeUnderflow { t });
            }

            // Stages 2..6 and the 5th-order solution (stage 7 evaluates f at it: FSAL).
            for s in 1..7 {
                for i in 0..n {
                    let mut acc = 0.0;
                    for (j, a) in DP_A[s][..s].iter().enumerate() {
                        acc += a * self.k[j][i];
                    }
                    self.tmp[i] = self.y[i] + h * acc;
                }
                sys.rhs(t + DP_C[s] * h, &self.tmp, &mut self.k[s]);
                if s == 6 {
                    self.y_new.copy_from_slice(&self.tmp);
                }
            }
            stats.n_rhs += 6;

            // Error estimate.
            let mut sum = 0.0;
            for i in 0..n {
                let mut e = 0.0;
                for (s, es) in DP_E.iter().enumerate() {
                    e += es * self.k[s][i];
                }
                let sk = self.opts.atol + self.opts.rtol * self.y[i].abs().max(self.y_new[i].abs());
                sum += (h * e / sk).powi(2);
            }
            let err = (sum / n.max(1) as f64).sqrt();

            if err.is_finite() && err <= 1.0 {
                // Dense-output coefficients Q (n × 4).
                for i in 0..n {
                    for j in 0..4 {
                        let mut acc = 0.0;
                        for (s, prow) in DP_P.iter().enumerate() {
                            acc += prow[j] * self.k[s][i];
                        }
                        self.q[4 * i + j] = acc;
                    }
                }
                let t_new = if last { t_end } else { t + h };
                stats.n_accepted += 1;
                let flow = observer(&DenseStep {
                    t_old: t,
                    t: t_new,
                    y_old: &self.y,
                    y: &self.y_new,
                    q: &self.q,
                });
                std::mem::swap(&mut self.y, &mut self.y_new);
                self.k.swap(0, 6); // FSAL: f(t_new, y_new) becomes k1 of the next step.
                t = t_new;
                if last || flow.is_break() {
                    x_out.copy_from_slice(&self.y);
                    stats.t = t;
                    return Ok(stats);
                }
                // PI controller: h_new = h·safe·err^(−α)·err_old^β, bounded ratio.
                let e = err.max(1e-10);
                let mut fac = SAFE * e.powf(-ALPHA) * err_old.powf(BETA);
                fac = fac.clamp(FAC_MIN, FAC_MAX);
                if last_rejected {
                    fac = fac.min(1.0);
                }
                err_old = err.max(1e-4);
                last_rejected = false;
                h = (h * fac).min(self.opts.h_max);
            } else {
                stats.n_rejected += 1;
                let fac = if err.is_finite() {
                    (SAFE * err.powf(-0.2)).max(FAC_MIN)
                } else {
                    FAC_MIN
                };
                h *= fac;
                last_rejected = true;
                if h.is_nan() || h < h_min {
                    return Err(CoreError::StepSizeUnderflow { t });
                }
            }
        }
    }
}

/// Convenience: integrate with Dopri5 and return the state at each time in `t_eval`
/// (strictly increasing, all `> t0`), using dense output between steps.
pub fn dopri5_at_times<S: OdeSystem + ?Sized>(
    sys: &S,
    t0: f64,
    x0: &[f64],
    t_eval: &[f64],
    opts: Dopri5Options,
) -> Result<Vec<Vec<f64>>> {
    if t_eval.is_empty() {
        return Ok(Vec::new());
    }
    // NaN compares false with everything, so it would slip through the ordering test below
    // and leave its row (and all later rows) unfilled; reject non-finite times explicitly.
    if t_eval.iter().any(|t| !t.is_finite())
        || t_eval[0] <= t0
        || t_eval.windows(2).any(|w| w[1] <= w[0])
    {
        return Err(CoreError::InvalidInput(
            "t_eval must be finite, strictly increasing and > t0".into(),
        ));
    }
    let n = sys.dim();
    let mut solver = Dopri5::new(n, opts)?;
    let mut out = vec![vec![0.0; n]; t_eval.len()];
    let mut next = 0;
    let mut xf = vec![0.0; n];
    let mut ierr: Option<CoreError> = None;
    solver.integrate(sys, t0, x0, *t_eval.last().unwrap_or(&t0), &mut xf, |st| {
        while next < t_eval.len() && t_eval[next] <= st.t() {
            if let Err(e) = st.interpolate(t_eval[next], &mut out[next]) {
                ierr = Some(e);
                return ControlFlow::Break(());
            }
            next += 1;
        }
        ControlFlow::Continue(())
    })?;
    if let Some(e) = ierr {
        return Err(e);
    }
    Ok(out)
}

#[cfg(test)]
#[allow(clippy::needless_range_loop, clippy::float_cmp)]
mod tests {
    use super::*;
    use crate::Vec3;
    use crate::rotation::{quat_derivative, quat_exp, quat_from_euler321, quat_to_array};

    /// Least-squares slope of log(err) against log(h).
    fn fitted_slope(hs: &[f64], errs: &[f64]) -> f64 {
        let xs: Vec<f64> = hs.iter().map(|h| h.ln()).collect();
        let ys: Vec<f64> = errs.iter().map(|e| e.ln()).collect();
        let n = xs.len() as f64;
        let mx = xs.iter().sum::<f64>() / n;
        let my = ys.iter().sum::<f64>() / n;
        let num: f64 = xs.iter().zip(&ys).map(|(x, y)| (x - mx) * (y - my)).sum();
        let den: f64 = xs.iter().map(|x| (x - mx).powi(2)).sum();
        num / den
    }

    struct Linear(f64); // y' = λ y
    impl OdeSystem for Linear {
        fn dim(&self) -> usize {
            1
        }
        fn rhs(&self, _t: f64, x: &[f64], d: &mut [f64]) {
            d[0] = self.0 * x[0];
        }
    }

    struct Oscillator; // x' = v, v' = −x  (ω = 1)
    impl OdeSystem for Oscillator {
        fn dim(&self) -> usize {
            2
        }
        fn rhs(&self, _t: f64, x: &[f64], d: &mut [f64]) {
            d[0] = x[1];
            d[1] = -x[0];
        }
    }

    struct Riccati; // y' = −2 t y², y(0)=1 → y = 1/(1+t²)
    impl OdeSystem for Riccati {
        fn dim(&self) -> usize {
            1
        }
        fn rhs(&self, t: f64, x: &[f64], d: &mut [f64]) {
            d[0] = -2.0 * t * x[0] * x[0];
        }
    }

    struct BlowUp; // y' = y², y(0)=1 → y = 1/(1−t), singular at t = 1
    impl OdeSystem for BlowUp {
        fn dim(&self) -> usize {
            1
        }
        fn rhs(&self, _t: f64, x: &[f64], d: &mut [f64]) {
            d[0] = x[0] * x[0];
        }
    }

    struct QuatKin(Vec3);
    impl OdeSystem for QuatKin {
        fn dim(&self) -> usize {
            4
        }
        fn rhs(&self, _t: f64, x: &[f64], d: &mut [f64]) {
            let qd = quat_derivative([x[0], x[1], x[2], x[3]], self.0);
            d.copy_from_slice(&qd);
        }
    }

    #[test]
    fn fixed_step_convergence_order() {
        // Observed order from 4 step sizes; acceptance |slope − p| ≤ 0.2 (task spec).
        // Step sizes chosen so errors are in the asymptotic regime but well above rounding
        // (smallest RK4 error ≈ 1e-10 ≫ 1e-15).
        let ns = [20usize, 40, 80, 160];
        let t_end = 2.0;
        for method in [FixedMethod::Euler, FixedMethod::Heun, FixedMethod::Rk4] {
            let p = method.order() as f64;
            // (a) y' = −y, exact e^(−t).
            let mut hs = vec![];
            let mut errs = vec![];
            for &n in &ns {
                let h = t_end / n as f64;
                let x = integrate_fixed(&Linear(-1.0), method, 0.0, &[1.0], t_end, h, |_, _| {})
                    .unwrap();
                hs.push(h);
                errs.push((x[0] - (-t_end).exp()).abs());
            }
            let s1 = fitted_slope(&hs, &errs);
            // (b) harmonic oscillator, exact (cos t, −sin t).
            let mut errs2 = vec![];
            for &n in &ns {
                let h = t_end / n as f64;
                let x = integrate_fixed(&Oscillator, method, 0.0, &[1.0, 0.0], t_end, h, |_, _| {})
                    .unwrap();
                errs2.push((x[0] - t_end.cos()).hypot(x[1] + t_end.sin()));
            }
            let s2 = fitted_slope(&hs, &errs2);
            eprintln!(
                "[measure] integrate.order {method:?}: y'=-y slope {s1:.4}, oscillator slope {s2:.4}, errors {errs:?} / {errs2:?}"
            );
            assert!((s1 - p).abs() <= 0.2, "{method:?} slope {s1}");
            assert!((s2 - p).abs() <= 0.2, "{method:?} slope {s2}");
        }
    }

    #[test]
    fn rk4_quaternion_kinematics_vs_exponential_map() {
        // Constant body rate: exact q(t) = q0 ⊗ exp(ω t) (core.md §1.4). RK4 without
        // renormalisation must show 4th-order convergence (|slope − 4| ≤ 0.2).
        let w = Vec3::new(0.3, -0.5, 0.8);
        let q0 = quat_from_euler321(0.2, -0.4, 1.0);
        let t_end = 2.0;
        let exact = quat_to_array(&(q0 * quat_exp(w * t_end)));
        let sys = QuatKin(w);
        let mut hs = vec![];
        let mut errs = vec![];
        for &n in &[8usize, 16, 32, 64] {
            let h = t_end / n as f64;
            let x = integrate_fixed(
                &sys,
                FixedMethod::Rk4,
                0.0,
                &quat_to_array(&q0),
                t_end,
                h,
                |_, _| {},
            )
            .unwrap();
            let e = (0..4)
                .map(|i| (x[i] - exact[i]).powi(2))
                .sum::<f64>()
                .sqrt();
            hs.push(h);
            errs.push(e);
        }
        let s = fitted_slope(&hs, &errs);
        eprintln!("[measure] integrate.quat_rk4 slope {s:.4}, errors {errs:?}");
        assert!((s - 4.0).abs() <= 0.2);

        // With per-step renormalisation (the projection used by the 6-DOF): norm stays 1 to
        // rounding and the error is not worse than the unprojected one at h = 0.0625.
        let mut ws = FixedWorkspace::new(4);
        let mut x = quat_to_array(&q0);
        let n = 32;
        let h = t_end / n as f64;
        let mut drift_unproj: f64 = 0.0;
        let mut xu = x;
        for i in 0..n {
            step_fixed(&sys, FixedMethod::Rk4, i as f64 * h, &mut x, h, &mut ws).unwrap();
            crate::rotation::normalize_quat(&mut x).unwrap();
            step_fixed(&sys, FixedMethod::Rk4, i as f64 * h, &mut xu, h, &mut ws).unwrap();
            let nu = xu.iter().map(|v| v * v).sum::<f64>().sqrt();
            drift_unproj = drift_unproj.max((nu - 1.0).abs());
        }
        let e_proj = (0..4)
            .map(|i| (x[i] - exact[i]).powi(2))
            .sum::<f64>()
            .sqrt();
        eprintln!(
            "[measure] integrate.quat_rk4 h=0.0625: projected error {e_proj:e}, unprojected norm drift {drift_unproj:e}"
        );
        assert!(e_proj <= errs[2] * 1.0001);
    }

    #[test]
    fn fixed_step_errors_and_backward() {
        let mut ws = FixedWorkspace::new(2);
        let mut x = [1.0];
        assert!(step_fixed(&Linear(1.0), FixedMethod::Rk4, 0.0, &mut x, 0.1, &mut ws).is_err());
        assert!(
            integrate_fixed(
                &Linear(1.0),
                FixedMethod::Rk4,
                0.0,
                &[1.0],
                1.0,
                0.0,
                |_, _| {}
            )
            .is_err()
        );
        // Backward: integrate y' = y from 1 to 0 starting at e; RK4 h = 0.01 error ≈ 1e-10.
        let x = integrate_fixed(
            &Linear(1.0),
            FixedMethod::Rk4,
            1.0,
            &[1f64.exp()],
            0.0,
            0.01,
            |_, _| {},
        )
        .unwrap();
        assert!((x[0] - 1.0).abs() < 1e-8);
        // Observer sees t0 and every step, ending exactly at t_end.
        let mut ts = vec![];
        integrate_fixed(
            &Linear(1.0),
            FixedMethod::Euler,
            0.0,
            &[1.0],
            1.0,
            0.1,
            |t, _| ts.push(t),
        )
        .unwrap();
        assert_eq!(ts.len(), 11);
        assert_eq!(*ts.last().unwrap(), 1.0);
    }

    /// Butcher-tree order conditions Σ b Φ(t) = 1/γ(t) for all 17 trees of order ≤ 5.
    /// Returns the residuals for weights `b` (each entry: (order, residual)).
    fn order_residuals(b: &[f64; 7], scale: impl Fn(u32) -> f64) -> Vec<(u32, f64)> {
        let a = |i: usize, j: usize| if j < 6 { DP_A[i][j] } else { 0.0 };
        let c = DP_C;
        let av = |v: &[f64; 7]| {
            let mut r = [0.0; 7];
            for i in 0..7 {
                for j in 0..7 {
                    r[i] += a(i, j) * v[j];
                }
            }
            r
        };
        let dot = |u: &[f64; 7], v: &[f64; 7]| (0..7).map(|i| u[i] * v[i]).sum::<f64>();
        let pw = |k: i32| {
            let mut r = [0.0; 7];
            for i in 0..7 {
                r[i] = c[i].powi(k);
            }
            r
        };
        let mul = |u: &[f64; 7], v: &[f64; 7]| {
            let mut r = [0.0; 7];
            for i in 0..7 {
                r[i] = u[i] * v[i];
            }
            r
        };
        let one = [1.0; 7];
        let ac = av(&c);
        let ac2 = av(&pw(2));
        let aac = av(&ac);
        let conds: Vec<(u32, f64, f64)> = vec![
            (1, dot(b, &one), 1.0),
            (2, dot(b, &c), 1.0 / 2.0),
            (3, dot(b, &pw(2)), 1.0 / 3.0),
            (3, dot(b, &ac), 1.0 / 6.0),
            (4, dot(b, &pw(3)), 1.0 / 4.0),
            (4, dot(b, &mul(&c, &ac)), 1.0 / 8.0),
            (4, dot(b, &ac2), 1.0 / 12.0),
            (4, dot(b, &aac), 1.0 / 24.0),
            (5, dot(b, &pw(4)), 1.0 / 5.0),
            (5, dot(b, &mul(&pw(2), &ac)), 1.0 / 10.0),
            (5, dot(b, &mul(&c, &ac2)), 1.0 / 15.0),
            (5, dot(b, &mul(&c, &aac)), 1.0 / 30.0),
            (5, dot(b, &mul(&ac, &ac)), 1.0 / 20.0),
            (5, dot(b, &av(&pw(3))), 1.0 / 20.0),
            (5, dot(b, &av(&mul(&c, &ac))), 1.0 / 40.0),
            (5, dot(b, &av(&ac2)), 1.0 / 60.0),
            (5, dot(b, &av(&aac)), 1.0 / 120.0),
        ];
        conds
            .into_iter()
            .map(|(o, lhs, rhs)| (o, lhs - rhs * scale(o)))
            .collect()
    }

    #[test]
    fn dormand_prince_tableau_satisfies_order_conditions() {
        // Independent verification of the transcribed coefficients (core.md §3.2):
        // row sums c_i = Σ_j a_ij; 5th-order weights satisfy all 17 conditions of order ≤ 5;
        // embedded 4th-order weights b̂ = b − e satisfy the 8 conditions of order ≤ 4 and fail
        // at least one of order 5; FSAL: a_7j = b_j. Tolerance 1e-14 (rounding of rationals).
        for i in 0..7 {
            let s: f64 = DP_A[i].iter().sum();
            assert!((s - DP_C[i]).abs() < 1e-14, "row {i}");
        }
        let mut worst: f64 = 0.0;
        for (_, r) in order_residuals(&DP_B, |_| 1.0) {
            worst = worst.max(r.abs());
        }
        let mut bh = [0.0; 7];
        for i in 0..7 {
            bh[i] = DP_B[i] - DP_E[i];
        }
        let res4 = order_residuals(&bh, |_| 1.0);
        let worst4 = res4
            .iter()
            .filter(|(o, _)| *o <= 4)
            .fold(0.0_f64, |m, (_, r)| m.max(r.abs()));
        let max5 = res4
            .iter()
            .filter(|(o, _)| *o == 5)
            .fold(0.0_f64, |m, (_, r)| m.max(r.abs()));
        eprintln!(
            "[measure] integrate.dp_order_conditions b: max residual {worst:e}; b̂ (≤4): {worst4:e}; b̂ order-5 max {max5:e}"
        );
        assert!(worst < 1e-14 && worst4 < 1e-14 && max5 > 1e-6);
        for j in 0..6 {
            assert!((DP_A[6][j] - DP_B[j]).abs() < 1e-16);
        }
    }

    #[test]
    fn dense_output_weights_satisfy_continuous_order_conditions() {
        // b_i(θ) = Σ_j P_ij θ^(j+1) must satisfy Σ b_i(θ) Φ_i(t) = θ^ρ(t)/γ(t) for every tree of
        // order ρ ≤ 4 (4th-order continuous extension), and b(1) = b (continuity with the step).
        let mut worst: f64 = 0.0;
        for &th in &[0.1_f64, 0.25, 0.5, 0.77, 1.0] {
            let mut b = [0.0; 7];
            for i in 0..7 {
                b[i] = (0..4).map(|j| DP_P[i][j] * th.powi(j as i32 + 1)).sum();
            }
            for (o, r) in order_residuals(&b, |o| th.powi(o as i32)) {
                if o <= 4 {
                    worst = worst.max(r.abs());
                }
            }
            if th == 1.0 {
                for i in 0..7 {
                    assert!((b[i] - DP_B[i]).abs() < 1e-14);
                }
            }
        }
        eprintln!("[measure] integrate.dense_order_conditions max residual {worst:e}");
        assert!(worst < 1e-13);
    }

    fn run_dopri(
        sys: &dyn OdeSystem,
        x0: &[f64],
        t_end: f64,
        opts: Dopri5Options,
    ) -> (Vec<f64>, Dopri5Stats) {
        let mut s = Dopri5::new(sys.dim(), opts).unwrap();
        let mut xf = vec![0.0; sys.dim()];
        let st = s
            .integrate(sys, 0.0, x0, t_end, &mut xf, |_| ControlFlow::Continue(()))
            .unwrap();
        (xf, st)
    }

    /// Acceptance factor K for adaptive global error (fixed before running): the controller
    /// bounds the *local* error estimate of the embedded 4th-order formula per step; with local
    /// extrapolation and O(10²) steps on these non-stiff problems we require the global error
    /// ≤ K·(atol + rtol·|y_exact|) with K = 10.
    const K_ACCEPT: f64 = 10.0;

    #[test]
    fn dopri5_vs_analytic() {
        for &tol in &[1e-6, 1e-9] {
            let opts = Dopri5Options {
                rtol: tol,
                atol: tol,
                ..Default::default()
            };
            let mut report = vec![];
            // (a) y' = −y on [0, 10].
            let (x, st) = run_dopri(&Linear(-1.0), &[1.0], 10.0, opts);
            let ex = (-10.0f64).exp();
            let r = (x[0] - ex).abs() / (tol + tol * ex);
            report.push(("exp", r, st.n_accepted));
            // (b) oscillator on [0, 10].
            let (x, st) = run_dopri(&Oscillator, &[1.0, 0.0], 10.0, opts);
            let r = ((x[0] - 10f64.cos()).abs() / (tol + tol * 10f64.cos().abs()))
                .max((x[1] + 10f64.sin()).abs() / (tol + tol * 10f64.sin().abs()));
            report.push(("oscillator", r, st.n_accepted));
            // (c) Riccati y' = −2ty² on [0, 5], y = 1/(1+t²).
            let (x, st) = run_dopri(&Riccati, &[1.0], 5.0, opts);
            let ex = 1.0 / 26.0;
            let r = (x[0] - ex).abs() / (tol + tol * ex);
            report.push(("riccati", r, st.n_accepted));
            for (name, r, n) in &report {
                eprintln!(
                    "[measure] integrate.dopri5 tol={tol:e} {name}: error/tol = {r:.4} ({n} steps)"
                );
                assert!(*r <= K_ACCEPT, "{name} ratio {r}");
            }
        }
    }

    #[test]
    fn dopri5_dense_output_accuracy() {
        // Dense output at 1001 points vs analytic, same acceptance K·tol as the step values.
        let tol = 1e-8;
        let opts = Dopri5Options {
            rtol: tol,
            atol: tol,
            ..Default::default()
        };
        let ts: Vec<f64> = (1..=1000).map(|i| i as f64 * 0.01).collect();
        let out = dopri5_at_times(&Oscillator, 0.0, &[1.0, 0.0], &ts, opts).unwrap();
        let mut worst: f64 = 0.0;
        for (t, x) in ts.iter().zip(&out) {
            let r = ((x[0] - t.cos()).abs() / (tol + tol * t.cos().abs()))
                .max((x[1] + t.sin()).abs() / (tol + tol * t.sin().abs()));
            worst = worst.max(r);
        }
        let out = dopri5_at_times(&Riccati, 0.0, &[1.0], &ts[..500], opts).unwrap();
        for (t, x) in ts.iter().zip(&out) {
            let ex = 1.0 / (1.0 + t * t);
            worst = worst.max((x[0] - ex).abs() / (tol + tol * ex));
        }
        eprintln!("[measure] integrate.dopri5_dense tol=1e-8: max error/tol = {worst:.4}");
        assert!(worst <= K_ACCEPT);
    }

    #[test]
    fn dopri5_dense_output_local_order() {
        // One step of size h from the exact state at t0 = 0.3 on y' = −2ty². The quartic
        // continuous extension has local error O(h^5) at interior θ; the step end (5th-order
        // solution) has O(h^6). Acceptance |slope − p| ≤ 0.2.
        // Step sizes: a first version used h = 0.4…0.05 and was pre-asymptotic (successive
        // error ratios 4, 21, 28 instead of 32; the solution's nearest complex singularity is at
        // distance ≈ 1.04 from t0), so the range was moved to h = 0.05…0.00625 (h/1.04 ≤ 0.05).
        // The smallest dense error (~6e-14) stays ≫ rounding (~1e-16). The step-end fit uses
        // the first three sizes only: the 4th step-end error is at rounding level.
        let t0 = 0.3;
        let exact = |t: f64| 1.0 / (1.0 + t * t);
        let th = 0.37;
        let mut hs = vec![];
        let (mut e_mid, mut e_end) = (vec![], vec![]);
        for &h in &[0.05, 0.025, 0.0125, 0.00625] {
            let opts = Dopri5Options {
                rtol: 1.0,
                atol: 1.0,
                h_init: Some(h),
                h_max: h,
                ..Default::default()
            };
            let mut s = Dopri5::new(1, opts).unwrap();
            let mut xf = [0.0];
            let mut mid = [0.0];
            let mut nsteps = 0;
            s.integrate(&ShiftedRiccati(t0), 0.0, &[exact(t0)], h, &mut xf, |st| {
                nsteps += 1;
                st.interpolate(th * h, &mut mid).unwrap();
                ControlFlow::Continue(())
            })
            .unwrap();
            assert_eq!(nsteps, 1);
            hs.push(h);
            e_mid.push((mid[0] - exact(t0 + th * h)).abs());
            e_end.push((xf[0] - exact(t0 + h)).abs());
        }
        let s_mid = fitted_slope(&hs, &e_mid);
        let s_end = fitted_slope(&hs[..3], &e_end[..3]);
        eprintln!(
            "[measure] integrate.dopri5_local_order dense θ=0.37 slope {s_mid:.4} ({e_mid:?}); step-end slope {s_end:.4} ({e_end:?})"
        );
        assert!((s_mid - 5.0).abs() <= 0.2);
        assert!((s_end - 6.0).abs() <= 0.2);
    }

    struct ShiftedRiccati(f64); // y' = −2 (t + t0) y² (time origin moved to t0)
    impl OdeSystem for ShiftedRiccati {
        fn dim(&self) -> usize {
            1
        }
        fn rhs(&self, t: f64, x: &[f64], d: &mut [f64]) {
            d[0] = -2.0 * (t + self.0) * x[0] * x[0];
        }
    }

    #[test]
    fn dopri5_errors_and_stop() {
        let mut s = Dopri5::new(
            1,
            Dopri5Options {
                h_min: 1e-8,
                ..Default::default()
            },
        )
        .unwrap();
        let mut xf = [0.0];
        let r = s.integrate(&BlowUp, 0.0, &[1.0], 2.0, &mut xf, |_| {
            ControlFlow::Continue(())
        });
        // Expect underflow at the pole t = 1. Measured: the controller may accept a step a
        // few 1e-7 past the pole (error scaled by the huge |y_new|) before underflowing — a known
        // limitation documented in core.md §3.3; the check is only that it stops near t = 1.
        eprintln!("[measure] integrate.dopri5_blowup {r:?}");
        assert!(matches!(r, Err(CoreError::StepSizeUnderflow { t }) if (t - 1.0).abs() < 1e-3));
        let mut s = Dopri5::new(
            2,
            Dopri5Options {
                max_steps: 5,
                ..Default::default()
            },
        )
        .unwrap();
        let mut xf = [0.0; 2];
        let r = s.integrate(&Oscillator, 0.0, &[1.0, 0.0], 100.0, &mut xf, |_| {
            ControlFlow::Continue(())
        });
        assert!(matches!(r, Err(CoreError::MaxStepsExceeded { .. })));
        assert!(
            Dopri5::new(
                1,
                Dopri5Options {
                    rtol: 0.0,
                    ..Default::default()
                }
            )
            .is_err()
        );
        let mut s = Dopri5::new(1, Dopri5Options::default()).unwrap();
        assert!(
            s.integrate(&Linear(1.0), 1.0, &[1.0], 0.0, &mut [0.0], |_| {
                ControlFlow::Continue(())
            })
            .is_err()
        );
        assert!(
            s.integrate(&Oscillator, 0.0, &[1.0, 0.0], 1.0, &mut [0.0, 0.0], |_| {
                ControlFlow::Continue(())
            })
            .is_err()
        );
        // Observer stop: halt at the first step ending after t = 1.
        let mut s = Dopri5::new(2, Dopri5Options::default()).unwrap();
        let mut xf = [0.0; 2];
        let st = s
            .integrate(&Oscillator, 0.0, &[1.0, 0.0], 10.0, &mut xf, |st| {
                if st.t() > 1.0 {
                    ControlFlow::Break(())
                } else {
                    ControlFlow::Continue(())
                }
            })
            .unwrap();
        assert!(st.t > 1.0 && st.t < 10.0);
        assert!((xf[0] - st.t.cos()).abs() < 1e-5);
        // Dense output outside the step is rejected.
        let mut s = Dopri5::new(1, Dopri5Options::default()).unwrap();
        let mut xf = [0.0];
        let mut bad = false;
        s.integrate(&Linear(-1.0), 0.0, &[1.0], 1.0, &mut xf, |st| {
            let mut o = [0.0];
            bad |= st.interpolate(st.t() + 1.0, &mut o).is_ok();
            ControlFlow::Continue(())
        })
        .unwrap();
        assert!(!bad);
    }
}
