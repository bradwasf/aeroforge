//! Independent verification of `aeroforge_atmos::isa` (U.S. Standard Atmosphere 1976, −5…86 km).
//!
//! Written by the reviewer, not the implementer. Nothing here is taken from the crate's docs,
//! comments, `validation/reference/us1976_table.csv` or validation report; every constant and
//! table value below was read by the reviewer from the scanned NTRS PDF of NASA-TM-X-74335
//! (https://ntrs.nasa.gov/api/citations/19770009539/downloads/19770009539.pdf, "pdf index" =
//! 0-based page index in that file):
//!
//! * R* = 8.31432e3 N·m/(kmol·K) (p. 3 text, idx 18); g0 = g0' = 9.80665 (p. 3); r0 = 6 356 766 m
//!   (p. 8, idx 23, below eq. 17); M0 = 28.9644 kg/kmol (p. 9, idx 24, §1.2.4); P0 = 101 325 Pa
//!   (p. 12, idx 27); T0 = 288.15 K, β = 1.458e-6 (Table 2, idx 17); γ = 1.40 (p. 18, idx 33,
//!   §1.3.10); S = 110.4 K (p. 19, idx 34, text below eq. 51 — Table 2 prints "110 K").
//! * Table 4 (p. 3, idx 18): Hb = 0, 11, 20, 32, 47, 51, 71, 84.8520 km'; LM,b = −6.5, 0, +1.0,
//!   +2.8, 0, −2.8, −2.0 K/km'.
//! * Table 8 (p. 9, idx 24), right-hand (geometric Z) columns: M/M0 at Z = 80.0…86.0 km.
//! * Eqs. 17, 18, 19 (p. 8), 22 (p. 9), 33a, 33b (p. 12), 42, 50, 51, 52.
//!
//! Two references are used:
//! 1. `reference_closed_form` — the layer equations re-typed from the PDF (eqs. 18, 23, 33a/b,
//!    22, 42, 50, 51, 52), base pressures by recursion as stated in §1.3.1 (p. 12).
//! 2. `reference_quadrature` — **does not use eqs. 33a/33b**: ln P = ln P0 − (g0'M0/R*)∫₀^H dH'/TM
//!    by 16-point Gauss–Legendre per layer segment (hydrostatic eq. integrated numerically).
//!
//! Table values: 31 Table I rows (T, TM, P, ρ) and 5 Table III rows (Cs, μ, ν), chosen with a
//! seeded RNG (Python `random.Random(20261210).sample(altitudes, 26)` over the 693 geometric
//! altitudes ≤ 86 km listed in Table I, plus `random.Random(20261211).sample(80…86 km, 4)` for
//! the M/M0 region and the 86 km row), then read by eye from page images rendered at 220 dpi.
//! Exponents are printed once per 10-row block and were taken from the block's first row.

use aeroforge_atmos::isa::{self, AtmosphereState};
use aeroforge_atmos::{AtmosError, us1976};

// ---------------- constants re-typed from the PDF ----------------
const R_STAR: f64 = 8.31432e3;
const G0P: f64 = 9.80665;
const RE0: f64 = 6_356_766.0;
const MM0: f64 = 28.9644;
const PP0: f64 = 101_325.0;
const TT0: f64 = 288.15;
const BETA: f64 = 1.458e-6;
const SUTH: f64 = 110.4;
const GAM: f64 = 1.40;
const HB_KM: [f64; 8] = [0.0, 11.0, 20.0, 32.0, 47.0, 51.0, 71.0, 84.8520];
const LB_K_PER_KM: [f64; 7] = [-6.5, 0.0, 1.0, 2.8, 0.0, -2.8, -2.0];
/// Table 8, right-hand columns (Z in m, M/M0).
const TABLE8: [(f64, f64); 13] = [
    (80000.0, 1.000000),
    (80500.0, 0.999996),
    (81000.0, 0.999989),
    (81500.0, 0.999971),
    (82000.0, 0.999941),
    (82500.0, 0.999909),
    (83000.0, 0.999870),
    (83500.0, 0.999829),
    (84000.0, 0.999786),
    (84500.0, 0.999741),
    (85000.0, 0.999694),
    (85500.0, 0.999641),
    (86000.0, 0.999579),
];

