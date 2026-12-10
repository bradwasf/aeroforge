"""Independent verification of ``aeroforge.control.lti`` margins (reviewer-written).

Oracle: grid-free Hamiltonian / Rosenbrock-pencil crossover finder in
tests/control_verify_oracle.py (no python-control frequency evaluation, no grid).

Tolerances (fixed before running):
* crossover count: exact.
* crossover frequency: 1e-9 relative. Both sides refine a simple root with Brent's method to
  <= 1e-12 relative in w; 1e-9 leaves three orders of magnitude for the conditioning of
  ``|L| - 1`` / ``Im L`` at the root.
* phase margin: 1e-7 deg; gain margin: 1e-9 relative (follow from the frequency tolerance and
  |dL/dw| of the loops used, which is O(1) per rad/s).
"""

import math
import warnings

import control as ct
import numpy as np
import pytest
from aeroforge.control import autopilot
from aeroforge.control.analysis import discrete_plant, loop_at_input, prune_free_integrators
from aeroforge.control.contract import controller_statespace
from aeroforge.control.lti import crossovers, loop_margins
from control_models import lateral, longitudinal
from control_verify_oracle import (
    cayley,
    classical_margins,
    crossings,
    evaluate,
    loop_value,
)

TS = 0.02
REL_W = 1e-9


def _abcd(L):
    return (np.asarray(L.A, float), np.asarray(L.B, float), np.asarray(L.C, float),
            np.asarray(L.D, float))


def _dt(L):
    return None if L.dt in (0, None) else float(L.dt)


def _assert_same_crossings(L):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        cr = crossovers(L)
    o = crossings(*_abcd(L), _dt(L))
    gc, pc = np.sort(cr.omega_gc), np.sort(cr.omega_pc)
    assert gc.size == o["gc"].size, (gc, o["gc"])
    np.testing.assert_allclose(gc, o["gc"], rtol=REL_W)
    assert pc.size == o["pc"].size, (pc, o["pc"])
    np.testing.assert_allclose(pc, o["pc"], rtol=REL_W, atol=0)


def test_cayley_realisation_identity():
    # The oracle's discrete->continuous map must satisfy Lc(s) = Ld((1+s)/(1-s)) exactly
    # (round-off: 1e-12 relative for this conditioning).
    rng = np.random.default_rng(1)
    A = 0.3 * rng.normal(size=(5, 5))
    B, C, D = rng.normal(size=(5, 1)), rng.normal(size=(1, 5)), np.array([[0.2]])
    for s in (0.1j, 2.0j, 0.3 + 0.7j, 50j):
        z = (1 + s) / (1 - s)
        a = evaluate(*cayley(A, B, C, D), np.array([s]))[0]
        b = evaluate(A, B, C, D, np.array([z]))[0]
        assert abs(a - b) <= 1e-12 * max(abs(b), 1.0)


# --------------------------------------------------------------------------------------
# 1. the claimed python-control defect
# --------------------------------------------------------------------------------------
def _pitch_hold_loop():
    m = longitudinal()
    d = autopilot.pitch_attitude_hold(m, ts=TS)
    ctrl = controller_statespace(d.spec)
    pd = discrete_plant(prune_free_integrators(m, ["theta", "q"]), TS)
    return loop_at_input(pd, ctrl, "elevator")


def test_python_control_stability_margins_reports_spurious_crossovers():
    """Reproduces the implementer's finding independently (python-control 0.10.2).

    ``stability_margins(method='best')`` (= 'poly' here) solves polynomial equations in ``z``
    for ``|L| = 1`` and ``Im L = 0`` and accepts any root with ``||z| - 1| < eps^(1/deg)``
    (~0.04 for degree 10) **without re-evaluating L there**. The loop has five poles within
    0.022 of ``z = 1``, so the polynomial roots are perturbed by far more than that filter's
    resolution and spurious "crossovers" are returned. Verified here by evaluating ``|L|``
    (NumPy resolvent) at the returned frequencies.
    """
    L = _pitch_hold_loop()
    A, B, C, D = _abcd(L)
    _gm, _pm, _sm, wpc, wgc, _wsm = ct.stability_margins(L, returnall=True)
    mags = np.abs(loop_value(A, B, C, D, wgc, TS))
    true_gc = crossings(A, B, C, D, TS)["gc"]
    assert true_gc.size == 1 and true_gc[0] == pytest.approx(4.6021066, rel=1e-6)
    # python-control returns 4 "gain crossovers"; three are not |L| = 1 points.
    assert wgc.size == 4
    assert np.sum(np.abs(mags - 1.0) > 1e-2) == 3
    # and a "phase crossover" at 0.263 rad/s where L is not on the negative real axis.
    Lpc = loop_value(A, B, C, D, wpc, TS)
    assert abs(np.angle(Lpc[0], deg=True)) < 170.0
    # The PR's locator gets the true answer.
    m = loop_margins(L)
    o = classical_margins(A, B, C, D, TS)
    assert m.phase_margin_deg == pytest.approx(o["pm_deg"], abs=1e-7)
    assert m.gain_margin == pytest.approx(o["gm"], rel=1e-9)


