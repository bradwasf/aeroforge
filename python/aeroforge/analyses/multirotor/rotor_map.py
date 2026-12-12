"""Measured static rotor maps: thrust and power coefficients against rotor speed.

A :class:`StaticRotorMap` holds static (zero free-stream) measurements of one rotor in the
**propeller convention** used by the UIUC propeller database:

* ``C_T = T/(ρ n² D⁴)``, ``C_P = P/(ρ n³ D⁵)``, ``n`` in rev/s, ``D`` the true diameter (m);
* torque ``Q = P/Ω``, ``Ω = 2πn``.

Between measured rotor speeds the coefficients are interpolated **linearly in RPM**; outside
the measured range the map refuses to evaluate (no extrapolation of measured data).

Rotorcraft coefficients (``A = πR²``, tip speed ``ΩR = πnD``) follow by algebra:

* ``ρA(ΩR)² = ρ π³ n² D⁴/4`` so ``C_T,rc = 4 C_T/π³``;
* ``ρA(ΩR)³ = ρ π⁴ n³ D⁵/4`` so ``C_P,rc = 4 C_P/π⁴``.

Figure of merit (momentum theory: ideal hover power ``T^{3/2}/√(2ρA)``):

* ``FM = C_T,rc^{3/2}/(√2 C_P,rc)`` (rotorcraft form);
* substituting the two conversions gives ``FM = √(2/π) C_T^{3/2}/C_P`` (propeller form):
  ``(4/π³)^{3/2}/(√2 · 4/π⁴) = 8 π⁴/(4√2 π^{9/2}) = √2/√π``.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

__all__ = [
    "MapRangeError",
    "StaticRotorMap",
    "figure_of_merit_propeller",
    "figure_of_merit_rotorcraft",
    "propeller_to_rotorcraft",
]


class MapRangeError(ValueError):
    """A query lies outside the measured range of a rotor map (no extrapolation)."""


def propeller_to_rotorcraft(ct: float, cp: float) -> tuple[float, float]:
    """``(C_T,rc, C_P,rc)`` from propeller-convention ``(C_T, C_P)`` (module docs)."""
    return 4.0 * ct / math.pi**3, 4.0 * cp / math.pi**4


def figure_of_merit_rotorcraft(ct_rc: float, cp_rc: float) -> float:
    """``FM = C_T^{3/2}/(√2 C_P)`` in rotorcraft coefficients."""
    if not (ct_rc > 0 and cp_rc > 0):
        raise ValueError("figure of merit needs C_T > 0 and C_P > 0")
    return ct_rc**1.5 / (math.sqrt(2.0) * cp_rc)


def figure_of_merit_propeller(ct: float, cp: float) -> float:
    """``FM = √(2/π) C_T^{3/2}/C_P`` in propeller coefficients (module docs)."""
    if not (ct > 0 and cp > 0):
        raise ValueError("figure of merit needs C_T > 0 and C_P > 0")
    return math.sqrt(2.0 / math.pi) * ct**1.5 / cp


@dataclass(frozen=True)
class StaticRotorMap:
    """Static thrust/power coefficients of one rotor against rotor speed.

    Parameters
    ----------
    diameter
        True rotor diameter the coefficients refer to, m.
    rpm
        Strictly increasing rotor speeds, rev/min (> 0).
    ct, cp
        Propeller-convention coefficients at those speeds (> 0).
    source
        Where the data come from (citation and table); required.
    kind
        ``isolated_propeller`` (rotor on a test stand) or ``installed`` (on the vehicle).
    """

    diameter: float
    rpm: tuple[float, ...]
    ct: tuple[float, ...]
    cp: tuple[float, ...]
    source: str
    kind: str = "isolated_propeller"

    def __post_init__(self) -> None:
        if not (math.isfinite(self.diameter) and self.diameter > 0):
            raise ValueError("diameter must be finite and > 0")
        if not self.source.strip():
            raise ValueError("a rotor map needs its source")
        if self.kind not in ("isolated_propeller", "installed"):
            raise ValueError("kind must be 'isolated_propeller' or 'installed'")
        n = len(self.rpm)
        if n < 2 or len(self.ct) != n or len(self.cp) != n:
            raise ValueError("rpm, ct, cp must have the same length ≥ 2")
        r = np.asarray(self.rpm, float)
        c = np.asarray(self.ct, float)
        p = np.asarray(self.cp, float)
        if not (np.all(np.isfinite(r)) and np.all(np.isfinite(c)) and np.all(np.isfinite(p))):
            raise ValueError("rotor map values must be finite")
        if r[0] <= 0 or np.any(np.diff(r) <= 0):
            raise ValueError("rpm must be > 0 and strictly increasing")
        if np.any(c <= 0) or np.any(p <= 0):
            raise ValueError("ct and cp must be > 0")
        # Thrust must increase with speed for the hover inversion to be unique. With C_T linear
        # in n on a segment, T ∝ n² C_T(n) has dT/dn = n (2 C_T + n C_T'), and 2C_T + nC_T' is
        # linear in n, so it is positive on the whole segment iff positive at both ends.
        n_rps = r / 60.0
        for i in range(n - 1):
            slope = (c[i + 1] - c[i]) / (n_rps[i + 1] - n_rps[i])
            for j in (i, i + 1):
                if 2.0 * c[j] + n_rps[j] * slope <= 0.0:
                    raise ValueError(
                        f"thrust does not increase with rotor speed near {r[j]:.0f} rpm"
                    )

    @classmethod
    def from_rows(
        cls,
        diameter: float,
        rows: Sequence[Sequence[float]],
        source: str,
        kind: str = "isolated_propeller",
    ) -> StaticRotorMap:
        """Map from ``(rpm, ct, cp)`` rows."""
        rpm, ct, cp = zip(*[(float(a), float(b), float(c)) for a, b, c in rows], strict=True)
        return cls(diameter, tuple(rpm), tuple(ct), tuple(cp), source, kind)

    # --- range ------------------------------------------------------------------------------
    @property
    def rpm_min(self) -> float:
        return self.rpm[0]

    @property
    def rpm_max(self) -> float:
        return self.rpm[-1]

    @property
    def disk_area(self) -> float:
        """``πD²/4``, m²."""
        return math.pi * self.diameter**2 / 4.0

    def _check(self, rpm: float) -> None:
        if not (self.rpm_min <= rpm <= self.rpm_max):
            raise MapRangeError(
                f"{rpm:.6g} rpm outside the measured range [{self.rpm_min:.6g}, "
                f"{self.rpm_max:.6g}] rpm of the rotor map ({self.source})"
            )

    # --- coefficients -----------------------------------------------------------------------
    def coefficients(self, rpm: float) -> tuple[float, float]:
        """``(C_T, C_P)`` at ``rpm`` (linear interpolation in RPM)."""
        self._check(rpm)
        return (
            float(np.interp(rpm, self.rpm, self.ct)),
            float(np.interp(rpm, self.rpm, self.cp)),
        )

    def thrust(self, rpm: float, rho: float) -> float:
        """Thrust, N."""
        ct, _ = self.coefficients(rpm)
        n = rpm / 60.0
        return ct * rho * n * n * self.diameter**4

    def power(self, rpm: float, rho: float) -> float:
        """Shaft power, W."""
        _, cp = self.coefficients(rpm)
        n = rpm / 60.0
        return cp * rho * n**3 * self.diameter**5

    def torque(self, rpm: float, rho: float) -> float:
        """Shaft torque ``P/Ω``, N·m."""
        return self.power(rpm, rho) / (2.0 * math.pi * rpm / 60.0)

    def thrust_range(self, rho: float) -> tuple[float, float]:
        """Thrust at the lowest and highest measured speed, N."""
        return self.thrust(self.rpm_min, rho), self.thrust(self.rpm_max, rho)

    def rpm_for_thrust(self, thrust: float, rho: float) -> float:
        """Rotor speed (rev/min) giving ``thrust`` (N); unique because T increases with speed.

        Solved by Brent's method to ``xtol = 1e-13·rpm``; raises :class:`MapRangeError` when
        the thrust lies outside the measured range.
        """
        from scipy.optimize import brentq

        if not (math.isfinite(thrust) and thrust > 0 and rho > 0):
            raise ValueError("thrust and rho must be finite and > 0")
        lo, hi = self.thrust_range(rho)
        if not (lo <= thrust <= hi):
            raise MapRangeError(
                f"thrust {thrust:.6g} N outside the measured range [{lo:.6g}, {hi:.6g}] N "
                f"of the rotor map at ρ = {rho:.6g} kg/m³ ({self.source})"
            )
        if thrust == lo:
            return self.rpm_min
        if thrust == hi:
            return self.rpm_max
        return float(
            brentq(
                lambda r: self.thrust(r, rho) - thrust,
                self.rpm_min,
                self.rpm_max,
                xtol=1e-13 * self.rpm_max,
                rtol=4 * np.finfo(float).eps,
                maxiter=200,
            )
        )

    def figure_of_merit(self, rpm: float) -> float:
        """Static figure of merit at ``rpm`` (module docs)."""
        ct, cp = self.coefficients(rpm)
        return figure_of_merit_propeller(ct, cp)

    def to_settings(self) -> dict[str, object]:
        """Plain-data form used in analysis-node settings."""
        return {
            "diameter": self.diameter,
            "rpm": list(self.rpm),
            "ct": list(self.ct),
            "cp": list(self.cp),
            "source": self.source,
            "kind": self.kind,
        }
