//! Independent reference implementation used by the `verify_*` tests (independent verifier,
//! 2026-12-10). It is written from the textbook equations, NOT from the crate source, and uses
//! only plain `[f64; 3]` arithmetic (no nalgebra, no `aeroforge_core::rotation`).
//!
//! Sources of the equations. The verifier did NOT have the textbooks open; every relation below
//! is re-derived from first principles, and
//! the textbook names only indicate where the same standard result is found:
//! * Flat-Earth rigid-body equations in body axes (Newton–Euler in a rotating frame):
//!   `v̇ = F/m + C_bn g − ω×v`, `J ω̇ = M − ω×(Jω)`, `ṗ = C_nb v`, `q̇ = ½ q ⊗ (0, ω)`
//!   (Stevens, Lewis & Johnson 2016, ch. 1; Etkin & Reid 1996, ch. 4).
//!   Spinning rotor with angular momentum `h_r` (constant in body axes): `H = Jω + h_r`,
//!   `dH/dt|_b + ω×H = M` ⇒ extra moment `−ω×h_r`.
//! * Inertia tensor with positive products `Ixz = ∫xz dm`: `J = [[Ixx,−Ixy,−Ixz],…]`
//!   (definition `H = ∫ r×(ω×r) dm`).
//! * Stability → body axes (rotation by α about y): `X = −D cos α + L sin α`,
//!   `Z = −D sin α − L cos α`.
//! * BEMT hover/axial (uniform inflow, rectangular blade, linear twist): blade element
//!   `C_T = (σa/2)(θ0/3 + θ_tw/4 − λ/2)` (integral of `½σa(θ(r) r² − λ r)` over r ∈ [0,1]) and
//!   axial momentum `T = 2ρA v_i (V_c + v_i)` ⇒ `C_T = 2 λ_i (λ_c + λ_i)`.
//!
//! Interfaces of the model JSON (field names) are of course shared with the crate, as is the
//! atmosphere/gravity sample (from `aeroforge-atmos`, a separately verified crate).
#![allow(dead_code, clippy::too_many_arguments, clippy::needless_range_loop)]

use aeroforge_core::Vec3;
use aeroforge_dynamics::Environment;
use aeroforge_dynamics::model::{ElementSpec, ModelSpec};
use aeroforge_dynamics::rotor::{Param, RotationSense};

pub type V3 = [f64; 3];
pub type M3 = [[f64; 3]; 3];

pub fn add(a: V3, b: V3) -> V3 {
    [a[0] + b[0], a[1] + b[1], a[2] + b[2]]
}
pub fn sub(a: V3, b: V3) -> V3 {
    [a[0] - b[0], a[1] - b[1], a[2] - b[2]]
}
pub fn scl(a: V3, s: f64) -> V3 {
    [a[0] * s, a[1] * s, a[2] * s]
}
pub fn dot(a: V3, b: V3) -> f64 {
    a[0] * b[0] + a[1] * b[1] + a[2] * b[2]
}
pub fn norm(a: V3) -> f64 {
    dot(a, a).sqrt()
}
pub fn cross(a: V3, b: V3) -> V3 {
    [
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    ]
}
pub fn mv(m: &M3, v: V3) -> V3 {
    [dot(m[0], v), dot(m[1], v), dot(m[2], v)]
}
pub fn tr(m: &M3) -> M3 {
    let mut t = [[0.0; 3]; 3];
    for i in 0..3 {
        for j in 0..3 {
            t[i][j] = m[j][i];
        }
    }
    t
}
/// Inverse by the adjugate (Cramer) — independent of nalgebra's LU.
pub fn inv3(m: &M3) -> M3 {
    let c = |i: usize, j: usize| {
        let (r0, r1) = ((i + 1) % 3, (i + 2) % 3);
        let (c0, c1) = ((j + 1) % 3, (j + 2) % 3);
        m[r0][c0] * m[r1][c1] - m[r0][c1] * m[r1][c0]
    };
    let det = m[0][0] * c(0, 0) + m[0][1] * c(0, 1) + m[0][2] * c(0, 2);
    let mut inv = [[0.0; 3]; 3];
    for i in 0..3 {
        for j in 0..3 {
            inv[j][i] = c(i, j) / det; // adjugate = transpose of cofactor matrix
        }
    }
    inv
}
/// Structural (x aft, y right, z up) → body FRD: D = diag(−1, 1, −1).
pub fn d(v: V3) -> V3 {
    [-v[0], v[1], -v[2]]
}

