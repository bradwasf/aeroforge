"""XFOIL 6.99 adapter: scripted runs, convergence bookkeeping, potential-flow sanity checks.

Tests that run XFOIL are skipped only when the project-local binary is absent
(``scripts/build_xfoil.sh`` builds it into ``.tools/bin``). Tolerances are stated with their
reasons next to each check.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pytest
from aero_checks import naca4_thin_airfoil

from aeroforge.solvers import CancelToken, RunLimits, SolverInputError, execute
from aeroforge.solvers.aero.xfoil import (
    COST_MODEL,
    MAX_PANEL_NODES,
    XfoilAdapter,
    naca_coordinates,
    parse_polar,
    polar,
)
from aeroforge.solvers.base import SolverCancelledError, SolverTimeoutError

R = math.radians
ROOT = Path(__file__).resolve().parents[1]
ADAPTER = XfoilAdapter()
HAVE_XFOIL = ADAPTER.detect().available
needs_xfoil = pytest.mark.skipif(not HAVE_XFOIL, reason="XFOIL binary not built: run "
                                 "scripts/build_xfoil.sh (installs .tools/bin/xfoil)")
#: Polar-file resolution (iopol.f formats): cl, cm to 1e-4. Two rounded values differ by
#: at most 1e-4 from rounding alone.
CL_RES = 1e-4


def test_parse_polar_reads_rows_after_dashes():
    text = """
 XFOIL         Version 6.99
  ...
   alpha    CL        CD       CDp       CM     Top_Xtr  Bot_Xtr
  ------ -------- --------- --------- -------- -------- --------
   0.000   0.2481   0.00573   0.00102  -0.0541   0.6205   0.9907
   2.000   0.4870   0.00620   0.00140  -0.0540   0.5301   1.0000
