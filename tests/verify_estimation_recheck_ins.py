# ruff: noqa: RUF001, RUF002, RUF003
"""Independent re-check of the GNSS/INS fixes D1, D4, D5 (deterministic part) and D6–D9.

All expectations and tolerances below were written before the first run.

D1 — discrete Gauss–Markov propagation (re-derived)
---------------------------------------------------
Noise-free GM bias ``ḃ = −b/τ`` ⇒ ``b(t_k + s) = b_k e^{−s/τ}``, so ``b_{k+1} = e^{−Δt/τ} b_k`` is the
exact transition (no truncation error). The mechanisation integrates ``ω_m − b`` and
``C(q)(f_m − b_a)``; with the bias evaluated at both ends of the step the trapezoid has local
error O(Δt³) ⇒ global O(Δt²). Holding ``b_k`` over the step (pre-fix) makes the integrand error
``b_k − b(t) = O(s/τ)``, a local O(Δt²), global O(Δt) error.
Error-state consistency: the filter's ``Φ = exp(F(t_mid) Δt)`` and the Jacobian ``J`` of the
discrete mechanisation (w.r.t. the error state, same IMU samples) both approximate the
continuous transition matrix with local error O(Δt³), hence ``‖Φ − J‖`` must scale as Δt³ —
including the bias columns, which is where a start-of-step/mid-step bias mismatch would show
as O(Δt²).

Checks:
* nominal mechanisation vs DOP853 (rtol = atol = 1e-12) of the continuous kinematics with a
  decaying bias, Δt ∈ {0.04, 0.02, 0.01}: observed global order of position and attitude error
  ∈ [1.8, 2.2] (±10 % of 2: the asymptotic regime is reached when successive ratios agree);
  the pre-fix scheme reconstructed in the test must show order ∈ [0.8, 1.2] (harness control);
* ``‖Φ − J_FD‖_max`` local order ∈ [2.6, 3.4] for τ = 1 s and τ = ∞ (central differences,
  δ = 1e-6: FD error ≈ 1e-9 ≪ the measured mismatch, checked by a 10× margin);
* τ = ∞: ``strapdown_step`` and one filter propagation are bit-for-bit equal to the pre-fix
  formulas (copied verbatim below from commit 5c9d3b5).

D4 — transactional delayed update: an exception injected at *every* elementary call of a
delayed update (each ``kalman_gain``, ``joseph_update``, ``strapdown_step`` and discretisation
call, in turn) must leave state, covariance, time, every stored epoch (time, prior, P prior,
IMU data, measurement list), the rejection log and the drop counter bit-identical, and a
subsequent clean retry must give exactly the result of an undisturbed filter.

D5 — gate: per measurement type the threshold is ``χ²_{0.9999}(m)`` with m = 3, 3, 1, 1, 1
(position, velocity, altitude, heading, airspeed); the NIS equals an independent
``yᵀ (H P Hᵀ + R)⁻¹ y``; a gross outlier is rejected with the state bit-identical; a heading
residual across ±π is wrapped and accepted. The documented truncation effect
``1 − F_{m+2}(q)/p`` is recomputed by quadrature of ``x·f_m(x)`` on [0, q].
"""

from __future__ import annotations

import copy
from dataclasses import replace

import numpy as np
import pytest
import scipy.integrate as si
from aeroforge.estimation import (
    AirspeedMeasurement,
    AltitudeMeasurement,
    CovarianceError,
    GnssInsEskf,
    HeadingMeasurement,
    InertialSensorParams,
    InsNoise,
    NavState,
    PositionMeasurement,
    VelocityMeasurement,
    strapdown_step,
    van_loan,
    van_loan_bounded,
)
from aeroforge.estimation import ins as ins_mod
from aeroforge.estimation._linalg import symmetrize
from aeroforge.estimation.ins import error_dynamics
from aeroforge.estimation.quaternion import (
    euler_from_quat,
    quat_conj,
    quat_exp,
    quat_from_euler,
    quat_log,
    quat_mul,
    quat_normalize,
    quat_to_dcm,
)
from aeroforge.estimation.sensors import STANDARD_GRAVITY
from scipy import stats

