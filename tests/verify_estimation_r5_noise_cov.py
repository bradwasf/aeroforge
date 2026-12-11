# ruff: noqa: RUF001, RUF002, RUF003
"""Round-5 re-check of 00c3f86: the power-of-two rescaling (R4-D1/D2), the new certificates
and the exact 2×2 test (R4-D4), and the corrected round-3 example (report §19, items 1, 2, 5).

Expectations were committed before these tests were run (report §19.1).

Oracles are exact and independent of the library (``validation/scripts/r5_exact.py``):
rational LDLᵀ, a 2×2 feasibility test derived from the rank-one dual, and exact box checks.
Every "feasible" family is feasible by construction (an integer Gram matrix ``P``, scaled by
exact powers of two, with ``|M − P| ≤ atol`` asserted in rationals).
"""

from __future__ import annotations

import math
import sys
import warnings
import zlib
from fractions import Fraction
from pathlib import Path

import numpy as np
import pytest
from aeroforge.estimation import CovarianceError, check_noise_covariance
from aeroforge.estimation import _linalg as la

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "validation" / "scripts"))
import r5_exact as X

ETA = 2.0**-1074
MAXF = float(np.finfo(float).max)


def _rng(tag: str) -> np.random.Generator:
    return np.random.default_rng(zlib.crc32(tag.encode()))


def _verdict(m, atol):
    try:
        return check_noise_covariance(m, m.shape[0], "M", atol=atol)[1].decision
    except CovarianceError:
        return "rejected"


# --- 1b: _pow2_exponent -------------------------------------------------------------------------


def _v2(x: float) -> int:
    """``q`` with ``x = odd·2^q`` (exponent of the lowest set bit), from the exact rational."""
    f = Fraction(x)
    p, q = abs(f.numerator), -(f.denominator.bit_length() - 1)
    while p % 2 == 0:
        p //= 2
        q += 1
    return q


def _rand_float(rng, lo_exp=-1074, hi_exp=1023):
    r = rng.random()
    if r < 0.06:
        return 0.0
    if r < 0.10:
        return -0.0
    if r < 0.16:
        specials = (
            ETA,
            MAXF,
            2.0**-1022,
            2.0**-256,
            2.0**256,
            math.nextafter(2.0**256, 0.0),
            math.nextafter(2.0**-256, 0.0),
            3 * ETA,
            math.nextafter(2.0**-1022, 0.0),
        )
        return float(specials[int(rng.integers(len(specials)))]) * float(rng.choice([-1.0, 1.0]))
    bits = int(rng.integers(1, 54))
    mant = int(rng.integers(2 ** (bits - 1), 2**bits))
    q_hi = min(hi_exp, 1024 - bits)  # mant·2^q < 2^1024
    q_lo = min(max(lo_exp, -1074), q_hi)
    q = int(rng.integers(q_lo, q_hi + 1))
    return math.ldexp(float(mant), q) * float(rng.choice([-1.0, 1.0]))


def _rand_array(rng, shape):
    mode = int(rng.integers(4))
    c = int(rng.integers(-1074, 1000))
    out = np.empty(shape)
    for idx in np.ndindex(shape):
        if mode == 0:  # full range
            out[idx] = _rand_float(rng)
        elif mode == 1:  # one cluster
            out[idx] = _rand_float(rng, c - 40, c + 40)
        elif mode == 2:  # subnormal and near-overflow in one array
            out[idx] = (
                _rand_float(rng, -1074, -1030)
                if rng.random() < 0.5
                else _rand_float(rng, 980, 1023)
            )
        else:  # around the window edges 2^±256
            s = float(rng.choice([-256.0, 256.0]))
            out[idx] = _rand_float(rng, int(s) - 60, int(s) + 5)
    return out


