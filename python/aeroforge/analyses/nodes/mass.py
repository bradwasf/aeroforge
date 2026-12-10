"""Graph node: mass, CG and inertia buildup per loading case."""

from __future__ import annotations

from typing import Any

from pydantic import Field

from aeroforge.analyses.mass_properties import MassItemData, combine
from aeroforge.analyses.nodes._common import INERTIA, KG, Frozen, M
from aeroforge.graph import AnalysisNode, NodeContext


class LoadingCase(Frozen):
    name: str
    exclude_items: list[str] = Field(default_factory=list)
    """Mass-item ids left out (e.g. payload items for a ferry case)."""
    fuel_fraction: float = Field(1.0, ge=0.0, le=1.0)
    """Scales every mass item of category ``fuel``."""
    add_tank_fuel: bool = False
    """Add usable tank fuel (volume × density × fuel_fraction) at each tank centroid — use only
    when fuel is not already listed as a mass item."""


class MassSettings(Frozen):
    cases: list[LoadingCase] = Field(
        default_factory=lambda: [
            LoadingCase(name="all_items"),
            LoadingCase(name="zero_fuel", fuel_fraction=0.0),
        ]
    )


class CaseResult(Frozen):
    name: str
    mass: KG
    cg_x: M
    cg_y: M
    cg_z: M
    ixx: INERTIA
    iyy: INERTIA
    izz: INERTIA
    ixy: INERTIA
    ixz: INERTIA
    iyz: INERTIA
    breakdown: dict[str, KG]


class MassOutput(Frozen):
    cases: list[CaseResult]
    items_without_inertia: list[str]
    method: str


class MassBuildupNode(AnalysisNode):
    """Σ mass, CG moment balance and parallel-axis inertia in the structural frame."""

    type_id = "mass.buildup"
    version = "1"
    reads = ("/mass", "/propulsion/energy")
    produces = MassOutput
    fidelity = "empirical"
    provenance = "analytical"
    settings_model = MassSettings

    def run(self, ctx: NodeContext) -> MassOutput:
        st = MassSettings.model_validate(ctx.settings)
        mass = ctx.read("/mass")
        items: dict[str, Any] = mass.get("items", {})
        if not items:
            raise ValueError("model has no mass items")
        tanks = (ctx.read("/propulsion/energy") or {}).get("fuel_tanks", {})
        no_inertia = sorted(k for k, v in items.items() if v.get("inertia") is None)
        if no_inertia:
            ctx.warn(
                f"{len(no_inertia)} mass items have no own inertia (treated as point masses; "
                "inertia is underestimated)"
            )
        out = []
        for case in st.cases:
            unknown = set(case.exclude_items) - set(items)
            if unknown:
                raise ValueError(f"case {case.name!r}: unknown items {sorted(unknown)}")
            data = []
            for k, v in sorted(items.items()):
                if k in case.exclude_items:
                    continue
                f = case.fuel_fraction if v["category"] == "fuel" else 1.0
                i = v.get("inertia")
                inert = (
                    None
                    if i is None
                    else tuple(f * i[c] for c in ("ixx", "iyy", "izz", "ixy", "ixz", "iyz"))
                )
                data.append(MassItemData(k, f * v["mass"], tuple(v["cg"]), inert, v["category"]))  # type: ignore[arg-type]
            if case.add_tank_fuel:
                for tid, t in sorted(tanks.items()):
                    data.append(
                        MassItemData(
                            f"tank:{tid}",
                            case.fuel_fraction * t["usable_volume"] * t["density"],
                            tuple(t["centroid"]),
                            None,
                            "fuel",
                        )
                    )  # type: ignore[arg-type]
            mp = combine(data).as_dict()
            mtom = mass.get("max_takeoff_mass")
            if mtom is not None:
                ctx.flag_domain(
                    f"{case.name}.mass",
                    mp["mass"],
                    None,
                    mtom,
                    message=f"case {case.name!r} mass {mp['mass']:.1f} kg exceeds MTOM {mtom:.1f} kg",
                )
            cg = mp["cg"]
            out.append(
                CaseResult(
                    name=case.name,
                    mass=mp["mass"],
                    cg_x=cg[0],
                    cg_y=cg[1],
                    cg_z=cg[2],
                    ixx=mp["ixx"],
                    iyy=mp["iyy"],
                    izz=mp["izz"],
                    ixy=mp["ixy"],
                    ixz=mp["ixz"],
                    iyz=mp["iyz"],
                    breakdown=mp["breakdown"],
                )
            )
        return MassOutput(
            cases=out,
            items_without_inertia=no_inertia,
            method="rigid-body buildup (Σm, moment balance, parallel-axis theorem)",
        )
