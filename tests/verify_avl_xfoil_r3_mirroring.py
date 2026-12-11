"""Round-3 re-check: the N1a in-plane rule and the N1b near-plane flag of the AVL writer.

Expectations R3-1 and R3-4 in validation/reports/avl-xfoil-verification.md §16.1, written before
these checks ran.

The AeroSandbox rule (``translate.mirroring``, feat/adapters-aero ``ee98a56``) is not on this
branch (merge hazard M1: it arrives with #20). Its decisions on the cases below were measured
by executing that function from the ``ee98a56`` tree (§16.2 R3-1), and are pinned in
``ASB_EE98A56``. Once #20 is merged, ``test_rule_matches_the_live_aerosandbox_rule`` compares
the two functions directly.
"""

from __future__ import annotations

import math
from types import SimpleNamespace

import pytest
from _post18_markers import REJECTED_BY_18_IN_MODEL

from aeroforge.solvers import execute
from aeroforge.solvers.aero import avl
from aeroforge.solvers.aero._asb import FlightCondition
from aeroforge.solvers.aero.avl import AvlAdapter, aircraft_to_avl
from aeroforge.solvers.base import SolverInputError

D = math.radians
ADAPTER = AvlAdapter()
HAVE_AVL = ADAPTER.detect().available
needs_avl = pytest.mark.skipif(not HAVE_AVL, reason="AVL binary not built: run "
                               "scripts/build_avl.sh")
CMAX = 1.3  # largest chord of the rule fixtures [m]


def _s(y, c=1.0, x=0.0, z=0.0):
    return SimpleNamespace(leading_edge=(x, y, z), chord=c)


def _dih(deg):
    g = D(deg)
    return [_s(0.0, CMAX), _s(math.cos(g), 0.8, 0.1, math.sin(g))]


# Duck-typed wings: both rules read only ``symmetric``, ``sections[].leading_edge`` and
# ``sections[].chord``. Negative y cannot be entered through the canonical model (it requires
# y_LE >= 0 on mirrored surfaces), so the y < 0 branches are exercised this way.
T = 1e-6 * CMAX
RULE_CASES = {
    "all_y0": [_s(0.0, CMAX), _s(0.0, 0.7, 0.3, 1.5)],
    "exactly_1e-6_c": [_s(T, CMAX), _s(T, 0.7, 0.3, 1.5)],
    "just_above_1e-6_c": [_s(1.000001 * T, CMAX), _s(1.000001 * T, 0.7, 0.3, 1.5)],
    "minus_1e-6_c": [_s(-T, CMAX), _s(-T, 0.7, 0.3, 1.5)],
    "minus_1.1e-6_c": [_s(-1.1 * T, CMAX), _s(0.0, 0.7, 0.3, 1.5)],
    "dihedral_5": _dih(5.0),
    "dihedral_45": _dih(45.0),
    "dihedral_89.9": _dih(89.9),
    "dihedral_90": _dih(90.0),
    "two_roots_in_plane_then_tip": [_s(0.0, CMAX), _s(0.0, 1.0, 0.1, 0.5),
                                    _s(1.0, 0.7, 0.3, 1.0)],
    "root_0.5e-6_c_tip_out": [_s(0.5 * T, CMAX), _s(1.0, 0.7, 0.3, 0.2)],
    "taper_tip_0.9e-6_cmax": [_s(0.0, CMAX), _s(0.9 * T, 0.5, 0.3, 1.5)],
    "near_0.0499_c": [_s(0.0, CMAX), _s(0.0499 * CMAX, 0.7, 0.3, 1.5)],
    "near_0.05_c": [_s(0.0, CMAX), _s(0.05 * CMAX, 0.7, 0.3, 1.5)],
    "three_sections_in_plane": [_s(0.0, CMAX), _s(0.0, 1.0, 0.1, 0.3), _s(0.0, 0.9, 0.2, 0.6)],
}
# (mirrored | "SolverInputError", in-plane flag raised) of translate.mirroring at ee98a56,
# measured by executing it (§16.2 R3-1). The negative-y entries follow from its source
# (np.any(y < -tol) → SolverInputError; |y| ≤ tol → in the plane).
ASB_EE98A56 = {
    "all_y0": (False, True), "exactly_1e-6_c": (False, True),
    "just_above_1e-6_c": (True, False), "minus_1e-6_c": (False, True),
    "minus_1.1e-6_c": ("SolverInputError", False), "dihedral_5": (True, False),
    "dihedral_45": (True, False), "dihedral_89.9": (True, False), "dihedral_90": (False, True),
    "two_roots_in_plane_then_tip": ("SolverInputError", False),
    "root_0.5e-6_c_tip_out": (True, False), "taper_tip_0.9e-6_cmax": (False, True),
    "near_0.0499_c": (True, False), "near_0.05_c": (True, False),
    "three_sections_in_plane": (False, True),
}


