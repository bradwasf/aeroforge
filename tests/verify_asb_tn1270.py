"""AeroSandbox wing adapters against the NACA TN 1270 wings (Neely et al. 1947, Table II).

Seven tapered NACA 44-series wings (aspect ratio 8–12, taper 2.5/3.5), smooth models, at their
test Reynolds numbers and M 0.15 (the scorer's conditions, validation/benchmarks/score.py).
Tolerances are the acceptance tolerances written for AVL before its first score
(docs/modules/benchmarks.md, "AVL scoring and acceptance tolerances"): CL_α 10 % of the measured
value, α_L0 0.5°, C_m(L=0) 0.025, dC_m/dC_L 0.03. A quantity passes when all seven wings are
within. Failures are kept as strict xfails with the measured shortfall in the reason.
"""

from __future__ import annotations

import functools

import numpy as np
import pytest

pytest.importorskip("aerosandbox", reason="needs `uv sync --extra aero`")

import _verify_asb_helpers as vc

CASES = vc.tn1270_cases()
IDS = [c["id"].removeprefix("neely1947.") for c in CASES]
QUANTITIES = tuple(vc.TN1270_TOL)
#: Sweep for the viscous adapters (the scorer's): CD_min, CL_max and (L/D)max need the full range.
VISCOUS_ALPHAS = np.arange(-6.0, 22.0 + 1e-9, 1.0)
VLM_REFINED = {"spanwise_resolution": 10, "chordwise_resolution": 40}


@functools.cache
def _vlm(case_id: str, chordwise: int | None,
         normals: str | None = None) -> tuple[dict[str, float], list[str]]:
    case = next(c for c in CASES if c["id"] == case_id)
    opts = None if chordwise is None else {"spanwise_resolution": 10,
                                           "chordwise_resolution": chordwise}
    if normals is not None:
        opts = {**(opts or {}), "camber_normals": normals}
    o = vc.wing_run("asb.vlm", case, vc.FIT_ALPHAS, opts)
    q = vc.wing_quantities(vc.FIT_ALPHAS, o["CL"], o["Cm"])
    return q, [f.code for f in o.flags]


@functools.cache
def _viscous(adapter_id: str, case_id: str) -> dict[str, float]:
    case = next(c for c in CASES if c["id"] == case_id)
    o = vc.wing_run(adapter_id, case, VISCOUS_ALPHAS)
    return vc.wing_quantities(VISCOUS_ALPHAS, o["CL"], o["Cm"], o["CD"])


def _table(pred: dict[str, dict[str, float]], quantity: str) -> list[tuple]:
    rows = []
    for c in CASES:
        m = vc.tn1270_measured(c)[quantity]
        ok, err, tol = vc.within(quantity, pred[c["id"]][quantity], m)
        rows.append((c["id"], m, pred[c["id"]][quantity], err, tol, ok))
    return rows


def _assert_all_within(rows: list[tuple]) -> None:
    bad = [(cid, round(err, 5), round(tol, 5)) for cid, _m, _p, err, tol, ok in rows if not ok]
    assert not bad, f"{len(bad)}/{len(rows)} wings outside tolerance: {bad}"


def test_seven_tn1270_wings_are_scored():
    assert len(CASES) == 7
    for c in CASES:
        assert set(QUANTITIES) <= set(vc.tn1270_measured(c))


# ---- asb.vlm ----------------------------------------------------------------------------------

#: Default-lattice α_L0 (10 chordwise panels). Under AeroSandbox's camber_normals='panel_mean'
#: (the default before adapter v7) it was outside 0.5° on 6/7 wings from the first-order
#: chordwise camber error (#118); with the default 'collocation' it is outside on one wing,
#: and that error is not discretisation (checked below).
VLM_DEFAULT_XFAIL = {
    "alpha_L0": "asb.vlm default lattice (10 chordwise panels, camber_normals='collocation'): "
                "alpha_L0 within 0.5 deg on 6/7 TN 1270 wings (2.5-8-44.16 +0.537 deg; 40 "
                "panels +0.534 deg)",
}


@pytest.mark.oracle
@pytest.mark.parametrize("quantity", QUANTITIES)
def test_vlm_default_lattice_vs_tn1270(quantity, request):
    if quantity in VLM_DEFAULT_XFAIL:
        request.applymarker(pytest.mark.xfail(strict=True, reason=VLM_DEFAULT_XFAIL[quantity]))
    pred = {c["id"]: _vlm(c["id"], None)[0] for c in CASES}
    _assert_all_within(_table(pred, quantity))


#: With 40 chordwise panels α_L0 is still outside 0.5° on 2.5-8-44.16 (+0.534° with the default
#: collocation normals; +0.63° and 3.5-10-44.18.4 +0.53° with panel_mean, adapter v6). The
#: remaining error follows the unstated twist distribution: the scorer and the canonical model
#: use twist linear in span, AVL's two-section loft a smaller effective washout; on the
#: linear-twist geometry AVL gives the same α_L0 shift.
VLM_C40_XFAIL = {
    "alpha_L0": "asb.vlm chordwise 40: alpha_L0 within 0.5 deg on 6/7 TN 1270 wings (2.5-8-44.16 "
                "+0.534 deg) with twist linear in span; TN 1270 does not state the twist "
                "distribution",
}


