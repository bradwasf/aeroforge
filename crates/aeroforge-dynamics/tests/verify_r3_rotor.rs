//! Round-3 re-check (third independent verifier) of the rotor changes in 129986c: R2
//! (forward-flight inflow), R1 (blade-stall flag), R3 (positive-thrust condition).
//! validation/reports/dynamics-verification.md §12.
//!
//! INDEPENDENCE. Nothing here uses `verify_ref` (whose forward-flight part was written by the
//! implementer) or the crate's solver internals. The own reference below is written from the
//! primary source, W. Johnson, NASA/TM-2005-213477 (NTRS 20060024029), read by this verifier:
//! * p. 3: Glauert's relation `v = v_h²/√(V_x² + (V_z + v)²)`; the rigid-rotor T&θ relation
//!   `3/2(B² − r_c²)λ = −6C_T/(σa) + θ75(B³ − r_c³)(1 + 3/2 μ²)` ("no stall and constant
//!   lift-curve slope");
//! * p. 2: axial momentum branches (normal working, windmill brake for V_z < −2v_h);
//! * p. 14: baseline `V_z + v = V_z(aV_z² − b + cV_x²)` for `1.5V_x² + (2V_z + 3)² < 1`,
//!   a = √5/6 = 0.373, b = (4√5 − 3)/6 = 0.991, c = 0.598 (matched at V_x = 1, V_z = −1.5);
//!   "small jumps at the transitions from this curve to momentum theory for V_x > 0";
//! * Table 4: V_xM = 0.95.
//!
//! Own algorithms (different from the crate's Newton-on-turning-points + safeguarded Newton +
//! regula falsi on λ_h, and from the implementer's quartic critical points + bisection on C_T):
//! * momentum roots: turning points of x(u) = u − 1/√(y² + u²) by golden-section search, roots
//!   by plain bisection to adjacent floats; cross-checked against a brute-force dense scan of
//!   all roots (test `a3a`);
//! * outer solve: the consistency residual H(λ) = λ_h(λ)·G(λ_c/λ_h, μ/λ_h) − λ with
//!   λ_h(λ) = √(C_T(λ)/2), C_T(λ) = (σa/2)(θe − λ/2), scanned on (λ_c, 2θe) for **all** sign
//!   changes, each refined by bisection and classified as a root or a jump of the law.
//!
//! EXPECTATIONS AND TOLERANCES: copied from §12.1 of the report (written before the first run).
//! * R3-A1 a, b to 1e-15; own c rounds to 0.598 (|Δ| ≤ 5e-4); crate constants 0.598 and 0.95.
//! * R3-A2 untwisted: crate (C_T, λ) satisfies Johnson's rigid-rotor T&θ with B = 1, r_c = 0 to
//!   1e-12; twisted: differs from the θ75 form by exactly σa·θ_tw·μ²/16 (to 1e-12); closed form =
//!   own exact (r, ψ) quadrature to 1e-13.
//! * R3-A3 crate vs own reference: |ΔT|/T ≤ 1e-9 where own reference has exactly one root and
//!   the crate reports no `root_on_law_jump`; every regime visited.
//! * R3-A4 every sample with more than one own root or a sign change across a law jump is
//!   flagged `invalid`.
//! * R3-A5 continuity: solver switch 3μ² = λ_c² and μ = mu_max: |ΔT|/T ≤ 1e-9; μ → 0: ≤ 1e-6 at
//!   μ = 1e-9 and decreasing over μ = 1e-3 … 1e-9 (also exactly at x = −1, −2); V_c sweeps:
//!   relative change ≤ 1e-3 per 1e-5·v_h step except at ellipse edges, all inside the flagged
//!   range.
//! * R3-A6 own max |ΔG| on the ellipse edge vs the implementer's 0.0625 at (−1.94, 0.40): 1e-3.
//! * R3-A7 windmill / normal branches exist at the left / right ellipse edges.
//! * R3-A8 quadcopter: hover = own to 1e-12; forward flight with disk tilt: = own to 1e-9;
//!   flagged iff μ > 0.1 or stall; descent flagged from 0⁻ to x = −2; windmill unflagged unless
//!   stall. Monotone translational lift asserted at tilt 0° and 5° for μ ≤ 0.1 (clarified before
//!   the first run, §12.8).
//! * R3-B2/B3 stall: `cl_mean`, `alpha_75` = own formulas; flag = (c̄_l > cl_max) ∨ (a|α75| >
//!   cl_max) outside a 1e-9 band; the flag switches where own loading crosses cl_max (1e-9 in θ0).
//! * R3-C1 λ_i > 0 on the whole law (grid); R3-C2 margin ≤ 0 ⇔ thrust 0 and flagged;
//!   R3-C3 C_T ≤ (σa/2)·margin.
use aeroforge_core::Vec3;
use aeroforge_dynamics::rotor::{
    DEFAULT_CL_MAX, InflowRegime, Param, RotationSense, RotorElement, RotorSpec, RotorState,
    VRS_BASELINE_C, VRS_EDGEWISE_LIMIT, inflow_ratio, vrs_baseline_coefficients,
};
use std::f64::consts::PI;

const RHO: f64 = 1.225;

// ---------------------------------------------------------------------------------------------
// Rotors
// ---------------------------------------------------------------------------------------------

#[derive(Clone, Copy, Debug)]
struct Geo {
    radius: f64,
    blades: u32,
    chord: f64,
    a: f64,
    twist: f64,
    omega: f64,
}

/// Academic quad rotor (tests/data/academic_quad.json): R 0.12 m, 2 blades, c 0.02 m, a 5.7.
const QUAD: Geo = Geo {
    radius: 0.12,
    blades: 2,
    chord: 0.02,
    a: 5.7,
    twist: 0.0,
    omega: 600.0,
};
/// Same, with −0.2 rad linear twist (propeller-like).
const QUAD_TW: Geo = Geo {
    twist: -0.2,
    ..QUAD
};
/// Helicopter-size rotor used by the earlier verifiers.
const HELI: Geo = Geo {
    radius: 5.0,
    blades: 4,
    chord: 0.3,
    a: 5.73,
    twist: -0.14,
    omega: 30.0,
};