# --------------------------------------------------------------------------------------
# 2. crossover locator vs grid-free oracle
# --------------------------------------------------------------------------------------
_DESIGNS = [
    (autopilot.pitch_damper, longitudinal), (autopilot.pitch_attitude_hold, longitudinal),
    (autopilot.altitude_hold, longitudinal), (autopilot.airspeed_hold_throttle, longitudinal),
    (autopilot.yaw_damper, lateral), (autopilot.roll_attitude_hold, lateral),
    (autopilot.heading_hold, lateral),
]


@pytest.mark.parametrize("fn,mdl", _DESIGNS, ids=lambda x: getattr(x, "__name__", ""))
def test_autopilot_loop_crossovers_match_oracle(fn, mdl):
    d = fn(mdl(), ts=TS)
    ctrl = controller_statespace(d.spec)
    m = mdl()
    pd = discrete_plant(prune_free_integrators(m, [c for c in ctrl.input_labels
                                                   if c in m.outputs]), TS)
    for a in ctrl.output_labels:
        if a in pd.inputs:
            _assert_same_crossings(loop_at_input(pd, ctrl, a))


s = ct.tf("s")
_ADVERSARIAL_OK = {
    # three gain crossovers (low-frequency + both sides of a zeta = 0.01 resonance)
    "three_gc_resonance": ct.ss(2 / (s + 1) * 100 / (s**2 + 0.2 * s + 100)),
    # lightly damped flexible-mode-like resonance, zeta = 1e-3, |L| > 1 band ~1 % wide
    "zeta_1e-3_resonance": ct.ss(0.01 * 100 / (s**2 + 2e-3 * 10 * s + 100)),
    # conditionally stable: two phase crossovers
    "conditionally_stable": ct.ss(30 * (s + 0.5) ** 2 / (s**3 * (s / 50 + 1))),
    # unstable open loop (one RHP pole), stable closed loop: L(0) = -2 is a crossing at w = 0
    "unstable_open_loop": ct.ss(2 / (s - 1)),
    # non-minimal realisation with a stable cancelled mode
    "non_minimal": ct.ss(ct.tf([1, 3], [1, 4, 3]) * ct.tf([5], [1, 1, 0]), ),
}


@pytest.mark.parametrize("name", list(_ADVERSARIAL_OK))
def test_adversarial_continuous_crossovers_match_oracle(name):
    _assert_same_crossings(_ADVERSARIAL_OK[name])


def test_unstable_open_loop_margins_analytic():
    # L = 2/(s-1): |L| = 1 at w = sqrt(3); arg L = -(180 - 60) deg -> PM = 60 deg.
    # L(0) = -2 on the negative real axis -> GM = 1/2 (gain reduction margin, -6.02 dB).
    # Closed loop s + 1 = 0 is stable. Tolerance 1e-9 relative (Brent to 1e-12).
    m = loop_margins(ct.ss(2 / (s - 1)))
    assert m.omega_gc == pytest.approx(math.sqrt(3), rel=1e-9)
    assert m.phase_margin_deg == pytest.approx(60.0, rel=1e-9)
    assert m.gain_margin == pytest.approx(0.5, rel=1e-9)
    assert m.omega_pc == 0.0


def test_discrete_crossover_near_nyquist():
    # L = K h/(z-1), K h = 1.99: w_gc = (2/h) asin(Kh/2) is 3.2 % below Nyquist;
    # PM = 90 deg - w h / 2 (both from |e^{j t} - 1| = 2 sin(t/2), arg = (t + pi)/2).
    h, kh = TS, 1.99
    L = ct.ss([[1.0]], [[1.0]], [[kh]], [[0.0]], dt=h)
    m = loop_margins(L)
    w = 2 / h * math.asin(kh / 2)
    assert m.omega_gc == pytest.approx(w, rel=1e-9)
    assert m.phase_margin_deg == pytest.approx(90 - math.degrees(w * h / 2), abs=1e-7)
    _assert_same_crossings(L)


