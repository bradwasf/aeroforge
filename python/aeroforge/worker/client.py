"""The client side of ``aeroforge.worker/1``: start a worker command, authenticate, submit a
job spec, and accept the result only if its content id and MAC verify.

The command is any argv that runs ``aeroforge-worker serve-stdio``: locally
``[sys.executable, "-m", "aeroforge.worker", "serve-stdio", ...]``
(:meth:`WorkerClient.local`), remotely ``["ssh", "-T", "user@host", "aeroforge-worker",
"serve-stdio"]``: SSH authenticates the machine and user and encrypts the channel. One
worker process per job; cancelling kills it (for SSH, the local ``ssh`` process, which closes
the channel).
"""

from __future__ import annotations

import os
import queue
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from aeroforge.portable.limits import kill_tree, process_ended, process_started
from aeroforge.worker.protocol import (
    JOB_SCHEMA,
    MAX_LINE_BYTES,
    PROTOCOL,
    RESULT_SCHEMA,
    content_id,
    decode_line,
    encode_line,
    verify_mac,
)

__all__ = ["WorkerCancelled", "WorkerClient", "WorkerError", "WorkerIntegrityError",
           "build_job_spec", "read_token_file"]


class WorkerError(RuntimeError):
    """The worker refused the job (``code``) or could not be reached."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code


class WorkerIntegrityError(WorkerError):
    """A result whose content id, MAC, spec id or key does not verify: never used."""

    def __init__(self, message: str) -> None:
        super().__init__("integrity", message)


class WorkerCancelled(WorkerError):
    def __init__(self) -> None:
        super().__init__("cancelled", "the job was cancelled and the worker stopped")


def read_token_file(path: Path | str) -> str:
    """The token in an owner-only token file: ``PermissionError`` if group or other users can
    access it (POSIX mode bits), or, on Windows, if its DACL lets any account but you, the
    file's owner, SYSTEM and Administrators access it (#215)."""
    p = Path(path)
    if os.name == "nt":
        from aeroforge.portable.winacl import check_private_fd

        fd = os.open(p, os.O_RDONLY | getattr(os, "O_BINARY", 0))
        with os.fdopen(fd, "rb") as fh:
            check_private_fd(fh.fileno(), str(p))
            tok = fh.read().decode("ascii").strip()
    else:
        if p.stat().st_mode & 0o077:
            raise PermissionError(f"{p} is readable by other users; it must be mode 0600")
        tok = p.read_text(encoding="ascii").strip()
    if not tok:
        raise ValueError(f"{p} holds no token")
    return tok


def build_job_spec(key: str, key_doc: dict[str, Any], upstream: dict[str, Any], *,
                   node: str | None = None, solver_preference: str | None = None
                   ) -> tuple[str, dict[str, Any]]:
    """``(spec_id, spec)`` for a graph node: its cache ``key`` and key document, and for each
    upstream role ``{"node_type", "key", "outputs"}``."""
    spec = {"schema": JOB_SCHEMA, "node": node, "key": key, "key_doc": key_doc,
            "upstream": upstream, "solver_preference": solver_preference}
    return content_id(spec), spec


