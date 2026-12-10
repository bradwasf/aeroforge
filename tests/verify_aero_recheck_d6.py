"""Re-check of fix D6 (ailerons on unmirrored wings / explicitly entered wing halves).

Expectation (written before running): the same physical wing and the same physical
deflections give the same aerodynamics whether the wing is entered mirrored or as one
unmirrored wing (left tip → root → right tip). LiftingLine builds the same vortex system either
way → base and increments equal to round-off: 1e-9 relative + 1e-12 absolute. AeroBuildup has
wing-level empirical terms (sweep, taper, MAC, effective span) computed from the first and last
cross-sections; for an unswept, untapered wing these coincide in both representations, so the
same tolerance applies; for a swept/tapered wing they need not (recorded as defect R3 if they
differ, because D6 now advertises explicit halves as supported).

Side of an aileron panel: a panel with one end at y = 0 is unambiguously left or right; only a
panel crossing (or lying in) y = 0 is ambiguous.
"""

from __future__ import annotations

import pytest

pytest.importorskip("aerosandbox", reason="needs `uv sync --extra aero`")

from _verify_aero_common import DEG, aircraft, ctrl, fc, run, scalar, sec

from aeroforge.solvers.base import SolverInputError

KEYS = ("CL", "CD", "CY", "Cl", "Cm", "Cn")
METHODS = ("asb.aerobuildup", "asb.liftingline")


def _pair(x_tip, c_root, c_tip, half_span=5.0):
    """(mirrored, one-wing) representations of one wing; ailerons on y ∈ ±[0.5, 0.9]·b/2."""
    ref = {"area": half_span * (c_root + c_tip), "span": 2 * half_span,
           "chord": 0.5 * (c_root + c_tip), "moment_reference": [0.25 * c_root, 0.0, 0.0]}
    mirrored = aircraft({"w": {
        "role": "main_wing",
        "sections": [sec((0, 0, 0), c_root), sec((x_tip, half_span, 0), c_tip)],
        "control_surfaces": {"ail": ctrl("aileron", 0.25, 0.5, 0.9)}}}, ref)
    one = aircraft({"w": {
        "role": "main_wing", "symmetric": False,
        "sections": [sec((x_tip, -half_span, 0), c_tip), sec((0, 0, 0), c_root),
                     sec((x_tip, half_span, 0), c_tip)],
        "control_surfaces": {"al": ctrl("aileron", 0.25, 0.05, 0.25),
                             "ar": ctrl("aileron", 0.25, 0.75, 0.95)}}}, ref)
    return mirrored, one


def _compare(method, mirrored, one):
    c = [fc(alpha_deg=3)]
    ba, bb = run(method, mirrored, c), run(method, one, c)
    da = run(method, mirrored, c, controls={"aileron": 5 * DEG})
    db = run(method, one, c, controls={"aileron": 5 * DEG})
    base = {k: (scalar(ba, k), scalar(bb, k)) for k in KEYS}
    incs = {k: (scalar(da, k) - scalar(ba, k), scalar(db, k) - scalar(bb, k)) for k in KEYS}
    return base, incs, db


@pytest.mark.parametrize("method", METHODS)
def test_rectangular_wing_halves_equal_mirrored(method):
    base, incs, out = _compare(method, *_pair(0.0, 1.0, 1.0))
    for k in KEYS:
        assert base[k][1] == pytest.approx(base[k][0], rel=1e-9, abs=1e-12), ("base", k)
        assert incs[k][1] == pytest.approx(incs[k][0], rel=1e-9, abs=1e-12), ("inc", k)
    assert incs["Cl"][0] < 0
    g = out.settings["control_gains_deg_per_rad"]["aileron"]
    assert g["al"] == pytest.approx(-g["ar"])  # left TE up, right TE down for +δa


def test_swept_tapered_wing_halves_equal_mirrored_liftingline():
    base, incs, _ = _compare("asb.liftingline", *_pair(1.5, 1.5, 0.6))
    for k in KEYS:
        assert base[k][1] == pytest.approx(base[k][0], rel=1e-9, abs=1e-12), ("base", k)
        assert incs[k][1] == pytest.approx(incs[k][0], rel=1e-9, abs=1e-12), ("inc", k)


