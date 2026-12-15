"""Regression tests for the implementer's fixes of the round-3 aero re-check (N1–N6).

See docs/modules/aero-adapters.md. Geometries are synthetic round-number test
configurations, not models of real aircraft.
"""

from __future__ import annotations

import math

import numpy as np
import pytest

pytest.importorskip("aerosandbox", reason="needs `uv sync --extra aero`")

from _verify_aero_common import DEG, aircraft, ctrl, fc, run, scalar, sec

from aeroforge.solvers.base import SolverError, SolverInputError

FOILS = {"n0012": {"naca": "0012"}, "n2412": {"naca": "2412"}}
COEF = ("CL", "CD", "CY", "Cl", "Cm", "Cn")


def _ac(wings, ref):
    if any(w["role"] == "main_wing" for w in wings.values()):
        return aircraft(wings, ref, FOILS)
    from aeroforge.model import Aircraft

    return Aircraft.model_validate({
        "schema_version": 1, "meta": {"name": "r3 fixes", "vehicle_class": "other",
                                      "data_status": "test_fixture"},
        "geometry": {"wings": wings, "reference": ref}, "airfoils": FOILS})


def _codes(out, status=None):
    return {f.code for f in out.flags if status is None or f.status == status}


def _native(method, ap, mref, alpha=4.0, **settings):
    from aeroforge.solvers.aero._asb import FlightCondition
    from aeroforge.solvers.registry import default_registry, execute

    return execute(default_registry().get(method), {"airplane": ap, "moment_ref_struct": mref},
                   {"conditions": [FlightCondition(velocity=40.0, alpha=alpha * DEG)],
                    **settings})


# ============================================================================== N1
def _fin(y_over_c):
    c = 0.9
    return _ac({"wing": {"role": "main_wing", "sections": [sec((0, 0, 0), 1), sec((0, 5, 0), 1)]},
                "fin": {"role": "vertical_tail", "symmetric": True,
                        "sections": [sec((4, y_over_c * c, 0), c),
                                     sec((4.2, y_over_c * c, 1.2), 0.7)]}},
               {"area": 10.0, "span": 10.0, "chord": 1.0, "moment_reference": [0.25, 0, 0]})


@pytest.mark.parametrize("y_over_c", [1.01e-6, 1e-3, 0.011, 0.049])
def test_n1_near_plane_mirrored_surface_is_rejected(y_over_c):
    """Beyond the in-plane tolerance (1e-6 c) and within 5 % c of y = 0: rejected as
    ambiguous, never silently doubled."""
    from aeroforge.solvers.aero.translate import aircraft_to_asb

    with pytest.raises(SolverInputError, match="nearly coincident copies") as e:
        aircraft_to_asb(_fin(y_over_c))
    assert "symmetric: false" in str(e.value)


def test_n1_rejection_boundary_and_in_plane_case():
    """Just beyond 5 % c the surface is mirrored as entered, with no warning; on the plane
    (|y| ≤ 1e-6 c, both ends) the mirror flag is ignored with a warning flag (R1, unchanged)."""
    from pydantic import ValidationError

    from aeroforge.solvers.aero.translate import FLAG_IN_PLANE_MIRROR, aircraft_to_asb

    tr = aircraft_to_asb(_fin(0.051))
    assert tr.airplane.wings[1].symmetric and tr.warnings == []
    # y = 0 exactly is rejected by the newer canonical model (feat/model-graph 934b878: "set
    # symmetric=false for a single fin") before it reaches the translation.
    try:
        _fin(0.0)
        in_plane = (0.0, 0.5e-6, 1e-6)
    except ValidationError as e:
        assert "symmetry plane" in str(e)
        in_plane = (0.5e-6, 1e-6)
    for y in in_plane:
        tr = aircraft_to_asb(_fin(y))
        assert not tr.airplane.wings[1].symmetric
        assert FLAG_IN_PLANE_MIRROR in {f.code for f in tr.flags}


# ============================================================================== N2
def _native_wing():
    import aerosandbox as asb

    af = asb.Airfoil("naca2412")
    xs = [asb.WingXSec(xyz_le=[0, 0, 0], chord=1.0, airfoil=af),
          asb.WingXSec(xyz_le=[0.2, 4.0, 0.2], chord=0.6, twist=-2.0, airfoil=af)]
    return asb.Airplane(name="n2", xyz_ref=[0.3, 0, 0],
                        wings=[asb.Wing(name="w", symmetric=True, xsecs=xs)],
                        s_ref=6.4, b_ref=8.0, c_ref=0.8)


