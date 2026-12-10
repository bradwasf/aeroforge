# ruff: noqa: RUF002  (mathematical notation in docstrings is intentional)
"""Filter-consistency statistics, seeded Monte Carlo and tuning helpers.

NEES / NIS
----------
For a consistent filter with Gaussian errors, the normalised estimation-error squared
``ε = eᵀ P⁻¹ e`` (``e`` of dimension ``n``) is χ²(n). Over ``N`` independent runs the
average ``ε̄ = (1/N) Σ εⱼ`` satisfies ``N ε̄ ~ χ²(N n)``, so a two-sided ``1 − a`` acceptance
interval for ``ε̄`` is ``[χ²_{a/2}(N n), χ²_{1−a/2}(N n)] / N``. The same holds for the
normalised innovation squared (NIS) with the measurement dimension ``m``.

Testing several epochs of the same Monte Carlo ensemble with per-epoch level ``a/K`` keeps the
family-wise false-alarm probability ≤ ``a`` regardless of correlation between epochs
(Bonferroni inequality), which is the rule used by the validation tests.

Seeds
-----
Run ``j`` of a Monte Carlo study with master seed ``s`` uses
``numpy.random.Generator(PCG64(SeedSequence(s, spawn_key=(j,))))``, so each run's stream
depends only on ``(s, j)`` and not on execution order (``docs/conventions.md`` §Randomness).
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

import numpy as np
from numpy.typing import ArrayLike
from scipy import stats

from aeroforge.estimation._linalg import FloatArray, mahalanobis_sq


def run_rng(seed: int, run_index: int) -> np.random.Generator:
    """Independent generator for Monte Carlo run ``run_index`` of master ``seed``."""
    if seed < 0 or run_index < 0:
        raise ValueError("seed and run_index must be non-negative")
    return np.random.Generator(
        np.random.PCG64(np.random.SeedSequence(seed, spawn_key=(run_index,)))
    )


def monte_carlo[T](run: Callable[[np.random.Generator, int], T], n_runs: int, seed: int) -> list[T]:
    """Call ``run(rng, j)`` for ``j = 0..n_runs-1`` with per-run seeded generators."""
    if n_runs < 1:
        raise ValueError("n_runs must be >= 1")
    return [run(run_rng(seed, j), j) for j in range(n_runs)]


def nees(error: ArrayLike, cov: ArrayLike) -> float:
    """Normalised estimation-error squared ``eᵀ P⁻¹ e`` (dimensionless)."""
    e = np.asarray(error, dtype=np.float64).reshape(-1)
    return mahalanobis_sq(e, np.asarray(cov, dtype=np.float64), "P (NEES)")


def nis(innovation: ArrayLike, s: ArrayLike) -> float:
    """Normalised innovation squared ``yᵀ S⁻¹ y`` (dimensionless)."""
    y = np.asarray(innovation, dtype=np.float64).reshape(-1)
    return mahalanobis_sq(y, np.asarray(s, dtype=np.float64), "S (NIS)")


def chi2_interval(dof: int, n_runs: int = 1, confidence: float = 0.95) -> tuple[float, float]:
    """Two-sided acceptance interval for the run-average of a χ²(dof) statistic.

    Returns ``(lo, hi)`` such that ``P(lo ≤ ε̄ ≤ hi) = confidence`` when ``N ε̄ ~ χ²(N·dof)``.
    """
    if not (0.0 < confidence < 1.0):
        raise ValueError("confidence must be in (0, 1)")
    a = 1.0 - confidence
    k = dof * n_runs
    return (
        float(stats.chi2.ppf(a / 2.0, k) / n_runs),
        float(stats.chi2.ppf(1.0 - a / 2.0, k) / n_runs),
    )


@dataclass(frozen=True)
class ConsistencyResult:
    """Run-averaged statistic per epoch with its acceptance interval.

    Attributes
    ----------
    average : (K,) ndarray
        Run-average of the statistic at each epoch (ANEES or ANIS).
    lo, hi : float
        Two-sided acceptance bounds at the requested confidence.
    dof : int
        Degrees of freedom of one sample.
    n_runs : int
        Number of Monte Carlo runs.
    fraction_inside : float
        Fraction of epochs with ``lo ≤ average ≤ hi``.
    """

    average: FloatArray
    lo: float
    hi: float
    dof: int
    n_runs: int
    fraction_inside: float


def average_consistency(
    samples: ArrayLike, dof: int, confidence: float = 0.95
) -> ConsistencyResult:
    """Average a ``(n_runs, n_epochs)`` array of NEES or NIS values over runs."""
    s = np.asarray(samples, dtype=np.float64)
    if s.ndim != 2:
        raise ValueError("samples must have shape (n_runs, n_epochs)")
    n_runs = s.shape[0]
    avg = s.mean(axis=0)
    lo, hi = chi2_interval(dof, n_runs, confidence)
    inside = float(np.mean((avg >= lo) & (avg <= hi)))
    return ConsistencyResult(avg, lo, hi, dof, n_runs, inside)


def bonferroni_check(
    samples: ArrayLike, dof: int, epochs: Sequence[int], family_confidence: float = 0.95
) -> tuple[bool, FloatArray, tuple[float, float]]:
    """Test the run-averaged statistic at ``K`` epochs with family-wise level ``1 − conf``.

    Each epoch uses the two-sided interval at confidence ``1 − (1 − conf)/K``.
    Returns ``(passed, averages_at_epochs, (lo, hi))``.
    """
    s = np.asarray(samples, dtype=np.float64)
    k = len(epochs)
    per = 1.0 - (1.0 - family_confidence) / k
    lo, hi = chi2_interval(dof, s.shape[0], per)
    avg = s[:, list(epochs)].mean(axis=0)
    return bool(np.all((avg >= lo) & (avg <= hi))), avg, (lo, hi)


def sample_variance_bounds(n_samples: int, confidence: float = 0.99) -> tuple[float, float]:
    """Bounds on ``s²/σ²`` for the unbiased sample variance of ``n`` Gaussian samples.

    ``(n − 1) s²/σ² ~ χ²(n − 1)``; returns the two-sided interval of ``s²/σ²``.
    """
    lo, hi = chi2_interval(n_samples - 1, 1, confidence)
    return lo / (n_samples - 1), hi / (n_samples - 1)


def covariance_scale_from_nis(nis_values: ArrayLike, dof: int) -> float:
    """Tuning helper: ``mean(NIS)/m``.

    A value ≫ 1 indicates the filter's innovation covariance is too small (``Q`` or ``R`` too
    small, or an unmodelled error); ≪ 1 indicates it is too large. For a filter whose innovation
    covariance is dominated by ``R`` this ratio is a first estimate of the factor to scale ``R`` by.
    It is a diagnostic only — it does not separate ``Q`` from ``R``.
    """
    v = np.asarray(nis_values, dtype=np.float64).reshape(-1)
    return float(v.mean() / dof)


def allan_deviation(
    y: ArrayLike, dt: float, cluster_sizes: ArrayLike
) -> tuple[FloatArray, FloatArray, FloatArray]:
    """Non-overlapping Allan deviation of a rate signal sampled at ``dt`` (s).

    ``AVAR(τ) = 1/(2(M−1)) Σ (ȳ_{k+1} − ȳ_k)²`` with ``ȳ_k`` the mean of the k-th of ``M``
    consecutive clusters of ``m`` samples, ``τ = m dt`` (Woodman 2007, eq. 19).

    Returns ``(tau, adev, n_clusters)``; ``adev`` is in the units of ``y``.
    For white rate noise with density ``N`` (e.g. ARW in rad/√s), ``ADEV(τ) = N/√τ``.
    """
    y = np.asarray(y, dtype=np.float64).reshape(-1)
    ms = np.asarray(cluster_sizes, dtype=int).reshape(-1)
    tau = np.empty(ms.size)
    adev = np.empty(ms.size)
    count = np.empty(ms.size)
    for i, m in enumerate(ms):
        n_cl = y.size // m
        if n_cl < 3:
            raise ValueError(f"cluster size {m} leaves fewer than 3 clusters")
        means = y[: n_cl * m].reshape(n_cl, m).mean(axis=1)
        d = np.diff(means)
        tau[i] = m * dt
        adev[i] = np.sqrt(0.5 * np.mean(d * d))
        count[i] = n_cl
    return tau, adev, count


def avar_white_relative_std(n_clusters: int) -> float:
    """Relative standard deviation of the non-overlapping AVAR estimate for white noise.

    With ``M`` i.i.d. Gaussian cluster means of variance ``σ²``, the ``M − 1`` differences have
    variance ``2σ²`` and lag-1 covariance ``−σ²``; using ``Cov(a², b²) = 2 Cov(a, b)²`` for
    jointly Gaussian zero-mean variables,
    ``Var(AVAR̂)/AVAR² = (2(M − 1) + (M − 2)) / (M − 1)²`` (derivation in the module doc).
    """
    m = n_clusters
    return float(np.sqrt((2.0 * (m - 1) + (m - 2)) / (m - 1) ** 2))


def white_noise_density_from_allan(tau: ArrayLike, adev: ArrayLike) -> float:
    """Tuning helper: least-squares fit of ``ADEV = N/√τ`` (slope −½ in log-log), returns ``N``.

    Pass only the τ range dominated by white noise. For a gyro, ``N`` is the angle random walk in
    rad/√s (equivalently the value of the slope −½ line at τ = 1 s, Woodman 2007 §5.1).
    """
    t = np.log(np.asarray(tau, dtype=np.float64))
    a = np.log(np.asarray(adev, dtype=np.float64))
    return float(np.exp(np.mean(a + 0.5 * t)))
