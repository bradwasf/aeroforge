"""Round-3 verification of the adaptive B-rep integration (R3-E1a–d; verify/geometry-import-r3,
PR #42 fix round 2, GI-R2-E1).

Expectations and criteria were committed before running. Every solid is written by the verifier in a fresh
``python -I`` process (``r3/tools/cad_shapes.py``; OCCT unit statics are process-global), in
metres, placed off-axis, as STEP and IGES.

Truth (never the importer's own integrator):
- closed forms, derived below: torus, cone, frustum, a box with all 12 edges filleted, a
  rational B-spline surface of revolution with a quadratic profile (the "loft"), an exact NURBS
  sphere and GTransform ellipsoids (an affine image of OCCT's exact rational sphere is an exact
  rational ellipsoid, so V = 4π·abc/3; the area is Legendre's elliptic-integral formula,
  cross-checked here by a 2-D Gauss–Legendre quadrature of the parametric surface);
- the volume of the closed box for the "pinhole" boxes (an open shell bounds no volume).

Criteria (pre-registered): volume and area against the closed forms, STEP rel 1e-9 and IGES
5e-9; ``brep_exact`` implies the values are within 1e-9; no volume and never "exact" for a
B-rep that has free edges after sewing; malformed STEP gives a typed error or a result, and
never crashes the parent.
"""

from __future__ import annotations

import json
import math
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("OCP")

from aeroforge.io import import_geometry
from aeroforge.io.safety import GeometryImportError, Limits

TOOLS = Path(__file__).resolve().parent / "data" / "geometry_import_verify" / "r3" / "tools"
SHAPES_PY = TOOLS / "cad_shapes.py"


# ----------------------------------------------------------------------------- closed forms
def _ellipsoid_area(a: float, b: float, c: float) -> float:
    """Legendre: S = 2πc² + 2πab/sin φ·(E(φ, k)·sin²φ + F(φ, k)·cos²φ), a ≥ b ≥ c,
    cos φ = c/a, k² = a²(b² − c²)/(b²(a² − c²)) (scipy uses the parameter m = k²)."""
    from scipy.special import ellipeinc, ellipkinc

    phi = math.acos(c / a)
    m = a * a * (b * b - c * c) / (b * b * (a * a - c * c))
    return 2 * math.pi * c * c + 2 * math.pi * a * b / math.sin(phi) * (
        float(ellipeinc(phi, m)) * math.sin(phi) ** 2
        + float(ellipkinc(phi, m)) * math.cos(phi) ** 2
    )


def _ellipsoid_area_quadrature(a: float, b: float, c: float, n: int = 400) -> float:
    """∫∫|r_θ × r_φ| dθ dφ with Gauss–Legendre in θ ∈ (0, π) and φ ∈ (0, 2π) (smooth
    integrand: spectral convergence; an independent check of the elliptic formula)."""
    x, w = np.polynomial.legendre.leggauss(n)
    th, wt = (x + 1) * math.pi / 2, w * math.pi / 2
    ph, wp = (x + 1) * math.pi, w * math.pi
    t, p = np.meshgrid(th, ph, indexing="ij")
    ru = np.stack([a * np.cos(t) * np.cos(p), b * np.cos(t) * np.sin(p), -c * np.sin(t)])
    rv = np.stack([-a * np.sin(t) * np.sin(p), b * np.sin(t) * np.cos(p), 0 * t])
    return float(
        (np.linalg.norm(np.cross(ru, rv, axis=0), axis=0) * wt[:, None] * wp[None, :]).sum()
    )


def _filleted_box(a=0.5, b=0.3, c=0.2, r=0.04):
    """Box a×b×c, all 12 edges filleted with radius r: the inner box, 6 face slabs of
    thickness r, 12 quarter cylinders (3 full cylinders of lengths a', b', c') and 8 sphere
    octants (one sphere). Area: the 6 flat faces, the cylinder mantles and the sphere."""
    a_, b_, c_ = a - 2 * r, b - 2 * r, c - 2 * r
    pairs = a_ * b_ + b_ * c_ + a_ * c_
    edges = a_ + b_ + c_
    V = a_ * b_ * c_ + 2 * r * pairs + math.pi * r * r * edges + 4 / 3 * math.pi * r**3
    A = 2 * pairs + 2 * math.pi * r * edges + 4 * math.pi * r * r
    return V, A


