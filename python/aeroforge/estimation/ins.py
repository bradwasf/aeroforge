
"""Flat-Earth strapdown mechanisation and a loosely-coupled GNSS/INS error-state EKF.

Frames and conventions follow ``docs/conventions.md``: NED is treated as inertial (flat Earth,
the same assumption as the AeroForge 6-DOF), the attitude quaternion is Hamilton scalar-first
body → NED, gyro rates are body rates relative to NED, and gravity is ``g_n = [0, 0, g]``.
Earth rotation and transport rate are omitted; the error this introduces relative to a
rotating, curved Earth is quantified in ``docs/modules/estimation.md``.

Mechanisation (one step from ``t_k`` to ``t_{k+1}``, IMU samples at both ends)::

    b_{k+1} = e^{−Δt/τ} b_k                 (exact noise-free Gauss–Markov; τ = ∞ → constant)
    ω̄ = ½[(ω_k − b_{g,k}) + (ω_{k+1} − b_{g,k+1})]
    q_{k+1} = q_k ⊗ Exp(ω̄ Δt)
    a_j = C(q_j)(f_j − b_{a,j}) + g_n,      j = k, k+1
    v_{k+1} = v_k + ½(a_k + a_{k+1}) Δt
    p_{k+1} = p_k + ½(v_k + v_{k+1}) Δt

Each line is a second-order (trapezoidal / midpoint-exponential) rule, so the global error is
O(Δt²); the tests confirm the observed order against an analytic trajectory, with random-walk
and with Gauss–Markov biases. The bias is evaluated at both ends of the step (trapezoid), not
held at its start-of-step value: holding it would make the scheme first order whenever
``τ < ∞`` (defect D1 of the verification report).

Error state (15): ``δx = [δp, δv, δθ, δb_g, δb_a]`` with the attitude error defined locally,
``q_true = q ⊗ Exp(δθ)``. Continuous error dynamics (Solà 2017, eq. 238, without the gravity
error state; Gauss–Markov bias terms added)::

    δṗ   = δv
    δv̇   = −C [f_m − b_a]× δθ − C δb_a − C n_a
    δθ̇   = −[ω_m − b_g]× δθ − δb_g − n_g
    δḃ_g = −δb_g/τ_g + w_g
    δḃ_a = −δb_a/τ_a + w_a          (τ = ∞ → random walk)

Injection ``q ← q ⊗ Exp(δθ̂)`` etc. (Solà eq. 283) followed by the covariance reset
``P ← G P Gᵀ``, ``G = blockdiag(I₆, I − [½δθ̂]×, I₆)`` (Solà eqs. 286–288).
"""

from __future__ import annotations

import math
import sys
from collections import deque
from dataclasses import dataclass, field, replace

import numpy as np
from numpy.typing import ArrayLike
from scipy.stats import chi2

from aeroforge.estimation._linalg import (
    CovarianceError,
    FloatArray,
    NoiseCovarianceInfo,
    as_noise_covariance,
    as_square,
    as_vector,
    check_noise_covariance,
    checked_cholesky,
    symmetrize,
)
from aeroforge.estimation.discretize import (
    BoundedDiscretization,
    first_order_bounded,
    van_loan_bounded,
)
from aeroforge.estimation.kf import UpdateResult, joseph_update, kalman_gain, nis_from_factor
from aeroforge.estimation.quaternion import (
    euler_from_quat,
    quat_conj,
    quat_exp,
    quat_log,
    quat_mul,
    quat_normalize,
    quat_to_dcm,
    skew,
    wrap_angle,
)
from aeroforge.estimation.sensors import STANDARD_GRAVITY, InertialSensorParams

N_ERR = 15
IP, IV, ITH, IBG, IBA = slice(0, 3), slice(3, 6), slice(6, 9), slice(9, 12), slice(12, 15)


