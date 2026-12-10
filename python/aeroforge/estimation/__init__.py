"""State estimation: KF / EKF / UKF, sensor models, GNSS/INS error-state EKF, consistency tools.

Pure NumPy/SciPy. Frames, units and quaternion convention follow ``docs/conventions.md``; see
``docs/modules/estimation.md`` for the equations, assumptions and validity domain.
"""

from aeroforge.estimation._linalg import (
    NOISE_COV_RTOL,
    CovarianceError,
    as_noise_covariance,
    checked_cholesky,
    symmetrize,
)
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
from aeroforge.estimation.gnss_ins import (
    AidingEvent,
    InsRun,
    altitude_events,
    gnss_events,
    heading_events,
    run_gnss_ins,
)
from aeroforge.estimation.ins import (
    AirspeedMeasurement,
    AltitudeMeasurement,
    GnssInsEskf,
    HeadingMeasurement,
    InsNoise,
    MeasurementRejection,
    NavState,
    PositionMeasurement,
    VelocityMeasurement,
    strapdown_step,
)
from aeroforge.estimation.kf import KalmanFilter, UpdateResult
from aeroforge.estimation.sensors import (
    BarometricAltimeter,
    GnssFix,
    GnssModel,
    ImuModel,
    ImuOutput,
    InertialSensorParams,
    MagneticHeading,
    PitotAirspeed,
)
from aeroforge.estimation.trajectory import (
    AnalyticTrajectory,
    TruthSamples,
    coordinated_turn,
    manoeuvring_turn,
)
from aeroforge.estimation.ukf import MerweScaledSigmaPoints, UnscentedKalmanFilter

__all__ = [
    "NOISE_COV_RTOL",
    "AidingEvent",
    "AirspeedMeasurement",
    "AltitudeMeasurement",
    "AnalyticTrajectory",
    "BarometricAltimeter",
    "ConsistencyResult",
    "CovarianceError",
    "ExtendedKalmanFilter",
    "GnssFix",
    "GnssInsEskf",
    "GnssModel",
    "HeadingMeasurement",
    "ImuModel",
    "ImuOutput",
    "InertialSensorParams",
    "InsNoise",
    "InsRun",
    "KalmanFilter",
    "MagneticHeading",
    "MeasurementRejection",
    "MerweScaledSigmaPoints",
    "NavState",
    "PitotAirspeed",
    "PositionMeasurement",
    "TruthSamples",
    "UnscentedKalmanFilter",
    "UpdateResult",
    "VelocityMeasurement",
    "allan_deviation",
    "altitude_events",
    "as_noise_covariance",
    "average_consistency",
    "bonferroni_check",
    "checked_cholesky",
    "chi2_interval",
    "coordinated_turn",
    "covariance_scale_from_nis",
    "first_order",
    "gnss_events",
    "heading_events",
    "manoeuvring_turn",
    "monte_carlo",
    "nees",
    "nis",
    "numerical_jacobian",
    "run_gnss_ins",
    "run_rng",
    "strapdown_step",
    "symmetrize",
    "van_loan",
    "white_noise_density_from_allan",
]
