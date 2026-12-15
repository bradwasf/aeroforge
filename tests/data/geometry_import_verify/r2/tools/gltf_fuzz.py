"""Round-2 glTF/GLB fuzzer (verifier's own, E3; verify/geometry-import-r2, PR #42).

Generates hostile glTF 2.0 / GLB files in eight families and imports each one in its own child
process (``python -I``), with a wall limit and an RSS watchdog in the child. Families
(pre-registered as expectation E3):

* F1 node graphs: DAG, self/2-/long cycles, a scene that lists a node twice, chain depths
  63/64/65/5000, 100 000 and 100 001 nodes, non-integer and negative indices.
* F2 declared counts against the bytes present: counts larger than the view, count at the
  limit, offsets past the end, huge integers, stride smaller than the element, byteLength
  larger than the data, GLB chunk lengths.
* F3 sparse accessors (with and without bufferView, huge counts).
* F4 data URIs: wrong MIME, invalid / whitespace / url-safe base64, missing comma,
  percent-encoding, oversize (with a small ``max_binary_bytes``).
* F5 wrong JSON types: every member of the base document replaced by each of null, bool, int,
  float, string, list, object, a huge int and a deep nest (GLB), plus seeded double
  replacements (glTF with a data URI).
* F6 numerics: transform overflow, NaN/inf in float32 data, zero/non-finite matrices, float and
  signed index accessors, integer POSITION with and without ``normalized``, MAT4 POSITION,
  coordinates near float32 max.
* F7 instancing: many nodes → one mesh, many primitives → one accessor (files ≤ 2 MB).
* F8 JSON amplification: large arrays of empty containers in ``extras``.

Usage: ``python -I gltf_fuzz.py <outdir> [--families F1,F2,..] [--seed N] [--jobs 3]
[--quick]``. Writes ``<outdir>/results.jsonl`` (one row per case) and prints a summary.
The base mesh is a regular octahedron of circumradius 1 (closed, outward): V = 4/3, used to
classify successful imports (``ok``) and spot wrong values (``ok_wrong``).
"""

from __future__ import annotations

import base64
import copy
import json
import random
import struct
import subprocess
import sys
import time
import zlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

# ----------------------------------------------------------------------------- base mesh
OCT_V = np.array([[1, 0, 0], [-1, 0, 0], [0, 1, 0], [0, -1, 0], [0, 0, 1], [0, 0, -1]], dtype="<f4")
# outward triangles (counter-clockwise seen from outside)
OCT_T = np.array(
    [[0, 2, 4], [2, 1, 4], [1, 3, 4], [3, 0, 4], [2, 0, 5], [1, 2, 5], [3, 1, 5], [0, 3, 5]],
    dtype="<u2",
)
OCT_VOL = 4.0 / 3.0


def base_blob() -> bytes:
    return OCT_V.tobytes() + OCT_T.tobytes()  # 72 + 48 bytes


def base_doc(uri: str | None = None) -> dict:
    blob = base_blob()
    buf: dict = {"byteLength": len(blob)}
    if uri is not None:
        buf["uri"] = uri
    return {
        "asset": {"version": "2.0", "generator": "r2-verifier"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"children": [1], "translation": [0.5, 0.0, 0.0]}, {"mesh": 0, "scale": [1, 1, 1]}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "indices": 1, "mode": 4}]}],
        "buffers": [buf],
        "bufferViews": [
            {"buffer": 0, "byteOffset": 0, "byteLength": 72},
            {"buffer": 0, "byteOffset": 72, "byteLength": 48},
        ],
        "accessors": [
            {"bufferView": 0, "componentType": 5126, "count": 6, "type": "VEC3",
             "min": [-1, -1, -1], "max": [1, 1, 1]},
            {"bufferView": 1, "componentType": 5123, "count": 24, "type": "SCALAR"},
        ],
    }  # fmt: skip


def glb_bytes(doc: dict, blob: bytes | None, *, json_raw: bytes | None = None) -> bytes:
    j = json_raw if json_raw is not None else json.dumps(doc).encode()
    j += b" " * (-len(j) % 4)
    out = struct.pack("<II", len(j), 0x4E4F534A) + j
    if blob is not None:
        b = blob + b"\0" * (-len(blob) % 4)
        out += struct.pack("<II", len(b), 0x004E4942) + b
    return struct.pack("<4sII", b"glTF", 2, 12 + len(out)) + out


def data_uri(blob: bytes, mime: str = "application/octet-stream") -> str:
    return f"data:{mime};base64," + base64.b64encode(blob).decode()


# ----------------------------------------------------------------------------- cases
class Case:
    def __init__(self, family: str, name: str, data: bytes, ext: str = "glb", kw: dict | None = None,
                 extra_files: dict[str, bytes] | None = None, expect_vol: float | None = None):  # fmt: skip
        self.family, self.name, self.data, self.ext = family, name, data, ext
        self.kw = {"mass": 1.0, **(kw or {})}
        self.extra = extra_files or {}
        self.expect_vol = expect_vol


