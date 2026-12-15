"""Experimental AVL corrections. References and derivations in docs/modules/avl-corrections.md."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from aero_canonical import conventional, rectangular_wing

from aeroforge.model import Aircraft, load_aircraft
from aeroforge.solvers import SolverInputError, execute
from aeroforge.solvers.aero.avl import (
    CORRECTION_DEFAULTS,
    DEFAULT_OPTIONS,
    AvlAdapter,
    aircraft_to_avl,
    avl_lattice,
)
from aeroforge.solvers.aero.avl_corrections import (
    fuselage_pitch_slope,
    isolated_wing_slope,
    plain_flap_gain,
    smooth_naca_claf,
)

# Arithmetic checks against the transcribed inputs, not the precision of
# the plots. Allow 1e-12 relative for integration and unit-conversion roundoff.
ROUND = 1e-12


def _body(scale: float = 1.0) -> Aircraft:
    # At unit scale, two circular cones of radius 1, total length 6, volume 2π. The equal-
    # volume spheroid has D²=6V/(πL)=2, so L/D=3√2.
    doc = rectangular_wing().to_canonical_dict()
    doc["geometry"]["bodies"] = {
        "fuselage": {
            "role": "fuselage",
            "stations": [
                {"center": [x * scale, 0, 0], "width": d * scale, "height": d * scale}
                for x, d in [(0, 0), (3, 2), (6, 0)]
            ],
        }
    }
    return load_aircraft(doc)


def test_pitch_volume_and_fineness() -> None:
    # NACA R184 p.20, Table I rows (3.99, .778) and (4.99, .836).
    k = 0.778 + (3 * math.sqrt(2) - 3.99) * (0.836 - 0.778)
    assert fuselage_pitch_slope(_body(), 10, 1) == pytest.approx(4 * math.pi * k / 10, rel=ROUND)
    doc = _body().to_canonical_dict()
    doc["geometry"]["bodies"]["fuselage"]["stations"][-1]["width"] = 0.1
    with pytest.raises(SolverInputError, match="closed ends"):
        fuselage_pitch_slope(load_aircraft(doc), 10, 1)


def test_section_inputs_and_ideal_limit() -> None:
    # NACA R824 Fig. 38(a) smooth curve at t/c=.12; R721 Fig. 1(b)
    # solid curve at half chord, where θ_h=π/2, ideal τ=1/2 + 1/π.
    a12 = math.degrees(0.107)
    assert smooth_naca_claf(0.12) * math.tau == pytest.approx(a12, rel=ROUND)
    assert plain_flap_gain(0.5) == pytest.approx(0.77 / (0.5 + 1 / math.pi), rel=ROUND)
    # With no induced incidence and constant thickness, the wing must
    # recover the compressibility-scaled section slope at any taper.
    beta = math.sqrt(1 - 0.2**2)
    assert isolated_wing_slope(math.tau / beta, 0.2, 0.35, 0.12, 0.12) == pytest.approx(
        a12 / beta, rel=ROUND
    )
    # Uniform chord, linear thickness spanning multiple R824 chart knots.
    # The interval mean of 1/a₀ for linear a₀ is ln(a₂/a₁)/(a₂−a₁).
    a15, a18 = map(math.degrees, (0.1055, 0.104))
    inverse = (math.log(a15 / a12) / (a15 - a12) + math.log(a18 / a15) / (a18 - a15)) / 2
    assert isolated_wing_slope(math.tau, 0, 1, 0.18, 0.12) == pytest.approx(1 / inverse, rel=ROUND)
    with pytest.raises(SolverInputError):
        isolated_wing_slope(5, 0.2, 0.35, 0.25, 0.12)
    with pytest.raises(SolverInputError):
        plain_flap_gain(0.09)


@pytest.mark.parametrize(
    "options",
    [
        {"claf_by_airfoil": value}
        for value in (None, {"typo": 1}, {"af": 0}, {"af": True}, {"af": float("nan")}, {"af": 1.5})
    ]
    + [
        {"slender_body_pitch": True},
        {"sealed_plain_flaps": "false"},
        {"sealed_plain_flap": True},  # typo must not silently use the ideal control
        {"claf_by_airfoil": {"af": 0.95}, "nchord": math.inf},
    ],
)
def test_invalid_options(options: dict[str, Any]) -> None:
    with pytest.raises(SolverInputError):
        aircraft_to_avl(rectangular_wing(), options=options)


@pytest.mark.parametrize("factor", [1e-20, math.nextafter(1.5, 0)])
def test_claf_must_resolve_inside_panel_at_deck_precision(factor: float) -> None:
    # Uniform spacing puts the control point at 0.25 + 0.5 f of each panel.
    # In double precision the first f vanishes on addition. Formatting the
    # second to 12 significant digits puts the point on the downstream edge.
    options = {"claf_by_airfoil": {"af": factor}, "nchord": 4, "cspace": 0}
    with pytest.raises(SolverInputError, match="CLAF"):
        aircraft_to_avl(rectangular_wing(), options=options)


def test_deck_and_reconstructed_lattice() -> None:
    ac = rectangular_wing(aileron=True)
    opts = {"nchord": 1, "nspan": 10, "cspace": 0}
    base = aircraft_to_avl(ac, options=opts)
    assert "CLAF" not in base.to_avl_text()
    g = aircraft_to_avl(ac, options={**opts, "claf_by_airfoil": {"af": 0.95}})
    # root, aileron break and tip. For one uniform panel AVL's
    # collocation point is x_vortex + 0.5 * CLAF (sgutil.f CSPACER).
    assert g.to_avl_text().count("CLAF\n0.95\n") == 3
    lattice = avl_lattice(g.surfaces[0])
    np.testing.assert_allclose(lattice.rc[:, 0], 0.25 + 0.5 * 0.95, rtol=ROUND, atol=0)


def test_tapered_slope_interpolation_without_twist_or_camber() -> None:
    """Pure CLAF variation can require extra sections even on a flat wing."""
    from aeroforge.solvers.aero.avl import CLAF_INTERP_TOL, FLAG_SECTION_INTERP

    doc = rectangular_wing().to_canonical_dict()
    doc["airfoils"]["tip"] = {"naca": "0012"}
    doc["geometry"]["wings"]["wing"]["sections"][1].update(airfoil="tip", chord=0.25)
    ac = load_aircraft(doc)
    # Synthetic c=f=1−3t/4. AVL's chord weighting gives relative error
    # (9/16)t(1−t)/(1−3t/4)^2. Its maximum at t=4/5 is 9/16.
    opts = {"claf_by_airfoil": {"tip": 0.25}, "sspace": 0}
    coarse = aircraft_to_avl(ac, options={**opts, "nspan": 1})
    error = coarse.section_interp["wing"]["max_claf_relative"]
    assert error == pytest.approx(9 / 16, rel=ROUND)
    assert FLAG_SECTION_INTERP in {flag.code for flag in coarse.flags}
    # With 32 uniform strips, |Δc|=|Δf|=3/128 and c,f ≥ 1/4.
    # Thus t(1−t)|Δc Δf|/(cf) ≤ 4(3/128)^2 < the 1% slope tolerance.
    fine = aircraft_to_avl(ac, options={**opts, "nspan": 32})
    info = fine.section_interp["wing"]
    assert info["inserted"] == 31
    assert info["max_claf_relative"] <= 4 * (3 / 128) ** 2 < CLAF_INTERP_TOL
    assert FLAG_SECTION_INTERP not in {flag.code for flag in fine.flags}
    for sec in fine.surfaces[0].sections:
        assert sec.claf == pytest.approx(sec.chord, rel=ROUND)


@pytest.mark.skipif(not AvlAdapter().detect().available, reason="requires project-local AVL")
def test_deck_settings_are_independent_snapshots() -> None:
    adapter, ac = AvlAdapter(), rectangular_wing()
    settings = {
        "conditions": [{"velocity": 40.0, "alpha": 0.05}],
        "mach": 0.1,
        "convergence": False,
    }
    baseline = adapter.translate(ac, settings)
    assert baseline.options["claf_by_airfoil"] is not CORRECTION_DEFAULTS["claf_by_airfoil"]
    assert baseline.options["nspan_by_surface"] is not DEFAULT_OPTIONS["nspan_by_surface"]
    inputs = {"claf_by_airfoil": {"af": 0.95}, "nspan_by_surface": {"wing": 8}}
    settings["options"] = inputs
    case = adapter.translate(ac, settings)
    result = execute(adapter, ac, settings)
    # Caller edits must leave the options consistent with the deck already written.
    inputs["claf_by_airfoil"]["af"] = 1.0
    inputs["nspan_by_surface"]["wing"] = 16
    for options in (case.options, result.settings["options"]):
        assert options["claf_by_airfoil"]["af"] == case.geometry.surfaces[0].sections[0].claf
        assert options["nspan_by_surface"]["wing"] == case.geometry.surfaces[0].nspan


@pytest.mark.oracle
@pytest.mark.skipif(not AvlAdapter().detect().available, reason="requires project-local AVL")
def test_corrected_deck_against_avl() -> None:
    def run(ac: Aircraft, **options: Any) -> Any:
        return execute(
            AvlAdapter(),
            ac,
            {
                "options": {"nchord": 6, "nspan": 12, **options},
                "conditions": [{"velocity": 40.0, "alpha": 0.05}],
                "mach": 0.1,
                "derivatives": True,
                "convergence": False,
            },
        )

    # Identical solver calls except for an analytic pure couple. The additive
    # moment and its derivative are exact to the arithmetic tolerance above.
    raw, body = run(_body()), run(_body(), slender_body_pitch=True)
    d = fuselage_pitch_slope(_body(), 10, 1)
    assert body["Cm"][0] - raw["Cm"][0] == pytest.approx(d * math.sin(0.1) / 2, rel=ROUND)
    delta = d * math.cos(0.1)
    assert body["Cm_alpha"][0] - raw["Cm_alpha"][0] == pytest.approx(delta, rel=ROUND)
    assert body["x_np_struct"][0] - raw["x_np_struct"][0] == pytest.approx(
        -delta / raw["CN_alpha"][0], rel=ROUND
    )
    assert body["x_np_avl_struct"][0] == raw["x_np_avl_struct"][0]
    assert run(_body(), claf_by_airfoil={"af": 0.95})["CL_alpha"][0] < raw["CL_alpha"][0]
    # Extreme scale separation checks the arithmetic only. Same AVL deck
    # and constant fineness, so the external moment and slope grow as volume.
    # Both exceed the raw lifting-surface sanity limits at this scale.
    scale = 30.0
    large = run(_body(scale), slender_body_pitch=True)
    for key in ("Cm", "Cm_alpha"):
        expected = (body[key][0] - raw[key][0]) * scale**3
        assert large[key][0] - raw[key][0] == pytest.approx(expected, rel=ROUND, abs=0)

    # At neutral controls AVL's linearised response scales with the signed
    # deck gain. Allow 1e-5 relative for 6-significant-digit CONTROL formatting.
    ideal, sealed = run(conventional()), run(conventional(), sealed_plain_flaps=True)
    for key, fraction in [
        ("Cl_delta_aileron", 0.25),
        ("Cm_delta_elevator", 0.4),
        ("Cn_delta_rudder", 0.4),
    ]:
        assert sealed[key][0] / ideal[key][0] == pytest.approx(plain_flap_gain(fraction), rel=1e-5)


@pytest.mark.skipif(not AvlAdapter().detect().available, reason="requires project-local AVL")
def test_nonfinite_mach_rejected_before_solving() -> None:
    with pytest.raises(SolverInputError, match="Mach"):
        AvlAdapter().translate(
            rectangular_wing(),
            {
                "conditions": [{"velocity": 40.0, "alpha": 0.05}],
                "mach": math.nan,
                "options": {"claf_by_airfoil": {"af": 0.95}},
            },
        )


@pytest.mark.oracle
def test_ladson_independent_section_holdout(monkeypatch: pytest.MonkeyPatch) -> None:
    """Require improvement on every eligible free-transition block of TM-4074 Table I."""
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "validation/scripts"))
    import section_holdout

    # The script checks the three Reynolds numbers, ±6° fit and strict error
    # reduction per case. The ±4° fit is only a sensitivity diagnostic.
    assert section_holdout.main() == 0


@pytest.mark.slow
@pytest.mark.oracle
@pytest.mark.skipif(not AvlAdapter().detect().available, reason="requires project-local AVL")
@pytest.mark.parametrize("mach_bound", [None, "min", "max"], ids=["nominal", "low", "high"])
def test_neely_section_slope_comparison(
    monkeypatch: pytest.MonkeyPatch, mach_bound: str | None
) -> None:
    """Retain the ±10% TN 1270 band and reduce both bias magnitude and absolute error."""
    import importlib.util
    from statistics import fmean

    pytest.importorskip("aerosandbox", reason="benchmark requires the aero extra")
    root = Path(__file__).resolve().parents[1] / "validation"
    monkeypatch.syspath_prepend(str(root / "benchmarks"))
    spec = importlib.util.spec_from_file_location(
        "section_study", root / "scripts/avl_section_study.py"
    )
    assert spec and spec.loader
    study = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(study)
    data, outside = study.compare(mach_bound=mach_bound)
    # Original TN 1270 bands on all four quantities. The isolated method
    # inherits the baseline zero crossing and moment relation.
    assert not outside["baseline"], outside["baseline"]
    assert not outside["isolated"], outside["isolated"]
    raw = data["baseline"]
    assert len(raw) == 7  # TN 1270 Table II, all seven smooth wings
    for method in ("isolated", "claf"):
        errors = data[method]
        assert len(errors) == len(raw)
        assert max(map(abs, errors)) <= study.score.ACCEPTANCE_TOL["CL_alpha"][1]
        assert abs(fmean(errors)) < abs(fmean(raw))
        assert fmean(map(abs, errors)) < fmean(map(abs, raw))


def test_lift_factors_follow_naca_edits_and_flap_gain() -> None:
    opts = {"claf_by_airfoil": "smooth_naca", "sealed_plain_flaps": "section_force"}
    for naca, slope in (("0012", 0.107), ("0018", 0.104)):
        # Same id "af". R824 Fig. 38(a) slopes, R721 Eq. (1) and p. 6.
        deck = aircraft_to_avl(rectangular_wing(naca=naca, aileron=True), options=opts)
        for sec in deck.surfaces[0].sections:
            assert sec.claf * math.tau == pytest.approx(math.degrees(slope), rel=ROUND)
        # CONTROL is serialized to six significant digits, at most 5e-6 relative.
        expected = plain_flap_gain(0.25) * 0.095 / slope
        assert deck.control_gain_sign["ail"] == pytest.approx(expected, rel=5e-6)
    with pytest.raises(SolverInputError, match="thickness"):
        aircraft_to_avl(rectangular_wing(naca="0025"), options=opts)


def test_control_response_taper_integral() -> None:
    from aeroforge.solvers.aero.avl import AvlSection
    from aeroforge.solvers.aero.avl_corrections import flap_force_ratio

    # Synthetic c=2−η, CLAF=1−η/2. Then ∫c=3/2 and ∫c·CLAF=7/6.
    # Subdividing the straight segment must give the same gain. The input
    # slope 0.095/degree is the measured R721 p. 6 normal-force slope.
    def station(eta: float) -> AvlSection:
        return AvlSection((0, eta, 0), 2 - eta, 0, ("naca", "0012"), claf=1 - eta / 2)

    for points in ([0, 1], [1, 0.25, 0]):
        assert flap_force_ratio([station(x) for x in points]) == pytest.approx(
            math.degrees(0.095) * 9 / (7 * math.tau), rel=ROUND
        )
    with pytest.raises(SolverInputError):
        flap_force_ratio([station(0), station(0)])


def test_orthogonal_tail_junction_requires_a_common_edge() -> None:
    # Synthetic conventional fixture's horizontal tail root spans x=[4.5,5.3].
    # The modified fin spans [5,6], intersects over 0.3 m, and neither
    # chord contains the other. AVL manual COMPONENT describes a shared tail.
    def grouped(x: float, z: float, enabled: bool) -> bool:
        doc = conventional().to_canonical_dict()
        doc["geometry"]["wings"]["fin"]["sections"][0]["leading_edge"] = [x, 0, z]
        deck = aircraft_to_avl(load_aircraft(doc), options={"join_partial_tails": enabled})
        ids = {s.name: s.component for s in deck.surfaces}
        assert ids["wing"] != ids["htail"]
        return ids["fin"] == ids["htail"]

    assert not grouped(5.0, 0.2, False)
    assert grouped(5.0, 0.2, True)
    assert not grouped(5.3, 0.2, True)  # corner only
    assert not grouped(5.0, 0.21, True)  # gap


def test_trim_jacobian_and_singular_inputs() -> None:
    from aeroforge.analyses.nodes.aero_solver import _trim_increment

    # Synthetic CL = 2α + δ, Cm = −α − 3δ at the origin. At CL=0.5
    # and Cm=0, δ=−α/3 gives α=0.3 and δ=−0.1 exactly in real arithmetic.
    jac = dict(CL=0, Cm=0, CL_alpha=2, CL_delta_elevator=1, Cm_alpha=-1, Cm_delta_elevator=-3)
    assert _trim_increment(jac, 0.5) == pytest.approx((0.3, -0.1), rel=ROUND)
    with pytest.raises(ValueError, match="singular"):
        _trim_increment({**jac, "Cm_delta_elevator": -0.5}, 0.5)
    with pytest.raises(ValueError, match="finite"):
        _trim_increment({**jac, "CL": math.nan}, 0.5)


@pytest.mark.oracle
@pytest.mark.skipif(not AvlAdapter().detect().available, reason="requires project-local AVL")
def test_trailing_leg_option_on_all_meshes() -> None:
    from dataclasses import replace

    from aeroforge.solvers.aero.avl import benchmark_point

    # 3.52 avl.f initialises LTRFORCE false and aoper.f toggles on T.
    # Exactly one toggle per process, after requesting body rates.
    solver = AvlAdapter()
    for enabled in (True, False):
        case = solver.translate(
            rectangular_wing(),
            {
                "conditions": [{"velocity": 40, "alpha": 0.02}],
                "options": {"trailing_leg_forces": enabled},
            },
        )
        assert case.study
        for mesh in [case.geometry, *case.study]:
            script = solver.command_script(replace(case, geometry=mesh))
            assert script.splitlines().count("t") == int(enabled)
            assert ("oper\no\nr\nt\n\nmrf" in script) == enabled
        if enabled:
            assert "experimental" in benchmark_point(case)[1]
