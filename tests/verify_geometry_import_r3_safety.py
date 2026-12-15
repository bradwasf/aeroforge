"""Round-3 verification of the glTF and OBJ fixes (B1–B5) and the #27 topology note
(verify/geometry-import-r3, PR #42 fix round 2 at 290c43c).

Expectations R3-B1 to R3-B5 and R3-#27 were committed before running (cf99ca5).
Every file is written by
the verifier's generators in ``tests/data/geometry_import_verify/r3/tools/``. Each import runs
in round 2's child probes (``gltf_fuzz.run_case``, ``obj_mem.run``): a ``python -I``
subprocess with an RSS watchdog, which reports the peak RSS growth over the import.
"""

from __future__ import annotations

import math
import random
import sys
import zlib
from pathlib import Path

import numpy as np
import pytest

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE / "data" / "geometry_import_verify" / "r2" / "tools"))
sys.path.insert(0, str(HERE / "data" / "geometry_import_verify" / "r3" / "tools"))

import gltf_fuzz as G  # noqa: E402
import gltf_r3  # noqa: E402
import json_r3  # noqa: E402
import nonfinite_r3  # noqa: E402
import obj_mem as OM  # noqa: E402
import obj_r3  # noqa: E402

from aeroforge.io import GeometryImportError, Limits, import_geometry  # noqa: E402
from aeroforge.io import reference as R  # noqa: E402
from aeroforge.io.report import ImportReport  # noqa: E402

MB = 2**20


def _by_name(cases):
    return {c[0].name if isinstance(c, tuple) else c.name: c for c in cases}


# ------------------------------------------------------------------------------ R3-B1
B1 = ["gltf_scale_1e+62", "gltf_scale_1e+103", "gltf_scale_1e+155", "gltf_nested_1e62",
      "gltf_offset_1e+154", "obj_scale_1e+62", "obj_scale_1e+103", "obj_scale_1e+200",
      "obj_offset_1e+154", "stl_scale_1e+62", "stl_scale_1e+155", "gltf_scale_3e+61"]  # fmt: skip


@pytest.mark.parametrize("name", B1)
def test_r3_b1_no_nonfinite_import(tmp_path, name):
    """Finite inputs whose area (s²), volume (s³) or inertia (s⁵) overflow are refused with a
    typed error; no successful import holds a non-finite number."""
    row = G.run_case(_by_name(nonfinite_r3.cases())[name], tmp_path, timeout=30.0, rss_limit_mb=500)
    assert row["outcome"] in ("ok", "typed"), row


# ------------------------------------------------------------------------------ R3-B2
def _f6(name: str) -> G.Case:
    return _by_name(G.f6_cases(random.Random(zlib.crc32(b"F6:20261210"))))[name]


@pytest.mark.parametrize(
    "name", ["pos_ubyte_norm", "pos_ushort_norm", "pos_byte_norm", "pos_short_norm"]
)
def test_r3_b2_normalized_position_refused(tmp_path, name):
    p = tmp_path / "n.glb"
    p.write_bytes(_f6(name).data)
    with pytest.raises(GeometryImportError, match="normalized"):
        import_geometry(p, mass=1.0)


@pytest.mark.xfail(strict=True, reason=(
    "GI-R3-B2 (minor): a non-normalized integer POSITION (SHORT; also UNSIGNED_INT, which no "
    "glTF spec or extension allows for POSITION) is read as raw integers and reported "
    "'mapped' with no entry, without KHR_mesh_quantization in extensionsUsed (core glTF 2.0 "
    "§3.7.2.1: POSITION is float VEC3). The normalized case is refused; this one is not. "
    "pos_short_raw: V = 10.667 m³ (2× octahedron), no report entry."))  # fmt: skip
@pytest.mark.parametrize("name", ["pos_short_raw", "pos_uint"])
def test_r3_b2_integer_position_without_quantization_refused_or_reported(tmp_path, name):
    p = tmp_path / "r.glb"
    p.write_bytes(_f6(name).data)
    try:
        r = import_geometry(p, mass=1.0)
    except GeometryImportError:
        return
    assert any("integer" in (e.item + e.message).lower() for e in r.report.entries)


# ------------------------------------------------------------------------------ R3-B3
def _b3(name: str, tmp_path: Path, rss_limit_mb: float) -> dict:
    case, tris = _by_name(gltf_r3.cases())[name]
    row = G.run_case(case, tmp_path, timeout=90.0, rss_limit_mb=rss_limit_mb)
    row["tris"] = tris
    return row


@pytest.mark.parametrize("ext", ["KHR_draco_mesh_compression", "EXT_meshopt_compression"])
def test_r3_b3_compressed_extensions(tmp_path, ext):
    """Required: refused (typed). Optional: imported from the plain accessors (V = 4/3)."""
    req = _b3(f"ext_{ext}_req", tmp_path, 300)
    opt = _b3(f"ext_{ext}_opt", tmp_path, 300)
    assert req["outcome"] == "typed" and ext in req["msg"], req
    assert opt["outcome"] == "ok" and opt["volume"] == pytest.approx(4 / 3, rel=1e-6), opt


