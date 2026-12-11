"""Round-3 re-check of fix round efe45cf (re-check defects R1–R6), independent reviewer.

Expectations and tolerances were written in validation/reports/aero-adapters-verification.md
("Round-3 re-check") before these tests were run; each test docstring restates its own.
Exact comparisons of two AeroSandbox runs that see identical or mirror-image inputs use
1e-9 relative + 1e-12 absolute (round-off of a dense solve; NeuralFoil is evaluated on an
airfoil and its flipped twin). Defects found here are strict xfails named N1, N2, …
(report table).
"""

from __future__ import annotations

import math

import numpy as np
import pytest

pytest.importorskip("aerosandbox", reason="needs `uv sync --extra aero`")

from _verify_aero_common import DEG, fc, run, scalar

COEF = ("CL", "CD", "CY", "Cl", "Cm", "Cn")
FOILS = {"n0012": {"naca": "0012"}, "n2412": {"naca": "2412"}}
REF1 = {"area": 1.0, "span": 1.0, "chord": 1.0, "moment_reference": [0.25, 0.0, 0.0]}


def _sec(le, c, twist=0.0, af="n0012"):
    return {"leading_edge": [float(v) for v in le], "chord": float(c), "twist": float(twist),
            "airfoil": af}


def _ctrl(kind, cf, e0, e1, lo=-0.5, hi=0.5, **kw):
    return {"kind": kind, "chord_fraction": cf, "eta_start": e0, "eta_end": e1,
            "deflection_min": lo, "deflection_max": hi, **kw}


def _ac(wings, reference=None, vehicle="other"):
    from aeroforge.model import Aircraft

    return Aircraft.model_validate({
        "schema_version": 1,
        "meta": {"name": "r3 synthetic", "vehicle_class": vehicle, "data_status": "test_fixture"},
        "geometry": {"wings": wings, "reference": reference or REF1},
        "airfoils": FOILS})


def _coeffs(out):
    return {k: scalar(out.values, k) for k in COEF}


def _close(a, b, rel=1e-9, abs_=1e-12):
    return abs(a - b) <= rel * max(abs(a), abs(b)) + abs_


def _translate_flags(adapter_id, model, controls=None):
    from aeroforge.solvers.registry import default_registry

    case = default_registry().get(adapter_id).translate(
        model, {"conditions": [fc(alpha_deg=2.0)], "controls": controls or {}})
    return case


# ============================================================================== R1
def _fin(y_tip, symmetric=True, y_root=0.0, rudder=False):
    w = {"role": "vertical_tail", "symmetric": symmetric,
         "sections": [_sec((0.0, y_root, 0.0), 1.0), _sec((0.3, y_tip, 1.5), 0.7)]}
    if rudder:
        w["control_surfaces"] = {"rud": _ctrl("rudder", 0.3, 0.0, 1.0, mirror="antisymmetric")}
    return _ac({"fin": w})


def _r1_flags(out):
    return [f for f in out.flags if f.code == "translate.symmetric_ignored_in_plane"]


@pytest.mark.parametrize("method", ["asb.aerobuildup", "asb.liftingline"])
@pytest.mark.parametrize("y_tip", [0.0, 0.9e-6])
def test_r1_in_plane_fin_is_unmirrored_with_warning_flag(method, y_tip):
    """E-R1.1/E-R1.2: |y_LE| ≤ 1e-6 c_max → equal to symmetric=false (exact), one
    "warning"-status flag, result not unvalidated.

    Implementer update (round-3 fix, integration with feat/geometry 3ea0146, which carries the
    model of feat/model-graph 934b878): that model rejects a mirrored surface whose leading
    edges are all exactly on y = 0 at validation ("set symmetric=false for a single fin"), so
    for y_tip = 0.0 the fin never reaches the translation there; the rejection is asserted
    instead (the fin is not doubled either way). y_tip = 0.9e-6 keeps exercising R1."""
    from pydantic import ValidationError

    try:
        _fin(y_tip, True)
    except ValidationError as e:
        assert y_tip == 0.0 and "symmetry plane" in str(e)
        return
    a = run(method, _fin(y_tip, True), [fc(alpha_deg=2.0, beta_deg=2.0)])
    b = run(method, _fin(y_tip, False), [fc(alpha_deg=2.0, beta_deg=2.0)])
    ca, cb = _coeffs(a), _coeffs(b)
    assert all(_close(ca[k], cb[k]) for k in COEF), (ca, cb)
    (f,) = _r1_flags(a)
    assert f.status == "warning"
    # Implementer update (round-3 fix, N4): this fin's quarter chord is swept 8.5°, so a
    # LiftingLine result now carries the N4 flag asb.liftingline_swept_unconverged
    # (unvalidated) for a reason unrelated to R1. The expectation "not unvalidated" concerns R1
    # and is kept for every other flag.
    # Implementer update (round 5, F-R5-1, intended change): the fin is also a free surface of
    # aspect ratio below 2.77, so LiftingLine carries asb.liftingline_low_aspect_ratio
    # (unvalidated), again unrelated to R1.
    assert not any(g.status == "unvalidated" for g in a.flags
                   if g.code not in ("asb.liftingline_swept_unconverged",
                                     "asb.liftingline_low_aspect_ratio"))


