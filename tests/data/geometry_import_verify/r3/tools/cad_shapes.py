"""Round-3 CAD fixture writer (verify/geometry-import-r3, R3-E1). Run in a fresh process:

    python -I cad_shapes.py <shape> <step|iges> <out-path> [extra args]

OCCT unit statics are process-global (aeroforge-ocp-quirks), so every file is written by its
own interpreter. Prints ``REF {json}`` with the verifier's own values of the in-memory shape
(metres): adaptive GProp at eps 1e-13 (volume, area) and, for the loft, the largest radial
deviation of sampled surface points from the intended profile r(z).
"""

from __future__ import annotations

import json
import math
import sys

from OCP.BRep import BRep_Builder
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepBuilderAPI import (
    BRepBuilderAPI_MakeEdge,
    BRepBuilderAPI_MakeFace,
    BRepBuilderAPI_MakePolygon,
    BRepBuilderAPI_MakeWire,
    BRepBuilderAPI_Sewing,
    BRepBuilderAPI_Transform,
)
from OCP.BRepFilletAPI import BRepFilletAPI_MakeFillet
from OCP.BRepGProp import BRepGProp
from OCP.BRepOffsetAPI import BRepOffsetAPI_ThruSections
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCone, BRepPrimAPI_MakeTorus
from OCP.GeomAbs import GeomAbs_BSplineSurface
from OCP.gp import gp_Ax2, gp_Ax3, gp_Circ, gp_Dir, gp_Pnt, gp_Trsf, gp_Vec
from OCP.GProp import GProp_GProps
from OCP.Interface import Interface_Static
from OCP.TCollection import TCollection_HAsciiString
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS, TopoDS_Compound

shape_name, fmt, path = sys.argv[1:4]
extra = sys.argv[4:]
AX = gp_Ax2(gp_Pnt(0.3, -0.2, 0.1), gp_Dir(0.2, 0.3, 0.9))
info: dict = {}


def placed(s, ax=AX):
    t = gp_Trsf()
    t.SetTransformation(gp_Ax3(ax), gp_Ax3())
    return BRepBuilderAPI_Transform(s, t.Inverted(), True).Shape()


def moved(s, d):
    t = gp_Trsf()
    t.SetTranslation(gp_Vec(*d))
    return BRepBuilderAPI_Transform(s, t, True).Shape()


def filleted_box(a=0.5, b=0.3, c=0.2, r=0.04):
    box = BRepPrimAPI_MakeBox(a, b, c).Shape()
    mf = BRepFilletAPI_MakeFillet(box)
    exp = TopExp_Explorer(box, TopAbs_EDGE)
    seen = []
    while exp.More():
        e = TopoDS.Edge(exp.Current())
        if not any(e.IsSame(s) for s in seen):
            seen.append(e)
            mf.Add(r, e)
        exp.Next()
    mf.Build()
    info["fillet_edges"] = len(seen)
    return placed(mf.Shape())


# B-spline "loft" through three circular sections: a rational B-spline surface, degree 2 in u
# (the exact NURBS circle, OCCT's own conversion) and degree 2 in v with the three section rows
# r = (R0, RC, R1) at z = (0, H/2, H) as Bezier poles. Homogeneous poles (r_j·Q_i, z_j)·w_i give
# S(u, v) = (r(v)·circle(u), z(v)) exactly, with z(v) = H·v and
# r(v) = R0(1−v)² + 2·RC·v(1−v) + R1·v²: a solid of revolution with a quadratic profile, so
# V = π∫r² dz and the lateral area 2π∫r·√(r'(v)² + H²) dv (Gauss–Legendre, a smooth 1-D integral).
R0, RC, R1, H = 0.20, 0.32, 0.08, 0.60


def r_of_v(v):
    return R0 * (1 - v) ** 2 + 2 * RC * v * (1 - v) + R1 * v * v


def loft_exact():
    import numpy as np

    rv = np.polynomial.Polynomial([R0, 2 * (RC - R0), R0 - 2 * RC + R1])  # r(v)
    V = math.pi * H * (rv * rv).integ()(1.0)
    x, wq = np.polynomial.legendre.leggauss(80)
    v = 0.5 * (x + 1)
    lat = 2 * math.pi * 0.5 * float(np.sum(wq * rv(v) * np.sqrt(rv.deriv()(v) ** 2 + H * H)))
    return V, lat + math.pi * (R0 * R0 + R1 * R1)


