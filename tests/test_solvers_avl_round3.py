"""AVL/XFOIL regressions for round-3 defects N1c, D8c, K1 and nit O2.

Implementer's tests (validation/reports/avl-xfoil-verification.md, "Implementer resolution of
round 3"). The verifier's own checks are in tests/verify_avl_xfoil_r3_*.py. Expectations are
exact (an error naming both surfaces, a structured flag, an exact float, a digest equal to
hashlib's) or bounds stated before running.
"""

from __future__ import annotations

import copy
import hashlib
import math
import os
import re
from pathlib import Path

import numpy as np
import pytest

from aeroforge.model import load_aircraft
from aeroforge.portable.files import change_time_ns
from aeroforge.solvers import execute, execution
from aeroforge.solvers.aero._asb import FlightCondition
from aeroforge.solvers.aero.avl import (
    COINCIDENT_TOL_REL,
    FLAG_NEAR_COINCIDENT,
    FLAG_NP_UNDEFINED,
    NEAR_COINCIDENT_REL,
    TRANSLATION_VERSION,
    AvlAdapter,
    _f,
    aircraft_to_avl,
    coefficient_bounds,
    parse_mrf_hinge,
    parse_mrf_strips,
    parse_mrf_values,
)
from aeroforge.solvers.aero.xfoil import XfoilAdapter
from aeroforge.solvers.base import SolverError, SolverInputError

R = math.radians
ADAPTER = AvlAdapter()
needs_avl = pytest.mark.skipif(not ADAPTER.detect().available,
                               reason="AVL binary not built: run scripts/build_avl.sh")


def _sec(le, c):
    return {"leading_edge": [float(v) for v in le], "chord": float(c), "airfoil": "af"}


def _wing(sections, *, role="main_wing", sym=False):
    return {"role": role, "symmetric": sym, "sections": sections}


def _aircraft(wings):
    return load_aircraft({
        "schema_version": 1,
        "meta": {"name": "TEST-ONLY round-3 implementer fixture", "data_status": "test_fixture",
                 "vehicle_class": "other"},
        "geometry": {"wings": wings,
                     "reference": {"area": 1.0, "span": 1.0, "chord": 1.0,
                                   "moment_reference": [0.25, 0.0, 0.0]}},
        "airfoils": {"af": {"naca": "0012"}}})


def _fin(y, z_tip=1.5, x0=0.0):
    return _wing([_sec((x0, y, 0), 1.0), _sec((x0 + 0.2 * z_tip, y, z_tip), 1.0 - 0.2 * z_tip)],
                 role="vertical_tail")


def _codes(g):
    return [f.code for f in g.flags]


# ---------------------------------------------------------------------------------------------
# N1c: coincident surfaces rejected, near-coincident flagged, junctions and crossings ignored
# ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize("dy", [0.0, 1e-14])
@pytest.mark.parametrize("partial", [False, True])
def test_coincident_surfaces_raise_naming_both(dy, partial):
    ac = _aircraft({"fin_a": _fin(0.0), "fin_b": _fin(dy, 0.75 if partial else 1.5)})
    with pytest.raises(SolverInputError, match=r"'fin_a' and 'fin_b' coincide"):
        aircraft_to_avl(ac)


def test_coincident_mirrored_wings_raise():
    # a duplicated main wing: both halves of each YDUPLICATE surface take part in the check
    w = _wing([_sec((0, 0, 0), 1.0), _sec((0.1, 4.0, 0), 0.6)], sym=True)
    with pytest.raises(SolverInputError, match=r"'w1' and 'w2' coincide"):
        aircraft_to_avl(_aircraft({"w1": w, "w2": copy.deepcopy(w)}))


@pytest.mark.parametrize("dy", [1e-12, 1e-6, 1e-3, 0.05, 0.099])
def test_near_coincident_surfaces_are_flagged_with_names_and_distance(dy):
    g = aircraft_to_avl(_aircraft({"fin_a": _fin(0.0), "fin_b": _fin(dy)}))
    assert _codes(g) == [FLAG_NEAR_COINCIDENT]
    (fl,) = g.flags
    assert fl.status == "warning" and "fin_a, fin_b" in fl.message
    assert f"{dy:.3g} m apart" in fl.message


