"""Mesh properties, mesh exporters and reference-mesh import against VTK 9.6.2.

Independent implementation: VTK (``vtkSTLReader``, ``vtkOBJReader``, ``vtkGLTFReader``,
``vtkMassProperties``, ``vtkFeatureEdges``). VTK ships in the optional ``cad`` extra as a
dependency of cadquery-ocp; no AeroForge code uses it, so it is an independent reader and an
independent area/volume implementation. Skipped when VTK is not installed.

Tolerances:

* B3a (writers): triangle counts equal; every point VTK reads is an AeroForge vertex (mapped by
  the documented glTF frame for GLB) within half a float32 ulp at the largest coordinate
  (STL, GLB) or 5e-9·max(|x|, 1) (OBJ, 9 significant digits).
* B3b (properties): VTK's SurfaceArea/Volume of the OBJ file vs AeroForge's in-memory mesh:
  rel 1e-7 (9-digit rounding); AeroForge's formulas on VTK's points vs VTK: rel 1e-10.
* B3d (STL/GLB connectivity): VTK's SurfaceArea/Volume of the STL and GLB it reads back vs
  AeroForge's area and volume, within the float32 rounding bound: |ΔA| ≤ √3·δ·Σ perimeter/2,
  |ΔV| ≤ √3·δ·A (δ = half a float32 ulp at the largest coordinate; coincident vertices round
  identically, so the rounded surface stays closed), × 1.01, plus 1e-12 relative.
* B3c (topology): no boundary or non-manifold edge on closed meshes; on an open mesh,
  AeroForge's boundary-edge count equals VTK's.
* B4 (reference import of files written here, not by AeroForge): STL/OBJ area and volume rel
  1e-10, bounds 1e-12 m, triangle counts equal; glTF/GLB (node hierarchy with translation,
  rotation and non-uniform scale) area and volume rel 2e-6, bounds 2e-6 × extent after the
  documented +Y-up map x_s = −z_g, y_s = −x_g, z_s = y_g.
"""

from __future__ import annotations

import json
import math
import struct
from pathlib import Path

import numpy as np
import pytest
from geometry_cases import doc, ellipsoid_body
from scipy.spatial import cKDTree

from aeroforge.geometry import build_mesh, component_properties, glb_bytes, obj_text, stl_bytes
from aeroforge.geometry.mesh import Mesh
from aeroforge.io import import_geometry
from aeroforge.model import Aircraft
from aeroforge.testing import example_aircraft, example_multirotor_dict

vtk_io = pytest.importorskip("vtkmodules.vtkIOGeometry")
vtk_core = pytest.importorskip("vtkmodules.vtkFiltersCore")
vtk_geom = pytest.importorskip("vtkmodules.vtkFiltersGeometry")
vtk_dm = pytest.importorskip("vtkmodules.vtkCommonDataModel")

F32_HALF_ULP = 2.0**-24
# documented +Y-up (glTF) → structural map: x_s = −z_g, y_s = −x_g, z_s = y_g
G2S = np.array([[0.0, 0.0, -1.0], [-1.0, 0.0, 0.0], [0.0, 1.0, 0.0]])


# ----------------------------------------------------------------------------------------
# VTK helpers (the oracle)
# ----------------------------------------------------------------------------------------
def _vtk_read(path: Path):
    ext = path.suffix.lower()
    if ext == ".stl":
        r = vtk_io.vtkSTLReader()
    elif ext == ".obj":
        r = vtk_io.vtkOBJReader()
    elif ext in (".gltf", ".glb"):
        r = vtk_io.vtkGLTFReader()
    else:  # pragma: no cover
        raise ValueError(ext)
    r.SetFileName(str(path))
    r.Update()
    out = r.GetOutput()
    if ext in (".gltf", ".glb"):
        g = vtk_geom.vtkCompositeDataGeometryFilter()
        g.SetInputData(out)
        g.Update()
        out = g.GetOutput()
    t = vtk_core.vtkTriangleFilter()
    t.SetInputData(out)
    t.PassLinesOff()
    t.PassVertsOff()
    t.Update()
    # keep the triangles only: a glTF LINE_STRIP (AeroForge's LE/TE/hinge polylines) can survive
    # as a cell, and vtkMassProperties then returns a wrong Volume
    tri = vtk_dm.vtkPolyData()
    tri.SetPoints(t.GetOutput().GetPoints())
    tri.SetPolys(t.GetOutput().GetPolys())
    return tri


