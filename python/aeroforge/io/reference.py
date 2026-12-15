"""Tier-2 import: CAD and mesh files as **reference geometry**.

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

import array
import base64
import io
import json
import math
import os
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
from aeroforge.optional import ComponentRequiredError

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
        raise LimitExceededError(
            f"{src}: more than {lim.max_vertices} vertices; to import a larger mesh, raise "
            "Largest mesh (vertices) in Settings → Advanced → Imports (imports.max_vertices)"
        )
    if nt > lim.max_triangles:
        raise LimitExceededError(_triangle_limit_msg(src, lim))


def _triangle_limit_msg(src: str, lim: Any) -> str:
    return (
        f"{src}: more than {lim.max_triangles} triangles (each needs about 0.3-0.5 KB of "
        "memory while it is imported); to import a larger mesh, raise Largest mesh "
        "(triangles) in Settings → Advanced → Imports (imports.max_triangles)"
    )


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
    """OBJ ``v`` and ``f`` records [OBJ-SPEC]. The file is read line by line from the bytes
    (no decoded copy, no list of lines) into flat ``array.array`` buffers of 8-byte numbers,
    so peak memory is a small multiple of the file size. Vertices that no face
    uses are dropped (reported)."""
    verts = array.array("d")
    tris = array.array("q")
    ignored: dict[str, int] = {}
    nv = non_simple = 0
    pending, start, no = bytearray(), 0, 0
    for raw in io.BytesIO(data):
        no += 1
        if no > lim.max_lines:
            raise LimitExceededError(f"{src}: more than {lim.max_lines} lines")
        # Limit the logical record before tokenization, including the final
        # fragment of a continuation. Count bytes excluding the line ending.
        raw = raw.removesuffix(b"\n").removesuffix(b"\r")
        if len(pending) + len(raw) > lim.max_line_length:
            raise LimitExceededError(
                f"{src}:{start or no}: OBJ line longer than {lim.max_line_length} bytes"
            )
        # A backslash at the end continues the line [OBJ-SPEC].
        body = raw.rstrip()
        if body.endswith(b"\\"):
            pending.extend(body[:-1])
            pending.append(32)
            start = start or no
            continue
        line_no = no
        if pending:
            pending.extend(raw)
            raw, line_no, start = bytes(pending), start, 0
            pending.clear()
        line = raw.split(b"#", 1)[0]
        parts = line.split()
        if not parts:
            continue
        key = parts[0]
        if key == b"v":
            if len(parts) < 4:
                raise GeometryImportError(f"{src}:{line_no}: vertex needs x y z")
            try:
                x, y, z = float(parts[1]), float(parts[2]), float(parts[3])
            except ValueError:
                raise GeometryImportError(f"{src}:{line_no}: non-numeric vertex") from None
            if not (math.isfinite(x) and math.isfinite(y) and math.isfinite(z)):
                raise GeometryImportError(f"{src}:{line_no}: non-finite vertex")
            verts.append(x)
            verts.append(y)
            verts.append(z)
            nv += 1
            if nv > lim.max_vertices:
                raise LimitExceededError(f"{src}: more than {lim.max_vertices} vertices")
        elif key == b"f":
            if len(parts) < 4:
                raise GeometryImportError(f"{src}:{line_no}: face needs at least 3 vertices")
            idx = []
            for p in parts[1:]:
                try:
                    i = int(p.split(b"/", 1)[0])
                except ValueError:
                    raise GeometryImportError(
                        f"{src}:{line_no}: bad face index {p.decode('ascii', 'replace')!r}"
                    ) from None
                # 1-based; negative = relative to the vertices read so far [OBJ-SPEC]
                i = i - 1 if i > 0 else nv + i
                if not 0 <= i < nv:
                    raise GeometryImportError(
                        f"{src}:{line_no}: face index {p.decode('ascii', 'replace')!r} out of range"
                    )
                if idx and idx[-1] == i:  # consecutive repeat ("f 1 2 3 3"): one corner
                    continue
                idx.append(i)
            if len(idx) > 1 and idx[0] == idx[-1]:
                idx.pop()
            if len(idx) < 3:  # every corner the same point or two: no area
                non_simple += 1
            elif len(set(idx)) < len(idx):
                # not a simple polygon (a vertex repeats): its fan triangles would repeat
                # triangles, about one per two bytes of file. Keep each distinct
                # triangle once and drop those with a repeated vertex.
                non_simple += 1
                kept: set[tuple[int, int, int]] = set()
                for k in range(1, len(idx) - 1):
                    tri = (idx[0], idx[k], idx[k + 1])
                    tkey = tuple(sorted(tri))
                    if len(set(tri)) == 3 and tkey not in kept:
                        kept.add(tkey)  # type: ignore[arg-type]
                        tris.extend(tri)
            else:
                for k in range(1, len(idx) - 1):
                    tris.append(idx[0])
                    tris.append(idx[k])
                    tris.append(idx[k + 1])
            if len(tris) > 3 * lim.max_triangles:
                raise LimitExceededError(_triangle_limit_msg(src, lim))
        else:
            k_ = key.decode("ascii", "replace")[:32]
            ignored[k_] = ignored.get(k_, 0) + 1
    if pending:
        raise GeometryImportError(f"{src}:{start}: unfinished OBJ line continuation")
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
    if non_simple:
        rep.approximated(
            f"OBJ faces that repeat a vertex ({non_simple})",
            src,
            "not simple polygons: each distinct fan triangle kept once; triangles with a repeated vertex (and faces with fewer than 3 distinct corners) dropped",
        )
    if not tris:
        raise GeometryImportError(f"{src}: no faces")
    v = np.frombuffer(verts, dtype=np.float64).reshape(-1, 3)
    t = np.frombuffer(tris, dtype=np.int64).reshape(-1, 3)
    # used vertices from a per-vertex mask (no sorted copy of the triangle array)
    used_mask = np.zeros(nv, dtype=bool)
    used_mask[t.reshape(-1)] = True
    n_used = int(used_mask.sum())
    if n_used < nv:
        rep.dropped(
            f"OBJ vertices not used by any face ({nv - n_used})",
            src,
            "not part of a surface",
        )
        new_index = np.cumsum(used_mask) - 1
        v, t = v[used_mask], new_index[t]
    return v, t, "obj"


_GLTF_CT = {
    5120: ("i1", 1),
    5121: ("u1", 1),
    5122: ("<i2", 2),
    5123: ("<u2", 2),
    5125: ("<u4", 4),
    5126: ("<f4", 4),
}
_GLTF_NC = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}


class _GltfSchema:
    """Type checks for glTF JSON members: every wrong type, missing required member or index
    out of range raises a :class:`GeometryImportError` naming the member."""

    def __init__(self, src: str) -> None:
        self.src = src

    def fail(self, what: str, expected: str, got: Any) -> GeometryImportError:
        return GeometryImportError(
            f"{self.src}: glTF {what} must be {expected}, got {type(got).__name__}"
        )

    def obj(self, x: Any, what: str) -> dict[str, Any]:
        if not isinstance(x, dict):
            raise self.fail(what, "an object", x)
        return x

    def arr(self, x: Any, what: str, *, default_empty: bool = True) -> list[Any]:
        if x is None and default_empty:
            return []
        if not isinstance(x, list):
            raise self.fail(what, "an array", x)
        return x

    def int_(self, x: Any, what: str, lo: int = 0, hi: int | None = None) -> int:
        # JSON integers only: bool, float and string are refused ("count": 3.5 or "3")
        if isinstance(x, bool) or not isinstance(x, int):
            raise self.fail(what, "an integer", x)
        if x < lo or (hi is not None and x > hi):
            raise GeometryImportError(
                f"{self.src}: glTF {what} = {x} out of range [{lo}, {'∞' if hi is None else hi}]"
            )
        return x

    def index(self, x: Any, n: int, what: str) -> int:
        if isinstance(x, bool) or not isinstance(x, int):
            raise self.fail(what, "an integer index", x)
        if not 0 <= x < n:
            raise GeometryImportError(f"{self.src}: glTF {what} {x} out of range (0..{n - 1})")
        return x

    def str_(self, x: Any, what: str) -> str:
        if not isinstance(x, str):
            raise self.fail(what, "a string", x)
        return x

    def nums(self, x: Any, n: int, what: str) -> np.ndarray:
        if not (
            isinstance(x, list)
            and len(x) == n
            and all(isinstance(c, int | float) and not isinstance(c, bool) for c in x)
        ):
            raise GeometryImportError(f"{self.src}: glTF {what} must be {n} numbers")
        a = np.array(x, dtype=float)
        if not np.all(np.isfinite(a)):
            raise GeometryImportError(f"{self.src}: glTF {what} must be finite")
        return a


def _node_matrix(node: dict[str, Any], js: _GltfSchema, ni: int) -> np.ndarray:
    if "matrix" in node:
        m = js.nums(node["matrix"], 16, f"nodes[{ni}].matrix")
        return m.reshape(4, 4).T  # column-major
    t = js.nums(node.get("translation", [0, 0, 0]), 3, f"nodes[{ni}].translation")
    q = js.nums(node.get("rotation", [0, 0, 0, 1]), 4, f"nodes[{ni}].rotation")
    s = js.nums(node.get("scale", [1, 1, 1]), 3, f"nodes[{ni}].scale")
    qn = float(np.linalg.norm(q))
    if qn == 0:
        raise GeometryImportError(f"{js.src}: glTF nodes[{ni}].rotation quaternion is zero")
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


def _strip_fan_triangles(idx: np.ndarray, mode: int) -> np.ndarray:
    """Triangles of a TRIANGLE_STRIP (5) or TRIANGLE_FAN (6) index list [GLTF2 §3.7.2.1],
    vectorised: strip p_i = (v_i, v_{i+1+i%2}, v_{i+2−i%2}); fan p_i = (v_{i+1}, v_{i+2}, v_0).
    Triangles with a repeated vertex (strip restarts by degenerate triangles) are dropped."""
    n = len(idx) - 2
    if n <= 0:
        return np.zeros((0, 3), dtype=np.int64)
    if mode == 5:
        odd = (np.arange(n) % 2).astype(bool)
        a, b, c = idx[:-2], idx[1:-1], idx[2:]
        tri = np.stack([a, np.where(odd, c, b), np.where(odd, b, c)], axis=1)
    else:
        tri = np.stack([idx[1:-1], idx[2:], np.full(n, idx[0])], axis=1)
    keep = (tri[:, 0] != tri[:, 1]) & (tri[:, 1] != tri[:, 2]) & (tri[:, 0] != tri[:, 2])
    return tri[keep]


def read_gltf(
    path: Path,
    data: bytes,
    src: str,
    opts: ImportOptions,
    rep: ImportReport,
    refs: list[ReferencedFile],
) -> tuple[np.ndarray, np.ndarray, str]:
    """glTF 2.0 / GLB reader. Every JSON member is type-checked (:class:`_GltfSchema`);
    accessors are checked against the bytes actually present before anything is allocated;
    the node hierarchy must be disjoint trees (no cycles, no shared children) and is walked
    at most once per node. Any remaining Python error from malformed input is reported as a
    :class:`GeometryImportError` (defence in depth)."""
    try:
        return _read_gltf(path, data, src, opts, rep, refs)
    except GeometryImportError:
        raise
    except (AttributeError, TypeError, KeyError, IndexError, ValueError, OverflowError) as e:
        raise GeometryImportError(f"{src}: malformed glTF ({type(e).__name__}: {e})") from None
    except RecursionError:
        raise GeometryImportError(f"{src}: malformed glTF (nesting too deep)") from None


def _read_gltf(
    path: Path,
    data: bytes,
    src: str,
    opts: ImportOptions,
    rep: ImportReport,
    refs: list[ReferencedFile],
) -> tuple[np.ndarray, np.ndarray, str]:
    lim = opts.limits
    js = _GltfSchema(src)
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
    # every JSON container or value after the first is introduced by "[", "{" or ","
    # (counted in strings too, so this over-counts): bounds the Python objects json.loads
    # builds before any geometry is read
    n_json = json_bytes.count(b"[") + json_bytes.count(b"{") + json_bytes.count(b",")
    if n_json > lim.max_gltf_json_values:
        raise LimitExceededError(
            f"{src}: glTF JSON has about {n_json} values (limit {lim.max_gltf_json_values}, "
            "max_gltf_json_values, a parser-safety limit; export the model with fewer nodes "
            "or as a binary GLB/STL mesh)"
        )
    try:
        g = json.loads(json_bytes.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError) as e:
        # ValueError covers JSONDecodeError and integers longer than Python's digit limit
        raise GeometryImportError(f"{src}: invalid glTF JSON ({type(e).__name__})") from None
    g = js.obj(g, "document")
    asset = js.obj(g.get("asset"), "asset")
    ver = asset.get("version")
    if not (isinstance(ver, str) and ver.startswith("2.")):
        raise GeometryImportError(f"{src}: glTF asset version {ver!r} (only 2.x)")
    req = js.arr(g.get("extensionsRequired"), "extensionsRequired")
    if req:
        raise GeometryImportError(
            f"{src}: glTF requires extensions {req!r} (compressed or non-core geometry is not supported)"
        )
    for k, ext in enumerate(js.arr(g.get("extensionsUsed"), "extensionsUsed")):
        rep.dropped(
            f"glTF extension {js.str_(ext, f'extensionsUsed[{k}]')}",
            src,
            "optional extension ignored",
        )
    buffers: list[bytes] = []
    buffer_len: list[int] = []
    present = len(data)  # bytes actually present: the file plus external buffer files
    for i, b in enumerate(js.arr(g.get("buffers"), "buffers")):
        b = js.obj(b, f"buffers[{i}]")
        blen = js.int_(b.get("byteLength"), f"buffers[{i}].byteLength", 1)
        uri = b.get("uri")
        if uri is None:
            if bin_chunk is None or i != 0:
                raise GeometryImportError(
                    f"{src}: buffer {i} has no uri and there is no GLB binary chunk"
                )
            bd = bin_chunk
        else:
            uri = js.str_(uri, f"buffers[{i}].uri")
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
                    bd = base64.b64decode(m.group(2), validate=True)
                except ValueError:
                    raise GeometryImportError(f"{src}: buffer {i}: invalid base64") from None
            else:
                from urllib.parse import unquote

                bp = resolve_reference(
                    path.parent, unquote(uri), allow_outside=opts.allow_outside_paths
                )
                if not bp.is_file():
                    raise GeometryImportError(f"{src}: buffer {i} file {uri!r} not found")
                bd = read_limited(bp, lim.max_binary_bytes)
                present += len(bd)
                refs.append(ReferencedFile(uri, str(bp), file_sha256(bd), f"{src} buffers[{i}]"))
        if len(bd) < blen:
            raise GeometryImportError(f"{src}: buffer {i} shorter than its byteLength")
        buffers.append(bd)
        buffer_len.append(blen)
    views = js.arr(g.get("bufferViews"), "bufferViews")
    accessors = js.arr(g.get("accessors"), "accessors")
    max_count = max(lim.max_vertices, 3 * lim.max_triangles)
    cache: dict[int, np.ndarray] = {}
    # Instancing amplification is bounded by the bytes present; memory itself is
    # bounded by Limits.max_triangles, checked as triangles are produced
    budget = int(
        min(
            max(lim.gltf_triangle_budget_floor, lim.max_gltf_triangles_per_byte * present),
            max(lim.max_triangles, lim.max_vertices),
        )
    )

    def accessor(ai: Any, want: tuple[str, ...], what: str) -> np.ndarray:
        """Read accessor ``ai`` (validated). The declared count is only trusted after the
        byte range it implies has been checked against the bytes present."""
        ai = js.index(ai, len(accessors), what)
        a = js.obj(accessors[ai], f"accessors[{ai}]")
        if "sparse" in a:
            raise GeometryImportError(f"{src}: sparse accessors are not supported")
        typ = a.get("type")
        if not isinstance(typ, str) or typ not in want:
            raise GeometryImportError(f"{src}: accessor {ai} type {typ!r}, expected {want}")
        ct = a.get("componentType")
        if isinstance(ct, bool) or not isinstance(ct, int) or ct not in _GLTF_CT:
            raise GeometryImportError(f"{src}: accessor {ai} componentType {ct!r}")
        normalized = a.get("normalized", False)
        if not isinstance(normalized, bool):
            raise GeometryImportError(f"{src}: accessors[{ai}].normalized must be a boolean")
        if normalized:
            raise GeometryImportError(
                f"{src}: accessor {ai}: normalized integer vertex data (KHR_mesh_quantization) "
                "is not supported; export POSITION as float"
            )
        # [GLTF2 §3.7.2.1] The two uses have different component contracts.
        # Validate each use even if the array was cached for another primitive.
        if typ == "VEC3" and ct != 5126:
            raise GeometryImportError(f"{src}: {what} must use FLOAT, integer POSITION unsupported")
        if typ == "SCALAR" and ct not in (5121, 5123, 5125):
            raise GeometryImportError(f"{src}: {what} must use unsigned integer indices")
        if ai in cache:
            return cache[ai]
        dt, size = _GLTF_CT[ct]
        nc = _GLTF_NC[typ]
        count = js.int_(a.get("count"), f"accessors[{ai}].count", 1)
        if count > max_count:
            raise LimitExceededError(f"{src}: accessor {ai} count {count}")
        if a.get("bufferView") is None:
            # By the specification such an accessor is all zeros (only meaningful with
            # sparse substitution, which is not supported): no geometry, and nothing is
            # allocated from the declared count.
            raise GeometryImportError(
                f"{src}: accessor {ai} has no bufferView (all zeros; sparse accessors are not supported)"
            )
        vi = js.index(a["bufferView"], len(views), f"accessors[{ai}].bufferView")
        v = js.obj(views[vi], f"bufferViews[{vi}]")
        bi = js.index(v.get("buffer"), len(buffers), f"bufferViews[{vi}].buffer")
        buf = buffers[bi]
        voff = js.int_(v.get("byteOffset", 0), f"bufferViews[{vi}].byteOffset")
        vlen = js.int_(v.get("byteLength"), f"bufferViews[{vi}].byteLength", 1)
        aoff = js.int_(a.get("byteOffset", 0), f"accessors[{ai}].byteOffset")
        stride = v.get("byteStride")
        stride = (
            nc * size if stride is None else js.int_(stride, f"bufferViews[{vi}].byteStride", 1)
        )
        start, vend = voff + aoff, voff + vlen
        need = start + (count - 1) * stride + nc * size
        if stride < nc * size or need > vend or vend > buffer_len[bi]:
            raise GeometryImportError(f"{src}: accessor {ai} exceeds its buffer view")
        arr = np.ndarray(
            (count, nc), dtype=np.dtype(dt), buffer=buf, offset=start, strides=(stride, size)
        )
        out = np.array(arr, dtype=np.float64 if dt == "<f4" else np.int64)
        if dt == "<f4" and not np.all(np.isfinite(out)):
            raise GeometryImportError(f"{src}: non-finite vertex data")
        cache[ai] = out
        return out

    nodes = js.arr(g.get("nodes"), "nodes")
    if len(nodes) > lim.max_gltf_nodes:
        raise LimitExceededError(f"{src}: more than {lim.max_gltf_nodes} nodes")
    meshes = js.arr(g.get("meshes"), "meshes")
    scenes = js.arr(g.get("scenes"), "scenes")
    children_of: list[list[Any]] = []
    for ni, n in enumerate(nodes):
        n = js.obj(n, f"nodes[{ni}]")
        children_of.append(js.arr(n.get("children"), f"nodes[{ni}].children"))
    if scenes:
        si = js.index(g.get("scene", 0), len(scenes), "scene")
        roots = js.arr(js.obj(scenes[si], f"scenes[{si}]").get("nodes"), f"scenes[{si}].nodes")
    else:
        children = {c for cs in children_of for c in cs if isinstance(c, int)}
        roots = [i for i in range(len(nodes)) if i not in children]
    allv: list[np.ndarray] = []
    allt: list[np.ndarray] = []
    nv = nt = 0
    skipped: dict[int, int] = {}
    seen: set[int] = set()

    def visit(ni: Any, parent: np.ndarray, path_: tuple[int, ...]) -> None:
        nonlocal nv, nt
        ni = js.index(ni, len(nodes), "node index")
        if ni in path_:
            raise GeometryImportError(f"{src}: node cycle through node {ni}")
        if ni in seen:
            # glTF 2.0 §3.5.4: the node hierarchy is a set of disjoint strict trees. A shared
            # child would be walked once per path (exponential in the depth).
            raise GeometryImportError(
                f"{src}: node {ni} has more than one parent or is listed twice (the glTF node hierarchy must be disjoint trees)"
            )
        seen.add(ni)  # each node is visited at most once: ≤ len(nodes) ≤ max_gltf_nodes visits
        if len(path_) >= lim.max_gltf_depth:
            raise LimitExceededError(f"{src}: node hierarchy deeper than {lim.max_gltf_depth}")
        node = nodes[ni]
        M = parent @ _node_matrix(node, js, ni)
        mi = node.get("mesh")
        if mi is not None:
            mi = js.index(mi, len(meshes), f"nodes[{ni}].mesh")
            mesh = js.obj(meshes[mi], f"meshes[{mi}]")
            for k, prim in enumerate(js.arr(mesh.get("primitives"), f"meshes[{mi}].primitives")):
                what = f"meshes[{mi}].primitives[{k}]"
                prim = js.obj(prim, what)
                mode = js.int_(prim.get("mode", 4), f"{what}.mode")
                if mode not in (4, 5, 6):
                    skipped[mode] = skipped.get(mode, 0) + 1
                    continue
                attrs = js.obj(prim.get("attributes"), f"{what}.attributes")
                if "POSITION" not in attrs:
                    raise GeometryImportError(f"{src}: {what} has no POSITION attribute")
                pos = accessor(attrs["POSITION"], ("VEC3",), f"{what}.attributes.POSITION")
                if prim.get("indices") is not None:
                    idx = accessor(prim["indices"], ("SCALAR",), f"{what}.indices").reshape(-1)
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
                else:
                    tri = _strip_fan_triangles(idx, mode)
                _check_counts(nv + len(pos), nt + len(tri), lim, src)
                if nt + len(tri) > budget or nv + len(pos) > budget:
                    raise LimitExceededError(
                        f"{src}: the node instances expand to more than {budget} triangles or "
                        f"vertices from a {present}-byte file (instancing budget: "
                        f"{lim.max_gltf_triangles_per_byte:g} per byte, at least "
                        f"{lim.gltf_triangle_budget_floor}). This guard against expansion bombs "
                        "is fixed; flatten the instances in your CAD tool and export again"
                    )
                if not np.all(np.isfinite(M)):
                    raise GeometryImportError(
                        f"{src}: node {ni}: the accumulated transform overflows (non-finite)"
                    )
                p = pos @ M[:3, :3].T + M[:3, 3]
                if not np.all(np.isfinite(p)):
                    raise GeometryImportError(
                        f"{src}: node {ni}: transformed vertices overflow (non-finite)"
                    )
                with np.errstate(over="ignore", invalid="ignore"):  # finite M, huge det
                    flip = np.linalg.det(M[:3, :3]) < 0
                if flip:
                    tri = tri[:, ::-1]
                allv.append(p)
                allt.append(tri + nv)
                nv += len(p)
                nt += len(tri)
        for c in children_of[ni]:
            visit(c, M, (*path_, ni))

    for r in roots:
        visit(r, np.eye(4), ())
    for mode, n in skipped.items():
        rep.unsupported(
            f"glTF primitives with mode {mode} ({n})", src, "points/lines are not surfaces; ignored"
        )
    if not allt or nt == 0:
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


class CadImportUnavailableError(GeometryImportError, ComponentRequiredError):
    """STEP/IGES import needs the optional ``cad`` component, which is not installed (a
    :class:`GeometryImportError`, so importers report it cleanly, that also offers the
    installation; nothing was downloaded)."""

    def __init__(self, src: str, fmt: str) -> None:
        ComponentRequiredError.__init__(self, "cad", f"{fmt.upper()} import")
        self.args = (f"{src}: {self.message()}",)


def read_cad(
    path: Path,
    fmt: str,
    src: str,
    opts: ImportOptions,
    rep: ImportReport,
    data: bytes | None = None,
) -> tuple[np.ndarray, np.ndarray, str, dict[str, Any]]:
    """STEP/IGES via OCP in an isolated child process (see :mod:`aeroforge.io._cad_worker`):
    read, tessellate, weld. Returns vertices in metres.

    ``data``: the file's bytes, already read (and checked by the active read policy, and
    hashed) by the caller. The child is given a private copy of exactly these bytes, never
    the original path, so it reads the file that was checked even if the path is re-pointed
    afterwards."""
    import subprocess
    import sys
    import tempfile

    from aeroforge.geometry.cad import cad_available
    from aeroforge.optional import active_site_dirs

    if not cad_available():
        raise CadImportUnavailableError(src, fmt)
    lim = opts.limits
    with tempfile.TemporaryDirectory(prefix="aeroforge-cad-") as td:
        out = Path(td) / "mesh.npz"
        if data is None:
            data = read_limited(path, lim.max_binary_bytes)
        given = Path(td) / f"input.{fmt}"
        fd = os.open(
            given, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600
        )
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        cmd = [
            sys.executable,
            "-I",
            "-m",
            "aeroforge.io._cad_worker",
            fmt,
            str(given),
            str(out),
            str(lim.max_vertices),
            str(lim.max_triangles),
            *active_site_dirs("cad"),  # the -I child sees an activated component too
        ]
        try:
            proc = subprocess.run(
                cmd, cwd=td, capture_output=True, timeout=lim.cad_timeout_s, check=False
            )
        except subprocess.TimeoutExpired:
            raise LimitExceededError(
                f"{src}: reading the {fmt.upper()} file took longer than {lim.cad_timeout_s:g} s; "
                "to allow longer, raise CAD read timeout in Settings → Advanced → Imports "
                "(imports.cad_timeout_s)"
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
            err = LimitExceededError if meta.get("limit") else GeometryImportError
            raise err(f"{src}: {meta.get('error', 'OCP read failed')}")
        with np.load(out, allow_pickle=False) as z:
            v, t = np.array(z["vertices"], dtype=float), np.array(z["triangles"], dtype=np.int64)
    extra = dict(meta["extra"])
    _check_counts(len(v), len(t), lim, src)
    if len(t) and (t.min() < 0 or t.max() >= len(v)):
        raise GeometryImportError(f"{src}: tessellation returned invalid indices")
    rep.mapped(
        f"{fmt.upper()} tessellation", src,
        msg=f"OCP BRepMesh in an isolated process, linear deflection {extra['tessellation_deflection']:.3g} m (1e-3 of the bounding-box diagonal), angular 0.35 rad; faces sewn first (tolerance {extra.get('sewing_tolerance', 0.0):.3g} m) so shared edges are meshed once; {extra.get('collapsed_triangles', 0)} zero-area triangles at degenerate edges (poles) removed after welding",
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
    the fit error and the assumptions made, for explicit user acceptance. Reference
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
        v, t, sub, extra = read_cad(path, fmt, src, opts, rep, data)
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
    # Overflow is detected below and refused with a typed error; NumPy need not warn first.
    with np.errstate(over="ignore", invalid="ignore"):
        props = reference_properties(mesh, mass)
    derived = [props.area, *(props.bounds_min or ()), *(props.bounds_max or ())]
    derived += [props.volume or 0.0, *(props.centroid or ()), *(props.inertia_cg or ())]
    if not all(math.isfinite(x) for x in derived):
        raise GeometryImportError(
            f"{src}: coordinates too large: area, volume or inertia overflow float64 (non-finite)"
        )
    for n in props.notes:
        rep.approximated("reference properties", src, n)
    rep.mapped(
        f"{fmt.upper()} mesh ({len(verts)} vertices, {len(t)} triangles)",
        src,
        f"/geometry/reference_geometry/{rid}",
    )
    if "brep_area" in extra:
        bv, ba = extra["brep_volume"], extra["brep_area"]
        if extra.get("brep_method") == "knot_gauss":
            method = (
                f"Gauss–Legendre integration on each spline knot span (order {extra['brep_order']})"
            )
            estimate = "change from previous order"
        else:
            method = "OCP's adaptive BRepGProp integration"
            estimate = "OCP estimate"
        vol_txt = (
            f"B-rep volume {bv:.9g} m³ ({estimate} {extra['brep_volume_error']:.1e} relative)"
            if bv is not None
            else f"no B-rep volume (after sewing, {extra['brep_free_edges']} free edges of total "
            f"length {extra['brep_free_edge_length']:.3g} m leave the B-rep open)"
        )
        brep_txt = (
            f"{vol_txt} and area {ba:.9g} m² ({estimate} {extra['brep_area_error']:.1e} "
            f"relative) from {method} (eps {extra['brep_eps']:.0e}), in solver_hints['cad']. "
            "Integration estimates do not bound the error or account for file precision."
        )
        if extra.get("brep_method") != "knot_gauss":
            brep_txt += " OCP can underestimate integration error on rational B-spline faces."
        if props.volume is None:
            rep.approximated(
                "B-rep volume and area",
                src,
                f"the tessellation is not a closed solid, so volume and inertia are withheld; {brep_txt}",
            )
        else:
            if bv is not None:
                sag = extra["tessellation_deflection"] * ba / max(abs(bv), 1e-300)
                diff = abs(props.volume - bv) / max(abs(bv), 1e-300)
                tess_txt = (
                    f"; the tessellated volume differs from it by {diff:.2e} relative "
                    f"(chord-sag bound δ·A/V = {sag:.1e})"
                )
            else:
                tess_txt = "; the tessellated volume is that of a mesh that closes the gap"
            rep.approximated("B-rep volume and area", src, brep_txt + tess_txt)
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