@pytest.mark.oracle
@pytest.mark.slow
@pytest.mark.parametrize("quantity", QUANTITIES)
def test_vlm_chordwise_40_vs_tn1270(quantity, request):
    if quantity in VLM_C40_XFAIL:
        request.applymarker(pytest.mark.xfail(strict=True, reason=VLM_C40_XFAIL[quantity]))
    pred = {c["id"]: _vlm(c["id"], VLM_REFINED["chordwise_resolution"])[0] for c in CASES}
    _assert_all_within(_table(pred, quantity))


@functools.cache
def _vlm_canonical(case_id: str) -> dict[str, float]:
    case = next(c for c in CASES if c["id"] == case_id)
    o = vc.wing_run("asb.vlm", case, vc.FIT_ALPHAS, VLM_REFINED, canonical=True)
    return vc.wing_quantities(vc.FIT_ALPHAS, o["CL"], o["Cm"])


@pytest.mark.oracle
@pytest.mark.slow
@pytest.mark.parametrize("quantity", QUANTITIES)
def test_vlm_chordwise_40_canonical_model_vs_tn1270(quantity, request):
    """Same, through the canonical-model path on the two-section aircraft AVL is scored on."""
    if quantity in VLM_C40_XFAIL:
        request.applymarker(pytest.mark.xfail(strict=True, reason=VLM_C40_XFAIL[quantity]))
    pred = {c["id"]: _vlm_canonical(c["id"]) for c in CASES}
    _assert_all_within(_table(pred, quantity))


@pytest.mark.oracle
def test_vlm_panel_mean_flags_the_camber_error_where_alpha_l0_fails():
    """Under camber_normals='panel_mean' (AeroSandbox's rule) a default-lattice α_L0 outside
    tolerance must not be silent: the run carries the adapter's camber-discretisation flag."""
    silent = []
    for c in CASES:
        q, flags = _vlm(c["id"], None, "panel_mean")
        ok, err, _ = vc.within("alpha_L0", q["alpha_L0"], vc.tn1270_measured(c)["alpha_L0"])
        if not ok and "asb.vlm_camber_discretisation" not in flags:
            silent.append((c["id"], round(err, 3), flags))
    assert not silent, silent


@pytest.mark.oracle
@pytest.mark.slow
def test_vlm_default_lattice_alpha_l0_failures_are_not_discretisation():
    """With the default camber_normals='collocation' (adapter v7) a default-lattice α_L0
    outside tolerance carries no camber flag, and it must not be a discretisation error:
    refining 10 → 40 chordwise panels moves it by less than 0.05° (measured 0.003° on
    2.5-8-44.16, the one wing outside)."""
    moved = []
    for c in CASES:
        q, flags = _vlm(c["id"], None)
        ok, err, _ = vc.within("alpha_L0", q["alpha_L0"], vc.tn1270_measured(c)["alpha_L0"])
        assert "asb.vlm_camber_discretisation" not in flags, (c["id"], flags)
        if not ok:
            d = _vlm(c["id"], VLM_REFINED["chordwise_resolution"])[0]["alpha_L0"] - q["alpha_L0"]
            if abs(d) >= 0.05:
                moved.append((c["id"], round(err, 3), round(d, 4)))
    assert not moved, moved


# ---- asb.aerobuildup / asb.liftingline ---------------------------------------------------------

#: Failures of the first run, as strict xfails (tolerances unchanged).
VISCOUS_XFAIL: dict[tuple[str, str], str] = {
    ("asb.aerobuildup", "CL_alpha"): "AeroBuildup CL_alpha within 10 % on 5/7 TN 1270 wings; "
                                     "over-predicted on all 7 (+8.2 ... +10.3 %)",
    ("asb.aerobuildup", "alpha_L0"): "AeroBuildup alpha_L0 within 0.5 deg on 5/7 TN 1270 wings "
                                     "(2.5-8-44.24 -1.05, 3.5-8-44.14.7 -0.64 deg)",
    ("asb.liftingline", "CL_alpha"): "LiftingLine CL_alpha within 10 % on 4/7 TN 1270 wings; "
                                     "over-predicted on all 7 (+8.1 ... +11.3 %)",
    ("asb.liftingline", "alpha_L0"): "LiftingLine alpha_L0 within 0.5 deg on 6/7 TN 1270 wings "
                                     "(2.5-8-44.16 +0.51 deg)",
}


@pytest.mark.oracle
@pytest.mark.parametrize("quantity", QUANTITIES)
@pytest.mark.parametrize("adapter_id", ["asb.aerobuildup", "asb.liftingline"])
def test_viscous_adapters_vs_tn1270(adapter_id, quantity, request):
    if (adapter_id, quantity) in VISCOUS_XFAIL:
        request.applymarker(pytest.mark.xfail(strict=True,
                                              reason=VISCOUS_XFAIL[(adapter_id, quantity)]))
    pred = {c["id"]: _viscous(adapter_id, c["id"]) for c in CASES}
    _assert_all_within(_table(pred, quantity))
