//! Round-4 re-check of R3-3 (clamped nondimensional rates are always flagged unvalidated,
//! `nondim_rate_validated > nondim_rate_max` accepted). validation/reports/dynamics-verification.md
//! §14.
//!
//! EXPECTATIONS (copied from §14.1, written before the first run):
//! * R4-F1 validated 0.6 > max 0.5: p̂, q̂, r̂ at ±0.45 have neither flag; at ±0.55 both
//!   `nondim_rate_clamped` and `nondim_rate_unvalidated`.
//! * R4-F2 α̇̂ clamp with validated 0.3 > max 0.2 (unmodified GA, level attitude, zero rates,
//!   α̇ ≈ g/V as in R3-F1): a clamped α̇̂ also carries `nondim_rate_unvalidated`; α̇̂ < 0.2 has
//!   neither flag. α̇̂ is computed by the test as |α̇|c̄/(2V) from the evaluation.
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

fn with_bounds(mut s: ModelSpec, clamp: f64, validated: f64) -> ModelSpec {
    for e in &mut s.elements {
        if let ElementSpec::Derivatives { derivatives, .. } = e {
            derivatives.validity.nondim_rate_max = clamp;
            derivatives.validity.nondim_rate_validated = validated;
        }
    }
    s
}

/// GA without α̇ derivatives, so a pitch rate does not also produce an α̇̂ flag.
fn spec_no_alphadot() -> ModelSpec {
    let txt = data("academic_ga.json")
        .replace("\"CL_alphadot\": 1.7", "\"CL_alphadot\": 0.0")
        .replace("\"Cm_alphadot\": -5.2", "\"Cm_alphadot\": 0.0");
    assert!(txt.contains("\"CL_alphadot\": 0.0") && txt.contains("\"Cm_alphadot\": 0.0"));
    serde_json::from_str(&txt).unwrap()
}

#[test]
fn r4_f1_validated_above_clamp_all_axes() {
    let m = AircraftDynamicsModel::from_spec(with_bounds(spec_no_alphadot(), 0.5, 0.6))
        .expect("accepted (implementer's choice, §13.4)");
    let env = std_env();
    let u = m.default_controls();
    let mut n = 0;
    for (axis, len) in [(0usize, B), (1, CBAR), (2, B)] {
        for (hat, expect) in [(0.45, 0), (0.55, CLAMP | UNVAL)] {
            for sgn in [1.0, -1.0] {
                let mut w = [0.0; 3];
                w[axis] = sgn * hat * 2.0 * V / len;
                let x = state_from_euler(&m, [0.0, 0.0, -1000.0], [V, 0.0, 0.0], [0.0; 3], w, &u);
                let fl = m.evaluate(&env, 0.0, &x, &u).flags & (CLAMP | UNVAL);
                assert_eq!(fl, expect, "axis {axis}, hat {}", sgn * hat);
                n += 1;
            }
        }
    }
    println!("R4-F1: {n} samples (p̂, q̂, r̂ at ±0.45, ±0.55) flagged as expected");
}

#[test]
fn r4_f2_alpha_dot_clamp_with_validated_above_clamp() {
    let m = AircraftDynamicsModel::from_spec(with_bounds(ga_spec(), 0.2, 0.3)).unwrap();
    let env = std_env();
    let u = m.default_controls();
    let at = |v: f64| {
        let x = state_from_euler(
            &m,
            [0.0, 0.0, -100.0],
            [v, 0.0, 0.0],
            [0.0; 3],
            [0.0; 3],
            &u,
        );
        let ev = m.evaluate(&env, 0.0, &x, &u);
        (
            ev.alpha_dot.abs() * CBAR / (2.0 * ev.airspeed),
            ev.flags & (CLAMP | UNVAL),
        )
    };
    let mut seen = (false, false);
    for v in [4.0, 5.0, 6.0, 8.0, 10.0, 15.0, 20.0, 30.0, 45.0] {
        let (hat, fl) = at(v);
        println!(
            "R4-F2: V = {v} m/s: α̇̂ = {hat:.4}, clamped {}, unvalidated {}",
            fl & CLAMP != 0,
            fl & UNVAL != 0
        );
        if fl & CLAMP != 0 {
            assert!(
                fl & UNVAL != 0,
                "clamped α̇̂ not flagged unvalidated at V = {v}"
            );
            seen.0 = true;
        } else if hat < 0.2 * (1.0 - 1e-9) {
            assert_eq!(fl, 0, "α̇̂ = {hat} below both bounds flagged at V = {v}");
            seen.1 = true;
        }
    }
    assert!(
        seen.0 && seen.1,
        "both a clamped and an unflagged sample are needed: {seen:?}"
    );
}
