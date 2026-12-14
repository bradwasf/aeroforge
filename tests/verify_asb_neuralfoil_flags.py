"""NeuralFoil adapter result flags: flap moment, post-stall blend, compared regime.

Flap: a flap run must not return its pitching moment unflagged.

Thin-airfoil theory gives the flap's section moment increment about c/4,
Δcm = −½ sin θh (1 − cos θh) δ with cos θh = 1 − 2 x_h (−0.057 for δ = 5°, x_h = 0.75).
AeroSandbox 4.2.10 models a flap as an effective-α shift only, so the adapter's Δcm is near zero
(tests/test_solvers_neuralfoil.py characterises this). The result must therefore carry an
``unvalidated`` flag on ``cm`` whenever a flap is deflected, and none without a flap.

Compared regime: NeuralFoil was compared with XFOIL 6.99 at Mach 0, Re 5e5–6e6, NACA 00tt/m4tt
sections (m ≤ 6, tt 06–18), N_crit 9, free transition, model xlarge, no flap, α −2…4°
(tests/test_cross_xfoil_neuralfoil.py, tests/verify_asb_neuralfoil_xfoil.py). Outside it every
predicted output carries ``neuralfoil.outside_benchmark_regime``; inside it the never-compared
outputs carry ``neuralfoil.quantity_not_benchmarked`` and cl/cd/cm at other α carry
``neuralfoil.alpha_outside_benchmarked_range``.
"""

from __future__ import annotations

import math

import numpy as np
import pytest

pytest.importorskip("neuralfoil", reason="needs `uv sync --extra aero`")

from aeroforge.solvers import default_registry, execute

FLAP = "neuralfoil.flap_section_moment_missing"
BLEND = "neuralfoil.post_stall_blend"


def polar(spec, **settings):
    return execute(default_registry().get("neuralfoil"), spec, settings)


def codes(out) -> list[str]:
    return [f.code for f in out.flags]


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
    flagged = [f for f in out.flags if f.code == FLAP]
    assert flagged and flagged[0].status == "unvalidated", out.flags
    assert flagged[0].quantities == ("cm",)
    assert out.unvalidated


def test_no_flap_no_flap_flag():
    out = polar({"naca": "2412"}, alpha=np.radians([0.0, 4.0]), reynolds=1e6)
    assert FLAP not in codes(out)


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
    assert BLEND not in codes(out)
    raw = polar({"naca": "0012"}, alpha=np.radians([17.38]), reynolds=8.86e6, mach=0.15,
                include_360_deg_effects=False)
    assert BLEND not in codes(raw)
    assert raw["cm"][0] > 0.0


def test_post_stall_blend_flag_lists_the_moved_alphas():
    out = polar({"naca": "0012"}, alpha=np.radians([2.0, 17.38]), reynolds=8.86e6, mach=0.15)
    (f,) = [x for x in out.flags if x.code == BLEND]
    assert "17.38" in f.message and "α = 2," not in f.message and "α = 2°" not in f.message


# ---- compared regime ---------------------------------------------------------------------------
OUTSIDE = "neuralfoil.outside_benchmark_regime"
NOT_BENCH = "neuralfoil.quantity_not_benchmarked"
ALPHA = "neuralfoil.alpha_outside_benchmarked_range"
PREDICTED = {"cl", "cd", "cm", "top_xtr", "bot_xtr", "cpmin", "mach_crit", "mach_dd"}
NEVER_COMPARED = {"top_xtr", "bot_xtr", "cpmin", "mach_crit", "mach_dd"}
INSIDE = dict(alpha=np.radians([-2.0, 0.0, 2.0, 4.0]), reynolds=1e6)


def test_inside_the_compared_regime_only_the_never_compared_outputs_are_flagged():
    for spec, settings in [({"naca": "0012"}, INSIDE),
                           ({"naca": "6409"}, dict(INSIDE, reynolds=5e5)),
                           ({"naca": "0006"}, dict(INSIDE, reynolds=6e6)),
                           ({"naca": "4418"}, dict(INSIDE, mach=0.0))]:
        out = polar(spec, **settings)
        assert codes(out) == [NOT_BENCH], (spec, out.flags)
        (f,) = out.flags
        assert f.status == "unvalidated" and set(f.quantities) == NEVER_COMPARED
        assert not {"cl", "cd", "cm"} & set(f.quantities)


def _coords():
    import aerosandbox as asb
    return {"coordinates": asb.Airfoil("naca0012").coordinates, "name": "NACA 0012"}


DEPARTURES = {
    "Re 2e5": ({"naca": "0012"}, dict(reynolds=2e5), "Re = "),
    "Re 1e7": ({"naca": "0012"}, dict(reynolds=1e7), "Re = "),
    "M 0.1": ({"naca": "0012"}, dict(mach=0.1), "M = 0.1"),
    "n_crit 7": ({"naca": "0012"}, dict(n_crit=7.0), "n_crit"),
    "xtr_upper 0.5": ({"naca": "0012"}, dict(xtr_upper=0.5), "xtr_upper"),
    "model large": ({"naca": "0012"}, dict(model_size="large"), "model_size"),
    "flap 5 deg": ({"naca": "0012"}, dict(flap_deflection=math.radians(5.0)), "flap_deflection"),
    "coordinates": (None, {}, "coordinates"),
    "NACA 0024": ({"naca": "0024"}, {}, "NACA 0024"),
    "NACA 2312": ({"naca": "2312"}, {}, "NACA 2312"),
    "NACA 8412": ({"naca": "8412"}, {}, "NACA 8412"),
}


@pytest.mark.parametrize("name", list(DEPARTURES))
def test_each_departure_from_the_compared_regime_flags_every_output(name):
    spec, extra, reason = DEPARTURES[name]
    out = polar(spec if spec is not None else _coords(), **dict(INSIDE, **extra))
    assert codes(out).count(OUTSIDE) == 1 and NOT_BENCH not in codes(out), out.flags
    (f,) = [x for x in out.flags if x.code == OUTSIDE]
    assert f.status == "unvalidated" and set(f.quantities) == PREDICTED
    assert reason in f.message, f.message


def test_one_point_outside_flags_the_run_and_names_the_value():
    out = polar({"naca": "0012"}, alpha=np.radians([0.0, 2.0]), reynolds=[1e6, 3e5])
    (f,) = [x for x in out.flags if x.code == OUTSIDE]
    assert "3e+05" in f.message and "1e+06" not in f.message


def test_alpha_outside_the_compared_range_is_flagged_on_cl_cd_cm():
    out = polar({"naca": "0012"}, alpha=np.radians([-2.0, 4.0, 8.0]), reynolds=1e6)
    assert codes(out) == [NOT_BENCH, ALPHA], out.flags
    (f,) = [x for x in out.flags if x.code == ALPHA]
    assert f.status == "unvalidated" and set(f.quantities) == {"cl", "cd", "cm"}
    assert "α = 8°" in f.message
    low = polar({"naca": "0012"}, alpha=np.radians([-3.0]), reynolds=1e6)
    assert ALPHA in codes(low)
