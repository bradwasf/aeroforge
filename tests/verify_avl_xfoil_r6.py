"""Round-6 re-check of fix round 5 (``2d09d08``): N1g, the C-wing scale, Q9-c, MSG, #18 prep.

Expectations and tolerances: validation/reports/avl-xfoil-verification.md §22.1, written before
these checks ran. Results: §22.2. Defects found in this round are strict xfails with a minimal
reproducer (§22.4).

The overlap decisions are compared with the round-5 exact oracle (``r5_overlap_oracle``, rational
arithmetic, all panel pairs, no prefilter), through ``r6_harness``. The AVL ground truth
("AVL-broken") is §22.1's: B1 an error, B2 CL ≤ 0, B3 CD ≤ 0 at any of 6 × 12, 12 × 24, 24 × 48;
B4 |ΔCL| > 2 % (last step) or 5 % (first step) of the finest CL; B5 |ΔCD| > 10 % (last step).
"""

from __future__ import annotations

import ast
import itertools
import math
import re
from pathlib import Path

import numpy as np
import pydantic
import pytest
import r6_harness as H
from _post18_markers import MODEL_REJECTS_EXACT_Y0

from aeroforge.model import load_aircraft
from aeroforge.solvers import execute
from aeroforge.solvers.aero import avl, translate
from aeroforge.solvers.aero._asb import FlightCondition
from aeroforge.solvers.base import SolverError, SolverInputError

ROOT = Path(__file__).resolve().parents[1]
needs_avl = pytest.mark.skipif(not H.ADAPTER.detect().available,
                               reason="AVL binary not built (scripts/build_avl.sh)")


def _translate(secs_by_wing):
    """('raise' | 'near' | 'none', d or None) for the adapter's translation."""
    try:
        g = avl.aircraft_to_avl(H.model(secs_by_wing))
    except SolverInputError as e:
        assert "lies on itself" in str(e) or "coincide" in str(e), str(e)
        return "raise", None
    near = [f for f in g.flags if f.code == avl.FLAG_NEAR_COINCIDENT]
    d = [u["distance"] for u in g.uncored_overlaps]
    return ("near" if near else "none"), (d[0] if d else None)


# ============================================================================ R6-1 fuzz (subset)
# The generator of §22.1 R6-1 (seed 20261211). The full run (300 orderings, 400 folds, both
# mirrored and not) had 0 mismatches; this subset is re-run in every gate.
def _base(rng):
    k = int(rng.integers(3, 8))
    b = rng.uniform(2, 6)
    while True:
        ys = np.concatenate([[0.0], np.sort(rng.uniform(0, b, k - 2)), [b]])
        if np.min(np.diff(ys)) > 0.04 * b:
            break
    cr, lam = rng.uniform(0.5, 2.5), rng.uniform(0.2, 1.0)
    sw, dh = math.radians(rng.uniform(-10, 40)), math.radians(rng.uniform(-5, 15))
    return [((float(y * math.tan(sw)), float(y), float(y * math.tan(dh))),
             float(cr * (1 - (1 - lam) * y / b))) for y in ys], b


def _orderings(n=24, seed=20261211):
    rng = np.random.default_rng(seed)
    out = []
    for _ in range(n):
        secs, _b = _base(rng)
        perm = rng.permutation(len(secs))
        if np.all(perm == np.arange(len(secs))):
            perm = perm[::-1]
        out.append([secs[j] for j in perm])
    return out


