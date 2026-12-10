"""Analysis-graph node types for geometry, and the on-demand export operation.

* ``geometry.mesh`` — lofts the model's geometry and airfoils; produces the mesh and viewport
  payload hashes, counts, bounds, per-component topology and the settings used.
* ``geometry.properties`` — needs ``mesh``; rebuilds the mesh with the upstream settings,
  checks the hash, and reports wetted areas, volumes and planform cross-checks.
* :func:`export_geometry` — on-demand (not cached in the graph) export to STL/OBJ/glTF/JSON
  or STEP (optional ``cad`` extra).

The mesh itself is not stored in the result store: it is regenerated deterministically from
the model and settings, and the stored hashes let a consumer verify it reproduced exactly.
Both nodes claim provenance ``analytical`` (deterministic geometry, no solver).
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field

from aeroforge.geometry.export import export_mesh, mesh_payload, payload_sha256
from aeroforge.geometry.loft import MeshSettings, build_geometry_mesh, build_mesh
from aeroforge.geometry.mesh import FRAME, UNITS, Mesh
from aeroforge.geometry.properties import component_properties, planform_checks
from aeroforge.graph import AnalysisNode, NodeContext
from aeroforge.model import Aircraft, Airfoil, Geometry
from aeroforge.model.quantity import Q

__all__ = [
    "ExportRecord",
    "GeometryMeshNode",
    "GeometryPropertiesNode",
    "MeshOut",
    "PropertiesOut",
    "export_geometry",
]

_Count = Annotated[int, Field(json_schema_extra={"unit": "1"})]
_Len = Annotated[float, Q("m")]

_READS = (
    "/geometry/wings",
    "/geometry/bodies",
    "/geometry/rotors",
    "/geometry/landing_gear",
    "/airfoils",
)


def _inputs(ctx: NodeContext) -> tuple[Geometry, dict[str, Airfoil]]:
    geo = Geometry.model_validate(
        {k: ctx.read(f"/geometry/{k}") for k in ("wings", "bodies", "rotors", "landing_gear")}
    )
    foils = {k: Airfoil.model_validate(v) for k, v in ctx.read("/airfoils").items()}
    return geo, foils


class ComponentSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    kind: str
    parent: str | None
    representation: str
    n_triangles: _Count
    watertight: bool
    """Edge-closed, manifold, consistently oriented (top-level components; child patches
    report the value of their parent shell)."""


class MeshOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mesh_sha256: str
    payload_sha256: str
    """SHA-256 of the canonical JSON viewport payload (:func:`mesh_payload`)."""
    frame: str = FRAME
    units: str = UNITS
    n_vertices: _Count
    n_triangles: _Count
    bounds_min: tuple[_Len, _Len, _Len]
    bounds_max: tuple[_Len, _Len, _Len]
    components: list[ComponentSummary]
    n_markers: _Count
    settings: MeshSettings


class GeometryMeshNode(AnalysisNode):
    """Loft the canonical geometry into a triangle mesh (hashes, counts, topology)."""

    type_id = "geometry.mesh"
    version = "1"
    reads = _READS
    produces = MeshOut
    settings_model = MeshSettings
    fidelity = "high"
    provenance = "analytical"

    def run(self, ctx: NodeContext) -> MeshOut:
        settings = MeshSettings.model_validate(ctx.settings)
        geo, foils = _inputs(ctx)
        mesh = build_geometry_mesh(geo, foils, settings)
        for w in mesh.warnings:
            ctx.warn(w)
        return mesh_summary(mesh, settings)


def mesh_summary(mesh: Mesh, settings: MeshSettings) -> MeshOut:
    """:class:`MeshOut` for an already built mesh."""
    water: dict[str, bool] = {}
    for c in mesh.top_level():
        water[c.name] = c.closed and mesh.topology(mesh.group(c.name)).watertight
    lo, hi = mesh.bounds()
    return MeshOut(
        mesh_sha256=mesh.sha256(),
        payload_sha256=payload_sha256(mesh_payload(mesh)),
        n_vertices=mesh.n_vertices,
        n_triangles=mesh.n_triangles,
        bounds_min=tuple(map(float, lo)),  # type: ignore[arg-type]
        bounds_max=tuple(map(float, hi)),  # type: ignore[arg-type]
        components=[
            ComponentSummary(
                name=c.name,
                kind=c.kind,
                parent=c.parent,
                representation=c.representation,
                n_triangles=int((mesh.triangle_component == i).sum()),
                watertight=water[c.parent or c.name],
            )
            for i, c in enumerate(mesh.components)
        ],
        n_markers=len(mesh.markers),
        settings=settings,
    )


class ComponentProps(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    kind: str
    representation: str
    wetted_area: Annotated[float, Q("m^2")]
    """Gross surface area of the component's own shell (junctions not removed)."""
    volume: Annotated[float, Q("m^3")] | None
    """Divergence-theorem volume; None unless the shell is closed and watertight."""
    analytic_volume: Annotated[float, Q("m^3")] | None
    """``aeroforge.model.body_volume`` (bodies with one cross-section shape)."""
    watertight: bool
    euler_characteristic: Annotated[int, Field(json_schema_extra={"unit": "1"})]


