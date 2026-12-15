"""AVL 3.52 adapter: input translation, control-sign mapping, parsing, physics invariants.

Tests that run AVL are skipped only when the project-local binary is absent
(``scripts/build_avl.sh`` builds it into ``.tools/bin``). Tolerances are stated next to each
check, with the reason, before the numbers were looked at.
"""

from __future__ import annotations

import importlib.util
import math

import numpy as np
import pytest
from aero_canonical import _doc, conventional, rectangular_wing, tapered_swept_wing

from aeroforge.model import load_aircraft
from aeroforge.solvers import CancelToken, RunLimits, SolverInputError, execute
from aeroforge.solvers.aero._asb import FlightCondition
from aeroforge.solvers.aero.avl import (
    AVL_LIMITS,
    AvlAdapter,
    _check_array_limits,
    _te_motion,
    aircraft_to_avl,
    mass_file_text,
)
from aeroforge.solvers.base import SolverCancelledError, SolverTimeoutError

R = math.radians
ADAPTER = AvlAdapter()
HAVE_AVL = ADAPTER.detect().available
needs_avl = pytest.mark.skipif(not HAVE_AVL, reason="AVL binary not built: run "
                               "scripts/build_avl.sh (installs .tools/bin/avl)")
# Without settings['mach'] the adapter takes Mach and dynamic pressure from the AeroSandbox ISA
# (the 'aero' extra), which cannot be installed on Windows arm64 (casadi has no win_arm64 wheel;
# docs/platforms.md, "Windows arm64"). Tests that rely on it skip there instead of failing.
HAVE_ISA = importlib.util.find_spec("aerosandbox") is not None
needs_isa = pytest.mark.skipif(not HAVE_ISA, reason="needs the 'aero' extra (AeroSandbox ISA "
                               "for Mach and dynamic pressure): `uv sync --extra aero`")
LAT = ("CY", "Cl", "Cn")
LON = ("CL", "CD", "Cm")


def ref(aircraft):
    """Reference (S, c̄, b, moment point) exactly as the adapter uses it."""
    return aircraft_to_avl(aircraft).reference


def run(aircraft, conds, **settings):
    s = {"conditions": conds, **settings}
    return execute(ADAPTER, aircraft, s)


# ---------------------------------------------------------------------------------------------
# translation (no binary needed)
# ---------------------------------------------------------------------------------------------
def test_control_gain_signs_follow_conventions():
    # docs/conventions.md: δe > 0 and δa > 0 (right) are TE down, δr > 0 is TE left. AVL
    # deflects by the right-hand rule about the hinge vector (TE moves along ĥ × x̂), so the
    # gain is the sign that makes AVL's TE motion match. Derived per surface below.
    g = aircraft_to_avl(conventional())
    assert g.control_gain_sign == {"ail": 1.0, "elev": 1.0, "rud": -1.0}
    assert g.control_roles == {"ail": "aileron", "elev": "elevator", "rud": "rudder"}
    # The derivation itself: hinge along +y (root → tip of a right wing) moves the TE along
    # +y × +x = −z (structural z up) = down; a fin hinge along +z moves it along +z × +x = +y
    # = right, so a TE-left rudder needs gain −1.
    np.testing.assert_allclose(_te_motion(np.array([0.0, 1.0, 0.0])), [0.0, 0.0, -1.0])
    np.testing.assert_allclose(_te_motion(np.array([0.0, 0.0, 1.0])), [0.0, 1.0, 0.0])
    text = g.to_avl_text()
    # aileron antisymmetric on the mirrored half (SgnDup −1), elevator symmetric (+1)
    assert any(line.split()[:1] == ["ail"] and line.split()[-1] == "-1"
               for line in text.splitlines())
    assert any(line.split()[:1] == ["elev"] and line.split()[-1] == "1"
               for line in text.splitlines())


def test_avl_text_structure_and_vortex_count():
    g = aircraft_to_avl(rectangular_wing(), options={"nchord": 6, "nspan": 10})
    text = g.to_avl_text()
    assert "YDUPLICATE" in text and "NACA" in text
    assert g.n_vortex == 2 * 6 * 10
    # No inline '|' comments after SURFACE/SECTION keywords (AVL reads those lines as data).
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if line.strip() in ("SECTION", "CONTROL", "SURFACE"):
            assert "|" not in lines[i + 1]


