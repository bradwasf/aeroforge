# ruff: noqa: RUF002
"""Independent verification of the generic filter equations (KF/EKF/UKF, discretisation).

Written by the verifier without reference to tests/test_estimation_*.py. Every reference is
either derived in the docstring/comment next to the check or computed by an independent route
(different algebra, a different numerical method, or SciPy).
"""

from __future__ import annotations

import numpy as np
import pytest
import scipy.integrate as si
import scipy.linalg as sla

from aeroforge.estimation import (
    ExtendedKalmanFilter,
    KalmanFilter,
    MerweScaledSigmaPoints,
    UnscentedKalmanFilter,
    first_order,
    numerical_jacobian,
    van_loan,
)
from aeroforge.estimation.kf import joseph_update
from aeroforge.estimation.ukf import unscented_transform

EPS = np.finfo(float).eps


def _spd(rng, n, cond=10.0):
    a = rng.standard_normal((n, n))
    u, _ = np.linalg.qr(a)
    return u @ np.diag(np.geomspace(1.0, cond, n)) @ u.T


# --- 1. Joseph update ---------------------------------------------------------------------------


def test_joseph_equals_covariance_of_the_affine_error_map_for_any_gain():
    """Posterior error ``e⁺ = x − x⁺ = (I − KH) e⁻ − K v`` for *any* gain K.

    Independent assembly: ``Cov(e⁺) = A blkdiag(P, R) Aᵀ`` with ``A = [I − KH, −K]`` (one
    matrix product, no Joseph algebra). Tolerance: 1e-12 relative to ‖P‖ (a few products of
    O(1) matrices, round-off ≲ 1e2 ε).
    """
    rng = np.random.default_rng(1)
    for n, m in [(1, 1), (4, 2), (6, 3), (9, 9)]:
        p = _spd(rng, n)
        r = _spd(rng, m)
        h = rng.standard_normal((m, n))
        k = rng.standard_normal((n, m))  # deliberately sub-optimal
        a = np.hstack([np.eye(n) - k @ h, -k])
        ref = a @ sla.block_diag(p, r) @ a.T
        got = joseph_update(p, k, h, r)
        assert np.max(np.abs(got - ref)) <= 1e-12 * np.max(np.abs(ref))


def test_kf_update_matches_information_form():
    """Optimal update vs the information form ``P⁺ = (P⁻¹ + Hᵀ R⁻¹ H)⁻¹``,
    ``x⁺ = P⁺ (P⁻¹ x⁻ + Hᵀ R⁻¹ z)`` — an independent derivation (Bayes with Gaussian densities).
    Also ``K = P⁺ Hᵀ R⁻¹``. Tolerance 1e-10 relative (condition numbers ≤ 1e2, inverses).
    """
    rng = np.random.default_rng(2)
    for n, m in [(2, 1), (5, 3), (7, 7)]:
        p = _spd(rng, n, 100.0)
        r = _spd(rng, m, 100.0)
        h = rng.standard_normal((m, n))
        x = rng.standard_normal(n)
        z = rng.standard_normal(m)
        kf = KalmanFilter(x, p)
        res = kf.update(z, h, r)
        ri = np.linalg.inv(r)
        pinfo = np.linalg.inv(np.linalg.inv(p) + h.T @ ri @ h)
        xinfo = pinfo @ (np.linalg.solve(p, x) + h.T @ ri @ z)
        np.testing.assert_allclose(kf.P, pinfo, rtol=1e-10, atol=1e-12 * np.abs(pinfo).max())
        np.testing.assert_allclose(kf.x, xinfo, rtol=1e-10, atol=1e-10)
        np.testing.assert_allclose(res.gain, pinfo @ h.T @ ri, rtol=1e-9, atol=1e-11)
        # NIS = yᵀ S⁻¹ y with S = H P Hᵀ + R
        y = z - h @ x
        s = h @ p @ h.T + r
        assert res.nis == pytest.approx(float(y @ np.linalg.solve(s, y)), rel=1e-10)


