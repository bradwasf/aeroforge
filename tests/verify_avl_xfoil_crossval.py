"""Independent review of the T13 cross-validation claims (AVL ↔ AeroSandbox VLM).

The verifier re-ran ``validation/scripts/cross_validation_aero.py`` and the regenerated
``validation/results/cross-validation-aero.json`` matched the committed file in every
non-timing value. The checks below re-judge the committed results:

* the **pre-registered** comparison rule (fine-level |ASB − AVL| ≤ tol, tolerances from
  ``tests/cross_aero.py`` STAB_TOL/CTRL_TOL, written before the first run), without the
  mesh-uncertainty allowance added after a first look;
* an **independently justified** alternative where the fine-level rule fails: compare the
  Richardson-extrapolated values, admissible only when *both* codes are in the asymptotic range
  (observed order 0.5 ≤ p ≤ 4, monotone);
* a well-posed form of the dropped "refinement changes must shrink" check, for AVL (the code
  under review): the finest level is converged if its last change ≤ tol/4 or, in the asymptotic
  range, its Richardson error ≤ tol/2 (so discretisation cannot consume the comparison
  tolerance). Thresholds fixed before evaluation (E-XV).
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
RESULTS = json.loads((ROOT / "validation/results/cross-validation-aero.json").read_text())


def _rows():
    st = RESULTS["avl_asb"]
    st = list(st.values()) if isinstance(st, dict) else st
    return [(s["case"], k, r) for s in st for k, r in s["rows"].items() if r["asserted"]]


def _richardson(v):
    d1, d2 = v[0] - v[1], v[1] - v[2]
    if d1 == 0 or d2 == 0 or d1 * d2 < 0:
        return math.nan, abs(d2), math.nan
    p = math.log(d1 / d2) / math.log(2.0)
    err = d2 / (2.0**p - 1.0)
    return p, abs(err), v[2] - err


def _asymptotic(p):
    return math.isfinite(p) and 0.5 <= p <= 4.0


D5 = ("defect D5: cross-validation claim overstated — ")
# ("wing_tail", "CL_alpha") was a strict xfail here ("|E| 0.134 > tol 0.102 (2.6 % vs 2 %) under
# the pre-registered rule ..."). It XPASSed once the results were regenerated after #20's final
# adapter merged (1d6e129: |E| 0.0786 <= tol 0.102), and the marker was removed at the merge of
# main (maintainer ruling 1, 2026-12-11).
# Since the asb.vlm default became camber_normals='collocation' (adapter v7, #118) these fail
# the pre-registered rule and its Richardson alternative (tests/test_cross_avl_asb.py
# KNOWN_FAILURES gives the numbers): the control derivatives from the collocation slope at the
# camber kink the harness uses to emulate a control, wing_tail Cl_p by 1e-4 across the tolerance.
STRICT_XFAIL: dict[tuple[str, str], str] = {
    k: D5 + "asb.vlm default camber_normals='collocation' (adapter v7): " + r
    for k, r in {
        ("rectangular", "Cl_delta_aileron"): "pointwise camber slope at the hinge kink (#265)",
        ("tapered_swept", "CL_delta_flap"): "pointwise camber slope at the hinge kink (#265)",
        ("tapered_swept", "Cm_delta_flap"): "pointwise camber slope at the hinge kink (#265)",
        ("wing_tail", "Cl_delta_aileron"): "pointwise camber slope at the hinge kink (#265)",
        ("wing_tail", "Cl_p"): "|E| 0.01481 > tol 0.01475, ASB roll damping unconverged",
    }.items()
}
CONV_XFAIL = {("wing_tail", "x_np_struct"): D5 + "AVL x_np not converged at level 4 (0.798/"
              "0.818/0.836 m, p = 0.14); spanwise study converges near 0.849 m, so the 2e-4 m "
              "agreement with AeroSandbox (itself non-monotone) is coincidental",
              ("wing_tail", "Cl_delta_aileron"): D5 + "AVL Cl_δa Richardson error 0.023 "
              "> tol/2 0.017 at level 4 (first-order hinge-line convergence)"}


def _param(case, k, r, table):
    reason = table.get((case, k))
    marks = [pytest.mark.xfail(strict=True, raises=AssertionError, reason=reason)] if reason else []
    return pytest.param(case, k, r, marks=marks, id=f"{case}-{k}")


@pytest.mark.parametrize("case,quantity,row", [_param(c, k, r, STRICT_XFAIL)
                                               for c, k, r in _rows()])
def test_pre_registered_rule_or_justified_extrapolation(case, quantity, row):
    if abs(row["E"]) <= row["tol"]:
        return
    pa, _, ea = _richardson(row["avl"])
    pb, _, eb = _richardson(row["asb"])
    assert _asymptotic(pa) and _asymptotic(pb), (
        f"fine-level |E| {abs(row['E']):.4g} > tol {row['tol']:.4g} and extrapolation "
        f"inadmissible (p_AVL {pa:.2f}, p_ASB {pb:.2f})")
    assert abs(eb - ea) <= row["tol"], f"extrapolated |E| {abs(eb - ea):.4g} > {row['tol']:.4g}"


@pytest.mark.parametrize("case,quantity,row", [_param(c, k, r, CONV_XFAIL)
                                               for c, k, r in _rows()])
def test_avl_finest_level_is_converged(case, quantity, row):
    v, tol = row["avl"], row["tol"]
    p, err, _ = _richardson(v)
    assert abs(v[1] - v[2]) <= tol / 4 or (_asymptotic(p) and err <= tol / 2), (
        f"last change {abs(v[1] - v[2]):.3g}, p {p:.2f}, Richardson error {err:.3g}, "
        f"tol {tol:.3g}")


@pytest.mark.oracle
@pytest.mark.slow
def test_rectangular_study_reproduces_committed_results():
    # Reproducibility of the committed numbers (verifier re-ran all three cases manually):
    # AVL and AeroSandbox values at every level equal to 1e-9 relative.
    pytest.importorskip("aerosandbox")
    import cross_aero as ca

    from aeroforge.solvers.aero.avl import AvlAdapter

    if not AvlAdapter().detect().available:
        pytest.skip("AVL binary not built")
    new = ca.run_study("rectangular")
    st = RESULTS["avl_asb"]
    old = next(s for s in (st.values() if isinstance(st, dict) else st)
               if s["case"] == "rectangular")
    for k, r in old["rows"].items():
        for code in ("avl", "asb"):
            for a, b in zip(r[code], new["rows"][k][code], strict=True):
                assert b == pytest.approx(a, rel=1e-9, abs=1e-12), (k, code)


@pytest.mark.slow
def test_wing_tail_xnp_converges_only_with_fine_wing_strips():
    # Verifier's spanwise study (evidence for D3/D5): refining only the wing's strips (tail
    # 24, nchord 8) moves x_np 0.798 → 0.849 m; the change from 96 to 192 strips is ≤ 5 mm
    # while the adapter default (24 strips) is > 25 mm (≈ 2 % c̄) short of the 192-strip value.
    import math as m

    from aero_canonical import conventional

    from aeroforge.solvers import execute
    from aeroforge.solvers.aero._asb import FlightCondition
    from aeroforge.solvers.aero.avl import AvlAdapter

    if not AvlAdapter().detect().available:
        pytest.skip("AVL binary not built")
    ac = conventional()
    xnp = {}
    for ns in (24, 96, 192):
        o = execute(AvlAdapter(), ac, {
            "conditions": [FlightCondition(velocity=30.0, alpha=m.radians(2.0))], "mach": 0.0,
            "derivatives": True, "strips": False, "hinge_moments": False,
            "options": {"nchord": 8, "nspan": 24, "nspan_by_surface": {"wing": ns}}})
        xnp[ns] = float(o["x_np_struct"][0])
    assert abs(xnp[192] - xnp[96]) <= 0.005
    assert xnp[192] - xnp[24] > 0.025
