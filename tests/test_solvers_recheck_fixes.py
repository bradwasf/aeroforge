"""Regression tests for the re-check defects R1–R6 of the aero adapters (fix round 2).

R1  a mirrored surface lying in y = 0 is translated unmirrored, not analysed twice;
R2  mixed-channel commands on one surface flag the profile-drag-dependent quantities;
R3  AeroBuildup analyses mirror-image explicit halves as a mirrored wing, flags the rest;
R4  the LiftingLine coplanar-wake band follows the deflected surface's chord;
R5  the missing-section-moment flag follows the mirrored pair's parity;
R6  table provenance keeps every block's flag quantities.

Expected values come from symmetry (identical AeroSandbox geometry → identical floating-point
results) or from the derivations in docs/modules/aero-adapters.md, cited per test.
Geometries are synthetic round-number configurations, not real aircraft.
"""

from __future__ import annotations

import math
from types import SimpleNamespace

import pytest

pytest.importorskip("aerosandbox", reason="needs `uv sync --extra aero`")

from _verify_aero_common import DEG, REF, aircraft, conventional, ctrl, fc, run, scalar, sec

from aeroforge.solvers.base import SolverInputError

KEYS = ("CL", "CD", "CY", "Cl", "Cm", "Cn")
METHODS = ("asb.aerobuildup", "asb.liftingline")
WING = {"role": "main_wing", "sections": [sec((0, 0, 0), 1), sec((0, 5, 0), 1)]}


def _codes(out):
    return {f.code for f in out.flags}


def _flag(out, code):
    (f,) = [f for f in out.flags if f.code == code]
    return f


# ---- R1 ---------------------------------------------------------------------------------------
def _centre_fin(symmetric: bool, y: float = 0.0):
    fin = {"role": "vertical_tail", "symmetric": symmetric,
           "sections": [sec((4, y, 0), 0.9), sec((4.2, y, 1.2), 0.7)],
           "control_surfaces": {"r": ctrl("rudder", 0.3, 0.0, 1.0)}}
    return aircraft({"wing": WING, "fin": fin}, REF)


def _model_rejects(make) -> bool:
    """The canonical model on feat/model-graph (934b878 onward) rejects a mirrored surface
    whose leading edges are all exactly on y = 0 at validation ("set symmetric=false for a
    single fin"); the model on this branch does not. Either way the fin is never doubled."""
    from pydantic import ValidationError

    try:
        make()
    except ValidationError as e:
        assert "symmetry plane" in str(e)
        return True
    return False


# y = 0 exactly (rejected by the newer model layer, else handled by the translation) and a fin
# inside the translation's in-plane tolerance (0.5e-6 × chord: always reaches the translation).
@pytest.mark.parametrize("y", [0.0, 0.45e-6])
@pytest.mark.parametrize("method", METHODS)
def test_centre_line_fin_same_with_symmetric_true_or_false(method, y):
    """A single centre-line fin is one fin whatever its ``symmetric`` flag: with the flag
    ignored for an in-plane surface both models translate to the same AeroSandbox airplane, so
    base forces under sideslip and rudder increments agree to round-off (1e-12 relative)."""
    from aeroforge.solvers.aero.asb3d import FLAG_LL_LOW_AR, FLAG_LL_SWEPT
    from aeroforge.solvers.aero.translate import FLAG_IN_PLANE_MIRROR

    if _model_rejects(lambda: _centre_fin(True, y)):
        return
    c = [fc(alpha_deg=2, beta_deg=2)]
    out = {}
    for sym in (True, False):
        ac = _centre_fin(sym, y)
        b, d = run(method, ac, c), run(method, ac, c, controls={"rudder": 5 * DEG})
        out[sym] = ({k: scalar(b, k) for k in KEYS}, {k: scalar(d, k) - scalar(b, k) for k in KEYS},
                    b)
    for k in KEYS:
        assert out[True][0][k] == pytest.approx(out[False][0][k], rel=1e-12, abs=1e-15), k
        assert out[True][1][k] == pytest.approx(out[False][1][k], rel=1e-12, abs=1e-15), k
    assert out[True][1]["Cn"] < 0 and out[True][1]["CY"] > 0
    flagged = out[True][2]
    f = _flag(flagged, FLAG_IN_PLANE_MIRROR)
    assert f.status == "warning"
    # The fin's quarter-chord line is swept 7.1°, so LiftingLine also flags it unvalidated for
    # the swept-surface non-convergence (round-3 N4); the in-plane flag itself stays a warning.
    unval = {g.code for g in flagged.flags if g.status == "unvalidated"}
    # Implementer update (round 5, F-R5-1, intended change): the fin is a free surface of
    # aspect ratio below 2.77, so LiftingLine also carries asb.liftingline_low_aspect_ratio.
    assert unval == ({FLAG_LL_SWEPT, FLAG_LL_LOW_AR} if method == "asb.liftingline" else set())
    assert flagged.unvalidated == bool(unval)
    assert any("symmetric=True ignored" in w for w in flagged.warnings)
    assert FLAG_IN_PLANE_MIRROR not in _codes(out[False][2])


