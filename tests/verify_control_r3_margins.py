"""Round-3 re-check of the margin fixes (R1-R5) against the round-3 exact oracle.

Reference values come from ``tests/control_r3_oracle.py``, an exact rational oracle written
by the round-3 re-checker. It forms the transfer function with the determinant lemma and
Hessenberg characteristic polynomials and isolates real roots by Descartes bisection. It shares
no code with the module or the earlier oracles. Before use it was checked against:
analytic loops (``2e4/(s(s+1))`` PM 0.4051406541586°, ``2/(s-1)`` PM 60° GM 1/2,
``5(s^2+4)/(s+1)^3`` GM 1.6, ``6/(s(s+1)(s+2))`` passing through -1 at sqrt 2); the round-2
oracle on 150 random loops (0 disagreements); and the R5 loop's exact Ms
1042.9138188497639 (§12 and §13 of the report).

Tolerances (expectations X1-X5, validation/reports/control-verification.md §14.1, fixed before
running):

* An exact crossing is either reported within 1e-9 relative, or it lies inside a reported
  ill-conditioned bracket or a ``crossing_unresolved`` interval of its kind. A crossing at a
  frequency the module lists in ``axis_poles`` is excluded: the module documents a 1e-10
  boundary tolerance as its convention.
* Every reported crossing's bracket contains an exact crossing of its kind.
* PM 1e-6 deg, GM 1e-9 relative, unless a flag covers it.
* Evaluation-error model: actual error <= estimate.
* H-infinity: ``value <= sup <= upper``, decided exactly (squares compared as rationals). The
  oracle's critical points are refined to 2^-90, so its own slack is 2^-100 relative.

Strict xfails name round-3 defects R3-D1 ... R3-D7 (report §14).
"""

from __future__ import annotations

import math
import warnings
from fractions import Fraction as Fr

import numpy as np
import pytest

ct = pytest.importorskip("control")

from aeroforge.control import frequency as fr  # noqa: E402
from aeroforge.control import lti  # noqa: E402
from control_r3_oracle import ExactLoop, compare, exact_peaks  # noqa: E402

s = ct.tf("s")
TOL = Fr(1, 2 ** 100)


def _ss(L):
    S = ct.ss(L)
    return S.A, S.B, S.C, S.D, (S.dt if S.dt else None)


def _quiet(f, *a):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return f(*a)


def _classify(A, B, C, D, dt):
    sys_ = ct.ss(A, B, C, D, dt if dt else 0)
    cr = _quiet(lti.crossovers, sys_)
    ex = ExactLoop.from_ss(A, B, C, D, dt).crossings()
    res = compare(cr, ex)
    ax = list(cr.axis_poles)
    res["silent"] = [x for x in res["silent"]
                     if not any(abs(x[1] - a) <= 1e-8 * max(a, 1e-300) for a in ax)]
    return res, cr, ex, sys_


def _exact_margins(ex):
    pms = [c["pm"] for c in ex["gain"]]
    gms = [c["gm"] for c in ex["phase"]]
    pm = min(pms, key=abs) if pms else math.inf
    gm = min(gms, key=lambda g: abs(math.log(g))) if gms else math.inf
    return pm, gm


# ------------------------------------------------------------------------------------------
# X1: targeted R1-R3 loops (pass)
# ------------------------------------------------------------------------------------------
def _hi_order():
    L = 1
    for k in range(10):
        L = L * (1.0 / ((s / (1 + k)) ** 2 + 2e-6 * (s / (1 + k)) + 1))
    return 0.9 * L