# loft: r(v) = R0(1−v)² + 2·RC·v(1−v) + R1·v², z = H·v (cad_shapes.py, "loft")
_R0, _RC, _R1, _H = 0.20, 0.32, 0.08, 0.60


def _loft():
    rv = np.polynomial.Polynomial([_R0, 2 * (_RC - _R0), _R0 - 2 * _RC + _R1])
    V = math.pi * _H * (rv * rv).integ()(1.0)
    x, w = np.polynomial.legendre.leggauss(80)
    v = 0.5 * (x + 1)
    lateral = math.pi * float(np.sum(w * rv(v) * np.sqrt(rv.deriv()(v) ** 2 + _H * _H)))
    return V, lateral + math.pi * (_R0**2 + _R1**2)


ELL = {"ellipsoid": (0.4, 0.25, 0.15), "ellipsoid_long": (5.0, 0.6, 0.5)}
EXACT = {
    "torus": (2 * math.pi**2 * 0.3 * 0.07**2, 4 * math.pi**2 * 0.3 * 0.07),
    "cone": (
        math.pi * 0.25**2 * 0.6 / 3,
        math.pi * 0.25**2 + math.pi * 0.25 * math.hypot(0.25, 0.6),
    ),
    "frustum": (
        math.pi * 0.45 * (0.2**2 + 0.2 * 0.05 + 0.05**2) / 3,
        math.pi * (0.2**2 + 0.05**2) + math.pi * 0.25 * math.hypot(0.15, 0.45),
    ),
    "fbox": _filleted_box(),
    "loft": _loft(),
    "nsphere": (4 / 3 * math.pi * 0.3**3, 4 * math.pi * 0.3**2),
    **{k: (4 / 3 * math.pi * a * b * c, _ellipsoid_area(a, b, c)) for k, (a, b, c) in ELL.items()},
}


# ----------------------------------------------------------------------------- fixtures
_CACHE: dict[tuple, dict] = {}


def _write(path: Path, shape: str, fmt: str, *args: str) -> dict:
    tool = "ellipsoid" if shape in ELL else shape
    extra = [str(x) for x in ELL[shape]] if shape in ELL else list(args)
    r = subprocess.run(
        [sys.executable, "-I", str(SHAPES_PY), tool, fmt, str(path), *extra],
        check=True, capture_output=True, text=True, timeout=300, cwd=path.parent,
    )  # fmt: skip
    info = json.loads(
        next(ln for ln in r.stdout.splitlines() if ln.startswith("REF ")).split(" ", 1)[1]
    )
    assert Path.home().name.encode() not in path.read_bytes()
    return info


def _imported(tmp_path_factory, shape: str, fmt: str, *args: str, limits: Limits | None = None):
    key = (shape, fmt, args)
    if key not in _CACHE:
        d = tmp_path_factory.mktemp(f"{shape}_{fmt}")
        p = d / f"{shape}.{'stp' if fmt == 'step' else 'igs'}"
        info = _write(p, shape, fmt, *args)
        res = import_geometry(p, mass=2.0, limits=limits)
        (rid,) = res.solver_hints["cad"]
        _CACHE[key] = {"res": res, "cad": res.solver_hints["cad"][rid], "info": info, "path": p}
    return _CACHE[key]


def _entry(res) -> tuple[str, str]:
    return next(
        (e.status, e.message) for e in res.report.entries if e.item == "B-rep volume and area"
    )


# ----------------------------------------------------------------------------- controls
def test_r3_controls_closed_forms():
    """The verifier's own closed forms: the elliptic area formula against a 2-D quadrature
    (1e-12), and the loft fixture is an exact quadratic profile on a B-spline surface."""
    for a, b, c in ELL.values():
        assert _ellipsoid_area(a, b, c) == pytest.approx(
            _ellipsoid_area_quadrature(a, b, c), rel=1e-12
        )
    # sphere limit of the elliptic formula
    assert _ellipsoid_area(0.3, 0.3 - 1e-9, 0.3 - 2e-9) == pytest.approx(
        4 * math.pi * 0.09, rel=1e-8
    )


