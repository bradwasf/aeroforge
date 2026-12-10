//! Comparison with values transcribed from U.S. Standard Atmosphere, 1976 (NASA-TM-X-74335),
//! stored in `validation/reference/us1976_table.csv` (see the header of that file for pages).
//!
//! Tolerance policy (fixed before running): for every printed quantity the tolerance is ONE unit
//! in the last printed digit (ulp of the printed value) — 0.5 ulp for the rounding of the printed
//! number plus 0.5 ulp allowance for the unspecified arithmetic of the program that generated the
//! 1976 tables. Where the source requires a correction (T × M/M0 between 80 and 86 km, Part 1
//! §1.2.4 p. 9) the rounding of the 6-decimal M/M0 node (0.5e-6 relative) is added.
//! The measured error of every comparison is printed in ulps (run with `--nocapture`).

use aeroforge_atmos::gravity::inverse_square;
use aeroforge_atmos::isa::{geopotential_from_geometric, molecular_weight_ratio, us1976};

struct Printed {
    value: f64,
    ulp: f64,
}

/// Parses a printed number like "1.7776e3", "288.150" or "6.958e-6" and returns its value and
/// the unit in its last printed digit.
fn printed(s: &str) -> Option<Printed> {
    let s = s.trim();
    if s.is_empty() {
        return None;
    }
    let (mant, exp) = match s.split_once(['e', 'E']) {
        Some((m, e)) => (m, e.parse::<i32>().expect("exponent")),
        None => (s, 0),
    };
    let decimals = mant.split_once('.').map_or(0, |(_, d)| d.len()) as i32;
    let value: f64 = s.parse().expect("number");
    Some(Printed {
        value,
        ulp: 10f64.powi(exp - decimals),
    })
}

struct Row {
    table: String,
    z: f64,
    h: Printed,
    cols: Vec<Option<Printed>>,
    page: String,
}

fn load() -> Vec<Row> {
    let path = concat!(
        env!("CARGO_MANIFEST_DIR"),
        "/../../validation/reference/us1976_table.csv"
    );
    let text = std::fs::read_to_string(path).expect("reference CSV");
    let mut rows = Vec::new();
    let mut header_seen = false;
    for line in text.lines() {
        if line.starts_with('#') || line.trim().is_empty() {
            continue;
        }
        if !header_seen {
            header_seen = true;
            continue;
        }
        let f: Vec<&str> = line.split(',').collect();
        assert_eq!(f.len(), 13, "bad row: {line}");
        rows.push(Row {
            table: f[0].to_string(),
            z: f[1].parse().unwrap(),
            h: printed(f[2]).unwrap(),
            cols: f[3..11].iter().map(|s| printed(s)).collect(),
            page: f[11].to_string(),
        });
    }
    rows
}

// column indices into Row::cols
const T: usize = 0;
const P: usize = 1;
const RHO: usize = 2;
const CS: usize = 3;
const MU: usize = 4;
const NU: usize = 5;
const G: usize = 6;
const MM0: usize = 7;

struct Tally {
    worst: f64,
    count: usize,
    failures: Vec<String>,
}

impl Tally {
    fn new() -> Self {
        Self {
            worst: 0.0,
            count: 0,
            failures: Vec::new(),
        }
    }
    fn check(&mut self, what: &str, row: &Row, ours: f64, reference: f64, ulp: f64, tol: f64) {
        let (z, page) = (row.z, row.page.as_str());
        let err = ours - reference;
        let in_ulp = err.abs() / ulp;
        self.worst = self.worst.max(in_ulp);
        self.count += 1;
        println!(
            "{what:>4} z={z:>8} p.{page:>3}  ours={ours:<14.7e} ref={reference:<12.6e} err={err:+.3e} ({in_ulp:.2} ulp) tol={tol:.2e}"
        );
        if err.abs() > tol {
            self.failures.push(format!(
                "{what} at z={z}: ours {ours} ref {reference} err {err:e} > tol {tol:e}"
            ));
        }
    }
}

