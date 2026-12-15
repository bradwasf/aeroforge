"""Directional mesh checks on fitted TN 1270 smooth-wing slopes.

Keep the registered fit window, matched Re, nominal Mach, existing AVL
indicator and independent axis doublings. The refined run also checks
intermediate holdouts and the earlier grids. This diagnostic cannot
override the adapter's per-angle convergence flags. See neely-refinement.md.
"""

from __future__ import annotations

import argparse
import math
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any, NamedTuple

import numpy as np

from aeroforge.solvers import execute
from aeroforge.solvers.aero._asb import FlightCondition
from aeroforge.solvers.aero.avl import (
    AVL_LIMITS,
    CONVERGENCE_DEFAULTS,
    AvlAdapter,
    AvlCase,
    AvlGeometry,
    lattice_error,
)
from aeroforge.solvers.aero.avl_corrections import isolated_wing_slope

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "benchmarks"))
import benchlib
import score


class _Grid(NamedTuple):
    chord: int
    span: int
    cspace: float

    def axes(self, factor: float) -> tuple[_Grid, _Grid]:
        """Scale exactly one panel count in each direction."""
        c, s, spacing = self
        return _Grid(int(c * factor), s, spacing), _Grid(c, int(s * factor), spacing)


# With 5, 10, 20, 40 uniform panels the nominal 44xx camber break
# at x/c = 0.4 is a panel edge at every level. Span spacing stays cosine.
REFINED = _Grid(20, 120, 0.0)
EARLIER = {
    "original": _Grid(24, 48, 1.0),
    "cosine32": _Grid(32, 64, 1.0),
    "cosine36": _Grid(36, 68, 1.0),
    "uniform40": _Grid(40, 60, 0.0),
}
# Same double-precision parity test as the speed study. Allow 1e-9 on
# a unit scale for changed LU summation order, well below the 1e-4 floor.
IMAGE_TOL = 1e-9


class _ImageGeometry(AvlGeometry):
    def to_avl_text(self) -> str:
        """Use the Y image of a single wing half [AVL-DOC, header and YDUPLICATE]."""
        lines = super().to_avl_text().splitlines()
        if lines[2].split()[:3] != ["0", "0", "0.0"] or "YDUPLICATE" in lines:
            raise ValueError("Expected a single half-wing without an image")
        lines[2] = "1 0 0.0                 | iYsym iZsym Zsym"
        return "\n".join(lines) + "\n"


class _ImageAdapter(AvlAdapter):
    """Validation only. Reduce symmetric, unloaded-in-roll cases to half size."""

    def translate(self, model_view: Mapping[str, Any], settings: Mapping[str, Any]) -> AvlCase:
        """Keep full Sref and Bref. AVL doubles symmetric forces in aero.f."""
        aircraft = model_view["aircraft"].model_copy(deep=True)
        wings = aircraft.geometry.wings
        if set(wings) != {"wing"} or not wings["wing"].symmetric:
            raise ValueError("Expected one symmetric TN 1270 wing")
        wings["wing"].symmetric = False
        case = super().translate({**model_view, "aircraft": aircraft}, settings)
        if (
            case.geometry.control_names
            or case.study
            or case.derivatives
            or case.strips
            or any(fc.beta or fc.p or fc.q or fc.r for fc in case.conditions)
        ):
            raise ValueError("Image check requires static symmetric lift sweeps only")
        case.geometry = _ImageGeometry(**vars(case.geometry))
        return case


def _grids(fine: _Grid) -> list[_Grid]:
    grids = [*fine.axes(0.25), *fine.axes(0.5), fine, *fine.axes(2)]
    if fine == REFINED:
        grids.extend((*fine.axes(1.5), *EARLIER.values()))
    return grids


def _sweep(case: dict[str, Any], angles: np.ndarray) -> tuple[dict[str, Any], dict[str, Any]]:
    """Match Reynolds number at nominal Mach for the supplied angles in radians."""
    mach = score.WING_MACH
    re = next(
        b["conditions"]["reynolds"] for b in case["measurements"] if b["conditions"].get("reynolds")
    )
    scaled = score.scaled_wing_case(case, re / score.sea_level_reynolds(case, mach))
    view = {
        "aircraft": score.wing_aircraft(scaled),
        "moment_ref_struct": scaled["geometry"]["reference"]["moment_ref_m"],
    }
    speed = FlightCondition.from_mach(mach).velocity
    settings = {
        "conditions": [{"velocity": speed, "alpha": x} for x in angles],
        "strips": False,
        "hinge_moments": False,
        "convergence": False,
    }
    return view, settings


