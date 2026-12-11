"""Geometry import (D-043, Tier 2 reference geometry), the ``import_geometry`` entry point,
format sniffing, the ``aeroforge import`` CLI and the project use case.

Fixtures: tests/data/geometry_import/reference (make_fixtures.py; PROVENANCE.md). The box is
x ∈ [0, 2], y ∈ [−0.5, 0.5], z ∈ [0, 0.5] m: area 7 m², volume 1 m³; for mass m the inertia
about its centroid is m(b² + c²)/12 etc. — exact for a polyhedron, so the mesh formats are
checked to 1e-12 relative (STL single precision: the box corners are exact in float32).
"""

from __future__ import annotations

import dataclasses
import json
import math
import shutil
from pathlib import Path

import numpy as np
import pytest

from aeroforge.geometry import build_mesh, stl_bytes
from aeroforge.geometry.cad import cad_available
from aeroforge.io import (
    GeometryImportError,
    import_geometry,
    import_into_project,
    sniff_format,
)
from aeroforge.io.cli import main as cli_main
from aeroforge.io.reference import compare_with_model, slice_wing_sections
from aeroforge.project.store import Project

D = Path(__file__).parent / "data" / "geometry_import"
R = D / "reference"
needs_cad = pytest.mark.skipif(
    not cad_available(), reason="optional 'cad' extra (OCP) not installed"
)

BOX_INERTIA_10KG = (10 * (1.0 + 0.25) / 12, 10 * (4.0 + 0.25) / 12, 10 * (4.0 + 1.0) / 12)


def _props(result):
    ((rid, p),) = result.solver_hints["reference_properties"].items()
    return rid, p


@pytest.mark.parametrize(
    ("name", "units"),
    [
        ("box_mm_binary.stl", "mm"),
        ("box_mm_ascii.stl", "mm"),
        ("box_mm.obj", "mm"),
        ("box.gltf", None),  # external .bin buffer
        ("box_embedded.gltf", None),  # data: URI buffer
        ("box.glb", None),
        pytest.param("box_mm.step", None, marks=needs_cad),
    ],
)
def test_box_properties_every_format(name, units):
    r = import_geometry(R / name, units=units, mass=10.0)
    rid, p = _props(r)
    assert r.tier == "reference"
    assert p.watertight and p.boundary_edges == 0
    assert p.area == pytest.approx(7.0, rel=1e-12)
    assert p.volume == pytest.approx(1.0, rel=1e-12)
    assert p.centroid == pytest.approx((1.0, 0.0, 0.25), abs=1e-12)
    assert p.inertia_cg[:3] == pytest.approx(BOX_INERTIA_10KG, rel=1e-12)
    assert p.inertia_cg[3:] == pytest.approx((0.0, 0.0, 0.0), abs=1e-12)
    # glTF: +Y-up axes rotated into the structural frame — the box lands where it was authored
    assert p.bounds_min == pytest.approx((0.0, -0.5, 0.0), abs=1e-12)
    assert p.bounds_max == pytest.approx((2.0, 0.5, 0.5), abs=1e-12)
    ref = r.model.geometry.reference_geometry[rid]
    assert ref.sha256 == r.report.provenance.sha256
    assert not r.model.geometry.wings  # never converted into aerodynamic surfaces
    assert any(e.item == "inertia" for e in r.report.by_status("approximated"))  # uniform density


@needs_cad
@pytest.mark.parametrize("name", ["cylinder_m.step", "cylinder_m.igs"])
def test_cad_cylinder(name):
    """r = 0.2 m, h = 1.5 m: the B-rep volume/area are exact (1e-9 relative); the tessellation
    (chord deflection 1e-3 of the box diagonal) is within 1 % for volume, area and inertia."""
    r = import_geometry(R / name, mass=10.0)
    rid, p = _props(r)
    cad = r.solver_hints["cad"][rid]
    v_exact = math.pi * 0.2**2 * 1.5
    a_exact = 2 * math.pi * 0.2 * 1.5 + 2 * math.pi * 0.2**2
    assert cad["brep_volume"] == pytest.approx(v_exact, rel=1e-9)
    assert cad["brep_area"] == pytest.approx(a_exact, rel=1e-9)
    assert p.volume == pytest.approx(v_exact, rel=0.01) and p.area == pytest.approx(
        a_exact, rel=0.01
    )
    ixx = 10 * 0.2**2 / 2
    iyy = 10 * (3 * 0.2**2 + 1.5**2) / 12
    assert p.inertia_cg[:3] == pytest.approx((ixx, iyy, iyy), rel=0.01)
    assert r.report.units.length_unit == "m" and r.report.units.basis == "declared"


