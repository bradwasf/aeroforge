"""Fix round 5 (round-5 re-check findings R5-1 to R5-6, key schema ``/6``).

All checks are exact: outcomes, key equality, exception types, key orders and float bit
patterns (``float.hex``). No numerical tolerance applies anywhere in this file.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import json
import math
import os
import struct
import subprocess
import sys
import types
import warnings
from pathlib import Path
from typing import Annotated, Any
from zoneinfo import ZoneInfo

import _fix5_nodes as F
import _verify_graph_nodes as V
import numpy as np
import pytest
from pydantic import BaseModel, ConfigDict, PrivateAttr

from aeroforge.graph import (
    AnalysisGraph,
    AnalysisNode,
    Engine,
    MemoryStore,
    NodeSpec,
    restore_outputs,
)
from aeroforge.graph import node as node_mod
from aeroforge.graph.node import CacheWarning, implementation_identity
from aeroforge.model.quantity import Q
from aeroforge.project import CorruptResultError, ResultStore

HERE = Path(__file__).parent
U = Annotated[float, Q("1")]


def _key(node: type[AnalysisNode]) -> str:
    eng = Engine(AnalysisGraph([NodeSpec("n", node)]), model_loader=None)
    return eng.compute_inputs({})[0]["n"].key


def _holding(value: Any) -> type[AnalysisNode]:
    class N(AnalysisNode):
        type_id, version, produces = "fix5.hold", "1", V.Val
        c = value

        def run(self, ctx):
            return V.Val(value=1.0)

    return N


# =========================================================================================
# R5-3a: dict outputs keep their produced order through storage and restore
# =========================================================================================
def _dict_graph(k: int) -> AnalysisGraph:
    return AnalysisGraph(
        [
            NodeSpec("up", F.DictUp),
            NodeSpec("c", F.DictDown, inputs={"up": "up"}, settings={"k": k}),
        ]
    )


def test_dict_outputs_are_bit_identical_fresh_cached_and_from_result(tmp_path):
    """Produced order z, y, a (left-to-right sum 1.0) must reach every consumer: the fresh
    run, a persistent-store cache hit in a new engine, and ``result()``. Nested dicts, dicts
    inside a nested model and in a list, ``extra`` fields and ``-0.0`` included."""
    F.SEEN.clear()
    want = F.fingerprint(F.produced())
    assert want["sums"]["flat"] == (1.0).hex()  # the order matters for this data
    st = ResultStore(tmp_path / "results")
    r1 = Engine(_dict_graph(0), st, model_loader=None).run({})
    assert (r1.outcomes["up"], r1.outcomes["c"]) == ("executed", "executed")
    eng2 = Engine(_dict_graph(1), st, model_loader=None)
    r2 = eng2.run({})
    assert (r2.outcomes["up"], r2.outcomes["c"]) == ("cached", "executed")
    rec = eng2.result({}, "up")
    assert rec is not None
    from_result = F.fingerprint(restore_outputs(F.DictOut, rec.outputs))
    assert F.SEEN == [want, want]
    assert from_result == want
    # the stored file itself holds the produced order (no sorting of stored values)
    raw = json.loads((tmp_path / "results" / rec.key[:2] / f"{rec.key}.json").read_text())
    assert list(raw["record"]["outputs"]["flat"]) == ["z", "y", "a"]
    assert list(raw["record"]["outputs"]) == list(F.produced().model_dump(mode="json"))


RESTART = r"""
import json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import _fix5_nodes as F
from aeroforge.graph import AnalysisGraph, Engine, NodeSpec
from aeroforge.project import ResultStore
g = AnalysisGraph([NodeSpec("up", F.DictUp),
                   NodeSpec("c", F.DictDown, inputs={"up": "up"}, settings={"k": int(sys.argv[3])})])
