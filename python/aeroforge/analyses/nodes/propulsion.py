"""Graph node: ``aeroforge.propulsion_table/1`` from the canonical propulsion definition."""

from __future__ import annotations

import json
from typing import Annotated

from pydantic import Field

from aeroforge.analyses.nodes._common import (
    DEFAULT_K_LOSS,
    PROPULSION_READS,
    Frozen,
    propulsion_model,
)
from aeroforge.analyses.propulsion.table import build_engine_entry, build_propulsion_table
from aeroforge.graph import AnalysisNode, NodeContext


class PropTableSettings(Frozen):
    throttle: list[float] = Field(default_factory=lambda: [0.0, 0.25, 0.5, 0.75, 1.0])
    airspeed: list[float] = Field(default_factory=lambda: [0.0, 20.0, 40.0, 60.0, 80.0, 100.0])
    """True airspeed axis, m/s."""
    altitude: list[float] = Field(default_factory=lambda: [0.0, 1500.0, 3000.0, 4500.0, 6000.0])
    """Geometric altitude axis, m."""
    k_loss: float = Field(DEFAULT_K_LOSS, gt=0.0, le=1.0)
    delta_isa: float = 0.0


class PropTableOutput(Frozen):
    table_json: str
    """The table document (canonical JSON text; numeric content is SI per the contract)."""
    n_engines: Annotated[int, Field(json_schema_extra={"unit": "1"})]
    notes: list[str]
    validity: str = "unvalidated"
    model_uncertainty_basis: str = (
        "unquantified: momentum theory with an assumed loss factor; Gagg–Ferrar lapse (data range "
        "not verified); constant BSFC"
    )
    numerical_error_method: str = (
        "thrust from power by Brent root (xtol 1e-12·T_static): negligible"
    )


class PropulsionTableNode(AnalysisNode):
    type_id = "propulsion.table"
    version = "1"
    reads = PROPULSION_READS
    produces = PropTableOutput
    fidelity = "low"
    provenance = "analytical"
    settings_model = PropTableSettings

    def run(self, ctx: NodeContext) -> PropTableOutput:
        st = PropTableSettings.model_validate(ctx.settings)
        model, installs, notes = propulsion_model(ctx, st.k_loss, st.delta_isa)
        ctx.warn(f"propeller loss factor k_loss={st.k_loss} is an assumption, not data")
        n = len(installs)
        entries = [
            build_engine_entry(
                i["id"],
                model,
                position_struct=i["position_struct"],
                thrust_axis_struct=i["thrust_axis_struct"],
                throttle=st.throttle,
                airspeed=st.airspeed,
                altitude=st.altitude,
                n_engines_in_model=n,
            )
            for i in installs
        ]
        notes = [*notes, "fuel engines: power_draw reports shaft power; jets: 0 (use fuel_flow)"]
        table = build_propulsion_table(
            entries,
            {
                "solver": "aeroforge.analyses",
                "solver_version": self.version,
                "notes": "; ".join(notes),
            },
        )
        return PropTableOutput(
            table_json=json.dumps(table, sort_keys=True, separators=(",", ":")),
            n_engines=n,
            notes=notes,
        )
