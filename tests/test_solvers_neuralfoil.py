"""NeuralFoil adapter: analytic limits, symmetry, domain/confidence reporting, plumbing.

What NeuralFoil is expected to reproduce: it is a neural surrogate of XFoil (viscous panel
method with e^N transition), not of thin-airfoil theory. Thin-airfoil theory (zero thickness,
inviscid, small α) is only the leading-order approximation of what XFoil computes; thickness
raises and the boundary layer lowers the lift slope, and viscous decambering shrinks |α_L0| and
|cm|. Hence:

* exact symmetry properties (odd cl, cm; even cd for a symmetric section) are tested tightly;
* thin-airfoil values are tested as *consistency bands* whose width is set by the size of the
  neglected first-order effects (t/c = 12 % → bands of ±10 % on cl_α, ±25 % on α_L0 and cm);
* nothing here validates NeuralFoil against experiment.
"""

from __future__ import annotations

import math
import pathlib

import numpy as np
import pytest

pytest.importorskip("neuralfoil", reason="needs `uv sync --extra aero`")

from aero_checks import naca4_thin_airfoil

from aeroforge.solvers import SolverInputError, default_registry, execute
from aeroforge.solvers.aero.asb3d import NF_RE_RANGE

NF = default_registry().get("neuralfoil")


def polar(spec, **settings):
    return execute(NF, spec, settings)


def test_detect_reports_version():
    av = NF.detect()
    assert av.available and av.version == "0.3.3"


def test_training_re_range_constant_matches_shipped_distribution():
    # NF_RE_RANGE is quoted in manifests; recompute it from the package data.
    import neuralfoil

    d = np.load(pathlib.Path(neuralfoil.__file__).parent / "nn_weights_and_biases"
                / "scaled_input_distribution.npz")
    mu = float(d["mean_inputs_scaled"][21])  # (ln Re − 12.5)/3.5, see neuralfoil/main.py
    sd = float(np.sqrt(d["cov_inputs_scaled"][21, 21]))
    lo, hi = math.exp(12.5 + 3.5 * (mu - 2 * sd)), math.exp(12.5 + 3.5 * (mu + 2 * sd))
    # constants are rounded to 2 significant figures → ≤ 2.5 % relative rounding error
    assert NF_RE_RANGE[0] == pytest.approx(lo, rel=0.025)
    assert NF_RE_RANGE[1] == pytest.approx(hi, rel=0.025)


def test_symmetric_section_is_exactly_odd_even():
    a = np.radians(np.array([-6.0, -3.0, -1.0, 0.0, 1.0, 3.0, 6.0]))
    out = polar({"naca": "0012"}, alpha=a, reynolds=3e6)
    cl, cd, cm = out["cl"], out["cd"], out["cm"]
    # Exact symmetry → only round-off remains; 1e-9 absolute on O(1) coefficients.
    assert abs(cl[3]) < 1e-9 and abs(cm[3]) < 1e-9
    np.testing.assert_allclose(cl, -cl[::-1], atol=1e-9)
    np.testing.assert_allclose(cm, -cm[::-1], atol=1e-9)
    np.testing.assert_allclose(cd, cd[::-1], atol=1e-9)
    assert np.all(cd > 0)


def test_symmetric_lift_slope_near_thin_airfoil_2pi():
    # Thin-airfoil theory: cl_α = 2π /rad (zero thickness, inviscid). For NACA 0012 at
    # Re = 6e6 the thickness (+O(t/c)) and boundary-layer (−) corrections are each of order
    # t/c ≈ 0.12; band ±10 % around 2π.
    a = np.radians(np.linspace(-2, 2, 5))
    out = polar({"naca": "0012"}, alpha=a, reynolds=6e6, model_size="xxxlarge")
    cla = np.polyfit(a, out["cl"], 1)[0]
    assert cla == pytest.approx(2 * math.pi, rel=0.10)


def test_cambered_zero_lift_angle_and_cm_near_thin_airfoil():
    # NACA 2412: m = 0.02, p = 0.4. Thin-airfoil α_L0 and cm_c/4 computed by quadrature in
    # aero_checks.naca4_thin_airfoil. Bands ±25 %: thickness/viscous decambering corrections
    # of order 2·t/c.
    a_l0_th, cm_th = naca4_thin_airfoil(0.02, 0.4)
    a = np.radians(np.linspace(-4, 0, 9))
    out = polar({"naca": "2412"}, alpha=a, reynolds=6e6, model_size="xxxlarge")
    fit = np.polyfit(a, out["cl"], 1)
    a_l0_nf = -fit[1] / fit[0]
    assert a_l0_nf == pytest.approx(a_l0_th, rel=0.25)
    assert float(np.mean(out["cm"])) == pytest.approx(cm_th, rel=0.25)
    assert a_l0_nf < 0 and np.all(out["cm"] < 0)  # positive camber: nose-down cm, α_L0 < 0


