"""#62 item 3: XFOIL non-convergence is a typed failure, never a value; the finer continuation
retry recovers what standard sequential α continuation recovers and changes nothing that had
converged.

Evidence (A/B over every benchmark polar, validation/scripts/aero62_xfoil_ab.py, data in
``validation/reports/aero62-xfoil-ab.json``, docs/modules/avl-xfoil.md #62): of 16 failures
with the old single 0.25° retry, the 0.1° retry recovers Ladson free transition Re 11.9e6 at α 10.4° (an isolated failure: XFOIL's
own c_l maximum is at 19.75°); the 15 grit-80 failures stay failures, all beyond XFOIL's own
c_l maximum (14.25° / 14.0° / 13.75° at Re 2 / 3.99 / 5.95 M in a dense 0.25° continuation),
and every point that converged before is bit-identical.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pytest

from aeroforge.solvers import execute
from aeroforge.solvers.aero.xfoil import (
    FLAG_NOT_CONVERGED,
    NONCONVERGENCE_CLASSES,
    XfoilAdapter,
    classify_nonconvergence,
)
from aeroforge.solvers.base import SolverInputError

ROOT = Path(__file__).resolve().parents[1]
ADAPTER = XfoilAdapter()
needs_xfoil = pytest.mark.skipif(not ADAPTER.detect().available,
                                 reason="XFOIL binary not built: run scripts/build_xfoil.sh")


# ------------------------------------------------------------------ classification (pure)
def test_converged_points_have_no_class():
    a = np.array([0.0, 2.0, 4.0])
    assert classify_nonconvergence(a, np.array([0.0, 0.2, 0.4]),
                                   np.ones(3, bool)).tolist() == ["", "", ""]


def test_isolated_failure_has_converged_neighbours_on_both_sides():
    a = np.array([0.0, 2.0, 4.0, 6.0, 8.0])
    cl = np.array([0.0, 0.22, np.nan, 0.66, 0.88])
    conv = np.array([True, True, False, True, True])
    assert classify_nonconvergence(a, cl, conv)[2] == "isolated"


def test_failure_after_the_cl_maximum_is_post_cl_max_on_both_branches():
    a = np.array([-16.0, -14.0, -12.0, -8.0, 0.0, 8.0, 12.0, 14.0, 16.0])
    cl = np.array([np.nan, -1.05, -1.10, -0.85, 0.0, 0.85, 1.10, 1.05, np.nan])
    conv = np.isfinite(cl)
    got = classify_nonconvergence(a, cl, conv)
    assert got[0] == "post_cl_max" and got[-1] == "post_cl_max"


def test_failure_while_cl_still_grows_is_beyond_the_converged_range():
    a = np.array([0.0, 4.0, 8.0, 12.0, 14.0, 16.0])
    cl = np.array([0.0, 0.44, 0.86, 1.2, np.nan, np.nan])
    conv = np.isfinite(cl)
    got = classify_nonconvergence(a, cl, conv)
    assert got.tolist() == ["", "", "", "", "beyond_converged_range", "beyond_converged_range"]
    assert set(got[~conv]) <= set(NONCONVERGENCE_CLASSES)


def test_branches_split_at_the_angle_closest_to_zero():
    # α₀ = 1: the failure at −3 is on the negative branch, whose only converged point is −1
    a = np.array([-3.0, -1.0, 1.0, 3.0])
    cl = np.array([np.nan, -0.1, 0.1, 0.3])
    got = classify_nonconvergence(a, cl, np.isfinite(cl))
    assert got[0] == "beyond_converged_range"


# ------------------------------------------------------------------ settings
@needs_xfoil
@pytest.mark.parametrize("bad", [{"retry_step_deg": 0.0}, {"retry_fine_step_deg": -0.1}])
def test_retry_steps_are_validated(bad):
    with pytest.raises(SolverInputError, match="retry"):
        ADAPTER.translate({"naca": "0012"}, {"alpha": [0.0], "reynolds": 1e6, **bad})


# ------------------------------------------------------------------ live
def _ladson(dataset: str):
    case = json.loads((ROOT / "validation/benchmarks/cases/"
                       "ladson1988.naca0012.m015.free.json").read_text("utf-8"))
    (ds,) = [d for d in case["measurements"] if d["id"] == dataset]
    cols = {q["quantity"]: i for i, q in enumerate(ds["columns"])}
    a = np.array([r[cols["alpha"]] for r in ds["rows"]], float)
    cond = ds["conditions"]
    return a, {"alpha": np.radians(a), "reynolds": cond["reynolds"],
               "mach": cond.get("mach", 0.0), "n_crit": 9.0}


@needs_xfoil
def test_fine_retry_recovers_the_isolated_point_and_changes_no_converged_point():
    a, st = _ladson("table-I.re-11.90e6")
    old = execute(ADAPTER, {"naca": "0012"}, {**st, "retry_fine_step_deg": 0.0})
    new = execute(ADAPTER, {"naca": "0012"}, st)
    oc, nc = np.asarray(old["converged"]), np.asarray(new["converged"])
    i = int(np.argmin(np.abs(a - 10.4)))
    assert not oc[i] and nc[i] and bool(new["retried"][i])
    assert np.asarray(old["nonconvergence"])[i] == "isolated"
    assert np.all(nc[oc])
    for k in ("cl", "cd", "cdp", "cm", "top_xtr", "bot_xtr"):
        assert np.array_equal(np.asarray(old[k])[oc], np.asarray(new[k])[oc]), k
    # regression pin of the measured recovered point (XFOIL 6.99, this build): it continues the
    # converged neighbours' lift curve (c_l between those at 8.1° and 12.3°)
    assert float(new["cl"][i]) == pytest.approx(1.1809, abs=2e-4)
    lo, hi = int(np.argmin(np.abs(a - 8.11))), int(np.argmin(np.abs(a - 12.3)))
    assert float(new["cl"][lo]) < float(new["cl"][i]) < float(new["cl"][hi])
    assert FLAG_NOT_CONVERGED in {f.code for f in old.flags}
    assert FLAG_NOT_CONVERGED not in {f.code for f in new.flags}


@needs_xfoil
def test_failure_beyond_xfoils_stall_is_typed_not_a_value():
    # NACA 0012, Re 2e6, trips at 5 % chord (grit-80 conditions): XFOIL's own c_l maximum is
    # near 14° in a dense continuation; 17° and 19° fail and are reported as typed failures
    alphas = np.array([0.0, 4.0, 8.0, 12.0, 17.0, 19.0])
    o = execute(ADAPTER, {"naca": "0012"},
                {"alpha": np.radians(alphas), "reynolds": 2e6, "mach": 0.15, "n_crit": 9.0,
                 "xtr_upper": 0.05, "xtr_lower": 0.05,
                 "retry": False})  # the retry ladder cannot pass XFOIL's own stall (A/B above)
    conv = np.asarray(o["converged"])
    assert conv[:4].all() and not conv[4:].any()
    for k in ("cl", "cd", "cm"):
        assert np.all(np.isnan(np.asarray(o[k])[~conv]))
    cls = np.asarray(o["nonconvergence"])
    assert all(c in NONCONVERGENCE_CLASSES for c in cls[~conv])
    assert all(c == "" for c in cls[conv])
    (f,) = [f for f in o.flags if f.code == FLAG_NOT_CONVERGED]
    assert f.status == "unconverged" and "17" in f.message and math.isfinite(float(o["cl"][3]))