#[derive(Debug, Clone, Copy)]
struct Ref {
    h: f64,
    tm: f64,
    t: f64,
    p: f64,
    rho: f64,
    cs: f64,
    mu: f64,
}

fn hb(b: usize) -> f64 {
    HB_KM[b] * 1000.0
}
fn lb(b: usize) -> f64 {
    LB_K_PER_KM[b] / 1000.0
}
fn geopot(z: f64) -> f64 {
    RE0 * z / (RE0 + z) // eq. 18, Γ = 1
}
fn geom(h: f64) -> f64 {
    RE0 * h / (RE0 - h) // eq. 19
}
fn layer_of(h: f64) -> usize {
    let mut b = 0;
    for k in 1..7 {
        if h >= hb(k) {
            b = k;
        }
    }
    b
}
fn tm_of(h: f64) -> f64 {
    let mut tmb = TT0;
    let b = layer_of(h);
    for k in 0..b {
        tmb += lb(k) * (hb(k + 1) - hb(k));
    }
    tmb + lb(b) * (h - hb(b))
}
/// Table 8 ratio, linear in Z between nodes (the standard tabulates nodes only; the interpolation
/// rule is a modelling choice and is checked here only through nodes and monotonicity).
fn mm0_of(z: f64) -> f64 {
    if z <= TABLE8[0].0 {
        return 1.0;
    }
    for w in TABLE8.windows(2) {
        if z <= w[1].0 {
            let f = (z - w[0].0) / (w[1].0 - w[0].0);
            return w[0].1 * (1.0 - f) + w[1].1 * f;
        }
    }
    TABLE8[12].1
}
fn finish(z: f64, h: f64, tm: f64, p: f64) -> Ref {
    let t = tm * mm0_of(z); // eq. 22
    Ref {
        h,
        tm,
        t,
        p,
        rho: p * MM0 / (R_STAR * tm),         // eq. 42
        cs: (GAM * R_STAR * tm / MM0).sqrt(), // eq. 50
        mu: BETA * t * t.sqrt() / (t + SUTH), // eq. 51
    }
}

/// Closed-form reference (eqs. 33a/33b with recursive base pressures).
fn reference_closed_form(z: f64) -> Ref {
    let h = geopot(z);
    let k = G0P * MM0 / R_STAR;
    let b = layer_of(h);
    let mut p = PP0;
    let mut tmb = TT0;
    let step = |p: f64, tmb: f64, l: f64, dh: f64| {
        if l == 0.0 {
            p * (-k * dh / tmb).exp()
        } else {
            p * (tmb / (tmb + l * dh)).powf(k / l)
        }
    };
    for j in 0..b {
        let dh = hb(j + 1) - hb(j);
        p = step(p, tmb, lb(j), dh);
        tmb += lb(j) * dh;
    }
    p = step(p, tmb, lb(b), h - hb(b));
    finish(z, h, tm_of(h), p)
}

