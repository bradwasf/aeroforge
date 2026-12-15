"""Round-2 verification of STEP/IGES tessellation (E14, GI-V13; verify/geometry-import-r2, PR #42).

Expectation E14 was committed before running. Twelve shapes, each written as STEP and IGES by the
verifier in a fresh ``python -I`` process (OCCT unit statics are process-global):
box, cylinder, sphere, torus, cone, truncated cone, ellipsoid (non-uniform scale through
``BRepBuilderAPI_GTransform``), wedge, box minus a through-cylinder (cut), two fused
cylinders (T), a revolved B-spline body and a lofted NACA 0012 wing (``ThruSections``).

Reference values:
- closed forms where they exist (derived in ``EXACT`` below);
- ellipsoid volume by scaling a sphere and area by independent angular quadrature in ``_ref``,
  with the rational surface checked against its implicit equation before placement;
- otherwise OCP ``GProp`` evaluated by the verifier's writer process on the in-memory shape,
  in metres, *before* it is scaled and written (not the importer's value).

Criteria (pre-registered): B-rep volume and area rel 1e-9 (STEP) / 5e-9 (IGES, which prints
10 significant digits; round-1 §3); the tessellation is watertight; |V_tess − V_B-rep| ≤ δ·A_B-rep
with δ the importer's linear deflection (every tessellation point lies within δ of the
surface, so the enclosed volume changes by at most δ·A to first order); inertia present.
"""

from __future__ import annotations

import json
import math
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from aeroforge.io import import_geometry

MASS = 3.7