def _decide(fn, secs):
    w, f = [], []
    try:
        r = fn("w", SimpleNamespace(symmetric=True, sections=secs), w, f)
    except SolverInputError:
        return ("SolverInputError", False), w, f
    return (bool(r), any(x.code == avl.FLAG_IN_PLANE_MIRROR for x in f)), w, f


_Q9_WHY = "superseded by Q9 alignment with #20 66e3572; verifier to re-pin to the current #20 rule"
# the rule cases compare the old pin with the decision → AssertionError
_Q9 = pytest.mark.xfail(strict=True, raises=AssertionError, reason=_Q9_WHY)
# the shared rule rejects the fixture in the translation → SolverInputError
_Q9_REJ = pytest.mark.xfail(strict=True, raises=SolverInputError, reason=_Q9_WHY)
_Q9_RULE = {"just_above_1e-6_c", "dihedral_89.9", "near_0.0499_c"}


def test_constants_are_the_aerosandbox_ones():
    # R3-1: ee98a56 translate.py: IN_PLANE_TOL_REL = 1e-6, NEAR_PLANE_REL = 0.05,
    # FLAG_IN_PLANE_MIRROR = "translate.symmetric_ignored_in_plane".
    assert avl.IN_PLANE_TOL_REL == 1e-6 and avl.NEAR_PLANE_REL == 0.05
    assert avl.FLAG_IN_PLANE_MIRROR == "translate.symmetric_ignored_in_plane"


@pytest.mark.parametrize("case", [pytest.param(c, marks=_Q9) if c in _Q9_RULE else c
                                  for c in RULE_CASES])
def test_rule_matches_the_aerosandbox_rule(case):
    got, _, _ = _decide(avl.mirroring, RULE_CASES[case])
    assert got == ASB_EE98A56[case], (case, got)


def test_rule_matches_the_live_aerosandbox_rule():
    # Becomes active once #20's translate.py (with ``mirroring``) is merged.
    from aeroforge.solvers.aero import translate
    if not hasattr(translate, "mirroring"):
        pytest.skip("translate.mirroring not on this branch (M1: arrives with #20)")
    for case, secs in RULE_CASES.items():
        assert _decide(avl.mirroring, secs)[0] == _decide(translate.mirroring, secs)[0], case


def test_unmirrored_input_is_left_alone():
    assert avl.mirroring("w", SimpleNamespace(symmetric=False, sections=RULE_CASES["all_y0"]),
                         [], []) is False