def _slopes(case: dict[str, Any], fine: _Grid) -> tuple[dict[_Grid, tuple[float, float]], float]:
    mach = score.WING_MACH
    a = score.WING_ALPHAS
    angles = np.radians(a[(a >= score.WING_FIT[0]) & (a <= score.WING_FIT[1])])
    view, settings = _sweep(case, angles)
    root, tip = case["geometry"]["sections"]
    slopes = {}
    parity = 0.0
    for grid in _grids(fine):
        c, s, spacing = grid
        options = {"nchord": c, "nspan": s, "cspace": spacing}
        request = {**settings, "options": options}
        # Both halves are explicit except where a finer holdout exceeds
        # NVMAX. Check the image formulation against the full fine mesh.
        adapter = _ImageAdapter() if 2 * c * s > AVL_LIMITS["NVMAX"] else AvlAdapter()
        cl = execute(adapter, view, request)["CL"]
        slope, _ = score.linear_fit(angles, cl)
        if grid == fine:
            image_cl = execute(_ImageAdapter(), view, request)["CL"]
            image_slope, _ = score.linear_fit(angles, image_cl)
            actual = np.append(image_cl, image_slope)
            expected = np.append(cl, slope)
            parity = float(np.max(np.abs(actual - expected) / np.maximum(1.0, np.abs(expected))))
            if not parity <= IMAGE_TOL:
                raise ValueError(f"Full-wing and image CL or fitted slope differ by {parity:g}")
        isolated = isolated_wing_slope(
            slope,
            mach,
            tip["chord_m"] / root["chord_m"],
            float(root["airfoil"]["naca"][2:]) / 100,
            float(tip["airfoil"]["naca"][2:]) / 100,
        )
        slopes[grid] = slope, isolated
    return slopes, parity


class _Check(NamedTuple):
    indicator: float
    orders: tuple[float, float]
    next_chord: float
    next_span: float
    intermediate: float
    earlier: float
    passed: bool


def _check(fine: _Grid, values: Mapping[_Grid, float]) -> _Check:
    slope = values[fine]
    tol = max(CONVERGENCE_DEFAULTS["abs_floor"], CONVERGENCE_DEFAULTS["rel_tol"] * abs(slope))
    axes = zip(fine.axes(0.25), fine.axes(0.5), strict=True)
    studies = [lattice_error(values[a], values[b], slope, tol) for a, b in axes]
    indicator = sum(float(err) for err, _, _ in studies)
    chord, span = (values[k] - slope for k in fine.axes(2))
    intermediate = earlier = 0.0
    if fine == REFINED:
        intermediate = sum(abs(values[k] - slope) for k in fine.axes(1.5))
        earlier = max(abs(values[k] - slope) for k in EARLIER.values())
    passed = (
        all(math.isfinite(values[k]) and values[k] > 0 for k in _grids(fine))
        and indicator <= tol
        and abs(chord) + abs(span) <= tol
        and intermediate <= tol
        and earlier <= tol
    )
    orders = float(studies[0][1]), float(studies[1][1])
    return _Check(indicator, orders, chord, span, intermediate, earlier, passed)


def main() -> int:
    """Print per-wing fitted slopes in rad⁻¹ and changes relative to each fine slope."""
    parser = argparse.ArgumentParser(description=__doc__)
    grids = {"refined": REFINED, **EARLIER}
    parser.add_argument("--grid", choices=grids, default="refined")
    fine = grids[parser.parse_args().grid]
    cases = [c for c in benchlib.load_cases() if c["id"].startswith("neely1947.wing-")]
    if len(cases) != 7:
        raise ValueError("Expected the seven smooth wings in TN 1270 Table II")
    passed = True
    print(fine)
    print(
        "wing  method  slope[/rad]  indicator  next_chord  next_span  "
        "intermediate_sum  max_earlier  p_chord  p_span  image_error  pass"
    )
    for case in cases:
        slopes, parity = _slopes(case, fine)
        for i, method in enumerate(("AVL", "isolated")):
            values = {k: v[i] for k, v in slopes.items()}
            result = _check(fine, values)
            passed &= result.passed
            slope = values[fine]
            changes = (result.indicator, result.next_chord, result.next_span)
            print(
                case["id"],
                method,
                f"{slope:.8f}",
                *(f"{v / slope:+.5%}" if math.isfinite(v) else "unresolved" for v in changes),
                f"{result.intermediate / slope:.5%}" if fine == REFINED else "—",
                f"{result.earlier / slope:.5%}" if fine == REFINED else "—",
                *(f"{order:.5f}" for order in result.orders),
                f"{parity:.3g}",
                result.passed,
                flush=True,
            )
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