def test_n2_adapter_version_and_fingerprint_in_settings_and_hash(monkeypatch):
    """The table settings carry the adapter version and an implementation fingerprint; changing
    any adapter method (here a VLM solver option that changes no input) changes inputs_hash
    for native AeroSandbox input."""
    from aeroforge.solvers.aero import _asb, asb3d
    from aeroforge.solvers.aero.database import build_aero_table

    kw = dict(alpha=[0.0, 0.05], beta=[0.0], mach=[0.1], damping=False,
              options={"spanwise_resolution": 4, "chordwise_resolution": 4})
    a = build_aero_table("asb.vlm", _native_wing(), **kw)
    b = build_aero_table("asb.vlm", _native_wing(), **kw)
    assert a["provenance"]["inputs_hash"] == b["provenance"]["inputs_hash"]
    assert f"adapter implementation v{_asb.ADAPTER_VERSION}" in a["provenance"]["notes"]
    fp0 = _asb.implementation_fingerprint(asb3d.AsbVlmAdapter())

    orig = asb3d.AsbVlmAdapter._geometry_flags

    def patched(self, deflected, case):  # behaviour-neutral but a different implementation
        return list(orig(self, deflected, case))

    monkeypatch.setattr(asb3d.AsbVlmAdapter, "_geometry_flags", patched)
    assert _asb.implementation_fingerprint(asb3d.AsbVlmAdapter()) != fp0
    c = build_aero_table("asb.vlm", _native_wing(), **kw)
    assert c["provenance"]["inputs_hash"] != a["provenance"]["inputs_hash"]


def test_n2_versions_are_reported_in_run_settings():
    from aeroforge.solvers.aero._asb import ADAPTER_VERSION
    from aeroforge.solvers.aero.translate import TRANSLATION_VERSION

    # adapter v4 (round 6), v5 (#81), v6 and v7 (#118), v8 (#275); translation #46: v4, #81
    # (hinge-axis deflection): v5
    assert ADAPTER_VERSION == 8 and TRANSLATION_VERSION == 5
    out = _native("asb.vlm", _native_wing(), [0.3, 0, 0],
                  options={"spanwise_resolution": 4, "chordwise_resolution": 4})
    assert out.settings["adapter_version"] == ADAPTER_VERSION
    assert len(out.settings["implementation"]) == 64


# ============================================================================== N3
_REF10 = {"area": 10.0, "span": 10.0, "chord": 1.0, "moment_reference": [0.25, 0.0, 0.0]}


def _dihedral_wing(mirrored, foil="n2412", dihedral=4.0, twist=0.0):
    g = dihedral * DEG
    tip = lambda s: (0.0, s * 5 * math.cos(g), 5 * math.sin(g))  # noqa: E731
    if mirrored:
        w = {"role": "main_wing", "sections": [sec((0, 0, 0), 1.0, twist, foil),
                                                sec(tip(1), 1.0, twist, foil)]}
    else:
        w = {"role": "main_wing", "symmetric": False,
             "sections": [sec(tip(-1), 1.0, twist, foil), sec((0, 0, 0), 1.0, twist, foil),
                          sec(tip(1), 1.0, twist, foil)]}
    return _ac({"wing": w}, _REF10)


def _vtail(mirrored, theta_deg=-2.0):
    g = 35 * DEG
    tip = lambda s: (4.3, s * 1.5 * math.cos(g), 1.5 * math.sin(g))  # noqa: E731
    t = theta_deg * DEG
    secs = ([sec((4, 0, 0), 1.0, t), sec(tip(1), 0.6, t)] if mirrored else
            [sec(tip(-1), 0.6, t), sec((4, 0, 0), 1.0, t), sec(tip(1), 0.6, t)])
    return _ac({"v": {"role": "other", "symmetric": mirrored, "sections": secs}},
               {"area": 1.6, "span": 2.46, "chord": 0.8, "moment_reference": [4.0, 0.0, 0.0]})


@pytest.mark.parametrize("method", ["asb.vlm", "asb.liftingline"])
@pytest.mark.parametrize("which", ["cambered dihedral", "twisted V-tail"])
def test_n3_mirrored_root_on_plane_equals_tip_to_tip_form(method, which):
    """Canonical mirrored surface rooted on y = 0 with dihedral and camber / root twist: solved
    tip to tip with the geometry module's joint, so it equals the surface entered tip to tip
    (all six coefficients, round-off) at two resolutions."""
    make = (lambda m: _dihedral_wing(m)) if which == "cambered dihedral" else _vtail
    for res in (6, 12):
        o = {"spanwise_resolution": res}
        if method == "asb.vlm":
            o["chordwise_resolution"] = 6
        a = run(method, make(True), [fc(alpha_deg=3.0, beta_deg=2.0)], options=o)
        b = run(method, make(False), [fc(alpha_deg=3.0, beta_deg=2.0)], options=o)
        for k in COEF:
            assert scalar(a.values, k) == pytest.approx(scalar(b.values, k), rel=1e-9,
                                                        abs=1e-12), (res, k)
        assert "asb.mirrored_root_overlap" not in _codes(a)


