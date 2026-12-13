"""Regression tests for the robustness defects D1–D9 of
``validation/reports/estimation-verification.md`` (fixed on ``feat/estimation``).

The verifier's own tests (``tests/verify_estimation_*.py``) cover the headline behaviour of each
defect; the tests here pin down the details of the chosen fixes (error types and messages,
state left untouched, diagnostics content, tolerance edges).
"""

from __future__ import annotations

import numpy as np
import pytest

from aeroforge.estimation import (
    NOISE_COV_RTOL,
    AirspeedMeasurement,
    AltitudeMeasurement,
    CovarianceError,
    ExtendedKalmanFilter,
    GnssInsEskf,
    HeadingMeasurement,
    InertialSensorParams,
    InsNoise,
    KalmanFilter,
    NavState,
    PositionMeasurement,
    UnscentedKalmanFilter,
    VelocityMeasurement,
    as_noise_covariance,
    check_noise_covariance,
    noise_cov_rtol,
    strapdown_step,
)
from aeroforge.estimation.gnss_ins import AidingEvent, run_gnss_ins
from aeroforge.estimation.ins import DEFAULT_GATE_PROBABILITY
from aeroforge.estimation.quaternion import (
    quat_exp,
    quat_from_euler,
    quat_mul,
    quat_normalize,
    quat_to_dcm,
)
from aeroforge.estimation.sensors import ImuOutput
from aeroforge.estimation.trajectory import coordinated_turn


def _ukf(x0, p0):
    """UKF with explicit alpha = 1e-3 (alpha has no default)."""
    return UnscentedKalmanFilter(x0, p0, alpha=1e-3)


Z3 = np.zeros(3)
F_REST = np.array([0.0, 0.0, -9.80665])  # specific force of a level body at rest (FRD)


def _eskf(p0=None, gate=DEFAULT_GATE_PROBABILITY, history=2.0):
    s = NavState(Z3, np.array([20.0, 0, 0]), np.array([1.0, 0, 0, 0]))
    return GnssInsEskf(
        s,
        np.eye(15) * 1e-2 if p0 is None else p0,
        InsNoise(1e-3, 1e-3),
        history=history,
        gate_probability=gate,
    )


def _advance(f, n=20, dt=0.01):
    for _ in range(n):
        f.propagate(Z3, F_REST, Z3, F_REST, dt)


def _snapshot(f):
    return (
        f.t,
        f.state,
        f.P.copy(),
        [(e.t, e.prior, e.p_prior.copy(), list(e.measurements)) for e in f._epochs],
        list(f.rejections),
        f.dropped_measurements,
    )


def _assert_unchanged(f, snap):
    t, state, p, epochs, rej, dropped = snap
    assert f.t == t and f.state is state and np.array_equal(f.P, p)
    assert len(f._epochs) == len(epochs)
    for e, (te, prior, pp, meas) in zip(f._epochs, epochs, strict=True):
        assert e.t == te and e.prior is prior and np.array_equal(e.p_prior, pp)
        assert e.measurements == meas
    assert f.rejections == rej and f.dropped_measurements == dropped


# --- D2: noise covariance validation in the generic filters -------------------------------------


UNITS = [
    np.ones(3),
    np.array([1e3, 1e-3, 1.0]),
    np.array([1e-6, 1e6, 1.0]),
    np.array([1e-30, 1e30, 1.0]),
    np.array([1e30, 1.0, 1e-30]),
]


def _in_units(m, d):
    return d[:, None] * m * d[None, :]


