"""Round-4 re-check of the exact margin path (D-041) against an independent exact oracle.

Reference values come from ``tests/control_r4_oracle.py`` (round-4 verifier). It shares no method
with ``aeroforge.control.exact`` or with the round-3 oracle: characteristic polynomials by
interpolated Bareiss determinants, real roots by Sturm sequences, stability by Hurwitz minors /
Schur-Cohn, and disputed crossings confirmed by exact resolvent solves at rational boundary
points (no transfer function involved). The oracle was checked first on analytic loops
(``2e4/(s(s+1))`` PM 0.4051406541586 deg, ``2/(s-1)`` PM 60 GM 1/2, ``5(s^2+4)/(s+1)^3`` GM 1.6,
``6/(s(s+1)(s+2))`` through -1 at sqrt 2, ``1.5/(z-0.5)`` GM 1 at Nyquist, ``0.3/(z^2-1)`` PM
81.373 deg at 1.5057 rad/s), on 180 points where its transfer function equals the resolvent
exactly, on 3000 random polynomials against numpy roots (stability) and on 400 polynomials
with known multiple roots (multiplicity parity).

Tolerances (expectations E1-E10, validation/reports/control-verification.md §16.1, fixed before
running):

* Crossing sets: equal counts; every module bracket contains the oracle's crossing
  (the oracle refines until the margin itself agrees to 2^-100 at both ends of its bracket).
* GM: the oracle's exact GM lies in the module's enclosure (no slack). PM: inside the module's
  enclosure with 1e-13 deg slack (the oracle's own ``atan2`` rounding).
* Peaks: ``value <= sup <= upper`` decided exactly (Sturm on ``g^2 V - U``).

Strict xfails name round-4 defects R4-D1 ... R4-D5 (report §16).
"""

from __future__ import annotations

import math
import warnings
from fractions import Fraction as Fr

import numpy as np
import pytest

ct = pytest.importorskip("control")

import control_r4_oracle as O  # noqa: E402
from aeroforge.control import exact as ex  # noqa: E402
from aeroforge.control import frequency as fr  # noqa: E402
from aeroforge.control import lti, robustness  # noqa: E402

s = ct.tf("s")


def _quiet(f, *a):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return f(*a)


def _abcd(L):
    S = ct.ss(L)
    return (np.asarray(S.A, float), np.asarray(S.B, float), np.asarray(S.C, float),
            float(np.asarray(S.D, float).ravel()[0]), None if S.dt in (0, None) else float(S.dt))


def _compare(sys_, o: O.Oracle) -> list[str]:
    """Module crossings / enclosures / flags vs the oracle; returns the list of mismatches."""
    cr = _quiet(lti.crossovers, sys_)
    oc = o.crossings()
    out: list[str] = []
    if cr.method != "exact":
        out.append(f"method {cr.method}")
    if len(oc["gain"]) != cr.omega_gc.size:
        out.append(f"gain count {cr.omega_gc.tolist()} vs {[c['w'] for c in oc['gain']]}")
    else:
        for j, c in enumerate(oc["gain"]):
            lo, hi = cr.omega_gc_bounds[j]
            if not lo <= c["w"] <= hi:
                out.append(f"gain bracket {lo!r},{hi!r} misses {c['w']!r}")
            plo, phi = cr.pm_bounds[j]
            sh = 360.0 * round((0.5 * (plo + phi) - c["pm"]) / 360.0)
            if not plo - 1e-13 <= c["pm"] + sh <= phi + 1e-13:
                out.append(f"PM enclosure {plo!r},{phi!r} misses {c['pm']!r}")
    if len(oc["phase"]) != cr.omega_pc.size:
        out.append(f"phase count {cr.omega_pc.tolist()} vs {[c['w'] for c in oc['phase']]}")
    else:
        for j, c in enumerate(oc["phase"]):
            lo, hi = cr.omega_pc_bounds[j]
            if not lo <= c["w"] <= hi:
                out.append(f"phase bracket {lo!r},{hi!r} misses {c['w']!r}")
            glo, ghi = cr.gm_bounds[j]
            if not Fr(glo) <= c["gm"] <= Fr(ghi):
                out.append(f"GM enclosure {glo!r},{ghi!r} misses {float(c['gm'])!r}")
    got = sorted((f["kind"], f.get("reason")) for f in cr.flags if f["code"] == "crossing_unresolved")
    const = len(o.num) <= 1 and len(o.den) <= 1
    exp = ([("gain", "identically_one")] if oc["P_zero"] and not const else []) + \
          ([("phase", "identically_real")] if oc["Q_zero"] and not const else []) + \
          [("gain", "tangency")] * len(oc["gain_tangent"]) + \
          [("phase", "tangency")] * len(oc["phase_tangent"])
    if got != sorted(exp):
        out.append(f"flags {got} vs {sorted(exp)}")
    return out


