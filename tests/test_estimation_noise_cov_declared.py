"""Declared-error path of the noise-covariance check (``atol``) and its error bounds.

* The congruence bound (:func:`congruence_bound`) is checked against the exact rational value of
  ``A B Aᵀ`` (``fractions.Fraction``: every float is an exact rational).
* The T3 matrices of re-check 2 (cancelling ``Φ P Φᵀ``), which the strict default rule rejects on
  purpose, are accepted when their round-off is declared through ``atol``.
* Every accepted matrix (either rule) passes the strict rule, is symmetric with a non-negative
  diagonal, and never gives the KF a negative posterior variance (A6).
"""

from __future__ import annotations

import functools
import itertools
from fractions import Fraction

import numpy as np
import pytest
import scipy.linalg as sla

from aeroforge.estimation import (
    BoundedDiscretization,
    CovarianceError,
    GnssInsEskf,
    InsNoise,
    KalmanFilter,
    NavState,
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
from aeroforge.estimation import _linalg as la
from aeroforge.estimation._linalg import gamma
from aeroforge.estimation.ins import error_dynamics
from aeroforge.estimation.quaternion import quat_from_euler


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

    The strict rule rejects most of them by design (round-off must be declared via ``atol``); with the declared error they are all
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
    e plus the rounding of the closed form itself (≤ 4u|Q|), and atol = e is accepted. Holds
    for both ways of obtaining ‖L‖; the result is labelled as containing an estimate."""
    f, g = np.array([[0.0, 1.0], [0.0, 0.0]]), np.array([[0.0], [1.0]])
    for qpsd, dt, how in itertools.product(
        (1e-8, 1.0, 1e8), (1e-4, 0.1, 1.0, 10.0), ("bound", "exact")
    ):
        res = van_loan_bounded(f, [[qpsd]], dt, g=g, expm_conditioning=how)
        phi, qd, e = res.phi, res.qd, res.atol
        assert not res.is_rigorous and "estimate" in res.estimate
        np.testing.assert_array_equal(e, res.atol_rigorous + res.atol_estimated)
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
        res = first_order_bounded(f, qc, dt, g=g)
        phi, qd, e = res.phi, res.qd, res.atol
        assert res.is_rigorous and not np.any(res.atol_estimated) and "truncation" in res.excludes
        phi0, qd0 = first_order(f, qc, dt, g=g)
        np.testing.assert_array_equal(phi, phi0)
        exact = _exact_congruence(g, qc)
        exact_dt = [[x * Fraction(dt) for x in row] for row in exact]
        assert np.all(_abs_err(qd, exact_dt) <= e)
        assert np.all(np.abs(qd - qd0) <= e)  # first_order forms the same product


# --- internally computed covariances: the ESKF's discretised process noise ----------------------


def _random_nav(rng):
    e = rng.uniform(-np.pi, np.pi, 3)
    e[1] /= 2.0
    return NavState(
        p=rng.normal(size=3) * 1e3,
        v=rng.normal(size=3) * 50.0,
        q=quat_from_euler(*e),
        bg=rng.normal(size=3) * 1e-3,
        ba=rng.normal(size=3) * 1e-2,
    )


def test_eskf_van_loan_qd_round_off_is_declared_not_rejected():
    """With zero bias-noise densities the exact Q_d has zero bias rows, but van_loan returns
    variances like -1.4e-38 there: the strict rule rejects them (measured 60 of 300 random
    states, all at Δt = 1 s, 60 of 75 there). Through the declared path (atol from van_loan_bounded) every one is accepted,
    changed by at most the declared error, and the result passes the strict rule."""
    rng = np.random.default_rng(1)
    noise = InsNoise(1e-3, 1e-4)
    n_strict_rejected = 0
    for k in range(300):
        f, g, qc = error_dynamics(
            _random_nav(rng),
            rng.normal(size=3) * 0.5,
            rng.normal(size=3) * 3 + [0, 0, -9.8],
            noise,
        )
        res = van_loan_bounded(f, qc, (0.0025, 0.01, 0.1, 1.0)[k % 4], g)
        try:
            as_noise_covariance(res.qd, 15, "Qd")
        except CovarianceError:
            n_strict_rejected += 1
        out, info = check_noise_covariance(res.qd, 15, "Qd", atol=res.atol)
        assert info.max_change_ratio <= 1.0
        as_noise_covariance(out, 15, "accepted Qd")  # post-condition
    assert n_strict_rejected >= 30, n_strict_rejected  # the case is exercised (60 measured)


@pytest.mark.parametrize("disc", ["van_loan", "first_order"])
def test_eskf_validates_its_qd_and_labels_the_estimate(disc):
    """Every ESKF step validates its computed Q_d through the declared path and records the
    discretisation with its labelled error declaration; the Van Loan expm term is marked as an
    estimate, the first-order rounding bound as rigorous."""
    rng = np.random.default_rng(7)
    n_projected = 0
    for _ in range(40):
        kf = GnssInsEskf(
            _random_nav(rng), np.eye(15) * 1e-2, InsNoise(1e-3, 1e-4), discretization=disc
        )
        gy, ac = rng.normal(size=3) * 0.5, rng.normal(size=3) * 3 + [0, 0, -9.8]
        kf.propagate(gy, ac, gy, ac, 1.0)  # Δt = 1 s: where van_loan's round-off shows
        res, info = kf.last_process_noise
        assert isinstance(res, BoundedDiscretization) and res.method == disc
        assert info.max_change_ratio <= 1.0
        n_projected += info.projected
        if disc == "van_loan":
            assert not res.is_rigorous and "estimate" in res.estimate
            assert "not a bound" in res.estimate
        else:
            assert res.is_rigorous and res.estimate == ""
    if disc == "van_loan":
        assert n_projected >= 20  # round-off repaired within atol (37 of 40 measured)


def test_eskf_rejects_qd_outside_its_declared_error_without_state_change():
    """A Q_d that is not within its declared error of a PSD matrix is rejected (not silently
    used), and the filter is left untouched."""
    kf = GnssInsEskf(
        NavState(np.zeros(3), np.array([20.0, 0, 0]), np.array([1.0, 0, 0, 0])),
        np.eye(15) * 1e-2,
        InsNoise(1e-3, 1e-3),
    )
    good = kf._disc

    def corrupted(f, qc, dt, g):
        r = good(f, qc, dt, g)
        bad = r.qd.copy()
        bad[0, 0] = -1e-6  # negative variance far beyond atol
        return BoundedDiscretization(
            bad, bad, r.atol, r.atol_rigorous, r.atol_estimated, r.method, r.estimate, r.excludes
        )

    kf._disc = corrupted
    x, p, t, n_ep = kf.state, kf.P.copy(), kf.t, len(kf._epochs)
    with pytest.raises(CovarianceError, match="ESKF discretised process noise Q_d"):
        kf.propagate(np.zeros(3), [0, 0, -9.80665], np.zeros(3), [0, 0, -9.80665], 0.01)
    assert kf.state is x and np.array_equal(kf.P, p) and kf.t == t
    assert len(kf._epochs) == n_ep and kf._epochs[-1].imu is None


# --- round 3 (report §16): rigorous discretisation bounds, monotone and complete verdict -------

ETA = 2.0**-1074


def _md(f, w, dt):
    n = f.shape[0]
    m = np.zeros((2 * n, 2 * n))
    m[:n, :n] = -f
    m[:n, n:] = w
    m[n:, n:] = f.T
    return m * dt


def _exact_sym_product(phi, e12):
    n = phi.shape[0]
    p = [
        [sum(Fraction(phi[i, k]) * Fraction(e12[k, j]) for k in range(n)) for j in range(n)]
        for i in range(n)
    ]
    return [[(p[i][j] + p[j][i]) / 2 for j in range(n)] for i in range(n)]


def test_van_loan_atol_rigorous_covers_the_symmetrised_qd_on_the_verifiers_cases():
    """R3-D1: on the verifier's 300 normal-range cases (seed 7, where the unsymmetrised bound
    failed in 7 entries of 5 cases, up to 77×), atol_rigorous now bounds |Q̂_d − sym(Φ̂Ê₁₂)|
    exactly, and the cases where it matters, (|Φ||E₁₂|)ⱼᵢ > 3(|Φ||E₁₂|)ᵢⱼ, are exercised."""
    rng = np.random.default_rng(7)
    lopsided = 0
    for t in range(300):
        n = int(rng.integers(2, 5))
        f = rng.standard_normal((n, n)) * 10 ** rng.uniform(-2, 1)
        if t % 2:
            f = np.triu(f) + np.triu(rng.standard_normal((n, n)) * 10 ** rng.uniform(0, 3), 1)
        g = rng.standard_normal((n, int(rng.integers(1, n + 1)))) * 10 ** rng.uniform(-3, 3, (n, 1))
        dt = 10 ** rng.uniform(-2, 0.5)
        try:
            r = van_loan_bounded(f, np.eye(g.shape[1]), dt, g)
        except ValueError:
            continue
        w, _ = congruence(g, np.eye(g.shape[1]))
        e = sla.expm(_md(f, w, dt))
        phi, e12 = e[n:, n:].T, e[:n, n:]
        b = np.abs(phi) @ np.abs(e12)
        lopsided += int(np.any(b.T > 3 * b))
        ex = _exact_sym_product(phi, e12)
        for i in range(n):
            for j in range(n):
                assert abs(Fraction(r.qd[i, j]) - ex[i][j]) <= Fraction(r.atol_rigorous[i, j])
    assert lopsided >= 5


def test_rigorous_bounds_hold_with_gradual_underflow():
    """R3-D2: subnormal and near-underflow inputs, checked against exact rationals, for
    first_order_bounded (whole atol) and van_loan_bounded (atol_rigorous)."""
    rng = np.random.default_rng(31)
    n_sub = 0
    for _ in range(300):
        n = int(rng.integers(1, 4))
        qc = np.diag(rng.integers(1, 50, n).astype(float) * ETA * 2.0 ** rng.integers(0, 60))
        dt = float(rng.choice([0.5, 0.3, 1.0 / 3.0, 0.01, 2.0]))
        r = first_order_bounded(np.zeros((n, n)), qc, dt)
        for i in range(n):
            err = abs(Fraction(r.qd[i, i]) - Fraction(qc[i, i]) * Fraction(dt))
            assert err <= Fraction(r.atol[i, i])
            n_sub += r.qd[i, i] < 2.0**-1022
        f = rng.standard_normal((n, n)) * 0.3
        rv = van_loan_bounded(f, qc, dt)
        e = sla.expm(_md(f, qc, dt))
        ex = _exact_sym_product(e[n:, n:].T, e[:n, n:])
        for i in range(n):
            for j in range(n):
                assert abs(Fraction(rv.qd[i, j]) - ex[i][j]) <= Fraction(rv.atol_rigorous[i, j])
    assert n_sub > 100  # the subnormal range is exercised
    r = first_order_bounded([[0.0]], [[3 * ETA]], 0.5)  # the verifier's example
    assert abs(Fraction(r.qd[0, 0]) - Fraction(3 * ETA) / 2) <= Fraction(r.atol[0, 0])


def _exactly_feasible(rng):
    """(M, atol) with a symmetric PSD P (a sum of integer rank-one terms, exact in floats) and
    |M − P| ≤ atol exactly (integers, then a power-of-two unit change, also exact)."""
    n = int(rng.integers(1, 6))
    k = int(rng.integers(1, n + 1))
    v = rng.integers(-20, 21, (n, k)).astype(float)
    p = v @ v.T  # exact: small integers
    atol = rng.integers(0, 30, (n, n)).astype(float)
    e = np.trunc(rng.uniform(-1, 1, (n, n)) * atol)  # |e| ≤ atol, integers
    m = p + e  # exact
    scale = 2.0 ** int(rng.integers(-60, 60))
    return m * scale, atol * scale


def test_declared_verdict_is_complete_and_monotone():
    """R3-D4: every matrix exactly within atol of a PSD matrix is accepted (completeness), at
    every slack k ≥ 1 (monotone), and every returned matrix passes the strict rule. On random
    indefinite matrices the verdict over k = 0.5 … 1000 is monotone (once accepted, accepted)."""
    rng = np.random.default_rng(2026_12)
    decisions = {"within_atol": 0, "not_excluded": 0}
    for _ in range(1500):
        m, atol = _exactly_feasible(rng)
        for k in (1.0, 1.5, 2.0, 1e3):
            out, info = check_noise_covariance(m, m.shape[0], "M", atol=k * atol)
            as_noise_covariance(out, m.shape[0], "out")
            if k == 1.0:
                decisions[info.decision] += 1
                if info.decision == "within_atol":
                    assert info.max_change_ratio <= 1.0
    # Both outcomes occur (measured: 654 within_atol, 846 not_excluded of 1500; the first
    # version of this test guessed > 1000 within_atol before running, report §16). Every
    # not_excluded case here is exactly feasible and was rejected by the round-2 rule.
    assert decisions["within_atol"] > 300 and decisions["not_excluded"] > 300
    rng = np.random.default_rng(5)
    n_mixed = 0
    for _ in range(400):
        n = int(rng.integers(2, 5))
        q, _ = np.linalg.qr(rng.standard_normal((n, n)))
        lam = 10.0 ** rng.uniform(-3, 1, n)
        lam[0] = -(10.0 ** rng.uniform(-8, -1))
        m = (q * lam) @ q.T
        base = np.abs(rng.standard_normal((n, n))) * 10.0 ** rng.uniform(-9, -2)
        verdicts = []
        for k in (0.5, 1.0, 1.5, 2.0, 4.0, 10.0, 1e3):
            try:
                as_noise_covariance(m, n, "M", atol=k * (base + base.T))
                verdicts.append(True)
            except CovarianceError:
                verdicts.append(False)
        assert verdicts == sorted(verdicts)
        n_mixed += len(set(verdicts)) == 2
    assert n_mixed > 30  # the verdict actually changes with k on many matrices


def test_not_excluded_acceptance_is_flagged():
    """A matrix exactly within atol of [[1, 1], [1, 1]] (dyadic, so exact) is accepted at every
    multiple of atol; where no candidate is within atol it is flagged "not_excluded" with
    max_change_ratio > 1, and the returned matrix passes the strict rule. A real violation is
    proven and rejected.

    Corrected in round 4 (report §18.3): the round-3 version used ``1 − 1e-6`` and ``atol = 1e-6``,
    claiming exact feasibility. In binary64 ``|fl(1 − 1e-6) − 1|`` exceeds ``fl(1e-6)`` by
    2.9e-17, so that matrix is *not* within atol; the exact 2×2 test of round 4 proves it."""
    m = np.array([[1.0, 1.0], [1.0, 1.0 - 2.0**-20]])
    atol = np.array([[2.0**-66, 2.0**-66], [2.0**-66, 2.0**-20]])
    decisions = []
    for k in (1.0, 1.5, 2.0, 10.0, 1e3):
        out, info = check_noise_covariance(m, 2, "M", atol=k * atol)
        decisions.append(info.decision)
        if info.decision == "within_atol":
            assert info.max_change_ratio <= 1.0
        else:
            assert info.decision == "not_excluded" and info.max_change_ratio > 1.0
        as_noise_covariance(out, 2, "out")
    assert "not_excluded" in decisions  # measured: within_atol at 1×, not_excluded at 1.5×–1e3×
    with pytest.raises(CovarianceError, match=r"\(proven\)"):
        as_noise_covariance(m, 2, "M", atol=np.array([[2.0**-66, 2.0**-66], [2.0**-66, 2.0**-21]]))
    # the round-3 example, which is not within atol in binary64, is now proven infeasible
    with pytest.raises(CovarianceError, match=r"2x2 submatrix"):
        as_noise_covariance(
            np.array([[1.0, 1.0], [1.0, 1.0 - 1e-6]]),
            2,
            "M",
            atol=np.array([[1e-20, 1e-20], [1e-20, 1e-6]]),
        )


# --- round 4: whole double range (R4-D1, R4-D2), 2×2 test and S vectors (R4-D4), Δt (R4-D3) ---


def _decision(m, atol):
    try:
        return check_noise_covariance(m, m.shape[0], "M", atol=atol)[1].decision
    except CovarianceError:
        return "rejected"


def _odd_mantissas(rng, shape):
    """Floats with full 53-bit odd mantissas (the hardest case for exact rescaling)."""
    return (rng.integers(2**52, 2**53, shape) | 1).astype(float) * rng.choice([-1.0, 1.0], shape)


def test_pow2_exponent_is_exact_and_in_range():
    """R4-D1/D2: the rescaling exponent never costs a rounding (round trip bit-identical, no
    overflow), is even, is 0 in the normal window, and reaches the target when exactness
    allows."""
    rng = np.random.default_rng(2026_51)
    hit_target = 0
    for t in range(3000):
        n = int(rng.integers(1, 6))
        base = _odd_mantissas(rng, (n, n)) * 2.0**-53  # |x| ∈ [½, 1)
        expo = rng.integers(-1074 + 53, 970, (n, n)) if t % 3 == 0 else rng.integers(-1, 2, (n, n))
        shift = int(rng.choice([-1000, -600, 0, 300, 900])) if t % 3 else 0
        e = np.clip(expo + shift, -1074 + 53, 970)
        a = np.ldexp(base, e)
        atol = np.abs(np.ldexp(base.T, e.T))
        k = la._pow2_exponent(a, atol)
        assert k % 2 == 0
        with np.errstate(over="ignore", under="ignore"):
            a_s, t_s = np.ldexp(a, k), np.ldexp(atol, k)
        assert np.all(np.isfinite(a_s)) and np.all(np.isfinite(t_s))
        assert np.array_equal(np.ldexp(a_s, -k), a) and np.array_equal(np.ldexp(t_s, -k), atol)
        top = max(float(np.max(np.abs(a))), float(np.max(atol)))
        if 2.0**-256 <= top < 2.0**256:
            assert k == 0
        elif max(float(np.max(np.abs(a_s))), float(np.max(t_s))) < 1.0:
            hit_target += 1
    assert hit_target > 500


def test_verdict_is_invariant_under_exact_power_of_two_scaling():
    """The verdict is a function of (M, atol), not of the scale: for every exact 2ᵏ scaling,
    (2ᵏM, 2ᵏatol) gets the same verdict, over the whole double range (indefinite matrices
    near the boundary, scalar and entrywise atol)."""
    rng = np.random.default_rng(2026_52)
    mixed, bad = 0, []
    for _ in range(400):
        n = int(rng.integers(2, 6))
        q, _ = np.linalg.qr(rng.standard_normal((n, n)))
        lam = 10.0 ** rng.uniform(-3, 1, n)
        a0 = 10.0 ** rng.uniform(-3, -1)
        lam[0] = -a0 * rng.uniform(0.2, 2.0 * n)
        m = (q * lam) @ q.T
        atol = a0 * (np.abs(rng.standard_normal((n, n))) if rng.random() < 0.5 else np.ones((n, n)))
        ref = _decision(m, atol) == "rejected"
        for k in (-1060, -900, -500, -100, 100, 500, 1000):
            with np.errstate(over="ignore", under="ignore"):
                ms, ts = np.ldexp(m, k), np.ldexp(atol, k)
            if not (np.array_equal(np.ldexp(ms, -k), m) and np.array_equal(np.ldexp(ts, -k), atol)):
                continue  # this scaling is not exact for this matrix
            if (_decision(ms, ts) == "rejected") != ref:
                bad.append((k, m.tolist()))
        mixed += ref
    assert bad == []
    assert 50 < mixed < 350


def test_feasible_matrices_accepted_across_the_double_range():
    """R4-D1: exactly feasible integer families scaled by 2ᵏ for k from the subnormal range
    (k = −1074 + …) to near overflow are all accepted, and the returned matrix passes the strict
    rule. Includes the verifier's two reproducers."""
    rng = np.random.default_rng(2026_53)
    counts = {"subnormal": 0, "huge": 0, "wide": 0}
    for t in range(3000):
        m, atol = _exactly_feasible(rng)
        top = max(float(np.max(np.abs(m))), float(np.max(atol)))
        if top == 0.0:
            continue
        e = int(np.frexp(top)[1])
        m, atol = np.ldexp(m, -e), np.ldexp(atol, -e)  # exact (normal range): max in [½, 1)
        if t % 3 == 0:
            k, tag = int(rng.integers(-1074, -1074 + 40)), "subnormal"
        elif t % 3 == 1:
            k, tag = int(rng.integers(980, 1008)), "huge"
        else:  # wide dynamic range: D M D with D = diag(2^±k)
            d = 2.0 ** rng.integers(-500, 500, m.shape[0]).astype(float)
            m2, a2 = m * d[:, None] * d[None, :], atol * d[:, None] * d[None, :]
            if np.array_equal(m2 / d[:, None] / d[None, :], m) and np.all(np.isfinite(m2)):
                counts["wide"] += 1
                assert _decision(m2, a2) != "rejected", (m.tolist(), atol.tolist(), d.tolist())
            continue
        ms, ts = np.ldexp(m, k), np.ldexp(atol, k)
        if not (np.array_equal(np.ldexp(ms, -k), m) and np.array_equal(np.ldexp(ts, -k), atol)):
            continue
        counts[tag] += 1
        out, info = check_noise_covariance(ms, m.shape[0], "M", atol=ts)
        assert info.decision in ("within_atol", "not_excluded")
        as_noise_covariance(out, m.shape[0], "out")
    assert min(counts.values()) > 300, counts
    assert _decision(np.array([[1e-200, 1e200], [1e200, 1e-200]]), np.array([[0, 1e200], [1e200, 0.0]])) == "within_atol"
    for t in (1.0, 1e300, 1.7e308, np.finfo(float).max):
        assert _decision(np.diag([1e308, 1.0]), t) == "within_atol"