def loft():
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeSolid
    from OCP.Geom import Geom_BSplineSurface, Geom_Circle
    from OCP.GeomConvert import GeomConvert
    from OCP.OCP.collections import Array1_double, Array1_int, Array2_double, Array2_gp_Pnt
    from OCP.ShapeFix import ShapeFix_Solid

    circ = GeomConvert.CurveToBSplineCurve_s(
        Geom_Circle(gp_Ax2(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), 1.0)
    )
    nu = circ.NbPoles()
    poles, wts = Array2_gp_Pnt(1, nu, 1, 3), Array2_double(1, nu, 1, 3)
    for i in range(1, nu + 1):
        q = circ.Pole(i)
        for j, (r, z) in enumerate(((R0, 0.0), (RC, H / 2), (R1, H)), start=1):
            poles.SetValue(i, j, gp_Pnt(r * q.X(), r * q.Y(), z))
            wts.SetValue(i, j, circ.Weight(i))
    uk, um = Array1_double(1, circ.NbKnots()), Array1_int(1, circ.NbKnots())
    for k in range(1, circ.NbKnots() + 1):
        uk.SetValue(k, circ.Knot(k))
        um.SetValue(k, circ.Multiplicity(k))
    vk, vm = Array1_double(1, 2), Array1_int(1, 2)
    vk.SetValue(1, 0.0), vk.SetValue(2, 1.0), vm.SetValue(1, 3), vm.SetValue(2, 3)
    surf = Geom_BSplineSurface(
        poles, wts, uk, vk, um, vm, circ.Degree(), 2, circ.IsPeriodic(), False
    )
    side = BRepBuilderAPI_MakeFace(surf, 1e-9).Face()
    caps = []
    for r, z in ((R1, H), (R0, 0.0)):
        e = BRepBuilderAPI_MakeEdge(gp_Circ(gp_Ax2(gp_Pnt(0, 0, z), gp_Dir(0, 0, 1)), r)).Edge()
        caps.append(BRepBuilderAPI_MakeFace(BRepBuilderAPI_MakeWire(e).Wire(), True).Face())
    sh = sewn([side, *caps], 1e-7)
    ms = BRepBuilderAPI_MakeSolid(TopoDS.Shell(sh))
    fix = ShapeFix_Solid(ms.Solid())
    fix.Perform()
    s = fix.Solid()
    worst = 0.0
    ad = BRepAdaptor_Surface(side)
    info["loft_has_bspline"] = ad.GetType() == GeomAbs_BSplineSurface
    u0, u1, v0, v1 = (
        ad.FirstUParameter(),
        ad.LastUParameter(),
        ad.FirstVParameter(),
        ad.LastVParameter(),
    )
    for i in range(41):
        for j in range(41):
            p = ad.Value(u0 + (u1 - u0) * i / 40, v0 + (v1 - v0) * j / 40)
            vv = p.Z() / H
            worst = max(worst, abs(math.hypot(p.X(), p.Y()) - r_of_v(vv)))
    info["loft_profile_dev"] = worst
    info["exact_volume"], info["exact_area"] = loft_exact()
    return placed(s)


def box_faces(a, b, c):
    """The six faces of an a×b×c box at the origin (outward orientation from MakeBox)."""
    box = BRepPrimAPI_MakeBox(a, b, c).Shape()
    out = []
    exp = TopExp_Explorer(box, TopAbs_FACE)
    while exp.More():
        out.append(TopoDS.Face(exp.Current()))
        exp.Next()
    return out


def sewn(faces, tol=1e-7):
    sew = BRepBuilderAPI_Sewing(tol)
    for f in faces:
        sew.Add(f)
    sew.Perform()
    return sew.SewedShape()


def box_missing_face(a=0.5, b=0.3, c=0.2):
    fs = box_faces(a, b, c)
    top = [f for f in fs if abs(_fz(f) - c) < 1e-12]
    return sewn([f for f in fs if not any(f.IsSame(t) for t in top)])