_Q3 = 3 ** 0.25
TARGETED = {
    # exact zeros of Im L (L through the origin on the axis), R1
    "axis_zero_k3": 3 * (s**2 + 4) / (s + 1) ** 3,
    "two_axis_zeros": 4 * (s**2 + 4) * (s**2 + 9) / (s + 1) ** 5,
    "disc_zero_at_minus1": ct.tf([0.4, 0.4], [1, -1.2, 0.5], 0.1),
    "disc_zeros_at_pm_j": ct.tf([0.7, 0, 0.7], [1, -0.5, 0.3, 0.1], 0.1),
    # Nyquist plot exactly through -1 (gain and phase crossing coincide), R2
    "through_minus1_at_sqrt2": 6 / (s * (s + 1) * (s + 2)),
    "disc_L_of_minus1_is_minus1": ct.tf([1.5], [1, -0.5], 0.1),
    # |D| -> 1, R3
    "D_1_minus_1e-15": (1 - 1e-15) * (s + 2) / (s + 1),
    "D_1_plus_2^-52": (1 + 2**-52) * (s + 1) / (s + 3),
    "D_minus_1_plus_2^-53": -(1 - 2**-53) * (s + 5) / (s + 1),
    # clustered: |L|^2 - 1 with a near-triple root (exact coefficients irrational)
    "near_triple_root": (6**0.5 * s**2 + 2 * _Q3 * s + 2**0.5) / (s + 1) ** 3,
    # lightly damped / high order / discrete near the circle
    "zeta_1e-9_band": 0.5 * (s**2 + 0.2 * s + 1) / (s**2 + 2e-9 * s + 1) / (s + 0.5),
    "disc_r_1_minus_1e-12": ct.tf([0.001], [1, -2 * (1 - 1e-12) * np.cos(0.3),
                                            (1 - 1e-12) ** 2], 0.01),
    "order20_zeta_1e-6": _hi_order(),
}


@pytest.mark.parametrize("name", list(TARGETED))
def test_targeted_loops_match_exact_oracle(name):
    res, _cr, _ex, _sys = _classify(*_ss(TARGETED[name]))
    assert not res["silent"], res
    assert not res["spurious"], res
    assert not res["inaccurate"], res


FLAGGED = {
    # tangency |L| = 1 at w = 1 (double root): not a crossing; within error -> flagged
    "tangent_2s_over_(s+1)^2": 2 * s / (s + 1) ** 2,
    # first-order all-pass, |D| = 1 exactly and c2 = 0: tail flagged
    "allpass_first_order": (s - 1) / (s + 1),
    # L passes 1e-7 relative from an axis zero: |Re L| below the error bound
    "phase_crossing_next_to_axis_zero": 5 * (s**2 + 3.0000001) / (s + 1) ** 3,
}


@pytest.mark.parametrize("name", list(FLAGGED))
def test_unresolvable_cases_are_flagged_not_hidden(name):
    res, cr, _ex, _sys = _classify(*_ss(FLAGGED[name]))
    assert not res["silent"] and not res["spurious"], res
    assert any(f["code"] == "crossing_unresolved" for f in cr.flags)


# ------------------------------------------------------------------------------------------
# X2: random adversarial families without a silent miss (pass)
# ------------------------------------------------------------------------------------------
def _modal(rng, n, dt, zeta_lo=-4):
    from scipy.linalg import block_diag
    blocks = []
    while sum(b.shape[0] for b in blocks) < n:
        if n - sum(b.shape[0] for b in blocks) >= 2 and rng.random() < 0.6:
            wn, z = 10 ** rng.uniform(-2, 2), 10 ** rng.uniform(zeta_lo, -0.1)
            sr, si = -z * wn, wn * math.sqrt(1 - z * z)
            if dt:
                a, b = math.exp(sr * dt) * math.cos(si * dt), math.exp(sr * dt) * math.sin(si * dt)
            else:
                a, b = sr, si
            blocks.append(np.array([[a, b], [-b, a]]))
        else:
            p = -10 ** rng.uniform(-2, 2)
            blocks.append(np.array([[math.exp(p * dt) if dt else p]]))
    A = block_diag(*blocks)
    n = A.shape[0]
    return (A, rng.normal(size=(n, 1)), rng.normal(size=(1, n)) * 10 ** rng.uniform(-1, 3),
            np.array([[0.0 if rng.random() < 0.7 else rng.normal() * 0.5]]), dt)