impl Geo {
    fn sigma(&self) -> f64 {
        self.blades as f64 * self.chord / (PI * self.radius)
    }
    fn vt(&self) -> f64 {
        self.omega * self.radius
    }
    fn te(&self, th0: f64, mu: f64) -> f64 {
        th0 / 3.0 * (1.0 + 1.5 * mu * mu) + self.twist / 4.0 * (1.0 + mu * mu)
    }
}

fn spec(g: Geo, th0: f64, cl_max: Option<f64>, mu_max: f64) -> RotorSpec {
    RotorSpec {
        id: "r3".into(),
        hub_struct: [0.0; 3],
        axis_struct: [0.0, 0.0, 1.0],
        rotation: RotationSense::RightHanded,
        radius: g.radius,
        blades: g.blades,
        chord: g.chord,
        lift_slope: g.a,
        cd0: 0.01,
        kappa: 1.15,
        twist: g.twist,
        collective: Param::Value(th0),
        omega: Param::Value(g.omega),
        polar_inertia: 0.0,
        mu_max,
        cl_max,
    }
}

fn rotor(g: Geo, th0: f64) -> RotorElement {
    RotorElement::new(
        &spec(g, th0, None, 0.1),
        &|_| unreachable!(),
        &Vec3::zeros(),
    )
    .unwrap()
}

fn op(r: &RotorElement, g: Geo, th0: f64, lc: f64, mu: f64) -> RotorState {
    r.operating_point(RHO, g.omega, th0, lc * g.vt(), mu * g.vt())
}

// ---------------------------------------------------------------------------------------------
// Own reference: Johnson's law and the BET + inflow consistency solve
// ---------------------------------------------------------------------------------------------

fn coef_a() -> f64 {
    5f64.sqrt() / 6.0
}
fn coef_b() -> f64 {
    (4.0 * 5f64.sqrt() - 3.0) / 6.0
}
/// Printed value, Johnson p. 14.
const COEF_C: f64 = 0.598;
/// y*² = 2/(3√3): for y ≥ y* the momentum curve x(u) is monotone (own derivation: x'(u) = 0 ⇔
/// s^{2/3} − s² = y², s = −u, whose left side peaks at 2/(3√3)).
fn ystar2() -> f64 {
    2.0 / (3.0 * 3f64.sqrt())
}

fn x_of(u: f64, y: f64) -> f64 {
    u - 1.0 / (y * y + u * u).sqrt()
}

/// Golden-section search for an extremum of x(u) on [lo, hi] (max if `max`).
fn golden(lo: f64, hi: f64, y: f64, max: bool) -> f64 {
    let s = if max { 1.0 } else { -1.0 };
    let f = |u: f64| s * x_of(u, y);
    let gr = (5f64.sqrt() - 1.0) / 2.0;
    let (mut a, mut b) = (lo, hi);
    let mut c = b - gr * (b - a);
    let mut d = a + gr * (b - a);
    let (mut fc, mut fd) = (f(c), f(d));
    for _ in 0..200 {
        if (b - a).abs() <= 1e-15 * (1.0 + a.abs()) {
            break;
        }
        if fc > fd {
            b = d;
            d = c;
            fd = fc;
            c = b - gr * (b - a);
            fc = f(c);
        } else {
            a = c;
            c = d;
            fc = fd;
            d = a + gr * (b - a);
            fd = f(d);
        }
    }
    0.5 * (a + b)
}

/// Turning points (u_lo, u_up) of x(u) for 0 < y < y*: local max at u_lo < −3^{−3/4}, local min
/// at u_up ∈ (−3^{−3/4}, 0).
fn turning_points(y: f64) -> (f64, f64) {
    let sp = 3f64.powf(-0.75);
    (golden(-1.0, -sp, y, true), golden(-sp, 0.0, y, false))
}

/// Bisection to adjacent floats for an increasing-through-zero f on [lo, hi].
fn bisect(mut lo: f64, mut hi: f64, f: impl Fn(f64) -> f64) -> f64 {
    let flo = f(lo);
    assert!(flo <= 0.0 && f(hi) >= 0.0, "no bracket [{lo}, {hi}]");
    for _ in 0..2000 {
        let m = 0.5 * (lo + hi);
        if m <= lo || m >= hi {
            break;
        }
        if f(m) <= 0.0 {
            lo = m;
        } else {
            hi = m;
        }
    }
    0.5 * (lo + hi)
}

/// Momentum root on the branch connected to x → +∞ (`upper`) or x → −∞. Panics if the branch
/// does not exist at x (R3-A7).
fn mom_root(x: f64, y: f64, upper: bool) -> f64 {
    let f = |u: f64| u - x - 1.0 / (y * y + u * u).sqrt();
    // v = u − x ∈ (0, 1/y]
    let (mut lo, mut hi) = (x, x + 1.0 / y);
    if y * y < ystar2() {
        let (ulo, uup) = turning_points(y);
        if upper {
            lo = lo.max(uup);
        } else {
            hi = hi.min(ulo);
        }
    }
    if f(lo) > 0.0 {
        // the branch's lower bracket end is already beyond the root only if lo == x exactly
        // (f(x) = −1/√(y²+x²) < 0 always), so this means the turning-point bracket failed
        panic!("mom_root: no bracket at x {x}, y {y}, upper {upper}");
    }
    assert!(
        f(hi) >= 0.0,
        "branch does not exist: x {x}, y {y}, upper {upper}"
    );
    bisect(lo, hi, f)
}

