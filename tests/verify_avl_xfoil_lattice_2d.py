"""AVL lattice error indicator on tapered wings (issue #39).

The adapter's ``<q>_num_err`` (:func:`aeroforge.solvers.aero.avl.lattice_error_2d`) adds one
halving per direction to the coupled study, so chordwise and spanwise errors of opposite sign
can no longer cancel. Reference: AVL on a lattice refined 2× chordwise and 4× spanwise
(24 × 96) of the default 12 × 24. Stated tolerance, on tapered wings: every finite indicator is
at least 0.5 × the error against the reference (where that error exceeds 1e-4 |f|, the level of
the reference's own error), and no quantity whose error exceeds its convergence tolerance is
reported converged. The coupled indicator alone fails the first (0.04× on these wings).
"""

from __future__ import annotations

import json
import math

import numpy as np
import pytest
from aero_canonical import tapered_swept_wing

from aeroforge.solvers import execute
from aeroforge.solvers.aero._asb import FlightCondition
from aeroforge.solvers.aero.avl import CONVERGENCE_DEFAULTS, AvlAdapter, lattice_error
from aeroforge.solvers.aero.avl import lattice_error_2d as _le2d

ADAPTER = AvlAdapter()
pytestmark = [pytest.mark.skipif(not ADAPTER.detect().available,
                                 reason="AVL binary not built: run scripts/build_avl.sh"),
              pytest.mark.slow]
COND = [FlightCondition(velocity=30.0, alpha=math.radians(2.0))]
MIN_RATIO = 0.5


def _tn1270(case_id: str):
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "validation" / "benchmarks"))
    import score

    case = json.loads((score.bl.BENCH_DIR / "cases" / f"{case_id}.json").read_text())
    return score.wing_aircraft(case)


def _run(ac, options, convergence=False):
    hinge = any(w.control_surfaces for w in ac.geometry.wings.values())
    return execute(ADAPTER, ac, {"conditions": COND, "mach": 0.0, "derivatives": True,
                                 "strips": False, "hinge_moments": hinge,
                                 "convergence": convergence, "options": options})


def _table(ac):
    """(quantity, value, reported indicator, coupled indicator, true error, tol, converged)."""
    o = _run(ac, {"nchord": 12, "nspan": 24}, convergence=True)
    ref = _run(ac, {"nchord": 24, "nspan": 96})
    lv = {k: _run(ac, {"nchord": c, "nspan": n}) for k, (c, n) in
          {"f1": (3, 6), "f2": (6, 12)}.items()}
    unconv = set(o.settings["lattice_study"]["unconverged"])
    cbar = ac.geometry.reference.chord
    rows = []
    for k in [k for k in o.values if f"{k}_num_err" in o.values]:
        f = float(o[k][0])
        tol = (CONVERGENCE_DEFAULTS["xnp_tol_cbar"] * cbar if k.startswith("x_np")
               else max(CONVERGENCE_DEFAULTS["rel_tol"] * abs(f), CONVERGENCE_DEFAULTS["abs_floor"]))
        scale = cbar if k.startswith("x_np") else 1.0
        e1 = float(lattice_error(np.array([float(lv["f1"][k][0])]),
                                 np.array([float(lv["f2"][k][0])]), np.array([f]),
                                 np.array([tol]), scale)[0][0])
        rows.append((k, f, float(o[f"{k}_num_err"][0]), e1, abs(f - float(ref[k][0])), tol,
                     k not in unconv))
    return rows


@pytest.fixture(scope="module")
def tables():
    return {"tapered_swept": _table(tapered_swept_wing()),
            "neely1947.wing-2.5-8-44.24": _table(_tn1270("neely1947.wing-2.5-8-44.24")),
            "neely1947.wing-3.5-10-44.18.4": _table(_tn1270("neely1947.wing-3.5-10-44.18.4"))}


def _ratios(rows, col):
    return sorted((r[col] / r[4], r[0]) for r in rows
                  if r[4] > max(1e-4 * abs(r[1]), 1e-9) and math.isfinite(r[col]))


@pytest.mark.parametrize("wing", ["tapered_swept", "neely1947.wing-2.5-8-44.24",
                                  "neely1947.wing-3.5-10-44.18.4"])
def test_indicator_is_at_least_half_the_error_on_tapered_wings(tables, wing):
    r = _ratios(tables[wing], 2)
    assert len(r) >= 10, r
    assert r[0][0] >= MIN_RATIO, r[:3]


def test_coupled_indicator_alone_underestimates_on_tapered_wings(tables):
    # what #39 reported: the coupled step lets chordwise and spanwise errors cancel
    worst = min(_ratios(rows, 3)[0][0] for rows in tables.values())
    assert worst < MIN_RATIO, worst


@pytest.mark.parametrize("wing", ["tapered_swept", "neely1947.wing-2.5-8-44.24",
                                  "neely1947.wing-3.5-10-44.18.4"])
def test_no_false_converged_quantity_on_tapered_wings(tables, wing):
    bad = [r for r in tables[wing] if r[6] and r[4] > r[5]]
    assert not bad, bad


def test_reported_indicator_is_the_documented_combination():
    # max(coupled, |fc − f4| + |fs − f4|); NaN where the coupled sequence gives none
    f1, f2, f4 = np.array([1.0, 1.0]), np.array([1.1, 1.2]), np.array([1.15, 1.0])
    fc, fs = np.array([1.17, 1.3]), np.array([1.12, 1.2])
    err, _, ok = _le2d(f1, f2, f4, fc, fs, np.array([0.1, 0.1]))
    e1 = lattice_error(f1, f2, f4, np.array([0.1, 0.1]))[0]
    assert err[0] == pytest.approx(max(e1[0], 0.02 + 0.03))
    assert math.isnan(e1[1]) and math.isnan(err[1]) and not ok[1]
