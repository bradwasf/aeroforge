"""TEST-ONLY analysis nodes for the optimisation validation cases (O1 Rosenbrock, O3 Sellar)
run through the graph. Not discipline analyses: they read plain numeric model fields (the
horizontal tail's leading-edge coordinates, which take any value) and return analytic test
functions of their values, so the optimiser can be checked end to end through the graph.
"""

from __future__ import annotations

import math
from typing import Annotated

import service_toy_plugins as TP
from pydantic import BaseModel

from aeroforge.graph import AnalysisNode, NodeContext
from aeroforge.model.quantity import Q

#: design-variable pointers (metres in the model; the test functions use the bare numbers)
ROSEN_X1 = "/geometry/wings/htail/sections/0/leading_edge/2"
ROSEN_X2 = "/geometry/wings/htail/sections/1/leading_edge/2"
SELLAR_X = "/geometry/wings/htail/sections/0/leading_edge/2"
SELLAR_Z1 = "/geometry/wings/htail/sections/1/leading_edge/2"
SELLAR_Z2 = "/geometry/wings/htail/sections/1/leading_edge/0"


def _le(ctx: NodeContext) -> list[list[float]]:
    return [s["leading_edge"] for s in ctx.read("/geometry/wings/htail/sections")]


class RosenOut(BaseModel):
    f: Annotated[float, Q("1")]


class RosenbrockNode(AnalysisNode):
    """f = 100 (x2 − x1²)² + (1 − x1)² of two model coordinates (TEST-ONLY)."""

    type_id = "test.rosenbrock"
    version = "1"
    reads = ("/geometry/wings/htail/sections",)
    produces = RosenOut

    def run(self, ctx: NodeContext) -> RosenOut:
        le = _le(ctx)
        x1, x2 = le[0][2], le[1][2]
        return RosenOut(f=100 * (x2 - x1 * x1) ** 2 + (1 - x1) ** 2)


class SellarOut(BaseModel):
    obj: Annotated[float, Q("1")]
    y1: Annotated[float, Q("1")]
    y2: Annotated[float, Q("1")]


def sellar(x: float, z1: float, z2: float) -> tuple[float, float, float]:
    """Sellar's coupled disciplines solved in closed form, as stated in the OpenMDAO docs:
    y1 = z1² + z2 + x − 0.2 y2 and y2 = √y1 + z1 + z2. With s = √y1, eliminating y2 gives
    s² + 0.2 s − (z1² + z2 + x − 0.2(z1 + z2)) = 0, whose non-negative root is the solution.
    Returns (objective x² + z2 + y1 + e^{−y2}, y1, y2)."""
    c = z1 * z1 + z2 + x - 0.2 * (z1 + z2)
    if c < 0:
        raise ValueError("no solution with sqrt(y1) >= 0 for these inputs")
    s = (-0.2 + math.sqrt(0.04 + 4 * c)) / 2
    y1, y2 = s * s, s + z1 + z2
    return x * x + z2 + y1 + math.exp(-y2), y1, y2


class SellarNode(AnalysisNode):
    """The Sellar two-discipline problem (OpenMDAO docs statement) of three model
    coordinates, with an exact (closed-form) multidisciplinary analysis (TEST-ONLY)."""

    type_id = "test.sellar"
    version = "1"
    reads = ("/geometry/wings/htail/sections",)
    produces = SellarOut

    def run(self, ctx: NodeContext) -> SellarOut:
        le = _le(ctx)
        obj, y1, y2 = sellar(le[0][2], le[1][2], le[1][0])
        return SellarOut(obj=obj, y1=y1, y2=y2)


def plugins():
    p = TP.plugins()
    p.node_types.register(RosenbrockNode)
    p.node_types.register(SellarNode)
    return p


GRAPH = {"nodes": [*TP.BASE_NODES, {"name": "rosen", "type": "test.rosenbrock"},
                   {"name": "sellar", "type": "test.sellar"}]}
