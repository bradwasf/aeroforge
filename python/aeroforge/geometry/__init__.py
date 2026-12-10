"""Geometry: airfoils, lofting of the canonical model, mesh properties and export.

See ``docs/modules/geometry.md``. Coordinates are metres in the structural frame
(x aft, y right, z up) unless a format states otherwise.
"""

from aeroforge.geometry.airfoil import (
    AirfoilError,
    AirfoilProperties,
    AirfoilSection,
    airfoil_properties,
    cosine_stations,
    naca,
    naca4,
    naca5,
    normalize_coordinates,
    parse_dat,
    read_dat,
    sample_coordinates,
    validate_coordinates,
)
from aeroforge.geometry.export import (
    GLTF_FROM_STRUCTURAL,
    export_mesh,
    glb_bytes,
    mesh_payload,
    obj_text,
    payload_sha256,
    stl_bytes,
)
from aeroforge.geometry.loft import MeshSettings, build_geometry_mesh, build_mesh
from aeroforge.geometry.mesh import Component, Marker, Mesh, Polyline, SectionSet, TopologyReport
from aeroforge.geometry.nodes import (
    GeometryMeshNode,
    GeometryPropertiesNode,
    export_geometry,
)
from aeroforge.geometry.properties import component_properties, planform_checks

__all__ = [
    "GLTF_FROM_STRUCTURAL",
    "AirfoilError",
    "AirfoilProperties",
    "AirfoilSection",
    "Component",
    "GeometryMeshNode",
    "GeometryPropertiesNode",
    "Marker",
    "Mesh",
    "MeshSettings",
    "Polyline",
    "SectionSet",
    "TopologyReport",
    "airfoil_properties",
    "build_geometry_mesh",
    "build_mesh",
    "component_properties",
    "cosine_stations",
    "export_geometry",
    "export_mesh",
    "glb_bytes",
    "mesh_payload",
    "naca",
    "naca4",
    "naca5",
    "normalize_coordinates",
    "obj_text",
    "parse_dat",
    "payload_sha256",
    "planform_checks",
    "read_dat",
    "sample_coordinates",
    "stl_bytes",
    "validate_coordinates",
]
