"""Round-5 re-check: exact overlap detection, the slotted-flap study and O4 (κ = 2).

Expectations R5-3, R5-4 and R5-5 in validation/reports/avl-xfoil-verification.md §20.1, written
before these checks ran. Criteria and severity rules as in §18.1.

* R5-3: ``_pair_separation`` and ``surface_overlaps`` (with its bounding-box prefilter) against
  an exact rational oracle written for this round (``r5_overlap_oracle``), on seeded random
  panels and configurations, plus deterministic boundary probes.
* N1g (medium, pre-existing, §20.4): one surface whose sections fold back over themselves (e.g.
  sections entered out of order) is not checked for overlap at all: ``surface_overlaps`` only
  compares *different* surfaces. AVL then returns CL 0.225 and CD −0.0017 against 0.400 and
  0.0066 for the same planform entered in order, with only the generic lattice flag. Strict
  xfails ``test_n1g_*``.
* R5-4: the §19.12 slotted-flap table, re-pinned; the non-convergence is spanwise and comes from
  AVL's vortex core between separate components (core off: converged).
* R5-5: the κ rows of §19.4 and the first-order error bound of x_np_struct.
"""

from __future__ import annotations

import math
import random
import re

import numpy as np
import pytest
import r5_overlap_oracle as O

from aeroforge.solvers import execute
from aeroforge.solvers.aero._asb import FlightCondition
from aeroforge.solvers.aero.avl import (
    FLAG_NEAR_COINCIDENT,
    FLAG_NP_ILL_CONDITIONED,
    PARALLEL_MAX_DEG,
    AvlAdapter,
    AvlSection,
    AvlSurface,
    _pair_separation,
    _Panel,
    aircraft_to_avl,
    surface_overlaps,
)
from aeroforge.solvers.base import SolverError, SolverInputError

R = math.radians
ADAPTER = AvlAdapter()
needs_avl = pytest.mark.skipif(not ADAPTER.detect().available,
                               reason="AVL binary not built: run scripts/build_avl.sh")


def _r4():
    import verify_avl_xfoil_r4_overlap as r4
    return r4


# ============================================================================ R5-3 fuzz
def _panel(le0, dih, span, sweep, c0, c1):
    le0 = np.array(le0, float)
    le1 = le0 + np.array([sweep, span * math.cos(dih), span * math.sin(dih)])
    return np.array([le0, le0 + np.array([c0, 0.0, 0.0]), le1 + np.array([c1, 0.0, 0.0]), le1])


_ANG = [0.0, 1e-12, 1e-9, 1e-6, 1e-4, 1e-2, 0.1, R(29.99), R(30.0), R(30.01), 0.6, 1.2]
_OFF = [0.0, 1e-15, 1e-12, 1e-9, 1e-6, 1e-4, 1e-3, 1e-2, 0.05, 0.0999, 0.1, 0.2]