@dataclass(frozen=True)
class NavState:
    """Nominal navigation state.

    Attributes
    ----------
    p : (3,) ndarray
        NED position (m).
    v : (3,) ndarray
        NED velocity (m/s).
    q : (4,) ndarray
        Body → NED quaternion (scalar first).
    bg : (3,) ndarray
        Gyro bias estimate (rad/s).
    ba : (3,) ndarray
        Accelerometer bias estimate (m/s²).
    """

    p: FloatArray
    v: FloatArray
    q: FloatArray
    bg: FloatArray = field(default_factory=lambda: np.zeros(3))
    ba: FloatArray = field(default_factory=lambda: np.zeros(3))

    def error_to(self, true: NavState) -> FloatArray:
        """Error state ``δx`` such that ``true = self ⊕ δx`` (attitude via ``q* ⊗ q_true``)."""
        return np.concatenate(
            [
                true.p - self.p,
                true.v - self.v,
                quat_log(quat_mul(quat_conj(self.q), true.q)),
                true.bg - self.bg,
                true.ba - self.ba,
            ]
        )

    def inject(self, dx: FloatArray) -> NavState:
        """``self ⊕ δx`` (Solà 2017, eq. 283)."""
        return NavState(
            self.p + dx[IP],
            self.v + dx[IV],
            quat_normalize(quat_mul(self.q, quat_exp(dx[ITH]))),
            self.bg + dx[IBG],
            self.ba + dx[IBA],
        )


def strapdown_step(
    s: NavState,
    gyro0: FloatArray,
    accel0: FloatArray,
    gyro1: FloatArray,
    accel1: FloatArray,
    dt: float,
    g: float = STANDARD_GRAVITY,
    gyro_bias_tau: float = np.inf,
    accel_bias_tau: float = np.inf,
) -> NavState:
    """Advance the nominal state by one IMU interval (second-order, see module docstring).

    Parameters
    ----------
    s : NavState
        State at the start of the interval.
    gyro0, accel0, gyro1, accel1 : (3,) ndarray
        Body rate (rad/s) and specific force (m/s²), body FRD, at the start and end.
    dt : float
        Interval (s).
    g : float
        Gravity (m/s²).
    gyro_bias_tau, accel_bias_tau : float
        Gauss–Markov correlation times (s) of the bias estimates; ``inf`` (default) keeps the
        biases constant. The returned state carries the decayed biases ``b e^{−Δt/τ}``.
    """
    gn = np.array([0.0, 0.0, g])
    bg1 = s.bg * _decay(dt, gyro_bias_tau)
    ba1 = s.ba * _decay(dt, accel_bias_tau)
    # Trapezoid of (ω − b_g); for τ = ∞ (bg1 == s.bg) 0.5·(b + b) == b exactly.
    w = 0.5 * (gyro0 + gyro1) - 0.5 * (s.bg + bg1)
    q1 = quat_normalize(quat_mul(s.q, quat_exp(w * dt)))
    a0 = quat_to_dcm(s.q) @ (accel0 - s.ba) + gn
    a1 = quat_to_dcm(q1) @ (accel1 - ba1) + gn
    v1 = s.v + 0.5 * (a0 + a1) * dt
    p1 = s.p + 0.5 * (s.v + v1) * dt
    return NavState(p1, v1, q1, bg1, ba1)


def _decay(dt: float, tau: float) -> float:
    """``e^{−Δt/τ}`` (exactly 1.0 for ``τ = ∞``)."""
    return 1.0 if np.isinf(tau) else float(np.exp(-dt / tau))