def test_as_noise_covariance_tolerance_edges():
    """Asymmetry / negative eigenvalue at 0.1x the documented tolerance pass, at 10x fail.

    The strict tolerance is scale-free (unit-invariant): ``noise_cov_rtol(n)`` on the correlation form,
    so every case is also run in other units (``D M D``, D up to 1e±30) and must give the same
    verdict. A negative variance on a component with no other scale is always rejected.
    """
    tol = noise_cov_rtol(3)
    assert tol == 2 * 3 * 5 * NOISE_COV_RTOL
    base = np.diag([4.0, 1.0, 0.0])  # singular PSD is allowed
    assert np.array_equal(as_noise_covariance(base, 3, "Q"), base)
    assert np.array_equal(as_noise_covariance(np.zeros((3, 3)), 3, "Q"), np.zeros((3, 3)))
    for factor, ok in ((0.1, True), (10.0, False)):
        a = base.copy()  # asymmetry, measured against d0*d1 = 2
        a[0, 1] = factor * tol * 2.0
        c = 1.0 + factor * tol  # correlation just above 1: lambda_min = -(c - 1)
        b = np.array([[1.0, c, 0.0], [c, 1.0, 0.0], [0.0, 0.0, 0.0]])
        for m, msg in ((a, "not symmetric"), (b, "not positive semi-definite")):
            for d in UNITS:
                md = _in_units(m, d)
                if ok:
                    out = as_noise_covariance(md, 3, "Q")
                    assert np.array_equal(out, out.T)
                    assert np.all(np.diag(out) >= 0.0)
                else:
                    with pytest.raises(CovarianceError, match=msg):
                        as_noise_covariance(md, 3, "Q")
    neg = base.copy()
    neg[2, 2] = -0.1 * tol * 4.0  # negative variance with no scale of its own
    with pytest.raises(CovarianceError, match="negative variance"):
        as_noise_covariance(neg, 3, "Q")
    with pytest.raises(ValueError, match="shape"):
        as_noise_covariance(np.eye(2), 3, "R")
    # scalars broadcast to a multiple of the identity, as before
    assert np.array_equal(as_noise_covariance(2.0, 2, "R"), 2.0 * np.eye(2))


@pytest.mark.parametrize("where", ["row", "column", "both"])
@pytest.mark.parametrize("size", [5.0, 1e-300])
def test_zero_variance_component_needs_exactly_zero_row_and_column(where, size):
    """F6 / T1: a zero-variance component's covariances are checked in its row AND column,
    with no tolerance (even 1e-300 next to unit variances is rejected), in every unit system."""
    m = np.diag([1.0, 2.0, 0.0])
    if where in ("row", "both"):
        m[2, 0] = size
    if where in ("column", "both"):
        m[0, 2] = size
    for d in UNITS:
        md = _in_units(m, d)
        if not np.any(md[2, :2]) and not np.any(md[:2, 2]):
            continue  # the covariance underflowed to an exact 0 in these units: nothing to test
        with pytest.raises(CovarianceError, match="zero variance"):
            as_noise_covariance(md, 3, "R")
    # an asymmetric zero-variance input can never reach a filter (KF posterior check, T1)
    kf = KalmanFilter(np.zeros(3), 10.0 * np.eye(3))
    with pytest.raises(CovarianceError):
        kf.update(np.zeros(3), np.eye(3), m)


@pytest.mark.parametrize(
    "m",
    [
        np.array([[1e12, 1e3], [1e3, 0.0]]),  # T2: zero variance, covariance 1e-9·max|M|
        np.array([[1e12, 1e3], [1e3, -1e-7]]),  # T2: negative variance within 1e-9 of its row
        np.array([[1e12, 0.0], [0.0, -1e-300]]),  # tiny negative variance, no covariance
    ],
    ids=["zero-var", "neg-var-in-row", "tiny-neg-var"],
)
def test_zero_or_negative_variance_rejected_in_every_unit_system(m):
    """F6 / T2: the verdict on zero and negative variances does not depend on units."""
    n_tested = 0
    for d in ([1.0, 1.0], [1.0, 1e7], [1e-30, 1e30], [1e30, 1e-30]):
        md = _in_units(m, np.array(d))
        if md[1, 1] == 0.0 and not md[0, 1]:
            continue  # underflowed to an exactly valid matrix in these units
        n_tested += 1
        with pytest.raises(CovarianceError):
            as_noise_covariance(md, 2, "R")
    assert n_tested >= 3


