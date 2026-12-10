"""TEST-ONLY nodes for ``verify_model_r5_outputs.py`` (round-5 re-check of O-R4-d).

Importable (leading underscore: not collected) so that ``executor = "process"`` children and
restarted processes can import them. ``Ft.to_m`` converts feet to metres and appends one line
per call to the file named by ``R5_COUNT`` (calls in children and restarts count too). The
counter path is read with ``os.getenv`` inside the call (``os.environ`` reached as a value
would make the node uncacheable), so it is not a value the cache key hashes.
"""

from __future__ import annotations

import os
from typing import Annotated, Any

from pydantic import BaseModel, field_validator

from aeroforge.graph import AnalysisNode, NodeContext
from aeroforge.model.quantity import Q


def _tick(v: float) -> None:
    path = os.getenv("R5_COUNT")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"{v!r}\n")


def count() -> int:
    path = os.getenv("R5_COUNT")
    try:
        with open(path or "", encoding="utf-8") as f:
            return len(f.read().splitlines())
    except FileNotFoundError:
        return 0


class Ft(BaseModel):
    value: Annotated[float, Q("m", ge=0.0)]

    @field_validator("value")
    @classmethod
    def to_m(cls, v: float) -> float:
        _tick(v)
        return v * 0.3048


class Out(BaseModel):
    value: Annotated[float, Q("m")]


class Inst(AnalysisNode):
    type_id = "r5o.inst"
    version = "1"
    produces = Ft

    def run(self, ctx: NodeContext) -> Ft:
        return Ft(value=10.0)


class Mapping(AnalysisNode):
    type_id = "r5o.map"
    version = "1"
    produces = Ft

    def run(self, ctx: NodeContext) -> dict[str, Any]:
        return {"value": 10.0}


class InstProc(Inst):
    executor = "process"


class Consumer(AnalysisNode):
    """Re-emits what it saw upstream (no validators on ``Out``)."""

    type_id = "r5o.consumer"
    version = "1"
    produces = Out
    needs = ("up",)

    def run(self, ctx: NodeContext) -> Out:
        return Out(value=ctx.input("up").value)


class ReadsX(AnalysisNode):
    """Reads ``/value`` of a generic document (``model_loader=None``)."""

    type_id = "r5o.readsx"
    version = "1"
    reads = ("/value",)
    produces = Out

    def run(self, ctx: NodeContext) -> Out:
        return Out(value=ctx.read("/value"))
