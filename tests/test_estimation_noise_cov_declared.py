# ruff: noqa: RUF002, RUF003
"""Declared-error path of the noise-covariance check (decision D-035) and its error bounds.

* The congruence bound (:func:`congruence_bound`) is checked against the exact rational value of
  ``A B Aᵀ`` (``fractions.Fraction``: every float is an exact rational).
* The T3 matrices of re-check 2 (cancelling ``Φ P Φᵀ``), which the strict default rule rejects on
  purpose, are accepted when their round-off is declared through ``atol``.
* Every accepted matrix (either rule) passes the strict rule, is symmetric with a non-negative
  diagonal, and never gives the KF a negative posterior variance (A6).
"""

from __future__ import annotations

from fractions import Fraction

import numpy as np
import pytest
from aeroforge.estimation import (
    CovarianceError,
    KalmanFilter,
    as_noise_covariance,
    check_noise_covariance,
    congruence,
    congruence_bound,
    first_order,
    first_order_bounded,
    noise_cov_rtol,
    van_loan,
    van_loan_bounded,
)
from aeroforge.estimation._linalg import gamma


def _exact_congruence(a: np.ndarray, b: np.ndarray) -> list[list[Fraction]]:
    af = [[Fraction(float(x)) for x in row] for row in a]
    bf = [[Fraction(float(x)) for x in row] for row in b]
    m, k = a.shape
    ab = [[sum(af[i][r] * bf[r][c] for r in range(k)) for c in range(k)] for i in range(m)]
    return [[sum(ab[i][r] * af[j][r] for r in range(k)) for j in range(m)] for i in range(m)]


def _abs_err(x: np.ndarray, exact: list[list[Fraction]]) -> np.ndarray:
    return np.array(
        [
            [float(abs(Fraction(float(x[i, j])) - exact[i][j])) for j in range(x.shape[1])]
            for i in range(x.shape[0])
        ]
    )


# --- the congruence bound is rigorous ----------------------------------------------------------


def test_congruence_bound_holds_against_exact_rationals():
    """|fl(A B Aᵀ) − A B Aᵀ| ≤ bound for the raw product and its symmetrisation, 400 random
    cases with mixed magnitudes and forced cancellation (a row of A ≈ a multiple of another).
    Tolerance: none (the bound must hold exactly; the comparison is in exact arithmetic)."""
    rng = np.random.default_rng(2026_14)
    worst = 0.0
    for t in range(400):
        m, k = int(rng.integers(1, 6)), int(rng.integers(1, 6))
        a = rng.standard_normal((m, k)) * 10.0 ** rng.uniform(-8, 8, (m, 1))
        if t % 2 and m > 1:
            a[0] = a[1] * (1.0 + 1e-10 * rng.standard_normal())
        g = rng.standard_normal((k, k)) * 10.0 ** rng.uniform(-5, 5, (k, 1))
        b = g @ g.T
        exact = _exact_congruence(a, b)
        y = a @ b @ a.T
        s, bound = congruence(a, b)
        assert np.array_equal(bound, congruence_bound(a, b))
        for x in (y, s):
            err = _abs_err(x, exact)
            assert np.all(err <= bound), (t, float(np.max(err / bound)))
            worst = max(worst, float(np.max(np.where(bound > 0, err / bound, 0.0))))
    assert worst > 0.0  # the products did round (the test is not vacuous)


def test_congruence_bound_input_error_term():
    """b_atol propagates as |A| b_atol |A|ᵀ: with B = B* + E, |E| ≤ b_atol, the bound covers
    |fl(A B Aᵀ) − A B* Aᵀ| (exact arithmetic again)."""
    rng = np.random.default_rng(7)
    for _ in range(100):
        k = int(rng.integers(1, 5))
        a = rng.standard_normal((3, k))
        g = rng.standard_normal((k, k))
        b_star = g @ g.T
        e = 1e-6 * rng.uniform(-1, 1, (k, k))
        e = 0.5 * (e + e.T)
        b = b_star + e  # rounded; the declared |B − B*| bound must also cover that rounding
        b_atol = np.abs(e) + 4.0 * gamma(1) * np.abs(b)
        exact_star = _exact_congruence(a, b_star)
        err = _abs_err(a @ b @ a.T, exact_star)
        assert np.all(err <= congruence_bound(a, b, b_atol=b_atol))


