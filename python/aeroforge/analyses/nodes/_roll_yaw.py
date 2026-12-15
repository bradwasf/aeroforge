"""Wing yaw due to roll, in the ideal-polar, small-sweep limit of SUBRYW.

Source [DIGITAL-DATCOM]. See docs/modules/roll-yaw.md for derivation and limits.
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

import numpy as np

if TYPE_CHECKING:
    from aeroforge.model import Aircraft


# Fig. 7.1.2.3-12, decoded from X12312, X22312 and Y12312 by the source's
# YUP convention. Rows run from low to high *exposed* taper. Each entry is
# 10^6 times the increment in Cn_p per degree of geometric tip-minus-root twist.
_TAPER = (0.0, 0.2, 0.4, 0.6, 0.8, 1.0)
_ASPECT = (2.02, 3.07, 4.04, 5.02, 6.03, 8.08, 10.0, 12.0)
_TWIST = (
    (-38.7, 127, 264, 371, 473, 661, 827, 994),
    (-548, -303, -97.9, 78.1, 231, 499, 724, 919),
    (-777, -520, -300, -113, 53.3, 337, 590, 825),
    (-885, -655, -450, -256, -94.9, 195, 454, 705),
    (-941, -724, -541, -382, -238, 3.39, 218, 422),
    (-968, -781, -626, -494, -388, -197, -31.9, 113),
)


def _twist_slope(taper: float, aspect: float) -> float:
    """Return the SUBRYW twist factor per radian without chart extrapolation."""
    if not (_TAPER[0] <= taper <= _TAPER[-1] and _ASPECT[0] <= aspect <= _ASPECT[-1]):
        raise ValueError("wing taper or aspect ratio outside DATCOM Fig. 7.1.2.3-12")
    rows = [np.interp(aspect, _ASPECT, row) for row in _TWIST]
    return math.degrees(1e-6 * float(np.interp(taper, _TAPER, rows)))


def roll_yaw(model: Aircraft, mach: float, wing_cl: float) -> float:
    """Estimate wing Cn_p on stability axes, per unit p b_ref/(2V).

    Parameters
    ----------
    model
        Aircraft with a straight-taper, symmetric main wing, one fuselage
        and aircraft reference dimensions in SI. Use after lateral geometry
        validation, for attached low-speed flow and near-zero quarter-chord sweep.
    mach
        Mach number between zero and 0.3.
    wing_cl
        Lift of the wing alone divided by dynamic pressure and the *aircraft*
        reference area. Exclude the tail and any other lifting surfaces.
    """
    g = model.geometry
    ref = g.reference
    wings = [w for w in g.wings.values() if w.role == "main_wing"]
    if (
        ref is None
        or len(wings) != 1
        or not wings[0].symmetric
        or len(wings[0].sections) != 2
        or len(g.bodies) != 1
        or next(iter(g.bodies.values())).role != "fuselage"
    ):
        raise ValueError("wing yaw due to roll requires a symmetric straight taper and fuselage")
    if not (0 <= mach <= 0.3 and math.isfinite(wing_cl)):
        raise ValueError("wing yaw due to roll requires low Mach and finite wing lift")
    root, tip = wings[0].sections
    x0, y0, _ = root.leading_edge
    x1, half, _ = tip.leading_edge
    dx = x1 - x0 + (tip.chord - root.chord) / 4
    if y0 != 0 or half <= 0 or abs(math.atan2(dx, half)) > math.radians(5):
        raise ValueError("wing yaw due to roll requires a centred, nearly unswept wing")

    # SUBRYW uses A(27) (tip / chord at the fuselage side) and A(120)
    # (total aspect ratio). Match the quarter-chord width used by buildup().
    stations = next(iter(g.bodies.values())).stations
    x = [s.center[0] for s in stations]
    station = x0 + root.chord / 4
    if not x or not x[0] <= station <= x[-1] or not np.all(np.diff(x) > 0):
        raise ValueError("wing quarter chord must lie within ordered fuselage stations")
    width = float(np.interp(station, x, [s.width for s in stations]))
    span = 2 * half
    buried = width / span
    if not 0 < buried <= 0.3:
        raise ValueError("SUBRYW requires a fuselage width up to 30% of the span")
    exposed = root.chord + (tip.chord - root.chord) * buried
    area = (root.chord + tip.chord) * half
    aspect = span**2 / area
    twist = _twist_slope(tip.chord / exposed, aspect) * (tip.twist - root.twist)

    # K = 1 when dCD/dα = d(CL²/(π AR))/dα. Set quarter-chord sweep
    # to zero in CNPCLO and CNPCLM. Convert the twist term to S_ref and
    # scale twice by span (once for the moment, once for the roll rate).
    reduced = aspect * math.sqrt(1.0 - mach**2)
    slope = -reduced / (6 * (reduced + 4))
    return (span / ref.span) ** 2 * (slope * wing_cl + twist * area / ref.area)