@pytest.mark.parametrize("family", ["modal", "diag_scaled", "unit_feedthrough", "high_order"])
def test_random_families_have_no_silent_miss(family):
    rng = np.random.default_rng({"modal": 51, "diag_scaled": 52, "unit_feedthrough": 53,
                                 "high_order": 54}[family])
    for i in range(30 if family != "high_order" else 4):
        dt = None if i % 2 else 0.02
        n = int(rng.integers(14, 21)) if family == "high_order" else int(rng.integers(1, 8))
        A, B, C, D, dt = _modal(rng, n, dt, zeta_lo=-8 if family == "high_order" else -4)
        if family == "diag_scaled":
            sc = 10.0 ** rng.uniform(-6, 6, A.shape[0])
            A, B, C = A * (1 / sc)[:, None] * sc[None, :], B / sc[:, None], C * sc[None, :]
        if family == "unit_feedthrough":
            k = rng.uniform(3, 15.9)
            D = np.array([[(1 + rng.choice([-1, 1]) * 10**-k) * rng.choice([-1, 1])]])
            C = C * 1e-3
        res, *_ = _classify(A, B, C, D, dt)
        assert not res["silent"] and not res["spurious"] and not res["inaccurate"], (i, res)


# ------------------------------------------------------------------------------------------
# X4 (lower side) and X3 (modal): pass
# ------------------------------------------------------------------------------------------
def test_peak_value_is_a_lower_bound_near_the_boundary():
    """Closed-loop poles at radius 1 - delta / damping delta, delta = 1e-4 ... 1e-9."""
    for dt in (None, 0.01):
        for k in (4, 6, 8, 9):
            delta = 10.0**-k
            if dt:
                p = (1 - delta) * np.exp(1j * 0.7)
                pc = np.real(np.poly([p, p.conjugate(), 0.5]))
                den = np.real(np.poly([0.9, 0.95, -0.3]))
            else:
                p = complex(-delta * 2.0, 2.0)
                pc = np.real(np.poly([p, p.conjugate(), -3.0]))
                den = np.real(np.poly([-0.5, -1.0, -4.0]))
            L = ct.tf((pc - den)[1:], den, dt if dt else 0)
            A, B, C, D, dt_ = _ss(L)
            m = _quiet(lti.loop_margins, ct.ss(A, B, C, D, dt if dt else 0))
            pk = exact_peaks(ExactLoop.from_ss(A, B, C, D, dt_))
            for name, val in (("ms", m.ms), ("mt", m.mt)):
                assert Fr(val) ** 2 <= pk[name][2] * (1 + TOL), (dt, k, name, val, pk[name][0])


def test_error_model_holds_on_modal_realisations():
    rng = np.random.default_rng(61)
    worst = 0.0
    for i in range(30):
        A, B, C, D, dt = _modal(rng, int(rng.integers(1, 8)), None if i % 2 else 0.02)
        r = fr.realisation((A, B, C, D, dt))
        ex = ExactLoop.from_ss(r.A, r.B, r.C, r.D, dt)
        w = np.geomspace(1e-3, (math.pi / dt) * 0.999 if dt else 1e3, 15)
        pts = r.points(w)
        G, e = fr.evaluate_with_error(r.A, r.B, r.C, pts)
        for p, g, ee in zip(pts, G, e, strict=True):
            worst = max(worst, abs(g - ex.G_minus_D(complex(p))) / ee)
    assert worst <= 1.0, worst


# ------------------------------------------------------------------------------------------
# confirmed defects (strict xfails)
# ------------------------------------------------------------------------------------------
def _gridonly_loop(K):
    """``L = g (z - b) / ((z - 1)^2 (z + 1))``, dt = 0.01, b = e^-0.01 (zero at s = -1).

    Near z = 1 this is ``K (s + 1) / s^2`` (g = 2 dt K), a double integrator with a lead zero,
    plus a pole exactly at z = -1. Exact cascade realisation (triangular A, eigenvalues exact).
    """
    dt, b, c = 0.01, math.exp(-0.01), -1.0
    g = 2 * dt * K
    A = np.array([[1.0, 0, 0], [1.0, 1.0, 0], [0, 1.0, c]])
    return A, np.array([[1.0], [0], [0]]), np.array([[0.0, g, g * (c - b)]]), np.array([[0.0]]), dt


