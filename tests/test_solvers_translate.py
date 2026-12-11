"""Phase 2: canonical model → AeroSandbox translation, sign conventions, aero table from a model."""

from __future__ import annotations

import copy
import math

import numpy as np
import pytest

pytest.importorskip("aerosandbox", reason="needs `uv sync --extra aero`")

from aero_checks import run
from aero_geometry import CONTROL_SURFACES, conventional_airplane

from aeroforge.model import Aircraft, derived, load_aircraft
from aeroforge.solvers import SolverInputError
from aeroforge.solvers.aero.database import build_aero_table, validate_aero_table
from aeroforge.solvers.aero.translate import aircraft_to_asb
from aeroforge.testing import example_aircraft_dict

R = math.radians
FAST_VLM = {"spanwise_resolution": 4, "chordwise_resolution": 4}


def conventional_canonical(x_cg: float = 0.25) -> Aircraft:
    """The aero_geometry.conventional_airplane geometry expressed as a canonical model.

    Control surfaces span exactly the AeroSandbox panels they occupy there, so both paths must
    produce identical AeroSandbox geometry.
    """
    ap = conventional_airplane(x_cg=x_cg)

    def sections(w, af):
        return [{"leading_edge": list(map(float, xs.xyz_le)), "chord": float(xs.chord),
                 "twist": R(float(xs.twist)), "airfoil": af} for xs in w.xsecs]

    wing, htail, fin = ap.wings
    eta_mid = 0.5  # the aileron panel is the outer of two equal-arc panels
    cs = {"deflection_min": -0.4, "deflection_max": 0.4}
    doc = {
        "schema_version": 1,
        "meta": {"name": "TEST-ONLY conventional", "data_status": "test_fixture",
                 "vehicle_class": "fixed_wing"},
        "geometry": {
            "reference": {"area": ap.s_ref, "span": ap.b_ref, "chord": ap.c_ref,
                          "moment_reference": [x_cg, 0.0, 0.0]},
            "wings": {
                "wing": {"role": "main_wing", "symmetric": True,
                         "sections": sections(wing, "n2412"),
                         "control_surfaces": {"ail": {"kind": "aileron", "chord_fraction": 0.25,
                                                      "eta_start": eta_mid, "eta_end": 1.0,
                                                      **cs}}},
                "htail": {"role": "horizontal_tail", "symmetric": True,
                          "sections": sections(htail, "n0012"),
                          "control_surfaces": {"elev": {"kind": "elevator", "chord_fraction": 0.4,
                                                        "eta_start": 0.0, "eta_end": 1.0, **cs}}},
                "fin": {"role": "vertical_tail", "symmetric": False,
                        "sections": sections(fin, "n0012"),
                        "control_surfaces": {"rud": {"kind": "rudder", "chord_fraction": 0.4,
                                                     "eta_start": 0.0, "eta_end": 1.0, **cs}}},
            },
        },
        "airfoils": {"n2412": {"naca": "2412"}, "n0012": {"naca": "0012"}},
        "operating_conditions": {
            "cruise": {"altitude": 1500.0, "true_airspeed": 55.0, "delta_isa": 10.0},
            "fast": {"altitude": 3000.0, "mach": 0.25},
            "trimmed": {"altitude": 0.0, "true_airspeed": 40.0, "deflections": {"elev": R(-3)}},
        },
    }
    return load_aircraft(doc)


def test_dihedral_arc_split_matches_reference_geometry():
    # The test wing's two panels have equal y–z arc length (2.5 m each / cos 3°), so the
    # aileron η range [0.5, 1] is exactly the outer panel and no extra section is inserted.
    tr = aircraft_to_asb(conventional_canonical())
    assert [len(w.xsecs) for w in tr.airplane.wings] == [3, 2, 2]


def _wing_tip_to_tip(ap):
    """``ap`` with its mirrored main wing entered left tip → right tip (unmirrored), built by
    hand: port xsecs are the x–z reflections (equal chord, twist, airfoil), the root xsec at
    y = 0 becomes interior (AeroSandbox's bisector frame ŷ). The root is untwisted, so the
    geometry module's mitre section there is the root section itself."""
    import aerosandbox as asb

    w = ap.wings[0]
    left = [asb.WingXSec(xyz_le=[x.xyz_le[0], -x.xyz_le[1], x.xyz_le[2]], chord=x.chord,
                         twist=x.twist, airfoil=x.airfoil) for x in reversed(w.xsecs[1:])]
    left[0].control_surfaces = [asb.ControlSurface(name="aileron", symmetric=False,
                                                   hinge_point=0.75)]
    ap.wings[0] = asb.Wing(name=w.name, symmetric=False, xsecs=[*left, *w.xsecs])
    return ap