G_N = np.array([0.0, 0.0, STANDARD_GRAVITY])


# --- D1: nominal mechanisation order against a continuous-time oracle ------------------------

TAU_G, TAU_A = 4.0, 3.0
BG0 = np.array([0.02, -0.015, 0.01])  # rad/s
BA0 = np.array([0.4, -0.3, 0.2])  # m/s²
Q0 = quat_from_euler(0.1, -0.05, 0.8)
V0 = np.array([20.0, 1.0, -0.5])
T_END = 8.0


def _omega(t):
    return np.array([0.3 * np.sin(0.7 * t), 0.2 * np.cos(0.5 * t), 0.25 + 0.1 * np.sin(0.3 * t)])


def _force(t):
    return np.array([2.0 + np.sin(0.4 * t), 0.5 * np.cos(0.9 * t), -9.8 + 0.3 * np.sin(1.1 * t)])


def _truth_at_end(rtol=1e-12):
    def rhs(t, y):
        q = y[6:10]
        qd = 0.5 * quat_mul(q, np.r_[0.0, _omega(t)])
        vd = quat_to_dcm(q) @ _force(t) + G_N
        return np.r_[y[3:6], vd, qd]

    sol = si.solve_ivp(
        rhs, (0.0, T_END), np.r_[np.zeros(3), V0, Q0], method="DOP853", rtol=rtol, atol=rtol
    )
    y = sol.y[:, -1]
    return y[0:3], quat_normalize(y[6:10])


def _mechanise(dt, scheme):
    n = round(T_END / dt)
    s = NavState(np.zeros(3), V0.copy(), Q0.copy(), BG0.copy(), BA0.copy())
    for k in range(n):
        t0, t1 = k * dt, (k + 1) * dt
        g0 = _omega(t0) + BG0 * np.exp(-t0 / TAU_G)
        g1 = _omega(t1) + BG0 * np.exp(-t1 / TAU_G)
        a0 = _force(t0) + BA0 * np.exp(-t0 / TAU_A)
        a1 = _force(t1) + BA0 * np.exp(-t1 / TAU_A)
        if scheme == "fixed":
            s = strapdown_step(s, g0, a0, g1, a1, dt, STANDARD_GRAVITY, TAU_G, TAU_A)
        else:  # pre-fix: hold the start-of-step bias, decay it afterwards
            s = strapdown_step(s, g0, a0, g1, a1, dt, STANDARD_GRAVITY)
            s = replace(s, bg=s.bg * np.exp(-dt / TAU_G), ba=s.ba * np.exp(-dt / TAU_A))
    return s


@pytest.mark.parametrize(("scheme", "lo", "hi"), [("fixed", 1.8, 2.2), ("prefix", 0.8, 1.2)])
def test_gm_mechanisation_global_order_against_ode_oracle(scheme, lo, hi):
    p_ref, q_ref = _truth_at_end()
    p_ref2, _ = _truth_at_end(1e-10)
    ep, eq = [], []
    for dt in (0.04, 0.02, 0.01):
        s = _mechanise(dt, scheme)
        ep.append(float(np.linalg.norm(s.p - p_ref)))
        eq.append(float(np.linalg.norm(quat_log(quat_mul(quat_conj(s.q), q_ref)))))
    # Oracle accuracy: changing its tolerance 100× must move it ≪ the smallest scheme error.
    assert np.linalg.norm(p_ref - p_ref2) < 1e-3 * min(ep)
    op = np.log2(np.array(ep[:-1]) / np.array(ep[1:]))
    oq = np.log2(np.array(eq[:-1]) / np.array(eq[1:]))
    print(f"\n{scheme}: pos err {np.array(ep)} order {op}; att err {np.array(eq)} order {oq}")
    assert np.all((op >= lo) & (op <= hi))
    assert np.all((oq >= lo) & (oq <= hi))


