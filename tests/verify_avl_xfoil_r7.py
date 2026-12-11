"""Round-7 re-check of fix round 6 (``66ace77``): N1h near area, FP-J, L1, prefilter, nits.

Expectations and tolerances: validation/reports/avl-xfoil-verification.md §24.1, written and
pushed before these checks ran. Results: §24.2. The fresh fold and legitimate-shape fuzz
(``tests/r7_fuzz.py``, seed 20261213) and the prefilter comparison with ``2d09d08``
(``tests/r7_prefilter.py``) run as scripts; the cases pinned here come from them.

Ground truth ("AVL-broken"): §22.1's B1–B5 at 6 × 12, 12 × 24, 24 × 48 (``r6_harness``).
"""

from __future__ import annotations

import itertools
import math
import re
from pathlib import Path

import numpy as np
import pytest
import r6_harness as H

from aeroforge.model import load_aircraft
from aeroforge.solvers import execute
from aeroforge.solvers.aero import avl
from aeroforge.solvers.aero._asb import FlightCondition
from aeroforge.solvers.base import SolverError, SolverInputError

ROOT = Path(__file__).resolve().parents[1]
needs_avl = pytest.mark.skipif(not H.ADAPTER.detect().available,
                               reason="AVL binary not built (scripts/build_avl.sh)")


def _cond(**kw):
    return {"conditions": [FlightCondition(velocity=30.0, alpha=math.radians(5.0), beta=0.0)],
            **kw}


def _flags(g):
    return {f.code for f in g.flags}


def _near_area(secs):
    g = avl.aircraft_to_avl(H.model({"a": (secs, True)}), options={"allow_uncored_overlap": True})
    s = g.surfaces[0]
    pan = [avl._Panel(q) for q in avl._lattice_quads(s)][: len(s.sections) - 1]
    c = max(sec.chord for sec in s.sections)
    sh = avl._sheet_distance(pan, pan, c, same=True)
    return sh.d / c, sh.near_area / c**2


# ============================================================================ R7-1 fresh folds
# Fresh hairpins (r7_fuzz F1, seed 20261213) beyond 0.1 C that the old largest-separation rule
# does not flag and the near area does; AVL-broken (§24.2: F1-012 CL −6.11 / −1.10 / 0.290,
# F1-013 CD −0.332 / −0.039 / 0.0025 at 6 × 12 / 12 × 24 / 24 × 48).
_F1_012 = [((0.0, 0.0, 0.0), 1.699007), ((0.615166, 1.119094, 0.019454), 1.550916),
           ((1.643894, 2.990528, 0.051986), 1.303267), ((1.445257, 0.377156, 0.251835), 1.043818)]
_F1_013 = [((0.0, 0.0, 0.0), 0.40303), ((-0.139064, 5.235223, 0.153322), 0.30521),
           ((-0.051614, 2.748098, 0.139457), 0.165397)]
# Fresh hairpin missed by both rules (d 0.123 C, W 0.163 C²), AVL-broken only by B4/B5 (CL steps
# 1.7 % / 8.4 %); the lattice study warns, so the miss is not silent (§24.1 definition).
_F1_049 = [((0.0, 0.0, 0.0), 2.087833), ((0.470469, 2.784401, 0.451884), 1.132025),
           ((0.719921, 4.260742, 0.691481), 0.625237), ((0.815389, 1.400792, 0.72326), 0.422997)]


@pytest.mark.parametrize("secs", [_F1_012, _F1_013], ids=["F1-012", "F1-013"])
def test_fresh_hairpin_beyond_the_band_is_flagged_by_its_near_area(secs):
    d, w = _near_area(secs)
    assert d >= avl.NEAR_COINCIDENT_REL  # the old rule alone would not flag it
    assert w >= avl.FOLD_NEAR_AREA_REL
    g = avl.aircraft_to_avl(H.model({"a": (secs, True)}))
    assert avl.FLAG_NEAR_COINCIDENT in _flags(g)


@needs_avl
@pytest.mark.parametrize("secs", [_F1_012, _F1_013], ids=["F1-012", "F1-013"])
def test_fresh_hairpin_flagged_by_its_near_area_is_avl_broken(secs):
    tr = H.avl_truth(H.model({"a": (secs, True)}))
    assert tr.broken and not tr.na, (tr.cl, tr.cd)


