"""Independent verification: finite-difference derivatives, physical signs, rate reference point.

Reviewer-written (PR #20). Signs are derived from first principles (body FRD axes, moments
about the reference point):
* Cm_α < 0: the reference (x = 0.25 m, wing c/4) is ahead of the neutral point (aft tail).
* Cn_β > 0: β > 0 is wind from the right; the aft fin is pushed left (CY_β < 0) → nose right.
* Cl_β < 0 with dihedral: the right (windward) half sees more α under β > 0 → left-roll.
* Cl_p < 0, Cm_q < 0, Cn_r < 0: pure damping (the moving surface sees an opposing α change).
* Cl_r > 0 at CL > 0: r > 0 speeds up the left wing → more left-wing lift → right roll.
* CL_q > 0: q > 0 raises the tail's α (tail moves down relative to the air).
"""

from __future__ import annotations

import math

import pytest
from _verify_aero_common import DEG, REF, aircraft, conventional, fc, run, scalar, sec

pytest.importorskip("aerosandbox")

METHODS = ("asb.vlm", "asb.aerobuildup")
KEYS = ("CL_alpha", "Cm_alpha", "CY_beta", "Cl_beta", "Cn_beta", "Cl_p", "Cm_q", "CL_q",
        "Cn_r", "Cl_r")
ALL_STEPS = ("alpha", "beta", "p", "q", "r")


@pytest.mark.parametrize("method", METHODS)
def test_signs(method):
    o = run(method, conventional(), [fc(alpha_deg=4)], derivatives=True)
    d = {k: scalar(o, k) for k in KEYS}
    assert d["CL_alpha"] > 0 and d["Cm_alpha"] < 0
    assert d["CY_beta"] < 0 and d["Cn_beta"] > 0 and d["Cl_beta"] < 0
    assert d["Cl_p"] < 0 and d["Cm_q"] < 0 and d["Cn_r"] < 0
    assert d["Cl_r"] > 0 and d["CL_q"] > 0


@pytest.mark.parametrize("method", METHODS)
def test_dihedral_effect_monotone(method):
    """Wing alone: Cl_β must become more negative as dihedral increases (0° → 3° → 6°)."""
    vals = []
    for g in (0.0, 3.0, 6.0):
        ac = conventional(dihedral_deg=g, with_tail=False, with_fin=False)
        vals.append(scalar(run(method, ac, [fc(alpha_deg=4)], derivatives=True,
                               derivative_vars=["beta"]), "Cl_beta"))
    assert vals[0] > vals[1] > vals[2]


@pytest.mark.parametrize("method", METHODS)
def test_step_halving_truncation(method):
    """Default half-step 1e-3 vs a 1e-5 reference (round-off at 1e-5 is ~1e-16/1e-5 ≈ 1e-11,
    negligible). Required: relative error ≤ 1e-3 for every derivative (fixed beforehand: a
    0.1 % derivative error is well inside any method's modelling error), and the error must
    shrink when the step is halved (consistent central-difference behaviour)."""
    ac = conventional()

    def D(h):
        o = run(method, ac, [fc(alpha_deg=4)], derivatives=True,
                steps={k: h for k in ALL_STEPS})
        return {k: scalar(o, k) for k in KEYS}

    ref, d1, d2 = D(1e-5), D(1e-3), D(5e-4)
    for k in KEYS:
        e1 = abs(d1[k] - ref[k])
        e2 = abs(d2[k] - ref[k])
        assert e1 <= 1e-3 * abs(ref[k]) + 1e-9, (k, d1[k], ref[k])
        assert e2 <= e1 + 1e-9, (k, e1, e2)


def test_rates_act_about_moment_reference():
    """Single rectangular wing (VLM). Moving the rotation centre (= moment reference) a
    distance l AHEAD of the wing adds the uniform velocity ω × (Q − P) = (0, 0, q l) in body
    axes (downward) → Δα = q l / V → ΔCL_q = CL_α · 2l/c̄. If the solver rotated about the
    geometry origin instead, CL_q would not change at all. Tolerance 0.5 % (small-angle
    equivalence of a uniform w and an α change; central differences exact for VLM)."""
    def wing(xref):
        return aircraft({"w": {"role": "main_wing",
                               "sections": [sec((2, 0, 0), 1), sec((2, 5, 0), 1)]}},
                        {**REF, "moment_reference": [xref, 0.0, 0.0]})

    a = run("asb.vlm", wing(2.25), [fc(alpha_deg=2)], derivatives=True,
            derivative_vars=["alpha", "q"])
    b = run("asb.vlm", wing(0.25), [fc(alpha_deg=2)], derivatives=True,
            derivative_vars=["alpha", "q"])
    arm = 2.0
    want = scalar(a, "CL_q") + scalar(a, "CL_alpha") * 2 * arm / 1.0
    assert scalar(b, "CL_q") == pytest.approx(want, rel=5e-3)


def test_rate_derivatives_body_axis_p_at_alpha():
    """Contract: damping is per unit BODY rate. At α = 8°, a body roll rate p contains a
    stability-axis yaw-rate component p sin α; check the adapter does not silently rotate
    rates: Cl_p from derivatives equals the hand central difference with body p."""
    from aeroforge.solvers.aero._asb import FlightCondition

    ac = conventional()
    V, b, h = 40.0, 10.0, 0.01
    o = run("asb.vlm", ac, [fc(V=V, alpha_deg=8)], derivatives=True, derivative_vars=["p"],
            steps={"p": h})
    plus = run("asb.vlm", ac, [FlightCondition(velocity=V, alpha=8 * DEG, p=2 * V * h / b)])
    minus = run("asb.vlm", ac, [FlightCondition(velocity=V, alpha=8 * DEG, p=-2 * V * h / b)])
    for c in ("Cl", "Cn", "CY"):
        want = (scalar(plus, c) - scalar(minus, c)) / (2 * h)
        assert scalar(o, f"{c}_p") == pytest.approx(want, rel=1e-9, abs=1e-12)


def test_neutral_point_from_two_references():
    """Independent NP: x_np = x_ref − Cm_α c̄ / CN_α evaluated with a reference ahead and a
    reference behind; both must give the same x_np (VLM, rigid transfer) to 1e-6 m."""
    import numpy as np

    vals = []
    for xr in (0.0, 2.0):
        d = conventional().model_dump(mode="json")
        d["geometry"]["reference"]["moment_reference"] = [xr, 0.0, 0.0]
        from aeroforge.model import Aircraft

        o = run("asb.vlm", Aircraft.model_validate(d), [fc(alpha_deg=3)], derivatives=True,
                derivative_vars=["alpha"])
        a = 3 * DEG
        cn_a = (scalar(o, "CL_alpha") * math.cos(a) - scalar(o, "CL") * math.sin(a)
                + scalar(o, "CD_alpha") * math.sin(a) + scalar(o, "CD") * math.cos(a))
        vals.append(xr - scalar(o, "Cm_alpha") * 1.0 / cn_a)
        assert float(np.ravel(o["x_np_struct"])[0]) == pytest.approx(vals[-1], abs=1e-9)
    assert vals[0] == pytest.approx(vals[1], abs=1e-6)
