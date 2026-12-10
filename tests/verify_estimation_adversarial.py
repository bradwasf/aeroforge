"""Adversarial inputs: each must raise an informative error or be handled exactly; silent
corruption of the filter state is a defect (strict xfail with the defect named)."""

from __future__ import annotations

import numpy as np
import pytest
from aeroforge.estimation import (
    CovarianceError,
    ExtendedKalmanFilter,
    GnssInsEskf,
    InsNoise,
    KalmanFilter,
    MerweScaledSigmaPoints,
    NavState,
    PositionMeasurement,
    UnscentedKalmanFilter,
    nees,
    van_loan,
)

G = np.array([0.0, 0.0, -9.80665])
Z3 = np.zeros(3)


def _eskf(p0=None, history=2.0):
    s = NavState(Z3, np.array([20.0, 0, 0]), np.array([1.0, 0, 0, 0]))
    return GnssInsEskf(
        s, np.eye(15) * 1e-2 if p0 is None else p0, InsNoise(1e-3, 1e-3), history=history
    )


# --- handled correctly (regression guards) -----------------------------------------------------


@pytest.mark.parametrize("ctor", [KalmanFilter, ExtendedKalmanFilter, UnscentedKalmanFilter])
def test_non_pd_initial_covariance_raises_with_eigenvalue(ctor):
    with pytest.raises(CovarianceError, match="smallest eigenvalue"):
        ctor(np.zeros(2), np.array([[1.0, 2.0], [2.0, 1.0]]))
    with pytest.raises(CovarianceError, match="non-finite"):
        ctor(np.zeros(2), np.array([[1.0, np.nan], [np.nan, 1.0]]))


def test_nan_measurement_rejected_by_generic_filters_without_state_change():
    for f in (
        KalmanFilter(np.zeros(2), np.eye(2)),
        ExtendedKalmanFilter(np.zeros(2), np.eye(2)),
        UnscentedKalmanFilter(np.zeros(2), np.eye(2)),
    ):
        x, p = f.x.copy(), f.P.copy()
        with pytest.raises(ValueError, match="non-finite"):
            if isinstance(f, KalmanFilter):
                f.update([np.nan, 0.0], np.eye(2), np.eye(2))
            else:
                f.update([np.nan, 0.0], lambda x: x, np.eye(2))
        assert np.array_equal(f.x, x) and np.array_equal(f.P, p)


@pytest.mark.parametrize("dt", [0.0, -0.01, np.nan, np.inf])
def test_bad_time_steps_raise(dt):
    with pytest.raises(ValueError):
        van_loan(np.eye(2), np.eye(2), dt)
    with pytest.raises(ValueError):
        _eskf().propagate(Z3, G, Z3, G, dt)


def test_ukf_non_pd_posterior_is_caught_at_next_draw():
    u = UnscentedKalmanFilter(np.zeros(2), np.eye(2), MerweScaledSigmaPoints(2, 1.0))
    u.P = np.array([[1.0, 0.0], [0.0, -1e-3]])
    with pytest.raises(CovarianceError, match="sigma-point"):
        u.predict(lambda x: x, np.zeros((2, 2)))


def test_nees_of_indefinite_covariance_raises():
    with pytest.raises(CovarianceError):
        nees([1.0, 1.0], [[1.0, 0.0], [0.0, -1.0]])


def test_huge_innovation_in_linear_kf_is_exact_and_flagged_by_nis():
    """For a linear KF the covariance does not depend on y: a 1e12 innovation must leave P
    identical to the zero-innovation update and give NIS = y²/S."""
    a, b = KalmanFilter(np.zeros(1), np.eye(1)), KalmanFilter(np.zeros(1), np.eye(1))
    ra = a.update([1e12], [[1.0]], [[1.0]])
    b.update([0.0], [[1.0]], [[1.0]])
    assert np.array_equal(a.P, b.P)
    assert ra.nis == pytest.approx(1e24 / 2.0, rel=1e-14)


# --- defects -----------------------------------------------------------------------------------


