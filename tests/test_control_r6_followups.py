"""Control round-6 follow-ups (issue #48): R6-D1, R6-D2, R6-D3 and nits N7-N11.

References are analytic (derived in each test) or the independent oracles
``control_r5_oracle`` / ``control_r4_oracle`` (standard library only; they do not import
``aeroforge.control.exact``). The verifier's reproducers are in
``tests/verify_control_r6_margins.py``; these tests pin the mechanism of each fix.

Tolerances (fixed before running):
* exact-path results: exact rational comparisons or containment in the proven brackets;
* ``frequency._csolve`` on in-range pencils: bit equality with ``np.linalg.solve``;
* float evaluation of ``2/(1e-300 s + 1)``: relative error <= 1e-12 (a few rounding errors of
  a 1 x 1 solve; the old code returned 0, i.e. relative error 1).
"""

from __future__ import annotations

import math
import random
import warnings
from fractions import Fraction as Fr
from pathlib import Path

import control as ct
import control_r4_oracle as O4
import control_r5_families as F
import numpy as np
import pytest

from aeroforge.control import analysis, lti
from aeroforge.control import exact as ex
from aeroforge.control import frequency as fr

DBL_MAX = 1.7976931348623157e308


def _quiet(f, *a, **k):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return f(*a, **k)


def _clear():
    fr._SS_CACHE.clear()
    fr._TF_CACHE.clear()


# ------------------------------------------------------------------------------------------
# R6-D1: no silent bisection cap
# ------------------------------------------------------------------------------------------
def _gain_poly(L):
    """F = |N|^2 - |Dn|^2 in x = w^2 (exact.py module docstring), square-free part."""
    lp = ex.RationalLoop.from_tf(L.num[0][0], L.den[0][0], None)
    EN, ON, ED, OD = lp.boundary()
    xr = [0, 1]
    N2 = ex._add(ex._mul(EN, EN), ex._mul(xr, ex._mul(ON, ON)))
    V = ex._add(ex._mul(ED, ED), ex._mul(xr, ex._mul(OD, OD)))
    return ex._strip0(ex._sub(N2, V))


def test_isolating_intervals_are_at_most_one_octave():
    # The gain-crossing root of 1e300/(5e-324 s^2 + 1e300 s + 1) lies at x = w^2 ~ 1 and its
    # Cauchy range is (2^-k1, 2^k2) with k2 ~ 4140 (report §20); it used to be isolated on that
    # whole range, so 4000 bisections could not refine it.
    F_ = _gain_poly(ct.tf([1e300], [5e-324, 1e300, 1.0]))
    for _m, fac in ex._sqf(F_):
        for r in ex.isolate_positive(fac):
            assert r.exact or (r.lo > 0 and r.hi <= 2 * r.lo), (float(r.lo), float(r.hi))
            assert r.refine_cap(Fr(1, 2**64)) <= 66


def test_refine_never_returns_a_loose_bracket():
    # A root of x - 3 isolated (by hand) on (2^-5000, 2^5000): refining to 2^-64 relative needs
    # about 5064 bisections, more than the old silent cap of 4000. The proven cap
    # (log2(w / (rel a)) + 2) is about 10066, so the refinement completes.
    a = Fr(1, 2**5000)
    w = Fr(2**5000) - a
    q = ex._shrink(ex._affine([-3, 1], a, w))
    r = ex.Root(a, w, q)
    r.refine(Fr(1, 2**64))
    assert r.lo <= 3 <= r.hi and r.hi - r.lo <= r.lo / 2**64


def test_refine_cap_reached_raises_typed_error(monkeypatch):
    # The cap is proven sufficient, so only a broken cap can reach it: force one and check that
    # the result is the typed budget error, not a loose bracket.
    monkeypatch.setattr(ex.Root, "refine_cap", lambda self, rel: 3)
    a = Fr(1)
    q = ex._shrink(ex._affine([-3, 1], a, Fr(1, 1) * 1023))
    with pytest.raises(ex.ExactBudgetExceeded, match="bisection cap"):
        ex.Root(a, Fr(1023), q).refine(Fr(1, 2**64))


