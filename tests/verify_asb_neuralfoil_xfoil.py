"""NeuralFoil 0.3.3 against XFOIL 6.99 on an extended grid, and against NASA TM-4074 relative to
XFOIL.

1. Extended grid (disjoint from tests/test_cross_xfoil_neuralfoil.py): NACA 0006, 0018, 2415,
   4418, 6409, 23015 at Re 2e5, 5e5, 1e6, 6e6 (Mach 0, N_crit 9, free transition; both codes on
   the same XFOIL-generated ordinates). Quantities and tolerances are those of the existing
   comparison (tests/cross_aero.py ``NF_TOL``: 3 × NeuralFoil's published test-set MAE vs XFoil,
   propagated): cl_α ±0.745 /rad, α_L0 ±0.356°, mean cm_c/4 ±0.006 over −2…4°, cd at
   cl = 0.2/0.4/0.6 ±7.5 %. Cells outside are strict xfails naming the failed metric. Two cells
   whose XFOIL run timed out are skipped (no reference); any other timeout fails. cd is compared
   only where both codes reach the cl targets inside their attached branches; the set of those
   cells is asserted.
2. NACA 0012, Ladson (NASA TM-4074) Tables I (free transition, Re 2.0–18.9 M) and IX (0.05c
   trip, Re 2.0–5.95 M), M 0.15, pre-stall points: NeuralFoil's RMS error against the measured
   cl, cm_c/4 and ln cd must not exceed XFOIL's by more than 3 × the published MAE
   (cl 0.039, cm 0.006, ln cd 0.072). NeuralFoil is a learned XFoil surrogate, so this asks that
   it keeps its reference implementation's agreement with experiment.
3. Same data, every pre-stall point: NeuralFoil needs no XFOIL convergence, so its RMS error over
   all pre-stall points is held to XFOIL's RMS error over XFOIL's converged pre-stall points
   + 3 × the published MAE. The paired comparison in 2 leaves out the points where XFOIL fails,
   which in the tripped case are the highest angles.
"""

from __future__ import annotations

import functools

import pytest

pytest.importorskip("neuralfoil", reason="needs `uv sync --extra aero`")

import _verify_asb_helpers as vc
import cross_aero as ca

from aeroforge.solvers.aero.xfoil import XfoilAdapter

HAVE_XFOIL = XfoilAdapter().detect().available
pytestmark = [pytest.mark.oracle,
              pytest.mark.skipif(not HAVE_XFOIL, reason="XFOIL binary not built: run "
                                 "scripts/build_xfoil.sh (installs .tools/bin/xfoil)")]

#: (airfoil, Re) cells outside tolerance on the first run, with the failed metrics; tolerances
#: unchanged. Filled from the first run only.
EXT_XFAIL: dict[tuple[str, float], str] = {}
#: Cells whose XFOIL run exceeded the adapter's 600 s timeout in the recorded run.
XFOIL_TIMEOUT = {("6409", 2e5), ("0006", 1e6)}
#: Cells where cd is compared at cl 0.2/0.4/0.6 (both codes reach the targets inside their
#: attached branches).
CD_COMPARED = {("0006", 6e6), ("0018", 6e6), ("6409", 6e6),
               *(("2415", r) for r in vc.EXT_REYNOLDS), *(("4418", r) for r in vc.EXT_REYNOLDS),
               ("23015", 5e5), ("23015", 1e6), ("23015", 6e6)}


@pytest.mark.slow
@pytest.mark.parametrize("re", vc.EXT_REYNOLDS)
@pytest.mark.parametrize("des", vc.EXT_AIRFOILS)
def test_neuralfoil_agrees_with_xfoil_extended_grid(des, re, request):
    if (des, re) in XFOIL_TIMEOUT:
        pytest.skip(f"XFOIL reference unavailable for NACA {des} at Re {re:g}: timed out "
                    "(600 s) in the recorded run")
    if (des, re) in EXT_XFAIL:
        request.applymarker(pytest.mark.xfail(strict=True, reason=EXT_XFAIL[(des, re)]))
    r = ca.compare_polars(des, re)  # any other XFOIL timeout fails
    bad = {k: (r["xfoil"], r["neuralfoil"]) for k, ok in r["checks"].items() if not ok}
    assert not bad, sorted(bad)
    cd = sorted(k for k in r["checks"] if k.startswith("cd@"))
    assert cd == (["cd@cl=0.2", "cd@cl=0.4", "cd@cl=0.6"] if (des, re) in CD_COMPARED else []), cd
    assert r["xfoil"]["n_points"] + len(r["xfoil_unconverged_deg"]) == r["xfoil"]["n_requested"]