def test_declared_error_path_edges():
    """F6: the declared-error (atol) path on the T1/T2 inputs.

    ``[[1, 5], [0, 0]]``: its symmetric part ``[[1, 2.5], [2.5, 0]]`` is 2.5 (absolute) from the
    nearest candidate that keeps the zero variance, so atol = 1 rejects; atol = 10 accepts a PSD
    projection whose change is ≤ 10 in every entry and which passes the strict rule. The T2
    matrix with atol = 1e3 (its covariance is then within the declared error of 0) is accepted.
    """
    bad = np.array([[1.0, 5.0], [0.0, 0.0]])
    with pytest.raises(CovarianceError, match="declared error"):
        as_noise_covariance(bad, 2, "R", atol=1.0)
    out, info = check_noise_covariance(bad, 2, "R", atol=10.0)
    assert info.projected and info.max_change <= 10.0 and info.max_change_ratio <= 1.0
    assert np.array_equal(out, out.T) and np.all(np.diag(out) >= 0.0)
    assert np.array_equal(info.change, out - bad)
    np.testing.assert_array_equal(as_noise_covariance(out, 2, "R"), out)  # strict accepts it
    t2 = np.array([[1e12, 1e3], [1e3, 0.0]])
    out2 = as_noise_covariance(t2, 2, "R", atol=np.array([[1.0, 1e3], [1e3, 1e-3]]))
    assert np.all(np.abs(out2 - t2) <= np.array([[1.0, 1e3], [1e3, 1e-3]]))
    as_noise_covariance(out2, 2, "R")
    with pytest.raises(ValueError, match="atol"):
        as_noise_covariance(np.eye(2), 2, "R", atol=-1.0)
    with pytest.raises(ValueError, match="atol"):
        as_noise_covariance(np.eye(2), 2, "R", atol=np.nan)
    # atol = 0 means "exact": a symmetric PSD matrix is returned unchanged, an asymmetric one not
    np.testing.assert_array_equal(
        as_noise_covariance(np.diag([4.0, 1.0]), 2, "R", atol=0.0), np.diag([4.0, 1.0])
    )
    with pytest.raises(CovarianceError):
        as_noise_covariance(np.array([[4.0, 1e-12], [0.0, 1.0]]), 2, "R", atol=0.0)


@pytest.mark.parametrize("ctor", [KalmanFilter, ExtendedKalmanFilter, _ukf])
@pytest.mark.parametrize(
    "bad", [-0.5 * np.eye(2), np.array([[1.0, 2.0], [2.0, 1.0]]), np.array([[1.0, 0.5], [0, 1]])]
)
def test_generic_filters_reject_bad_q_and_r_without_state_change(ctor, bad):
    f = ctor(np.zeros(2), np.eye(2))
    x, p = f.x.copy(), f.P.copy()
    with pytest.raises(CovarianceError):
        if ctor is KalmanFilter:
            f.predict(np.eye(2), bad)
        else:
            f.predict(lambda x: x, bad)
    with pytest.raises(CovarianceError):
        if ctor is KalmanFilter:
            f.update([0.0, 0.0], np.eye(2), bad)
        else:
            f.update([0.0, 0.0], lambda x: x, bad)
    assert np.array_equal(f.x, x) and np.array_equal(f.P, p)


def test_round_off_asymmetric_q_from_products_is_accepted():
    """A Q formed as G Qc Gᵀ in floating point is accepted (asymmetry ~ε, far below 1e-9)."""
    rng = np.random.default_rng(1)
    g = rng.standard_normal((4, 2))
    q = g @ np.diag([2.0, 3.0]) @ g.T + 1e-17 * rng.standard_normal((4, 4))
    kf = KalmanFilter(np.zeros(4), np.eye(4))
    kf.predict(np.eye(4), q)
    assert np.array_equal(kf.P, kf.P.T)


# --- D3 / D9: aiding measurement validation ------------------------------------------------------