def _random_pair(rng):
    """A panel and a second one: a perturbed copy (60 %), an exact edge or vertex contact
    (20 %), or independent (20 %). Chords along +x as AVL lays them out."""
    c0 = rng.choice([1.0, rng.uniform(0.05, 3)])
    c1 = rng.choice([c0, rng.uniform(1e-3, 3), 1e-9])
    dih = rng.choice([0.0, rng.uniform(-1.5, 1.5)])
    span = rng.choice([1.0, rng.uniform(1e-3, 5), 1e-6])
    sweep = rng.choice([0.0, rng.uniform(-1, 2)])
    le0 = (rng.uniform(-1, 1), rng.uniform(0, 3), rng.uniform(-1, 1))
    a = _panel(le0, dih, span, sweep, c0, c1)
    kind = rng.random()
    if kind < 0.6:
        n = np.cross(a[2] - a[0], a[3] - a[1])
        n /= np.linalg.norm(n)
        s = (a[3] - a[0]) / np.linalg.norm(a[3] - a[0])
        t = rng.choice([0.0, rng.uniform(-1, 1) * span, rng.choice([-1, 1]) * span
                        * rng.choice([1.0, 1 - 1e-7, 1 + 1e-7, 1 - 3e-6, 1 - 1e-3])])
        x = rng.choice([0.0, rng.uniform(-1, 1) * c0, rng.choice([-1, 1]) * c0
                        * rng.choice([1.0, 1 - 1e-7, 1 - 3e-6, 1 + 1e-9])])
        h = rng.choice(_OFF) * rng.choice([1, -1]) * max(c0, c1)
        b = _panel(np.array(le0) + t * s + np.array([x, 0, 0]) + h * n,
                   dih + rng.choice([1, -1]) * rng.choice(_ANG),
                   rng.choice([span, rng.uniform(1e-3, 5)]), rng.choice([sweep, rng.uniform(-1, 2)]),
                   rng.choice([c0, rng.uniform(0.05, 3)]), rng.choice([c1, rng.uniform(1e-3, 3)]))
    elif kind < 0.8:
        k = rng.randrange(4)
        if k == 0:  # spanwise abutment
            b = _panel(a[3], rng.choice([dih, dih + rng.uniform(-0.3, 0.3)]),
                       rng.uniform(1e-3, 3), rng.uniform(-1, 1), c1, rng.uniform(0.1, 2))
        elif k == 1:  # chordwise abutment (B's LE line is A's TE line)
            b = np.array([a[1], a[1] + [rng.uniform(0.1, 2), 0, 0],
                          a[2] + [rng.uniform(0.1, 2), 0, 0], a[2]])
        elif k == 2:  # shared corner only
            b = _panel(a[2], dih, rng.uniform(0.1, 2), rng.uniform(0, 1), rng.uniform(0.1, 2),
                       rng.uniform(0.1, 2))
        else:  # collinear partial edge contact (zero area)
            b = _panel(a[3] + [0.3 * c1, 0, 0], dih, rng.uniform(0.1, 2),
                       rng.uniform(-0.2, 0.2), c1, rng.uniform(0.1, 2))
        if rng.random() < 0.5:
            a, b = b, a
    else:
        b = _panel((rng.uniform(-1, 1), rng.uniform(0, 3), rng.uniform(-1, 1)),
                   rng.uniform(-1.5, 1.5), rng.uniform(1e-3, 5), rng.uniform(-1, 2),
                   rng.uniform(0.05, 3), rng.uniform(1e-3, 3))
    if rng.random() < 0.15:
        b = b[[3, 2, 1, 0]]  # reversed section order
    return a, b


def test_pair_separation_matches_the_exact_oracle():
    # R5-3: 3,000 seeded pairs here (60,000 in §20.2, 0 mismatches); ties (oracle verdict
    # changes within ±1e-9 of the inset) are excluded and counted
    rng = random.Random(20261210)
    n = ties = strict = 0
    for _ in range(3000):
        a, b = _random_pair(rng)
        pa, pb = _Panel(a), _Panel(b)
        if not (pa.ok and pb.ok):
            continue
        sep, _, s = _pair_separation(pa, pb)
        o = O.pair(a, b)
        n += 1
        if o.tie:
            ties += 1
            continue
        strict += o.strict
        assert s == o.strict, (a.tolist(), b.tolist(), s, o)
        if s:
            c = max(float(np.linalg.norm(q[1] - q[0])) for q in (a, b))
            assert abs(sep - o.sep) <= 1e-9 * max(c, 1.0), (sep, o.sep)
    assert n > 2500 and strict > 500 and ties <= 3, (n, strict, ties)


