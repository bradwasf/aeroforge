# ruff: noqa: RUF001, RUF002, RUF003
"""Independent verification of the stochastic sensor models (Allan deviation, units, GNSS
semantics, determinism).

Allan-variance references are derived here (verifier's derivation) and, independently,
computed *exactly* for the discrete-time model as a quadratic form in the driving noise.

Continuous-time AVAR(τ) = Var(ȳ₀)−Cov(ȳ₀, ȳ₁) for stationary y, ½E(ȳ₁−ȳ₀)² in general:

* rate random walk ``ẏ = K w``: ``ȳ₁ − ȳ₀ = (K/τ)∫₀^{2τ} w(s) g(s) ds`` with the triangle
  ``g(s) = min(s, 2τ − s)``, so ``AVAR = ½ (K²/τ²)(2τ³/3) = K² τ / 3`` — ADEV slope **+½**.
* first-order Gauss–Markov, autocovariance ``σ² e^{−|u|/T}``, ``a = τ/T``:
  ``Var(ȳ₀) = (2σ²T²/τ²)(a − 1 + e^{−a})``, ``Cov(ȳ₀, ȳ₁) = (σ²T²/τ²)(1 − e^{−a})²`` ⇒
  ``AVAR = (σ²T²/τ²)(2a − 3 + 4e^{−a} − e^{−2a})`` (limits: ``2σ²τ/(3T)`` for a ≪ 1, i.e. a
  random walk of density ``σ√(2/T)``; ``2σ²T/τ`` for a ≫ 1, white noise of PSD ``2σ²T``).

Monte Carlo acceptance rule (fixed before running): averages over R independent series; the
standard error is the sample std of the per-series estimates / √R (valid without modelling the
correlation of cluster differences inside a series); accept |mean − reference| ≤ 4.5 SE
(two-sided Gaussian false-alarm 7e-6 per comparison; ≤ 20 comparisons in this file ⇒ family-wise
≤ 1.4e-4).
"""

from __future__ import annotations

import numpy as np
import pytest
from aeroforge.estimation import (
    GnssInsEskf,
    GnssModel,
    ImuModel,
    InertialSensorParams,
    InsNoise,
    NavState,
    allan_deviation,
    gnss_events,
    manoeuvring_turn,
    monte_carlo,
    run_gnss_ins,
    run_rng,
)
from aeroforge.estimation.gnss_ins import truth_state
from aeroforge.estimation.sensors import ILLUSTRATIVE_ACCEL, ILLUSTRATIVE_GYRO

Z_ACCEPT = 4.5


def _exact_discrete_avar(m, dt, cov_fn=None, rw_density=None):
    """Exact AVAR of the *sampled* model for cluster size m (samples), as ½ Var(ȳ₁ − ȳ₀).

    * rw: y_k = K√Δt Σ_{i<k} w_i ⇒ ȳ₁ − ȳ₀ = Σ_i cᵢ wᵢ, Var = Σ cᵢ².
    * stationary with covariance function cov_fn(lag): Var = cᵀ Σ c, Σ Toeplitz.
    """
    sel = np.r_[-np.ones(m), np.ones(m)] / m  # ȳ₁ − ȳ₀ = sel · y[0:2m]
    if rw_density is not None:
        # y_k = Σ_{i<k} a w_i, a = K√Δt ⇒ coefficient of w_i = a Σ_{k>i} sel_k
        tail = np.cumsum(sel[::-1])[::-1]  # tail[i] = Σ_{k≥i} sel_k
        coef = rw_density * np.sqrt(dt) * np.r_[tail[1:], 0.0]
        return 0.5 * float(coef @ coef)
    lags = np.abs(np.subtract.outer(np.arange(2 * m), np.arange(2 * m)))
    return 0.5 * float(sel @ cov_fn(lags) @ sel)


def _gm_avar(tau, sigma, t_corr):
    a = tau / t_corr
    return sigma**2 * t_corr**2 / tau**2 * (2 * a - 3 + 4 * np.exp(-a) - np.exp(-2 * a))


def _avar_samples(params, dt, n, n_series, ms, seed):
    """Per-series AVAR estimates (non-overlapping), shape (n_series*3, len(ms))."""
    out = []
    zeros = np.zeros((n, 3))
    for j in range(n_series):
        imu = ImuModel(gyro=params).simulate(zeros, zeros, dt, run_rng(seed, j))
        for ax in range(3):
            _, adev, _ = allan_deviation(imu.gyro[:, ax], dt, ms)
            out.append(adev**2)
    return np.array(out)


