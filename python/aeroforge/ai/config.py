"""Assistant settings (``<AEROFORGE_HOME>/config.json`` section ``"assistant"``).

The assistant is always present; nothing has to be configured to use it.
Everything here is an optional *preference*, normally written by the web panel::

    {"assistant": {
        "provider": "claude",            # chosen provider; null/absent = automatic
        "tier": "agent",                 # default mode of new chats: "agent" or "propose"
        "providers": {
            "claude":   {"model": "claude-opus-5-5", "effort": "high"},
            "codex":    {"enabled": true, "binary_path": "/opt/codex/bin/codex"},
            "opencode": {"enabled": false},
            "antigravity": {"consent": "3f9a0c1e5b7d2a46"}   # consent route only
        },
        "custom": {"base_url": "http://127.0.0.1:8080/v1", "model": "local-model",
                   "api_key_env": "MY_KEY_VAR"},
        "limits": {"max_tool_calls": 200, "max_wall_s": 3600, "max_runs": 50}
    }}

No secret is ever stored here: keys named like ``api_key``/``token``/``secret``/``password``
are refused anywhere in the section; the custom endpoint names the *environment variable*
holding its key. Agent CLIs use their own logins.

Old configurations (the single OpenAI-compatible endpoint: ``enabled``, ``base_url``,
``model``, ``api_key_env``, ``timeout_s``, ``max_tool_rounds``, ``temperature``,
``permissions``) are migrated by :func:`migrate`: ``enabled`` is dropped, the endpoint becomes
the ``custom`` provider (selected if it was enabled) and an explicit ``permissions.tier``
becomes ``tier`` (``agent`` stays ``agent``; any older tier becomes ``propose``).
"""

from __future__ import annotations

import json
import os
import re
import threading
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from aeroforge.service.errors import InvalidRequestError

__all__ = [
    "PROVIDER_IDS",
    "AssistantConfig",
    "CustomEndpoint",
    "Limits",
    "ProviderSettings",
    "load_config",
    "migrate",
    "save_config",
]

#: Every provider the assistant knows (see aeroforge.ai.providers for each driver).
PROVIDER_IDS = ("claude", "codex", "opencode", "antigravity", "gemini", "cursor", "custom")
_ENV = re.compile(r"^[A-Z_][A-Z0-9_]{0,127}$")
_FORBIDDEN = re.compile(r"^(api[_-]?key|apikey|key|token|access[_-]?token|secret|password|"
                        r"passwd|credentials?|auth[_-]?token|bearer)$", re.I)
_LEGACY_KEYS = {"enabled", "base_url", "model", "api_key_env", "timeout_s", "max_tool_rounds",
                "temperature", "permissions"}


def _no_secrets(data: Any, where: str = "assistant") -> None:
    if isinstance(data, dict):
        for k, v in data.items():
            if isinstance(k, str) and _FORBIDDEN.match(k):
                raise ValueError(
                    f"secrets must not be stored in config ({where}.{k}); agent CLIs use their "
                    "own logins, and a custom endpoint names an environment variable in "
                    "api_key_env")
            _no_secrets(v, f"{where}.{k}")
    elif isinstance(data, list):
        for i, v in enumerate(data):
            _no_secrets(v, f"{where}[{i}]")


class ProviderSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool | None = None
    """``None``: the provider's default (on, unless its CLI cannot turn its own built-in tools
    off — then it must be switched on explicitly)."""
    binary_path: str | None = Field(default=None, max_length=4096)
    """Use this executable instead of searching PATH (absolute path)."""
    model: str | None = Field(default=None, max_length=200)
    effort: str | None = Field(default=None, max_length=40)
    consent: str | None = Field(default=None, pattern=r"^[0-9a-f]{16}$")
    """Install id of the binary the user consented to (for partial-restriction providers);
    written only by the consent route, never by the settings route."""

    @field_validator("binary_path")
    @classmethod
    def _abs(cls, v: str | None) -> str | None:
        if v is None or v == "":
            return None
        v = os.path.expanduser(v)
        if not os.path.isabs(v) or "\0" in v:
            raise ValueError("binary_path must be an absolute path")
        return v


class CustomEndpoint(BaseModel):
    """An OpenAI-compatible ``/chat/completions`` endpoint (llama.cpp, Ollama, vLLM, …)."""

    model_config = ConfigDict(extra="forbid")
    base_url: str = Field(description="OpenAI-compatible base URL, e.g. http://127.0.0.1:8080/v1")
    model: str = Field(min_length=1)
    api_key_env: str | None = Field(default=None, description="Name of the env var holding the key")
    timeout_s: float = Field(default=120.0, gt=0, le=3600)
    temperature: float | None = Field(default=None, ge=0, le=2)

    @model_validator(mode="after")
    def _check(self) -> CustomEndpoint:
        if not re.match(r"^https?://", self.base_url):
            raise ValueError("base_url must be an http(s) URL")
        if self.api_key_env is not None and not _ENV.match(self.api_key_env):
            raise ValueError("api_key_env must be an environment variable name (A-Z, 0-9, _)")
        return self