# ------------------------------------------------------------------------------------------
# E1 / E2: the two disputed verifier tests (adjudication, report §16.2)
# ------------------------------------------------------------------------------------------
def test_e1_phase_crossing_next_to_axis_zero_is_real_and_enclosed():
    # The realisation used by verify_control_r3_margins (ct.ss of the transfer function).
    A, B, C, D, _dt = _abcd(5 * (s**2 + 3.0000001) / (s + 1) ** 3)
    o = O.Oracle.from_ss(A, B, C, D)
    ph = [c for c in o.crossings()["phase"] if not c["endpoint"]]
    assert len(ph) == 1 and ph[0]["w"] == pytest.approx(math.sqrt(3), rel=1e-9)
    # Two rational points either side of sqrt 3 (below the axis zero sqrt(3.0000001)), L by an
    # exact resolvent solve: Im L changes sign, Re L < 0 at both ...
    v1, v2 = Fr(17320508070, 10**10), Fr(17320508080, 10**10)
    r1 = O.resolvent(A, B, C, D, Fr(0), v1)
    r2 = O.resolvent(A, B, C, D, Fr(0), v2)
    assert r1[0] < 0 and r2[0] < 0 and (r1[1] > 0) != (r2[1] > 0)
    # ... and (Sturm) Im L has exactly one root and Re L none in between: one transversal
    # crossing of the negative real axis, not a degenerate set.
    _P, Q, R, _V = o.PQR()
    assert O.count_roots(O.sturm_chain(O.squarefree(O.strip0(Q))), v1, v2) == 1
    assert O.count_roots(O.sturm_chain(O.squarefree(O.strip0(R))), v1, v2) == 0
    # The module's exact path reports it with a proven GM enclosure containing the exact GM.
    cr = _quiet(lti.crossovers, ct.ss(A, B, C, D))
    assert cr.method == "exact" and cr.omega_pc.size == 1
    glo, ghi = cr.gm_bounds[0]
    assert Fr(glo) <= ph[0]["gm"] <= Fr(ghi)
    assert not _compare(ct.ss(A, B, C, D), o)


def _heading_rudder_loop():
    from aeroforge.control import autopilot
    from aeroforge.control.analysis import discrete_plant, loop_at_input, prune_free_integrators
    from aeroforge.control.contract import controller_statespace
    from control_models import lateral

    d = autopilot.heading_hold(lateral(), ts=0.02)
    ctrl = controller_statespace(d.spec)
    m = lateral()
    pd = discrete_plant(prune_free_integrators(m, [c for c in ctrl.input_labels
                                                   if c in m.outputs]), 0.02)
    return loop_at_input(pd, ctrl, "rudder")


