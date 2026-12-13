"""Versioned AeroForge home: data-format version, backups, migrations, restore, downgrade guard.

An AeroForge *home* holds ``config.json`` (execution and assistant settings) and
``projects/<id>/`` (``project.json``, ``graph.json``, experiment definitions, ``log.jsonl``,
reports, plus the content-addressed ``revisions/`` and ``results/``). Its on-disk format
version is recorded in ``<home>/datastore.json``::

    {"format": "aeroforge.home", "data_version": 1, "written_by": "0.1.0"}

A home without ``datastore.json`` that already has content is version 0 (it was created
before versioning existed). An empty or missing home is *new* and is simply stamped.

Protocol (docs/design/desktop-updater.md §3.7):

1. version **newer** than this build supports → :class:`DowngradeError`; nothing is written
   (the downgrade guard). ``aeroforge-server`` refuses such a home too.
2. version **older** → backup → migrate step by step → stamp → verify. Any failure restores
   the backup, verifies it hash by hash and raises :class:`MigrationFailed`.

Backups are written to ``<backups>/<UTC>-v<from>-to-v<to>[-<app version>]/`` with a
``manifest.json`` listing the SHA-256 of every file. They contain every file of the home
except the content-addressed, write-once directories ``projects/*/revisions/`` and
``projects/*/results/``, which a migration must never modify (:func:`migrate` checks
this by listing those directories before and after). Restore never deletes: files that are
not in the backup are moved to ``<backups>/displaced-<UTC>/``.

Symbolic links inside the home (a project kept on another drive, a ``config.json`` kept with
the user's dotfiles) are followed: the backup copies the files they lead to (a directory
reached twice is copied once) and records every link with its target in the manifest's
``links``. Restore re-creates a link a step replaced, then writes the backed-up contents
*through* the link, and verifies both the links and the contents; only then is the home
reported as restored (DV-10).

Interrupted migrations (DV-9): once the backup is verified, :func:`migrate` writes the journal
``<home>/.migration-in-progress.json`` naming it, and removes the journal only after the
home is stamped and verified (or restored). A journal found on the next start means the
previous migration was killed part-way: the home is first restored from the journaled
backup and the migration then starts again from the original data. A journal whose backup
is missing or damaged stops the migration (exit 1, ``restored: false``); nothing is
migrated twice.

Command line (used by the desktop app before it starts the service)::

    python -m aeroforge.project.datastore status  --home H [--json]
    python -m aeroforge.project.datastore migrate --home H --backups B [--app-version V] [--json]
    python -m aeroforge.project.datastore backups --backups B [--json]
    python -m aeroforge.project.datastore restore --home H --backups B --backup NAME [--json]

Exit codes: 0 success, 1 migration or restore failed (data restored where possible),
2 usage error, 3 the home is newer than this build supports (downgrade guard), 4 the home is
in use (``home_in_use``).

``migrate`` and ``restore`` hold the home's lock (:mod:`aeroforge.service.home_lock`) and
report their progress through it (per file and per chunk), so a second one (or a server)
started meanwhile waits for them as long as they make progress, not only :data:`HOME_LOCK_WAIT_S` (issue #152).
While it waits, a line ``aeroforge-datastore: waiting: <what the holder does>`` goes to
stderr for each new report (the desktop app shows it, :data:`WAITING_PREFIX`); a
``home_in_use`` result then carries the holder's last report as ``activity``.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import shutil
import sys
import tempfile
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any

from aeroforge.project.fsutil import atomic_write, fsync_dir
from aeroforge.project.fsutil import replace as _replace

__all__ = [
    "CURRENT_DATA_VERSION",
    "FORMAT",
    "MANIFEST_NAME",
    "MIGRATIONS",
    "DowngradeError",
    "Migration",
    "MigrationFailed",
    "Status",
    "create_backup",
    "guard",
    "list_backups",
    "main",
    "migrate",
    "restore",
    "status",
]

FORMAT = "aeroforge.home"
MANIFEST_NAME = "datastore.json"
BACKUP_FORMAT = "aeroforge.home-backup"
#: Write-once, content-addressed directories inside each project (never migrated, never copied).
IMMUTABLE_DIRS = frozenset({"revisions", "results"})
#: Exit code of the CLI for a home newer than this build (downgrade guard).
EXIT_DOWNGRADE = 3
EXIT_HOME_IN_USE = 4  # another process holds the home's lock (aeroforge.service.home_lock)
#: how long migrate/restore wait for a service still shutting down on the same home; a holder
#: that reports progress (another restore or migrate) is waited for longer (issue #152:
#: :func:`aeroforge.service.home_lock.HomeLock.acquire`)
HOME_LOCK_WAIT_S = 20.0
#: stderr line prefix while waiting for a holder that reports progress (read by the desktop)
WAITING_PREFIX = "aeroforge-datastore: waiting: "
#: Present in a home only while a migration runs (see the module docstring, DV-9).
JOURNAL_NAME = ".migration-in-progress.json"
JOURNAL_FORMAT = "aeroforge.home-migration"


class DowngradeError(RuntimeError):
    """The home was written by a newer AeroForge; this build must not touch it."""

    def __init__(self, found: int, supported: int, home: Path) -> None:
        super().__init__(
            f"{home} has data format version {found}, newer than the {supported} this build "
            "supports. It was written by a newer AeroForge. Install that version again, or "
            "restore the backup taken before the migration (see docs/release/recovery.md)."
        )
        self.found, self.supported, self.home = found, supported, home


class MigrationFailed(RuntimeError):
    """A migration step failed; ``restored`` says whether the backup was put back intact."""

    def __init__(self, message: str, *, backup: Path | None, restored: bool) -> None:
        super().__init__(message)
        self.backup, self.restored = backup, restored


@dataclass(frozen=True)
class Migration:
    """Upgrade a home from ``from_version`` to ``from_version + 1``.

    ``apply(home)`` edits files in place (use :func:`atomic_write`) and must not touch
    ``projects/*/revisions`` or ``projects/*/results``.
    """

    from_version: int
    description: str
    apply: Callable[[Path], None]


def _stamp_only(home: Path) -> None:
    """0 → 1: a home created before versioning. Its layout is already version 1; the
    framework writes ``datastore.json`` after the step."""


#: Production chain. ``MIGRATIONS[n]`` upgrades version ``n`` to ``n + 1``.
MIGRATIONS: Mapping[int, Migration] = {
    0: Migration(0, "stamp an unversioned (pre-desktop) home with datastore.json", _stamp_only),
}
CURRENT_DATA_VERSION = 1


@dataclass(frozen=True)
class Status:
    home: Path
    data_version: int | None  # None = new (empty or missing) home
    supported: int
    state: str  # "new" | "current" | "needs_migration" | "newer_than_supported"

    def to_dict(self) -> dict[str, Any]:
        return {"home": str(self.home), "data_version": self.data_version,
                "supported": self.supported, "state": self.state}


# =========================================================================================
# reading the version
# =========================================================================================
def _has_content(home: Path) -> bool:
    return home.is_dir() and any(p.name not in {".DS_Store", JOURNAL_NAME}
                                 for p in home.iterdir())


def read_data_version(home: Path) -> int | None:
    """Data version of ``home``; ``None`` for a new (empty or missing) home, 0 when it has
    content but no ``datastore.json``. Raises ``ValueError`` for a malformed manifest."""
    manifest = home / MANIFEST_NAME
    if not manifest.exists():
        return 0 if _has_content(home) else None
    doc = json.loads(manifest.read_text(encoding="utf-8"))
    if not isinstance(doc, dict) or doc.get("format") != FORMAT:
        raise ValueError(f"{manifest}: not an AeroForge home manifest")
    v = doc.get("data_version")
    if not isinstance(v, int) or isinstance(v, bool) or v < 0:
        raise ValueError(f"{manifest}: invalid data_version {v!r}")
    return v


def status(home: Path, *, supported: int = CURRENT_DATA_VERSION) -> Status:
    v = read_data_version(home)
    if v is None:
        state = "new"
    elif v > supported:
        state = "newer_than_supported"
    elif v < supported:
        state = "needs_migration"
    else:
        state = "current"
    return Status(home, v, supported, state)


def guard(home: Path, *, supported: int = CURRENT_DATA_VERSION) -> None:
    """Raise :class:`DowngradeError` if ``home`` is newer than this build (read-only)."""
    v = read_data_version(home)
    if v is not None and v > supported:
        raise DowngradeError(v, supported, home)


def _write_manifest(home: Path, version: int, app_version: str | None) -> None:
    doc = {"format": FORMAT, "data_version": version, "written_by": app_version or _own_version()}
    atomic_write(home / MANIFEST_NAME, (json.dumps(doc, indent=2) + "\n").encode())


def _own_version() -> str:
    try:
        import aeroforge

        return str(aeroforge.__version__)
    except Exception:  # pragma: no cover - the native core may be unavailable in tooling
        return "unknown"


# =========================================================================================
# backup / restore
# =========================================================================================
def _now() -> str:
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")


def _is_immutable(rel: PurePosixPath) -> bool:
    parts = rel.parts
    return len(parts) >= 3 and parts[0] == "projects" and parts[2] in IMMUTABLE_DIRS


def _walk(home: Path) -> Iterator[tuple[str, PurePosixPath, Path]]:
    """Everything a backup covers, outside the write-once directories and the journal.

    Yields ``("link", rel, path)`` for every symbolic link and ``("file", rel, path)`` for
    every regular file, following links to files and directories (a directory reached a
    second time, e.g. through a loop, is not walked again).
    """
    if not home.is_dir():
        return
    seen: set[str] = set()

    def visit(d: Path, rel_dir: PurePosixPath) -> Iterator[tuple[str, PurePosixPath, Path]]:
        real = os.path.realpath(d)
        if real in seen:
            return
        seen.add(real)
        with os.scandir(d) as it:
            entries = sorted(it, key=lambda e: e.name)
        for e in entries:
            rel = rel_dir / e.name
            if rel == PurePosixPath(JOURNAL_NAME) or _is_immutable(rel / "x"):
                continue
            p = Path(e.path)
            if e.is_symlink():
                yield "link", rel, p
            if e.is_dir():  # follows links
                yield from visit(p, rel)
            elif e.is_file():  # follows links; dangling links are neither
                yield "file", rel, p

    yield from visit(home, PurePosixPath())


def _mutable_files(home: Path) -> Iterator[tuple[PurePosixPath, Path]]:
    """(relative posix path, absolute path) of every file a backup holds (links followed)."""
    for kind, rel, p in _walk(home):
        if kind == "file":
            yield rel, p


def _links(home: Path) -> dict[str, str]:
    return {str(rel): os.readlink(p) for kind, rel, p in _walk(home) if kind == "link"}


#: What a progress callback is given: ``(step, done, total)``; ``done``/``total`` count
#: files, ``None`` where a step has no count. Each call is progress (the home lock's report,
#: issue #152); long files are reported per chunk.
Progress = Callable[[str, int | None, int | None], None]
#: chunk of a copy between two progress reports [bytes]
COPY_CHUNK = 4 << 20


def _nothing() -> None:
    return None


def _sha256(path: Path, tick: Callable[[], None] = _nothing) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
            tick()
    return h.hexdigest()


def _copy_chunks(src: Path, out: Any, tick: Callable[[], None]) -> None:
    with src.open("rb") as inp:
        for chunk in iter(lambda: inp.read(COPY_CHUNK), b""):
            out.write(chunk)
            tick()


def _copy2(src: Path, dst: Path, tick: Callable[[], None] = _nothing) -> None:
    """``shutil.copy2`` (contents, then ``copystat``), copied in chunks with ``tick()``."""
    with dst.open("wb") as out:
        _copy_chunks(src, out, tick)
    shutil.copystat(src, dst)


def _atomic_copy(src: Path, dst: Path, tick: Callable[[], None] = _nothing) -> None:
    """``atomic_write(dst, src's bytes)`` then ``copystat``, copied in chunks with ``tick()``
    (a temporary file beside ``dst``, fsynced, renamed over it)."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=dst.parent, prefix=f".{dst.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as out:
            _copy_chunks(src, out, tick)
            out.flush()
            os.fsync(out.fileno())
        _replace(tmp, dst)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tmp)
        raise
    fsync_dir(dst.parent)
    shutil.copystat(src, dst)


def _immutable_listing(home: Path, tick: Callable[[], None] = _nothing) -> dict[str, tuple[int, int]]:
    """Path → (size, mtime_ns) of every file in the write-once directories."""
    out: dict[str, tuple[int, int]] = {}
    projects = home / "projects"
    if not projects.is_dir():
        return out
    for proj in sorted(projects.iterdir()):
        for sub in IMMUTABLE_DIRS:
            root = proj / sub
            if not root.is_dir():
                continue
            for p in sorted(root.rglob("*")):
                if p.is_file():
                    st = p.stat()
                    out[p.relative_to(home).as_posix()] = (st.st_size, st.st_mtime_ns)
                    tick()
    return out


def create_backup(home: Path, backups: Path, *, from_version: int, to_version: int,
                  app_version: str | None = None, progress: Progress | None = None) -> Path:
    """Copy every mutable file of ``home`` into a new backup directory and verify it
    (``progress``: see :data:`Progress`)."""
    report = progress or (lambda step, done, total: None)
    suffix = f"-{app_version}" if app_version else ""
    dest = backups / f"{_now()}-v{from_version}-to-v{to_version}{suffix}"
    dest.mkdir(parents=True, exist_ok=False)
    files: dict[str, str] = {}
    links = _links(home)
    for i, (rel, src) in enumerate(_mutable_files(home)):
        def tick(i: int = i) -> None:
            report(BACKING_UP, i, None)

        target = dest / "files" / Path(*rel.parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        _copy2(src, target, tick)
        digest = _sha256(src, tick)
        if _sha256(target, tick) != digest:
            raise OSError(f"backup copy of {rel} does not match the original")
        files[str(rel)] = digest
        report(BACKING_UP, i + 1, None)
    manifest = {
        "format": BACKUP_FORMAT,
        "home": str(home),
        "created": datetime.now(UTC).isoformat(),
        "from_version": from_version,
        "to_version": to_version,
        "app_version": app_version,
        "files": files,
        "links": links,
    }
    atomic_write(dest / "manifest.json", (json.dumps(manifest, indent=2) + "\n").encode())
    return dest


def _load_backup(backup: Path, progress: Progress | None = None) -> dict[str, Any]:
    doc = json.loads((backup / "manifest.json").read_text(encoding="utf-8"))
    if doc.get("format") != BACKUP_FORMAT or not isinstance(doc.get("files"), dict):
        raise ValueError(f"{backup}: not an AeroForge home backup")
    links = doc.setdefault("links", {})
    if not isinstance(links, dict) or not all(isinstance(t, str) for t in links.values()):
        raise ValueError(f"{backup}: malformed links in manifest")
    for rel in links:
        p = PurePosixPath(rel)
        if p.is_absolute() or ".." in p.parts or not p.parts:
            raise ValueError(f"{backup}: unsafe path {rel!r} in manifest")
    n = len(doc["files"])
    report = progress or (lambda step, done, total: None)
    for i, (rel, digest) in enumerate(doc["files"].items()):
        p = PurePosixPath(rel)
        if p.is_absolute() or ".." in p.parts:
            raise ValueError(f"{backup}: unsafe path {rel!r} in manifest")
        report(CHECKING_BACKUP, i, n)
        if _sha256(backup / "files" / Path(*p.parts),
                   lambda i=i: report(CHECKING_BACKUP, i, n)) != digest:
            raise ValueError(f"{backup}: {rel} is damaged (hash mismatch)")
    return doc


def list_backups(backups: Path) -> list[dict[str, Any]]:
    """Backups (newest first) with their manifest summary and integrity state."""
    out = []
    if not backups.is_dir():
        return out
    for d in sorted(backups.iterdir(), reverse=True):
        if not (d / "manifest.json").is_file():
            continue
        try:
            doc = _load_backup(d)
            out.append({"name": d.name, "from_version": doc["from_version"],
                        "to_version": doc["to_version"], "app_version": doc.get("app_version"),
                        "created": doc.get("created"), "files": len(doc["files"]), "intact": True})
        except (ValueError, OSError, json.JSONDecodeError) as e:
            out.append({"name": d.name, "intact": False, "error": str(e)})
    return out


#: progress steps of :func:`restore`, :func:`create_backup` and :func:`migrate` (as the home
#: lock's report shows them)
RESTORING = "restoring backup"
VERIFYING = "verifying the restored files"
CHECKING_BACKUP = "checking the backup"
BACKING_UP = "backing up"
MIGRATING = "migrating the data folder"
CHECKING_HOME = "checking the migrated data"


def _displace(p: Path, rel: str, displaced_dir: Path) -> None:
    target = displaced_dir / Path(*PurePosixPath(rel).parts)
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(p), target)


def restore(home: Path, backup: Path, *, displaced_root: Path | None = None,
            progress: Progress | None = None) -> dict[str, Any]:
    """Put the links and files of ``backup`` back into ``home`` and verify them.

    Mutable files (and links) present in ``home`` but not in the backup are *moved* to
    ``<displaced_root>/displaced-<UTC>/`` (default: next to the backup), never deleted.
    Write-once directories are left untouched. Raises ``OSError`` unless every recorded link
    and every file is back exactly as backed up. ``progress(step, done, total)`` is called as
    the backup is checked and files are restored and verified, per file and per chunk of a
    large one (:data:`Progress`; the home lock's report, issue #152).
    """
    doc = _load_backup(backup, progress)
    wanted: dict[str, str] = doc["files"]
    links: dict[str, str] = doc["links"]
    n = len(wanted)
    report = progress or (lambda step, done, total: None)
    report(RESTORING, 0, n)
    displaced_dir = (displaced_root or backup.parent) / f"displaced-{_now()}"
    displaced: list[str] = []
    # 1. links first (shallowest first), so the files below are written through them
    for rel in sorted(links, key=lambda r: len(PurePosixPath(r).parts)):
        dst = home / Path(*PurePosixPath(rel).parts)
        if dst.is_symlink() and os.readlink(dst) == links[rel]:
            continue
        if dst.is_symlink() or dst.exists():
            _displace(dst, rel, displaced_dir)
            displaced.append(rel)
        dst.parent.mkdir(parents=True, exist_ok=True)
        os.symlink(links[rel], dst)
    # 2. anything the backup does not hold moves aside
    for kind, rel, p in list(_walk(home)):
        if not (p.is_symlink() or p.exists()):
            continue  # already moved with a displaced parent
        if (kind == "file" and str(rel) not in wanted and not p.is_symlink()) or (
                kind == "link" and str(rel) not in links):
            _displace(p, str(rel), displaced_dir)
            displaced.append(str(rel))
    # 3. contents, written through any link to the file it leads to
    for i, (rel, digest) in enumerate(wanted.items()):
        def tick(i: int = i) -> None:
            report(RESTORING, i, n)

        src = backup / "files" / Path(*PurePosixPath(rel).parts)
        dst = Path(os.path.realpath(home / Path(*PurePosixPath(rel).parts)))
        if not (dst.is_file() and _sha256(dst, tick) == digest):
            _atomic_copy(src, dst, tick)
        report(RESTORING, i + 1, n)
    # 4. verify everything, links included
    bad = []
    for i, (rel, digest) in enumerate(wanted.items()):
        f = home / Path(*PurePosixPath(rel).parts)
        if not f.is_file() or _sha256(f, lambda i=i: report(VERIFYING, i, n)) != digest:
            bad.append(rel)
        report(VERIFYING, i + 1, n)
    bad += [rel for rel, target in links.items()
            if not (home / Path(*PurePosixPath(rel).parts)).is_symlink()
            or os.readlink(home / Path(*PurePosixPath(rel).parts)) != target]
    if bad:
        raise OSError(f"restore verification failed for {sorted(bad)}")
    return {"backup": str(backup), "restored": len(wanted), "links": len(links),
            "displaced": displaced, "displaced_dir": str(displaced_dir) if displaced else None,
            "data_version": read_data_version(home)}


# =========================================================================================
# journal of a running migration (DV-9)
# =========================================================================================
def _write_journal(home: Path, backup: Path, start: int, target: int) -> None:
    doc = {"format": JOURNAL_FORMAT, "backup": str(backup), "from_version": start,
           "to_version": target, "started": datetime.now(UTC).isoformat()}
    atomic_write(home / JOURNAL_NAME, (json.dumps(doc, indent=2) + "\n").encode())


def _clear_journal(home: Path) -> None:
    (home / JOURNAL_NAME).unlink(missing_ok=True)


def _recover_interrupted(home: Path, progress: Progress | None = None) -> Path | None:
    """Undo a migration that was killed part-way; return its (verified) backup.

    Returns ``None`` when no journal exists. Raises :class:`MigrationFailed` with
    ``restored=False`` when the journal or its backup cannot be used: the home then stays as
    the interrupted migration left it and nothing is migrated again.
    """
    journal = home / JOURNAL_NAME
    if not journal.is_file():
        return None
    backup: Path | None = None
    try:
        doc = json.loads(journal.read_text(encoding="utf-8"))
        if not isinstance(doc, dict) or doc.get("format") != JOURNAL_FORMAT:
            raise ValueError("not a migration journal")
        backup = Path(str(doc["backup"]))
        restore(home, backup, progress=progress)
    except (OSError, ValueError, KeyError, json.JSONDecodeError) as e:
        raise MigrationFailed(
            f"an earlier migration of {home} was interrupted and could not be undone ({e}); "
            "nothing was migrated again. Restore a backup by hand (docs/release/recovery.md)",
            backup=backup, restored=False) from e
    _clear_journal(home)
    return backup


# =========================================================================================
# migrate
# =========================================================================================
def _verify_home(home: Path, tick: Callable[[], None] = _nothing) -> None:
    """Every JSON document a migration may have touched must still parse."""
    for rel, p in _mutable_files(home):
        tick()
        if p.suffix == ".json":
            try:
                json.loads(p.read_text(encoding="utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as e:
                raise ValueError(f"{rel} is not valid JSON after migration: {e}") from e


def migrate(
    home: Path,
    backups: Path,
    *,
    app_version: str | None = None,
    migrations: Mapping[int, Migration] = MIGRATIONS,
    target: int = CURRENT_DATA_VERSION,
    progress: Progress | None = None,
) -> dict[str, Any]:
    """Bring ``home`` to ``target`` (see the module docstring for the protocol).

    Returns ``{"state", "from", "to", "backup", "steps"}``. Raises :class:`DowngradeError`
    (nothing written) or :class:`MigrationFailed` (backup restored when possible).
    ``progress``: see :data:`Progress`.
    """
    report = progress or (lambda step, done, total: None)
    resumed = _recover_interrupted(home, progress)
    st = status(home, supported=target)
    if st.state == "newer_than_supported":
        raise DowngradeError(st.data_version or 0, target, home)
    if st.state == "current":
        return {"state": "current", "from": target, "to": target, "backup": None, "steps": []}
    if st.state == "new":
        home.mkdir(parents=True, exist_ok=True)
        _write_manifest(home, target, app_version)
        return {"state": "created", "from": None, "to": target, "backup": None, "steps": []}

    start = st.data_version or 0
    missing = [v for v in range(start, target) if v not in migrations]
    if missing:
        raise MigrationFailed(f"no migration from data version {missing[0]}", backup=None,
                              restored=True)
    reuse = resumed is not None and _backup_covers(resumed, start, target)
    backup = resumed if reuse and resumed is not None else create_backup(
        home, backups, from_version=start, to_version=target, app_version=app_version,
        progress=progress)
    _write_journal(home, backup, start, target)

    def tick() -> None:
        report(CHECKING_HOME, None, None)

    immutable_before = _immutable_listing(home, tick)
    steps = []
    try:
        for v in range(start, target):
            m = migrations[v]
            report(MIGRATING, None, None)
            m.apply(home)
            steps.append({"from": v, "to": v + 1, "description": m.description})
        _write_manifest(home, target, app_version)
        _verify_home(home, tick)
        if read_data_version(home) != target:
            raise ValueError("data_version not updated")
        if _immutable_listing(home, tick) != immutable_before:
            raise ValueError("a migration modified write-once revisions/results")
    except BaseException as e:
        try:
            restore(home, backup, progress=progress)
        except Exception as re:
            # the journal stays: the next start tries the restore again, never the migration
            raise MigrationFailed(
                f"migration failed ({e}) and the restore failed too ({re}); the backup is "
                f"intact at {backup}", backup=backup, restored=False) from e
        _clear_journal(home)
        raise MigrationFailed(f"migration failed at step {len(steps)} ({e}); the home was "
                              f"restored from {backup}", backup=backup, restored=True) from e
    _clear_journal(home)
    return {"state": "migrated", "from": start, "to": target, "backup": str(backup),
            "steps": steps, "resumed_after_interruption": resumed is not None}


def _backup_covers(backup: Path, start: int, target: int) -> bool:
    try:
        doc = _load_backup(backup)
    except (OSError, ValueError, json.JSONDecodeError):
        return False
    return doc.get("from_version") == start and doc.get("to_version") == target


# =========================================================================================
# CLI
# =========================================================================================
def _tell(line: str) -> None:
    """One line to stderr while waiting, never fatal: if no one reads stderr any more (a
    closed pipe), fd 2 is pointed at the null device so this and the final flush succeed and
    the command still ends with its own result; a line the stream cannot encode is escaped."""
    try:
        try:
            print(line, file=sys.stderr, flush=True)
        except UnicodeEncodeError:
            print(line.encode("ascii", "backslashreplace").decode("ascii"), file=sys.stderr,
                  flush=True)
    except (OSError, ValueError):
        try:
            null = os.open(os.devnull, os.O_WRONLY)
            os.dup2(null, sys.stderr.fileno())
            os.close(null)
        except (OSError, ValueError):
            pass


def _emit(obj: dict[str, Any], as_json: bool, text: str) -> None:
    print(json.dumps(obj) if as_json else text, flush=True)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m aeroforge.project.datastore",
                                 description="Versioned AeroForge home: migrate, back up, restore.")
    ap.add_argument("--json", action="store_true", help="machine-readable output (one line)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("status")
    s.add_argument("--home", type=Path, required=True)
    m = sub.add_parser("migrate")
    m.add_argument("--home", type=Path, required=True)
    m.add_argument("--backups", type=Path, required=True)
    m.add_argument("--app-version")
    b = sub.add_parser("backups")
    b.add_argument("--backups", type=Path, required=True)
    r = sub.add_parser("restore")
    r.add_argument("--home", type=Path, required=True)
    r.add_argument("--backups", type=Path, required=True)
    r.add_argument("--backup", required=True, help="backup directory name (see `backups`)")
    args = ap.parse_args(argv)
    j = args.json
    from aeroforge.service.home_lock import HomeInUseError, HomeLock, HomeLockUnavailable

    lock = None
    work: contextlib.AbstractContextManager[Any] = contextlib.nullcontext()
    try:
        if args.cmd in ("migrate", "restore"):  # never under a live service (DV-20)
            try:
                lock = HomeLock.acquire(
                    args.home, wait_s=HOME_LOCK_WAIT_S,
                    on_wait=lambda holder: _tell(
                        f"aeroforge-datastore: waiting for the home {args.home} ({holder})"),
                    on_activity=lambda rec: _tell(
                        f"{WAITING_PREFIX}{rec['progress']} (PID {rec['pid']})"))
                # report progress while this works, so a second datastore or server waits for it
                work = lock.activity("restore" if args.cmd == "restore" else "migration")
            except HomeLockUnavailable as e:  # DV-26: as the server does, go on and say so
                print(f"aeroforge-datastore: warning: no lock can be taken on the home "
                      f"({e.strerror}); not checking for a running service", file=sys.stderr)
        if args.cmd == "status":
            st = status(args.home)
            _emit(st.to_dict(), j, f"{st.home}: {st.state} (data version {st.data_version}, "
                                   f"supported {st.supported})")
            return EXIT_DOWNGRADE if st.state == "newer_than_supported" else 0
        if args.cmd == "migrate":
            with work as act:
                res = migrate(args.home, args.backups, app_version=args.app_version,
                              progress=act.update if act is not None else None)
            _emit({"ok": True, **res}, j, f"{res['state']}: {res['from']} -> {res['to']}"
                  + (f" (backup {res['backup']})" if res["backup"] else ""))
            return 0
        if args.cmd == "backups":
            items = list_backups(args.backups)
            _emit({"ok": True, "backups": items}, j,
                  "\n".join(f"{i['name']}{'' if i['intact'] else '  DAMAGED'}" for i in items)
                  or "no backups")
            return 0
        if args.cmd == "restore":
            name = args.backup
            if "/" in name or "\\" in name or name in {"", ".", ".."}:
                ap.error("--backup must be a backup directory name")
            with work as act:
                res = restore(args.home, args.backups / name,
                              progress=act.update if act is not None else None)
            _emit({"ok": True, **res}, j, f"restored {res['restored']} files from {name}")
            return 0
    except HomeInUseError as e:
        _emit({"ok": False, "error": "home_in_use", "message": str(e), "activity": e.activity},
              j, f"error: {e}")
        return EXIT_HOME_IN_USE
    except DowngradeError as e:
        _emit({"ok": False, "error": "newer_than_supported", "found": e.found,
               "supported": e.supported, "message": str(e)}, j, f"error: {e}")
        return EXIT_DOWNGRADE
    except MigrationFailed as e:
        _emit({"ok": False, "error": "migration_failed", "restored": e.restored,
               "backup": str(e.backup) if e.backup else None, "message": str(e)}, j, f"error: {e}")
        return 1
    except (OSError, ValueError, json.JSONDecodeError) as e:
        _emit({"ok": False, "error": "failed", "message": str(e)}, j, f"error: {e}")
        return 1
    finally:
        if lock is not None:
            lock.release()
    return 2


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
