"""Implementer tests for the round-5 fixes R5-D1 ... R5-D6 and nits N3, N5, N6 (report §19).

Written by the implementer (not independent evidence). References are analytic, exact
``fractions.Fraction`` comparisons on the binary64 arguments, or properties of the code path
(which function ran, which budget it saw). The verifier's reproducers are in
``verify_control_r5_margins.py``.

Tolerances (fixed before running): directed rounding is checked by exact rational
comparison; the geometric midpoint must lie strictly inside the gap and within one binade of
its geometric mean; time bounds are generous (10 s for work measured at well under 1 s) so
that they hold under machine load.
"""

from __future__ import annotations

import math
import random
import sys
import time
import warnings
from fractions import Fraction as Fr

import control as ct
import numpy as np
import pytest

from aeroforge.control import exact as ex
from aeroforge.control import frequency as fr
from aeroforge.control import lti, robustness

DBL_MAX = sys.float_info.max
s = ct.tf("s")


def _quiet(f, *a, **k):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return f(*a, **k)


def _next_up(x: float) -> float:
    return math.nextafter(x, math.inf)


def _next_down(x: float) -> float:
    return math.nextafter(x, -math.inf)


# ------------------------------------------------------------------------------------------
# N5: directed rounding (kills M2 "f_down not directed" and M3 "f_down = inf above DBL_MAX")
# ------------------------------------------------------------------------------------------
def _random_rationals(k: int = 3000, seed: int = 5):
    rng = random.Random(seed)
    for _ in range(k):
        e = rng.randint(-1100, 1100)
        num = rng.randint(1, 1 << 80) * rng.choice((1, -1))
        den = rng.randint(1, 1 << 80)
        yield Fr(num, den) * (Fr(2) ** e)
    # just above / below DBL_MAX and at binary64 values (exact cases)
    yield from (Fr(DBL_MAX), Fr(DBL_MAX) + Fr(1, 3), Fr(DBL_MAX) * 2, Fr(10) ** 400,
                Fr(1, 10 ** 400), Fr(1), Fr(1, 3), Fr(-1, 3), -Fr(DBL_MAX) * 2)


def test_f_down_f_up_are_directed_and_saturate_correctly():
    above = 0
    for q in _random_rationals():
        d, u = ex.f_down(q), ex.f_up(q)
        if q > Fr(DBL_MAX):
            above += 1
            assert d == DBL_MAX, q  # M3: inf would be a false lower bound
            assert u == math.inf
            continue
        if q < -Fr(DBL_MAX):
            assert d == -math.inf and u == -DBL_MAX
            continue
        # M2: round-to-nearest is above q for about half of these arguments
        assert Fr(d) <= q, q
        assert Fr(u) >= q, q
        # tight: the neighbour on the other side is beyond q
        assert d == DBL_MAX or Fr(_next_up(d)) > q
        assert u == -DBL_MAX or Fr(_next_down(u)) < q
        if Fr(d) == q:
            assert d == u
    assert above > 20


def test_f_down_differs_from_round_to_nearest_somewhere():
    # sanity of the property test above: a not-directed f_down (M2) fails it
    q = Fr(1) + Fr(3, 2 ** 54)  # nearest binary64 is 1 + 2^-52 > q
    assert ex.to_float(q) > q
    assert ex.f_down(q) == 1.0 and ex.f_up(q) == 1.0 + 2.0 ** -52


# ------------------------------------------------------------------------------------------
# N6: monte_carlo keeps every sample's ``unverified`` flag (kills M7)
# ------------------------------------------------------------------------------------------
def test_monte_carlo_keeps_unverified_flags_of_every_sample(monkeypatch):
    from control_models import longitudinal

    from aeroforge.control import autopilot

    monkeypatch.setattr(ex, "EXACT_TIME_BUDGET", 0.0)  # every margin falls back: unverified
    nominal = longitudinal()
    spec = autopilot.pitch_attitude_hold(nominal).spec
    res = _quiet(robustness.monte_carlo, lambda p: nominal, spec,
                 {"k": robustness.Uniform(0.9, 1.1)}, n=3, seed=2)
    unv = [f for f in res.flags if f["code"] == "unverified"]
    assert {f["sample"] for f in unv} == {0, 1, 2}
    assert all(f["reason"] == "exact_budget" for f in unv)
    assert res.flag_counts()["unverified"] == 3  # samples carrying the flag
    assert list(res.sample_status) == ["unvalidated"] * 3 and res.status == "unvalidated"


# ------------------------------------------------------------------------------------------
# R5-D5: one budget per call; the fallback uses no exact arithmetic
# ------------------------------------------------------------------------------------------
def test_one_shared_deadline_for_every_exact_step_of_a_call(monkeypatch):
    seen = []
    crossings, peak, stable = ex._crossings, ex._exact_peak, ex.RationalLoop.closed_loop_stable

    def spy(f):
        def g(*a, **k):
            seen.append(ex._DEADLINE.get())
            return f(*a, **k)
        return g

    monkeypatch.setattr(ex, "_crossings", spy(crossings))
    monkeypatch.setattr(ex, "_exact_peak", spy(peak))
    monkeypatch.setattr(ex.RationalLoop, "closed_loop_stable", spy(stable))
    fr._SS_CACHE.clear()
    m = _quiet(lti.loop_margins, 2.0 / (s + 1) ** 3)
    assert m.method == "exact" and m.status == "ok"
    # crossings, closed-loop stability, Ms, Mt, disk: one deadline, set by loop_margins
    assert len(seen) == 5 and len(set(seen)) == 1 and seen[0] is not None


