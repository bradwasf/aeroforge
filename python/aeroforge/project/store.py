"""Project directory and content-addressed revision store (ARCHITECTURE.md §2).

Layout::

    <project>/
      project.json            {"format", "format_version", "id", "name", "created", "head"}
      revisions/<id>.json     immutable revision documents (content-addressed)
      approvals/<id>.json     human approval records
      results/                analysis result store (see results.py)
      reports/                generated reports
      log.jsonl               append-only, hash-chained event log
      log.head                hash of the last adopted line [+ announced line hashes]
      log.creating            staged project_created line (only while create is unfinished)
      log.intent              write-ahead intent of the last logged write with an effect (#51)
      .lock                   advisory lock file

A revision document is ``{"revision": {model_hash, parent, timestamp, author, author_kind,
message, schema_version}, "model": <canonical model dict>}``; its id is the SHA-256 of its
canonical JSON, so the id covers both the model and the metadata, and any tampering is
detected on read. ``model_hash`` (SHA-256 of the canonical model alone) identifies identical
models across revisions.

Status is ``draft`` until a *verified* approval exists. Every revision is created as a
draft; approval requires a :class:`~aeroforge.project.authority.HumanApprovalCapability`,
which only the human-facing service layer can mint (see ``authority.py`` for the trust
boundary and threat model). ``commit(approve=capability)`` is a
convenience for a human author and is refused for AI agents. An approval is valid only if the
hash-chained log holds a matching ``revision_approved`` entry (which carries the full record);
``approvals/<id>.json`` is a readable copy, and one without a matching log entry is rejected
with :class:`ApprovalIntegrityError`.

``log.jsonl`` is hash-chained: every line carries ``prev`` = SHA-256 of the previous line
(64 zeros for the first) and ``project`` = the random project id from ``project.json``;
``log.head`` holds the hash of the last line, so editing, deleting, reordering or importing
events from another project is detected by :meth:`Project.verify_log` (also run by
:meth:`Project.events` and before every write). Every revision file must have a
``revision_created`` entry, which also detects a truncated or deleted log. Approval records
carry the project id as well.

Crash consistency (write-ahead). Every append first announces the new line's hash in
``log.head`` (``<tip> <next>``), then appends and fsyncs the line, then moves ``log.head`` to
it; the event precedes the effect it describes (revision file, head move, approval copy).
The head move is written inside that window (before ``log.head`` moves), so after a
completed move ``project.json`` ``head`` must equal the head the log last recorded, and its
``name``/``created`` must equal the ``project_created`` event's (checked on every recovery).
:meth:`Project.create` stages its ``project_created`` line in ``log.creating`` before writing
``project.json``; recovery completes an interrupted creation.
On open, read and write the log is recovered under the project lock. Recovery adopts only
lines the store could have left in its crash window: announced in ``log.head``, chained, of
this project, consistent with the files on disk, and never ``log_resealed``. An announced
unterminated line is completed and an unparsable (torn) tail removed; the ``log_recovered``
record of a repair is announced first and written together with the repaired bytes in one
atomic replacement of ``log.jsonl``. Anything else is an integrity failure: every write then
fails closed with :class:`LogIntegrityError` until a human runs
``python -m aeroforge.project reseal-log <project>`` (:meth:`Project.reseal_log`, also
write-ahead). A crash during an ordinary write can therefore leave an event whose effect is
missing (e.g. ``revision_created`` without the file), never an effect without its event,
and a crash during a repair never leaves the repair unrecorded.

Files are read defensively. ``log.jsonl``, ``log.head``, ``log.creating``
and revision files are opened with ``O_NOFOLLOW``/``O_NONBLOCK`` and must be regular files, so
a planted symlink, FIFO or directory is reported, never followed or waited on.
Revision files go through one checked reader: regular, non-empty, JSON, shaped like a
revision, hashing to their id (:class:`RevisionUnreadableError` otherwise); a head must
also hold a model that validates (:meth:`Project.check_revision`). A log that cannot be
read for lack of permission is reported as such, not as damage. Without a
cross-process lock (``ProjectLock.cross_process``) nothing is repaired. A write whose
bytes are in place is never reported as failed: ``atomic_write`` cannot raise after its
rename, and once an event's line is appended and its effect done, a failed final ``log.head``
move leaves the announced state that recovery rolls forward, so the write is reported as done.

Effects described by an intent (#51). A write whose effect is files or a directory swap
(:meth:`Project.write_logged`, :meth:`Project.swap_logged`, and any :meth:`Project.log_effect`)
first stages its new content (temporary files next to the targets, or the complete staged
directory), then *arms* ``log.intent`` (one in-place write and ``fsync`` of a checksummed
record naming the event line's hash and, per file, the target, its temporary file and the
SHA-256 before and after; for a swap, the target, the staged directory's identity (device and
inode, kept by a rename) and the backup name), and only then announces and appends the line.
The intent is consulted only while its line is pending (announced, not adopted), so it never
needs clearing; a torn intent can only come from a crash while arming, before the line was
announced, so it is ignored. When recovery adopts a pending line whose intent is armed, it
settles the effect from what is on disk and records the outcome in its ``log_recovered``
record (``effect``: ``event``, ``kind``, ``outcome``):

* ``applied``: every target holds the new content (the swap's target is the staged directory);
* ``completed``: recovery rolled the rest forward from the staged content (a crash between the
  append and the end of the effect), inside the record's announcement window;
* ``not_applied`` / ``partially_applied``: the staged content is gone (an effect that failed
  in process, whose staged content was discarded) and the targets still hold the old content
  (backup of a swap restored); the log now says the event's change did not land;
* ``unknown``: an effect the store cannot inspect (``log_effect`` with a callable).

A target that holds neither its old nor its new content, or a staged path that holds
something else, is damage: :class:`LogIntegrityError`. An effect that fails in process is
aborted (staged content discarded, a swap's backup restored) and settled at once under the
lock, so its outcome is durable before the error reaches the caller; if it landed after all,
the write is reported as done. Head moves keep their own roll-forward
(``complete_head_move``) and arm no intent.

Head updates are compare-and-swap: committing with ``update_head=True`` requires the parent
to equal the current head, so two writers starting from the same head cannot silently
overwrite each other (the second gets :class:`HeadConflictError`).
"""

from __future__ import annotations

import contextlib
import errno
import hashlib
import json
import logging
import math
import os
import re
import secrets
import shutil
import tempfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from aeroforge.model.aircraft import Aircraft
from aeroforge.model.canonical import canonical_json, sha256_hex
from aeroforge.model.migrations import load_aircraft
from aeroforge.project.authority import HumanApprovalCapability, in_agent_context
from aeroforge.project.diff import Change, diff_models
from aeroforge.project.fsutil import (
    ProjectLock,
    ProjectWriteError,
    append_line,
    atomic_write,
    fsync_dir,
    open_regular,
    read_regular,
    read_shared,
    replace,
    sweep_stale,
    write_once,
)
from aeroforge.project.results import ResultStore
from aeroforge.textsafe import printable

__all__ = [
    "RECOVERY_HINT",
    "RESERVED_EVENTS",
    "STAGING_MIN_AGE_FLOOR_S",
    "STAGING_MIN_AGE_S",
    "Actor",
    "AgentApplied",
    "Approval",
    "ApprovalIntegrityError",
    "HeadConflictError",
    "LogIntegrityError",
    "LogWriteError",
    "PermissionDeniedError",
    "Project",
    "Revision",
    "RevisionNotFoundError",
    "RevisionUnreadableError",
]

FORMAT = "aeroforge-project"
FORMAT_VERSION = 1
_REV_ID = re.compile(r"^[0-9a-f]{64}$")
_PROJECT_ID = re.compile(r"^[0-9a-f]{32}$")


def _shown_head(value: Any) -> str:
    """A head for a message: a revision id or None as is, anything else (hand-edited text,
    possibly with control characters) never echoed."""
    if value is None or (isinstance(value, str) and _REV_ID.fullmatch(value)):
        return str(value)
    return "(not a revision id)"

AuthorKind = Literal["human", "ai_agent"]


class HeadConflictError(RuntimeError):
    """The project head moved since the caller read it."""


class ProjectExistsError(FileExistsError):
    """:meth:`Project.create` found a project (or, with ``exclusive=True``, any directory)
    already at its root. Raised before this call wrote anything there."""


class PermissionDeniedError(PermissionError):
    """The actor may not perform this action (e.g. an AI agent approving)."""


class RevisionNotFoundError(KeyError):
    pass


class RevisionUnreadableError(RuntimeError):
    """A revision file exists but is not a readable revision document: not a regular file
    (a directory, FIFO or symlink), empty, truncated or not JSON, not shaped like a revision,
    not its hash, or (for a head) holding a model that does not validate.
    The message names the revision id only, never a path."""


class LogWriteError(ProjectWriteError):
    """The event log could not be written. With the write-ahead protocol the change
    it would describe was not made."""


# ids of revisions whose model validated; ids are content hashes, so a verdict never goes stale
_VALID_MODELS: set[str] = set()
_logger = logging.getLogger("aeroforge.project")


class Actor(BaseModel):
    """Who performs an action."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    name: str = Field(min_length=1)
    kind: AuthorKind


class Revision(BaseModel):
    """Immutable revision metadata (the model is loaded separately)."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    id: str
    model_hash: str
    parent: str | None
    timestamp: str
    author: str
    author_kind: AuthorKind
    message: str
    schema_version: int


