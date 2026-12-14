"""Checks of checkpointing (docs/modules/execution.md, "Checkpointing"):
the exact encoding (property tests with oracles built on ``struct``/``json``/NumPy bytes,
not on the code under test) and bit-identical resume after ``kill -9`` (Windows:
``TerminateProcess``) of the engine process or of a node process.
"""

from __future__ import annotations

import collections
import enum
import json
import math
import os
import struct
import subprocess
import threading
import time
from pathlib import Path

import _verify_ge_nodes as V
import numpy as np
import psutil
import pytest
from _real_python import HARD_KILL_RETURNCODE, PYTHON, hard_kill, python_env
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from aeroforge.graph import AnalysisGraph, Engine, MemoryStore, NodeSpec
from aeroforge.graph.checkpoint import make_doc, pack, ref_name, unpack
from aeroforge.model.canonical import exact_json
from aeroforge.project import ResultStore

TESTS = Path(__file__).resolve().parent
ENV = {**os.environ, "PYTHONPATH": os.pathsep.join([str(TESTS), os.environ.get("PYTHONPATH", "")])}


# --- the exact encoding ----------------------------------------------------------------
def _bits(x: float) -> str:
    return struct.pack(">d", x).hex()


def same(a, b) -> bool:
    """Exact type (recursively), value and float bits; arrays by dtype kind/size, shape and
    native bytes (pack writes little-endian; the byte order of the dtype is representation)."""
    if type(a) is not type(b):
        return False
    if isinstance(a, np.ndarray):
        return (a.dtype.kind == b.dtype.kind and a.dtype.itemsize == b.dtype.itemsize
                and a.shape == b.shape
                and a.astype(a.dtype.newbyteorder("=")).tobytes()
                == b.astype(b.dtype.newbyteorder("=")).tobytes())
    if isinstance(a, np.generic):
        return a.dtype == b.dtype and a.tobytes() == b.tobytes()
    if isinstance(a, float):
        return _bits(a) == _bits(b)
    if isinstance(a, list | tuple):
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b, strict=True))
    if isinstance(a, dict):
        return list(a) == list(b) and all(same(a[k], b[k]) for k in a)
    return a == b


floats = st.one_of(
    st.floats(allow_nan=False),
    st.integers(0, 2**64 - 1).map(lambda u: struct.unpack(">d", u.to_bytes(8, "big"))[0]),
    st.sampled_from([0.0, -0.0, 5e-324, -5e-324, 2.2250738585072014e-308, math.inf, -math.inf]),
)
DTYPES = ["|b1", "|i1", "<i2", ">i4", "<i8", "|u1", "<u2", ">u8", "<f2", "<f4", ">f8", "<c8",
          ">c16"]


@st.composite
def arrays(draw):
    dt = np.dtype(draw(st.sampled_from(DTYPES)))
    shape = tuple(draw(st.lists(st.integers(0, 3), min_size=0, max_size=3)))
    raw = draw(st.binary(min_size=math.prod(shape) * dt.itemsize,
                         max_size=math.prod(shape) * dt.itemsize))
    a = np.frombuffer(raw, dtype=dt).reshape(shape).copy()
    if dt.kind == "b":
        a = a.view(np.uint8).astype(bool)  # only 0/1 bytes are valid NumPy bools
    return a


@st.composite
def np_scalars(draw):
    a = draw(arrays())
    a = a.reshape(-1)
    if a.size == 0:
        return np.float64(-0.0)
    return a[0]


leaves = st.one_of(st.none(), st.booleans(), st.integers(-(2**70), 2**70), st.text(max_size=8),
                   floats, arrays(), np_scalars())
values = st.recursive(
    leaves,
    lambda c: st.one_of(st.lists(c, max_size=4), st.lists(c, max_size=4).map(tuple),
                        st.dictionaries(st.text(max_size=4), c, max_size=4)),
    max_leaves=12,
)


@settings(max_examples=400, derandomize=True, deadline=None,
          suppress_health_check=[HealthCheck.too_slow])
@given(values)
def test_e6a_documented_values_round_trip_through_json_exactly(x):
    """unpack(json(pack(x))) is x in exact type, value and bits."""
    text = json.dumps(pack(x), allow_nan=False)
    y = unpack(json.loads(text))
    assert same(x, y), (x, y)


