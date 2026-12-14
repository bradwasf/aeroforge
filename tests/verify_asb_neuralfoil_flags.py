"""NeuralFoil adapter: a flap run must not return its pitching moment unflagged.

Thin-airfoil theory gives the flap's section moment increment about c/4,
Δcm = −½ sin θh (1 − cos θh) δ with cos θh = 1 − 2 x_h (−0.057 for δ = 5°, x_h = 0.75).
AeroSandbox 4.2.10 models a flap as an effective-α shift only, so the adapter's Δcm is near zero
(tests/test_solvers_neuralfoil.py characterises this). The result must therefore carry an
``unvalidated`` flag on ``cm`` whenever a flap is deflected, and none without a flap.
"""

from __future__ import annotations

import math

import numpy as np
import pytest

pytest.importorskip("neuralfoil", reason="needs `uv sync --extra aero`")

from aeroforge.solvers import default_registry, execute


def polar(spec, **settings):
    return execute(default_registry().get("neuralfoil"), spec, settings)


def _thin_airfoil_dcm(x_hinge: float, delta: float) -> float:
    th = math.acos(1.0 - 2.0 * x_hinge)
    return -0.5 * math.sin(th) * (1.0 - math.cos(th)) * delta


@pytest.mark.parametrize("delta_deg", [5.0, -5.0])
def test_flap_run_flags_cm_unvalidated(delta_deg):
    a = np.radians([0.0, 4.0])
    d = math.radians(delta_deg)
    base = polar({"naca": "0012"}, alpha=a, reynolds=3e6)
    out = polar({"naca": "0012"}, alpha=a, reynolds=3e6, flap_deflection=d,
                flap_hinge_x_over_c=0.75)
    # the increment is far from thin-airfoil theory (so a flag is required) ...
    dcm = float(out["cm"][0] - base["cm"][0])
    assert abs(dcm - _thin_airfoil_dcm(0.75, d)) > 0.5 * abs(_thin_airfoil_dcm(0.75, d))
    # ... and the result says so on cm
    flagged = [f for f in out.flags if f.status == "unvalidated" and "cm" in f.quantities]
    assert flagged, out.flags
    assert out.unvalidated
    assert "cl" not in flagged[0].quantities and "cd" not in flagged[0].quantities


def test_no_flap_no_flag():
    out = polar({"naca": "2412"}, alpha=np.radians([0.0, 4.0]), reynolds=1e6)
    assert not out.flags
    assert not out.unvalidated


# ---- AeroSandbox's post-stall blend -----------------------------------------------------------
# NASA TM-4074 Table I (NACA 0012, M 0.15, free transition, Re 8.86e6) measures cm_c/4 = +0.028 at
# alpha 17.38 deg and XFOIL 6.99 gives +0.031 there (tests/verify_asb_neuralfoil_xfoil.py setup);
# with AeroSandbox's 360-degree blend on (the adapter default) the adapter's cm is negative. The
# blended points must be flagged; attached-flow points must not be.


def test_post_stall_blend_points_are_flagged_unvalidated():
    out = polar({"naca": "0012"}, alpha=np.radians([17.38]), reynolds=8.86e6, mach=0.15)
    assert out["cm"][0] < 0.0  # the blended value has the wrong sign vs TM-4074 (+0.028)
    f = [x for x in out.flags if x.code == "neuralfoil.post_stall_blend"]
    assert f and f[0].status == "unvalidated" and "cm" in f[0].quantities


def test_attached_flow_is_not_flagged_and_unblended_run_is_not_flagged():
    a = np.radians(np.arange(-4.0, 8.01, 2.0))
    out = polar({"naca": "0012"}, alpha=a, reynolds=3e6, mach=0.15)
    assert not out.flags
    raw = polar({"naca": "0012"}, alpha=np.radians([17.38]), reynolds=8.86e6, mach=0.15,
                include_360_deg_effects=False)
    assert not raw.flags
    assert raw["cm"][0] > 0.0