def _vtk_arrays(pd) -> tuple[np.ndarray, np.ndarray]:
    # VTK data arrays expose the buffer protocol
    pts = np.array(pd.GetPoints().GetData(), dtype=np.float64).reshape(-1, 3)
    conn = np.array(pd.GetPolys().GetConnectivityArray(), dtype=np.int64)
    return pts, conn.reshape(-1, 3)


def _vtk_mass(pd) -> tuple[float, float]:
    m = vtk_core.vtkMassProperties()
    m.SetInputData(pd)
    m.Update()
    return m.GetSurfaceArea(), m.GetVolume()


def _vtk_edges(pd) -> tuple[int, int]:
    """(boundary, non-manifold) edge counts after merging coincident points exactly."""
    c = vtk_core.vtkCleanPolyData()
    c.SetInputData(pd)
    c.SetTolerance(0.0)
    c.PointMergingOn()
    c.Update()
    counts = []
    for boundary in (True, False):
        f = vtk_core.vtkFeatureEdges()
        f.SetInputData(c.GetOutput())
        f.FeatureEdgesOff()
        f.ManifoldEdgesOff()
        f.SetBoundaryEdges(boundary)
        f.SetNonManifoldEdges(not boundary)
        f.Update()
        counts.append(f.GetOutput().GetNumberOfLines())
    return counts[0], counts[1]


def _af_mesh_from(pts: np.ndarray, tri: np.ndarray) -> Mesh:
    return Mesh(pts, tri, np.zeros(len(tri), np.int64), [])


def _write_tri_obj(path: Path, v: np.ndarray, t: np.ndarray) -> None:
    """Minimal OBJ writer of the test (17 significant digits, 1-based triangle faces)."""
    lines = [f"v {x:.17g} {y:.17g} {z:.17g}" for x, y, z in v]
    lines += [f"f {a + 1} {b + 1} {c + 1}" for a, b, c in t]
    path.write_text("\n".join(lines) + "\n")


# ----------------------------------------------------------------------------------------
# B3: AeroForge meshes and writers
# ----------------------------------------------------------------------------------------
def _wing(code: str, sections, symmetric: bool):
    w = {
        "role": "other",
        "symmetric": symmetric,
        "sections": [{"leading_edge": list(le), "chord": c, "airfoil": "af"} for le, c in sections],
    }
    return doc({"wings": {"w": w}}, {"af": {"naca": code}})


def _superellipse_body():
    st = [
        {
            "center": [0.0, 0, 0],
            "width": 0.2,
            "height": 0.1,
            "shape": "superellipse",
            "exponent": 4,
        },
        {
            "center": [1.0, 0, 0.05],
            "width": 0.6,
            "height": 0.4,
            "shape": "superellipse",
            "exponent": 4,
        },
        {
            "center": [2.5, 0, 0.1],
            "width": 0.3,
            "height": 0.2,
            "shape": "superellipse",
            "exponent": 4,
        },
    ]
    return doc({"bodies": {"b": {"role": "other", "stations": st}}})


_G10, _G30 = math.radians(10), math.radians(30)
B3_MODELS = {
    "example_aircraft": lambda: example_aircraft(),
    "example_multirotor": lambda: Aircraft.model_validate(example_multirotor_dict()),
    "rect": lambda: _wing("0012", [((0, 0, 0), 1.0), ((0, 3, 0), 1.0)], False),
    "taper_sweep": lambda: _wing(
        "2412", [((0, 0, 0), 1.6), ((2.5 * math.tan(math.radians(25)), 2.5, 0), 0.64)], False
    ),
    "dihedral_sym": lambda: _wing(
        "4415", [((0, 0, 0), 1.2), ((0, 2 * math.cos(_G10), 2 * math.sin(_G10)), 1.2)], True
    ),
    "kink": lambda: _wing(
        "4412",
        [
            ((0, 0, 0), 1.0),
            ((0, 1.5, 0), 1.0),
            ((0, 1.5 + 1.5 * math.cos(_G30), 1.5 * math.sin(_G30)), 1.0),
        ],
        False,
    ),
    "ellipsoid": lambda: ellipsoid_body(2.0, 0.5, 0.3, 16),
    "superellipse": _superellipse_body,
}