def _random_surface(rng, base=None):
    if base is not None and rng.random() < 0.8:
        off = np.array([rng.choice([0.0, rng.uniform(-0.5, 1.2)]),
                        rng.choice([0.0, rng.uniform(-1, 2)]),
                        rng.choice([0.0, 1e-13, 1e-9, 1e-5, 5e-4, 2e-3, 0.02, 0.05, 0.09, 0.0999,
                                    0.1, 0.115, 0.13, 0.3]) * rng.choice([1, -1])])
        rot = rng.choice([0.0, 0.0, 1e-6, 0.01, 0.2, 0.52, 0.53, 0.6])
        cy, sy = math.cos(rot), math.sin(rot)
        o = np.array(base[0][0])
        secs = []
        for le, c in base:
            p = np.array(le) - o
            p = np.array([p[0], cy * p[1] - sy * p[2], sy * p[1] + cy * p[2]]) + o + off
            secs.append((tuple(p), c * rng.choice([1.0, 1.0, rng.uniform(0.3, 1.5)])))
        if rng.random() < 0.3:
            secs = secs[:max(2, rng.randrange(2, len(secs) + 1))]
        return secs
    le = np.array([rng.uniform(-1, 1), rng.choice([0.0, rng.uniform(0, 2)]),
                   rng.uniform(-0.5, 0.5)])
    secs = [(tuple(le), rng.uniform(0.2, 2.0))]
    for _ in range(rng.choice([1, 1, 2, 3, 5])):
        dih = rng.choice([0.0, rng.uniform(-0.6, 1.6)])
        b = rng.uniform(0.05, 2.0)
        le = le + np.array([rng.uniform(-0.2, 0.8), b * math.cos(dih), b * math.sin(dih)])
        secs.append((tuple(le), rng.uniform(0.05, 2.0)))
    return secs


def _avl_surfaces(surfs, comps):
    return [(w, AvlSurface(w, [AvlSection(tuple(map(float, le)), float(c), 0.0, ("naca", "0012"))
                               for le, c in s], d, 8, 1.0, 12, 1.0, comps[w]))
            for w, s, d in surfs]


def test_surface_overlaps_matches_the_all_pairs_oracle():
    # R5-3: whole function (prefilter, parallel cut, classification) against the oracle on all
    # panel pairs; 200 seeded configurations here (3,000 in §20.2, 0 mismatches)
    rng = random.Random(7)
    raises = near = 0
    for _ in range(200):
        base = _random_surface(rng)
        surfs = [("s0", base, rng.random() < 0.6)]
        for j in range(1, rng.choice([2, 2, 3])):
            surfs.append((f"s{j}", _random_surface(rng, base), rng.random() < 0.6))
        surfs = [(w, s, d and all(le[1] >= 0 for le, _ in s)) for w, s, d in surfs]
        comps = {w: rng.choice([1, 2, 3]) for w, _, _ in surfs}
        o = O.overlaps(surfs, comps)
        if o.ties:
            continue
        try:
            got = {(g.a, g.b): (g.distance, g.uncored)
                   for g in surface_overlaps(_avl_surfaces(surfs, comps), [], [], comps)}
            raised = False
        except SolverInputError:
            got, raised = {}, True
        assert raised == o.raises, surfs
        raises += raised
        if not raised:
            assert set(got) == set(o.near), (surfs, got, o.near)
            for p, (d, unc) in got.items():
                assert unc == o.near[p][1] and abs(d - o.near[p][0]) <= 1e-9, (p, d, o.near[p])
            near += len(got)
    assert raises > 0 and near > 50, (raises, near)


def test_prefilter_skips_only_pairs_at_least_0p1c_apart():
    # §19.12's argument: a skipped pair (box distance ≥ 0.1 c / cos 30°) that strictly
    # overlaps has separation ≥ 0.1 c. Adversarial search around 0.1 c (measured smallest
    # 0.117 c over 1,079 such pairs in §20.2)
    rng = random.Random(5)
    cos30 = math.cos(R(PARALLEL_MAX_DEG))
    seen = 0
    for _ in range(3000):
        dih, th = rng.uniform(-1.5, 1.5), rng.uniform(-R(30), R(30))
        span, sw = rng.uniform(0.02, 3), rng.uniform(-1, 1)
        a = _panel((0, 0, 0), dih, span, sw, 1.0, 1.0)
        n = np.cross(a[2] - a[0], a[3] - a[1])
        n /= np.linalg.norm(n)
        le0 = (np.array([rng.uniform(-0.5, 0.5), *(rng.uniform(-0.5, 0.5) * span
                                                     * np.array([math.cos(dih), math.sin(dih)]))])
               + rng.uniform(0.08, 0.14) * n)
        c2 = rng.uniform(0.05, 2)
        b = _panel(le0, dih + th, rng.uniform(0.02, 3), sw, c2, c2)
        pa, pb = _Panel(a), _Panel(b)
        cm = max(1.0, c2)
        gap = np.maximum(0.0, np.maximum(pb.lo - pa.hi, pa.lo - pb.hi))
        if float(np.linalg.norm(gap)) < 0.1 * cm / cos30 or abs(pa.n @ pb.n) < cos30:
            continue
        o = O.pair(a, b, tie_check=False)
        if o.strict:
            seen += 1
            assert o.sep >= 0.1 * cm, (a.tolist(), b.tolist(), o.sep)
    assert seen > 50, seen


