"""Service-layer errors. Each carries a stable ``code`` and an HTTP status for the API layer."""

from __future__ import annotations

from typing import Any

__all__ = [
    "ComponentRequiredServiceError",
    "ConcurrencyQuotaError",
    "ConflictError",
    "ImportFailedError",
    "ImportLimitError",
    "InvalidRequestError",
    "NotFoundError",
    "PathNotAllowedError",
    "PermissionDeniedError",
    "ProjectUnreadableError",
    "ProjectUnwritableError",
    "QuotaExceededError",
    "ServiceError",
    "SettingsInvalidError",
    "UnavailableError",
    "UnsafeImportError",
    "from_store_error",
]


class ServiceError(Exception):
    """Base class. ``details`` is JSON-serialisable context (e.g. validation errors)."""

    code = "error"
    status = 400

    def __init__(self, message: str, *, details: Any = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details

    def to_dict(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, "details": self.details}


class NotFoundError(ServiceError):
    code = "not_found"
    status = 404


class InvalidRequestError(ServiceError):
    code = "invalid_request"
    status = 422


class PermissionDeniedError(ServiceError):
    code = "permission_denied"
    status = 403


class PathNotAllowedError(PermissionDeniedError):
    """A file path the caller may not use: any path from an HTTP caller (content only), or an
    agent's path outside the project folder and the user-approved import directories (after
    resolving symbolic links), with a ``..`` component, or naming a hidden file or folder."""

    code = "path_not_allowed"


class ImportFailedError(InvalidRequestError):
    """The imported content is malformed or unsupported (an importer refused it)."""

    code = "import_failed"


class UnsafeImportError(ImportFailedError):
    """The importer refused the content for safety (DTDs or entities, a reference that leaves
    the import directory, a URL)."""

    code = "unsafe_input"


class ComponentRequiredServiceError(ImportFailedError):
    """The import needs an on-demand component that is not installed (STEP/IGES: ``cad``).
    ``details`` is :meth:`aeroforge.optional.ComponentRequiredError.offer`: what is missing and
    the consented installation command, for a user interface to show (issue #94 item 3). Nothing
    is downloaded or installed on the caller's behalf."""

    code = "component_required"


class ImportLimitError(ImportFailedError):
    """The upload or the imported content exceeds a size or count limit."""

    code = "limit_exceeded"
    status = 413


class ConflictError(ServiceError):
    code = "conflict"
    status = 409


class SettingsInvalidError(ConflictError):
    """A settings section an AI agent's action depends on cannot be read: the action is
    refused until a person repairs it in Settings (its defaults could be looser)."""

    code = "settings_invalid"


class ProjectUnreadableError(ServiceError):
    """A project exists but its ``project.json`` does not load (unsupported format version,
    invalid JSON or fields, unreadable file), or a revision it needs is unreadable (corrupt,
    empty, not its hash, a FIFO or a directory): reported, never a 500."""

    code = "project_unreadable"
    status = 422


class ProjectUnwritableError(ConflictError):
    """The project can be read but not written: its lock file ``.lock`` is not a regular file,
    cannot be opened or cannot be locked; the file system refuses the write (no
    permission, read-only, full); the event log cannot be recovered or appended to, in
    which case nothing was changed: the event is written before the change (#18
    write-ahead); or the event log failed its integrity check (writes wait for a reseal)."""

    code = "project_unwritable"


class QuotaExceededError(ServiceError):
    """A run would exceed the starting AI agent's compute quota (cases, evaluations or nodes
    per run; :mod:`aeroforge.service.quota`). Only agent principals get it. 409: the same
    request can never succeed by being retried (issue #101)."""

    code = "quota_exceeded"
    status = 409


class ConcurrencyQuotaError(QuotaExceededError):
    """The agent already has ``max_concurrent_jobs`` runs in progress. 429: the same request
    succeeds once one of them finishes."""

    status = 429


class UnavailableError(ServiceError):
    """A capability is not installed or not enabled (optional dependency, solver, AI)."""

    code = "unavailable"
    status = 503


def from_store_error(exc: BaseException) -> ServiceError | None:
    """The typed service error for a project-store error, or ``None``. Used by the HTTP API,
    the MCP server and the CLI alike, so each answers the same code.
    Messages are escaped and never contain a path or a caller-supplied revision text."""
    from aeroforge.project.fsutil import LockFileError, ProjectWriteError
    from aeroforge.project.store import (
        ApprovalIntegrityError,
        LogIntegrityError,
        RevisionNotFoundError,
        RevisionUnreadableError,
    )
    from aeroforge.textsafe import printable

    if isinstance(exc, LockFileError):
        return ProjectUnwritableError("the project cannot be written: its lock file .lock is "
                                      f"unusable ({printable(exc.strerror or 'error')})")
    if isinstance(exc, ProjectWriteError):
        return ProjectUnwritableError(
            f"the project cannot be written: {printable(exc.strerror or 'error')}")
    if isinstance(exc, LogIntegrityError):
        # the store fails closed on a damaged or unreadable log (#18): writes are refused
        # until a human inspects it and reseals it; the message says how
        return ProjectUnwritableError(
            f"the project cannot be written: its event log failed its integrity check: "
            f"{printable(str(exc))}")
    if isinstance(exc, ApprovalIntegrityError):
        return ProjectUnreadableError(f"an approval cannot be verified: {printable(str(exc))}")
    if isinstance(exc, RevisionUnreadableError):
        return ProjectUnreadableError(f"a revision cannot be read: {printable(str(exc))}")
    if isinstance(exc, RevisionNotFoundError):
        return NotFoundError("revision not found")  # never echoes the reference
    return None
