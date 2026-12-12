"""Multirotor hover from a measured static rotor map plus momentum theory.

Assumptions (stated in every result):

* ``n`` identical rotors with vertical thrust share the weight equally, ``T_i = m g/n``.
  Rotor-rotor interference, fuselage download and ground effect are not modelled; when the map
  was measured on the vehicle (``kind = "installed"``) the installation effects present in that
  measurement are included implicitly.
* The rotor operates on its static map (zero free stream): rotor speed from ``T_i = C_T(Ω)
  ρ n² D⁴`` and shaft power ``P_i = C_P(Ω) ρ n³ D⁵`` (:mod:`.rotor_map`).

Momentum theory (Rankine–Froude, uniform actuator disk) gives, for the same thrust:
``v_h = √(T/(2ρA))``, ideal power ``P_ideal = T v_h``, and the figure of merit
``FM = P_ideal/P``. With measured coefficients this is ``√(2/π) C_T^{3/2}/C_P`` (rotor_map
module docs); both forms are returned and agree to rounding (check A1).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from aeroforge.analyses._atmosphere import G0
from aeroforge.analyses.multirotor.rotor_map import (
    StaticRotorMap,
    figure_of_merit_propeller,
    propeller_to_rotorcraft,
)

__all__ = ["HoverPoint", "hover"]


@dataclass(frozen=True)
class HoverPoint:
    """Hover operating point (SI units; per-rotor values unless prefixed ``total_``)."""

    thrust: float
    """Thrust per rotor, N."""
    rpm: float
    omega: float
    """Rotor speed, rad/s."""
    ct: float
    cp: float
    """Propeller-convention coefficients at the hover speed."""
    ct_rotorcraft: float
    cp_rotorcraft: float
    shaft_power: float
    """Per rotor, W."""
    torque: float
    """Per rotor, N·m."""
    induced_velocity: float
    """Momentum-theory hover induced velocity ``v_h``, m/s."""
    ideal_power: float
    """``T v_h`` per rotor, W."""
    figure_of_merit: float
    """``P_ideal/P`` from the dimensional powers."""
    figure_of_merit_coefficients: float
    """``√(2/π) C_T^{3/2}/C_P`` from the coefficients (same quantity)."""
    tip_speed: float
    """``ΩR``, m/s."""
    disk_loading: float
    """``T/A``, N/m²."""
    power_loading: float
    """``T/P``, N/W."""
    total_shaft_power: float
    """All rotors, W."""
    n_rotors: int


def hover(
    mass: float,
    n_rotors: int,
    rotor_map: StaticRotorMap,
    rho: float,
    g: float = G0,
) -> HoverPoint:
    """Hover point of ``n_rotors`` identical rotors lifting ``mass`` (kg) at density ``rho``.

    Raises :class:`~aeroforge.analyses.multirotor.rotor_map.MapRangeError` when the required
    thrust per rotor is outside the map's measured range.
    """
    if not (math.isfinite(mass) and mass > 0):
        raise ValueError("mass must be finite and > 0")
    if n_rotors < 1:
        raise ValueError("n_rotors must be ≥ 1")
    if not (math.isfinite(rho) and rho > 0):
        raise ValueError("rho must be finite and > 0")
    t = mass * g / n_rotors
    rpm = rotor_map.rpm_for_thrust(t, rho)
    ct, cp = rotor_map.coefficients(rpm)
    n = rpm / 60.0
    d = rotor_map.diameter
    p = cp * rho * n**3 * d**5
    omega = 2.0 * math.pi * n
    area = rotor_map.disk_area
    vh = math.sqrt(t / (2.0 * rho * area))
    ct_rc, cp_rc = propeller_to_rotorcraft(ct, cp)
    return HoverPoint(
        thrust=t,
        rpm=rpm,
        omega=omega,
        ct=ct,
        cp=cp,
        ct_rotorcraft=ct_rc,
        cp_rotorcraft=cp_rc,
        shaft_power=p,
        torque=p / omega,
        induced_velocity=vh,
        ideal_power=t * vh,
        figure_of_merit=t * vh / p,
        figure_of_merit_coefficients=figure_of_merit_propeller(ct, cp),
        tip_speed=omega * d / 2.0,
        disk_loading=t / area,
        power_loading=t / p,
        total_shaft_power=n_rotors * p,
        n_rotors=n_rotors,
    )