def test_kf_predict_is_affine_moment_propagation():
    rng = np.random.default_rng(3)
    p = _spd(rng, 4)
    f = rng.standard_normal((4, 4))
    q = _spd(rng, 4, 3.0)
    b = rng.standard_normal((4, 2))
    u = rng.standard_normal(2)
    x = rng.standard_normal(4)
    kf = KalmanFilter(x, p)
    kf.predict(f, q, b, u)
    np.testing.assert_allclose(kf.x, f @ x + b @ u, rtol=1e-14)
    np.testing.assert_allclose(kf.P, f @ p @ f.T + q, rtol=1e-13)


# --- 2. Van Loan discretisation ----------------------------------------------------------------


def _qd_by_ode(f, w, dt):
    """Q_d as the solution at Δt of the Lyapunov ODE ``Q̇ = F Q + Q Fᵀ + W``, ``Q(0) = 0``.

    (Differentiate ``Q(t) = ∫₀ᵗ e^{Fs} W e^{Fᵀs} ds`` under the substitution s → t − s.)
    Integrated with DOP853 at rtol 1e-12: an independent route to the same integral.
    """
    n = f.shape[0]
    sol = si.solve_ivp(
        lambda _t, y: (f @ y.reshape(n, n) + y.reshape(n, n) @ f.T + w).ravel(),
        (0.0, dt),
        np.zeros(n * n),
        method="DOP853",
        rtol=1e-12,
        atol=1e-18,
    )
    return sol.y[:, -1].reshape(n, n)


@pytest.mark.parametrize("case", ["random6", "nonnormal", "ins15"])
def test_van_loan_matches_expm_and_lyapunov_ode(case):
    rng = np.random.default_rng(4)
    if case == "random6":
        f = rng.standard_normal((6, 6))
        g = rng.standard_normal((6, 3))
        qc = _spd(rng, 3)
        dt = 0.3
    elif case == "nonnormal":
        # Jordan block (defective F): e^{Ft} has polynomial terms, a classic quadrature trap.
        f = np.diag([-0.5] * 4) + np.diag([1.0] * 3, 1)
        g = np.eye(4)[:, [3]]
        qc = np.array([[2.0]])
        dt = 1.7
    else:
        from aeroforge.estimation import InsNoise, NavState
        from aeroforge.estimation.ins import error_dynamics
        from aeroforge.estimation.quaternion import quat_from_euler

        s = NavState(np.zeros(3), np.array([50.0, 0, 0]), quat_from_euler(0.3, 0.1, 1.0))
        f, g, qc = error_dynamics(
            s,
            np.array([0.1, -0.05, 0.2]),
            np.array([1.0, 0.5, -10.0]),
            InsNoise(3e-4, 1e-3, 1e-6, 1e-5, gyro_bias_tau=100.0),
        )
        dt = 0.05
    phi, qd = van_loan(f, qc, dt, g)
    # Φ against SciPy expm directly (identical algorithm on a smaller matrix ⇒ 1e-12 rel).
    np.testing.assert_allclose(phi, sla.expm(f * dt), rtol=1e-12, atol=1e-13)
    # Q_d against the ODE solution; DOP853 at rtol 1e-12 ⇒ accept 1e-8 relative to max|Q_d|.
    ref = _qd_by_ode(f, g @ qc @ g.T, dt)
    assert np.max(np.abs(qd - ref)) <= 1e-8 * np.max(np.abs(ref))
    assert np.allclose(qd, qd.T, atol=0.0)
    assert np.min(np.linalg.eigvalsh(qd)) >= -1e-12 * np.max(np.abs(qd))


def test_van_loan_scalar_ou_closed_form():
    """Scalar OU ``ẋ = −x/τ + w``, ``E[ww] = q δ``: ``Φ = e^{−Δt/τ}``,
    ``Q_d = (qτ/2)(1 − e^{−2Δt/τ})`` (integrate ``e^{−2s/τ}``). 1e-13 relative."""
    for tau, dt, q in [(1.0, 0.01, 2.0), (100.0, 0.5, 1e-6), (0.1, 3.0, 5.0)]:
        phi, qd = van_loan([[-1.0 / tau]], [[q]], dt)
        assert phi[0, 0] == pytest.approx(np.exp(-dt / tau), rel=1e-13)
        assert qd[0, 0] == pytest.approx(0.5 * q * tau * -np.expm1(-2 * dt / tau), rel=1e-12)