def _folds(n=24, seed=20261212):
    rng = np.random.default_rng(seed)
    out = []
    for _ in range(n):
        secs, b = _base(rng)
        (xt, yt, zt), ct = secs[-1]
        hairpin = rng.random() < 0.5
        f = float(math.exp(rng.uniform(math.log(0.005), math.log(0.5))))
        sgn = 1.0 if rng.random() < 0.5 else -1.0
        yf = b * (1 - rng.uniform(0.1, 0.9))
        ysb = [s[0][1] for s in secs]
        j = max(0, int(np.searchsorted(ysb, yf)) - 1)
        t = (yf - ysb[j]) / (ysb[j + 1] - ysb[j])
        cy = secs[j][1] * (1 - t) + secs[j + 1][1] * t
        xy = secs[j][0][0] * (1 - t) + secs[j + 1][0][0] * t
        zy = secs[j][0][2] * (1 - t) + secs[j + 1][0][2] * t
        cf = float(cy * rng.uniform(0.6, 1.0))
        xf = float(xy + rng.uniform(-0.1, 0.1) * cy)
        if hairpin:
            fold = [((xf, float(yf), float(zy + sgn * f * cf)), cf)]
        else:
            h = f * ct
            fold = [((float(xt + 0.05 * ct), float(yt), float(zt + sgn * h)),
                     float(ct * rng.uniform(0.7, 1.0))),
                    ((xf, float(yf), float(zy + sgn * h)), cf)]
        out.append(secs + fold)
    return out


@pytest.mark.parametrize("k", range(24))
def test_out_of_order_sections_raise_and_monotone_ones_do_not(k):
    secs = _orderings()[k]
    ys = np.diff([s[0][1] for s in secs])
    mono = bool(np.all(ys > 0) or np.all(ys < 0))
    for mirrored in (True, False):
        dec, _ = _translate({"a": (secs, mirrored)})
        assert dec == ("none" if mono else "raise"), (secs, mirrored)


@pytest.mark.parametrize("k", range(24))
def test_fold_decision_equals_the_exact_oracle(k):
    secs = _folds()[k]
    pairs = H.self_pairs(secs)
    c = max(ch for _, ch in secs)
    d = min((p.sep for p in pairs), default=None)
    want = ("none" if d is None else "raise" if d <= 1e-13 * c
            else "near" if d < 0.1 * c else "none")
    for mirrored in (True, False):
        dec, dd = _translate({"a": (secs, mirrored)})
        assert dec == want, (secs, mirrored, d)
        if dec == "near":
            assert abs(dd - d) <= 1e-9 * c  # §20.1: separation equal to 1e-9 c


# ============================================================================ R6-1 (d) degenerate
@pytest.mark.parametrize("secs", [
    pytest.param([((0, 0, 0), 1.0)], id="one_section"),
    pytest.param([((0, 0, 0), 1.0), ((0.5, 0, 0), 1.0)], id="two_sections_same_yz"),
    pytest.param([((0, 0, 0), 1.0), ((0, 2, 0), 1.0), ((0.3, 2, 0), 0.8), ((0.3, 4, 0), 0.6)],
                 id="chord_step_at_same_yz"),
    pytest.param([((0, 0, 0), 1.0), ((0.5, 4, 0), 0.0), ((0.3, 2, 0.05), 0.5)],
                 id="zero_chord_tip_folded"),
])
@pytest.mark.parametrize("mirrored", [True, False])
def test_degenerate_surfaces_are_rejected_by_the_model(secs, mirrored):
    with pytest.raises(pydantic.ValidationError):
        H.model({"a": (secs, mirrored)})


@pytest.mark.parametrize("mirrored", [True, False])
def test_sliver_panel_at_a_chord_step_is_not_a_fold(mirrored):
    secs = [((0, 0, 0), 1.0), ((0, 2, 0), 1.0), ((0.3, 2 + 1e-9, 0), 0.6), ((0.4, 4, 0), 0.5)]
    assert _translate({"a": (secs, mirrored)}) == ("none", None)


def test_fold_narrower_than_the_inset_is_below_the_stated_resolution():
    # observation (as O5): a fold 1e-6 m wide on a 2 m panel is inside the 1e-6 × edge insets
    secs = [((0, 0, 0), 1.0), ((0, 2, 0), 1.0), ((0, 2 - 1e-6, 0.0), 1.0)]
    assert _translate({"a": (secs, True)}) == ("none", None)
    assert H.self_pairs(secs) == []
    secs[-1] = ((0, 2 - 1e-4, 0.0), 1.0)
    assert _translate({"a": (secs, True)})[0] == "raise"


