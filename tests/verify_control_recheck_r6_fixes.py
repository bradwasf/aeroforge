"""Verifier re-check of the control round-6 fix round (report §21: R6-D1..D3, N7, N8) on
main after PRs #115 and #123 changed ``frequency._csolve``. Written by a verifier, not the
implementer.

References: analytic values derived in each test, the independent oracles
``control_r5_oracle`` / ``control_r4_oracle`` (standard library only; they do not import
``aeroforge.control.exact``), and a plain Euclidean gcd over ``Fraction`` written here. The
module's own exact path is never the reference.

Tolerances (pre-registered, before any of these checks was run):
* R6-D1 exact results: oracle brackets inside the module's (exact rational comparison,
  ``control_r5_families.compare``), or a fallback that carries a flag; the §20 reproducer
  must now be *exact* (not merely flagged): ``|w_gc - 1| <= 1e-12``, ``|DM - pi/2| <= 1e-9``;
  refined roots: the known rational root inside ``[lo, hi]`` and ``hi - lo <= rel * lo``;
* R6-D2: only ``ValueError`` may escape; an exact result satisfies ``value <= peak <= upper``
  with the analytic peak (exact rational comparison); a fallback estimate is within
  ``1e-9`` relative of it (10x the float search's ``rtol`` of 1e-10);
* R6-D3: gcd equal (after normalisation) to the independent Euclidean gcd; at most 1.0 s of
  CPU between consecutive budget checks while the exact TF of a ``_true_hidden`` loop forms;
* N7: ``20 log10(DBL_MAX)`` rounds to 6165.09; N8: no evaluation at a negative or NaN point.
"""

from __future__ import annotations

import math
import random
import time
import warnings
from fractions import Fraction as Fr

import control as ct
import control_r5_families as F
import numpy as np
import pytest

from aeroforge.control import exact as ex
from aeroforge.control import frequency as fr
from aeroforge.control import lti


def _quiet(f, *a, **k):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return f(*a, **k)


def _clear():
    fr._SS_CACHE.clear()
    fr._TF_CACHE.clear()


# ------------------------------------------------------------------------------------------
# R6-D1: coefficient spreads beyond 1e600 (the regime of the silent wrong w_gc)
# ------------------------------------------------------------------------------------------
def test_r6_d1_reproducer_is_now_exact():
    # |D(jw)|^2 = (1 - 5e-324 w^2)^2 + 1e600 w^2 = 1e600 at w = 1 - O(1e-600): w_gc = 1,
    # PM = 90 deg - O(1e-300), DM = pi/2 (derivation as in verify_control_r6_margins)
    m = _quiet(lti.loop_margins, ct.tf([1e300], [5e-324, 1e300, 1.0]))
    assert m.status == "ok" and m.method == "exact", (m.status, m.method, m.flags)
    assert abs(m.omega_gc - 1.0) <= 1e-12 and abs(m.delay_margin - math.pi / 2) <= 1e-9


EXTREME = [
    ([k * g], [eps, k, 1.0])
    for k in (1e300, 1e250, 1e200)
    for eps in (5e-324, 1e-315, 1e-300)
    for g in (1.0, 0.5, 3.0, 1e3)
] + [
    ([1e300], [5e-324, 1e-310, 1e300, 1.0]),  # third order, spread 1e624
    ([1e300, 1.0], [5e-324, 1e300, 1e-100, 1.0]),
    ([2e-300], [1e-300, 1e300, 1.0]),
]


@pytest.mark.parametrize("num,den", EXTREME, ids=[f"x{i}" for i in range(len(EXTREME))])
def test_r6_d1_extreme_spread_loops_match_the_oracle_or_are_flagged(num, den):
    L = ct.tf(num, den)
    _clear()
    res = F.compare(L, lti, fr)
    issues = res["issues"]
    if issues and issues[0].startswith("not_exact"):
        # a fallback is acceptable only if it says so
        assert any(c in ("unverified", "crossing_unresolved") for c, _ in res["flags"]), res
        issues = issues[1:]
    assert issues == [], (num, den, res)


def test_r6_d1_refine_reaches_relative_width_on_roots_over_thousands_of_binades():
    rng = random.Random(21_001)
    for _ in range(12):
        roots = set()
        while len(roots) < 6:
            e = rng.randint(-3000, 3000)
            roots.add(Fr(rng.randint(1, 2**20) | 1) * (Fr(2) ** e))
        # a cluster that needs the bisection phase inside one octave
        base = Fr(rng.randint(2**10, 2**11))
        roots |= {base, base + Fr(1, 2**200), base + Fr(3, 2**201)}
        p = [1]
        for r in roots:
            p = ex._mul(p, [-r.numerator, r.denominator])
        iso = ex.isolate_positive(p)
        assert len(iso) == len(roots)
        rel = Fr(1, 2**64)
        for r, true in zip(iso, sorted(roots), strict=True):
            r.refine(rel)
            assert r.lo <= true <= r.hi
            assert r.exact or r.hi - r.lo <= rel * r.lo


