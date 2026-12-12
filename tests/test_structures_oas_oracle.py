"""OpenAeroStruct (oas-oracle dependency group) as an independent oracle for the wing-box section
and the cantilever beam. OpenAeroStruct is never imported by the library.

What is compared (pinned openaerostruct 2.12.2, OpenMDAO 3.45.2):

1. Wingbox section (``SectionPropertiesWingbox``, flat-skinned rectangular box from airfoil
   points at the spars) against :class:`CellSection` on the matched midline rectangle: OAS takes
   the airfoil points as the outer mould line with spars inside the spar stations, i.e. a
   midline of width W − t_w and height H − t_s.
2. Tube section (``SectionPropertiesTube``: exact thick-walled annulus) against a regular
   256-gon :class:`CellSection` on the midline radius R = r_o − t/2.
3. OAS spatial-beam FEM (12-dof frame elements, cubic Hermite bending: exact at the nodes for
   nodal loads) against :func:`solve_cantilever`, with the OAS tube and OAS wingbox section
   properties, and the full matched case (OAS wingbox properties + FEM versus CellSection +
   solve_cantilever).

Pre-registered tolerances (fixed before the first run):

* Material area of the rectangle: both are the exact area 2 W t_s + 2 H t_w − 4 t_s t_w:
  1e-12 relative. Enclosed (midline) area: OAS subtracts the spar halves over the full depth H,
  the midline rectangle over H − t_s, so A_enc,OAS − A_enc = −t_s t_w exactly: 1e-10 relative.
* Second moments and torsion constant of the rectangle: thin-walled theory versus OAS's
  thick-wall/corner bookkeeping differ by O(t/ℓ) per wall: |Δ|/value ≤ 3 max(t_s, t_w)/min(W, H).
* Tube: polygon (side error 7/6 (π/N)² for J, below 2 (π/N)² for A and I) plus thin- versus
  thick-wall ((t/2R)²): |Δ|/value ≤ 2 (π/N)² + (t/2R)².
* FEM versus beam integration with identical EI, GJ: both exact for nodal loads, so round-off
  of a sparse LU solve: 1e-8 relative (to the largest value) at every node.
* Matched wingbox case: on a uniform beam w ∝ 1/EI and θ ∝ 1/GJ, so the deflection (twist)
  ratio must equal the inverse Iz (J) ratio: 1e-8 relative.
"""

from __future__ import annotations

import math
import warnings

import numpy as np
import pytest

from aeroforge.analyses.structures import CellSection
from aeroforge.analyses.structures.beam import ElementStiffness, PointLoad, solve_cantilever

pytestmark = pytest.mark.oracle
oas = pytest.importorskip("openaerostruct")
om = pytest.importorskip("openmdao.api")

E, G = 70.0e9, 27.0e9
HALF_SPAN = 5.0
NY = 21  # full-span nodes; the clamped root is the middle node (symmetry=False)

# rectangular box: chord 1 m, spars at 15 % and 60 %, depth 12 %
X_FS, X_RS, DEPTH = 0.15, 0.60, 0.12
W, H = X_RS - X_FS, DEPTH
T_SKIN, T_SPAR = 2.0e-3, 3.0e-3


def _problem(build):
    p = om.Problem(reports=False)
    build(p.model)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        p.setup()
        p.run_model()
    return p


def _mesh():
    y = np.linspace(-HALF_SPAN, HALF_SPAN, NY)
    mesh = np.zeros((2, NY, 3))
    mesh[:, :, 1] = y
    mesh[1, :, 0] = 1.0
    return mesh


def _wingbox_surface():
    return dict(
        name="wing", mesh=_mesh(), fem_model_type="wingbox", symmetry=False,
        original_wingbox_airfoil_t_over_c=DEPTH,
        data_x_upper=np.array([X_FS, X_RS]), data_x_lower=np.array([X_FS, X_RS]),
        data_y_upper=np.array([H / 2, H / 2]), data_y_lower=np.array([-H / 2, -H / 2]),
        E=E, G=G, struct_weight_relief=False, distributed_fuel_weight=False,
    )


