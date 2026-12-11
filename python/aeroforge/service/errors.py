"""Service-layer errors. Each carries a stable ``code`` and an HTTP status for the API layer."""

from __future__ import annotations

from typing import Any

__all__ = [
    "ConflictError",
    "InvalidRequestError",
    "NotFoundError",
    "OverBudgetError",
    "PermissionDeniedError",
    "ProjectUnreadableError",
    "ProjectUnwritableError",
    "ServiceError",
    "UnavailableError",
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


class ConflictError(ServiceError):
    code = "conflict"
    status = 409


class OverBudgetError(ConflictError):
    """The pre-run resource estimate exceeds the configured budget (D-018)."""

    code = "over_budget"


class ProjectUnreadableError(ServiceError):
    """A project exists but its ``project.json`` does not load (unsupported format version,
    invalid JSON or fields, unreadable file): reported, never a 500 (RW21)."""

    code = "project_unreadable"
    status = 422


class ProjectUnwritableError(ConflictError):
    """The project can be read but not written: its lock file ``.lock`` is not a regular file
    or cannot be opened (RW22). Fix or remove ``.lock`` by hand."""

    code = "project_unwritable"


class UnavailableError(ServiceError):
    """A capability is not installed or not enabled (optional dependency, solver, AI)."""

    code = "unavailable"
    status = 503
