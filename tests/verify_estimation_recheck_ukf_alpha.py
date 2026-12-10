# ruff: noqa: RUF001, RUF002
"""UKF α study, regression part (the full study is validation/scripts/ukf_alpha_study.py, whose
docstring holds the expectations E1–E4 and the decision rule written before the first run).

This test re-runs the two pre-registered, quantitative expectations on fresh draws
(N = 400, seed 2718, not used by the recorded study):

E1 linear benchmark: every (α, κ) gives the KF result to ≤ 1e-6 relative in x and P (the UT is
   exact for affine maps; round-off grows like ε/α²), and its ANEES is inside the two-sided
   Bonferroni band (confidence 1 − 0.05/3) at k = 1, 5, 30.
E2 strongly nonlinear range–bearing: the first-update ANEES (κ = 0) decreases monotonically
   with α ∈ {1e-3, 1e-2, 0.1, 0.5, 1}.
Plus the weight algebra the recommendation relies on: ``W₀ᵐ = 1 − 1/α²`` for κ = 0, so every
α < 1 has a negative central weight (−999 999 at the default α = 1e-3); for κ = 3 − n (n = 4)
``W₀ᵐ < 0`` even at α = 1.
"""

from __future__ import annotations

import importlib.util
import itertools
import sys
from pathlib import Path

import numpy as np
import pytest
from aeroforge.estimation import MerweScaledSigmaPoints, chi2_interval

_PATH = Path(__file__).resolve().parents[1] / "validation" / "scripts" / "ukf_alpha_study.py"


def _study_module():
    spec = importlib.util.spec_from_file_location("ukf_alpha_study", _PATH)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["ukf_alpha_study"] = mod
    spec.loader.exec_module(mod)
    return mod


R2 = (
    "defect R2 (nit): MerweScaledSigmaPoints forms n + λ as (α²(n+κ) − n) + n (ukf.py:89, 98), "
    "cancelling log10(1/α²) digits: at α = 1e-3, n + λ is 4.000000000115e-6 instead of 4e-6 "
    "(rel. error 2.9e-11), so W₀ᵐ misses 1 − 1/α² by 2.9e-11 and ΣW − 1 = 4.4e-11. Harmless "
    "(the weights are self-consistent, i.e. those of a marginally different α), but avoidable: "
    "compute n + λ = α²(n + κ) directly"
)


@pytest.mark.parametrize(
    "alpha",
    [pytest.param(1e-3, marks=pytest.mark.xfail(strict=True, reason=R2)), 1e-2, 0.1, 0.5, 1.0],
)
def test_central_weight_algebra(alpha):
    wm, wc = MerweScaledSigmaPoints(4, alpha=alpha).weights()
    assert wm[0] == pytest.approx(1.0 - 1.0 / alpha**2, rel=1e-12, abs=1e-12)
    assert wc[0] == pytest.approx(wm[0] + 3.0 - alpha**2, rel=1e-12, abs=1e-12)
    assert wm.sum() == pytest.approx(1.0, abs=1e-9)
    wk, _ = MerweScaledSigmaPoints(4, alpha=alpha, kappa=-1.0).weights()
    assert wk[0] < 0.0


@pytest.mark.slow
def test_ukf_alpha_preregistered_expectations_on_fresh_draws():
    st = _study_module()
    n, seed = 400, 2718
    lo, hi = chi2_interval(4, n, 1 - 0.05 / 3)
    lin = [st.one_run("linear", seed, j) for j in range(n)]
    keys = [k for k in lin[0] if k != "ekf"]
    for key in keys:
        assert not any(r[key]["failed"] for r in lin)
        dx = max(
            np.max(np.abs(r[key]["x"][1:] - r["ekf"]["x"][1:]) / (np.abs(r["ekf"]["x"][1:]) + 1))
            for r in lin
        )
        dp = max(
            np.max(np.abs(r[key]["P"][1:] - r["ekf"]["P"][1:])) / np.max(np.abs(r["ekf"]["P"][1:]))
            for r in lin
        )
        assert dx <= 1e-6 and dp <= 1e-6, (key, dx, dp)
        ne = np.array([r[key]["nees"] for r in lin])
        for k in (1, 5, 30):
            assert lo <= ne[:, k].mean() <= hi, (key, k, ne[:, k].mean(), lo, hi)
    strong = [st.one_run("strong", seed, j) for j in range(n)]
    a1 = [np.mean([r[f"a={a:g},k=0"]["nees"][1] for r in strong]) for a in st.ALPHAS]
    print(f"\nstrong first-update ANEES (κ=0) for α={st.ALPHAS}: {np.round(a1, 2)}")
    assert all(x > y for x, y in itertools.pairwise(a1))
