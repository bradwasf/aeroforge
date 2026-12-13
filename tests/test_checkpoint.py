"""Checkpointing of long nodes (ARCH §8): resume is bit-identical.

Reference for every comparison: the same node run uninterrupted in a fresh store. Outputs
are compared as exact JSON text (insertion order, float bits; ``exact_json``) and the float
outputs by ``float.hex``: the tolerance is zero.
"""

from __future__ import annotations

import json
import math
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import _execution_nodes as E
import numpy as np
import pytest
from hypothesis import given
from hypothesis import strategies as st

from aeroforge.graph import AnalysisGraph, Engine, MemoryStore, NodeLimits, NodeSpec
from aeroforge.graph.checkpoint import (
    Checkpoint,
    CheckpointError,
    make_doc,
    pack,
    ref_name,
    unpack,
    verify_doc,
)
from aeroforge.model.canonical import exact_json
from aeroforge.project import ResultStore
from aeroforge.project.fsutil import retry_sharing

TESTS = Path(__file__).resolve().parent
MC = {"type": "test.exec.monte_carlo", "settings": {"n": 300, "every": 20, "sleep_s": 0.01}}
SWEEP = {"type": "test.exec.sweep", "settings": {"a0": 0.0, "a1": 3.0, "n": 200, "every": 25}}


# --- exact encoding -------------------------------------------------------------------------
@given(st.floats(allow_nan=True, allow_infinity=True, allow_subnormal=True))
def test_float_round_trip_is_bit_exact(x):
    assert np.float64(unpack(pack(x))).tobytes() == np.float64(x).tobytes()


def test_values_round_trip_exactly():
    nan_payload = np.frombuffer(np.uint64(0x7FF8_0000_DEAD_BEEF).tobytes(), dtype=np.float64)
    cases = [None, True, 0, -(2**70), "s", -0.0, 5e-324, (1, "a"), {"k": [1.5, None]},
             np.float32(-0.0), np.int16(-7), np.bool_(True),
             np.array([[1.0, -0.0], [math.inf, 3.0]]), nan_payload,
             np.arange(6, dtype=">i4").reshape(2, 3), np.array([1 + 2j], dtype=np.complex64),
             np.zeros((0, 3))]
    for v in cases:
        u = unpack(pack(v))
        if isinstance(v, np.ndarray):
            assert u.shape == v.shape and u.dtype == v.dtype.newbyteorder("=")
            assert u.tobytes() == np.ascontiguousarray(v, dtype=u.dtype).tobytes()
        elif isinstance(v, np.generic):
            assert type(u) is type(v) and u.tobytes() == v.tobytes()
        else:
            assert type(u) is type(v) and exact_json(pack(u)) == exact_json(pack(v))
    with pytest.raises(TypeError):
        pack(object())
    with pytest.raises(TypeError):
        pack({1: 2})
    with pytest.raises(TypeError):
        pack(np.array(["a"]))


def test_documents_verify_and_tampering_is_detected():
    key = "a" * 64
    doc = make_doc(key, 3, {"acc": 1.25})
    assert verify_doc(json.loads(json.dumps(doc)), key) == (3, {"acc": 1.25})
    bad = json.loads(json.dumps(doc))
    assert bad["state"]["$d"][0][0] == "acc"
    bad["state"]["$d"][0][1]["$f"] = "4004000000000000"  # 2.5
    for d, k in ((bad, key), (doc, "b" * 64), ({**doc, "schema": "x"}, key),
                 ({**doc, "seq": 0}, key), ({**doc, "seq": True}, key), ([], key)):
        with pytest.raises(CheckpointError):
            verify_doc(d, k)


def test_fold_resumes_after_the_last_save():
    saved = []
    cp = Checkpoint("k", None, saved.append)
    assert cp.fold(10, lambda a, i: a + i, 0, every=4) == 45
    assert [d["seq"] for d in saved] == [1, 2]  # after items 4 and 8 (not at the end)
    seen = []
    cp2 = Checkpoint("k", (2, unpack(saved[-1]["state"])), saved.append)
    assert cp2.fold(10, lambda a, i: seen.append(i) or a + i, 0, every=4) == 45
    assert seen == [8, 9] and cp2.resumed_seq == 2
    with pytest.raises(CheckpointError):
        Checkpoint("k", (1, {"done": 99, "acc": 0}), saved.append).fold(10, max, 0, every=1)


