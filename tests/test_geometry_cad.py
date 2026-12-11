"""Optional STEP export (``cad`` extra). Skipped when OCP is not installed (optional
dependency, not a failing test)."""

from __future__ import annotations

import math

import pytest
from geometry_cases import cylinder, rect_wing

from aeroforge.geometry import cad
from aeroforge.testing import example_aircraft

A = (0.29690, -0.12600, -0.35160, 0.28430, -0.10150)  # [NACA-R460] p. 4


def test_unavailable_error_when_missing(monkeypatch, tmp_path):
    monkeypatch.setattr(cad, "cad_available", lambda: False)
    with pytest.raises(cad.CadUnavailableError):
        cad.write_step(example_aircraft(), tmp_path / "x.step")


def _read_volumes(path):
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.STEPControl import STEPControl_Reader
    from OCP.TopAbs import TopAbs_SOLID
    from OCP.TopExp import TopExp_Explorer

    r = STEPControl_Reader()
    assert r.ReadFile(str(path)) == IFSelect_RetDone
    r.TransferRoots()
    shape = r.OneShape()
    vols = []
    ex = TopExp_Explorer(shape, TopAbs_SOLID)
    while ex.More():
        g = GProp_GProps()
        # adaptive integration (eps): the default fixed-order Gauss rule under-integrates
        # B-spline faces with many knots (observed −20 % on a NACA prism during development)
        BRepGProp.VolumeProperties_s(ex.Current(), g, 1e-9, True)
        vols.append(g.Mass())
        ex.Next()
    return vols


def test_step_round_trip_volumes(tmp_path):
    pytest.importorskip("OCP")
    # cylinder: periodic cubic spline through K = 32 points of a circle; radial deviation of
    # an interpolating cubic ~ h⁴κ³/384 with h = 2πr/32 → relative area error ~1e-5.
    r, L = 0.5, 2.0
    p = cad.write_step(cylinder(r, L), tmp_path / "c.step")
    text = p.read_text(errors="replace")
    assert text.startswith("ISO-10303-21;") and "SI_UNIT($,.METRE.)" in text
    (v,) = _read_volumes(p)
    assert v == pytest.approx(math.pi * r * r * L, rel=1e-4)
    # rectangular NACA 0012 wing: B-spline section through 81 points; same bound
    b, c = 3.0, 1.0
    p = cad.write_step(rect_wing(b, c), tmp_path / "w.step")
    (v,) = _read_volumes(p)
    area = 2 * 0.6 * (A[0] * 2 / 3 + A[1] / 2 + A[2] / 3 + A[3] / 4 + A[4] / 5)
    assert v == pytest.approx(area * c * c * b, rel=1e-4)


def test_step_whole_aircraft(tmp_path):
    pytest.importorskip("OCP")
    from OCP.BRepCheck import BRepCheck_Analyzer

    solids = cad.build_solids(example_aircraft())
    assert [n for n, _ in solids] == ["htail", "main_wing", "vtail", "fuselage"]
    assert all(BRepCheck_Analyzer(s).IsValid() for _, s in solids)
    p = cad.write_step(example_aircraft(), tmp_path / "a.step")
    assert len(_read_volumes(p)) == 4