def _glb_case(fam, name, doc, blob=None, **k):
    return Case(fam, name, glb_bytes(doc, base_blob() if blob is None else blob), "glb", **k)


def f1_cases(rng: random.Random) -> list[Case]:
    out = []
    d = base_doc()
    # DAG: depth-30 chain where each node has the next one twice (2^30 paths)
    n = 30
    dd = copy.deepcopy(d)
    dd["nodes"] = [{"mesh": 0}] + [{"children": [i + 2, i + 2]} for i in range(n)] + [{"mesh": 0}]
    dd["scenes"] = [{"nodes": [0, 1]}]
    out.append(_glb_case("F1", "dag30", dd))
    # DAG, diamond: two parents share one child (spec forbids; one level)
    dd = copy.deepcopy(d)
    dd["nodes"] = [{"children": [2]}, {"children": [2]}, {"mesh": 0}]
    dd["scenes"] = [{"nodes": [0, 1]}]
    out.append(_glb_case("F1", "diamond", dd))
    # wide DAG: 1000 parents of one mesh node
    dd = copy.deepcopy(d)
    dd["nodes"] = [{"mesh": 0}] + [{"children": [0]} for _ in range(1000)]
    dd["scenes"] = [{"nodes": list(range(1, 1001))}]
    out.append(_glb_case("F1", "wide_shared_child_1000", dd))
    # no scenes + DAG: roots inferred
    dd = copy.deepcopy(d)
    del dd["scenes"], dd["scene"]
    dd["nodes"] = [{"mesh": 0}] + [{"children": [i + 2, i + 2]} for i in range(n)] + [{"mesh": 0}]
    out.append(_glb_case("F1", "dag30_noscene", dd))
    # cycles
    for name, nodes, roots in [
        ("self_cycle", [{"mesh": 0, "children": [0]}], [0]),
        ("cycle2", [{"mesh": 0, "children": [1]}, {"children": [0]}], [0]),
        ("cycle100", [{"mesh": 0, "children": [1]}] + [{"children": [(i + 2) % 100]} for i in range(99)], [0]),
        ("cycle_no_root", [{"mesh": 0, "children": [1]}, {"children": [0]}], None),
        ("scene_lists_twice", [{"mesh": 0}], [0, 0]),
        ("root_also_child", [{"mesh": 0, "children": [1]}, {"mesh": 0}], [0, 1]),
    ]:  # fmt: skip
        dd = copy.deepcopy(d)
        dd["nodes"] = nodes
        if roots is None:
            del dd["scenes"], dd["scene"]
        else:
            dd["scenes"] = [{"nodes": roots}]
        out.append(_glb_case("F1", name, dd))
    # chains of depth k (mesh at the bottom)
    for k in (63, 64, 65, 5000):
        dd = copy.deepcopy(d)
        dd["nodes"] = [{"children": [i + 1]} for i in range(k - 1)] + [{"mesh": 0}]
        dd["scenes"] = [{"nodes": [0]}]
        out.append(_glb_case("F1", f"chain{k}", dd))
    # many nodes
    for k in (100_000, 100_001):
        dd = copy.deepcopy(d)
        dd["nodes"] = [{"mesh": 0}] + [{} for _ in range(k - 1)]
        dd["scenes"] = [{"nodes": list(range(k))}]
        out.append(_glb_case("F1", f"nodes{k}", dd))
    # odd indices
    for name, v in [("float", 0.0), ("float_frac", 0.5), ("string", "0"), ("bool", True),
                    ("null", None), ("neg", -1), ("big", 2**63), ("huge", 10**30)]:  # fmt: skip
        for where in ("scene_nodes", "children", "scene", "mesh"):
            dd = copy.deepcopy(d)
            if where == "scene_nodes":
                dd["scenes"] = [{"nodes": [v]}]
            elif where == "children":
                dd["nodes"][0]["children"] = [v]
            elif where == "scene":
                dd["scene"] = v
            else:
                dd["nodes"][1]["mesh"] = v
            out.append(_glb_case("F1", f"idx_{where}_{name}", dd))
    return out


