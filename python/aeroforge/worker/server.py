"""The worker side of ``aeroforge.worker/1``: verify a content-addressed job spec, run the
analysis node it names, return a content-addressed result with provenance.

Checks, in order, each refused with a typed error code and nothing run:

1. ``hello`` with the right token first (``unauthorized``; the worker then exits);
2. ``spec_id`` is the content id of ``spec`` (``spec_digest_mismatch``);
3. ``key`` is the graph cache key of ``key_doc`` and the key schema is this AeroForge's
   (``key_mismatch``, ``key_schema_mismatch``);
4. the node type is installed here, at the same version, and its implementation digest
   equals the one in the key (``unknown_node_type``, ``implementation_mismatch``): the worker
   never runs other code under a key, and never imports code named by the client;
5. the solver the worker would use is the one in the key (``solver_mismatch``);
6. the upstream inputs are exactly the key's ``needs`` with the same keys, and their outputs
   validate as the upstream node types' outputs (``invalid_spec``).

The node runs in the worker process with the engine's own execution path
(:func:`aeroforge.graph.engine._execute_payload`), with checkpoints kept in the worker's
store (resumed if the same key is submitted again). Anything the node or a solver writes to
standard output goes to standard error, so it cannot corrupt the protocol.
"""

from __future__ import annotations

import os
import platform
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import IO, Any

from aeroforge.graph.checkpoint import CheckpointError, verify_doc
from aeroforge.graph.engine import (
    KEY_SCHEMA,
    _execute_payload,
    _Payload,
    _WorkdirFactory,
    restore_outputs,
)
from aeroforge.graph.node import (
    SolverUnavailableError,
    identity_after_lazy_links,
    implementation_identity,
)
from aeroforge.model.canonical import exact_json, sha256_hex
from aeroforge.project.fsutil import atomic_write, read_shared, write_once
from aeroforge.worker.protocol import (
    JOB_SCHEMA,
    MAX_LINE_BYTES,
    PROTOCOL,
    RESULT_SCHEMA,
    content_id,
    decode_line,
    encode_line,
    result_mac,
)

__all__ = ["Worker", "WorkerRefusal", "serve_stdio"]