def test_partly_in_plane_mirrored_surface_raises():
    """A mirrored surface running up the centre-line and then outboard: mirroring would double
    the in-plane panel and keep the outboard one — ambiguous, so it is rejected."""
    s = {"role": "other", "symmetric": True,
         "sections": [sec((4, 0, 0), 0.8), sec((4.1, 0, 1.0), 0.8), sec((4.2, 1.5, 1.0), 0.6)]}
    # Since PR #18 (canonical model) the model itself refuses this surface, before any adapter
    # runs; the adapter's own check ("lie in the plane of symmetry") stays as a second guard.
    from pydantic import ValidationError

    with pytest.raises(ValidationError, match="panel in the symmetry plane"):
        aircraft({"wing": WING, "s": s}, REF)


def test_mirroring_rejects_a_half_crossing_the_plane():
    """The canonical model already rejects y_LE < 0 on mirrored surfaces; the translation
    checks it again for model views that bypass validation."""
    from aeroforge.solvers.aero.translate import mirroring

    w = SimpleNamespace(symmetric=True, sections=[
        SimpleNamespace(leading_edge=(0, -1.0, 0), chord=1.0),
        SimpleNamespace(leading_edge=(0, 5.0, 0), chord=1.0)])
    with pytest.raises(SolverInputError, match="crosses the plane"):
        mirroring("w", w, [], [])


def test_wing_rooted_on_the_plane_is_mirrored_without_warning():
    from aeroforge.solvers.aero.translate import aircraft_to_asb

    tr = aircraft_to_asb(conventional(twin_fins=True))
    assert all(w.symmetric for w in tr.airplane.wings)
    assert not tr.flags
    assert not any("plane of symmetry" in w for w in tr.warnings)


def test_mirrored_surface_close_to_the_plane_is_rejected():
    """Fin 1 cm off the centre-line (1.1 % of its 0.9 m chord): its mirror image nearly
    coincides with it. Round 2 translated it as entered with a warning; the round-3 fix (N1)
    rejects it as ambiguous, since the doubled fin is almost certainly not what was meant."""
    from aeroforge.solvers.aero.translate import aircraft_to_asb

    fin = {"role": "vertical_tail", "symmetric": True,
           "sections": [sec((4, 0.01, 0), 0.9), sec((4.2, 0.01, 1.2), 0.7)]}
    with pytest.raises(SolverInputError, match="nearly coincident"):
        aircraft_to_asb(aircraft({"wing": WING, "fin": fin}, REF))


# ---- R2 ---------------------------------------------------------------------------------------
def _elevon_wing(z_root=0.0):
    return aircraft({"wing": {
        "role": "main_wing", "sections": [sec((0, 0, z_root), 1.0), sec((0, 4, z_root), 1.0)],
        "control_surfaces": {"ev": ctrl("elevon", 0.25, 0.5, 0.95)}}},
        {"area": 8.0, "span": 8.0, "chord": 1.0, "moment_reference": [0.1, 0.0, 0.0]})