# --- D1: filter Φ vs Jacobian of the discrete mechanisation ----------------------------------


def _phi_and_fd_jacobian(dt, tau):
    noise = InsNoise(1e-3, 1e-3, 1e-5, 1e-4, gyro_bias_tau=tau, accel_bias_tau=tau)
    s = NavState(
        np.zeros(3),
        np.array([20.0, 1.0, -0.5]),
        quat_from_euler(0.2, -0.1, 1.0),
        np.array([0.05, -0.03, 0.02]),
        np.array([0.5, -0.4, 0.3]),
    )
    w0, wd = np.array([0.8, -0.5, 0.6]), np.array([0.5, 0.3, -0.4])
    f0, fd = np.array([5.0, 3.0, -9.8]), np.array([2.0, -1.0, 0.5])
    g0, g1, a0, a1 = w0, w0 + wd * dt, f0, f0 + fd * dt
    filt = GnssInsEskf(s, np.eye(15), noise, gate_probability=None)
    captured = {}

    def disc(f, qc, h, g):
        res = van_loan_bounded(f, qc, h, g)  # the filter's hook returns this since D-035 round 2
        captured["phi"] = res.phi
        return res

    filt._disc = disc
    filt.propagate(g0, a0, g1, a1, dt)

    def step(x):
        return strapdown_step(x, g0, a0, g1, a1, dt, STANDARD_GRAVITY, tau, tau)

    s1 = step(s)
    d = 1e-6
    j = np.empty((15, 15))
    for i in range(15):
        e = np.zeros(15)
        e[i] = d
        j[:, i] = (s1.error_to(step(s.inject(e))) - s1.error_to(step(s.inject(-e)))) / (2 * d)
    return captured["phi"], j


@pytest.mark.parametrize("tau", [1.0, np.inf])
def test_filter_transition_matches_jacobian_of_discrete_mechanisation(tau):
    errs, bias_errs = [], []
    for dt in (0.04, 0.02, 0.01):
        phi, j = _phi_and_fd_jacobian(dt, tau)
        errs.append(float(np.max(np.abs(phi - j))))
        bias_errs.append(float(np.max(np.abs(phi[:, 9:15] - j[:, 9:15]))))
    order = np.log2(np.array(errs[:-1]) / np.array(errs[1:]))
    border = np.log2(np.array(bias_errs[:-1]) / np.array(bias_errs[1:]))
    print(f"\nτ={tau}: max|Φ−J| {np.array(errs)} order {order}; bias cols {bias_errs} {border}")
    assert errs[-1] > 10 * 1e-8  # well above the FD error (≈ 1e-9)
    assert np.all((order >= 2.6) & (order <= 3.4))
    if np.isfinite(tau):
        assert np.all((border >= 2.6) & (border <= 3.4))