/// Body→NED DCM of the Hamilton scalar-first quaternion (normalised first):
/// standard matrix of `v_n = q v_b q*`.
pub fn dcm_nb(q: [f64; 4]) -> M3 {
    let n = (q[0] * q[0] + q[1] * q[1] + q[2] * q[2] + q[3] * q[3]).sqrt();
    let (a, b, c, e) = (q[0] / n, q[1] / n, q[2] / n, q[3] / n);
    [
        [
            a * a + b * b - c * c - e * e,
            2.0 * (b * c - a * e),
            2.0 * (b * e + a * c),
        ],
        [
            2.0 * (b * c + a * e),
            a * a - b * b + c * c - e * e,
            2.0 * (c * e - a * b),
        ],
        [
            2.0 * (b * e - a * c),
            2.0 * (c * e + a * b),
            a * a - b * b - c * c + e * e,
        ],
    ]
}

/// 3-2-1 Euler → quaternion, `q = q_z(ψ) ⊗ q_y(θ) ⊗ q_x(φ)`.
pub fn quat321(phi: f64, theta: f64, psi: f64) -> [f64; 4] {
    let (sf, cf) = (phi / 2.0).sin_cos();
    let (st, ct) = (theta / 2.0).sin_cos();
    let (sp, cp) = (psi / 2.0).sin_cos();
    [
        cf * ct * cp + sf * st * sp,
        sf * ct * cp - cf * st * sp,
        cf * st * cp + sf * ct * sp,
        cf * ct * sp - sf * st * cp,
    ]
}

/// 3-2-1 Euler angles from a body→NED DCM.
pub fn euler321(c: &M3) -> (f64, f64, f64) {
    (
        c[2][1].atan2(c[2][2]),
        (-c[2][0]).clamp(-1.0, 1.0).asin(),
        c[1][0].atan2(c[0][0]),
    )
}

/// Euler-angle rates from body rates (3-2-1).
pub fn euler_rates(phi: f64, theta: f64, w: V3) -> V3 {
    let (sf, cf) = phi.sin_cos();
    let (st, ct) = theta.sin_cos();
    [
        w[0] + (w[1] * sf + w[2] * cf) * st / ct,
        w[1] * cf - w[2] * sf,
        (w[1] * sf + w[2] * cf) / ct,
    ]
}

/// N-d multilinear interpolation on a rectilinear grid, row-major (last axis fastest), with
/// clamping to the axis ends; axes of length 1 are constant. Independent implementation.
pub fn interp(axes: &[&[f64]], data: &[f64], x: &[f64]) -> (f64, bool) {
    let nd = axes.len();
    let mut lo = vec![0usize; nd];
    let mut w = vec![0.0; nd];
    let mut clamped = false;
    for k in 0..nd {
        let a = axes[k];
        if a.len() == 1 {
            lo[k] = 0;
            w[k] = 0.0;
            continue;
        }
        let mut xi = x[k];
        if xi < a[0] {
            xi = a[0];
            clamped = true;
        }
        if xi > a[a.len() - 1] {
            xi = a[a.len() - 1];
            clamped = true;
        }
        let mut i = 0;
        while i + 2 < a.len() && xi > a[i + 1] {
            i += 1;
        }
        lo[k] = i;
        w[k] = (xi - a[i]) / (a[i + 1] - a[i]);
    }
    let mut strides = vec![1usize; nd];
    for k in (0..nd.saturating_sub(1)).rev() {
        strides[k] = strides[k + 1] * axes[k + 1].len();
    }
    let mut sum = 0.0;
    for corner in 0..(1usize << nd) {
        let mut wt = 1.0;
        let mut idx = 0;
        let mut skip = false;
        for k in 0..nd {
            let hi = (corner >> k) & 1 == 1;
            if axes[k].len() == 1 {
                if hi {
                    skip = true;
                    break;
                }
                continue;
            }
            wt *= if hi { w[k] } else { 1.0 - w[k] };
            idx += (lo[k] + usize::from(hi)) * strides[k];
        }
        if !skip {
            sum += wt * data[idx];
        }
    }
    (sum, clamped)
}

/// Result of the reference right-hand side.
#[derive(Debug, Clone, Copy)]
pub struct RefEval {
    pub xdot: [f64; 13],
    pub alpha: f64,
    pub beta: f64,
    pub airspeed: f64,
    pub alpha_dot: f64,
    pub force_b: V3,
    pub moment_b: V3,
    pub specific_force: V3,
    pub v_rel: V3,
    pub v_rel_dot: V3,
    /// Scale of the terms summed in each derivative (for mixed abs/rel tolerances).
    pub scale: [f64; 13],
    pub thrust_sum: f64,
    /// A nondimensional rate (p̂, q̂, r̂ or α̇̂) was clamped (RE-CHECK, D3).
    pub rate_clamped: bool,
}

fn getp(p: &Param, names: &[String], u: &[f64]) -> f64 {
    match p {
        Param::Value(v) => *v,
        Param::Control { control } => u[names.iter().position(|n| n == control).unwrap()],
    }
}

