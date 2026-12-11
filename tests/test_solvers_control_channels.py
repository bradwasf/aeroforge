"""Control channels on mirrored, canted, V-tail and explicitly two-sided surfaces (fixes D1, D6),
model-form flags for control deflections (D4, D5) and table-builder limits (D3, D7).

Semantics under test (docs/conventions.md, "Mirrored control surfaces"): the port half of a
mirrored surface is the reflection R = diag(1, −1, 1) of the starboard half. A symmetric pair
(port deflected shape = R · starboard) reflects forces F → RF and moments (pseudovectors)
M → −RM, so it doubles CL, CD, Cm and cancels CY, Cl, Cn; an antisymmetric pair (port = −R ·
starboard) does the opposite to first order. The channel's parity therefore follows from the
reflection alone — elevator/flap symmetric, aileron/rudder antisymmetric — for any orientation
of the surface. Expected signs are derived physically as in tests/verify_aero_translate.py:
a TE displacement produces a force opposite to it; for a rudder TE left on a surface aft of and
above the reference, ΔCY > 0, ΔCn < 0, ΔCl > 0.
"""

from __future__ import annotations

import math
import sys
import time
from pathlib import Path

import pytest

pytest.importorskip("aerosandbox", reason="needs `uv sync --extra aero`")

from _verify_aero_common import DEG, REF, aircraft, conventional, ctrl, fc, run, scalar, sec

from aeroforge.solvers.base import SolverInputError

KEYS = ("CL", "CD", "CY", "Cl", "Cm", "Cn")
WING = {"role": "main_wing", "sections": [sec((0, 0, 0), 1), sec((0, 5, 0), 1)]}


def _inc(method, ac, controls, alpha_deg=2.0):
    c = [fc(alpha_deg=alpha_deg)]
    base = run(method, ac, c)
    out = run(method, ac, c, controls=controls)
    return {k: scalar(out, k) - scalar(base, k) for k in KEYS}, out


def _vtail(dihedral_deg=35.0, kind="ruddervator", **cs_kw):
    g = dihedral_deg * DEG
    vt = {"role": "v_tail",
          "sections": [sec((4, 0, 0), 0.8), sec((4.2, 1.5 * math.cos(g), 1.5 * math.sin(g)), 0.6)],
          "control_surfaces": {"rv": ctrl(kind, 0.3, 0.0, 1.0, **cs_kw)}}
    return aircraft({"wing": WING, "vt": vt}, REF)


# ---- D1: parity from the channel, any orientation -------------------------------------------
@pytest.mark.parametrize("method", ("asb.aerobuildup", "asb.liftingline"))
def test_vtail_ruddervator_channels_decouple(method):
    """Mirrored V-tail (35° dihedral) with ruddervators. Elevator channel (symmetric pair):
    lateral increments vanish by reflection (round-off, 1e-12) and ΔCm < 0, ΔCL > 0 (tail aft,
    TE down). Rudder channel (antisymmetric pair): ΔCY > 0, ΔCn < 0, ΔCl > 0 (tail above the
    reference). Reflection parity also requires the rudder's lateral increments to be odd and
    its longitudinal increments even in δ; checked to 1e-9 relative (round-off only)."""
    ac = _vtail()
    e, _ = _inc(method, ac, {"elevator": 5 * DEG})
    assert e["Cm"] < 0 and e["CL"] > 0
    for k in ("CY", "Cl", "Cn"):
        assert abs(e[k]) < 1e-12
    rp, _ = _inc(method, ac, {"rudder": 5 * DEG})
    rm, _ = _inc(method, ac, {"rudder": -5 * DEG})
    assert rp["CY"] > 0 and rp["Cn"] < 0 and rp["Cl"] > 0
    for k in ("CY", "Cl", "Cn"):
        assert rp[k] == pytest.approx(-rm[k], rel=1e-9)
    for k in ("CL", "CD", "Cm"):
        assert rp[k] == pytest.approx(rm[k], rel=1e-9, abs=1e-12)
    # yaw channel ≫ its even (second-order) pitch residue
    assert abs(rp["Cm"]) < 0.1 * abs(e["Cm"])


