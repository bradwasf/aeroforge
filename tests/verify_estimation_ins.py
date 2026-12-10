# ruff: noqa: RUF002, RUF003
"""Independent verification of the flat-Earth strapdown mechanisation and the 15-state ESKF.

Verifier's derivation (local / right attitude error, as declared in ``ins.py``)
------------------------------------------------------------------------------
Truth ``q_t = q ⊗ Exp(δθ)`` ⇒ ``C_t = C Exp([δθ]×) ≈ C (I + [δθ]×)``. IMU model
``ω_m = ω + b_g + n_g``, ``f_m = f + b_a + n_a`` with ``b_t = b̂ + δb``.

* ``v̇_t = C_t (f_m − b̂_a − δb_a − n_a) + g_n``; subtract ``v̇ = C (f_m − b̂_a) + g_n``:
  ``δv̇ = C [δθ]× (f_m − b̂_a) − C δb_a − C n_a = −C [f̂]× δθ − C δb_a − C n_a``.
* ``q̇_t = ½ q_t ⊗ (ω_m − b̂_g − δb_g − n_g)``, ``q̇ = ½ q ⊗ ω̂``. From
  ``Exp(δθ)˙ = Exp(δθ)(ω_t) − (ω̂) Exp(δθ)`` (both as pure quaternions, ½ factors) one gets
  ``δθ̇ = −[ω̂]× δθ − δb_g − n_g`` to first order.
* ``δḃ = −δb/τ + w`` (τ = ∞: random walk).

So ``F = [[0, I, 0, 0, 0], [0, 0, −C[f̂]×, 0, −C], [0, 0, −[ω̂]×, −I, 0], [0,0,0,−I/τ_g,0],
[0,0,0,0,−I/τ_a]]`` and ``G = [[0,0,0,0], [−C,0,0,0], [0,−I,0,0], [0,0,I,0], [0,0,0,I]]`` for
``w = [n_a, n_g, w_g, w_a]``. Reset after injecting ``δθ̂``: the new error is
``δθ' = Log(Exp(δθ̂)* ⊗ Exp(δθ))`` ⇒ (BCH) ``∂δθ'/∂δθ = I − ½[δθ̂]× + O(|δθ̂|²)``.
"""

from __future__ import annotations

import numpy as np
import pytest
import scipy.integrate as si
from aeroforge.estimation import (
    AltitudeMeasurement,
    GnssInsEskf,
    InsNoise,
    NavState,
    PositionMeasurement,
    VelocityMeasurement,
    manoeuvring_turn,
    strapdown_step,
)
from aeroforge.estimation.ins import error_dynamics
from aeroforge.estimation.quaternion import (
    quat_conj,
    quat_exp,
    quat_from_euler,
    quat_log,
    quat_mul,
    quat_normalize,
    quat_to_dcm,
    skew,
)
from aeroforge.estimation.sensors import STANDARD_GRAVITY

G = STANDARD_GRAVITY


def _my_f_g(c, fhat, what, tau_g=np.inf, tau_a=np.inf):
    f = np.zeros((15, 15))
    f[0:3, 3:6] = np.eye(3)
    f[3:6, 6:9] = -c @ skew(fhat)
    f[3:6, 12:15] = -c
    f[6:9, 6:9] = -skew(what)
    f[6:9, 9:12] = -np.eye(3)
    f[9:12, 9:12] = -np.eye(3) / tau_g if np.isfinite(tau_g) else 0.0
    f[12:15, 12:15] = -np.eye(3) / tau_a if np.isfinite(tau_a) else 0.0
    g = np.zeros((15, 12))
    g[3:6, 0:3] = -c
    g[6:9, 3:6] = -np.eye(3)
    g[9:12, 6:9] = np.eye(3)
    g[12:15, 9:12] = np.eye(3)
    return f, g


def test_error_dynamics_matches_verifier_derivation():
    q = quat_from_euler(0.4, -0.2, 2.5)
    s = NavState(
        np.zeros(3), np.ones(3), q, np.array([1e-3, 2e-3, -1e-3]), np.array([0.1, 0, -0.05])
    )
    gyro, accel = np.array([0.1, -0.3, 0.2]), np.array([1.0, 2.0, -9.0])
    noise = InsNoise(1e-3, 2e-3, 3e-5, 4e-4, gyro_bias_tau=50.0, accel_bias_tau=np.inf)
    f, g, qc = error_dynamics(s, gyro, accel, noise)
    myf, myg = _my_f_g(quat_to_dcm(q), accel - s.ba, gyro - s.bg, 50.0, np.inf)
    np.testing.assert_allclose(f, myf, atol=1e-15)
    np.testing.assert_allclose(g, myg, atol=1e-15)
    # Qc = diag(VRW², ARW², K_g², K_a²) in the noise order of G (units (m/s)²/s, rad²/s, …).
    np.testing.assert_allclose(
        np.diag(qc), np.repeat([2e-3**2, 1e-3**2, 3e-5**2, 4e-4**2], 3), rtol=1e-15
    )


