//! Independent verification of `integrate` (fixed-step RK, Dormand–Prince 5(4)).
//!
//! References: exact solutions of non-autonomous / nonlinear scalar ODEs; exact-rational
//! order-condition results produced by validation/cross_checks/core_cross_check.py (17 rooted
//! trees to order 5, continuous order 4 for the dense output, parsed from integrate.rs).
#![allow(clippy::float_cmp)]

mod common;

use aeroforge_core::CoreError;
use aeroforge_core::integrate::*;
use common::reference;
use std::cell::Cell;
use std::ops::ControlFlow;

/// y' = y cos t, y(0) = 1 → y = exp(sin t). Non-autonomous: exercises the c_i nodes.
struct ExpSin;
impl OdeSystem for ExpSin {
    fn dim(&self) -> usize {
        1
    }
    fn rhs(&self, t: f64, x: &[f64], d: &mut [f64]) {
        d[0] = x[0] * t.cos();
    }
}

/// y' = −2 t y², y(0) = 1 → y = 1/(1 + t²). Nonlinear and non-autonomous.
struct Rational;
impl OdeSystem for Rational {
    fn dim(&self) -> usize {
        1
    }
    fn rhs(&self, t: f64, x: &[f64], d: &mut [f64]) {
        d[0] = -2.0 * t * x[0] * x[0];
    }
}

/// y' = y², y(0) = 1 → y = 1/(1 − t), blows up at t = 1.
struct BlowUp;
impl OdeSystem for BlowUp {
    fn dim(&self) -> usize {
        1
    }
    fn rhs(&self, _t: f64, x: &[f64], d: &mut [f64]) {
        d[0] = x[0] * x[0];
    }
}

/// Right-hand side that is NaN everywhere; counts evaluations.
struct NanRhs<'a>(&'a Cell<usize>);
impl OdeSystem for NanRhs<'_> {
    fn dim(&self) -> usize {
        2
    }
    fn rhs(&self, _t: f64, _x: &[f64], d: &mut [f64]) {
        self.0.set(self.0.get() + 1);
        d.fill(f64::NAN);
    }
}

#[test]
fn v_int_dormand_prince_exact_rational_order_conditions() {
    // Exact Fraction arithmetic in the Python cross-check (no tolerance: residuals are exact 0).
    let dp = &reference()["dormand_prince_exact"];
    for key in [
        "b_order5_exact",
        "bhat_order4_exact",
        "bhat_fails_order5",
        "b_fails_order6",
        "fsal_row7_equals_b",
        "c7_is_1",
        "dense_order4_exact",
    ] {
        assert_eq!(dp[key], serde_json::Value::Bool(true), "{key}");
    }
    assert_eq!(dp["n_trees_le5"], 17);
    assert_eq!(dp["row_sum_max"].as_f64(), Some(0.0));
    assert_eq!(dp["dense_b_at_1_max_residual"].as_f64(), Some(0.0));
    // The table compiled into the crate is the one the script parsed: spot-check a few
    // entries against literal rationals.
    assert_eq!(DP_A[4][2], 64448.0 / 6561.0);
    assert_eq!(DP_E[4], -17253.0 / 339200.0);
    assert_eq!(DP_P[6][3], 69997945.0 / 29380423.0);
}

/// Run Dopri5 as a fixed-step DP5 method: tolerances so loose that every step is accepted,
/// h_init = h_max = h. Returns (max error at step ends, max error of dense output at
/// mid-steps).
fn dp5_fixed<S: OdeSystem>(sys: &S, exact: impl Fn(f64) -> f64, t_end: f64, h: f64) -> (f64, f64) {
    let opts = Dopri5Options {
        rtol: 1e10,
        atol: 1e10,
        h_init: Some(h),
        h_max: h,
        ..Default::default()
    };
    let mut s = Dopri5::new(1, opts).unwrap();
    let mut out = [0.0];
    let (mut e_end, mut e_mid) = (0.0_f64, 0.0_f64);
    let mut tmp = [0.0];
    s.integrate(sys, 0.0, &[exact(0.0)], t_end, &mut out, |st| {
        e_end = e_end.max((st.state()[0] - exact(st.t())).abs());
        let tm = 0.5 * (st.t_old() + st.t());
        st.interpolate(tm, &mut tmp).unwrap();
        e_mid = e_mid.max((tmp[0] - exact(tm)).abs());
        ControlFlow::Continue(())
    })
    .unwrap();
    (e_end, e_mid)
}

