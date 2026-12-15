"""Issue #124: componentwise accuracy of ``frequency._csolve`` (and so of ``x`` and the
adjoint ``y`` in ``evaluate_with_error``).

Criteria fixed before the change they test was written or measured.

Notation as in ``test_frequency_extreme_range`` (``u = 2^-53``, ``|v|_box = max(|Re v|,
|Im v|)``). For the exact rational solution ``x`` of ``M x = b`` (binary64 data),

    s_i = (|M^-1| (|M| |x| + |b|))_i   (box moduli, M^-1 exact),
    cond = max_i s_i / max_i |x_i|_box  (Skeel's condition number cond(M, x), box moduli).

A solution with componentwise (Oettli-Prager) backward error ``omega`` has
``|xh_i - x_i| <= omega s_i`` to first order, so ``s_i`` is the componentwise scale of the
error of component ``i``.

CW1, componentwise accuracy. For every system of the corpus with ``cond * u <= 1e-3``
(well conditioned componentwise), ``xh`` is finite and, for every component,

    |xh_i - x_i|_box <= 128 n u s_i + 4 * 2^-1074.

Corpora: the C1 design corpus of ``test_frequency_extreme_range`` (8 chunks of 300, seeds
121 000-121 007) and a fresh corpus from the same generator (seeds 124 000-124 007). With
``_csolve`` of main at 9732251, the design corpus has 23 non-finite results (NaN from LAPACK's
complex division of a pivot formed in the elimination, e.g. 4.3e-219, whose ``|z|^2``
underflows) and
71 results whose plain normwise error exceeds ``1e12 n u cond`` (one component off by 65
orders of magnitude on a system with ``cond = 1``).

CW2, ordinary systems keep main's bits: the C5 corpora of ``test_frequency_extreme_range``
(sizes 1-30, pencils ``j w I - A``) still pass unchanged (main's bits wherever its residual
test accepts), and every column of them passes the componentwise check (none is recomputed).

CW3, the estimate still covers: ``test_frequency_estimate_coverage`` and
``test_frequency_extreme_range`` pass unchanged.

CW4, the reviewer's repro (``test_frequency_estimate_coverage`` E2, ``n = 21``): ``G`` within
its estimate of the exact ``G = 3.638e-292``.

Cost: ordinary loops (``evaluate`` of an ``n = 24`` realisation, 2000 points) within 10 % of
main; measured, not asserted (timing).

Outcome (recorded after the change, the criteria above unchanged):

* CW1, CW3, CW4: pass.
* CW2: the first clause holds; the second ("none is recomputed") is false. Main's own
  results fail the componentwise check on some small ordinary systems whose right-hand
  sides span ``2^+-60``: 832 of 26 001 columns at ``n = 2``, 731 at ``n = 3``, 258 at ``n =
  4``, 47 at ``n = 5``, 26 at ``n = 6``, 1 of 14 001 at ``n = 8`` and none at ``n >= 12`` or on
  the pencils (macOS build). These are genuine failures of partial pivoting, not of the
  check: e.g. ``M = [[0.0625, 0], [-0.0911, 2.125]]``, ``b = (-1.197, -3.39e17)`` gave ``x_1 =
  -301.2`` for an exact ``-19.16`` (exact componentwise backward error about 1). The C5 tests
  now assert main's bits on the columns whose result passes the check; on the others an
  exact componentwise backward error of at most ``40 n u`` or the correctly rounded exact
  solution, and that main's exact backward error there is above a quarter of the threshold
  (``assert_main_or_exact``). The pencils assert that none is recomputed.
* Cost: ``evaluate`` within a few per cent of main, ``evaluate_with_error`` about 6-9 %
  slower (``n = 24``, 2000 points, macOS, loaded host). The first design (an exact solve for
  every failing column) took 339 s against 0.7 s for the float crossing search of the
  high-order loop family of ``tests/verify_control_r6_margins.py``. About 28 000 of its
  72 000 columns fail the check with partial pivoting. The solution-scaled re-solve brought
  that to 1.1 s, with 2 exact solves.
"""