def test_inject_and_error_to_are_inverse_and_use_right_perturbation():
    rng = np.random.default_rng(1)
    s = NavState(
        rng.standard_normal(3),
        rng.standard_normal(3),
        quat_from_euler(0.3, 0.2, -1.0),
        rng.standard_normal(3) * 1e-3,
        rng.standard_normal(3) * 1e-2,
    )
    dx = rng.standard_normal(15) * 0.05
    t = s.inject(dx)
    np.testing.assert_allclose(s.error_to(t), dx, atol=1e-14)
    # Right (body-frame / local) perturbation: C_t = C · Exp([δθ]×), NOT Exp([δθ]×) · C.
    ct = quat_to_dcm(t.q)
    np.testing.assert_allclose(ct, quat_to_dcm(s.q) @ quat_to_dcm(quat_exp(dx[6:9])), atol=1e-14)
    assert np.abs(ct - quat_to_dcm(quat_exp(dx[6:9])) @ quat_to_dcm(s.q)).max() > 1e-3


def test_reset_jacobian_matches_exact_reset_map():
    """FD Jacobian of ``δθ ↦ Log(Exp(δθ̂)* ⊗ Exp(δθ))`` at ``δθ = δθ̂`` vs the filter's
    ``I − ½[δθ̂]×``. Their difference is O(|δθ̂|²) (BCH third-order terms): accept
    ``|δθ̂|²`` absolute, and check it is the *right* sign by comparing with ``I + ½[δθ̂]×``."""
    for dth in (np.array([0.02, -0.01, 0.03]), np.array([0.1, 0.05, -0.08])):

        def reset(d, dth=dth):
            return quat_log(quat_mul(quat_conj(quat_exp(dth)), quat_exp(d)))

        jac = np.empty((3, 3))
        h = 1e-6
        for j in range(3):
            e = np.zeros(3)
            e[j] = h
            jac[:, j] = (reset(dth + e) - reset(dth - e)) / (2 * h)
        filt_g = np.eye(3) - skew(0.5 * dth)
        n2 = float(dth @ dth)
        assert np.abs(jac - filt_g).max() <= n2
        assert np.abs(jac - (np.eye(3) + skew(0.5 * dth))).max() > 0.5 * np.abs(dth).max()


def test_reset_is_applied_in_correct():
    """After an update with a large attitude correction, the filter's P must equal
    ``G P_joseph Gᵀ`` with ``G = blockdiag(I₆, I − ½[δθ̂]×, I₆)`` (computed here)."""
    p0 = np.diag(np.r_[[1.0] * 3, [0.1] * 3, [0.05**2] * 3, [1e-6] * 3, [1e-4] * 3])
    p0[3:6, 6:9] = p0[6:9, 3:6] = 0.01 * np.eye(3)  # make velocity informative about attitude
    s = NavState(np.zeros(3), np.array([30.0, 0, 0]), quat_from_euler(0.1, 0.05, 0.7))
    filt = GnssInsEskf(s, p0, InsNoise(1e-3, 1e-3))
    meas = VelocityMeasurement(np.array([30.5, 0.3, -0.2]), 0.01 * np.eye(3))
    y, h, r = meas.linearize(s)
    sm = h @ p0 @ h.T + r
    k = p0 @ h.T @ np.linalg.inv(sm)
    dx = k @ y
    ikh = np.eye(15) - k @ h
    pj = ikh @ p0 @ ikh.T + k @ r @ k.T
    gr = np.eye(15)
    gr[6:9, 6:9] = np.eye(3) - skew(0.5 * dx[6:9])
    filt.update(meas)
    assert np.linalg.norm(dx[6:9]) > 1e-2  # the reset term is not negligible here
    np.testing.assert_allclose(filt.P, gr @ pj @ gr.T, rtol=1e-10, atol=1e-14)
    np.testing.assert_allclose(
        filt.state.q, quat_normalize(quat_mul(s.q, quat_exp(dx[6:9]))), atol=1e-14
    )


# --- gravity sign, specific-force frame, quaternion update order -------------------------------


