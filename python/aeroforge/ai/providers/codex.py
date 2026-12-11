"""Codex CLI (``codex``) — ``codex exec --json`` with every built-in tool switched off and
AeroForge's MCP server as its only tool source.

Invocation (one process per turn, cwd = an empty temporary folder, prompt on stdin)::

    codex exec --json --ignore-user-config --ignore-rules
          --ephemeral --skip-git-repo-check --sandbox read-only
          -c features.shell_tool=false -c features.view_image=false
          -c features.multi_agent=false -c features.multi_agent_v2=false
          -c agents.enabled=false -c features.image_generation=false
          -c web_search="disabled"
          -c features.apps=false -c features.plugins=false -c features.hooks=false
          -c project_doc_max_bytes=0
          -c mcp_servers.aeroforge.command="<python>"
          -c mcp_servers.aeroforge.args=["-m","aeroforge.mcp.server","--bridge","<file>"]
          [--model <model>] -c model_reasoning_effort="<effort>"
          -

Every flag and key was checked against openai/codex ``rust-v0.177.0`` (commit bc9a4ef2):

* ``codex-rs/exec/src/cli.rs``: ``--skip-git-repo-check`` (63), ``--ephemeral`` (72),
  ``--ignore-user-config`` (76, "Do not load ``$CODEX_HOME/config.toml``; auth still uses
  ``CODEX_HOME``" — so none of the user's MCP servers, hooks or plugins load),
  ``--ignore-rules`` (80, "Do not load user or project execpolicy ``.rules`` files"),
  ``--json`` (97); ``utils/cli/src/shared_options.rs:44`` ``--sandbox``;
  ``utils/cli/src/config_override.rs:27`` ``-c/--config``.
* ``codex-rs/features/src/lib.rs``: ``shell_tool`` (1319), ``view_image`` (1325), ``hooks``
  (1713), ``multi_agent`` (1853), ``multi_agent_v2`` (1859), ``apps`` (1937), ``plugins``
  (2117), ``image_generation`` (2261). ``core/src/tools/spec_plan.rs`` registers the shell
  tools (``exec_command``, ``write_stdin``) only with ``Feature::ShellTool`` (1444-1479) and
  ``view_image`` only with its feature (1712).
* ``protocol/src/config_types.rs:389`` ``WebSearchMode::Disabled``; ``config_toml.rs``
  ``web_search`` (496), ``agents.enabled`` (806-809), ``project_doc_max_bytes`` (348).

**Fail closed.** Codex ignores unknown ``-c features.*`` keys with a warning
(``features/src/lib.rs:912``), so a Codex too old to know a key would silently keep that tool.
Every key and flag above first exists together in **0.147.0** (bisected by tag: ``view_image``
appears in 0.147; ``--ignore-user-config``/``--ignore-rules`` between 0.120 and 0.128). Older
versions are refused, and so is any Codex whose ``codex exec --help`` does not list every
required flag.

**Allow-list.** ``apply_patch`` is not behind a feature (``spec_plan.rs:1698``); the read-only
sandbox refuses its writes. Beyond that, the turn is stopped as soon as Codex reports any item
that is not an agent message, reasoning, to-do list, error or an ``mcp_tool_call`` whose
``server`` is exactly ``aeroforge`` (``exec/src/exec_events.rs:108-134``, 291-299).
Sign-in status comes from ``codex login status`` (exit code only).

Portions derived from T3 Code (https://github.com/pingdotgg/t3code), Copyright (c) 2026 T3
Tools Inc., MIT License. Unofficial; not affiliated with or endorsed by T3 Tools Inc.
Ported from commit 90840d7f: ``apps/server/src/textGeneration/CodexTextGeneration.ts``
(plugin/app/hook switches, ``--ephemeral``, read-only sandbox, prompt on stdin) and
``apps/server/src/provider/codexLaunchArgs.ts``.
"""

from __future__ import annotations

import json
from typing import Any

from aeroforge.ai.probe import resolve_command, run_capture
from aeroforge.ai.providers.acp import help_flags
from aeroforge.ai.providers.base import (
    DetectContext,
    Driver,
    ModelInfo,
    ProviderStatus,
    TurnAborted,
    TurnContext,
    TurnResult,
    version_at_least,
)
from aeroforge.ai.providers.catalog import catalog_models

__all__ = ["CODEX_MIN_VERSION", "HARDENING", "REQUIRED_FLAGS", "CodexDriver", "item_violation"]

