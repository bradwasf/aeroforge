"""Geometry import (Tier 1 parametric): AVL, OpenVSP, XFLR5 and CPACS importers and the AVL and
OpenVSP exporters.

Expected values are derived independently in each test from the fixture definitions
(tests/data/geometry_import/PROVENANCE.md), from OpenVSP 3.51.2 point evaluations recorded in
``vsp3/oracle.json``, or by running AVL / OpenVSP themselves (``oracle`` marker; skipped when
the program is not installed). Tolerances are stated next to each assertion.
"""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

from aeroforge.geometry import build_mesh
from aeroforge.io import GeometryImportError, export_avl, export_vsp3, import_geometry

D = Path(__file__).parent / "data" / "geometry_import"
IN = 0.0254


# ----------------------------------------------------------------------------------------
# helpers
# ----------------------------------------------------------------------------------------
def _yz_arc(les: list[tuple[float, float, float]]) -> np.ndarray:
    """Cumulative y–z arc length of a leading-edge polyline (the canonical η measure)."""
    p = np.array(les)
    seg = np.hypot(np.diff(p[:, 1]), np.diff(p[:, 2]))
    return np.concatenate([[0.0], np.cumsum(seg)])


def _wing_rings(mesh, wid: str) -> np.ndarray:
    return np.concatenate([s.rings for s in mesh.sections if s.component == wid])


def _section_ring(rings: np.ndarray, le: tuple[float, float, float]) -> np.ndarray:
    """The lofted ring through the section leading edge ``le`` (its point nearest ``le``)."""
    d = np.linalg.norm(rings - np.asarray(le), axis=2).min(axis=1)
    j = int(np.argmin(d))
    assert d[j] < 1e-12, "no lofted ring passes through the section leading edge"
    return rings[j]


def _point_to_polyline(p: np.ndarray, poly: np.ndarray) -> float:
    a, b = poly[:-1], poly[1:]
    ab = b - a
    t = np.clip(((p - a) * ab).sum(1) / np.maximum((ab * ab).sum(1), 1e-300), 0.0, 1.0)
    return float(np.linalg.norm(a + t[:, None] * ab - p, axis=1).min())


def _orientation_bounds(report) -> dict[tuple[str, int], float]:
    """``(wing, section) → reported trailing-edge deviation bound (m)``."""
    out = {}
    for e in report.by_status("approximated"):
        m = re.match(r"wing '(.+)' section (\d+) orientation", e.item)
        if m:
            out[(m.group(1), int(m.group(2)))] = float(
                re.search(r"differs by up to ([0-9.eE+-]+) m", e.message).group(1)
            )
    return out


# ----------------------------------------------------------------------------------------
# AVL
# ----------------------------------------------------------------------------------------
def test_avl_values_follow_the_file():
    """Sections, units (Lunit from .mass), ANGLE + Ainc, TRANSLATE, controls (exact)."""
    r = import_geometry(D / "avl" / "trainer.avl")
    g = r.model.geometry
    assert r.tier == "parametric" and r.report.units.length_factor == 1.0
    wing = g.wings["Wing"]
    assert wing.symmetric  # YDUPLICATE 0.0
    assert [s.leading_edge for s in wing.sections] == [
        (0.0, 0.0, 0.0),
        (0.02, 1.0, 0.035),
        (0.08, 2.5, 0.2),
    ]
    assert [s.chord for s in wing.sections] == [0.4, 0.36, 0.25]
    # twist = surface ANGLE 1.5 deg + section Ainc (2, 1, -1)
    assert [math.degrees(s.twist) for s in wing.sections] == pytest.approx(
        [3.5, 2.5, 0.5], abs=1e-12
    )
    hs = g.wings["Horizontal_Stab"]
    assert hs.sections[0].leading_edge == pytest.approx((1.5, 0.0, 0.05), abs=1e-15)  # TRANSLATE
    assert hs.sections[1].leading_edge == pytest.approx((1.54, 0.75, 0.05), abs=1e-15)
    # controls: flap on sections 1–2, aileron on 2–3; η = y–z arc length of the LE line
    arc = _yz_arc([s.leading_edge for s in wing.sections])
    flap, ail = wing.control_surfaces["flap"], wing.control_surfaces["aileron"]
    assert (flap.eta_start, flap.eta_end) == pytest.approx((0.0, arc[1] / arc[2]), abs=1e-15)
    assert (ail.eta_start, ail.eta_end) == pytest.approx((arc[1] / arc[2], 1.0), abs=1e-15)
    assert flap.chord_fraction == pytest.approx(0.25, abs=1e-15)  # Xhinge 0.75
    assert flap.mirror == "symmetric" and ail.mirror == "antisymmetric"  # SgnDup +1 / -1
    # AFILE resolved inside the import directory and recorded with its hash
    refs = {Path(f.path).name for f in r.report.provenance.referenced_files}
    assert refs == {"trainer.mass", "af4415.dat"}
    # mass file: Lunit/Munit, items kept as given
    assert r.model.mass.items["wing"].mass == 1.2 and r.model.mass.items["wing"].basis == "given"
    # nothing silently dropped: every dropped item is listed with a location
    assert all(e.location for e in r.report.by_status("dropped"))