def test_e2_heading_hold_rudder_low_frequency_phase_crossing_is_real():
    L = _heading_rudder_loop()
    A, B, C, D = (np.asarray(x, float) for x in (L.A, L.B, L.C, L.D))
    o = O.Oracle.from_ss(A, B, C, D, 0.02)
    ph = o.crossings()["phase"]
    low = [c for c in ph if not c["endpoint"] and c["w"] < 1e-4]
    assert len(low) == 1 and low[0]["w"] == pytest.approx(1.9033947863235308e-08, rel=1e-9)
    # Exact unit-circle points z = (1 + jv)/(1 - jv) on either side, L by resolvent solve.
    a, _b = low[0]["v"]
    v1, v2 = Fr(float(a)) * Fr(999, 1000), Fr(float(a)) * Fr(1001, 1000)
    pts = []
    for v in (v1, v2):
        q = 1 + v * v
        pts.append(O.resolvent(A, B, C, D, (1 - v * v) / q, 2 * v / q))
    assert pts[0][0] < 0 and pts[1][0] < 0 and (pts[0][1] > 0) != (pts[1][1] > 0)
    _P, Q, R, _V = o.PQR()
    assert O.count_roots(O.sturm_chain(O.squarefree(O.strip0(Q))), v1, v2) == 1
    assert O.count_roots(O.sturm_chain(O.squarefree(O.strip0(R))), v1, v2) == 0
    # Cause: two real zeros of the exact data at z = 1 +- ~1.1e-4 (a double zero at z = 1
    # split by binary64 rounding upstream), so |L(1)| ~ 3e-17; harmless for the margins.
    assert not _compare(L, o)
    m = _quiet(lti.loop_margins, L)
    assert m.status == "ok" and m.gain_margin == pytest.approx(11.5739, rel=1e-4)


# ------------------------------------------------------------------------------------------
# E3: components of exact.py against the oracle
# ------------------------------------------------------------------------------------------
def test_e3a_berkowitz_and_transfer_function_equal_interpolation():
    rng = np.random.default_rng(4000401)
    for i in range(40):
        n = 1 + i % 20
        A = rng.normal(size=(n, n)) * 2.0 ** rng.integers(-40, 41, size=(n, n))
        B = rng.normal(size=(n, 1)) * 2.0 ** rng.integers(-40, 41, size=(n, 1))
        C = rng.normal(size=(1, n))
        if i % 5 == 0:
            A[0, 0] = 3 * 2.0 ** -1074  # subnormal entry
        D = 0.0 if i % 3 else float(rng.normal())
        Ai, _e = ex._dyadic_rows(A)
        assert ex.charpoly(Ai) == O.charpoly_interp(Ai)
        lp = ex.RationalLoop.from_ss(A, B, C, D, None)
        o = O.Oracle.from_ss(A, B, C, D)
        assert O.mul(list(lp.num), o.den) == O.mul(o.num, list(lp.den))


def test_e3b_squarefree_gcd_and_isolation():
    rng = np.random.default_rng(4000402)
    for _ in range(150):
        roots = [int(x) for x in rng.integers(-30, 31, size=int(rng.integers(1, 6)))]
        mult = [int(rng.integers(1, 4)) for _ in roots]
        p = [int(rng.integers(1, 5))]
        for r, m in zip(roots, mult, strict=True):
            for _ in range(m):
                p = O.mul(p, [-r, 1])
        p = O.mul(p, [5, 0, 1])  # complex pair
        fac = ex._sqf(p)
        prod = [1]
        for m, f in fac:
            assert len(O.squarefree(f)) == len(f)  # square-free
            for _ in range(m):
                prod = O.mul(prod, f)
        assert O.prim_pos(prod) == O.prim_pos(p)
        for i in range(len(fac)):
            for j in range(i + 1, len(fac)):
                assert len(O.pgcd(fac[i][1], fac[j][1])) == 1
        sf = O.squarefree(O.strip0(p))
        iso = ex.isolate_positive(O.strip0(sf))
        assert len(iso) == len(O.isolate(sf))
        for r in iso:
            if not r.exact:
                # one root in the open interval; an exact root found at a bisection midpoint
                # may sit on the closed end (it is reported separately and deflated from q)
                ends = (O.sgn_at(sf, r.hi) == 0)
                assert O.count_roots(O.sturm_chain(sf), r.lo, r.hi) - ends == 1


def test_e3c_routh_and_schur_against_hurwitz_minors_and_schur_cohn():
    rng = np.random.default_rng(4000403)
    special = [[1, 0, 1], [1, 1, 1, 1], [1, 0, 2, 0, 1], [4, 0, 5, 0, 1], [1, 2, 2, 1],
               [-1, 1], [1, 1], [1, 0, 1], [1, -2, 1], [1, 2, 1], [3, 0, 0, 1], [1, 0, 0, 0, 1],
               [2, 1, 2, 1, 1], [1, 3, 3, 1]]
    polys = special + [[int(c) for c in rng.integers(-6, 7, size=int(rng.integers(2, 8)))]
                       for _ in range(1500)]
    for p in polys:
        p = O.trim(p)
        if len(p) < 2:
            continue
        assert ex._hurwitz(p) == O.hurwitz_minors(p), p
        assert ex._schur(p) == O.schur_cohn(p), p


