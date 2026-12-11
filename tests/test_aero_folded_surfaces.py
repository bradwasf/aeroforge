"""#46: folded and near-vertical lifting surfaces on every aero solver path.

* A surface whose sections fold back over themselves (N1g/N1h, first found on the AVL path) is
  rejected by the AeroSandbox adapters too (VLM, lifting line, AeroBuildup): exactly coincident
  folds with ``SolverInputError`` at translation, near folds unless
  ``options["allow_uncored_overlap"]`` (the AVL opt-in), which flags the result ``unverified``.
  The test is the AVL adapter's exact panel-pair test with the same thresholds
  (``avl.surface_self_overlap``, shared).
* A mirrored surface whose halves nearly coincide (a V near 90° dihedral at the plane of
  symmetry) is covered by existing typed rules on every path (pinned below): rejection in the
  near-plane band, the AeroSandbox mirrored-pair flags, AVL's lattice study.
* Normals and Y-symmetry for dihedral up to 90°: offset fins (halves apart) are continuous
  through 90° and lift exactly nothing at 90° (the freestream at α has no component normal to
  an x–z plane).

Measured evidence for the AeroSandbox rejection (validation/scripts/aero46_fold_asb.py, data
in ``validation/reports/aero46-fold-asb.json``, docs/modules/aero-adapters.md #46): a mirrored
chord-1 wing with sections at y = 0, 4, 2 and the fold 0.01 c above the panel below gives VLM CL −1.46, CD −0.148, lifting
line CD −0.54, AeroBuildup CL 0.70, against 0.41 / 0.0066 / 0.43 in order; the exact fold
raised ``ZeroDivisionError`` in all three.
"""

from __future__ import annotations

import math

import pytest

pytest.importorskip("aerosandbox")

from aeroforge.model import load_aircraft
from aeroforge.solvers import execute
from aeroforge.solvers.aero import avl, translate
from aeroforge.solvers.aero._asb import FlightCondition
from aeroforge.solvers.aero.asb3d import FLAG_FOLDED_UNVERIFIED
from aeroforge.solvers.base import SolverInputError
from aeroforge.solvers.registry import default_registry

REG = default_registry()
ASB = ("asb.vlm", "asb.liftingline", "asb.aerobuildup")
needs_avl = pytest.mark.skipif(not avl.AvlAdapter().detect().available,
                               reason="AVL binary not built: run scripts/build_avl.sh")
COND = [FlightCondition(velocity=30.0, alpha=math.radians(5.0), beta=0.0)]


def _ac(wings: dict, vehicle_class: str = "other"):
    return load_aircraft({
        "schema_version": 1,
        "meta": {"name": "TEST-ONLY #46 fold fixture", "data_status": "test_fixture",
                 "vehicle_class": vehicle_class},
        "geometry": {"wings": wings,
                     "reference": {"area": 8.0, "span": 8.0, "chord": 1.0,
                                   "moment_reference": [0.25, 0.0, 0.0]}},
        "airfoils": {"af": {"naca": "0012"}}})


def _wing(points, chords=None, sym=True):
    chords = chords or [1.0] * len(points)
    return {"role": "main_wing", "symmetric": sym,
            "sections": [{"leading_edge": [float(v) for v in p], "chord": float(c),
                          "twist": 0.0, "airfoil": "af"} for p, c in zip(points, chords,
                                                                          strict=True)]}


def _folded(ys, dz=0.0, sym=True):
    """Chord-1 wing with sections at the given y in list order; the last one dz above."""
    pts = [(0.0, y, dz if k == len(ys) - 1 else 0.0) for k, y in enumerate(ys)]
    return _ac({"a": _wing(pts, sym=sym)})


def _v(gamma_deg, y0=0.0, half_span=3.0, sym=True):
    g = math.radians(gamma_deg)
    pts = [(0.0, y0, 0.0), (0.0, y0 + half_span * math.cos(g), half_span * math.sin(g))]
    return _ac({"w": _wing(pts, sym=sym)}, vehicle_class="fixed_wing")


def _run(sid, ac, **options):
    return execute(REG.get(sid), ac, {"conditions": COND, "options": options})


# ------------------------------------------------------------------ folds: every ASB path
# The verifier's N1g cases (tests/verify_avl_xfoil_r5_overlap.py, test_solvers_avl_round5.py):
# root, tip, mid out of order; a fold onto the outer half; a four-section fold.
N1G = [(0.0, 4.0, 2.0), (0.0, 2.0, 1.0), (0.0, 1.0, 4.0, 2.0)]


