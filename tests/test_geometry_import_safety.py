"""Geometry import: untrusted input. Entity expansion, XXE, external DTDs, depth and
size limits, path traversal, URLs, malformed binary headers, and seeded fuzzing of every
fixture (truncation and byte corruption): an import either succeeds or raises
``GeometryImportError``, never another exception, a crash or a hang.
"""

from __future__ import annotations

import base64
import json
import random
import shutil
import struct
import time
import zlib
from pathlib import Path

import pytest

from aeroforge.geometry.cad import cad_available
from aeroforge.io import (
    GeometryImportError,
    LimitExceededError,
    Limits,
    UnsafeInputError,
    import_geometry,
)
from aeroforge.io.safety import parse_xml, resolve_reference

D = Path(__file__).parent / "data" / "geometry_import"
R = D / "reference"


# ----------------------------------------------------------------------------------------
# XML
# ----------------------------------------------------------------------------------------
BILLION_LAUGHS = b"""<?xml version="1.0"?>
<!DOCTYPE explane [
 <!ENTITY a "aaaaaaaaaa">
 <!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;&a;&a;">
 <!ENTITY c "&b;&b;&b;&b;&b;&b;&b;&b;&b;&b;">
 <!ENTITY d "&c;&c;&c;&c;&c;&c;&c;&c;&c;&c;">
]>
<explane version="1.0"><Plane><Name>&d;</Name></Plane></explane>
"""


@pytest.mark.parametrize("root", ["explane", "cpacs", "Vsp_Geometry"])
def test_entity_expansion_is_refused(tmp_path, root):
    p = tmp_path / "bomb.xml"
    p.write_bytes(BILLION_LAUGHS.replace(b"explane", root.encode()))
    t = time.perf_counter()
    with pytest.raises(UnsafeInputError, match=r"(?i)entit"):
        import_geometry(p, units="m")
    assert time.perf_counter() - t < 5.0


def test_external_entity_is_never_read(tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text("TOP-SECRET")
    p = tmp_path / "xxe.xml"
    p.write_text(
        f'<?xml version="1.0"?><!DOCTYPE cpacs [<!ENTITY x SYSTEM "file://{secret}">]>'
        "<cpacs><header><name>&x;</name></header></cpacs>"
    )
    with pytest.raises(UnsafeInputError) as e:
        import_geometry(p)
    assert "TOP-SECRET" not in str(e.value)


def test_external_dtd_is_refused(tmp_path):
    p = tmp_path / "dtd.xml"
    p.write_text(
        '<?xml version="1.0"?><!DOCTYPE explane SYSTEM "http://example.invalid/x.dtd"><explane version="1.0"/>'
    )
    with pytest.raises(UnsafeInputError):
        import_geometry(p)


def test_plain_internal_doctype_is_accepted():
    """XFLR5 writes ``<!DOCTYPE explane>`` (no entities, no external subset)."""
    assert b"<!DOCTYPE explane>" in (D / "xflr5" / "glider.xml").read_bytes()
    import_geometry(D / "xflr5" / "glider.xml")


def test_xml_depth_and_element_limits():
    deep = b"<cpacs>" + b"<a>" * 300 + b"</a>" * 300 + b"</cpacs>"
    with pytest.raises(LimitExceededError, match="deeper"):
        parse_xml(deep, "deep.xml")
    many = b"<cpacs>" + b"<a/>" * 1000 + b"</cpacs>"
    with pytest.raises(LimitExceededError, match="elements"):
        parse_xml(many, "many.xml", Limits(max_xml_elements=100))


def test_file_size_limit(tmp_path):
    with pytest.raises(LimitExceededError):
        import_geometry(
            D / "vsp3" / "trainer.vsp3", units="m", limits=Limits(max_file_bytes=10_000)
        )


# ----------------------------------------------------------------------------------------
# referenced files
# ----------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "ref",
    [
        "../outside.dat",
        "sub/../../outside.dat",
        "/etc/passwd",
        "http://example.invalid/a.dat",
        "file:///etc/passwd",
        "a\x00b",
    ],
)
def test_resolve_reference_confines_to_the_import_directory(tmp_path, ref):
    base = tmp_path / "in"
    base.mkdir()
    with pytest.raises(UnsafeInputError):
        resolve_reference(base, ref)


