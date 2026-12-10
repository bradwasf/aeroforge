"""Re-check of fixes D3 (total table-build budget), D7 (deflection limits, recorded
extrapolation) and of the D4/D5 model-form flags and their propagation into table provenance
(docs/contracts/aero-table.md: ``provenance.flags`` entries ``{code, status, quantities,
message, blocks}``, ``provenance.unvalidated``, ``provenance.extrapolated_deflections``).

Expectations (written before running):
* D3: with 0.3 s injected per execution and a 1.0 s budget, a ≥ 4-execution build raises
  SolverTimeoutError within budget + one execution + 0.5 s slack; a generous budget and
  ``timeout_s=None`` complete; cancellation stops the build.
* D7: both limit endpoints are inside (inclusive); a role over surfaces with different limits
  uses their intersection; mixed-kind surfaces are checked against the canonical surface's
  limits; extrapolation only on request, recorded, and part of the inputs hash.
* D4 (LiftingLine only): flagged for a deflected surface whose edge legs pass within 0.1 c̄ of a
  downstream lifting line (tail offset 0, 0.05, 0.09 c̄), not at 0.11 and 0.5 c̄; never when
  undeflected; never for AeroBuildup. Justification check (pre-set criterion): at the default
  resolution, above the threshold the res-8 vs res-32 spread of ΔCm must be ≤ 2× the spread at
  1 c̄. The decision must not depend on the declared reference chord alone (pure normalisation).
* D5: the flagged quantities are the body moments the missing section moment actually reaches.
* Provenance: one entry per code; when the same code arises in several blocks with different
  quantities, the entry must cover all of them.
"""

from __future__ import annotations

import math
import threading
import time

import pytest

pytest.importorskip("aerosandbox", reason="needs `uv sync --extra aero`")

from _verify_aero_common import DEG, REF, aircraft, conventional, ctrl, fc, run, scalar, sec

from aeroforge.solvers.base import SolverInputError

GRID = dict(alpha=[0.0], beta=[0.0], mach=[0.1], damping=False)


def _build(model, adapter="asb.aerobuildup", **kw):
    from aeroforge.solvers.aero.database import build_aero_table

    return build_aero_table(adapter, model, **{**GRID, **kw})


# ---- D3 -----------------------------------------------------------------------------------
def _slow_registry(delay):
    from aeroforge.solvers.aero.asb3d import AsbAeroBuildupAdapter
    from aeroforge.solvers.registry import Registry

    class Slow(AsbAeroBuildupAdapter):
        def run(self, case, ctx):
            time.sleep(delay)
            ctx.check_deadline()
            return super().run(case, ctx)

    reg = Registry()
    reg.register(Slow.manifest, Slow)
    return reg


def test_budget_is_total():
    from aeroforge.solvers.base import SolverTimeoutError
    from aeroforge.solvers.execution import RunLimits

    _build(conventional())  # warm NeuralFoil/AeroSandbox imports outside the timed region
    t0 = time.monotonic()
    with pytest.raises(SolverTimeoutError):
        _build(conventional(), registry=_slow_registry(0.3),
               controls={"elevator": {"delta": [-0.1, 0.0, 0.1]},
                         "rudder": {"delta": [-0.1, 0.0, 0.1]}},
               limits=RunLimits(timeout_s=1.0))
    assert time.monotonic() - t0 < 1.0 + 0.3 + 0.5 + 1.0  # + one in-process AB solve


@pytest.mark.parametrize("timeout", [60.0, None])
def test_generous_or_no_budget_completes(timeout):
    from aeroforge.solvers.execution import RunLimits

    t = _build(conventional(), registry=_slow_registry(0.05),
               controls={"elevator": {"delta": [-0.1, 0.0, 0.1]}},
               limits=RunLimits(timeout_s=timeout))
    assert "elevator" in t["controls"]


def test_cancel_stops_build():
    from aeroforge.solvers.base import SolverCancelledError
    from aeroforge.solvers.execution import CancelToken

    tok = CancelToken()
    threading.Timer(0.5, tok.cancel).start()
    t0 = time.monotonic()
    with pytest.raises(SolverCancelledError):
        _build(conventional(), registry=_slow_registry(0.3), cancel=tok,
               controls={"elevator": {"delta": [-0.2, -0.1, 0.0, 0.1, 0.2]}})
    assert time.monotonic() - t0 < 3.0


