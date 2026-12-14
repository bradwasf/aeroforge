"""TEST-ONLY analysis nodes for the validation-campaign optimisation checks
(tests/verify_bench_mc_optim.py). Not discipline analyses: they read three plain numeric model
coordinates (the horizontal tail's leading-edge coordinates, which take any value) and return
analytic test functions of their bare values.

- ``bmc.hs35``: Hock–Schittkowski problem 35 (objective and the constraint's left-hand side).
- ``bmc.sellar_gs``: the Sellar two-discipline problem with its coupled disciplines
  y1 = z1² + z2 + x − 0.2 y2 and y2 = √y1 + z1 + z2 solved by Gauss–Seidel fixed-point
  iteration until successive iterates agree to 1e-15 (absolute and relative), an MDA
  different from the closed-form one in ``_optim_nodes``.
"""

from __future__ import annotations

import math
from typing import Annotated

import service_toy_plugins as TP
from pydantic import BaseModel

from aeroforge.graph import AnalysisNode, NodeContext
from aeroforge.model.quantity import Q

X1 = "/geometry/wings/htail/sections/0/leading_edge/2"
X2 = "/geometry/wings/htail/sections/1/leading_edge/2"
X3 = "/geometry/wings/htail/sections/1/leading_edge/0"


def _xyz(ctx: NodeContext) -> tuple[float, float, float]:
    le = [s["leading_edge"] for s in ctx.read("/geometry/wings/htail/sections")]
    return le[0][2], le[1][2], le[1][0]


def hs35(x1: float, x2: float, x3: float) -> tuple[float, float]:
    """HS35 objective and constraint left-hand side x1 + x2 + 2 x3 (feasible when ≤ 3)."""
    f = (9.0 - 8.0 * x1 - 6.0 * x2 - 4.0 * x3 + 2.0 * x1 * x1 + 2.0 * x2 * x2 + x3 * x3
         + 2.0 * x1 * x2 + 2.0 * x1 * x3)
    return f, x1 + x2 + 2.0 * x3


class HS35Out(BaseModel):
    f: Annotated[float, Q("1")]
    c: Annotated[float, Q("1")]


class HS35Node(AnalysisNode):
    """Hock–Schittkowski problem 35 of three model coordinates (TEST-ONLY)."""

    type_id = "bmc.hs35"
    version = "1"
    reads = ("/geometry/wings/htail/sections",)
    produces = HS35Out

    def run(self, ctx: NodeContext) -> HS35Out:
        f, c = hs35(*_xyz(ctx))
        return HS35Out(f=f, c=c)


def sellar_gs(x: float, z1: float, z2: float) -> tuple[float, float, float]:
    """(objective x² + z2 + y1 + e^{−y2}, y1, y2) with a Gauss–Seidel MDA."""
    y1, y2 = 1.0, 1.0
    for _ in range(500):
        y1n = z1 * z1 + z2 + x - 0.2 * y2
        if y1n < 0.0:
            raise ValueError("y1 < 0: discipline 2 is undefined")
        y2n = math.sqrt(y1n) + z1 + z2
        done = (abs(y1n - y1) <= 1e-15 * max(1.0, abs(y1n))
                and abs(y2n - y2) <= 1e-15 * max(1.0, abs(y2n)))
        y1, y2 = y1n, y2n
        if done:
            return x * x + z2 + y1 + math.exp(-y2), y1, y2
    raise RuntimeError("Gauss–Seidel MDA did not converge")


class SellarOut(BaseModel):
    obj: Annotated[float, Q("1")]
    y1: Annotated[float, Q("1")]
    y2: Annotated[float, Q("1")]


class SellarGSNode(AnalysisNode):
    """Sellar problem with a fixed-point MDA of three model coordinates (TEST-ONLY)."""

    type_id = "bmc.sellar_gs"
    version = "1"
    reads = ("/geometry/wings/htail/sections",)
    produces = SellarOut

    def run(self, ctx: NodeContext) -> SellarOut:
        obj, y1, y2 = sellar_gs(*_xyz(ctx))
        return SellarOut(obj=obj, y1=y1, y2=y2)


def plugins():
    p = TP.plugins()
    p.node_types.register(HS35Node)
    p.node_types.register(SellarGSNode)
    return p


GRAPH = {"nodes": [*TP.BASE_NODES, {"name": "hs35", "type": "bmc.hs35"},
                   {"name": "sellar", "type": "bmc.sellar_gs"}]}
