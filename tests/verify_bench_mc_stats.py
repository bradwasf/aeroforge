"""Independent checks of the Monte Carlo statistics and sampling designs (validation campaign,
bench-mc): ``aeroforge.service.mc_stats`` and the replicate designs of
``aeroforge.service.experiments``.

References: an exact rational-arithmetic oracle for the distribution-free order-statistic
interval; the NIST/SEMATECH e-Handbook t table (``validation/reference/nist_t_critical_values.csv``);
SciPy's ``ttest_1samp(...).confidence_interval`` and ``scipy.stats.qmc`` as established
implementations; closed-form moments of f = Σ x_i², x ~ U(0, 1)^4. Coverage studies use fixed
seeds and a two-sided 99.9 % binomial band, c ± 3.29·sqrt(c(1 − c)/R).
"""

from __future__ import annotations

import csv
import math
from collections.abc import Callable
from fractions import Fraction
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from scipy import stats
from scipy.stats import qmc

from aeroforge.model.aircraft import NormalDist, TriangularDist
from aeroforge.service import experiments as E
from aeroforge.service import mc_stats as M

ROOT = Path(__file__).resolve().parents[1]
Z999 = 3.29  # two-sided 99.9 % normal quantile used for every binomial band

# ---------------------------------------------------------------- exact order-statistic oracle


def _exact_tails(n: int, p: float) -> tuple[list[int], list[int], int]:
    """Integer numerators of P(B <= k) and P(B >= k + 1), k = 0..n-1, over the common
    denominator D^n, with p and 1 - p the exact binary values of the float p."""
    fp = Fraction(p)
    D = fp.denominator
    a, b = fp.numerator, D - fp.numerator
    apow, bpow = [1] * (n + 1), [1] * (n + 1)
    for k in range(1, n + 1):
        apow[k] = apow[k - 1] * a
        bpow[k] = bpow[k - 1] * b
    terms = [math.comb(n, k) * apow[k] * bpow[n - k] for k in range(n + 1)]
    total = D ** n
    cdf, acc = [], 0
    for k in range(n):
        acc += terms[k]
        cdf.append(acc)
    sf = [total - c for c in cdf]  # P(B >= k + 1)
    return cdf, sf, total


def _oracle(n: int, p: float, confidence: float) -> dict[str, Any]:
    half = Fraction((1.0 - confidence) / 2.0)  # α/2 as the float the module forms
    cdf, sf, total = _exact_tails(n, p)
    # tail/total <= hn/hd  <=>  tail·hd <= hn·total (integers, no normalisation)
    hn, hd = half.numerator, half.denominator
    lim = hn * total
    lo = [k for k in range(n) if cdf[k] * hd <= lim]
    hi = [k for k in range(n) if sf[k] * hd <= lim]
    j_lo = lo[-1] if lo else None
    j_hi = hi[0] if hi else None
    cover = Fraction(1)
    if j_lo is not None:
        cover -= Fraction(cdf[j_lo], total)
    if j_hi is not None:
        cover -= Fraction(sf[j_hi], total)

    def tie(num: int) -> bool:  # |num/total − α/2| ≤ 1e-12·α/2
        return 10**12 * abs(num * hd - lim) <= lim

    return {"l": None if j_lo is None else j_lo + 1, "u": None if j_hi is None else j_hi + 1,
            "coverage": cover, "cdf": cdf, "sf": sf, "tie": tie}


MV1_N = [*range(1, 61), 75, 100, 150, 200, 500, 1000]
MV1_P = [0.01, 0.05, 0.1, 0.25, 0.5, 0.75, 0.9, 0.95, 0.99]
MV1_C = [0.5, 0.8, 0.9, 0.95, 0.99]