/// Quadrature reference: ln P(H) = ln P0 − (g0'M0/R*) ∫₀^H dH'/TM(H') (hydrostatic equation with
/// the perfect-gas law, eqs. 1, 5, 16, 22 — not the integrated eqs. 33a/b).
fn reference_quadrature(z: f64) -> Ref {
    // 16-point Gauss–Legendre nodes/weights on [-1, 1] (Abramowitz & Stegun Table 25.4).
    const X: [f64; 8] = [
        0.095_012_509_837_637_44,
        0.281_603_550_779_258_9,
        0.458_016_777_657_227_4,
        0.617_876_244_402_643_7,
        0.755_404_408_355_003,
        0.865_631_202_387_831_7,
        0.944_575_023_073_232_6,
        0.989_400_934_991_649_9,
    ];
    const W: [f64; 8] = [
        0.189_450_610_455_068_5,
        0.182_603_415_044_923_6,
        0.169_156_519_395_002_5,
        0.149_595_988_816_576_7,
        0.124_628_971_255_533_9,
        0.095_158_511_682_492_8,
        0.062_253_523_938_647_9,
        0.027_152_459_411_754_1,
    ];
    let h = geopot(z);
    let integrate = |a: f64, b: f64| -> f64 {
        let (c, r) = (0.5 * (a + b), 0.5 * (b - a));
        let mut s = 0.0;
        for i in 0..8 {
            s += W[i] * (1.0 / tm_of(c - r * X[i]) + 1.0 / tm_of(c + r * X[i]));
        }
        s * r
    };
    // Split at layer boundaries so the integrand is smooth on each segment.
    let mut cuts = vec![0.0];
    for k in 1..7 {
        if hb(k) > 0.0 && hb(k) < h {
            cuts.push(hb(k));
        }
    }
    cuts.push(h);
    let mut integral = 0.0;
    for w in cuts.windows(2) {
        integral += integrate(w[0], w[1]);
    }
    let p = PP0 * (-(G0P * MM0 / R_STAR) * integral).exp();
    finish(z, h, tm_of(h), p)
}

fn rel(a: f64, b: f64) -> f64 {
    ((a - b) / b).abs()
}