# ============================================================================ R5-3 probes
_A = np.array([[0, 0, 0], [1, 0, 0], [1, 2, 0], [0, 2, 0]], float)  # largest edge 2


def _rect(x0, y0, x1, y1, z=0.0):
    return np.array([[x0, y0, z], [x1, y0, z], [x1, y1, z], [x0, y1, z]], float)


_CONTACTS = {
    "spanwise_abutment": _rect(0, 2, 1, 4),
    "chordwise_abutment": _rect(1, 0, 2, 2),
    "corner_only": _rect(1, 2, 2, 3),
    "collinear_partial_edge": _rect(0.3, 2, 1.3, 3),
    "t_contact": np.array([[1, 0.5, 0], [2, 0.5, 0], [2, 1.5, 0], [1, 1.5, 0]], float),
}


@pytest.mark.parametrize("case", sorted(_CONTACTS))
def test_contacts_are_not_overlaps(case):
    b = _CONTACTS[case]
    assert bool(_pair_separation(_Panel(_A), _Panel(b))[2]) is False
    assert O.pair(_A, b).strict is False


# B overlaps the tip of A by w = k × (1e-6 × 2 m); both insets are 2e-6 m, so the strict common
# area exists only for w > 4e-6 m, i.e. k > 2 (the stated definition)
@pytest.mark.parametrize("k,found", [(1.0, False), (1.9, False), (2.1, True), (10.0, True),
                                     (1e3, True)])
def test_overlap_width_threshold_is_the_stated_inset(k, found):
    w = k * 2e-6
    b = _rect(0, 2 - w, 1, 4 - w)
    assert bool(_pair_separation(_Panel(_A), _Panel(b))[2]) is found
    assert O.pair(_A, b).strict is found


def _surf(name, secs, dup=False, comp=1):
    return (name, AvlSurface(name, [AvlSection(le, c, 0.0, ("naca", "0012")) for le, c in secs],
                             dup, 8, 1.0, 12, 1.0, comp))


def _rotated_rect(deg, y_pivot=1.0, width=2.0, chord=1.0):
    """Rectangle y 0…width, rotated about the x-parallel line (y_pivot, z 0) by ``deg``."""
    g = R(deg)

    def p(y):
        return (0.0, y_pivot + (y - y_pivot) * math.cos(g), (y - y_pivot) * math.sin(g))
    return [(p(0.0), chord), (p(width), chord)]


@pytest.mark.parametrize("deg,expect", [(0.0, "raise"), (1e-8, "uncored"), (1e-3, "uncored"),
                                        (1.0, "near"), (10.0, "none")])
def test_shallow_crossing_classification(deg, expect):
    # wide panels crossing along y = 1: B's projection reaches |y − 1| = cos θ, where B lies
    # cos θ · sin θ from A's plane, so d = sin θ cos θ exactly (the stated definition)
    s = [_surf("a", [((0.0, 0.0, 0.0), 1.0), ((0.0, 2.0, 0.0), 1.0)], comp=1),
         _surf("b", _rotated_rect(deg), comp=2)]
    if expect == "raise":
        with pytest.raises(SolverInputError, match="coincide"):
            surface_overlaps(s, [], [], {"a": 1, "b": 2})
        return
    got = surface_overlaps(s, [], [], {"a": 1, "b": 2})
    if expect == "none":
        assert got == []
        return
    (ov,) = got
    assert ov.distance == pytest.approx(math.sin(R(deg)) * math.cos(R(deg)), rel=1e-9)
    assert ov.uncored is (expect == "uncored")


