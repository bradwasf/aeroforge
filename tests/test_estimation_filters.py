# ruff: noqa: RUF003
"""Verification of the linear KF, EKF, UKF, Van Loan discretisation and quaternion helpers.

Every reference value is either an analytic derivation stated next to the check or an
independent oracle executed here (SciPy's DARE solver, adaptive quadrature, ``Rotation``).
"""

from __future__ import annotations

import numpy as np
import pytest
import scipy.integrate as si
import scipy.linalg as sla
from scipy.spatial.transform import Rotation

from aeroforge.estimation import (
    CovarianceError,
    ExtendedKalmanFilter,
    KalmanFilter,
    MerweScaledSigmaPoints,
    UnscentedKalmanFilter,
    first_order,
    van_loan,
)
from aeroforge.estimation.quaternion import (
    euler_from_quat,
    quat_exp,
    quat_from_euler,
    quat_log,
    quat_mul,
    quat_to_dcm,
)
from aeroforge.estimation.ukf import unscented_transform

EPS = np.finfo(float).eps

# A fixed, observable and controllable 3-state test system used by several checks.
F3 = np.array([[0.9, 0.2, 0.0], [-0.1, 0.95, 0.1], [0.0, 0.0, 0.8]])
H3 = np.array([[1.0, 0.0, 0.0], [0.0, 0.0, 1.0]])
Q3 = np.array([[0.02, 0.005, 0.0], [0.005, 0.01, 0.0], [0.0, 0.0, 0.03]])
R3 = np.diag([0.1, 0.2])


# --- quaternions ------------------------------------------------------------------------------


def _rx(a):
    c, s = np.cos(a), np.sin(a)
    return np.array([[1, 0, 0], [0, c, -s], [0, s, c]])


def _ry(a):
    c, s = np.cos(a), np.sin(a)
    return np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])


def _rz(a):
    c, s = np.cos(a), np.sin(a)
    return np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]])


@pytest.mark.parametrize(
    "euler", [(0.1, -0.2, 0.3), (-1.2, 0.7, -2.9), (3.0, -1.4, 1.0), (0.0, 0.0, 0.0)]
)
def test_quaternion_matches_conventions_and_scipy(euler):
    roll, pitch, yaw = euler
    q = quat_from_euler(roll, pitch, yaw)
    c = quat_to_dcm(q)
    # conventions.md: C_nb = Rz(ψ) Ry(θ) Rx(φ). Tolerance: a few ulps of O(1) entries.
    np.testing.assert_allclose(c, _rz(yaw) @ _ry(pitch) @ _rx(roll), atol=1e-14)
    # Oracle: scipy intrinsic 'ZYX' = Rz Ry Rx; scipy stores scalar-last.
    r = Rotation.from_euler("ZYX", [yaw, pitch, roll])
    np.testing.assert_allclose(c, r.as_matrix(), atol=1e-14)
    np.testing.assert_allclose(euler_from_quat(q), euler, atol=1e-12)


def test_quaternion_product_composes_rotations_and_exp_log_roundtrip():
    rng = np.random.default_rng(0)
    for _ in range(20):
        a, b = rng.normal(size=3), rng.normal(size=3) * 0.5
        qa, qb = quat_exp(a), quat_exp(b)
        # Hamilton product composes DCMs in the same order: C(qa ⊗ qb) = C(qa) C(qb).
        np.testing.assert_allclose(
            quat_to_dcm(quat_mul(qa, qb)), quat_to_dcm(qa) @ quat_to_dcm(qb), atol=1e-14
        )
        # Oracle: scipy rotation vector.
        np.testing.assert_allclose(quat_to_dcm(qa), Rotation.from_rotvec(a).as_matrix(), atol=1e-14)
        if np.linalg.norm(a) < np.pi:
            np.testing.assert_allclose(quat_log(qa), a, atol=1e-12)
    # Small-angle branch continuity at the 1e-4 switch: the series error is O(θ⁵) ≈ 1e-20.
    v = np.array([1.0, -2.0, 0.5]) / np.sqrt(5.25) * 1e-4
    np.testing.assert_allclose(quat_exp(v * (1 - 1e-12)), quat_exp(v * (1 + 1e-12)), atol=1e-15)


# --- Van Loan discretisation ------------------------------------------------------------------