class WorkerClient:
    """Runs job specs on a worker started by ``command``.

    Parameters
    ----------
    command
        argv of ``aeroforge-worker serve-stdio`` (directly or through ``ssh -T``).
    token
        The worker's token (:func:`read_token_file`).
    timeout_s
        Wall-clock limit of one job, start-up included [s]; ``None``: none.
    """

    def __init__(self, command: Sequence[str], token: str, *, timeout_s: float | None = None,
                 env: dict[str, str] | None = None) -> None:
        self.command = [os.fspath(c) for c in command]
        self._token = token
        self.timeout_s = timeout_s
        self.env = env

    @classmethod
    def local(cls, token_file: Path | str, *, store: Path | str | None = None,
              plugins: str | None = None, **kw: Any) -> WorkerClient:
        """A worker run as a local child process of this Python."""
        cmd = [sys.executable, "-m", "aeroforge.worker", "serve-stdio",
               "--token-file", os.fspath(token_file)]
        if store is not None:
            cmd += ["--store", os.fspath(store)]
        if plugins is not None:
            cmd += ["--plugins", plugins]
        return cls(cmd, read_token_file(token_file), **kw)

    def submit(self, spec_id: str, spec: dict[str, Any],
               cancel: threading.Event | None = None) -> dict[str, Any]:
        """Run one job; returns the verified response ``{"result_id", "result", "mac"}``.

        Raises :class:`WorkerError` (refusal), :class:`WorkerIntegrityError` (a result that
        does not verify) or :class:`WorkerCancelled`.
        """
        with tempfile.TemporaryFile() as err:
            proc = subprocess.Popen(self.command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    stderr=err, env=self.env)
            # the supervised server's reaper kills it if the server itself is killed (#120)
            process_started(proc.pid)
            lines: queue.Queue[bytes] = queue.Queue()
            assert proc.stdout is not None and proc.stdin is not None
            out = proc.stdout

            def reader() -> None:
                while True:
                    ln = out.readline(MAX_LINE_BYTES + 1)
                    lines.put(ln)
                    if not ln:
                        return

            threading.Thread(target=reader, daemon=True, name="aeroforge-worker-io").start()
            deadline = None if self.timeout_s is None else time.monotonic() + self.timeout_s
            try:
                hello = self._call(proc, lines, {"op": "hello", "protocol": PROTOCOL,
                                                 "token": self._token}, cancel, deadline, err)
                if not hello.get("ok"):
                    e = hello.get("error") or {}
                    raise WorkerError(str(e.get("code")), str(e.get("message")))
                resp = self._call(proc, lines, {"op": "run", "spec_id": spec_id, "spec": spec},
                                  cancel, deadline, err)
                try:
                    proc.stdin.write(encode_line({"op": "bye"}))
                    proc.stdin.close()
                except OSError:
                    pass
            finally:
                if proc.poll() is None:
                    try:
                        proc.wait(5)
                    except subprocess.TimeoutExpired:
                        kill_tree(proc.pid)
                        proc.wait()
                process_ended(proc.pid)
        if not resp.get("ok"):
            e = resp.get("error") or {}
            raise WorkerError(str(e.get("code")), str(e.get("message")))
        return self.verify(spec_id, spec, resp)

    def verify(self, spec_id: str, spec: dict[str, Any], resp: dict[str, Any]) -> dict[str, Any]:
        """Check a ``run``/``get`` response; returns it unchanged if it verifies."""
        rid, result = resp.get("result_id"), resp.get("result")
        if not (isinstance(rid, str) and isinstance(result, dict)):
            raise WorkerIntegrityError("response holds no result")
        if content_id(result) != rid:
            raise WorkerIntegrityError("result_id is not the SHA-256 of the result")
        if not verify_mac(self._token, rid, resp.get("mac")):
            raise WorkerIntegrityError("the result's MAC does not verify with the worker token")
        if result.get("schema") != RESULT_SCHEMA or result.get("spec_id") != spec_id \
                or result.get("key") != spec.get("key"):
            raise WorkerIntegrityError("the result is not the result of this spec")
        return resp

    def _call(self, proc: subprocess.Popen[bytes], lines: queue.Queue[bytes],
              msg: dict[str, Any], cancel: threading.Event | None, deadline: float | None,
              err: Any) -> dict[str, Any]:
        assert proc.stdin is not None
        try:
            proc.stdin.write(encode_line(msg))
            proc.stdin.flush()
        except OSError:
            pass  # the worker exited; its last words (if any) are still read below
        while True:
            if cancel is not None and cancel.is_set():
                kill_tree(proc.pid)
                raise WorkerCancelled()
            if deadline is not None and time.monotonic() > deadline:
                kill_tree(proc.pid)
                raise WorkerError("timeout", f"no answer within {self.timeout_s} s")
            try:
                line = lines.get(timeout=0.05)
            except queue.Empty:
                continue
            if not line:
                proc.wait()
                err.seek(0)
                tail = err.read()[-2000:].decode("utf-8", "replace")
                raise WorkerError("worker_exited",
                                  f"the worker exited with status {proc.returncode}: {tail}")
            try:
                return decode_line(line)
            except ValueError as e:
                raise WorkerIntegrityError(f"unreadable message from the worker: {e}") from None