@pytest.mark.xfail(strict=True, reason="defect R3-D1 (high): a discrete loop with poles at both "
                   "z = 1 and z = -1 (within 1e-8) has no Cayley centre (frequency.py:489), so no "
                   "pencil seeds; the grid starts at min(|p|)/100 (frequency.py:691) with no "
                   "gain-based lower bound. The decisive low-frequency gain crossover (PM 0.566 "
                   "deg for K = 1e-4, 0.057 deg for K = 1e-6) is missed with no flag; loop_margins "
                   "reports PM -90.0 deg, status 'ok'")
@pytest.mark.parametrize("K", [1e-6, 1e-4])
def test_r3_d1_grid_only_loop_misses_decisive_crossover(K):
    A, B, C, D, dt = _gridonly_loop(K)
    _res, _cr, ex, sys_ = _classify(A, B, C, D, dt)
    m = _quiet(lti.loop_margins, sys_)
    pm_exact, _ = _exact_margins(ex)
    assert abs(pm_exact) < 1.0  # the exact loop is nearly unstable (0.0566 / 0.566 deg)
    assert m.status == "unvalidated" or abs(m.phase_margin_deg - pm_exact) <= 1e-6


# Found by the round-3 fuzz ("similarity" family, seed 9003182): a 4-state discrete loop in a
# dense, ill-conditioned basis. Exact binary64 values (repr).
_D2_LOOP = (
    [[77190471.27659288, 129236351.02352473, 222067065.8184677, -84446940.89153531],
     [113799408.72673757, 190529184.221425, 327386546.83841807, -124497434.34640853],
     [-92799507.24209826, -155370045.21691644, -266972531.1123991, 101523388.69121377],
     [682970.3115159747, 1143215.6185496247, 1964512.5737002587, -747121.0473277103]],
    [[455285381.30052704], [672240763.0954317], [-548389072.6446311], [2871429.2255441346]],
    [[150.01148324231596, 249.90548816522175, 430.0308332548949, -163.84947697653215]],
    [[0.0]], 0.02)


@pytest.mark.xfail(strict=True, reason="defect R3-D2 (high, regression of c965490): an endpoint "
                   "phase crossover (w = 0 or Nyquist) whose sign is not verified is dropped "
                   "without a flag (frequency.py:971-978). Here L(-1) = -407.59 exactly, computed "
                   "-411.87 with error bound 22612: the decisive GM 0.002453 is lost and GM "
                   "0.000338 is reported with status 'ok' and no flags (90c89d0 gave 0.002428)")
def test_r3_d2_unverified_endpoint_crossing_dropped_silently():
    A, B, C, D, dt = (np.array(x) if isinstance(x, list) else x for x in _D2_LOOP)
    res, _cr, ex, sys_ = _classify(A, B, C, D, dt)
    m = _quiet(lti.loop_margins, sys_)
    _, gm_exact = _exact_margins(ex)
    assert gm_exact == pytest.approx(0.0024534394842009315, rel=1e-12)
    assert not res["silent"], res
    assert m.status == "unvalidated" or m.gain_margin == pytest.approx(gm_exact, rel=1e-9)


# Found by the round-3 H-infinity fuzz (seed 7100254, "stiff" family, dense realisation):
# closed-loop pair with damping ~7e-8 and fast poles at 1e4 ... 1e8 rad/s. Exact values (repr).
_D3_LOOP = (
    [[-98.80317574766579, -869.2077868433921, -520.9535720746204, 958.7578715567691,
      2545.770396564926, -1436.1844318674994, 1317.9938305042142],
     [59750.99570746283, 524450.3396069927, 315004.80747756344, -579037.9494045677,
      -1536577.7622716804, 866274.2590774565, -795548.9500518554],
     [22326.835467698318, 195993.7662298931, 117726.40570512008, -216399.15860493586,
      -574244.935045768, 323737.468917535, -297309.42108896136],
     [12691.487858630311, 111411.35646961506, 66931.1082429171, -123019.42662725286,
      -326432.45270653174, 184021.72035255763, -169004.5669107566],
     [38217.732508890556, 335464.16295530996, 201487.585442848, -370377.44402909355,
      -982868.852668606, 554114.7622223018, -508873.0730452632],
     [-13355.68238799728, -117205.16072305625, -70403.67900518586, 129408.67306453013,
      343399.3612676057, -193592.88417318865, 177790.149902694],
     [-49376.31100069071, -433392.4112467272, -260317.93037229552, 478507.5547370946,
      1269794.1626529763, -715865.1980448718, 657423.8086661965]],
    [[0.03921761320483399], [-23.690742746811054], [-8.853612617820728], [-5.032903279753046],
     [-15.153745254295478], [5.294508390664883], [19.57755276902077]],
    [[-4026248625.094969, -2015658170.6996071, -2133874603.1550493, 1058720094.0584295,
      1220084213.2918167, 1598364635.609217, -2611756669.566598]],
    [[0.0]], None)


