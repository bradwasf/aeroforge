"""Re-check of fix D1 (control-surface parity on mirrored surfaces), independent of the
implementer's tests (tests/test_solvers_control_channels.py is not imported or reused).

Symmetry argument (written before any run). Let R = diag(1, −1, 1) be the x–z reflection of the
structural frame. Reflecting a configuration maps forces F → R F and moments (pseudovectors)
M → −R M, i.e. (CL, CD, Cm) are unchanged and (CY, Cl, Cn) change sign, at β = 0 about a
reference on the plane of symmetry.

* Symmetric pair (port deflected shape = R · starboard): the deflected airframe *is* its own
  mirror image, so ΔCY = ΔCl = ΔCn = 0 exactly (round-off). Tolerance 1e-12 absolute (coefficients
  O(0.1); double round-off of a few hundred terms is ~1e-15).
* Antisymmetric pair (port = −R · starboard): the configuration at +δ is the mirror image of
  the configuration at −δ (swap the halves). Hence lateral increments are odd and longitudinal
  increments even in δ, exactly: ΔClat(+δ) = −ΔClat(−δ), ΔClong(+δ) = ΔClong(−δ). Tolerance 1e-9
  relative + 1e-12 absolute (round-off; the two runs are different floating-point sums).
  The longitudinal increments of an antisymmetric pair are NOT zero to round-off (both halves
  are deflected, so profile drag rises); they vanish only to first order, which is checked
  against the elevator channel of the same surface where one exists (|ΔCm_r| < 0.1 |ΔCm_e|).

Signs (Stevens & Lewis, docs/conventions.md): +δe → ΔCm < 0 (and ΔCL > 0 for an aft tail);
+δa → ΔCl < 0; +δr (TE left) → ΔCn < 0 and ΔCY > 0 for a surface aft of the reference. +δf →
ΔCL > 0. Rudder ΔCl: the panel force is along its normal n = (0, −sin Γ, cos Γ) (structural,
Γ = dihedral of the defined half, span direction s = (0, cos Γ, sin Γ)), F = f n with F_y > 0.
Body (FRD) Cl ∝ r_z F_y − r_y F_z = −f (r · s), so sign(ΔCl) = sign(sin Γ) · sign(r_c · s), with
r_c the panel's area centroid relative to the reference in the y–z plane. For a vertical fin
this is "side force above the reference → ΔCl > 0"; for strongly in-canted fins rooted far
outboard it reverses (reviewer error corrected: the first version of this file used only the
above/below rule, which ignores the y·F_z term of canted panels; see the report).

Geometry: synthetic round-number test configurations, not real aircraft. Main wing rectangular
AR 10 (c = 1 m) without controls; tail surfaces 4 m aft of the reference (x_ref = 0.25 m).
"""

from __future__ import annotations

import math
import subprocess

import pytest

pytest.importorskip("aerosandbox", reason="needs `uv sync --extra aero`")

from _verify_aero_common import DEG, REF, aircraft, ctrl, fc, run, scalar, sec

from aeroforge.solvers.base import SolverInputError

LONG = ("CL", "CD", "Cm")
LAT = ("CY", "Cl", "Cn")
KEYS = LONG + LAT
METHODS = ("asb.aerobuildup", "asb.liftingline")
WING = {"role": "main_wing", "sections": [sec((0, 0, 0), 1), sec((0, 5, 0), 1)]}
D = 5 * DEG


def inc(method, ac, controls, alpha_deg=2.0):
    c = [fc(alpha_deg=alpha_deg)]
    base = run(method, ac, c)
    out = run(method, ac, c, controls=controls)
    return {k: scalar(out, k) - scalar(base, k) for k in KEYS}, out