/// Independent BEMT: total inflow λ by bisection on `2λ(λ−λ_c) = (σa/2)(θe − λ/2)` over λ > 0
/// (exactly one positive root, since the left side minus the right is a convex quadratic that is
/// negative at λ = 0 when θe > 0). Zero thrust if `θe − λc/2 ≤ 0` (the crate's documented
/// choice; replicated so the comparison is meaningful). Returns (T, v_i, P, Q).
pub fn bemt(
    rho: f64,
    omega: f64,
    theta0: f64,
    twist: f64,
    radius: f64,
    blades: u32,
    chord: f64,
    a: f64,
    cd0: f64,
    kappa: f64,
    v_c: f64,
) -> (f64, f64, f64, f64) {
    if omega <= 0.0 || rho <= 0.0 {
        return (0.0, 0.0, 0.0, 0.0);
    }
    let sigma = f64::from(blades) * chord / (std::f64::consts::PI * radius);
    let area = std::f64::consts::PI * radius * radius;
    let vt = omega * radius;
    let lc = v_c / vt;
    let te = theta0 / 3.0 + twist / 4.0;
    // IMPLEMENTER CHANGE (R3 resolution): the condition `te <= 0.0 ||` was removed. For
    // te ≤ 0 < te − λc/2 (descent only) the re-check verifier's `descent_ct_lambda` below has
    // the unique positive-thrust solution (finding R3, test RC-R10), which the crate now returns.
    // VALIDATION CHANGE (2026-12-14, rotor profile power): with no positive-thrust solution
    // the thrust and induced velocity are zero, but the documented power law
    // `P = T(V_c + κv_i) + ρA(ΩR)³σc_d0/8` still gives the profile power (it was 0 here).
    let p0 = rho * area * vt.powi(3) * sigma * cd0 / 8.0;
    if te - lc / 2.0 <= 0.0 {
        return (0.0, 0.0, p0, p0 / omega);
    }
    let f = |l: f64| 2.0 * l * (l - lc) - sigma * a / 2.0 * (te - l / 2.0);
    let (mut lo, mut hi) = (0.0, 1.0);
    while f(hi) < 0.0 {
        hi *= 2.0;
    }
    for _ in 0..400 {
        let mid = 0.5 * (lo + hi);
        if mid <= lo || mid >= hi {
            break;
        }
        if f(mid) < 0.0 {
            lo = mid;
        } else {
            hi = mid;
        }
    }
    let mut lam = 0.5 * (lo + hi);
    let mut ct = sigma * a / 2.0 * (te - lam / 2.0);
    // RE-CHECK VERIFIER (2026-12-10). The
    // implementer's extension of this branch was removed and replaced by the re-check
    // verifier's own descent solver, `descent_ct_lambda`, written from [JOHNSON2004] as read
    // by the re-check verifier (not from the crate). It covers the whole descent range
    // (λ_c < 0), so the normal-working root above is used only in climb and hover.
    if lc < 0.0 {
        (ct, lam) = descent_ct_lambda(sigma * a, te, lc);
    }
    let t = ct * rho * area * vt * vt;
    let vi = (lam - lc) * vt;
    let p = t * (v_c + kappa * vi) + rho * area * vt.powi(3) * sigma * cd0 / 8.0;
    (t, vi, p, p / omega)
}

/// Johnson's (2004) axial inflow law `G(x) = (V_z + v)/v_h`, `x = V_z/v_h` (V_z positive up =
/// climb, v positive down), written by the re-check verifier from the text of [JOHNSON2004]:
/// * p. 2, momentum theory: `v = −V_z/2 + √((V_z/2)² + v_h²)` (normal working) and
///   `v = −V_z/2 − √((V_z/2)² − v_h²)` "for V_z < −2v_h" (windmill brake);
/// * p. 14, "simpler baseline model": `V_z + v = V_z(a V_z² − b + c V_x²)` "for
///   (1.5V_x² + (2V_z + 3)²) < 1", i.e. −2 < V_z < −1 at V_x = 0, with "a = √5/6 = 0.373 and
///   b = (4√5–3)/6 = 0.991";
/// * the momentum root is used for −1 ≤ x < 0 (Johnson p. 2: for small descent rates "the
///   momentum theory solution still gives a reasonable estimate of the power").
pub fn johnson_g(x: f64) -> f64 {
    let r5 = 5f64.sqrt();
    let (ja, jb) = (r5 / 6.0, (4.0 * r5 - 3.0) / 6.0);
    if x >= -1.0 {
        x + (-x / 2.0 + (x * x / 4.0 + 1.0).sqrt())
    } else if (2.0 * x + 3.0).powi(2) < 1.0 {
        x * (ja * x * x - jb)
    } else {
        x + (-x / 2.0 - (x * x / 4.0 - 1.0).max(0.0).sqrt())
    }
}

