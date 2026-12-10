//! Shared helpers for the independent verification tests (`verify_*.rs`).
//!
//! Reference data in `tests/data/core_reference.json` is produced by
//! `validation/cross_checks/core_cross_check.py` (mpmath, 40 significant digits; see that file
//! for the algorithms). Values are stored as decimal strings with 22 significant digits and are
//! parsed with Rust's correctly rounded `str::parse::<f64>`.
#![allow(dead_code)]

use serde_json::Value;
use std::sync::OnceLock;

pub fn reference() -> &'static Value {
    static REF: OnceLock<Value> = OnceLock::new();
    REF.get_or_init(|| {
        serde_json::from_str(include_str!("../data/core_reference.json"))
            .expect("reference JSON parses")
    })
}

/// Parse a JSON string or number into f64.
pub fn num(v: &Value) -> f64 {
    match v {
        Value::String(s) => s.parse().expect("decimal string"),
        Value::Number(n) => n.as_f64().expect("f64"),
        _ => panic!("not a number: {v}"),
    }
}

pub fn nums(v: &Value) -> Vec<f64> {
    v.as_array().expect("array").iter().map(num).collect()
}

pub const EPS: f64 = f64::EPSILON;
