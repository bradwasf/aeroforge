"""Checkpointing of long nodes (T19, D-018, ARCH §8): resume is bit-identical.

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
    bad["state"]["$d"]["acc"]["$f"] = "4004000000000000"  # 2.5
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
    doc["state"]["$d"]["done"] = 120  # tampered: digest no longer matches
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
                doc = json.loads(f.read_text())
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
        os.kill(p.pid, signal.SIGKILL)
        assert p.wait(30) == -signal.SIGKILL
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
        kids[0].send_signal(signal.SIGKILL)
    finally:
        t.join(120)
    r1 = out["rep"].records["n"]
    assert r1.status == "failed" and "exited with code -9" in r1.error.message
    r2 = _run(store, spec, **lim).records["n"]
    assert r2.status == "ok" and any(w.startswith("resumed from checkpoint") for w in r2.warnings)
    _same(r2, fresh)