def test_first_order_is_consistent_to_first_order():
    """``I + FΔt``, ``WΔt`` must differ from Van Loan by O(Δt²): halving Δt quarters the error.
    Accept local order in [1.9, 2.1] (asymptotic regime ‖F‖Δt ≤ 1e-2)."""
    rng = np.random.default_rng(5)
    f = rng.standard_normal((5, 5))
    qc = _spd(rng, 5)
    errs = []
    for dt in (4e-3, 2e-3):
        p1, q1 = first_order(f, qc, dt)
        p2, q2 = van_loan(f, qc, dt)
        errs.append((np.abs(p1 - p2).max(), np.abs(q1 - q2).max()))
    orders = np.log2(np.array(errs[0]) / np.array(errs[1]))
    assert np.all((orders > 1.9) & (orders < 2.1)), orders


# --- 3. Unscented transform --------------------------------------------------------------------

UT_PARAMS = [(1e-3, 2.0, 0.0), (0.5, 2.0, 0.0), (1.0, 2.0, 0.0), (1.0, 0.0, 1.0)]


def _ut(points_obj, x, p, fun):
    chi = points_obj.sigma_points(x, p)
    wm, wc = points_obj.weights()
    ys = np.array([np.atleast_1d(fun(c)) for c in chi])
    return unscented_transform(ys, wm, wc), chi, wm, wc


@pytest.mark.parametrize(("alpha", "beta", "kappa"), UT_PARAMS)
def test_ut_reproduces_mean_and_covariance_of_affine_maps(alpha, beta, kappa):
    """For ``y = A x + b`` the UT is exact for any (α, β, κ): mean ``A μ + b`` (needs
    Σ W^(m) = 1) and covariance ``A P Aᵀ`` (the central deviation is zero, so W₀^(c) drops out).
    Round-off: the scaled points sit at ``√(α²n) σ`` and W₀ ≈ −1/α², so the error is
    ≈ (n/α²) ε relative; accept ``1e3 · ε / α²``."""
    rng = np.random.default_rng(6)
    n = 5
    pts = MerweScaledSigmaPoints(n, alpha, beta, kappa)
    wm, wc = pts.weights()
    assert wm.sum() == pytest.approx(1.0, abs=1e3 * EPS / alpha**2)
    x = rng.standard_normal(n)
    p = _spd(rng, n)
    a = rng.standard_normal((3, n))
    b = rng.standard_normal(3)
    (mean, cov, _), chi, _, _ = _ut(pts, x, p, lambda c: a @ c + b)
    tol = 1e3 * EPS / alpha**2
    np.testing.assert_allclose(mean, a @ x + b, atol=tol * 10)
    np.testing.assert_allclose(cov, a @ p @ a.T, atol=tol * np.abs(a @ p @ a.T).max() * 10)
    # The sigma points themselves: weighted sample mean/cov reproduce (x, P).
    d = chi - x
    np.testing.assert_allclose((d.T * wc) @ d, p, atol=tol * np.abs(p).max() * 10)


