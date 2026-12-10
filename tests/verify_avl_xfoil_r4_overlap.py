"""Round-4 re-check: N1c overlap detection, the output bound and the near-coincident gap.

Expectations R4-1, R4-2 and R4-3 in validation/reports/avl-xfoil-verification.md §18.1, written
before these checks ran. Criteria (§18.1): a result is *regular* if CL, CY and Cm are finite and
within |ΔCL| ≤ 0.05, |ΔCY| ≤ 0.05, |ΔCm| ≤ 0.01 of the physically equivalent single (merged)
surface. Strict xfails name the new defect IDs of §18.4:

* N1d: inside AVL's un-cored band (both surfaces in one COMPONENT, d ≤ 1e-3 c) two overlapping
  sheets give a regular result only when their lattices coincide in projection. Otherwise AVL
  returns garbage that can lie below the coefficient bound, flagged only as near-coincident,
  also with default settings (lattice study on).
* N1e: `surface_overlaps` samples 3 × 3 points per section-to-section panel, so a partial overlap
  that falls between the sample rows (e.g. a spanwise end overlap below 25 % of the panel) is not
  seen at all: no error, no flag, and AVL's result is wrong.
* N1f: two surfaces crossing at less than 30° along a chordwise line that passes through a sample
  row are rejected as "coincide", although AVL solves them; shifting the line off the sample row
  gives a regular result.
"""

from __future__ import annotations

import math

import pytest

from aeroforge.model import load_aircraft
from aeroforge.solvers import execute
from aeroforge.solvers.aero._asb import FlightCondition
from aeroforge.solvers.aero.avl import (
    FLAG_NEAR_COINCIDENT,
    AvlAdapter,
    aircraft_to_avl,
    coefficient_bounds,
)
from aeroforge.solvers.base import SolverError, SolverInputError

R = math.radians
ADAPTER = AvlAdapter()
needs_avl = pytest.mark.skipif(not ADAPTER.detect().available,
                               reason="AVL binary not built: run scripts/build_avl.sh")
GENERIC = {"avl.no_experimental_benchmark", "avl.lattice_unconverged",
           "avl.lattice_not_assessed"}


# ============================================================================ fixtures
def _sec(le, c, af="af"):
    return {"leading_edge": [float(v) for v in le], "chord": float(c), "twist": 0.0,
            "airfoil": af}


def _wing(secs, role="main_wing", sym=True, cs=None):
    d = {"role": role, "symmetric": sym, "sections": secs}
    if cs:
        d["control_surfaces"] = cs
    return d


def _ac(wings, S=8.0, b=8.0, c=1.0, mref=(0.25, 0.0, 0.0)):
    return load_aircraft({
        "schema_version": 1,
        "meta": {"name": "TEST-ONLY round-4 overlap fixture", "data_status": "test_fixture",
                 "vehicle_class": "other"},
        "geometry": {"wings": wings,
                     "reference": {"area": S, "span": b, "chord": c,
                                   "moment_reference": list(mref)}},
        "airfoils": {"af": {"naca": "0012"}, "c4": {"naca": "4412"}}})


def _tapered(x=0.0, z=0.0, span=4.0, y0=0.0, role="main_wing", dih=0.0):
    zt = z + span * math.tan(R(dih))
    return _wing([_sec((x, y0, z), 1.0), _sec((x + 0.1, y0 + span, zt), 0.6)], role=role)


def _rect(y0, y1, c=1.0, x0=0.0, z=0.0):
    return _wing([_sec((x0, y0, z), c), _sec((x0, y1, z), c)])


