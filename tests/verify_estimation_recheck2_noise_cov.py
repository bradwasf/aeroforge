# ruff: noqa: RUF001, RUF002, RUF003
"""Re-check 2 of ``as_noise_covariance`` after the R1 fix in b2b8e59.

Expectations and tolerances were written in validation/reports/estimation-verification.md §13.1
(committed in 84ed871) before any of these checks was run; the item labels A1…A7 refer to it.

Oracle: exact rational arithmetic. Every float is an exact rational, so "S + t·diag(S) is PSD"
(⇔ λ_min of the correlation form ≥ −t, by congruence with D = diag(√Sᵢᵢ)) is decided exactly by
the signs of *all* principal minors (Sylvester's criterion for semi-definiteness needs all, not
only the leading ones), each computed with ``fractions.Fraction`` Gaussian elimination.
"""

from __future__ import annotations

import itertools
import warnings
from fractions import Fraction

import numpy as np
import pytest
from aeroforge.estimation import (
    NOISE_COV_RTOL,
    CovarianceError,
    KalmanFilter,
    as_noise_covariance,
)
from aeroforge.estimation.discretize import van_loan

SEED = 13_2026


# --- exact oracle -------------------------------------------------------------------------------


def _det(rows: list[list[Fraction]]) -> Fraction:
    a = [r[:] for r in rows]
    n = len(a)
    d = Fraction(1)
    for c in range(n):
        p = next((r for r in range(c, n) if a[r][c] != 0), None)
        if p is None:
            return Fraction(0)
        if p != c:
            a[c], a[p] = a[p], a[c]
            d = -d
        d *= a[c][c]
        for r in range(c + 1, n):
            f = a[r][c] / a[c][c]
            if f:
                for k in range(c, n):
                    a[r][k] -= f * a[c][k]
    return d


def psd_exact(m: np.ndarray, t: float = 0.0, idx: list[int] | None = None) -> bool:
    """Exactly: is ``S + t·diag(S)`` PSD, ``S = (M + Mᵀ)/2`` restricted to ``idx``?"""
    idx = list(range(m.shape[0])) if idx is None else idx
    a = [[Fraction(float(m[i, j])) for j in idx] for i in idx]
    n = len(idx)
    s = [[(a[i][j] + a[j][i]) / 2 for j in range(n)] for i in range(n)]
    for i in range(n):
        s[i][i] *= 1 + Fraction(t)
    for k in range(1, n + 1):
        for sub in itertools.combinations(range(n), k):
            if _det([[s[i][j] for j in sub] for i in sub]) < 0:
                return False
    return True


def accepted(m: np.ndarray) -> bool:
    try:
        as_noise_covariance(m, m.shape[0], "M")
    except CovarianceError:
        return False
    return True


def _scaled(m: np.ndarray, d: np.ndarray) -> np.ndarray:
    return d[:, None] * m * d[None, :]


def _cases(rng, n_cases):
    """(kind, M): full-rank PSD, exactly rank-deficient B Bᵀ, indefinite (λ_min(C) ≤ −1e-6)."""
    out = []
    for t in range(n_cases):
        n = int(rng.integers(2, 7))
        kind = ("psd", "rankdef", "indef")[t % 3]
        if kind == "psd":
            b = rng.standard_normal((n, n))
            m = b @ b.T
        elif kind == "rankdef":
            b = rng.standard_normal((n, int(rng.integers(1, n))))
            m = b @ b.T
        else:
            q, _ = np.linalg.qr(rng.standard_normal((n, n)))
            lam = rng.uniform(0.1, 1.0, n)
            lam[0] = -(10.0 ** rng.uniform(-6, 0))
            m = (q * lam) @ q.T
        out.append((kind, m))
    return out


# --- A1-A3: invariance, rejection of indefinite matrices, acceptance of near-singular PSD -------

# Fixed (validation/reports/estimation-verification.md §14); kept as the record.
T2 = (
    "defect T2 (medium; residual R1): steps 2 and 4 of as_noise_covariance (_linalg.py:82-102) "
    "are not scale-free: a negative or zero variance is tolerated relative to its own row, and "
    "the covariances of a zero-variance component relative to max|M|. With one component ≳1e9 "
    "smaller in variance than another, an O(1)-indefinite matrix is accepted (e.g. "
    "[[1e12, 1e3], [1e3, 0]], correlation ∞) and KalmanFilter.update returns P_22 = −1.0e-6"
)


