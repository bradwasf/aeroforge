"""Wing lofting and planform quantities against OpenVSP 3.51.2 and AeroSandbox 4.2.10.

Independent oracle: OpenVSP's own wing builder and CompGeom, run by
``validation/scripts/geometry_openvsp_oracle.vspscript``; its output for four made-up wings is
committed in ``tests/data/geometry_benchmark/openvsp_wings.json`` (see PROVENANCE.md there).
Set ``AEROFORGE_VSPSCRIPT`` to regenerate it and compare.

Scope (OpenVSP conventions established before the comparison):

* OpenVSP lofts a wing segment as a ruled surface between its two cross-sections, so only
  **untwisted** wings are compared (AeroForge interpolates twist rotationally between its
  stations).
* With ``RotateAirfoilMatchDideralFlag`` and ``CorrectAirfoilthicknessFlag`` on, a joint
  cross-section lies in the bisector plane with its thickness stretched by 1/cos(κ/2) (the
  mitre), and the root of the first panel is always the symmetry-plane mitre. So a dihedral
  first panel is compared only as a symmetric wing with constant chord and no sweep.
* ``FourSeries`` with ``SharpTEFlag = 0`` is the standard open-TE thickness form closed by a
  straight TE segment, as AeroForge's TE-base strip. OpenVSP fits the section with a
  degree-7 piecewise polynomial; its deviation from the NACA equations (up to 6.1e-6 c on these
  sections) sets the tolerances below.

Tolerances:

* B1 (wetted area and volume of the whole wing, each code Richardson-extrapolated from its two
  finest levels, p = 2): relative difference ≤ 1.5e-4 (perimeter × 6.1e-6 c / section area).
  Each code's observed order over three levels must lie in [1.8, 2.2] for the comparison to
  be meaningful.
* B1a (section shape): every OpenVSP surface point within 1e-5 c of the AeroForge NACA polygon
  (4000 cosine intervals) placed in the documented section frame.
* B1b (lofted rings): every OpenVSP surface point of every cross-section within 1e-5 c of
  AeroForge's own lofted ring (``Mesh.sections``, 400 airfoil intervals) at that station: the
  OpenVSP section fit (6.1e-6 c) plus the ring's chord sag (≈ 1e-6 c). This fixes the section
  orientation (an upside-down cambered section is ≥ 4e-2 c away), which areas and volumes do
  not.
* B2 (span, planform area, MAC, aspect ratio): 1e-12 relative against OpenVSP, AeroSandbox and
  the closed-form trapezoid values.
"""

from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest
from geometry_cases import doc

from aeroforge.geometry import MeshSettings, build_mesh, component_properties, naca
from aeroforge.model import aspect_ratio, mean_aerodynamic_chord, planform_area, span

DATA = Path(__file__).parent / "data" / "geometry_benchmark"
ORACLE = DATA / "openvsp_wings.json"
SCRIPT = Path(__file__).parents[1] / "validation" / "scripts" / "geometry_openvsp_oracle.vspscript"

_MAC_VSPSCRIPT = "/Applications/OpenVSP.app/Contents/Resources/vspscript"
TOL_B1 = 1.5e-4
TOL_B1A = 1e-5
TOL_B1B = 1e-5
TOL_B2 = 1e-12
ORDER_BAND = (1.8, 2.2)

_T25 = math.tan(math.radians(25.0))
_G10 = math.radians(10.0)
_G15 = math.radians(15.0)
_G30 = math.radians(30.0)


def _u(gamma: float) -> np.ndarray:
    """Section normal ('up') direction of a panel with dihedral gamma: x̂ × ŝ."""
    return np.array([0.0, -math.sin(gamma), math.cos(gamma)])


