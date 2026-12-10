"""Who is acting: verified human sessions vs. unprivileged AI-agent principals.

Approval (and other human-only actions) needs a :class:`HumanSession`. Sessions are minted
only by :meth:`AeroForgeService.local_session`, which the human-facing layers call — the
HTTP app (bound to the OS user running the local server) and the CLI. The MCP server and the
AI assistant are constructed with an :class:`AgentPrincipal` and a tool gateway that never
exposes the minter, so agent paths cannot obtain one.

A session carries an HMAC tag over its user name keyed by a per-service random secret; the
service verifies the tag on every privileged call, so a session object made by hand (or by
another service instance) is rejected. This is a structural safeguard inside one process,
not a security boundary against code that deliberately reads private attributes.
"""

from __future__ import annotations

import getpass
import hashlib
import hmac
import secrets
from dataclasses import dataclass, field

from aeroforge.project import Actor
from aeroforge.service.errors import PermissionDeniedError

__all__ = ["AgentPrincipal", "HumanSession", "Principal", "SessionAuthority"]


@dataclass(frozen=True)
class HumanSession:
    """A verified local human user (obtain from ``AeroForgeService.local_session``)."""

    user: str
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


class SessionAuthority:
    """Mints and verifies :class:`HumanSession` objects (one secret per service)."""

    def __init__(self) -> None:
        self.__key = secrets.token_bytes(32)

    def _tag(self, user: str) -> bytes:
        return hmac.new(self.__key, user.encode("utf-8"), hashlib.sha256).digest()

    def mint(self, user: str | None = None) -> HumanSession:
        name = user or getpass.getuser()
        if not name or len(name) > 200:
            raise ValueError("invalid user name")
        return HumanSession(name, self._tag(name))

    def verify(self, by: object) -> Actor:
        """The actor for ``by``; raises if a human session's tag does not verify."""
        if isinstance(by, AgentPrincipal):
            return by.actor
        if isinstance(by, HumanSession) and hmac.compare_digest(by._tag, self._tag(by.user)):
            return by.actor
        raise PermissionDeniedError("this action needs a verified local human session")

    def require_human(self, by: object, action: str) -> Actor:
        if not isinstance(by, HumanSession):
            raise PermissionDeniedError(f"only a verified human session may {action}")
        return self.verify(by)
