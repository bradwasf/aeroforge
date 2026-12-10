"""Minimal US Standard Atmosphere 1976 (0–32 km geopotential) for the analyses package.

This is a **stand-in** until the Rust ``aeroforge-atmos`` bindings (T03) are available to Python;
the analyses import atmosphere properties only through :func:`isa`, so swapping the backend is a
one-file change.

Equations (US Standard Atmosphere 1976, NOAA-S/T 76-1562, §1.2–1.3, hydrostatic layers with
linear temperature in geopotential altitude):

* geopotential altitude ``H = r0·z / (r0 + z)`` with ``r0 = 6 356 766 m``;
* gradient layer ``T = Tb + Lb (H − Hb)``, ``p = pb (Tb/T)^(g0 M0 / (R* Lb))``;
* isothermal layer ``p = pb exp(−g0 M0 (H − Hb) / (R* Tb))``;
* ``ρ = p M0 / (R* T)``, ``a = sqrt(γ R* T / M0)`` with ``γ = 1.4``.

Off-standard days use the usual pressure-altitude convention: pressure follows the standard
profile and temperature is offset by ``delta_isa`` (ρ from the ideal-gas law).

Validity: geometric altitude −0.5 km … 32 km geometric-equivalent (the third layer ends at
32 km geopotential). Outside this range :func:`isa` raises ``ValueError``.
"""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass

import numpy as np
from numpy.typing import ArrayLike, NDArray

__all__ = ["G0", "AtmosphereState", "density", "dynamic_viscosity", "isa", "sigma"]

#: Standard acceleration of gravity, m/s² (exact; also aeroforge_core::constants::G0).
G0 = 9.80665
_R_STAR = 8.31432  # J/(mol·K), US1976 universal gas constant
_M0 = 0.0289644  # kg/mol, US1976 sea-level mean molar mass
_R = _R_STAR / _M0  # J/(kg·K)
_GAMMA = 1.4
_R0 = 6_356_766.0  # m, US1976 effective Earth radius for geopotential conversion
_P0 = 101_325.0  # Pa
_T0 = 288.15  # K

# (H_base m', T_base K, lapse K/m') for the first three US1976 layers
_LAYERS = ((0.0, 288.15, -0.0065), (11_000.0, 216.65, 0.0), (20_000.0, 216.65, 0.001))
_H_TOP = 32_000.0


def _layer_base_pressures() -> tuple[float, ...]:
    ps = [_P0]
    for (hb, tb, lb), (hn, _, _) in itertools.pairwise(_LAYERS):
        ps.append(_pressure_in_layer(hn, hb, tb, lb, ps[-1]))
    return tuple(ps)


def _pressure_in_layer(h: float, hb: float, tb: float, lb: float, pb: float) -> float:
    if lb == 0.0:
        return pb * math.exp(-G0 * (h - hb) / (_R * tb))
    t = tb + lb * (h - hb)
    return pb * (tb / t) ** (G0 / (_R * lb))


_PB = _layer_base_pressures()


@dataclass(frozen=True)
class AtmosphereState:
    """Static atmosphere state (SI): temperature K, pressure Pa, density kg/m³, sound speed m/s."""

    temperature: float
    pressure: float
    density: float
    speed_of_sound: float


def isa(altitude: float, delta_isa: float = 0.0) -> AtmosphereState:
    """US1976 atmosphere at a **geometric** altitude.

    Parameters
    ----------
    altitude : float
        Geometric altitude above MSL, m. Valid −500 m … 32 161 m (32 km geopotential).
    delta_isa : float
        Temperature offset from standard, K (pressure unchanged).

    Returns
    -------
    AtmosphereState
    """
    z = float(altitude)
    if not math.isfinite(z):
        raise ValueError("altitude must be finite")
    h = _R0 * z / (_R0 + z)
    if h < -500.0 or h > _H_TOP:
        raise ValueError(f"altitude {z:.1f} m outside atmosphere stand-in domain (−0.5…32 km)")
    i = 0
    for k, (hb, _, _) in enumerate(_LAYERS):
        if h >= hb:
            i = k
    hb, tb, lb = _LAYERS[i]
    p = _pressure_in_layer(h, hb, tb, lb, _PB[i])
    t_std = tb + lb * (h - hb)
    t = t_std + delta_isa
    if t <= 0.0:
        raise ValueError("delta_isa gives non-positive temperature")
    rho = p / (_R * t)
    return AtmosphereState(t, p, rho, math.sqrt(_GAMMA * _R * t))


#: Sutherland's-law constants as used by US1976 (β, kg/(m·s·K^½); S, K). Taken from the
#: AeroSandbox 4.2.10 ``Atmosphere.dynamic_viscosity`` source (which cites Sutherland's law);
#: the US1976 document itself was not opened (SOURCES.md [US1976]). Oracle-tested against
#: AeroSandbox in tests/test_analyses_fixes.py.
_SUTHERLAND_BETA = 1.458e-6
_SUTHERLAND_S = 110.4


def dynamic_viscosity(temperature: float) -> float:
    """Dynamic viscosity of air by Sutherland's law ``μ = β T^{3/2} / (T + S)``, kg/(m·s).

    Used only for Reynolds-number domain checks of drag polars (not for aerodynamics).
    """
    t = float(temperature)
    if not (math.isfinite(t) and t > 0):
        raise ValueError("temperature must be finite and > 0 K")
    return _SUTHERLAND_BETA * t**1.5 / (t + _SUTHERLAND_S)


def density(altitude: float, delta_isa: float = 0.0) -> float:
    """Air density at geometric altitude, kg/m³ (see :func:`isa`)."""
    return isa(altitude, delta_isa).density


def sigma(altitude: ArrayLike, delta_isa: float = 0.0) -> NDArray[np.float64]:
    """Density ratio ρ/ρ0 (ρ0 = sea-level standard density), vectorised over altitude."""
    rho0 = isa(0.0).density
    alt = np.atleast_1d(np.asarray(altitude, dtype=float))
    return np.array([isa(z, delta_isa).density / rho0 for z in alt.ravel()]).reshape(alt.shape)