# ---- D7 -----------------------------------------------------------------------------------
def test_limit_endpoints_inclusive():
    t = _build(conventional(), controls={"flap": {"delta": [0.0, 0.5]}})  # flap limits [0, 0.5]
    assert t["provenance"]["extrapolated_deflections"] == {}


def _two_elevators(lo2, hi2):
    tail = {"role": "horizontal_tail", "sections": [sec((4, 0, 0), 0.8), sec((4, 1.5, 0), 0.8)],
            "control_surfaces": {
                "e_in": ctrl("elevator", 0.3, 0.0, 0.5),
                "e_out": {**ctrl("elevator", 0.3, 0.5, 1.0),
                          "deflection_min": lo2, "deflection_max": hi2}}}
    return aircraft({"wing": {"role": "main_wing",
                              "sections": [sec((0, 0, 0), 1), sec((0, 5, 0), 1)]},
                     "htail": tail}, REF)


def test_role_limits_are_intersection():
    ac = _two_elevators(-0.2, 0.25)  # e_in: ±0.5
    _build(ac, controls={"elevator": {"delta": [-0.2, 0.0, 0.25]}})
    with pytest.raises(SolverInputError, match="limit"):
        _build(ac, controls={"elevator": {"delta": [0.0, 0.3]}})
    with pytest.raises(SolverInputError, match="limit"):
        _build(ac, controls={"elevator": {"delta": [-0.3, 0.0]}})


def test_ruddervator_limits_checked_and_extrapolation_recorded():
    g = 45 * DEG
    ac = aircraft({"wing": {"role": "main_wing", "sections": [sec((0, 0, 0), 1),
                                                               sec((0, 5, 0), 1)]},
                   "vt": {"role": "v_tail",
                          "sections": [sec((4, 0, 0), 0.8),
                                       sec((4.2, 1.5 * math.cos(g), 1.5 * math.sin(g)), 0.6)],
                          "control_surfaces": {"rv": ctrl("ruddervator", 0.3, 0.0, 1.0)}}},
                  REF)
    spec = {"rudder": {"delta": [0.0, 0.6]}}  # rv limits ±0.5
    with pytest.raises(SolverInputError, match="limit"):
        _build(ac, adapter="asb.liftingline", controls=spec)
    t = _build(ac, adapter="asb.liftingline", controls=spec, allow_extrapolated_deflections=True)
    ext = t["provenance"]["extrapolated_deflections"]
    assert ext == {"rudder": {"delta": [0.6], "limits": [-0.5, 0.5], "surfaces": ["rv"]}}
    assert "extrapolated beyond model deflection limits" in t["provenance"]["notes"]
    t_in = _build(ac, adapter="asb.liftingline", controls={"rudder": {"delta": [0.0, 0.4]}})
    t_in2 = _build(ac, adapter="asb.liftingline", controls={"rudder": {"delta": [0.0, 0.4]}},
                   allow_extrapolated_deflections=True)
    assert t_in["provenance"]["inputs_hash"] != t_in2["provenance"]["inputs_hash"]
    # the tabulated increment is the one computed at δ = 0.6 rad (not clamped to 0.5): equal to
    # a direct adapter run at 0.6 rad to 1e-9 relative (a first version of this check assumed
    # |ΔCn| grows with δ, which is false here — the surface stalls beyond ≈0.4 rad)
    from aeroforge.solvers.aero._asb import FlightCondition

    c = [FlightCondition.from_mach(0.1, 0.0)]  # the table's own condition construction
    direct = (scalar(run("asb.liftingline", ac, c, controls={"rudder": 0.6}), "Cn")
              - scalar(run("asb.liftingline", ac, c), "Cn"))
    assert t["controls"]["rudder"]["dCn"][1] == pytest.approx(direct, rel=1e-9)


# ---- D4 -----------------------------------------------------------------------------------
def _flap_tail(zt, chord_ref=1.0):
    """Wing c = 1 m, flap η 0.05–0.45 (edge legs at y = 0.25, 2.25 m), tail 4 m aft spanning
    y ≤ 1.5 m at height zt."""
    return aircraft({
        "wing": {"role": "main_wing", "sections": [sec((0, 0, 0), 1), sec((0, 5, 0), 1)],
                 "control_surfaces": {"flp": ctrl("flap", 0.25, 0.05, 0.45)}},
        "htail": {"role": "horizontal_tail",
                  "sections": [sec((4, 0, zt), 0.8), sec((4, 1.5, zt), 0.8)]}},
        {**REF, "chord": chord_ref})


