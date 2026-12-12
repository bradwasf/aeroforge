"""Monte Carlo statistics for random-mode experiments (status: implemented; see
``docs/modules/mc-optimisation.md`` and ``validation/reports/mc-optimisation.md``).

Every function here is pure: it takes the per-case output values in **case-index order** and
returns JSON-compatible dicts. The result therefore depends only on the stored values, never
on how many workers produced them or in which order they finished: the same seed gives
bit-identical statistics.

Formulas (derivations in the module doc; references in ``SOURCES.md``):

* **Mean and spread**: ``x̄ = (1/n) Σ x_i`` and the sample standard deviation
  ``s = sqrt(Σ (x_i − x̄)² / (n − 1))`` (two-pass, NumPy).
* **Confidence interval of the mean (Student t)**: ``x̄ ± t_{1−α/2, n−1} · s / √n``.
  Exact when the output is normally distributed and the samples are i.i.d.; otherwise an
  approximation that relies on the central limit theorem. Labelled ``student_t``.
* **Quantiles**: the sample quantile of Hyndman & Fan (1996) definition 7 (NumPy
  ``method="linear"``), with a **distribution-free** interval ``[x_(l), x_(u)]`` from order
  statistics: for i.i.d. samples of a continuous output, the number ``B`` of samples below
  the population quantile ``ξ_p`` is Binomial(n, p), so
  ``P(x_(l) ≤ ξ_p ≤ x_(u)) = P(l ≤ B ≤ u − 1)``. The ranks are the narrowest equal-tailed
  choice with ``P(B ≤ l − 1) ≤ α/2`` and ``P(B ≥ u) ≤ α/2``, so the exact coverage
  (reported) is at least the nominal level. For a discrete output the coverage is still at
  least the stated value. When ``n`` is too small for one rank, that side is unbounded (a
  one-sided interval, coverage still at least nominal); with neither rank the bounds are
  ``None``, with the reason.
* **Randomised replicates** (Latin hypercube or scrambled Sobol): the estimate is the mean of
  ``R`` independent replicate means; its interval is the Student t interval with ``R − 1``
  degrees of freedom over those replicate means (they are i.i.d. because the replicates are
  independently randomised). Quantile intervals are **not** reported for these schemes: the
  order-statistic argument needs i.i.d. samples, and points within a replicate are not
  independent.

Failed cases (invalid model, node failure, missing or non-finite output) are counted and
reported, never dropped silently. The statistics are computed over the successful cases and
are then conditional on success. The result says so whenever any case failed. For the
replicate schemes the warning also names the replicates with failures
(``replicates_with_failures``) and the two effects: such a replicate's mean comes from its
successful points only, which breaks the design's stratification (LHS) or balance (Sobol),
and the replicate means are still weighted equally.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any

import numpy as np

__all__ = [
    "DEFAULT_CONFIDENCE",
    "DEFAULT_QUANTILES",
    "convergence_history",
    "quantile_interval",
    "replicate_summary",
    "summarize",
    "t_interval",
]

DEFAULT_CONFIDENCE = 0.95
DEFAULT_QUANTILES = (0.05, 0.5, 0.95)
#: at most this many points in a convergence history (geometric spacing, plus the last)
HISTORY_POINTS = 40

T_METHOD = (
    "Student t interval x̄ ± t(1−α/2, n−1)·s/√n; assumes i.i.d. samples; exact for a "
    "normally distributed output, approximate (central limit theorem) otherwise"
)
T_REPLICATE_METHOD = (
    "Student t interval over R independent randomised replicate means, "
    "m̄ ± t(1−α/2, R−1)·s_R/√R; exact for normally distributed replicate means, approximate "
    "(central limit theorem) otherwise"
)
Q_METHOD = (
    "distribution-free order-statistic interval [x_(l), x_(u)]: coverage "
    "P(l ≤ B ≤ u−1), B ~ Binomial(n, p); assumes i.i.d. samples; exact coverage for a "
    "continuous output, at least that for a discrete one"
)
T_SOURCE = "NIST/SEMATECH e-Handbook of Statistical Methods, §1.3.5.2 (SOURCES.md [NIST-EHB-1352])"
Q_SOURCE = (
    "W. J. Conover, Practical Nonparametric Statistics, 3rd ed., Wiley, 1999; H. A. David and "
    "H. N. Nagaraja, Order Statistics, Wiley, ch. 7 (as cited by scipy.stats.quantile_test, "
    "whose ranks this matches; SOURCES.md [SCIPY-QUANTILE-TEST])"
)
Q_ESTIMATOR = "sample quantile, Hyndman & Fan (1996) definition 7 (linear interpolation)"


def _check_confidence(confidence: float) -> float:
    c = float(confidence)
    if not (0.0 < c < 1.0):
        raise ValueError(f"confidence must be in (0, 1), got {confidence!r}")
    return c


def t_interval(x: np.ndarray, confidence: float, *, method: str = T_METHOD) -> dict[str, Any]:
    """Student t confidence interval of the mean of ``x`` (1-D, finite).

    Returns ``{"method", "source", "confidence", "lower", "upper", "half_width", "multiplier",
    "dof", "reason"}``; the bounds are ``None`` (with ``reason``) when ``n < 2``. With
    ``s = 0`` the interval has zero width (all samples equal).
    """
    from scipy import stats

    c = _check_confidence(confidence)
    n = int(x.size)
    out: dict[str, Any] = {"method": method, "source": T_SOURCE, "confidence": c,
                           "lower": None, "upper": None,
                           "half_width": None, "multiplier": None, "dof": n - 1 if n else None,
                           "reason": ""}
    if n < 2:
        out["reason"] = "needs at least 2 samples"
        return out
    mean = float(np.mean(x))
    s = float(np.std(x, ddof=1))
    # upper α/2 point: ppf(1 − α/2) with α = 1 − c
    t = float(stats.t.ppf(1.0 - (1.0 - c) / 2.0, n - 1))
    hw = t * s / math.sqrt(n)
    out.update({"lower": mean - hw, "upper": mean + hw, "half_width": hw, "multiplier": t})
    return out


def quantile_interval(xs_sorted: np.ndarray, p: float, confidence: float) -> dict[str, Any]:
    """Distribution-free confidence interval for the ``p`` quantile from sorted samples.

    ``l`` (1-based) is the largest rank with ``P(B ≤ l−1) ≤ α/2`` and ``u`` the smallest
    with ``P(B ≥ u) ≤ α/2``, ``B ~ Binomial(n, p)``. The interval is ``[x_(l), x_(u)]`` and
    its exact coverage ``1 − P(B ≤ l−1) − P(B ≥ u)`` is reported. When ``n`` is too small for
    one of the ranks, that side is unbounded (``None``, named in ``unbounded``) and its tail
    term is 0; both are ``None`` only when neither rank exists.
    """
    from scipy import stats

    c = _check_confidence(confidence)
    if not (0.0 < p < 1.0):
        raise ValueError(f"quantile level must be in (0, 1), got {p!r}")
    n = int(xs_sorted.size)
    half = (1.0 - c) / 2.0
    out: dict[str, Any] = {"method": Q_METHOD, "source": Q_SOURCE, "confidence": c,
                           "lower": None, "upper": None,
                           "lower_rank": None, "upper_rank": None, "coverage": None, "reason": ""}
    if n < 1:
        out["reason"] = "no samples"
        return out
    k = np.arange(n)  # k = rank − 1 for ranks 1..n
    lower_tail = stats.binom.cdf(k, n, p)  # P(B ≤ k)
    upper_tail = stats.binom.sf(k, n, p)   # P(B > k) = P(B ≥ k + 1)
    lo = np.nonzero(lower_tail <= half)[0]
    hi = np.nonzero(upper_tail <= half)[0]
    if lo.size == 0 and hi.size == 0:
        out["reason"] = (f"n = {n} is too small for a {c:g} distribution-free interval of the "
                         f"{p:g} quantile (no rank qualifies on either side)")
        return out
    # a side whose rank does not exist is unbounded (its tail probability is then 0): the
    # interval is one-sided and its coverage still at least the nominal level
    j_lo = int(lo[-1]) if lo.size else None   # l − 1
    j_hi = int(hi[0]) if hi.size else None    # u − 1
    cover = 1.0 - (float(lower_tail[j_lo]) if j_lo is not None else 0.0) \
        - (float(upper_tail[j_hi]) if j_hi is not None else 0.0)
    out.update({
        "lower": None if j_lo is None else float(xs_sorted[j_lo]),
        "upper": None if j_hi is None else float(xs_sorted[j_hi]),
        "lower_rank": None if j_lo is None else j_lo + 1,
        "upper_rank": None if j_hi is None else j_hi + 1,
        "coverage": cover,
    })
    if j_lo is None or j_hi is None:
        side = "lower" if j_lo is None else "upper"
        out["unbounded"] = side
        inf = "-inf" if side == "lower" else "+inf"
        out["reason"] = (f"n = {n} is too small for a finite {side} bound at this level: the "
                         f"interval is one-sided ({side} bound {inf})")
    return out


def _history_sizes(n: int, start: int) -> list[int]:
    if n < start:
        return []
    sizes = {int(np.rint(v)) for v in np.geomspace(start, n, num=min(HISTORY_POINTS, n - start + 1))}
    sizes.update({start, n})
    return sorted(s for s in sizes if start <= s <= n)


def convergence_history(x: np.ndarray, confidence: float, *, replicates: bool = False
                        ) -> list[dict[str, Any]]:
    """Running mean and t-interval half-width against the number of samples (or of
    replicates), at up to :data:`HISTORY_POINTS` geometrically spaced sizes and the last.

    Each entry is computed from the first ``n`` values in case order, from scratch (no
    running sums), so it equals :func:`t_interval` on that prefix exactly.
    """
    key = "replicates" if replicates else "samples"
    method = T_REPLICATE_METHOD if replicates else T_METHOD
    out = []
    for n in _history_sizes(int(x.size), 2):
        pre = x[:n]
        ci = t_interval(pre, confidence, method=method)
        out.append({key: n, "mean": float(np.mean(pre)), "half_width": ci["half_width"]})
    return out


def _split(values: Sequence[float | None], reasons: Sequence[str | None] | None
           ) -> tuple[np.ndarray, dict[str, int]]:
    """Finite values (case order) and failure counts by reason."""
    if reasons is not None and len(reasons) != len(values):
        raise ValueError("values and reasons differ in length")
    ok: list[float] = []
    fails: dict[str, int] = {}
    for i, v in enumerate(values):
        if v is not None and math.isfinite(v):
            ok.append(float(v))
            continue
        why = "non_finite" if v is not None else (
            (reasons[i] if reasons is not None else None) or "no_value")
        fails[why] = fails.get(why, 0) + 1
    return np.asarray(ok, dtype=np.float64), fails


def _base(x: np.ndarray, n_total: int, failures: dict[str, int], quantiles: Sequence[float]
          ) -> dict[str, Any]:
    n_failed = sum(failures.values())
    out: dict[str, Any] = {
        "n_total": n_total, "n_ok": int(x.size), "n_failed": n_failed,
        "failures": dict(sorted(failures.items())),
        "conditional_on_success": n_failed > 0,
        "mean": None, "std": None, "min": None, "max": None,
    }
    if n_failed:
        out["warning"] = (f"{n_failed} of {n_total} cases failed and are excluded: the statistics "
                          "are conditional on success and may be biased if failures depend on "
                          "the sampled inputs")
    if x.size:
        out.update({"mean": float(np.mean(x)), "min": float(np.min(x)), "max": float(np.max(x))})
        out["std"] = float(np.std(x, ddof=1)) if x.size >= 2 else None
        qs = np.quantile(x, list(quantiles), method="linear") if quantiles else []
        out["quantile_estimator"] = Q_ESTIMATOR
        out["quantiles"] = [{"p": float(p), "value": float(v)} for p, v in zip(quantiles, qs,
                                                                               strict=True)]
    else:
        out["quantiles"] = [{"p": float(p), "value": None} for p in quantiles]
    return out


def summarize(values: Sequence[float | None], reasons: Sequence[str | None] | None = None, *,
              confidence: float = DEFAULT_CONFIDENCE,
              quantiles: Sequence[float] = DEFAULT_QUANTILES) -> dict[str, Any]:
    """Statistics of i.i.d. Monte Carlo samples of one output.

    ``values`` holds one entry per case in case order: the output value, or ``None`` for a
    case without one (``reasons[i]`` names why, e.g. ``"invalid"``; default ``no_value``).
    Non-finite values are counted as ``non_finite``. Every case is counted in ``n_total``.
    """
    c = _check_confidence(confidence)
    x, fails = _split(values, reasons)
    out = _base(x, len(values), fails, quantiles)
    out["sampling"] = "iid"
    out["mean_interval"] = t_interval(x, c)
    xs = np.sort(x)
    for q in out["quantiles"]:
        q["interval"] = quantile_interval(xs, q["p"], c)
    out["history"] = convergence_history(x, c)
    return out


def replicate_summary(values: Sequence[float | None], replicate_of: Sequence[int],
                      n_replicates: int, scheme: str,
                      reasons: Sequence[str | None] | None = None, *,
                      confidence: float = DEFAULT_CONFIDENCE,
                      quantiles: Sequence[float] = DEFAULT_QUANTILES) -> dict[str, Any]:
    """Statistics of ``R`` independent randomised replicates (``lhs`` or ``sobol``).

    ``replicate_of[i]`` is the replicate index of case ``i`` (cases in case order). The mean
    interval is over the replicate means; quantiles get point estimates only.
    """
    c = _check_confidence(confidence)
    if len(values) != len(replicate_of):
        raise ValueError("values and replicate_of differ in length")
    x_all, fails = _split(values, reasons)
    out = _base(x_all, len(values), fails, quantiles)
    out["sampling"] = scheme
    out["replicates"] = n_replicates
    means: list[float] = []
    empty: list[int] = []
    partial: list[int] = []
    for r in range(n_replicates):
        xr, fr = _split([v for v, rr in zip(values, replicate_of, strict=True) if rr == r], None)
        if xr.size:
            means.append(float(np.mean(xr)))
            if fr:
                partial.append(r)
        else:
            empty.append(r)
    m = np.asarray(means, dtype=np.float64)
    out["replicate_means"] = means
    if empty:
        out["replicates_without_value"] = empty
    if partial:
        out["replicates_with_failures"] = partial
    if partial or empty:
        design = ("Latin hypercube stratification (one point per stratum of every input)"
                  if scheme == "lhs" else "scrambled Sobol point set's balance")
        parts = []
        if partial:
            parts.append(
                f"In {len(partial)} of {n_replicates} replicates {partial} some points failed: "
                "each such replicate's mean is taken over its successful points only, which "
                f"breaks the {design} the {scheme} estimate relies on")
        if empty:
            parts.append(f"replicates {empty} have no successful point and are left out")
        parts.append(
            "the replicate means are still weighted equally (1/R each) whatever the number of "
            "points behind them, so the mean and its interval are no longer those of a "
            f"randomised {scheme} design")
        lead = out.get("warning") or "some cases failed"
        text = "; ".join(parts)
        out["warning"] = f"{lead}. {text[0].upper()}{text[1:]}"
    out["mean"] = float(np.mean(m)) if m.size else None
    out["mean_interval"] = t_interval(m, c, method=T_REPLICATE_METHOD)
    if m.size < 2:
        out["mean_interval"]["reason"] = (
            "needs at least 2 replicates with values: a single randomised design has no "
            "valid error estimate, so no interval is reported")
    for q in out["quantiles"]:
        q["interval"] = {
            "method": None, "confidence": c, "lower": None, "upper": None,
            "reason": (f"no interval: the order-statistic interval assumes i.i.d. samples, "
                       f"and {scheme} points are not independent"),
        }
    out["history"] = convergence_history(m, c, replicates=True)
    return out
