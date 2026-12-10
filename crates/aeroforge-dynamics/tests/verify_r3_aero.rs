//! Round-3 re-check of the nondimensional-rate flag (D3 recommendation, fix 129986c) and of
//! the optional new model fields. validation/reports/dynamics-verification.md §12.
//!
//! EXPECTATIONS AND TOLERANCES: copied from §12.1 (written before the first run).
//! * R3-F1 rate flag: p̂, q̂, r̂, α̇̂ each at 0.25·(1 ± 1e-9): `nondim_rate_unvalidated` iff the
//!   value exceeds 0.25; force and moment bit-identical to an unbounded model below the clamp (0.5); the
//!   clamp flag only above 0.5; default 0.25 when the field is absent; ≤ 0 or NaN rejected.
//! * R3-F2 `nondim_rate_validated` > `nondim_rate_max`: either rejected, or a clamped sample is
//!   also flagged unvalidated.
//! * R3-P3 files without `cl_max` / `nondim_rate_validated` load, with the defaults.
//!
//! Isolation of p̂, q̂, r̂ from α̇̂: a pitch rate q gives α̇ ≈ q, so α̇̂ ≈ q̂ near the same
//! threshold. The p̂/q̂/r̂ checks use the GA model with `CL_alphadot` = `Cm_alphadot` = 0
//! (α̇ terms absent ⇒ α̇̂ is not tested, aero.rs `has_ad`); α̇̂ is checked on the unmodified model.
#![recursion_limit = "512"]
mod common;

use aeroforge_dynamics::model::ElementSpec;
use aeroforge_dynamics::sim::state_from_euler;
use aeroforge_dynamics::{AircraftDynamicsModel, ModelSpec, flags};
use common::*;

const UNVAL: u32 = flags::NONDIM_RATE_UNVALIDATED;
const CLAMP: u32 = flags::NONDIM_RATE_CLAMPED;
const B: f64 = 10.9;
const CBAR: f64 = 1.5;
const V: f64 = 50.0;

fn spec_no_alphadot() -> ModelSpec {
    let txt = data("academic_ga.json")
        .replace("\"CL_alphadot\": 1.7", "\"CL_alphadot\": 0.0")
        .replace("\"Cm_alphadot\": -5.2", "\"Cm_alphadot\": 0.0");
    assert!(txt.contains("\"CL_alphadot\": 0.0") && txt.contains("\"Cm_alphadot\": 0.0"));
    serde_json::from_str(&txt).unwrap()
}

fn with_bounds(mut s: ModelSpec, clamp: f64, validated: f64) -> ModelSpec {
    for e in &mut s.elements {
        if let ElementSpec::Derivatives { derivatives, .. } = e {
            derivatives.validity.nondim_rate_max = clamp;
            derivatives.validity.nondim_rate_validated = validated;
        }
    }
    s
}

fn build(s: ModelSpec) -> AircraftDynamicsModel {
    AircraftDynamicsModel::from_spec(s).unwrap()
}

/// Evaluate at V = 50 m/s level, body rates `w`; returns (flags, force, moment).
fn eval_at(m: &AircraftDynamicsModel, w: [f64; 3]) -> (u32, [f64; 3], [f64; 3]) {
    let env = std_env();
    let u = m.default_controls();
    let x = state_from_euler(m, [0.0, 0.0, -1000.0], [V, 0.0, 0.0], [0.0; 3], w, &u);
    let ev = m.evaluate(&env, 0.0, &x, &u);
    (
        ev.flags,
        [ev.force_b.x, ev.force_b.y, ev.force_b.z],
        [ev.moment_b.x, ev.moment_b.y, ev.moment_b.z],
    )
}

#[test]
fn r3_f1_rate_flag_thresholds_and_values() {
    let m = build(spec_no_alphadot());
    let m_inf = build(with_bounds(spec_no_alphadot(), 1e6, 1e6));
    let mut checked = 0;
    for (axis, len) in [("p", B), ("q", CBAR), ("r", B)] {
        for (hat, expect) in [
            (0.25 * (1.0 - 1e-9), 0),
            (0.25 * (1.0 + 1e-9), UNVAL),
            (0.4, UNVAL),
            (0.5 * (1.0 - 1e-9), UNVAL),
            (0.5 * (1.0 + 1e-9), UNVAL | CLAMP),
        ] {
            let rate = hat * 2.0 * V / len;
            let w = match axis {
                "p" => [rate, 0.0, 0.0],
                "q" => [0.0, rate, 0.0],
                _ => [0.0, 0.0, rate],
            };
            for sgn in [1.0, -1.0] {
                let ws = w.map(|c| sgn * c);
                let (fl, f, mo) = eval_at(&m, ws);
                let (fl_inf, f_inf, mo_inf) = eval_at(&m_inf, ws);
                assert_eq!(fl & (UNVAL | CLAMP), expect, "{axis}̂ = {}", sgn * hat);
                assert_eq!(fl_inf & (UNVAL | CLAMP), 0);
                if expect & CLAMP == 0 {
                    assert_eq!(
                        (f, mo),
                        (f_inf, mo_inf),
                        "{axis}̂ = {}: value changed",
                        sgn * hat
                    );
                } else {
                    assert_ne!(mo, mo_inf);
                }
                checked += 1;
            }
        }
    }
    println!("R3-F1 p̂/q̂/r̂: {checked} samples, flags and values as expected");
}