def test_avl_requires_units_without_mass_file(tmp_path):
    shutil.copy(D / "avl" / "trainer.avl", tmp_path / "plane.avl")
    shutil.copy(D / "avl" / "af4415.dat", tmp_path / "af4415.dat")
    with pytest.raises(GeometryImportError, match="units"):
        import_geometry(tmp_path / "plane.avl")
    r = import_geometry(tmp_path / "plane.avl", units="in")
    assert r.model.geometry.wings["Wing"].sections[2].leading_edge == pytest.approx(
        (0.08 * IN, 2.5 * IN, 0.2 * IN), rel=1e-15
    )


def test_avl_export_reimport_is_identical(tmp_path):
    """import → export (with the import's solver hints) → import: identical geometry and mass;
    airfoils identical by content (an AFILE is written inline as AIRFOIL, so ids may differ)."""
    r = import_geometry(D / "avl" / "trainer.avl")
    e = export_avl(r.model, hints=r.solver_hints["avl"])
    assert e.losses == []
    (tmp_path / "t.avl").write_text(e.avl_text)
    (tmp_path / "t.mass").write_text(e.mass_text or "")
    r2 = import_geometry(tmp_path / "t.avl", mass_file=tmp_path / "t.mass")

    def resolved(model):
        doc = model.to_canonical_dict()
        for w in doc["geometry"]["wings"].values():
            for sec in w["sections"]:
                af = doc["airfoils"][sec["airfoil"]]
                sec["airfoil"] = af.get("naca") or af["coordinates"]
        return doc

    a, b = resolved(r.model), resolved(r2.model)
    assert a["geometry"] == b["geometry"]
    for doc in (a, b):  # ``source`` names the file the item came from
        for item in doc["mass"]["items"].values():
            item.pop("source")
    assert a["mass"] == b["mass"]


def _avl():
    import sys

    sys.path.insert(0, str(Path(__file__).parent))
    import _avl_oracle

    if _avl_oracle.avl_binary() is None:
        pytest.skip(
            "AVL binary not built (.tools/bin/avl via scripts/build_avl.sh, or AEROFORGE_AVL)"
        )
    return _avl_oracle


@pytest.mark.oracle
def test_avl_crosscheck_imported_vs_canonical(tmp_path):
    """AVL on the original files and AVL on the files written from the canonical model agree
    on every number of the stability-derivative output (98 values) — to the printed digits."""
    o = _avl()
    o.copy_inputs(
        [D / "avl" / "trainer.avl", D / "avl" / "trainer.mass", D / "avl" / "af4415.dat"],
        tmp_path / "orig",
    )
    r = import_geometry(D / "avl" / "trainer.avl")
    e = export_avl(r.model, hints=r.solver_hints["avl"])
    (tmp_path / "exp").mkdir()
    (tmp_path / "exp" / "t.avl").write_text(e.avl_text)
    (tmp_path / "exp" / "t.mass").write_text(e.mass_text or "")
    ctl = {1: 4.0, 2: 3.0, 3: -2.0, 4: 5.0}
    va = o.run_st(
        tmp_path / "orig",
        "trainer.avl",
        mass_file="trainer.mass",
        alpha_deg=3.0,
        beta_deg=2.0,
        controls=ctl,
    )
    vb = o.run_st(
        tmp_path / "exp", "t.avl", mass_file="t.mass", alpha_deg=3.0, beta_deg=2.0, controls=ctl
    )
    assert len(va) >= 90 and va.keys() == vb.keys()
    for k in va:
        assert va[k] == vb[k] or (math.isnan(va[k]) and math.isnan(vb[k])), k


