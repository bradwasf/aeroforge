"""Round-5 re-check: output validators run exactly once (O-R4-d), the rebuild of stored
outputs (``restore_outputs``), tampered results and the key-schema bump ``/4`` -> ``/5``.

Expectations, fixed in writing before the first run (report, "Round-5 re-check", O and V):

O1  A value-transforming validator runs exactly once per produced output on every path
    (fresh thread / process run, mapping / instance return, downstream input, cache hit,
    restart, notebook, ``result()``, a ``model_loader=None`` input instance); consumers,
    cache hits and ``result()`` see 10 ft -> 3.048 m.
O2  For each ``produces`` variant either the node fails at the boundary
    (``OutputRoundTripError`` / ``ValidationError``) or every later instance is identical to
    the instance the node returned, by a check stricter than the engine's ``_same``
    (``type()`` at every level, dict key order, float bit patterns, ``tzinfo`` and the UTC
    offset 180 days later, ``repr``). A wrong value served without an error is a defect.
O3  Only a re-hashed, schema-valid value is served from a tampered store (documented); any
    other undetected tamper that needs no hash computation is a defect.
V   A record stored under key schema ``/4`` is never served to a ``/5`` engine.

All comparisons are exact. A test marked ``xfail(strict=True)`` is a confirmed defect.
"""

from __future__ import annotations

import datetime as dt
import json
import math
import os
import shutil
import struct
import subprocess
import sys
import threading
from pathlib import Path
from typing import Annotated, Any, Generic, Literal, TypeVar
from zoneinfo import ZoneInfo

import _verify_graph_nodes as V
import _verify_model_r5_out_nodes as N
import pytest
from pydantic import (
    BaseModel,
    ConfigDict,
    Discriminator,
    Field,
    PrivateAttr,
    Tag,
    computed_field,
    field_serializer,
    field_validator,
    model_serializer,
)

from aeroforge.graph import AnalysisGraph, AnalysisNode, Engine, NodeSpec
from aeroforge.graph import engine as engine_mod
from aeroforge.model.canonical import canonical_json, sha256_hex
from aeroforge.model.quantity import Q
from aeroforge.project import ResultStore
from aeroforge.project.results import CorruptResultError

HERE = Path(__file__).parent
U = Annotated[float, Q("1")]


@pytest.fixture
def counter(tmp_path, monkeypatch):
    path = tmp_path / "count.txt"
    monkeypatch.setenv("R5_COUNT", str(path))
    return path


# =========================================================================================
# O1: validator call counts on every path
# =========================================================================================
def _graph(up: type[AnalysisNode], k: int = 0) -> AnalysisGraph:
    return AnalysisGraph(
        [NodeSpec("up", up), NodeSpec("c", N.Consumer, inputs={"up": "up"}, settings={"k": k})]
    )


@pytest.mark.parametrize("up", [N.Inst, N.Mapping, N.InstProc], ids=["inst", "map", "proc"])
def test_o1_fresh_run_cache_hit_and_result_validate_once(up, counter, tmp_path):
    st = ResultStore(tmp_path / "results")
    r1 = Engine(_graph(up), st, model_loader=None).run({})
    assert r1.ok and (r1.outcomes["up"], r1.outcomes["c"]) == ("executed", "executed")
    fresh = (r1.records["up"].outputs["value"], r1.records["c"].outputs["value"], N.count())
    # cache hit of the producer, consumer re-run (new engine, persistent store)
    eng2 = Engine(_graph(up, k=1), st, model_loader=None)
    r2 = eng2.run({})
    assert (r2.outcomes["up"], r2.outcomes["c"]) == ("cached", "executed")
    hit = (r2.records["c"].outputs["value"], N.count())
    rec = eng2.result({}, "up")
    assert rec is not None
    after_result = (rec.outputs["value"], N.count())
    assert (fresh, hit, after_result) == ((3.048, 3.048, 1), (3.048, 1), (3.048, 1))