def test_van_loan_double_integrator_closed_form():
    # ẋ = [[0,1],[0,0]] x + [0,1]ᵀ w, E[w wᵀ] = q δ.  Φ = [[1,Δ],[0,1]] and
    # Q_d = q ∫₀^Δ [s,1]ᵀ[s,1] ds = q [[Δ³/3, Δ²/2], [Δ²/2, Δ]]  (direct integration).
    q, dt = 0.7, 0.25
    phi, qd = van_loan([[0, 1], [0, 0]], [[q]], dt, g=[[0], [1]])
    np.testing.assert_allclose(phi, [[1, dt], [0, 1]], atol=1e-15)
    np.testing.assert_allclose(
        qd, q * np.array([[dt**3 / 3, dt**2 / 2], [dt**2 / 2, dt]]), rtol=1e-13
    )


@pytest.mark.oracle
def test_van_loan_matches_quadrature_oracle():
    rng = np.random.default_rng(3)
    f = rng.normal(size=(4, 4))
    g = rng.normal(size=(4, 2))
    qc = np.array([[0.3, 0.1], [0.1, 0.2]])
    dt = 0.4
    phi, qd = van_loan(f, qc, dt, g)
    np.testing.assert_allclose(phi, sla.expm(f * dt), rtol=1e-12)
    w = g @ qc @ g.T
    ref, _ = si.quad_vec(
        lambda s: sla.expm(f * s) @ w @ sla.expm(f.T * s), 0.0, dt, epsrel=1e-13, epsabs=0.0
    )
    # Tolerance: quadrature requested to 1e-13 relative; expm is accurate to ~1e-15·‖F Δt‖.
    np.testing.assert_allclose(qd, ref, rtol=1e-10, atol=1e-14)
    # First-order approximation converges as O(Δt²): halving Δt quarters the error
    # (observed-order window [1.8, 2.2] allows for the next term at these step sizes).
    e = [np.abs(first_order(f, qc, h, g)[1] - van_loan(f, qc, h, g)[1]).max() for h in (1e-2, 5e-3)]
    assert 1.8 < np.log2(e[0] / e[1]) < 2.2


def test_van_loan_rejects_bad_input():
    with pytest.raises(ValueError):
        van_loan(np.eye(2), np.eye(2), 0.0)
    with pytest.raises(ValueError):
        van_loan(np.eye(2), np.eye(3), 0.1)


# --- Linear KF --------------------------------------------------------------------------------


def test_kf_steady_state_equals_dare():
    # The a-priori covariance of a time-invariant KF converges to the stabilising solution of
    #   P = F P Fᵀ − F P Hᵀ (H P Hᵀ + R)⁻¹ H P Fᵀ + Q,
    # which is scipy's solve_discrete_are(Fᵀ, Hᵀ, Q, R) (A=Fᵀ, B=Hᵀ in its A ᵀXA form).
    kf = KalmanFilter(np.zeros(3), np.eye(3) * 10.0)
    prior = None
    for _ in range(2000):
        kf.predict(F3, Q3)
        new_prior = kf.P.copy()
        kf.update(np.zeros(2), H3, R3)
        if prior is not None and np.abs(new_prior - prior).max() < 1e-16:
            break
        prior = new_prior
    ref = sla.solve_discrete_are(F3.T, H3.T, Q3, R3)
    # Tolerance: the Riccati map is a contraction at the fixed point, so the converged iterate
    # differs from the exact solution by round-off amplified by 1/(1 − ρ) (ρ < 1 is the closed-
    # loop spectral radius); 1e-10 relative is a wide margin over ~1e-14.
    np.testing.assert_allclose(new_prior, ref, rtol=1e-10)


def test_joseph_form_equals_standard_form_at_optimal_gain():
    rng = np.random.default_rng(1)
    a = rng.normal(size=(3, 3))
    p = a @ a.T + np.eye(3)
    kf = KalmanFilter(np.zeros(3), p)
    res = kf.update([0.3, -0.2], H3, R3)
    standard = (np.eye(3) - res.gain @ H3) @ p
    # Algebraically identical for K = P Hᵀ S⁻¹; difference is round-off on O(1) entries.
    np.testing.assert_allclose(kf.P, standard, atol=1e-13)
    assert np.array_equal(kf.P, kf.P.T)


def test_non_positive_definite_covariance_is_reported():
    with pytest.raises(CovarianceError, match="smallest eigenvalue"):
        KalmanFilter(np.zeros(2), [[1.0, 2.0], [2.0, 1.0]])
    with pytest.raises(CovarianceError, match="non-finite"):
        UnscentedKalmanFilter(np.zeros(2), [[np.nan, 0.0], [0.0, 1.0]], alpha=1e-3)
    kf = KalmanFilter(np.zeros(1), [[1.0]])
    # An indefinite R is rejected on input (verification defect D2) ...
    with pytest.raises(CovarianceError, match="R is not positive semi-definite"):
        kf.update([0.0], [[1.0]], [[-2.0]])
    # ... and a singular S (valid PSD R = 0, uninformative H = 0) is still caught at the gain.
    with pytest.raises(CovarianceError, match="innovation covariance"):
        kf.update([0.0], [[0.0]], [[0.0]])