# ============================================================================ R6-1 legitimate shapes
def _legit():
    T, R = math.tan, math.radians
    c = {}
    for h, st, lam in itertools.product((0.15, 0.3, 1.0), (0.0, 1.0), (1.0, 0.5)):
        c[f"box1_h{h}_s{st}_l{lam}"] = {"a": ([((0, 0, 0), 1.0), ((0.3, 4, 0), lam),
                                               ((0.3 + st * 0.2, 4, h), lam), ((st, 0, h), 1.0)],
                                              True)}
    for h in (0.15, 1.0):
        c[f"box3_h{h}"] = {"lo": ([((0, 0, 0), 1.0), ((0.3, 4, 0), 0.6)], True),
                           "up": ([((0.5, 0, h), 1.0), ((0.8, 4, h), 0.6)], True, "other"),
                           "tip": ([((0.3, 4, 0), 0.6), ((0.8, 4, h), 0.6)], True, "other")}
    for h, e in itertools.product((0.3, 1.0), (0.5, 1.0)):
        c[f"cwing_h{h}_e{e}"] = {"a": ([((0, 0, 0), 1.5), ((0.6, 4, 0), 0.6), ((0.7, 4, h), 0.5),
                                        ((0.9, 4 - e, h), 0.4)], True)}
    for s in (1, -1):
        c[f"gull{s}"] = {"a": ([((0, 0, 0), 1.0), ((0.1, 1, s * 0.3), 0.9),
                                ((0.2, 4, s * 0.45), 0.6)], True)}
    for s, ang in itertools.product((1, -1), (60, 90)):
        dy = 0.7 / T(R(ang)) if ang != 90 else 0.0
        c[f"winglet_{s}_{ang}"] = {"a": ([((0, 0, 0), 1.0), ((0.3, 4, 0), 0.5),
                                          ((0.55, 4 + dy, s * 0.7), 0.3)], True)}
    for n in (30, 120):
        ys = np.linspace(0, 6, n)
        c[f"kinked_{n}"] = {"a": ([((0.1 * y + 0.03 * math.sin(5 * y), float(y),
                                     0.05 * y + 0.02 * math.sin(4 * y)), 1.2 - 0.12 * y)
                                   for y in ys], True)}
    c["canard_wing_fin"] = {"w": ([((0, 0, 0), 1.0), ((0.4, 4, 0.1), 0.6)], True),
                            "c": ([((-3, 0, 0.2), 0.4), ((-2.9, 1.2, 0.2), 0.3)], True, "other"),
                            "fin": ([((3.5, 0, 0), 0.8), ((3.9, 0, 1.0), 0.5)], False,
                                    "vertical_tail")}
    c["t_tail"] = {"w": ([((0, 0, 0), 1.0), ((0.4, 4, 0.1), 0.6)], True),
                   "ht": ([((4.0, 0, 1.0), 0.6), ((4.2, 1.2, 1.0), 0.4)], True, "horizontal_tail"),
                   "fin": ([((3.8, 0, 0), 0.8), ((4.0, 0, 1.0), 0.6)], False, "vertical_tail")}
    c["twin_fin"] = {"w": ([((0, 0, 0), 1.0), ((0.4, 4, 0.1), 0.6)], True),
                     "ht": ([((4.0, 0, 0.2), 0.6), ((4.1, 1.5, 0.2), 0.5)], True,
                            "horizontal_tail"),
                     "fin": ([((3.9, 1.0, 0.2), 0.7), ((4.1, 1.0, 1.0), 0.5)], True,
                             "vertical_tail")}
    for g, st in itertools.product((0.3, 1.0), (0.0, 0.5)):
        c[f"biplane_g{g}_s{st}"] = {"lo": ([((0, 0, 0), 1.0), ((0.1, 4, 0), 1.0)], True),
                                    "up": ([((-st, 0, g), 1.0), ((0.1 - st, 4, g), 1.0)], True,
                                           "other")}
    c["tandem"] = {"f": ([((0, 0, 0), 1.0), ((0.2, 4, 0), 0.8)], True),
                   "r": ([((3, 0, 0.3), 1.0), ((3.2, 4, 0.3), 0.8)], True, "other")}
    for hl in (0.3, 0.6):
        c[f"tip_loop_{hl}"] = {"a": ([((0, 0, 0), 1.0), ((0.3, 4, 0), 0.5),
                                      ((0.4, 4.2, hl / 2), 0.4), ((0.5, 4.0, hl), 0.35),
                                      ((0.55, 3.6, hl), 0.3)], True)}
    for hh in (1.0,):
        tip, rr = (2.0, 4.0, 0.3 * hh), (4.0, 0.0, hh)
        c[f"joined1_H{hh}"] = {"a": ([((0, 0, 0), 1.0), (tip, 0.5), (rr, 0.8)], True)}
        c[f"joined2_H{hh}"] = {"f": ([((0, 0, 0), 1.0), (tip, 0.5)], True),
                               "r": ([(rr, 0.8), (tip, 0.5)], True, "other")}
    return c


