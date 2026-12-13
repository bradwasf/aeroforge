"""The single reader and writer of ``<home>/config.json`` (the settings file).

Every component that keeps settings in the file (execution settings, the assistant's
preferences, the agent policy, import limits, UI preferences) goes through :class:`ConfigFile`,
so there is one lock and one write path:

* **One lock for every writer.** An in-process re-entrant lock per resolved file, plus a
  cross-process lock on ``<home>/.config.lock`` (``flock`` on POSIX, ``msvcrt.locking`` on
  Windows, :mod:`aeroforge.portable.locks`), so the server, the CLI and a second window never
  overwrite each other's changes. The lock file is created only by a write (which creates
  ``config.json`` anyway), so reading never makes an empty home look used.
* **Read-modify-write inside the lock.** :meth:`ConfigFile.transaction` re-reads the file
  from disk under the lock, hands the caller a copy of the document to change, and writes
  it once (:func:`~aeroforge.project.fsutil.atomic_write`: temporary file, ``fsync``,
  rename). Sections and keys the caller does not touch, unknown ones included, are kept
  byte-for-byte in value.
* **Stamp-checked reads.** :meth:`ConfigFile.read` re-parses only when the file's
  ``(mtime_ns, size, inode)`` stamp changed, so callers may read on every request and pick
  up a change made by another process (the CLI, or a hand edit) without a restart.
* **Never lose unreadable bytes.** Before a write replaces a file that is not valid JSON, or
  replaces a section that does not validate, :meth:`ConfigFile.keep_invalid_copy` saves the
  current bytes to ``config.json.invalid-<UTC time>`` next to it.

The JSON format is unchanged: an object of sections, written ``indent=2, sort_keys=True``.
"""

from __future__ import annotations

import contextlib
import copy
import hashlib
import json
import os
import threading
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from aeroforge.portable import locks as _locks
from aeroforge.project.fsutil import atomic_write, open_regular

__all__ = ["CONFIG_NAME", "ConfigFile", "ConfigSnapshot"]

CONFIG_NAME = "config.json"
LOCK_NAME = ".config.lock"
_EMPTY_REVISION = "sha256:" + hashlib.sha256(b"").hexdigest()


@dataclass(frozen=True)
class ConfigSnapshot:
    """One read of the file: the parsed document, or why it could not be parsed."""

    doc: dict[str, Any] = field(default_factory=dict)
    """The top-level object (empty when the file is absent or unreadable)."""
    raw: bytes | None = None
    """The bytes read (``None``: no file)."""
    error: str | None = None
    """Why the whole file could not be used (not JSON, not an object, unreadable)."""
    revision: str = _EMPTY_REVISION
    """``sha256:<hex>`` of :attr:`raw` (of no bytes when absent)."""

    def section(self, name: str) -> Any:
        """A copy of section ``name`` (``None`` when absent)."""
        v = self.doc.get(name)
        return copy.deepcopy(v)


_registry_lock = threading.Lock()
_shared: dict[str, tuple[threading.RLock, dict[str, Any]]] = {}
_depth = threading.local()


def _stamp(st: os.stat_result) -> tuple[int, int, int]:
    return (st.st_mtime_ns, st.st_size, st.st_ino)


def _parse(raw: bytes) -> tuple[dict[str, Any], str | None]:
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as e:
        return {}, f"the settings file is not valid JSON ({e})"
    if not isinstance(doc, dict):
        return {}, "the settings file does not hold a JSON object"
    return doc, None


def dumps(doc: dict[str, Any]) -> bytes:
    """The file's canonical text: ``indent=2, sort_keys=True`` and a final newline."""
    return (json.dumps(doc, indent=2, sort_keys=True) + "\n").encode("utf-8")


