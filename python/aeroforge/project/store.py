"""Project directory and content-addressed revision store (ARCHITECTURE.md §2).

Layout::

    <project>/
      project.json            {"format", "format_version", "name", "created", "head"}
      revisions/<id>.json     immutable revision documents (content-addressed)
      approvals/<id>.json     human approval records
      results/                analysis result store (see results.py)
      reports/                generated reports
      log.jsonl               append-only event log
      .lock                   advisory lock file

A revision document is ``{"revision": {model_hash, parent, timestamp, author, author_kind,
message, schema_version}, "model": <canonical model dict>}``; its id is the SHA-256 of its
canonical JSON, so the id covers both the model and the metadata, and any tampering is
detected on read. ``model_hash`` (SHA-256 of the canonical model alone) identifies identical
models across revisions.

Status is ``draft`` until an approval record exists. Every revision is created as a draft;
approval requires a :class:`~aeroforge.project.authority.HumanApprovalCapability`, which only
the human-facing service layer can mint (see ``authority.py`` for the trust boundary).
``commit(approve=capability)`` is a convenience for a human author and is refused for AI
agents. Approval records store the approver's identity, kind and session.

``log.jsonl`` is hash-chained: every line carries ``prev`` = SHA-256 of the previous line
(64 zeros for the first) and ``log.head`` holds the hash of the last line, so editing,
deleting or reordering past events is detected by :meth:`Project.verify_log` (also run by
:meth:`Project.events`).

An event is appended (one ``write`` + ``fsync``) and then ``log.head`` is replaced atomically.
A process that dies between the two leaves the head one record behind; one that dies inside
the ``write`` (power loss) can leave a torn last line. :meth:`Project.open` and every append
check the end of the log (O(1)) and repair exactly these two states, under the project lock:

* the last line is a complete, canonical record whose ``prev`` is the head, and it directly
  follows a line that hashes to the head (or it is the only line and there is no head): the
  head is advanced over it (``log_head_recovered`` event);
* bytes after the last newline, while the head matches the last complete line: they are moved
  to ``log.torn-<sha256 prefix>`` and cut off (``log_tail_quarantined`` event).

Anything else is left untouched and :meth:`Project.verify_log` reports it; it is never
"repaired" into a valid chain. In particular (round-5 re-check, RW12-RW15):

* a last line that is not a record (invalid JSON, ``NaN``/``Infinity``, nesting deep enough
  for ``RecursionError``, not canonical) is "not a record": reported, never fatal to ``open``;
* a blank line next to the last record means the log is not provably one record behind;
* ``log.jsonl`` and ``log.head`` are opened with ``O_NOFOLLOW``/``O_NONBLOCK`` and must be
  regular files, so a symlinked, FIFO or directory log is reported, never followed or waited
  on, and nothing outside the project is written;
* repairs need the cross-process project lock (``fsutil.ProjectLock.cross_process``: ``flock``
  on POSIX, ``msvcrt.locking`` on Windows). Without one, neither ``open`` nor an append repairs,
  so a process that only opens or lists a project never writes while another may be appending.

Repairs are logged as warnings on ``aeroforge.project`` (control characters escaped).

A change and its event are one step (RW32): the change is made under the project lock, its
event is appended, and if the append fails (an unreadable ``log.head``, a full disk) the
change is undone and :class:`LogWriteError` raised, so a failed log write leaves no unlogged
change. If the undo fails as well, the project reports the unlogged change in
:meth:`Project.log_integrity` until the next successful append records it in the log.

Revision files are read through one checked reader (RW27-RW29): opened with ``O_NOFOLLOW``/
``O_NONBLOCK`` and required to be regular files (a FIFO or directory is refused, never waited
on), non-empty, JSON, and to hash to their id. Anything else is
:class:`RevisionUnreadableError`; :meth:`Project.revisions` skips such files (and logs them).

Head updates are compare-and-swap: committing with ``update_head=True`` requires the parent
to equal the current head, so two writers starting from the same head cannot silently
overwrite each other (the second gets :class:`HeadConflictError`).
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import stat
from collections.abc import Callable, Iterator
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
    open_regular,
    write_once,
)
from aeroforge.project.results import ResultStore
from aeroforge.textsafe import printable

__all__ = [
    "Actor",
    "AgentApplied",
    "Approval",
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

AuthorKind = Literal["human", "ai_agent"]


class HeadConflictError(RuntimeError):
    """The project head moved since the caller read it."""


class PermissionDeniedError(PermissionError):
    """The actor may not perform this action (e.g. an AI agent approving)."""


class RevisionNotFoundError(KeyError):
    pass


class RevisionUnreadableError(RuntimeError):
    """A revision file exists but is not a readable revision document: not a regular file
    (a directory, FIFO or symlink), empty, truncated or not JSON, not shaped like a revision,
    or not its hash (RW27-RW29). The message names the revision id only, never a path."""


class LogWriteError(ProjectWriteError):
    """The event of a change could not be appended to the log; the change was undone (RW32)."""


# root -> the unlogged change a failed undo left behind (in-process: see Project._log_change)
_UNLOGGED: dict[str, str] = {}
# ids of revisions whose model validated; ids are content hashes, so a verdict never goes stale
_VALID_MODELS: set[str] = set()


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


class Approval(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    revision: str
    approved_by: str
    approver_kind: Literal["human"]
    session: str
    """Session identifier of the human-facing layer that minted the capability."""
    timestamp: str
    note: str = ""


class AgentApplied(BaseModel):
    """Marker: an AI agent in the autonomous tier applied this revision (D-049)."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    revision: str
    agent: str
    session: str | None = None
    """The assistant session (chat) that applied it, for session undo."""
    timestamp: str


