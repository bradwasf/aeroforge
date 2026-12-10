# ruff: noqa: RUF001, RUF002, RUF003
"""Strongly nonlinear range–bearing tracking benchmark where the EKF and UKF must differ.

Scenario (fixed before the first run; illustrative numbers, not a real sensor)
------------------------------------------------------------------------------
2-D nearly-constant-velocity target, state ``x = [p_N, p_E, v_N, v_E]`` (m, m/s), Δt = 1 s,
white-acceleration process noise ``q = 0.05 m²/s³`` (Van Loan closed form for the double
integrator). Sensor at the origin measures ``z = [|p|, atan2(p_E, p_N)] + v``,
``R = diag(1 m², (0.01 rad)²)``. Truth starts at ``x₀ = [200, 0, 0, 10]``; the filters are
initialised at ``x̂₀ = x₀ + chol(P₀) w``, ``P₀ = diag(50², 50², 5², 5²)`` (a correct prior).

Why it is strongly nonlinear (analytic, second-order Taylor terms vs noise, at r = 200 m):

* range: ``r(p̄ + δ) ≈ r̄ + u·δ + δ⊥²/(2 r̄)``. With σ⊥ = 50 m the neglected mean term is
  ``σ⊥²/(2 r̄) = 6.25 m`` = 6σ_r, and its std ``σ⊥²/(√2 r̄) = 8.8 m`` ≫ σ_r;
* bearing: the mixed term ``δ_r δ⊥ / r̄²`` has std ``σ_r σ⊥ / r̄² = 0.0625 rad`` = 6σ_b.

The EKF evaluates H at the prior mean and ignores these terms, so its first update must be
overconfident (ANEES ≫ 4). The UKF captures the second-order mean term exactly and most of the
second-order covariance (see verify_estimation_equations.py::test_ut_quadratic_map_moments).

Acceptance (fixed before running): N = 200 seeded runs; run-averaged NEES (4 dof) at epochs
k ∈ {1, 5, 30} tested two-sided at per-epoch confidence 1 − 0.05/3 (Bonferroni ⇒ family-wise
false alarm ≤ 5 % for a consistent filter). Hypotheses: H1 the EKF fails at k = 1;
H2 the UKF (α = 1e-3, the default when this was written, and α = 1) passes at all three epochs.
"""

from __future__ import annotations

import numpy as np
import pytest
from aeroforge.estimation import (
    ExtendedKalmanFilter,
    MerweScaledSigmaPoints,
    UnscentedKalmanFilter,
    bonferroni_check,
    monte_carlo,
    nees,
)
from aeroforge.estimation.quaternion import wrap_angle

DT, QPSD, N_STEPS, N_RUNS = 1.0, 0.05, 30, 200
F = np.block([[np.eye(2), DT * np.eye(2)], [np.zeros((2, 2)), np.eye(2)]])
Q = QPSD * np.block(
    [[DT**3 / 3 * np.eye(2), DT**2 / 2 * np.eye(2)], [DT**2 / 2 * np.eye(2), DT * np.eye(2)]]
)
R = np.diag([1.0, 0.01**2])
X0 = np.array([200.0, 0.0, 0.0, 10.0])
P0 = np.diag([50.0**2, 50.0**2, 5.0**2, 5.0**2])
EPOCHS = [1, 5, 30]


def h_rb(x):
    return np.array([np.hypot(x[0], x[1]), np.arctan2(x[1], x[0])])


def jac_rb(x):
    r2 = x[0] ** 2 + x[1] ** 2
    r = np.sqrt(r2)
    return np.array([[x[0] / r, x[1] / r, 0, 0], [-x[1] / r2, x[0] / r2, 0, 0]])


def resid(a, b):
    d = np.asarray(a, dtype=float) - np.asarray(b, dtype=float)
    d[1] = wrap_angle(d[1])
    return d


def _make_run(kind, alpha=1e-3):
    lq, lr, lp = np.linalg.cholesky(Q), np.linalg.cholesky(R), np.linalg.cholesky(P0)

    def run(rng, _j):
        x = X0.copy()
        xh = X0 + lp @ rng.standard_normal(4)
        if kind == "ekf":
            filt = ExtendedKalmanFilter(xh, P0)
        else:
            filt = UnscentedKalmanFilter(xh, P0, MerweScaledSigmaPoints(4, alpha=alpha))
        out = np.empty(N_STEPS + 1)
        out[0] = nees(x - filt.x, filt.P)
        for k in range(1, N_STEPS + 1):
            if k > 1:  # epoch 1 is the first measurement at the initial time
                x = F @ x + lq @ rng.standard_normal(4)
                if kind == "ekf":
                    filt.predict(lambda s: F @ s, Q, jac=lambda s: F)
                else:
                    filt.predict(lambda s: F @ s, Q)
            z = h_rb(x) + lr @ rng.standard_normal(2)
            if kind == "ekf":
                filt.update(z, h_rb, R, jac=jac_rb, residual=resid)
            else:
                filt.update(z, h_rb, R, residual=resid)
            out[k] = nees(x - filt.x, filt.P)
        return out

    return run


