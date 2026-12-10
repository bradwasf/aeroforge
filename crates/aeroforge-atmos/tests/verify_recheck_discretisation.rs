//! Independent re-check of the D1 fix (Dryden discretisation), verifier's tests.
//!
//! The crate's private discretiser `src/linear.rs` is compiled into this test unchanged (via
//! `#[path]`), so the matrices the generator uses can be compared entry by entry with an
//! independent oracle. References come from `validation/scripts/recheck_dryden_oracle.py`
//! (mpmath, 150 digits, stable to < 1e-30 against 200 digits). It uses a different method:
//! * `expm`, the continuous Lyapunov equation solved by Kronecker LU, and `Qd = P − ΦPΦᵀ`;
//! * a cross-check against Van Loan's block exponential;
//! * closed forms for the first-order channel.
//!
//! The state-space matrices in the reference file are the documented realisation
//! (`turbulence.rs` module docs and `second_order`) with σ = 1 and rate gain 1. The test
//! `public_generator_equals_documented_realisation` shows that the public generator uses exactly
//! these matrices.
//!
//! Tolerances are fixed before running (see `validation/reports/atmosphere-verification.md`,
//! "Re-check of fixes", expectations E1–E3).

#![allow(dead_code)]

mod error {
    pub use aeroforge_atmos::error::{AtmosError, Result};
}

#[path = "../src/linear.rs"]
mod linear;

#[allow(dead_code, clippy::type_complexity)]
mod data {
    include!("data/recheck_dryden_reference.rs");
}

use aeroforge_atmos::turbulence::{DrydenParams, DrydenTurbulence};
use aeroforge_core::units::FT;
use nalgebra::DMatrix;
use rand::{RngExt, SeedableRng};
use rand_chacha::ChaCha8Rng;
use rand_distr::StandardNormal;

fn mat(n: usize, v: &[f64]) -> DMatrix<f64> {
    DMatrix::from_row_slice(v.len() / n, n, v)
}

fn norm1(m: &DMatrix<f64>) -> f64 {
    m.column_iter()
        .map(|c| c.iter().map(|x| x.abs()).sum::<f64>())
        .fold(0.0, f64::max)
}

/// `X + D X + X Dᵀ + D X Dᵀ` (= Φ X Φᵀ with Φ = I + D, without forming I + D).
fn cong(d: &DMatrix<f64>, x: &DMatrix<f64>) -> DMatrix<f64> {
    let dx = d * x;
    x + &dx + x * d.transpose() + &dx * d.transpose()
}

/// `Σ_{m≥0} Φᵐ E Φᵐᵀ`, `Φ = I + D`, by doubling. Used only for the *small* correction
/// `P_chain − P_ref`, so its own relative accuracy (≈ 1e-8 at worst) does not matter.
fn lyap_sum(d: &DMatrix<f64>, e: &DMatrix<f64>) -> DMatrix<f64> {
    let n = d.nrows();
    let eye = DMatrix::<f64>::identity(n, n);
    let (mut s, mut dt) = (e.clone(), d.clone());
    for _ in 0..400 {
        if norm1(&(&eye + &dt)) <= 1e-14 {
            return s;
        }
        s = &s + cong(&dt, &s);
        dt = 2.0 * &dt + &dt * &dt;
    }
    panic!("lyap_sum did not converge");
}

/// `Φᵏ − I` for `Φ = I + D` by binary powering in the `Φ − I` form.
fn pow_minus_i(d: &DMatrix<f64>, mut k: u64) -> DMatrix<f64> {
    let n = d.nrows();
    let mut r = DMatrix::<f64>::zeros(n, n);
    let mut b = d.clone();
    while k > 0 {
        if k & 1 == 1 {
            r = &r + &b + &r * &b;
        }
        b = 2.0 * &b + &b * &b;
        k >>= 1;
    }
    r
}

fn quad(c: &[f64], p: &DMatrix<f64>) -> f64 {
    let n = c.len();
    let mut v = 0.0;
    for i in 0..n {
        for j in 0..n {
            v += c[i] * p[(i, j)] * c[j];
        }
    }
    v
}