/// All momentum roots by brute force: dense log-spaced scan of v = u − x ∈ (0, 1/y].
fn mom_roots_scan(x: f64, y: f64) -> Vec<f64> {
    let g = |v: f64| v - 1.0 / (y * y + (x + v) * (x + v)).sqrt();
    let vmax = 1.0 / y;
    let n = 40_000;
    let vmin = vmax * 1e-14;
    let pts: Vec<f64> = (0..=n)
        .map(|k| vmin * (vmax / vmin).powf(k as f64 / n as f64))
        .collect();
    let mut out = Vec::new();
    for w in pts.windows(2) {
        let (ga, gb) = (g(w[0]), g(w[1]));
        if ga == 0.0 {
            out.push(x + w[0]);
        } else if ga.signum() != gb.signum() && gb != 0.0 {
            let (mut l, mut h) = (w[0], w[1]);
            for _ in 0..2000 {
                let m = 0.5 * (l + h);
                if m <= l || m >= h {
                    break;
                }
                if g(m).signum() == ga.signum() {
                    l = m;
                } else {
                    h = m;
                }
            }
            out.push(x + 0.5 * (l + h));
        }
    }
    if g(vmax) == 0.0 {
        out.push(x + vmax);
    }
    out
}

/// Own inflow law G(x, y) = (V_c + v)/v_h (Johnson's baseline model with Glauert momentum).
fn own_g(x: f64, y: f64) -> f64 {
    let (a, b) = (coef_a(), coef_b());
    if y == 0.0 {
        return if x >= -1.0 {
            x / 2.0 + (x * x / 4.0 + 1.0).sqrt()
        } else if x > -2.0 {
            x * (a * x * x - b)
        } else {
            x / 2.0 - (x * x / 4.0 - 1.0).sqrt()
        };
    }
    if 1.5 * y * y + (2.0 * x + 3.0) * (2.0 * x + 3.0) < 1.0 {
        return x * (a * x * x - b + COEF_C * y * y);
    }
    mom_root(x, y, x > -1.5)
}

/// Brute-force version of `own_g` (scan of all momentum roots; largest/smallest by branch).
fn own_g_scan(x: f64, y: f64) -> (f64, usize) {
    let (a, b) = (coef_a(), coef_b());
    if 1.5 * y * y + (2.0 * x + 3.0) * (2.0 * x + 3.0) < 1.0 {
        return (x * (a * x * x - b + COEF_C * y * y), 0);
    }
    let r = mom_roots_scan(x, y);
    assert!(!r.is_empty(), "no root at {x}, {y}");
    let g = if x > -1.5 { r[r.len() - 1] } else { r[0] };
    (g, r.len())
}

/// Result of the own consistency solve.
#[derive(Debug, Clone, Default)]
struct OwnSol {
    /// Consistent λ values (roots of H).
    roots: Vec<f64>,
    /// Sign changes of H across a jump of the law (λ at the jump).
    jumps: Vec<f64>,
}

fn ct_of(sa: f64, te: f64, lam: f64) -> f64 {
    sa / 2.0 * (te - lam / 2.0)
}

fn h_res(sa: f64, te: f64, lc: f64, mu: f64, lam: f64) -> f64 {
    let ct = ct_of(sa, te, lam);
    let lh = (ct / 2.0).sqrt();
    lh * own_g(lc / lh, mu / lh) - lam
}

/// All consistent λ in (λ_c, 2θe) (requires θe − λ_c/2 > 0). H(λ_c⁺) > 0 > H(2θe⁻).
fn own_solve(sa: f64, te: f64, lc: f64, mu: f64, n: usize) -> OwnSol {
    let (lo, hi) = (lc, 2.0 * te);
    let mut sol = OwnSol::default();
    let lam_k = |k: usize| lo + (hi - lo) * k as f64 / n as f64;
    let mut prev = (lam_k(1), h_res(sa, te, lc, mu, lam_k(1)));
    assert!(prev.1 > 0.0, "H(λc+) must be > 0");
    for k in 2..n {
        let l = lam_k(k);
        let hv = h_res(sa, te, lc, mu, l);
        if hv.signum() != prev.1.signum() {
            let (mut a, mut b) = (prev.0, l);
            let sa_sign = prev.1.signum();
            for _ in 0..2000 {
                let m = 0.5 * (a + b);
                if m <= a || m >= b {
                    break;
                }
                if h_res(sa, te, lc, mu, m).is_sign_positive() == sa_sign.is_sign_positive() {
                    a = m;
                } else {
                    b = m;
                }
            }
            let (ha, hb) = (h_res(sa, te, lc, mu, a), h_res(sa, te, lc, mu, b));
            let lh = (ct_of(sa, te, a) / 2.0).sqrt();
            if (ha - hb).abs() > 1e-9 * (a.abs() + lh) {
                sol.jumps.push(0.5 * (a + b));
            } else {
                sol.roots.push(0.5 * (a + b));
            }
        }
        prev = (l, hv);
    }
    sol
}

// ---------------------------------------------------------------------------------------------
// R3-A1
// ---------------------------------------------------------------------------------------------

#[test]
fn r3_a1_source_coefficients() {
    let (a, b) = vrs_baseline_coefficients();
    assert!((a - coef_a()).abs() <= 1e-15 && (b - coef_b()).abs() <= 1e-15);
    assert!(((a * 1000.0).round() / 1000.0 - 0.373).abs() < 1e-12);
    assert!(((b * 1000.0).round() / 1000.0 - 0.991).abs() < 1e-12);
    // Glauert at V_x = 1, V_z = −1.5: v = 1/√(1 + (−1.5 + v)²), v ∈ (0, 1]; y = 1 > y*, unique
    let v = bisect(0.0, 1.0, |v| v - 1.0 / (1.0 + (v - 1.5) * (v - 1.5)).sqrt());
    let g = -1.5 + v;
    let c = (g / -1.5 - a * 2.25 + b) / 1.0;
    println!("R3-A1: a {a:.16}, b {b:.16}; own c = {c:.6} (printed 0.598); G(-1.5, 1) = {g:.6}");
    assert!((c - 0.598).abs() <= 5e-4);
    assert_eq!(VRS_BASELINE_C, 0.598);
    assert_eq!(VRS_EDGEWISE_LIMIT, 0.95);
}

// ---------------------------------------------------------------------------------------------
// R3-A2
// ---------------------------------------------------------------------------------------------