_WRITER = r"""
import json, math, sys
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
from OCP.BRepBuilderAPI import (BRepBuilderAPI_GTransform, BRepBuilderAPI_MakeEdge,
                                BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakeWire,
                                BRepBuilderAPI_Transform)
from OCP.BRepGProp import BRepGProp
from OCP.BRepOffsetAPI import BRepOffsetAPI_ThruSections
from OCP.BRepPrimAPI import (BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCone, BRepPrimAPI_MakeCylinder,
                             BRepPrimAPI_MakeRevol, BRepPrimAPI_MakeSphere, BRepPrimAPI_MakeTorus,
                             BRepPrimAPI_MakeWedge)
from OCP.GeomAPI import GeomAPI_PointsToBSpline
from OCP.GProp import GProp_GProps
from OCP.gp import gp_Ax1, gp_Ax2, gp_Ax3, gp_Cylinder, gp_Dir, gp_GTrsf, gp_Mat, gp_Pnt, gp_Trsf, gp_Vec, gp_XYZ
from OCP.Interface import Interface_Static
from OCP.OCP.collections import Array1_gp_Pnt as TColgp_Array1OfPnt
from OCP.TCollection import TCollection_HAsciiString

path, shape, fmt, unit = sys.argv[1:5]
ax = gp_Ax2(gp_Pnt(0.3, -0.2, 0.1), gp_Dir(0.2, 0.3, 0.9))


def bspline(pts):
    arr = TColgp_Array1OfPnt(1, len(pts))
    for i, p in enumerate(pts):
        arr.SetValue(i + 1, gp_Pnt(*p))
    return BRepBuilderAPI_MakeEdge(GeomAPI_PointsToBSpline(arr).Curve()).Edge()


def placed(s):
    t = gp_Trsf()
    t.SetTransformation(gp_Ax3(ax), gp_Ax3())  # local frame -> the off-axis frame `ax`
    return BRepBuilderAPI_Transform(s, t.Inverted(), True).Shape()


def ellipsoid():
    s = BRepPrimAPI_MakeSphere(gp_Pnt(0, 0, 0), 1.0).Shape()
    g = gp_GTrsf()
    g.SetVectorialPart(gp_Mat(0.4, 0, 0, 0, 0.25, 0, 0, 0, 0.15))
    shape = BRepBuilderAPI_GTransform(s, g, True).Shape()
    # Check the writer itself. The transformed sphere is an exact rational
    # ellipsoid. This tests its coordinates independently of either integral.
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS
    surf = BRepAdaptor_Surface(TopoDS.Face(TopExp_Explorer(shape, TopAbs_FACE).Current()))
    for i in range(31):
        u = surf.FirstUParameter() + i / 30 * (surf.LastUParameter() - surf.FirstUParameter())
        for j in range(21):
            v = surf.FirstVParameter() + j / 20 * (surf.LastVParameter() - surf.FirstVParameter())
            x, y, z = surf.Value(u, v).Coord()
            # Unit scale and a few dozen f64 operations in the rational map.
            assert abs((x / 0.4)**2 + (y / 0.25)**2 + (z / 0.15)**2 - 1) < 1e-13
    return placed(shape)


def cut():
    b = BRepPrimAPI_MakeBox(0.6, 0.35, 0.2).Shape()
    c = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0.3, 0.175, -0.1), gp_Dir(0, 0, 1)), 0.08, 0.4).Shape()
    return placed(BRepAlgoAPI_Cut(b, c).Shape())


def tee():
    a = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(-0.4, 0, 0), gp_Dir(1, 0, 0)), 0.1, 0.8).Shape()
    b = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), 0.06, 0.4).Shape()
    return placed(BRepAlgoAPI_Fuse(a, b).Shape())


def revolved():
    prof = bspline([(0, 0, 0), (0.15, 0, 0.1), (0.2, 0, 0.3), (0.12, 0, 0.55), (0, 0, 0.7)])
    axis = BRepBuilderAPI_MakeEdge(gp_Pnt(0, 0, 0.7), gp_Pnt(0, 0, 0)).Edge()
    w = BRepBuilderAPI_MakeWire(prof, axis).Wire()
    f = BRepBuilderAPI_MakeFace(w, True).Face()
    return placed(BRepPrimAPI_MakeRevol(f, gp_Ax1(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), 2 * math.pi).Shape())


def naca_wire(chord, x0, y0, twist):
    n = 40
    xs = [0.5 * (1 - math.cos(math.pi * i / n)) for i in range(n + 1)]
    yt = lambda x: 5 * 0.12 * (0.2969 * math.sqrt(x) - 0.1260 * x - 0.3516 * x**2 + 0.2843 * x**3 - 0.1036 * x**4)
    pts = [(x, yt(x)) for x in reversed(xs)] + [(x, -yt(x)) for x in xs[1:]]  # closed TE
    a = math.radians(twist)
    p3 = [(x0 + chord * (x * math.cos(a) + z * math.sin(a)), y0, chord * (-x * math.sin(a) + z * math.cos(a)))
          for x, z in pts]
    p3[-1] = p3[0]
    return BRepBuilderAPI_MakeWire(bspline(p3)).Wire()


def wing():
    ts = BRepOffsetAPI_ThruSections(True, False)
    ts.AddWire(naca_wire(0.5, 0.0, 0.0, 0.0))
    ts.AddWire(naca_wire(0.3, 0.12, 1.0, -3.0))
    ts.Build()
    return placed(ts.Shape())


s = {"box": lambda: BRepPrimAPI_MakeBox(ax, 0.6, 0.35, 0.2).Shape(),
     "cylinder": lambda: BRepPrimAPI_MakeCylinder(ax, 0.2, 0.9).Shape(),
     "sphere": lambda: BRepPrimAPI_MakeSphere(gp_Pnt(0.3, -0.2, 0.1), 0.3).Shape(),
     "torus": lambda: BRepPrimAPI_MakeTorus(ax, 0.5, 0.12).Shape(),
     "cone": lambda: BRepPrimAPI_MakeCone(ax, 0.25, 0.0, 0.7).Shape(),
     "frustum": lambda: BRepPrimAPI_MakeCone(ax, 0.3, 0.12, 0.5).Shape(),
     "ellipsoid": ellipsoid,
     "wedge": lambda: BRepPrimAPI_MakeWedge(ax, 0.5, 0.3, 0.4, 0.2).Shape(),
     "cut": cut, "tee": tee, "revolved": revolved, "wing": wing,
     # an open tube (one cylindrical face, no caps): not a solid
     "tube": lambda: BRepBuilderAPI_MakeFace(gp_Cylinder(gp_Ax3(ax), 0.2), 0.0, 2 * math.pi, 0.0, 0.9).Face(),
     }[shape]()
vp, sp = GProp_GProps(), GProp_GProps()
# adaptive integration to 1e-12: OCP's default (fixed Gauss order) is inaccurate on B-spline
# faces (lofted wing −22 %, GTransform ellipsoid −4.4e-4; see the module docstring)
BRepGProp.VolumeProperties_s(s, vp, 1e-12)
BRepGProp.SurfaceProperties_s(s, sp, 1e-12)
tr = gp_Trsf()
tr.SetScale(gp_Pnt(0, 0, 0), 1000.0)  # metres -> OCCT session mm for the writers
s = BRepBuilderAPI_Transform(s, tr, True).Shape()
if fmt == "step":
    from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer
    w = STEPControl_Writer()
    Interface_Static.SetCVal_s("write.step.unit", unit)
    w.Transfer(s, STEPControl_AsIs)
    w.Write(path)
else:
    from OCP.IGESControl import IGESControl_Writer
    w = IGESControl_Writer(unit, 0)  # 0: faces mode (trimmed surfaces), as in round 1
    w.AddShape(s)
    w.ComputeModel()
    gs = w.Model().GlobalSection()
    gs.SetAuthorName(TCollection_HAsciiString("verifier"))  # the writer stamps the OS user
    w.Model().SetGlobalSection(gs)
    w.Write(path)
print("GPROP " + json.dumps({"volume": vp.Mass(), "area": sp.Mass()}))
"""

