"""Round-2 re-check of the AVL ↔ AeroSandbox cross-validation (D5) and of RC1 across adapters.

Expectations R2-2 (AeroSandbox part) and R2-6 in validation/reports/avl-xfoil-verification.md
§14.1, written before these checks ran. Both codes run here at their documented defaults
except for the lattice density; AVL with a near-zero vortex core where stated (its
lattice-independent limit, D3).
"""

from __future__ import annotations

import functools
import math

import pytest
from aero_canonical import conventional

from aeroforge.model import load_aircraft
from aeroforge.solvers import execute
from aeroforge.solvers.aero import translate
from aeroforge.solvers.aero._asb import FlightCondition
from aeroforge.solvers.aero.avl import AvlAdapter
from aeroforge.solvers.registry import default_registry

R = math.radians
HAVE_AVL = AvlAdapter().detect().available
pytestmark = [pytest.mark.skipif(not HAVE_AVL, reason="AVL binary not built: run "
                                 "scripts/build_avl.sh"), pytest.mark.oracle]
FC = [FlightCondition(velocity=30.0, alpha=R(2.0))]
DZ = math.tan(R(3.0))
_REF = conventional().geometry.reference
REF = {"area": _REF.area, "span": _REF.span, "chord": _REF.chord,
       "moment_reference": list(_REF.moment_reference)}


def doc(*, wing=True, tail=True, fin=True, wing_af="n2412", tail_dz=0.0, taper=True):
    """tests/aero_canonical ``conventional`` with variations (same reference throughout)."""
    w = {}
    if wing:
        c0, c1, x1 = (1.6, 1.0, 0.3) if taper else (1.3, 1.3, 0.0)
        w["wing"] = {"role": "main_wing", "symmetric": True, "sections": [
            {"leading_edge": [0.0, 0.0, 0.0], "chord": c0, "airfoil": wing_af},
            {"leading_edge": [x1 / 2, 2.5, 2.5 * DZ], "chord": (c0 + c1) / 2,
             "airfoil": wing_af},
            {"leading_edge": [x1, 5.0, 5.0 * DZ], "chord": c1, "airfoil": wing_af}]}
    if tail:
        w["htail"] = {"role": "horizontal_tail" if wing else "main_wing", "symmetric": True,
                      "sections": [
                          {"leading_edge": [4.5, 0.0, 0.2 + tail_dz], "chord": 0.8,
                           "airfoil": "n0012"},
                          {"leading_edge": [4.6, 1.8, 0.2 + tail_dz], "chord": 0.6,
                           "airfoil": "n0012"}]}
    if fin:
        w["fin"] = {"role": "vertical_tail", "symmetric": False, "sections": [
            {"leading_edge": [4.4, 0.0, 0.2 + tail_dz], "chord": 1.0, "airfoil": "n0012"},
            {"leading_edge": [4.9, 0.0, 1.6 + tail_dz], "chord": 0.6, "airfoil": "n0012"}]}
    return load_aircraft({
        "schema_version": 1,
        "meta": {"name": "TEST-ONLY round-2 D5 fixture", "data_status": "test_fixture",
                 "vehicle_class": "fixed_wing"},
        "geometry": {"wings": w, "reference": REF},
        "airfoils": {"n2412": {"naca": "2412"}, "n0012": {"naca": "0012"}}})


def avl_cla(ac, core=(0.0, 1e-4)):
    """AVL CL_α, 16 × 48, Mach 0; core (0, 1e-4) = its lattice-independent limit (D3)."""
    o = execute(AvlAdapter(), ac, {"conditions": FC, "mach": 0.0, "derivatives": True,
                                   "strips": False, "hinge_moments": False,
                                   "convergence": False,
                                   "options": {"nchord": 16, "nspan": 48,
                                               **({"vortex_core": core} if core else {})}})
    return float(o["CL_alpha"][0])


def asb_run(ac, chord, span, derivatives=True):
    vlm = default_registry().get("asb.vlm")
    return execute(vlm, ac, {"conditions": FC, "derivatives": derivatives,
                             "derivative_vars": ["alpha"],
                             "options": {"chordwise_resolution": chord,
                                         "spanwise_resolution": span}})


def asb_cla(ac, level):
    """AeroSandbox VLM CL_α at the cross-validation level (4k × 4k per section panel)."""
    return float(asb_run(ac, 4 * level, 4 * level)["CL_alpha"][0])