def test_symlink_escape_is_refused(tmp_path):
    base = tmp_path / "in"
    base.mkdir()
    (tmp_path / "outside.dat").write_text("x")
    (base / "link.dat").symlink_to(tmp_path / "outside.dat")
    with pytest.raises(UnsafeInputError):
        resolve_reference(base, "link.dat")
    assert (
        resolve_reference(base, "link.dat", allow_outside=True)
        == (tmp_path / "outside.dat").resolve()
    )


def test_avl_afile_traversal(tmp_path):
    (tmp_path / "in").mkdir()
    shutil.copy(D / "avl" / "af4415.dat", tmp_path / "af4415.dat")  # outside the import dir
    text = (
        (D / "avl" / "trainer.avl").read_text().replace("AFILE\naf4415.dat", "AFILE\n../af4415.dat")
    )
    (tmp_path / "in" / "t.avl").write_text(text)
    with pytest.raises(UnsafeInputError, match=r"outside|inside"):
        import_geometry(tmp_path / "in" / "t.avl", units="m")
    r = import_geometry(tmp_path / "in" / "t.avl", units="m", allow_outside_paths=True)
    assert any(Path(f.path).name == "af4415.dat" for f in r.report.provenance.referenced_files)


@pytest.mark.parametrize(
    "uri", ["../box.bin", "http://example.invalid/box.bin", "file:///etc/passwd", "/etc/passwd"]
)
def test_gltf_buffer_uri_is_confined(tmp_path, uri):
    (tmp_path / "in").mkdir()
    shutil.copy(R / "box.bin", tmp_path / "box.bin")
    doc = json.loads((R / "box.gltf").read_text())
    doc["buffers"][0]["uri"] = uri
    (tmp_path / "in" / "m.gltf").write_text(json.dumps(doc))
    with pytest.raises(UnsafeInputError):
        import_geometry(tmp_path / "in" / "m.gltf")


# ----------------------------------------------------------------------------------------
# binary headers and indices
# ----------------------------------------------------------------------------------------
def test_stl_triangle_count_lie(tmp_path):
    data = bytearray((R / "box_mm_binary.stl").read_bytes())
    data[80:84] = struct.pack("<I", 2**31)  # claims two billion triangles
    (tmp_path / "lie.stl").write_bytes(bytes(data))
    with pytest.raises(GeometryImportError):
        import_geometry(tmp_path / "lie.stl", units="mm")


def test_stl_vertex_limit(tmp_path):
    with pytest.raises(LimitExceededError):
        import_geometry(R / "box_mm_binary.stl", units="mm", limits=Limits(max_triangles=5))


def test_default_triangle_cap_is_about_1gb():
    """GI-R3-B3/B6: the default cap on produced triangles keeps a reference import near 1 GB
    at the measured 0.45-0.6 KB per triangle."""
    assert Limits().max_triangles == 1_500_000
    assert Limits().max_triangles * 600 <= 1024**3


@pytest.mark.parametrize(
    ("name", "units"),
    [
        ("box_mm_binary.stl", "mm"),
        ("box_mm_ascii.stl", "mm"),
        ("box_mm.obj", "mm"),
        ("box.glb", "m"),
        ("box.gltf", "m"),
        ("box_mm.step", "mm"),
        ("cylinder_m.igs", "m"),
    ],
)
def test_triangle_cap_applies_to_every_reference_format(name, units):
    """Every reference format refuses more than Limits.max_triangles produced triangles with a
    LimitExceededError that names the field (GI-R3-B3/B6)."""
    if name.endswith((".step", ".igs")):
        pytest.importorskip("OCP")
    with pytest.raises(LimitExceededError, match=r"imports\.max_triangles"):
        import_geometry(R / name, units=units, limits=Limits(max_triangles=5))


def test_obj_index_out_of_range(tmp_path):
    (tmp_path / "bad.obj").write_text("v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 9\n")
    with pytest.raises(GeometryImportError, match="index"):
        import_geometry(tmp_path / "bad.obj", units="m")


def test_obj_relative_indices_and_line_continuation(tmp_path):
    """[OBJ-SPEC]: negative indices count back from the face's position in the file; a
    trailing backslash continues a line. Two unit right triangles → area 1 m²."""
    (tmp_path / "t.obj").write_text(
        "v 0 0 0\nv 1 0 0\nv 0 1 0\nf -3 -2 -1\nv 1 1 0\nf 2 \\\n 4 3\n"
    )
    r = import_geometry(tmp_path / "t.obj", units="m")
    (p,) = r.solver_hints["reference_properties"].values()
    assert p.area == pytest.approx(1.0, rel=1e-15) and p.boundary_edges == 4


