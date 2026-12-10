"""Round-5 re-check of the exact margin path (report §18). Written by the round-5 verifier.

Every reference value comes from the independent oracle ``control_r5_oracle`` (standard
library only; Faddeev-LeVerrier transfer function, Sturm sequences, discrete boundary in
``c = cos(theta)``, exact rational interval enclosures, Cauchy-index / Schur-Cohn stability)
or from an analytic derivation shown in the test. ``aeroforge.control.exact`` is never used as
a reference.

Tolerances (fixed in §18.1 before any check was run):
* crossings: counts equal; every module bracket contains the oracle's enclosure of the root;
  every GM / PM enclosure contains the oracle's enclosure (exact rational comparisons; the
  module's own 1e-12 deg PM widening is the only slack);
* peaks: ``value <= sup <= upper`` against the oracle's enclosure of ``sup``, and
  ``(upper - sup)/sup``, ``(sup - value)/sup <= 3e-10`` (``rtol = 1e-10``);
* directed rounding: exact rational comparisons.

Open defects are strict xfails with a minimal reproducer (R5-D1 ... R5-D6).
"""

from __future__ import annotations

import math
import random
import sys
import warnings
from fractions import Fraction as Fr

import control as ct
import control_r5_families as F
import control_r5_oracle as O
import numpy as np
import pytest
from aeroforge.control import analysis, autopilot, lti, robustness
from aeroforge.control import exact as ex
from aeroforge.control import frequency as fr
from aeroforge.control.lti import LinearModel

DBL_MAX = sys.float_info.max


def _quiet(f, *a, **k):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return f(*a, **k)


# ------------------------------------------------------------------------------------------
# oracle self-checks (analytic references)
# ------------------------------------------------------------------------------------------
def test_oracle_analytic_crossings():
    # 2/(s+1): |L| = 1 at w = sqrt(3); PM = 180 - atan(sqrt 3) = 120 deg
    c = O.crossings([2], [1, 1], None)
    (g,) = c["gain"]
    assert g["w"][0] ** 2 <= 3 <= g["w"][1] ** 2
    assert g["margin"][0] <= 120 <= g["margin"][1] and g["margin"][1] - g["margin"][0] < 1e-40
    # 4/(s+1)^3: L(j sqrt 3) = 4/(1 + j sqrt 3)^3 = 4/(-8) = -1/2, so GM = 2
    c = O.crossings([4], [1, 3, 3, 1], None)
    (p,) = c["phase"]
    assert p["margin"][0] <= 2 <= p["margin"][1] and p["w"][0] ** 2 <= 3 <= p["w"][1] ** 2
    # discrete 0.5/(z - 0.5)... L(-1) = -1/3: Nyquist end-point crossing with GM 3
    c = O.crossings([1], [-1, 2], 0.1)
    assert [q["margin"] for q in c["phase"]] == [(Fr(3), Fr(3))]
    # all-pass (1 - s)/(1 + s): |L| = 1 identically; 1/s^2: L real everywhere
    assert O.crossings([1, -1], [1, 1], None)["identically_one"]
    assert O.crossings([1], [0, 0, 1], None)["identically_real"]


def test_oracle_analytic_peaks_and_stability():
    # S of 0.2/(z^2 - 1) is (z^2 - 1)/(z^2 - 0.8); its peak is at z = +-1j: 2/1.8 = 10/9
    lo, hi = O.sup_ratio([-5, 0, 5], [-4, 0, 5], 0.1)
    assert lo <= Fr(10, 9) <= hi and hi - lo < Fr(1, 10 ** 40)
    # 1/(s^2 + 2 z w s + w^2) with z = 0.1, w = 1: peak 1/(2 z sqrt(1 - z^2))
    lo, hi = O.sup_ratio([100], [100, 20, 100], None)
    ref = 1 / (2 * 0.1 * math.sqrt(1 - 0.01))
    assert abs(float(lo) - ref) < 1e-14 and abs(float(hi) - ref) < 1e-14
    assert O.hurwitz([6, 11, 6, 1]) and not O.hurwitz([-6, 11, -6, 1]) and not O.hurwitz([1, 0, 1])
    assert O.schur([1, 0, 4]) and not O.schur([4, 0, 1]) and not O.schur([-1, 0, 1])


def test_oracle_transcendentals():
    pl, ph = O.pi_bounds()
    assert pl <= Fr(math.pi) + Fr(1, 2 ** 51) and ph >= Fr(math.pi) - Fr(1, 2 ** 51)
    assert 0 < ph - pl < Fr(1, 2 ** 160)
    a, b = O.atan_bounds(Fr(1), Fr(1))
    assert 4 * a <= ph and 4 * b >= pl  # atan(1) = pi/4


