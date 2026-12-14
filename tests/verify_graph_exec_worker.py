"""Checks of the remote compute worker (docs/execution/worker.md): session
authentication, malformed input, result integrity against a standard-library oracle
(RFC 2104 HMAC with FIPS 180-4 SHA-256 from ``hmac``/``hashlib``, over the bytes actually sent
on the wire), disconnects, provenance and every documented refusal code.
"""

from __future__ import annotations

import base64
import copy
import hashlib
import hmac
import json
import os
import socket
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path

import _verify_ge_nodes as V
import psutil
import pytest

from aeroforge.graph import AnalysisGraph, Engine, MemoryStore, NodeLimits, NodeSpec
from aeroforge.model.canonical import exact_json, sha256_hex
from aeroforge.server.security import new_token, write_token_file
from aeroforge.worker.client import (
    WorkerCancelled,
    WorkerClient,
    WorkerError,
    WorkerIntegrityError,
    read_token_file,
)
from aeroforge.worker.protocol import JOB_SCHEMA, PROTOCOL
from aeroforge.worker.server import Worker

TESTS = Path(__file__).resolve().parent
ENV = {**os.environ, "PYTHONPATH": os.pathsep.join([str(TESTS), os.environ.get("PYTHONPATH", "")])}
FOLD = {"n": 30, "every": 5}
SLOW = {"n": 60, "every": 5, "sleep_s": 0.05}


@pytest.fixture
def token_file(tmp_path):
    p = tmp_path / "state" / "worker-token"
    write_token_file(p, new_token())
    return p


def _cmd(token_file: Path, store: Path, plugins: str = "_verify_ge_nodes:plugins") -> list[str]:
    return [sys.executable, "-m", "aeroforge.worker", "serve-stdio", "--token-file",
            str(token_file), "--store", str(store), "--plugins", plugins]


def _serve(token_file, store, data: bytes, plugins="_verify_ge_nodes:plugins", timeout=120):
    p = subprocess.run(_cmd(token_file, store, plugins), input=data, capture_output=True,
                       env=ENV, timeout=timeout)
    return p.returncode, p.stdout, p.stderr


def _line(msg) -> bytes:
    return json.dumps(msg, separators=(",", ":")).encode() + b"\n"


def _hello(tok: str) -> bytes:
    return _line({"op": "hello", "protocol": PROTOCOL, "token": tok})


def _spec_id(spec: dict) -> str:
    """Oracle: SHA-256 of the spec's exact JSON (insertion order, no spaces, UTF-8)."""
    return hashlib.sha256(json.dumps(spec, separators=(",", ":"), ensure_ascii=False,
                                     allow_nan=False).encode()).hexdigest()


def _job(graph_nodes, name, *, solvers=None, outputs=None):
    """A job spec for node ``name`` built from the engine's key document (input
    generation), with the spec id computed by the oracle above."""
    eng = Engine(AnalysisGraph(graph_nodes), MemoryStore(), model_loader=None, base_seed=5,
                 solvers=solvers)
    ins = eng.compute_inputs({})[0]
    ni = ins[name]
    up = {}
    for role, u in eng.graph.upstream[name].items():
        up[role] = {"node_type": eng.graph.specs[u].node.type_id, "key": ins[u].key,
                    "outputs": outputs[u]}
    spec = {"schema": JOB_SCHEMA, "node": name, "key": ni.key, "key_doc": ni.doc,
            "upstream": up, "solver_preference": None}
    return _spec_id(spec), spec


def _fold_job():
    return _job([NodeSpec("f", V.FoldNode, settings=FOLD)], "f")


def _results(store: Path) -> list[Path]:
    return sorted((store / "results").rglob("*.json")) if (store / "results").exists() else []


def _workers_on(store: Path) -> list[psutil.Process]:
    out = []
    for p in psutil.process_iter(["cmdline"]):
        try:
            if str(store) in " ".join(p.info["cmdline"] or ()) and p.pid != os.getpid():
                out.append(p)
        except (psutil.Error, TypeError):
            pass
    return out


def _gone_within(store: Path, seconds: float) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        alive = [p for p in _workers_on(store)
                 if p.is_running() and p.status() != psutil.STATUS_ZOMBIE]
        if not alive:
            return True
        time.sleep(0.05)
    return False


# --- session authentication ---------------------------------------------------------------
@pytest.mark.parametrize("first", [
    {"op": "hello", "protocol": PROTOCOL, "token": "wrong"},
    {"op": "hello", "protocol": PROTOCOL},
    {"op": "hello", "protocol": PROTOCOL, "token": 12345},
    {"op": "hello", "protocol": PROTOCOL, "token": None},
    {"op": "hello", "protocol": "aeroforge.worker/0", "token": "<right>"},
    {"op": "run", "spec_id": "<real>", "spec": "<real>"},
    {"op": "get", "result_id": "0" * 64},
    {"op": "nonsense"},
    {},
], ids=["wrong", "missing", "int", "null", "protocol", "run-first", "get-first", "unknown-op",
        "empty"])
