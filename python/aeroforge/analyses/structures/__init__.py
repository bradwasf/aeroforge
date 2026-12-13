"""Preliminary structures: thin-walled wing-box sections, cantilever beam loads and
deflections, and wing-box sizing (``docs/modules/structures.md``)."""

from aeroforge.analyses.structures.beam import (
    BeamInputError,
    BeamResult,
    ElementStiffness,
    PointLoad,
    solve_cantilever,
)
from aeroforge.analyses.structures.materials import (
    HANDBOOK_MATERIALS,
    MATERIAL_KEY_ALIASES,
    TYPICAL_MATERIALS,
    handbook_material,
    typical_material,
)
from aeroforge.analyses.structures.section import CellSection, ShearFlow
from aeroforge.analyses.structures.wingbox import (
    BoxGeometry,
    DistributedMass,
    LoadCase,
    MaterialAllowables,
    PointMass,
    SpanLoadShape,
    WingBoxInputError,
    WingBoxResult,
    box_geometry_from_model,
    size_wing_box,
)

__all__ = [
    "HANDBOOK_MATERIALS",
    "MATERIAL_KEY_ALIASES",
    "TYPICAL_MATERIALS",
    "BeamInputError",
    "BeamResult",
    "BoxGeometry",
    "CellSection",
    "DistributedMass",
    "ElementStiffness",
    "LoadCase",
    "MaterialAllowables",
    "PointLoad",
    "PointMass",
    "ShearFlow",
    "SpanLoadShape",
    "WingBoxInputError",
    "WingBoxResult",
    "box_geometry_from_model",
    "handbook_material",
    "size_wing_box",
    "solve_cantilever",
    "typical_material",
]