# --- T3 companions: cancelling products accepted through the declared-error path ---------------


SEED_T3 = 13_2026 + 4  # the seed of verify_estimation_recheck2_noise_cov.py::test_a7_cancelling…


@pytest.mark.parametrize("delta", [0.0, 1e-6])
def test_t3_cancelling_products_accepted_with_declared_atol(delta):
    """Same 200 matrices as the T3 test (same seed, same draws, same ``phi @ p @ phi.T``).

    The strict rule rejects most of them by design (D-035); with the declared error they are all
    accepted. Declared error: the congruence bound of ``(Φ P) Φᵀ`` plus the rounding of forming
    ``P = fl(fl(v vᵀ)·s)``, which is within ``γ_2|v vᵀ s| ≤ γ_3|P|`` of the exactly PSD ``s·v vᵀ``
    (two roundings; doubled for the rounding of the bound).
    """
    rng = np.random.default_rng(SEED_T3)
    strict_rejected, projected = 0, 0
    for _ in range(200):
        n = int(rng.integers(3, 6))
        v = rng.standard_normal(n)
        p = np.outer(v, v) * 10.0 ** rng.uniform(-8, 8)
        phi = rng.standard_normal((n, n))
        phi[0] = delta * rng.standard_normal(n)
        phi[0, 0] += v[1]
        phi[0, 1] -= v[0]
        m = phi @ p @ phi.T
        try:
            as_noise_covariance(m, n, "M")
        except CovarianceError:
            strict_rejected += 1
        atol = congruence_bound(phi, p, b_atol=2.0 * gamma(3) * np.abs(p))
        out, info = check_noise_covariance(m, n, "M", atol=atol)
        projected += info.projected
        assert info.max_change_ratio <= 1.0
        assert np.all(np.abs(out - m) <= atol)
        assert np.array_equal(out, out.T) and np.all(np.diag(out) >= 0.0)
        as_noise_covariance(out, n, "M")  # the result passes the strict rule
    assert strict_rejected > 0  # the strict rule does reject these (the T3 xfail stays)


def test_round_off_eigenvalue_accepted_when_declared():
    """Companion of verify_estimation_recheck_noise_cov.py::test_round_off_negative_eigenvalue…:
    ``V diag(1, 0.3, −1e-13) Vᵀ`` is accepted when the caller declares how it was formed:
    a congruence of ``diag(1, 0.3, −1e-13)``, which is within ``diag(0, 0, 1e-13)`` of a PSD
    matrix. The strict rule rejects it by design (λ_min = −1e-13 ≫ τ(3) = 3.3e-15)."""
    rng = np.random.default_rng(20261210 + 1)  # that test's seed and construction
    q, r = np.linalg.qr(rng.standard_normal((3, 3)))
    v = q * np.sign(np.diag(r))
    lams = np.array([1.0, 0.3, -1e-13])
    m = (v * lams) @ v.T
    with pytest.raises(CovarianceError):
        as_noise_covariance(m, 3, "M")
    atol = congruence_bound(v, np.diag(lams), b_atol=np.diag([0.0, 0.0, 1e-13]))
    _out, info = check_noise_covariance(m, 3, "M", atol=atol)
    assert info.projected and info.max_change_ratio <= 1.0


# --- every accepted matrix is harmless (A6) and passes the strict rule ---------------------------


def _corr_min_eig(s: np.ndarray) -> float:
    d = np.sqrt(np.diag(s))
    pos = d > 0
    if not np.any(pos):
        return 0.0
    c = s[np.ix_(pos, pos)] / np.outer(d[pos], d[pos])
    return float(np.linalg.eigvalsh(c)[0])


