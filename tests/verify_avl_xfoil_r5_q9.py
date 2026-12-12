"""Round-5 re-check: Q9 (one mirroring rule shared with #20) and the #18-safe y = 0 fixtures.

Expectations R5-1 and R5-2 in validation/reports/avl-xfoil-verification.md §20.1, written before
these checks ran.

* R5-1: ``translate.mirroring`` on this branch is #20's function at ``66e3572``, byte for byte,
  and AVL uses it (``avl.mirroring is translate.mirroring``). The boundary probes below were
  measured by executing #20's function extracted from the ``66e3572`` blob (§20.2 R5-1); the
  outcomes are pinned in ``PROBES`` and ``ASB_66E3572``. When the git object is available, the
  extracted function is also executed here as a live oracle.
* R5-2: #18 (``feat/model-graph``) rejects a mirrored surface whose sections all lie exactly at
  y = 0. Three earlier verifier cases build that model. Their post-#18 form is pinned here at
  y = 1e-9 c (the same adapter branch: inside the 1e-6 c in-plane band), together with a check
  that the exact y = 0 model is rejected by the model *or* written once (passes before and after
  #18).
"""

from __future__ import annotations

import ast
import hashlib
import math
import subprocess
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from aeroforge.solvers import execute
from aeroforge.solvers.aero import avl, translate
from aeroforge.solvers.aero._asb import FlightCondition
from aeroforge.solvers.aero.avl import DEFAULT_OPTIONS, AvlAdapter, aircraft_to_avl
from aeroforge.solvers.base import ResultFlag, SolverInputError

D = math.radians
ADAPTER = AvlAdapter()
HAVE_AVL = ADAPTER.detect().available
needs_avl = pytest.mark.skipif(not HAVE_AVL, reason="AVL binary not built: run "
                               "scripts/build_avl.sh")
ROOT = Path(__file__).resolve().parents[1]
PR20_REV = "66e3572"
PR20_PATH = "python/aeroforge/solvers/aero/translate.py"
SHARED = ("mirroring", "IN_PLANE_TOL_REL", "NEAR_PLANE_REL", "FLAG_IN_PLANE_MIRROR")
# SHA-256 of the AST source segments at 66e3572 (measured §20.2 R5-1); equal on this branch.
SEGMENT_SHA = {"mirroring": "0325068b70173766", "IN_PLANE_TOL_REL": "4fef3be745cdadab",
               "NEAR_PLANE_REL": "999ae20f6b8753f8", "FLAG_IN_PLANE_MIRROR": "b3ac5dcf33a807e5"}


def _segments(src: str) -> dict[str, str]:
    out = {}
    for n in ast.parse(src).body:
        if isinstance(n, ast.FunctionDef) and n.name in SHARED:
            out[n.name] = ast.get_source_segment(src, n)
        elif isinstance(n, ast.Assign) and getattr(n.targets[0], "id", None) in SHARED:
            out[n.targets[0].id] = ast.get_source_segment(src, n)
    return out


