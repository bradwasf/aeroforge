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
      .lock                   advisory lock file

A revision document is ``{"revision": {model_hash, parent, timestamp, author, author_kind,
message, schema_version}, "model": <canonical model dict>}``; its id is the SHA-256 of its
canonical JSON, so the id covers both the model and the metadata, and any tampering is
detected on read. ``model_hash`` (SHA-256 of the canonical model alone) identifies identical
models across revisions.

Status is ``draft`` until a *verified* approval exists. Every revision is created as a
draft; approval requires a :class:`~aeroforge.project.authority.HumanApprovalCapability`,
which only the human-facing service layer can mint (see ``authority.py`` for the trust
boundary and DECISIONS D-019 for the threat model). ``commit(approve=capability)`` is a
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

Head updates are compare-and-swap: committing with ``update_head=True`` requires the parent
to equal the current head, so two writers starting from the same head cannot silently
overwrite each other (the second gets :class:`HeadConflictError`).
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import re
import secrets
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
    append_line,
    atomic_write,
    write_once,
)
from aeroforge.project.results import ResultStore

__all__ = [
    "Actor",
    "Approval",
    "ApprovalIntegrityError",
    "HeadConflictError",
    "LogIntegrityError",
    "PermissionDeniedError",
    "Project",
    "Revision",
    "RevisionNotFoundError",
]

FORMAT = "aeroforge-project"
FORMAT_VERSION = 1
_REV_ID = re.compile(r"^[0-9a-f]{64}$")
_PROJECT_ID = re.compile(r"^[0-9a-f]{32}$")

AuthorKind = Literal["human", "ai_agent"]


class HeadConflictError(RuntimeError):
    """The project head moved since the caller read it."""


class PermissionDeniedError(PermissionError):
    """The actor may not perform this action (e.g. an AI agent approving)."""


