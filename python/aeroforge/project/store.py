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

Status is ``draft`` until a *verified* approval exists. Every revision is created as a
draft; approval requires a :class:`~aeroforge.project.authority.HumanApprovalCapability`,
which only the human-facing service layer can mint (see ``authority.py`` for the trust
boundary and DECISIONS D-019 for the threat model). ``commit(approve=capability)`` is a
convenience for a human author and is refused for AI agents. An approval is valid only if the
hash-chained log holds a matching ``revision_approved`` entry (which carries the full record);
``approvals/<id>.json`` is a readable copy, and one without a matching log entry is rejected
with :class:`ApprovalIntegrityError`.

``log.jsonl`` is hash-chained: every line carries ``prev`` = SHA-256 of the previous line
(64 zeros for the first) and ``log.head`` holds the hash of the last line, so editing,
deleting or reordering past events is detected by :meth:`Project.verify_log` (also run by
:meth:`Project.events` and before every write). Every revision file must have a
``revision_created`` entry, which also detects a truncated or deleted log.

Crash consistency (write-ahead). An event is appended (and fsynced) before ``log.head`` is
updated, and before the effect it describes (revision file, head move, approval copy) is
written. On open, read and write the log is recovered under the project lock: a complete last
line that chains from ``log.head`` rolls ``log.head`` forward; a torn (unparsable,
unterminated) last line is truncated; both are recorded as ``log_recovered`` events. Anything
else is an integrity failure: every write then fails closed with :class:`LogIntegrityError`
until a human runs ``python -m aeroforge.project reseal-log <project>``
(:meth:`Project.reseal_log`). A crash can therefore leave an event whose effect is missing
(e.g. ``revision_created`` without the file), never an effect without its event.