def test_prefix_scheme_control_shows_second_order_local_mismatch():
    """Harness control: the pre-fix pair (F at the start-of-step bias; held bias, decayed after
    the step) must give a local Φ − J mismatch of order 2 (∈ [1.6, 2.4]), so the order-3
    acceptance above does discriminate the D1 defect."""
    tau = 1.0
    noise = InsNoise(1e-3, 1e-3, 1e-5, 1e-4, gyro_bias_tau=tau, accel_bias_tau=tau)
    s = NavState(
        np.zeros(3),
        np.array([20.0, 1.0, -0.5]),
        quat_from_euler(0.2, -0.1, 1.0),
        np.array([0.05, -0.03, 0.02]),
        np.array([0.5, -0.4, 0.3]),
    )
    errs = []
    for dt in (0.04, 0.02, 0.01):
        w0, wd = np.array([0.8, -0.5, 0.6]), np.array([0.5, 0.3, -0.4])
        f0, fd = np.array([5.0, 3.0, -9.8]), np.array([2.0, -1.0, 0.5])
        g0, g1, a0, a1 = w0, w0 + wd * dt, f0, f0 + fd * dt
        gm, am = 0.5 * (g0 + g1), 0.5 * (a0 + a1)
        qm = quat_normalize(quat_mul(s.q, quat_exp((gm - s.bg) * (0.5 * dt))))
        f, gg, qc = error_dynamics(replace(s, q=qm), gm, am, noise)
        phi = van_loan(f, qc, dt, gg)[0]

        def step(x, g0=g0, a0=a0, g1=g1, a1=a1, dt=dt):
            y = strapdown_step(x, g0, a0, g1, a1, dt)
            return replace(y, bg=y.bg * np.exp(-dt / tau), ba=y.ba * np.exp(-dt / tau))

        s1, d, j = step(s), 1e-6, np.empty((15, 15))
        for i in range(15):
            e = np.zeros(15)
            e[i] = d
            j[:, i] = (s1.error_to(step(s.inject(e))) - s1.error_to(step(s.inject(-e)))) / (2 * d)
        errs.append(float(np.max(np.abs(phi - j))))
    order = np.log2(np.array(errs[:-1]) / np.array(errs[1:]))
    print(f"\npre-fix control: max|Φ−J| {np.array(errs)} order {order}")
    assert np.all((order >= 1.6) & (order <= 2.4))


# --- D1: τ = ∞ bit-for-bit unchanged ---------------------------------------------------------


def _prefix_strapdown(s, gyro0, accel0, gyro1, accel1, dt, g=STANDARD_GRAVITY):
    """Verbatim arithmetic of ``strapdown_step`` at commit 5c9d3b5."""
    gn = np.array([0.0, 0.0, g])
    w = 0.5 * (gyro0 + gyro1) - s.bg
    q1 = quat_normalize(quat_mul(s.q, quat_exp(w * dt)))
    a0 = quat_to_dcm(s.q) @ (accel0 - s.ba) + gn
    a1 = quat_to_dcm(q1) @ (accel1 - s.ba) + gn
    v1 = s.v + 0.5 * (a0 + a1) * dt
    p1 = s.p + 0.5 * (s.v + v1) * dt
    return NavState(p1, v1, q1, s.bg.copy(), s.ba.copy())


def _prefix_propagate(s, p, imu, noise, g=STANDARD_GRAVITY):
    """Verbatim arithmetic of ``GnssInsEskf._propagate`` at 5c9d3b5 for τ = ∞ (the GM decay
    branch is skipped there for infinite τ)."""
    g0, a0, g1, a1, dt = imu
    gyro_mid = 0.5 * (g0 + g1)
    accel_mid = 0.5 * (a0 + a1)
    q_mid = quat_normalize(quat_mul(s.q, quat_exp((gyro_mid - s.bg) * (0.5 * dt))))
    f, gm, qc = error_dynamics(replace(s, q=q_mid), gyro_mid, accel_mid, noise)
    phi, qd = van_loan(f, qc, dt, gm)
    s1 = _prefix_strapdown(s, g0, a0, g1, a1, dt, g)
    return s1, symmetrize(phi @ p @ phi.T + qd)