def oas_wingbox_section():
    from openaerostruct.structures.section_properties_wingbox import SectionPropertiesWingbox

    n = NY - 1

    def build(m):
        iv = om.IndepVarComp()
        for k, v, u in (("streamwise_chords", 1.0, "m"), ("fem_chords", 1.0, "m"), ("fem_twists", 0.0, "deg"),
                        ("spar_thickness", T_SPAR, "m"), ("skin_thickness", T_SKIN, "m"), ("t_over_c", DEPTH, None)):
            iv.add_output(k, val=np.full(n, v), units=u)
        m.add_subsystem("iv", iv, promotes=["*"])
        m.add_subsystem("sec", SectionPropertiesWingbox(surface=_wingbox_surface()), promotes=["*"])

    p = _problem(build)
    return {k: float(p[k][0]) for k in ("A", "A_enc", "Iz", "Iy", "J")}


def matched_cell():
    """Midline rectangle of the OAS box: webs at x_fs + t_w/2 and x_rs − t_w/2, covers at
    ±(H − t_s)/2."""
    w, h = W - T_SPAR, H - T_SKIN
    nodes = np.array([[0.0, 0.0], [w, 0.0], [w, h], [0.0, h]]) + np.array([X_FS + T_SPAR / 2, -h / 2])
    return CellSection(nodes, np.array([T_SKIN, T_SPAR, T_SKIN, T_SPAR]))


def oas_fem(props, loads_right):
    """Tip-to-tip OAS beam with uniform section ``props`` (A, Iy, Iz, J); ``loads_right`` (ny_half, 2):
    vertical force and torque about +y at the right-half nodes (root first). Returns (uz, θy)
    at the right-half nodes."""
    from openaerostruct.structures.assemble_k_group import AssembleKGroup
    from openaerostruct.structures.compute_nodes import ComputeNodes
    from openaerostruct.structures.spatial_beam_states import SpatialBeamStates

    surf = dict(name="wing", mesh=_mesh(), fem_model_type="tube", fem_origin=0.375, symmetry=False,
                E=E, G=G, struct_weight_relief=False, distributed_fuel_weight=False)
    loads = np.zeros((NY, 6))
    mid = NY // 2
    loads[mid:, 2] = loads_right[:, 0]
    loads[mid:, 4] = loads_right[:, 1]

    def build(m):
        iv = om.IndepVarComp()
        iv.add_output("mesh", val=surf["mesh"], units="m")
        for k, u in (("A", "m**2"), ("Iy", "m**4"), ("Iz", "m**4"), ("J", "m**4")):
            iv.add_output(k, val=np.full(NY - 1, props[k]), units=u)
        iv.add_output("loads", val=loads, units="N")
        m.add_subsystem("iv", iv, promotes=["*"])
        m.add_subsystem("nodes", ComputeNodes(surface=surf), promotes=["*"])
        m.add_subsystem("asm", AssembleKGroup(surface=surf), promotes=["*"])
        m.add_subsystem("states", SpatialBeamStates(surface=surf), promotes=["*"])

    d = _problem(build)["disp"]
    return d[mid:, 2].copy(), d[mid:, 4].copy()


