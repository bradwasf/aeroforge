"""Multirotor control allocation: effectiveness matrix, mixer, saturation, attainable moments.

**Effectiveness.** Rotor ``i`` at ``r_i`` (body FRD, relative to the CG) with unit thrust axis
``u_i`` (body), rotation sense ``s_i`` (``+1`` if the rotor spins about ``+u_i`` by the right-hand
rule) and torque-to-thrust ratio ``c_i`` (m; shaft torque ``Q_i = c_i t_i``) produces, per unit
thrust ``t_i``, the force ``u_i`` and the moment ``r_i × u_i − s_i c_i u_i`` about the CG (the
reaction torque opposes the spin). Stacking gives the 6 × n matrix ``B6``. For rotors with
``u_i = (0, 0, −1)`` (thrust up), the rows ``[T = −F_z, L, M, N]`` are
``[1, −y_i, x_i, s_i c_i]``: the 4 × n effectiveness ``B``, ``(T, L, M, N) = B t``.

The torque–thrust relation is affine for measured rotors (e.g. ``τ = c f + τ_0``); ``c`` is its
slope, so ``B`` maps thrust *changes* exactly and absolute thrusts up to the constant
``Σ s_i τ_0,i`` in ``N`` (zero for a balanced layout).

**Mixer.** ``t = B⁺ d`` (Moore–Penrose pseudo-inverse; the inverse when ``B`` is square and
non-singular). For a symmetric X quadrotor with half-diagonal ``l`` along each body axis, the
inverse is ``t_i = T/4 − sign(y_i) L/(4l) + sign(x_i) M/(4l) + s_i N/(4c)``.

**Saturation handling** (each rotor limited to ``[t_min, t_max]``):

* ``clip``: clip each rotor (moments and thrust both change);
* ``firmware_cap``: the Crazyflie firmware rule (powerDistributionCap): if the largest rotor
  exceeds ``t_max``, subtract the excess from every rotor, then clip at ``t_min``. Moments are
  unchanged by the subtraction iff the moment rows of ``B`` sum to zero (``B_m 1 = 0``, a
  balanced layout); thrust is sacrificed;
* ``yaw_first``: keep ``T, L, M``; scale ``N`` by the largest ``k ∈ [0, 1]`` that is feasible;
  if ``N = 0`` is still infeasible, also scale ``(L, M)`` by the largest feasible ``k₂``; clip as
  the last resort. Feasible ``k`` form an interval containing the feasible end point, and with
  ``t(k) = t₀ + kΔ`` linear the largest feasible ``k`` has the closed form
  ``min_i`` over the active box bounds (no iteration).

**Attainable moments.** At fixed total thrust ``T`` (e.g. hover) the per-axis moment limits
(other two moments zero) are linear programs ``max ±e_j·B_m t`` subject to
``B_T t = T``, ``B_m,other t = 0``, ``t_min ≤ t ≤ t_max`` (HiGHS via SciPy). The attainable moment
set ``{B_m t : t ∈ box}`` is the convex hull of the images of the box corners; the subset at
fixed ``T`` is the hull of the images of the points where the plane ``B_T t = T`` cuts the box
edges. Volumes by Qhull (SciPy ``ConvexHull``).
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

__all__ = [
    "AllocationResult",
    "RotorLayout",
    "allocate",
    "attainable_moment_set",
    "effectiveness_matrix",
    "moment_limits_at_thrust",
]


@dataclass(frozen=True)
class RotorLayout:
    """One rotor for allocation (body FRD axes relative to the CG)."""

    position_body: tuple[float, float, float]
    axis_body: tuple[float, float, float]
    sense: int
    """+1 right-hand about the thrust axis, −1 left-hand."""
    torque_per_thrust: float
    """``c = dQ/dT``, m."""

    def __post_init__(self) -> None:
        u = np.asarray(self.axis_body, float)
        if abs(float(np.linalg.norm(u)) - 1.0) > 1e-9:
            raise ValueError("axis_body must be a unit vector")
        if self.sense not in (1, -1):
            raise ValueError("sense must be +1 or −1")
        if not (math.isfinite(self.torque_per_thrust) and self.torque_per_thrust >= 0):
            raise ValueError("torque_per_thrust must be finite and ≥ 0")


def effectiveness_matrix(rotors: Sequence[RotorLayout]) -> tuple[np.ndarray, np.ndarray]:
    """``(B6, B)``: 6 × n force/moment rows ``[Fx, Fy, Fz, L, M, N]`` and the 4 × n rows
    ``[T = −Fz, L, M, N]``."""
    cols = []
    for r in rotors:
        p = np.asarray(r.position_body, float)
        u = np.asarray(r.axis_body, float)
        m = np.cross(p, u) - r.sense * r.torque_per_thrust * u
        cols.append(np.concatenate([u, m]))
    b6 = np.array(cols, float).T
    b = np.vstack([-b6[2], b6[3:]])
    return b6, b


@dataclass(frozen=True)
class AllocationResult:
    thrusts: np.ndarray
    """Per-rotor thrust after saturation handling, N."""
    achieved: np.ndarray
    """``B t`` = (T, L, M, N) actually produced."""
    unconstrained: np.ndarray
    """``B⁺ d`` before saturation handling."""
    saturated: bool
    strategy: str
    scale_yaw: float = 1.0
    scale_roll_pitch: float = 1.0


def _largest_feasible_k(t0: np.ndarray, delta: np.ndarray, lo: float, hi: float) -> float:
    """Largest ``k ∈ [0, 1]`` with ``lo ≤ t0 + kΔ ≤ hi`` given that ``t0`` is feasible."""
    k = 1.0
    for a, d in zip(t0, delta, strict=True):
        if d > 0:
            k = min(k, (hi - a) / d)
        elif d < 0:
            k = min(k, (lo - a) / d)
    return max(0.0, k)


def allocate(
    b: np.ndarray,
    demand: Sequence[float],
    t_min: float,
    t_max: float,
    strategy: str = "yaw_first",
) -> AllocationResult:
    """Rotor thrusts for ``demand = (T, L, M, N)`` with ``t_min ≤ t ≤ t_max`` (module docs)."""
    if not t_min < t_max:
        raise ValueError("t_min must be < t_max")
    d = np.asarray(demand, float)
    pinv = np.linalg.pinv(b)
    t = pinv @ d
    tol = 1e-12 * max(abs(t_max), 1.0)
    inside = bool(np.all(t >= t_min - tol) and np.all(t <= t_max + tol))
    if inside:
        return AllocationResult(t, b @ t, t, False, strategy)
    if strategy == "clip":
        tc = np.clip(t, t_min, t_max)
        return AllocationResult(tc, b @ tc, t, True, strategy)
    if strategy == "firmware_cap":
        tc = t.copy()
        excess = float(tc.max()) - t_max
        if excess > 0:
            tc -= excess
        tc = np.maximum(tc, t_min)
        return AllocationResult(tc, b @ tc, t, True, strategy)
    if strategy == "yaw_first":
        d_noyaw = d.copy()
        d_noyaw[3] = 0.0
        t_noyaw = pinv @ d_noyaw
        if np.all(t_noyaw >= t_min - tol) and np.all(t_noyaw <= t_max + tol):
            k = _largest_feasible_k(t_noyaw, pinv @ (d - d_noyaw), t_min, t_max)
            tk = t_noyaw + k * (pinv @ (d - d_noyaw))
            return AllocationResult(tk, b @ tk, t, True, strategy, scale_yaw=k)
        d_t = np.array([d[0], 0.0, 0.0, 0.0])
        t_t = pinv @ d_t
        if np.all(t_t >= t_min - tol) and np.all(t_t <= t_max + tol):
            k2 = _largest_feasible_k(t_t, pinv @ (d_noyaw - d_t), t_min, t_max)
            tk = t_t + k2 * (pinv @ (d_noyaw - d_t))
            return AllocationResult(
                tk, b @ tk, t, True, strategy, scale_yaw=0.0, scale_roll_pitch=k2
            )
        tc = np.clip(t_t, t_min, t_max)
        return AllocationResult(tc, b @ tc, t, True, strategy, 0.0, 0.0)
    raise ValueError(f"unknown strategy {strategy!r} (clip, firmware_cap, yaw_first)")


def moment_limits_at_thrust(
    b: np.ndarray, thrust: float, t_min: float, t_max: float
) -> dict[str, tuple[float, float]]:
    """Per-axis ``(min, max)`` moment (N·m) at total thrust ``thrust`` with the other two
    moments zero (linear programs, module docs). Raises if ``thrust`` is not attainable."""
    from scipy.optimize import linprog

    n = b.shape[1]
    out: dict[str, tuple[float, float]] = {}
    for j, name in ((1, "roll"), (2, "pitch"), (3, "yaw")):
        others = [k for k in (1, 2, 3) if k != j]
        a_eq = np.vstack([b[0], b[others]])
        b_eq = np.array([thrust, 0.0, 0.0])
        vals = []
        for sgn in (-1.0, 1.0):
            res = linprog(
                -sgn * b[j],
                A_eq=a_eq,
                b_eq=b_eq,
                bounds=[(t_min, t_max)] * n,
                method="highs",
                options={
                    "primal_feasibility_tolerance": 1e-10,
                    "dual_feasibility_tolerance": 1e-10,
                },
            )
            if res.status != 0:
                raise ValueError(f"{name}: thrust {thrust:.6g} N not attainable ({res.message})")
            vals.append(float(b[j] @ res.x))
        out[name] = (vals[0], vals[1])
    return out


def attainable_moment_set(
    b: np.ndarray, t_min: float, t_max: float, thrust: float | None = None
) -> dict[str, float | int]:
    """Volume (N³·m³) and vertex count of the attainable moment set; at fixed ``thrust`` if
    given (module docs)."""
    from scipy.spatial import ConvexHull

    n = b.shape[1]
    bm = b[1:]
    if thrust is None:
        pts = np.array([bm @ np.array(c) for c in itertools.product((t_min, t_max), repeat=n)])
    else:
        bt = b[0]
        found = []
        for i in range(n):
            for rest in itertools.product((t_min, t_max), repeat=n - 1):
                t = np.insert(np.array(rest, float), i, 0.0)
                s = float(bt @ t)
                if bt[i] == 0:
                    continue
                ti = (thrust - s) / bt[i]
                if t_min - 1e-15 <= ti <= t_max + 1e-15:
                    t[i] = ti
                    found.append(bm @ t)
        if len(found) < 4:
            raise ValueError("thrust not attainable or the moment set is degenerate")
        pts = np.array(found)
    hull = ConvexHull(pts)
    return {"volume": float(hull.volume), "vertices": len(hull.vertices)}
