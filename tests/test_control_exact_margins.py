"""Implementer tests for the exact margin path (n <= 20, stdlib arithmetic) and the n > 20 float path.

Written by the implementer (not independent evidence). References are analytic, NumPy (on
cases whose answer is far from any rounding threshold, so binary64 decides them correctly), or
the round-3 exact oracle ``tests/control_r3_oracle.py`` (independent code).

Tolerances (fixed before running):
* Integer algorithms (characteristic polynomial, square-free decomposition, root isolation,
  Hurwitz / Schur tests): exact equality.
* Analytic peak ``Mt = 1 / (2 zeta sqrt(1 - zeta^2))``: ``value <= Mt <= upper`` with slack
  ``1e-12`` relative -- the binary64 coefficients of the loop differ from the analytic ones by
  rounding (``2 zeta wn`` is rounded), which moves the peak by ``O(1e-16 / zeta)``.
* Margin enclosures: the reported margin lies inside its interval, and the oracle's crossing
  frequency lies inside the reported frequency bracket (slack 1e-12 relative for the oracle's
  final float conversion).
"""

from __future__ import annotations

import math
import warnings
from fractions import Fraction

import control as ct
import numpy as np
import pytest
from control_r3_oracle import ExactLoop

from aeroforge.control import exact as ex
from aeroforge.control import frequency as fr
from aeroforge.control import lti

s = ct.tf("s")


# ------------------------------------------------------------------------------------------
# integer building blocks
# ------------------------------------------------------------------------------------------
def test_charpoly_matches_numpy_on_small_integer_matrices():
    rng = np.random.default_rng(3)
    for n in range(1, 7):
        M = rng.integers(-5, 6, size=(n, n))
        got = ex.charpoly(M.tolist())
        ref = np.round(np.poly(M.astype(float))[::-1]).astype(int).tolist()
        assert got == ref  # small integers: numpy's coefficients round to the exact ones


def test_square_free_decomposition_and_isolation():
    # (x - 1)^2 (x - 2)^3 (x + 5) (2x - 3): multiplicities {1: (x+5)(2x-3), 2: x-1, 3: x-2}
    f = [1]
    for fac, k in (([-1, 1], 2), ([-2, 1], 3), ([5, 1], 1), ([-3, 2], 1)):
        for _ in range(k):
            f = ex._mul(f, fac)
    dec = {m: p for m, p in ex._sqf(f)}
    assert sorted(dec) == [1, 2, 3]
    assert dec[2] == [-1, 1] and dec[3] == [-2, 1]
    assert dec[1] == ex._normal(ex._mul([5, 1], [-3, 2]))
    roots = ex.isolate_positive(dec[1])
    assert len(roots) == 1 and roots[0].lo <= Fraction(3, 2) <= roots[0].hi
    # sqrt 2 and sqrt 3 (irrational), and the exact dyadic root 4
    g = ex._mul(ex._mul([-2, 0, 1], [-3, 0, 1]), [-4, 1])
    rs = [r.refine(Fraction(1, 1 << 60)) for r in ex.isolate_positive(g)]
    assert len(rs) == 3
    for r, x2 in zip(rs, (2, 3, None), strict=True):
        if x2 is None:
            assert r.exact and r.lo == 4
        else:
            assert r.lo * r.lo <= x2 <= r.hi * r.hi


def test_hurwitz_and_schur_against_numpy_roots():
    rng = np.random.default_rng(11)
    checked = 0
    for _ in range(300):
        deg = int(rng.integers(1, 7))
        p = rng.integers(-9, 10, size=deg + 1).tolist()
        if p[-1] == 0:
            continue
        r = np.roots(np.array(p[::-1], float))
        margin_c = np.min(np.abs(r.real))
        margin_d = np.min(np.abs(np.abs(r) - 1.0))
        if margin_c > 1e-6:  # far from the axis: binary64 roots decide correctly
            assert ex._hurwitz(p) == bool(np.all(r.real < 0)), p
            checked += 1
        if margin_d > 1e-6:
            assert ex._schur(p) == bool(np.all(np.abs(r) < 1)), p
            checked += 1
    assert checked > 300
    assert not ex._hurwitz([1, 0, 1])  # s^2 + 1: on the axis
    assert not ex._schur([1, 0, -1][::-1])  # z^2 - 1: roots at +-1
    assert not ex._schur([1, 1])  # z + 1: root at -1 (degree drop under the bilinear map)


# ------------------------------------------------------------------------------------------
# exact peaks: analytic second-order complementary sensitivity
# ------------------------------------------------------------------------------------------
@pytest.mark.parametrize("zeta", [0.3, 0.1, 1e-3, 1e-7])
def test_mt_peak_matches_analytic_second_order(zeta):
    wn = 2.0
    L = ct.ss(wn * wn / (s * (s + 2 * zeta * wn)))  # T = wn^2 / (s^2 + 2 zeta wn s + wn^2)
    m = lti.loop_margins(L)
    mt = 1.0 / (2 * zeta * math.sqrt(1 - zeta * zeta))
    assert m.method == "exact" and m.status == "ok"
    assert m.mt <= mt * (1 + 1e-12) and mt <= m.mt_upper * (1 + 1e-12), (m.mt, mt, m.mt_upper)
    assert m.mt_upper <= m.mt * (1 + 1e-9)


