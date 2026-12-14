"""#118 / #62 item 2: asb.vlm camber slope, collocation-slope normals, the D12 estimate, and
refusal of unknown solver options."""

from __future__ import annotations

import itertools
import math

import numpy as np
import pytest

asb = pytest.importorskip("aerosandbox")

from aeroforge.solvers import execute  # noqa: E402
from aeroforge.solvers.aero import asb3d  # noqa: E402
from aeroforge.solvers.aero._asb import FlightCondition  # noqa: E402
from aeroforge.solvers.aero._camber import (  # noqa: E402
    camber_line,
    naca4_mean_line,
    naca4_mean_line_slope,
    smooth_camber_airfoil,
)
from aeroforge.solvers.aero.xfoil import e387_tm4062_coordinates  # noqa: E402
from aeroforge.solvers.base import SolverInputError  # noqa: E402
from aeroforge.solvers.registry import default_registry  # noqa: E402


def _airfoils():
    n2412 = asb.Airfoil("naca2412")
    return {
        "naca2412": n2412,  # AeroSandbox's generator output: analytic mean line
        "naca2412_coordinates": asb.Airfoil(name="n2412 dat", coordinates=n2412.coordinates),
        "e387": asb.Airfoil(name="e387", coordinates=e387_tm4062_coordinates()),
    }


def _wing_airplane(af):
    """Rectangular AR-8 wing, chord 1 m, native AeroSandbox input."""
    w = asb.Wing(
        name="w",
        symmetric=True,
        xsecs=[
            asb.WingXSec(xyz_le=[0, 0, 0], chord=1.0, airfoil=af),
            asb.WingXSec(xyz_le=[0, 4, 0], chord=1.0, airfoil=af),
        ],
    )
    return asb.Airplane(name="t", wings=[w], s_ref=8.0, c_ref=1.0, b_ref=8.0)


def _solve(af, nc, normals, ns=4):
    v = asb3d.lean_vortex_lattice_class()(
        airplane=_wing_airplane(af),
        op_point=asb.OperatingPoint(velocity=30.0, alpha=2.0),
        spanwise_resolution=ns,
        chordwise_resolution=nc,
    )
    v.camber_normals = normals
    return v, v.run()


# --------------------------------------------------------------------------- camber line
def test_camber_line_source_per_airfoil():
    afs = _airfoils()
    assert camber_line(afs["naca2412"]).source == "naca4_mean_line"
    assert camber_line(afs["naca2412_coordinates"]).source == "ordinate_spline"
    assert camber_line(afs["e387"]).source == "ordinate_spline"
    renamed = asb.Airfoil(name="naca2412", coordinates=afs["naca2412"].coordinates[::2])
    assert camber_line(renamed).source == "ordinate_spline"  # not the generator's points
    x = np.linspace(0.01, 0.99, 50)
    line = camber_line(afs["naca2412"])
    np.testing.assert_array_equal(line.slope(x), naca4_mean_line_slope(0.02, 0.4, x))
    np.testing.assert_array_equal(line.z(x), naca4_mean_line(0.02, 0.4, x))
    assert not np.any(camber_line(asb.Airfoil("naca0012")).slope(x))


def test_naca4_mean_line_is_the_generator_camber():
    """The analytic line is the one AeroSandbox built the coordinates from: the mid-points of
    upper and lower generator points (x_t ∓ y_t sin θ, y_c ± y_t cos θ) are (x_t, y_c)."""
    xy = asb.Airfoil("naca4412").coordinates
    n = (len(xy) + 1) // 2
    up, lo = xy[:n][::-1], np.vstack([xy[n - 1], xy[n:]])
    mid = 0.5 * (up + lo)
    np.testing.assert_allclose(mid[:, 1], naca4_mean_line(0.04, 0.4, mid[:, 0]), atol=1e-12)


def test_ordinate_spline_slope_is_regular_at_the_trailing_edge():
    """A θ = arccos(1 − 2x) spline parameter makes the slope (1 − x)^−½-singular at the
    trailing edge (E387: −0.10 at 1 − 1e-3, +2.6 at 1 − 1e-7); in √x the TE is regular."""
    for af in _airfoils().values():
        s = camber_line(af).slope(1.0 - np.logspace(-7, -3, 5))
        assert np.ptp(s) < 2e-3, (af.name, s)