def test_vtail_mixed_command_warns_about_drag_superposition():
    """Both channels on one ruddervator → two co-located AeroSandbox surfaces deflected; the
    adapter must say that their drag factors are multiplied (approximate)."""
    _, out = _inc("asb.aerobuildup", _vtail(), {"elevator": 5 * DEG, "rudder": 5 * DEG})
    assert any("co-located" in w for w in out.warnings)


def test_canted_twin_fins_rudder_yaws():
    """Mirrored twin fins canted 20° outboard, default mirror: both TEs move left."""
    c = 20 * DEG
    fins = {"role": "vertical_tail", "symmetric": True,
            "sections": [sec((4, 1.5, 0), 0.9),
                         sec((4.2, 1.5 + 1.2 * math.sin(c), 1.2 * math.cos(c)), 0.7)],
            "control_surfaces": {"rud": ctrl("rudder", 0.3, 0.0, 1.0)}}
    d, out = _inc("asb.aerobuildup", aircraft({"wing": WING, "fin": fins}, REF),
                  {"rudder": 5 * DEG})
    assert d["CY"] > 0 and d["Cn"] < 0
    assert any("antisymmetric parity" in w for w in out.warnings)


def test_twin_fin_default_mirror_warns_explicit_antisymmetric_does_not():
    d1, o1 = _inc("asb.aerobuildup", conventional(twin_fins=True, with_tail=False),
                  {"rudder": 5 * DEG})
    d2, o2 = _inc("asb.aerobuildup",
                  conventional(twin_fins=True, with_tail=False, fin_mirror="antisymmetric"),
                  {"rudder": 5 * DEG})
    assert any("antisymmetric parity" in w for w in o1.warnings)
    assert not any("antisymmetric parity" in w for w in o2.warnings)
    for k in KEYS:  # same physical configuration → identical result
        assert d1[k] == pytest.approx(d2[k], rel=1e-12, abs=1e-15)


def _with_htail_control(kind, **kw):
    return aircraft({"wing": WING,
                     "htail": {"role": "horizontal_tail",
                               "sections": [sec((4, 0, 0), 0.8), sec((4, 1.5, 0), 0.8)],
                               "control_surfaces": {"s": ctrl(kind, 0.3, 0.0, 1.0, **kw)}}},
                    REF)


@pytest.mark.parametrize(("ac_fn", "role", "match"), [
    # rudder on a horizontal surface: TE moves along ±z, perpendicular to −y → ambiguous
    (lambda: _with_htail_control("rudder"), "rudder", "cannot infer sign"),
    # elevator on vertical twin fins: TE moves along ±y, perpendicular to −z → ambiguous
    (lambda: aircraft({"wing": WING, "fin": {
        "role": "vertical_tail", "symmetric": True,
        "sections": [sec((4, 1.5, 0), 0.9), sec((4.2, 1.5, 1.2), 0.7)],
        "control_surfaces": {"s": ctrl("elevator", 0.3, 0.0, 1.0)}}}, REF),
     "elevator", "cannot infer sign"),
    # explicit contradictions of the channel parity on a mirrored surface
    (lambda: _with_htail_control("elevator", mirror="antisymmetric"), "elevator", "moment cancels"),
    (lambda: _with_htail_control("aileron", mirror="symmetric"), "aileron", "moment cancels"),
])
def test_ambiguous_or_contradictory_channels_raise_only_when_commanded(ac_fn, role, match):
    """Never a silent zero: commanding the channel raises a clear error; an analysis that does
    not command it still runs and reports that the channel is unbound."""
    ac = ac_fn()
    with pytest.raises(SolverInputError, match=match):
        run("asb.aerobuildup", ac, [fc(alpha_deg=2)], controls={role: 5 * DEG})
    out = run("asb.aerobuildup", ac, [fc(alpha_deg=2)])
    assert any("not bound" in w and match in w for w in out.warnings)