class PlanformProps(BaseModel):
    model_config = ConfigDict(extra="forbid")
    wing: str
    span: _Len
    area: Annotated[float, Q("m^2")]
    mac: _Len
    aspect_ratio: Annotated[float, Q("1")]
    span_mesh: _Len
    chord_surface_area: Annotated[float, Q("m^2")]


class PropertiesOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mesh_sha256: str
    components: list[ComponentProps]
    planforms: list[PlanformProps]
    total_wetted_area: Annotated[float, Q("m^2")]
    """Sum over closed (lofted) components; disks excluded."""


class GeometryPropertiesNode(AnalysisNode):
    """Wetted areas, volumes and planform cross-checks of the lofted geometry."""

    type_id = "geometry.properties"
    version = "1"
    reads = _READS
    needs = ("mesh",)
    produces = PropertiesOut
    fidelity = "high"
    provenance = "analytical"

    def run(self, ctx: NodeContext) -> PropertiesOut:
        up = ctx.input("mesh")
        assert isinstance(up, MeshOut)
        geo, foils = _inputs(ctx)
        mesh = build_geometry_mesh(geo, foils, up.settings)
        if mesh.sha256() != up.mesh_sha256:
            raise RuntimeError("rebuilt mesh does not match the upstream geometry.mesh hash")
        comps = component_properties(mesh, geo)
        for c in comps:
            if c.analytic_volume is not None and c.volume is not None:
                rel = abs(c.volume - c.analytic_volume) / c.analytic_volume
                ctx.flag_domain(
                    f"{c.name}.volume_discretisation",
                    rel,
                    None,
                    0.05,
                    f"mesh volume differs from the analytic loft volume by {rel:.2%}; "
                    "increase body_segments",
                )
        return PropertiesOut(
            mesh_sha256=up.mesh_sha256,
            components=[
                ComponentProps(
                    name=c.name,
                    kind=c.kind,
                    representation=c.representation,
                    wetted_area=c.wetted_area,
                    volume=c.volume,
                    analytic_volume=c.analytic_volume,
                    watertight=c.topology.watertight,
                    euler_characteristic=c.topology.euler_characteristic,
                )
                for c in comps
            ],
            planforms=[PlanformProps(**p.__dict__) for p in planform_checks(mesh, geo)],
            total_wetted_area=sum(c.wetted_area for c in comps if c.representation == "loft"),
        )


# ----------------------------------------------------------------------------------------
# on-demand export
# ----------------------------------------------------------------------------------------
@dataclass(frozen=True)
class ExportRecord:
    """What :func:`export_geometry` wrote (provenance ``analytical``)."""

    path: Path
    format: str
    mesh_sha256: str | None
    file_sha256: str
    size_bytes: int
    settings: dict[str, Any]
    provenance: str = "analytical"


def export_geometry(
    aircraft: Aircraft | dict[str, Any],
    path: str | Path,
    *,
    fmt: str | None = None,
    settings: MeshSettings | None = None,
) -> ExportRecord:
    """Loft ``aircraft`` and write it to ``path`` (stl, obj, glb, json, or step via ``cad``)."""
    p = Path(path)
    f = (fmt or p.suffix.lstrip(".")).lower()
    settings = settings or MeshSettings()
    ac = aircraft if isinstance(aircraft, Aircraft) else Aircraft.model_validate(aircraft)
    if f in ("step", "stp"):
        from aeroforge.geometry import cad

        cad.write_step(ac, p, settings)
        mesh_hash = None
    else:
        mesh = build_mesh(ac, settings)
        export_mesh(mesh, p, f)
        mesh_hash = mesh.sha256()
    data = p.read_bytes()
    return ExportRecord(
        p,
        f,
        mesh_hash,
        hashlib.sha256(data).hexdigest(),
        len(data),
        settings.model_dump(mode="json"),
    )