def test_array_limits_are_checked_before_running():
    g = aircraft_to_avl(rectangular_wing(), options={"nchord": 30, "nspan": 100})
    assert g.n_vortex > AVL_LIMITS["NVMAX"]
    with pytest.raises(SolverInputError, match="vortices"):
        _check_array_limits(g)


def test_naca5_requires_coordinate_generator():
    ac = rectangular_wing(naca="23012")
    with pytest.raises(SolverInputError, match="4-digit only"):
        aircraft_to_avl(ac, xfoil_naca5=None)
    xy = np.array([[1.0, 0.0], [0.5, 0.06], [0.0, 0.0], [0.5, -0.04], [1.0, 0.0]])
    g = aircraft_to_avl(ac, xfoil_naca5=lambda d: xy)
    assert "AFILE" in g.to_avl_text() and len(g.airfoil_files) == 1


def test_mass_file_columns():
    doc = _doc("mass", {"wing": {"role": "main_wing", "symmetric": True, "sections": [
        {"leading_edge": [0, 0, 0], "chord": 1, "airfoil": "af"},
        {"leading_edge": [0, 5, 0], "chord": 1, "airfoil": "af"}]}}, {"af": {"naca": "0012"}})
    doc["mass"] = {"items": {"empty": {"category": "structure", "mass": 12.5,
                                       "cg": [0.3, 0.0, -0.05], "basis": "given",
                                       "inertia": {"ixx": 4.0, "iyy": 2.0, "izz": 5.5,
                                                   "ixy": 0.0, "ixz": 0.2, "iyz": 0.0}}}}
    txt = mass_file_text(load_aircraft(doc))
    assert "Lunit = 1.0 m" in txt and "Munit = 1.0 kg" in txt
    row = next(ln for ln in txt.splitlines() if ln.strip().startswith("12.5"))
    # amass.f column order: mass x y z Ixx Iyy Izz Ixy Ixz Iyz
    assert [float(v) for v in row.split("!")[0].split()] == [12.5, 0.3, 0, -0.05, 4, 2, 5.5,
                                                             0, 0.2, 0]


# ---------------------------------------------------------------------------------------------
# runs
# ---------------------------------------------------------------------------------------------
@needs_avl
def test_detect_reports_version():
    av = ADAPTER.detect()
    assert av.version == "3.52" and av.location


@needs_avl
@needs_isa
def test_outputs_si_provenance_and_cl_identity():
    out = run(conventional(), [FlightCondition(velocity=40.0, alpha=R(4.0), beta=R(2.0))])
    assert out.provenance == "solver_output" and out.solver_version == "3.52"
    assert out.units["alpha"] == "rad" and out.units["hinge_moment_elev"] == "N*m"
    # CL is recomputed from AVL's body-axis CX, CZ; AVL's own CLtot uses the same rotation.
    # MRF files print ES23.15 (16 significant digits, aoutmrf.f) from a double-precision
    # build, so only round-off separates them: 1e-12.
    assert out["CL"][0] == pytest.approx(out["CL_avl"][0], rel=1e-12)
    assert out["CD"][0] == pytest.approx(out["CD_avl"][0], rel=1e-12, abs=1e-14)


@needs_avl
@needs_isa
def test_planar_wing_zero_lateral_and_beta_mirror_symmetry():
    out = run(rectangular_wing(), [FlightCondition(velocity=30.0, alpha=R(a)) for a in (0, 5)])
    for k in LAT:
        # Exactly mirror-symmetric lattice, 16-digit output → round-off only: 1e-12.
        np.testing.assert_allclose(out[k], 0.0, atol=1e-12)
    ac = conventional()
    out = run(ac, [FlightCondition(velocity=40.0, alpha=R(3), beta=R(b)) for b in (4.0, -4.0)])
    for k in LAT:
        assert out[k][0] == pytest.approx(-out[k][1], abs=1e-12)
        assert abs(out[k][0]) > 1e-4
    for k in LON:
        assert out[k][0] == pytest.approx(out[k][1], rel=1e-12, abs=1e-14)


