"""On-disk store: location, layout, the mutation lock, transactions and crash recovery (design §5).

Layout under the store root::

    store.json  .lock  sources.json  projects.json  log.jsonl
    trust/keyset.json  trust/index-state.json
    index/<source>/index.json(.minisig)  index/<source>/keysets/keyset-<N>.json(.minisig)
    artifacts/<artifact name>(.minisig)          verified artifact cache
    objects/sha256/<hex>/                        installed immutable trees
    installed/<id>/<version>+<revision>.json     install records (commit point)
    acceptances/<id>/<version>+<revision>.json   licence acceptances
    downloads/  txn/<txn>/  trash/

Every mutation runs under :meth:`Store.locked`, which also performs crash recovery. Readers do not
take the lock: records and objects appear and disappear by ``os.replace``.
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import sys
import time
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from aeroforge.components.errors import ComponentError, ManifestError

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
LAYOUT_VERSION = 1
APP_IDENTIFIER = "org.aeroforge.desktop"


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
            raise ComponentError("LOCALAPPDATA is not set; set AEROFORGE_COMPONENTS_DIR")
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
    """Write ``data`` to ``path`` via a temporary file in the same directory and ``os.replace``."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    with open(tmp, "wb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)
    _fsync_dir(path.parent)


def atomic_write_json(path: Path, doc: Any) -> None:
    atomic_write_bytes(path, (json.dumps(doc, indent=1, sort_keys=True) + "\n").encode("utf-8"))


def read_json(path: Path) -> Any:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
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
                if os.name == "nt":  # pragma: no cover - exercised on Windows only
                    import msvcrt

                    self.fh.seek(0)
                    msvcrt.locking(self.fh.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(self.fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                return self
            except OSError:
                if time.monotonic() > deadline:
                    self.fh.close()
                    raise ComponentError(
                        f"store is locked by another AeroForge process ({self.path}); "
                        "try again when it has finished") from None
                time.sleep(0.05)

    def __exit__(self, *exc: object) -> None:
        try:
            if os.name == "nt":  # pragma: no cover
                import msvcrt

                self.fh.seek(0)
                msvcrt.locking(self.fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(self.fh.fileno(), fcntl.LOCK_UN)
        finally:
            self.fh.close()


class Store:
    """Paths and low-level operations of one store root."""

    def __init__(self, root: Path | str | None = None) -> None:
        self.root = Path(root) if root is not None else default_root()

    # ---- paths ---------------------------------------------------------------------------
    def p(self, *parts: str) -> Path:
        return self.root.joinpath(*parts)

    @property
    def objects(self) -> Path:
        return self.p("objects", "sha256")

    @property
    def artifacts(self) -> Path:
        return self.p("artifacts")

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

    # ---- records -------------------------------------------------------------------------
    def records(self) -> list[dict[str, Any]]:
        out = []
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
                except (ManifestError, OSError):
                    continue
        return out

    def referenced_objects(self, *, exclude: Path | None = None) -> set[str]:
        refs = set()
        for r in self.records():
            if r.get("object"):
                refs.add(r["object"])
        return refs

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
        """A work directory owned by a live transaction (used for smoke tests, VC-12).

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

    def discard_tree(self, path: Path) -> None:
        """Move ``path`` into ``trash/`` (atomic) and delete it."""
        if not path.exists():
            return
        dst = self.p("trash", uuid.uuid4().hex)
        os.replace(path, dst)
        shutil.rmtree(dst, ignore_errors=True)

    def recover(self) -> list[str]:
        """Complete or roll back interrupted transactions; empty the trash (design §5.3)."""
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
                if op == "install" and cid and ref:
                    rp = self.record_path(cid, ref)
                    committed = rp.exists() and (obj is None or read_json(rp).get("object") == obj)
                elif op == "remove" and cid and ref:
                    committed = not self.record_path(cid, ref).exists()
                if obj:
                    odir = self.object_dir(obj.split("/")[-1])
                    if odir.exists() and obj not in self.referenced_objects():
                        if (op == "remove" and committed) or (op == "install" and not committed):
                            self.discard_tree(odir)
                            actions.append(f"deleted unreferenced object {obj}")
                actions.append(f"{'completed' if committed else 'rolled back'} {op} txn {txn.name}")
                shutil.rmtree(txn, ignore_errors=True)
        inst = self.p("installed")
        if inst.is_dir():
            for d in inst.iterdir():
                if d.is_dir() and not any(d.iterdir()):
                    d.rmdir()
        trash = self.p("trash")
        if trash.is_dir():
            for t in trash.iterdir():
                if t.is_dir():
                    shutil.rmtree(t, ignore_errors=True)
                else:
                    t.unlink(missing_ok=True)
        for a in actions:
            self.log("recovery", detail=a)
        return actions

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
