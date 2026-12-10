# ruff: noqa: RUF001, RUF002, RUF003
"""Verification of the analytic trajectories, strapdown mechanisation and GNSS/INS ESKF.

Sensor parameters are the ``ILLUSTRATIVE_*`` presets (round numbers, not from any datasheet).
"""

from __future__ import annotations

import numpy as np
import pytest
import scipy.integrate as si
from aeroforge.estimation import (
    AirspeedMeasurement,
    GnssInsEskf,
    GnssModel,
    ImuModel,
    InsNoise,
    NavState,
    PositionMeasurement,
    average_consistency,
    bonferroni_check,
    coordinated_turn,
    gnss_events,
    manoeuvring_turn,
    monte_carlo,
    numerical_jacobian,
    run_gnss_ins,
    strapdown_step,
)
from aeroforge.estimation.gnss_ins import truth_state
from aeroforge.estimation.ins import IBG, IP, ITH, IV, error_dynamics, heading_jacobian
from aeroforge.estimation.quaternion import (
    euler_from_quat,
    quat_conj,
    quat_exp,
    quat_log,
    quat_mul,
    quat_to_dcm,
)
from aeroforge.estimation.sensors import (
    ILLUSTRATIVE_ACCEL,
    ILLUSTRATIVE_GYRO,
    STANDARD_GRAVITY,
)

# --- analytic trajectories --------------------------------------------------------------------


def test_coordinated_turn_closed_form_imu_signals():
    v, om = 60.0, 0.1
    tr = coordinated_turn(v, om).sample(np.linspace(0, 50, 11))
    bank = np.arctan(v * om / STANDARD_GRAVITY)
    # Derived in trajectory.coordinated_turn: ω_b = [0, Ω sinφ, Ω cosφ], f_b = [0, 0, −g/cosφ].
    np.testing.assert_allclose(
        tr.omega_b, [[0, om * np.sin(bank), om * np.cos(bank)]] * 11, atol=1e-15
    )
    np.testing.assert_allclose(tr.f_b, [[0, 0, -STANDARD_GRAVITY / np.cos(bank)]] * 11, atol=1e-13)
    # Position derivative consistency: |v| = V, circle radius V/Ω about (0, V/Ω).
    np.testing.assert_allclose(np.linalg.norm(tr.v, axis=1), v, rtol=1e-15)
    np.testing.assert_allclose(np.hypot(tr.p[:, 0], tr.p[:, 1] - v / om), v / om, rtol=1e-13)


def test_body_rates_match_quaternion_derivative():
    # Independent check of the Euler-rate → body-rate relation: ω_b = 2 Im(q* ⊗ q̇), with q̇ by
    # central differences (h = 1e-5 s: truncation O(h²‖q'''‖) ≈ 1e-10, round-off ε/h ≈ 2e-11).
    traj = manoeuvring_turn()
    h = 1e-5
    for t in (0.3, 7.1, 19.4):
        s = traj.sample([t - h, t, t + h])
        qdot = (s.q[2] - s.q[0]) / (2 * h)
        w = 2.0 * quat_mul(quat_conj(s.q[1]), qdot)[1:]
        np.testing.assert_allclose(w, s.omega_b[1], atol=1e-8)


# --- strapdown mechanisation ------------------------------------------------------------------


def _strapdown_errors(traj, dt, t_end):
    t = np.arange(0.0, t_end + dt / 2, dt)
    tr = traj.sample(t)
    s = NavState(tr.p[0], tr.v[0], tr.q[0])
    ep = ev = ea = 0.0
    for k in range(t.size - 1):
        s = strapdown_step(s, tr.omega_b[k], tr.f_b[k], tr.omega_b[k + 1], tr.f_b[k + 1], dt)
        ep = max(ep, np.linalg.norm(s.p - tr.p[k + 1]))
        ev = max(ev, np.linalg.norm(s.v - tr.v[k + 1]))
        ea = max(ea, np.linalg.norm(quat_log(quat_mul(quat_conj(s.q), tr.q[k + 1]))))
    return np.array([ep, ev, ea])