CODEX_MIN_VERSION = "0.147.0"
REQUIRED_FLAGS = ("--json", "--ignore-user-config", "--ignore-rules", "--ephemeral",
                  "--skip-git-repo-check", "--sandbox", "--config")
#: ``-c`` overrides that switch Codex's own tools off (see the module docstring for sources).
HARDENING = (
    "features.shell_tool=false",
    "features.view_image=false",
    "features.multi_agent=false",
    "features.multi_agent_v2=false",
    "agents.enabled=false",
    "features.image_generation=false",
    'web_search="disabled"',
    "features.apps=false",
    "features.plugins=false",
    "features.hooks=false",
    "project_doc_max_bytes=0",
)
#: Item types that are not tool use.
ALLOWED_ITEMS = {"agent_message", "reasoning", "todo_list", "error"}
SERVER = "aeroforge"


def item_violation(item: dict[str, Any]) -> str | None:
    """Why a ``codex exec --json`` item is not allowed (``None`` if it is)."""
    itype = item.get("type") or item.get("item_type")
    if itype in ALLOWED_ITEMS:
        return None
    if itype == "mcp_tool_call":
        server = item.get("server")
        if server == SERVER:
            return None
        return f"Codex called another MCP server ({server!r})"
    return f"Codex started a built-in {itype or 'tool'}"


class CodexDriver(Driver):
    id = "codex"
    name = "Codex"
    login_command = "codex login"
    tools_restricted = "full"
    restriction_note = ("Shell, image, web search, sub-agent and image-generation tools "
                        "switched off; your Codex config, rules, plugins, apps and hooks not "
                        "loaded; read-only sandbox; only AeroForge's MCP server. Any other "
                        "tool stops the turn.")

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
        if not version_at_least(st.version, CODEX_MIN_VERSION):
            st.turns_supported = False
            st.unsupported_reason = (
                f"Codex {st.version or '(unknown version)'} is older than {CODEX_MIN_VERSION}, "
                "which AeroForge needs to switch its built-in tools off; update it.")
        else:
            st.help_flags = ctx.version_of("codex-exec-help", path, args=["exec", "--help"],
                                           parse=help_flags, timeout=20)
            have = set((st.help_flags or "").split())
            missing = [f for f in REQUIRED_FLAGS if f not in have]
            if st.help_flags is None or missing:
                st.turns_supported = False
                st.unsupported_reason = (
                    "This Codex does not list " + (", ".join(f"`{f}`" for f in missing)
                                                   if st.help_flags is not None and missing
                                                   else "readable `codex exec --help` output")
                    + ", which AeroForge needs to restrict it; update it.")

        def auth() -> str:
            code, _ = run_capture([path, "login", "status"], env=ctx.env, timeout=30)
            if code is None:
                return "unknown"
            return "signed_in" if code == 0 else "signed_out"

        st.auth = ctx.cached("codex-auth", path, 60.0, auth)  # type: ignore[assignment]
        if st.auth == "signed_out":
            st.message = "Codex is not signed in. Run `codex login` in a terminal."
        return st

    def argv(self, path: str, turn: TurnContext) -> list[str]:
        cfg: list[str] = []
        for kv in (*HARDENING,
                   f"mcp_servers.{SERVER}.command={json.dumps(turn.mcp_command)}",
                   f"mcp_servers.{SERVER}.args={json.dumps(turn.mcp_args)}",
                   f'model_reasoning_effort="{turn.effort or "medium"}"'):
            cfg += ["--config", kv]
        return [
            path, "exec", "--json", "--ignore-user-config", "--ignore-rules",
            "--ephemeral", "--skip-git-repo-check", "--sandbox", "read-only",
            *cfg,
            *(["--model", turn.model] if turn.model else []),
            "-",
        ]

    def run_turn(self, turn: TurnContext, status: ProviderStatus) -> TurnResult:
        assert status.path
        proc = turn.spawn(self.argv(status.path, turn))
        proc.write_stdin(f"{turn.system}\n\n{turn.prompt}".encode(), close=True)
        texts: list[str] = []
        error: str | None = None
        for raw in proc.lines():
            try:
                ev: dict[str, Any] = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(ev, dict):
                continue
            t = ev.get("type")
            item = ev.get("item") if isinstance(ev.get("item"), dict) else None
            if t in ("item.started", "item.updated", "item.completed") or item is not None:
                why = item_violation(item or {})
                if why:
                    proc.kill_tree()
                    raise TurnAborted("protocol", f"{why}; the turn was stopped (only "
                                      "AeroForge tools are allowed).")
                assert item is not None
                itype = item.get("type") or item.get("item_type")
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