def test_bias_random_walk_allan_variance_and_plus_half_slope():
    k_rw, dt, n = 2e-4, 0.1, 40_000
    ms = np.array([10, 40, 160, 640, 2560])
    taus = ms * dt
    est = _avar_samples(InertialSensorParams(bias_random_walk=k_rw), dt, n, 100, ms, 11)
    mean, se = est.mean(0), est.std(0, ddof=1) / np.sqrt(est.shape[0])
    exact = np.array([_exact_discrete_avar(m, dt, rw_density=k_rw) for m in ms])
    cont = k_rw**2 * taus / 3.0
    print(
        f"\nRW: τ {taus}\n est/exact−1 {mean / exact - 1}\n z {(mean - exact) / se}"
        f"\n exact/continuous−1 {exact / cont - 1}"
    )
    assert np.all(np.abs(mean - exact) <= Z_ACCEPT * se)
    # Discrete → continuous: the sampled model differs by O(Δt/τ) (verifier bound: ≤ 1.5 Δt/τ).
    assert np.all(np.abs(exact / cont - 1) <= 1.5 * dt / taus)
    # Slope of log ADEV: ½ dlog AVAR/dlog τ; propagate the 4.5-SE band of each end point.
    slope = 0.5 * np.log(mean[-1] / mean[0]) / np.log(taus[-1] / taus[0])
    tol = 0.5 * Z_ACCEPT * (se[0] / mean[0] + se[-1] / mean[-1]) / np.log(taus[-1] / taus[0])
    slope_exact = 0.5 * np.log(exact[-1] / exact[0]) / np.log(taus[-1] / taus[0])
    print(f" fitted ADEV slope {slope:.4f} ± {tol:.4f} (exact discrete {slope_exact:.4f})")
    assert abs(slope - slope_exact) <= tol
    # exact discrete slope → +½ within the propagated discrete/continuous bound above
    assert abs(slope_exact - 0.5) <= 0.5 * 1.5 * dt * (1 / taus[0] + 1 / taus[-1]) / np.log(
        taus[-1] / taus[0]
    )


def test_gauss_markov_allan_plateau_matches_analytic():
    sigma, t_corr, dt, n = 1e-3, 2.0, 0.05, 40_000
    ms = np.array([4, 16, 40, 76, 160, 640])  # τ = 0.2 … 32 s, 76 ⇒ τ = 3.8 s ≈ 1.89 T
    taus = ms * dt
    est = _avar_samples(InertialSensorParams(gm_sigma=sigma, gm_tau=t_corr), dt, n, 100, ms, 12)
    mean, se = est.mean(0), est.std(0, ddof=1) / np.sqrt(est.shape[0])
    phi = np.exp(-dt / t_corr)
    exact = np.array([_exact_discrete_avar(m, dt, lambda lag: sigma**2 * phi**lag) for m in ms])
    print(
        f"\nGM: τ {taus}\n est/exact−1 {mean / exact - 1}\n z {(mean - exact) / se}"
        f"\n exact/continuous−1 {exact / _gm_avar(taus, sigma, t_corr) - 1}"
    )
    assert np.all(np.abs(mean - exact) <= Z_ACCEPT * se)
    # Sampled vs continuous model: averaging of a sampled OU differs by O(Δt/T) + O(Δt/τ);
    # bound (verifier) 2(Δt/T + Δt/τ).
    assert np.all(
        np.abs(exact / _gm_avar(taus, sigma, t_corr) - 1) <= 2 * (dt / t_corr + dt / taus)
    )
    # Plateau of the analytic curve: maximise over a; report location/height, compare with MC.
    a = np.linspace(0.5, 5, 45001)
    f = np.sqrt(_gm_avar(a * t_corr, sigma, t_corr)) / sigma
    a_star, peak = a[np.argmax(f)], f.max()
    print(
        f" analytic plateau: τ*/T = {a_star:.3f}, ADEV*/σ = {peak:.4f}; "
        f"MC ADEV/σ at τ = 3.8 s: {np.sqrt(mean[3]) / sigma:.4f}"
    )
    assert 1.8 < a_star < 2.0  # interior maximum exists near τ ≈ 1.9 T
    assert abs(np.sqrt(mean[3]) - np.sqrt(exact[3])) <= 0.5 * Z_ACCEPT * se[3] / np.sqrt(mean[3])