@pytest.mark.oracle
def test_avl_control_signs_follow_the_canonical_convention(tmp_path):
    """Canonical model → AVL *without* import hints: a positive deflection gives the moment
    sign of the AeroForge convention (aileron Cl < 0, elevator Cm < 0, rudder Cn < 0, flap
    CL > 0), computed by AVL."""
    o = _avl()
    r = import_geometry(D / "avl" / "trainer.avl")
    e = export_avl(r.model)  # no hints: gains and hinge vectors from the canonical model
    (tmp_path / "t.avl").write_text(e.avl_text)
    v = o.run_st(tmp_path, "t.avl", alpha_deg=2.0)
    # AVL numbers controls d01, d02, … in order of first appearance in the file
    order = [
        ln.split()[0]
        for ln in e.avl_text.splitlines()
        if ln.strip() and ln.split()[0] in ("flap", "aileron", "elevator", "rudder")
    ]
    idx = {n: f"d{i + 1:02d}" for i, n in enumerate(dict.fromkeys(order))}
    assert v["CL" + idx["flap"]] > 0
    assert v["Cl" + idx["aileron"]] < 0
    assert v["Cm" + idx["elevator"]] < 0
    assert v["Cn" + idx["rudder"]] < 0


DV = Path(__file__).parent / "data" / "geometry_import_verify" / "avl"


def _strip_hints(h: dict, *keys: str) -> dict:
    """Import hints without the entries that let export_avl re-join YDUPLICATE pairs or
    re-use AVL's NACA keyword, so the hint-free code paths run on the same vortex lattice."""
    h = json.loads(json.dumps(h))
    h.pop("inverted_naca", None)
    for sh in h["surfaces"].values():
        for k in keys:
            sh.pop(k, None)
    return h


def _avl_load_messages(o, workdir: Path, avl_file: str) -> str:
    r = subprocess.run(
        [str(o.avl_binary())], input=f"LOAD {avl_file}\n\nQUIT\n", cwd=workdir,
        capture_output=True, text=True, timeout=60,
    )  # fmt: skip
    return r.stdout


def _airfoil_blocks(text: str) -> list[int]:
    lines, n = text.splitlines(), []
    for i, ln in enumerate(lines):
        if ln == "AIRFOIL":
            j = i + 1
            while j < len(lines) and len(lines[j].split()) == 2:
                j += 1
            n.append(j - i - 1)
    return n


def _same_printed(a: dict, b: dict) -> list[str]:
    """Non-control ST values that differ as printed (control columns are named d01, d02 …)."""
    keys = [k for k in a if "#" not in k and not re.search(r"d\d\d$", k)]
    assert len(keys) > 30
    return [k for k in keys if not (a[k] == b[k] or (math.isnan(a[k]) and math.isnan(b[k])))]


@pytest.mark.oracle
def test_avl_export_port_side_cambered_and_split_pair_without_hints(tmp_path):
    """GI-V1/GI-V2 without hints. (a) A cambered NACA section on a surface defined toward −y
    (the importer stores "NACA 4412 inverted") is recognised from its coordinates and written
    as AVL's own NACA 4412 again. (b) A YDUPLICATE pair about y ≠ 0, written as two
    surfaces, is put into one AVL COMPONENT because the halves join edge to edge. With the
    same vortex lattice, AVL 3.52 prints the same non-control values as for the original file
    (exact to the printed digits). Before the fix, (b) changed CLtot by −13 % to −16 %."""
    o = _avl()
    for f in ("port_only.avl", "ydup_sym.avl"):
        shutil.copy(DV / f, tmp_path / f)
    r = import_geometry(tmp_path / "port_only.avl", units="m")
    e = export_avl(r.model, hints=_strip_hints(r.solver_hints["avl"]))
    assert e.avl_text.count("NACA\n4412") == 2 and "AIRFOIL" not in e.avl_text
    (tmp_path / "p.avl").write_text(e.avl_text)
    assert not _same_printed(o.run_st(tmp_path, "port_only.avl"), o.run_st(tmp_path, "p.avl"))

    r = import_geometry(tmp_path / "ydup_sym.avl", units="m")
    e = export_avl(r.model, hints=_strip_hints(r.solver_hints["avl"], "ydup_pair", "ydup_of"))
    assert e.avl_text.count("SURFACE") == 2 and e.avl_text.count("COMPONENT\n1") == 2
    (tmp_path / "y.avl").write_text(e.avl_text)
    assert not _same_printed(o.run_st(tmp_path, "ydup_sym.avl"), o.run_st(tmp_path, "y.avl"))
    # with the hints the pair is written back as one YDUPLICATE surface
    e = export_avl(r.model, hints=r.solver_hints["avl"])
    assert e.avl_text.count("SURFACE") == 1 and "YDUPLICATE\n0.5" in e.avl_text


