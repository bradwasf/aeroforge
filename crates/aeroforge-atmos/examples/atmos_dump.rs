//! Prints the U.S. Standard Atmosphere 1976 state for each geometric altitude (m) read from stdin
//! (one per line) as one JSON object per line. Used by
//! `validation/scripts/verify_atmos_ambiance.py` (independent-oracle cross-check).
//!
//! Output fields (SI): z, h, t, tm, p, rho, cs, mu, nu; out-of-domain or unparsable lines print
//! `{"z": <input>, "error": "<message>"}`.

use std::io::{self, BufRead, Write};

fn main() {
    let stdin = io::stdin();
    let mut out = io::BufWriter::new(io::stdout().lock());
    for line in stdin.lock().lines() {
        let Ok(line) = line else { break };
        let text = line.trim();
        if text.is_empty() {
            continue;
        }
        let z: f64 = match text.parse() {
            Ok(z) => z,
            Err(e) => {
                writeln!(out, "{{\"z\": null, \"error\": \"{e}\"}}").ok();
                continue;
            }
        };
        match aeroforge_atmos::us1976(z) {
            Ok(s) => writeln!(
                out,
                "{{\"z\": {:.17e}, \"h\": {:.17e}, \"t\": {:.17e}, \"tm\": {:.17e}, \"p\": {:.17e}, \
                 \"rho\": {:.17e}, \"cs\": {:.17e}, \"mu\": {:.17e}, \"nu\": {:.17e}}}",
                s.h_geometric,
                s.h_geopotential,
                s.temperature,
                s.molecular_scale_temperature,
                s.pressure,
                s.density,
                s.speed_of_sound,
                s.dynamic_viscosity,
                s.kinematic_viscosity
            ),
            Err(e) => writeln!(out, "{{\"z\": {z:.17e}, \"error\": \"{e}\"}}"),
        }
        .ok();
    }
}