def test_ordinate_spline_approaches_the_mean_line_away_from_the_leading_edge():
    """NACA 2412 entered as coordinates: the x-matched mid-point camber differs from the mean
    line near the round leading edge only (thickness applied normal to the mean line)."""
    x = np.linspace(0.3, 0.95, 27)
    s = camber_line(_airfoils()["naca2412_coordinates"]).slope(x)
    assert np.max(np.abs(s - naca4_mean_line_slope(0.02, 0.4, x))) < 1e-3


def test_surface_not_single_valued_in_x_is_refused():
    xy = np.array(asb.Airfoil("naca2412").coordinates)
    xy[250, 0], xy[251, 0] = xy[251, 0], xy[250, 0]  # lower surface folds back
    af = asb.Airfoil(name="folded", coordinates=xy)
    with pytest.raises(SolverInputError, match="single-valued"):
        camber_line(af)


def test_smooth_camber_airfoil_meshes_the_camber_line():
    af = _airfoils()["e387"]
    sm = smooth_camber_airfoil(af)
    x = np.linspace(0.0, 1.0, 41)
    np.testing.assert_allclose(sm.local_camber(x_over_c=x), camber_line(af).z(x))
    assert af.local_camber is not sm.local_camber  # the original is untouched


# --------------------------------------------------------------------- collocation normals
@pytest.mark.parametrize("name", ["naca2412", "naca2412_coordinates", "e387"])
def test_collocation_normals_bounded_and_converged_at_fine_lattices(name):
    """#118 regression: with h = 1e-6 differences of the piecewise-linear camber the first
    panel turned by −29.8° / −55.5° at 64 / 96 panels and CL moved +0.86 % from 64 to 96.
    Now: bounded panel rotations against the meshed camber line, and
    |CL(96)/CL(64) − 1| ≤ 1e-3 (measured ≤ 3e-5)."""
    af = _airfoils()[name]
    cl = {}
    for nc in (64, 96, 128):
        v, r = _solve(af, nc, "collocation")
        cl[nc] = float(r["CL"])
        wings = [asb3d._smooth_camber_wing(w, {}) for w in asb3d._vlm_meshed_wings(v)]
        assert math.degrees(np.max(np.abs(asb3d._camber_bc_angles(v, wings)))) < 5.0
    assert abs(cl[96] / cl[64] - 1.0) <= 1e-3, cl
    assert abs(cl[128] / cl[64] - 1.0) <= 1e-3, cl


def test_e387_collocation_normals_converge():
    """E387 (56 TM-4062 points): CL changes by ≤ 0.1 % per doubling from 16 panels (measured
    −0.097 / −0.062 / −0.019 %); before the spline was meshed in √x it drifted 0.5–0.8 % per
    doubling."""
    af = _airfoils()["e387"]
    cl = [float(_solve(af, nc, "collocation", ns=8)[1]["CL"]) for nc in (8, 16, 32, 64)]
    assert all(abs(b / a - 1.0) <= 1e-3 for a, b in itertools.pairwise(cl)), cl


def test_panel_mean_estimate_matches_the_collocation_solve():
    """The D12 estimates (``lattice_diagnostics``: the discretisation error against the meshed
    camber plus, on a NACA section, the camber-definition difference to the mean line; first
    order in the slope change) against the actual difference of the two solves. With the
    h = 1e-6 slope the estimate had the wrong sign on NACA 2412 from 64 panels
    (+0.0019 / +0.0038 / +0.0028 against −0.0011 / −0.0024 / −0.0036)."""
    afs = _airfoils()
    for name in ("naca2412", "e387"):
        for nc in (10, 64, 128):
            v, rm = _solve(afs[name], nc, "panel_mean")
            _, rc = _solve(afs[name], nc, "collocation")
            d = asb3d.lattice_diagnostics(v, 8.0, 1.0)
            est_cl, est_cm = d["dCL"] + d["dCL_camber_def"], d["dCm"] + d["dCm_camber_def"]
            act_cl, act_cm = float(rc["CL"] - rm["CL"]), float(rc["Cm"] - rm["Cm"])
            assert abs(est_cl - act_cl) <= 0.05 * abs(act_cl) + 2e-5, (name, nc, d, act_cl)
            assert abs(est_cm - act_cm) <= 0.05 * abs(act_cm) + 2e-5, (name, nc, d, act_cm)
            if name == "e387":  # coordinates: the mesh camber is the camber, no definition gap
                assert d["dCL_camber_def"] == 0.0


