"""Cross-checks of aeroforge.control.lti against independent computations.

Every reference value is an analytic formula derived in the test or an independent numerical
computation (NumPy/SciPy, not python-control). Tolerances are fixed in comments before use.
"""

import math

import control as ct
import numpy as np
import pytest
import scipy.integrate as sint
import scipy.linalg as sla
import scipy.optimize as sopt
from control_models import full, lateral, longitudinal

from aeroforge.control import lti

EPS = np.finfo(float).eps


# ----------------------------------------------------------------------------- model
def test_shape_and_name_validation():
    with pytest.raises(ValueError):
        lti.LinearModel.from_arrays(np.eye(2), np.ones((3, 1)), states=["a", "b"], inputs=["u"])
    with pytest.raises(ValueError):
        lti.LinearModel.from_arrays(np.eye(2), np.ones((2, 1)), states=["a", "a"], inputs=["u"])
    with pytest.raises(ValueError):
        lti.LinearModel.from_arrays([[np.nan]], [[1.0]], states=["a"], inputs=["u"])


def test_subsystem_extraction_is_exact_for_decoupled_model():
    f = full(coupling=0.0)
    lo, la = f.longitudinal(), f.lateral()
    # Exact copies of the blocks: bitwise equality is the only acceptable result.
    np.testing.assert_array_equal(lo.A, longitudinal().A)
    np.testing.assert_array_equal(lo.B, longitudinal().B)
    np.testing.assert_array_equal(la.A, lateral().A)
    np.testing.assert_array_equal(la.B, lateral().B)
    assert lo.states == ("V", "alpha", "q", "theta", "h")
    assert la.inputs == ("aileron", "rudder")
    assert f.coupling_ratio(lo.states) == 0.0


def test_coupling_ratio_matches_definition():
    c = 0.3
    f = full(coupling=c)
    # Only A[alpha, beta] = c couples lateral into longitudinal rows -> ratio = |c|/||A_long||_F.
    expected = c / np.linalg.norm(longitudinal().A)
    assert f.coupling_ratio(list(longitudinal().states)) == pytest.approx(expected, rel=1e-15)


# ----------------------------------------------------------------------------- TF / responses
@pytest.mark.parametrize("pair", [("theta", "elevator"), ("q", "elevator"), ("V", "throttle")])
def test_transfer_function_matches_resolvent(pair):
    m = longitudinal()
    out, inp = pair
    G = m.transfer_function(out, inp)
    i, j = m.index("output", out), m.index("input", inp)
    for s in [0.5j, 2j, 1 + 3j, 10j]:
        ref = (m.C[i] @ np.linalg.solve(s * np.eye(5) - m.A, m.B[:, j])) + m.D[i, j]
        # ss2tf forms polynomials; evaluation error grows with the condition number of the
        # resolvent. Tolerance 1e4 * eps * cond(sI - A) relative to |ref| (bound with margin).
        tol = 1e4 * EPS * np.linalg.cond(s * np.eye(5) - m.A)
        assert abs(complex(G(s)) - ref) <= tol * abs(ref)


def test_frequency_response_matches_resolvent():
    m = lateral()
    w = np.array([0.01, 0.3, 1.9, 7.0, 50.0])
    H = lti.frequency_response(m, "phi", "aileron", w)
    i, j = m.index("output", "phi"), m.index("input", "aileron")
    for wk, hk in zip(w, H, strict=True):
        M = 1j * wk * np.eye(5) - m.A
        ref = m.C[i] @ np.linalg.solve(M, m.B[:, j])
        # Both are backward-stable linear solves: error <= c * eps * cond(M) * |ref|, c = 1e3.
        assert abs(hk - ref) <= 1e3 * EPS * np.linalg.cond(M) * abs(ref)


def test_step_response_matches_van_loan_exponential():
    m = longitudinal()
    t = np.linspace(0.0, 10.0, 1001)
    _, y = lti.step_response(m, "theta", "elevator", t)
    i, j = m.index("output", "theta"), m.index("input", "elevator")
    # Exact: y(t) = C * Int_0^t e^{A tau} d tau * B = C * [expm([[A,B],[0,0]] t)]_{12}.
    M = np.zeros((6, 6))
    M[:5, :5], M[:5, 5] = m.A, m.B[:, j]
    ref = np.array([m.C[i] @ sla.expm(M * tk)[:5, 5] for tk in t])
    # python-control simulates a step exactly with ZOH; only round-off accumulates over
    # 1000 steps (~1e3 * eps * max|y|). Tolerance 1e-10 * max|y|.
    assert np.max(np.abs(y - ref)) <= 1e-10 * np.max(np.abs(ref))