# ---- D6: unmirrored wings -------------------------------------------------------------------
@pytest.mark.parametrize("method", ("asb.aerobuildup", "asb.liftingline"))
def test_explicit_two_half_wing_matches_mirrored_wing(method):
    """The same physical wing entered mirrored (aileron η 0.5–0.9) and as one unmirrored wing
    y −5 → 0 → 5 with left (η 0.05–0.25) and right (η 0.75–0.95) ailerons, i.e. the same
    y ∈ ±[2.5, 4.5] m. The left aileron's AeroSandbox sign is inferred per panel (left TE up
    for +δa). Identical geometry and deflections → increments agree to round-off; tolerance
    1e-9 relative + 1e-12 absolute (measured agreement to the 6th printed digit before the
    test was written)."""
    wm = {"role": "main_wing", "sections": [sec((0, 0, 0), 1), sec((0, 5, 0), 1)],
          "control_surfaces": {"ail": ctrl("aileron", 0.25, 0.5, 0.9)}}
    wu = {"role": "main_wing", "symmetric": False,
          "sections": [sec((0, -5, 0), 1), sec((0, 0, 0), 1), sec((0, 5, 0), 1)],
          "control_surfaces": {"ail_l": ctrl("aileron", 0.25, 0.05, 0.25),
                               "ail_r": ctrl("aileron", 0.25, 0.75, 0.95)}}
    a, _ = _inc(method, aircraft({"w": wm}, REF), {"aileron": 5 * DEG})
    b, ob = _inc(method, aircraft({"w": wu}, REF), {"aileron": 5 * DEG})
    assert a["Cl"] < 0
    for k in KEYS:
        assert b[k] == pytest.approx(a[k], rel=1e-9, abs=1e-12), k
    gains = ob.settings["control_gains_deg_per_rad"]["aileron"]
    assert gains["ail_l"] == pytest.approx(-gains["ail_r"])


def test_aileron_panel_on_symmetry_plane_is_ambiguous():
    """An unmirrored wing whose only panel crosses y = 0 cannot say which aileron is 'right'."""
    w = {"role": "main_wing", "symmetric": False,
         "sections": [sec((0, -5, 0), 1), sec((0, 5, 0), 1)],
         "control_surfaces": {"a": ctrl("aileron", 0.25, 0.3, 0.7)}}
    with pytest.raises(SolverInputError, match="x–z plane"):
        run("asb.aerobuildup", aircraft({"w": w}, REF), [fc()], controls={"aileron": 0.05})


# ---- D4 / D5: model-form flags ----------------------------------------------------------------
def _flap_tail(zt):
    return aircraft({
        "wing": {"role": "main_wing", "sections": [sec((0, 0, 0), 1), sec((0, 5, 0), 1)],
                 "control_surfaces": {"flp": ctrl("flap", 0.25, 0.05, 0.45)}},
        "htail": {"role": "horizontal_tail",
                  "sections": [sec((4, 0, zt), 0.8), sec((4, 1.5, zt), 0.8)]}}, REF)


def test_liftingline_coplanar_tail_flagged_unvalidated():
    """Flap edge legs at y = 0.25 m, z = 0; tail quarter-chord line y ∈ [0, 1.5] m at z = zt.
    The band is 0.75 × the flap's local chord (1 m; R4, widened from 0.5 in the round-3 fix
    N6): zt = 0, 0.05, 0.3 and 0.6 m are inside → flagged; 0.8 m is not. (Before R4 the band
    was 0.1 c̄ and 0.5 m was asserted unflagged; before N6, 0.6 m.)"""
    from aeroforge.solvers.aero.asb3d import FLAG_COPLANAR_WAKE, FLAG_SECTION_MOMENT

    for zt, expect in ((0.0, True), (0.05, True), (0.3, True), (0.6, True), (0.8, False)):
        out = run("asb.liftingline", _flap_tail(zt), [fc(alpha_deg=2)],
                  controls={"flap": 5 * DEG})
        codes = {f.code for f in out.flags}
        assert (FLAG_COPLANAR_WAKE in codes) is expect, zt
        assert FLAG_SECTION_MOMENT in codes and out.unvalidated
    base = run("asb.liftingline", _flap_tail(0.0), [fc(alpha_deg=2)])
    assert base.flags == [] and not base.unvalidated
    js = out.to_json_dict()
    assert js["unvalidated"] and js["flags"][0]["status"] == "unvalidated"