@pytest.mark.parametrize("dy", [0.101, 0.5])
def test_separated_parallel_surfaces_are_not_flagged(dy):
    assert _codes(aircraft_to_avl(_aircraft({"fin_a": _fin(0.0), "fin_b": _fin(dy)}))) == []


def test_thresholds_are_chord_relative():
    # the same geometry scaled ×10 (chords and offset): same classification
    def fins(s, dy):
        def f(y):
            return _wing([_sec((0, y, 0), s), _sec((0.3 * s, y, 1.5 * s), 0.7 * s)],
                         role="vertical_tail")
        return _aircraft({"fin_a": f(0.0), "fin_b": f(dy)})
    for s in (1.0, 10.0):
        assert _codes(aircraft_to_avl(fins(s, 0.09 * s))) == [FLAG_NEAR_COINCIDENT]
        assert _codes(aircraft_to_avl(fins(s, 0.11 * s))) == []
    assert NEAR_COINCIDENT_REL == 0.1 and COINCIDENT_TOL_REL == 1e-13


@pytest.mark.parametrize("case", ["t_tail", "fin_through_wing", "winglet", "v_tail",
                                  "biplane_0.2c", "canard_ahead"])
def test_junctions_crossings_and_separated_surfaces_are_not_overlaps(case):
    wing = _wing([_sec((0, 0, 0), 1.0), _sec((0.1, 4.0, 0), 0.6)], sym=True)
    wings = {
        "t_tail": {"fin": _fin(0.0, 1.0, 4.0),
                   "ht": _wing([_sec((4.2, 0, 1.0), 0.8), _sec((4.3, 1.5, 1.0), 0.5)],
                               role="horizontal_tail", sym=True)},
        "fin_through_wing": {"wing": wing,
                             "fin": _wing([_sec((0.0, 0, -0.5), 1.0), _sec((0.2, 0, 1.0), 0.7)],
                                          role="vertical_tail")},
        "winglet": {"wing": wing,
                    "wl": _wing([_sec((0.1, 4.0, 0), 0.6), _sec((0.3, 4.0, 0.8), 0.3)],
                                role="vertical_tail", sym=True)},
        "v_tail": {"vt": _wing([_sec((4, 0, 0), 0.8), _sec((4.2, 1.0, 0.7), 0.5)],
                               role="horizontal_tail", sym=True)},
        "biplane_0.2c": {"upper": wing,
                         "lower": _wing([_sec((0, 0, -0.2), 1.0), _sec((0.1, 4.0, -0.2), 0.6)],
                                        sym=True)},
        "canard_ahead": {"wing": wing,
                         "canard": _wing([_sec((-2.0, 0, 0), 0.5), _sec((-1.9, 1.5, 0), 0.3)],
                                         role="canard", sym=True)},
    }[case]
    assert FLAG_NEAR_COINCIDENT not in _codes(aircraft_to_avl(_aircraft(wings)))


def test_coefficient_bound_formula():
    # one rectangular unmirrored fin, chord 1, height 1.5, S_ref 1: ΣS = 1.5
    ac = _aircraft({"fin": _wing([_sec((0, 0, 0), 1.0), _sec((0, 0, 1.5), 1.0)],
                                 role="vertical_tail")})
    fb, mb, lb = coefficient_bounds(aircraft_to_avl(ac))
    assert fb == pytest.approx(10 * 2 * math.pi * 1.5, rel=1e-12)
    assert mb > fb and lb > fb  # arms exceed c̄ = b = 1 here