def test_discrete_resonance_just_below_nyquist():
    # Lightly damped (r = 0.995) pole pair at 0.97 pi plus an integrator; checks the grid
    # end and the Nyquist endpoint logic against the oracle.
    th, r = 0.97 * math.pi, 0.995
    den = np.polymul([1, -2 * r * math.cos(th), r * r], [1, -1])
    L = ct.ss(ct.tf([0.02, 0.0], den, TS))
    _assert_same_crossings(L)


def test_hidden_unstable_mode_is_reported_unstable():
    # (s-1)/(s-1) cancellation hides an unstable mode in a non-minimal realisation; the
    # loop is internally unstable whatever the margins say, so loop_margins must not
    # report a stable delay margin.
    A = np.diag([1.0, -2.0])
    B = np.array([[0.0], [1.0]])
    C = np.array([[0.0, 3.0]])
    m = loop_margins(ct.ss(A, B, C, [[0.0]]))
    assert m.delay_margin == 0.0 and math.isinf(m.ms)


# --------------------------------------------------------------------------------------
# defects
# --------------------------------------------------------------------------------------
@pytest.mark.xfail(strict=True, reason="defect: crossovers() search range comes from pole/"
                   "zero magnitudes only (lti.py:_default_omega); a high-gain loop whose "
                   "crossover lies above 100*max|p| is missed and PM/DM are reported as inf")
def test_high_gain_crossover_outside_default_range():
    # L = K/(s(s+1)), K = 2e4: w_gc^2 = (-1 + sqrt(1 + 4K^2))/2 -> w_gc = 141.42 rad/s,
    # PM = 90 - atan(w_gc) = 0.405 deg (nearly unstable). Default range is [0.01, 100].
    K = 2e4
    w = math.sqrt((-1 + math.sqrt(1 + 4 * K * K)) / 2)
    m = loop_margins(ct.ss(K / (s * (s + 1))))
    assert m.phase_margin_deg == pytest.approx(90 - math.degrees(math.atan(w)), abs=1e-7)


@pytest.mark.xfail(strict=True, reason="defect: pure integrator loops k/s with k outside "
                   "[1e-3, 1e3] (no non-zero poles -> fixed default range) lose their "
                   "crossover; PM reported inf instead of 90 deg")
def test_low_gain_integrator_crossover():
    m = loop_margins(ct.ss(1e-4 / s))
    assert m.phase_margin_deg == pytest.approx(90.0, abs=1e-7)


@pytest.mark.xfail(strict=True, reason="defect: disk_margin() searches the same pole-based "
                   "range as crossovers(), so it misses the near-instability at 141 rad/s "
                   "and reports a large disk margin while Ms ~ 140")
def test_disk_margin_consistent_with_ms_for_high_gain_loop():
    # For skew 0, alpha = 1/sup|S - 1/2| and |S - 1/2| >= |S| - 1/2, so
    # alpha <= 1/(Ms - 1/2) (triangle inequality; independent of any range choice).
    m = loop_margins(ct.ss(2e4 / (s * (s + 1))))
    assert m.disk.alpha <= 1.0 / (m.ms - 0.5) * (1 + 1e-9)


@pytest.mark.xfail(strict=True, reason="defect (documented limitation, no warning): a |L|>1 "
                   "band narrower than the 20000-point grid spacing (zeta=1e-5 resonance) "
                   "is missed silently; PM/DM reported inf")
def test_resonance_narrower_than_grid():
    # L = a wr^2/(s^2 + 2 zeta wr s + wr^2), a = 1e-4, zeta = 1e-5: |L| > 1 only for
    # |1 - x^2| < sqrt(a^2 - 4 zeta^2), i.e. a band of relative width ~1e-4 around wr,
    # while the nearest default grid points are 2.3e-4 relative away from wr.
    L = ct.ss(1e-4 * 100 / (s**2 + 2e-5 * 10 * s + 100))
    _assert_same_crossings(L)


@pytest.mark.xfail(strict=True, reason="defect: an imaginary-axis pole of L makes Im L change "
                   "sign through infinity; Brent converges onto the pole and a spurious phase "
                   "crossover with GM ~ 1e-12 is reported")
def test_imaginary_axis_pole_not_a_phase_crossover():
    L = ct.ss((s + 2) / ((s**2 + 1) * (s + 3)))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        m = loop_margins(L)
    assert m.gain_margin > 1e-6