#[test]
fn discretisation_matches_high_precision_oracle() {
    // E1 tolerances (fixed before running):
    //   D:     |ΔDᵢⱼ| ≤ 1e-13·|D_refᵢⱼ| + 1e-15·min(1, maxₖ|D_refᵢₖ|); structural zeros exact.
    //   GGᵀ, P∞, √P∞√P∞ᵀ: |Δᵢⱼ| ≤ 1e-13·√(Xᵢᵢ Xⱼⱼ).
    //   Chain actually simulated (x ← x + Dx + Gz with the f64 D, G): output variances within
    //   1e-12 relative of the exact value; output autocovariance at k·dt ≈ 0.5 T and 2 T within
    //   1e-11·Var.
    // Justification: the implementer claims a few ε per operation with no dt/T amplification
    // (≤ ~30 doublings, ≤ 60 operations per entry → ≲ 1e-14); 1e-13 leaves a margin of ~10, and the
    // chain bound allows a further ×10 for the Lyapunov sum (Σ Φᵐ E Φᵐᵀ ≲ (|E|/|Qd|)·P).
    let mut worst = [0.0f64; 6]; // D, GGᵀ, P, √P√Pᵀ, chain var, chain lag
    let mut worst_own_entry_qd = 0.0f64;
    let mut worst_trunc = 0.0f64;
    for case in data::CASES {
        let n = case.n;
        let a = mat(n, case.a_dt);
        let q = mat(n, case.q_dt);
        let tag = format!("{} r={:e} r_r={:e}", case.kind, case.r, case.r_r);
        let got = linear::discretise(&a, &q).unwrap_or_else(|e| panic!("{tag}: {e}"));
        let d_ref = mat(n, case.d);
        let qd_ref = mat(n, case.qd);
        let p_ref = mat(n, case.p);
        let c = mat(n, case.c);
        worst_trunc = worst_trunc.max(case.trunc_rel_q).max(case.trunc_rel_d);

        // ---- D = Φ − I
        for i in 0..n {
            let row = (0..n).map(|k| d_ref[(i, k)].abs()).fold(0.0, f64::max);
            for j in 0..n {
                let (g, r) = (got.phi_minus_i[(i, j)], d_ref[(i, j)]);
                if r == 0.0 {
                    assert!(g == 0.0, "{tag}: structural zero D[{i},{j}] = {g:e}");
                    continue;
                }
                let tol = 1e-13 * r.abs() + 1e-15 * row.min(1.0);
                assert!((g - r).abs() <= tol, "{tag}: D[{i},{j}] {g:e} vs {r:e}");
                worst[0] = worst[0].max((g - r).abs() / (r.abs() + 1e-2 * row.min(1.0)));
            }
        }
        // ---- factors finite; G Gᵀ = Qd and √P √Pᵀ = P entry by entry
        assert!(got.noise_sqrt.iter().all(|x| x.is_finite()), "{tag}: G");
        assert!(got.p_inf_sqrt.iter().all(|x| x.is_finite()), "{tag}: √P");
        let ggt = &got.noise_sqrt * got.noise_sqrt.transpose();
        let ssp = &got.p_inf_sqrt * got.p_inf_sqrt.transpose();
        for (k, (x, r)) in [(&ggt, &qd_ref), (&got.p_inf, &p_ref), (&ssp, &p_ref)]
            .into_iter()
            .enumerate()
        {
            for i in 0..n {
                for j in 0..n {
                    let scale = (r[(i, i)] * r[(j, j)]).sqrt();
                    let err = (x[(i, j)] - r[(i, j)]).abs() / scale;
                    assert!(
                        err <= 1e-13,
                        "{tag}: matrix {k} [{i},{j}] {:e} vs {:e} ({err:e})",
                        x[(i, j)],
                        r[(i, j)]
                    );
                    worst[1 + k] = worst[1 + k].max(err);
                    if k == 0 && r[(i, j)] != 0.0 {
                        worst_own_entry_qd =
                            worst_own_entry_qd.max((x[(i, j)] - r[(i, j)]).abs() / r[(i, j)].abs());
                    }
                }
            }
        }
        // ---- stationary statistics of the chain actually simulated
        // P_chain = P_ref + Δ,  Δ = Σ Φᵐ E Φᵐᵀ,
        // E = (GGᵀ − Qd_ref) + ΔD P + P ΔDᵀ + ΔD P Dᵀ + D_ref P ΔDᵀ   (ΔD = D − D_ref).
        let dd = &got.phi_minus_i - &d_ref;
        let e = (&ggt - &qd_ref)
            + &dd * &p_ref
            + &p_ref * dd.transpose()
            + &dd * &p_ref * got.phi_minus_i.transpose()
            + &d_ref * &p_ref * dd.transpose();
        let p_chain = &p_ref + lyap_sum(&got.phi_minus_i, &e);
        for o in 0..c.nrows() {
            let co: Vec<f64> = (0..n).map(|j| c[(o, j)]).collect();
            let v = quad(&co, &p_chain);
            let err = (v - case.var[o]).abs() / case.var[o];
            assert!(
                err <= 1e-12,
                "{tag}: output {o} chain variance {v:e} vs {:e} ({err:e})",
                case.var[o]
            );
            worst[4] = worst[4].max(err);
            for (k, refs) in case.lags {
                let phik = pow_minus_i(&got.phi_minus_i, *k) + DMatrix::identity(n, n);
                let cov = quad_lag(&co, &(phik * &p_chain));
                let err = (cov - refs[o]).abs() / case.var[o];
                assert!(
                    err <= 1e-11,
                    "{tag}: output {o} lag {k}: {cov:e} vs {:e} ({err:e})",
                    refs[o]
                );
                worst[5] = worst[5].max(err);
            }
        }
    }
    println!(
        "{} cases. Worst: D {:.2e} (rel., row floor), GGᵀ−Qd {:.2e}, P∞ {:.2e}, √P√Pᵀ {:.2e} \
         (rel. √(XᵢᵢXⱼⱼ)); chain variance {:.2e} rel., chain autocovariance {:.2e}·Var; \
         GGᵀ−Qd relative to its own entry {:.2e}; truncation bound {:.2e}",
        data::CASES.len(),
        worst[0],
        worst[1],
        worst[2],
        worst[3],
        worst[4],
        worst[5],
        worst_own_entry_qd,
        worst_trunc
    );
    // E2: rigorous entrywise truncation bound (oracle script) ≤ 1e-25.
    assert!(worst_trunc <= 1e-25, "truncation bound {worst_trunc:e}");
}