RESTART = r"""
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import _verify_model_r5_out_nodes as N
from aeroforge.graph import AnalysisGraph, Engine, NodeSpec
from aeroforge.project import ResultStore
g = AnalysisGraph([NodeSpec("up", N.Inst),
                   NodeSpec("c", N.Consumer, inputs={"up": "up"}, settings={"k": int(sys.argv[3])})])
r = Engine(g, ResultStore(Path(sys.argv[2])), model_loader=None).run({})
print(r.outcomes["up"], r.outcomes["c"], r.records["c"].outputs["value"], N.count())
"""

NOTEBOOK = r"""
import sys
from pathlib import Path
from typing import Annotated
from pydantic import BaseModel, field_validator
from aeroforge.graph import AnalysisGraph, AnalysisNode, Engine, NodeSpec
from aeroforge.model.quantity import Q
from aeroforge.project import ResultStore
import os

class Ft(BaseModel):
    value: Annotated[float, Q("m")]
    @field_validator("value")
    @classmethod
    def to_m(cls, v):
        with open(os.getenv("R5_CALLS"), "a") as f:
            f.write("x\n")
        return v * 0.3048

class Up(AnalysisNode):
    type_id, version, produces = "r5nb.up", "1", Ft
    def run(self, ctx):
        return Ft(value=10.0)

class C(AnalysisNode):
    type_id, version, produces, needs = "r5nb.c", "1", Ft, ("up",)
    def run(self, ctx):
        return {"value": ctx.input("up").value / 0.3048}

g = AnalysisGraph([NodeSpec("up", Up), NodeSpec("c", C, inputs={"up": "up"},
                                                  settings={"k": int(sys.argv[3])})])
r = Engine(g, ResultStore(Path(sys.argv[1])), model_loader=None).run({})
print(r.outcomes["up"], r.outcomes["c"], r.records["up"].outputs["value"],
      r.records["c"].outputs["value"], len(Path(os.getenv("R5_CALLS")).read_text().splitlines()))
"""


def test_o1_restart_validates_once(counter, tmp_path):
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    out = []
    for k in (0, 1, 1):
        out.append(
            subprocess.run(
                [sys.executable, "-c", RESTART, str(HERE), str(tmp_path / "results"), str(k)],
                capture_output=True,
                text=True,
                check=True,
                env=env,
            ).stdout.strip()
        )
    assert out == [
        "executed executed 3.048 1",
        "cached executed 3.048 1",
        "cached cached 3.048 1",
    ]


def test_o1_notebook_validates_once(tmp_path):
    calls = tmp_path / "calls.txt"
    out = [
        subprocess.run(
            [sys.executable, "-c", NOTEBOOK, str(tmp_path / "results"), str(calls), str(k)],
            capture_output=True,
            text=True,
            check=True,
            env={**os.environ, "R5_CALLS": str(calls)},
        ).stdout.strip()
        for k in (0, 1)
    ]
    # the consumer validates its own mapping once per run (10 ft again -> 3.048 m): 1 call for
    # the producer + 1 per consumer run; the producer's validator never runs again
    assert out == ["executed executed 3.048 3.048 2", "cached executed 3.048 3.048 3"]


def test_o1_input_instance_without_loader_validates_once(counter):
    eng = Engine(AnalysisGraph([NodeSpec("r", N.ReadsX)]), model_loader=None)
    m = N.Ft(value=10.0)
    assert N.count() == 1
    r = eng.run(m)
    assert (r.records["r"].outputs["value"], N.count()) == (3.048, 1)
    assert eng.status(m)["r"].state == "fresh" and N.count() == 1


# =========================================================================================
# O2: the rebuild never serves a value that differs from the one produced
# =========================================================================================
def _bits(x: float) -> bytes:
    return struct.pack("<d", x)


