"""Cross-method comparison on one wing (VLM vs AeroBuildup vs LiftingLine) — oracle checks.

These are three different models implemented in one package, so agreement is a consistency
check, not validation. Bands are set by the documented model-form differences:
* VLM: inviscid lifting surface (CD = induced only);
* AeroBuildup: NeuralFoil section cl × empirical CL/Cl ratio (Raymer/DATCOM form);
* LiftingLine: horseshoe lifting line with NeuralFoil viscous sections, fixed 2π slope in the
  linear solve.
For a rectangular AR 8 wing these model-form differences in CLα are expected to be within
±12 % (viscous section slopes differ from 2π by up to ~±10 % per test_solvers_neuralfoil, plus
lifting-line vs lifting-surface ≈ 2–5 % at AR 8 per test_solvers_vlm).
"""

from __future__ import annotations

import pytest

pytest.importorskip("aerosandbox", reason="needs `uv sync --extra aero`")

from aero_checks import method_comparison


@pytest.fixture(scope="module")
def cmp():
    return method_comparison(AR=8.0)


@pytest.mark.oracle
def test_lift_slopes_agree_within_model_form_band(cmp):
    v = cmp["asb.vlm"]["CL_alpha"]
    for aid in ("asb.aerobuildup", "asb.liftingline"):
        assert cmp[aid]["CL_alpha"] == pytest.approx(v, rel=0.12), (aid, cmp)


@pytest.mark.oracle
def test_viscous_methods_have_more_drag_than_inviscid_vlm(cmp):
    # VLM CD is induced drag only; the viscous methods add profile drag at the same α.
    for aid in ("asb.aerobuildup", "asb.liftingline"):
        assert cmp[aid]["CD_4deg"] > cmp["asb.vlm"]["CD_4deg"]
