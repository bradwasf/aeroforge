"""On-disk store: location, layout, the mutation lock, transactions and crash recovery (design §5).

Layout under the store root::

    store.json  .lock  .index.lock  sources.json  projects.json  log.jsonl
    trust/keyset.json  trust/index-state.json
    index/<source>/index.json(.minisig)  index/<source>/keysets/keyset-<N>.json(.minisig)
    artifacts/<artifact name>(.minisig)          verified artifact cache
    objects/sha256/<hex>/                        installed immutable trees
    installed/<id>/<version>+<revision>.json     install records (commit point)
    acceptances/<id>/<version>+<revision>.json   licence acceptances
    downloads/  txn/<txn>/  trash/

Every mutation runs under :meth:`Store.locked`, which also performs crash recovery. Readers do not
take the lock: records and objects appear and disappear by ``os.replace``.

The trust snapshot (``index/`` and ``trust/``) is several files that must be read together: an
index and its signature, the keyset transitions, the keyset and the rollback state. It is
written as one crash-atomic step (:meth:`Store.write_index_files`) under a second, short lock,
``.index.lock`` (:meth:`Store.index_lock`), and readers read it under that lock, so a reader
never pairs one version's index with another version's signature or rollback state (#161).
The store lock is never taken while ``.index.lock`` is held, so the two cannot deadlock. An
update whose files could not all be moved into place (a crash, or on Windows a file held open
for longer than the retry) is completed before anything else reads or changes the snapshot:
readers complete it or refuse to read (:meth:`Store.settle_index`), and recovery completes it
or refuses every mutation, so a newer update can never be overwritten by an older one.

On Windows a file another process has open cannot be replaced, a tree holding such a file
cannot be moved, and a running program's image cannot be deleted. Writes and reads retry the
first briefly (:func:`aeroforge.project.fsutil.retry_sharing`); a remove moves the component's tree out
*before* its commit point, so a tree with an open file is refused with nothing changed, and
what a running program keeps waits in ``trash/`` for a later recovery or ``gc`` (#160, see
``ComponentManager._remove_locked``).
"""

from __future__ import annotations

import contextlib
import errno
import json
import os
import re
import shutil
import sys
import threading
import time
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from aeroforge.components.errors import ComponentError, ManifestError, UnreadableRecordsError
from aeroforge.portable import locks as _locks
from aeroforge.project import fsutil as _fs

__all__ = [
    "LAYOUT_VERSION",
    "STORE_FORMAT",
    "Store",
    "atomic_write_bytes",
    "atomic_write_json",
    "default_root",
    "utcnow",
]

STORE_FORMAT = "aeroforge.components.store"
#: How long a move of a whole tree retries a sharing violation: long enough for a scan of a
#: file to end, short enough that a file held open is reported as in use promptly.
_TREE_MOVE_RETRY_S = 0.5
LAYOUT_VERSION = 1
APP_IDENTIFIER = "org.aeroforge.desktop"


def _present(path: Path) -> bool:
    """Do not mistake denied access for absence (Path.exists suppresses both on Python 3.14)."""
    try:
        path.stat()
    except (FileNotFoundError, NotADirectoryError):
        return False
    return True


def utcnow() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _repo_root() -> Path | None:
    for parent in Path(__file__).resolve().parents:
        if (parent / "pyproject.toml").is_file() and (parent / ".git").exists():
            return parent
    return None


