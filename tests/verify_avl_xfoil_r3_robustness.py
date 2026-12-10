"""Round-3 re-check: AVL output mapping (D8b, new D8c) and coincident separate surfaces (N1c).

Expectations R3-2 and R3-7 in validation/reports/avl-xfoil-verification.md §16.1, written before
these checks ran.

* D8b: the retargeted trigger, two separate unmirrored fins 1e-12 m apart, makes AVL print NaN
  totals; the adapter must raise ``SolverError``.
* D8c: AVL MRF numbers are written ``ES23.15`` (aoutmrf.f). gfortran prints NaN as ``NaN``,
  infinities as ``Infinity`` and any value with a three-digit exponent without the ``E``
  (``1.234000000000000+100``, also ``1.5…-120``; checked with a two-line gfortran program,
  §16.2). ``_NUM`` rejects all three, so the line is dropped. Only the total-force block is
  checked (D8b fix). The other blocks are probed here by injecting each token into one line of
  a real AVL record and normalising it with the real case. Acceptable: ``SolverError``, a
  correct parse, or the non-finite quantity named by a non-generic flag. A raw exception,
  silently missing values or an unflagged NaN fail.
* N1c: two separate surfaces that coincide (exactly, or partly) give finite, meaningless
  output and no report.
"""

from __future__ import annotations

import copy
import math
import re

import numpy as np
import pytest
from aero_canonical import conventional

from aeroforge.model import load_aircraft
from aeroforge.solvers import execute
from aeroforge.solvers.aero._asb import FlightCondition
from aeroforge.solvers.aero.avl import AvlAdapter
from aeroforge.solvers.base import SolverError, SolverInputError

R = math.radians
ADAPTER = AvlAdapter()
pytestmark = pytest.mark.skipif(not ADAPTER.detect().available,
                                reason="AVL binary not built: run scripts/build_avl.sh")
GENERIC = {"avl.no_experimental_benchmark", "avl.lattice_unconverged",
           "avl.lattice_not_assessed"}


# ============================================================================ fixtures
def _sec(le, c):
    return {"leading_edge": [float(v) for v in le], "chord": float(c), "twist": 0.0,
            "airfoil": "n0012"}


def _fin_pair(dy, *, partial=False, second=True):
    """Round 2's fin (root c 1 at the origin, tip c 0.7 at (0.3, 0, 1.5), unmirrored) plus a
    second unmirrored fin offset by ``dy`` in y: full span, or (``partial``) its lower half."""
    def w(y0, zt):
        return {"role": "vertical_tail", "symmetric": False,
                "sections": [_sec((0, y0, 0), 1.0), _sec((0.3 * zt / 1.5, y0, zt),
                                                         1.0 - 0.3 * zt / 1.5)]}
    wings = {"fin": w(0.0, 1.5)}
    if second:
        wings["fin2"] = w(dy, 0.75 if partial else 1.5)
    return load_aircraft({
        "schema_version": 1,
        "meta": {"name": "TEST-ONLY round-3 coincident fins", "data_status": "test_fixture",
                 "vehicle_class": "other"},
        "geometry": {"wings": wings, "reference": {"area": 1.0, "span": 1.0, "chord": 1.0,
                                                   "moment_reference": [0.25, 0.0, 0.0]}},
        "airfoils": {"n0012": {"naca": "0012"}}})


def _run(ac, convergence=False):
    s = {"conditions": [FlightCondition(velocity=30.0, alpha=R(2.0), beta=R(2.0))],
         "derivatives": True, "convergence": convergence}
    return execute(ADAPTER, ac, s)


def _attempt(ac, convergence=False):
    try:
        return _run(ac, convergence)
    except Exception as e:  # classified by the caller
        return e


# ============================================================================ D8b
@pytest.mark.parametrize("convergence", [False, True])
def test_d8b_nan_totals_from_coincident_fins_raise_solver_error(convergence):
    # R3-2: AVL prints NaN totals for two fins 1e-12 m apart (measured: also 1e-11, 1e-10 m).
    r = _attempt(_fin_pair(1e-12), convergence)
    assert isinstance(r, SolverError), repr(r)
    assert "CXtot" in str(r) and "singular or ill-conditioned" in str(r)