@needs_avl
@needs_isa
def test_analytic_derivatives_match_central_differences():
    # AVL's derivatives are analytic (linear solve sensitivities), mapped by the adapter to
    # α, β and body rates. Central differences with h = 1e-4 rad (and 1e-4 in p̂, q̂, r̂):
    # truncation error h²/6·|f'''| ≈ 2e-9·|f'''| with |f'''| ≲ 100 for these nearly linear
    # functions; round-off of 16-digit output is ~1e-16/h = 1e-12 → tolerance 1e-6 absolute
    # on O(0.1–20) derivatives (a wrong rate scaling such as V/b vs 2V/b fails by O(0.1)).
    ac = conventional()
    V, b, c = 40.0, ref(ac).b, ref(ac).cbar
    base = dict(velocity=V, alpha=R(5.0), beta=R(3.0), p=0.2, q=0.1, r=-0.1)
    h = 1e-4
    steps = {"alpha": h, "beta": h, "p": h * 2 * V / b, "q": h * 2 * V / c, "r": h * 2 * V / b}
    conds = [FlightCondition(**base)]
    for v, dv in steps.items():
        conds += [FlightCondition(**{**base, v: base[v] + dv}),
                  FlightCondition(**{**base, v: base[v] - dv})]
    out = run(ac, conds, derivatives=True)
    for i, v in enumerate(steps):
        for C in ("CL", "CY", "Cl", "Cm", "Cn"):
            fd = (out[C][1 + 2 * i] - out[C][2 + 2 * i]) / (2 * h)
            assert out[f"{C}_{v}"][0] == pytest.approx(fd, abs=1e-6), (C, v)


@needs_avl
@needs_isa
def test_control_derivative_signs_follow_conventions():
    out = run(conventional(), [FlightCondition(velocity=40.0, alpha=R(2.0))], derivatives=True)
    # docs/conventions.md: Cm_δe < 0, Cl_δa < 0, Cn_δr < 0 (and CL_δe > 0, CY_δr > 0 for a
    # TE-left rudder pushing the tail right).
    assert out["Cm_delta_elevator"][0] < -0.5 and out["CL_delta_elevator"][0] > 0.1
    assert out["Cl_delta_aileron"][0] < -0.05
    assert out["Cn_delta_rudder"][0] < -0.01 and out["CY_delta_rudder"][0] > 0.01
    # the same derivatives by surface id
    assert out["Cm_delta_elev"][0] == out["Cm_delta_elevator"][0]


@needs_avl
@needs_isa
def test_deflection_sign_by_finite_deflection_and_hinge_moment():
    ac = conventional()
    fc = FlightCondition(velocity=40.0, alpha=R(2.0))
    o0 = run(ac, [fc])
    up = run(ac, [fc], controls={"elevator": R(2.0)})
    dn = run(ac, [fc], controls={"elevator": R(-2.0)})
    assert up["Cm"][0] < o0["Cm"][0] < dn["Cm"][0]
    # Hinge moment positive in the positive-deflection sense; aerodynamic load on a TE-down
    # elevator pushes it back up → negative, and changes sign with the deflection.
    assert up["hinge_coeff_elev"][0] < 0 < dn["hinge_coeff_elev"][0]
    r = run(ac, [fc], controls={"rudder": R(3.0)})
    assert r["Cn"][0] < o0["Cn"][0]
    a = run(ac, [fc], controls={"aileron": R(3.0)})
    assert a["Cl"][0] < o0["Cl"][0]


@needs_avl
@needs_isa
def test_incidence_acts_like_alpha_on_planar_wing():
    # A uniform +2° incidence on a planar rectangular wing tilts every panel normal exactly as
    # α = 2° rotates the freestream, so CL(α=0, i=2°) = CL(α=2°, i=0) to first order. AVL keeps
    # the trailing legs along x in both cases; second-order differences are O(α²) ≈ 1e-3, so
    # the tolerance is 5e-3 relative.
    w = {"role": "main_wing", "symmetric": True, "sections": [
        {"leading_edge": [0, 0, 0], "chord": 1.0, "airfoil": "af", "twist": R(2.0)},
        {"leading_edge": [0, 5, 0], "chord": 1.0, "airfoil": "af", "twist": R(2.0)}]}
    ref = {"area": 10.0, "span": 10.0, "chord": 1.0, "moment_reference": [0.25, 0, 0]}
    inc = load_aircraft(_doc("incidence", {"wing": w}, {"af": {"naca": "0012"}}, ref))
    a = run(inc, [FlightCondition(velocity=30.0, alpha=0.0)])
    b = run(rectangular_wing(), [FlightCondition(velocity=30.0, alpha=R(2.0))])
    assert a["CL"][0] == pytest.approx(b["CL"][0], rel=5e-3)
    assert a["CL"][0] > 0.1


