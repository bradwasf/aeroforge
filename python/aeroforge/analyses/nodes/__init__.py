"""Analysis-graph node types (``aeroforge.graph.AnalysisNode``) wrapping the analyses.

| type_id | needs | reads | provenance |
|---|---|---|---|
| ``mass.buildup`` | — | ``/mass``, ``/propulsion/energy``, ``/uncertainty`` | analytical |
| ``propulsion.table`` | — | engines, rotors, energy | analytical |
| ``sizing.constraints`` | — | requirements, MTOM, reference, propulsion | analytical |
| ``aero.sweep`` | — (solver ``aero_coefficients``) | aero view, condition | solver_output |
| ``aero.derivatives`` | ``mass`` (solver ``aero_derivatives``) | aero view, condition | solver_output |
| ``performance.drag_polar`` | ``aero_sweep`` | — | solver_output |
| ``performance.envelope`` | ``polar`` | MTOM, reference, propulsion | analytical |
| ``performance.mission`` | ``polar`` | MTOM, requirements, reference, propulsion | analytical |
| ``stability.static`` | ``aero_sweep``, ``mass`` | wings, reference | solver_output |
| ``stability.dynamic`` | ``derivatives``, ``polar``, ``propulsion``, ``mass`` | control surfaces | solver_output |
| ``simulation.six_dof`` | as ``stability.dynamic`` | control surfaces | solver_output |
| ``aero.span_load`` | — | meta, wings, bodies, reference, airfoils (solver ``span_loading``) | solver_output |
| ``structures.wing_box`` | ``span_load`` | structures, wings, airfoils, requirements, mass | analytical |
| ``multirotor.hover`` | — | MTOM, rotors | analytical |
| ``multirotor.endurance`` | ``hover`` | rotors, engines, energy | analytical |
| ``multirotor.forward_flight`` | — | MTOM, rotors | analytical |
| ``multirotor.allocation`` | — | mass, rotors | analytical |

The multirotor nodes take the measured static rotor map as a setting
(:mod:`aeroforge.analyses.nodes.multirotor`).

``aero_sweep`` is any upstream node whose output has the fields of
:class:`~aeroforge.analyses.nodes.aero.AeroSweepOutput` (e.g. ``aero.sweep``);
``span_load`` likewise for :class:`~aeroforge.analyses.nodes.structures.SpanLoadOutput`.

The service discovers this package through :func:`register`, which also registers the geometry
node types (``geometry.mesh``, ``geometry.properties``) and the ``fixed_wing`` graph template
(:mod:`aeroforge.analyses.nodes.templates`).
"""

from typing import Any

from aeroforge.analyses.nodes.aero import AeroSweepOutput, DragPolarNode
from aeroforge.analyses.nodes.aero_solver import AeroDerivativesNode, AeroSweepNode
from aeroforge.analyses.nodes.flight_dynamics import DynamicStabilityNode, Simulation6DofNode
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
from aeroforge.analyses.nodes.structures import SpanLoadNode, SpanLoadOutput, WingBoxNode
from aeroforge.analyses.nodes.templates import fixed_wing_template

NODE_TYPES = (
    MassBuildupNode,
    PropulsionTableNode,
    ConstraintAnalysisNode,
    AeroSweepNode,
    AeroDerivativesNode,
    DragPolarNode,
    EnvelopeNode,
    MissionNode,
    StaticStabilityNode,
    DynamicStabilityNode,
    Simulation6DofNode,
    SpanLoadNode,
    WingBoxNode,
    MultirotorHoverNode,
    MultirotorEnduranceNode,
    MultirotorForwardFlightNode,
    MultirotorAllocationNode,
)


def register(plugins: Any) -> None:
    """Service plug-in hook (``aeroforge.service.plugins``): node types and templates."""
    from aeroforge.service.plugins import GraphTemplate

    for cls in NODE_TYPES:
        plugins.node_types.register(cls)
    try:
        from aeroforge.geometry.nodes import GeometryMeshNode, GeometryPropertiesNode
    except ModuleNotFoundError as e:  # geometry package absent from this build
        if not (e.name or "").startswith("aeroforge.geometry"):
            plugins.problems.append(f"aeroforge.geometry.nodes: {e}")
    else:
        plugins.node_types.register(GeometryMeshNode)
        plugins.node_types.register(GeometryPropertiesNode)
    plugins.add_template(
        GraphTemplate(
            "fixed_wing",
            (fixed_wing_template.__doc__ or "").strip(),
            fixed_wing_template,
            vehicle_classes=("fixed_wing",),
        )
    )


__all__ = [
    "NODE_TYPES",
    "AeroDerivativesNode",
    "AeroSweepNode",
    "AeroSweepOutput",
    "ConstraintAnalysisNode",
    "DragPolarNode",
    "DynamicStabilityNode",
    "EnvelopeNode",
    "MassBuildupNode",
    "MissionNode",
    "MultirotorAllocationNode",
    "MultirotorEnduranceNode",
    "MultirotorForwardFlightNode",
    "MultirotorHoverNode",
    "PropulsionTableNode",
    "Simulation6DofNode",
    "SpanLoadNode",
    "SpanLoadOutput",
    "StaticStabilityNode",
    "WingBoxNode",
    "fixed_wing_template",
    "register",
]