def _exact_pair_infeasible(m, atol, i, j):
    f = Fraction
    ui, uj = f(m[i, i]) + f(atol[i, i]), f(m[j, j]) + f(atol[j, j])
    lo = max(f(m[i, j]) - f(atol[i, j]), f(m[j, i]) - f(atol[j, i]))
    hi = min(f(m[i, j]) + f(atol[i, j]), f(m[j, i]) + f(atol[j, i]))
    if ui < 0 or uj < 0 or lo > hi:
        return True
    d = lo if lo > 0 else (-hi if hi < 0 else f(0))
    return d * d > ui * uj


def test_pair_certificate_matches_exact_2x2_decision():
    """R4-D4: the 2×2 test fires iff some principal 2×2 submatrix is exactly infeasible
    (brute force in rationals), including boundary-tight pairs (δ² = UᵢUⱼ exactly, which must
    not fire) and the scaled extremes."""
    rng = np.random.default_rng(2026_54)
    tight = fired = 0
    for t in range(4000):
        n = int(rng.integers(2, 5))
        m = rng.integers(-6, 7, (n, n)).astype(float)
        atol = rng.integers(0, 4, (n, n)).astype(float)
        if t % 2:  # make pair (0, 1) boundary-tight: U₀U₁ = δ² exactly
            u0, u1 = int(rng.integers(0, 5)), int(rng.integers(0, 5))
            m[0, 0], m[1, 1] = u0 - atol[0, 0], u1 - atol[1, 1]
            r = int(np.sqrt(u0 * u1))
            if r * r == u0 * u1:
                tight += 1
                m[0, 1] = r + atol[0, 1] * (1 if rng.random() < 0.5 else 0)
                m[1, 0] = m[0, 1] - atol[0, 1] + atol[1, 0] if atol[1, 0] >= atol[0, 1] else m[0, 1]
        k = int(rng.choice([0, -1070 + 4, 1000]))
        ms, ts = np.ldexp(m, k), np.ldexp(atol, k)
        if not (np.array_equal(np.ldexp(ms, -k), m) and np.array_equal(np.ldexp(ts, -k), atol)):
            continue
        want = any(_exact_pair_infeasible(ms, ts, i, j) for i, j in itertools.combinations(range(n), 2))
        got = la._pair_certificate(ms, ts) is not None
        assert got == want, (m.tolist(), atol.tolist(), k)
        fired += got
    assert tight > 300 and 300 < fired < 3700


