"""Battery-electric multirotor endurance: energy model with stated assumptions.

Model:

* usable battery energy ``E = C · V_nom · f_usable`` (capacity in A·h converted to coulombs):
  constant voltage at its nominal value over the discharge, no rate (Peukert) or temperature
  effect, no reserve beyond ``1 − f_usable``;
* electrical power at constant shaft power ``P_shaft``:
  ``P_el = P_shaft/η + P_avionics``, with ``η`` the battery-to-shaft efficiency of motor and
  driver (one constant value) and ``P_avionics`` the constant non-propulsive load;
* endurance ``t = E/P_el`` (constant mass, constant power: a hover-only profile).

:func:`derive_efficiency` back-computes ``η`` from one measured electrical operating point and
the shaft power at the same thrust; its use is documented where it is applied.
"""

from __future__ import annotations

import math

__all__ = [
    "battery_energy",
    "derive_efficiency",
    "electrical_power",
    "endurance",
]


def _pos(**kw: float) -> None:
    for k, v in kw.items():
        if not (math.isfinite(v) and v > 0):
            raise ValueError(f"{k} must be finite and > 0, got {v!r}")


def battery_energy(
    capacity_ah: float, nominal_voltage: float, usable_fraction: float = 1.0
) -> float:
    """``C · 3600 · V_nom · f_usable``, J."""
    _pos(capacity_ah=capacity_ah, nominal_voltage=nominal_voltage, usable_fraction=usable_fraction)
    if usable_fraction > 1.0:
        raise ValueError("usable_fraction must be ≤ 1")
    return capacity_ah * 3600.0 * nominal_voltage * usable_fraction


def electrical_power(shaft_power: float, efficiency: float, avionics_power: float = 0.0) -> float:
    """``P_shaft/η + P_avionics``, W."""
    _pos(shaft_power=shaft_power, efficiency=efficiency)
    if efficiency > 1.0:
        raise ValueError("efficiency must be ≤ 1")
    if not (math.isfinite(avionics_power) and avionics_power >= 0):
        raise ValueError("avionics_power must be finite and ≥ 0")
    return shaft_power / efficiency + avionics_power


def endurance(usable_energy: float, electric_power: float) -> float:
    """``E/P_el``, s."""
    _pos(usable_energy=usable_energy, electric_power=electric_power)
    return usable_energy / electric_power


def derive_efficiency(
    shaft_power: float, total_electrical_power: float, avionics_power: float
) -> float:
    """``η = P_shaft/(P_el,total − P_avionics)`` from one measured operating point."""
    _pos(shaft_power=shaft_power, total_electrical_power=total_electrical_power)
    p_motor = total_electrical_power - avionics_power
    if not p_motor > 0:
        raise ValueError("electrical power must exceed the avionics power")
    eta = shaft_power / p_motor
    if eta > 1.0:
        raise ValueError(f"derived efficiency {eta:.4g} > 1: inconsistent inputs")
    return eta