@pytest.mark.parametrize("method", METHODS)
def test_mixed_elevon_command_flags_drag_and_yaw(method):
    """Flat wing in the reference plane: the drag error r × ΔD x̂ = ΔD (0, r_z, −r_y) reaches Cn
    (r_y ≠ 0) but not Cm (r_z = 0)."""
    from aeroforge.solvers.aero.asb3d import FLAG_MIXED_CHANNEL

    out = run(method, _elevon_wing(), [fc(alpha_deg=2)],
              controls={"elevator": 4 * DEG, "aileron": 2 * DEG})
    f = _flag(out, FLAG_MIXED_CHANNEL)
    assert f.quantities == ("CD", "Cn") and out.unvalidated
    for single in ({"elevator": 4 * DEG}, {"aileron": 2 * DEG}):
        assert FLAG_MIXED_CHANNEL not in _codes(run(method, _elevon_wing(), [fc()],
                                                    controls=single))


def test_mixed_ruddervator_command_flags_pitch_too():
    """V-tail above and behind the reference: the drag error has both a y and a z arm."""
    from aeroforge.solvers.aero.asb3d import FLAG_MIXED_CHANNEL

    g = 40 * DEG
    vt = {"role": "v_tail",
          "sections": [sec((4, 0, 0.3), 0.8),
                       sec((4.2, 1.5 * math.cos(g), 0.3 + 1.5 * math.sin(g)), 0.6)],
          "control_surfaces": {"rv": ctrl("ruddervator", 0.3, 0.0, 1.0)}}
    out = run("asb.aerobuildup", aircraft({"wing": WING, "vt": vt}, REF), [fc(alpha_deg=2)],
              controls={"elevator": 3 * DEG, "rudder": 3 * DEG})
    assert _flag(out, FLAG_MIXED_CHANNEL).quantities == ("CD", "Cm", "Cn")


# ---- R3 ---------------------------------------------------------------------------------------
def _swept_pair(even_sections: bool = False):
    """Swept (LE x 0.3 → 1.5 m), tapered (1.5 → 0.6 m) wing, mirrored and tip-to-tip.
    ``even_sections``: the explicit wing has four sections with a straight centre panel
    crossing y = 0 (|y| ≤ 1 m), instead of a section on y = 0."""
    ref = {"area": 10.5, "span": 10.0, "chord": 1.05, "moment_reference": [0.4, 0.0, 0.0]}
    mirrored = aircraft({"w": {
        "role": "main_wing",
        "sections": [sec((0.3, 0, 0), 1.5), sec((0.3, 1, 0), 1.5), sec((1.5, 5, 0), 0.6)],
        "control_surfaces": {"a": ctrl("aileron", 0.25, 0.55, 0.9)}}}, ref)
    if even_sections:
        secs = [sec((1.5, -5, 0), 0.6), sec((0.3, -1, 0), 1.5), sec((0.3, 1, 0), 1.5),
                sec((1.5, 5, 0), 0.6)]
    else:
        secs = [sec((1.5, -5, 0), 0.6), sec((0.3, -1, 0), 1.5), sec((0.3, 0, 0), 1.5),
                sec((0.3, 1, 0), 1.5), sec((1.5, 5, 0), 0.6)]
    # each half's y–z trace is 5 m in both forms: mirrored η 0.55–0.9 (y 2.75–4.5 m) is
    # 0.5 + 0.5·η of the 10 m tip-to-tip trace on the right, 1 − that on the left
    lo, hi = 0.5 + 0.5 * 0.55, 0.5 + 0.5 * 0.9
    one = aircraft({"w": {
        "role": "main_wing", "symmetric": False, "sections": secs,
        "control_surfaces": {"al": ctrl("aileron", 0.25, 1 - hi, 1 - lo),
                             "ar": ctrl("aileron", 0.25, lo, hi)}}}, ref)
    return mirrored, one


