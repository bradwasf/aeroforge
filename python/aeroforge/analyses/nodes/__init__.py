"""Analysis-graph node types (``aeroforge.graph.AnalysisNode``) wrapping the analyses.

| type_id | needs | reads | provenance |
|---|---|---|---|
| ``mass.buildup`` | — | ``/mass``, ``/propulsion/energy``, ``/uncertainty`` | analytical |
| ``propulsion.table`` | — | engines, rotors, energy | analytical |
| ``sizing.constraints`` | — | requirements, MTOM, reference, propulsion | analytical |
| ``performance.drag_polar`` | ``aero_sweep`` | — | solver_output |
| ``performance.envelope`` | ``polar`` | MTOM, reference, propulsion | analytical |
| ``performance.mission`` | ``polar`` | MTOM, requirements, reference, propulsion | analytical |
| ``stability.static`` | ``aero_sweep``, ``mass`` | wings, reference | solver_output |
| ``multirotor.hover`` | — | MTOM, rotors | analytical |
| ``multirotor.endurance`` | ``hover`` | rotors, engines, energy | analytical |
| ``multirotor.forward_flight`` | — | MTOM, rotors | analytical |
| ``multirotor.allocation`` | — | mass, rotors | analytical |

The multirotor nodes take the measured static rotor map as a setting
(:mod:`aeroforge.analyses.nodes.multirotor`).

``aero_sweep`` is any upstream node whose output has the fields of
:class:`~aeroforge.analyses.nodes.aero.AeroSweepOutput` (an adapter-backed aero node).
"""

from aeroforge.analyses.nodes.aero import AeroSweepOutput, DragPolarNode
from aeroforge.analyses.nodes.mass import MassBuildupNode
from aeroforge.analyses.nodes.multirotor import (
    MultirotorAllocationNode,
    MultirotorEnduranceNode,
    MultirotorForwardFlightNode,
    MultirotorHoverNode,
)
from aeroforge.analyses.nodes.performance import EnvelopeNode, MissionNode
from aeroforge.analyses.nodes.propulsion import PropulsionTableNode
from aeroforge.analyses.nodes.sizing import ConstraintAnalysisNode
from aeroforge.analyses.nodes.stability import StaticStabilityNode

NODE_TYPES = (
    MassBuildupNode,
    PropulsionTableNode,
    ConstraintAnalysisNode,
    DragPolarNode,
    EnvelopeNode,
    MissionNode,
    StaticStabilityNode,
    MultirotorHoverNode,
    MultirotorEnduranceNode,
    MultirotorForwardFlightNode,
    MultirotorAllocationNode,
)

__all__ = [
    "NODE_TYPES",
    "AeroSweepOutput",
    "ConstraintAnalysisNode",
    "DragPolarNode",
    "EnvelopeNode",
    "MassBuildupNode",
    "MissionNode",
    "MultirotorAllocationNode",
    "MultirotorEnduranceNode",
    "MultirotorForwardFlightNode",
    "MultirotorHoverNode",
    "PropulsionTableNode",
    "StaticStabilityNode",
]
