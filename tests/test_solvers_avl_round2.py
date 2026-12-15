"""AVL adapter regressions for round-2 defects N1a, N1b, D8b, D9 and D10.

The verifier's own checks are in tests/verify_avl_xfoil_r2_*.py. Expectations are
exact identities (a surface written once is the same AVL input as the same surface entered
unmirrored), exact arithmetic, or the presence of a structured flag. Tolerances were fixed
before running.
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from aeroforge.model import load_aircraft
from aeroforge.solvers import execute
from aeroforge.solvers.aero import avl as _avl
from aeroforge.solvers.aero._asb import FlightCondition
from aeroforge.solvers.aero.avl import (
    NUM_ERR_KIND,
    ROUND_OFF_REL,
    AvlAdapter,
    AvlCase,
    _normalize_one,
    aircraft_to_avl,
    lattice_error,
)
from aeroforge.solvers.base import SolverError, SolverInputError

R = math.radians
ADAPTER = AvlAdapter()
needs_avl = pytest.mark.skipif(not ADAPTER.detect().available,
                               reason="AVL binary not built: run scripts/build_avl.sh")


def _sec(le, c):
    return {"leading_edge": [float(v) for v in le], "chord": float(c), "airfoil": "af"}


def _fin_aircraft(y_tip, *, sym=True, y_root=0.0, extra=None):
    """A fin, root LE (0, y_root, 0) chord 1, tip LE (0.3, y_tip, 1.5) chord 0.7, NACA 0012,
    with a rudder. ``sym`` is the schema field ``symmetric`` (default true)."""
    fin = {"role": "vertical_tail", "symmetric": sym,
           "sections": [_sec((0, y_root, 0), 1.0), _sec((0.3, y_tip, 1.5), 0.7)],
           "control_surfaces": {"rud": {"kind": "rudder", "chord_fraction": 0.3,
                                        "eta_start": 0.0, "eta_end": 1.0,
                                        "deflection_min": -0.4, "deflection_max": 0.4}}}
    return load_aircraft({
        "schema_version": 1,
        "meta": {"name": "TEST-ONLY round-2 implementer fixture", "data_status": "test_fixture",
                 "vehicle_class": "other"},
        "geometry": {"wings": {"fin": fin, **(extra or {})},
                     "reference": {"area": 1.0, "span": 1.0, "chord": 1.0,
                                   "moment_reference": [0.25, 0.0, 0.0]}},
        "airfoils": {"af": {"naca": "0012"}}})


def _run(ac, convergence=False):
    return execute(ADAPTER, ac, {
        "conditions": [FlightCondition(velocity=30.0, alpha=R(2.0), beta=R(2.0))],
        "derivatives": True, "convergence": convergence,
        "options": {"nchord": 8, "nspan": 12}})


# ---------------------------------------------------------------------------------------------
# N1a: a mirrored surface lying in y = 0 is written once
# ---------------------------------------------------------------------------------------------
# The model of #18 rejects a mirrored surface lying *exactly* in y = 0 (ValidationError), so
# the in-plane fixtures sit inside the 1e-6 c band but off the plane (they survive that merge).
_ON_PLANE = 1e-9  # m, root and tip of the "in-plane" fin (1e-9 c)


@pytest.mark.parametrize("y_root,y_tip", [(_ON_PLANE, _ON_PLANE), (0.0, 0.5e-6), (0.0, 1e-6)])
def test_in_plane_mirrored_surface_is_written_once_with_a_flag(y_root, y_tip):
    # |y_LE| ≤ 1e-6 × chord on every section → no YDUPLICATE, one warning, one flag; the
    # rudder is then a single surface's (SgnDup unused, no mirrored-parity warning).
    ac = _fin_aircraft(y_tip, y_root=y_root)
    g = aircraft_to_avl(ac)
    (fin,) = g.surfaces
    assert not fin.duplicate and "YDUPLICATE" not in g.to_avl_text()
    assert [f.code for f in g.flags] == [_avl.FLAG_IN_PLANE_MIRROR]
    assert sum("symmetric=True ignored" in w for w in g.warnings) == 1
    assert not any("Mirrored control surfaces" in w for w in g.warnings)
    # Identical AVL input to the same fin entered with symmetric: false.
    single = aircraft_to_avl(_fin_aircraft(y_tip, sym=False, y_root=y_root))
    assert g.to_avl_text() == single.to_avl_text() and not single.flags


def test_partly_in_plane_mirrored_surface_raises():
    # Root panel in the plane, outer panel out of it: which part to mirror is undefined.
    ac = load_aircraft({
        "schema_version": 1,
        "meta": {"name": "TEST-ONLY", "data_status": "test_fixture", "vehicle_class": "other"},
        "geometry": {"wings": {"w": {"role": "vertical_tail", "symmetric": True, "sections": [
            _sec((0, 1e-9, 0), 1.0), _sec((0.2, 1e-9, 1.0), 0.8), _sec((0.4, 1.0, 1.5), 0.6)]}},
            "reference": {"area": 1.0, "span": 1.0, "chord": 1.0,
                          "moment_reference": [0.25, 0.0, 0.0]}},
        "airfoils": {"af": {"naca": "0012"}}})
    with pytest.raises(SolverInputError, match="lie in the plane of symmetry"):
        aircraft_to_avl(ac)


@needs_avl
@pytest.mark.parametrize("convergence", [False, True])
def test_in_plane_centre_fin_result_equals_the_unmirrored_fin(convergence):
    # Before the fix: CL −6.9e26 (singular system). Now the AVL input is identical to the
    # unmirrored fin's, so every output is equal (same binary, same input: bit-identical up
    # to the 16-digit MRF text, tolerance 1e-12). The flag is present with and without the
    # lattice study.
    a = _run(_fin_aircraft(_ON_PLANE, y_root=_ON_PLANE), convergence)
    b = _run(_fin_aircraft(_ON_PLANE, sym=False, y_root=_ON_PLANE), convergence)
    for k in ("CL", "CY", "Cl", "Cm", "Cn", "CY_beta", "Cn_beta", "Cn_delta_rudder"):
        assert float(a[k][0]) == pytest.approx(float(b[k][0]), abs=1e-12), k
    assert _avl.FLAG_IN_PLANE_MIRROR in {f.code for f in a.flags}
    assert all(math.isfinite(float(a[k][0])) for k in ("CL", "Cm", "CY"))


# ---------------------------------------------------------------------------------------------
# N1b → Q9 (round 4): a mirrored surface just off y = 0 is rejected, as by #20's translation
# ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize("y_tip", [2e-6, 1e-4, 1e-3, 0.01, 0.049])
def test_near_plane_mirrored_surface_is_rejected_by_name(y_tip):
    # one canonical model, one decision: the shared rule (translate.mirroring) rejects the
    # whole trace within 0.05 × chord of y = 0 (AVL: CL 603 / 110 / 2.92 at 1e-6 / 1e-4 /
    # 1e-3 c; the AeroSandbox methods count the surface twice)
    with pytest.raises(SolverInputError, match=r"wing 'fin' is mirrored .* within") as e:
        aircraft_to_avl(_fin_aircraft(y_tip))
    assert f"{y_tip:.3g} m" in str(e.value)


def test_avl_uses_the_shared_mirroring_rule():
    from aeroforge.solvers.aero import avl, translate

    assert avl.mirroring is translate.mirroring
    assert (avl.IN_PLANE_TOL_REL, avl.NEAR_PLANE_REL, avl.FLAG_IN_PLANE_MIRROR) == (
        translate.IN_PLANE_TOL_REL, translate.NEAR_PLANE_REL, translate.FLAG_IN_PLANE_MIRROR)


@pytest.mark.parametrize("y_tip", [0.051, 1.0])
def test_mirrored_surface_away_from_the_plane_is_not_flagged(y_tip):
    # Root on y = 0 is the normal case (a wing or a V-tail); only a trace that stays within
    # 0.05 × chord of the plane is rejected.
    g = aircraft_to_avl(_fin_aircraft(y_tip))
    assert g.surfaces[0].duplicate and not g.flags


@needs_avl
@pytest.mark.parametrize("convergence", [False, True])
def test_near_plane_rejection_does_not_depend_on_the_lattice_study(convergence):
    # rejected in the translation, before AVL runs (formerly CL ≈ 332 at 1e-4 c on 8 x 12)
    with pytest.raises(SolverInputError, match="plane of symmetry"):
        _run(_fin_aircraft(1e-4), convergence=convergence)


def test_in_plane_tolerance_is_relative_to_the_largest_chord():
    # 1e-6 × chord: a 10 m chord fin 5 µm off the plane is in the plane; 15 µm is not.
    def ac(dy):
        return load_aircraft({
            "schema_version": 1,
            "meta": {"name": "TEST-ONLY", "data_status": "test_fixture",
                     "vehicle_class": "other"},
            "geometry": {"wings": {"fin": {"role": "vertical_tail", "symmetric": True,
                                           "sections": [_sec((0, 0, 0), 10.0),
                                                        _sec((3, dy, 15), 7.0)]}},
                "reference": {"area": 1.0, "span": 1.0, "chord": 1.0,
                              "moment_reference": [0.25, 0.0, 0.0]}},
            "airfoils": {"af": {"naca": "0012"}}})
    # looked up when the test runs (round-6 nit Q9-c2): a rename by #20 then fails this test
    # alone, instead of aborting collection of the whole session
    assert _avl.IN_PLANE_TOL_REL == 1e-6
    # in the plane: written once; just outside it (1.5e-6 c < 0.05 c): the near-plane rejection
    assert not aircraft_to_avl(ac(5e-6)).surfaces[0].duplicate
    with pytest.raises(SolverInputError, match="plane of symmetry"):
        aircraft_to_avl(ac(15e-6))


# ---------------------------------------------------------------------------------------------
# D8b: NaN totals → SolverError
# ---------------------------------------------------------------------------------------------
_FT_NAN = """\
   NaN                    NaN                    NaN      | CXtot, Cltot, Cl'tot
   NaN                    NaN      | CYtot, Cmtot
   2.00000                2.00000      | Alpha, Beta
