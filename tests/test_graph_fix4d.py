"""Finding O-R4-d: a node's output validators run exactly once, on every path.

A ``produces`` validator that transforms values (here feet to metres, 0.3048 m/ft exact) used
to be applied again when the engine re-validated a returned instance, again when it built
the instance handed to consumers, and again on every cache hit (10 ft -> 3.048 -> 0.929 m).
The engine now validates once where the output is produced and rebuilds every later instance
from the stored JSON without re-running user validators (``restore_outputs``).

Tolerance: none. Every value is compared exactly (``==`` on floats) with ``10.0 * 0.3048``,
the product computed once in Python; call counts are exact.
"""

from __future__ import annotations

import enum
import json
import subprocess
import sys
from pathlib import Path
from typing import Annotated, Any

import _fix4d_nodes as F
import pytest
from pydantic import (
    BaseModel,
    ConfigDict,
    PlainValidator,
    PrivateAttr,
    field_validator,
    model_validator,
)

from aeroforge.graph import (
    KEY_SCHEMA,
    AnalysisGraph,
    AnalysisNode,
    Engine,
    MemoryStore,
    NodeSpec,
    OutputRoundTripError,
    restore_outputs,
)
from aeroforge.graph import engine as engine_mod
from aeroforge.model.canonical import canonical_json, sha256_hex
from aeroforge.model.quantity import Q
from aeroforge.project import CorruptResultError, ResultStore

HERE = Path(__file__).parent
EXPECTED = 10.0 * F.M_PER_FT  # 10 ft in metres, converted once


SEEN: list[float] = []  # calls of the validators of the models defined below (not nodes)


@pytest.fixture(autouse=True)
def _count_file(tmp_path, monkeypatch):
    """Every ``Feet.ft_to_m`` call, in any process, appends a line to this file."""
    path = tmp_path / "ft_to_m_calls.txt"
    monkeypatch.setenv("AEROFORGE_FIX4D_COUNT", str(path))
    SEEN.clear()
    return path


def _reset_calls(path: Path) -> None:
    path.unlink(missing_ok=True)


def _graph(producer: type[AnalysisNode], k: int = 1) -> AnalysisGraph:
    return AnalysisGraph(
        [
            NodeSpec("up", producer),
            NodeSpec("c", F.Consumer, inputs={"src": "up"}, settings={"k": k}),
        ]
    )


def _engine(producer: type[AnalysisNode], store: Any, k: int = 1) -> Engine:
    return Engine(_graph(producer, k), store, model_loader=None)


# --- fresh run --------------------------------------------------------------------------
@pytest.mark.parametrize("producer", [F.ReturnsInstance, F.ReturnsMapping])
def test_fresh_run_applies_the_validator_once(producer):
    rep = _engine(producer, MemoryStore()).run({})
    assert rep.executed == ["up", "c"]
    assert F.calls() == ["10.0"]  # once: at construction (instance) or by the engine (mapping)
    assert rep.records["up"].outputs == {"value": EXPECTED}
    assert rep.records["c"].outputs == {"value": EXPECTED}  # the consumer saw 3.048, not 0.929


def test_process_executor_applies_the_validator_once():
    rep = _engine(F.ReturnsInstanceProcess, MemoryStore()).run({})
    assert rep.executed == ["up", "c"]
    # once, in the child: the parent rebuilt the instance without running the validator
    assert F.calls() == ["10.0"]
    assert rep.records["up"].outputs == {"value": EXPECTED}
    assert rep.records["c"].outputs == {"value": EXPECTED}