def f2_cases(rng: random.Random) -> list[Case]:
    out = []
    d = base_doc()
    max_count = 60_000_000

    def acc(name, **upd):
        dd = copy.deepcopy(d)
        dd["accessors"][0].update(upd)
        out.append(_glb_case("F2", name, dd))

    acc("count_gt_view", count=7)
    acc("count_huge", count=10**9)
    acc("count_at_limit", count=max_count)
    acc("count_limit_plus1", count=max_count + 1)
    acc("count_2e7", count=20_000_000)
    acc("count_2pow64", count=2**64)
    acc("count_zero", count=0)
    acc("acc_offset_past_end", byteOffset=1000)
    acc("acc_offset_huge", byteOffset=10**30)
    acc("acc_offset_misaligned", byteOffset=1, count=5)
    acc("acc_offset_neg", byteOffset=-4)
    acc("type_mat4_count", type="MAT4", count=1)
    for name, upd in [
        ("view_len_gt_buffer", {"byteLength": 10_000}),
        ("view_off_past", {"byteOffset": 10_000}),
        ("view_off_huge", {"byteOffset": 2**70}),
        ("view_stride_small", {"byteStride": 4}),
        ("view_stride_1", {"byteStride": 1}),
        ("view_stride_0", {"byteStride": 0}),
        ("view_stride_huge", {"byteStride": 2**40}),
        ("view_stride_255", {"byteStride": 255}),
        ("view_len_zero", {"byteLength": 0}),
        ("view_len_neg", {"byteLength": -1}),
        ("view_buffer_oob", {"buffer": 5}),
    ]:
        dd = copy.deepcopy(d)
        dd["bufferViews"][0].update(upd)
        out.append(_glb_case("F2", name, dd))
    # stride huge with count large: start + (count-1)*stride compute path
    dd = copy.deepcopy(d)
    dd["bufferViews"][0]["byteStride"] = 12
    dd["accessors"][0]["count"] = 59_999_999
    out.append(_glb_case("F2", "stride12_count_6e7", dd))
    # buffer byteLength larger than the BIN chunk
    for bl in (121, 10**6, 2**40, 0, -1):
        dd = copy.deepcopy(d)
        dd["buffers"][0]["byteLength"] = bl
        out.append(_glb_case("F2", f"buffer_len_{bl}", dd))
    # index accessor count larger than view, and strip/fan expansion with big counts
    for mode in (4, 5, 6):
        dd = copy.deepcopy(d)
        dd["accessors"][1]["count"] = 25
        dd["meshes"][0]["primitives"][0]["mode"] = mode
        out.append(_glb_case("F2", f"idx_count_gt_view_mode{mode}", dd))
    # big but real index buffers for strips/fans: 1 MB of uint32 indices (all zeros → degenerate)
    big = base_blob() + b"\0" * (4 * 262_144)
    for mode in (5, 6):
        dd = copy.deepcopy(d)
        dd["buffers"][0]["byteLength"] = len(big)
        dd["bufferViews"].append({"buffer": 0, "byteOffset": 120, "byteLength": 4 * 262_144})
        dd["accessors"].append(
            {"bufferView": 2, "componentType": 5125, "count": 262_144, "type": "SCALAR"}
        )
        dd["meshes"][0]["primitives"][0].update({"indices": 2, "mode": mode})
        out.append(_glb_case("F2", f"real_1MB_indices_mode{mode}", dd, blob=big))
    # GLB container
    j = json.dumps(d).encode()
    j += b" " * (-len(j) % 4)
    blob = base_blob()

    def raw(name, b):
        out.append(Case("F2", name, b, "glb"))

    hdr = lambda total: struct.pack("<4sII", b"glTF", 2, total)  # noqa: E731
    jc = struct.pack("<II", len(j), 0x4E4F534A) + j
    bc = struct.pack("<II", len(blob), 0x004E4942) + blob
    body = jc + bc
    raw("glb_ok_control", hdr(12 + len(body)) + body)
    raw("glb_total_short", hdr(12 + len(body) - 4) + body)
    raw("glb_total_long", hdr(12 + len(body) + 4) + body)
    raw("glb_total_huge", hdr(2**32 - 1) + body)
    raw(
        "glb_json_len_huge",
        hdr(12 + len(body)) + struct.pack("<II", 2**32 - 8, 0x4E4F534A) + j + bc,
    )
    raw(
        "glb_bin_len_huge",
        hdr(12 + len(body)) + jc + struct.pack("<II", 2**32 - 8, 0x004E4942) + blob,
    )
    raw("glb_bin_len_short", hdr(12 + len(body)) + jc + struct.pack("<II", 8, 0x004E4942) + blob)
    zero = struct.pack("<II", 0, 0x12345678) * 20_000
    raw("glb_many_empty_chunks", hdr(12 + len(zero) + len(body)) + zero + body)
    raw("glb_bin_first", hdr(12 + len(body)) + bc + jc)
    raw("glb_no_bin", hdr(12 + len(jc)) + jc)
    raw("glb_two_json", hdr(12 + len(jc) * 2 + len(bc)) + jc + jc + bc)
    raw("glb_version1", struct.pack("<4sII", b"glTF", 1, 12 + len(body)) + body)
    raw("glb_trunc_in_chunk_header", hdr(12 + len(jc) + 4) + jc + b"\0\0\0\0")
    return out