@pytest.mark.parametrize("fn", [van_loan, first_order, van_loan_bounded, first_order_bounded])
@pytest.mark.parametrize("dt", [-1.0, 0.0, -0.0, float("nan"), float("inf"), -float("inf"), "x"])
def test_every_discretisation_rejects_invalid_dt(fn, dt):
    """R4-D3: Δt must be finite and > 0 for every public discretisation (the bounds are proven
    only there); otherwise ValueError, never a negative or NaN "rigorous" atol."""
    with pytest.raises(ValueError, match="dt must be"):
        fn([[0.0, 1.0], [0.0, 0.0]], [[1.0, 0.3], [0.2, 1.0]], dt, g=[[1.0, 0.1], [0.7, 1 / 3]])



# --- round 5: spectral certificate (R5-D1), n > 8 restricted supports, Δt overflow (R5-D2/D3) ---


def _det(m):
    """Exact determinant (Bareiss-free Gaussian elimination over Fractions)."""
    m = [row[:] for row in m]
    n, det = len(m), Fraction(1)
    for k in range(n):
        p = next((i for i in range(k, n) if m[i][k] != 0), None)
        if p is None:
            return Fraction(0)
        if p != k:
            m[k], m[p] = m[p], m[k]
            det = -det
        det *= m[k][k]
        for i in range(k + 1, n):
            f = m[i][k] / m[k][k]
            for j in range(k, n):
                m[i][j] -= f * m[k][j]
    return det