_LEGIT = _legit()


@pytest.mark.parametrize("name", sorted(_LEGIT))
def test_legitimate_shapes_are_not_flagged(name):
    g = avl.aircraft_to_avl(H.model(_LEGIT[name]))
    assert [f.code for f in g.flags if f.code == avl.FLAG_NEAR_COINCIDENT] == []
    assert g.uncored_overlaps == []


# ============================================================================ R6-4 Q9-c
def test_no_bare_name_use_of_the_lazily_re_exported_constants():
    # a global lookup inside avl.py does not go through the module __getattr__: it would be a
    # NameError at run time, not at import
    tree = ast.parse((ROOT / "python/aeroforge/solvers/aero/avl.py").read_text("utf-8"))
    names = {"IN_PLANE_TOL_REL", "NEAR_PLANE_REL", "FLAG_IN_PLANE_MIRROR"}
    used = [(n.id, n.lineno) for n in ast.walk(tree) if isinstance(n, ast.Name) and n.id in names]
    assert used == []
    edge = [n.value for n in tree.body if isinstance(n, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id == "EDGE_TOL_REL" for t in n.targets)]
    assert len(edge) == 1 and isinstance(edge[0], ast.Constant) and edge[0].value == 1e-6


def test_from_import_of_a_re_exported_constant_works():
    from aeroforge.solvers.aero.avl import NEAR_PLANE_REL as n

    assert n is translate.NEAR_PLANE_REL


# ============================================================================ R6-5 MSG
def _x_planform(dz):
    """Two near-parallel surfaces crossing in planform (one swept back, one forward), dz apart:
    neither's root or tip chord line lies over the other."""
    return H.model({"a": ([((0, 0, 0), 1.0), ((4, 4, 0), 1.0)], True),
                    "b": ([((4, 0, dz), 1.0), ((0, 4, dz), 1.0)], True, "other")},
                   S=8, b=8, c=1)


def test_cored_text_only_for_separate_components():
    g = avl.aircraft_to_avl(_x_planform(0.02))
    comps = {s.name: s.component for s in g.surfaces}
    (f,) = [x for x in g.flags if x.code == avl.FLAG_NEAR_COINCIDENT]
    assert comps["a"] != comps["b"] and "separate AVL COMPONENTs" in f.message


def test_self_text_only_for_a_surface_over_itself():
    secs = [((0, 0, 0), 1.0), ((0, 2, 0), 1.0), ((0, 1, 0.05), 1.0)]
    g = avl.aircraft_to_avl(H.model({"a": (secs, True)}))
    (f,) = [x for x in g.flags if x.code == avl.FLAG_NEAR_COINCIDENT]
    assert "lies over itself" in f.message and "separate surfaces" not in f.message
    g = avl.aircraft_to_avl(_x_planform(0.02))
    assert all("lies over itself" not in x.message for x in g.flags)