def strict_diff(a: Any, b: Any, path: str = "") -> list[str]:
    """Differences a consumer could observe between ``a`` (produced) and ``b`` (served)."""
    if type(a) is not type(b):
        return [f"{path}: type {type(a).__name__} != {type(b).__name__}"]
    if isinstance(a, BaseModel):
        out = strict_diff(dict(a.__dict__), dict(b.__dict__), path)
        out += strict_diff(a.__pydantic_extra__, b.__pydantic_extra__, path + "/<extra>")
        out += strict_diff(a.__pydantic_private__, b.__pydantic_private__, path + "/<private>")
        return out
    if isinstance(a, dict):
        if list(a) != list(b):
            return [f"{path}: key order {list(a)} != {list(b)}"]
        return [d for k in a for d in strict_diff(a[k], b[k], f"{path}/{k}")]
    if isinstance(a, list | tuple):
        if len(a) != len(b):
            return [f"{path}: length"]
        return [
            d
            for i, (x, y) in enumerate(zip(a, b, strict=True))
            for d in strict_diff(x, y, f"{path}/{i}")
        ]
    if isinstance(a, float):
        return [] if _bits(a) == _bits(b) else [f"{path}: float {a!r} != {b!r}"]
    if isinstance(a, dt.datetime):
        later = dt.timedelta(days=180)
        if (a.tzinfo is None) != (b.tzinfo is None) or (
            a.tzinfo is not None and (a + later).utcoffset() != (b + later).utcoffset()
        ):
            return [f"{path}: tzinfo {a.tzinfo!r} != {b.tzinfo!r}"]
    if isinstance(a, threading.Lock().__class__):
        return []  # a fresh lock is the intended private state
    try:
        if a != b or repr(a) != repr(b):
            return [f"{path}: {a!r} != {b!r}"]
    except Exception as e:  # pragma: no cover
        return [f"{path}: comparison raised {e!r}"]
    return []


T = TypeVar("T")


class Inner(BaseModel):
    a: U

    @field_validator("a")
    @classmethod
    def twice(cls, v: float) -> float:
        return v * 2


class Nested(BaseModel):
    inner: Inner
    items: list[Inner]
    opt: Inner | None = None


class Cat(BaseModel):
    kind: Literal["cat"] = "cat"
    n: U


class Dog(BaseModel):
    kind: Literal["dog"] = "dog"
    n: U


class A1(BaseModel):
    n: U


class B1(BaseModel):
    n: U


class Disc(BaseModel):
    pet: Annotated[Cat | Dog, Field(discriminator="kind")]


def _kind(v: Any) -> str:
    return v.get("kind") if isinstance(v, dict) else v.kind


class CallDisc(BaseModel):
    pet: Annotated[Annotated[Cat, Tag("cat")] | Annotated[Dog, Tag("dog")], Discriminator(_kind)]


class SmartUnion(BaseModel):
    pet: A1 | B1