@pytest.mark.parametrize("method", ["asb.aerobuildup", "asb.liftingline"])
def test_r1_fin_just_outside_tolerance_is_analysed_twice(method):
    """E-R1.2 characterisation: tip LE 1.1e-6 c off the plane → mirrored (two practically
    coincident fins). Records the side-force ratio against the single fin and the absence of a
    structured flag; the requirement is in the N1 test below.

    Implementer update (round-3 fix, N1): such a surface is now rejected as ambiguous
    (``SolverInputError``), which is what the N1 requirement allows; the characterisation of
    the old behaviour is kept, reached by calling the adapter with the check bypassed."""
    from aeroforge.solvers.base import SolverInputError

    with pytest.raises(SolverInputError, match="nearly coincident"):
        run(method, _fin(1.1e-6, True), [fc(alpha_deg=2.0, beta_deg=2.0)])
    import aeroforge.solvers.aero.translate as tr

    mp = pytest.MonkeyPatch()
    mp.setattr(tr, "NEAR_PLANE_REL", 0.0)  # the round-3 behaviour: mirrored as entered
    try:
        a = run(method, _fin(1.1e-6, True), [fc(alpha_deg=2.0, beta_deg=2.0)])
    finally:
        mp.undo()
    b = run(method, _fin(1.1e-6, False), [fc(alpha_deg=2.0, beta_deg=2.0)])
    ratio = scalar(a.values, "CY") / scalar(b.values, "CY")
    print(method, "CY mirrored / single =", ratio, "flags:", [f.code for f in a.flags],
          "warnings:", [w for w in a.warnings if "plane" in w])
    # Reviewer correction (stated, not loosened): LiftingLine's two coincident vortex systems
    # interact, so its ratio is ×1.35 (round 2 measured ×1.31 at y = 0), not ×2. The ≥ 1.5×
    # defect criterion of E-R1.2 is applied to AeroBuildup in the N1 test.
    assert ratio > (1.5 if method == "asb.aerobuildup" else 1.2)
    assert not _r1_flags(a)


# N1 (round 3): a mirrored surface within the near-plane band (1e-6 c < max|y_LE| < 5 % c)
# coincides almost exactly with its mirror image and is analysed twice; only a free-text
# warning is emitted, no structured flag and no unvalidated status (D-015 item 3).
# Fixed in the round-3 fix (rejected as ambiguous); strict xfail removed, test unchanged.
@pytest.mark.parametrize("y_tip", [1.1e-6, 0.01, 0.049])
def test_n1_near_plane_mirrored_surface_is_flagged_or_rejected(y_tip):
    """Requirement (E-R1.2): when the side force is ≥ 1.5× the single surface's because the
    surface and its image coincide, the result carries a structured flag (any status) or the
    translation raises."""
    from aeroforge.solvers.base import SolverInputError

    try:
        a = run("asb.aerobuildup", _fin(y_tip, True), [fc(alpha_deg=2.0, beta_deg=2.0)])
    except SolverInputError:
        return
    b = run("asb.aerobuildup", _fin(y_tip, False), [fc(alpha_deg=2.0, beta_deg=2.0)])
    ratio = scalar(a.values, "CY") / scalar(b.values, "CY")
    assert ratio < 1.5 or any(f.code.startswith("translate.") for f in a.flags), ratio


@pytest.mark.parametrize(("y_tip", "warned"), [(0.049, True), (0.051, False)])
def test_r1_near_plane_warning_boundary(y_tip, warned):
    """E-R1.3: the 5 % near-plane warning boundary (max |y_LE| vs 0.05 c_max = 0.05 m).

    Implementer update (round-3 fix, N1): inside the band the surface is now rejected instead
    of warned about; the boundary itself is unchanged."""
    from aeroforge.solvers.base import SolverInputError

    if warned:
        with pytest.raises(SolverInputError, match="nearly coincident"):
            _translate_flags("asb.aerobuildup", _fin(y_tip, True))
        return
    case = _translate_flags("asb.aerobuildup", _fin(y_tip, True))
    assert not any("nearly coincides" in w for w in case.warnings)
    assert case.airplane.wings[0].symmetric is True


@pytest.mark.parametrize(("name", "wing"), [
    ("v_tail_35_root_on_plane", {"symmetric": True, "sections": [
        _sec((4, 0, 0), 1.0), _sec((4.3, 1.5 * math.cos(35 * DEG), 1.5 * math.sin(35 * DEG)), 0.6)]}),
    ("inverted_v_root_on_plane", {"symmetric": True, "sections": [
        _sec((4, 0, 0), 1.0), _sec((4.3, 1.5 * math.cos(35 * DEG), -1.5 * math.sin(35 * DEG)), 0.6)]}),
    ("twin_fins_y_1p5", {"symmetric": True, "sections": [
        _sec((4, 1.5, 0), 0.9), _sec((4.2, 1.5, 1.2), 0.7)]}),
    ("flat_tail_root_on_plane", {"symmetric": True, "sections": [
        _sec((4, 0, 0), 0.8), _sec((4, 1.5, 0), 0.8)]}),
])
def test_r1_not_over_broad(name, wing):
    """E-R1.4: legitimate mirrored surfaces get no R1 flag and no R1 warning."""
    case = _translate_flags("asb.aerobuildup", _ac({"s": {"role": "other", **wing}}))
    assert not [f for f in case.flags if f.code == "translate.symmetric_ignored_in_plane"]
    assert not [w for w in case.warnings if "plane of symmetry" in w], case.warnings
    assert case.airplane.wings[0].symmetric is True