def test_step_metrics_standard_second_order():
    wn, z = 2.0, 0.3
    sys = ct.tf([wn**2], [1, 2 * z * wn, wn**2])
    dt = 1e-3
    t = np.arange(0.0, 20.0, dt)
    sm = lti.step_metrics(sys, t)
    wd = wn * math.sqrt(1 - z**2)

    def y(tt):
        return 1 - np.exp(-z * wn * tt) * (np.cos(wd * tt) + z / math.sqrt(1 - z**2) * np.sin(wd * tt))

    os_ref = 100 * math.exp(-z * math.pi / math.sqrt(1 - z**2))   # analytic overshoot, %
    tp_ref = math.pi / wd                                          # analytic peak time
    tr_ref = sopt.brentq(lambda x: y(x) - 0.9, 0, tp_ref) - sopt.brentq(lambda x: y(x) - 0.1, 0, tp_ref)
    # 2 % settling: last time |y - 1| = 0.02 (dense scan of the analytic formula + Brent).
    tt = np.arange(0.0, 20.0, 1e-4)
    out = np.nonzero(np.abs(y(tt) - 1) > 0.02)[0][-1]
    ts_ref = sopt.brentq(lambda x: abs(y(x) - 1) - 0.02, tt[out], tt[out + 1])
    # step_info reads sampled data: times are quantised to the grid -> |err| <= dt (each of
    # the two rise-time crossings can be off by dt -> 2 dt). Peak value error <= 0.5 *
    # max|y''| * dt^2, with |y''| <= wn^2 (1 + z/sqrt(1-z^2)) = 5.26 -> 2.7e-6 abs = 2.7e-4 %.
    assert abs(sm.overshoot_pct - os_ref) <= 3e-4
    assert abs(sm.peak_time - tp_ref) <= dt
    assert abs(sm.rise_time - tr_ref) <= 2 * dt
    assert abs(sm.settling_time - ts_ref) <= dt
    assert sm.steady_state == pytest.approx(1.0, abs=1e-12)


# ----------------------------------------------------------------------------- margins
# Brent refinement to xtol = 1e-12 w places crossovers to ~1e-12 relative; margins depend
# smoothly on w, so 1e-9 relative is a safe bound for all analytic margin checks below.
RTOL_M = 1e-9


def test_margins_integrator_lag_loop():
    K = 2.0
    L = ct.tf([K], [1, 1, 0])  # K / (s (s + 1))
    m = lti.loop_margins(L)
    wgc = math.sqrt((-1 + math.sqrt(1 + 4 * K**2)) / 2)  # |L(j w)| = 1
    pm = 90 - math.degrees(math.atan(wgc))                # arg L = -90 - atan(w)
    assert m.omega_gc == pytest.approx(wgc, rel=RTOL_M)
    assert m.phase_margin_deg == pytest.approx(pm, rel=RTOL_M)
    assert m.delay_margin == pytest.approx(math.radians(pm) / wgc, rel=RTOL_M)
    assert math.isinf(m.gain_margin)  # phase never reaches -180 deg


def test_margins_triple_lag_loop():
    K = 4.0
    L = ct.tf([K], [1, 3, 3, 1])  # K / (s + 1)^3
    m = lti.loop_margins(L)
    # Phase crossover: 3 atan(w) = 180 deg -> w = sqrt(3); |L| = K / 8 there.
    assert m.omega_pc == pytest.approx(math.sqrt(3), rel=RTOL_M)
    assert m.gain_margin == pytest.approx(8 / K, rel=RTOL_M)
    wgc = math.sqrt(K ** (2 / 3) - 1)
    assert m.phase_margin_deg == pytest.approx(180 - 3 * math.degrees(math.atan(wgc)), rel=RTOL_M)