def test_random_walk_bias_path_is_bit_identical_to_prefix_formulas():
    rng = np.random.default_rng(11)
    for _ in range(500):
        s = NavState(
            rng.standard_normal(3) * 100,
            rng.standard_normal(3) * 30,
            quat_normalize(rng.standard_normal(4)),
            rng.standard_normal(3) * 1e-2,
            rng.standard_normal(3) * 0.3,
        )
        args = (*(rng.standard_normal(3) for _ in range(4)), float(rng.uniform(1e-3, 0.1)))
        a, b = strapdown_step(s, *args), _prefix_strapdown(s, *args)
        for fld in ("p", "v", "q", "bg", "ba"):
            assert np.array_equal(getattr(a, fld), getattr(b, fld)), fld
    noise = InsNoise(1e-3, 2e-3, 1e-5, 1e-4)
    s = NavState(
        np.zeros(3),
        np.array([20.0, 0, 0]),
        quat_from_euler(0.1, 0.2, 0.3),
        np.full(3, 1e-3),
        np.full(3, 0.05),
    )
    p0 = np.diag(
        np.r_[
            np.full(3, 4.0), np.full(3, 0.1), np.full(3, 1e-3), np.full(3, 1e-6), np.full(3, 1e-2)
        ]
    )
    f = GnssInsEskf(s, p0, noise, gate_probability=None)
    ref_s, ref_p = s, p0
    for _ in range(200):
        imu = (
            rng.standard_normal(3) * 0.2,
            rng.standard_normal(3) + np.array([0, 0, -9.8]),
            rng.standard_normal(3) * 0.2,
            rng.standard_normal(3) + np.array([0, 0, -9.8]),
            0.01,
        )
        f.propagate(*imu)
        ref_s, ref_p = _prefix_propagate(ref_s, ref_p, imu, noise)
    assert np.array_equal(f.P, ref_p)
    for fld in ("p", "v", "q", "bg", "ba"):
        assert np.array_equal(getattr(f.state, fld), getattr(ref_s, fld)), fld


# --- D4: failure injection at every elementary step of a delayed update ------------------------

DT = 0.01
GYRO = np.array([0.01, 0.02, 0.03])
ACC = np.array([0.1, 0.0, -STANDARD_GRAVITY])


class _Injected(RuntimeError):
    pass


def _p_at(f, t):
    """Nominal position stored at the epoch ``t`` (a delayed measurement must be consistent with
    the state at its time of validity, not with the current state)."""
    return next(e.prior.p for e in f._epochs if abs(e.t - t) < 1e-9)


def _history_filter():
    s = NavState(np.zeros(3), np.array([20.0, 0, 0]), np.array([1.0, 0, 0, 0]))
    noise = InsNoise(1e-3, 1e-3, 1e-5, 1e-4, gyro_bias_tau=50.0, accel_bias_tau=np.inf)
    f = GnssInsEskf(s, np.eye(15) * 1e-2, noise, history=1.0)
    for k in range(1, 61):
        f.propagate(GYRO, ACC, GYRO, ACC, DT)
        if k % 10 == 0:
            f.update(PositionMeasurement(f.state.p + 0.1, np.eye(3)))
            f.update(VelocityMeasurement(f.state.v - 0.01, 0.01 * np.eye(3)))
        if k == 45:
            assert f.update(PositionMeasurement(_p_at(f, 0.35), np.eye(3)), t_valid=0.35).accepted
    return f


def _snapshot(f):
    return copy.deepcopy(
        (
            f.t,
            f.state,
            f.P,
            [(e.t, e.prior, e.p_prior, e.imu, e.measurements) for e in f._epochs],
            f.rejections,
            f.dropped_measurements,
        )
    )


def _same(a, b):
    """Recursive bit-identity of snapshots (arrays via array_equal, dataclasses by fields)."""
    if isinstance(a, np.ndarray):
        return isinstance(b, np.ndarray) and a.shape == b.shape and np.array_equal(a, b)
    if isinstance(a, (list, tuple)):
        return type(a) is type(b) and len(a) == len(b) and all(map(_same, a, b))
    if hasattr(a, "__dataclass_fields__"):
        return type(a) is type(b) and all(
            _same(getattr(a, k), getattr(b, k)) for k in a.__dataclass_fields__
        )
    if isinstance(a, float) and np.isnan(a):
        return isinstance(b, float) and np.isnan(b)
    return a == b