@functools.cache
def _ladson(case_id: str) -> tuple[list[dict], list[dict]]:
    case = next(c for c in vc.ladson_cases() if c["id"] == case_id)
    return vc.polar_points("neuralfoil", case), vc.polar_points("xfoil", case)


LADSON = [c["id"] for c in vc.ladson_cases()]


#: First-run failures (criterion unchanged). Free transition, cm: RMS 0.0244 vs XFOIL 0.0040.
#: The difference sits at alpha >= 12 deg, Re >= 6e6, where AeroSandbox's post-stall blend (the
#: adapter default) turns cm nose-down; the adapter flags those points
#: (neuralfoil.post_stall_blend, tests/verify_asb_neuralfoil_flags.py).
LADSON_XFAIL = {
    ("ladson1988.naca0012.m015.free", "cm_c4"):
        "NeuralFoil cm_c/4 RMS 0.0244 vs XFOIL 0.0040 against TM-4074 Table I (margin 0.006); "
        "from AeroSandbox's post-stall blend near stall",
    # Since #235 XFOIL also converges Re 3.99e6 at 15.27, 16.15 and 17.26 deg (its boundary
    # layer no longer stays NaN after the divergence at 14.25-14.75 deg), so the paired check
    # compares 39 points instead of 36. On the 36 it passed (0.0060 vs 0.0023 + 0.006).
    ("ladson1988.naca0012.m015.grit80", "cm_c4"):
        "NeuralFoil cm_c/4 RMS 0.0124 vs XFOIL 0.0030 on the 39 points both predict, against "
        "TM-4074 Table IX (margin 0.006). The excess is at Re 3.99e6, 15.3-17.3 deg: measured "
        "+0.020/+0.023/+0.027, XFOIL +0.024/+0.031/+0.036, NeuralFoil -0.003/-0.009/-0.029 "
        "(AeroSandbox's post-stall blend)",
}


@pytest.mark.slow
@pytest.mark.parametrize("quantity", ["cl", "cm_c4", "cd"])
@pytest.mark.parametrize("case_id", LADSON)
def test_neuralfoil_keeps_xfoils_agreement_with_tm4074(case_id, quantity, request):
    if (case_id, quantity) in LADSON_XFAIL:
        request.applymarker(pytest.mark.xfail(strict=True,
                                              reason=LADSON_XFAIL[(case_id, quantity)]))
    nf, xf = _ladson(case_id)
    r = vc.paired_rms(nf, xf, quantity)
    # most pre-stall points must be compared (XFOIL failures are the only exclusions)
    assert r["n"] >= 0.8 * r["n_nf_pre_stall"], r
    assert r["rms_nf"] <= r["rms_xfoil"] + 3 * vc.NF_MAE[quantity], r


#: First-run failures of the all-points check (criterion unchanged from 2). On the points the
#: post-stall blend moves (flagged neuralfoil.post_stall_blend) cm RMS is 0.049 (free, 20 points)
#: and 0.033 (grit80, 10 points); on the others 0.0063 and 0.0056.
ALL_POINTS_XFAIL: dict[tuple[str, str], str] = {
    ("ladson1988.naca0012.m015.free", "cm_c4"):
        "NeuralFoil cm_c/4 RMS 0.0244 over all 85 pre-stall points vs XFOIL 0.0040 against "
        "TM-4074 Table I (margin 0.006); from AeroSandbox's post-stall blend near stall",
    ("ladson1988.naca0012.m015.grit80", "cm_c4"):
        "NeuralFoil cm_c/4 RMS 0.0163 over all 45 pre-stall points vs XFOIL 0.0030 on its 39 "
        "converged points against TM-4074 Table IX (margin 0.006); from AeroSandbox's post-stall "
        "blend (RMS 0.033 on the 10 points it moves); the paired check leaves out the 6 points "
        "where XFOIL does not converge",
}


@pytest.mark.slow
@pytest.mark.parametrize("quantity", ["cl", "cm_c4", "cd"])
@pytest.mark.parametrize("case_id", LADSON)
def test_neuralfoil_tm4074_error_over_all_pre_stall_points(case_id, quantity, request):
    if (case_id, quantity) in ALL_POINTS_XFAIL:
        request.applymarker(pytest.mark.xfail(strict=True,
                                              reason=ALL_POINTS_XFAIL[(case_id, quantity)]))
    nf, xf = _ladson(case_id)
    r = vc.all_points_rms(nf, xf, quantity)
    assert r["n_nf"] == r["n_nf_pre_stall"], r  # NeuralFoil finite on every pre-stall point
    assert r["rms_nf_all"] <= r["rms_xfoil"] + 3 * vc.NF_MAE[quantity], r