@pytest.mark.xfail(strict=True, raises=AssertionError, reason=(
    "MSG-X (nit, contrived): two surfaces closer than 1e-3 c whose root/tip chord lines do not "
    "lie over each other are written as separate AVL COMPONENTs (junction_components), but the "
    "un-cored text says 'They are one AVL COMPONENT, so AVL applies no vortex core'; AVL "
    "applies its core between them (aic.f:101-104)"))
@pytest.mark.parametrize("dz", [1e-4, 5e-4])
def test_uncored_text_claims_one_component_only_when_it_is_one(dz):
    g = avl.aircraft_to_avl(_x_planform(dz))
    comps = {s.name: s.component for s in g.surfaces}
    (f,) = [x for x in g.flags if x.code == avl.FLAG_NEAR_COINCIDENT]
    if "one AVL COMPONENT" in f.message:
        assert comps["a"] == comps["b"], (comps, f.message[:200])


# ============================================================================ R6-7 #18 prep
def test_post18_condition_equals_the_model_decision():
    # Holds before and after the #18 merge: the marker's condition is exactly "this tree's model
    # rejects an explicitly symmetric fin with every section at y = 0, naming the plane".
    sec = {"chord": 1.0, "twist": 0.0, "airfoil": "af"}
    try:
        load_aircraft({
            "schema_version": 1,
            "meta": {"name": "TEST-ONLY r6", "data_status": "test_fixture",
                     "vehicle_class": "other"},
            "geometry": {"wings": {"fin": {"role": "vertical_tail", "symmetric": True,
                                           "sections": [{**sec, "leading_edge": [0, 0, 0]},
                                                        {**sec, "leading_edge": [0.4, 0, 1.2],
                                                         "chord": 0.6}]}},
                         "reference": {"area": 1.0, "span": 1.0, "chord": 1.0,
                                       "moment_reference": [0.25, 0.0, 0.0]}},
            "airfoils": {"af": {"naca": "0012"}}})
        rejects = False
    except pydantic.ValidationError as e:
        rejects = "symmetry plane" in str(e)
    assert MODEL_REJECTS_EXACT_Y0 is rejects


# ============================================================================ R6-6 O4-w
_REPORT = ROOT / "validation/reports/avl-xfoil-verification.md"


def _section(head, nxt):
    t = _REPORT.read_text("utf-8")
    return t[t.index(head):t.index(nxt)]


def test_o4_output_rounding_numbers():
    # ES23.15: 16 significant digits → ≤ 0.5e-15 relative; bound (1 + κ) × 5e-16
    s = _section("### 19.4 Nits", "### 19.5 ")
    assert "≤ 5e-16" in s
    assert f"{(1 + 2) * 5e-16:.2g}" == "1.5e-15" and "1.5e-15" in s
    assert f"{(1 + 2557) * 5e-16:.2g}" == "1.3e-12" and "1.3e-12" in s


@pytest.mark.xfail(strict=True, raises=AssertionError, reason=(
    "O4-w2 (nit): §19.4 still says output precision 'would reach 1 % only at κ ≈ 1e14', the "
    "value for 1e-16; with the corrected 5e-16 it is κ ≈ 0.01 / 5e-16 = 2e13"))
def test_o4_one_percent_kappa_is_consistent_with_5e_16():
    s = _section("### 19.4 Nits", "### 19.5 ")
    m = re.search(r"reach 1 % only at κ ≈ (\S+?),", s)
    assert m is not None
    assert float(m.group(1)) == pytest.approx(0.01 / 5e-16, rel=0.5)


# ============================================================================ R6-1 AVL: defects
def _cond(**kw):
    return {"conditions": [FlightCondition(velocity=30.0, alpha=math.radians(5.0), beta=0.0)],
            **kw}


# fuzz case 20 (§22.2 R6-1): a section appended out of order, 0.21 of its chord above the trace,
# folding back past the previous section (a hairpin); separation 0.1012 × the largest chord
_HAIRPIN = [((0.0, 0.0, 0.0), 1.048238), ((0.231119, 1.321275, -0.070188), 0.812523),
            ((0.670967, 3.835835, -0.203765), 0.363928), ((0.307941, 1.733928, 0.014264), 0.50112)]