@pytest.mark.parametrize("sections", [
    [_sec((4, 0, 0), 1.0), _sec((4.1, 0, 1.0), 0.8), _sec((4.2, 1.0, 1.2), 0.6)],  # partly in
    [_sec((4, -0.2, 0), 1.0), _sec((4.2, 1.5, 0.2), 0.6)],  # crosses to y < 0
])
def test_r1_partly_in_plane_or_crossing_raises(sections):
    """E-R1.4: ambiguous mirrored surfaces are rejected. A LE at y < 0 on a mirrored surface is
    already rejected by the canonical model's validation (pydantic ValidationError), before the
    translation's own check; either rejection satisfies the expectation."""
    from pydantic import ValidationError

    from aeroforge.solvers.base import SolverInputError

    with pytest.raises((SolverInputError, ValidationError)):
        _translate_flags("asb.aerobuildup",
                         _ac({"s": {"role": "other", "symmetric": True, "sections": sections}}))


def test_r1_table_provenance_keeps_warning_not_unvalidated():
    """E-R1.1: a table from an in-plane mirrored fin lists the flag with status "warning" and
    provenance.unvalidated is false.

    Implementer update (round-3 fix): where the canonical model rejects an exactly-in-plane
    mirrored fin (feat/model-graph 934b878, see test_r1_in_plane_fin_is_unmirrored_with_warning_
    flag), the fin is placed 0.9e-6 c off the plane, inside the translation's in-plane
    tolerance, which takes the same R1 path."""
    from pydantic import ValidationError

    from aeroforge.solvers.aero.database import build_aero_table

    try:
        fin = _fin(0.0, True)
    except ValidationError:
        fin = _fin(0.9e-6, True)
    t = build_aero_table("asb.aerobuildup", fin, alpha=[0.0, 0.05], beta=[0.0],
                         mach=[0.1])
    p = t["provenance"]
    codes = {f["code"]: f["status"] for f in p["flags"]}
    assert codes.get("translate.symmetric_ignored_in_plane") == "warning", p["flags"]
    assert p["unvalidated"] is False


# ============================================================================== R2
def _elevon_pair():
    """Mirrored rectangular wing with an elevon (η 0.5–0.95, 25 %), and the same wing entered
    tip to tip with one flap-kind surface per half at the same arc positions (right η
    0.75–0.975, left 0.025–0.25)."""
    mirrored = _ac({"wing": {"role": "main_wing", "sections": [_sec((0, 0, 0), 1.0),
                                                                _sec((0, 5, 0), 1.0)],
                             "control_surfaces": {"ev": _ctrl("elevon", 0.25, 0.5, 0.95)}}},
                   {"area": 10.0, "span": 10.0, "chord": 1.0, "moment_reference": [0.25, 0, 0]},
                   vehicle="fixed_wing")
    halves = _ac({"wing": {"role": "main_wing", "symmetric": False,
                           "sections": [_sec((0, -5, 0), 1.0), _sec((0, 0, 0), 1.0),
                                        _sec((0, 5, 0), 1.0)],
                           "control_surfaces": {"er": _ctrl("flap", 0.25, 0.75, 0.975, lo=0.0),
                                                "el": _ctrl("flap", 0.25, 0.025, 0.25, lo=0.0)}}},
                 {"area": 10.0, "span": 10.0, "chord": 1.0, "moment_reference": [0.25, 0, 0]},
                 vehicle="fixed_wing")
    return mirrored, halves


@pytest.mark.parametrize("method", ["asb.aerobuildup", "asb.liftingline"])
@pytest.mark.parametrize("alpha", [2.0, 10.0])
def test_r2_flag_and_completeness(method, alpha):
    """E-R2.1/E-R2.2: flag present for a mixed command with quantities {CD, Cn} (flat wing:
    r_z = 0 → no Cm); every unlisted coefficient agrees with the explicit-halves oracle to
    1 % of its control increment (1e-5 absolute when the increment is < 1e-3)."""
    mirrored, halves = _elevon_pair()
    de, da = 4 * DEG, 2 * DEG
    c0 = [fc(alpha_deg=alpha)]
    base = _coeffs(run(method, mirrored, c0))
    mix_out = run(method, mirrored, c0, controls={"elevator": de, "aileron": da})
    mix = _coeffs(mix_out)
    base_h = _coeffs(run(method, halves, c0))
    exp = _coeffs(run(method, halves, c0, controls={"er": de + da, "el": de - da}))
    (f,) = [g for g in mix_out.flags if g.code == "asb.control_mixed_channel_drag"]
    assert f.status == "unvalidated" and set(f.quantities) == {"CD", "Cn"}, f.quantities
    for k in COEF:
        d_mix, d_exp = mix[k] - base[k], exp[k] - base_h[k]
        tol = 0.01 * abs(d_exp) if abs(d_exp) >= 1e-3 else 1e-5
        print(f"{method} α={alpha} {k}: mixed {d_mix:+.6e} explicit {d_exp:+.6e} "
              f"diff {d_mix - d_exp:+.2e} listed={k in f.quantities}")
        if k not in f.quantities:
            assert abs(d_mix - d_exp) <= tol, (k, d_mix, d_exp)


