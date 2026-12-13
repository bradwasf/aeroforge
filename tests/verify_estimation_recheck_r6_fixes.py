"""Verifier re-check of the estimation round-6 fix round (report §22: R6-D4, R6-D5, R6-N2,
R6-D1, R6-D2, R6-D3/R6-N1, R6-D6) on main. Written by a verifier, not the implementer.

The reference for every PSD decision is an independent exact test written here
(``_psd_oracle``: symmetric Gaussian elimination over ``Fraction`` with the largest diagonal
pivot, which is a different algorithm from the module's pivot-free fraction-free Bareiss
scheme). The module's own exact path is never the reference.

Tolerances (pre-registered, before any of these checks was run):
* ``_exact_psd``: identical decision to the oracle on every matrix (exact);
* ``_spectral_test``: a certificate only if the oracle finds ``S + r'I`` not PSD (``r' = r``
  for status ``exact``, else the rounded-up ``r'`` it reports); for ``n <= 20`` the status is
  never ``over_budget`` or ``rounded``; whenever ``λ_min(S) + r < -1e-8·‖S‖_F`` (float
  estimate, a margin about 10^4 times the gate width ``64·n·u·‖S‖_F``) the certificate fires;
* zero / skew rows: the public verdict on an exactly feasible matrix is never "rejected";
* cost: one public call at ``n = 20`` with a 2^±1000 spread within 2.0 s wall (budget ≈ 0.7 s
  on the reference host, times a load allowance of about 3; marked slow);
* discretisation: every refusal is ``ValueError`` and comes before ``expm`` (< 1.0 s); a
  returned ``Φ``, ``Q_d``, ``atol`` is finite.
"""

from __future__ import annotations

import time
from fractions import Fraction

import numpy as np
import pytest

from aeroforge.estimation import CovarianceError, check_noise_covariance
from aeroforge.estimation import _linalg as la
from aeroforge.estimation import discretize as D


def _psd_oracle(rows) -> bool:
    """Exact PSD test: eliminate on the largest remaining diagonal entry. A negative largest
    diagonal entry, or an all-zero diagonal with a non-zero off-diagonal entry, proves the
    matrix is not PSD; an empty remainder proves it PSD (A = L D Lᵀ with D >= 0)."""
    a = [[Fraction(x) for x in row] for row in rows]
    while a:
        n = len(a)
        k = max(range(n), key=lambda i: a[i][i])
        p = a[k][k]
        if p < 0:
            return False
        if p == 0:
            return not any(a[i][j] for i in range(n) for j in range(n))
        rest = [i for i in range(n) if i != k]
        a = [[a[i][j] - a[i][k] * a[k][j] / p for j in rest] for i in rest]
    return True


# ------------------------------------------------------------------------------------------
# R6-D5 (a): the fraction-free Bareiss PSD test against the oracle
# ------------------------------------------------------------------------------------------
def _bareiss_cases(rng: np.random.Generator):
    for _ in range(1500):
        n = int(rng.integers(1, 9))
        k = int(rng.integers(0, n + 1))
        g = rng.integers(-4, 5, (n, k))
        a = (g @ g.T).astype(object) if k else np.zeros((n, n), dtype=object)
        kind = rng.integers(0, 5)
        if kind == 1:  # one diagonal entry nudged: borderline indefinite or still PSD
            i = int(rng.integers(0, n))
            a[i, i] += int(rng.choice([-1, 1]))
        elif kind == 2:  # interleaved exact zero rows/columns
            for i in rng.choice(n, size=int(rng.integers(0, n)), replace=False):
                a[i, :] = 0
                a[:, i] = 0
        elif kind == 3:  # zero diagonal with a non-zero off-diagonal entry
            if n >= 2:
                i, j = rng.choice(n, size=2, replace=False)
                a[i, :] = 0
                a[:, i] = 0
                a[i, j] = a[j, i] = int(rng.choice([-1, 1]))
        elif kind == 4:  # non-dyadic rational congruence D A D (keeps PSD-ness)
            d = [Fraction(int(rng.integers(1, 9)), int(rng.integers(1, 9))) for _ in range(n)]
            yield [[d[i] * Fraction(int(a[i, j])) * d[j] for j in range(n)] for i in range(n)]
            continue
        yield [[Fraction(int(a[i, j])) for j in range(n)] for i in range(n)]


