"""Independent verification of the OpenVSP importer/exporter (verify/geometry-import, PR #42).

Expectations V1–V6 were committed before running (validation/reports/
geometry-import-verification.md §1). The fixture is the verifier's own and was built by
OpenVSP 3.51.2 (`tests/data/geometry_import_verify/vsp3/build.vspscript`). It covers:
- three wing panels with wing-level relative dihedral and twist (absolute 4/12/20° and
  −1.5/−3/−4°), with different Twist_Location and Sweep_Location per panel;
- FourSeries, FileAirfoil, CST and FiveDigit sections, and an SS_Control sub-surface;
- a symmetric tail rolled 5°, pitched 3° and yawed 4°, with 6° dihedral and
  RotateAirfoilMatchDideralFlag = 0;
- a vertical fin (X rotation 90°).

The oracle data `dump.json` holds OpenVSP's own surface points, written by `dump.vspscript`:
121-point section rings at u = (k+1)/(n+1), and the leading edge (w = 0.5) at 401 u
values. Lengths are in the model unit (ft here).
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

from aeroforge.geometry import build_mesh
from aeroforge.io import GeometryImportError, export_vsp3, import_geometry

D = Path(__file__).parent / "data" / "geometry_import_verify" / "vsp3"
FT = 0.3048  # m per international foot (exact by definition)
VSPSCRIPT = Path("/Applications/OpenVSP.app/Contents/Resources/vspscript")


@pytest.fixture(scope="module")
def imp():
    r = import_geometry(D / "verify.vsp3", units="ft")
    return r, build_mesh(r.model), json.loads((D / "dump.json").read_text())


def _bounds(report) -> dict[tuple[str, int], float]:
    out = {}
    for e in report.by_status("approximated"):
        m = re.match(r"wing '(.+)' section (\d+) orientation", e.item)
        if m:
            b = re.search(r"up to ([0-9.eE+-]+) m", e.message)
            out[(m.group(1), int(m.group(2)))] = float(b.group(1))
    return out


def _ring(mesh, wid, le):
    rings = np.concatenate([s.rings for s in mesh.sections if s.component == wid])
    d = np.linalg.norm(rings - np.asarray(le), axis=2).min(axis=1)
    j = int(np.argmin(d))
    assert d[j] < 1e-12
    return rings[j]


def _deviations(r, mesh, dump):
    """(wid, k) → (|ΔLE|, |ΔTE|) between OpenVSP and the canonical loft, metres. OpenVSP LE
    = w 0.5 point; TE = midpoint of w 0 and w 1. Canonical TE = ring TE midpoint."""
    out = {}
    for wid, w in r.model.geometry.wings.items():
        pts = np.array(dump[wid]["pts"]) * FT
        for k, s in enumerate(w.sections):
            vr = pts[k * 121 : (k + 1) * 121]
            ring = _ring(mesh, wid, s.leading_edge)
            out[(wid, k)] = (
                float(np.linalg.norm(vr[60] - np.array(s.leading_edge))),
                float(np.linalg.norm(0.5 * (vr[0] + vr[-1]) - 0.5 * (ring[0] + ring[-1]))),
            )
    return out


def test_v1_exactly_mapped_sections(imp):
    """V1: sections without an orientation entry: LE and TE within 1e-8 m (pre-registered)."""
    r, mesh, dump = imp
    dev = _deviations(r, mesh, dump)
    b = _bounds(r.report)
    exact = [k for k in dev if k not in b]
    assert sorted(exact) == [("Fin", 0), ("Fin", 1), ("MainWing", 0)]
    for key in exact:
        le, te = dev[key]
        assert le <= 1e-8, (key, le)
        if key != ("MainWing", 0):  # see test_v1_cambered_naca_root_te
            assert te <= 1e-8, (key, te)


@pytest.mark.xfail(
    strict=True,
    reason="O-1 (pre-existing, geometry module, not the importer): the canonical loft of a "
    "cambered NACA section uses the farthest-sample LE normalisation (D-044; "
    "verify/avl-xfoil D2), which rotates NACA 2413 by 1.9e-3 rad; the 'mapped' root TE "
    "differs from OpenVSP by 2.5e-8 m (> 1e-8 pre-registered).",
)
def test_v1_cambered_naca_root_te(imp):
    r, mesh, dump = imp
    assert _deviations(r, mesh, dump)[("MainWing", 0)][1] <= 1e-8


def test_v2_v3_approximated_sections_within_tight_bounds(imp):
    """V2 measured ≤ reported bound; V3 bound ≤ 10 × measured + 1e-6 m."""
    r, mesh, dump = imp
    dev = _deviations(r, mesh, dump)
    b = _bounds(r.report)
    checked = [("MainWing", 1), ("MainWing", 2), ("MainWing", 3), ("Tail", 1)]
    assert set(checked) <= set(b)
    for key in checked:
        te = dev[key][1]
        assert te <= b[key], (key, te, b[key])
        assert b[key] <= 10.0 * te + 1e-6, (key, te, b[key])
    # LEs of sections on panels whose plane is kept (RotateAirfoilMatchDideralFlag = 1)
    for key in [("MainWing", 1), ("MainWing", 2), ("MainWing", 3)]:
        assert dev[key][0] <= 1e-8


@pytest.mark.xfail(
    strict=True,
    reason="GI-V4: OpenVSP 'Tail' (symmetric, rolled 5°, pitched 3°, yawed 4°): the reported "
    "TE bound for section 0 (0.0277 m) is exceeded (measured 0.0321 m); the yaw moves "
    "OpenVSP's root TE to y = +0.0316 m while the canonical symmetric root is cut by y = 0.",
)
def test_v2_yawed_symmetric_root_within_bound(imp):
    r, mesh, dump = imp
    assert _deviations(r, mesh, dump)[("Tail", 0)][1] <= _bounds(r.report)[("Tail", 0)]


def test_v4_subsurface_u_to_eta(imp):
    """V4: OpenVSP's LE at the SS_Control UStart/UEnd lies on the canonical LE line at the
    canonical eta_start/eta_end (y–z arc fraction)."""
    r, _, dump = imp
    w = r.model.geometry.wings["MainWing"]
    cs = w.control_surfaces["aileron"]
    les = np.array([s.leading_edge for s in w.sections])
    seg = np.hypot(np.diff(les[:, 1]), np.diff(les[:, 2]))
    cum = np.r_[0.0, np.cumsum(seg)]
    lev = np.array(dump["MainWing"]["pts"])[dump["MainWing"]["n"] * 121 :] * FT
    for u, eta_c in ((0.55, cs.eta_start), (0.78, cs.eta_end)):
        p = lev[round(u * 400)]
        best = min(
            (
                float(np.linalg.norm(les[i] + t * (les[i + 1] - les[i]) - p)),
                (cum[i] + t * seg[i]) / cum[-1],
            )
            for i in range(len(les) - 1)
            for t in [
                float(
                    np.clip(
                        (p - les[i])
                        @ (les[i + 1] - les[i])
                        / ((les[i + 1] - les[i]) @ (les[i + 1] - les[i])),
                        0,
                        1,
                    )
                )
            ]
        )
        assert best[0] <= 1e-9 and abs(best[1] - eta_c) <= 1e-9, (u, best, eta_c)
    assert abs(cs.chord_fraction - 0.27) <= 1e-12


def test_v5_units(imp):
    r_ft = imp[0]
    with pytest.raises(GeometryImportError, match="units"):
        import_geometry(D / "verify.vsp3")
    r_m = import_geometry(D / "verify.vsp3", units="m")
    for wid, w in r_ft.model.geometry.wings.items():
        for a, b in zip(w.sections, r_m.model.geometry.wings[wid].sections, strict=True):
            assert np.allclose(
                np.array(a.leading_edge), FT * np.array(b.leading_edge), rtol=1e-14, atol=1e-15
            )
            assert abs(a.chord - FT * b.chord) <= 1e-14 * a.chord


def test_v6_airfoil_kinds_reported(imp):
    r = imp[0]
    af = r.model.airfoils
    secs = r.model.geometry.wings["MainWing"].sections
    assert af[secs[0].airfoil].naca == "2413"  # Camber 0.02, CamberLoc 0.4, t 0.13
    assert af[secs[3].airfoil].naca == "23010"  # IdealCl 0.3 → L = 2; CamberLoc 0.15 → P = 3
    assert af[secs[1].airfoil].coordinates is not None
    assert af[secs[2].airfoil].coordinates is not None
    items = {e.item: e.status for e in r.report.entries}
    assert items["wing 'MainWing' section 2 airfoil CST airfoil"] == "approximated"
    assert any(k.startswith("wing 'MainWing' section 1 airfoil FileAirfoil") for k in items)


def test_roles_from_placed_geometry(imp):
    roles = {k: w.role for k, w in imp[0].model.geometry.wings.items()}
    assert roles == {"MainWing": "main_wing", "Tail": "horizontal_tail", "Fin": "vertical_tail"}


@pytest.mark.oracle
@pytest.mark.skipif(not VSPSCRIPT.is_file(), reason="OpenVSP 3.51.2 vspscript not installed")
def test_oracle_regenerate_and_export_reread(imp, tmp_path):
    """The committed dump is reproducible, and OpenVSP re-reads export_vsp3: LE ≤ 1e-9 m
    everywhere; TE ≤ 1e-8 m except at sections whose loss the export lists."""
    r, mesh, dump = imp
    for f in ("build.vspscript", "dump.vspscript", "vfoil.dat"):
        shutil.copy(D / f, tmp_path / f)
    subprocess.run(
        [str(VSPSCRIPT), "-script", "build.vspscript"],
        cwd=tmp_path,
        capture_output=True,
        timeout=300,
        check=False,
    )
    subprocess.run(
        [str(VSPSCRIPT), "-script", "dump.vspscript"],
        cwd=tmp_path,
        capture_output=True,
        timeout=300,
        check=False,
    )
    fresh = json.loads((tmp_path / "dump.json").read_text())
    for wid in dump:
        assert np.allclose(np.array(fresh[wid]["pts"]), np.array(dump[wid]["pts"]), atol=1e-12)
    e = export_vsp3(r.model, units="ft")
    (tmp_path / "verify.vsp3").write_text(e.xml_text)
    subprocess.run(
        [str(VSPSCRIPT), "-script", "dump.vspscript"],
        cwd=tmp_path,
        capture_output=True,
        timeout=300,
        check=False,
    )
    ex = json.loads((tmp_path / "dump.json").read_text())
    lossy = {("MainWing", 0), ("MainWing", 1), ("MainWing", 2), ("Tail", 0), ("Fin", 0)}
    assert any("MainWing" in s and "root section" in s for s in e.losses)
    assert any("dihedral breaks" in s for s in e.losses)
    assert any("Tail" in s and "root section" in s for s in e.losses)
    for wid, w in r.model.geometry.wings.items():
        pts = np.array(ex[wid]["pts"]) * FT
        for k, s in enumerate(w.sections):
            vr = pts[k * 121 : (k + 1) * 121]
            ring = _ring(mesh, wid, s.leading_edge)
            assert np.linalg.norm(vr[60] - np.array(s.leading_edge)) <= 1e-9
            te = float(np.linalg.norm(0.5 * (vr[0] + vr[-1]) - 0.5 * (ring[0] + ring[-1])))
            if (wid, k) not in lossy:
                assert te <= 1e-8, (wid, k, te)