def test_a1_a2_verdict_invariant_under_mixed_diagonal_scaling_1e30():
    """A1/A2: verdict of D M D equals that of M for D log-uniform in [1e-30, 1e30] per component;
    every exactly-indefinite (beyond 1e-6 in correlation form) matrix rejected at every scale."""
    rng = np.random.default_rng(SEED)
    mismatches, false_acc = [], []
    for kind, m in _cases(rng, 300):
        n = m.shape[0]
        indef = kind == "indef" and not psd_exact(m, 1e-6)
        v0 = accepted(m)
        for _ in range(6):
            d = 10.0 ** rng.uniform(-30, 30, n)
            v = accepted(_scaled(m, d))
            if v != v0:
                mismatches.append((kind, np.diag(_scaled(m, d))))
            if indef and v:
                false_acc.append(np.diag(_scaled(m, d)))
    assert not mismatches and not false_acc, (len(mismatches), len(false_acc), mismatches[:2])


def test_a1_a2_invariant_when_every_variance_is_positive():
    """The correlation-form part of the rule (all dᵢ > 0, no negative diagonal) is exactly
    invariant: same cases as above restricted to matrices with a positive diagonal."""
    rng = np.random.default_rng(SEED + 1)
    n_checked = 0
    for kind, m in _cases(rng, 300):
        if np.any(np.diag(m) <= 0.0):
            continue
        n = m.shape[0]
        expect = kind != "indef"
        if kind == "indef":
            assert not psd_exact(m, 1e-6)
        for extreme in (np.full(n, 1e-30), np.full(n, 1e30)):
            assert accepted(_scaled(m, extreme)) is expect
        for _ in range(6):
            d = 10.0 ** rng.uniform(-30, 30, n)
            assert accepted(_scaled(m, d)) is expect, (kind, d)
            n_checked += 1
    assert n_checked > 1000


def test_a3_near_singular_psd_accepted_at_every_scale():
    rng = np.random.default_rng(SEED + 2)
    for _ in range(100):
        n = int(rng.integers(2, 7))
        q, _ = np.linalg.qr(rng.standard_normal((n, n)))
        c = (q * np.logspace(0, -12, n)) @ q.T
        assert psd_exact(c)  # the float matrix itself need not be exactly PSD; report if not
        for _ in range(5):
            d = 10.0 ** rng.uniform(-30, 30, n)
            assert accepted(_scaled(c, d))
    # full-rank products formed with round-off asymmetry (Φ P Φᵀ), mixed component scales
    for _ in range(300):
        n = int(rng.integers(2, 7))
        b = rng.standard_normal((n, n))
        phi = rng.standard_normal((n, n)) * (10.0 ** rng.uniform(-15, 15, n))[:, None]
        assert accepted(phi @ (b @ b.T) @ phi.T)


# --- A4: special entries ------------------------------------------------------------------------


@pytest.mark.parametrize("bad", [np.nan, np.inf, -np.inf])
@pytest.mark.parametrize("pos", [(0, 0), (0, 1), (1, 0), (1, 1)])
def test_a4_non_finite_rejected(bad, pos):
    m = np.eye(2)
    m[pos] = bad
    with pytest.raises(CovarianceError, match="non-finite"):
        as_noise_covariance(m, 2, "M")


@pytest.mark.parametrize(
    "m",
    [np.zeros((3, 3)), np.diag([5e-324, 1.0]), np.diag([1e-310, 1e300]), np.full((2, 2), 1e-320)],
    ids=["zero", "subnormal-var", "1e-310..1e300", "subnormal-rank1"],
)
def test_a4_extreme_but_valid_accepted_finite_and_idempotent(m):
    out = as_noise_covariance(m, m.shape[0], "M")
    assert np.all(np.isfinite(out)) and np.array_equal(out, out.T)
    np.testing.assert_array_equal(as_noise_covariance(out, m.shape[0], "M"), out)


# Fixed (validation/reports/estimation-verification.md §14); kept as the record.
T4 = (
    "defect T4 (low): as_noise_covariance has no overflow guard (_linalg.py:110-120). For "
    "|entries| ≳ 9e307, symmetrize overflows and an accepted matrix is returned with inf "
    "entries; when M_ij/(d_i d_j) overflows (e.g. [[1e300, 1e300], [1e300, 5e-324]], "
    "correlation 4.5e311) eigvalsh returns NaN, `eig_min < -rtol*cmax` is False and an "
    "indefinite matrix is accepted"
)