@pytest.mark.oracle
def test_avl_export_coordinates_respect_avl_point_limit(tmp_path, monkeypatch):
    """GI-V1: 5-digit NACA sections and long coordinate lists are written as AIRFOIL blocks
    of at most 299 points (AVL 3.52 ainput.f: IBX = 300) with no repeated point, which AVL
    loads without warnings. 201 points (100 intervals per side) are converged for AVL: the
    same sections written with 281 points give CL, CDind and Cm within 2e-4 relative."""
    from aeroforge.geometry.airfoil import naca
    from aeroforge.io import avl as avl_mod
    from aeroforge.io.avl import AVL_MAX_AIRFOIL_POINTS
    from aeroforge.model import Airfoil

    o = _avl()
    r = import_geometry(D / "avl" / "trainer.avl")
    m = r.model.model_copy(deep=True)
    m.airfoils["f23012"] = Airfoil(naca="23012")
    dense = naca("4415", 200).selig()  # 401 points
    m.airfoils["dense"] = Airfoil(coordinates=[(float(x), float(y)) for x, y in dense])
    wings = list(m.geometry.wings.values())
    for s in wings[0].sections:
        s.airfoil = "f23012"
    for s in wings[1].sections:
        s.airfoil = "dense"
    e = export_avl(m)
    blocks = _airfoil_blocks(e.avl_text)
    assert blocks and max(blocks) <= AVL_MAX_AIRFOIL_POINTS == 299
    assert any("NACA 23012 written as 201 coordinates" in x for x in e.losses)
    assert any("401 coordinates reduced to 201 source points" in x for x in e.losses)
    (tmp_path / "t.avl").write_text(e.avl_text)
    msg = _avl_load_messages(o, tmp_path, "t.avl")
    assert "Building surface" in msg
    assert not re.search(r"overflow|LEFIND|SINVRT|Error", msg, re.I), msg
    v201 = o.run_st(tmp_path, "t.avl")
    # the same model exported at 140 cosine intervals per side (281 points)
    monkeypatch.setattr(avl_mod, "_AVL_RESAMPLE_INTERVALS", 140)
    e281 = export_avl(m)
    assert max(_airfoil_blocks(e281.avl_text)) == 281
    (tmp_path / "t281.avl").write_text(e281.avl_text)
    v281 = o.run_st(tmp_path, "t281.avl")
    for k in ("CLtot", "CDind", "Cmtot", "CLa", "Cma"):
        assert abs(v201[k] - v281[k]) <= 2e-4 * max(abs(v281[k]), 1e-3), (k, v201[k], v281[k])


# ----------------------------------------------------------------------------------------
# OpenVSP
# ----------------------------------------------------------------------------------------
@pytest.fixture(scope="module")
def vsp():
    r = import_geometry(D / "vsp3" / "trainer.vsp3", units="m")
    oracle = json.loads((D / "vsp3" / "oracle.json").read_text())
    return r, oracle, build_mesh(r.model)


def test_vsp3_requires_units():
    with pytest.raises(GeometryImportError, match="units"):
        import_geometry(D / "vsp3" / "trainer.vsp3")


def test_vsp3_wing_sections_match_openvsp(vsp):
    """Lofted AeroForge sections vs OpenVSP 3.51.2 surface points (oracle.json).

    Leading edge: OpenVSP's w = 0.5 point lies on the lofted section ring; trailing edge: the
    midpoint of OpenVSP's w = 0 / w = 1 points equals the ring's TE midpoint.
    Exact sections: ≤ 1e-8 m. Sections the importer reports as approximated ("orientation":
    twist at a dihedral break, pitched/yawed components): ≤ the bound stated in the report.
    """
    r, oracle, mesh = vsp
    bounds = _orientation_bounds(r.report)
    assert set(bounds) == {
        ("MainWing", 1),
        ("MainWing", 2),
        ("HTail", 0),
        ("HTail", 1),
        ("Vane", 0),
        ("Vane", 1),
        ("Wing2", 0),
    }
    n_exact = 0
    for wid, w in r.model.geometry.wings.items():
        rings = _wing_rings(mesh, wid)
        o = oracle[wid][0]
        assert len(o["le"]) == len(w.sections)
        for k, s in enumerate(w.sections):
            ring = _section_ring(rings, s.leading_edge)
            d_te = float(np.linalg.norm((ring[0] + ring[-1]) / 2 - np.array(o["te"][k])))
            d_le = _point_to_polyline(np.array(o["le"][k]), ring)
            tol = bounds.get((wid, k))
            if tol is None:
                n_exact += 1
                assert d_te <= 1e-8 and d_le <= 1e-8, (wid, k, d_te, d_le)
            else:
                assert d_te <= tol * 1.0001 + 1e-9 and d_le <= tol * 1.0001 + 1e-9, (
                    wid,
                    k,
                    d_te,
                    d_le,
                    tol,
                )
    assert n_exact == 7  # of 14 sections


