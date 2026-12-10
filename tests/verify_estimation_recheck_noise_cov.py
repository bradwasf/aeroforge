# ruff: noqa: RUF002
"""Re-check of D2/D3 (noise-covariance validation, ``as_noise_covariance``) and of the changed
PR test ``test_non_positive_definite_covariance_is_reported``.

Expectations, written before the first run
------------------------------------------
A noise covariance is valid iff it is symmetric positive semi-definite. Whether a given matrix
is a valid covariance does not depend on the units of its components: with ``D`` a positive
diagonal matrix (a change of units), ``M`` is PSD iff ``D M D`` is PSD. So an acceptance test
for "is a covariance up to round-off" must be (approximately) invariant under ``M → D M D``.

1. Must be ACCEPTED (round-off or exact singularity, never a modelling error):
   * exactly singular PSD matrices (rank-deficient ``A Aᵀ``, ``G Qc Gᵀ`` of the 15-state INS),
     also after diagonal rescaling by 1e-6…1e6;
   * ``V diag(λ) Vᵀ`` with ``λ_min = −1e-13·λ_max`` (round-off level: eigvalsh itself is only
     accurate to ≈ n·ε·‖M‖ ≈ 1e-15·‖M‖);
   * a valid matrix with a 1e18 dynamic range, ``diag(1e6, 1e-12)``.
2. Must be REJECTED (a meaningfully negative variance — relative to the component's own scale):
   * ``V diag(λ) Vᵀ`` with ``λ_min = −1e-6·λ_max``;
   * ``diag(1, −1e-4)`` and the same matrix in other units, ``diag(1e6, −1e-4)``
     (first component m → mm): negative variance −1e-4 is 100 % of nothing — it is never
     round-off of a PSD matrix whose own diagonal entry is −1e-4;
   * a 2×2 matrix with correlation coefficient 1000 (``[[1e6, 1], [1, 1e-12]]``).
3. After a rejection the filter state (x, P) is bit-identical (KF, EKF, UKF, ESKF).
4. The changed PR test: the late ``innovation covariance`` check must still be reachable with
   a valid (PSD) R; it is, for any filter, when ``H P Hᵀ + R`` is singular.
"""

from __future__ import annotations

import numpy as np
import pytest
from aeroforge.estimation import (
    CovarianceError,
    ExtendedKalmanFilter,
    GnssInsEskf,
    InsNoise,
    KalmanFilter,
    NavState,
    PositionMeasurement,
    UnscentedKalmanFilter,
    as_noise_covariance,
)
from aeroforge.estimation.ins import error_dynamics
from aeroforge.estimation.sensors import ILLUSTRATIVE_ACCEL, ILLUSTRATIVE_GYRO


def _ukf(x0, p0):
    """UKF with alpha = 1e-3, the default these tests ran with until alpha lost it (D-035)."""
    return UnscentedKalmanFilter(x0, p0, alpha=1e-3)


RNG_SEED = 20261210
SCALINGS = [np.array([1.0, 1.0, 1.0]), np.array([1e-6, 1.0, 1e6]), np.array([1e3, 1e-3, 1.0])]


def _rotation(n, rng):
    q, r = np.linalg.qr(rng.standard_normal((n, n)))
    return q * np.sign(np.diag(r))


def _with_eigs(lams, rng):
    v = _rotation(len(lams), rng)
    return (v * lams) @ v.T


# --- 1. must be accepted ----------------------------------------------------------------------


@pytest.mark.parametrize("d", SCALINGS, ids=["unit", "1e-6..1e6", "mixed"])
def test_exactly_singular_psd_is_accepted_under_rescaling(d):
    rng = np.random.default_rng(RNG_SEED)
    a = rng.standard_normal((3, 1))
    m = a @ a.T  # rank 1; eigvalsh gives two ≈ ±ε·‖M‖ eigenvalues
    as_noise_covariance(d[:, None] * m * d[None, :], 3, "M")


def test_ins_process_noise_g_qc_gt_is_accepted():
    """``G Qc Gᵀ`` of the 15-state model is rank 12 with entries spanning ~1e-17…1e-4."""
    from dataclasses import replace

    noise = InsNoise.from_sensor_params(ILLUSTRATIVE_GYRO, ILLUSTRATIVE_ACCEL)
    s = NavState(np.zeros(3), np.array([30.0, 0, 0]), np.array([0.9, 0.1, -0.2, 0.3]))
    s = replace(s, q=s.q / np.linalg.norm(s.q))
    _f, g, qc = error_dynamics(s, np.array([0.1, -0.2, 0.3]), np.array([1.0, 0.5, -9.8]), noise)
    as_noise_covariance(g @ qc @ g.T, 15, "G Qc Gᵀ")


@pytest.mark.xfail(
    strict=True, reason="by design: round-off must be declared via atol (DECISIONS D-035)"
)
def test_round_off_negative_eigenvalue_is_accepted():
    rng = np.random.default_rng(RNG_SEED + 1)
    as_noise_covariance(_with_eigs(np.array([1.0, 0.3, -1e-13]), rng), 3, "M")