def test_a4_overflowing_correlation_indefinite_rejected():
    m = np.array([[1e300, 1e300], [1e300, 5e-324]])
    assert not psd_exact(m)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        assert not accepted(m)


def test_a4_huge_valid_matrix_returns_finite_or_is_rejected():
    m = np.full((2, 2), 1.7e308)  # rank-1 PSD, finite input
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        try:
            out = as_noise_covariance(m, 2, "M")
        except CovarianceError:
            return
    assert np.all(np.isfinite(out)), out


# --- A5: the rule cannot be fooled --------------------------------------------------------------

# Fixed (validation/reports/estimation-verification.md §14); kept as the record.
T1 = (
    "defect T1 (high; regression of b2b8e59): the zero-variance check of as_noise_covariance "
    "(_linalg.py:93-96) inspects only the ROW a[idx, :] of a zero-variance component, and the "
    "asymmetry check only the positive-variance block, so a covariance entered only in the "
    "column (upper triangle) is never checked: [[1, 5], [0, 0]] is accepted and returned "
    "symmetrised as [[1, 2.5], [2.5, 0]] (λ_min = −2.05); KalmanFilter(P0 = 10·I).update then "
    "returns P_22 = −0.602 without an error. The previous version rejected the input"
)


@pytest.mark.parametrize(
    "m",
    [
        np.array([[1.0, 5.0], [0.0, 0.0]]),
        np.array([[4.0, 0.0, 1.0], [0.0, 1.0, 0.0], [0.0, 0.0, 0.0]]),
    ],
    ids=["2x2", "3x3"],
)
def test_a5b_zero_variance_column_only_covariance_rejected(m):
    try:
        out = as_noise_covariance(m, m.shape[0], "M")
    except CovarianceError:
        return
    pytest.fail(f"accepted; returned {out.tolist()} with λ_min {np.linalg.eigvalsh(out).min():.3g}")


def test_a5b_kf_never_receives_an_indefinite_r_from_an_asymmetric_input():
    # P0 = 10·I keeps S = P + R positive definite, so the late innovation check cannot catch it
    # (with P0 = I it does: S has λ_min = −1.05).
    kf = KalmanFilter(np.zeros(2), 10.0 * np.eye(2))
    try:
        kf.update([0.0, 0.0], np.eye(2), np.array([[1.0, 5.0], [0.0, 0.0]]))
    except CovarianceError:
        return
    assert np.linalg.eigvalsh(kf.P).min() >= 0.0, kf.P


def test_a5b_zero_variance_row_with_covariance_rejected():
    """The row-only form of the same input is rejected (the check exists, for rows only)."""
    with pytest.raises(CovarianceError, match="zero variance"):
        as_noise_covariance(np.array([[1.0, 0.0], [5.0, 0.0]]), 2, "M")


@pytest.mark.parametrize("rho", [1.0 + 1e-6, 1.5, 1e3, 1e12])
def test_a5c_super_unit_correlation_rejected_at_every_scale(rho):
    m = np.array([[1.0, rho], [rho, 1.0]])
    for d in ([1.0, 1.0], [1e-30, 1e30], [1e30, 1e-30], [1e15, 1.0]):
        assert not accepted(_scaled(m, np.array(d)))


def test_a5a_postcondition_on_every_accepted_random_matrix():
    """Every accepted matrix is symmetric, PSD to 1e-8 in correlation form on its positive-
    variance components (exact oracle), and has covariances ≤ rtol·max|M| on zero-variance ones.
    Inputs: the A1 family at unit scale (all d_i > 0 here), plus zero-variance rows/columns."""
    rng = np.random.default_rng(SEED + 3)
    n_acc = 0
    for _kind, m in _cases(rng, 240):
        for zero_comp in (False, True):
            mm = m.copy()
            if zero_comp:
                mm[-1, :] = 0.0
                mm[:, -1] = 0.0
            try:
                out = as_noise_covariance(mm, mm.shape[0], "M")
            except CovarianceError:
                continue
            n_acc += 1
            assert np.array_equal(out, out.T)
            pos = [i for i in range(out.shape[0]) if out[i, i] > 0.0]
            assert psd_exact(out, 1e-8, pos)
            zero = [i for i in range(out.shape[0]) if out[i, i] <= 0.0]
            for i in zero:
                off = np.delete(np.abs(out[i]), i)
                assert np.all(off <= NOISE_COV_RTOL * np.max(np.abs(mm)))
    assert n_acc >= 150


