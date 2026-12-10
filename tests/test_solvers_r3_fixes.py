"""Regression tests for the implementer's fixes of the round-3 aero re-check (N1–N6).

See validation/reports/aero-adapters-verification.md, "Implementer resolution of the round-3
re-check", and docs/modules/aero-adapters.md. Geometries are synthetic round-number test
configurations, not models of real aircraft.
"""

from __future__ import annotations

import math

import numpy as np
import pytest

pytest.importorskip("aerosandbox", reason="needs `uv sync --extra aero`")

from _verify_aero_common import DEG, aircraft, ctrl, fc, run, scalar, sec

from aeroforge.solvers.base import SolverInputError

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

    assert ADAPTER_VERSION == 2 and TRANSLATION_VERSION == 3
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
    """The VLM / LiftingLine stations: AeroSandbox's own count and cosine spacing, but every
    station inside a panel interpolated from the panel-frame sections (no leak of the mitre
    twist into the panels), the mitre section at the kink, nothing inside the trim length."""
    import aerosandbox as asb
    import aerosandbox.numpy as anp

    from aeroforge.solvers.aero import asb3d
    from aeroforge.solvers.aero._asb import AsbCase
    from aeroforge.solvers.aero.translate import TRANSLATION_VERSION, aircraft_to_asb

    tr = aircraft_to_asb(_winglet())
    ap = tr.airplane
    ad = asb3d.AsbVlmAdapter() if method == "asb.vlm" else asb3d.AsbLiftingLineAdapter()
    case = AsbCase(airplane=ap, reference=tr.reference, conditions=[],
                   options={"spanwise_resolution": 8}, translation_version=TRANSLATION_VERSION)
    ap_s, opts = ad._solver_input(ap, case)
    assert opts["spanwise_resolution"] == 1
    st = ap_s.wings[0].xsecs
    tw = [float(x.twist) for x in st]
    k = next(i for i, x in enumerate(st) if abs(x.twist - ap.wings[0].xsecs[1].twist) < 1e-12
             and np.allclose(x.xyz_le, ap.wings[0].xsecs[1].xyz_le))
    # inboard panel: twist 0 → −2° linear in the panel's own subdivision; winglet: −2° flat
    assert all(-2.0 - 1e-12 <= t <= 1e-12 for t in tw[:k])
    assert all(t == pytest.approx(-2.0, abs=1e-12) for t in tw[k + 1:])
    assert tw[k] < -2.0 - 0.5  # mitre: θ' = −2.52°
    # the panel-frame reference subdivision, minus the stations dropped next to the kink
    base = asb.Wing(symmetric=True, xsecs=[
        asb.WingXSec(xyz_le=x.xyz_le, chord=c, twist=t, airfoil=x.airfoil)
        for x, (t, c) in zip(ap.wings[0].xsecs, asb3d.canonical_panel_values(ap.wings[0]),
                             strict=True)]).subdivide_sections(8, anp.cosspace)
    assert len(base.xsecs) == 17
    s = 1.0 / math.cos(37.5 * DEG)
    trim = asb3d.kink_trim_length(0.8, -2.0, s, ap.wings[0].xsecs[1].airfoil if camber else None)
    le_k = np.asarray(ap.wings[0].xsecs[1].xyz_le, float)
    kept = [x for j, x in enumerate(base.xsecs) if j == 8 or
            math.hypot(*(np.asarray(x.xyz_le, float) - le_k)[1:]) >= trim]
    assert len(st) == len(kept) and len(kept) >= 15
    for a, b in zip(st, kept, strict=True):
        assert np.allclose(a.xyz_le, b.xyz_le, atol=1e-12)
        if b is not base.xsecs[8]:
            assert (a.twist, a.chord) == pytest.approx((b.twist, b.chord), abs=1e-12)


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