def _fin_pair(dy, *, partial=False, second=True, extra_section=None):
    """Round 2/3's fin (root c 1 at the origin, tip c 0.7 at (0.3, 0, 1.5), unmirrored) plus a
    second fin offset by ``dy`` in y: full span, its lower half (``partial``), or the full span
    defined with one more section at z = ``extra_section`` (same planform)."""
    def s(y, z):
        return _sec((0.3 * z / 1.5, y, z), 1.0 - 0.3 * z / 1.5)
    wings = {"fin": _wing([s(0.0, 0.0), s(0.0, 1.5)], role="vertical_tail", sym=False)}
    if second:
        zs = [0.0, 0.75] if partial else [0.0, 1.5]
        if extra_section is not None:
            zs = [0.0, extra_section, 1.5]
        wings["fin2"] = _wing([s(dy, z) for z in zs], role="vertical_tail", sym=False)
    return _ac(wings, S=1.0, b=1.0, c=1.0)


def _run(ac, alpha=2.0, beta=2.0, convergence=False, options=None, controls=None):
    s = {"conditions": [FlightCondition(velocity=30.0, alpha=R(alpha), beta=R(beta))],
         "derivatives": True, "convergence": convergence}
    if options:
        s["options"] = options
    if controls:
        s["controls"] = controls
    return execute(ADAPTER, ac, s)


def _attempt(*a, **k):
    try:
        return _run(*a, **k)
    except Exception as e:  # classified by the caller
        return e


def _coeffs(o, keys=("CL", "CY", "Cm")):
    return {k: float(o.values[k][0]) for k in keys}


def _regular(o, ref):
    m = _coeffs(o)
    return (all(math.isfinite(v) for v in m.values())
            and abs(m["CL"] - ref["CL"]) <= 0.05 and abs(m["CY"] - ref["CY"]) <= 0.05
            and abs(m["Cm"] - ref["Cm"]) <= 0.01), m


def _raised_or_regular(r, ref):
    """N1d/N1e criterion: an error, or a regular result. A flag alone does not pass (§18.1)."""
    if isinstance(r, SolverError):
        return True, type(r).__name__
    assert not isinstance(r, Exception), repr(r)
    return _regular(r, ref)


def _codes(g):
    return [f.code for f in g.flags]


# ============================================================================ R4-1 false positives
_LEGIT = {
    "biplane_0.10c": {"up": _tapered(), "lo": _tapered(z=-0.1)},
    "biplane_0.15c_stagger": {"up": _tapered(), "lo": _tapered(x=0.3, z=-0.15)},
    "biplane_0.19c": {"up": _tapered(), "lo": _tapered(z=-0.19)},
    "close_canard_0.15": {"wing": _tapered(),
                          "can": _wing([_sec((-0.3, 0, 0.15), 0.5), _sec((-0.25, 1.5, 0.15), 0.3)],
                                       role="canard")},
    "tandem": {"f": _tapered(), "r": _tapered(x=2.0, z=0.5)},
    "box_wing": {"f": _tapered(), "r": _tapered(x=2.0, z=1.0),
                 "tipfin": _wing([_sec((0.1, 4.0, 0.0), 0.6), _sec((2.1, 4.0, 1.0), 0.6)],
                                 role="vertical_tail")},
    "joined_wing": {"f": _wing([_sec((0, 0, 0), 1.0), _sec((1.0, 4, 0.5), 0.5)]),
                    "r": _wing([_sec((3.0, 0, 1.5), 0.8), _sec((1.0, 4, 0.5), 0.5)],
                               role="horizontal_tail")},
    "slotted_flap_0.05c_overlap": {
        "main": _wing([_sec((0, 0, 0), 1.0), _sec((0.1, 3, 0), 1.0)]),
        "flap": _wing([_sec((0.95, 0, -0.02), 0.35), _sec((1.05, 3, -0.02), 0.35)],
                      role="other")},
    "winglet_20deg": {"wing": _tapered(),
                      "wl": _wing([_sec((0.1, 4.0, 0), 0.6),
                                   _sec((0.4, 4.0 + 0.8 * math.cos(R(20)), 0.8 * math.sin(R(20))),
                                        0.3)], role="other")},
    "winglet_70deg": {"wing": _tapered(),
                      "wl": _wing([_sec((0.1, 4.0, 0), 0.6),
                                   _sec((0.4, 4.0 + 0.8 * math.cos(R(70)), 0.8 * math.sin(R(70))),
                                        0.3)], role="other")},
    "ventral_fin": {"wing": _tapered(),
                    "vf": _wing([_sec((0.5, 0, 0), 0.5), _sec((0.7, 0, -0.6), 0.3)],
                                role="vertical_tail", sym=False)},
    "side_strake_ahead": {"wing": _tapered(y0=0.5, span=3.5),
                          "strk": _wing([_sec((-1.0, 0.5, 0), 1.0), _sec((-0.2, 0.7, 0), 0.2)],
                                        role="other")},
    "fin_through_wing": {"wing": _tapered(),
                         "fin": _wing([_sec((0, 0, -0.5), 1.0), _sec((0.2, 0, 1.0), 0.7)],
                                      role="vertical_tail", sym=False)},
    "cranked_two_surfaces": {"in": _wing([_sec((0, 0, 0), 1.0), _sec((0.1, 1.5, 0), 0.8)]),
                             "out": _wing([_sec((0.1, 1.5, 0), 0.8), _sec((0.3, 4, 0.2), 0.4)])},
}
# measured gap < 0.1 c with plan overlap: flagged (warning), never rejected
_LEGIT_FLAGGED = {
    "biplane_0.05c": {"up": _tapered(), "lo": _tapered(z=-0.05)},
    "close_canard_0.05": {"wing": _tapered(),
                          "can": _wing([_sec((-0.3, 0, 0.05), 0.5), _sec((-0.25, 1.5, 0.05), 0.3)],
                                       role="canard")},
    "slotted_flap_0.3c_overlap": {
        "main": _wing([_sec((0, 0, 0), 1.0), _sec((0.1, 3, 0), 1.0)]),
        "flap": _wing([_sec((0.7, 0, -0.02), 0.35), _sec((0.8, 3, -0.02), 0.35)],
                      role="other")},
    "side_strake_raised_0.05c": {
        "wing": _tapered(y0=0.5, span=3.5),
        "strk": _wing([_sec((-1.0, 0.5, 0.05), 1.5), _sec((-0.2, 0.7, 0.05), 0.4)],
                      role="other")},
}


