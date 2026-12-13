"""AVL/XFOIL regressions for round-4 defects N1d, N1e, N1f, K1b and nits D8c-s, D8c-m, O4, K1-n.

Implementer's tests (validation/reports/avl-xfoil-verification.md §19). The verifier's own
checks are in tests/verify_avl_xfoil_r4_*.py. Expectations are exact (an error naming both
surfaces, a structured flag, a digest equal to hashlib's, a closed-form bound) or tolerances
stated before running (lattice reproduction: 1e-12 m on models of metre size).
"""

from __future__ import annotations

import hashlib
import math
import re
import stat
import sys
import tempfile
from pathlib import Path

import numpy as np
import pytest

from aeroforge.model import load_aircraft
from aeroforge.solvers import execute, execution
from aeroforge.solvers.aero import avl
from aeroforge.solvers.aero._asb import FlightCondition
from aeroforge.solvers.aero.avl import (
    ALIGN_TOL_REL,
    FLAG_NP_ILL_CONDITIONED,
    FLAG_UNCORED_OVERLAP,
    NP_COND_MAX,
    AvlAdapter,
    aircraft_to_avl,
    avl_lattice,
    coefficient_bounds,
    derivative_bounds,
    key_identity,
    lattices_coincide,
    parse_mrf_strips,
    surface_overlaps,
)
from aeroforge.solvers.aero.xfoil import XfoilAdapter, naca_coordinates
from aeroforge.solvers.base import SolverError, SolverInputError
from aeroforge.solvers.execution import RunLimits, run_subprocess

sys.path.insert(0, str(Path(__file__).parent))
from aero_canonical import conventional

R = math.radians
ADAPTER = AvlAdapter()
needs_avl = pytest.mark.skipif(not ADAPTER.detect().available,
                               reason="AVL binary not built: run scripts/build_avl.sh")
needs_xfoil = pytest.mark.skipif(not XfoilAdapter().detect().available,
                                 reason="XFOIL binary not built")


def _sec(le, c, af="af"):
    return {"leading_edge": [float(v) for v in le], "chord": float(c), "airfoil": af}


def _wing(sections, *, role="main_wing", sym=False):
    return {"role": role, "symmetric": sym, "sections": sections}


def _aircraft(wings, S=1.0, b=1.0, c=1.0, airfoils=None):
    return load_aircraft({
        "schema_version": 1,
        "meta": {"name": "TEST-ONLY round-4 implementer fixture", "data_status": "test_fixture",
                 "vehicle_class": "other"},
        "geometry": {"wings": wings,
                     "reference": {"area": S, "span": b, "chord": c,
                                   "moment_reference": [0.25, 0.0, 0.0]}},
        "airfoils": airfoils or {"af": {"naca": "0012"}}})


def _fin_sec(y, z):
    return _sec((0.3 * z / 1.5, y, z), 1.0 - 0.3 * z / 1.5)


def _fins(dy, zs2=(0.0, 1.5)):
    """Unmirrored fin (root c 1, tip c 0.7 at z 1.5) and a second one ``dy`` beside it with
    sections at ``zs2`` (same planform where they overlap)."""
    return _aircraft({
        "fin": _wing([_fin_sec(0.0, 0.0), _fin_sec(0.0, 1.5)], role="vertical_tail"),
        "fin2": _wing([_fin_sec(dy, z) for z in zs2], role="vertical_tail")})


def _settings(alpha=2.0, beta=2.0, **kw):
    return {"conditions": [FlightCondition(velocity=30.0, alpha=R(alpha), beta=R(beta))],
            "convergence": False, **kw}


def _geometry(ac, options=None):
    return ADAPTER.translate(ac, _settings(options=options or {})).geometry


# ---------------------------------------------------------------------------------------------
# The AVL lattice reproduced in Python (amake.f MAKESURF/SDUPL, sgutil.f SPACER/CSPACER)
# ---------------------------------------------------------------------------------------------
_MULTI = {
    "w": _wing([_sec((0, 0, 0), 1.2), _sec((0.1, 0.7, 0.05), 1.0), _sec((0.3, 2.3, 0.2), 0.8),
                _sec((0.6, 4, 0.6), 0.4)], sym=True),
    "fin": _wing([_sec((3, 0, 0), 1.0), _sec((3.2, 0, 0.6), 0.8), _sec((3.4, 0, 1.2), 0.5)],
                 role="vertical_tail")}


@needs_avl
@pytest.mark.parametrize("options", [
    {}, {"sspace": 0.0, "cspace": 0.0}, {"sspace": 2.0, "cspace": 2.0, "nspan": 20, "nchord": 7},
    {"sspace": -2.0, "cspace": -1.5, "nspan": 17, "nchord": 5},
    {"nspan_by_surface": {"fin": 13}, "sspace": 0.5}])