/// Re-check verifier's descent solution `(C_T, λ)` for `λ_c < 0`: bisection on **C_T** (the
/// implementer's code bisects on λ_h) of `f(C_T) = C_T − (σa/2)(θe − λ(C_T)/2)` with
/// `λ = λ_h·G(λ_c/λ_h)`, `λ_h = √(C_T/2)`. `f(0+) = −(σa/2)(θe − λ_c/2) < 0` (as C_T → 0 the
/// windmill root gives λ → λ_c) and f → +∞, so a sign change is bracketed; uniqueness is checked
/// separately by a sign-change scan in `verify_recheck_rotor.rs`.
pub fn descent_ct_lambda(sa: f64, te: f64, lc: f64) -> (f64, f64) {
    let lam_of = |ct: f64| {
        let lh = (ct / 2.0).sqrt();
        lh * johnson_g(lc / lh)
    };
    let f = |ct: f64| ct - sa / 2.0 * (te - lam_of(ct) / 2.0);
    let (mut lo, mut hi) = (0.0f64, 1.0f64);
    while f(hi) <= 0.0 {
        hi *= 2.0;
    }
    for _ in 0..3000 {
        let mid = 0.5 * (lo + hi);
        if mid <= lo || mid >= hi {
            break;
        }
        if f(mid) > 0.0 {
            hi = mid;
        } else {
            lo = mid;
        }
    }
    let ct = 0.5 * (lo + hi);
    (ct, lam_of(ct))
}

// ---------------------------------------------------------------------------------------------
// IMPLEMENTER ADDITION (R2 resolution, 2026-12-10). Written by the implementer, NOT by a verifier,
// so it is not independent of the implementer; it is independent of the crate's *algorithm*,
// and should be re-checked by the next reviewer. Edgewise (forward-flight) reference used by
// `ref_rhs` when the hub has an in-plane velocity; the axial path above (the
// verifiers' code) is unchanged.
// * Blade-element thrust by numerical quadrature (not the crate's closed form): C_T(λ) =
//   (σa/2)·mean_ψ ∫₀¹ [θ(r)(r + μ sin ψ)² − λ(r + μ sin ψ)] dr, 3-point Gauss–Legendre in r
//   (exact for the cubic integrand) and the 8-point rectangle rule in ψ (exact for the
//   trigonometric polynomial of degree 2).
// * Inflow law ([JOHNSON2004] p. 3 forward-flight momentum and p. 14 baseline curve with
//   c = 0.598): all positive roots v of the quartic P(v) = v²(y² + (x + v)²) − 1 are bracketed
//   between the closed-form critical points v = (−3x ± √(x² − 8y²))/4 of P and found by
//   bisection; to the right of the ellipse (x > −1.5) the LARGEST root is taken, to its left
//   the SMALLEST (the crate instead follows the branches through their turning points in
//   u = x + v).
// * Outer solve: bisection on C_T (the crate uses a regula falsi on λ_h).
// ---------------------------------------------------------------------------------------------

/// Positive real roots of `P(v) = v²(y² + (x + v)²) − 1`, ascending (y > 0).
pub fn ff_momentum_roots(x: f64, y: f64) -> Vec<f64> {
    let p = |v: f64| v * v * (y * y + (x + v) * (x + v)) - 1.0;
    let mut pts = vec![0.0];
    let disc = x * x - 8.0 * y * y;
    if disc >= 0.0 {
        for s in [-1.0, 1.0] {
            let w = (-3.0 * x + s * disc.sqrt()) / 4.0;
            if w > 0.0 && w < 1.0 / y {
                pts.push(w);
            }
        }
    }
    pts.push(1.0 / y);
    pts.sort_by(|a, b| a.partial_cmp(b).unwrap());
    let mut roots = Vec::new();
    for k in 0..pts.len() - 1 {
        let (mut lo, mut hi) = (pts[k], pts[k + 1]);
        let (plo, phi) = (p(lo), p(hi));
        if plo == 0.0 && lo > 0.0 {
            roots.push(lo);
            continue;
        }
        if (plo < 0.0) == (phi < 0.0) {
            continue;
        }
        let rising = plo < 0.0;
        for _ in 0..2000 {
            let mid = 0.5 * (lo + hi);
            if mid <= lo || mid >= hi {
                break;
            }
            if (p(mid) < 0.0) == rising {
                lo = mid;
            } else {
                hi = mid;
            }
        }
        roots.push(0.5 * (lo + hi));
    }
    roots
}

/// Johnson inflow law with edgewise speed, `G(x, y) = (V_z + v)/v_h` (y ≥ 0).
pub fn johnson_g_ff(x: f64, y: f64) -> f64 {
    if y == 0.0 {
        return johnson_g(x);
    }
    let r5 = 5f64.sqrt();
    let (ja, jb, jc) = (r5 / 6.0, (4.0 * r5 - 3.0) / 6.0, 0.598);
    if x < 0.0 && 1.5 * y * y + (2.0 * x + 3.0).powi(2) < 1.0 {
        return x * (ja * x * x - jb + jc * y * y);
    }
    let roots = ff_momentum_roots(x, y);
    let v = if x > -1.5 {
        *roots.last().expect("a momentum root exists")
    } else {
        roots[0]
    };
    x + v
}