def test_pow2_exponent_exact_even_and_as_specified():
    """1b: 20,000 arrays mixing subnormal and near-overflow entries, zeros, −0.0, η, the largest
    double and the window edges, in ``M`` and in ``atol``. ``k`` is even, equals the documented
    ``max(k_t, k_lo)`` (re-derived here from the exact 2-adic valuations) or 0 in the window,
    every ``2ᵏx`` is exact and finite, and ``2ᵏ·x_max ∈ [¼, 1)`` whenever ``k = k_t ≠ 0``."""
    rng = _rng("r5-pow2")
    hits = {"window": 0, "target": 0, "pinned": 0, "zero": 0}
    for _ in range(20_000):
        n = int(rng.integers(1, 5))
        a = _rand_array(rng, (n, n))
        t = rng.random()
        atol = (
            np.abs(_rand_array(rng, (n, n)))
            if t < 0.7
            else np.full((n, n), float(rng.choice([0.0, ETA, MAXF, -0.0])))
        )
        k = la._pow2_exponent(a, atol)
        assert k % 2 == 0
        vals = [float(x) for x in np.concatenate([a.ravel(), atol.ravel()]) if x != 0.0]
        if not vals:
            assert k == 0
            hits["zero"] += 1
            continue
        xmax = max(abs(x) for x in vals)
        e = math.frexp(xmax)[1]
        in_window = 2.0**-256 <= xmax < 2.0**256
        k_lo = -1074 - min(_v2(x) for x in vals)
        k_lo += k_lo % 2
        k_t = -e - ((-e) % 2)
        assert k == (0 if in_window else max(k_t, k_lo)), (a.tolist(), atol.tolist())
        for x in vals:
            y = math.ldexp(x, k)
            assert math.isfinite(y) and Fraction(y) == Fraction(x) * Fraction(2) ** k
        assert np.array_equal(np.ldexp(np.ldexp(a, k), -k), a)
        if in_window:
            hits["window"] += 1
        elif k == k_t:
            assert 0.25 <= math.ldexp(xmax, k) < 1.0
            hits["target"] += 1
        else:
            hits["pinned"] += 1
    assert min(hits.values()) >= 100, hits


def test_lowest_set_bit_log2_is_exact():
    """``np.log2`` of the lowest set bit (a power of two ≤ 2⁵²) must be an exact integer."""
    low = 2.0 ** np.arange(53)
    assert np.array_equal(np.log2(low).astype(np.int64), np.arange(53))


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), -float("inf")])
@pytest.mark.parametrize("where", ["m_diag", "m_off", "atol"])
def test_nonfinite_inputs_refused_cleanly(bad, where):
    """1b: NaN/±inf never reach the verdict: in ``M`` a ``CovarianceError`` ("non-finite"), in
    ``atol`` a ``ValueError``."""
    m, atol = np.eye(2), np.full((2, 2), 0.1)
    if where == "m_diag":
        m[1, 1] = bad
    elif where == "m_off":
        m[0, 1] = bad
    else:
        atol[0, 1] = bad
    exc = ValueError if where == "atol" else CovarianceError
    with pytest.raises(exc, match=r"non-finite|finite"):
        check_noise_covariance(m, 2, "M", atol=atol)


@pytest.mark.parametrize("neg", [-ETA, -1.0, -MAXF])
def test_negative_atol_refused(neg):
    with pytest.raises(ValueError, match="finite and >= 0"):
        check_noise_covariance(np.eye(2), 2, "M", atol=np.array([[0.1, neg], [0.1, 0.1]]))


def test_negative_zero_gives_the_same_result():
    """1b: replacing +0.0 by −0.0 in ``M`` and ``atol`` changes neither the verdict nor the
    decision (gray-zone matrices with many zero entries, including the mixed-range scaling)."""
    rng = _rng("r5-negzero")
    differ = []
    for t in range(600):
        n = int(rng.integers(2, 6))
        m = rng.integers(-4, 5, (n, n)).astype(float) * (rng.random((n, n)) < 0.6)
        m = m + m.T if rng.random() < 0.7 else m
        atol = rng.integers(0, 3, (n, n)).astype(float) * (rng.random((n, n)) < 0.5)
        if t % 3 == 0:
            d = np.ldexp(1.0, rng.integers(-520, 500, n))
            m, atol = m * d[:, None] * d[None, :], atol * d[:, None] * d[None, :]
        mz = np.where(m == 0.0, -0.0, m)
        az = np.where(atol == 0.0, -0.0, atol)
        r = []
        for mm, aa in ((m, atol), (mz, az)):
            try:
                out, info = check_noise_covariance(mm, n, "M", atol=aa)
                r.append((info.decision, out))
            except CovarianceError:
                r.append(("rejected", None))
        if r[0][0] != r[1][0]:
            differ.append((m.tolist(), atol.tolist()))
    # pre-registered: verdict (and decision) unchanged. The returned matrix itself may differ
    # (eigenvectors of matrices with ±0 entries differ): observed in 2 of 600, both not_excluded.
    assert differ == []