#[test]
fn table_i_temperature_pressure_density() {
    let rows = load();
    let mut tally = Tally::new();
    for r in rows.iter().filter(|r| r.table == "I") {
        let s = us1976(r.z).unwrap();
        // Geopotential altitude column (integer m'): eq. 18.
        tally.check("H", r, s.h_geopotential, r.h.value, r.h.ulp, r.h.ulp);
        let t = r.cols[T].as_ref().unwrap();
        if r.z > 80_000.0 && r.z < 86_000.0 {
            // Main-table T between 80 and 86 km lacks the M/M0 factor (US76 p. 9): corrected
            // reference = printed T × M/M0(Table 8 node; these rows are at nodes).
            let ratio = molecular_weight_ratio(r.z).unwrap();
            let tol = t.ulp * ratio + t.value * 0.5e-6;
            tally.check("T", r, s.temperature, t.value * ratio, t.ulp, tol);
        } else {
            tally.check("T", r, s.temperature, t.value, t.ulp, t.ulp);
        }
        let p = r.cols[P].as_ref().unwrap();
        tally.check(
            "P",
            r,
            s.pressure,
            p.value * 100.0,
            p.ulp * 100.0,
            p.ulp * 100.0,
        );
        let rho = r.cols[RHO].as_ref().unwrap();
        tally.check("rho", r, s.density, rho.value, rho.ulp, rho.ulp);
    }
    println!(
        "Table I: {} comparisons, worst error {:.2} ulp",
        tally.count, tally.worst
    );
    assert!(tally.count >= 27 * 4);
    assert!(tally.failures.is_empty(), "{:#?}", tally.failures);
}

#[test]
fn table_iii_sound_speed_and_viscosity() {
    let rows = load();
    let mut tally = Tally::new();
    for r in rows.iter().filter(|r| r.table == "III") {
        // Rows are all below 80 km, where the M/M0 issue does not arise.
        assert!(r.z < 80_000.0);
        let s = us1976(r.z).unwrap();
        for (col, name, ours) in [
            (CS, "Cs", s.speed_of_sound),
            (MU, "mu", s.dynamic_viscosity),
            (NU, "nu", s.kinematic_viscosity),
        ] {
            let v = r.cols[col].as_ref().unwrap();
            tally.check(name, r, ours, v.value, v.ulp, v.ulp);
        }
    }
    println!(
        "Table III: {} comparisons, worst error {:.2} ulp",
        tally.count, tally.worst
    );
    assert!(tally.failures.is_empty(), "{:#?}", tally.failures);
}

#[test]
fn table_ii_gravity() {
    let rows = load();
    let mut tally = Tally::new();
    for r in rows.iter().filter(|r| r.table == "II") {
        let g = r.cols[G].as_ref().unwrap();
        tally.check("g", r, inverse_square(r.z).unwrap(), g.value, g.ulp, g.ulp);
    }
    println!(
        "Table II: {} comparisons, worst error {:.2} ulp",
        tally.count, tally.worst
    );
    assert!(tally.failures.is_empty(), "{:#?}", tally.failures);
}

#[test]
fn table_8_geopotential_column_and_ratio() {
    // Table 8 prints H (0.1 m' resolution) for each geometric node Z: an independent check of
    // eq. 18. The M/M0 column is compared with the crate's own copy (guards transcription).
    //
    // KNOWN SOURCE DISCREPANCY (found when this test first ran, documented in
    // validation/reports/atmosphere.md): at Z = 81 500 m Table 8 prints H = 80468.2 m', but
    // eq. 18 gives 6356766·81500/6438266 = 80468.317 m' (→ 80468.3). Re-read at 400 dpi: the
    // print is unambiguous. Table I (p. 67) lists H = 80468 for the same Z, consistent with both.
    // Several other Table 8 H entries are truncated rather than rounded (e.g. 79980.858 → .8),
    // but 80468.2 is below even the truncated value. The tolerance is NOT widened: this row is
    // asserted separately to deviate by exactly the amount explained above.
    let rows = load();
    let mut tally = Tally::new();
    for r in rows.iter().filter(|r| r.table == "8") {
        let m = r.cols[MM0].as_ref().unwrap();
        tally.check(
            "M/M0",
            r,
            molecular_weight_ratio(r.z).unwrap(),
            m.value,
            m.ulp,
            1e-15,
        );
        let h = geopotential_from_geometric(r.z).unwrap();
        if (r.z - 81_500.0).abs() < 0.5 {
            let independent = 6_356_766.0 * 81_500.0 / (6_356_766.0 + 81_500.0);
            assert!((h - independent).abs() < 1e-9);
            assert_eq!(r.h.value, 80_468.2);
            let dev = h - r.h.value;
            println!(
                "   H z=   81500 p.  9  KNOWN SOURCE DISCREPANCY: ours={h:.4} printed=80468.2 dev={dev:+.4} (eq. 18 rounds to 80468.3)"
            );
            assert!((dev - 0.117).abs() < 1e-3, "{dev}");
            continue;
        }
        tally.check("H", r, h, r.h.value, r.h.ulp, r.h.ulp);
    }
    println!(
        "Table 8: {} comparisons, worst error {:.2} ulp",
        tally.count, tally.worst
    );
    assert_eq!(tally.count, 25);
    assert!(tally.failures.is_empty(), "{:#?}", tally.failures);
}
