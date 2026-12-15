"""Finite-chord sealed control normalisation. See docs/modules/avl-corrections.md."""

import math

import numpy as np
import pytest
from aero_canonical import conventional, rectangular_wing, tapered_swept_wing

from aeroforge.model import Aircraft, load_aircraft
from aeroforge.solvers import SolverInputError, execute
from aeroforge.solvers.aero.avl import AvlAdapter, _avl_cspacer, aircraft_to_avl
from aeroforge.solvers.aero.avl_corrections import lattice_flap_gain

# NACA R721 p. 6 and Fig. 1(b), Eq. (1) evaluated at two chart knots.
SLOPE = math.degrees(0.095)
TAU = {0.25: 0.51, 0.40: 0.68}
OPTION = {"sealed_plain_flaps": "lattice_section_force"}


def _dense_slope(n: int, spacing: float, claf: float, fraction: float) -> float:
    """Direct boundary-condition solve, unit speed, unit chord, slope per radian."""
    edge, vortex, point = _avl_cspacer(n, spacing, claf)
    # Each infinite bound vortex produces w = Γ/(2π Δx). Impose the panel's
    # mean slope, one over the deflected portion, zero forward of the hinge.
    influence = 1 / (math.tau * (point[:, None] - vortex[None, :]))
    aft = np.maximum(0, edge[1:] - np.maximum(edge[:-1], 1 - fraction))
    circulation = np.linalg.solve(influence, aft / np.diff(edge))
    return 2 * float(circulation.sum())  # Kutta–Joukowski, divided by ρ/2


@pytest.mark.oracle
def test_lattice_gain_vs_direct_section_solve() -> None:
    # Allow 1e-10 relative for subtracting close cosine points at the ends
    # (condition factor O(n²)) and accumulating the products in float64.
    errors = []
    for claf in (0.7, 1.0, 1.1):
        sections = (
            aircraft_to_avl(rectangular_wing(), options={"claf_by_airfoil": {"af": claf}})
            .surfaces[0]
            .sections
        )
        for spacing in (0, 1, -2, 2):
            for n in (1, 2, 4, 8, 16, 32, 64, 128):
                for fraction, tau in TAU.items():
                    gain = lattice_flap_gain(sections, fraction, n, spacing)
                    response = _dense_slope(n, spacing, claf, fraction) * gain
                    errors.append(abs(response / (SLOPE * tau) - 1))
    print(f"section solves={len(errors)}, maximum relative error={max(errors):.6g}")
    assert max(errors) <= 1e-10


def test_tapered_section_mean_and_uniform_single_panel() -> None:
    # c=1−t/2, f=1−t/4 across a full-span control yield
    # ∫c f dt / ∫c dt = (1−3/8+1/24)/(3/4) = 8/9.
    doc = rectangular_wing().to_canonical_dict()
    doc["airfoils"]["tip"] = {"naca": "0012"}
    doc["geometry"]["wings"]["wing"]["sections"][1].update(airfoil="tip", chord=0.5)
    sections = (
        aircraft_to_avl(load_aircraft(doc), options={"claf_by_airfoil": {"tip": 0.75}})
        .surfaces[0]
        .sections
    )
    # One panel gives Γ = 2π (x_cp − x_v) r, x_cp − x_v = f/2.
    gain = lattice_flap_gain([s for s in sections if not s.inserted], 0.25, 1, 0)
    expected = SLOPE * TAU[0.25] / (math.tau * (8 / 9) * 0.25)
    assert gain == pytest.approx(expected, rel=1e-10)


@pytest.mark.parametrize(
    "options", [{"nchord": 0}, {"nchord": math.inf}, {"cspace": 4}, {"cspace": math.nan}]
)
def test_invalid_control_lattice(options: dict[str, float]) -> None:
    with pytest.raises(SolverInputError, match=r"nchord|cspace"):
        aircraft_to_avl(rectangular_wing(aileron=True), options={**OPTION, **options})


