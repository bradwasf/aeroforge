"""Experimental low-speed corrections for AVL. See docs/modules/avl-corrections.md."""

from __future__ import annotations

import math
from collections.abc import Mapping
from itertools import pairwise
from typing import TYPE_CHECKING

import numpy as np

from aeroforge.solvers.base import SolverInputError

if TYPE_CHECKING:
    from aeroforge.model import Aircraft
    from aeroforge.solvers.aero.avl import AvlSection


_THICKNESSES = (0.06, 0.09, 0.12, 0.15, 0.18, 0.21, 0.24)


def smooth_naca_claf(thickness: float) -> float:
    """Return incompressible section slope / (2π per radian) for AVL.

    Parameters
    ----------
    thickness
        Maximum thickness / chord, 0.06–0.24. Smooth NACA four- and five-digit
        sections near design lift, Re = 6 million. A family trend, not a polar.
    """
    if not 0.06 <= thickness <= 0.24:
        raise SolverInputError("R824 thickness/chord must be in [0.06, 0.24]")
    # NACA Report 824, Fig. 38(a), solid smooth curve, per degree.
    slope = np.interp(thickness, _THICKNESSES, [0.109, 0.1085, 0.107, 0.1055, 0.104, 0.1025, 0.099])
    return math.degrees(float(slope)) / math.tau


def _plain_flap_effectiveness(fraction: float) -> float:
    if not 0.10 <= fraction <= 0.80:
        raise SolverInputError("R721 plain flap chord fraction must be in [0.10, 0.80]")
    # NACA Report 721, Fig. 1(b), solid curve: minus dα/dδ at fixed normal force.
    measured = np.interp(
        fraction,
        [0.10, 0.15, 0.20, 0.25, 0.30, 0.35, 0.40, 0.45, 0.50, 0.60, 0.70, 0.80],
        [0.30, 0.38, 0.45, 0.51, 0.575, 0.63, 0.68, 0.725, 0.77, 0.845, 0.91, 0.96],
    )
    return float(measured)


def plain_flap_gain(fraction: float) -> float:
    """Return measured / ideal incidence effectiveness for a sealed plain flap.

    Parameters
    ----------
    fraction
        Flap chord / section chord, 0.10–0.80. Small deflections, low speed.
    """
    measured = _plain_flap_effectiveness(fraction)
    # Thin-airfoil lift response: integrate (1 - cos θ)/π from hinge to TE.
    theta = math.acos(2 * fraction - 1)
    return measured * math.pi / (math.pi - theta + math.sin(theta))


def _mean_claf(sections: list[AvlSection]) -> float:
    area = weighted = 0.0
    for a, b in pairwise(sections):
        # Exact integrals of c and c*CLAF, both factors linear in span.
        span = math.dist(a.le[1:], b.le[1:])
        area += span * (a.chord + b.chord) / 2
        weighted += span * (a.chord * (2 * a.claf + b.claf) + b.chord * (a.claf + 2 * b.claf)) / 6
    if not (0 < area < math.inf and 0 < weighted < math.inf):
        raise SolverInputError("R721 requires positive finite control area and section slope")
    return weighted / area


def flap_force_ratio(sections: list[AvlSection]) -> float:
    """Return R721's section slope divided by the control-area mean AVL slope.

    Parameters
    ----------
    sections
        Physical sections and control boundaries on one control, in span
        order. Structural coordinates and chord in m, CLAF dimensionless.
        Applies to a constant flap fraction in attached low-speed flow.
    """
    # R721 p. 6 gives 0.095 per degree for NACA 0009. Eq. (1) gives
    # dcn/dδ = (dcn/dα) τ. AVL already supplies its own section slope.
    return math.degrees(0.095) / (math.tau * _mean_claf(sections))


