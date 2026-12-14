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
import contextlib
import io
import json
import logging
import os
import sys
from collections.abc import AsyncIterator, Iterator
from typing import Any, BinaryIO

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
            typed = from_store_error(e)  # the same codes as over HTTP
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

    for h in logging.getLogger().handlers:  # tool failures log project/agent text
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


# Lines the session cannot take as a message are answered here, before the SDK's stdio
# transport reads them (issue #183): its transport passes a line it cannot validate on as an
# exception, which its dispatcher drops, so a client waiting on that line's id would wait
# forever. JSON-RPC 2.0 section 5: "If there was an error in detecting the id in the Request
# object (e.g. Parse error/Invalid Request), it MUST be Null."
_JSON_WHITESPACE = " \t\r\n"  # RFC 8259 section 2: the only insignificant whitespace


def _not_json(name: str) -> Any:
    raise ValueError(f"{name} is not JSON")


def _error_response(code: int, message: str, rid: str | int | None = None,
                    data: str | None = None) -> types.JSONRPCError:
    err = (types.ErrorData(code=code, message=message) if data is None
           else types.ErrorData(code=code, message=message, data=data))
    return types.JSONRPCError(jsonrpc="2.0", id=rid, error=err)


def _screen_line(line: str) -> tuple[bool, types.JSONRPCError | None]:
    """Whether to pass a stdin line on to the SDK's transport, and else the JSON-RPC 2.0
    error response to send for it (None: no answer). JSON-RPC 2.0 sections 4, 5.1 and 6, and
    the MCP base protocol (a request id is a string or an integer, never null):

    * only JSON whitespace (RFC 8259): no message, no answer;
    * a valid message passes on, except a notification that carries an ``id`` member: that
      is a request whose id is invalid (null, an object, a fraction, a boolean), which the
      SDK would take as a notification and never answer: ``-32600``, id null;
    * not JSON: ``-32700`` Parse error, id null;
    * an array (a batch): ``-32600``, id null, as one response. MCP 2025-06-18 removed
      batching; this server does not dispatch the items of a batch for the earlier protocol
      versions either;
    * other JSON that is no valid message: ``-32600`` Invalid Request. Its id is echoed only
      when the object is shaped as a request (a ``method`` member and no ``result`` or
      ``error`` member) with a string or integer id: the id of a malformed *response* names
      a request of this server, and a client would read an error carrying it as the answer
      to its own request with that id; such a line gets id null.

    A line too deeply nested to read gets ``-32600``, id null."""
    if not line.strip(_JSON_WHITESPACE):
        return False, None
    try:
        msg = types.jsonrpc_message_adapter.validate_json(line, by_name=False)
    except ValueError:  # pydantic's ValidationError
        msg = None
    if msg is not None and not isinstance(msg, types.JSONRPCNotification):
        return True, None
    try:
        value = json.loads(line, parse_constant=_not_json)
    except RecursionError:
        return False, _error_response(types.INVALID_REQUEST, "Invalid Request", None,
                                      "the message is nested too deeply")
    except ValueError:
        return False, _error_response(types.PARSE_ERROR, "Parse error")
    if msg is not None:  # a notification
        if isinstance(value, dict) and "id" in value:
            return False, _error_response(types.INVALID_REQUEST, "Invalid Request", None,
                                          "a request id must be a string or an integer")
        return True, None
    if isinstance(value, list):
        return False, _error_response(types.INVALID_REQUEST, "Invalid Request", None,
                                      "JSON-RPC batches are not supported")
    rid = None
    if (isinstance(value, dict) and "method" in value
            and "result" not in value and "error" not in value):
        rid = value.get("id")
        if isinstance(rid, bool) or not isinstance(rid, int | str):
            rid = None
    return False, _error_response(types.INVALID_REQUEST, "Invalid Request", rid)


