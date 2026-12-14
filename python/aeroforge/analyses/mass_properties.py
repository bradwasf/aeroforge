"""Mass-properties buildup in the structural frame (x aft, y right, z up; docs/conventions.md).

Exact rigid-body relations (no empirical content):

* total mass ``m = Σ m_i``; CG ``r = Σ m_i r_i / m``;
* inertia about the total CG, structural axes, integral definition of products
  (``I_xy = ∫ x y dm``, matching ``aeroforge.model.InertiaTensor``):
  ``I = Σ [ I_i + m_i ( |d_i|² 𝟙 − d_i d_iᵀ ) ]`` written as a tensor with off-diagonal
  ``−I_xy`` (parallel-axis theorem), ``d_i = r_i − r``. Point masses have ``I_i = 0``.

The model stores ``ixy, ixz, iyz`` as positive integrals; the tensor is
``[[ixx, −ixy, −ixz], [−ixy, iyy, −iyz], [−ixz, −iyz, izz]]``.

Radius-of-gyration estimate (``estimate_inertia_radii_of_gyration``): JSBSim aeromatic++
(``utils/aeromatic++/Aircraft.cpp``, LGPL-2.1-or-later, comment "use Roskam's formulae"):
``Ixx = m (R̄x b/2)²``, ``Iyy = m (R̄y L/2)²``, ``Izz = m (R̄z (b+L)/4)²`` with class tables from
``AeroLightGA.cpp`` etc. (transcribed in :data:`ROSKAM_RADII_AEROMATIC`). Aeromatic applies them
to the *empty* aircraft. The original Roskam tables were not consulted.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field

import numpy as np

__all__ = [
    "RADII_OF_GYRATION_EVIDENCE",
    "ROSKAM_RADII_AEROMATIC",
    "MassItemData",
    "MassProperties",
    "combine",
    "estimate_inertia_radii_of_gyration",
    "inertia_tensor",
]


@dataclass(frozen=True)
class MassItemData:
    name: str
    mass: float  # kg
    cg: tuple[float, float, float]  # m, structural frame
    inertia: tuple[float, float, float, float, float, float] | None = None
    """(ixx, iyy, izz, ixy, ixz, iyz) about the item CG, kg·m², product integrals."""
    category: str = "other"


def inertia_tensor(
    ixx: float, iyy: float, izz: float, ixy: float = 0.0, ixz: float = 0.0, iyz: float = 0.0
) -> np.ndarray:
    return np.array([[ixx, -ixy, -ixz], [-ixy, iyy, -iyz], [-ixz, -iyz, izz]], float)


@dataclass
class MassProperties:
    mass: float
    cg: np.ndarray
    inertia: np.ndarray  # 3×3 tensor about the CG, structural axes
    breakdown: dict[str, float] = field(default_factory=dict)  # mass by category

    def as_dict(self) -> dict[str, object]:
        i = self.inertia
        return {
            "mass": self.mass,
            "cg": self.cg.tolist(),
            "ixx": i[0, 0],
            "iyy": i[1, 1],
            "izz": i[2, 2],
            "ixy": -i[0, 1],
            "ixz": -i[0, 2],
            "iyz": -i[1, 2],
            "breakdown": dict(self.breakdown),
        }


def combine(items: Iterable[MassItemData]) -> MassProperties:
    """Total mass, CG and inertia (about the total CG) of a set of items."""
    items = list(items)
    if not items:
        raise ValueError("no mass items")
    m = np.array([it.mass for it in items], float)
    if np.any(m < 0) or not np.all(np.isfinite(m)):
        raise ValueError("item masses must be finite and ≥ 0")
    total = float(m.sum())
    if total <= 0:
        raise ValueError("total mass must be > 0")
    r = np.array([it.cg for it in items], float)
    cg = (m[:, None] * r).sum(axis=0) / total
    tensor = np.zeros((3, 3))
    for it, mi, ri in zip(items, m, r, strict=True):
        if it.inertia is not None:
            tensor += inertia_tensor(*it.inertia)
        d = ri - cg
        tensor += mi * (d @ d * np.eye(3) - np.outer(d, d))
    breakdown: dict[str, float] = {}
    for it in items:
        breakdown[it.category] = breakdown.get(it.category, 0.0) + it.mass
    return MassProperties(total, cg, tensor, breakdown)


#: R̄x, R̄y, R̄z by class and engine count (index = min(engines, 4)), transcribed from JSBSim
#: aeromatic++ (AeroLightGA.cpp, AeroHighPerformance.cpp, AeroFighterJet.cpp,
#: AeroJetTransport.cpp, AeroPropTransport.cpp), master branch, fetched 2026-12-10.
ROSKAM_RADII_AEROMATIC: Mapping[str, Sequence[tuple[float, float, float]]] = {
    "light_ga": (
        (0.34, 0.33, 0.47),
        (0.27, 0.36, 0.42),
        (0.27, 0.35, 0.45),
        (0.27, 0.35, 0.45),
        (0.27, 0.35, 0.45),
    ),
    "high_performance": ((0.27, 0.36, 0.42),) * 5,
    "fighter_jet": (
        (0.27, 0.35, 0.40),
        (0.27, 0.35, 0.40),
        (0.29, 0.34, 0.41),
        (0.29, 0.34, 0.41),
        (0.29, 0.34, 0.41),
    ),
    "jet_transport": (
        (0.25, 0.38, 0.46),
        (0.25, 0.38, 0.46),
        (0.25, 0.38, 0.46),
        (0.25, 0.36, 0.47),
        (0.32, 0.34, 0.47),
    ),
    "prop_transport": ((0.32, 0.35, 0.47),) * 5,
}


#: Published comparison for the radius-of-gyration method, computed by
#: validation/scripts/analyses_navion_reference.py: light-GA single-engine R̄x = 0.27 applied at
#: the stated gross mass gives a Navion roll inertia 44.4 % above Suit (NASA TN D-6643, Table I)
#: and 65.7 % above Teper (NASA CR-96008, Table X-A). The comparison is not like-for-like:
#: aeromatic's R̄x applies to the empty aircraft, while both sources give loaded inertias. One
#: aircraft gives no scatter statistic, so no 1σ fraction is derived from it; Iyy and Izz have no
#: published comparison.
RADII_OF_GYRATION_EVIDENCE = (
    "radius-of-gyration method compared on one aircraft only, and not like-for-like: aeromatic's "
    "light-GA R̄x applies to the empty aircraft, while Suit TN D-6643 Table I and Teper CR-96008 "
    "Table X-A give loaded inertias; applied at the stated gross mass it puts the Navion Ixx "
    "+44.4 % and +65.7 % above those values (validation/scripts/analyses_navion_reference.py); "
    "Iyy/Izz have no published comparison; no 1σ statistic exists, so the uncertainty stays "
    "unquantified"
)


def estimate_inertia_radii_of_gyration(
    mass: float, span: float, length: float, vehicle_class: str, n_engines: int
) -> dict[str, float]:
    """Principal inertias (kg·m²) from nondimensional radii of gyration (aeromatic++ method).

    Products of inertia are not estimated (returned as 0). Accuracy: class-statistical; no
    uncertainty band is given by the source. Published comparison (see
    :data:`RADII_OF_GYRATION_EVIDENCE`): Ixx +44.4 % and +65.7 % above two published loaded Navion
    inertias, a comparison that is not like-for-like (the method's radii apply to the empty
    aircraft); the uncertainty is unquantified — treat results as order-of-magnitude estimates
    only.
    """
    if vehicle_class not in ROSKAM_RADII_AEROMATIC:
        raise ValueError(
            f"unknown class {vehicle_class!r}; known: {sorted(ROSKAM_RADII_AEROMATIC)}"
        )
    if not (mass > 0 and span > 0 and length > 0 and n_engines >= 0):
        raise ValueError("mass, span, length must be > 0 and n_engines ≥ 0")
    rx, ry, rz = ROSKAM_RADII_AEROMATIC[vehicle_class][min(n_engines, 4)]
    return {
        "ixx": mass * (rx * span / 2) ** 2,
        "iyy": mass * (ry * length / 2) ** 2,
        "izz": mass * (rz * (span + length) / 4) ** 2,
        "ixy": 0.0,
        "ixz": 0.0,
        "iyz": 0.0,
        "radii": (rx, ry, rz),
    }