def _mutations(doc, rnd):
    """Random edits of a packed document (wrong type, dropped/added keys, changed strings)."""
    if isinstance(doc, list):
        out = [_mutations(v, rnd) if rnd.random() < 0.5 else v for v in doc]
        if out and rnd.random() < 0.2:
            out.pop(rnd.randrange(len(out)))
        return out
    if isinstance(doc, dict):
        (tag, v), = doc.items()
        r = rnd.random()
        if r < 0.15:
            return {rnd.choice(["$f", "$i", "$t", "$d", "$a", "$s", "$x"]): v}
        if r < 0.3 and isinstance(v, dict):
            v = dict(v)
            k = rnd.choice(list(v))
            v[k] = rnd.choice([None, 1, "x", [], {}, "<U1", "|V8", ">f8", [1, -1], "AA=="])
            return {tag: v}
        if r < 0.4 and isinstance(v, str):
            return {tag: rnd.choice([v.upper(), v[:-1], v + "0", " " + v, v.replace("0", "1")])}
        if r < 0.5:
            return {tag: v, "extra": 1}
        return {tag: _mutations(v, rnd) if isinstance(v, list) else v}
    if isinstance(doc, int) and not isinstance(doc, bool):
        return rnd.choice([doc, float(doc), str(doc), 2**60, True])
    return doc


@settings(max_examples=300, derandomize=True, deadline=None,
          suppress_health_check=[HealthCheck.too_slow])
@given(values, st.integers(0, 2**32))
def test_e6b_every_accepted_document_is_what_pack_writes(x, seed):
    """whenever unpack accepts a (mutated) document, pack(unpack(doc)) == doc."""
    import random

    from aeroforge.graph.checkpoint import CheckpointError

    doc = _mutations(json.loads(json.dumps(pack(x))), random.Random(seed))
    try:
        y = unpack(doc)
    except CheckpointError:
        return
    assert json.dumps(pack(y), sort_keys=True) == json.dumps(doc, sort_keys=True)


@pytest.mark.parametrize("doc", [
    {"$t": "abc"}, {"$i": " 12_3 "}, {"$i": 1.5}, {"$i": "12"}, {"$i": "-0"}, 1.5, 2**60,
    {"$f": "7FF8000000000000"}, {"$f": 1.0}, {"$a": {"dtype": "<U1", "shape": [1], "b64": "YQAAAA=="}},
    {"$a": {"dtype": "|V8", "shape": [1], "b64": "AAAAAAAAAAA="}},
    {"$a": {"dtype": ">f8", "shape": [1], "b64": "AAAAAAAA8D8="}},
    {"$a": {"dtype": "<f8", "shape": [2], "b64": "AAAAAAAA8D8="}},
    {"$a": {"dtype": "<f8", "shape": [1], "b64": "AAAAAAAA8D8"}},
    {"$s": {"dtype": "|b1", "b64": "Ag=="}}, {"$d": [["a", 1], ["a", 2]]}, {"$d": {"a": 1}},
    {}, {"a": 1}, {"$f": "0000000000000000", "$t": []},
])
def test_e6b_hand_made_malformed_documents_are_refused(doc):
    from aeroforge.graph.checkpoint import CheckpointError

    with pytest.raises(CheckpointError):
        unpack(doc)


class _IE(enum.IntEnum):
    A = 1


class _S(str):
    pass


class _L(list):
    pass


_NT = collections.namedtuple("_NT", "x y")


def _matrix():
    import warnings

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", PendingDeprecationWarning)
        return np.matrix([[1.0, 2.0]])


@pytest.mark.parametrize("make", [
    lambda: _IE.A, lambda: _S("a"), lambda: _NT(1.0, 2.0), lambda: collections.OrderedDict(a=1.0),
    lambda: collections.defaultdict(float, a=1.0),
    lambda: np.ma.masked_array([1.0, 2.0], mask=[False, True]), _matrix, lambda: _L([1.0]),
    lambda: 1 + 2j, lambda: {"nested": [_NT(1, 2)]}, lambda: {_S("k"): 1.0},
    lambda: np.str_("a"), lambda: {np.str_("k"): 1.0},
], ids=["IntEnum", "str-subclass", "namedtuple", "OrderedDict", "defaultdict", "MaskedArray",
        "matrix", "list-subclass", "complex", "nested-namedtuple", "str-subclass-key",
        "np.str_", "np.str_-key"])