def test_prandtl_glauert_trend():
    # Linearised subsonic theory: cl_α(M) = cl_α(0)/sqrt(1 − M²) (Prandtl–Glauert). AeroSandbox
    # applies a Laitone correction, PG × (1 + O(M²·Cp/(2β²))); at M = 0.3 and |Cp| ≲ 0.5 over
    # most of the chord the higher-order term is ≲ 3 %; band 5 %.
    a = np.radians(np.linspace(-2, 2, 5))
    s0 = np.polyfit(a, polar({"naca": "0012"}, alpha=a, reynolds=6e6, mach=0.0)["cl"], 1)[0]
    s3 = np.polyfit(a, polar({"naca": "0012"}, alpha=a, reynolds=6e6, mach=0.3)["cl"], 1)[0]
    assert s3 / s0 == pytest.approx(1 / math.sqrt(1 - 0.3**2), rel=0.05)


def test_confidence_and_domain_reporting():
    out = polar({"naca": "0012"}, alpha=np.radians([0.0, 2.0]), reynolds=1e2)
    assert any(w.variable == "reynolds" for w in out.domain_warnings)
    c = out["analysis_confidence"]
    assert np.all((c >= 0) & (c <= 1))
    out = polar({"naca": "0012"}, alpha=np.radians([0.0]), reynolds=1e6, confidence_warn=1.01)
    assert any("analysis_confidence" in w for w in out.warnings)
    out = polar({"naca": "0012"}, alpha=np.radians([25.0]), reynolds=1e6, mach=0.5)
    assert {w.variable for w in out.domain_warnings} == {"alpha", "mach"}


def test_flap_sign_te_down_increases_lift():
    a = np.radians([0.0])
    up = polar({"naca": "0012"}, alpha=a, reynolds=3e6, flap_deflection=math.radians(-5))
    dn = polar({"naca": "0012"}, alpha=a, reynolds=3e6, flap_deflection=math.radians(5))
    assert dn["cl"][0] > 0 > up["cl"][0]
    assert any("flap" in w for w in dn.warnings)


def test_flap_pitching_moment_is_not_modelled_characterisation():
    # Characterisation of a documented limitation (docs/modules/aero-adapters.md): AeroSandbox
    # 4.2.10 models a flap only as an effective-alpha shift (kulfan_airfoil.py), so the
    # nose-down cm_c/4 increment of a TE-down flap is absent. Thin-airfoil flap theory gives
    # Δcm_c/4 = −½ sin θh (1 − cos θh) δ with cos θh = 1 − 2 x_h; for x_h = 0.75, δ = 5°:
    # −0.057. We assert the adapter's |Δcm| is below 10 % of that, i.e. that the effect is
    # missing; if a future AeroSandbox models it, this test fails and the docs must change.
    xh, d = 0.75, math.radians(5)
    th = math.acos(1 - 2 * xh)
    dcm_theory = -0.5 * math.sin(th) * (1 - math.cos(th)) * d
    a = np.radians([0.0])
    base = polar({"naca": "0012"}, alpha=a, reynolds=3e6)["cm"][0]
    dn = polar({"naca": "0012"}, alpha=a, reynolds=3e6, flap_deflection=d,
               flap_hinge_x_over_c=xh)["cm"][0]
    assert abs(dn - base) < 0.1 * abs(dcm_theory)


def test_coordinates_path_equals_naca_path():
    import aerosandbox as asb

    xy = asb.Airfoil("naca2412").coordinates
    a = np.radians([-2.0, 0.0, 4.0])
    o1 = polar({"naca": "2412"}, alpha=a, reynolds=2e6)
    o2 = polar({"coordinates": xy, "name": "n2412"}, alpha=a, reynolds=2e6)
    np.testing.assert_allclose(o1["cl"], o2["cl"], rtol=0, atol=1e-12)
    assert o1.provenance == "solver_output" and o1.units["alpha"] == "rad"


def test_input_validation():
    with pytest.raises(SolverInputError):
        polar({"naca": "23012"}, alpha=[0.0], reynolds=1e6)
    with pytest.raises(SolverInputError):
        polar({"coordinates": [[0, 0], [1, 0]]}, alpha=[0.0], reynolds=1e6)
    with pytest.raises(SolverInputError):
        polar({"naca": "0012"}, alpha=[0.0], reynolds=-1)
    with pytest.raises(SolverInputError):
        polar({"naca": "0012"}, alpha=[0.0, 1.0], reynolds=[1e6, 2e6, 3e6])
    with pytest.raises(SolverInputError):
        polar({"naca": "0012"}, alpha=[0.0], reynolds=1e6, model_size="huge")
