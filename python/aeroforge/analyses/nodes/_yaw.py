"""Optional yaw models in stability axes. See docs/modules/yaw-transfer.md."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

import numpy as np
from pydantic import Field, FiniteFloat, model_validator

from ._common import Frozen

if TYPE_CHECKING:
    from aeroforge.model import Aircraft


def wing_identity(model: Aircraft) -> str:
    """Bind a measured transfer to the model wing, controls and section profiles."""
    from aeroforge.model import sha256_hex

    wings = [w for w in model.geometry.wings.values() if w.role == "main_wing"]
    if len(wings) != 1:
        raise ValueError("aileron yaw transfer requires one main wing")
    wing = wings[0]
    return sha256_hex(
        {
            "wing": wing.model_dump(mode="json"),
            "airfoils": {
                s.airfoil: model.airfoils[s.airfoil].model_dump(mode="json") for s in wing.sections
            },
        }
    )


class AileronYawData(Frozen):
    """Matched wing loading and aileron derivatives from a separate experiment.

    Lift divided by dynamic pressure in m², roll and yaw in stability axes
    per radian of the same command, moment centre in fractions of MAC.
    Moment centre height in structural metres. The wing identity is a
    SHA-256 of the applicable main-wing geometry and airfoils.
    """

    source: str = Field(min_length=1)
    wing_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    moment_z: FiniteFloat
    moment_fraction: FiniteFloat = Field(ge=0, le=1)
    lift_area: tuple[FiniteFloat, ...] = Field(min_length=2)
    roll: tuple[FiniteFloat, ...]
    yaw: tuple[FiniteFloat, ...]

    @model_validator(mode="after")
    def _check(self) -> AileronYawData:
        if not self.source.strip():
            raise ValueError("aileron data require a source")
        if not len(self.lift_area) == len(self.roll) == len(self.yaw):
            raise ValueError("lift area, roll and yaw must have equal lengths")
        if any(b <= a for a, b in zip(self.lift_area[:-1], self.lift_area[1:], strict=True)):
            raise ValueError("lift area must be strictly increasing")
        if min(self.roll) <= 0 <= max(self.roll):
            raise ValueError("roll effectiveness must be nonzero with a consistent sign")
        return self

    def ratio(self, lift_area: float) -> float:
        """Return measured yaw per unit roll at L/q [m²], without extrapolation."""
        if not self.lift_area[0] <= lift_area <= self.lift_area[-1]:
            raise ValueError("wing loading outside the measured aileron data")
        return float(
            np.interp(lift_area, self.lift_area, self.yaw)
            / np.interp(lift_area, self.lift_area, self.roll)
        )


def yaw_updates(
    model: Aircraft,
    cg_x: float,
    cg_z: float,
    alpha: float,
    mach: float,
    full: dict[str, float | None],
    isolated: dict[str, float],
    *,
    roll_yaw_enabled: bool,
    aileron: AileronYawData | None,
) -> dict[str, float]:
    """Return body-axis Jacobian updates at a fixed wing incidence.

    Structural CG x and z in m, alpha in rad, derivatives per nondimensional rate
    or per radian. Requires the conventional geometry checked by buildup().
    """
    from aeroforge.model import mac_leading_edge

    c, s = math.cos(alpha), math.sin(alpha)
    wing_cl = isolated["CL"]
    updates: dict[str, float] = {}

    if roll_yaw_enabled:
        from ._roll_yaw import roll_yaw

        # Project both the moment AND the rate. Only the isolated wing's
        # stability-axis Cn_p is replaced, retaining interaction and tail loads.
        def wing_yaw(rate: str) -> float:
            return c * isolated["Cn_" + rate] - s * isolated["Cl_" + rate]

        delta = roll_yaw(model, mach, wing_cl) - (c * wing_yaw("p") + s * wing_yaw("r"))
        for key, factor in (("Cl_p", -s * c), ("Cl_r", -s * s), ("Cn_p", c * c), ("Cn_r", c * s)):
            value = full[key]
            if value is None:
                raise ValueError("missing roll or yaw rate derivative")
            updates[key] = value + factor * delta

    if aileron is not None:
        cy = full.get("CY_delta_aileron")
        cl = full.get("Cl_delta_aileron")
        cn = full.get("Cn_delta_aileron")
        if cy is None or cl is None or cn is None:
            raise ValueError("measured yaw transfer requires aileron derivatives")
        ref = model.geometry.reference
        if ref is None:
            raise ValueError("measured yaw transfer requires reference geometry")
        if wing_identity(model) != aileron.wing_sha256:
            raise ValueError("aileron yaw data do not apply to this wing or its controls")
        wing = next(w for w in model.geometry.wings.values() if w.role == "main_wing")
        center = mac_leading_edge(wing)[0] + aileron.moment_fraction * ref.chord
        # From tunnel centre to CG the FRD arm is (-dx, 0, -dz).
        # At the tunnel centre r × F adds (dz Y, 0, -dx Y) to CG moments.
        dx = (cg_x - center) * cy / ref.span
        dz = (cg_z - aileron.moment_z) * cy / ref.span
        roll = c * cl + s * cn
        ratio = aileron.ratio(wing_cl * ref.area)
        yaw = ratio * (roll + c * dz - s * dx) + c * dx + s * dz
        updates["Cl_delta_aileron"] = c * roll - s * yaw
        updates["Cn_delta_aileron"] = s * roll + c * yaw

    if not all(math.isfinite(x) for x in updates.values()):
        raise ValueError("nonfinite yaw derivative")
    return updates