def test_e6c_values_outside_the_documented_set_are_refused_at_save(make):
    """checkpoint.py: "Anything else raises TypeError at Checkpoint.save". Accepted, a
    subclass would be resumed as its base type: a named tuple as a plain tuple (attribute
    access fails after a resume), a masked array without its mask (``sum()`` 1.0 before the
    interruption, 3.0 after it)."""
    with pytest.raises(TypeError):
        make_doc("0" * 64, 1, {"state": make()})


# --- resume after kill -9, bit for bit ---------------------------------------------------
SETTINGS = {"n": 60, "every": 5, "sleep_s": 0.03}


def _uninterrupted(executor: str) -> dict:
    eng = Engine(V.fold_graph(executor, SETTINGS), MemoryStore(), model_loader=None, base_seed=11)
    rep = eng.run({})
    assert rep.outcomes["f"] == "executed"
    return rep.records["f"].outputs


def _key(executor: str) -> str:
    eng = Engine(V.fold_graph(executor, SETTINGS), MemoryStore(), model_loader=None, base_seed=11)
    return eng.compute_inputs({})[0]["f"].key


def _start(store: Path, executor: str) -> subprocess.Popen:
    # the interpreter itself (tests/_real_python.py): behind a Windows venv launcher,
    # proc.pid would be the launcher's and the engine would be among its children
    return subprocess.Popen([PYTHON, "-c", "import _verify_ge_nodes as m; m.main()",
                             str(store), executor, json.dumps(SETTINGS)], env=python_env(ENV),
                            cwd=TESTS, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


def _seq(path: Path) -> int:
    try:
        return int(json.loads(path.read_text())["seq"])
    except (OSError, ValueError, KeyError):
        return 0


def _kill_at(proc: subprocess.Popen, ref: Path, k: int, victim: str) -> int:
    deadline = time.monotonic() + 120
    while _seq(ref) < k:
        assert proc.poll() is None, proc.communicate()
        assert time.monotonic() < deadline, "no checkpoint written"
        time.sleep(0.002)
    if victim == "engine":
        hard_kill(proc.pid)
    else:  # the node process: the engine's spawned child running the node
        kids = [c for c in psutil.Process(proc.pid).children(recursive=True)
                if "resource_tracker" not in " ".join(c.cmdline())]
        assert kids, "no node process found"
        for c in kids:
            c.kill()
    return _seq(ref)


@pytest.mark.parametrize(("executor", "k", "victim"), [
    ("thread", 1, "engine"), ("thread", 4, "engine"), ("thread", 9, "engine"),
    ("process", 4, "engine"), ("process", 9, "engine"), ("process", 4, "node"),
])
def test_e7_resume_after_kill_9_is_bit_identical(tmp_path, executor, k, victim):
    ref = tmp_path / "store" / "refs" / f"{ref_name(_key(executor))}.json"
    proc = _start(tmp_path / "store", executor)
    killed_at = _kill_at(proc, ref, k, victim)
    out, err = proc.communicate(timeout=120)
    if victim == "engine":
        assert proc.returncode == HARD_KILL_RETURNCODE
    else:  # the engine survived and recorded a failure
        assert json.loads(out.strip().splitlines()[-1])["outcome"] == "failed", err
    assert _seq(ref) >= killed_at >= k  # the checkpoint survives the kill
    proc2 = _start(tmp_path / "store", executor)
    out2, err2 = proc2.communicate(timeout=120)
    assert proc2.returncode == 0, err2
    res = json.loads(out2.strip().splitlines()[-1])
    assert res["outcome"] == "executed"
    assert any(w.startswith("resumed from checkpoint") for w in res["warnings"]), res["warnings"]
    want = _uninterrupted(executor)
    assert exact_json(res["outputs"]) == exact_json(want)
    for f in ("s", "dsum"):
        assert _bits(res["outputs"][f]) == _bits(want[f])
    assert not ref.exists(), "the checkpoint must be deleted once the result is stored"


# --- lifecycle --------------------------------------------------------------------------
def _store_engine(store: Path, executor: str = "thread", **kw) -> Engine:
    return Engine(V.fold_graph(executor, SETTINGS), ResultStore(store), model_loader=None,
                  base_seed=11, **kw)


def test_e7b_kept_after_failure_and_resumed(tmp_path):
    V.FOLD_FAIL[0] = 23
    try:
        rep = _store_engine(tmp_path).run({})
    finally:
        V.FOLD_FAIL[0] = None
    assert rep.outcomes["f"] == "failed"
    key = _key("thread")
    doc = ResultStore(tmp_path).get_ref(ref_name(key))
    assert doc is not None and doc["seq"] == 4  # saves after items 5, 10, 15, 20
    rep2 = _store_engine(tmp_path).run({})
    assert rep2.outcomes["f"] == "executed"
    assert "resumed from checkpoint 4" in rep2.records["f"].warnings
    assert exact_json(rep2.records["f"].outputs) == exact_json(_uninterrupted("thread"))
    assert ResultStore(tmp_path).get_ref(ref_name(key)) is None


def test_e7b_kept_after_timeout_and_cancellation(tmp_path):
    key = _key("thread")
    eng = Engine(AnalysisGraph([NodeSpec("f", V.FoldNode, settings=SETTINGS, timeout_s=0.5)]),
                 ResultStore(tmp_path), model_loader=None, base_seed=11)
    assert eng.compute_inputs({})[0]["f"].key == key  # the timeout is not part of the key
    rep = eng.run({})
    assert rep.outcomes["f"] == "failed"
    time.sleep(0.3)  # the cooperative thread stops at its next item
    seq_after_timeout = ResultStore(tmp_path).get_ref(ref_name(key))["seq"]
    assert seq_after_timeout >= 1
    cancel = threading.Event()
    eng2 = _store_engine(tmp_path)
    threading.Timer(0.6, cancel.set).start()
    rep2 = eng2.run({}, cancel=cancel)
    assert rep2.outcomes["f"] == "cancelled"
    time.sleep(0.3)
    doc = ResultStore(tmp_path).get_ref(ref_name(key))
    assert doc is not None and doc["seq"] >= seq_after_timeout
    rep3 = _store_engine(tmp_path).run({})
    assert rep3.outcomes["f"] == "executed"
    assert exact_json(rep3.records["f"].outputs) == exact_json(_uninterrupted("thread"))


@pytest.mark.parametrize("tamper", ["state", "key", "old_schema", "seq0", "not_json_object"])
def test_e7b_a_checkpoint_that_does_not_verify_is_ignored_with_a_warning(tmp_path, tamper):
    key = _key("thread")
    V.FOLD_FAIL[0] = 33
    try:
        _store_engine(tmp_path).run({})
    finally:
        V.FOLD_FAIL[0] = None
    rs = ResultStore(tmp_path)
    doc = rs.get_ref(ref_name(key))
    assert doc is not None
    if tamper == "state":
        doc["state"]["$d"][0][1] = 999  # "done" edited, digest not updated
    elif tamper == "key":
        doc["key"] = "f" * 64
    elif tamper == "old_schema":
        doc["schema"] = "aeroforge.checkpoint/1"
    elif tamper == "seq0":
        doc["seq"] = 0
    else:
        doc = {"schema": doc["schema"], "key": key, "seq": 1, "state": [1, 2], "sha256": "00"}
    rs.set_ref(ref_name(key), doc)
    rep = _store_engine(tmp_path).run({})
    assert rep.outcomes["f"] == "executed"
    w = rep.records["f"].warnings
    assert any(x.startswith("checkpoint ignored") for x in w), w
    assert not any(x.startswith("resumed") for x in w), w
    assert exact_json(rep.records["f"].outputs) == exact_json(_uninterrupted("thread"))


class _Unc(V.CkptProbe):
    LOCK = threading.Lock()  # no canonical form, not declared run-time state: uncacheable

    def run(self, ctx):
        assert self.LOCK is not None
        return super().run(ctx)


def test_e7b_cacheable_nodes_get_a_checkpoint_and_uncacheable_ones_none():
    g = AnalysisGraph([NodeSpec("c", V.CkptProbe), NodeSpec("u", _Unc)])
    eng = Engine(g, MemoryStore(), model_loader=None)
    ins = eng.compute_inputs({})[0]
    assert ins["c"].doc["impl"].get("uncacheable") is None
    assert ins["u"].doc["impl"].get("uncacheable")
    rep = eng.run({})
    assert rep.records["c"].outputs["has_checkpoint"] == 1.0
    assert rep.records["u"].outputs["has_checkpoint"] == 0.0
