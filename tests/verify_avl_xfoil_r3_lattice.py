"""Round-3 re-check of the lattice study: D10 round-off floor, D9 indicator relabelling.

Expectations R3-3 and R3-5 were written before these checks ran. Reference numbers for D9 are
the implementer's table, reproduced here
with this worktree's AVL build; the tolerance (1 % relative per entry) was fixed beforehand.
"""

from __future__ import annotations

import math
import re
from pathlib import Path

import numpy as np
import pytest
from aero_canonical import conventional, tapered_swept_wing

from aeroforge.solvers import execute
from aeroforge.solvers.aero import avl
from aeroforge.solvers.aero._asb import FlightCondition
from aeroforge.solvers.aero.avl import ROUND_OFF_REL, AvlAdapter, lattice_error

ROOT = Path(__file__).resolve().parents[1]
ADAPTER = AvlAdapter()
needs_avl = pytest.mark.skipif(not ADAPTER.detect().available,
                               reason="AVL binary not built: run scripts/build_avl.sh")
COND = [FlightCondition(velocity=30.0, alpha=math.radians(2.0))]


# ============================================================================ D10
def _seq(d1, d2, f4=0.5):
    """(f1, f2, f4) with f1 − f2 = d1 and f2 − f4 = d2."""
    return f4 + d2 + d1, f4 + d2, f4


# Shapes in units of δ; every branch of lattice_error. S = max(1, |f|) = 1 here (f ≈ 0.5).
BRANCHES = {
    "monotone_p_ge_1": (1.0, 0.5),         # p = 1
    "monotone_0.5_le_p_lt_1": (1.0, 0.7),  # p = 0.51
    "monotone_p_lt_0.5": (1.0, 0.95),      # p = 0.07
    "alternating_decaying": (1.0, -0.5),
    "alternating_growing": (0.5, -1.0),
    "zero_difference": (0.0, 1.0),
}


@pytest.mark.parametrize("shape", list(BRANCHES))
def test_round_off_floor_in_every_branch(shape):
    # R3-5: both changes ≤ 1e-10 × S → converged, error = the larger change. δ = 0.9e-10 keeps
    # the largest change 0.9e-10 below the floor 1e-10 with margin against float rounding of
    # f ≈ 0.5 (ulp 1.1e-16).
    a, b = BRANCHES[shape]
    d = 0.9 * ROUND_OFF_REL
    f1, f2, f4 = _seq(a * d, b * d)
    err, _, ok = lattice_error(f1, f2, f4, 1e-4)
    assert bool(ok), shape
    assert float(err) == pytest.approx(max(abs(f1 - f2), abs(f2 - f4)), rel=1e-6)


def _normal_branch(d1, d2):
    a1, a2 = abs(d1), abs(d2)
    if d1 * d2 > 0:
        p = math.log2(d1 / d2)
        if p < 0.5:
            return math.nan
        return max(a2, a2 / (2.0 ** min(p, 4.0) - 1.0))
    return a2 if a2 < a1 else math.nan


@pytest.mark.parametrize("shape", list(BRANCHES))
def test_just_above_the_floor_falls_through_to_its_branch(shape):
    # R3-5: largest change 1.01e-10 × S → the normal rule of the branch (docstring).
    a, b = BRANCHES[shape]
    d = 1.01 * ROUND_OFF_REL / max(abs(a), abs(b))
    f1, f2, f4 = _seq(a * d, b * d)
    err, _, ok = lattice_error(f1, f2, f4, 1e-4)
    want = _normal_branch(f1 - f2, f2 - f4)
    if math.isnan(want):
        assert np.isnan(err) and not bool(ok), (shape, err)
    else:
        assert float(err) == pytest.approx(want, rel=1e-6), shape


def test_reference_scale_is_cbar_for_neutral_points_and_one_otherwise():
    # R3-5: the study passes c̄ for x_np keys and 1 for normalised quantities. Read from the
    # source because the scale is a local of _lattice_study.
    src = (ROOT / "python/aeroforge/solvers/aero/avl.py").read_text()
    body = src[src.index("def _lattice_study"):src.index("def _lattice_label")]
    assert re.search(r'if k\.startswith\("x_np"\):.*\n.*\n\s+scale = ref\.cbar', body)
    assert re.search(r"else:.*\n.*\n\s+scale = 1\.0", body)
    assert "lattice_error_2d(f1, f2, f4, fc, fs, tol, scale)" in body


@needs_avl
def test_every_assessed_dimensional_quantity_uses_its_length_scale():
    # R3-5: list every quantity with a ``_num_err`` and its unit (measured: 35 in "1", 49 in
    # "1/rad", 2 in "m"); the only dimensional ones are the neutral points [m] (scale c̄). Hinge moments [N·m] are derived after the study and are
    # not assessed.
    o = execute(ADAPTER, conventional(), {"conditions": COND, "derivatives": True,
                                          "hinge_moments": True, "convergence": True,
                                          "options": {"nchord": 8, "nspan": 16}})
    assessed = [k[:-len("_num_err")] for k in o.values if k.endswith("_num_err")]
    dimensional = sorted(k for k in assessed if o.units.get(k, "1") not in ("1", "1/rad"))
    assert dimensional == ["x_np_avl_struct", "x_np_struct"], dimensional
    assert all(o.units[k] == "m" for k in dimensional)


