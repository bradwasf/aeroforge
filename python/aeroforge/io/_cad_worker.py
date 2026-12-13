"""Child process that reads a STEP/IGES file with OCP and tessellates it (Tier 2 reference geometry).

OpenCASCADE's STEP/IGES readers are large C++ parsers that can crash the process
(segmentation fault) on malformed input. Untrusted CAD files are therefore never parsed in the
calling process: :func:`aeroforge.io.reference.read_cad` runs this module as
``python -I -m aeroforge.io._cad_worker <fmt> <file> <out.npz> <max_vertices> <max_triangles>
[<site dir> ...]`` (the site directories of an activated ``cad`` component) with a timeout,
and turns a crash, a signal or a timeout into a clean import error.

Output: ``out.npz`` with ``vertices`` (metres, float64, welded) and ``triangles`` (int64), and
``out.npz.json`` with ``{"ok": true, "extra": {...}}`` or ``{"ok": false, "error": "..."}``.
"""

from __future__ import annotations

import json
import math
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import numpy as np


class CadReadError(Exception):
    """Clean failure reported to the parent process."""


class CadLimitError(CadReadError):
    """The tessellation exceeds a count limit (reported as ``LimitExceededError``)."""


BREP_EPS = 1e-12
"""Relative tolerance requested from OCP's adaptive Gauss integration (``BRepGProp`` with
``Eps``). OCP's default integration has a fixed order and is wrong on B-spline and boolean
faces (−22 % on a lofted NACA 0012 wing: GI-R2-E1). The adaptive values are reported as GProp
values with OCP's own error estimate, never as exact: OCP's estimate is not a bound. On exact
rational B-spline faces (a NURBS sphere, a GTransform ellipsoid) the adaptive integral
converges to a value off by 1e-9 (volume) and up to 1.5e-4 (area) while the estimate says
~1e-16 (GI-R3-E1). Measured against closed forms on planar, cylindrical, spherical, toroidal
and polynomial B-spline solids: ≤ 1.3e-12 (STEP), ≤ 1.8e-9 (IGES, 10 printed digits)."""


def _free_edges(shape: Any) -> tuple[int, float]:
    """(count, total length) of the free edges of ``shape``: non-degenerate edges used by an
    odd number of face sides (a seam counts twice), as ``BRep_Tool::IsClosed`` decides it."""
    from OCP.BRep import BRep_Tool
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    # cadquery-ocp has no TopTools_IndexedDataMapOfShapeListOfShape; hash() of an OCP shape
    # ignores orientation, so bucket edge uses by hash and match with IsSame.
    uses: dict[int, list[list[Any]]] = {}
    fexp = TopExp_Explorer(shape, TopAbs_FACE)
    while fexp.More():
        eexp = TopExp_Explorer(fexp.Current(), TopAbs_EDGE)
        while eexp.More():
            e = eexp.Current()
            bucket = uses.setdefault(hash(e), [])
            for item in bucket:
                if item[0].IsSame(e):
                    item[1] += 1
                    break
            else:
                bucket.append([e, 1])
            eexp.Next()
        fexp.Next()
    n, length = 0, 0.0
    for bucket in uses.values():
        for e, count in bucket:
            edge = TopoDS.Edge(e)
            if count % 2 == 0 or BRep_Tool.Degenerated_s(edge):
                continue
            g = GProp_GProps()
            BRepGProp.LinearProperties_s(edge, g)
            n, length = n + 1, length + float(g.Mass())
    return n, length


def _gprop(shape: Any, volume: bool, eps: float) -> tuple[float, float]:
    """(value, OCP's relative error estimate) of the adaptive volume or area integral."""
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps

    g = GProp_GProps()
    if volume:
        est = BRepGProp.VolumeProperties_s(shape, g, eps, False)
    else:
        est = BRepGProp.SurfaceProperties_s(shape, g, eps)
    return float(g.Mass()), float(est)


def brep_properties(shape: Any, has_free_edges: bool) -> dict[str, Any]:
    """Adaptive GProp volume and area of ``shape`` with OCP's relative error estimates.

    The volume is ``None`` when the sewn shape has free edges: OCP's volume integral returns a
    number for any set of faces (πr²h for a capless tube), so an open B-rep bounds no volume,
    however small its holes (GI-R3-E2)."""
    out: dict[str, Any] = {"brep_eps": BREP_EPS}
    for key, vol in (("brep_volume", True), ("brep_area", False)):
        if vol and has_free_edges:
            out[key] = out[key + "_error"] = None
            continue
        v, e = _gprop(shape, vol, BREP_EPS)
        out[key], out[key + "_error"] = v, (e if math.isfinite(e) else math.inf)
    return out


