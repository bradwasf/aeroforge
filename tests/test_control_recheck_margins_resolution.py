"""Implementer regression tests for the re-check margin findings R1-R5, N4, N5.

Written by the implementer (not independent evidence), against references that do not use
the implementation's method:
* the re-check reviewer's exact rational oracle (``tests/control_recheck_oracle.py``);
* analytic values derived in each test;

Tolerances (fixed before running):
* Evaluation-error bound: the actual error of a float evaluation of ``L`` at the binary64
  evaluation point (against the exact value there rounded once, hence ``+ u|L|``) must not
  exceed the bound. Since round 4 (D-041) the bound for ``n <= 20`` is computed from an exact
  evaluation, and the claim is stated at the binary64 point ``Realisation.points(w)``: for a
  discrete loop that point is the rounded ``e^{j w dt}``, and the difference to the ideal
  unit-circle point is not part of the claim. The test now evaluates the oracle at that same
  point (round 3 compared against the ideal point, which the first-order model's ``|p|`` term
  was meant to absorb).
* Round 4: loops of at most 20 states take the exact path, so the R4 loops below are resolved,
  not flagged; the tests now require exact agreement and no flags.
* Crossings: counts exact where no flag is raised; a reported crossing's verified bracket must
  contain an exact crossing (slack 1e-9 relative, the oracle refines roots to 2^-100 but
  reports them through ``float``); an exact crossing the module does not report must lie in a
  flagged ``crossing_unresolved`` interval of the same kind.
* H-infinity certificate: ``value <= true <= upper`` with slack 1e-12 relative (final rounding
  of the oracle's value), as in the reviewer's R5 test.
"""

from __future__ import annotations

import math
import warnings
from fractions import Fraction

import control as ct
import numpy as np
import pytest
from control_recheck_oracle import ExactLoop, classical
from verify_control_recheck_margins import modal_loop

from aeroforge.control import frequency as fr
from aeroforge.control import lti

s = ct.tf("s")
U = np.finfo(float).eps / 2
SLACK = 1e-9


def _ss(L):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return ct.ss(L)


def _dt(S) -> float | None:
    return None if S.dt in (0, None) else float(S.dt)


def _crossovers(S):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", fr.NumericalConditioningWarning)
        return lti.crossovers(S)


def companion_loop(rng):
    """Random discrete TF with slow poles clustered near z = 1, realised in companion form.

    Continuous poles 0.05-5 rad/s (damping 0.05-1), sampled at 0.01-0.1 s, so every pole is
    within ~0.4 of z = 1 and most within 0.05: the usual aircraft case, and the regime of R4.
    """
    ts = float(rng.choice([0.01, 0.02, 0.1]))
    poles: list[complex] = []
    for _ in range(int(rng.integers(1, 4))):
        wn, zeta = 10 ** rng.uniform(-1.3, 0.7), rng.uniform(0.05, 1.0)
        if zeta < 1 and rng.random() < 0.7:
            p = complex(-zeta * wn, wn * math.sqrt(1 - zeta * zeta))
            poles += [p, p.conjugate()]
        else:
            poles.append(complex(-wn, 0.0))
    den = np.real(np.poly(np.exp(np.array(poles) * ts)))
    num = rng.normal(size=den.size - 1) * 10 ** rng.uniform(-3, 0)
    return _ss(ct.tf(num, den, ts))


# --------------------------------------------------------------------------------------
# evaluation-error model (basis of R1, R3, R4, R5)
# --------------------------------------------------------------------------------------
def _check_error_model(S, n_t=25) -> int:
    dt = _dt(S)
    r = fr.realisation(S)
    lp = ExactLoop.from_ss(S.A, S.B, S.C, S.D, dt)
    ts = (np.tan(np.linspace(0.02, 0.98, n_t) * math.pi / 2) if dt
          else np.geomspace(1e-3, 1e3, n_t))
    checked = 0
    for t in ts:
        t = float(t)
        w = 2 * math.atan(t) / dt if dt else t
        p = complex(r.points(np.array([w]))[0])
        pr, pi = Fraction(p.real), Fraction(p.imag)
        nr, ni = _cpeval(lp.num, pr, pi)
        dr, di = _cpeval(lp.den, pr, pi)
        dd = dr * dr + di * di
        if dd == 0:
            continue
        exact = complex(float((nr * dr + ni * di) / dd), float((ni * dr - nr * di) / dd))
        g, e = r.with_error(np.array([w]))
        v = g[0] + r.D
        assert abs(v - exact) <= e[0] + U * abs(v) + U * abs(exact), (w, v, exact, e[0])
        checked += 1
    return checked