def gap(ac, level=4):
    return asb_cla(ac, level) / avl_cla(ac) - 1.0


# ---------------------------------------------------------------------------------------------
# R2-6  attribution of the wing + tail CL_α difference
# ---------------------------------------------------------------------------------------------
@pytest.mark.slow
@pytest.mark.xfail(strict=True, raises=AssertionError,
                   reason="premise superseded: #20's final VLM (merged f9d9337) closes the "
                          "camber-driven gap; replaced by test_r8_*")
def test_wing_camber_accounts_for_at_least_half_of_the_cl_alpha_gap():
    # R2-6: replacing the wing's NACA 2412 by NACA 0012 (nothing else) changes the level-4
    # gap by ≥ 50 % of the original gap.
    g_camb, g_flat = gap(doc()), gap(doc(wing_af="n0012"))
    assert g_camb > 0.02
    assert g_camb - g_flat >= 0.5 * g_camb, (g_camb, g_flat)


@pytest.mark.slow
def test_uncambered_wing_tail_agrees_in_the_extrapolated_limit():
    # Supporting evidence (reported in §14.3, not a pre-registered criterion): with an
    # uncambered wing the AeroSandbox sequence L2/L4/L8 is monotone, and its Richardson limit
    # is within the 2 % cross-validation tolerance of AVL's core-free value.
    ac = doc(wing_af="n0012")
    f2, f4, f8 = (asb_cla(ac, k) for k in (2, 4, 8))
    d1, d2 = f2 - f4, f4 - f8
    assert d1 * d2 > 0
    p = math.log2(d1 / d2)
    lim = f8 - d2 / (2.0**p - 1.0)
    assert abs(lim / avl_cla(ac) - 1.0) <= 0.02, (f2, f4, f8, p, lim)


@pytest.mark.slow
@pytest.mark.parametrize("variant,kw", [("tail+3m", {"tail_dz": 3.0}), ("no_fin", {"fin": False})])
def test_tail_height_and_fin_do_not_explain_the_gap(variant, kw):
    # R2-6: tail-in-wake / fin effects: changing them alone moves the gap by < 50 % of it.
    g0, g1 = gap(doc()), gap(doc(**kw))
    assert abs(g1 - g0) < 0.5 * g0, (variant, g0, g1)


@pytest.mark.slow
@pytest.mark.xfail(strict=True, raises=AssertionError,
                   reason="premise superseded: #20's final VLM (merged f9d9337) closes the "
                          "camber-driven gap; replaced by test_r8_*")
def test_isolated_wing_already_carries_the_gap():
    # The wing alone (no tail) differs by more than the full configuration's 2 % tolerance
    # at level 4: the difference is not an interaction (downwash / wake) effect.
    assert gap(doc(tail=False, fin=False)) > 0.02



# ---------------------------------------------------------------------------------------------
# R8 (orchestrator ruling at the merge of main, 2026-12-11): with #20's final AeroSandbox VLM
# (merged f9d9337) the level-4 CL_α gaps measured on the merge were 1.14 % (cambered wing + tail:
# AVL 5.1312, ASB 5.1897), 1.10 % (NACA 0012 wing + tail: 5.1377, 5.1940) and 1.00 % (isolated
# cambered wing: 4.6326, 4.6791). Camber no longer drives the gap.
# ---------------------------------------------------------------------------------------------
_R8_CONFIGS = {"cambered_wing_tail": {}, "flat_wing_tail": {"wing_af": "n0012"},
               "isolated_cambered_wing": {"tail": False, "fin": False}}


@functools.cache
def _r8_gap(name: str) -> float:
    return gap(doc(**_R8_CONFIGS[name]))


@pytest.mark.slow
@pytest.mark.parametrize("name", list(_R8_CONFIGS))
def test_r8_cl_alpha_gap_after_20_merge_is_below_2_percent(name):
    g = _r8_gap(name)
    assert abs(g) < 0.02, (name, g)


@pytest.mark.slow
def test_r8_cl_alpha_gap_after_20_merge_camber_is_not_the_driver():
    g_camb, g_flat = _r8_gap("cambered_wing_tail"), _r8_gap("flat_wing_tail")
    assert abs(g_camb - g_flat) < 0.0025, (g_camb, g_flat)  # < 0.25 percentage points