def test_valid_large_dynamic_range_is_accepted():
    as_noise_covariance(np.diag([1e6, 1e-12]), 2, "R")


# --- 2. must be rejected ----------------------------------------------------------------------


def test_meaningfully_negative_eigenvalue_is_rejected():
    rng = np.random.default_rng(RNG_SEED + 2)
    with pytest.raises(CovarianceError, match="positive semi-definite"):
        as_noise_covariance(_with_eigs(np.array([1.0, 0.3, -1e-6]), rng), 3, "M")


def test_negative_variance_is_rejected_in_unit_scale():
    with pytest.raises(CovarianceError):
        as_noise_covariance(np.diag([1.0, -1e-4]), 2, "R")


R1 = (
    "defect R1: as_noise_covariance measures negative eigenvalues and asymmetry against "
    "NOISE_COV_RTOL·max|entry| (_linalg.py:89-101), which is not invariant to a change of "
    "units: diag(1, -1e-4) is rejected but the same matrix with the first component in mm, "
    "diag(1e6, -1e-4), is accepted (threshold -1e-3), and so is a 'covariance' with "
    "correlation coefficient 1000; the KF then silently produces a negative variance"
)


@pytest.mark.parametrize(
    "m",
    [np.diag([1e6, -1e-4]), np.array([[1e6, 1.0], [1.0, 1e-12]])],
    ids=["neg-var-mm", "corr-1000"],
)
def test_unit_rescaled_indefinite_covariance_is_rejected(m):
    with pytest.raises(CovarianceError):
        as_noise_covariance(m, 2, "R")


def test_kf_does_not_silently_produce_negative_variance_from_rescaled_indefinite_r():
    kf = KalmanFilter(np.zeros(2), np.eye(2))
    try:
        kf.update([0.0, 0.0], np.eye(2), np.diag([1e6, -1e-4]))
    except CovarianceError:
        return  # rejected: the defect is fixed
    # Not rejected: the posterior must at least be a covariance.
    assert np.linalg.eigvalsh(kf.P).min() >= 0.0, np.diag(kf.P)


def test_eskf_measurement_rejects_rescaled_indefinite_r():
    with pytest.raises(CovarianceError):
        PositionMeasurement(np.zeros(3), np.diag([1e6, 1.0, -1e-4]))


# --- 3. state untouched after a rejection -------------------------------------------------------


@pytest.mark.parametrize("which", ["predict-Q", "update-R"])
@pytest.mark.parametrize("ctor", [KalmanFilter, ExtendedKalmanFilter, _ukf])
def test_rejected_noise_covariance_leaves_state_bit_identical(ctor, which):
    f = ctor(np.array([1.0, -2.0]), np.array([[2.0, 0.3], [0.3, 1.0]]))
    x, p = f.x.copy(), f.P.copy()
    bad = np.array([[1.0, 0.0], [0.0, -0.5]])
    with pytest.raises(CovarianceError):
        if which == "predict-Q":
            if ctor is KalmanFilter:
                f.predict(np.eye(2), bad)
            else:
                f.predict(lambda s: s, bad)
        elif ctor is KalmanFilter:
            f.update([0.0, 0.0], np.eye(2), bad)
        else:
            f.update([0.0, 0.0], lambda s: s, bad)
    assert np.array_equal(f.x, x) and np.array_equal(f.P, p)


def test_eskf_untouched_when_measurement_construction_fails():
    s = NavState(np.zeros(3), np.array([20.0, 0, 0]), np.array([1.0, 0, 0, 0]))
    f = GnssInsEskf(s, np.eye(15) * 1e-2, InsNoise(1e-3, 1e-3))
    st, p, n_ep = f.state, f.P.copy(), len(f._epochs)
    with pytest.raises(CovarianceError):
        f.update(PositionMeasurement(np.zeros(3), -np.eye(3)))
    assert f.state is st and np.array_equal(f.P, p) and len(f._epochs) == n_ep
    assert f.rejections == [] and f._epochs[-1].measurements == []


# --- 4. the changed PR test: late check still reachable -----------------------------------------


def test_late_innovation_covariance_check_reachable_with_valid_r():
    """S = H P Hᵀ + R singular with a valid PSD R (R = 0) and an uninformative H; KF and EKF
    must raise the late ``innovation covariance`` error and leave the state untouched."""
    for f in (KalmanFilter(np.zeros(2), np.eye(2)), ExtendedKalmanFilter(np.zeros(2), np.eye(2))):
        x, p = f.x.copy(), f.P.copy()
        with pytest.raises(CovarianceError, match="innovation covariance"):
            if isinstance(f, KalmanFilter):
                f.update([0.0], np.zeros((1, 2)), [[0.0]])
            else:
                f.update([0.0], lambda s: np.array([0.0]), [[0.0]], jac=lambda s: np.zeros((1, 2)))
        assert np.array_equal(f.x, x) and np.array_equal(f.P, p)