def test_collocation_lattice_reports_no_camber_estimate():
    v, _ = _solve(_airfoils()["naca2412"], 10, "collocation")
    d = asb3d.lattice_diagnostics(v, 8.0, 1.0)
    assert d["dCL"] == 0.0 and d["dCm"] == 0.0


def test_undefined_camber_slope_is_flagged_not_estimated():
    xy = np.array(asb.Airfoil("naca2412").coordinates)
    xy[250, 0], xy[251, 0] = xy[251, 0], xy[250, 0]
    v, r = _solve(asb.Airfoil(name="folded", coordinates=xy), 10, "panel_mean")
    d = asb3d.lattice_diagnostics(v, 8.0, 1.0)
    assert math.isnan(d["dCL"]) and "single-valued" in d["camber_note"]
    flags = asb3d.lattice_flags(d, float(r["CL"]), "asb.vlm")
    assert [f.code for f in flags] == [asb3d.FLAG_CAMBER_BC]
    assert "could not be estimated" in flags[0].message


# --------------------------------------------------------------------------- adapter
def _native(options):
    ap = _wing_airplane(asb.Airfoil("naca2412"))
    return execute(
        default_registry().get("asb.vlm"),
        {"airplane": ap, "moment_ref_struct": [0.25, 0.0, 0.0]},
        {
            "conditions": [FlightCondition(velocity=30.0, alpha=math.radians(2.0))],
            "options": options,
        },
    )


def test_adapter_option_selects_the_normals_and_the_flag():
    base = {"spanwise_resolution": 4, "chordwise_resolution": 10}
    mean = _native({**base, "camber_normals": "panel_mean"})
    col = _native({**base, "camber_normals": "collocation"})
    assert mean.settings["options"]["camber_normals"] == "panel_mean"
    assert col.settings["options"]["camber_normals"] == "collocation"
    f = [x for x in mean.flags if x.code == asb3d.FLAG_CAMBER_BC]
    assert f and "camber_normals='collocation'" in f[0].message
    assert not [x for x in col.flags if x.code == asb3d.FLAG_CAMBER_BC]
    assert float(col["CL"][0]) > float(mean["CL"][0])  # 10 panels: panel-mean ~4 % low


def test_default_is_collocation_since_adapter_v7():
    """#118: the default changed by the pre-registered criterion (docs/modules/aero-adapters.md):
    a run without the option is the collocation run, bit for bit, and carries no camber flag."""
    base = {"spanwise_resolution": 4, "chordwise_resolution": 10}
    default = _native(base)
    col = _native({**base, "camber_normals": "collocation"})
    assert default.settings["options"]["camber_normals"] == "collocation"
    for k in ("CL", "CD", "CY", "Cl", "Cm", "Cn"):
        assert float(default[k][0]) == float(col[k][0]), k
    assert not [x for x in default.flags if x.code == asb3d.FLAG_CAMBER_BC]
    assert not any("was not applied" in w for w in default.warnings)


def _folded_airplane():
    xy = np.array(asb.Airfoil("naca2412").coordinates)
    xy[250, 0], xy[251, 0] = xy[251, 0], xy[250, 0]  # lower surface folds back
    return _wing_airplane(asb.Airfoil(name="folded", coordinates=xy))


def _run_native(ap, options):
    return execute(default_registry().get("asb.vlm"),
                   {"airplane": ap, "moment_ref_struct": [0.25, 0.0, 0.0]},
                   {"conditions": [FlightCondition(velocity=30.0, alpha=math.radians(2.0))],
                    "options": options})