def tail_surface(dihedral_deg, kind, *, root=(4.0, 0.0, 0.0), span=1.5, role="v_tail",
                 symmetric=True, **cs):
    """Mirrored tail surface whose defined half leaves ``root`` at dihedral Γ (y–z plane,
    measured from +y towards +z; 90° = vertical fin, 180° would point inboard)."""
    g = dihedral_deg * DEG
    x0, y0, z0 = root
    tip = (x0 + 0.2, y0 + span * math.cos(g), z0 + span * math.sin(g))
    return {"role": role, "symmetric": symmetric,
            "sections": [sec(root, 0.8), sec(tip, 0.6)],
            "control_surfaces": {"s": ctrl(kind, 0.3, 0.0, 1.0, **cs)}}


def ac_with(**surfaces):
    return aircraft({"wing": WING, **surfaces}, REF)


def assert_lateral_zero(d):
    for k in LAT:
        assert abs(d[k]) < 1e-12, (k, d[k])


def assert_antisym_parity(dp, dm):
    for k in LAT:
        assert dp[k] == pytest.approx(-dm[k], rel=1e-9, abs=1e-12), k
    for k in LONG:
        assert dp[k] == pytest.approx(dm[k], rel=1e-9, abs=1e-12), k


# ---- symmetric channels on every orientation that supports them --------------------------
SYMMETRIC_CASES = {
    "horizontal_tail": lambda: ac_with(t=tail_surface(0, "elevator", role="horizontal_tail")),
    "anhedral_tail_-10": lambda: ac_with(t=tail_surface(-10, "elevator", role="horizontal_tail")),
    "t_tail": lambda: ac_with(
        fin={"role": "vertical_tail", "symmetric": False,
             "sections": [sec((4, 0, 0), 0.9), sec((4.2, 0, 1.2), 0.8)]},
        t=tail_surface(0, "elevator", root=(4.2, 0.0, 1.2), role="horizontal_tail")),
    "v_tail_45": lambda: ac_with(t=tail_surface(45, "ruddervator")),
    "inverted_v_-45": lambda: ac_with(t=tail_surface(-45, "ruddervator")),
    "canted_60": lambda: ac_with(t=tail_surface(60, "ruddervator", root=(4.0, 1.0, 0.0))),
}


@pytest.mark.parametrize("method", METHODS)
@pytest.mark.parametrize("case", sorted(SYMMETRIC_CASES))
def test_elevator_channel_symmetric_pair(case, method):
    """Elevator (or elevator channel of a ruddervator): lateral increments vanish by reflection
    (1e-12), ΔCm < 0 and ΔCL > 0 (tail aft of the reference, TE down)."""
    d, _ = inc(method, SYMMETRIC_CASES[case](), {"elevator": D})
    assert_lateral_zero(d)
    assert d["Cm"] < 0 and d["CL"] > 0


@pytest.mark.parametrize("method", METHODS)
def test_flap_symmetric_pair_on_dihedral_wing(method):
    w = {"role": "main_wing", "sections": [sec((0, 0, 0), 1), sec((0, 5, 5 * math.tan(5 * DEG)), 1)],
         "control_surfaces": {"f": ctrl("flap", 0.25, 0.1, 0.5)}}
    d, _ = inc(method, aircraft({"wing": w}, REF), {"flap": D})
    assert_lateral_zero(d)
    assert d["CL"] > 0


# ---- antisymmetric channels -----------------------------------------------------------------
#: spanwise area centroid of the tail_surface panel (chords 0.8 → 0.6, span 1.5 m):
#: t_c = span (c_r + 2 c_t) / (3 (c_r + c_t)) = 1.5 · 2.0 / 4.2 = 0.714 m
T_C = 1.5 * (0.8 + 2 * 0.6) / (3 * (0.8 + 0.6))


def _cl_sign(dihedral_deg, y0):
    """sign(ΔCl) = sign(sin Γ) · sign(r_c · s) (module docstring); r_c · s = y0 cos Γ + t_c."""
    g = dihedral_deg * DEG
    rs = y0 * math.cos(g) + T_C
    assert abs(rs) > 0.1, "case too close to the sign change for a centroid-based prediction"
    return math.copysign(1.0, math.sin(g)) * math.copysign(1.0, rs)


