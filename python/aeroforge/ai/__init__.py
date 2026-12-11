"""The built-in AI assistant: locally installed agent CLIs driven over AeroForge's MCP tools.

Detection, automatic provider choice and agent turns are in :mod:`aeroforge.ai.assistant`;
per-provider drivers in :mod:`aeroforge.ai.providers`; settings in :mod:`aeroforge.ai.config`
(no secrets, no enable switch: the assistant is always present); agent-session limits and
undo in :mod:`aeroforge.ai.session`. See docs/design/ai-agents.md.
"""

from aeroforge.ai.assistant import NOT_CONNECTED, Assistant
from aeroforge.ai.config import AssistantConfig, load_config, migrate, save_config
from aeroforge.ai.session import AgentSession, LimitReachedError

__all__ = [
    "NOT_CONNECTED",
    "AgentSession",
    "Assistant",
    "AssistantConfig",
    "LimitReachedError",
    "load_config",
    "migrate",
    "save_config",
]