def test_n3_vlm_converges_monotonically_on_mirrored_cambered_root():
    """Cambered AR-10 wing, 4° dihedral: VLM CL decreases monotonically with shrinking steps at
    spanwise resolution 10 / 20 / 40 (it was erratic before: +7.8 % at 40)."""
    cl = [scalar(run("asb.vlm", _dihedral_wing(True), [fc(alpha_deg=3.0)],
                     options={"spanwise_resolution": r, "chordwise_resolution": 10}).values, "CL")
          for r in (10, 20, 40)]
    assert cl[0] > cl[1] > cl[2] and abs(cl[1] - cl[2]) < 0.6 * abs(cl[0] - cl[1])


@pytest.mark.parametrize("method", ["asb.vlm", "asb.liftingline"])
def test_n3_native_mirrored_root_overlap_is_flagged(method):
    """Native AeroSandbox input is solved as given: the overlapping mirrored root is flagged on
    all six coefficients; untwisted symmetric sections (no overlap) and tip-to-tip input are
    not."""
    import aerosandbox as asb

    def ap(foil, symmetric=True):
        g = 4 * DEG
        a = asb.Airfoil(foil)
        if symmetric:
            xs = [asb.WingXSec(xyz_le=[0, 0, 0], chord=1.0, airfoil=a),
                  asb.WingXSec(xyz_le=[0, 5 * math.cos(g), 5 * math.sin(g)], chord=1.0,
                               airfoil=a)]
        else:
            xs = [asb.WingXSec(xyz_le=[0, -5 * math.cos(g), 5 * math.sin(g)], chord=1.0,
                               airfoil=a),
                  asb.WingXSec(xyz_le=[0, 0, 0], chord=1.0, airfoil=a),
                  asb.WingXSec(xyz_le=[0, 5 * math.cos(g), 5 * math.sin(g)], chord=1.0,
                               airfoil=a)]
        return asb.Airplane(name="n3", xyz_ref=[0.25, 0, 0], s_ref=10.0, b_ref=10.0, c_ref=1.0,
                            wings=[asb.Wing(name="w", symmetric=symmetric, xsecs=xs)])

    o = {"options": {"spanwise_resolution": 4, "chordwise_resolution": 4}} if (
        method == "asb.vlm") else {}
    out = _native(method, ap("naca2412"), [0.25, 0, 0], **o)
    (f,) = [g for g in out.flags if g.code == "asb.mirrored_root_overlap"]
    assert f.status == "unvalidated" and set(f.quantities) == set(COEF)
    for other in (ap("naca0012"), ap("naca2412", symmetric=False)):
        assert "asb.mirrored_root_overlap" not in _codes(_native(method, other, [0.25, 0, 0],
                                                                 **o))


def test_n3_aerobuildup_root_sliver_flag():
    """AeroBuildup re-mirrors every wing, so the root-area sliver of a twisted dihedral root
    (¼ c_r² |sin θ| tan Γ / A_half) is flagged above 0.1 %: the −2° V-tail (0.51 %) is, the
    untwisted cambered wing (0) is not."""
    from aeroforge.solvers.aero.asb3d import (
        FLAG_AB_ROOT_SLIVER,
        root_sliver_estimate,
        root_sliver_flag,
    )
    from aeroforge.solvers.aero.translate import aircraft_to_asb

    w = aircraft_to_asb(_vtail(True)).airplane.wings[0]
    a_half = 0.5 * (1.0 + 0.6) * 1.5  # trapezoid, y–z arc length 1.5 m
    expected = 0.25 * math.sin(2 * DEG) * math.tan(35 * DEG) / a_half
    # AeroSandbox's sectional area uses the twisted sections' projected chords: 3e-6 relative
    assert root_sliver_estimate(w) == pytest.approx(expected, rel=1e-5)
    assert 0.004 < expected < 0.006
    out = run("asb.aerobuildup", _vtail(True), [fc(alpha_deg=4.0)])
    assert FLAG_AB_ROOT_SLIVER in _codes(out, "unvalidated")
    assert root_sliver_flag(aircraft_to_asb(_dihedral_wing(True)).airplane) is None
    out = run("asb.aerobuildup", _dihedral_wing(True), [fc(alpha_deg=4.0)])
    assert FLAG_AB_ROOT_SLIVER not in _codes(out)