def test_w1_unauthenticated_requests_are_refused_and_the_worker_exits_2(token_file, tmp_path,
                                                                       first):
    tok = read_token_file(token_file)
    sid, spec = _fold_job()
    msg = {k: (tok if v == "<right>" else sid if v == "<real>" and k == "spec_id"
               else spec if v == "<real>" else v) for k, v in first.items()}
    store = tmp_path / "w"
    rc, out, err = _serve(token_file, store, _line(msg) + _hello(tok) + _line(
        {"op": "run", "spec_id": sid, "spec": spec}))
    assert rc == 2, err
    lines = out.splitlines()
    assert len(lines) == 1, out  # nothing after the refusal is served
    resp = json.loads(lines[0])
    assert resp["ok"] is False
    assert resp["error"]["code"] in ("unauthorized", "protocol_mismatch")
    assert _results(store) == []
    assert b"Traceback" not in err


def test_w1_the_right_token_is_accepted_and_a_job_runs(token_file, tmp_path):
    tok = read_token_file(token_file)
    sid, spec = _fold_job()
    rc, out, err = _serve(token_file, tmp_path / "w", _hello(tok) + _line(
        {"op": "run", "spec_id": sid, "spec": spec}) + _line({"op": "bye"}))
    assert rc == 0, err
    hello, run = (json.loads(x) for x in out.splitlines())
    assert hello["ok"] and run["ok"] and run["result"]["status"] == "ok"


# --- token files -------------------------------------------------------------------
def _windows_acl(path):
    """``(owner, DACL entries, the user's SIDs)`` of ``path`` (Windows)."""
    from aeroforge.portable import winacl

    fd = os.open(path, os.O_RDONLY)
    try:
        owner, aces = winacl.file_security(fd)
    finally:
        os.close(fd)
    return owner, aces, winacl.user_sids()


def _icacls_grant(path, sid: str, rights: str) -> None:
    r = subprocess.run(["icacls", str(path), "/grant", f"*{sid}:({rights})"],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def test_w1b_init_token_is_owner_only_and_256_bits(tmp_path):
    p = tmp_path / "fresh" / "tok"
    r = subprocess.run([sys.executable, "-m", "aeroforge.worker", "init-token", "--token-file",
                        str(p)], capture_output=True, text=True, env=ENV, timeout=60)
    assert r.returncode == 0, r.stderr
    if os.name == "nt":  # an owner-only DACL, nothing inherited (#215; docs/execution/worker.md)
        from aeroforge.portable.winacl import FILE_READ_DATA

        owner, aces, me = _windows_acl(p)
        assert owner in me, (owner, me)
        assert aces is not None and len(aces) == 1, aces
        (a,) = aces
        assert a.type == 0 and a.sid in me and a.mask & FILE_READ_DATA, a
        _owner, dir_aces, _ = _windows_acl(p.parent)  # the directory it created, too
        assert dir_aces is not None and [x.sid for x in dir_aces] == [a.sid], dir_aces
    else:
        assert stat.S_IMODE(p.stat().st_mode) == 0o600  # (docs/execution/worker.md)
    tok = p.read_text().strip()
    assert tok not in r.stdout + r.stderr  # never printed
    raw = base64.urlsafe_b64decode(tok + "=" * (-len(tok) % 4))
    assert len(raw) == 32  # 256 bits


#: Windows counterparts of the POSIX modes below: group bits -> BUILTIN\Users (S-1-5-32-545),
#: other bits -> Everyone (S-1-1-0); r -> R, rw -> R,W
_WIN_GRANTS = {0o640: [("S-1-5-32-545", "R")], 0o604: [("S-1-1-0", "R")],
               0o660: [("S-1-5-32-545", "R,W")],
               0o644: [("S-1-5-32-545", "R"), ("S-1-1-0", "R")]}


@pytest.mark.parametrize("mode", [0o640, 0o604, 0o660, 0o644])
def test_w1b_the_client_refuses_a_token_file_others_can_read(tmp_path, mode):
    """POSIX: by its mode bits. Windows (#215): by its DACL, the same grants made with
    ``icacls`` to Users (group) and Everyone (other)."""
    p = tmp_path / "tok"
    tok = new_token()
    p.write_text(tok + "\n")
    p.chmod(mode)
    if os.name == "nt":
        assert read_token_file(p) == tok  # the temp folder's DACL: the user, SYSTEM, admins
        for sid, rights in _WIN_GRANTS[mode]:
            _icacls_grant(p, sid, rights)
    with pytest.raises(PermissionError):
        read_token_file(p)


def test_w1b_an_empty_token_file_is_refused(tmp_path):
    p = tmp_path / "tok"
    p.write_text("\n")
    p.chmod(0o600)
    with pytest.raises(ValueError):
        read_token_file(p)


def _init_token(token_file: Path) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-m", "aeroforge.worker", "init-token", "--token-file",
                           str(token_file)], capture_output=True, text=True, env=ENV, timeout=60)