class LogIntegrityError(RuntimeError):
    """``log.jsonl`` does not form an intact hash chain."""


_ZERO = "0" * 64
_logger = logging.getLogger("aeroforge.project")


def _utcnow() -> str:
    return datetime.now(UTC).isoformat(timespec="microseconds")


class Project:
    """A project directory. Open with :meth:`create` or :meth:`open`."""

    def __init__(self, root: Path, *, clock: Callable[[], str] = _utcnow) -> None:
        self.root = Path(root)
        self._clock = clock
        self._lock = ProjectLock(self.root)
        self.results = ResultStore(self.root / "results")

    # --- lifecycle ---------------------------------------------------------------
    @classmethod
    def create(cls, root: Path | str, name: str, *, clock: Callable[[], str] = _utcnow) -> Project:
        """Create an empty project at ``root`` (must not already contain one)."""
        root = Path(root)
        root.mkdir(parents=True, exist_ok=True)
        if (root / "project.json").exists():
            raise FileExistsError(f"{root} already contains a project")
        for d in ("revisions", "approvals", "results", "reports"):
            (root / d).mkdir(exist_ok=True)
        p = cls(root, clock=clock)
        with p._lock():
            doc = {
                "format": FORMAT,
                "format_version": FORMAT_VERSION,
                "name": name,
                "created": p._clock(),
                "head": None,
            }
            p._log_ready()
            _write_landed(root / "project.json", _pretty(doc))
            p._log_change(lambda: (root / "project.json").unlink(missing_ok=True),
                          "project_created", name=name)
        return p

    @classmethod
    def open(cls, root: Path | str, *, clock: Callable[[], str] = _utcnow) -> Project:
        root = Path(root)
        doc = json.loads((root / "project.json").read_text(encoding="utf-8"))
        if doc.get("format") != FORMAT:
            raise ValueError(f"{root} is not an AeroForge project")
        if doc.get("format_version") != FORMAT_VERSION:
            raise ValueError(f"unsupported project format_version {doc.get('format_version')}")
        p = cls(root, clock=clock)
        p._recover_log_if_needed()
        return p

    def _project_doc(self) -> dict[str, Any]:
        return json.loads((self.root / "project.json").read_text(encoding="utf-8"))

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
            raise PermissionDeniedError("AI-authored revisions are created as drafts only")
        if approve is not None and not isinstance(approve, HumanApprovalCapability):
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
            self._log_ready()
            rev_path = self.root / "revisions" / f"{rev_id}.json"
            data = canonical_json(doc).encode("utf-8")
            try:
                created = write_once(rev_path, data)
            except OSError:
                if _bytes_or_none(rev_path) != data:
                    raise
                created = True  # it landed; the error came after (RW38)

            def undo() -> None:
                if created:
                    rev_path.unlink(missing_ok=True)

            self._log_change(
                undo,
                "revision_created",
                revision=rev_id,
                parent=par,
                author=author,
                author_kind=author_kind,
                message=message,
            )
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
        """The one checked reader of revision files (RW27-RW29): a regular file (never
        followed if a symlink, never waited on if a FIFO), non-empty, a JSON object with
        ``revision`` and ``model`` objects, hashing to ``rev_id``. Else
        :class:`RevisionUnreadableError`; :class:`RevisionNotFoundError` if there is no file."""
        p = self._revision_path(rev_id, must_exist=True)
        try:
            fd = open_regular(p, os.O_RDONLY)
        except FileNotFoundError:
            raise RevisionNotFoundError(rev_id) from None
        except OSError as e:
            raise RevisionUnreadableError(
                f"revision {rev_id} is not a readable regular file "
                f"({printable(e.strerror or type(e).__name__)})") from None
        with os.fdopen(fd, "rb") as f:
            data = f.read()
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
            # it hashes to its id but its model does not validate (RW41)
            raise RevisionUnreadableError(
                f"revision {rid} holds a model that does not validate") from None
        _VALID_MODELS.add(rid)
        return aircraft

    def check_revision(self, rev_id: str) -> None:
        """Read and verify ``rev_id`` and validate its model (once per id): what a head must
        pass (RW27, RW41). :class:`RevisionUnreadableError` or :class:`RevisionNotFoundError`."""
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
        repair needs is always available (RW27, RW28)."""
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
        target is read and verified under the lock before the head is written, so the head
        never names an unreadable revision (RW29)."""
        with self._lock():
            self.check_revision(rev_id)
            self._set_head(rev_id, expected=self.head if expected == "any" else expected)

    def clear_head(self, *, expected: str | Literal["any"] | None = "any") -> None:
        """Back to no head, the state of a project created without a model (an undo of
        everything since then). Revisions are kept."""
        with self._lock():
            self._set_head(None, expected=self.head if expected == "any" else expected)

    def _set_head(self, rev_id: str | None, *, expected: str | None) -> None:
        pj = self.root / "project.json"
        old = pj.read_bytes()
        doc = json.loads(old)
        if doc["head"] != expected:
            raise HeadConflictError(f"head is {doc['head']}, expected {expected}")
        doc["head"] = rev_id
        self._log_ready()
        changed = _write_landed(pj, _pretty(doc))
        self._log_change((lambda: atomic_write(pj, old)) if changed else (lambda: None),
                         "head_moved", revision=rev_id, previous=expected)

    # --- approval ----------------------------------------------------------------
    def approve(self, rev_id: str, capability: HumanApprovalCapability, note: str = "") -> Approval:
        """Approve a revision with a human approval capability (see ``authority.py``).

        Self-asserted identities (e.g. an :class:`Actor`) are refused, as is any call made in
        agent context.
        """
        self._revision_path(rev_id, must_exist=True)
        if not isinstance(capability, HumanApprovalCapability):
            raise PermissionDeniedError(
                "approval requires a HumanApprovalCapability minted by the human-facing layer"
            )
        if in_agent_context():
            raise PermissionDeniedError("revisions cannot be approved in agent context")
        with self._lock():
            existing = self.approval(rev_id)
            if existing is not None:
                return existing
            ap = Approval(
                revision=rev_id,
                approved_by=capability.name,
                approver_kind="human",
                session=capability.session,
                timestamp=self._clock(),
                note=note,
            )
            self._log_ready()
            ap_path = self.root / "approvals" / f"{rev_id}.json"
            _write_landed(ap_path, canonical_json(ap.model_dump()).encode("utf-8"))
            self._log_change(
                lambda: ap_path.unlink(missing_ok=True),
                "revision_approved",
                revision=rev_id,
                approved_by=capability.name,
                approver_kind="human",
                session=capability.session,
                approval_sha256=sha256_hex(ap.model_dump()),
            )
        return ap

    def approval(self, rev_id: str) -> Approval | None:
        p = self.root / "approvals" / f"{self._revision_path(rev_id).stem}.json"
        try:
            ap = Approval.model_validate_json(p.read_bytes())
        except FileNotFoundError:
            return None
        if ap.revision != rev_id:  # e.g. an approval file copied onto another revision
            raise RuntimeError(f"approval for {rev_id} failed its integrity check")
        return ap

    def status(self, rev_id: str) -> Literal["draft", "agent_applied", "approved"]:
        """``approved`` (a human approved it), ``agent_applied`` (an AI agent in the
        autonomous ``agent`` tier committed it and moved the head; *not* reviewed) or
        ``draft``. An agent-applied revision is never ``approved`` until a human approves
        it through :meth:`approve`."""
        if self.approval(rev_id) is not None:
            return "approved"
        return "agent_applied" if self.agent_applied(rev_id) is not None else "draft"

    # --- agent-applied marker (D-049) -------------------------------------------------
    def mark_agent_applied(self, rev_id: str, *, agent: str, session: str | None) -> AgentApplied:
        """Record that an AI agent applied ``rev_id`` (committed it and moved the head).

        Only revisions authored by an ``ai_agent`` can carry the marker. It is a label, not
        a permission: approval still needs :meth:`approve` with a human capability.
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
            d = self.root / "agent_applied"
            d.mkdir(exist_ok=True)
            atomic_write(d / f"{rev_id}.json", canonical_json(rec.model_dump()).encode("utf-8"))
            self._log("revision_agent_applied", revision=rev_id, agent=agent, session=session)
        return rec

    def agent_applied(self, rev_id: str) -> AgentApplied | None:
        p = self.root / "agent_applied" / f"{self._revision_path(rev_id).stem}.json"
        try:
            rec = AgentApplied.model_validate_json(p.read_bytes())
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
        """Append an event to ``log.jsonl`` (for service-layer use). For an event that
        records a change, use :meth:`write_logged` or :meth:`log_change` instead."""
        with self._lock():
            self._log(event, **data)

    def write_logged(self, files: dict[Path, bytes], event: str, **data: Any) -> None:
        """Write ``files`` (atomically, each) and log ``event`` as one step under the project
        lock: if the event cannot be logged, every file is restored (RW32)."""
        with self._lock():
            self._log_ready()
            before: dict[Path, bytes | None] = {}  # the files written so far
            try:
                for path, content in files.items():
                    try:
                        old: bytes | None = path.read_bytes()
                    except FileNotFoundError:
                        old = None
                    if _write_landed(path, content):
                        before[path] = old
            except BaseException:
                try:
                    self._restore(before)
                except OSError as u:  # keep the original error; say what is left
                    _logger.error("%s: could not restore after a failed write: %s",
                                  printable(self.root.name), printable(u.strerror or str(u)))
                raise
            self.log_change(lambda: self._restore(before), event, **data)

    @staticmethod
    def _restore(before: dict[Path, bytes | None]) -> None:
        for path, content in before.items():
            if content is None:
                path.unlink(missing_ok=True)
            else:
                atomic_write(path, content)

    def log_change(self, undo: Callable[[], None], event: str, **data: Any) -> None:
        """Log ``event`` for a change the caller made under the project lock; if it cannot be
        logged, ``undo()`` and raise :class:`LogWriteError` (RW32)."""
        with self._lock():
            self._log_change(undo, event, **data)

    def _log_ready(self) -> None:
        """Before a change: ``LogWriteError`` if the log head cannot even be read (no
        permission, not a regular file), so such a change is never started (RW32)."""
        try:
            self._log_head()
        except OSError as e:
            raise LogWriteError(
                e.errno, "the event log cannot be written (log.head: "
                f"{printable(e.strerror or type(e).__name__)}); nothing was changed") from None

    def _log_change(self, undo: Callable[[], None], event: str, **data: Any) -> None:
        try:
            self._log(event, **data)
        except OSError as e:
            why = printable(e.strerror or type(e).__name__)
            try:
                undo()
            except OSError as u:
                msg = (f"a {event} change was made but could not be logged ({why}) or undone "
                       f"({printable(u.strerror or type(u).__name__)})")
                _UNLOGGED[self._lock_key] = msg
                _logger.error("%s: %s", printable(self.root.name), msg)
                raise LogWriteError(e.errno, msg) from None
            raise LogWriteError(
                e.errno, f"the event log cannot be written ({why}); nothing was changed"
            ) from None

    @property
    def _lock_key(self) -> str:
        return self._lock.key

    def unlogged_change(self) -> str | None:
        """The change a failed log write and a failed undo left unlogged in this process,
        if any (cleared once the next event records it in the log)."""
        return _UNLOGGED.get(self._lock_key)

    def _log(self, event: str, **data: Any) -> None:
        if self._lock.cross_process:  # RW15: never repair without the cross-process lock
            self._recover_log()  # callers hold the lock
        pending = _UNLOGGED.get(self._lock_key)
        if pending is not None:  # RW32: the log records what a failed undo left behind
            self._append("unlogged_change_recorded", problem=pending)
            _UNLOGGED.pop(self._lock_key, None)
        self._append(event, **data)

    def _append(self, event: str, **data: Any) -> None:
        """Append one record and advance ``log.head``. If either write fails the log is cut
        back to its previous length and the error raised, so the caller can undo its change
        (RW32). If the cut fails too, the record stands and the error is not raised: the
        record is complete and the next recovery advances the head over it."""
        head_path, log = self.root / "log.head", self.root / "log.jsonl"
        prev = self._log_head()
        line = canonical_json({"ts": self._clock(), "event": event, **data, "prev": prev})
        try:
            size: int | None = os.lstat(log).st_size
        except FileNotFoundError:
            size = None
        try:
            append_line(log, line)
        except OSError:
            self._cut_log(size)  # a partial record from a failed write (else quarantined later)
            raise
        new_head = _sha(line)
        try:
            atomic_write(head_path, (new_head + "\n").encode())
        except OSError as e:
            # Decide on the state on disk, not on the exception (RW38): if log.head already
            # names the record, it is committed and must never be cut.
            try:
                committed = self._log_head() == new_head
            except OSError:
                committed = False
            if committed:
                return
            if self._cut_log(size):
                raise
            _logger.warning("%s: log.head not updated (%s); the next recovery advances it",
                            printable(self.root.name), printable(e.strerror or str(e)))

    def _cut_log(self, size: int | None) -> bool:
        """Truncate ``log.jsonl`` back to ``size`` bytes (0 if it did not exist)."""
        try:
            fd = open_regular(self.root / "log.jsonl", os.O_WRONLY)
        except FileNotFoundError:
            return True
        except OSError:
            return False
        try:
            os.ftruncate(fd, size or 0)
            os.fsync(fd)
            return True
        except OSError:
            return False
        finally:
            os.close(fd)

    def _log_head(self) -> str:
        """The head hash (zeros if there is no ``log.head``). ``OSError`` if it is not a
        regular file (RW14)."""
        try:
            fd = open_regular(self.root / "log.head", os.O_RDONLY)
        except FileNotFoundError:
            return _ZERO
        with os.fdopen(fd, "rb") as f:
            return f.read(4096).decode("utf-8", "replace").strip()

    def _log_repair(self) -> tuple[Literal["ok", "advance", "torn", "broken"], Any]:
        """What the end of the log needs (O(1): reads only the last records)."""
        try:
            head = self._log_head()
            lines, whole, torn, torn_at = _log_tail(self.root / "log.jsonl")
        except FileNotFoundError:
            return "ok", None  # verify_log decides whether a head without a log is broken
        except OSError:
            return "broken", None  # not a regular file (symlink, FIFO, directory): RW14
        if lines and not lines[-1]:
            return "broken", None  # a blank last line is not a record (RW13)
        last = _sha_b(lines[-1]) if lines else _ZERO
        if torn:
            return ("torn", (torn, torn_at)) if last == head else ("broken", None)
        if last == head:
            return "ok", None
        if len(lines) == 2:
            if not lines[0]:
                return "broken", None  # a blank line before it: not provably one behind
            before = _sha_b(lines[0])
        elif whole:
            before = _ZERO  # the only line of the log
        else:  # pragma: no cover - _log_tail always returns two lines unless whole
            return "broken", None
        if before == head and _is_record(lines[-1], prev=head):
            return "advance", _sha_b(lines[-1])
        return "broken", None

    def _quarantine_path(self, torn: bytes) -> Path:
        """``log.torn-<sha256 prefix>``, or with ``-<n>`` when that name is taken by something
        other than a file or symlink (a planted directory must not block writes: O12)."""
        base = f"log.torn-{hashlib.sha256(torn).hexdigest()[:16]}"
        for n in range(100):
            q = self.root / (base if n == 0 else f"{base}-{n}")
            try:
                st = os.lstat(q)
            except FileNotFoundError:
                return q
            if stat.S_ISREG(st.st_mode) or stat.S_ISLNK(st.st_mode):
                return q  # atomic_write replaces it (never follows a symlink)
        raise OSError(f"{self.root}: no free quarantine name for {base}")

    def _recover_log(self) -> list[str]:
        """Repair a crash between append and head update, or a torn last line (see the module
        docstring). The caller holds the project lock. Returns what was repaired."""
        done: list[str] = []
        kind, arg = self._log_repair()
        if kind == "torn":
            torn, at = arg
            quarantine = self._quarantine_path(torn)
            atomic_write(quarantine, torn)
            fd = open_regular(self.root / "log.jsonl", os.O_RDWR)
            try:
                os.ftruncate(fd, at)
                os.fsync(fd)
            finally:
                os.close(fd)
            msg = (f"{printable(str(self.root))}: moved a torn last log record ({len(torn)} "
                   f"bytes) to {quarantine.name}")
            _logger.warning(msg)
            done.append(msg)
            self._append("log_tail_quarantined", bytes=len(torn), file=quarantine.name)
        elif kind == "advance":
            atomic_write(self.root / "log.head", (arg + "\n").encode())
            msg = (f"{printable(str(self.root))}: advanced log.head over the last log record "
                   "(the process stopped between appending it and updating the head)")
            _logger.warning(msg)
            done.append(msg)
            self._append("log_head_recovered", record=arg)
        return done

    def _recover_log_if_needed(self) -> None:
        if not self._lock.cross_process:
            return  # RW15: report only; another process may be mid-append
        try:
            if self._log_repair()[0] in ("ok", "broken"):
                return  # the common case takes no lock
            with self._lock():
                self._recover_log()  # re-checked under the lock: a live writer may be mid-way
        except OSError as e:  # e.g. a read-only project: verify_log will report the state
            _logger.warning("%s: log recovery skipped: %s", printable(str(self.root)),
                            printable(str(e)))

    def log_integrity(self) -> str | None:
        """``None`` if the log verifies, else the :class:`LogIntegrityError` message. A
        failure seen without the lock is checked again under it, so a writer between its
        append and its head update is not reported (O10). An unlogged change (RW32) is
        reported first."""
        unlogged = self.unlogged_change()
        if unlogged is not None:
            return unlogged
        try:
            self.verify_log()
        except LogIntegrityError as first:
            try:
                with self._lock():
                    self.verify_log()
            except LogIntegrityError as e:
                return str(e)
            except OSError:  # cannot lock (e.g. read-only): keep the lock-free answer
                return str(first)
        return None

    def verify_log(self) -> int:
        """Check the hash chain of ``log.jsonl``; returns the number of events.

        Raises :class:`LogIntegrityError` if a line was edited, removed, inserted or
        reordered, is not a JSON record, if ``log.jsonl``/``log.head`` is not a regular file,
        or if ``log.head`` does not match the last line. (A crash between the append and the
        head update, or inside the append, is repaired by :meth:`open` before it gets here;
        see the module docstring.)
        """
        prev, n = _ZERO, 0
        try:
            fd = open_regular(self.root / "log.jsonl", os.O_RDONLY)
        except FileNotFoundError:
            fd = None
        except PermissionError:  # RW23: say why
            raise LogIntegrityError("log.jsonl is not readable (permission denied)") from None
        except OSError:
            raise LogIntegrityError("log.jsonl is not a regular file") from None
        if fd is not None:
            with os.fdopen(fd, "rb") as f:
                for i, raw in enumerate(f, 1):
                    if not raw.endswith(b"\n"):
                        raise LogIntegrityError(f"log.jsonl line {i}: incomplete record")
                    line = raw[:-1]
                    if not line:
                        continue
                    try:
                        rec = json.loads(line, parse_constant=_no_constant)
                    except (ValueError, RecursionError):
                        raise LogIntegrityError(f"log.jsonl line {i}: not a JSON record") from None
                    if not isinstance(rec, dict) or rec.get("prev") != prev:
                        raise LogIntegrityError(f"log.jsonl line {i}: broken hash chain")
                    prev, n = _sha_b(line), n + 1
        try:
            head = self._log_head()
        except PermissionError:  # RW23: say why
            raise LogIntegrityError("log.head is not readable (permission denied)") from None
        except OSError:
            raise LogIntegrityError("log.head is not a regular file") from None
        if head != prev:
            raise LogIntegrityError("log.head does not match the last log line")
        return n

    def events(self) -> Iterator[dict[str, Any]]:
        """Events from ``log.jsonl`` after verifying its hash chain."""
        self.verify_log()
        try:
            fd = open_regular(self.root / "log.jsonl", os.O_RDONLY)
        except FileNotFoundError:
            return
        with os.fdopen(fd, "rb") as f:
            for line in f:
                if line.strip():
                    yield json.loads(line)


def _bytes_or_none(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except OSError:
        return None


def _write_landed(path: Path, data: bytes) -> bool:
    """``atomic_write``, deciding on the state on disk rather than on the exception: an error
    raised once ``data`` is in place (a step after the rename) is not a failed write, so the
    caller logs the change rather than leaving it unlogged (RW38). Returns ``False``, writing
    nothing, if the file already holds ``data``: there is then nothing to undo either."""
    if _bytes_or_none(path) == data:
        return False
    try:
        atomic_write(path, data)
    except OSError:
        if _bytes_or_none(path) != data:
            raise
        _logger.warning("%s: written, but the write reported an error afterwards",
                        printable(path.name))
    return True


def _sha(line: str) -> str:
    return hashlib.sha256(line.encode("utf-8")).hexdigest()


def _no_constant(name: str) -> Any:
    raise ValueError(f"{name} is not JSON")  # NaN, Infinity, -Infinity (RW12)


def _sha_b(line: bytes) -> str:
    return hashlib.sha256(line).hexdigest()


def _log_tail(path: Path) -> tuple[list[bytes], bool, bytes, int]:
    """The last two lines of ``path`` (without their newline; blank lines kept, so adjacency
    is exact: RW13), whether those are all its lines, the bytes after the last newline, and
    their offset. Reads from the end only; ``OSError`` unless ``path`` is a regular file."""
    fd = open_regular(path, os.O_RDONLY)
    with os.fdopen(fd, "rb") as f:
        size = f.seek(0, os.SEEK_END)
        want = 1 << 16
        while True:
            start = max(0, size - want)
            f.seek(start)
            data = f.read(size - start)
            if start == 0 or data.count(b"\n") >= 3:
                break
            want *= 4
    cut = data.rfind(b"\n") + 1
    lines = data[:cut].split(b"\n")[:-1]
    if start > 0:
        lines = lines[1:]  # the first piece may begin mid-line
    return lines[-2:], start == 0 and len(lines) <= 2, data[cut:], start + cut


def _is_record(line: bytes, *, prev: str) -> bool:
    """A complete log record as :meth:`Project._append` writes it, chained onto ``prev``."""
    try:
        text = line.decode("utf-8")
        rec = json.loads(text, parse_constant=_no_constant)
        return (isinstance(rec, dict) and rec.get("prev") == prev
                and isinstance(rec.get("event"), str) and isinstance(rec.get("ts"), str)
                and canonical_json(rec) == text)
    except (ValueError, RecursionError, TypeError):  # NaN/Infinity, deep nesting: RW12
        return False


def _pretty(doc: dict[str, Any]) -> bytes:
    return (json.dumps(doc, indent=2, sort_keys=True) + "\n").encode("utf-8")