def f3_cases(rng: random.Random) -> list[Case]:
    out = []
    d = base_doc()
    sp_ok = {"count": 1, "indices": {"bufferView": 1, "componentType": 5123},
             "values": {"bufferView": 0}}  # fmt: skip
    for name, a in [
        ("sparse_with_view", {"sparse": sp_ok}),
        ("sparse_no_view", {"sparse": sp_ok, "bufferView": None}),
        ("sparse_huge_count", {"sparse": {**sp_ok, "count": 10**9}}),
        ("sparse_no_view_count_2e7", {"sparse": {**sp_ok, "count": 20_000_000}, "bufferView": None, "count": 20_000_000}),
        ("sparse_wrong_type", {"sparse": "x"}),
        ("sparse_null", {"sparse": None}),
        ("no_view_count_2e7", {"bufferView": None, "count": 20_000_000}),
        ("no_view_key_absent", {"__del_bufferView": True}),
    ]:  # fmt: skip
        dd = copy.deepcopy(d)
        if a.pop("__del_bufferView", False):
            del dd["accessors"][0]["bufferView"]
        for k, v in a.items():
            if v is None and k == "bufferView":
                dd["accessors"][0].pop("bufferView", None)
            else:
                dd["accessors"][0][k] = v
        out.append(_glb_case("F3", name, dd))
    # sparse index accessor with no view, strip mode (the round-1 GI-V15 shape, larger)
    dd = copy.deepcopy(d)
    dd["accessors"].append({"componentType": 5125, "count": 20_000_000, "type": "SCALAR",
                            "sparse": {"count": 1, "indices": {"bufferView": 1, "componentType": 5123}, "values": {"bufferView": 1}}})  # fmt: skip
    dd["meshes"][0]["primitives"][0].update({"indices": 2, "mode": 5})
    out.append(_glb_case("F3", "sparse_index_strip_2e7", dd))
    return out


def f4_cases(rng: random.Random) -> list[Case]:
    out = []
    blob = base_blob()
    b64 = base64.b64encode(blob).decode()

    def g(name, uri, kw=None):
        d = base_doc(uri=uri)
        out.append(Case("F4", name, json.dumps(d).encode(), "gltf", kw=kw))

    g("ok_octet", "data:application/octet-stream;base64," + b64)
    g("ok_gltf_buffer", "data:application/gltf-buffer;base64," + b64)
    g("mime_text", "data:text/plain;base64," + b64)
    g("mime_empty", "data:;base64," + b64)
    g("not_base64", "data:application/octet-stream," + blob.hex())
    g("no_comma", "data:application/octet-stream;base64" + b64)
    g("whitespace", "data:application/octet-stream;base64," + b64[:20] + " \n" + b64[20:])
    g("bad_padding", "data:application/octet-stream;base64," + b64.rstrip("=") + "=")
    g("bad_chars", "data:application/octet-stream;base64," + b64[:-4] + "!!!!")
    g(
        "urlsafe",
        "data:application/octet-stream;base64,"
        + base64.urlsafe_b64encode(b"\xfb\xff" * 60).decode(),
    )
    g("percent_enc", "data:application/octet-stream;base64," + b64.replace("A", "%41"))
    g("percent_prefix", "data%3Aapplication/octet-stream;base64," + b64)
    g("upper_scheme", "DATA:application/octet-stream;base64," + b64)
    g("unicode", "data:application/octet-stream;base64," + b64[:10] + "é" + b64[10:])
    g("short_data", "data:application/octet-stream;base64," + base64.b64encode(blob[:60]).decode())
    g(
        "oversize_small_limit",
        "data:application/octet-stream;base64," + b64,
        kw={"limits": {"max_binary_bytes": 64}},
    )
    big = base64.b64encode(blob + b"\0" * 3_000_000).decode()
    g(
        "oversize_3MB_limit_1MB",
        "data:application/octet-stream;base64," + big,
        kw={"limits": {"max_binary_bytes": 1_000_000}},
    )
    g("params_charset", "data:application/octet-stream;charset=utf-8;base64," + b64)
    g("file_scheme", "file:///etc/passwd")
    g("http", "http://127.0.0.1:9/x.bin")
    g("relative_traversal", "../x.bin")
    g("javascript", "javascript:alert(1)")
    g("empty_uri", "")
    g("nul", "m.bin\u0000.txt")
    return out


ODD = [("null", None), ("true", True), ("int7", 7), ("float", 1.5), ("str", "x"), ("list", []),
       ("obj", {}), ("hugeint", 10**40), ("nest", [[[[[[[[[[{}]]]]]]]]]])]  # fmt: skip


def _paths(doc) -> list[tuple]:
    out = []

    def walk(x, p):
        out.append(p)
        if isinstance(x, dict):
            for k, v in x.items():
                walk(v, (*p, k))
        elif isinstance(x, list):
            for i, v in enumerate(x):
                walk(v, (*p, i))

    walk(doc, ())
    return out[1:]


def _set(doc, p, v):
    t = doc
    for k in p[:-1]:
        t = t[k]
    t[p[-1]] = v