@pytest.mark.parametrize("even", [False, True])
def test_aerobuildup_explicit_halves_equal_mirrored(even):
    """Exact re-representation (asb3d.as_mirrored_wing): identical AeroSandbox wing up to the
    round-off of interpolated section coordinates → 1e-9 relative."""
    from aeroforge.solvers.aero.asb3d import FLAG_AB_CROSSING_WING

    mirrored, one = _swept_pair(even)
    c = [fc(alpha_deg=3)]
    for controls in ({}, {"aileron": 5 * DEG}):
        a, b = run("asb.aerobuildup", mirrored, c, controls=controls), run(
            "asb.aerobuildup", one, c, controls=controls)
        for k in KEYS:
            assert scalar(b, k) == pytest.approx(scalar(a, k), rel=1e-9, abs=1e-12), (controls, k)
        assert FLAG_AB_CROSSING_WING not in _codes(b)


def test_aerobuildup_one_sided_command_on_swept_halves_is_flagged():
    """Only the right aileron deflected: the halves are no longer mirror images (with either
    parity), so no exact mirrored form exists and AeroBuildup's tip-to-tip planform parameters
    are used → every coefficient flagged unvalidated. LiftingLine is not affected."""
    from aeroforge.solvers.aero.asb3d import FLAG_AB_CROSSING_WING

    _, one = _swept_pair()
    out = run("asb.aerobuildup", one, [fc(alpha_deg=3)], controls={"ar": 5 * DEG})
    assert _flag(out, FLAG_AB_CROSSING_WING).quantities == KEYS
    ll = run("asb.liftingline", one, [fc(alpha_deg=3)], controls={"ar": 5 * DEG})
    assert FLAG_AB_CROSSING_WING not in _codes(ll)


def test_aerobuildup_straight_halves_not_flagged_and_asymmetric_planform_flagged():
    """A straight (constant chord, LE x and z) wing has the same AeroBuildup planform parameters
    either way (re-check: 1e-9), so a one-sided command is not flagged; an asymmetric planform
    has no mirrored form and is flagged even undeflected."""
    from aeroforge.solvers.aero.asb3d import FLAG_AB_CROSSING_WING, as_mirrored_wing
    from aeroforge.solvers.aero.translate import aircraft_to_asb

    straight = aircraft({"w": {
        "role": "main_wing", "symmetric": False,
        "sections": [sec((0, -5, 0), 1), sec((0, 5, 0), 1)],
        "control_surfaces": {"ar": ctrl("aileron", 0.25, 0.75, 0.95)}}}, REF)
    out = run("asb.aerobuildup", straight, [fc()], controls={"ar": 5 * DEG})
    assert FLAG_AB_CROSSING_WING not in _codes(out)
    lop = aircraft({"w": {"role": "main_wing", "symmetric": False,
                          "sections": [sec((1.0, -4, 0), 0.6), sec((0, 0, 0), 1.5),
                                       sec((1.5, 5, 0), 0.6)]}}, REF)
    assert as_mirrored_wing(aircraft_to_asb(lop).airplane.wings[0]) is None
    assert FLAG_AB_CROSSING_WING in _codes(run("asb.aerobuildup", lop, [fc()]))


# ---- R4 ---------------------------------------------------------------------------------------
def _flap_tail(zt, cw):
    return aircraft({
        "wing": {"role": "main_wing", "sections": [sec((0, 0, 0), cw), sec((0, 5, 0), cw)],
                 "control_surfaces": {"flp": ctrl("flap", 0.25, 0.05, 0.45)}},
        "htail": {"role": "horizontal_tail",
                  "sections": [sec((3 + cw, 0, zt), 0.8), sec((3 + cw, 1.5, zt), 0.8)]}}, REF)


@pytest.mark.parametrize(("cw", "zt", "flagged"), [(1.0, 0.70, True), (1.0, 0.80, False),
                                                   (2.0, 1.45, True), (2.0, 1.55, False)])