r = Engine(g, ResultStore(Path(sys.argv[2])), model_loader=None).run({})
print(json.dumps([r.outcomes["up"], r.outcomes["c"], F.SEEN[0]]))
"""


def test_dict_outputs_are_bit_identical_after_a_restart(tmp_path):
    def run(k: int) -> list[Any]:
        env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
        out = subprocess.run(
            [sys.executable, "-c", RESTART, str(HERE), str(tmp_path / "results"), str(k)],
            capture_output=True,
            text=True,
            env=env,
            check=True,
        )
        return json.loads(out.stdout.strip().splitlines()[-1])

    want = F.fingerprint(F.produced())
    assert run(0) == ["executed", "executed", want]
    assert run(1) == ["cached", "executed", want]


def test_reordered_or_sign_flipped_stored_values_are_detected(tmp_path):
    """Key order and the sign of zero are covered by the content hash: editing either in the
    file (no hash computed) raises ``CorruptResultError``."""
    st = ResultStore(tmp_path / "results")
    eng = Engine(_dict_graph(0), st, model_loader=None)
    key = eng.run({}).records["up"].key
    path = tmp_path / "results" / key[:2] / f"{key}.json"
    text = path.read_text()
    edits = {
        "reorder": text.replace(
            '"flat":{"z":1e+16,"y":-1e+16,"a":1.0}', '"flat":{"a":1.0,"y":-1e+16,"z":1e+16}'
        ),
        "sign of zero": text.replace('"neg_zero":-0.0', '"neg_zero":0.0'),
    }
    for name, edited in edits.items():
        assert edited != text, name
        path.write_text(edited)
        with pytest.raises(CorruptResultError):
            Engine(_dict_graph(0), ResultStore(tmp_path / "results"), model_loader=None).run({})
    path.write_text(text)
    assert Engine(_dict_graph(0), st, model_loader=None).run({}).outcomes["up"] == "cached"


def test_restore_keeps_the_stored_key_order():
    data = F.produced().model_dump(mode="json")
    restore_outputs(F.DictOut, data)  # control: the produced order restores
    swapped = {**data, "flat": dict(reversed(list(data["flat"].items())))}
    inst = restore_outputs(F.DictOut, swapped)  # restored in the given order, exactly
    assert list(inst.flat) == ["a", "y", "z"]


# =========================================================================================
# R5-3b: -0.0 and time zones
# =========================================================================================
class _Z(BaseModel):
    x: U


class _T(BaseModel):
    t: dt.datetime


def _served(model: type[BaseModel], make: Any, root: Path) -> tuple[str, Any]:
    class Up(AnalysisNode):
        type_id, version, produces = "fix5.served", "1", model

        def run(self, ctx):
            return make()

    st = ResultStore(root / "results")
    r1 = Engine(AnalysisGraph([NodeSpec("up", Up)]), st, model_loader=None).run({})
    if r1.outcomes["up"] != "executed":
        err = r1.records["up"].error
        return "boundary error", err.type if err else None
    eng = Engine(AnalysisGraph([NodeSpec("up", Up)]), st, model_loader=None)
    assert eng.run({}).outcomes["up"] == "cached"
    rec = eng.result({}, "up")
    assert rec is not None
    return "served", restore_outputs(model, rec.outputs)


def test_negative_zero_is_restored_exactly(tmp_path):
    kind, got = _served(_Z, lambda: _Z(x=-0.0), tmp_path)
    assert kind == "served" and got.x.hex() == (-0.0).hex()


@pytest.mark.parametrize(
    "tz",
    [ZoneInfo("Europe/Paris"), dt.UTC, dt.timezone(dt.timedelta(hours=5, minutes=30))],
    ids=["ZoneInfo", "timezone.utc", "fixed offset"],
)
def test_time_zones_json_cannot_restore_fail_at_the_boundary(tz, tmp_path):
    """JSON restores a pydantic ``TzInfo``; a ``ZoneInfo`` or ``datetime.timezone`` would be
    served changed (other dates' offsets, ``tzname()``), so the node fails loudly instead."""
    got = _served(_T, lambda: _T(t=dt.datetime(2026, 1, 15, 12, tzinfo=tz)), tmp_path)
    assert got == ("boundary error", "OutputRoundTripError")


@pytest.mark.parametrize("iso", ["2026-01-15T12:00:00+05:30", "2026-01-15T12:00:00Z", None])
def test_datetimes_json_can_restore_are_served_identically(iso, tmp_path):
    def make() -> _T:
        return _T.model_validate({"t": iso}) if iso else _T(t=dt.datetime(2026, 1, 15, 12))

    kind, got = _served(_T, make, tmp_path)
    want = make().t
    assert kind == "served"
    assert (repr(got.t), type(got.t.tzinfo), got.t.tzname()) == (
        repr(want),
        type(want.tzinfo),
        want.tzname(),
    )


# =========================================================================================
# R5-4: a record is bound to the key it was stored under
# =========================================================================================
class _ReadX(AnalysisNode):
    type_id, version, produces, reads = "fix5.read_x", "1", V.Val, ("/x",)

    def run(self, ctx):
        return V.Val(value=ctx.read("/x"))


def test_memory_store_record_under_another_key_is_rejected():
    st = MemoryStore()
    g = AnalysisGraph([NodeSpec("r", _ReadX)])
    eng = Engine(g, st, model_loader=None)
    ka = eng.run({"x": 1.0}).records["r"].key
    kb = eng.compute_inputs({"x": 2.0})[0]["r"].key
    st.put(kb, st.get(ka))  # A's record stored under B's key
    with pytest.raises(CorruptResultError):
        eng.run({"x": 2.0})
    with pytest.raises(CorruptResultError):
        eng.result({"x": 2.0}, "r")
    with pytest.raises(CorruptResultError):
        eng.status({"x": 2.0})


def test_result_store_checks_the_record_key(tmp_path):
    st = ResultStore(tmp_path / "results")
    a, b = "a" * 64, "b" * 64
    st.put(a, {"key": a, "x": 1.0})
    src = tmp_path / "results" / "aa" / f"{a}.json"
    dst = tmp_path / "results" / "bb" / f"{b}.json"
    dst.parent.mkdir(parents=True)
    dst.write_text(src.read_text().replace(f'"key":"{a}"', f'"key":"{b}"', 1))
    with pytest.raises(CorruptResultError):
        st.get(b)
    assert st.get(a) == {"key": a, "x": 1.0}


# =========================================================================================
# R5-5: exact tags
# =========================================================================================
def _nan(bits: int) -> float:
    return struct.unpack("<d", struct.pack("<Q", bits))[0]


class _FSub(float):
    pass


def test_exact_tags_for_sets_mappings_and_nan_sign():
    pairs = {
        "set vs frozenset": ({1, 2}, frozenset({1, 2})),
        "dict vs mappingproxy": ({"a": 1}, types.MappingProxyType({"a": 1})),
        "nan vs -nan": (math.nan, -math.nan),
        "nan vs -nan (float subclass)": (_FSub(math.nan), _FSub(-math.nan)),
        "nan vs -nan in a tuple": ((math.nan,), (-math.nan,)),
    }
    shared = {n: _key(_holding(a)) == _key(_holding(b)) for n, (a, b) in pairs.items()}
    assert shared == dict.fromkeys(pairs, False)
    # control: equal values share a key. NaN payloads are kept (R6-3, round 6; they were not
    # in round 5): see test_graph_fix6.py
    assert _key(_holding(frozenset({2, 1}))) == _key(_holding(frozenset({1, 2})))
    assert _key(_holding(_nan(0x7FF8000000000001))) != _key(_holding(_nan(0x7FF8000000000002)))


# =========================================================================================
# R5-6: frozen models and PrivateAttr default factories are cacheable and exact
# =========================================================================================
class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True)
    x: U