# --- 1c: completeness on exactly feasible families ----------------------------------------------


def _null_gram(rng, n):
    """Integer ``G`` (n × r) with ``Gᵀz = 0`` for an integer ``z``: ``P = GGᵀ`` is singular."""
    z = rng.integers(-3, 4, n)
    if not np.any(z):
        z[0] = 1
    b = rng.integers(-3, 4, (n, int(rng.integers(1, n))))
    g = int(z @ z) * b - np.outer(z, z @ b)
    return g, z


def _feasible_case(rng, family):
    """``(M, atol, P_int, D_exp)`` with ``M = D(P + E)D``, ``atol = D A D``, ``|E| ≤ A`` (ints)."""
    if family == "large_n":
        n = int(rng.integers(9, 16))
    else:
        n = int(rng.integers(2, 8))
    if family == "offdiag":  # correlations ≈ ±1: rows of G nearly parallel
        s = rng.choice([-1, 1], n)
        g = np.column_stack([s * 64, rng.integers(-2, 3, n)])
        z = None
    elif rng.random() < 0.5:
        g, z = _null_gram(rng, n)
    else:
        g, z = rng.integers(-4, 5, (n, int(rng.integers(1, n + 1)))), None
    p = g @ g.T
    t = rng.integers(0, 4, (n, n))
    if rng.random() < 0.6:
        t = np.triu(t) + np.triu(t, 1).T
    if z is not None and rng.random() < 0.7:  # boundary-tight against the null vector
        e = -t * np.sign(np.outer(z, z))
    else:
        e = rng.integers(-1, 2, (n, n)) * t
    if family == "offdiag":  # push |Mᵢⱼ| above √(MᵢᵢMⱼⱼ): every 2×2 minor of M negative
        e = t * np.sign(p) * (1 - np.eye(n, dtype=int)) - np.diag(np.diag(t))
    a = np.abs(e) + rng.integers(0, 2, (n, n)) * (rng.random((n, n)) < 0.3)
    if family in ("mixed", "large_n"):
        dexp = rng.integers(-530, 500, n) if family == "mixed" else rng.integers(-40, 40, n)
    else:
        dexp = rng.integers(-30, 30, n)
    sc = dexp[:, None] + dexp[None, :]
    m = np.ldexp((p + e).astype(float), sc)
    atol = np.ldexp(a.astype(float), sc)
    return m, atol, p, sc


def _assert_exactly_feasible(m, atol, p, sc):
    n = m.shape[0]
    for i in range(n):
        for j in range(n):
            pij = Fraction(int(p[i, j])) * Fraction(2) ** int(sc[i, j])
            assert abs(Fraction(m[i, j]) - pij) <= Fraction(atol[i, j])


@pytest.mark.parametrize(
    ("family", "count"), [("mixed", 4000), ("moderate", 3000), ("offdiag", 2000), ("large_n", 1000)]
)
def test_exactly_feasible_never_rejected(family, count):
    """1c / 2e: 10,000 exactly feasible matrices (integer Gram ``P``, half of them singular with
    the perturbation boundary-tight against the null vector, ``|M − P| ≤ atol`` asserted in
    rationals) are never rejected. ``mixed``: ``D`` spans 2⁻⁵³⁰ … 2⁺⁵⁰⁰, so entries run from
    subnormal to ≈ 2¹⁰⁰⁰ and ``k`` is pinned by ``k_lo``. ``offdiag``: correlations ≈ ±1 with
    every 2×2 minor of ``M`` negative. ``large_n``: n = 9–15. No RuntimeWarning in NumPy's
    default error state."""
    rng = _rng(f"r5-feasible-{family}")
    bad, pinned = [], 0
    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")
        for _ in range(count):
            m, atol, p, sc = _feasible_case(rng, family)
            _assert_exactly_feasible(m, atol, p, sc)
            if family == "mixed":
                big = max(float(np.max(np.abs(m))), float(np.max(atol)))
                pinned += big >= 2.0**256 and la._pow2_exponent(m, atol) > -math.frexp(big)[1] - 2
            if _verdict(m, atol) == "rejected":
                bad.append((m.tolist(), atol.tolist()))
    assert bad == []
    assert [str(x.message) for x in w if issubclass(x.category, RuntimeWarning)] == []
    if family == "mixed":
        assert pinned > count // 4