@pytest.fixture(scope="module", params=list(B3_MODELS))
def built(request):
    ac = B3_MODELS[request.param]()
    mesh = build_mesh(ac)
    props = component_properties(mesh, ac)
    return request.param, ac, mesh, props


def _closed_mask(mesh: Mesh, props) -> tuple[np.ndarray, float]:
    """Triangles of components that report a volume, and the sum of those volumes."""
    names = [c.name for c in mesh.components]
    keep = {p.name for p in props if p.volume is not None}
    # control-surface patches are child components of the shell they belong to
    comp_ok = np.array([(c.parent or c.name) in keep for c in mesh.components] + [False])
    tc = mesh.triangle_component
    mask = comp_ok[np.where(tc < 0, len(names), tc)] if len(names) else np.zeros(len(tc), bool)
    return mask, math.fsum(p.volume for p in props if p.volume is not None)


def _nearest(points: np.ndarray, verts: np.ndarray) -> np.ndarray:
    _d, i = cKDTree(verts).query(points)
    return np.abs(points - verts[i]).max(axis=1)


def test_b3a_writers_read_back_by_vtk(built, tmp_path):
    name, _ac, mesh, _props = built
    v = mesh.vertices
    xmax = float(np.abs(v).max())
    files = {
        "m.stl": stl_bytes(mesh),
        "m.obj": obj_text(mesh).encode(),
        "m.glb": glb_bytes(mesh),
    }
    for fn, data in files.items():
        (tmp_path / fn).write_bytes(data)
        pd = _vtk_read(tmp_path / fn)
        pts, tri = _vtk_arrays(pd)
        pts = pts[np.unique(tri)]  # mesh points only (GLB also carries polyline points)
        if fn.endswith(".glb"):
            pts = pts @ G2S.T
        tol = 5e-9 * max(xmax, 1.0) if fn.endswith(".obj") else F32_HALF_ULP * xmax * 1.0001
        dev = _nearest(pts, v).max()
        print(
            f"B3a {name} {fn}: {len(tri)} vs {mesh.n_triangles} triangles; max dev {dev:.3e} m (tol {tol:.2e})"
        )
        assert len(tri) == mesh.n_triangles, fn
        assert dev <= tol, fn


def test_b3d_stl_and_glb_area_and_volume_against_vtk(built, tmp_path):
    """Triangle connectivity of the STL and GLB writers, through the properties VTK computes."""
    name, _ac, mesh, props = built
    v, t = mesh.vertices, mesh.triangles
    delta = F32_HALF_ULP * float(np.abs(v).max())
    p = v[t]
    perim = (
        np.linalg.norm(p[:, 1] - p[:, 0], axis=1)
        + np.linalg.norm(p[:, 2] - p[:, 1], axis=1)
        + np.linalg.norm(p[:, 0] - p[:, 2], axis=1)
    )
    area_af = mesh.area()
    tol_a = math.sqrt(3.0) * delta * float(perim.sum()) / 2.0 * 1.01 + 1e-12 * area_af
    all_closed = all(pr.volume is not None for pr in props)
    vol_af = math.fsum(pr.volume for pr in props) if all_closed else None
    tol_v = math.sqrt(3.0) * delta * area_af * 1.01 + (1e-12 * abs(vol_af) if all_closed else 0.0)
    for fn, data in (("m.stl", stl_bytes(mesh)), ("m.glb", glb_bytes(mesh))):
        (tmp_path / fn).write_bytes(data)
        a_vtk, v_vtk = _vtk_mass(_vtk_read(tmp_path / fn))
        msg = f"B3d {name} {fn}: area AF {area_af:.12g} VTK {a_vtk:.12g} (|d| {abs(a_vtk - area_af):.2e}, tol {tol_a:.2e})"
        if all_closed:
            msg += f"; volume AF {vol_af:.12g} VTK {v_vtk:.12g} (|d| {abs(v_vtk - vol_af):.2e}, tol {tol_v:.2e})"
        print(msg)
        assert abs(a_vtk - area_af) <= tol_a, fn
        if all_closed:
            assert abs(v_vtk - vol_af) <= tol_v, fn