@needs_avl
def test_fresh_hairpin_missed_by_both_rules_is_not_silent():
    secs = _F1_049
    d, w = _near_area(secs)
    assert d >= avl.NEAR_COINCIDENT_REL and w < avl.FOLD_NEAR_AREA_REL
    o = execute(H.ADAPTER, H.model({"a": (secs, True)}), _cond())
    assert "avl.lattice_unconverged" in {f.code for f in o.flags}


# Fresh two-surface joined wing (r7_fuzz L-017; H 0.59 c, stagger 2.15 c): no overlap flag (the
# two-surface rule is unchanged since round 5), AVL-broken at the default lattice (CD 0.193 at
# 12 × 24 against 0.012 / 0.019 at 6 × 12 / 24 × 48). Pre-existing and warned: §24.4 follow-up.
_L017 = {"w": ([((0.0, 0.0, 0.0), 0.976378), ((1.075256, 3.061753, 0.0), 0.585827)], True),
         "r": ([((3.230033, 0.0, 0.592233), 0.781102), ((1.075256, 3.061753, 0.0), 0.585827)],
               True, "horizontal_tail")}


@needs_avl
def test_fresh_joined_wing_miss_is_reported_unconverged_at_the_default_lattice():
    ac = H.model(_L017)
    assert avl.FLAG_NEAR_COINCIDENT not in _flags(avl.aircraft_to_avl(ac))
    o = execute(H.ADAPTER, ac, _cond())
    (f,) = [f for f in o.flags if f.code == "avl.lattice_unconverged"]
    assert "CD" in f.quantities and f.status == "unconverged"


# ============================================================================ R7-2 FP-J
_FRONT = [((0.0, 0.0, 0.0), 1.0), ((0.8, 3.5, 0.0), 0.6)]


def _joined(two, h):
    rear = [((0.8, 3.5, 0.0), 0.6), ((2.5, 0.0, h), 0.8)]
    if two:
        return H.model({"w": (_FRONT, True), "r": (rear[::-1], True, "horizontal_tail")})
    return H.model({"w": (_FRONT + rear[1:], True)})


@needs_avl
@pytest.mark.parametrize("two", [False, True], ids=["one_surface", "two_surfaces"])
def test_fp_j_flag_is_conservative_and_can_be_accepted(two):
    ac = _joined(two, 0.2)
    with pytest.raises(SolverInputError, match="allow_uncored_overlap"):
        execute(H.ADAPTER, ac, _cond())
    o = execute(H.ADAPTER, ac, _cond(options={"allow_uncored_overlap": True}))
    codes = {f.code for f in o.flags}
    assert {avl.FLAG_NEAR_COINCIDENT, avl.FLAG_UNCORED_OVERLAP} <= codes
    assert math.isfinite(float(o.values["CL"][0]))


def test_fp_j_is_documented():
    doc = (ROOT / "docs/modules/avl-xfoil.md").read_text("utf-8")
    assert re.search(r"Joined wings.*FP-J kept", doc)
    assert "allow_uncored_overlap" in doc


# ============================================================================ R7-3 L1
_CWING = [((0, 0, 0), 1.2), ((0.6, 3.5, 0.1), 0.6), ((0.7, 3.5, 0.9), 0.5), ((0.9, 2.5, 0.9), 0.4)]
_BOX = [((0, 0, 0), 1.0), ((0.4, 3, 0), 0.6), ((0.4, 3, 0.8), 0.6), ((1.6, 0, 0.8), 0.8)]


def _cs(kind, e0, e1, lo=-0.4):
    return {"kind": kind, "eta_start": e0, "eta_end": e1, "chord_fraction": 0.25,
            "deflection_min": lo, "deflection_max": 0.4}