class WorkerRefusal(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _is_hex64(v: Any) -> bool:
    return isinstance(v, str) and len(v) == 64 and all(c in "0123456789abcdef" for c in v)


def _check_shapes(spec: dict[str, Any], kd: dict[str, Any]) -> None:
    """Refuse (``invalid_spec``) a spec whose fields do not have the types the engine
    writes, before any of them is used: a malformed spec from an authenticated client gets
    a typed refusal, never a crash of the worker."""
    def need(ok: bool, what: str) -> None:
        if not ok:
            raise WorkerRefusal("invalid_spec", what)

    impl = kd.get("impl")
    need(isinstance(impl, dict), "key_doc impl must be an object")
    need(isinstance(kd.get("node_type"), str), "key_doc node_type must be a string")
    need(isinstance(kd.get("version"), str), "key_doc version must be a string")
    need(isinstance(kd.get("settings"), dict), "key_doc settings must be an object")
    need(isinstance(kd.get("reads"), dict), "key_doc reads must be an object")
    needs = kd.get("needs")
    need(isinstance(needs, dict) and all(isinstance(r, str) and _is_hex64(k)
                                         for r, k in needs.items()),
         "key_doc needs must map role names to cache keys")
    seed = kd.get("seed")
    need(seed is None or (isinstance(seed, int) and not isinstance(seed, bool)),
         "key_doc seed must be an integer or null")
    need(kd.get("solver") is None or isinstance(kd.get("solver"), dict),
         "key_doc solver must be an object or null")
    up = spec.get("upstream")
    need(isinstance(up, dict) and all(isinstance(u, dict) and isinstance(u.get("outputs"), dict)
                                      for u in up.values()),
         "upstream must map roles to objects with outputs")
    need(spec.get("node") is None or isinstance(spec.get("node"), str),
         "node must be a string or null")
    need(spec.get("solver_preference") is None or isinstance(spec.get("solver_preference"), str),
         "solver_preference must be a string or null")


def _aeroforge_version() -> str:
    try:
        from importlib.metadata import version

        return version("aeroforge")
    except Exception:  # pragma: no cover - not installed as a distribution
        return "unknown"


class Worker:
    """Executes job specs against this installation's node types and solvers.

    Parameters
    ----------
    token
        The worker's token (from its owner-only token file).
    plugins
        Node-type registry and solver catalog (:func:`aeroforge.service.plugins.discover`).
    store
        Directory for content-addressed results, checkpoints and scratch work.
    """

    def __init__(self, token: str, plugins: Any, store: Path) -> None:
        if not token:
            raise ValueError("empty worker token")
        self._token = token
        self.plugins = plugins
        self.store = Path(store)
        self.authenticated = False

    # --- protocol ------------------------------------------------------------------------
    def handle(self, msg: dict[str, Any]) -> dict[str, Any]:
        op = msg.get("op")
        try:
            if op == "hello":
                return self._hello(msg)
            if not self.authenticated:
                raise WorkerRefusal("unauthorized", "say hello with the worker token first")
            if op == "run":
                return self._run(msg)
            if op == "get":
                return self._get(msg)
            raise WorkerRefusal("unknown_op", f"unknown operation {op!r}")
        except WorkerRefusal as e:
            return {"ok": False, "error": {"code": e.code, "message": str(e)}}

    def _hello(self, msg: dict[str, Any]) -> dict[str, Any]:
        import hmac

        tok = msg.get("token")
        if msg.get("protocol") != PROTOCOL:
            raise WorkerRefusal("protocol_mismatch", f"this worker speaks {PROTOCOL}")
        # A token is ASCII (hex); anything else, a lone surrogate included, is wrong.
        if not (isinstance(tok, str) and tok.isascii()
                and hmac.compare_digest(tok.encode(), self._token.encode())):
            raise WorkerRefusal("unauthorized", "wrong or missing worker token")
        self.authenticated = True
        return {"ok": True, "worker": {"protocol": PROTOCOL, "aeroforge": _aeroforge_version(),
                                       "python": platform.python_version(),
                                       "platform": sys.platform, "key_schema": KEY_SCHEMA}}

    # --- run ------------------------------------------------------------------------------
    def _run(self, msg: dict[str, Any]) -> dict[str, Any]:
        spec, spec_id = msg.get("spec"), msg.get("spec_id")
        if not isinstance(spec, dict) or not isinstance(spec_id, str):
            raise WorkerRefusal("invalid_spec", "need spec (object) and spec_id (string)")
        try:
            spec_digest = content_id(spec)
        except RecursionError:
            raise WorkerRefusal("invalid_spec", "the spec is nested too deeply") from None
        except (ValueError, UnicodeError):
            raise WorkerRefusal("invalid_spec", "the spec cannot be written as exact JSON "
                                "(a lone surrogate in a string)") from None
        if spec_digest != spec_id:
            raise WorkerRefusal("spec_digest_mismatch", "spec_id is not the SHA-256 of the spec")
        if spec.get("schema") != JOB_SCHEMA:
            raise WorkerRefusal("invalid_spec", f"spec schema must be {JOB_SCHEMA}")
        key, kd = spec.get("key"), spec.get("key_doc")
        if not (isinstance(kd, dict) and isinstance(key, str)):
            raise WorkerRefusal("invalid_spec", "need key and key_doc")
        if sha256_hex(kd) != key:
            raise WorkerRefusal("key_mismatch", "key is not the cache key of key_doc")
        if kd.get("schema") != KEY_SCHEMA:
            raise WorkerRefusal("key_schema_mismatch",
                                f"key schema {kd.get('schema')!r}; this worker uses {KEY_SCHEMA}")
        _check_shapes(spec, kd)
        cls = self.plugins.node_types.get(kd.get("node_type"))
        if cls is None:
            raise WorkerRefusal("unknown_node_type",
                                f"node type {kd.get('node_type')!r} is not installed here")
        want = (kd.get("impl") or {}).get("code")
        refusal = WorkerRefusal("implementation_mismatch",
                                f"{cls.type_id}: the code installed here is not the code the key "
                                "was computed for (version or implementation digest differs)")
        if cls.version != kd.get("version") or not isinstance(want, str):
            raise refusal  # before anything is loaded for the identity below
        # installed submodules the client had not imported are keyed here the same way
        assumed = (kd.get("impl") or {}).get("not_imported", [])
        if not (isinstance(assumed, list) and len(assumed) <= 1024
                and all(isinstance(n, str) for n in assumed)):
            raise WorkerRefusal("invalid_spec", "key_doc impl.not_imported must be a list of "
                                "module names")
        # a submodule the client had loaded and this process has not (``lazy_links``) is
        # loaded before comparing: the node's code is about to run here
        impl = identity_after_lazy_links(
            cls, implementation_identity(cls, not_imported=assumed), want, assumed)
        if impl.get("code") is None or impl["code"] != want:
            raise refusal
        solver = None
        if cls.solver is not None:
            resolver = self.plugins.solvers.resolver()
            try:
                if resolver is None:
                    raise SolverUnavailableError("no solver resolver here")
                solver = resolver.resolve(cls.solver, spec.get("solver_preference"))
            except SolverUnavailableError as e:
                raise WorkerRefusal("solver_mismatch", f"solver unavailable here: {e}") from None
            have = {"id": solver.identity.id, "version": solver.identity.version}
            if kd.get("solver") != have:
                raise WorkerRefusal("solver_mismatch",
                                    f"the key names solver {kd.get('solver')}, this worker has {have}")
        elif kd.get("solver") is not None:
            raise WorkerRefusal("solver_mismatch", "the key names a solver the node does not use")
        upstream = self._upstream(spec.get("upstream"), kd)
        settings = kd["settings"]
        if cls.settings_model is not None:
            try:
                cls.settings_model.model_validate(settings)
            except ValueError as e:
                raise WorkerRefusal("invalid_spec", f"settings do not validate: {e}") from None
        name = spec.get("node") if isinstance(spec.get("node"), str) else cls.type_id
        resume = self._load_checkpoint(key)
        payload = _Payload(node=cls, name=name, settings=settings, reads=kd["reads"],
                           upstream=upstream, seed=kd.get("seed"), solver=solver,
                           workdir=_WorkdirFactory(self.store / "runs", "job"), key=key,
                           resume=resume)
        started = datetime.now(UTC).isoformat(timespec="microseconds")
        t0 = time.monotonic()
        try:
            out, warnings, validity, accuracy = _execute_payload(
                payload, None, None, lambda doc: self._save_checkpoint(key, doc))
            status, error = "ok", None
            self._ckpt_path(key).unlink(missing_ok=True)
        except Exception as e:  # the node failed: a (content-addressed) failure result
            out, warnings, validity, accuracy = None, [], [], {}
            status, error = "failed", {"type": type(e).__name__, "message": str(e)}
        if resume is not None:
            warnings = [f"resumed from checkpoint {resume[0]}", *warnings]
        result = {
            "schema": RESULT_SCHEMA, "spec_id": spec_id, "key": key, "status": status,
            "outputs": out, "warnings": warnings, "validity": validity, "accuracy": accuracy,
            "error": error,
            "provenance": {
                "class": cls.provenance, "fidelity": cls.fidelity, "node_type": cls.type_id,
                "node_version": cls.version, "implementation": impl["code"],
                "solver": kd.get("solver"), "seed": kd.get("seed"),
                "started_at": started, "wall_time_s": time.monotonic() - t0,
                "worker": {"aeroforge": _aeroforge_version(),
                           "python": platform.python_version(), "platform": sys.platform},
            },
        }
        rid = content_id(result)
        self._put(rid, result)
        return {"ok": True, "result_id": rid, "result": result,
                "mac": result_mac(self._token, rid)}

    def _upstream(self, up: Any, kd: dict[str, Any]) -> dict[str, Any]:
        needs = kd.get("needs") or {}
        if not isinstance(up, dict) or set(up) != set(needs):
            raise WorkerRefusal("invalid_spec", "upstream roles must be exactly the key's needs")
        out = {}
        for role, u in up.items():
            if not isinstance(u, dict) or u.get("key") != needs[role]:
                raise WorkerRefusal("invalid_spec", f"upstream {role!r}: key differs from the key's needs")
            ucls = self.plugins.node_types.get(u.get("node_type"))
            if ucls is None:
                raise WorkerRefusal("unknown_node_type",
                                    f"upstream node type {u.get('node_type')!r} is not installed here")
            try:
                out[role] = restore_outputs(ucls.produces, u["outputs"])
            except (ValueError, TypeError) as e:
                raise WorkerRefusal("invalid_spec", f"upstream {role!r} outputs: {e}") from None
        return out

    # --- store ----------------------------------------------------------------------------
    def _result_path(self, rid: str) -> Path:
        if not (len(rid) == 64 and all(c in "0123456789abcdef" for c in rid)):
            raise WorkerRefusal("invalid_request", "result ids are 64 lowercase hex digits")
        return self.store / "results" / rid[:2] / f"{rid}.json"

    def _put(self, rid: str, result: dict[str, Any]) -> None:
        p = self._result_path(rid)
        p.parent.mkdir(parents=True, exist_ok=True)
        write_once(p, exact_json(result).encode("utf-8"))

    def _get(self, msg: dict[str, Any]) -> dict[str, Any]:
        rid = msg.get("result_id")
        if not isinstance(rid, str):
            raise WorkerRefusal("invalid_request", "need result_id")
        p = self._result_path(rid)
        try:
            result = decode_line(read_shared(p))
        except FileNotFoundError:
            raise WorkerRefusal("not_found", f"no result {rid}") from None
        if content_id(result) != rid:
            raise WorkerRefusal("corrupt_result", f"stored result {rid} fails its content id")
        return {"ok": True, "result_id": rid, "result": result,
                "mac": result_mac(self._token, rid)}

    def _ckpt_path(self, key: str) -> Path:
        return self.store / "checkpoints" / f"{key}.json"

    def _load_checkpoint(self, key: str) -> tuple[int, Any] | None:
        try:
            return verify_doc(decode_line(read_shared(self._ckpt_path(key))), key)
        except (FileNotFoundError, ValueError, CheckpointError):
            return None

    def _save_checkpoint(self, key: str, doc: dict[str, Any]) -> None:
        p = self._ckpt_path(key)
        p.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(p, exact_json(doc).encode("utf-8"))


def serve_stdio(worker: Worker, rfile: IO[bytes] | None = None,
                wfile: IO[bytes] | None = None) -> int:
    """Serve ``worker`` on a line-framed byte stream until EOF or ``bye`` (default: this
    process's stdin/stdout; file descriptor 1 is then pointed at standard error so nothing
    but protocol messages reaches the client). Returns the exit status: 0, or 2 after a
    refused ``hello``, an undecodable line (``bad_message``) or an error while handling a
    message (``internal_error``)."""
    if rfile is None or wfile is None:
        out_fd = os.dup(1)
        os.dup2(2, 1)  # node and solver output (fd 1) now goes to stderr
        sys.stdout = sys.stderr
        rfile = sys.stdin.buffer
        wfile = os.fdopen(out_fd, "wb", buffering=0)
    while True:
        line = rfile.readline(MAX_LINE_BYTES + 1)
        if not line:
            return 0
        try:
            msg = decode_line(line)
        except ValueError as e:
            wfile.write(encode_line({"ok": False, "error": {"code": "bad_message",
                                                            "message": str(e)}}))
            return 2
        if msg.get("op") == "bye":
            return 0
        try:
            resp = worker.handle(msg)
            data = encode_line(resp)
        except Exception as e:  # never a traceback: answer, then end the session
            wfile.write(encode_line({"ok": False, "error": {
                "code": "internal_error",
                "message": ascii(f"{type(e).__name__}: {e}")[:2000]}}))
            wfile.flush()
            return 2
        wfile.write(data)
        wfile.flush()
        if not resp.get("ok") and resp["error"]["code"] in ("unauthorized", "protocol_mismatch"):
            return 2