#[test]
fn v_int_dp5_observed_order_end_to_end() {
    // Spec (set before running): with every step accepted, DP5 global error is O(h⁵): observed
    // order of the finest halving in [4.6, 5.4]. Dense output is a 4th-order continuous
    // extension (local error O(h⁵)); together with the O(h⁵) global error the mid-step error
    // is O(h⁵); an order-3 interpolant would show ≈ 4. Spec: mid-step observed order ≥ 4.5.
    let hs = [0.2, 0.1, 0.05, 0.025];
    for (name, res) in [
        (
            "exp(sin t)",
            hs.map(|h| dp5_fixed(&ExpSin, |t: f64| t.sin().exp(), 4.0, h)),
        ),
        (
            "1/(1+t²)",
            hs.map(|h| dp5_fixed(&Rational, |t: f64| 1.0 / (1.0 + t * t), 4.0, h)),
        ),
    ] {
        let p_end: Vec<f64> = res.windows(2).map(|w| (w[0].0 / w[1].0).log2()).collect();
        let p_mid: Vec<f64> = res.windows(2).map(|w| (w[0].1 / w[1].1).log2()).collect();
        eprintln!(
            "[verify] integrate DP5 fixed-step {name}: errors(end) {:?}, orders {:?}; \
             dense mid-step errors {:?}, orders {:?}",
            res.map(|r| r.0),
            p_end,
            res.map(|r| r.1),
            p_mid
        );
        let pe = *p_end.last().unwrap();
        let pm = *p_mid.last().unwrap();
        assert!((4.6..=5.4).contains(&pe), "{name}: end order {pe}");
        assert!(pm >= 4.5, "{name}: dense order {pm}");
    }
}

#[test]
fn v_int_dense_output_endpoints() {
    // θ = 0 must return y_old and θ = 1 must return y_new: Σ_j P_ij = b_i exactly (rational
    // check above), so only rounding remains: tolerance 8ε·max|y| (here |y| ≤ e).
    let mut s = Dopri5::new(1, Dopri5Options::default()).unwrap();
    let mut out = [0.0];
    let mut worst: f64 = 0.0;
    let mut tmp = [0.0];
    s.integrate(&ExpSin, 0.0, &[1.0], 10.0, &mut out, |st| {
        st.interpolate(st.t_old(), &mut tmp).unwrap();
        worst = worst.max((tmp[0] - st.state_old()[0]).abs());
        st.interpolate(st.t(), &mut tmp).unwrap();
        worst = worst.max((tmp[0] - st.state()[0]).abs());
        ControlFlow::Continue(())
    })
    .unwrap();
    eprintln!("[verify] integrate dense output endpoint mismatch = {worst:e}");
    assert!(worst <= 8.0 * f64::EPSILON * std::f64::consts::E);
}