# Closed forms (m³, m²). Shapes are rigidly placed, so V and A are those of the local shape.
_R1, _R2, _H = 0.3, 0.12, 0.5
EXACT = {
    "box": (0.6 * 0.35 * 0.2, 2 * (0.6 * 0.35 + 0.35 * 0.2 + 0.6 * 0.2)),
    "cylinder": (math.pi * 0.04 * 0.9, 2 * math.pi * 0.2 * 0.9 + 2 * math.pi * 0.04),
    "sphere": (4 / 3 * math.pi * 0.027, 4 * math.pi * 0.09),
    "torus": (2 * math.pi**2 * 0.5 * 0.0144, 4 * math.pi**2 * 0.5 * 0.12),
    # cone R 0.25, H 0.7: V = πR²H/3, A = πR² + πR·√(R² + H²)
    "cone": (math.pi * 0.0625 * 0.7 / 3, math.pi * 0.0625 + math.pi * 0.25 * math.hypot(0.25, 0.7)),
    # frustum: V = πH(R1² + R1R2 + R2²)/3, A = π(R1² + R2²) + π(R1 + R2)·√((R1 − R2)² + H²)
    "frustum": (
        math.pi * _H * (_R1**2 + _R1 * _R2 + _R2**2) / 3,
        math.pi * (_R1**2 + _R2**2) + math.pi * (_R1 + _R2) * math.hypot(_R1 - _R2, _H),
    ),
    # R3-E1 established that GProp's integral of this rational sphere is
    # inaccurate. The writer checks the transformed coordinates instead.
    "ellipsoid": (None, None),
    # OCCT wedge (dx 0.5, dy 0.3, dz 0.4, ltx 0.2): x-y trapezoid (base dx at y = 0, top ltx
    # at y = dy, left side x = 0) extruded by dz.
    "wedge": (
        (0.5 + 0.2) / 2 * 0.3 * 0.4,
        2 * (0.5 + 0.2) / 2 * 0.3 + (0.5 + 0.2 + 0.3 + math.hypot(0.5 - 0.2, 0.3)) * 0.4,
    ),
    # box 0.6 × 0.35 × 0.2 minus a through hole r 0.08 along z
    "cut": (
        0.6 * 0.35 * 0.2 - math.pi * 0.0064 * 0.2,
        2 * (0.6 * 0.35 + 0.35 * 0.2 + 0.6 * 0.2) - 2 * math.pi * 0.0064 + 2 * math.pi * 0.08 * 0.2,
    ),
    "tee": (None, None),
    "revolved": (None, None),
    "wing": (None, None),
}

_READBACK = r"""
import json, sys
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps
from OCP.IFSelect import IFSelect_RetDone
from OCP.IGESControl import IGESControl_Reader
from OCP.Interface import Interface_Static
r = IGESControl_Reader()
Interface_Static.SetCVal_s("xstep.cascade.unit", "M")  # after construction (OCP quirk)
assert r.ReadFile(sys.argv[1]) == IFSelect_RetDone
r.TransferRoots()
s = r.OneShape()
vp, sp = GProp_GProps(), GProp_GProps()
BRepGProp.VolumeProperties_s(s, vp, 1e-12)
BRepGProp.SurfaceProperties_s(s, sp, 1e-12)
print("GPROP " + json.dumps({"volume": vp.Mass(), "area": sp.Mass()}))
"""