# ------------------------------------------------------------------------------------------
# gate-sized fuzz subset (the full fuzz is reported in §18)
# ------------------------------------------------------------------------------------------
SUBSET = [("tustin_pid", s) for s in (6100011, 6100050, 6100066, 6100099, 6100112, 6100120,
                                      6100248, 6100001, 6100002, 6100005)] + \
    [("cont_pid", 6101000 + k) for k in range(3)] + \
    [(f, 6100000 + 1000 * i + k) for i, f in enumerate(F.FAMILIES) if f not in
     ("tustin_pid", "cont_pid", "high_order", "spread") for k in range(2)] + \
    [("balance_edge", s) for s in (6110000, 6110001, 6110002, 6110003)]


@pytest.mark.parametrize("family,seed", SUBSET, ids=[f"{f}-{s}" for f, s in SUBSET])
def test_module_matches_oracle(family, seed):
    L, _ = F.FAMILIES[family](seed)
    res = F.compare(L, lti, fr)
    issues = [i for i in res["issues"] if not i.startswith("fallback:")]
    assert issues == []


# ------------------------------------------------------------------------------------------
# R4-D4: directed rounding and values above DBL_MAX
# ------------------------------------------------------------------------------------------
def _rationals(k=400):
    rnd = random.Random(6400001)
    out = [Fr(DBL_MAX), Fr(DBL_MAX) + Fr(2) ** 970, Fr(DBL_MAX) + Fr(2) ** 970 - 1,
           Fr(DBL_MAX) * 2, Fr(5e-324) / 2, Fr(5e-324) * Fr(3, 2), Fr(0), Fr(10) ** 400]
    for _ in range(k):
        q = Fr(rnd.getrandbits(80) | 1, rnd.getrandbits(60) | 1) * Fr(2) ** rnd.randint(-1100, 1100)
        out.append(q if rnd.random() < 0.8 else -q)
    return out


def test_r4_d4_directed_rounding_property():
    up = lambda x: math.nextafter(x, math.inf)  # noqa: E731
    for q in _rationals():
        d, u = ex.f_down(q), ex.f_up(q)
        if q > Fr(DBL_MAX):
            assert d == DBL_MAX and u == math.inf
        elif q < -Fr(DBL_MAX):
            assert d == -math.inf and u == -DBL_MAX
        else:
            assert Fr(d) <= q and (d == DBL_MAX or Fr(up(d)) > q)
            assert Fr(u) >= q and Fr(math.nextafter(u, -math.inf)) < q
        if q > 0:
            sd, su = ex.sqrt_down(q), ex.sqrt_up(q)
            assert Fr(sd) ** 2 <= q and (sd == DBL_MAX or Fr(up(sd)) ** 2 > q)
            assert (su == math.inf and Fr(DBL_MAX) ** 2 < q) or Fr(su) ** 2 >= q


def test_r4_d4_margin_and_peak_above_dbl_max():
    # GM = 8e310 (L(j sqrt 3) = -1e-310/8): reported inf with enclosure [DBL_MAX, inf]
    L = ct.tf([1e-310], [1, 3, 3, 1])
    m = _quiet(lti.loop_margins, L)
    num, den = F.oracle_tf(L)
    (p,) = O.crossings(num, den, None)["phase"]
    assert p["margin"][0] > Fr(DBL_MAX)
    assert m.gain_margin_bounds == (DBL_MAX, math.inf)
    # Ms of 1/(s^2 + 1e-320 s) is about 1e320: value DBL_MAX, upper inf
    L = ct.tf([1.0], [1, 1e-320, 0])
    m = _quiet(lti.loop_margins, L)
    num, den = F.oracle_tf(L)
    lo, _ = O.sup_ratio(den, O.padd(num, den), None)
    assert lo > Fr(DBL_MAX) and m.ms == DBL_MAX and m.ms_upper == math.inf
    # gain crossover near 1e600 rad/s (state space, finite entries): bracket [DBL_MAX, inf]
    L = ct.ss([[-1e300]], [[1e300]], [[1e300]], [[0.0]])
    cr = _quiet(lti.crossovers, L)
    num, den = F.oracle_tf(L)
    (g,) = O.crossings(num, den, None)["gain"]
    assert g["w"][0] > Fr(DBL_MAX)
    assert cr.method == "exact" and tuple(cr.omega_gc_bounds[0]) == (DBL_MAX, math.inf)