def _rcase(dihedral, kind="rudder", y0=0.0):
    return (lambda: ac_with(t=tail_surface(dihedral, kind, root=(4.0, y0, 0.0))),
            _cl_sign(dihedral, y0))


RUDDER_CASES = {
    "twin_vertical_fins": _rcase(90, y0=1.5),
    "canted_out_60": _rcase(60, y0=1.0),
    "canted_out_75": _rcase(75, y0=1.0),
    "canted_in_105": _rcase(105, y0=1.5),
    "canted_in_120": _rcase(120, y0=1.0),
    "canted_in_120_far_outboard": _rcase(120, y0=2.5),  # r_c·s = −0.54 → ΔCl < 0
    "ventral_twin_-90": _rcase(-90, y0=1.5),
    "v_tail_45": _rcase(45, "ruddervator"),
    "inverted_v_-45": _rcase(-45, "ruddervator"),
}


@pytest.mark.parametrize("method", METHODS)
@pytest.mark.parametrize("case", sorted(RUDDER_CASES))
def test_rudder_channel_antisymmetric_pair(case, method):
    """+δr: ΔCY > 0, ΔCn < 0, sign(ΔCl) from the centroid rule (module docstring); exact
    odd/even parity in δ."""
    build, zsign = RUDDER_CASES[case]
    ac = build()
    dp, _ = inc(method, ac, {"rudder": D})
    dm, _ = inc(method, ac, {"rudder": -D})
    assert dp["CY"] > 0 and dp["Cn"] < 0
    assert math.copysign(1.0, dp["Cl"]) == zsign
    assert_antisym_parity(dp, dm)


@pytest.mark.parametrize("method", METHODS)
@pytest.mark.parametrize("case", ["v_tail_45", "inverted_v_-45"])
def test_ruddervator_rudder_channel_pitch_residue_is_second_order(case, method):
    """First-order cancellation of the antisymmetric pair's longitudinal increment: the
    rudder channel's ΔCm is < 10 % of the elevator channel's on the same surface."""
    ac = RUDDER_CASES[case][0]()
    dr, _ = inc(method, ac, {"rudder": D})
    de, _ = inc(method, ac, {"elevator": D})
    assert abs(dr["Cm"]) < 0.1 * abs(de["Cm"])


@pytest.mark.parametrize("method", METHODS)
def test_aileron_antisymmetric_pair(method):
    w = {"role": "main_wing",
         "sections": [sec((0, 0, 0), 1), sec((0, 5, 5 * math.tan(5 * DEG)), 1)],
         "control_surfaces": {"a": ctrl("aileron", 0.25, 0.55, 0.95)}}
    ac = aircraft({"wing": w}, REF)
    dp, _ = inc(method, ac, {"aileron": D})
    dm, _ = inc(method, ac, {"aileron": -D})
    assert dp["Cl"] < 0
    assert_antisym_parity(dp, dm)


def _flying_wing(**cs):
    """Swept tailless wing, elevons η 0.5–0.95 (hinge at 75 % chord, x ≈ 1.3–1.8 m), reference
    x = 0.6 m ahead of them: a TE-down elevon adds lift aft of the reference → ΔCm < 0."""
    w = {"role": "main_wing",
         "sections": [sec((0, 0, 0), 1.5), sec((1.5, 4, 0), 0.8)],
         "control_surfaces": {"ev": ctrl("elevon", 0.25, 0.5, 0.95, **cs)}}
    ref = {"area": 9.2, "span": 8.0, "chord": 1.2, "moment_reference": [0.6, 0.0, 0.0]}
    return aircraft({"wing": w}, ref)


