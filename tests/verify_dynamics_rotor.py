"""Rotor element (dynamics core): independent oracle and NACA TN 626 hover data.

Harness: validation/scripts/rotor_naca_tn626.py (oracle written from docs/modules/dynamics.md
§6, evaluated without calling the element; the element is reached only through the public
Python API). Data: data/reference/rotor-naca-tn626/source-data.json (Knight & Hefner, NACA TN
626, 1937, Tables I-IV and VI; public domain).

Tolerances (fixed before the comparisons were run):
* oracle agreement 1e-9 relative (both sides solve a monotone scalar equation to rounding);
* TN 626 thrust, 4° ≤ θ ≤ 10°: |C_T,model/C_T,meas − 1| ≤ 0.12 (no tip loss in the model,
  uniform inflow, lift-slope value, thrust/rpm/incidence precision of the tests);
* TN 626 torque, same points: 0.70 ≤ C_Q,model/C_Q,meas ≤ 1.05 (constant c_d0 omits the drag
  rise of Table VI, κ = 1 omits non-ideal induced power).
Points outside these bands are strict xfails with the measured value: uniform momentum inflow
with κ = 1 underpredicts the inflow at low θ/σ (bradwasf/aeroforge#177). Prandtl tip loss with the
TN 626 section curve leaves one of them outside (tests/verify_dynamics_rotor_tn626_rootcause.py).
A pre-registered prescribed-wake model with Landgrebe's hover wake geometry overpredicts more
than the element (tests/verify_dynamics_rotor_tn626_prescribed_wake.py).
"""

from __future__ import annotations

import math
import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "validation" / "scripts"))

import rotor_naca_tn626 as RT

from aeroforge import dynamics as af


# --------------------------------------------------------------------------------------------
# Transcription
# --------------------------------------------------------------------------------------------
def test_tn626_transcription_consistent_with_printed_sigma_columns():
    """T_σ = C_T/σ² and Q_σ = C_Q/σ³ are printed beside C_T and C_Q (2-3 significant digits).

    Every row agrees within 1.2 % except Table II θ = 0, whose printed Q_σ = 0.71 is 1.3 %
    below 0.000185/0.0636³ = 0.719 (a rounding of the source; C_Q is used, not Q_σ).
    """
    d = RT.load_tn626()["static_thrust_tables"]
    for key in ("table_I", "table_II", "table_III", "table_IV"):
        s = d[key]["sigma"]
        assert s == pytest.approx(d[key]["blades"] * 2.0 / (math.pi * 30.0), rel=2e-3)
        for th, ct, cq, cqp, ts, qs, _qsp, _ths in d[key]["rows"]:
            if ts:
                assert ct / s**2 == pytest.approx(ts, rel=0.012), (key, th)
            tol = 0.014 if (key, th) == ("table_II", 0) else 0.012
            assert cq / s**3 == pytest.approx(qs, rel=tol), (key, th)
            # C_Q' = C_Q − C_Q(θ = 0) (profile torque removed), printed to 2-3 significant
            # digits: half a unit of the last printed digit is at most 5e-6
            assert cqp == pytest.approx(cq - d[key]["rows"][0][2], abs=5.1e-6), (key, th)


# --------------------------------------------------------------------------------------------
# R0: independent oracle
# --------------------------------------------------------------------------------------------
R0_CASES = {c["name"]: c for c in RT.r0_cases()}


@pytest.mark.parametrize("name", list(R0_CASES))
def test_rotor_element_matches_independent_bemt_oracle(name: str) -> None:
    c = R0_CASES[name]
    rot = {**RT.R0_ROTOR, **c["rotor"]}
    el = RT.element_point(RT.rotor_model(**rot, cl_max=1.7), c["v_climb"], c["v_edge"])
    orc = RT.oracle_point(**rot, v_climb=c["v_climb"], v_edge=c["v_edge"])
    assert el["thrust"] == pytest.approx(orc["thrust"], rel=RT.R0_TOL)
    assert -el["Fz"] == pytest.approx(orc["thrust"], rel=RT.R0_TOL)
    assert el["power"] == pytest.approx(orc["power"], rel=RT.R0_TOL)
    assert abs(el["N"]) == pytest.approx(orc["torque"], rel=RT.R0_TOL)
    flagged = bool(el["flags"] & af.flag_bits()["rotor_validity"])
    assert flagged == (c["v_climb"] < 0.0)  # descent cases lie in −2 ≤ x < 0: flagged


def test_rotor_element_windmill_brake_matches_oracle() -> None:
    """Added after the first R0 run: both pre-registered descent cases solved inside the
    turbulent-wake cubic (x = −1.28, −1.72), so the windmill-brake root was not exercised.
    At V_c = −6 v_h,hover the solved x is below −2."""
    rot = dict(RT.R0_ROTOR)
    hover = RT.oracle_point(**rot, v_climb=0.0, v_edge=0.0)
    vh = math.sqrt(hover["thrust"] / (2 * RT.RHO * math.pi * rot["radius"] ** 2))
    orc = RT.oracle_point(**rot, v_climb=-6.0 * vh, v_edge=0.0)
    assert orc["x"] < -2.0
    el = RT.element_point(RT.rotor_model(**rot, cl_max=1.7), -6.0 * vh, 0.0)
    assert el["thrust"] == pytest.approx(orc["thrust"], rel=RT.R0_TOL)
    assert el["power"] == pytest.approx(orc["power"], rel=RT.R0_TOL)


