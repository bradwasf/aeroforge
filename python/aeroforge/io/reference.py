"""Tier-2 import: CAD and mesh files as **reference geometry** (D-043).

STL (ASCII and binary), OBJ, glTF 2.0 (``.gltf`` + buffers, ``.glb``) and — with the ``cad``
extra (OCP) — STEP and IGES are read into a triangle :class:`~aeroforge.geometry.mesh.Mesh`
in the structural frame (metres) and attached to a model as
``geometry.reference_geometry[<id>]``. They are shown in the 3-D view and give wetted area,
volume and (closed solids, uniform density) inertia, and can be compared with the
parametric model. They are **never** converted into aerodynamic surfaces.

Units and frames
    STL and OBJ carry neither: ``units=`` is required; the axes are taken as the structural
    frame unless ``frame="y_up"`` (reported as assumed either way). glTF is metres, +Y up,
    asset front facing +Z by specification [GLTF2 §3.4], so ``r_struct = R r`` with
    x_s = −z, y_s = −x, z_s = y (a proper rotation). STEP and IGES declare their length unit;
    OCP converts to metres and the axes are taken as structural (assumed).

Safety
    Size/count limits on every reader; glTF buffers must be ``data:`` URIs or files inside
    the import directory (no network, no ``..`` escapes unless ``allow_outside_paths``);
    glTF extensions that change geometry decoding (Draco, meshopt) are refused; nothing is
    executed. STEP/IGES are read by OCP in an isolated child process
    (:mod:`aeroforge.io._cad_worker`) with a time limit: OpenCASCADE's readers can crash on
    malformed files, and a crash there only fails the import.

Formats: STL and OBJ per [LOC-STL], [OBJ-SPEC]; glTF 2.0 per [GLTF2]; STEP (ISO 10303-21) and
IGES through OCP/OpenCASCADE [OCCT-EXC] (SOURCES.md).
"""

from __future__ import annotations

import base64
import json
import math
import re
import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from aeroforge.geometry.mesh import Component, Mesh, MeshBuilder
from aeroforge.io.common import IdAllocator, ImportOptions, ImportResult, length_factor
from aeroforge.io.report import FrameRecord, ImportReport, Provenance, ReferencedFile, UnitsRecord
from aeroforge.io.safety import (
    GeometryImportError,
    LimitExceededError,
    UnsafeInputError,
    file_sha256,
    read_limited,
    resolve_reference,
)
from aeroforge.model import Aircraft

__all__ = [
    "GLTF_TO_STRUCTURAL",
    "IMPORTER",
    "MeshComparison",
    "ReferenceProperties",
    "compare_with_model",
    "import_reference",
    "mesh_inertia",
    "reference_properties",
    "slice_wing_sections",
]

IMPORTER = "aeroforge.io.reference/1"
GLTF_TO_STRUCTURAL = np.array([[0.0, 0.0, -1.0], [-1.0, 0.0, 0.0], [0.0, 1.0, 0.0]])
"""Rows: structural x = −z_gltf (aft = away from the asset front), y = −x_gltf (right),
z = y_gltf (up)."""