def _mv1_failures(qi: Callable[[np.ndarray, float, float], dict[str, Any]]
                  ) -> tuple[list[Any], list[Any], int]:
    fails: list[Any] = []
    ties: list[Any] = []
    count = 0
    for n in MV1_N:
        xs = np.arange(1.0, n + 1.0)  # x_(k) = k, so a bound equals its rank
        for p in MV1_P:
            for c in MV1_C:
                o = _oracle(n, p, c)
                r = qi(xs, p, c)
                count += 1
                key = (n, p, c)
                for side, rank_key, bound_key, tails in (
                        ("l", "lower_rank", "lower", o["cdf"]), ("u", "upper_rank", "upper", o["sf"])):
                    got, want = r[rank_key], o[side]
                    if got != want:
                        # a neighbouring rank is accepted only where the boundary tail ties α/2
                        k = None if got is None or want is None else min(got, want) - 1
                        if (k is not None and abs(got - want) == 1
                                and (o["tie"](tails[k]) or o["tie"](tails[k + 1 if side == "l" else k]))):
                            ties.append((key, side, got, want))
                            continue
                        fails.append((key, side, "rank", got, want))
                        continue
                    if (r[bound_key] is None) != (want is None) or (
                            want is not None and r[bound_key] != float(want)):
                        fails.append((key, side, "bound", r[bound_key], want))
                if o["l"] is None and o["u"] is None:
                    if r["coverage"] is not None:
                        fails.append((key, "coverage reported without an interval"))
                    continue
                if (key, "l") in [(t[0], t[1]) for t in ties] or (key, "u") in [
                        (t[0], t[1]) for t in ties]:
                    continue
                cov = r["coverage"]
                if cov is None or abs(cov - float(o["coverage"])) > 1e-12:
                    fails.append((key, "coverage", cov, float(o["coverage"])))
                elif cov < c - 1e-12:
                    fails.append((key, "coverage below confidence", cov))
    return fails, ties, count


def test_mv1_quantile_interval_ranks_and_coverage_exact() -> None:
    """MV1: ranks l (largest with P(B ≤ l−1) ≤ α/2) and u (smallest with P(B ≥ u) ≤ α/2),
    B ~ Bin(n, p), and the exact coverage 1 − P(B ≤ l−1) − P(B ≥ u), against exact rational
    arithmetic for n = 1..60, 75, 100, 150, 200, 500, 1000 × 9 levels × 5 confidences (2 970
    cases): ranks identical (a tie within 1e-12 relative of α/2 accepts either neighbour),
    coverage |Δ| ≤ 1e-12 and ≥ confidence − 1e-12, unbounded side ⇔ no rank exists."""
    fails, ties, count = _mv1_failures(M.quantile_interval)
    assert count == len(MV1_N) * len(MV1_P) * len(MV1_C)
    assert not fails, fails[:10]
    assert len(ties) <= 10, ties


def test_mv1_mutation_lower_rank_minus_one_is_detected() -> None:
    """Mutation check: a lower rank shifted by −1 must fail MV1."""

    def mutant(xs: np.ndarray, p: float, c: float) -> dict[str, Any]:
        r = dict(M.quantile_interval(xs, p, c))
        if r["lower_rank"] is not None and r["lower_rank"] > 1:
            r["lower_rank"] -= 1
            r["lower"] = float(xs[r["lower_rank"] - 1])
        return r

    fails, _, _ = _mv1_failures(mutant)
    assert len(fails) > 100


# ---------------------------------------------------------------- MV2 NIST t table


def _nist_table() -> list[tuple[int, float, float]]:
    rows = []
    path = ROOT / "validation/reference/nist_t_critical_values.csv"
    lines = [ln for ln in path.read_text(encoding="utf-8").splitlines() if not ln.startswith("#")]
    rd = csv.reader(lines)
    head = next(rd)
    probs = [float(h) for h in head[1:]]
    for rec in rd:
        nu = int(rec[0])
        for pr, val in zip(probs, rec[1:], strict=True):
            rows.append((nu, 2.0 * pr - 1.0, float(val)))
    return rows


NIST = _nist_table()


def _mv2_failures() -> list[Any]:
    fails = []
    for nu, conf, tv in NIST:
        x = np.arange(nu + 1, dtype=float)
        r = M.t_interval(x, conf)
        if not abs(r["multiplier"] - tv) <= 0.0005 + 1e-12:
            fails.append((nu, conf, r["multiplier"], tv))
    return fails


def test_mv2_t_multiplier_matches_nist_table() -> None:
    """MV2: the Student t multiplier for n = ν + 1 equals the NIST/SEMATECH e-Handbook
    §1.3.6.7.2 critical value t(1−α/2, ν), ν = 1..100, two-sided confidence 0.80, 0.90, 0.95,
    0.98, 0.99, 0.998 (600 entries), within half a printed unit (0.0005)."""
    assert len(NIST) == 600
    assert not _mv2_failures()


class _ZInsteadOfT:
    """Mutant of scipy.stats.t whose ppf ignores the degrees of freedom (normal quantile)."""

    @staticmethod
    def ppf(q: float, df: float) -> float:
        return float(stats.norm.ppf(q))