@dataclass(frozen=True)
class InsNoise:
    """Continuous-time IMU noise model assumed by the error-state filter.

    Attributes
    ----------
    gyro_arw : float
        Angle random walk (rad/√s).
    accel_vrw : float
        Velocity random walk (m/s/√s).
    gyro_bias_density : float
        Driving-noise density of the gyro bias (rad/s/√s).
    accel_bias_density : float
        Driving-noise density of the accelerometer bias (m/s²/√s).
    gyro_bias_tau, accel_bias_tau : float
        Gauss–Markov correlation times (s); ``inf`` gives a random walk.
    """

    gyro_arw: float
    accel_vrw: float
    gyro_bias_density: float = 0.0
    accel_bias_density: float = 0.0
    gyro_bias_tau: float = np.inf
    accel_bias_tau: float = np.inf

    def __post_init__(self) -> None:
        for name in ("gyro_arw", "accel_vrw", "gyro_bias_density", "accel_bias_density"):
            v = getattr(self, name)
            if not (np.isfinite(v) and v >= 0.0):
                raise ValueError(f"InsNoise.{name} must be finite and >= 0, got {v}")
            # Qc holds the squares: reject a density whose square overflows (a Python float
            # would raise a bare OverflowError in error_dynamics, a NumPy float give inf).
            if not math.isfinite(float(v) * float(v)):
                raise ValueError(
                    f"InsNoise.{name} = {v} overflows when squared for Qc (|value| must be "
                    f"<= {math.sqrt(sys.float_info.max):.4g})"
                )
        for name in ("gyro_bias_tau", "accel_bias_tau"):
            v = getattr(self, name)
            # τ > 0 (possibly +inf); τ ≤ 0 would make δḃ = −δb/τ unstable, NaN is meaningless.
            if not v > 0.0:
                raise ValueError(f"InsNoise.{name} must be > 0 (inf for a random walk), got {v}")

    @staticmethod
    def _bias_terms(p: InertialSensorParams) -> tuple[float, float]:
        if p.gm_sigma > 0.0 and p.bias_random_walk > 0.0:
            raise ValueError(
                "random-walk + Gauss-Markov bias is not representable with one bias state per axis"
            )
        if p.gm_sigma > 0.0 and p.bias_initial_sigma > 0.0:
            # The filter's GM state decays every bias estimate to zero (ḃ = −b/τ), so a
            # constant turn-on bias would be forgotten while the truth keeps it: inconsistent.
            raise ValueError(
                "constant turn-on bias + Gauss-Markov bias is not representable with one "
                "decaying bias state per axis; model the turn-on bias as a random walk "
                "(gm_sigma = 0) or fold it into gm_sigma"
            )
        if p.gm_sigma > 0.0:
            return p.gm_sigma * np.sqrt(2.0 / p.gm_tau), p.gm_tau
        return p.bias_random_walk, np.inf

    @classmethod
    def from_sensor_params(
        cls, gyro: InertialSensorParams, accel: InertialSensorParams
    ) -> InsNoise:
        """Filter noise model matching :class:`~aeroforge.estimation.sensors.ImuModel` params.

        A Gauss–Markov bias of steady std ``σ`` and time ``τ`` has driving density ``σ√(2/τ)``.
        Scale-factor errors have no state in this filter and are ignored here.

        Raises
        ------
        ValueError
            If a sensor combines a Gauss–Markov bias with a random-walk bias or with a constant
            turn-on bias (both need a second, non-decaying bias state per axis).
        """
        dg, tg = cls._bias_terms(gyro)
        da, ta = cls._bias_terms(accel)
        return cls(gyro.white_noise_density, accel.white_noise_density, dg, da, tg, ta)


def error_dynamics(
    s: NavState, gyro: FloatArray, accel: FloatArray, noise: InsNoise
) -> tuple[FloatArray, FloatArray, FloatArray]:
    """Continuous ``(F, G, Qc)`` of the 15-state error model at nominal ``s``.

    Noise vector ``w = [n_a, n_g, w_g, w_a]`` (12), ``Qc = diag(VRW², ARW², K_g², K_a²)``.
    """
    c = quat_to_dcm(s.q)
    f = np.zeros((N_ERR, N_ERR))
    f[IP, IV] = np.eye(3)
    f[IV, ITH] = -c @ skew(accel - s.ba)
    f[IV, IBA] = -c
    f[ITH, ITH] = -skew(gyro - s.bg)
    f[ITH, IBG] = -np.eye(3)
    if np.isfinite(noise.gyro_bias_tau):
        f[IBG, IBG] = -np.eye(3) / noise.gyro_bias_tau
    if np.isfinite(noise.accel_bias_tau):
        f[IBA, IBA] = -np.eye(3) / noise.accel_bias_tau
    g = np.zeros((N_ERR, 12))
    g[IV, 0:3] = -c
    g[ITH, 3:6] = -np.eye(3)
    g[IBG, 6:9] = np.eye(3)
    g[IBA, 9:12] = np.eye(3)
    qc = np.diag(
        np.repeat(
            [
                noise.accel_vrw**2,
                noise.gyro_arw**2,
                noise.gyro_bias_density**2,
                noise.accel_bias_density**2,
            ],
            3,
        )
    )
    return f, g, qc


# --- Aiding measurements ------------------------------------------------------------------------
#
# Every measurement validates its inputs on construction (finite values; covariance square,
# symmetric and positive semi-definite to ``NOISE_COV_RTOL``) and stores its own float64 copies,
# so a NaN or an indefinite ``R`` is rejected with a clear error before it can reach the filter
# (defects D3, D9 of the verification report).


def _vec3(obj: object, name: str, value: ArrayLike) -> None:
    v = as_vector(value, f"{type(obj).__name__}.{name}")
    if v.size != 3:
        raise ValueError(f"{type(obj).__name__}.{name} must have 3 elements, got {v.size}")
    object.__setattr__(obj, name, v)