def _tess_volume(v: np.ndarray, t: np.ndarray) -> float | None:
    """Enclosed volume of the triangles if every edge is used exactly twice, else ``None``."""
    e = np.concatenate([t[:, [0, 1]], t[:, [1, 2]], t[:, [2, 0]]])
    e.sort(axis=1)
    _u, cnt = np.unique(e, axis=0, return_counts=True)
    if not np.all(cnt == 2):
        return None
    a, b, c = v[t[:, 0]], v[t[:, 1]], v[t[:, 2]]
    return float(np.einsum("ij,ij->i", a, np.cross(b, c)).sum() / 6.0)


@contextmanager
def _quiet_ocp() -> Iterator[None]:
    """Raise OCP's console printers to the failure level while reading (restored after)."""
    try:
        from OCP.Message import Message, Message_Gravity

        printers = Message.DefaultMessenger_s().Printers()
        saved = [(pr, pr.TraceLevel()) for pr in printers]
    except Exception:
        yield
        return
    for pr, _lvl in saved:
        pr.SetTraceLevel(Message_Gravity.Message_Fail)
    try:
        yield
    finally:
        for pr, lvl in saved:
            pr.SetTraceLevel(lvl)


def _cad_file_unit(reader: Any, fmt: str) -> str | None:
    """Length unit declared in the file (informative: OCP converts to metres itself)."""
    try:
        if fmt == "step":
            from OCP.OCP.collections import Sequence_TCollection_AsciiString as Seq

            lengths, angles, solid = Seq(), Seq(), Seq()
            reader.FileUnits(lengths, angles, solid)
            names = sorted({x.ToCString() for x in lengths})
            return ", ".join(names) or None
        gs = reader.IGESModel().GlobalSection()
        return gs.UnitName().ToCString() or None
    except Exception:
        return None


def _sewn(shape: Any, tol: float) -> Any:
    """Sew the faces of ``shape`` so that faces meeting along an edge share it. IGES stores
    trimmed surfaces with their own boundary curves, and STEP files may hold unsewn faces;
    BRepMesh only meshes a shared edge identically on both sides once it is a single edge,
    which is what makes the tessellation watertight (GI-V13). Falls back to ``shape``."""
    try:
        from OCP.BRepBuilderAPI import BRepBuilderAPI_Sewing

        sew = BRepBuilderAPI_Sewing(tol)
        sew.Add(shape)
        sew.Perform()
        out = sew.SewedShape()
        return shape if out is None or out.IsNull() else out
    except Exception:
        return shape