def lattice_flap_gain(
    sections: list[AvlSection], fraction: float, nchord: int, cspace: float
) -> float:
    """Return the R721 section normal-force slope divided by its finite-lattice counterpart.

    Parameters
    ----------
    sections
        Physical sections bounding and inside the control, ordered along the span.
        Structural coordinates and chords in m. One area-mean CLAF represents
        the control on a flat, incompressible two-dimensional section.
    fraction
        Sealed plain flap chord / section chord, constant in [0.10, 0.80].
        Small deflections, attached flow.
    nchord, cspace
        Number and spacing of chord panels in the AVL deck.
    """
    from aeroforge.solvers.aero.avl import AVL_LIMITS, _avl_cspacer

    measured = _plain_flap_effectiveness(fraction)
    if not 1 <= nchord <= AVL_LIMITS["NVMAX"] or not -3 <= cspace <= 3:
        raise SolverInputError("R721 requires a valid nchord and cspace in [-3, 3]")
    # Deck precision for SURFACE spacing and CONTROL hinge position.
    edge, vortex, point = _avl_cspacer(nchord, float(f"{cspace:.6g}"), _mean_claf(sections))
    if not np.all((edge[:-1] < vortex) & (vortex < point) & (point < edge[1:])):
        raise SolverInputError("R721 requires distinct, ordered chordwise lattice points")
    hinge = float(f"{1 - fraction:.12g}")
    # AVL 3.52 amake.f weights each panel by the fraction aft of the hinge.
    coverage = np.clip((edge[1:] - hinge) / np.diff(edge), 0, 1)

    # For unit chord and speed, A_ij = 1/(point_i - vortex_j) and A Γ = 2π coverage.
    # Lift slope = 2 sum Γ = 4π w·coverage. Obtain Aᵀ w = 1 by taking residues of
    # sum_i w_i/(point_i - z) = 1 - prod_j (z - vortex_j)/(z - point_j).
    # O(nchord) space, with no dense inverse or linear solve per control.
    def contribution(i: int) -> float:
        denominator = point[i] - point
        denominator[i] = 1.0
        weight = np.prod((point[i] - vortex) / denominator)
        return float(weight * coverage[i])

    slope = 4 * math.pi * math.fsum(contribution(int(i)) for i in np.flatnonzero(coverage))
    if not 0 < slope < math.inf:
        raise SolverInputError("R721 requires a positive finite lattice control response")
    # R721 Eq. (1), Fig. 1(b) and p. 6. Both slopes per radian.
    return measured * math.degrees(0.095) / slope


def section_factors(aircraft: Aircraft, factors: object) -> dict[str, float]:
    """Validate dimensionless AVL CLAF inputs keyed by canonical airfoil id."""
    used = {s.airfoil for w in aircraft.geometry.wings.values() for s in w.sections}
    if isinstance(factors, str) and factors == "smooth_naca":
        # Resolve on every translation, even when an edit retains the airfoil id.
        result = {}
        for key in sorted(used):
            naca = aircraft.airfoils[key].naca
            if not naca:
                raise SolverInputError(f"smooth_naca needs a NACA designation for {key!r}")
            result[key] = smooth_naca_claf(int(naca[-2:]) / 100)
        return result
    if not isinstance(factors, Mapping):
        raise SolverInputError(
            "claf_by_airfoil must map airfoil ids to factors or be 'smooth_naca'"
        )
    out = {}
    for key, v in factors.items():
        if key not in used:
            raise SolverInputError(f"claf_by_airfoil: unused airfoil {key!r}")
        # Narrower than AVL's parser (0, 2): keep each control point inside
        # its panel, strictly downstream of the quarter-panel vortex.
        if isinstance(v, bool) or not isinstance(v, int | float) or not 0 < v < 1.5:
            raise SolverInputError(f"claf_by_airfoil[{key!r}] must be in (0, 1.5)")
        out[key] = float(v)
    return out