def test_r3_controls_loft_fixture_is_exact(tmp_path_factory):
    info = _imported(tmp_path_factory, "loft", "step")["info"]
    assert info["loft_has_bspline"] and info["loft_profile_dev"] <= 1e-12, info
    assert info["exact_volume"] == pytest.approx(EXACT["loft"][0], rel=1e-14)
    assert info["exact_area"] == pytest.approx(EXACT["loft"][1], rel=1e-14)


def test_r3_controls_fillet_closed_form(tmp_path_factory):
    """The filleted box has only planar, cylindrical and spherical faces (analytic GProp is
    reliable there): the writer's in-memory GProp equals the closed form to 1e-12."""
    info = _imported(tmp_path_factory, "fbox", "step")["info"]
    assert info["fillet_edges"] == 12
    V, A = EXACT["fbox"]
    assert info["volume"] == pytest.approx(V, rel=1e-12) and info["area"] == pytest.approx(
        A, rel=1e-12
    )


# ----------------------------------------------------------------------------- R3-E1a
# GI-R3-E1 originally missed five cases on rational B-spline faces.
@pytest.mark.parametrize("fmt", ["step", "iges"])
@pytest.mark.parametrize("shape", list(EXACT))
def test_r3_e1a_brep_against_closed_form(tmp_path_factory, fmt, shape):
    cad = _imported(tmp_path_factory, shape, fmt)["cad"]
    V, A = EXACT[shape]
    rel = 1e-9 if fmt == "step" else 5e-9
    assert cad["brep_volume"] == pytest.approx(V, rel=rel), cad["brep_volume"] / V - 1
    assert cad["brep_area"] == pytest.approx(A, rel=rel), cad["brep_area"] / A - 1
    print(fmt, shape, cad["brep_method"], cad["brep_volume"] / V - 1, cad["brep_area"] / A - 1)
    if shape in ELL or (shape == "nsphere" and fmt == "step"):
        assert cad["brep_method"] == "knot_gauss"
        assert max(cad["brep_volume_error"], cad["brep_area_error"]) <= cad["brep_eps"]
        text = _entry(_imported(tmp_path_factory, shape, fmt)["res"])[1]
        assert "Gauss–Legendre" in text and "OCP estimate" not in text


@pytest.mark.parametrize("shape", list(EXACT))  # GI-R3-E1 fixed: never labelled exact
def test_r3_e1a_exact_label_implies_1e9(tmp_path_factory, shape):
    """STEP stores 17 digits, so the closed form is the file's own B-rep: 'exact to 1e-09'
    must hold against it. (IGES: see the closed-form test; verifier deviation V-R3-E1.)"""
    r = _imported(tmp_path_factory, shape, "step")
    cad = r["cad"]
    V, A = EXACT[shape]
    if cad["brep_exact"]:
        assert "exact to 1e-09" in _entry(r["res"])[1]
        assert abs(cad["brep_volume"] / V - 1) <= 1e-9, cad["brep_volume"] / V - 1
        assert abs(cad["brep_area"] / A - 1) <= 1e-9, cad["brep_area"] / A - 1


@pytest.mark.parametrize("fmt", ["step", "iges"])
@pytest.mark.parametrize("shape", list(EXACT))
def test_r3_e1a_tessellation_within_chord_sag(tmp_path_factory, fmt, shape):
    """The tessellation is watertight and its volume within δ·A of the true volume."""
    r = _imported(tmp_path_factory, shape, fmt)
    (pid,) = r["res"].solver_hints["reference_properties"]
    q = r["res"].solver_hints["reference_properties"][pid]
    V, A = EXACT[shape]
    assert q.watertight and q.volume is not None
    assert abs(q.volume - V) <= r["cad"]["tessellation_deflection"] * A