def _instrument(f, monkeypatch, fail_at):
    counter = {"n": 0}

    def wrap(fn):
        def inner(*a, **k):
            i = counter["n"]
            counter["n"] += 1
            if i == fail_at:
                raise _Injected(f"call {i}")
            return fn(*a, **k)

        return inner

    for name in ("kalman_gain", "joseph_update", "strapdown_step"):
        monkeypatch.setattr(ins_mod, name, wrap(getattr(ins_mod, name)))
    f._disc = wrap(f._disc)
    return counter


def test_delayed_update_is_transactional_under_failure_at_every_step(monkeypatch):
    base = _history_filter()
    t_valid = 0.2
    meas = PositionMeasurement(_p_at(base, t_valid) + 0.2, np.eye(3))
    # Dry run: count elementary calls and record the undisturbed result.
    dry = copy.deepcopy(base)
    with monkeypatch.context() as m:
        n_calls = _instrument(dry, m, fail_at=-1)
        res_ref = dry.update(meas, t_valid=t_valid)
    n = n_calls["n"]
    assert res_ref.accepted and n > 40  # 40 replayed IMU steps + updates
    ref_after = _snapshot(dry)
    before = _snapshot(base)
    for i in range(n):
        f = copy.deepcopy(base)
        disc = f._disc
        with monkeypatch.context() as m:
            _instrument(f, m, fail_at=i)
            with pytest.raises(_Injected):
                f.update(meas, t_valid=t_valid)
        f._disc = disc
        assert _same(_snapshot(f), before), f"state/history changed after failure at call {i}"
        # A clean retry gives exactly the undisturbed result.
        r = f.update(meas, t_valid=t_valid)
        assert r.accepted and r.nis == res_ref.nis
        assert _same(_snapshot(f), ref_after), f"retry differs after failure at call {i}"
    print(f"\ninjected a failure at each of {n} elementary calls: all transactional")


# --- D5: gate per measurement type ------------------------------------------------------------


def _gate_filter():
    s = NavState(
        np.array([10.0, -5.0, -100.0]),
        np.array([20.0, 3.0, -1.0]),
        quat_from_euler(0.05, -0.02, 0.7),
    )
    p0 = np.diag(
        np.r_[
            np.full(3, 4.0), np.full(3, 0.04), np.full(3, 1e-2), np.full(3, 1e-6), np.full(3, 1e-3)
        ]
    )
    p0[0:3, 6:9] = p0[6:9, 0:3] = 0.05 * np.eye(3)
    return GnssInsEskf(s, p0, InsNoise(1e-3, 1e-3, 1e-5, 1e-4))


def _cases(s):
    psi = euler_from_quat(s.q)[2]
    return [
        ("pos", 3, PositionMeasurement(s.p + np.array([1e4, 0, 0]), np.eye(3))),
        ("vel", 3, VelocityMeasurement(s.v + np.array([0, 1e3, 0]), 0.01 * np.eye(3))),
        ("alt", 1, AltitudeMeasurement(-s.p[2] + 1e4, 4.0)),
        ("hdg", 1, HeadingMeasurement(psi + np.pi / 2, 1e-4)),
        ("tas", 1, AirspeedMeasurement(float(np.linalg.norm(s.v)) + 1e3, 1.0)),
    ]


@pytest.mark.parametrize("idx", range(5), ids=["pos", "vel", "alt", "hdg", "tas"])
def test_gross_outlier_rejected_per_type_with_correct_dof_threshold_and_nis(idx):
    f = _gate_filter()
    _, m, meas = _cases(f.state)[idx]
    y, h, r = meas.linearize(f.state)
    nis_ref = float(y @ np.linalg.solve(h @ f.P @ h.T + r, y))  # independent of the filter
    before = _snapshot(f)
    res = f.update(meas)
    assert res.accepted is False and np.all(res.gain == 0.0)
    assert res.threshold == pytest.approx(stats.chi2.ppf(0.9999, m), rel=1e-12)
    assert res.nis == pytest.approx(nis_ref, rel=1e-9) and res.nis > res.threshold
    rej = f.rejections.pop()
    assert (rej.reason, rej.dof, rej.kind) == ("innovation_gate", m, type(meas).__name__)
    assert _same(_snapshot(f), before)


