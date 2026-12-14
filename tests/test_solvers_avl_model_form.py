"""AVL model-form flag per quantity (#184).

``avl.no_experimental_benchmark`` marks the outputs without a stated model-form error. Inside a
regime of ``MODEL_FORM`` (isolated straight-tapered wings compared with NACA TN 1270 and RM
A51G31 in tests/verify_avl_xfoil_wings.py), C_Lα and the neutral point are left unflagged.
Everything else stays flagged, and so does every output of a run outside all the regimes.
"""

from __future__ import annotations

import math

import pytest

from aeroforge.model import load_aircraft
from aeroforge.solvers import execute
from aeroforge.solvers.aero._asb import FlightCondition
from aeroforge.solvers.aero.avl import BENCHMARKED, MODEL_FORM, AvlAdapter, benchmark_point
from aeroforge.solvers.base import ModelFormUncertainty

R = math.radians
HAVE_AVL = AvlAdapter().detect().available
needs_avl = pytest.mark.skipif(not HAVE_AVL, reason="AVL binary not built: scripts/build_avl.sh")
FLAG = "avl.no_experimental_benchmark"
# NACA TN 1270 wing 2.5-8-44.16: AR 8.04, taper 0.4, quarter-chord line unswept, 4.5° washout
SEMI, CR, CT = 2.286, 0.812626, 0.32505
#: TN 1270 Reynolds number on the reference chord (0.6 m) at sea level, with M set to 0.1 (the
#: tunnel ran pressurised), as tests/verify_avl_xfoil_wings.py runs it
V_RE = 3.5e6 * 1.7894e-5 / (1.225 * 0.6)


def _aircraft(sweep_c4_deg=0.0, ct=CT, tail=False, body=False, controls=False, twist_tip=-4.5,
              airfoils=None):
    x_tip = (CR - ct) / 4 + SEMI * math.tan(R(sweep_c4_deg))
    wing = {"role": "main_wing", "symmetric": True, "sections": [
        {"leading_edge": [0.0, 0.0, 0.0], "chord": CR, "twist": 0.0, "airfoil": "a"},
        {"leading_edge": [x_tip, SEMI, 0.0], "chord": ct, "twist": R(twist_tip),
         "airfoil": "b"}]}
    if controls:
        wing["control_surfaces"] = {"ail": {
            "kind": "aileron", "chord_fraction": 0.25, "eta_start": 0.6, "eta_end": 1.0,
            "deflection_min": -0.3, "deflection_max": 0.3}}
    wings = {"wing": wing}
    if tail:
        wings["htail"] = {"role": "horizontal_tail", "symmetric": True, "sections": [
            {"leading_edge": [2.5, 0.0, 0.0], "chord": 0.3, "twist": 0.0, "airfoil": "c"},
            {"leading_edge": [2.6, 0.7, 0.0], "chord": 0.2, "twist": 0.0, "airfoil": "c"}]}
    geom = {"wings": wings,
            "reference": {"area": SEMI * (CR + ct), "span": 2 * SEMI, "chord": 0.6,
                          "moment_reference": [0.2, 0.0, 0.0]}}
    if body:
        geom["bodies"] = {"fus": {"role": "fuselage", "stations": [
            {"center": [-0.5, 0, 0], "width": 0.2, "height": 0.2},
            {"center": [1.5, 0, 0], "width": 0.2, "height": 0.2}]}}
    return load_aircraft({
        "schema_version": 1,
        "meta": {"name": "mf", "data_status": "public_reference", "vehicle_class": "fixed_wing"},
        "geometry": geom,
        "airfoils": airfoils or {"a": {"naca": "4416"}, "b": {"naca": "4412"},
                                 "c": {"naca": "0012"}}})


def _run(ac, alpha=(0.0, 4.0), beta=0.0, controls=None, velocity=V_RE, mach=0.1, options=None):
    settings = {"conditions": [FlightCondition(velocity=velocity, alpha=R(a), beta=R(beta))
                               for a in alpha], "convergence": False, "strips": False,
                "derivatives": True, "mach": mach}
    if controls:
        settings["controls"] = controls
    if options:
        settings["options"] = options
    return execute(AvlAdapter(), ac, settings)


def _flagged(o):
    (f,) = [f for f in o.flags if f.code == FLAG]
    assert f.status == "unvalidated"
    return set(f.quantities)


def test_manifest_entries_are_well_formed():
    assert AvlAdapter.manifest.model_form_uncertainty == MODEL_FORM
    for m in MODEL_FORM:
        assert m.rel_error_lo <= m.rel_error_hi and m.n_cases >= 1
        assert {"aspect_ratio", "taper", "sweep_c4", "washout", "camber_root", "camber_tip",
                "thickness_root", "thickness_tip", "reynolds", "mach", "alpha", "nchord",
                "nspan"} <= {b.variable for b in m.regime}
        assert m.to_json_dict()["error_kind"] == m.error_kind
    assert set(BENCHMARKED.values()) <= {m.metric for m in MODEL_FORM}
    with pytest.raises(ValueError, match="error_kind"):
        ModelFormUncertainty("x", 0, 0, (), (), "", 1, error_kind="percent")