def _study(kind, alpha=1e-3):
    ne = np.array(monte_carlo(_make_run(kind, alpha), N_RUNS, seed=4242))
    ok, avg, (lo, hi) = bonferroni_check(ne, 4, EPOCHS, family_confidence=0.95)
    print(
        f"\n{kind} α={alpha}: ANEES at k={EPOCHS}: {np.round(avg, 3)}  bounds "
        f"[{lo:.3f}, {hi:.3f}]  pass={ok}; time-mean ANEES {ne[:, 1:].mean():.3f}"
    )
    return ok, avg, (lo, hi)


@pytest.mark.slow
def test_ekf_is_inconsistent_on_strongly_nonlinear_first_update():
    _ok, avg, (_lo, hi) = _study("ekf")
    assert avg[0] > hi  # H1


H2_REFUTED = (
    "finding, not a code defect: H2 refuted - the scaled UT's moments are only second-order "
    "accurate (α = 1e-3 reduces it to a second-order Taylor expansion at the mean), so "
    "the UKF is overconfident at k = 1 on this benchmark (ANEES 104 for α = 1e-3, 5.8 for α = 1; "
    "bounds [3.54, 4.50]); the exact-moment oracle below is consistent, locating the cause"
)


@pytest.mark.slow
@pytest.mark.parametrize("alpha", [1e-3, 1.0])
@pytest.mark.xfail(strict=True, reason=H2_REFUTED)
def test_ukf_is_consistent_on_range_bearing_benchmark(alpha):
    ok, _avg, _b = _study("ukf", alpha)
    assert ok  # H2


@pytest.mark.slow
def test_ukf_ranking_and_convergence():
    """What the analysis does guarantee: both UKFs are closer to consistency than the EKF at the
    first update, the wider sigma-point set (α = 1) is closer than α = 1e-3, and once the
    posterior is small relative to range (k = 30, σ_pos ≈ 1 m ≪ 200 m) all three filters pass the
    per-epoch test at the same Bonferroni level."""
    _, a_ekf, (lo, hi) = _study("ekf")
    _, a_u3, _ = _study("ukf", 1e-3)
    _, a_u1, _ = _study("ukf", 1.0)
    assert a_u1[0] < a_u3[0] < a_ekf[0]
    for a in (a_ekf, a_u3, a_u1):
        assert lo <= a[-1] <= hi


@pytest.mark.slow
def test_exact_moment_lmmse_oracle_is_consistent_at_first_update():
    """Oracle: the linear-regression (LMMSE) update with *exact* moments of (x, h(x) + v) under
    the Gaussian prior satisfies E[e eᵀ | x̂₀] = P⁺ exactly, so E[NEES] = 4. Moments are
    estimated with M = 20 000 prior samples per run (relative moment error ≈ 1/√M ≈ 0.7 %,
    negligible against the ±12 % χ² band). Same per-epoch confidence as the filters."""
    from scipy import stats

    m_samp = 20_000
    lr, lp = np.linalg.cholesky(R), np.linalg.cholesky(P0)

    def run(rng, _j):
        xh = X0 + lp @ rng.standard_normal(4)
        z = h_rb(X0) + lr @ rng.standard_normal(2)
        xs = xh + rng.standard_normal((m_samp, 4)) @ lp.T
        zs = np.column_stack([np.hypot(xs[:, 0], xs[:, 1]), np.arctan2(xs[:, 1], xs[:, 0])])
        zs += rng.standard_normal((m_samp, 2)) @ lr.T
        zbar = zs.mean(0)
        dz, dx = zs - zbar, xs - xs.mean(0)
        s = dz.T @ dz / (m_samp - 1)
        pxz = dx.T @ dz / (m_samp - 1)
        k = pxz @ np.linalg.inv(s)
        x_post = xh + k @ resid(z, zbar)
        pxx = dx.T @ dx / (m_samp - 1)  # same sample as pxz, so P⁺ = Pxx − K S Kᵀ is PSD
        return nees(X0 - x_post, pxx - k @ s @ k.T)

    ne = np.array(monte_carlo(run, N_RUNS, seed=4243))
    conf = 1 - 0.05 / 3
    lo, hi = stats.chi2.ppf([(1 - conf) / 2, (1 + conf) / 2], 4 * N_RUNS) / N_RUNS
    print(f"\nexact-moment LMMSE ANEES at k=1: {ne.mean():.3f}  bounds [{lo:.3f}, {hi:.3f}]")
    assert lo <= ne.mean() <= hi
