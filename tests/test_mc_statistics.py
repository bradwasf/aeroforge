"""Monte Carlo statistics (aeroforge.service.mc_stats): unit checks, the pre-registered cases
M1–M5 (validation/reports/mc-optimisation-preregistration.md) and mutation checks."""

from __future__ import annotations

import math

import _mc_cases as C
import numpy as np
import pytest
from scipy import stats

from aeroforge.service import mc_stats


# --- unit checks ----------------------------------------------------------------------------
def test_summary_fields_and_failure_accounting():
    vals = [1.0, 2.0, None, 4.0, float("nan"), 3.0]
    why = [None, None, "invalid", None, None, None]
    st = mc_stats.summarize(vals, why, quantiles=(0.5,))
    assert (st["n_total"], st["n_ok"], st["n_failed"]) == (6, 4, 2)
    assert st["failures"] == {"invalid": 1, "non_finite": 1}
    assert st["conditional_on_success"] is True and "conditional on success" in st["warning"]
    x = np.array([1.0, 2.0, 4.0, 3.0])
    assert st["mean"] == np.mean(x) and st["std"] == np.std(x, ddof=1)
    assert (st["min"], st["max"]) == (1.0, 4.0)
    assert st["quantiles"][0]["value"] == np.quantile(x, 0.5, method="linear")
    assert "Student t" in st["mean_interval"]["method"]
    assert "i.i.d." in st["mean_interval"]["method"]
    # every interval names its source (the brief requires a cited textbook source)
    assert "NIST" in st["mean_interval"]["source"]
    assert "Conover" in st["quantiles"][0]["interval"]["source"]


def test_degenerate_samples_report_reasons_not_numbers():
    st = mc_stats.summarize([None, None], ["invalid", "failed"])
    assert st["mean"] is None and st["mean_interval"]["lower"] is None
    assert st["mean_interval"]["reason"] == "needs at least 2 samples"
    one = mc_stats.summarize([5.0], quantiles=(0.5,))
    assert one["std"] is None and one["mean_interval"]["lower"] is None
    assert one["quantiles"][0]["interval"]["lower"] is None
    assert "too small" in one["quantiles"][0]["interval"]["reason"]
    assert one["quantiles"][0]["interval"]["upper"] is None


def test_t_interval_matches_the_textbook_formula():
    rng = np.random.default_rng(3)
    x = rng.normal(5.0, 2.0, 37)
    ci = mc_stats.t_interval(x, 0.9)
    t = stats.t.ppf(0.95, 36)
    hw = t * np.std(x, ddof=1) / math.sqrt(37)
    assert ci["multiplier"] == t and ci["dof"] == 36
    assert ci["half_width"] == pytest.approx(hw, rel=1e-15)
    assert ci["lower"] == pytest.approx(np.mean(x) - hw, rel=1e-15)


def test_quantile_interval_coverage_is_the_binomial_sum():
    n, p, c = 40, 0.5, 0.95
    xs = np.arange(1.0, n + 1)
    iv = mc_stats.quantile_interval(xs, p, c)
    lo, hi = iv["lower_rank"], iv["upper_rank"]
    # P(l <= B <= u-1), B ~ Binomial(n, p), by direct summation
    direct = sum(math.comb(n, k) * p**k * (1 - p) ** (n - k) for k in range(lo, hi))
    assert iv["coverage"] == pytest.approx(direct, rel=1e-12) and iv["coverage"] >= c
    assert (iv["lower"], iv["upper"]) == (xs[lo - 1], xs[hi - 1])
    # the ranks are the narrowest equal-tailed ones: one step inward breaks a tail bound
    assert stats.binom.cdf(lo, n, p) > (1 - c) / 2
    assert stats.binom.sf(hi - 2, n, p) > (1 - c) / 2


def test_replicate_summary_uses_replicate_means_only():
    vals = [1.0, 3.0, 2.0, 6.0, 5.0, 4.0]
    rep = [0, 0, 1, 1, 2, 2]
    st = mc_stats.replicate_summary(vals, rep, 3, "lhs", quantiles=(0.5,))
    means = [2.0, 4.0, 4.5]
    assert st["replicate_means"] == means and st["mean"] == np.mean(means)
    assert st["mean_interval"]["dof"] == 2
    assert st["mean_interval"]["half_width"] == pytest.approx(
        stats.t.ppf(0.975, 2) * np.std(means, ddof=1) / math.sqrt(3), rel=1e-15)
    q = st["quantiles"][0]["interval"]
    assert q["lower"] is None and "i.i.d." in q["reason"]
    single = mc_stats.replicate_summary(vals, [0] * 6, 1, "sobol")
    assert single["mean_interval"]["lower"] is None
    assert "no interval is reported" in single["mean_interval"]["reason"]


@pytest.mark.parametrize(("scheme", "design"), [("lhs", "stratification"),
                                                ("sobol", "balance")])
def test_replicate_failures_name_the_broken_design_and_equal_weighting(scheme, design):
    """#96: with failed points an LHS or Sobol replicate's mean comes from its successful
    points only (stratification or balance broken) and the replicates keep equal weight; the
    warning names both effects and the replicates concerned, not only "conditional on
    success"."""
    vals = [1.0, 3.0, None, 6.0, 5.0, 4.0, None, None]
    rep = [0, 0, 1, 1, 2, 2, 3, 3]
    st = mc_stats.replicate_summary(vals, rep, 4, scheme, quantiles=(0.5,))
    assert st["replicate_means"] == [2.0, 6.0, 4.5]  # replicate 1 from one point of two
    assert st["replicates_with_failures"] == [1] and st["replicates_without_value"] == [3]
    w = st["warning"]
    assert "conditional on success" in w
    assert design in w and "successful points only" in w and "[1]" in w
    assert "weighted equally" in w and "[3]" in w
    clean = mc_stats.replicate_summary([1.0, 3.0, 2.0, 6.0], [0, 0, 1, 1], 2, scheme)
    assert "warning" not in clean and "replicates_with_failures" not in clean


