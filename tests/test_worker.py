"""Remote worker (``aeroforge-worker``, experimental; T19): authentication, tampered specs,
result integrity, cancellation, and an engine round trip identical to a local run."""

from __future__ import annotations

import copy
import json
import os
import socket
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path

import _execution_nodes as E
import pytest

from aeroforge.graph import AnalysisGraph, Engine, MemoryStore, NodeSpec
from aeroforge.model.canonical import exact_json, sha256_hex
from aeroforge.server.security import new_token, write_token_file
from aeroforge.worker.client import (
    WorkerCancelled,
    WorkerClient,
    WorkerError,
    WorkerIntegrityError,
    build_job_spec,
    read_token_file,
)
from aeroforge.worker.protocol import PROTOCOL, content_id, result_mac
from aeroforge.worker.server import Worker

TESTS = Path(__file__).resolve().parent
ENV = {**os.environ, "PYTHONPATH": os.pathsep.join([str(TESTS), os.environ.get("PYTHONPATH", "")])}
MC = {"n": 40, "every": 10}


@pytest.fixture
def token_file(tmp_path):
    p = tmp_path / "state" / "worker-token"
    write_token_file(p, new_token())
    return p


def _client(token_file, tmp_path, **kw):
    return WorkerClient.local(token_file, store=tmp_path / "wstore",
                              plugins="_execution_nodes:plugins", env=ENV, **kw)


def _graph(remote: bool):
    return AnalysisGraph([NodeSpec("mc", E.MonteCarloNode, settings=MC, remote=remote),
                          NodeSpec("scale", E.ScaleNode, remote=remote)])


def _job(name="mc"):
    """A real job spec, built by the engine's own key computation."""
    eng = Engine(_graph(False), MemoryStore(), model_loader=None, base_seed=3)
    inputs, _ = eng.compute_inputs({})
    rep = eng.run({})
    ni = inputs[name]
    up = {}
    if name == "scale":
        up = {"mc": {"node_type": E.MonteCarloNode.type_id, "key": inputs["mc"].key,
                     "outputs": rep.records["mc"].outputs}}
    return (*build_job_spec(ni.key, ni.doc, up, node=name), rep)


def _worker(tmp_path, token="t" * 43):
    w = Worker(token, E.plugins(), tmp_path / "w")
    assert w.handle({"op": "hello", "protocol": PROTOCOL, "token": token})["ok"]
    return w


# --- engine round trip ---------------------------------------------------------------------
def test_remote_nodes_give_the_local_results(token_file, tmp_path):
    local = Engine(_graph(False), MemoryStore(), model_loader=None, base_seed=3).run({})
    eng = Engine(_graph(True), MemoryStore(), model_loader=None, base_seed=3,
                 remote=_client(token_file, tmp_path, timeout_s=120))
    rem = eng.run({})
    assert rem.outcomes == {"mc": "executed", "scale": "executed"}, rem.records
    for n in ("mc", "scale"):
        a, b = local.records[n], rem.records[n]
        assert a.key == b.key and exact_json(a.outputs) == exact_json(b.outputs)
        assert b.warnings[0].startswith("computed by a remote worker: result ")
        assert b.provenance == a.provenance and b.solver == a.solver
    # stored content-addressed on the worker, with provenance
    rid = rem.records["mc"].warnings[0].rsplit(" ", 1)[1]
    stored = json.loads((tmp_path / "wstore" / "results" / rid[:2] / f"{rid}.json").read_text())
    assert content_id(stored) == rid and stored["provenance"]["implementation"] == \
        rem.records["mc"].inputs["impl"]["code"]
    assert stored["provenance"]["class"] == "analytical" and stored["provenance"]["seed"] is not None


def test_remote_node_without_a_worker_fails_clearly():
    rep = Engine(_graph(True), MemoryStore(), model_loader=None).run({})
    assert "has no remote worker" in rep.records["mc"].error.message
    assert rep.outcomes["scale"] == "blocked"