def test_exact_psd_agrees_with_an_independent_pivoted_elimination():
    rng = np.random.default_rng(22_001)
    counts = {True: 0, False: 0}
    for rows in _bareiss_cases(rng):
        want = _psd_oracle(rows)
        assert la._exact_psd(rows) == want, rows
        counts[want] += 1
    assert min(counts.values()) >= 300, counts  # both outcomes well represented


# ------------------------------------------------------------------------------------------
# R6-D4 (zero rows) and R6-N2 (scaled r̂): the spectral certificate against the oracle
# ------------------------------------------------------------------------------------------
def _spectral_cases(rng: np.random.Generator):
    for _ in range(400):
        n = int(rng.integers(2, 13))
        k = int(rng.integers(1, n + 1))
        g = rng.integers(-3, 4, (n, k)).astype(float)
        s = g @ g.T
        s -= float(rng.uniform(-2.0, 2.0)) * np.eye(n)  # shift across the PSD boundary
        scale = 2.0 ** float(rng.integers(-900, 900))
        s *= scale
        zero = rng.choice(n, size=int(rng.integers(0, n // 2 + 1)), replace=False)
        s[zero, :] = 0.0
        s[:, zero] = 0.0
        # M = S + K with K skew (rows of sym(M) stay as in S; zero rows get skew entries)
        kk = np.triu(rng.integers(-3, 4, (n, n)).astype(float), 1) * scale
        m = s + kk - kk.T
        atol = abs(scale) * 2.0 ** float(rng.integers(-60, -2)) * rng.uniform(0, 1, (n, n))
        if rng.random() < 0.15:  # subnormal-range atol (R6-N2 territory)
            atol = np.full((n, n), 5e-324 * float(rng.integers(1, 4)))
        yield m, atol


def test_spectral_certificate_matches_the_oracle_with_zero_and_skew_rows():
    rng = np.random.default_rng(22_002)
    fired = forced = 0
    for m, atol in _spectral_cases(rng):
        n = m.shape[0]
        msg, status = la._spectral_test(m, atol)
        assert status in ("closed", "exact"), status  # n <= 20: never over_budget/rounded
        F = Fraction
        sf = [[(F(float(m[i, j])) + F(float(m[j, i]))) / 2 for j in range(n)] for i in range(n)]
        r = max(
            sum((F(float(atol[i, k])) + F(float(atol[k, i]))) / 2 for k in range(n))
            for i in range(n)
        )
        shifted = [[sf[i][j] + (r if i == j else 0) for j in range(n)] for i in range(n)]
        psd = _psd_oracle(shifted)
        if msg is not None:
            assert status == "exact" and not psd, (msg, status)
            fired += 1
        s = 0.5 * (m + m.T)
        fro = float(np.linalg.norm(s))
        if fro > 0 and float(np.linalg.eigvalsh(s)[0]) + float(r) < -1e-8 * fro:
            assert msg is not None, "clearly infeasible by the spectral bound, not certified"
            forced += 1
    assert fired >= 100 and forced >= 50, (fired, forced)


def test_exactly_feasible_matrices_with_zero_and_skew_rows_are_never_rejected():
    rng = np.random.default_rng(22_003)
    for _ in range(300):
        n = int(rng.integers(3, 16))
        k = int(rng.integers(1, n))
        g = rng.integers(-3, 4, (n, k)).astype(float)
        p = g @ g.T * 2.0 ** float(rng.integers(-300, 300))
        zero = rng.choice(n, size=int(rng.integers(1, n)), replace=False)
        p[zero, :] = 0.0
        p[:, zero] = 0.0
        # skew part only within atol: |M - P| = |K| <= atol entrywise (exact witness P)
        atol = np.abs(p).max() * 2.0 ** float(rng.integers(-50, -5)) * np.ones((n, n))
        kk = np.triu(atol * rng.uniform(0, 1, (n, n)), 1)
        m = p + kk - kk.T
        exact_ok = all(
            abs(Fraction(float(m[i, j])) - Fraction(float(p[i, j]))) <= Fraction(atol[i, j])
            for i in range(n)
            for j in range(n)
        )
        if not exact_ok:
            continue
        try:
            check_noise_covariance(m, n, "M", atol=atol)
        except CovarianceError as exc:
            pytest.fail(f"exactly feasible matrix rejected: {exc}")


# ------------------------------------------------------------------------------------------
# R6-D5 (b): exact work bounded per call
# ------------------------------------------------------------------------------------------
def _wide_singular_psd(rng, n, spread):
    """As the round-6 verifier's generator, with the exponent spread as a parameter."""
    e = rng.uniform(-spread, spread, (n, n))
    m = rng.uniform(0.5, 1, (n, n)) * rng.choice([-1, 1], (n, n)) * 2.0 ** np.round(e)
    m = np.triu(m, 1) + np.triu(m, 1).T
    return m - float(np.linalg.eigvalsh(m)[0]) * np.eye(n)


@pytest.mark.slow
def test_n20_full_binary64_spread_runs_exactly_within_the_wall_allowance():
    rng = np.random.default_rng(22_004)
    ran = 0
    worst = 0.0
    for _ in range(12):
        m = _wide_singular_psd(rng, 20, 1000)
        t0 = time.perf_counter()
        try:
            info = check_noise_covariance(m, 20, "M", atol=0.0)[1]
            st = info.spectral_test
        except CovarianceError:
            st = "rejected"
        worst = max(worst, time.perf_counter() - t0)
        assert st != "over_budget" and st != "rounded", st
        ran += st == "exact"
    assert worst <= 2.0, worst
    assert ran >= 1


# ------------------------------------------------------------------------------------------
# R6-D1, R6-D2, R6-D6: discretisation at absurd Δt
# ------------------------------------------------------------------------------------------
def _timed(fn, *a, **k):
    t0 = time.perf_counter()
    try:
        out = fn(*a, **k)
    except ValueError:
        out = "ValueError"
    return out, time.perf_counter() - t0


@pytest.mark.parametrize("fn", [D.van_loan, D.van_loan_bounded])
@pytest.mark.parametrize(
    "f,dt",
    [
        (np.array([[0.5, 1.0], [-1.0, 0.5]]), 1e100),  # §21's finite wrong Φ = −I
        (0.001 * np.eye(2), 1e60),  # §21's 101 s call
        (np.array([[-1.0]]), 2.0**43 * 1.0000001),  # just above the guard
        (np.array([[1e300, 0.0], [0.0, -1.0]]), 1e10),  # F·Δt overflows to inf
    ],
)
def test_refusals_come_before_expm(fn, f, dt):
    out, t = _timed(fn, f, np.eye(f.shape[0]), dt)
    assert out == "ValueError" and t < 1.0, (out, t)


def test_returned_results_are_finite_near_the_guard():
    # stable F = -1 at ‖FΔt‖ just below 2^43: Φ = e^{-Δt} underflows to 0, which is the
    # correctly rounded value; Van Loan's e^{+FΔt} block overflows -> refusal is acceptable
    for fn in (D.van_loan, D.van_loan_bounded, D.first_order, D.first_order_bounded):
        out, _ = _timed(fn, np.array([[-1.0]]), np.array([[1.0]]), 2.0**43 * 0.999)
        if out == "ValueError":
            continue
        arrays = [x for x in (out if isinstance(out, tuple) else (out,)) if hasattr(x, "shape")]
        for x in arrays:
            assert np.all(np.isfinite(x))
        for name in ("phi", "qd", "atol"):
            x = getattr(out, name, None)
            if x is not None:
                assert np.all(np.isfinite(x)), (fn.__name__, name)
