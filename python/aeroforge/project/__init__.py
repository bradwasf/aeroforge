"""Project directory, content-addressed revision store, diff and result store.

See ARCHITECTURE.md §2 and ``docs/modules/graph.md`` (result store).
"""

from aeroforge.project.authority import (
    AGENT_CONTEXT_ENV,
    HumanApprovalCapability,
    enter_agent_context,
    in_agent_context,
    mint_human_approval_capability,
)
from aeroforge.project.diff import Change, diff_documents, diff_models
from aeroforge.project.results import CorruptResultError, ResultStore
from aeroforge.project.store import (
    Actor,
    Approval,
    ApprovalIntegrityError,
    HeadConflictError,
    LogIntegrityError,
    PermissionDeniedError,
    Project,
    Revision,
    RevisionNotFoundError,
)

__all__ = [
    "AGENT_CONTEXT_ENV",
    "Actor",
    "Approval",
    "ApprovalIntegrityError",
    "Change",
    "CorruptResultError",
    "HeadConflictError",
    "HumanApprovalCapability",
    "LogIntegrityError",
    "PermissionDeniedError",
    "Project",
    "ResultStore",
    "Revision",
    "RevisionNotFoundError",
    "diff_documents",
    "diff_models",
    "enter_agent_context",
    "in_agent_context",
    "mint_human_approval_capability",
]
