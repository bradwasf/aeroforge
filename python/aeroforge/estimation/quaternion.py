# ruff: noqa: RUF002  (mathematical notation in docstrings is intentional)
"""Minimal quaternion utilities following ``docs/conventions.md``.

Quaternions are Hamilton, scalar-first ``[q0, q1, q2, q3]``, and represent the rotation
body → NED: ``v_ned = q ⊗ [0, v_body] ⊗ q*`` i.e. ``v_ned = C_nb(q) v_body``.
Euler angles are the 3-2-1 sequence (yaw ψ, pitch θ, roll φ) with
``C_nb = Rz(ψ) Ry(θ) Rx(φ)``.

These duplicate a small part of the Rust ``aeroforge-core`` rotation module so that the
pure-Python estimation code does not depend on bindings that do not yet exist; the test
suite cross-checks them against ``scipy.spatial.transform.Rotation``.
"""

from __future__ import annotations

import numpy as np
from numpy.typing import ArrayLike, NDArray

FloatArray = NDArray[np.float64]


def skew(v: ArrayLike) -> FloatArray:
    """Cross-product matrix ``[v]×`` such that ``[v]× w = v × w``."""
    x, y, z = np.asarray(v, dtype=np.float64)
    return np.array([[0.0, -z, y], [z, 0.0, -x], [-y, x, 0.0]])


def quat_mul(p: ArrayLike, q: ArrayLike) -> FloatArray:
    """Hamilton product ``p ⊗ q`` (scalar-first)."""
    p0, p1, p2, p3 = np.asarray(p, dtype=np.float64)
    q0, q1, q2, q3 = np.asarray(q, dtype=np.float64)
    return np.array(
        [
            p0 * q0 - p1 * q1 - p2 * q2 - p3 * q3,
            p0 * q1 + p1 * q0 + p2 * q3 - p3 * q2,
            p0 * q2 - p1 * q3 + p2 * q0 + p3 * q1,
            p0 * q3 + p1 * q2 - p2 * q1 + p3 * q0,
        ]
    )


def quat_conj(q: ArrayLike) -> FloatArray:
    """Conjugate ``q*`` (inverse for a unit quaternion)."""
    q = np.asarray(q, dtype=np.float64)
    return np.array([q[0], -q[1], -q[2], -q[3]])


def quat_normalize(q: ArrayLike) -> FloatArray:
    """Unit quaternion with non-negative scalar part (the two signs are the same rotation)."""
    q = np.asarray(q, dtype=np.float64)
    n = np.linalg.norm(q)
    if not np.isfinite(n) or n == 0.0:
        raise ValueError(f"cannot normalise quaternion {q}")
    q = q / n
    return q if q[0] >= 0.0 else -q


def quat_to_dcm(q: ArrayLike) -> FloatArray:
    """Direction-cosine matrix ``C_nb`` (body → NED) of a unit quaternion."""
    q0, q1, q2, q3 = np.asarray(q, dtype=np.float64)
    return np.array(
        [
            [1 - 2 * (q2 * q2 + q3 * q3), 2 * (q1 * q2 - q0 * q3), 2 * (q1 * q3 + q0 * q2)],
            [2 * (q1 * q2 + q0 * q3), 1 - 2 * (q1 * q1 + q3 * q3), 2 * (q2 * q3 - q0 * q1)],
            [2 * (q1 * q3 - q0 * q2), 2 * (q2 * q3 + q0 * q1), 1 - 2 * (q1 * q1 + q2 * q2)],
        ]
    )


def quat_from_euler(roll: float, pitch: float, yaw: float) -> FloatArray:
    """Quaternion of ``C_nb = Rz(yaw) Ry(pitch) Rx(roll)`` (angles in rad)."""
    cr, sr = np.cos(roll / 2), np.sin(roll / 2)
    cp, sp = np.cos(pitch / 2), np.sin(pitch / 2)
    cy, sy = np.cos(yaw / 2), np.sin(yaw / 2)
    return quat_normalize(
        [
            cy * cp * cr + sy * sp * sr,
            cy * cp * sr - sy * sp * cr,
            cy * sp * cr + sy * cp * sr,
            sy * cp * cr - cy * sp * sr,
        ]
    )


def euler_from_quat(q: ArrayLike) -> FloatArray:
    """3-2-1 Euler angles ``[roll, pitch, yaw]`` (rad) of a body → NED quaternion.

    Valid for ``|pitch| < π/2``; at ±π/2 roll and yaw are not separately defined.
    """
    c = quat_to_dcm(q)
    roll = np.arctan2(c[2, 1], c[2, 2])
    pitch = -np.arcsin(np.clip(c[2, 0], -1.0, 1.0))
    yaw = np.arctan2(c[1, 0], c[0, 0])
    return np.array([roll, pitch, yaw])


def quat_exp(rotvec: ArrayLike) -> FloatArray:
    """Quaternion of a rotation vector ``θ`` (rad): ``[cos(|θ|/2), sin(|θ|/2) θ/|θ|]``.

    A Taylor series is used for ``|θ| < 1e-4`` rad, where its truncation error
    (O(|θ|⁴/3840) in the vector part) is below double-precision round-off.
    """
    v = np.asarray(rotvec, dtype=np.float64)
    a = float(np.linalg.norm(v))
    if a < 1e-4:
        a2 = a * a
        return np.concatenate(([1.0 - a2 / 8.0], v * (0.5 - a2 / 48.0)))
    return np.concatenate(([np.cos(a / 2)], v * (np.sin(a / 2) / a)))


def quat_log(q: ArrayLike) -> FloatArray:
    """Rotation vector (rad) of a unit quaternion; inverse of :func:`quat_exp` for |θ| < π."""
    q = quat_normalize(q)
    vn = float(np.linalg.norm(q[1:]))
    if vn < 1e-12:
        return 2.0 * q[1:] / q[0]
    return q[1:] * (2.0 * np.arctan2(vn, q[0]) / vn)


def wrap_angle(a: ArrayLike) -> FloatArray | float:
    """Wrap an angle (rad) to ``[-π, π)``."""
    return (np.asarray(a) + np.pi) % (2.0 * np.pi) - np.pi
