"""Round-2 safety verification of the geometry importers (verify/geometry-import-r2, PR #42).

Expectations E3 (glTF/GLB fuzzing, families F1–F8), E15 (XML encodings, GI-V17) and E16
(OBJ memory, GI-V18) were committed before running (validation/reports/
geometry-import-verification.md §R2.1). The case generator is the verifier's round-2 fuzzer
`tests/data/geometry_import_verify/r2/tools/gltf_fuzz.py`; the full campaigns (1018 glTF/GLB
cases, 117 encoding cases, the memory attribution) are in the report. Here: a seeded subset
that must stay clean, and a strict-xfail reproducer per defect.

Each glTF case runs in a child process (``python -I``) with a wall limit and an RSS watchdog
(``gltf_fuzz.run_case``). Criteria (pre-registered): F1–F6 only ok or a GeometryImportError
subclass, ≤ 5 s, ≤ 200 MB peak RSS growth, and no successful import holds a non-finite value;
F7 refused by a limit or ≤ 30 s and ≤ 1 GB for a file ≤ 2 MB; F8 ≤ 10 × file size + 100 MB.
"""

from __future__ import annotations

import math
import random
import sys
import zlib
from pathlib import Path

import pytest

from aeroforge.io import GeometryImportError, import_geometry

TOOLS = Path(__file__).parent / "data" / "geometry_import_verify" / "r2" / "tools"
sys.path.insert(0, str(TOOLS))
import gltf_fuzz as G  # noqa: E402
import xml_enc as X  # noqa: E402

SEED = 20261210


def _cases(fam: str) -> dict[str, G.Case]:
    rng = random.Random(zlib.crc32(f"{fam}:{SEED}".encode()))
    return {c.name: c for c in G.FAMILIES[fam](rng)}


def _run(case: G.Case, tmp_path: Path, **kw) -> dict:
    row = G.run_case(case, tmp_path, **kw)
    row["verdict"] = G.classify(row)
    return row


# ----------------------------------------------------------------------------- holds
F1_SUBSET = ["dag30", "diamond", "wide_shared_child_1000", "dag30_noscene", "self_cycle", "cycle100",
             "cycle_no_root", "scene_lists_twice", "chain65", "chain5000", "idx_children_float_frac",
             "idx_scene_huge"]  # fmt: skip
F2_SUBSET = ["count_huge", "count_at_limit", "count_2e7", "acc_offset_huge", "view_stride_small",
             "view_stride_huge", "stride12_count_6e7", "buffer_len_1099511627776",
             "real_1MB_indices_mode5", "glb_json_len_huge", "glb_many_empty_chunks"]  # fmt: skip
F3_F4_SUBSET = [("F3", n) for n in ("sparse_no_view_count_2e7", "no_view_count_2e7", "sparse_index_strip_2e7")] + [
    ("F4", n) for n in ("whitespace", "percent_enc", "oversize_3MB_limit_1MB", "file_scheme", "nul")]  # fmt: skip


@pytest.mark.parametrize("name", F1_SUBSET)
def test_e3_f1_node_graphs_clean(tmp_path, name):
    r = _run(_cases("F1")[name], tmp_path)
    assert r["verdict"] == "pass", r


@pytest.mark.parametrize("name", F2_SUBSET)
def test_e3_f2_declared_counts_clean(tmp_path, name):
    r = _run(_cases("F2")[name], tmp_path)
    assert r["verdict"] == "pass", r


@pytest.mark.parametrize(("fam", "name"), F3_F4_SUBSET)
def test_e3_f3_f4_sparse_and_data_uris_clean(tmp_path, fam, name):
    r = _run(_cases(fam)[name], tmp_path)
    assert r["verdict"] == "pass", r


def test_e3_f5_wrong_types_seeded_subset(tmp_path):
    """40 of the 839 F5 cases (seeded choice): only ok/typed, ≤ 5 s, ≤ 200 MB each."""
    cases = list(_cases("F5").values())
    pick = random.Random(SEED).sample(cases, 40)
    bad = [r for r in (_run(c, tmp_path) for c in pick) if r["verdict"] != "pass"]
    assert not bad, bad


def test_e3_f6_control_and_index_types(tmp_path):
    c = _cases("F6")
    for name in ("control_base", "byte_idx", "float_idx_frac", "short_idx_neg", "pos_short_raw",
                 "vertex_nan", "quat_zero", "matrix_nan_string", "pos_mat4"):  # fmt: skip
        r = _run(c[name], tmp_path)
        assert r["verdict"] == "pass", r


ENC = ["decl='UTF-1'_in_utf8", "decl='rot13'_in_utf8", "decl='idna'_in_utf8", "decl='utf-7'_in_utf8",
       "decl='cp500'_in_utf8", "bom_utf8_decl_utf16", "utf16_real", "latin1_decl_high_bytes",
       "decl_single_quotes_unknown"]  # fmt: skip


@pytest.mark.parametrize("fmt", list(X.FORMATS))
def test_e15_xml_encodings_typed(tmp_path, fmt):
    """GI-V17 re-check: unusual or hostile encoding declarations and BOMs → success or a
    GeometryImportError, in every XML format (full set: 117 cases in the report)."""
    src, name, kw = X.FORMATS[fmt]
    var = X.variants(fmt)
    for f in ("vfoil.dat",):
        if (src.parent / f).is_file():
            (tmp_path / f).write_bytes((src.parent / f).read_bytes())
    for case in ENC:
        p = tmp_path / name
        p.write_bytes(var[case])
        try:
            import_geometry(p, **kw)
        except GeometryImportError:
            pass


