"""Quadcopter / multirotor analyses (M3, D-012 amendment): hover, endurance, forward flight,
control allocation and the 6-DOF reference-vehicle simulation.

Modules
-------
rotor_map
    Measured static rotor maps (C_T, C_P vs RPM) and the figure of merit.
hover
    Hover from a measured map plus momentum theory.
endurance
    Battery energy model with stated assumptions.
forward_flight
    Level forward flight: trim, Glauert edgewise inflow iteration, drag and power.
allocation
    Effectiveness matrix, mixer, saturation handling, attainable moment set.
crazyflie2
    The reference quadcopter (Bitcraze Crazyflie 2.0) from public measured data.
simulation
    6-DOF model of the reference quadcopter on the dynamics core, hover trim, step responses.

Validation: validation/reports/multirotor.md. Theory: docs/modules/multirotor.md.
"""

from aeroforge.analyses.multirotor.allocation import (
    AllocationResult,
    RotorLayout,
    allocate,
    attainable_moment_set,
    effectiveness_matrix,
    moment_limits_at_thrust,
)
from aeroforge.analyses.multirotor.endurance import (
    battery_energy,
    derive_efficiency,
    electrical_power,
    endurance,
)
from aeroforge.analyses.multirotor.forward_flight import (
    ForwardFlightPoint,
    RotorDrag,
    forward_flight,
    glauert_induced_velocity,
)
from aeroforge.analyses.multirotor.hover import HoverPoint, hover
from aeroforge.analyses.multirotor.rotor_map import (
    MapRangeError,
    StaticRotorMap,
    figure_of_merit_propeller,
    figure_of_merit_rotorcraft,
    propeller_to_rotorcraft,
)

__all__ = [
    "AllocationResult",
    "ForwardFlightPoint",
    "HoverPoint",
    "MapRangeError",
    "RotorDrag",
    "RotorLayout",
    "StaticRotorMap",
    "allocate",
    "attainable_moment_set",
    "battery_energy",
    "derive_efficiency",
    "effectiveness_matrix",
    "electrical_power",
    "endurance",
    "figure_of_merit_propeller",
    "figure_of_merit_rotorcraft",
    "forward_flight",
    "glauert_induced_velocity",
    "hover",
    "moment_limits_at_thrust",
    "propeller_to_rotorcraft",
]