from __future__ import annotations

import math
from fractions import Fraction

import numpy as np
import pytest
from test_frequency_extreme_range import (
    N_CHUNKS,
    PER_CHUNK,
    TINY_ALLOWANCE,
    _box,
    _draw,
    _exact_solve,
    _fr,
)

from aeroforge.control import frequency as fr

U = 2.0**-53


def _log2q(q: Fraction) -> float:
    return -math.inf if q == 0 else math.log2(q.numerator) - math.log2(q.denominator)


def _cw_check(M: np.ndarray, R: np.ndarray, x: list, xh: np.ndarray) -> tuple[bool, bool]:
    """``(asserted, ok)`` of CW1 for one system (``R`` and ``xh`` of shape (n, 1))."""
    n = M.shape[0]
    Mq = [[_fr(M[i, j]) for j in range(n)] for i in range(n)]
    eye = [[(Fraction(int(i == j)), Fraction(0)) for j in range(n)] for i in range(n)]
    inv = _exact_solve(Mq, eye)
    t = [sum(_box(Mq[i][j]) * _box(x[j]) for j in range(n)) + _box(_fr(R[i, 0]))
         for i in range(n)]
    s = [sum(_box(inv[i][k]) * t[k] for k in range(n)) for i in range(n)]
    xmax = max(_box(v) for v in x)
    if xmax == 0 or _log2q(max(s)) - _log2q(xmax) + math.log2(U) > math.log2(1e-3):
        return False, True
    if not np.all(np.isfinite(xh)):
        return True, False
    lim = Fraction(128 * n) * Fraction(U)
    for i in range(n):
        xi = _fr(xh[i, 0])
        if _box((xi[0] - x[i][0], xi[1] - x[i][1])) > lim * s[i] + TINY_ALLOWANCE:
            return True, False
    return True, True


@pytest.mark.parametrize(("base", "chunk"), [(b, c) for b in (121_000, 124_000)
                                            for c in range(N_CHUNKS)])
def test_cw1_componentwise_accuracy(base: int, chunk: int) -> None:
    rng = np.random.default_rng(base + chunk)
    asserted, failures = 0, []
    for k in range(PER_CHUNK):
        M, R, x = _draw(rng)
        with np.errstate(all="ignore"):
            try:
                xh = fr._csolve(M, R)
            except np.linalg.LinAlgError:
                xh = np.full(R.shape, np.nan, complex)
        a, ok = _cw_check(M, R, x, xh)
        asserted += a
        if not ok:
            failures.append(k)
    assert asserted >= PER_CHUNK // 2, asserted
    assert not failures, failures[:10]


def test_common_shift_must_not_erase_a_significant_product():
    # The first row has residual -4 * 2^-221 and denominator 6 * 2^-221.
    # A common shift accommodating the last row erases x[0] before multiplication.
    M = np.array([[2.**478, 1, 0, 0], [2.**479, 0, 49, 0],
                  [0, 2, 0, 0], [0, 0, 0, 1]], complex)[None]
    b = np.array([2.**-221, 2.**-165, 2.**-220, 2.**400], complex)[None, :, None]
    x = np.array([2.**-697, 2.**-221, 2.**-165 / 49, 2.**400], complex)[None, :, None]
    mag = fr._boxabs(M)
    _, accepted = fr._unscaled_accepted(M, b, x, mag)
    assert not accepted.item()
    assert fr._cw_omega(M, b, x, mag, np.array([True])).item() == 2 / 3


def test_complex_box_ratio_is_independent_of_row_scaling():
    # (1+i)^2 = 2i, while the product of the two box moduli is 1.
    M = np.array([[[1 + 1j]]])
    for scale in (1., 2.**600):
        x = M * scale
        assert fr._cw_omega(M, np.zeros_like(x), x, fr._boxabs(M), np.array([True])).item() == 2