# ------------------------------------------------------------------------------------------
# R6-D2: float fallback of the peak on |z| > 2^511.5 systems, after #115 / #123
# ------------------------------------------------------------------------------------------
def _diag_ss(poles, res):
    """G = sum r_i / (s + p_i), p_i > 0, r_i > 0: peak at w = 0, equal to sum r_i / p_i
    (|sum r_i/(jw + p_i)| <= sum r_i/|jw + p_i| <= sum r_i/p_i, equality at w = 0)."""
    n = len(poles)
    A = np.diag([-p for p in poles])
    B = np.ones((n, 1))
    C = np.array([res], float)
    peak = sum(Fr(r) / Fr(p) for p, r in zip(poles, res, strict=True))
    return ct.ss(A, B, C, 0.0), peak


D2_CASES = [
    _diag_ss([1e300], [2e300]),
    _diag_ss([1e300, 2e300], [1e300, 1e300]),
    _diag_ss([1e300, 1.0, 1e-300], [1e300, 1.0, 1e-300]),
    _diag_ss([1.5e308, 1e200], [1.5e308, 1e200]),
    (ct.tf([2.0], [1e-300, 1.0]), Fr(2)),
    (ct.tf([2.0], [5e-324, 1.0]), Fr(2)),
    (ct.tf([3.0], [1e-200, 1.0]), Fr(3)),
]


@pytest.mark.parametrize("budget", [None, 0.0])
@pytest.mark.parametrize("case", range(len(D2_CASES)))
def test_r6_d2_peak_raises_only_value_error_and_encloses(case, budget, monkeypatch):
    L, peak = D2_CASES[case]
    if budget is not None:
        monkeypatch.setattr(ex, "EXACT_TIME_BUDGET", budget)
    _clear()
    try:
        pk = _quiet(fr.hinf_norm, fr.realisation(L))
    except ValueError:
        return  # documented
    if pk.exact:  # proven: must enclose
        assert Fr(pk.value) <= peak <= Fr(pk.upper), (case, budget, pk, float(peak))
    else:  # unproven estimate: within 10x the float search's rtol (1e-10)
        assert pk.fallback is not None
        assert abs(Fr(pk.value) - peak) <= Fr(1, 10**9) * peak, (case, pk, float(peak))
    _clear()
    try:
        v, _w = _quiet(lti.peak_gain, L)
    except ValueError:
        return
    assert v == pk.value


