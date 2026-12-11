"""Takeoff and landing distances.

Ground segments are integrated from the point-mass equation along the runway (first principles):

    m dV/dt = T(V) − D − μ (W − L),   D = ½ρV²S C_D,g,   L = ½ρV²S C_L,g,

so ``s = ∫ V/a(V) dV`` and ``t = ∫ 1/a(V) dV`` (``scipy.integrate.quad``). For constant thrust the
integral has the closed form ``s = ln(A/(A − B V²)) / (2B)`` with ``A = T/m − μg`` and
``B = ρS(C_D − μC_L)/(2m)`` (used by the tests).

Airborne segments use Torenbeek's simplified relations as implemented in AeroSandbox 4.2.10
``library.field_lengths.field_length_analysis_torenbeek`` (E. Torenbeek, *Synthesis of Subsonic
Airplane Design*, 1976, §5.4.5–5.4.6; transcribed from AeroSandbox, not from the book):

* climb gradient after liftoff ``γ = T/W − 1/(L/D)_climb``;
* liftoff speed ``V_LOF = V_obs · max((1 + √2 γ)^(−1/2), k_LOF,min / k_obs)`` with
  ``V_obs = k_obs V_S`` (AeroSandbox uses a smooth max with hardness 100; here a hard max);
* takeoff air distance ``V_LOF²/(√2 g) + h_obs/γ``;
* landing air distance ``((V_A² − V_TD²)/(2g) + h_obs) / γ̄`` with ``γ̄ = 2 tan θ_app``;
* landing ground roll with constant braking deceleration ``t_inertia V_TD + V_TD²/(2 a_b)``.

Defaults (obstacle 35 ft, μ = 0.02, k_obs = 1.3, k_LOF,min = 1.2, k_A = 1.3, a_b = 0.37 g,
θ_app = 3°, t_inertia = 4.5 s; deceleration given in units of ``g``) are AeroSandbox's defaults, i.e. engineering assumptions, not
certification values. FAR/CS 23 uses a 50 ft obstacle. No regulatory field-length factors are
applied.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass

from scipy.integrate import quad

from aeroforge.analyses._atmosphere import G0
from aeroforge.model.units import FT

__all__ = [
    "GroundRoll",
    "constant_thrust_ground_roll",
    "ground_roll",
    "landing_distance_torenbeek",
    "takeoff_distance_torenbeek",
]


@dataclass(frozen=True)
class GroundRoll:
    distance: float  # m
    time: float  # s


def ground_roll(
    *,
    mass: float,
    wing_area: float,
    rho: float,
    cl_ground: float,
    cd_ground: float,
    mu: float,
    v_start: float,
    v_end: float,
    thrust: Callable[[float], float],
    g: float = G0,
) -> GroundRoll:
    """Integrate the runway equation of motion between two ground speeds (no wind).

    Works for acceleration (``v_end > v_start``, takeoff) and deceleration (``v_end < v_start``,
    braking with ``mu`` = braking friction and ``thrust`` = idle/reverse thrust). Raises
    ``ValueError`` if the acceleration changes sign before ``v_end`` is reached.
    """
    for k, v in (("mass", mass), ("wing_area", wing_area), ("rho", rho), ("g", g)):
        if not v > 0:
            raise ValueError(f"{k} must be > 0")
    if v_start < 0 or v_end < 0:
        raise ValueError("speeds must be ≥ 0")
    w = mass * g
    sign = 1.0 if v_end >= v_start else -1.0

    def accel(v: float) -> float:
        q_s = 0.5 * rho * v * v * wing_area
        a = (thrust(v) - q_s * cd_ground - mu * (w - q_s * cl_ground)) / mass
        if sign * a <= 0:
            raise ValueError(
                f"ground acceleration has wrong sign at V={v:.3f} m/s (a={a:.4g} m/s²): "
                "the target speed cannot be reached"
            )
        return a

    lo, hi = sorted((v_start, v_end))
    opts = {"epsabs": 0.0, "epsrel": 1e-12, "limit": 200}
    s, _ = quad(lambda v: v / abs(accel(v)), lo, hi, **opts)
    t, _ = quad(lambda v: 1.0 / abs(accel(v)), lo, hi, **opts)
    return GroundRoll(float(s), float(t))


def constant_thrust_ground_roll(
    *,
    mass: float,
    wing_area: float,
    rho: float,
    cl_ground: float,
    cd_ground: float,
    mu: float,
    v_liftoff: float,
    thrust: float,
    g: float = G0,
) -> float:
    """Closed-form takeoff ground roll for constant thrust, m (see module docstring)."""
    a = thrust / mass - mu * g
    b = rho * wing_area * (cd_ground - mu * cl_ground) / (2 * mass)
    if a <= 0 or a - b * v_liftoff**2 <= 0:
        raise ValueError("liftoff speed not reachable")
    if b == 0:
        return v_liftoff**2 / (2 * a)
    return math.log(a / (a - b * v_liftoff**2)) / (2 * b)


def takeoff_distance_torenbeek(
    *,
    v_stall: float,
    thrust_to_weight: float,
    lift_to_drag_climb: float,
    ground_roll_fn: Callable[[float], GroundRoll],
    obstacle_height: float = 35 * FT,
    v_obstacle_over_v_stall: float = 1.3,
    min_v_liftoff_over_v_stall: float = 1.2,
    g: float = G0,
) -> dict[str, float]:
    """Takeoff distance to the obstacle: integrated ground roll + Torenbeek air distance.

    ``ground_roll_fn(v_liftoff)`` returns the ground roll to the given liftoff speed.
    """
    gamma = thrust_to_weight - 1.0 / lift_to_drag_climb
    if gamma <= 0:
        raise ValueError(f"climb gradient after liftoff ≤ 0 (γ={gamma:.4g}): cannot clear obstacle")
    v_obs = v_obstacle_over_v_stall * v_stall
    ratio = max(
        (1 + gamma * math.sqrt(2.0)) ** -0.5, min_v_liftoff_over_v_stall / v_obstacle_over_v_stall
    )
    v_lof = v_obs * ratio
    gr = ground_roll_fn(v_lof)
    air = v_lof**2 / (g * math.sqrt(2.0)) + obstacle_height / gamma
    return {
        "ground_roll": gr.distance,
        "ground_roll_time": gr.time,
        "airborne_distance": air,
        "total_distance": gr.distance + air,
        "v_liftoff": v_lof,
        "v_obstacle": v_obs,
        "climb_gradient": gamma,
    }


def landing_distance_torenbeek(
    *,
    v_stall: float,
    v_touchdown_over_v_stall: float = 1.2,
    v_approach_over_v_stall: float = 1.3,
    obstacle_height: float = 35 * FT,
    approach_angle: float = math.radians(3.0),
    braking_deceleration_g: float = 0.37,
    inertia_time: float = 4.5,
    g: float = G0,
) -> dict[str, float]:
    """Landing distance from the obstacle (Torenbeek as in AeroSandbox), m.

    ``v_touchdown_over_v_stall`` default 1.2 equals AeroSandbox's liftoff-speed floor, which its
    analysis reuses as touchdown speed; set it explicitly for a specific aircraft.
    """
    if not (v_stall > 0 and braking_deceleration_g > 0 and 0 < approach_angle < math.pi / 2):
        raise ValueError("invalid landing inputs")
    v_a = v_approach_over_v_stall * v_stall
    v_td = v_touchdown_over_v_stall * v_stall
    gbar = 2 * math.tan(approach_angle)
    air = ((v_a**2 - v_td**2) / (2 * g) + obstacle_height) / gbar
    gr = inertia_time * v_td + v_td**2 / (2 * braking_deceleration_g * g)
    return {
        "airborne_distance": air,
        "ground_roll": gr,
        "total_distance": air + gr,
        "v_approach": v_a,
        "v_touchdown": v_td,
    }