@needs_cad
def test_cad_units_are_declared():
    assert import_geometry(R / "box_mm.step", units="mm").report.units.basis == "declared"
    with pytest.raises(GeometryImportError, match="conflicts"):
        import_geometry(R / "box_mm.step", units="in")


def test_open_surface_has_area_only():
    r = import_geometry(R / "open_box_mm.stl", units="mm", mass=1.0)
    _, p = _props(r)
    assert not p.watertight and p.boundary_edges == 4
    assert p.area == pytest.approx(5.0, rel=1e-12)
    assert p.volume is None and p.inertia_cg is None
    assert any(e.item == "inertia" for e in r.report.by_status("unsupported"))


def test_mesh_units_are_required_and_scaled():
    with pytest.raises(GeometryImportError, match="units"):
        import_geometry(R / "box_mm_binary.stl")
    r = import_geometry(R / "box_mm_binary.stl", units="m")  # deliberately wrong: 1000× larger
    assert _props(r)[1].volume == pytest.approx(1e9, rel=1e-12)
    assert r.report.units.basis == "user"


def test_frame_option_for_y_up_meshes(tmp_path):
    """frame='y_up' applies the glTF axis convention to an STL; frame='structural' on glTF is
    refused (the glTF axes are specified)."""
    r = import_geometry(R / "box_mm_binary.stl", units="mm", frame="y_up")
    _, p = _props(r)
    # structural = (−z, −x, y) of the file axes
    assert p.bounds_min == pytest.approx((-0.5, -2.0, -0.5), abs=1e-12)
    assert p.bounds_max == pytest.approx((0.0, 0.0, 0.5), abs=1e-12)
    with pytest.raises(GeometryImportError, match="glTF"):
        import_geometry(R / "box.glb", frame="structural")


def test_reference_attached_to_a_base_model_and_compared():
    """A loft of the AVL model written as STL (float32) and attached to that model: the
    overlay distance is float32 round-off (≤ 1e-6 m); areas agree to 1e-6 relative."""
    base = import_geometry(D / "avl" / "trainer.avl").model
    mesh = build_mesh(base)
    import tempfile

    with tempfile.TemporaryDirectory() as td:
        p = Path(td, "loft.stl")
        p.write_bytes(stl_bytes(mesh))
        r = import_geometry(p, units="m", base_model=base, reference_id="scan")
    assert set(r.model.geometry.wings) == set(base.geometry.wings)
    assert "scan" in r.model.geometry.reference_geometry
    cmp_ = compare_with_model(r.reference_meshes["scan"], r.model)
    assert cmp_.max_distance <= 1e-6
    assert cmp_.area_reference == pytest.approx(cmp_.area_model, rel=1e-6)
    with pytest.raises(GeometryImportError, match="already exists"):
        import_geometry(R / "box.glb", base_model=r.model, reference_id="scan")


def test_wing_slicing_is_an_extension_point():
    r = import_geometry(R / "box.glb")
    with pytest.raises(NotImplementedError, match="extension point"):
        slice_wing_sections(r.reference_meshes["box"], [0.1, 0.2])


# ----------------------------------------------------------------------------------------
# sniffing and API
# ----------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("path", "fmt"),
    [
        (D / "avl" / "trainer.avl", "avl"),
        (D / "vsp3" / "trainer.vsp3", "vsp3"),
        (D / "xflr5" / "glider.xml", "xflr5"),
        (D / "cpacs" / "simple_aircraft.xml", "cpacs"),
        (R / "box_mm_ascii.stl", "stl"),
        (R / "box.glb", "glb"),
        (R / "cylinder_m.igs", "iges"),
    ],
)
def test_sniff(path, fmt):
    assert sniff_format(path) == fmt


def test_sniff_by_content(tmp_path):
    for src, fmt in [
        (D / "xflr5" / "glider.xml", "xflr5"),
        (R / "box.glb", "glb"),
        (D / "vsp3" / "trainer.vsp3", "vsp3"),
    ]:
        p = tmp_path / f"noext_{fmt}"
        shutil.copy(src, p)
        assert sniff_format(p) == fmt
    with pytest.raises(GeometryImportError, match="format"):
        sniff_format(D / "avl" / "trainer.avl", "dxf")
    with pytest.raises(GeometryImportError, match="mass"):
        sniff_format(D / "avl" / "trainer.mass")