def test_b3b_area_and_volume_against_vtk_mass_properties(built, tmp_path):
    name, _ac, mesh, props = built
    (tmp_path / "m.obj").write_text(obj_text(mesh))
    pd = _vtk_read(tmp_path / "m.obj")
    pts, tri = _vtk_arrays(pd)
    area_vtk, _ = _vtk_mass(pd)
    area_af = mesh.area()
    assert area_vtk == pytest.approx(area_af, rel=1e-7)
    # AeroForge's own formulas on exactly the points VTK read
    m2 = _af_mesh_from(pts, tri)
    assert m2.area() == pytest.approx(area_vtk, rel=1e-10)

    mask, vol_af = _closed_mask(mesh, props)
    if not mask.any():
        pytest.skip("no closed component")
    _write_tri_obj(tmp_path / "c.obj", mesh.vertices, mesh.triangles[mask])
    pdc = _vtk_read(tmp_path / "c.obj")
    assert pdc.GetNumberOfPolys() == int(mask.sum())
    a_c, v_c = _vtk_mass(pdc)
    print(
        f"B3b {name}: area AF {area_af:.12g} VTK {area_vtk:.12g} rel {(area_vtk - area_af) / area_af:+.2e}; "
        f"volume AF {vol_af:.12g} VTK {v_c:.12g} rel {(v_c - vol_af) / vol_af:+.2e}"
    )
    assert v_c == pytest.approx(vol_af, rel=1e-7)
    p3, t3 = _vtk_arrays(pdc)
    m4 = _af_mesh_from(p3, t3)
    assert m4.volume() == pytest.approx(v_c, rel=1e-10)
    assert m4.area() == pytest.approx(a_c, rel=1e-10)


def test_b3c_closed_meshes_have_no_boundary_or_nonmanifold_edges_in_vtk(built, tmp_path):
    name, _ac, mesh, props = built
    mask, _ = _closed_mask(mesh, props)
    if not mask.any():
        pytest.skip("no closed component")
    _write_tri_obj(tmp_path / "c.obj", mesh.vertices, mesh.triangles[mask])
    pdc = _vtk_read(tmp_path / "c.obj")
    assert pdc.GetNumberOfPolys() == int(mask.sum()) > 0
    b, nm = _vtk_edges(pdc)
    print(f"B3c {name}: VTK boundary {b} non-manifold {nm}")
    assert (b, nm) == (0, 0)


def test_b3c_open_mesh_boundary_count_matches_vtk(tmp_path):
    ac = B3_MODELS["rect"]()
    mesh = build_mesh(ac)
    v, t = mesh.vertices, mesh.triangles
    # remove the tip cap: triangles whose three vertices lie on y = 3 (the tip plane)
    tip = np.all(np.abs(v[t][:, :, 1] - 3.0) < 1e-12, axis=1)
    assert tip.any()
    m = _af_mesh_from(v, t[~tip])
    _write_tri_obj(tmp_path / "o.obj", v, t[~tip])
    pdo = _vtk_read(tmp_path / "o.obj")
    assert pdo.GetNumberOfPolys() == int((~tip).sum())
    b, nm = _vtk_edges(pdo)
    topo = m.topology()
    print(f"B3c open rect: AeroForge boundary {topo.boundary_edges}, VTK {b}; non-manifold {nm}")
    assert topo.boundary_edges == b > 0
    assert topo.nonmanifold_edges == nm == 0


