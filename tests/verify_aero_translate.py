"""Independent verification: canonical model → AeroSandbox translation and control signs.

Reviewer-written (PR #20 verification). Expected geometry is derived by hand in each test from the
canonical definitions in python/aeroforge/model/aircraft.py (structural frame x aft / y right /
z up; η = normalised y–z arc length of the LE trace; hinge at x/c = 1 − chord_fraction; twist
positive LE up about the local spanwise axis) and AeroSandbox 4.2.10's documented geometry
(WingXSec twist in degrees about the LE; ControlSurface.hinge_point = hinge x/c;
``symmetric=False`` reverses the mirrored half). Control signs are derived physically from
docs/conventions.md, not from the implementation's ``infer_binding``.
"""

from __future__ import annotations

import math

import numpy as np
import pytest
from _verify_aero_common import DEG, REF, aircraft, conventional, ctrl, fc, run, scalar, sec

pytest.importorskip("aerosandbox")

GEOM_TOL = 1e-12  # pure arithmetic on round numbers: round-off only


def _xsecs(tr, name):
    w = next(w for w in tr.airplane.wings if w.name == name)
    return w, [(np.asarray(x.xyz_le, float), float(x.chord), float(x.twist),
                [(c.name, bool(c.symmetric), float(c.hinge_point)) for c in x.control_surfaces])
               for x in w.xsecs]


def test_wing_with_sweep_dihedral_twist_offset_and_aileron():
    """Straight LE from (1,0,0) to (1.5,4,0.4): η is linear in y, so the aileron limits
    η = 0.5, 0.9 fall at y = 2.0, 3.6. LE, chord, twist interpolate linearly (model doc:
    linear loft). Expected cross-sections (hand-computed): η ∈ {0, .5, .9, 1}."""
    from aeroforge.solvers.aero.translate import aircraft_to_asb

    ac = aircraft({"w": {"role": "main_wing",
                         "sections": [sec((1, 0, 0), 2.0, 0.05), sec((1.5, 4, 0.4), 1.0, -0.02)],
                         "control_surfaces": {"ail": ctrl("aileron", 0.25, 0.5, 0.9)}}})
    tr = aircraft_to_asb(ac)
    w, xs = _xsecs(tr, "w")
    assert w.symmetric is True
    expect = []
    for eta in (0.0, 0.5, 0.9, 1.0):
        expect.append((np.array([1 + 0.5 * eta, 4 * eta, 0.4 * eta]), 2.0 - eta,
                       math.degrees(0.05 - 0.07 * eta)))
    assert len(xs) == 4
    for (le, c, tw, _), (le_e, c_e, tw_e) in zip(xs, expect, strict=True):
        np.testing.assert_allclose(le, le_e, atol=GEOM_TOL)
        assert c == pytest.approx(c_e, abs=GEOM_TOL)
        assert tw == pytest.approx(tw_e, abs=1e-10)
    # aileron only on the panel η 0.5–0.9 (AeroSandbox reads controls from the inboard xsec),
    # antisymmetric (asb symmetric=False), hinge at 1 − 0.25 = 0.75
    assert [x[3] for x in xs] == [[], [("ail", False, 0.75)], [], []]


def test_polyhedral_eta_uses_yz_arc_length():
    """LE (0,0,0) → (0,3,0) → (0,6,4): segment y–z lengths 3 and 5 (total 8).
    η 0.25 → s = 2 → (0,2,0); η 0.75 → s = 6 → 3/5 along segment 2 → (0, 4.8, 2.4)."""
    from aeroforge.solvers.aero.translate import aircraft_to_asb

    ac = aircraft({"w": {"role": "main_wing",
                         "sections": [sec((0, 0, 0), 1.0), sec((0, 3, 0), 1.0),
                                      sec((0, 6, 4), 1.0)],
                         "control_surfaces": {"f": ctrl("flap", 0.2, 0.25, 0.75)}}})
    _, xs = _xsecs(aircraft_to_asb(ac), "w")
    les = np.array([x[0] for x in xs])
    np.testing.assert_allclose(les, [[0, 0, 0], [0, 2, 0], [0, 3, 0], [0, 4.8, 2.4], [0, 6, 4]],
                               atol=GEOM_TOL)
    assert [bool(x[3]) for x in xs] == [False, True, True, False, False]
    assert all(c == ("f", True, pytest.approx(0.8)) for x in xs[1:3] for c in x[3])