@needs_avl
@pytest.mark.xfail(strict=True, raises=AssertionError, reason=(
    "N1h (medium, new; N1g family): a hairpin fold (adjacent panels on the same side of their "
    "shared section) separated by 0.10-0.17 x the largest chord is not flagged, but its sheets "
    "meet at the shared section; AVL gives CD -0.036 / -0.279 / +0.004 and CL 0.149 / 0.326 / "
    "0.305 at 6x12 / 12x24 / 24x48 (default lattice: CD -0.279), with no overlap flag"))
def test_n1h_hairpin_fold_beyond_0p1_c_is_flagged_or_regular():
    ac = H.model({"a": (_HAIRPIN, True)})
    try:
        g = avl.aircraft_to_avl(ac)
        if any(f.code == avl.FLAG_NEAR_COINCIDENT for f in g.flags):
            return
        o = execute(H.ADAPTER, ac, _cond(convergence=False))
    except SolverError:
        return
    cd = float(o.values["CD"][0])
    assert cd > 0.0, cd


@needs_avl
def test_n1h_reproducer_is_outside_the_rule_and_c_folds_beyond_it_converge():
    # the reproducer is just beyond the rule (0.1 C), measured with the exact oracle
    pairs = H.self_pairs(_HAIRPIN)
    assert min(p.sep for p in pairs) / max(c for _, c in _HAIRPIN) == pytest.approx(0.1012, abs=1e-4)
    # control: a C-fold (vertical connector) at the same height ratio converges (§22.2)
    secs = [((0, 0, 0), 1.0), ((0.1, 4, 0), 0.8), ((0.15, 4, 0.12), 0.7), ((0.2, 2.5, 0.12), 0.6)]
    assert _translate({"a": (secs, True)})[0] == "none"
    tr = H.avl_truth(H.model({"a": (secs, True)}))
    assert not tr.broken, tr.why


_JOINED = {
    "one_surface": {"a": ([((0, 0, 0), 1.0), ((2.0, 4.0, 0.09), 0.5), ((4.0, 0.0, 0.3), 0.8)],
                          True)},
    "two_surfaces": {"f": ([((0, 0, 0), 1.0), ((2.0, 4.0, 0.18), 0.5)], True),
                     "r": ([((4.0, 0.0, 0.6), 0.8), ((2.0, 4.0, 0.18), 0.5)], True, "other")},
}


@needs_avl
@pytest.mark.xfail(strict=True, raises=AssertionError, reason=(
    "FP-J (medium by §22.1's rule; one surface new with N1g, two surfaces pre-existing): a joined "
    "wing whose rear wing (swept forward, 0.3-0.6 c above the front root) meets the front tip "
    "is flagged near-coincident and un-cored (d 0.043 / 0.085 m on chord 1) and rejected at run "
    "time, although AVL converges (CL 0.517 / 0.500 / 0.494; 0.464 / 0.487 / 0.486)"))
@pytest.mark.parametrize("kind", sorted(_JOINED))
def test_fp_j_converging_joined_wing_is_not_rejected(kind):
    ac = H.model(_JOINED[kind], S=8.0, b=8.0, c=1.0)
    try:
        execute(H.ADAPTER, ac, _cond(convergence=False))
    except SolverInputError as e:
        raise AssertionError(str(e)[:200]) from e


@needs_avl
@pytest.mark.parametrize("kind", sorted(_JOINED))
def test_fp_j_joined_wings_converge_in_avl(kind):
    tr = H.avl_truth(H.model(_JOINED[kind], S=8.0, b=8.0, c=1.0))
    assert not tr.broken and not tr.na, tr.why


_CRANKED6 = [((0, 0, 0), 1.2), ((0.1, 0.8, 0.0), 1.1), ((0.2, 1.6, 0.03), 1.0),
             ((0.3, 2.4, 0.06), 0.85), ((0.45, 3.2, 0.12), 0.7), ((0.6, 4, 0.2), 0.5)]


