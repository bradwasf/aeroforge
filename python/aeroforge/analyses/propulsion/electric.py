"""Battery-electric power chain: power draw, energy, endurance and range.

Definitions only (no empirical constants):

* electrical power drawn from the battery ``P_batt = P_shaft / (η_motor · η_controller)``;
* usable energy ``E_use = E_nominal · f_usable``; time to drain at constant draw
  ``t = E_use / P_batt``;
* Hepperle's battery-electric range equation for constant mass and constant L/D
  (M. Hepperle, *Electric Flight – Potential and Limitations*, NATO STO-MP-AVT-209, paper 9,
  2012, eqs. (1)–(8), p. 9-14):

      R = E* · η_total · (1/g) · (L/D) · (m_battery / m),

  where ``E* = E/m_battery`` is the battery specific energy and ``η_total`` the chain efficiency
  from battery to propulsive power (battery → controller → motor → propeller). The equivalent
  form used here, ``R = E_use η_total (L/D) / (m g)``, follows by substituting ``E* m_battery``.
  Endurance at airspeed ``V`` follows from Hepperle's eq. (2) with eq. (6):
  ``t = E_use η_total (L/D) / (m g V)``.

Limitations: battery voltage sag, Peukert effects, temperature and ageing are not modelled; the
usable-energy fraction is the only capacity derating.
"""

from __future__ import annotations

import math

from aeroforge.analyses._atmosphere import G0

__all__ = [
    "battery_endurance",
    "electric_endurance_constant_ld",
    "electric_power_draw",
    "electric_range_hepperle",
]


def _pos(name: str, v: float) -> None:
    if not (math.isfinite(v) and v > 0.0):
        raise ValueError(f"{name} must be finite and > 0, got {v!r}")


def electric_power_draw(
    shaft_power: float, motor_efficiency: float, controller_efficiency: float = 1.0
) -> float:
    """Battery power for a given motor shaft power, W."""
    _pos("motor_efficiency", motor_efficiency)
    _pos("controller_efficiency", controller_efficiency)
    if motor_efficiency > 1 or controller_efficiency > 1:
        raise ValueError("efficiencies must be ≤ 1")
    if shaft_power < 0:
        raise ValueError("shaft_power must be ≥ 0")
    return shaft_power / (motor_efficiency * controller_efficiency)


def battery_endurance(energy: float, power_draw: float, usable_fraction: float = 1.0) -> float:
    """Time to drain ``usable_fraction·energy`` (J) at constant ``power_draw`` (W), s."""
    _pos("energy", energy)
    _pos("power_draw", power_draw)
    if not 0 < usable_fraction <= 1:
        raise ValueError("usable_fraction must be in (0, 1]")
    return energy * usable_fraction / power_draw


def electric_range_hepperle(
    usable_energy: float,
    total_efficiency: float,
    lift_to_drag: float,
    mass: float,
    g: float = G0,
) -> float:
    """Hepperle (2012) eq. (8) range for constant mass and L/D, m.

    Parameters
    ----------
    usable_energy : float
        Battery energy actually available, J (``E* m_battery`` × usable fraction).
    total_efficiency : float
        Battery-to-propulsive-power efficiency η_total [-].
    lift_to_drag : float
        Cruise L/D [-].
    mass : float
        Aircraft mass (constant), kg.
    """
    for k, v in (
        ("usable_energy", usable_energy),
        ("total_efficiency", total_efficiency),
        ("lift_to_drag", lift_to_drag),
        ("mass", mass),
        ("g", g),
    ):
        _pos(k, v)
    return usable_energy * total_efficiency * lift_to_drag / (mass * g)


def electric_endurance_constant_ld(
    usable_energy: float,
    total_efficiency: float,
    lift_to_drag: float,
    mass: float,
    airspeed: float,
    g: float = G0,
) -> float:
    """Endurance ``E η L/D / (m g V)`` at constant airspeed (Hepperle eqs. 2, 6), s."""
    _pos("airspeed", airspeed)
    return (
        electric_range_hepperle(usable_energy, total_efficiency, lift_to_drag, mass, g) / airspeed
    )
