# ruff: noqa: RUF002, RUF003  (mathematical notation in docstrings is intentional)
"""Flat-Earth strapdown mechanisation and a loosely-coupled GNSS/INS error-state EKF.

Frames and conventions follow ``docs/conventions.md``: NED is treated as inertial (flat Earth,
the same assumption as the AeroForge 6-DOF), the attitude quaternion is Hamilton scalar-first
body → NED, gyro rates are body rates relative to NED, and gravity is ``g_n = [0, 0, g]``.
Earth rotation and transport rate are omitted; the error this introduces relative to a
rotating, curved Earth is quantified in ``docs/modules/estimation.md``.

Mechanisation (one step from ``t_k`` to ``t_{k+1}``, IMU samples at both ends)::

    ω̄ = ½(ω_k + ω_{k+1}) − b_g
    q_{k+1} = q_k ⊗ Exp(ω̄ Δt)
    a_j = C(q_j)(f_j − b_a) + g_n,          j = k, k+1
    v_{k+1} = v_k + ½(a_k + a_{k+1}) Δt
    p_{k+1} = p_k + ½(v_k + v_{k+1}) Δt

Each line is a second-order (trapezoidal / midpoint-exponential) rule, so the global error is
O(Δt²); the tests confirm the observed order against an analytic trajectory.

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

from collections import deque
from dataclasses import dataclass, field, replace

import numpy as np
from numpy.typing import ArrayLike

from aeroforge.estimation._linalg import (
    FloatArray,
    as_square,
    as_vector,
    checked_cholesky,
    symmetrize,
)
from aeroforge.estimation.discretize import first_order, van_loan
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
) -> NavState:
    """Advance the nominal state by one IMU interval (second-order, see module docstring)."""
    gn = np.array([0.0, 0.0, g])
    w = 0.5 * (gyro0 + gyro1) - s.bg
    q1 = quat_normalize(quat_mul(s.q, quat_exp(w * dt)))
    a0 = quat_to_dcm(s.q) @ (accel0 - s.ba) + gn
    a1 = quat_to_dcm(q1) @ (accel1 - s.ba) + gn
    v1 = s.v + 0.5 * (a0 + a1) * dt
    p1 = s.p + 0.5 * (s.v + v1) * dt
    return NavState(p1, v1, q1, s.bg.copy(), s.ba.copy())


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

    @staticmethod
    def _bias_terms(p: InertialSensorParams) -> tuple[float, float]:
        if p.gm_sigma > 0.0 and p.bias_random_walk > 0.0:
            raise ValueError(
                "random-walk + Gauss-Markov bias is not representable with one bias state per axis"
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


@dataclass(frozen=True)
class PositionMeasurement:
    """NED position fix ``z`` (m) with covariance ``R`` (m²)."""

    z: FloatArray
    r: FloatArray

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
        Process-noise discretisation per IMU step.
    history : float
        Length (s) of the state/IMU history kept to process delayed measurements.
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
    ) -> None:
        if discretization not in ("van_loan", "first_order"):
            raise ValueError("discretization must be 'van_loan' or 'first_order'")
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
        self._disc = van_loan if discretization == "van_loan" else first_order
        self.history = float(history)
        self._epochs: deque[_Epoch] = deque([_Epoch(self.t, self.state, self.P.copy(), [])])
        self.dropped_measurements = 0

    # --- core steps -----------------------------------------------------------------------------
    def _propagate(
        self,
        s: NavState,
        p: FloatArray,
        imu: tuple[FloatArray, FloatArray, FloatArray, FloatArray, float],
    ) -> tuple[NavState, FloatArray]:
        g0, a0, g1, a1, dt = imu
        gyro_mid = 0.5 * (g0 + g1)
        accel_mid = 0.5 * (a0 + a1)
        # Error dynamics evaluated at the interval midpoint (attitude half-way through the step)
        # so that the piecewise-constant F is a second-order approximation of F(t).
        q_mid = quat_normalize(quat_mul(s.q, quat_exp((gyro_mid - s.bg) * (0.5 * dt))))
        f, gm, qc = error_dynamics(replace(s, q=q_mid), gyro_mid, accel_mid, self.noise)
        phi, qd = self._disc(f, qc, dt, gm)
        s1 = strapdown_step(s, g0, a0, g1, a1, dt, self.g)
        # Nominal Gauss-Markov biases follow the noise-free bias model ḃ = −b/τ, so that the
        # error δb = b_true − b obeys δḃ = −δb/τ + w as assumed in F.
        if np.isfinite(self.noise.gyro_bias_tau):
            s1 = replace(s1, bg=s1.bg * np.exp(-dt / self.noise.gyro_bias_tau))
        if np.isfinite(self.noise.accel_bias_tau):
            s1 = replace(s1, ba=s1.ba * np.exp(-dt / self.noise.accel_bias_tau))
        return s1, symmetrize(phi @ p @ phi.T + qd)

    @staticmethod
    def _correct(
        s: NavState, p: FloatArray, meas: Measurement
    ) -> tuple[NavState, FloatArray, UpdateResult]:
        y, h, r = meas.linearize(s)
        pht = p @ h.T
        sm = symmetrize(h @ pht + r)
        k, lower = kalman_gain(pht, sm)
        dx = k @ y
        p_new = joseph_update(p, k, h, r)
        s_new = s.inject(dx)
        gr = np.eye(N_ERR)
        gr[ITH, ITH] = np.eye(3) - skew(0.5 * dx[ITH])
        p_new = symmetrize(gr @ p_new @ gr.T)
        return s_new, p_new, UpdateResult(y, sm, k, nis_from_factor(y, lower))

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
        if not dt > 0.0:
            raise ValueError("dt must be positive")
        imu = (as_vector(gyro0), as_vector(accel0), as_vector(gyro1), as_vector(accel1), float(dt))
        self._epochs[-1].imu = imu
        self.state, self.P = self._propagate(self.state, self.P, imu)
        self.t += dt
        self._epochs.append(_Epoch(self.t, self.state, self.P.copy(), []))
        while self._epochs and self._epochs[0].t < self.t - self.history - 1e-9:
            self._epochs.popleft()

    def update(self, meas: Measurement, t_valid: float | None = None) -> UpdateResult | None:
        """Apply an aiding measurement valid at ``t_valid`` (default: now).

        A delayed measurement (``t_valid`` earlier than the current time) is applied at its time
        of validity: the filter rewinds to the stored epoch at ``t_valid`` (which must coincide
        with an IMU epoch to 1e-9 s), applies all measurements of that epoch plus the new one,
        and replays the stored IMU data and later measurements. Returns ``None`` (and counts it
        in ``dropped_measurements``) if ``t_valid`` is outside the history window.
        """
        if t_valid is None or abs(t_valid - self.t) <= 1e-9 * max(1.0, abs(self.t)):
            self.state, self.P, res = self._correct(self.state, self.P, meas)
            self._epochs[-1].measurements.append(meas)
            return res
        idx = None
        for i, e in enumerate(self._epochs):
            if abs(e.t - t_valid) <= 1e-9 * max(1.0, abs(t_valid)):
                idx = i
                break
        if idx is None:
            self.dropped_measurements += 1
            return None
        epochs = list(self._epochs)
        e = epochs[idx]
        e.measurements.append(meas)
        s, p = e.prior, e.p_prior
        result = None
        for j in range(idx, len(epochs)):
            ej = epochs[j]
            if j > idx:
                ej.prior, ej.p_prior = s, p.copy()
            for m in ej.measurements:
                s, p, r = self._correct(s, p, m)
                if j == idx and m is meas:
                    result = r
            if j < len(epochs) - 1:
                assert ej.imu is not None
                s, p = self._propagate(s, p, ej.imu)
        self.state, self.P = s, p
        return result

    def error(self, truth: NavState) -> FloatArray:
        """Error state of the current estimate relative to ``truth``."""
        return self.state.error_to(truth)