@pytest.mark.parametrize(
    "make",
    [
        lambda: PositionMeasurement(Z3, -0.5 * np.eye(3)),
        lambda: VelocityMeasurement(Z3, np.array([[1.0, 2, 0], [2, 1, 0], [0, 0, 1]])),
        lambda: PositionMeasurement(Z3, np.array([[1.0, 0.1, 0], [0, 1, 0], [0, 0, 1]])),
        lambda: AltitudeMeasurement(100.0, -1.0),
        lambda: HeadingMeasurement(0.1, -1e-4),
        lambda: AirspeedMeasurement(20.0, -0.1),
    ],
)
def test_measurement_rejects_invalid_covariance(make):
    with pytest.raises(CovarianceError):
        make()


@pytest.mark.parametrize(
    "make",
    [
        lambda: PositionMeasurement(np.array([np.nan, 0, 0]), np.eye(3)),
        lambda: VelocityMeasurement(np.array([0, np.inf, 0]), np.eye(3)),
        lambda: PositionMeasurement(Z3, np.full((3, 3), np.nan)),
        lambda: AltitudeMeasurement(np.nan, 1.0),
        lambda: AltitudeMeasurement(100.0, 1.0, h_ref=np.nan),
        lambda: HeadingMeasurement(0.1, np.nan),
        lambda: AirspeedMeasurement(20.0, 0.1, wind=np.array([np.nan, 0, 0])),
    ],
)
def test_measurement_rejects_non_finite_inputs(make):
    with pytest.raises(ValueError, match="non-finite"):
        make()


def test_measurement_copies_inputs_and_checks_dimension():
    z = np.array([1.0, 2.0, 3.0])
    m = PositionMeasurement(z, np.eye(3))
    z[0] = np.nan  # later mutation of the caller's array cannot reach the measurement
    assert np.all(np.isfinite(m.z))
    with pytest.raises(ValueError, match="3 elements"):
        PositionMeasurement(np.zeros(2), np.eye(3))


# --- D1: Gauss–Markov bias in the mechanisation ---------------------------------------------------


def test_strapdown_step_random_walk_bias_is_unchanged_formula():
    """τ = ∞ must reproduce the original constant-bias scheme bit for bit (no silent change of
    every random-walk result), and the biases must be returned unchanged."""
    q0 = quat_normalize(np.array([0.9, 0.1, -0.2, 0.3]))
    s = NavState(np.array([1.0, 2, 3]), np.array([30.0, -1, 2]), q0, Z3 + 1e-3, Z3 + 0.02)
    g0, g1 = np.array([0.1, -0.2, 0.05]), np.array([0.12, -0.18, 0.04])
    a0, a1 = np.array([0.5, 0.1, -9.7]), np.array([0.6, 0.0, -9.9])
    dt = 0.01
    out = strapdown_step(s, g0, a0, g1, a1, dt)
    gn = np.array([0.0, 0.0, 9.80665])
    q1 = quat_normalize(quat_mul(q0, quat_exp((0.5 * (g0 + g1) - s.bg) * dt)))
    v1 = (
        s.v
        + 0.5 * ((quat_to_dcm(q0) @ (a0 - s.ba) + gn) + (quat_to_dcm(q1) @ (a1 - s.ba) + gn)) * dt
    )
    assert np.array_equal(out.q, q1) and np.array_equal(out.v, v1)
    assert np.array_equal(out.bg, s.bg) and np.array_equal(out.ba, s.ba)


def test_strapdown_step_gauss_markov_bias_uses_both_ends_of_the_step():
    """With τ < ∞ the returned biases are b·e^{−Δt/τ} and the accelerometer bias enters the
    trapezoid at both ends: zero rate and attitude, f = b(t) exactly ⇒ v stays 0."""
    tau, dt = 5.0, 0.1
    ba0 = np.array([0.3, -0.2, 0.0])
    s = NavState(Z3, Z3, np.array([1.0, 0, 0, 0]), Z3, ba0)
    decay = np.exp(-dt / tau)
    out = strapdown_step(
        s, Z3, ba0 + F_REST, Z3, ba0 * decay + F_REST, dt, accel_bias_tau=tau, gyro_bias_tau=tau
    )
    np.testing.assert_allclose(out.ba, ba0 * decay, rtol=1e-15)
    np.testing.assert_allclose(out.v, 0.0, atol=1e-15)