# ============================================================================== N5
def _winglet():
    """Mirrored flat wing (chord 1.2 → 0.8, NACA 2412, twist 0 → −2°) with a 75° winglet 0.8 m
    long (chord 0.8 → 0.4, twist −2°): one kink, κ = 75°, θ = −2° at the joint."""
    g = 75 * DEG
    w = {"role": "main_wing", "sections": [
        sec((0, 0, 0), 1.2, 0.0, "n2412"), sec((0.3, 5, 0), 0.8, -2 * DEG, "n2412"),
        sec((0.6, 5 + 0.8 * math.cos(g), 0.8 * math.sin(g)), 0.4, -2 * DEG, "n2412")]}
    return _ac({"w": w}, {"area": 10.0, "span": 10.4, "chord": 1.0,
                          "moment_reference": [0.3, 0.0, 0.0]})


def test_n5_kink_xsec_is_the_geometry_mitre_section():
    """tan θ' = s tan θ, c' = c √(cos²θ + s² sin²θ) with s = 1/cos(κ/2); ends unchanged."""
    from aeroforge.solvers.aero.translate import aircraft_to_asb

    w = aircraft_to_asb(_winglet()).airplane.wings[0]
    s = 1.0 / math.cos(37.5 * DEG)
    th = -2 * DEG
    assert w.xsecs[1].twist == pytest.approx(math.degrees(math.atan(s * math.tan(th))), abs=1e-12)
    assert w.xsecs[1].chord == pytest.approx(
        0.8 * math.sqrt(math.cos(th) ** 2 + (s * math.sin(th)) ** 2), abs=1e-12)
    assert (w.xsecs[0].twist, w.xsecs[0].chord) == (0.0, 1.2)
    assert w.xsecs[2].twist == pytest.approx(-2.0, abs=1e-12) and w.xsecs[2].chord == 0.4


@pytest.mark.parametrize("method,camber", [("asb.vlm", True), ("asb.liftingline", False)])
def test_n5_solver_stations_use_panel_frame_sections(method, camber):
    """The VLM / LiftingLine stations: AeroSandbox's count, every station inside a panel
    interpolated from the panel-frame sections (no leak of the mitre twist into the panels), the
    mitre section at the kink. Round 5 (Q6, intended change): the stations next to the kink
    are no longer AeroSandbox's cosine stations minus those inside the trim length; a wedge strip
    and a strip-width floor keep every strip at least half the collocation offset wide."""
    from aeroforge.solvers.aero import asb3d
    from aeroforge.solvers.aero._asb import AsbCase
    from aeroforge.solvers.aero.translate import TRANSLATION_VERSION, aircraft_to_asb

    tr = aircraft_to_asb(_winglet())
    ap = tr.airplane
    ad = asb3d.AsbVlmAdapter() if method == "asb.vlm" else asb3d.AsbLiftingLineAdapter()
    case = AsbCase(airplane=ap, reference=tr.reference, conditions=[],
                   options={**ad.default_options(), "spanwise_resolution": 8},
                   translation_version=TRANSLATION_VERSION)
    ap_s, opts = ad._solver_input(ap, case)
    assert opts["spanwise_resolution"] == 1
    st = ap_s.wings[0].xsecs
    src = ap.wings[0].xsecs
    vals = asb3d.canonical_panel_values(ap.wings[0])
    tw = [float(x.twist) for x in st]
    k = next(i for i, x in enumerate(st) if np.allclose(x.xyz_le, src[1].xyz_le))
    assert len(st) == 17 and k == 8  # 8 strips per panel, as AeroSandbox's subdivision
    assert all(-2.0 - 1e-12 <= t <= 1e-12 for t in tw[:k])
    assert all(t == pytest.approx(-2.0, abs=1e-12) for t in tw[k + 1:])
    assert tw[k] < -2.0 - 0.5  # mitre: θ' = −2.52°
    for lo, hi, i0 in ((0, k, 0), (k + 1, len(st), 1)):  # panel-frame interpolation
        le_a, le_b = (np.asarray(src[j].xyz_le, float) for j in (i0, i0 + 1))
        for x in st[lo:hi]:
            t = float(np.linalg.norm(np.asarray(x.xyz_le, float) - le_a)
                      / np.linalg.norm(le_b - le_a))
            (ta, ca), (tb, cb) = vals[i0], vals[i0 + 1]
            assert (x.twist, x.chord) == pytest.approx((ta + t * (tb - ta), ca + t * (cb - ca)),
                                                       abs=1e-9)
    y = [float(np.hypot(*np.asarray(x.xyz_le, float)[1:])) for x in st]
    assert bool(np.all(np.diff(y) > 0.0))