def _psd_by_minors(m):
    """Independent exact PSD test: every principal minor ≥ 0 (small n only)."""
    n = len(m)
    return all(
        _det([[m[i][j] for j in idx] for i in idx]) >= 0
        for k in range(1, n + 1)
        for idx in itertools.combinations(range(n), k)
    )


def _shifted_exact(m, atol):
    n = m.shape[0]
    af = [[Fraction(float(x)) for x in row] for row in m]
    tf = [[Fraction(float(x)) for x in row] for row in atol]
    r = max(sum((tf[i][k] + tf[k][i]) / 2 for k in range(n)) for i in range(n))
    return [[(af[i][k] + af[k][i]) / 2 + (r if i == k else 0) for k in range(n)] for i in range(n)]


def test_spectral_certificate_is_sound_complete_near_threshold_and_monotone():
    """R5-D1: the spectral certificate fires only if ``sym(M) + rI`` is exactly not PSD (checked
    by principal minors, independent of the library's LDLᵀ); it fires for every ``M`` with
    ``λ_min(S) ≈ −r(1 + δ)``, ``|δ|`` down to 1e-12, i.e. at the threshold where the R5-D1
    eigenvector certificate failed (exactness decided by minors, since the rounded ``M`` moves
    ``λ_min`` by more than ``r·1e-12``);
    and if it fires for ``atol`` it fires for every smaller ``atol′`` (monotone verdict)."""
    rng = np.random.default_rng(20261210)
    fired = 0
    for _ in range(300):
        n = int(rng.integers(2, 6))
        q, _ = np.linalg.qr(rng.standard_normal((n, n)))
        a = 10.0 ** rng.uniform(-3, -1)
        if rng.random() < 0.5:
            atol = np.full((n, n), a)
        else:
            b = np.abs(rng.standard_normal((n, n)))
            atol = a * 0.5 * (b + b.T)
        r = float(np.max(np.sum(atol, axis=1)))
        delta = float(rng.choice([1e-12, 1e-9, 1e-6, 1e-3, -1e-3, -1e-9]))
        lam = 10.0 ** rng.uniform(-2, 1, n)
        lam[0] = -r * (1 + delta)
        m = (q * lam) @ q.T
        k = int(rng.integers(-6, 7))
        m, atol = np.ldexp(0.5 * (m + m.T), k), np.ldexp(atol, k)
        cert = la._spectral_certificate(m, atol) is not None
        # sound and (on these cases) complete: fires iff sym(M) + rI is exactly not PSD
        assert cert == (not _psd_by_minors(_shifted_exact(m, atol))), (m.tolist(), delta)
        if cert:
            fired += 1
            for s in (0.5, 1 - 2.0**-40, 0.0):
                assert la._spectral_certificate(m, atol * s) is not None
    assert 100 < fired < 300