@pytest.mark.xfail(strict=True, reason=(
    "#49 superseded the claim: Mesh.topology fell from ~357 to ~33 B per triangle, and the "
    "documented end-to-end cost (Limits.max_triangles) is now 0.3-0.5 KB. This file measured "
    "111.9 MiB / 347 140 = 338 B, below the 0.4 KB floor. Body unchanged; replacement: "
    "test_r3_b3_per_triangle_cost_claim_after_49."))  # fmt: skip
def test_r3_b3_per_triangle_cost_claim(tmp_path):
    """'≈ 0.6 KB end to end per produced triangle': 0.4–0.9 KB pre-registered. A 1 MB file of
    UNSIGNED_BYTE TRIANGLES (347 140 triangles, no instancing)."""
    row = _b3("tri_ubyte_1.0MB", tmp_path, 1500)
    assert row["outcome"] == "ok", row
    assert 400 <= row["rss_mb"] * MB / row["tris"] <= 900, row


def test_r3_b3_per_triangle_cost_claim_after_49(tmp_path):
    """Replacement after #49 (implementer, not verifier). The claim in
    ``Limits.max_triangles`` is now '0.3–0.5 KB end to end per produced triangle', measured on
    OBJ imports (289–486 B). The band is that documented claim, 300–500 B. Disclosure: this
    file (1 MB of UNSIGNED_BYTE TRIANGLES, 347 140 triangles) had already measured 338 B when
    this test was written, so the band is not pre-registered for this case.

    The ceiling (500 B) is what the import limits rely on. The floor is only a sanity check
    and was lowered to 250 B in PR #143: reading through file descriptors (the import read
    policy) shifted the allocator's layout so that this file's peak fell from ~110 MiB
    (331-335 B) to ~93 MiB (281-283 B), with the same mesh and the same result (measured four
    times each, before and after). A cheaper import only makes the ceilings more conservative.

    The floor is no longer a figure measured on macOS: on Windows the peak is the peak working
    set (``PeakWorkingSetSize``), which the memory manager trims and the Windows heap lays out
    differently, and Windows arm64 measured 244-246 B here (#267). It is now the bytes the
    result's meshes hold, all written and so resident at the peak on every platform (28 B per
    triangle here: int64 triangles and int32 components); a reading below it means the
    measurement is broken. The ceiling, the documented claim, is unchanged."""
    row = _b3("tri_ubyte_1.0MB", tmp_path, 1500)
    assert row["outcome"] == "ok", row
    assert row["mesh_bytes"] >= 28 * row["tris"], row  # the result holds what it should
    assert row["mesh_bytes"] <= row["rss_mb"] * MB <= 500 * row["tris"], row


def test_r3_b3_stored_triangle_can_be_one_byte():
    """The budget's premise is 'a stored triangle needs ≥ 18 B'. A TRIANGLE_STRIP with
    UNSIGNED_BYTE indices stores one triangle per index byte, and the importer accepts it.
    Recorded as a fact (it passes), used by GI-R3-B3."""
    case, tris = _by_name(gltf_r3.cases())["strip_ubyte_0.5MB"]
    assert tris / len(case.data) > 0.98  # ≥ 0.98 triangles per byte, against 1/18 assumed


# GI-R3-B3 fixed: Limits.max_triangles 1.5 M (marker removed).
@pytest.mark.parametrize("name", ["pad_2.0MB_max_instances", "pad_1.5MB_max_instances"])
def test_r3_b3_file_under_2MB_within_1GB(tmp_path, name):
    row = _b3(name, tmp_path, 1100)
    assert row["outcome"] in ("ok", "typed") and row["rss_mb"] <= 1024 and row["s"] <= 30, row


# ------------------------------------------------------------------------------ R3-B4
@pytest.mark.parametrize("name", ["string_60MB", "number_60MB", "escapes_60MB", "nest_999k"])
def test_r3_b4_json_shapes_bounded(tmp_path, name):
    """Shapes without '[', '{' or ','; and nesting just under the value limit: ok or typed,
    peak RSS growth ≤ 10 × file + 100 MB."""
    row = G.run_case(_by_name(json_r3.cases())[name], tmp_path, timeout=120.0, rss_limit_mb=1500)
    assert row["outcome"] in ("ok", "typed"), row
    assert row["rss_mb"] <= 10 * row["bytes"] / MB + 100, row


def test_r3_b4_value_limit_refuses_legitimate_scene_at_node_limit(tmp_path):
    """Report-only fact (passes): a 100 000-node scene (max_gltf_nodes) with TRS on each node
    has ~1.6 M JSON values and is refused by max_gltf_json_values (1 M) with a typed error that
    names the limit. The node limit is unreachable for such files."""
    row = G.run_case(_by_name(json_r3.cases())["nodes_trs_100k"], tmp_path, timeout=60.0)
    assert row["outcome"] == "typed" and "max_gltf_json_values" in row["msg"], row