class Aliases(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    x: U = Field(alias="X")
    y: U = Field(validation_alias="Y", serialization_alias="YY")


class SerByAlias(BaseModel):
    model_config = ConfigDict(serialize_by_alias=True, validate_by_name=True)
    x: U = Field(alias="X")


class ValAssign(BaseModel):
    model_config = ConfigDict(validate_assignment=True)
    x: U

    @field_validator("x")
    @classmethod
    def twice(cls, v: float) -> float:
        return v * 2


class Frozen(BaseModel):
    model_config = ConfigDict(frozen=True)
    x: U


class ForbidComputed(BaseModel):
    model_config = ConfigDict(extra="forbid")
    x: U

    @computed_field  # type: ignore[prop-decorator]
    @property
    def y(self) -> Annotated[float, Q("1")]:
        return self.x * 2


class AllowExtra(BaseModel):
    model_config = ConfigDict(extra="allow")
    x: U


class Computed(BaseModel):
    x: U

    @computed_field  # type: ignore[prop-decorator]
    @property
    def y(self) -> Annotated[float, Q("1")]:
        return self.x * 2


class PrivDerived(BaseModel):
    x: U
    _cache: dict = PrivateAttr(default_factory=dict)

    def model_post_init(self, ctx: Any) -> None:
        self._cache["x2"] = self.x * 2


class PrivLock(BaseModel):
    x: U
    _lock: Any = PrivateAttr(default_factory=threading.Lock)


class SerRound(BaseModel):
    x: U

    @field_serializer("x")
    def r(self, v: float) -> float:
        return round(v, 2)


class ModelSerExtra(BaseModel):
    x: U

    @model_serializer
    def s(self) -> dict[str, Any]:
        return {"x": self.x, "tag": "v1"}


class ModelSerScaled(BaseModel):
    x: U

    @model_serializer
    def s(self) -> dict[str, Any]:
        return {"x": self.x * 2}


class Excluded(BaseModel):
    x: U
    hidden: U = Field(default=0.0, exclude=True)


class Types(BaseModel):
    d: str  # a Decimal has a number schema, so an output needs a unit, and Q makes it a float
    p: Path
    b: bytes
    naive: dt.datetime
    f1: U
    f2: U
    f3: U


class Gen(BaseModel, Generic[T]):  # noqa: UP046 (explicit Generic, as pydantic documents)
    x: T


class DictOut(BaseModel):
    w: dict[str, U]


class TzOut(BaseModel):
    t: dt.datetime


class NegZero(BaseModel):
    x: U


VARIANTS: dict[str, tuple[type[BaseModel], Any]] = {
    "nested/list/optional": (
        Nested,
        lambda: Nested(inner=Inner(a=1.0), items=[Inner(a=2.0)], opt=None),
    ),
    "discriminated union": (Disc, lambda: Disc(pet=Dog(n=1.0))),
    "callable discriminator": (CallDisc, lambda: CallDisc(pet=Dog(n=1.0))),
    "smart union of same-shape models": (SmartUnion, lambda: SmartUnion(pet=B1(n=1.0))),
    "aliases": (Aliases, lambda: Aliases(X=1.0, Y=2.0)),
    "serialize_by_alias": (SerByAlias, lambda: SerByAlias(X=1.0)),
    "validate_assignment": (ValAssign, lambda: _assign(ValAssign(x=1.0))),
    "extra=forbid + computed_field": (ForbidComputed, lambda: ForbidComputed(x=1.0)),
    "extra=allow": (AllowExtra, lambda: AllowExtra(x=1.0, note="n")),
    "computed_field": (Computed, lambda: Computed(x=1.0)),
    "private lock": (PrivLock, lambda: PrivLock(x=1.0)),
    "non-invertible field_serializer": (SerRound, lambda: SerRound(x=3.048)),
    "model_serializer adding a key": (ModelSerExtra, lambda: ModelSerExtra(x=1.0)),
    "model_serializer scaling": (ModelSerScaled, lambda: ModelSerScaled(x=1.0)),
    "Field(exclude=True)": (Excluded, lambda: Excluded(x=1.0, hidden=5.0)),
    "str/Path/bytes/naive datetime/float extremes": (
        Types,
        lambda: Types(
            d="1.10",
            p=Path("/tmp/a b"),
            b=b"\x00\x01abc",
            naive=dt.datetime(2026, 1, 1, 12),
            f1=0.1 + 0.2,
            f2=5e-324,
            f3=1.7976931348623157e308,
        ),
    ),
    "generic": (Gen[str], lambda: Gen[str](x="a")),
}
#: variants in which the served value differs from the produced one without an error
WRONG: dict[str, tuple[type[BaseModel], Any]] = {
    "dict key order": (DictOut, lambda: DictOut(w={"z": 1e16, "y": -1e16, "a": 1.0})),
    "ZoneInfo datetime": (
        TzOut,
        lambda: TzOut(t=dt.datetime(2026, 1, 15, 12, tzinfo=ZoneInfo("Europe/Paris"))),
    ),
    "-0.0": (NegZero, lambda: NegZero(x=-0.0)),
    "fixed-offset datetime (tzname)": (
        TzOut,
        lambda: TzOut(
            t=dt.datetime(2026, 1, 1, 12, tzinfo=dt.timezone(dt.timedelta(hours=5, minutes=30)))
        ),
    ),
}


def _assign(m: ValAssign) -> ValAssign:
    m.x = 3.0  # validated on assignment: 6.0
    return m


PRODUCED: list[Any] = []
SEEN: list[Any] = []


def _served(model: type[BaseModel], make: Any, root: Path) -> dict[str, Any]:
    """Run a producer of ``model`` and a consumer; then a cache hit (new engine, persistent
    store) with the consumer re-run. Returns what was produced and what was served."""
    PRODUCED.clear()
    SEEN.clear()

    class Up(AnalysisNode):
        type_id, version, produces = "r5o2.up", "1", model
        runtime_state = frozenset({"PRODUCED"})

        def run(self, ctx):
            m = make()
            PRODUCED.append(m)
            return m

    class C(AnalysisNode):
        type_id, version, produces, needs = "r5o2.c", "1", V.Val, ("up",)
        runtime_state = frozenset({"SEEN"})

        def run(self, ctx):
            SEEN.append(ctx.input("up"))
            return V.Val(value=0.0)

    def g(k: int) -> AnalysisGraph:
        return AnalysisGraph(
            [NodeSpec("up", Up), NodeSpec("c", C, inputs={"up": "up"}, settings={"k": k})]
        )

    st = ResultStore(root / "results")
    r1 = Engine(g(0), st, model_loader=None).run({})
    if r1.outcomes["up"] != "executed":
        err = r1.records["up"].error
        return {"boundary_error": err.type if err else r1.outcomes["up"]}
    e2 = Engine(g(1), st, model_loader=None)
    r2 = e2.run({})
    assert r2.outcomes["up"] == "cached", r2.outcomes
    rec = e2.result({}, "up")
    assert rec is not None
    return {
        "produced": PRODUCED[0],
        "fresh consumer": SEEN[0],
        "cache-hit consumer": SEEN[1],
        "result()": engine_mod.restore_outputs(model, rec.outputs),
    }


def _verdict(got: dict[str, Any]) -> str | dict[str, list[str]]:
    if "boundary_error" in got:
        return "boundary error " + got["boundary_error"]
    diffs = {k: strict_diff(got["produced"], v) for k, v in got.items() if k != "produced"}
    return {k: v for k, v in diffs.items() if v} or "identical"


@pytest.mark.parametrize("name", list(VARIANTS))
def test_o2_rebuild_is_identical_or_fails_at_the_boundary(name, tmp_path):
    v = _verdict(_served(*VARIANTS[name], tmp_path))
    assert v == "identical" or (isinstance(v, str) and v.startswith("boundary error")), v


def test_o2_outcomes_table(tmp_path):
    """The exact outcome per variant (recorded in the report)."""
    got = {}
    for i, (name, (model, make)) in enumerate(VARIANTS.items()):
        got[name] = _verdict(_served(model, make, tmp_path / str(i)))
    print(json.dumps(got, indent=1))
    assert got == {
        "nested/list/optional": "identical",
        "discriminated union": "identical",
        "callable discriminator": "identical",
        "smart union of same-shape models": "boundary error OutputRoundTripError",
        "aliases": "identical",
        "serialize_by_alias": "identical",
        "validate_assignment": "identical",
        "extra=forbid + computed_field": "boundary error ValidationError",
        "extra=allow": "identical",
        "computed_field": "identical",
        "private lock": "boundary error OutputRoundTripError",
        "non-invertible field_serializer": "boundary error OutputRoundTripError",
        "model_serializer adding a key": "identical",
        "model_serializer scaling": "boundary error OutputRoundTripError",
        "Field(exclude=True)": "boundary error OutputRoundTripError",
        "str/Path/bytes/naive datetime/float extremes": "identical",
        "generic": "identical",
    }


@pytest.mark.parametrize("name", list(WRONG))
def test_o2_served_value_differs_from_the_produced_one_evidence(name, tmp_path):
    """Evidence for R5-3: no error, yet a consumer sees a different value (pinned exactly)."""
    v = _verdict(_served(*WRONG[name], tmp_path))
    assert v != "identical" and isinstance(v, dict)
    if name == "dict key order":
        # the fresh consumer sees the produced order; only the persistent cache hit differs
        assert set(v) == {"cache-hit consumer", "result()"}
        got = _served(*WRONG[name], tmp_path / "again")
        # a plain left-to-right accumulation (``sum()`` of floats is compensated since 3.12)
        produced = hit = 0.0
        for x in got["produced"].w.values():
            produced += x
        for x in got["cache-hit consumer"].w.values():
            hit += x
        assert produced == 1.0 and hit != 1.0
    else:
        assert set(v) == {"fresh consumer", "cache-hit consumer", "result()"}
    if name == "fixed-offset datetime (tzname)":
        got = _served(*WRONG[name], tmp_path / "tz")
        assert (got["produced"].t.tzname(), got["fresh consumer"].t.tzname()) == (
            "UTC+05:30",
            "+05:30",
        )


@pytest.mark.parametrize("name", list(WRONG))
@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="R5-3: restore_outputs serves a value that differs from the produced instance "
    "without OutputRoundTripError (dict key order after a persistent-store hit; ZoneInfo "
    "replaced by a fixed offset; -0.0 served as 0.0; a fixed offset's tzname changed)",
)
def test_o2_wrong_value_is_never_served(name, tmp_path):
    v = _verdict(_served(*WRONG[name], tmp_path))
    assert v == "identical" or (isinstance(v, str) and v.startswith("boundary error")), v