def test_lattice_reproduces_avl_strips_and_elements(options):
    """avl_lattice() against AVL's own FS (strip LE, chord, area) and FE (element midpoint of
    the bound vortex, DX) output: 1e-12 m (measured ≤ 8.9e-16 m)."""
    case = ADAPTER.translate(_aircraft(_MULTI, S=8.0, b=8.0),
                             _settings(alpha=3.0, beta=0.0, options=options))
    script = ADAPTER.command_script(case).replace(
        "ft c0000.ft", "ft c0000.ft\nfs c0000.fs\nfe c0000.fe")
    with tempfile.TemporaryDirectory() as td:
        case.geometry.write(Path(td))
        run_subprocess([case.executable], cwd=Path(td), stdin_text=script,
                       limits=RunLimits(timeout_s=60))
        fs = parse_mrf_strips((Path(td) / "c0000.fs").read_text())
        fe = (Path(td) / "c0000.fe").read_text()
    rows = np.array([[float(v) for v in ln.split()[1:5]] for ln in fe.splitlines()
                     if ln.rstrip().endswith("| I, X, Y, Z, DX, Slope, dCp")])
    le, ch, area, mid, dx = [], [], [], [], []
    for srf in case.geometry.surfaces:
        lat = avl_lattice(srf)
        le.append(lat.strip_le)
        ch.append(lat.strip_chord)
        area.append(lat.strip_chord * lat.strip_width)
        mid.append(0.5 * (lat.rv1 + lat.rv2))
        dx.append(lat.dx)
    le, ch, area = np.vstack(le), np.concatenate(ch), np.concatenate(area)
    mid, dx = np.vstack(mid), np.concatenate(dx)
    assert len(fs["Chord"]) == len(ch) and len(rows) == len(dx)
    np.testing.assert_allclose(np.column_stack([fs["Xle"], fs["Yle"], fs["Zle"]]), le,
                               rtol=0, atol=1e-12)
    np.testing.assert_allclose(fs["Chord"], ch, rtol=0, atol=1e-12)
    np.testing.assert_allclose(fs["Area"], area, rtol=0, atol=1e-12)
    np.testing.assert_allclose(rows[:, :3], mid, rtol=0, atol=1e-12)
    np.testing.assert_allclose(rows[:, 3], dx, rtol=0, atol=1e-12)


# ---------------------------------------------------------------------------------------------
# N1d: un-cored overlap with misaligned lattices rejected; coinciding lattices accepted
# ---------------------------------------------------------------------------------------------
# needs_avl added 2026-12-11 (version-guard fix): translation needs a supported AVL (3.52).
@needs_avl
def test_identical_surfaces_have_coinciding_lattices():
    g = _geometry(_fins(1e-6))
    ok, worst, tol = lattices_coincide(g.surfaces[0], g.surfaces[1])
    assert ok and worst <= tol
    lat = avl_lattice(g.surfaces[0])
    h = min(lat.dx.min(), lat.w.min())
    assert tol == pytest.approx(ALIGN_TOL_REL * h, rel=1e-12)
    (u,) = g.uncored_overlaps
    assert (u["a"], u["b"], u["coincide"]) == ("fin", "fin2", True)


# needs_avl added 2026-12-11 (version-guard fix): translation needs a supported AVL (3.52).
@needs_avl
def test_misaligned_lattices_are_detected_at_translation():
    # same planform, one more section at z 0.6: AVL snaps the spanwise nodes of fin2 to it
    g = _geometry(_fins(5e-4, (0.0, 0.6, 1.5)))
    (u,) = g.uncored_overlaps
    assert (u["a"], u["b"], u["coincide"]) == ("fin", "fin2", False)
    assert u["mismatch"] > 1e3 * u["tol"]


# needs_avl added 2026-12-11 (version-guard fix): translation needs a supported AVL (3.52).
@needs_avl
def test_aligned_sub_lattice_is_accepted():
    # lower half of the fin with a uniform lattice of half the strips: the nodes coincide
    g = _geometry(_fins(1e-4, (0.0, 0.75)), {"sspace": 0.0, "nspan_by_surface": {"fin2": 12}})
    (u,) = g.uncored_overlaps
    assert u["coincide"], u


@needs_avl
def test_misaligned_overlap_raises_naming_both_surfaces():
    with pytest.raises(SolverInputError, match="'fin' and 'fin2' lie over each other") as e:
        execute(ADAPTER, _fins(5e-4, (0.0, 0.6, 1.5)), _settings())
    assert "allow_uncored_overlap" in str(e.value)