# --- authentication --------------------------------------------------------------------------
def test_wrong_or_missing_token_is_refused_and_the_worker_exits(token_file, tmp_path):
    spec_id, spec, _ = _job()
    good = _client(token_file, tmp_path)
    for tok in ("x" * 43, ""):
        bad = WorkerClient(good.command, tok, env=ENV)
        with pytest.raises(WorkerError) as e:
            bad.submit(spec_id, spec)
        assert e.value.code == "unauthorized"
    w = Worker("secret", E.plugins(), tmp_path / "w")
    r = w.handle({"op": "run", "spec_id": spec_id, "spec": spec})
    assert r["error"]["code"] == "unauthorized" and not (tmp_path / "w").exists()
    assert w.handle({"op": "hello", "protocol": "other/9", "token": "secret"})["error"]["code"] \
        == "protocol_mismatch"


def test_serve_stdio_exits_with_status_2_after_a_refused_hello(token_file):
    p = subprocess.run([sys.executable, "-m", "aeroforge.worker", "serve-stdio",
                        "--token-file", str(token_file), "--plugins", "_execution_nodes:plugins"],
                       input=b'{"op":"hello","protocol":"aeroforge.worker/1","token":"no"}\n'
                             b'{"op":"get","result_id":"' + b"0" * 64 + b'"}\n',
                       capture_output=True, env=ENV, timeout=60)
    assert p.returncode == 2
    lines = p.stdout.splitlines()
    assert len(lines) == 1 and json.loads(lines[0])["error"]["code"] == "unauthorized"


def test_token_files_are_owner_only(tmp_path):
    p = tmp_path / "tok"
    p.write_text("abc\n")
    if os.name != "nt":
        p.chmod(0o644)
        with pytest.raises(PermissionError):
            read_token_file(p)
        p.chmod(0o600)
    assert read_token_file(p) == "abc"
    from aeroforge.worker.cli import main

    q = tmp_path / "w" / "worker-token"
    assert main(["init-token", "--token-file", str(q)]) == 0
    assert len(read_token_file(q)) >= 43
    if os.name != "nt":
        assert q.stat().st_mode & 0o777 == 0o600


# --- tampered specs (nothing runs) -----------------------------------------------------------
def _refused(w, spec_id, spec):
    r = w.handle({"op": "run", "spec_id": spec_id, "spec": spec})
    assert not r["ok"], r
    return r["error"]["code"]


def test_tampered_specs_are_refused(tmp_path):
    spec_id, spec, _ = _job("scale")
    w = _worker(tmp_path)
    # 1. edited after its id was computed
    s = copy.deepcopy(spec)
    s["upstream"]["mc"]["outputs"]["mean"] += 1e-12
    assert _refused(w, spec_id, s) == "spec_digest_mismatch"
    # 2. key document edited (spec id recomputed, key not)
    s = copy.deepcopy(spec)
    s["key_doc"]["settings"] = {"x": 1}
    assert _refused(w, content_id(s), s) == "key_mismatch"
    # 3. implementation digest edited, key recomputed: other code than the worker's
    s = copy.deepcopy(spec)
    s["key_doc"]["impl"]["code"] = "0" * 64
    s["key"] = sha256_hex(s["key_doc"])
    assert _refused(w, content_id(s), s) == "implementation_mismatch"
    # 4. upstream key not the key's need
    s = copy.deepcopy(spec)
    s["upstream"]["mc"]["key"] = "f" * 64
    assert _refused(w, content_id(s), s) == "invalid_spec"
    # 5. upstream outputs that do not validate
    s = copy.deepcopy(spec)
    s["upstream"]["mc"]["outputs"]["mean"] = "not a number"
    assert _refused(w, content_id(s), s) == "invalid_spec"
    # 6. a node type the worker does not have (never imported from the client's word)
    s = copy.deepcopy(spec)
    s["key_doc"]["node_type"] = "os.system"
    s["key"] = sha256_hex(s["key_doc"])
    assert _refused(w, content_id(s), s) == "unknown_node_type"
    # 7. a key built under another key schema
    s = copy.deepcopy(spec)
    s["key_doc"]["schema"] = "aeroforge.graph.key/0"
    s["key"] = sha256_hex(s["key_doc"])
    assert _refused(w, content_id(s), s) == "key_schema_mismatch"
    # 8. a key naming a solver this node does not use
    s = copy.deepcopy(spec)
    s["key_doc"]["solver"] = {"id": "avl", "version": "3.52"}
    s["key"] = sha256_hex(s["key_doc"])
    assert _refused(w, content_id(s), s) == "solver_mismatch"
    assert not (tmp_path / "w" / "results").exists()  # nothing ran
    # the untouched spec runs
    r = w.handle({"op": "run", "spec_id": spec_id, "spec": spec})
    assert r["ok"] and r["result"]["status"] == "ok"