def test_spectral_certificate_never_rejects_a_feasible_matrix():
    """Soundness at the boundary: ``M = P + E`` with ``P`` PSD (singular) and ``|E| ≤ atol``
    exactly (E rounded inward) is never rejected by any certificate."""
    rng = np.random.default_rng(5)
    for _ in range(200):
        n = int(rng.integers(2, 7))
        g = rng.standard_normal((n, n - 1))
        p = g @ g.T
        a = 10.0 ** rng.uniform(-4, -1)
        e = rng.uniform(-a, a, (n, n)) * 0.999
        e = 0.5 * (e + e.T)
        m = p + e
        pe = _exact_congruence(g, np.eye(n - 1))
        diff = [[Fraction(float(m[i, j])) - pe[i][j] for j in range(n)] for i in range(n)]
        if max(abs(x) for row in diff for x in row) > a:
            continue
        assert la._spectral_certificate(m, np.full((n, n), a)) is None
        assert _decision(m, a) != "rejected"


def test_restricted_support_vectors_for_large_n():
    """Rounds 5–6: for ``n > 8`` the restricted-support vectors (the ``k`` largest components,
    every ``k = 2 … n−1`` since round 6) are built from the most negative eigenvector of the
    correlation form only."""
    rng = np.random.default_rng(9)
    n = 12
    q, _ = np.linalg.qr(rng.standard_normal((n, n)))
    lam = 10.0 ** rng.uniform(-2, 1, n)
    lam[:2] = [-0.05, -0.02]
    m = (q * lam) @ q.T
    m = 0.5 * (m + m.T)
    assert np.all(np.diag(m) > 0)  # no e_i vectors (item 1)
    restricted = [v for v in la._test_vectors(m) if np.count_nonzero(v) < n]
    sizes = [int(np.count_nonzero(v)) for v in restricted]
    # one vector per k at most, all from one eigenvector: distinct, nested supports
    assert 1 <= len(restricted) <= n - 2 and len(set(sizes)) == len(sizes)
    assert set(sizes) <= set(range(2, n)) and n - 1 in sizes
    sup = sorted((set(np.flatnonzero(v)) for v in restricted), key=len)
    assert all(a <= b for a, b in itertools.pairwise(sup))