@pytest.mark.parametrize("method", METHODS)
def test_elevon_channels(method):
    ac = _flying_wing()
    de, _ = inc(method, ac, {"elevator": D})
    assert_lateral_zero(de)
    assert de["Cm"] < 0
    ap, _ = inc(method, ac, {"aileron": D})
    am, _ = inc(method, ac, {"aileron": -D})
    assert ap["Cl"] < 0
    assert_antisym_parity(ap, am)


# ---- the 15° ambiguity threshold ------------------------------------------------------------
@pytest.mark.parametrize(("dihedral", "ok"), [(0, False), (-10, False), (14, False),
                                              (16, True), (164, True), (166, False)])
def test_rudder_channel_threshold(dihedral, ok):
    """Rudder channel defined iff |sin Γ| ≥ sin 15°. Inside: correct sign; outside: raises
    when commanded (never a silent near-zero). Root at y = 2 m so that panels canted inboard
    (Γ > 90°) do not cross the plane of symmetry (reviewer error corrected: the first version
    used y = 0.5 m, so the Γ = 164°/166° panels crossed y = 0)."""
    ac = ac_with(t=tail_surface(dihedral, "ruddervator", root=(4.0, 2.0, 0.0)))
    if ok:
        d, _ = inc("asb.liftingline", ac, {"rudder": D})
        assert d["CY"] > 0 and d["Cn"] < 0
    else:
        with pytest.raises(SolverInputError, match="cannot infer sign"):
            run("asb.liftingline", ac, [fc(alpha_deg=2)], controls={"rudder": D})


@pytest.mark.parametrize(("dihedral", "ok"), [(74, True), (76, False), (90, False),
                                              (-74, True), (-76, False)])
def test_elevator_channel_threshold(dihedral, ok):
    ac = ac_with(t=tail_surface(dihedral, "ruddervator", root=(4.0, 0.5, 0.0)))
    if ok:
        d, _ = inc("asb.liftingline", ac, {"elevator": D})
        assert d["Cm"] < 0
    else:
        with pytest.raises(SolverInputError, match="cannot infer sign"):
            run("asb.liftingline", ac, [fc(alpha_deg=2)], controls={"elevator": D})


def test_threshold_exactly_15_deg_is_deterministic_and_never_wrong_signed():
    """At Γ = 15° the projection equals sin 15° up to rounding; whichever way the comparison
    falls, the result must be a raise or a correctly signed increment, and repeatable."""
    ac = ac_with(t=tail_surface(15, "ruddervator", root=(4.0, 0.5, 0.0)))
    outcomes = []
    for _ in range(2):
        try:
            d, _ = inc("asb.liftingline", ac, {"rudder": D})
            assert d["CY"] > 0 and d["Cn"] < 0
            outcomes.append("ok")
        except SolverInputError:
            outcomes.append("raise")
    assert outcomes[0] == outcomes[1]


def test_twisted_swept_tapered_fin_sign_unchanged():
    """The sign comes from the panel normal; 6° twist, 40° sweep and taper 0.5 on twin
    vertical fins must not change it (normal stays within ~6° of ±y)."""
    fins = {"role": "vertical_tail", "symmetric": True,
            "sections": [sec((4, 1.5, 0), 1.0, twist=0.0),
                         sec((4 + 1.2 * math.tan(40 * DEG), 1.5, 1.2), 0.5, twist=6 * DEG)],
            "control_surfaces": {"s": ctrl("rudder", 0.3, 0.0, 1.0)}}
    ac = ac_with(fin=fins)
    for m in METHODS:
        dp, _ = inc(m, ac, {"rudder": D})
        dm, _ = inc(m, ac, {"rudder": -D})
        assert dp["CY"] > 0 and dp["Cn"] < 0
        assert_antisym_parity(dp, dm)