def test_strapdown_perfect_sensors_second_order_convergence():
    # Every update of the mechanisation is a second-order rule ⇒ global error O(Δt²).
    # Acceptance: observed order log2(e(2Δt)/e(Δt)) ∈ [1.8, 2.2] for position, velocity and
    # attitude between Δt = 0.02 s and 0.01 s, and ∈ [1.8, 2.2] again between 0.01 and 0.005 s
    # (asymptotic regime: Δt·max|ω| ≤ 0.01 rad, so O(Δt³) terms are ≤ 1 % of the leading term).
    traj = manoeuvring_turn()
    e = [_strapdown_errors(traj, dt, 30.0) for dt in (0.02, 0.01, 0.005)]
    o1, o2 = np.log2(e[0] / e[1]), np.log2(e[1] / e[2])
    print(f"\nmax errors [p m, v m/s, att rad] at dt=0.02/0.01/0.005: {e}\norders {o1} {o2}")
    assert np.all((o1 > 1.8) & (o1 < 2.2)) and np.all((o2 > 1.8) & (o2 < 2.2))


def test_strapdown_constant_rate_turn_attitude_exact():
    # Constant body rate ⇒ q_{k+1} = q_k ⊗ Exp(ωΔt) is exact; the attitude error is round-off
    # only (≈ 6000 steps × few ε ≈ 1e-12). Velocity/position remain O(Δt²) from the trapezoid.
    e = _strapdown_errors(coordinated_turn(50.0, 0.1), 0.01, 60.0)
    assert e[2] < 1e-11
    e2 = _strapdown_errors(coordinated_turn(50.0, 0.1), 0.005, 60.0)
    assert 1.8 < np.log2(e[0] / e2[0]) < 2.2


# --- error-state model ------------------------------------------------------------------------


def _gl_integral(fun, h, n=5):
    x, w = np.polynomial.legendre.leggauss(n)
    s = 0.5 * h * (x + 1.0)
    return 0.5 * h * sum(wi * fun(si_) for wi, si_ in zip(w, s, strict=True))


def _flow(st, gyro, accel, h, g=STANDARD_GRAVITY):
    """Exact flow of the noise-free kinematics with constant IMU input over [0, h]."""
    w = gyro - st.bg
    gn = np.array([0.0, 0.0, g])

    def acc(s):
        return quat_to_dcm(quat_mul(st.q, quat_exp(w * s))) @ (accel - st.ba) + gn

    v1 = st.v + _gl_integral(acc, h)
    p1 = st.p + st.v * h + _gl_integral(lambda s: (h - s) * acc(s), h)
    return NavState(p1, v1, quat_mul(st.q, quat_exp(w * h)), st.bg, st.ba)


def test_error_dynamics_jacobian_matches_nonlinear_kinematics():
    # δẋ(δx) is computed from the exact nonlinear flows of nominal and true states (time central
    # difference, h = 1e-3 s), its Jacobian by central differences in δx (ε = 1e-3).
    # Tolerance 1e-4 absolute: truncation O(ε²·‖∂³‖) with ‖f_b‖ ≈ 10 m/s² gives ~1e-5;
    # round-off ε_mach·‖p‖/(4hε) ≈ 5e-8.
    tr = manoeuvring_turn().sample([3.7])
    nom = NavState(
        tr.p[0], tr.v[0], tr.q[0], np.array([1e-3, -2e-3, 5e-4]), np.array([0.02, -0.01, 0.03])
    )
    gyro, accel = tr.omega_b[0] + 0.01, tr.f_b[0] + 0.1
    noise = InsNoise(1e-3, 1e-2)
    f, _, _ = error_dynamics(nom, gyro, accel, noise)
    h = 1e-3

    def err_rate(dx):
        true = nom.inject(dx)
        ep = _flow(nom, gyro, accel, h).error_to(_flow(true, gyro, accel, h))
        em = _flow(nom, gyro, accel, -h).error_to(_flow(true, gyro, accel, -h))
        return (ep - em) / (2 * h)

    jac = np.empty((15, 15))
    eps = 1e-3
    for j in range(15):
        d = np.zeros(15)
        d[j] = eps
        jac[:, j] = (err_rate(d) - err_rate(-d)) / (2 * eps)
    np.testing.assert_allclose(jac, f, atol=1e-4)