@pytest.mark.parametrize("method", ["asb.aerobuildup", "asb.liftingline"])
def test_r2_single_channel_not_flagged(method):
    """E-R2.1: only one channel of the elevon commanded → no mixed-channel flag."""
    mirrored, _ = _elevon_pair()
    for ctl in ({"elevator": 4 * DEG}, {"aileron": 2 * DEG}):
        out = run(method, mirrored, [fc(alpha_deg=2.0)], controls=ctl)
        assert not [g for g in out.flags if g.code == "asb.control_mixed_channel_drag"]


# ============================================================================== R3
HS, CR, TAPER, SWEEP, DIH, TIPTW = 5.0, 1.5, 0.4, 20.0, 4.0, -2.0


def _tip(sign):
    return (HS * math.tan(SWEEP * DEG), sign * HS, HS * math.tan(DIH * DEG))


def _r3_wings(order, *, dx_left_tip=0.0, only_right_aileron=False, straight=False):
    """order: "mirrored", "L2R" (left tip → right tip), "R2L" (right tip → left tip)."""
    ct = CR if straight else CR * TAPER
    tw = 0.0 if straight else TIPTW * DEG
    tipR = (0.0, HS, 0.0) if straight else _tip(+1)
    tipL = (0.0, -HS, 0.0) if straight else _tip(-1)
    tipL = (tipL[0] + dx_left_tip, tipL[1], tipL[2])
    root = _sec((0, 0, 0), CR, 0.0, "n2412")
    sR, sL = _sec(tipR, ct, tw, "n2412"), _sec(tipL, ct, tw, "n2412")
    if order == "mirrored":
        w = {"role": "main_wing", "sections": [root, sR],
             "control_surfaces": {"ail": _ctrl("aileron", 0.25, 0.6, 0.9)}}
    else:
        secs = [sL, root, sR] if order == "L2R" else [sR, root, sL]
        r_eta, l_eta = (0.8, 0.95), (0.05, 0.2)
        if order == "R2L":
            r_eta, l_eta = (0.05, 0.2), (0.8, 0.95)
        cs = {"ar": _ctrl("aileron", 0.25, *r_eta)}
        if not only_right_aileron:
            cs["al"] = _ctrl("aileron", 0.25, *l_eta)
        w = {"role": "main_wing", "symmetric": False, "sections": secs, "control_surfaces": cs}
    return _ac({"wing": w}, {"area": 6.0, "span": 10.0, "chord": 1.0,
                             "moment_reference": [0.5, 0.0, 0.0]}, vehicle="fixed_wing")


def _r3_flagged(out):
    return any(f.code == "asb.aerobuildup_unmirrored_wing_planform" for f in out.flags)


@pytest.mark.parametrize("method", [
    "asb.aerobuildup", "asb.liftingline",
    # N3 fixed in the round-3 fix (canonical mirrored roots on y = 0 unfolded tip to tip);
    # strict xfail removed, test unchanged
    "asb.vlm"])
@pytest.mark.parametrize("order", ["L2R", "R2L"])
def test_r3_tip_to_tip_equals_mirrored_or_is_flagged(method, order):
    """E-R3.1/E-R3.2: base coefficients (α 3°) of the tip-to-tip wing equal the mirrored wing
    (exact) or, AeroBuildup only, the result carries the R3 flag. VLM and LiftingLine must be
    exact for both entry orders."""
    c = [fc(alpha_deg=3.0)]
    m = _coeffs(run(method, _r3_wings("mirrored"), c))
    out = run(method, _r3_wings(order), c)
    t = _coeffs(out)
    equal = all(_close(m[k], t[k]) for k in COEF)
    print(method, order, "equal:", equal, "flagged:", _r3_flagged(out),
          {k: f"{(t[k] - m[k]):+.3e}" for k in COEF})
    if method != "asb.aerobuildup":
        assert equal
    else:
        assert equal or _r3_flagged(out)
        assert not (equal and _r3_flagged(out))


@pytest.mark.parametrize("method", ["asb.aerobuildup", "asb.liftingline"])
def test_r3_aileron_increments_l2r_equal_mirrored(method):
    """E-R3.1: aileron ±5° increments of the L2R wing equal the mirrored wing's (exact)."""
    c = [fc(alpha_deg=3.0)]
    for d in (5 * DEG, -5 * DEG):
        mb, mo = (_coeffs(run(method, _r3_wings("mirrored"), c, controls=k))
                  for k in ({}, {"aileron": d}))
        tb, to = (_coeffs(run(method, _r3_wings("L2R"), c, controls=k))
                  for k in ({}, {"aileron": d}))
        for k in COEF:
            assert _close(mo[k] - mb[k], to[k] - tb[k], 1e-9, 1e-12), (k, d)