def test_vsp3_bodies_match_openvsp(vsp):
    """Body stations vs OpenVSP points at w = 0, ¼, ½, ¾ (centre, width, height): ≤ 1e-12 m.
    The x–z-symmetric Boom becomes two bodies."""
    r, oracle, _ = vsp
    bodies = r.model.geometry.bodies
    assert set(bodies) == {"Fuselage", "Boom", "Boom_mirror"}
    for bid, b in bodies.items():
        rings = np.array(oracle[bid.removesuffix("_mirror")][0]["ring"])
        if bid.endswith("_mirror"):
            rings = rings * np.array([1.0, -1.0, 1.0])
        for st, ring in zip(b.stations, rings, strict=True):
            assert np.allclose(st.center, ring.mean(axis=0), atol=1e-12)
            assert st.width == pytest.approx(np.ptp(ring[:, 1]), abs=1e-12)
            assert st.height == pytest.approx(np.ptp(ring[:, 2]), abs=1e-12)
    fus = bodies["Fuselage"].stations
    assert fus[2].shape == "superellipse" and fus[2].exponent == pytest.approx(3.0)


def test_vsp3_control_surfaces(vsp):
    """SS_Control u → η: t = u·(N+2) − 1 sections, linear within a panel (y–z arc of the LE)."""
    r, _, _ = vsp
    g = r.model.geometry

    def eta(w, u):
        n = len(w.sections) - 1
        t = u * (n + 2) - 1
        k = min(int(t), n - 1)
        arc = _yz_arc([s.leading_edge for s in w.sections])
        return (arc[k] + (t - k) * (arc[k + 1] - arc[k])) / arc[-1]

    mw = g.wings["MainWing"]
    ail, flp = mw.control_surfaces["aileron"], mw.control_surfaces["flap"]
    assert (ail.eta_start, ail.eta_end) == pytest.approx((eta(mw, 0.55), eta(mw, 0.7)), abs=1e-12)
    assert (flp.eta_start, flp.eta_end) == pytest.approx((eta(mw, 0.3), eta(mw, 0.45)), abs=1e-12)
    assert ail.chord_fraction == pytest.approx(0.25) and flp.chord_fraction == pytest.approx(0.3)
    assert ail.kind == "aileron" and ail.mirror == "antisymmetric" and flp.mirror == "symmetric"
    elv = g.wings["HTail"].control_surfaces["elevator"]
    assert (elv.eta_start, elv.eta_end) == pytest.approx((0.02, 0.98), abs=1e-12)
    rud = g.wings["Fin"].control_surfaces["rudder"]
    assert (rud.eta_start, rud.eta_end, rud.chord_fraction) == pytest.approx(
        (0.02, 0.8, 0.4), abs=1e-12
    )
    # assumed values are reported, never silent
    assumed = " ".join(e.item for e in r.report.by_status("assumed"))
    assert "deflection limits" in assumed and "mirror" in assumed


def test_vsp3_units_scale_exactly():
    a = import_geometry(D / "vsp3" / "trainer.vsp3", units="m").model.geometry
    b = import_geometry(D / "vsp3" / "trainer.vsp3", units="ft").model.geometry
    for wid in a.wings:
        for sa, sb in zip(a.wings[wid].sections, b.wings[wid].sections, strict=True):
            assert np.allclose(
                np.array(sb.leading_edge),
                0.3048 * np.array(sa.leading_edge),
                rtol=1e-14,
                atol=1e-15,
            )
            assert sb.chord == pytest.approx(0.3048 * sa.chord, rel=1e-14)
            assert sb.twist == pytest.approx(sa.twist, abs=1e-15)