def test_heading_and_airspeed_jacobians_match_finite_differences():
    tr = manoeuvring_turn().sample([5.0, 12.0])
    for k in range(2):
        q = tr.q[k]
        num = numerical_jacobian(
            lambda d, q=q: euler_from_quat(quat_mul(q, quat_exp(d)))[2], np.zeros(3)
        )
        # Central differences, step ε^{1/3}: error O(6e-11) for O(1) curvature.
        np.testing.assert_allclose(heading_jacobian(q), num, atol=1e-8)
    s = NavState(tr.p[0], tr.v[0], tr.q[0])
    m = AirspeedMeasurement(50.0, 0.1, np.array([3.0, -4.0, 0.5]))
    _, hm, _ = m.linearize(s)
    num = numerical_jacobian(lambda dv: np.linalg.norm(s.v + dv - m.wind), np.zeros(3))
    np.testing.assert_allclose(hm[0, IV], num[0], atol=1e-8)


def _dense_truth(traj, t):
    s = traj.sample([t])
    return s, NavState(s.p[0], s.v[0], s.q[0])


@pytest.mark.oracle
def test_covariance_propagation_matches_lyapunov_ode_oracle():
    # Without aiding, the filter's P must solve Ṗ = F(t)P + PF(t)ᵀ + G Qc Gᵀ along the nominal
    # trajectory. Oracle: scipy solve_ivp (DOP853, rtol 1e-11) with F(t) evaluated at the exact
    # analytic truth; the filter is fed perfect IMU data so its nominal equals the truth to the
    # O(Δt²) mechanisation error. The filter's piecewise-constant, midpoint-evaluated F with exact
    # Van Loan discretisation is a second-order scheme ⇒ acceptance: max relative error of
    # diag(P) after 20 s ≤ 1e-3 at Δt = 0.01 s, and observed order in [1.8, 2.2] (Δt 0.02 → 0.01).
    traj = manoeuvring_turn()
    noise = InsNoise(1e-3, 1e-2, 1e-5, 1e-4, accel_bias_tau=300.0)
    p0 = np.diag(np.r_[[1.0] * 3, [0.1] * 3, [1e-4] * 3, [1e-8] * 3, [1e-4] * 3])
    t_end = 20.0

    def rhs(t, pflat):
        s, nav = _dense_truth(traj, t)
        f, g, qc = error_dynamics(nav, s.omega_b[0], s.f_b[0], noise)
        p = pflat.reshape(15, 15)
        return (f @ p + p @ f.T + g @ qc @ g.T).ravel()

    sol = si.solve_ivp(rhs, (0.0, t_end), p0.ravel(), method="DOP853", rtol=1e-11, atol=1e-16)
    p_ref = sol.y[:, -1].reshape(15, 15)

    def run(dt):
        t = np.arange(0.0, t_end + dt / 2, dt)
        tr = traj.sample(t)
        filt = GnssInsEskf(NavState(tr.p[0], tr.v[0], tr.q[0]), p0, noise)
        for k in range(t.size - 1):
            filt.propagate(tr.omega_b[k], tr.f_b[k], tr.omega_b[k + 1], tr.f_b[k + 1], dt)
        return np.max(np.abs(np.diag(filt.P) / np.diag(p_ref) - 1.0))

    e1, e2 = run(0.02), run(0.01)
    print(
        f"\nmax rel diag(P) error: dt=0.02 {e1:.3e}, dt=0.01 {e2:.3e}, order {np.log2(e1 / e2):.3f}"
    )
    assert e2 <= 1e-3
    assert 1.8 < np.log2(e1 / e2) < 2.2