# Case definitions, written once from the OpenVSP script's parameters. For every OpenVSP
# cross-section: (leading edge, chord, up direction, thickness stretch).
CASES = {
    "rect": dict(
        code="0012",
        symmetric=False,
        sections=[((0.0, 0.0, 0.0), 1.0), ((0.0, 3.0, 0.0), 1.0)],
        rings=[((0, 0, 0), 1.0, _u(0), 1.0), ((0, 3, 0), 1.0, _u(0), 1.0)],
    ),
    "taper_sweep": dict(
        code="2412",
        symmetric=False,
        sections=[((0.0, 0.0, 0.0), 1.6), ((2.5 * _T25, 2.5, 0.0), 0.64)],
        rings=[((0, 0, 0), 1.6, _u(0), 1.0), ((2.5 * _T25, 2.5, 0), 0.64, _u(0), 1.0)],
    ),
    "dihedral_sym": dict(
        code="4415",
        symmetric=True,
        sections=[((0.0, 0.0, 0.0), 1.2), ((0.0, 2 * math.cos(_G10), 2 * math.sin(_G10)), 1.2)],
        rings=[
            ((0, 0, 0), 1.2, _u(0), 1.0 / math.cos(_G10)),  # symmetric-root mitre (y = 0 plane)
            ((0, 2 * math.cos(_G10), 2 * math.sin(_G10)), 1.2, _u(_G10), 1.0),
        ],
    ),
    "kink": dict(
        code="4412",
        symmetric=False,
        sections=[
            ((0.0, 0.0, 0.0), 1.0),
            ((0.0, 1.5, 0.0), 1.0),
            ((0.0, 1.5 + 1.5 * math.cos(_G30), 1.5 * math.sin(_G30)), 1.0),
        ],
        rings=[
            ((0, 0, 0), 1.0, _u(0), 1.0),
            ((0, 1.5, 0), 1.0, _u(_G15), 1.0 / math.cos(_G15)),  # kink mitre (bisector plane)
            ((0, 1.5 + 1.5 * math.cos(_G30), 1.5 * math.sin(_G30)), 1.0, _u(_G30), 1.0),
        ],
    ),
}


@pytest.fixture(scope="module")
def oracle() -> dict:
    return json.loads(ORACLE.read_text())


def _aircraft(case: dict):
    w = {
        "role": "other",
        "symmetric": case["symmetric"],
        "sections": [
            {"leading_edge": list(le), "chord": c, "airfoil": "af"} for le, c in case["sections"]
        ],
    }
    return doc({"wings": {"w": w}}, {"af": {"naca": case["code"]}})


def _richardson(q1: float, q2: float) -> float:
    """Q(h/2) + (Q(h/2) − Q(h))/3 (second order, refinement ratio 2)."""
    return q2 + (q2 - q1) / 3.0


def _order(q0: float, q1: float, q2: float) -> float:
    return math.log2(abs(q0 - q1) / abs(q1 - q2))


def _af_levels(case: dict) -> list[tuple[float, float]]:
    ac = _aircraft(case)
    out = []
    for n in (100, 200, 400):
        mesh = build_mesh(ac, MeshSettings(airfoil_intervals=n))
        props = [p for p in component_properties(mesh, ac) if p.kind == "lifting_surface"]
        assert len(props) == 1 and props[0].topology.watertight
        out.append((props[0].wetted_area, props[0].volume))
    return out


def _vsp_levels(oracle: dict, name: str) -> list[tuple[float, float]]:
    rec = oracle[name]
    key = ("Wet_Area", "Wet_Vol") if rec["symmetric"] else ("Theo_Area", "Theo_Vol")
    lv = {r["Tess_W"]: r for r in rec["compgeom"]}
    assert all(r["n_comp_results"] == 1 for r in rec["compgeom"])
    return [(lv[t][key[0]], lv[t][key[1]]) for t in (129, 257, 513)]