@pytest.mark.xfail(strict=True, reason=(
    "defect R3 (upstream AeroBuildup, undocumented; D6 now advertises explicit halves): "
    "AeroBuildup computes wing-level sweep, taper, MAC and dihedral from the first to the last "
    "cross-section (aerosandbox Wing.mean_sweep_angle/taper_ratio, aero_buildup.py wing_aero), "
    "so a swept, tapered wing entered tip-to-tip is treated as unswept and untapered "
    "(20.6° LE sweep, taper 0.4, α 3°): base CL 0.27259 vs 0.26578 (+2.6 %), CD +3.8 %, "
    "Cm +1.7 %, aileron ΔCl +0.5 % vs the mirrored wing (LiftingLine agrees to 1e-9)"))
def test_swept_tapered_wing_halves_equal_mirrored_aerobuildup():
    base, incs, _ = _compare("asb.aerobuildup", *_pair(1.5, 1.5, 0.6))
    print({k: base[k] for k in KEYS})
    print({k: incs[k] for k in KEYS})
    for k in KEYS:
        assert base[k][1] == pytest.approx(base[k][0], rel=1e-3, abs=1e-9), ("base", k)
        assert incs[k][1] == pytest.approx(incs[k][0], rel=1e-3, abs=1e-9), ("inc", k)


@pytest.mark.parametrize(("eta", "side_sign"), [((0.5, 0.9), +1), ((0.1, 0.5), -1)])
def test_aileron_panel_touching_plane_is_accepted(eta, side_sign):
    """Wing y −5 → +5 with only its two tip sections: the η cut at 0.5 inserts a section at
    y = 0, so the aileron panel touches the plane with one end. Its side is defined (right for
    η 0.5–0.9, left for 0.1–0.5); +δa must roll right-wing-up either way (right TE down raises
    the right wing; left TE up lowers the left wing): ΔCl < 0. Note docs/conventions.md says a
    panel *touching* y = 0 is ambiguous; the code (correctly) rejects only crossing panels."""
    ac = aircraft({"w": {"role": "main_wing", "symmetric": False,
                         "sections": [sec((0, -5, 0), 1), sec((0, 5, 0), 1)],
                         "control_surfaces": {"a": ctrl("aileron", 0.25, *eta)}}},
                  {"area": 10.0, "span": 10.0, "chord": 1.0, "moment_reference": [0.25, 0, 0]})
    c = [fc(alpha_deg=2)]
    d = (scalar(run("asb.liftingline", ac, c, controls={"aileron": 5 * DEG}), "Cl")
         - scalar(run("asb.liftingline", ac, c), "Cl"))
    assert d < 0
    g = run("asb.liftingline", ac, c, controls={"aileron": 5 * DEG}).settings[
        "control_gains_deg_per_rad"]["aileron"]["a"]
    # right panel: TE down = AeroSandbox positive (gain > 0); left panel defined tip → root has
    # its local normal up as well, so TE up = negative AeroSandbox deflection
    assert (g > 0) == (side_sign > 0)


def test_aileron_panel_crossing_plane_raises():
    ac = aircraft({"w": {"role": "main_wing", "symmetric": False,
                         "sections": [sec((0, -5, 0), 1), sec((0, 5, 0), 1)],
                         "control_surfaces": {"a": ctrl("aileron", 0.25, 0.4, 0.6)}}},
                  {"area": 10.0, "span": 10.0, "chord": 1.0, "moment_reference": [0.25, 0, 0]})
    with pytest.raises(SolverInputError, match="x–z plane"):
        run("asb.liftingline", ac, [fc()], controls={"aileron": 5 * DEG})
    # not commanded: the analysis still runs and says why the channel is unbound
    out = run("asb.liftingline", ac, [fc()])
    assert any("not bound" in w for w in out.warnings)