#[test]
fn v_int_adaptive_controller_behaviour() {
    // Contract checks of the PI controller (Hairer–Wanner DOPRI5 constants):
    // * every accepted step ≤ h_max (relative slack 1e-12 for t + h rounding);
    // * consecutive accepted-step ratio ≤ 10 × 1.01 (FAC_MAX, plus the ≤ 1 % stretch of the
    //   final step);
    // * the integration ends exactly at t_end;
    // * achieved error tracks the tolerance: |e| ≤ 100·rtol over t ∈ [0, 20] (|y| ≤ e).
    for &rtol in &[1e-4, 1e-6, 1e-8, 1e-10] {
        let opts = Dopri5Options {
            rtol,
            atol: rtol * 1e-3,
            h_max: 0.7,
            ..Default::default()
        };
        let mut s = Dopri5::new(1, opts).unwrap();
        let mut out = [0.0];
        let mut prev_h: Option<f64> = None;
        let (mut max_ratio, mut max_h, mut max_err) = (0.0_f64, 0.0_f64, 0.0_f64);
        let st = s
            .integrate(&ExpSin, 0.0, &[1.0], 20.0, &mut out, |st| {
                let h = st.t() - st.t_old();
                if let Some(p) = prev_h {
                    max_ratio = max_ratio.max(h / p);
                }
                prev_h = Some(h);
                max_h = max_h.max(h);
                max_err = max_err.max((st.state()[0] - st.t().sin().exp()).abs());
                ControlFlow::Continue(())
            })
            .unwrap();
        eprintln!(
            "[verify] integrate DP5 rtol={rtol:e}: accepted {}, rejected {}, rhs {}, max err {max_err:e}, \
             max step ratio {max_ratio:.3}, max h {max_h:.4}",
            st.n_accepted, st.n_rejected, st.n_rhs
        );
        assert_eq!(st.t, 20.0);
        assert!(max_h <= 0.7 * (1.0 + 1e-12));
        assert!(max_ratio <= 10.0 * 1.01);
        assert!(max_err <= 100.0 * rtol, "rtol {rtol}: err {max_err}");
        // n_rhs bookkeeping: 2 (f(t0) + initial-step probe) + 6 per attempted step.
        assert_eq!(st.n_rhs, 2 + 6 * (st.n_accepted + st.n_rejected));
    }
}

#[test]
fn v_int_finite_time_blow_up_reports_error() {
    // y' = y² from y(0) = 1 to t = 2: solution leaves every finite range at t = 1.
    // Spec: Err (StepSizeUnderflow or MaxStepsExceeded), never Ok, located near t = 1.
    // Spec correction (recorded in the report): the first version required t ≤ 1.0, which
    // ignored that the *numerical* solution blows up at a time shifted by the global error
    // (O(rtol) relative; measured shift +2.4e-7 at rtol = 1e-6, with y ≈ 7e13 still positive,
    // i.e. the integrator never stepped across the pole). Window: (0.9, 1 + 1e-3].
    let mut s = Dopri5::new(1, Dopri5Options::default()).unwrap();
    let mut out = [0.0];
    let r = s.integrate(&BlowUp, 0.0, &[1.0], 2.0, &mut out, |_| {
        ControlFlow::Continue(())
    });
    eprintln!("[verify] integrate blow-up → {r:?}");
    match r {
        Err(CoreError::StepSizeUnderflow { t }) | Err(CoreError::MaxStepsExceeded { t, .. }) => {
            assert!(t > 0.9 && t <= 1.0 + 1e-3, "t = {t}")
        }
        other => panic!("expected an error, got {other:?}"),
    }
}

#[test]
fn v_int_nan_rhs_at_t1_fails_fast() {
    // Non-finite RHS at t0 = 1: the effective h_min = 10ε|t| > 0, so step rejection must end in
    // StepSizeUnderflow after O(100) attempts. Spec: Err within 5 000 RHS evaluations.
    let n = Cell::new(0);
    let mut s = Dopri5::new(2, Dopri5Options::default()).unwrap();
    let mut out = [0.0; 2];
    let r = s.integrate(&NanRhs(&n), 1.0, &[1.0, 2.0], 2.0, &mut out, |_| {
        ControlFlow::Continue(())
    });
    eprintln!(
        "[verify] integrate NaN rhs at t0=1 → {r:?} after {} rhs evals",
        n.get()
    );
    assert!(r.is_err() && n.get() <= 5_000);
}

#[test]
#[ignore = "defect D5: NaN RHS at t0 = 0 with h_min = 0 never underflows (h → 0) and burns the whole max_steps budget (see validation/reports/core-verification.md)"]
fn v_int_nan_rhs_at_t0_zero_fails_fast() {
    // Same as above with t0 = 0 (the common case). h_min = max(0, 10ε·0) = 0, so the step
    // shrinks to exactly 0 and is retried until max_steps. Spec: Err within 5 000 RHS evals.
    let n = Cell::new(0);
    let mut s = Dopri5::new(2, Dopri5Options::default()).unwrap();
    let mut out = [0.0; 2];
    let r = s.integrate(&NanRhs(&n), 0.0, &[1.0, 2.0], 1.0, &mut out, |_| {
        ControlFlow::Continue(())
    });
    eprintln!(
        "[verify] integrate NaN rhs at t0=0 → {r:?} after {} rhs evals",
        n.get()
    );
    assert!(r.is_err());
    assert!(
        n.get() <= 5_000,
        "{} RHS evaluations before failing",
        n.get()
    );
}