@pytest.mark.parametrize("sid", ASB)
@pytest.mark.parametrize("ys", N1G)
@pytest.mark.parametrize("sym", [True, False])
def test_coplanar_fold_is_rejected_on_every_asb_path(sid, ys, sym):
    with pytest.raises(SolverInputError, match=r"surface 'a' lies on itself.*out of spanwise"):
        _run(sid, _folded(ys, sym=sym))


@pytest.mark.parametrize("sid", ASB)
@pytest.mark.parametrize("dz", [1e-12, 1e-9])
def test_fold_within_round_off_of_a_hairpin_is_a_typed_error(sid, dz):
    # 1e-12 / 1e-9 above the panel: beyond COINCIDENT_TOL_REL, but the y–z trace turns back by
    # 180° to round-off and the kink mitre 1/cos(κ/2) is unbounded (was ZeroDivisionError)
    with pytest.raises(SolverInputError, match="turns back on itself"):
        _run(sid, _folded((0.0, 4.0, 2.0), dz), allow_uncored_overlap=True)


@pytest.mark.parametrize("sid", ASB)
@pytest.mark.parametrize("dz", [0.01, 0.05])
def test_near_fold_is_rejected_unless_opted_in_then_unverified(sid, dz):
    ac = _folded((0.0, 4.0, 2.0), dz)
    with pytest.raises(SolverInputError, match="allow_uncored_overlap"):
        _run(sid, ac)
    o = _run(sid, ac, allow_uncored_overlap=True)
    codes = {f.code: f.status for f in o.flags}
    assert codes[FLAG_FOLDED_UNVERIFIED] == "unverified"
    assert codes[translate.FLAG_FOLDED_SURFACE] == "warning"


@pytest.mark.parametrize("sid", ASB)
def test_sections_in_order_are_not_a_fold(sid):
    o = _run(sid, _folded((0.0, 2.0, 4.0)))
    assert not {translate.FLAG_FOLDED_SURFACE, FLAG_FOLDED_UNVERIFIED} & {f.code for f in o.flags}


# The same decision as the AVL translation, case by case: the hairpin of verifier §22.2 (just
# beyond the 0.1 c largest-separation rule, caught by the near-area rule), a C-fold (vertical connector) that AVL converges on, and folds at
# 0.05 c / 0.2 c (the near-area rule) / 0.3 c above the panel below.
_HAIRPIN = [((0.0, 0.0, 0.0), 1.048238), ((0.231119, 1.321275, -0.070188), 0.812523),
            ((0.670967, 3.835835, -0.203765), 0.363928), ((0.307941, 1.733928, 0.014264), 0.50112)]
_CFOLD = [((0, 0, 0), 1.0), ((0.1, 4, 0), 0.8), ((0.15, 4, 0.12), 0.7), ((0.2, 2.5, 0.12), 0.6)]
SHAPES = {
    "hairpin": _HAIRPIN,
    "c_fold": _CFOLD,
    **{f"fold_{dz}": [((0, 0, 0), 1.0), ((0, 4, 0), 1.0), ((0, 2, dz), 1.0)]
       for dz in (0.05, 0.2, 0.3)},
}


@pytest.mark.parametrize("name", sorted(SHAPES))
def test_asb_and_avl_translations_take_the_same_fold_decision(name):
    secs = SHAPES[name]
    ac = _ac({"a": _wing([p for p, _ in secs], [c for _, c in secs])})
    g = avl.aircraft_to_avl(ac)
    avl_self = any(f.code == avl.FLAG_NEAR_COINCIDENT and "lies over itself" in f.message
                   for f in g.flags)
    tr = translate.aircraft_to_asb(ac)
    assert (tr.folded == ["a"]) is avl_self
    assert any(f.code == translate.FLAG_FOLDED_SURFACE for f in tr.flags) is avl_self


def test_fold_decisions_of_the_shapes_are_the_documented_ones():
    # 0.05 c: largest-separation rule; 0.2 c: near-area rule (the sheets are within 0.1 c over
    # half the 2 m × 1 m lap = 1 m² ≥ 0.23 c²); 0.3 c: within 0.1 c over 2/3 m² ≥ 0.23 c²;
    # the hairpin's largest separation is 0.1012 c, but it is the N1h reproducer that the
    # near-area rule was added for (report §23.1); the C-fold's sheets are 0.12 c apart
    # everywhere.
    got = {}
    for name, secs in SHAPES.items():
        got[name] = translate.aircraft_to_asb(
            _ac({"a": _wing([p for p, _ in secs], [c for _, c in secs])})).folded == ["a"]
    assert got == {"hairpin": True, "c_fold": False, "fold_0.05": True, "fold_0.2": True,
                   "fold_0.3": True}


