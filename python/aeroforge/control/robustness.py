"""Parametric-uncertainty Monte Carlo for a fixed controller.

A user function maps a parameter dictionary to a :class:`~aeroforge.control.lti.LinearModel`
(e.g. stability derivatives scaled by uncertain factors). For every sample the fixed
``aeroforge.controller/1`` controller is closed around the sampled plant and the closed-loop
poles and input-loop margins are recorded. Sampling uses NumPy's ``default_rng(seed)``
(PCG64); parameters are drawn in sorted-name order so results depend only on the seed.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from aeroforge.control.analysis import analyse
from aeroforge.control.lti import LinearModel


@dataclass(frozen=True)
class Normal:
    """Gaussian ``N(mean, std^2)``."""

    mean: float
    std: float

    def sample(self, rng: np.random.Generator, n: int) -> np.ndarray:
        return rng.normal(self.mean, self.std, n)


@dataclass(frozen=True)
class Uniform:
    """Uniform on ``[low, high)``."""

    low: float
    high: float

    def sample(self, rng: np.random.Generator, n: int) -> np.ndarray:
        return rng.uniform(self.low, self.high, n)


@dataclass
class UncertaintyResult:
    """Per-sample closed-loop metrics.

    Attributes
    ----------
    params : dict
        Parameter name -> samples (length ``n``).
    stable : numpy.ndarray
        Boolean per sample.
    max_abs_pole_z : numpy.ndarray
        Spectral radius of the discrete closed loop.
    min_damping : numpy.ndarray
        Smallest damping ratio of the continuous-equivalent closed-loop poles.
    margins : dict
        ``actuator -> {"gm_db", "pm_deg", "delay_margin_s", "disk_alpha"}`` arrays; the
        gain margin is ``|GM|`` in dB (distance from 0 dB in either direction) and the phase
        margin ``|PM|`` in deg, so smaller is always worse.
    flags : list of dict
        Every accuracy/conditioning flag of every sample's :func:`~aeroforge.control.analysis.analyse` (trim
        flags and margin flags such as ``unverified`` or ``crossing_unresolved``), each with
        the key ``sample`` (its index) added; none is dropped (R4-D2).
    sample_status : numpy.ndarray
        ``"ok"`` / ``"unvalidated"`` per sample (``analyse(...).status``).
    """

    params: dict[str, np.ndarray]
    stable: np.ndarray
    max_abs_pole_z: np.ndarray
    min_damping: np.ndarray
    margins: dict[str, dict[str, np.ndarray]]
    flags: list[dict[str, Any]] = field(default_factory=list)
    sample_status: np.ndarray = field(default_factory=lambda: np.array([], dtype=object))

    @property
    def n(self) -> int:
        return int(self.stable.size)

    @property
    def status(self) -> str:
        """``"unvalidated"`` if any sample is unvalidated, else ``"ok"``."""
        return "unvalidated" if any(f["severity"] == "error" for f in self.flags) else "ok"

    def flag_counts(self) -> dict[str, int]:
        """Number of samples carrying each flag code (aggregate of :attr:`flags`)."""
        seen: dict[str, set[int]] = {}
        for f in self.flags:
            seen.setdefault(f["code"], set()).add(int(f["sample"]))
        return {k: len(v) for k, v in sorted(seen.items())}

    def _at(self, i: int) -> dict[str, float]:
        return {k: float(v[i]) for k, v in self.params.items()}

    def worst_case(self) -> dict[str, Any]:
        """Worst sample for each metric, with its value and parameters."""
        out: dict[str, Any] = {"stable_fraction": float(np.mean(self.stable))}
        i = int(np.argmax(self.max_abs_pole_z))
        out["max_abs_pole_z"] = {"value": float(self.max_abs_pole_z[i]), "index": i,
                                 "params": self._at(i)}
        i = int(np.argmin(self.min_damping))
        out["min_damping"] = {"value": float(self.min_damping[i]), "index": i,
                              "params": self._at(i)}
        for a, m in self.margins.items():
            for key, arr in m.items():
                i = int(np.argmin(arr))
                out[f"{a}.{key}"] = {"value": float(arr[i]), "index": i, "params": self._at(i)}
        return out

    def percentiles(self, q: Sequence[float] = (5, 50, 95)) -> dict[str, list[float]]:
        """Percentiles (over all samples) of each margin and pole metric."""
        out = {"max_abs_pole_z": np.percentile(self.max_abs_pole_z, q).tolist(),
               "min_damping": np.percentile(self.min_damping, q).tolist()}
        for a, m in self.margins.items():
            for key, arr in m.items():
                out[f"{a}.{key}"] = np.percentile(arr, q).tolist()
        return out


def monte_carlo(plant_fn: Callable[[Mapping[str, float]], LinearModel],
                spec: Mapping[str, Any], distributions: Mapping[str, Normal | Uniform],
                n: int, seed: int) -> UncertaintyResult:
    """Sample ``n`` plants and analyse the fixed controller ``spec`` on each.

    Unstable samples get zero margins (``gm_db = pm_deg = delay = disk_alpha = 0``). The
    flags of every sample are kept (:attr:`UncertaintyResult.flags`, ``status``).

    Each sample's :func:`aeroforge.control.analysis.analyse` has its own exact-arithmetic
    budget (N10), so the exact work of the whole call is bounded by
    ``n * (EXACT_TIME_BUDGET + 1 s)``, not by one budget; a shared budget would make whether a
    sample is computed exactly depend on the samples before it and on the host load.
    """
    if n < 1:
        raise ValueError("n must be >= 1")
    rng = np.random.default_rng(seed)
    names = sorted(distributions)
    params = {k: distributions[k].sample(rng, n) for k in names}
    stable = np.zeros(n, bool)
    rho = np.zeros(n)
    zmin = np.zeros(n)
    margins: dict[str, dict[str, np.ndarray]] = {}
    flags: list[dict[str, Any]] = []
    status = np.empty(n, dtype=object)
    for i in range(n):
        an = analyse(plant_fn({k: float(params[k][i]) for k in names}), spec)
        flags.extend({**f, "sample": i} for f in an.flags)
        status[i] = an.status
        stable[i] = an.stable
        rho[i] = float(np.max(np.abs(an.poles_z))) if an.poles_z.size else 0.0
        zmin[i] = float(min((m.zeta for m in an.modes), default=1.0))
        for a, m in an.margins.items():
            d = margins.setdefault(a, {k: np.zeros(n) for k in
                                       ("gm_db", "pm_deg", "delay_margin_s", "disk_alpha")})
            if an.stable:
                d["gm_db"][i] = abs(m.gain_margin_db)
                d["pm_deg"][i] = abs(m.phase_margin_deg)
                d["delay_margin_s"][i] = m.delay_margin
                d["disk_alpha"][i] = m.disk.alpha
    return UncertaintyResult(params, stable, rho, zmin, margins, flags, status)