# --- GNSS/INS filter behaviour ----------------------------------------------------------------

DT = 0.01
GNSS = GnssModel(
    (1.5, 1.5, 3.0), (0.1, 0.1, 0.2), rate_hz=5.0, latency=0.1, outages=((40.0, 70.0),)
)
SIG0 = np.r_[
    [3.0] * 3,
    [0.5] * 3,
    np.deg2rad([1.0, 1.0, 3.0]),
    [ILLUSTRATIVE_GYRO.bias_initial_sigma] * 3,
    [ILLUSTRATIVE_ACCEL.bias_initial_sigma] * 3,
]
P0 = np.diag(SIG0**2)
NOISE = InsNoise.from_sensor_params(ILLUSTRATIVE_GYRO, ILLUSTRATIVE_ACCEL)


def _scenario(rng, t_end=120.0, gnss=GNSS):
    t = np.arange(0.0, t_end + DT / 2, DT)
    tr = manoeuvring_turn().sample(t)
    imu = ImuModel(ILLUSTRATIVE_GYRO, ILLUSTRATIVE_ACCEL).simulate(tr.omega_b, tr.f_b, DT, rng)
    events = gnss_events(gnss.measure(t, tr.p, tr.v, rng), gnss)
    dx0 = rng.standard_normal(15) * SIG0  # initial estimate drawn from the filter's prior
    filt = GnssInsEskf(truth_state(tr, imu, 0).inject(-dx0), P0, NOISE)
    return tr, imu, events, filt


def test_delayed_measurement_equals_processing_at_time_of_validity():
    rng = np.random.default_rng(9)
    t = np.arange(0.0, 6.0 + DT / 2, DT)
    tr = manoeuvring_turn().sample(t)
    imu = ImuModel(ILLUSTRATIVE_GYRO, ILLUSTRATIVE_ACCEL).simulate(tr.omega_b, tr.f_b, DT, rng)
    delayed = GnssModel((1.5, 1.5, 3.0), (0.1, 0.1, 0.2), 5.0, latency=0.3)
    # Only fixes that become available within the run are comparable between the two filters.
    fixes = [f for f in delayed.measure(t, tr.p, tr.v, seed=4) if f.t_available <= t[-1]]
    s0 = truth_state(tr, imu, 0)
    a = GnssInsEskf(s0, P0, NOISE)
    b = GnssInsEskf(s0, P0, NOISE)
    run_gnss_ins(a, tr, imu, gnss_events(fixes, delayed))
    # Oracle filter receives each fix at its time of validity (no latency).
    no_lat = [type(f)(f.t_valid, f.t_valid, f.position, f.velocity) for f in fixes]
    run_gnss_ins(b, tr, imu, gnss_events(no_lat, delayed))
    # The replay performs the same floating-point operations in the same order, so the two
    # filters agree to round-off (1e-9 absolute on states of magnitude ≤ 1e3).
    np.testing.assert_allclose(a.state.p, b.state.p, atol=1e-9)
    np.testing.assert_allclose(a.state.q, b.state.q, atol=1e-12)
    np.testing.assert_allclose(a.P, b.P, atol=1e-12, rtol=1e-9)
    assert a.dropped_measurements == 0
    # A fix older than the history window is dropped and counted.
    assert a.update(PositionMeasurement(tr.p[0], np.eye(3)), t_valid=0.0) is None
    assert a.dropped_measurements == 1