# --- result integrity ------------------------------------------------------------------------
def test_client_rejects_results_that_do_not_verify(tmp_path):
    spec_id, spec, _ = _job()
    w = _worker(tmp_path, token="k" * 43)
    resp = w.handle({"op": "run", "spec_id": spec_id, "spec": spec})
    c = WorkerClient(["unused"], "k" * 43)
    assert c.verify(spec_id, spec, resp) is resp
    bad = copy.deepcopy(resp)
    bad["result"]["outputs"]["mean"] = 0.5  # edited result, same id
    with pytest.raises(WorkerIntegrityError, match="SHA-256"):
        c.verify(spec_id, spec, bad)
    bad["result_id"] = content_id(bad["result"])  # id recomputed, MAC not
    with pytest.raises(WorkerIntegrityError, match="MAC"):
        c.verify(spec_id, spec, bad)
    bad["mac"] = result_mac("other-token", bad["result_id"])
    with pytest.raises(WorkerIntegrityError, match="MAC"):
        c.verify(spec_id, spec, bad)
    other_id, other, _ = _job("scale")
    with pytest.raises(WorkerIntegrityError, match="not the result of this spec"):
        c.verify(other_id, other, resp)
    # stored results are content-addressed: a corrupted file is reported, never served
    rid = resp["result_id"]
    f = tmp_path / "w" / "results" / rid[:2] / f"{rid}.json"
    assert w.handle({"op": "get", "result_id": rid})["result"] == resp["result"]
    f.write_text(f.read_text().replace('"status":"ok"', '"status":"failed"'))
    assert w.handle({"op": "get", "result_id": rid})["error"]["code"] == "corrupt_result"


RELAY = textwrap.dedent("""
    # a man in the middle: forwards to the real worker, edits the run result's mean
    import json, subprocess, sys, threading
    w = subprocess.Popen(sys.argv[1:], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    def up():
        for line in sys.stdin.buffer:
            w.stdin.write(line); w.stdin.flush()
        w.stdin.close()
    threading.Thread(target=up, daemon=True).start()
    for line in w.stdout:
        m = json.loads(line)
        if "result" in m and m["result"].get("outputs"):
            m["result"]["outputs"]["mean"] = 0.125
        sys.stdout.buffer.write((json.dumps(m) + "\\n").encode()); sys.stdout.buffer.flush()
""")


def test_a_tampering_relay_is_detected_end_to_end(token_file, tmp_path):
    spec_id, spec, _ = _job()
    real = _client(token_file, tmp_path)
    relay = WorkerClient([sys.executable, "-c", RELAY, *real.command],
                         read_token_file(token_file), env=ENV)
    with pytest.raises(WorkerIntegrityError):
        relay.submit(spec_id, spec)
    assert real.submit(spec_id, spec)["result"]["status"] == "ok"


# --- cancellation and failures ---------------------------------------------------------------
def test_cancel_stops_the_worker(token_file, tmp_path):
    eng = Engine(AnalysisGraph([NodeSpec("mc", E.MonteCarloNode,
                                         settings={"n": 2000, "every": 100, "sleep_s": 0.01})]),
                 MemoryStore(), model_loader=None)
    inputs, _ = eng.compute_inputs({})
    spec_id, spec = build_job_spec(inputs["mc"].key, inputs["mc"].doc, {})
    cancel = threading.Event()
    threading.Timer(2.0, cancel.set).start()
    t0 = time.monotonic()
    with pytest.raises(WorkerCancelled):
        _client(token_file, tmp_path).submit(spec_id, spec, cancel=cancel)
    assert time.monotonic() - t0 < 15