@pytest.mark.parametrize("deg,flagged", [(29.99, True), (30.01, False)])
def test_near_parallel_cut_is_at_30_degrees(deg, flagged):
    # a sliver (0.01 wide) crossing a wing: d = 0.005 sin θ < 0.1 c at any angle, so only the
    # 30° parallel cut decides (§20.2 "near-parallel" meaning: a line contact, by design)
    g = R(deg)
    s = [_surf("a", [((0.0, 0.0, 0.0), 1.0), ((0.0, 2.0, 0.0), 1.0)], comp=1),
         _surf("b", [((0.0, 1.0 - 0.005 * math.cos(g), -0.005 * math.sin(g)), 1.0),
                     ((0.0, 1.0 + 0.005 * math.cos(g), 0.005 * math.sin(g)), 1.0)], comp=2)]
    got = surface_overlaps(s, [], [], {"a": 1, "b": 2})
    assert bool(got) is flagged


@pytest.mark.parametrize("tip_chord", [1e-9, 1e-12])
def test_nearly_degenerate_coplanar_copy_is_rejected(tip_chord):
    secs = [((0.0, 0.0, 0.0), 1.0), ((0.2, 2.0, 0.0), tip_chord)]
    with pytest.raises(SolverInputError, match="coincide"):
        surface_overlaps([_surf("a", secs), _surf("b", secs, comp=2)], [], [])


def test_micron_sliver_on_a_wing_is_below_the_stated_resolution():
    # a 1e-6 m wide surface lying on a wing is inset away (1e-6 × its 1 m chord on each side):
    # by definition not an overlap; observation, not a defect (contrived)
    s = [_surf("a", [((0.0, 0.0, 0.0), 1.0), ((0.0, 2.0, 0.0), 1.0)]),
         _surf("b", [((0.0, 1.0, 0.0), 1.0), ((0.0, 1.0 + 1e-6, 0.0), 1.0)], comp=2)]
    assert surface_overlaps(s, [], [], {"a": 1, "b": 2}) == []


# ============================================================================ N1g
_N1G = ("N1g (medium, pre-existing): surface_overlaps compares only different surfaces; a "
        "surface whose sections fold back over themselves (sections entered out of order) is "
        "not checked: AVL gives CL 0.225, CD -0.0017 against 0.400 / 0.0066 for the same "
        "planform in order, flagged only by the generic lattice study")


def _folded(ys):
    """Mirrored rectangular wing, chord 1, sections at the given y (in list order)."""
    r4 = _r4()
    return r4._ac({"a": r4._wing([r4._sec((0, y, 0), 1.0) for y in ys])})


@pytest.mark.xfail(strict=True, raises=AssertionError, reason=_N1G)
@pytest.mark.parametrize("ys", [(0.0, 4.0, 2.0), (0.0, 2.0, 1.0)])
def test_n1g_folded_surface_is_detected_in_the_translation(ys):
    # (0, 4, 2): root, tip, mid entered out of order; (0, 2, 1): folds back onto the outer half
    ac = _folded(ys)
    try:
        g = aircraft_to_avl(ac)
    except SolverInputError:
        return
    assert FLAG_NEAR_COINCIDENT in {f.code for f in g.flags}, [f.code for f in g.flags]


@needs_avl
@pytest.mark.xfail(strict=True, raises=AssertionError, reason=_N1G)
@pytest.mark.parametrize("convergence", [True, False])
def test_n1g_out_of_order_sections_raise_or_are_regular(convergence):
    r4 = _r4()
    ref = r4._coeffs(r4._run(_folded((0.0, 2.0, 4.0)), alpha=5.0, beta=0.0))
    r = r4._attempt(_folded((0.0, 4.0, 2.0)), alpha=5.0, beta=0.0,
                    convergence=convergence)
    if isinstance(r, SolverError):
        return
    ok, m = r4._regular(r, ref)
    assert ok, (m, ref)