def test_n5_vlm_winglet_converges():
    """VLM CL of the twisted winglet at spanwise resolution 8 / 16 / 32: monotone with shrinking
    steps (the leak gave −5 % at 8 in the round-3 measurement)."""
    cl = [scalar(run("asb.vlm", _winglet(), [fc(alpha_deg=4.0)],
                     options={"spanwise_resolution": r, "chordwise_resolution": 8}).values, "CL")
          for r in (8, 16, 32)]
    assert cl[0] > cl[1] > cl[2] and abs(cl[1] - cl[2]) < abs(cl[0] - cl[1])


def test_n5_aerobuildup_uses_the_mitre_section():
    """AeroBuildup reads the kink xsec as entered: equal to the native run of the translated
    airplane (mitre at the kink) to round-off."""
    from aeroforge.solvers.aero.translate import aircraft_to_asb

    tr = aircraft_to_asb(_winglet())
    a = run("asb.aerobuildup", _winglet(), [fc(alpha_deg=4.0)])
    b = _native("asb.aerobuildup", tr.airplane, list(tr.reference.moment_ref_struct))
    for k in COEF:
        assert scalar(a.values, k) == pytest.approx(scalar(b.values, k), rel=1e-12, abs=1e-14)


# ============================================================================== N4
def _swept(sweep_deg):
    w = {"role": "main_wing", "sections": [
        sec((0, 0, 0), 1.0), sec((5 * math.tan(sweep_deg * DEG), 5, 0), 1.0)]}
    return _ac({"wing": w}, _REF10)


@pytest.mark.parametrize(("sweep", "flagged"), [(0.0, False), (1.0, False), (2.0, True),
                                                (30.0, True)])
def test_n4_liftingline_swept_flag_threshold(sweep, flagged):
    """Quarter-chord sweep above 1.5° → LiftingLine flagged unvalidated (CL, CD, Cl, Cm, Cn
    plus CY); VLM and AeroBuildup are not."""
    from aeroforge.solvers.aero.asb3d import FLAG_LL_SWEPT

    out = run("asb.liftingline", _swept(sweep), [fc(alpha_deg=4.0)])
    assert (FLAG_LL_SWEPT in _codes(out, "unvalidated")) is flagged
    assert out.unvalidated is flagged
    if sweep == 30.0:
        for m in ("asb.vlm", "asb.aerobuildup"):
            o = {"spanwise_resolution": 8, "chordwise_resolution": 4} if m == "asb.vlm" else {}
            assert FLAG_LL_SWEPT not in _codes(run(m, _swept(sweep), [fc(alpha_deg=4.0)],
                                                   options=o))


def test_n4_threshold_is_where_convergence_fails():
    """The study behind the 1.5° limit: at 1° sweep the res-8 vs res-32 CL difference is still
    within 2 % (the unswept wing's own difference is 1.6 %); at 5° it is not."""
    def d(sw):
        a, b = (scalar(run("asb.liftingline", _swept(sw), [fc(alpha_deg=4.0)],
                           options={"spanwise_resolution": r}).values, "CL") for r in (8, 32))
        return abs(a / b - 1)

    assert d(1.0) <= 0.02 and d(5.0) > 0.02


# ============================================================================== N6
def _band_model(d_over_ce):
    """Geometry K of the band study (the round-3 reviewer's): tapered NACA 2412 wing, flap
    η 0.10–0.35 (outboard-edge local chord c_e = 1.185 m), flat tail at x = 6 m, z = d c_e."""
    ce = 1.5 - 0.9 * 0.35
    w = {"role": "main_wing", "sections": [sec((0, 0, 0), 1.5, 0.0, "n2412"),
                                            sec((0, 6, 0), 0.6, -2 * DEG, "n2412")],
         "control_surfaces": {"flp": ctrl("flap", 0.25, 0.10, 0.35)}}
    t = {"role": "horizontal_tail", "sections": [sec((6.0, 0, d_over_ce * ce), 0.7),
                                                 sec((6.0, 3.0, d_over_ce * ce), 0.7)]}
    return _ac({"wing": w, "htail": t}, {"area": 12.6, "span": 12.0, "chord": 1.1,
                                          "moment_reference": [0.6, 0.0, 0.0]})


