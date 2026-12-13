"""Optional B-rep lofting and STEP export through OCP (OpenCASCADE bindings).

Installed app: the on-demand component ``cad`` (``aeroforge components install cad``; project
decision 2026-12-11, not part of the base installer; :mod:`aeroforge.optional`).
Source checkout: the ``cad`` extra (``uv sync --extra cad``, package ``cadquery-ocp``,
Apache-2.0 bindings to OpenCASCADE Technology, LGPL-2.1 with exception; pulls ``vtk``,
BSD-3-Clause). Evaluation (2026-12-10): macOS arm64 wheels for CPython 3.11–3.14; installed
size ≈ 235 MB (OCP) + 590 MB (vtk, a hard dependency of the wheel). ``cadquery`` itself is not
needed and not used (it additionally pulls numba, casadi and trame).

Method: the same loft rings that build the triangle mesh (:class:`~aeroforge.geometry.mesh.SectionSet`)
are turned into section wires and joined with ``BRepOffsetAPI_ThruSections`` (ruled, i.e.
linear between consecutive rings, solid). At a trimmed wing joint the step face is the
exposed area D₁ △ D₂, as in the mesh (verification R5-G3): the panels on either side are
lofted as open shells, the planar faces bounded by the two crossings C₁ and C₂ are cut
against each other in the joint plane, and all faces are sewn into one solid
(:class:`CadStepFaceWarning` and the ruled strip if that fails). Airfoil rings become one interpolating B-spline
from the upper TE through the LE to the lower TE plus a straight TE-base edge (omitted when
the TE is closed); smooth body rings become periodic interpolating B-splines; rectangle
bodies use polygon wires; zero-size body rings become apex vertices. Rotor disks (flagged
representations) are not exported. The STEP file is written as AP214 in metres in the
structural frame.

When OCP is not importable, :func:`cad_available` activates an installed ``cad`` component
from the local store (never downloads); if there is none it is False and :func:`write_step`
raises :class:`CadUnavailableError`, a typed
:class:`~aeroforge.optional.ComponentRequiredError` that offers the installation.

Invalid shells (verification R5-G4): a wing the mesh reports as an invalid shell
(``self_intersecting`` or ``mitre_invalid``; :func:`~aeroforge.geometry.properties.invalid_shell_reason`)
is not exported by default: :func:`build_solids` and :func:`write_step` raise
:class:`InvalidShellError`. With ``allow_invalid=True`` they export it and emit an
:class:`InvalidShellExportWarning` naming each such shell and why it is invalid. OpenCASCADE
may call such a solid valid (``BRepCheck_Analyzer`` does not look for a surface that passes
through itself or two halves that overlap).
"""

from __future__ import annotations

import itertools
import warnings
from pathlib import Path
from typing import Any

import numpy as np

from aeroforge.geometry.loft import MeshSettings, build_mesh
from aeroforge.geometry.mesh import SectionSet
from aeroforge.model import Aircraft
from aeroforge.optional import ComponentRequiredError, ensure_available

__all__ = [
    "CadError",
    "CadStepFaceWarning",
    "CadUnavailableError",
    "InvalidShellError",
    "InvalidShellExportWarning",
    "build_solids",
    "cad_available",
    "write_step",
]


class CadError(RuntimeError):
    """B-rep construction failed."""


class InvalidShellError(CadError):
    """A lofted shell is invalid (self-intersecting or an invalid mitre): not exported unless
    ``allow_invalid=True``."""


class InvalidShellExportWarning(UserWarning):
    """An invalid shell was exported because ``allow_invalid=True`` was passed."""


class CadStepFaceWarning(UserWarning):
    """A wing's exposed step face could not be built in the B-rep; the ruled strip was used."""


class CadUnavailableError(CadError, ComponentRequiredError):
    """The optional ``cad`` component (OCP) is not installed: names the component and offers
    its installation (``install_command``, :meth:`offer`); nothing was downloaded."""

    def __init__(self, feature: str = "STEP export") -> None:
        ComponentRequiredError.__init__(self, "cad", feature)


def cad_available() -> bool:
    """True if the OCP bindings import, from the interpreter or from an installed ``cad``
    component (activated from the local store; never downloads). A broken native install
    counts as unavailable."""
    return ensure_available("cad")


def _require() -> None:
    if not cad_available():
        raise CadUnavailableError("STEP export")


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


_SEW_TOL = 1e-6  # m: the ThruSections tolerance; edges of one curve meet within round-off


