"""Analysis-graph node types for geometry, and the on-demand export operation.

* ``geometry.mesh`` — lofts the model's geometry and airfoils; produces the mesh and viewport
  payload hashes, counts, bounds, per-component topology, structured modelling assumptions
  (e.g. the rotor pitch axis) and the settings used. A valid model without lofted geometry
  gives ``status = "no_lofted_geometry"`` (bounds None) rather than an error.
* ``geometry.properties`` — needs ``mesh``; rebuilds the mesh with the upstream settings,
  checks the hash, and reports wetted areas, volumes and planform cross-checks, each area and
  volume with a numerical-error estimate (two-level Richardson extrapolation, D-015 §3a; see
  :mod:`aeroforge.geometry.properties`). With ``numerical_error = "off"`` the errors are
  reported as ``"unquantified"`` (None), never 0.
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
from typing import Annotated, Any, Literal

import numpy as np
from pydantic import BaseModel, ConfigDict, Field

from aeroforge.geometry.export import export_mesh, mesh_payload, payload_sha256
from aeroforge.geometry.loft import MeshSettings, build_geometry_mesh, build_mesh
from aeroforge.geometry.mesh import FRAME, UNITS, Mesh
from aeroforge.geometry.properties import (
    coarsened_settings,
    component_properties,
    invalid_shell_reason,
    planform_checks,
    refined_settings,
    richardson_errors,
)
from aeroforge.graph import AnalysisNode, NodeContext
from aeroforge.model import Aircraft, Airfoil, Geometry
from aeroforge.model.quantity import Q

__all__ = [
    "Assumption",
    "ExportRecord",
    "GeometryMeshNode",
    "GeometryPropertiesNode",
    "MeshOut",
    "PropertiesOut",
    "PropertiesSettings",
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


class Assumption(BaseModel):
    """A modelling assumption the geometry makes beyond the canonical model."""

    model_config = ConfigDict(extra="forbid")
    id: str
    parameter: str
    value: Annotated[float, Q("1")]
    """Dimensionless (e.g. a chord fraction)."""
    unit: Literal["1"]
    statement: str


class ComponentSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    kind: str
    parent: str | None
    representation: str
    n_triangles: _Count
    watertight: bool
    """Non-empty, edge-closed, manifold, consistently oriented (top-level components; child
    patches report the value of their parent shell)."""
    degenerate: bool = False
    """True if the model object has no lofted extent (e.g. a body with only zero-size
    stations); such components are empty and never watertight."""
    assumptions: list[Assumption] = Field(default_factory=list)


MeshStatus = Literal["ok", "no_lofted_geometry"]


class MeshOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: MeshStatus
    """``ok``, or ``no_lofted_geometry`` when no component produced loft triangles (empty
    geometry, only degenerate bodies, only rotor disks)."""
    mesh_sha256: str
    payload_sha256: str
    """SHA-256 of the canonical JSON viewport payload (:func:`mesh_payload`)."""
    frame: str = FRAME
    units: str = UNITS
    n_vertices: _Count
    n_triangles: _Count
    bounds_min: tuple[_Len, _Len, _Len] | None
    """None when the mesh has no vertices."""
    bounds_max: tuple[_Len, _Len, _Len] | None
    components: list[ComponentSummary]
    n_markers: _Count
    settings: MeshSettings


class GeometryMeshNode(AnalysisNode):
    """Loft the canonical geometry into a triangle mesh (hashes, counts, topology)."""

    type_id = "geometry.mesh"
    version = "6"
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
        out = mesh_summary(mesh, settings)
        if out.status == "no_lofted_geometry":
            ctx.warn(
                "no lofted geometry: the model defines no wing, non-degenerate body or bladed rotor"
            )
        return out


def mesh_summary(mesh: Mesh, settings: MeshSettings) -> MeshOut:
    """:class:`MeshOut` for an already built mesh."""
    water: dict[str, bool] = {}
    for c in mesh.top_level():
        water[c.name] = c.closed and mesh.topology(mesh.group(c.name)).watertight
    b = mesh.bounds()
    lofted = any(
        c.representation == "loft" and np.any(mesh.triangle_component == i)
        for i, c in enumerate(mesh.components)
    )
    return MeshOut(
        status="ok" if lofted else "no_lofted_geometry",
        mesh_sha256=mesh.sha256(),
        payload_sha256=payload_sha256(mesh_payload(mesh)),
        n_vertices=mesh.n_vertices,
        n_triangles=mesh.n_triangles,
        bounds_min=None if b is None else tuple(map(float, b[0])),  # type: ignore[arg-type]
        bounds_max=None if b is None else tuple(map(float, b[1])),  # type: ignore[arg-type]
        components=[
            ComponentSummary(
                name=c.name,
                kind=c.kind,
                parent=c.parent,
                representation=c.representation,
                n_triangles=int((mesh.triangle_component == i).sum()),
                watertight=water[c.parent or c.name],
                degenerate=bool(c.tags.get("degenerate", False)),
                assumptions=[Assumption(**a) for a in c.tags.get("assumptions", ())],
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
    """Divergence-theorem volume; None unless the shell is closed and watertight (exactly 0
    for degenerate components, which are never watertight)."""
    analytic_volume: Annotated[float, Q("m^3")] | None
    """``aeroforge.model.body_volume`` (bodies with one cross-section shape)."""
    watertight: bool
    """Closed shell (as built) with watertight edge topology; same as ``geometry.mesh``."""
    euler_characteristic: Annotated[int, Field(json_schema_extra={"unit": "1"})]
    numerical_error_method: str
    """``richardson`` (two-level, r = 2, p = 2) or ``unquantified: <reason>``."""
    wetted_area_numerical_error: Annotated[float, Q("m^2")] | None
    """Estimated magnitude of the discretisation + round-off error of ``wetted_area``;
    None = unquantified (never reported as 0)."""
    volume_numerical_error: Annotated[float, Q("m^3")] | None
    """Same for ``volume``; None when no volume is reported or it is unquantified."""
    wetted_area_richardson: Annotated[float, Q("m^2")] | None
    """Richardson-extrapolated wetted area (h → 0)."""
    volume_richardson: Annotated[float, Q("m^3")] | None
    """Richardson-extrapolated volume (h → 0)."""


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
    """Sum over lofted components; disks and invalid shells (``total_wetted_area_excluded``)
    excluded."""
    total_wetted_area_excluded: list[str]
    """Lofted components left out of ``total_wetted_area`` because their shell is invalid
    (a joint left untrimmed or a self-intersecting wing: the area counts overlaps)."""
    total_wetted_area_numerical_error: Annotated[float, Q("m^2")] | None
    """Sum of the component error magnitudes (triangle inequality); None if any lofted
    component is unquantified."""
    numerical_error_method: str
    """``richardson`` if every lofted component's estimate is, else ``unquantified: <first
    such component>: <its reason>`` (the result is as good as its weakest component)."""


class PropertiesSettings(BaseModel):
    """Settings of ``geometry.properties``."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    numerical_error: Literal["richardson", "off"] = "richardson"
    """``richardson``: two extra lofts, at doubled resolution (≈ 3–4× the base triangles)
    for the error estimate and at halved wing and blade resolution for the asymptotic-range
    check (measured cost in :mod:`aeroforge.geometry.properties`); ``off``: skip them and
    report errors as unquantified."""


