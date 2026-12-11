"""Round-6 re-check of the exact margin path (report §20). Written by the round-6 verifier.

Every reference value comes from the independent oracle ``control_r5_oracle`` (standard
library only; it does not import ``aeroforge.control.exact``) or from an analytic derivation
shown in the test. The module's own exact path is never the reference.

Tolerances (fixed in §20.1 before any check was run):
* ``_bisect_bits``: the result and the next binary64 above it straddle the sign change
  (adjacent floats), at most 65 evaluations, never a value outside the bracket;
* forced stops: no exception from ``loop_margins`` / ``crossovers`` / ``disk_margin`` /
  ``frequency.crossings`` / ``closed_loop_stability``; a result that is not exact carries an
  error-severity flag; a result still marked exact equals the unforced one exactly;
* crossings, margins and peaks against the oracle: as in round 5 (``control_r5_families``),
  exact rational comparisons.

Open defects are strict xfails with a minimal reproducer (R6-D1, R6-D2, R6-D3).
"""

from __future__ import annotations

import math
import random
import struct
import sys
import time
import warnings
from fractions import Fraction as Fr

import control as ct
import control_r5_families as F
import control_r5_oracle as O
import numpy as np
import pytest

from aeroforge.control import exact as ex
from aeroforge.control import frequency as fr
from aeroforge.control import lti

DBL_MAX = sys.float_info.max


def _quiet(f, *a, **k):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return f(*a, **k)


def _clear():
    fr._SS_CACHE.clear()
    fr._TF_CACHE.clear()


def _bits(x: float) -> int:
    return struct.unpack("<q", struct.pack("<d", x))[0]


def _float(i: int) -> float:
    return struct.unpack("<d", struct.pack("<q", i))[0]


# ------------------------------------------------------------------------------------------
# R5-D6: bisection on binary64 bit patterns
# ------------------------------------------------------------------------------------------
class _Step:
    """``-1`` at or below ``r``, ``+1`` above (or the reverse); counts evaluations."""

    def __init__(self, r: float, flip: bool) -> None:
        self.r, self.flip, self.calls = r, flip, 0

    def __call__(self, x: float) -> float:
        self.calls += 1
        v = 1.0 if x > self.r else -1.0
        return -v if self.flip else v


def test_bisect_bits_returns_adjacent_floats_around_the_sign_change():
    rng = random.Random(7_400_000)
    n = 0
    for _ in range(2000):
        kind = rng.randint(0, 4)
        e1, e2 = rng.randint(-1074, 1023), rng.randint(-1074, 1023)
        if kind == 0:
            a, b = 0.0, min(rng.random() * 2.0**e1, DBL_MAX)
        elif kind == 1:
            a, b = sorted(
                (min(rng.random() * 2.0**e1, DBL_MAX), min(rng.random() * 2.0**e2, DBL_MAX))
            )
        elif kind == 2:  # subnormal brackets
            a, b = sorted((rng.randint(0, 2**40) * 5e-324, rng.randint(0, 2**40) * 5e-324))
        elif kind == 3:
            a, b = 0.0, DBL_MAX
        else:  # a few floats apart
            a = min(rng.random() * 2.0**e1, DBL_MAX / 2)
            b = a
            for _ in range(rng.randint(1, 4)):
                b = math.nextafter(b, math.inf)
        if not a < b:
            continue
        r = _float(rng.randint(_bits(a), _bits(b) - 1))
        f = _Step(r, rng.random() < 0.5)
        x = fr._bisect_bits(f, a, b)
        assert f.calls <= 65
        sa = f(a) > 0
        assert a <= x < b
        assert (f(x) > 0) == sa and (f(math.nextafter(x, math.inf)) > 0) != sa
        n += 1
    assert n > 1500


@pytest.mark.parametrize("a, b", [(-0.0, 2.0), (2.0, 0.5), (0.0, math.inf), (-1.0, 2.0)])
def test_bisect_bits_outside_its_domain_stays_in_the_bracket(a, b):
    for x in (fr._bisect_bits(_Step(1.0, False), a, b), fr._brent(_Step(1.0, False), a, b)):
        assert not math.isnan(x) and min(a, b) <= x <= max(a, b)