# ----------------------------------------------------------------------------------------
# readers → (vertices (n,3) float64 in source units/axes, triangles (m,3) int64, notes)
# ----------------------------------------------------------------------------------------
def _weld(v: np.ndarray, tri: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Merge bit-identical vertices (STL repeats them per facet)."""
    if len(v) == 0:
        return v, tri
    uniq, inv = np.unique(v, axis=0, return_inverse=True)
    return uniq, inv.reshape(-1)[tri]


def _check_counts(nv: int, nt: int, lim: Any, src: str) -> None:
    if nv > lim.max_vertices:
        raise LimitExceededError(f"{src}: more than {lim.max_vertices} vertices")
    if nt > lim.max_triangles:
        raise LimitExceededError(f"{src}: more than {lim.max_triangles} triangles")


def read_stl(data: bytes, src: str, lim: Any) -> tuple[np.ndarray, np.ndarray, str]:
    if len(data) >= 84:
        (n,) = struct.unpack_from("<I", data, 80)
        if 84 + 50 * n == len(data):
            _check_counts(3 * n, n, lim, src)
            rec = np.frombuffer(
                data,
                dtype=np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")]),
                count=n,
                offset=84,
            )
            v = rec["v"].reshape(-1, 3).astype(np.float64)
            if not np.all(np.isfinite(v)):
                raise GeometryImportError(f"{src}: non-finite vertex coordinate")
            tri = np.arange(3 * n, dtype=np.int64).reshape(-1, 3)
            v, tri = _weld(v, tri)
            return v, tri, "binary"
    try:
        text = data.decode("ascii")
    except UnicodeDecodeError:
        raise GeometryImportError(
            f"{src}: not an ASCII STL, and the size does not match a binary STL"
        ) from None
    if not text.lstrip().lower().startswith("solid"):
        raise GeometryImportError(f"{src}: not an STL file (no 'solid' header, size not binary)")
    nums = re.findall(r"^\s*vertex\s+(\S+)\s+(\S+)\s+(\S+)\s*$", text, re.MULTILINE | re.IGNORECASE)
    if len(nums) % 3 or not nums:
        raise GeometryImportError(
            f"{src}: ASCII STL has {len(nums)} vertex lines (not a positive multiple of 3)"
        )
    _check_counts(len(nums), len(nums) // 3, lim, src)
    try:
        v = np.array(nums, dtype=float)
    except ValueError:
        raise GeometryImportError(f"{src}: non-numeric vertex coordinate") from None
    if not np.all(np.isfinite(v)):
        raise GeometryImportError(f"{src}: non-finite vertex coordinate")
    nfacets = len(re.findall(r"^\s*facet\b", text, re.MULTILINE | re.IGNORECASE))
    if nfacets != len(nums) // 3:
        raise GeometryImportError(
            f"{src}: {nfacets} facets but {len(nums)} vertices (truncated or not triangles)"
        )
    tri = np.arange(len(v), dtype=np.int64).reshape(-1, 3)
    v, tri = _weld(v, tri)
    return v, tri, "ascii"


def read_obj(
    data: bytes, src: str, lim: Any, rep: ImportReport
) -> tuple[np.ndarray, np.ndarray, str]:
    text = data.decode("utf-8", errors="replace")
    verts: list[tuple[float, float, float]] = []
    tris: list[tuple[int, int, int]] = []
    ignored: dict[str, int] = {}
    lines = text.splitlines()
    if len(lines) > lim.max_lines:
        raise LimitExceededError(f"{src}: more than {lim.max_lines} lines")
    pending, start = "", 0
    for no, raw in enumerate(lines, 1):
        # a backslash at the end of a line continues it on the next line [OBJ-SPEC]
        body = raw.rstrip()
        if body.endswith("\\"):
            pending, start = pending + body[:-1] + " ", start or no
            if len(pending) > lim.max_line_length:
                raise LimitExceededError(
                    f"{src}:{start}: continued line longer than {lim.max_line_length}"
                )
            continue
        if pending:
            raw, no, pending, start = pending + raw, start, "", 0
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        parts = line.split()
        key = parts[0]
        if key == "v":
            if len(parts) < 4:
                raise GeometryImportError(f"{src}:{no}: vertex needs x y z")
            try:
                xyz = (float(parts[1]), float(parts[2]), float(parts[3]))
            except ValueError:
                raise GeometryImportError(f"{src}:{no}: non-numeric vertex") from None
            if not all(math.isfinite(c) for c in xyz):
                raise GeometryImportError(f"{src}:{no}: non-finite vertex")
            verts.append(xyz)
            if len(verts) > lim.max_vertices:
                raise LimitExceededError(f"{src}: more than {lim.max_vertices} vertices")
        elif key == "f":
            if len(parts) < 4:
                raise GeometryImportError(f"{src}:{no}: face needs at least 3 vertices")
            idx = []
            for p in parts[1:]:
                try:
                    i = int(p.split("/")[0])
                except ValueError:
                    raise GeometryImportError(f"{src}:{no}: bad face index {p!r}") from None
                # 1-based; negative = relative to the vertices read so far [OBJ-SPEC]
                i = i - 1 if i > 0 else len(verts) + i
                if not 0 <= i < len(verts):
                    raise GeometryImportError(f"{src}:{no}: face index {p!r} out of range")
                idx.append(i)
            for k in range(1, len(idx) - 1):
                tris.append((idx[0], idx[k], idx[k + 1]))
            if len(tris) > lim.max_triangles:
                raise LimitExceededError(f"{src}: more than {lim.max_triangles} triangles")
        else:
            ignored[key] = ignored.get(key, 0) + 1
    for key, n in sorted(ignored.items()):
        if key in ("vt", "vn", "s", "o", "g", "usemtl", "mtllib", "vp"):
            rep.dropped(
                f"OBJ '{key}' records ({n})",
                src,
                "texture/normal/grouping/material data is not needed for reference geometry",
            )
        else:
            rep.unsupported(
                f"OBJ '{key}' records ({n})",
                src,
                "not a triangle/polygon face; ignored (lines, points, curves and surfaces are not imported)",
            )
    if not tris:
        raise GeometryImportError(f"{src}: no faces")
    return np.array(verts, dtype=float), np.array(tris, dtype=np.int64), "obj"


_GLTF_CT = {
    5120: ("i1", 1),
    5121: ("u1", 1),
    5122: ("<i2", 2),
    5123: ("<u2", 2),
    5125: ("<u4", 4),
    5126: ("<f4", 4),
}
_GLTF_NC = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}


def _node_matrix(node: dict[str, Any]) -> np.ndarray:
    if "matrix" in node:
        m = np.array(node["matrix"], dtype=float)
        if m.shape != (16,) or not np.all(np.isfinite(m)):
            raise GeometryImportError("glTF node matrix must be 16 finite numbers")
        return m.reshape(4, 4).T  # column-major
    t = np.array(node.get("translation", [0, 0, 0]), dtype=float)
    q = np.array(node.get("rotation", [0, 0, 0, 1]), dtype=float)
    s = np.array(node.get("scale", [1, 1, 1]), dtype=float)
    if (
        t.shape != (3,)
        or q.shape != (4,)
        or s.shape != (3,)
        or not (np.all(np.isfinite(t)) and np.all(np.isfinite(q)) and np.all(np.isfinite(s)))
    ):
        raise GeometryImportError("glTF node TRS must be finite vec3/quat/vec3")
    qn = float(np.linalg.norm(q))
    if qn == 0:
        raise GeometryImportError("glTF node rotation quaternion is zero")
    x, y, z, w = q / qn
    R = np.array([
        [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
        [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
        [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
    ])  # fmt: skip
    M = np.eye(4)
    M[:3, :3] = R @ np.diag(s)
    M[:3, 3] = t
    return M


def read_gltf(
    path: Path,
    data: bytes,
    src: str,
    opts: ImportOptions,
    rep: ImportReport,
    refs: list[ReferencedFile],
) -> tuple[np.ndarray, np.ndarray, str]:
    lim = opts.limits
    bin_chunk: bytes | None = None
    if data[:4] == b"glTF":
        if len(data) < 20:
            raise GeometryImportError(f"{src}: truncated GLB header")
        _magic, version, length = struct.unpack_from("<4sII", data, 0)
        if version != 2:
            raise GeometryImportError(f"{src}: GLB version {version} (only glTF 2.0)")
        if length != len(data):
            raise GeometryImportError(f"{src}: GLB length field {length} ≠ file size {len(data)}")
        off = 12
        json_bytes = None
        while off + 8 <= len(data):
            clen, ctype = struct.unpack_from("<II", data, off)
            if off + 8 + clen > len(data):
                raise GeometryImportError(f"{src}: GLB chunk runs past the end of the file")
            chunk = data[off + 8 : off + 8 + clen]
            if ctype == 0x4E4F534A and json_bytes is None:
                json_bytes = chunk
            elif ctype == 0x004E4942 and bin_chunk is None:
                bin_chunk = chunk
            off += 8 + clen
        if json_bytes is None:
            raise GeometryImportError(f"{src}: GLB without a JSON chunk")
        kind = "glb"
    else:
        json_bytes = data
        kind = "gltf"
    try:
        g = json.loads(json_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as e:
        raise GeometryImportError(f"{src}: invalid glTF JSON ({type(e).__name__})") from None
    if not isinstance(g, dict):
        raise GeometryImportError(f"{src}: glTF JSON is not an object")
    ver = str((g.get("asset") or {}).get("version", ""))
    if not ver.startswith("2."):
        raise GeometryImportError(f"{src}: glTF asset version {ver!r} (only 2.x)")
    req = g.get("extensionsRequired") or []
    if req:
        raise GeometryImportError(
            f"{src}: glTF requires extensions {req} (compressed or non-core geometry is not supported)"
        )
    for ext in g.get("extensionsUsed") or []:
        rep.dropped(f"glTF extension {ext}", src, "optional extension ignored")
    buffers: list[bytes] = []
    for i, b in enumerate(g.get("buffers") or []):
        uri = b.get("uri")
        if uri is None:
            if bin_chunk is None or i != 0:
                raise GeometryImportError(
                    f"{src}: buffer {i} has no uri and there is no GLB binary chunk"
                )
            buffers.append(bin_chunk)
            continue
        if uri.startswith("data:"):
            m = re.match(
                r"data:(application/octet-stream|application/gltf-buffer);base64,(.*)$",
                uri,
                re.DOTALL,
            )
            if not m:
                raise UnsafeInputError(
                    f"{src}: buffer {i}: only base64 application/octet-stream data URIs are accepted"
                )
            if len(m.group(2)) > 4 * lim.max_binary_bytes // 3 + 4:
                raise LimitExceededError(f"{src}: buffer {i} data URI too large")
            try:
                buffers.append(base64.b64decode(m.group(2), validate=True))
            except ValueError:
                raise GeometryImportError(f"{src}: buffer {i}: invalid base64") from None
            continue
        from urllib.parse import unquote

        bp = resolve_reference(path.parent, unquote(uri), allow_outside=opts.allow_outside_paths)
        if not bp.is_file():
            raise GeometryImportError(f"{src}: buffer {i} file {uri!r} not found")
        bd = read_limited(bp, lim.max_binary_bytes)
        refs.append(ReferencedFile(uri, str(bp), file_sha256(bd), f"{src} buffers[{i}]"))
        buffers.append(bd)
    for i, b in enumerate(g.get("buffers") or []):
        if len(buffers[i]) < int(b.get("byteLength", 0)):
            raise GeometryImportError(f"{src}: buffer {i} shorter than its byteLength")
    views = g.get("bufferViews") or []
    accessors = g.get("accessors") or []

    def accessor(ai: int, want: tuple[str, ...]) -> np.ndarray:
        if not (isinstance(ai, int) and 0 <= ai < len(accessors)):
            raise GeometryImportError(f"{src}: accessor index {ai!r} out of range")
        a = accessors[ai]
        if "sparse" in a:
            raise GeometryImportError(f"{src}: sparse accessors are not supported")
        if a.get("type") not in want:
            raise GeometryImportError(
                f"{src}: accessor {ai} type {a.get('type')!r}, expected {want}"
            )
        ct = a.get("componentType")
        if ct not in _GLTF_CT:
            raise GeometryImportError(f"{src}: accessor {ai} componentType {ct!r}")
        dt, size = _GLTF_CT[ct]
        nc = _GLTF_NC[a["type"]]
        count = int(a.get("count", 0))
        if count < 0 or count > max(lim.max_vertices, 3 * lim.max_triangles):
            raise LimitExceededError(f"{src}: accessor {ai} count {count}")
        vi = a.get("bufferView")
        if vi is None:
            return np.zeros((count, nc))
        if not (isinstance(vi, int) and 0 <= vi < len(views)):
            raise GeometryImportError(f"{src}: bufferView {vi!r} out of range")
        v = views[vi]
        bi = v.get("buffer")
        if not (isinstance(bi, int) and 0 <= bi < len(buffers)):
            raise GeometryImportError(f"{src}: buffer {bi!r} out of range")
        buf = buffers[bi]
        start = int(v.get("byteOffset", 0)) + int(a.get("byteOffset", 0))
        stride = int(v.get("byteStride", 0)) or nc * size
        vend = int(v.get("byteOffset", 0)) + int(v.get("byteLength", 0))
        need = start + (count - 1) * stride + nc * size if count else start
        if start < 0 or stride < nc * size or need > vend or vend > len(buf):
            raise GeometryImportError(f"{src}: accessor {ai} exceeds its buffer view")
        if count == 0:
            return np.zeros((0, nc))
        arr = np.ndarray(
            (count, nc), dtype=np.dtype(dt), buffer=buf, offset=start, strides=(stride, size)
        )
        out = np.array(arr, dtype=np.float64 if dt == "<f4" else np.int64)
        if dt == "<f4" and not np.all(np.isfinite(out)):
            raise GeometryImportError(f"{src}: non-finite vertex data")
        return out

    nodes = g.get("nodes") or []
    if len(nodes) > lim.max_gltf_nodes:
        raise LimitExceededError(f"{src}: more than {lim.max_gltf_nodes} nodes")
    meshes = g.get("meshes") or []
    scenes = g.get("scenes") or []
    if scenes:
        si = g.get("scene", 0)
        if not (isinstance(si, int) and 0 <= si < len(scenes)):
            raise GeometryImportError(f"{src}: scene index {si!r} out of range")
        roots = scenes[si].get("nodes") or []
    else:
        children = {c for n in nodes for c in (n.get("children") or [])}
        roots = [i for i in range(len(nodes)) if i not in children]
    allv: list[np.ndarray] = []
    allt: list[np.ndarray] = []
    nv = nt = 0
    skipped: dict[int, int] = {}

    def visit(ni: int, parent: np.ndarray, path_: tuple[int, ...]) -> None:
        nonlocal nv, nt
        if not (isinstance(ni, int) and 0 <= ni < len(nodes)):
            raise GeometryImportError(f"{src}: node index {ni!r} out of range")
        if ni in path_:
            raise GeometryImportError(f"{src}: node cycle through node {ni}")
        if len(path_) >= lim.max_gltf_depth:
            raise LimitExceededError(f"{src}: node hierarchy deeper than {lim.max_gltf_depth}")
        node = nodes[ni]
        M = parent @ _node_matrix(node)
        mi = node.get("mesh")
        if mi is not None:
            if not (isinstance(mi, int) and 0 <= mi < len(meshes)):
                raise GeometryImportError(f"{src}: mesh index {mi!r} out of range")
            for prim in meshes[mi].get("primitives") or []:
                mode = prim.get("mode", 4)
                if mode not in (4, 5, 6):
                    skipped[mode] = skipped.get(mode, 0) + 1
                    continue
                pos = accessor(prim.get("attributes", {}).get("POSITION", -1), ("VEC3",))
                if "indices" in prim:
                    idx = accessor(prim["indices"], ("SCALAR",)).reshape(-1).astype(np.int64)
                else:
                    idx = np.arange(len(pos), dtype=np.int64)
                if len(idx) and (idx.min() < 0 or idx.max() >= len(pos)):
                    raise GeometryImportError(f"{src}: index out of range in mesh {mi}")
                if mode == 4:
                    if len(idx) % 3:
                        raise GeometryImportError(
                            f"{src}: TRIANGLES index count {len(idx)} not a multiple of 3"
                        )
                    tri = idx.reshape(-1, 3)
                elif mode == 5:
                    tri = np.array(
                        [
                            (idx[i], idx[i + 1], idx[i + 2])
                            if i % 2 == 0
                            else (idx[i + 1], idx[i], idx[i + 2])
                            for i in range(len(idx) - 2)
                        ],
                        dtype=np.int64,
                    ).reshape(-1, 3)
                else:
                    tri = np.array(
                        [(idx[0], idx[i], idx[i + 1]) for i in range(1, len(idx) - 1)],
                        dtype=np.int64,
                    ).reshape(-1, 3)
                p = pos @ M[:3, :3].T + M[:3, 3]
                if np.linalg.det(M[:3, :3]) < 0:
                    tri = tri[:, ::-1]
                allv.append(p)
                allt.append(tri + nv)
                nv += len(p)
                nt += len(tri)
                _check_counts(nv, nt, lim, src)
        for c in node.get("children") or []:
            visit(c, M, (*path_, ni))

    for r in roots:
        visit(r, np.eye(4), ())
    for mode, n in skipped.items():
        rep.unsupported(
            f"glTF primitives with mode {mode} ({n})", src, "points/lines are not surfaces; ignored"
        )
    if not allt:
        raise GeometryImportError(f"{src}: no triangle geometry in the default scene")
    v = np.vstack(allv)
    t = np.vstack(allt)
    v, t = _weld(v, t)
    rep.dropped("glTF materials, textures, animations, cameras", src, "not geometry")
    return v, t, kind


_CAD_UNIT_NAMES = {
    "m": "m", "metre": "m", "meter": "m", "mm": "mm", "millimetre": "mm", "millimeter": "mm",
    "cm": "cm", "centimetre": "cm", "centimeter": "cm", "km": "km", "kilometre": "km",
    "in": "in", "inch": "in", "ft": "ft", "foot": "ft",
}  # fmt: skip
"""File-unit names reported by OCP (STEP unit names, IGES global-section unit names)."""


def read_cad(
    path: Path, fmt: str, src: str, opts: ImportOptions, rep: ImportReport
) -> tuple[np.ndarray, np.ndarray, str, dict[str, Any]]:
    """STEP/IGES via OCP in an isolated child process (see :mod:`aeroforge.io._cad_worker`):
    read, tessellate, weld. Returns vertices in metres."""
    import subprocess
    import sys
    import tempfile

    from aeroforge.geometry.cad import cad_available

    if not cad_available():
        raise GeometryImportError(
            f"{src}: {fmt.upper()} import needs the optional 'cad' extra (OCP): uv sync --extra cad"
        )
    lim = opts.limits
    with tempfile.TemporaryDirectory(prefix="aeroforge-cad-") as td:
        out = Path(td) / "mesh.npz"
        cmd = [
            sys.executable,
            "-I",
            "-m",
            "aeroforge.io._cad_worker",
            fmt,
            str(path.resolve()),
            str(out),
            str(lim.max_vertices),
            str(lim.max_triangles),
        ]
        try:
            proc = subprocess.run(
                cmd, cwd=td, capture_output=True, timeout=lim.cad_timeout_s, check=False
            )
        except subprocess.TimeoutExpired:
            raise LimitExceededError(
                f"{src}: reading the {fmt.upper()} file took longer than {lim.cad_timeout_s:g} s (Limits.cad_timeout_s)"
            ) from None
        meta_path = Path(str(out) + ".json")
        if proc.returncode < 0 or not meta_path.is_file():
            how = (
                f"signal {-proc.returncode}"
                if proc.returncode < 0
                else f"exit status {proc.returncode}"
            )
            raise GeometryImportError(
                f"{src}: the OCP {fmt.upper()} reader failed ({how}); the file is malformed or not supported"
            )
        meta = json.loads(meta_path.read_text())
        if not meta.get("ok"):
            raise GeometryImportError(f"{src}: {meta.get('error', 'OCP read failed')}")
        with np.load(out, allow_pickle=False) as z:
            v, t = np.array(z["vertices"], dtype=float), np.array(z["triangles"], dtype=np.int64)
    extra = dict(meta["extra"])
    _check_counts(len(v), len(t), lim, src)
    if len(t) and (t.min() < 0 or t.max() >= len(v)):
        raise GeometryImportError(f"{src}: tessellation returned invalid indices")
    rep.mapped(
        f"{fmt.upper()} tessellation", src,
        msg=f"OCP BRepMesh in an isolated process, linear deflection {extra['tessellation_deflection']:.3g} m (1e-3 of the bounding-box diagonal), angular 0.35 rad",
    )  # fmt: skip
    return v, t, fmt, extra


# ----------------------------------------------------------------------------------------
# properties
# ----------------------------------------------------------------------------------------
@dataclass(frozen=True)
class ReferenceProperties:
    """Integral properties of a reference mesh (structural frame, SI)."""

    area: float
    """Wetted (surface) area, m²."""
    volume: float | None
    """Enclosed volume, m³ (None unless watertight)."""
    watertight: bool
    boundary_edges: int
    nonmanifold_edges: int
    inconsistent_edges: int
    degenerate_triangles: int
    bounds_min: tuple[float, float, float]
    bounds_max: tuple[float, float, float]
    centroid: tuple[float, float, float] | None = None
    """Volume centroid, m (closed solids)."""
    mass: float | None = None
    inertia_cg: tuple[float, float, float, float, float, float] | None = None
    """``(Ixx, Iyy, Izz, Ixy, Ixz, Iyz)`` about the centroid, kg·m², uniform density;
    products are ``∫ x y dm`` (AeroForge ``InertiaTensor`` convention)."""
    notes: tuple[str, ...] = ()


def mesh_inertia(mesh: Mesh, mass: float) -> tuple[np.ndarray, np.ndarray, float]:
    """Centroid, inertia tensor about it (3×3, ``I = ∫(r²1 − r rᵀ) dm``) and volume of a
    closed, outward-oriented triangle mesh of uniform density, by signed tetrahedra from the
    vertex centroid: ``∫ x_i x_j dV = V_t/20 (Σ_k a_ki a_kj + s_i s_j)`` over the four
    vertices ``a_k`` (one at the origin) with ``s = Σ a_k`` (exact for polyhedra)."""
    v = mesh.vertices
    o = v.mean(axis=0)
    a, b, c = (v[mesh.triangles[:, k]] - o for k in range(3))
    vt = np.einsum("ij,ij->i", a, np.cross(b, c)) / 6.0
    V = float(vt.sum())
    if not V > 0:
        raise GeometryImportError("mesh volume is not positive (open or inward-oriented surface)")
    s = a + b + c
    cen = (vt[:, None] * s).sum(axis=0) / (4.0 * V)
    S = (
        np.einsum("t,ti,tj->ij", vt, a, a)
        + np.einsum("t,ti,tj->ij", vt, b, b)
        + np.einsum("t,ti,tj->ij", vt, c, c)
        + np.einsum("t,ti,tj->ij", vt, s, s)
    )
    S /= 20.0  # ∫ x_i x_j dV about o
    S_cg = S - V * np.outer(cen, cen)
    rho = mass / V
    J = rho * S_cg
    inertia = np.trace(J) * np.eye(3) - J
    return cen + o, inertia, V


def reference_properties(mesh: Mesh, mass: float | None = None) -> ReferenceProperties:
    topo = mesh.topology()
    lo, hi = mesh.bounds() or (np.zeros(3), np.zeros(3))
    notes = []
    vol = cen = inert = None
    if topo.watertight:
        V = mesh.volume()
        if V > 0:
            vol = V
            if mass is not None:
                c, inertia, _ = mesh_inertia(mesh, mass)
                cen = tuple(float(x) for x in c)
                inert = tuple(
                    float(x) + 0.0
                    for x in (
                        inertia[0, 0],
                        inertia[1, 1],
                        inertia[2, 2],
                        -inertia[0, 1],
                        -inertia[0, 2],
                        -inertia[1, 2],
                    )
                )
            else:
                c, _I, _ = mesh_inertia(mesh, 1.0)
                cen = tuple(float(x) for x in c)
        else:
            notes.append(
                "closed surface with non-positive volume (inward-facing triangles): volume not reported"
            )
    else:
        notes.append(
            f"not watertight ({topo.boundary_edges} boundary, {topo.nonmanifold_edges} non-manifold, "
            f"{topo.inconsistent_edges} inconsistently oriented edges, {topo.degenerate_triangles} degenerate triangles): "
            "area only; no volume or inertia"
        )
    return ReferenceProperties(
        area=float(mesh.area()), volume=vol, watertight=topo.watertight,
        boundary_edges=topo.boundary_edges, nonmanifold_edges=topo.nonmanifold_edges,
        inconsistent_edges=topo.inconsistent_edges, degenerate_triangles=topo.degenerate_triangles,
        bounds_min=tuple(float(x) for x in lo), bounds_max=tuple(float(x) for x in hi),
        centroid=cen, mass=mass if inert is not None else None, inertia_cg=inert, notes=tuple(notes),
    )  # fmt: skip


@dataclass(frozen=True)
class MeshComparison:
    """Overlay statistics of a reference mesh against the parametric model's loft."""

    max_distance: float
    """Largest distance from a reference vertex to the nearest loft vertex, m."""
    rms_distance: float
    p95_distance: float
    area_reference: float
    area_model: float
    volume_reference: float | None
    volume_model: float | None
    bounds_reference: tuple[tuple[float, ...], tuple[float, ...]]
    bounds_model: tuple[tuple[float, ...], tuple[float, ...]]
    notes: tuple[str, ...] = field(default_factory=tuple)


def compare_with_model(ref: Mesh, model: Aircraft) -> MeshComparison:
    """Compare a reference mesh with the model's lofted mesh (vertex-to-nearest-vertex
    distances; the loft is dense enough that this bounds the surface distance from above by
    the loft vertex spacing)."""
    from scipy.spatial import cKDTree

    from aeroforge.geometry import build_mesh

    lm = build_mesh(model)
    tree = cKDTree(lm.vertices)
    d, _ = tree.query(ref.vertices)
    lt, rt = lm.topology(), ref.topology()
    rb, mb = ref.bounds(), lm.bounds()
    return MeshComparison(
        max_distance=float(d.max()), rms_distance=float(np.sqrt(np.mean(d**2))), p95_distance=float(np.percentile(d, 95)),
        area_reference=float(ref.area()), area_model=float(lm.area()),
        volume_reference=float(ref.volume()) if rt.watertight else None,
        volume_model=float(lm.volume()) if lt.watertight else None,
        bounds_reference=(tuple(rb[0]), tuple(rb[1])) if rb else ((), ()),
        bounds_model=(tuple(mb[0]), tuple(mb[1])) if mb else ((), ()),
        notes=("distances are vertex-to-nearest-loft-vertex (upper bound of the surface distance up to the loft spacing)",),
    )  # fmt: skip


def slice_wing_sections(mesh: Mesh, stations: Any, **_: Any) -> Any:
    """EXPERIMENTAL extension point (not implemented): fit canonical wing sections to a
    reference mesh by slicing it at spanwise stations, returning the sections together with
    the fit error and the assumptions made, for explicit user acceptance (D-043). Reference
    geometry is never converted into aerodynamic surfaces automatically."""
    raise NotImplementedError(
        "wing-section slicing is a documented extension point (docs/modules/geometry-import.md)"
    )


# ----------------------------------------------------------------------------------------
# importer
# ----------------------------------------------------------------------------------------
def import_reference(
    path: Path, fmt: str, opts: ImportOptions, *, base_model: Aircraft | None = None,
    reference_id: str | None = None, mass: float | None = None,
) -> ImportResult:  # fmt: skip
    """Read a mesh/CAD file and attach it as ``geometry.reference_geometry[<id>]``."""
    lim = opts.limits
    src = path.name
    rep = ImportReport(fmt, str(path))
    refs: list[ReferencedFile] = []
    data = read_limited(
        path, lim.max_binary_bytes if fmt in ("stl", "glb", "step", "iges") else lim.max_file_bytes
    )
    sha = file_sha256(data)
    extra: dict[str, Any] = {}
    R = np.eye(3)
    if fmt == "stl":
        v, t, sub = read_stl(data, src, lim)
    elif fmt == "obj":
        v, t, sub = read_obj(data, src, lim, rep)
    elif fmt in ("gltf", "glb"):
        v, t, sub = read_gltf(path, data, src, opts, rep, refs)
    elif fmt in ("step", "iges"):
        v, t, sub, extra = read_cad(path, fmt, src, opts, rep)
    else:
        raise GeometryImportError(f"{src}: {fmt!r} is not a reference-geometry format")

    # --- units -----------------------------------------------------------------------------
    if fmt in ("gltf", "glb", "step", "iges"):
        declared = (
            _CAD_UNIT_NAMES.get(str(extra.get("file_unit") or "").strip().lower())
            if fmt in ("step", "iges")
            else "m"
        )
        if opts.units is not None and not math.isclose(
            length_factor(opts.units), length_factor(declared or "m")
        ):
            raise GeometryImportError(
                f"units={opts.units!r} conflicts with {fmt.upper()}, whose length unit is declared ({'metres by specification' if fmt in ('gltf', 'glb') else 'converted to metres from the file unit'})"
            )
        unit_name, k, basis = "m", 1.0, "declared"
        ev = (
            "glTF 2.0 specification: metres"
            if fmt in ("gltf", "glb")
            else f"{fmt.upper()} file unit {extra.get('file_unit')!r}, converted to metres by OCP"
        )
    else:
        if opts.units is None:
            raise GeometryImportError(
                f"{src}: {fmt.upper()} files carry no length unit; pass units= explicitly (e.g. units='mm')"
            )
        unit_name, k, basis = opts.units, length_factor(opts.units), "user"
        ev = "units= argument"
    rep.units = UnitsRecord(unit_name, k, basis, ev)
    # --- frame -----------------------------------------------------------------------------
    if fmt in ("gltf", "glb"):
        if opts.frame == "structural":
            raise GeometryImportError(
                "frame='structural' contradicts the glTF specification (+Y up); omit frame for glTF"
            )
        R = GLTF_TO_STRUCTURAL
        rep.frame = FrameRecord(
            "glTF (+Y up, +Z asset front, metres)",
            tuple(map(tuple, R)),
            basis="format_convention",
            notes="structural x = −z, y = −x, z = y (asset front faces −x_structural, i.e. forward)",
        )
    elif opts.frame == "y_up":
        R = GLTF_TO_STRUCTURAL
        rep.frame = FrameRecord(
            "Y-up (+Z front)",
            tuple(map(tuple, R)),
            basis="user",
            notes="frame='y_up': structural x = −z, y = −x, z = y",
        )
    else:
        rep.frame = FrameRecord(
            "source axes taken as structural (x aft, y right, z up)",
            basis="user" if opts.frame == "structural" else "assumed",
            notes="the file does not declare its axes"
            if fmt != "step"
            else "STEP axes are not semantically defined",
        )
        if opts.frame is None:
            rep.assumed(
                "coordinate frame",
                src,
                "file axes taken as the structural frame (x aft, y right, z up); pass frame='y_up' for Y-up meshes",
            )
    verts = (v * k) @ R.T
    if len(t) == 0:
        raise GeometryImportError(f"{src}: no triangles")
    ids = IdAllocator()
    if base_model is not None:
        for rid in base_model.geometry.reference_geometry:
            ids.reserve(rid, "ref")
    rid = reference_id or ids.make(path.stem, "ref", "reference")
    if base_model is not None and rid in base_model.geometry.reference_geometry:
        raise GeometryImportError(f"reference id {rid!r} already exists in the model")
    mb = MeshBuilder()
    ci = mb.add_component(
        Component(
            f"reference:{rid}",
            "body",
            f"/geometry/reference_geometry/{rid}",
            closed=False,
            tags={"reference": True, "format": fmt},
        )
    )
    mb.add_vertices(verts)
    mb.add_triangles(t, ci)
    mesh = mb.build()
    props = reference_properties(mesh, mass)
    for n in props.notes:
        rep.approximated("reference properties", src, n)
    rep.mapped(
        f"{fmt.upper()} mesh ({len(verts)} vertices, {len(t)} triangles)",
        src,
        f"/geometry/reference_geometry/{rid}",
    )
    if "brep_volume" in extra and props.volume is not None:
        ev_ = abs(props.volume - extra["brep_volume"]) / max(abs(extra["brep_volume"]), 1e-300)
        rep.mapped(
            "B-rep volume and area",
            src,
            msg=f"OCP exact B-rep volume {extra['brep_volume']:.9g} m³ / area {extra['brep_area']:.9g} m²; tessellated volume differs by {ev_:.2e} (relative)",
        )
    rg: dict[str, Any] = {
        "file": str(path), "format": fmt, "sha256": sha, "length_unit": unit_name, "units_basis": basis,
        "transform": {"rotation": tuple(tuple(float(x) for x in row) for row in R), "translation": (0.0, 0.0, 0.0)},
        "description": f"reference geometry imported from {src} ({sub})",
    }  # fmt: skip
    if mass is not None:
        if not (mass > 0 and math.isfinite(mass)):
            raise GeometryImportError("mass must be positive")
        rg["mass"] = mass
        if props.inertia_cg is None:
            rep.unsupported(
                "inertia", src, "mass given but the mesh is not a closed solid: no inertia computed"
            )
        else:
            rep.approximated(
                "inertia",
                src,
                f"uniform-density assumption: mass {mass:g} kg over volume {props.volume:.6g} m³",
            )
    if base_model is not None:
        doc = base_model.model_dump(mode="json")
    else:
        doc = {
            "schema_version": 1,
            "meta": {
                "name": opts.name or path.stem,
                "vehicle_class": opts.vehicle_class or "other",
                "description": f"Reference geometry from {src}",
            },
            "geometry": {},
        }
        rep.assumed(
            "model",
            src,
            f"no base_model: new model with vehicle_class {(opts.vehicle_class or 'other')!r}",
        )
    doc.setdefault("geometry", {}).setdefault("reference_geometry", {})[rid] = rg
    try:
        model = Aircraft.model_validate(doc)
    except Exception as e:
        raise GeometryImportError(f"{src}: could not attach the reference geometry: {e}") from None
    rep.provenance = Provenance(
        str(path),
        sha,
        len(data),
        fmt,
        {"gltf": "glTF 2.0", "glb": "glTF 2.0 (binary)"}.get(fmt, sub),
        IMPORTER,
        tuple(refs),
    )
    res = ImportResult(model, rep, "reference", reference_meshes={rid: mesh})
    res.solver_hints["reference_properties"] = {rid: props}
    if extra:
        res.solver_hints["cad"] = {rid: extra}
    return res
