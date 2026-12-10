"""Cross-validation: XFOIL 6.99 vs NeuralFoil 0.3.3 (a neural surrogate trained on XFoil).

NACA 0012, 2412, 4412, 23012 at Re 1e6, 3e6, 6e6 (Mach 0, N_crit 9, free transition); both
codes get the same XFOIL-generated ordinates. Quantities: cl_α, α_L0, mean cm_c/4 over
−2°…4°, cd at cl = 0.2/0.4/0.6. Tolerances: 3 × NeuralFoil's published test-set MAE vs XFoil,
propagated (tests/cross_aero.py ``NF_TOL``). cl_max is tabulated in
validation/reports/cross-validation-aero.md but not asserted: the MAE was not published for
stall and XFOIL's own cl_max is the least reliable part of its polar.
"""

from __future__ import annotations

import math

import pytest

pytest.importorskip("neuralfoil", reason="needs `uv sync --extra aero`")

import cross_aero as ca

from aeroforge.solvers.aero.xfoil import XfoilAdapter

HAVE_XFOIL = XfoilAdapter().detect().available
pytestmark = [pytest.mark.oracle,
              pytest.mark.skipif(not HAVE_XFOIL, reason="XFOIL binary not built: run "
                                 "scripts/build_xfoil.sh (installs .tools/bin/xfoil)")]


@pytest.mark.parametrize("re", ca.REYNOLDS)
@pytest.mark.parametrize("des", ca.AIRFOILS)
def test_xfoil_and_neuralfoil_agree(des, re):
    r = ca.compare_polars(des, re)
    bad = {k: (r["xfoil"], r["neuralfoil"]) for k, ok in r["checks"].items() if not ok}
    assert not bad, bad
    # every cd target inside both attached branches was compared
    assert sum(k.startswith("cd@") for k in r["checks"]) >= 2
    # unconverged XFOIL points are excluded, never reported as values
    assert r["xfoil"]["n_points"] + len(r["xfoil_unconverged_deg"]) == r["xfoil"]["n_requested"]


@pytest.mark.slow
@pytest.mark.parametrize("des", ca.AIRFOILS)
def test_xfoil_default_paneling_is_converged_for_the_comparison(des):
    # The default 160 nodes must be within 1/3 of the comparison tolerances of the 320-node
    # result, so paneling does not drive the XFOIL–NeuralFoil differences (fixed a priori).
    s = ca.xfoil_panel_study(des)
    cl, cd, cm = (s[k]["values"] for k in ("cl", "cd", "cm"))
    assert abs(cl[1] - cl[2]) <= 3 * ca.NF_MAE["cl"] / 3
    assert abs(cd[1] / cd[2] - 1) <= ca.NF_TOL["cd_rel"] / 3
    assert abs(cm[1] - cm[2]) <= ca.NF_TOL["cm_c4"] / 3
    assert all(math.isfinite(v) for v in (*cl, *cd, *cm))
