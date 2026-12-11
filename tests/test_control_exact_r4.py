"""Implementer tests for the round-4 fixes R4-D1 ... R4-D5 (report §17).

Written by the implementer (not independent evidence). The references are analytic or exact
rational evaluations in this file, which use only the binary64 transfer-function coefficients
handed in (``fractions.Fraction``) and none of :mod:`aeroforge.control.exact`.

Tolerances (fixed before running):
* Peak bounds: every proven ``upper`` is ``>=`` the exact ``|S|``, ``|T|``, ``|S - 1/2|`` at every
  sampled rational boundary point, with no slack (both sides are exact rationals).
* Directed rounding: exact comparisons against the rational argument.
* Root isolation: every bracket contains its root exactly (rational comparison).
"""

from __future__ import annotations

import math
import warnings
from fractions import Fraction as Fr

import control as ct
import numpy as np
import pytest

from aeroforge.control import exact as ex
from aeroforge.control import frequency as fr
from aeroforge.control import lti, robustness

s = ct.tf("s")


def _quiet(f, *a, **k):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return f(*a, **k)


# ------------------------------------------------------------------------------------------
# independent exact evaluation of |S|, |T|, |S - 1/2| on the boundary
# ------------------------------------------------------------------------------------------
def _cpoly(coeffs, re, im):
    """Horner in exact complex rationals; ``coeffs`` highest degree first."""
    ar, ai = Fr(0), Fr(0)
    for c in coeffs:
        ar, ai = ar * re - ai * im + c, ar * im + ai * re
    return ar, ai


def _boundary_point(v: Fr, dt):
    if not dt:
        return Fr(0), v
    # z = (1 + j v) / (1 - j v): an exact rational point on the unit circle
    d = 1 + v * v
    return (1 - v * v) / d, 2 * v / d


def _abs2_closed_loop(num, den, re, im):
    """``(|S|^2, |T|^2, |S - 1/2|^2)`` at ``re + j im``; ``None`` at a closed-loop pole."""
    nr, ni = _cpoly(num, re, im)
    dr, di = _cpoly(den, re, im)
    qr, qi = nr + dr, ni + di  # N + D
    q2 = qr * qr + qi * qi
    if q2 == 0:
        return None
    s2 = (dr * dr + di * di) / q2
    t2 = (nr * nr + ni * ni) / q2
    hr, hi = dr - qr / 2, di - qi / 2  # D - (N + D)/2
    h2 = (hr * hr + hi * hi) / q2
    return s2, t2, h2


def _samples(dt, omegas):
    vs = {Fr(k, 8) for k in range(1, 65)} | {Fr(2) ** j for j in range(-12, 13)}
    for w in omegas:
        if math.isfinite(w) and w > 0:
            v = math.tan(w * dt / 2) if dt else w
            if math.isfinite(v) and v > 0:
                for f in (1 - 1e-9, 1 - 1e-12, 1.0, 1 + 1e-12, 1 + 1e-9):
                    vs.add(Fr(v * f))
    return sorted(vs)


def _tustin_pid(rng):
    dt = float(rng.choice([0.01, 0.02, 0.05]))
    n = int(rng.integers(1, 4))
    poles = -10 ** rng.uniform(-1, 1.3, n)
    Pd = ct.sample_system(ct.tf([float(np.prod(-poles))], np.real(np.poly(poles))), dt, "zoh")
    kp, ki = 10 ** rng.uniform(-2.5, 0.7), 10 ** rng.uniform(-2.5, 0.7)
    integ = ct.tf([ki * dt / 2, ki * dt / 2], [1, -1], dt)  # Tustin integrator: pole z = 1
    kd = 10 ** rng.uniform(-3, -1)
    if rng.random() < 0.5:  # Tustin derivative without filter: pole z = -1
        der = ct.tf([kd * 2 / dt, -kd * 2 / dt], [1, 1], dt)
    else:
        tf_ = 10 ** rng.uniform(-2, -1)
        a = (2 * tf_ - dt) / (2 * tf_ + dt)
        der = ct.tf([2 * kd / (2 * tf_ + dt), -2 * kd / (2 * tf_ + dt)], [1, -a], dt)
    return (kp + integ + der) * Pd