def test_margins_discrete_integrator_loop():
    K, h = 5.0, 0.05
    L = ct.tf([K * h], [1, -1], h)  # K h / (z - 1)
    m = lti.loop_margins(L)
    # |e^{jwh} - 1| = 2 sin(wh/2) = K h  ->  w = (2/h) asin(K h / 2)
    wgc = 2 / h * math.asin(K * h / 2)
    # arg 1/(e^{jwh}-1) = -(pi/2 + w h/2)  ->  PM = 90 deg - (w h/2) rad
    pm = 90 - math.degrees(wgc * h / 2)
    assert m.omega_gc == pytest.approx(wgc, rel=RTOL_M)
    assert m.phase_margin_deg == pytest.approx(pm, rel=RTOL_M)
    # Phase crossover only at Nyquist (z = -1): L = -K h / 2 -> GM = 2 / (K h).
    assert m.omega_pc == pytest.approx(math.pi / h, rel=1e-15)
    assert m.gain_margin == pytest.approx(2 / (K * h), rel=RTOL_M)


@pytest.mark.oracle
@pytest.mark.parametrize("L", [ct.tf([2.0], [1, 1, 0]), ct.tf([4.0], [1, 3, 3, 1]),
                               ct.tf([3.0, 3.0], [1, 4, 2, 0])])
def test_margins_agree_with_python_control_stability_margins(L):
    """Cross-check against a KNOWN-FAULTY reference.

    python-control 0.10.2 ``stability_margins`` returns spurious crossovers on lightly
    damped high-order discrete loops (docs/modules/control.md, reproducer in
    tests/test_control_margins_robust.py). It is used here only on low-order, well
    conditioned continuous loops where its polynomial roots are accurate; AeroForge never
    uses it for reported margins.
    """
    m = lti.loop_margins(L)
    gm, pm, _, wpc, wgc, _ = ct.stability_margins(L)
    # Both locate the same crossings; python-control's polynomial roots are accurate on
    # these low-order loops. 1e-6 relative covers its internal root polishing.
    assert m.phase_margin_deg == pytest.approx(pm, rel=1e-6)
    assert m.omega_gc == pytest.approx(wgc, rel=1e-6)
    if np.isfinite(gm):
        assert m.gain_margin == pytest.approx(gm, rel=1e-6)
        assert m.omega_pc == pytest.approx(wpc, rel=1e-6)
    else:
        assert math.isinf(m.gain_margin)


def _dense_peak(f, lo, hi):
    """Independent sup|f| on [lo, hi]: 2e5-point log grid + bounded refinement."""
    w = np.geomspace(lo, hi, 200_000)
    k = int(np.argmax(np.abs(f(w))))
    res = sopt.minimize_scalar(lambda x: -abs(f(np.array([x]))[0]),
                               bounds=(w[max(k - 1, 0)], w[min(k + 1, w.size - 1)]),
                               method="bounded", options={"xatol": 1e-14})
    return max(-res.fun, abs(f(w[k:k + 1])[0]))


def test_mt_ms_standard_second_order_loop():
    wn, z = 2.0, 0.3
    L = ct.tf([wn**2], [1, 2 * z * wn, 0])  # T = wn^2/(s^2 + 2 z wn s + wn^2)
    m = lti.loop_margins(L)
    mt_ref = 1 / (2 * z * math.sqrt(1 - z**2))  # resonant peak, valid for z < 1/sqrt(2)
    assert m.mt == pytest.approx(mt_ref, rel=1e-9)

    def S(w):
        s = 1j * w
        return (s**2 + 2 * z * wn * s) / (s**2 + 2 * z * wn * s + wn**2)

    ms_ref = _dense_peak(S, 1e-3, 1e3)
    # Both refine a smooth maximum with bounded minimisation; 1e-9 relative.
    assert m.ms == pytest.approx(ms_ref, rel=1e-9)


def test_disk_margin_pure_integrator():
    # L = k/s: S - T = (s - k)/(s + k) is all-pass -> |S - T|/2 = 1/2 -> alpha = 2,
    # balanced disk covers gain (0, inf) and phase +-2 atan(1) = 90 deg (Seiler et al. 2020).
    dm = lti.disk_margin(ct.tf([3.0], [1, 0]))
    assert dm.alpha == pytest.approx(2.0, rel=1e-12)
    # The exact DGM is infinite; (2 + a)/(2 - a) is singular at a = 2, so the computed value
    # is bounded below by the one implied by the alpha tolerance a >= 2 (1 - 1e-12).
    a_min = 2 * (1 - 1e-12)
    assert dm.gain_margin_db >= 20 * math.log10((2 + a_min) / (2 - a_min))
    assert dm.phase_margin_deg == pytest.approx(90.0, rel=1e-12)