POST_INIT: list[float] = []


class _Derived(BaseModel):
    x: U
    _cache: dict = PrivateAttr(default_factory=dict)

    def model_post_init(self, ctx: Any) -> None:
        POST_INIT.append(self.x)
        self._cache["x2"] = self.x * 2


@pytest.mark.parametrize("model", [_Frozen, _Derived], ids=["frozen", "private-factory"])
def test_frozen_and_private_factory_models_are_cacheable_and_identical(model, tmp_path):
    class Up(AnalysisNode):
        type_id, version, produces = f"fix5.r56.{model.__name__.strip('_').lower()}", "1", model

        def run(self, ctx):
            return model(x=1.5)

    assert implementation_identity(Up)["code"] is not None
    st = ResultStore(tmp_path / "results")
    r1 = Engine(AnalysisGraph([NodeSpec("up", Up)]), st, model_loader=None).run({})
    eng = Engine(AnalysisGraph([NodeSpec("up", Up)]), st, model_loader=None)
    assert (r1.outcomes["up"], eng.run({}).outcomes["up"]) == ("executed", "cached")
    rec = eng.result({}, "up")
    assert rec is not None
    got = restore_outputs(model, rec.outputs)
    want = model(x=1.5)
    assert repr(got) == repr(want) and got.__pydantic_private__ == want.__pydantic_private__