def test_vsp3_airfoil_types(vsp):
    r, _, _ = vsp
    af = r.model.airfoils
    assert af["naca2412"].naca == "2412" and af["naca23012"].naca == "23012"
    mw = r.model.geometry.wings["MainWing"]
    assert af[mw.sections[1].airfoil].coordinates is not None  # FileAirfoil
    assert af[mw.sections[2].airfoil].coordinates is not None  # CST, sampled
    assert any("Kulfan CST" in e.message for e in r.report.by_status("approximated"))


def test_vsp3_five_digit_with_zero_design_lift_is_symmetric(tmp_path):
    """FiveDigit with IdealCl = 0 has no camber: stored as NACA 00tt (not an invalid code)."""
    text = (D / "vsp3" / "trainer.vsp3").read_text()
    # the Wing2 tip FiveDigit curve: IdealCl 0.3 → 0
    i = text.index("<Type>16</Type>")
    j = text.rindex('<IdealCl Value="', 0, i)
    k = text.index("/>", j)
    text = text[:j] + '<IdealCl Value="0.0" ID="TESTIDEALCL"' + text[k:]
    (tmp_path / "m.vsp3").write_text(text)
    r = import_geometry(tmp_path / "m.vsp3", units="m")
    assert r.model.geometry.wings["Wing2"].sections[2].airfoil == "naca0012"
    build_mesh(r.model)  # lofts


def test_vsp3_export_reimport_round_trip(vsp):
    """canonical → .vsp3 → import: LEs, chords and bodies identical (≤ 1e-12 m); twists
    identical (≤ 1e-12 rad) except where the export reports a loss (the section plane of a
    root on a dihedral panel or a twisted kink)."""
    r, _, _ = vsp
    e = export_vsp3(r.model)
    assert e.losses  # e.g. rotors/reference geometry/mass are listed, never silent
    import tempfile

    with tempfile.TemporaryDirectory() as td:
        p = Path(td, "x.vsp3")
        p.write_text(e.xml_text)
        r2 = import_geometry(p, units="m")
    g1, g2 = r.model.geometry, r2.model.geometry
    assert set(g1.wings) == set(g2.wings)
    for wid, w in g1.wings.items():
        for s1, s2 in zip(w.sections, g2.wings[wid].sections, strict=True):
            assert np.allclose(s1.leading_edge, s2.leading_edge, atol=1e-12), wid
            assert s2.chord == pytest.approx(s1.chord, abs=1e-12)
        for cid, c in w.control_surfaces.items():
            c2 = g2.wings[wid].control_surfaces[cid]
            assert (c2.eta_start, c2.eta_end, c2.chord_fraction) == pytest.approx(
                (c.eta_start, c.eta_end, c.chord_fraction), abs=1e-12
            )
    for bid, b in g1.bodies.items():
        for s1, s2 in zip(b.stations, g2.bodies[bid].stations, strict=True):
            assert np.allclose(s1.center, s2.center, atol=1e-12)
            assert (s2.width, s2.height) == pytest.approx((s1.width, s1.height), abs=1e-12)


def _vspscript() -> Path | None:
    env = os.environ.get("AEROFORGE_VSPSCRIPT")
    for c in (
        env,
        shutil.which("vspscript"),
        "/Applications/OpenVSP.app/Contents/Resources/vspscript",
    ):
        if c and Path(c).is_file():
            return Path(c)
    return None


