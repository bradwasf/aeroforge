"""Tool-calling loop against an OpenAI-compatible ``/chat/completions`` endpoint."""

from __future__ import annotations

import json
import os
from typing import TYPE_CHECKING, Any

from aeroforge.ai.config import AIConfig
from aeroforge.service.errors import ServiceError, UnavailableError
from aeroforge.service.tools import PREAMBLE, AgentGateway

if TYPE_CHECKING:
    from aeroforge.service.service import AeroForgeService

__all__ = ["SYSTEM_PROMPT", "Assistant"]

SYSTEM_PROMPT = (
    "You are the AeroForge engineering assistant. You can read projects and analysis "
    "results and propose model changes through tools; proposals become drafts that a human "
    "must approve, and you cannot approve anything. " + PREAMBLE + " Your own text is shown "
    "to the user labelled 'ai_hypothesis'."
)


class Assistant:
    """``chat(messages)`` → reply labelled ``ai_hypothesis`` plus the tool calls made.

    ``transport`` (an ``httpx`` transport) is for tests only.
    """

    def __init__(
        self,
        service: AeroForgeService,
        config: AIConfig,
        *,
        name: str = "assistant",
        transport: Any = None,
    ) -> None:
        self.config = config
        self.gateway = AgentGateway(service, service.agent(name), config.permissions)
        self._transport = transport

    def status(self) -> dict[str, Any]:
        c = self.config
        return {
            "enabled": c.enabled,
            "base_url": c.base_url,
            "model": c.model,
            "api_key_env": c.api_key_env,
            "api_key_present": bool(c.api_key_env and os.environ.get(c.api_key_env)),
            "tier": c.permissions.tier,
        }

    def _tools(self) -> list[dict[str, Any]]:
        return [
            {
                "type": "function",
                "function": {
                    "name": t.name,
                    "description": t.full_description(),
                    "parameters": t.input_schema(),
                },
            }
            for t in self.gateway.tools()
        ]

    def chat(self, messages: list[dict[str, str]], *, project: str | None = None) -> dict[str, Any]:
        c = self.config
        if not c.enabled:
            raise UnavailableError(
                "the AI assistant is disabled; enable it in <AEROFORGE_HOME>/config.json "
                "section 'assistant' (see docs/mcp.md)"
            )
        try:
            import httpx
        except ImportError:
            raise UnavailableError("the assistant needs httpx (extra 'ai')") from None
        headers = {"Content-Type": "application/json"}
        if c.api_key_env:
            key = os.environ.get(c.api_key_env)
            if not key:
                raise UnavailableError(f"environment variable {c.api_key_env} is not set")
            headers["Authorization"] = f"Bearer {key}"
        system = SYSTEM_PROMPT + (f" The user is working in project {project!r}." if project else "")
        convo: list[dict[str, Any]] = [{"role": "system", "content": system}]
        convo += [{"role": m["role"], "content": m["content"]} for m in messages]
        calls: list[dict[str, Any]] = []
        assert c.base_url is not None
        url = c.base_url.rstrip("/") + "/chat/completions"
        with httpx.Client(timeout=c.timeout_s, transport=self._transport) as http:
            for _ in range(c.max_tool_rounds + 1):
                body: dict[str, Any] = {"model": c.model, "messages": convo, "tools": self._tools()}
                if c.temperature is not None:
                    body["temperature"] = c.temperature
                try:
                    r = http.post(url, json=body, headers=headers)
                    r.raise_for_status()
                    msg = r.json()["choices"][0]["message"]
                except (httpx.HTTPError, KeyError, IndexError, ValueError) as e:
                    raise UnavailableError(f"model endpoint error: {type(e).__name__}: {e}") from None
                tool_calls = msg.get("tool_calls") or []
                if not tool_calls:
                    return {
                        "text": msg.get("content") or "",
                        "provenance": "ai_hypothesis",
                        "tool_calls": calls,
                        "model": c.model,
                    }
                convo.append(
                    {"role": "assistant", "content": msg.get("content"), "tool_calls": tool_calls}
                )
                for tc in tool_calls:
                    fn = tc.get("function", {})
                    name = fn.get("name", "")
                    args: Any = {}
                    result: Any
                    try:
                        args = json.loads(fn.get("arguments") or "{}")
                        result, ok = self.gateway.call(name, args), True
                    except ServiceError as e:
                        result, ok = {"error": e.to_dict()}, False
                    except ValueError as e:  # malformed JSON arguments from the model
                        result, ok = {"error": {"code": "invalid_json", "message": str(e)}}, False
                    calls.append({"name": name, "arguments": args, "ok": ok, "result": result})
                    convo.append(
                        {
                            "role": "tool",
                            "tool_call_id": tc.get("id", ""),
                            "content": json.dumps(result, default=str),
                        }
                    )
        raise UnavailableError(f"model did not finish within {c.max_tool_rounds} tool rounds")
