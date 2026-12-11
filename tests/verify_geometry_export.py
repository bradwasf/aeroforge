"""Independent verification of the STL / OBJ / GLB / JSON writers.

Each file is parsed by code written here from the format definitions (binary STL: 80-byte
header, uint32 count, 50-byte facets; OBJ ``v``/``g``/``f``; GLB container and accessors per
[GLTF2] §4.4/§3.6). The structural → glTF matrix is compared with ``web/src/lib/frames.ts`` on
``origin/feat/web`` (read 2026-12-10 by the verifier, transcribed below):

    STRUCT_TO_THREE = [[0, -1, 0], [0, 0, 1], [-1, 0, 0]]   (three.x = −y, three.y = z, three.z = −x)

A third-party round trip with ``trimesh`` and the Khronos glTF-Validator was run outside the
repository (scratch environment); results are in validation/reports/geometry-verification.md.
Tolerances: T11 (1e-6 m float32), T12 (exact matrix).
"""

from __future__ import annotations

import json
import math
import struct

import numpy as np
import pytest

from aeroforge.geometry import build_mesh
from aeroforge.geometry.export import (
    GLTF_FROM_STRUCTURAL,
    glb_bytes,
    mesh_payload,
    obj_text,
    stl_bytes,
)
from aeroforge.testing import example_aircraft

FRAMES_TS = np.array([[0, -1, 0], [0, 0, 1], [-1, 0, 0]], float)  # web/src/lib/frames.ts


@pytest.fixture(scope="module")
def mesh():
    return build_mesh(example_aircraft())


def signed_volume(p):  # p: (m, 3, 3) triangle soup
    return float(np.sum(np.einsum("ij,ij->i", p[:, 0], np.cross(p[:, 1], p[:, 2]))) / 6.0)


def test_t12_matrix_equals_web_frames_and_is_proper_rotation():
    assert np.array_equal(GLTF_FROM_STRUCTURAL, FRAMES_TS)
    assert np.allclose(FRAMES_TS @ FRAMES_TS.T, np.eye(3), atol=0)
    assert round(np.linalg.det(FRAMES_TS)) == 1
    # glTF 2.0 §3.4: +Y up, +Z forward ("front faces +Z"), −X right
    nose, up, starboard = np.array([-1.0, 0, 0]), np.array([0, 0, 1.0]), np.array([0, 1.0, 0])
    assert np.array_equal(FRAMES_TS @ nose, [0, 0, 1])
    assert np.array_equal(FRAMES_TS @ up, [0, 1, 0])
    assert np.array_equal(FRAMES_TS @ starboard, [-1, 0, 0])


def test_stl_parse_units_normals_winding(mesh):
    data = stl_bytes(mesh)
    header = data[:80].decode("ascii", "replace")
    assert "units m" in header and "x aft, y right, z up" in header
    (n,) = struct.unpack("<I", data[80:84])
    assert n == mesh.n_triangles and len(data) == 84 + 50 * n
    rec = np.frombuffer(
        data[84:], dtype=np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")])
    )
    v = rec["v"].astype(float)
    ref = mesh.vertices[mesh.triangles]
    assert np.max(np.abs(v - ref)) <= 1e-6  # T11
    geo = np.cross(v[:, 1] - v[:, 0], v[:, 2] - v[:, 0])
    ln = np.linalg.norm(geo, axis=1)
    ok = ln > 1e-12
    dots = np.einsum("ij,ij->i", rec["n"][ok].astype(float), geo[ok] / ln[ok, None])
    # stored normal agrees with the right-hand winding normal (float32 rounding of tiny
    # triangles may tilt it; require all within 1° except degenerate slivers)
    assert np.mean(dots > math.cos(math.radians(1))) > 0.999 and np.min(dots) > 0
    for c in mesh.top_level():
        if c.closed:
            mask = mesh.group(c.name)
            assert signed_volume(v[mask]) > 0  # outward winding in the file


def test_obj_parse_groups_and_volume(mesh):
    txt = obj_text(mesh)
    assert "# units: m; frame: structural" in txt
    verts, groups, cur = [], {}, None
    for line in txt.splitlines():
        if line.startswith("v "):
            verts.append([float(t) for t in line.split()[1:]])
        elif line.startswith("g "):
            cur = line[2:].strip()
            groups[cur] = []
        elif line.startswith("f "):
            groups[cur].append([int(t) - 1 for t in line.split()[1:]])
    V = np.array(verts)
    assert np.max(np.abs(V - mesh.vertices)) <= 5e-8 * max(1.0, np.abs(mesh.vertices).max())
    names = [c.name for c in mesh.components]
    assert set(groups) == {nm for i, nm in enumerate(names) if np.any(mesh.triangle_component == i)}
    for c in mesh.top_level():
        if not c.closed:
            continue
        tris = [t for nm, ts in groups.items() for t in ts
                if nm == c.name or mesh.components[names.index(nm)].parent == c.name]  # fmt: skip
        p = V[np.array(tris)]
        assert signed_volume(p) == pytest.approx(mesh.volume(mesh.group(c.name)), rel=1e-6)