# ============================================================================ D8c
@pytest.fixture(scope="module")
def captured():
    """A real AVL record (conventional aircraft with controls; 2 conditions; derivatives,
    strips, hinge moments) for each study setting: (raw output, case, finite reference)."""
    out = {}
    orig = AvlAdapter.normalize
    for conv in (False, True):
        cap = {}

        def spy(self, raw, case, _cap=cap):
            _cap["raw"], _cap["case"] = raw, case
            return orig(self, raw, case)

        AvlAdapter.normalize = spy
        try:
            ref = execute(ADAPTER, conventional(), {
                "conditions": [FlightCondition(velocity=30.0, alpha=R(a)) for a in (2.0, 4.0)],
                "derivatives": True, "strips": True, "hinge_moments": True,
                "convergence": conv, "options": {"nchord": 8, "nspan": 16}})
        finally:
            AvlAdapter.normalize = orig
        out[conv] = (cap["raw"], cap["case"], ref)
    return out


def _inject_labelled(rec, block, label, token):
    for ln in rec[block].splitlines():
        if "|" in ln and re.search(label, ln.split("|", 1)[1]):
            first = ln.split("|", 1)[0].split()[0]
            rec[block] = rec[block].replace(ln, ln.replace(first, token, 1), 1)
            return
    raise AssertionError(f"no {label} line in {block}")


def _inject_strip(rec, token):
    lines = rec["fs"].splitlines()
    for i, ln in enumerate(lines):
        t = ln.split()
        if len(t) == 15 and t[0].isdigit():
            t[9] = token  # cl column
            lines[i] = "  ".join(t)
            rec["fs"] = "\n".join(lines)
            return
    raise AssertionError("no strip row")


def _inject_hinge(rec, token):
    lines = rec["hm"].splitlines()
    for i, ln in enumerate(lines):
        if "Hinge Moments" in ln and "|" in ln:
            first = ln.split("|", 1)[0].split()[0]
            lines[i] = ln.replace(first, token, 1)
            rec["hm"] = "\n".join(lines)
            return
    raise AssertionError("no hinge line")


ROUTES = {
    "FT_CLtot": lambda r, t: _inject_labelled(r, "ft", r"CLtot", t),
    "SB_CXu": lambda r, t: _inject_labelled(r, "sb", r"CXu", t),
    "SB_control": lambda r, t: _inject_labelled(r, "sb", r"CXd", t),
    "ST_Xnp": lambda r, t: _inject_labelled(r, "st", r"Xnp", t),
    "HM": _inject_hinge,
    "FS_strip": _inject_strip,
}


def _handled(captured, route, token, *, conds=(0,), level=None, conv=False):
    """True when the injected record is reported (SolverError), parsed correctly, or every
    non-finite value is named by a non-generic flag; strip arrays keep their shape."""
    raw0, case, ref = captured[conv]
    raw = copy.deepcopy(raw0)
    recs = raw.payload["base"] if level is None else raw.payload["study"][level]
    for c in conds:
        ROUTES[route](recs[c], token)
    try:
        out = ADAPTER.normalize(raw, case)
    except SolverError:
        return True, "SolverError"
    except Exception as e:  # a raw exception is a mapping defect
        return False, repr(e)[:160]
    named = {q for f in out.flags if f.code not in GENERIC for q in f.quantities}
    msgs = " ".join(f.message for f in out.flags if f.code not in GENERIC)
    bad = []
    for k, v in out.values.items():
        a = np.asarray(v)
        if k.endswith(("_num_err", "_num_order")) or a.dtype.kind != "f":
            continue
        if not np.all(np.isfinite(a)) and np.all(np.isfinite(np.asarray(ref.values[k]))) \
                and k not in named and k not in msgs:
            bad.append(k)
        if np.shape(a) != np.shape(ref.values[k]):
            bad.append(f"{k} shape {np.shape(a)} != {np.shape(ref.values[k])}")
    return not bad, bad


_D8C = ("D8c: an AVL MRF line holding NaN, Infinity or a 3-digit-exponent number (printed "
        "without 'E') is dropped by the parser outside the total-force block; the result is a "
        "raw KeyError/ValueError, a silent NaN or silently missing strips")
NAN_TOKENS = ["NaN", "Infinity", "1.234000000000000+100"]


def _x(reason=_D8C):
    return pytest.mark.xfail(strict=True, raises=AssertionError, reason=reason)


# controls: the D8b fix covers the totals; control derivatives are checked by count
@pytest.mark.parametrize("token", NAN_TOKENS)
@pytest.mark.parametrize("route", ["FT_CLtot", "SB_control"])
def test_d8c_routes_already_mapped(captured, route, token):
    ok, why = _handled(captured, route, token)
    assert ok, why


