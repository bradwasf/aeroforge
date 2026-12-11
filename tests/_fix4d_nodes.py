"""TEST-ONLY nodes for ``test_graph_fix4d.py`` (finding O-R4-d: output validators must run
exactly once). Importable (leading underscore: not collected) so that ``executor = "process"``
nodes can be unpickled in spawned children and restarted processes can import them.

``Feet.ft_to_m`` converts feet to metres (0.3048 m/ft, exact) and appends one line per call
to the file named by ``AEROFORGE_FIX4D_COUNT``, so calls made in this process, in spawned
children and in restarted processes are all counted. (A module-level list would not do: it is
a global reached from the node, so its contents enter the cache key and every call would
change the key.)
"""

from __future__ import annotations

import os
from typing import Annotated

from pydantic import BaseModel, field_validator

from aeroforge.graph import AnalysisNode, NodeContext
from aeroforge.model.quantity import Q

M_PER_FT = 0.3048


def _count(v: float) -> None:
    with open(os.getenv("AEROFORGE_FIX4D_COUNT", ""), "a", encoding="utf-8") as f:
        f.write(f"{v!r}\n")


def calls() -> list[str]:
    """Arguments of every ``ft_to_m`` call so far (``repr``), in call order."""
    try:
        with open(os.getenv("AEROFORGE_FIX4D_COUNT", ""), encoding="utf-8") as f:
            return f.read().splitlines()
    except FileNotFoundError:
        return []


class Feet(BaseModel):
    value: Annotated[float, Q("m", ge=0.0)]

    @field_validator("value")
    @classmethod
    def ft_to_m(cls, v: float) -> float:
        _count(v)
        return v * M_PER_FT


class Seen(BaseModel):
    """What a consumer saw upstream (no validators)."""

    value: Annotated[float, Q("m")]


class ReturnsInstance(AnalysisNode):
    type_id = "fix4d.instance"
    version = "1"
    produces = Feet

    def run(self, ctx: NodeContext) -> Feet:
        return Feet(value=10.0)


class ReturnsMapping(AnalysisNode):
    type_id = "fix4d.mapping"
    version = "1"
    produces = Feet

    def run(self, ctx: NodeContext) -> dict[str, float]:
        return {"value": 10.0}


class ReturnsInstanceProcess(AnalysisNode):
    type_id = "fix4d.instance_process"
    version = "1"
    produces = Feet
    executor = "process"

    def run(self, ctx: NodeContext) -> Feet:
        return Feet(value=10.0)


class Consumer(AnalysisNode):
    """Copies the upstream value it was given (settings only change its key)."""

    type_id = "fix4d.consumer"
    version = "1"
    needs = ("src",)
    produces = Seen

    def run(self, ctx: NodeContext) -> Seen:
        return Seen(value=ctx.input("src").value)
