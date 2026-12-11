"""Parametric-uncertainty Monte Carlo: exact gain-scaling relations and reproducibility."""

import math

import numpy as np
import pytest
from control_models import longitudinal

from aeroforge.control import autopilot, robustness
from aeroforge.control.lti import LinearModel

NOMINAL = longitudinal()
DESIGN = autopilot.pitch_attitude_hold(NOMINAL)


def scaled(p):
    """Elevator effectiveness scaled by factor k (the whole elevator column of B)."""
    B = NOMINAL.B.copy()
    B[:, 0] *= p["k"]
    return LinearModel(NOMINAL.A, B, NOMINAL.C, NOMINAL.D, NOMINAL.states, NOMINAL.inputs,
                       NOMINAL.outputs)


def test_gain_margin_scales_exactly_with_effectiveness():
    gm1 = DESIGN.analysis.margins["elevator"].gain_margin_db
    k_up = 10 ** (gm1 / 20)  # loop L_k = k L_1 at the elevator break -> unstable for k > k_up
    res = robustness.monte_carlo(scaled, DESIGN.spec, {"k": robustness.Uniform(0.2, 1.5 * k_up)},
                                 n=24, seed=3)
    k = res.params["k"]
    # Classification must follow the analytic boundary (skip samples within 1e-6 of it).
    far = np.abs(k / k_up - 1) > 1e-6
    np.testing.assert_array_equal(res.stable[far], (k < k_up)[far])
    # Stable samples: |GM_dB(k)| = |GM_dB(1) - 20 log10 k| (same phase crossover).
    st = res.stable
    expected = np.abs(gm1 - 20 * np.log10(k[st]))
    # Crossover located to 1e-12 relative -> GM in dB accurate to ~1e-9 dB; use 1e-7 dB.
    np.testing.assert_allclose(res.margins["elevator"]["gm_db"][st], expected, atol=1e-7)
    assert np.all(res.margins["elevator"]["gm_db"][~st] == 0.0)
    wc = res.worst_case()
    assert wc["stable_fraction"] == pytest.approx(np.mean(k < k_up))
    assert wc["max_abs_pole_z"]["params"]["k"] == pytest.approx(k.max())


def test_monte_carlo_is_reproducible_and_seed_dependent():
    dist = {"k": robustness.Normal(1.0, 0.1)}
    a = robustness.monte_carlo(scaled, DESIGN.spec, dist, n=5, seed=7)
    b = robustness.monte_carlo(scaled, DESIGN.spec, dist, n=5, seed=7)
    c = robustness.monte_carlo(scaled, DESIGN.spec, dist, n=5, seed=8)
    np.testing.assert_array_equal(a.params["k"], b.params["k"])
    np.testing.assert_array_equal(a.margins["elevator"]["pm_deg"], b.margins["elevator"]["pm_deg"])
    assert not np.array_equal(a.params["k"], c.params["k"])
    pct = a.percentiles()
    assert set(pct) >= {"elevator.gm_db", "elevator.pm_deg", "min_damping"}
    assert all(math.isfinite(v) for v in pct["elevator.pm_deg"])
