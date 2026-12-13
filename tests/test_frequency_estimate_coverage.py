"""PR #123 fix round (review B1): coverage of the first-order error estimate of
``frequency.evaluate_with_error`` on extreme-range systems.

Criteria fixed and committed before the change they test was written or measured.

E1, fresh corpus. 3600 seeded realisations (seeds 123 000+, 12 chunks of 300), each evaluated
under ``estimates_only`` at three points: ``p = 0``, ``p = j 2^k`` (``k`` uniform in
``[-300, 300]``) and ``p = e^(j theta)`` (``theta`` uniform in ``(0, pi)``, the binary64 value).
``n`` uniform in {2, 3, 4, 5}; entries of ``A``, ``B``, ``C`` are ``+-U[1/2, 1) 2^e`` with ``e``
uniform in ``[-1000, 1000]`` (half the realisations) or ``[-700, 700]``, 20% zeros, ``B`` and
``C`` not all zero. A *miss* is a point with finite ``G`` and estimate ``err`` where
``|G - G_exact| > err``, decided in exact rational arithmetic (``exact_evaluate``); points on a
pole are skipped, and points flagged with ``inf`` are counted, not misses. Criterion: **no miss
at a point whose matrix ``M = pI - A`` is well conditioned in equilibrated units for both
solves**, i.e. every miss must have ``128 n u max(kappa(M2), kappa(M2T)) > 1/4``, where
``M2 = Dr M Dc`` and ``M2T`` are the power-of-two equilibrations of ``M`` and ``M^T`` (as in
``test_frequency_extreme_range``, criterion C1: the regime in which both computed solutions
are asserted accurate). Power: at least 6000 points evaluated (finite, not a pole).

Amendment, committed before the fix and recorded in the validation report: as first registered,
the corpus was 2400 realisations (8 chunks) and needed 6000 of its 7200 points evaluated. On
1e8c8ab only 4930 were: 2140 points are flagged ``inf``, mostly because ``|G|`` exceeds binary64
with entries up to ``2^1000``. The corpus is extended to 3600 realisations (12 chunks of 300,
seeds 123 000-123 011, the first 8 chunks unchanged). The absolute power requirement (6000
points, 500 per chunk) and the miss criterion are unchanged.

E2, the reviewer's repro on the public path (``n = 21`` > ``EXACT_MAX_STATES``, so the floating-
point estimate with no ``estimates_only``): the 3-state block below plus a decoupled
18-state chain, ``realisation(...).with_error(0)``. On 1e8c8ab ``G = -1.3996e-203`` with
``err = 4.2e-217`` against an exact ``G = 3.638e-292``. Criterion: the estimate covers
``|G - G_exact|``, or the value is flagged (non-finite ``G`` or ``err``).

E3, the 3-state block alone under ``estimates_only``: the same criterion.
"""

from __future__ import annotations

import math
from fractions import Fraction

import numpy as np
import pytest
from test_frequency_extreme_range import _equilibration, _exact_solve, _fr, _modulus

from aeroforge.control import frequency as fr

U = 2.0**-53


def _kappa(M: np.ndarray) -> float:
    """``kappa_inf(Dr M Dc)`` of the power-of-two equilibration, exact then rounded."""
    n = M.shape[0]
    er, ec = _equilibration(M)
    two = Fraction(2)
    M2 = [[(_fr(M[i, j])[0] * two ** (-er[i] - ec[j]), _fr(M[i, j])[1] * two ** (-er[i] - ec[j]))
           for j in range(n)] for i in range(n)]
    eye = [[(Fraction(int(i == j)), Fraction(0)) for j in range(n)] for i in range(n)]
    try:
        inv = _exact_solve(M2, eye)
    except ZeroDivisionError:
        return math.inf
    return (max(sum(_modulus(v) for v in row) for row in M2)
            * max(sum(_modulus(v) for v in row) for row in inv))