def test_fin_rudder_and_reference_passthrough():
    """Non-mirrored fin: coordinates pass through (structural = AeroSandbox geometry axes);
    explicit reference values and moment reference are used verbatim."""
    from aeroforge.solvers.aero.translate import aircraft_to_asb

    ac = conventional()
    tr = aircraft_to_asb(ac)
    fin, xs = _xsecs(tr, "fin")
    assert fin.symmetric is False
    np.testing.assert_allclose([x[0] for x in xs], [[4, 0, 0], [4.2, 0, 1.2]], atol=GEOM_TOL)
    assert xs[0][3] == [("rud", True, pytest.approx(0.7))]
    assert (tr.reference.S, tr.reference.b, tr.reference.cbar) == (10.0, 10.0, 1.0)
    assert tr.reference.moment_ref_struct == (0.25, 0.0, 0.0)
    np.testing.assert_allclose(tr.airplane.xyz_ref, [0.25, 0, 0])


def test_twist_sign_equals_incidence():
    """A uniform +3° twist (LE up) at α = 0 must lift like the untwisted wing at α = 3°.
    VLM, rectangular AR 10 flat (NACA 0012) wing. Tolerance 3 %: the two cases differ only by
    second-order geometry (cos α ≈ 1 − 1.4e-3) and by the wake leaving along +x relative to a
    rotated chord; a sign error would give −100 %."""
    tw = aircraft({"w": {"role": "main_wing",
                         "sections": [sec((0, 0, 0), 1, 3 * DEG), sec((0, 5, 0), 1, 3 * DEG)]}},
                  REF)
    flat = aircraft({"w": {"role": "main_wing",
                           "sections": [sec((0, 0, 0), 1), sec((0, 5, 0), 1)]}}, REF)
    cl_tw = scalar(run("asb.vlm", tw, [fc(alpha_deg=0)]), "CL")
    cl_a = scalar(run("asb.vlm", flat, [fc(alpha_deg=3)]), "CL")
    assert cl_tw > 0
    assert abs(cl_tw - cl_a) / cl_a < 0.03


def test_body_station_passthrough():
    from aeroforge.model import Aircraft
    from aeroforge.solvers.aero.translate import aircraft_to_asb

    d = conventional().model_dump(mode="json")
    d["geometry"]["bodies"] = {"fus": {"role": "fuselage", "stations": [
        {"center": [0, 0, 0], "width": 0, "height": 0},
        {"center": [1.0, 0, 0.1], "width": 0.8, "height": 1.0, "shape": "ellipse"},
        {"center": [5.0, 0, 0.2], "width": 0.2, "height": 0.3, "shape": "rectangle"}]}}
    tr = aircraft_to_asb(Aircraft.model_validate(d))
    xs = tr.airplane.fuselages[0].xsecs
    np.testing.assert_allclose([x.xyz_c for x in xs], [[0, 0, 0], [1, 0, 0.1], [5, 0, 0.2]])
    assert [(x.width, x.height) for x in xs] == [(0, 0), (0.8, 1.0), (0.2, 0.3)]
    assert xs[1].shape == 2.0
    assert any("rectangular" in w for w in tr.warnings)