def _fz(f):
    g = GProp_GProps()
    BRepGProp.SurfaceProperties_s(f, g)
    return g.CentreOfMass().Z()


def box_pinhole(eps, a=0.5, b=0.3, c=0.2):
    """Box whose top face has a square hole of side ``eps`` at (a/2, b/2): the tiny square
    piece of the split top face is omitted, so the shell has 4 free edges."""
    fs = box_faces(a, b, c)
    keep = [f for f in fs if abs(_fz(f) - c) > 1e-12]
    outer = BRepBuilderAPI_MakePolygon()
    for x, y in ((0, 0), (a, 0), (a, b), (0, b)):
        outer.Add(gp_Pnt(x, y, c))
    outer.Close()
    inner = BRepBuilderAPI_MakePolygon()
    h = eps / 2
    for x, y in (
        (a / 2 - h, b / 2 - h),
        (a / 2 - h, b / 2 + h),
        (a / 2 + h, b / 2 + h),
        (a / 2 + h, b / 2 - h),
    ):
        inner.Add(gp_Pnt(x, y, c))  # clockwise seen from +z: a hole
    inner.Close()
    mf = BRepBuilderAPI_MakeFace(outer.Wire(), True)
    mf.Add(inner.Wire())
    return sewn([*keep, mf.Face()])


def tube():
    from OCP.gp import gp_Cylinder

    return BRepBuilderAPI_MakeFace(gp_Cylinder(gp_Ax3(AX), 0.2), 0.0, 2 * math.pi, 0.0, 0.9).Face()


def wings(n_wings):
    """Compound of ``n_wings`` lofted 4-section NACA-like wings (B-spline faces), spaced in y."""
    from OCP.GeomAPI import GeomAPI_PointsToBSpline
    from OCP.OCP.collections import Array1_gp_Pnt

    def wire(chord, x0, y0):
        n = 30
        xs = [0.5 * (1 - math.cos(math.pi * i / n)) for i in range(n + 1)]

        def yt(x):
            c = (0.2969, -0.1260, -0.3516, 0.2843, -0.1036)
            return 0.6 * (c[0] * math.sqrt(x) + c[1] * x + c[2] * x**2 + c[3] * x**3 + c[4] * x**4)

        pts = [(x, yt(x)) for x in reversed(xs)] + [(x, -yt(x)) for x in xs[1:]]
        arr = Array1_gp_Pnt(1, len(pts))
        for i, (x, z) in enumerate(pts):
            arr.SetValue(i + 1, gp_Pnt(x0 + chord * x, y0, chord * z))
        arr.SetValue(len(pts), arr.Value(1))
        return BRepBuilderAPI_MakeWire(
            BRepBuilderAPI_MakeEdge(GeomAPI_PointsToBSpline(arr).Curve()).Edge()
        ).Wire()

    comp = TopoDS_Compound()
    bld = BRep_Builder()
    bld.MakeCompound(comp)
    for k in range(n_wings):
        y0 = 3.0 * k
        ts = BRepOffsetAPI_ThruSections(True, True)  # ruled: one B-spline face per panel side
        for j, (c, x0) in enumerate(((0.5, 0.0), (0.45, 0.03), (0.38, 0.07), (0.3, 0.12))):
            ts.AddWire(wire(c, x0, y0 + 0.7 * j))
        ts.Build()
        bld.Add(comp, ts.Shape())
    return comp


if shape_name == "torus":
    s = BRepPrimAPI_MakeTorus(AX, 0.3, 0.07).Shape()
elif shape_name == "cone":
    s = BRepPrimAPI_MakeCone(AX, 0.25, 0.0, 0.6).Shape()
elif shape_name == "frustum":
    s = BRepPrimAPI_MakeCone(AX, 0.2, 0.05, 0.45).Shape()
elif shape_name == "fbox":
    s = filleted_box()
elif shape_name == "loft":
    s = loft()
elif shape_name == "box_open":
    s = box_missing_face()
elif shape_name == "pinhole":
    s = box_pinhole(float(extra[0]))
elif shape_name == "tube":
    s = tube()