class _ScreenedLines:
    """The session's stdin lines as the SDK's stdio transport reads them (``async for line
    in stdin``), each screened by :func:`_screen_line` first: a line that is no message is
    answered on the session's write stream (bound with :meth:`bind` once the transport
    yields it) and not passed on."""

    def __init__(self, lines: Any) -> None:
        self._lines = lines
        self._write: Any = None
        self._bound = anyio.Event()

    def bind(self, write: Any) -> None:
        self._write = write
        self._bound.set()

    async def __aiter__(self) -> AsyncIterator[str]:
        from mcp.shared.message import SessionMessage

        async for line in self._lines:
            forward, reply = _screen_line(line)
            if forward:
                yield line
            elif reply is not None:
                await self._bound.wait()
                try:
                    await self._write.send(SessionMessage(reply))
                except (anyio.ClosedResourceError, anyio.BrokenResourceError):
                    return  # the session is ending: nobody to answer


class _UnownedText(io.TextIOWrapper):
    """A text layer whose close leaves the binary stream open: it is not this layer's."""

    def close(self) -> None:
        with contextlib.suppress(ValueError):
            self.detach()


def _dup_above_std(fd: int) -> int:
    if sys.platform == "win32":
        dup = os.dup(fd)  # not inheritable
        if dup <= 2:
            os.close(dup)
            raise OSError(f"a duplicate of fd {fd} landed on a standard descriptor")
        return dup
    import fcntl

    return fcntl.fcntl(fd, fcntl.F_DUPFD_CLOEXEC, 3)


def _rebind_std_input() -> None:
    """Windows: point the process's standard input handle at fd 0's current file (child
    processes inherit the handle, not the C runtime's fd 0)."""
    if sys.platform != "win32":
        return
    import ctypes
    import msvcrt
    from ctypes import wintypes

    set_std_handle = ctypes.WinDLL("kernel32", use_last_error=True).SetStdHandle
    set_std_handle.argtypes = (wintypes.DWORD, wintypes.HANDLE)
    set_std_handle.restype = wintypes.BOOL
    if not set_std_handle(0xFFFFFFF6, msvcrt.get_osfhandle(0)):  # STD_INPUT_HANDLE = -10
        raise OSError(ctypes.get_last_error(), "SetStdHandle failed")


@contextlib.contextmanager
def _claimed_stdin() -> Iterator[BinaryIO]:
    """The wire's input for the session. As the SDK's transport does with a stdin it opens
    itself, fd 0 points at the null device while serving, so tool handlers and child
    processes read end-of-file instead of taking protocol bytes, and points back at the wire
    after. The wire is read through a private duplicate that is never closed (a worker
    thread may still block on it). If fd 0 cannot be duplicated, the wire is read in place."""
    stdin = sys.stdin
    try:
        backed = stdin.buffer.fileno() == 0
    except (AttributeError, OSError, ValueError):
        backed = False
    if not backed:
        yield stdin.buffer
        return
    try:
        private = _dup_above_std(0)
    except OSError:
        yield stdin.buffer
        return
    diverted = False
    try:
        nul = os.open(os.devnull, os.O_RDONLY)
        try:
            os.dup2(nul, 0)
            diverted = True
        finally:
            os.close(nul)
    except OSError:
        with contextlib.suppress(OSError):  # a failed Windows dup2 can close its target
            os.dup2(private, 0)
    with contextlib.suppress(OSError):
        _rebind_std_input()
    try:
        yield os.fdopen(private, "rb", closefd=False)
    finally:
        if diverted:
            with contextlib.suppress(OSError):
                os.dup2(private, 0)
                _rebind_std_input()


def _serve(server: Server[Any]) -> None:
    async def run() -> None:
        from mcp.server.stdio import stdio_server

        with _claimed_stdin() as wire:
            lines = _ScreenedLines(anyio.wrap_file(
                _UnownedText(wire, encoding="utf-8", errors="replace")))
            # the SDK's transport reads the screened lines and still claims stdout itself
            async with stdio_server(stdin=lines) as (read, write):  # type: ignore[arg-type]
                lines.bind(write)
                await server.run(read, write, server.create_initialization_options())

    anyio.run(run)


if __name__ == "__main__":  # pragma: no cover
    main()