# --- engine: interrupted and resumed runs ----------------------------------------------------
def _run(store, spec, **kw):
    node = {c.type_id: c for c in (E.MonteCarloNode, E.SweepNode)}[spec["type"]]
    g = AnalysisGraph([NodeSpec("n", node, settings=spec["settings"], **kw)])
    return Engine(g, store, model_loader=None, base_seed=7).run({})


def _same(a, b):
    assert exact_json(a.outputs) == exact_json(b.outputs)
    for k, v in a.outputs.items():
        if isinstance(v, float):
            assert v.hex() == b.outputs[k].hex()


@pytest.mark.parametrize("spec", [MC, SWEEP], ids=["monte_carlo", "sweep"])
def test_crash_then_resume_is_bit_identical(spec, monkeypatch):
    spec = {**spec, "settings": {**spec["settings"], "sleep_s": 0.0}} if spec is MC else spec
    fresh = _run(MemoryStore(), spec).records["n"]
    store = MemoryStore()
    monkeypatch.setattr(E, "CRASH", [137])
    r1 = _run(store, spec)
    assert r1.outcomes["n"] == "failed" and "injected crash" in r1.records["n"].error.message
    key = r1.records["n"].key
    seq, state = verify_doc(store.get_ref(ref_name(key)), key)
    assert state["done"] == 137 - 137 % spec["settings"]["every"] and seq >= 1
    monkeypatch.setattr(E, "CRASH", [None])
    r2 = _run(store, spec).records["n"]
    assert r2.status == "ok" and r2.key == key == fresh.key
    assert f"resumed from checkpoint {seq}" in r2.warnings
    _same(r2, fresh)
    assert store.get_ref(ref_name(key)) is None  # dropped once the result is stored


def test_corrupt_checkpoint_is_ignored_with_a_warning():
    spec = {**MC, "settings": {**MC["settings"], "sleep_s": 0.0}}
    fresh = _run(MemoryStore(), spec).records["n"]
    store = MemoryStore()
    doc = make_doc(fresh.key, 4, {"done": 100, "acc": {"k": 100, "mean": 0.0, "m2": 0.0,
                                                       "first": np.zeros(0)}})
    assert doc["state"]["$d"][0][0] == "done"
    doc["state"]["$d"][0][1] = 120  # tampered: digest no longer matches
    store.set_ref(ref_name(fresh.key), doc)
    r = _run(store, spec).records["n"]
    assert any("checkpoint ignored" in w and "SHA-256" in w for w in r.warnings)
    _same(r, fresh)


def test_uncacheable_nodes_get_no_checkpoint():
    rep = Engine(AnalysisGraph([NodeSpec("p", E.CheckpointProbe)]), MemoryStore(),
                 model_loader=None).run({})
    assert rep.records["p"].uncacheable and rep.records["p"].outputs["has_checkpoint"] == 0.0


def _engine_proc(store_dir: Path, spec: dict) -> subprocess.Popen:
    code = (f"import sys; sys.path.insert(0, {str(TESTS)!r}); import _execution_nodes as E; "
            "E.main()")
    return subprocess.Popen([sys.executable, "-c", code, str(store_dir), json.dumps(spec)],
                            stdout=subprocess.PIPE, text=True)


def _wait_ckpt(store_dir: Path, min_seq: int, proc=None, timeout=60) -> dict:
    end = time.monotonic() + timeout
    refs = store_dir / "refs"
    while time.monotonic() < end:
        for f in refs.glob("ckpt.*.json") if refs.exists() else []:
            try:
                # retry_sharing: on Windows a ref being replaced right now refuses to open
                doc = json.loads(retry_sharing(f.read_text))
            except ValueError:
                continue
            if doc.get("seq", 0) >= min_seq:
                return doc
        assert proc is None or proc.poll() is None, "run ended before the checkpoint"
        time.sleep(0.01)
    raise AssertionError("no checkpoint written")


@pytest.mark.parametrize("spec", [MC, {**SWEEP, "settings": {**SWEEP["settings"],
                                                              "sleep_s": 0.01}}],
                         ids=["monte_carlo", "sweep"])