def test_gltf_accessor_out_of_bounds(tmp_path):
    doc = json.loads((R / "box.gltf").read_text())
    doc["accessors"][0]["count"] = 10**6
    doc["buffers"][0]["uri"] = (
        "data:application/octet-stream;base64,"
        + base64.b64encode((R / "box.bin").read_bytes()).decode()
    )
    (tmp_path / "m.gltf").write_text(json.dumps(doc))
    with pytest.raises(GeometryImportError):
        import_geometry(tmp_path / "m.gltf")


def test_gltf_node_cycle(tmp_path):
    doc = json.loads((R / "box.gltf").read_text())
    doc["nodes"][1]["children"] = [0]  # 0 → 1 → 0
    shutil.copy(R / "box.bin", tmp_path / "box.bin")
    (tmp_path / "m.gltf").write_text(json.dumps(doc))
    with pytest.raises(GeometryImportError, match=r"(?i)cycle|depth"):
        import_geometry(tmp_path / "m.gltf")


def test_gltf_required_extension_refused(tmp_path):
    doc = json.loads((R / "box.gltf").read_text())
    doc["extensionsRequired"] = ["KHR_draco_mesh_compression"]
    shutil.copy(R / "box.bin", tmp_path / "box.bin")
    (tmp_path / "m.gltf").write_text(json.dumps(doc))
    with pytest.raises(GeometryImportError, match="KHR_draco"):
        import_geometry(tmp_path / "m.gltf")


# ----------------------------------------------------------------------------------------
# fuzzing (seeded, deterministic)
# ----------------------------------------------------------------------------------------
FUZZ_CASES = [
    (D / "avl" / "trainer.avl", {"units": "m"}, ["af4415.dat"]),
    (D / "vsp3" / "trainer.vsp3", {"units": "m"}, []),
    (D / "xflr5" / "glider.xml", {}, ["af4415.dat"]),
    (D / "cpacs" / "simple_aircraft.xml", {}, []),
    (R / "box_mm_binary.stl", {"units": "mm"}, []),
    (R / "box_mm_ascii.stl", {"units": "mm"}, []),
    (R / "box_mm.obj", {"units": "mm"}, []),
    (R / "box.gltf", {}, ["box.bin"]),
    (R / "box.glb", {}, []),
]