@pytest.mark.xfail(strict=True, reason="defect R3-D3 (high): hinf_norm's 'upper' (Margins.ms_upper, "
                   "documented as a certified upper bound) is below the true peak. The level-set "
                   "test accepts a level when the float pencil shows no imaginary-axis eigenvalue "
                   "(tol 1e-6, frequency.py:1099-1101), but in a stiff dense realisation the pencil "
                   "and the pole-based initial grid miss a resonance with damping 7e-8: "
                   "Ms = 1.0, ms_upper = 1.0000000002, exact Ms = 6962.9955")
def test_r3_d3_peak_upper_bound_below_true_peak():
    A, B, C, D, dt = (np.array(x) if isinstance(x, list) else x for x in _D3_LOOP)
    m = _quiet(lti.loop_margins, ct.ss(A, B, C, D, 0))
    pk = exact_peaks(ExactLoop.from_ss(A, B, C, D, dt))
    assert pk["ms"][0] == pytest.approx(6962.9955254467495, rel=1e-12)
    assert Fr(m.ms_upper) ** 2 >= pk["ms"][2] * (1 - TOL)
    assert Fr(m.mt_upper) ** 2 >= pk["mt"][2] * (1 - TOL)


_ALLPASS = -(s - 2) / (s + 2) * (s - 3) / (s + 3)


@pytest.mark.xfail(strict=True, reason="defect R3-D4 (medium): the first-order error bound of "
                   "evaluate_with_error is not a bound: componentwise LU growth |L^||U^| >> "
                   "|pI - A| (small diagonal entry, companion form at low frequency) is not "
                   "covered by the safety factor 4. For this all-pass (|L| = 1 identically) the "
                   "actual error is 1.1e-16 against a bound of 1.0e-30 at w = 0 and 1.8e-16 "
                   "against 1.1e-16 at w = 0.0030036; wrong 'verified' signs give 338 gain "
                   "crossovers with status 'ok'")
def test_r3_d4_error_model_and_allpass_spurious_crossings():
    A, B, C, D, dt = _ss(_ALLPASS)
    r = fr.realisation((A, B, C, D, dt))
    ex = ExactLoop.from_ss(r.A, r.B, r.C, r.D, None)
    w = np.array([0.0, 0.00300357559, 0.002558924933])
    G, e = fr.evaluate_with_error(r.A, r.B, r.C, r.points(w))
    act = [abs(g - ex.G_minus_D(complex(p))) for g, p in zip(G, r.points(w), strict=True)]
    cr = _quiet(lti.crossovers, ct.ss(A, B, C, D, 0))
    assert all(a <= b for a, b in zip(act, e, strict=True)), (act, e)
    assert cr.omega_gc.size == 0 or any(f["severity"] == "error" for f in cr.flags)


@pytest.mark.xfail(strict=True, reason="defect R3-D5 (medium): loop_margins raises on valid, "
                   "closed-loop-stable inputs: (a) closed-loop damping below the 1e-10 boundary "
                   "tolerance -> hinf_norm ValueError 'pole on the stability boundary' (lti.py:578; "
                   "33/400 near-boundary fuzz loops); (b) closed-loop poles near both z = +-1 -> "
                   "ValueError 'poles at both z = 1 and z = -1'; (c) TF realisation of "
                   "(z-1)^2 (z+1) -> numpy LinAlgError in cayley (frequency.py:469: the near-z=1 "
                   "test uses raw eigenvalues 1.7e-8 away, not the N5 cluster mean)")