# --- A6: the tolerance band is harmless ---------------------------------------------------------


@pytest.mark.parametrize(
    "r",
    [
        np.array([[1e12, 1e3], [1e3, 0.0]]),  # zero variance, covariance at rtol·max|M|
        np.array([[1e12, 1e3], [1e3, -1e-7]]),  # negative variance within rtol of its row
    ],
    ids=["zero-var", "neg-var"],
)
def test_a6_accepted_r_never_gives_negative_posterior_variance(r):
    assert not psd_exact(r)  # neither is a covariance (det < 0)
    kf = KalmanFilter(np.zeros(2), np.eye(2))
    try:
        kf.update([0.0, 0.0], np.eye(2), r)
    except CovarianceError:
        return
    assert np.all(np.diag(kf.P) >= 0.0), np.diag(kf.P)


def test_a6_same_matrices_rejected_in_other_units():
    """Documented T2's non-invariance (accepted as given, rejected after rescaling component 2).

    Implementer (§14): with T2 fixed the verdict is the same in both units, so the first
    assertion, which encoded the defect (``assert accepted(r)``), is inverted. The second
    assertion is unchanged.
    """
    for r in (np.array([[1e12, 1e3], [1e3, 0.0]]), np.array([[1e12, 1e3], [1e3, -1e-7]])):
        assert not accepted(r)
        assert not accepted(_scaled(r, np.array([1.0, 1e7])))


# --- A7: legitimate round-off is accepted -------------------------------------------------------


def test_a7_van_loan_with_undriven_states_accepted():
    f2, g2 = np.array([[0.0, 1.0], [0.0, 0.0]]), np.array([[0.0], [1.0]])
    f4 = np.array(
        [[0, 1.0, 0, 0], [0, 0, 1.0, 0], [0, 0, -0.5, 0], [0, 0, 0, -0.1]], dtype=np.float64
    )
    g4 = np.array([[0.0], [0.0], [1.0], [0.0]])
    for s in 10.0 ** np.arange(-10, 11, 2):
        for dt in (1e-3, 1e-2, 0.1, 1.0, 10.0):
            assert accepted(van_loan(f2, np.array([[s]]), dt, g=g2)[1])
            assert accepted(van_loan(f4, np.array([[s]]), dt, g=g4)[1])


T3 = (
    "defect T3 (medium; regression of b2b8e59): as_noise_covariance rejects legitimate "
    "round-off. Its tolerance assumes each entry is accurate relative to its OWN scale, but a "
    "product with cancellation (Φ P Φᵀ where a component's variance is ~0 or small in exact "
    "arithmetic) has errors relative to the factors' scale: for rank-1 P and a component whose "
    "exact variance is 0, 812/1000 such products are rejected ('not symmetric' or 'negative "
    "variance'); for an exact variance 1e-12 of the others 519/1000 (δ = 1e-6). The previous "
    "rule rejected 0/1000"
)

# Implementer (§14): under decision D-035 an undeclared round-off on a cancellation-dominated
# matrix is rejected on purpose; the T3 text above is kept as the record of the finding. The
# same matrices are accepted through the declared-error path in
# tests/test_estimation_noise_cov_declared.py::test_t3_cancelling_products_accepted_with_declared_atol.
T3_BY_DESIGN = "by design: round-off must be declared via atol (DECISIONS D-035)"


@pytest.mark.xfail(strict=True, reason=T3_BY_DESIGN)
@pytest.mark.parametrize("delta", [0.0, 1e-6])
def test_a7_cancelling_product_with_small_variance_component_accepted(delta):
    rng = np.random.default_rng(SEED + 4)
    rejected = []
    for _ in range(200):
        n = int(rng.integers(3, 6))
        v = rng.standard_normal(n)
        p = np.outer(v, v) * 10.0 ** rng.uniform(-8, 8)  # rank-1 PSD (up to round-off)
        phi = rng.standard_normal((n, n))
        phi[0] = delta * rng.standard_normal(n)
        phi[0, 0] += v[1]
        phi[0, 1] -= v[0]  # component 0 = v1·x0 − v0·x1 (+ δ·w): variance 0 (or ~δ²) exactly
        m = phi @ p @ phi.T
        if not accepted(m):
            rejected.append(np.diag(m)[0])
    assert not rejected, f"{len(rejected)}/200 rejected, e.g. M_00 = {rejected[:3]}"