def test_refine_cap_reached_is_reported_by_loop_margins(monkeypatch):
    # R6-D1 rule: a cap is explicit, typed and reported. loop_margins of the R6-D1 loop with a
    # cap forced to 0 bisections must come back flagged, never as an exact loose result.
    monkeypatch.setattr(ex.Root, "refine_cap", lambda self, rel: 0)
    _clear()
    m = _quiet(lti.loop_margins, ct.tf([1e300], [5e-324, 1e300, 1.0]))
    assert m.status == "unvalidated" and m.method == "float"
    assert any(f["code"] == "unverified" and f["reason"] == "exact_budget" for f in m.flags)


def test_level_set_gap_cap_reached_raises_typed_error(monkeypatch):
    # _between used to stop silently after 4000 bisections; its cap is now the proven
    # root-separation count, and reaching a (forced) smaller cap raises.
    monkeypatch.setattr(ex, "_between_cap", lambda r0, r1, f: 0)
    # roots 3 (octave [2, 4]) and 5 (octave [4, 8], split dyadically from 7): the brackets
    # touch at 4, so at least one bisection is needed and the forced cap of 0 is reached
    f = ex._mul(ex._mul([-3, 1], [-5, 1]), [-7, 1])
    r0, r1 = ex.isolate_positive(f)[:2]
    assert not r0.exact and not r1.exact and r0.hi == r1.lo == 4
    with pytest.raises(ex.ExactBudgetExceeded, match="level-set gap"):
        ex._between(r0, r1, f)


# ------------------------------------------------------------------------------------------
# R6-D2: float path of 2/(1e-300 s + 1)
# ------------------------------------------------------------------------------------------
def test_csolve_is_bit_identical_to_numpy_in_range():
    rng = np.random.default_rng(48_002)
    for n in (1, 2, 5, 13):
        M = rng.normal(size=(40, n, n)) + 1j * rng.normal(size=(40, n, n))
        M *= 2.0 ** rng.integers(-400, 400, (40, 1, 1))
        R = rng.normal(size=(40, n, 1)) + 0j
        assert np.array_equal(fr._csolve(M, R), np.linalg.solve(M, R))
        assert np.array_equal(fr._csolve(M[0], R[0]), np.linalg.solve(M[0], R[0]))


@pytest.mark.parametrize("e", [160, 300, 600, 1000, -160, -300, -600, -1000])
def test_csolve_far_from_one(e):
    # (s I - A) x = b with A = diag(-2^e, -2^e (1 + 1/4)), s = j 2^e: x_i = 1/(j 2^e + a_i)
    # exactly representable in magnitude ~2^-e; compare with the exact complex quotient.
    s = complex(0.0, 2.0**e)
    a = np.array([2.0**e, 1.25 * 2.0**e])
    M = np.diag(s + a)
    x = fr._csolve(M, np.ones((2, 1), complex))[:, 0]
    for k in range(2):
        ref = Fr(1) / (Fr(a[k]) ** 2 + Fr(s.imag) ** 2)  # |1/(a + j b)| = 1/sqrt(a^2 + b^2)
        got = Fr(abs(x[k])) ** 2
        assert abs(got / ref - 1) <= Fr(1, 10**12), (e, k, x[k])


def test_float_evaluation_of_the_r6_d2_loop_is_not_zero():
    # G(jw) = 2e300/(jw + 1e300) = 2/(1 + 1e-300 jw): |G| = 2 to 1e-600 relative for w <= 1
    r = fr.realisation(ct.tf([2.0], [1e-300, 1.0]))
    g = fr.evaluate(r.A, r.B, r.C, r.D, np.array([0.0, 1j, 1e3j]))
    assert np.all(np.abs(np.abs(g) / 2.0 - 1.0) <= 1e-12), g
    with fr.estimates_only():
        g2, e2 = fr.evaluate_with_error(r.A, r.B, r.C, np.array([0.0, 1j]))
    assert np.all(np.abs(np.abs(g2) / 2.0 - 1.0) <= 1e-12) and np.all(e2 <= 1e-12), (g2, e2)