/// SplitMix64 — deterministic, dependency-free altitude sampling for the sweep.
struct SplitMix(u64);
impl SplitMix {
    fn next_f64(&mut self) -> f64 {
        self.0 = self.0.wrapping_add(0x9E37_79B9_7F4A_7C15);
        let mut z = self.0;
        z = (z ^ (z >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
        z = (z ^ (z >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
        z ^= z >> 31;
        (z >> 11) as f64 / (1u64 << 53) as f64
    }
}

fn sweep_altitudes() -> Vec<f64> {
    let mut zs = vec![];
    let mut rng = SplitMix(0x0A7E_2026_1210);
    for _ in 0..200 {
        zs.push(-5000.0 + 91_000.0 * rng.next_f64());
    }
    // layer boundaries (geometric) ± 1 mm and exactly
    for b in 1..8 {
        let zb = geom(hb(b));
        for d in [-1e-3, 0.0, 1e-3] {
            let z = zb + d;
            if z <= 86_000.0 {
                zs.push(z);
            }
        }
    }
    // negative altitudes and the 80–86 km region, dense
    for k in 0..=50 {
        zs.push(-5000.0 + 100.0 * k as f64);
    }
    for k in 0..=60 {
        zs.push(80_000.0 + 100.0 * k as f64);
    }
    zs.extend([-5000.0, 0.0, 86_000.0]);
    zs
}

#[test]
fn sweep_matches_independent_closed_form_and_quadrature() {
    // Tolerances (fixed before running):
    // * closed form vs crate — same equations, different code and evaluation order. Relative
    //   round-off: pow/exp with exponents g0'M0/(R*L) ≤ 34.2/2.0 (|ln(ratio)|·k ≤ 12) amplifies a
    //   few-ulp error in the ratio to ≲ 1e-14; seven recursion steps → 1e-12 rel. is ≥ 10× margin.
    //   T and TM: sums of ≤ 8 terms of magnitude ≤ 300 K → 1e-10 K.
    // * quadrature vs crate — 16-pt Gauss–Legendre on 1/(a + bH) per layer: truncation error
    //   ∝ (|b|ΔH/(2a))^{32} ≤ 0.13^{32} ≈ 1e-28; round-off in the ∫ (≤ 0.35 m'/K · H/r scaled)
    //   gives ≲ 1e-13 in ln P → 1e-11 relative on P (ln P0/P ≤ 17 at 86 km).
    let zs = sweep_altitudes();
    assert!(zs.len() >= 200);
    let mut worst = [0.0f64; 6];
    for &z in &zs {
        let s = us1976(z).unwrap_or_else(|e| panic!("z={z}: {e}"));
        let c = reference_closed_form(z);
        let q = reference_quadrature(z);
        assert!(
            (s.h_geopotential - c.h).abs() <= 1e-9 * c.h.abs().max(1.0),
            "H z={z}"
        );
        assert!(
            (s.molecular_scale_temperature - c.tm).abs() < 1e-10,
            "TM z={z}"
        );
        assert!(
            (s.temperature - c.t).abs() < 1e-10,
            "T z={z}: {} vs {}",
            s.temperature,
            c.t
        );
        assert!(
            rel(s.pressure, c.p) < 1e-12,
            "P z={z}: {} vs {}",
            s.pressure,
            c.p
        );
        assert!(
            rel(s.pressure, q.p) < 1e-11,
            "P(quad) z={z}: {} vs {}",
            s.pressure,
            q.p
        );
        assert!(rel(s.density, c.rho) < 1e-12, "rho z={z}");
        assert!(rel(s.speed_of_sound, c.cs) < 1e-13, "Cs z={z}");
        assert!(rel(s.dynamic_viscosity, c.mu) < 1e-13, "mu z={z}");
        assert!(rel(s.kinematic_viscosity, c.mu / c.rho) < 1e-12, "nu z={z}");
        worst[0] = worst[0].max(rel(s.pressure, c.p));
        worst[1] = worst[1].max(rel(s.pressure, q.p));
        worst[2] = worst[2].max((s.temperature - c.t).abs());
        worst[3] = worst[3].max(rel(s.density, c.rho));
        worst[4] = worst[4].max(rel(s.speed_of_sound, c.cs));
        worst[5] = worst[5].max(rel(s.dynamic_viscosity, c.mu));
    }
    println!(
        "n={} max rel P(closed)={:.2e} P(quad)={:.2e} |dT|={:.2e} K rho={:.2e} Cs={:.2e} mu={:.2e}",
        zs.len(),
        worst[0],
        worst[1],
        worst[2],
        worst[3],
        worst[4],
        worst[5]
    );
}

#[test]
fn layer_boundaries_continuity_and_one_sided_derivatives() {
    // At each boundary Zb (b = 1..6, and Z7 = 86 km from below):
    // * values: |X(Zb+δ) − X(Zb−δ)| ≤ |X'|max·2δ, δ = 1 mm. |dT/dZ| ≤ 6.5e-3 K/m;
    //   |dlnP/dZ| = gM/(R*T) ≤ 9.81·28.96/(8314·180) = 1.9e-4 /m; same bound +|dlnT/dZ| for ρ.
    //   Tolerance: 2δ·bound·1.01 + 4 ulp.
    // * dT/dZ one-sided (FD over [Zb−1, Zb−δ] and [Zb+δ, Zb+1]) must equal LM,below·dH/dZ and
    //   LM,above·dH/dZ (TM is linear in H; H(Z) curvature 2/r0 → relative error ≤ 1 m·2/r0 ≈ 3e-7;
    //   FD round-off ≤ 2·300·eps/1 m ≈ 1.3e-13 K/m). Tolerance 1e-8 K/m.
    // * dP/dZ is continuous (= −ρg, ρ and g continuous): each one-sided FD must equal −ρg at the
    //   segment midpoint. FD (central about the midpoint) truncation ≈ (h/Hs)²/24 ≤ 1.4e-9 rel. for
    //   Hs ≥ 5.4 km; round-off ≤ 2·eps·P/(h·|P'|) ≤ 1e-11. Tolerance 1e-8 relative.
    // * dlnρ/dZ jumps by −ΔL·(dH/dZ)/T (expected: TM kink, P smooth). The two one-sided FDs are
    //   1 m apart, so the smooth part contributes ≤ 1 m·|d²lnρ/dZ²| ≤ 1/Hs² ≈ 3.4e-8 /m.
    //   Tolerance 1e-7 /m.
    let delta = 1e-3;
    for b in 1..=7 {
        let zb = geom(hb(b));
        let lo = us1976(zb - delta).unwrap();
        let hi = us1976(zb + delta).unwrap();
        let eps = f64::EPSILON;
        if b == 7 {
            // Z(H7) = 85 999.94 m lies inside the domain; the crate continues layer 6 up to 86 km
            // (documented). Only value continuity is checked (Zb + 1 m is out of domain), with the
            // same bounds as below plus the M/M0 slope (≤ 1.3e-7 /m · 187 K).
            let tol_t = 2.0 * delta * (2.0e-3 + 1.3e-7 * 187.0) * 1.01 + 4.0 * eps * 300.0;
            assert!(
                (hi.temperature - lo.temperature).abs() <= tol_t,
                "T jump at Z(H7)"
            );
            assert!(rel(hi.pressure, lo.pressure) <= 2.0 * delta * 1.9e-4 * 1.01 + 4.0 * eps);
            continue;
        }
        let tol_t = 2.0 * delta * 6.5e-3 * 1.01 + 4.0 * eps * 300.0;
        assert!(
            (hi.temperature - lo.temperature).abs() <= tol_t,
            "T jump at b={b}"
        );
        assert!(
            rel(hi.pressure, lo.pressure) <= 2.0 * delta * 1.9e-4 * 1.01 + 4.0 * eps,
            "P jump b={b}"
        );
        assert!(
            rel(hi.density, lo.density)
                <= 2.0 * delta * (1.9e-4 + 6.5e-3 / 180.0) * 1.01 + 4.0 * eps,
            "rho jump b={b}"
        );
        let h = 1.0;
        let a_lo = us1976(zb - h).unwrap();
        let a_hi = us1976(zb + h).unwrap();
        let dhdz = (RE0 / (RE0 + zb)).powi(2);
        let dt_lo = (lo.temperature - a_lo.temperature) / (h - delta);
        let dt_hi = (a_hi.temperature - hi.temperature) / (h - delta);
        assert!(
            (dt_lo - lb(b - 1) * dhdz).abs() < 1e-8,
            "dT/dZ below b={b}: {dt_lo}"
        );
        assert!(
            (dt_hi - lb(b) * dhdz).abs() < 1e-8,
            "dT/dZ above b={b}: {dt_hi}"
        );
        for (za, zc, pa, pc) in [
            (zb - h, zb - delta, a_lo.pressure, lo.pressure),
            (zb + delta, zb + h, hi.pressure, a_hi.pressure),
        ] {
            let zm = 0.5 * (za + zc);
            let m = us1976(zm).unwrap();
            let g = G0P * (RE0 / (RE0 + zm)).powi(2); // eq. 17
            let fd = (pc - pa) / (zc - za);
            assert!(
                rel(fd, -m.density * g) < 1e-8,
                "dP/dZ at b={b}, zm={zm}: {fd} vs {}",
                -m.density * g
            );
        }
        let dlr_lo = (lo.density.ln() - a_lo.density.ln()) / (h - delta);
        let dlr_hi = (a_hi.density.ln() - hi.density.ln()) / (h - delta);
        let expected_jump = -(lb(b) - lb(b - 1)) * dhdz / lo.temperature;
        assert!(
            ((dlr_hi - dlr_lo) - expected_jump).abs() < 1e-7,
            "dlnrho/dZ jump at b={b}: {} vs {expected_jump}",
            dlr_hi - dlr_lo
        );
    }
}

#[test]
fn molecular_weight_region_80_to_86_km() {
    // Table 8 nodes (reviewer's reading) reproduced to 1e-15; ratio monotonically non-increasing
    // and continuous on [80, 86] km (checked at 1 m spacing: max step ≤ max node slope·1 m + 1e-15).
    for &(z, r) in &TABLE8 {
        assert!(
            (isa::molecular_weight_ratio(z).unwrap() - r).abs() < 1e-15,
            "node {z}"
        );
    }
    let max_slope = TABLE8
        .windows(2)
        .map(|w| (w[0].1 - w[1].1) / 500.0)
        .fold(0.0f64, f64::max);
    let mut prev = isa::molecular_weight_ratio(79_990.0).unwrap();
    assert_eq!(prev, 1.0);
    let mut z = 79_991.0;
    while z <= 86_000.0 {
        let r = isa::molecular_weight_ratio(z).unwrap();
        assert!(r <= prev + 1e-16, "non-monotone at {z}");
        assert!(prev - r <= max_slope * 1.0 + 1e-15, "jump at {z}");
        prev = r;
        z += 1.0;
    }
    // Consistency of state fields: M = M0·M/M0, TM = T·M0/M (eq. 22), ρ and Cs independent of M/M0.
    for &(z, r) in &TABLE8 {
        let s = us1976(z).unwrap();
        assert!(rel(s.molecular_weight, MM0 * r) < 1e-15);
        assert!(rel(s.temperature, s.molecular_scale_temperature * r) < 1e-15);
        assert!(
            rel(
                s.density,
                s.pressure * MM0 / (R_STAR * s.molecular_scale_temperature)
            ) < 1e-14
        );
        assert!(
            rel(
                s.density,
                s.pressure * s.molecular_weight / (R_STAR * s.temperature)
            ) < 1e-14
        );
    }
}

// ---------------- printed table values ----------------

/// Value and printed unit-in-last-place of a number written as in the table (mantissa digits
/// define the ulp; exponent from the block's first row).
fn printed(s: &str) -> (f64, f64) {
    let (mant, exp) = match s.split_once('e') {
        Some((m, e)) => (m, e.parse::<i32>().unwrap()),
        None => (s, 0),
    };
    let decimals = mant.split_once('.').map_or(0, |(_, d)| d.len()) as i32;
    (s.parse().unwrap(), 10f64.powi(exp - decimals))
}

/// (Z m, T K, TM K, P mb, ρ kg/m³, pdf index) — Table I, "Geometric Altitude, Metric Units".
const TABLE_I: [(f64, &str, &str, &str, &str, u32); 31] = [
    (-2050.0, "301.479", "301.479", "1.2850e3", "1.4850e0", 65),
    (-1800.0, "299.853", "299.853", "1.2490e3", "1.4512e0", 65),
    (550.0, "284.575", "284.575", "9.4890e2", "1.1616e0", 67),
    (1650.0, "277.428", "277.428", "8.3015e2", "1.0424e0", 67),
    (2500.0, "271.906", "271.906", "7.4691e2", "9.5695e-1", 67),
    (3450.0, "265.737", "265.737", "6.6204e2", "8.6791e-1", 69),
    (7550.0, "239.133", "239.133", "3.8027e2", "5.5399e-1", 71),
    (7700.0, "238.161", "238.161", "3.7221e2", "5.4446e-1", 71),
    (9550.0, "226.168", "226.168", "2.8370e2", "4.3699e-1", 71),
    (10400.0, "220.660", "220.660", "2.4922e2", "3.9346e-1", 71),
    (10800.0, "218.069", "218.069", "2.3422e2", "3.7417e-1", 71),
    (16000.0, "216.650", "216.650", "1.0352e2", "1.6647e-1", 73),
    (21600.0, "218.177", "218.177", "4.3070e1", "6.8771e-2", 75),
    (25000.0, "221.552", "221.552", "2.5492e1", "4.0084e-2", 75),
    (26800.0, "223.337", "223.337", "1.9378e1", "3.0227e-2", 75),
    (27100.0, "223.635", "223.635", "1.8517e1", "2.8845e-2", 77),
    (28500.0, "225.023", "225.023", "1.4989e1", "2.3206e-2", 77),
    (30500.0, "227.004", "227.004", "1.1109e1", "1.7049e-2", 77),
    (37200.0, "242.604", "242.604", "4.2134e0", "6.0503e-3", 77),
    (37800.0, "244.264", "244.264", "3.8769e0", "5.5293e-3", 77),
    (39400.0, "248.690", "248.690", "3.1141e0", "4.3623e-3", 79),
    (39800.0, "249.797", "249.797", "2.9499e0", "4.1141e-3", 79),
    (43800.0, "260.851", "260.851", "1.7392e0", "2.3228e-3", 79),
    (64000.0, "236.036", "236.036", "1.2605e-1", "1.8605e-4", 81),
    (75000.0, "208.399", "208.399", "2.3881e-2", "3.9921e-5", 81),
    (79000.0, "200.590", "200.590", "1.2437e-2", "2.1600e-5", 81),
    (80500.0, "197.663", "197.663", "9.6761e-3", "1.7054e-5", 81),
    (81000.0, "196.688", "196.688", "8.8923e-3", "1.5750e-5", 81),
    (82000.0, "194.739", "194.739", "7.5009e-3", "1.3418e-5", 81),
    (83500.0, "191.815", "191.815", "5.7930e-3", "1.0521e-5", 81),
    (86000.0, "186.87", "186.95", "3.7338e-3", "6.958e-6", 82),
];

/// (Z m, Cs m/s, μ Pa·s, ν m²/s, pdf index) — Table III, "Geometric Altitude, Metric Units".
const TABLE_III: [(f64, &str, &str, &str, u32); 5] = [
    (-1800.0, "347.14", "1.8453e-5", "1.2716e-5", 113),
    (3450.0, "326.79", "1.6792e-5", "1.9347e-5", 117),
    (27100.0, "299.79", "1.4597e-5", "5.0606e-4", 125),
    (64000.0, "307.99", "1.5262e-5", "8.2029e-2", 129),
    (83500.0, "277.64", "1.2816e-5", "1.2182e0", 129),
];

fn sutherland(t: f64) -> f64 {
    BETA * t.powf(1.5) / (t + SUTH)
}

#[test]
fn reviewer_read_table_values() {
    // Tolerance (fixed before running): 1 printed ulp = 0.5 ulp for the table's own rounding plus
    // 0.5 ulp allowance for the unknown arithmetic of the 1976 program.
    // 80–86 km: per §1.2.4 (p. 9) the main tables were computed WITHOUT M/M0, so printed T equals
    // printed TM there; the crate's T must equal printed T × (M/M0, Table 8) within 1 ulp plus the
    // Table 8 rounding (0.5e-6 · T). TM, P, ρ, Cs are unaffected (eqs. 33, 42, 50 use TM). The
    // 86 km row belongs to the upper-atmosphere table and already contains the correction.
    let mut worst_ulps = 0.0f64;
    for &(z, t_s, tm_s, p_s, rho_s, idx) in &TABLE_I {
        let s: AtmosphereState = us1976(z).unwrap();
        let (t, ut) = printed(t_s);
        let (tm, utm) = printed(tm_s);
        let (p_mb, up) = printed(p_s);
        let (rho, urho) = printed(rho_s);
        let r = mm0_of(z);
        let t_expected = if (80_000.0..86_000.0).contains(&z) {
            t * r
        } else {
            t
        };
        let t_tol = ut
            + if (80_000.0..86_000.0).contains(&z) {
                0.5e-6 * t
            } else {
                0.0
            };
        let checks = [
            ("T", s.temperature, t_expected, t_tol, ut),
            ("TM", s.molecular_scale_temperature, tm, utm, utm),
            ("P", s.pressure / 100.0, p_mb, up, up),
            ("rho", s.density, rho, urho, urho),
        ];
        for (name, ours, theirs, tol, ulp) in checks {
            let d = (ours - theirs).abs();
            worst_ulps = worst_ulps.max(d / ulp);
            if d / ulp > 0.5 {
                println!(
                    "  > 0.5 ulp: Table I Z={z} {name}: ours {ours:.6e} printed {theirs:.6e} ({:.3} ulp)",
                    d / ulp
                );
            }
            assert!(
                d <= tol,
                "Table I idx {idx} Z={z} {name}: ours {ours} printed {theirs} ({:.2} ulp)",
                d / ulp
            );
        }
    }
    for &(z, cs_s, mu_s, nu_s, idx) in &TABLE_III {
        let s = us1976(z).unwrap();
        let (cs, ucs) = printed(cs_s);
        let (mut mu, umu) = printed(mu_s);
        let (mut nu, unu) = printed(nu_s);
        if (80_000.0..86_000.0).contains(&z) {
            // §1.2.4: tabulated μ, ν "must be recalculated" with corrected T. Correct the printed
            // values by the Sutherland ratio at T_tab·M/M0 vs T_tab, using the reviewer-read Table I
            // T at the same altitude (ρ is unaffected by M/M0). First confirm the printed μ is the
            // uncorrected one (within 1 ulp of Sutherland(T_tab)).
            let t_tab = TABLE_I
                .iter()
                .find(|r| (r.0 - z).abs() < 0.5)
                .map(|r| printed(r.1).0)
                .unwrap();
            assert!(
                (sutherland(t_tab) - mu).abs() <= umu,
                "printed mu at {z} is not Sutherland(T_tab)"
            );
            let f = sutherland(t_tab * mm0_of(z)) / sutherland(t_tab);
            mu *= f;
            nu *= f;
        }
        for (name, ours, theirs, ulp) in [
            ("Cs", s.speed_of_sound, cs, ucs),
            ("mu", s.dynamic_viscosity, mu, umu),
            ("nu", s.kinematic_viscosity, nu, unu),
        ] {
            let d = (ours - theirs).abs();
            worst_ulps = worst_ulps.max(d / ulp);
            if d / ulp > 0.5 {
                println!(
                    "  > 0.5 ulp: Table III Z={z} {name}: ours {ours:.6e} printed {theirs:.6e} ({:.3} ulp)",
                    d / ulp
                );
            }
            assert!(
                d <= ulp,
                "Table III idx {idx} Z={z} {name}: ours {ours} printed {theirs} ({:.2} ulp)",
                d / ulp
            );
        }
    }
    println!("worst deviation from reviewer-read table values: {worst_ulps:.3} printed ulp");
}

#[test]
fn reviewer_readings_agree_with_committed_csv_where_overlapping() {
    // The committed CSV is NOT used as a reference above; this only reports whether the two
    // independent transcriptions agree on the rows both contain (exact numeric equality).
    let csv = std::fs::read_to_string(concat!(
        env!("CARGO_MANIFEST_DIR"),
        "/../../validation/reference/us1976_table.csv"
    ))
    .unwrap();
    let mut overlaps = 0;
    for line in csv.lines().filter(|l| l.starts_with("I,")) {
        let f: Vec<&str> = line.split(',').collect();
        let z: f64 = f[1].parse().unwrap();
        if let Some(r) = TABLE_I.iter().find(|r| (r.0 - z).abs() < 0.5) {
            overlaps += 1;
            let ours = [r.1, r.3, r.4].map(|s| s.parse::<f64>().unwrap());
            let theirs = [f[3], f[4], f[5]].map(|s| s.parse::<f64>().unwrap());
            assert_eq!(ours, theirs, "CSV disagrees with reviewer reading at Z={z}");
        }
    }
    println!("rows in both transcriptions: {overlaps}");
    assert!(overlaps >= 3);
}

#[test]
fn adversarial_altitude_inputs() {
    for z in [f64::NAN, f64::INFINITY, f64::NEG_INFINITY] {
        assert!(matches!(us1976(z), Err(AtmosError::InvalidInput(_))), "{z}");
        assert!(isa::molecular_weight_ratio(z).is_err());
        assert!(isa::geopotential_from_geometric(z).is_err());
        assert!(isa::geometric_from_geopotential(z).is_err());
    }
    for z in [
        -5_000.000_001,
        86_000.000_001,
        -1e300,
        1e300,
        f64::MAX,
        f64::MIN,
    ] {
        assert!(matches!(us1976(z), Err(AtmosError::OutOfDomain(_))), "{z}");
    }
    // Signed zero, subnormals and the exact domain ends are valid and finite.
    for z in [-0.0, 5e-324, -5e-324, -5000.0, 86_000.0] {
        let s = us1976(z).unwrap();
        for v in [
            s.temperature,
            s.pressure,
            s.density,
            s.speed_of_sound,
            s.dynamic_viscosity,
            s.kinematic_viscosity,
        ] {
            assert!(v.is_finite() && v > 0.0, "{z}: {s:?}");
        }
    }
    assert_eq!(us1976(-0.0).unwrap().pressure, PP0);
}