# ============================================================================ D9
def _run(ac, nc, ns):
    o = execute(ADAPTER, ac, {"conditions": COND, "mach": 0.0, "derivatives": True,
                              "convergence": False, "options": {"nchord": nc, "nspan": ns}})
    return {k: float(o.values[k][0]) for k in ("CL", "CDi_trefftz", "CY_r", "Cl_r")}


# implementer's table: (chord step, span step, coupled 6x12 → 12x24, true error).
# Re-measured with AVL translation 3 (#176/#204): this wing is tapered and twisted, so every
# lattice's deck now carries inserted sections (on the nodes of the deck without them, so the
# lattice is unchanged) whose twist and camber follow the model's linear interpolation; the
# spanwise and coupled steps changed (e.g. CY_r's coupled step from +1.442e-6 to −8.093e-6).
# The 1 % tolerance is unchanged; the opposite signs of the chordwise and spanwise steps (#39)
# still hold.
CLAIMED = {"CL": (-8.662e-4, 1.265e-3, 1.773e-4, -5.441e-4),
           "CDi_trefftz": (-1.695e-5, 2.093e-5, -4.566e-7, -1.105e-5),
           "CY_r": (-6.541e-5, 5.957e-5, -8.093e-6, -4.977e-6),
           "Cl_r": (-1.585e-4, 1.654e-4, -1.495e-5, -1.060e-4)}


@pytest.fixture(scope="module")
def tapered_levels():
    ac = tapered_swept_wing()
    return {lv: _run(ac, *lv) for lv in [(12, 24), (6, 24), (12, 12), (6, 12), (24, 96)]}


def _measured(L, q):
    f = L[(12, 24)][q]
    return (f - L[(6, 24)][q], f - L[(12, 12)][q], f - L[(6, 12)][q], f - L[(24, 96)][q])


@needs_avl
@pytest.mark.slow
@pytest.mark.parametrize("q", list(CLAIMED))
def test_directional_table_reproduces(tapered_levels, q):
    # R3-3: each entry within 1 % relative (pre-registered). Round 3 excluded CY_r's coupled
    # step (then claimed 1.40e-6, measured 1.442e-6); since the correction (R4-6) it is
    # checked here like every other entry, with the same 1 % criterion.
    got = _measured(tapered_levels, q)
    for i, (g, c) in enumerate(zip(got, CLAIMED[q], strict=True)):
        assert abs(g - c) <= 0.01 * abs(c), (q, i, g, c)


@needs_avl
@pytest.mark.slow
def test_cy_r_coupled_step_matches_the_claim(tapered_levels):
    # The claim is the value re-measured with AVL translation 3 (before: 1.442e-6, round 4
    # R4-6). Same 1 % tolerance.
    claim = CLAIMED["CY_r"][2]
    assert claim == -8.093e-6
    g = _measured(tapered_levels, "CY_r")[2]
    assert abs(g - claim) <= 0.01 * abs(claim), g


@needs_avl
@pytest.mark.slow
@pytest.mark.parametrize("q", list(CLAIMED))
def test_chordwise_and_spanwise_errors_cancel(tapered_levels, q):
    # R3-3: the cancellation explanation holds when the directional changes have opposite
    # signs, their magnitudes add up to at least the true error, and the coupled step is
    # smaller than either directional one.
    c, s, d2, t = _measured(tapered_levels, q)
    assert c * s < 0, (q, c, s)
    assert abs(c) + abs(s) >= abs(t), (q, c, s, t)
    assert abs(d2) < min(abs(c), abs(s)), (q, c, s, d2)


@needs_avl
def test_indicator_kind_is_reported_with_the_values():
    o = execute(ADAPTER, conventional(), {"conditions": COND, "derivatives": False,
                                          "convergence": True,
                                          "options": {"nchord": 8, "nspan": 16}})
    assert o.settings["lattice_study"]["num_err_kind"] == "indicator" == avl.NUM_ERR_KIND
    unconv = [f for f in o.flags if f.code == "avl.lattice_unconverged"]
    assert unconv and all("indicator, not a bound" in f.message for f in unconv)


def test_no_code_reads_num_err_as_a_bound():
    # R3-3: the only producer and reader of ``_num_err`` in the package is the AVL adapter (it
    # writes it); nothing derives a tolerance, a table entry or a verdict from it.
    hits = []
    for p in (ROOT / "python" / "aeroforge").rglob("*.py"):
        if "_num_err" in p.read_text() and p.name != "avl.py":
            hits.append(str(p.relative_to(ROOT)))
    assert not hits, hits


def test_module_doc_calls_num_err_an_indicator_where_it_is_defined():
    doc = (ROOT / "docs/modules/avl-xfoil.md").read_text()
    assert "error indicator, not an error bar" in doc
    assert "indicator, not a bound" in doc
