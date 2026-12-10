"""Human approval capability (the AI/human trust boundary for revision approval).

Approving a revision requires a :class:`HumanApprovalCapability`. It cannot be built with
its constructor, copied into another process (it refuses pickling), or minted in a process
that has entered *agent context*.

Deployment contract (enforced by the service layer, documented here because the library
cannot authenticate callers on its own):

* The **HTTP API / CLI** (human-facing) mints a capability from the authenticated local user
  session — the OS user running the localhost UI or CLI — and passes it to
  :meth:`aeroforge.project.Project.approve`. Identity is never taken from request
  parameters.
* The **MCP server** and any AI-agent tool host call :func:`enter_agent_context` at start-up,
  before handling a request. From then on minting fails in that process (and, through the
  inherited environment variable, in its children), so no tool can obtain approval power.
  MCP tools never accept an actor kind or identity as a parameter.

Limits: this is a capability discipline inside one trusted codebase, not a cryptographic
guarantee. Hostile code running in a human-facing process could still call the minting
function (or forge an instance with ``object.__new__``); process separation (agents never
run inside the HTTP/CLI process) is what makes the boundary hold. Agent context is a
process flag plus an environment variable, so code executing inside the agent process can
clear it; and an agent that can write files in the project directory can create
``approvals/<rev>.json`` directly (approval records are not yet cross-checked against the
log). Approval records store the approver's identity, kind and session, and
approval events are part of the hash-chained ``log.jsonl``.
"""

from __future__ import annotations

import hashlib
import os
import secrets
from typing import Any, NoReturn

__all__ = [
    "AGENT_CONTEXT_ENV",
    "HumanApprovalCapability",
    "enter_agent_context",
    "in_agent_context",
    "mint_human_approval_capability",
]

AGENT_CONTEXT_ENV = "AEROFORGE_AGENT_CONTEXT"
_agent_context = False


class HumanApprovalCapability:
    """Proof that a human-facing layer authorised an approval. Mint with
    :func:`mint_human_approval_capability`; cannot be constructed, pickled or forged by
    copying attributes onto another object (``isinstance`` is checked)."""

    __slots__ = ("_id", "name", "session")

    def __init__(self, *args: Any, **kwargs: Any) -> NoReturn:
        raise TypeError("use mint_human_approval_capability() in the human-facing layer")

    def __reduce__(self) -> NoReturn:
        raise TypeError("approval capabilities cannot be pickled or sent to other processes")

    def __copy__(self) -> HumanApprovalCapability:
        return self

    def __deepcopy__(self, memo: dict[int, Any]) -> HumanApprovalCapability:
        return self

    def __setattr__(self, key: str, value: Any) -> NoReturn:
        raise AttributeError("approval capabilities are immutable")

    def __repr__(self) -> str:
        return f"HumanApprovalCapability(name={self.name!r}, session={self.session!r})"


def enter_agent_context() -> None:
    """Mark this process (and child processes started afterwards) as hosting AI agents.

    There is no API to leave agent context, but it is a flag, not a sandbox: code running in
    this process can reset it."""
    global _agent_context
    _agent_context = True
    os.environ[AGENT_CONTEXT_ENV] = "1"


def in_agent_context() -> bool:
    return _agent_context or os.environ.get(AGENT_CONTEXT_ENV, "") not in ("", "0")


def mint_human_approval_capability(name: str, *, session: str) -> HumanApprovalCapability:
    """Create an approval capability for the human ``name`` authenticated in ``session``.

    Only the human-facing service layer (HTTP API bound to the local user session, CLI) may
    call this. Raises :class:`PermissionError` in agent context.
    """
    from aeroforge.project.store import PermissionDeniedError

    if in_agent_context():
        raise PermissionDeniedError("approval capabilities cannot be minted in agent context")
    if not name or not session:
        raise ValueError("name and session are required")
    cap = object.__new__(HumanApprovalCapability)
    object.__setattr__(cap, "name", name)
    object.__setattr__(cap, "session", session)
    object.__setattr__(
        cap,
        "_id",
        hashlib.sha256(f"{name}\0{session}\0{secrets.token_hex(16)}".encode()).hexdigest(),
    )
    return cap