# ------------------------------------------------------------------ end-to-end (real AVL)
def _fin(y_tip, sym, *, cant_deg=None, span=1.5):
    from aeroforge.model import load_aircraft
    tip = ((0.3, y_tip, 1.5) if cant_deg is None else
           (0.3, span * math.sin(D(cant_deg)), span * math.cos(D(cant_deg))))
    secs = [{"leading_edge": [0.0, 0.0, 0.0], "chord": 1.0, "twist": 0.0, "airfoil": "n0012"},
            {"leading_edge": [float(v) for v in tip], "chord": 0.7, "twist": 0.0,
             "airfoil": "n0012"}]
    return load_aircraft({
        "schema_version": 1,
        "meta": {"name": "TEST-ONLY round-3 fin", "data_status": "test_fixture",
                 "vehicle_class": "other"},
        "geometry": {"wings": {"fin": {"role": "vertical_tail", "symmetric": sym,
                                       "sections": secs}},
                     "reference": {"area": 1.0, "span": 1.0, "chord": 1.0,
                                   "moment_reference": [0.25, 0.0, 0.0]}},
        "airfoils": {"n0012": {"naca": "0012"}}})


def _run(ac, convergence):
    s = {"conditions": [FlightCondition(velocity=30.0, alpha=D(2.0), beta=D(2.0))],
         "derivatives": True, "convergence": convergence}
    return execute(ADAPTER, ac, s)


KEYS = ("CL", "CD", "CY", "Cl", "Cm", "Cn", "CY_beta", "Cn_beta", "Cl_beta")


@needs_avl
@pytest.mark.parametrize("convergence", [False, True])
@pytest.mark.parametrize("y_tip", [pytest.param(0.0, marks=REJECTED_BY_18_IN_MODEL), 1e-9, 1e-6])
def test_in_plane_fin_equals_the_unmirrored_fin(y_tip, convergence):
    # R3-1 (and the 1e-9 c trigger of round-2 D8b, now inside N1a's band): same result as the
    # fin entered symmetric: false, to 1e-12 relative, plus the in-plane flag.
    a, b = _run(_fin(y_tip, True), convergence), _run(_fin(y_tip, False), convergence)
    for k in KEYS:
        x, y = float(a.values[k][0]), float(b.values[k][0])
        assert math.isfinite(x) and abs(x - y) <= 1e-12 * max(abs(y), 1e-12), (k, x, y)
    assert avl.FLAG_IN_PLANE_MIRROR in {f.code for f in a.flags}


# ------------------------------------------------------------------ N1b near-plane band
@pytest.mark.parametrize("convergence", [False, True])
@pytest.mark.parametrize("frac,flagged", [pytest.param(0.0499, True, marks=_Q9_REJ), (0.05, False),
                                          (0.0501, False)])
def test_near_plane_flag_threshold(frac, flagged, convergence):
    # R3-4: strict < 0.05 × largest chord (1.0 here); the section y is written as entered.
    ac = _fin(frac * 1.0, True)
    g = aircraft_to_avl(ac, None, {"nchord": 8, "nspan": 16})
    assert (avl.FLAG_NEAR_PLANE_MIRROR in {f.code for f in g.flags}) is flagged
    assert g.surfaces[0].duplicate is True
    assert [s.le[1] for s in g.surfaces[0].sections] == pytest.approx([0.0, frac], abs=0)
    if HAVE_AVL:
        out = _run(ac, convergence)
        assert (avl.FLAG_NEAR_PLANE_MIRROR in {f.code for f in out.flags}) is flagged
        near = [f for f in out.flags if f.code == avl.FLAG_NEAR_PLANE_MIRROR]
        assert all(f.status == "warning" and "fin" in f.message for f in near)


@_Q9_REJ
def test_nearly_vertical_mirrored_fin_pair_is_in_the_band():
    # R3-4 as pre-registered: a mirrored fin pair canted 2° from vertical with span = chord
    # (tip y = sin 2° = 0.035 c) is in the band and flagged. Control: span 1.5 c puts the tip at
    # 0.052 c, outside the band.
    for span, flagged in ((1.0, True), (1.5, False)):
        g = aircraft_to_avl(_fin(0.0, True, cant_deg=2.0, span=span), None,
                            {"nchord": 8, "nspan": 16})
        assert (avl.FLAG_NEAR_PLANE_MIRROR in {f.code for f in g.flags}) is flagged, span
