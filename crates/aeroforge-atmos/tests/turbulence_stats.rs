//! Statistical verification of the Dryden generator against MIL-F-8785C §3.7.1.2 / §3.7.5.
//!
//! Setup: σ = (1.5, 2.0, 1.0) m/s, L = (80, 40, 20) m, b = 10 m, V = 40 m/s, dt = 0.01 s,
//! N = 2²² samples (≈ 41 900 s of flight, > 20 000 longitudinal correlation times).
//!
//! Reference spectra are the MIL-F-8785C formulas, re-typed here independently of the library,
//! mapped to time by Taylor's hypothesis (Φ_t(ω) = Φ(ω/V)/V, one-sided) and folded for sampling:
//! the sampled sequence has one-sided PSD `G_d(f) = Σ_k G(|f + k fs|)`, `G(f) = 2π Φ_t(2πf)`.
//!
//! Tolerances (fixed before running; all checks use 5 standard errors):
//! * variance of u, v, w, p: the standard error of `ŝ² = (1/N) Σ x²` for a zero-mean Gaussian
//!   process is `sqrt((2/N) Σ_k R(k dt)²)` with the analytic autocovariances
//!   R_u = σ²e^{−τ/T}, R_{v,w} = σ²(1 − τ/(2T))e^{−τ/T} (derived in docs/modules/atmosphere.md);
//! * variance of q, r: reference σ² from numerical quadrature of Φ_q, Φ_r (Simpson, 200 000
//!   panels after the substitution ω = tan θ / T, accuracy ≪ 1e-6); standard error estimated by
//!   batch means (64 batches of 65 536 samples, each ≫ the 1 s correlation time);
//! * Welch PSD (Hann window, 4096-sample segments, 50 % overlap, K segments): each segment
//!   periodogram at a bin has relative standard deviation 1 (χ²₂); counting conservatively only
//!   K/2 segments as independent, a single bin has relative standard error 1/√(K/2), plus a 1 %
//!   allowance for window (main-lobe) bias, which for these spectra is ≲ 1/j² at bin j ≥ 16
//!   (second moment of the Hann power kernel = 1/3 bin²; |G''/G| ≤ 6/f²);
//!   band averages over 65 adjacent bins count only every other bin as independent:
//!   relative standard error 1/√(K/2 · 65/2), plus 0.5 % bias allowance.

use aeroforge_atmos::turbulence::{DrydenParams, DrydenTurbulence};
use std::f64::consts::PI;

const SIGMA: [f64; 3] = [1.5, 2.0, 1.0];
const LEN: [f64; 3] = [80.0, 40.0, 20.0];
const SPAN: f64 = 10.0;
const V: f64 = 40.0;
const DT: f64 = 0.01;
const N_LOG2: u32 = 22;
const NSEG: usize = 4096;