def _dcm(d, res):
    c, o = [fc(alpha_deg=2.0)], {"spanwise_resolution": res}
    b = run("asb.liftingline", _band_model(d), c, options=o)
    f = run("asb.liftingline", _band_model(d), c, options=o, controls={"flap": 5 * DEG})
    return scalar(f.values, "Cm") - scalar(b.values, "Cm"), f


def test_n6_first_unflagged_offset_meets_the_criterion():
    """The widened band (0.75 × the local chord at the leg origin) leaves the first unflagged
    offset of geometry K at 0.9 c_e (inboard leg chord 1.41 m: band 0.892 c_e). There the
    round-2 criterion holds: |ΔCm(16) − ΔCm(64)| ≤ 2 × the same error at 1 c_e."""
    from aeroforge.solvers.aero.asb3d import FLAG_COPLANAR_WAKE

    assert FLAG_COPLANAR_WAKE not in _codes(_dcm(0.9, 8)[1])
    assert FLAG_COPLANAR_WAKE in _codes(_dcm(0.88, 8)[1])
    e = {}
    for d in (0.9, 1.0):
        v16, v64 = _dcm(d, 16)[0], _dcm(d, 64)[0]
        e[d] = abs(v16 - v64) / abs(v64)
    assert e[0.9] <= 2 * e[1.0], e


# ============================================================================== D12
# AVL/XFOIL round-2 verification D12: AeroSandbox VLM on cambered wings.
_DZ = math.tan(3 * DEG)
#: the verifier's reference (tests/aero_canonical ``conventional`` on verify/avl-xfoil-r2)
_D12_REF = {"area": 13.017840497972973, "span": 10.013723459979209,
            "chord": 1.323076923076923, "moment_reference": [0.25, 0.0, 0.0]}


def _d12_native(foil="naca2412"):
    """The D12 wing as native AeroSandbox input: mirrored, rectangular (chord 1.3 m), 3°
    dihedral, root on y = 0 (the re-check N3 overlap when cambered)."""
    import aerosandbox as asb

    af = asb.Airfoil(foil)
    pts = [(0, 0, 0), (0, 2.5, 2.5 * _DZ), (0, 5, 5 * _DZ)]
    r = _D12_REF
    return asb.Airplane(name="d12", xyz_ref=r["moment_reference"], s_ref=r["area"],
                        b_ref=r["span"], c_ref=r["chord"],
                        wings=[asb.Wing(name="w", symmetric=True, xsecs=[
                            asb.WingXSec(xyz_le=list(p), chord=1.3, airfoil=af) for p in pts])])


def _d12_canonical(foil="n2412"):
    return _ac({"wing": {"role": "main_wing", "sections": [
        sec((0, 0, 0), 1.3, 0.0, foil), sec((0, 2.5, 2.5 * _DZ), 1.3, 0.0, foil),
        sec((0, 5, 5 * _DZ), 1.3, 0.0, foil)]}},
        _D12_REF)


def _d12_settings(n):
    from aeroforge.solvers.aero._asb import FlightCondition

    return {"conditions": [FlightCondition(velocity=30.0, alpha=2 * DEG)],
            "options": {"spanwise_resolution": n, "chordwise_resolution": n}}


@pytest.mark.slow
def test_d12_native_overlapping_root_on_a_fine_lattice_is_not_returned():
    """Reproduction on native AeroSandbox input (the canonical model is unfolded by N3, so
    native input is where the overlap can still reach the solver): before the D12 fix the
    adapter returned CL 628.7 at n = 26 per direction with no warning (717f4bf, re-measured);
    the non-physical guard now raises SolverError."""
    from aeroforge.solvers.registry import default_registry, execute

    with pytest.raises(SolverError, match="non-physical"):
        execute(default_registry().get("asb.vlm"),
                {"airplane": _d12_native(), "moment_ref_struct": [0.25, 0, 0]}, _d12_settings(26))


@pytest.mark.slow
def test_d12_ill_conditioned_lattice_is_flagged(monkeypatch):
    """With the non-physical guard disabled, the same run carries the condition flag (κ₁ 9.6e5;
    regular lattices ≤ 5.7e4)."""
    from aeroforge.solvers.aero import asb3d
    from aeroforge.solvers.registry import default_registry, execute

    monkeypatch.setattr(asb3d, "NONPHYSICAL_CF_FACTOR", math.inf)
    out = execute(default_registry().get("asb.vlm"),
                  {"airplane": _d12_native(), "moment_ref_struct": [0.25, 0, 0]},
                  _d12_settings(26))
    (f,) = [g for g in out.flags if g.code == asb3d.FLAG_LATTICE]
    assert f.status == "unvalidated" and out.unvalidated