# ============================================================================ R5-4 slotted flap
_CS = {"fl": {"kind": "flap", "chord_fraction": 0.5, "eta_start": 0.0, "eta_end": 1.0,
              "deflection_min": 0.0, "deflection_max": 0.5}}


def _flap_model(kind, ctrl=True):
    r4 = _r4()
    main = r4._wing([r4._sec((0, 0, 0), 1.0), r4._sec((0.1, 3, 0), 1.0)])
    if kind == "main":
        return r4._ac({"main": main})
    x0 = 0.95 if kind == "lap" else 1.03  # 0.05 c lap, or 0.03 c behind the main TE
    flap = r4._wing([r4._sec((x0, 0, -0.02), 0.35), r4._sec((x0 + 0.1, 3, -0.02), 0.35)],
                    role="other", cs=_CS if ctrl else None)
    return r4._ac({"main": main, "flap": flap})


_FKEYS = ("CL", "Cm", "CL_alpha", "Cm_alpha", "CL_delta_flap", "Cm_delta_flap")


def _flap_run(kind, options=None, convergence=False):
    return _r4()._run(_flap_model(kind), alpha=5.0, beta=0.0, convergence=convergence,
                      options=options)


def test_slotted_flap_0p05c_lap_repinned_as_warned_not_rejected():
    # re-pin of verify_avl_xfoil_r4_overlap.py::test_legitimate_configurations_are_not_flagged
    # [slotted_flap_0.05c_overlap]: exact detection warns (0.02 m over the 0.3 m² lap); the
    # configuration is legitimate, so a warning and no raise
    r4 = _r4()
    g = aircraft_to_avl(r4._ac(r4._LEGIT["slotted_flap_0.05c_overlap"]))
    assert [f.code for f in g.flags] == [FLAG_NEAR_COINCIDENT]
    assert all(not u for u in g.uncored_overlaps)


def test_slotted_flap_without_lap_is_not_an_overlap():
    assert [f.code for f in aircraft_to_avl(_flap_model("aft")).flags] == []


# §19.12's table (default cosine spacing; "uniform doubling" = both counts doubled), reproduced
# to the printed digits in §20.2
_TABLE = {(3, 6): (0.35605, -0.07740, 4.0549, -0.8765, 0.9953, -0.8633),
          (6, 12): (0.33680, -0.05706, 3.8360, -0.6461, 1.1847, -0.9067),
          (12, 24): (0.32797, -0.04364, 3.7362, -0.4944, 1.3843, -0.8938),
          (24, 48): (0.32658, -0.03735, 3.7192, -0.4234, 1.5783, -0.8898)}


@needs_avl
@pytest.mark.slow
@pytest.mark.parametrize("lat", sorted(_TABLE))
def test_slotted_flap_table_reproduces(lat):
    o = _flap_run("lap", {"nchord": lat[0], "nspan": lat[1]})
    # half a unit of the last printed decimal: CL and Cm 5 decimals, the rest 4
    for k, want, dec in zip(_FKEYS, _TABLE[lat], (5, 5, 4, 4, 4, 4), strict=True):
        got = float(o.values[k][0])
        assert abs(got - want) <= 0.5 * 10.0 ** -dec, (lat, k, got, want)


def test_48x96_exceeds_the_avl_array_limit():
    with pytest.raises(SolverInputError, match="18432 vortices"):
        ADAPTER.translate(_flap_model("lap"), {
            "conditions": [FlightCondition(velocity=30.0, alpha=R(5.0))],
            "options": {"nchord": 48, "nspan": 96}})


@needs_avl
@pytest.mark.parametrize("kind", ["lap", "aft"])
def test_slotted_flap_non_convergence_is_flagged_with_default_settings(kind):
    # the unlapped flag question (§20.2 R5-4): both carry avl.lattice_unconverged naming Cm,
    # Cm_alpha, x_np and CL_delta_flap, so the lattice study detects it; only the lapped case
    # carries the overlap warning
    o = _flap_run(kind, convergence=True)
    fl = {f.code: f for f in o.flags}
    q = set(fl["avl.lattice_unconverged"].quantities)
    assert {"Cm", "Cm_alpha", "x_np_struct", "CL_delta_flap"} <= q, q
    assert (FLAG_NEAR_COINCIDENT in fl) is (kind == "lap")