def test_private_state_is_re_derived_on_every_rebuild_without_validators():
    POST_INIT.clear()
    m = _Derived(x=2.0)
    r = restore_outputs(_Derived, m.model_dump(mode="json"))
    assert r._cache == {"x2": 4.0} and POST_INIT == [2.0, 2.0]  # one per instance


def test_frozen_and_private_factory_behaviour_still_enters_the_key():
    def frozen(flag: bool) -> type[BaseModel]:
        class M(BaseModel):
            model_config = ConfigDict(frozen=flag)
            x: float

        return M

    def factory(k: int) -> type[BaseModel]:
        class M(BaseModel):
            x: float
            _c: list = PrivateAttr(default_factory=lambda: [k])

        return M

    assert _key(_holding(frozen(True))) != _key(_holding(frozen(False)))
    assert _key(_holding(factory(1))) != _key(_holding(factory(2)))


# =========================================================================================
# R5-2: compiled code is keyed by the binary that defines it
# =========================================================================================
def test_numpy_types_ufuncs_and_functions_are_keyed_by_numpy_binary():
    import numpy._core._multiarray_umath as mu

    w = node_mod._Walk()
    want = node_mod._file_digest(os.path.realpath(mu.__file__))
    for obj in (np.float64, np.ndarray, np.add, np.sqrt, mu._arg, np.empty):
        doc = node_mod._canon(obj, (), w, None)
        code = doc.get("c") or doc.get("code")
        # round 6 (R6-1): every binary holding the object's code; numpy.float64 also has slot
        # functions of CPython's float, so its list includes the interpreter
        ids = code if isinstance(code, list) else [code]
        assert any(i.get("dist") == "numpy" and i.get("file") == want for i in ids), obj
        assert all(i.get("dist") == "numpy" or "python" in i for i in ids), obj


def test_heap_type_detection():
    import pydantic_core

    class Slotted:
        __slots__ = ("__b", "a")

    class Plain:
        def f(self):
            return 1

    assert node_mod._is_c_type(pydantic_core.SchemaValidator)  # PyO3 heap type
    assert not node_mod._is_c_type(Slotted) and not node_mod._is_c_type(Plain)
    assert not node_mod._is_c_type(_Frozen)