# ------------------------------------------------------------------------------ R3-B5
def _read(text: str) -> tuple[np.ndarray, np.ndarray, ImportReport]:
    rep = ImportReport("obj", "t.obj")
    v, t, _ = R.read_obj(text.encode(), "t.obj", Limits(), rep)
    return v, t, rep


def _area(v, t) -> float:
    return float(
        0.5
        * np.linalg.norm(np.cross(v[t[:, 1]] - v[t[:, 0]], v[t[:, 2]] - v[t[:, 0]]), axis=1).sum()
    )


_VS = "v 0 0 0\nv 1 0 0\nv 1 1 0\nv 0 1 0\nv 0.5 1.5 0\nv -0.5 0.5 0\nv 2 0 0\nv 2 1 0\n"


def test_r3_b5_simple_faces_unchanged():
    """Simple polygons: exactly the plain fan (i0, ik, ik+1), in order; no report entry."""
    _, t, rep = _read(_VS + "f 1 2 3 4\nf 4 3 5\nf 1 4 6\nf 2 7 8 3\n")
    fan = [[0, 1, 2], [0, 2, 3], [3, 2, 4], [0, 3, 5], [1, 6, 7], [1, 7, 2]]
    used = sorted({i for f in fan for i in f})
    remap = {o: n for n, o in enumerate(used)}
    assert t.tolist() == [[remap[i] for i in f] for f in fan]
    assert not any("repeat" in e.item for e in rep.entries)


def test_r3_b5_consecutive_repeats_change_nothing():
    """'f 1 2 2 3 4' and 'f 1 2 3 4 1' are the quad 'f 1 2 3 4': same triangles and area."""
    base = _read(_VS + "f 1 2 3 4\n")
    for f in ("f 1 2 2 3 4\n", "f 1 2 3 4 1\n", "f 1 1 2 3 3 4\n"):
        v, t, _ = _read(_VS + f)
        assert t.tolist() == base[1].tolist() and _area(v, t) == _area(*base[:2]), f


def test_r3_b5_non_simple_polygon_keeps_distinct_triangles_and_reports():
    """Bow-tie 'f 1 2 3 1 4 6' → fan (1,2,3), (1,3,1)×, (1,1,4)×, (1,4,6): two distinct
    triangles, area 0.5 + 0.25 (plus the separate face 1 2 3: 0.5); one 'repeat a vertex' entry with the count."""
    v, t, rep = _read(_VS + "f 1 2 3 1 4 6\nf 1 2 3\n")
    assert len(t) == 3 and _area(v, t) == pytest.approx(1.25, abs=1e-15)
    (e,) = [e for e in rep.entries if "repeat a vertex" in e.item]
    assert e.status == "approximated" and "(1)" in e.item


@pytest.mark.xfail(strict=True, reason=(
    "GI-R3-B5 (minor): read_obj enforces Limits.max_line_length (1 M) only on continued lines; "
    "one face line of the whole file is split into a list of bytes objects and a list of ints "
    "(~40 B per 2-byte index). Parse peak: 4 MB 'f 1 2 … 9 1 2 …' → 61 MB (15.3×), 16 MB → "
    "226 MB (14.1×); 36 MB of distinct indices → 493 MB (13.6×). Criterion ≤ 10× (E16/R3-B5). "
    "Round 2's repeated-vertex lines are fixed (0.1 MB)."))  # fmt: skip
def test_r3_b5_giant_line_parse_within_10x(tmp_path):
    p = tmp_path / "g.obj"
    obj_r3.write(p, "giant_rep", 4)
    r = OM.run("parse", p, "obj", 200.0)
    assert not r.get("killed") and r["rss_mb"] <= 10 * p.stat().st_size / MB, r


# ------------------------------------------------------------------------------ R3-#27
# GI-R3-B6 fixed: Limits.max_triangles 1.5 M (marker removed).
def test_r3_27_obj_worst_case_end_to_end_within_2GB(tmp_path):
    """Measured cost per triangle on a 4 MB file × the largest triangle count the limits admit
    (min(max_triangles, file-limit triangles)) ≤ 2 GiB."""
    p = tmp_path / "p.obj"
    obj_r3.write(p, "poly9", 4)
    r = OM.run("full", p, "obj", 1500.0)
    assert not r.get("killed"), r
    per_tri = r["rss_mb"] * MB / r["nt"]
    lim = Limits()
    max_tris = min(lim.max_triangles, lim.max_file_bytes * 7 // 18)
    assert per_tri * max_tris <= 2 * 2**30, (per_tri, max_tris, per_tri * max_tris / 2**30)


def test_r3_27_stl_binary_at_file_limit_is_bounded():
    """Report-only fact: binary STL is 50 B per facet, so the 64 MB limit admits 1.34 M
    triangles (measured end to end: 903 MB)."""
    lim = Limits()
    assert (lim.max_file_bytes - 84) // 50 < 1.4e6
    assert math.isfinite(lim.max_file_bytes)
