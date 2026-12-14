"""JSBSim cross-check of the 6-DOF, round 2 (validation/scripts/jsbsim_crossval_r2.py).

Cases J1-J5 and their tolerances were fixed before the first run:

* J1: torque-free tumbling body (principal inertia 1.5/2.5/3.2 kg·m², intermediate-axis spin),
  gravity off in both tools, 40 s; per-group tolerance rule A.4 of round 1 (3 × measured
  Richardson errors + floors, tight caps), plus the closed-form Euler solution, energy and
  angular-momentum invariants and the times of the intermediate-axis flips (±1 output step).
* J2, J3: academic GA with rudder/aileron doublets (J2) and elevator doublet + rudder step +
  aileron doublet (J3), body-axis force build-up, JSBSim step ladder 1/1000, 1/2000, 1/4000 s.
* J4: three non-level trims of ``aeroforge.dynamics.trim`` (30° bank, climb γ = 0.05, rate turn
  0.1 rad/s descending γ = −0.03) must be equilibria of JSBSim's equations:
  max |body acceleration| ≤ 1e-8 (SI).
* J5: 8-state (u, v, w, p, q, r, φ, θ) A matrix of ``aeroforge.dynamics.linearize`` against a
  central-difference Jacobian of JSBSim's accelerations: max |ΔA| ≤ 1e-5 · max |A| and every
  eigenvalue within 1e-5·|λ| + 1e-7.

J1 at the planet radius used in round 1 (1e10 m) fails in position because of JSBSim's
floating-point resolution there; the J1r case (radius 1e4 m, gravity still zero, so no physical
change) was added afterwards to show this.

The tests skip with a named reason when the ``jsbsim`` package (dependency group ``oracle``) is
not installed.
"""

from __future__ import annotations

import importlib.util
import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "validation" / "scripts"))

HAS_JSBSIM = importlib.util.find_spec("jsbsim") is not None
_skip_no_jsbsim = pytest.mark.skipif(
    not HAS_JSBSIM,
    reason="JSBSim oracle not installed (dependency group 'oracle': uv sync --group oracle)",
)


def needs_jsbsim(f):
    """Oracle cross-check: marked ``oracle`` and skipped (named reason) without JSBSim."""
    return pytest.mark.oracle(_skip_no_jsbsim(f))


_CACHE: dict[str, dict] = {}


def result(name: str) -> dict:
    import jsbsim_crossval_r2 as R

    if name not in _CACHE:
        if name == "J1":
            _CACHE[name] = R.case_j1()
        elif name == "J1r":
            _CACHE[name] = R.case_j1(1.0e4, "J1r")
        elif name in ("J2", "J3"):
            (gc,) = [g for g in R.j_ga_cases() if g.name == name]
            _CACHE[name] = R.case_ga(gc)
        elif name == "J4":
            _CACHE[name] = R.case_j4()
        elif name == "J5":
            _CACHE[name] = R.case_j5()
    return _CACHE[name]


# --------------------------------------------------------------------------------------------
# J1 / J1r: torque-free tumbling body
# --------------------------------------------------------------------------------------------
@needs_jsbsim
def test_j1_rotation_agrees_with_jsbsim_and_closed_form():
    res = result("J1")
    per = res["verdict"]["per_group"]
    assert per["att"] == "pass" and per["rate"] == "pass" and per["vel"] == "pass", res["cmp"]
    assert res["closed_form_residual"] <= 1e-9
    assert res["closed_af"]["rate"]["pass"] and res["closed_jsb"]["rate"]["pass"]
    assert res["closed_af"]["pos"]["pass"]  # AeroForge position vs straight-line closed form
    for who in ("af", "jsb"):
        for k in ("energy", "H_n"):
            assert res[f"invariants_{who}"][k]["pass"], (who, k, res[f"invariants_{who}"][k])
    # Two intermediate-axis flips in 40 s, at the closed-form times (±1 output step).
    assert len(res["flips_closed"]) == 2
    assert res["flips_pass"]


@needs_jsbsim
@pytest.mark.xfail(
    strict=True,
    reason="JSBSim position at planet radius 1e10 m: ECEF ulp 7.6e-6 ft, rounded the same way "
    "at every step, drifts 2.4e-2 m in 40 s (rule A.4 tol 1.5e-6 m); see J1r",
)
def test_j1_position_agrees_at_registered_planet_radius():
    res = result("J1")
    assert res["verdict"]["per_group"]["pos"] == "pass", res["cmp"]["pos"]


@needs_jsbsim
def test_j1_position_failure_is_jsbsim_resolution_not_the_6dof():
    """At 1e10 m JSBSim's position leaves its own closed form; at 1e4 m all groups agree."""
    j1 = result("J1")
    assert not j1["closed_jsb"]["pos"]["pass"]
    assert j1["closed_af"]["pos"]["pass"]
    j1r = result("J1r")
    assert j1r["verdict"]["overall"] == "pass", (j1r["verdict"], j1r["cmp"], j1r["tol"])
    assert j1r["pass"]
    # Rotation and AeroForge results do not depend on the oracle's planet radius.
    assert j1r["closed_af"]["pos"]["max"] == pytest.approx(j1["closed_af"]["pos"]["max"])
    assert j1r["cmp"]["rate"]["max"] == pytest.approx(j1["cmp"]["rate"]["max"], rel=1e-6)


# --------------------------------------------------------------------------------------------
# J2, J3: GA manoeuvres
# --------------------------------------------------------------------------------------------
@needs_jsbsim
@pytest.mark.parametrize("name", ["J2", "J3"])
def test_ga_manoeuvre_agrees_with_jsbsim(name):
    res = result(name)
    assert "invalid" not in res, res.get("invalid")
    assert res["verdict"]["overall"] == "pass", (res["verdict"], res["cmp"], res["tol"])


# --------------------------------------------------------------------------------------------
# J4: non-level trims are equilibria of JSBSim's equations
# --------------------------------------------------------------------------------------------
@needs_jsbsim
@pytest.mark.parametrize("case", ["J4a_bank30", "J4b_climb", "J4c_rate_descending"])
def test_trim_is_equilibrium_in_jsbsim(case):
    res = result("J4")[case]
    assert res["residual_norm"] <= 1e-10
    assert res["max_abs_jsb_acc"] <= 1e-8, res["jsb_acc"]


# --------------------------------------------------------------------------------------------
# J5: linearisation vs JSBSim Jacobian
# --------------------------------------------------------------------------------------------
@needs_jsbsim
def test_linearisation_matches_jsbsim_jacobian():
    res = result("J5")
    assert res["max_abs_diff"] <= 1e-5 * res["max_abs_A"], res["max_abs_diff"]
    for p in res["eigen"]:
        assert p["abs_diff"] <= p["tol"], p
    assert len(res["eigen"]) == 8