# --- cache hit --------------------------------------------------------------------------
@pytest.mark.parametrize("producer", [F.ReturnsInstance, F.ReturnsMapping])
def test_cache_hit_does_not_apply_the_validator_again(producer, tmp_path, _count_file):
    store = ResultStore(tmp_path / "results")
    _engine(producer, store).run({})
    assert F.calls() == ["10.0"]
    _reset_calls(_count_file)
    rep = _engine(producer, store, k=2).run({})  # upstream cached, consumer re-runs
    assert rep.outcomes == {"up": "cached", "c": "executed"}
    assert F.calls() == []
    assert rep.records["up"].outputs == {"value": EXPECTED}
    assert rep.records["c"].outputs == {"value": EXPECTED}
    assert _engine(producer, store, k=2).result({}, "up").outputs == {"value": EXPECTED}
    assert F.calls() == []


# --- restart (persistent store, new processes) ---------------------------------------------
RESTART = """
import sys
sys.path.insert(0, sys.argv[1])
import _fix4d_nodes as F
from aeroforge.graph import AnalysisGraph, Engine, NodeSpec
from aeroforge.project import ResultStore
g = AnalysisGraph([NodeSpec("up", F.ReturnsInstance),
                   NodeSpec("c", F.Consumer, inputs={"src": "up"}, settings={"k": int(sys.argv[3])})])
r = Engine(g, ResultStore(sys.argv[2]), model_loader=None).run({})
print(r.outcomes["up"], r.outcomes["c"], repr(r.records["c"].outputs["value"]), len(F.calls()))
"""


