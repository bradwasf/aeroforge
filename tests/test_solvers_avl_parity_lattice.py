"""AVL adapter regressions for verification defects D1, D3, D8 and geometry finding RC1.

Expectations are physical identities (mirror symmetry, sign conventions of
docs/conventions.md, mirrored control-surface channel parity) or exact arithmetic, stated next to each check;
tolerances were fixed before running.
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from aeroforge.model import load_aircraft
from aeroforge.solvers import RunLimits, SolverInputError, execute
from aeroforge.solvers.aero._asb import FlightCondition
from aeroforge.solvers.aero.avl import (
    AvlAdapter,
    aircraft_to_avl,
    lattice_error,
    raise_for_subprocess,
    section_orientation,
)
from aeroforge.solvers.base import SolverCancelledError, SolverError, SolverTimeoutError
from aeroforge.solvers.execution import SubprocessResult

R = math.radians
ADAPTER = AvlAdapter()
HAVE_AVL = ADAPTER.detect().available
needs_avl = pytest.mark.skipif(not HAVE_AVL, reason="AVL binary not built: run "
                               "scripts/build_avl.sh (installs .tools/bin/avl)")
CS = {"deflection_min": -0.4, "deflection_max": 0.4}
#: Mirror-image geometries give identical lattices with mirrored coordinates; AVL's MRF files
#: carry 16 significant digits, so equal-by-symmetry coefficients agree to round-off.
SYM_ABS = 1e-9


def _wing(secs, *, sym=True, ctrl=None, role="main_wing", twist=None):
    w = {"role": role, "symmetric": sym,
         "sections": [{"leading_edge": list(le), "chord": c, "airfoil": "af",
                       **({"twist": R(twist[i])} if twist else {})}
                      for i, (le, c) in enumerate(secs)]}
    if ctrl:
        w["control_surfaces"] = ctrl
    return w


def _aircraft(wings, *, naca="2412", xref=0.25):
    """Fixture document. Without a main wing, a flat (NACA 0012, untwisted) one is added at
    z = 0; it is symmetric in y and, at α = 0, in z, so mirror identities are unaffected."""
    wings = dict(wings)
    if not any(w["role"] == "main_wing" for w in wings.values()):
        wings["main"] = _wing([((0, 0, 0), 1.0), ((0, 5, 0), 1.0)])
        wings["main"]["sections"] = [{**s, "airfoil": "flat"} for s in wings["main"]["sections"]]
    return load_aircraft({
        "schema_version": 1,
        "meta": {"name": "TEST-ONLY implementer fixture", "data_status": "test_fixture",
                 "vehicle_class": "fixed_wing"},
        "geometry": {"wings": wings,
                     "reference": {"area": 10.0, "span": 10.0, "chord": 1.0,
                                   "moment_reference": [xref, 0.0, 0.0]}},
        "airfoils": {"af": {"naca": naca}, "flat": {"naca": "0012"}}})


def _ctrl(kind, mirror=None, frac=0.3):
    c = {"kind": kind, "chord_fraction": frac, "eta_start": 0.0, "eta_end": 1.0, **CS}
    if mirror:
        c["mirror"] = mirror
    return c


def _controls(geom):
    """{AVL control name: (gain, SgnDup)} read from the generated .avl text."""
    out = {}
    lines = [ln.strip() for ln in geom.to_avl_text().splitlines()]
    for i, ln in enumerate(lines):
        if ln == "CONTROL":
            tok = lines[i + 1].split()
            out[tok[0]] = (float(tok[1]), float(tok[-1]))
    return out


def run(ac, conds, **settings):
    return execute(ADAPTER, ac, {"conditions": conds, "options": {"nchord": 8, "nspan": 12},
                                 "convergence": False, **settings})


# ---------------------------------------------------------------------------------------------
# D1: mirrored control-surface parity follows the channel
# ---------------------------------------------------------------------------------------------
def test_mixed_kinds_get_one_avl_control_per_channel():
    # elevon = elevator (symmetric, SgnDup +1) + aileron (antisymmetric, −1);
    # ruddervator = elevator (+1) + rudder (−1). The stated `mirror` of a mixed kind is ignored.
    wing = _wing([((0, 0, 0), 1.0), ((0.5, 5, 0), 0.6)], ctrl={"ev": _ctrl("elevon")})
    g = aircraft_to_avl(_aircraft({"w": wing}))
    assert _controls(g) == {"ev_E": (1.0, 1.0), "ev_A": (1.0, -1.0)}
    assert g.control_roles == {"ev_E": "elevator", "ev_A": "aileron"}
    assert g.control_ids == {"ev_E": "ev:elevator", "ev_A": "ev:aileron"}
    # V-tail 35° dihedral: both channels sign-definite (|cos| = cos 35°, sin 35° > sin 15°)
    t = math.tan(R(35.0))
    vt = _wing([((4, 0, 0), 0.8), ((4.2, 1.5, 1.5 * t), 0.5)], role="horizontal_tail",
               ctrl={"rv": _ctrl("ruddervator", mirror="symmetric")})
    g = aircraft_to_avl(_aircraft({"w": _wing([((0, 0, 0), 1.0), ((0, 5, 0), 1.0)]), "v": vt}))
    sgn = {k: v[1] for k, v in _controls(g).items()}
    assert sgn == {"rv_E": 1.0, "rv_R": -1.0}


def test_rudder_parity_on_mirrored_fins():
    fin = [((5, 1, 0), 1.0), ((5.3, 1, 1.5), 0.7)]
    # schema default mirror = "symmetric" is translated antisymmetric, with a warning
    g = aircraft_to_avl(_aircraft({"v": _wing(fin, role="vertical_tail",
                                              ctrl={"rud": _ctrl("rudder")})}))
    assert _controls(g)["rud"][1] == -1.0
    assert any("rud" in w and "antisymmetric" in w and "Mirrored control surfaces" in w
               for w in g.warnings)
    # explicit antisymmetric: same parity, no warning
    g = aircraft_to_avl(_aircraft({"v": _wing(fin, role="vertical_tail",
                                              ctrl={"rud": _ctrl("rudder", "antisymmetric")})}))
    assert _controls(g)["rud"][1] == -1.0 and not any("Mirrored control surfaces" in w
                                                     for w in g.warnings)


def test_explicit_parity_contradictions_raise():
    wing = [((0, 0, 0), 1.0), ((0, 5, 0), 1.0)]
    with pytest.raises(SolverInputError, match="elevator 'e' must be symmetric"):
        aircraft_to_avl(_aircraft({"w": _wing(wing, ctrl={"e": _ctrl("elevator",
                                                                     "antisymmetric")})}))
    with pytest.raises(SolverInputError, match="must be antisymmetric"):
        aircraft_to_avl(_aircraft({"w": _wing(wing, ctrl={"a": _ctrl("aileron",
                                                                     "symmetric")})}))


@needs_avl
def test_ventral_twin_fins_rudder_gives_negative_yaw():
    # docs/conventions.md: +δr is TE left → ΔCY > 0, ΔCn < 0 (fins aft of the reference).
    # Ventral fins (defined downward) exercise mirrored channel parity on a reversed (σ = −1) surface: the
    # AVL gain is derived from the hinge vector as written, so the sign must survive reversal.
    fin = _wing([((5, 1, 0), 1.0), ((5.3, 1, -1.2), 0.7)], role="vertical_tail",
                ctrl={"rud": _ctrl("rudder", "antisymmetric")})
    o = run(_aircraft({"v": fin}, naca="0012"), [FlightCondition(velocity=30.0)],
            derivatives=True)
    assert o["CY_delta_rudder"][0] > 0.01 and o["Cn_delta_rudder"][0] < -0.005


@needs_avl
def test_ruddervator_channels_act_as_elevator_and_rudder():
    t = math.tan(R(35.0))
    vt = _wing([((4, 0, 0), 0.8), ((4.2, 1.5, 1.5 * t), 0.5)], role="horizontal_tail",
               ctrl={"rv": _ctrl("ruddervator")})
    main = _wing([((0, 0, 0), 1.0), ((0, 5, 0), 1.0)])
    o = run(_aircraft({"w": main, "v": vt}, naca="0012"),
            [FlightCondition(velocity=30.0, alpha=R(2.0))], derivatives=True)
    assert o["Cm_delta_elevator"][0] < -0.1 and o["CL_delta_elevator"][0] > 0.01
    assert o["Cn_delta_rudder"][0] < -0.005 and o["CY_delta_rudder"][0] > 0.005
    # elevator channel produces no yaw, rudder channel no pitch (exact by symmetry)
    assert abs(o["Cn_delta_elevator"][0]) < SYM_ABS and abs(o["Cm_delta_rudder"][0]) < SYM_ABS


# ---------------------------------------------------------------------------------------------
# RC1: section order sets AVL's normal (x̂ × ŝ); σ = −1 surfaces are written reversed
# ---------------------------------------------------------------------------------------------
def test_section_orientation_matches_canonical_sigma():
    # docs/modules/geometry.md: σ = sign(ŝ_y) of the first non-vertical panel, else sign(ŝ_z)
    assert section_orientation(np.array([[0, 0, 0], [0, 5, 0]])) == 1.0
    assert section_orientation(np.array([[0, 0, 0], [0, -5, 0]])) == -1.0
    assert section_orientation(np.array([[0, 0, 0], [0, 0, 1.5]])) == 1.0
    assert section_orientation(np.array([[0, 0, 0], [0, 0, -1.5]])) == -1.0
    # vertical first panel, then outboard toward −y: the first non-vertical panel decides
    assert section_orientation(np.array([[0, 0, 0], [0, 0, 1], [0, -2, 1.5]])) == -1.0


def test_negative_sigma_surfaces_are_written_reversed():
    left = _wing([((0, 0, 0), 1.2), ((0.3, -5, 0), 0.6)], sym=False, twist=[0.0, -3.0])
    g = aircraft_to_avl(_aircraft({"l": left}))
    secs = g.surfaces[0].sections
    model = [s for s in secs if not s.inserted]  # sections inserted for AVL's interpolation
    assert [s.le[1] for s in model] == [-5.0, 0.0]  # tip → root: AVL ŝ along +y
    assert [round(s.ainc_deg, 12) for s in model] == [-3.0, 0.0]
    assert np.all(np.diff([s.le[1] for s in secs]) > 0)  # inserted ones keep AVL's order


@needs_avl
def test_left_single_wing_is_the_mirror_image_of_the_right():
    # A cambered, twisted half-wing defined toward −y is the mirror image (y → −y) of the same
    # half-wing toward +y: CL, CD, Cm equal; CY, Cl, Cn opposite (β = 0). Before the RC1 fix
    # AVL put its camber on the lower side and inverted the twist.
    secs_r = [((0, 0, 0), 1.2), ((0.3, 5, 0.2), 0.6)]
    secs_l = [((x, -y, z), c) for (x, y, z), c in secs_r]
    fc = [FlightCondition(velocity=30.0, alpha=R(3.0))]
    r = run(_aircraft({"r": _wing(secs_r, sym=False, twist=[0.0, -3.0])}), fc)
    lf = run(_aircraft({"l": _wing(secs_l, sym=False, twist=[0.0, -3.0])}), fc)
    assert r["CL"][0] > 0.05  # non-trivial lift (half-wing area ≈ 4.5 m² of S_ref = 10 m²)
    for k in ("CL", "CD", "Cm"):
        assert lf[k][0] == pytest.approx(r[k][0], abs=SYM_ABS), k
    for k in ("CY", "Cl", "Cn"):
        assert lf[k][0] == pytest.approx(-r[k][0], abs=SYM_ABS), k


@needs_avl
def test_dorsal_and_ventral_cambered_fins_push_the_same_way():
    # Canonical û₀ of a fin is −ŷ whether it is defined upward or downward (σ = sign ŝ_z), so
    # camber is on the same side. Mirror image in z at α = β = 0: CY, Cn equal, Cl opposite.
    dorsal = _wing([((5, 0, 0), 1.0), ((5.3, 0, 1.5), 0.7)], sym=False, role="vertical_tail")
    ventral = _wing([((5, 0, 0), 1.0), ((5.3, 0, -1.5), 0.7)], sym=False,
                    role="vertical_tail")
    fc = [FlightCondition(velocity=30.0)]
    d = run(_aircraft({"f": dorsal}), fc)
    v = run(_aircraft({"f": ventral}), fc)
    assert abs(d["CY"][0]) > 1e-3
    assert v["CY"][0] == pytest.approx(d["CY"][0], abs=SYM_ABS)
    assert v["Cn"][0] == pytest.approx(d["Cn"][0], abs=SYM_ABS)
    assert v["Cl"][0] == pytest.approx(-d["Cl"][0], abs=SYM_ABS)


@needs_avl
def test_elevator_on_a_left_tail_half_pitches_nose_down():
    # docs/conventions.md: +δe is TE down → CL_δe > 0, Cm_δe < 0 (tail aft of the reference),
    # equal for the left and the right half-tail (control sign on a reversed σ = −1 surface).
    def half(sign):
        secs = [((4, 0, 0), 0.8), ((4.2, sign * 1.5, 0), 0.5)]
        return _aircraft({"t": _wing(secs, sym=False, role="horizontal_tail",
                                     ctrl={"e": _ctrl("elevator")})}, naca="0012")

    fc = [FlightCondition(velocity=30.0, alpha=R(2.0))]
    r = run(half(+1), fc, derivatives=True)
    lf = run(half(-1), fc, derivatives=True)
    assert r["Cm_delta_elevator"][0] < -0.1 and r["CL_delta_elevator"][0] > 0.01
    for k in ("CL_delta_elevator", "Cm_delta_elevator"):
        assert lf[k][0] == pytest.approx(r[k][0], abs=SYM_ABS), k


# ---------------------------------------------------------------------------------------------
# D3: lattice refinement study (numerical error estimate)
# ---------------------------------------------------------------------------------------------
def test_lattice_error_richardson_on_exact_power_laws():
    # f(h) = f* + C h^p on h = 1, 1/2, 1/4, observed order exact. Round-2 D9: the indicator never
    # assumes an order better than 1, i.e. it is max(|d2|, Richardson). Richardson with the
    # observed order (exact here) is used for 0.5 ≤ p ≤ 1; for p > 1 the indicator is |d2|,
    # which is (2^p − 1) × the exact error: conservative on an exact power law.
    for p in (0.6, 0.8, 1.0, 2.0, 3.0, 6.0):
        f1, f2, f4 = (1.0 + 0.3 * h**p for h in (1.0, 0.5, 0.25))
        err, order, ok = lattice_error(f1, f2, f4, 1.0)
        assert order == pytest.approx(p, rel=1e-12) and bool(ok)
        if p <= 1.0:
            assert err == pytest.approx(f4 - 1.0, rel=1e-12)
        else:
            assert err == pytest.approx(f2 - f4, rel=1e-12) and err > f4 - 1.0


def test_lattice_error_refuses_pre_asymptotic_and_divergent_sequences():
    # observed order < 0.5 (d1/d2 = 1.2): no estimate, never converged, however small
    err, p, ok = lattice_error(1.0, 1.0 - 1.2e-3, 1.0 - 2.2e-3, 1.0)
    assert np.isnan(err) and p < 0.5 and not ok
    # oscillating, growing change: not converging
    err, p, ok = lattice_error(1.0, 1.1, 0.95, 1.0)
    assert np.isnan(err) and np.isnan(p) and not ok
    # oscillating, decaying: |d2| bounds the error (alternating geometric sequence)
    f = [1.0 + 0.4 * (-0.5) ** k for k in range(3)]
    err, _, ok = lattice_error(*f, 0.5)
    assert err == pytest.approx(abs(f[1] - f[2])) and err >= abs(f[2] - 1.0) and bool(ok)
    # zero by symmetry, round-off differences: converged
    err, _, ok = lattice_error(1e-17, -2e-17, 3e-17, 1e-4)
    assert err <= 1e-16 and bool(ok)
    # tolerance decides
    _, _, ok = lattice_error(1.0 + 0.3, 1.0 + 0.075, 1.0 + 0.01875, 0.005)
    assert not ok


@needs_avl
def test_study_flags_and_error_fields_on_a_wing_tail():
    # Default study (lattice / 4, / 2, full) on wing + tail + fin. The default lattice is not
    # converged for x_np (inter-component vortex core): the result must say so.
    from aero_canonical import conventional

    o = execute(ADAPTER, conventional(), {"conditions": [FlightCondition(velocity=30.0,
                                                                         alpha=R(2.0))],
                                          "derivatives": True})
    st = o.settings["lattice_study"]
    assert st["enabled"] and st["ratio"] == 2.0 and len(st["lattices"]) == 3
    for k in ("CL", "Cm", "CL_alpha", "x_np_struct"):
        assert f"{k}_num_err" in o.values and f"{k}_num_order" in o.values
    flag = {f.code: f for f in o.flags}
    assert "avl.lattice_unconverged" in flag and "x_np_struct" in flag[
        "avl.lattice_unconverged"].quantities
    assert not o.values["lattice_converged"][0]
    assert "avl.no_experimental_benchmark" in flag and o.unvalidated


@needs_avl
def test_study_not_assessed_is_flagged_not_silent():
    from aero_canonical import conventional

    fc = [FlightCondition(velocity=30.0, alpha=R(2.0))]
    for s in ({"options": {"nchord": 6, "nspan": 10}}, {"convergence": False}):
        o = execute(ADAPTER, conventional(), {"conditions": fc, **s})
        assert [f.status for f in o.flags if f.code == "avl.lattice_not_assessed"] == [
            "numerical_error_unknown"]
        assert not o.settings["lattice_study"]["enabled"]
        assert not any(k.endswith("_num_err") for k in o.values)


def test_vortex_core_option_writes_core_keyword_and_is_range_checked():
    # avl_doc "CORE": VRCOREC VRCOREW SRCORE in the geometry file; aoper.f clamps CC to [0, 5]
    # and CW to [0, 10].
    from aero_canonical import conventional

    g = aircraft_to_avl(conventional(), options={"vortex_core": (0.0, 1e-4)})
    lines = [ln.strip() for ln in g.to_avl_text().splitlines()]
    i = lines.index("CORE")
    assert [float(v) for v in lines[i + 1].split("|")[0].split()] == [0.0, 1e-4, 1.0]
    assert "CORE" not in [ln.strip() for ln in aircraft_to_avl(conventional()).to_avl_text()
                          .splitlines()]
    with pytest.raises(SolverInputError, match="VRCOREW"):
        aircraft_to_avl(conventional(), options={"vortex_core": (0.0, 11.0)})


@needs_avl
def test_small_vortex_core_removes_the_lattice_dependence_of_x_np():
    # D3 diagnosis: with the default core (2 × strip width) x_np moves by
    # ≈ 0.02 m per halving on the wing + tail; with a near-zero core it is lattice-independent
    # to < 1e-3 c̄ across the same three lattices, i.e. the default-lattice gap is the
    # lattice-scaled core regularisation, not lattice resolution of the lift distribution.
    from aero_canonical import conventional

    fc = [FlightCondition(velocity=30.0, alpha=R(2.0))]
    o = execute(ADAPTER, conventional(), {"conditions": fc, "derivatives": True,
                                          "options": {"vortex_core": (0.0, 1e-4)}})
    cbar = o.settings["reference"]["cbar"]
    assert o.values["x_np_struct_num_err"][0] < 1e-3 * cbar
    d = execute(ADAPTER, conventional(), {"conditions": fc, "derivatives": True})
    assert o["x_np_struct"][0] - d["x_np_struct"][0] > 0.01 * cbar


# ---------------------------------------------------------------------------------------------
# D8: abnormal subprocess ends map to errors naming the cause
# ---------------------------------------------------------------------------------------------
def _res(**kw):
    return SubprocessResult(args=["x"], returncode=kw.pop("rc", -15), stdout="", stderr="boom",
                            wall_time_s=0.1, **kw)


def test_subprocess_failures_name_their_cause():
    lim = RunLimits(max_rss_bytes=50_000_000, timeout_s=3.0, cpu_seconds=7)
    with pytest.raises(SolverError, match=r"memory limit .*max_rss_bytes = 50000000 bytes"):
        raise_for_subprocess(_res(rss_exceeded=True), "XFOIL", lim)
    with pytest.raises(SolverTimeoutError, match=r"3\.0 s"):
        raise_for_subprocess(_res(timed_out=True), "AVL", lim)
    with pytest.raises(SolverCancelledError):
        raise_for_subprocess(_res(cancelled=True), "AVL", lim)
    with pytest.raises(SolverError, match=r"signal 9; RunLimits.cpu_seconds = 7 s"):
        raise_for_subprocess(_res(rc=-9), "AVL", lim)
    raise_for_subprocess(_res(rc=0), "AVL", lim)  # normal end: no error