def _flap_aileron_aircraft():
    """A plain two-section wing with a flap and an aileron (the control cuts make 6 AVL
    sections), a tail with an elevator and a fin with a rudder."""
    def sec(le, c):
        return {"leading_edge": le, "chord": c, "twist": 0.0, "airfoil": "af"}
    return load_aircraft({
        "schema_version": 1,
        "meta": {"name": "TEST-ONLY r7", "data_status": "test_fixture", "vehicle_class": "other"},
        "geometry": {"wings": {
            "w": {"role": "main_wing", "symmetric": True,
                  "sections": [sec([0, 0, 0], 1.0), sec([0, 5.0, 0], 0.6)],
                  "control_surfaces": {"flap": _cs("flap", 0.1, 0.5, lo=0.0),
                                       "ail": {**_cs("aileron", 0.6, 0.95),
                                               "mirror": "antisymmetric"}}},
            "ht": {"role": "horizontal_tail", "symmetric": True,
                   "sections": [sec([4.0, 0, 0.3], 0.5), sec([4.2, 1.2, 0.3], 0.35)],
                   "control_surfaces": {"elev": _cs("elevator", 0.0, 1.0)}},
            "fin": {"role": "vertical_tail", "symmetric": False,
                    "sections": [sec([4.0, 0, 0.35], 0.6), sec([4.3, 0, 1.3], 0.4)],
                    "control_surfaces": {"rud": _cs("rudder", 0.05, 0.9)}}},
            "reference": {"area": 8.0, "span": 10.0, "chord": 0.8,
                          "moment_reference": [0.2, 0, 0]}},
        "airfoils": {"af": {"naca": "2412"}}})