@pytest.mark.parametrize("name", list(CASES))
def test_b1_case_definition_matches_openvsp(oracle, name):
    """The AeroForge model and the OpenVSP wing are the same wing: OpenVSP's LE (w = 0.5) and
    TE midpoint (w = 0) of every cross-section equal the case definition to 1e-12 m."""
    rec = oracle[name]
    assert rec["n_xsec"] == len(CASES[name]["rings"])
    for ring, (le, c, _, _) in zip(rec["rings"], CASES[name]["rings"], strict=True):
        r = np.asarray(ring)
        assert np.abs(r[120] - np.asarray(le)).max() <= 1e-12
        assert np.abs(r[0] - np.add(le, (c, 0.0, 0.0))).max() <= 1e-12


@pytest.mark.parametrize("name", list(CASES))
def test_b1_wetted_area_and_volume_match_openvsp_compgeom(oracle, name):
    af = _af_levels(CASES[name])
    vsp = _vsp_levels(oracle, name)
    for j, what in enumerate(("area", "volume")):
        qa = [lv[j] for lv in af]
        qv = [lv[j] for lv in vsp]
        p_af, p_vsp = _order(*qa), _order(*qv)
        assert ORDER_BAND[0] <= p_vsp <= ORDER_BAND[1], f"OpenVSP {what} order {p_vsp:.3f}"
        assert ORDER_BAND[0] <= p_af <= ORDER_BAND[1], f"AeroForge {what} order {p_af:.3f}"
        a_star, v_star = _richardson(qa[1], qa[2]), _richardson(qv[1], qv[2])
        rel = (a_star - v_star) / v_star
        print(
            f"B1 {name} {what}: AeroForge* {a_star:.10g} OpenVSP* {v_star:.10g} "
            f"rel {rel:+.3e} (orders {p_af:.3f} / {p_vsp:.3f})"
        )
        assert abs(rel) <= TOL_B1


def _section_polygon(code: str) -> np.ndarray:
    s = naca(code, 4000)
    return np.vstack([s.upper[::-1], s.lower[1:], s.upper[-1:]])  # closed by the TE base


def _dist_to_polyline(pts: np.ndarray, poly: np.ndarray) -> np.ndarray:
    a, b = poly[:-1], poly[1:]
    ab = b - a
    l2 = np.maximum((ab * ab).sum(1), 1e-300)
    out = np.empty(len(pts))
    for i, q in enumerate(pts):
        t = np.clip(((q - a) * ab).sum(1) / l2, 0.0, 1.0)
        out[i] = np.sqrt((((a + t[:, None] * ab) - q) ** 2).sum(1)).min()
    return out


@pytest.mark.parametrize("name", list(CASES))
def test_b1a_section_shape_matches_openvsp_four_series(oracle, name):
    poly = _section_polygon(CASES[name]["code"])
    worst = 0.0
    for ring, (le, c, up, stretch) in zip(oracle[name]["rings"], CASES[name]["rings"], strict=True):
        r = np.asarray(ring) - np.asarray(le, dtype=float)
        x = r @ np.array([1.0, 0.0, 0.0]) / c
        y = r @ up / (c * stretch)
        off = r - c * (np.outer(x, [1.0, 0.0, 0.0]) + stretch * np.outer(y, up))
        d = _dist_to_polyline(np.c_[x, y], poly)
        worst = max(worst, float(d.max()), float(np.abs(off).max()) / c)
    print(f"B1a {name}: max distance {worst:.3e} c")
    assert worst <= TOL_B1A


@pytest.mark.parametrize("name", list(CASES))
def test_b1b_lofted_rings_match_openvsp_sections(oracle, name):
    case = CASES[name]
    mesh = build_mesh(_aircraft(case), MeshSettings(airfoil_intervals=400))
    rings = [r for ss in mesh.sections if ss.component == "w" for r in ss.rings]
    assert rings
    les = np.array([r[np.argmin(r[:, 0])] for r in rings])
    worst = 0.0
    for ring, (le, c, _, _) in zip(oracle[name]["rings"], case["rings"], strict=True):
        k = int(np.argmin(np.linalg.norm(les - np.asarray(le, dtype=float), axis=1)))
        af = rings[k]
        closed = np.vstack([af, af[:1]])  # Selig ring closed by the TE base
        d = _dist_to_polyline(np.asarray(ring), closed) / c
        worst = max(worst, float(d.max()))
    print(f"B1b {name}: max distance {worst:.3e} c")
    assert worst <= TOL_B1B