def _parse_glb(data):
    magic, version, length = struct.unpack("<4sII", data[:12])
    assert magic == b"glTF" and version == 2 and length == len(data)
    jl, jt = struct.unpack("<I4s", data[12:20])
    assert jt == b"JSON" and jl % 4 == 0
    doc = json.loads(data[20 : 20 + jl])
    bl, bt = struct.unpack("<I4s", data[20 + jl : 28 + jl])
    assert bt == b"BIN\0" and bl % 4 == 0
    binary = data[28 + jl : 28 + jl + bl]
    assert len(binary) == doc["buffers"][0]["byteLength"] == bl

    def acc(i):
        a = doc["accessors"][i]
        bv = doc["bufferViews"][a["bufferView"]]
        assert bv["byteOffset"] % 4 == 0
        ncomp = {"SCALAR": 1, "VEC3": 3}[a["type"]]
        dt = {5126: "<f4", 5125: "<u4"}[a["componentType"]]
        arr = np.frombuffer(
            binary, dt, a["count"] * ncomp, bv["byteOffset"] + a.get("byteOffset", 0)
        )
        return arr.reshape(-1, ncomp) if ncomp > 1 else arr, a

    return doc, acc


def test_glb_transform_frame_winding_normals(mesh):
    doc, acc = _parse_glb(glb_bytes(mesh))
    root = doc["nodes"][doc["scenes"][doc["scene"]]["nodes"][0]]
    M = np.array(root["matrix"], float).reshape(4, 4).T  # column-major → row-major
    assert np.array_equal(M[:3, :3], FRAMES_TS) and np.array_equal(M[:3, 3], [0, 0, 0])
    assert root["extras"]["units"] == "m"
    R = M[:3, :3]
    all_pos = []
    for ni in root["children"]:
        node = doc["nodes"][ni]
        assert "matrix" not in node and "rotation" not in node and "scale" not in node
        if "mesh" not in node:
            continue
        prim = doc["meshes"][node["mesh"]]["primitives"][0]
        if prim["mode"] != 4:
            continue
        pos, a = acc(prim["attributes"]["POSITION"])
        assert a["min"] == [float(x) for x in pos.min(axis=0)]  # §3.7.2.1 exact float32 bounds
        assert a["max"] == [float(x) for x in pos.max(axis=0)]
        nrm, _ = acc(prim["attributes"]["NORMAL"])
        idx, _ = acc(prim["indices"])
        tri = idx.reshape(-1, 3)
        Pg = pos.astype(float) @ R.T  # positions in glTF space
        Ng = nrm.astype(float) @ R.T  # normals transform with R (det +1, orthonormal)
        assert np.allclose(np.linalg.norm(Ng, axis=1), 1.0, atol=1e-6)
        p = Pg[tri]
        fn = np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0])
        ln = np.linalg.norm(fn, axis=1)
        ok = ln > 1e-10
        fn = fn[ok] / ln[ok, None]
        # crease-split normals: each corner normal is a mean of face normals within 40° of the
        # corner's face → within 40° of it (glTF: CCW front faces, normals outward)
        for k in range(3):
            d = np.einsum("ij,ij->i", Ng[tri[ok, k]], fn)
            assert d.min() >= math.cos(math.radians(40.0)) - 1e-5, node["name"]
        if node["extras"]["closed"] and node["extras"]["parent_component"] is None:
            # closed shells without child patches: outward (positive volume) in glTF space
            kids = [c for c in mesh.components if c.parent == node["name"]]
            if not kids:
                assert signed_volume(p) > 0
        all_pos.append(Pg)
    P = np.vstack(all_pos)
    S = mesh.vertices[np.unique(mesh.triangles)]
    # units: metres both sides (no scale), frame: X = −y, Y = z, Z = −x
    assert np.allclose(P.max(axis=0), [-S[:, 1].min(), S[:, 2].max(), -S[:, 0].min()], atol=1e-6)
    assert np.allclose(P.min(axis=0), [-S[:, 1].max(), S[:, 2].min(), -S[:, 0].max()], atol=1e-6)
    # markers: translation in structural metres, under the rotated root
    mk = {doc["nodes"][i]["name"]: doc["nodes"][i] for i in root["children"]}
    for m in mesh.markers:
        assert np.array_equal(np.array(mk[m.name]["translation"]), np.array(m.position))


def test_glb_nose_is_plus_z_and_starboard_minus_x(mesh):
    doc, _ = _parse_glb(glb_bytes(mesh))
    R = np.array(doc["nodes"][0]["matrix"], float).reshape(4, 4).T[:3, :3]
    S = mesh.vertices[np.unique(mesh.triangles)]
    nose = S[np.argmin(S[:, 0])]
    star = S[np.argmax(S[:, 1])]
    g_nose, g_star = R @ nose, R @ star
    G = S @ R.T
    assert g_nose[2] == pytest.approx(G[:, 2].max(), abs=1e-12)  # most forward → +Z
    assert g_star[0] == pytest.approx(G[:, 0].min(), abs=1e-12)  # starboard tip → −X


def test_payload_matrix_equals_frames_ts_column_major(mesh):
    pl = mesh_payload(mesh)
    ts = [
        FRAMES_TS[r, c] if (r < 3 and c < 3) else float(r == c) for c in range(4) for r in range(4)
    ]
    assert pl["frame"]["to_three_js"] == ts
    assert pl["units"] == "m" and pl["frame"]["name"] == "structural"