# ------------------------------------------------------------------------------------------
# R4-D2: every user-facing result above 20 states carries its flag
# ------------------------------------------------------------------------------------------
def _augmented(k=1.0, nlag=18):
    from control_models import longitudinal

    nom = longitudinal()
    n0 = nom.A.shape[0]
    n = n0 + nlag
    A = np.zeros((n, n))
    A[:n0, :n0] = nom.A
    B = np.zeros((n, nom.B.shape[1]))
    B[:n0, 1] = nom.B[:, 1]
    a = 40.0 * k
    for i in range(nlag):  # the elevator acts through an 18-state lag chain
        A[n0 + i, n0 + i] = -a
        if i:
            A[n0 + i, n0 + i - 1] = a
    B[n0, 0] = a
    A[:n0, n - 1] = nom.B[:, 0]
    names = [*nom.states, *(f"lag{i}" for i in range(nlag))]
    return LinearModel.from_arrays(A, B, states=names, inputs=list(nom.inputs), name="aug"), nom


def test_r4_d2_order_above_20_flags_reach_analyse_and_monte_carlo():
    plant, nom = _augmented()
    spec = autopilot.altitude_hold(nom).spec
    an = _quiet(analysis.analyse, plant, spec)
    for m in an.margins.values():
        assert m.method == "float" and m.disk.method == "float"
        assert m.status == m.disk.status == "unvalidated"
        assert any(f["reason"] == "order_above_20" for f in m.disk.flags)
    res = _quiet(robustness.monte_carlo, lambda q: _augmented(q["k"])[0], spec,
                 {"k": robustness.Uniform(0.8, 1.2)}, n=3, seed=7)
    per = [len(_quiet(analysis.analyse, _augmented(float(k))[0], spec).flags)
           for k in res.params["k"]]
    assert len(res.flags) == sum(per)
    assert {f["sample"] for f in res.flags if f.get("reason") == "order_above_20"} == {0, 1, 2}
    assert res.status == "unvalidated" and list(res.sample_status) == ["unvalidated"] * 3


@pytest.mark.parametrize("n", [21, 22, 24])
def test_r4_d2_disk_margin_above_20(n):
    L = ct.ss(np.diag(-np.linspace(0.5, 3.0, n)), np.ones((n, 1)), np.full((1, n), 0.05), 0.0)
    dm = _quiet(lti.disk_margin, L)
    assert dm.method == "float" and dm.status == "unvalidated"
    assert [f["reason"] for f in dm.flags] == ["order_above_20"]


# ------------------------------------------------------------------------------------------
# R4-D3: forced budgets never raise and always flag
# ------------------------------------------------------------------------------------------
@pytest.mark.parametrize("guard", ["time", "bits"])
def test_r4_d3_forced_budget_flags_every_result(monkeypatch, guard):
    if guard == "time":
        monkeypatch.setattr(ex, "EXACT_TIME_BUDGET", 0.0)
    else:
        monkeypatch.setattr(ex, "EXACT_MAX_BITS", 8)
    for fam, seed in SUBSET[:6]:
        L, _ = F.FAMILIES[fam](seed)
        fr._SS_CACHE.clear()
        m = _quiet(lti.loop_margins, L)
        reasons = {f.get("reason") for f in m.flags}
        assert m.status == "unvalidated" and m.method == "float"
        assert "exact_budget" in reasons


# ------------------------------------------------------------------------------------------
# open defects (strict xfails, minimal reproducers)
# ------------------------------------------------------------------------------------------
@pytest.mark.xfail(strict=True, reason=(
    "defect R5-D1 (low, pre-existing): a transfer function with finite binary64 coefficients "
    "whose float state-space realisation overflows (1e300/(1e-300 s + 1): ct.ss makes it "
    "monic) raises ValueError('system matrices must be finite') from frequency.realisation, "
    "although the exact path needs only the coefficients; contradicts 'valid loops never "
    "raise' (D-041 amendment)"))
def test_r5_d1_tf_with_overflowing_realisation_does_not_raise():
    L = ct.tf([1e300], [1e-300, 1])
    m = _quiet(lti.loop_margins, L)
    # L = 1e300/(1e-300 s + 1) crosses |L| = 1 near w = 1e600 > DBL_MAX
    assert m.method == "exact"


@pytest.mark.xfail(strict=True, reason=(
    "defect R5-D2 (low): lti.peak_gain returns a bare (value, omega). After the exact path's "
    "budget falls back (new in 0d762a8) or above 20 states, the value is an unproven float "
    "estimate, but nothing says so (no flag, no warning), and the docstring still calls it "
    "'for at most 20 states a proven lower bound'"))
def test_r5_d2_peak_gain_fallback_is_signalled(monkeypatch):
    monkeypatch.setattr(ex, "EXACT_TIME_BUDGET", 0.0)
    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")
        lti.peak_gain(ct.tf([2.0], [1, 2, 2, 1]))
    assert w, "an unproven peak must be signalled"