@pytest.mark.parametrize("case", ["near_boundary_cl", "cl_poles_near_pm1", "double_int_at_nyq"])
def test_r3_d5_loop_margins_raises_on_valid_loops(case):
    if case == "near_boundary_cl":
        L = ((2 * 5e-11 - 1) * s + 1) / (s * (s + 1))  # closed loop s^2 + 1e-10 s + 1
    elif case == "cl_poles_near_pm1":
        L = ct.ss(np.array([[1.0, 0.0], [1.0, -1.0 + 1e-9]]), np.array([[1.0], [0.0]]),
                  np.array([[0.0, 1e-11]]), 0.0, 1.0)
    else:
        L = ct.tf([2e-6, -2e-6 * math.exp(-0.01)],
                  np.polymul(np.polymul([1, -1], [1, -1]), [1, 1]), 0.01)
    m = _quiet(lti.loop_margins, L)
    assert m is not None


# similarity family, seed 9003062 (2 states, dt 0.02): exact binary64 values.
_D6_LOOP = ([[-15677.19576455845, 13939.352044421074], [-17633.947532999675, 15679.194499327785]],
            [[-321444425.3261231], [-361542511.7260097]],
            [[-61.263174711117216, 54.46857550895918]], [[0.0]], 0.02)


@pytest.mark.xfail(strict=True, reason="defect R3-D6 (low): margins are |L| / arg L evaluated in "
                   "float at the crossing with no per-margin error bar; on this ill-conditioned "
                   "2-state loop GM is off by 5.7e-5 relative while status is 'ok' and no flag is "
                   "raised (eval_error 0.52 is reported only as a loop-wide number)")
def test_r3_d6_margin_value_error_not_flagged():
    A, B, C, D, dt = (np.array(x) if isinstance(x, list) else x for x in _D6_LOOP)
    _res, _cr, ex, sys_ = _classify(A, B, C, D, dt)
    m = _quiet(lti.loop_margins, sys_)
    _, gm_exact = _exact_margins(ex)
    assert m.flags or abs(m.gain_margin / gm_exact - 1) <= 1e-9, (m.gain_margin, gm_exact)


_D7_LOOP = (
    [[11.537594881801216, 54.35791738375524, 100.05922780946129, -86.25713023072377,
      -4.777790239432045],
     [17.360649059167116, 4.421291771097868, 47.7448698225948, 2.807805925189231,
      1.5052693537244293],
     [-3.4148949747298367, -20.124193656489, -34.706613574332835, 32.340205509638146,
      1.8956252061991856],
     [10.913970594606473, -16.962305154254153, 4.297714191761759, 35.4328276045586,
      3.2315669941645786],
     [-50.346740345124, 53.09319812680037, -56.02906111337423, -118.16545301869749,
      -12.029683963838588]],
    [[-27.20253458964318], [-18.98469485084062], [8.89661225192239], [-6.232965917332079],
     [35.80375204708075]],
    [[-0.7074857131360212, -0.44513476466526486, -2.3509407892347456, 0.46825407192442936,
      -0.004695736164887368]], [[0.0]], 0.1)


@pytest.mark.xfail(strict=True, reason="defect R3-D7 (nit): DiskMargin.alpha = 1/value is rounded "
                   "to nearest, so the 'upper end' of alpha_bounds can be 1 ulp below the true "
                   "1/||S - 1/2||_inf (lti.py:426)")
def test_r3_d7_alpha_upper_end_rounding():
    A, B, C, D, dt = (np.array(x) if isinstance(x, list) else x for x in _D7_LOOP)
    m = _quiet(lti.loop_margins, ct.ss(A, B, C, D, dt))
    pk = exact_peaks(ExactLoop.from_ss(A, B, C, D, dt))
    a_hi = m.disk.alpha_bounds[1]
    assert Fr(a_hi) ** 2 * pk["s_half"][2] >= 1