@pytest.mark.oracle
def test_vsp3_export_read_by_openvsp(vsp, tmp_path):
    """OpenVSP reads the exported file; its surface points reproduce the canonical lofted
    sections: LE ≤ 1e-9 m everywhere; TE ≤ 1e-8 m except the sections whose plane the
    export reports as a loss (≤ the importer's bound for those sections)."""
    exe = _vspscript()
    if exe is None:
        pytest.skip("OpenVSP vspscript not installed (AEROFORGE_VSPSCRIPT)")
    r, _, mesh = vsp
    e = export_vsp3(r.model)
    (tmp_path / "exported.vsp3").write_text(e.xml_text)
    shutil.copy(D / "vsp3" / "dump_points.vspscript", tmp_path / "dump.vspscript")
    subprocess.run(
        [str(exe), "-script", "dump.vspscript"],
        cwd=tmp_path,
        capture_output=True,
        timeout=300,
        check=False,
    )
    d = json.loads((tmp_path / "dump.json").read_text())
    bounds = _orientation_bounds(r.report)
    for wid, w in r.model.geometry.wings.items():
        pts = np.array(d[wid]["pts"])
        rings = _wing_rings(mesh, wid)
        for k, s in enumerate(w.sections):
            ring = _section_ring(rings, s.leading_edge)
            assert np.linalg.norm(pts[3 * k] - np.array(s.leading_edge)) <= 1e-9, (wid, k)
            d_te = float(
                np.linalg.norm(0.5 * (pts[3 * k + 1] + pts[3 * k + 2]) - (ring[0] + ring[-1]) / 2)
            )
            if (wid, k) in bounds or (k == 0 and wid == "Wing2"):
                assert d_te <= max(bounds.get((wid, k), 0.0), 2e-3), (wid, k, d_te)
            else:
                assert d_te <= 1e-8, (wid, k, d_te)
    for bid, b in r.model.geometry.bodies.items():
        ring = np.array(d[bid]["pts"]).reshape(-1, 4, 3)
        for st, rg in zip(b.stations, ring, strict=True):
            assert np.allclose(st.center, rg.mean(axis=0), atol=1e-9)
            assert np.ptp(rg[:, 1]) == pytest.approx(st.width, abs=1e-9)
            assert np.ptp(rg[:, 2]) == pytest.approx(st.height, abs=1e-9)


# ----------------------------------------------------------------------------------------
# XFLR5
# ----------------------------------------------------------------------------------------
def test_xflr5_glider_values():
    """Units from the file (inches, grams); developed span with per-panel dihedral; twist
    about c/4; zero-length panel merged; fin foil inverted; point masses."""
    r = import_geometry(D / "xflr5" / "glider.xml")
    m = r.model
    assert r.report.units.length_factor == IN
    w = m.geometry.wings["Main_Wing"]
    assert len(w.sections) == 3  # the zero-length panel at y = 20 in is merged
    # tip, by hand: dihedral δ = 10° on the outer panel, twist θ = −2° about c/4 (c = 5 in)
    dl, th, c = math.radians(10.0), math.radians(-2.0), 5.0
    c4 = np.array([3.0 + 0.25 * c, 20.0 + 10.0 * math.cos(dl), 1.0 + 10.0 * math.sin(dl)])
    up = np.array([0.0, -math.sin(dl), math.cos(dl)])
    chat = math.cos(th) * np.array([1.0, 0, 0]) - math.sin(th) * up
    tip_le = (c4 - 0.25 * c * chat) * IN
    assert np.allclose(w.sections[2].leading_edge, tip_le, atol=1e-12)
    assert w.sections[2].chord == pytest.approx(5.0 * IN, rel=1e-14)
    # XFLR5's section plane is normal to the 10° panel; the canonical plane is normal to the
    # LE line, which the twist about c/4 tilts slightly: the importer reports the difference
    msgs = [
        e.message
        for e in r.report.by_status("approximated")
        if e.item == "wing 'Main Wing' section y=30 orientation"
    ]
    bound = float(re.search(r"differ by up to ([0-9.eE+-]+) m", msgs[0]).group(1))
    tip_te = (c4 + 0.75 * c * chat) * IN
    ring = _section_ring(_wing_rings(build_mesh(m), "Main_Wing"), w.sections[2].leading_edge)
    d_te = float(np.linalg.norm((ring[0] + ring[-1]) / 2 - tip_te))
    assert 1e-9 < d_te <= bound * 1.0001
    assert math.degrees(w.sections[2].twist) == pytest.approx(-2.0, abs=1e-4)
    assert w.sections[1].leading_edge == pytest.approx((1.0 * IN, 20.0 * IN, 1.0 * IN), abs=1e-15)
    assert m.airfoils[w.sections[2].airfoil].naca == "2412"  # "NACA 2412" foil name
    # elevator tilt −1.5° → twist −1.5° (positive = LE up)
    el = m.geometry.wings["Elevator"]
    assert math.degrees(el.sections[0].twist) == pytest.approx(-1.5, abs=1e-4)  # plane: as above
    # fin: XFLR5's fin upper surface faces +y; AeroForge's faces −y → cambered foil inverted
    fin = next(x for x in m.geometry.wings.values() if x.role == "vertical_tail")
    assert all(s.airfoil.endswith("_inverted") for s in fin.sections)
    # masses: grams → kg, plane point mass absolute, wing point mass relative to the wing
    items = m.mass.items
    bat = next(v for v in items.values() if "battery" in v.source)
    assert bat.mass == pytest.approx(0.12) and bat.cg == pytest.approx(
        (-2 * IN, 0.0, -0.5 * IN), abs=1e-15
    )
    servo = next(v for v in items.values() if "servo" in v.source)
    assert servo.mass == pytest.approx(0.009) and servo.cg == pytest.approx(
        (5 * IN, 10 * IN, 1 * IN), abs=1e-15
    )
    # XFLR5 has no control-surface geometry in the plane file: reported, not silent
    assert any("control" in e.item for e in r.report.by_status("unsupported"))