@pytest.mark.skipif(os.name != "posix", reason="POSIX mode bits")
def test_w1c_init_token_leaves_an_existing_directory_mode_alone(tmp_path):
    # issue #186: a --token-file directory that already exists keeps its mode
    d = tmp_path / "mine"
    d.mkdir()
    d.chmod(0o755)
    r = _init_token(d / "tok")
    assert r.returncode == 0, r.stderr
    assert stat.S_IMODE(d.stat().st_mode) == 0o755
    assert stat.S_IMODE((d / "tok").stat().st_mode) == 0o600


@pytest.mark.skipif(os.name != "posix", reason="POSIX mode bits")
def test_w1d_init_token_refuses_a_directory_others_can_write_and_creates_its_own_0700(tmp_path):
    # issue #186: never a token file another user could replace; a directory created for it
    # is owner-only; a sticky shared directory (as /tmp) is accepted
    d = tmp_path / "shared"
    d.mkdir()
    d.chmod(0o777)
    r = _init_token(d / "tok")
    assert r.returncode == 2 and "writable by other users" in r.stderr, r.stderr
    assert "Traceback" not in r.stderr and not (d / "tok").exists()
    assert stat.S_IMODE(d.stat().st_mode) == 0o777
    d.chmod(0o1777)
    assert _init_token(d / "tok").returncode == 0
    assert stat.S_IMODE(d.stat().st_mode) == 0o1777
    new = tmp_path / "new" / "dir"
    assert _init_token(new / "tok").returncode == 0
    assert stat.S_IMODE(new.stat().st_mode) == 0o700


# --- malformed input --------------------------------------------------------------------
GARBAGE = [
    b"\xff\xfe\xfd", b"not json", b"[1,2,3]", b'"hello"', b"42", b"null", b"true",
    b'{"op": NaN}', b'{"op": Infinity}', b'{"op": -Infinity}', b"[" * 100_000,
    b'{"a":' * 100_000, b'{"op":"hello","protocol":"' + b"x" * 1_000_000 + b'"}', b"{}",
    b'{"op":"hello"', b"\x00", b'{"op":"hello","protocol":"aeroforge.worker/1","token":"\xff"}',
    b"[]", b'{"op":1e999}', b"   ", b'{"op":"hello","op":"run"}', b"\xc0\x80",
    b'{"op":"hello","protocol":"aeroforge.worker/1","token":"\\ud800"}',
]


@pytest.mark.parametrize("line", GARBAGE, ids=[f"g{i}" for i in range(len(GARBAGE))])
def test_w2_garbage_before_authentication_is_refused_cleanly(token_file, tmp_path, line):
    """One refusal (``bad_message`` for an undecodable line, ``unauthorized`` or
    ``protocol_mismatch`` for a JSON object), then exit status 2: never a traceback or
    another status (a 100 000-deep nesting must not end in ``RecursionError``)."""
    rc, out, err = _serve(token_file, tmp_path / "w", line + b"\n")
    assert b"Traceback" not in err, err[-2000:]
    assert rc == 2, (rc, err[-500:])
    resp = json.loads(out.splitlines()[0])
    assert resp["ok"] is False
    assert resp["error"]["code"] in ("bad_message", "unauthorized", "protocol_mismatch")


def test_w2_eof_before_any_message_exits_0(token_file, tmp_path):
    rc, out, err = _serve(token_file, tmp_path / "w", b"")
    assert (rc, out) == (0, b""), err


@pytest.mark.parametrize("tok", ["\ud800", "\udfff", "\u00e9", "\u0000", "a\ud800b"],
                         ids=["lone-high", "lone-low", "e-acute", "nul", "embedded"])
def test_w1x_a_non_ascii_or_unencodable_token_is_refused_without_a_crash(token_file, tmp_path,
                                                                         tok):
    """The token arrives JSON-escaped (``\\ud800``), so the line is valid UTF-8; a lone
    surrogate cannot be encoded back. Refused (``bad_message`` or ``unauthorized``), exit
    status 2, no traceback."""
    line = _line({"op": "hello", "protocol": PROTOCOL, "token": tok})
    assert line.isascii()
    rc, out, err = _serve(token_file, tmp_path / "w", line)
    assert b"Traceback" not in err, err[-2000:]
    assert rc == 2, (rc, err[-500:])
    resp = json.loads(out.splitlines()[0])
    assert resp["ok"] is False and resp["error"]["code"] in ("bad_message", "unauthorized")


INF = "__INF_LITERAL__"