def test_atol_at_the_largest_double_accepts_everything():
    """1c (iii): with ``atol`` = the largest double, ``P = 0`` is within atol of every finite
    ``M`` (including negative variances and near-overflow entries), so nothing may be
    rejected; likewise with ``atolᵢⱼ = |Mᵢⱼ|`` off the diagonal."""
    rng = _rng("r5-atol-max")
    bad = []
    for _ in range(600):
        n = int(rng.integers(1, 7))
        m = _rand_array(rng, (n, n))
        for atol in (np.full((n, n), MAXF), np.where(np.eye(n, dtype=bool), MAXF, np.abs(m))):
            if _verdict(m, atol) == "rejected":
                bad.append((m.tolist(), atol.tolist()))
    assert bad == []


# --- 1d: monotone in atol over the whole range --------------------------------------------------


def _gray_matrix(rng, n, mixed):
    q, _ = np.linalg.qr(rng.standard_normal((n, n)))
    lam = 10.0 ** rng.uniform(-2, 1, n)
    lam[0] = -(10.0 ** rng.uniform(-3, 0))
    m = (q * lam) @ q.T
    if rng.random() < 0.3:
        m = m + 1e-3 * rng.standard_normal((n, n))  # asymmetric
    if rng.random() < 0.3:
        m[0, 0] = -abs(m[0, 0]) * rng.uniform(0, 0.1)
    d = np.ldexp(1.0, rng.integers(-480, 480, n) if mixed else rng.integers(-8, 8, n))
    return m * d[:, None] * d[None, :], d


def test_monotone_over_the_whole_range():
    """1d: ``atol = 2ᵗ·A`` swept over every ``t`` for which the scaled pattern stays finite
    (from all-underflowed to the largest double), with extra points where ``max(|M|, atol)``
    crosses the window edges ``2^±256`` (``k`` jumps there); scalar, entrywise and partly-zero
    patterns; ``M`` in the normal range or mixed. Plus random entrywise increases. Pass: no
    accepted→rejected transition."""
    rng = _rng("r5-monotone")
    bad, switched, calls = [], 0, 0
    for it in range(160):
        n = int(rng.integers(2, 8))
        m, d = _gray_matrix(rng, n, mixed=it % 2 == 1)
        pat = rng.random()
        if pat < 0.3:
            a0 = np.ones((n, n))
        elif pat < 0.7:
            b = np.abs(rng.standard_normal((n, n)))
            a0 = b + b.T
        else:
            a0 = np.abs(rng.standard_normal((n, n))) * (rng.random((n, n)) < 0.5)
        a0 = a0 * d[:, None] * d[None, :] if rng.random() < 0.5 else a0
        top = math.frexp(float(np.max(a0)))[1]
        ts = set(rng.integers(-1200, 1023 - top, 36).tolist()) | {1023 - top}
        mmax = math.frexp(float(np.max(np.abs(m))))[1]
        for edge in (-256, 256):
            for off in (-2, -1, 0, 1):
                ts.add(edge - top + off)
            ts.add(edge - mmax)
        seq = []
        for t in sorted(x for x in ts if x <= 1023 - top):
            with np.errstate(under="ignore"):
                atol = np.ldexp(a0, t)
            seq.append((t, _verdict(m, atol) != "rejected"))
            calls += 1
        flips = [i for i in range(1, len(seq)) if seq[i - 1][1] and not seq[i][1]]
        if flips:
            bad.append((m.tolist(), a0.tolist(), [seq[i][0] for i in flips]))
        switched += (not seq[0][1]) and seq[-1][1]
    # random entrywise increases, normal and mixed range
    for it in range(400):
        n = int(rng.integers(2, 7))
        m, d = _gray_matrix(rng, n, mixed=it % 2 == 1)
        a0 = (
            10.0 ** rng.uniform(-3, 0)
            * np.abs(rng.standard_normal((n, n)))
            * d[:, None]
            * d[None, :]
        )
        inc = a0 * rng.uniform(0, 3, (n, n)) * (rng.random((n, n)) < 0.5)
        a1 = a0 + inc  # ≥ a0 entrywise (rounding is monotone)
        assert np.all(a1 >= a0)
        if _verdict(m, a0) != "rejected" and _verdict(m, a1) == "rejected":
            bad.append((m.tolist(), a0.tolist(), "entrywise"))
    assert bad == []
    assert switched >= 100 and calls > 5000