def test_rotor_profile_power_kept_when_bet_gives_no_thrust() -> None:
    """θe − λ_c/2 ≤ 0 (here θ0 = 0 in hover): the element sets thrust to zero (documented), and
    by the documented power law P = T(V_c + κ v_i) + ρA(ΩR)³σ c_d0/8 the spinning rotor still
    absorbs the profile power. Defect found in this campaign: the element returned P = 0 and
    Q = 0, discontinuous with θ0 → 0⁺ (fixed in rotor.rs)."""
    rot = {**RT.R0_ROTOR, "collective": 0.0}
    el = RT.element_point(RT.rotor_model(**rot, cl_max=1.7), 0.0, 0.0)
    sigma = rot["blades"] * rot["chord"] / (math.pi * rot["radius"])
    area = math.pi * rot["radius"] ** 2
    p0 = RT.RHO * area * (rot["omega"] * rot["radius"]) ** 3 * sigma * rot["cd0"] / 8.0
    assert el["thrust"] == 0.0
    assert el["power"] == pytest.approx(p0, rel=1e-12)
    assert abs(el["N"]) == pytest.approx(p0 / rot["omega"], rel=1e-12)
    # continuity with a vanishing positive collective
    el_eps = RT.element_point(RT.rotor_model(**{**rot, "collective": 1e-9}, cl_max=1.7), 0.0, 0.0)
    assert el_eps["power"] == pytest.approx(p0, rel=1e-6)


# --------------------------------------------------------------------------------------------
# R1: NACA TN 626 (Knight & Hefner 1937)
# --------------------------------------------------------------------------------------------
_R1 = None


def _r1() -> dict:
    global _R1
    if _R1 is None:
        _R1 = RT.run_r1()
    return _R1


#: Points outside the pre-registered bands on the first run (measured ratio model/data). The
#: element overpredicts thrust most at low θ/σ (low collective, high solidity), where uniform
#: momentum inflow with κ = 1 underpredicts the inflow. The root-cause study
#: (validation/scripts/rotor_tn626_rootcause.py, bradwasf/aeroforge#177) finds that the excess
#: falls with θ/σ, and that Prandtl tip loss and the TN 626 Table VI section curve, alone or
#: together, each leave at least one of these points outside the band.
CT_OUT = {
    ("table_III", 4): 1.130,
    ("table_III", 5): 1.122,
    ("table_IV", 4): 1.175,
    ("table_IV", 6): 1.126,
}
CQ_OUT = {("table_IV", 4): 1.107}


def _points():
    d = RT.load_tn626()["static_thrust_tables"]
    return [
        (k, r[0])
        for k in ("table_I", "table_II", "table_III", "table_IV")
        for r in d[k]["rows"]
        if RT.R1_THETA_MIN <= r[0] <= RT.R1_THETA_MAX
    ]


def _row(key: str, theta: float) -> dict:
    return next(r for r in _r1()["rows"] if r["table"] == key and r["theta_deg"] == theta)


def _xf(table: dict, key: str, theta: float, what: str):
    if (key, theta) in table:
        return pytest.param(
            key,
            theta,
            marks=pytest.mark.xfail(
                strict=True,
                reason=f"TN 626 {key} θ={theta}°: {what} ratio {table[(key, theta)]}"
                " outside the pre-registered band (uniform momentum inflow, κ = 1, at low θ/σ;"
                " bradwasf/aeroforge#177)",
            ),
        )
    return pytest.param(key, theta)


def test_tn626_point_count_matches_preregistration() -> None:
    assert len(_points()) == 19 == _r1()["n_asserted"]


@pytest.mark.parametrize(("key", "theta"), [_xf(CT_OUT, k, t, "C_T") for k, t in _points()])
def test_tn626_hover_thrust_coefficient(key: str, theta: float) -> None:
    r = _row(key, theta)
    assert abs(r["ct_ratio"] - 1.0) <= RT.R1_CT_TOL, r["ct_ratio"]


@pytest.mark.parametrize(("key", "theta"), [_xf(CQ_OUT, k, t, "C_Q") for k, t in _points()])
def test_tn626_hover_torque_coefficient(key: str, theta: float) -> None:
    r = _row(key, theta)
    assert RT.R1_CQ_BAND[0] <= r["cq_ratio"] <= RT.R1_CQ_BAND[1], r["cq_ratio"]


def test_tn626_failures_are_bounded_as_measured() -> None:
    """Every asserted thrust point is within 17.5 % and every torque point within
    [0.74, 1.11] (measured envelope of the first run, recorded so that a regression shows)."""
    rows = [r for r in _r1()["rows"] if r["asserted"]]
    assert max(abs(r["ct_ratio"] - 1) for r in rows) <= 0.176
    assert min(r["cq_ratio"] for r in rows) >= 0.74
    assert max(r["cq_ratio"] for r in rows) <= 1.108
