"""Model-agnostic AI assistant over any OpenAI-compatible chat-completions endpoint.

Disabled by default, no default endpoint, no keys in files: configuration lives in
``<AEROFORGE_HOME>/config.json`` section ``"assistant"``; the API key is read from the
environment variable *named* by ``api_key_env``. The model sees exactly the agent tools the
MCP server exposes (same gateway, same permission tiers, no approval), and everything it
writes is labelled ``ai_hypothesis``. Numbers come only from tool results.
"""

from aeroforge.ai.client import Assistant
from aeroforge.ai.config import AIConfig, load_ai_config

__all__ = ["AIConfig", "Assistant", "load_ai_config"]