def default_root(env: dict[str, str] | None = None, *, platform: str | None = None,
                 home: Path | None = None, in_checkout: bool | None = None) -> Path:
    """Store root resolution (design §5.1).

    1. ``AEROFORGE_COMPONENTS_DIR``; 2. ``<repo>/.tools/components`` in a source checkout;
    3. the app's local data directory (Tauri ``app_local_data_dir`` for
    ``org.aeroforge.desktop``) + ``/components``. ``platform``/``home``/``in_checkout`` exist
    so the Windows and Linux rules can be tested on any OS.
    """
    env = dict(os.environ) if env is None else env
    if env.get("AEROFORGE_COMPONENTS_DIR"):
        return Path(env["AEROFORGE_COMPONENTS_DIR"]).expanduser()
    repo = _repo_root() if in_checkout is None else (Path.cwd() if in_checkout else None)
    if repo is not None:
        return repo / ".tools" / "components"
    plat = platform or sys.platform
    home = home or Path.home()
    if plat.startswith("win"):
        base = env.get("LOCALAPPDATA")
        if not base:
            raise ComponentError("LOCALAPPDATA is not set, so the component store cannot be "
                                 "located; sign in to a normal Windows user session")
        from pathlib import PureWindowsPath

        return Path(PureWindowsPath(base, APP_IDENTIFIER, "components"))
    if plat == "darwin":
        return home / "Library" / "Application Support" / APP_IDENTIFIER / "components"
    xdg = env.get("XDG_DATA_HOME")
    base_dir = Path(xdg) if xdg and Path(xdg).is_absolute() else home / ".local" / "share"
    return base_dir / APP_IDENTIFIER / "components"


def _fsync_dir(path: Path) -> None:
    if os.name == "nt":
        return
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def atomic_write_bytes(path: Path, data: bytes) -> None:
    """Write ``data`` to ``path`` via a temporary file in the same directory and ``os.replace``
    (retried while a reader on Windows has ``path`` open, :func:`aeroforge.project.fsutil.replace`)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    with open(tmp, "wb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    try:
        _fs.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            tmp.unlink()
        raise
    _fsync_dir(path.parent)


def atomic_write_json(path: Path, doc: Any) -> None:
    atomic_write_bytes(path, (json.dumps(doc, indent=1, sort_keys=True) + "\n").encode("utf-8"))


def move_tree(src: Path, dst: Path) -> None:
    """``os.replace`` a directory, waiting out a Windows sharing conflict (a file of it open in
    another process) for :data:`_TREE_MOVE_RETRY_S` only; then
    :class:`aeroforge.project.fsutil.SharingTimeoutError`: the tree is in use."""
    _fs.retry_sharing(lambda: os.replace(src, dst), timeout_s=_TREE_MOVE_RETRY_S)


def read_json(path: Path) -> Any:
    """Parse a JSON file (read with :func:`aeroforge.project.fsutil.read_shared`: a file being
    replaced on Windows is retried, not reported as unreadable)."""
    try:
        return json.loads(_fs.read_shared(Path(path)).decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        raise ManifestError(f"{path}: invalid JSON: {e}") from e


class _FileLock:
    """Exclusive inter-process lock on a file: ``fcntl.flock`` (POSIX) or ``msvcrt.locking``.

    ``create=False`` opens an existing file only (``FileNotFoundError`` otherwise): a probe of
    another process's ``.live`` must never recreate it (#58)."""

    def __init__(self, path: Path, timeout_s: float, *, create: bool = True) -> None:
        self.path = path
        self.timeout_s = timeout_s
        self.create = create
        self.fh: Any = None

    def __enter__(self) -> _FileLock:
        flags = os.O_RDWR | getattr(os, "O_BINARY", 0) | (os.O_CREAT if self.create else 0)
        self.fh = os.fdopen(os.open(self.path, flags, 0o644), "r+b")
        deadline = time.monotonic() + self.timeout_s
        while True:
            try:
                if _locks.try_lock(self.fh.fileno()):
                    return self
            except OSError:  # no lock support here: report it like a held lock, after the wait
                pass
            if time.monotonic() > deadline:
                self.fh.close()
                raise ComponentError(
                    f"store is locked by another AeroForge process ({self.path}); "
                    "try again when it has finished") from None
            time.sleep(0.05)

    def __exit__(self, *exc: object) -> None:
        try:
            _locks.unlock(self.fh.fileno())
        finally:
            self.fh.close()


