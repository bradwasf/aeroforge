"""Robust summary statistics for repeated measurements."""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np


def describe(values: Sequence[float]) -> dict[str, float | int]:
    """Median, quartiles (linear interpolation, NumPy default), IQR, min, max and count."""
    a = np.asarray(values, dtype=float)
    if a.size == 0:
        raise ValueError("describe() needs at least one value")
    q1, med, q3 = np.percentile(a, [25.0, 50.0, 75.0])
    return {
        "median": float(med),
        "q1": float(q1),
        "q3": float(q3),
        "iqr": float(q3 - q1),
        "min": float(a.min()),
        "max": float(a.max()),
        "n": int(a.size),
    }