def test_o2_bytes_that_are_not_utf8_fail_at_the_boundary(tmp_path):
    class B(BaseModel):
        b: bytes

    v = _verdict(_served(B, lambda: B(b=b"\xff\xfe"), tmp_path))
    assert isinstance(v, str) and v.startswith("boundary error"), v


# =========================================================================================
# R5-6: ordinary produces models that make a node uncacheable
# =========================================================================================
UNCACHEABLE_MODELS: dict[str, type[BaseModel]] = {
    "frozen=True": Frozen,
    "PrivateAttr(default_factory=...) (derived state in model_post_init)": PrivDerived,
}


def _uncacheable_reason(model: type[BaseModel]) -> str | None:
    class Up(AnalysisNode):
        type_id, version, produces = "r5o6.up", "1", model

        def run(self, ctx):
            return {}

    return engine_mod.implementation_identity(Up).get("uncacheable")


def test_r5_6_uncacheable_reasons_evidence():
    assert {k: _uncacheable_reason(m) for k, m in UNCACHEABLE_MODELS.items()} == {
        "frozen=True": "cannot canonicalise a operator.itemgetter",
        "PrivateAttr(default_factory=...) (derived state in model_post_init)": (
            "cannot canonicalise a pydantic_core._pydantic_core.PydanticUndefinedType"
        ),
    }