_S = ct.tf("s")
_FAMILIES = {
    "modal_cont": lambda rng, i: _modal(rng, int(rng.integers(1, 11)), None),
    "modal_disc": lambda rng, i: _modal(rng, int(rng.integers(1, 11)), 0.02),
    "pm1_poles_tf": lambda rng, i: ct.tf(rng.normal(size=int(rng.integers(1, 4))),
                                         np.real(np.poly([1.0, -1.0, *rng.uniform(-0.9, 0.9, 2)])),
                                         0.01),
    "zero_at_minus1": lambda rng, i: ct.tf(np.polymul([1, 1], rng.normal(size=2)) * 0.1,
                                           np.real(np.poly(rng.uniform(-0.95, 0.95, 4))), 0.05),
    "D_to_1": lambda rng, i: _with_d(_modal(rng, int(rng.integers(1, 7)), None, gain=1e-2),
                                     (1 + 2.0 ** -int(rng.integers(1, 53))) * rng.choice([-1, 1])),
    "axis_poles_cont": lambda rng, i: ct.tf(rng.normal(size=3),
                                            np.polymul([1, 0, float(rng.uniform(0.5, 4))],
                                                       [1, float(rng.uniform(0.5, 3)), 1])),
}


def _with_d(G, d):
    return ct.ss(G.A, G.B, G.C, float(d))


def _modal(rng, n, dt, gain=1.0):
    from scipy.linalg import block_diag
    blocks = []
    while sum(b.shape[0] for b in blocks) < n:
        if n - sum(b.shape[0] for b in blocks) >= 2 and rng.random() < 0.6:
            wn, z = 10 ** rng.uniform(-2, 2), 10 ** rng.uniform(-6, -0.05)
            sr, si = -z * wn, wn * math.sqrt(1 - z * z)
            if dt:
                a = math.exp(sr * dt) * math.cos(si * dt)
                b = math.exp(sr * dt) * math.sin(si * dt)
            else:
                a, b = sr, si
            blocks.append(np.array([[a, b], [-b, a]]))
        else:
            p = -10 ** rng.uniform(-2, 2)
            blocks.append(np.array([[math.exp(p * dt) if dt else p]]))
    A = block_diag(*blocks)
    n = A.shape[0]
    return ct.ss(A, rng.normal(size=(n, 1)), rng.normal(size=(1, n)) * gain * 10 ** rng.uniform(-1, 2),
                 0.0, dt if dt else 0)


@pytest.mark.parametrize("family", list(_FAMILIES))
def test_e3d_crossings_match_oracle(family):
    # Seeded subset of the 1010-loop campaign of §16.3 (same checks, smaller orders).
    rng = np.random.default_rng(4000410 + list(_FAMILIES).index(family))
    for i in range(8):
        L = _FAMILIES[family](rng, i)
        if isinstance(L, ct.TransferFunction):
            num, den = np.ravel(L.num[0][0]), np.ravel(L.den[0][0])
            o = O.Oracle.from_tf(num, den, None if L.dt in (0, None) else float(L.dt))
        else:
            A, B, C, D = (np.asarray(x, float) for x in (L.A, L.B, L.C, L.D))
            o = O.Oracle.from_ss(A, B, C, D, None if L.dt in (0, None) else float(L.dt))
        bad = _compare(L, o)
        assert not bad, (family, i, bad)
        r = fr.realisation(L)
        assert fr.closed_loop_stable(r) == o.closed_loop_stable()


