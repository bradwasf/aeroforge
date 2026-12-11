"""AVL regressions for round-6 defects N1h, FP-J (decision), L1 and the overlap-check cost.

Implementer's tests (validation/reports/avl-xfoil-verification.md §23). The verifier's checks
are in tests/verify_avl_xfoil_r6.py. Geometry expectations are exact (a flag, an error naming
the surface, or the absence of one); the AVL numbers quoted in comments are the §23 ground
truth (verifier §22.1 rule: α 5°, 6x12 / 12x24 / 24x48) and are not re-run here.
"""

from __future__ import annotations

import math
import random

import numpy as np
import pytest
import r6_harness as H
import verify_avl_xfoil_r6 as V

from aeroforge.solvers import execute
from aeroforge.solvers.aero import avl
from aeroforge.solvers.aero._asb import FlightCondition
from aeroforge.solvers.base import SolverInputError

needs_avl = pytest.mark.skipif(not H.ADAPTER.detect().available,
                               reason="AVL binary not built (scripts/build_avl.sh)")


def _near(g):
    return [f for f in g.flags if f.code == avl.FLAG_NEAR_COINCIDENT]


def _hairpin(c_r, lam, yfr, f, sw=0.0):
    """Calibration hairpin (§23.1, family CH): a 4 m half wing (sections at y 0, 1.5, 4; sweep
    ``sw``, dihedral 0.15 m) and a section appended at y = ``yfr`` × 4, ``f`` × the local chord
    above the trace, chord 0.9 × local: it folds back over the outer panel."""
    b = 4.0

    def at(y):
        return (sw * y / b, y, 0.15 * y / b), c_r * (1 - (1 - lam) * y / b)

    base = [at(y) for y in (0.0, 1.5, b)]
    (x, y, z), c = at(yfr * b)
    return [*base, ((x, y, z + f * c), 0.9 * c)]


# ------------------------------------------------------------------ N1h: the near-area rule
@pytest.mark.parametrize("case, d_rel", [
    # (c_r, λ, y/b, f): AVL-broken, largest separation ≥ 0.1 c, missed before round 6
    pytest.param((1.0, 1.0, 0.25, 0.15), 0.125, id="CD_-0.001_at_24x48"),
    pytest.param((1.0, 1.0, 0.6, 0.15), 0.149, id="CD_-0.013_at_12x24"),
    pytest.param((1.6, 0.4, 0.6, 0.25), 0.158, id="smallest_broken_W_0.287"),
    pytest.param((1.0, 1.0, 0.25, 0.4), 0.332, id="CL_step_8pct"),
])
def test_hairpin_beyond_the_near_band_is_flagged_by_its_near_area(case, d_rel):
    g = avl.aircraft_to_avl(H.model({"a": (_hairpin(*case), True)}))
    (f,) = _near(g)
    assert "lies over itself" in f.message
    assert "where the sheets meet they are closer than 0.1 of the chord" in f.message
    (u,) = g.uncored_overlaps
    assert u["self"] and abs(u["distance"] / case[0] - d_rel) < 5e-4


def test_hairpin_within_the_near_band_keeps_the_largest_separation_text():
    g = avl.aircraft_to_avl(H.model({"a": (_hairpin(1.0, 1.0, 0.25, 0.08), True)}))
    (f,) = _near(g)
    assert "where the sheets meet" not in f.message


def test_converged_calibration_hairpin_is_a_documented_false_positive():
    # §23.3: AVL converges (CL steps ≤ 2 %, CD > 0), d 0.388 c, W 0.404 c² ≥ 0.23 c²: one of
    # the 11 calibration false positives the near-area rule accepts to catch every broken one
    g = avl.aircraft_to_avl(H.model({"a": (_hairpin(1.6, 1.0, 0.6, 0.4), True)}))
    assert len(_near(g)) == 1


@pytest.mark.parametrize("k", [109, 357])
def test_open_wedge_folds_missed_by_the_pre_registered_exemption_are_flagged(k):
    # §23.3: the pre-registered rule exempted sheets meeting at ≥ 3.75° with W < 0.23 c²; these
    # two folds of the verifier's set (AVL: CL step 44 %, CD step 97 %; CD ≤ 0) were missed by
    # it and are caught by the largest-separation rule, which round 6 keeps
    g = avl.aircraft_to_avl(H.model({"a": (V._folds(400)[k], True)}))
    assert len(_near(g)) == 1


# ------------------------------------------------------------------ FP-J: the decision
def _joined(H_, st, two):
    tip, rr = (2.0, 4.0, 0.3 * H_), (2.0 + st, 0.0, H_)
    if two:
        return {"f": ([((0, 0, 0), 1.0), (tip, 0.5)], True),
                "r": ([(rr, 0.8), (tip, 0.5)], True, "other")}
    return {"a": ([((0, 0, 0), 1.0), (tip, 0.5), (rr, 0.8)], True)}


@pytest.mark.parametrize("two", [False, True])
def test_joined_wing_within_the_near_band_stays_flagged_conservatively(two):
    # FP-J kept (§23.3): AVL converges on this joined wing (H 0.1 / stagger 2: CL 0.517 / 0.501
    # / 0.495 one surface), but no rule separating converged joined wings from broken folds
    # survived the verifier's sets, so it stays flagged and un-cored
    g = avl.aircraft_to_avl(H.model(_joined(0.1, 2.0, two)))
    assert len(_near(g)) == 1 and len(g.uncored_overlaps) == 1