# ----------------------------------------------------------------------------- defects
@pytest.mark.xfail(
    strict=True,
    reason="GI-R2-B1: glTF transforms that overflow float64 are accepted. Two nested nodes with "
    "scale 1e200 (each finite, so the per-member finiteness check passes) give vertices of "
    "1e400 = inf; the import succeeds with reference_properties.area = inf (also: one node "
    "scale 1e120 → volume inf; nested translations 1e308; nested 1e200 matrices). Measured: "
    "4 of 34 F6 cases 'ok_nonfinite'.",
)
def test_e3_f6_transform_overflow_is_refused(tmp_path):
    case = _cases("F6")["nested_scale_1e200"]
    p = tmp_path / "o.glb"
    p.write_bytes(case.data)
    try:
        res = import_geometry(p, mass=1.0)
    except GeometryImportError:
        return
    (props,) = res.solver_hints["reference_properties"].values()
    assert math.isfinite(props.area), props.area


@pytest.mark.xfail(
    strict=True,
    reason="GI-R2-B2: an integer POSITION accessor with normalized: true (spec-invalid in core "
    "glTF without KHR_mesh_quantization, which the importer refuses) is read as raw integers: "
    "an octahedron stored as UNSIGNED_BYTE normalized (×255) imports with volume 2.73e6 m³ "
    "instead of 4/3 m³, with no report entry (also BYTE, SHORT, UNSIGNED_SHORT normalized).",
)
def test_e3_f6_normalized_integer_position_not_silently_raw(tmp_path):
    case = _cases("F6")["pos_ubyte_norm"]
    p = tmp_path / "n.glb"
    p.write_bytes(case.data)
    try:
        res = import_geometry(p, mass=1.0)
    except GeometryImportError:
        return
    (props,) = res.solver_hints["reference_properties"].values()
    assert props.volume == pytest.approx(4 / 3, rel=1e-6), props.volume


@pytest.mark.xfail(
    strict=True,
    reason="GI-R2-B3 (major): glTF instancing is bounded only by max_triangles (20 M), not by "
    "the bytes present: a 725 KB GLB whose 100 nodes all reference one 40 000-triangle mesh "
    "(4 M triangles) passes 2 GB of RSS in 1.8 s (watchdog kill); 10 nodes: 263 MB. "
    "~0.6 KB per instanced triangle, so the 500-node file (745 KB) would need ~13 GB.",
)
def test_e3_f7_instancing_bounded(tmp_path):
    r = _run(_cases("F7")["inst_nodes100_prims1"], tmp_path, timeout=60.0, rss_limit_mb=1100.0)
    assert r["outcome"] in ("ok", "typed") and r["rss_mb"] <= 1024.0 and r["s"] <= 30.0, r


@pytest.mark.xfail(
    strict=True,
    reason="GI-R2-B4 (minor): glTF JSON is parsed whole with no element limit; a 16 MB .gltf whose "
    "'extras' is an array of empty arrays grows RSS by 418 MB (25× the file; 60 MB file: "
    "1569 MB). Pre-registered criterion: ≤ 10 × file size + 100 MB.",
)
def test_e3_f8_json_amplification(tmp_path):
    r = _run(_cases("F8")["extras_lists_16MB"], tmp_path, timeout=60.0, rss_limit_mb=1500.0)
    assert r["verdict"] == "pass", r


# ----------------------------------------------------------------------------- E16 OBJ memory
_OBJ_PARSE = r"""
import json, resource, sys
from pathlib import Path
import aeroforge.io as aio
from aeroforge.io import reference as R
from aeroforge.io.report import ImportReport
def rss():
    r = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return r / 2**20 if sys.platform == "darwin" else r / 2**10
data = Path(sys.argv[1]).read_bytes()
r0 = rss()
v, t, _ = R.read_obj(data, "f", aio.Limits(), ImportReport("obj", sys.argv[1]))
print(json.dumps({"rss_mb": rss() - r0, "nt": len(t)}))
"""


def _obj_parse_rss(p: Path) -> dict:
    import json
    import subprocess

    out = subprocess.run([sys.executable, "-I", "-c", _OBJ_PARSE, str(p)], capture_output=True,
                         text=True, timeout=120, check=True)  # fmt: skip
    return json.loads(out.stdout.strip().splitlines()[-1])


def test_e16_obj_vertex_and_sphere_parse_within_10x(tmp_path):
    """GI-V18 re-check, realistic and vertex-heavy files: read_obj peak RSS growth ≤ 10 × the
    file size (measured 2.4–3.2×; full campaign in the report)."""
    import obj_mem as OM

    for name, gen in (
        ("v.obj", lambda p: OM.write_vertex_heavy(p, 4)),
        ("s.obj", lambda p: OM.write_sphere(p, 4)),
    ):
        p = tmp_path / name
        gen(p)
        r = _obj_parse_rss(p)
        assert r["rss_mb"] <= 10 * p.stat().st_size / 2**20, (name, r)


@pytest.mark.xfail(
    strict=True,
    reason="GI-R2-B5: OBJ face records are not bounded by the file size: a polygon line "
    "'f 1 2 3 2 3 …' gives one triangle per 2 bytes, stored as 3 int64 (24 B). read_obj grows "
    "RSS by 97.7 MB for a 4 MB file (24×; 16 MB: 386 MB, 24×; criterion ≤ 10×). End to end "
    "the same 4 MB file costs 932 MB (233×), 99.99 % of it in Mesh.topology (#27); the "
    "20 M-triangle limit is reached with a 40 MB file (≤ max_file_bytes 64 MB), ~9 GB extrapolated.",
)
def test_e16_obj_face_heavy_parse_within_10x(tmp_path):
    import obj_mem as OM

    p = tmp_path / "f.obj"
    OM.write_face_heavy(p, 4)
    r = _obj_parse_rss(p)
    assert r["rss_mb"] <= 10 * p.stat().st_size / 2**20, r
