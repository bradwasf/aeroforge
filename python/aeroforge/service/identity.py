"""Who is acting: verified human sessions vs. unprivileged AI-agent principals.

Approval (and other human-only actions) needs a :class:`HumanSession`. Sessions are minted
only by :meth:`AeroForgeService.local_session`, which the human-facing layers call — the
HTTP app (bound to the OS user running the local server) and the CLI. The MCP server and the
AI assistant are constructed with an :class:`AgentPrincipal` and a tool gateway that never
exposes the minter, so agent paths cannot obtain one.

A session carries an HMAC tag over its user name and session id keyed by a per-service
random secret; the service verifies the tag on every privileged call, so a session object
made by hand (or by another service instance) is rejected. Approval itself needs the
project store's :class:`~aeroforge.project.HumanApprovalCapability`, which the service mints
from a verified session at the moment of approval.

Two further guards keep agents away from that power:

* **process**: ``aeroforge-mcp`` calls :func:`aeroforge.project.enter_agent_context` at
  start-up; afterwards neither sessions nor capabilities can be minted in that process;
* **call**: every agent tool call runs inside :func:`agent_scope`; minting sessions or
  approving from inside an agent tool call is refused (this protects the in-process AI
  assistant of the HTTP server).

These are capability disciplines inside one trusted codebase, not a security boundary
against code that deliberately bypasses them.
"""

from __future__ import annotations

import contextlib
import contextvars
import getpass
import hashlib
import hmac
import secrets
from collections.abc import Iterator
from dataclasses import dataclass, field

from aeroforge.project import Actor, in_agent_context
from aeroforge.service.errors import PermissionDeniedError

__all__ = [
    "AgentPrincipal",
    "HumanSession",
    "Principal",
    "SessionAuthority",
    "agent_scope",
    "in_agent_scope",
]

_AGENT_SCOPE: contextvars.ContextVar[bool] = contextvars.ContextVar("aeroforge_agent", default=False)


@contextlib.contextmanager
def agent_scope() -> Iterator[None]:
    """Mark the current call as made on behalf of an AI agent (see module docs)."""
    token = _AGENT_SCOPE.set(True)
    try:
        yield
    finally:
        _AGENT_SCOPE.reset(token)


def in_agent_scope() -> bool:
    """True inside an agent tool call or in a process that entered agent context."""
    return _AGENT_SCOPE.get() or in_agent_context()


@dataclass(frozen=True)
class HumanSession:
    """A verified local human user (obtain from ``AeroForgeService.local_session``)."""

    user: str
    session_id: str
    _tag: bytes = field(repr=False, compare=False)

    @property
    def actor(self) -> Actor:
        return Actor(name=self.user, kind="human")


@dataclass(frozen=True)
class AgentPrincipal:
    """An AI agent (MCP client or the built-in assistant). Holds no privileges."""

    name: str = "ai-agent"

    @property
    def actor(self) -> Actor:
        return Actor(name=self.name, kind="ai_agent")


Principal = HumanSession | AgentPrincipal


def _os_user() -> str:
    """Login name of the OS user (Windows: USERNAME; POSIX: env or the password database)."""
    try:
        return getpass.getuser()
    except (OSError, KeyError, ImportError):  # no env var and no pwd entry (e.g. containers)
        raise PermissionDeniedError(
            "cannot determine the OS user for the local session; pass a user name"
        ) from None


class SessionAuthority:
    """Mints and verifies :class:`HumanSession` objects (one secret per service)."""

    def __init__(self) -> None:
        self.__key = secrets.token_bytes(32)

    def _tag(self, user: str, session_id: str) -> bytes:
        msg = f"{user}\0{session_id}".encode()
        return hmac.new(self.__key, msg, hashlib.sha256).digest()

    def mint(self, user: str | None = None) -> HumanSession:
        if in_agent_scope():
            raise PermissionDeniedError("human sessions cannot be created in agent context")
        name = user or _os_user()
        if not name or len(name) > 200 or "\0" in name:
            raise ValueError("invalid user name")
        sid = secrets.token_hex(8)
        return HumanSession(name, sid, self._tag(name, sid))

    def verify(self, by: object) -> Actor:
        """The actor for ``by``; raises if a human session's tag does not verify."""
        if isinstance(by, AgentPrincipal):
            return by.actor
        if isinstance(by, HumanSession) and hmac.compare_digest(
            by._tag, self._tag(by.user, by.session_id)
        ):
            return by.actor
        raise PermissionDeniedError("this action needs a verified local human session")

    def require_human(self, by: object, action: str) -> Actor:
        if not isinstance(by, HumanSession):
            raise PermissionDeniedError(f"only a verified human session may {action}")
        if in_agent_scope():
            raise PermissionDeniedError(f"cannot {action} from an AI-agent context")
        return self.verify(by)
