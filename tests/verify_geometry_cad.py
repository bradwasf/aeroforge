"""Independent verification of the optional STEP export (``cad`` extra, OCP).

The ``cad`` extra is installed by ``scripts/check.sh`` (``uv sync --all-extras``), so these
tests run in the gate. Where OCP is missing they are SKIPPED with an explicit reason, and pytest
prints the reason in the ``-ra`` summary (configured in pyproject). The "OCP absent" behaviour
is verified for real (import blocked in a subprocess), not by monkeypatching ``cad_available``.

Tolerance T13 (fixed before running): volumes rel ≤ 1e-5 against the exact solids (the
implementer reports |rel| ≤ 4.13e-6); OCP's default (non-adaptive) volume on the NACA prism is
reported and the implementer's "≈ 20 % low" claim is accepted if the ratio lies in [0.75, 0.85].
"""

from __future__ import annotations

import math
import subprocess
import sys
import textwrap

import pytest
from geometry_cases import cylinder, rect_wing

from aeroforge.geometry import MeshSettings, build_mesh
from aeroforge.testing import example_aircraft

ocp = pytest.importorskip("OCP", reason="optional 'cad' extra (OCP) not installed")

from aeroforge.geometry import cad  # noqa: E402

A = (0.29690, -0.12600, -0.35160, 0.28430, -0.10150)  # [NACA-R460] p. 4 (verifier's reading)


def _read_solids(path):
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.STEPControl import STEPControl_Reader
    from OCP.TopAbs import TopAbs_SOLID
    from OCP.TopExp import TopExp_Explorer

    r = STEPControl_Reader()
    assert r.ReadFile(str(path)) == IFSelect_RetDone
    r.TransferRoots()
    ex = TopExp_Explorer(r.OneShape(), TopAbs_SOLID)
    out = []
    while ex.More():
        out.append(ex.Current())
        ex.Next()
    return out


def _vol(shape, adaptive=True):
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps

    g = GProp_GProps()
    if adaptive:
        BRepGProp.VolumeProperties_s(shape, g, 1e-9, True)
    else:
        BRepGProp.VolumeProperties_s(shape, g)
    return g.Mass()


def _bbox(shape):
    from OCP.Bnd import Bnd_Box
    from OCP.BRepBndLib import BRepBndLib

    b = Bnd_Box()
    BRepBndLib.AddOptimal_s(shape, b, False, False)
    lo, hi = b.CornerMin(), b.CornerMax()
    return lo.X(), lo.Y(), lo.Z(), hi.X(), hi.Y(), hi.Z()


def test_t13_cylinder_and_naca_prism_volumes(tmp_path):
    r, L = 0.5, 2.0
    (s,) = _read_solids(cad.write_step(cylinder(r, L), tmp_path / "c.step"))
    rel_c = _vol(s) / (math.pi * r * r * L) - 1
    b, c = 3.0, 1.0
    (w,) = _read_solids(cad.write_step(rect_wing(b, c), tmp_path / "w.step"))
    area = 2 * 0.6 * (A[0] * 2 / 3 + A[1] / 2 + A[2] / 3 + A[3] / 4 + A[4] / 5)
    rel_w = _vol(w) / (area * c * c * b) - 1
    print(f"cylinder rel {rel_c:.3e}  NACA prism rel {rel_w:.3e}")
    assert abs(rel_c) <= 1e-5 and abs(rel_w) <= 1e-5
    # frame and units: the solid spans exactly the structural coordinates in metres
    x0, y0, z0, x1, y1, z1 = _bbox(s)
    assert (x0, x1) == pytest.approx((0.0, L), abs=1e-7)
    assert (y0, y1, z0, z1) == pytest.approx((-r, r, -r, r), abs=1e-4)
    text = (tmp_path / "c.step").read_text(errors="replace")
    assert "SI_UNIT($,.METRE.)" in text and "AUTOMOTIVE_DESIGN" in text  # AP214


def test_t13_default_volume_under_integration_claim(tmp_path):
    b, c = 3.0, 1.0
    (w,) = _read_solids(cad.write_step(rect_wing(b, c), tmp_path / "w.step"))
    ratio = _vol(w, adaptive=False) / _vol(w, adaptive=True)
    print(f"default/adaptive volume ratio, NACA 0012 prism: {ratio:.4f}")
    assert 0.75 <= ratio <= 0.85


def test_step_whole_aircraft_volumes_close_to_mesh(tmp_path):
    ac = example_aircraft()
    p = cad.write_step(ac, tmp_path / "a.step")
    solids = _read_solids(p)
    m = build_mesh(ac, MeshSettings())
    names = [ss.component for ss in m.sections]
    assert len(solids) == len(names) == 4
    for name, s in zip(names, solids, strict=True):
        vm = m.volume(m.group(name))
        vs = _vol(s)
        # spline sections vs inscribed polygons: O(h²) difference; fuselage K = 32 polygon
        # factor 0.64 % (implementer's report) → bound 1 % fixed before running
        assert abs(vs / vm - 1) <= 0.01, (name, vs, vm)


def test_error_when_ocp_truly_absent():
    code = textwrap.dedent(
        """
        import sys
        sys.modules["OCP"] = None  # import system: "import OCP" now raises ImportError
        from aeroforge.geometry import cad
        from aeroforge.testing import example_aircraft
        assert cad.cad_available() is False
        try:
            cad.write_step(example_aircraft(), "never.step")
        except cad.CadUnavailableError as e:
            print("MSG:", e)
        else:
            raise SystemExit("no error")
        """
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    # 2026-12-11 (issue #60): the cad extra is an on-demand component in installed apps; the
    # message offers the consented component install and keeps the checkout route
    assert "MSG: STEP export needs the optional 'cad' component" in out.stdout
    assert "aeroforge components install cad" in out.stdout
    assert "In a source checkout: uv sync --extra cad." in out.stdout
    assert "nothing is downloaded unless you ask" in out.stdout
