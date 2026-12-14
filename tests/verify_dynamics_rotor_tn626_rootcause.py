"""Root cause of the rotor element's NACA TN 626 thrust excess (issue #177).

Harness: validation/scripts/rotor_tn626_rootcause.py. It uses the same a-priori inputs and the
same pre-registered band as tests/verify_dynamics_rotor.py (|C_T,model/C_T,meas − 1| ≤ 0.12,
4° ≤ θ ≤ 10°, 19 points). The tests check the study's solver and then record its outcome.
Uniform momentum inflow with κ = 1 underpredicts the inflow at low θ/σ. None of the candidate
corrections with a-priori inputs brings every point into the band: Prandtl tip loss (annular,
or the factor B with either inflow convention) and the TN 626 Table VI section curve each leave
1–4 points outside; together they leave one, the 5-bladed rotor at 4°, at 1.153 (3.3 % outside).
The thrust fraction tip loss removes grows with θ/σ, while the excess falls. Applying the
induced-power factor to the thrust inflow as well (λ = κ√(C_T/2)) puts all 19 points in the
band for κ = 1.05–1.20, with the 5-bladed rotor's torque at 4° still above its band; it is a
sensitivity, not an a-priori correction. The counts below are the measured outcomes, so that a
change in the study or in the data shows up here.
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


def test_tip_loss_with_the_section_curve_leaves_one_point_3_percent_out():
    """The closest candidate leaves only the 5-bladed rotor at 4°, at 1.153."""
    s = _run()["summary"]["annular_section_prandtl"]
    assert [tuple(x) for x in s["outside"]] == [(5, 4, 1.153)]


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


def test_equal_theta_over_sigma_collapse_does_not_separate_the_candidates():
    """Rows at equal θ/σ (σ ∝ N_b, so 2° on 2 blades = 4° on 4 blades) have measured C_T/σ²
    within 4 % (measured 3.3 % and 1.8 %). Uniform inflow makes C_T/σ² a function of θ/σ only,
    but so nearly does the Table VI section-curve model (spread 2.2–2.6 % at the same rows,
    with or without tip loss), so the collapse is a property of the data and not evidence for
    one candidate over another."""
    rows = {(r["blades"], r["theta_deg"]): r for r in _run()["rows"]}
    for group in (((2, 2), (4, 4)), ((2, 4), (3, 6), (4, 8), (5, 10))):

        def spread(model: str | None, group=group) -> float:
            v = [
                rows[k]["ct_meas"] * (rows[k][model] if model else 1.0) / rows[k]["sigma"] ** 2
                for k in group
            ]
            return max(v) / min(v) - 1

        assert spread(None) <= 0.04, group
        assert spread("uniform") <= 1e-9
        for model in ("annular_section", "annular_section_prandtl"):
            assert 0.015 <= spread(model) <= 0.04, (group, model, spread(model))


def test_tip_loss_removes_a_thrust_fraction_that_grows_with_theta_over_sigma():
    """The thrust fraction Prandtl's B removes from the uniform-inflow element,
    1 − C_T(B)/C_T(uniform), on every row of each rotor (both inflow conventions): it is the
    same for every blade count at equal θ/σ (within 1e-6) and grows with θ/σ (4 blades:
    1.1 % at θ/σ = 0.21 to 8.4 % at 2.47 over the full disk), while the excess falls."""
    by = {(r["blades"], r["theta_deg"]): r for r in _run()["rows"]}

    def removed(k, effective_disk: bool) -> float:
        r = by[k]
        th = math.radians(r["theta_deg"])
        return 1.0 - RC.uniform_b(th, r["sigma"], k[0], effective_disk) / RC.uniform(th, r["sigma"])

    for eff in (False, True):
        eq = [removed(k, eff) for k in ((2, 4), (3, 6), (4, 8), (5, 10))]
        assert max(eq) - min(eq) <= 1e-6, eq
        for nb in (2, 3, 4, 5):
            keys = sorted(k for k in by if k[0] == nb)
            frac = [removed(k, eff) for k in keys]
            assert np.all(np.diff(frac) > 0), (nb, eff, frac)
    four = [removed((4, t), False) for t in (1, 12)]
    assert four[0] == pytest.approx(0.0111, abs=5e-4)
    assert four[1] == pytest.approx(0.0835, abs=5e-4)
    excess = [by[(nb, t)]["uniform"] for nb, t in ((4, 2), (4, 4), (4, 8), (4, 12))]
    assert np.all(np.diff(excess) < 0), excess


#: measured: (C_T max |ratio − 1|, C_Q ratio of the 5-bladed rotor at 4°) for each κ
KAPPA_INFLOW = {
    "1.05": (0.113, 1.096),
    "1.10": (0.060, 1.085),
    "1.15": (0.086, 1.074),
    "1.20": (0.116, 1.064),
}


@pytest.mark.parametrize("kappa", sorted(KAPPA_INFLOW))
def test_kappa_in_the_thrust_inflow_is_recorded_as_a_sensitivity(kappa):
    """λ = κ√(C_T/2) in the thrust as well as in the power: every asserted C_T point is inside
    the 12 % band for κ = 1.05–1.20, and the only torque point outside 0.70–1.05 is the
    5-bladed rotor at 4° (the one already outside with κ = 1)."""
    s = _run()["kappa_inflow"][kappa]
    ct_dev, cq_5_4 = KAPPA_INFLOW[kappa]
    assert s["ct_outside"] == []
    assert s["ct_max_abs_dev"] == pytest.approx(ct_dev, abs=6e-4)
    assert [tuple(x) for x in s["cq_outside"]] == [(5, 4, cq_5_4)]


def test_kappa_inflow_at_one_is_the_element():
    """κ = 1 in the sensitivity model gives the element's C_T and C_Q (1e-9)."""
    by_key = {(r["table"], r["theta_deg"]): r for r in _run()["rows"]}
    for r in RT.run_r1()["rows"]:
        if r["asserted"]:
            row = by_key[(r["table"], r["theta_deg"])]
            ct, cq = RC.kappa_inflow(math.radians(r["theta_deg"]), row["sigma"], 1.0)
            assert ct / row["ct_meas"] == pytest.approx(r["ct_ratio"], rel=1e-9)
            assert cq / row["cq_meas"] == pytest.approx(r["cq_ratio"], rel=1e-9)