/// Own exact (r, ψ) quadrature of C_T/(σa/2) = ∫₀¹⟨θ(r)(r + μ sin ψ)² − λ(r + μ sin ψ)⟩dr:
/// 3-point Gauss–Legendre in r (exact to degree 5; the integrand is cubic) and the 16-point
/// trapezoid rule in ψ (exact for trigonometric polynomials of degree < 16; it is degree 2).
fn bet_quadrature(th0: f64, tw: f64, lam: f64, mu: f64) -> f64 {
    let gx = [-(0.6f64).sqrt(), 0.0, (0.6f64).sqrt()];
    let gw = [5.0 / 9.0, 8.0 / 9.0, 5.0 / 9.0];
    let mut s = 0.0;
    for (xi, wi) in gx.iter().zip(gw) {
        let r = 0.5 * (xi + 1.0);
        let th = th0 + r * tw;
        let mut avg = 0.0;
        for k in 0..16 {
            let ut = r + mu * (2.0 * PI * k as f64 / 16.0).sin();
            avg += th * ut * ut - lam * ut;
        }
        s += 0.5 * wi * avg / 16.0;
    }
    s
}

#[test]
fn r3_a2_bet_matches_johnson_rigid_rotor_t_theta() {
    let mut worst_j: f64 = 0.0;
    let mut worst_tw: f64 = 0.0;
    let mut worst_q: f64 = 0.0;
    for g in [QUAD, QUAD_TW, HELI] {
        let sa = g.sigma() * g.a;
        for &th0 in &[0.1, 0.2, 0.3] {
            let r = rotor(g, th0);
            for &mu in &[0.0, 0.02, 0.05, 0.1, 0.2, 0.3] {
                for k in 0..=12 {
                    let lc = 0.12 - 0.05 * k as f64;
                    let st = op(&r, g, th0, lc, mu);
                    if st.thrust == 0.0 {
                        continue;
                    }
                    let th75 = th0 + 0.75 * g.twist;
                    // Johnson p. 3, rigid rotor, B = 1, r_c = 0:
                    // 6C_T/(σa) = θ75(1 + 3/2 μ²) − 3/2 λ
                    let ct_j = sa / 6.0 * (th75 * (1.0 + 1.5 * mu * mu) - 1.5 * st.lambda);
                    let scale =
                        sa / 6.0 * (th75.abs() * (1.0 + 1.5 * mu * mu) + 1.5 * st.lambda.abs());
                    if g.twist == 0.0 {
                        let e = (st.ct - ct_j).abs() / scale;
                        worst_j = worst_j.max(e);
                        assert!(e <= 1e-12, "untwisted: {} vs Johnson {ct_j}", st.ct);
                    } else {
                        // own derivation: exact linear-twist BET minus the θ75 form
                        let d = st.ct - ct_j + sa * g.twist * mu * mu / 16.0;
                        let e = d.abs() / scale;
                        worst_tw = worst_tw.max(e);
                        assert!(e <= 1e-12, "twisted: residual {d}");
                    }
                    let q = sa / 2.0 * bet_quadrature(th0, g.twist, st.lambda, mu);
                    let eq = (st.ct - q).abs() / scale;
                    worst_q = worst_q.max(eq);
                    assert!(eq <= 1e-13, "quadrature {q} vs {}", st.ct);
                }
            }
        }
    }
    println!(
        "R3-A2: untwisted vs Johnson T&θ max {worst_j:.2e}; twisted vs θ75 form − σaθ_twμ²/16 \
         max {worst_tw:.2e}; vs own quadrature max {worst_q:.2e}"
    );
}

// ---------------------------------------------------------------------------------------------
// R3-A3 / R3-A4
// ---------------------------------------------------------------------------------------------

/// The fast `own_g` agrees with the brute-force scan (own reference self-check).
#[test]
fn r3_a3a_own_law_fast_equals_brute_force() {
    let mut worst: f64 = 0.0;
    let mut n = 0;
    let mut counts = [0usize; 4];
    for i in 0..=90 {
        let x = -6.0 + 0.1 * i as f64;
        for j in 1..=30 {
            let y = 0.05 * j as f64 - 0.049;
            let gf = own_g(x, y);
            let (gs, nr) = own_g_scan(x, y);
            counts[nr.min(3)] += 1;
            let e = (gf - gs).abs() / (1.0 + gs.abs());
            worst = worst.max(e);
            assert!(e <= 1e-12, "x {x} y {y}: fast {gf} scan {gs}");
            n += 1;
        }
    }
    println!(
        "R3-A3a: own fast law vs brute-force scan on {n} points: max {worst:.2e}; \
         [cubic, 1, 2, ≥3 momentum roots] = {counts:?}"
    );
    assert_eq!(
        counts[2], 0,
        "an even root count means the scan missed a root"
    );
}