def aeroforge_beam(ei, gj, loads_right):
    y = np.linspace(0.0, HALF_SPAN, NY // 2 + 1)
    n = len(y) - 1
    pls = [PointLoad(float(yk), force=float(f), torque=float(t))
           for yk, (f, t) in zip(y[1:], loads_right[1:], strict=True)]
    st = ElementStiffness(np.full(n, ei), np.full(n, gj), np.zeros(n), np.zeros(n))

    def zero(s, j):
        return np.zeros_like(s)

    r = solve_cantilever(y, zero, zero, pls, st, 0.0)
    return r.deflection, r.twist


def loads():
    yh = np.linspace(0.0, HALF_SPAN, NY // 2 + 1)
    f = 900.0 * np.sqrt(1 - (yh / HALF_SPAN) ** 2) + 50.0
    t = -40.0 + 15.0 * yh / HALF_SPAN
    out = np.column_stack([f, t])
    out[0] = 0.0  # nothing on the clamped root
    return out


@pytest.fixture(autouse=True)
def _cwd(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)  # OpenMDAO must not write into the repository


def test_wingbox_section_against_oas():
    o = oas_wingbox_section()
    sec = matched_cell()
    izz, ixx, _ = sec.second_moments
    assert sec.material_area == pytest.approx(o["A"], rel=1e-12)
    assert o["A_enc"] - sec.enclosed_area == pytest.approx(-T_SKIN * T_SPAR, rel=1e-10)
    bound = 3 * max(T_SKIN, T_SPAR) / min(W, H)
    for ours, theirs in ((izz, o["Iz"]), (ixx, o["Iy"]), (sec.torsion_constant, o["J"])):
        assert abs(ours / theirs - 1) <= bound, (ours, theirs, bound)
    # OAS puts the beam axis at the spar-depth-weighted spar position: the box centre here,
    # which is the shear centre of the doubly symmetric box
    assert sec.shear_centre_x == pytest.approx((X_FS + X_RS) / 2, rel=1e-12)


def test_tube_section_against_oas():
    from openaerostruct.structures.section_properties_tube import SectionPropertiesTube

    r_o, t, n = 0.1, 2.0e-3, 256

    def build(m):
        iv = om.IndepVarComp()
        iv.add_output("radius", val=np.full(NY - 1, r_o), units="m")
        iv.add_output("thickness", val=np.full(NY - 1, t), units="m")
        m.add_subsystem("iv", iv, promotes=["*"])
        m.add_subsystem("sec", SectionPropertiesTube(surface={"mesh": _mesh()}), promotes=["*"])

    p = _problem(build)
    R = r_o - t / 2
    ang = 2 * np.pi * np.arange(n) / n
    sec = CellSection(np.column_stack([R * np.cos(ang), R * np.sin(ang)]), np.full(n, t))
    izz, ixx, ixz = sec.second_moments
    bound = 2 * (math.pi / n) ** 2 + (t / (2 * R)) ** 2
    for ours, key in ((sec.material_area, "A"), (izz, "Iz"), (ixx, "Iy"), (sec.torsion_constant, "J")):
        assert abs(ours / float(p[key][0]) - 1) <= bound, (key, ours, float(p[key][0]), bound)
    assert abs(ixz) <= 1e-12 * izz


@pytest.mark.parametrize("model", ["tube", "wingbox"])
def test_fem_matches_beam_integration_with_the_same_stiffness(model):
    if model == "tube":
        r_o, t = 0.1, 2.0e-3
        r_i = r_o - t
        props = {"A": math.pi * (r_o**2 - r_i**2), "Iy": math.pi * (r_o**4 - r_i**4) / 4}
        props |= {"Iz": props["Iy"], "J": 2 * props["Iy"]}
    else:
        props = oas_wingbox_section()
    ld = loads()
    uz, th = oas_fem(props, ld)
    w, tw = aeroforge_beam(E * props["Iz"], G * props["J"], ld)
    np.testing.assert_allclose(w, uz, rtol=0, atol=1e-8 * np.max(np.abs(uz)))
    np.testing.assert_allclose(tw, th, rtol=0, atol=1e-8 * np.max(np.abs(th)))
    assert np.max(np.abs(uz)) > 0 and np.max(np.abs(th)) > 0


def test_matched_wingbox_case_differs_only_through_section_properties():
    o = oas_wingbox_section()
    sec = matched_cell()
    ld = loads()
    uz, th = oas_fem(o, ld)
    w, tw = aeroforge_beam(E * sec.effective_izz, G * sec.torsion_constant, ld)
    assert w[-1] / uz[-1] == pytest.approx(o["Iz"] / sec.effective_izz, rel=1e-8)
    assert tw[-1] / th[-1] == pytest.approx(o["J"] / sec.torsion_constant, rel=1e-8)
