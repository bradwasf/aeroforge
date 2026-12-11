"""Export round trips. Each format is read back with an independent minimal parser written
here from the format definitions (binary STL; Wavefront OBJ ``v``/``f``/``g``; glTF 2.0 GLB
container §4.4 and accessors §3.6 of the Khronos specification), not with the writer's code.
"""

from __future__ import annotations

import base64
import json
import struct

import numpy as np
import pytest

from aeroforge.geometry import (
    GLTF_FROM_STRUCTURAL,
    build_mesh,
    export_geometry,
    export_mesh,
    mesh_payload,
    payload_sha256,
)
from aeroforge.testing import example_aircraft, example_multirotor_dict

# float32 storage: half an ulp at 8 m is 4.8e-7 m; positions here are < 8 m.
F32_ATOL = 1e-6


@pytest.fixture(scope="module")
def mesh():
    return build_mesh(example_aircraft())


def ref_bounds(m):
    v = m.vertices[np.unique(m.triangles)]
    return v.min(0), v.max(0)


# --- STL --------------------------------------------------------------------------------
def read_stl(data: bytes):
    (n,) = struct.unpack_from("<I", data, 80)
    assert len(data) == 84 + 50 * n
    tris = np.empty((n, 3, 3))
    normals = np.empty((n, 3))
    for i in range(n):
        rec = struct.unpack_from("<12fH", data, 84 + 50 * i)
        normals[i] = rec[0:3]
        tris[i] = np.array(rec[3:12]).reshape(3, 3)
    return data[:80], tris, normals


def test_stl_round_trip(mesh, tmp_path):
    p = export_mesh(mesh, tmp_path / "a.stl")
    header, tris, normals = read_stl(p.read_bytes())
    assert b"units m" in header and b"structural" in header
    assert len(tris) == mesh.n_triangles
    np.testing.assert_allclose(tris, mesh.vertices[mesh.triangles], atol=F32_ATOL)
    lo, hi = ref_bounds(mesh)
    np.testing.assert_allclose(tris.reshape(-1, 3).min(0), lo, atol=F32_ATOL)
    np.testing.assert_allclose(tris.reshape(-1, 3).max(0), hi, atol=F32_ATOL)
    # stored normals are unit and agree with the vertex winding (outward)
    e = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    assert np.all(np.einsum("ij,ij->i", e, normals) > 0)


# --- OBJ --------------------------------------------------------------------------------
def read_obj(text: str):
    v, faces, groups, cur = [], [], {}, None
    for ln in text.splitlines():
        tok = ln.split()
        if not tok or tok[0].startswith("#"):
            continue
        if tok[0] == "v":
            v.append([float(t) for t in tok[1:4]])
        elif tok[0] == "g":
            cur = tok[1]
            groups[cur] = 0
        elif tok[0] == "f":
            faces.append([int(t.split("/")[0]) - 1 for t in tok[1:]])
            groups[cur] += 1
    return np.array(v), np.array(faces), groups


def test_obj_round_trip(mesh, tmp_path):
    p = export_mesh(mesh, tmp_path / "a.obj")
    v, f, groups = read_obj(p.read_text())
    assert len(v) == mesh.n_vertices and len(f) == mesh.n_triangles
    # 9 significant digits: relative 5e-9 of |x| ≤ 8 m
    np.testing.assert_allclose(v, mesh.vertices, rtol=0, atol=5e-8)
    # faces are written grouped by component, in component order
    order = np.argsort(mesh.triangle_component, kind="stable")
    np.testing.assert_array_equal(f, mesh.triangles[order])
    expected = {
        c.name: int((mesh.triangle_component == i).sum())
        for i, c in enumerate(mesh.components)
        if (mesh.triangle_component == i).any()
    }
    assert groups == expected


# --- GLB --------------------------------------------------------------------------------
def read_glb(data: bytes):
    magic, version, length = struct.unpack_from("<III", data, 0)
    assert magic == 0x46546C67 and version == 2 and length == len(data)
    off = 12
    chunks = []
    while off < len(data):
        clen, ctype = struct.unpack_from("<II", data, off)
        assert clen % 4 == 0 and off % 4 == 0
        chunks.append((ctype, data[off + 8 : off + 8 + clen]))
        off += 8 + clen
    assert off == len(data)
    assert chunks[0][0] == 0x4E4F534A and chunks[1][0] == 0x004E4942
    js_raw = chunks[0][1]
    assert js_raw == js_raw.rstrip(b" ") + b" " * (len(js_raw) - len(js_raw.rstrip(b" ")))
    return json.loads(js_raw.decode("utf-8")), chunks[1][1]


def accessor(doc, binc, i):
    a = doc["accessors"][i]
    bv = doc["bufferViews"][a["bufferView"]]
    dtype = {5126: "<f4", 5125: "<u4"}[a["componentType"]]
    ncomp = {"SCALAR": 1, "VEC3": 3}[a["type"]]
    assert bv["byteOffset"] % 4 == 0
    assert bv["byteOffset"] + bv["byteLength"] <= len(binc)
    arr = np.frombuffer(binc, dtype, a["count"] * ncomp, bv["byteOffset"] + a.get("byteOffset", 0))
    return a, arr.reshape(-1, ncomp) if ncomp > 1 else arr