@pytest.mark.parametrize("fn", [van_loan, first_order, van_loan_bounded, first_order_bounded])
@pytest.mark.parametrize("dt", [True, np.bool_(True), "1", b"1", 10**400, -(10**400)])
def test_every_discretisation_rejects_bool_str_and_overflowing_dt(fn, dt):
    """R5-D2: non-numbers and ints beyond the float range raise the documented ValueError."""
    with pytest.raises(ValueError, match="dt must be"):
        fn([[0.0, 1.0], [0.0, 0.0]], [[1.0, 0.3], [0.2, 1.0]], dt, g=[[1.0, 0.1], [0.7, 1 / 3]])


@pytest.mark.parametrize("fn", [van_loan, first_order, van_loan_bounded, first_order_bounded])
@pytest.mark.parametrize("dt", [1e3, 1e30, 1e300, 1.5e308])
@pytest.mark.parametrize("scale", [1.0, 10.0])
def test_every_discretisation_is_finite_or_refuses_a_huge_step(fn, dt, scale):
    """R5-D3: a huge finite Δt either gives finite Φ, Q_d (and bounds) or raises the documented
    ValueError; never inf/NaN, and no floating-point warning escapes (R5-N1)."""
    f = [[0.0, scale], [-scale, -0.1]]
    with np.errstate(all="raise"):
        try:
            out = fn(f, [[1.0, 0.3], [0.2, 1.0]], dt, g=[[1.0, 0.1], [0.7, 1 / 3]])
        except ValueError as exc:  # van_loan_bounded's cheap estimate refuses large ‖FΔt‖ first
            assert "overflows" in str(exc) or "too large for the cheap expm" in str(exc)
            return
    arrays = out if isinstance(out, tuple) else (out.phi, out.qd, out.atol, out.atol_rigorous)
    assert all(np.all(np.isfinite(x)) for x in arrays)