def _codes(out):
    return {f.code for f in out.flags}


@pytest.mark.parametrize(("zt", "flagged"), [(0.0, True), (0.05, True), (0.09, True),
                                             (0.11, False), (0.5, False)])
def test_coplanar_flag_band(zt, flagged):
    from aeroforge.solvers.aero.asb3d import FLAG_COPLANAR_WAKE

    ac = _flap_tail(zt)
    out = run("asb.liftingline", ac, [fc(alpha_deg=2)], controls={"flap": 5 * DEG})
    assert (FLAG_COPLANAR_WAKE in _codes(out)) is flagged
    assert FLAG_COPLANAR_WAKE not in _codes(run("asb.liftingline", ac, [fc(alpha_deg=2)]))
    ab = run("asb.aerobuildup", ac, [fc(alpha_deg=2)], controls={"flap": 5 * DEG})
    assert FLAG_COPLANAR_WAKE not in _codes(ab)


def _dcm(zt, res):
    ac, c, o = _flap_tail(zt), [fc(alpha_deg=2)], {"spanwise_resolution": res}
    return (scalar(run("asb.liftingline", ac, c, controls={"flap": 5 * DEG}, options=o), "Cm")
            - scalar(run("asb.liftingline", ac, c, options=o), "Cm"))


@pytest.mark.xfail(strict=True, reason=(
    "defect R4: the 0.1 c̄ band of the D4 flag is not supported by a resolution sweep at the "
    "default spanwise resolution 8: unflagged at 0.1 c̄, ΔCm is 0.0718 vs 0.0608 at "
    "resolution 32 (+18 %), three times the +6.0 % res-8/res-32 spread at 1 c̄ "
    "(the fix notes compare only res 8 vs 16, which is not converged); the pre-set criterion "
    "(spread ≤ 2× the 1 c̄ spread) is met only from ≈0.2 c̄ (asb3d.py COPLANAR_WAKE_TOL_CBAR)"))
@pytest.mark.parametrize("zt", [0.1, 0.15])
def test_unflagged_offsets_are_resolution_converged(zt):
    from aeroforge.solvers.aero.asb3d import FLAG_COPLANAR_WAKE

    out = run("asb.liftingline", _flap_tail(zt), [fc(alpha_deg=2)], controls={"flap": 5 * DEG})
    if FLAG_COPLANAR_WAKE in _codes(out):
        return
    far = abs(_dcm(1.0, 8) / _dcm(1.0, 32) - 1)
    here = abs(_dcm(zt, 8) / _dcm(zt, 32) - 1)
    assert here <= 2 * far, (zt, here, far)


@pytest.mark.xfail(strict=True, reason=(
    "defect R4: the D4 band is 0.1 × reference chord (asb3d.py coplanar_wake_flag: "
    "tol = COPLANAR_WAKE_TOL_CBAR * ref.cbar), a normalisation constant: the same geometry "
    "(tail 0.15 m above the flap legs) is unflagged with c_ref = 1 m and flagged with "
    "c_ref = 2 m, although the dimensional loads are identical"))
def test_coplanar_flag_independent_of_reference_chord():
    from aeroforge.solvers.aero.asb3d import FLAG_COPLANAR_WAKE

    c = [fc(alpha_deg=2)]
    o1 = run("asb.liftingline", _flap_tail(0.15, 1.0), c, controls={"flap": 5 * DEG})
    o2 = run("asb.liftingline", _flap_tail(0.15, 2.0), c, controls={"flap": 5 * DEG})
    # identical physics: dimensional pitching moment Cm·c_ref agrees to round-off
    assert scalar(o1, "Cm") * 1.0 == pytest.approx(scalar(o2, "Cm") * 2.0, rel=1e-9)
    assert (FLAG_COPLANAR_WAKE in _codes(o1)) == (FLAG_COPLANAR_WAKE in _codes(o2))


# ---- D5 -----------------------------------------------------------------------------------
def test_section_moment_flag_present_iff_deflected():
    from aeroforge.solvers.aero.asb3d import FLAG_SECTION_MOMENT

    for m in ("asb.aerobuildup", "asb.liftingline"):
        assert FLAG_SECTION_MOMENT not in _codes(run(m, conventional(), [fc(alpha_deg=2)]))
        o = run(m, conventional(), [fc(alpha_deg=2)], controls={"elevator": 0.0})
        assert FLAG_SECTION_MOMENT not in _codes(o)  # δ = 0 is not a deflection
        o = run(m, conventional(), [fc(alpha_deg=2)], controls={"aileron": 2 * DEG})
        assert FLAG_SECTION_MOMENT in _codes(o) and o.unvalidated


