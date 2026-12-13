"""``aeroforge-mcp``: Model Context Protocol server over stdio (official ``mcp`` SDK, MIT).

Tools come from :func:`aeroforge.service.tools.tool_catalog`, filtered by the agent's
permission tier; each has a typed JSON input schema. Every call runs through an
:class:`~aeroforge.service.tools.AgentGateway` acting as an ``ai_agent`` principal, so no
approval capability is reachable. Results are returned both as JSON text and as
``structured_content``.

Two modes:

* **standalone** (external MCP clients): the process opens the AeroForge home itself; the tier
  and every limit come from the user's policy, set in Settings (default tier ``propose``).
  ``--tier``, ``--allow-run`` and ``--import-root`` may only *tighten* that policy: a value that
  would loosen it is ignored, with a note on stderr (these flags live in the MCP client's own
  configuration, which an agent may be able to write);
* **bridge** (``--bridge FILE``, used by the built-in assistant for the agent CLIs it starts):
  the process holds no service; tool listing and calls are forwarded to the running service's
  loopback :class:`~aeroforge.ai.bridge.ToolBridge`, bound to one chat's gateway (its tier,
  limits and session accounting). ``FILE`` is a private 0600 JSON file ``{"url", "token"}``;
  the token never appears on a command line.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from typing import Any

import anyio
import mcp_types as types
from mcp.server.lowlevel import Server

from aeroforge.project import enter_agent_context
from aeroforge.service import AeroForgeService
from aeroforge.service.errors import ServiceError, from_store_error
from aeroforge.service.tools import (
    PREAMBLE,
    TIERS,
    AgentGateway,
    load_agent_permissions,
    tighten,
)

__all__ = ["INSTRUCTIONS", "build_server", "main"]

log = logging.getLogger("aeroforge.mcp")

INSTRUCTIONS = (
    "AeroForge is an air-vehicle engineering environment. Use the tools to read projects, "
    "models, analysis results and compliance, to preview the impact of changes and to "
    "propose changes as drafts for human review. You cannot approve revisions. " + PREAMBLE
)


def _result(payload: Any, *, error: bool = False) -> types.CallToolResult:
    structured = payload if isinstance(payload, dict) else {"result": payload}
    text = json.dumps(structured, indent=1, default=str)
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=text)],
        structured_content=structured,
        is_error=error,
    )


def build_server(gateway: AgentGateway) -> Server[Any]:
    """Lowlevel MCP server bound to ``gateway`` (its tier decides the listed tools)."""
    import aeroforge

    async def list_tools(ctx: Any, params: Any) -> types.ListToolsResult:
        return types.ListToolsResult(
            tools=[
                types.Tool(
                    name=t.name,
                    description=t.full_description(),
                    input_schema=t.input_schema(),
                    annotations=types.ToolAnnotations(
                        read_only_hint=t.read_only,
                        destructive_hint=False,
                        idempotent_hint=t.read_only,
                        open_world_hint=False,
                    ),
                )
                for t in gateway.tools()
            ]
        )

    async def call_tool(ctx: Any, params: types.CallToolRequestParams) -> types.CallToolResult:
        args = dict(params.arguments or {})
        try:
            out = await anyio.to_thread.run_sync(gateway.call, params.name, args)
        except ServiceError as e:
            return _result({"error": e.to_dict()}, error=True)
        except Exception as e:  # a tool bug must not end the session
            typed = from_store_error(e)  # the same codes as over HTTP (RW27, RW33)
            if typed is not None:
                return _result({"error": typed.to_dict()}, error=True)
            log.exception("tool %s failed", params.name)
            msg = f"{type(e).__name__}: {e}"
            return _result({"error": {"code": "internal", "message": msg}}, error=True)
        return _result(out)

    return Server(
        "aeroforge",
        version=getattr(aeroforge, "__version__", "0"),
        title="AeroForge",
        instructions=INSTRUCTIONS,
        on_list_tools=list_tools,
        on_call_tool=call_tool,
    )


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="aeroforge-mcp", description="AeroForge MCP server (stdio)")
    ap.add_argument("--home", help="AeroForge home (default: $AEROFORGE_HOME or <repo>/.aeroforge)")
    ap.add_argument("--tier", choices=sorted(TIERS, key=TIERS.__getitem__),
                    help="lower the permission level set in AeroForge Settings for this client "
                    "(never raises it)")
    ap.add_argument("--allow-run", action="append", default=None, metavar="PATTERN",
                    help="restrict the analyses this client may run to these patterns "
                    "(repeatable; only patterns also allowed in Settings are kept)")
    ap.add_argument("--import-root", action="append", default=None, metavar="DIR",
                    help="restrict the import folders of this client to these directories "
                    "(repeatable; only directories inside a folder approved in Settings are "
                    "kept)")
    ap.add_argument("--agent-name", default="mcp-agent", help="author name recorded on drafts")
    ap.add_argument("--bridge", metavar="FILE",
                    help="forward to a running AeroForge service (built-in assistant only)")
    args = ap.parse_args(argv)
    # This process hosts AI agents: from now on no human session or approval capability can
    # be minted here (or in child processes, via the inherited environment variable).
    enter_agent_context()
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr)  # stdout carries the protocol
    from aeroforge.textsafe import PrintableLogFilter

    for h in logging.getLogger().handlers:  # tool failures log project/agent text (RW21)
        h.addFilter(PrintableLogFilter())
    if args.bridge:
        from aeroforge.ai.bridge import BridgeGateway, read_bridge_file

        url, token = read_bridge_file(args.bridge)
        _serve(build_server(BridgeGateway(url, token)))  # type: ignore[arg-type]
        return
    svc = AeroForgeService(args.home)
    try:
        perms = load_agent_permissions(svc.home)
    except (ValueError, TypeError) as e:  # fail closed: the defaults could loosen the policy
        print(f"aeroforge-mcp: your AI agent settings could not be read ({e}). Open AeroForge "
              "Settings → Advanced → AI agent limits to repair them; no AI client can connect "
              "until then.", file=sys.stderr, flush=True)
        raise SystemExit(2) from None
    perms, notes = tighten(perms, tier=args.tier, allow_run=args.allow_run,
                           import_roots=args.import_root)
    for note in notes:
        print(f"aeroforge-mcp: {note}", file=sys.stderr, flush=True)
    _serve(build_server(AgentGateway(svc, svc.agent(args.agent_name), perms)))


def _serve(server: Server[Any]) -> None:
    async def run() -> None:
        from mcp.server.stdio import stdio_server

        async with stdio_server() as (read, write):
            await server.run(read, write, server.create_initialization_options())

    anyio.run(run)


if __name__ == "__main__":  # pragma: no cover
    main()