@needs_avl
def test_near_coincident_partial_overlap_is_rejected_by_the_bound():
    # verifier §16.2 R3-7: half-span copy 1e-6 m away → CY 1.3e11; must not come back as a result
    ac = _aircraft({"fin_a": _fin(0.0), "fin_b": _fin(1e-6, 0.75)})
    with pytest.raises(SolverInputError, match="non-physical coefficients") as e:
        execute(ADAPTER, ac, {"conditions": [FlightCondition(velocity=30.0, alpha=R(2.0),
                                                             beta=R(2.0))],
                              "convergence": False})
    assert "fin_a, fin_b" in str(e.value)


# ---------------------------------------------------------------------------------------------
# D8c: every gfortran number form parsed, nothing dropped, non-finite → SolverError
# ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize("tok,val", [
    ("1.234000000000000+100", 1.234e100), ("-1.234000000000000-100", -1.234e-100),
    ("0.5D+01", 5.0), ("1.0E-03", 1e-3), ("-.25", -0.25), ("7", 7.0)])
def test_number_forms(tok, val):
    assert _f(tok) == val


@pytest.mark.parametrize("tok", ["NaN", "-NaN", "Infinity", "-Infinity", "nan", "inf"])
def test_non_finite_tokens_parse(tok):
    assert not math.isfinite(_f(tok))


@pytest.mark.parametrize("tok", ["***********************", "1.2.3", "abc", "1e", ""])
def test_bad_tokens_raise(tok):
    with pytest.raises(SolverError):
        _f(tok)


def test_mrf_line_with_a_bad_token_is_not_dropped():
    good = "  0.10000E+01   0.20000E+01 | CLtot, CDtot\n"
    assert parse_mrf_values(good) == {"CLtot": 1.0, "CDtot": 2.0}
    with pytest.raises(SolverError, match="CLtot"):
        parse_mrf_values("  ************   0.20000E+01 | CLtot, CDtot\n")
    with pytest.raises(SolverError, match="2 values for 3 names"):
        parse_mrf_values("  0.1E+01  0.2E+01 | CLtot, CDtot, CYtot\n")
    # one value, several names: kept under the whole label, never assigned to a name (the
    # required-name checks on FT and SB then raise)
    assert "CLtot" not in parse_mrf_values("  0.10000E+01 | CLtot, CDtot\n")


def test_hinge_non_finite_raises():
    with pytest.raises(SolverError):
        parse_mrf_hinge("  NaN | Hinge Moments : elev\n")


def _strip_block(n_rows, n_declared):
    # layout of a real AVL 3.52 FS block (surface name line, then the counts header)
    head = ("     1      | surfaces\nSURFACE\nwing\n"
            f"   1    8    {n_declared}    1    | Surface #, # Chordwise, # Spanwise, First strip\n")
    rows = "".join(f"  {i + 1}" + "  0.1" * 14 + "\n" for i in range(n_rows))
    return head + rows


def test_strip_count_must_match_the_surface_header():
    assert parse_mrf_strips(_strip_block(3, 3))["Yle"].shape == (3,)
    with pytest.raises(SolverError):
        parse_mrf_strips(_strip_block(2, 3))  # a strip row missing → never silently short


# ---------------------------------------------------------------------------------------------
# O2: neutral point undefined without lift-curve slope
# ---------------------------------------------------------------------------------------------
@needs_avl
def test_fin_alone_has_undefined_neutral_point_with_flag():
    o = execute(ADAPTER, _aircraft({"fin": _fin(0.0)}), {
        "conditions": [FlightCondition(velocity=30.0, alpha=R(2.0), beta=R(2.0))],
        "derivatives": True, "convergence": False})
    assert np.isnan(o.values["x_np_struct"][0]) and np.isnan(o.values["x_np_avl_struct"][0])
    (fl,) = [f for f in o.flags if f.code == FLAG_NP_UNDEFINED]
    assert set(fl.quantities) == {"x_np_struct", "x_np_avl_struct"}


