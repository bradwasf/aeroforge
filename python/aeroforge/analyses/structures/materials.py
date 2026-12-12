"""MIL-HDBK-5J B-basis allowables of aluminium-alloy sheet, for preliminary sizing.

Values are transcribed from MIL-HDBK-5J (31 January 2003, Distribution Statement A, public;
superseded by MMPDS, which is not free) [MIL-HDBK-5J]:

* 2024-T3 sheet, 0.010–0.128 in, Table 3.2.3.0(b1), p. 3-71;
* 7075-T6 sheet, 0.040–0.125 in, Table 3.7.6.0(b1), p. 3-371.

They are **B-basis design allowables of a cancelled handbook, used for preliminary sizing**:
not certification allowables (those come from the current MMPDS or from test). The library
keys and ``source`` strings say so (``al2024_t3_sheet_mil5j_b``, "MIL-HDBK-5J B-basis
allowables: ..."; issue #86). The earlier keys ``al2024_t3_sheet`` / ``al7075_t6_sheet`` and
the names ``typical_material`` / ``TYPICAL_MATERIALS`` / ``TypicalMaterial`` remain as aliases
of the same entries. Strengths are the longitudinal (L) grain direction, the direction of spanwise
skins and caps. Conversions use the exact definitions in :mod:`aeroforge.model.units`
(1 ksi = 1000 psi).

The canonical :class:`~aeroforge.model.Material` has one ``yield_strength``: the library sets
it to ``min(F_ty, F_cy)`` (L), so that the single yield value is safe in both tension and
compression; ``ultimate_strength`` is ``F_tu`` (L). ``F_su`` (ultimate shear) is not a
canonical field; it is listed here for reference and passed to the wing-box sizing through
its settings.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import Any

from aeroforge.model.units import INCH, LBM, PSI

__all__ = [
    "HANDBOOK_MATERIALS",
    "MATERIAL_KEY_ALIASES",
    "TYPICAL_MATERIALS",
    "HandbookMaterial",
    "TypicalMaterial",
    "handbook_material",
    "typical_material",
]

KSI = 1000.0 * PSI
LB_PER_IN3 = LBM / INCH**3


@dataclass(frozen=True)
class HandbookMaterial:
    """One library entry: MIL-HDBK-5J allowables as printed (US customary), SI derived."""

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
                f"MIL-HDBK-5J {self.basis} allowables: {self.name}, MIL-HDBK-5J (2003) "
                f"{self.table}, {self.basis}, L direction; yield = min(Fty {self.fty_ksi:g}, Fcy {self.fcy_ksi:g}) ksi; "
                f"Ftu {self.ftu_ksi:g} ksi; E {self.e_msi:g}e3 ksi; G {self.g_msi:g}e3 ksi; "
                f"w {self.density_lb_in3:g} lb/in^3. Preliminary-sizing values from a "
                "superseded public handbook, not certification allowables."
            ),
        }


HANDBOOK_MATERIALS: dict[str, HandbookMaterial] = {
    m.key: m
    for m in (
        HandbookMaterial(
            key="al2024_t3_sheet_mil5j_b",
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
        HandbookMaterial(
            key="al7075_t6_sheet_mil5j_b",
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


#: Earlier keys (which called these allowables "typical") -> current keys (issue #86).
MATERIAL_KEY_ALIASES: dict[str, str] = {
    "al2024_t3_sheet": "al2024_t3_sheet_mil5j_b",
    "al7075_t6_sheet": "al7075_t6_sheet_mil5j_b",
}


class _AliasedMaterials(Mapping[str, HandbookMaterial]):
    """Read-only view of :data:`HANDBOOK_MATERIALS` that also resolves the earlier keys.

    Iteration and ``len`` cover the current keys only, so each entry is listed once.
    """

    def __getitem__(self, key: str) -> HandbookMaterial:
        return HANDBOOK_MATERIALS[MATERIAL_KEY_ALIASES.get(key, key)]

    def __iter__(self) -> Iterator[str]:
        return iter(HANDBOOK_MATERIALS)

    def __len__(self) -> int:
        return len(HANDBOOK_MATERIALS)

    def __contains__(self, key: object) -> bool:
        return isinstance(key, str) and MATERIAL_KEY_ALIASES.get(key, key) in HANDBOOK_MATERIALS


#: Alias of :data:`HANDBOOK_MATERIALS` that also accepts the earlier keys.
TYPICAL_MATERIALS: Mapping[str, HandbookMaterial] = _AliasedMaterials()
#: Alias of :class:`HandbookMaterial` (earlier name).
TypicalMaterial = HandbookMaterial


def handbook_material(key: str) -> dict[str, Any]:
    """Canonical-model material dict of library entry ``key`` (:data:`HANDBOOK_MATERIALS`;
    the earlier keys in :data:`MATERIAL_KEY_ALIASES` are accepted)."""
    try:
        return TYPICAL_MATERIALS[key].canonical()
    except KeyError:
        raise KeyError(f"unknown handbook material {key!r}; known: {sorted(HANDBOOK_MATERIALS)} "
                       f"(aliases: {sorted(MATERIAL_KEY_ALIASES)})") from None


def typical_material(key: str) -> dict[str, Any]:
    """Alias of :func:`handbook_material` (earlier name)."""
    return handbook_material(key)
