"""asb.vlm option ``camber_normal`` (#62 round 2, D12).

``"collocation_slope"`` makes each panel normal follow the camber slope at the ¾-chord
collocation point (AVL's rule) instead of AeroSandbox's panel-mean slope. Study and the
pre-registered adoption rule (not met, so the option is opt-in):
validation/reports/aero62-r2-preregistration.md §1, validation/reports/aero62r2-d12-variants.json.
"""

from __future__ import annotations

import math

import pytest
from verify_avl_xfoil_r2_crossval import FC, doc

from aeroforge.solvers import execute
from aeroforge.solvers.aero import asb3d
from aeroforge.solvers.base import SolverInputError
from aeroforge.solvers.registry import default_registry

pytest.importorskip("aerosandbox")
VLM = default_registry().get("asb.vlm")


def run(ac, c, s=4, rule=None):
    opts = {"chordwise_resolution": c, "spanwise_resolution": s}
    if rule is not None:
        opts["camber_normal"] = rule
    return execute(VLM, ac, {"conditions": FC, "derivatives": False, "options": opts})


def test_default_is_aerosandbox_rule():
    assert VLM.default_options()["camber_normal"] == "panel_mean"
    ac = doc(tail=False, fin=False, taper=False)
    assert float(run(ac, 10)["CL"][0]) == float(run(ac, 10, rule="panel_mean")["CL"][0])


def test_uncambered_wing_is_unchanged():
    # δ ≡ 0 on a symmetric section, so the rotated normal equals the panel normal; only
    # round-off of cos 0 / sin 0 can differ: 1e-12 relative.
    ac = doc(tail=False, fin=False, taper=False, wing_af="n0012")
    a, b = run(ac, 10), run(ac, 10, rule="collocation_slope")
    for k in ("CL", "Cm", "CD"):
        assert float(b[k][0]) == pytest.approx(float(a[k][0]), rel=1e-12, abs=1e-15), k


@pytest.mark.parametrize("taper", [False, True])
def test_d12_criterion_met_with_collocation_slope(taper):
    # The D12 criterion (verify_avl_xfoil_r2_crossval: CL changes by ≤ 1 % from 16 to 32
    # chordwise panels), on the D12 rectangle and the tapered wing; no D12 camber flag.
    ac = doc(tail=False, fin=False, taper=taper)
    o16, o32 = run(ac, 16, rule="collocation_slope"), run(ac, 32, rule="collocation_slope")
    cl16, cl32 = float(o16["CL"][0]), float(o32["CL"][0])
    assert abs(cl32 / cl16 - 1.0) <= 0.01, (cl16, cl32)
    assert asb3d.FLAG_CAMBER_BC not in {f.code for f in o32.flags}


def test_first_order_estimate_predicts_the_change():
    # lattice_diagnostics estimates, to first order in δ, the change from the panel-mean rule
    # to the collocation-slope rule; the exact change must agree within 10 % of itself (δ is a
    # few degrees, so second-order terms are a few per cent of the first-order change).
    ac = doc(tail=False, fin=False, taper=False)
    a = run(ac, 10)
    b = run(ac, 10, rule="collocation_slope")
    flag = next(f for f in a.flags if f.code == asb3d.FLAG_CAMBER_BC)
    est = float(flag.message.split("ΔCL ")[1].split(" ")[0])
    exact = float(b["CL"][0]) - float(a["CL"][0])
    assert exact > 0.0 and math.isfinite(est)
    assert abs(est - exact) <= 0.10 * abs(exact), (est, exact)


def test_unknown_rule_is_rejected():
    with pytest.raises(SolverInputError, match="camber_normal"):
        run(doc(tail=False, fin=False, taper=False), 8, rule="midpoint")
