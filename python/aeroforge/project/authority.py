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

Approvals are bound to the project log (DECISIONS D-019): an approval is valid only if a
matching ``revision_approved`` entry exists in the hash-chained ``log.jsonl``, which only
:meth:`~aeroforge.project.Project.approve` writes. A hand-written ``approvals/<rev>.json``
is rejected.

Threat model (D-019). In scope: any actor using AeroForge's APIs, MCP tools or project files
through normal operations (writing, copying or editing project files included). Out of scope:
an adversary executing arbitrary code under the same OS account as the human-facing
process. Such code can always mint a capability, forge objects, recompute the unkeyed log
hash chain, or rewrite any file. Real separation comes from the OS: run the AI agent's own
tools (shell, file editing, code execution) under a separate OS user that has no write access
to the project's ``approvals/``, ``log.jsonl`` and ``log.head``; agents change projects only
through the AeroForge MCP server, which runs as the project owner in agent context (see
``docs/modules/graph.md``, "Deployment").

Agent context is *latched*: once entered (or once the environment variable has been seen)
it stays on for the life of the process, survives ``importlib.reload`` and cannot be turned
off through any AeroForge API, so there is no "disable" call to audit. In-process code can
still reset the private state deliberately (``object.__setattr__`` on ``_STATE``), and that
cannot be prevented or reliably recorded from inside the same process. Refused approval
attempts are written to the project log as ``approval_refused`` events.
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


class _AgentContextState:
    """Process-wide agent-context latch: can be set, never cleared through attributes."""

    __slots__ = ("entered",)

    def __setattr__(self, key: str, value: Any) -> None:
        if key != "entered" or value is not True:
            raise AttributeError("agent context cannot be left once entered")
        object.__setattr__(self, key, True)


def _new_state() -> _AgentContextState:
    st = object.__new__(_AgentContextState)
    object.__setattr__(st, "entered", False)
    return st


# reload-safe: ``importlib.reload`` re-executes this module in the same namespace, so an
# existing latch is kept instead of being replaced by a fresh one
_STATE: _AgentContextState = globals().get("_STATE") or _new_state()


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

    The state is latched: no API leaves agent context, and clearing the environment variable
    afterwards has no effect in this process. It is still a flag, not a sandbox (see the
    module docstring)."""
    _STATE.entered = True
    os.environ[AGENT_CONTEXT_ENV] = "1"


def in_agent_context() -> bool:
    """True if this process has entered agent context or inherited the environment marker
    (seeing the marker latches the state)."""
    if os.environ.get(AGENT_CONTEXT_ENV, "") not in ("", "0"):
        _STATE.entered = True
    return bool(_STATE.entered)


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