#[test]
fn r3_a3_a4_operating_point_vs_own_reference() {
    let mut worst: f64 = 0.0;
    let mut n_cmp = 0;
    let mut n_multi = 0;
    let mut n_jump_own = 0;
    let mut n_jump_crate = 0;
    let mut n_jump_crate_unique = 0;
    let mut seen = [0usize; 4];
    let mut unflagged_multi = Vec::new();
    for (g, th0s) in [
        (QUAD, &[0.15, 0.25, 0.35][..]),
        (QUAD_TW, &[0.2, 0.35][..]),
        (HELI, &[0.08, 0.2][..]),
    ] {
        let sa = g.sigma() * g.a;
        for &th0 in th0s {
            let r = rotor(g, th0);
            for &mu in &[
                0.0, 1e-9, 0.005, 0.01, 0.02, 0.035, 0.05, 0.08, 0.1, 0.15, 0.2, 0.3,
            ] {
                let te = g.te(th0, mu);
                for k in 0..=52 {
                    let lc = 0.15 - 0.0125 * k as f64;
                    let st = op(&r, g, th0, lc, mu);
                    if te - lc / 2.0 <= 0.0 {
                        assert!(st.thrust == 0.0 && st.invalid);
                        continue;
                    }
                    let sol = own_solve(sa, te, lc, mu, 300);
                    n_jump_own += usize::from(!sol.jumps.is_empty());
                    let multi = sol.roots.len() + sol.jumps.len() > 1 || !sol.jumps.is_empty();
                    if st.root_on_law_jump {
                        n_jump_crate += 1;
                        assert!(st.invalid, "crate jump root must be flagged");
                        if sol.roots.len() == 1 && sol.jumps.is_empty() {
                            n_jump_crate_unique += 1;
                        }
                        continue;
                    }
                    if multi {
                        n_multi += 1;
                        if !st.invalid {
                            unflagged_multi.push((th0, mu, lc, sol.clone()));
                        }
                    }
                    if sol.roots.len() == 1 && sol.jumps.is_empty() {
                        let ct_ref = ct_of(sa, te, sol.roots[0]);
                        let e = (st.ct - ct_ref).abs() / ct_ref;
                        worst = worst.max(e);
                        assert!(
                            e <= 1e-9,
                            "{g:?} θ0 {th0} μ {mu} λc {lc}: C_T {} vs own {ct_ref} ({:?})",
                            st.ct,
                            st.regime
                        );
                        n_cmp += 1;
                        let i = match st.regime {
                            InflowRegime::NormalWorking => 0,
                            InflowRegime::VortexRingMomentum => 1,
                            InflowRegime::TurbulentWakeEmpirical => 2,
                            InflowRegime::WindmillBrake => 3,
                            InflowRegime::NoThrust => panic!("NoThrust with margin > 0"),
                        };
                        seen[i] += 1;
                    }
                }
            }
        }
    }
    println!(
        "R3-A3: {n_cmp} unique-root samples, max rel ΔC_T = {worst:.2e} (tol 1e-9); regimes \
         [normal, VRS-mom, turbulent, windmill] = {seen:?}"
    );
    println!(
        "R3-A4: own multi-root/jump samples {n_multi} (+{n_jump_crate} crate jump roots, of which \
         {n_jump_crate_unique} have a unique own root); own jump crossings {n_jump_own}; \
         unflagged multi-root samples {}",
        unflagged_multi.len()
    );
    for u in unflagged_multi.iter().take(5) {
        println!("  unflagged: θ0 {} μ {} λc {} own {:?}", u.0, u.1, u.2, u.3);
    }
    assert!(seen.iter().all(|&c| c > 0), "regime coverage {seen:?}");
    assert!(
        unflagged_multi.is_empty(),
        "non-unique solutions must be flagged"
    );
}

// ---------------------------------------------------------------------------------------------
// R3-A5 continuity
// ---------------------------------------------------------------------------------------------

#[test]
fn r3_a5_continuity_at_solver_switch_and_mu_max() {
    let mut worst_sw: f64 = 0.0;
    let mut worst_mm: f64 = 0.0;
    for g in [QUAD, QUAD_TW, HELI] {
        for &th0 in &[0.15, 0.3] {
            let r = rotor(g, th0);
            for &mu in &[0.005, 0.01, 0.03, 0.05, 0.1] {
                // fast path iff λc ≥ 0 or 3μ² ≥ λc²: switch at λc = −√3 μ
                let lc0 = -(3f64).sqrt() * mu;
                let a = op(&r, g, th0, lc0 * (1.0 - 1e-12), mu);
                let b = op(&r, g, th0, lc0 * (1.0 + 1e-12), mu);
                if a.thrust > 0.0 && b.thrust > 0.0 {
                    let e = (a.thrust - b.thrust).abs() / a.thrust;
                    worst_sw = worst_sw.max(e);
                    assert!(e <= 1e-9, "{g:?} μ {mu}: {} vs {}", a.thrust, b.thrust);
                }
            }
            // mu_max = 0.1, in climb (no VRS flag): thrust continuous, flag only above
            let lc = 0.02;
            let a = op(&r, g, th0, lc, 0.1 * (1.0 - 1e-12));
            let b = op(&r, g, th0, lc, 0.1 * (1.0 + 1e-12));
            if a.thrust == 0.0 {
                // θe − λc/2 ≤ 0 (twisted blade at low collective): no thrust either side
                assert!(b.thrust == 0.0 && a.invalid && b.invalid);
                continue;
            }
            let e = (a.thrust - b.thrust).abs() / a.thrust;
            worst_mm = worst_mm.max(e);
            assert!(e <= 1e-9);
            assert!(!a.stall && !b.stall);
            assert!(!a.invalid && b.invalid, "flag must switch at mu_max");
        }
    }
    println!(
        "R3-A5 (i) solver switch 3μ² = λc²: max {worst_sw:.2e}; (ii) mu_max: max {worst_mm:.2e}"
    );
}

/// λ_c such that the axial solution sits exactly at x = x0 ∈ {−1, −2}: own derivation from
/// 2λ_h² = (σa/2)(θe − λ_hG(x0)/2) with λ_c = x0 λ_h (quadratic in λ_h).
fn lc_at_x(sa: f64, te: f64, x0: f64) -> f64 {
    let g0 = own_g(x0, 0.0);
    // 2λh² + (σa/4)G λh − (σa/2)θe = 0
    let (qa, qb, qc) = (2.0, sa / 4.0 * g0, -sa / 2.0 * te);
    let lh = (-qb + (qb * qb - 4.0 * qa * qc).sqrt()) / (2.0 * qa);
    x0 * lh
}

