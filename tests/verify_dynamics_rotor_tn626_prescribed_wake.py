"""Prescribed-wake hover inflow against NACA TN 626 (issue #177): solver checks and outcome.

Harness: validation/scripts/rotor_tn626_prescribed_wake.py. The model (a lifting line per
blade with Landgrebe's generalized hover tip-vortex geometry, as restated by Ramasamy, Gold &
Bhagwat 2010, eqs. 1–3) and its acceptance criterion were fixed before it was run on TN 626
(PR body and the script's docstring). The tests check the vortex solver against closed forms
that do not involve TN 626, then record the measured outcome: the model fails the
pre-registered thrust band at 17 of 19 points (worst 1.676), the 5-bladed rotor's torque at 4°
(1.155) and the core-sensitivity limit (2.7 % against 2 %). The element and the TN 626 strict
xfails in tests/verify_dynamics_rotor.py are therefore unchanged.
"""

from __future__ import annotations

import json
import math
import pathlib
import sys

import numpy as np
import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "validation" / "scripts"))

import rotor_tn626_prescribed_wake as PW


# --------------------------------------------------------------------------------------------
# the vortex solver (no TN 626 data)
# --------------------------------------------------------------------------------------------
def test_long_straight_segment_is_the_infinite_line_vortex():
    """Γ/(2πh) at distance h, with the right-hand sign (vortex along +y, point at +x: −z)."""
    x = np.array([[0.3, 0.0, 0.0]])
    v = PW.segment_vz(x, np.array([[0.0, -1e4, 0.0]]), np.array([[0.0, 1e4, 0.0]]), 0.0)
    assert v[0, 0] == pytest.approx(-1.0 / (2.0 * math.pi * 0.3), rel=1e-8)


def test_vatistas_core_removes_the_singularity_and_vanishes_far_away():
    p1, p2 = np.array([[0.0, -1e4, 0.0]]), np.array([[0.0, 1e4, 0.0]])
    near = PW.segment_vz(np.array([[1e-9, 0.0, 0.0]]), p1, p2, 0.01)[0, 0]
    assert abs(near) < 1e-4
    far = PW.segment_vz(np.array([[0.5, 0.0, 0.0]]), p1, p2, 0.01)[0, 0]
    assert far == pytest.approx(-1.0 / (2.0 * math.pi * 0.5), rel=1e-6)


def test_helical_vortex_cylinder_reproduces_tn626_equation_2():
    """TN 626 eq. (2) (PDF p. 6): inside a semi-infinite vortex cylinder the axial velocity in
    its end plane is half the vorticity per unit length, w = ½ dΓ/dz. N helices of unit
    circulation and pitch h per turn: |w| = N/(2h)."""
    n, k = 12, 0.02
    num = PW.replace(PW.BASE, n_rev_far=200, dpsi_far=math.radians(5.0))
    psi = PW.wake_ages(num)
    wk = PW.rigid(k)
    x = np.array([[0.5, 0.0, 0.0]])
    vz = 0.0
    for b in range(n):
        az = 2.0 * math.pi * b / n - psi
        pts = np.column_stack([np.cos(az), np.sin(az), wk.z(psi)])
        vz += PW.segment_vz(x, pts[:-1], pts[1:], 0.0).sum()
    assert vz == pytest.approx(-n / (2.0 * 2.0 * math.pi * k), rel=2e-3)


def test_rigid_wake_at_the_disk_inflow_reproduces_momentum_for_many_blades():
    """θ = θ_t/r, 12 blades, a rigid helical wake descending at λ = √(C_T/2): the lifting line
    gives the momentum closed form λ = (σa/16)(√(1 + 32θ_t/(σa)) − 1), C_T = 2λ² (TN 626's
    vortex analysis, PDF pp. 8–9), up to the finite-blade tip loss."""
    sigma, th_t = 0.1, 0.05
    sa = sigma * PW.A_SLOPE
    lam = sa / 16.0 * (math.sqrt(1.0 + 32.0 * th_t / sa) - 1.0)
    res = PW.solve_ct(
        lambda r: th_t / np.maximum(r, 1e-9), sigma, 12, lambda c: PW.rigid(math.sqrt(c / 2.0))
    )
    assert res["ct"] / (2.0 * lam * lam) == pytest.approx(1.0, abs=3e-3)
    inboard = (res["r"] > 0.1) & (res["r"] < 0.9)
    assert np.max(np.abs(res["lam"][inboard] / lam - 1.0)) < 3e-3
    assert res["ct_geometry"] == pytest.approx(res["ct"], rel=1e-6)


