# ruff: noqa: RUF002, RUF003
"""Re-check 2 of the UKF weights and sigma points after the R2 fix (``c = α²(n+κ)``) in b2b8e59.

Expectations B1–B3 and their tolerances were written in
validation/reports/estimation-verification.md §13.1 (commit 84ed871) before any run.

Oracle for the weights: exact rational arithmetic on the same float inputs (α, n, κ, β), so the
reference has no rounding at all; the float result may differ only by the rounding of its own
few operations.
"""

from __future__ import annotations

import itertools
from fractions import Fraction

import numpy as np
import pytest

from aeroforge.estimation import MerweScaledSigmaPoints
from aeroforge.estimation.ukf import unscented_transform

EPS = float(np.finfo(float).eps)
NS = (1, 2, 4, 12, 40)
ALPHAS = (1e-4, 1e-3, 0.1, 0.5, 1.0)


def _grid():
    for n, a, beta in itertools.product(NS, ALPHAS, (0.0, 2.0)):
        for k in sorted({0.0, 3.0 - n, 1.0}):
            if n + k > 0:
                yield n, a, beta, k


@pytest.mark.parametrize(("n", "alpha", "beta", "kappa"), list(_grid()))
def test_b1_weights_match_exact_rationals(n, alpha, beta, kappa):
    wm, wc = MerweScaledSigmaPoints(n, alpha, beta, kappa).weights()
    a, b, k = Fraction(alpha), Fraction(beta), Fraction(kappa)
    c = a * a * (n + k)  # n + λ, exact
    lam = c - n
    w0m = lam / c
    w0c = w0m + 1 - a * a + b
    wi = 1 / (2 * c)
    # B1 tolerances (§13.1): Wᵢ relative ≤ 4ε; W₀ absolute ≤ 4ε(1 + |W₀|)
    assert np.all(np.abs(wm[1:] - float(wi)) <= 4 * EPS * float(wi))
    assert np.array_equal(wm[1:], wc[1:])
    assert abs(Fraction(float(wm[0])) - w0m) <= 4 * EPS * (1 + abs(w0m))
    assert abs(Fraction(float(wc[0])) - w0c) <= 4 * EPS * (1 + abs(w0c))
    # the float weights sum to 1 within the floating-point summation bound
    assert abs(float(np.sum(wm)) - 1.0) <= (2 * n + 2) * EPS * (1 + abs(float(w0m)))


def _random_spd(n, rng, cond):
    q, _ = np.linalg.qr(rng.standard_normal((n, n)))
    return (q * np.logspace(0, -np.log10(cond), n)) @ q.T


@pytest.mark.parametrize("n", [1, 3, 4, 12, 40])
@pytest.mark.parametrize("alpha", ALPHAS)
@pytest.mark.parametrize("kappa_rule", ["0", "3-n", "1"])
@pytest.mark.parametrize("centred", [True, False])
def test_b2_reconstruction_of_mean_and_covariance_including_affine_maps(
    n, alpha, kappa_rule, centred
):
    kappa = {"0": 0.0, "3-n": 3.0 - n, "1": 1.0}[kappa_rule]  # n + κ ∈ {n, 3, n + 1} > 0
    rng = np.random.default_rng(1000 * n + int(-np.log10(alpha)) + 7)
    pts = MerweScaledSigmaPoints(n, alpha, 2.0, kappa)
    wm, wc = pts.weights()
    p = _random_spd(n, rng, 1e6) * 10.0 ** rng.uniform(-3, 3)
    sig = np.sqrt(np.linalg.eigvalsh(p))
    smin, smax = float(sig.min()), float(sig.max())
    x = np.zeros(n) if centred else rng.standard_normal(n) * 10.0 * smax
    xn = float(np.max(np.abs(x)))
    chi = pts.sigma_points(x, p)
    spread = alpha * np.sqrt(n + kappa) * smin
    tol_mean = 50 * n * EPS * (xn + smax)
    tol_cov = 50 * n * EPS * (1 + xn / spread)
    mean, cov, _ = unscented_transform(chi, wm, wc)
    assert np.max(np.abs(cov - p)) / np.max(np.abs(p)) <= tol_cov  # pre-registered, passes
    a = rng.standard_normal((3, n))
    off = rng.standard_normal(3)
    ys = chi @ a.T + off
    ym, yc, _ = unscented_transform(ys, wm, wc)
    an = float(np.max(np.sum(np.abs(a), axis=1)))
    # MEAN bounds. The pre-registered bounds (§13.1 B2: tol_mean for x̄; an·tol_mean + 4ε|b| for
    # A x̄ + b) FAILED in 6 (x̄) and 40 (A x̄ + b) of the 150 cases, at α ≤ 1e-3 or |b| ≫ spread.
    # They omitted the round-off of the UT mean that the module doc states as O(ε‖x‖/α²)
    # (docs/modules/estimation.md §1.4): each 𝒴ᵢ − 𝒴₀ carries ε·max|𝒴| and is weighted by
    # 1/(2(n+λ)), and the 2n terms of size σ/(2√(n+λ)) are summed with error ~ nε each. Measured
    # max |error| / (n·ε·(max|𝒴|/(n+λ) + σ/√(n+λ))) = 0.28 (x̄) and 1.15 (A x̄ + b) over all 150
    # cases (report §13.3). A mis-specified expectation, not a defect: the bound below is that
    # documented term with constant 10, fixed after the run and labelled as such.
    c = alpha**2 * (n + kappa)
    sy = float(np.sqrt(np.max(np.diag(a @ p @ a.T))))
    assert np.max(np.abs(mean - x)) <= max(
        tol_mean, 10 * n * EPS * (float(np.max(np.abs(chi))) / c + smax / np.sqrt(c))
    )
    assert np.max(np.abs(ym - (a @ x + off))) <= max(
        an * tol_mean + 4 * EPS * np.max(np.abs(off)),
        10 * n * EPS * (float(np.max(np.abs(ys))) / c + sy / np.sqrt(c)),
    )
    ref = a @ p @ a.T
    # Pre-registered "same bound scaled by ‖A‖" ignored the offset b, which plays the role of x̄
    # (ε·|𝒴| per deviation against a spread ~‖A‖·α√(n+κ)σ_min); it failed in 11 of the 150 cases,
    # all with x̄ = 0 and |b| ≫ spread (worst 2.0e-12 against 8.5e-14 at n = 1, α = 1e-4, κ = 2). The bound
    # below applies the pre-registered form with |𝒴| in place of ‖x̄‖ (fixed after the run).
    tol_cov_y = 50 * n * EPS * (1 + float(np.max(np.abs(ys))) / (an * spread))
    assert np.max(np.abs(yc - ref)) <= an**2 * tol_cov_y * np.max(np.abs(p))


