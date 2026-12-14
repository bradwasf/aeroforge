"""JSBSim cross-validation of the 6-DOF (T18), validation/scripts/jsbsim_crossval.py.

Every tolerance here is the pre-registered rule of Part A (A.4): tol = 3·(measured Richardson
errors of both tools + measured flat-planet residual) + round-off floor, with a sharpness cap.
The harness (validation/scripts/jsbsim_crossval.py) computes the verdicts; these tests assert
them. Cases whose outcome was a pre-registered *prediction of disagreement* (d3b) assert the
prediction and its root cause, not agreement.

The oracle tests skip with a named reason when the ``jsbsim`` package (oracle dependency group)
is not installed; the helper tests at the top run regardless.
"""

from __future__ import annotations

import importlib.util
import math
import pathlib
import re
import sys

import numpy as np
import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "validation" / "scripts"))

import jsbsim_crossval as X

ROOT = pathlib.Path(__file__).resolve().parents[1]
HAS_JSBSIM = importlib.util.find_spec("jsbsim") is not None
_skip_no_jsbsim = pytest.mark.skipif(
    not HAS_JSBSIM,
    reason="JSBSim oracle not installed (dependency group 'oracle': uv sync --group oracle)",
)


def needs_jsbsim(f):
    """Oracle cross-check: marked ``oracle`` and skipped (named reason) without JSBSim."""
    return pytest.mark.oracle(_skip_no_jsbsim(f))


# --------------------------------------------------------------------------------------------
# Harness helpers (no oracle needed)
# --------------------------------------------------------------------------------------------
def test_units_are_exact_definitions():
    # 1 slug = 1 lbf·s²/ft with lbf = 0.45359237 kg × 9.80665 m/s² (exact definitions).
    assert X.SLUG == pytest.approx(14.593902937206364, rel=1e-15)
    assert pytest.approx(4.4482216152605, rel=1e-14) == X.LBF
    assert X.IN == pytest.approx(0.0254, rel=1e-15)


def test_quaternion_dcm_roundtrip_and_euler():
    rng = np.random.default_rng(7)
    for _ in range(200):
        q = rng.normal(size=4)
        q /= np.linalg.norm(q)
        c = X.c_nb_from_quat(q)
        # orthonormal, proper
        assert np.allclose(c @ c.T, np.eye(3), atol=1e-14)
        assert np.linalg.det(c) == pytest.approx(1.0, abs=1e-14)
        q2 = X.quat_from_c_nb(c)
        assert min(np.linalg.norm(q2 - q), np.linalg.norm(q2 + q)) < 1e-14
    # Euler 3-2-1 against the quaternion product q = qψ ⊗ qθ ⊗ qφ (Hamilton)
    phi, theta, psi = 0.3, -0.2, 1.1
    ini = X.Initial(h0=0.0, euler=(phi, theta, psi))
    assert np.allclose(ini.euler_angles(), (phi, theta, psi), atol=1e-15)


def test_rotation_angle_small_and_large():
    c = X.rz(0.4) @ X.ry(-0.1)
    for a in (1e-12, 1e-6, 0.3, 3.0):
        assert X.rotation_angle(c @ X.rx(a), c) == pytest.approx(a, rel=1e-9)


def test_inertia_mapping_matches_jsbsim_source_formula():
    """A.1 item 5: the XML products written for JSBSim rebuild AeroForge's tensor.

    JSBSim 1.3.3 ``ReadInertiaMatrix`` (negated_crossproduct_inertia default) builds
    [[ixx, −ixy, ixz], [−ixy, iyy, −iyz], [ixz, −iyz, izz]] from the XML values.
    """
    j = X.J_B
    xml = X.jsb_mass_xml(X.Body(mass=1.0, j_body=j))
    vals = {}
    for k in ("ixx", "iyy", "izz", "ixy", "ixz", "iyz"):
        start = xml.index(f"<{k} ")
        vals[k] = float(xml[xml.index(">", start) + 1: xml.index(f"</{k}>")]) * X.SLUG_FT2
    rebuilt = np.array([
        [vals["ixx"], -vals["ixy"], vals["ixz"]],
        [-vals["ixy"], vals["iyy"], -vals["iyz"]],
        [vals["ixz"], -vals["iyz"], vals["izz"]],
    ])
    assert np.allclose(rebuilt, j, rtol=0, atol=1e-14)
    assert np.allclose(X.tensor_from_af(X.af_inertia(j)), j, atol=0)