def f5_cases(rng: random.Random) -> list[Case]:
    out = []
    d = base_doc()
    for p in _paths(d):
        for nm, v in ODD:
            dd = copy.deepcopy(d)
            _set(dd, p, copy.deepcopy(v))
            out.append(_glb_case("F5", "/".join(map(str, p)) + "=" + nm, dd))
    # top-level replaced members + top-level not an object
    for top in (
        "asset",
        "scenes",
        "nodes",
        "meshes",
        "buffers",
        "bufferViews",
        "accessors",
        "extensionsUsed",
        "extensionsRequired",
    ):
        for nm, v in ODD:
            dd = copy.deepcopy(d)
            dd[top] = copy.deepcopy(v)
            out.append(_glb_case("F5", f"{top}:={nm}", dd))
    for nm, v in ODD:
        out.append(
            Case(
                "F5",
                f"document={nm}",
                glb_bytes({}, base_blob(), json_raw=json.dumps(v).encode()),
                "glb",
            )
        )
    # seeded doubles, glTF text with data URI
    dg = base_doc(uri=data_uri(base_blob()))
    paths = _paths(dg)
    for i in range(200):
        dd = copy.deepcopy(dg)
        names = []
        for p in rng.sample(paths, 2):
            nm, v = rng.choice(ODD)
            try:
                _set(dd, p, copy.deepcopy(v))
            except (KeyError, IndexError, TypeError):
                continue
            names.append("/".join(map(str, p)) + "=" + nm)
        out.append(Case("F5", f"double{i}:" + ",".join(names), json.dumps(dd).encode(), "gltf"))
    return out


