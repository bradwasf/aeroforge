# ruff: noqa: RUF001, RUF002, RUF003
"""EKF and UKF consistency on a nonlinear benchmark (seeded Monte Carlo).

Benchmark: damped pendulum, state ``x = [θ, ω]`` (rad, rad/s),
``θ̈ = −(g/L) sin θ − c ω``, discretised with one RK4 step of Δt = 0.05 s (the RK4 map *is*
the model's transition function, so there is no model mismatch), additive process noise
``Q = q [[Δt³/3, Δt²/2], [Δt²/2, Δt]]`` (white angular-acceleration noise, Van Loan closed form)
and measurement ``z = L sin θ + v`` (horizontal bob position, m), ``v ~ N(0, r)``.
All numbers are illustrative test values, not a physical device.

Acceptance rule (fixed before running): with N = 100 runs, the run-averaged NEES at the K = 5
epochs k ∈ {20, 40, 60, 80, 100} must lie in the two-sided χ²(2N)/N interval at per-epoch
confidence 1 − 0.05/5 = 99 %, and likewise the run-averaged NIS (χ²(N)/N). By the Bonferroni
inequality each family's false-alarm probability is ≤ 5 % for a consistent filter, whatever the
correlation between epochs. The fraction of all epochs inside the plain 95 % band is reported.
"""

from __future__ import annotations

import numpy as np
import pytest
from aeroforge.estimation import (
    ExtendedKalmanFilter,
    UnscentedKalmanFilter,
    average_consistency,
    bonferroni_check,
    monte_carlo,
    nees,
)


def _ukf(x0, p0):
    """UKF with alpha = 1e-3, the default these tests ran with until alpha lost it (D-035)."""
    return UnscentedKalmanFilter(x0, p0, alpha=1e-3)


G_OVER_L, DAMP, LEN, DT = 9.81, 0.3, 1.0, 0.05
QS = 0.05
Q = QS * np.array([[DT**3 / 3, DT**2 / 2], [DT**2 / 2, DT]])
R = np.array([[0.05**2]])
X0_MEAN = np.array([0.5, 0.0])
P0 = np.diag([0.1**2, 0.2**2])
N_RUNS, N_STEPS = 100, 100
EPOCHS = [20, 40, 60, 80, 100]


def _deriv(x):
    return np.array([x[1], -G_OVER_L * np.sin(x[0]) - DAMP * x[1]])


def f_pend(x):
    k1 = _deriv(x)
    k2 = _deriv(x + 0.5 * DT * k1)
    k3 = _deriv(x + 0.5 * DT * k2)
    k4 = _deriv(x + DT * k3)
    return x + DT / 6.0 * (k1 + 2 * k2 + 2 * k3 + k4)


def h_pend(x):
    return np.array([LEN * np.sin(x[0])])


def _run(kind):
    def run(rng, _j):
        x = X0_MEAN + np.linalg.cholesky(P0) @ rng.standard_normal(2)
        filt = (ExtendedKalmanFilter if kind == "ekf" else _ukf)(X0_MEAN, P0)
        lq = np.linalg.cholesky(Q)
        ne = np.empty(N_STEPS + 1)
        ni = np.full(N_STEPS + 1, np.nan)
        ne[0] = nees(x - filt.x, filt.P)
        for k in range(1, N_STEPS + 1):
            x = f_pend(x) + lq @ rng.standard_normal(2)
            z = h_pend(x) + np.sqrt(R[0, 0]) * rng.standard_normal(1)
            filt.predict(f_pend, Q)
            ni[k] = filt.update(z, h_pend, R).nis
            ne[k] = nees(x - filt.x, filt.P)
        return ne, ni

    return run


@pytest.mark.slow
@pytest.mark.parametrize("kind", ["ekf", "ukf"])
def test_nonlinear_benchmark_nees_and_nis_consistent(kind):
    out = monte_carlo(_run(kind), N_RUNS, seed=20261210)
    ne = np.array([o[0] for o in out])
    ni = np.array([o[1] for o in out])
    ok_nees, avg_nees, b_nees = bonferroni_check(ne, 2, EPOCHS, 0.95)
    ok_nis, avg_nis, b_nis = bonferroni_check(ni, 1, EPOCHS, 0.95)
    band = average_consistency(ne, 2, 0.95)
    print(
        f"\n[{kind}] ANEES at {EPOCHS}: {np.round(avg_nees, 3)} bounds {np.round(b_nees, 3)}; "
        f"ANIS: {np.round(avg_nis, 3)} bounds {np.round(b_nis, 3)}; "
        f"epochs inside 95% NEES band: {band.fraction_inside:.3f} "
        f"(band {band.lo:.3f}–{band.hi:.3f}, time-mean ANEES {band.average.mean():.3f})"
    )
    assert ok_nees, (avg_nees, b_nees)
    assert ok_nis, (avg_nis, b_nis)


def test_nonlinear_filters_track_single_run():
    # Fast smoke check: estimation error at the end of one run is within 4σ per component
    # (probability of a false alarm per component for a consistent Gaussian ≈ 6e-5).
    for kind in ("ekf", "ukf"):
        rng = np.random.default_rng(5)
        x = X0_MEAN.copy()
        filt = (ExtendedKalmanFilter if kind == "ekf" else _ukf)(X0_MEAN, P0)
        for _ in range(60):
            x = f_pend(x) + np.linalg.cholesky(Q) @ rng.standard_normal(2)
            filt.predict(f_pend, Q)
            filt.update(h_pend(x) + 0.05 * rng.standard_normal(1), h_pend, R)
        assert np.all(np.abs(x - filt.x) <= 4 * np.sqrt(np.diag(filt.P)))