def _continuous_integrator(rng):
    n = int(rng.integers(1, 4))
    poles = -10 ** rng.uniform(-1, 1, n)
    k = 10 ** rng.uniform(-1.5, 0.5)
    return ct.tf([k * float(np.prod(-poles))], np.polymul([1, 0], np.real(np.poly(poles))))


@pytest.mark.parametrize("family,seed", [("tustin_pid", 7), ("tustin_pid", 11),
                                         ("integrator", 13)])
def test_proven_peak_upper_bounds_dominate_exact_samples(family, seed):
    # R4-D1 property: every proven upper bound >= the exact |S|, |T|, |S - 1/2| at sampled
    # rational boundary frequencies (including points around the reported peak frequency).
    rng = np.random.default_rng(seed)
    gen = _tustin_pid if family == "tustin_pid" else _continuous_integrator
    checked = 0
    while checked < 12:
        L = gen(rng)
        dt = None if L.dt in (0, None) else float(L.dt)
        num = [Fr(float(c)) for c in np.ravel(L.num[0][0])]
        den = [Fr(float(c)) for c in np.ravel(L.den[0][0])]
        m = _quiet(lti.loop_margins, L)
        if not math.isfinite(m.ms):
            continue  # closed loop unstable
        assert m.method == "exact" and m.status == "ok", m.flags
        ups = (m.ms_upper, m.mt_upper, 1 / m.disk.alpha_bounds[0])
        vals = (m.ms, m.mt, 1 / m.disk.alpha_bounds[1])
        for val, up in zip(vals, ups, strict=True):
            assert 0 < val <= up, (val, up)
        omegas = [m.disk.omega, *(fr.hinf_norm(lti._sensitivity(fr.realisation(L))).omega,)]
        for v in _samples(dt, omegas):
            re, im = _boundary_point(v, dt)
            a = _abs2_closed_loop(num, den, re, im)
            if a is None:
                continue
            for x2, up in zip(a, ups, strict=True):
                assert x2 <= Fr(up) ** 2, (float(x2) ** 0.5, up, v)
        checked += 1


def test_r4_d1_analytic_pole_pair_at_plus_minus_one():
    # L = 0.2/(z^2 - 1): S = (z^2 - 1)/(z^2 - 0.8), T = 0.2/(z^2 - 0.8). With u = z^2 on the
    # unit circle, |S| is largest at u = -1 (2/1.8) and |T| at u = 1 (0.2/0.2 = 1).
    m = _quiet(lti.loop_margins, ct.tf([0.2], [1, 0, -1], 0.1))
    assert m.status == "ok" and m.method == "exact"
    assert m.ms <= 2 / 1.8 * (1 + 1e-15) and 2 / 1.8 <= m.ms_upper
    assert m.ms_upper <= m.ms * (1 + 1e-9)
    assert m.mt <= 1.0 <= m.mt_upper <= m.mt * (1 + 1e-9)


def test_exact_peak_never_returns_a_zero_upper_bound_for_a_nonzero_function():
    # integrator (S(0) = 0) and a pole at z = -1 (S(-1) = 0) with only real closed-loop poles
    P = [-1, 0, 1]  # z^2 - 1
    Q = [-4, 0, 5]  # z^2 - 0.8 (times 5)
    pk = ex.exact_peak(P, Q, 0.1)
    assert pk.value > 0 and pk.upper >= pk.value
    assert Fr(pk.value) <= Fr(2, 9) <= Fr(pk.upper)  # |P/Q| = |S|/5, max |S| = 2/1.8