@pytest.mark.parametrize("name", list(UNCACHEABLE_MODELS))
@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="R5-6: frozen models and PrivateAttr default factories cannot be canonicalised, "
    "so every node producing (or reaching) them is uncacheable and always re-runs",
)
def test_r5_6_ordinary_produces_models_are_cacheable(name):
    assert _uncacheable_reason(UNCACHEABLE_MODELS[name]) is None


# =========================================================================================
# O3: tampered results
# =========================================================================================
def _x_engine(st: ResultStore) -> Engine:
    return Engine(AnalysisGraph([NodeSpec("r", N.ReadsX)]), st, model_loader=None)


def _record_path(root: Path, key: str) -> Path:
    return root / key[:2] / f"{key}.json"


def test_o3_edit_without_rehash_is_detected(tmp_path):
    st = ResultStore(tmp_path / "results")
    eng = _x_engine(st)
    key = eng.run({"value": 1.0}).records["r"].key
    p = _record_path(tmp_path / "results", key)
    p.write_text(p.read_text().replace('"value":1.0', '"value":5.0'))
    with pytest.raises(CorruptResultError):
        eng.run({"value": 1.0})


def test_o3_rehashed_schema_valid_value_is_served_documented_limit(tmp_path):
    st = ResultStore(tmp_path / "results")
    eng = _x_engine(st)
    key = eng.run({"value": 1.0}).records["r"].key
    p = _record_path(tmp_path / "results", key)
    env = json.loads(p.read_text())
    env["record"]["outputs"]["value"] = 5.0
    env["content_sha256"] = sha256_hex(env["record"])  # computing a hash: out of scope
    p.write_text(canonical_json(env))
    r = eng.run({"value": 1.0})
    assert (r.outcomes["r"], r.records["r"].outputs["value"]) == ("cached", 5.0)