@pytest.mark.parametrize("aid", ("asb.vlm", "asb.aerobuildup"))
def test_canonical_and_native_paths_identical(aid):
    # Same geometry through the canonical translator and through hand-built AeroSandbox objects
    # → identical coefficients (frames pass through; twist, airfoils, reference map 1:1).
    # Round-3 fix (N3): VortexLatticeMethod solves a canonical mirrored wing rooted on y = 0
    # with dihedral tip to tip (the geometry module's joint at y = 0), while native AeroSandbox
    # input is solved as given (and flagged); the native counterpart of the canonical wing is
    # therefore the tip-to-tip one. AeroBuildup re-mirrors either form and takes the native one.
    cond = [{"velocity": 40, "alpha": R(4), "beta": R(3), "p": 0.1, "q": 0.05, "r": -0.05}]
    opts = FAST_VLM if aid == "asb.vlm" else {}
    a = run(aid, conventional_canonical(), cond, options=opts)
    ap = conventional_airplane()
    if aid == "asb.vlm":
        ap = _wing_tip_to_tip(ap)
    b = run(aid, ap, cond, options=opts)
    for k in ("CL", "CD", "CY", "Cl", "Cm", "Cn"):
        assert a[k][0] == pytest.approx(b[k][0], rel=1e-12, abs=1e-15), k


def test_control_signs_through_canonical_model():
    # Canonical deflections follow conventions.md: δe>0 → Cm<0, δa>0 → Cl<0, δr>0 → Cn<0.
    # Canonical ids (elev/ail/rud) and roles are both accepted as control keys.
    ac = conventional_canonical()
    c = [{"velocity": 40, "alpha": R(2)}]
    for key, coeff in (("elev", "Cm"), ("elevator", "Cm"), ("ail", "Cl"), ("aileron", "Cl"),
                       ("rud", "Cn"), ("rudder", "Cn")):
        up = run("asb.aerobuildup", ac, c, controls={key: R(5)})[coeff][0]
        dn = run("asb.aerobuildup", ac, c, controls={key: R(-5)})[coeff][0]
        assert up < dn, (key, up, dn)
    # identical to the native path with the same physical deflection
    nat = run("asb.aerobuildup", conventional_airplane(), c, control_surfaces=CONTROL_SURFACES,
              controls={"rudder": R(5)})
    can = run("asb.aerobuildup", ac, c, controls={"rud": R(5)})
    assert can["Cn"][0] == pytest.approx(nat["Cn"][0], rel=1e-12)


def test_eta_split_inserts_sections_and_places_surface():
    doc = example_aircraft_dict()
    ac = load_aircraft(doc)
    tr = aircraft_to_asb(ac)
    w = {wg.name: wg for wg in tr.airplane.wings}["main_wing"]
    # main wing: η cuts {0, 0.05, 0.55, 0.6, 0.95, 1} → 6 cross-sections
    assert len(w.xsecs) == 6
    sec = ac.geometry.wings["main_wing"].sections
    for xs, e in zip(w.xsecs, (0.0, 0.05, 0.55, 0.6, 0.95, 1.0), strict=True):
        le = (1 - e) * np.array(sec[0].leading_edge) + e * np.array(sec[1].leading_edge)
        np.testing.assert_allclose(xs.xyz_le, le, atol=1e-12)
        assert xs.chord == pytest.approx((1 - e) * sec[0].chord + e * sec[1].chord, rel=1e-12)
    names = [[c.name for c in xs.control_surfaces] for xs in w.xsecs]
    assert names == [[], ["flap"], [], ["aileron"], [], []]
    flap = w.xsecs[1].control_surfaces[0]
    ail = w.xsecs[3].control_surfaces[0]
    assert flap.symmetric and not ail.symmetric
    assert flap.hinge_point == pytest.approx(0.7) and ail.hinge_point == pytest.approx(0.75)
    # the rotor is reported, not silently dropped; reference from geometry.reference or wing
    assert any("rotors" in m for m in tr.warnings)


def test_reference_defaults_to_main_wing_and_mac_quarter_chord():
    ac = load_aircraft(example_aircraft_dict())
    assert ac.geometry.reference is None
    tr = aircraft_to_asb(ac)
    mw = ac.geometry.wings["main_wing"]
    assert tr.reference.S == pytest.approx(derived.planform_area(mw), rel=1e-15)
    assert tr.reference.b == pytest.approx(derived.span(mw), rel=1e-15)
    assert tr.reference.cbar == pytest.approx(derived.mean_aerodynamic_chord(mw), rel=1e-15)
    le = derived.mac_leading_edge(mw)
    assert tr.reference.moment_ref_struct[0] == pytest.approx(le[0] + 0.25 * tr.reference.cbar)
    assert any("MAC quarter chord" in m for m in tr.warnings)
    tr2 = aircraft_to_asb(ac, moment_ref_struct=[3.0, 0.0, 0.5])
    assert tr2.reference.moment_ref_struct == (3.0, 0.0, 0.5)


