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

``aero_sweep`` is any upstream node whose output has the fields of
:class:`~aeroforge.analyses.nodes.aero.AeroSweepOutput` (an adapter-backed aero node).
"""

from aeroforge.analyses.nodes.aero import AeroSweepOutput, DragPolarNode
from aeroforge.analyses.nodes.mass import MassBuildupNode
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
)

__all__ = [
    "NODE_TYPES",
    "AeroSweepOutput",
    "ConstraintAnalysisNode",
    "DragPolarNode",
    "EnvelopeNode",
    "MassBuildupNode",
    "MissionNode",
    "PropulsionTableNode",
    "StaticStabilityNode",
]