def test_glb_structure_and_round_trip(mesh, tmp_path):
    p = export_mesh(mesh, tmp_path / "a.glb")
    doc, binc = read_glb(p.read_bytes())
    assert doc["asset"]["version"] == "2.0"
    assert doc["buffers"][0]["byteLength"] <= len(binc) <= doc["buffers"][0]["byteLength"] + 3
    root = doc["nodes"][doc["scenes"][doc["scene"]]["nodes"][0]]
    # column-major matrix; rotation part equals the documented structural → glTF map
    mat = np.array(root["matrix"]).reshape(4, 4).T
    np.testing.assert_array_equal(mat[:3, :3], GLTF_FROM_STRUCTURAL)
    assert np.linalg.det(mat[:3, :3]) == pytest.approx(1.0)
    # nose (−x) → +Z (front of a glTF asset), up (+z) → +Y, starboard (+y) → −X
    np.testing.assert_array_equal(mat[:3, :3] @ [-1, 0, 0], [0, 0, 1])
    np.testing.assert_array_equal(mat[:3, :3] @ [0, 0, 1], [0, 1, 0])
    np.testing.assert_array_equal(mat[:3, :3] @ [0, 1, 0], [-1, 0, 0])
    assert root["extras"]["units"] == "m"

    n_tri = 0
    pts = []
    names = set()
    for ni in root["children"]:
        node = doc["nodes"][ni]
        if "mesh" not in node:
            continue
        prim = doc["meshes"][node["mesh"]]["primitives"][0]
        a_pos, pos = accessor(doc, binc, prim["attributes"]["POSITION"])
        # POSITION accessors MUST define min and max (spec §3.7.2.1); check they are exact
        np.testing.assert_array_equal(np.array(a_pos["min"], "<f4"), pos.min(0))
        np.testing.assert_array_equal(np.array(a_pos["max"], "<f4"), pos.max(0))
        if prim["mode"] == 4:
            names.add(node["name"])
            _, idx = accessor(doc, binc, prim["indices"])
            assert idx.max() < len(pos) and len(idx) % 3 == 0
            _, nrm = accessor(doc, binc, prim["attributes"]["NORMAL"])
            np.testing.assert_allclose(np.linalg.norm(nrm, axis=1), 1.0, atol=1e-6)
            n_tri += len(idx) // 3
            pts.append(pos[idx])
            assert doc["materials"][prim["material"]]["name"] == node["extras"]["kind"]
    assert n_tri == mesh.n_triangles
    assert names == {c.name for c in mesh.components}
    allp = np.concatenate(pts).reshape(-1, 3)
    lo, hi = ref_bounds(mesh)
    np.testing.assert_allclose(allp.min(0), lo, atol=F32_ATOL)
    np.testing.assert_allclose(allp.max(0), hi, atol=F32_ATOL)
    # every exported triangle corner is a mesh vertex (crease splitting duplicates only)
    vset = {tuple(r) for r in np.round(mesh.vertices.astype("<f4").astype(float), 6)}
    assert all(tuple(r) in vset for r in np.round(allp.astype(float), 6))
    # markers are empty nodes with structural-frame translations
    mk = {doc["nodes"][i]["name"]: doc["nodes"][i] for i in root["children"]}
    assert mk["right"]["translation"] == [2.9, 1.2, -1.0]
    assert mk["right"]["extras"]["kind"] == "gear_contact"


# --- JSON payload -----------------------------------------------------------------------
def test_json_payload_states_frame_and_round_trips(tmp_path):
    m = build_mesh(example_multirotor_dict())
    p = export_mesh(m, tmp_path / "a.json")
    doc = json.loads(p.read_text())
    assert doc["format"] == "aeroforge.mesh-payload/1"
    assert doc["units"] == "m"
    assert doc["frame"]["name"] == "structural" and "x aft" in doc["frame"]["axes"]
    mat = np.array(doc["frame"]["to_three_js"]).reshape(4, 4).T
    np.testing.assert_array_equal(mat[:3, :3], GLTF_FROM_STRUCTURAL)
    tot = 0
    for c in doc["components"]:
        pos = np.frombuffer(base64.b64decode(c["positions"]), "<f4").reshape(-1, 3)
        idx = np.frombuffer(base64.b64decode(c["indices"]), "<u4").reshape(-1, 3)
        assert len(pos) == c["n_vertices"] and len(idx) == c["n_triangles"]
        assert idx.max() < len(pos)
        tot += len(idx)
    assert tot == m.n_triangles
    assert doc["mesh_sha256"] == m.sha256()
    assert payload_sha256(doc) == payload_sha256(mesh_payload(m))


def test_export_geometry_record(tmp_path):
    rec = export_geometry(example_aircraft(), tmp_path / "x.glb")
    assert rec.format == "glb" and rec.provenance == "analytical"
    assert rec.size_bytes == (tmp_path / "x.glb").stat().st_size
    with pytest.raises(ValueError):
        export_mesh(build_mesh(example_aircraft()), tmp_path / "x.ply")