class Limits(BaseModel):
    """Per-chat bounds of an autonomous agent session. The agent cannot change them."""

    model_config = ConfigDict(extra="forbid")
    max_tool_calls: int = Field(default=200, ge=1, le=10_000)
    max_wall_s: float = Field(default=3600.0, gt=0, le=86_400)
    max_runs: int = Field(default=50, ge=0, le=10_000)
    max_wait_s: float = Field(default=600.0, gt=0, le=3600)
    """Longest a single run_analyses call may block."""


class AssistantConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: str | None = None
    """Selected provider id; ``None`` picks automatically (see ``PREFERENCE_ORDER``)."""
    tier: Literal["agent", "propose"] = "agent"
    """Default mode of new chats; each chat can switch (agent = autonomous; its revisions stay unapproved until a human approves them)."""
    providers: dict[str, ProviderSettings] = Field(default_factory=dict)
    custom: CustomEndpoint | None = None
    limits: Limits = Field(default_factory=Limits)

    @model_validator(mode="before")
    @classmethod
    def _pre(cls, data: Any) -> Any:
        _no_secrets(data)
        return data

    @model_validator(mode="after")
    def _ids(self) -> AssistantConfig:
        bad = sorted(set(self.providers) - set(PROVIDER_IDS))
        if bad:
            raise ValueError(f"unknown provider id(s) {bad}; known: {list(PROVIDER_IDS)}")
        if self.provider is not None and self.provider not in PROVIDER_IDS:
            raise ValueError(f"unknown provider {self.provider!r}")
        return self

    def settings_for(self, provider_id: str) -> ProviderSettings:
        return self.providers.get(provider_id) or ProviderSettings()


def migrate(section: dict[str, Any]) -> dict[str, Any]:
    """Turn an old single-endpoint ``assistant`` section into the current shape (pure)."""
    if not isinstance(section, dict):
        raise InvalidRequestError("config.json 'assistant' must be an object")
    if not (set(section) & _LEGACY_KEYS):
        return dict(section)
    _no_secrets(section)
    out = {k: v for k, v in section.items() if k not in _LEGACY_KEYS}
    enabled = bool(section.get("enabled"))
    if section.get("base_url"):
        custom = {"base_url": section["base_url"],
                  "model": section.get("model") or "default"}
        for k in ("api_key_env", "timeout_s", "temperature"):
            if section.get(k) is not None:
                custom[k] = section[k]
        out.setdefault("custom", custom)
        if enabled:
            out.setdefault("provider", "custom")
    perms = section.get("permissions")
    tier = perms.get("tier") if isinstance(perms, dict) else None
    if tier == "agent":
        out.setdefault("tier", "agent")
    elif tier in ("read", "propose", "report", "execute"):
        # an explicit pre-agent tier was a deliberate restriction: keep chats non-autonomous
        out.setdefault("tier", "propose")
    return out


_lock = threading.Lock()


def _read_doc(home: Path) -> dict[str, Any]:
    f = Path(home) / "config.json"
    if not f.is_file():
        return {}
    try:
        doc = json.loads(f.read_text(encoding="utf-8"))
    except ValueError as e:
        raise InvalidRequestError(f"config.json is not valid JSON: {e}") from None
    if not isinstance(doc, dict):
        raise InvalidRequestError("config.json must be a JSON object")
    return doc


def load_config(home: Path | str) -> AssistantConfig:
    """The assistant section of ``<home>/config.json`` (migrated; defaults if absent)."""
    section = _read_doc(Path(home)).get("assistant", {}) or {}
    try:
        return AssistantConfig.model_validate(migrate(section))
    except ValidationError as e:
        raise InvalidRequestError("invalid 'assistant' section in config.json",
                                  details=json.loads(e.json(include_url=False))) from None


def save_config(home: Path | str, config: AssistantConfig) -> None:
    """Write the assistant section (other sections of config.json are kept)."""
    home = Path(home)
    with _lock:
        doc = _read_doc(home)
        doc["assistant"] = config.model_dump(mode="json", exclude_defaults=True)
        home.mkdir(parents=True, exist_ok=True)
        f = home / "config.json"
        tmp = f.with_name(f".config.json.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(doc, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        os.replace(tmp, f)