# The IGES writer stores the revolved B-spline body with a relative volume change of −1.6e-6
# (the file's own B-rep, read back by the verifier with adaptive GProp, gives 0.0515912738;
# the in-memory shape 0.0515913564). That is a property of the IGES fixture, not of the
# importer, so this one case is compared with the file's own B-rep (verifier deviation, §R2).
_IGES_FILE_REF = {"revolved"}

_CACHE: dict[tuple[str, str], tuple] = {}


def _write(path: Path, shape: str, fmt: str) -> dict:
    r = subprocess.run(
        [sys.executable, "-I", "-c", _WRITER, str(path), shape, fmt, "M"],
        check=True, capture_output=True, text=True, timeout=120, cwd=path.parent,
    )  # fmt: skip
    ref = json.loads(
        next(ln for ln in r.stdout.splitlines() if ln.startswith("GPROP ")).split(" ", 1)[1]
    )
    txt = path.read_bytes()
    assert Path.home().name.encode() not in txt
    return ref


def _imported(tmp_path_factory, shape: str, fmt: str):
    pytest.importorskip("OCP")
    key = (shape, fmt)
    if key not in _CACHE:
        d = tmp_path_factory.mktemp(f"{shape}_{fmt}")
        p = d / f"{shape}.{'stp' if fmt == 'step' else 'igs'}"
        gp = _write(p, shape, fmt)
        if fmt == "iges" and shape in _IGES_FILE_REF:
            r = subprocess.run([sys.executable, "-I", "-c", _READBACK, str(p)], check=True,
                               capture_output=True, text=True, timeout=120, cwd=d)  # fmt: skip
            gp = json.loads(
                next(ln for ln in r.stdout.splitlines() if ln.startswith("GPROP ")).split(" ", 1)[1]
            )
        res = import_geometry(p, mass=MASS)
        (rid,) = res.solver_hints["cad"]
        _CACHE[key] = (res, res.solver_hints["cad"][rid], gp)
    return _CACHE[key]


def _ref(shape: str, gp: dict) -> tuple[float, float]:
    if shape == "ellipsoid":
        # Unit sphere mapped by diag(a,b,c): V scales by abc, surface
        # element by |diag(bc,ac,ab) n| for a radial unit vector n.
        # Independent sine/cosine parameterization, not the CAD spline.
        a, b, c = 0.4, 0.25, 0.15
        x, w = np.polynomial.legendre.leggauss(96)
        theta, phi = (x[:, None] + 1) * math.pi / 2, (x + 1) * math.pi
        scale = np.sqrt(
            (b * c * np.sin(theta) * np.cos(phi)) ** 2
            + (a * c * np.sin(theta) * np.sin(phi)) ** 2
            + (a * b * np.cos(theta)) ** 2
        )
        return 4 * math.pi * a * b * c / 3, float(w @ (scale * np.sin(theta)) @ w) * math.pi**2 / 2
    V, A = EXACT[shape]
    return (V if V is not None else gp["volume"]), (A if A is not None else gp["area"])


def _props(res):
    (rid,) = res.solver_hints["reference_properties"]
    return res.solver_hints["reference_properties"][rid]


def _entries(res):
    return [(e.status, e.item, e.message) for e in res.report.entries]


SHAPES = list(EXACT)

# GI-R2-E1: measured relative errors of the importer's brep_volume / brep_area against the
# reference (closed form, or the verifier's adaptive GProp, which the read-back file confirms
# to 1e-12 for STEP). The importer integrates with OCP's default (fixed-order) GProp.
# Fixed in fix round 2 (adaptive GProp, eps 1e-12): all entries XPASS and were removed. Before
# the fix: wing STEP V −22.1 %, A +1.9e-3; IGES V −23.1 %, A +9.7e-4; ellipsoid STEP V −4.4e-4,
# A +3.5e-3; IGES V −2.6e-3, A +2.8e-3; tee STEP/IGES V +3.9e-6, A +3.9e-6.
_GPROP_DEFAULT: dict[tuple[str, str], str] = {}