def _w2c_cases():
    _sid, spec = _fold_job()
    out = []

    def case(label, edit, spec_id=None):
        s = copy.deepcopy(spec)
        edit(s)
        out.append((label, s, spec_id))

    case("surrogate-in-node", lambda s: s.__setitem__("node", "f\ud800"))
    case("surrogate-in-node_type", lambda s: s["key_doc"].__setitem__("node_type", "\udfff"))
    case("surrogate-settings-key", lambda s: s["key_doc"]["settings"].__setitem__("\ud800", 1.0))
    case("surrogate-spec_id", lambda s: None, spec_id="\ud800")
    case("1e999-in-settings", lambda s: s["key_doc"]["settings"].__setitem__("x", INF))
    case("-1e999-in-settings", lambda s: s["key_doc"]["settings"].__setitem__("x", "-" + INF))
    case("1e999-top-level", lambda s: s.__setitem__("extra", INF))
    case("1e999-upstream-outputs", lambda s: s.__setitem__(
        "upstream", {"fold": {"node_type": V.FoldNode.type_id, "key": "0" * 64,
                              "outputs": {"s": INF}}}))
    return out


def _with_literals(line: bytes) -> bytes:
    """Put the out-of-range literal ``1e999`` on the wire where the marker string was."""
    return (line.replace(b'"-' + INF.encode() + b'"', b"-1e999")
            .replace(b'"' + INF.encode() + b'"', b"1e999"))


@pytest.mark.parametrize("case", _w2c_cases(), ids=lambda c: c[0])
def test_w2c_unencodable_values_in_a_spec_are_refused_without_a_crash(token_file, tmp_path,
                                                                      case):
    """A lone surrogate (JSON-escaped) or ``1e999`` (``inf`` after ``json.loads``) in a spec
    cannot be written back as exact JSON. One session per case: the answer is a refusal and
    the worker exits 0 or 2 (or keeps serving), never with a traceback or status 1."""
    _label, spec, spec_id = case
    tok = read_token_file(token_file)
    line = _with_literals(_line({"op": "run", "spec_id": spec_id or "0" * 64, "spec": spec}))
    assert b"__INF" not in line and line.isascii()
    rc, out, err = _serve(token_file, tmp_path / "w", _hello(tok) + line)
    assert b"Traceback" not in err, err[-2000:]
    assert rc in (0, 2), (rc, err[-500:])
    lines = out.splitlines()
    assert json.loads(lines[0])["ok"] is True
    resp = json.loads(lines[1])
    assert resp["ok"] is False
    assert resp["error"]["code"] in ("bad_message", "invalid_spec", "spec_digest_mismatch")


def test_w2d_a_node_failure_that_cannot_be_encoded_does_not_crash_the_worker(token_file,
                                                                             tmp_path):
    """The node fails with a message holding a lone surrogate, so its failure result cannot be
    written as exact JSON. The worker answers (a refusal or a failure result) and exits 0 or
    2, never with a traceback or status 1."""
    tok = read_token_file(token_file)
    sid, spec = _job([NodeSpec("x", V.SurrogateFail)], "x")
    rc, out, err = _serve(token_file, tmp_path / "w",
                          _hello(tok) + _line({"op": "run", "spec_id": sid, "spec": spec}))
    assert b"Traceback" not in err, err[-2000:]
    assert rc in (0, 2), (rc, err[-500:])
    lines = out.splitlines()
    assert len(lines) == 2, out
    resp = json.loads(lines[1])
    assert (resp["ok"] is False and isinstance(resp["error"]["code"], str)) or (
        resp["ok"] is True and resp["result"]["status"] == "failed")


def _bad_specs():
    _sid, spec = _fold_job()
    out = []
    for path in (["key_doc", "impl"], ["key_doc", "needs"], ["key_doc", "reads"],
                 ["key_doc", "settings"], ["key_doc", "seed"], ["key_doc", "solver"],
                 ["key_doc", "version"], ["key_doc", "node_type"], ["upstream"], ["node"],
                 ["solver_preference"], ["key_doc", "impl", "code"]):
        for bad in ([1, 2], "str", 7, None, {"x": 1}, True):
            s = copy.deepcopy(spec)
            cur = s
            for k in path[:-1]:
                cur = cur[k]
            if cur.get(path[-1], object()) == bad:
                continue
            cur[path[-1]] = bad
            out.append(("/".join(path) + f"={json.dumps(bad)}", s))
    s = copy.deepcopy(spec)
    s["key_doc"]["needs"] = ["fold"]
    out.append(("needs-list", s))
    for depth in (300, 600, 900):
        s = copy.deepcopy(spec)
        deep: object = 1.0
        for _ in range(depth):
            deep = [deep]
        s["key_doc"]["settings"]["deep"] = deep
        out.append((f"settings-nested-{depth}", s))
    s = copy.deepcopy(spec)
    s["key_doc"]["needs"] = {"fold": "0" * 64}
    s["upstream"] = {"fold": "not-an-object"}
    out.append(("upstream-entry-str", s))
    s = copy.deepcopy(spec)
    s["key_doc"]["needs"] = {"fold": "0" * 64}
    s["upstream"] = {"fold": {"node_type": V.FoldNode.type_id, "key": "0" * 64, "outputs": [1]}}
    out.append(("upstream-outputs-list", s))
    return out


