"""R3-B3 (glTF instancing budget) adversarial files, written by the round-3 verifier.

The importer's budget (``Limits.max_gltf_triangles_per_byte`` = 1.5,
``gltf_triangle_budget_floor`` = 1 M) caps the produced triangles at max(1 M, 1.5 × bytes
present), up to ``max_triangles``. These files stay **under** the budget and measure what an
accepted file costs end to end. Each case runs through round 2's child probe
(``gltf_fuzz.run_case``: ``python -I`` subprocess, RSS watchdog, wall limit).

The cheapest conforming encodings of a stored triangle (glTF 2.0 §3.7.2.1, §5.24 accessors):
- TRIANGLE_STRIP with UNSIGNED_BYTE indices: 1 B per triangle (each index after the second
  adds one triangle);
- TRIANGLES with UNSIGNED_BYTE indices: 3 B;
- node instancing and primitives that share accessors: a few JSON bytes per copy.

Families:
- ``pad`` — instancing of a 40 000-triangle sphere up to the budget, with the "bytes present"
  raised by an unused BIN tail (zeros).
- ``strip_ubyte`` — one TRIANGLE_STRIP primitive with UNSIGNED_BYTE indices cycling over 255
  vertices: no instancing at all.
- ``tri_ubyte`` — TRIANGLES with UNSIGNED_BYTE indices: no instancing.
- ``prims`` — one mesh whose primitives all share one accessor pair.
- ``deep`` — depth-63 node chains, each node instancing the mesh.
- ``ext`` — Draco / meshopt, required and optional.

Usage: python gltf_r3.py <outdir> [names...]
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "r2" / "tools"))
import gltf_fuzz as G

BUDGET_PER_BYTE, FLOOR = 1.5, 1_000_000


def _doc(n_nodes: int, n_prims: int, vbytes: int, tbytes: int, nv: int, nidx: int,
         icomp: int = 5125, mode: int = 4, blob_len: int = 0, chain: int = 0) -> dict:  # fmt: skip
    prim = {"attributes": {"POSITION": 0}, "indices": 1, "mode": mode}
    if chain:
        nodes, roots = [], []
        for c in range(n_nodes // chain):
            base = len(nodes)
            roots.append(base)
            for k in range(chain):
                nd = {"mesh": 0, "translation": [0.0, 0.0, 0.01]}
                if k < chain - 1:
                    nd["children"] = [base + k + 1]
                nodes.append(nd)
            nodes[base]["translation"] = [3.0 * c, 0.0, 0.0]
    else:
        nodes = [{"mesh": 0, "translation": [3.0 * i, 0, 0]} for i in range(n_nodes)]
        roots = list(range(n_nodes))
    return {
        "asset": {"version": "2.0"},
        "scenes": [{"nodes": roots}],
        "nodes": nodes,
        "meshes": [{"primitives": [prim] * n_prims}],
        "buffers": [{"byteLength": blob_len}],
        "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": vbytes},
                        {"buffer": 0, "byteOffset": vbytes, "byteLength": tbytes}],
        "accessors": [{"bufferView": 0, "componentType": 5126, "count": nv, "type": "VEC3",
                       "min": [-1.0, -1.0, -1.0], "max": [1.0, 1.0, 1.0]},
                      {"bufferView": 1, "componentType": icomp, "count": nidx, "type": "SCALAR"}],
    }  # fmt: skip


def _sphere_glb(file_mb: float, n_nodes: int | None, n_prims: int = 1, chain: int = 0):
    v, t = G._grid_sphere(200, 101)  # 20 002 vertices, 40 000 triangles
    core = v.tobytes() + t.tobytes()
    target = int(file_mb * 2**20)
    pad = max(0, target - len(core) - 4096)
    blob = core + b"\0" * pad
    present = len(blob) + 4096  # approx. file size; the exact budget is computed below
    if n_nodes is None:  # as many instances as the budget allows
        budget = max(FLOOR, BUDGET_PER_BYTE * present)
        n_nodes = int(budget // (40000 * n_prims)) - 1
        if chain:
            n_nodes -= n_nodes % chain
    d = _doc(n_nodes, n_prims, v.nbytes, t.nbytes, len(v), t.size, blob_len=len(blob), chain=chain)
    data = G.glb_bytes(d, blob)
    return data, n_nodes * n_prims * 40000


def _ring(nv: int) -> np.ndarray:
    a = np.linspace(0, 2 * np.pi, nv, endpoint=False)
    return np.c_[np.cos(a), np.sin(a), 0.1 * np.sin(3 * a)].astype("<f4")


def _strip_glb(file_mb: float, mode: int):
    v = _ring(255)
    target = int(file_mb * 2**20) - 4096 - v.nbytes
    if mode == 5:  # strip: 1 B per triangle; the sequence 0..254 repeated has no repeated vertex
        n = target
    else:  # triangles: 3 B per triangle (i, i+1, i+3) mod 255
        n = target // 3 * 3
    if mode == 5:
        idx = (np.arange(n) % 255).astype("u1")
    else:
        k = np.arange(n // 3)
        idx = np.stack([k % 255, (k + 1) % 255, (k + 3) % 255], axis=1).astype("u1").ravel()
    ib = idx.tobytes()
    blob = v.tobytes() + ib
    d = _doc(1, 1, v.nbytes, len(ib), len(v), len(idx), icomp=5121, mode=mode, blob_len=len(blob))
    tris = n - 2 if mode == 5 else n // 3
    return G.glb_bytes(d, blob), tris


def _ext_glb(name: str, required: bool):
    d = G.base_doc()
    d["extensionsUsed"] = [name]
    if required:
        d["extensionsRequired"] = [name]
    d["meshes"][0]["primitives"][0]["extensions"] = {
        name: {"bufferView": 0, "attributes": {"POSITION": 0}}
    }
    return G.glb_bytes(d, G.base_blob())


def cases() -> list[tuple[G.Case, int]]:
    out: list[tuple[G.Case, int]] = []

    def add(name, data, tris, ext="glb"):
        out.append((G.Case("R3B3", name, data, ext), tris))

    for mb in (0.72, 1.0, 1.5, 2.0, 4.0):
        add(f"pad_{mb}MB_max_instances", *_sphere_glb(mb, None))
    add("pad_2.0MB_prims_max", *_sphere_glb(2.0, None, n_prims=5))
    add("deep63_2.0MB_max", *_sphere_glb(2.0, None, chain=63))
    for mb in (0.5, 1.0, 2.0):
        add(f"strip_ubyte_{mb}MB", *_strip_glb(mb, 5))
        add(f"tri_ubyte_{mb}MB", *_strip_glb(mb, 4))
    for ext in ("KHR_draco_mesh_compression", "EXT_meshopt_compression"):
        for req in (True, False):
            add(f"ext_{ext}_{'req' if req else 'opt'}", _ext_glb(ext, req), 8)
    return out


if __name__ == "__main__":
    work = Path(sys.argv[1])
    work.mkdir(parents=True, exist_ok=True)
    want = set(sys.argv[2:])
    for case, tris in cases():
        if want and case.name not in want:
            continue
        row = G.run_case(case, work, timeout=90.0, rss_limit_mb=2500.0)
        row["tris"] = tris
        row["B_per_tri"] = row["rss_mb"] * 2**20 / tris if tris and row["outcome"] == "ok" else None
        print(json.dumps(row), flush=True)