def _cpeval(a: list, re: Fraction, im: Fraction) -> tuple[Fraction, Fraction]:
    """Oracle polynomial (lowest degree first) at ``re + j im``, exactly."""
    ar = ai = Fraction(0)
    for c in reversed(a):
        ar, ai = ar * re - ai * im + c, ar * im + ai * re
    return ar, ai


def _modal(rng):
    A, B, C, D, dt = modal_loop(rng)
    return ct.ss(A, B, C, D, dt) if dt else ct.ss(A, B, C, D)


def test_evaluation_error_bound_holds_on_modal_loops():
    rng = np.random.default_rng(7)
    assert sum(_check_error_model(_modal(rng)) for _ in range(60)) > 1000


def test_evaluation_error_bound_holds_on_companion_loops():
    # The R4 regime: relative errors up to O(1) must still be covered by the bound.
    rng = np.random.default_rng(20261210)
    assert sum(_check_error_model(companion_loop(rng)) for _ in range(40)) > 800


# --------------------------------------------------------------------------------------
# R1: exact zeros of Im L at grid points
# --------------------------------------------------------------------------------------
def test_scan_brackets_across_exact_zeros():
    # Signs + 0 0 - : one bracket from the last verified + to the first verified -.
    v = np.array([1.0, 0.0, 0.0, -1.0, -2.0])
    e = np.full(5, 1e-3)
    br, un = fr._scan(v, e, np.zeros(4, bool))
    assert br == [(0, 3)] and un == []
    # + 0 + : a touch, no crossing and nothing unresolved (no opposite computed sign).
    br, un = fr._scan(np.array([1.0, 0.0, 1.0]), np.full(3, 1e-3), np.zeros(2, bool))
    assert br == [] and un == []
    # + (-1e-9) + with error 1e-6: unverified opposite sign between equal flanks -> unresolved.
    br, un = fr._scan(np.array([1.0, -1e-9, 1.0]), np.full(3, 1e-6), np.zeros(2, bool))
    assert br == [] and un == [(0, 2)]


@pytest.mark.parametrize("k", [5.0, 2.0, 7.0])
def test_axis_zero_phase_crossover(k):
    # L = k (s^2 + 4)/(s + 1)^3: L(j sqrt 3) = k/(2 e^{j pi/3})^3 = -k/8 -> GM = 8/k exactly;
    # L(2j) = 0 (passage through the origin) is not a negative-real-axis crossing.
    m = lti.loop_margins(_ss(k * (s**2 + 4) / (s + 1) ** 3))
    assert m.gain_margin == pytest.approx(8.0 / k, rel=1e-12)
    assert m.omega_pc == pytest.approx(math.sqrt(3.0), rel=1e-12)
    # the passage through the origin at w = 2 is recognised, not flagged as unresolved
    assert m.flags == () and m.status != "unvalidated"


# --------------------------------------------------------------------------------------
# R2: Nyquist frequency evaluated at exactly z = -1
# --------------------------------------------------------------------------------------
def test_nyquist_point_is_exactly_minus_one():
    r = fr.realisation(_ss(ct.tf([1.0], [1, 0.5], 0.02)))
    assert r.points(np.array([r.nyquist]))[0] == complex(-1.0, 0.0)


@pytest.mark.parametrize("delta", [1e-3, 1e-5, 1e-6, 1e-8, 1e-10])
def test_nyquist_crossover_next_to_minus_one_pole(delta):
    S = _ss(ct.tf([0.5], [1, 1 - delta], 0.02))
    lp = ExactLoop.from_ss(S.A, S.B, S.C, S.D, 0.02)
    gm_exact = 1.0 / abs(lp.L_nyquist())  # exact rational L(-1), rounded once
    m = lti.loop_margins(S)
    assert m.gain_margin == pytest.approx(gm_exact, rel=1e-12)
    assert m.omega_pc == math.pi / 0.02


# --------------------------------------------------------------------------------------
# R3: |D| -> 1
# --------------------------------------------------------------------------------------
@pytest.mark.parametrize("sign", [1.0, -1.0])
@pytest.mark.parametrize("k", [3, 6, 9, 12, 14])
def test_near_unit_feedthrough_single_bracketed_crossover(sign, k):
    for D in (1 - 10.0**-k, 1 + 10.0**-k):
        L = sign * D * ((s + 2) / (s + 1) if D < 1 else (s + 1) / (s + 2))
        S = _ss(L)
        exact = [float(rt.mid) for rt in ExactLoop.from_ss(S.A, S.B, S.C, S.D).gain_crossings()]
        cr = _crossovers(S)
        assert len(exact) == 1 and cr.omega_gc.size == 1, (D, exact, cr.omega_gc)
        lo, hi = cr.omega_gc_bounds[0]
        assert lo * (1 - SLACK) <= exact[0] <= hi * (1 + SLACK)