/// `cᵀ M c` for a non-symmetric `M` (lagged covariance `Φᵏ P`).
fn quad_lag(c: &[f64], m: &DMatrix<f64>) -> f64 {
    quad(c, m)
}

// ------------------------------------------------------------------------------------------
// The public generator uses exactly the documented realisation.

/// Documented realisation (turbulence.rs module docs), written out independently from the
/// docs: `(A·dt, BBᵀ·dt, C)`.
fn realisation(kind: &str, sigma: f64, r: f64, rate: Option<(f64, f64)>) -> [DMatrix<f64>; 3] {
    let s3 = 3f64.sqrt();
    let (c1, c2) = (sigma * (1.0 - s3), sigma * s3);
    match (kind, rate) {
        ("first", _) => [
            DMatrix::from_element(1, 1, -r),
            DMatrix::from_element(1, 1, 2.0 * r),
            DMatrix::from_element(1, 1, sigma),
        ],
        (_, None) => [
            DMatrix::from_row_slice(2, 2, &[-r, r, 0.0, -r]),
            DMatrix::from_row_slice(2, 2, &[0.0, 0.0, 0.0, r]),
            DMatrix::from_row_slice(1, 2, &[c1, c2]),
        ],
        (_, Some((rr, gain))) if rr <= r => [
            DMatrix::from_row_slice(
                3,
                3,
                &[-r, r, 0.0, 0.0, -r, 0.0, (1.0 - s3) * rr, s3 * rr, -rr],
            ),
            DMatrix::from_row_slice(3, 3, &[0.0, 0.0, 0.0, 0.0, r, 0.0, 0.0, 0.0, 0.0]),
            DMatrix::from_row_slice(2, 3, &[c1, c2, 0.0, gain * c1, gain * c2, -sigma * gain]),
        ],
        (_, Some((rr, gain))) => [
            DMatrix::from_row_slice(
                3,
                3,
                &[
                    -r,
                    r,
                    0.0,
                    0.0,
                    -r,
                    0.0,
                    (s3 - 1.0) * r,
                    (1.0 - 2.0 * s3) * r,
                    -rr,
                ],
            ),
            DMatrix::from_row_slice(3, 3, &[0.0, 0.0, 0.0, 0.0, r, s3 * r, 0.0, s3 * r, 3.0 * r]),
            DMatrix::from_row_slice(2, 3, &[c1, c2, 0.0, 0.0, 0.0, sigma * gain]),
        ],
    }
}

/// Re-implementation of one channel from the documented stepping rule
/// `x ← x + (D x + G z)` and `x₀ = √P∞ z₀`.
struct Ch {
    d: DMatrix<f64>,
    g: DMatrix<f64>,
    c: DMatrix<f64>,
    x: Vec<f64>,
}