// ---------- reference spectra (MIL-F-8785C), spatial Ω in rad/m, one-sided ----------
fn phi_first(sigma: f64, l: f64, om: f64) -> f64 {
    sigma * sigma * (2.0 * l / PI) / (1.0 + (l * om).powi(2))
}
fn phi_second(sigma: f64, l: f64, om: f64) -> f64 {
    let x = (l * om).powi(2);
    sigma * sigma * (l / PI) * (1.0 + 3.0 * x) / (1.0 + x).powi(2)
}
fn phi_p(om: f64) -> f64 {
    let (sw, lw, b) = (SIGMA[2], LEN[2], SPAN);
    sw * sw / lw * 0.8 * (PI * lw / (4.0 * b)).powf(1.0 / 3.0) / (1.0 + (4.0 * b * om / PI).powi(2))
}
fn phi_q(om: f64) -> f64 {
    om * om / (1.0 + (4.0 * SPAN * om / PI).powi(2)) * phi_second(SIGMA[2], LEN[2], om)
}
fn phi_r(om: f64) -> f64 {
    om * om / (1.0 + (3.0 * SPAN * om / PI).powi(2)) * phi_second(SIGMA[1], LEN[1], om)
}
/// Spatial PSD of channel c (0..6 = u, v, w, p, q, r).
fn phi_spatial(c: usize, om: f64) -> f64 {
    match c {
        0 => phi_first(SIGMA[0], LEN[0], om),
        1 => phi_second(SIGMA[1], LEN[1], om),
        2 => phi_second(SIGMA[2], LEN[2], om),
        3 => phi_p(om),
        4 => phi_q(om),
        _ => phi_r(om),
    }
}
/// One-sided temporal PSD per rad/s.
fn phi_t(c: usize, w: f64) -> f64 {
    phi_spatial(c, w / V) / V
}
/// One-sided PSD per Hz of the sampled sequence (aliased). All six spectra decay at least as
/// 1/f², so truncating the alias sum at |k| ≤ M leaves a relative error ≲ 1/(4M) = 5e-5 (M = 5000)
/// even at the Nyquist frequency, negligible against the ≥ 0.5 % tolerances below.
fn g_sampled(c: usize, f: f64) -> f64 {
    let fs = 1.0 / DT;
    let mut s = 0.0;
    for k in -5_000i64..=5_000 {
        let fk = (f + k as f64 * fs).abs();
        s += 2.0 * PI * phi_t(c, 2.0 * PI * fk);
    }
    s
}
/// ∫₀^∞ Φ_t(ω) dω by Simpson's rule after ω = tan(θ)/T (T a channel time scale).
fn variance_quadrature(c: usize, t: f64) -> f64 {
    let n = 200_000;
    let h = (PI / 2.0) / n as f64;
    let f = |th: f64| {
        if th >= PI / 2.0 {
            // limit: Φ_t ~ C/ω² ⇒ integrand → C·T (finite); evaluate just inside.
            let th2 = PI / 2.0 - 1e-9;
            return phi_t(c, th2.tan() / t) / (t * th2.cos().powi(2));
        }
        phi_t(c, th.tan() / t) / (t * th.cos().powi(2))
    };
    let mut s = f(0.0) + f(PI / 2.0);
    for i in 1..n {
        s += f(i as f64 * h) * if i % 2 == 1 { 4.0 } else { 2.0 };
    }
    s * h / 3.0
}

// ---------- minimal radix-2 FFT (independent of the library) ----------
fn fft(re: &mut [f64], im: &mut [f64]) {
    let n = re.len();
    let mut j = 0;
    for i in 1..n {
        let mut bit = n >> 1;
        while j & bit != 0 {
            j ^= bit;
            bit >>= 1;
        }
        j |= bit;
        if i < j {
            re.swap(i, j);
            im.swap(i, j);
        }
    }
    let mut len = 2;
    while len <= n {
        let ang = -2.0 * PI / len as f64;
        let (wr, wi) = (ang.cos(), ang.sin());
        for start in (0..n).step_by(len) {
            let (mut cr, mut ci) = (1.0, 0.0);
            for k in 0..len / 2 {
                let a = start + k;
                let b = a + len / 2;
                let tr = re[b] * cr - im[b] * ci;
                let ti = re[b] * ci + im[b] * cr;
                re[b] = re[a] - tr;
                im[b] = im[a] - ti;
                re[a] += tr;
                im[a] += ti;
                let ncr = cr * wr - ci * wi;
                ci = cr * wi + ci * wr;
                cr = ncr;
            }
        }
        len <<= 1;
    }
}

struct Welch {
    window: Vec<f64>,
    buf: Vec<f64>,
    filled: usize,
    acc: Vec<f64>,
    segments: usize,
}

impl Welch {
    fn new() -> Self {
        let window = (0..NSEG)
            .map(|n| (PI * n as f64 / NSEG as f64).sin().powi(2))
            .collect();
        Self {
            window,
            buf: vec![0.0; NSEG],
            filled: 0,
            acc: vec![0.0; NSEG / 2],
            segments: 0,
        }
    }
    fn push(&mut self, x: f64) {
        self.buf[self.filled] = x;
        self.filled += 1;
        if self.filled == NSEG {
            let mut re: Vec<f64> = self
                .buf
                .iter()
                .zip(&self.window)
                .map(|(x, w)| x * w)
                .collect();
            let mut im = vec![0.0; NSEG];
            fft(&mut re, &mut im);
            for j in 0..NSEG / 2 {
                self.acc[j] += re[j] * re[j] + im[j] * im[j];
            }
            self.segments += 1;
            // 50 % overlap: keep the second half as the first half of the next segment.
            self.buf.copy_within(NSEG / 2.., 0);
            self.filled = NSEG / 2;
        }
    }
    /// One-sided PSD estimate per Hz at bin j.
    fn psd(&self, j: usize) -> f64 {
        let fs = 1.0 / DT;
        let wss: f64 = self.window.iter().map(|w| w * w).sum();
        2.0 * self.acc[j] / (self.segments as f64 * fs * wss)
    }
}