@pytest.mark.slow
def test_d12_canonical_wing_converges_and_is_well_conditioned():
    """The verifier's D12 wing (canonical model, unfolded tip to tip by N3) converges
    monotonically with shrinking steps under n × n refinement and is never ill-conditioned.
    Before (717f4bf, re-measured): CL 0.329 / 628.7 / 8844 at n = 16 / 26 / 32, no warning.
    With the default camber_normals='collocation' (adapter v7) the sequence falls (0.33139 /
    0.33032 / 0.33010); with 'panel_mean' it rose, from its first-order chordwise error."""
    from aeroforge.solvers.aero.asb3d import FLAG_LATTICE
    from aeroforge.solvers.registry import default_registry, execute

    cl = []
    for n in (16, 26, 32):
        out = execute(default_registry().get("asb.vlm"), _d12_canonical(), _d12_settings(n))
        assert FLAG_LATTICE not in _codes(out)
        cl.append(scalar(out.values, "CL"))
    d = np.diff(cl)
    assert d[0] * d[1] > 0.0 and abs(d[1]) < abs(d[0]) and max(cl) < 0.34, cl


def test_d12_regular_configurations_are_not_flagged_ill_conditioned():
    from _verify_aero_common import conventional

    from aeroforge.solvers.aero.asb3d import FLAG_LATTICE

    for model in (conventional(), _d12_canonical(), _winglet()):
        out = run("asb.vlm", model, [fc(alpha_deg=4.0)])
        assert FLAG_LATTICE not in _codes(out)


def test_d12_physical_guard():
    from aeroforge.solvers.aero.asb3d import check_physical

    ok = {"CL": 0.5, "CD": 0.02, "CY": 0.0, "Cl": 0.0, "Cm": -0.1, "Cn": 0.0}
    check_physical(ok, 16.0, 16.0, "asb.vlm")
    for bad in ({**ok, "CL": 13.0}, {**ok, "CD": -20.0}, {**ok, "Cm": math.nan}):
        with pytest.raises(SolverError):
            check_physical(bad, 16.0, 16.0, "asb.vlm")


def _flat_ar10(foil):
    import aerosandbox as asb

    af = asb.Airfoil(foil)
    xs = [asb.WingXSec(xyz_le=[0, y, 0], chord=1.0, airfoil=af) for y in (-5, 0, 5)]
    return asb.Airplane(wings=[asb.Wing(symmetric=False, xsecs=xs)], s_ref=10, b_ref=10,
                        c_ref=1, xyz_ref=[0.25, 0, 0])


@pytest.mark.parametrize("nc", [8, 16])
def test_d12_camber_estimate_matches_an_exact_re_solve(nc):
    """Independent check of the root cause and of the estimate: AeroSandbox's own lattice and
    kernel, re-solved with every normal from the camber slope at the collocation point. The
    slope is the NACA 2412 mean line's, the curve AeroSandbox generated the section from. The
    re-solved CL is within 0.1 % of CL_asb + the adapter's two first-order estimates: the
    discretisation error against the meshed mid-point camber (``dCL``) and the difference from
    that camber to the mean line (``dCL_camber_def``, #118 review). Both are zero for a
    symmetric airfoil."""
    import aerosandbox as asb
    from aerosandbox.aerodynamics.aero_3D.singularities.uniform_strength_horseshoe_singularities import (
        calculate_induced_velocity_horseshoe,
    )

    from aeroforge.solvers.aero.asb3d import lattice_diagnostics

    v = asb.VortexLatticeMethod(airplane=_flat_ar10("naca2412"),
                                op_point=asb.OperatingPoint(velocity=1, alpha=2),
                                spanwise_resolution=8, chordwise_resolution=nc)
    cl_asb = float(v.run()["CL"])
    diag = lattice_diagnostics(v, 10.0, 1.0)
    est = diag["dCL"] + diag["dCL_camber_def"]
    c, lv, rv = v.collocation_points, v.left_vortex_vertices, v.right_vortex_vertices
    u, vv, ww = calculate_induced_velocity_horseshoe(
        x_field=c[:, :1], y_field=c[:, 1:2], z_field=c[:, 2:],
        x_left=lv[None, :, 0], y_left=lv[None, :, 1], z_left=lv[None, :, 2],
        x_right=rv[None, :, 0], y_right=rv[None, :, 1], z_right=rv[None, :, 2],
        trailing_vortex_direction=np.array([1.0, 0, 0]), gamma=1.0, vortex_core_radius=1e-8)
    m, p, x = 0.02, 0.4, c[:, 0]  # chord 1 m, LE at x = 0, flat untwisted wing
    slope = np.where(x <= p, 2 * m / p**2 * (p - x), 2 * m / (1 - p) ** 2 * (p - x))
    n = np.column_stack([-slope, np.zeros_like(slope), np.ones_like(slope)])
    n /= np.linalg.norm(n, axis=1)[:, None]
    vinf = np.array([math.cos(2 * DEG), 0.0, math.sin(2 * DEG)])
    g = np.linalg.solve(u * n[:, :1] + vv * n[:, 1:2] + ww * n[:, 2:], -(n @ vinf))
    cl_exact = 2 * float(np.sum(g * (rv[:, 1] - lv[:, 1]))) / 10.0
    assert abs(cl_asb + est - cl_exact) <= 1e-3 * cl_exact, (cl_asb, est, cl_exact)
    assert diag["dCL"] > 0.02 * cl_asb  # the error is real: ≥ 2 % at 8 and 16 chordwise panels
    v0 = asb.VortexLatticeMethod(airplane=_flat_ar10("naca0012"),
                                 op_point=asb.OperatingPoint(velocity=1, alpha=2),
                                 spanwise_resolution=8, chordwise_resolution=nc)
    v0.run()
    d0 = lattice_diagnostics(v0, 10.0, 1.0)
    assert d0["dCL"] == 0.0 and d0["dCL_camber_def"] == 0.0


