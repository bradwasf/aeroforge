"""Codex CLI (``codex``) — ``codex exec --json`` with AeroForge's MCP server only.

Invocation (one process per turn, cwd = an empty temporary folder, prompt on stdin)::

    codex mcp list --json                              # the user's servers, to turn off
    codex exec --json
          --config 'mcp_servers={"<name>"={enabled=false},...}'   # user servers off
          --config features.connectors=false --config features.plugins=false
          --config features.apps=false                  # plugin/app MCP servers off
          --config mcp_servers.<name>.enabled=false ...  # again, after any launch args
          --config mcp_servers.aeroforge.command="<python>"
          --config mcp_servers.aeroforge.args=["-m","aeroforge.mcp.server","--bridge","<file>"]
          --ephemeral --skip-git-repo-check -s read-only
          [--model <model>] --config model_reasoning_effort="<effort>"
          --config features.codex_hooks=false --config features.hooks=false
          -

**Tool restriction is partial.** Codex has no switch that removes its built-in shell: the
``read-only`` sandbox stops writes and network, but a shell command can still *read* files.
AeroForge therefore starts Codex disabled (the user switches it on in the panel), and stops the
turn as soon as Codex reports a ``command_execution``, ``file_change`` or ``web_search`` item.
Sign-in status comes from ``codex login status`` (exit code only).

Portions derived from T3 Code (https://github.com/pingdotgg/t3code), Copyright (c) 2026 T3
Tools Inc., MIT License. Unofficial; not affiliated with or endorsed by T3 Tools Inc.
Ported from commit 90840d7f: ``apps/server/src/textGeneration/CodexTextGeneration.ts``
(MCP-server listing and the ``mcp_servers`` off-table/flags, plugin/app/hook switches,
``--ephemeral``, read-only sandbox) and ``apps/server/src/provider/codexLaunchArgs.ts``.
"""

from __future__ import annotations

import json
from typing import Any

from aeroforge.ai.probe import resolve_command, run_capture
from aeroforge.ai.providers.base import (
    DetectContext,
    Driver,
    ModelInfo,
    ProviderStatus,
    TurnAborted,
    TurnContext,
    TurnResult,
)
from aeroforge.ai.providers.catalog import catalog_models

__all__ = ["CodexDriver"]

NO_PLUGIN_ARGS = ["--config", "features.connectors=false", "--config", "features.plugins=false",
                  "--config", "features.apps=false"]
FORBIDDEN_ITEMS = {"command_execution", "file_change", "web_search"}


def servers_off_table(names: list[str]) -> str | None:
    """``mcp_servers={...}`` merges rather than replaces; disable named entries."""
    if not names:
        return None
    return "mcp_servers={" + ",".join(f"{json.dumps(n)}={{enabled=false}}" for n in names) + "}"


def servers_off_flags(names: list[str]) -> list[str]:
    """Codex splits -c keys at the first '=' and on dots: only plain names get a flag."""
    out: list[str] = []
    for n in names:
        if "." not in n and "=" not in n:
            out += ["--config", f"mcp_servers.{n}.enabled=false"]
    return out