def test_xflr5_missing_foil_is_a_clean_error(tmp_path):
    shutil.copy(D / "xflr5" / "glider.xml", tmp_path / "glider.xml")
    with pytest.raises(GeometryImportError, match="af4415"):
        import_geometry(tmp_path / "glider.xml")


# ----------------------------------------------------------------------------------------
# CPACS
# ----------------------------------------------------------------------------------------
def test_cpacs_values():
    """Positionings (chained), section rotations as twist/dihedral, parent translation,
    trailing-edge devices, fuselage stations; all by hand from make_fixture.py."""
    r = import_geometry(D / "cpacs" / "simple_aircraft.xml")
    g = r.model.geometry
    w = g.wings["Wing"]
    assert w.symmetric and w.role == "main_wing"
    d6, d4, d14 = (math.radians(a) for a in (6.0, 4.0, 14.0))
    p1 = 3.0 * np.array([math.sin(d6), math.cos(d6) * math.cos(d4), math.cos(d6) * math.sin(d4)])
    p2 = p1 + 2.5 * np.array(
        [math.sin(d14), math.cos(d14) * math.cos(d4), math.cos(d14) * math.sin(d4)]
    )
    origin = np.array([2.5, 0.0, 0.2])
    for s, p in zip(w.sections, [np.zeros(3), p1, p2], strict=True):
        assert np.allclose(s.leading_edge, origin + p, atol=1e-12)
    assert [s.chord for s in w.sections] == pytest.approx([1.6, 1.2, 0.7], abs=1e-12)
    assert [math.degrees(s.twist) for s in w.sections] == pytest.approx([0.0, -1.0, -3.0], abs=1e-9)
    # flap η in segment 0 (0.1 … 0.9) → whole-wing η by y–z arc length
    arc = _yz_arc([s.leading_edge for s in w.sections])
    flap, ail = w.control_surfaces["Flap"], w.control_surfaces["Aileron"]
    assert (flap.eta_start, flap.eta_end) == pytest.approx(
        (0.1 * arc[1] / arc[2], 0.9 * arc[1] / arc[2]), abs=1e-12
    )
    assert flap.chord_fraction == pytest.approx(0.3, abs=1e-12)  # 1 − xsi 0.7
    assert (math.degrees(ail.deflection_min), math.degrees(ail.deflection_max)) == pytest.approx(
        (-20.0, 15.0)
    )
    # the fin is the wing rotated +90° about x: hingeLineRotation sign reversed for the rudder
    rud = g.wings["Vertical_Tailplane"].control_surfaces["Rudder"]
    assert (math.degrees(rud.deflection_min), math.degrees(rud.deflection_max)) == pytest.approx(
        (-30.0, 30.0)
    )
    assert any("Rudder" in e.item and "sign reversed" in e.message for e in r.report.entries)
    ht = g.wings["Horizontal_Tailplane"]
    assert [math.degrees(s.twist) for s in ht.sections] == pytest.approx([1.5, 1.5], abs=1e-9)
    # fuselage: unit-circle profile × scale; positionings along x (sweep 90°)
    st = g.bodies["Fuselage"].stations
    assert [s.center[0] for s in st] == pytest.approx([0.0, 1.5, 5.5, 9.0], abs=1e-12)
    assert [s.width for s in st] == pytest.approx([0.1, 1.2, 1.2, 0.4], abs=1e-12)
    assert [s.center[2] for s in st] == pytest.approx([0.0, 0.0, 0.05, 0.3], abs=1e-12)
    assert r.model.geometry.reference.area == 12.0
    assert r.report.provenance.format_version == "CPACS 3.5"


def test_cpacs_units_conflict_is_an_error():
    with pytest.raises(GeometryImportError, match="units"):
        import_geometry(D / "cpacs" / "simple_aircraft.xml", units="ft")