class Store:
    """Paths and low-level operations of one store root."""

    def __init__(self, root: Path | str | None = None) -> None:
        self.root = Path(root) if root is not None else default_root()
        self._index_guard = threading.RLock()
        self._index_depth = 0

    # ---- paths ---------------------------------------------------------------------------
    def p(self, *parts: str) -> Path:
        return self.root.joinpath(*parts)

    @property
    def objects(self) -> Path:
        return self.p("objects", "sha256")

    @property
    def artifacts(self) -> Path:
        return self.p("artifacts")

    def artifact_path(self, sha256: str, name: str) -> Path:
        """Where the verified artifact with content hash ``sha256`` is cached:
        ``artifacts/<sha256>/<name>`` (its signature next to it, ``<name>.minisig``). The cache
        is keyed by content (issue #106): two artifacts that share a file name but not their
        content never replace each other, and gc keeps exactly the content a record names."""
        if not re.fullmatch(r"[0-9a-f]{64}", sha256):
            raise ValueError(f"not a SHA-256: {sha256!r}")
        return self.artifacts / sha256 / name

    def object_dir(self, sha: str) -> Path:
        return self.objects / sha

    def record_path(self, cid: str, ref: str) -> Path:
        return self.p("installed", cid, f"{ref}.json")

    def acceptance_path(self, cid: str, ref: str) -> Path:
        return self.p("acceptances", cid, f"{ref}.json")

    # ---- initialisation ----------------------------------------------------------------------
    def ensure(self) -> None:
        """Create the layout (idempotent) and check the layout version."""
        self.root.mkdir(parents=True, exist_ok=True)
        meta = self.p("store.json")
        if meta.exists():
            doc = read_json(meta)
            if doc.get("format") != STORE_FORMAT:
                raise ManifestError(f"{meta} is not an AeroForge component store")
            if doc.get("layout_version", 0) > LAYOUT_VERSION:
                raise ComponentError(
                    f"store layout v{doc.get('layout_version')} is newer than this AeroForge "
                    f"supports (v{LAYOUT_VERSION}); nothing was changed")
        else:
            atomic_write_json(meta, {"format": STORE_FORMAT, "layout_version": LAYOUT_VERSION})
        for d in ("trust", "index", "artifacts", "objects/sha256", "installed", "acceptances",
                  "downloads", "txn", "trash"):
            self.p(*d.split("/")).mkdir(parents=True, exist_ok=True)

    @contextlib.contextmanager
    def locked(self, timeout_s: float = 600.0) -> Iterator[Store]:
        """Hold the store's exclusive mutation lock; runs crash recovery on entry."""
        self.ensure()
        with _FileLock(self.p(".lock"), timeout_s):
            self.recover()
            yield self

    @contextlib.contextmanager
    def try_locked(self) -> Iterator[bool]:
        """The store's mutation lock if it is free *now*: yields True while it is held, False
        (without waiting) if another process holds it or the store cannot be locked (missing,
        read-only). Unlike :meth:`locked`, it neither creates the layout nor runs crash
        recovery, so a read path can use it for a small best-effort write (registering a
        project lock) without ever stalling behind an install or a gc (issue #106)."""
        if not self.p("store.json").is_file():
            yield False
            return
        lock = _FileLock(self.p(".lock"), 0.0)
        try:
            lock.__enter__()
        except (ComponentError, OSError):
            yield False
            return
        try:
            yield True
        finally:
            lock.__exit__(None, None, None)

    @contextlib.contextmanager
    def index_lock(self, timeout_s: float = 120.0) -> Iterator[None]:
        """Hold ``.index.lock``, which orders readers and writers of the trust snapshot
        (``index/``, ``trust/``): :meth:`write_index_files` and its recovery write under it,
        and readers read every file of the snapshot under it, so they see the whole old or the
        whole new snapshot (#161). It is held for file reads and writes only (milliseconds),
        never for a download. Re-entrant within one :class:`Store` object. A store whose lock
        file cannot be opened for writing because the store is read-only (``EACCES``,
        ``EPERM`` or ``EROFS``: no one can be writing to it) is read without it; any other
        failure to open it is raised.

        Lock order: the store lock (:meth:`locked`) may be held when this is taken, never the
        other way round."""
        with self._index_guard:
            if self._index_depth:
                self._index_depth += 1
                try:
                    yield
                finally:
                    self._index_depth -= 1
                return
            lock = _FileLock(self.p(".index.lock"), timeout_s)
            try:
                lock.__enter__()
                held = True
            except OSError as e:
                if e.errno not in (errno.EACCES, errno.EPERM, errno.EROFS):
                    raise
                held = False  # read-only store: nothing can be writing to it
            self._index_depth = 1
            try:
                yield
            finally:
                self._index_depth = 0
                if held:
                    lock.__exit__(None, None, None)

    def write_index_files(self, files: dict[Path, bytes], **journal: Any) -> None:
        """Replace several files of the trust snapshot as one crash-atomic step (store lock
        held): each is staged in a transaction, ``commit.json`` (the commit point) lists them,
        and they are moved into place under :meth:`index_lock`. A crash before the commit point
        leaves the old snapshot; after it, recovery moves the rest of the staged files into
        place. The files were verified by the caller before this is called; readers verify the
        snapshot again on every read.

        ``commit.json`` is written and the files moved under one hold of :meth:`index_lock`, so
        a reader that finds a committed transaction with files still staged knows the move
        failed or was cut short. If a move fails, the error is raised and the transaction stays:
        readers complete it or refuse to read (:meth:`settle_index`), and recovery completes it
        before any other mutation or refuses to go on (:meth:`recover`). An index update
        therefore never starts while another one is incomplete, and an older update is never
        moved over a newer one."""
        pending = self.pending_index_txns()
        if pending:  # recovery (in locked()) completed or refused them: never reached
            raise ComponentError(f"an earlier update of the trusted index ({pending[0]}) is not "
                                 "complete; nothing was changed")
        txn = self.begin({"op": "index", **journal})
        try:
            entries = []
            for i, (dest, data) in enumerate(files.items()):
                rel = Path(dest).relative_to(self.root).as_posix()
                atomic_write_bytes(txn / "stage" / str(i), data)
                entries.append([str(i), rel])
            self._staged_moves(txn, {"files": entries})  # never stage what recovery refuses
        except BaseException:
            self.finish(txn)
            raise
        with self.index_lock():
            try:
                atomic_write_json(txn / "commit.json", {"files": entries})  # commit point
            except BaseException:
                self.finish(txn)
                raise
            self._apply_staged(txn)
        self.finish(txn)

    def _staged_moves(self, txn: Path, doc: Any = None) -> list[tuple[Path, Path]]:
        """The (staged file, destination) pairs of an ``index`` transaction's ``commit.json``;
        :class:`ManifestError` if it names anything but a file inside ``index/`` or
        ``trust/`` (such a transaction was not written by this code: nothing of it is applied)."""
        moves = []
        try:
            entries = (read_json(txn / "commit.json") if doc is None else doc)["files"]
            for name, rel in entries:
                parts = Path(rel).parts
                if (not isinstance(name, str) or not name.isdigit() or not isinstance(rel, str)
                        or Path(rel).is_absolute() or ".." in parts or len(parts) < 2
                        or parts[0] not in ("index", "trust")):
                    raise ValueError(rel)
                moves.append((txn / "stage" / name, self.root.joinpath(*parts)))
        except (KeyError, TypeError, ValueError) as e:
            raise ManifestError(f"transaction {txn.name}: malformed commit.json ({e!r})") from e
        return moves

    def pending_index_txns(self) -> list[str]:
        """Committed ``index`` transactions with files still staged: their update failed or
        was cut short, so the trust snapshot may be part old, part new. A transaction whose
        ``commit.json`` is malformed is not listed (nothing of it is ever applied)."""
        out = []
        txroot = self.p("txn")
        for txn in sorted(txroot.iterdir()) if txroot.is_dir() else []:
            commit = txn / "commit.json"
            # Cheap checks first, without opening anything: a writer may be deleting a finished
            # transaction meanwhile (outside .index.lock), and on Windows opening a file being
            # deleted fails. Every staged file is moved out by a complete update. On Windows a
            # path that is being deleted (delete pending) is denied until the delete completes:
            # listing stage/ and checking commit.json fail with
            # ERROR_ACCESS_DENIED, so each is waited out (retry_sharing; #239) until the path
            # is gone; a denial that persists is raised.
            try:
                if not _fs.retry_sharing(
                        lambda t=txn: _present(t / "commit.json")
                        and any((t / "stage").iterdir())):
                    continue
            except (FileNotFoundError, NotADirectoryError):
                continue  # no stage/ (not an index update), or finished meanwhile
            try:
                moves = _fs.retry_sharing(lambda t=txn: self._staged_moves(t))
            except ManifestError:
                continue
            except OSError:
                if not _fs.retry_sharing(lambda c=commit: _present(c)):
                    continue  # finished meanwhile (its files were all in place)
                raise
            if _fs.retry_sharing(lambda m=moves: any(_present(src) for src, _ in m)):
                out.append(txn.name)
        return out

    def settle_index(self) -> None:
        """Complete an incomplete update of the trust snapshot before it is read (caller holds
        :meth:`index_lock`), so a reader never sees part of one version and part of another.

        Its files were verified before it was committed, and no newer update can have started
        since (:meth:`write_index_files`, :meth:`recover`), so moving the rest of them into
        place is exactly what recovery would do; the reader verifies the result as usual. If
        the files cannot be moved now (a read-only store; on Windows a file still held open),
        :class:`ComponentError` is raised and nothing is read."""
        for name in self.pending_index_txns():
            try:
                self._apply_staged(self.p("txn", name))
            except (ManifestError, OSError) as e:
                raise ComponentError(
                    f"an update of the trusted index (transaction {name}) was interrupted and "
                    f"cannot be completed now ({e}); the index is not read until it is. Close "
                    "any program holding a file of the store and try again") from e

    def _apply_staged(self, txn: Path) -> None:
        """Move the staged files of a committed ``index`` transaction into place (idempotent:
        a file already moved is no longer staged)."""
        moves = self._staged_moves(txn)
        with self.index_lock():
            parents = set()
            for src, dest in moves:
                if not _fs.retry_sharing(lambda path=src: _present(path)):
                    continue  # moved before a crash
                dest.parent.mkdir(parents=True, exist_ok=True)
                _fs.replace(src, dest)
                parents.add(dest.parent)
            for d in parents:
                _fsync_dir(d)

    # ---- records -------------------------------------------------------------------------
    def records(self, *, strict: bool = False) -> list[dict[str, Any]]:
        """The install records. A record that cannot be read (damaged, or on Windows held
        open for longer than the retry) is skipped, or with ``strict`` reported by
        :class:`UnreadableRecordsError`: whatever deletes objects must know every record,
        because an object referenced only by an unreadable record still belongs to it."""
        out = []
        bad: list[str] = []
        inst = self.p("installed")
        if not inst.is_dir():
            return out
        for d in sorted(inst.iterdir()):
            if not d.is_dir():
                continue
            for f in sorted(d.glob("*.json")):
                if f.name.startswith("."):
                    continue
                try:
                    out.append(read_json(f))
                except FileNotFoundError:
                    continue  # removed meanwhile
                except (ManifestError, OSError) as e:
                    bad.append(f"{f.relative_to(self.root).as_posix()} ({e})")
        if strict and bad:
            raise UnreadableRecordsError(bad)
        return out

    def referenced_objects(self) -> set[str]:
        """The objects every install record references (:class:`UnreadableRecordsError` if a
        record cannot be read: nothing may then be treated as unreferenced)."""
        return {r["object"] for r in self.records(strict=True) if r.get("object")}

    # ---- transactions --------------------------------------------------------------------------
    def begin(self, journal: dict[str, Any]) -> Path:
        txn = self.p("txn", f"{int(time.time())}-{uuid.uuid4().hex[:12]}")
        txn.mkdir(parents=True)
        atomic_write_json(txn / "journal.json", {**journal, "created": utcnow()})
        return txn

    def finish(self, txn: Path) -> None:
        shutil.rmtree(txn, ignore_errors=True)

    @contextlib.contextmanager
    def scratch(self, kind: str) -> Iterator[Path]:
        """A work directory owned by a live transaction (used for smoke tests).

        It is created under the store lock with an exclusive lock on ``txn/<id>/.live`` that is
        held until the block ends; ``recover()`` (which runs under the store lock) skips a
        transaction whose ``.live`` lock is held, and deletes it once its owner has died.

        The owner tears the transaction down *without* the store lock, so a recovery in another
        process can run at any point of the teardown (#58). The order makes every point safe:
        ``work/`` and then ``journal.json`` are removed while ``.live`` is still held (a
        transaction without a journal is finished, not abandoned: recovery removes it without
        recording a rollback); only then is ``.live`` released, unlinked and the directory
        removed. Recovery never recreates ``.live`` and skips a transaction that vanishes under
        it. Every teardown step tolerates a recovery that removed the rest first.
        """
        with self.locked():
            txn = self.begin({"op": "scratch", "kind": kind, "pid": os.getpid()})
            live = _FileLock(txn / ".live", 0.0)
            live.__enter__()
        try:
            work = txn / "work"
            work.mkdir()
            yield work
        finally:
            try:
                shutil.rmtree(txn / "work", ignore_errors=True)
                with contextlib.suppress(OSError):
                    (txn / "journal.json").unlink()  # the commit point of "finished"
            finally:
                live.__exit__(None, None, None)
            with contextlib.suppress(OSError):
                (txn / ".live").unlink()
            with contextlib.suppress(OSError):
                txn.rmdir()
            if txn.exists():  # a file the teardown did not expect; never left behind
                shutil.rmtree(txn, ignore_errors=True)

    def discard_tree(self, path: Path, *, in_use_ok: bool = False) -> bool:
        """Move ``path`` into ``trash/`` (atomic) and delete it; True when it is gone.

        On Windows a tree holding a file another process has open cannot be moved: with
        ``in_use_ok`` that returns False and leaves the tree where it is (an unreferenced object
        is deleted by a later ``gc``); otherwise the error is raised. A running program's image
        can be moved but not deleted: it stays in ``trash/`` (pending trash) until a later
        recovery or ``gc`` empties the trash after the program has exited.
        """
        if not path.exists():
            return True
        dst = self.p("trash", uuid.uuid4().hex)
        try:
            move_tree(path, dst)
        except _fs.SharingTimeoutError:
            if in_use_ok:
                return False
            raise
        shutil.rmtree(dst, ignore_errors=True)
        return True

    def recover(self) -> list[str]:
        """Complete or roll back interrupted transactions; empty the trash (design §5.3).

        A committed index update whose files cannot all be moved into place now raises
        :class:`ComponentError`, so no mutation runs on a part-old, part-new trust snapshot and
        no newer index update can start before it (one completed later would move older files
        over newer ones). An object is deleted only if every install record could be read and
        none references it."""
        actions: list[str] = []
        txroot = self.p("txn")
        if txroot.is_dir():
            for txn in sorted(txroot.iterdir()):
                if not self._abandoned(txn):
                    continue  # live in another process, or removed by its owner meanwhile
                try:
                    j = read_json(txn / "journal.json")
                except FileNotFoundError:
                    # no journal: a scratch transaction whose owner finished (it removes the
                    # journal before releasing .live) or a begin() that died before writing
                    # one. Nothing was done under it: remove it, nothing to record (#58).
                    shutil.rmtree(txn, ignore_errors=True)
                    continue
                except (ManifestError, OSError):
                    j = {}
                op, cid, ref, obj = j.get("op"), j.get("id"), j.get("ref"), j.get("object")
                committed = False
                retry_later = False
                if op == "install" and cid and ref:
                    rp = self.record_path(cid, ref)
                    committed = rp.exists() and (obj is None or read_json(rp).get("object") == obj)
                elif op == "remove" and cid and ref:
                    committed = not self.record_path(cid, ref).exists()
                    staged = txn / "object"
                    if committed:
                        # the licence acceptance goes with the record: a reinstall asks again
                        with contextlib.suppress(OSError):
                            _fs.unlink_shared(self.acceptance_path(cid, ref), missing_ok=True)
                    if committed and staged.is_dir():
                        # into trash/ first: what a running program keeps (Windows) is then
                        # retried as trash, and the transaction itself can go
                        self.discard_tree(staged, in_use_ok=True)
                    if not committed and obj and staged.is_dir():
                        # the tree was moved out before the commit point: put it back
                        odir = self.object_dir(obj.split("/")[-1])
                        if not odir.exists():
                            try:
                                move_tree(staged, odir)
                                actions.append(f"restored object {obj}")
                            except OSError as e:
                                retry_later = True
                                actions.append(f"could not restore object {obj} of remove txn "
                                               f"{txn.name} yet ({e}); retried by the next "
                                               "recovery")
                elif op == "index":
                    committed = _fs.retry_sharing(lambda t=txn: _present(t / "commit.json"))
                    if committed:
                        try:
                            self._apply_staged(txn)
                        except ManifestError as e:
                            # not written by this code: nothing of it is applied
                            committed = False
                            actions.append(f"refused index txn {txn.name}: {e}")
                        except OSError as e:
                            for a in actions:
                                self.log("recovery", detail=a)
                            self.log("recovery", detail=f"cannot complete index txn {txn.name}: {e}")
                            raise ComponentError(
                                f"an update of the trusted index (transaction {txn.name}) was "
                                f"interrupted and cannot be completed now ({e}); nothing else is "
                                "changed until it is. Close any program holding a file of the "
                                "store and try again") from e
                if retry_later:
                    continue
                if obj:
                    odir = self.object_dir(obj.split("/")[-1])
                    try:
                        unreferenced = odir.exists() and obj not in self.referenced_objects()
                    except UnreadableRecordsError as e:
                        unreferenced = False
                        actions.append(f"kept object {obj}: {e}; a later gc deletes it if it "
                                       "is unreferenced")
                    if unreferenced:
                        if (op == "remove" and committed) or (op == "install" and not committed):
                            if self.discard_tree(odir, in_use_ok=True):
                                actions.append(f"deleted unreferenced object {obj}")
                            else:
                                actions.append(f"kept unreferenced object {obj}: in use; "
                                               "a later gc deletes it")
                actions.append(f"{'completed' if committed else 'rolled back'} {op} txn {txn.name}")
                shutil.rmtree(txn, ignore_errors=True)
        inst = self.p("installed")
        if inst.is_dir():
            for d in inst.iterdir():
                if d.is_dir() and not any(d.iterdir()):
                    with contextlib.suppress(OSError):  # a reader listing it (Windows)
                        d.rmdir()
        self.empty_trash()
        for a in actions:
            self.log("recovery", detail=a)
        return actions

    def empty_trash(self) -> list[str]:
        """Delete what is in ``trash/`` (store lock held); returns the entries that are still
        there: on Windows, trees holding a program that is still running (its image cannot be
        deleted until it exits). No record and no object refers to anything in ``trash/``, so
        what stays is only disk space; every recovery and ``gc`` tries again."""
        trash = self.p("trash")
        if not trash.is_dir():
            return []
        for t in trash.iterdir():
            if t.is_dir() and not t.is_symlink():
                shutil.rmtree(t, ignore_errors=True)
            else:
                with contextlib.suppress(OSError):  # still in use: next time
                    t.unlink(missing_ok=True)
        return sorted(t.name for t in trash.iterdir())

    def _abandoned(self, txn: Path) -> bool:
        """Whether recovery may act on ``txn`` (caller holds the store lock): False if another
        process holds its ``.live`` lock, or if the transaction vanished (its owner finished
        and removed it without the store lock, #58). The probe opens an existing ``.live``
        only, so it can neither fail with ``ENOENT`` mid-teardown nor recreate the file; any
        other failure to probe an existing ``.live`` is a :class:`ComponentError`."""
        live = txn / ".live"
        if not os.path.lexists(live):
            return txn.exists()
        try:
            with _FileLock(live, 0.0, create=False):
                return True  # the owner died (or has just released it): act on it
        except ComponentError:
            return False  # held: a live scratch transaction of another process
        except OSError as e:
            if not os.path.lexists(live):
                return False  # removed by its owner between the check and the probe
            raise ComponentError(
                f"cannot probe scratch transaction {txn.name}: {e.strerror or e}") from None

    # ---- audit log -------------------------------------------------------------------------
    def log(self, action: str, **fields: Any) -> None:
        """Append to the local audit log. Never transmitted anywhere."""
        line = json.dumps({"time": utcnow(), "action": action, **fields}, sort_keys=True)
        try:
            with open(self.p("log.jsonl"), "a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        except OSError:
            pass