@needs_avl
def test_slotted_flap_converges_with_the_vortex_core_off():
    # cause (§20.2): AVL's vortex core between separate components scales with the strip
    # width, so the default answer drifts toward the core-free one as nspan grows (Cm −0.0436,
    # −0.0374, −0.0349, −0.0341 at 24, 48, 96, 192 strips). Core off: Cm within 1 % at 24 and
    # 48 strips, and equal to that limit within 2 %.
    a = _flap_run("lap", {"nchord": 12, "nspan": 24, "vortex_core": (0.0, 0.0)})
    b = _flap_run("lap", {"nchord": 12, "nspan": 48, "vortex_core": (0.0, 0.0)})
    d = _flap_run("lap", {"nchord": 12, "nspan": 24})
    cm_a, cm_b, cm_d = (float(o.values["Cm"][0]) for o in (a, b, d))
    assert abs(cm_a / cm_b - 1) <= 0.01, (cm_a, cm_b)
    assert abs(cm_b / -0.034107 - 1) <= 0.02, cm_b  # 12 × 192 strips with the default core
    assert abs(cm_d / cm_b - 1) > 0.25, (cm_d, cm_b)  # the default 12 × 24 is 30 % off


# ============================================================================ R5-5 O4
def _fin(dih):
    import verify_avl_xfoil_r4_parse_identity as p4
    return p4._fin(1.0, dih)


def _np(dih, beta, options=None):
    s = {"conditions": [FlightCondition(velocity=30.0, alpha=R(2.0), beta=R(beta))],
         "derivatives": True, "convergence": False}
    if options:
        s["options"] = options
    o = execute(ADAPTER, _fin(dih), s)
    return o, {k: float(o.values[k][0]) for k in
               ("CL_alpha", "CL", "CD_alpha", "CD", "Cm_alpha", "x_np_struct", "x_np_avl_struct")}


@needs_avl
@pytest.mark.parametrize("dih,beta,kappa,xs,xa", [(89.0, 2.0, 5.58, 2.04, 0.795),
                                                  (85.0, 10.0, 5.64, 2.042, 0.791)])
def test_o4_rows_reproduce(dih, beta, kappa, xs, xa):
    o, v = _np(dih, beta)
    (fl,) = [f for f in o.flags if f.code == FLAG_NP_ILL_CONDITIONED]
    k = float(re.search(r"condition number up to (\S+) >", fl.message).group(1))
    assert abs(k / kappa - 1) <= 0.01 and abs(v["x_np_struct"] / xs - 1) <= 0.01
    assert abs(v["x_np_avl_struct"] / xa - 1) <= 0.01


@needs_avl
@pytest.mark.parametrize("dih,beta", [(89.0, 2.0), (89.9, 2.0)])
def test_o4_first_order_bound_holds_over_a_lattice_step(dih, beta):
    # |Δ(x_np − x_ref)| ≤ (ε_m + Σ ε_i |t_i| / |CN_α|) |x_np − x_ref| with ε measured over the
    # same 6×12 → 12×24 step (§20.2: 0.0210 ≤ 0.0220 m at 89°; 0.669 ≤ 1.06 m at 89.9°)
    a = R(2.0)
    _, v0 = _np(dih, beta, {"nchord": 6, "nspan": 12})
    _, v1 = _np(dih, beta, {"nchord": 12, "nspan": 24})

    def terms(v):
        return (v["CL_alpha"] * math.cos(a), -v["CL"] * math.sin(a), v["CD_alpha"] * math.sin(a),
                v["CD"] * math.cos(a))
    t0, t1 = terms(v0), terms(v1)
    cn = sum(t1)
    eps_m = abs(v0["Cm_alpha"] / v1["Cm_alpha"] - 1)
    bound = (eps_m + sum(abs(x - y) for x, y in zip(t0, t1, strict=True)) / abs(cn)) \
        * abs(v1["x_np_struct"] - 0.25)
    assert abs(v0["x_np_struct"] - v1["x_np_struct"]) <= bound