def test_e3e_peaks_proven_on_stable_loops():
    rng = np.random.default_rng(4000420)
    checked = 0
    while checked < 12:
        L = _modal(rng, int(rng.integers(1, 9)), None if checked % 2 else 0.02, gain=0.2)
        A, B, C, D = (np.asarray(x, float) for x in (L.A, L.B, L.C, L.D))
        o = O.Oracle.from_ss(A, B, C, D, None if L.dt in (0, None) else float(L.dt))
        if not o.closed_loop_stable():
            continue
        lp = fr.realisation(L).rational()
        for kind, shift in (("S", Fr(0)), ("T", Fr(0)), ("S", Fr(-1, 2))):
            pk = ex.exact_peak(*lp.feedback_tf(kind, shift), lp.dt)
            U, V = O.peak_polys(o, *o.sensitivity_parts(kind, shift))
            assert O.attained(U, V, Fr(pk.value) ** 2)
            assert O.bound_holds(U, V, Fr(pk.upper) ** 2)
        checked += 1


# ------------------------------------------------------------------------------------------
# E5 / E6 / E7
# ------------------------------------------------------------------------------------------
DEGENERATE = {
    "gain_tangency": (2 * s / (s + 1) ** 2, ("gain", "tangency")),
    "allpass_1": ((s - 1) / (s + 1), ("gain", "identically_one")),
    "allpass_disc": (ct.tf([0.5, -1], [1, -0.5], 0.1), ("gain", "identically_one")),
    "real_k_over_s2": (3 / s**2, ("phase", "identically_real")),
    "real_ratio": ((s**2 + 1) / (s**2 + 4), ("phase", "identically_real")),
    "real_disc": (ct.tf([1, 0.5, 1], [1, 3, 1], 0.1), ("phase", "identically_real")),
    "phase_tangency": (-0.5 + (s**2 + 1) ** 2 / (s + 3) ** 5, ("phase", "tangency")),
}


@pytest.mark.parametrize("name", list(DEGENERATE))
@pytest.mark.parametrize("form", ["tf", "ss"])
def test_e5_degenerate_sets_flagged_with_reason(name, form):
    L, (kind, reason) = DEGENERATE[name]
    m = _quiet(lti.loop_margins, L if form == "tf" else ct.ss(L))
    assert m.method == "exact" and m.status == "unvalidated"
    assert any(f["code"] == "crossing_unresolved" and f["kind"] == kind
               and f.get("reason") == reason for f in m.flags)


def _order21(dt):
    rng = np.random.default_rng(4000430)
    n = 21
    A = np.diag(rng.uniform(0.1, 0.9, n)) if dt else np.diag(-10 ** rng.uniform(-1, 1, n))
    return ct.ss(A, rng.normal(size=(n, 1)), rng.normal(size=(1, n)) * 0.1, 0.0, dt if dt else 0)


@pytest.mark.parametrize("dt", [None, 0.02])
def test_e6_order_above_20_flagged_unverified(dt):
    L = _order21(dt)
    for res in (_quiet(lti.loop_margins, L), _quiet(lti.crossovers, L)):
        assert res.method == "float"
        assert any(f["code"] == "unverified" for f in res.flags)
    tf21 = ct.tf([1.0], np.real(np.poly(-np.linspace(0.5, 3, 21))))
    assert any(f["code"] == "unverified" for f in _quiet(lti.loop_margins, tf21).flags)


@pytest.mark.xfail(strict=True, reason="defect R4-D2 (medium): above 20 states, results that leave "
                   "the module through lti.disk_margin (DiskMargin has no flags/method field) or "
                   "robustness.monte_carlo (UncertaintyResult keeps margins only; every analyse() "
                   "flag, including 'unverified' and 'crossing_unresolved', is dropped) carry no "
                   "D-015 flag: a silent path for the float path")
def test_r4_d2_every_public_result_above_20_states_is_flagged():
    dm = _quiet(lti.disk_margin, _order21(None))
    assert any(f["code"] == "unverified" for f in getattr(dm, "flags", ()))
    from aeroforge.control import autopilot
    from control_models import longitudinal

    nominal = longitudinal()
    res = robustness.monte_carlo(lambda p: nominal, autopilot.pitch_attitude_hold(nominal).spec,
                                 {"k": robustness.Uniform(0.9, 1.1)}, n=1, seed=1)
    assert hasattr(res, "flags") or hasattr(res, "status")