# ------------------------------------------------------------------------------------------
# G5: forced stops at every kind of budget check never leak, flag every fallback, and leave
# exact results unchanged
# ------------------------------------------------------------------------------------------
class _Stop:
    """Budget check that stops at the k-th check inside a budget and at every later one."""

    def __init__(self, k: int | None) -> None:
        self.k, self.n = k, 0

    def __call__(self) -> None:
        if ex._DEADLINE.get() is None:
            return
        self.n += 1
        if self.k is not None and self.n > self.k:
            raise ex.ExactBudgetExceeded("injected stop")


def _canon(v):
    if isinstance(v, float):
        return "nan" if math.isnan(v) else v
    if isinstance(v, np.ndarray):
        return _canon(v.tolist())
    if isinstance(v, (list, tuple)):
        return [_canon(x) for x in v]
    if isinstance(v, dict):
        return {k: _canon(x) for k, x in sorted(v.items()) if k != "message"}
    if isinstance(v, complex):
        return [_canon(v.real), _canon(v.imag)]
    if hasattr(v, "__dataclass_fields__"):
        return {k: _canon(getattr(v, k)) for k in v.__dataclass_fields__}
    return v


_FALLBACK = {"unverified", "crossing_unresolved", "peak_failed", "stability_unresolved"}


def _call(name, L):
    _clear()
    if name == "loop_margins":
        m = _quiet(lti.loop_margins, L)
        ok = m.method == "exact" and not any(
            f["code"] in _FALLBACK for f in (*m.flags, *m.disk.flags)
        )
        return m, ok, m.status
    if name == "crossovers":
        c = _quiet(lti.crossovers, L)
        st = "unvalidated" if any(f["severity"] == "error" for f in c.flags) else "ok"
        return c, c.method == "exact", st
    if name == "disk_margin":
        d = _quiet(lti.disk_margin, L)
        ok = d.method == "exact" and not any(f["code"] in _FALLBACK for f in d.flags)
        return d, ok, d.status
    if name == "crossings":
        c = fr.crossings(fr.realisation(L))
        st = "unvalidated" if any(f["severity"] == "error" for f in c.flags) else "ok"
        return c, c.method == "exact", st
    s, flag = fr.closed_loop_stability(fr.realisation(L))
    return (s, flag), flag is None, "ok" if flag is None else flag["severity"]