class AgentApplied(BaseModel):
    """Marker: an AI agent in the autonomous tier applied this revision (never human approval)."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    revision: str
    agent: str
    session: str | None = None
    """The assistant session (chat) that applied it, for session undo."""
    timestamp: str


class Approval(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    project: str
    """Id of the project whose human approved (``project.json`` ``id``): a record copied
    from another project does not verify."""
    revision: str
    approved_by: str
    approver_kind: Literal["human"]
    session: str
    """Session identifier of the human-facing layer that minted the capability."""
    timestamp: str
    note: str = ""


RECOVERY_HINT = (
    "Writes are refused until this is resolved. Inspect the project (and its backups), then "
    "run `python -m aeroforge.project verify-log <project>`; to archive the damaged log and "
    "start a new chain from its verified prefix, a human runs "
    "`python -m aeroforge.project reseal-log <project> --yes`."
)


#: Events written only by :class:`Project` itself; :meth:`Project.log_event` refuses them.
RESERVED_EVENTS: frozenset[str] = frozenset(
    {
        "project_created",
        "revision_created",
        "head_moved",
        "revision_approved",
        "approval_refused",
        "revision_agent_applied",
        "log_recovered",
        "log_resealed",
    }
)


class LogIntegrityError(RuntimeError):
    """``log.jsonl`` is not an intact hash chain, does not match ``log.head``, or does not
    account for every revision file. Writes fail closed while this holds."""


class ApprovalIntegrityError(RuntimeError):
    """An approval record has no matching entry in the verified log (or does not match it).
    The revision is not treated as approved."""


_ZERO = "0" * 64
#: Staged ``project_created`` line written by :meth:`Project.create` before ``project.json``.
CREATION_RECORD = "log.creating"
#: Write-ahead intent of the last logged write with an effect (#51).
INTENT_RECORD = "log.intent"
#: Least time [s] since its last modification before :meth:`Project.sweep_staging` removes a
#: staging leftover. A store write holds its staging for at most the time it takes to write
#: and fsync the content; one hour leaves a report build, which stages outside the project
#: lock, ample time.
STAGING_MIN_AGE_S = 3600.0
#: Least ``min_age_s`` :meth:`Project.sweep_staging` accepts: writers that stage outside the
#: project lock (a report build, the result store) are not excluded by it, only by the age.
STAGING_MIN_AGE_FLOOR_S = 60.0


@dataclass
class _Effect:
    """An effect run inside an event's announcement window. ``intent`` (JSON) is armed in
    ``log.intent`` before the announcement; None arms nothing (head moves). ``abort`` undoes
    what can be undone after ``run`` failed in process (discards staged content)."""

    run: Callable[[], None]
    intent: dict[str, Any] | None = None
    abort: Callable[[], None] | None = None
    cleanup: Callable[[], None] | None = None
    """Run after the event is complete (e.g. delete a swap's backup)."""


@dataclass
class _LogState:
    entries: list[dict[str, Any]]
    """Parsed, chain-verified complete lines."""
    hashes: list[str]
    """SHA-256 of each complete line (same order)."""
    end: int
    """Byte offset just after the last complete line."""
    torn: bytes
    """Bytes after the last newline (a crash leftover), usually empty."""
    head: str | None
    """First token of ``log.head``: hash of the last adopted line (None if missing)."""
    announced: list[str]
    """Further tokens of ``log.head``: hashes of lines announced for appending."""
    data: bytes
    """Raw content of ``log.jsonl``."""
    pid: str
    """Project id the lines were verified against."""

    @property
    def tip(self) -> str:
        return self.hashes[-1] if self.hashes else _ZERO


def _utcnow() -> str:
    return datetime.now(UTC).isoformat(timespec="microseconds")



def _swap_in(staged: Path, target: Path, backup: Path) -> None:
    """Move ``target`` (if any) to ``backup``, then ``staged`` to ``target``. If the second
    rename fails, the previous version is put back before the error propagates, so the target
    is never left missing (review of #68); the staged directory stays for recovery."""
    if os.path.lexists(target):
        replace(target, backup)
    try:
        replace(staged, target)
    except BaseException:
        if not os.path.lexists(target) and os.path.lexists(backup):
            with contextlib.suppress(OSError):
                replace(backup, target)
        raise

class Project:
    """A project directory. Open with :meth:`create` or :meth:`open`."""

    def __init__(self, root: Path, *, clock: Callable[[], str] = _utcnow) -> None:
        self.root = Path(root)
        self._clock = clock
        self._lock = ProjectLock(self.root)
        self.results = ResultStore(self.root / "results")

    # --- lifecycle ---------------------------------------------------------------
    @classmethod
    def create(
        cls,
        root: Path | str,
        name: str,
        *,
        clock: Callable[[], str] = _utcnow,
        exclusive: bool = False,
    ) -> Project:
        """Create an empty project at ``root`` (must not already contain one).

        With ``exclusive=True`` the call claims ``root`` itself with an exclusive ``mkdir``
        (its parent must exist): an existing directory, even an empty one or another
        creator's half-made one, is a :class:`ProjectExistsError` raised before anything is
        written. The directory is then this call's own, and a create that fails after the
        claim removes it again, so a refused create leaves the name free and a
        losing same-name creator never touches the winner's project.
        """
        root = Path(root)
        if not exclusive:
            root.mkdir(parents=True, exist_ok=True)
            return cls._create_in(root, name, clock)
        try:
            root.mkdir()
        except FileExistsError:
            raise ProjectExistsError("a project with this id already exists") from None
        try:
            return cls._create_in(root, name, clock)
        except ProjectExistsError:
            # another (non-exclusive) creator wrote into the claimed directory: its files are not
            # this call's to remove
            raise
        except BaseException:
            shutil.rmtree(root, ignore_errors=True)  # made by this call (the mkdir above)
            raise

    @classmethod
    def _create_in(cls, root: Path, name: str, clock: Callable[[], str]) -> Project:
        if (root / "project.json").exists():
            raise ProjectExistsError("the directory already contains a project")
        for f in ("log.jsonl", "log.head"):
            if (root / f).exists():  # never a crash state of create (see below)
                raise ProjectExistsError(f"the directory contains {f} without project.json")
        for d in ("revisions", "approvals", "results", "reports"):
            (root / d).mkdir(exist_ok=True)
        p = cls(root, clock=clock)
        with p._lock():
            pid, ts = secrets.token_hex(16), p._clock()
            doc = {
                "format": FORMAT,
                "format_version": FORMAT_VERSION,
                "id": pid,
                "name": name,
                "created": ts,
                "head": None,
            }
            line = canonical_json(
                {"ts": ts, "event": "project_created", "name": name, "project": pid, "prev": _ZERO}
            )
            # write-ahead: the event is durable in the staged creation record before
            # project.json exists; it is then moved into log.jsonl by the announce / write /
            # move protocol. A leftover record of a creation that never wrote project.json
            # is overwritten here (no project exists); one with project.json is completed by
            # recovery (_complete_creation).
            atomic_write(root / CREATION_RECORD, (line + "\n").encode("utf-8"))
            atomic_write(root / "project.json", _pretty(doc))
            p._complete_creation()
        return p

    @classmethod
    def open(cls, root: Path | str, *, clock: Callable[[], str] = _utcnow) -> Project:
        root = Path(root)
        doc = json.loads(read_shared(root / "project.json").decode("utf-8"))
        if doc.get("format") != FORMAT:
            # no path in the text: it reaches API errors and listing rows
            raise ValueError("project.json is not an AeroForge project (unknown 'format')")
        if doc.get("format_version") != FORMAT_VERSION:
            raise ValueError(f"unsupported project format_version {doc.get('format_version')}")
        p = cls(root, clock=clock)
        # roll crash leftovers forward now; real damage is reported by reads and writes
        # (opening must still work so that the project can be inspected and resealed).
        # Without a cross-process lock nothing is repaired: another process may be mid-write.
        # A lock or write the project refuses (read-only, a planted .lock) leaves the
        # project readable.
        if p._lock.cross_process and p._recovery_pending():
            with contextlib.suppress(LogIntegrityError, PermissionError, ProjectWriteError):
                p.recover_log()
        return p

    def _recovery_pending(self) -> bool:
        """Lock-free look ahead of :meth:`open`'s recovery: True unless the log is visibly
        consistent (no staged creation record, nothing announced or torn), the state in which
        :meth:`_recover_log` changes nothing. A healthy open therefore never waits for another
        writer's lock (reads do not queue behind writes); anything else, including a
        state seen mid-write or damage, takes the lock and recovers exactly as before."""
        try:
            stage = self.root / CREATION_RECORD
            if stage.is_symlink() or stage.exists():
                return True
            return bool(self._plan_recovery(self._scan_log()))
        except Exception:  # unsure (a write in flight, damage): the locked recovery decides
            return True

    def _project_doc(self) -> dict[str, Any]:
        return json.loads(read_shared(self.root / "project.json").decode("utf-8"))

    @property
    def name(self) -> str:
        return str(self._project_doc()["name"])

    @property
    def head(self) -> str | None:
        """Id of the current head revision (``None`` for an empty project)."""
        return self._project_doc()["head"]

    # --- revisions ---------------------------------------------------------------
    def commit(
        self,
        model: Aircraft | dict[str, Any],
        *,
        author: str,
        author_kind: AuthorKind,
        message: str,
        parent: str | Literal["head"] | None = "head",
        update_head: bool = True,
        approve: HumanApprovalCapability | None = None,
    ) -> Revision:
        """Store a new (draft) revision of ``model``.

        Parameters
        ----------
        parent
            Parent revision id; ``"head"`` (default) uses the current head.
        update_head
            Move the project head to the new revision. Requires ``parent`` to equal the
            current head at write time (compare-and-swap), else :class:`HeadConflictError`.
        approve
            A human approval capability to approve immediately (human authors only).
        """
        if approve is not None and author_kind != "human":
            self._log_refusal(None, "commit(approve=...) by an ai_agent author")
            raise PermissionDeniedError("AI-authored revisions are created as drafts only")
        if approve is not None and not isinstance(approve, HumanApprovalCapability):
            self._log_refusal(None, "commit(approve=...) without a HumanApprovalCapability")
            raise PermissionDeniedError("approve= requires a HumanApprovalCapability")
        aircraft = model if isinstance(model, Aircraft) else load_aircraft(model)
        model_dict = aircraft.to_canonical_dict()
        with self._lock():
            head = self.head
            par = head if parent == "head" else parent
            if par is not None:
                self._revision_path(par, must_exist=True)
            if update_head and par != head:
                raise HeadConflictError(f"parent {par} is not the current head {head}")
            meta = {
                "model_hash": sha256_hex(model_dict),
                "parent": par,
                "timestamp": self._clock(),
                "author": author,
                "author_kind": author_kind,
                "message": message,
                "schema_version": aircraft.schema_version,
            }
            doc = {"revision": meta, "model": model_dict}
            rev_id = sha256_hex(doc)
            # write-ahead: the event precedes the revision file it describes
            self._log(
                "revision_created",
                revision=rev_id,
                parent=par,
                author=author,
                author_kind=author_kind,
                message=message,
            )
            _land(write_once,
                  self.root / "revisions" / f"{rev_id}.json", canonical_json(doc).encode("utf-8"))
            if update_head:
                self._set_head(rev_id, expected=head)
            rev = Revision(id=rev_id, **meta)
            if approve is not None:
                self.approve(rev_id, approve)
        return rev

    def _revision_path(self, rev_id: str, must_exist: bool = False) -> Path:
        if not _REV_ID.match(rev_id or ""):
            raise RevisionNotFoundError(rev_id)
        p = self.root / "revisions" / f"{rev_id}.json"
        if must_exist and not p.exists():
            raise RevisionNotFoundError(rev_id)
        return p

    def _read_revision_doc(self, rev_id: str) -> dict[str, Any]:
        """The one checked reader of revision files: a regular file (never
        followed if a symlink, never waited on if a FIFO), non-empty, a JSON object with
        ``revision`` and ``model`` objects, hashing to ``rev_id``. Else
        :class:`RevisionUnreadableError`; :class:`RevisionNotFoundError` if there is no file."""
        p = self._revision_path(rev_id, must_exist=True)
        try:
            data = read_regular(p)
        except FileNotFoundError:
            raise RevisionNotFoundError(rev_id) from None
        except OSError as e:
            raise RevisionUnreadableError(
                f"revision {rev_id} is not a readable regular file "
                f"({printable(e.strerror or type(e).__name__)})") from None
        if not data.strip():
            raise RevisionUnreadableError(f"revision {rev_id} is empty")
        try:
            doc = json.loads(data, parse_constant=_no_constant)
        except (ValueError, RecursionError):
            raise RevisionUnreadableError(
                f"revision {rev_id} is truncated or not JSON") from None
        if not (isinstance(doc, dict) and isinstance(doc.get("revision"), dict)
                and isinstance(doc.get("model"), dict)):
            raise RevisionUnreadableError(f"revision {rev_id} is not a revision document")
        if sha256_hex(doc) != rev_id:
            raise RevisionUnreadableError(f"revision {rev_id} failed its integrity check")
        return doc

    def revision(self, rev_id: str) -> Revision:
        meta = self._read_revision_doc(rev_id)["revision"]
        try:
            return Revision(id=rev_id, **meta)
        except (ValidationError, TypeError):  # hashes to its id but is not one of ours
            raise RevisionUnreadableError(
                f"revision {rev_id} has invalid revision metadata") from None

    def model(self, rev_id: str | None = None) -> Aircraft:
        """Validated model of ``rev_id`` (default: head), migrated if stored at an older
        schema version."""
        rid = rev_id or self.head
        if rid is None:
            raise RevisionNotFoundError("project has no revisions")
        doc = self._read_revision_doc(rid)
        try:
            aircraft = load_aircraft(doc["model"])
        except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
            # it hashes to its id but its model does not validate
            raise RevisionUnreadableError(
                f"revision {rid} holds a model that does not validate") from None
        _VALID_MODELS.add(rid)
        return aircraft

    def check_revision(self, rev_id: str) -> None:
        """Read and verify ``rev_id`` and validate its model (once per id): what a head must
        pass. :class:`RevisionUnreadableError` or :class:`RevisionNotFoundError`."""
        self.revision(rev_id)
        if rev_id not in _VALID_MODELS:
            self.model(rev_id)

    def model_dict(self, rev_id: str | None = None) -> dict[str, Any]:
        """Stored canonical model document of ``rev_id`` (default: head), not migrated."""
        rid = rev_id or self.head
        if rid is None:
            raise RevisionNotFoundError("project has no revisions")
        return self._read_revision_doc(rid)["model"]

    def stray_revision_files(self) -> list[Path]:
        """Files in ``revisions/`` that are not revision documents (editor backups, sync
        conflict copies…); ignored by :meth:`revisions`."""
        return sorted(
            p
            for p in (self.root / "revisions").iterdir()
            if not (p.suffix == ".json" and _REV_ID.match(p.stem))
        )

    def revisions(self) -> list[Revision]:
        """All readable revisions, ordered by timestamp then id. Stray files are skipped (see
        :meth:`stray_revision_files`), and so are revision files the checked reader refuses
        (corrupt, empty, a FIFO or a directory: logged as warnings), so the list a head
        repair needs is always available."""
        out = []
        for p in (self.root / "revisions").glob("*.json"):
            if not _REV_ID.match(p.stem):
                continue
            try:
                out.append(self.revision(p.stem))
            except RevisionUnreadableError as e:
                _logger.warning("%s: skipped an unreadable revision: %s",
                                printable(self.root.name), printable(str(e)))
        return sorted(out, key=lambda r: (r.timestamp, r.id))

    def history(self, rev_id: str | None = None) -> list[Revision]:
        """Ancestry of ``rev_id`` (default head), newest first."""
        out: list[Revision] = []
        rid = rev_id or self.head
        while rid is not None:
            r = self.revision(rid)
            out.append(r)
            rid = r.parent
        return out

    def set_head(self, rev_id: str, *, expected: str | Literal["any"] | None = "any") -> None:
        """Move the head (e.g. check out an older revision). ``expected`` enables CAS. The
        target is read, verified and its model validated under the lock before the head is
        written, so the head never names an unreadable revision."""
        with self._lock():
            self.check_revision(rev_id)
            self._set_head(rev_id, expected=self.head if expected == "any" else expected)

    def clear_head(self, *, expected: str | Literal["any"] | None = "any") -> None:
        """Back to no head, the state of a project created without a model (an undo of
        everything since then, e.g. agent session undo). Revisions are kept."""
        with self._lock():
            self._set_head(None, expected=self.head if expected == "any" else expected)

    def _set_head(self, rev_id: str | None, *, expected: str | None) -> None:
        doc = self._project_doc()
        if doc["head"] != expected:
            raise HeadConflictError(f"head is {doc['head']}, expected {expected}")
        doc["head"] = rev_id
        # write-ahead, and the effect lies inside the announcement window: log.head moves to
        # the event only after project.json is written, so after a completed move
        # project.json head must equal the logged target
        self._write_event(
            "head_moved",
            {"revision": rev_id, "previous": expected},
            effect=lambda: _land(atomic_write, self.root / "project.json", _pretty(doc)),
        )

    # --- approval ----------------------------------------------------------------
    def approve(self, rev_id: str, capability: HumanApprovalCapability, note: str = "") -> Approval:
        """Approve a revision with a human approval capability (see ``authority.py``).

        Self-asserted identities (e.g. an :class:`Actor`) are refused, as is any call made in
        agent context; refusals are recorded as ``approval_refused`` log events. The
        ``revision_approved`` event, carrying the full record, is written to the log first
        (write-ahead), then the readable copy ``approvals/<id>.json``. An existing approval
        file without a matching log entry is replaced (and the replacement is logged).
        """
        self._revision_path(rev_id, must_exist=True)
        if not isinstance(capability, HumanApprovalCapability):
            self._log_refusal(rev_id, "no HumanApprovalCapability")
            raise PermissionDeniedError(
                "approval requires a HumanApprovalCapability minted by the human-facing layer"
            )
        if in_agent_context():
            self._log_refusal(rev_id, "agent context")
            raise PermissionDeniedError("revisions cannot be approved in agent context")
        path = self.root / "approvals" / f"{rev_id}.json"
        with self._lock():
            replaced = False
            try:
                existing = self.approval(rev_id)
            except ApprovalIntegrityError:
                existing, replaced = None, True
            if existing is not None:
                if not path.exists():  # crash after the log entry: restore the copy
                    _land(atomic_write, path,
                          canonical_json(existing.model_dump()).encode("utf-8"))
                return existing
            ap = Approval(
                project=self.project_id,
                revision=rev_id,
                approved_by=capability.name,
                approver_kind="human",
                session=capability.session,
                timestamp=self._clock(),
                note=note,
            )
            record = ap.model_dump()
            extra = {"replaced_unverified_record": True} if replaced else {}
            self._log(
                "revision_approved",
                revision=rev_id,
                approved_by=capability.name,
                approver_kind="human",
                session=capability.session,
                approval_sha256=sha256_hex(record),
                approval=record,
                **extra,
            )
            _land(atomic_write, path, canonical_json(record).encode("utf-8"))
        return ap

    def _log_refusal(self, rev_id: str | None, reason: str) -> None:
        """Best effort: a refusal must be raised even if the log cannot be written."""
        with contextlib.suppress(LogIntegrityError, OSError), self._lock():
            self._log("approval_refused", revision=rev_id, reason=reason)

    def approval(self, rev_id: str) -> Approval | None:
        """The verified approval of ``rev_id``, or None.

        Raises :class:`ApprovalIntegrityError` if ``approvals/<id>.json`` exists without a
        matching ``revision_approved`` entry in the verified log (hand-written, copied or
        edited), and :class:`LogIntegrityError` if the log itself is damaged.
        """
        path = self.root / "approvals" / f"{self._revision_path(rev_id).stem}.json"
        pid = self.project_id
        entries = self._verified_state().entries  # a damaged log is reported first
        try:
            on_disk: Approval | None = Approval.model_validate_json(read_shared(path))
        except FileNotFoundError:
            on_disk = None
        except ValidationError as e:
            raise ApprovalIntegrityError(
                f"approval for {rev_id} failed its integrity check: approvals/{rev_id}.json is "
                "not a valid approval record of this project, so it was not written by "
                "Project.approve (hand-written or from an older build). The revision is NOT "
                "approved; delete the file or have a human approve the revision."
            ) from e
        if on_disk is not None and on_disk.revision != rev_id:  # copied onto another id
            raise ApprovalIntegrityError(
                f"approval for {rev_id} failed its integrity check: the record names "
                f"revision {on_disk.revision}"
            )
        if on_disk is not None and on_disk.project != pid:  # copied from another project
            raise ApprovalIntegrityError(
                f"approval for {rev_id} failed its integrity check: the record belongs to "
                "another project"
            )
        event = None
        for e in entries:
            if e.get("event") == "revision_approved" and e.get("revision") == rev_id:
                event = e  # the last one wins
        if event is None:
            if on_disk is None:
                return None
            raise ApprovalIntegrityError(
                f"approval for {rev_id} failed its integrity check: approvals/{rev_id}.json has "
                "no matching revision_approved entry in the verified project log, so it was not "
                "written by Project.approve (hand-written or copied). The revision is NOT "
                "approved; delete the file or have a human approve the revision."
            )
        logged = event.get("approval")
        if logged is not None:
            try:
                ap = Approval.model_validate(logged)
            except ValidationError as e:
                raise ApprovalIntegrityError(
                    f"approval for {rev_id} failed its integrity check: logged record invalid"
                ) from e
            if (
                ap.revision != rev_id
                or ap.project != pid
                or sha256_hex(ap.model_dump()) != event.get("approval_sha256")
            ):
                raise ApprovalIntegrityError(
                    f"approval for {rev_id} failed its integrity check: logged record mismatch"
                )
        elif on_disk is None:  # legacy entry: only the record's hash was logged, not the record body
            raise ApprovalIntegrityError(
                f"approval for {rev_id} failed its integrity check: the log records an "
                "approval but approvals/{rev_id}.json is missing"
            )
        else:
            ap = on_disk
        if on_disk is not None and sha256_hex(on_disk.model_dump()) != event.get("approval_sha256"):
            raise ApprovalIntegrityError(
                f"approval for {rev_id} failed its integrity check: approvals/{rev_id}.json "
                "does not match the logged approval"
            )
        return ap

    def status(self, rev_id: str) -> Literal["draft", "agent_applied", "approved"]:
        """``approved`` only for a verified approval (see :meth:`approval`, which raises on
        an approval file that the log does not confirm); ``agent_applied`` if an AI agent in
        the autonomous ``agent`` tier committed it and moved the head (*not* human-reviewed);
        else ``draft``. An agent-applied revision is never ``approved`` until a human
        approves it through :meth:`approve`."""
        if self.approval(rev_id) is not None:
            return "approved"
        return "agent_applied" if self.agent_applied(rev_id) is not None else "draft"

    # --- agent-applied marker (autonomous agent tier) ---------------------------------
    def mark_agent_applied(self, rev_id: str, *, agent: str, session: str | None) -> AgentApplied:
        """Record that an AI agent applied ``rev_id`` (committed it and moved the head).

        Only revisions authored by an ``ai_agent`` can carry the marker. It is a label, not
        a permission: approval still needs :meth:`approve` with a human capability. Like an
        approval, the ``revision_agent_applied`` event is written first (write-ahead), then
        the readable copy ``agent_applied/<id>.json``.
        """
        rev = self.revision(rev_id)
        if rev.author_kind != "ai_agent":
            raise PermissionDeniedError("only AI-authored revisions are marked agent_applied")
        with self._lock():
            existing = self.agent_applied(rev_id)
            if existing is not None:
                return existing
            rec = AgentApplied(revision=rev_id, agent=agent, session=session,
                               timestamp=self._clock())
            self._log("revision_agent_applied", revision=rev_id, agent=agent, session=session)
            _land(atomic_write, self.root / "agent_applied" / f"{rev_id}.json",
                  canonical_json(rec.model_dump()).encode("utf-8"))
        return rec

    def agent_applied(self, rev_id: str) -> AgentApplied | None:
        p = self.root / "agent_applied" / f"{self._revision_path(rev_id).stem}.json"
        try:
            rec = AgentApplied.model_validate_json(read_shared(p))
        except FileNotFoundError:
            return None
        if rec.revision != rev_id:
            raise RuntimeError(f"agent_applied record for {rev_id} failed its integrity check")
        return rec

    # --- diff and log ------------------------------------------------------------
    def diff(self, old: str, new: str) -> list[Change]:
        """Structural diff between two revisions' models (JSON-pointer paths, SI units)."""
        return diff_models(self.model_dict(old), self.model_dict(new))

    def log_event(self, event: str, **data: Any) -> None:
        """Append an event to ``log.jsonl`` (for service-layer use).

        Event names the store itself writes (:data:`RESERVED_EVENTS`, e.g.
        ``revision_approved``) are refused, so this API cannot forge them. The name must be
        an exact ``str`` (a subclass could hash differently from the name it serialises to).
        """
        self._check_event(event, data)
        with self._lock():
            self._log(event, **data)

    @staticmethod
    def _check_event(event: str, data: dict[str, Any]) -> None:
        if type(event) is not str or any(type(k) is not str for k in data):
            raise TypeError("event names and field names must be str")
        if event in RESERVED_EVENTS:
            raise PermissionDeniedError(f"event {event!r} is written only by the project store")
        if "prev" in data or "ts" in data or "project" in data:
            raise ValueError("'prev', 'ts' and 'project' are set by the log")

    def log_effect(self, event: str, effect: Callable[[], None], **data: Any) -> None:
        """Log ``event`` and run ``effect`` (a change on disk) as one write-ahead step under
        the project lock: the event is announced and appended first, ``effect`` runs inside
        the announcement window, then ``log.head`` moves to the event. A failed append means
        no change. The store cannot inspect a callable, so its intent is ``opaque``:
        a crash or failure inside ``effect`` is recorded with the outcome ``unknown`` (#51);
        prefer :meth:`write_logged` or :meth:`swap_logged`, whose effects recovery settles.
        Same name rules as :meth:`log_event`."""
        self._check_event(event, data)
        with self._lock():
            self._write_event(event, data,
                              prepare=lambda: _Effect(run=effect, intent={"kind": "opaque"}))

    def write_logged(self, files: dict[Path, bytes], event: str, **data: Any) -> None:
        """Write ``files`` (each atomically) and log ``event`` as one write-ahead step (see
        :meth:`log_effect`). The new contents are staged as temporary files next to their
        targets and described in ``log.intent`` before the event is announced, so a crash
        at any point after the append is rolled forward by recovery and a failure in process
        is recorded as not applied (#51). Every file must lie inside the project."""
        self._check_event(event, data)
        with self._lock():
            self._write_event(event, data, prepare=lambda: self._stage_files(files))

    def swap_logged(self, staged: Path, target: Path, event: str, **data: Any) -> None:
        """Put the complete directory ``staged`` in place of ``target`` (moved aside to a
        hidden ``.old-<name>-<token>`` backup, deleted afterwards) and log ``event``, as one
        write-ahead step with a ``swap`` intent: recovery completes an interrupted swap from
        the staged directory, or restores the backup when the swap was aborted (#51). Both
        must be inside the project, in the same directory, and ``staged`` a hidden name."""
        self._check_event(event, data)
        with self._lock():
            self._write_event(event, data, prepare=lambda: self._stage_swap(staged, target))

    def _rel(self, path: Path) -> str:
        """``path`` relative to the project root, POSIX-style; ValueError if outside it."""
        path = Path(path)
        real = Path(os.path.realpath(path.parent)) / path.name  # /var vs /private/var
        try:
            rel = real.relative_to(os.path.realpath(self.root))
        except ValueError:
            rel = Path("..")
        if not rel.parts or ".." in rel.parts:
            raise ValueError(f"{printable(path.name)} is not inside the project")
        return rel.as_posix()

    def _stage_files(self, files: dict[Path, bytes]) -> _Effect:
        """Stage ``files`` (caller holds the lock, recovery has run): write each new content
        to a temporary file in its target's directory and fsync it; describe them."""
        staged: list[tuple[Path, Path, bytes]] = []

        def discard() -> None:
            for _target, tmp, _content in staged:
                with contextlib.suppress(OSError):
                    os.unlink(tmp)

        entries = []
        try:
            for path, content in files.items():
                path = Path(path)
                rel = self._rel(path)
                path.parent.mkdir(parents=True, exist_ok=True)
                before = _file_sha(path)
                fd, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.",
                                            suffix=".tmp")
                tmp = Path(name)
                staged.append((path, tmp, content))
                with os.fdopen(fd, "wb") as f:
                    f.write(content)
                    f.flush()
                    os.fsync(f.fileno())
                entries.append({"path": rel, "tmp": self._rel(tmp), "before": before,
                                "after": hashlib.sha256(content).hexdigest()})
        except BaseException:
            discard()
            raise

        def run() -> None:
            for target, tmp, content in staged:
                _land(lambda t, _d, src=tmp: _rename_into(src, t), target, content)

        return _Effect(run=run, intent={"kind": "files", "files": entries}, abort=discard)

    def _stage_swap(self, staged: Path, target: Path) -> _Effect:
        staged, target = Path(staged), Path(target)
        backup = target.parent / f".old-{target.name}-{secrets.token_hex(8)}"
        if staged.parent != target.parent or not staged.name.startswith("."):
            raise ValueError("the staged directory must be a hidden sibling of the target")
        st = os.lstat(staged)
        if not _stat_is_dir(st):
            raise ValueError("the staged path is not a directory")
        intent = {"kind": "swap", "target": self._rel(target), "staged": self._rel(staged),
                  "backup": self._rel(backup), "staged_id": [st.st_dev, st.st_ino]}

        def run() -> None:
            _swap_in(staged, target, backup)

        def abort() -> None:
            try:
                if os.path.lexists(staged):  # away first (one rename), so it is never rolled forward
                    gone = staged.parent / f".aborted-{secrets.token_hex(8)}"
                    replace(staged, gone)
                    shutil.rmtree(gone, ignore_errors=True)
            finally:
                # Put the previous version back even if moving the staged directory aside
                # failed (review of #68): the target is never left missing. "Old target plus
                # staged directory" is a state the next recovery rolls forward.
                if not os.path.lexists(target) and os.path.lexists(backup):
                    replace(backup, target)

        return _Effect(run=run, intent=intent, abort=abort,
                       cleanup=lambda: shutil.rmtree(backup, ignore_errors=True))

    def log_integrity(self) -> str | None:
        """``None`` if the log verifies (after crash recovery), else why not: the
        :class:`LogIntegrityError` message."""
        try:
            self.verify_log()
        except LogIntegrityError as e:
            return str(e)
        return None

    # --- log internals -------------------------------------------------------------
    @property
    def _log_path(self) -> Path:
        return self.root / "log.jsonl"

    @property
    def _head_path(self) -> Path:
        return self.root / "log.head"

    @property
    def project_id(self) -> str:
        """Random identity of this project, created by :meth:`create` and stored in
        ``project.json``. Every log event and approval record carries it."""
        pid = self._project_doc().get("id")
        if not isinstance(pid, str) or not _PROJECT_ID.match(pid):
            raise LogIntegrityError(f"project.json has no valid project id. {RECOVERY_HINT}")
        return pid

    def _parse_lines(self, data: bytes, pid: str) -> tuple[list[dict[str, Any]], list[str], int]:
        """Chain-verify the complete lines of ``data``: (entries, line hashes, byte offset
        after the last complete line). Raises :class:`LogIntegrityError` on a line that is not
        JSON, does not chain, or belongs to another project."""
        entries: list[dict[str, Any]] = []
        hashes: list[str] = []
        prev, pos, lineno = _ZERO, 0, 0
        while (nl := data.find(b"\n", pos)) >= 0:
            raw, pos, lineno = data[pos:nl], nl + 1, lineno + 1
            if not raw.strip():
                continue
            try:
                line = raw.decode("utf-8")
                obj = _load_record(line)
            except ValueError as e:
                raise LogIntegrityError(
                    f"log.jsonl line {lineno}: not valid JSON. {RECOVERY_HINT}"
                ) from e
            if not isinstance(obj, dict) or obj.get("prev") != prev:
                raise LogIntegrityError(
                    f"log.jsonl line {lineno}: broken hash chain. {RECOVERY_HINT}"
                )
            if obj.get("project") != pid:
                raise LogIntegrityError(
                    f"log.jsonl line {lineno}: the event belongs to another project (copied "
                    f"from another project's log?). {RECOVERY_HINT}"
                )
            prev = _sha(line)
            entries.append(obj)
            hashes.append(prev)
        return entries, hashes, pos

    def _scan_log(self) -> _LogState:
        """Parse and chain-verify the complete lines of ``log.jsonl`` (no repair)."""
        pid = self.project_id
        data = _read_log_file(self._log_path) or b""
        entries, hashes, end = self._parse_lines(data, pid)
        raw = _read_log_file(self._head_path)
        try:
            tokens = [] if raw is None else raw.decode("utf-8").split()
        except UnicodeDecodeError:
            raise LogIntegrityError(f"log.head is malformed. {RECOVERY_HINT}") from None
        if any(not _REV_ID.match(t) for t in tokens):
            raise LogIntegrityError(f"log.head is malformed. {RECOVERY_HINT}")
        head = tokens[0] if tokens else None
        return _LogState(entries, hashes, end, data[end:], head, tokens[1:], data, pid)

    def _adoptable(self, e: dict[str, Any], first: bool) -> str | None:
        """Why ``e`` (a pending line announced in ``log.head``) cannot have been written by
        the store in its crash window, or None if its on-disk effect (if any) is
        consistent with it. ``log_resealed`` is never adopted (only :meth:`reseal_log`
        completes it)."""
        ev = e.get("event")
        if ev == "log_resealed":
            return "log_resealed is written only by reseal-log"
        if ev == "project_created":
            return None if first else "project_created after the first line"
        if ev == "revision_created":
            rid = str(e.get("revision"))
            if not _REV_ID.match(rid):
                return "revision_created without a revision id"
            p = self.root / "revisions" / f"{rid}.json"
            if p.exists() and not self._revision_intact(rid):
                return "revision file does not match its id"
            return None
        if ev == "head_moved":
            target = e.get("revision")
            rid = str(target)
            if target is not None and not (_REV_ID.match(rid) and self._revision_intact(rid)):
                return "head_moved to a missing or damaged revision"
            if self._project_doc().get("head") not in (e.get("previous"), target):
                return "project.json head matches neither side of head_moved"
            return None
        if ev == "revision_approved":
            rid = str(e.get("revision"))
            try:
                ap = Approval.model_validate(e.get("approval"))
            except ValidationError:
                return "revision_approved without a valid approval record"
            if (
                ap.revision != rid
                or ap.project != self.project_id
                or sha256_hex(ap.model_dump()) != e.get("approval_sha256")
            ):
                return "approval record does not match the event or this project"
            if not (_REV_ID.match(rid) and self._revision_intact(rid)):
                return "approval of a missing or damaged revision"
            path = self.root / "approvals" / f"{rid}.json"
            if path.exists() and read_shared(path) != canonical_json(ap.model_dump()).encode():
                return "approval file does not match the event"
            return None
        return None  # events without an on-disk effect: the announcement vouches for them

    def _revision_intact(self, rid: str) -> bool:
        try:
            self._read_revision_doc(rid)
        except (OSError, ValueError, RuntimeError, RevisionNotFoundError):
            return False
        return True

    def _plan_recovery(self, st: _LogState) -> list[str]:
        """Repairs needed to make ``st`` consistent (crash leftovers only); raises
        :class:`LogIntegrityError` for anything a crash cannot produce.

        A crash leftover is a line the store announced in ``log.head`` (``<tip> <next>…``)
        before appending it: complete lines after the tip must be exactly the announced
        ones, chained, of this project, and consistent with what is on disk (see
        :meth:`_adoptable`); an unterminated last line must be the next announced line; an
        unparsable tail is a torn append and is removed (and recorded).
        """
        damage = "log.head does not match the log (the log was truncated, extended or replaced)"
        actions: list[str] = []
        head = _ZERO if st.head is None else st.head
        if head == _ZERO:
            k = 0
        elif head in st.hashes:
            k = st.hashes.index(head) + 1
        else:
            raise LogIntegrityError(f"{damage}. {RECOVERY_HINT}")
        pending = st.hashes[k:]
        if pending != st.announced[: len(pending)] or len(pending) > len(st.announced):
            raise LogIntegrityError(f"{damage}. {RECOVERY_HINT}")
        for i, e in enumerate(st.entries[k:]):
            why = _not_canonical(e, st.hashes[k + i]) or self._adoptable(e, first=k + i == 0)
            if why:
                raise LogIntegrityError(f"log.jsonl: {why}; not adopted. {RECOVERY_HINT}")
        if st.torn:
            try:
                obj = _load_record(st.torn.decode("utf-8"))
            except ValueError:
                obj = None  # unparsable: an incomplete append
            if isinstance(obj, dict):
                nxt = st.announced[len(pending)] if len(st.announced) > len(pending) else None
                if obj.get("prev") != st.tip:
                    raise LogIntegrityError(
                        f"log.jsonl: unterminated last line does not chain. {RECOVERY_HINT}"
                    )
                if _sha(st.torn.decode("utf-8")) != nxt or obj.get("project") != st.pid:
                    raise LogIntegrityError(
                        "log.jsonl: unterminated last line was not announced in log.head. "
                        f"{RECOVERY_HINT}"
                    )
                why = _not_canonical(obj, nxt) or self._adoptable(obj, first=not st.hashes)
                if why:
                    raise LogIntegrityError(f"log.jsonl: {why}; not adopted. {RECOVERY_HINT}")
                actions.append("complete_unterminated_line")
            else:
                actions.append("truncate_torn_tail")
        if pending or "complete_unterminated_line" in actions:
            actions.append("roll_head_forward")
        pend = list(pending)
        if "complete_unterminated_line" in actions:
            pend.append(st.announced[len(pending)])
        intent = self._pending_intent(st, pend)
        if intent is not None:
            self._plan_effect(intent)  # raises on damage
            actions.append("settle_effect")
        entries = list(st.entries)
        if "complete_unterminated_line" in actions:
            entries.append(json.loads(st.torn.decode("utf-8")))
        self._check_revisions_logged(entries)  # reported first: the most specific message
        self._check_identity(entries)
        if self._head_to_complete(entries, k) is not None:
            actions.append("complete_head_move")
        return actions

    def _check_identity(self, entries: list[dict[str, Any]]) -> None:
        """``project.json`` ``name`` and ``created`` must be those the log records for
        this project (``project_created``: its ``name`` and ``ts``; a later ``log_resealed``
        restates them). A ``project.json`` edited or copied over another project's log, or a
        log copied under another ``project.json`` of the same id, differs here. Projects
        that share an id *and* these fields (a byte copy of a directory) cannot be told
        apart without a keyed secret (see docs/modules/graph.md, approval threat-model limits)."""
        doc = self._project_doc()
        ident: tuple[Any, Any] | None = None
        for e in entries:
            if e.get("event") == "project_created":
                ident = (e.get("name"), e.get("ts"))
            elif e.get("event") == "log_resealed" and "name" in e:
                ident = (e.get("name"), e.get("created"))
        if ident is not None and ident != (doc.get("name"), doc.get("created")):
            raise LogIntegrityError(
                "project.json name/created do not match the project_created event of the log "
                f"(project.json edited, or another project's log or project.json copied in). "
                f"{RECOVERY_HINT}"
            )

    def _head_to_complete(
        self, entries: list[dict[str, Any]], k: int
    ) -> tuple[str | None, str | None] | None:
        """``project.json`` ``head`` must be the head the log last recorded
        (``head_moved``; a ``log_recovered`` that completed a head move; ``log_resealed``;
        ``None`` after ``project_created``). Returns ``(target, previous)`` when the head
        move still has to be written: the recording event is a line adopted by this recovery
        (index >= ``k``, the crash window: the store moves ``log.head`` only after writing
        ``project.json``) and ``project.json`` still names its ``previous``. Raises
        :class:`LogIntegrityError` for any other mismatch."""
        _any = object()
        expect: Any = None
        previous: Any = _any
        at = -1
        for i, e in enumerate(entries):
            ev = e.get("event")
            if ev == "project_created":
                expect, previous, at = None, _any, i
            elif ev == "head_moved" or (ev == "log_recovered" and "head" in e):
                key = "revision" if ev == "head_moved" else "head"
                expect, previous, at = e.get(key), e.get("previous"), i
            elif ev == "log_resealed":
                # reseals written before key /4 did not record the head: no assertion
                expect, previous, at = e.get("head", _any), _any, i
        actual = self._project_doc().get("head")
        if expect is _any or actual == expect:
            return None
        if at >= k and previous is not _any and actual == previous:
            return (expect, previous)
        raise LogIntegrityError(
            f"project.json head {_shown_head(actual)} is not the head recorded in the log "
            f"({_shown_head(expect)}): the "
            f"head was moved without a head_moved event (edited or copied project.json?). "
            f"{RECOVERY_HINT}"
        )

    def _recover_log(self) -> _LogState:
        """Repair crash leftovers (caller holds the lock); returns the consistent state.

        Write-ahead and idempotent: the ``log_recovered`` record is announced in
        ``log.head`` first; a repair that removes or adds bytes (torn tail, missing newline)
        is written together with the record in one atomic replacement of ``log.jsonl``; then
        ``log.head`` moves to the record. A crash at any step leaves a state that the next
        recovery repairs again, and no repair is ever on disk without its record.
        """
        self._complete_creation(after_crash=True)
        st = self._scan_log()
        actions = self._plan_recovery(st)
        if not actions:
            return st
        record: dict[str, Any] = {"actions": actions}
        move: tuple[str | None, str | None] | None = None
        if "complete_head_move" in actions:
            k = 0 if st.head in (None, _ZERO) else st.hashes.index(str(st.head)) + 1
            entries = list(st.entries)
            if "complete_unterminated_line" in actions:
                entries.append(json.loads(st.torn.decode("utf-8")))
            move = self._head_to_complete(entries, k)
            assert move is not None
            record["head"], record["previous"] = move
        settle: Callable[[], None] | None = None
        if "settle_effect" in actions:
            # the pending lines, as _plan_recovery verified them: the complete lines after the
            # adopted head, plus the unterminated line it completes
            k0 = 0 if st.head in (None, _ZERO) else st.hashes.index(str(st.head)) + 1
            pend = st.announced[: len(st.hashes) - k0 + ("complete_unterminated_line" in actions)]
            intent = self._pending_intent(st, pend)
            assert intent is not None
            outcome, missing, settle = self._plan_effect(intent)
            record["effect"] = {"event": intent["line"], "kind": intent["kind"],
                                "outcome": outcome}
            if missing:
                record["effect"]["not_applied"] = missing
        base, chain = st.data[: st.end], list(st.hashes)
        if "truncate_torn_tail" in actions:
            # verified above: the trailing bytes are unterminated and not a complete entry
            record["torn_bytes"] = len(st.torn)
            record["torn_sha256"] = hashlib.sha256(st.torn).hexdigest()
        if "complete_unterminated_line" in actions:
            base = st.data + b"\n"
            chain.append(_sha(st.torn.decode("utf-8")))
        tip = chain[-1] if chain else _ZERO
        line = self._event_line("log_recovered", record, prev=tip, pid=st.pid)
        old_tip = _ZERO if st.head is None else st.head
        k = 0 if old_tip == _ZERO else chain.index(old_tip) + 1
        announced = [*chain[k:], _sha(line)]
        atomic_write(self._head_path, (" ".join([old_tip, *announced]) + "\n").encode())
        if base != st.data:
            atomic_write(self._log_path, base + line.encode("utf-8") + b"\n")
        else:
            append_line(self._log_path, line)
        if settle is not None:  # roll forward / restore, inside the window (#51)
            settle()
        if move is not None:  # the effect, inside the announcement window as in _set_head
            doc = self._project_doc()
            doc["head"] = move[0]
            atomic_write(self.root / "project.json", _pretty(doc))
        atomic_write(self._head_path, (_sha(line) + "\n").encode())
        return self._scan_log()

    def _complete_creation(self, *, after_crash: bool = False) -> None:
        """Finish a :meth:`create` interrupted after ``project.json`` was written (caller
        holds the lock): move the staged ``project_created`` line into the empty log with the
        announce / write / move protocol, then delete the staged record. The record must be
        this project's creation event (id, name and ``created`` of ``project.json``);
        anything else is damage. When recovery does this (``after_crash``), a
        ``log_recovered`` record (``complete_creation``) is written with the line."""
        stage = self.root / CREATION_RECORD
        raw = _read_log_file(stage)
        if raw is None:
            return
        doc = self._project_doc()
        try:
            obj = _load_record(raw.decode("utf-8"))
        except ValueError:
            obj = None
        if not (
            raw.endswith(b"\n")
            and raw.count(b"\n") == 1
            and isinstance(obj, dict)
            and obj.get("event") == "project_created"
            and obj.get("prev") == _ZERO
            and obj.get("project") == self.project_id
            and obj.get("name") == doc.get("name")
            and obj.get("ts") == doc.get("created")
            and canonical_json(obj).encode("utf-8") + b"\n" == raw
        ):
            raise LogIntegrityError(
                f"{CREATION_RECORD} is not this project's creation record. {RECOVERY_HINT}"
            )
        data = _read_log_file(self._log_path) or b""
        if not data:
            hashes = [_sha(raw[:-1].decode("utf-8"))]
            out = raw
            if after_crash:
                rec = self._event_line(
                    "log_recovered",
                    {"actions": ["complete_creation"]},
                    prev=hashes[0],
                    pid=self.project_id,
                )
                hashes.append(_sha(rec))
                out += rec.encode("utf-8") + b"\n"
            atomic_write(self._head_path, (" ".join([_ZERO, *hashes]) + "\n").encode())
            atomic_write(self._log_path, out)
            atomic_write(self._head_path, (hashes[-1] + "\n").encode())
        elif not data.startswith(raw):
            raise LogIntegrityError(
                f"{CREATION_RECORD} does not match the first line of log.jsonl. {RECOVERY_HINT}"
            )
        stage.unlink()

    def _verified_state(self) -> _LogState:
        """Recovered, verified log state. Falls back to a read-only check (no repair; crash
        leftovers tolerated) when the project lock cannot be taken (read-only access).

        A log that is visibly consistent (see :meth:`_consistent_snapshot`) is verified
        without the lock, so reads do not queue behind another writer; anything
        else, including a snapshot taken mid-write that looks damaged, is recovered and
        verified under the lock as before."""
        st0 = self._consistent_snapshot()
        if st0 is not None:
            return st0
        try:
            if not self._lock.cross_process:  # never repair without it
                raise PermissionError("no cross-process lock")
            with self._lock():
                st = self._recover_log()
                # Under the lock: the entries and the listing of revisions/ come from one
                # instant. Checked after the lock was released, a writer could log and write
                # new revisions in between, and a healthy project read as truncated ("N
                # revision file(s) have no revision_created event"; found by the parallel
                # gate in verify_web_store_merge.py's live races).
                self._check_revisions_logged(st.entries)
                return st
        except (PermissionError, ProjectWriteError):  # read-only, planted .lock
            st = self._scan_log()
            actions = self._plan_recovery(st)  # raises on real damage
            del actions  # pending crash leftovers: the complete lines are still valid
        self._check_revisions_logged(st.entries)
        return st

    def _consistent_snapshot(self) -> _LogState | None:
        """The verified state from a lock-free read, or None when the locked path must decide:
        recovery would change something (:meth:`_recovery_pending`), or a check failed (real
        damage, or a write that landed between the reads; the locked path tells them apart)."""
        try:
            stage = self.root / CREATION_RECORD
            if stage.is_symlink() or stage.exists():
                return None
            st = self._scan_log()
            if self._plan_recovery(st):
                return None
            self._check_revisions_logged(st.entries)
        except Exception:
            return None
        return st

    def _check_revisions_logged(self, entries: list[dict[str, Any]]) -> None:
        """m3 cross-check: every revision file needs a ``revision_created`` event (or was
        adopted by a ``log_resealed`` event), so truncating or deleting the log is detected
        as long as revisions exist."""
        odd = self._noncanonical_revision_files()
        if odd:
            raise LogIntegrityError(
                f"revisions/{odd[0]} is not a canonical revision file name (lower-case "
                f"hex id + .json); on a case-insensitive file system it would be read as "
                f"revision {odd[0].lower()[:-5]} without its revision_created event. "
                f"{RECOVERY_HINT}"
            )
        missing = self._unlogged_revisions(entries)
        if missing:
            raise LogIntegrityError(
                f"{len(missing)} revision file(s) have no revision_created event (first: "
                f"{missing[0]}): log.jsonl was truncated, replaced or deleted. {RECOVERY_HINT}"
            )

    def _noncanonical_revision_files(self) -> list[str]:
        """Names in ``revisions/`` that differ from a canonical revision file name only
        by case (``<ID>.json``, ``<id>.JSON``). Listed from the directory, so the check is
        the same on case-sensitive and case-insensitive file systems."""
        revdir = self.root / "revisions"
        if not revdir.exists():
            return []
        return sorted(
            p.name
            for p in revdir.iterdir()
            if p.name.lower().endswith(".json")
            and _REV_ID.match(p.name[:-5].lower())
            and not (p.name.endswith(".json") and _REV_ID.match(p.name[:-5]))
        )

    def _unlogged_revisions(self, entries: list[dict[str, Any]]) -> list[str]:
        logged: set[str] = set()
        for e in entries:
            if e.get("event") == "revision_created":
                logged.add(str(e.get("revision")))
            elif e.get("event") == "log_resealed":
                logged.update(str(r) for r in e.get("adopted_revisions", []))
        revdir = self.root / "revisions"
        files = (
            {p.stem for p in revdir.glob("*.json") if _REV_ID.match(p.stem)}
            if revdir.exists()
            else set()
        )
        return sorted(files - logged)

    def _event_line(self, event: str, data: dict[str, Any], *, prev: str, pid: str) -> str:
        return canonical_json(
            {"ts": self._clock(), "event": event, **data, "project": pid, "prev": prev}
        )

    def _append_entry(
        self,
        st: _LogState,
        event: str,
        data: dict[str, Any],
        effect: _Effect | None = None,
    ) -> None:
        """Append one event chained from ``st.tip``: arm the effect's intent (if any) in
        ``log.intent``, announce the line's hash in ``log.head``, append it (fsynced), run the
        effect (if any), then advance ``log.head`` to it. An effect with an intent that fails
        is aborted and settled at once (#51)."""
        line = self._event_line(event, data, prev=st.tip, pid=st.pid)
        h = _sha(line)
        try:
            if effect is not None and effect.intent is not None:
                self._arm_intent({**effect.intent, "line": h})
            _land(atomic_write, self._head_path, f"{st.tip} {h}\n".encode())
            append_line(self._log_path, line)
        except OSError as e:  # nothing was changed: the effect never ran
            raise LogWriteError(
                e.errno, "the event log cannot be written "
                f"({printable(e.strerror or type(e).__name__)}); nothing was changed",
                e.filename and Path(str(e.filename)).name) from None
        if effect is not None:
            try:
                effect.run()
            except BaseException as exc:
                if effect.intent is None:
                    raise
                outcome = self._settle_failed(effect, h)
                if outcome not in ("applied", "completed") or not isinstance(exc, Exception):
                    raise
                # the change is on disk after all (settled and recorded): it is done
                _logger.warning("%s: %s failed but its change landed (%s)",
                                printable(self.root.name), printable(event), _why(exc))
                if effect.cleanup is not None:
                    effect.cleanup()
                return
        try:
            _land(atomic_write, self._head_path, (h + "\n").encode())
        except OSError as e:
            # the line is durable and the effect done; log.head still announces the
            # line, which the next recovery adopts. The write happened: never report it failed.
            _logger.warning("%s: log.head not moved to the new event (%s); the next recovery "
                            "adopts it", printable(self.root.name),
                            printable(e.strerror or str(e)))
        if effect is not None and effect.cleanup is not None:
            effect.cleanup()

    def _settle_failed(self, effect: _Effect, h: str) -> str | None:
        """An effect with an intent raised in process (caller holds the lock): discard its
        staged content, then let recovery settle and record the outcome now, so it is durable
        before the error reaches the caller. Returns the recorded outcome (None if settling
        failed too: the next recovery settles it)."""
        try:
            if effect.abort is not None:
                effect.abort()
        except Exception as e:  # settled from what is on disk either way
            _logger.warning("%s: aborting a failed effect: %s", printable(self.root.name),
                            _why(e))
        try:
            st = self._recover_log()
        except Exception as e:
            _logger.warning("%s: a failed effect could not be settled now (%s); the next "
                            "recovery settles it", printable(self.root.name), _why(e))
            return None
        for e in reversed(st.entries):
            eff = e.get("effect") if e.get("event") == "log_recovered" else None
            if isinstance(eff, dict) and eff.get("event") == h:
                return str(eff.get("outcome"))
        return None

    # --- write-ahead intent (#51) -----------------------------------------------------
    @property
    def _intent_path(self) -> Path:
        return self.root / INTENT_RECORD

    def _arm_intent(self, record: dict[str, Any]) -> None:
        """Write ``record`` into ``log.intent`` in place (one write, truncate, ``fsync``), as
        ``<sha256 of payload> <payload>\\n``. Created on first use (and its directory entry
        fsynced). A crash mid-write leaves a record whose checksum fails: ignored, because the
        line it describes was not announced yet."""
        payload = canonical_json(record)
        data = f"{hashlib.sha256(payload.encode('utf-8')).hexdigest()} {payload}\n".encode()
        path = self._intent_path
        created = not os.path.lexists(path)
        fd = open_regular(path, os.O_RDWR | os.O_CREAT, 0o644)
        try:
            os.lseek(fd, 0, os.SEEK_SET)
            view = memoryview(data)
            while view:
                view = view[os.write(fd, view):]
            os.ftruncate(fd, len(data))
            os.fsync(fd)
        finally:
            os.close(fd)
        if created:
            fsync_dir(self.root)

    def _read_intent(self) -> dict[str, Any] | None:
        """The armed intent record, or None (no file, or a torn record: see
        :meth:`_arm_intent`). A ``log.intent`` that is not a regular file is damage."""
        raw = _read_log_file(self._intent_path)
        if raw is None:
            return None
        try:
            text = raw.decode("utf-8")
            digest, _, payload = text.rstrip("\n").partition(" ")
            if not text.endswith("\n") or text.count("\n") != 1 or hashlib.sha256(
                    payload.encode("utf-8")).hexdigest() != digest:
                return None
            rec = _load_record(payload)
        except ValueError:
            return None
        return rec if isinstance(rec, dict) else None

    def _discard_stale_staging(self) -> None:
        """Delete the staging of an intent whose line was never announced (a crash after
        arming, before the announcement; caller holds the lock and recovery has run, so no
        line is pending): temporary files of the staging pattern next to their target, or a
        swap's staged directory if it is still the one the intent names (same device and
        inode). Best effort."""
        try:
            rec = self._read_intent()
        except LogIntegrityError:
            return
        if rec is not None and rec.get("kind") == "swap":
            with contextlib.suppress(LogIntegrityError, OSError, TypeError, ValueError):
                target, staged = self._inside(rec.get("target")), self._inside(rec.get("staged"))
                sg = _lstat(staged)
                if (staged.parent == target.parent and staged.name.startswith(".")
                        and sg is not None and [sg.st_dev, sg.st_ino] == rec.get("staged_id")):
                    gone = staged.parent / f".aborted-{secrets.token_hex(8)}"
                    replace(staged, gone)  # exactly the staged directory, by identity
                    shutil.rmtree(gone, ignore_errors=True)
            return
        if rec is None or rec.get("kind") != "files" or not isinstance(rec.get("files"), list):
            return
        for f in rec["files"]:
            try:
                target, tmp = self._inside(f.get("path")), self._inside(f.get("tmp"))
            except (LogIntegrityError, AttributeError):
                continue
            if _is_staged_name(tmp, target):
                with contextlib.suppress(OSError):
                    os.unlink(tmp)

    def _pending_intent(self, st: _LogState, pending: list[str]) -> dict[str, Any] | None:
        """The armed intent whose line is one of the ``pending`` line hashes, or None."""
        if not pending:
            return None
        rec = self._read_intent()
        if rec is None or rec.get("line") not in pending:
            return None
        return rec

    def _inside(self, rel: Any) -> Path:
        """A path named by an intent: relative, POSIX, inside the project, no ``..``."""
        if not isinstance(rel, str) or not rel or "\\" in rel or "\x00" in rel:
            raise LogIntegrityError(f"{INTENT_RECORD} names an invalid path. {RECOVERY_HINT}")
        parts = rel.split("/")
        if rel.startswith("/") or any(x in ("", ".", "..") for x in parts) or ":" in parts[0]:
            raise LogIntegrityError(f"{INTENT_RECORD} names an invalid path. {RECOVERY_HINT}")
        return self.root.joinpath(*parts)

    def _plan_effect(self, rec: dict[str, Any]) -> tuple[str, list[str], Callable[[], None]]:
        """Settle an armed intent from what is on disk (read-only): ``(outcome, paths not
        applied, steps)``, where ``steps`` completes it (roll forward, restore a backup,
        remove leftovers) inside the recovery record's window. LogIntegrityError for a state
        no crash or failure of the store can leave."""
        kind = rec.get("kind")
        bad = f"{INTENT_RECORD}: the {kind} effect of the pending event "
        if kind == "opaque":
            return "unknown", [], lambda: None
        if kind == "files" and isinstance(rec.get("files"), list) and rec["files"]:
            forward: list[tuple[Path, Path]] = []
            leftovers: list[Path] = []
            missing: list[str] = []
            for f in rec["files"]:
                if not (isinstance(f, dict) and isinstance(f.get("after"), str)
                        and (f.get("before") is None or isinstance(f.get("before"), str))):
                    raise LogIntegrityError(f"{bad}is malformed. {RECOVERY_HINT}")
                target, tmp = self._inside(f.get("path")), self._inside(f.get("tmp"))
                if not _is_staged_name(tmp, target):
                    raise LogIntegrityError(f"{bad}is malformed. {RECOVERY_HINT}")
                cur = _intent_sha(target)
                staged = _intent_sha(tmp)
                if cur == f["after"]:
                    if staged is not None:
                        leftovers.append(tmp)
                elif staged is not None:
                    if staged != f["after"]:
                        raise LogIntegrityError(
                            f"{bad}has a staged file that does not hold the logged content "
                            f"({printable(f['path'])}). {RECOVERY_HINT}")
                    forward.append((tmp, target))
                elif cur == f["before"]:
                    missing.append(f["path"])
                else:
                    raise LogIntegrityError(
                        f"{bad}left {printable(f['path'])} with content that is neither the "
                        f"content before nor after the event. {RECOVERY_HINT}")

            def steps() -> None:
                for src, dst in forward:
                    _rename_into(src, dst)
                for t in leftovers:
                    with contextlib.suppress(FileNotFoundError):
                        os.unlink(t)

            if missing:
                outcome = "not_applied" if len(missing) == len(rec["files"]) else \
                    "partially_applied"
            else:
                outcome = "completed" if forward else "applied"
            return outcome, missing, steps
        if kind == "swap" and isinstance(rec.get("staged_id"), list) and \
                len(rec["staged_id"]) == 2 and all(type(x) is int for x in rec["staged_id"]):
            target, staged = self._inside(rec.get("target")), self._inside(rec.get("staged"))
            backup = self._inside(rec.get("backup"))
            if not (target.parent == staged.parent == backup.parent
                    and staged.name.startswith(".") and backup.name.startswith(".")):
                raise LogIntegrityError(f"{bad}is malformed. {RECOVERY_HINT}")
            sid = tuple(rec["staged_id"])
            t, sg = _lstat(target), _lstat(staged)
            if t is not None and (t.st_dev, t.st_ino) == sid:
                return "applied", [], lambda: shutil.rmtree(backup, ignore_errors=True)
            if sg is not None and (sg.st_dev, sg.st_ino) == sid:
                def forward_swap() -> None:
                    _swap_in(staged, target, backup)
                    shutil.rmtree(backup, ignore_errors=True)
                return "completed", [], forward_swap
            if sg is not None:
                raise LogIntegrityError(
                    f"{bad}finds another directory at its staged path. {RECOVERY_HINT}")

            def restore() -> None:
                if not os.path.lexists(target) and os.path.lexists(backup):
                    replace(backup, target)

            return "not_applied", [rec["target"]], restore
        raise LogIntegrityError(f"{bad}is malformed. {RECOVERY_HINT}")

    def _log(self, event: str, **data: Any) -> None:
        """Write an event (caller holds the lock). Fails closed on a damaged log."""
        self._write_event(event, data)

    def _write_event(
        self, event: str, data: dict[str, Any], effect: Callable[[], None] | None = None,
        prepare: Callable[[], _Effect] | None = None,
    ) -> None:
        """Recover, check, then append ``event``. ``effect`` runs in its announcement window
        without an intent (head moves); ``prepare`` is called after recovery (so it sees the
        settled state) and returns an :class:`_Effect` with an intent, whose staged content
        is discarded if the event is refused before its append."""
        if not self._lock.cross_process and self._recovery_pending():
            # crash leftovers are repaired only under a cross-process lock (another
            # process may be mid-write), and an event cannot chain after them unrepaired
            raise ProjectWriteError(
                errno.ENOLCK, "the event log has crash leftovers to recover, which needs a "
                "cross-process lock; nothing was changed", ".lock")
        try:
            st = self._recover_log()
            self._check_revisions_logged(st.entries)
        except OSError as e:  # before the append: the requested change was not made
            if isinstance(e, LogWriteError):
                raise
            raise LogWriteError(
                e.errno, "the event log cannot be checked or recovered "
                f"({printable(e.strerror or type(e).__name__)}); nothing was changed",
                e.filename and Path(str(e.filename)).name) from None
        if prepare is None:
            self._append_entry(st, event, data, None if effect is None else _Effect(run=effect))
            return
        self._discard_stale_staging()
        eff = prepare()
        try:
            self._append_entry(st, event, data, eff)
        except LogWriteError:  # refused before the append: nothing was changed
            if eff.abort is not None:
                with contextlib.suppress(Exception):
                    eff.abort()
            raise

    # --- log API ---------------------------------------------------------------------
    def verify_log(self) -> int:
        """Recover crash leftovers, then verify the log; returns the number of events.

        Raises :class:`LogIntegrityError` if a line was edited, removed, inserted or
        reordered, if a line belongs to another project, if ``log.head`` does not match the
        last line (other than an announced line left by a crash, which is repaired), or if a
        revision file has no ``revision_created`` event.
        """
        return len(self._verified_state().entries)

    def recover_log(self) -> list[dict[str, Any]]:
        """Explicitly run crash recovery; returns the ``log_recovered`` events it wrote
        (empty if the log was consistent). Raises :class:`LogIntegrityError` on damage a
        crash cannot cause (use :meth:`reseal_log` after inspection)."""
        with self._lock():
            n = len(self._scan_log().entries)
            st = self._recover_log()
        return [e for e in st.entries[n:] if e.get("event") == "log_recovered"]

    def sweep_staging(self, *, min_age_s: float = STAGING_MIN_AGE_S,
                      wait: bool = True) -> list[str]:
        """Remove staging leftovers of writes that a crash cut short (issue #206); returns the
        removed paths relative to the project, POSIX-style.

        A leftover is an entry, in a directory the store writes, named as only a staging step
        of the store names it there (see :func:`_is_staging`): the temporary file
        ``.<name>.<8 characters>.tmp`` of ``atomic_write`` or :meth:`write_logged` for a
        ``<name>`` the store writes in that directory (``project.json``, ``log.head``, a
        revision ``<64 hex>.json``, a result record, an experiment's ``definition.json``, a
        file of ``imports/``, ...), and in ``reports/`` a swap's backup
        ``.old-<name>-<16 hex>``, a discarded staged directory ``.aborted-<16 hex>`` or a
        report build ``.build-*``. Nothing else is looked at: no other directory is walked
        (never ``.git``, ``.venv`` or ``node_modules``), and a file of the same shape whose
        ``<name>`` the store does not write there (a user's ``.notes.20241212.tmp``) is kept.
        None of these is ever read as data. It is removed only

        * under the project lock, after crash recovery has settled every pending event: no
          writer of the store is mid-write, and no armed intent still needs a staged file or
          a backup (recovery has rolled it forward or back);
        * when nothing in it has been modified for ``min_age_s`` seconds (default
          :data:`STAGING_MIN_AGE_S`, at least :data:`STAGING_MIN_AGE_FLOOR_S`): writers that
          stage outside the lock (a report build, the result store) are left alone while they
          work;
        * without following a symlink, and never outside the project (see
          :func:`aeroforge.project.fsutil.sweep_stale`).

        Nothing is removed without a cross-process lock (another process may be mid-write).
        ``wait=False``: :class:`~aeroforge.project.fsutil.ProjectBusyError` at once if another
        thread or process holds the project lock (the server's start-up sweep: a stopped or
        stuck holder never delays the start). :class:`LogIntegrityError` if the log is
        damaged: the leftovers are kept for the inspection that comes before
        :meth:`reseal_log`. Also ``python -m aeroforge.project sweep-staging``; the server
        runs it for every project at start-up."""
        if not (isinstance(min_age_s, int | float) and not isinstance(min_age_s, bool)
                and math.isfinite(min_age_s) and min_age_s >= STAGING_MIN_AGE_FLOOR_S):
            raise ValueError(f"min_age_s must be finite and >= {STAGING_MIN_AGE_FLOOR_S:g} s, "
                             f"got {min_age_s!r}")
        if not self._lock.cross_process:
            return []
        with self._lock(wait=wait):
            st = self._recover_log()
            if self._plan_recovery(st):  # pragma: no cover - recovery settles everything
                return []
            return sweep_stale(self.root, _is_staging, float(min_age_s),
                               descend=_is_store_dir)

    def _pending_reseal(self) -> dict[str, Any] | None:
        """A ``log_resealed`` line that :meth:`reseal_log` wrote but whose ``log.head``
        update a crash prevented (the only state in which the line is not adopted yet)."""
        try:
            st = self._scan_log()
        except LogIntegrityError:
            return None
        if st.torn or st.head is None or st.head not in st.hashes:
            return None
        k = st.hashes.index(st.head) + 1
        if len(st.entries) != k + 1 or st.announced != [st.hashes[k]]:
            return None
        e = st.entries[k]
        return e if e.get("event") == "log_resealed" else None

    def reseal_log(self, capability: HumanApprovalCapability, note: str = "") -> dict[str, Any]:
        """Human repair of a damaged log: archive it, keep its trustworthy prefix and append
        a ``log_resealed`` event that records the archive and adopts revision files that have
        no ``revision_created`` event. Approval files without a log entry stay rejected
        (re-approve them). Requires a human capability; refused in agent context and when
        the log is intact.

        Kept prefix: the chain-consistent lines up to the one whose hash ``log.head`` names
        (its first token). If the chain breaks at line *n*, line *n − 1* is dropped too (an
        edit of it is what breaks the link); if ``log.head`` names no line, the last
        chain-consistent line is dropped (nothing vouches for it). Lines of another project
        end the chain-consistent prefix. Dropped lines stay in the archive.

        Write-ahead: the archive is written first, then ``log.head`` announces the new
        ``log_resealed`` line while still naming the kept prefix (so a retry keeps the same
        prefix), then the new log (kept prefix plus the event) atomically replaces
        ``log.jsonl``, then ``log.head`` moves to the event. Crash recovery never adopts a
        ``log_resealed`` line; if a crash interrupts this last step, running reseal-log
        again completes it.

        Returns the ``log_resealed`` event.
        """
        if not isinstance(capability, HumanApprovalCapability) or in_agent_context():
            raise PermissionDeniedError("resealing the log requires a human capability")
        with self._lock():
            try:
                self._verified_state()
            except LogIntegrityError:
                pass
            else:
                raise ValueError("the log is intact; nothing to reseal")
            pending = self._pending_reseal()
            if pending is not None:
                atomic_write(self._head_path, (self._scan_log().hashes[-1] + "\n").encode())
                fields = {k: v for k, v in pending.items() if k not in ("ts", "prev", "project")}
                return fields
            pid = self.project_id
            doc = self._project_doc()
            try:
                data = self._log_path.read_bytes()
            except FileNotFoundError:
                data = b""
            ends: list[int] = []  # byte offset after each chain-consistent line
            hashes: list[str] = []
            prev, first_bad, pos, lineno, total = _ZERO, None, 0, 0, 0
            while (nl := data.find(b"\n", pos)) >= 0:
                raw, pos, lineno = data[pos:nl], nl + 1, lineno + 1
                if not raw.strip():
                    continue
                total += 1
                if first_bad is not None:
                    continue
                try:
                    line = raw.decode("utf-8")
                    obj = _load_record(line)
                    ok = obj.get("prev") == prev and obj.get("project") == pid
                except (ValueError, AttributeError):
                    ok = False
                if not ok:
                    first_bad = lineno
                    continue
                prev = _sha(line)
                hashes.append(prev)
                ends.append(pos)
            try:
                tokens = self._head_path.read_text(encoding="utf-8").split()
            except FileNotFoundError:
                tokens = []
            old_head: str | None = tokens[0] if tokens else None
            if first_bad is None and old_head in hashes:
                n_keep = hashes.index(old_head) + 1
            else:
                n_keep = max(0, len(hashes) - 1)
            keep = ends[n_keep - 1] if n_keep else 0
            new_tip = hashes[n_keep - 1] if n_keep else _ZERO
            kept, _, _ = self._parse_lines(data[:keep], pid)
            stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
            archive = f"log.jsonl.broken-{stamp}"
            event = {
                "archived_log": archive,
                "archived_sha256": hashlib.sha256(data).hexdigest(),
                "archived_bytes": len(data),
                "kept_events": len(kept),
                "dropped_lines": total - len(kept),
                "first_bad_line": first_bad,
                "old_head": old_head,
                "adopted_revisions": self._unlogged_revisions(kept),
                # restated so that the identity and head checks hold for the new chain
                "name": doc.get("name"),
                "created": doc.get("created"),
                "head": doc.get("head"),
                "by": capability.name,
                "session": capability.session,
                "note": note,
            }
            line = self._event_line("log_resealed", event, prev=new_tip, pid=pid)
            atomic_write(self.root / archive, data)
            atomic_write(self._head_path, f"{new_tip} {_sha(line)}\n".encode())
            atomic_write(self._log_path, data[:keep] + line.encode("utf-8") + b"\n")
            atomic_write(self._head_path, (_sha(line) + "\n").encode())
        return {"event": "log_resealed", **event}

    def events(self) -> Iterator[dict[str, Any]]:
        """Events from ``log.jsonl`` after recovery and verification."""
        yield from self._verified_state().entries