@needs_avl
def test_opt_in_returns_a_result_flagged_unverified():
    o = execute(ADAPTER, _fins(5e-4, (0.0, 0.6, 1.5)),
                _settings(options={"allow_uncored_overlap": True}))
    (fl,) = [f for f in o.flags if f.code == FLAG_UNCORED_OVERLAP]
    assert fl.status == "unverified" and "'fin' and 'fin2'" in fl.message


# needs_avl added 2026-12-11 (version-guard fix): translation needs a supported AVL (3.52).
@needs_avl
def test_separated_surfaces_have_no_uncored_overlap():
    assert _geometry(_fins(0.0015, (0.0, 0.6, 1.5))).uncored_overlaps == []


def test_derivative_bound_formula():
    # rectangular fin c 1, height 1.5, moment reference (0.25, 0, 0), S = b = c̄ = 1
    g = aircraft_to_avl(_aircraft({"fin": _wing([_sec((0, 0, 0), 1.0), _sec((0, 0, 1.5), 1.0)],
                                                role="vertical_tail")}))
    fb, mb, lb = coefficient_bounds(g)
    arm = math.hypot(0.75, 1.5)  # trailing-edge tip corner
    d = derivative_bounds(g)
    assert d["F_angle"] == fb and d["M_angle"] == mb and d["L_angle"] == lb
    for fam, b0 in (("F", fb), ("M", mb), ("L", lb)):
        for v in "pqr":
            assert d[f"{fam}_{v}"] == pytest.approx(b0 * 2 * arm, rel=1e-12)


@needs_avl
def test_non_physical_derivatives_raise_with_the_geometric_cause():
    # verifier §18.2: half-span copy 1e-4 m away, CY_r -174 came back flagged only
    with pytest.raises(SolverInputError, match="non-physical derivatives") as e:
        execute(ADAPTER, _fins(1e-4, (0.0, 0.75)), _settings(derivatives=True))
    assert "fin, fin2" in str(e.value)


# ---------------------------------------------------------------------------------------------
# N1e / N1f: end overlaps detected; classification independent of where samples fall
# ---------------------------------------------------------------------------------------------
def _rect(y0, y1, z=0.0):
    return _wing([_sec((0, y0, z), 1.0), _sec((0, y1, z), 1.0)])


@pytest.mark.parametrize("ov", [1e-3, 0.01, 0.2])
def test_spanwise_end_overlap_is_rejected(ov):
    with pytest.raises(SolverInputError, match="'a' and 'b' coincide"):
        aircraft_to_avl(_aircraft({"a": _rect(0, 2), "b": _rect(2 - ov, 4)}, S=4, b=4))


def test_abutting_surfaces_are_not_overlaps():
    g = aircraft_to_avl(_aircraft({"a": _rect(0, 2), "b": _rect(2, 4)}, S=4, b=4))
    assert g.flags == [] and g.uncored_overlaps == []


@pytest.mark.parametrize("frac", [0.25, 0.4, 0.5, 0.75])
def test_crossing_surfaces_are_not_overlaps_wherever_they_cross(frac):
    # plate b crosses plate a at 10° along y = 4·frac; the separation over the common area is
    # up to 4·max(frac, 1 - frac)·tan 10° ≥ 0.35 c, never coincident
    h0, h1 = 4 * frac * math.tan(R(10)), (4 - 4 * frac) * math.tan(R(10))
    wings = {"a": _rect(0, 4), "b": _wing([_sec((0, 0, -h0), 1.0), _sec((0, 4, h1), 1.0)])}
    g = aircraft_to_avl(_aircraft(wings, S=4, b=4))
    assert g.flags == [] and g.uncored_overlaps == []


# needs_avl added 2026-12-11 (version-guard fix): translation needs a supported AVL (3.52).
@needs_avl
def test_overlap_distance_is_the_largest_separation_over_the_common_area():
    # parallel plates 0.03 c apart, overlapping by half the span: d = 0.03 exactly
    g = _geometry(_aircraft({"a": _rect(0, 2), "b": _rect(1, 3, z=0.03)}, S=4, b=4))
    surfaces = list(zip(("a", "b"), g.surfaces, strict=True))
    (ov,) = surface_overlaps(surfaces, [], [])
    assert ov.distance == pytest.approx(0.03, rel=1e-12)
    assert ov.area == pytest.approx(1.0, rel=1e-12) and not ov.uncored