#[test]
#[ignore = "defect D2: dopri5_at_times accepts NaN entries in t_eval and silently returns zero states (see validation/reports/core-verification.md)"]
fn v_int_dopri5_at_times_rejects_nan_times() {
    // A NaN in t_eval passes the `<=` monotonicity check (all comparisons with NaN are false);
    // the observer never reaches that index, so the corresponding rows (and every later row)
    // keep their zero initialisation. Spec: InvalidInput.
    let r = dopri5_at_times(
        &ExpSin,
        0.0,
        &[1.0],
        &[0.5, f64::NAN, 2.0],
        Dopri5Options::default(),
    );
    assert!(r.is_err(), "returned {r:?}");
}

#[test]
fn v_int_dopri5_at_times_accuracy() {
    // Dense-output sampling vs exact solution; rtol = atol = 1e-10, spec |e| ≤ 100·1e-10·e.
    let ts: Vec<f64> = (1..=50).map(|i| i as f64 * 0.37).collect();
    let opts = Dopri5Options {
        rtol: 1e-10,
        atol: 1e-10,
        ..Default::default()
    };
    let ys = dopri5_at_times(&ExpSin, 0.0, &[1.0], &ts, opts).unwrap();
    let worst = ts
        .iter()
        .zip(&ys)
        .map(|(t, y)| (y[0] - t.sin().exp()).abs())
        .fold(0.0_f64, f64::max);
    eprintln!("[verify] integrate dopri5_at_times max error = {worst:e}");
    assert!(worst <= 100.0 * 1e-10 * std::f64::consts::E);
}

#[test]
fn v_int_fixed_step_rk4_order_on_nonautonomous_problem() {
    // RK4 global order 4 on y' = y cos t: observed order of the last halving in [3.8, 4.2];
    // Heun order 2 in [1.9, 2.1]; Euler order 1 in [0.9, 1.1].
    for (m, lo, hi) in [
        (FixedMethod::Rk4, 3.8, 4.2),
        (FixedMethod::Heun, 1.9, 2.1),
        (FixedMethod::Euler, 0.9, 1.1),
    ] {
        let err = |h: f64| {
            let x = integrate_fixed(&ExpSin, m, 0.0, &[1.0], 3.0, h, |_, _| {}).unwrap();
            (x[0] - 3f64.sin().exp()).abs()
        };
        let (e1, e2) = (err(0.01), err(0.005));
        let p = (e1 / e2).log2();
        eprintln!("[verify] integrate {m:?} observed order {p:.4} (errors {e1:e}, {e2:e})");
        assert!((lo..=hi).contains(&p));
    }
}

#[test]
#[ignore = "defect D6: integrate_fixed with span/h_max beyond usize saturates the step count and loops ~1.8e19 times instead of erroring (see validation/reports/core-verification.md)"]
fn v_int_integrate_fixed_absurd_step_count_errors() {
    // t ∈ [0, 1] with h_max = 1e-300 requests 1e300 steps; `as usize` saturates to
    // usize::MAX, so the documented "steps no longer than h_max" cannot hold and the call
    // effectively never returns. Spec: Err(InvalidInput) without stepping. The observer
    // panics after 1000 calls to keep this test finite; the panic is caught and reported.
    let calls = Cell::new(0usize);
    let r = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
        integrate_fixed(
            &ExpSin,
            FixedMethod::Euler,
            0.0,
            &[1.0],
            1.0,
            1e-300,
            |_, _| {
                calls.set(calls.get() + 1);
                if calls.get() > 1000 {
                    panic!("stepping started");
                }
            },
        )
    }));
    match r {
        Ok(res) => assert!(res.is_err(), "returned {res:?}"),
        Err(_) => panic!("integrate_fixed began ~usize::MAX steps instead of returning an error"),
    }
}