def _scalar(obj: object, name: str, value: float) -> None:
    v = float(value)
    if not np.isfinite(v):
        raise ValueError(f"{type(obj).__name__}.{name} contains non-finite values: {v}")
    object.__setattr__(obj, name, v)


def _variance(obj: object, value: float) -> None:
    _scalar(obj, "r", value)
    if obj.r < 0.0:  # type: ignore[attr-defined]
        raise CovarianceError(f"{type(obj).__name__}.r must be >= 0 (a variance), got {value}")


@dataclass(frozen=True)
class PositionMeasurement:
    """NED position fix ``z`` (m) with covariance ``R`` (m²)."""

    z: FloatArray
    r: FloatArray

    def __post_init__(self) -> None:
        _vec3(self, "z", self.z)
        object.__setattr__(self, "r", as_noise_covariance(self.r, 3, "PositionMeasurement.r"))

    def linearize(self, s: NavState) -> tuple[FloatArray, FloatArray, FloatArray]:
        """Return ``(y, H, R)`` for error state ``δx``."""
        h = np.zeros((3, N_ERR))
        h[:, IP] = np.eye(3)
        return self.z - s.p, h, self.r


@dataclass(frozen=True)
class VelocityMeasurement:
    """NED velocity ``z`` (m/s) with covariance ``R`` ((m/s)²)."""

    z: FloatArray
    r: FloatArray

    def __post_init__(self) -> None:
        _vec3(self, "z", self.z)
        object.__setattr__(self, "r", as_noise_covariance(self.r, 3, "VelocityMeasurement.r"))

    def linearize(self, s: NavState) -> tuple[FloatArray, FloatArray, FloatArray]:
        """Return ``(y, H, R)``."""
        h = np.zeros((3, N_ERR))
        h[:, IV] = np.eye(3)
        return self.z - s.v, h, self.r


@dataclass(frozen=True)
class AltitudeMeasurement:
    """Altitude ``z = h_ref − p_D`` (m), variance ``r`` (m²)."""

    z: float
    r: float
    h_ref: float = 0.0

    def __post_init__(self) -> None:
        _scalar(self, "z", self.z)
        _variance(self, self.r)
        _scalar(self, "h_ref", self.h_ref)

    def linearize(self, s: NavState) -> tuple[FloatArray, FloatArray, FloatArray]:
        """Return ``(y, H, R)``."""
        h = np.zeros((1, N_ERR))
        h[0, 2] = -1.0
        return np.array([self.z - (self.h_ref - s.p[2])]), h, np.array([[self.r]])


def heading_jacobian(q: FloatArray) -> FloatArray:
    """``∂ψ/∂δθ`` (1×3) for the local attitude error ``q_true = q ⊗ Exp(δθ)``.

    With ``C_true ≈ C (I + [δθ]×)`` and ``ψ = atan2(C₁₀, C₀₀)``,
    ``dC_{i0} = C_{i1} δθ₃ − C_{i2} δθ₂`` and
    ``dψ = (C₀₀ dC₁₀ − C₁₀ dC₀₀)/(C₀₀² + C₁₀²)``.
    """
    c = quat_to_dcm(q)
    den = c[0, 0] ** 2 + c[1, 0] ** 2
    return np.array(
        [
            [
                0.0,
                (c[1, 0] * c[0, 2] - c[0, 0] * c[1, 2]) / den,
                (c[0, 0] * c[1, 1] - c[1, 0] * c[0, 1]) / den,
            ]
        ]
    )


@dataclass(frozen=True)
class HeadingMeasurement:
    """Heading (yaw) ``z`` (rad) with variance ``r`` (rad²); residual wrapped to [−π, π)."""

    z: float
    r: float

    def __post_init__(self) -> None:
        _scalar(self, "z", self.z)
        _variance(self, self.r)

    def linearize(self, s: NavState) -> tuple[FloatArray, FloatArray, FloatArray]:
        """Return ``(y, H, R)``."""
        h = np.zeros((1, N_ERR))
        h[:, ITH] = heading_jacobian(s.q)
        y = float(wrap_angle(self.z - euler_from_quat(s.q)[2]))
        return np.array([y]), h, np.array([[self.r]])


