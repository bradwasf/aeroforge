"""Rotor momentum theory: hover, axial climb, edgewise forward flight, multirotor endurance.

All relations follow from Rankine–Froude momentum theory for a uniformly loaded actuator disk
(derivations in docs/modules/analyses.md; same model as the propeller module):

* hover induced velocity ``v_h = sqrt(T/(2ρA))``, ideal power ``P_h = T v_h``;
* figure of merit ``FM = P_ideal/P_actual`` (a user input — measured or from a blade-element
  analysis; no default value is shipped);
* axial climb at ``V_c ≥ 0``: ``v_i/v_h = −V_c/(2v_h) + sqrt((V_c/(2v_h))² + 1)``, ideal power
  ``P = T(V_c + v_i)``; shaft power adds the hover profile power ``T v_h (1/FM − 1)``, held
  constant in climb (see :func:`axial_climb_power`);
* edgewise forward flight with the disk parallel to the flow (Glauert's momentum relation
  ``v_i = v_h² / sqrt(V² + v_i²)``): ``v_i² = (−V² + sqrt(V⁴ + 4 v_h⁴))/2``, induced power
  ``T v_i``. Profile and parasite power are **not** modelled here (they need blade data); the
  forward-flight function therefore returns induced power only and says so.

Validity: momentum theory is not valid in descent through the vortex-ring state; descent is
rejected. Non-uniform inflow, tip losses and blade profile drag enter only through ``FM``.
"""

from __future__ import annotations

import math

from aeroforge.analyses._atmosphere import G0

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
    """Shaft power in axial climb, W: ``P = T (V_c + v_i) + P_h,ideal (1/FM − 1)``.

    Derivation (momentum theory as in Leishman, *Principles of Helicopter Aerodynamics*, 2nd ed.,
    2006, ch. 2, momentum theory in hover and axial flight, and ch. 3, blade-element analysis;
    SOURCES.md [LEISHMAN-2006]: the book was not read for this function, and the algebra below
    is self-contained):

    1. Rankine–Froude momentum theory in axial climb gives the ideal (induced + useful) power
       ``P_ideal(V_c) = T (V_c + v_i)`` with ``v_i/v_h = −V_c/(2v_h) + sqrt((V_c/(2v_h))² + 1)``.
    2. The figure of merit is defined in hover only: ``FM = P_h,ideal / P_h`` with
       ``P_h,ideal = T v_h``. Writing the actual hover power as ideal power plus a profile
       (and non-ideal-loss) power ``P_0`` gives ``P_0 = P_h,ideal (1/FM − 1)``.
    3. Assumption: ``P_0`` stays at its hover value in climb (profile drag changes little with
       V_c at moderate climb rates and fixed thrust; non-uniform-inflow and tip losses are
       lumped into it). Then ``P(V_c) = T (V_c + v_i) + P_0``.

    The useful climb power ``T V_c`` and the induced power are *not* divided by FM: dividing the
    whole ideal climb power by the hover FM (the earlier form) scales the profile loss with the
    climb rate, which contradicts assumption 3 (+12.9 % at ``V_c = v_h``, FM = 0.7). At
    ``V_c = 0`` both forms reduce to ``P_h,ideal / FM``.
    """
    _pos(figure_of_merit=figure_of_merit)
    if figure_of_merit > 1:
        raise ValueError("figure_of_merit must be ≤ 1")
    if climb_speed < 0:
        raise ValueError("descent is outside momentum-theory validity (vortex-ring state)")
    vh = hover_induced_velocity(thrust, rho, disk_area)
    x = climb_speed / (2 * vh)
    vi = vh * (-x + math.sqrt(x * x + 1))
    p0 = thrust * vh * (1.0 / figure_of_merit - 1.0)
    return thrust * (climb_speed + vi) + p0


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
    g: float = G0,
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