def _pr20_source() -> str | None:
    try:
        r = subprocess.run(["git", "show", f"{PR20_REV}:{PR20_PATH}"], cwd=ROOT,
                           capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout if r.returncode == 0 else None


def _pr20_mirroring():
    """#20's ``mirroring`` at 66e3572, compiled from the blob's own source segments."""
    src = _pr20_source()
    if src is None:
        pytest.skip(f"git object {PR20_REV} not available (shallow clone or no git)")
    segs = _segments(src)
    ns = {"np": np, "ResultFlag": ResultFlag, "SolverInputError": SolverInputError,
          "Any": object}
    code = "from __future__ import annotations\n" + "\n".join(segs[k] for k in SHARED[1:])
    exec(compile(code + "\n" + segs["mirroring"], f"{PR20_REV}:translate", "exec"), ns)
    return ns["mirroring"]


# ------------------------------------------------------------------ R5-1 (a), (b)
def test_mirroring_source_is_byte_identical_to_pr20():
    here = _segments((ROOT / PR20_PATH).read_text())
    for k in SHARED:
        assert hashlib.sha256(here[k].encode()).hexdigest()[:16] == SEGMENT_SHA[k], k
    src = _pr20_source()
    if src is None:
        pytest.skip(f"git object {PR20_REV} not available")
    assert _segments(src) == here


def test_avl_uses_the_shared_rule_object():
    assert avl.mirroring is translate.mirroring
    for k in SHARED[1:]:
        assert getattr(avl, k) is getattr(translate, k), k


# ------------------------------------------------------------------ R5-1 (c) boundary probes
C = 1.3
TOL = 1e-6 * C  # as the rule computes it: IN_PLANE_TOL_REL * max(chord)


def _up(v):
    return math.nextafter(v, math.inf)


def _dn(v):
    return math.nextafter(v, -math.inf)


def _s(y, c=1.0, x=0.0, z=0.0):
    return SimpleNamespace(leading_edge=(x, y, z), chord=c)


def _two(y0, y1):
    return [_s(y0, C), _s(y1, 0.7, 0.3, 1.5)]


IN = (False, ("translate.symmetric_ignored_in_plane",), 1)  # written once, flag, one warning
MIR = (True, (), 0)
ERR = ("SolverInputError",)
PROBES = {  # sections, decision for symmetric=True (measured, §20.2 R5-1)
    "all_at_tol": (_two(TOL, TOL), IN),
    "all_tol-1ulp": (_two(_dn(TOL), _dn(TOL)), IN),
    "tip_tol+1ulp": (_two(0.0, _up(TOL)), ERR),
    "all_tol+1ulp": (_two(_up(TOL), _up(TOL)), ERR),
    "neg_tol": (_two(-TOL, -TOL), IN),
    "neg_tol-1ulp": (_two(-_up(TOL), 0.0), ERR),
    "near_0.05c-1ulp": (_two(0.0, _dn(0.05 * C)), ERR),
    "near_0.05c": (_two(0.0, 0.05 * C), MIR),
    "near_0.05c+1ulp": (_two(0.0, _up(0.05 * C)), MIR),
    "root_in_tip_0.01c": (_two(0.0, 0.01 * C), ERR),
    "in_plane_2sec": (_two(0.0, 0.0), IN),
    "in_plane_3sec": ([_s(0.0, C), _s(0.0, 1.0, 0.1, 0.3), _s(0.0, 0.9, 0.2, 0.6)], IN),
    "in_plane_then_out": ([_s(0.0, C), _s(0.0, 1.0, 0.1, 0.5), _s(1.0, 0.7, 0.3, 1.0)], ERR),
    "out_then_in_plane": ([_s(1.0, C), _s(0.0, 1.0, 0.1, 0.5), _s(0.0, 0.7, 0.3, 1.0)], ERR),
}


def _decide(fn, secs, sym):
    w, f = [], []
    try:
        r = fn("w", SimpleNamespace(symmetric=sym, sections=secs), w, f)
    except SolverInputError:
        return ERR
    return (bool(r), tuple(x.code for x in f), len(w))


@pytest.mark.parametrize("sym", [True, False])
@pytest.mark.parametrize("case", list(PROBES))
def test_boundary_probe_pinned(case, sym):
    secs, want = PROBES[case]
    assert _decide(avl.mirroring, secs, sym) == (want if sym else (False, (), 0))


@pytest.mark.parametrize("case", list(PROBES))
def test_boundary_probe_matches_pr20_live(case):
    fn20 = _pr20_mirroring()
    secs, _ = PROBES[case]
    for sym in (True, False):
        assert _decide(avl.mirroring, secs, sym) == _decide(fn20, secs, sym), (case, sym)


# Re-pin of the round-3 rule cases (verify_avl_xfoil_r3_mirroring.RULE_CASES) to #20 66e3572,
# measured by executing the extracted function (§20.2 R5-1). Differences from the old
# ASB_EE98A56 pins: just_above_1e-6_c, dihedral_89.9, near_0.0499_c (mirrored → rejected).
ASB_66E3572 = {
    "all_y0": (False, True), "exactly_1e-6_c": (False, True),
    "just_above_1e-6_c": ("SolverInputError", False), "minus_1e-6_c": (False, True),
    "minus_1.1e-6_c": ("SolverInputError", False), "dihedral_5": (True, False),
    "dihedral_45": (True, False), "dihedral_89.9": ("SolverInputError", False),
    "dihedral_90": (False, True), "two_roots_in_plane_then_tip": ("SolverInputError", False),
    "root_0.5e-6_c_tip_out": (True, False), "taper_tip_0.9e-6_cmax": (False, True),
    "near_0.0499_c": ("SolverInputError", False), "near_0.05_c": (True, False),
    "three_sections_in_plane": (False, True),
}


@pytest.mark.parametrize("case", sorted(ASB_66E3572))
def test_round3_rule_cases_repinned_to_pr20_66e3572(case):
    import verify_avl_xfoil_r3_mirroring as r3
    assert r3._decide(avl.mirroring, r3.RULE_CASES[case])[0] == ASB_66E3572[case]


# ------------------------------------------------------------------ R5-1 (c) end to end
def _fin(y_tip, sym):
    import verify_avl_xfoil_r3_mirroring as r3
    return r3._fin(y_tip, sym)


def _run(ac, convergence, derivatives=True):
    s = {"conditions": [FlightCondition(velocity=30.0, alpha=D(2.0), beta=D(2.0))],
         "derivatives": derivatives, "convergence": convergence}
    return execute(ADAPTER, ac, s)


@pytest.mark.parametrize("frac", [0.01, 0.0499])
def test_near_plane_fin_rejected_in_the_translation(frac):
    with pytest.raises(SolverInputError, match="plane of symmetry"):
        aircraft_to_avl(_fin(frac, True), None, dict(DEFAULT_OPTIONS))


# needs_avl added 2026-12-11 (version-guard fix): translation needs a supported AVL (3.52).
@needs_avl
@pytest.mark.parametrize("convergence", [False, True])
@pytest.mark.parametrize("frac", [0.01, 0.0499])
def test_near_plane_fin_rejected_before_avl_runs(frac, convergence, monkeypatch):
    # the adapter must not start AVL for a rejected model: any subprocess start fails the test
    def boom(*a, **k):  # pragma: no cover - only reached on a defect
        raise AssertionError("AVL was started for a model the translation rejects")
    monkeypatch.setattr(subprocess, "Popen", boom)
    with pytest.raises(SolverInputError, match="plane of symmetry"):
        _run(_fin(frac, True), convergence)


def test_near_plane_edge_is_mirrored():
    g = aircraft_to_avl(_fin(0.05, True), None, dict(DEFAULT_OPTIONS))
    assert g.surfaces[0].duplicate is True
    assert avl.FLAG_IN_PLANE_MIRROR not in {f.code for f in g.flags}


# ------------------------------------------------------------------ R5-2 post-#18 forms
KEYS = ("CL", "CD", "CY", "Cl", "Cm", "Cn", "CY_beta", "Cn_beta", "Cl_beta")
Y_IN_BAND = 1e-9  # × chord 1.0: inside IN_PLANE_TOL_REL, accepted by #18's Wing._check


@needs_avl
@pytest.mark.parametrize("convergence", [False, True])
def test_in_plane_fin_equals_the_unmirrored_fin_post18(convergence):
    # verify_avl_xfoil_r3_mirroring.test_in_plane_fin_equals_the_unmirrored_fin[0.0-*] at
    # 1e-9 c: same assertion and tolerance (1e-12 relative), same flag.
    a, b = _run(_fin(Y_IN_BAND, True), convergence), _run(_fin(Y_IN_BAND, False), convergence)
    for k in KEYS:
        x, y = float(a.values[k][0]), float(b.values[k][0])
        assert math.isfinite(x) and abs(x - y) <= 1e-12 * max(abs(y), 1e-12), (k, x, y)
    assert avl.FLAG_IN_PLANE_MIRROR in {f.code for f in a.flags}


@needs_avl
def test_n1a_in_plane_mirrored_surface_post18():
    # verify_avl_xfoil_r2_geometry.test_n1a_in_plane_mirrored_surface_rejected_or_unmirrored at
    # 1e-9 c, through the round-2 helper (same criterion: rejection, or regular, or named flag)
    import verify_avl_xfoil_r2_geometry as r2
    r2._regular_or_named(Y_IN_BAND)


def test_exact_y0_mirrored_fin_rejected_by_the_model_or_written_once():
    # The N1a requirement at exactly y = 0, valid before and after #18: either the canonical
    # model rejects it (#18 Wing._check, a pydantic ValidationError) or the AVL writer writes
    # the surface once with the in-plane flag.
    try:
        ac = _fin(0.0, True)
    except ValueError as e:  # pydantic.ValidationError subclasses ValueError
        assert "symmetry plane" in str(e)
        return
    g = aircraft_to_avl(ac, None, dict(DEFAULT_OPTIONS))
    assert g.surfaces[0].duplicate is False
    assert avl.FLAG_IN_PLANE_MIRROR in {f.code for f in g.flags}
