"""Tests of the cost-model fitting code (not of any measured numbers)."""

import math

import numpy as np
import pytest
from scipy.stats import t as student_t

from aeroforge.resources.costmodels import CostModels, Fit, fit, load


def test_linear_recovers_exact_coefficients():
    x = [1, 2, 4, 8, 16]
    y = [3 + 2 * v for v in x]
    f = fit("linear", x, y)
    # Exact data: OLS is exact up to round-off (1e-12 relative is far above double eps x cond).
    assert f.coef == pytest.approx([3, 2], rel=1e-12)
    assert f.r2 == pytest.approx(1.0, abs=1e-12)
    assert f.residuals["max_abs_rel"] < 1e-12
    assert f.mean(10) == pytest.approx(23, rel=1e-12)


def test_power_recovers_exponent_and_back_transforms():
    x = np.array([10, 100, 1000, 10000], dtype=float)
    y = 5 * x**1.5
    f = fit("power", x, y)
    assert f.coef[1] == pytest.approx(1.5, rel=1e-12)
    assert math.exp(f.coef[0]) == pytest.approx(5, rel=1e-10)
    assert f.mean(50) == pytest.approx(5 * 50**1.5, rel=1e-10)


def test_loglinear_recovers_coefficients():
    x = np.array([5, 10, 20, 40, 60], dtype=float)
    y = 30 + 4 * np.log(x)
    f = fit("loglinear", x, y)
    assert f.coef == pytest.approx([30, 4], rel=1e-12)


def test_constant_interval_matches_textbook_formula():
    # For y = c0: prediction interval for a new observation is ybar +- t_{n-1} s sqrt(1 + 1/n).
    y = [1.0, 1.2, 0.9, 1.1, 1.05]
    f = fit("constant", [1] * len(y), y)
    p = f.predict(1.0, level=0.9)
    n, s = len(y), float(np.std(y, ddof=1))
    half = student_t.ppf(0.95, n - 1) * s * math.sqrt(1 + 1 / n)
    assert p["value"] == pytest.approx(np.mean(y), rel=1e-12)
    assert p["hi"] - p["value"] == pytest.approx(half, rel=1e-10)
    assert p["value"] - p["lo"] == pytest.approx(half, rel=1e-10)
    assert not p["extrapolated"]


def test_prediction_interval_coverage_simulated():
    # Linear model with Gaussian noise: a 90 % prediction interval must cover ~90 % of new
    # observations. 2000 seeded trials: binomial sd = sqrt(.9*.1/2000) = 0.0067, so +-0.025
    # is > 3.5 sd.
    rng = np.random.default_rng(12345)
    x = np.repeat([1.0, 2.0, 4.0, 8.0], 3)
    hits = 0
    trials = 2000
    for _ in range(trials):
        y = 1.0 + 0.5 * x + rng.normal(0, 0.2, x.size)
        f = fit("linear", x, y)
        p = f.predict(5.0, level=0.9)
        y_new = 1.0 + 0.5 * 5.0 + rng.normal(0, 0.2)
        hits += p["lo"] <= y_new <= p["hi"]
    assert abs(hits / trials - 0.9) < 0.025


def test_power_interval_is_asymmetric_and_positive():
    rng = np.random.default_rng(7)
    x = np.repeat([100.0, 400.0, 1600.0], 4)
    y = 2e-3 * x**2 * np.exp(rng.normal(0, 0.05, x.size))
    p = fit("power", x, y).predict(800.0)
    assert 0 < p["lo"] < p["value"] < p["hi"]
    assert (p["hi"] - p["value"]) > (p["value"] - p["lo"])


def test_extrapolation_flag():
    f = fit("linear", [1, 2, 3], [1, 2, 3.1])
    assert f.predict(2.5)["extrapolated"] is False
    assert f.predict(10)["extrapolated"] is True


def test_no_dof_gives_no_interval():
    f = fit("linear", [1, 2], [1, 3])
    p = f.predict(1.5)
    assert p["lo"] is None and p["hi"] is None
    assert f.resid_std is None


@pytest.mark.parametrize(
    ("model", "x", "y"),
    [
        ("cubic", [1, 2], [1, 2]),
        ("linear", [1], [1]),
        ("linear", [2, 2, 2], [1, 2, 3]),
        ("power", [0, 1, 2], [1, 2, 3]),
        ("power", [1, 2, 3], [1, -2, 3]),
        ("linear", [1, 2], [1, float("nan")]),
        ("linear", [1, 2, 3], [1, 2]),
    ],
)
def test_invalid_inputs_raise(model, x, y):
    with pytest.raises(ValueError):
        fit(model, x, y)


def test_roundtrip_and_estimate_warnings(tmp_path):
    f = fit("linear", [1, 2, 4, 8], [1.1, 2.0, 4.2, 7.9], x_name="n", y_name="wall_s", y_unit="s")
    cm = CostModels(
        calibration={"machine_id": "test", "host_loaded": True},
        models={"w": {"wall_s": f}},
    )
    path = tmp_path / "cm.json"
    cm.save(path)
    cm2 = load(path)
    assert isinstance(cm2.models["w"]["wall_s"], Fit)
    est = cm2.estimate("w", 3.0)
    assert est["targets"]["wall_s"]["value"] == pytest.approx(f.mean(3.0))
    assert est["targets"]["wall_s"]["unit"] == "s"
    assert any("loaded host" in w for w in est["warnings"])
    est_far = cm2.estimate("w", 100.0)
    assert any("outside calibrated range" in w for w in est_far["warnings"])
    with pytest.raises(KeyError):
        cm2.estimate("missing", 1.0)
    with pytest.raises(ValueError):
        cm2.estimate("w", None)


def test_quiet_calibration_has_no_loaded_warning():
    f = fit("constant", [1, 1, 1], [1.0, 1.1, 0.9])
    cm = CostModels(calibration={"machine_id": "q", "host_loaded": False}, models={"w": {"t": f}})
    assert cm.estimate("w")["warnings"] == []


def test_poor_fit_is_warned():
    # Data that a straight line does not describe (a step): R^2 well below 0.9.
    f = fit("linear", [1, 2, 3, 4, 5, 6], [1, 1, 1, 5, 1, 1])
    assert f.r2 is not None and f.r2 < 0.9
    cm = CostModels(calibration={"host_loaded": False}, models={"w": {"t": f}})
    assert any("poor fit" in w for w in cm.estimate("w", 3.0)["warnings"])
