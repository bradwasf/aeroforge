"""AVL regressions for round-5 defect N1g and nits Q9-c and MSG.

Implementer's tests (validation/reports/avl-xfoil-verification.md §21). The verifier's checks
are in tests/verify_avl_xfoil_r5_*.py. Every expectation is exact: an error naming the surface,
a structured flag, or the absence of one. No tolerance is involved.
"""

from __future__ import annotations

import math
import subprocess
import sys
import textwrap

import numpy as np
import pytest

from aeroforge.model import load_aircraft
from aeroforge.solvers import execute
from aeroforge.solvers.aero import avl, translate
from aeroforge.solvers.aero._asb import FlightCondition
from aeroforge.solvers.aero.avl import (
    FLAG_NEAR_COINCIDENT,
    FLAG_UNCORED_OVERLAP,
    AvlAdapter,
    aircraft_to_avl,
)
from aeroforge.solvers.base import SolverInputError

ADAPTER = AvlAdapter()
needs_avl = pytest.mark.skipif(not ADAPTER.detect().available,
                               reason="AVL binary not built (scripts/build_avl.sh)")


def _ac(secs, sym=True, extra=None, S=8.0, b=8.0, c=1.0):
    wing = {"role": "main_wing", "symmetric": sym,
            "sections": [{"leading_edge": [float(v) for v in le], "chord": float(ch),
                          "twist": 0.0, "airfoil": "af"} for le, ch in secs]}
    return load_aircraft({
        "schema_version": 1,
        "meta": {"name": "TEST-ONLY round-5 fixture", "data_status": "test_fixture",
                 "vehicle_class": "other"},
        "geometry": {"wings": {"a": wing, **(extra or {})},
                     "reference": {"area": S, "span": b, "chord": c,
                                   "moment_reference": [0.25, 0.0, 0.0]}},
        "airfoils": {"af": {"naca": "0012"}}})


def _line(ys, z=None, chord=1.0):
    return [((0.0, y, 0.0 if z is None else z[i]), chord) for i, y in enumerate(ys)]


def _overlap_flags(g):
    return [f.code for f in g.flags if f.code == FLAG_NEAR_COINCIDENT]


# ------------------------------------------------------------------ N1g: a surface over itself
@pytest.mark.parametrize("ys", [(0.0, 4.0, 2.0), (0.0, 2.0, 1.0), (0.0, 1.0, 4.0, 2.0)])
@pytest.mark.parametrize("sym", [True, False])
def test_coplanar_fold_is_rejected_naming_the_surface(ys, sym):
    # sections entered out of order: the fold lies exactly on the panel below it
    with pytest.raises(SolverInputError, match=r"surface 'a' lies on itself.*out of spanwise "
                                               r"order"):
        aircraft_to_avl(_ac(_line(ys), sym=sym))


def test_sections_in_order_are_not_a_fold():
    g = aircraft_to_avl(_ac(_line((0.0, 2.0, 4.0))))
    assert _overlap_flags(g) == [] and g.uncored_overlaps == []


@pytest.mark.parametrize("dz", [1e-4, 1e-2, 0.05, 0.09])
def test_near_fold_is_flagged_and_uncored(dz):
    # (0, 2, 1) with the fold dz above: a surface is one AVL COMPONENT (no vortex core)
    g = aircraft_to_avl(_ac(_line((0.0, 2.0, 1.0), z=(0.0, 0.0, dz))))
    assert _overlap_flags(g) == [FLAG_NEAR_COINCIDENT]
    assert "lies over itself" in g.flags[0].message
    (u,) = g.uncored_overlaps
    assert (u["a"], u["b"], u["coincide"], u["self"]) == ("a", "a", False, True)
    assert 0.0 < u["distance"] <= dz


def test_hairpin_fold_just_beyond_the_near_band_is_flagged_by_its_near_area():
    # Round 6 (N1h): the panel y = 2 → 1 (rising to z = 0.11) lies over the panel y = 0 → 2;
    # the two meet at their shared section y = 2 (a hairpin). The largest-separation d is
    # 0.109 c, but the sheets are closer than 0.1 c over 0.91 c² (the near area).
    # AVL (report §23.3, §22.1 truth): CL 0.102 / 0.169 / 0.169 at 6x12 / 12x24 / 24x48 (a
    # 40 % step), so it was a miss. Round 5 pinned it as 'not flagged'; that pin was wrong.
    g = aircraft_to_avl(_ac(_line((0.0, 2.0, 1.0), z=(0.0, 0.0, 0.11))))
    assert _overlap_flags(g) == [FLAG_NEAR_COINCIDENT]
    assert "lies over itself" in g.flags[0].message and "closer than 0.1 of the chord" in (
        g.flags[0].message)
    (u,) = g.uncored_overlaps
    assert u["self"] and u["distance"] > 0.1