@pytest.mark.parametrize(("dx_rel", "converted"), [(0.5e-9, True), (2e-9, False), (1e-6, False)])
def test_r3_mirror_tolerance_boundary(dx_rel, converted):
    """E-R3.3: left-tip LE moved aft by dx_rel × size (size = 10 m) → converted (equal to the
    mirrored wing within 1e-6 relative, unflagged) or flagged."""
    c = [fc(alpha_deg=3.0)]
    m = _coeffs(run("asb.aerobuildup", _r3_wings("mirrored"), c))
    out = run("asb.aerobuildup", _r3_wings("L2R", dx_left_tip=dx_rel * 10.0), c)
    t = _coeffs(out)
    print(dx_rel, "flagged", _r3_flagged(out), "CL", t["CL"], "vs mirrored", m["CL"],
          f"({(t['CL'] / m['CL'] - 1) * 100:+.2f} %)")
    assert _r3_flagged(out) is (not converted)
    if converted:
        assert all(_close(m[k], t[k], 1e-6, 1e-9) for k in COEF)


def test_r3_flag_not_over_broad_and_single_aileron():
    """E-R3.4: straight wing + one aileron → unflagged; swept mirror-image wing + one aileron
    deflected → flagged."""
    c = [fc(alpha_deg=3.0)]
    s = run("asb.aerobuildup", _r3_wings("L2R", straight=True, only_right_aileron=True), c,
            controls={"ar": 5 * DEG})
    assert not _r3_flagged(s)
    w = run("asb.aerobuildup", _r3_wings("L2R", only_right_aileron=True), c,
            controls={"ar": 5 * DEG})
    assert _r3_flagged(w)


# ============================================================================== R5
def _r5_quantities(model, controls, adapter="asb.aerobuildup"):
    case = _translate_flags(adapter, model, controls)
    fs = [f for f in case.flags if f.code == "asb.control_section_moment_missing"]
    return set(fs[0].quantities) if fs else set()


def _mirrored_surface(dihedral_deg, kind, *, span=1.5, root=(4.0, 0.0, 0.0), role="other",
                      mirror=None, symmetric=True, side=+1):
    g = dihedral_deg * DEG
    tip = (root[0] + 0.2, root[1] + side * span * math.cos(g), root[2] + span * math.sin(g))
    cs = _ctrl(kind, 0.3, 0.0, 1.0, **({"mirror": mirror} if mirror else {}))
    if kind == "flap":
        cs["deflection_min"] = 0.0
    return {"role": role, "symmetric": symmetric,
            "sections": [_sec(root, 0.8), _sec(tip, 0.6)], "control_surfaces": {"c": cs}}


@pytest.mark.parametrize(("name", "wing", "controls", "expected"), [
    ("elevator_flat_tail", _mirrored_surface(0, "elevator"), {"elevator": 0.1}, {"Cm"}),
    ("elevator_channel_v35", _mirrored_surface(35, "ruddervator"), {"elevator": 0.1}, {"Cm"}),
    ("rudder_channel_v35", _mirrored_surface(35, "ruddervator"), {"rudder": 0.1}, {"Cn"}),
    ("aileron_flat", _mirrored_surface(0, "aileron", span=5, root=(0, 0, 0)), {"aileron": 0.1},
     set()),
    ("aileron_dihedral_10", _mirrored_surface(10, "aileron", span=5, root=(0, 0, 0)),
     {"aileron": 0.1}, {"Cn"}),
    ("aileron_dihedral_0p5", _mirrored_surface(0.5, "aileron", span=5, root=(0, 0, 0)),
     {"aileron": 0.1}, set()),
    ("aileron_dihedral_0p6", _mirrored_surface(0.6, "aileron", span=5, root=(0, 0, 0)),
     {"aileron": 0.1}, {"Cn"}),
    ("rudder_centre_fin", {"role": "vertical_tail", "symmetric": False,
                           "sections": [_sec((4, 0, 0), 0.9), _sec((4.2, 0, 1.2), 0.7)],
                           "control_surfaces": {"c": _ctrl("rudder", 0.3, 0.0, 1.0)}},
     {"rudder": 0.1}, {"Cn"}),
    ("flap_minus_y_half_dihedral_5", _mirrored_surface(5, "flap", span=5, root=(0, 0, 0),
                                                       symmetric=False, side=-1),
     {"flap": 0.1}, {"Cm", "Cn"}),
])
def test_r5_section_moment_flag_quantities(name, wing, controls, expected):
    """E-R5: flagged body moments follow (I − sR) m h with the 1 % reach cut."""
    got = _r5_quantities(_ac({"s": wing}), controls)
    assert got == expected, (name, got)