Head updates are compare-and-swap: committing with ``update_head=True`` requires the parent
to equal the current head, so two writers starting from the same head cannot silently
overwrite each other (the second gets :class:`HeadConflictError`).
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from aeroforge.model.aircraft import Aircraft
from aeroforge.model.canonical import canonical_json, sha256_hex
from aeroforge.model.migrations import load_aircraft
from aeroforge.project.authority import HumanApprovalCapability, in_agent_context
from aeroforge.project.diff import Change, diff_models
from aeroforge.project.fsutil import (
    ProjectLock,
    append_line,
    atomic_write,
    truncate_file,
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
    """Content of ``log.head`` (None if missing)."""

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
            atomic_write(root / "project.json", _pretty(doc))
            p._log("project_created", name=name)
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
        self._log("head_moved", revision=rev_id, previous=expected)  # write-ahead
        atomic_write(self.root / "project.json", _pretty(doc))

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

    def _log_refusal(self, rev_id: str, reason: str) -> None:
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
        try:
            on_disk: Approval | None = Approval.model_validate_json(path.read_bytes())
        except FileNotFoundError:
            on_disk = None
        if on_disk is not None and on_disk.revision != rev_id:  # copied onto another id
            raise ApprovalIntegrityError(
                f"approval for {rev_id} failed its integrity check: the record names "
                f"revision {on_disk.revision}"
            )
        event = None
        for e in self._verified_state().entries:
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
            ap = Approval.model_validate(logged)
            if ap.revision != rev_id or sha256_hex(ap.model_dump()) != event.get("approval_sha256"):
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
        ``revision_approved``) are refused, so this API cannot forge them.
        """
        if event in RESERVED_EVENTS:
            raise PermissionDeniedError(f"event {event!r} is written only by the project store")
        if "prev" in data or "ts" in data:
            raise ValueError("'prev' and 'ts' are set by the log")
        with self._lock():
            self._log(event, **data)

    # --- log internals -------------------------------------------------------------
    @property
    def _log_path(self) -> Path:
        return self.root / "log.jsonl"

    @property
    def _head_path(self) -> Path:
        return self.root / "log.head"

    def _scan_log(self) -> _LogState:
        """Parse and chain-verify the complete lines of ``log.jsonl`` (no repair)."""
        try:
            data = self._log_path.read_bytes()
        except FileNotFoundError:
            data = b""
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
            prev = _sha(line)
            entries.append(obj)
            hashes.append(prev)
        try:
            head: str | None = self._head_path.read_text(encoding="utf-8").strip()
        except FileNotFoundError:
            head = None
        return _LogState(entries, hashes, pos, data[pos:], head)

    def _plan_recovery(self, st: _LogState) -> list[str]:
        """Repairs needed to make ``st`` consistent (crash leftovers only); raises
        :class:`LogIntegrityError` for anything a crash cannot produce."""
        actions: list[str] = []
        tip, before_tip = st.tip, (st.hashes[-2] if len(st.hashes) > 1 else _ZERO)
        if st.torn:
            try:
                obj = json.loads(st.torn.decode("utf-8"))
            except ValueError:
                obj = None  # unparsable: an incomplete append
            if isinstance(obj, dict):
                if obj.get("prev") != tip:
                    raise LogIntegrityError(
                        f"log.jsonl: unterminated last line does not chain. {RECOVERY_HINT}"
                    )
                actions.append("complete_unterminated_line")
                before_tip, tip = tip, _sha(st.torn.decode("utf-8"))
            else:
                actions.append("truncate_torn_tail")
        head = _ZERO if st.head is None else st.head
        if head == tip:
            return actions
        if tip != _ZERO and head == before_tip:
            return [*actions, "roll_head_forward"]
        raise LogIntegrityError(
            "log.head does not match the last log line (the log was truncated, extended or "
            f"replaced). {RECOVERY_HINT}"
        )

    def _recover_log(self) -> _LogState:
        """Repair crash leftovers (caller holds the lock); returns the consistent state."""
        st = self._scan_log()
        actions = self._plan_recovery(st)
        if not actions:
            return st
        record: dict[str, Any] = {"actions": actions}
        if "truncate_torn_tail" in actions:
            # verified above: the trailing bytes are unterminated and not a complete entry
            record["torn_bytes"] = len(st.torn)
            record["torn_sha256"] = hashlib.sha256(st.torn).hexdigest()
            truncate_file(self._log_path, st.end)
        if "complete_unterminated_line" in actions:
            with open(self._log_path, "ab") as f:
                f.write(b"\n")
                f.flush()
                os.fsync(f.fileno())
        st = self._scan_log()
        if "roll_head_forward" in actions or "complete_unterminated_line" in actions:
            atomic_write(self._head_path, (st.tip + "\n").encode())
            st.head = st.tip
        self._append_entry(st, "log_recovered", record)
        return self._scan_log()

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
        self._check_revisions_logged(st)
        return st

    def _check_revisions_logged(self, st: _LogState) -> None:
        """m3 cross-check: every revision file needs a ``revision_created`` event (or was
        adopted by a ``log_resealed`` event), so truncating or deleting the log is detected
        as long as revisions exist."""
        missing = self._unlogged_revisions(st)
        if missing:
            raise LogIntegrityError(
                f"{len(missing)} revision file(s) have no revision_created event (first: "
                f"{missing[0]}): log.jsonl was truncated, replaced or deleted. {RECOVERY_HINT}"
            )

    def _unlogged_revisions(self, st: _LogState) -> list[str]:
        logged: set[str] = set()
        for e in st.entries:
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

    def _append_entry(self, st: _LogState, event: str, data: dict[str, Any]) -> None:
        """Append one event chained from ``st.tip`` (fsynced), then advance ``log.head``."""
        line = canonical_json({"ts": self._clock(), "event": event, **data, "prev": st.tip})
        append_line(self._log_path, line)
        atomic_write(self._head_path, (_sha(line) + "\n").encode())

    def _log(self, event: str, **data: Any) -> None:
        """Write an event (caller holds the lock). Fails closed on a damaged log."""
        st = self._recover_log()
        self._check_revisions_logged(st)
        self._append_entry(st, event, data)

    # --- log API ---------------------------------------------------------------------
    def verify_log(self) -> int:
        """Recover crash leftovers, then verify the log; returns the number of events.

        Raises :class:`LogIntegrityError` if a line was edited, removed, inserted or
        reordered, if ``log.head`` does not match the last line (other than the crash window,
        which is repaired), or if a revision file has no ``revision_created`` event.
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

    def reseal_log(self, capability: HumanApprovalCapability, note: str = "") -> dict[str, Any]:
        """Human repair of a damaged log: archive it, keep its trustworthy prefix and append
        a ``log_resealed`` event that records the archive and adopts revision files that have
        no ``revision_created`` event. Approval files without a log entry stay rejected
        (re-approve them). Requires a human capability; refused in agent context and when
        the log is intact.

        Kept prefix: the chain-consistent lines up to the one whose hash ``log.head`` names.
        If the chain breaks at line *n*, line *n − 1* is dropped too (an edit of it is what
        breaks the link); if ``log.head`` names no line, the last chain-consistent line is
        dropped (nothing vouches for it). Dropped lines stay in the archive.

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
                    ok = json.loads(line).get("prev") == prev
                except (ValueError, AttributeError):
                    ok = False
                if not ok:
                    first_bad = lineno
                    continue
                prev = _sha(line)
                hashes.append(prev)
                ends.append(pos)
            try:
                old_head: str | None = self._head_path.read_text(encoding="utf-8").strip()
            except FileNotFoundError:
                old_head = None
            if first_bad is None and old_head in hashes:
                n_keep = hashes.index(old_head) + 1
            else:
                n_keep = max(0, len(hashes) - 1)
            keep = ends[n_keep - 1] if n_keep else 0
            new_tip = hashes[n_keep - 1] if n_keep else _ZERO
            stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
            archive = f"log.jsonl.broken-{stamp}"
            atomic_write(self.root / archive, data)
            atomic_write(self._log_path, data[:keep])
            atomic_write(self._head_path, (new_tip + "\n").encode())
            st = self._scan_log()
            event = {
                "archived_log": archive,
                "archived_sha256": hashlib.sha256(data).hexdigest(),
                "archived_bytes": len(data),
                "kept_events": len(st.entries),
                "dropped_lines": total - len(st.entries),
                "first_bad_line": first_bad,
                "old_head": old_head,
                "adopted_revisions": self._unlogged_revisions(st),
                "by": capability.name,
                "session": capability.session,
                "note": note,
            }
            self._append_entry(st, "log_resealed", event)
        return {"event": "log_resealed", **event}

    def events(self) -> Iterator[dict[str, Any]]:
        """Events from ``log.jsonl`` after recovery and verification."""
        yield from self._verified_state().entries


def _sha(line: str) -> str:
    return hashlib.sha256(line.encode("utf-8")).hexdigest()


def _pretty(doc: dict[str, Any]) -> bytes:
    return (json.dumps(doc, indent=2, sort_keys=True) + "\n").encode("utf-8")
