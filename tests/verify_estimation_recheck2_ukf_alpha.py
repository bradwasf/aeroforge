# ruff: noqa: RUF001, RUF002
"""Re-check 2: is the UKF default α = 1 (b2b8e59) supported by its consistency evidence?

Criteria C1–C4 and the verdict rule are in validation/reports/estimation-verification.md §13.1
(commit 84ed871), fixed before the study ``validation/scripts/ukf_alpha_study2.py`` was run.

The tests here are fast, seeded versions of the two findings:

* C1: the package UKF equals an independent textbook UKF (the study's ``ref_ukf_run``) to
  ≤ 1e-8 relative on the strong range–bearing case.
* T5: in the *Bayesian* design (x̂₀ fixed, truth ~ N(x̂₀, P₀); the design in which an exact-moment
  LMMSE update has E[NEES] = n exactly), the UKF's first update has a deterministic gain K and
  covariance P (they do not depend on z), so ANEES = tr(P⁻¹·E[e eᵀ]) can be estimated from many
  cheap draws of (truth, z) without re-running the filter. On the strong case α = 1 is then
  *less* consistent than α = 1e-3, contrary to the documented rationale for the default.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import numpy as np
import pytest

from aeroforge.estimation import MerweScaledSigmaPoints, UnscentedKalmanFilter

_PATH = Path(__file__).resolve().parents[1] / "validation" / "scripts" / "ukf_alpha_study2.py"


def _study():
    spec = importlib.util.spec_from_file_location("ukf_alpha_study2", _PATH)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["ukf_alpha_study2"] = mod
    spec.loader.exec_module(mod)
    return mod


def test_c1_package_ukf_matches_independent_textbook_ukf():
    st = _study()
    model = st.make_model("strong", 1)
    for j in range(25):
        xh0, truth, zs = st.draw(model, "replica", j)
        _ne, _se, xs, ps = st.pkg_run(model, xh0, truth, zs, 1.0)
        rx, rp = st.ref_ukf_run(model, xh0, zs, 1.0)
        assert np.max(np.abs(xs - rx) / (np.abs(rx) + 1.0)) <= 1e-8
        for k in range(st.N_STEPS):
            assert np.max(np.abs(ps[k] - rp[k])) / np.max(np.abs(rp[k])) <= 1e-8


def _bayes_first_update_anees(scen: str, alpha: float, n_draws: int, seed: int):
    """Per-draw NEES/4 of the UKF first update in the Bayesian design (deterministic K, P)."""
    st = _study()
    model = st.make_model(scen, 1)
    x0, p0, r = model["x0"], model["p0"], model["r"]
    f = UnscentedKalmanFilter(x0, p0, MerweScaledSigmaPoints(4, alpha=alpha))
    zd = np.array([200.0, 0.0])
    res = f.update(zd, model["h"], r, residual=model["resid"])
    zhat = zd - res.innovation
    g = np.random.default_rng(seed)
    truth = x0 + g.standard_normal((n_draws, 4)) @ np.linalg.cholesky(p0).T
    z = st.h_rb_vec(truth) + g.standard_normal((n_draws, 2)) @ np.linalg.cholesky(r).T
    y = z - zhat
    y[:, 1] = st.wrap(y[:, 1])
    e = truth - (x0 + y @ res.gain.T)
    return np.einsum("ij,ij->i", e, np.linalg.solve(f.P, e.T).T) / 4.0


T5 = (
    "defect T5 (medium; evidence/docs): the α = 1 default (ukf.py module docstring, "
    "docs/modules/estimation.md §1.4) is justified by first-update ANEES 5.90 vs 101 on the strong "
    "range–bearing case, but that holds only in the study's design (fixed truth, random x̂₀). In "
    "the Bayesian design (x̂₀ fixed, truth ~ prior; exact-moment LMMSE has E[NEES] = n exactly) "
    "α = 1 is slightly LESS consistent: ANEES/n 13.26 vs 12.63, paired diff +0.631 [0.506, 0.756] "
    "(N = 20 000, report §13.4); both are ≈ 13x overconfident"
)


@pytest.mark.xfail(strict=True, reason=T5)
def test_t5_alpha_one_more_consistent_on_strong_case_in_bayesian_design():
    """The documented claim, tested where E[NEES] = n is a theorem for the exact LMMSE."""
    a1 = _bayes_first_update_anees("strong", 1.0, 100_000, 515)
    a3 = _bayes_first_update_anees("strong", 1e-3, 100_000, 515)  # same draws (paired)
    d = a1 - a3
    hi = d.mean() + 1.96 * d.std(ddof=1) / np.sqrt(d.size)
    print(f"\nANEES/n α=1 {a1.mean():.3f}, α=1e-3 {a3.mean():.3f}, paired diff upper CI {hi:.3f}")
    assert hi < 0.0


def test_mild_case_alpha_one_closer_to_consistent_in_bayesian_design():
    """The part of the rationale that does hold in the Bayesian design (C3(b))."""
    a1 = _bayes_first_update_anees("mild", 1.0, 100_000, 516)
    a3 = _bayes_first_update_anees("mild", 1e-3, 100_000, 516)
    assert abs(a1.mean() - 1.0) < abs(a3.mean() - 1.0)