# ----------------------------------------------------------------------------- R3-E1b
# (shape, args) of open B-reps: free edges remain after sewing.
OPEN = {
    "box_open": ("box_open",),
    "tube": ("tube",),
    "tube_far": ("tube", "100"),
    "pinhole_2e-3": ("pinhole", "2e-3"),
    "pinhole_2e-4": ("pinhole", "2e-4"),
    "pinhole_1e-4": ("pinhole", "1e-4"),
    "pinhole_3e-5": ("pinhole", "3e-5"),
    "pinhole_2e-4_far": ("pinhole", "2e-4", "100"),
}
# Measured on 290c43c: brep_volume and its "exact" label for the boxes whose top face has a
# square hole of side s at the box centre (closed box 0.5 × 0.3 × 0.2 = 0.03 m³).
_PINHOLE_VOLUME = {
    "pinhole_2e-4": "0.0299999989 m³ (−3.8e-8 relative), closure spread 5.3e-7",
    "pinhole_1e-4": "0.0299999997 m³ (−9.5e-9), closure spread 1.3e-7",
    "pinhole_3e-5": "0.03 m³ (−8.6e-10), closure spread 1.2e-8",
}
_NO_VOL_REASON = (
    "GI-R3-E2: brep_properties keeps the volume of a B-rep with free edges whenever the closure "
    "spread is ≤ 1e-6 (the 'pinhole' rule), and the worker then labels it exact: the free edges "
    "make the tessellation open, so the tessellation check is skipped, and the closure spread is "
    "not added to the volume's error estimate. Reported: 'B-rep volume {} … estimated relative "
    "error 2.3e-16 … exact to 1e-09 relative' for an open shell (4 free edges). Translating the "
    "same box by (100, 100, 100) m raises the spread above 1e-6 and the volume is withheld."
)


@pytest.mark.parametrize("name", list(OPEN))  # GI-R3-E2 fixed: free edges → no volume
def test_r3_e1b_open_brep_has_no_volume(tmp_path_factory, name):
    shape, *args = OPEN[name]
    cad = _imported(tmp_path_factory, shape, "step", *args)["cad"]
    assert cad["brep_free_edges"] > 0
    assert cad["brep_volume"] is None, (cad["brep_volume"], cad["brep_volume_closure"])


_OPEN_EXACT = (
    "GI-R3-E3: an open B-rep (free edges after sewing) is reported with brep_exact = True and the "
    "report text ends 'exact to 1e-09 relative' (status approximated only because the tessellation "
    "is open), also when its volume is withheld: tessellate() sets exact = not notes, and none of "
    "the three notes looks at free edges when the volume is None. R3.1 criterion: never 'exact'."
)


@pytest.mark.parametrize("fmt", ["step", "iges"])
@pytest.mark.parametrize("name", list(OPEN))
def test_r3_e1b_open_brep_never_exact(tmp_path_factory, name, fmt):
    shape, *args = OPEN[name]
    r = _imported(tmp_path_factory, shape, fmt, *args)
    assert r["cad"]["brep_free_edges"] > 0
    assert not r["cad"]["brep_exact"]
    assert "exact to" not in _entry(r["res"])[1]


# ----------------------------------------------------------------------------- R3-E1c
_TIMING = r"""
import json, sys, time
from pathlib import Path
import aeroforge.io._cad_worker as cw
T = {"brep_properties": 0.0}
f = cw.brep_properties
def g(*a, **k):
    t0 = time.perf_counter(); r = f(*a, **k); T["brep_properties"] += time.perf_counter() - t0; return r
cw.brep_properties = g
t0 = time.perf_counter()
cw.tessellate(Path(sys.argv[1]), "step", 10**9, 10**9)
T["total"] = time.perf_counter() - t0
print("T " + json.dumps(T))
"""


@pytest.mark.slow
# GI-R3-E4 fixed: the closure pass is gone (marker removed).
def test_r3_e1c_brep_step_does_not_dominate(tmp_path):
    p = tmp_path / "bump.stp"
    _write(p, "bump", "step", "60", "1")
    r = subprocess.run([sys.executable, "-I", "-c", _TIMING, str(p)], check=True,
                       capture_output=True, text=True, timeout=900)  # fmt: skip
    t = json.loads(next(ln for ln in r.stdout.splitlines() if ln.startswith("T ")).split(" ", 1)[1])
    rest = t["total"] - t["brep_properties"]
    assert t["brep_properties"] <= max(rest, 1.0), t