@needs_avl
@needs_isa
def test_moment_transfer_and_neutral_point_invariance():
    fc = [FlightCondition(velocity=30.0, alpha=R(4.0))]
    o1 = run(tapered_swept_wing(x_ref=0.5), fc, derivatives=True)
    o2 = run(tapered_swept_wing(x_ref=1.0), fc, derivatives=True)
    c = ref(tapered_swept_wing()).cbar
    # Cm(x2) = Cm(x1) − (x2 − x1)/c̄ · CN for a moment-reference shift aft along x (structural
    # x aft, nose-up positive): exact rigid-body transfer; z-force/axial terms vanish because
    # the shift is along x only. Tolerance 1e-10 (double precision, 16-digit output).
    cn = o1["CL"][0] * math.cos(R(4)) + o1["CD"][0] * math.sin(R(4))
    assert o2["Cm"][0] == pytest.approx(o1["Cm"][0] + 0.5 / c * cn, abs=1e-10)
    # The neutral point is a property of the configuration, not of the reference point.
    assert o2["x_np_struct"][0] == pytest.approx(o1["x_np_struct"][0], abs=1e-9 * c)
    assert o1["x_np_struct"][0] == pytest.approx(o1["x_np_avl_struct"][0], abs=0.02 * c)


@needs_avl
@needs_isa
def test_strip_loads_integrate_to_total_lift():
    ac = rectangular_wing()
    out = run(ac, [FlightCondition(velocity=30.0, alpha=R(4.0))], strips=True)
    y = np.asarray(out["strip_y_struct"][0])
    ccl = np.asarray(out["strip_cl_c_over_cref"][0])
    w = np.asarray(out["strip_width"][0])
    # c_cl is c·cn with cn normal to the strip (aero.f, CNC); for a planar wing at α = 4° the
    # strip normal force integrates to CN = CL cos α + CD sin α. Discrete sum of the same
    # strip forces AVL totals → tolerance 1e-9 relative (16-digit output; summation only).
    r = ref(ac)
    cn = out["CL"][0] * math.cos(R(4)) + out["CD"][0] * math.sin(R(4))
    assert np.sum(ccl * r.cbar * w) / r.S == pytest.approx(cn, rel=1e-9)
    # Spanwise symmetry of the loading on a symmetric wing at β = 0.
    order = np.argsort(y)
    np.testing.assert_allclose(ccl[order], ccl[order][::-1], rtol=1e-6, atol=1e-8)


@needs_avl
@needs_isa
def test_timeout_and_cancellation_kill_the_run(tmp_path):
    ac = conventional()
    heavy = {"conditions": [FlightCondition(velocity=30.0, alpha=R(a)) for a in range(30)],
             "derivatives": True, "options": {"nchord": 16, "nspan": 60}}
    with pytest.raises(SolverTimeoutError):
        execute(ADAPTER, ac, heavy, project_dir=tmp_path, limits=RunLimits(timeout_s=0.3))
    tok = CancelToken()
    tok.cancel()
    with pytest.raises(SolverCancelledError):
        execute(ADAPTER, ac, heavy, project_dir=tmp_path, cancel=tok)


@needs_avl  # translate() needs the binary
def test_model_form_check_without_the_isa(monkeypatch):
    """Without the 'aero' extra (Windows arm64) a run's Reynolds number is unknown: the
    model-form check says so and flags the outputs, as the code intends, instead of raising
    ModuleNotFoundError out of normalize (the import of AeroSandbox happens inside
    ``_asb.atmosphere``, past the ``ImportError`` guard around the module import)."""
    import sys

    from aeroforge.solvers.aero import avl

    monkeypatch.setitem(sys.modules, "aerosandbox", None)  # `import aerosandbox` fails
    case = ADAPTER.translate(rectangular_wing(), {
        "conditions": [FlightCondition(velocity=30.0, alpha=R(2.0))] * 2, "mach": [0.0, 0.5]})
    assert avl._reynolds(case) is None
    assert avl.benchmark_point(case) == (None, "Reynolds number unknown (no ISA)")
    flags, applicable = avl.model_form_flags(case, {"CL_alpha": 0.0})
    assert applicable == [] and flags