def test_disk_margin_against_independent_formula():
    K = 1.0
    L = ct.tf([K], [1, 1, 0])

    def half_s_minus_t(w):
        Lw = K / ((1j * w) * (1j * w + 1))
        return (1 - Lw) / (2 * (1 + Lw))  # S - 1/2 = (S - T)/2

    alpha = 1 / _dense_peak(half_s_minus_t, 1e-3, 1e3)
    dm = lti.disk_margin(L)
    # Balanced disk (skew 0): gain factors [(2-a)/(2+a), (2+a)/(2-a)], phase 2 atan(a/2).
    assert dm.alpha == pytest.approx(alpha, rel=1e-9)
    assert dm.gain_margin_db == pytest.approx(20 * math.log10((2 + alpha) / (2 - alpha)), rel=1e-9)
    assert dm.phase_margin_deg == pytest.approx(math.degrees(2 * math.atan(alpha / 2)), rel=1e-9)
    # Disk margins are conservative w.r.t. one-at-a-time classical margins.
    m = lti.loop_margins(L)
    assert dm.phase_margin_deg <= m.phase_margin_deg


def test_crossovers_on_lightly_damped_discrete_loop_match_brute_force():
    """Regression for python-control's 'poly' margins on a high-order discrete loop."""
    from aeroforge.control import autopilot
    from aeroforge.control.analysis import discrete_plant, loop_at_input, prune_free_integrators
    from aeroforge.control.contract import controller_statespace

    d = autopilot.pitch_attitude_hold(longitudinal())
    pd = discrete_plant(prune_free_integrators(longitudinal(), ["q", "theta"]), 0.02)
    L = loop_at_input(pd, controller_statespace(d.spec), "elevator")
    cr = lti.crossovers(L)
    A, B, C, D = (np.asarray(x) for x in (L.A, L.B, L.C, L.D))
    w = np.geomspace(1e-4, math.pi / 0.02, 1_000_000)
    z = np.exp(1j * w * 0.02)
    # Independent brute force: resolvent through eigendecomposition on a 1e6-point grid.
    lam, V = np.linalg.eig(A)
    cb, vb = C @ V, np.linalg.solve(V, B)
    Lw = (cb[0][None, :] * vb[:, 0][None, :] / (z[:, None] - lam[None, :])).sum(1) + D[0, 0]
    n_gc = int(np.sum(np.diff(np.sign(np.abs(Lw) - 1)) != 0))
    assert cr.omega_gc.size == n_gc
    for wg in cr.omega_gc:
        zz = np.exp(1j * wg * 0.02)
        val = (C @ np.linalg.solve(zz * np.eye(A.shape[0]) - A, B) + D)[0, 0]
        assert abs(abs(val) - 1) <= 1e-9


# ----------------------------------------------------------------------------- structure
def test_controllability_observability_and_pbh():
    m = lti.LinearModel.from_arrays(np.diag([-1.0, -2.0, -3.0]), [[1.0], [1.0], [0.0]],
                                    [[1.0, 0.0, 0.0]], states=["a", "b", "c"], inputs=["u"],
                                    outputs=["y"])
    c, o = lti.controllability(m), lti.observability(m)
    assert (c.rank, c.full) == (2, False)
    assert np.allclose(sorted(np.real(c.uncovered_modes)), [-3.0])
    assert o.rank == 1
    assert np.allclose(sorted(np.real(o.uncovered_modes)), [-3.0, -2.0])
    assert lti.controllability(longitudinal()).full


def test_place_poles():
    m = longitudinal().subsystem(["V", "alpha", "q", "theta"], ["elevator", "throttle"])
    want = np.array([-1.0, -2.0, -3.0 + 1.0j, -3.0 - 1.0j])
    K = lti.place_poles(m, want)
    got = np.linalg.eigvals(m.A - m.B @ K)
    # Eigenvalue sensitivity of a 4x4 non-normal matrix: 1e-8 relative.
    np.testing.assert_allclose(np.sort_complex(got), np.sort_complex(want), rtol=1e-8)