def test_kinked_single_surface_endplate_fins():
    """H-tail entered as ONE mirrored polyhedral surface (horizontal panel, then a vertical
    end-plate panel). Elevator on the horizontal panel and rudder on the vertical panel are
    each sign-defined per panel."""
    t = {"role": "horizontal_tail",
         "sections": [sec((4, 0, 0), 0.8), sec((4, 1.5, 0), 0.8), sec((4.1, 1.5, 1.0), 0.7)],
         "control_surfaces": {"e": ctrl("elevator", 0.3, 0.0, 0.55),
                              "r": ctrl("rudder", 0.3, 0.65, 1.0)}}
    ac = ac_with(t=t)
    de, _ = inc("asb.liftingline", ac, {"elevator": D})
    assert_lateral_zero(de)
    assert de["Cm"] < 0
    dr, _ = inc("asb.liftingline", ac, {"rudder": D})
    assert dr["CY"] > 0 and dr["Cn"] < 0


@pytest.mark.xfail(strict=True, reason=(
    "defect R1: a mirrored surface lying in the plane y = 0 (a centre-line fin with the model "
    "default symmetric=True) is reflected onto itself and analysed twice, silently "
    "(translate.py _wing_to_asb passes wing.symmetric through; aircraft.py Wing.symmetric "
    "defaults to True): AeroBuildup CY(β = 2°) −0.014192 vs −0.007101 and rudder ΔCn "
    "−0.021299 vs −0.010650 (×2.0), LiftingLine ×1.31"))
def test_mirrored_surface_lying_in_symmetry_plane_not_silently_doubled():
    """A centre-line fin (y = 0 for every section) marked symmetric is reflected onto itself:
    AeroSandbox would analyse two coincident fins, doubling the fin's contribution. Expected:
    rejected by the model or the translation, or at least warned about."""
    fin = {"role": "vertical_tail", "symmetric": True,
           "sections": [sec((4, 0, 0), 0.9), sec((4.2, 0, 1.2), 0.7)],
           "control_surfaces": {"r": ctrl("rudder", 0.3, 0.0, 1.0)}}
    try:
        ac = ac_with(fin=fin)
        out = run("asb.liftingline", ac, [fc(alpha_deg=2, beta_deg=2)])
    except (SolverInputError, ValueError):
        return
    assert any("plane" in w.lower() or "coincid" in w.lower() for w in out.warnings), out.warnings


# ---- mirror default handling ------------------------------------------------------------------
@pytest.mark.parametrize("mirror", [None, "symmetric"])
def test_elevator_mirror_never_reinterpreted(mirror):
    """The rudder-only reinterpretation must never touch an elevator: default and explicit
    'symmetric' elevators bind as symmetric without the reinterpretation warning."""
    kw = {} if mirror is None else {"mirror": mirror}
    ac = ac_with(t=tail_surface(0, "elevator", role="horizontal_tail", **kw))
    d, out = inc("asb.liftingline", ac, {"elevator": D})
    assert not any("antisymmetric parity" in w for w in out.warnings)
    assert_lateral_zero(d)
    assert d["Cm"] < 0


def test_explicit_symmetric_rudder_is_reinterpreted_with_warning():
    """An explicit mirror='symmetric' on a mirrored rudder cannot be told apart from the
    schema default; it is translated as antisymmetric with a warning (both TEs left)."""
    ac = ac_with(t=tail_surface(90, "rudder", root=(4.0, 1.5, 0.0), mirror="symmetric"))
    d, out = inc("asb.liftingline", ac, {"rudder": D})
    assert any("antisymmetric parity" in w for w in out.warnings)
    assert d["Cn"] < 0


def test_contradictory_aileron_mirror_raises_only_when_commanded():
    w = {"role": "main_wing", "sections": [sec((0, 0, 0), 1), sec((0, 5, 0), 1)],
         "control_surfaces": {"a": ctrl("aileron", 0.25, 0.5, 0.9, mirror="symmetric")}}
    ac = aircraft({"wing": w}, REF)
    with pytest.raises(SolverInputError):
        run("asb.liftingline", ac, [fc()], controls={"aileron": D})
    out = run("asb.liftingline", ac, [fc()])
    assert any("not bound" in x for x in out.warnings)