def _sha(line: str) -> str:
    return hashlib.sha256(line.encode("utf-8")).hexdigest()


def _file_sha(path: Path) -> str | None:
    """SHA-256 of a regular file's bytes, None if it does not exist (``open_regular``: a
    symlink, FIFO or directory raises ``OSError``)."""
    try:
        data = read_regular(path)
    except FileNotFoundError:
        return None
    return hashlib.sha256(data).hexdigest()


def _intent_sha(path: Path) -> str | None:
    """:func:`_file_sha` for recovery: anything but a regular file or nothing is damage."""
    try:
        return _file_sha(path)
    except OSError:
        raise LogIntegrityError(
            f"{INTENT_RECORD}: {printable(path.name)} is not a regular file. {RECOVERY_HINT}"
        ) from None


def _rename_into(src: Path, dst: Path) -> None:
    """Move a staged, fsynced file into place (Windows sharing conflicts waited out) and
    fsync the directory (best effort, never raises)."""
    replace(src, dst)
    fsync_dir(dst.parent)


def _why(e: BaseException) -> str:
    """A reason for a log message without a path (``strerror`` or the exception type)."""
    return printable((e.strerror if isinstance(e, OSError) else None) or type(e).__name__)


#: A temporary file of ``tempfile.mkstemp(prefix=".<name>.", suffix=".tmp")``: CPython names
#: it with 8 characters of ``[a-z0-9_]`` (``tempfile._RandomNameSequence``).
_STAGING_FILE = re.compile(r"\.(?P<target>.+)\.[a-z0-9_]{8}\.tmp")
#: A swap's backup or a discarded staged directory (``secrets.token_hex(8)`` suffix).
_STAGING_DIR = re.compile(r"\.(?:old-.+|aborted)-[0-9a-f]{16}")
#: A report built in ``reports/`` before its swap (the service names it
#: ``.build-<report>-<16 hex>``; any ``.build-`` name there is a build).
_BUILD_DIR = re.compile(r"\.build-.+")
#: The files the store and the service write at the project's top level (the log's archive
#: of a reseal is ``log.jsonl.broken-<time>``).
_ROOT_TARGETS = frozenset({"project.json", "graph.json", "log.jsonl", "log.head",
                           CREATION_RECORD, INTENT_RECORD})