# ----------------------------------------------------------------------------------------
# B4: reference import of files written here
# ----------------------------------------------------------------------------------------
def _torus(nu: int = 64, nv: int = 40, *, double: bool = True, scale: float = 1.0):
    """Torus R = 120, r = 35 (× scale); r modulated by 10 % along φ (and θ if ``double``).
    Returns vertices (nu·nv, 3) and outward quads (nu·nv, 4)."""
    th = 2 * np.pi * np.arange(nu) / nu
    ph = 2 * np.pi * np.arange(nv) / nv
    T, P = np.meshgrid(th, ph, indexing="ij")
    r = 35.0 * (1 + 0.1 * np.cos(3 * P) + (0.1 * np.sin(5 * T) if double else 0.0))
    rho = 120.0 + r * np.cos(P)
    v = np.stack([rho * np.cos(T), rho * np.sin(T), r * np.sin(P)], -1).reshape(-1, 3) * scale
    i, j = np.meshgrid(np.arange(nu), np.arange(nv), indexing="ij")
    a = i * nv + j
    b = ((i + 1) % nu) * nv + j
    c = ((i + 1) % nu) * nv + (j + 1) % nv
    d = i * nv + (j + 1) % nv
    q = np.stack([a, b, c, d], -1).reshape(-1, 4)
    # orientation check: signed volume positive
    t = np.concatenate([q[:, [0, 1, 2]], q[:, [0, 2, 3]]])
    vol = np.einsum("ij,ij->i", v[t[:, 0]], np.cross(v[t[:, 1]], v[t[:, 2]])).sum() / 6
    if vol < 0:
        q = q[:, ::-1]
    return v, q


def _tris(q: np.ndarray) -> np.ndarray:
    return np.concatenate([q[:, [0, 1, 2]], q[:, [0, 2, 3]]])


def _write_stl_binary(path: Path, v: np.ndarray, t: np.ndarray) -> None:
    rec = bytearray(b"test-written binary STL".ljust(80, b" ") + struct.pack("<I", len(t)))
    for f in t:
        p = v[f].astype(np.float32)
        n = np.cross(p[1] - p[0], p[2] - p[0])
        n = n / np.linalg.norm(n)
        rec += struct.pack("<12fH", *n, *p.ravel(), 0)
    path.write_bytes(bytes(rec))


def _write_stl_ascii(path: Path, v: np.ndarray, t: np.ndarray) -> None:
    lines = ["solid torus"]
    for f in t:
        p = v[f]
        n = np.cross(p[1] - p[0], p[2] - p[0])
        n = n / np.linalg.norm(n)
        lines.append(f"facet normal {n[0]:.9e} {n[1]:.9e} {n[2]:.9e}")
        lines.append(" outer loop")
        # float32-representable coordinates: VTK's STL reader stores float32
        lines += [
            f"  vertex {x:.17g} {y:.17g} {z:.17g}"
            for x, y, z in p.astype(np.float32).astype(np.float64)
        ]
        lines.append(" endloop")
        lines.append("endfacet")
    lines.append("endsolid torus")
    path.write_text("\n".join(lines) + "\n")


def _write_obj(path: Path, v: np.ndarray, q: np.ndarray) -> None:
    lines = ["# test-written OBJ (quads)"]
    lines += [f"v {x:.17g} {y:.17g} {z:.17g}" for x, y, z in v]
    lines += ["f " + " ".join(str(k + 1) for k in f) for f in q]
    path.write_text("\n".join(lines) + "\n")


def _quat(axis, angle):
    a = np.asarray(axis, float)
    a = a / np.linalg.norm(a)
    return [*(a * math.sin(angle / 2)), math.cos(angle / 2)]