def fuselage_pitch_slope(aircraft: Aircraft, area: float, chord: float) -> float:
    """Return the isolated closed fuselage contribution to Cm_α (per radian).

    Parameters
    ----------
    aircraft
        Structural-frame geometry (m), a slender fuselage with elliptical
        sections. Straight-axis approximation near zero angle of attack.
    area, chord
        Reference area (m²) and reference chord (m).
    """
    bodies = list(aircraft.geometry.bodies.values())
    if len(bodies) != 1 or bodies[0].role != "fuselage":
        raise SolverInputError("slender_body_pitch requires one fuselage and no other bodies")
    stations = bodies[0].stations
    if any(s.shape != "ellipse" for s in stations) or any(
        s.width or s.height for s in (stations[0], stations[-1])
    ):
        raise SolverInputError("slender_body_pitch requires elliptical sections and closed ends")
    if not (math.isfinite(area) and math.isfinite(chord) and area > 0 and chord > 0):
        raise SolverInputError("fuselage pitch requires positive finite reference area and chord")
    # Integrate π w h / 4 exactly for linearly lofted elliptical stations.
    volume = (
        math.pi
        / 24
        * math.fsum(
            (b.center[0] - a.center[0])
            * (
                2 * a.width * a.height
                + a.width * b.height
                + b.width * a.height
                + 2 * b.width * b.height
            )
            for a, b in pairwise(stations)
        )
    )
    length = stations[-1].center[0] - stations[0].center[0]
    if not math.isfinite(volume) or volume <= 0:
        raise SolverInputError("fuselage must enclose a positive finite volume")
    # Munk, NACA R184 pp. 11–12: spheroid of equal length and volume,
    # V = π L D² / 6. Interpolate k₂ − k₁ from Table I, p. 20.
    ratio = length * math.sqrt((math.pi / 6 * length) / volume)
    if not 1 <= ratio <= 9.97:
        raise SolverInputError("equivalent spheroid L/D outside R184 finite rows [1, 9.97]")
    delta = np.interp(
        ratio,
        [1, 1.5, 2, 2.51, 2.99, 3.99, 4.99, 6.01, 6.97, 8.01, 9.02, 9.97],
        [0, 0.316, 0.493, 0.607, 0.681, 0.778, 0.836, 0.873, 0.897, 0.916, 0.930, 0.939],
    )
    scale = area * chord
    if not math.isfinite(scale) or scale <= 0 or not math.isfinite(2 * volume / scale):
        raise SolverInputError("invalid fuselage volume / reference scale")
    return 2 * float(delta) * volume / scale


def isolated_wing_slope(
    avl_slope: float, mach: float, taper: float, root_thickness: float, tip_thickness: float
) -> float:
    """Estimate CL_α [1/rad] for an unswept trapezoid, retaining AVL induced incidence.

    Parameters
    ----------
    avl_slope
        Original thin-section AVL wing slope [1/rad] in the linear lift range.
    mach
        Mach number of that solution, 0–0.3.
    taper
        Tip chord divided by root chord, positive.
    root_thickness, tip_thickness
        Smooth NACA section thickness ratios (0.06–0.24), linear in span.
    """
    if not math.isfinite(avl_slope) or avl_slope <= 0 or not 0 <= mach <= 0.3:
        raise SolverInputError("need a positive finite AVL slope and Mach in [0, 0.3]")
    if not math.isfinite(taper) or taper <= 0:
        raise SolverInputError("need a positive finite tip/root chord ratio")
    if not (0.06 <= root_thickness <= 0.24 and 0.06 <= tip_thickness <= 0.24):
        raise SolverInputError("R824 thickness/chord must be in [0.06, 0.24]")
    # For an increment in CL take dcl ≈ dCL across the span. Add the
    # area-weighted extra incidence per unit lift to the AVL inverse slope.
    # Split at the chart knots. Within each interval c and a₀ are linear,
    # and 1/a₀ is smooth. Gauss weights sum to 2, cancelling the mean
    # chord's factor 1/2.
    lo, hi = sorted((root_thickness, tip_thickness))
    dt = tip_thickness - root_thickness
    cuts = sorted((t - root_thickness) / dt for t in _THICKNESSES if lo < t < hi)
    x, w = np.polynomial.legendre.leggauss(8)
    mean = 0.0
    for left, right in pairwise([0.0, *cuts, 1.0]):
        eta = left + (1 + x) * (right - left) / 2
        extra = np.array([1 / smooth_naca_claf(root_thickness + float(e) * dt) - 1 for e in eta])
        mean += (right - left) * float(w @ (((1 - eta) + eta * taper) / (1 + taper) * extra))
    return 1 / (1 / avl_slope + math.sqrt(1 - mach * mach) / math.tau * mean)