def _asb_wing(case: dict):
    asb = pytest.importorskip("aerosandbox")
    return asb.Wing(
        symmetric=case["symmetric"],
        xsecs=[
            asb.WingXSec(
                xyz_le=list(le), chord=c, twist=0.0, airfoil=asb.Airfoil(f"naca{case['code']}")
            )
            for le, c in case["sections"]
        ],
    )


@pytest.mark.parametrize("name", list(CASES))
def test_b2_planform_against_openvsp_aerosandbox_and_closed_form(oracle, name):
    case = CASES[name]
    w = _aircraft(case).geometry.wings["w"]
    af = {
        "span": span(w),
        "area": planform_area(w),
        "mac": mean_aerodynamic_chord(w),
        "ar": aspect_ratio(w),
    }
    rec = oracle[name]
    vsp = {
        "span": rec["TotalSpan"],
        "area": rec["TotalArea"],
        "mac": rec["MAC"],
        "ar": rec["TotalSpan"] ** 2 / rec["TotalArea"],
    }
    aw = _asb_wing(case)
    asb = {
        "span": float(aw.span("yz")),
        "area": float(aw.area("planform")),
        "mac": float(aw.mean_aerodynamic_chord()),
        "ar": float(aw.aspect_ratio()),
    }
    refs = {"OpenVSP": vsp, "AeroSandbox": asb}
    if len(case["sections"]) == 2:  # trapezoid closed forms
        (le0, cr), (le1, ct) = case["sections"]
        k = 2.0 if case["symmetric"] else 1.0
        half = math.hypot(le1[1] - le0[1], le1[2] - le0[2])
        lam = ct / cr
        refs["closed form"] = {
            "span": k * half,
            "area": k * half * (cr + ct) / 2.0,
            "mac": 2.0 / 3.0 * cr * (1.0 + lam + lam * lam) / (1.0 + lam),
            "ar": (k * half) ** 2 / (k * half * (cr + ct) / 2.0),
        }
    for ref_name, ref in refs.items():
        for q, v in af.items():
            assert v == pytest.approx(ref[q], rel=TOL_B2, abs=0.0), (ref_name, q, v, ref[q])


@pytest.mark.oracle
def test_oracle_file_regenerates_with_openvsp(tmp_path):
    """Re-run the OpenVSP script and compare every number with the committed oracle file."""
    exe = os.environ.get("AEROFORGE_VSPSCRIPT") or shutil.which("vspscript")
    if not exe and Path(_MAC_VSPSCRIPT).is_file():
        exe = _MAC_VSPSCRIPT
    if not exe:
        pytest.skip("OpenVSP vspscript not installed (AEROFORGE_VSPSCRIPT)")
    # vspscript's exit status is not an error indicator (it returns non-zero after a normal run)
    subprocess.run([exe, "-script", str(SCRIPT)], cwd=tmp_path, capture_output=True, timeout=600)
    new = json.loads((tmp_path / "openvsp_wings.json").read_text())
    old = json.loads(ORACLE.read_text())
    assert new["openvsp_version"] == old["openvsp_version"]

    def flat(o, path=""):
        if isinstance(o, dict):
            for k in sorted(o):
                yield from flat(o[k], f"{path}/{k}")
        elif isinstance(o, list):
            for i, v in enumerate(o):
                yield from flat(v, f"{path}/{i}")
        else:
            yield path, o

    fo, fn = dict(flat(old)), dict(flat(new))
    assert fo.keys() == fn.keys()
    for k, v in fo.items():
        if isinstance(v, float):
            assert fn[k] == pytest.approx(v, rel=1e-12, abs=1e-15), k
        else:
            assert fn[k] == v, k