def test_budget_fallback_never_evaluates_exact_errors(monkeypatch):
    def forbidden(*_a, **_k):
        raise AssertionError("exact error evaluation inside the fallback")

    monkeypatch.setattr(ex, "EXACT_TIME_BUDGET", 0.0)
    monkeypatch.setattr(fr, "_exact_errors", forbidden)
    fr._SS_CACHE.clear()
    L = ct.ss(np.diag(-np.linspace(0.5, 3.0, 12)), np.ones((12, 1)), np.full((1, 12), 0.4),
              0.0)
    m = _quiet(lti.loop_margins, L)
    assert m.method == "float" and m.status == "unvalidated"
    assert {f.get("reason") for f in m.flags} >= {"exact_budget"}
    # outside the fallback, n <= 20 still gets the proven (exact) error
    monkeypatch.setattr(fr, "_exact_errors", lambda A, B, C, pts, G: np.zeros(pts.shape))
    _, e = fr.realisation(L).with_error(np.array([1.0]))
    assert e[0] == 0.0
    with fr.estimates_only():
        _, e = fr.realisation(L).with_error(np.array([1.0]))
    assert e[0] > 0.0


def test_stability_fallback_is_flagged(monkeypatch):
    monkeypatch.setattr(ex, "EXACT_TIME_BUDGET", 0.0)
    fr._SS_CACHE.clear()
    stable, flag = fr.closed_loop_stability(fr.realisation(2.0 / (s + 1) ** 3))
    assert stable is True
    assert flag["code"] == "unverified" and flag["kind"] == "stability"
    assert flag["reason"] == "exact_budget"
    stable, flag = fr.closed_loop_stability(fr.realisation(9.0 / (s + 1) ** 3))
    assert stable is False and flag["reason"] == "exact_budget"  # 9 > 8: unstable
    m = _quiet(lti.loop_margins, 2.0 / (s + 1) ** 3)
    assert any(f.get("kind") == "stability" for f in m.flags)
    assert any(f.get("kind") == "stability" for f in m.disk.flags)


def test_forced_fallback_on_a_hard_n20_loop_is_fast(monkeypatch):
    # entries 2^+-300 (the verifier's _dense_spread family): the exact error evaluation took
    # minutes; the estimate-only float path takes well under a second
    from _timing import BATCHED_SOLVES_REFERENCE_S, batched_complex_solves, slowdown

    rng = np.random.default_rng(3)
    n, e = 20, 300
    A = rng.normal(size=(n, n)) * 2.0 ** rng.integers(-e, e + 1, (n, n))
    B = rng.normal(size=(n, 1)) * 2.0 ** rng.integers(-e, e + 1, (n, 1))
    C = rng.normal(size=(1, n)) * 2.0 ** rng.integers(-e, e + 1, (1, n))
    monkeypatch.setattr(ex, "EXACT_TIME_BUDGET", 0.0)
    exact_errors: list[int] = []
    orig = fr._exact_errors

    def spy(*args, **kwargs):
        exact_errors.append(1)
        return orig(*args, **kwargs)

    monkeypatch.setattr(fr, "_exact_errors", spy)  # n = 20 = EXACT_MAX_STATES: reachable
    # Timing sanity bound: 10 s on the reference host (where this takes 0.5 s), scaled by this
    # host's measured speed at the batched complex solves that are most of the work
    # (tests/_timing.py). On Windows arm64 (Cobalt 100) NumPy's OpenBLAS runs them about 14x
    # slower than on x64 (probe: 400 batched solves 3.7 s against 0.26 s on EPYC 7763) and
    # they were 87 % of this test's 6.7-11 s there.
    limit = 10.0 * slowdown(batched_complex_solves, BATCHED_SOLVES_REFERENCE_S)
    fr._SS_CACHE.clear()
    t0 = time.perf_counter()
    m = _quiet(lti.loop_margins, ct.ss(A, B, C, 0.0))
    elapsed = time.perf_counter() - t0
    assert m.method == "float" and m.status == "unvalidated"
    # The property (R5-D5): the fallback evaluated no error in exact rational arithmetic.
    assert exact_errors == []
    assert elapsed < limit, f"{elapsed:.1f} s, limit {limit:.1f} s"


