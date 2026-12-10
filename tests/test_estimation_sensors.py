# ruff: noqa: RUF001, RUF003
"""Statistical verification of the seeded sensor models.

All parameter values below are illustrative test values (not from any datasheet). Every
tolerance is derived from sampling theory and fixed before the run; the per-check false-alarm
probability is stated.
"""

from __future__ import annotations

import numpy as np
import pytest
from aeroforge.estimation import (
    BarometricAltimeter,
    GnssModel,
    ImuModel,
    InertialSensorParams,
    MagneticHeading,
    PitotAirspeed,
    allan_deviation,
    coordinated_turn,
    white_noise_density_from_allan,
)
from aeroforge.estimation.consistency import avar_white_relative_std, sample_variance_bounds
from aeroforge.estimation.quaternion import euler_from_quat, wrap_angle
from scipy import stats


def test_imu_is_deterministic_for_a_seed():
    p = InertialSensorParams(1e-3, 1e-3, 1e-5, 1e-3, 50.0, 1e-3)
    imu = ImuModel(p, p)
    w = np.zeros((500, 3))
    a = imu.simulate(w, w, 0.01, seed=42)
    b = imu.simulate(w, w, 0.01, seed=42)
    c = imu.simulate(w, w, 0.01, seed=43)
    assert np.array_equal(a.gyro, b.gyro) and np.array_equal(a.accel, b.accel)
    assert not np.array_equal(a.gyro, c.gyro)


def test_scale_factor_and_bias_enter_as_documented():
    # Noise-free sensor with only scale factor and turn-on bias: y = (1 + s) x + b₀ exactly.
    p = InertialSensorParams(scale_factor_sigma=1e-3, bias_initial_sigma=0.01)
    rng = np.random.default_rng(0)
    x = rng.normal(size=(100, 3))
    out = ImuModel(p, p).simulate(x, x, 0.01, seed=1)
    np.testing.assert_allclose(out.gyro, x * (1 + out.gyro_scale) + out.gyro_bias, atol=1e-15)
    assert np.all(out.gyro_bias == out.gyro_bias[0])


def test_white_noise_allan_deviation_slope_minus_half():
    # White rate noise of density N (rad/√s) sampled at Δt has per-sample std N/√Δt, so the
    # mean over τ = mΔt has variance N²/τ and AVAR(τ) = N²/τ (ADEV slope −½, Woodman 2007 §5.1).
    # Tolerance per τ: the non-overlapping AVAR estimate has relative std
    # s_M = √((2(M−1)+(M−2))/(M−1)²) (derivation: docs/modules/estimation.md); ADEV's relative
    # std is ≈ s_M/2 (delta method). We allow 5 of those (two-sided Gaussian false-alarm 6e-7
    # per point; M ≥ 2000 so the estimate is close to Gaussian).
    n_density, dt = 1e-3, 0.01
    p = InertialSensorParams(white_noise_density=n_density)
    out = ImuModel(p, p).simulate(np.zeros((2_000_000, 3)), np.zeros((2_000_000, 3)), dt, 2026)
    m = np.array([10, 100, 1000])
    tau, adev, count = allan_deviation(out.gyro[:, 0], dt, m)
    expected = n_density / np.sqrt(tau)
    tol = np.array([5 * 0.5 * avar_white_relative_std(int(c)) for c in count])
    rel = adev / expected - 1.0
    print(f"\nADEV/expected − 1 at τ={tau}: {rel}; tolerances {tol}")
    assert np.all(np.abs(rel) <= tol)
    # Slope between τ = 0.1 s and 10 s; worst-case log error from the per-point bounds.
    slope = np.log(adev[-1] / adev[0]) / np.log(tau[-1] / tau[0])
    slope_tol = (-np.log1p(-tol[0]) - np.log1p(-tol[-1])) / np.log(tau[-1] / tau[0])
    print(f"slope {slope:.4f} (tolerance ±{slope_tol:.4f})")
    assert abs(slope + 0.5) <= slope_tol
    # Tuning helper recovers N within the largest per-point bound.
    n_fit = white_noise_density_from_allan(tau, adev)
    assert abs(n_fit / n_density - 1) <= tol.max()


def test_bias_random_walk_variance_grows_linearly():
    # r(T) = Σ K√Δt w ⇒ Var r(T) = K² T exactly (T = (K−1)Δt for K samples). 3000 independent
    # axis-runs; sample variance tested against the two-sided 99.9 % χ² interval.
    k_rw, dt, n = 2e-4, 0.1, 201
    p = InertialSensorParams(bias_random_walk=k_rw)
    finals = []
    for seed in range(1000):
        out = ImuModel(p, p).simulate(np.zeros((n, 3)), np.zeros((n, 3)), dt, seed)
        finals.append(out.gyro_bias[-1])
    finals = np.concatenate(finals)
    ratio = finals.var(ddof=1) / (k_rw**2 * (n - 1) * dt)
    lo, hi = sample_variance_bounds(finals.size, 0.999)
    assert lo <= ratio <= hi, (ratio, lo, hi)