def _rekey(spec: dict) -> tuple[str, dict]:
    """Keep the documents self-consistent (the key of key_doc, the id of the spec), so the
    malformed field is what the worker meets, not a digest mismatch."""
    try:
        spec["key"] = sha256_hex(spec["key_doc"])
    except (TypeError, ValueError, RecursionError):
        pass
    try:
        return _spec_id(spec), spec
    except RecursionError:
        return "0" * 64, spec


def test_w2b_malformed_specs_after_authentication_get_typed_refusals(token_file, tmp_path):
    """Every malformed spec gets ``ok: false`` with a documented code (or a failure result),
    and the worker keeps serving: the valid job after them succeeds."""
    tok = read_token_file(token_file)
    proc = subprocess.Popen(_cmd(token_file, tmp_path / "w"), stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=ENV)
    codes = {"invalid_spec", "key_mismatch", "key_schema_mismatch", "unknown_node_type",
             "implementation_mismatch", "solver_mismatch", "spec_digest_mismatch"}
    bad_answers = {}
    try:
        proc.stdin.write(_hello(tok))
        proc.stdin.flush()
        assert json.loads(proc.stdout.readline())["ok"]
        for label, spec in _bad_specs():
            sid, spec = _rekey(spec)
            proc.stdin.write(_line({"op": "run", "spec_id": sid, "spec": spec}))
            proc.stdin.flush()
            ln = proc.stdout.readline()
            if not ln:
                bad_answers[label] = "worker exited: " + proc.stderr.read().decode()[-400:]
                break
            r = json.loads(ln)
            if r["ok"]:
                if r["result"]["status"] not in ("ok", "failed"):
                    bad_answers[label] = r
            elif r["error"]["code"] not in codes:
                bad_answers[label] = r["error"]
        else:
            sid, spec = _fold_job()
            proc.stdin.write(_line({"op": "run", "spec_id": sid, "spec": spec}))
            proc.stdin.flush()
            r = json.loads(proc.stdout.readline())
            assert r["ok"] and r["result"]["status"] == "ok"
    finally:
        proc.kill()
        proc.wait()
    assert bad_answers == {}


# --- integrity -----------------------------------------------------------------------------
def _raw_result_text(line: bytes) -> str:
    """The exact text of the ``result`` member as it was sent (no re-serialisation)."""
    text = line.decode("utf-8").rstrip("\n")
    i = text.index('"result":') + len('"result":')
    _, end = json.JSONDecoder().raw_decode(text, i)
    return text[i:end]


def test_w3_result_id_and_mac_match_a_stdlib_oracle_and_the_store_layout(token_file, tmp_path):
    tok = read_token_file(token_file)
    sid, spec = _fold_job()
    store = tmp_path / "w"
    rc, out, err = _serve(token_file, store, _hello(tok) + _line(
        {"op": "run", "spec_id": sid, "spec": spec}))
    assert rc == 0, err
    line = out.splitlines()[1]
    resp = json.loads(line)
    raw = _raw_result_text(line)
    rid = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    assert resp["result_id"] == rid
    assert resp["mac"] == hmac.new(tok.encode(), rid.encode(), hashlib.sha256).hexdigest()
    res = resp["result"]
    assert res["spec_id"] == sid and res["key"] == spec["key"]
    stored = store / "results" / rid[:2] / f"{rid}.json"
    assert stored.read_text(encoding="utf-8") == raw  # write-once copy of the exact text


def test_w3_the_client_rejects_results_that_do_not_verify(token_file, tmp_path):
    tok = read_token_file(token_file)
    client = WorkerClient(["true"], tok)
    sid_a, spec_a = _fold_job()
    sid_b, spec_b = _job([NodeSpec("f", V.FoldNode, settings={"n": 31, "every": 5})], "f")
    _rc, out, _ = _serve(token_file, tmp_path / "w", _hello(tok) + _line(
        {"op": "run", "spec_id": sid_a, "spec": spec_a}))
    resp = json.loads(out.splitlines()[1])
    assert client.verify(sid_a, spec_a, copy.deepcopy(resp)) is not None

    def mac(t, rid):
        return hmac.new(t.encode(), rid.encode(), hashlib.sha256).hexdigest()

    flipped = copy.deepcopy(resp)
    flipped["result"]["outputs"]["s"] = flipped["result"]["outputs"]["s"] + 1.0
    rehashed = copy.deepcopy(flipped)
    rehashed["result_id"] = hashlib.sha256(exact_json(rehashed["result"]).encode()).hexdigest()
    other_tok = copy.deepcopy(rehashed)
    other_tok["mac"] = mac("another-token", other_tok["result_id"])
    no_mac = copy.deepcopy(resp)
    del no_mac["mac"]
    for bad in (flipped, rehashed, other_tok, no_mac):
        with pytest.raises(WorkerIntegrityError):
            client.verify(sid_a, spec_a, bad)
    with pytest.raises(WorkerIntegrityError):  # a genuine result, of another spec
        client.verify(sid_b, spec_b, copy.deepcopy(resp))