def test_mv2_mutation_z_multiplier_is_detected(monkeypatch: pytest.MonkeyPatch) -> None:
    """Mutation check: replacing the t quantile by the normal quantile must fail MV2."""
    import scipy.stats

    monkeypatch.setattr(scipy.stats, "t", _ZInsteadOfT)
    assert len(_mv2_failures()) > 300


# ---------------------------------------------------------------- MV3 SciPy cross-check


def test_mv3_mean_interval_matches_scipy_ttest() -> None:
    """MV3: t-interval bounds equal ``scipy.stats.ttest_1samp(x, 0).confidence_interval(c)``
    for 200 seeded arrays (n 2..500; normal, lognormal, uniform; c 0.8/0.9/0.95/0.99) within
    1e-12·max(1, |bound|, half-width)."""
    rng = np.random.default_rng(20261214)
    for i in range(200):
        n = int(rng.integers(2, 501))
        kind = i % 3
        x = (rng.normal(3.0, 2.0, n) if kind == 0 else rng.lognormal(0.0, 1.0, n)
             if kind == 1 else rng.uniform(-5.0, 1.0, n))
        c = [0.8, 0.9, 0.95, 0.99][i % 4]
        r = M.t_interval(x, c)
        ci = stats.ttest_1samp(x, 0.0).confidence_interval(c)
        tol = 1e-12 * max(1.0, abs(ci.low), abs(ci.high), r["half_width"])
        assert abs(r["lower"] - ci.low) <= tol and abs(r["upper"] - ci.high) <= tol, (i, n, c)


# ---------------------------------------------------------------- MV4 coverage studies


def _band(c: float, R: int) -> float:
    return Z999 * math.sqrt(c * (1.0 - c) / R)


def _mv4a_coverage() -> float:
    rng = np.random.default_rng(700001)
    R, n, hits = 20000, 4, 0
    for _ in range(R):
        r = M.t_interval(rng.normal(0.0, 1.0, n), 0.90)
        hits += r["lower"] <= 0.0 <= r["upper"]
    return hits / R


def test_mv4a_t_interval_coverage_normal() -> None:
    """MV4a: coverage of the 90 % t interval, normal data, n = 4, 20 000 seeded repetitions,
    in [0.89302, 0.90698] (0.90 ± 3.29·sqrt(0.09/20000))."""
    cov = _mv4a_coverage()
    assert 0.90 - _band(0.90, 20000) <= cov <= 0.90 + _band(0.90, 20000), cov


def test_mv4a_mutation_z_multiplier_is_detected(monkeypatch: pytest.MonkeyPatch) -> None:
    """Mutation check: a normal multiplier at n = 4 covers ≈ 0.80, outside the MV4a band."""
    import scipy.stats

    monkeypatch.setattr(scipy.stats, "t", _ZInsteadOfT)
    assert _mv4a_coverage() < 0.90 - _band(0.90, 20000)


def _quantile_coverage(sampler: Callable[[np.random.Generator, int], np.ndarray], n: int,
                       p: float, conf: float, truth: float, seed: int, R: int = 20000
                       ) -> float:
    rng = np.random.default_rng(seed)
    hits = 0
    for _ in range(R):
        r = M.quantile_interval(np.sort(sampler(rng, n)), p, conf)
        lo = -math.inf if r["lower"] is None else r["lower"]
        hi = math.inf if r["upper"] is None else r["upper"]
        hits += lo <= truth <= hi
    return hits / R


def test_mv4b_quantile_coverage_exponential_one_sided() -> None:
    """MV4b: Exp(1), n = 20, p = 0.9, conf 0.90 (no upper rank exists: one-sided), true
    quantile ln 10; observed coverage within c_exact ± 3.29·SE (R = 20 000, seed 700002)."""
    o = _oracle(20, 0.9, 0.90)
    assert o["u"] is None and o["l"] is not None
    c = float(o["coverage"])
    cov = _quantile_coverage(lambda g, n: g.exponential(1.0, n), 20, 0.9, 0.90, math.log(10.0),
                             700002)
    assert abs(cov - c) <= _band(c, 20000), (cov, c)


def test_mv4c_quantile_coverage_uniform() -> None:
    """MV4c: U(0, 1), n = 37, p = 0.25, conf 0.95, true quantile 0.25; observed coverage within
    c_exact ± 3.29·SE (R = 20 000, seed 700003)."""
    c = float(_oracle(37, 0.25, 0.95)["coverage"])
    cov = _quantile_coverage(lambda g, n: g.uniform(0.0, 1.0, n), 37, 0.25, 0.95, 0.25, 700003)
    assert abs(cov - c) <= _band(c, 20000), (cov, c)