def test_uniform_fold_at_exactly_the_near_band_is_not_flagged():
    # a flat extension exactly 0.1 c above the wing: the near area takes the largest-separation
    # decision when the gap is uniform (round-off must not decide all or nothing)
    secs = [((0, 0, 0), 1.0), ((0.3, 4, 0), 0.5), ((0.4, 4, 0.1), 0.4), ((0.5, 2.5, 0.1), 0.3)]
    g = aircraft_to_avl(_ac(secs))
    assert _overlap_flags(g) == [] and g.uncored_overlaps == []


@needs_avl
@pytest.mark.parametrize("allow", [False, True])
def test_near_fold_is_rejected_at_run_time_unless_accepted(allow):
    ac = _ac(_line((0.0, 2.0, 1.0), z=(0.0, 0.0, 0.01)))
    s = {"conditions": [FlightCondition(velocity=30.0, alpha=math.radians(5.0), beta=0.0)],
         "convergence": False, "options": {"allow_uncored_overlap": allow}}
    # The coefficient bounds run first (report §19): a fold whose AVL output is already
    # non-physical is reported as such, with the numbers; otherwise the un-cored check rejects
    # it, or flags it 'unverified' when accepted.
    if not allow:
        with pytest.raises(SolverInputError,
                           match=r"surface 'a' lies over itself|non-physical"):
            execute(ADAPTER, ac, s)
        return
    try:
        out = execute(ADAPTER, ac, s)
    except SolverInputError as e:
        assert "non-physical" in str(e)
        return
    assert FLAG_UNCORED_OVERLAP in {f.code for f in out.flags}


# ------------------------------------------------------------------ N1g false-positive checks
@pytest.mark.parametrize("h", [0.1, 0.15, 0.3, 1.0, 3.0])
@pytest.mark.parametrize("stagger", [0.0, 0.5])
def test_single_surface_box_wing_is_not_flagged(h, stagger):
    # bottom wing, vertical tip, top wing back to the root: top over bottom, h apart
    secs = [((0, 0, 0), 1.0), ((0, 4, 0), 1.0), ((stagger, 4, h), 1.0), ((stagger, 0, h), 1.0)]
    g = aircraft_to_avl(_ac(secs))
    assert _overlap_flags(g) == [] and g.uncored_overlaps == []


@pytest.mark.parametrize("h", [0.1, 0.2, 0.5, 1.0])
@pytest.mark.parametrize("ext", [0.5, 1.5])
def test_single_surface_c_wing_is_not_flagged(h, ext):
    # wing, tip fin, top extension inboard over the outer wing
    secs = [((0, 0, 0), 1.0), ((0.3, 4, 0), 0.5), ((0.4, 4, h), 0.4), ((0.5, 4 - ext, h), 0.3)]
    g = aircraft_to_avl(_ac(secs))
    assert _overlap_flags(g) == [] and g.uncored_overlaps == []


def test_tapered_c_wing_with_a_short_tip_fin_is_flagged_as_documented():
    # extension 0.15 m above the wing: 0.075 × the 2 m root chord (the scale of the rule, as
    # for separate surfaces). Flagged and un-cored; report §21 measures AVL there (regular).
    secs = [((0, 0, 0), 2.0), ((0.5, 4, 0), 0.5), ((0.6, 4, 0.15), 0.4), ((0.7, 3, 0.15), 0.3)]
    g = aircraft_to_avl(_ac(secs, S=10.0, c=1.25))
    assert _overlap_flags(g) == [FLAG_NEAR_COINCIDENT]
    assert [u["self"] for u in g.uncored_overlaps] == [True]


@pytest.mark.parametrize("secs", [
    pytest.param([((0, 0, 0), 1.0), ((0.1, 1, 0.3), 0.9), ((0.2, 4, 0.4), 0.6)], id="gull"),
    pytest.param([((0, 0, 0), 1.0), ((0.3, 4, 0), 0.5), ((0.5, 4.0, 0.8), 0.3)],
                 id="winglet_90"),
    pytest.param([((0, 0, 0), 1.0), ((0.3, 4, 0), 0.5), ((0.5, 4.4, 0.7), 0.3)],
                 id="winglet_60"),
    pytest.param([((0.05 * y, y, 0.02 * math.sin(3 * y)), 1.0 - 0.1 * y)
                  for y in np.linspace(0.0, 5.0, 61)], id="61_sections_kinked"),
])
def test_ordinary_single_surfaces_are_not_flagged(secs):
    g = aircraft_to_avl(_ac(secs))
    assert _overlap_flags(g) == [] and g.uncored_overlaps == []


def test_mirror_image_pairs_are_left_to_the_shared_rule():
    # a fin at the edge of the near-plane band (tip y = 0.05 c) is mirrored by the shared rule;
    # its image is 0.0999 c away but is not compared with it (Q9: one rule for every adapter)
    ac = load_aircraft({
        "schema_version": 1,
        "meta": {"name": "TEST-ONLY", "data_status": "test_fixture", "vehicle_class": "other"},
        "geometry": {"wings": {"fin": {"role": "vertical_tail", "symmetric": True, "sections": [
            {"leading_edge": [0.0, 0.0, 0.0], "chord": 1.0, "twist": 0.0, "airfoil": "af"},
            {"leading_edge": [0.3, 0.05, 1.5], "chord": 0.7, "twist": 0.0, "airfoil": "af"}]}},
            "reference": {"area": 1.0, "span": 1.0, "chord": 1.0,
                          "moment_reference": [0.25, 0.0, 0.0]}},
        "airfoils": {"af": {"naca": "0012"}}})
    g = aircraft_to_avl(ac)
    assert g.surfaces[0].duplicate is True
    assert _overlap_flags(g) == [] and g.uncored_overlaps == []