# ------------------------------------------------------------------------------------------
# R4-D4: directed rounding without overflow
# ------------------------------------------------------------------------------------------
_QS = [Fr(10**320), Fr(10**400), Fr(1, 10**400), Fr(2) ** 2047, Fr(2) ** -2100, Fr(3, 7),
       Fr(2) ** 1024 - 1, Fr(float.fromhex("0x1.fffffffffffffp+1023")), Fr(5e-324)]


@pytest.mark.parametrize("q", _QS, ids=str)
def test_directed_rounding_brackets_every_rational(q):
    lo, hi = ex.f_down(q), ex.f_up(q)
    assert lo <= hi
    if math.isfinite(lo):
        assert Fr(lo) <= q
        if lo < ex._MAXF:
            assert Fr(math.nextafter(lo, math.inf)) > q
    if math.isfinite(hi):
        assert Fr(hi) >= q
    sd, su = ex.sqrt_down(q), ex.sqrt_up(q)
    assert math.isfinite(sd) and Fr(sd) ** 2 <= q
    if sd < ex._MAXF:
        assert Fr(math.nextafter(sd, math.inf)) ** 2 > q
    if math.isfinite(su):
        assert Fr(su) ** 2 >= q
        if su > 0:
            assert Fr(math.nextafter(su, 0.0)) ** 2 < q
    a, b = ex.sqrt_bounds(q)
    assert a * a <= q <= b * b


def test_huge_crossover_and_peak_are_bounded_not_raised():
    m = _quiet(lti.loop_margins, 1e155 / (s + 1))
    assert m.method == "exact" and math.isfinite(m.phase_margin_deg)
    assert m.omega_gc == pytest.approx(1e155, rel=1e-12)
    lo, hi = m.phase_margin_bounds
    assert lo <= m.phase_margin_deg <= hi
    L = ct.ss(np.array([[0.0, 1.0], [-1.0, -2e-160]]), np.array([[0.0], [1.0]]),
              np.array([[1e-3, 0.0]]), 0.0)
    m = _quiet(lti.loop_margins, L)
    assert m.status == "ok" and 1e156 < m.ms <= m.ms_upper < math.inf


def test_isolation_over_thousands_of_binades_with_a_power_of_two_root():
    roots = [Fr(1, 2**300), Fr(3), Fr(2) ** 7, Fr(2) ** 500 + 1]
    p = [1]
    for r in roots:
        p = ex._mul(p, [-r.numerator, r.denominator])
    iso = ex.isolate_positive(p)
    assert len(iso) == len(roots)
    for r, b in zip(sorted(roots), iso, strict=True):
        assert b.lo <= r <= b.hi
        b.refine(Fr(1, 2**80))
        assert b.lo <= r <= b.hi and (b.exact or b.hi - b.lo <= b.lo / 2**80)


# ------------------------------------------------------------------------------------------
# R4-D3: budgets degrade to the flagged floating-point path, never raise
# ------------------------------------------------------------------------------------------
def test_size_guard_falls_back_to_flagged_float_path(monkeypatch):
    monkeypatch.setattr(ex, "EXACT_MAX_BITS", 1)
    L = ct.tf([2.0], [1, 3, 3, 1])
    m = _quiet(lti.loop_margins, L)
    assert m.method == "float" and m.status == "unvalidated"
    reasons = [(f["code"], f.get("reason")) for f in m.flags]
    assert ("unverified", "exact_budget") in reasons
    assert any(f["kind"] == "peak" and f["code"] == "unverified" for f in m.flags)
    assert any(f["code"] == "unverified" for f in m.disk.flags) and m.disk.method == "float"
    assert math.isfinite(m.phase_margin_deg) or math.isfinite(m.gain_margin)


def test_time_budget_falls_back_to_flagged_float_path(monkeypatch):
    monkeypatch.setattr(ex, "EXACT_TIME_BUDGET", 0.0)
    m = _quiet(lti.loop_margins, ct.tf([0.4, 0.4], [1, -1.2, 0.5], 0.1))
    assert m.method == "float" and m.status == "unvalidated"
    assert any(f.get("reason") == "exact_budget" for f in m.flags)