def test_unattributable_compiled_code_is_uncacheable_with_one_warning():
    vec = np.frompyfunc(lambda x: x, 1, 1)  # a ufunc made at run time: no binary defines it
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")

        class Unattributable(AnalysisNode):
            type_id, version, produces = "fix5.unattributable", "1", V.Val
            u = vec

            def run(self, ctx):
                return V.Val(value=1.0)

        a = implementation_identity(Unattributable)
        b = implementation_identity(Unattributable)
    assert a["code"] is None and b == a and "no loaded extension module" in a["uncacheable"]
    reason = f"node {node_mod._qualname(Unattributable)} is uncacheable: {a['uncacheable']}"
    # emitted once (at class creation), not on every key computation
    assert [str(c.message) for c in caught if c.category is CacheWarning] == [reason]
    st = MemoryStore()
    eng = Engine(AnalysisGraph([NodeSpec("n", Unattributable)]), st, model_loader=None)
    assert [eng.run({}).outcomes["n"] for _ in range(2)] == ["executed", "executed"]


def test_cython_and_pybind11_functions_are_keyed_by_their_binary():
    ppoly = pytest.importorskip("scipy.interpolate._ppoly")
    duc = pytest.importorskip("scipy.fft._duccfft.pyduccfft")
    w = node_mod._Walk()
    for f, mod in ((ppoly.evaluate, ppoly), (duc.c2c, duc)):
        code = node_mod._canon(f, (), w, None)["code"]
        assert code["dist"] == "scipy"
        assert code["file"] == node_mod._file_digest(os.path.realpath(mod.__file__))


# =========================================================================================
# R5-1 (in process) and the per-process file-digest cache
# =========================================================================================
def test_stale_egg_info_without_record_is_project_code(tmp_path, monkeypatch):
    pkg = tmp_path / "fix5leg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("K = 1.0\n")
    egg = tmp_path / "fix5leg.egg-info"
    egg.mkdir()
    (egg / "PKG-INFO").write_text("Metadata-Version: 2.1\nName: fix5leg\nVersion: 0.1\n")
    (egg / "SOURCES.txt").write_text("fix5leg/__init__.py\n")
    (egg / "installed-files.txt").write_text("../fix5leg/__init__.py\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    import fix5leg

    try:
        assert node_mod._module_origin("fix5leg") is None
    finally:
        sys.modules.pop("fix5leg", None)
        del fix5leg


def test_key_computation_does_not_import_lazy_modules(tmp_path, monkeypatch):
    import importlib.util

    (tmp_path / "fix5lazy.py").write_text("raise RuntimeError('imported')\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    spec = importlib.util.find_spec("fix5lazy")
    assert spec is not None and spec.loader is not None
    spec.loader = importlib.util.LazyLoader(spec.loader)
    lazy = importlib.util.module_from_spec(spec)
    sys.modules["fix5lazy"] = lazy
    spec.loader.exec_module(lazy)
    try:
        node_mod._definer_cache.clear()
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", CacheWarning)
            # forces a scan of every loaded module (no binary defines a run-time ufunc)
            implementation_identity(_holding(np.frompyfunc(lambda x: x, 1, 1)))
        assert type(sys.modules["fix5lazy"]) is not types.ModuleType  # still not loaded
    finally:
        sys.modules.pop("fix5lazy", None)


def test_file_digest_cache_sees_a_changed_file(tmp_path):
    f = tmp_path / "x.so"
    f.write_bytes(b"one")
    d1 = node_mod._file_digest(str(f))
    assert node_mod._file_digest(str(f)) == d1  # cached
    f.write_bytes(b"two!")  # different size (and mtime/ctime)
    assert node_mod._file_digest(str(f)) != d1


# =========================================================================================
# observation O-R5-a: dataclass instances are hashed by class and fields
# =========================================================================================
@dataclasses.dataclass(frozen=True)
class _Cfg:
    k: float = 1.0


def test_dataclass_instances_are_cacheable_and_value_sensitive():
    assert implementation_identity(_holding(_Cfg()))["code"] is not None
    assert _key(_holding(_Cfg(1.0))) == _key(_holding(_Cfg(1.0)))
    assert _key(_holding(_Cfg(1.0))) != _key(_holding(_Cfg(2.0)))