#[test]
fn r3_a5_continuity_in_mu_at_zero() {
    for g in [QUAD, HELI] {
        let th0 = 0.25;
        let r = rotor(g, th0);
        let sa = g.sigma() * g.a;
        let te = g.te(th0, 0.0);
        let mut pts = vec![
            ("x=-1", lc_at_x(sa, te, -1.0)),
            ("x=-2", lc_at_x(sa, te, -2.0)),
        ];
        for k in 1..=6 {
            pts.push(("generic", -0.012 * k as f64 - 0.001));
        }
        for (label, lc) in pts {
            let s0 = op(&r, g, th0, lc, 0.0);
            let c0 = s0.ct;
            // CORRECTION after the first run (§12.8): "monotone decrease" replaced by an O(μ)
            // bound. At x = −2 the ellipse's left edge x_L = −2 + 0.375y² and the windmill
            // turning point x_max = −2 + y²/2 (own expansion of x(u) at u = −1) make the law
            // jump by ≈ √(x_max − x_L) = y/√8 there (Johnson's own jump, inherent), so the
            // solution may sit on either side: |Δλ| ≤ λ_h·y/√8 = μ/√8 and
            // |ΔC_T|/C_T = |Δλ|/(2θe − λ) ≤ μ/(√8 (2θe − λ)). Generic points are O(μ²).
            let k = 1.0 / (8f64.sqrt() * (2.0 * te - s0.lambda));
            let mut line = String::new();
            for e in 3..=9 {
                let mu = 10f64.powi(-e);
                let d = (op(&r, g, th0, lc, mu).ct - c0).abs() / c0;
                line += &format!(" μ=1e-{e}: {d:.1e};");
                assert!(
                    d <= 1.1 * k * mu + 1e-12,
                    "{label} λc {lc}: {d} > O(μ) bound{line}"
                );
                if e == 9 {
                    assert!(d <= 1e-6);
                }
            }
            if label != "generic" {
                println!(
                    "R3-A5 (iii) {} {label} (λc {lc:.5}, bound {:.2}·μ):{line}",
                    if g.radius < 1.0 { "quad" } else { "heli" },
                    1.1 * k
                );
            }
        }
    }
}

#[test]
fn r3_a5_descent_sweeps_through_vrs_into_windmill() {
    let g = QUAD;
    let th0 = 0.25;
    let r = rotor(g, th0);
    let vh = op(&r, g, th0, 0.0, 0.0).v_induced; // hover v_h (κ not in the inflow)
    let mut report = Vec::new();
    for &yx in &[0.0, 0.3, 0.6, 0.9, 1.2] {
        let ve = yx * vh;
        let n = 300_000; // step 1e-5 v_h over 0 … −3 v_h
        let mut prev = r.operating_point(RHO, g.omega, th0, 0.0, ve);
        let (mut jumps, mut worst_cont) = (0usize, 0.0f64);
        let mut max_jump: f64 = 0.0;
        let (mut on_jump, mut band) = (0usize, (f64::INFINITY, f64::NEG_INFINITY));
        for k in 1..=n {
            let vc = -3.0 * vh * k as f64 / n as f64;
            let st = r.operating_point(RHO, g.omega, th0, vc, ve);
            let d = (st.thrust - prev.thrust).abs() / prev.thrust;
            if st.root_on_law_jump {
                on_jump += 1;
            }
            if d > 1e-3 {
                band = (band.0.min(vc / vh), band.1.max(vc / vh));
                jumps += 1;
                max_jump = max_jump.max(d);
                assert!(
                    st.invalid && prev.invalid,
                    "jump outside the flagged range at V_c {vc}, V_x {ve}: {d}"
                );
                let e = |s: &RotorState| {
                    1.5 * s.edgewise_ratio.powi(2) + (2.0 * s.descent_ratio + 3.0).powi(2)
                };
                assert!(
                    (e(&st) - 1.0) * (e(&prev) - 1.0) <= 0.0
                        || st.root_on_law_jump
                        || prev.root_on_law_jump,
                    "jump not at the ellipse edge: V_c {vc}"
                );
            } else {
                worst_cont = worst_cont.max(d);
            }
            prev = st;
        }
        report.push((yx, jumps, max_jump, worst_cont, on_jump, band));
    }
    for (yx, j, mj, wc, oj, b) in &report {
        println!(
            "R3-A5 (iv) quad V_x/v_h,hover = {yx}: jumps > 1e-3 = {j} (max {mj:.3e}, in V_c/v_h \
             [{:.4}, {:.4}]), samples on a law jump {oj}, max step change elsewhere {wc:.2e}",
            b.0, b.1
        );
    }
}

// ---------------------------------------------------------------------------------------------
// R3-A6 / R3-A7
// ---------------------------------------------------------------------------------------------

#[test]
fn r3_a6_own_maximum_jump_on_ellipse_edge() {
    let (a, b) = (coef_a(), coef_b());
    let mut worst = (0.0f64, 0.0f64, 0.0f64);
    let mut worst_crate: f64 = 0.0;
    for j in 1..8165 {
        let y = j as f64 * 1e-4;
        let h = 1.0 - 1.5 * y * y;
        if h <= 0.0 {
            continue;
        }
        for xe in [(-3.0 - h.sqrt()) / 2.0, (-3.0 + h.sqrt()) / 2.0] {
            let inside = xe * (a * xe * xe - b + COEF_C * y * y);
            let outside = mom_root(xe, y, xe > -1.5);
            let jump = (inside - outside).abs();
            if jump > worst.0 {
                worst = (jump, xe, y);
            }
            let jc = (inflow_ratio(xe + 1e-9, y) - inflow_ratio(xe - 1e-9, y)).abs();
            worst_crate = worst_crate.max(jc);
        }
    }
    println!(
        "R3-A6: own max |ΔG| = {:.5} at (x, y) = ({:.4}, {:.4}); crate law ±1e-9 across the edge: {:.5}",
        worst.0, worst.1, worst.2, worst_crate
    );
    assert!((worst.0 - 0.0625).abs() <= 1e-3);
    assert!((worst.1 + 1.94).abs() <= 0.01 && (worst.2 - 0.40).abs() <= 0.01);
    assert!((worst_crate - worst.0).abs() <= 1e-3);
}

#[test]
fn r3_a7_branches_exist_at_ellipse_edges() {
    let mut min_left = f64::INFINITY;
    let mut min_right = f64::INFINITY;
    for j in 1..8165 {
        let y = j as f64 * 1e-4;
        let h = 1.0 - 1.5 * y * y;
        if h <= 0.0 || y * y >= ystar2() {
            continue;
        }
        let (ulo, uup) = turning_points(y);
        let (xmax, xmin) = (x_of(ulo, y), x_of(uup, y));
        let xl = (-3.0 - h.sqrt()) / 2.0;
        let xr = (-3.0 + h.sqrt()) / 2.0;
        min_left = min_left.min(xmax - xl);
        min_right = min_right.min(xr - xmin);
        assert!(
            xl <= xmax + 1e-12,
            "y {y}: windmill branch missing at left edge"
        );
        assert!(
            xr >= xmin - 1e-12,
            "y {y}: normal branch missing at right edge"
        );
    }
    println!(
        "R3-A7: min margins: left (x_max − x_L) {min_left:.3e}, right (x_R − x_min) {min_right:.4}"
    );
}