@pytest.mark.parametrize("fam", list(F.FAMILIES))
def test_forced_stops_never_raise_and_flag_every_fallback(fam, monkeypatch):
    L = F.FAMILIES[fam](7_100_000 + list(F.FAMILIES).index(fam) * 1000)[0]
    for name in ("loop_margins", "crossovers", "disk_margin", "crossings", "stability"):
        cnt = _Stop(None)
        monkeypatch.setattr(ex, "_tick", cnt)
        ref, ref_exact, _ = _call(name, L)
        T = cnt.n
        ref_c = _canon(ref)
        for k in sorted({0, 1, T // 3, (2 * T) // 3, max(T - 1, 0)}):
            monkeypatch.setattr(ex, "_tick", _Stop(k))
            res, exact, status = _call(name, L)  # must not raise
            if exact:
                assert not ref_exact or _canon(res) == ref_c, (name, k, T)
            else:
                assert status in ("unvalidated", "error"), (name, k, T)
        monkeypatch.setattr(ex, "_tick", _Stop(None))
        monkeypatch.setattr(ex, "EXACT_MAX_BITS", 8)
        res, exact, status = _call(name, L)
        assert exact or status in ("unvalidated", "error")
        monkeypatch.setattr(ex, "EXACT_MAX_BITS", 60_000)


def _dense(e, seed=1, n=20):
    rng = np.random.default_rng(seed)
    A = rng.normal(size=(n, n)) * 2.0 ** rng.integers(-e, e + 1, (n, n))
    B = rng.normal(size=(n, 1)) * 2.0 ** rng.integers(-e, e + 1, (n, 1))
    C = rng.normal(size=(1, n)) * 2.0 ** rng.integers(-e, e + 1, (1, n))
    return ct.ss(A, B, C, 0.0)


def test_deadline_in_the_middle_of_the_exact_work_costs_at_most_one_second(monkeypatch):
    # §20.3: this loop needs 7-9 s of exact work (measured); a 0.5 s budget expires in the
    # middle of Berkowitz / root isolation. Claimed bound: budget + 1 s. CPU time is used
    # because it is not inflated by other processes on the host.
    monkeypatch.setattr(ex, "EXACT_TIME_BUDGET", 0.5)
    L = _dense(600, 1)
    _clear()
    c0 = time.process_time()
    m = _quiet(lti.loop_margins, L)
    cpu = time.process_time() - c0
    assert cpu <= 0.5 + 1.0
    assert m.status == "unvalidated"
    assert any(f["code"] == "unverified" and f["reason"] == "exact_budget" for f in m.flags)


# ------------------------------------------------------------------------------------------
# R5-D4, R5-D1, R5-D3 and the DBL_MAX convention (N2/N3) on new cases
# ------------------------------------------------------------------------------------------
@pytest.mark.parametrize("delta", [1e-8, 1e-12, 1e-14])
def test_disk_margin_near_the_boundary_never_raises_after_fallback(delta, monkeypatch):
    monkeypatch.setattr(ex, "EXACT_TIME_BUDGET", 0.0)
    cases = []
    den = np.poly([1.0, 0.5 + 0.5j, 0.5 - 0.5j])
    num = np.polysub(
        np.poly([1 - delta, (1 - delta) * (0.6 + 0.8j), (1 - delta) * (0.6 - 0.8j)]), den
    )
    cases.append(ct.tf(np.real(np.trim_zeros(num, "f")), np.real(den), 0.05))
    den = np.poly([0.0, 1j, -1j])
    num = np.polysub(np.poly([-delta, -delta + 1j, -delta - 1j]), den)
    cases.append(ct.tf(np.real(np.trim_zeros(num, "f")), np.real(den)))
    for L in cases:
        num_o, den_o = F.oracle_tf(L)
        assert O.stable(O.padd(num_o, den_o), F.dt_of(L))  # closed loop strictly stable
        _clear()
        dm = _quiet(lti.disk_margin, L)
        assert dm.status == "unvalidated" and dm.method == "float"


@pytest.mark.parametrize(
    "num, den, dt",
    [
        ([1e200], [1e-200, 1], None),
        ([1e300, 1e300], [1e-300, 1, 1], None),
        ([3.0], [5e-324, 1, 2, 1], None),
        ([1e300], [1e-300, 0.5], 0.1),
        ([1, 1e300], [1e-300, 1, 1, 1, 0.5], None),
    ],
)
def test_overflowing_realisations_keep_the_exact_path(num, den, dt, monkeypatch):
    L = ct.tf(num, den, dt) if dt else ct.tf(num, den)
    _clear()
    assert not fr.realisation(L).finite
    res = F.compare(L, lti, fr)
    assert res["method"] == "exact" and res["issues"] == []
    monkeypatch.setattr(ex, "EXACT_TIME_BUDGET", 0.0)
    for fn in (lti.loop_margins, lti.crossovers, lti.disk_margin):
        _clear()
        _quiet(fn, L)  # must not raise


def _wide2(k: int):
    rng = np.random.default_rng(7_300_000 + k)
    n = int(rng.integers(2, 4))
    dt = float(rng.choice((0.01, 0.1))) if rng.random() < 0.4 else None
    A = rng.normal(size=(n, n)) * 0.3 - (0.0 if dt else 1.0) * np.eye(n)
    if dt:
        A /= max(1.0, 1.5 * np.max(np.abs(np.linalg.eigvals(A))))
    A[0, 1] = 2.0 ** int(rng.integers(300, 1021)) * rng.uniform(1, 1.9)
    A[1, 0] = 2.0 ** -int(rng.integers(300, 1060)) * rng.choice((-1, 1))
    return ct.ss(A, rng.normal(size=(n, 1)), rng.normal(size=(1, n)), 0.0, dt or 0)


@pytest.mark.parametrize(
    "loop",
    [
        ("balance_edge", 6_110_180),
        ("balance_edge", 6_110_093),
        ("wide2", 3),
        ("wide2", 11),
        ("wide2", 40),
    ],
)
def test_wide_level_sets_converge_exactly(loop):
    L = F.balance_edge(loop[1])[0] if loop[0] == "balance_edge" else _wide2(loop[1])
    _clear()
    res = F.compare(L, lti, fr)
    assert res["issues"] == []


def test_dbl_max_convention_for_phase_crossovers_and_peaks():
    # D(jw) = 1 - w^2 + j w (1e300 - 5e-324 w^2): Im D = 0 at w^2 = 1e300/5e-324 ~ 2e623, so
    # the phase crossover is at w ~ 4.5e311 > DBL_MAX, with L = 1e300/(1 - w^2) < 0 there.
    m = _quiet(lti.loop_margins, ct.tf([1e300], [5e-324, 1.0, 1e300, 1.0]))
    assert m.omega_pc == DBL_MAX
    cr = _quiet(lti.crossovers, ct.tf([1e300], [5e-324, 1.0, 1e300, 1.0]))
    assert cr.omega_pc_bounds.tolist() == [[DBL_MAX, math.inf]]
    # L = (-s^2 - 2^-1052 s)/(2 s^2 + 2^-1051 s + 1): 1 + L = (s^2 + 2^-1052 s + 1)/den, so
    # |S(j1)| = |den(j1)| / 2^-1052 = 2^1052 > DBL_MAX (|den(j1)| = |-1 + 2^-1051 j| ~ 1).
    a = 2.0**-1051
    m = _quiet(lti.loop_margins, ct.tf([-1.0, -a / 2, 0.0], [2.0, a, 1.0]))
    assert m.ms == DBL_MAX and m.ms_upper == math.inf
    assert m.mt == DBL_MAX and m.mt_upper == math.inf
    # |G(j1)| = 1/2^-1060 for G = 1/(s^2 + 2^-1060 s + 1)
    v, _w = _quiet(lti.peak_gain, ct.tf([1.0], [1.0, 2.0**-1060, 1.0]))
    assert v == DBL_MAX


def test_regression_fuzz_subset():
    # two loops per round-5 family, seeds 7 000 000+ (the full 455-loop run is in §20.3)
    for fi, fam in enumerate(F.FAMILIES):
        for k in range(2):
            L = F.FAMILIES[fam](7_000_000 + fi * 10_000 + k)[0]
            _clear()
            res = F.compare(L, lti, fr)
            assert res["issues"] == [], (fam, k, res["issues"])


# ------------------------------------------------------------------------------------------
# open defects (strict xfails, minimal reproducers)
# ------------------------------------------------------------------------------------------
@pytest.mark.xfail(
    strict=True,
    reason=(
        "defect R6-D1 (medium, pre-existing since 33bdead): exact.Root.refine stops silently "
        "after 4000 bisections. The isolating interval of the gain-crossing root of "
        "1e300/(5e-324 s^2 + 1e300 s + 1) is (2^-k1, 2^k2) with k2 ~ 4140 (Cauchy bound), so the "
        "bracket stays [0.5, 3.3e21] rad/s; omega_gc is reported as its midpoint 2.36e21 (true 1) "
        "and the delay margin as 6.7e-22 s (true pi/2), with method 'exact', no flag, status ok"
    ),
)
def test_r6_d1_exact_crossing_bracket_is_refined_or_flagged():
    L = ct.tf([1e300], [5e-324, 1e300, 1.0])
    # |D(jw)|^2 = (1 - 5e-324 w^2)^2 + 1e600 w^2 = 1e600 at w^2 = 1 - O(1e-600): w_gc = 1;
    # arg L = -atan2(1e300 w, 1 - 5e-324 w^2) = -90 deg + O(1e-300): PM = 90 deg, so the
    # delay margin is (pi/2)/1 = pi/2 s. The oracle confirms the crossing.
    num, den = F.oracle_tf(L)
    (g,) = O.crossings(num, den, None)["gain"]
    assert g["w"][0] <= 1 <= g["w"][1] + Fr(1, 10**12)
    m = _quiet(lti.loop_margins, L)
    assert m.status == "unvalidated" or (
        abs(m.omega_gc - 1.0) <= 1e-12 and abs(m.delay_margin - math.pi / 2) <= 1e-9
    )


@pytest.mark.xfail(
    strict=True,
    raises=ZeroDivisionError,
    reason=(
        "defect R6-D2 (low): after a budget fallback lti.peak_gain (and frequency.hinf_norm) "
        "raise ZeroDivisionError on the valid, stable loop 2/(1e-300 s + 1) (exact peak 2 at "
        "w = 0): _float_hinf_norm divides by sqrt(lev) with lev = 0. Their docstrings promise "
        "only ValueError (LinAlgError is a ValueError subclass) / LinAlgError; loop_margins and "
        "disk_margin turn the same failure into peak_failed"
    ),
)
def test_r6_d2_peak_gain_fallback_raises_only_documented_errors(monkeypatch):
    L = ct.tf([2.0], [1e-300, 1.0])
    # |L(jw)| = 2/|1 + 1e-300 jw| is largest at w = 0: the exact peak is 2
    _clear()
    assert _quiet(lti.peak_gain, L)[0] == 2.0
    monkeypatch.setattr(ex, "EXACT_TIME_BUDGET", 0.0)
    _clear()
    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")
        try:
            lti.peak_gain(L)
        except ValueError:
            return  # documented
    assert any(issubclass(x.category, fr.NumericalConditioningWarning) for x in w)


def _true_hidden(seed: int, k: int, n: int = 20) -> ct.StateSpace:
    """Entries N(0, 1) 2^U[-1074, 1023]; the last k states are uncontrollable (A21 = 0,
    B2 = 0), so num and den share a degree-k factor and from_polys runs the integer gcd."""
    rng = np.random.default_rng(seed)
    A = rng.normal(size=(n, n)) * 2.0 ** rng.integers(-1074, 1024, (n, n))
    B = rng.normal(size=(n, 1)) * 2.0 ** rng.integers(-1074, 1024, (n, 1))
    C = rng.normal(size=(1, n)) * 2.0 ** rng.integers(-1074, 1024, (1, n))
    A[n - k :, : n - k] = 0.0
    B[n - k :, 0] = 0.0
    return ct.ss(A, B, C, 0.0)


class _LongStep(Exception):
    pass


@pytest.mark.xfail(
    strict=True,
    reason=(
        "defect R6-D3 (low): the documented bound 'EXACT_TIME_BUDGET + 1 s per call for n <= 20' "
        "does not hold. exact._gcd calls _prim (math.gcd of the pseudo-remainder's coefficients, "
        "up to 1.16 million bits, quadratic) with no budget check: one step takes 2.1-2.7 s CPU. "
        "Measured (§20.3): loop_margins with the real 20 s budget returns after 21.8-22.7 s on "
        "9 of 18 such n = 20 loops (worst 22.66 s wall, 22.61 s CPU, host load 7.5)"
    ),
)
def test_r6_d3_no_single_exact_step_exceeds_one_second(monkeypatch):
    # The claim is that every exact step reaches a budget check within (well under) 1 s, so
    # that a call ends within budget + 1 s. Measure the CPU time between consecutive checks
    # while the exact transfer function of this loop is formed (stop at the first long gap).
    r = fr.realisation(_true_hidden(2, 4))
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
    except _LongStep:
        pass
    assert state["worst"] <= 1.0, f"{state['worst']:.2f} s of CPU between two budget checks"
