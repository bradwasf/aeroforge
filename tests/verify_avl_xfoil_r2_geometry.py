"""Round-2 re-check, added scope: do the AeroSandbox round-3 geometry defects N1, N3, N5
(origin/verify/aero-r3 717f4bf) exist in the AVL writer?

Criteria: validation/reports/avl-xfoil-verification.md §14.1 R2-9. They are round 3's
requirement criteria, adopted unchanged. R2-9 marks the ones added after the exploratory
probes. Mechanism (read in AVL 3.52 ``src/amake.f``):
* AVL lays every section's chord along +x from its LE. Twist (``Ainc``) and camber only tilt
  the camber vector EC = cos(ang) x̂ − sin(ang) ês of each strip (lines 1063-1077), where ês
  is that strip's own normal x̂ × ŝ.
* So a mirrored root on y = 0 cannot cross the plane: round 3's N3 overlap has no counterpart.
* At a kink, each adjacent panel applies the kink section's Ainc in its own plane, which is
  the geometry module's mitre incidence (N5).
* A mirrored surface lying in or next to y = 0 does coincide with its YDUPLICATE image, which
  gives N1a/N1b and, through AVL's NaN output, D8b below.

Confirmed defects are ``xfail(strict=True)`` naming their ID.
"""

from __future__ import annotations

import itertools
import math

import pytest
from _post18_markers import REJECTED_BY_18

from aeroforge.model import load_aircraft
from aeroforge.solvers import execute
from aeroforge.solvers.aero._asb import FlightCondition
from aeroforge.solvers.aero.avl import DEFAULT_OPTIONS, AvlAdapter
from aeroforge.solvers.base import SolverError, SolverInputError

D = math.radians
ADAPTER = AvlAdapter()
pytestmark = pytest.mark.skipif(not ADAPTER.detect().available,
                                reason="AVL binary not built: run scripts/build_avl.sh")
FOILS = {"n0012": {"naca": "0012"}, "n2412": {"naca": "2412"}}


def _sec(le, c, tw=0.0, af="n0012"):
    return {"leading_edge": [float(v) for v in le], "chord": float(c), "twist": D(tw),
            "airfoil": af}


def _ac(wings, *, S, b, c, xref, vehicle="fixed_wing"):
    return load_aircraft({
        "schema_version": 1,
        "meta": {"name": "TEST-ONLY round-2 geometry fixture", "data_status": "test_fixture",
                 "vehicle_class": vehicle},
        "geometry": {"wings": wings, "reference": {"area": S, "span": b, "chord": c,
                                                   "moment_reference": [xref, 0.0, 0.0]}},
        "airfoils": FOILS})


def _run(ac, options, *, alpha, beta=0.0, convergence=False):
    s = {"conditions": [FlightCondition(velocity=30.0, alpha=D(alpha), beta=D(beta))],
         "derivatives": False, "convergence": convergence, "options": dict(options)}
    out = execute(ADAPTER, ac, s)
    return {k: float(out.values[k][0]) for k in ("CL", "CY", "Cl", "Cm", "Cn")}, out


# ============================================================================== N3
def _vtail(theta, mirrored):
    """Round 3's V-tail (verify_aero_r3_orientation._vtail): 35°, root chord 1 → tip 0.6,
    NACA 0012, incidence θ everywhere. Mirrored from y = 0, or entered tip to tip."""
    g = D(35.0)

    def tip(s):
        return (4.3, s * 1.5 * math.cos(g), 1.5 * math.sin(g))

    secs = ([_sec((4, 0, 0), 1.0, theta), _sec(tip(1), 0.6, theta)] if mirrored else
            [_sec(tip(-1), 0.6, theta), _sec((4, 0, 0), 1.0, theta), _sec(tip(1), 0.6, theta)])
    return _ac({"v": {"role": "main_wing", "symmetric": mirrored, "sections": secs}},
               S=1.6, b=2.46, c=0.8, xref=0.0)