# --- 2b: the exact 2×2 test against my own exact decision ---------------------------------------


def _ulp_shift(x: float, k: int) -> float:
    for _ in range(abs(k)):
        x = math.nextafter(x, math.inf if k > 0 else -math.inf)
    return x


def _fsqrt(q: Fraction) -> float:
    """float(√q) for a rational ``q ≥ 0`` (60 guard bits; correctly rounded up to ~2⁻⁶⁰)."""
    if q == 0:
        return 0.0
    num, den = q.numerator, q.denominator
    s = math.isqrt(num * den * 4**80)
    return float(Fraction(s, den * 2**80))


def _tight_pair(rng):
    """A 2×2 ``(M, atol)`` with ``δ² ≈ UᵢUⱼ`` within a few ulps, full mantissas, any scale."""
    ce = int(rng.integers(-1074, 1000))
    span = int(rng.integers(0, 60))
    u = [_rand_float(rng, ce - span, ce + 20), _rand_float(rng, ce - span, ce + 20)]
    u = [abs(x) for x in u]
    a_d = [0.0 if rng.random() < 0.4 else abs(_rand_float(rng, ce - 60, ce)) for _ in range(2)]
    mdiag = [u[i] - a_d[i] for i in range(2)]  # rounded: Uᵢ = Mᵢᵢ + aᵢᵢ is then exact rational
    if rng.random() < 0.05:
        mdiag[0] = -a_d[0]  # U₀ = 0 exactly
    uu = (Fraction(mdiag[0]) + Fraction(a_d[0])) * (Fraction(mdiag[1]) + Fraction(a_d[1]))
    root = _fsqrt(uu) if uu > 0 else 0.0
    a12 = 0.0 if rng.random() < 0.4 else abs(_rand_float(rng, ce - 60, ce))
    sgn = float(rng.choice([-1.0, 1.0]))
    try:
        m12 = _ulp_shift(sgn * float(Fraction(root) + Fraction(a12)), int(rng.integers(-8, 9)))
    except OverflowError:
        return None
    if rng.random() < 0.5:
        m21, a21 = m12, a12
    else:  # asymmetric: a different interval whose intersection may set lo or hi
        a21 = abs(_rand_float(rng, ce - 60, ce)) if rng.random() < 0.7 else 0.0
        m21 = _ulp_shift(m12 + sgn * float(rng.choice([0.0, a21, -a21])), int(rng.integers(-4, 5)))
    m = np.array([[mdiag[0], m12], [m21, mdiag[1]]])
    atol = np.array([[a_d[0], a12], [a21, a_d[1]]])
    if rng.random() < 0.1:
        m = np.where(m == 0.0, -0.0, m)
    return m, atol