def f6_cases(rng: random.Random) -> list[Case]:
    out = []
    d = base_doc()

    def nodes(name, nl, roots=(0,), blob=None):
        dd = copy.deepcopy(d)
        dd["nodes"] = nl
        dd["scenes"] = [{"nodes": list(roots)}]
        out.append(_glb_case("F6", name, dd, blob=blob))

    nodes(
        "nested_scale_1e200",
        [{"scale": [1e200] * 3, "children": [1]}, {"mesh": 0, "scale": [1e200] * 3}],
    )
    nodes("scale_1e300", [{"mesh": 0, "scale": [1e300] * 3}])
    nodes("scale_1e120_volume_overflow", [{"mesh": 0, "scale": [1e120] * 3}])
    nodes(
        "nested_translation_1e308",
        [
            {"translation": [1e308, 0, 0], "children": [1]},
            {"mesh": 0, "translation": [1e308, 0, 0]},
        ],
    )
    nodes("matrix_1e200_nested", [{"matrix": [1e200, 0, 0, 0, 0, 1e200, 0, 0, 0, 0, 1e200, 0, 0, 0, 0, 1], "children": [1]},
                                  {"mesh": 0, "matrix": [1e200, 0, 0, 0, 0, 1e200, 0, 0, 0, 0, 1e200, 0, 0, 0, 0, 1]}])  # fmt: skip
    nodes("matrix_zero", [{"mesh": 0, "matrix": [0] * 16}])
    nodes(
        "matrix_perspective_row",
        [{"mesh": 0, "matrix": [1, 0, 0, 5, 0, 1, 0, 5, 0, 0, 1, 5, 0, 0, 0, 0]}],
    )
    nodes("matrix_nan_string", [{"mesh": 0, "matrix": ["NaN"] * 16}])
    nodes("quat_zero", [{"mesh": 0, "rotation": [0, 0, 0, 0]}])
    nodes("quat_tiny", [{"mesh": 0, "rotation": [1e-320, 0, 0, 0]}])
    nodes("quat_huge", [{"mesh": 0, "rotation": [1e308, 1e308, 0, 0]}])
    nodes("scale_zero", [{"mesh": 0, "scale": [0, 0, 0]}])
    nodes("scale_negative_one_axis", [{"mesh": 0, "scale": [-1, 1, 1]}])
    nodes(
        "matrix_and_trs",
        [
            {
                "mesh": 0,
                "matrix": [2, 0, 0, 0, 0, 2, 0, 0, 0, 0, 2, 0, 0, 0, 0, 1],
                "scale": [3, 3, 3],
            }
        ],
    )
    # vertex data
    for nm, val in [
        ("nan", float("nan")),
        ("inf", float("inf")),
        ("f32max", 3.4e38),
        ("big1e30", 1e30),
        ("sub", 1e-45),
    ]:
        v = OCT_V.astype("<f8").copy()
        v[0, 0] = val if nm in ("nan", "inf") else v[0, 0]
        if nm in ("f32max", "big1e30", "sub"):
            v = v * val
        blob = v.astype("<f4").tobytes() + OCT_T.tobytes()
        nodes(f"vertex_{nm}", [{"mesh": 0}], blob=blob)
    # index accessors with other component types
    for nm, ct, arr in [
        ("float_idx_integral", 5126, OCT_T.astype("<f4")),
        ("float_idx_frac", 5126, OCT_T.astype("<f4") + np.float32(0.5)),
        ("byte_idx", 5120, OCT_T.astype("i1")),
        ("short_idx_neg", 5122, -OCT_T.astype("<i2") - 1),
        ("ubyte_idx", 5121, OCT_T.astype("u1")),
        ("uint_idx", 5125, OCT_T.astype("<u4")),
    ]:
        dd = copy.deepcopy(d)
        ib = arr.tobytes()
        blob = OCT_V.tobytes() + ib + b"\0" * (-len(ib) % 4)
        dd["buffers"][0]["byteLength"] = len(blob)
        dd["bufferViews"][1]["byteLength"] = len(ib)
        dd["accessors"][1]["componentType"] = ct
        out.append(_glb_case("F6", nm, dd, blob=blob))
    # integer POSITION: values 2× the octahedron, normalized or not
    for nm, ct, dt, norm, scale in [
        ("pos_ubyte_norm", 5121, "u1", True, 255), ("pos_byte_norm", 5120, "i1", True, 127),
        ("pos_short_raw", 5122, "<i2", False, 1), ("pos_short_norm", 5122, "<i2", True, 32767),
        ("pos_ushort_norm", 5123, "<u2", True, 65535), ("pos_uint", 5125, "<u4", False, 1),
    ]:  # fmt: skip
        dd = copy.deepcopy(d)
        if dt in ("u1", "<u2", "<u4"):
            # non-negative: shifted octahedron. Normalized values must fit the type (round 3,
            # GI-R2-B2 fixture fix): the shifted octahedron spans 0…2, so it is stored as
            # (v + 1)·(scale // 2) ∈ {0, 127, 254} (UBYTE) / {0, 32767, 65534} (USHORT); the
            # round-2 fixture stored (v + 1)·scale, which wraps (510 → 254, 131070 → 65534).
            vv = (OCT_V + 1.0) * ((scale // 2) if norm else 2)
        else:
            vv = OCT_V * (scale if norm else 2)
        vb = np.round(vv).astype(dt)
        comp = np.dtype(dt).itemsize
        # each VEC3 element padded to 4-byte boundary by spec; use stride = 4·ceil(3·comp/4)
        stride = 4 * -(-3 * comp // 4)
        raw = b"".join(row.tobytes() + b"\0" * (stride - 3 * comp) for row in vb)
        blob = raw + OCT_T.tobytes()
        dd["buffers"][0]["byteLength"] = len(blob)
        dd["bufferViews"][0] = {
            "buffer": 0,
            "byteOffset": 0,
            "byteLength": len(raw),
            "byteStride": stride,
        }
        dd["bufferViews"][1]["byteOffset"] = len(raw)
        dd["accessors"][0] = {
            "bufferView": 0,
            "componentType": ct,
            "count": 6,
            "type": "VEC3",
            "normalized": norm,
        }
        # spec-correct volume [GLTF2 §3.11 / KHR_mesh_quantization]: normalized signed →
        # values/scale (octahedron, V = 4/3); normalized unsigned → (v + 1)·(scale // 2)/scale,
        # an octahedron of half-diagonal (scale // 2)/scale; raw ints → 2× octahedron, V = 8·4/3
        if not norm:
            ev = 8 * OCT_VOL
        elif dt in ("u1", "<u2", "<u4"):
            ev = OCT_VOL * ((scale // 2) / scale) ** 3
        else:
            ev = OCT_VOL
        out.append(_glb_case("F6", nm, dd, blob=blob, expect_vol=ev))
    dd = copy.deepcopy(d)
    dd["accessors"][0].update({"type": "MAT4", "count": 1})
    dd["bufferViews"][0]["byteLength"] = 72
    out.append(_glb_case("F6", "pos_mat4", dd))
    dd = copy.deepcopy(d)
    dd["accessors"][0].update({"type": "VEC4", "count": 4})
    out.append(_glb_case("F6", "pos_vec4", dd))
    # control: base file, expect V = 4/3
    out.append(_glb_case("F6", "control_base", copy.deepcopy(d), expect_vol=OCT_VOL))
    return out


def _grid_sphere(nu: int, nv: int):
    """Closed UV sphere with nu·(nv−1)+2 vertices and 2·nu·(nv−1) triangles."""
    th = np.linspace(0, np.pi, nv + 1)[1:-1]
    ph = np.linspace(0, 2 * np.pi, nu, endpoint=False)
    T, P = np.meshgrid(th, ph, indexing="ij")
    v = np.c_[
        np.sin(T).ravel() * np.cos(P).ravel(),
        np.sin(T).ravel() * np.sin(P).ravel(),
        np.cos(T).ravel(),
    ]
    v = np.vstack([[0, 0, 1], v, [0, 0, -1]]).astype("<f4")
    tris = []
    for j in range(nu):
        j1 = (j + 1) % nu
        tris.append((0, 1 + j, 1 + j1))
    for i in range(nv - 2):
        for j in range(nu):
            j1 = (j + 1) % nu
            a, b = 1 + i * nu + j, 1 + i * nu + j1
            c, dd = a + nu, b + nu
            tris += [(a, c, dd), (a, dd, b)]
    last = len(v) - 1
    base = 1 + (nv - 2) * nu
    for j in range(nu):
        tris.append((base + j, last, base + (j + 1) % nu))
    return v, np.array(tris, dtype="<u4")


def f7_cases(rng: random.Random) -> list[Case]:
    out = []
    v, t = _grid_sphere(200, 101)  # 20 002 vertices, 40 000 triangles → ~0.72 MB
    blob = v.tobytes() + t.tobytes()

    def doc(n_nodes, n_prims):
        prim = {"attributes": {"POSITION": 0}, "indices": 1}
        return {
            "asset": {"version": "2.0"},
            "scenes": [{"nodes": list(range(n_nodes))}],
            "nodes": [{"mesh": 0, "translation": [3.0 * i, 0, 0]} for i in range(n_nodes)],
            "meshes": [{"primitives": [prim] * n_prims}],
            "buffers": [{"byteLength": len(blob)}],
            "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": v.nbytes},
                            {"buffer": 0, "byteOffset": v.nbytes, "byteLength": t.nbytes}],
            "accessors": [{"bufferView": 0, "componentType": 5126, "count": len(v), "type": "VEC3"},
                          {"bufferView": 1, "componentType": 5125, "count": t.size, "type": "SCALAR"}],
        }  # fmt: skip

    # 40 000 triangles per instance; 20 M triangles = 500 instances; 20 002·k vertices
    for nn, npr in [
        (10, 1),
        (100, 1),
        (250, 1),
        (499, 1),
        (500, 1),
        (501, 1),
        (1, 499),
        (1, 501),
        (20, 25),
    ]:
        out.append(Case("F7", f"inst_nodes{nn}_prims{npr}", glb_bytes(doc(nn, npr), blob), "glb"))
    return out


def f8_cases(rng: random.Random) -> list[Case]:
    out = []
    d = base_doc(uri=data_uri(base_blob()))
    pre = json.dumps(d)[:-1] + ', "extras": '
    for unit, nm in [("[]", "lists"), ("{}", "objects"), ('"a"', "strings"), ("0.5", "floats")]:
        for mb in (16, 60):
            n = (mb * 2**20 - len(pre) - 3) // (len(unit) + 1)
            body = (pre + "[" + ",".join([unit] * n) + "]}").encode()
            out.append(Case("F8", f"extras_{nm}_{mb}MB", body, "gltf"))
    return out


FAMILIES = {"F1": f1_cases, "F2": f2_cases, "F3": f3_cases, "F4": f4_cases, "F5": f5_cases,
            "F6": f6_cases, "F7": f7_cases, "F8": f8_cases}  # fmt: skip


# ----------------------------------------------------------------------------- child probe
PROBE = r"""
import dataclasses, json, math, os, sys, threading, time
from aeroforge.portable.limits import peak_rss_bytes
LIMIT_MB = float(sys.argv[3])
def rss_mb():
    return peak_rss_bytes() / 2**20
r0 = rss_mb()
def watchdog():
    while True:
        time.sleep(0.02)
        if rss_mb() - r0 > LIMIT_MB:
            sys.stdout.write(json.dumps({"outcome": "rss_kill", "exc": "", "s": time.perf_counter() - t0, "rss_mb": rss_mb() - r0}) + "\n")
            sys.stdout.flush()
            os._exit(97)
import aeroforge.io as aio
from aeroforge.io import GeometryImportError, import_geometry
path, kw = sys.argv[1], json.loads(sys.argv[2])
if "limits" in kw:
    kw["limits"] = aio.Limits(**kw["limits"])
r0 = rss_mb()
t0 = time.perf_counter()
threading.Thread(target=watchdog, daemon=True).start()
def nonfinite(x, p=""):
    if isinstance(x, float):
        return "" if math.isfinite(x) else (p or "/")
    it = x.items() if isinstance(x, dict) else enumerate(x) if isinstance(x, (list, tuple)) else ()
    for k, v in it:
        r = nonfinite(v, f"{p}/{k}")
        if r:
            return r
    return ""
out = {}
try:
    res = import_geometry(path, **kw)
    bad = nonfinite(res.model.model_dump())
    vol = None
    for rp in res.solver_hints.get("reference_properties", {}).values():
        dd = dataclasses.asdict(rp)
        bad = bad or nonfinite(dd, "/reference_properties")
        vol = dd.get("volume")
    for m in (res.reference_meshes or {}).values():
        import numpy as np
        if not np.all(np.isfinite(m.vertices)):
            bad = bad or "reference mesh vertices"
        out["nv"] = int(len(m.vertices))
        # the bytes the result's meshes hold (their stored arrays): resident at the peak on
        # any platform, so a peak growth below it is a broken measurement (#267)
        out["mesh_bytes"] = out.get("mesh_bytes", 0) + sum(
            v.nbytes for v in vars(m).values() if isinstance(v, np.ndarray))
    out.update({"outcome": "ok_nonfinite" if bad else "ok", "exc": "", "msg": bad, "volume": vol})
except GeometryImportError as e:
    out.update({"outcome": "typed", "exc": type(e).__name__, "msg": str(e)[:240]})
except BaseException as e:
    out.update({"outcome": "untyped", "exc": type(e).__name__, "msg": str(e)[:240]})
out["s"] = time.perf_counter() - t0
out["rss_mb"] = rss_mb() - r0
print(json.dumps(out))
"""


def run_case(
    case: Case, work: Path, *, timeout: float = 20.0, rss_limit_mb: float = 2048.0
) -> dict:
    d = work / f"{case.family}_{zlib.crc32(case.name.encode()):08x}"
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"m.{case.ext}"
    p.write_bytes(case.data)
    for n, b in case.extra.items():
        (d / n).write_bytes(b)
    t0 = time.perf_counter()
    try:
        r = subprocess.run(
            [sys.executable, "-I", "-c", PROBE, str(p), json.dumps(case.kw), str(rss_limit_mb)],
            capture_output=True, text=True, timeout=timeout, cwd=d,
        )  # fmt: skip
        lines = [s for s in r.stdout.splitlines() if s.startswith("{")]
        row = json.loads(lines[-1]) if lines else {
            "outcome": "crash", "exc": f"exit {r.returncode}", "msg": r.stderr[-300:], "s": time.perf_counter() - t0, "rss_mb": float("nan")}  # fmt: skip
    except subprocess.TimeoutExpired:
        row = {"outcome": "timeout", "exc": "", "s": timeout, "rss_mb": float("nan")}
    row.update({"family": case.family, "case": case.name, "bytes": len(case.data)})
    if case.expect_vol is not None and row.get("outcome") == "ok":
        vol = row.get("volume")
        row["expect_vol"] = case.expect_vol
        if vol is None or abs(vol - case.expect_vol) > 1e-6 * case.expect_vol:
            row["outcome"] = "ok_wrong"
    for f in d.iterdir():
        f.unlink()
    d.rmdir()
    return row


def classify(row: dict) -> str:
    """'pass' if the row meets the E3 criterion of its family, else 'FAIL'."""
    o = row["outcome"]
    fam = row["family"]
    if o not in ("ok", "typed"):
        return "FAIL"
    if fam in ("F1", "F2", "F3", "F4", "F5", "F6"):
        return "pass" if row["s"] <= 5.0 and row["rss_mb"] <= 200.0 else "FAIL"
    if fam == "F7":
        return (
            "pass"
            if (o == "typed" and "LimitExceeded" in row.get("exc", ""))
            or (row["s"] <= 30.0 and row["rss_mb"] <= 1024.0)
            else "FAIL"
        )
    if fam == "F8":
        return "pass" if row["rss_mb"] <= 10 * row["bytes"] / 2**20 + 100.0 else "FAIL"
    return "FAIL"


def main(argv: list[str]) -> None:
    import argparse

    ap = argparse.ArgumentParser()
    ap.add_argument("outdir")
    ap.add_argument("--families", default=",".join(FAMILIES))
    ap.add_argument("--seed", type=int, default=20261210)
    ap.add_argument("--jobs", type=int, default=3)
    a = ap.parse_args(argv)
    out = Path(a.outdir)
    out.mkdir(parents=True, exist_ok=True)
    work = out / "work"
    cases: list[Case] = []
    for fam in a.families.split(","):
        rng = random.Random(zlib.crc32(f"{fam}:{a.seed}".encode()))
        cases += FAMILIES[fam](rng)
    print(f"seed {a.seed}: {len(cases)} cases", flush=True)
    rows = []
    with ThreadPoolExecutor(a.jobs) as ex, (out / "results.jsonl").open("a") as fh:
        for row in ex.map(
            lambda c: run_case(c, work, timeout=60.0 if c.family in ("F7", "F8") else 20.0), cases
        ):
            row["verdict"] = classify(row)
            fh.write(json.dumps(row) + "\n")
            fh.flush()
            rows.append(row)
    summary: dict = {}
    for r in rows:
        s = summary.setdefault(
            r["family"], {"n": 0, "outcomes": {}, "max_s": 0.0, "max_rss_mb": 0.0, "FAIL": 0}
        )
        s["n"] += 1
        s["outcomes"][r["outcome"]] = s["outcomes"].get(r["outcome"], 0) + 1
        s["max_s"] = max(s["max_s"], r["s"])
        if r["rss_mb"] == r["rss_mb"]:
            s["max_rss_mb"] = max(s["max_rss_mb"], r["rss_mb"])
        s["FAIL"] += r["verdict"] == "FAIL"
    print(json.dumps(summary, indent=1))
    for r in rows:
        if r["verdict"] == "FAIL":
            print("FAIL", json.dumps(r))


if __name__ == "__main__":
    main(sys.argv[1:])