def _dihedral_wing(dihedral, mirrored):
    """Round 3's AR-10 wing (verify_aero_r3_flags._vlm_wing): chord 1, half-span 5, NACA 2412."""
    g = D(dihedral)

    def tip(s):
        return (0.0, s * 5 * math.cos(g), 5 * math.sin(g))

    secs = ([_sec((0, 0, 0), 1.0, 0, "n2412"), _sec(tip(1), 1.0, 0, "n2412")] if mirrored else
            [_sec(tip(-1), 1.0, 0, "n2412"), _sec((0, 0, 0), 1.0, 0, "n2412"),
             _sec(tip(1), 1.0, 0, "n2412")])
    return _ac({"w": {"role": "main_wing", "symmetric": mirrored, "sections": secs}},
               S=10.0, b=10.0, c=1.0, xref=0.25)


N3_CASES = {
    "vtail35_inc-2": (lambda m: _vtail(-2.0, m), "v", 4.0),
    "vtail35_inc0": (lambda m: _vtail(0.0, m), "v", 4.0),
    "wing2412_dih4": (lambda m: _dihedral_wing(4.0, m), "w", 3.0),
    "wing2412_dih7": (lambda m: _dihedral_wing(7.0, m), "w", 3.0),
}


@pytest.mark.parametrize("case", list(N3_CASES))
def test_n3_mirrored_root_equals_tip_to_tip_at_equal_strip_layout(case):
    """R2-9 N3 structural check: with uniform spanwise spacing, the mirrored form (n strips per
    half) and the tip-to-tip form (2n strips) have the same strips. They must agree to 1e-12,
    which shows no root overlap, at every resolution. Probe: ≤ 6e-15."""
    make, wid, alpha = N3_CASES[case]
    for n in (8, 16, 32):
        m, _ = _run(make(True), {"nchord": 8, "nspan": n, "sspace": 0.0}, alpha=alpha)
        t, _ = _run(make(False), {"nchord": 8, "nspan": n, "sspace": 0.0,
                                  "nspan_by_surface": {wid: 2 * n}}, alpha=alpha)
        for k in m:
            assert abs(m[k] - t[k]) <= 1e-12 * max(1.0, abs(t[k])), (case, n, k, m[k], t[k])


@pytest.mark.parametrize("case", list(N3_CASES))
def test_n3_default_lattice_matches_regular_form(case):
    """Round 3's N3 requirement: the as-translated CL at the default lattice is within 0.5 % of
    the regular tip-to-tip form at the same density (nspan 24 per half → 48 tip to tip).
    Uniform-spacing refinement is monotone (smooth, not erratic)."""
    make, wid, alpha = N3_CASES[case]
    m, _ = _run(make(True), DEFAULT_OPTIONS, alpha=alpha)
    t, _ = _run(make(False), {**DEFAULT_OPTIONS, "nspan_by_surface": {wid: 48}}, alpha=alpha)
    assert abs(m["CL"] / t["CL"] - 1) <= 5e-3, (m["CL"], t["CL"])
    cl = [_run(make(True), {"nchord": 8, "nspan": n, "sspace": 0.0}, alpha=alpha)[0]["CL"]
          for n in (8, 16, 32, 64)]
    inc = [b - a for a, b in itertools.pairwise(cl)]
    assert all(i < 0 for i in inc), cl
    assert all(abs(b) < abs(a) for a, b in itertools.pairwise(inc)), cl


def test_n3_characterisation_cosine_root_clustering_drift():
    """Observation O1, not one of round 3's defects. Cosine spacing per half (the adapter
    default, sspace 1) clusters strips at the dihedral root, and there CL keeps rising by a
    nearly constant amount per doubling: a logarithmic drift that cosine spacing does not cure.
    Recorded: 35° V-tail +7.2e-4 (0.26 %) per doubling, 10° +2.45e-4, 0° none.
    Requirement (accuracy policy): at a lattice where the drift dominates, the default study flags CL."""
    cl = [_run(_vtail(0.0, True), {"nchord": 4, "nspan": n, "sspace": 1.0}, alpha=4.0)[0]["CL"]
          for n in (16, 32, 64, 128)]
    inc = [b - a for a, b in itertools.pairwise(cl)]
    print("cosine CL", cl, "increments", inc)
    assert all(i > 5e-4 for i in inc)
    assert max(inc) / min(inc) < 1.1  # nearly constant increments: no observed order
    _, out = _run(_vtail(0.0, True), {"nchord": 4, "nspan": 128, "sspace": 1.0}, alpha=4.0,
                  convergence=True)
    flagged = " ".join(f.message for f in out.flags if f.code == "avl.lattice_unconverged")
    assert "CL (" in flagged, flagged