def test_near_area_is_not_applied_between_two_surfaces_of_one_component():
    # two-surface joined wing, d 0.196 c, near area 0.303 c² between the surfaces; AVL converges.
    # The area term applies to a surface over itself only (§23.3)
    g = avl.aircraft_to_avl(H.model(_joined(1.0, 1.0, True)))
    comps = {s.name: s.component for s in g.surfaces}
    assert len(set(comps.values())) == 1
    assert _near(g) == [] and g.uncored_overlaps == []


# ------------------------------------------------------------------ cost: the prefilter
def _reference_pairs(pas, pbs, c, same):
    """The former per-pair loop's conditions, one pair at a time."""
    cos_par = math.cos(math.radians(avl.PARALLEL_MAX_DEG))
    gap_max = avl.NEAR_COINCIDENT_REL * c / cos_par
    out = []
    for i, pa in enumerate(pas):
        for j, pb in enumerate(pbs):
            if same and j <= i:
                continue
            if not (pa.ok and pb.ok) or abs(float(pa.n @ pb.n)) < cos_par:
                continue
            gap = np.maximum(0.0, np.maximum(pb.lo - pa.hi, pa.lo - pb.hi))
            if float(np.linalg.norm(gap)) < gap_max:
                out.append((i, j))
    return out


def _random_panels(rng, n):
    out = []
    for _ in range(n):
        o = np.array([rng.uniform(-1, 1), rng.uniform(0, 3), rng.uniform(-0.3, 0.3)])
        a = np.array([rng.uniform(0.05, 1.0), rng.uniform(-0.2, 0.2), rng.uniform(-0.3, 0.3)])
        b = np.array([rng.uniform(-0.2, 0.2), rng.uniform(0.05, 1.0), rng.uniform(-0.3, 0.3)])
        k = rng.random()
        q = [o, o + a, o + a + b * (1 if k > 0.1 else 0.0), o + b]  # some degenerate
        out.append(avl._Panel(np.array(q)))
    return out


@pytest.mark.parametrize("seed", range(4))
def test_vectorised_prefilter_equals_the_per_pair_conditions(seed):
    rng = random.Random(seed)
    pas, pbs = _random_panels(rng, 300), _random_panels(rng, 280)  # > 256: two row blocks
    c = rng.uniform(0.3, 2.0)
    assert avl._candidate_pairs(pas, pbs, c, False) == _reference_pairs(pas, pbs, c, False)
    assert avl._candidate_pairs(pas, pas, c, True) == _reference_pairs(pas, pas, c, True)


def test_prefilter_handles_empty_inputs():
    assert avl._candidate_pairs([], _random_panels(random.Random(0), 3), 1.0, False) == []


# ------------------------------------------------------------------ L1: the lattice
_CRANKED6 = V._CRANKED6


def test_study_nspan_is_the_smallest_multiple_of_four_whose_levels_place_every_section():
    g = avl.aircraft_to_avl(H.model({"a": (_CRANKED6, True)}))
    (srf,) = g.surfaces
    adj = avl._study_nspan(g, ["a"])
    n = adj["a"]
    assert n is not None and n % 4 == 0 and n > srf.nspan
    assert all(avl._placeable(srf, k * n // 4) for k in (1, 2, 4))
    m = n // 4 - 1
    assert not all(avl._placeable(srf, k * m) for k in (1, 2, 4))


def test_wing_whose_levels_place_needs_no_adjustment():
    g = avl.aircraft_to_avl(H.model({"a": ([((0, 0, 0), 1.0), ((0.2, 4, 0), 0.6)], True)}))
    assert avl._study_nspan(g, ["a"]) == {}


@needs_avl
def test_unplaceable_requested_lattice_is_refused_before_avl_runs_naming_the_setting():
    ac = H.model({"a": (_CRANKED6, True)})
    s = {"conditions": [FlightCondition(velocity=30.0, alpha=math.radians(5.0), beta=0.0)],
         "convergence": False, "options": {"nspan": 3}}
    with pytest.raises(SolverInputError, match=r"surface 'a'.*nspan 3 strips per half, 6 "
                                               r"sections.*Insufficient number of spanwise "
                                               r"vortices.*nspan_by_surface'\] = \{'a': \d+\}"):
        execute(H.ADAPTER, ac, s)


@needs_avl
@pytest.mark.parametrize("name", ["cranked6", "c_wing", "box_wing"])
def test_l1_shapes_run_with_default_settings_on_an_adjusted_lattice(name):
    secs = {"cranked6": _CRANKED6,
            "c_wing": [((0, 0, 0), 1.0), ((0.3, 4, 0), 0.5), ((0.4, 4, 0.5), 0.4),
                       ((0.5, 3.0, 0.5), 0.3)],
            "box_wing": [((0, 0, 0), 1.0), ((0, 4, 0), 1.0), ((0.5, 4, 1.0), 1.0),
                         ((0.5, 0, 1.0), 1.0)]}[name]
    ac = H.model({"a": (secs, True)})
    s = {"conditions": [FlightCondition(velocity=30.0, alpha=math.radians(5.0), beta=0.0)]}
    o = execute(H.ADAPTER, ac, s)
    assert math.isfinite(float(o.values["CL"][0]))
    assert avl.FLAG_LATTICE_ADJUSTED in {f.code for f in o.flags}