def tessellate(
    path: Path, fmt: str, max_vertices: int, max_triangles: int
) -> tuple[np.ndarray, np.ndarray, dict[str, Any]]:
    """Read ``path`` (``fmt`` ``step`` or ``iges``) and return welded vertices (m), triangles
    and B-rep properties. Raises :class:`CadReadError` on a clean failure."""
    from OCP.Bnd import Bnd_Box
    from OCP.BRep import BRep_Tool
    from OCP.BRepBndLib import BRepBndLib
    from OCP.BRepMesh import BRepMesh_IncrementalMesh
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.Interface import Interface_Static
    from OCP.TopAbs import TopAbs_FACE, TopAbs_REVERSED
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopLoc import TopLoc_Location
    from OCP.TopoDS import TopoDS

    if fmt == "step":
        from OCP.STEPControl import STEPControl_Reader as Reader
    else:
        from OCP.IGESControl import IGESControl_Reader as Reader
    with _quiet_ocp():
        # The first reader construction initialises the XSTEP statics (resetting
        # xstep.cascade.unit to MM), so the target unit is set after it and restored after.
        reader = Reader()
        saved_unit = Interface_Static.CVal_s("xstep.cascade.unit")
        Interface_Static.SetCVal_s("xstep.cascade.unit", "M")
        try:
            if hasattr(reader, "SetSystemLengthUnit"):
                reader.SetSystemLengthUnit(1000.0)  # metres, as a multiple of mm
            if reader.ReadFile(str(path)) != IFSelect_RetDone:
                raise CadReadError(f"OCP could not read the {fmt.upper()} file")
            unit = _cad_file_unit(reader, fmt)
            reader.TransferRoots()
            shape = reader.OneShape()
        finally:
            if saved_unit:
                Interface_Static.SetCVal_s("xstep.cascade.unit", saved_unit)
    if shape.IsNull():
        raise CadReadError("no shapes transferred")
    box = Bnd_Box()
    BRepBndLib.Add_s(shape, box)
    if box.IsVoid():
        raise CadReadError("empty shape")
    cmin, cmax = box.CornerMin(), box.CornerMax()
    diag = math.dist((cmin.X(), cmin.Y(), cmin.Z()), (cmax.X(), cmax.Y(), cmax.Z()))
    if not (diag > 0 and math.isfinite(diag)):
        raise CadReadError("empty or degenerate shape")
    lin = 1e-3 * diag
    # Edges within the shape's own tolerance are coincident by definition (IGES readers
    # give 1e-5 m edge tolerances); the sewing tolerance never exceeds the mesh deflection.
    try:
        from OCP.ShapeAnalysis import ShapeAnalysis_ShapeTolerance

        shape_tol = float(ShapeAnalysis_ShapeTolerance().Tolerance(shape, 1))
    except Exception:
        shape_tol = 0.0
    sew_tol = min(max(1e-6 * diag, 2.0 * shape_tol), lin)
    mshape = _sewn(shape, sew_tol)
    # B-rep properties come from the shape as read (adaptive integration); whether it bounds
    # a volume is judged on the sewn copy (IGES faces are not in shells until sewn).
    n_free, free_len = _free_edges(mshape)
    brep = brep_properties(shape, n_free > 0)
    BRepMesh_IncrementalMesh(mshape, lin, False, 0.35, True)
    vs: list[np.ndarray] = []
    ts: list[np.ndarray] = []
    nv = 0
    exp = TopExp_Explorer(mshape, TopAbs_FACE)
    while exp.More():
        face = TopoDS.Face(exp.Current())
        loc = TopLoc_Location()
        tri = BRep_Tool.Triangulation_s(face, loc)
        exp.Next()
        if tri is None:
            continue
        trsf = loc.Transformation()
        pts = np.array(
            [
                [*(lambda p: (p.X(), p.Y(), p.Z()))(tri.Node(i).Transformed(trsf))]
                for i in range(1, tri.NbNodes() + 1)
            ]
        )
        tt = (
            np.array(
                [tri.Triangle(i).Get() for i in range(1, tri.NbTriangles() + 1)], dtype=np.int64
            )
            - 1
        )
        if face.Orientation() == TopAbs_REVERSED:
            tt = tt[:, ::-1]
        vs.append(pts)
        ts.append(tt + nv)
        nv += len(pts)
        if nv > max_vertices or sum(len(t) for t in ts) > max_triangles:
            raise CadLimitError(
                f"the tessellation exceeds the limits ({max_vertices} vertices, {max_triangles} "
                "triangles); to import it, raise Largest mesh in Settings → Advanced → Imports "
                "(imports.max_vertices, imports.max_triangles)"
            )
    if not ts:
        raise CadReadError("tessellation produced no triangles")
    v = np.vstack(vs)
    t = np.vstack(ts)
    # weld coincident nodes on shared edges (to 1e-9 of the size)
    q = np.round(v / (1e-9 * diag)).astype(np.int64)
    _u, first, inv = np.unique(q, axis=0, return_index=True, return_inverse=True)
    v, t = v[first], inv.reshape(-1)[t]
    # A degenerate edge (a sphere or cone pole) carries several mesh nodes at one point; after
    # welding, the triangles between them have a repeated vertex. They have zero area and
    # their two remaining edges cancel, so dropping them keeps the surface closed.
    keep = (t[:, 0] != t[:, 1]) & (t[:, 1] != t[:, 2]) & (t[:, 0] != t[:, 2])
    n_collapsed = int((~keep).sum())
    t = t[keep]
    # Independent check of the B-rep volume: a watertight tessellation whose points lie within
    # the deflection δ of the surface encloses a volume within δ·A of it (first order). It
    # checks the volume only to δ·A, so it never makes the GProp values exact (GI-R3-E1).
    vt = _tess_volume(v, t)
    extra = {
        **brep,
        "brep_exact": False,  # GProp values are never claimed exact (GI-R3-E1/E3)
        "brep_free_edges": n_free,
        "brep_free_edge_length": free_len,
        "tessellation_volume": vt,
        "tessellation_deflection": lin,
        "collapsed_triangles": n_collapsed,
        "sewing_tolerance": sew_tol,
        "file_unit": unit,
    }
    return v, t, extra


def main(argv: list[str]) -> int:
    fmt, src, out, max_v, max_t = argv[0], Path(argv[1]), Path(argv[2]), int(argv[3]), int(argv[4])
    # Site directories of an activated ``cad`` component (the parent's
    # ``aeroforge.optional.active_site_dirs``): ``-I`` ignores PYTHONPATH, so the parent
    # passes them explicitly. Directories only; nothing is installed or downloaded here.
    if argv[5:]:
        import site

        for d in argv[5:]:
            site.addsitedir(d)
    meta = Path(str(out) + ".json")
    try:
        v, t, extra = tessellate(src, fmt, max_v, max_t)
    except CadReadError as e:
        limit = isinstance(e, CadLimitError)
        meta.write_text(json.dumps({"ok": False, "error": str(e), "limit": limit}))
        return 2
    except Exception as e:
        meta.write_text(json.dumps({"ok": False, "error": f"OCP failed ({type(e).__name__}: {e})"}))
        return 2
    np.savez(
        out,
        vertices=np.ascontiguousarray(v, dtype=np.float64),
        triangles=np.ascontiguousarray(t, dtype=np.int64),
    )
    meta.write_text(json.dumps({"ok": True, "extra": extra}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