#[test]
fn r3_f1_alpha_dot_hat_threshold() {
    // unmodified GA: level attitude, zero rates, α̇ ≈ g/V. Bisect V for α̇̂ = 0.25, then evaluate
    // at V·(1 ∓ 1e-7) and compare the flag with own α̇̂ = |α̇|c̄/(2V) from the evaluation.
    let m = ga();
    let env = std_env();
    let u = m.default_controls();
    let adh = |v: f64| {
        let x = state_from_euler(
            &m,
            [0.0, 0.0, -100.0],
            [v, 0.0, 0.0],
            [0.0; 3],
            [0.0; 3],
            &u,
        );
        let ev = m.evaluate(&env, 0.0, &x, &u);
        (ev.alpha_dot.abs() * CBAR / (2.0 * ev.airspeed), ev.flags)
    };
    let (mut lo, mut hi) = (2.0, 42.0);
    assert!(adh(lo).0 > 0.25 && adh(hi).0 < 0.25);
    for _ in 0..200 {
        let mid = 0.5 * (lo + hi);
        if adh(mid).0 > 0.25 {
            lo = mid
        } else {
            hi = mid
        }
    }
    let mut n = 0;
    for v in [lo * (1.0 - 1e-7), hi * (1.0 + 1e-7), 0.5 * lo, 2.0 * hi] {
        let (a, fl) = adh(v);
        println!(
            "R3-F1 α̇̂: V = {v:.9} m/s, α̇̂ = {a:.12}, unvalidated = {}",
            fl & UNVAL != 0
        );
        assert_eq!(fl & UNVAL != 0, a > 0.25, "V {v}");
        n += 1;
    }
    println!("R3-F1 α̇̂ threshold at V ≈ {lo:.9} m/s; {n} samples");
}

#[test]
fn r3_f1_contract_defaults_and_rejection() {
    // R3-P3: the test-data files predate the new fields (last changed in f53ca6e) and load
    let s = ga_spec();
    let mut n = 0;
    for e in &s.elements {
        if let ElementSpec::Derivatives { derivatives, .. } = e {
            assert_eq!(derivatives.validity.nondim_rate_validated, 0.25);
            n += 1;
        }
    }
    assert!(n > 0);
    assert!(!data("academic_ga.json").contains("nondim_rate_validated"));
    assert!(!data("academic_quad.json").contains("cl_max"));
    let _ = quad();
    for bad in [0.0, -0.1, f64::NAN] {
        let r = AircraftDynamicsModel::from_spec(with_bounds(ga_spec(), 0.5, bad));
        println!(
            "R3-F1 nondim_rate_validated = {bad}: {}",
            r.as_ref()
                .map(|_| "accepted".to_string())
                .unwrap_or_else(|e| format!("rejected: {e}"))
        );
        assert!(r.is_err(), "{bad} accepted");
    }
}

#[test]
#[ignore = "defect R3-3 (low): validity.nondim_rate_validated > nondim_rate_max is accepted, and a sample whose rate is clamped is then not flagged nondim_rate_unvalidated (validation/reports/dynamics-verification.md §12)"]
fn r3_f2_validated_above_clamp() {
    let r = AircraftDynamicsModel::from_spec(with_bounds(spec_no_alphadot(), 0.5, 0.6));
    match r {
        Err(e) => println!("R3-F2: rejected: {e}"),
        Ok(m) => {
            let (fl, _, _) = eval_at(&m, [0.55 * 2.0 * V / B, 0.0, 0.0]);
            println!(
                "R3-F2: accepted; p̂ = 0.55 flags: clamped {}, unvalidated {}",
                fl & CLAMP != 0,
                fl & UNVAL != 0
            );
            assert!(
                fl & CLAMP != 0 && fl & UNVAL != 0,
                "clamped sample not flagged unvalidated"
            );
        }
    }
}