"""
    rows = parse_polar(text)
    assert rows.shape == (2, 7) and rows[1, 1] == 0.4870 and rows[0, 4] == -0.0541


def test_cost_model_matches_committed_benchmark_fit():
    res = json.loads((ROOT / "benchmarks/results/avl_xfoil-darwin-arm64.json").read_text())
    fit = res["fit"]["xfoil_cpu_s"]["coefficients"]
    got = [t.coefficient for t in COST_MODEL.cpu_terms]
    np.testing.assert_allclose(got, list(fit.values()), rtol=5e-3)
    assert COST_MODEL.estimate(npan=160, n_points=10).cpu_seconds < COST_MODEL.estimate(
        npan=320, n_points=10).cpu_seconds


@needs_xfoil
def test_detect_and_input_validation():
    av = ADAPTER.detect()
    assert av.version == "6.99"
    with pytest.raises(SolverInputError, match="reynolds"):
        ADAPTER.translate({"naca": "0012"}, {"alpha": [0.0]})
    with pytest.raises(SolverInputError, match="npan"):
        ADAPTER.translate({"naca": "0012"}, {"alpha": [0.0], "reynolds": 1e6,
                                             "npan": MAX_PANEL_NODES + 1})
    with pytest.raises(SolverInputError):
        ADAPTER.translate({"naca": "25112"}, {"alpha": [0.0], "reynolds": 1e6})
    est = ADAPTER.estimate(ADAPTER.translate({"naca": "0012"}, {"alpha": [0.0, 0.1],
                                                                "reynolds": 1e6}))
    assert est.cpu_seconds > 0 and "LOADED" in est.basis


@needs_xfoil
def test_symmetric_airfoil_inviscid_antisymmetry_and_lift_slope():
    a = np.radians([-4.0, -2.0, 0.0, 2.0, 4.0])
    out = polar({"naca": "0012"}, a, viscous=False)
    assert out.provenance == "solver_output" and out.solver_version == "6.99"
    assert out.units["alpha"] == "rad"
    cl, cm = out["cl"], out["cm"]
    # Symmetric section: cl(−α) = −cl(α), cm(0) = 0, up to the 1e-4 output resolution.
    np.testing.assert_allclose(cl, -cl[::-1], atol=2 * CL_RES)
    assert abs(cl[2]) <= CL_RES and abs(cm[2]) <= CL_RES
    # Potential-flow lift slope of a 12 % thick section: above the thin-airfoil 2π and close
    # to the Joukowski-section estimate 2π(1 + 0.77 t/c) = 6.86/rad (thickness raises it).
    # Band [2π, 1.05 · 2π(1 + 0.77·0.12)]: the 5 % allows for the NACA vs Joukowski shape.
    cla = np.polyfit(a, cl, 1)[0]
    assert 2 * math.pi < cla < 1.05 * 2 * math.pi * (1 + 0.77 * 0.12)


@needs_xfoil
def test_cambered_inviscid_zero_lift_angle_and_moment_vs_thin_airfoil():
    # Thin-airfoil theory for the NACA 2412 mean line: α_L0 ≈ −2.08°, cm_c/4 ≈ −0.053.
    # Thickness changes both slightly in potential flow (O(t/c) relative to the camber
    # effect): tolerances 0.3° on α_L0 and 0.015 on cm_c/4, fixed before running.
    a_l0, cm_thin = naca4_thin_airfoil(0.02, 0.4)
    a = np.radians([-2.0, 0.0, 2.0])
    out = polar({"naca": "2412"}, a, viscous=False)
    slope, icpt = np.polyfit(a, out["cl"], 1)
    assert -icpt / slope == pytest.approx(a_l0, abs=R(0.3))
    assert float(np.mean(out["cm"])) == pytest.approx(cm_thin, abs=0.015)


@needs_xfoil
def test_viscous_polar_converges_and_reports_transition():
    a = np.radians(np.arange(-2.0, 8.1, 2.0))
    out = polar({"naca": "2412"}, a, reynolds=3e6)
    assert out["converged"].all() and not np.isnan(out["cl"]).any()
    assert (out["cd"] > 0).all() and (out["cd"] < 0.02).all()
    assert ((out["top_xtr"] > 0) & (out["top_xtr"] <= 1)).all()
    # free transition moves forward on the upper surface as α increases
    assert out["top_xtr"][-1] < out["top_xtr"][0]
    assert np.all(np.diff(out["cl"]) > 0)


@needs_xfoil
def test_unconverged_points_are_nan_never_values():
    # One Newton iteration cannot converge a viscous solution; with the retry pass off,
    # every point must come back NaN with converged False and a warning.
    a = np.radians([2.0, 4.0])
    out = polar({"naca": "2412"}, a, reynolds=1e6, iter=1, retry=False)
    assert not out["converged"].any()
    for k in ("cl", "cd", "cm"):
        assert np.isnan(out[k]).all()
    assert any("did not converge" in w for w in out.warnings)


@needs_xfoil
def test_point_order_is_preserved_and_alpha_rounded():
    a = np.radians([6.0, -2.0, 0.0, 3.0])
    out = polar({"naca": "0012"}, a, reynolds=1e6)
    np.testing.assert_allclose(np.degrees(out["alpha"]), [-2.0, 0.0, 3.0, 6.0], atol=1e-9)
    assert np.all(np.diff(out["cl"]) > 0)


@needs_xfoil
def test_compressibility_raises_lift_at_fixed_alpha():
    # Karman–Tsien correction (XFOIL inviscid): cl(M) > cl(0) at fixed α > α_L0.
    a = [R(3.0)]
    c0 = polar({"naca": "0012"}, a, viscous=False, mach=0.0)["cl"][0]
    c4 = polar({"naca": "0012"}, a, viscous=False, mach=0.4)["cl"][0]
    assert c4 > c0 * 1.05


@needs_xfoil
def test_coordinates_input_and_naca_generator():
    xy = naca_coordinates("0012", npan=160)
    assert xy.shape == (160, 2)
    # Maximum thickness 12 % chord; paneled ordinates sample the maximum to ≲ 0.5 %.
    upper, lower = xy[: 80], xy[80:]
    t = np.interp(0.3, upper[::-1, 0], upper[::-1, 1]) - np.interp(0.3, lower[:, 0], lower[:, 1])
    assert t == pytest.approx(0.12, rel=5e-3)
    a = np.radians([0.0, 4.0])
    o1 = polar({"coordinates": xy}, a, viscous=False)
    o2 = polar({"naca": "0012"}, a, viscous=False)
    # Same ordinates re-paneled by PPAR either way → identical to the output resolution.
    np.testing.assert_allclose(o1["cl"], o2["cl"], atol=2 * CL_RES)
    xy5 = naca_coordinates("23012")
    assert xy5[:, 1].max() > -xy5[:, 1].min()  # positive camber


@needs_xfoil
def test_timeout_and_cancellation(tmp_path):
    heavy = {"alpha": list(np.radians(np.arange(-10, 20.1, 0.25))), "reynolds": 1e5,
             "npan": 360, "iter": 300}
    with pytest.raises(SolverTimeoutError):
        execute(ADAPTER, {"naca": "4412"}, heavy, project_dir=tmp_path,
                limits=RunLimits(timeout_s=0.3))
    tok = CancelToken()
    tok.cancel()
    with pytest.raises(SolverCancelledError):
        execute(ADAPTER, {"naca": "4412"}, heavy, project_dir=tmp_path, cancel=tok)