# ---------------------------------------------------------------------------------------------
# O4: ill-conditioned neutral point flagged; D8c-m: AVL's Xnp must be finite when defined
# ---------------------------------------------------------------------------------------------
def _canted_fin(dih):
    zt, yt = 1.5 * math.sin(R(dih)), 1.5 * math.cos(R(dih))
    return _aircraft({"fin": _wing([_sec((0, 0, 0), 1.0), _sec((0.3, yt, zt), 0.7)],
                                   role="vertical_tail")})


def _np_flags(ac, alpha, beta):
    o = execute(ADAPTER, ac, _settings(alpha=alpha, beta=beta, derivatives=True))
    return o, [f for f in o.flags if f.code == FLAG_NP_ILL_CONDITIONED]


@needs_avl
@pytest.mark.parametrize("dih,beta", [(89.0, 2.0), (89.9, 2.0), (80.0, 10.0)])
def test_ill_conditioned_neutral_point_is_flagged(dih, beta):
    _, (fl,) = _np_flags(_canted_fin(dih), 2.0, beta)
    assert fl.quantities == ("x_np_struct",) and fl.status == "warning"
    kappa = float(re.search(r"condition number up to (\S+) >", fl.message).group(1))
    assert kappa > NP_COND_MAX


@needs_avl
@pytest.mark.parametrize("ac,alpha,beta", [
    (_canted_fin(89.0), 2.0, 0.0), (_canted_fin(60.0), 2.0, 10.0),
    (conventional(), 15.0, 10.0), (conventional(), -5.0, 0.0)])
def test_well_conditioned_neutral_point_is_not_flagged(ac, alpha, beta):
    o, fl = _np_flags(ac, alpha, beta)
    assert fl == [] and math.isfinite(float(o.values["x_np_struct"][0]))


@needs_avl
@pytest.mark.parametrize("edit", ["nan", "missing", "sentinel"])
def test_non_finite_avl_neutral_point_raises(monkeypatch, edit):
    orig = AvlAdapter.normalize

    def corrupt(self, raw, case):
        for rec in raw.payload["base"]:
            st = rec["st"]
            if edit == "missing":
                rec["st"] = "\n".join(ln for ln in st.splitlines() if "Xnp" not in ln)
            else:
                rec["st"] = re.sub(r"(\S+)(\s*\|\s*Neutral point\s+Xnp)",
                                   ("NaN" if edit == "nan" else "-0.100000E+31") + r"\2", st)
        return orig(self, raw, case)

    monkeypatch.setattr(AvlAdapter, "normalize", corrupt)
    with pytest.raises(SolverError, match="no finite neutral point Xnp"):
        execute(ADAPTER, _canted_fin(60.0), _settings(derivatives=True))


# ---------------------------------------------------------------------------------------------
# D8c-s: a strip file without its SURFACE structure raises
# ---------------------------------------------------------------------------------------------
_HEAD = "   1    8    3    1    | Surface #, # Chordwise, # Spanwise, First strip\n"
_ROWS = "".join(f"  {i + 1}" + "  0.1" * 14 + "\n" for i in range(3))


@pytest.mark.parametrize("text", [
    _HEAD + _ROWS,  # no "| surfaces" header, no SURFACE line
    "     1      | surfaces\n" + _HEAD + _ROWS,  # SURFACE line missing
    "     1      | surfaces\n" + _ROWS,  # rows with no block at all
    "     2      | surfaces\nSURFACE\nwing\n" + _HEAD + _ROWS,  # declared 2, found 1
])
def test_malformed_strip_file_raises(text):
    with pytest.raises(SolverError):
        parse_mrf_strips(text)


# ---------------------------------------------------------------------------------------------
# K1b: NACA 5-digit ordinates come from XFOIL, whose digest identifies the AVL result
# K1-n: a wrapper script's target is hashed
# ---------------------------------------------------------------------------------------------
@needs_avl
@needs_xfoil
def test_naca5_avl_result_carries_the_xfoil_identity():
    xf = XfoilAdapter().detect()
    ac = _aircraft({"w": _wing([_sec((0, 0, 0), 1.0), _sec((0, 2, 0), 1.0)], sym=True)},
                   S=4, b=4, airfoils={"af": {"naca": "23012"}})
    o = execute(ADAPTER, ac, _settings(beta=0.0))
    gen = o.settings["solver_identity"]["ordinate_generator"]
    assert gen["program"] == "xfoil" and gen["version"] == xf.version
    assert gen["executable_sha256"] == hashlib.sha256(Path(xf.location).read_bytes()).hexdigest()
    assert naca_coordinates.solver_identity() == gen


@needs_avl
def test_naca4_avl_result_has_no_ordinate_generator():
    o = execute(ADAPTER, _canted_fin(60.0), _settings())
    assert "ordinate_generator" not in o.settings["solver_identity"]