def test_restart_applies_the_validator_once(tmp_path):
    # the printed count is cumulative over all processes (one shared count file)
    def run(k: int) -> str:
        return subprocess.run(
            [sys.executable, "-c", RESTART, str(HERE), str(tmp_path / "results"), str(k)],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()

    assert run(1) == f"executed executed {EXPECTED!r} 1"
    assert run(2) == f"cached executed {EXPECTED!r} 1"  # restart: no further call
    assert run(2) == f"cached cached {EXPECTED!r} 1"


# --- notebook (classes in __main__, redefined) ----------------------------------------------
NOTEBOOK = """
from typing import Annotated
from pydantic import BaseModel, field_validator
from aeroforge.graph import AnalysisGraph, AnalysisNode, Engine, NodeSpec, MemoryStore
from aeroforge.model.quantity import Q
import sys
st = MemoryStore()
def calls():
    with open(sys.argv[1]) as f:
        return f.read().splitlines()
class Feet(BaseModel):
    value: Annotated[float, Q("m")]
    @field_validator("value")
    @classmethod
    def ft_to_m(cls, v):
        with open(sys.argv[1], "a") as f:  # count calls (a global list would enter the key)
            f.write(repr(v) + "\\n")
        return v * 0.3048
class Up(AnalysisNode):
    type_id = "fix4d.nb_up"; version = "1"; produces = Feet
    def run(self, ctx):
        return Feet(value=10.0)
class Seen(BaseModel):
    value: Annotated[float, Q("m")]
class C(AnalysisNode):
    type_id = "fix4d.nb_c"; version = "1"; needs = ("src",); produces = Seen
    def run(self, ctx):
        return Seen(value=ctx.input("src").value)
def show(k):
    g = AnalysisGraph([NodeSpec("up", Up), NodeSpec("c", C, inputs={"src": "up"}, settings={"k": k})])
    r = Engine(g, st, model_loader=None).run({})
    print(r.outcomes["up"], r.outcomes["c"], repr(r.records["c"].outputs["value"]), len(calls()))
show(1)
show(2)
"""


def test_notebook_applies_the_validator_once(tmp_path):
    count = tmp_path / "nb_calls.txt"
    count.touch()
    out = subprocess.run(
        [sys.executable, "-c", NOTEBOOK, str(count)], capture_output=True, text=True, check=True
    ).stdout.splitlines()
    assert out == [f"executed executed {EXPECTED!r} 1", f"cached executed {EXPECTED!r} 1"]


# --- tampered results ----------------------------------------------------------------------
def _rewrite(store_root: Path, key: str, mutate) -> None:
    """Edit a stored record and recompute its envelope hash (a deliberate edit, not the
    corruption the content hash already catches)."""
    path = store_root / key[:2] / f"{key}.json"
    env = json.loads(path.read_bytes())
    rec = env["record"]
    mutate(rec)
    env = {"key": key, "content_sha256": sha256_hex(rec), "record": rec}
    path.chmod(0o644)
    path.unlink()
    path.write_bytes(canonical_json(env).encode("utf-8"))


@pytest.mark.parametrize(
    "bad",
    [
        {"value": "80 ft"},  # a raw input form: only validated JSON is stored
        {"value": -1.0},  # violates ge=0
        {"value": 3.048, "extra": 1},  # unknown field
        {},  # missing field
        {"value": None},
    ],
    ids=["raw-string", "constraint", "extra", "missing", "null"],
)
def test_tampered_outputs_are_rejected(tmp_path, bad):
    root = tmp_path / "results"
    rep = _engine(F.ReturnsInstance, ResultStore(root)).run({})
    _rewrite(root, rep.records["up"].key, lambda rec: rec.__setitem__("outputs", bad))
    with pytest.raises(CorruptResultError, match="fail validation as Feet"):
        _engine(F.ReturnsInstance, ResultStore(root), k=2).run({})
    with pytest.raises(CorruptResultError, match="fail validation as Feet"):
        _engine(F.ReturnsInstance, ResultStore(root)).result({}, "up")


def test_tampered_but_valid_outputs_are_validated_without_the_user_validator(tmp_path, _count_file):
    # Documented threat-model limit (docs/modules/graph.md): the store is not authenticated. A value that passes
    # the schema's types and constraints is served as stored; the user validator is not run
    # on it (it ran once, when the value was produced).
    root = tmp_path / "results"
    rep = _engine(F.ReturnsInstance, ResultStore(root)).run({})
    _rewrite(root, rep.records["up"].key, lambda rec: rec.__setitem__("outputs", {"value": 5.0}))
    _reset_calls(_count_file)
    rep2 = _engine(F.ReturnsInstance, ResultStore(root), k=2).run({})
    assert rep2.outcomes == {"up": "cached", "c": "executed"}
    assert rep2.records["c"].outputs == {"value": 5.0}
    assert F.calls() == []


def test_unedited_corruption_is_still_caught_by_the_content_hash(tmp_path):
    root = tmp_path / "results"
    rep = _engine(F.ReturnsInstance, ResultStore(root)).run({})
    key = rep.records["up"].key
    path = root / key[:2] / f"{key}.json"
    data = path.read_bytes()
    path.chmod(0o644)
    path.unlink()
    path.write_bytes(data.replace(repr(EXPECTED).encode(), b"9.0"))
    with pytest.raises(CorruptResultError, match="integrity"):
        _engine(F.ReturnsInstance, ResultStore(root)).run({})


# --- what cannot be stored exactly fails loudly, never with wrong values --------------------
class _PlainTwice(BaseModel):
    value: Annotated[float, Q("m"), PlainValidator(lambda v: float(v) * 2.0)]


class _PrivateFromValidator(BaseModel):
    value: Annotated[float, Q("m")]
    _area: float = PrivateAttr(default=0.0)

    @model_validator(mode="after")
    def _derive(self):
        self._area = self.value * 2.0
        return self


class _UseEnumValues(BaseModel):
    model_config = ConfigDict(use_enum_values=True)
    kind: enum.Enum("Kind", {"a": "a", "b": "b"})  # type: ignore[valid-type]


def _producing(model: type[BaseModel], value: Any) -> type[AnalysisNode]:
    class P(AnalysisNode):
        type_id = f"fix4d.producing.{model.__name__.strip('_').lower()}"
        version = "1"
        produces = model

        def run(self, ctx):
            return value() if callable(value) else value

    return P


@pytest.mark.parametrize(
    ("model", "value", "match"),
    [
        (_PlainTwice, {"value": 1.0}, "do not reproduce themselves"),
        (_PrivateFromValidator, {"value": 1.0}, "private attributes"),
        (F.Feet, lambda: F.Feet.model_construct(value="80 ft"), "validation error"),
    ],
    ids=["plain-validator", "private-state", "model-construct-garbage"],
)
@pytest.mark.filterwarnings("ignore:Pydantic serializer warnings:UserWarning")
def test_outputs_that_cannot_be_rebuilt_exactly_fail_the_node(model, value, match):
    rep = Engine(AnalysisGraph([NodeSpec("n", _producing(model, value))]), model_loader=None).run(
        {}
    )
    assert rep.outcomes["n"] == "failed"
    assert match in rep.records["n"].error.message
    assert rep.records["n"].outputs is None


def test_config_and_library_conversions_survive_the_rebuild():
    rep = Engine(
        AnalysisGraph([NodeSpec("n", _producing(_UseEnumValues, {"kind": "b"}))]),
        model_loader=None,
    ).run({})
    assert rep.ok and rep.records["n"].outputs == {"kind": "b"}
    inst = restore_outputs(_UseEnumValues, {"kind": "b"})
    assert type(inst.kind) is str and inst.kind == "b"  # use_enum_values kept: still a str


# --- the mechanism ---------------------------------------------------------------------------
class _Inner(BaseModel):
    model_config = ConfigDict(extra="forbid")
    z: Annotated[float, Q("m")]

    @field_validator("z")
    @classmethod
    def _double(cls, v):
        SEEN.append(v)
        return v * 2.0


class _Outer(BaseModel):
    inner: _Inner
    items: list[_Inner]
    path: Path
    pair: tuple[int, int]

    @model_validator(mode="after")
    def _count(self):
        SEEN.append(-1.0)
        return self


def test_restore_runs_no_user_validator_and_keeps_types():
    o = _Outer(inner=_Inner(z=1.0), items=[_Inner(z=2.0)], path=Path("a/b"), pair=(1, 2))
    assert SEEN == [1.0, 2.0, -1.0]
    SEEN.clear()
    data = o.model_dump(mode="json")
    r = restore_outputs(_Outer, data)
    assert SEEN == []
    assert r == o
    assert type(r.inner) is _Inner and type(r.items[0]) is _Inner
    assert isinstance(r.path, Path) and r.pair == (1, 2) and type(r.pair) is tuple
    with pytest.raises(ValueError):  # nested model's own extra="forbid" is kept
        restore_outputs(_Outer, {**data, "inner": {"z": 2.0, "q": 0}})


def test_validator_counter_counts_exactly_one_call_per_production():
    # the counting validator itself: one Feet(...) is one call
    F.Feet(value=1.0)
    assert F.calls() == ["1.0"]


@pytest.mark.parametrize(
    "old_schema",
    [
        "aeroforge.graph.key/5",
        "aeroforge.graph.key/6",
        "aeroforge.graph.key/7",
        "aeroforge.graph.key/8",
        "aeroforge.graph.key/9",
        "aeroforge.graph.key/10",
        "aeroforge.graph.key/12",
    ],
)
def test_key_schema_is_v11_and_older_records_are_never_served(tmp_path, monkeypatch, old_schema):
    assert KEY_SCHEMA == "aeroforge.graph.key/13"
    store = MemoryStore()
    eng = _engine(F.ReturnsInstance, store)
    ni = eng.compute_inputs({})[0]["up"]
    assert ni.doc["schema"] == KEY_SCHEMA
    # a /4 to /10 key document differs from the /11 one, so it hashes to a different key
    olds = ("aeroforge.graph.key/4", "aeroforge.graph.key/5", "aeroforge.graph.key/6")
    newer = ("aeroforge.graph.key/7", "aeroforge.graph.key/8", "aeroforge.graph.key/9")
    for old in (*olds, *newer, "aeroforge.graph.key/10", "aeroforge.graph.key/12"):
        assert sha256_hex({**ni.doc, "schema": old}) != ni.key
    # persistent store: records written by a /5 engine (fix round 4), a /6 engine (fix round
    # 5), a /7 engine (fix round 6), a /8 engine (fix round 7), a /9 engine (fix round 8) or
    # a /10 engine (fix round 9) are never served to the /11 engine, which executes the
    # nodes again; status() explains them as stale
    st = ResultStore(tmp_path / "results")
    monkeypatch.setattr(engine_mod, "KEY_SCHEMA", old_schema)
    r_old = _engine(F.ReturnsInstance, st).run({})
    assert r_old.executed == ["up", "c"]
    old_keys = {n: r_old.records[n].key for n in ("up", "c")}
    assert all(r_old.records[n].inputs["schema"] == old_schema for n in old_keys)
    monkeypatch.setattr(engine_mod, "KEY_SCHEMA", KEY_SCHEMA)  # (undo() would drop fixtures)
    eng7 = _engine(F.ReturnsInstance, st)
    states = eng7.status({})
    assert {n: s.state for n, s in states.items()} == {"up": "stale", "c": "stale"}
    assert all(states[n].key != old_keys[n] for n in old_keys)
    r7 = eng7.run({})
    assert r7.executed == ["up", "c"] and r7.cached == []
    assert all(r7.records[n].key != old_keys[n] for n in old_keys)
    assert all(eng7.result({}, n).inputs["schema"] == KEY_SCHEMA for n in old_keys)


def test_restore_rejects_a_model_whose_plain_validator_is_not_idempotent():
    # a plain validator cannot be removed (it is the whole validation of its field): it runs
    # again on restore, and a changed value is rejected instead of being served
    with pytest.raises(OutputRoundTripError, match=r"differs at \['/value'\]"):
        restore_outputs(_PlainTwice, {"value": 1.0})


# --- the input model (same round-trip, engine side) ------------------------------------------
class _FeetInput(BaseModel):
    x: float

    @field_validator("x")
    @classmethod
    def _ft_to_m(cls, v):
        SEEN.append(v)
        return v * F.M_PER_FT


class _ReadX(AnalysisNode):
    type_id = "fix4d.read_x"
    version = "1"
    reads = ("/x",)
    produces = F.Seen

    def run(self, ctx):
        return F.Seen(value=ctx.read("/x"))


def test_input_model_instance_is_not_validated_again():
    # model_loader=None: the instance (validated when built) reaches nodes as it is; before
    # the fix it was re-validated and the node read 0.9290304 instead of 3.048
    m = _FeetInput(x=10.0)
    assert SEEN == [10.0]
    rep = Engine(AnalysisGraph([NodeSpec("n", _ReadX)]), model_loader=None).run(m)
    assert rep.records["n"].outputs == {"value": EXPECTED}
    assert SEEN == [10.0]


def test_unvalidated_input_model_with_raw_values_is_rejected_without_a_loader():
    bad = _FeetInput.model_construct(x="10 ft")
    with pytest.raises(ValueError):
        Engine(AnalysisGraph([NodeSpec("n", _ReadX)]), model_loader=None).run(bad)


def test_aircraft_validation_is_idempotent_on_its_canonical_dump():
    # the default loader re-validates an Aircraft instance's dump; that is only sound
    # because Aircraft's validators leave canonical SI unchanged (a fixed point)
    from aeroforge.model import Aircraft
    from aeroforge.testing import example_aircraft_dict

    d = Aircraft.model_validate(example_aircraft_dict()).model_dump(mode="json")
    assert Aircraft.model_validate(d).model_dump(mode="json") == d


def test_restore_handles_the_aircraft_schema():
    # a real, large schema: definitions, unions, a field named "type", many validators
    from aeroforge.model import Aircraft
    from aeroforge.testing import example_aircraft_dict

    a = Aircraft.model_validate(example_aircraft_dict())
    r = restore_outputs(Aircraft, a.model_dump(mode="json"))
    assert r == a