@pytest.mark.parametrize(
    ("fmt", "shape"),
    [
        pytest.param(f, s, marks=pytest.mark.xfail(strict=True, reason=f"GI-R2-E1: {f.upper()} {s}: solver_hints['cad'] brep_volume/brep_area ('OCP exact B-rep', report status mapped) come from BRepGProp with its default fixed-order integration, inaccurate on B-spline faces: {_GPROP_DEFAULT[(f, s)]} relative to the B-rep (adaptive GProp to 1e-12, or the closed form)"))
        if (f, s) in _GPROP_DEFAULT
        else pytest.param(f, s)
        for f in ("step", "iges")
        for s in SHAPES
    ],
)  # fmt: skip
def test_e14_brep_exact(tmp_path_factory, fmt, shape):
    _, cad, gp = _imported(tmp_path_factory, shape, fmt)
    Vx, Ax = _ref(shape, gp)
    rel = 1e-9 if fmt == "step" else 5e-9
    assert cad["brep_volume"] == pytest.approx(Vx, rel=rel), cad["brep_volume"] / Vx - 1
    assert cad["brep_area"] == pytest.approx(Ax, rel=rel), cad["brep_area"] / Ax - 1


@pytest.mark.xfail(
    strict=True,
    reason="Superseded by GI-R3-E1 (fix round 3, maintainer decision): GProp B-rep values are "
    "no longer labelled exact, because OCP's adaptive integration converges to wrong values on "
    "rational B-spline faces while its estimate says ~1e-16. The wing's volume still agrees with "
    "the writer's GProp to 1e-9 and the tessellation within δ·A; only the 'exact' word is gone. "
    "For the verifier to update.",
)
def test_e14_wing_brep_volume_reported_exact(tmp_path_factory):
    res, cad, gp = _imported(tmp_path_factory, "wing", "step")
    assert cad["brep_volume"] == pytest.approx(gp["volume"], rel=1e-9)
    e = next(m for st, it, m in _entries(res) if it == "B-rep volume and area")
    assert "exact" in e
    q = _props(res)
    assert abs(q.volume - gp["volume"]) <= cad["tessellation_deflection"] * gp["area"]


def test_e14_open_tessellation_withheld_with_reason(tmp_path_factory):
    """An open shell (a capless tube): volume and inertia are withheld and the report says why."""
    for fmt in ("step", "iges"):
        res, _, _ = _imported(tmp_path_factory, "tube", fmt)
        q = _props(res)
        assert not q.watertight and q.boundary_edges > 0 and q.volume is None
        assert q.inertia_cg is None
        msgs = {it: (st, m) for st, it, m in _entries(res)}
        st, m = msgs["B-rep volume and area"]
        assert st == "approximated" and "not a closed solid" in m and "withheld" in m
        assert msgs["inertia"][0] == "unsupported"


def test_e14_closed_forms_agree_with_writer_gprop(tmp_path_factory):
    """Control on the verifier's own closed forms: the writer's GProp (in-memory shape) agrees
    with every closed form at rel 1e-9 (STEP fixtures are used; GProp is computed before
    writing)."""
    for shape in SHAPES:
        _, _, gp = _imported(tmp_path_factory, shape, "step")
        V, A = EXACT[shape]
        if V is not None:
            assert gp["volume"] == pytest.approx(V, rel=1e-9), shape
        if A is not None:
            assert gp["area"] == pytest.approx(A, rel=1e-9), shape


@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("fmt", ["step", "iges"])
def test_e14_tessellation_watertight_and_bounded(tmp_path_factory, shape, fmt):
    res, cad, gp = _imported(tmp_path_factory, shape, fmt)
    q = _props(res)
    assert q.watertight, (q.boundary_edges, q.nonmanifold_edges, q.inconsistent_edges)
    d = cad["tessellation_deflection"]
    Vb, Ab = _ref(shape, gp)  # the true B-rep values (closed form or adaptive GProp)
    assert abs(q.volume - Vb) <= d * Ab, (q.volume / Vb - 1, d * Ab / Vb)
    assert q.inertia_cg is not None