# ------------------------------------------------------------------------------------------
# R6-D3: modular gcd against an independent Euclidean gcd; adversarial primes
# ------------------------------------------------------------------------------------------
def _euclid_gcd(f, g):
    """gcd over Q by the plain Euclidean algorithm on Fraction coefficients (low first),
    returned as a primitive integer polynomial with positive leading coefficient."""

    def trim(p):
        p = list(p)
        while p and p[-1] == 0:
            p.pop()
        return p

    a, b = trim(Fr(c) for c in f), trim(Fr(c) for c in g)
    while b:
        r = list(a)
        while r and len(r) >= len(b):
            q = r[-1] / b[-1]
            sh = len(r) - len(b)
            for i, c in enumerate(b):
                r[sh + i] -= q * c
            r = trim(r)
        a, b = b, r
    if not a:
        return []
    den = math.lcm(*(c.denominator for c in a))
    ints = [int(c * den) for c in a]
    cont = math.gcd(*ints)
    ints = [c // cont for c in ints]
    return ints if ints[-1] > 0 else [-c for c in ints]


def _top_primes(k):
    return [ex._gcd_prime(i) for i in range(k)]


def test_r6_d3_leading_coefficients_divisible_by_the_first_primes():
    # every one of the first 3 primes of the modular gcd divides both leading coefficients,
    # so they must be skipped; the result must still be the gcd
    rng = random.Random(21_003)
    lcp = math.prod(_top_primes(3))
    for _ in range(20):
        h = [rng.randint(-50, 50) for _ in range(rng.randint(1, 4))] + [lcp]
        a = [rng.randint(-(2**40), 2**40) for _ in range(rng.randint(1, 5))] + [1]
        b = [rng.randint(-(2**40), 2**40) for _ in range(rng.randint(1, 5))] + [-1]
        f, g = ex._mul(h, a), ex._mul(h, b)
        assert ex._gcd(f, g) == _euclid_gcd(f, g), (h, a, b)


def test_r6_d3_unlucky_primes_raise_the_modular_degree():
    # a = h (x - r1), b = h (x - r2) with r2 = r1 + p_0 p_1: modulo the first two primes the
    # gcd has degree deg h + 1 (unlucky); the true gcd is h
    rng = random.Random(21_004)
    p0, p1 = _top_primes(2)
    for _ in range(20):
        h = [rng.randint(-(2**30), 2**30) for _ in range(rng.randint(1, 4))] + [
            rng.randint(1, 2**30)
        ]
        r1 = rng.randint(-(2**20), 2**20)
        r2 = r1 + p0 * p1 * rng.choice((1, -1))
        f, g = ex._mul(h, [-r1, 1]), ex._mul(h, [-r2, 1])
        assert ex._gcd(f, g) == _euclid_gcd(f, g), (h, r1)
    # and a coprime pair that is not coprime modulo the first prime (and _coprime's primes)
    for q in (*ex._PRIMES, p0):
        f, g = [-1, 1], [-(1 + q), 1]
        assert ex._gcd(f, g) == [1]


def test_r6_d3_random_products_with_contents_and_signs():
    rng = random.Random(21_005)
    for _ in range(80):
        h = [rng.randint(-(2**60), 2**60) for _ in range(rng.randint(0, 6))] + [
            rng.choice((1, -1)) * rng.randint(1, 2**60)
        ]
        a = [rng.randint(-(2**200), 2**200) for _ in range(rng.randint(1, 6))] + [
            rng.randint(1, 2**200)
        ]
        b = [rng.randint(-9, 9) for _ in range(rng.randint(1, 6))] + [rng.randint(1, 9)]
        f = ex._scale(ex._mul(h, a), rng.randint(1, 2**40))
        g = ex._scale(ex._mul(h, b), -rng.randint(1, 2**40))
        assert ex._gcd(f, g) == _euclid_gcd(f, g)


def _true_hidden(seed: int, k: int, n: int = 20) -> ct.StateSpace:
    # as verify_control_r6_margins._true_hidden (the §20 construction)
    rng = np.random.default_rng(seed)
    A = rng.normal(size=(n, n)) * 2.0 ** rng.integers(-1074, 1024, (n, n))
    B = rng.normal(size=(n, 1)) * 2.0 ** rng.integers(-1074, 1024, (n, 1))
    C = rng.normal(size=(1, n)) * 2.0 ** rng.integers(-1074, 1024, (1, n))
    A[n - k :, : n - k] = 0.0
    B[n - k :, 0] = 0.0
    return ct.ss(A, B, C, 0.0)


class _LongStep(Exception):
    pass


@pytest.mark.slow
@pytest.mark.parametrize("seed,k", [(3, 3), (5, 5), (7, 6)])
def test_r6_d3_no_cpu_gap_over_one_second_on_other_seeds(seed, k, monkeypatch):
    r = fr.realisation(_true_hidden(seed, k))
    state = {"last": time.process_time(), "worst": 0.0}

    def tick() -> None:
        now = time.process_time()
        state["worst"] = max(state["worst"], now - state["last"])
        state["last"] = now
        if state["worst"] > 1.0:
            raise _LongStep

    monkeypatch.setattr(ex, "_tick", tick)
    try:
        with ex.budget(1e9):
            ex.RationalLoop.from_ss(r.A, r.B, r.C, r.D, r.dt)
    except (_LongStep, ex.ExactBudgetExceeded):
        pass
    assert state["worst"] <= 1.0, f"{state['worst']:.2f} s CPU between two budget checks"


# ------------------------------------------------------------------------------------------
# N7, N8
# ------------------------------------------------------------------------------------------
def test_n7_db_value():
    assert f"{20.0 * math.log10(1.7976931348623157e308):.2f}" == "6165.09"


def test_n8_negative_zero_and_nan_ends():
    pts = []

    def f(x):
        pts.append(x)
        return 1.0 if x > 0.25 else -1.0

    x = fr._bisect_bits(f, -0.0, 1.0)
    assert x == 0.25 and all(p >= 0.0 and not math.isnan(p) for p in pts)
    assert math.copysign(1.0, fr._bisect_bits(f, -0.0, 0.0)) == 1.0
    assert math.isnan(fr._bisect_bits(f, math.nan, math.nan))