def test_failed_float_fallback_is_flagged_not_raised(monkeypatch):
    monkeypatch.setattr(ex, "EXACT_MAX_BITS", 1)

    def boom(*a, **k):
        raise ValueError("array must not contain infs or NaNs")

    monkeypatch.setattr(fr, "_float_crossings", boom)
    cs = fr.crossings(fr.realisation(ct.tf([2.0], [1, 3, 3, 1])))
    assert cs.gain.size == 0 and cs.phase.size == 0
    assert {(f["code"], f.get("reason")) for f in cs.flags} == {
        ("crossing_unresolved", "float_failed"), ("unverified", "exact_budget")}


def test_budget_does_not_change_returned_results():
    L = ct.tf([0.4, 0.4], [1, -1.2, 0.5], 0.1)
    a = _quiet(lti.loop_margins, L)
    with ex.budget(1e6):
        b = _quiet(lti.loop_margins, L)
    assert (a.gain_margin, a.phase_margin_deg, a.ms, a.ms_upper) == \
        (b.gain_margin, b.phase_margin_deg, b.ms, b.ms_upper)


# ------------------------------------------------------------------------------------------
# R4-D5: balancing only when exact
# ------------------------------------------------------------------------------------------
def test_balancing_is_skipped_when_it_would_underflow():
    A = np.array([[-1.0, 2.0**600], [2.0**-600, -2.0]])
    B = np.array([[2.0**-1022], [1.0]])
    C = np.array([[1.0, 1.0]])
    r = fr.realisation((A, B, C, 0.0, None))
    assert np.array_equal(r.B, B) and np.array_equal(r.A, A)  # kept as handed in
    want = ex.RationalLoop.from_ss(A, B, C, 0.0, None)
    got = r.rational()
    assert (got.num, got.den) == (want.num, want.den)


def test_exact_balancing_keeps_the_transfer_function():
    rng = np.random.default_rng(3)
    A = rng.normal(size=(6, 6)) * np.exp2(rng.integers(-20, 20, (6, 6)))
    B, C = rng.normal(size=(6, 1)), rng.normal(size=(1, 6))
    r = fr.realisation((A, B, C, 0.25, None))
    assert not np.array_equal(r.A, A)  # balanced
    want = ex.RationalLoop.from_ss(A, B, C, 0.25, None)
    got = ex.RationalLoop.from_ss(r.A, r.B, r.C, r.D, None)
    assert (got.num, got.den) == (want.num, want.den)


# ------------------------------------------------------------------------------------------
# R4-D2: flags reach every public result
# ------------------------------------------------------------------------------------------
def _order21():
    A = np.diag(-np.linspace(0.5, 3.0, 21))
    return ct.ss(A, np.ones((21, 1)), np.full((1, 21), 0.01), 0.0)


def test_disk_margin_flags():
    dm = _quiet(lti.disk_margin, _order21())
    assert dm.method == "float" and dm.status == "unvalidated"
    assert any(f["code"] == "unverified" and f["reason"] == "order_above_20" for f in dm.flags)
    dm = _quiet(lti.disk_margin, 2 / (s + 1) ** 3)
    assert dm.method == "exact" and dm.flags == () and dm.status == "ok"
    m = _quiet(lti.loop_margins, _order21())
    assert any(f["code"] == "unverified" for f in m.disk.flags)


def test_monte_carlo_keeps_every_sample_flag():
    from control_models import longitudinal

    from aeroforge.control import autopilot

    nominal = longitudinal()
    spec = autopilot.altitude_hold(nominal).spec  # trim at a limit: flagged (D6)
    res = robustness.monte_carlo(lambda p: nominal, spec, {"k": robustness.Uniform(0.9, 1.1)},
                                 n=2, seed=1)
    assert res.flags and {f["sample"] for f in res.flags} == {0, 1}
    assert res.status == "unvalidated" and list(res.sample_status) == ["unvalidated"] * 2
    assert all(v == 2 for v in res.flag_counts().values())