@dataclass(frozen=True)
class AirspeedMeasurement:
    """True airspeed ``z = |v − w|`` (m/s), variance ``r`` ((m/s)²), known wind ``w`` (NED)."""

    z: float
    r: float
    wind: FloatArray = field(default_factory=lambda: np.zeros(3))

    def __post_init__(self) -> None:
        _scalar(self, "z", self.z)
        _variance(self, self.r)
        _vec3(self, "wind", self.wind)

    def linearize(self, s: NavState) -> tuple[FloatArray, FloatArray, FloatArray]:
        """Return ``(y, H, R)``."""
        rel = s.v - self.wind
        speed = float(np.linalg.norm(rel))
        if speed < 1e-3:
            raise ValueError("airspeed update undefined near zero relative speed")
        h = np.zeros((1, N_ERR))
        h[0, IV] = rel / speed
        return np.array([self.z - speed]), h, np.array([[self.r]])


Measurement = (
    PositionMeasurement
    | VelocityMeasurement
    | AltitudeMeasurement
    | HeadingMeasurement
    | AirspeedMeasurement
)


#: Default probability of the χ² innovation gate of :class:`GnssInsEskf`. A consistent
#: measurement is rejected with probability ``1 − 0.9999 = 1e-4``: on the order of one false
#: rejection per 10⁴ updates (e.g. one per ~17 min of 5 Hz position + velocity GNSS). The
#: truncation lowers the expected NIS of the applied updates by 1 − F_{m+2}(χ²_p(m))/p =
#: 0.16 %, 0.092 %, 0.067 % for m = 1, 2, 3 (exact, using E[X·1(X ≤ q)] = m F_{m+2}(q) for
#: X ~ χ²(m)), while a gross outlier (NIS above χ²_{0.9999}(m) = 15.14, 18.42, 21.11) is
#: never applied.
DEFAULT_GATE_PROBABILITY = 0.9999


@dataclass(frozen=True)
class MeasurementRejection:
    """Diagnostics record of an aiding measurement that the filter did not apply.

    Attributes
    ----------
    t_valid : float
        Time of validity of the measurement (s).
    t_filter : float
        Filter time when the decision was made (s).
    kind : str
        Measurement class name (e.g. ``"PositionMeasurement"``).
    reason : {"innovation_gate", "outside_history"}
        ``innovation_gate``: NIS above the χ² gate threshold (not applied, not stored).
        ``outside_history``: ``t_valid`` older than the stored history window (also counted in
        :attr:`GnssInsEskf.dropped_measurements`).
    nis : float
        NIS ``yᵀS⁻¹y`` against the prior at ``t_valid`` (``nan`` for ``outside_history``).
    dof : int
        Measurement dimension ``m``.
    threshold : float
        Gate threshold ``χ²_p(m)`` (``nan`` for ``outside_history``).
    """

    t_valid: float
    t_filter: float
    kind: str
    reason: str
    nis: float
    dof: int
    threshold: float


@dataclass
class _Epoch:
    t: float
    prior: NavState
    p_prior: FloatArray
    measurements: list[Measurement]
    imu: tuple[FloatArray, FloatArray, FloatArray, FloatArray, float] | None = None


