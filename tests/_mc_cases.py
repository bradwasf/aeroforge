"""Pre-registered Monte Carlo validation cases M1–M5
(validation/reports/mc-optimisation-preregistration.md). Each function returns the measured
values; the tests in test_mc_statistics.py assert the pre-registered tolerances, and
validation/reports/mc-optimisation.md quotes the same numbers.

The samples come from the production sampling code (``experiments.cases``) on a synthetic
model document with numeric leaves ``/a`` and ``/b``, so the draws are exactly what an
experiment would apply to model fields; the outputs are closed-form functions of them.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np
from scipy import stats

from aeroforge.service import mc_stats
from aeroforge.service.experiments import ExperimentDefinition, cases

BAND_Z = 3.29  # two-sided 99.9 % normal approximation to the binomial


def band(c: float, r: int) -> tuple[float, float]:
    h = BAND_Z * math.sqrt(c * (1 - c) / r)
    return c - h, c + h


def draws(seed: int, n: int, dists: list[dict[str, Any]], scheme: str = "iid",
          replicates: int = 1) -> np.ndarray:
    """``n × len(dists)`` samples through ``experiments.cases`` (paths /a, /b, ...)."""
    names = "abcdefgh"[: len(dists)]
    d = ExperimentDefinition.model_validate({
        "name": "validation", "mode": "random", "seed": seed, "samples": n,
        "scheme": scheme, "replicates": replicates, "outputs": ["v.y"],
        "parameters": [{"path": f"/{k}", "distribution": dist}
                       for k, dist in zip(names, dists, strict=True)]})
    _, rows = cases(d, dict.fromkeys(names, 0.0))
    return np.asarray(rows, dtype=np.float64)


# --- M1: Student t coverage on a linear function of independent normals ------------------
M1_R, M1_N = 2000, 50
M1_MU, M1_VAR = 2.0, 4.0 + 0.25  # Y = 3 + 2 X1 − X2: 3 + 0 − 1 = 2; 4·1 + 1·0.25


def m1() -> dict[str, Any]:
    dists = [{"kind": "normal", "mean": 0, "std": 1}, {"kind": "normal", "mean": 1, "std": 0.5}]
    hits = 0
    s2 = []
    for r in range(M1_R):
        x = draws(10_000 + r, M1_N, dists)
        y = 3 + 2 * x[:, 0] - x[:, 1]
        st = mc_stats.summarize(list(y), confidence=0.95, quantiles=())
        ci = st["mean_interval"]
        hits += ci["lower"] <= M1_MU <= ci["upper"]
        s2.append(st["std"] ** 2)
    se = M1_VAR * math.sqrt(2 / (M1_N - 1)) / math.sqrt(M1_R)
    return {"coverage": hits / M1_R, "band": band(0.95, M1_R),
            "mean_s2": float(np.mean(s2)), "var": M1_VAR, "s2_se": se,
            "s2_z": (float(np.mean(s2)) - M1_VAR) / se}


# --- M2: order-statistic quantile coverage, lognormal output -----------------------------
M2_R, M2_N = 2000, 100
M2_P = (0.05, 0.5, 0.95)


def m2() -> dict[str, Any]:
    dists = [{"kind": "normal", "mean": 0, "std": 1}]
    hits = dict.fromkeys(M2_P, 0)
    exact: dict[float, float] = {}
    for r in range(M2_R):
        z = draws(20_000 + r, M2_N, dists)[:, 0]
        y = np.exp(0.3 + 0.5 * z)
        st = mc_stats.summarize(list(y), confidence=0.95, quantiles=M2_P)
        for q in st["quantiles"]:
            iv = q["interval"]
            true = math.exp(0.3 + 0.5 * stats.norm.ppf(q["p"]))
            hits[q["p"]] += iv["lower"] <= true <= iv["upper"]
            exact[q["p"]] = iv["coverage"]
    return {str(p): {"coverage": hits[p] / M2_R, "exact": exact[p], "band": band(exact[p], M2_R)}
            for p in M2_P}


# --- M4: NIST e-Handbook 1.3.5.2 worked example -------------------------------------------
NIST = {"n": 195, "mean": 9.261460, "sd": 0.022789, "lower": 9.258242, "upper": 9.264679}
NIST_TOL = 1.1e-6


def nist_interval(multiplier: float | None = None) -> tuple[float, float]:
    """The example's interval from its printed summary values, with the production
    multiplier (or a substitute, for the mutation check)."""
    t = multiplier if multiplier is not None else float(
        stats.t.ppf(1 - 0.05 / 2, NIST["n"] - 1))
    hw = t * NIST["sd"] / math.sqrt(NIST["n"])
    return NIST["mean"] - hw, NIST["mean"] + hw


def production_multiplier(n: int, confidence: float = 0.95) -> float:
    x = np.linspace(-1.0, 1.0, n)  # any data: the multiplier depends on n and the level only
    return mc_stats.t_interval(x, confidence)["multiplier"]


# --- M5: randomised-QMC replicate interval coverage ---------------------------------------
M5_SEEDS, M5_REP, M5_M = 400, 10, 64
M5_MU = math.exp(0.125)  # E[exp(Z/2)] = exp(1/8); E[Z2] = 0


def m5(scheme: str) -> dict[str, Any]:
    dists = [{"kind": "normal", "mean": 0, "std": 1}, {"kind": "normal", "mean": 0, "std": 1}]
    hits = 0
    hw = []
    for s in range(M5_SEEDS):
        z = draws(30_000 + s, M5_REP * M5_M, dists, scheme=scheme, replicates=M5_REP)
        y = np.exp(0.5 * z[:, 0]) + z[:, 1]
        rep = [i // M5_M for i in range(y.size)]
        st = mc_stats.replicate_summary(list(y), rep, M5_REP, scheme, confidence=0.95,
                                        quantiles=())
        ci = st["mean_interval"]
        hits += ci["lower"] <= M5_MU <= ci["upper"]
        hw.append(ci["half_width"])
    return {"coverage": hits / M5_SEEDS, "band": band(0.95, M5_SEEDS),
            "median_half_width": float(np.median(hw))}