def _points_status(A: np.ndarray, B: np.ndarray, C: np.ndarray, pts: np.ndarray,
                   estimates: bool = True) -> list[tuple[str, complex, complex, float]]:
    with np.errstate(all="ignore"):
        if estimates:
            with fr.estimates_only():
                G, err = fr.evaluate_with_error(A, B, C, pts)
        else:
            G, err = fr.evaluate_with_error(A, B, C, pts)
    out = []
    for p, g, e in zip(pts, G, err, strict=True):
        try:
            gr, gi = fr.exact_evaluate(A, B, C, 0.0, Fraction(float(p.real)),
                                       Fraction(float(p.imag)))
        except ZeroDivisionError:
            out.append(("pole", p, g, e))
            continue
        if not (np.isfinite(g) and np.isfinite(e)):
            out.append(("flag", p, g, e))
            continue
        dr, di = Fraction(float(g.real)) - gr, Fraction(float(g.imag)) - gi
        out.append(("miss" if dr * dr + di * di > Fraction(float(e)) ** 2 else "ok", p, g, e))
    return out


def _part(rng: np.random.Generator, shape: tuple[int, ...], lim: int) -> np.ndarray:
    v = np.ldexp(rng.uniform(0.5, 1.0, shape) * rng.choice([-1.0, 1.0], shape),
                 rng.integers(-lim, lim + 1, shape))
    v[rng.random(shape) < 0.2] = 0.0
    return v


@pytest.mark.parametrize("chunk", range(12))
def test_e1_estimate_covers_well_conditioned_extreme_points(chunk: int) -> None:
    rng = np.random.default_rng(123_000 + chunk)
    evaluated, bad = 0, []
    for _ in range(300):
        n = int(rng.integers(2, 6))
        lim = 1000 if rng.random() < 0.5 else 700
        A = _part(rng, (n, n), lim)
        B = _part(rng, (n, 1), lim)
        C = _part(rng, (1, n), lim)
        while not B.any():
            B = _part(rng, (n, 1), lim)
        while not C.any():
            C = _part(rng, (1, n), lim)
        k = int(rng.integers(-300, 301))
        th = float(rng.uniform(0.0, math.pi))
        pts = np.array([0j, 1j * np.ldexp(1.0, k), complex(math.cos(th), math.sin(th))])
        for status, p, g, e in _points_status(A, B, C, pts):
            evaluated += status in ("ok", "miss")
            if status == "miss":
                M = p * np.eye(n) - A
                kap = max(_kappa(M), _kappa(M.T))
                if 128 * n * U * kap <= 0.25:
                    bad.append((n, p, g, e, kap))
    # E1 power: at least 6000 points evaluated, i.e. 500 of each chunk's 900
    assert evaluated >= 500, evaluated
    assert not bad, bad[:5]


def _block3() -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    A3 = np.array([[-2.9474e-067, -1.9528e-225, 7.9801e-209],
                   [8.6630e+247, 1.3407e-123, -6.8861e-197],
                   [-9.1946e-275, -2.9683e-231, -1.6197e-022]])
    B3 = np.array([[-8.7778e-047], [1.7682e-127], [-3.8458e-274]])
    C3 = np.array([[3.0940e-208, 0.0, 4.4166e-262]])
    return A3, B3, C3


def test_e2_reviewer_repro_n21_public_path() -> None:
    A3, B3, C3 = _block3()
    m = 18
    rng = np.random.default_rng(5)
    A18 = -np.diag(rng.uniform(1, 2, m)) + 0.1 * np.diag(rng.uniform(-1, 1, m - 1), 1)
    A = np.zeros((21, 21))
    A[:3, :3] = A3
    A[3:, 3:] = A18
    B = np.vstack([B3, 2.0**-1000 * np.ones((m, 1))])
    C = np.hstack([C3, 2.0**-60 * np.ones((1, m))])
    r = fr.realisation((A, B, C, 0.0, None))
    with np.errstate(all="ignore"):
        G, err = r.with_error(np.array([0.0]))
    g, e = complex(G[0]), float(err[0])
    if np.isfinite(g) and np.isfinite(e):
        gr, gi = fr.exact_evaluate(r.A, r.B, r.C, 0.0, Fraction(0), Fraction(0))
        dr, di = Fraction(g.real) - gr, Fraction(g.imag) - gi
        assert dr * dr + di * di <= Fraction(e) ** 2, (g, e, float(gr))


def test_e3_reviewer_block_under_estimates_only() -> None:
    A3, B3, C3 = _block3()
    st = _points_status(A3, B3, C3, np.array([0j, 1j, 1e3j]))
    assert all(s[0] in ("ok", "flag", "pole") for s in st), st