def test_unit_feedthrough_second_order_bound_holds():
    # |D| = 1 exactly: every exact crossing lies below gain_crossover_bound (derived there).
    rng = np.random.default_rng(4)
    checked = 0
    for _ in range(40):
        n = int(rng.integers(1, 5))
        A = rng.normal(size=(n, n)) * 10 ** rng.uniform(-1, 1)
        B, C = rng.normal(size=(n, 1)), rng.normal(size=(1, n))
        D = np.array([[rng.choice([1.0, -1.0])]])
        bound = fr.gain_crossover_bound(fr.realisation((A, B, C, D, None)))
        for rt in ExactLoop.from_ss(A, B, C, D).gain_crossings():
            assert float(rt.mid) <= bound
            checked += 1
    assert checked >= 10


# --------------------------------------------------------------------------------------
# R4: no silent error on ill-conditioned realisations
# --------------------------------------------------------------------------------------
def _flagged(cr, kind: str, w: float) -> bool:
    return any(f["code"] == "crossing_unresolved" and f["kind"] == kind
               and f["interval"][0] * (1 - SLACK) <= w <= f["interval"][1] * (1 + SLACK)
               for f in cr.flags)


def _no_silent_error(S) -> bool:
    """Every reported crossing brackets an exact one; every exact one is reported or flagged.

    Returns True when the module had to flag something.
    """
    lp = ExactLoop.from_ss(S.A, S.B, S.C, S.D, _dt(S))
    o = classical(lp)
    w_pc = list(o["w_pc"])
    # ``classical`` drops w = 0 when |L(0)| >= 1e12 (its cut-off for near-integrators); by
    # definition a finite real negative L(0) is a phase crossover (GM = 1/|L(0)|).
    l0 = lp.L_zero()
    if l0 is not None and l0.real < 0 and 0.0 not in w_pc:
        w_pc.insert(0, 0.0)
    cr = _crossovers(S)
    for kind, xs, bounds, exact in (("gain", cr.omega_gc, cr.omega_gc_bounds, o["w_gc"]),
                                    ("phase", cr.omega_pc, cr.omega_pc_bounds, w_pc)):
        exact = np.asarray(exact, float)
        for (lo, hi) in bounds:
            assert np.any((exact >= lo * (1 - SLACK)) & (exact <= hi * (1 + SLACK))), \
                (kind, lo, hi, exact)
        for w in exact:
            hit = np.any((bounds[:, 0] * (1 - SLACK) <= w) & (w <= bounds[:, 1] * (1 + SLACK))) \
                if bounds.size else False
            assert hit or _flagged(cr, kind, w), (kind, w, xs, cr.flags)
    return bool(cr.flags)


def test_reviewer_r4_loop_is_resolved_exactly():
    num = [4.822679925613544, -23.90746147672677, 47.403694476271, -46.993113232973364,
           23.291589316183053, -4.617389008367435]
    den = [1.0, -5.997451305154103, 14.987582225765774, -19.97581580907634,
           14.976467129624982, -5.988559209313424, 0.997776968153128]
    S = _ss(ct.tf(num, den, 0.01))
    # round 3: flagged (float path, eval_error > 1); round 4: 6 states -> exact path, every
    # crossing reported with a proven bracket and nothing flagged
    assert not _no_silent_error(S)
    mg = lti.loop_margins(S)
    assert mg.status == "ok" and mg.method == "exact" and mg.eval_error == 0.0


@pytest.mark.parametrize("seed", [31, 20261210, 7])
def test_random_companion_loops_never_silently_wrong(seed):
    # 20261210 is the re-check reviewer's seed for this generator: before the error-aware
    # realness test, loops 42 and 87 of it lost a verified phase crossover silently. In loop 83
    # of seed 7 the sign of Re L at a verified Im L root was unverifiable and the crossing was
    # dropped instead of flagged.
    rng = np.random.default_rng(seed)
    n_flagged = 0
    for _ in range(120):
        n_flagged += _no_silent_error(companion_loop(rng))
    # round 3 flagged some of these on the float path; round 4 resolves all of them exactly
    assert n_flagged == 0


def test_random_modal_loops_unflagged_and_exact():
    # Well-conditioned realisations: no flags, so counts must match exactly.
    rng = np.random.default_rng(7)
    for _ in range(60):
        S = _modal(rng)
        assert not _no_silent_error(S)