"""


@pytest.mark.parametrize("flagged", [False, True])
def test_nan_totals_map_to_solver_error(flagged):
    case = AvlCase.__new__(AvlCase)
    fin2 = {"role": "vertical_tail", "symmetric": False,
            "sections": [_sec((0, 1e-12, 0), 1.0), _sec((0.3, 1e-12, 1.5), 0.7)]}
    ac = _fin_aircraft(0.0, sym=False, extra={"fin2": fin2} if flagged else None)
    case.geometry = aircraft_to_avl(ac)
    fc = FlightCondition(velocity=30.0, alpha=R(2.0), beta=R(2.0))
    with pytest.raises(SolverError, match=r"no finite value for CXtot.*printed NaN") as err:
        _normalize_one({"ft": _FT_NAN}, fc, case, None)
    assert type(err.value) is (SolverInputError if flagged else SolverError)
    if flagged:
        assert "non-physical coefficients" in str(err.value)
        assert case.geometry.flags[0].message in str(err.value)
    with pytest.raises(SolverError, match="no finite value") as err:
        _normalize_one({"ft": ""}, fc, case, None)
    assert type(err.value) is SolverError


@needs_avl
def test_coincident_surfaces_with_nan_output_raise_solver_error():
    # Two unmirrored fins 1e-12 m apart: AVL prints NaN totals (measured). Before the fix this
    # escaped as KeyError('CXtot').
    fin2 = {"role": "vertical_tail", "symmetric": False,
            "sections": [_sec((0, 1e-12, 0), 1.0), _sec((0.3, 1e-12, 1.5), 0.7)]}
    ac = _fin_aircraft(0.0, sym=False, extra={"fin2": fin2})
    with pytest.raises(SolverError, match="singular or ill-conditioned"):
        _run(ac)


# ---------------------------------------------------------------------------------------------
# D10: round-off floor in every branch; D9: indicator, not a bound
# ---------------------------------------------------------------------------------------------
def test_round_off_floor_applies_to_monotone_sequences_and_uses_the_scale():
    # Monotone round-off (the verifier's CL_delta_aileron sequence): converged, error = the
    # larger change.
    err, _, ok = lattice_error(-9.93589e-17, -4.98827e-17, 1.49323e-16, 1e-4)
    assert bool(ok) and float(err) == pytest.approx(1.99815e-16, rel=1e-5)
    # A zero quantity measured against its reference scale: changes of 1e-11 are round-off
    # at scale 1 (floor 1e-10), but a real change at scale 1e-3 (floor 1e-13).
    f = (3e-11, 2e-11, 1e-11)
    assert bool(lattice_error(*f, 1e-4, 1.0)[2])
    err, p, ok = lattice_error(*f, 1e-4, 1e-3)
    assert float(p) == pytest.approx(0.0) and np.isnan(err) and not ok
    assert ROUND_OFF_REL == 1e-10


def test_order_is_undefined_when_both_changes_are_roundoff():
    # The same monotone 2:1 differences are unresolved at scale 1, but
    # resolvable at the smaller scale. Exact binary fractions give p = 1
    # where resolved. The error and convergence tests keep their old rules.
    step = 2.0**-38
    f = np.array([3.0, 3.0]) * step
    mid = np.array([step, step])
    zero = np.zeros(2)
    err, order, ok = lattice_error(f, mid, zero, step, scale=np.array([1.0, 1e-3]))
    np.testing.assert_array_equal(order, [np.nan, 1.0])
    np.testing.assert_array_equal(err, [2 * step, step])
    np.testing.assert_array_equal(ok, [False, True])


def test_indicator_never_assumes_better_than_first_order():
    # Pre-asymptotic triple with a high observed order (tapered wing CL, 3x6/6x12/12x24):
    # p = 3.82, Richardson |d2|/15 = 2.3e-5 against a true error of 5.9e-4 (D9). The indicator
    # is |d2| = 3.4e-4.
    f1, f2, f4 = 0.259237, 0.264023, 0.264362
    err, p, _ = lattice_error(f1, f2, f4, 1.0)
    assert float(p) == pytest.approx(3.82, abs=0.01)
    assert float(err) == pytest.approx(abs(f2 - f4), rel=1e-12)


@needs_avl
def test_study_reports_the_indicator_kind():
    o = _run(_fin_aircraft(1.0), convergence=True)
    assert o.settings["lattice_study"]["num_err_kind"] == NUM_ERR_KIND == "indicator"