def test_overflow_is_refused_for_every_discretisation_at_the_float_limit():
    """At least one case per function actually overflows (so the test above is not vacuous)."""
    vlb_exact = functools.partial(van_loan_bounded, expm_conditioning="exact")
    for fn in (van_loan, first_order, vlb_exact, first_order_bounded):
        with np.errstate(all="raise"), pytest.raises(ValueError, match="overflows"):
            fn([[0.0, 10.0], [-10.0, -0.1]], [[1.0, 0.3], [0.2, 1.0]], 1.5e308, g=np.eye(2))


# --- round 6: fraction-free exact test and budget (R6-D5), zero rows (R6-D4), r̂ (R6-N2),
# Δt types (R6-D3/N1), expm range guard (R6-D6), saturated atol (R6-D1) ---


def test_exact_psd_matches_principal_minors_on_general_rationals():
    """R6-D5: the fraction-free ``_exact_psd`` decides like the principal-minor definition on
    symmetric rational matrices with non-dyadic denominators and zero pivots."""
    rng = np.random.default_rng(61)
    seen = {True: 0, False: 0}
    for _ in range(1500):
        n = int(rng.integers(1, 6))
        k = int(rng.integers(0, n + 1))
        g = [[Fraction(int(rng.integers(-3, 4)), int(rng.integers(1, 7))) for _ in range(k)] for _ in range(n)]
        m = [[sum((g[i][t] * g[j][t] for t in range(k)), Fraction(0)) for j in range(n)] for i in range(n)]
        if rng.random() < 0.6:
            i = int(rng.integers(0, n))
            m[i][i] += Fraction(int(rng.integers(-2, 2)), int(rng.integers(1, 5)))
        want = _psd_by_minors(m)
        assert la._exact_psd(m) == want, m
        seen[want] += 1
    assert seen[True] > 300 and seen[False] > 300


def test_zero_rows_are_removed_exactly_from_the_spectral_test():
    """R6-D4: rows of ``sym(M)`` that are exactly zero are decoupled in ``S + rI`` (pivot
    ``r``); removing them keeps the decision exact. Embedding a matrix in a larger one with
    zero rows (and ``Mᵢⱼ = −Mⱼᵢ`` rows, also zero in ``sym(M)``) gives the same exact verdict,
    and a PSD matrix with zero rows no longer opens the gate."""
    rng = np.random.default_rng(62)
    fired = 0
    for _ in range(200):
        n, z = int(rng.integers(2, 6)), int(rng.integers(1, 4))
        q, _ = np.linalg.qr(rng.standard_normal((n, n)))
        lam = 10.0 ** rng.uniform(-2, 1, n)
        lam[0] = -float(rng.uniform(0.0, 0.2))
        m = (q * lam) @ q.T
        m = 0.5 * (m + m.T)
        big = np.zeros((n + z, n + z))
        perm = rng.permutation(n + z)
        keep = perm[:n]
        big[np.ix_(keep, keep)] = m
        r0 = perm[n]  # one skew pair: zero in sym(M), non-zero in M
        if z >= 2:
            big[r0, perm[n + 1]], big[perm[n + 1], r0] = 0.5, -0.5
        atol = np.full((n + z, n + z), 0.01)
        cert, status = la._spectral_test(big, atol)
        exact = not _psd_by_minors(_shifted_exact(big, atol))
        assert (cert is not None) == exact, (status, big.tolist())
        fired += cert is not None
    assert fired > 20
    # PSD with zero rows (the first-order ESKF's shape): gate closed, no exact work
    g = rng.standard_normal((6, 6))
    p = np.zeros((9, 9))
    p[3:, 3:] = g @ g.T
    assert la._spectral_test(p, np.full((9, 9), 1e-12))[1] == "closed"


def test_spectral_gate_uses_the_scaled_atol():
    """R6-N2: ``r̂`` is formed from the exactly scaled ``atol``, so subnormal ``atol`` (whose
    unscaled halving rounds ties up) and row sums past 2¹⁰²⁴ still open the gate."""
    h = np.array([[1, 1, 1, 1], [1, -1, 1, -1], [1, 1, -1, -1], [1, -1, -1, 1]], dtype=float)
    eta = 2.0**-1074
    s = h @ np.diag([-3.5, 1000.5, 2000.5, 3000.5]) @ h.T * eta  # λ_min = −14η < −r = −12η
    assert la._spectral_test(s, np.full((4, 4), 3 * eta))[0] is not None
    big = np.full((4, 4), -1.5e308)  # λ_min = −6e308 < −r = −4e308
    assert la._spectral_test(big, np.full((4, 4), 1e308))[0] is not None