// ---------------------------------------------------------------------------------------------
// R3-A8 quadcopter regimes
// ---------------------------------------------------------------------------------------------

#[test]
fn r3_a8_quadcopter_regimes() {
    let g = QUAD;
    let th0 = 0.25;
    let r = rotor(g, th0);
    let sa = g.sigma() * g.a;
    // hover: own closed form λ² + (σa/8)λ − (σa/4)θe = 0 (normal working, λc = 0)
    let te = g.te(th0, 0.0);
    let lam = (-(sa / 8.0) + ((sa / 8.0).powi(2) + sa * te).sqrt()) / 2.0;
    let st = op(&r, g, th0, 0.0, 0.0);
    let e = (st.ct - ct_of(sa, te, lam)).abs() / st.ct;
    println!(
        "R3-A8 hover: T = {:.4} N, v_h = {:.3} m/s, c̄_l = {:.3}, a·α75 = {:.3}; vs own {e:.1e}",
        st.thrust,
        st.v_induced,
        st.cl_mean,
        g.a * st.alpha_75.abs()
    );
    assert!(e <= 1e-12 && !st.invalid);
    // forward flight with forward disk tilt τ: V_c = V sin τ, V_x = V cos τ
    for &tilt_deg in &[0.0f64, 5.0, 10.0, 20.0] {
        let tau = tilt_deg.to_radians();
        let mut prev = st.thrust;
        let mut line = String::new();
        for &mu_t in &[0.02, 0.05, 0.08, 0.1, 0.15, 0.2, 0.3] {
            let lc = mu_t * tau.tan();
            let st2 = op(&r, g, th0, lc, mu_t);
            let te2 = g.te(th0, mu_t);
            let sol = own_solve(sa, te2, lc, mu_t, 300);
            assert!(sol.roots.len() == 1 && sol.jumps.is_empty());
            let ct_ref = ct_of(sa, te2, sol.roots[0]);
            let e = (st2.ct - ct_ref).abs() / ct_ref;
            assert!(e <= 1e-9, "tilt {tilt_deg} μ {mu_t}: {e}");
            assert_eq!(
                st2.invalid,
                mu_t > 0.1 || st2.stall,
                "tilt {tilt_deg} μ {mu_t}"
            );
            if tilt_deg <= 5.0 && mu_t <= 0.1 {
                assert!(
                    st2.thrust > prev,
                    "translational lift: tilt {tilt_deg} μ {mu_t}"
                );
            }
            line += &format!(" μ {mu_t}: {:.3} N;", st2.thrust);
            prev = st2.thrust;
        }
        println!("R3-A8 forward flight, tilt {tilt_deg}°:{line}");
    }
    // vertical descent 0 … −3 v_h,hover
    let vh = st.v_induced;
    let mut first_unflagged_wb = None;
    for k in 1..=300 {
        let vc = -0.01 * k as f64 * vh;
        let s = r.operating_point(RHO, g.omega, th0, vc, 0.0);
        let x = s.descent_ratio;
        if x >= -2.0 {
            assert!(s.invalid, "descent x {x} must be flagged");
        } else if !s.stall && vc < -2.0 * s.v_hover {
            assert!(
                !s.invalid,
                "windmill brake x {x} without stall must not be flagged"
            );
            first_unflagged_wb.get_or_insert(vc / vh);
        } else {
            assert!(s.invalid);
        }
    }
    println!(
        "R3-A8 descent: first unflagged windmill point at V_c/v_h,hover = {first_unflagged_wb:?}"
    );
}

// ---------------------------------------------------------------------------------------------
// R1 stall flag
// ---------------------------------------------------------------------------------------------

#[test]
fn r3_b2_stall_outputs_and_flag() {
    assert_eq!(DEFAULT_CL_MAX, 1.7);
    let mut n = [0usize; 2];
    for g in [QUAD, QUAD_TW, HELI] {
        let sa = g.sigma() * g.a;
        for &clm in &[None, Some(1.2), Some(0.9)] {
            for &th0 in &[0.1, 0.2, 0.3, 0.4] {
                let r =
                    RotorElement::new(&spec(g, th0, clm, 0.1), &|_| unreachable!(), &Vec3::zeros())
                        .unwrap();
                assert_eq!(r.cl_max(), clm.unwrap_or(1.7));
                for &mu in &[0.0, 0.05, 0.1] {
                    for k in 0..=24 {
                        let lc = 0.1 - 0.025 * k as f64;
                        let te = g.te(th0, mu);
                        if te - lc / 2.0 <= 0.0 {
                            continue;
                        }
                        let st = op(&r, g, th0, lc, mu);
                        if st.root_on_law_jump {
                            continue;
                        }
                        let sol = own_solve(sa, te, lc, mu, 200);
                        if sol.roots.len() != 1 || !sol.jumps.is_empty() {
                            continue;
                        }
                        let lam = sol.roots[0];
                        let ct = ct_of(sa, te, lam);
                        let cl = 6.0 * ct / (g.sigma() * (1.0 + 1.5 * mu * mu));
                        let a75 = th0 + 0.75 * g.twist - lam / 0.75;
                        assert!((st.cl_mean - cl).abs() <= 1e-9 * cl.max(1.0));
                        assert!((st.alpha_75 - a75).abs() <= 1e-9);
                        let load = cl.max(g.a * a75.abs());
                        let cm = clm.unwrap_or(1.7);
                        if (load - cm).abs() > 1e-9 {
                            assert_eq!(st.stall, load > cm, "load {load} cl_max {cm}");
                            if st.stall {
                                assert!(st.invalid);
                            }
                            n[usize::from(st.stall)] += 1;
                        }
                    }
                }
            }
        }
    }
    println!("R3-B2: [attached, stall-flagged] = {n:?}");
    assert!(n[0] > 0 && n[1] > 0);
    for bad in [0.0, -1.0, f64::NAN, f64::INFINITY] {
        assert!(
            RotorElement::new(
                &spec(QUAD, 0.2, Some(bad), 0.1),
                &|_| unreachable!(),
                &Vec3::zeros()
            )
            .is_err()
        );
    }
    // JSON: absent → default; present → used
    let mut v = serde_json::to_value(spec(QUAD, 0.2, None, 0.1)).unwrap();
    assert!(v.get("cl_max").is_none());
    v["cl_max"] = serde_json::json!(1.1);
    let s: RotorSpec = serde_json::from_value(v).unwrap();
    assert_eq!(s.cl_max, Some(1.1));
}