def test_kill_9_of_the_engine_process_then_resume_is_bit_identical(tmp_path, spec):
    a, b = tmp_path / "interrupted", tmp_path / "fresh"
    p = _engine_proc(a, spec)
    try:
        doc = _wait_ckpt(a, 3, p)
        p.kill()  # SIGKILL on POSIX; TerminateProcess(handle, 1) on Windows
        assert p.wait(30) == (1 if os.name == "nt" else -signal.SIGKILL)
    finally:
        p.kill()
    assert p.stdout.read() == ""  # killed before finishing
    done_at_kill = unpack(doc["state"])["done"]
    assert 0 < done_at_kill < spec["settings"]["n"]
    q = _engine_proc(a, spec)
    resumed = json.loads(q.communicate(timeout=300)[0])
    f = _engine_proc(b, spec)
    fresh = json.loads(f.communicate(timeout=300)[0])
    assert resumed["outcome"] == fresh["outcome"] == "executed"
    assert any(w.startswith("resumed from checkpoint") for w in resumed["warnings"])
    assert not any(w.startswith("resumed") for w in fresh["warnings"])
    # json.loads of exact_json text gives back the same floats bit for bit
    assert exact_json(resumed["outputs"]) == exact_json(fresh["outputs"])
    assert not list((a / "refs").glob("ckpt.*.json"))


def test_kill_9_of_a_node_process_then_resume_is_bit_identical(tmp_path):
    import psutil

    spec = MC
    lim = {"limits": NodeLimits(cpu_seconds=600)}  # a limit: the node runs in its own process
    fresh = _run(MemoryStore(), spec, **lim).records["n"]
    store = ResultStore(tmp_path / "results")
    out: dict = {}
    t = threading.Thread(target=lambda: out.setdefault("rep", _run(store, spec, **lim)))
    t.start()
    try:
        _wait_ckpt(tmp_path / "results", 3)
        kids = [c for c in psutil.Process().children()
                if any("spawn_main" in a for a in c.cmdline())]
        assert len(kids) == 1
        kids[0].kill()  # SIGKILL on POSIX; TerminateProcess(handle, SIGTERM) on Windows (psutil)
    finally:
        t.join(120)
    r1 = out["rep"].records["n"]
    code = signal.SIGTERM if os.name == "nt" else -signal.SIGKILL
    assert r1.status == "failed" and f"exited with code {code}" in r1.error.message
    r2 = _run(store, spec, **lim).records["n"]
    assert r2.status == "ok" and any(w.startswith("resumed from checkpoint") for w in r2.warnings)
    _same(r2, fresh)


# --- dict order survives the result store (review B3) ----------------------------------------
def test_dict_order_round_trips_through_the_result_store(tmp_path):
    # the result store writes refs with sorted keys: a dict stored as a JSON object would
    # come back in sorted order, so dicts are stored as [key, value] pairs
    store = ResultStore(tmp_path / "rs")
    key = "a" * 64
    state = {"b": 1.0, "a": {"z": 2, "y": [3, {"q": 4, "p": 5}]}}
    store.set_ref(ref_name(key), make_doc(key, 1, state))
    seq, back = verify_doc(store.get_ref(ref_name(key)), key)
    assert seq == 1 and list(back) == ["b", "a"]
    assert list(back["a"]) == ["z", "y"] and list(back["a"]["y"][1]) == ["q", "p"]
    assert exact_json(pack(back)) == exact_json(pack(state))


def test_malformed_dict_pairs_are_refused():
    for bad in ({"$d": {"a": 1}}, {"$d": [["a"]]}, {"$d": [[1, 2]]},
                {"$d": [["a", 1], ["a", 2]]}):
        with pytest.raises(CheckpointError):
            unpack(bad)


# --- unpack refuses every shape pack never writes (issue #90) ---------------------------
def _b64(raw: bytes) -> str:
    import base64

    return base64.b64encode(raw).decode("ascii")