@pytest.mark.parametrize(("alpha", "beta", "kappa"), UT_PARAMS)
def test_ut_quadratic_map_moments(alpha, beta, kappa):
    """``y = xᵀ A x + cᵀ x`` with ``x ~ N(μ, P)``.

    Exact moments (Gaussian identities): ``E y = μᵀAμ + tr(AP) + cᵀμ``,
    ``Cov(x, y) = P (2Aμ + c)``, ``Var y = 2 tr(APAP) + (2Aμ + c)ᵀ P (2Aμ + c)``.

    Derived UT result (verifier's derivation). Whiten ``x = μ + L z`` (L = chol P) and write
    ``y = zᵀ D z + gᵀ z + const`` with ``D = Lᵀ A L``, ``g = Lᵀ(2Aμ + c)``. The sigma points are
    ``z = 0, ±s eᵢ`` with ``s² = n + λ = α²(n + κ)``. Then (sum over i of the 2n points)

    * UT mean ``= const + Σᵢ Dᵢᵢ`` — **exact** for every (α, β, κ);
    * UT cross-cov ``= L g`` — **exact** (odd terms cancel pairwise);
    * UT var ``= gᵀg + s² Σᵢ Dᵢᵢ² + (β − α²)(Σᵢ Dᵢᵢ)²`` versus the exact
      ``gᵀg + 2‖D‖_F²``. For n = 1 this is exact iff ``α²κ + β = 2`` (β = 2, κ = 0 ✓);
      for n > 1 the UT misses off-diagonal ``D`` terms (a known limitation, not a defect).

    The implementation is compared to the derived UT value (checks weights/points exactly) and,
    where the derivation says so, to the exact moment. Tolerance ``1e4 ε / α²`` relative.
    """
    rng = np.random.default_rng(7)
    for n in (1, 4):
        pts = MerweScaledSigmaPoints(n, alpha, beta, kappa)
        mu = rng.standard_normal(n)
        p = _spd(rng, n)
        a = rng.standard_normal((n, n))
        a = 0.5 * (a + a.T)
        c = rng.standard_normal(n)
        (mean, var, _), chi, _wm, wc = _ut(pts, mu, p, lambda x, a=a, c=c: x @ a @ x + c @ x)
        cross = ((chi - mu).T * wc) @ (np.array([x @ a @ x + c @ x for x in chi]) - mean)
        tol = 1e4 * EPS / alpha**2
        e_mean = mu @ a @ mu + np.trace(a @ p) + c @ mu
        lin = 2 * a @ mu + c
        e_var = 2 * np.trace(a @ p @ a @ p) + lin @ p @ lin
        lo = np.linalg.cholesky(p)
        d = lo.T @ a @ lo
        g = lo.T @ lin
        s2 = alpha**2 * (n + kappa)
        ut_var = g @ g + s2 * np.sum(np.diag(d) ** 2) + (beta - alpha**2) * np.trace(d) ** 2
        assert mean[0] == pytest.approx(e_mean, rel=tol, abs=tol)
        np.testing.assert_allclose(cross, p @ lin, rtol=tol * 10, atol=tol * 10)
        assert var[0, 0] == pytest.approx(ut_var, rel=tol * 10)
        if n == 1 and alpha**2 * kappa + beta == 2.0:
            assert var[0, 0] == pytest.approx(e_var, rel=tol * 10)


def test_ukf_weights_closed_form():
    """Wan & van der Merwe scaled UT weights recomputed from the formulas in the brief."""
    for n, a, b, k in [(3, 1e-3, 2.0, 0.0), (7, 0.3, 2.0, 1.0), (2, 1.0, 0.0, 1.0)]:
        lam = a * a * (n + k) - n
        # n + lam = a^2 (n + k) is formed directly: forming it as ((a^2 (n+k) - n) + n) cancels digits
        # (2.9e-11 relative at a = 1e-3; re-check defect R2), which made this reference itself
        # inexact. Changed by the coordinator when R2 was fixed; the formulas are unchanged.
        n_plus_lam = a * a * (n + k)
        wm, wc = MerweScaledSigmaPoints(n, a, b, k).weights()
        assert wm[0] == pytest.approx(lam / n_plus_lam, rel=1e-14)
        assert wc[0] == pytest.approx(lam / n_plus_lam + 1 - a * a + b, rel=1e-14)
        np.testing.assert_allclose(wm[1:], 1 / (2 * n_plus_lam), rtol=1e-14)
        np.testing.assert_allclose(wc[1:], 1 / (2 * n_plus_lam), rtol=1e-14)


# --- 4. EKF Jacobian conventions ----------------------------------------------------------------


def _f_nl(x):
    return np.array([x[0] + 0.1 * np.sin(x[1]), x[1] * np.exp(-0.2 * x[0]), x[2] + x[0] * x[1]])


def _jf(x):
    return np.array(
        [
            [1.0, 0.1 * np.cos(x[1]), 0.0],
            [-0.2 * x[1] * np.exp(-0.2 * x[0]), np.exp(-0.2 * x[0]), 0.0],
            [x[1], x[0], 1.0],
        ]
    )