def _outage_position_sigma_bound(r, k0, t_out, f_max, noise):
    """Upper bound on √tr(P_pp) after ``t_out`` s without aiding, from the state at ``k0``.

    For the linear error model (ins.py) without updates, the position error is a sum of
    contributions from the initial errors and the noise processes. Minkowski's inequality gives
    √E|Σ eᵢ|² ≤ Σ √E|eᵢ|², and |C[f]×δθ| ≤ |f|max |δθ|, |Cδb_a| = |δb_a|, while −[ω]×δθ
    preserves |δθ|. Integrating each source twice (3-D RSS σ values, T = t_out):
      σ_p0 + σ_v0 T + ½ f σ_θ0 T² + ½ σ_ba0 T² + ⅙ f σ_bg0 T³
      + VRW T^{3/2} + f ARW √3 (4/15) T^{5/2} + K_a √3 (4/15) T^{5/2}
      + f K_g √3 (2/3)(4/35) T^{7/2}.
    """
    sig = r.sigma[k0]
    rss = lambda sl: float(np.linalg.norm(sig[sl]))  # noqa: E731
    t = t_out
    return (
        rss(IP)
        + rss(IV) * t
        + 0.5 * f_max * rss(ITH) * t**2
        + 0.5 * rss(slice(12, 15)) * t**2
        + f_max * rss(IBG) * t**3 / 6.0
        + noise.accel_vrw * t**1.5
        + f_max * noise.gyro_arw * np.sqrt(3) * 4.0 / 15.0 * t**2.5
        + noise.accel_bias_density * np.sqrt(3) * 4.0 / 15.0 * t**2.5
        + f_max * noise.gyro_bias_density * np.sqrt(3) * (2.0 / 3.0) * (4.0 / 35.0) * t**3.5
    )


def test_outage_covariance_growth_is_bounded_and_recovers():
    from aeroforge.estimation import run_rng

    tr, imu, events, filt = _scenario(run_rng(77, 0))
    r = run_gnss_ins(filt, tr, imu, events)
    k = lambda t: round(t / DT)  # noqa: E731
    pos_sig = np.linalg.norm(r.sigma[:, IP], axis=1)
    # Last fix before the outage: t_valid 39.8 s, delivered at 39.9 s (0.1 s latency); the next
    # one is t_valid 70.2 s, delivered at 70.3 s. Between those, P is only propagated.
    k0, k1 = k(39.9), k(70.2)
    during = pos_sig[k0 : k1 + 1]
    # (1) No aiding ⇒ position σ non-decreasing (to round-off, 1e-12 relative).
    assert np.all(np.diff(during) >= -1e-12 * during[:-1])
    # (2) Bounded growth: below the rigorous Minkowski bound for the linear error model.
    f_max = float(np.max(np.linalg.norm(tr.f_b, axis=1)))
    bound = _outage_position_sigma_bound(r, k0, (k1 - k0) * DT, f_max, NOISE)
    print(f"\npos σ at 39.9 s {during[0]:.3f} m, at 70.2 s {during[-1]:.3f} m, bound {bound:.3f} m")
    assert during[0] < during[-1] <= bound
    # (3) Recovery: 20 s after the outage the σ is back within 20 % of its pre-outage value
    #     (the aided steady state does not depend on the outage).
    assert pos_sig[k(90.0)] <= 1.2 * during[0]
    # (4) Sanity (not a consistency test — the Monte Carlo test does that): position errors lie
    #     within 4σ at ≥ 99.9 % of epochs.
    assert np.mean(np.abs(r.error[:, IP]) <= 4 * r.sigma[:, IP]) > 0.999
    np.linalg.cholesky(filt.P)
    assert r.dropped == 0


def test_gauss_markov_nominal_bias_decays():
    noise = InsNoise(1e-3, 1e-2, 1e-5, 1e-4, gyro_bias_tau=10.0, accel_bias_tau=20.0)
    s = NavState(
        np.zeros(3), np.zeros(3), np.array([1.0, 0, 0, 0]), np.full(3, 1e-3), np.full(3, 1e-2)
    )
    filt = GnssInsEskf(s, np.eye(15) * 1e-2, noise)
    z = np.zeros(3)
    g = np.array([0.0, 0.0, -STANDARD_GRAVITY])
    filt.propagate(z, g, z, g, 1.0)
    np.testing.assert_allclose(filt.state.bg, 1e-3 * np.exp(-0.1), rtol=1e-14)
    np.testing.assert_allclose(filt.state.ba, 1e-2 * np.exp(-0.05), rtol=1e-14)
    assert filt.P[IBG, IBG][0, 0] < 1e-2  # decays towards the GM steady state