fn analytic_var_se(n: usize, r: impl Fn(f64) -> f64, t: f64) -> f64 {
    // sqrt((2/N) Σ_{k=-∞}^{∞} R(k dt)²), truncated where e^{-2τ/T} < 1e-20.
    let kmax = (25.0 * t / DT) as i64;
    let mut s = r(0.0).powi(2);
    for k in 1..=kmax {
        s += 2.0 * r(k as f64 * DT).powi(2);
    }
    (2.0 * s / n as f64).sqrt()
}

#[test]
fn dryden_variance_and_psd_match_mil_f_8785c() {
    let params = DrydenParams::new(SIGMA, LEN, Some(SPAN)).unwrap();
    let mut generator = DrydenTurbulence::new(params, V, DT, 20_261_210).unwrap();
    let n = 1usize << N_LOG2;
    let names = ["u", "v", "w", "p", "q", "r"];
    let mut welch: Vec<Welch> = (0..6).map(|_| Welch::new()).collect();
    let mut sumsq = [0.0f64; 6];
    let batches = 64;
    let batch_len = n / batches;
    let mut batch_sumsq = vec![[0.0f64; 6]; batches];
    for i in 0..n {
        let s = generator.step();
        let r = s.rates.unwrap();
        let x = [s.velocity.x, s.velocity.y, s.velocity.z, r.x, r.y, r.z];
        for c in 0..6 {
            sumsq[c] += x[c] * x[c];
            batch_sumsq[i / batch_len][c] += x[c] * x[c];
            welch[c].push(x[c]);
        }
    }

    // ---- variances ----
    let model_std = generator.stationary_std();
    let model_rates = model_std.rates.unwrap();
    let tu = LEN[0] / V;
    let tv = LEN[1] / V;
    let tw = LEN[2] / V;
    let tp = 4.0 * SPAN / (PI * V);
    let sigma_p2 = variance_quadrature(3, tp);
    let sigma_q2 = variance_quadrature(4, tw);
    let sigma_r2 = variance_quadrature(5, tv);
    // Closed-form σp (library) vs independent quadrature of Φp: tolerance 1e-6 relative
    // (Simpson error for this smooth integrand is far below that).
    let sp_lib = params.sigma_p().unwrap();
    println!(
        "sigma_p: closed form {sp_lib:.9}, quadrature {:.9}",
        sigma_p2.sqrt()
    );
    assert!((sp_lib * sp_lib / sigma_p2 - 1.0).abs() < 1e-6);
    // Model stationary std (Lyapunov of the realised state space) vs quadrature for q, r:
    // checks that the realised filters have exactly the MIL rate spectra (1e-6 relative).
    println!(
        "sigma_q: model {:.9e}, quadrature {:.9e}",
        model_rates.y,
        sigma_q2.sqrt()
    );
    println!(
        "sigma_r: model {:.9e}, quadrature {:.9e}",
        model_rates.z,
        sigma_r2.sqrt()
    );
    assert!((model_rates.y.powi(2) / sigma_q2 - 1.0).abs() < 1e-6);
    assert!((model_rates.z.powi(2) / sigma_r2 - 1.0).abs() < 1e-6);
    // Same check for the velocity channels: quadrature of the MIL PSD gives σ².
    for (c, t) in [(0, tu), (1, tv), (2, tw)] {
        let q = variance_quadrature(c, t);
        assert!(
            (q / SIGMA[c].powi(2) - 1.0).abs() < 1e-6,
            "quadrature {c}: {q}"
        );
    }

    let s2 = SIGMA.map(|s| s * s);
    let refs = [s2[0], s2[1], s2[2], sigma_p2, sigma_q2, sigma_r2];
    let se_analytic = [
        analytic_var_se(n, |t| s2[0] * (-t / tu).exp(), tu),
        analytic_var_se(n, |t| s2[1] * (1.0 - t / (2.0 * tv)) * (-t / tv).exp(), tv),
        analytic_var_se(n, |t| s2[2] * (1.0 - t / (2.0 * tw)) * (-t / tw).exp(), tw),
        analytic_var_se(n, |t| sigma_p2 * (-t / tp).exp(), tp),
    ];
    for c in 0..6 {
        let var = sumsq[c] / n as f64;
        let se = if c < 4 {
            se_analytic[c]
        } else {
            let bm: Vec<f64> = batch_sumsq
                .iter()
                .map(|b| b[c] / batch_len as f64)
                .collect();
            let mean = bm.iter().sum::<f64>() / batches as f64;
            let sd = (bm.iter().map(|x| (x - mean).powi(2)).sum::<f64>() / (batches as f64 - 1.0))
                .sqrt();
            sd / (batches as f64).sqrt()
        };
        let tol = 5.0 * se;
        println!(
            "variance {:>1}: sample {var:.6e} ref {:.6e} rel.err {:+.4} tol(5σ) {:.4} ({})",
            names[c],
            refs[c],
            var / refs[c] - 1.0,
            tol / refs[c],
            if c < 4 {
                "analytic SE"
            } else {
                "batch-means SE"
            }
        );
        assert!(
            (var - refs[c]).abs() <= tol,
            "variance {}: {var} vs {}",
            names[c],
            refs[c]
        );
    }

    // ---- Welch PSD ----
    let k = welch[0].segments as f64;
    assert_eq!(welch[0].segments, 2 * (n / NSEG) - 1);
    let fs = 1.0 / DT;
    let df = fs / NSEG as f64;
    let tol_bin = 5.0 / (k / 2.0).sqrt() + 0.01;
    let nb = 65usize;
    let tol_band = 5.0 / (k / 2.0 * nb as f64 / 2.0).sqrt() + 0.005;
    println!(
        "Welch: K = {k} segments, df = {df:.5} Hz, per-bin tol {tol_bin:.4}, 65-bin band tol {tol_band:.4}"
    );
    let bins = [
        16usize, 24, 32, 48, 64, 96, 128, 192, 256, 384, 512, 768, 1024, 1536, 2000,
    ];
    let centres = [64usize, 128, 256, 512, 1024, 1536, 2000];
    for c in 0..6 {
        let mut worst_bin = 0.0f64;
        for &j in &bins {
            let ratio = welch[c].psd(j) / g_sampled(c, j as f64 * df);
            worst_bin = worst_bin.max((ratio - 1.0).abs());
            assert!(
                (ratio - 1.0).abs() <= tol_bin,
                "PSD {} bin {j}: ratio {ratio}",
                names[c]
            );
        }
        let mut worst_band = 0.0f64;
        for &jc in &centres {
            let lo = jc - nb / 2;
            let hi = (lo + nb).min(NSEG / 2 - 1);
            let lo = hi - nb;
            let mean_ratio = (lo..hi)
                .map(|j| welch[c].psd(j) / g_sampled(c, j as f64 * df))
                .sum::<f64>()
                / nb as f64;
            worst_band = worst_band.max((mean_ratio - 1.0).abs());
            assert!(
                (mean_ratio - 1.0).abs() <= tol_band,
                "PSD {} band at {jc}: {mean_ratio}",
                names[c]
            );
        }
        println!(
            "PSD {:>1}: worst per-bin |ratio-1| = {worst_bin:.4} (tol {tol_bin:.4}), worst band |mean ratio-1| = {worst_band:.4} (tol {tol_band:.4})",
            names[c]
        );
    }
}

#[test]
fn same_seed_reproduces_and_different_seed_or_stream_differs() {
    let params = DrydenParams::isotropic(1.0, 300.0, Some(10.0)).unwrap();
    let run = |seed: u64, stream: u64| -> Vec<[f64; 6]> {
        let mut g = DrydenTurbulence::with_stream(params, 50.0, 0.02, seed, stream).unwrap();
        (0..1000)
            .map(|_| {
                let s = g.step();
                let r = s.rates.unwrap();
                [s.velocity.x, s.velocity.y, s.velocity.z, r.x, r.y, r.z]
            })
            .collect()
    };
    let a = run(7, 0);
    // Bitwise reproducibility.
    assert!(
        a.iter()
            .zip(run(7, 0).iter())
            .all(|(x, y)| x.iter().zip(y).all(|(p, q)| p.to_bits() == q.to_bits()))
    );
    assert_ne!(a, run(8, 0));
    assert_ne!(a, run(7, 1));
    // DrydenTurbulence::new uses stream 0.
    let mut g = DrydenTurbulence::new(params, 50.0, 0.02, 7).unwrap();
    assert_eq!(g.step().velocity.x.to_bits(), a[0][0].to_bits());
}