@pytest.mark.xfail(strict=True, reason=(
    "defect R5: the D5 flag names body moments from the hinge-axis components of the defined "
    "half only (asb3d.py section_moment_flag, |h_i| ≥ sin 15°), ignoring the channel parity: "
    "for an aileron (antisymmetric pair) on a 10° dihedral wing the missing section moments "
    "cancel in Cm but add in Cn (2 m sin Γ, ≈ 25 % of the aileron ΔCn by the estimate in the "
    "test), and the flag lists Cm instead of Cn"))
def test_section_moment_flag_follows_parity_for_aileron_on_dihedral_wing():
    """Analytic: starboard missing section moment M_s = m·h, h = (0, cos Γ, sin Γ) (AeroSandbox
    section frame; streamwise strips). Antisymmetric port half: M_p = +R M_s (negated mirror of
    a pseudovector), so the pair sums to (0, 0, 2 m sin Γ): Cn is affected, Cm is not.
    Magnitude estimate for this wing (5°, cf 0.25, aileron span 2 m, c = 1 m, S = b = 10):
    thin-airfoil Δcm = −0.0567 → |ΔCn| ≈ 2·0.0567·1²·2·sin 10° / (10·10) = 3.9e-4, vs the
    solver's aileron ΔCn ≈ 1.6e-3 (D6 re-check) — not negligible."""
    from aeroforge.solvers.aero.asb3d import FLAG_SECTION_MOMENT

    zt = 5 * math.tan(10 * DEG)
    ac = aircraft({"wing": {"role": "main_wing",
                            "sections": [sec((0, 0, 0), 1), sec((0, 5, zt), 1)],
                            "control_surfaces": {"a": ctrl("aileron", 0.25, 0.5, 0.9)}}}, REF)
    o = run("asb.aerobuildup", ac, [fc(alpha_deg=2)], controls={"aileron": 5 * DEG})
    (f,) = [f for f in o.flags if f.code == FLAG_SECTION_MOMENT]
    assert "Cn" in f.quantities


# ---- provenance -----------------------------------------------------------------------------
def test_provenance_flags_structure_and_unvalidated():
    from aeroforge.solvers.aero.asb3d import FLAG_COPLANAR_WAKE
    from aeroforge.solvers.aero.database import validate_aero_table

    t = _build(_flap_tail(0.0), adapter="asb.liftingline",
               controls={"flap": {"delta": [0.0, 0.1]}})
    validate_aero_table(t)
    p = t["provenance"]
    assert p["unvalidated"] is True
    for f in p["flags"]:
        assert set(f) == {"code", "status", "quantities", "message", "blocks"}
        assert f["status"] == "unvalidated" and f["blocks"] == ["controls.flap"]
    assert FLAG_COPLANAR_WAKE in {f["code"] for f in p["flags"]}
    t0 = _build(_flap_tail(0.0), adapter="asb.liftingline")
    assert t0["provenance"]["flags"] == [] and t0["provenance"]["unvalidated"] is False


@pytest.mark.xfail(strict=True, reason=(
    "defect R6: database.py build_aero_table run() merges flags by code with "
    "flags.setdefault(code, {...first flag...}) and only appends blocks, so the "
    "asb.control_section_moment_missing entry keeps the first block's quantities: with "
    "elevator (Cm) and rudder (Cn) blocks it lists quantities ['Cm'] for both blocks — a "
    "consumer is told the rudder's Cn is validated"))
def test_provenance_flag_quantities_cover_every_block():
    from aeroforge.solvers.aero.asb3d import FLAG_SECTION_MOMENT

    t = _build(conventional(), controls={"elevator": {"delta": [0.0, 0.1]},
                                         "rudder": {"delta": [0.0, 0.1]}})
    (f,) = [f for f in t["provenance"]["flags"] if f["code"] == FLAG_SECTION_MOMENT]
    assert f["blocks"] == ["controls.elevator", "controls.rudder"]
    assert {"Cm", "Cn"} <= set(f["quantities"]), f["quantities"]