def test_coplanar_band_scales_with_deflected_chord(cw, zt, flagged):
    """Band = 0.75 × the flap's local chord (asb3d.COPLANAR_WAKE_BAND_CHORD; 0.5 before the
    round-3 fix N6), whatever the reference chord (1 m here) or the spanwise resolution."""
    from aeroforge.solvers.aero.asb3d import FLAG_COPLANAR_WAKE

    for res in (8, 32):
        out = run("asb.liftingline", _flap_tail(zt, cw), [fc(alpha_deg=2)],
                  controls={"flap": 5 * DEG}, options={"spanwise_resolution": res})
        assert (FLAG_COPLANAR_WAKE in _codes(out)) is flagged


# ---- R5 ---------------------------------------------------------------------------------------
def _dihedral_wing(gamma_deg, kind, symmetric=True):
    zt = 5 * math.tan(gamma_deg * DEG)
    return aircraft({"w": {"role": "main_wing", "symmetric": symmetric,
                           "sections": [sec((0, 0, 0), 1), sec((0, 5, zt), 1)],
                           "control_surfaces": {"s": ctrl(kind, 0.25, 0.5, 0.9)}}}, REF)


@pytest.mark.parametrize(("gamma", "kind", "role", "expected"), [
    (10.0, "aileron", "aileron", ("Cn",)),   # antisymmetric: (I + R) h = 2 (0, 0, h_z)
    (0.0, "aileron", "aileron", None),       # flat: h = (0, 1, 0) cancels exactly
    (10.0, "flap", "flap", ("Cm",)),         # symmetric: (I − R) h = 2 (0, h_y, 0)
    (10.0, "elevon", "elevator", ("Cm",)),
    (10.0, "elevon", "aileron", ("Cn",)),
])
def test_section_moment_flag_parity(gamma, kind, role, expected):
    """docs/modules/aero-adapters.md "Missing section moment": the pair sum of the strip-axis
    moment is (I − sR) m h, s = +1 symmetric / −1 antisymmetric, with h_x = 0."""
    from aeroforge.solvers.aero.asb3d import FLAG_SECTION_MOMENT

    out = run("asb.aerobuildup", _dihedral_wing(gamma, kind), [fc(alpha_deg=2)],
              controls={role: 5 * DEG})
    if expected is None:
        assert FLAG_SECTION_MOMENT not in _codes(out)
    else:
        assert _flag(out, FLAG_SECTION_MOMENT).quantities == expected


def test_section_moment_flag_unmirrored_dihedral_half_reaches_both():
    """One unmirrored dihedral panel: m h with h = (0, cos Γ, sin Γ) → Cm and Cn."""
    from aeroforge.solvers.aero.asb3d import FLAG_SECTION_MOMENT

    out = run("asb.aerobuildup", _dihedral_wing(10.0, "flap", symmetric=False),
              [fc(alpha_deg=2)], controls={"flap": 5 * DEG})
    assert _flag(out, FLAG_SECTION_MOMENT).quantities == ("Cm", "Cn")


# ---- R6 ---------------------------------------------------------------------------------------
def test_provenance_quantities_by_block():
    from aeroforge.solvers.aero.asb3d import FLAG_SECTION_MOMENT
    from aeroforge.solvers.aero.database import build_aero_table, validate_aero_table

    t = build_aero_table("asb.aerobuildup", conventional(), alpha=[0.0], beta=[0.0],
                         mach=[0.1], damping=False,
                         controls={"elevator": {"delta": [0.0, 0.1]},
                                   "rudder": {"delta": [0.0, 0.1]}})
    validate_aero_table(t)
    (f,) = [f for f in t["provenance"]["flags"] if f["code"] == FLAG_SECTION_MOMENT]
    assert f["quantities_by_block"] == {"controls.elevator": ["Cm"], "controls.rudder": ["Cn"]}
    assert f["quantities"] == ["Cm", "Cn"]