def test_mv4d_quantile_coverage_discrete_is_conservative() -> None:
    """MV4d: Poisson(3), n = 30, p = 0.5, conf 0.95, true median 3: for discrete data the exact
    coverage is a lower bound; observed ≥ c_exact − 3.29·SE (R = 20 000, seed 700004)."""
    c = float(_oracle(30, 0.5, 0.95)["coverage"])
    cov = _quantile_coverage(lambda g, n: g.poisson(3.0, n).astype(float), 30, 0.5, 0.95, 3.0,
                             700004)
    assert cov >= c - _band(c, 20000), (cov, c)


# ---------------------------------------------------------------- designs via experiments.cases

D, M_PTS = 4, 64
MODEL = {f"p{j}": 0.5 for j in range(D)}


def _design(scheme: str, seed: int, replicates: int) -> np.ndarray:
    """(replicates, M_PTS, D) uniforms from ``experiments.cases`` with U(0, 1) parameters."""
    d = E.ExperimentDefinition.model_validate({
        "name": "verify", "mode": "random", "seed": seed, "samples": M_PTS * replicates,
        "scheme": scheme, "replicates": replicates if scheme != "iid" else 1,
        "parameters": [{"path": f"/p{j}", "distribution": {
            "kind": "uniform", "low": {"value": 0, "unit": "1"},
            "high": {"value": 1, "unit": "1"}}} for j in range(D)],
        "outputs": ["n.o"]})
    _, rows = E.cases(d, MODEL)
    return np.asarray(rows, dtype=float).reshape(replicates, M_PTS, D)


@pytest.mark.parametrize("seed", [0, 1, 2**40])
@pytest.mark.parametrize("scheme", ["lhs", "sobol"])
def test_mv5_design_structure(scheme: str, seed: int) -> None:
    """MV5: in every replicate and column ⌊m·u⌋ is a permutation of 0..m−1 (LHS: McKay,
    Beckman & Conover 1979; scrambled Sobol: one point per 1/m interval); scrambled Sobol
    columns (0, 1) form a (0, 6, 2)-net in base 2 (one point in every elementary box
    2^−k × 2^−(6−k)); replicates are distinct randomisations. m = 64, d = 4, R = 8."""
    x = _design(scheme, seed, 8)
    assert np.all((x > 0.0) & (x < 1.0))
    for r in range(8):
        for j in range(D):
            assert sorted(np.floor(M_PTS * x[r, :, j]).astype(int)) == list(range(M_PTS)), (r, j)
        if scheme == "sobol":
            for k in range(7):
                cells = {(int(a * 2**k), int(b * 2 ** (6 - k))) for a, b in x[r, :, :2]}
                assert len(cells) == M_PTS, (r, k)
    for r in range(1, 8):
        assert not np.array_equal(x[r], x[0])


def _cd(x: np.ndarray) -> float:
    return float(qmc.discrepancy(x, method="CD"))


def test_mv6_discrepancy_ordering_and_agreement_with_scipy() -> None:
    """MV6: centred L2 discrepancy (SciPy ``qmc.discrepancy``) of 200 designs per scheme
    (d = 4, m = 64): mean Sobol < LHS < i.i.d., each gap > 3.29 combined standard errors; and
    the AeroForge LHS / scrambled-Sobol designs have the same mean discrepancy as designs drawn
    directly from SciPy ``qmc.LatinHypercube`` / ``qmc.Sobol(scramble=True)`` (within 3.29
    combined SE)."""
    R = 200
    af = {"iid": np.concatenate([_design("iid", s, 1) for s in range(R)]),
          "lhs": np.concatenate([_design("lhs", s, 100) for s in (11, 12)]),
          "sobol": np.concatenate([_design("sobol", s, 100) for s in (21, 22)])}
    cd = {k: np.array([_cd(v[i]) for i in range(R)]) for k, v in af.items()}
    mean = {k: float(v.mean()) for k, v in cd.items()}
    se = {k: float(v.std(ddof=1) / math.sqrt(R)) for k, v in cd.items()}

    def gap(a: str, b: str) -> float:
        return (mean[b] - mean[a]) / math.hypot(se[a], se[b])

    assert gap("sobol", "lhs") > Z999 and gap("lhs", "iid") > Z999, (mean, se)
    direct = {
        "lhs": np.array([_cd(qmc.LatinHypercube(D, rng=np.random.default_rng(900000 + i))
                             .random(M_PTS)) for i in range(R)]),
        "sobol": np.array([_cd(qmc.Sobol(D, scramble=True, rng=np.random.default_rng(910000 + i))
                               .random(M_PTS)) for i in range(R)]),
    }
    for k, v in direct.items():
        se_d = float(v.std(ddof=1) / math.sqrt(R))
        assert abs(float(v.mean()) - mean[k]) <= Z999 * math.hypot(se[k], se_d), (k, mean[k],
                                                                                   v.mean())


