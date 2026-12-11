"""System identification: exact recovery, confidence-interval coverage, residual tests, FRF."""

import numpy as np
import pytest
import scipy.signal as ssig

from aeroforge.control import sysid

# True system (stable: roots of z^2 - 1.5 z + 0.7 have |z| = sqrt(0.7) = 0.837).
A_TRUE = np.array([1.0, -1.5, 0.7])
B_TRUE = np.array([1.0, 0.5])   # q^-1 (1 + 0.5 q^-1)
NK = 1


def _arx_data(rng, N, sigma):
    u = rng.normal(size=N)
    e = sigma * rng.normal(size=N)
    # A y = q^-1 B u + e   <=>   y = (q^-1 B / A) u + (1/A) e
    y = ssig.lfilter(np.r_[0.0, B_TRUE], A_TRUE, u) + ssig.lfilter([1.0], A_TRUE, e)
    return u, y


def _oe_data(rng, N, sigma):
    u = rng.normal(size=N)
    y = ssig.lfilter(np.r_[0.0, B_TRUE], A_TRUE, u) + sigma * rng.normal(size=N)
    return u, y


THETA_ARX = np.r_[A_TRUE[1:], B_TRUE]
THETA_OE = np.r_[B_TRUE, A_TRUE[1:]]


def test_arx_recovers_exact_coefficients_noise_free():
    u, y = _arx_data(np.random.default_rng(0), 400, 0.0)
    m = sysid.arx(u, y, na=2, nb=2, nk=NK)
    # Consistent overdetermined system solved by QR/SVD: residual round-off ~ 1e-14.
    np.testing.assert_allclose(m.theta, THETA_ARX, atol=1e-10)
    tf = m.to_tf()
    for z in (np.exp(0.3j), np.exp(2.0j), 1.5):
        ref = z**-1 * (1.0 + 0.5 * z**-1) / (1.0 - 1.5 * z**-1 + 0.7 * z**-2)
        assert abs(complex(tf(z)) - ref) <= 1e-9 * abs(ref)
    np.testing.assert_allclose(m.simulate(u), y, atol=1e-9)


def test_oe_recovers_exact_coefficients_from_perturbed_start():
    u, y = _oe_data(np.random.default_rng(1), 400, 0.0)
    m = sysid.oe(u, y, nb=2, nf=2, nk=NK, theta0=THETA_OE + np.array([0.1, -0.1, 0.05, -0.05]))
    # Zero-residual nonlinear LS with LM to ftol 1e-15: parameters to 1e-8.
    np.testing.assert_allclose(m.theta, THETA_OE, atol=1e-8)


def _coverage(fit, data, theta_true, trials, seed):
    hits = np.zeros_like(theta_true)
    for i in range(trials):
        rng = np.random.default_rng([seed, i])
        u, y = data(rng)
        lo, hi = fit(u, y).confidence_intervals(0.95)
        hits += (lo <= theta_true) & (theta_true <= hi)
    return hits / trials


def test_arx_confidence_intervals_cover_at_stated_rate():
    trials = 300
    cov = _coverage(lambda u, y: sysid.arx(u, y, 2, 2, NK),
                    lambda rng: _arx_data(rng, 1000, 0.1), THETA_ARX, trials, 11)
    # Binomial(300, 0.95): sd = sqrt(.95 * .05 / 300) = 0.0126; accept 0.95 +- 3 sd.
    sd = np.sqrt(0.95 * 0.05 / trials)
    assert np.all(np.abs(cov - 0.95) <= 3 * sd), cov


@pytest.mark.slow
def test_oe_confidence_intervals_cover_at_stated_rate():
    trials = 200
    cov = _coverage(lambda u, y: sysid.oe(u, y, 2, 2, NK),
                    lambda rng: _oe_data(rng, 1000, 0.1), THETA_OE, trials, 12)
    sd = np.sqrt(0.95 * 0.05 / trials)  # 0.0154 -> band 0.95 +- 0.046
    assert np.all(np.abs(cov - 0.95) <= 3 * sd), cov


def test_residual_tests_size_and_power():
    trials = 300
    alpha = 0.05
    rej_ok_w = rej_ok_x = rej_bad_w = rej_bad_x = 0
    for i in range(trials):
        rng = np.random.default_rng([21, i])
        u, y = _arx_data(rng, 1000, 0.1)
        good = sysid.arx(u, y, 2, 2, NK)
        rej_ok_w += sysid.whiteness_test(good.residuals, 20, alpha).reject
        rej_ok_x += sysid.independence_test(good.residuals, u, 20, alpha).reject
        under = sysid.arx(u, y, 1, 1, NK)        # misses a pole and a zero
        rej_bad_w += sysid.whiteness_test(under.residuals, 20, alpha).reject
        rej_bad_x += sysid.independence_test(under.residuals, u, 20, alpha).reject
    sd = np.sqrt(alpha * (1 - alpha) / trials)
    # Size: with a correct model the false-rejection rate must not exceed alpha + 3 sd
    # (fitted residuals make both tests conservative, so lower rates are acceptable).
    assert rej_ok_w / trials <= alpha + 3 * sd
    assert rej_ok_x / trials <= alpha + 3 * sd
    # Power (acceptance fixed in advance): the under-modelled fit is rejected >= 90 %.
    assert rej_bad_w / trials >= 0.9
    assert rej_bad_x / trials >= 0.9


def test_frf_estimate_exact_for_periodic_excitation():
    P, periods = 256, 20
    rng = np.random.default_rng(5)
    bins = np.arange(1, 61)
    U = np.zeros(P // 2 + 1, complex)
    U[bins] = np.exp(2j * np.pi * rng.random(bins.size))
    one = np.fft.irfft(U, P)
    u = np.tile(one, periods)
    y = ssig.lfilter(np.r_[0.0, B_TRUE], A_TRUE, u)
    # Keep the last 10 periods: the transient decays as 0.837^2560 ~ 1e-198.
    u, y = u[-10 * P:], y[-10 * P:]
    dt = 0.01
    est = sysid.frf_estimate(u, y, dt, nperseg=P, window="boxcar", noverlap=0)
    z = np.exp(1j * est.omega[bins] * dt)
    Hz = (z**-1 * (B_TRUE[0] + B_TRUE[1] * z**-1)) / (A_TRUE[0] + A_TRUE[1] * z**-1 + A_TRUE[2] * z**-2)
    # Periodic steady state + rectangular window on whole periods: Y_k = H(z_k) U_k exactly
    # at excited bins (no leakage). Only FFT round-off remains: 1e-10 relative.
    np.testing.assert_allclose(est.H[bins], Hz, rtol=1e-10)
    np.testing.assert_allclose(est.coherence[bins], 1.0, atol=1e-10)
    assert np.all(np.isnan(est.H[70:]))  # unexcited bins are not reported