@pytest.mark.parametrize("token", NAN_TOKENS)
@pytest.mark.parametrize("route", [
    pytest.param("SB_CXu", marks=_x()),         # raw KeyError('CXu')
    pytest.param("ST_Xnp", marks=_x()),         # x_np_avl_struct NaN, no flag
])
def test_d8c_derivative_blocks(captured, route, token):
    ok, why = _handled(captured, route, token)
    assert ok, why


@pytest.mark.parametrize("token", [
    pytest.param("NaN", marks=_x()),            # hinge_coeff NaN, no flag
    pytest.param("Infinity", marks=_x()),       # hinge_coeff inf, no flag
    pytest.param("1.234000000000000+100", marks=_x()),  # raw ValueError from float()
])
def test_d8c_hinge_block(captured, token):
    ok, why = _handled(captured, "HM", token)
    assert ok, why


@_x()
@pytest.mark.parametrize("token", NAN_TOKENS)
def test_d8c_strip_row_in_one_of_two_conditions(captured, token):
    # one condition loses a strip row → ragged arrays → raw ValueError from np.array
    ok, why = _handled(captured, "FS_strip", token, conds=(0,))
    assert ok, why


@_x()
@pytest.mark.parametrize("token", NAN_TOKENS)
def test_d8c_strip_row_in_every_condition(captured, token):
    # every condition loses the same strip row → strip arrays silently one strip short
    ok, why = _handled(captured, "FS_strip", token, conds=(0, 1))
    assert ok, why


@pytest.mark.parametrize("token", NAN_TOKENS)
@pytest.mark.parametrize("route", ["FT_CLtot", pytest.param("SB_CXu", marks=_x())])
def test_d8c_coarse_study_level(captured, route, token):
    ok, why = _handled(captured, route, token, level=0, conv=True)
    assert ok, why


# ============================================================================ N1c
def _regular(out, single):
    m = {k: float(out.values[k][0]) for k in ("CL", "CY", "Cm")}
    return (all(math.isfinite(v) for v in m.values())
            and abs(m["CL"] - single["CL"]) <= 0.05 and abs(m["Cm"] - single["Cm"]) <= 0.01), m


@pytest.fixture(scope="module")
def single():
    o = _run(_fin_pair(0.0, second=False))
    return {k: float(o.values[k][0]) for k in ("CL", "CY", "Cm")}


@pytest.mark.parametrize("dy", [1e-9, 1e-6, 1e-3])
def test_n1c_nearly_coincident_full_span_pair_is_regular(single, dy):
    # Control (measured): within the junction grouping (≤ 1e-3 c the two fins are one AVL
    # COMPONENT, no core between them) the pair solves as one sheet: the single-fin result.
    ok, m = _regular(_run(_fin_pair(dy)), single)
    assert ok, (m, single)


_N1C = ("N1c: two separate surfaces that coincide exactly, or overlap partly within ~1e-4 m, "
        "give finite meaningless AVL output (CL 1.3e29; partial: CL 546, CY up to 1.3e11) "
        "with no error and only the generic lattice flag")


@pytest.mark.xfail(strict=True, raises=AssertionError, reason=_N1C)
@pytest.mark.parametrize("convergence", [False, True])
@pytest.mark.parametrize("dy,partial", [(0.0, False), (0.0, True), (1e-9, True),
                                        (1e-6, True)])
def test_n1c_coincident_surfaces_rejected_regular_or_named(single, dy, partial, convergence):
    r = _attempt(_fin_pair(dy, partial=partial), convergence)
    if isinstance(r, (SolverError, SolverInputError)):
        return
    assert not isinstance(r, Exception), repr(r)
    ok, m = _regular(r, single)
    named = any(f.code not in GENERIC for f in r.flags)
    assert ok or named, (m, single, [f.code for f in r.flags])


@pytest.mark.xfail(strict=True, raises=AssertionError, reason=_N1C)
def test_n1c_partial_overlap_side_force(single):
    # Added after measurement (§16.3): at 1e-4 m the partial pair meets the pre-registered
    # CL/Cm criteria but its side force has the wrong sign (CY +0.28 vs single −0.100).
    r = _attempt(_fin_pair(1e-4, partial=True))
    if isinstance(r, (SolverError, SolverInputError)):
        return
    cy = float(r.values["CY"][0])
    named = any(f.code not in GENERIC for f in r.flags)
    assert (math.isfinite(cy) and abs(cy - single["CY"]) <= 0.05) or named, (cy, single)