def _gltf_doc(v: np.ndarray, t: np.ndarray) -> tuple[dict, bytes]:
    pos = v.astype(np.float32).tobytes()
    idx = t.astype(np.uint32).ravel().tobytes()
    blob = pos + idx
    vf = v.astype(np.float32)
    js = {
        "asset": {"version": "2.0", "generator": "test"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [
            {"translation": [0.1, -0.2, 0.3], "rotation": _quat([1.0, 2.0, 0.5], 0.7), "children": [1]},
            {"scale": [1.0, 1.3, 0.8], "mesh": 0},
        ],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "indices": 1, "mode": 4}]}],
        "buffers": [{"byteLength": len(blob)}],
        "bufferViews": [
            {"buffer": 0, "byteOffset": 0, "byteLength": len(pos), "target": 34962},
            {"buffer": 0, "byteOffset": len(pos), "byteLength": len(idx), "target": 34963},
        ],
        "accessors": [
            {
                "bufferView": 0, "componentType": 5126, "count": len(v), "type": "VEC3",
                "min": vf.min(0).tolist(), "max": vf.max(0).tolist(),
            },
            {"bufferView": 1, "componentType": 5125, "count": int(t.size), "type": "SCALAR"},
        ],
    }  # fmt: skip
    return js, blob


def _write_gltf(path: Path, v, t) -> None:
    js, blob = _gltf_doc(v, t)
    (path.parent / "torus.bin").write_bytes(blob)
    js["buffers"][0]["uri"] = "torus.bin"
    path.write_text(json.dumps(js))


def _write_glb(path: Path, v, t) -> None:
    js, blob = _gltf_doc(v, t)
    jb = json.dumps(js).encode()
    jb += b" " * (-len(jb) % 4)
    blob += b"\0" * (-len(blob) % 4)
    body = (
        struct.pack("<I4s", len(jb), b"JSON") + jb + struct.pack("<I4s", len(blob), b"BIN\0") + blob
    )
    path.write_bytes(struct.pack("<4sII", b"glTF", 2, 12 + len(body)) + body)


B4_FILES = {
    "torus_bin.stl": ("stl_bin", "mm"),
    "torus_ascii.stl": ("stl_ascii", "mm"),
    "torus_quads.obj": ("obj", "mm"),
    "torus.gltf": ("gltf", None),
    "torus.glb": ("glb", None),
}


@pytest.mark.parametrize("fname", list(B4_FILES))
def test_b4_reference_import_against_vtk(fname, tmp_path):
    kind, units = B4_FILES[fname]
    path = tmp_path / fname
    if kind == "obj":
        v, q = _torus(double=False)
        _write_obj(path, v, q)
        n_tri = 2 * len(q)
    else:
        v, q = _torus(double=True, scale=1.0 if units == "mm" else 1e-3)
        t = _tris(q)
        n_tri = len(t)
        {
            "stl_bin": _write_stl_binary,
            "stl_ascii": _write_stl_ascii,
            "gltf": _write_gltf,
            "glb": _write_glb,
        }[kind](path, v, t)
    r = import_geometry(path, units=units)
    ((_rid, rp),) = r.solver_hints["reference_properties"].items()
    pd = _vtk_read(path)
    pts, tri = _vtk_arrays(pd)
    a_vtk, v_vtk = _vtk_mass(pd)
    if units == "mm":
        a_vtk, v_vtk, pts = a_vtk * 1e-6, v_vtk * 1e-9, pts * 1e-3
        rel, babs = 1e-10, 1e-12
    else:
        pts = pts @ G2S.T
        ext = float(np.ptp(pts, axis=0).max())
        rel, babs = 2e-6, 2e-6 * ext
    print(
        f"B4 {fname}: area AF {rp.area:.12g} VTK {a_vtk:.12g} rel {(rp.area - a_vtk) / a_vtk:+.2e}; "
        f"volume AF {rp.volume:.12g} VTK {v_vtk:.12g} rel {(rp.volume - v_vtk) / v_vtk:+.2e}"
    )
    assert rp.watertight
    assert len(tri) == n_tri
    assert rp.area == pytest.approx(a_vtk, rel=rel)
    assert rp.volume == pytest.approx(v_vtk, rel=rel)
    assert np.allclose(rp.bounds_min, pts.min(0), rtol=0, atol=babs)
    assert np.allclose(rp.bounds_max, pts.max(0), rtol=0, atol=babs)
