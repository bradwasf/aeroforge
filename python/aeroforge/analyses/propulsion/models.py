"""Propulsion-system models with one interface, used by performance, mission and tables.

Every model answers, at true airspeed ``V`` (m/s) and geometric altitude ``h`` (m):

* ``max_thrust(V, h)`` — N, at full throttle;
* ``thrust(throttle, V, h)`` — N;
* ``rates_for_thrust(T, V, h)`` → :class:`PowerState` (fuel mass flow kg/s, power drawn from the
  energy source W, shaft power W, torque N·m) for steady flight needing thrust ``T``.

``throttle`` is the fraction of *available shaft power* (props) or *available thrust* (jets) —
a modelling definition, not a lever-position calibration.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

from aeroforge.analyses._atmosphere import isa
from aeroforge.analyses.propulsion.electric import electric_power_draw
from aeroforge.analyses.propulsion.piston import piston_available_power
from aeroforge.analyses.propulsion.propeller import (
    PropellerMap,
    actuator_disk_ideal_power,
    actuator_disk_thrust_from_power,
)

__all__ = [
    "ActuatorDiskPropeller",
    "ConstantEfficiencyPropeller",
    "ElectricPropulsion",
    "MapPropeller",
    "PistonPropulsion",
    "PowerState",
    "PropulsionModel",
    "SimpleJet",
]


@dataclass(frozen=True)
class PowerState:
    fuel_flow: float  # kg/s
    power_draw: float  # W drawn from the energy source (fuel: shaft power; electric: P/η)
    shaft_power: float  # W (0 for jets)
    torque: float  # N·m about the thrust axis (0 if unknown)


@runtime_checkable
class PropulsionModel(Protocol):
    def max_thrust(self, airspeed: float, altitude: float) -> float: ...
    def thrust(self, throttle: float, airspeed: float, altitude: float) -> float: ...
    def rates_for_thrust(self, thrust: float, airspeed: float, altitude: float) -> PowerState: ...
    def describe(self) -> dict[str, object]: ...


# ----------------------------------------------------------------------------- propellers
class _Prop(Protocol):
    def thrust_from_power(self, shaft_power: float, airspeed: float, rho: float) -> float: ...
    def power_for_thrust(self, thrust: float, airspeed: float, rho: float) -> float: ...

    rotation_speed: float  # rad/s used for torque (constant-speed assumption)


@dataclass(frozen=True)
class ActuatorDiskPropeller:
    """Momentum-theory propeller with a single loss factor ``k_loss`` (see propeller.py)."""

    diameter: float
    k_loss: float
    rotation_speed: float  # rad/s

    @property
    def disk_area(self) -> float:
        return math.pi * self.diameter**2 / 4

    def thrust_from_power(self, shaft_power: float, airspeed: float, rho: float) -> float:
        return actuator_disk_thrust_from_power(
            shaft_power, airspeed, rho, self.disk_area, self.k_loss
        )

    def power_for_thrust(self, thrust: float, airspeed: float, rho: float) -> float:
        return actuator_disk_ideal_power(thrust, airspeed, rho, self.disk_area) / self.k_loss


@dataclass(frozen=True)
class ConstantEfficiencyPropeller:
    """``T V = η P`` with constant η (Breguet assumption; undefined at V = 0)."""

    efficiency: float
    rotation_speed: float = 0.0

    def thrust_from_power(self, shaft_power: float, airspeed: float, rho: float) -> float:
        if airspeed <= 0:
            raise ValueError("constant-efficiency propeller is undefined at V = 0")
        return self.efficiency * shaft_power / airspeed

    def power_for_thrust(self, thrust: float, airspeed: float, rho: float) -> float:
        if airspeed <= 0:
            raise ValueError("constant-efficiency propeller is undefined at V = 0")
        return thrust * airspeed / self.efficiency


@dataclass(frozen=True)
class MapPropeller:
    """Tabulated C_T/C_P(J) propeller run at constant rotational speed ``rotation_speed``.

    Constant speed: thrust at a power is found by assuming the governor holds ``n`` and blade
    angle adapts — which a single fixed-pitch map cannot represent. Therefore this wrapper only
    evaluates the *map* at constant ``n``: ``thrust_from_power`` returns the map thrust if the
    map power at ``(V, n)`` does not exceed the available power, scaled linearly in power below
    it (documented approximation, warning emitted by the propulsion node).
    """

    prop_map: PropellerMap
    rotation_speed: float  # rad/s

    def _perf(self, airspeed: float, rho: float) -> dict[str, float]:
        return self.prop_map.performance(airspeed, rho, self.rotation_speed / (2 * math.pi))

    def thrust_from_power(self, shaft_power: float, airspeed: float, rho: float) -> float:
        perf = self._perf(airspeed, rho)
        return perf["thrust"] * min(1.0, shaft_power / perf["power"])

    def power_for_thrust(self, thrust: float, airspeed: float, rho: float) -> float:
        perf = self._perf(airspeed, rho)
        if perf["thrust"] <= 0:
            raise ValueError("map gives no positive thrust at this airspeed")
        return thrust / perf["thrust"] * perf["power"]


# ----------------------------------------------------------------------------- engines
@dataclass(frozen=True)
class PistonPropulsion:
    """Piston engine (Gagg–Ferrar lapse, constant BSFC) + propeller; ``n_engines`` identical."""

    sea_level_power: float  # W per engine
    bsfc: float  # kg/J
    propeller: ActuatorDiskPropeller | ConstantEfficiencyPropeller | MapPropeller
    n_engines: int = 1
    delta_isa: float = 0.0
    shaft_power_fn: Callable[[float], float] | None = field(default=None, compare=False)

    def available_shaft_power(self, altitude: float) -> float:
        if self.shaft_power_fn is not None:
            return self.shaft_power_fn(altitude)
        return piston_available_power(self.sea_level_power, altitude, self.delta_isa)

    def thrust(self, throttle: float, airspeed: float, altitude: float) -> float:
        _check_throttle(throttle)
        rho = isa(altitude, self.delta_isa).density
        p = throttle * self.available_shaft_power(altitude)
        return self.n_engines * self.propeller.thrust_from_power(p, airspeed, rho)

    def max_thrust(self, airspeed: float, altitude: float) -> float:
        return self.thrust(1.0, airspeed, altitude)

    def rates_for_thrust(self, thrust: float, airspeed: float, altitude: float) -> PowerState:
        rho = isa(altitude, self.delta_isa).density
        p_each = (
            self.propeller.power_for_thrust(thrust / self.n_engines, airspeed, rho)
            if thrust > 0
            else 0.0
        )
        p = p_each * self.n_engines
        omega = self.propeller.rotation_speed
        return PowerState(self.bsfc * p, p, p, p_each / omega if omega > 0 else 0.0)

    def describe(self) -> dict[str, object]:
        return {
            "type": "piston",
            "lapse": "Gagg–Ferrar (Gudmundsson 2014 eq. 7-16 via SUAVE)",
            "bsfc_kg_per_J": self.bsfc,
            "n_engines": self.n_engines,
            "propeller": type(self.propeller).__name__,
        }


@dataclass(frozen=True)
class ElectricPropulsion:
    """Electric motor (no altitude lapse) + propeller; battery power = shaft / (η_m η_c)."""

    max_shaft_power: float  # W per motor
    motor_efficiency: float
    propeller: ActuatorDiskPropeller | ConstantEfficiencyPropeller | MapPropeller
    controller_efficiency: float = 1.0
    n_engines: int = 1
    delta_isa: float = 0.0

    def thrust(self, throttle: float, airspeed: float, altitude: float) -> float:
        _check_throttle(throttle)
        rho = isa(altitude, self.delta_isa).density
        return self.n_engines * self.propeller.thrust_from_power(
            throttle * self.max_shaft_power, airspeed, rho
        )

    def max_thrust(self, airspeed: float, altitude: float) -> float:
        return self.thrust(1.0, airspeed, altitude)

    def rates_for_thrust(self, thrust: float, airspeed: float, altitude: float) -> PowerState:
        rho = isa(altitude, self.delta_isa).density
        p_each = (
            self.propeller.power_for_thrust(thrust / self.n_engines, airspeed, rho)
            if thrust > 0
            else 0.0
        )
        p = p_each * self.n_engines
        omega = self.propeller.rotation_speed
        return PowerState(
            0.0,
            electric_power_draw(p, self.motor_efficiency, self.controller_efficiency),
            p,
            p_each / omega if omega > 0 else 0.0,
        )

    def describe(self) -> dict[str, object]:
        return {
            "type": "electric",
            "motor_efficiency": self.motor_efficiency,
            "controller_efficiency": self.controller_efficiency,
            "n_engines": self.n_engines,
            "propeller": type(self.propeller).__name__,
        }


@dataclass(frozen=True)
class SimpleJet:
    """Thrust-producing engine with **user-supplied** lapse ``T_max(V, h)/T_SL`` and constant TSFC.

    No built-in turbofan lapse correlation is shipped (none verified); ``lapse`` must come from
    engine data or a cycle analysis.
    """

    sea_level_static_thrust: float  # N, total
    tsfc: float  # kg/(N·s)
    lapse: Callable[[float, float], float] = field(compare=False)

    def max_thrust(self, airspeed: float, altitude: float) -> float:
        return self.sea_level_static_thrust * self.lapse(airspeed, altitude)

    def thrust(self, throttle: float, airspeed: float, altitude: float) -> float:
        _check_throttle(throttle)
        return throttle * self.max_thrust(airspeed, altitude)

    def rates_for_thrust(self, thrust: float, airspeed: float, altitude: float) -> PowerState:
        return PowerState(self.tsfc * max(thrust, 0.0), 0.0, 0.0, 0.0)

    def describe(self) -> dict[str, object]:
        return {"type": "jet", "tsfc_kg_per_N_s": self.tsfc, "lapse": "user-supplied"}


def _check_throttle(t: float) -> None:
    if not 0.0 <= t <= 1.0:
        raise ValueError(f"throttle must be in [0, 1], got {t}")