def test_kf_covariance_matches_monte_carlo_errors():
    # Covariance-propagation check: over N independent runs of the true linear-Gaussian system,
    # the run-averaged NEES at an epoch is χ²(N n)/N. Two epochs tested with Bonferroni
    # per-epoch level 0.5 % → family-wise false-alarm rate ≤ 1 %.
    from aeroforge.estimation import bonferroni_check, nees, run_rng

    n_runs, n_steps = 400, 25
    p0 = np.eye(3)
    out = np.empty((n_runs, n_steps))
    lq, lr, l0 = np.linalg.cholesky(Q3), np.linalg.cholesky(R3), np.linalg.cholesky(p0)
    for j in range(n_runs):
        rng = run_rng(7, j)
        x = l0 @ rng.standard_normal(3)
        kf = KalmanFilter(np.zeros(3), p0)
        for k in range(n_steps):
            x = F3 @ x + lq @ rng.standard_normal(3)
            kf.predict(F3, Q3)
            z = H3 @ x + lr @ rng.standard_normal(2)
            kf.update(z, H3, R3)
            out[j, k] = nees(x - kf.x, kf.P)
    ok, avg, bounds = bonferroni_check(out, 3, [4, 24], family_confidence=0.99)
    assert ok, (avg, bounds)


# --- UKF / EKF on linear systems --------------------------------------------------------------

F4 = np.array(
    [[1.0, 0.1, 0.0, 0.0], [0.0, 1.0, 0.0, 0.0], [0.0, 0.0, 1.0, 0.1], [0.0, 0.0, -0.05, 0.98]]
)
H4 = np.array([[1.0, 0.0, 0.5, 0.0], [0.0, 0.0, 1.0, 0.0]])
Q4 = np.diag([1e-3, 1e-2, 1e-3, 2e-2])
R4 = np.diag([0.05, 0.08])
X0 = np.array([1.0, -0.5, 2.0, 0.3])
P0 = np.diag([0.5, 0.2, 0.4, 0.1])


def _measurements(n):
    rng = np.random.default_rng(11)
    return rng.normal(size=(n, 2))


@pytest.mark.parametrize("alpha", [1e-3, 1.0])
def test_ukf_equals_kf_on_linear_gaussian_system(alpha):
    # The UT is exact for linear maps (mean and covariance), so UKF ≡ KF in exact arithmetic.
    # Round-off: sigma points sit at x ± α√n·σ and the weights scale as 1/α², so absolute
    # errors of order ε‖x‖/α² arise per step; over 20 steps we allow 20·100·ε/α² relative.
    kf = KalmanFilter(X0, P0)
    ukf = UnscentedKalmanFilter(X0, P0, MerweScaledSigmaPoints(4, alpha=alpha))
    tol = 20 * 100 * EPS / alpha**2
    for z in _measurements(20):
        kf.predict(F4, Q4)
        ukf.predict(lambda x: F4 @ x, Q4)
        rk = kf.update(z, H4, R4)
        ru = ukf.update(z, lambda x: H4 @ x, R4)
        np.testing.assert_allclose(ru.nis, rk.nis, rtol=tol)
    np.testing.assert_allclose(ukf.x, kf.x, rtol=tol, atol=tol)
    np.testing.assert_allclose(ukf.P, kf.P, rtol=tol, atol=tol * np.abs(kf.P).max())


@pytest.mark.parametrize("analytic_jacobian", [True, False])
def test_ekf_equals_kf_on_linear_system(analytic_jacobian):
    # With exact Jacobians the EKF performs the KF arithmetic → agreement to a few ulps (1e-13).
    # Central differences of a linear map are exact up to round-off ε‖f‖/δ with
    # δ = ε^{1/3}: ≈ 4e-11 relative, accumulated over 20 steps → 1e-8.
    kf = KalmanFilter(X0, P0)
    ekf = ExtendedKalmanFilter(X0, P0)
    tol = 1e-13 if analytic_jacobian else 1e-8
    fj = (lambda x: F4) if analytic_jacobian else None
    hj = (lambda x: H4) if analytic_jacobian else None
    for z in _measurements(20):
        kf.predict(F4, Q4)
        ekf.predict(lambda x: F4 @ x, Q4, jac=fj)
        kf.update(z, H4, R4)
        ekf.update(z, lambda x: H4 @ x, R4, jac=hj)
    np.testing.assert_allclose(ekf.x, kf.x, rtol=tol, atol=tol)
    np.testing.assert_allclose(ekf.P, kf.P, rtol=tol, atol=tol * np.abs(kf.P).max())