/// Blade-element `C_T(λ) = A − Bλ` by quadrature: returns `(A, B)`.
pub fn bet_ff_quadrature(sa: f64, theta0: f64, twist: f64, mu: f64) -> (f64, f64) {
    let g = [
        (0.5 - 0.5 * (0.6f64).sqrt(), 5.0 / 18.0),
        (0.5, 8.0 / 18.0),
        (0.5 + 0.5 * (0.6f64).sqrt(), 5.0 / 18.0),
    ];
    let (mut a, mut b) = (0.0, 0.0);
    for k in 0..8 {
        let s = (2.0 * std::f64::consts::PI * k as f64 / 8.0).sin();
        for &(r, w) in &g {
            let ut = r + mu * s;
            a += w * (theta0 + twist * r) * ut * ut / 8.0;
            b += w * ut / 8.0;
        }
    }
    (sa / 2.0 * a, sa / 2.0 * b)
}

/// Edgewise BEMT reference: `(T, v_i, P, Q)` for axial speed `v_c` and in-plane speed
/// `v_edge`. Falls back to the verifiers' axial [`bemt`] when `v_edge == 0`.
pub fn bemt_ff(
    rho: f64,
    omega: f64,
    theta0: f64,
    twist: f64,
    radius: f64,
    blades: u32,
    chord: f64,
    a: f64,
    cd0: f64,
    kappa: f64,
    v_c: f64,
    v_edge: f64,
) -> (f64, f64, f64, f64) {
    if v_edge == 0.0 {
        return bemt(
            rho, omega, theta0, twist, radius, blades, chord, a, cd0, kappa, v_c,
        );
    }
    if omega <= 0.0 || rho <= 0.0 {
        return (0.0, 0.0, 0.0, 0.0);
    }
    let sigma = f64::from(blades) * chord / (std::f64::consts::PI * radius);
    let area = std::f64::consts::PI * radius * radius;
    let vt = omega * radius;
    let (lc, mu) = (v_c / vt, v_edge / vt);
    let (ca, cb) = bet_ff_quadrature(sigma * a, theta0, twist, mu);
    if ca - cb * lc <= 0.0 {
        // VALIDATION CHANGE (2026-12-14): profile power kept, as in `bemt` above.
        let p0 = rho * area * vt.powi(3) * sigma * cd0 / 8.0;
        return (0.0, 0.0, p0, p0 / omega);
    }
    let lam_of = |ct: f64| {
        let lh = (ct / 2.0).sqrt();
        lh * johnson_g_ff(lc / lh, mu / lh)
    };
    let f = |ct: f64| ct - (ca - cb * lam_of(ct));
    let (mut lo, mut hi) = (0.0f64, ca - cb * lc);
    while f(hi) <= 0.0 {
        hi *= 2.0;
    }
    for _ in 0..3000 {
        let mid = 0.5 * (lo + hi);
        if mid <= lo || mid >= hi {
            break;
        }
        if f(mid) > 0.0 {
            hi = mid;
        } else {
            lo = mid;
        }
    }
    let lam = lam_of(0.5 * (lo + hi));
    let ct = ca - cb * lam;
    let t = ct * rho * area * vt * vt;
    let vi = (lam - lc) * vt;
    let p = t * (v_c + kappa * vi) + rho * area * vt.powi(3) * sigma * cd0 / 8.0;
    (t, vi, p, p / omega)
}