# ============================================================================== R6
def test_r6_union_and_by_block():
    """E-R6: elevator (flat tail) and rudder (centre fin) blocks → quantities [Cm, Cn],
    by block {elevator: [Cm], rudder: [Cn]}."""
    from aeroforge.solvers.aero.database import build_aero_table

    m = _ac({"tail": {"role": "horizontal_tail", "sections": [_sec((4, 0, 0), 0.8),
                                                              _sec((4, 1.5, 0), 0.8)],
                      "control_surfaces": {"elev": _ctrl("elevator", 0.3, 0.0, 1.0)}},
             "fin": {"role": "vertical_tail", "symmetric": False,
                     "sections": [_sec((4, 0, 0), 0.9), _sec((4.2, 0, 1.2), 0.7)],
                     "control_surfaces": {"rud": _ctrl("rudder", 0.3, 0.0, 1.0)}}})
    t = build_aero_table("asb.aerobuildup", m, alpha=[0.0, 0.05], beta=[0.0], mach=[0.1],
                         controls={"elevator": {"delta": [0.0, 0.1]},
                                   "rudder": {"delta": [0.0, 0.1]}})
    (f,) = [f for f in t["provenance"]["flags"]
            if f["code"] == "asb.control_section_moment_missing"]
    assert f["quantities"] == ["Cm", "Cn"]
    assert f["quantities_by_block"] == {"controls.elevator": ["Cm"], "controls.rudder": ["Cn"]}


# ============================================================================== versioning
def _native_tip_to_tip():
    """AeroSandbox-native swept, tapered wing entered left tip → right tip (mirror images)."""
    import aerosandbox as asb

    af = asb.Airfoil("naca2412")
    tipL, tipR = _tip(-1), _tip(+1)
    xs = [asb.WingXSec(xyz_le=list(tipL), chord=CR * TAPER, twist=TIPTW, airfoil=af),
          asb.WingXSec(xyz_le=[0, 0, 0], chord=CR, twist=0.0, airfoil=af),
          asb.WingXSec(xyz_le=list(tipR), chord=CR * TAPER, twist=TIPTW, airfoil=af)]
    return asb.Airplane(name="native", xyz_ref=[0.5, 0, 0],
                        wings=[asb.Wing(name="w", symmetric=False, xsecs=xs)],
                        s_ref=6.0, b_ref=10.0, c_ref=1.0)


# N2 (round 3): adapter-side output changes (efe45cf: AeroBuildup R3 re-representation) leave
# the aero-table inputs_hash unchanged; there is no adapter implementation version in the hash.
# Fixed in the round-3 fix (adapter version and implementation fingerprint in the hash);
# strict xfail removed, test unchanged.
def test_n2_adapter_output_change_changes_inputs_hash(monkeypatch):
    """Oracle: the AeroBuildup adapter before efe45cf solved the airplane as given
    (``_prepare_airplane`` = identity, as at 12c9ca7). The two builds must differ in CL (sanity,
    asserted first) and, as the hash identifies the result, in inputs_hash."""
    from aeroforge.solvers.aero import asb3d
    from aeroforge.solvers.aero.database import build_aero_table

    kw = dict(alpha=[0.0, 0.05], beta=[0.0], mach=[0.1])
    new = build_aero_table("asb.aerobuildup", _native_tip_to_tip(), **kw)
    monkeypatch.setattr(asb3d.AsbAeroBuildupAdapter, "_prepare_airplane", lambda self, ap: ap)
    old = build_aero_table("asb.aerobuildup", _native_tip_to_tip(), **kw)
    cl_new = np.asarray(new["base"]["CL"], dtype=float)
    cl_old = np.asarray(old["base"]["CL"], dtype=float)
    print("CL new", cl_new.ravel(), "old", cl_old.ravel(), "hash equal",
          new["provenance"]["inputs_hash"] == old["provenance"]["inputs_hash"])
    assert np.max(np.abs(cl_new - cl_old)) > 1e-6  # the outputs did change (sanity)
    assert new["provenance"]["inputs_hash"] != old["provenance"]["inputs_hash"]


# ============================================================================== N3, N4
def _vlm_wing(symmetric_form, dihedral_deg=4.0, foil="n2412"):
    """AR-10 rectangular wing, chord 1 m, half-span 5 m, rooted on y = 0 with dihedral; as a
    mirrored wing or entered tip to tip (whose y = 0 root takes the bisector frame ŷ with the
    normal stretched by 1/cos Γ — the geometry module's mitre root on feat/geometry 3ea0146)."""
    g = dihedral_deg * DEG
    tip = lambda s: (0.0, s * 5 * math.cos(g), 5 * math.sin(g))  # noqa: E731
    if symmetric_form:
        w = {"role": "main_wing", "sections": [_sec((0, 0, 0), 1.0, 0.0, foil),
                                                _sec(tip(1), 1.0, 0.0, foil)]}
    else:
        w = {"role": "main_wing", "symmetric": False,
             "sections": [_sec(tip(-1), 1.0, 0.0, foil), _sec((0, 0, 0), 1.0, 0.0, foil),
                          _sec(tip(1), 1.0, 0.0, foil)]}
    return _ac({"wing": w}, {"area": 10.0, "span": 10.0, "chord": 1.0,
                             "moment_reference": [0.25, 0.0, 0.0]}, vehicle="fixed_wing")