# ---- control signs, derived physically ------------------------------------------------------
# docs/conventions.md: +δ gives a NEGATIVE moment about the associated body axis.
# * elevator TE down on an aft tail → more tail lift (ΔCL > 0) at an arm aft of the reference
#   → nose-down (ΔCm < 0).
# * aileron: right TE down / left TE up → right wing lifts more → left-wing-down roll (ΔCl < 0).
# * rudder TE left (−y): a TE deflection produces force opposite to the TE motion (as TE-down
#   flap gives lift up) → side force +y on the fin (ΔCY > 0, body y right); the fin is aft of the
#   reference → nose-left (ΔCn < 0); the fin's centre of pressure is ABOVE the reference
#   (body z < 0) → M_x = y F_z − z F_y = −z F_y > 0 (ΔCl > 0).
# * flap TE down → ΔCL > 0.

CONTROL_METHODS = ("asb.aerobuildup", "asb.liftingline")


@pytest.mark.parametrize("method", CONTROL_METHODS)
def test_control_signs_physical(method):
    ac = conventional()
    c = [fc(alpha_deg=2)]
    base = run(method, ac, c)
    d = {}
    for role in ("elevator", "aileron", "rudder", "flap"):
        o = run(method, ac, c, controls={role: 5 * DEG})
        d[role] = {k: scalar(o, k) - scalar(base, k) for k in ("CL", "CY", "Cl", "Cm", "Cn")}
    assert d["elevator"]["CL"] > 0 and d["elevator"]["Cm"] < 0
    assert d["aileron"]["Cl"] < 0
    # antisymmetric deflection: ΔCL only from up/down section nonlinearity, ≪ ΔCl
    assert abs(d["aileron"]["CL"]) < 0.2 * abs(d["aileron"]["Cl"])
    assert d["rudder"]["CY"] > 0 and d["rudder"]["Cn"] < 0 and d["rudder"]["Cl"] > 0
    assert d["flap"]["CL"] > 0
    # symmetric surfaces must not produce lateral output on a symmetric airframe at β = 0
    for role in ("elevator", "flap"):
        for k in ("CY", "Cl", "Cn"):
            assert abs(d[role][k]) < 1e-9


@pytest.mark.parametrize("method", CONTROL_METHODS)
def test_control_increment_odd_in_delta_for_symmetric_tail(method):
    """Tail with NACA 0012 at α = 0 on a planar wing: ΔCm(+δe) = −ΔCm(−δe) by up/down
    reflection symmetry of the tail section. Tolerance 2 % of |ΔCm| (NeuralFoil is
    symmetric to round-off per its flip-averaging; AeroBuildup's AR factor is even)."""
    ac = conventional(dihedral_deg=0.0, with_fin=False)
    c = [fc(alpha_deg=0)]
    base = scalar(run(method, ac, c), "Cm")
    up = scalar(run(method, ac, c, controls={"elevator": 5 * DEG}), "Cm") - base
    dn = scalar(run(method, ac, c, controls={"elevator": -5 * DEG}), "Cm") - base
    assert up < 0
    assert abs(up + dn) < 0.02 * abs(up)


# D1 (fixed): formerly xfail — the default mirror='symmetric' made twin rudders splay (ΔCn = 0).
def test_twin_fin_rudder_default_mirror_gives_yaw_control():
    ac = conventional(twin_fins=True, with_tail=False)
    c = [fc(alpha_deg=2)]
    base = run("asb.aerobuildup", ac, c)
    o = run("asb.aerobuildup", ac, c, controls={"rudder": 5 * DEG})
    assert scalar(o, "Cn") - scalar(base, "Cn") < -1e-3


def test_twin_fin_rudder_antisymmetric_mirror_is_correct():
    """With mirror='antisymmetric' both rudders move TE-left: ΔCY > 0, ΔCn < 0."""
    ac = conventional(twin_fins=True, with_tail=False, fin_mirror="antisymmetric")
    c = [fc(alpha_deg=2)]
    base = run("asb.aerobuildup", ac, c)
    o = run("asb.aerobuildup", ac, c, controls={"rudder": 5 * DEG})
    assert scalar(o, "CY") - scalar(base, "CY") > 0
    assert scalar(o, "Cn") - scalar(base, "Cn") < 0