# ---- mixed-channel commands -------------------------------------------------------------------
def test_role_and_surface_commands_superpose_exactly():
    """{"elevator": a, "s:elevator": b} on one ruddervator == {"elevator": a + b} (same
    AeroSandbox deflection after summation; 1e-12 relative)."""
    ac = ac_with(t=tail_surface(45, "ruddervator"))
    c = [fc(alpha_deg=2)]
    o1 = run("asb.liftingline", ac, c, controls={"elevator": 2 * DEG, "s:elevator": 3 * DEG})
    o2 = run("asb.liftingline", ac, c, controls={"elevator": 5 * DEG})
    for k in KEYS:
        assert scalar(o1, k) == pytest.approx(scalar(o2, k), rel=1e-12, abs=1e-15)


def _rect_elevon_pair():
    """Rectangular unswept wing (c = 1 m, b = 8 m) with elevons η 0.5–0.95, entered (a) mirrored
    with an elevon and (b) as ONE unmirrored wing (left tip → root → right tip) with a plain
    elevator on each half (full-trace η: left 0.025–0.25, right 0.75–0.975). Unswept and
    untapered so that AeroBuildup's wing-level sweep/taper (computed from the first to the last
    cross-section, see defect R3) are the same for both representations."""
    ref = {"area": 8.0, "span": 8.0, "chord": 1.0, "moment_reference": [0.1, 0.0, 0.0]}
    mirrored = aircraft({"wing": {
        "role": "main_wing", "sections": [sec((0, 0, 0), 1.0), sec((0, 4, 0), 1.0)],
        "control_surfaces": {"ev": ctrl("elevon", 0.25, 0.5, 0.95)}}}, ref)
    one = aircraft({"wing": {
        "role": "main_wing", "symmetric": False,
        "sections": [sec((0, -4, 0), 1.0), sec((0, 0, 0), 1.0), sec((0, 4, 0), 1.0)],
        "control_surfaces": {"el": ctrl("elevator", 0.25, 0.025, 0.25),
                             "er": ctrl("elevator", 0.25, 0.75, 0.975)}}}, ref)
    return mirrored, one


@pytest.mark.parametrize("method", METHODS)
@pytest.mark.parametrize(("mix", "halves"), [
    ({"elevator": 4 * DEG}, {"er": 4 * DEG, "el": 4 * DEG}),
    ({"aileron": 2 * DEG}, {"er": 2 * DEG, "el": -2 * DEG}),
])
def test_elevon_single_channel_equals_explicit_halves(method, mix, halves):
    """Oracle by geometry: one elevon channel on the mirrored wing equals the same physical
    deflection on explicit halves (aileron +δa: right TE down, left TE up). One AeroSandbox
    surface per panel in both → identical up to round-off: 1e-9 relative + 1e-12 absolute."""
    mirrored, one = _rect_elevon_pair()
    a, _ = inc(method, mirrored, mix)
    b, _ = inc(method, one, halves)
    for k in KEYS:
        assert a[k] == pytest.approx(b[k], rel=1e-9, abs=1e-12), k


@pytest.mark.parametrize("method", METHODS)
def test_elevon_mixed_command_lift_superposes(method):
    """Mixed (δe = 4°, δa = 2°) vs explicit halves at 6° right / 2° left. AeroSandbox adds the
    co-located surfaces' effective-α shifts exactly (linear in deflection, kulfan_airfoil.py)
    but multiplies their drag factors, so the two runs differ only through section profile
    drag; its projection on lift-type coefficients is via the induced angle (≪ 1). Tolerance
    for CL, Cl, Cm: 1e-3 relative of the increment (fixed after a first version wrongly
    demanded 1e-6, ignoring that the drag vector is tilted by the induced angle)."""
    mirrored, one = _rect_elevon_pair()
    a, out = inc(method, mirrored, {"elevator": 4 * DEG, "aileron": 2 * DEG})
    b, _ = inc(method, one, {"er": 6 * DEG, "el": 2 * DEG})
    for k in ("CL", "Cl", "Cm"):
        assert a[k] == pytest.approx(b[k], rel=1e-3), k
    assert any("co-located" in w for w in out.warnings)


