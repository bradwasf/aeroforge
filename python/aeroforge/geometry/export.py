"""Mesh writers: binary STL, Wavefront OBJ, glTF 2.0 binary (.glb) and a JSON viewport payload.

All writers are NumPy-only. Coordinates are written in metres in the **structural frame**
(x aft, y right, z up), except where a format defines its own axes:

* **glTF** is +Y up, +Z forward ("the front of a glTF asset faces +Z"), right-handed, metres
  (glTF 2.0 specification §3.4). The structural-frame vertices are stored unchanged and the
  root node carries the rotation ``GLTF_FROM_STRUCTURAL``: ``X_g = −y``, ``Y_g = z``,
  ``Z_g = −x`` (nose → +Z, up → +Y, starboard → −X; determinant +1).
* The **JSON payload** for the three.js viewport keeps structural coordinates and states the
  frame; ``frame.to_three_js`` is the same rotation as a column-major 4×4 matrix (three.js
  ``Matrix4.fromArray`` order) to apply to the root object (three.js is +Y up).
* STL and OBJ have no unit or axis metadata; the STL header and OBJ comments state them.
"""

from __future__ import annotations

import base64
import hashlib
import json
import math
import struct
from pathlib import Path
from typing import Any

import numpy as np

from aeroforge.geometry.mesh import FRAME_AXES, Mesh

__all__ = [
    "GLTF_FROM_STRUCTURAL",
    "PAYLOAD_FORMAT",
    "crease_normals",
    "export_mesh",
    "glb_bytes",
    "mesh_payload",
    "obj_text",
    "payload_sha256",
    "stl_bytes",
]

#: 3×3 rotation mapping structural (x aft, y right, z up) to glTF/three.js (+Y up, +Z nose).
GLTF_FROM_STRUCTURAL = np.array([[0.0, -1.0, 0.0], [0.0, 0.0, 1.0], [-1.0, 0.0, 0.0]])
PAYLOAD_FORMAT = "aeroforge.mesh-payload/1"

_COLORS = {
    "lifting_surface": (0.78, 0.80, 0.84, 1.0),
    "control_surface": (0.95, 0.62, 0.20, 1.0),
    "body": (0.70, 0.73, 0.78, 1.0),
    "rotor_blade": (0.25, 0.28, 0.32, 1.0),
    "rotor_disk": (0.30, 0.55, 0.85, 0.35),
}


def _mat4_colmajor(r: np.ndarray) -> list[float]:
    m = np.eye(4)
    m[:3, :3] = r
    return [float(v) for v in m.T.reshape(-1)]


# ----------------------------------------------------------------------------------------
# STL / OBJ
# ----------------------------------------------------------------------------------------
def stl_bytes(mesh: Mesh, mask: np.ndarray | None = None) -> bytes:
    """Binary STL (80-byte header, uint32 count, 50 bytes per facet; little-endian)."""
    tri = mesh.triangles if mask is None else mesh.triangles[mask]
    n = mesh.face_normals if mask is None else mesh.face_normals[mask]
    header = f"AeroForge binary STL; units m; frame {mesh.frame}: x aft, y right, z up".encode()
    rec = np.zeros(
        len(tri),
        dtype=np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("attr", "<u2")]),
    )
    rec["n"] = n
    rec["v"] = mesh.vertices[tri]
    return header[:80].ljust(80, b" ") + struct.pack("<I", len(tri)) + rec.tobytes()


def obj_text(mesh: Mesh) -> str:
    """Wavefront OBJ: shared ``v`` list, one ``g`` group per component, 1-based ``f``."""
    out = [
        "# AeroForge mesh export",
        f"# units: {mesh.units}; frame: {mesh.frame} ({FRAME_AXES})",
        f"# vertices {mesh.n_vertices} triangles {mesh.n_triangles}",
    ]
    out += [f"v {x:.9g} {y:.9g} {z:.9g}" for x, y, z in mesh.vertices]
    for ci, comp in enumerate(mesh.components):
        tri = mesh.triangles[mesh.triangle_component == ci] + 1
        if not len(tri):
            continue
        out.append(f"g {comp.name}")
        out += [f"f {a} {b} {c}" for a, b, c in tri]
    for mk in mesh.markers:
        out.append(
            f"# marker {mk.name} {mk.kind} {mk.position[0]!r} {mk.position[1]!r} {mk.position[2]!r}"
        )
    return "\n".join(out) + "\n"