def _h_nl(x):
    return np.array([np.hypot(x[0], x[1]), np.arctan2(x[1], x[0])])


def _jh(x):
    r2 = x[0] ** 2 + x[1] ** 2
    r = np.sqrt(r2)
    return np.array([[x[0] / r, x[1] / r, 0.0], [-x[1] / r2, x[0] / r2, 0.0]])


def test_numerical_jacobian_layout_and_accuracy():
    """Shape (m, n) with J[i, j] = ∂fᵢ/∂xⱼ; central differences with δ = ε^{1/3}: error
    ≈ ε^{2/3} ≈ 4e-11 times third-derivative scale ⇒ accept 1e-8."""
    x = np.array([1.3, -0.7, 2.0])
    np.testing.assert_allclose(numerical_jacobian(_f_nl, x), _jf(x), atol=1e-8)
    jh = numerical_jacobian(_h_nl, x)
    assert jh.shape == (2, 3)
    np.testing.assert_allclose(jh, _jh(x), atol=1e-8)


def test_ekf_linearises_at_prior_for_predict_and_at_predicted_for_update():
    """EKF predict uses F(x̂_{k|k}), update uses H(x̂_{k|k−1}) (standard EKF). Computed by hand
    with the analytic Jacobians; 1e-12 relative (same operations, different code)."""
    x0 = np.array([1.3, -0.7, 2.0])
    p0 = np.diag([0.2, 0.1, 0.3])
    q = np.diag([1e-3, 2e-3, 3e-3])
    r = np.diag([0.05, 0.01])
    z = np.array([1.6, -0.4])
    for jac in (_jf, None):
        ekf = ExtendedKalmanFilter(x0, p0)
        ekf.predict(_f_nl, q, jac=jac)
        x1 = _f_nl(x0)
        f = _jf(x0)
        p1 = f @ p0 @ f.T + q
        tol = 1e-12 if jac is not None else 1e-8
        np.testing.assert_allclose(ekf.x, x1, rtol=1e-15)
        np.testing.assert_allclose(ekf.P, p1, rtol=tol, atol=tol)
        ekf.update(z, _h_nl, r, jac=_jh if jac is not None else None)
        h = _jh(x1)
        s = h @ p1 @ h.T + r
        k = p1 @ h.T @ np.linalg.inv(s)
        np.testing.assert_allclose(ekf.x, x1 + k @ (z - _h_nl(x1)), rtol=tol, atol=tol)
        ikh = np.eye(3) - k @ h
        np.testing.assert_allclose(ekf.P, ikh @ p1 @ ikh.T + k @ r @ k.T, rtol=1e-8, atol=1e-10)


def test_ukf_linear_gaussian_equals_kf_over_many_steps():
    """Linear model ⇒ UKF ≡ KF (exactness of the UT for affine maps). α = 1e-3 suffers
    ≈ ε/α² = 2e-10 relative round-off per step; accept 1e-7 after 50 steps."""
    rng = np.random.default_rng(8)
    f = np.array([[1.0, 0.1, 0.0], [0.0, 1.0, 0.1], [0.0, 0.0, 0.98]])
    h = np.array([[1.0, 0.0, 0.0], [0.0, 0.0, 1.0]])
    q = np.diag([1e-4, 1e-3, 1e-2])
    r = np.diag([0.1, 0.05])
    x0 = np.zeros(3)
    p0 = np.eye(3)
    kf, ukf = KalmanFilter(x0, p0), UnscentedKalmanFilter(x0, p0, alpha=1e-3)
    for _ in range(50):
        z = rng.standard_normal(2)
        kf.predict(f, q)
        ukf.predict(lambda x: f @ x, q)
        kf.update(z, h, r)
        ukf.update(z, lambda x: h @ x, r)
    np.testing.assert_allclose(ukf.x, kf.x, rtol=1e-7, atol=1e-9)
    np.testing.assert_allclose(ukf.P, kf.P, rtol=1e-7, atol=1e-10)