def test_coplanar_flag_ignores_cancelling_root_legs_but_not_antisymmetric_ones():
    """Full-span elevator on a mirrored tail: its root legs (y = 0) cancel across the plane for
    a symmetric deflection, so the fin root standing on them is not flagged. A V-tail rudder
    channel (antisymmetric) has a net root leg, and the downstream fin root sitting on it
    must be flagged."""
    from aeroforge.solvers.aero.asb3d import FLAG_COPLANAR_WAKE

    out = run("asb.liftingline", conventional(), [fc(alpha_deg=2)],
              controls={"elevator": 5 * DEG})
    assert FLAG_COPLANAR_WAKE not in {f.code for f in out.flags}
    g = 35 * DEG
    ac = aircraft({"wing": WING,
                   "vt": {"role": "v_tail",
                          "sections": [sec((4, 0, 0), 0.8),
                                       sec((4.2, 1.5 * math.cos(g), 1.5 * math.sin(g)), 0.6)],
                          "control_surfaces": {"rv": ctrl("ruddervator", 0.3, 0.0, 1.0)}},
                   "fin": {"role": "vertical_tail", "symmetric": False,
                           "sections": [sec((5, 0, 0), 0.6), sec((5.1, 0, 0.8), 0.5)]}}, REF)
    out = run("asb.liftingline", ac, [fc(alpha_deg=2)], controls={"rudder": 5 * DEG})
    assert FLAG_COPLANAR_WAKE in {f.code for f in out.flags}
    out = run("asb.liftingline", ac, [fc(alpha_deg=2)], controls={"elevator": 5 * DEG})
    assert FLAG_COPLANAR_WAKE not in {f.code for f in out.flags}


@pytest.mark.parametrize(("role", "quantity"), [("flap", "Cm"), ("elevator", "Cm"),
                                                ("rudder", "Cn")])
def test_section_moment_flag_names_moments_about_hinge_axes(role, quantity):
    """Missing section moment acts about the hinge axis: spanwise y for wing/tail surfaces
    (→ Cm), vertical z for the fin (→ Cn)."""
    from aeroforge.solvers.aero.asb3d import FLAG_SECTION_MOMENT

    out = run("asb.aerobuildup", conventional(), [fc(alpha_deg=2)], controls={role: 5 * DEG})
    (f,) = [f for f in out.flags if f.code == FLAG_SECTION_MOMENT]
    assert f.quantities == (quantity,)


def test_vlm_and_undeflected_runs_carry_no_flags():
    """No control-channel flag without a deflection.

    Implementer update (round 5, F-R5-2/F-R5-3, intended change): conventional()'s AeroBuildup
    result now carries two geometry flags. The fin's root lies on the tailplane (AeroBuildup CY
    −35 %, Cn −32 % against converged VLM, `asb.aerobuildup_surface_junction`). The 3° wing
    dihedral makes the wing a shallow V-surface (`asb.aerobuildup_vtail_cy`). Both mark CY, Cl
    and Cn only. Every other flag is still absent."""
    from aeroforge.solvers.aero.asb3d import FLAG_AB_JUNCTION, FLAG_VTAIL_CY

    assert run("asb.vlm", conventional(), [fc(alpha_deg=2)]).flags == []
    flags = run("asb.aerobuildup", conventional(), [fc(alpha_deg=2)]).flags
    assert {f.code for f in flags} == {FLAG_AB_JUNCTION, FLAG_VTAIL_CY["asb.aerobuildup"]}
    assert all(f.quantities == ("CY", "Cl", "Cn") for f in flags)


