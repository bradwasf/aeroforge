"""Child process that reads a STEP/IGES file with OCP and tessellates it (D-043, Tier 2).

OpenCASCADE's STEP/IGES readers are large C++ parsers that can crash the process
(segmentation fault) on malformed input. Untrusted CAD files are therefore never parsed in the
calling process: :func:`aeroforge.io.reference.read_cad` runs this module as
``python -I -m aeroforge.io._cad_worker <fmt> <file> <out.npz> <max_vertices> <max_triangles>``
with a timeout, and turns a crash, a signal or a timeout into a clean import error.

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


BREP_EPS = 1e-12
"""Relative tolerance of OCP's adaptive Gauss integration (``BRepGProp`` with ``Eps``). OCP's
default integration has a fixed order and is wrong on B-spline and boolean faces (−22 % on a
lofted NACA 0012 wing: GI-R2-E1). Measured on 24 STEP/IGES solids (box … lofted wing,
tests/verify_geometry_import_r2_cad.py): 1e-12 agrees with the closed forms to ≤ 1.3e-12
(STEP) and ≤ 1.8e-9 (IGES, which prints 10 significant digits) in ≤ 17 ms, and with a re-run
at 1e-13 to ≤ 1e-15. Looser values (1e-6 … 1e-11) are erratic on IGES curved faces (up to
2.6e-5 off while OCP's own estimate says 1e-16), so OCP's estimate alone is not trusted."""

BREP_CHECK_EPS = 1e-13
"""Second integration tolerance: the change from :data:`BREP_EPS` is the convergence estimate."""

BREP_TOLERANCE = 1e-9
"""Relative error up to which the B-rep values are reported as exact."""

BREP_CLOSURE_LIMIT = 1e-6
"""Closure check of the B-rep volume. OCP's volume integral gives a value for any set of faces
(πr²h for a capless tube) and does not change when an open shell is moved or turned, so the
volume is recomputed face by face against two other references (a point at the box centre and
an oblique plane through it); on a closed surface all agree. Measured spread: ≤ 1.1e-8 on 26
closed STEP/IGES solids (integration noise of the per-face integrals); 5e-2 for a wing whose
0.25 %-chord trailing-edge gap is bridged by enlarged vertex tolerances; 0.8 for a tube."""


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


def _volume_about(shape: Any, ref: Any, eps: float) -> float:
    """Volume as the sum of per-face integrals referred to ``ref`` (a point or a plane)."""
    from OCP.BRepGProp import BRepGProp_Domain, BRepGProp_Face, BRepGProp_VinertGK
    from OCP.gp import gp_Pnt
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    total, origin = 0.0, gp_Pnt(0.0, 0.0, 0.0)
    exp = TopExp_Explorer(shape, TopAbs_FACE)
    while exp.More():
        face = TopoDS.Face(exp.Current())
        bf = BRepGProp_Face(face)
        if bf.NaturalRestriction():
            total += BRepGProp_VinertGK(bf, ref, origin, eps).Mass()
        else:
            total += BRepGProp_VinertGK(bf, BRepGProp_Domain(face), ref, origin, eps).Mass()
        exp.Next()
    return float(total)


def brep_properties(
    shape: Any, has_free_edges: bool, centre: tuple[float, float, float]
) -> dict[str, Any]:
    """Adaptive B-rep volume and area of ``shape``, each with a relative error estimate, and
    the volume's closure spread (see :data:`BREP_CLOSURE_LIMIT`).

    The integration error is max(OCP's estimate, the change from :data:`BREP_EPS` to
    :data:`BREP_CHECK_EPS`). A volume that fails the closure check carries the spread as its
    error, and is ``None`` if the sewn shape also has free edges (it bounds no volume); a
    pinhole that passes the check (an IGES pole gap) keeps its volume."""
    from OCP.gp import gp_Dir, gp_Pln, gp_Pnt

    out: dict[str, Any] = {"brep_eps": BREP_EPS, "brep_tolerance": BREP_TOLERANCE}
    integration = 0.0
    for key, vol in (("brep_volume", True), ("brep_area", False)):
        v1, e1 = _gprop(shape, vol, BREP_EPS)
        v2, _ = _gprop(shape, vol, BREP_CHECK_EPS)
        err = max(e1, abs(v2 - v1) / max(abs(v1), 1e-300))
        err = err if math.isfinite(err) else math.inf
        integration = max(integration, err)
        out[key], out[key + "_error"] = v1, err
    v, c = out["brep_volume"], gp_Pnt(*centre)
    refs = (c, gp_Pln(c, gp_Dir(0.267261241912, 0.534522483825, 0.801783725737)))  # (1,2,3)/√14
    closure = max(abs(_volume_about(shape, r, 1e-10) - v) for r in refs) / max(abs(v), 1e-300)
    closure = closure if math.isfinite(closure) else math.inf
    out["brep_integration_error"], out["brep_volume_closure"] = integration, closure
    if not closure <= BREP_CLOSURE_LIMIT:
        out["brep_volume_error"] = max(out["brep_volume_error"], closure)
        if has_free_edges:
            out["brep_volume"] = out["brep_volume_error"] = None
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
    centre = ((cmin.X() + cmax.X()) / 2, (cmin.Y() + cmax.Y()) / 2, (cmin.Z() + cmax.Z()) / 2)
    brep = brep_properties(shape, n_free > 0, centre)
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
            raise CadReadError(
                f"tessellation exceeds the limits ({max_vertices} vertices, {max_triangles} triangles)"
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
    # the deflection δ of the surface encloses a volume within δ·A of it (first order).
    # "exact" = every reported B-rep value is within BREP_TOLERANCE (relative) by its error
    # estimate and the volume passes the tessellation check; the reasons otherwise are listed.
    notes: list[str] = []
    vt = _tess_volume(v, t)
    bv, ba = brep["brep_volume"], brep["brep_area"]
    if bv is not None and vt is not None and abs(vt - bv) > lin * ba + 1e-12 * abs(bv):
        notes.append(
            f"the watertight tessellation encloses {vt:.9g} m³, more than δ·A = {lin * ba:.3g} m³ "
            "from the B-rep volume"
        )
    if bv is not None and brep["brep_volume_closure"] > BREP_CLOSURE_LIMIT:
        notes.append(
            "the B-rep is not closed: its volume referred to other points or planes differs by "
            f"{brep['brep_volume_closure']:.1e} relative (gaps bridged by the file's tolerances)"
        )
    if brep["brep_integration_error"] > BREP_TOLERANCE:
        notes.append(
            f"the adaptive integration error estimate {brep['brep_integration_error']:.1e} "
            f"exceeds {BREP_TOLERANCE:.0e}"
        )
    exact = not notes
    extra = {
        **brep,
        "brep_exact": exact,
        "brep_notes": notes,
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
    meta = Path(str(out) + ".json")
    try:
        v, t, extra = tessellate(src, fmt, max_v, max_t)
    except CadReadError as e:
        meta.write_text(json.dumps({"ok": False, "error": str(e)}))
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