@pytest.mark.parametrize("case", sorted(_LEGIT))
def test_legitimate_configurations_are_not_flagged(case):
    assert _codes(aircraft_to_avl(_ac(_LEGIT[case]))) == []


@pytest.mark.parametrize("case", sorted(_LEGIT_FLAGGED))
def test_close_legitimate_configurations_are_flagged_not_rejected(case):
    assert _codes(aircraft_to_avl(_ac(_LEGIT_FLAGGED[case]))) == [FLAG_NEAR_COINCIDENT]


@needs_avl
@pytest.mark.parametrize("convergence", [False, True])
@pytest.mark.parametrize("case", [*sorted(_LEGIT_FLAGGED), "joined_wing", "box_wing",
                                  "winglet_20deg"])
def test_close_legitimate_configurations_return_a_result(case, convergence):
    # R4-1 end to end: no false rejection by the output bound (§18.2: CL 0.24 … 0.63)
    wings = {**_LEGIT, **_LEGIT_FLAGGED}[case]
    o = _run(_ac(wings), alpha=5.0, beta=0.0, convergence=convergence)
    m = _coeffs(o)
    assert all(math.isfinite(v) for v in m.values()) and 0.1 < m["CL"] < 1.0, m


def test_genuine_coplanar_strake_overlap_is_rejected():
    # a strake lying on the wing root (sample points of the strake fall on the wing)
    wings = {"wing": _tapered(y0=0.5, span=3.5),
             "strk": _wing([_sec((-1.0, 0.5, 0), 1.5), _sec((-0.2, 0.7, 0), 0.4)], role="other")}
    with pytest.raises(SolverInputError, match="'wing' and 'strk' coincide"):
        aircraft_to_avl(_ac(wings))


# ============================================================================ R4-1 false negatives
@pytest.fixture(scope="module")
def single_wing():
    return _coeffs(_run(_ac({"w": _rect(0, 4)}), alpha=5.0, beta=0.0))