def test_e7_no_raise_on_near_boundary_stable_loops():
    rng = np.random.default_rng(4000440)
    for i in range(40):
        dt = None if i % 2 else 0.02
        n = int(rng.integers(2, 13))
        r = []
        while len(r) < n:
            if n - len(r) >= 2:
                if dt:
                    rad, ang = 1 - 10 ** rng.uniform(-12, -6), rng.uniform(0.01, 3.1)
                    r += [rad * np.exp(1j * ang), rad * np.exp(-1j * ang)]
                else:
                    wn, z = 10 ** rng.uniform(-1, 1), 10 ** rng.uniform(-12, -6)
                    r += [complex(-z * wn, wn), complex(-z * wn, -wn)]
            else:
                r.append(rng.uniform(-0.9, 0.9) if dt else -10 ** rng.uniform(-1, 1))
        cl = np.real(np.poly(r))
        den = np.real(np.poly(rng.uniform(-0.9, 0.9, n) if dt else -10 ** rng.uniform(-1, 1, n)))
        L = ct.tf((cl - den)[1:], den, dt if dt else 0)
        for sys_ in (L, ct.ss(L)):
            m = _quiet(lti.loop_margins, sys_)
            assert "peak_failed" not in [f["code"] for f in m.flags]  # exact path: no float peak
    m = _quiet(lti.loop_margins, ct.ss([[-1.0]], [[1.0]], [[1.0]], [[-1.0]]))
    assert [f["code"] for f in m.flags] == ["closed_loop_ill_posed"]


def test_r3_n3_round2_r4_loop_agrees_without_the_warning_disjunct():
    # verify_control_recheck_margins.test_r4_ill_conditioned_realisation_is_flagged passes if
    # the counts agree OR any warning mentions "condition". On the exact path the counts must
    # agree by themselves, and nothing may be flagged.
    num = [4.822679925613544, -23.90746147672677, 47.403694476271, -46.993113232973364,
           23.291589316183053, -4.617389008367435]
    den = [1.0, -5.997451305154103, 14.987582225765774, -19.97581580907634,
           14.976467129624982, -5.988559209313424, 0.997776968153128]
    S = ct.ss(ct.tf(num, den, 0.01))
    o = O.Oracle.from_ss(S.A, S.B, S.C, S.D, 0.01)
    assert not _compare(S, o)
    with warnings.catch_warnings(record=True) as rec:
        warnings.simplefilter("always")
        lti.crossovers(S)
    assert not any("condition" in str(w.message) for w in rec)


# ------------------------------------------------------------------------------------------
# round-4 defects
# ------------------------------------------------------------------------------------------
@pytest.mark.xfail(strict=True, reason="defect R4-D1 (high): exact_peak starts from best = U(0)/V(0) "
                   "(0 when L has a pole at z = 1 / s = 0) and the x -> inf limit (0 when the "
                   "boundary polynomial of P drops degree, a pole at z = -1). Float pole hints are "
                   "skipped for real closed-loop poles (angle 0 or pi). Then lev = best * grow = 0, "
                   "Pg = -U has no sign variation, and 0 is returned as a 'proven' upper bound "
                   "(exact.py:1088-1114): Ms = ms_upper = 0.0 with status 'ok'. True Ms = 2/1.8")
def test_r4_d1_peak_upper_bound_zero_for_real_closed_loop_poles():
    # L = 0.2/(z^2 - 1), ts 0.1: closed loop z^2 - 0.8, poles +-0.894 (stable).
    # S = (z^2 - 1)/(z^2 - 0.8); with u = z^2 on the unit circle |S| = |u - 1|/|u - 0.8| is
    # largest at u = -1: Ms = 2/1.8 (analytic).
    m = _quiet(lti.loop_margins, ct.tf([0.2], [1, 0, -1], 0.1))
    assert m.ms <= 2 / 1.8 <= m.ms_upper


@pytest.mark.xfail(strict=True, reason="defect R4-D3 (medium): fixed iteration caps raise instead of "
                   "flagging: _gm_enclosure stops after 400 bisections and then reads unbound "
                   "'glo' (UnboundLocalError, exact.py:905-917); _sign_near raises ArithmeticError "
                   "after 4000 (exact.py:507-514). loop_margins raises on valid loops: 6 modes, "
                   "damping 2^-40, clustered within 2^-40 (n = 12), and a phase crossing within "
                   "2^-600 of an imaginary-axis pole")