def test_accepted_matrices_are_psd_and_harmless_in_the_kf():
    """Fuzz both rules: random matrices (PSD, slightly indefinite, indefinite, with zero-variance
    rows), random D scaling (1e±6 per component), and either no atol or a unit-covariant declared
    error ``atolᵢⱼ = ρ·√(|Mᵢᵢ Mⱼⱼ|)``, ρ log-uniform in [1e-16, 1e-6]. For every accepted R:
    symmetric, non-negative diagonal, correlation-form λ_min ≥ −τ(n), accepted again by the
    strict rule, and the KF (P = I, H = I) returns no negative posterior variance."""
    rng = np.random.default_rng(99)
    n_acc = n_proj = 0
    for t in range(600):
        n = int(rng.integers(2, 6))
        q, _ = np.linalg.qr(rng.standard_normal((n, n)))
        lam = rng.uniform(0.05, 1.0, n)
        lam[0] = (-1e-15, 0.0, -1e-9, -0.3)[t % 4]
        m = (q * lam) @ q.T
        if t % 5 == 0:
            m[-1, :] = 0.0
            m[:, -1] = 0.0
        d = 10.0 ** rng.uniform(-6, 6, n)
        m = d[:, None] * m * d[None, :]
        atol = None
        if t % 3:
            dd = np.sqrt(np.abs(np.diag(m)))
            atol = 10.0 ** rng.uniform(-16, -6) * np.outer(dd, dd)
        try:
            r, info = check_noise_covariance(m, n, "R", atol=atol)
        except CovarianceError:
            continue
        n_acc += 1
        n_proj += info.projected
        assert np.array_equal(r, r.T) and np.all(np.diag(r) >= 0.0)
        assert _corr_min_eig(r) >= -noise_cov_rtol(n)
        as_noise_covariance(r, n, "R")
        kf = KalmanFilter(np.zeros(n), np.eye(n))
        kf.update(np.zeros(n), np.eye(n), r)
        assert np.all(np.diag(kf.P) >= 0.0)
    assert n_acc > 200 and n_proj > 10, (n_acc, n_proj)


# --- bounded discretisations --------------------------------------------------------------------


def test_van_loan_bounded_matches_van_loan_and_covers_closed_form():
    """Same (Φ, Q_d) as van_loan, bit for bit; for the double integrator driven on velocity
    (closed form Q_d = q [[Δt³/3, Δt²/2], [Δt²/2, Δt]], derived in docs §2) the error is within
    e plus the rounding of the closed form itself (≤ 4u|Q|), and atol = e is accepted."""
    f, g = np.array([[0.0, 1.0], [0.0, 0.0]]), np.array([[0.0], [1.0]])
    for qpsd in (1e-8, 1.0, 1e8):
        for dt in (1e-4, 0.1, 1.0, 10.0):
            phi, qd, e = van_loan_bounded(f, [[qpsd]], dt, g=g)
            phi0, qd0 = van_loan(f, [[qpsd]], dt, g=g)
            assert np.array_equal(phi, phi0) and np.array_equal(qd, qd0)
            exact = qpsd * np.array([[dt**3 / 3, dt**2 / 2], [dt**2 / 2, dt]])
            assert np.all(np.abs(qd - exact) <= e + 4 * 2.0**-53 * np.abs(exact))
            _out, info = check_noise_covariance(qd, 2, "Qd", atol=e)
            assert info.max_change_ratio <= 1.0


def test_first_order_bounded_is_rigorous():
    """first_order_bounded returns first_order's matrices and a bound that holds against the
    exact rational G Qc Gᵀ Δt."""
    rng = np.random.default_rng(3)
    for _ in range(50):
        n, mm = int(rng.integers(1, 5)), int(rng.integers(1, 4))
        f = rng.standard_normal((n, n))
        g = rng.standard_normal((n, mm))
        h = rng.standard_normal((mm, mm))
        qc = h @ h.T
        dt = float(10.0 ** rng.uniform(-3, 0))
        phi, qd, e = first_order_bounded(f, qc, dt, g=g)
        phi0, qd0 = first_order(f, qc, dt, g=g)
        np.testing.assert_array_equal(phi, phi0)
        exact = _exact_congruence(g, qc)
        exact_dt = [[x * Fraction(dt) for x in row] for row in exact]
        assert np.all(_abs_err(qd, exact_dt) <= e)
        assert np.all(np.abs(qd - qd0) <= e)  # first_order forms the same product