@needs_avl
def test_mach_changes_lift_slope_by_prandtl_glauert_trend():
    # AVL applies the Prandtl–Glauert transformation; CL_α must increase with Mach.
    ac = rectangular_wing()
    out = run(ac, [FlightCondition(velocity=30.0, alpha=R(2.0))] * 2, mach=[0.0, 0.5],
              derivatives=True)
    assert out["CL_alpha"][1] > out["CL_alpha"][0] * 1.05


@needs_avl
def test_input_errors():
    with pytest.raises(SolverInputError):
        ADAPTER.translate({"not": "an aircraft"}, {"conditions": [FlightCondition(30.0)]})
    with pytest.raises(SolverInputError):
        ADAPTER.translate(conventional(), {"conditions": []})


@needs_avl
@needs_isa
def test_aero_table_from_avl():
    from aeroforge.solvers.aero.database import build_aero_table, validate_aero_table

    ac = conventional()
    alpha, mach = np.radians([0.0, 4.0]), [0.1]
    tab = build_aero_table("avl", ac, alpha=alpha, beta=np.radians([-4.0, 0.0, 4.0]),
                           mach=mach, controls={"elevator": {"surfaces": ["elev"],
                                                             "delta": list(np.radians([-5, 0, 5]))}})
    validate_aero_table(tab)
    assert tab["provenance"]["solver"] == "avl" and tab["provenance"]["solver_version"] == "3.52"
    assert "SB matrix" in tab["provenance"]["notes"]
    # base entry (α = 4°, β = 0, M = 0.1) equals a direct run at the same Mach (same path).
    fc = FlightCondition.from_mach(0.1, 0.0, alpha=R(4.0))
    out = run(ac, [fc])
    flat = (1 * 3 + 1) * 1 + 0
    assert tab["base"]["Cm"][flat] == pytest.approx(out["Cm"][0], rel=1e-9, abs=1e-12)
    # elevator increment sign: δe > 0 → ΔCm < 0
    dcm = np.asarray(tab["controls"]["elevator"]["dCm"]).reshape(2, 1, 3)
    assert dcm[1, 0, 2] < 0 < dcm[1, 0, 0]
    # damping from AVL's analytic rate derivatives: Cm_q < 0, Cl_p < 0, Cn_r < 0
    for k in ("Cm_q", "Cl_p", "Cn_r"):
        assert np.all(np.asarray(tab["damping"][k]) < 0)


def test_joined_surfaces_share_a_component():
    # avl_doc, COMPONENT: "a T-tail component made up of horizontal and vertical tail
    # SURFACEs" → one index; the main wing (not touching the tail) keeps its own.
    from aeroforge.solvers.aero.avl import junction_components

    comps = junction_components(conventional().geometry.wings)
    assert comps["htail"] == comps["fin"] != comps["wing"]
    text = aircraft_to_avl(conventional()).to_avl_text().splitlines()
    idx = [text[i + 1] for i, ln in enumerate(text) if ln == "COMPONENT"]
    assert idx == ["1", "2", "2"]


def test_point_triangle_distance_matches_brute_force():
    from aeroforge.solvers.aero.avl import _point_triangle_distance

    rng = np.random.default_rng(7)
    u, v = np.meshgrid(np.linspace(0, 1, 301), np.linspace(0, 1, 301))
    m = u + v <= 1.0
    u, v = u[m], v[m]
    for _ in range(20):
        a, b, c, p = rng.normal(size=(4, 3))
        pts = a + np.outer(u, b - a) + np.outer(v, c - a)
        brute = np.min(np.linalg.norm(pts - p, axis=1))
        # sampling step 1/300 of the edges → brute force over-estimates by ≲ |edge|/300
        tol = 2 * max(np.linalg.norm(b - a), np.linalg.norm(c - a)) / 300
        d = _point_triangle_distance(p, a, b, c)
        assert d <= brute + 1e-12 and d == pytest.approx(brute, abs=tol)