def test_static_vehicle_any_attitude_stays_at_rest():
    """At rest the accelerometer measures ``f_b = C_bn(0 − g_n) = −C_nbᵀ [0, 0, g]``
    (reaction to gravity, "up" in NED is −z). The mechanisation must keep v = 0 exactly to
    round-off for any attitude: 1e-12 m/s after 100 steps."""
    for eul in [(0, 0, 0), (np.pi / 2, 0, 0), (0.3, -0.4, 2.0), (-2.0, 1.2, -0.5)]:
        q = quat_from_euler(*eul)
        fb = -quat_to_dcm(q).T @ np.array([0.0, 0.0, G])
        s = NavState(np.zeros(3), np.zeros(3), q)
        for _ in range(100):
            s = strapdown_step(s, np.zeros(3), fb, np.zeros(3), fb, 0.01)
        assert np.abs(s.v).max() < 1e-12 and np.abs(s.p).max() < 1e-12


def test_free_fall_accelerates_down():
    """``f_b = 0`` (free fall): ``v_D = g t``, ``p_D = ½ g t²`` (positive = down). Trapezoid is
    exact for constant acceleration: 1e-12."""
    s = NavState(np.zeros(3), np.zeros(3), quat_from_euler(0.2, 0.3, 0.4))
    for _ in range(200):
        s = strapdown_step(s, np.zeros(3), np.zeros(3), np.zeros(3), np.zeros(3), 0.005)
    np.testing.assert_allclose(s.v, [0, 0, G * 1.0], atol=1e-12)
    np.testing.assert_allclose(s.p, [0, 0, 0.5 * G], atol=1e-12)


def test_body_specific_force_is_rotated_body_to_ned():
    """Yawed 90° (nose east), level, body-x thrust 1 m/s² must accelerate the vehicle *east*."""
    q = quat_from_euler(0.0, 0.0, np.pi / 2)
    fb = np.array([1.0, 0.0, -G])
    s = NavState(np.zeros(3), np.zeros(3), q)
    s = strapdown_step(s, np.zeros(3), fb, np.zeros(3), fb, 1.0)
    np.testing.assert_allclose(s.v, [0.0, 1.0, 0.0], atol=1e-14)


def test_quaternion_update_order_matches_kinematics_ode():
    """``q̇ = ½ q ⊗ [0, ω_b]`` integrated with DOP853 (rtol 1e-12) for a time-varying body rate,
    vs the mechanisation's ``q ⊗ Exp(ω̄ Δt)`` (right multiplication). The midpoint-exponential is
    second order: error ≈ C Δt² ⇒ accept order ∈ [1.8, 2.2]; the wrong (left) multiplication
    would give an O(1) error which is checked to be ≫."""

    def omega(t):
        return np.array([0.5 * np.sin(t), 0.3 * np.cos(0.7 * t), 0.2 + 0.1 * t])

    q0 = quat_from_euler(0.1, 0.2, 0.3)
    sol = si.solve_ivp(
        lambda t, q: 0.5 * quat_mul(q, np.r_[0.0, omega(t)]),
        (0, 5.0),
        q0,
        method="DOP853",
        rtol=1e-12,
        atol=1e-14,
    )
    q_ref = quat_normalize(sol.y[:, -1])
    errs = []
    for dt in (0.02, 0.01):
        n = round(5.0 / dt)
        s = NavState(np.zeros(3), np.zeros(3), q0)
        zero = np.zeros(3)
        for k in range(n):
            s = strapdown_step(s, omega(k * dt), zero, omega((k + 1) * dt), zero, dt, g=0.0)
        errs.append(np.linalg.norm(quat_log(quat_mul(quat_conj(s.q), q_ref))))
    order = np.log2(errs[0] / errs[1])
    assert 1.8 < order < 2.2, (errs, order)
    q_left = q0.copy()
    for k in range(500):
        w = 0.5 * (omega(k * 0.01) + omega((k + 1) * 0.01))
        q_left = quat_mul(quat_exp(w * 0.01), q_left)
    assert np.linalg.norm(quat_log(quat_mul(quat_conj(q_left), q_ref))) > 100 * errs[1]


# --- linearised error propagation vs nonlinear mechanisation -----------------------------------