# --- D4 / D8: delayed-measurement history -------------------------------------------------------


def test_delayed_measurement_raising_before_replay_leaves_filter_untouched():
    f = _eskf()
    _advance(f)
    snap = _snapshot(f)
    # Relative airspeed 0 at every epoch ⇒ linearize raises at the time of validity.
    with pytest.raises(ValueError, match="zero relative speed"):
        f.update(AirspeedMeasurement(0.0, 0.01, wind=np.array([20.0, 0, 0])), t_valid=0.10)
    _assert_unchanged(f, snap)
    assert f.update(PositionMeasurement(np.array([1.0, 0, 0]), np.eye(3)), t_valid=0.05)


def test_failure_during_replay_is_transactional():
    """An exception from a *stored* measurement during the replay must leave state and history
    exactly as before: accept an airspeed at 0.15 s (relative speed 1 m/s), then insert a
    delayed, very accurate velocity fix at 0.05 s that pulls the velocity onto the wind
    (relative speed ≲ 1e-6 m/s at 0.15 s) so the replayed airspeed update raises. Attitude and
    bias priors are tiny so the velocity fix does not leak into them through cross-covariance."""
    f = _eskf(np.diag(np.r_[[1e-2] * 6, [1e-10] * 9]), gate=None)
    _advance(f, 15)
    assert f.update(AirspeedMeasurement(1.0, 0.01, wind=np.array([19.0, 0, 0]))).accepted
    _advance(f, 5)
    snap = _snapshot(f)
    with pytest.raises(ValueError, match="zero relative speed"):
        f.update(VelocityMeasurement(np.array([19.0, 0, 0]), 1e-14 * np.eye(3)), t_valid=0.05)
    _assert_unchanged(f, snap)


def test_gated_delayed_measurement_is_not_stored_and_replay_is_unaffected():
    a, b = _eskf(), _eskf()
    _advance(a)
    _advance(b)
    snap = _snapshot(a)
    r = a.update(PositionMeasurement(np.array([1e5, 0, 0]), np.eye(3)), t_valid=0.10)
    assert r is not None and not r.accepted and np.all(r.gain == 0.0)
    _, _, _, _, rej, _ = snap
    assert len(a.rejections) == len(rej) + 1 and a.rejections[-1].reason == "innovation_gate"
    a.rejections.pop()
    _assert_unchanged(a, snap)
    good = PositionMeasurement(np.array([0.5, 0, 0]), np.eye(3))
    ra, rb = a.update(good, t_valid=0.05), b.update(good, t_valid=0.05)
    assert ra.accepted and rb.accepted
    assert np.array_equal(a.P, b.P) and np.array_equal(a.state.p, b.state.p)


def test_time_of_validity_checks():
    f = _eskf(history=0.1)
    _advance(f)  # t = 0.2 s; history holds epochs in [0.1, 0.2] s
    snap = _snapshot(f)
    for bad in (0.2 + 1e-6, 0.155, np.nan, np.inf):
        with pytest.raises(ValueError, match="t_valid"):
            f.update(PositionMeasurement(Z3, np.eye(3)), t_valid=bad)
    _assert_unchanged(f, snap)
    # A stale fix (older than the window) is still dropped, counted and recorded.
    assert f.update(PositionMeasurement(Z3, np.eye(3)), t_valid=0.05) is None
    assert f.dropped_measurements == 1
    rej = f.rejections[-1]
    assert (rej.reason, rej.kind, rej.dof, rej.t_valid) == (
        "outside_history",
        "PositionMeasurement",
        3,
        0.05,
    )
    assert np.isnan(rej.nis) and np.isnan(rej.threshold)
    # t_valid equal to the current time to round-off is the "now" path.
    assert f.update(PositionMeasurement(Z3, np.eye(3)), t_valid=f.t + 1e-12).accepted