@needs_avl
@pytest.mark.xfail(strict=True, raises=AssertionError, reason=(
    "L1 (medium, pre-existing): with default settings the lattice study's coarsest lattice "
    "(3 x 6) cannot place the sections of an ordinary 6-section cranked wing (or a C-wing, a box "
    "wing): AVL stops ('Insufficient number of spanwise vortices') and the adapter raises "
    "SolverError 'AVL produced no total-force file'. avl_lattice() predicts it; nothing calls "
    "it before the run. Expected: a result (e.g. the study skipping that level, flagged) or a "
    "SolverInputError naming nspan before AVL runs"))
def test_l1_six_section_wing_runs_with_default_settings():
    ac = H.model({"a": (_CRANKED6, True)})
    try:
        o = execute(H.ADAPTER, ac, _cond())
    except SolverInputError as e:
        assert "nspan" in str(e), str(e)[:200]
        return
    except SolverError as e:
        raise AssertionError(str(e)[:120]) from e
    assert math.isfinite(float(o.values["CL"][0]))


@needs_avl
def test_l1_same_wing_runs_with_the_study_off_and_avl_lattice_predicts_the_refusal():
    ac = H.model({"a": (_CRANKED6, True)})
    o = execute(H.ADAPTER, ac, _cond(convergence=False))
    assert 0.3 < float(o.values["CL"][0]) < 0.35
    g = avl.aircraft_to_avl(ac, None, {**avl.DEFAULT_OPTIONS, "nchord": 3, "nspan": 6})
    with pytest.raises(SolverInputError, match="increase nspan"):
        avl.avl_lattice(g.surfaces[0])


# ============================================================================ R6-1 (c) iYsym
@needs_avl
@pytest.mark.parametrize("dz", [0.15, 0.3])
def test_half_model_equals_yduplicate_on_a_fold(dz):
    # §22.1 R6-1 (c): AVL's own symmetry (iYsym = 1) equals YDUPLICATE to ≤ 1e-12 relative
    secs = [((0, 0, 0), 1.0), ((0.1, 2.0, 0.0), 0.8), ((0.05, 1.0, dz), 0.7)]
    ac = H.model({"a": (secs, True)})
    s = _cond(convergence=False, options={"allow_uncored_overlap": True})
    a = execute(H.ADAPTER, ac, s)
    with H.half_model():
        b = execute(H.ADAPTER, ac, s)
    for k in ("CL", "CD", "Cm"):
        x, y = float(a.values[k][0]), float(b.values[k][0])
        assert abs(x - y) <= 1e-12 * max(abs(x), 1e-3), (k, x, y)


# ============================================================================ R6-7 merge prep
def _validation_error():
    try:
        load_aircraft({"schema_version": 1})
    except pydantic.ValidationError as e:
        return e
    raise AssertionError("no ValidationError")


@pytest.mark.xfail(strict=True, raises=AssertionError, reason=(
    "P18 (low, merge-blocking): after the #18 merge the r2 original "
    "test_n1a_in_plane_mirrored_surface_rejected_or_unmirrored fails with AssertionError, not "
    "ValidationError: its helper catches the model's error (_attempt) and asserts it is not an "
    "exception; REJECTED_BY_18 has raises=pydantic.ValidationError, so the strict xfail does "
    "not absorb it and the merged gate fails (throwaway merge with #18 fc24039: 1 failed)"))
def test_p18_marker_type_matches_the_r2_failure_under_18s_rejection(monkeypatch):
    import _post18_markers as pm
    import verify_avl_xfoil_r2_geometry as r2

    monkeypatch.setattr(r2, "_attempt", lambda y_tip: _validation_error())
    raises = pm.REJECTED_BY_18.kwargs["raises"]
    try:
        r2._regular_or_named(0.0)
    except Exception as e:  # the type is what is checked
        assert isinstance(e, raises), type(e).__name__
