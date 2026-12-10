"""Rotor momentum theory: hover, axial climb, edgewise forward flight, multirotor endurance.

All relations follow from Rankine–Froude momentum theory for a uniformly loaded actuator disk
(derivations in docs/modules/analyses.md; same model as the propeller module):

* hover induced velocity ``v_h = sqrt(T/(2ρA))``, ideal power ``P_h = T v_h``;
* figure of merit ``FM = P_ideal/P_actual`` (a user input — measured or from a blade-element
  analysis; no default value is shipped);
* axial climb at ``V_c ≥ 0``: ``v_i/v_h = −V_c/(2v_h) + sqrt((V_c/(2v_h))² + 1)``, ideal power
  ``P = T(V_c + v_i)``;
* edgewise forward flight with the disk parallel to the flow (Glauert's momentum relation
  ``v_i = v_h² / sqrt(V² + v_i²)``): ``v_i² = (−V² + sqrt(V⁴ + 4 v_h⁴))/2``, induced power
  ``T v_i``. Profile and parasite power are **not** modelled here (they need blade data); the
  forward-flight function therefore returns induced power only and says so.

Validity: momentum theory is not valid in descent through the vortex-ring state; descent is
rejected. Non-uniform inflow, tip losses and blade profile drag enter only through ``FM``.
"""

from __future__ import annotations

import math

__all__ = [
    "axial_climb_power",
    "forward_flight_induced_power",
    "hover_ideal_power",
    "hover_induced_velocity",
    "multirotor_hover_endurance",
    "multirotor_hover_power",
]


def _pos(**kw: float) -> None:
    for k, v in kw.items():
        if not (math.isfinite(v) and v > 0):
            raise ValueError(f"{k} must be finite and > 0, got {v!r}")


def hover_induced_velocity(thrust: float, rho: float, disk_area: float) -> float:
    """``v_h = sqrt(T/(2ρA))``, m/s."""
    _pos(thrust=thrust, rho=rho, disk_area=disk_area)
    return math.sqrt(thrust / (2 * rho * disk_area))


def hover_ideal_power(thrust: float, rho: float, disk_area: float) -> float:
    """``T^{3/2}/sqrt(2ρA)``, W."""
    return thrust * hover_induced_velocity(thrust, rho, disk_area)


def axial_climb_power(
    thrust: float, climb_speed: float, rho: float, disk_area: float, figure_of_merit: float
) -> float:
    """Shaft power in axial climb, W: ideal momentum power divided by the hover FM.

    Using the hover FM in climb is an approximation (profile power changes little with V_c at
    moderate climb rates); it is exact for the ideal part.
    """
    _pos(figure_of_merit=figure_of_merit)
    if climb_speed < 0:
        raise ValueError("descent is outside momentum-theory validity (vortex-ring state)")
    vh = hover_induced_velocity(thrust, rho, disk_area)
    x = climb_speed / (2 * vh)
    vi = vh * (-x + math.sqrt(x * x + 1))
    return thrust * (climb_speed + vi) / figure_of_merit


def forward_flight_induced_power(
    thrust: float, airspeed: float, rho: float, disk_area: float
) -> float:
    """Ideal induced power of an edgewise disk (disk parallel to the flow), W. Induced only."""
    if airspeed < 0:
        raise ValueError("airspeed must be ≥ 0")
    vh = hover_induced_velocity(thrust, rho, disk_area)
    vi2 = 0.5 * (-(airspeed**2) + math.sqrt(airspeed**4 + 4 * vh**4))
    return thrust * math.sqrt(vi2)


def multirotor_hover_power(
    mass: float,
    n_rotors: int,
    rotor_radius: float,
    rho: float,
    figure_of_merit: float,
    electrical_efficiency: float,
    g: float = 9.80665,
) -> float:
    """Battery power to hover, W: ``n · (T_i^{3/2}/sqrt(2ρA_i)) / (FM η)``, ``T_i = m g / n``.

    Assumes isolated, non-interacting rotors with vertical thrust (no overlap or fuselage
    download).
    """
    _pos(
        mass=mass,
        rotor_radius=rotor_radius,
        rho=rho,
        figure_of_merit=figure_of_merit,
        electrical_efficiency=electrical_efficiency,
    )
    if n_rotors < 1:
        raise ValueError("n_rotors must be ≥ 1")
    t_i = mass * g / n_rotors
    a_i = math.pi * rotor_radius**2
    return n_rotors * hover_ideal_power(t_i, rho, a_i) / (figure_of_merit * electrical_efficiency)


def multirotor_hover_endurance(usable_energy: float, hover_power: float) -> float:
    """Hover endurance ``E_usable / P_hover``, s (constant mass, constant power)."""
    _pos(usable_energy=usable_energy, hover_power=hover_power)
    return usable_energy / hover_power