def test_landgrebe_geometry_is_the_published_form():
    """Ramasamy, Gold & Bhagwat (2010) eqs. 1–3, untwisted: k1 = −0.25 C_T/σ until the first
    blade passage, k2 = −1.41√(C_T/2) after it, r/R = 0.78 + 0.22 exp(−(0.145 + 27 C_T)ψ)."""
    ct, sigma, nb = 0.005, 0.08, 4
    w = PW.landgrebe(ct, sigma, nb)
    k1, k2, pb = -0.25 * ct / sigma, -1.41 * math.sqrt(ct / 2.0), 2.0 * math.pi / nb
    psi = np.array([0.0, 0.5 * pb, pb, pb + 1.0, 30.0])
    expect = np.array([0.0, k1 * 0.5 * pb, k1 * pb, k1 * pb + k2, k1 * pb + k2 * (30.0 - pb)])
    np.testing.assert_allclose(w.z(psi), expect, rtol=1e-12, atol=1e-15)
    gam = 0.145 + 27.0 * ct
    np.testing.assert_allclose(w.ratio(psi), 0.78 + 0.22 * np.exp(-gam * psi), rtol=1e-12)


# --------------------------------------------------------------------------------------------
# outcome on TN 626 (measured; the pre-registered criterion is not met)
# --------------------------------------------------------------------------------------------
RESULTS = json.loads(PW.OUT.read_text(encoding="utf-8"))


def _row(blades: int, theta: float) -> dict:
    return next(r for r in RESULTS["rows"] if r["blades"] == blades and r["theta_deg"] == theta)


@pytest.mark.parametrize(("blades", "theta"), [(5, 4.0), (2, 10.0)])
def test_recorded_results_are_reproduced_by_the_script(blades, theta):
    p = PW.pw_point(theta, blades)
    r = _row(blades, theta)
    assert p["ct"] == pytest.approx(r["ct_model"], rel=1e-6)
    assert p["cq"] == pytest.approx(r["cq_model"], rel=1e-6)


def test_prescribed_wake_fails_the_preregistered_criterion():
    assert RESULTS["pass"] is False
    assert len(RESULTS["ct_outside"]) == 17
    assert RESULTS["ct_max_abs_dev"] == pytest.approx(0.676, abs=1e-3)
    assert [tuple(x) for x in RESULTS["cq_outside"]] == [(5, 4.0, 1.155)]
    assert RESULTS["core_sensitivity_max"] > PW.CORE_TOL
    assert RESULTS["convergence_max"] < PW.CONV_TOL


def test_prescribed_wake_raises_thrust_above_the_uniform_element_at_every_asserted_point():
    """The model moves every asserted point away from the data, not toward it."""
    rows = [r for r in RESULTS["rows"] if r["asserted"]]
    assert all(r["ct_ratio"] > r["uniform"] for r in rows)


def test_diagnostics_locate_the_cause_in_the_wake_geometry():
    """With a rigid momentum wake the same lifting line reproduces the element's two worst
    points; Landgrebe's axial law alone, and then the contraction, raise the thrust."""
    d = RESULTS["diagnostics"]
    assert [tuple(x) for x in d["rigid_momentum"]["outside"]] == [(4, 4.0, 1.123), (5, 4.0, 1.172)]
    r = _row(5, 4.0)
    assert r["uniform"] == pytest.approx(r["rigid_momentum"], abs=0.01)
    assert r["rigid_momentum"] < r["landgrebe_no_contraction"] < r["ct_ratio"]
    assert PW.diagnostic_ct("rigid_momentum", 4.0, 5) / r["ct_meas"] == pytest.approx(
        r["rigid_momentum"], rel=1e-6
    )