_N1E = ("N1e (medium): surface_overlaps samples 3 x 3 points per section-to-section panel "
        "(0.25/0.5/0.75); a coplanar spanwise end overlap narrower than the sample stride is "
        "not detected (no error, no flag) and AVL's result is wrong: overlap 0.01 m gives "
        "CL 0.976 and CD -0.039 vs 0.400 for the merged wing; 0.2 m gives CL 0.319")


@needs_avl
def test_abutting_panels_control(single_wing):
    # control (measured): the same wing split at y = 2 with no overlap equals the single wing
    ok, m = _regular(_run(_ac({"a": _rect(0, 2), "b": _rect(2, 4)}), alpha=5.0, beta=0.0),
                     single_wing)
    assert ok, (m, single_wing)


@needs_avl
@pytest.mark.xfail(strict=True, raises=AssertionError, reason=_N1E)
@pytest.mark.parametrize("convergence", [False, True])
@pytest.mark.parametrize("overlap", [0.01, 0.05, 0.2])
def test_n1e_spanwise_end_overlap_detected_or_regular(single_wing, overlap, convergence):
    ac = _ac({"a": _rect(0, 2), "b": _rect(2 - overlap, 4)})
    r = _attempt(ac, alpha=5.0, beta=0.0, convergence=convergence)
    named = (not isinstance(r, Exception)
             and any(f.code not in GENERIC for f in r.flags))
    ok, m = _raised_or_regular(r, single_wing)
    assert ok or named, (m, single_wing)


# ============================================================================ R4-1 N1f crossings
_N1F = ("N1f (low): two surfaces crossing at < 30 deg along a chordwise line through a sample row "
        "are rejected as 'coincide' (distance 0); AVL solves the same crossing shifted off the "
        "sample row (CL 0.41 at 10 deg), so the classification is a sampling artefact")


def _crossing(angle_deg, line_frac):
    h0 = 4 * line_frac * math.tan(R(angle_deg))
    h1 = (4 - 4 * line_frac) * math.tan(R(angle_deg))
    return _ac({"a": _tapered(),
                "b": _wing([_sec((0, 0.0, -h0), 1.0), _sec((0, 4.0, h1), 1.0)], role="other",
                           sym=False)})


@needs_avl
@pytest.mark.parametrize("angle", [10.0, 20.0])
def test_crossing_off_the_sample_row_solves(angle):
    o = _run(_crossing(angle, 0.4), alpha=5.0, beta=0.0, convergence=True)
    assert 0.38 < float(o.values["CL"][0]) < 0.45


@pytest.mark.xfail(strict=True, raises=SolverInputError, reason=_N1F)
@pytest.mark.parametrize("angle", [10.0, 20.0])
def test_n1f_crossing_through_a_sample_row_is_not_rejected(angle):
    aircraft_to_avl(_crossing(angle, 0.5))


# ============================================================================ caught cases
@needs_avl
@pytest.mark.parametrize("nspan2", [23, 25])
def test_misaligned_fins_1e12_apart_are_rejected(nspan2):
    # AVL prints no NaN when the lattices differ; the bound catches CL ~ 1e9 (§18.2)
    with pytest.raises(SolverInputError, match="non-physical coefficients"):
        _run(_fin_pair(1e-12), options={"nspan_by_surface": {"fin2": nspan2}})


@needs_avl
def test_coordinates_collapsed_by_the_avl_file_format_are_rejected():
    # 2e-12 m at y = 2 m: the translation sees 2e-12 m (flag), the .avl file (".12g") writes
    # identical coordinates; AVL returns CL 1.3e29 and the bound raises SolverInputError
    def fin(y):
        return _wing([_sec((0, y, 0), 1.0), _sec((0.3, y, 1.5), 0.7)], role="vertical_tail",
                     sym=False)
    ac = _ac({"fin": fin(2.0), "fin2": fin(2.0 + 2e-12)}, S=1.0, b=1.0)
    g = aircraft_to_avl(ac)
    assert _codes(g) == [FLAG_NEAR_COINCIDENT]
    assert g.to_avl_text().count("\n0 2 0 1 0\n") == 2
    with pytest.raises(SolverInputError, match="non-physical coefficients"):
        _run(ac)