# ---------------------------------------------------------------------------------------------
# K1: the executable actually run and the translation version identify every result
# ---------------------------------------------------------------------------------------------
def test_executable_digest_is_cached_by_file_state(tmp_path):
    p = tmp_path / "tool"
    p.write_bytes(b"one")
    assert execution.executable_sha256(p) == hashlib.sha256(b"one").hexdigest()
    st = p.stat()
    key = (str(p), st.st_ino, st.st_dev, st.st_size, st.st_mtime_ns, change_time_ns(str(p), st))
    assert key in execution._SHA_CACHE
    p.write_bytes(b"two")  # same size; mtime/ctime move on
    os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))
    assert execution.executable_sha256(p) == hashlib.sha256(b"two").hexdigest()


@needs_avl
def test_avl_result_identity():
    av = ADAPTER.detect()
    o = execute(ADAPTER, _aircraft({"fin": _fin(0.0)}), {
        "conditions": [FlightCondition(velocity=30.0, alpha=R(2.0))], "convergence": False})
    ident = o.settings["solver_identity"]
    assert ident == {"executable": av.location,
                     "executable_sha256": hashlib.sha256(Path(av.location).read_bytes())
                     .hexdigest(),
                     "version": av.version, "translation_version": TRANSLATION_VERSION}


@pytest.mark.skipif(not XfoilAdapter().detect().available, reason="XFOIL binary not built")
def test_xfoil_result_identity():
    av = XfoilAdapter().detect()
    o = execute(XfoilAdapter(), {"naca": "0012"}, {"alpha": [0.0], "viscous": False})
    ident = o.settings["solver_identity"]
    assert ident["executable_sha256"] == hashlib.sha256(Path(av.location).read_bytes()).hexdigest()
    assert ident["version"] == av.version and "translation_version" not in ident


@needs_avl
def test_avl_table_key_uses_the_avl_translation_version(monkeypatch):
    import sys

    sys.path.insert(0, str(Path(__file__).parent))
    from aero_canonical import rectangular_wing

    from aeroforge.solvers.aero import avl, database

    kw = dict(alpha=[0.0, R(2.0)], beta=[0.0], mach=[0.1], options={"nchord": 4, "nspan": 8})
    t1 = database.build_aero_table("avl", rectangular_wing(), **kw)
    # the note names the digest of the binary run and the translation version exactly
    sha = hashlib.sha256(Path(ADAPTER.detect().location).read_bytes()).hexdigest()
    note = f"executable sha256 {sha}; AVL translation {TRANSLATION_VERSION}"
    assert re.search(rf"(^|; ){re.escape(note)}(;|$)", t1["provenance"]["notes"])
    monkeypatch.setattr(avl, "TRANSLATION_VERSION", TRANSLATION_VERSION + "-test")
    t2 = database.build_aero_table("avl", rectangular_wing(), **kw)
    assert t1["provenance"]["inputs_hash"] != t2["provenance"]["inputs_hash"]
    np.testing.assert_array_equal(t1["base"]["CL"], t2["base"]["CL"])


@needs_avl
def test_avl_table_key_does_not_depend_on_the_executable_path(monkeypatch, tmp_path):
    # the same binary under another path (a copy: same digest) → the same inputs_hash
    import shutil
    import sys

    sys.path.insert(0, str(Path(__file__).parent))
    from aero_canonical import rectangular_wing

    from aeroforge.solvers.aero import database

    kw = dict(alpha=[0.0], beta=[0.0], mach=[0.1], options={"nchord": 4, "nspan": 8})
    h1 = database.build_aero_table("avl", rectangular_wing(), **kw)["provenance"]["inputs_hash"]
    (tmp_path / "bin").mkdir()
    shutil.copy2(ADAPTER.detect().location, tmp_path / "bin" / "avl")
    monkeypatch.setenv("AEROFORGE_TOOLS_DIR", str(tmp_path))
    assert ADAPTER.detect().location == str(tmp_path / "bin" / "avl")
    h2 = database.build_aero_table("avl", rectangular_wing(), **kw)["provenance"]["inputs_hash"]
    assert h1 == h2