def test_n3_characterisation_vlm_mirrored_root_is_erratic():
    """Records CL of the mirrored and tip-to-tip forms at spanwise resolution 10 (adapter
    default), 20 and 40 (chordwise 10). Symmetric airfoil: both forms identical (exact).

    Implementer update (round-3 fix, N3): the mirrored form is now re-meshed tip to tip with
    the geometry module's joint, so the cambered wing's two forms are identical (exact) too,
    and CL converges monotonically (it was erratic: +7.8 % at 40 strips)."""
    for foil in ("n0012", "n2412"):
        rows = []
        for res in (10, 20, 40):
            o = {"spanwise_resolution": res, "chordwise_resolution": 10}
            m = scalar(run("asb.vlm", _vlm_wing(True, foil=foil), [fc(alpha_deg=3.0)],
                           options=o).values, "CL")
            t = scalar(run("asb.vlm", _vlm_wing(False, foil=foil), [fc(alpha_deg=3.0)],
                           options=o).values, "CL")
            rows.append((res, m, t))
            print(foil, res, f"mirrored {m:.5f} tip-to-tip {t:.5f} ({(m / t - 1) * 100:+.2f} %)")
        assert all(_close(m, t) for _, m, t in rows)
        cl = [m for _, m, _ in rows]
        assert cl[0] > cl[1] > cl[2] and abs(cl[1] - cl[2]) < abs(cl[0] - cl[1])


# N3 (round 3): AeroSandbox VLM on a mirrored, cambered wing with dihedral whose root LE is on
# y = 0: each half's root camber line crosses y = 0 (camber offset z_c along the tilted normal
# puts it at y = −z_c sin Γ), so collocation points sit next to the other half's legs. CL is
# +0.4 % (4°) / +0.7 % (7°) at the default resolution and erratic under refinement (+7.8 % at
# 40 strips), so no refinement-based error estimate is possible. Unflagged, undocumented. The
# tip-to-tip form is regular and equals the geometry module's mitre root (feat/geometry 3ea0146).
# Fixed in the round-3 fix; strict xfail removed, test unchanged.
@pytest.mark.parametrize("dihedral", [4.0, 7.0])
def test_n3_vlm_mirrored_cambered_dihedral_root_matches_regular_form_or_is_flagged(dihedral):
    """Requirement: at the default resolution the mirrored form agrees with the regular
    (tip-to-tip) form within 0.1 % CL, or the result is flagged."""
    a = run("asb.vlm", _vlm_wing(True, dihedral), [fc(alpha_deg=3.0)])
    b = run("asb.vlm", _vlm_wing(False, dihedral), [fc(alpha_deg=3.0)])
    ca, cb = scalar(a.values, "CL"), scalar(b.values, "CL")
    assert abs(ca / cb - 1) <= 1e-3 or any(f.status == "unvalidated" for f in a.flags), (ca, cb)


def _swept(sweep_deg, symmetric=True):
    w = {"role": "main_wing", "symmetric": symmetric,
         "sections": [_sec((0, 0, 0), 1.0), _sec((5 * math.tan(sweep_deg * DEG), 5, 0), 1.0)]}
    return _ac({"wing": w}, {"area": 10.0, "span": 10.0, "chord": 1.0,
                             "moment_reference": [0.25, 0.0, 0.0]}, vehicle="fixed_wing")


def test_n4_characterisation_liftingline_swept_wing_does_not_converge():
    """Records LiftingLine CL vs spanwise resolution (8, 32, 128) for 0° and 30° sweep, and the
    VLM value (resolution 32 × 6). Unswept: res 8 vs 128 within 2.5 %; 30°: CL keeps falling
    (no convergence) and res 128 is > 10 % below VLM."""
    vals = {}
    for sw in (0.0, 30.0):
        ll = [scalar(run("asb.liftingline", _swept(sw), [fc(alpha_deg=4.0)],
                         options={"spanwise_resolution": r}).values, "CL") for r in (8, 32, 128)]
        vlm = scalar(run("asb.vlm", _swept(sw), [fc(alpha_deg=4.0)],
                         options={"spanwise_resolution": 32, "chordwise_resolution": 6}).values,
                     "CL")
        vals[sw] = (ll, vlm)
        print(f"sweep {sw}: LL {ll} VLM {vlm:.5f}")
    ll0, _ = vals[0.0]
    assert abs(ll0[0] / ll0[2] - 1) < 0.025
    ll30, vlm30 = vals[30.0]
    assert ll30[0] > ll30[1] > ll30[2] and ll30[2] < 0.9 * vlm30


# N4 (round 3): AeroSandbox LiftingLine (collocation on the swept bound vortex) does not converge
# under spanwise refinement on swept surfaces: 30° sweep CL 0.2785 / 0.2613 / 0.2460 / 0.2394 at
# resolution 8 / 32 / 128 / 256 (VLM 0.302), also on a half wing without the root apex. Not in
# the manifest; no flag. It also dominates the coplanar-wake sweep on swept geometries.
# Flagged in the round-3 fix (asb.liftingline_swept_unconverged above 1.5° quarter-chord
# sweep); strict xfail removed, test unchanged.
def test_n4_liftingline_swept_wing_converged_or_flagged():
    """Requirement: res 8 vs res 32 CL within 2 % (the unswept wing: 1.6 %), or the result is
    flagged unvalidated."""
    a = run("asb.liftingline", _swept(30.0), [fc(alpha_deg=4.0)])
    b = run("asb.liftingline", _swept(30.0), [fc(alpha_deg=4.0)],
            options={"spanwise_resolution": 32})
    ca, cb = scalar(a.values, "CL"), scalar(b.values, "CL")
    assert abs(ca / cb - 1) <= 0.02 or any(f.status == "unvalidated" for f in a.flags), (ca, cb)