# ============================================================================ R4-2 output bound
_CS = {"deflection_min": 0.0, "deflection_max": 1.2}


def _flapped():
    return _ac({"w": _wing([_sec((0, 0, 0), 1.0, "c4"), _sec((0, 4, 0), 1.0, "c4")],
                           cs={"flap": {"kind": "flap", "chord_fraction": 0.3, "eta_start": 0.0,
                                        "eta_end": 1.0, **_CS}})})


@needs_avl
@pytest.mark.parametrize("alpha,flap,cl_min", [(15.0, 30.0, 2.5), (25.0, 60.0, 4.0)])
def test_high_lift_is_far_inside_the_bound(alpha, flap, cl_min):
    # pre-registered: every |coefficient| / bound <= 0.2; measured 1/21 (CL 2.88) and 1/13
    # (CL 4.49, the worst legitimate case found)
    ac = _flapped()
    o = _run(ac, alpha=alpha, beta=0.0, convergence=True, controls={"flap": R(flap)})
    fb, mb, lb = coefficient_bounds(aircraft_to_avl(ac))
    assert float(o.values["CL"][0]) > cl_min
    lim = {"CL": fb, "CD": fb, "CY": fb, "CL_trefftz": fb, "CDi_trefftz": fb,
           "CY_trefftz": fb, "Cm": mb, "Cl": lb, "Cn": lb}
    worst = max(abs(float(o.values[k][0])) / b for k, b in lim.items())
    assert worst <= 0.2, worst


@needs_avl
@pytest.mark.parametrize("alpha", [30.0, 60.0])
def test_low_aspect_ratio_high_alpha_is_inside_the_bound(alpha):
    ac = _ac({"w": _rect(0, 1, c=4.0)}, S=8.0, b=2.0, c=4.0, mref=(1.0, 0, 0))
    o = _run(ac, alpha=alpha, beta=0.0)
    fb = coefficient_bounds(aircraft_to_avl(ac))[0]
    assert abs(float(o.values["CL_trefftz"][0])) <= 0.2 * fb


# ============================================================================ R4-3 / N1d
_N1D = ("N1d (medium): inside AVL's un-cored band (one COMPONENT, d <= 1e-3 c) overlapping sheets "
        "are regular only when their lattices coincide in projection; otherwise AVL returns "
        "garbage below the coefficient bound, flagged only avl.near_coincident_surfaces "
        "(half-span copy 1e-4 m, study off: CY +0.284 vs -0.100; duplicate with one extra "
        "section 1e-3 m, defaults: CY +37.9; misaligned nspan 1e-4 m: CY -0.24 / +128)")


@pytest.fixture(scope="module")
def single_fin():
    return _coeffs(_run(_fin_pair(0.0, second=False)))


@pytest.fixture(scope="module")
def single_fin_uniform():
    return _coeffs(_run(_fin_pair(0.0, second=False), options={"sspace": 0.0}))


@needs_avl
def test_aligned_half_span_pair_is_regular(single_fin_uniform):
    # separating variable (§18.2): the half fin with 12 uniform strips reproduces the lower
    # 12 of the full fin's 24 uniform strips, and the pair solves as one sheet
    o = _run(_fin_pair(1e-4, partial=True),
             options={"sspace": 0.0, "nspan_by_surface": {"fin2": 12}})
    ok, m = _regular(o, single_fin_uniform)
    assert ok, (m, single_fin_uniform)


@needs_avl
@pytest.mark.xfail(strict=True, raises=AssertionError, reason=_N1D)
def test_n1d_half_span_copy_1e4_study_off(single_fin):
    # the round-3 remaining gap (§17.1): must raise or be regular, a flag is not enough
    ok, m = _raised_or_regular(_attempt(_fin_pair(1e-4, partial=True)), single_fin)
    assert ok, (m, single_fin)