@pytest.mark.parametrize("discrete", [False, True])
def test_lqr_satisfies_riccati(discrete):
    m = longitudinal().subsystem(["V", "alpha", "q", "theta"], ["elevator", "throttle"])
    if discrete:
        m = m.discretize(0.02)
    Q, R = np.diag([0.1, 10.0, 1.0, 10.0]), np.diag([1.0, 5.0])
    res = lti.lqr(m, Q, R)
    P = res.P
    A, B = m.A, m.B
    if discrete:
        G = R + B.T @ P @ B
        resid = A.T @ P @ A - P - A.T @ P @ B @ np.linalg.solve(G, B.T @ P @ A) + Q
        K_ref = np.linalg.solve(G, B.T @ P @ A)
        stable = np.all(np.abs(np.linalg.eigvals(A - B @ res.K)) < 1)
    else:
        resid = A.T @ P + P @ A - P @ B @ np.linalg.solve(R, B.T @ P) + Q
        K_ref = np.linalg.solve(R, B.T @ P)
        stable = np.all(np.linalg.eigvals(A - B @ res.K).real < 0)
    # Backward-stable Schur-based ARE solvers leave residuals ~ cond * eps * ||P||; 1e-9
    # relative to ||Q|| is ample for this well-conditioned 4-state problem.
    assert np.linalg.norm(resid) <= 1e-9 * np.linalg.norm(Q) * max(1.0, np.linalg.norm(P))
    np.testing.assert_allclose(res.K, K_ref, rtol=1e-9, atol=1e-12)
    assert stable
    assert np.all(np.linalg.eigvalsh((P + P.T) / 2) > 0)
    assert np.allclose(P, P.T, atol=1e-10 * np.linalg.norm(P))


@pytest.mark.parametrize("discrete", [False, True])
def test_lqi_gives_unit_dc_tracking(discrete):
    m = longitudinal().subsystem(["V", "alpha", "q", "theta"], ["elevator"])
    if discrete:
        m = m.discretize(0.02)
    Q = np.diag([0.01, 1.0, 1.0, 1.0, 5.0])
    res = lti.lqi(m, Q, np.eye(1), ["theta"])
    n = 4
    ct_row = m.C[m.index("output", "theta")]
    # Closed loop [x; z] with u = -Kx x - Ki z and integrator driven by r - theta.
    if discrete:
        Acl = np.block([[m.A - m.B @ res.Kx, -m.B @ res.Ki], [-m.dt * ct_row[None, :], np.eye(1)]])
        Br = np.concatenate([np.zeros(n), [m.dt]])
        x_ss = np.linalg.solve(np.eye(n + 1) - Acl, Br)
        stable = np.all(np.abs(np.linalg.eigvals(Acl)) < 1)
    else:
        Acl = np.block([[m.A - m.B @ res.Kx, -m.B @ res.Ki], [-ct_row[None, :], np.zeros((1, 1))]])
        Br = np.concatenate([np.zeros(n), [1.0]])
        x_ss = np.linalg.solve(-Acl, Br)
        stable = np.all(np.linalg.eigvals(Acl).real < 0)
    assert stable
    # Integral action forces zero steady error: DC gain r -> theta equals 1 (round-off only).
    assert ct_row @ x_ss[:n] == pytest.approx(1.0, abs=1e-10)


# ----------------------------------------------------------------------------- discretisation
def test_zoh_against_eigendecomposition_and_quadrature():
    m = lateral()
    h = 0.05
    d = m.discretize(h)
    lam, V = np.linalg.eig(m.A)
    Ad_ref = np.real(V @ np.diag(np.exp(lam * h)) @ np.linalg.inv(V))
    Bd_ref, _ = sint.quad_vec(lambda tau: sla.expm(m.A * tau) @ m.B, 0.0, h, epsabs=1e-15,
                              epsrel=1e-13)
    # Eigendecomposition error ~ cond(V) * eps; quad_vec tolerance 1e-13 relative.
    tol = max(1e3 * np.linalg.cond(V) * EPS, 1e-12)
    np.testing.assert_allclose(d.A, Ad_ref, atol=tol)
    np.testing.assert_allclose(d.B, Bd_ref, atol=1e-12)
    np.testing.assert_array_equal(d.C, m.C)
    assert d.states == m.states and d.dt == h


def test_modes_continuous_equivalent_of_discrete_poles():
    s = complex(-0.7, 2.0)
    h = 0.1
    (mode,) = lti.modes_from_poles([np.exp(s * h)], h)
    assert mode.eigenvalue == pytest.approx(s, rel=1e-14)
    assert mode.zeta == pytest.approx(0.7 / abs(s), rel=1e-14)