# ------------------------------------------------------------------ MSG: distance-dependent text
def _flap(dz):
    main = [((0, 0, 0), 1.0), ((0.1, 3, 0), 1.0)]
    flap = {"role": "other", "symmetric": True, "sections": [
        {"leading_edge": [0.95, 0.0, dz], "chord": 0.35, "twist": 0.0, "airfoil": "af"},
        {"leading_edge": [1.05, 3.0, dz], "chord": 0.35, "twist": 0.0, "airfoil": "af"}]}
    return _ac(main, extra={"flap": flap})


def test_cored_near_pair_message_describes_slow_convergence_not_nan():
    # slotted flap 0.02 c below the main wing: separate COMPONENTs, AVL's core applies
    (f,) = [x for x in aircraft_to_avl(_flap(-0.02)).flags if x.code == FLAG_NEAR_COINCIDENT]
    assert "separate AVL COMPONENTs" in f.message and "nspan" in f.message
    assert "NaN" not in f.message and "single-sheet" not in f.message


def _inner_plate(dz):
    # a plate lying inside the main wing's chord, dz below it: its root chord line lies on the
    # main wing, so junction_components makes the two one AVL COMPONENT
    main = [((0, 0, 0), 1.0), ((0.1, 3, 0), 1.0)]
    plate = {"role": "other", "symmetric": True, "sections": [
        {"leading_edge": [0.3, 0.0, dz], "chord": 0.35, "twist": 0.0, "airfoil": "af"},
        {"leading_edge": [0.4, 3.0, dz], "chord": 0.35, "twist": 0.0, "airfoil": "af"}]}
    return _ac(main, extra={"plate": plate})


def test_uncored_near_pair_message_keeps_the_singular_risk():
    # 1e-4 c, one COMPONENT: no core between the sheets. (Round 5 used the flap at 1e-4 c here;
    # that pair is two COMPONENTs, the case of round-6 nit MSG-X, tested below.)
    g = aircraft_to_avl(_inner_plate(-1e-4))
    comps = {s.name: s.component for s in g.surfaces}
    (f,) = [x for x in g.flags if x.code == FLAG_NEAR_COINCIDENT]
    assert comps["a"] == comps["plate"]
    assert "one AVL COMPONENT" in f.message and "NaN" in f.message


def test_uncored_pair_in_separate_components_does_not_claim_one_component():
    # round-6 nit MSG-X: the flap 1e-4 c below the wing runs past its trailing edge, so neither
    # root chord line lies on the other surface: two COMPONENTs, AVL's core applies
    g = aircraft_to_avl(_flap(-1e-4))
    comps = {s.name: s.component for s in g.surfaces}
    (f,) = [x for x in g.flags if x.code == FLAG_NEAR_COINCIDENT]
    assert comps["a"] != comps["flap"]
    assert "one AVL COMPONENT" not in f.message
    assert "separate AVL COMPONENTs" in f.message and "core" in f.message
    assert [u["a"] for u in g.uncored_overlaps] == ["a"]  # still in the un-cored band


# ------------------------------------------------------------------ Q9-c: coupling to #20
def test_edge_tolerance_is_a_literal_not_the_mirroring_constant():
    assert avl.EDGE_TOL_REL == 1e-6
    src = open(avl.__file__, encoding="utf-8").read()
    assert "EDGE_TOL_REL = 1e-6" in src and "EDGE_TOL_REL = IN_PLANE_TOL_REL" not in src


def test_shared_rule_constants_are_re_exported_on_access():
    for name in ("IN_PLANE_TOL_REL", "NEAR_PLANE_REL", "FLAG_IN_PLANE_MIRROR"):
        assert getattr(avl, name) is getattr(translate, name)


def test_avl_imports_when_pr20_renames_the_near_plane_constant():
    # #20's pending Q4 fix may rename or remove NEAR_PLANE_REL: avl must still import, and only
    # asking avl for the old name fails
    code = textwrap.dedent("""
        from aeroforge.solvers.aero import translate
        del translate.NEAR_PLANE_REL
        from aeroforge.solvers.aero import avl
        assert avl.mirroring is translate.mirroring
        try:
            avl.NEAR_PLANE_REL
        except AttributeError as e:
            assert "NEAR_PLANE_REL" in str(e)
            print("ok")
    """)
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                       check=False, timeout=120)
    assert r.returncode == 0 and r.stdout.strip() == "ok", r.stderr[-2000:]