class CodexDriver(Driver):
    id = "codex"
    name = "Codex"
    login_command = "codex login"
    tools_restricted = "partial"
    restriction_note = ("Codex cannot switch off its built-in shell; it runs in the read-only "
                        "sandbox (no writes, no network) and AeroForge stops the turn if Codex "
                        "starts a shell command, file change or web search. Off until you "
                        "switch it on.")

    def models(self) -> list[ModelInfo]:
        return catalog_models("codex")

    def detect(self, ctx: DetectContext) -> ProviderStatus:
        st = self.base_status()
        path = ctx.binary_path or resolve_command("codex", ctx.env, ctx.platform)
        if not path:
            st.message = "Codex (`codex`) was not found."
            return st
        st.found, st.path = True, path
        st.version = ctx.version_of("codex", path)

        def auth() -> str:
            code, _ = run_capture([path, "login", "status"], env=ctx.env, timeout=30)
            if code is None:
                return "unknown"
            return "signed_in" if code == 0 else "signed_out"

        st.auth = ctx.cached("codex-auth", path, 60.0, auth)  # type: ignore[assignment]
        if st.auth == "signed_out":
            st.message = "Codex is not signed in. Run `codex login` in a terminal."
        return st

    def list_enabled_servers(self, path: str, turn: TurnContext) -> list[str]:
        code, out = run_capture([path, *NO_PLUGIN_ARGS, "mcp", "list", "--json"],
                                env=turn.env, timeout=10, cwd=str(turn.work_dir))
        if code != 0:
            # No override turns every server off, so a run whose servers cannot be listed
            # could leave them able to act; refuse instead.
            raise TurnAborted("error", "Codex could not list its MCP servers to turn them off.")
        try:
            servers = json.loads(out)
            return [str(s["name"]) for s in servers if s.get("enabled")
                    and str(s["name"]) != "aeroforge"]
        except (ValueError, TypeError, KeyError):
            raise TurnAborted("error", "Codex printed an unexpected MCP server list.") from None

    def argv(self, path: str, turn: TurnContext, user_servers: list[str]) -> list[str]:
        off = servers_off_table(user_servers)
        return [
            path, "exec", "--json",
            *(["--config", off] if off else []),
            *NO_PLUGIN_ARGS,
            *servers_off_flags(user_servers),
            "--config", f"mcp_servers.aeroforge.command={json.dumps(turn.mcp_command)}",
            "--config", f"mcp_servers.aeroforge.args={json.dumps(turn.mcp_args)}",
            "--config", "mcp_servers.aeroforge.enabled=true",
            "--ephemeral", "--skip-git-repo-check", "-s", "read-only",
            *(["--model", turn.model] if turn.model else []),
            "--config", f'model_reasoning_effort="{turn.effort or "medium"}"',
            "--config", "features.codex_hooks=false", "--config", "features.hooks=false",
            "-",
        ]

    def run_turn(self, turn: TurnContext, status: ProviderStatus) -> TurnResult:
        assert status.path
        servers = self.list_enabled_servers(status.path, turn)
        proc = turn.spawn(self.argv(status.path, turn, servers))
        proc.write_stdin(f"{turn.system}\n\n{turn.prompt}".encode(), close=True)
        texts: list[str] = []
        error: str | None = None
        for raw in proc.lines():
            try:
                ev: dict[str, Any] = json.loads(raw)
            except ValueError:
                continue
            t = ev.get("type")
            item = ev.get("item") if isinstance(ev.get("item"), dict) else {}
            itype = item.get("type") or item.get("item_type")
            if t in ("item.started", "item.updated", "item.completed") and itype in FORBIDDEN_ITEMS:
                proc.kill_tree()
                raise TurnAborted("protocol", f"Codex started a built-in {itype}; the turn was "
                                  "stopped (only AeroForge tools are allowed).")
            if itype == "mcp_tool_call" and item.get("server") not in (None, "aeroforge"):
                proc.kill_tree()
                raise TurnAborted("protocol", f"Codex called another MCP server "
                                  f"({item.get('server')}); the turn was stopped.")
            if t == "item.started" and itype == "mcp_tool_call":
                turn.agent_tool_event(f"{item.get('server')}.{item.get('tool')}",
                                      phase="requested", detail=item.get("arguments"))
            elif t == "item.completed" and itype == "agent_message":
                texts.append(str(item.get("text") or ""))
                turn.text(str(item.get("text") or ""))
            elif t == "turn.failed":
                error = str((ev.get("error") or {}).get("message") or "turn failed")
            elif t == "error":
                error = str(ev.get("message") or "error")
        code = proc.wait(5)
        if proc.killed:
            raise TurnAborted("cancelled", "stopped")
        if error or code not in (0, None):
            raise TurnAborted("error", f"Codex failed: {error or proc.stderr_tail.strip()[-500:]}"
                              or f"exit code {code}")
        return TurnResult(text="\n\n".join(x for x in texts if x), model=turn.model)