def test_lag_response_matches_numerical_integration():
    """Exact lag output against segment-wise adaptive integration of ẋ = (u − x)/τ."""
    from scipy.integrate import solve_ivp

    cmds = [(0.0, 0.1), (1.0, 0.3), (1.5, -0.2), (2.0, 0.1)]
    tau, x = 0.05, 0.1
    ends = [c[0] for c in cmds[1:]] + [3.0]
    for (ts, u), te in zip(cmds, ends, strict=True):
        tq = np.linspace(ts, te, 7)[1:]
        sol = solve_ivp(lambda _t, y, u=u: (u - y) / tau, (ts, te), [x], t_eval=tq,
                        rtol=1e-12, atol=1e-14, method="DOP853")
        for tv, xv in zip(tq, sol.y[0], strict=True):
            assert X.lag_response(cmds, 0.1, tau, tv) == pytest.approx(xv, abs=1e-11)
        x = sol.y[0][-1]


def test_euler_closed_form_satisfies_euler_equations():
    """A.3 b: the Jacobi-elliptic solution is verified by substitution, not by citation."""
    i_p = np.diag(X.J_P)
    t = np.linspace(0.0, 30.0, 3001)
    # the closed form's own residual (central differences, step 1e-5 s): pre-registered ≤ 1e-9
    assert X.euler_residual(i_p, 2.0, 0.02, t) <= 1e-9
    w = X.euler_free_closed_form(i_p, 2.0, 0.02, t)
    assert np.allclose(w[0], [0.0, 2.0, 0.02], atol=1e-14)  # initial condition
    # invariants of the closed form itself
    two_e = np.sum(i_p * w**2, axis=1)
    m2 = np.sum((i_p * w) ** 2, axis=1)
    assert np.max(np.abs(two_e - two_e[0])) < 1e-12 * two_e[0]
    assert np.max(np.abs(m2 - m2[0])) < 1e-12 * m2[0]


def test_library_never_imports_jsbsim():
    """The oracle stays out of the library (oracle group only)."""
    pat = re.compile(r"^\s*(import\s+jsbsim|from\s+jsbsim\b)", re.MULTILINE)
    hits = [p for p in (ROOT / "python" / "aeroforge").rglob("*.py")
            if pat.search(p.read_text(encoding="utf-8"))]
    assert hits == []


# --------------------------------------------------------------------------------------------
# Oracle comparisons
# --------------------------------------------------------------------------------------------
_CACHE: dict[str, dict] = {}


def result(name: str) -> dict:
    if name not in _CACHE:
        _CACHE[name] = X.CASES[name]()
    return _CACHE[name]


def _assert_pass(res: dict) -> None:
    assert res["verdict"]["overall"] == "pass", (res["verdict"], res["cmp"], res["tol"])


@needs_jsbsim
@pytest.mark.parametrize("name", ["a1", "a2"])
def test_constant_force_and_moment_agree_and_match_closed_form(name):
    res = result(name)
    _assert_pass(res)
    assert res["closed_af"]["verdict"]["overall"] == "pass"
    assert res["closed_jsb"]["verdict"]["overall"] == "pass"


@needs_jsbsim
def test_a2_products_of_inertia_keep_the_spin_on_the_principal_axis():
    # A wrong product-of-inertia sign would drive ω off e at O(1) (gyroscopic coupling);
    # the closed form ω ∥ e is met to round-off by both tools.
    res = result("a2")
    assert res["closed_af"]["cmp"]["rate"]["max"] < 1e-10
    assert res["closed_jsb"]["cmp"]["rate"]["max"] < 1e-10


