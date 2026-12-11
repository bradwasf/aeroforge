"""Normally aspirated piston engine: altitude power lapse and fuel flow.

Gagg–Ferrar lapse, as implemented in SUAVE (``Internal_Combustion_Engine.power``, LGPL-2.1,
comment "Gagg and Ferrar model (ref: S. Gudmundsson, 2014 - eq. 7-16)") and identically in
RCAIDE (``compute_power_from_throttle``, AGPL-3.0, citing Gudmundsson 2014 and Gagg & Ferrar):

    P_avail(h) = P_SL · (σ − 0.117) / 0.883,      σ = ρ(h)/ρ_SL.

S. Gudmundsson, *General Aviation Aircraft Design: Applied Methods and Procedures*,
Butterworth-Heinemann, 2014. The equation was transcribed from those two open implementations;
the book and the original Gagg & Ferrar report were not available to us, so the correlation's
data range is not verified. It applies to unsupercharged engines at full throttle; it goes to zero
at σ = 0.117. Fuel flow uses a constant brake-specific fuel consumption ``ṁ = BSFC · P``
(BSFC in kg/J), an assumption that ignores mixture and part-power effects.
"""

from __future__ import annotations

import math

from aeroforge.analyses._atmosphere import isa

__all__ = ["gagg_ferrar_power_ratio", "piston_available_power"]

_RHO_SL = isa(0.0).density


def gagg_ferrar_power_ratio(density_ratio: float) -> float:
    """``P/P_SL = (σ − 0.117)/0.883`` [-] for density ratio σ (clamped at 0 below σ = 0.117).

    Raises ``ValueError`` for σ ≤ 0. The clamp at zero is the only modification of the source
    expression and is reported in the docstring of :func:`piston_available_power`.
    """
    if not (math.isfinite(density_ratio) and density_ratio > 0):
        raise ValueError("density ratio must be > 0")
    return max(0.0, (density_ratio - 0.117) / 0.883)


def piston_available_power(
    sea_level_power: float, altitude: float, delta_isa: float = 0.0
) -> float:
    """Full-throttle shaft power at geometric altitude, W (Gagg–Ferrar; 0 where σ ≤ 0.117).

    σ uses the density of the (possibly off-standard) day divided by standard sea-level density.
    Flat rating / turbo-normalising is not modelled.
    """
    if sea_level_power < 0:
        raise ValueError("sea_level_power must be ≥ 0")
    return sea_level_power * gagg_ferrar_power_ratio(isa(altitude, delta_isa).density / _RHO_SL)