@pytest.mark.slow
def test_gnss_ins_monte_carlo_consistency_through_outage():
    # N = 50 seeded runs, 120 s each, 30 s GNSS outage at 40–70 s, 0.1 s latency.
    # NEES (15 dof): run-averaged at K = 5 epochs {20, 55, 70, 75, 120} s, Bonferroni per-epoch
    # confidence 1 − 0.04/5 (family-wise false alarm ≤ 4 %).
    # NIS: the innovation sequence of a consistent filter is white, so all NIS values over all
    # runs sum to χ²(Σm); tested two-sided at 99 % (false alarm 1 %). Total ≤ 5 %.
    from scipy import stats

    n_runs = 50

    def run(rng, _j):
        tr, imu, events, filt = _scenario(rng)
        return run_gnss_ins(filt, tr, imu, events)

    runs = monte_carlo(run, n_runs, seed=20261210)
    ne = np.array([r.nees for r in runs])
    epochs = [round(t / DT) for t in (20.0, 55.0, 70.0, 75.0, 120.0)]
    ok, avg, (lo, hi) = bonferroni_check(ne, 15, epochs, family_confidence=0.96)
    band = average_consistency(ne, 15, 0.95)
    nis_vals = np.array([x[2] for r in runs for x in r.nis])
    nis_dof = int(sum(x[1] for r in runs for x in r.nis))
    nis_lo, nis_hi = stats.chi2.ppf([0.005, 0.995], nis_dof)
    pos_sig = np.array([np.linalg.norm(r.sigma[:, IP], axis=1) for r in runs]).mean(axis=0)
    print(
        f"\nANEES at t=[20,55,70,75,120] s: {np.round(avg, 2)}  bounds [{lo:.2f}, {hi:.2f}]"
        f"\nfraction of epochs inside 95% band [{band.lo:.2f}, {band.hi:.2f}]: "
        f"{band.fraction_inside:.4f}; time-mean ANEES {band.average.mean():.3f}"
        f"\nΣNIS = {nis_vals.sum():.1f} for {nis_dof} dof, 99% interval "
        f"[{nis_lo:.1f}, {nis_hi:.1f}]; mean NIS/dof {nis_vals.sum() / nis_dof:.4f}"
        f"\nmean RSS position σ at 39.8/55/70/90 s: "
        f"{np.round(pos_sig[[3980, 5500, 7000, 9000]], 3)} m"
    )
    # Innovation gate (default p = 0.9999): for a consistent filter each measurement is gated
    # out independently with probability 1e-4, so the count is Binomial(n, 1e-4). Accept up to
    # the 99.9 % quantile (one-sided false alarm ≤ 0.1 %, fixed before running); no measurement
    # may be dropped for leaving the history window.
    rej = [x for r in runs for x in r.rejections]
    n_gated = sum(x.reason == "innovation_gate" for x in rej)
    n_meas = len(nis_vals) + n_gated
    gate_max = int(stats.binom.ppf(0.999, n_meas, 1e-4))
    print(
        f"gate rejections: {n_gated} of {n_meas} measurements "
        f"(expected {n_meas * 1e-4:.2f}, 99.9 % quantile {gate_max}); "
        f"rejected dof {sum(x.dof for x in rej)}"
    )
    assert ok, (avg, lo, hi)
    assert nis_lo <= nis_vals.sum() <= nis_hi
    assert n_gated <= gate_max and all(x.reason == "innovation_gate" for x in rej)
