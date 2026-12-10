"""Use-cases shared by the HTTP API, the MCP server, the CLI and the AI assistant.

See ``docs/modules/service.md``.
"""

from aeroforge.project import Actor
from aeroforge.service.errors import (
    ConflictError,
    InvalidRequestError,
    NotFoundError,
    PermissionDeniedError,
    ServiceError,
    UnavailableError,
)
from aeroforge.service.events import EventBus
from aeroforge.service.plugins import (
    GraphTemplate,
    NodeTypeRegistry,
    Plugins,
    SolverInfo,
    StaticSolver,
    StaticSolverCatalog,
    discover,
)
from aeroforge.service.service import HUMAN, AeroForgeService

__all__ = [
    "HUMAN",
    "Actor",
    "AeroForgeService",
    "ConflictError",
    "EventBus",
    "GraphTemplate",
    "InvalidRequestError",
    "NodeTypeRegistry",
    "NotFoundError",
    "PermissionDeniedError",
    "Plugins",
    "ServiceError",
    "SolverInfo",
    "StaticSolver",
    "StaticSolverCatalog",
    "UnavailableError",
    "discover",
]