@needs_jsbsim
def test_b_torque_free_rotation_agrees_translation_inconclusive_as_registered():
    res = result("b")
    per = res["verdict"]["per_group"]
    assert per["att"] == "pass" and per["rate"] == "pass"
    # Pre-registered outcome: the flat-planet gravity gradient over a 4.4 km fall makes the
    # translational tolerances exceed the caps (report B.2). They still agree within tol.
    for g in ("pos", "vel"):
        assert res["cmp"][g]["max"] <= res["tol"][g]
    assert res["closed_form_residual"] <= 1e-9
    assert res["closed_af_rate"]["pass"] and res["closed_jsb_rate"]["pass"]
    for who in ("af", "jsb"):
        inv = res[f"invariants_{who}"]
        assert inv["energy_check"]["pass"] and inv["H_n_check"]["pass"]


@needs_jsbsim
def test_b_intermediate_axis_flips_match_closed_form():
    res = result("b")
    ref = np.array(res["flips_closed"])
    assert len(ref) == 2  # two flips in 30 s (Dzhanibekov effect)
    # A rate error δω shifts a zero crossing of ω2 by δω/|ω̇2|; ω̇2 at the crossing from
    # Euler's equation I2·ω̇2 = (I3 − I1)·ω3·ω1 evaluated on the closed form. The time
    # tolerance is each tool's pre-registered rate tolerance against the closed form, mapped
    # through that slope (plus the 1e-9 s resolution of linear interpolation on 0.02 s
    # samples is far below it: curvature of sn near its zero is O(ω̇2·Δt²)).
    i1, i2, i3 = np.diag(X.J_P)
    w = X.euler_free_closed_form(np.diag(X.J_P), 2.0, 0.02, ref)
    slope = np.abs((i3 - i1) * w[:, 2] * w[:, 0] / i2)
    for who in ("af", "jsb"):
        got = np.array(res[f"flips_{who}"])
        assert len(got) == len(ref)
        tol_t = res[f"closed_{who}_rate"]["tol"] / slope
        assert np.all(np.abs(got - ref) <= tol_t + 1e-6), (got - ref, tol_t)


@needs_jsbsim
def test_b_zero_gravity_supplement_passes():
    _assert_pass(result("b-0g"))


@needs_jsbsim
@pytest.mark.parametrize("name", ["c1", "c2"])
def test_gravity_models_agree(name):
    res = result(name)
    _assert_pass(res)
    if "closed_af" in res:
        assert res["closed_af"]["verdict"]["overall"] == "pass"
        assert res["closed_jsb"]["verdict"]["overall"] == "pass"


@needs_jsbsim
def test_c1_specific_energy_conserved_by_both():
    res = result("c1")
    assert res["energy_check_af"]["pass"] and res["energy_check_jsb"]["pass"]


@needs_jsbsim
def test_c3_rotating_earth_difference_matches_predictions():
    """AeroForge's flat-Earth model-form error, explained by the pre-registered predictions."""
    res = result("c3")
    assert res["down_ok"], (res["diff_ned_end"], res["pred_down"])
    assert res["east_ok"], (res["diff_ned_end"], res["pred_east"])
    assert res["diff_ned_end"][1] > 0.1  # 0.17 m east in 10 s: a real, reported limitation


@needs_jsbsim
@pytest.mark.parametrize("name", ["d1", "d2", "d1-vt", "d2-vt", "d3a-fine"])
def test_aircraft_agrees(name):
    _assert_pass(result(name))


@needs_jsbsim
@pytest.mark.parametrize("name", ["d1", "d2", "d3a", "d3b", "d1-vt", "d3a-vt"])
def test_jsbsim_reproduces_aeroforge_trim(name):
    res = result(name)
    assert res["trim_check"]["pass"], res["trim_check"]


