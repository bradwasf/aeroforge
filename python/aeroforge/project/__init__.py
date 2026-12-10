"""Project directory, content-addressed revision store, diff and result store.

See ARCHITECTURE.md §2 and ``docs/modules/graph.md`` (result store).
"""

from aeroforge.project.diff import Change, diff_documents, diff_models
from aeroforge.project.results import CorruptResultError, ResultStore
from aeroforge.project.store import (
    Actor,
    Approval,
    HeadConflictError,
    PermissionDeniedError,
    Project,
    Revision,
    RevisionNotFoundError,
)

__all__ = [
    "Actor",
    "Approval",
    "Change",
    "CorruptResultError",
    "HeadConflictError",
    "PermissionDeniedError",
    "Project",
    "ResultStore",
    "Revision",
    "RevisionNotFoundError",
    "diff_documents",
    "diff_models",
]