@pytest.mark.xfail(
    strict=True,
    reason="defect: KalmanFilter/ExtendedKalmanFilter accept an indefinite Q in predict and an "
    "indefinite R in update (kf.py:110-116, 123-129; ekf.py:102-108, 124-133 only check shape and "
    "finiteness), silently producing a negative-definite P",
)
@pytest.mark.parametrize("which", ["Q", "R"])
def test_kf_rejects_indefinite_noise_covariances(which):
    kf = KalmanFilter(np.zeros(2), np.eye(2))
    with pytest.raises(CovarianceError):
        if which == "Q":
            kf.predict(np.eye(2), -2.0 * np.eye(2))
        else:
            kf.update([0.0, 0.0], np.eye(2), -0.5 * np.eye(2))


@pytest.mark.xfail(
    strict=True,
    reason="defect: GnssInsEskf._correct does not validate the measurement R "
    "(ins.py:419-424); an indefinite R yields a negative-definite P silently",
)
def test_eskf_rejects_indefinite_measurement_covariance():
    f = _eskf(np.eye(15))
    with pytest.raises((CovarianceError, ValueError)):
        f.update(PositionMeasurement(Z3, -0.5 * np.eye(3)))


@pytest.mark.xfail(
    strict=True,
    reason="defect: InsNoise accepts negative/zero correlation times and negative densities "
    "(ins.py:136-159 has no validation); τ<0 makes the bias model unstable silently",
)
def test_ins_noise_validates_parameters():
    with pytest.raises(ValueError):
        InsNoise(1e-3, 1e-3, 1e-5, 1e-4, gyro_bias_tau=-5.0)


@pytest.mark.xfail(
    strict=True,
    reason="defect: a NaN aiding measurement raises a misleading 'cannot normalise quaternion' "
    "error from inside the update instead of being rejected on input (ins.py:225-236, 416-425)",
)
def test_eskf_nan_measurement_rejected_with_informative_error():
    f = _eskf()
    with pytest.raises(ValueError, match=r"(?i)non-finite|measurement"):
        f.update(PositionMeasurement(np.array([np.nan, 0.0, 0.0]), np.eye(3)))


@pytest.mark.xfail(
    strict=True,
    reason="defect: a delayed measurement is appended to the epoch history before it is "
    "processed (ins.py:477); if it is rejected (e.g. NaN) it stays there and every later "
    "delayed update whose replay crosses that epoch raises for the whole history window",
)
def test_rejected_delayed_measurement_does_not_poison_history():
    f = _eskf()
    for _ in range(20):
        f.propagate(Z3, G, Z3, G, 0.01)
    with pytest.raises(ValueError):
        f.update(PositionMeasurement(np.array([np.nan, 0.0, 0.0]), np.eye(3)), t_valid=0.10)
    # A valid delayed fix at an earlier epoch must still be processed.
    assert f.update(PositionMeasurement(np.array([1.0, 0.0, 0.0]), np.eye(3)), t_valid=0.05)


@pytest.mark.xfail(
    strict=True,
    reason="defect: a measurement with t_valid in the future or between IMU epochs is silently "
    "dropped and counted as 'dropped' like a stale one (ins.py:467-474); it should raise",
)
@pytest.mark.parametrize("t_valid", [5.0, 0.105])
def test_eskf_rejects_future_or_off_grid_time_of_validity(t_valid):
    f = _eskf()
    for _ in range(20):
        f.propagate(Z3, G, Z3, G, 0.01)
    with pytest.raises(ValueError):
        f.update(PositionMeasurement(Z3, np.eye(3)), t_valid=t_valid)


@pytest.mark.xfail(
    strict=True,
    reason="defect: no innovation gate and no small-angle check: a gross GNSS outlier with "
    "position/attitude correlation injects an attitude correction of hundreds of rad and the "
    "reset Jacobian (ins.py:426-428) inflates P_θθ by 5 orders of magnitude, silently",
)
def test_eskf_does_not_silently_apply_gross_outlier():
    p0 = np.eye(15) * 1e-2
    p0[0:3, 6:9] = p0[6:9, 0:3] = 9e-3 * np.eye(3)
    f = _eskf(p0)
    p_th = np.diag(f.P)[6:9].copy()
    try:
        r = f.update(PositionMeasurement(np.array([1e5, 0.0, 0.0]), np.eye(3)))
    except ValueError:
        return  # rejecting is acceptable
    dth = (r.gain @ r.innovation)[6:9]
    assert np.linalg.norm(dth) < np.pi and np.all(np.diag(f.P)[6:9] <= p_th * 10)