# D5 stays xfail: upstream AeroSandbox model form (effective-alpha flap model), not changed by
# AeroForge. Fix round: documented in both manifests and flagged on every result with a
# deflection (asb.control_section_moment_missing; tests/test_solvers_control_channels.py).
@pytest.mark.parametrize("method", CONTROL_METHODS)
@pytest.mark.xfail(strict=True, reason=(
    "defect (upstream model, documented only for NeuralFoil): a TE-down flap must give a "
    "nose-down section moment about c/4 (thin-airfoil Δcm = −0.057 for 5°, 25 % flap); the "
    "3-D methods return ΔCm ≥ 0 for a tailless wing with the reference at c/4"))
def test_flap_nose_down_moment_tailless(method):
    ac = conventional(with_tail=False, with_fin=False, dihedral_deg=0.0)
    c = [fc(alpha_deg=2)]
    d = (scalar(run(method, ac, c, controls={"flap": 5 * DEG}), "Cm")
         - scalar(run(method, ac, c), "Cm"))
    assert d < 0


# D4 stays xfail: upstream LiftingLine wake model, not changed by AeroForge. Fix round:
# documented in the manifest and flagged when detected
# (asb.liftingline_coplanar_control_wake; tests/test_solvers_control_channels.py).
@pytest.mark.xfail(strict=True, reason=(
    "defect (upstream LiftingLine, undocumented): a tail coplanar with the wing's trailing "
    "legs sits on the flap-edge vortex lines; the flap ΔCm changes by ~2x when the tail is moved "
    "0.05 c̄ out of the plane (0.153 → 0.081 measured), i.e. control cross-coupling is "
    "position-singular"))
def test_liftingline_flap_tail_coupling_not_singular():
    """Tolerance: a 0.05 c̄ vertical tail offset is a small geometric change; the downwash at
    the tail should change smoothly, so |ΔCm| should change by < 25 %."""
    def ac_z(zt):
        return aircraft({
            "wing": {"role": "main_wing", "sections": [sec((0, 0, 0), 1), sec((0, 5, 0), 1)],
                     "control_surfaces": {"flp": ctrl("flap", 0.25, 0.05, 0.45)}},
            "htail": {"role": "horizontal_tail",
                      "sections": [sec((4, 0, zt), 0.8), sec((4, 1.5, zt), 0.8)]}}, REF)
    c = [fc(alpha_deg=2)]
    vals = []
    for zt in (0.0, 0.05):
        a = ac_z(zt)
        vals.append(scalar(run("asb.liftingline", a, c, controls={"flap": 5 * DEG}), "Cm")
                    - scalar(run("asb.liftingline", a, c), "Cm"))
    assert abs(vals[0] - vals[1]) < 0.25 * abs(vals[1])


def test_aileron_on_unmirrored_wing_is_supported():
    """D6 (fixed; this test formerly characterised the defect by asserting SolverInputError):
    a canonical wing defined without mirroring (both halves explicit) carrying an aileron must
    be analysable. A plain VLM polar runs; with AeroBuildup, +δa on the right-hand aileron
    (η 0.75–0.95 of the y = −5 → 5 m LE trace, i.e. y 2.5–4.5 m) moves its TE down
    (conventions.md: right TE down), lifting the right wing → ΔCl < 0, as derived for
    test_control_signs_physical."""
    ac = aircraft({"wing": {"role": "main_wing", "symmetric": False,
                            "sections": [sec((0, -5, 0), 1), sec((0, 0, 0), 1),
                                         sec((0, 5, 0), 1)],
                            "control_surfaces": {"ail_r": ctrl("aileron", 0.25, 0.75, 0.95)}}},
                  REF)
    assert np.isfinite(scalar(run("asb.vlm", ac, [fc(alpha_deg=2)]), "CL"))
    c = [fc(alpha_deg=2)]
    d = (scalar(run("asb.aerobuildup", ac, c, controls={"aileron": 5 * DEG}), "Cl")
         - scalar(run("asb.aerobuildup", ac, c), "Cl"))
    assert d < 0