@needs_avl
@pytest.mark.xfail(strict=True, raises=AssertionError, reason=_N1D)
def test_n1d_half_span_copy_1e4_derivatives(single_fin):
    # derivatives are not bounded: CY_beta +19.7 vs -2.87, CY_r -174 vs +3.3 (study off)
    ref = _run(_fin_pair(0.0, second=False))
    r = _attempt(_fin_pair(1e-4, partial=True))
    if isinstance(r, SolverError):
        return
    for k in ("CY_beta", "Cl_beta", "Cn_beta", "CY_r"):
        a, b = float(r.values[k][0]), float(ref.values[k][0])
        assert math.copysign(1, a) == math.copysign(1, b) and abs(a - b) <= 0.5 * abs(b), (k, a, b)


@needs_avl
@pytest.mark.xfail(strict=True, raises=AssertionError, reason=_N1D)
@pytest.mark.parametrize("dy", [3e-4, 5e-4, 1e-3])
def test_n1d_duplicate_with_extra_section_default_settings(single_fin, dy):
    # a duplicated fin whose copy has one more section (z = 0.6): default lattice, study on
    ok, m = _raised_or_regular(_attempt(_fin_pair(dy, extra_section=0.6), convergence=True),
                               single_fin)
    assert ok, (m, single_fin)


@needs_avl
@pytest.mark.xfail(strict=True, raises=AssertionError, reason=_N1D)
@pytest.mark.parametrize("nspan2", [25, 28])
def test_n1d_full_span_pair_with_misaligned_lattice(single_fin, nspan2):
    # same spanwise extents, different strip count: "matching extents" does not separate
    r = _attempt(_fin_pair(1e-4), options={"nspan_by_surface": {"fin2": nspan2}})
    ok, m = _raised_or_regular(r, single_fin)
    assert ok, (m, single_fin)


@needs_avl
@pytest.mark.parametrize("dy", [1.5e-3, 2e-3, 1e-2])
def test_cored_band_extra_section_duplicate_is_regular(single_fin, dy):
    # control: beyond the 1e-3 c grouping distance the surfaces are separate COMPONENTs with
    # AVL's vortex core between them, and the misaligned duplicate is regular (CY -0.117)
    o = _run(_fin_pair(dy, extra_section=0.6), convergence=True)
    ok, m = _regular(o, single_fin)
    assert ok, (m, single_fin)


# ============================================================================ exception mapping
@needs_avl
@pytest.mark.parametrize("flagged", [False, True])
def test_bound_violation_maps_to_the_exact_exception(flagged):
    # R4-2: SolverInputError only when the geometry carries a near-coincident/near-plane flag,
    # exactly SolverError otherwise. A real record of a single fin (or of a flagged pair at
    # 0.05 m) with CYtot (the first value on its line; CY is bounded, CLtot is not: CL is
    # derived from CXtot/CZtot) replaced by 1e6 is normalised with the real case.
    import copy
    import re

    ac = _fin_pair(0.05) if flagged else _fin_pair(0.0, second=False)
    cap = {}
    orig = AvlAdapter.normalize

    def spy(self, raw, case):
        cap["raw"], cap["case"] = raw, case
        return orig(self, raw, case)

    AvlAdapter.normalize = spy
    try:
        _run(ac)
    finally:
        AvlAdapter.normalize = orig
    raw = copy.deepcopy(cap["raw"])
    rec = raw.payload["base"][0]
    new, n = re.subn(r"^(\s*)\S+(.*\|\s*CYtot)", r"\g<1>1.000000000000000E+06\2", rec["ft"],
                     count=1, flags=re.M)
    assert n == 1
    rec["ft"] = new
    with pytest.raises(SolverError, match="non-physical coefficients") as e:
        ADAPTER.normalize(raw, cap["case"])
    assert type(e.value) is (SolverInputError if flagged else SolverError)