def test_default_falls_back_to_panel_mean_where_the_camber_slope_is_undefined():
    """A section that is not single-valued in x has no camber slope. Left at the default, the
    run does not fail (as it did not before the default changed): it uses AeroSandbox's
    panel_mean rule, says so, and carries the unestimated camber flag. The result is the
    explicit panel_mean run."""
    base = {"spanwise_resolution": 4, "chordwise_resolution": 10}
    out = _run_native(_folded_airplane(), base)
    ref = _run_native(_folded_airplane(), {**base, "camber_normals": "panel_mean"})
    assert out.settings["options"]["camber_normals"] == "panel_mean"
    assert float(out["CL"][0]) == float(ref["CL"][0])
    assert any("default camber_normals='collocation' was not applied" in w
               and "single-valued" in w for w in out.warnings)
    (f,) = [x for x in out.flags if x.code == asb3d.FLAG_CAMBER_BC]
    assert "could not be estimated" in f.message


def test_explicit_collocation_is_refused_where_the_camber_slope_is_undefined():
    with pytest.raises(SolverInputError, match="single-valued"):
        _run_native(_folded_airplane(), {"spanwise_resolution": 4, "chordwise_resolution": 10,
                                         "camber_normals": "collocation"})


@pytest.mark.parametrize("adapter", ["asb.vlm", "asb.aerobuildup", "asb.liftingline"])
def test_unknown_option_keys_are_refused(adapter):
    """#118 item 4: a misspelt key used to run the default silently."""
    ap = _wing_airplane(asb.Airfoil("naca2412"))
    with pytest.raises(SolverInputError, match="unknown option"):
        execute(
            default_registry().get(adapter),
            {"airplane": ap, "moment_ref_struct": [0.25, 0.0, 0.0]},
            {
                "conditions": [FlightCondition(velocity=30.0, alpha=0.0)],
                "options": {"camber_normal": "collocation"},
            },
        )


@pytest.mark.parametrize("adapter", ["asb.vlm", "asb.aerobuildup", "asb.liftingline"])
def test_avl_lattice_keys_are_accepted_with_a_warning(adapter):
    """A graph that switches aero_lattice / aero_derivatives from avl to an AeroSandbox adapter
    keeps passing AVL's lattice options (#118 review N3): they are ignored and named in a
    warning, and the run equals one without them."""
    from aeroforge.solvers.aero.avl import DEFAULT_OPTIONS

    assert set(asb3d.AVL_LATTICE_OPTIONS) == set(DEFAULT_OPTIONS) - {"allow_uncored_overlap"}
    ap = _wing_airplane(asb.Airfoil("naca2412"))

    def go(options):
        return execute(
            default_registry().get(adapter),
            {"airplane": ap, "moment_ref_struct": [0.25, 0.0, 0.0]},
            {
                "conditions": [FlightCondition(velocity=30.0, alpha=math.radians(2.0))],
                "options": options,
            },
        )

    out = go({"nchord": 16, "nspan": 32})
    ref = go({})
    assert any("['nchord', 'nspan'] are AVL lattice options" in w for w in out.warnings)
    assert "nchord" not in out.settings["options"]
    assert float(out["CL"][0]) == float(ref["CL"][0])
    with pytest.raises(SolverInputError, match="unknown option"):  # others are still refused
        go({"nchord": 16, "nchords": 16})


def test_the_aero_lattice_template_settings_run_on_asb_vlm():
    """The template's aero_lattice node (#238) passes templates.AVL_LATTICE as options and,
    with convergence switched off, settings['convergence'] = False. Switched to asb.vlm the
    node still runs; both are named in warnings and change nothing."""
    from aeroforge.analyses.nodes.templates import AVL_LATTICE

    ap = _wing_airplane(asb.Airfoil("naca2412"))
    adapter = default_registry().get("asb.vlm")
    base = {"conditions": [FlightCondition(velocity=30.0, alpha=math.radians(2.0))]}
    view = {"airplane": ap, "moment_ref_struct": [0.25, 0.0, 0.0]}
    out = execute(adapter, view, {**base, "options": dict(AVL_LATTICE), "convergence": False})
    ref = execute(adapter, view, base)
    assert any("are AVL lattice options" in w for w in out.warnings)
    assert any("settings['convergence'] = False" in w for w in out.warnings)
    assert not any("convergence" in w for w in ref.warnings)
    assert float(out["CL"][0]) == float(ref["CL"][0])


def test_invalid_camber_normals_value_is_refused():
    with pytest.raises(SolverInputError, match="camber_normals"):
        _native({"camber_normals": "colocation"})