@needs_avl
def test_isolated_tn1270_wing_clears_the_compared_quantities_only():
    o = _run(_aircraft())
    flagged = _flagged(o)
    assert not flagged & set(BENCHMARKED)  # C_Lα and the neutral points
    assert {"CL", "CD", "Cm", "CL_beta", "Cl_p", "Cm_q"} <= flagged  # never compared
    assert not flagged & {"alpha", "velocity", "mach"}  # inputs echoed, not results
    assert o.unvalidated  # the other outputs keep the flag
    mf = o.settings["model_form_uncertainty"]
    assert sorted(m["metric"] for m in mf) == ["CL_alpha", "Cm_L0", "alpha_L0_deg", "dCm_dCL"]


@needs_avl
@pytest.mark.parametrize(("why", "kw", "run"), [
    ("sweep", {"sweep_c4_deg": 20.0}, {}),
    ("taper", {"ct": CR}, {}),
    ("tail", {"tail": True}, {}),
    ("body", {"body": True}, {}),
    ("beta", {}, {"beta": 2.0}),
    ("alpha", {}, {"alpha": (0.0, 8.0)}),
    ("deflection", {"controls": True}, {"controls": {"ail": R(2.0)}}),
    # the review's cases: AR 8 taper 0.4 planforms with sections or twist never compared
    ("0004 section, 15° washout", {"twist_tip": -15.0, "airfoils": {
        "a": {"naca": "0004"}, "b": {"naca": "0004"}}}, {}),
    ("9912 section, 8° wash-in", {"twist_tip": 8.0, "airfoils": {
        "a": {"naca": "9912"}, "b": {"naca": "9912"}}}, {}),
    ("44-series, no washout", {"twist_tip": 0.0}, {}),
    ("63-series camber position", {"airfoils": {"a": {"naca": "4616"}, "b": {"naca": "4612"}}},
     {}),
    ("Reynolds number", {}, {"velocity": 30.0}),
    ("coarse lattice", {}, {"options": {"nchord": 8, "nspan": 16}}),
    ("uniform spacing", {}, {"options": {"sspace": 0.0}}),
])
def test_outside_the_compared_regimes_every_output_is_flagged(why, kw, run):
    o = _run(_aircraft(**kw), **run)
    flagged = _flagged(o)
    assert set(BENCHMARKED) & set(o.values) <= flagged
    assert "CL" in flagged and o.settings["model_form_uncertainty"] == []


@needs_avl
def test_swept_wing_of_rm_a51g31_is_inside_its_own_regime():
    # AR 3, taper 0.5, 45.59° quarter-chord sweep (45° at 29.6 % chord), as in RM A51G31
    cr, ct = 0.5, 0.25
    semi = 3 * (cr + ct) / 4  # AR = b² / S = 4 semi / (cr + ct) = 3
    ac = load_aircraft({
        "schema_version": 1,
        "meta": {"name": "sw", "data_status": "public_reference", "vehicle_class": "fixed_wing"},
        "geometry": {"wings": {"wing": {"role": "main_wing", "symmetric": True, "sections": [
            {"leading_edge": [0.0, 0.0, 0.0], "chord": cr, "twist": 0.0, "airfoil": "a"},
            {"leading_edge": [(cr - ct) / 4 + semi * math.tan(R(45.59)), semi, 0.0],
             "chord": ct, "twist": 0.0,
             "airfoil": "a"}]}},
            "reference": {"area": semi * (cr + ct), "span": 2 * semi, "chord": 0.39,
                          "moment_reference": [0.2, 0.0, 0.0]}},
        "airfoils": {"a": {"naca": "0010"}}})
    v = 4.0e6 * 1.7894e-5 / (1.225 * 0.39)  # RM A51G31: R = 4 million on the M.A.C.
    o = _run(ac, alpha=(0.0, 4.0), velocity=v, mach=0.25)
    case = AvlAdapter().translate(ac, {"conditions": [FlightCondition(velocity=v)],
                                       "mach": 0.25})
    point, _ = benchmark_point(case)
    assert point["aspect_ratio"][0] == pytest.approx(3.0)
    assert point["reynolds"][0] == pytest.approx(4.0e6, rel=2e-3)
    assert math.degrees(point["sweep_c4"][0]) == pytest.approx(45.59)
    assert not _flagged(o) & set(BENCHMARKED)
    assert {m["benchmark"][:12] for m in o.settings["model_form_uncertainty"]} == {"Kolbe, Boltz"}


@needs_avl
def test_coordinate_sections_are_read_as_avl_reads_them():
    # the TN 1270 sections given as coordinates (AFILE) are inside the regime like the NACA
    # keyword: camber, its position and thickness come from AVL's GETCAM reading
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).parent))
    from verify_avl_xfoil_wings import naca4_coordinates

    afs = {"a": {"coordinates": naca4_coordinates("4416")},
           "b": {"coordinates": naca4_coordinates("4412")}}
    o = _run(_aircraft(airfoils=afs))
    assert not _flagged(o) & set(BENCHMARKED)