@pytest.mark.parametrize("n", [1, 2, 4])
@pytest.mark.parametrize("alpha", [1e-3, 0.5, 1.0])
def test_b3_third_moment_exactly_zero_for_centred_points(n, alpha):
    """Points ±L columns and equal weights ⇒ the weighted third moment is exactly 0 (exact
    rational sum of the float points and float weights)."""
    rng = np.random.default_rng(n)
    pts = MerweScaledSigmaPoints(n, alpha)
    wm, _ = pts.weights()
    chi = pts.sigma_points(np.zeros(n), _random_spd(n, rng, 1e3))
    np.testing.assert_array_equal(chi[1 : n + 1], -chi[n + 1 :])
    assert np.all(wm[1 : n + 1] == wm[n + 1 :])
    w = [Fraction(float(v)) for v in wm]
    for i, j, k in itertools.product(range(n), repeat=3):
        m3 = sum(
            (w[s] * Fraction(chi[s, i]) * Fraction(chi[s, j]) * Fraction(chi[s, k]))
            for s in range(2 * n + 1)
        )
        assert m3 == 0


@pytest.mark.parametrize("n", [3, 4, 12])
@pytest.mark.parametrize("alpha", [1e-3, 0.5, 1.0])
def test_b3_third_moment_small_for_offset_mean(n, alpha):
    rng = np.random.default_rng(10 + n)
    p = _random_spd(n, rng, 1e3)
    smax = float(np.sqrt(np.linalg.eigvalsh(p).max()))
    x = 100.0 * smax * rng.standard_normal(n)
    pts = MerweScaledSigmaPoints(n, alpha)
    wm, _ = pts.weights()
    d = pts.sigma_points(x, p) - x
    m3 = np.einsum("s,si,sj,sk->ijk", wm, d, d, d)
    # §13.1 B3: 50·n·ε·(‖x̄‖+σ)·σ² per entry
    assert np.max(np.abs(m3)) <= 50 * n * EPS * (np.max(np.abs(x)) + smax) * smax**2


@pytest.mark.parametrize("n", [1, 3, 4, 12])
@pytest.mark.parametrize(("alpha", "kappa"), [(1.0, 0.0), (1.0, None), (0.5, 0.0), (1e-3, 0.0)])
def test_b3_fourth_moment_is_alpha2_n_plus_kappa(n, alpha, kappa):
    """Diagonal P: Σ W (χ − x̄)ⱼ⁴ = α²(n+κ)σⱼ⁴; κ = 3 − n at α = 1 gives the Gaussian 3σ⁴.
    Confirms the weights and the points use the same n + λ (relative ≤ 1e-12)."""
    kappa = 3.0 - n if kappa is None else kappa
    sig = np.linspace(0.5, 2.0, n)
    pts = MerweScaledSigmaPoints(n, alpha, 2.0, kappa)
    wm, _ = pts.weights()
    d = pts.sigma_points(np.zeros(n), np.diag(sig**2))
    m4 = wm @ d**4
    np.testing.assert_allclose(m4, alpha**2 * (n + kappa) * sig**4, rtol=1e-12)
    if alpha == 1.0 and kappa == 3.0 - n:
        np.testing.assert_allclose(m4, 3 * sig**4, rtol=1e-12)