def _wrapper(tmp_path, body):
    target = tmp_path / "real" / "tool"
    target.parent.mkdir()
    target.write_bytes(b"\x7fELF not really")
    target.chmod(target.stat().st_mode | stat.S_IXUSR)
    w = tmp_path / "wrap"
    w.write_text(body.format(target=target))
    w.chmod(w.stat().st_mode | stat.S_IXUSR)
    return w, target


@pytest.mark.skipif(sys.platform == "win32", reason="#! wrapper scripts naming POSIX absolute "
                    "paths: Windows does not run a #! file, so no solver wrapper there is one")
def test_script_targets_hashes_the_wrapped_program(tmp_path):
    w, target = _wrapper(tmp_path, '#!/bin/sh\nexec "{target}" "$@"\n')
    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    assert execution.script_targets(w) == [(str(target), digest)]
    ident = avl.solver_identity(w, execution.executable_sha256(w), "x")
    assert ident["script_targets"] == [{"path": str(target), "sha256": digest}]
    # the key keeps the digests and drops every path
    assert key_identity(ident) == {"executable_sha256": execution.executable_sha256(w),
                                   "version": "x", "script_targets": [{"sha256": digest}]}
    # a different target binary behind the same wrapper changes the identity
    target.write_bytes(b"\x7fELF another build")
    assert avl.solver_identity(w, execution.executable_sha256(w), "x") != ident


def test_script_targets_of_a_binary_and_of_a_missing_target(tmp_path):
    w, target = _wrapper(tmp_path, "#!/bin/sh\nexec /nonexistent/tool \"$@\"\n")
    assert execution.script_targets(w) == []
    assert execution.script_targets(target) == []  # not a #! script


# ---------------------------------------------------------------------------------------------
# Round-4 addition: exact overlap detection (no sampling miss where the decision matters),
# the O4 threshold derived from the fixed tolerances
# ---------------------------------------------------------------------------------------------
def _narrow_cross(dz):
    # b: 0.2 m of span, 6 m of chord, lying across the middle of a. No sample point of round
    # 4's first pass fell inside the other surface (b's chord-line samples at x = −3.3, −1.8,
    # −0.3, 1.2, 2.7; a's interior rows at y = 1, 2, 3), so that pass missed it.
    return _aircraft({"a": _rect(0, 4), "b": _wing([_sec((-3.3, 2.4, dz), 6.0),
                                                   _sec((-3.3, 2.6, dz), 6.0)], role="other")},
                     S=4, b=4)


def test_narrow_coplanar_overlap_is_detected_exactly():
    with pytest.raises(SolverInputError, match="'a' and 'b' coincide"):
        aircraft_to_avl(_narrow_cross(0.0))


@pytest.mark.parametrize("dz", [1e-4, 5e-4])
def test_narrow_uncored_overlap_is_checked(dz):
    (u,) = aircraft_to_avl(_narrow_cross(dz)).uncored_overlaps
    assert (u["a"], u["b"], u["coincide"]) == ("a", "b", False)
    assert u["distance"] == pytest.approx(dz, rel=1e-9)


def test_narrow_overlap_in_the_advisory_band_is_warned():
    # 0.01 m apart (1/600 of the larger chord; separate, cored components): exact detection
    # finds it (round-4 follow-up), so it carries the near-coincident warning, nothing more
    g = aircraft_to_avl(_narrow_cross(0.01))
    assert [f.code for f in g.flags] == [avl.FLAG_NEAR_COINCIDENT] and g.uncored_overlaps == []


def test_detection_does_not_depend_on_where_the_overlap_lies():
    # the narrow panel slid along the span and the chord: always found, distance exact
    for y0 in (0.05, 0.9, 1.7, 2.4, 3.75):
        for x0 in (-3.3, -2.0, -5.5):
            wings = {"a": _rect(0, 4), "b": _wing([_sec((x0, y0, 2e-4), 6.0),
                                                   _sec((x0, y0 + 0.2, 2e-4), 6.0)],
                                                  role="other")}
            (u,) = aircraft_to_avl(_aircraft(wings, S=4, b=4)).uncored_overlaps
            assert u["distance"] == pytest.approx(2e-4, rel=1e-9), (y0, x0)


def test_neutral_point_condition_threshold_is_the_tolerance_ratio():
    from cross_aero import STAB_TOL

    assert avl.MODEL_FORM_TOL_CLA == STAB_TOL["CL_alpha"]
    assert NP_COND_MAX == STAB_TOL["CL_alpha"] / avl.CONVERGENCE_DEFAULTS["rel_tol"] == 2.0