# ============================================================================== N5
_G = D(75.0)
_WL = [(0, 0, 0), (0.3, 5, 0), (0.6, 5 + 0.8 * math.cos(_G), 0.8 * math.sin(_G))]


def _winglet(split, kink_twist=-2.0):
    """Round 3's winglet (verify_aero_r3_orientation._winglet): mirrored wing y 0 → 5 m,
    chord 1.2 → 0.8, NACA 2412, twist 0 → θ; 75° winglet 0.8 m, chord 0.8 → 0.4, twist −2°.
    ``split``: wing and winglet as two surfaces meeting at the kink, so each surface's strips
    take θ in their own plane by construction."""
    s0, s1 = _sec(_WL[0], 1.2, 0.0, "n2412"), _sec(_WL[1], 0.8, kink_twist, "n2412")
    s2 = _sec(_WL[2], 0.4, -2.0, "n2412")
    wings = ({"w": {"role": "main_wing", "sections": [s0, s1]},
              "wl": {"role": "other", "sections": [s1, s2]}} if split else
             {"w": {"role": "main_wing", "sections": [s0, s1, s2]}})
    return _ac(wings, S=10.0, b=10.4, c=1.0, xref=0.3)


def test_n5_twisted_kink_matches_split_surface_reference():
    """Round 3's N5 requirement, |ΔCL| ≤ 0.5 % and |ΔCm| ≤ 0.002: as-translated (default
    lattice) against the split-surface reference (uniform, wing 64 / winglet 10 strips)."""
    a, _ = _run(_winglet(False), DEFAULT_OPTIONS, alpha=4.0)
    b, _ = _run(_winglet(True), {"nchord": 12, "nspan": 64, "sspace": 0.0,
                                 "nspan_by_surface": {"wl": 10}}, alpha=4.0)
    assert abs(a["CL"] / b["CL"] - 1) <= 5e-3 and abs(a["Cm"] - b["Cm"]) <= 2e-3, (a, b)


def test_n5_criterion_has_power():
    """R2-9 power check: under-twisting the kink to atan(tan θ cos(κ/2)) (round 3's N5
    mechanism) moves CL by > 2 % (4× the criterion). Probe: +3.3 %, ΔCm −0.0021."""
    th = math.degrees(math.atan(math.tan(D(-2.0)) * math.cos(_G / 2)))
    opts = {"nchord": 8, "nspan": 32, "sspace": 0.0}
    a, _ = _run(_winglet(False), opts, alpha=4.0)
    u, _ = _run(_winglet(False, th), opts, alpha=4.0)
    assert abs(u["CL"] / a["CL"] - 1) > 0.02, (a, u)


# ============================================================================== N1
def _fin(y_tip, mirrored):
    """Round 3's fin (verify_aero_r3_flags._fin): root LE (0, 0, 0) c 1, tip LE
    (0.3, y_tip, 1.5) c 0.7, NACA 0012. ``mirrored`` is the schema field ``symmetric``,
    whose default is ``true``."""
    w = {"role": "vertical_tail", "symmetric": mirrored,
         "sections": [_sec((0, 0, 0), 1.0), _sec((0.3, y_tip, 1.5), 0.7)]}
    return _ac({"fin": w}, S=1.0, b=1.0, c=1.0, xref=0.25, vehicle="other")


def _attempt(y_tip):
    """(coefficients, output), or the exception raised."""
    try:
        return _run(_fin(y_tip, True), DEFAULT_OPTIONS, alpha=2.0, beta=2.0, convergence=True)
    except Exception as e:
        return e