# ---- table builder: flags, budget, limits -----------------------------------------------------
def test_table_provenance_carries_flags_and_blocks():
    from aeroforge.solvers.aero.asb3d import FLAG_SECTION_MOMENT
    from aeroforge.solvers.aero.database import build_aero_table, validate_aero_table

    t = build_aero_table("asb.aerobuildup", conventional(), alpha=[0.0], beta=[0.0],
                         mach=[0.1], damping=False,
                         controls={"flap": {"delta": [0.0, 0.1]},
                                   "rudder": {"delta": [-0.1, 0.0, 0.1]}})
    validate_aero_table(t)
    prov = t["provenance"]
    (f,) = [f for f in prov["flags"] if f["code"] == FLAG_SECTION_MOMENT]
    assert f["blocks"] == ["controls.flap", "controls.rudder"]
    assert prov["unvalidated"] is True and prov["extrapolated_deflections"] == {}
    assert FLAG_SECTION_MOMENT in prov["notes"]


def test_table_budget_is_shared_between_executions():
    """Total budget 0.25 s, each execution sleeps 0.1 s before solving: the first execute gets
    ≈0.25 s, later ones only what is left, so the 4-execute build must fail, and the error must
    come from the remaining budget (not 4 × 0.25 s); bound 3 s wall."""
    from aeroforge.solvers.aero.asb3d import AsbAeroBuildupAdapter
    from aeroforge.solvers.aero.database import build_aero_table
    from aeroforge.solvers.base import SolverTimeoutError
    from aeroforge.solvers.execution import RunLimits
    from aeroforge.solvers.registry import Registry

    class Slow(AsbAeroBuildupAdapter):
        def run(self, case, ctx):
            time.sleep(0.1)
            ctx.check_deadline()
            return super().run(case, ctx)

    reg = Registry()
    reg.register(Slow.manifest, Slow)
    t0 = time.monotonic()
    with pytest.raises(SolverTimeoutError):
        build_aero_table("asb.aerobuildup", conventional(), alpha=[0.0], beta=[0.0],
                         mach=[0.1], damping=False, registry=reg,
                         controls={"elevator": {"delta": [-0.1, 0.1]}},
                         limits=RunLimits(timeout_s=0.25))
    assert time.monotonic() - t0 < 3.0


def test_table_deflections_within_limits_accepted_and_asb_input_noted():
    from aeroforge.solvers.aero.database import build_aero_table
    from aeroforge.solvers.aero.translate import aircraft_to_asb

    t = build_aero_table("asb.aerobuildup", conventional(), alpha=[0.0], beta=[0.0],
                         mach=[0.1], damping=False,
                         controls={"elevator": {"delta": [-0.5, 0.0, 0.5]}})  # limits ±0.5
    assert t["provenance"]["extrapolated_deflections"] == {}
    ap = aircraft_to_asb(conventional()).airplane
    t2 = build_aero_table("asb.aerobuildup", ap, alpha=[0.0], beta=[0.0], mach=[0.1],
                          damping=False,
                          controls={"elevator": {"delta": [0.0, 0.1], "surfaces": ["elev"]}})
    assert "limits not checked" in t2["provenance"]["notes"]


# ---- D2 / D8 complements ----------------------------------------------------------------------
@pytest.mark.skipif(sys.platform == "win32", reason="POSIX sleep binary")
def test_cancel_enforced_while_stdin_blocked(tmp_path: Path):
    """Cancellation (not only the timeout) must apply while the stdin writer is blocked."""
    import threading

    from aeroforge.solvers.execution import CancelToken, RunLimits, run_subprocess

    tok = CancelToken()
    threading.Timer(0.3, tok.cancel).start()
    t0 = time.monotonic()
    r = run_subprocess(["sleep", "10"], cwd=tmp_path, stdin_text="x" * (1 << 20), cancel=tok,
                       limits=RunLimits(timeout_s=None))
    assert r.cancelled and time.monotonic() - t0 < 3.0


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX")
def test_stdin_fully_delivered_to_reading_child(tmp_path: Path):
    from aeroforge.solvers.execution import run_subprocess

    payload = "".join(f"{i}\n" for i in range(200_000))  # ≈1.3 MB, far above a pipe buffer
    r = run_subprocess([sys.executable, "-c",
                        "import sys; d = sys.stdin.read(); print(len(d))"],
                       cwd=tmp_path, stdin_text=payload)
    assert r.returncode == 0 and int(r.stdout) == len(payload)
