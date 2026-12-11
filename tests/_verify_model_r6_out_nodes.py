"""TEST-ONLY models and nodes for ``verify_model_r6_outputs.py`` (round-6 re-check).

Importable (leading underscore: not collected), so a restarted process can rebuild the same
graph. Each variant has a producer whose output holds dicts in a non-sorted order (and, where
relevant, private state and ``-0.0``), and a generic consumer that emits a signature of the
instance it was given: types at every level, dict key order, float bits, private attributes
and ``model_fields_set`` excluded. ``total`` is a left-to-right sum over every float leaf, so
dict order changes it (``1e16, -1e16, 1.0`` sums to 1.0; sorted, to 0.0).

``model_post_init`` side effects are counted in the file named by ``R6_POSTINIT`` (one line
per call), read with ``os.getenv`` inside the call so the path is not hashed.
"""

from __future__ import annotations

import collections
import datetime as dt
import os
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, field_validator

from aeroforge.graph import AnalysisGraph, AnalysisNode, NodeContext, NodeSpec
from aeroforge.model.quantity import Q

U = Annotated[float, Q("1")]
UI = Annotated[int, Q("1")]

BIG = {"z": 1e16, "y": -1e16, "a": 1.0}


def sig(x: Any) -> str:
    if isinstance(x, BaseModel):
        return (
            f"{type(x).__qualname__}({sig(dict(x.__dict__))};"
            f"extra={sig(x.__pydantic_extra__)};priv={sig(x.__pydantic_private__)})"
        )
    if isinstance(x, dict):
        inner = ",".join(f"{k!r}:{sig(v)}" for k, v in x.items())
        return f"{type(x).__qualname__}{{{inner}}}"
    if isinstance(x, list | tuple):
        return f"{type(x).__qualname__}[" + ",".join(sig(v) for v in x) + "]"
    if isinstance(x, float):
        return x.hex()
    return f"{type(x).__qualname__}:{x!r}"


def total(x: Any) -> float:
    acc = 0.0
    if isinstance(x, BaseModel):
        x = dict(x.__dict__)
    if isinstance(x, dict):
        for v in x.values():
            acc += total(v)
    elif isinstance(x, list | tuple):
        for v in x:
            acc += total(v)
    elif isinstance(x, float):
        acc += x
    return acc


def _tick(name: str) -> None:
    path = os.getenv("R6_POSTINIT")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(name + "\n")


# --- C: dict order ----------------------------------------------------------------------
class Inner(BaseModel):
    m: dict[str, U]


class NestedDicts(BaseModel):
    d: dict[str, dict[str, U]]
    lst: list[dict[str, U]]
    inner: dict[str, Inner]


class Ordered(BaseModel):
    od: collections.OrderedDict[str, U]
    dd: collections.defaultdict[str, Annotated[float, Q("1"), Field(default_factory=float)]]


class MyDict(dict):
    pass


class DictSub(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)
    d: MyDict


class NegZero(BaseModel):
    x: U
    v: list[U]
    m: dict[str, U]


# --- G: R5-6 ----------------------------------------------------------------------------
class PrivDep(BaseModel):
    """``_b`` and ``_c`` derive from ``_a``, itself derived from a field."""

    model_config = ConfigDict(frozen=True)
    x: U
    _a: list[float] = PrivateAttr(default_factory=list)
    _b: dict[str, float] = PrivateAttr(default_factory=dict)
    _c: float = PrivateAttr(default=0.0)

    @field_validator("x")
    @classmethod
    def ft_to_m(cls, v: float) -> float:
        _tick("validator")
        return v * 0.3048

    def model_post_init(self, context: Any, /) -> None:
        _tick("PrivDep")
        self._a = [self.x, self.x * 2.0]
        self._b = {"z": self._a[1], "a": self._a[0]}
        self._c = sum(self._b.values())


class FInner(BaseModel):
    model_config = ConfigDict(frozen=True)
    y: U
    _half: float = PrivateAttr(default=0.0)

    def model_post_init(self, context: Any, /) -> None:
        _tick("FInner")
        self._half = self.y / 2.0


class FOuter(BaseModel):
    model_config = ConfigDict(frozen=True)
    inner: FInner
    items: tuple[FInner, ...]
    _n: int = PrivateAttr(default=0)

    def model_post_init(self, context: Any, /) -> None:
        _tick("FOuter")
        self._n = len(self.items)


class Cat(BaseModel):
    model_config = ConfigDict(frozen=True)
    kind: Literal["cat"] = "cat"
    lives: UI
    _tag: str = PrivateAttr(default_factory=str)

    def model_post_init(self, context: Any, /) -> None:
        _tick("Cat")
        self._tag = f"cat/{self.lives}"