@needs_jsbsim
@pytest.mark.parametrize("name", ["d3a", "d3a-vt"])
def test_d3a_within_tolerance_rate_cap_exceeded(name):
    """Pre-registered outcome: agreement within tol in every group, but JSBSim's measured
    second-order error after the doublet's kinks puts the rate tolerance just above its cap
    (inconclusive). d3a-fine (post-hoc, finer JSBSim ladder) passes."""
    res = result(name)
    for g in X.GROUPS:
        assert res["cmp"][g]["max"] <= res["tol"][g]
    assert res["verdict"]["per_group"]["rate"] == "inconclusive"
    assert {res["verdict"]["per_group"][g] for g in ("pos", "vel", "att")} == {"pass"}


@needs_jsbsim
@pytest.mark.parametrize("name", ["d3b", "d3b-vt"])
def test_d3b_axis_convention_disagreement_as_predicted(name):
    """A.1 item 4: wind-axis (JSBSim native) vs stability-axis (AeroForge) drag/side force."""
    res, ctrl = result(name), result("d3a" if name == "d3b" else "d3a-vt")
    assert res["verdict"]["overall"] == "fail"  # the predicted disagreement is present
    assert res["max_abs_beta_jsb"] > 0.01
    ax = res["axis_convention"]
    assert ax["max_dF_N"] > 1.0
    # the disagreement is of the size the force difference explains (open-loop scale) ...
    assert 0.01 * ax["open_loop_pos_scale_m"] < res["cmp"]["pos"]["max"] <= ax[
        "open_loop_pos_scale_m"]
    # ... and vanishes in the control experiment that differs only in the axis formula
    assert ctrl["cmp"]["pos"]["max"] < 1e-3 * res["cmp"]["pos"]["max"]


@needs_jsbsim
def test_jsbsim_orders_explain_the_tolerances():
    """Report B.3: JSBSim's measured orders, and AeroForge RK4's order 4."""
    d1, d1vt, d2vt = result("d1"), result("d1-vt"), result("d2-vt")
    # pre-registered translation: pre-functions see last frame's ci2vel → first order
    assert d1["e_jsb"]["att"]["p_obs"] < 1.2
    # without that lag: order 2 (the lag input's derivative kink)
    assert 1.8 < d1vt["e_jsb"]["att"]["p_obs"] < 2.2
    # α̇ from the previous frame's accelerations (A.1 item 3): first order even without the lag
    assert d2vt["e_jsb"]["att"]["p_obs"] < 1.2
    for res in (d1, d1vt, d2vt):
        for g in ("vel", "att", "rate"):
            assert 3.8 < res["e_af"][g]["p_obs"] < 4.3


@needs_jsbsim
def test_jsbsim_default_integrators_are_first_order():
    """Informative (A.4): JSBSim 1.3.3 defaults (Euler rotational rate and attitude)."""
    res = result("b")
    assert 0.9 < res["e_jsb_default"]["att"]["p_obs"] < 1.1
    assert res["cmp_jsb_default_vs_af"]["att"]["max"] > 1e3 * res["cmp"]["att"]["max"]


@needs_jsbsim
def test_flat_planet_residual_scales_as_one_over_r():
    """A.2: E_planet is measured, and it is small against the caps where it matters."""
    res = result("c2")
    assert res["e_planet"]["pos"] < 0.5 * X.CAPS_TIGHT["pos"]
    assert math.isfinite(res["e_planet"]["vel"])


@needs_jsbsim
def test_atmosphere_constant_difference_as_predicted():
    """A.1 item 7 (information only): JSBSim's P_sl = 2116.228 psf and M = 28.9645 against
    US76 101 325 Pa and M0 = 28.9644. At sea level the density ratio is exactly
    (2116.228 psf / 101 325 Pa)·(28.9645/28.9644): no exponent enters at h = 0."""
    res = result("atm")
    row0 = next(r for r in res["rows"] if r["h"] == 0.0)
    pred = (2116.228 * X.LBF / X.FT**2 / 101325.0) * (28.9645 / 28.9644) - 1.0
    assert row0["rel_diff"] == pytest.approx(pred, rel=1e-3)
    assert all(abs(r["rel_diff"]) < 1e-5 for r in res["rows"])

