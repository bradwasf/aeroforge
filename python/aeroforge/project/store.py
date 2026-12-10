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

Head updates are compare-and-swap: committing with ``update_head=True`` requires the parent
to equal the current head, so two writers starting from the same head cannot silently
overwrite each other (the second gets :class:`HeadConflictError`).
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from aeroforge.model.aircraft import Aircraft
from aeroforge.model.canonical import canonical_json, sha256_hex
from aeroforge.model.migrations import load_aircraft
from aeroforge.project.authority import HumanApprovalCapability, in_agent_context
from aeroforge.project.diff import Change, diff_models
from aeroforge.project.fsutil import ProjectLock, append_line, atomic_write, write_once
from aeroforge.project.results import ResultStore

__all__ = [
    "Actor",
    "Approval",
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


class LogIntegrityError(RuntimeError):
    """``log.jsonl`` does not form an intact hash chain."""


_ZERO = "0" * 64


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
        return cls(root, clock=clock)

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
            write_once(
                self.root / "revisions" / f"{rev_id}.json", canonical_json(doc).encode("utf-8")
            )
            self._log(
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
        atomic_write(self.root / "project.json", _pretty(doc))
        self._log("head_moved", revision=rev_id, previous=expected)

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
            atomic_write(
                self.root / "approvals" / f"{rev_id}.json",
                canonical_json(ap.model_dump()).encode("utf-8"),
            )
            self._log(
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

    def status(self, rev_id: str) -> Literal["draft", "approved"]:
        return "approved" if self.approval(rev_id) is not None else "draft"

    # --- diff and log ------------------------------------------------------------
    def diff(self, old: str, new: str) -> list[Change]:
        """Structural diff between two revisions' models (JSON-pointer paths, SI units)."""
        return diff_models(self.model_dict(old), self.model_dict(new))

    def log_event(self, event: str, **data: Any) -> None:
        """Append an event to ``log.jsonl`` (for service-layer use)."""
        with self._lock():
            self._log(event, **data)

    def _log(self, event: str, **data: Any) -> None:
        head_path = self.root / "log.head"
        prev = head_path.read_text().strip() if head_path.exists() else _ZERO
        line = canonical_json({"ts": self._clock(), "event": event, **data, "prev": prev})
        append_line(self.root / "log.jsonl", line)
        atomic_write(head_path, (_sha(line) + "\n").encode())

    def verify_log(self) -> int:
        """Check the hash chain of ``log.jsonl``; returns the number of events.

        Raises :class:`LogIntegrityError` if a line was edited, removed, inserted or
        reordered, or if ``log.head`` does not match the last line (a crash between the
        append and the head update also shows up here).
        """
        prev, n = _ZERO, 0
        try:
            with open(self.root / "log.jsonl", encoding="utf-8") as f:
                for i, raw in enumerate(f, 1):
                    line = raw.rstrip("\n")
                    if not line:
                        continue
                    if json.loads(line).get("prev") != prev:
                        raise LogIntegrityError(f"log.jsonl line {i}: broken hash chain")
                    prev, n = _sha(line), n + 1
        except FileNotFoundError:
            pass
        head_path = self.root / "log.head"
        head = head_path.read_text().strip() if head_path.exists() else _ZERO
        if head != prev:
            raise LogIntegrityError("log.head does not match the last log line")
        return n

    def events(self) -> Iterator[dict[str, Any]]:
        """Events from ``log.jsonl`` after verifying its hash chain."""
        self.verify_log()
        try:
            with open(self.root / "log.jsonl", encoding="utf-8") as f:
                for line in f:
                    if line.strip():
                        yield json.loads(line)
        except FileNotFoundError:
            return


def _sha(line: str) -> str:
    return hashlib.sha256(line.encode("utf-8")).hexdigest()


def _pretty(doc: dict[str, Any]) -> bytes:
    return (json.dumps(doc, indent=2, sort_keys=True) + "\n").encode("utf-8")
