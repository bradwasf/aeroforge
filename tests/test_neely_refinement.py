"""Numerical contracts for the TN 1270 fitted lift-slope study."""

from __future__ import annotations

import math
from pathlib import Path
from types import ModuleType

import numpy as np
import pytest

from aeroforge.solvers import execute
from aeroforge.solvers.aero.avl import AVL_LIMITS, AvlAdapter, _avl_cspacer


@pytest.fixture
def study(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    root = Path(__file__).resolve().parents[1] / "validation"
    monkeypatch.syspath_prepend(str(root / "benchmarks"))
    monkeypatch.syspath_prepend(str(root / "scripts"))
    import neely_refinement

    return neely_refinement


def test_nested_chord_levels_and_vortex_budget(study: ModuleType) -> None:
    fine = study.REFINED
    # [AVL-3.52] ADIMEN.INC. Both halves must fit at the comparison
    # level. The larger holdouts can use an image for one half.
    assert 2 * fine.chord * fine.span <= AVL_LIMITS["NVMAX"]
    grids = study._grids(fine)
    assert len(grids) == len(set(grids))
    assert all(k.chord * k.span <= AVL_LIMITS["NVMAX"] for k in grids)
    previous = None
    for factor in (0.25, 0.5, 1, 2):
        grid = fine.axes(factor)[0]
        nodes, _, _ = _avl_cspacer(grid.chord, grid.cspace, 1.0)
        # 44xx knot x/c = 4/10. Uniform spacing is exact in real
        # arithmetic, allow two binary64 ulps for multiplication.
        assert np.min(abs(nodes - 0.4)) <= 2 * math.ulp(0.4)
        if previous is not None:
            np.testing.assert_array_equal(nodes[::2], previous)
        previous = nodes


def test_first_order_axes_cannot_cancel(study: ModuleType) -> None:
    fine = study.REFINED
    # Synthetic f = 1 + h_c - h_s. Each direction is first order,
    # so its estimated error equals its last change. The signed sum
    # vanishes, but the absolute sum is twice the individual error.
    for change in (1 / 256, 1 / 128):
        values = {
            g: 1 + change * (fine.chord / g.chord - fine.span / g.span) for g in study._grids(fine)
        }
        result = study._check(fine, values)
        assert result.orders == (1.0, 1.0)
        assert result.indicator == 2 * change
        assert result.passed == (2 * change <= 0.01)


@pytest.mark.parametrize("axis", [0, 1])
def test_unresolved_order_fails_despite_small_changes(study: ModuleType, axis: int) -> None:
    fine = study.REFINED
    values = dict.fromkeys(study._grids(fine), 1.0)
    # Equal monotone differences give p = log2(1) = 0. Keep the
    # adapter's p >= 0.5 rule even with perfect holdout agreement.
    values[fine.axes(0.25)[axis]] += 2**-14
    values[fine.axes(0.5)[axis]] += 2**-15
    result = study._check(fine, values)
    assert result.orders[axis] == 0.0 and math.isnan(result.indicator)
    assert not result.passed


@pytest.mark.parametrize("factor", [1.5, 2])
def test_finer_checks_are_independent_of_estimator(study: ModuleType, factor: float) -> None:
    fine = study.REFINED
    values = dict.fromkeys(study._grids(fine), 1.0)
    a, b = fine.axes(factor)
    # +/- 1/128 individually pass 1%, together they exceed it.
    values[a] += 1 / 128
    values[b] -= 1 / 128
    result = study._check(fine, values)
    assert result.indicator == 0.0
    assert not result.passed


def test_failed_or_missing_cross_grid_agreement(study: ModuleType) -> None:
    fine = study.REFINED
    values = dict.fromkeys(study._grids(fine), 1.0)
    for other in study.EARLIER.values():
        for invalid in (math.nan, 1.02):
            assert not study._check(fine, {**values, other: invalid}).passed


@pytest.mark.oracle
@pytest.mark.skipif(not AvlAdapter().detect().available, reason="requires local AVL 3.52")
def test_image_matches_full_wing_and_refuses_sideslip(study: ModuleType) -> None:
    pytest.importorskip("aerosandbox", reason="benchmark requires the aero extra")
    case = next(c for c in study.benchlib.load_cases() if c["id"].startswith("neely1947.wing-"))
    view = {"aircraft": study.score.wing_aircraft(case)}
    settings = {
        "conditions": [{"velocity": 50, "alpha": x} for x in (-0.05, 0.0, 0.1)],
        "options": {"nchord": 10, "nspan": 30, "cspace": 0.0},
        "convergence": False,
        "strips": False,
    }
    full = execute(AvlAdapter(), view, settings)
    image = execute(study._ImageAdapter(), view, settings)
    # Mirror parity is exact at beta=p=q=r=0. Use the study's
    # cross-build arithmetic tolerance for different LU orders.
    np.testing.assert_allclose(image["CL"], full["CL"], rtol=0, atol=study.IMAGE_TOL)
    assert view["aircraft"].geometry.wings["wing"].symmetric
    settings["conditions"] = [{"velocity": 50, "beta": 0.01}]
    with pytest.raises(ValueError, match="static symmetric"):
        study._ImageAdapter().translate(view, settings)
