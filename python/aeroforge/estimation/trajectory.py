# ruff: noqa: RUF002  (mathematical notation in docstrings is intentional)
"""Analytic truth trajectories and their exact IMU signals (flat-Earth NED).

A trajectory is defined by closed-form NED position ``p(t)`` with its first two derivatives and
3-2-1 Euler angles ``(φ, θ, ψ)(t)`` with their rates. The ideal IMU outputs follow exactly:

* body rates from the Euler-angle kinematics (3-2-1 sequence, ``C_nb = Rz(ψ) Ry(θ) Rx(φ)``)::

      p = φ̇ − ψ̇ sin θ
      q = θ̇ cos φ + ψ̇ sin φ cos θ
      r = −θ̇ sin φ + ψ̇ cos φ cos θ

  (Stevens, Lewis & Johnson 2016 give this relation; it is re-verified in the tests by
  finite-differencing the quaternion, ``ω_b = 2 Im(q* ⊗ q̇)``);
* specific force ``f_b = C_bn (a_n − g_n)`` with ``g_n = [0, 0, g]`` (flat Earth, NED treated as
  inertial, consistent with the AeroForge 6-DOF).

The attitude is a free kinematic input (it need not be consistent with aerodynamics) —
that is all an IMU/INS test requires. :class:`TruthSamples` can also be built from any
telemetry with :meth:`TruthSamples.from_arrays`.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import numpy as np
from numpy.typing import ArrayLike

from aeroforge.estimation._linalg import FloatArray
from aeroforge.estimation.quaternion import quat_from_euler, quat_to_dcm
from aeroforge.estimation.sensors import STANDARD_GRAVITY

VecFn = Callable[[float], ArrayLike]


@dataclass(frozen=True)
class TruthSamples:
    """Truth on a time grid.

    Attributes
    ----------
    t : (K,) ndarray
        Time (s).
    p, v, a : (K, 3) ndarray
        NED position (m), velocity (m/s), acceleration (m/s²).
    q : (K, 4) ndarray
        Body → NED quaternion (scalar first).
    omega_b : (K, 3) ndarray
        Body angular rate relative to NED (rad/s).
    f_b : (K, 3) ndarray
        Specific force in body axes (m/s²).
    """

    t: FloatArray
    p: FloatArray
    v: FloatArray
    a: FloatArray
    q: FloatArray
    omega_b: FloatArray
    f_b: FloatArray

    @classmethod
    def from_arrays(
        cls,
        t: ArrayLike,
        p: ArrayLike,
        v: ArrayLike,
        q: ArrayLike,
        omega_b: ArrayLike,
        f_b: ArrayLike,
        a: ArrayLike | None = None,
    ) -> TruthSamples:
        """Build from external telemetry (e.g. a 6-DOF run). ``a`` defaults to ``∇v`` by
        second-order finite differences when omitted."""
        t = np.asarray(t, dtype=np.float64)
        v = np.asarray(v, dtype=np.float64).reshape(-1, 3)
        acc = np.gradient(v, t, axis=0) if a is None else np.asarray(a, dtype=np.float64)
        return cls(
            t,
            np.asarray(p, dtype=np.float64).reshape(-1, 3),
            v,
            acc.reshape(-1, 3),
            np.asarray(q, dtype=np.float64).reshape(-1, 4),
            np.asarray(omega_b, dtype=np.float64).reshape(-1, 3),
            np.asarray(f_b, dtype=np.float64).reshape(-1, 3),
        )


def body_rates_from_euler(euler: ArrayLike, euler_rate: ArrayLike) -> FloatArray:
    """Body rates ``[p, q, r]`` (rad/s) from 3-2-1 Euler angles ``[φ, θ, ψ]`` and their rates."""
    phi, th, _ = np.asarray(euler, dtype=np.float64)
    dphi, dth, dpsi = np.asarray(euler_rate, dtype=np.float64)
    return np.array(
        [
            dphi - dpsi * np.sin(th),
            dth * np.cos(phi) + dpsi * np.sin(phi) * np.cos(th),
            -dth * np.sin(phi) + dpsi * np.cos(phi) * np.cos(th),
        ]
    )


@dataclass(frozen=True)
class AnalyticTrajectory:
    """Closed-form trajectory.

    Parameters
    ----------
    pos, vel, acc : callable
        ``t ↦`` NED position (m), velocity (m/s), acceleration (m/s²); must be exact derivatives.
    euler, euler_rate : callable
        ``t ↦ [φ, θ, ψ]`` (rad) and its time derivative (rad/s).
    g : float
        Gravity magnitude (m/s²), acting along +D.
    """

    pos: VecFn
    vel: VecFn
    acc: VecFn
    euler: VecFn
    euler_rate: VecFn
    g: float = STANDARD_GRAVITY

    def sample(self, t: ArrayLike) -> TruthSamples:
        """Evaluate the truth and ideal IMU signals at times ``t`` (s)."""
        t = np.asarray(t, dtype=np.float64).reshape(-1)
        k = t.size
        p = np.empty((k, 3))
        v = np.empty((k, 3))
        a = np.empty((k, 3))
        q = np.empty((k, 4))
        w = np.empty((k, 3))
        f = np.empty((k, 3))
        gn = np.array([0.0, 0.0, self.g])
        for i, ti in enumerate(t):
            p[i] = self.pos(ti)
            v[i] = self.vel(ti)
            a[i] = self.acc(ti)
            e = np.asarray(self.euler(ti), dtype=np.float64)
            q[i] = quat_from_euler(*e)
            w[i] = body_rates_from_euler(e, self.euler_rate(ti))
            f[i] = quat_to_dcm(q[i]).T @ (a[i] - gn)
        return TruthSamples(t, p, v, a, q, w, f)


def coordinated_turn(
    speed: float,
    turn_rate: float,
    altitude: float = 1000.0,
    heading0: float = 0.0,
    g: float = STANDARD_GRAVITY,
) -> AnalyticTrajectory:
    """Level, constant-speed, constant-rate coordinated turn.

    Heading ``ψ = ψ₀ + Ω t``, velocity ``V [cos ψ, sin ψ, 0]``, bank ``φ = atan(V Ω / g)``
    (zero lateral specific force), pitch 0. Body rates are then constant,
    ``[0, Ω sin φ, Ω cos φ]``, and the specific force is ``[0, 0, −g / cos φ]``.

    Parameters
    ----------
    speed : float
        Ground speed V (m/s), > 0.
    turn_rate : float
        Ω (rad/s), non-zero (positive = right turn).
    altitude : float
        Height above the NED origin (m), so ``p_D = −altitude``.
    heading0 : float
        Initial heading (rad).
    """
    if speed <= 0.0 or turn_rate == 0.0:
        raise ValueError("speed must be > 0 and turn_rate non-zero")
    radius = speed / turn_rate
    bank = np.arctan(speed * turn_rate / g)

    def psi(t: float) -> float:
        return heading0 + turn_rate * t

    return AnalyticTrajectory(
        pos=lambda t: [
            radius * (np.sin(psi(t)) - np.sin(heading0)),
            -radius * (np.cos(psi(t)) - np.cos(heading0)),
            -altitude,
        ],
        vel=lambda t: [speed * np.cos(psi(t)), speed * np.sin(psi(t)), 0.0],
        acc=lambda t: [
            -speed * turn_rate * np.sin(psi(t)),
            speed * turn_rate * np.cos(psi(t)),
            0.0,
        ],
        euler=lambda t: [bank, 0.0, psi(t)],
        euler_rate=lambda t: [0.0, 0.0, turn_rate],
        g=g,
    )


def manoeuvring_turn(
    speed: float = 50.0,
    turn_rate: float = 0.05,
    altitude: float = 1000.0,
    climb_amplitude: float = 20.0,
    climb_frequency: float = 0.2,
    roll_amplitude: float = 0.3,
    roll_frequency: float = 0.5,
    pitch_amplitude: float = 0.1,
    pitch_frequency: float = 0.3,
    g: float = STANDARD_GRAVITY,
) -> AnalyticTrajectory:
    """Horizontal turn with a sinusoidal altitude change and oscillating roll and pitch.

    ``p_N, p_E`` as in :func:`coordinated_turn`; ``p_D = −h₀ − A sin(ω_h t)``;
    ``φ = φ_A sin(ω_φ t)``, ``θ = θ_A sin(ω_θ t)``, ``ψ = Ω t``. Time-varying body rates make the
    attitude integration non-trivial (non-commuting rotations), which exercises the
    integration-order behaviour of the strapdown mechanisation. Frequencies in rad/s, amplitudes
    in m and rad.
    """
    radius = speed / turn_rate

    def psi(t: float) -> float:
        return turn_rate * t

    ah, wh = climb_amplitude, climb_frequency
    ar, wr = roll_amplitude, roll_frequency
    ap, wp = pitch_amplitude, pitch_frequency
    return AnalyticTrajectory(
        pos=lambda t: [
            radius * np.sin(psi(t)),
            -radius * (np.cos(psi(t)) - 1.0),
            -altitude - ah * np.sin(wh * t),
        ],
        vel=lambda t: [
            speed * np.cos(psi(t)),
            speed * np.sin(psi(t)),
            -ah * wh * np.cos(wh * t),
        ],
        acc=lambda t: [
            -speed * turn_rate * np.sin(psi(t)),
            speed * turn_rate * np.cos(psi(t)),
            ah * wh * wh * np.sin(wh * t),
        ],
        euler=lambda t: [ar * np.sin(wr * t), ap * np.sin(wp * t), psi(t)],
        euler_rate=lambda t: [ar * wr * np.cos(wr * t), ap * wp * np.cos(wp * t), turn_rate],
        g=g,
    )