# ============================================================================== N6 (R4 band)
def _band_model(d_over_c):
    """Unswept, tapered, cambered wing (root chord 1.5 m, tip 0.6 m at y = 6 m, NACA 2412, tip
    twist −2°), flap η 0.10–0.35 (outboard-edge local chord c_e = 1.185 m), flat tail
    (NACA 0012, chord 0.7 m, half-span 3 m) at x = 6 m, z = d. Geometry K of
    validation/scripts/verify_aero_r3_wake_sweep.py."""
    ce = 1.5 - 0.9 * 0.35
    w = {"role": "main_wing", "sections": [_sec((0, 0, 0), 1.5, 0.0, "n2412"),
                                            _sec((0, 6, 0), 0.6, -2 * DEG, "n2412")],
         "control_surfaces": {"flp": _ctrl("flap", 0.25, 0.10, 0.35, lo=0.0)}}
    t = {"role": "horizontal_tail", "sections": [_sec((6.0, 0, d_over_c * ce), 0.7),
                                                 _sec((6.0, 3.0, d_over_c * ce), 0.7)]}
    return _ac({"wing": w, "htail": t}, {"area": 12.6, "span": 12.0, "chord": 1.1,
                                          "moment_reference": [0.6, 0.0, 0.0]},
               vehicle="fixed_wing")


def _band_dcm(d, res):
    c = [fc(alpha_deg=2.0)]
    o = {"spanwise_resolution": res}
    b = run("asb.liftingline", _band_model(d), c, options=o)
    f = run("asb.liftingline", _band_model(d), c, options=o, controls={"flap": 5 * DEG})
    return scalar(f.values, "Cm") - scalar(b.values, "Cm"), f


def test_r4_band_edges():
    """E-R4.3: the band is 0.5 × the local chord at each leg's origin: outboard leg c = 1.185 m
    (band 0.5925 m = 0.50 c_e), inboard leg c = 1.41 m (band 0.705 m = 0.595 c_e). So the flag
    is on at 0.45 c_e and 0.59 c_e (inboard leg) and off at 0.61 c_e.

    Implementer update (round-3 fix, N6): the band is now 0.75 × the local chord (outboard
    0.889 m = 0.75 c_e, inboard 1.0575 m = 0.892 c_e). The same edges, ±0.05 c_e at the
    outboard leg and just inside / outside the inboard one, are 0.70, 0.89 and 0.90 c_e; the
    old edges 0.59 and 0.61 c_e are now both inside the band."""
    from aeroforge.solvers.aero.asb3d import FLAG_COPLANAR_WAKE

    def flagged(d):
        return any(g.code == FLAG_COPLANAR_WAKE for g in _band_dcm(d, 8)[1].flags)

    assert flagged(0.59) and flagged(0.61)
    assert flagged(0.70) and flagged(0.89)
    assert not flagged(0.90)


# N6 (round 3): just outside the 0.5 × local-chord band the coplanar-wake discretisation error
# still fails the round-2 criterion the band was derived from (error ≤ 2× the error at 1 chord):
# geometry K, offset 0.6 c_e (first unflagged offset): 2.05× at resolution 8, 2.47× at 16,
# 3.76× at 32 against resolution 128 (validation/scripts/verify_aero_r3_wake_sweep.py).
# Round-3 fix (implementer): kept as a strict xfail. The test measures LiftingLine itself at
# the fixed offset 0.6 c_e, which the band widened to 0.75 × the local chord now flags
# (unvalidated); the criterion at the new first unflagged offset (0.9 c_e) is tested in
# tests/test_solvers_r3_fixes.py.
# Round 5 (implementer, T1): retargeted to the first unflagged offset of the current band
# (0.9 c_e; 0.6 c_e has been flagged since the round-3 fix, which made the xfail moot) and the
# marker removed. The test asserts that 0.9 c_e is indeed unflagged.
def test_n6_first_unflagged_offset_meets_round2_criterion():
    """Requirement (E-R4.1, cheaper reference): at the first unflagged offset 0.9 c_e,
    |ΔCm(16) − ΔCm(64)| / |ΔCm(64)| ≤ 2 × the same at 1 c_e."""
    from aeroforge.solvers.aero.asb3d import FLAG_COPLANAR_WAKE

    e = {}
    for d in (0.9, 1.0):
        (v16, f16), v64 = _band_dcm(d, 16), _band_dcm(d, 64)[0]
        assert FLAG_COPLANAR_WAKE not in {g.code for g in f16.flags}
        e[d] = abs(v16 - v64) / abs(v64)
    print(e)
    assert e[0.9] <= 2 * e[1.0]