class Dog(BaseModel):
    model_config = ConfigDict(frozen=True)
    kind: Literal["dog"] = "dog"
    bark: U
    _tag: str = PrivateAttr(default_factory=str)

    def model_post_init(self, context: Any, /) -> None:
        _tick("Dog")
        self._tag = f"dog/{self.bark}"


class Pets(BaseModel):
    model_config = ConfigDict(frozen=True)
    pets: list[Annotated[Cat | Dog, Field(discriminator="kind")]]


def _make(name: str) -> BaseModel:
    if name == "nested":
        return NestedDicts(
            d={"q": dict(BIG), "b": {"y": 2.0, "x": 1.0}},
            lst=[dict(BIG), {"k": 3.0, "c": 4.0}],
            inner={"w": Inner(m=dict(BIG)), "c": Inner(m={"b": 1.0, "a": 2.0})},
        )
    if name == "ordered":
        dd: collections.defaultdict[str, Annotated[float, Q("1"), Field(default_factory=float)]] = (
            collections.defaultdict(float)
        )
        dd.update(BIG)
        return Ordered(od=collections.OrderedDict(BIG), dd=dd)
    if name == "negzero":
        return NegZero(x=-0.0, v=[-0.0, 0.0, -0.0], m={"z": -0.0, "a": 0.0})
    if name == "privdep":
        return PrivDep(x=10.0)
    if name == "frozen_nested":
        return FOuter(inner=FInner(y=3.0), items=(FInner(y=1.0), FInner(y=-0.0)))
    if name == "union":
        return Pets(pets=[Dog(bark=2.5), Cat(lives=9), Dog(bark=-0.0)])
    raise KeyError(name)


VARIANTS = {
    "nested": NestedDicts,
    "ordered": Ordered,
    "negzero": NegZero,
    "privdep": PrivDep,
    "frozen_nested": FOuter,
    "union": Pets,
}


def _producer(name: str, model: type[BaseModel]) -> type[AnalysisNode]:
    def run(self: AnalysisNode, ctx: NodeContext) -> BaseModel:
        return _make(name)

    return type(
        f"Up_{name}",
        (AnalysisNode,),
        {
            "type_id": f"r6o.up_{name}",
            "version": "1",
            "produces": model,
            "run": run,
            "__module__": __name__,
            "__qualname__": f"Up_{name}",
        },
    )


PRODUCERS = {name: _producer(name, model) for name, model in VARIANTS.items()}
for _name, _cls in PRODUCERS.items():
    globals()[_cls.__name__] = _cls


class Sig(BaseModel):
    sig: str
    total: U


class Consumer(AnalysisNode):
    type_id = "r6o.consumer"
    version = "1"
    produces = Sig
    needs = ("up",)

    def run(self, ctx: NodeContext) -> Sig:
        x = ctx.input("up")
        return Sig(sig=sig(x), total=total(x))


class ConsumerProc(Consumer):
    executor = "process"


def graph(name: str, k: int, proc: bool = False) -> AnalysisGraph:
    return AnalysisGraph(
        [
            NodeSpec("up", PRODUCERS[name]),
            NodeSpec(
                "c", ConsumerProc if proc else Consumer, inputs={"up": "up"}, settings={"k": k}
            ),
        ]
    )


# --- E: time zones refused at the boundary (thread and process executors) -----------------
class When(BaseModel):
    t: dt.datetime
    v: U


def _tz(which: str) -> dt.tzinfo:
    if which == "zoneinfo":
        from zoneinfo import ZoneInfo

        return ZoneInfo("Europe/Paris")
    if which == "utc":
        return dt.timezone(dt.timedelta(0))  # dt.UTC (a value) would make it uncacheable
    return dt.timezone(dt.timedelta(hours=5, minutes=30))


def _tz_producer(which: str, executor: str) -> type[AnalysisNode]:
    def run(self: AnalysisNode, ctx: NodeContext) -> When:
        return When(t=dt.datetime(2026, 6, 1, 12, 0, tzinfo=_tz(which)), v=1.0)

    name = f"Tz_{which}_{executor}"
    return type(
        name,
        (AnalysisNode,),
        {
            "type_id": f"r6o.tz_{which}_{executor}",
            "version": "1",
            "produces": When,
            "executor": executor,
            "run": run,
            "__module__": __name__,
            "__qualname__": name,
        },
    )


TZ_PRODUCERS = {
    (w, e): _tz_producer(w, e) for w in ("zoneinfo", "utc", "fixed") for e in ("thread", "process")
}
for _cls in TZ_PRODUCERS.values():
    globals()[_cls.__name__] = _cls
