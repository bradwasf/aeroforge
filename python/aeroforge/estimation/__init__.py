"""State estimation: KF / EKF / UKF, sensor models, GNSS/INS error-state EKF, consistency tools.

Pure NumPy/SciPy. Frames, units and quaternion convention follow ``docs/conventions.md``; see
``docs/modules/estimation.md`` for the equations, assumptions and validity domain.
"""

from aeroforge.estimation._linalg import CovarianceError, checked_cholesky, symmetrize
from aeroforge.estimation.consistency import (
    ConsistencyResult,
    allan_deviation,
    average_consistency,
    bonferroni_check,
    chi2_interval,
    covariance_scale_from_nis,
    monte_carlo,
    nees,
    nis,
    run_rng,
    white_noise_density_from_allan,
)
from aeroforge.estimation.discretize import first_order, van_loan
from aeroforge.estimation.ekf import ExtendedKalmanFilter, numerical_jacobian
from aeroforge.estimation.kf import KalmanFilter, UpdateResult
from aeroforge.estimation.ukf import MerweScaledSigmaPoints, UnscentedKalmanFilter

__all__ = [
    "ConsistencyResult",
    "CovarianceError",
    "ExtendedKalmanFilter",
    "KalmanFilter",
    "MerweScaledSigmaPoints",
    "UnscentedKalmanFilter",
    "UpdateResult",
    "allan_deviation",
    "average_consistency",
    "bonferroni_check",
    "checked_cholesky",
    "chi2_interval",
    "covariance_scale_from_nis",
    "first_order",
    "monte_carlo",
    "nees",
    "nis",
    "numerical_jacobian",
    "run_rng",
    "symmetrize",
    "van_loan",
    "white_noise_density_from_allan",
]