@pytest.mark.oracle
@pytest.mark.skipif(not AvlAdapter().detect().available, reason="requires project-local AVL")
def test_all_control_channels_on_study_decks() -> None:
    # Both fixtures use 12% sections. NACA R824 Fig. 38(a), smooth curve.
    claf = math.degrees(0.107) / math.tau
    errors = []
    for ac in (conventional(), tapered_swept_wing()):
        baseline = aircraft_to_avl(ac)
        signs = {
            c.name: (c.gain, c.sgn_dup)
            for s in baseline.surfaces
            for sec in s.sections
            for c in sec.controls
        }
        case = AvlAdapter().translate(
            ac,
            {
                "conditions": [{"velocity": 40, "alpha": 0.0}],
                "options": {**OPTION, "claf_by_airfoil": "smooth_naca"},
            },
        )
        assert len(case.study) == 4
        for deck in [case.geometry, *case.study]:
            assert set(deck.control_gain_sign) == set(signs)
            for surf in deck.surfaces:
                for sec in surf.sections:
                    for c in sec.controls:
                        sign, parity = signs[c.name]
                        assert c.sgn_dup == parity
                        assert c.gain == deck.control_gain_sign[c.name]
                        r = 1 - c.xhinge
                        slope = _dense_slope(surf.nchord, surf.cspace, claf, r)
                        errors.append(abs(c.gain * slope / (sign * SLOPE * TAU[r]) - 1))
    # Conversion to six significant digits for CONTROL costs up to 5e-6
    # relative, plus margin for the independent linear solve.
    print(f"control lines={len(errors)}, maximum relative error={max(errors):.6g}")
    assert max(errors) <= 6e-6


def _full_span_flap(span: float) -> Aircraft:
    doc = rectangular_wing(span=span).to_canonical_dict()
    doc["geometry"]["wings"]["wing"]["control_surfaces"] = {
        "flp": {
            "kind": "flap",
            "chord_fraction": 0.25,
            "eta_start": 0,
            "eta_end": 1,
            "deflection_min": 0,
            "deflection_max": 0.6,
        }
    }
    return load_aircraft(doc)


def _finite_wing_slope(n: int, spacing: float, claf: float) -> float:
    """Solve a full wing of eight uniform, unit-span strips by Biot–Savart."""
    edge, vortex, point = _avl_cspacer(n, spacing, claf)
    dx = np.tile(point[:, None] - vortex[None, :], (8, 8))
    y = np.repeat(np.arange(8), n)
    dy = y[:, None] - y[None, :]

    def endpoint(h: np.ndarray) -> np.ndarray:
        # h is the signed spanwise separation to one horseshoe endpoint.
        # With R²=x²+h², the finite bound leg gives h/(xR) and the wake
        # leg gives (1+x/R)/h, summing to (1+R/x)/h before division by 4π.
        return (1 + np.hypot(dx, h) / dx) / h

    downwash = (endpoint(dy + 0.5) - endpoint(dy - 0.5)) / (4 * math.pi)
    gain = SLOPE * TAU[0.25] / _dense_slope(n, spacing, claf, 0.25)
    rhs = np.maximum(0, edge[1:] - np.maximum(edge[:-1], 0.75)) / np.diff(edge)
    circulation = np.linalg.solve(downwash, np.tile(rhs * gain, 8))
    return 2 * float(circulation.sum()) / 8


@pytest.mark.oracle
@pytest.mark.skipif(not AvlAdapter().detect().available, reason="requires project-local AVL")
def test_full_span_flap_against_finite_wing_solve() -> None:
    # 1e−4 relative allows CONTROL rounding (5e−6) and AVL's Leishman
    # vortex core absent above. Its local influence is O((core/dx)^4),
    # core=1e−4 strip widths, dx≥0.0015 chord on these unit-width strips.
    errors = []
    ac = _full_span_flap(8)
    for n in (4, 8, 16, 32):
        for spacing in (0, 1):
            for claf in (0.9, 1.0):
                result = execute(
                    AvlAdapter(),
                    ac,
                    {
                        "conditions": [{"velocity": 40, "alpha": 0.0}],
                        "mach": 0.0,
                        "derivatives": True,
                        "convergence": False,
                        "options": {
                            **OPTION,
                            "nchord": n,
                            "cspace": spacing,
                            "nspan": 4,
                            "sspace": 0,
                            "claf_by_airfoil": {"af": claf},
                        },
                    },
                )
                slope = float(result["CL_delta_flap"][0])
                errors.append(abs(slope / _finite_wing_slope(n, spacing, claf) - 1))
                print(
                    f"n={n} cspace={spacing} claf={claf} slope={slope:.9g}, relative error={errors[-1]:.6g}"
                )
    assert max(errors) <= 1e-4


@pytest.mark.skipif(not AvlAdapter().detect().available, reason="requires project-local AVL")
def test_collocation_inside_same_component_core_rejected() -> None:
    # Eight strips on span 1e5 m make the AVL core 1.25 m, exceeding
    # the entire 1 m chord. CORE 0 0 only affects other components.
    with pytest.raises(SolverInputError, match="bound vortex core"):
        AvlAdapter().translate(
            _full_span_flap(1e5),
            {
                "conditions": [{"velocity": 40, "alpha": 0.0}],
                "options": {**OPTION, "nchord": 4, "nspan": 4, "sspace": 0, "vortex_core": (0, 0)},
                "convergence": False,
            },
        )