def _phi_and_nonlinear(dx0, dt, t_end, noise, t0=4.0):
    """Propagate nominal and true (= nominal ⊕ dx0) states with the filter's own ``_propagate``
    (same IMU data, noise-free), and accumulate the filter's per-step Φ."""
    traj = manoeuvring_turn()
    t = t0 + np.arange(0.0, t_end + dt / 2, dt)
    tr = traj.sample(t)
    bg = np.array([2e-4, -1e-4, 3e-4])
    ba = np.array([0.03, -0.02, 0.05])
    # IMU = ideal signals + the nominal biases, so the nominal tracks the truth trajectory.
    gyro = tr.omega_b + bg
    accel = tr.f_b + ba
    nom = NavState(tr.p[0], tr.v[0], tr.q[0], bg, ba)
    filt = GnssInsEskf(nom, np.eye(15), noise)
    phis = []
    disc = filt._disc

    def capture(f, qc, h, gm):
        phi, qd = disc(f, qc, h, gm)
        phis.append(phi)
        return phi, qd

    filt._disc = capture
    true = nom.inject(dx0)
    phi_tot = np.eye(15)
    for k in range(t.size - 1):
        imu = (gyro[k], accel[k], gyro[k + 1], accel[k + 1], dt)
        nom, _ = filt._propagate(nom, np.eye(15), imu)
        n_before = len(phis)
        true, _ = filt._propagate(true, np.eye(15), imu)
        phi_tot = phis[n_before - 1] @ phi_tot  # Φ evaluated on the nominal
    return nom.error_to(true), phi_tot


DX_DIR = np.r_[
    [1.0, -0.5, 0.8],
    [0.1, 0.2, -0.1],
    [0.01, -0.02, 0.015],
    [1e-4, 2e-4, -1e-4],
    [0.01, -0.01, 0.02],
]


GM_FIRST_ORDER = (
    "defect: with Gauss-Markov biases the nominal mechanisation holds the bias estimate at its "
    "start-of-step value over the step and decays it only afterwards (ins.py:406-412), while "
    "Φ = exp(FΔt) decays it continuously; linear-part mismatch is O(Δt) (order 1.00 observed), "
    "contradicting the documented second-order scheme"
)


@pytest.mark.parametrize(
    "tau", [np.inf, pytest.param(20.0, marks=pytest.mark.xfail(strict=True, reason=GM_FIRST_ORDER))]
)
def test_linearised_error_propagation_matches_nonlinear_difference(tau):
    """Perturb the true initial state by ``ε δx₀`` and propagate both nominal and true states
    through the nonlinear mechanisation for 2 s.  D(ε) = nominal ⊖ true.

    * Odd part ``(D(ε) − D(−ε))/2 = ε J δx₀ + O(ε³)`` must equal ``ε Φ δx₀`` (Φ = product of the
      filter's step matrices) up to the discretisation mismatch, which for two consistent
      second-order schemes is O(Δt²): accept relative error ≤ 2e-3 at Δt = 0.01 s **and**
      observed order ∈ [1.6, 2.4] between Δt = 0.02 and 0.01 (ε = 0.01 so ε³ terms ≲ 1e-6 rel).
    * Even part ``(D(ε) + D(−ε))/2`` is the second-order remainder: halving ε (ε = 1 → ½) must
      divide it by 4 ± 10 %, and the full residual ``D(ε) − ε Φ δx₀`` at ε = 1 must be
      dominated by it (i.e. linearisation is correct to second order).
    """
    noise = InsNoise(0.0, 0.0, 0.0, 0.0, gyro_bias_tau=tau, accel_bias_tau=tau)
    rel = []
    for dt in (0.02, 0.01):
        dp, phi = _phi_and_nonlinear(0.01 * DX_DIR, dt, 2.0, noise)
        dm, _ = _phi_and_nonlinear(-0.01 * DX_DIR, dt, 2.0, noise)
        lin = phi @ (0.01 * DX_DIR)
        odd = 0.5 * (dp - dm)
        w = 1.0 / np.maximum(np.abs(lin), 1e-12)  # component-wise relative
        rel.append(float(np.max(np.abs(odd - lin) * w)))
    order = np.log2(rel[0] / rel[1])
    print(
        f"\nτ={tau}: linear-part rel. mismatch dt=0.02 {rel[0]:.3e}, 0.01 {rel[1]:.3e}, "
        f"order {order:.2f}"
    )
    assert rel[1] <= 2e-3
    assert 1.6 < order < 2.4
    evens = []
    for eps in (1.0, 0.5):
        dp, phi = _phi_and_nonlinear(eps * DX_DIR, 0.01, 2.0, noise)
        dm, _ = _phi_and_nonlinear(-eps * DX_DIR, 0.01, 2.0, noise)
        evens.append(0.5 * (dp + dm))
        if eps == 1.0:
            resid = dp - phi @ DX_DIR
            lin_size = np.linalg.norm(phi @ DX_DIR)
    ratio = np.linalg.norm(evens[0]) / np.linalg.norm(evens[1])
    print(
        f"even-part ratio ε=1/ε=½: {ratio:.3f}; |resid|/|Φδx| = "
        f"{np.linalg.norm(resid) / lin_size:.3e}"
    )
    assert 3.6 < ratio < 4.4
    assert np.linalg.norm(resid - evens[0]) <= 0.1 * np.linalg.norm(evens[0])