class GnssInsEskf:
    """Loosely-coupled GNSS/INS error-state EKF (15 states, flat-Earth NED).

    Parameters
    ----------
    state0 : NavState
        Initial nominal state at ``t0``.
    p0 : (15, 15) array_like
        Initial error covariance (order ``[δp, δv, δθ, δb_g, δb_a]``; SI units, rad for δθ).
    noise : InsNoise
        Continuous noise model.
    t0 : float
        Initial time (s).
    g : float
        Gravity (m/s²).
    discretization : {"van_loan", "first_order"}
        Process-noise discretisation per IMU step. The computed ``Q_d`` goes through the
        declared-error path of :func:`~aeroforge.estimation.check_noise_covariance` with
        ``atol`` from :func:`~aeroforge.estimation.van_loan_bounded` (whose expm term is an
        estimate, labelled in the result) or
        :func:`~aeroforge.estimation.first_order_bounded` (rigorous rounding bound).
    history : float
        Length (s) of the state/IMU history kept to process delayed measurements.
    gate_probability : float or None
        Probability ``p`` of the χ² innovation gate: a measurement of dimension ``m`` whose NIS
        exceeds ``scipy.stats.chi2.ppf(p, m)`` is not applied, not stored, and recorded in
        :attr:`rejections`; :meth:`update` then returns an :class:`UpdateResult` with
        ``accepted=False`` and a zero gain. Default :data:`DEFAULT_GATE_PROBABILITY`
        (0.9999). ``None`` disables the gate (every finite measurement is applied).

    Attributes
    ----------
    rejections : list of MeasurementRejection
        Every measurement that was gated out or dropped, in decision order.
    dropped_measurements : int
        Number of measurements older than the history window.
    last_process_noise : (BoundedDiscretization, NoiseCovarianceInfo) or None
        The discretisation (with its labelled error declaration) and the acceptance record of
        the most recent committed ``Q_d``. It is set only when a step is committed, together
        with ``state``, ``P`` and the history. A delayed-measurement replay that fails leaves
        all four unchanged (the replay is transactional).
    """

    def __init__(
        self,
        state0: NavState,
        p0: ArrayLike,
        noise: InsNoise,
        t0: float = 0.0,
        g: float = STANDARD_GRAVITY,
        discretization: str = "van_loan",
        history: float = 2.0,
        gate_probability: float | None = DEFAULT_GATE_PROBABILITY,
    ) -> None:
        if discretization not in ("van_loan", "first_order"):
            raise ValueError("discretization must be 'van_loan' or 'first_order'")
        if gate_probability is not None and not (0.0 < gate_probability < 1.0):
            raise ValueError(f"gate_probability must be in (0, 1) or None, got {gate_probability}")
        if not (np.isfinite(t0) and np.isfinite(g)):
            raise ValueError("t0 and g must be finite")
        if not (np.isfinite(history) and history >= 0.0):
            raise ValueError(f"history must be finite and >= 0, got {history}")
        self.state = replace(
            state0,
            p=as_vector(state0.p),
            v=as_vector(state0.v),
            q=quat_normalize(state0.q),
            bg=as_vector(state0.bg),
            ba=as_vector(state0.ba),
        )
        self.P = symmetrize(as_square(p0, N_ERR, "P0"))
        checked_cholesky(self.P, "P0")
        self.noise = noise
        self.g = g
        self.t = float(t0)
        self._disc = van_loan_bounded if discretization == "van_loan" else first_order_bounded
        self.last_process_noise: tuple[BoundedDiscretization, NoiseCovarianceInfo] | None = None
        self.history = float(history)
        self.gate_probability = gate_probability
        self._epochs: deque[_Epoch] = deque([_Epoch(self.t, self.state, self.P.copy(), [])])
        self.dropped_measurements = 0
        self.rejections: list[MeasurementRejection] = []

    # --- core steps -----------------------------------------------------------------------------
    def _propagate(
        self,
        s: NavState,
        p: FloatArray,
        imu: tuple[FloatArray, FloatArray, FloatArray, FloatArray, float],
    ) -> tuple[NavState, FloatArray]:
        """``(state, P)`` after one IMU step; changes nothing on the filter (see :meth:`_step`)."""
        s1, p1, _ = self._step(s, p, imu)
        return s1, p1

    def _step(
        self,
        s: NavState,
        p: FloatArray,
        imu: tuple[FloatArray, FloatArray, FloatArray, FloatArray, float],
    ) -> tuple[NavState, FloatArray, tuple[BoundedDiscretization, NoiseCovarianceInfo]]:
        """One IMU step from ``(s, p)``. Pure: returns ``(state, P, process-noise record)``
        and changes nothing on the filter; the caller commits all three together."""
        g0, a0, g1, a1, dt = imu
        gyro_mid = 0.5 * (g0 + g1)
        accel_mid = 0.5 * (a0 + a1)
        # Error dynamics evaluated at the interval midpoint (attitude and Gauss–Markov bias
        # estimates half-way through the step) so that the piecewise-constant F is a
        # second-order approximation of F(t). The bias decay e^{−Δt/τ} is the exact transition
        # of the noise-free model ḃ = −b/τ, which is also what Φ = exp(FΔt) applies to δb.
        s_mid = replace(
            s,
            bg=s.bg * _decay(0.5 * dt, self.noise.gyro_bias_tau),
            ba=s.ba * _decay(0.5 * dt, self.noise.accel_bias_tau),
        )
        q_mid = quat_normalize(quat_mul(s.q, quat_exp((gyro_mid - s_mid.bg) * (0.5 * dt))))
        f, gm, qc = error_dynamics(replace(s_mid, q=q_mid), gyro_mid, accel_mid, self.noise)
        # Q_d is computed, so its round-off is declared via atol: accepted only if no exact
        # infeasibility certificate excludes it within atol; never accepted unvalidated.
        disc = self._disc(f, qc, dt, gm)
        phi = disc.phi
        qd, qd_info = check_noise_covariance(
            disc.qd, N_ERR, "ESKF discretised process noise Q_d", atol=disc.atol
        )
        s1 = strapdown_step(
            s,
            g0,
            a0,
            g1,
            a1,
            dt,
            self.g,
            gyro_bias_tau=self.noise.gyro_bias_tau,
            accel_bias_tau=self.noise.accel_bias_tau,
        )
        with np.errstate(over="ignore", invalid="ignore"):
            p1 = symmetrize(phi @ p @ phi.T + qd)
        if not np.all(np.isfinite(p1)):
            raise CovarianceError("predicted covariance Φ P Φᵀ + Q_d overflows")
        return s1, p1, (disc, qd_info)

    @staticmethod
    def _correct(
        s: NavState, p: FloatArray, meas: Measurement
    ) -> tuple[NavState, FloatArray, UpdateResult]:
        """Unconditional Joseph update, injection and reset (no gate)."""
        y, h, r = meas.linearize(s)
        pht = p @ h.T
        sm = symmetrize(h @ pht + r)
        k, lower = kalman_gain(pht, sm)
        return GnssInsEskf._apply(s, p, y, h, r, sm, k, nis_from_factor(y, lower))

    @staticmethod
    def _apply(
        s: NavState,
        p: FloatArray,
        y: FloatArray,
        h: FloatArray,
        r: FloatArray,
        sm: FloatArray,
        k: FloatArray,
        nis_value: float,
    ) -> tuple[NavState, FloatArray, UpdateResult]:
        dx = k @ y
        p_new = joseph_update(p, k, h, r)
        s_new = s.inject(dx)
        gr = np.eye(N_ERR)
        gr[ITH, ITH] = np.eye(3) - skew(0.5 * dx[ITH])
        p_new = symmetrize(gr @ p_new @ gr.T)
        return s_new, p_new, UpdateResult(y, sm, k, nis_value)

    def _gate_threshold(self, m: int) -> float:
        if self.gate_probability is None:
            return np.inf
        return float(chi2.ppf(self.gate_probability, m))

    def _gated_correct(
        self, s: NavState, p: FloatArray, meas: Measurement
    ) -> tuple[NavState, FloatArray, UpdateResult]:
        """Gate on the NIS, then update. A rejected measurement leaves ``(s, p)`` unchanged and
        returns ``accepted=False`` with a zero gain (the correction actually applied)."""
        y, h, r = meas.linearize(s)
        if not (np.all(np.isfinite(y)) and np.all(np.isfinite(h))):
            raise ValueError(f"{type(meas).__name__}: non-finite innovation or Jacobian")
        pht = p @ h.T
        sm = symmetrize(h @ pht + r)
        k, lower = kalman_gain(pht, sm)
        nis_value = nis_from_factor(y, lower)
        thr = self._gate_threshold(y.size)
        if not nis_value <= thr:
            res = UpdateResult(y, sm, np.zeros_like(k), nis_value, accepted=False, threshold=thr)
            return s, p, res
        s1, p1, res = self._apply(s, p, y, h, r, sm, k, nis_value)
        return s1, p1, replace(res, threshold=thr)

    # --- public API -----------------------------------------------------------------------------
    def propagate(
        self,
        gyro0: ArrayLike,
        accel0: ArrayLike,
        gyro1: ArrayLike,
        accel1: ArrayLike,
        dt: float,
    ) -> None:
        """Advance by one IMU interval using samples at its start and end.

        ``gyro*`` in rad/s, ``accel*`` (specific force) in m/s², body FRD; ``dt`` in s.
        """
        if not (dt > 0.0 and np.isfinite(dt)):
            raise ValueError(f"dt must be positive and finite, got {dt}")
        imu = (
            as_vector(gyro0, "gyro0"),
            as_vector(accel0, "accel0"),
            as_vector(gyro1, "gyro1"),
            as_vector(accel1, "accel1"),
            float(dt),
        )
        state, p, record = self._step(self.state, self.P, imu)  # may raise: commit nothing
        self._epochs[-1].imu = imu
        self.state, self.P = state, p
        self.last_process_noise = record
        self.t += dt
        self._epochs.append(_Epoch(self.t, self.state, self.P.copy(), []))
        while self._epochs and self._epochs[0].t < self.t - self.history - 1e-9:
            self._epochs.popleft()

    def _reject(self, meas: Measurement, t_valid: float, reason: str, res: UpdateResult | None):
        self.rejections.append(
            MeasurementRejection(
                t_valid=float(t_valid),
                t_filter=self.t,
                kind=type(meas).__name__,
                reason=reason,
                nis=res.nis if res is not None else float("nan"),
                dof=int(np.size(meas.z)),
                threshold=res.threshold if res is not None else float("nan"),
            )
        )

    def update(self, meas: Measurement, t_valid: float | None = None) -> UpdateResult | None:
        """Apply an aiding measurement valid at ``t_valid`` (default: now).

        A delayed measurement (``t_valid`` earlier than the current time) is applied at its time
        of validity: the filter rewinds to the stored epoch at ``t_valid`` (which must coincide
        with an IMU epoch to 1e-9 s relative), applies the measurements already accepted at that
        epoch plus the new one, and replays the stored IMU data and later accepted measurements.
        The replay is transactional: if anything raises, the filter state and its history are
        left exactly as they were.

        Every new measurement passes the χ² innovation gate (``gate_probability``) against its
        prior at ``t_valid``. Gate decisions are final: measurements already accepted are
        re-applied on replay without re-gating, and rejected ones are never stored.

        Returns
        -------
        UpdateResult or None
            The update diagnostics (``accepted=False`` and a zero gain if gated out), or
            ``None`` if ``t_valid`` is older than the history window (counted in
            ``dropped_measurements`` and recorded in ``rejections``).

        Raises
        ------
        ValueError
            If ``t_valid`` is non-finite, later than the current filter time, or inside the
            history window but not on an IMU epoch; or the measurement is non-finite.
        CovarianceError
            If the innovation covariance is not positive definite.
        """
        tol_now = 1e-9 * max(1.0, abs(self.t))
        if t_valid is None or abs(t_valid - self.t) <= tol_now:
            s1, p1, res = self._gated_correct(self.state, self.P, meas)
            if res.accepted:
                self.state, self.P = s1, p1
                self._epochs[-1].measurements.append(meas)
            else:
                self._reject(meas, self.t, "innovation_gate", res)
            return res
        t_valid = float(t_valid)
        if not np.isfinite(t_valid):
            raise ValueError(f"t_valid must be finite, got {t_valid}")
        if t_valid > self.t:
            raise ValueError(
                f"t_valid = {t_valid} s is later than the filter time {self.t} s; propagate the "
                "filter to the time of validity first"
            )
        tol = 1e-9 * max(1.0, abs(t_valid))
        idx = None
        for i, e in enumerate(self._epochs):
            if abs(e.t - t_valid) <= tol:
                idx = i
                break
        if idx is None:
            if t_valid < self._epochs[0].t - tol:
                self.dropped_measurements += 1
                self._reject(meas, t_valid, "outside_history", None)
                return None
            raise ValueError(
                f"t_valid = {t_valid} s lies inside the history window "
                f"[{self._epochs[0].t}, {self.t}] s but not on an IMU epoch; aiding epochs must "
                "coincide with IMU sample times"
            )
        epochs = list(self._epochs)
        e = epochs[idx]
        s, p = e.prior, e.p_prior
        for m in e.measurements:
            s, p, _ = self._correct(s, p, m)
        s, p, result = self._gated_correct(s, p, meas)
        if not result.accepted:
            self._reject(meas, t_valid, "innovation_gate", result)
            return result
        # Replay into scratch lists; commit only after the whole replay succeeded.
        new_priors: list[tuple[NavState, FloatArray]] = []
        last_record: tuple[BoundedDiscretization, NoiseCovarianceInfo] | None = None
        for j in range(idx, len(epochs)):
            ej = epochs[j]
            if j > idx:
                new_priors.append((s, p.copy()))
                for m in ej.measurements:
                    s, p, _ = self._correct(s, p, m)
            if j < len(epochs) - 1:
                if ej.imu is None:  # pragma: no cover - invariant of propagate()
                    raise RuntimeError("missing IMU data in history")
                s, p, record = self._step(s, p, ej.imu)
                last_record = record
        e.measurements.append(meas)
        for ej, (sj, pj) in zip(epochs[idx + 1 :], new_priors, strict=True):
            ej.prior, ej.p_prior = sj, pj
        self.state, self.P = s, p
        if last_record is not None:
            self.last_process_noise = last_record
        return result

    def error(self, truth: NavState) -> FloatArray:
        """Error state of the current estimate relative to ``truth``."""
        return self.state.error_to(truth)