_LOG_ARCHIVE = re.compile(r"log\.jsonl\.broken-.+")
_REVISION_FILE = re.compile(r"[0-9a-f]{64}\.json")
#: Directories of revisions, approvals and agent records: ``<dir>/<revision id>.json``.
_BY_REVISION = frozenset({"revisions", "approvals", "agent_applied"})
#: ``experiments/<id>/`` and ``optimisations/<id>/`` hold these two files.
_STUDY_FILES = frozenset({"definition.json", "results.json"})


def _is_store_dir(parts: tuple[str, ...]) -> bool:
    """``parts`` names a directory the store writes in, or one on the way to one."""
    top, depth = parts[0], len(parts)
    if top in _BY_REVISION or top == "reports":
        return depth == 1
    if top in ("results", "experiments", "optimisations"):
        return depth <= 2  # results/<shard>/, results/failures/, results/refs/; <dir>/<id>/
    return top == "imports"  # imports/<sha256>/<the imported files' own layout>


def _is_store_target(where: tuple[str, ...], name: str) -> bool:
    """The store writes a file ``name`` in the directory ``where`` (names below the root)."""
    if not where:
        return name in _ROOT_TARGETS or bool(_LOG_ARCHIVE.fullmatch(name))
    top, depth = where[0], len(where)
    if top in _BY_REVISION:
        return depth == 1 and bool(_REVISION_FILE.fullmatch(name))
    if top == "results":
        return depth <= 2 and name.endswith(".json")
    if top in ("experiments", "optimisations"):
        return depth == 2 and name in _STUDY_FILES
    return top == "imports" and depth >= 2