def test_api_rejects_unknown_options_and_missing_files(tmp_path):
    with pytest.raises(TypeError, match="unknown"):
        import_geometry(R / "box.glb", colour="red")
    with pytest.raises(GeometryImportError, match="no such file"):
        import_geometry(tmp_path / "missing.avl")


def test_report_is_complete_and_serialisable():
    r = import_geometry(D / "vsp3" / "trainer.vsp3", units="m")
    d = json.loads(r.report.to_json())
    assert d["provenance"]["sha256"] == r.provenance.sha256 and d["provenance"][
        "importer"
    ].startswith("aeroforge.io.vsp3")
    assert d["units"]["basis"] == "user" and d["frame"] is not None
    assert sum(d["counts"].values()) == len(d["entries"])
    assert all(e["location"] for e in d["entries"])


# ----------------------------------------------------------------------------------------
# CLI
# ----------------------------------------------------------------------------------------
def test_cli_import_text_and_json(tmp_path, capsys):
    assert cli_main(["import", str(D / "avl" / "trainer.avl"), "-o", str(tmp_path / "m.json")]) == 0
    out = capsys.readouterr().out
    assert "Import report" in out and "counts:" in out
    doc = json.loads((tmp_path / "m.json").read_text())
    assert set(doc["geometry"]["wings"]) == {"Wing", "Horizontal_Stab", "Fin"}
    assert cli_main(["import", str(R / "box.glb"), "--mass", "10", "--json"]) == 0
    js = json.loads(capsys.readouterr().out)
    assert js["tier"] == "reference" and js["reference_properties"]["box"][
        "volume"
    ] == pytest.approx(1.0)


def test_cli_errors_exit_3(capsys):
    assert cli_main(["import", str(D / "vsp3" / "trainer.vsp3")]) == 3
    assert "units" in capsys.readouterr().err
    with pytest.raises(SystemExit) as e:
        cli_main(["import"])
    assert e.value.code == 2


# ----------------------------------------------------------------------------------------
# project use case
# ----------------------------------------------------------------------------------------
def test_project_import_creates_drafts_and_stores_sources(tmp_path):
    proj = Project.create(tmp_path / "p", "demo")
    a = import_into_project(proj, D / "avl" / "trainer.avl", author="me", author_kind="human")
    assert proj.status(a.revision.id) == "draft" and proj.head == a.revision.id
    stored = {Path(f).name for f in a.stored_files}
    assert stored == {"trainer.avl", "trainer.mass", "af4415.dat"}
    for f in a.stored_files:  # byte-exact copies
        assert (proj.root / f).read_bytes() == (D / "avl" / Path(f).name).read_bytes()
    # an AI agent's import is a draft child of the head; the head does not move
    b = import_into_project(
        proj, R / "box.gltf", author="agent-1", author_kind="ai_agent", mass=3.0
    )
    assert proj.head == a.revision.id and b.revision.parent == a.revision.id
    model = proj.model(b.revision.id)
    assert set(model.geometry.wings) == {"Wing", "Horizontal_Stab", "Fin"}  # attached to head
    ref = model.geometry.reference_geometry["box"]
    assert ref.file == f"{b.import_dir}/box.gltf" and (proj.root / ref.file).is_file()
    assert (proj.root / b.import_dir / "box.bin").is_file()  # referenced buffer kept beside it
    assert json.loads((proj.root / b.report_file).read_text())["provenance"]["sha256"] == ref.sha256
    events = [e for e in proj.events() if e["event"] == "geometry_imported"]
    assert [e["format"] for e in events] == ["avl", "gltf"]
    proj.verify_log()
    assert b.to_dict()["status"] == "draft"
    with pytest.raises(PermissionError, match="head"):
        import_into_project(
            proj, R / "box.glb", author="agent-1", author_kind="ai_agent", move_head=True
        )


def test_project_import_bad_input_stores_nothing(tmp_path):
    proj = Project.create(tmp_path / "p", "demo")
    with pytest.raises(GeometryImportError):
        import_into_project(proj, D / "vsp3" / "trainer.vsp3", author="me", author_kind="human")
    assert proj.head is None and not (proj.root / "imports").exists()


def test_reference_properties_dataclass_is_json_ready():
    r = import_geometry(R / "box.glb", mass=2.0)
    d = dataclasses.asdict(_props(r)[1])
    json.dumps(d)
    assert np.isclose(d["volume"], 1.0)
