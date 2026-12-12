"""Round-2 independent re-check of the AVL lattice-refinement study (D3, PR #34).

Expectations R2-4 in validation/reports/avl-xfoil-verification.md §14.1, written before
these ran. Reference values are finer AVL lattices run here (not the implementer's numbers),
except the core-free x_np values 0.8496/0.8499/0.8499 m, which are the implementer's claim
under test.
"""

from __future__ import annotations

import itertools
import math

import numpy as np
import pytest
from aero_canonical import conventional, rectangular_wing, tapered_swept_wing

from aeroforge.solvers import execute
from aeroforge.solvers.aero._asb import FlightCondition
from aeroforge.solvers.aero.avl import AvlAdapter, lattice_error

R = math.radians
ADAPTER = AvlAdapter()
HAVE_AVL = ADAPTER.detect().available
pytestmark = [pytest.mark.skipif(not HAVE_AVL, reason="AVL binary not built: run "
                                 "scripts/build_avl.sh"), pytest.mark.slow]
COND = [FlightCondition(velocity=30.0, alpha=R(2.0))]


def run(ac, options, convergence=True, mach=0.0):
    return execute(ADAPTER, ac, {"conditions": COND, "mach": mach, "derivatives": True,
                                 "strips": False, "hinge_moments": True,
                                 "convergence": convergence, "options": options})


def _scalars(o):
    return [k for k in o.values if f"{k}_num_err" in o.values]


def _tol(k, f, cbar):
    return 0.01 * cbar if k.startswith("x_np") else max(0.01 * abs(f), 1e-4)


def estimator_table(ac):
    """(quantity, value, estimate, true error vs the 24 × 96 lattice, tol, flagged unconverged)
    for the default 12 × 24 lattice with the adapter's study."""
    o = run(ac, {"nchord": 12, "nspan": 24})
    ref = run(ac, {"nchord": 24, "nspan": 96}, convergence=False)
    flagged = set()
    for f in o.flags:
        if f.code == "avl.lattice_unconverged":
            flagged |= set(f.quantities)
    cbar = ac.geometry.reference.chord
    rows = []
    for k in _scalars(o):
        f, fr = float(o[k][0]), float(ref[k][0])
        rows.append((k, f, float(o[f"{k}_num_err"][0]), abs(f - fr), _tol(k, f, cbar),
                     k in flagged))
    return rows


@pytest.fixture(scope="module")
def single_wing_tables():
    return {"rectangular": estimator_table(rectangular_wing(aileron=True)),
            "tapered_swept": estimator_table(tapered_swept_wing())}


@pytest.mark.parametrize("case", ["rectangular", "tapered_swept"])
def test_no_false_converged_flag_on_single_wings(single_wing_tables, case):
    # R2-4: every quantity the study does not flag must be within its tolerance of the
    # 24 × 96 reference.
    bad = [(k, f, est, true, tol) for k, f, est, true, tol, fl in single_wing_tables[case]
           if not fl and true > tol]
    assert not bad, bad


_D9 = ("defect D9 (known limitation, issue #39 "
       "https://github.com/bradwasf/aeroforge/issues/39): <q>_num_err is an indicator, "
       "not a bound (num_err_kind). Since 6697780 (never better than first order) the "
       "tapered wing has 17 of 22 measurable quantities within [0.5, 5]x, worst CY_r 0.18x, "
       "CDi 0.19x, Cl_r 0.27x: chordwise and spanwise errors cancel in the coupled study "
       "step (round 1: 11 of 22, worst 0.012x). #39 round 2 (pre-registered 8bd1ddb, "
       "validation/reports/aero62r2-d9-eval.json): no per-direction, signed or envelope "
       "estimator meets the selection rule on these wings plus seven held-out TN 1270 wings, "
       "where E1 underestimates CL_alpha by up to 70x (0.014x; true error 5.7e-4 /rad, "
       "1.1e-4 relative, on 2.5-12-44.24)")


@pytest.mark.parametrize("case", ["rectangular", pytest.param("tapered_swept", marks=[
    pytest.mark.xfail(strict=True, raises=AssertionError, reason=_D9)])])
def test_estimate_to_true_error_ratio_on_single_wings(single_wing_tables, case):
    # R2-4: where the true error exceeds 1e-4·|f| (and 1e-9), the finite estimates lie within
    # [0.5, 5] × the true error for ≥ 80 % of the quantities.
    rows = [(k, est / true) for k, f, est, true, tol, fl in single_wing_tables[case]
            if true > max(1e-4 * abs(f), 1e-9) and np.isfinite(est)]
    assert len(rows) >= 5, rows
    ok = [r for r in rows if 0.5 <= r[1] <= 5.0]
    assert len(ok) >= 0.8 * len(rows), sorted(rows, key=lambda r: r[1])