@needs_avl
@pytest.mark.parametrize("name, n", [("cwing", 28), ("box", 28), ("flap_aileron", 32)])
def test_l1_default_settings_raise_nspan_to_the_smallest_working_multiple_of_4(name, n):
    ac = (_flap_aileron_aircraft() if name == "flap_aileron"
          else H.model({"a": ({"cwing": _CWING, "box": _BOX}[name], True)}))
    o = execute(H.ADAPTER, ac, _cond())
    (f,) = [f for f in o.flags if f.code == avl.FLAG_LATTICE_ADJUSTED]
    assert f"raised to {n} " in f.message
    g = avl.aircraft_to_avl(ac)
    s = next(s for s in g.surfaces if len(s.sections) > 3)
    # brute force: n is the smallest multiple of 4 ≥ the default whose /4, /2, /1 all place
    ok = [m for m in range(s.nspan // 4, avl.AVL_LIMITS["NSMAX"] // 4)
          if all(avl._placeable(s, k * m) for k in (1, 2, 4))]
    assert 4 * ok[0] == n


@needs_avl
def test_l1_refusal_names_nspan_by_surface_and_its_suggestion_runs():
    ac = H.model({"a": (_BOX, True)})
    with pytest.raises(SolverInputError, match=r"nspan_by_surface'\] = \{'a': 13\}"):
        execute(H.ADAPTER, ac, _cond(convergence=False, options={"nspan": 12, "nchord": 6}))
    o = execute(H.ADAPTER, ac, _cond(convergence=False,
                                     options={"nspan": 12, "nchord": 6,
                                              "nspan_by_surface": {"a": 13}}))
    assert math.isfinite(float(o.values["CL"][0]))


@needs_avl
def test_l1_refusal_matches_avl_itself(monkeypatch):
    # with the pre-check bypassed AVL itself stops at the refused count and runs the suggested one
    ac = H.model({"a": (_BOX, True)})
    monkeypatch.setattr(avl, "_check_placeable", lambda geom, wids: None)
    with pytest.raises(SolverError, match="no total-force file"):
        execute(H.ADAPTER, ac, _cond(convergence=False, options={"nspan": 12, "nchord": 6}))
    o = execute(H.ADAPTER, ac, _cond(convergence=False, options={"nspan": 13, "nchord": 6}))
    assert math.isfinite(float(o.values["CL"][0]))


# ============================================================================ R7-5 prefilter
def _old_candidates(pas, pbs, c, same):
    """The pre-round-6 loop's prefilter conditions (``2d09d08`` ``_sheet_distance``), in its
    iteration order; the full comparison with that module is ``tests/r7_prefilter.py``."""
    cos_par = math.cos(math.radians(avl.PARALLEL_MAX_DEG))
    gap_max = avl.NEAR_COINCIDENT_REL * c / cos_par
    it = (itertools.combinations(range(len(pas)), 2) if same
          else itertools.product(range(len(pas)), range(len(pbs))))
    out = []
    for i, j in it:
        pa, pb = pas[i], pbs[j]
        if not (pa.ok and pb.ok) or abs(float(pa.n @ pb.n)) < cos_par:
            continue
        gap = np.maximum(0.0, np.maximum(pb.lo - pa.hi, pa.lo - pb.hi))
        if float(np.linalg.norm(gap)) >= gap_max:
            continue
        out.append((i, j))
    return out


@pytest.mark.parametrize("seed, n, same", [(1, 300, True), (2, 257, False), (3, 40, True)])
def test_prefilter_equals_the_pre_round_6_loop(seed, n, same):
    rng = np.random.default_rng(20261214 + seed)
    c = 1.0

    def quads(k):
        out = []
        for _ in range(k):
            a = np.array([rng.uniform(0, 3), rng.uniform(0, 6), rng.uniform(-0.2, 0.2)])
            t = math.radians(rng.choice([rng.uniform(-35, 35), 30 + 1e-9, 30 - 1e-9]))
            dx, dy = rng.uniform(0.05, 1.0), rng.choice([0.0, rng.uniform(0.02, 0.8)])
            d = a + np.array([0, dy * math.cos(t), dy * math.sin(t)])
            ex = np.array([dx, 0.0, 0.0])
            with np.errstate(invalid="ignore"):  # dy = 0: a degenerate panel (ok = False)
                out.append(avl._Panel(np.array([a, a + ex, d + ex, d], float)))
        return out

    pas = quads(n)
    pbs = pas if same else quads(n // 2 + 3)
    assert avl._candidate_pairs(pas, pbs, c, same) == _old_candidates(pas, pbs, c, same)


# ============================================================================ R7-6 nits
def test_msg_x_text_names_separate_components_and_the_core():
    ac = H.model({"a": ([((0, 0, 0), 1.0), ((4, 4, 0), 1.0)], True),
                  "b": ([((4, 0, 5e-4), 1.0), ((0, 4, 5e-4), 1.0)], True, "other")},
                 S=8, b=8, c=1)
    g = avl.aircraft_to_avl(ac)
    assert len({s.component for s in g.surfaces}) == 2
    (f,) = [x for x in g.flags if x.code == avl.FLAG_NEAR_COINCIDENT]
    assert "one AVL COMPONENT" not in f.message
    assert "separate AVL COMPONENTs" in f.message and "vortex core" in f.message


# ============================================================================ R7-4 merged gate
# origin/main (53f0205) has the airfoil-families M5 check: every ``json.dumps`` writer in
# python/aeroforge must be listed in its JSON_WRITERS. #34 carries three writers from #20 that are
# not listed, so the merged gate fails (§24.2 R7-4: 1 failed, 4579 passed). Main's list as of
# 53f0205 is copied here; when that test module is present (after merging main), its own list
# is used, so this XPASSes (strict) once the merge extends the inventory: remove the marker then.
_MAIN_JSON_WRITERS_53F0205 = {
    "python/aeroforge/dynamics.py",
    "python/aeroforge/graph/node.py",
    "python/aeroforge/model/canonical.py",
    "python/aeroforge/model/schema.py",
    "python/aeroforge/project/__main__.py",
    "python/aeroforge/project/store.py",
}


@pytest.mark.xfail(strict=True, raises=AssertionError,
                   reason="P34-M (merge-blocking, §24.4): solvers/aero/_asb.py, "
                          "solvers/aero/database.py and solvers/registry.py (from #20) write "
                          "JSON and are not in main's M5 JSON_WRITERS inventory")
def test_p34m_json_writers_are_in_mains_m5_inventory():
    try:
        import verify_airfoil_families_r3_contracts as m5
        known = set(m5.JSON_WRITERS)
    except ImportError:
        known = _MAIN_JSON_WRITERS_53F0205
    pkg = ROOT / "python" / "aeroforge"
    writers = {str(p.relative_to(ROOT)) for p in pkg.rglob("*.py")
               if re.search(r"json\.dumps?\(", p.read_text())}
    assert writers - known == set()