def test_delayed_gross_outlier_rejected_and_history_untouched():
    f = _history_filter()
    before = _snapshot(f)
    res = f.update(PositionMeasurement(f.state.p + 1e4, np.eye(3)), t_valid=0.3)
    assert res.accepted is False
    rej = f.rejections.pop()
    assert rej.t_valid == pytest.approx(0.3) and rej.t_filter == pytest.approx(0.6)
    assert _same(_snapshot(f), before)


def test_heading_residual_across_pi_is_wrapped_and_accepted():
    s = NavState(np.zeros(3), np.array([20.0, 0, 0]), quat_from_euler(0.0, 0.0, np.pi - 0.005))
    f = GnssInsEskf(s, np.eye(15) * 1e-2, InsNoise(1e-3, 1e-3))
    res = f.update(HeadingMeasurement(-np.pi + 0.005, 1e-4))
    assert res.accepted and abs(res.innovation[0] - 0.01) < 1e-9


@pytest.mark.parametrize(("m", "stated"), [(1, 0.16e-2), (2, 0.092e-2), (3, 0.067e-2)])
def test_documented_nis_truncation_bias(m, stated):
    """E[X | X ≤ q]/m − 1 for X ~ χ²(m), q = χ²_p(m), by quadrature of x f_m(x) on [0, q]; the
    documented value must match to half a unit in its last stated digit."""
    p = 0.9999
    q = stats.chi2.ppf(p, m)
    num = si.quad(lambda x: x * stats.chi2.pdf(x, m), 0.0, q, epsabs=1e-14, epsrel=1e-12)[0]
    rel = 1.0 - num / (p * m)
    assert rel == pytest.approx(1.0 - stats.chi2.cdf(q, m + 2) / p, rel=1e-8)
    half_unit = {1: 0.005e-2, 2: 0.0005e-2, 3: 0.0005e-2}[m]
    assert abs(rel - stated) <= half_unit, rel


# --- D6–D9: input validation edge cases -------------------------------------------------------


@pytest.mark.parametrize(
    "kw",
    [
        {"gyro_arw": np.nan},
        {"gyro_arw": np.inf},
        {"accel_vrw": -1e-12},
        {"gyro_bias_density": -1.0},
        {"accel_bias_density": np.nan},
        {"gyro_bias_tau": 0.0},
        {"gyro_bias_tau": -1.0},
        {"gyro_bias_tau": np.nan},
        {"accel_bias_tau": -np.inf},
        {"accel_bias_tau": 0.0},
    ],
)
def test_ins_noise_rejects_invalid(kw):
    args = {"gyro_arw": 1e-3, "accel_vrw": 1e-3}
    args.update(kw)
    with pytest.raises(ValueError):
        InsNoise(**args)


def test_ins_noise_accepts_boundary_values():
    InsNoise(0.0, 0.0, 0.0, 0.0, gyro_bias_tau=np.inf, accel_bias_tau=1e-6)


@pytest.mark.parametrize("which", ["gyro", "accel"])
def test_gm_plus_constant_bias_rejected_for_either_sensor(which):
    ok = InertialSensorParams(1e-3, bias_initial_sigma=1e-3, bias_random_walk=1e-5)
    bad = InertialSensorParams(1e-3, bias_initial_sigma=1e-3, gm_sigma=1e-3, gm_tau=100.0)
    with pytest.raises(ValueError, match="turn-on"):
        InsNoise.from_sensor_params(*((bad, ok) if which == "gyro" else (ok, bad)))
    InsNoise.from_sensor_params(ok, ok)  # constant + random walk stays allowed
    gm = InertialSensorParams(1e-3, gm_sigma=1e-3, gm_tau=100.0)
    assert InsNoise.from_sensor_params(gm, gm).gyro_bias_tau == 100.0