impl Ch {
    fn new(m: [DMatrix<f64>; 3], rng: &mut ChaCha8Rng) -> Self {
        let disc = linear::discretise(&m[0], &m[1]).unwrap();
        let n = m[0].nrows();
        let z: Vec<f64> = (0..n).map(|_| rng.sample(StandardNormal)).collect();
        let x = (0..n)
            .map(|r| (0..n).map(|k| disc.p_inf_sqrt[(r, k)] * z[k]).sum())
            .collect();
        Self {
            d: disc.phi_minus_i,
            g: disc.noise_sqrt,
            c: m[2].clone(),
            x,
        }
    }
    fn step(&mut self, rng: &mut ChaCha8Rng) {
        let n = self.x.len();
        let z: Vec<f64> = (0..n).map(|_| rng.sample(StandardNormal)).collect();
        let new: Vec<f64> = (0..n)
            .map(|r| {
                let mut dx = 0.0;
                for k in 0..n {
                    dx += self.d[(r, k)] * self.x[k] + self.g[(r, k)] * z[k];
                }
                self.x[r] + dx
            })
            .collect();
        self.x = new;
    }
    fn out(&self, i: usize) -> f64 {
        (0..self.x.len()).map(|k| self.c[(i, k)] * self.x[k]).sum()
    }
}

#[test]
fn public_generator_equals_documented_realisation() {
    // E3: the public generator's samples must equal those of the documented realisation,
    // discretised by the same `linear.rs` and driven by the documented draw order (u, p, w, v),
    // to ≤ 1e-12·σ over 2000 steps (bitwise expected). Configurations cover the former D1 case,
    // both rate-state regimes for q and r, and the extreme stiffness ratios.
    let pi = std::f64::consts::PI;
    let l1750 = 1750.0 * FT;
    let configs = [
        // (σ, L, b, V, dt)
        ([1.0, 1.0, 1.0], [l1750; 3], 10.0, 12.0, 1e-3), // former D1; q, r: e-form
        ([1.5, 2.0, 0.7], [10.0, 10.0, 10.0], 40.0, 50.0, 0.01), // q, r: ζ-form
        ([1.0, 1.0, 1.0], [100.0, 100.0, 100.0], 90.0, 50.0, 0.01), // q ζ, r e
        ([1.0, 1.0, 1.0], [1e-3; 3], 1e7, 100.0, 0.01),  // T_r/T ≈ 1e10
        ([1.0, 1.0, 1.0], [1e7; 3], 1e-3, 100.0, 0.01),  // T_r/T ≈ 1e-10
        ([1.3, 0.9, 1.1], [l1750; 3], 1.0, 533.4, 1e-5), // dt/T = 1e-8
    ];
    for (sig, len, b, v, dt) in configs {
        let params = DrydenParams::new(sig, len, Some(b)).unwrap();
        let mut gen_ = DrydenTurbulence::new(params, v, dt, 77).unwrap();
        let mut rng = ChaCha8Rng::seed_from_u64(77);
        rng.set_stream(0);
        let step = v * dt;
        let rb = step / b;
        let mut u = Ch::new(realisation("first", sig[0], step / len[0], None), &mut rng);
        let mut p = Ch::new(
            realisation("first", params.sigma_p().unwrap(), pi / 4.0 * rb, None),
            &mut rng,
        );
        let mut w = Ch::new(
            realisation(
                "second",
                sig[2],
                step / len[2],
                Some((pi / 4.0 * rb, pi / (4.0 * b))),
            ),
            &mut rng,
        );
        let mut vv = Ch::new(
            realisation(
                "second",
                sig[1],
                step / len[1],
                Some((pi / 3.0 * rb, -pi / (3.0 * b))),
            ),
            &mut rng,
        );
        let sp = gen_.stationary_std();
        let scale = [
            sig[0],
            sig[1],
            sig[2],
            sp.rates.unwrap().x,
            sp.rates.unwrap().y,
            sp.rates.unwrap().z,
        ];
        let mut maxdev = 0.0f64;
        for k in 0..2000 {
            let s = if k == 0 {
                gen_.current()
            } else {
                u.step(&mut rng);
                p.step(&mut rng);
                w.step(&mut rng);
                vv.step(&mut rng);
                gen_.step()
            };
            let rates = s.rates.unwrap();
            let got = [
                s.velocity.x,
                s.velocity.y,
                s.velocity.z,
                rates.x,
                rates.y,
                rates.z,
            ];
            let mine = [u.out(0), vv.out(0), w.out(0), p.out(0), w.out(1), vv.out(1)];
            for i in 0..6 {
                let dev = (got[i] - mine[i]).abs() / scale[i];
                maxdev = maxdev.max(dev);
                assert!(
                    dev <= 1e-12,
                    "σ={sig:?} L={len:?} b={b} V={v} dt={dt} step {k} output {i}: {} vs {}",
                    got[i],
                    mine[i]
                );
            }
        }
        println!("L={:e} b={b} V={v} dt={dt}: max |Δ|/σ = {maxdev:e}", len[0]);
    }
}