#[test]
fn r3_b3_flag_boundary_in_collective_and_quad_reynolds() {
    for g in [QUAD, HELI] {
        let sa = g.sigma() * g.a;
        // own loading in hover as a function of θ0
        let load = |th0: f64| {
            let te = g.te(th0, 0.0);
            let lam = (-(sa / 8.0) + ((sa / 8.0).powi(2) + sa * te).sqrt()) / 2.0;
            let cl = 6.0 * ct_of(sa, te, lam) / g.sigma();
            cl.max(g.a * (th0 + 0.75 * g.twist - lam / 0.75).abs())
        };
        let th_star = bisect(0.15, 1.0, |t| load(t) - 1.7);
        let below = op(
            &rotor(g, th_star * (1.0 - 1e-9)),
            g,
            th_star * (1.0 - 1e-9),
            0.0,
            0.0,
        );
        let above = op(
            &rotor(g, th_star * (1.0 + 1e-9)),
            g,
            th_star * (1.0 + 1e-9),
            0.0,
            0.0,
        );
        println!(
            "R3-B3 {}: stall flag boundary θ0* = {th_star:.6} rad ({:.3}°); c̄_l there {:.3}",
            if g.radius < 1.0 { "quad" } else { "heli" },
            th_star.to_degrees(),
            below.cl_mean
        );
        assert!(!below.stall && above.stall);
    }
    // R3-B4 (observation): section Reynolds number of the academic quad rotor at 0.75 R,
    // sea level ν = 1.4607e-5 m²/s (US 1976 at 0 m: μ 1.7894e-5 / ρ 1.225)
    let re = 0.75 * QUAD.vt() * QUAD.chord / (1.7894e-5 / 1.225);
    println!(
        "R3-B4: academic quad Re_75 = {re:.0} (McCroskey Fig. 13 starts at Re = 2e5, C_l,max ≈ 0.9–1.0 there)"
    );
}

// ---------------------------------------------------------------------------------------------
// R3 positive-thrust condition
// ---------------------------------------------------------------------------------------------

#[test]
fn r3_c1_induced_inflow_positive_on_the_whole_law() {
    let mut min_crate = f64::INFINITY;
    let mut min_own = f64::INFINITY;
    for i in 0..=900 {
        let x = -6.0 + 0.01 * i as f64;
        for j in 0..=60 {
            let y = 0.05 * j as f64;
            min_crate = min_crate.min(inflow_ratio(x, y) - x);
            if i % 5 == 0 {
                min_own = min_own.min(own_g(x, y) - x);
            }
        }
    }
    println!("R3-C1: min λ_i/λ_h = G − x: crate {min_crate:.4e}, own {min_own:.4e}");
    assert!(min_crate > 0.0 && min_own > 0.0);
    // cubic piece analytically: G − x = x(a x² − b − 1 + c y²) with x < 0 needs
    // a x² + c y² < 1 + b on the ellipse; its max over the closed ellipse (own: Lagrange-free
    // bound by grid) is below 1 + b
    let (a, b) = (coef_a(), coef_b());
    let mut mx: f64 = 0.0;
    for i in 0..=2000 {
        let x = -2.0 + i as f64 / 2000.0;
        let ymax2 = ((1.0 - (2.0 * x + 3.0).powi(2)) / 1.5).max(0.0);
        mx = mx.max(a * x * x + COEF_C * ymax2);
    }
    println!(
        "R3-C1: max (a x² + c y²) on the ellipse = {mx:.4} < 1 + b = {:.4}",
        1.0 + b
    );
    assert!(mx < 1.0 + b);
}

#[test]
fn r3_c2_c3_positive_thrust_iff_margin() {
    let mut n = [0usize; 2];
    for g in [QUAD, QUAD_TW, HELI] {
        let sa = g.sigma() * g.a;
        for &mu in &[0.0, 0.03, 0.1] {
            for &lc in &[0.05, 0.0, -0.05, -0.15, -0.3] {
                // collectives with θe − λc/2 from −1e-3 to +1e-3 (descent: θe may be ≤ 0)
                for k in (-20i32..=20).filter(|&k| k != 0) {
                    let margin_t = k as f64 * 5e-5;
                    // θe = θ0/3·(1+1.5μ²) + tw/4·(1+μ²) = λc/2 + margin
                    let th0 = (lc / 2.0 + margin_t - g.twist / 4.0 * (1.0 + mu * mu)) * 3.0
                        / (1.0 + 1.5 * mu * mu);
                    let r = rotor(g, th0);
                    let st = op(&r, g, th0, lc, mu);
                    let margin = g.te(th0, mu) - lc / 2.0;
                    if margin <= 0.0 {
                        assert!(
                            st.thrust == 0.0 && st.invalid,
                            "margin {margin}: T {}",
                            st.thrust
                        );
                        n[0] += 1;
                    } else {
                        assert!(st.thrust > 0.0, "margin {margin}: T {}", st.thrust);
                        assert!(
                            st.ct <= sa / 2.0 * margin * (1.0 + 1e-12),
                            "C_T {} > bound",
                            st.ct
                        );
                        n[1] += 1;
                    }
                }
            }
        }
    }
    println!(
        "R3-C2/C3: [margin ≤ 0 → T = 0 flagged, margin > 0 → 0 < C_T ≤ (σa/2)·margin] = {n:?}"
    );
}