# --- D5: innovation gate ------------------------------------------------------------------------


def test_gate_thresholds_match_closed_form_chi_square_quantiles():
    """Independent check of the SciPy quantile: for m = 2, CDF = 1 − e^{−x/2} ⇒
    χ²_p(2) = −2 ln(1 − p) = 18.4207 at p = 0.9999; for m = 1, χ²_p(1) = (Φ⁻¹((1+p)/2))²."""
    from statistics import NormalDist

    f = _eskf()
    assert f._gate_threshold(2) == pytest.approx(-2.0 * np.log(1e-4), rel=1e-12)
    z = NormalDist().inv_cdf((1.0 + 0.9999) / 2.0)
    assert f._gate_threshold(1) == pytest.approx(z * z, rel=1e-10)
    assert _eskf(gate=None)._gate_threshold(3) == np.inf


def test_gross_outlier_is_gated_and_recorded_with_state_untouched():
    p0 = np.eye(15) * 1e-2
    p0[0:3, 6:9] = p0[6:9, 0:3] = 9e-3 * np.eye(3)
    f = _eskf(p0)
    snap = _snapshot(f)
    r = f.update(PositionMeasurement(np.array([1e5, 0.0, 0.0]), np.eye(3)))
    assert not r.accepted and np.all(r.gain == 0.0)
    assert r.nis > r.threshold == pytest.approx(f._gate_threshold(3))
    rej = f.rejections[-1]
    assert rej.reason == "innovation_gate" and rej.dof == 3 and rej.nis == r.nis
    assert rej.t_valid == rej.t_filter == 0.0
    f.rejections.pop()
    _assert_unchanged(f, snap)


def test_gate_boundary_and_opt_out():
    """A 1-D altitude innovation just below / above the gate threshold is accepted / rejected;
    with ``gate_probability=None`` the outlier is applied (documented opt-out)."""
    f = _eskf(np.eye(15))
    s_y = 1.0 + 1.0  # P_zz + r
    thr = f._gate_threshold(1)
    y_in, y_out = np.sqrt(0.999 * thr * s_y), np.sqrt(1.001 * thr * s_y)
    # AltitudeMeasurement: y = z − (h_ref − p_D) = z at p_D = 0, h_ref = 0
    assert f.update(AltitudeMeasurement(y_out, 1.0)).accepted is False
    assert f.update(AltitudeMeasurement(y_in, 1.0)).accepted is True
    g = _eskf(np.eye(15), gate=None)
    assert g.update(AltitudeMeasurement(1e6, 1.0)).accepted
    with pytest.raises(ValueError, match="gate_probability"):
        _eskf(gate=1.0)
    with pytest.raises(ValueError, match="gate_probability"):
        _eskf(gate=0.0)


def test_driver_records_rejections_and_excludes_them_from_nis_log():
    dt = 0.01
    t = np.arange(0.0, 2.0 + dt / 2, dt)
    tr = coordinated_turn(50.0, 0.1).sample(t)
    z = np.zeros_like(tr.omega_b)
    imu = ImuOutput(tr.omega_b, tr.f_b, z, z, np.zeros(3), np.zeros(3))  # ideal IMU
    s0 = NavState(tr.p[0], tr.v[0], tr.q[0])
    f = GnssInsEskf(s0, np.eye(15) * 1e-2, InsNoise(1e-4, 1e-3))
    ev = [
        AidingEvent(0.5, 0.5, PositionMeasurement(tr.p[50], np.eye(3))),
        AidingEvent(1.0, 1.2, PositionMeasurement(tr.p[100] + 1e4, np.eye(3))),  # outlier
        AidingEvent(1.5, 1.5, PositionMeasurement(tr.p[150], np.eye(3))),
    ]
    run = run_gnss_ins(f, tr, imu, ev)
    assert [n[0] for n in run.nis] == [0.5, 1.5]
    assert len(run.rejections) == 1
    rej = run.rejections[0]
    assert (rej.reason, rej.t_valid) == ("innovation_gate", 1.0)
    assert rej.t_filter == pytest.approx(1.2)