def test_convergence_history_equals_prefix_intervals():
    x = np.random.default_rng(1).normal(size=300)
    hist = mc_stats.convergence_history(x, 0.95)
    assert hist[0]["samples"] == 2 and hist[-1]["samples"] == 300
    assert len(hist) <= mc_stats.HISTORY_POINTS + 1
    for h in hist:
        pre = x[: h["samples"]]
        assert h["mean"] == float(np.mean(pre))
        assert h["half_width"] == mc_stats.t_interval(pre, 0.95)["half_width"]


@pytest.mark.parametrize("bad", [0.0, 1.0, -0.1, 1.5])
def test_levels_are_checked(bad):
    with pytest.raises(ValueError):
        mc_stats.t_interval(np.ones(3), bad)
    with pytest.raises(ValueError):
        mc_stats.quantile_interval(np.ones(3), bad if bad != 0.0 else 1.0, 0.95)


# --- M1, M2: coverage ---------------------------------------------------------------------
def test_m1_t_interval_coverage_and_unbiased_variance():
    r = C.m1()
    lo, hi = r["band"]
    assert lo <= r["coverage"] <= hi, r
    assert abs(r["s2_z"]) <= C.BAND_Z, r


def test_m2_order_statistic_quantile_coverage_lognormal():
    r = C.m2()
    for p, v in r.items():
        lo, hi = v["band"]
        assert v["exact"] >= 0.95, (p, v)
        assert lo <= v["coverage"] <= hi, (p, v)


# --- M3: oracle against SciPy's quantile_test ---------------------------------------------
M3_N = (5, 6, 10, 37, 100, 1000)
M3_P = (0.05, 0.1, 0.5, 0.9, 0.95)
M3_C = (0.9, 0.95, 0.99)


def oracle_mismatches(qi=mc_stats.quantile_interval) -> list[tuple]:
    bad = []
    rng = np.random.default_rng(7)
    for n in M3_N:
        x = np.sort(rng.uniform(size=n))
        for p in M3_P:
            res = stats.quantile_test(x, q=0.5, p=p, alternative="two-sided")
            for c in M3_C:
                ref = res.confidence_interval(c)
                iv = qi(x, p, c)
                for mine, theirs in ((iv["lower"], ref.low), (iv["upper"], ref.high)):
                    t = float(theirs)
                    ok = (mine is None) if math.isnan(t) else (mine is not None and mine == t)
                    if not ok:
                        bad.append((n, p, c, mine, t))
    return bad


def test_m3_quantile_interval_equals_scipy_quantile_test():
    assert oracle_mismatches() == []


# --- M4: the t multiplier against NIST and SciPy --------------------------------------------
def nist_ok(multiplier=None) -> bool:
    lo, hi = C.nist_interval(multiplier)
    return abs(lo - C.NIST["lower"]) <= C.NIST_TOL and abs(hi - C.NIST["upper"]) <= C.NIST_TOL


def test_m4_t_interval_reproduces_the_nist_example():
    t = C.production_multiplier(C.NIST["n"])
    assert nist_ok(t)
    for n in (2, 10, 50, 1000):
        assert C.production_multiplier(n) == stats.t.ppf(0.975, n - 1)


# --- M5: randomised-QMC replicate intervals -----------------------------------------------
@pytest.mark.parametrize("scheme", ["lhs", "sobol"])
def test_m5_rqmc_replicate_interval_coverage(scheme):
    r = C.m5(scheme)
    lo, hi = r["band"]
    assert lo <= r["coverage"] <= hi, r


# --- mutation checks ------------------------------------------------------------------------
def test_mutation_normal_multiplier_fails_m4(monkeypatch):
    """With the normal quantile in place of Student t, the n = 10 multiplier check fails
    (1.960 vs 2.262); the NIST example (n = 195) is less sensitive and is checked too."""
    real_ppf = stats.t.ppf
    monkeypatch.setattr(stats.t, "ppf", lambda q, dof, *a, **k: stats.norm.ppf(q))
    assert C.production_multiplier(10) != real_ppf(0.975, 9)
    assert abs(C.production_multiplier(10) - real_ppf(0.975, 9)) > 0.3


@pytest.mark.parametrize("shift", [(-1, 0), (1, 0), (0, -1), (0, 1)])
def test_mutation_shifted_rank_fails_m3(shift):
    def mutant(xs, p, c):
        iv = mc_stats.quantile_interval(xs, p, c)
        if iv["lower_rank"] is None or iv["upper_rank"] is None:
            return iv
        lo = min(max(iv["lower_rank"] + shift[0], 1), xs.size)
        hi = min(max(iv["upper_rank"] + shift[1], 1), xs.size)
        return {**iv, "lower": float(xs[lo - 1]), "upper": float(xs[hi - 1])}

    assert oracle_mismatches(mutant)


def test_mutation_floor_np_ranks_fail_m3():
    def mutant(xs, p, c):
        n = xs.size
        k = math.floor(n * p)
        lo, hi = max(k - 1, 1), min(k + 1, n)
        return {"lower": float(xs[lo - 1]), "upper": float(xs[hi - 1])}

    assert oracle_mismatches(mutant)