@pytest.mark.parametrize("kind", ["gyro", "accel"])
def test_white_noise_density_units_integrate_to_random_walk(kind):
    """ARW N (rad/√s): ∫₀ᵀ n dt has variance N²T (Woodman 2007, eq. 6 restated; derivation:
    Σ_k (N/√Δt)² Δt² = N² T). Same for VRW (m/s/√s). χ² test on the sample variance of
    3·200 independent integrals, two-sided 99.99 %."""
    from scipy import stats

    dens, dt, t_end = 3e-3, 0.01, 50.0
    p = InertialSensorParams(white_noise_density=dens)
    n = round(t_end / dt)
    zeros = np.zeros((n, 3))
    ints = []
    for j in range(200):
        imu = ImuModel(**{kind: p}).simulate(zeros, zeros, dt, run_rng(5, j))
        ints.extend(getattr(imu, kind).sum(0) * dt)
    ints = np.array(ints)
    ratio = (ints @ ints / ints.size) / (dens**2 * t_end)  # zero-mean known ⇒ χ²(n)/n
    lo, hi = stats.chi2.ppf([5e-5, 1 - 5e-5], ints.size) / ints.size
    print(f"\n{kind}: integrated variance / N²T = {ratio:.4f} (99.99 % [{lo:.3f}, {hi:.3f}])")
    assert lo <= ratio <= hi


def test_illustrative_unit_conversions():
    """0.1 °/√h → rad/√s: 1 √h = 60 √s, so 0.1·(π/180)/60; 10 °/h → rad/s: ·π/180/3600."""
    assert ILLUSTRATIVE_GYRO.white_noise_density == pytest.approx(0.1 * np.pi / 180 / 60, rel=1e-15)
    assert ILLUSTRATIVE_GYRO.bias_initial_sigma == pytest.approx(10 * np.pi / 180 / 3600, rel=1e-15)


def test_ins_noise_gauss_markov_density_matches_simulated_stationary_variance():
    """Filter side: the GM driving density must be σ√(2/T) so that Var_ss = q T/2 = σ²."""
    p = InertialSensorParams(1e-3, gm_sigma=2e-4, gm_tau=30.0)
    n = InsNoise.from_sensor_params(p, p)
    assert n.gyro_bias_density**2 * n.gyro_bias_tau / 2 == pytest.approx(2e-4**2, rel=1e-14)


@pytest.mark.xfail(
    strict=True,
    reason="defect: InsNoise.from_sensor_params silently accepts a constant turn-on bias plus a "
    "Gauss-Markov bias (ins.py:162-169); the filter's GM state decays any constant bias to zero, "
    "so the resulting filter is inconsistent",
)
def test_ins_noise_rejects_constant_plus_gauss_markov_bias():
    p = InertialSensorParams(1e-3, bias_initial_sigma=1e-3, gm_sigma=1e-3, gm_tau=100.0)
    with pytest.raises(ValueError):
        InsNoise.from_sensor_params(p, InertialSensorParams(1e-3))


# --- GNSS latency / outage semantics -----------------------------------------------------------


def test_gnss_latency_and_closed_outage_intervals():
    t = np.arange(0.0, 10.0 + 1e-9, 0.01)
    pv = np.zeros((t.size, 3))
    m = GnssModel(rate_hz=5.0, latency=0.25, outages=((2.0, 3.0), (7.4, 7.4)))
    fixes = m.measure(t, pv, pv, seed=1)
    tv = np.array([f.t_valid for f in fixes])
    # 5 Hz on [0, 10] → 51 epochs; [2.0, 3.0] closed removes 6, the degenerate [7.4, 7.4] one.
    assert tv.size == 51 - 6 - 1
    assert not np.any((tv >= 2.0 - 1e-12) & (tv <= 3.0 + 1e-12))
    assert not np.any(np.isclose(tv, 7.4))
    np.testing.assert_allclose([f.t_available - f.t_valid for f in fixes], 0.25, atol=1e-15)