def test_pair_certificate_matches_my_exact_decision_ulp_tight():
    """2b: 20,000 ulp-tight pairs (full 53-bit mantissas, ``Uᵢ`` with rounding, symmetric and
    asymmetric, ``−0.0``, ``Uᵢ = 0``, scales from subnormal to near overflow, across the
    ``[2⁻¹⁰⁰⁰, 2¹⁰⁰⁰]`` screen edges). ``_pair_certificate`` fires iff my exact oracle says
    the pair is infeasible; for ``n = 2`` the whole verdict is exact feasibility (also the
    empty-interval case, which the asymmetry certificate covers)."""
    rng = _rng("r5-pair")
    bad, fired, near, verdicts = [], 0, 0, 0
    for t in range(20_000):
        case = _tight_pair(rng)
        if case is None or not (np.all(np.isfinite(case[0])) and np.all(np.isfinite(case[1]))):
            continue
        m, atol = case
        want = not X.pair_feasible(m, atol, 0, 1)
        lo, hi = X.sym_box(m, atol)
        empty = lo[0][1] > hi[0][1]
        got = la._pair_certificate(m, atol) is not None
        if not empty and got != want:
            bad.append(("pair", m.tolist(), atol.tolist(), want))
        fired += want
        uu = (Fraction(m[0, 0]) + Fraction(atol[0, 0])) * (Fraction(m[1, 1]) + Fraction(atol[1, 1]))
        if uu > 0:
            dl = max(lo[0][1], -hi[0][1], Fraction(0))
            near += abs(dl * dl - uu) <= uu * Fraction(1, 2**48)
        if t % 5 == 0:
            verdicts += 1
            if (_verdict(m, atol) == "rejected") != want:
                bad.append(("verdict", m.tolist(), atol.tolist(), want))
    assert bad == []
    assert 4000 < fired < 16000 and near > 5000 and verdicts >= 3900


def test_pair_certificate_embedded_in_larger_matrices():
    """2b: the tight pair at a random position in an ``n``-matrix (n = 3–6) whose other pairs
    are certainly feasible; the 2×2 test must agree with my oracle over all pairs."""
    rng = _rng("r5-pair-embed")
    bad = []
    for _ in range(3000):
        case = _tight_pair(rng)
        if case is None or not (np.all(np.isfinite(case[0])) and np.all(np.isfinite(case[1]))):
            continue
        m2, a2 = case
        n = int(rng.integers(3, 7))
        i, j = sorted(rng.choice(n, 2, replace=False).tolist())
        m = np.zeros((n, n))
        atol = np.zeros((n, n))
        for k in range(n):
            m[k, k] = float(rng.choice([1.0, 2.0**600, 2.0**-600]))
        m[i, i], m[j, j], m[i, j], m[j, i] = m2[0, 0], m2[1, 1], m2[0, 1], m2[1, 0]
        atol[i, i], atol[j, j], atol[i, j], atol[j, i] = a2[0, 0], a2[1, 1], a2[0, 1], a2[1, 0]
        lo, hi = X.sym_box(m, atol)
        if lo[i][j] > hi[i][j]:
            continue
        want = X.any_pair_infeasible(m, atol)
        if (la._pair_certificate(m, atol) is not None) != want:
            bad.append((m.tolist(), atol.tolist(), want))
    assert bad == []


# --- 2d: "λ_min(S) < −n·a ⇒ rejected" -----------------------------------------------------------

_H4 = np.array([[1, 1, 1, 1], [1, -1, 1, -1], [1, 1, -1, -1], [1, -1, -1, 1]])


def _flat_case(rng):
    """``M = fl(H Λ H)/4`` (rounded once, from the exact rational), ``H`` the 4×4 Hadamard
    matrix: the min-eigenvector is flat (``|vᵢ|`` equal), λ₁ ≈ −1, the others 10⁴ … 10¹²."""
    lam = [Fraction(-1)] + [Fraction(float(10.0 ** rng.uniform(4, 12))) for _ in range(3)]
    if rng.random() < 0.5:
        lam[1] = Fraction(-1) + Fraction(float(10.0 ** rng.uniform(-3, -0.3)))
    m = np.array(
        [
            [float(sum(_H4[i, k] * lam[k] * _H4[j, k] for k in range(4)) / 4) for j in range(4)]
            for i in range(4)
        ]
    )
    return m


def _not_psd_shifted(m, c: Fraction) -> bool:
    s = X.sym_exact(m)
    n = len(s)
    return not X.exact_psd([[s[i][j] + (c if i == j else 0) for j in range(n)] for i in range(n)])