# ----------------------------------------------------------------------------------------
# normals with crease splitting (for shaded viewing)
# ----------------------------------------------------------------------------------------
def crease_normals(
    vertices: np.ndarray, triangles: np.ndarray, crease_deg: float = 40.0
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Split vertices at creases and return ``(positions, triangles, normals)``.

    Each triangle corner gets the area-weighted mean of the normals of the faces around its
    vertex whose normal is within ``crease_deg`` of the corner's own face normal; corners
    with equal (vertex, normal) are merged again. Smooth across gentle curvature, sharp at
    trailing edges and tip caps.
    """
    m = len(triangles)
    if m == 0:
        return np.zeros((0, 3)), np.zeros((0, 3), np.int64), np.zeros((0, 3))
    p = vertices[triangles]
    fn_raw = np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0])
    nrm = np.linalg.norm(fn_raw, axis=1, keepdims=True)
    fn = np.divide(fn_raw, nrm, out=np.zeros_like(fn_raw), where=nrm > 0)
    vid = triangles.reshape(-1)
    fid = np.repeat(np.arange(m), 3)
    order = np.argsort(vid, kind="stable")
    sv, sf = vid[order], fid[order]
    gstart = np.searchsorted(sv, sv, side="left")
    gend = np.searchsorted(sv, sv, side="right")
    glen = gend - gstart
    cos_a = math.cos(math.radians(crease_deg))
    acc = np.zeros((3 * m, 3))
    for off in range(int(glen.max())):
        valid = off < glen
        j = np.where(valid, gstart + off, 0)
        other = sf[j]
        use = valid & (np.einsum("ij,ij->i", fn[sf], fn[other]) >= cos_a)
        acc[use] += fn_raw[other[use]]
    cn = np.zeros_like(acc)
    cn[order] = acc
    ln = np.linalg.norm(cn, axis=1, keepdims=True)
    cn = np.divide(cn, ln, out=np.repeat(fn, 3, axis=0), where=ln > 0)
    key = np.column_stack([vid, np.round(cn * 1e6).astype(np.int64)])
    _, first, inv = np.unique(key, axis=0, return_index=True, return_inverse=True)
    return vertices[vid[first]], inv.reshape(-1, 3).astype(np.int64), cn[first]


# ----------------------------------------------------------------------------------------
# glTF 2.0 binary
# ----------------------------------------------------------------------------------------
class _Bin:
    def __init__(self) -> None:
        self.data = bytearray()
        self.views: list[dict[str, Any]] = []
        self.accessors: list[dict[str, Any]] = []

    def add(self, arr: np.ndarray, kind: str, target: int | None, minmax: bool = False) -> int:
        while len(self.data) % 4:
            self.data.append(0)
        raw = arr.tobytes()
        view: dict[str, Any] = {"buffer": 0, "byteOffset": len(self.data), "byteLength": len(raw)}
        if target is not None:
            view["target"] = target
        self.data += raw
        self.views.append(view)
        comp = {np.dtype("<f4"): 5126, np.dtype("<u4"): 5125}[arr.dtype]
        acc: dict[str, Any] = {
            "bufferView": len(self.views) - 1,
            "componentType": comp,
            "count": int(arr.shape[0]) if kind != "SCALAR" else int(arr.size),
            "type": kind,
        }
        if minmax:
            acc["min"] = [float(v) for v in arr.min(axis=0)]
            acc["max"] = [float(v) for v in arr.max(axis=0)]
        self.accessors.append(acc)
        return len(self.accessors) - 1


def glb_bytes(mesh: Mesh, crease_deg: float = 40.0) -> bytes:
    """glTF 2.0 binary with one node, mesh and material per component.

    Structure: scene 0 → root node ``aircraft`` (matrix ``GLTF_FROM_STRUCTURAL``, extras with
    units/frame) → one child node per component (triangles, ``POSITION``/``NORMAL`` float32,
    ``uint32`` indices), one per polyline (hinge/LE/TE lines, mode ``LINE_STRIP``) and one
    empty node per marker (``translation`` = marker position, structural frame).
    """
    b = _Bin()
    meshes: list[dict[str, Any]] = []
    materials: list[dict[str, Any]] = []
    nodes: list[dict[str, Any]] = [
        {
            "name": "aircraft",
            "matrix": _mat4_colmajor(GLTF_FROM_STRUCTURAL),
            "children": [],
            "extras": {
                "units": mesh.units,
                "source_frame": f"{mesh.frame} ({FRAME_AXES})",
                "note": "child coordinates are structural-frame metres; this matrix maps "
                "them to glTF axes (+Y up, +Z = nose direction)",
            },
        }
    ]
    mat_idx: dict[str, int] = {}

    def material(kind: str) -> int:
        if kind not in mat_idx:
            rgba = _COLORS.get(kind, (0.8, 0.8, 0.8, 1.0))
            m: dict[str, Any] = {
                "name": kind,
                "pbrMetallicRoughness": {
                    "baseColorFactor": list(rgba),
                    "metallicFactor": 0.1,
                    "roughnessFactor": 0.7,
                },
                "doubleSided": kind == "rotor_disk",
            }
            if rgba[3] < 1.0:
                m["alphaMode"] = "BLEND"
            materials.append(m)
            mat_idx[kind] = len(materials) - 1
        return mat_idx[kind]

    for ci, comp in enumerate(mesh.components):
        tri = mesh.triangles[mesh.triangle_component == ci]
        if not len(tri):
            continue
        pos, t, nrm = crease_normals(mesh.vertices, tri, crease_deg)
        a_pos = b.add(pos.astype("<f4"), "VEC3", 34962, minmax=True)
        a_nrm = b.add(nrm.astype("<f4"), "VEC3", 34962)
        a_idx = b.add(t.reshape(-1).astype("<u4"), "SCALAR", 34963)
        meshes.append(
            {
                "name": comp.name,
                "primitives": [
                    {
                        "attributes": {"POSITION": a_pos, "NORMAL": a_nrm},
                        "indices": a_idx,
                        "material": material(comp.kind),
                        "mode": 4,
                    }
                ],
            }
        )
        nodes.append(
            {
                "name": comp.name,
                "mesh": len(meshes) - 1,
                "extras": {
                    "kind": comp.kind,
                    "parent_component": comp.parent,
                    "source": comp.source,
                    "representation": comp.representation,
                    "closed": comp.closed,
                    "assumptions": [dict(a) for a in comp.tags.get("assumptions", ())],
                    "tags": {k: v for k, v in comp.tags.items() if k != "assumptions"},
                },
            }
        )
        nodes[0]["children"].append(len(nodes) - 1)
    for ln in mesh.lines:
        a_pos = b.add(np.asarray(ln.points, "<f4"), "VEC3", 34962, minmax=True)
        meshes.append(
            {
                "name": ln.name,
                "primitives": [
                    {"attributes": {"POSITION": a_pos}, "mode": 3, "material": material("line")}
                ],
            }
        )
        nodes.append(
            {
                "name": ln.name,
                "mesh": len(meshes) - 1,
                "extras": {"kind": ln.kind, "component": ln.component},
            }
        )
        nodes[0]["children"].append(len(nodes) - 1)
    for mk in mesh.markers:
        nodes.append(
            {
                "name": mk.name,
                "translation": [float(v) for v in mk.position],
                "extras": {"kind": mk.kind, "source": mk.source, "data": dict(mk.data)},
            }
        )
        nodes[0]["children"].append(len(nodes) - 1)
    while len(b.data) % 4:
        b.data.append(0)
    doc = {
        "asset": {"version": "2.0", "generator": "AeroForge geometry"},
        "scene": 0,
        "scenes": [{"name": "aircraft", "nodes": [0]}],
        "nodes": nodes,
        "meshes": meshes,
        "materials": materials,
        "accessors": b.accessors,
        "bufferViews": b.views,
        "buffers": [{"byteLength": len(b.data)}],
    }
    js = json.dumps(doc, separators=(",", ":"), sort_keys=True).encode()
    js += b" " * (-len(js) % 4)
    total = 12 + 8 + len(js) + 8 + len(b.data)
    return b"".join(
        [
            struct.pack("<4sII", b"glTF", 2, total),
            struct.pack("<I4s", len(js), b"JSON"),
            js,
            struct.pack("<I4s", len(b.data), b"BIN\0"),
            bytes(b.data),
        ]
    )


# ----------------------------------------------------------------------------------------
# JSON viewport payload
# ----------------------------------------------------------------------------------------
def _b64(a: np.ndarray) -> str:
    return base64.b64encode(a.tobytes()).decode("ascii")


def mesh_payload(mesh: Mesh) -> dict[str, Any]:
    """Compact JSON-serialisable payload for the web viewport.

    Per component: ``positions`` (base64, little-endian float32 xyz, structural frame, m)
    and ``indices`` (base64, little-endian uint32, CCW outward), re-indexed per component.
    Normals are left to the client (e.g. three.js ``computeVertexNormals``).
    """
    comps = []
    for ci, comp in enumerate(mesh.components):
        tri = mesh.triangles[mesh.triangle_component == ci]
        used, inv = np.unique(tri, return_inverse=True)
        comps.append(
            {
                "name": comp.name,
                "kind": comp.kind,
                "parent": comp.parent,
                "source": comp.source,
                "closed": comp.closed,
                "representation": comp.representation,
                "tags": dict(comp.tags),
                "n_vertices": len(used),
                "n_triangles": len(tri),
                "positions": _b64(mesh.vertices[used].astype("<f4")),
                "indices": _b64(inv.reshape(-1).astype("<u4")),
            }
        )
    return {
        "format": PAYLOAD_FORMAT,
        "units": mesh.units,
        "frame": {
            "name": mesh.frame,
            "axes": FRAME_AXES,
            "to_three_js": _mat4_colmajor(GLTF_FROM_STRUCTURAL),
            "to_three_js_note": "column-major Matrix4 (three.js fromArray order) mapping "
            "structural coordinates to three.js/glTF axes: X=-y, Y=z, Z=-x",
        },
        "mesh_sha256": mesh.sha256(),
        "components": comps,
        "markers": [
            {
                "name": m.name,
                "kind": m.kind,
                "position": list(m.position),
                "source": m.source,
                "data": dict(m.data),
            }
            for m in mesh.markers
        ],
        "lines": [
            {
                "name": ln.name,
                "kind": ln.kind,
                "component": ln.component,
                "source": ln.source,
                "points": [[float(c) for c in p] for p in ln.points],
            }
            for ln in mesh.lines
        ],
        "warnings": list(mesh.warnings),
    }


def payload_sha256(payload: dict[str, Any]) -> str:
    """SHA-256 of the payload's canonical JSON text (sorted keys, compact separators)."""
    txt = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(txt.encode()).hexdigest()


# ----------------------------------------------------------------------------------------
# dispatcher
# ----------------------------------------------------------------------------------------
def export_mesh(mesh: Mesh, path: str | Path, fmt: str | None = None) -> Path:
    """Write ``mesh`` to ``path``; format from ``fmt`` or the suffix (stl, obj, glb, json)."""
    p = Path(path)
    f = (fmt or p.suffix.lstrip(".")).lower()
    if f == "stl":
        p.write_bytes(stl_bytes(mesh))
    elif f == "obj":
        p.write_text(obj_text(mesh), encoding="utf-8")
    elif f == "glb":
        p.write_bytes(glb_bytes(mesh))
    elif f == "json":
        p.write_text(
            json.dumps(mesh_payload(mesh), sort_keys=True, separators=(",", ":")),
            encoding="utf-8",
        )
    else:
        raise ValueError(f"unsupported mesh format {f!r} (stl, obj, glb, json; STEP: geometry.cad)")
    return p