# ------------------------------------------------------------------------------------------
# R5-D6: the root finder never raises
# ------------------------------------------------------------------------------------------
def test_brent_falls_back_to_bit_bisection(monkeypatch):
    def broken(*_a, **_k):
        raise RuntimeError("Failed to converge after 200 iterations")

    monkeypatch.setattr(fr.sopt, "brentq", broken)
    calls = []

    def f(x):
        calls.append(x)
        return x * x - 2.0

    x = fr._brent(f, 1.0, 2.0)
    assert x * x - 2.0 <= 0.0 < _next_up(x) ** 2 - 2.0  # adjacent floats bracket sqrt 2
    assert len(calls) <= 65
    # from 0 to a huge value: still at most 64 halvings of the bit pattern
    calls.clear()
    x = fr._brent(lambda v: (calls.append(v), v - 1e300)[1], 0.0, DBL_MAX)
    assert x <= 1e300 < _next_up(x) and len(calls) <= 65
    # no sign change, NaN values: returns a point, never raises
    assert 0.0 <= fr._brent(lambda v: 1.0, 0.0, 1.0) <= 1.0
    assert 0.0 <= fr._brent(lambda v: math.nan, 0.0, 1.0) <= 1.0


# ------------------------------------------------------------------------------------------
# R5-D4 / R5-D1: no raise from a valid loop after a fallback
# ------------------------------------------------------------------------------------------
def test_overflowing_realisation_keeps_exact_path_and_flags_fallback(monkeypatch):
    L = ct.tf([1e300], [1e-300, 1])
    r = fr.realisation(L)
    assert not r.finite and r.tf is not None
    m = _quiet(lti.loop_margins, L)
    assert m.method == "exact" and m.omega_gc == DBL_MAX
    assert lti.disk_margin(L).method == "exact"
    monkeypatch.setattr(ex, "EXACT_TIME_BUDGET", 0.0)
    m = _quiet(lti.loop_margins, L)  # float path cannot use the matrices: flagged, no raise
    assert m.status == "unvalidated" and m.method == "float"
    codes = {f["code"] for f in m.flags}
    assert "crossing_unresolved" in codes and "unverified" in codes
    dm = _quiet(lti.disk_margin, L)
    assert dm.status == "unvalidated" and dm.method == "float"
    with pytest.raises(ValueError, match="overflows"):
        _quiet(lti.peak_gain, L)


def test_disk_margin_peak_failure_is_a_flag(monkeypatch):
    monkeypatch.setattr(ex, "EXACT_TIME_BUDGET", 0.0)

    def fail(*_a, **_k):
        raise np.linalg.LinAlgError("forced")

    monkeypatch.setattr(fr, "_float_hinf_norm", fail)
    dm = _quiet(lti.disk_margin, 2.0 / (s + 1) ** 3)
    assert dm.alpha == 0.0 and dm.status == "unvalidated"
    assert "peak_failed" in {f["code"] for f in dm.flags}


# ------------------------------------------------------------------------------------------
# R5-D2: an unproven peak_gain is signalled
# ------------------------------------------------------------------------------------------
def test_peak_gain_warns_only_when_not_exact(monkeypatch):
    G = ct.tf([2.0], [1, 2, 2, 1])
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        pk, _ = lti.peak_gain(G)  # exact: no warning
    assert pk == pytest.approx(2.0)
    n = 22
    big = ct.ss(np.diag(-np.linspace(0.5, 3.0, n)), np.ones((n, 1)), np.full((1, n), 0.05), 0)
    with pytest.warns(fr.NumericalConditioningWarning, match="more than 20 states"):
        lti.peak_gain(big)
    monkeypatch.setattr(ex, "EXACT_TIME_BUDGET", 0.0)
    fr._SS_CACHE.clear()
    with pytest.warns(fr.NumericalConditioningWarning, match="exact path stopped"):
        lti.peak_gain(G)


# ------------------------------------------------------------------------------------------
# R5-D3: geometric midpoint across binades
# ------------------------------------------------------------------------------------------
def test_between_uses_geometric_midpoint_across_binades():
    r0, r1 = ex.Root(Fr(1), Fr(0), None), ex.Root(Fr(2) ** 2000, Fr(0), None)
    x = ex._between(r0, r1)
    assert Fr(1) < x < Fr(2) ** 2000
    assert abs(math.log2(x.numerator) - math.log2(x.denominator) - 1000) < 1
    # within a binade: the arithmetic midpoint, as before
    r0, r1 = ex.Root(Fr(3), Fr(0), None), ex.Root(Fr(5), Fr(0), None)
    assert ex._between(r0, r1) == 4


# ------------------------------------------------------------------------------------------
# N3: GM above DBL_MAX is DBL_MAX; inf means "no phase crossing"
# ------------------------------------------------------------------------------------------
def test_gain_margin_above_dbl_max_is_dbl_max_not_inf():
    m = _quiet(lti.loop_margins, ct.tf([1e-310], [1, 3, 3, 1]))  # GM = 8e310
    assert m.gain_margin == DBL_MAX and math.isfinite(m.gain_margin_db)
    assert m.gain_margin_bounds == (DBL_MAX, math.inf)
    m = _quiet(lti.loop_margins, 0.5 / (s + 1))  # no phase crossing at all
    assert m.gain_margin == math.inf and math.isnan(m.omega_pc)
