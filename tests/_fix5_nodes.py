"""TEST-ONLY nodes for ``test_graph_fix5.py`` (fix round 5): importable by spawned and
restarted processes.

``DictUp`` produces nested dict outputs whose produced key order is *not* sorted, with values
whose left-to-right float sum depends on that order (1e16 - 1e16 + 1.0 = 1.0, whereas the
sorted order a, y, z gives 1e16 + -1e16 ... = 0.0). ``DictDown`` consumes them and reports,
for every dict it received, the key order and the bit pattern (``float.hex``) of its plain
left-to-right sum, so a fresh and a cached run can be compared bit for bit.
"""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict

from aeroforge.graph import AnalysisNode
from aeroforge.model.quantity import Q

U = Annotated[float, Q("1")]


class Inner(BaseModel):
    w: dict[str, U]


class DictOut(BaseModel):
    model_config = ConfigDict(extra="allow")
    flat: dict[str, U]
    nested: dict[str, dict[str, U]]
    inner: Inner
    rows: list[dict[str, U]]
    neg_zero: U


def produced() -> DictOut:
    z = {"z": 1e16, "y": -1e16, "a": 1.0}
    return DictOut(
        flat=dict(z),
        nested={"q": dict(z), "b": {"m": -0.0, "c": 2.0}},
        inner=Inner(w={"k": 3.0, "e": -3.0, "d": 0.5}),
        rows=[dict(z), {"t": 1.0, "s": 2.0}],
        neg_zero=-0.0,
        late_extra=1.0,
        early_extra=2.0,
    )


class DictUp(AnalysisNode):
    type_id, version, produces = "fix5.dict_up", "1", DictOut

    def run(self, ctx: Any) -> DictOut:
        return produced()


def _sum(d: dict[str, float]) -> str:
    acc = 0.0
    for v in d.values():  # a plain left-to-right accumulation (``sum`` is compensated)
        acc += v
    return acc.hex()


def fingerprint(o: DictOut) -> dict[str, Any]:
    """Key orders, left-to-right sums and float bits of everything a consumer can observe."""
    dicts = {
        "flat": o.flat,
        "nested.q": o.nested["q"],
        "nested.b": o.nested["b"],
        "inner.w": o.inner.w,
        "rows.0": o.rows[0],
        "rows.1": o.rows[1],
    }
    return {
        "nested order": list(o.nested),
        "extra order": list(o.model_extra or {}),
        "orders": {k: list(d) for k, d in dicts.items()},
        "sums": {k: _sum(d) for k, d in dicts.items()},
        "bits": {k: [v.hex() for v in d.values()] for k, d in dicts.items()},
        "neg_zero": o.neg_zero.hex(),
    }


class Sum(BaseModel):
    value: U


#: what each consumer run observed (declared run-time state: not part of the key)
SEEN: list[dict[str, Any]] = []


class DictDown(AnalysisNode):
    type_id, version, produces, needs = "fix5.dict_down", "1", Sum, ("up",)
    runtime_state = frozenset({"SEEN"})

    def run(self, ctx: Any) -> dict[str, float]:
        fp = fingerprint(ctx.input("up"))
        SEEN.append(fp)
        return {"value": float.fromhex(fp["sums"]["flat"])}