# ------------------------------------------------------------------ near-vertical V (mirror)
# A V near 90° at the plane of symmetry has its halves nearly coincident near the root. That
# case is already covered by typed rules on every path (pinned here, not added by #46): the
# AeroSandbox round-4 Q4 flags (measured against converged VLM, 25 % criterion; VLM from
# Γ 86.2°, AeroBuildup from 13.8°, lifting line from 38.6°), and AVL's lattice study.
@pytest.mark.parametrize("sid,gamma", [("asb.vlm", 89.0), ("asb.liftingline", 80.0),
                                       ("asb.aerobuildup", 80.0)])
def test_near_vertical_v_carries_the_mirrored_pair_flag(sid, gamma):
    from aeroforge.solvers.aero.asb3d import FLAG_MIRROR_PAIR

    case = REG.get(sid).translate(_v(gamma), {"conditions": COND})
    assert FLAG_MIRROR_PAIR[sid] in {f.code for f in case.flags}


@needs_avl
def test_near_vertical_v_is_flagged_unconverged_by_the_avl_lattice_study():
    # measured (#46): CL changes 31 % between 16×48 and 16×96 at 89°; the default study sees it
    o = execute(REG.get("avl"), _v(89.0), {"conditions": COND, "mach": 0.0, "strips": False,
                                          "hinge_moments": False})
    (f,) = [f for f in o.flags if f.code == "avl.lattice_unconverged"]
    assert f.status == "unconverged" and "CL" in f.quantities


@pytest.mark.parametrize("y0", [0.2, 1.0])
@pytest.mark.parametrize("gamma", [80.0, 89.0, 90.0])
def test_offset_fins_are_not_rejected_or_folded(y0, gamma):
    # halves ≥ 2·y0 = 0.4 c apart
    tr = translate.aircraft_to_asb(_v(gamma, y0=y0))
    assert tr.folded == []
    assert not any(f.code == translate.FLAG_IN_PLANE_MIRROR for f in tr.flags)


@pytest.mark.parametrize("gamma", [89.5, 89.9, 89.99])
def test_v_within_the_mirroring_band_is_rejected(gamma):
    # whole leading edge within NEAR_PLANE_REL·c of y = 0 (3·cos 89.5° = 0.026 < 0.05)
    with pytest.raises(SolverInputError, match="mirrored"):
        translate.aircraft_to_asb(_v(gamma))
    with pytest.raises(SolverInputError, match="mirrored"):
        avl.aircraft_to_avl(_v(gamma))


def _fin_coeffs(sid, gamma):
    conds = [FlightCondition(velocity=30.0, alpha=math.radians(4.0)),
             FlightCondition(velocity=30.0, alpha=math.radians(4.0), beta=math.radians(3.0))]
    settings = {"conditions": conds}
    if sid == "avl":
        settings.update(convergence=False, mach=0.0, strips=False, hinge_moments=False,
                        options={"nchord": 8, "nspan": 16})
    else:
        settings["options"] = {"chordwise_resolution": 8, "spanwise_resolution": 16}
    o = execute(REG.get(sid), _v(gamma, y0=1.0), settings)
    return float(o.values["CL"][0]), float(o.values["CY"][1]), float(o.values["Cl"][1])


@pytest.mark.parametrize("sid", ["asb.vlm", pytest.param("avl", marks=needs_avl)])
def test_offset_fins_are_continuous_through_90_degrees_and_lift_nothing_at_90(sid):
    # Analytic: at Γ = 90° both halves lie in x–z planes, the freestream at α (β = 0) has no
    # component normal to them, so CL = 0 exactly; the solution is continuous in Γ, so CY and
    # Cl at β = 3° match on both sides of 90°, and a normal that flipped at 90° would flip
    # their sign. Near 90° CL ∝ cos²Γ (normalwash ∝ cos Γ, lift's z share ∝ cos Γ).
    cl90, cy90, roll90 = _fin_coeffs(sid, 90.0)
    assert abs(cl90) < 1e-9
    for g in (89.99, 89.9):
        cl, cy, roll = _fin_coeffs(sid, g)
        assert cy == pytest.approx(cy90, rel=2e-3) and roll == pytest.approx(roll90, rel=1e-2)
        assert 0.0 <= cl < 1e-5
    cl0 = _fin_coeffs(sid, 0.0)[0]
    cl89 = _fin_coeffs(sid, 89.0)[0]
    # the cos²Γ law, with the halves' interference changed from wing to fin pair: same order
    ratio = cl89 / (cl0 * math.cos(math.radians(89.0)) ** 2)
    assert 0.5 < ratio < 2.0, ratio