def test_r6_d2_fallback_returns_a_flagged_estimate(monkeypatch):
    L = ct.tf([2.0], [1e-300, 1.0])
    monkeypatch.setattr(ex, "EXACT_TIME_BUDGET", 0.0)
    _clear()
    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")
        v, _om = lti.peak_gain(L)
    assert abs(v - 2.0) <= 1e-12
    assert any(issubclass(x.category, fr.NumericalConditioningWarning) for x in w)
    _clear()
    pk = fr.hinf_norm(fr.realisation(L))
    assert not pk.exact and pk.fallback is not None and pk.value <= 2.0 <= pk.upper


def test_float_peak_of_a_zero_system_and_of_all_zero_samples(monkeypatch):
    # G = 0 identically (C = 0): the peak is exactly 0 (no division by the level 0)
    r = fr.Realisation(np.array([[-1.0]]), np.array([[1.0]]), np.array([[0.0]]), 0.0, None)
    pk = fr._float_hinf_norm(r)
    assert (pk.value, pk.upper) == (0.0, 0.0)
    # a nonzero system whose samples all evaluate to 0 cannot start the level-set test: a
    # documented ValueError, never ZeroDivisionError
    r = fr.Realisation(np.array([[-1.0]]), np.array([[1.0]]), np.array([[1.0]]), 0.0, None)
    monkeypatch.setattr(fr, "evaluate", lambda A, B, C, D, pts: np.zeros(np.size(pts), complex))
    with pytest.raises(ValueError, match="no positive level"):
        fr._float_hinf_norm(r)


# ------------------------------------------------------------------------------------------
# R6-D3: modular gcd
# ------------------------------------------------------------------------------------------
def _rand_poly(rng: random.Random, deg: int, bits: int) -> list[int]:
    p = [rng.randint(-(2**bits), 2**bits) for _ in range(deg)] + [rng.randint(1, 2**bits)]
    return p


def test_gcd_matches_the_oracle_on_known_common_factors():
    rng = random.Random(48_003)
    for _ in range(60):
        h = _rand_poly(rng, rng.randint(0, 5), rng.choice((3, 40, 400)))
        a = _rand_poly(rng, rng.randint(1, 8), rng.choice((5, 60, 900)))
        b = _rand_poly(rng, rng.randint(1, 8), rng.choice((5, 60, 900)))
        f, g = ex._mul(h, a), ex._mul(h, b)
        if rng.random() < 0.3:
            f = ex._scale(f, rng.randint(2, 2**30))
        got = ex._gcd(f, g)
        assert got == O4.prim_pos(O4.pgcd(f, g)), (h, a, b)
        assert ex._divides(got, ex._prim(f)) and ex._divides(got, ex._prim(g))


def test_gcd_of_repeated_and_shared_factors():
    # f = (x - 1)^3 (x^2 + 1) (2x + 3), g = (x - 1)^2 (2x + 3)^2 (x + 5): gcd (x - 1)^2 (2x + 3)
    f = ex._mul(ex._mul(ex._mul([-1, 1], [-1, 1]), ex._mul([-1, 1], [1, 0, 1])), [3, 2])
    g = ex._mul(ex._mul(ex._mul([-1, 1], [-1, 1]), ex._mul([3, 2], [3, 2])), [5, 1])
    assert ex._gcd(f, g) == ex._mul(ex._mul([-1, 1], [-1, 1]), [3, 2])
    assert ex._gcd(f, [7]) == [1]
    assert ex._gcd(f, []) == ex._normal(f)
    assert ex._gcd([], []) == []


# ------------------------------------------------------------------------------------------
# nits
# ------------------------------------------------------------------------------------------
class _Rec:
    def __init__(self, r: float) -> None:
        self.r, self.pts = r, []

    def __call__(self, x: float) -> float:
        self.pts.append(x)
        return 1.0 if x > self.r else -1.0


def test_n8_bisect_bits_with_negative_zero_and_nan():
    f = _Rec(1.0)
    x = fr._bisect_bits(f, -0.0, 2.0)
    assert all(p >= 0.0 and not math.isnan(p) for p in f.pts), f.pts
    assert x == 1.0  # the largest float with f <= 0 (f(1) = -1, f(nextafter(1)) = +1)
    assert fr._bisect_bits(_Rec(1.0), math.nan, 2.0) == 2.0
    assert fr._bisect_bits(_Rec(1.0), 0.5, math.nan) == 0.5