def test_gauss_markov_bias_stationary_variance_and_correlation():
    # Stationary first-order GM: Var = σ², Corr(g_k, g_{k+m}) = e^{−mΔt/τ}.
    # Variance at the first and last sample: χ² 99.9 % interval each.
    # Correlation: Fisher z = atanh(r) ~ N(atanh ρ, 1/(n−3)); 4σ two-sided (6e-5).
    sigma, tau, dt, n = 0.02, 1.0, 0.01, 101
    p = InertialSensorParams(gm_sigma=sigma, gm_tau=tau)
    first, last = [], []
    for seed in range(1000):
        out = ImuModel(p, p).simulate(np.zeros((n, 3)), np.zeros((n, 3)), dt, seed)
        first.append(out.gyro_bias[0])
        last.append(out.gyro_bias[-1])
    first, last = np.concatenate(first), np.concatenate(last)
    lo, hi = sample_variance_bounds(first.size, 0.999)
    for arr in (first, last):
        assert lo <= arr.var(ddof=1) / sigma**2 <= hi
    r = np.corrcoef(first, last)[0, 1]
    z = (np.arctanh(r) - np.arctanh(np.exp(-(n - 1) * dt / tau))) * np.sqrt(first.size - 3)
    assert abs(z) <= 4.0, (r, np.exp(-1.0))


def _truth(n=3001, dt=0.01):
    t = np.arange(n) * dt
    return t, coordinated_turn(50.0, 0.05).sample(t)


def test_gnss_noise_latency_and_outages():
    t, tr = _truth()
    model = GnssModel(
        (1.0, 2.0, 3.0),
        (0.1, 0.2, 0.3),
        rate_hz=10.0,
        latency=0.2,
        outages=((5.0, 10.0), (20.0, 21.0)),
    )
    fixes = model.measure(t, tr.p, tr.v, seed=3)
    tv = np.array([f.t_valid for f in fixes])
    # Exact bookkeeping checks.
    np.testing.assert_allclose([f.t_available - f.t_valid for f in fixes], 0.2, atol=1e-12)
    assert not np.any((tv >= 5.0) & (tv <= 10.0)) and not np.any((tv >= 20.0) & (tv <= 21.0))
    assert len(fixes) == 301 - 51 - 11
    # Noise statistics: per component, sample variance within the 99.9 % χ² interval.
    idx = np.rint(tv / 0.01).astype(int)
    ep = np.array([f.position for f in fixes]) - tr.p[idx]
    ev = np.array([f.velocity for f in fixes]) - tr.v[idx]
    lo, hi = sample_variance_bounds(len(fixes), 0.999)
    for j in range(3):
        assert lo <= ep[:, j].var(ddof=1) / model.position_sigma[j] ** 2 <= hi
        assert lo <= ev[:, j].var(ddof=1) / model.velocity_sigma[j] ** 2 <= hi
    # Same seed ⇒ identical; outage schedule does not shift the noise stream.
    again = GnssModel((1.0, 2.0, 3.0), (0.1, 0.2, 0.3), rate_hz=10.0).measure(t, tr.p, tr.v, 3)
    by_t = {f.t_valid: f.position for f in again}
    for f in fixes:
        np.testing.assert_array_equal(f.position, by_t[f.t_valid])


def test_aiding_sensor_noise_statistics():
    t, tr = _truth(n=20001)
    lo, hi = sample_variance_bounds(2001, 0.999)
    baro = BarometricAltimeter(sigma=0.5, rate_hz=10.0, h_ref=100.0).measure(t, tr.p, seed=1)
    e = np.array([s.value - (100.0 - tr.p[s.index, 2]) for s in baro])
    assert len(e) == 2001 and lo <= e.var(ddof=1) / 0.25 <= hi
    # Mean of N(0, σ²) samples: |mean| ≤ 4σ/√n (two-sided 6e-5).
    assert abs(e.mean()) <= 4 * 0.5 / np.sqrt(e.size)

    mag = MagneticHeading(sigma=0.02, rate_hz=10.0).measure(t, tr.q, seed=2)
    e = np.array([wrap_angle(s.value - euler_from_quat(tr.q[s.index])[2]) for s in mag])
    assert lo <= e.var(ddof=1) / 0.02**2 <= hi
    assert all(-np.pi <= s.value < np.pi for s in mag)

    wind = np.array([5.0, -3.0, 0.0])
    pit = PitotAirspeed(sigma=0.3, rate_hz=10.0).measure(t, tr.v, wind, seed=4)
    e = np.array([s.value - np.linalg.norm(tr.v[s.index] - wind) for s in pit])
    assert lo <= e.var(ddof=1) / 0.09 <= hi


def test_sample_indices_rejects_non_integer_ratio():
    t = np.arange(100) * 0.01
    with pytest.raises(ValueError):
        GnssModel(rate_hz=3.0).measure(t, np.zeros((100, 3)), np.zeros((100, 3)), 0)


def test_variance_bounds_helper_matches_chi2():
    lo, hi = sample_variance_bounds(11, 0.9)
    assert np.isclose(lo, stats.chi2.ppf(0.05, 10) / 10)
    assert np.isclose(hi, stats.chi2.ppf(0.95, 10) / 10)
