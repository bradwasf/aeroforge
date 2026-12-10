# ruff: noqa: RUF002  (mathematical notation in docstrings is intentional)
"""Seeded, deterministic sensor models for estimation studies.

Every model draws from an explicit ``numpy.random.Generator`` (or an integer seed), so the same
seed reproduces the same measurement sequence bit-for-bit. All parameters are SI and their
units are stated on each field. **No default here describes a real product**: the
``ILLUSTRATIVE_*`` presets are round numbers chosen only to exercise the code and are labelled
as illustrative wherever they are used.

Inertial sensor error model (per axis, sample period ``Δt``)::

    y_k = (1 + s) x_k + b_k + n_k,          n_k ~ N(0, N²/Δt)
    b_k = b₀ + r_k + g_k
    r_{k+1} = r_k + K √Δt w_k                         (bias random walk)
    g_{k+1} = e^{−Δt/τ} g_k + σ_gm √(1 − e^{−2Δt/τ}) w'_k   (first-order Gauss–Markov)

``N`` is the white-noise density (angle random walk in rad/√s for a gyro, velocity random walk
in m/s/√s for an accelerometer): the integral of the white term over ``t`` has standard deviation
``N √t`` (Woodman 2007, eqs. 5–6, with ``N = σ √Δt``). ``K`` is the bias random-walk density
(rad/s/√s or m/s²/√s). The Gauss–Markov term is stationary with standard deviation ``σ_gm``
and correlation time ``τ``; its exact discretisation above is the solution of
``ġ = −g/τ + w``, ``E[w wᵀ] = (2σ_gm²/τ) δ``. ``s`` is a constant scale-factor error drawn once
per run, ``b₀`` a constant turn-on bias drawn once per run. Flicker ("bias instability") noise
is **not** modelled.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from numpy.typing import ArrayLike

from aeroforge.estimation._linalg import FloatArray
from aeroforge.estimation.quaternion import euler_from_quat, wrap_angle

STANDARD_GRAVITY = 9.80665
"""Standard acceleration of gravity g_n (m/s², exact by definition; NIST SP 811)."""


def _rng(seed: int | np.random.Generator) -> np.random.Generator:
    if isinstance(seed, np.random.Generator):
        return seed
    return np.random.Generator(np.random.PCG64(np.random.SeedSequence(int(seed))))


def sample_indices(n_samples: int, dt: float, rate_hz: float) -> FloatArray:
    """Indices of a base grid (period ``dt``) at which an aiding sensor of ``rate_hz`` samples.

    ``1/(rate_hz·dt)`` must be an integer (to 1e-9 relative) so that aiding epochs fall exactly on
    the IMU grid; this keeps the simulation free of interpolation error.
    """
    stride_f = 1.0 / (rate_hz * dt)
    stride = round(stride_f)
    if stride < 1 or abs(stride_f - stride) > 1e-9 * stride_f:
        raise ValueError(f"1/(rate·dt) = {stride_f} must be a positive integer")
    return np.arange(0, n_samples, stride)


@dataclass(frozen=True)
class InertialSensorParams:
    """Error parameters of a 3-axis inertial sensor (gyro or accelerometer).

    Units below are for a gyro / accelerometer respectively.

    Attributes
    ----------
    white_noise_density : float
        ``N``: ARW (rad/√s) or VRW (m/s/√s).
    bias_initial_sigma : float
        Std of the constant turn-on bias ``b₀`` (rad/s or m/s²).
    bias_random_walk : float
        ``K``: bias random-walk density (rad/s/√s or m/s²/√s).
    gm_sigma : float
        Steady-state std of the Gauss–Markov bias (rad/s or m/s²); 0 disables it.
    gm_tau : float
        Gauss–Markov correlation time (s).
    scale_factor_sigma : float
        Std of the per-axis constant scale-factor error ``s`` (dimensionless).
    """

    white_noise_density: float = 0.0
    bias_initial_sigma: float = 0.0
    bias_random_walk: float = 0.0
    gm_sigma: float = 0.0
    gm_tau: float = np.inf
    scale_factor_sigma: float = 0.0

    def __post_init__(self) -> None:
        for name in (
            "white_noise_density",
            "bias_initial_sigma",
            "bias_random_walk",
            "gm_sigma",
            "scale_factor_sigma",
        ):
            v = getattr(self, name)
            if not (np.isfinite(v) and v >= 0.0):
                raise ValueError(f"{name} must be finite and >= 0, got {v}")
        if self.gm_sigma > 0.0 and not (self.gm_tau > 0.0 and np.isfinite(self.gm_tau)):
            raise ValueError("gm_tau must be positive and finite when gm_sigma > 0")


@dataclass(frozen=True)
class ImuOutput:
    """Simulated IMU samples and the realised error states (truth for NEES).

    Attributes
    ----------
    gyro : (K, 3) ndarray
        Measured angular rate (rad/s), body FRD.
    accel : (K, 3) ndarray
        Measured specific force (m/s²), body FRD.
    gyro_bias, accel_bias : (K, 3) ndarray
        Realised total bias at each sample.
    gyro_scale, accel_scale : (3,) ndarray
        Realised scale-factor errors.
    """

    gyro: FloatArray
    accel: FloatArray
    gyro_bias: FloatArray
    accel_bias: FloatArray
    gyro_scale: FloatArray
    accel_scale: FloatArray


def _simulate_inertial(
    truth: FloatArray, dt: float, p: InertialSensorParams, rng: np.random.Generator
) -> tuple[FloatArray, FloatArray, FloatArray]:
    k = truth.shape[0]
    scale = rng.standard_normal(3) * p.scale_factor_sigma
    b0 = rng.standard_normal(3) * p.bias_initial_sigma
    w_rw = rng.standard_normal((k, 3))
    w_gm = rng.standard_normal((k, 3))
    noise = rng.standard_normal((k, 3)) * (p.white_noise_density / np.sqrt(dt))
    rw = np.zeros((k, 3))
    if k > 1:
        rw[1:] = np.cumsum(w_rw[:-1] * (p.bias_random_walk * np.sqrt(dt)), axis=0)
    gm = np.zeros((k, 3))
    if p.gm_sigma > 0.0:
        phi = np.exp(-dt / p.gm_tau)
        drive = p.gm_sigma * np.sqrt(-np.expm1(-2.0 * dt / p.gm_tau))
        gm[0] = p.gm_sigma * w_gm[0]  # stationary start
        for i in range(1, k):
            gm[i] = phi * gm[i - 1] + drive * w_gm[i]
    bias = b0 + rw + gm
    meas = truth * (1.0 + scale) + bias + noise
    return meas, bias, scale


@dataclass(frozen=True)
class ImuModel:
    """Strapdown IMU (gyro triad + accelerometer triad) aligned with body FRD axes.

    Parameters
    ----------
    gyro, accel : InertialSensorParams
        Error parameters (gyro units rad, s; accelerometer units m, s).
    """

    gyro: InertialSensorParams = field(default_factory=InertialSensorParams)
    accel: InertialSensorParams = field(default_factory=InertialSensorParams)

    def simulate(
        self,
        omega_b: ArrayLike,
        f_b: ArrayLike,
        dt: float,
        seed: int | np.random.Generator,
    ) -> ImuOutput:
        """Corrupt true body rates ``omega_b`` (rad/s) and specific force ``f_b`` (m/s²).

        Both are ``(K, 3)`` arrays sampled every ``dt`` seconds.
        """
        if not dt > 0.0:
            raise ValueError("dt must be positive")
        rng = _rng(seed)
        w = np.asarray(omega_b, dtype=np.float64).reshape(-1, 3)
        f = np.asarray(f_b, dtype=np.float64).reshape(-1, 3)
        if w.shape != f.shape:
            raise ValueError("omega_b and f_b must have the same shape")
        g, bg, sg = _simulate_inertial(w, dt, self.gyro, rng)
        a, ba, sa = _simulate_inertial(f, dt, self.accel, rng)
        return ImuOutput(g, a, bg, ba, sg, sa)


@dataclass(frozen=True)
class GnssFix:
    """One GNSS position/velocity solution.

    Attributes
    ----------
    t_valid : float
        Time of validity (s).
    t_available : float
        Time at which the solution reaches the navigation filter, ``t_valid + latency`` (s).
    position : (3,) ndarray
        NED position (m) of the antenna, assumed co-located with the IMU.
    velocity : (3,) ndarray
        NED velocity (m/s).
    """

    t_valid: float
    t_available: float
    position: FloatArray
    velocity: FloatArray


@dataclass(frozen=True)
class GnssModel:
    """Loosely-coupled GNSS receiver output: white position/velocity noise, latency, outages.

    Attributes
    ----------
    position_sigma : (3,) tuple
        Std of N, E, D position noise (m).
    velocity_sigma : (3,) tuple
        Std of N, E, D velocity noise (m/s).
    rate_hz : float
        Solution rate (Hz).
    latency : float
        Delay between validity and availability (s), ``>= 0``.
    outages : tuple of (start, end)
        Closed intervals (s) of ``t_valid`` with no solution.

    Notes
    -----
    Real receiver errors are time-correlated (multipath, atmospheric delays); this model's white
    errors are the assumption under which a loosely-coupled filter without error-state
    augmentation is consistent.
    """

    position_sigma: tuple[float, float, float] = (1.0, 1.0, 1.0)
    velocity_sigma: tuple[float, float, float] = (0.1, 0.1, 0.1)
    rate_hz: float = 1.0
    latency: float = 0.0
    outages: tuple[tuple[float, float], ...] = ()

    def in_outage(self, t: float) -> bool:
        """True if ``t`` lies in any outage window."""
        return any(a <= t <= b for a, b in self.outages)

    def measure(
        self,
        t: ArrayLike,
        p_ned: ArrayLike,
        v_ned: ArrayLike,
        seed: int | np.random.Generator,
    ) -> list[GnssFix]:
        """Fixes from truth sampled on a uniform grid ``t`` (s) with ``(K, 3)`` truth arrays."""
        if self.latency < 0.0:
            raise ValueError("latency must be >= 0")
        rng = _rng(seed)
        t = np.asarray(t, dtype=np.float64)
        p = np.asarray(p_ned, dtype=np.float64).reshape(-1, 3)
        v = np.asarray(v_ned, dtype=np.float64).reshape(-1, 3)
        dt = float(t[1] - t[0])
        idx = sample_indices(t.size, dt, self.rate_hz)
        sp = np.asarray(self.position_sigma, dtype=np.float64)
        sv = np.asarray(self.velocity_sigma, dtype=np.float64)
        fixes = []
        for i in idx:
            npos = rng.standard_normal(3) * sp  # drawn even in outage: stream independent of
            nvel = rng.standard_normal(3) * sv  # the outage schedule
            if self.in_outage(float(t[i])):
                continue
            fixes.append(GnssFix(float(t[i]), float(t[i]) + self.latency, p[i] + npos, v[i] + nvel))
        return fixes


@dataclass(frozen=True)
class ScalarSample:
    """A scalar aiding measurement: time (s), value (units of the sensor), index on the grid."""

    t: float
    value: float
    index: int


def _scalar_bias(
    n: int, dt: float, sigma_b0: float, gm_sigma: float, gm_tau: float, rng: np.random.Generator
) -> FloatArray:
    b = np.full(n, rng.standard_normal() * sigma_b0)
    if gm_sigma > 0.0:
        phi = np.exp(-dt / gm_tau)
        drive = gm_sigma * np.sqrt(-np.expm1(-2.0 * dt / gm_tau))
        w = rng.standard_normal(n)
        g = np.empty(n)
        g[0] = gm_sigma * w[0]
        for i in range(1, n):
            g[i] = phi * g[i - 1] + drive * w[i]
        b = b + g
    else:
        rng.standard_normal(n)  # keep stream length independent of configuration
    return b


@dataclass(frozen=True)
class BarometricAltimeter:
    """Barometric altitude ``h = h_ref − p_D + bias + noise`` (m).

    Attributes
    ----------
    sigma : float
        White-noise std per sample (m).
    bias_sigma : float
        Std of a constant bias drawn once per run (m).
    gm_sigma, gm_tau : float
        Optional first-order Gauss–Markov bias: steady std (m) and correlation time (s).
    rate_hz : float
        Output rate (Hz).
    h_ref : float
        Altitude of the NED origin (m).

    Notes
    -----
    Static-pressure position error and the pressure → altitude conversion are not modelled; the
    sensor reports geometric altitude directly with the errors above.
    """

    sigma: float = 0.5
    bias_sigma: float = 0.0
    gm_sigma: float = 0.0
    gm_tau: float = np.inf
    rate_hz: float = 10.0
    h_ref: float = 0.0

    def measure(
        self, t: ArrayLike, p_ned: ArrayLike, seed: int | np.random.Generator
    ) -> list[ScalarSample]:
        """Samples from truth ``p_ned`` ``(K, 3)`` on uniform grid ``t``."""
        rng = _rng(seed)
        t = np.asarray(t, dtype=np.float64)
        p = np.asarray(p_ned, dtype=np.float64).reshape(-1, 3)
        dt = float(t[1] - t[0])
        bias = _scalar_bias(t.size, dt, self.bias_sigma, self.gm_sigma, self.gm_tau, rng)
        idx = sample_indices(t.size, dt, self.rate_hz)
        noise = rng.standard_normal(idx.size) * self.sigma
        return [
            ScalarSample(float(t[i]), float(self.h_ref - p[i, 2] + bias[i] + n), int(i))
            for i, n in zip(idx, noise, strict=True)
        ]


@dataclass(frozen=True)
class MagneticHeading:
    """Heading (yaw ψ, rad, wrapped to [−π, π)) from a calibrated magnetometer.

    Attributes
    ----------
    sigma : float
        White-noise std (rad).
    bias_sigma : float
        Std of a constant heading bias drawn once per run (rad), e.g. residual declination.
    rate_hz : float
        Output rate (Hz).

    Notes
    -----
    Models the *output* of a calibrated, tilt-compensated heading computation referenced to true
    north. Hard/soft-iron distortion, declination tables and the tilt-compensation error are not
    modelled.
    """

    sigma: float = np.deg2rad(2.0)
    bias_sigma: float = 0.0
    rate_hz: float = 10.0

    def measure(
        self, t: ArrayLike, q_nb: ArrayLike, seed: int | np.random.Generator
    ) -> list[ScalarSample]:
        """Samples from truth quaternions ``q_nb`` ``(K, 4)``."""
        rng = _rng(seed)
        t = np.asarray(t, dtype=np.float64)
        q = np.asarray(q_nb, dtype=np.float64).reshape(-1, 4)
        dt = float(t[1] - t[0])
        b = rng.standard_normal() * self.bias_sigma
        idx = sample_indices(t.size, dt, self.rate_hz)
        noise = rng.standard_normal(idx.size) * self.sigma
        return [
            ScalarSample(float(t[i]), float(wrap_angle(euler_from_quat(q[i])[2] + b + n)), int(i))
            for i, n in zip(idx, noise, strict=True)
        ]


@dataclass(frozen=True)
class PitotAirspeed:
    """True airspeed ``V = (1 + s) |v − w| + noise`` (m/s).

    Attributes
    ----------
    sigma : float
        White-noise std (m/s).
    scale_sigma : float
        Std of a constant scale-factor error ``s`` drawn once per run (dimensionless).
    rate_hz : float
        Output rate (Hz).

    Notes
    -----
    ``v`` is the NED inertial velocity, ``w`` the NED wind. The probe is assumed aligned with the
    relative wind: the cos α cos β installation error, pressure-to-airspeed conversion and
    compressibility are not modelled.
    """

    sigma: float = 0.5
    scale_sigma: float = 0.0
    rate_hz: float = 10.0

    def measure(
        self, t: ArrayLike, v_ned: ArrayLike, wind_ned: ArrayLike, seed: int | np.random.Generator
    ) -> list[ScalarSample]:
        """Samples from truth ``v_ned`` ``(K, 3)`` and wind ``(3,)`` or ``(K, 3)`` (m/s)."""
        rng = _rng(seed)
        t = np.asarray(t, dtype=np.float64)
        v = np.asarray(v_ned, dtype=np.float64).reshape(-1, 3)
        w = np.broadcast_to(np.asarray(wind_ned, dtype=np.float64), v.shape)
        dt = float(t[1] - t[0])
        s = rng.standard_normal() * self.scale_sigma
        idx = sample_indices(t.size, dt, self.rate_hz)
        noise = rng.standard_normal(idx.size) * self.sigma
        return [
            ScalarSample(float(t[i]), float((1 + s) * np.linalg.norm(v[i] - w[i]) + n), int(i))
            for i, n in zip(idx, noise, strict=True)
        ]


# --- Illustrative presets ---------------------------------------------------------------------
# ILLUSTRATIVE ONLY. These round numbers are not taken from any datasheet or standard and do not
# describe any real sensor. They are used by tests and examples to exercise the code.
ILLUSTRATIVE_GYRO = InertialSensorParams(
    white_noise_density=np.deg2rad(0.1) / 60.0,  # 0.1 deg/√h expressed in rad/√s
    bias_initial_sigma=np.deg2rad(10.0) / 3600.0,  # 10 deg/h in rad/s
    bias_random_walk=1e-6,  # rad/s/√s
)
ILLUSTRATIVE_ACCEL = InertialSensorParams(
    white_noise_density=1e-3,  # m/s/√s
    bias_initial_sigma=5e-3,  # m/s²
    bias_random_walk=1e-5,  # m/s²/√s
)
ILLUSTRATIVE_GNSS = GnssModel(
    position_sigma=(1.5, 1.5, 3.0), velocity_sigma=(0.1, 0.1, 0.2), rate_hz=5.0
)