@pytest.mark.parametrize("scheme", ["lhs", "sobol"])
def test_mv7_unbiased_and_variance_reduced(scheme: str) -> None:
    """MV7: f = Σ x_i², x ~ U(0, 1)^4 (E f = 4/3, Var f = 16/45), 400 replicates of m = 64:
    mean of replicate means within 3.29·sd/√400 of 4/3; variance of the replicate means at most
    (16/45)/64/10 (≥ 10× below i.i.d.); ``replicate_summary`` mean equals the mean of the
    replicate means to 1e-15 relative."""
    x = np.concatenate([_design(scheme, s, 100) for s in (31, 32, 33, 34)])
    f = (x**2).sum(axis=2)
    mr = np.array([math.fsum(row) / M_PTS for row in f])
    grand = math.fsum(mr) / mr.size
    sd = float(np.std(mr, ddof=1))
    assert abs(grand - 4.0 / 3.0) <= Z999 * sd / math.sqrt(mr.size), (grand, sd)
    assert sd**2 <= (16.0 / 45.0) / M_PTS / 10.0, sd**2
    vals = [float(v) for v in f.ravel()]
    rep = [i // M_PTS for i in range(len(vals))]
    s = M.replicate_summary(vals, rep, mr.size, scheme)
    assert abs(s["mean"] - grand) <= 1e-15 * grand
    assert s["mean_interval"]["dof"] == mr.size - 1


# ---------------------------------------------------------------- MV8 inverse CDFs


def test_mv8_inverse_cdf_closed_forms() -> None:
    """MV8: normal inverse CDF equals ``scipy.stats.norm.ppf`` (relative 1e-12; absolute where
    |x| < 1); triangular inverse CDF equals the closed form F⁻¹(u) = a + sqrt(u(b−a)(c−a)) for
    u < (c−a)/(b−a), else b − sqrt((1−u)(b−a)(b−c)), within 1e-12·(b−a); 10 000 u in (0, 1)."""
    rng = np.random.default_rng(80008)
    u = rng.uniform(0.0, 1.0, 10000)
    u = u[(u > 0.0) & (u < 1.0)]
    nd = NormalDist.model_validate({"kind": "normal", "mean": {"value": 2.5, "unit": "m"},
                                    "std": {"value": 0.75, "unit": "m"}})
    got = E._inverse_cdf(nd, 0.0, u)
    want = stats.norm.ppf(u, loc=2.5, scale=0.75)
    assert np.all(np.abs(got - want) <= 1e-12 * np.maximum(1.0, np.abs(want)))
    nd0 = NormalDist.model_validate({"kind": "normal", "std": {"value": 3.0, "unit": "m"}})
    got0 = E._inverse_cdf(nd0, -7.0, u)  # mean None → nominal
    want0 = stats.norm.ppf(u, loc=-7.0, scale=3.0)
    assert np.all(np.abs(got0 - want0) <= 1e-12 * np.maximum(1.0, np.abs(want0)))
    for a, c, b in ((1.0, 2.0, 5.0), (-3.0, -3.0, 1.0), (0.0, 4.0, 4.0), (10.0, 10.5, 30.0)):
        td = TriangularDist.model_validate({"kind": "triangular",
                                            "low": {"value": a, "unit": "1"},
                                            "mode": {"value": c, "unit": "1"},
                                            "high": {"value": b, "unit": "1"}})
        got = E._inverse_cdf(td, 0.0, u)
        fc = (c - a) / (b - a)
        want = np.where(u < fc, a + np.sqrt(u * (b - a) * (c - a)),
                        b - np.sqrt((1.0 - u) * (b - a) * (b - c)))
        assert np.all(np.abs(got - want) <= 1e-12 * (b - a)), (a, c, b)