def _is_staging(parts: tuple[str, ...], is_dir: bool) -> bool:
    """``parts`` names a staging leftover (see :meth:`Project.sweep_staging`): a temporary
    file of a target the store writes in that directory, or in ``reports/`` a swap's
    backup, a discarded staged directory or a build."""
    if not is_dir:
        m = _STAGING_FILE.fullmatch(parts[-1])
        return m is not None and _is_store_target(parts[:-1], m["target"])
    return len(parts) == 2 and parts[0] == "reports" and bool(
        _STAGING_DIR.fullmatch(parts[1]) or _BUILD_DIR.fullmatch(parts[1]))


def _is_staged_name(tmp: Path, target: Path) -> bool:
    """``tmp`` is a staging file of ``target``: same directory, ``.<name>.<random>.tmp``."""
    n = tmp.name
    return (tmp.parent == target.parent and n.startswith(f".{target.name}.")
            and n.endswith(".tmp") and len(n) > len(target.name) + 6 and "/" not in n)


def _lstat(path: Path) -> os.stat_result | None:
    try:
        return os.lstat(path)
    except FileNotFoundError:
        return None


def _stat_is_dir(st: os.stat_result) -> bool:
    import stat as _stat

    return _stat.S_ISDIR(st.st_mode)


def _not_canonical(e: Any, line_hash: str) -> str | None:
    """#59 F2: why ``e`` (a parsed pending line whose raw text hashes to ``line_hash``) cannot
    be a line the store wrote, or None. The store writes every line as
    :func:`canonical_json` of a dict whose ``event`` and ``ts`` are ``str``, so a line is
    adopted only if it is byte-equal to its own canonical serialisation: a duplicate key,
    other spacing or key order, a lone surrogate, a trailing ``\\r`` or a non-string
    ``event``/``ts`` is refused (NaN never parses)."""
    if not isinstance(e, dict):
        return "not a log record"
    if type(e.get("event")) is not str or type(e.get("ts")) is not str:
        return "event or ts is not a string"
    try:
        same = _sha(canonical_json(e)) == line_hash
    except (ValueError, TypeError, UnicodeEncodeError):
        same = False
    return None if same else "the line is not in the canonical form the store writes"


