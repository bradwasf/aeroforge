"""Propeller performance: actuator-disk (momentum) theory and tabulated C_T/C_P(J) maps.

Actuator disk (Rankine–Froude momentum theory)
----------------------------------------------
For a uniformly loaded disk of area ``A`` in axial flow ``V`` (air density ``ρ``), momentum and
energy conservation give ``T = 2ρA(V + v_i)v_i`` and ideal power ``P_i = T(V + v_i)``, so

    v_i = (−V + sqrt(V² + 2T/(ρA))) / 2,
    η_i = T V / P_i = 2 / (1 + sqrt(1 + T/(q A))),     q = ½ρV².

At ``V = 0`` (static/hover) ``P_i = T^{3/2} / sqrt(2ρA)``. The same relation, with a viscous
"coefficient of performance" dividing the ideal power, is AeroSandbox
``library.propulsion_propeller.propeller_shaft_power_from_thrust`` (oracle in tests).

Real propellers have profile, swirl and tip losses not captured by momentum theory. This module
models them with **one documented multiplicative loss factor** ``η = k_loss · η_i`` (the
AeroSandbox function uses the same structure with default 0.8). ``k_loss`` is an *assumption*
unless the user derives it from test data; results carry that warning.

Tabulated maps
--------------
``J = V/(nD)``, ``T = C_T ρ n² D⁴``, ``P = C_P ρ n³ D⁵``, ``η = J C_T / C_P``, with ``n`` in rev/s.
Map data must come from the user (test data or a blade-element solver); none is bundled.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import cache

import numpy as np

__all__ = [
    "PropellerMap",
    "actuator_disk_ideal_efficiency",
    "actuator_disk_ideal_power",
    "actuator_disk_static_thrust",
    "actuator_disk_thrust_from_power",
]


def _check_positive(**kw: float) -> None:
    for k, v in kw.items():
        if not (math.isfinite(v) and v > 0.0):
            raise ValueError(f"{k} must be finite and > 0, got {v!r}")


def actuator_disk_ideal_efficiency(
    thrust: float, airspeed: float, rho: float, disk_area: float
) -> float:
    """Ideal (Froude) propulsive efficiency ``2/(1+sqrt(1+T/(qA)))`` [-].

    Parameters are SI (N, m/s, kg/m³, m²). Returns 0 at ``V = 0`` and 1 in the limit ``T → 0``.
    """
    _check_positive(rho=rho, disk_area=disk_area)
    if thrust < 0.0 or airspeed < 0.0:
        raise ValueError("thrust and airspeed must be ≥ 0")
    if airspeed == 0.0:
        return 0.0
    q = 0.5 * rho * airspeed**2
    return 2.0 / (1.0 + math.sqrt(1.0 + thrust / (q * disk_area)))


def actuator_disk_ideal_power(
    thrust: float, airspeed: float, rho: float, disk_area: float
) -> float:
    """Ideal shaft power ``T(V + v_i)`` to produce thrust ``T``, W (valid for ``V ≥ 0``)."""
    _check_positive(rho=rho, disk_area=disk_area)
    if thrust < 0.0 or airspeed < 0.0:
        raise ValueError("thrust and airspeed must be ≥ 0")
    v_i = 0.5 * (-airspeed + math.sqrt(airspeed**2 + 2.0 * thrust / (rho * disk_area)))
    return thrust * (airspeed + v_i)


def actuator_disk_static_thrust(
    shaft_power: float, rho: float, disk_area: float, k_loss: float
) -> float:
    """Static thrust from ``k_loss·P = T^{3/2}/sqrt(2ρA)``, N."""
    _check_positive(rho=rho, disk_area=disk_area, k_loss=k_loss)
    if shaft_power < 0.0:
        raise ValueError("shaft_power must be ≥ 0")
    return (k_loss * shaft_power * math.sqrt(2.0 * rho * disk_area)) ** (2.0 / 3.0)


@cache
def _brent_solver() -> Callable[..., float]:
    """Defer SciPy until a solve, with one import across all points of a sweep."""
    from scipy.optimize import brentq

    return brentq


def actuator_disk_thrust_from_power(
    shaft_power: float, airspeed: float, rho: float, disk_area: float, k_loss: float
) -> float:
    """Thrust delivered by shaft power ``P`` with ``k_loss·P = T(V + v_i(T))``, N.

    ``T(V+v_i)`` is strictly increasing in ``T`` so the root is unique; it is bracketed by
    ``[0, T_static]`` because, at fixed power, momentum-theory thrust decreases with airspeed.
    Solved with Brent's method to ``xtol = 1e-12·T_static``.
    """
    t_static = actuator_disk_static_thrust(shaft_power, rho, disk_area, k_loss)
    if airspeed < 0.0:
        raise ValueError("airspeed must be ≥ 0")
    if shaft_power == 0.0:
        return 0.0
    if airspeed == 0.0:
        return t_static
    p_eff = k_loss * shaft_power

    def f(t: float) -> float:
        return actuator_disk_ideal_power(t, airspeed, rho, disk_area) - p_eff

    brentq = _brent_solver()
    return float(brentq(f, 0.0, t_static, xtol=1e-12 * t_static, rtol=4 * np.finfo(float).eps))


@dataclass(frozen=True)
class PropellerMap:
    """Tabulated propeller coefficients versus advance ratio (fixed blade angle).

    Parameters
    ----------
    diameter : float
        m.
    advance_ratio : sequence of float
        Strictly increasing ``J`` breakpoints [-].
    ct, cp : sequence of float
        ``C_T(J)`` and ``C_P(J)`` [-] (``C_P > 0``). Evaluated by linear interpolation; queries
        outside ``[J_min, J_max]`` raise ``ValueError`` (no silent extrapolation).
    source : str
        Where the data came from (required for provenance).
    """

    diameter: float
    advance_ratio: Sequence[float]
    ct: Sequence[float]
    cp: Sequence[float]
    source: str

    def __post_init__(self) -> None:
        _check_positive(diameter=self.diameter)
        j = np.asarray(self.advance_ratio, float)
        if j.ndim != 1 or j.size < 2 or np.any(np.diff(j) <= 0):
            raise ValueError("advance_ratio must be a strictly increasing 1-D sequence (≥2)")
        if len(self.ct) != j.size or len(self.cp) != j.size:
            raise ValueError("ct and cp must match advance_ratio length")
        if np.any(np.asarray(self.cp, float) <= 0):
            raise ValueError("cp must be > 0")
        if not self.source:
            raise ValueError("source is required")

    def _interp(self, j: float, y: Sequence[float]) -> float:
        js = np.asarray(self.advance_ratio, float)
        if j < js[0] - 1e-12 or j > js[-1] + 1e-12:
            raise ValueError(f"J={j:.4g} outside map range [{js[0]:.4g}, {js[-1]:.4g}]")
        return float(np.interp(j, js, np.asarray(y, float)))

    def coefficients(self, j: float) -> tuple[float, float]:
        """``(C_T, C_P)`` at advance ratio ``j``."""
        return self._interp(j, self.ct), self._interp(j, self.cp)

    def performance(self, airspeed: float, rho: float, rev_per_s: float) -> dict[str, float]:
        """Thrust (N), shaft power (W), torque (N·m), efficiency (-) and J at ``n`` rev/s."""
        _check_positive(rho=rho, rev_per_s=rev_per_s)
        d = self.diameter
        j = airspeed / (rev_per_s * d)
        ct, cp = self.coefficients(j)
        thrust = ct * rho * rev_per_s**2 * d**4
        power = cp * rho * rev_per_s**3 * d**5
        return {
            "advance_ratio": j,
            "thrust": thrust,
            "power": power,
            "torque": power / (2.0 * math.pi * rev_per_s),
            "efficiency": j * ct / cp,
        }

    def rev_per_s_for_power(
        self, shaft_power: float, airspeed: float, rho: float, n_max: float
    ) -> float:
        """Rotational speed (rev/s, ≤ ``n_max``) absorbing ``shaft_power`` (fixed-pitch matching).

        Solves ``C_P(V/(nD)) ρ n³ D⁵ = P`` by Brent's method on ``n`` within the range where ``J``
        lies inside the map. Raises ``ValueError`` if no root exists there.
        """
        _check_positive(shaft_power=shaft_power, rho=rho, n_max=n_max)
        js = np.asarray(self.advance_ratio, float)
        d = self.diameter
        n_lo = airspeed / (js[-1] * d) if airspeed > 0 else n_max * 1e-6
        n_hi = n_max if airspeed == 0 or js[0] <= 0 else min(n_max, airspeed / (js[0] * d))
        if n_lo >= n_hi:
            raise ValueError("no rotational speed ≤ n_max keeps J inside the map")

        def f(n: float) -> float:
            return self.performance(airspeed, rho, n)["power"] - shaft_power

        f_lo, f_hi = f(n_lo), f(n_hi)
        if f_lo > 0 or f_hi < 0:
            raise ValueError("shaft power cannot be absorbed within the map range and n_max")
        brentq = _brent_solver()
        return float(brentq(f, n_lo, n_hi, xtol=1e-12 * n_hi))
