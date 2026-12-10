"""Optional B-rep lofting and STEP export through OCP (OpenCASCADE bindings).

Install with the ``cad`` extra (``uv sync --extra cad``, package ``cadquery-ocp``,
Apache-2.0 bindings to OpenCASCADE Technology, LGPL-2.1 with exception; pulls ``vtk``,
BSD-3-Clause). Evaluation (2026-12-10): macOS arm64 wheels for CPython 3.11–3.14; installed
size ≈ 235 MB (OCP) + 590 MB (vtk, a hard dependency of the wheel). ``cadquery`` itself is not
needed and not used (it additionally pulls numba, casadi and trame).

Method: the same loft rings that build the triangle mesh (:class:`~aeroforge.geometry.mesh.SectionSet`)
are turned into section wires and joined with ``BRepOffsetAPI_ThruSections`` (ruled, i.e.
linear between consecutive rings, solid). Airfoil rings become one interpolating B-spline
from the upper TE through the LE to the lower TE plus a straight TE-base edge (omitted when
the TE is closed); smooth body rings become periodic interpolating B-splines; rectangle
bodies use polygon wires; zero-size body rings become apex vertices. Rotor disks (flagged
representations) are not exported. The STEP file is written as AP214 in metres in the
structural frame.

When OCP is not installed, :func:`cad_available` is False and :func:`write_step` raises
:class:`CadUnavailableError`.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any

import numpy as np

from aeroforge.geometry.loft import MeshSettings, build_mesh
from aeroforge.geometry.mesh import SectionSet
from aeroforge.model import Aircraft

__all__ = ["CadError", "CadUnavailableError", "build_solids", "cad_available", "write_step"]


class CadError(RuntimeError):
    """B-rep construction failed."""


class CadUnavailableError(CadError):
    """The optional ``cad`` extra (OCP) is not installed."""


def cad_available() -> bool:
    """True if the OCP bindings import (a broken native install counts as unavailable)."""
    if importlib.util.find_spec("OCP") is None:
        return False
    try:
        import OCP.BRepOffsetAPI
        import OCP.STEPControl  # noqa: F401
    except ImportError:
        return False
    return True


def _require() -> None:
    if not cad_available():
        raise CadUnavailableError("STEP export needs the optional 'cad' extra: uv sync --extra cad")


def _pnt(p: np.ndarray) -> Any:
    from OCP.gp import gp_Pnt

    return gp_Pnt(float(p[0]), float(p[1]), float(p[2]))


def _interp(points: np.ndarray, periodic: bool) -> Any:
    from OCP.GeomAPI import GeomAPI_Interpolate

    try:  # OCP 8 (OCCT 8) moved the handle arrays to OCP.collections
        from OCP.collections import HArray1_gp_Pnt as HArr  # type: ignore[import-not-found]
    except ImportError:  # OCP 7.x
        from OCP.TColgp import TColgp_HArray1OfPnt as HArr  # type: ignore[import-not-found]

    arr = HArr(1, len(points))
    for i, p in enumerate(points, start=1):
        arr.SetValue(i, _pnt(p))
    it = GeomAPI_Interpolate(arr, periodic, 1e-9)
    it.Perform()
    if not it.IsDone():
        raise CadError("B-spline interpolation failed")
    return it.Curve()


def _airfoil_wire(ring: np.ndarray, tol: float) -> Any:
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeWire

    mw = BRepBuilderAPI_MakeWire()
    closed = float(np.linalg.norm(ring[0] - ring[-1])) <= tol
    pts = ring[:-1] if closed else ring
    if closed:
        curve = _interp(np.vstack([pts, pts[:1]]), False)
        mw.Add(BRepBuilderAPI_MakeEdge(curve).Edge())
    else:
        curve = _interp(pts, False)
        mw.Add(BRepBuilderAPI_MakeEdge(curve).Edge())
        mw.Add(BRepBuilderAPI_MakeEdge(_pnt(pts[-1]), _pnt(pts[0])).Edge())
    if not mw.IsDone():
        raise CadError("airfoil wire construction failed")
    return mw.Wire()


def _body_wire(ring: np.ndarray, smooth: bool) -> Any:
    from OCP.BRepBuilderAPI import (
        BRepBuilderAPI_MakeEdge,
        BRepBuilderAPI_MakePolygon,
        BRepBuilderAPI_MakeWire,
    )

    if smooth:
        curve = _interp(ring, True)
        return BRepBuilderAPI_MakeWire(BRepBuilderAPI_MakeEdge(curve).Edge()).Wire()
    poly = BRepBuilderAPI_MakePolygon()
    for p in ring:
        poly.Add(_pnt(p))
    poly.Close()
    return poly.Wire()


def _solid(ss: SectionSet, tol: float) -> Any:
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeVertex
    from OCP.BRepOffsetAPI import BRepOffsetAPI_ThruSections

    gen = BRepOffsetAPI_ThruSections(True, True, 1e-6)
    gen.CheckCompatibility(False)
    n = len(ss.rings)
    for i, ring in enumerate(ss.rings):
        extent = float(np.ptp(ring, axis=0).max())
        if ss.kind == "body" and extent <= tol:
            if 0 < i < n - 1:
                raise CadError(f"{ss.component}: interior zero-size station not supported")
            gen.AddVertex(BRepBuilderAPI_MakeVertex(_pnt(ring.mean(axis=0))).Vertex())
        elif ss.kind == "body":
            gen.AddWire(_body_wire(ring, ss.smooth))
        else:
            gen.AddWire(_airfoil_wire(ring, tol))
    gen.Build()
    if not gen.IsDone():
        raise CadError(f"{ss.component}: loft failed")
    return gen.Shape()


def build_solids(
    aircraft: Aircraft | dict[str, Any], settings: MeshSettings | None = None
) -> list[tuple[str, Any]]:
    """``[(component name, TopoDS_Shape)]`` for every lofted shell (disks excluded)."""
    _require()
    mesh = build_mesh(aircraft, settings)
    tol = 1e-9
    return [(ss.component, _solid(ss, tol)) for ss in mesh.sections]


def write_step(
    aircraft: Aircraft | dict[str, Any], path: str | Path, settings: MeshSettings | None = None
) -> Path:
    """Write all lofted solids to a STEP AP214 file (metres, structural frame)."""
    _require()
    from OCP.BRep import BRep_Builder
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.Interface import Interface_Static
    from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer
    from OCP.TopoDS import TopoDS_Compound

    solids = build_solids(aircraft, settings)
    comp = TopoDS_Compound()
    bb = BRep_Builder()
    bb.MakeCompound(comp)
    for _, s in solids:
        bb.Add(comp, s)
    w = STEPControl_Writer()
    Interface_Static.SetCVal_s("write.step.unit", "M")
    Interface_Static.SetCVal_s("write.step.schema", "AP214IS")
    if w.Transfer(comp, STEPControl_AsIs) != IFSelect_RetDone:
        raise CadError("STEP transfer failed")
    p = Path(path)
    if w.Write(str(p)) != IFSelect_RetDone:
        raise CadError(f"STEP write failed: {p}")
    return p