def _land(write: Callable[[Path, bytes], object], path: Path, data: bytes) -> None:
    """Write a file whose event is already logged. An error raised after the bytes are
    in place (a failed directory fsync, any error after the rename) does not make the write a
    failure: it is decided on disk, and the caller is told only if the bytes did not land."""
    try:
        write(path, data)
    except OSError as e:
        try:
            landed = read_regular(path) == data
        except OSError:
            landed = False
        if not landed:
            raise
        _logger.warning("%s: %s was written, then: %s", printable(path.parent.name),
                        printable(path.name), printable(e.strerror or str(e)))


def _no_constant(name: str) -> Any:
    raise ValueError(f"{name} is not JSON")  # NaN, Infinity, -Infinity


def _load_record(text: str) -> Any:
    """``json.loads`` for log lines: strict JSON only, and every way a crafted line can fail
    (NaN/Infinity, nesting deep enough for ``RecursionError``, an integer over the digit
    limit) is a ``ValueError``, so it is reported as damage and never fatal."""
    try:
        return json.loads(text, parse_constant=_no_constant)
    except RecursionError:
        raise ValueError("nested too deeply") from None


def _read_log_file(path: Path) -> bytes | None:
    """A log file's bytes (``None`` if missing) read through ``open_regular``: a symlink,
    FIFO or directory is integrity damage, never followed or waited on; a file this
    process may not read is reported as such, without the reseal hint."""
    try:
        return read_regular(path)
    except FileNotFoundError:
        return None
    except PermissionError:
        raise LogIntegrityError(f"{path.name} is not readable (permission denied)") from None
    except OSError:
        raise LogIntegrityError(f"{path.name} is not a regular file. {RECOVERY_HINT}") from None


def _pretty(doc: dict[str, Any]) -> bytes:
    return (json.dumps(doc, indent=2, sort_keys=True) + "\n").encode("utf-8")