class ConfigFile:
    """``<home>/config.json``: locked writes and stamp-checked reads (see the module docs).

    Instances for the same file share their lock and read cache, so it does not matter how
    many components construct one."""

    def __init__(self, home: Path | str) -> None:
        self.home = Path(home)
        self.path = self.home / CONFIG_NAME
        key = str(self.home.expanduser().absolute().resolve())
        with _registry_lock:
            entry = _shared.get(key)
            if entry is None:
                entry = _shared[key] = (threading.RLock(), {})
        self._key = key
        self._rlock, self._cache = entry

    # --- reading ----------------------------------------------------------------------
    def read(self) -> ConfigSnapshot:
        """The current document (re-parsed only if the file changed since the last read)."""
        try:
            st = os.stat(self.path)
        except FileNotFoundError:
            snap = ConfigSnapshot()
            self._cache.clear()
            return snap
        except OSError as e:
            return ConfigSnapshot(error=f"the settings file cannot be read ({e.strerror or e})")
        stamp = _stamp(st)
        cached = self._cache.get("snap")
        if cached is not None and self._cache.get("stamp") == stamp:
            return cached  # type: ignore[no-any-return]
        return self._read_now(stamp)

    def _read_now(self, stamp: tuple[int, int, int] | None = None) -> ConfigSnapshot:
        try:
            raw = self.path.read_bytes()
            if stamp is None:
                stamp = _stamp(os.stat(self.path))
        except FileNotFoundError:
            self._cache.clear()
            return ConfigSnapshot()
        except IsADirectoryError:
            return ConfigSnapshot(error="the settings file is a folder, not a file")
        except OSError as e:
            return ConfigSnapshot(error=f"the settings file cannot be read ({e.strerror or e})")
        doc, error = _parse(raw)
        snap = ConfigSnapshot(doc=doc, raw=raw, error=error,
                              revision="sha256:" + hashlib.sha256(raw).hexdigest())
        self._cache["stamp"] = stamp
        self._cache["snap"] = snap
        return snap

    # --- locking ----------------------------------------------------------------------
    @contextlib.contextmanager
    def locked(self) -> Iterator[None]:
        """Exclusive access for a read-modify-write (threads and processes; re-entrant)."""
        with self._rlock:
            depths: dict[str, int] = _depth.__dict__.setdefault("d", {})
            depth = depths.get(self._key, 0)
            fd = None
            flock, wlock = _locks.backends()
            if depth == 0 and (flock is not None or wlock is not None):
                self.home.mkdir(parents=True, exist_ok=True)
                fd = open_regular(self.home / LOCK_NAME, os.O_RDWR | os.O_CREAT, 0o644)
                try:
                    _locks.lock(fd, flock=flock, wlock=wlock)
                except BaseException:
                    os.close(fd)
                    raise
            depths[self._key] = depth + 1
            try:
                yield
            finally:
                depths[self._key] = depth
                if fd is not None:
                    try:
                        _locks.unlock(fd, flock=flock, wlock=wlock)
                    finally:
                        os.close(fd)

    # --- writing ----------------------------------------------------------------------
    @contextlib.contextmanager
    def transaction(self) -> Iterator[_Txn]:
        """Lock, re-read from disk, let the caller change ``txn.doc``, write it once.

        Nothing is written if the caller leaves the document unchanged or raises. If the
        current file is not valid JSON, its bytes are kept in an ``invalid-*`` copy before it
        is replaced (the caller then starts from an empty document)."""
        with self.locked():
            snap = self._read_now()
            txn = _Txn(snap, copy.deepcopy(snap.doc))
            yield txn
            if txn.doc == snap.doc and not (snap.error and txn.force):
                return
            if snap.raw is not None and (snap.error or txn.keep_copy):
                self.keep_invalid_copy(snap.raw)
            self.write_doc(txn.doc)
            txn.written = self.read()

    def write_doc(self, doc: dict[str, Any]) -> None:
        """Replace the whole file with ``doc`` (callers hold :meth:`locked`)."""
        with self.locked():
            self.home.mkdir(parents=True, exist_ok=True)
            atomic_write(self.path, dumps(doc))
            self._cache.clear()

    def keep_invalid_copy(self, raw: bytes) -> Path:
        """Save ``raw`` as ``config.json.invalid-<UTC>`` beside the file; returns the path."""
        ts = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
        dest = self.path.with_name(f"{CONFIG_NAME}.invalid-{ts}")
        n = 1
        while dest.exists():
            dest = self.path.with_name(f"{CONFIG_NAME}.invalid-{ts}-{n}")
            n += 1
        atomic_write(dest, raw)
        return dest

    def invalid_copies(self) -> list[Path]:
        """The ``invalid-*`` copies kept so far, oldest first."""
        return sorted(self.home.glob(f"{CONFIG_NAME}.invalid-*"))


@dataclass
class _Txn:
    before: ConfigSnapshot
    doc: dict[str, Any]
    keep_copy: bool = False
    """Set by the caller when the write replaces a section that did not validate."""
    force: bool = False
    """Write even if the document is unchanged (repairing an unreadable file)."""
    written: ConfigSnapshot | None = None