/// Independent flat-Earth 6-DOF right-hand side for models made of `derivatives`,
/// `propulsion_table`, `rotor` and `buoyancy` elements. `u` = effective control positions
/// (model order). The implicit α̇ dependence is solved by fixed-point/secant iteration on the
/// scalar α̇ (not by the crate's closed form).
pub fn ref_rhs(spec: &ModelSpec, env: &dyn Environment, x: &[f64], u: &[f64]) -> RefEval {
    let names: Vec<String> = spec.controls.iter().map(|c| c.name.clone()).collect();
    let m = spec.mass.mass;
    let ii = spec.mass.inertia;
    let jm: M3 = [
        [ii.ixx, -ii.ixy, -ii.ixz],
        [-ii.ixy, ii.iyy, -ii.iyz],
        [-ii.ixz, -ii.iyz, ii.izz],
    ];
    let jinv = inv3(&jm);
    let cg = spec.mass.cg_struct;
    let pos = [x[0], x[1], x[2]];
    let v = [x[3], x[4], x[5]];
    let q = [x[6], x[7], x[8], x[9]];
    let w = [x[10], x[11], x[12]];
    let cnb = dcm_nb(q);
    let cbn = tr(&cnb);
    let h = -pos[2];
    let atm = env.atmosphere(h);
    let pv = Vec3::new(pos[0], pos[1], pos[2]);
    let gv = env.gravity_ned(&pv);
    let g_ned = [gv.x, gv.y, gv.z];
    let wv = env.wind_ned(0.0, &pv);
    let wind_b = mv(&cbn, [wv.x, wv.y, wv.z]);
    let g_b = mv(&cbn, g_ned);
    let vr = sub(v, wind_b);
    let vt = norm(vr);
    let (alpha, beta) = if vt >= 1e-3 {
        (vr[2].atan2(vr[0]), (vr[1] / vt).asin())
    } else {
        (0.0, 0.0)
    };
    let qbar = 0.5 * atm.density * vt * vt;
    let mach = vt / atm.speed_of_sound;
    let _ = mach;

    // Forces/moments that do not depend on α̇, plus the α̇-dependent aero part as a closure.
    let mut f0 = [0.0; 3];
    let mut m0 = [0.0; 3];
    let mut thrust_sum = 0.0;
    // α̇ dependence: F(α̇) = f_ad * α̇, M(α̇) = m_ad * α̇
    let mut f_ad = [0.0; 3];
    let mut m_ad = [0.0; 3];
    let mut ad_lim = f64::INFINITY;
    let mut rate_clamped = false;
    for e in &spec.elements {
        match e {
            ElementSpec::Derivatives { derivatives, .. } => {
                if vt < 1e-3 {
                    continue;
                }
                let dm = derivatives;
                let rf = dm.reference.or(spec.reference).unwrap();
                let a = alpha.clamp(dm.validity.alpha[0], dm.validity.alpha[1]);
                let b = beta.clamp(dm.validity.beta[0], dm.validity.beta[1]);
                // RE-CHECK (D3): the crate now evaluates the rate terms at rates clamped to
                // ±validity.nondim_rate_max (docs/contracts/aero-table.md); the reference does
                // the same with its own clamp and records whether it was active.
                let rmax = dm.validity.nondim_rate_max;
                let clampr = |v: f64, act: &mut bool| {
                    if v.abs() > rmax {
                        *act = true;
                    }
                    v.max(-rmax).min(rmax)
                };
                let ph = clampr(w[0] * rf.b / (2.0 * vt), &mut rate_clamped);
                let qh = clampr(w[1] * rf.cbar / (2.0 * vt), &mut rate_clamped);
                let rh = clampr(w[2] * rf.b / (2.0 * vt), &mut rate_clamped);
                let mut cls = dm.CL0 + dm.CL_alpha * a;
                let (mut cd, mut cy, mut cl, mut cm, mut cn) = (0.0, 0.0, 0.0, 0.0, 0.0);
                for (cname, cdv) in &dm.controls {
                    let dl = u[names.iter().position(|n| n == cname).unwrap()];
                    cls += cdv.CL * dl;
                    cd += cdv.CD * dl;
                    cy += cdv.CY * dl;
                    cl += cdv.Cl * dl;
                    cm += cdv.Cm * dl;
                    cn += cdv.Cn * dl;
                }
                let clt = cls + dm.CL_q * qh;
                cd += dm.CD0 + dm.CD_alpha * a + dm.CD_k * cls * cls;
                cy += dm.CY_beta * b + dm.CY_p * ph + dm.CY_r * rh;
                cl += dm.Cl_beta * b + dm.Cl_p * ph + dm.Cl_r * rh;
                cm += dm.Cm0 + dm.Cm_alpha * a + dm.Cm_q * qh;
                cn += dm.Cn_beta * b + dm.Cn_p * ph + dm.Cn_r * rh;
                let qs = qbar * rf.s;
                let (sa, ca) = alpha.sin_cos(); // true α for the axis transform
                let lift = qs * clt;
                let drag = qs * cd;
                let fa = [-drag * ca + lift * sa, qs * cy, -drag * sa - lift * ca];
                let r = d(sub(rf.moment_ref_struct, cg));
                let ma = add(
                    [qs * rf.b * cl, qs * rf.cbar * cm, qs * rf.b * cn],
                    cross(r, fa),
                );
                f0 = add(f0, fa);
                m0 = add(m0, ma);
                // α̇ terms: ΔCL = CL_α̇ α̇ c̄/(2V), ΔCm = Cm_α̇ α̇ c̄/(2V)
                let k = qs * rf.cbar / (2.0 * vt);
                let dfa = [k * dm.CL_alphadot * sa, 0.0, -k * dm.CL_alphadot * ca];
                let dma = add([0.0, k * rf.cbar * dm.Cm_alphadot, 0.0], cross(r, dfa));
                f_ad = add(f_ad, dfa);
                m_ad = add(m_ad, dma);
                // |α̇̂| = |α̇|c̄/(2V) ≤ rmax ⇔ |α̇| ≤ rmax·2V/c̄ (RE-CHECK, D3)
                ad_lim = ad_lim.min(rmax * 2.0 * vt / rf.cbar);
            }
            ElementSpec::PropulsionTable {
                table,
                throttle_controls,
                ..
            } => {
                for en in &table.engines {
                    let cname = throttle_controls
                        .get(&en.id)
                        .cloned()
                        .unwrap_or_else(|| "throttle".into());
                    let thr = u[names.iter().position(|n| *n == cname).unwrap()];
                    let ax: [&[f64]; 3] = [&en.axes.throttle, &en.axes.airspeed, &en.axes.altitude];
                    let qx = [thr, vt, h];
                    let (t, _) = interp(&ax, &en.thrust, &qx);
                    let ub = d(en.thrust_axis_struct);
                    let ub = scl(ub, 1.0 / norm(ub));
                    let r = d(sub(en.position_struct, cg));
                    let f = scl(ub, t);
                    f0 = add(f0, f);
                    m0 = add(m0, cross(r, f));
                    if let Some(tq) = &en.torque {
                        let (qv, _) = interp(&ax, tq, &qx);
                        m0 = add(m0, scl(ub, qv));
                    }
                    thrust_sum += t;
                }
            }
            ElementSpec::Rotor(rs) => {
                let ub = d(rs.axis_struct);
                let ub = scl(ub, 1.0 / norm(ub));
                let r = d(sub(rs.hub_struct, cg));
                let s = match rs.rotation {
                    RotationSense::RightHanded => 1.0,
                    RotationSense::LeftHanded => -1.0,
                };
                let om = getp(&rs.omega, &names, u);
                let th0 = getp(&rs.collective, &names, u);
                let vhub = add(vr, cross(w, r));
                let vc = dot(vhub, ub);
                // IMPLEMENTER CHANGE (R2 resolution): edgewise speed passed to `bemt_ff`
                let ve = norm(sub(vhub, scl(ub, vc)));
                let (t, _vi, _p, qq) = bemt_ff(
                    atm.density,
                    om,
                    th0,
                    rs.twist,
                    rs.radius,
                    rs.blades,
                    rs.chord,
                    rs.lift_slope,
                    rs.cd0,
                    rs.kappa,
                    vc,
                    ve,
                );
                let f = scl(ub, t);
                f0 = add(f0, f);
                // reaction torque on the airframe opposes the rotor's spin vector s·Ω·u
                m0 = add(m0, add(cross(r, f), scl(ub, -s * qq)));
                if rs.polar_inertia > 0.0 && om > 0.0 {
                    let hr = scl(ub, rs.polar_inertia * om * s);
                    m0 = sub(m0, cross(w, hr));
                }
                thrust_sum += t;
            }
            ElementSpec::Buoyancy(bs) => {
                // Archimedes: F = −ρ Vol g (opposite to gravity), at the centre of buoyancy
                let f = scl(g_b, -atm.density * bs.volume);
                let r = d(sub(bs.center_struct, cg));
                f0 = add(f0, f);
                m0 = add(m0, cross(r, f));
            }
            ElementSpec::AeroTable { .. } => panic!("reference RHS does not cover aero tables"),
            ElementSpec::AeroBuildup { .. } => {
                panic!("reference RHS does not cover aero build-ups")
            }
        }
    }
    let jw = mv(&jm, w);
    // v̇_b and the α̇ it implies, as a function of a trial α̇
    let eff = |ad: f64| ad.max(-ad_lim).min(ad_lim);
    let accel = |ad: f64| -> V3 {
        let f = add(f0, scl(f_ad, eff(ad)));
        sub(add(scl(f, 1.0 / m), g_b), cross(w, v))
    };
    let alpha_dot_of = |vd: V3| -> f64 {
        // air-relative acceleration with a constant NED wind: d/dt(C_bn w) = −ω × (C_bn w)
        let vrd = add(vd, cross(w, wind_b));
        (vr[0] * vrd[2] - vr[2] * vrd[0]) / (vr[0] * vr[0] + vr[2] * vr[2])
    };
    let uw2 = vr[0] * vr[0] + vr[2] * vr[2];
    let mut ad = 0.0;
    if vt >= 1e-3 && uw2 > 1e-6 {
        // secant iteration on g(a) = alpha_dot_of(accel(a)) − a (linear ⇒ converges in 1 step)
        let g = |a: f64| alpha_dot_of(accel(a)) - a;
        let (mut a0, mut a1) = (0.0, 1.0);
        let (mut g0, mut g1) = (g(a0), g(a1));
        for _ in 0..50 {
            if (g1 - g0).abs() < f64::MIN_POSITIVE {
                break;
            }
            let a2 = a1 - g1 * (a1 - a0) / (g1 - g0);
            a0 = a1;
            g0 = g1;
            a1 = a2;
            g1 = g(a1);
            if g1.abs() <= 1e-15 * (1.0 + a1.abs()) {
                break;
            }
        }
        ad = a1;
        if ad.abs() > ad_lim || g(ad).abs() > 1e-14 * (1.0 + ad.abs()) {
            // RE-CHECK (D3): with the clamp active g is piecewise linear; the secant root of
            // the unclamped line is not a root. Bracket and bisect g (strictly decreasing
            // when the apparent-mass ratio k < 1) to adjacent floating-point numbers.
            let (mut lo, mut hi) = (-1.0f64, 1.0f64);
            while g(lo) <= 0.0 {
                lo *= 2.0;
            }
            while g(hi) >= 0.0 {
                hi *= 2.0;
            }
            for _ in 0..3000 {
                let mid = 0.5 * (lo + hi);
                if mid <= lo || mid >= hi {
                    break;
                }
                if g(mid) > 0.0 {
                    lo = mid;
                } else {
                    hi = mid;
                }
            }
            ad = 0.5 * (lo + hi);
        }
        rate_clamped |= ad.abs() > ad_lim;
    }
    let force = add(f0, scl(f_ad, eff(ad)));
    let moment = add(m0, scl(m_ad, eff(ad)));
    let vdot = accel(ad);
    let wdot = mv(&jinv, sub(moment, cross(w, jw)));
    let pdot = mv(&cnb, v);
    let qd = [
        0.5 * (-w[0] * q[1] - w[1] * q[2] - w[2] * q[3]),
        0.5 * (w[0] * q[0] + w[2] * q[2] - w[1] * q[3]),
        0.5 * (w[1] * q[0] - w[2] * q[1] + w[0] * q[3]),
        0.5 * (w[2] * q[0] + w[1] * q[1] - w[0] * q[2]),
    ];
    let vrd = add(vdot, cross(w, wind_b));
    let mut xdot = [0.0; 13];
    xdot[0..3].copy_from_slice(&pdot);
    xdot[3..6].copy_from_slice(&vdot);
    xdot[6..10].copy_from_slice(&qd);
    xdot[10..13].copy_from_slice(&wdot);
    let jinv_n = jinv
        .iter()
        .map(|r| r.iter().map(|v| v.abs()).sum::<f64>())
        .fold(0.0, f64::max);
    let sv = norm(force) / m + norm(g_b) + norm(w) * norm(v);
    let sw = jinv_n * (norm(moment) + norm(w) * norm(jw));
    let sq = norm(w) * 2.0;
    let mut scale = [0.0; 13];
    for i in 0..3 {
        scale[i] = norm(v);
        scale[3 + i] = sv;
        scale[10 + i] = sw;
    }
    for i in 6..10 {
        scale[i] = sq;
    }
    RefEval {
        xdot,
        alpha,
        beta,
        airspeed: vt,
        alpha_dot: ad,
        force_b: force,
        moment_b: moment,
        specific_force: scl(force, 1.0 / m),
        v_rel: vr,
        v_rel_dot: vrd,
        scale,
        thrust_sum,
        rate_clamped,
    }
}

