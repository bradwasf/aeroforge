"""Result store: analysis results addressed by their input hash (graph cache key).

Layout under ``<project>/results/``::

    <kk>/<key>.json          successful result envelopes (write-once)
    failures/<key>.json      latest failure record for a key (overwritten on retry)
    refs/<name>.json         small mutable documents (e.g. last key per graph node)

Envelope: ``{"key", "content_sha256", "record"}``, written in the exact JSON form
(:func:`aeroforge.model.canonical.exact_json`): object keys in insertion order and ``-0.0``
kept, so a stored analysis output is read back with the key order and float bits it was
produced with (R5-3). ``content_sha256`` is the SHA-256 of the exact JSON of ``record``, so
reordering keys or flipping the sign of a zero is detected like any other edit. A record whose
keys are sorted at every level (every record written before fix round 5) has the same exact
and canonical text, so older records still verify.

Every read checks, against the key asked for: the envelope ``key``, the record's own ``key``
field when the record has one (graph records always do; it lies inside the hashed content),
and ``content_sha256``. A record copied over another key's file with only the envelope
``key`` edited is therefore rejected (R5-4). Keys must be 64 lowercase hex characters
(SHA-256), which also rules out path traversal.

Nesting is bounded explicitly: an envelope nested deeper than :data:`MAX_DEPTH` arrays and
objects is refused when stored and reported as :class:`CorruptResultError` when read, before
it is parsed (R7-7: the parser would otherwise exhaust the interpreter's recursion limit).

Concurrency: writers replace files atomically (``atomic_write``) and readers take no lock. On
Windows a read that meets a concurrent replace of the same file (refs, failure records), and a
replace or delete that meets a reader, can fail with a sharing violation for as long as the
other side's open lasts. Every read, replace and delete here waits that out (``read_shared``,
``atomic_write``, ``unlink_shared`` in :mod:`aeroforge.project.fsutil`; #163), so a read
returns the complete old or the complete new file, and a conflict that outlasts the retry
budget raises ``SharingTimeoutError`` rather than returning nothing.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from aeroforge.model.canonical import canonical_json, exact_json
from aeroforge.project.fsutil import (
    ProjectLock,
    atomic_write,
    read_shared,
    unlink_shared,
    write_once,
)

__all__ = ["CorruptResultError", "ResultStore"]

_KEY = re.compile(r"^[0-9a-f]{64}$")
#: Deepest nesting of arrays and objects a stored envelope may have (the record sits one
#: level below the envelope). Far above any analysis output, and far enough below the
#: interpreter's default recursion limit (1000) for parsing and hashing.
MAX_DEPTH = 200
_STRING = re.compile(rb'"[^"\\]*(?:\\.[^"\\]*)*"', re.DOTALL)
_NOT_BRACKETS = bytes(range(256)).translate(None, b"[]{}")
_AS_SQUARE = bytes.maketrans(b"{}", b"[]")
_REF = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-]{0,127}$")


def _refuse_constant(token: str) -> Any:
    raise ValueError(f"non-finite number {token} in a stored record")


def _too_deep(raw: bytes, limit: int = MAX_DEPTH) -> bool:
    """True if the JSON text ``raw`` nests arrays and objects deeper than ``limit``. Strings
    and everything but brackets are removed, then each pass deletes every empty pair
    ``[]``/``{}`` (the innermost level: one level per pass, so the number of passes is the
    depth). Text whose brackets do not balance stops early and is left to the parser, which
    rejects it."""
    if raw.count(b"[") + raw.count(b"{") <= limit:
        return False
    rest = _STRING.sub(b"", raw).translate(_AS_SQUARE, _NOT_BRACKETS)
    for _ in range(limit):
        if not rest:
            return False
        nxt = rest.replace(b"[]", b"")
        if nxt == rest:
            return False  # unbalanced: not valid JSON (json.loads reports it)
        rest = nxt
    return bool(rest)


def _content_sha256(record: Any) -> str:
    """SHA-256 of the exact JSON of ``record`` (key order and the sign of zero included)."""
    return hashlib.sha256(exact_json(record).encode("utf-8")).hexdigest()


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
        env = {"key": key, "content_sha256": _content_sha256(record), "record": record}
        raw = exact_json(env).encode("utf-8")
        if _too_deep(raw):
            raise ValueError(f"record nests deeper than {MAX_DEPTH - 1} levels; not stored")
        return raw

    def _read(self, path: Path, key: str) -> dict[str, Any] | None:
        try:
            raw = read_shared(path)
        except FileNotFoundError:
            return None
        if _too_deep(raw):  # R7-7: never stored (``_envelope``), so the file was altered
            raise CorruptResultError(f"result {path} nests deeper than {MAX_DEPTH} levels")
        try:
            # a stored record never holds NaN or infinity (exact_json refuses them), so the
            # tokens ``NaN``, ``Infinity`` and ``-Infinity`` mean the file was altered (R6-6)
            env = json.loads(raw, parse_constant=_refuse_constant)
        except (ValueError, RecursionError) as e:
            raise CorruptResultError(f"result {path} is not valid JSON: {e}") from e
        rec = env.get("record") if isinstance(env, dict) else None
        try:
            digest = _content_sha256(rec) if isinstance(rec, dict) else None
        except (TypeError, ValueError, RecursionError) as e:  # not in the stored form
            raise CorruptResultError(f"result {path} failed its integrity check: {e}") from e
        if (
            digest is None
            or env.get("key") != key
            or ("key" in rec and rec["key"] != key)
            or digest != env.get("content_sha256")
        ):
            raise CorruptResultError(f"result {path} failed its integrity check for key {key}")
        return rec

    def put(self, key: str, record: dict[str, Any]) -> bool:
        """Store a successful result; returns False if one already exists for ``key`` (the
        first stored record wins — same key means same inputs)."""
        path = self._path(key)
        if path.exists():
            return False
        data = self._envelope(key, record)  # ValueError: not storable (too deep, NaN, ...)
        try:
            return write_once(path, data)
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

    def delete_ref(self, name: str) -> None:
        """Remove a ref (no error if it does not exist)."""
        if not _REF.match(name):
            raise ValueError(f"invalid ref name {name!r}")
        unlink_shared(self.root / "refs" / f"{name}.json", missing_ok=True)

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
            return json.loads(read_shared(self.root / "refs" / f"{name}.json"))
        except FileNotFoundError:
            return None