F8 = _b64(np.float64(1.5).tobytes())
NEVER_PACKED = [
    # the cases the PR #78 review named
    {"$t": "abc"},                                   # became ('a', 'b', 'c')
    {"$i": 1.5},                                     # became 1
    {"$i": " 12_3 "},                                # became 123
    {"$a": {"dtype": "<U1", "shape": [1], "b64": _b64("a".encode("utf-32-le"))}},
    {"$a": {"dtype": "|V8", "shape": [1], "b64": F8}},
    {"$s": {"dtype": "<U1", "b64": _b64("a".encode("utf-32-le"))}},
    {"$s": {"dtype": "|V8", "b64": F8}},
    # ints: pack writes a JSON int within +-2**53, "$i" (canonical decimal) outside
    {"$i": "12"}, {"$i": str(2**53)}, {"$i": "+" + str(2**60)}, {"$i": "0" + str(2**60)},
    {"$i": str(2**60) + " "}, {"$i": True}, {"$i": 2**60}, {"$i": "-0"},
    2**53 + 1, -(2**53) - 1,
    # floats: 16 lowercase hex digits only
    {"$f": "3FF8000000000000"}, {"$f": "3ff800000000000 "}, {"$f": "0x3ff80000000000"},
    {"$f": 1.5}, 1.5,
    # tuples and dicts: lists only
    {"$t": {"a": 1}}, {"$t": None},
    # arrays and scalars: little-endian numeric or bool dtypes in pack's spelling, exact
    # keys, a shape of non-negative ints that matches the bytes, canonical base64
    {"$a": {"dtype": ">f8", "shape": [1], "b64": F8}},
    {"$a": {"dtype": "float64", "shape": [1], "b64": F8}},
    {"$a": {"dtype": "<M8[s]", "shape": [1], "b64": F8}},
    {"$a": {"dtype": "|O", "shape": [1], "b64": F8}},
    {"$a": {"dtype": "(2,)<f8", "shape": [1], "b64": _b64(b"\0" * 16)}},
    {"$a": {"dtype": "<f8", "shape": [2], "b64": F8}},
    {"$a": {"dtype": "<f8", "shape": [True], "b64": F8}},
    {"$a": {"dtype": "<f8", "shape": [1.0], "b64": F8}},
    {"$a": {"dtype": "<f8", "shape": [-1], "b64": F8}},
    {"$a": {"dtype": "<f8", "shape": 1, "b64": F8}},
    {"$a": {"dtype": "<f8", "shape": [1], "b64": F8, "extra": 1}},
    {"$a": {"dtype": "<f8", "shape": [1], "b64": F8.rstrip("=") + "=="}},
    {"$a": {"dtype": "<f8", "shape": [1], "b64": " " + F8}},
    {"$a": {"dtype": "<f8", "shape": [1]}},
    {"$a": ["<f8", [1], F8]},
    {"$s": {"dtype": "<f8", "b64": _b64(b"\0" * 16)}},
    {"$s": {"dtype": "<f8", "b64": F8, "shape": []}},
    {"$s": {"dtype": ">i4", "b64": _b64(b"\0" * 4)}},
    # a bool scalar is byte 0 or 1 (PR #109 review: byte 2 unpacked to True, repacked as 1)
    {"$s": {"dtype": "|b1", "b64": _b64(b"\x02")}}, {"$s": {"dtype": "|b1", "b64": _b64(b"\xff")}},
]


@pytest.mark.parametrize("doc", NEVER_PACKED, ids=lambda d: json.dumps(d)[:60])
def test_unpack_refuses_every_shape_pack_never_writes(doc):
    with pytest.raises(CheckpointError):
        unpack(doc)
    with pytest.raises(CheckpointError):  # nested, too
        unpack([{"$d": [["k", doc]]}])


_DTYPES = ["<f8", "<f4", "<f2", "<i8", "<i4", "|i1", "<u2", "|u1", "|b1", "<c16", "<c8"]
_scalars = st.one_of(
    st.none(), st.booleans(), st.text(max_size=8),
    st.integers(min_value=-(2**80), max_value=2**80),
    st.floats(allow_nan=True, allow_infinity=True, allow_subnormal=True),
    st.sampled_from(_DTYPES).flatmap(
        lambda dt: st.binary(min_size=np.dtype(dt).itemsize, max_size=np.dtype(dt).itemsize)
        .map(lambda b, dt=dt: np.frombuffer(b, dtype=dt)[0])),
)
_arrays = st.tuples(st.sampled_from([*_DTYPES, ">f8", ">i4", ">c16"]),
                    st.lists(st.integers(0, 3), max_size=3), st.randoms()).map(
    lambda t: np.frombuffer(
        bytes(t[2].getrandbits(8) for _ in range(int(np.prod(t[1])) * np.dtype(t[0]).itemsize)),
        dtype=t[0]).reshape(t[1]))