def _threshold_a(m) -> float | None:
    """The largest double ``a`` with ``S + n·a·I`` not PSD (exact), i.e. ``λ_min(S) < −n·a``."""
    n = m.shape[0]
    lam = float(np.linalg.eigvalsh(0.5 * (m + m.T))[0])
    if lam >= 0:
        return None
    lo_i = int(np.array(-lam / n * 0.5).view(np.int64))
    hi_i = int(np.array(-lam / n * 2.0).view(np.int64))
    f = lambda i: float(np.array(i, dtype=np.int64).view(np.float64))  # noqa: E731
    if not _not_psd_shifted(m, n * Fraction(f(lo_i))) or _not_psd_shifted(m, n * Fraction(f(hi_i))):
        return None
    while hi_i - lo_i > 1:
        mid = (lo_i + hi_i) // 2
        if _not_psd_shifted(m, n * Fraction(f(mid))):
            lo_i = mid
        else:
            hi_i = mid
    return f(lo_i)


def _flat_cases():
    rng = _rng("r5-lambda-flat")
    for _ in range(80):
        m = _flat_case(rng)
        a = _threshold_a(m)
        if a is not None:
            yield m, a


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="R5-D1: the documented claim 'with scalar atol = a, every M with λ_min(S) < −n·a is "
    "rejected' is false at the last double below the exact threshold: the test vector is a "
    "computed eigenvector, not the exact one (here λ_min(S) + n·a ≈ −1e-23·a)",
)
def test_every_matrix_beyond_n_atol_is_rejected_at_the_threshold():
    """2d (pre-registered: 0 acceptances): ``a`` = the largest double with ``λ_min(S) < −n·a``
    exactly (bisection on the binary64 grid, exact LDLᵀ); the claim says ``M`` is rejected."""
    slips = [
        (m.tolist(), a) for m, a in _flat_cases() if _verdict(m, np.full((4, 4), a)) != "rejected"
    ]
    assert slips == []


def test_beyond_n_atol_rejected_with_a_rounding_margin():
    """2d (the scoped claim suggested for R5-D1): with ``λ_min(S) + n·a ≤ −2n·u·‖S‖_F``
    (exactly: ``a`` lowered by ``2u‖S‖_F`` below the exact threshold) every matrix is
    rejected. Measured depth of the failures below the threshold (round-5 probe, 400 cases of
    this family): up to 2,004 ulps of ``a`` (relative 4.5e-13) at ``‖S‖₂/a ≈ 1.6e12``; the
    margin here is ≈ 1e-4 relative at that conditioning."""
    n_cases, bad = 0, []
    u = 2.0**-53
    for m, a in _flat_cases():
        n_cases += 1
        margin = 2.0 * u * float(np.linalg.norm(m)) * (1 + 1e-6)
        a_in = a - margin
        if a_in <= 0:
            continue
        assert float(Fraction(a) - Fraction(a_in)) >= 2.0 * u * float(np.linalg.norm(m))
        if _verdict(m, np.full((4, 4), a_in)) != "rejected":
            bad.append((m.tolist(), a_in))
    assert bad == []
    assert n_cases >= 60


# --- 5: the corrected round-3 value -------------------------------------------------------------


def test_round3_example_misses_atol_by_2_9e_17_exactly():
    """5: ``U₂ = fl(1 − 1e-6) + fl(1e-6)`` is short of 1 by 135795/2⁷² ≈ 2.876e-17 (exact), and
    ``δ² − U₁U₂ > 0`` with ``U₁ = 1 + fl(1e-20)``, ``δ = 1 − fl(1e-20)``: exactly infeasible,
    as the implementer states; my oracle agrees, and the library proves it."""
    u2 = Fraction(1 - 1e-6) + Fraction(1e-6)
    assert 1 - u2 == Fraction(135795, 2**72)
    assert 2.87e-17 < float(1 - u2) < 2.88e-17
    m = np.array([[1.0, 1.0], [1.0, 1 - 1e-6]])
    atol = np.array([[1e-20, 1e-20], [1e-20, 1e-6]])
    gap = (1 - Fraction(1e-20)) ** 2 - (1 + Fraction(1e-20)) * u2
    assert 2.87e-17 < float(gap) < 2.88e-17
    assert not X.pair_feasible(m, atol, 0, 1)
    assert _verdict(m, atol) == "rejected"