def test_wing_tail_default_core_is_flagged():
    # R2-4: x_np, CL_α and Cm_q flagged unconverged on the default lattice and core.
    o = run(conventional(), {"nchord": 12, "nspan": 24})
    flagged = {q for f in o.flags if f.code == "avl.lattice_unconverged" for q in f.quantities}
    assert {"x_np_struct", "CL_alpha", "Cm_q"} <= flagged, flagged
    assert not bool(o["lattice_converged"][0])


def xnp_wing_refinement(mach=0.0, strips=(24, 48, 96, 192)):
    """x_np [m] with only the wing's spanwise strips refined (tail and fin 24, nchord 8)."""
    return [float(run(conventional(), {"nchord": 8, "nspan": 24,
                                       "nspan_by_surface": {"wing": n}},
                      convergence=False, mach=mach)["x_np_struct"][0]) for n in strips]


def test_default_core_x_np_converges_to_the_core_free_limit():
    # R2-4: gap to 0.8499 m shrinks monotonically; 3-point Richardson limit of the three
    # finest within 0.003 m of 0.8499 m (core-free value claimed at Mach 0).
    x = xnp_wing_refinement()
    gaps = [0.8499 - v for v in x]
    assert all(g1 > g2 for g1, g2 in itertools.pairwise(gaps)), x
    d1, d2 = x[-2] - x[-3], x[-1] - x[-2]
    p = math.log2(d1 / d2)
    lim = x[-1] + d2 / (2.0**p - 1.0)
    assert abs(lim - 0.8499) <= 0.003, (x, p, lim)


def test_core_free_x_np_is_lattice_independent_and_flagged_converged():
    # R2-4: vortex_core (0, 1e-4), Mach 0, levels 4 × 12, 8 × 24, 16 × 48: x_np 0.8496 /
    # 0.8499 / 0.8499 m ± 1e-4; at 16 × 48 the study flags x_np, CL_α, Cm_q converged.
    xs = [float(run(conventional(), {"nchord": 4 * k, "nspan": 12 * k,
                                     "vortex_core": (0.0, 1e-4)},
                    convergence=False)["x_np_struct"][0]) for k in (1, 2, 4)]
    assert np.allclose(xs, [0.8496, 0.8499, 0.8499], atol=1e-4), xs
    o = run(conventional(), {"nchord": 16, "nspan": 48, "vortex_core": (0.0, 1e-4)})
    flagged = {q for f in o.flags if f.code == "avl.lattice_unconverged" for q in f.quantities}
    assert not ({"x_np_struct", "CL_alpha", "Cm_q"} & flagged), flagged


_D10 = ("defect D10: lattice_error applies its round-off exemption only to non-monotone "
        "sequences, so a quantity that vanishes by symmetry with monotone round-off (|d| ~ "
        "1e-16) gets an order < 0.5, error NaN and an 'unconverged' flag, contrary to its "
        "docstring ('e.g. a quantity that vanishes by symmetry')")


def test_round_off_sequences_count_as_converged_whatever_their_order():
    # Sequence measured on the rectangular wing (CL_delta_aileron, zero by symmetry):
    # changes 5e-17 and 2e-16 are round-off (≤ 1e-10·(1 + |f4|)) and must count as converged
    # with error = the larger change (lattice_error docstring).
    err, _, ok = lattice_error(np.array([-9.93589e-17]), np.array([-4.98827e-17]),
                               np.array([1.49323e-16]), np.array([1e-4]))
    assert bool(ok[0]) and float(err[0]) <= 1e-15


def test_symmetric_zeros_are_not_flagged_unconverged():
    # wing + tail, core-free 16 × 48, α = 2°, β = 0: Cl, CL_β, Cm_β, CL_r, Cm_r vanish by
    # symmetry and must not appear among the unconverged quantities.
    o = run(conventional(), {"nchord": 16, "nspan": 48, "vortex_core": (0.0, 1e-4)})
    flagged = {q for f in o.flags if f.code == "avl.lattice_unconverged" for q in f.quantities}
    zeros = {"Cl", "CL_beta", "Cm_beta", "CL_r", "Cm_r"}
    for k in zeros:
        assert abs(float(o[k][0])) < 1e-12, k
    assert not (zeros & flagged), sorted(zeros & flagged)
