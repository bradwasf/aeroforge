"""Provider drivers and the automatic choice order.

``PREFERENCE_ORDER`` is how the assistant picks a provider when the user has not chosen one
(automatic provider selection): the first *usable* provider in this order — found, enabled, turns
supported, and signed in (or sign-in not checkable) — wins::

    claude → codex → opencode → antigravity → gemini → custom

Cursor is detected but never chosen (unsupported). Providers whose CLI cannot switch off its
own built-in tools (Codex, Antigravity, Gemini CLI) are off until the user switches them on in
the panel, so by default the choice is among Claude Code, OpenCode and a custom endpoint.
"""

from aeroforge.ai.providers.acp import AntigravityDriver, GeminiDriver
from aeroforge.ai.providers.base import (
    DetectContext,
    Driver,
    ModelInfo,
    ProviderStatus,
    TurnAborted,
    TurnContext,
    TurnResult,
)
from aeroforge.ai.providers.claude import ClaudeDriver
from aeroforge.ai.providers.codex import CodexDriver
from aeroforge.ai.providers.cursor import CursorDriver
from aeroforge.ai.providers.custom import CustomDriver
from aeroforge.ai.providers.opencode import OpenCodeDriver

__all__ = [
    "PREFERENCE_ORDER",
    "DetectContext",
    "Driver",
    "ModelInfo",
    "ProviderStatus",
    "TurnAborted",
    "TurnContext",
    "TurnResult",
    "default_drivers",
]

PREFERENCE_ORDER = ("claude", "codex", "opencode", "antigravity", "gemini", "custom")


def default_drivers() -> dict[str, Driver]:
    """Fresh driver instances, in display order."""
    ds: list[Driver] = [ClaudeDriver(), CodexDriver(), OpenCodeDriver(), AntigravityDriver(),
                        GeminiDriver(), CursorDriver(), CustomDriver()]
    return {d.id: d for d in ds}
