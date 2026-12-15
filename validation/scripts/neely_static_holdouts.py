"""Check static AVL lift and pitching moment at every TN 1270 sweep angle.

Use the fitted-slope study's fine mesh and two pairs of finer meshes.
This checks sensitivity to mesh changes, including outside the fit window.
It cannot replace the multilevel estimator or establish post-stall accuracy.
"""

from __future__ import annotations

from typing import Any

import neely_refinement as study
import numpy as np

from aeroforge.solvers import execute
from aeroforge.solvers.aero.avl import CONVERGENCE_DEFAULTS, AvlAdapter

_COEFFICIENTS = ("CL", "Cm")


def _check(case: dict[str, Any]) -> bool:
    angles = study.score.WING_ALPHAS
    view, settings = study._sweep(case, np.radians(angles))

    def solve(grid: study._Grid, *, image: bool = True) -> np.ndarray:
        options = {"nchord": grid.chord, "nspan": grid.span, "cspace": grid.cspace}
        adapter = study._ImageAdapter() if image else AvlAdapter()
        result = execute(adapter, view, {**settings, "options": options})
        values = np.stack([result[key] for key in _COEFFICIENTS])
        if values.shape != (len(_COEFFICIENTS), len(angles)) or not np.isfinite(values).all():
            raise ValueError(f"{case['id']} {grid} incomplete or nonfinite static sweep")
        return values

    fine = study.REFINED
    base = solve(fine, image=False)
    parity = np.abs(solve(fine) - base) / np.maximum(1.0, np.abs(base))
    passed = True

    def report(name: str, fractions: np.ndarray) -> None:
        nonlocal passed
        for key, row in zip(_COEFFICIENTS, fractions, strict=True):
            worst = np.argmax(row)
            failures = angles[~(row <= 1)]
            passed &= not failures.size
            print(
                case["id"],
                name,
                key,
                f"{row[worst]:.8g}",
                f"{angles[worst]:g}",
                failures.tolist(),
                flush=True,
            )

    # Same unit-scale arithmetic allowance as the slope study. Reject a
    # mismatched image solution before relying on it for oversized meshes.
    report("image", parity / study.IMAGE_TOL)
    if not passed:
        return False
    tol = np.maximum(
        CONVERGENCE_DEFAULTS["abs_floor"], CONVERGENCE_DEFAULTS["rel_tol"] * np.abs(base)
    )
    for factor in (1.5, 2):
        # Each pair must independently meet the adapter tolerance. Take
        # absolute changes first so chord and span errors cannot cancel.
        chord, span = fine.axes(factor)
        delta = np.abs(solve(chord) - base) + np.abs(solve(span) - base)
        report(f"{factor}x", delta / tol)
    return passed


def main() -> int:
    """Print worst fractions of tolerance and all failed incidences in degrees."""
    cases = [c for c in study.benchlib.load_cases() if c["id"].startswith("neely1947.wing-")]
    if len(cases) != 7 or len({c["id"] for c in cases}) != 7:
        raise ValueError("Expected seven distinct smooth wings in TN 1270 Table II")
    if not np.array_equal(study.score.WING_ALPHAS, np.arange(-6, 23)):
        raise ValueError("Expected all 29 benchmark incidences from -6 to 22 degrees")
    print("wing check coefficient max_fraction worst_angle_deg failed_angles_deg")
    passed = True
    for case in cases:
        passed &= _check(case)
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
