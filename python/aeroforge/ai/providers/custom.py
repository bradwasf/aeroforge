"""Custom endpoint: any OpenAI-compatible ``/chat/completions`` server (llama.cpp, Ollama, vLLM).

AeroForge runs the tool loop itself, so tool calls go straight to the in-process
:class:`~aeroforge.service.tools.AgentGateway` (same tiers and session limits as the CLI
agents; there are no built-in tools to restrict). The key, if any, is read from the
environment variable *named* in the settings; it is sent only to the configured URL, in a
header. Detection never contacts the endpoint (probing is local-only).
"""

from __future__ import annotations

import json
import os
from typing import Any

from aeroforge.ai.config import CustomEndpoint
from aeroforge.ai.providers.base import (
    DetectContext,
    Driver,
    ModelInfo,
    ProviderStatus,
    TurnAborted,
    TurnContext,
    TurnResult,
)
from aeroforge.service.errors import ServiceError

__all__ = ["CustomDriver"]


class CustomDriver(Driver):
    id = "custom"
    name = "Custom endpoint (OpenAI-compatible)"
    kind = "endpoint"
    restriction_note = "AeroForge runs the tool loop itself; the model sees only AeroForge tools."

    def __init__(self) -> None:
        self.endpoint: CustomEndpoint | None = None
        self.transport: Any = None  # httpx transport, tests only

    def models(self) -> list[ModelInfo]:
        if self.endpoint is None:
            return []
        return [ModelInfo(id=self.endpoint.model, name=self.endpoint.model, default=True)]

    def detect(self, ctx: DetectContext) -> ProviderStatus:
        st = self.base_status()
        ep = self.endpoint
        if ep is None:
            st.message = "No custom endpoint is set."
            st.auth = "not_required"
            return st
        st.found, st.path = True, ep.base_url
        st.model = ep.model
        if ep.api_key_env:
            st.auth = "signed_in" if os.environ.get(ep.api_key_env) else "signed_out"
            st.login_command = f"export {ep.api_key_env}=…"
        else:
            st.auth = "not_required"
        return st

    def run_turn(self, turn: TurnContext, status: ProviderStatus) -> TurnResult:
        ep = self.endpoint
        if ep is None:
            raise TurnAborted("error", "No custom endpoint is set.")
        try:
            import httpx
        except ImportError:
            raise TurnAborted("error", "The custom endpoint needs httpx (extra 'ai').") from None
        gw = turn.gateway
        headers = {"Content-Type": "application/json"}
        if ep.api_key_env:
            key = os.environ.get(ep.api_key_env)
            if not key:
                raise TurnAborted("auth", f"Environment variable {ep.api_key_env} is not set.")
            headers["Authorization"] = f"Bearer {key}"
        tools = [{"type": "function", "function": {
            "name": t.name, "description": t.full_description(), "parameters": t.input_schema()}}
            for t in gw.tools()]
        convo: list[dict[str, Any]] = [{"role": "system", "content": turn.system},
                                       *turn.history, {"role": "user", "content": turn.prompt}]
        url = ep.base_url.rstrip("/") + "/chat/completions"
        with httpx.Client(timeout=ep.timeout_s, transport=self.transport) as http:
            while True:
                if turn.cancelled.is_set():
                    raise TurnAborted("cancelled", "stopped")
                if turn.remaining() <= 0:
                    raise TurnAborted("timeout", "the chat reached its time limit")
                body: dict[str, Any] = {"model": turn.model or ep.model, "messages": convo,
                                        "tools": tools}
                if ep.temperature is not None:
                    body["temperature"] = ep.temperature
                try:
                    r = http.post(url, json=body, headers=headers,
                                  timeout=min(ep.timeout_s, max(1.0, turn.remaining())))
                    r.raise_for_status()
                    msg = r.json()["choices"][0]["message"]
                except (httpx.HTTPError, KeyError, IndexError, ValueError, TypeError) as e:
                    raise TurnAborted("error", f"endpoint error: {type(e).__name__}") from None
                content = msg.get("content") or ""
                calls = msg.get("tool_calls") or []
                if content:
                    turn.text(content if not calls else content + "\n")
                if not calls:
                    return TurnResult(text=content.strip(), model=turn.model or ep.model)
                convo.append({"role": "assistant", "content": msg.get("content"),
                              "tool_calls": calls})
                for tc in calls:
                    fn = tc.get("function") or {}
                    name = str(fn.get("name") or "")
                    try:
                        args = json.loads(fn.get("arguments") or "{}")
                        result: Any = gw.call(name, args)
                    except ServiceError as e:
                        if e.code == "limit_reached":
                            raise TurnAborted("limit", e.message) from None
                        result = {"error": e.to_dict()}
                    except ValueError as e:
                        result = {"error": {"code": "invalid_json", "message": str(e)}}
                    convo.append({"role": "tool", "tool_call_id": tc.get("id", ""),
                                  "content": json.dumps(result, default=str)})
