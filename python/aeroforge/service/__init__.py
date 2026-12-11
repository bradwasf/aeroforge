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
from aeroforge.service.identity import AgentPrincipal, HumanSession, Principal
from aeroforge.service.plugins import (
    GraphTemplate,
    NodeTypeRegistry,
    Plugins,
    SolverInfo,
    StaticSolver,
    StaticSolverCatalog,
    discover,
)
from aeroforge.service.service import AeroForgeService

__all__ = [
    "Actor",
    "AeroForgeService",
    "AgentPrincipal",
    "ConflictError",
    "EventBus",
    "GraphTemplate",
    "HumanSession",
    "InvalidRequestError",
    "NodeTypeRegistry",
    "NotFoundError",
    "PermissionDeniedError",
    "Plugins",
    "Principal",
    "ServiceError",
    "SolverInfo",
    "StaticSolver",
    "StaticSolverCatalog",
    "UnavailableError",
    "discover",
]