@pytest.mark.xfail(strict=True, reason=(
    "defect R2: a mixed elevon/ruddervator command is evaluated as two co-located AeroSandbox "
    "surfaces whose drag factors multiply, which redistributes profile drag between the two "
    "halves: ΔCn differs from the same physical deflection on explicit halves by 19 % "
    "(LiftingLine +2.615e-4 vs +3.211e-4) / 14 % (AeroBuildup −5.297e-4 vs −4.633e-4; rectangular wing, δe 4°, δa 2°); the adapter only warns that 'section profile drag "
    "is approximate' (asb3d.py translate) and does not flag CD/Cn unvalidated"))
@pytest.mark.parametrize("method", METHODS)
def test_elevon_mixed_command_yaw_matches_or_is_flagged(method):
    """Requirement: the mixed run's ΔCn agrees with the explicit-halves oracle within 5 %, or
    the result carries an unvalidated flag naming Cn."""
    mirrored, one = _rect_elevon_pair()
    a, out = inc(method, mirrored, {"elevator": 4 * DEG, "aileron": 2 * DEG})
    b, _ = inc(method, one, {"er": 6 * DEG, "el": 2 * DEG})
    print(method, a["Cn"], b["Cn"])
    flagged = any("Cn" in f.quantities for f in out.flags if f.code != "asb.control_section_moment_missing")
    assert flagged or abs(a["Cn"] - b["Cn"]) <= 0.05 * abs(b["Cn"])


# ---- the canonical model change ---------------------------------------------------------------
def _strip_docstrings(src: str) -> str:
    import ast

    tree = ast.parse(src)
    for node in ast.walk(tree):
        body = getattr(node, "body", None)
        if isinstance(body, list):
            node.body = [n for n in body if not (isinstance(n, ast.Expr)
                                                 and isinstance(n.value, ast.Constant)
                                                 and isinstance(n.value.value, str))] or [ast.Pass()]
    return ast.dump(tree, include_attributes=False)


def _strip_descriptions(obj):
    if isinstance(obj, dict):
        return {k: _strip_descriptions(v) for k, v in obj.items() if k != "description"}
    if isinstance(obj, list):
        return [_strip_descriptions(v) for v in obj]
    return obj


def test_model_change_is_docstring_only():
    """PR #18 is in review on the model files: 9be2bd0..56078aa may change only docstring /
    schema description text there. Oracle: the ASTs of every changed model file with all
    string-expression statements (docstrings, attribute docstrings) removed are identical, and
    the schema JSON with every "description" removed is identical."""
    import json
    import pathlib

    root = pathlib.Path(__file__).resolve().parents[1]

    def git(*a):
        r = subprocess.run(["git", *a], cwd=root, capture_output=True, text=True)
        if r.returncode != 0:
            pytest.skip(f"git history not available: {r.stderr.strip()}")
        return r.stdout

    old, new = "9be2bd0", "56078aa"
    files = git("diff", "--name-only", old, new, "--", "python/aeroforge/model", "schemas").split()
    assert files, "expected the docstring/schema-text change"
    for f in files:
        a, b = git("show", f"{old}:{f}"), git("show", f"{new}:{f}")
        if f.endswith(".py"):
            assert _strip_docstrings(a) == _strip_docstrings(b), f
        elif f.endswith(".json"):
            assert _strip_descriptions(json.loads(a)) == _strip_descriptions(json.loads(b)), f
        else:
            raise AssertionError(f"unexpected model/schema file changed: {f}")