def test_a_failing_node_gives_a_failure_result(tmp_path, token_file):
    eng = Engine(AnalysisGraph([NodeSpec("s", E.SweepNode,
                                         settings={"a0": 0.0, "a1": 3.0, "n": 3, "every": 1})]),
                 MemoryStore(), model_loader=None)
    inputs, _ = eng.compute_inputs({})
    w = _worker(tmp_path)
    spec_id, spec = build_job_spec(inputs["s"].key, inputs["s"].doc, {})
    E.CRASH[0] = 1  # in-process worker: the injected crash applies
    try:
        r = w.handle({"op": "run", "spec_id": spec_id, "spec": spec})
    finally:
        E.CRASH[0] = None
    assert r["ok"] and r["result"]["status"] == "failed"
    assert "injected crash" in r["result"]["error"]["message"] and r["result"]["outputs"] is None
    # its checkpoint (point 0 done) is kept and resumed on the next submission
    r2 = w.handle({"op": "run", "spec_id": spec_id, "spec": spec})
    assert r2["result"]["status"] == "ok"
    assert r2["result"]["warnings"][0] == "resumed from checkpoint 1"


def test_the_worker_opens_no_socket(tmp_path, monkeypatch):
    spec_id, spec, _ = _job("scale")
    made = []
    real = socket.socket

    class Guard(real):
        def __init__(self, *a, **k):
            made.append(a)
            super().__init__(*a, **k)

    monkeypatch.setattr(socket, "socket", Guard)
    w = _worker(tmp_path)
    assert w.handle({"op": "run", "spec_id": spec_id, "spec": spec})["ok"]
    assert made == []
    src = "".join(p.read_text() for p in (Path(E.__file__).parents[1] / "python" / "aeroforge"
                                          / "worker").glob("*.py"))
    assert "import socket" not in src


# --- outputs from a worker are validated by the node's schema (review F1) ---------------------
class _FakeRemote:
    """A remote client returning a canned (already 'verified') result."""

    def __init__(self, outputs, accuracy=None):
        self.outputs, self.accuracy = outputs, accuracy or {}

    def submit(self, *job, cancel=None):
        return {"result_id": "f" * 64,
                "result": {"status": "ok", "outputs": self.outputs, "warnings": [],
                           "validity": [], "accuracy": self.accuracy}}


@pytest.mark.parametrize("tamper,why", [
    (lambda o: {**o, "mean": "not a number"}, "fail MCOut"),
    (lambda o: {k: v for k, v in o.items() if k != "variance"}, "fail MCOut"),
    (lambda o: {**o, "extra": 1.0}, "not in the form MCOut produces"),
], ids=["wrong_type", "missing_field", "extra_field"])
def test_remote_outputs_that_fail_the_node_schema_are_not_stored(tamper, why):
    local = Engine(_graph(False), MemoryStore(), model_loader=None, base_seed=3).run({})
    good = local.records["mc"].outputs
    assert list(good) == ["n", "mean", "variance", "first"]  # the schema tampered with here
    store = MemoryStore()
    g = AnalysisGraph([NodeSpec("mc", E.MonteCarloNode, settings=MC, remote=True)])
    rep = Engine(g, store, model_loader=None, base_seed=3,
                 remote=_FakeRemote(tamper(dict(good)))).run({})
    assert rep.outcomes["mc"] == "failed", rep.records["mc"].outputs
    assert why in rep.records["mc"].error.message
    assert store.get(rep.records["mc"].key) is None
    # the genuine outputs pass
    ok = Engine(g, MemoryStore(), model_loader=None, base_seed=3,
                remote=_FakeRemote(good)).run({})
    assert ok.outcomes["mc"] == "executed"
    assert exact_json(ok.records["mc"].outputs) == exact_json(good)