def _stepped_solid(ss: SectionSet, tol: float) -> Any:
    """Solid of an airfoil shell with step faces (verification R5-G3): each run of rings
    between two joints is lofted (ruled) as an open shell; the two end rings get planar caps;
    at each joint the planar faces bounded by C₁ and C₂ are cut against each other in their
    plane (D₁ minus D₂ and D₂ minus D₁, the exposed area the mesh triangulates); everything is sewn
    into one closed shell. Raises :class:`CadError` unless the result is one shell without free
    edges and ``BRepCheck_Analyzer`` finds the solid valid."""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
    from OCP.BRepBuilderAPI import (
        BRepBuilderAPI_MakeFace,
        BRepBuilderAPI_MakeSolid,
        BRepBuilderAPI_Sewing,
    )
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.BRepOffsetAPI import BRepOffsetAPI_ThruSections
    from OCP.ShapeFix import ShapeFix_Solid
    from OCP.TopAbs import TopAbs_SHELL
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    def face(w: Any) -> Any:
        mf = BRepBuilderAPI_MakeFace(w, True)
        if not mf.IsDone():
            raise CadError("a planar section face could not be built")
        return mf.Face()

    wires = [_airfoil_wire(r, tol) for r in ss.rings]
    sew = BRepBuilderAPI_Sewing(_SEW_TOL)
    cuts = [0, *(j + 1 for j in ss.steps), len(ss.rings)]
    for a, b in itertools.pairwise(cuts):
        if b - a < 2:
            raise CadError("a run of fewer than two rings between step faces")
        gen = BRepOffsetAPI_ThruSections(False, True, 1e-6)
        gen.CheckCompatibility(False)
        for w in wires[a:b]:
            gen.AddWire(w)
        gen.Build()
        if not gen.IsDone():
            raise CadError("panel loft failed")
        sew.Add(gen.Shape())
    sew.Add(face(wires[0]))
    sew.Add(face(wires[-1]))
    for j in ss.steps:
        f1, f2 = face(wires[j]), face(wires[j + 1])
        for x, y in ((f1, f2), (f2, f1)):
            cut = BRepAlgoAPI_Cut(x, y)
            if not cut.IsDone():
                raise CadError(f"step face at rings {j}, {j + 1}: planar cut failed")
            sew.Add(cut.Shape())
    sew.Perform()
    shells = []
    ex = TopExp_Explorer(sew.SewedShape(), TopAbs_SHELL)
    while ex.More():
        shells.append(TopoDS.Shell(ex.Current()))
        ex.Next()
    if len(shells) != 1 or sew.NbFreeEdges():
        raise CadError(
            f"sewing gave {len(shells)} shells and {sew.NbFreeEdges()} free edges (expected one "
            "closed shell)"
        )
    ms = BRepBuilderAPI_MakeSolid(shells[0])
    if not ms.IsDone():
        raise CadError("solid construction failed")
    fix = ShapeFix_Solid(ms.Solid())
    fix.Perform()
    solid = fix.Solid()
    if not BRepCheck_Analyzer(solid).IsValid():
        raise CadError("the sewn solid is not valid (BRepCheck_Analyzer)")
    return solid


def _solid(ss: SectionSet, tol: float) -> Any:
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeVertex
    from OCP.BRepOffsetAPI import BRepOffsetAPI_ThruSections

    if ss.kind == "airfoil" and ss.steps:
        try:
            return _stepped_solid(ss, tol)
        except CadError as exc:
            warnings.warn(
                f"{ss.component}: the exposed step face(s) could not be built in the B-rep "
                f"({exc}); lofted as the ruled strip instead, so the STEP surface area exceeds "
                "the mesh's at those joints (the volume is the same)",
                CadStepFaceWarning,
                stacklevel=3,
            )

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
    aircraft: Aircraft | dict[str, Any],
    settings: MeshSettings | None = None,
    *,
    allow_invalid: bool = False,
) -> list[tuple[str, Any]]:
    """``[(component name, TopoDS_Shape)]`` for every lofted shell (disks excluded).

    Raises :class:`InvalidShellError` if a shell is invalid, unless ``allow_invalid`` (then an
    :class:`InvalidShellExportWarning` is emitted and the shell is exported).
    """
    _require()
    from aeroforge.geometry.properties import invalid_shell_reason

    mesh = build_mesh(aircraft, settings)
    bad = {c.name: r for c in mesh.top_level() if (r := invalid_shell_reason(c))}
    if bad:
        what = "; ".join(f"{n}: {r}" for n, r in sorted(bad.items()))
        if not allow_invalid:
            raise InvalidShellError(
                f"invalid shell(s) not exported: {what}. Pass allow_invalid=True to export "
                "them anyway"
            )
        warnings.warn(
            f"exporting invalid shell(s) (allow_invalid=True): {what}",
            InvalidShellExportWarning,
            stacklevel=2,
        )
    tol = 1e-9
    return [(ss.component, _solid(ss, tol)) for ss in mesh.sections]


def write_step(
    aircraft: Aircraft | dict[str, Any],
    path: str | Path,
    settings: MeshSettings | None = None,
    *,
    allow_invalid: bool = False,
) -> Path:
    """Write all lofted solids to a STEP AP214 file (metres, structural frame).

    Invalid shells: as :func:`build_solids` (raises :class:`InvalidShellError` unless
    ``allow_invalid``)."""
    _require()
    from OCP.BRep import BRep_Builder
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.Interface import Interface_Static
    from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer
    from OCP.TopoDS import TopoDS_Compound

    solids = build_solids(aircraft, settings, allow_invalid=allow_invalid)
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