/// Deterministic PRNG (SplitMix64) so the tests are reproducible without extra dependencies.
pub struct Rng(pub u64);
impl Rng {
    pub fn next_u64(&mut self) -> u64 {
        self.0 = self.0.wrapping_add(0x9E37_79B9_7F4A_7C15);
        let mut z = self.0;
        z = (z ^ (z >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
        z = (z ^ (z >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
        z ^ (z >> 31)
    }
    /// Uniform in [a, b).
    pub fn u(&mut self, a: f64, b: f64) -> f64 {
        let x = (self.next_u64() >> 11) as f64 / (1u64 << 53) as f64;
        a + (b - a) * x
    }
}

/// Random symmetric positive-definite inertia satisfying the triangle inequality, with all
/// products non-zero: principal moments rotated by a random 3-2-1 rotation. Returns
/// (ixx, iyy, izz, ixy, ixz, iyz) in the positive-product convention.
pub fn random_inertia(rng: &mut Rng) -> [f64; 6] {
    let i1 = rng.u(500.0, 2000.0);
    let i2 = rng.u(800.0, 3000.0);
    let i3 = rng.u((i1 - i2).abs() + 100.0, i1 + i2 - 100.0);
    let r = dcm_nb(quat321(
        rng.u(-1.0, 1.0),
        rng.u(-0.7, 0.7),
        rng.u(-2.0, 2.0),
    ));
    let mut j = [[0.0; 3]; 3];
    let p = [i1, i2, i3];
    for a in 0..3 {
        for b in 0..3 {
            j[a][b] = (0..3).map(|k| r[a][k] * p[k] * r[b][k]).sum();
        }
    }
    [j[0][0], j[1][1], j[2][2], -j[0][1], -j[0][2], -j[1][2]]
}