class GeometryPropertiesNode(AnalysisNode):
    """Wetted areas, volumes and planform cross-checks of the lofted geometry."""

    type_id = "geometry.properties"
    version = "6"
    reads = _READS
    needs = ("mesh",)
    produces = PropertiesOut
    settings_model = PropertiesSettings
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
        opts = PropertiesSettings.model_validate(ctx.settings)
        if opts.numerical_error == "richardson":
            fine = build_geometry_mesh(geo, foils, refined_settings(up.settings))
            coarse_settings, unhalved = coarsened_settings(up.settings)
            coarse = build_geometry_mesh(geo, foils, coarse_settings)
            errs = {e.name: e for e in richardson_errors(mesh, comps, fine, coarse, unhalved)}
            method = "richardson"
        else:
            errs = {}
            method = "unquantified: numerical_error = off"
        for c in comps:
            if c.analytic_volume and c.volume is not None:  # skips None and degenerate 0
                rel = abs(c.volume - c.analytic_volume) / c.analytic_volume
                ctx.flag_domain(
                    f"{c.name}.volume_discretisation",
                    rel,
                    None,
                    0.05,
                    f"mesh volume differs from the analytic loft volume by {rel:.2%}; "
                    "increase body_segments",
                )
        closed = {c.name: c.closed for c in mesh.top_level()}
        invalid = {c.name: r for c in mesh.top_level() if (r := invalid_shell_reason(c))}
        for name, r in invalid.items():
            ctx.warn(
                f"{name}: invalid shell ({r}); its wetted area is excluded from "
                "total_wetted_area and it has no volume and no numerical error"
            )
        if opts.numerical_error == "richardson":
            # a finer (or coarser) level that is an invalid shell while the base mesh is valid
            # (verification R5-G2): the base row reports the base mesh, as geometry.mesh does,
            # and stays in the total; its estimate is already unquantified with the reason
            # (richardson_errors); say so here too, never silently
            for level, other in (("refined", fine), ("coarse", coarse)):
                for c in other.top_level():
                    if c.name in invalid or not (r := invalid_shell_reason(c)):
                        continue
                    why = (
                        "the true surface may not be a valid shell (resolution limit: a finer "
                        "base mesh may show the defect)"
                        if level == "refined"
                        else "the error estimate cannot be checked on that level"
                    )
                    ctx.warn(
                        f"{c.name}: the {level} mesh is an invalid shell ({r}), the base mesh is "
                        f"not; {why}. The base mesh's area and volume are reported, without a "
                        "numerical error"
                    )
        rows = []
        for c in comps:
            e = errs.get(c.name)
            rows.append(
                ComponentProps(
                    name=c.name,
                    kind=c.kind,
                    representation=c.representation,
                    wetted_area=c.wetted_area,
                    volume=c.volume,
                    analytic_volume=c.analytic_volume,
                    # same definition as the geometry.mesh row: a closed shell whose edge
                    # topology is watertight (an invalid wing is built open; R4-G3)
                    watertight=closed[c.name] and c.topology.watertight,
                    euler_characteristic=c.topology.euler_characteristic,
                    numerical_error_method=e.method if e else method,
                    wetted_area_numerical_error=e.wetted_area if e else None,
                    volume_numerical_error=e.volume if e else None,
                    wetted_area_richardson=e.wetted_area_richardson if e else None,
                    volume_richardson=e.volume_richardson if e else None,
                )
            )
        lofted = [r for r in rows if r.representation == "loft" and r.wetted_area > 0.0]
        area_errs = [r.wetted_area_numerical_error for r in lofted]
        if not lofted:
            total_err, method = None, "unquantified: no lofted geometry"
        elif any(a is None for a in area_errs):
            total_err = None
        else:
            total_err = sum(a for a in area_errs if a is not None)
        if lofted and method == "richardson":
            # the result is only as good as its weakest component (R4-G3)
            weak = next((r for r in lofted if r.numerical_error_method != "richardson"), None)
            if weak is not None:
                why = weak.numerical_error_method.removeprefix("unquantified: ")
                method = f"unquantified: {weak.name}: {why}"
        return PropertiesOut(
            mesh_sha256=up.mesh_sha256,
            components=rows,
            planforms=[PlanformProps(**p.__dict__) for p in planform_checks(mesh, geo)],
            total_wetted_area=sum(
                c.wetted_area for c in comps if c.representation == "loft" and c.name not in invalid
            ),
            total_wetted_area_excluded=sorted(invalid),
            total_wetted_area_numerical_error=total_err,
            numerical_error_method=method,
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
    allow_invalid: bool = False,
) -> ExportRecord:
    """Loft ``aircraft`` and write it to ``path`` (stl, obj, glb, json, or step via ``cad``).

    STEP: invalid shells are refused unless ``allow_invalid`` (:func:`cad.build_solids`)."""
    p = Path(path)
    f = (fmt or p.suffix.lstrip(".")).lower()
    settings = settings or MeshSettings()
    ac = aircraft if isinstance(aircraft, Aircraft) else Aircraft.model_validate(aircraft)
    if f in ("step", "stp"):
        from aeroforge.geometry import cad

        cad.write_step(ac, p, settings, allow_invalid=allow_invalid)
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