class RevisionNotFoundError(KeyError):
    pass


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
        for f in ("log.jsonl", "log.head"):
            if (root / f).exists():  # never a crash state of create (see below)
                raise FileExistsError(f"{root} contains {f} without project.json")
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
            # write-ahead (R4-6): the event is durable in the staged creation record before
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
        doc = json.loads((root / "project.json").read_text(encoding="utf-8"))
        if doc.get("format") != FORMAT:
            raise ValueError(f"{root} is not an AeroForge project")
        if doc.get("format_version") != FORMAT_VERSION:
            raise ValueError(f"unsupported project format_version {doc.get('format_version')}")
        p = cls(root, clock=clock)
        # roll crash leftovers forward now; real damage is reported by reads and writes
        # (opening must still work so that the project can be inspected and resealed)
        with contextlib.suppress(LogIntegrityError, PermissionError):
            p.recover_log()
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
            write_once(
                self.root / "revisions" / f"{rev_id}.json", canonical_json(doc).encode("utf-8")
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
        p = self._revision_path(rev_id, must_exist=True)
        doc = json.loads(p.read_bytes())
        if sha256_hex(doc) != rev_id:
            raise RuntimeError(f"revision {rev_id} failed its integrity check")
        return doc

    def revision(self, rev_id: str) -> Revision:
        return Revision(id=rev_id, **self._read_revision_doc(rev_id)["revision"])

    def model(self, rev_id: str | None = None) -> Aircraft:
        """Validated model of ``rev_id`` (default: head), migrated if stored at an older
        schema version."""
        rid = rev_id or self.head
        if rid is None:
            raise RevisionNotFoundError("project has no revisions")
        return load_aircraft(self._read_revision_doc(rid)["model"])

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
        """All revisions, ordered by timestamp then id (stray files are skipped; see
        :meth:`stray_revision_files`)."""
        out = [
            self.revision(p.stem)
            for p in (self.root / "revisions").glob("*.json")
            if _REV_ID.match(p.stem)
        ]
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
        """Move the head (e.g. check out an older revision). ``expected`` enables CAS."""
        with self._lock():
            self._revision_path(rev_id, must_exist=True)
            self._set_head(rev_id, expected=self.head if expected == "any" else expected)

    def _set_head(self, rev_id: str, *, expected: str | None) -> None:
        doc = self._project_doc()
        if doc["head"] != expected:
            raise HeadConflictError(f"head is {doc['head']}, expected {expected}")
        doc["head"] = rev_id
        # write-ahead, and the effect lies inside the announcement window: log.head moves to
        # the event only after project.json is written, so after a completed move
        # project.json head must equal the logged target (R4-5)
        self._write_event(
            "head_moved",
            {"revision": rev_id, "previous": expected},
            effect=lambda: atomic_write(self.root / "project.json", _pretty(doc)),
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
                    atomic_write(path, canonical_json(existing.model_dump()).encode("utf-8"))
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
            atomic_write(path, canonical_json(record).encode("utf-8"))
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
            on_disk: Approval | None = Approval.model_validate_json(path.read_bytes())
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
        elif on_disk is None:  # entry from before D-019: only the record's hash was logged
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

    def status(self, rev_id: str) -> Literal["draft", "approved"]:
        """``approved`` only for a verified approval (see :meth:`approval`, which raises on
        an approval file that the log does not confirm)."""
        return "approved" if self.approval(rev_id) is not None else "draft"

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
        if type(event) is not str or any(type(k) is not str for k in data):
            raise TypeError("event names and field names must be str")
        if event in RESERVED_EVENTS:
            raise PermissionDeniedError(f"event {event!r} is written only by the project store")
        if "prev" in data or "ts" in data or "project" in data:
            raise ValueError("'prev', 'ts' and 'project' are set by the log")
        with self._lock():
            self._log(event, **data)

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
                obj = json.loads(line)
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
        try:
            data = self._log_path.read_bytes()
        except FileNotFoundError:
            data = b""
        entries, hashes, end = self._parse_lines(data, pid)
        try:
            tokens = self._head_path.read_text(encoding="utf-8").split()
        except FileNotFoundError:
            tokens = []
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
            rid = str(e.get("revision"))
            if not (_REV_ID.match(rid) and self._revision_intact(rid)):
                return "head_moved to a missing or damaged revision"
            if self._project_doc().get("head") not in (e.get("previous"), rid):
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
            if path.exists() and path.read_bytes() != canonical_json(ap.model_dump()).encode():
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
            why = self._adoptable(e, first=k + i == 0)
            if why:
                raise LogIntegrityError(f"log.jsonl: {why}; not adopted. {RECOVERY_HINT}")
        if st.torn:
            try:
                obj = json.loads(st.torn.decode("utf-8"))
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
                why = self._adoptable(obj, first=not st.hashes)
                if why:
                    raise LogIntegrityError(f"log.jsonl: {why}; not adopted. {RECOVERY_HINT}")
                actions.append("complete_unterminated_line")
            else:
                actions.append("truncate_torn_tail")
        if pending or "complete_unterminated_line" in actions:
            actions.append("roll_head_forward")
        entries = list(st.entries)
        if "complete_unterminated_line" in actions:
            entries.append(json.loads(st.torn.decode("utf-8")))
        self._check_revisions_logged(entries)  # reported first: the most specific message
        self._check_identity(entries)
        if self._head_to_complete(entries, k) is not None:
            actions.append("complete_head_move")
        return actions

    def _check_identity(self, entries: list[dict[str, Any]]) -> None:
        """R4-4: ``project.json`` ``name`` and ``created`` must be those the log records for
        this project (``project_created``: its ``name`` and ``ts``; a later ``log_resealed``
        restates them). A ``project.json`` edited or copied over another project's log, or a
        log copied under another ``project.json`` of the same id, differs here. Projects
        that share an id *and* these fields (a byte copy of a directory) cannot be told
        apart without a keyed secret (D-019, Known limits)."""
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
        """R4-5: ``project.json`` ``head`` must be the head the log last recorded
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
            f"project.json head {actual} is not the head recorded in the log ({expect}): the "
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
        try:
            raw = stage.read_bytes()
        except FileNotFoundError:
            return
        doc = self._project_doc()
        try:
            obj = json.loads(raw.decode("utf-8"))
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
        try:
            data = self._log_path.read_bytes()
        except FileNotFoundError:
            data = b""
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
        leftovers tolerated) when the project lock cannot be taken (read-only access)."""
        try:
            with self._lock():
                st = self._recover_log()
        except PermissionError:
            st = self._scan_log()
            actions = self._plan_recovery(st)  # raises on real damage
            del actions  # pending crash leftovers: the complete lines are still valid
        self._check_revisions_logged(st.entries)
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
        """R4-7: names in ``revisions/`` that differ from a canonical revision file name only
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
        effect: Callable[[], None] | None = None,
    ) -> None:
        """Append one event chained from ``st.tip``: announce its hash in ``log.head``,
        append it (fsynced), run ``effect`` (if any: the head move), then advance
        ``log.head`` to it."""
        line = self._event_line(event, data, prev=st.tip, pid=st.pid)
        h = _sha(line)
        atomic_write(self._head_path, f"{st.tip} {h}\n".encode())
        append_line(self._log_path, line)
        if effect is not None:
            effect()
        atomic_write(self._head_path, (h + "\n").encode())

    def _log(self, event: str, **data: Any) -> None:
        """Write an event (caller holds the lock). Fails closed on a damaged log."""
        self._write_event(event, data)

    def _write_event(
        self, event: str, data: dict[str, Any], effect: Callable[[], None] | None = None
    ) -> None:
        st = self._recover_log()
        self._check_revisions_logged(st.entries)
        self._append_entry(st, event, data, effect)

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
                    obj = json.loads(line)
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


def _pretty(doc: dict[str, Any]) -> bytes:
    return (json.dumps(doc, indent=2, sort_keys=True) + "\n").encode("utf-8")