# --------------------------------------------------------------------------------------
# Nyquist-based stability counting vs the module's closed-loop stability verdict
# --------------------------------------------------------------------------------------
def _nyquist_closed_loop_unstable_count(L):
    """Z = P - N_ccw from the winding of 1 + L along the boundary (oracle evaluation).

    Valid for loops with no poles on the boundary (checked). The phase of 1 + L is unwrapped
    on a 4e5-point grid (continuous: +-[1e-5, 1e5] rad/s, |L| -> |D| beyond; discrete: the
    unit circle); grid adequacy is checked by requiring every phase step < 0.5 rad.
    """
    A, B, C, D = _abcd(L)
    dt = _dt(L)
    poles = np.linalg.eigvals(A)
    if dt:
        assert np.all(np.abs(np.abs(poles) - 1) > 1e-6)
        P = int(np.sum(np.abs(poles) > 1))
        th = np.linspace(-np.pi, np.pi, 400001)
        v = 1 + evaluate(A, B, C, D, np.exp(1j * th))
    else:
        assert np.all(np.abs(poles.real) > 1e-9)
        P = int(np.sum(poles.real > 0))
        w = np.geomspace(1e-5, 1e5, 200000)
        w = np.r_[-w[::-1], 0.0, w]
        v = 1 + evaluate(A, B, C, D, 1j * w)
    ph = np.unwrap(np.angle(v))
    assert np.max(np.abs(np.diff(ph))) < 0.5
    n_ccw = round((ph[-1] - ph[0]) / (2 * np.pi))
    return P - n_ccw


_NYQ = {
    "unstable_OL_K2": ct.ss(2 / (s - 1)),
    "unstable_OL_K0.5": ct.ss(0.5 / (s - 1)),
    "two_unstable_poles": ct.ss(ct.tf([10, 4], [1, -1, 6])),
    "three_gc_resonance": _ADVERSARIAL_OK["three_gc_resonance"],
    "lag_cubic_stable": ct.ss(4 / (s + 1) ** 3),
    "lag_cubic_unstable": ct.ss(12 / (s + 1) ** 3),
    "pitch_damper_discrete": None,
}


@pytest.mark.parametrize("name", list(_NYQ))
def test_stability_verdict_matches_nyquist_count(name):
    L = _NYQ[name]
    if L is None:
        m = longitudinal()
        d = autopilot.pitch_damper(m, ts=TS)
        ctrl = controller_statespace(d.spec)
        pd = discrete_plant(prune_free_integrators(m, ["q"]), TS)
        L = loop_at_input(pd, ctrl, "elevator")
    Z = _nyquist_closed_loop_unstable_count(L)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        mg = loop_margins(L)
    module_stable = math.isfinite(mg.ms)
    assert module_stable == (Z == 0), (Z, mg)


@pytest.mark.xfail(strict=True, reason="defect: a pole at z = 0 (e.g. the x_prev state of a "
                   "PID with tf = 0) maps to s = ln(0)/dt = -inf, giving zeta = NaN; "
                   "analyse().summary()['min_damping'] and robustness min_damping become NaN")
def test_deadbeat_pole_has_finite_damping():
    from aeroforge.control.analysis import analyse
    spec = {"schema": "aeroforge.controller/1", "name": "x", "base_ts": TS, "blocks": [
        {"type": "pid", "id": "p", "measured": "theta", "reference": {"channel": "cmd_theta"},
         "gains": {"kp": -2.0, "ki": -0.5, "kd": -0.3},
         "derivative": {"source": "error", "tf": 0.0}, "ts": TS, "output": "elevator"}]}
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        an = analyse(longitudinal(), spec, [("cmd_theta", "theta")])
    assert math.isfinite(an.summary()["min_damping"])


@pytest.mark.xfail(strict=True, reason="defect: analyse() silently treats a controller input "
                   "the plant does not output (typo / missing channel) as an external input, "
                   "i.e. the loop is left open; no error is raised")
def test_analyse_rejects_unknown_measured_channel():
    from aeroforge.control.analysis import analyse
    spec = {"schema": "aeroforge.controller/1", "name": "x", "base_ts": TS, "blocks": [
        {"type": "pid", "id": "p", "measured": "nz", "reference": {"channel": "cmd_theta"},
         "gains": {"kp": -2.0}, "ts": TS, "output": "elevator"}]}
    with pytest.raises(ValueError):
        analyse(longitudinal(), spec)