# --- measurement models ------------------------------------------------------------------------


def test_position_velocity_altitude_measurement_jacobians_against_injection():
    """``h(nominal ⊕ δx) − h(nominal) = H δx`` exactly for these linear-in-state models."""
    rng = np.random.default_rng(3)
    s = NavState(np.array([10.0, -5, -100]), np.array([30.0, 2, -1]), quat_from_euler(0.1, 0, 1))
    dx = rng.standard_normal(15) * 0.1
    t = s.inject(dx)
    for m, htrue in [
        (PositionMeasurement(t.p, np.eye(3)), t.p),
        (VelocityMeasurement(t.v, np.eye(3)), t.v),
        (AltitudeMeasurement(500.0 - t.p[2], 1.0, h_ref=500.0), None),
    ]:
        y, h, _ = m.linearize(s)
        np.testing.assert_allclose(y, h @ dx, atol=1e-12)
        if htrue is not None:
            np.testing.assert_allclose(m.z, htrue)


@pytest.mark.xfail(strict=True, reason=GM_FIRST_ORDER)
def test_nominal_mechanisation_second_order_with_gauss_markov_bias():
    """IMU = ideal signals + a *decaying* GM bias ``b₀ e^{−t/τ}`` (the nominal bias model);
    the filter, initialised with the correct b₀, must reproduce the truth with the documented
    O(Δt²) error. Accept observed order ∈ [1.8, 2.2] for position and attitude between
    Δt = 0.02 / 0.01 / 0.005 s (the τ = ∞ case of the same harness gives 2.000)."""
    bg0 = np.array([2e-3, -1e-3, 3e-3])
    ba0 = np.array([0.3, -0.2, 0.5])
    tau = 20.0
    errs = []
    for dt in (0.02, 0.01, 0.005):
        t = np.arange(0.0, 10.0 + dt / 2, dt)
        tr = manoeuvring_turn().sample(t)
        dec = np.exp(-t / tau)[:, None]
        gyro, acc = tr.omega_b + bg0 * dec, tr.f_b + ba0 * dec
        filt = GnssInsEskf(
            NavState(tr.p[0], tr.v[0], tr.q[0], bg0, ba0),
            np.eye(15),
            InsNoise(0.0, 0.0, 0.0, 0.0, tau, tau),
        )
        for k in range(t.size - 1):
            filt.propagate(gyro[k], acc[k], gyro[k + 1], acc[k + 1], dt)
        errs.append(
            [
                np.linalg.norm(filt.state.p - tr.p[-1]),
                np.linalg.norm(quat_log(quat_mul(quat_conj(filt.state.q), tr.q[-1]))),
            ]
        )
    e = np.array(errs)
    orders = np.log2(e[:-1] / e[1:])
    print(f"\nGM nominal errors [p, θ]: {e}\norders {orders}")
    assert np.all((orders > 1.8) & (orders < 2.2))


@pytest.mark.slow
def test_gnss_ins_time_average_nees_with_run_level_standard_error():
    """Re-analysis of the PR's 50-run GNSS/INS Monte Carlo (same scenario and seed, reproduced
    by validation/scripts/estimation_conservatism.py, which yields time-mean ANEES 14.295 —
    the PR's number). The time-average of NEES within one run is one i.i.d. sample per run;
    its standard error is the across-run std/√N, with no assumption about the (strong)
    correlation between epochs. Acceptance (fixed before running): |mean − 15| ≤ 4.5 SE
    (false alarm 7e-6). The 1000-run study in the verification report gives 15.025 ± 0.115."""
    import importlib.util
    import pathlib

    path = pathlib.Path(__file__).parents[1] / "validation/scripts/estimation_conservatism.py"
    spec = importlib.util.spec_from_file_location("estimation_conservatism", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    per_run = np.array([mod._one(("baseline", 20261210, j))["nees"].mean() for j in range(50)])
    mean, se = per_run.mean(), per_run.std(ddof=1) / np.sqrt(per_run.size)
    print(f"\ntime-mean ANEES {mean:.3f} ± {se:.3f} (SE); z = {(mean - 15) / se:.2f}")
    assert abs(mean - 15.0) <= 4.5 * se