def test_w3_get_rechecks_the_stored_result_and_refuses_bad_ids(token_file, tmp_path):
    tok = read_token_file(token_file)
    sid, spec = _fold_job()
    store = tmp_path / "w"
    _rc, out, _ = _serve(token_file, store, _hello(tok) + _line(
        {"op": "run", "spec_id": sid, "spec": spec}))
    rid = json.loads(out.splitlines()[1])["result_id"]
    path = store / "results" / rid[:2] / f"{rid}.json"
    _, out, _ = _serve(token_file, store, _hello(tok) + _line({"op": "get", "result_id": rid}))
    assert json.loads(out.splitlines()[1])["ok"]
    path.chmod(0o600)
    path.write_text(path.read_text().replace('"status":"ok"', '"status":"OK"'))
    reqs = [rid, "../" + rid[3:], rid.upper(), "0" * 63, "0" * 64]
    _, out, err = _serve(token_file, store, _hello(tok) + b"".join(
        _line({"op": "get", "result_id": r}) for r in reqs))
    got = [json.loads(x)["error"]["code"] for x in out.splitlines()[1:]]
    assert got == ["corrupt_result", "invalid_request", "invalid_request", "invalid_request",
                   "not_found"], err


# --- disconnects, timeouts, cancellation -----------------------------------------------
def _remote_graph(settings=SLOW):
    return AnalysisGraph([NodeSpec("f", V.FoldNode, settings=settings, remote=True),
                          NodeSpec("c", V.FoldConsumer, inputs={"fold": "f"})])


def test_w4_worker_killed_mid_job_fails_the_node_and_blocks_descendants(token_file, tmp_path):
    store = tmp_path / "w"
    client = WorkerClient.local(token_file, store=store, plugins="_verify_ge_nodes:plugins",
                                env=ENV, timeout_s=120)
    eng = Engine(_remote_graph(), MemoryStore(), model_loader=None, base_seed=5, remote=client)
    out = {}
    th = threading.Thread(target=lambda: out.setdefault("rep", eng.run({})))
    th.start()
    end = time.monotonic() + 60
    while not (store / "checkpoints").exists() or not any((store / "checkpoints").iterdir()):
        assert time.monotonic() < end
        time.sleep(0.02)
    for p in _workers_on(store):  # behind a Windows venv launcher: the launcher and the worker
        p.kill()  # SIGKILL; Windows: TerminateProcess
    th.join(60)
    rep = out["rep"]
    assert rep.outcomes == {"f": "failed", "c": "blocked"}
    assert "worker_exited" in rep.records["f"].error.message
    assert rep.blocked_by["c"] == ["f"]


def test_w4_client_timeout_kills_the_worker(token_file, tmp_path):
    store = tmp_path / "w"
    client = WorkerClient.local(token_file, store=store, plugins="_verify_ge_nodes:plugins",
                                env=ENV, timeout_s=2.0)
    sid, spec = _job([NodeSpec("f", V.FoldNode, settings=SLOW)], "f")
    t0 = time.monotonic()
    with pytest.raises(WorkerError) as ei:
        client.submit(sid, spec)
    assert ei.value.code == "timeout"
    assert time.monotonic() - t0 < 2.0 + 8.0  # the bound plus the client's 5 s wait, load
    assert _gone_within(store, 3.0)


def test_w4_cancel_kills_the_worker(token_file, tmp_path):
    store = tmp_path / "w"
    client = WorkerClient.local(token_file, store=store, plugins="_verify_ge_nodes:plugins",
                                env=ENV, timeout_s=120)
    eng = Engine(_remote_graph(), MemoryStore(), model_loader=None, base_seed=5, remote=client)
    cancel = threading.Event()
    threading.Timer(1.5, cancel.set).start()
    rep = eng.run({}, cancel=cancel)
    assert rep.outcomes["f"] == "cancelled"
    assert _gone_within(store, 3.0)


def test_w4_a_cancel_raises_worker_cancelled(token_file, tmp_path):
    store = tmp_path / "w"
    client = WorkerClient.local(token_file, store=store, plugins="_verify_ge_nodes:plugins",
                                env=ENV, timeout_s=120)
    sid, spec = _job([NodeSpec("f", V.FoldNode, settings=SLOW)], "f")
    cancel = threading.Event()
    threading.Timer(1.0, cancel.set).start()
    with pytest.raises(WorkerCancelled):
        client.submit(sid, spec, cancel=cancel)
    assert _gone_within(store, 3.0)