@pytest.mark.parametrize("t_valid", [np.nan, np.inf, -np.inf, 0.6 + 1e-6, 0.255, 0.4 + 5e-3])
def test_invalid_time_of_validity_raises_with_state_untouched(t_valid):
    f = _history_filter()
    before = _snapshot(f)
    with pytest.raises(ValueError):
        f.update(PositionMeasurement(f.state.p, np.eye(3)), t_valid=t_valid)
    assert _same(_snapshot(f), before)


def test_time_of_validity_boundaries():
    f = _history_filter()  # t = 0.6, history 1.0 ⇒ oldest stored epoch is t = 0
    assert f._epochs[0].t == pytest.approx(0.0)
    assert f.update(PositionMeasurement(f.state.p, np.eye(3)), t_valid=f.t + 1e-12).accepted
    assert f.update(PositionMeasurement(_p_at(f, 0.0), np.eye(3)), t_valid=0.0).accepted
    g = copy.deepcopy(f)
    for _ in range(50):  # t = 1.1: epochs older than 0.1 are discarded
        g.propagate(GYRO, ACC, GYRO, ACC, DT)
    before = _snapshot(g)
    assert g.update(PositionMeasurement(g.state.p, np.eye(3)), t_valid=0.05) is None
    rej = g.rejections.pop()
    assert rej.reason == "outside_history" and np.isnan(rej.nis)
    assert g.dropped_measurements == before[-1] + 1
    g.dropped_measurements -= 1
    assert _same(_snapshot(g), before)


@pytest.mark.parametrize(
    "make",
    [
        lambda: PositionMeasurement(np.array([0, np.inf, 0]), np.eye(3)),
        lambda: PositionMeasurement(np.zeros(4), np.eye(3)),
        lambda: PositionMeasurement(np.zeros(3), np.eye(2)),
        lambda: PositionMeasurement(np.zeros(3), np.full((3, 3), np.nan)),
        lambda: PositionMeasurement(np.zeros(3), np.array([[1, 0.5, 0], [0, 1, 0], [0, 0, 1.0]])),
        lambda: VelocityMeasurement(np.zeros(3), -1.0),
        lambda: AltitudeMeasurement(0.0, -1e-12),
        lambda: AltitudeMeasurement(0.0, 1.0, h_ref=np.nan),
        lambda: AltitudeMeasurement(0.0, np.inf),
        lambda: HeadingMeasurement(np.nan, 1.0),
        lambda: AirspeedMeasurement(20.0, 1.0, wind=np.array([np.nan, 0, 0])),
        lambda: AirspeedMeasurement(20.0, 1.0, wind=np.zeros(2)),
    ],
)
def test_invalid_measurement_inputs_raise_on_construction(make):
    with pytest.raises((ValueError, CovarianceError)):
        make()


def test_measurement_inputs_are_copied_and_zero_variance_allowed():
    z, r = np.zeros(3), np.eye(3)
    m = PositionMeasurement(z, r)
    z[0], r[0, 0] = 99.0, -5.0
    assert m.z[0] == 0.0 and m.r[0, 0] == 1.0
    f = _gate_filter()
    assert f.update(AltitudeMeasurement(-f.state.p[2], 0.0)).accepted  # S = P_DD > 0


@pytest.mark.parametrize("bad", [np.nan, np.inf])
def test_non_finite_imu_rejected_with_state_untouched(bad):
    f = _history_filter()
    before = _snapshot(f)
    with pytest.raises(ValueError):
        f.propagate(np.array([bad, 0, 0]), ACC, GYRO, ACC, DT)
    with pytest.raises(ValueError):
        f.propagate(GYRO, ACC, GYRO, ACC, bad)
    assert _same(_snapshot(f), before)