elif shape_name == "nsphere":
    # an exact rational B-spline sphere (r 0.3): BRepBuilderAPI_NurbsConvert of the analytic one
    from OCP.BRepBuilderAPI import BRepBuilderAPI_NurbsConvert
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeSphere

    s = placed(
        BRepBuilderAPI_NurbsConvert(
            BRepPrimAPI_MakeSphere(gp_Pnt(0, 0, 0), 0.3).Shape(), True
        ).Shape()
    )
elif shape_name == "ellipsoid":
    # GTransform (scale 0.4, 0.25, 0.15) of a unit sphere: OCCT converts the sphere to its exact
    # rational B-spline form, and an affine map of a NURBS is exact, so V = 4π·abc/3 exactly
    # (sampled implicit residual |(x/a)² + (y/b)² + (z/c)² − 1| ≤ 4.4e-16, scratch check)
    from OCP.BRepBuilderAPI import BRepBuilderAPI_GTransform
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeSphere
    from OCP.gp import gp_GTrsf, gp_Mat

    ea, eb, ec = (float(x) for x in extra[:3]) if extra else (0.4, 0.25, 0.15)
    gt = gp_GTrsf()
    gt.SetVectorialPart(gp_Mat(ea, 0, 0, 0, eb, 0, 0, 0, ec))
    s = placed(
        BRepBuilderAPI_GTransform(
            BRepPrimAPI_MakeSphere(gp_Pnt(0, 0, 0), 1.0).Shape(), gt, True
        ).Shape()
    )
elif shape_name == "bump":
    # K copies (0.1 m apart in z) of one dense B-spline face interpolating an N×N bumpy grid
    # (GeomAPI_PointsToBSplineSurface); an open sheet, used to time the B-rep step (R3-E1c)
    from OCP.GeomAPI import GeomAPI_PointsToBSplineSurface
    from OCP.OCP.collections import Array2_gp_Pnt

    n, k_copies = int(extra[0]), int(extra[1])
    grid = Array2_gp_Pnt(1, n, 1, n)
    for i in range(n):
        for j in range(n):
            x, y = i / (n - 1), j / (n - 1)
            grid.SetValue(i + 1, j + 1, gp_Pnt(x, y, 0.02 * math.sin(37 * x) * math.cos(41 * y)))
    srf = GeomAPI_PointsToBSplineSurface(grid).Surface()
    s = TopoDS_Compound()
    bb = BRep_Builder()
    bb.MakeCompound(s)
    for k in range(k_copies):
        s_k = moved(BRepBuilderAPI_MakeFace(srf, 1e-6).Face(), (0.0, 0.0, 0.1 * k))
        bb.Add(s, s_k)
elif shape_name == "wings":
    s = wings(int(extra[0]))
else:
    raise SystemExit(f"unknown shape {shape_name}")
if shape_name in ("box_open", "pinhole", "tube") and len(extra) > (
    1 if shape_name == "pinhole" else 0
):
    off = float(extra[-1])
    s = moved(s, (off, off, off))
nf = 0
exp = TopExp_Explorer(s, TopAbs_FACE)
while exp.More():
    nf += 1
    exp.Next()
info["faces"] = nf
if shape_name not in ("wings", "bump"):
    vp, sp = GProp_GProps(), GProp_GProps()
    BRepGProp.VolumeProperties_s(s, vp, 1e-13, False)
    BRepGProp.SurfaceProperties_s(s, sp, 1e-13)
    info["volume"], info["area"] = vp.Mass(), sp.Mass()
tr = gp_Trsf()
tr.SetScale(gp_Pnt(0, 0, 0), 1000.0)  # metres -> OCCT session mm for the writers
s = BRepBuilderAPI_Transform(s, tr, True).Shape()
if fmt == "step":
    from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer

    w = STEPControl_Writer()
    Interface_Static.SetCVal_s("write.step.unit", "M")
    w.Transfer(s, STEPControl_AsIs)
    w.Write(path)
else:
    from OCP.IGESControl import IGESControl_Writer

    w = IGESControl_Writer("M", 0)
    w.AddShape(s)
    w.ComputeModel()
    gs = w.Model().GlobalSection()
    gs.SetAuthorName(TCollection_HAsciiString("verifier"))  # the writer stamps the OS user
    w.Model().SetGlobalSection(gs)
    w.Write(path)
print("REF " + json.dumps(info))
