"""The built-in AI assistant: locally installed agent CLIs driven over AeroForge's MCP tools.

Detection, automatic provider choice and agent turns are in :mod:`aeroforge.ai.assistant`;
per-provider drivers in :mod:`aeroforge.ai.providers`; settings in :mod:`aeroforge.ai.config`
(no secrets, no enable switch: the assistant is always present); agent-session limits and
undo in :mod:`aeroforge.ai.session`. See docs/design/ai-agents.md.
"""

import logging

from aeroforge.textsafe import PrintableLogFilter

# Every module here logs through "aeroforge.ai" (detection, bridge, turns). Its records can
# carry agent output, shell errors and config text, so they are escaped at the logger,
# whatever handler the host installs (RW21). Runs before any submodule is imported.
_log = logging.getLogger("aeroforge.ai")
if not any(isinstance(f, PrintableLogFilter) for f in _log.filters):
    _log.addFilter(PrintableLogFilter())

from aeroforge.ai.assistant import NOT_CONNECTED, Assistant  # noqa: E402
from aeroforge.ai.config import AssistantConfig, load_config, migrate, save_config  # noqa: E402
from aeroforge.ai.session import AgentSession, LimitReachedError  # noqa: E402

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