# --- equivalence, provenance, resume -------------------------------------------------------
def test_w5_remote_equals_local_and_provenance_is_complete(token_file, tmp_path):
    store = tmp_path / "w"
    g_local = AnalysisGraph([NodeSpec("f", V.FoldNode, settings=FOLD),
                             NodeSpec("c", V.FoldConsumer, inputs={"fold": "f"})])
    g_remote = AnalysisGraph([
        NodeSpec("f", V.FoldNode, settings=FOLD, remote=True,
                 limits=NodeLimits(cpu_seconds=100.0)),
        NodeSpec("c", V.FoldConsumer, inputs={"fold": "f"}, remote=True)])
    local = Engine(g_local, MemoryStore(), model_loader=None, base_seed=5).run({})
    client = WorkerClient.local(token_file, store=store, plugins="_verify_ge_nodes:plugins",
                                env=ENV, timeout_s=120)
    rem = Engine(g_remote, MemoryStore(), model_loader=None, base_seed=5, remote=client).run({})
    assert rem.outcomes == {"f": "executed", "c": "executed"}
    for n in ("f", "c"):
        assert exact_json(rem.records[n].outputs) == exact_json(local.records[n].outputs)
        assert rem.records[n].key == local.records[n].key
    w = rem.records["f"].warnings
    assert "resource limits are not applied on the remote worker" in w
    note = next(x for x in w if x.startswith("computed by a remote worker: result "))
    rid = note.rsplit(" ", 1)[1]
    raw = (store / "results" / rid[:2] / f"{rid}.json").read_text(encoding="utf-8")
    assert socket.gethostname() not in raw
    prov = json.loads(raw)["provenance"]
    assert set(prov) >= {"class", "fidelity", "node_type", "node_version", "implementation",
                         "solver", "seed", "started_at", "wall_time_s", "worker"}
    assert set(prov["worker"]) >= {"aeroforge", "python", "platform"}
    assert prov["seed"] == rem.records["f"].seed
    assert prov["implementation"] == rem.records["f"].inputs["impl"]["code"]


def test_w5_a_resubmitted_key_resumes_from_the_workers_checkpoint(token_file, tmp_path):
    tok = read_token_file(token_file)
    store = tmp_path / "w"
    sid, spec = _job([NodeSpec("f", V.FoldNode, settings=SLOW)], "f")
    proc = subprocess.Popen(_cmd(token_file, store), stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=ENV)
    proc.stdin.write(_hello(tok) + _line({"op": "run", "spec_id": sid, "spec": spec}))
    proc.stdin.flush()
    ck = store / "checkpoints" / f"{spec['key']}.json"
    end = time.monotonic() + 60
    while not (ck.exists() and json.loads(ck.read_text() or "{}").get("seq", 0) >= 3):
        assert time.monotonic() < end
        time.sleep(0.02)
    proc.kill()
    proc.wait()
    _rc, out, err = _serve(token_file, store, _hello(tok) + _line(
        {"op": "run", "spec_id": sid, "spec": spec}))
    res = json.loads(out.splitlines()[1])["result"]
    assert res["status"] == "ok", err
    assert res["warnings"][0].startswith("resumed from checkpoint")
    local = Engine(AnalysisGraph([NodeSpec("f", V.FoldNode, settings=SLOW)]), MemoryStore(),
                   model_loader=None, base_seed=5).run({})
    assert exact_json(res["outputs"]) == exact_json(local.records["f"].outputs)
    assert not ck.exists()


# --- every documented refusal code; nothing runs -------------------------------------------
def _in_process_worker(tmp_path, plugins=None):
    tok = "t" * 43
    w = Worker(tok, plugins or V.plugins(), tmp_path / "w")
    assert w.handle({"op": "hello", "protocol": PROTOCOL, "token": tok})["ok"]
    return w


def _run(w, sid, spec):
    return w.handle({"op": "run", "spec_id": sid, "spec": spec})


def _code(r):
    return None if r["ok"] else r["error"]["code"]


def test_w6_refusal_codes(tmp_path):
    w = _in_process_worker(tmp_path)
    sid, spec = _fold_job()
    cases = {}
    s = copy.deepcopy(spec)
    s["node"] = "edited-after-the-id"
    cases["spec_digest_mismatch"] = (sid, s)
    s = copy.deepcopy(spec)
    s["key_doc"]["settings"]["n"] = 31  # key no longer the key of key_doc
    cases["key_mismatch"] = _rekey_spec_only(s)
    s = copy.deepcopy(spec)
    s["key_doc"]["schema"] = "aeroforge.graph.key/11"
    cases["key_schema_mismatch"] = _rekey(s)
    s = copy.deepcopy(spec)
    s["key_doc"]["node_type"] = "verify.ge.not_installed"
    cases["unknown_node_type"] = _rekey(s)
    s = copy.deepcopy(spec)
    s["key_doc"]["version"] = "2"
    cases["implementation_mismatch/version"] = _rekey(s)
    s = copy.deepcopy(spec)
    s["key_doc"]["impl"]["code"] = "0" * 64
    cases["implementation_mismatch/digest"] = _rekey(s)
    s = copy.deepcopy(spec)
    s["key_doc"]["solver"] = {"id": "x", "version": "1"}
    cases["solver_mismatch/unused"] = _rekey(s)
    for label, (i, s) in cases.items():
        assert _code(_run(w, i, s)) == label.split("/")[0], label
    assert _results(tmp_path / "w") == []