def test_bits_allowed_covers_every_input_up_to_n20():
    """Exact-work budget: for ``n ≤ 20`` the budget admits a bit spread larger than any binary64
    matrix can have (2⁻¹⁰⁷⁴ … 2¹⁰²⁴, plus carries), so the exact test is never skipped there."""
    for n in range(1, 21):
        assert la._bits_allowed(n) >= 2200
    assert la._bits_allowed(30) >= 1060  # the round-6 verifier's n = 30, 2^±500 case
    assert la._bareiss_work(45, 1052) > la._EXACT_BUDGET  # its n = 45 case is over budget


def _wide(rng, n, spread):
    e = rng.uniform(-spread, spread, (n, n))
    m = rng.uniform(0.5, 1, (n, n)) * rng.choice([-1, 1], (n, n)) * 2.0 ** np.round(e)
    m = np.triu(m, 1) + np.triu(m, 1).T
    return m - float(np.linalg.eigvalsh(m)[0]) * np.eye(n)


def test_over_budget_is_skipped_quickly_and_flagged():
    """R6-D5: above the budget the exact test is skipped, the call stays fast, a rejection
    never comes from the skipped test, and the acceptance says ``over_budget``."""
    import time

    rng = np.random.default_rng(63)
    flagged = 0
    for _ in range(30):
        m = _wide(rng, 45, 500)
        if la._spectral_test(m, np.zeros((45, 45)))[1] != "over_budget":
            continue
        t0 = time.perf_counter()
        try:
            info = check_noise_covariance(m, 45, "M", atol=0.0)[1]
        except CovarianceError as exc:
            assert "lambda_min(sym M)" not in str(exc)
            continue
        assert time.perf_counter() - t0 < 0.5
        assert info.spectral_test == "over_budget"
        flagged += 1
        if flagged == 2:
            break
    assert flagged >= 1


def test_rounded_r_is_sound_flagged_and_monotone():
    """R6-D5: when ``r`` has bits below the budget's grid it is rounded **up** (a stronger
    certificate). The verdict is then still exact for ``S + r′I`` and monotone in ``atol``."""
    rng = np.random.default_rng(64)
    seen = 0
    for _ in range(40):
        n = 30
        m = _wide(rng, n, 400)  # λ_min ≈ 0: with a tiny atol the gate is open
        atol = np.zeros((n, n))
        atol[0, 1] = atol[1, 0] = 2.0**-1070  # r = 2⁻¹⁰⁷⁰, far below the budget's grid
        cert, status = la._spectral_test(m, atol)
        if status != "rounded":
            continue
        seen += 1
        # monotone across a sweep of atol
        prev = cert is not None
        for t in (1.0, 1.5, 2.0, 4.0):
            now = la._spectral_test(m, atol * t)[0] is not None
            assert not (now and not prev)
            prev = now
        if seen == 2:
            break
    assert seen >= 1


def test_strict_rule_reports_no_spectral_test():
    info = check_noise_covariance(np.eye(3), 3, "M")[1]
    assert info.spectral_test == "not_run"
    info = check_noise_covariance(np.eye(3), 3, "M", atol=1e-9)[1]
    assert info.spectral_test in ("closed", "exact")


@pytest.mark.parametrize("fn", [van_loan, first_order, van_loan_bounded, first_order_bounded])
@pytest.mark.parametrize(
    "dt", [np.array(0.01), np.float32(0.01), Fraction(1, 100), __import__("decimal").Decimal("0.01")]
)
def test_real_dt_types_are_accepted(fn, dt):
    """R6-D3/N1: every real-number type (and a 0-d real array) is accepted."""
    fn([[0.0, 1.0], [0.0, 0.0]], [[1.0, 0.3], [0.2, 1.0]], dt)


@pytest.mark.parametrize("fn", [van_loan, van_loan_bounded])
def test_expm_range_guard(fn):
    """R6-D6: ``‖FΔt‖₁`` above 2⁴³ is refused before ``expm`` (quickly); just below, and for
    ``F = 0`` with any finite ``W·Δt``, the call returns."""
    import time

    f = [[0.0, 1.0], [-1.0, 0.0]]  # skew: Φ is a rotation, finite for every Δt
    limit = 2.0**43
    t0 = time.perf_counter()
    with pytest.raises(ValueError, match="loses all accuracy"):
        fn(f, np.eye(2), limit * 1.01)
    assert time.perf_counter() - t0 < 1.0
    fn(f, np.eye(2), limit * 0.99) if fn is van_loan else None  # just inside: returns
    _, qd = van_loan(np.zeros((2, 2)), np.eye(2) * 1e100, 1e100)  # exp(M) = [[I, WΔt], [0, I]]
    assert np.allclose(qd, np.eye(2) * 1e200, rtol=1e-15, atol=0.0)


def test_saturated_atol_is_labelled():
    """R6-D1: when ``e_round + e_est`` rounds past the largest double, ``atol`` is the largest
    double, the rigorous part is still covered, and the label says the estimate was truncated."""
    import warnings

    with warnings.catch_warnings():
        warnings.simplefilter("error")
        r = van_loan_bounded([[1.0]], [[3.0454157328279324e-14]], 370.129543405548)
    assert float(r.atol[0, 0]) == np.finfo(np.float64).max
    assert np.all(r.atol >= r.atol_rigorous)
    assert "saturated" in r.estimate and not r.is_rigorous