def _swap_record(tmp_path: Path) -> tuple[str, float]:
    """Copy the record stored for model A over the record of model B and edit only the
    envelope's ``key`` text (no hash is computed: the copied record keeps its own key and
    content hash). Returns B's outcome and value."""
    root = tmp_path / "results"
    st = ResultStore(root)
    eng = _x_engine(st)
    ka = eng.run({"value": 1.0}).records["r"].key
    kb = eng.run({"value": 2.0}).records["r"].key
    pa, pb = _record_path(root, ka), _record_path(root, kb)
    pb.write_text(pa.read_text().replace(f'"key":"{ka}"', f'"key":"{kb}"', 1))
    r = _x_engine(ResultStore(root)).run({"value": 2.0})
    return r.outcomes["r"], r.records["r"].outputs["value"]


def test_o3_record_moved_to_another_key_evidence(tmp_path):
    """Evidence for R5-4 (pinned): model B is served model A's result. Only the envelope's
    ``key`` field was edited; ``content_sha256`` covers the record, not that field, and the
    engine never compares ``record.key`` (or ``record.inputs``) with the key it asked for."""
    assert _swap_record(tmp_path) == ("cached", 1.0)


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="R5-4: a record copied to another key with only the envelope 'key' text edited "
    "(no hash computed) is served for that key: the result of different inputs",
)
def test_o3_record_moved_to_another_key_is_rejected(tmp_path):
    try:
        got = _swap_record(tmp_path)
    except CorruptResultError:
        return
    raise AssertionError(f"model B was served {got}")


# =========================================================================================
# V: key schema /4 -> /5
# =========================================================================================
def test_v_schema_4_records_are_not_reused(tmp_path, monkeypatch):
    st = ResultStore(tmp_path / "results")
    g = AnalysisGraph([NodeSpec("r", N.ReadsX)])
    monkeypatch.setattr(engine_mod, "KEY_SCHEMA", "aeroforge.graph.key/4")
    r4 = Engine(g, st, model_loader=None).run({"value": 1.0})
    k4 = r4.records["r"].key
    monkeypatch.undo()
    assert engine_mod.KEY_SCHEMA == "aeroforge.graph.key/5"
    eng = Engine(g, st, model_loader=None)
    state = eng.status({"value": 1.0})["r"]
    assert state.state == "stale" and state.key != k4
    assert "other" in [x.kind for x in state.reasons] or state.reasons
    r5 = eng.run({"value": 1.0})
    assert r5.outcomes["r"] == "executed" and r5.records["r"].key != k4
    assert eng.result({"value": 1.0}, "r").key != k4


__all__ = ["math", "shutil"]