def _rekey_spec_only(spec):
    return _spec_id(spec), spec


def test_w6_upstream_refusals(tmp_path):
    w = _in_process_worker(tmp_path)
    nodes = [NodeSpec("f", V.FoldNode, settings=FOLD),
             NodeSpec("c", V.FoldConsumer, inputs={"fold": "f"})]
    local = Engine(AnalysisGraph(nodes), MemoryStore(), model_loader=None, base_seed=5).run({})
    outs = {"f": local.records["f"].outputs}
    sid, spec = _job(nodes, "c", outputs=outs)
    r = _run(w, sid, spec)
    assert r["ok"] and r["result"]["status"] == "ok"
    assert r["result"]["outputs"] == local.records["c"].outputs
    n_ok = len(_results(tmp_path / "w"))
    bad = []
    s = copy.deepcopy(spec)
    s["upstream"] = {}
    bad.append(s)
    s = copy.deepcopy(spec)
    s["upstream"]["extra"] = s["upstream"]["fold"]
    bad.append(s)
    s = copy.deepcopy(spec)
    s["upstream"]["fold"]["key"] = "0" * 64
    bad.append(s)
    s = copy.deepcopy(spec)
    s["upstream"]["fold"]["outputs"]["s"] = "not a number"
    bad.append(s)
    s = copy.deepcopy(spec)
    s["upstream"]["fold"]["outputs"]["extra"] = 1.0
    bad.append(s)
    s = copy.deepcopy(spec)
    del s["upstream"]["fold"]["outputs"]["arr"]
    bad.append(s)
    for s in bad:
        assert _code(_run(w, _spec_id(s), s)) == "invalid_spec"
    assert len(_results(tmp_path / "w")) == n_ok


@pytest.mark.parametrize(("worker_plugins", "expect"), [
    ("plugins", None), ("plugins_other_solver", "solver_mismatch"),
    ("plugins_no_solver", "solver_mismatch")])
def test_w6_solver_identity_is_checked(tmp_path, worker_plugins, expect):
    """``solver_mismatch`` when the worker's resolver lacks the capability, or resolves
    another identity than the key's."""
    sid, spec = _job([NodeSpec("s", V.SolverNode)], "s", solvers=V.FixedResolver("1"))
    assert spec["key_doc"]["solver"] == {"id": "verify-solver", "version": "1"}
    w = _in_process_worker(tmp_path, getattr(V, worker_plugins)())
    r = _run(w, sid, spec)
    assert _code(r) == expect
    assert (len(_results(tmp_path / "w")) == 1) == (expect is None)


def test_w5_node_output_on_stdout_cannot_corrupt_the_protocol(token_file, tmp_path):
    """worker.md: anything the node or a solver writes to standard output goes to standard
    error."""
    tok = read_token_file(token_file)
    sid, spec = _job([NodeSpec("p", V.Printer)], "p")
    rc, out, err = _serve(token_file, tmp_path / "w", _hello(tok) + _line(
        {"op": "run", "spec_id": sid, "spec": spec}))
    assert rc == 0, err
    lines = out.splitlines()
    assert len(lines) == 2, out
    r = json.loads(lines[1])
    assert r["ok"] and r["result"]["outputs"] == {"v": 4.0}
    assert b"forged" in err and b"child stdout line" in err


class _UncFold(V.FoldNode):
    LOCK = threading.Lock()  # no canonical form: uncacheable

    def run(self, ctx):
        assert self.LOCK is not None
        return super().run(ctx)


def test_w5_an_uncacheable_node_is_never_sent_to_a_worker(token_file, tmp_path):
    store = tmp_path / "w"
    client = WorkerClient.local(token_file, store=store, plugins="_verify_ge_nodes:plugins",
                                env=ENV, timeout_s=60)
    eng = Engine(AnalysisGraph([NodeSpec("u", _UncFold, settings=FOLD, remote=True)]),
                 MemoryStore(), model_loader=None, base_seed=5, remote=client)
    rep = eng.run({})
    assert rep.outcomes["u"] == "failed"
    assert "uncacheable" in rep.records["u"].error.message
    assert _results(store) == [] and _workers_on(store) == []