# --- D6 / D7: noise-model validation ------------------------------------------------------------


@pytest.mark.parametrize(
    "kwargs",
    [
        {"gyro_bias_tau": 0.0},
        {"accel_bias_tau": -1.0},
        {"gyro_bias_tau": np.nan},
        {"gyro_arw": -1e-3},
        {"accel_vrw": np.inf},
        {"gyro_bias_density": np.nan},
        {"accel_bias_density": -1e-6},
    ],
)
def test_ins_noise_rejects_invalid_parameters(kwargs):
    base = {"gyro_arw": 1e-3, "accel_vrw": 1e-3}
    with pytest.raises(ValueError, match="InsNoise"):
        InsNoise(**{**base, **kwargs})


def test_ins_noise_accepts_valid_bias_models():
    InsNoise(1e-3, 1e-3, 1e-5, 1e-4, gyro_bias_tau=np.inf, accel_bias_tau=30.0)
    # constant turn-on bias + random walk: the RW state absorbs b₀ through P₀ — still allowed
    p = InertialSensorParams(1e-3, bias_initial_sigma=1e-3, bias_random_walk=1e-6)
    n = InsNoise.from_sensor_params(p, p)
    assert n.gyro_bias_tau == np.inf and n.gyro_bias_density == 1e-6
    with pytest.raises(ValueError, match="turn-on bias"):
        InsNoise.from_sensor_params(
            InertialSensorParams(1e-3), InertialSensorParams(1e-3, 1e-3, gm_sigma=1e-3, gm_tau=9)
        )


_SQRT_MAX = 1.3407807929942596e154  # largest binary64 whose square is finite


@pytest.mark.parametrize(
    ("disc", "dt", "outcome"),
    [
        ("van_loan", 0.01, (ValueError, "expm error estimate overflows")),
        ("van_loan", 10.0, (ValueError, "the result overflows")),
        ("first_order", 0.01, None),  # Q_d ≈ 1.1e305: finite, validated and committed
        ("first_order", 10.0, (ValueError, "the result overflows")),
    ],
)
def test_huge_finite_densities_fail_cleanly_at_propagate(disc, dt, outcome):
    """N2, propagate side (restored in round 4; the round-3 adaptation of the verifier's test
    moved the check to ``InsNoise`` and dropped this path). A density of √max/2 passes
    ``InsNoise``; ``propagate`` then either raises the measured library error with nothing
    changed, or commits only finite, validated values. The outcomes (exception class and
    path) are asserted exactly, so a change of path is noticed.

    Each is decided with a margin of at least a factor 2.5 in ``Q_c`` (``∝ density²``),
    not by rounding: sweeping the density over [0.25, 1)·√max (301 points), on Accelerate
    and on OpenBLAS, every row has the outcome below throughout ``Q_c ∈ [DBL_MAX/10,
    DBL_MAX)`` (here ``Q_c = DBL_MAX/4``). The only change below is ``first_order``/10 s,
    which commits a finite ``P`` below ``Q_c = 0.1·DBL_MAX`` (factor 2.5). At √max itself
    (``Q_c`` within an ulp of ``DBL_MAX``) the outcome is decided by the last bit: the
    ``van_loan`` rows and ``first_order``/10 s raise ``CovarianceError`` from the congruence
    bound there with OpenBLAS (and ``van_loan``/0.01 the expm-estimate ``ValueError`` with
    Accelerate), and the first congruence of ``first_order``/0.01 rounds to inf with OpenBLAS
    only (#131). The rows used to sit there."""
    gy, ac = np.array([0.01, 0.02, 0.1]), np.array([0.1, 0.0, -9.8])
    s0 = NavState(np.zeros(3), np.array([50.0, 0.0, 0.0]), quat_from_euler(0.1, 0.05, 1.0))
    lim = _SQRT_MAX / 2
    f = GnssInsEskf(s0, np.eye(15) * 1e-2, InsNoise(lim, lim, lim, lim), discretization=disc)
    before = (
        [np.copy(getattr(f.state, k)) for k in ("p", "v", "q", "bg", "ba")],
        f.P.copy(),
        f.t,
        len(f._epochs),
        f.last_process_noise,
    )
    with np.errstate(all="ignore"):
        if outcome is None:
            f.propagate(gy, ac, gy, ac, dt)
            assert np.all(np.isfinite(f.P))
            assert np.all(np.isfinite(f.last_process_noise[0].qd))
            assert f.last_process_noise[1].decision in ("within_atol", "not_excluded")
            return
        with pytest.raises(outcome[0], match=outcome[1]) as exc:
            f.propagate(gy, ac, gy, ac, dt)
        assert type(exc.value) is outcome[0]
    after = (
        [getattr(f.state, k) for k in ("p", "v", "q", "bg", "ba")],
        f.P,
        f.t,
        len(f._epochs),
        f.last_process_noise,
    )
    assert all(np.array_equal(x, y) for x, y in zip(before[0], after[0], strict=True))
    assert np.array_equal(before[1], after[1])
    assert before[2:4] == after[2:4]
    assert after[4] is before[4]