@pytest.mark.parametrize("y_tip", [1.1e-6, 0.01, 0.049])
def test_n1_near_plane_side_force_not_doubled(y_tip):
    """Round 3's N1 requirement, CY(mirrored)/CY(single) < 1.5. AVL solves the surface and its
    image as one coupled lattice, so nearly coincident sheets share the load: probe ratios
    1.0016 / 1.012 / 1.052 at 8 × 16 (1.0015 / 1.015 / 1.054 at the default lattice)."""
    r = _attempt(y_tip)
    if isinstance(r, SolverInputError):
        return
    assert not isinstance(r, Exception), r
    single, _ = _run(_fin(y_tip, False), DEFAULT_OPTIONS, alpha=2.0, beta=2.0)
    assert r[0]["CY"] / single["CY"] < 1.5, (r[0]["CY"], single["CY"])


def _named_flag(out):
    """A flag other than the generic ones, i.e. one that names the cause."""
    generic = {"avl.lattice_unconverged", "avl.lattice_not_assessed",
               "avl.no_experimental_benchmark"}
    return any(f.code not in generic for f in out.flags)


def _regular_or_named(y_tip):
    r = _attempt(y_tip)
    if isinstance(r, SolverInputError):
        return
    assert not isinstance(r, Exception), repr(r)
    m, out = r
    single, _ = _run(_fin(y_tip, False), DEFAULT_OPTIONS, alpha=2.0, beta=2.0)
    regular = (all(math.isfinite(v) for v in m.values())
               and abs(m["CL"] - single["CL"]) <= 0.05 and abs(m["Cm"] - single["Cm"]) <= 0.01)
    assert regular or _named_flag(out), (m, single, [f.code for f in out.flags])


# N1a (round 2, AVL): a mirrored surface lying in y = 0 (a centre fin with ``symmetric`` left
# at its schema default ``true``) coincides with its YDUPLICATE image. The AIC system is
# singular and AVL returns CL ≈ −6.9e26, CY 1.0, Cn −0.5 (single fin: CL 0.0005, CY −0.100).
# Only the generic lattice_unconverged flag is raised, and only when the lattice study runs.
# The AeroSandbox adapter unmirrors such surfaces with a flag (round-3 R1); the AVL writer has
# no equivalent.
@REJECTED_BY_18
def test_n1a_in_plane_mirrored_surface_rejected_or_unmirrored():
    _regular_or_named(0.0)


# N1b (round 2, AVL): mirrored surface 1e-6 c … ~1e-3 c off y = 0. Side force is regular, but
# the near-field CL/Cm come from two nearly coincident sheets carrying large opposite loads:
# CL 603 / 110 / 2.9 at y_tip 1e-6 / 1e-4 / 1e-3 c (single fin 0.0005). Flagged only by the
# generic lattice study (whose message points at the inter-component core), and not at all
# with convergence=False.
@pytest.mark.parametrize("y_tip", [1e-6, 1e-4, 1e-3])
def test_n1b_near_plane_mirrored_surface_regular_or_named(y_tip):
    _regular_or_named(y_tip)


# D8b (round 2): when AVL prints NaN totals, the force-file parser dropped the NaN lines and
# ``_normalize_one`` raised a raw KeyError('CXtot') out of ``execute``, instead of a
# SolverError. Retargeted in round 3 (§16.2 R3-2): the original trigger, a mirrored fin 1e-9 c
# off y = 0, now falls inside N1a's in-plane band (≤ 1e-6 c), is written once and never
# reaches AVL's singular system (covered by verify_avl_xfoil_r3_mirroring.py). Two separate
# unmirrored fins 1e-12 m apart still make AVL print NaN totals (measured round 3; also
# 1e-11, 1e-10 m). The assertion is unchanged.
def test_d8b_avl_nan_output_maps_to_solver_error():
    fins = {n: {"role": "vertical_tail", "symmetric": False,
                "sections": [_sec((0, y, 0), 1.0), _sec((0.3, y, 1.5), 0.7)]}
            for n, y in (("fin", 0.0), ("fin2", 1e-12))}
    try:
        r = _run(_ac(fins, S=1.0, b=1.0, c=1.0, xref=0.25, vehicle="other"), DEFAULT_OPTIONS,
                 alpha=2.0, beta=2.0, convergence=True)
    except Exception as e:
        r = e
    assert isinstance(r, SolverError), repr(r)
