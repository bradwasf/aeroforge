"""Result store: analysis results addressed by their input hash (graph cache key).

Layout under ``<project>/results/``::

    <kk>/<key>.json          successful result envelopes (write-once)
    failures/<key>.json      latest failure record for a key (overwritten on retry)
    refs/<name>.json         small mutable documents (e.g. last key per graph node)

Envelope: ``{"key", "content_sha256", "record"}`` where ``content_sha256`` is the SHA-256 of
the canonical JSON of ``record``; it is verified on every read. Keys must be 64 lowercase hex
characters (SHA-256), which also rules out path traversal.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from aeroforge.model.canonical import canonical_json, sha256_hex
from aeroforge.project.fsutil import ProjectLock, atomic_write, write_once

__all__ = ["CorruptResultError", "ResultStore"]

_KEY = re.compile(r"^[0-9a-f]{64}$")
_REF = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-]{0,127}$")


class CorruptResultError(RuntimeError):
    """A stored record does not match its recorded content hash."""


class ResultStore:
    """Filesystem result store (safe for concurrent writers: writes are atomic and successful
    results are write-once; identical keys imply identical inputs)."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)

    @staticmethod
    def _check_key(key: str) -> str:
        if not _KEY.match(key):
            raise ValueError(f"invalid result key {key!r}")
        return key

    def _path(self, key: str) -> Path:
        self._check_key(key)
        return self.root / key[:2] / f"{key}.json"

    def _envelope(self, key: str, record: dict[str, Any]) -> bytes:
        env = {"key": key, "content_sha256": sha256_hex(record), "record": record}
        return canonical_json(env).encode("utf-8")

    def _read(self, path: Path, key: str) -> dict[str, Any] | None:
        try:
            env = json.loads(path.read_bytes())
        except FileNotFoundError:
            return None
        rec = env.get("record")
        if env.get("key") != key or sha256_hex(rec) != env.get("content_sha256"):
            raise CorruptResultError(f"result {path} failed its integrity check")
        return rec

    def put(self, key: str, record: dict[str, Any]) -> bool:
        """Store a successful result; returns False if one already exists for ``key`` (the
        first stored record wins — same key means same inputs)."""
        path = self._path(key)
        if path.exists():
            return False
        try:
            return write_once(path, self._envelope(key, record))
        except ValueError:  # a concurrent writer stored a (differently timed) record first
            return False

    def get(self, key: str) -> dict[str, Any] | None:
        return self._read(self._path(key), key)

    def __contains__(self, key: str) -> bool:
        return self._path(key).exists()

    def put_failure(self, key: str, record: dict[str, Any]) -> None:
        self._check_key(key)
        atomic_write(self.root / "failures" / f"{key}.json", self._envelope(key, record))

    def get_failure(self, key: str) -> dict[str, Any] | None:
        self._check_key(key)
        return self._read(self.root / "failures" / f"{key}.json", key)

    def set_ref(self, name: str, doc: dict[str, Any]) -> None:
        if not _REF.match(name):
            raise ValueError(f"invalid ref name {name!r}")
        atomic_write(self.root / "refs" / f"{name}.json", canonical_json(doc).encode("utf-8"))

    def update_ref(
        self, name: str, fn: Callable[[dict[str, Any] | None], dict[str, Any]]
    ) -> dict[str, Any]:
        """Read-modify-write a ref under an exclusive lock (threads and processes)."""
        if not _REF.match(name):
            raise ValueError(f"invalid ref name {name!r}")
        self.root.mkdir(parents=True, exist_ok=True)
        with ProjectLock(self.root)():
            doc = fn(self.get_ref(name))
            self.set_ref(name, doc)
            return doc

    def get_ref(self, name: str) -> dict[str, Any] | None:
        if not _REF.match(name):
            raise ValueError(f"invalid ref name {name!r}")
        try:
            return json.loads((self.root / "refs" / f"{name}.json").read_bytes())
        except FileNotFoundError:
            return None