def test_ukf_and_ekf_equal_on_linear_system_with_input():
    b = np.array([[0.0], [0.1], [0.0], [0.05]])
    ukf = UnscentedKalmanFilter(X0, P0, MerweScaledSigmaPoints(4, alpha=1.0))
    ekf = ExtendedKalmanFilter(X0, P0)
    for i, z in enumerate(_measurements(10)):
        u = np.array([np.sin(i)])
        ukf.predict(lambda x, u: F4 @ x + b @ u, Q4, u=u)
        ekf.predict(lambda x, u: F4 @ x + b @ u, Q4, jac=lambda x, u: F4, u=u)
        ukf.update(z, lambda x: H4 @ x, R4)
        ekf.update(z, lambda x: H4 @ x, R4, jac=lambda x: H4)
    # α = 1 → round-off bound 10·100·ε ≈ 2e-13; use 1e-12.
    np.testing.assert_allclose(ukf.x, ekf.x, rtol=1e-12, atol=1e-12)
    np.testing.assert_allclose(ukf.P, ekf.P, rtol=1e-12, atol=1e-13)


# --- Unscented transform properties ------------------------------------------------------------


@pytest.mark.parametrize("alpha,kappa", [(1e-3, 0.0), (0.5, 0.0), (1.0, 1.0)])
def test_sigma_points_reproduce_mean_and_covariance(alpha, kappa):
    sp = MerweScaledSigmaPoints(4, alpha=alpha, kappa=kappa)
    wm, wc = sp.weights()
    np.testing.assert_allclose(wm.sum(), 1.0, atol=1e-15 / alpha**2)
    pts = sp.sigma_points(X0, P0)
    mean, cov, _ = unscented_transform(pts, wm, wc)
    # β enters only W₀^(c) whose deviation term is zero for the prior itself.
    tol = 100 * EPS / alpha**2
    np.testing.assert_allclose(mean, X0, atol=tol * 10)
    np.testing.assert_allclose(cov, P0, atol=tol)


@pytest.mark.parametrize("alpha", [1e-2, 0.5, 1.0])
def test_beta_two_is_exact_for_square_of_gaussian(alpha):
    # y = x², x ~ N(μ, σ²): E[y] = μ² + σ², Var[y] = 4μ²σ² + 2σ⁴ (Gaussian moments).
    # Scaled UT with n = 1, κ = 0 gives (derivation in docs/modules/estimation.md §UKF)
    # mean μ² + σ² and variance 4μ²σ² + β σ⁴, so β = 2 is exact for every α.
    mu, sig = 1.3, 0.4
    sp = MerweScaledSigmaPoints(1, alpha=alpha, beta=2.0)
    wm, wc = sp.weights()
    pts = sp.sigma_points(np.array([mu]), np.array([[sig**2]]))
    mean, cov, _ = unscented_transform(pts**2, wm, wc)
    tol = 100 * EPS / alpha**2
    np.testing.assert_allclose(mean[0], mu**2 + sig**2, rtol=tol)
    np.testing.assert_allclose(cov[0, 0], 4 * mu**2 * sig**2 + 2 * sig**4, rtol=tol)


def test_ukf_alpha_has_no_default():
    """alpha is required (DECISIONS D-035 addendum): omission raises an error that points to the
    published evidence and selection guidance, never a silent default."""
    for build in (
        lambda: MerweScaledSigmaPoints(2),
        lambda: UnscentedKalmanFilter(np.zeros(2), np.eye(2)),
    ):
        with pytest.raises(TypeError, match=r"alpha is required.*docs/modules/estimation\.md §1\.4"):
            build()
    with pytest.raises(ValueError, match="either points or alpha"):
        UnscentedKalmanFilter(np.zeros(2), np.eye(2), MerweScaledSigmaPoints(2, 0.5), alpha=0.5)
    a = UnscentedKalmanFilter(np.zeros(2), np.eye(2), alpha=0.5)
    assert a.points == MerweScaledSigmaPoints(2, 0.5)
    with pytest.raises(ValueError, match="alpha must be in"):
        UnscentedKalmanFilter(np.zeros(2), np.eye(2), alpha=0.0)
