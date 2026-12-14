"""Root cause of the rotor element's NACA TN 626 thrust excess (issue #177).

Harness: validation/scripts/rotor_tn626_rootcause.py. It uses the same a-priori inputs and the
same pre-registered band as tests/verify_dynamics_rotor.py (|C_T,model/C_T,meas − 1| ≤ 0.12,
4° ≤ θ ≤ 10°, 19 points). The tests check the study's solver and then record its outcome. No
candidate correction from public physics brings every point into the band: Prandtl tip loss
(annular, or the factor B with either inflow convention), the TN 626 Table VI section curve,
and tip loss with the section curve together. The excess decreases with θ/σ, and the tip-loss
factor does the opposite. The counts below are the measured outcomes, so that a change in the
study or in the data shows up here.
"""

from __future__ import annotations

import math
import pathlib
import sys

import numpy as np
import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "validation" / "scripts"))

import rotor_naca_tn626 as RT
import rotor_tn626_rootcause as RC

_RUN = None


def _run() -> dict:
    global _RUN
    if _RUN is None:
        _RUN = RC.run()
    return _RUN


# --------------------------------------------------------------------------------------------
# the study's solvers
# --------------------------------------------------------------------------------------------
@pytest.mark.parametrize("theta_t", [0.05, 0.1, 0.2])
@pytest.mark.parametrize("sigma", [0.04, 0.1])
def test_annular_solver_reproduces_the_ideal_twist_closed_form(theta_t, sigma):
    """θ(r) = θ_t/r without tip loss gives uniform inflow:
    4λ² = (σa/2)(θ_t − λ) → λ = (σa/16)(√(1 + 32θ_t/(σa)) − 1), C_T = 2λ²."""
    sa = sigma * RC.A
    lam = sa / 16.0 * (math.sqrt(1.0 + 32.0 * theta_t / sa) - 1.0)
    ct, lams = RC.annular(lambda r: theta_t / r, sigma, 4, RC.linear_lift, False)
    assert np.max(np.abs(lams / lam - 1.0)) <= 1e-12
    assert ct == pytest.approx(2.0 * lam * lam, rel=1e-12)


def test_prandtl_f_limits():
    """F → 1 inboard and F = 0 at the tip; F rises with blade count."""
    assert RC.prandtl_f(1.0, 0.05, 4) == 0.0
    assert RC.prandtl_f(0.3, 0.05, 4) == pytest.approx(1.0, abs=1e-12)
    assert RC.prandtl_f(0.97, 0.05, 2) < RC.prandtl_f(0.97, 0.05, 5) < 1.0


def test_uniform_model_is_the_element():
    """The study's closed form reproduces the element on every asserted point (1e-9)."""
    by_key = {(r["table"], r["theta_deg"]): r for r in _run()["rows"]}
    for r in RT.run_r1()["rows"]:
        if r["asserted"]:
            assert by_key[(r["table"], r["theta_deg"])]["uniform"] == pytest.approx(
                r["ct_ratio"], rel=1e-9
            )


# --------------------------------------------------------------------------------------------
# outcome
# --------------------------------------------------------------------------------------------
#: measured: (points outside the 12 % band, max |ratio − 1|) of each candidate
OUTCOME = {
    "uniform": (4, 0.175),
    "annular_prandtl": (4, 0.196),
    "annular_section": (3, 0.182),
    "annular_section_prandtl": (1, 0.153),
    "uniform_B_full_disk": (1, 0.138),
    "uniform_B_effective_disk": (3, 0.125),
}


@pytest.mark.parametrize("model", RC.MODELS)
def test_no_candidate_correction_closes_the_band(model):
    s = _run()["summary"][model]
    n_out, worst = OUTCOME[model]
    assert s["n_outside"] == n_out
    assert s["max_abs_dev"] == pytest.approx(worst, abs=6e-4)
    # the 5-bladed rotor at 4° is above the band under every candidate
    assert any(nb == 5 and th == 4 and ratio > 1.12 for nb, th, ratio in s["outside"])


def test_excess_falls_with_theta_over_sigma():
    """Uniform-inflow ratio against θ/σ for θ ≤ 10°: Spearman rank correlation below −0.85
    for θ/σ ≤ 2.5 (measured −0.975), and every row with θ/σ ≥ 1.5 lies within 6 % of the data."""
    rows = [r for r in _run()["rows"] if r["theta_deg"] <= 10]
    lo = [r for r in rows if r["theta_over_sigma"] <= 2.5]
    x = np.argsort(np.argsort([r["theta_over_sigma"] for r in lo]))
    y = np.argsort(np.argsort([r["uniform"] for r in lo]))
    rho = float(np.corrcoef(x, y)[0, 1])
    assert rho < -0.85, rho
    assert all(abs(r["uniform"] - 1) <= 0.06 for r in rows if r["theta_over_sigma"] >= 1.5)


def test_measured_ct_over_sigma2_depends_on_theta_over_sigma():
    """Rows at equal θ/σ (σ ∝ N_b, so 2° on 2 blades = 4° on 4 blades) have measured
    C_T/σ² within 4 %, although their blade angles of attack differ by N_b ratio (2–2.5)."""
    rows = {(r["blades"], r["theta_deg"]): r for r in _run()["rows"]}
    for group in (((2, 2), (4, 4)), ((2, 4), (3, 6), (4, 8), (5, 10))):
        tsig = [rows[k]["ct_meas"] / rows[k]["sigma"] ** 2 for k in group]
        assert max(tsig) / min(tsig) - 1 <= 0.04, (group, tsig)


def test_tip_loss_factor_scales_against_the_excess():
    """B = 1 − √(2C_T)/N_b on the measured C_T: at equal θ/σ it is the same for every blade
    count (within 2 %), and 1 − B grows with θ/σ, while the excess falls."""
    rows = {(r["blades"], r["theta_deg"]): r for r in _run()["rows"]}

    def loss(k):
        return math.sqrt(2 * rows[k]["ct_meas"]) / k[0]

    eq = [loss(k) for k in ((2, 4), (3, 6), (4, 8), (5, 10))]
    assert max(eq) / min(eq) - 1 <= 0.02, eq
    for nb, thetas in ((4, (2, 4, 6, 8, 10)), (5, (2, 4, 6, 8, 10))):
        losses = [loss((nb, t)) for t in thetas]
        excess = [rows[(nb, t)]["uniform"] for t in thetas]
        assert np.all(np.diff(losses) > 0)
        assert excess[0] > excess[-1]