def test_symmetrize_does_not_overflow_a_finite_matrix():
    """``(P + Pᵀ)/2`` of finite entries above DBL_MAX/2 is finite; the sum must not be formed
    first. Wherever the plain formula is finite the result is that, bit for bit."""
    from aeroforge.estimation import symmetrize

    big = np.array([[1.5e308, 1.0e308], [1.0e308 * (1 + 2**-52), 1.7e308]])
    s = symmetrize(big)
    assert np.all(np.isfinite(s)) and np.array_equal(s, s.T)
    assert s[0, 0] == 1.5e308 and s[1, 1] == 1.7e308
    rng = np.random.default_rng(5)
    for scale in (1.0, 1e-300, 1e300):
        a = rng.normal(size=(6, 6)) * scale
        assert np.array_equal(symmetrize(a), 0.5 * (a + a.T))


def test_eskf_prediction_commits_only_a_finite_covariance():
    """Q_d of about 1.1e308 at first-order 10 s (density √max/4) and Φ P Φᵀ + Q_d finite: the
    predicted P is committed and finite (its symmetrisation used to overflow to inf on the
    diagonal and commit it). With P₀ = 1e307·I, Φ P Φᵀ overflows: CovarianceError, nothing
    committed (it used to commit an infinite P)."""
    gy, ac = np.array([0.01, 0.02, 0.1]), np.array([0.1, 0.0, -9.8])
    s0 = NavState(np.zeros(3), np.array([50.0, 0.0, 0.0]), quat_from_euler(0.1, 0.05, 1.0))
    d = _SQRT_MAX / 4
    f = GnssInsEskf(s0, np.eye(15) * 1e-2, InsNoise(d, d, d, d), discretization="first_order")
    with np.errstate(all="ignore"):
        f.propagate(gy, ac, gy, ac, 10.0)
    assert np.all(np.isfinite(f.P)) and np.max(np.diag(f.P)) > 1e308
    f = GnssInsEskf(s0, np.eye(15) * 1e307, InsNoise(1e-3, 1e-3, 1e-4, 1e-4),
                    discretization="first_order")  # fmt: skip
    p_before, t_before = f.P.copy(), f.t
    with pytest.raises(CovarianceError, match="predicted covariance"):
        f.propagate(gy, ac, gy, ac, 1.0)
    assert np.array_equal(f.P, p_before) and f.t == t_before