_D12 = ("defect D12 (AeroSandbox VLM oracle, feat/adapters-aero domain): on a cambered "
        "(NACA 2412) wing the asb.vlm CL does not converge under chordwise refinement "
        "(0.292 at 4 to 0.339 at 32 chordwise panels, spanwise 4; uncambered: < 1 %) and "
        "becomes singular at fine lattices (CL 629-8844 at 26-32 per direction), with no "
        "warning; cambered-wing cross-validation verdicts against it are therefore not "
        "evidence either way. #62 round 2 (pre-registered 8bd1ddb, "
        "validation/reports/aero62r2-d12-variants.json): uniform spacing does not fix it "
        "(16 -> 32 still 1.44 %); the cause is not identified under the pre-registered rule "
        "(the collocation-slope variant's camber slope was faulty, see "
        "docs/modules/aero-adapters.md post-review note), so the default and this xfail stay")


@pytest.mark.slow
@pytest.mark.xfail(strict=True, raises=AssertionError, reason=_D12)
def test_asb_vlm_cambered_wing_converges_under_chordwise_refinement():
    # A converging oracle changes by ≤ 1 % between 16 and 32 chordwise panels (the
    # uncambered wing changes by < 0.1 % there).
    ac = doc(tail=False, fin=False, taper=False)
    cl = [float(asb_run(ac, c, 4, derivatives=False)["CL"][0]) for c in (4, 16, 32)]
    flat = doc(tail=False, fin=False, taper=False, wing_af="n0012")
    clf = [float(asb_run(flat, c, 4, derivatives=False)["CL"][0]) for c in (16, 32)]
    assert abs(clf[1] / clf[0] - 1.0) <= 0.01  # control: uncambered wing converges
    assert abs(cl[2] / cl[1] - 1.0) <= 0.01, cl


# ---------------------------------------------------------------------------------------------
# R2-2  RC1 across adapters (AVL reversal vs AeroSandbox chord-line flip, ee98a56)
# ---------------------------------------------------------------------------------------------
HAS_ASB_RC1 = hasattr(translate, "up_sign")  # feat/adapters-aero ee98a56


def _wing(secs, sym, role, af):
    return {"role": role, "symmetric": sym, "sections": [
        {"leading_edge": list(le), "chord": c, "airfoil": af} for le, c in secs]}


def _fin_doc(z_sign):
    return load_aircraft({
        "schema_version": 1,
        "meta": {"name": "TEST-ONLY round-2 RC1 fixture", "data_status": "test_fixture",
                 "vehicle_class": "fixed_wing"},
        "geometry": {"wings": {
            "m": _wing([((0, 0, 0), 1.0), ((0, 5, 0), 1.0)], True, "main_wing", "flat"),
            "v": _wing([((5, 0, 0), 1.0), ((5.3, 0, 1.5 * z_sign), 0.7)], False,
                       "vertical_tail", "af")},
            "reference": {"area": 10.0, "span": 10.0, "chord": 1.0,
                          "moment_reference": [0.25, 0.0, 0.0]}},
        "airfoils": {"af": {"naca": "2412"}, "flat": {"naca": "0012"}}})


@pytest.mark.xfail(condition=not HAS_ASB_RC1, strict=True, raises=AssertionError,
                   reason="M1 (merge order): this branch carries the AeroSandbox translation "
                          "from before feat/adapters-aero ee98a56, which analyses σ = −1 "
                          "surfaces upside down; passes once #20's RC1 fix is merged")
def test_avl_and_aerosandbox_agree_on_a_ventral_cambered_fin():
    # R2-2: the AVL/ASB ratio of CY on the ventral (σ = −1) fin equals that on the dorsal
    # mirror image to 1e-6 (each code is mirror-exact; measured with ee98a56: 4e-13).
    vlm = default_registry().get("asb.vlm")
    ratios = []
    for z in (+1, -1):
        ac = _fin_doc(z)
        a = execute(AvlAdapter(), ac, {"conditions": [FlightCondition(velocity=30.0)],
                                       "convergence": False, "strips": False,
                                       "hinge_moments": False,
                                       "options": {"nchord": 8, "nspan": 16}})
        b = execute(vlm, ac, {"conditions": [FlightCondition(velocity=30.0)],
                              "options": {"chordwise_resolution": 8,
                                          "spanwise_resolution": 8}})
        ratios.append(float(a["CY"][0]) / float(b["CY"][0]))
    assert abs(ratios[1] / ratios[0] - 1.0) <= 1e-6, ratios