def test_out_of_order_delayed_fixes_equal_in_order_processing():
    """Two fixes with different latencies arriving in reverse order of validity must give the
    same filter as processing both at their times of validity (Markov property). Tolerance
    1e-9 m / 1e-12 (P): different floating-point paths for identical maths."""
    dt = 0.01
    t = np.arange(0.0, 3.0 + dt / 2, dt)
    tr = manoeuvring_turn().sample(t)
    rng = run_rng(3, 0)
    imu = ImuModel(ILLUSTRATIVE_GYRO, ILLUSTRATIVE_ACCEL).simulate(tr.omega_b, tr.f_b, dt, rng)
    noise = InsNoise.from_sensor_params(ILLUSTRATIVE_GYRO, ILLUSTRATIVE_ACCEL)
    p0 = np.diag(np.r_[[4.0] * 3, [0.25] * 3, [1e-4] * 3, [1e-10] * 3, [1e-5] * 3])
    from aeroforge.estimation import AidingEvent, PositionMeasurement

    k1, k2 = 100, 150  # t = 1.0 s and 1.5 s
    m1 = PositionMeasurement(tr.p[k1] + [1.0, -0.5, 0.3], np.eye(3))
    m2 = PositionMeasurement(tr.p[k2] + [-0.2, 0.7, -1.0], np.eye(3))
    late = [AidingEvent(t[k1], 1.9, m1), AidingEvent(t[k2], 1.6, m2)]  # m2 arrives first
    prompt = [AidingEvent(t[k1], t[k1], m1), AidingEvent(t[k2], t[k2], m2)]
    a = GnssInsEskf(truth_state(tr, imu, 0), p0, noise)
    b = GnssInsEskf(truth_state(tr, imu, 0), p0, noise)
    run_gnss_ins(a, tr, imu, late)
    run_gnss_ins(b, tr, imu, prompt)
    np.testing.assert_allclose(a.state.p, b.state.p, atol=1e-9)
    np.testing.assert_allclose(a.state.q, b.state.q, atol=1e-12)
    np.testing.assert_allclose(a.P, b.P, rtol=1e-9, atol=1e-12)


# --- determinism ------------------------------------------------------------------------------


def test_seed_determinism_and_order_independence():
    t = np.arange(0.0, 5.0 + 1e-9, 0.01)
    tr = manoeuvring_turn().sample(t)
    imu_m = ImuModel(ILLUSTRATIVE_GYRO, ILLUSTRATIVE_ACCEL)
    a = imu_m.simulate(tr.omega_b, tr.f_b, 0.01, 42)
    b = imu_m.simulate(tr.omega_b, tr.f_b, 0.01, 42)
    assert np.array_equal(a.gyro, b.gyro) and np.array_equal(a.accel_bias, b.accel_bias)
    g = GnssModel(outages=((1.0, 2.0),))
    assert [f.position.tobytes() for f in g.measure(t, tr.p, tr.v, 7)] == [
        f.position.tobytes() for f in g.measure(t, tr.p, tr.v, 7)
    ]

    def run(rng, j):
        return rng.standard_normal(4)

    r5 = monte_carlo(run, 5, seed=99)
    r3 = monte_carlo(run, 3, seed=99)
    for j in range(3):
        assert np.array_equal(r5[j], r3[j])
    # run j's stream is the same whether runs are executed forward or backward
    assert np.array_equal(run(run_rng(99, 4), 4), r5[4])
    assert not np.array_equal(r5[0], r5[1])


def test_eskf_run_is_bitwise_reproducible():
    def one():
        rng = run_rng(1, 0)
        dt = 0.01
        t = np.arange(0.0, 2.0 + dt / 2, dt)
        tr = manoeuvring_turn().sample(t)
        imu = ImuModel(ILLUSTRATIVE_GYRO, ILLUSTRATIVE_ACCEL).simulate(tr.omega_b, tr.f_b, dt, rng)
        g = GnssModel(latency=0.1, rate_hz=5.0)
        ev = gnss_events(g.measure(t, tr.p, tr.v, rng), g)
        f = GnssInsEskf(
            truth_state(tr, imu, 0),
            np.eye(15) * 1e-2,
            InsNoise.from_sensor_params(ILLUSTRATIVE_GYRO, ILLUSTRATIVE_ACCEL),
        )
        return run_gnss_ins(f, tr, imu, ev).nees

    assert np.array_equal(one(), one())


def test_nav_state_defaults_not_shared():
    a = NavState(np.zeros(3), np.zeros(3), np.array([1.0, 0, 0, 0]))
    b = NavState(np.zeros(3), np.zeros(3), np.array([1.0, 0, 0, 0]))
    assert a.bg is not b.bg
