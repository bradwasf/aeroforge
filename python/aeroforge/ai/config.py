"""Assistant configuration (``config.json`` section ``"assistant"``)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from aeroforge.service.tools import AgentPermissions

__all__ = ["AIConfig", "load_ai_config"]

_ENV = re.compile(r"^[A-Z_][A-Z0-9_]{0,127}$")
_FORBIDDEN = ("api_key", "apikey", "key", "token", "secret", "password")


class AIConfig(BaseModel):
    """Example (local server, no key)::

        {"assistant": {"enabled": true, "base_url": "http://127.0.0.1:8080/v1",
                       "model": "my-local-model"}}

    Cloud endpoint: add ``"api_key_env": "OPENAI_API_KEY"`` (the *name* of a variable).
    """

    model_config = ConfigDict(extra="forbid")
    enabled: bool = False
    base_url: str | None = Field(default=None, description="OpenAI-compatible base URL, e.g. .../v1")
    model: str | None = None
    api_key_env: str | None = Field(default=None, description="Name of the env var holding the key")
    timeout_s: float = Field(default=120.0, gt=0, le=3600)
    max_tool_rounds: int = Field(default=8, ge=1, le=50)
    temperature: float | None = Field(default=None, ge=0, le=2)
    permissions: AgentPermissions = Field(default_factory=AgentPermissions)
    """The assistant's agent tier (default: read + propose)."""

    @model_validator(mode="before")
    @classmethod
    def _no_secrets(cls, data: Any) -> Any:
        if isinstance(data, dict):
            bad = sorted(k for k in data if k.lower() in _FORBIDDEN)
            if bad:
                raise ValueError(
                    f"secrets must not be stored in config ({bad}); put the key in an "
                    "environment variable and name it in api_key_env"
                )
        return data

    @model_validator(mode="after")
    def _check(self) -> AIConfig:
        if self.api_key_env is not None and not _ENV.match(self.api_key_env):
            raise ValueError("api_key_env must be an environment variable name (A-Z, 0-9, _)")
        if self.base_url is not None and not re.match(r"^https?://", self.base_url):
            raise ValueError("base_url must be an http(s) URL")
        if self.enabled and (not self.base_url or not self.model):
            raise ValueError("an enabled assistant needs base_url and model")
        return self


def load_ai_config(home: Path | str) -> AIConfig:
    f = Path(home) / "config.json"
    if not f.is_file():
        return AIConfig()
    return AIConfig.model_validate(json.loads(f.read_text(encoding="utf-8")).get("assistant", {}))