def _mutants(data: bytes, seed: int, n: int) -> list[bytes]:
    rng = random.Random(seed)
    out = [b"", data[:1], data[: len(data) // 2]]
    for i in range(n):
        if i % 3 == 0:
            out.append(data[: rng.randrange(1, len(data))])
        elif i % 3 == 1:
            b = bytearray(data)
            for _ in range(rng.randrange(1, 32)):
                b[rng.randrange(len(b))] = rng.randrange(256)
            out.append(bytes(b))
        else:  # splice: drop a random chunk
            a = rng.randrange(len(data))
            out.append(data[:a] + data[a + rng.randrange(1, 4096) :])
    return out


@pytest.mark.parametrize(
    ("src", "kwargs", "companions"), FUZZ_CASES, ids=lambda x: x.name if isinstance(x, Path) else ""
)
def test_fuzz_malformed_inputs(tmp_path, src, kwargs, companions):
    for c in companions:
        shutil.copy(src.parent / c, tmp_path / c)
    data = src.read_bytes()
    n = 24 if len(data) > 100_000 else 60
    for i, m in enumerate(_mutants(data, seed=zlib.crc32(src.name.encode()), n=n)):
        p = tmp_path / f"m{i}{src.suffix}"
        p.write_bytes(m)
        t = time.perf_counter()
        try:
            import_geometry(p, **kwargs)
        except GeometryImportError:
            pass
        assert time.perf_counter() - t < 20.0, f"mutant {i} of {src.name} took too long"


@pytest.mark.skipif(not cad_available(), reason="optional 'cad' extra (OCP) not installed")
@pytest.mark.parametrize("name", ["box_mm.step", "cylinder_m.igs"])
def test_fuzz_cad_inputs_never_crash_the_caller(tmp_path, name):
    """OCP's readers can crash on malformed files: during development a byte-corrupted STEP
    file killed the process with SIGSEGV, and with the committed fixtures one seed-1 mutant of
    cylinder_m.igs kills the reader with a signal (macOS arm64, cadquery-ocp 8.0.1.1). The import
    runs them in an isolated process, so the caller only ever sees ``GeometryImportError``."""
    data = (R / name).read_bytes()
    rng = random.Random(1)
    for i in range(8):
        if i % 2 == 0:
            m = data[: rng.randrange(1, len(data))]
        else:
            b = bytearray(data)
            for _ in range(rng.randrange(1, 20)):
                b[rng.randrange(len(b))] = rng.randrange(256)
            m = bytes(b)
        p = tmp_path / f"m{i}{Path(name).suffix}"
        p.write_bytes(m)
        try:
            import_geometry(p)
        except GeometryImportError:
            pass


# ----------------------------------------------------------------------------------------
# round-2 fixes (GI-R2-B1…B5)
# ----------------------------------------------------------------------------------------
def _box_gltf(tmp_path: Path, edit) -> Path:
    doc = json.loads((R / "box.gltf").read_text())
    edit(doc)
    shutil.copy(R / "box.bin", tmp_path / "box.bin")
    (tmp_path / "m.gltf").write_text(json.dumps(doc))
    return tmp_path / "m.gltf"


@pytest.mark.parametrize("nodes", [50, 100])
def test_gltf_instancing_peak_memory_bounded_by_bytes_present(tmp_path, nodes):
    """GI-R2-B3: the verifier's 0.72 MB GLB whose ``nodes`` nodes all instance one 40 000-
    triangle mesh (before: 1175 MB at 50 nodes, > 2 GB at 100). Run in a child process with
    the verifier's RSS watchdog: refused with LimitExceededError, or ≤ 1 GB and ≤ 30 s."""
    import sys

    sys.path.insert(
        0, str(Path(__file__).parent / "data" / "geometry_import_verify" / "r2" / "tools")
    )
    import gltf_fuzz as G
    import obj_mem as OM

    p = tmp_path / "i.glb"
    OM.write_gltf_instanced(p, nodes)
    row = G.run_case(G.Case("F7", f"n{nodes}", p.read_bytes(), "glb"), tmp_path, timeout=60.0,
                     rss_limit_mb=1100.0)  # fmt: skip
    refused = row["outcome"] == "typed" and "LimitExceeded" in row.get("exc", "")
    assert refused or (row["outcome"] == "ok" and row["rss_mb"] <= 1024.0 and row["s"] <= 30.0), row
    assert row["rss_mb"] <= 1024.0, row


def test_gltf_instancing_budget_names_the_limit(tmp_path):
    """The budget is max(floor, per-byte × bytes present); the error says which field to raise,
    and raising it imports the file."""

    def instance(doc):
        doc["nodes"] = [{"mesh": 0, "translation": [2.0 * i, 0, 0]} for i in range(20)]
        doc["scenes"][0]["nodes"] = list(range(20))

    p = _box_gltf(tmp_path, instance)  # 20 × 12 triangles, ~1 kB present
    tight = Limits(gltf_triangle_budget_floor=100, max_gltf_triangles_per_byte=0.1)
    with pytest.raises(LimitExceededError, match="instancing budget"):
        import_geometry(p, limits=tight)
    (props,) = import_geometry(p).solver_hints["reference_properties"].values()
    assert props.volume == pytest.approx(20 * 1.0, rel=1e-12)  # 20 boxes of 1 × 0.5 × 2 m


def test_gltf_json_value_limit(tmp_path):
    """GI-R2-B4: the JSON is refused before parsing when it holds too many values."""
    with pytest.raises(LimitExceededError, match="max_gltf_json_values"):
        import_geometry(R / "box.gltf", limits=Limits(max_gltf_json_values=20))
    import_geometry(R / "box.gltf")  # ~60 values


@pytest.mark.parametrize(
    "edit",
    [
        # two nested scales of 1e200: each finite, the product (1e400) is not
        lambda d: (
            d["nodes"][0].update(scale=[1e200] * 3) or d["nodes"][1].update(scale=[1e200] * 3)
        ),
        # one scale of 1e120: vertices finite (≤ 1e120), volume ~1e360 is not
        lambda d: d["nodes"][1].update(scale=[1e120] * 3),
        # nested translations of 1e308 add to inf
        lambda d: (
            d["nodes"][0].update(translation=[1e308] * 3)
            or d["nodes"][1].update(translation=[1e308] * 3)
        ),
    ],
    ids=["nested_scale_1e200", "scale_1e120_volume", "nested_translation_1e308"],
)
def test_gltf_transform_overflow_refused(tmp_path, edit):
    """GI-R2-B1: no import succeeds with a non-finite vertex, area, volume or inertia."""
    with pytest.raises(GeometryImportError, match="non-finite"):
        import_geometry(_box_gltf(tmp_path, edit))


def test_gltf_normalized_integer_position_refused(tmp_path):
    """GI-R2-B2: normalized integer POSITION (KHR_mesh_quantization) is refused, never read
    as raw integers."""

    def edit(doc):
        doc["accessors"][0]["normalized"] = True

    with pytest.raises(GeometryImportError, match="normalized"):
        import_geometry(_box_gltf(tmp_path, edit))

    def not_bool(doc):
        doc["accessors"][0]["normalized"] = 1

    with pytest.raises(GeometryImportError, match="boolean"):
        import_geometry(_box_gltf(tmp_path, not_bool))


def test_obj_non_simple_polygon_keeps_each_triangle_once(tmp_path):
    """GI-R2-B5: a face that revisits its vertices ('f 1 2 3 2 3 …', one fan triangle per two
    bytes) yields each distinct triangle once, reported; repeated corners ('3 3', closing '1')
    are one corner, not a degenerate triangle."""
    (tmp_path / "f.obj").write_text(
        "v 0 0 0\nv 1 0 0\nv 0 1 0\nv 1 1 0\nf 1 2 3" + " 2 3" * 500 + "\nf 2 4 4 3 2\n"
    )
    r = import_geometry(tmp_path / "f.obj", units="m")
    (m,) = r.reference_meshes.values()
    assert len(m.triangles) == 2
    (p,) = r.solver_hints["reference_properties"].values()
    assert p.area == pytest.approx(1.0, rel=1e-15)
    items = [(e.status, e.item) for e in r.report.entries]
    assert ("approximated", "OBJ faces that repeat a vertex (1)") in items, items


def test_obj_face_heavy_parse_memory(tmp_path):
    """GI-R2-B5: a 1 MB face-heavy line file parses to a handful of triangles (before: one
    triangle, 24 B, per 2 bytes of file)."""
    import tracemalloc

    from aeroforge.io import reference as RF
    from aeroforge.io.report import ImportReport

    line = b"f 1 2 3" + b" 2 3" * 498 + b"\n"
    data = b"v 0 0 0\nv 1 0 0\nv 0 1 0\n" + line * (2**20 // len(line))
    tracemalloc.start()
    try:
        _, t, _ = RF.read_obj(data, "f", Limits(), ImportReport("obj", "f"))
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert len(t) == len(data) // len(line)
    assert peak <= 2 * len(data), peak


@pytest.mark.parametrize("component", [5120, 5122, 5126])
def test_gltf_indices_are_unsigned_integers(tmp_path, component):
    """[GLTF2 §3.7.2.1] Signed and floating point indices have no core encoding."""
    with pytest.raises(GeometryImportError, match="unsigned integer indices"):
        import_geometry(
            _box_gltf(tmp_path, lambda d: d["accessors"][1].update(componentType=component))
        )


def test_gltf_cached_accessor_revalidates_semantic(tmp_path):
    """A cached VEC3 POSITION cannot also serve as SCALAR indices."""

    def reuse(doc):
        doc["meshes"][0]["primitives"][0]["indices"] = 0

    with pytest.raises(GeometryImportError, match="SCALAR"):
        import_geometry(_box_gltf(tmp_path, reuse))


@pytest.mark.parametrize("face", [b"f 1 2 3", b"f 1\\\n2 3", b"f 1\\\r\n2 3"])
def test_obj_logical_line_limit(tmp_path, face):
    """All logical lines contain seven bytes, including the continuation space."""
    path = tmp_path / "line.obj"
    path.write_bytes(b"v 0 0 0\nv 0 1 0\nv 1 0 0\n" + face + b"\r\n")
    import_geometry(path, units="m", limits=Limits(max_line_length=7))
    path.write_bytes(b"v 0 0 0\nv 0 1 0\nv 1 0 0\n" + face + b" ")
    with pytest.raises(LimitExceededError, match=":4: OBJ line longer than 7"):
        import_geometry(path, units="m", limits=Limits(max_line_length=7))


def test_obj_unfinished_continuation_refused(tmp_path):
    path = tmp_path / "open.obj"
    path.write_bytes(b"v 0 0 0\nv 0 1 0\nv 1 0 0\nf 1 2 3\nf 1 3 \\")
    with pytest.raises(GeometryImportError, match="unfinished OBJ line"):
        import_geometry(path, units="m")