# ----------------------------------------------------------------------------- R3-E1d
def _load_malformed():
    import importlib.util

    spec = importlib.util.spec_from_file_location("_r3_cad_malformed", TOOLS / "cad_malformed.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


cad_malformed = _load_malformed()

_VARIANTS = [
    "weights_zero", "weights_negative", "weights_huge", "pole_huge", "poles_coincident",
    "mults_inconsistent", "degree_zero", "degree_huge", "truncated",
]  # fmt: skip


@pytest.mark.parametrize("variant", _VARIANTS)
def test_r3_e1d_malformed_step_typed_or_result(tmp_path_factory, variant):
    src = _imported(tmp_path_factory, "loft", "step")["path"]
    d = tmp_path_factory.mktemp(f"mal_{variant}")
    p = d / f"{variant}.stp"
    p.write_text(cad_malformed.variants(src.read_text())[variant])
    t0 = time.monotonic()
    try:
        res = import_geometry(p, limits=Limits(cad_timeout_s=120.0))
    except GeometryImportError:
        pass
    else:
        (rid,) = res.solver_hints["cad"]
        cad = res.solver_hints["cad"][rid]
        for k in ("brep_volume", "brep_area"):
            assert cad[k] is None or math.isfinite(cad[k]), (k, cad[k])
    assert time.monotonic() - t0 <= 130.0


def test_r3_nurbs_cavity_signed_volume():
    """Translating both shells preserves volume. The cavity subtracts volume but adds area."""
    from OCP.BRep import BRep_Builder
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace, BRepBuilderAPI_NurbsConvert
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeSphere
    from OCP.gp import gp_Pnt
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS, TopoDS_Compound

    from aeroforge.io._cad_worker import brep_properties

    builder, shells = BRep_Builder(), TopoDS_Compound()
    builder.MakeCompound(shells)
    for radius in (2, 1):
        ball = BRepPrimAPI_MakeSphere(gp_Pnt(1000, -200, 30), radius).Shape()
        shape = BRepBuilderAPI_NurbsConvert(ball, True).Shape()
        # OCCT's conversion refits the seam curves with small deviations.
        # Use the spline's natural domain to exercise full rectangular faces.
        face = TopoDS.Face(TopExp_Explorer(shape, TopAbs_FACE).Current())
        spline = BRepAdaptor_Surface(face).BSpline()
        full = BRepBuilderAPI_MakeFace(spline, 1e-9).Face()
        builder.Add(shells, full if radius == 2 else full.Reversed())

    cad = brep_properties(shells, False)
    assert cad["brep_method"] == "knot_gauss"
    # Same relative tolerance as R3 STEP spheres, without the file round trip.
    assert cad["brep_area"] == pytest.approx(4 * math.pi * (2**2 + 1**2), rel=1e-9)
    assert cad["brep_volume"] == pytest.approx(4 * math.pi * (2**3 - 1**3) / 3, rel=1e-9)


def test_r3_trimmed_nurbs_domain_is_not_integrated_as_a_whole_sphere():
    """A trimmed hemisphere covers half the spline, even when its support is a sphere."""
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace, BRepBuilderAPI_NurbsConvert
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeSphere
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    from aeroforge.io._cad_worker import _rational_properties, brep_properties

    ball = BRepPrimAPI_MakeSphere(1.0).Shape()
    shape = BRepBuilderAPI_NurbsConvert(ball, True).Shape()
    face = TopoDS.Face(TopExp_Explorer(shape, TopAbs_FACE).Current())
    spline = BRepAdaptor_Surface(face).BSpline()
    u0, u1, v0, v1 = spline.Bounds()
    top = BRepBuilderAPI_MakeFace(spline, u0, u1, (v0 + v1) / 2, v1, 1e-9).Face()
    assert _rational_properties(top) is None
    props = brep_properties(top, has_free_edges=True)
    assert props["brep_method"] == "gprop"
    assert props["brep_volume"] is None