def test_twist_sign_le_up_increases_lift():
    ac = conventional_canonical()
    d = ac.model_dump()
    for s in d["geometry"]["wings"]["wing"]["sections"]:
        s["twist"] = R(2.0)
    twisted = Aircraft.model_validate(d)
    c = [{"velocity": 40, "alpha": 0.0}]
    cl0 = run("asb.vlm", ac, c, options=FAST_VLM)["CL"][0]
    cl2 = run("asb.vlm", twisted, c, options=FAST_VLM)["CL"][0]
    assert cl2 > cl0  # positive (LE-up) incidence adds lift


def test_named_operating_conditions():
    ac = conventional_canonical()
    o = run("asb.aerobuildup", ac, [{"operating_condition": "cruise", "alpha": R(2)},
                                    {"operating_condition": "fast", "alpha": R(2)}])
    assert o["velocity"][0] == pytest.approx(55.0) and o["altitude"][0] == 1500.0
    assert o["mach"][1] == pytest.approx(0.25, rel=1e-12)  # Mach round-trips through ISA
    # ΔISA = +10 K lowers density at fixed TAS → lower q
    o2 = run("asb.aerobuildup", ac, [{"velocity": 55.0, "altitude": 1500.0, "alpha": R(2)}])
    assert o["q_dyn"][0] < o2["q_dyn"][0]
    # fixed deflections from the operating condition are applied (δe = −3° → nose-up)
    t = run("asb.aerobuildup", ac, [{"operating_condition": "trimmed", "alpha": R(2)}])
    z = run("asb.aerobuildup", ac, [{"velocity": 40.0, "alpha": R(2)}])
    assert t["Cm"][0] > z["Cm"][0]
    with pytest.raises(SolverInputError):
        run("asb.aerobuildup", ac, [{"operating_condition": "trimmed"},
                                    {"operating_condition": "cruise"}])
    with pytest.raises(SolverInputError):
        run("asb.aerobuildup", ac, [{"operating_condition": "nope"}])


def test_mixed_control_kinds_bind_both_channels():
    # elevon = elevator (mirror-image halves) + aileron (antisymmetric halves) on one surface;
    # translated as two co-located AeroSandbox surfaces with those parities.
    d = example_aircraft_dict()
    d["geometry"]["wings"]["htail"]["control_surfaces"]["elevator"]["kind"] = "elevon"
    tr = aircraft_to_asb(load_aircraft(d))
    assert tr.control_surfaces["elevator"] == ["elevator:elevator"]
    assert "elevator:aileron" in tr.control_surfaces["aileron"]
    assert tr.control_roles["elevator:aileron"] == "aileron"
    htail = next(w for w in tr.airplane.wings if w.name == "htail")
    flags = {cs.name: cs.symmetric for xs in htail.xsecs for cs in xs.control_surfaces}
    assert flags == {"elevator:elevator": True, "elevator:aileron": False}


def test_aero_table_from_canonical_model():
    ac = load_aircraft(example_aircraft_dict())
    t = build_aero_table(
        "asb.aerobuildup", ac, alpha=np.radians([-2.0, 2.0, 6.0]), beta=np.radians([-4.0, 0, 4]),
        mach=[0.12, 0.18], moment_ref_struct=[2.4, 0.0, 0.5],
        controls={r: {"delta": list(np.radians([-10.0, 0.0, 10.0]))}
                  for r in ("elevator", "aileron", "rudder")}
        | {"flap": {"delta": list(np.radians([0.0, 20.0]))}},
    )
    validate_aero_table(t)
    assert t["reference"]["moment_ref_struct"] == [2.4, 0.0, 0.5]
    assert "rotors" in t["provenance"]["notes"]

    def inc(role, c, i_d):
        ax = t["controls"][role]["axes"]
        a = np.array(t["controls"][role][c]).reshape(len(ax["alpha"]), len(ax["mach"]),
                                                     len(ax["delta"]))
        return a[1, 0, i_d]

    assert inc("elevator", "dCm", 2) < 0 and inc("aileron", "dCl", 2) < 0
    assert inc("rudder", "dCn", 2) < 0 and inc("flap", "dCL", 1) > 0
    # hash changes when the model changes
    d = copy.deepcopy(example_aircraft_dict())
    d["geometry"]["wings"]["htail"]["sections"][0]["chord"] = "0.95 m"
    t2 = build_aero_table("asb.aerobuildup", load_aircraft(d), alpha=[0.0], beta=[0.0],
                          mach=[0.12], moment_ref_struct=[2.4, 0.0, 0.5], damping=False)
    assert t2["provenance"]["inputs_hash"] != t["provenance"]["inputs_hash"]