_values = st.recursive(
    st.one_of(_scalars, _arrays),
    lambda kids: st.one_of(st.lists(kids, max_size=4), st.tuples(kids, kids),
                           st.dictionaries(st.text(max_size=4), kids, max_size=4)),
    max_leaves=12)


def _canon(v):
    """A comparable form, bit-exact for floats and NumPy values (NaN payloads included)."""
    if isinstance(v, np.ndarray):
        le = v.dtype.newbyteorder("<")
        return ("a", le.str, v.shape, np.ascontiguousarray(v, dtype=le).tobytes())
    if isinstance(v, np.generic):
        return ("s", type(v).__name__, v.dtype.newbyteorder("<").str,
                np.asarray(v, dtype=v.dtype.newbyteorder("<")).tobytes())
    if isinstance(v, float):
        return ("f", np.float64(v).tobytes())
    if isinstance(v, tuple):
        return ("t", tuple(_canon(x) for x in v))
    if isinstance(v, list):
        return ("l", [_canon(x) for x in v])
    if isinstance(v, dict):
        return ("d", [(k, _canon(x)) for k, x in v.items()])
    return (type(v).__name__, v)


@given(_values)
def test_unpack_inverts_pack_on_every_encodable_value(v):
    # property: unpack(pack(x)) == x, bit for bit and in dict order, and pack is canonical
    # (repacking the result gives the same document), also through JSON text
    doc = pack(v)
    back = unpack(json.loads(json.dumps(doc)))
    assert _canon(back) == _canon(v)
    assert exact_json(pack(back)) == exact_json(doc)


def test_dict_fold_resumed_through_the_result_store_matches_uninterrupted(tmp_path, monkeypatch):
    # DictFoldNode's sum depends on its dict's iteration order (0.0 in insertion order, 1.0
    # in sorted order): the resumed run must give the uninterrupted result under the same key
    def run(store_dir):
        g = AnalysisGraph([NodeSpec("n", E.DictFoldNode)])
        return Engine(g, ResultStore(store_dir), model_loader=None).run({})

    ref = run(tmp_path / "ref").records["n"]
    assert ref.outputs["total"] == 0.0
    monkeypatch.setattr(E, "CRASH", [3])  # saved after items 0, 1, 2; crashes at item 3
    r1 = run(tmp_path / "res")
    assert r1.outcomes["n"] == "failed"
    monkeypatch.setattr(E, "CRASH", [None])
    r2 = run(tmp_path / "res").records["n"]
    assert "resumed from checkpoint 3" in r2.warnings
    assert r2.key == ref.key
    assert r2.outputs["total"].hex() == ref.outputs["total"].hex()


def test_checkpoint_in_the_earlier_encoding_is_ignored_with_a_warning(tmp_path):
    g = AnalysisGraph([NodeSpec("n", E.DictFoldNode)])
    ref = Engine(g, MemoryStore(), model_loader=None).run({}).records["n"]
    store = ResultStore(tmp_path / "rs")
    # aeroforge.checkpoint/1: the state's dict as a JSON object (sorted by the store)
    old = {"$d": {"done": 3, "acc": {"$d": {"z": {"$f": "3ff0000000000000"}}}}}
    from aeroforge.graph.checkpoint import _digest

    store.set_ref(ref_name(ref.key), {"schema": "aeroforge.checkpoint/1", "key": ref.key,
                                      "seq": 3, "state": old, "sha256": _digest(old)})
    r = Engine(g, store, model_loader=None).run({}).records["n"]
    assert any("checkpoint ignored" in w and "aeroforge.checkpoint/1" in w for w in r.warnings)
    assert r.outputs["total"].hex() == ref.outputs["total"].hex()


def test_bool_scalars_and_arrays_round_trip_document_for_document():
    # PR #109 review: pack(unpack(doc)) == doc for every document unpack accepts. A bool
    # scalar of byte 0 or 1 does; a bool array keeps its raw bytes both ways (byte 2 too)
    for byte in (b"\x00", b"\x01"):
        doc = {"$s": {"dtype": "|b1", "b64": _b64(byte)}}
        assert pack(unpack(doc)) == doc
    doc = {"$a": {"dtype": "|b1", "shape": [3], "b64": _b64(b"\x00\x01\x02")}}
    assert pack(unpack(doc)) == doc