# ------------------------------------------------------------------------------------------
# margins: enclosures, TF input, oracle agreement
# ------------------------------------------------------------------------------------------
LOOPS = {
    "through_minus1": 6 / (s * (s + 1) * (s + 2)),
    "conditionally_stable": 30 * (s + 0.5) ** 2 / (s**3 * (s / 50 + 1)),
    "resonance": 0.01 * 100 / (s**2 + 2e-3 * 10 * s + 100),
    "discrete": ct.tf([0.4, 0.4], [1, -1.2, 0.5], 0.1),
    "tustin_pid_no_filter": ct.tf([2e-6, -2e-6 * math.exp(-0.01)],
                                  np.polymul(np.polymul([1, -1], [1, -1]), [1, 1]), 0.01),
}


@pytest.mark.parametrize("name", list(LOOPS))
def test_margins_inside_their_enclosures_and_match_oracle(name):
    L = ct.ss(LOOPS[name])
    m = lti.loop_margins(L)
    cr = lti.crossovers(L)
    assert m.method == "exact" and cr.method == "exact"
    for v, (lo, hi) in ((m.gain_margin, m.gain_margin_bounds),
                        (m.phase_margin_deg, m.phase_margin_bounds)):
        if math.isfinite(v):
            assert lo <= v <= hi and hi - lo <= 1e-9 * max(abs(v), 1.0), (v, lo, hi)
    dt = None if L.dt in (0, None) else float(L.dt)
    xo = ExactLoop.from_ss(L.A, L.B, L.C, L.D, dt).crossings()
    for kind, bounds in (("gain", cr.omega_gc_bounds), ("phase", cr.omega_pc_bounds)):
        ws = [c["w"] for c in xo[kind]]
        assert len(ws) == len(bounds), (kind, ws, bounds)
        for w, (lo, hi) in zip(ws, bounds, strict=True):
            sl = 1e-12 * max(w, 1e-300)
            assert lo - sl <= w <= hi + sl, (kind, w, lo, hi)


def test_transfer_function_input_uses_its_coefficients():
    # A TF is analysed from its own binary64 coefficients (no float TF->SS conversion); a
    # well-conditioned loop gives the same margins as its realisation to rounding level.
    G = 30 * (s + 0.5) ** 2 / (s**3 * (s / 50 + 1))
    r = fr.realisation(G)
    assert r.tf is not None and r.tf.order == 4
    a, b = lti.loop_margins(G), lti.loop_margins(ct.ss(G))
    assert a.gain_margin == pytest.approx(b.gain_margin, rel=1e-12)
    assert a.phase_margin_deg == pytest.approx(b.phase_margin_deg, rel=1e-12)


def test_degenerate_crossing_sets_are_flagged():
    for L, reason in (((s - 1) / (s + 1), "identically_one"),
                      (2 * s / (s + 1) ** 2, "tangency")):
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            m = lti.loop_margins(ct.ss(L))
        assert m.status == "unvalidated"
        assert any(f["code"] == "crossing_unresolved" and f["reason"] == reason
                   for f in m.flags)


def test_ill_posed_loop_is_flagged_not_raised():
    m = lti.loop_margins(ct.ss(-(s + 2) / (s + 1)))  # D = -1: 1 + L(inf) = 0
    assert any(f["code"] == "closed_loop_ill_posed" for f in m.flags) and m.ms == math.inf


# ------------------------------------------------------------------------------------------
# floating-point path (n > 20)
# ------------------------------------------------------------------------------------------
def _big_loop(n_extra: int, dt: float | None):
    """A 3-state loop plus ``n_extra`` uncontrollable stable states (n > 20)."""
    if dt:
        A0 = np.array([[1.0, 0, 0], [1.0, 1.0, 0], [0, 1.0, -1.0]])
        g = 2 * dt * 1e-4
        C0 = np.array([[0.0, g, g * (-1.0 - math.exp(-dt))]])
        Ax = np.diag(np.linspace(0.1, 0.5, n_extra))
    else:
        A0 = np.array([[-1.0, 0, 0], [1.0, -2.0, 0], [0, 1.0, -3.0]])
        C0 = np.array([[0.0, 0.0, 30.0]])
        Ax = np.diag(-np.linspace(1.0, 5.0, n_extra))
    A = np.block([[A0, np.zeros((3, n_extra))], [np.zeros((n_extra, 3)), Ax]])
    B = np.vstack([[[1.0], [0.0], [0.0]], np.zeros((n_extra, 1))])
    C = np.hstack([C0, np.ones((1, n_extra))])
    return ct.ss(A, B, C, 0.0, dt) if dt else ct.ss(A, B, C, 0.0)


def test_float_path_results_are_flagged_unverified():
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        m = lti.loop_margins(_big_loop(19, None))
    assert m.method == "float" and m.status == "unvalidated"
    assert any(f["code"] == "unverified" for f in m.flags)


def test_float_path_does_not_raise_with_poles_at_both_z_plus_and_minus_one():
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        m = lti.loop_margins(_big_loop(19, 0.01))
    assert m.method == "float" and m.status == "unvalidated"


def test_float_path_flags_unresolved_endpoint(monkeypatch):
    # R3-D2 on the float path: an endpoint where L is real but the side of the origin is not
    # resolved must be flagged, not dropped. Simulate an unresolvable error at z = -1.
    orig = fr.evaluate_with_error

    def blurred(A, B, C, pts):
        G, e = orig(A, B, C, pts)
        e = np.where(np.asarray(pts).ravel() == -1.0, 1e30, e)
        return G, e

    monkeypatch.setattr(fr, "evaluate_with_error", blurred)
    r = fr.realisation(ct.ss(ct.tf([1.5], [1, -0.5], 0.1)))  # L(-1) = -1 exactly
    cs = fr._float_crossings(r)
    nyq = math.pi / 0.1
    assert nyq not in cs.phase
    assert any(f["code"] == "crossing_unresolved" and f["kind"] == "phase"
               and f["interval"] == [nyq, nyq] for f in cs.flags)