def test_n9_near_boundary_pole_message_does_not_claim_an_infinite_peak(monkeypatch):
    # tustin_pid 7 100 006 (report §20 N9): a pole 2.9e-8 from z = 1, exact peak 1.57e18; after
    # a fallback the float axis test (relative tolerance 1e-10, cluster means) refuses it.
    L = F.FAMILIES["tustin_pid"](7_100_006)[0]
    monkeypatch.setattr(ex, "EXACT_TIME_BUDGET", 0.0)
    _clear()
    with pytest.raises(ValueError) as e:
        fr.hinf_norm(fr.realisation(L))
    msg = str(e.value)
    assert "tolerance" in msg and "peak gain is infinite" not in msg


def test_n10_analyse_shares_one_budget(monkeypatch):
    from control_models import full

    # two actuator channels (elevator from theta, aileron from phi): two loop_margins calls
    def pid(i, meas, ref, out):
        return {"type": "pid", "id": i, "measured": meas, "reference": {"channel": ref},
                "gains": {"kp": -2.0, "ki": -0.5}, "ts": 0.02, "output": out,
                "limits": {"min": -0.35, "max": 0.35}}

    spec = {"schema": "aeroforge.controller/1", "name": "x", "base_ts": 0.02,
            "blocks": [pid("p", "theta", "cmd_theta", "elevator"),
                       pid("r", "phi", "cmd_phi", "aileron")]}
    entries = []
    real = ex.budget

    def counting(seconds=None):
        if ex._DEADLINE.get() is None:
            entries.append(1)
        return real(seconds)

    for mod in (ex, lti, fr):
        if hasattr(mod, "budget"):
            monkeypatch.setattr(mod, "budget", counting)
    monkeypatch.setattr(analysis, "exact_budget", counting, raising=False)
    an = _quiet(analysis.analyse, full(), spec)
    assert len(an.margins) == 2
    assert len(entries) == 1


def test_n7_documented_db_value_of_dbl_max():
    txt = (Path(__file__).resolve().parents[1] / "docs/modules/control.md").read_text("utf-8")
    db = 20.0 * math.log10(DBL_MAX)
    assert abs(db - 6165.09) < 0.005
    assert "6165.5" not in txt and "6165.09" in txt


def test_n11_ms_is_inf_for_an_unstable_closed_loop_and_documented():
    # L = 2/(s - 1): closed loop s + 1 is stable; L = -2/(s + 1): closed loop s - 1 unstable
    m = _quiet(lti.loop_margins, ct.tf([-2.0], [1.0, 1.0]))
    assert m.ms == math.inf
    assert "N11" in (lti.Margins.__doc__ or "")


def test_r6_d3_wrong_candidate_trial_division_is_bounded_and_checked(monkeypatch):
    """Review of #70, B1: with gamma = gcd(lc a, lc b) = 1 a wrong candidate (tried before the
    modulus is large enough) divides exactly at every leading coefficient, so the old unbounded
    trial division grew its remainder to deg * bits(M) and ran 1.2-1.9 s without a budget check
    (degree 40, 59k-bit coefficients, inside EXACT_MAX_BITS). The Mignotte-bounded trial must stop
    early; the gcd stays exact, and no gap between budget checks exceeds 1 s of CPU."""
    import time

    rng = random.Random(11)

    def rp(deg: int, bits: int) -> list[int]:  # monic: gamma = 1, lc(candidate) = 1
        return [rng.randint(-(1 << bits), 1 << bits) for _ in range(deg)] + [1]

    h = rp(12, 59000)
    a, b = ex._mul(h, rp(28, 8)), ex._mul(h, rp(27, 8))
    assert len(a) - 1 == 40 and ex._bits(a, b) <= ex.EXACT_MAX_BITS
    last, worst = [time.process_time()], [0.0]

    def tick() -> None:
        now = time.process_time()
        worst[0] = max(worst[0], now - last[0])
        last[0] = now

    monkeypatch.setattr(ex, "_tick", tick)
    g = ex._gcd(a, b)
    worst[0] = max(worst[0], time.process_time() - last[0])
    assert g == ex._normal(h)
    assert worst[0] < 1.0, f"{worst[0]:.2f} s CPU between budget checks"