@pytest.mark.parametrize("case", ["cluster", "near_axis_pole"])
def test_r4_d3_iteration_caps_raise_on_valid_loops(case):
    from scipy.linalg import block_diag
    if case == "cluster":
        rng = np.random.default_rng(0)
        blocks = []
        for k in range(6):
            wk, z = 1 + k * 2.0 ** -40, 2.0 ** -40
            blocks.append(np.array([[-z * wk, wk], [-wk, -z * wk]]))
        L = ct.ss(block_diag(*blocks), rng.normal(size=(12, 1)),
                  rng.normal(size=(1, 12)) * 2.0 ** -40, 0.0)
    else:
        a = 2.0 ** -300  # s^2 + 3 + a^2 from a 3-state block, in series with 5/(s+1)^3
        G = ct.ss(np.array([[0.0, -1.0, 0.0], [3.0, 0.0, a], [0.0, -a, -1.0]]),
                  np.array([[1.0], [0.0], [0.0]]), np.array([[0.0, 1.0, 0.0]]), 0.0)
        L = ct.series(G, ct.ss(5.0 / (s + 1) ** 3))
    m = _quiet(lti.loop_margins, L)  # must not raise (R3-D5 contract)
    assert m.method == "exact"


@pytest.mark.xfail(strict=True, reason="defect R4-D4 (medium): the directed-rounding helpers convert "
                   "to float first (exact.py:520-569): sqrt_down/sqrt_up(q) return inf for "
                   "q > DBL_MAX although sqrt(q) is representable, and f_down returns inf (not "
                   "DBL_MAX) as a lower bound. A gain crossover above 1.34e154 rad/s or a peak above "
                   "1.34e154 raises OverflowError (Fraction(inf)) in loop_margins; a peak value of "
                   "inf would be a false 'proven lower bound'")
@pytest.mark.parametrize("case", ["crossover_1e155", "peak_1e156", "helpers"])
def test_r4_d4_overflow_in_directed_rounding(case):
    if case == "helpers":
        assert ex.sqrt_down(Fr(10**320)) <= 1e160 <= ex.sqrt_up(Fr(10**320))
        assert math.isfinite(ex.f_down(Fr(10**400)))
        return
    if case == "crossover_1e155":
        L = 1e155 / (s + 1)
    else:  # closed-loop damping 1e-160: |S| peaks near 5e156 (finite in binary64)
        L = ct.ss(np.array([[0.0, 1.0], [-1.0, -2e-160]]), np.array([[0.0], [1.0]]),
                  np.array([[1e-3, 0.0]]), 0.0)
    m = _quiet(lti.loop_margins, L)
    assert math.isfinite(m.phase_margin_deg) or math.isfinite(m.ms)


@pytest.mark.xfail(strict=True, reason="defect R4-D5 (low): the exact transfer function is formed "
                   "from the *balanced* matrices (frequency.realisation, matrix_balance by powers of "
                   "two), which is exact only without underflow/overflow. Here B/s underflows to "
                   "0.0, so the exact path analyses another system: two gain crossovers (PM 180, "
                   "status 'ok') where the data handed in has none")
def test_r4_d5_balancing_underflow_changes_the_data():
    from scipy.linalg import block_diag
    main = ct.parallel(ct.ss(2 * s / (s + 1) ** 2),
                       ct.ss(np.array([[-1.0]]), np.array([[2.0**-500]]), np.array([[2.0**-500]]),
                             0.0))
    A = block_diag(np.asarray(main.A), np.array([[-1.0, 2.0**600], [2.0**-600, -2.0]]))
    B = np.vstack([np.asarray(main.B), [[2.0**-1022], [0.0]]])
    C = np.hstack([np.asarray(main.C), [[-(2.0**300), 0.0]]])
    o = O.Oracle.from_ss(A, B, C, 0.0)
    assert o.crossings()["gain"] == []  # the data handed in: |L| < 1 everywhere
    lp = fr.realisation((A, B, C, 0.0, None)).rational()
    assert O.mul(list(lp.num), o.den) == O.mul(o.num, list(lp.den))