def test_d12_camber_discretisation_flag_and_first_order_decay():
    """Cambered wing at the default chordwise resolution 10: flagged (unvalidated) with the
    estimate in the message; the uncambered wing is not flagged. The discretisation estimate,
    taken against the camber the lattice meshes (AeroSandbox's mid-point camber), itself
    halves per chordwise doubling and tends to zero (first order; it was taken against the NACA
    mean line before the #118 review and tended to about −1 % instead), while the
    camber-definition difference to the mean line stays (−0.88 … −0.87 % of CL). At 128 panels
    the discretisation flag is not raised again; the definition flag is, because the total
    difference to the mean-line result exceeds 1 % of CL, and it names
    camber_normals='collocation', not refinement. Measured (spanwise 4): CL 0.34738 / 0.35876 /
    0.36442 / 0.36744 / 0.37007, dCL +0.02227 / +0.01073 / +0.00504 / +0.00202 / −0.00054,
    dCL_camber_def −0.00313 … −0.00323 at 8 … 128 panels."""
    from aeroforge.solvers.aero import asb3d

    def est(nc, foil="n2412"):  # AeroSandbox's rule (the default before adapter v7, #118)
        out = run("asb.vlm", _d12_canonical(foil), [fc(alpha_deg=2.0)],
                  options={"spanwise_resolution": 4, "chordwise_resolution": nc,
                           "camber_normals": "panel_mean"})
        return out

    out = est(10)
    (f,) = [g for g in out.flags if g.code == asb3d.FLAG_CAMBER_BC]
    assert f.status == "unvalidated" and "ΔCL +" in f.message
    assert asb3d.FLAG_CAMBER_BC not in _codes(est(10, "n0012"))
    import aerosandbox as asb

    d, dd, cl, fl = [], [], [], []
    for nc in (8, 16, 32, 64, 128):
        v = asb.VortexLatticeMethod(airplane=_flat_ar10("naca2412"),
                                    op_point=asb.OperatingPoint(velocity=1, alpha=2),
                                    spanwise_resolution=4, chordwise_resolution=nc)
        cl.append(float(v.run()["CL"]))
        diag = asb3d.lattice_diagnostics(v, 10.0, 1.0)
        d.append(diag["dCL"])
        dd.append(diag["dCL_camber_def"])
        fl.append(asb3d.lattice_flags(diag, cl[-1], "asb.vlm"))
    r = [d[i] / d[i + 1] for i in range(3)]
    assert all(1.9 < x < 2.6 for x in r), (r, d)  # the estimate itself: 2.08, 2.13, 2.50
    assert abs(d[4]) < 0.002 * cl[4], d  # → 0: −0.15 % of CL at 128 panels
    assert all(-0.0095 < x / c < -0.0085 for x, c in zip(dd, cl, strict=True)), dd
    codes = [[f.code for f in x] for x in fl]
    assert codes[:3] == [[asb3d.FLAG_CAMBER_BC]] * 3 and codes[3] == []
    assert codes[4] == [asb3d.FLAG_CAMBER_DEF]  # no refinement re-flag at 128 panels
    assert "camber_normals='collocation'" in fl[4][0].message
    # the two estimates together reach the mean-line result (CL 0.36630 at 128 panels)
    assert abs(cl[4] + d[4] + dd[4] - 0.36630) < 2e-4