@pytest.mark.xfail(strict=True, reason=(
    "defect R5-D3 (low): exact_peak's level set of |T| spans x in [10^-0.3, 10^606] on this "
    "2-state loop (entries 1.15e307 and 8.9e-308); _between takes arithmetic midpoints, so "
    "each iteration halves only the upper end and the 200-iteration cap (or 20 s) is hit. "
    "The flagged float fallback then reports Mt = 1.4e-140 against the oracle's 0.00358"))
def test_r5_d3_exact_peak_converges_on_wide_level_sets():
    L, _ = F.balance_edge(6110180)
    m = _quiet(lti.loop_margins, L)
    num, den = F.oracle_tf(L)
    lo, hi = O.sup_ratio(num, O.padd(num, den), None)
    assert not any(f.get("kind") == "peak" for f in m.flags)
    assert Fr(m.mt) <= hi and Fr(m.mt_upper) >= lo


@pytest.mark.xfail(strict=True, reason=(
    "defect R5-D4 (medium): disk_margin has no guard around the float peak search. When "
    "the exact path falls back (budget; here forced) on a closed-loop-stable loop with "
    "closed-loop poles within 1e-8 of z = 1 and z = -1, _float_hinf_norm raises ValueError "
    "('no Cayley centre') out of disk_margin, while loop_margins turns the same error into "
    "the flag peak_failed. Contradicts 'valid loops never raise'"))
def test_r5_d4_disk_margin_never_raises_after_fallback(monkeypatch):
    monkeypatch.setattr(ex, "EXACT_TIME_BUDGET", 0.0)
    den = np.poly([1.0, -1.0, 0.3])
    num = np.polysub(np.poly([1 - 1e-10, -1 + 1e-10, 0.3]), den)
    L = ct.tf(np.trim_zeros(num, "f"), den, 0.1)
    num_o, den_o = F.oracle_tf(L)
    assert O.stable(O.padd(num_o, den_o), 0.1)  # closed loop strictly stable (Schur-Cohn)
    dm = _quiet(lti.disk_margin, L)
    assert dm.status == "unvalidated"


def _dense_spread(e=300, n=20, seed=1):
    rng = np.random.default_rng(seed)
    A = rng.normal(size=(n, n)) * 2.0 ** rng.integers(-e, e + 1, (n, n))
    B = rng.normal(size=(n, 1)) * 2.0 ** rng.integers(-e, e + 1, (n, 1))
    C = rng.normal(size=(1, n)) * 2.0 ** rng.integers(-e, e + 1, (1, n))
    A[:10, 10:] = 0.0
    B[10:, 0] = 0.0
    return ct.ss(A, B, C, 0.0)


@pytest.mark.xfail(strict=True, reason=(
    "defect R5-D5 (medium, new in 0d762a8): after the exact path's budget is exhausted, a "
    "loop of at most 20 states goes to frequency._float_crossings, whose evaluate_with_error "
    "computes the error *exactly* (_exact_errors: an exact rational evaluation per grid "
    "point, > 20 000 points) with no budget. On this n = 20 loop with entries 2^+-300 the "
    "'fallback' alone runs for minutes (measured: > 400 s wall, killed), so the runtime is "
    "not bounded by the 20 s budget plus a cheap float path (§17.3, D-041 amendment)"))
def test_r5_d5_fallback_after_budget_is_bounded(monkeypatch):
    import signal

    monkeypatch.setattr(ex, "EXACT_TIME_BUDGET", 0.0)  # stands for a budget tripped under load

    def boom(*_):
        raise TimeoutError("float fallback still running after 30 s")

    old = signal.signal(signal.SIGALRM, boom)
    signal.alarm(30)
    try:
        cr = _quiet(lti.crossovers, _dense_spread())
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, old)
    assert cr.method == "float"


@pytest.mark.xfail(strict=True, raises=RuntimeError, reason=(
    "defect R5-D6 (medium): the float fallback's root finder frequency._brent calls "
    "scipy.optimize.brentq(maxiter=200), whose RuntimeError('Failed to converge after 200 "
    "iterations') is not in the fallback's except list (ValueError, LinAlgError, "
    "OverflowError, FloatingPointError, added in 0d762a8). On this n = 6 loop (entries "
    "2.6e188 and 7.5e-189, found by the forced-budget sweep, seed 6400119) the exact path "
    "succeeds instantly, but after a budget fallback crossovers and loop_margins raise: "
    "contradicts 'a failing fallback is flagged float_failed; a valid loop never raises'"))
def test_r5_d6_float_fallback_root_finder_failure_is_flagged(monkeypatch):
    monkeypatch.setattr(ex, "EXACT_TIME_BUDGET", 0.0)  # stands for a budget tripped under load
    L, _ = F.balance_uf(6400119)
    cr = _quiet(lti.crossovers, L)
    assert cr.method == "float"