# --------------------------------------------------------------------------------------
# R5: H-infinity certificate near the stability boundary
# --------------------------------------------------------------------------------------
@pytest.mark.parametrize("delta", [1e-3, 1e-5, 1e-7, 1e-9, 1e-10])
def test_peak_certificate_discrete_near_unit_circle(delta):
    rho = 1 - delta
    L = _ss(ct.tf([1e-6, 0], [1, -2 * rho * math.cos(0.5), rho * rho], 0.01))
    lp = ExactLoop.from_ss(L.A, L.B, L.C, L.D, 0.01)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", fr.NumericalConditioningWarning)
        m = lti.loop_margins(L)
    for got, up, true in ((m.ms, m.ms_upper, lp.ms()[0]), (m.mt, m.mt_upper, lp.mt()[0])):
        assert got <= true * (1 + 1e-12) and true <= up * (1 + 1e-12), (got, true, up)
    alpha_true = 1.0 / lp.s_minus_half()[0]
    lo, hi = m.disk.alpha_bounds
    assert lo * (1 - 1e-12) <= alpha_true <= hi * (1 + 1e-12)


@pytest.mark.parametrize("zeta", [1e-3, 1e-6, 1e-9])
def test_peak_certificate_continuous_near_axis(zeta):
    # Closed loop s^2 + 2 zeta w s + w^2 with w = 3: L = zeta w s/(s^2 + zeta w s + w^2).
    w = 3.0
    L = _ss(zeta * w * s / (s**2 + zeta * w * s + w * w))
    lp = ExactLoop.from_ss(L.A, L.B, L.C, L.D)
    pk = fr.hinf_norm(lti._sensitivity(fr.realisation(L)))
    true = lp.ms()[0]
    assert pk.value <= true * (1 + 1e-12) and true <= pk.upper * (1 + 1e-12), (pk, true)


def test_peak_value_exact_when_ill_conditioned():
    L = _ss(ct.tf([1e-6, 0], [1, -2 * (1 - 1e-9) * math.cos(0.5), (1 - 1e-9) ** 2], 0.01))
    pk = fr.hinf_norm(lti._sensitivity(fr.realisation(L)))
    # round 4: the exact path (proven bounds, no evaluation error involved)
    assert pk.exact and pk.eval_error == 0.0 and pk.value <= pk.upper <= pk.value * (1 + 1e-9)


# --------------------------------------------------------------------------------------
# N4, N5
# --------------------------------------------------------------------------------------
def test_pm_tie_resolves_to_lowest_frequency():
    # 0.3/(z^2 - 1) has two gain crossovers with PM = +-81.373 deg (|PM| equal).
    S = _ss(ct.tf([0.3], [1, 0, -1], 0.02))
    cr = _crossovers(S)
    m = lti.loop_margins(S)
    assert cr.omega_gc.size == 2
    assert m.omega_gc == pytest.approx(cr.omega_gc.min(), rel=0)


@pytest.mark.parametrize("L, expect", [
    ((s**2 + 4) ** 2, [2.0]),
    ((s**2 + 4) ** 2 * (s + 1), [2.0]),
    ((s**2 + 9) ** 3, [3.0]),
    ((s**2 + 4) ** 2 * (s**2 + 9), [2.0, 3.0]),
])
def test_repeated_axis_poles_detected(L, expect):
    S = _ss((s + 5) / L)
    np.testing.assert_allclose(_crossovers(S).axis_poles, expect, rtol=1e-12)
    with pytest.raises(ValueError, match="stability boundary"):
        lti.peak_gain(S)


def test_repeated_lightly_damped_pole_not_on_axis():
    # A double pole 1e-6 relative off the axis is not a boundary pole.
    S = _ss((s + 5) / (s**2 + 2e-6 * 2 * s + 4) ** 2)
    assert _crossovers(S).axis_poles.size == 0


# --------------------------------------------------------------------------------------
# analysis: margin conditioning flags reach the closed-loop result (D-015)
# --------------------------------------------------------------------------------------
def test_margin_flags_propagate_to_analysis_status(monkeypatch):
    import dataclasses

    from control_models import longitudinal

    from aeroforge.control import analysis

    spec = {"schema": "aeroforge.controller/1", "name": "t", "base_ts": 0.02, "blocks": [
        {"type": "pid", "id": "pitch", "measured": "theta", "reference": {"channel": "cmd_theta"},
         "gains": {"kp": -2.0, "ki": -0.5}, "ts": 0.02, "output": "elevator",
         "limits": {"min": -0.4, "max": 0.4}}]}
    flag = {"code": "crossing_unresolved", "severity": "error", "kind": "gain",
            "interval": [1.0, 2.0], "message": "synthetic conditioning flag"}
    real = analysis.loop_margins

    def flagged(L, *a, **k):
        return dataclasses.replace(real(L, *a, **k), flags=(flag,))

    monkeypatch.setattr(analysis, "loop_margins", flagged)
    an = analysis.analyse(longitudinal(), spec)
    assert an.status == "unvalidated"
    assert any(f["code"] == "crossing_unresolved" and f["channel"] == "elevator"
               for f in an.flags)
    assert an.summary()["margins"]["elevator"]["status"] == "unvalidated"
