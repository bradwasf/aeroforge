"""Typical aluminium-alloy sheet properties for preliminary sizing, from a public source.

Values are transcribed from MIL-HDBK-5J (31 January 2003, Distribution Statement A, public;
superseded by MMPDS, which is not free) [MIL-HDBK-5J]:

* 2024-T3 sheet, 0.010–0.128 in, Table 3.2.3.0(b1), p. 3-71;
* 7075-T6 sheet, 0.040–0.125 in, Table 3.7.6.0(b1), p. 3-371.

They are **B-basis design allowables of a cancelled handbook, used here as typical values for
preliminary sizing**: not certification allowables (those come from the current MMPDS or
from test). Strengths are the longitudinal (L) grain direction, the direction of spanwise
skins and caps. Conversions use the exact definitions in :mod:`aeroforge.model.units`
(1 ksi = 1000 psi, 1 lb/in³ = 0.45359237 kg / 0.0254³ m³).

The canonical :class:`~aeroforge.model.Material` has one ``yield_strength``: the library sets
it to ``min(F_ty, F_cy)`` (L), so that the single yield value is safe in both tension and
compression; ``ultimate_strength`` is ``F_tu`` (L). ``F_su`` (ultimate shear) is not a
canonical field; it is listed here for reference and passed to the wing-box sizing through
its settings.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from aeroforge.model.units import INCH, LBM, PSI

__all__ = ["TYPICAL_MATERIALS", "TypicalMaterial", "typical_material"]

KSI = 1000.0 * PSI
LB_PER_IN3 = LBM / INCH**3


@dataclass(frozen=True)
class TypicalMaterial:
    """One library entry (US customary values as printed, SI properties derived)."""

    key: str
    name: str
    table: str
    basis: str
    ftu_ksi: float
    fty_ksi: float
    fcy_ksi: float
    fsu_ksi: float
    e_msi: float
    g_msi: float
    poisson: float
    density_lb_in3: float

    @property
    def ultimate_strength(self) -> float:
        return self.ftu_ksi * KSI

    @property
    def yield_strength(self) -> float:
        return min(self.fty_ksi, self.fcy_ksi) * KSI

    @property
    def shear_ultimate_strength(self) -> float:
        return self.fsu_ksi * KSI

    @property
    def youngs_modulus(self) -> float:
        return self.e_msi * 1000.0 * KSI

    @property
    def shear_modulus(self) -> float:
        return self.g_msi * 1000.0 * KSI

    @property
    def density(self) -> float:
        return self.density_lb_in3 * LB_PER_IN3

    def canonical(self) -> dict[str, Any]:
        """A dict that validates as :class:`aeroforge.model.Material` (SI)."""
        return {
            "density": self.density,
            "youngs_modulus": self.youngs_modulus,
            "shear_modulus": self.shear_modulus,
            "yield_strength": self.yield_strength,
            "ultimate_strength": self.ultimate_strength,
            "source": (
                f"typical: {self.name}, MIL-HDBK-5J (2003) {self.table}, {self.basis}, L "
                f"direction; yield = min(Fty {self.fty_ksi:g}, Fcy {self.fcy_ksi:g}) ksi; "
                f"Ftu {self.ftu_ksi:g} ksi; E {self.e_msi:g}e3 ksi; G {self.g_msi:g}e3 ksi; "
                f"w {self.density_lb_in3:g} lb/in^3. Preliminary-sizing values from a "
                "superseded public handbook, not certification allowables."
            ),
        }


TYPICAL_MATERIALS: dict[str, TypicalMaterial] = {
    m.key: m
    for m in (
        TypicalMaterial(
            key="al2024_t3_sheet",
            name="2024-T3 aluminium sheet, 0.010-0.128 in",
            table="Table 3.2.3.0(b1), p. 3-71",
            basis="B-basis",
            ftu_ksi=65.0,
            fty_ksi=48.0,
            fcy_ksi=40.0,
            fsu_ksi=40.0,
            e_msi=10.5,
            g_msi=4.0,
            poisson=0.33,
            density_lb_in3=0.100,
        ),
        TypicalMaterial(
            key="al7075_t6_sheet",
            name="7075-T6 aluminium sheet, 0.040-0.125 in",
            table="Table 3.7.6.0(b1), p. 3-371",
            basis="B-basis",
            ftu_ksi=80.0,
            fty_ksi=72.0,
            fcy_ksi=71.0,
            fsu_ksi=48.0,
            e_msi=10.3,
            g_msi=3.9,
            poisson=0.33,
            density_lb_in3=0.101,
        ),
    )
}


def typical_material(key: str) -> dict[str, Any]:
    """Canonical-model material dict of library entry ``key`` (see :data:`TYPICAL_MATERIALS`)."""
    try:
        return TYPICAL_MATERIALS[key].canonical()
    except KeyError:
        raise KeyError(f"unknown typical material {key!r}; known: {sorted(TYPICAL_MATERIALS)}") from None
