"""Service-layer errors. Each carries a stable ``code`` and an HTTP status for the API layer."""

from __future__ import annotations

from typing import Any

__all__ = [
    "ConflictError",
    "InvalidRequestError",
    "NotFoundError",
    "OverBudgetError",
    "PermissionDeniedError",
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


class UnavailableError(ServiceError):
    """A capability is not installed or not enabled (optional dependency, solver, AI)."""

    code = "unavailable"
    status = 503
