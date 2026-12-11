"""Provenance checks of the stored NACA 6/6A ψ/ε data against the primary NASA listing.

The arrays in :mod:`aeroforge.airfoil._naca6_data` are the 201-point set of the 1995 NASA program
(TM-4741). The checks below compare them with values transcribed from the FORTRAN listing printed
in NASA TM X-3069 (1974), the primary public source (fixtures with citation and PDF SHA-256 in
their first line). Tolerances were fixed before the comparison:

* PHEP63 (uniform φ): identical to the printed 5 decimals, except listed documented points.
* PHEP63A (non-uniform φ in TM X-3069): within 2e-5 rad of a periodic cubic spline through the
  1995 set (two units of the tabulated 1e-5; the two sets were enriched by different splines).
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
from scipy.interpolate import CubicSpline

from aeroforge.airfoil import _naca6_data as data

FIX = Path(__file__).parent / "fixtures" / "airfoil"

# The one point at which the 1974 listing and the 1995 set differ (TM X-3069 prints 0.00789).
PHEP63_DIFFERENCES = {5: (0.00789, 0.00790)}


def _pairs(name: str) -> tuple[np.ndarray, np.ndarray]:
    values: list[float] = []
    for line in (FIX / name).read_text().splitlines():
        if line.startswith("#") or not line.strip():
            continue
        values.extend(float(v) for v in line.split())
    n = len(values) // 2
    arr = np.array(values[: 2 * n]).reshape(n, 2)
    return arr[:, 0], arr[:, 1]


def test_array_shapes_and_end_values() -> None:
    assert data.N_POINTS == 201
    for fam in data.FAMILIES:
        eps, psi = np.array(data.EPSILON[fam]), np.array(data.PSI[fam])
        assert eps.shape == psi.shape == (201,)
        assert eps[0] == 0.0 and eps[-1] == 0.0
        assert (
            np.all(psi > 0.0) if fam.endswith("A") else (psi[-1] == 0.0 and np.all(psi[:-1] > 0.0))
        )


def test_phep63_matches_tmx3069_listing() -> None:
    phi, eps = _pairs("tmx3069_phep63.txt")
    assert phi.size == 201
    stored = np.array(data.EPSILON["63"])
    differ = np.flatnonzero(eps != stored)
    assert set(differ.tolist()) == set(PHEP63_DIFFERENCES)
    for i, (old, new) in PHEP63_DIFFERENCES.items():
        assert eps[i] == old and stored[i] == new
    # printed φ is the uniform grid within 6e-5 rad (TM X-3069 values rounded to 1e-5)
    assert np.max(np.abs(phi - np.arange(201) * np.pi / 200)) < 6.1e-5


def test_phep63a_first_points_match_tmx3069_listing() -> None:
    phi, eps = _pairs("tmx3069_phep63a_first87.txt")
    assert phi.size == 87
    grid = np.arange(201) * np.pi / 200
    stored = np.array(data.EPSILON["63A"])
    # periodic odd extension, as used by the generator
    spl = CubicSpline(
        np.concatenate([grid, 2 * np.pi - grid[-2::-1]]),
        np.concatenate([stored, -stored[-2::-1]]),
        bc_type="periodic",
    )
    assert np.max(np.abs(spl(phi) - eps)) <= 2e-5
