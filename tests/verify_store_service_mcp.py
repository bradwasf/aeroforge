"""MCP server conformance: the real ``python -m aeroforge.mcp.server`` stdio process, driven by
a raw newline-delimited JSON-RPC client written here (not the SDK client). The S tests validate
every message against the official MCP JSON Schema for protocol revision 2025-11-25 with the
independent ``jsonschema`` implementation (Draft 2020-12).

References: MCP specification 2025-11-25 (basic, lifecycle, server/tools, transports/stdio,
utilities/ping) at https://modelcontextprotocol.io/specification/2025-11-25 and JSON-RPC 2.0
(https://www.jsonrpc.org/specification).

The schema is not vendored (see ``validation/scripts/fetch_mcp_schema.py``): set
``AEROFORGE_MCP_SCHEMA`` to its path. Without it the S tests are skipped (with that reason) and
the P tests (ids, error codes, notifications, framing) still run.

P1  initialize 2025-11-25: same version, ``tools`` capability, InitializeResult
P2  initialize with an unsupported version: another supported version (or −32602)
P3  initialize 2025-06-18: echoed
P4  tools/list: ListToolsResult; each inputSchema a valid 2020-12 object schema; names
P5  tools/call: CallToolResult; the TextContent block is the serialised structuredContent
P6  unknown tool: never a success
P7  arguments violating the declared inputSchema: never a success
P8  invalid JSON: −32700 with id null; the server stays up
P9  unknown method: −32601 with the request id
P10 ping with string and integer ids: echoed exactly, empty result
P11 a notification gets no response
P12 an invalid Request object: −32600; the server stays up
P13 stdout: one UTF-8 JSON-RPC message per line, nothing else
S1  every message of the scripted session against its schema definition (each stdout line a
    JSONRPCMessage; results InitializeResult, ListToolsResult, CallToolResult; errors
    JSONRPCErrorResponse)
S2  the initialize responses of P2/P3 against InitializeResult or JSONRPCErrorResponse
"""

from __future__ import annotations

import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest
import service_toy_plugins as TP

from aeroforge.service import AeroForgeService

HANDSHAKE_VERSIONS = {"2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25"}
SCHEMA_ENV = "AEROFORGE_MCP_SCHEMA"
TOOL_NAME = re.compile(r"^[A-Za-z0-9_.\-]{1,128}$")


def _official_schema() -> dict[str, Any] | None:
    path = os.environ.get(SCHEMA_ENV)
    if not path:
        return None
    return json.loads(Path(path).read_text(encoding="utf-8"))


SCHEMA = _official_schema()


NEEDS_SCHEMA = pytest.mark.skipif(SCHEMA is None, reason=(
    f"official MCP schema not available: set {SCHEMA_ENV} to the file that "
    "validation/scripts/fetch_mcp_schema.py downloads"))


def schema_errors(instance: Any, definition: str) -> list[str]:
    """Violations of ``#/$defs/<definition>`` of the official schema."""
    from jsonschema import Draft202012Validator

    assert SCHEMA is not None
    v = Draft202012Validator({"$ref": f"#/$defs/{definition}", "$defs": SCHEMA["$defs"]})
    return [f"{definition} {'/'.join(map(str, e.absolute_path))}: {e.message[:200]}"
            for e in v.iter_errors(instance)]


def _response_checks(r: dict[str, Any], result_def: str) -> list[tuple[Any, str]]:
    if "error" in r:
        return [(r, "JSONRPCErrorResponse")]
    return [(r, "JSONRPCResultResponse"), (r["result"], result_def)]


class RawMcp:
    """Newline-delimited JSON-RPC over the server's stdin/stdout."""

    def __init__(self, home: Path) -> None:
        env = {k: v for k, v in os.environ.items() if k != "AEROFORGE_AGENT_CONTEXT"}
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "aeroforge.mcp.server", "--home", str(home)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
        self.lines: list[bytes] = []
        self.q: queue.Queue[bytes | None] = queue.Queue()
        self.stderr = bytearray()
        threading.Thread(target=self._read, daemon=True).start()
        threading.Thread(target=self._drain, daemon=True).start()

    def _read(self) -> None:
        assert self.proc.stdout is not None
        for line in self.proc.stdout:
            self.lines.append(line)
            self.q.put(line)
        self.q.put(None)

    def _drain(self) -> None:
        assert self.proc.stderr is not None
        for chunk in self.proc.stderr:
            self.stderr += chunk

    def send_raw(self, data: bytes) -> None:
        assert self.proc.stdin is not None
        self.proc.stdin.write(data)
        self.proc.stdin.flush()

    def send(self, msg: dict[str, Any]) -> None:
        self.send_raw(json.dumps(msg).encode("utf-8") + b"\n")

    def recv(self, timeout: float = 60.0) -> dict[str, Any] | None:
        try:
            line = self.q.get(timeout=timeout)
        except queue.Empty:
            return None
        return None if line is None else json.loads(line)

    def request(self, method: str, params: dict[str, Any] | None = None, *,
                id_: Any) -> list[dict[str, Any]]:
        """Send one request; return every message up to and including its response."""
        msg: dict[str, Any] = {"jsonrpc": "2.0", "id": id_, "method": method}
        if params is not None:
            msg["params"] = params
        self.send(msg)
        return self.until(id_)

    def until(self, id_: Any, timeout: float = 120.0) -> list[dict[str, Any]]:
        got: list[dict[str, Any]] = []
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            m = self.recv(timeout=max(0.1, end - time.monotonic()))
            if m is None:
                break
            got.append(m)
            if "id" in m and m["id"] == id_ and type(m["id"]) is type(id_) and "method" not in m:
                return got
        raise AssertionError(f"no response for id {id_!r}; got {got}; stderr "
                             f"{bytes(self.stderr[-2000:])!r}")

    def initialize(self, version: str, *, id_: Any = 1) -> dict[str, Any]:
        return self.request("initialize", {
            "protocolVersion": version, "capabilities": {},
            "clientInfo": {"name": "raw-verifier", "version": "0"}}, id_=id_)[-1]

    def close(self) -> None:
        if self.proc.stdin and not self.proc.stdin.closed:
            self.proc.stdin.close()
        try:
            self.proc.wait(20)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(10)


@pytest.fixture(scope="module")
def home(tmp_path_factory):
    home = tmp_path_factory.mktemp("mcp") / "home"
    s = AeroForgeService(home, plugins=TP.plugins())
    s.create_project("Raw Demo", model=TP.model_dict(), by=s.local_session("alice"))
    return home


def _bad_args(tool: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Arguments that violate the tool's declared inputSchema."""
    schema = tool["inputSchema"]
    props = schema.get("properties", {})
    base = {k: ("raw-demo" if k == "project" else "x") for k in schema.get("required", [])}
    out: dict[str, dict[str, Any]] = {}
    if schema.get("additionalProperties") is False:
        out["extra_property"] = {**base, "zz_injected": 1}
    for k in schema.get("required", []):
        if props.get(k, {}).get("type") == "string":
            out[f"int_for_{k}"] = {**base, k: 12345}
            break
    return out


@pytest.fixture(scope="module")
def session(home):
    """One scripted session; every exchange is kept for the tests below."""
    c = RawMcp(home)
    rec: dict[str, Any] = {}
    try:
        rec["init"] = c.initialize("2025-11-25")
        c.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        rec["ping_str"] = c.request("ping", id_="abc-1")
        rec["ping_int"] = c.request("ping", id_=7)
        c.send({"jsonrpc": "2.0", "method": "notifications/zz_unknown", "params": {}})
        rec["after_notification"] = c.request("ping", id_=8)
        rec["tools"] = c.request("tools/list", {}, id_=9)[-1]
        rec["list_projects"] = c.request("tools/call", {"name": "list_projects",
                                                        "arguments": {}}, id_=10)[-1]
        rec["get_model"] = c.request("tools/call", {"name": "get_model",
                                                    "arguments": {"project": "raw-demo"}},
                                     id_=11)[-1]
        rec["unknown_tool"] = c.request("tools/call", {"name": "zz_no_such_tool",
                                                       "arguments": {}}, id_=12)[-1]
        rec["bad_args"] = {}
        n = 100
        for tool in rec["tools"].get("result", {}).get("tools", []):
            for case, args in _bad_args(tool).items():
                rec["bad_args"][(tool["name"], case)] = c.request(
                    "tools/call", {"name": tool["name"], "arguments": args}, id_=n)[-1]
                n += 1
        c.send_raw(b"this is not json\n")
        rec["parse_error"] = c.recv(timeout=10)
        rec["alive_after_parse_error"] = c.request("ping", id_=13)
        rec["no_method"] = c.request("no/such", {}, id_=14)[-1]
        c.send({"jsonrpc": "2.0", "id": 5, "method": 1})
        rec["invalid_request"] = c.recv(timeout=10)
        rec["alive_after_invalid"] = c.request("ping", id_=15)
    finally:
        c.close()
    rec["lines"] = list(c.lines)
    rec["returncode"] = c.proc.returncode
    return rec


# --- lifecycle ----------------------------------------------------------------------------------
def test_p1_initialize_same_version_and_tools_capability(session):
    r = session["init"]
    assert r["jsonrpc"] == "2.0" and r["id"] == 1
    assert r["result"]["protocolVersion"] == "2025-11-25"
    assert "tools" in r["result"]["capabilities"]
    assert isinstance(r["result"]["serverInfo"]["name"], str)
    assert isinstance(r["result"]["serverInfo"]["version"], str)


@pytest.mark.parametrize("requested", ["1999-01-01", "2025-06-18"])
def test_p2_p3_version_negotiation(home, requested):
    c = RawMcp(home)
    try:
        r = c.initialize(requested)
    finally:
        c.close()
    if "error" in r:  # the lifecycle page's error example
        assert requested not in HANDSHAKE_VERSIONS
        assert r["error"]["code"] == -32602
        return
    got = r["result"]["protocolVersion"]
    if requested in HANDSHAKE_VERSIONS:
        assert got == requested
    else:
        assert got in HANDSHAKE_VERSIONS, got
    print(f"P2/P3 requested {requested} -> {got}")


# --- ping / ids / notifications -----------------------------------------------------------------
def test_p10_ping_ids_echoed_with_empty_result(session):
    for key, id_ in (("ping_str", "abc-1"), ("ping_int", 7)):
        msgs = session[key]
        assert len(msgs) == 1, msgs
        r = msgs[0]
        assert r["id"] == id_ and type(r["id"]) is type(id_)
        assert r["result"] == {}


def test_p11_notification_gets_no_response(session):
    msgs = session["after_notification"]
    assert len(msgs) == 1 and msgs[0]["id"] == 8, msgs


# --- tools ----------------------------------------------------------------------------------------
def test_p4_tools_list(session):
    from jsonschema import Draft202012Validator

    r = session["tools"]
    tools = r["result"]["tools"]
    names = [t["name"] for t in tools]
    assert tools and len(names) == len(set(names))
    for t in tools:
        assert TOOL_NAME.match(t["name"]), t["name"]
        s = t["inputSchema"]
        assert s.get("type") == "object", t["name"]
        assert s.get("$schema", "https://json-schema.org/draft/2020-12/schema").endswith(
            "2020-12/schema"), t["name"]
        Draft202012Validator.check_schema(s)


@pytest.mark.parametrize("key", ["list_projects", "get_model"])
def test_p5_tool_call_result_and_text_mirror(session, key):
    r = session[key]
    res = r["result"]
    assert res.get("isError") in (None, False), res
    sc = res["structuredContent"]
    assert isinstance(sc, dict)
    texts = [c["text"] for c in res["content"] if c["type"] == "text"]
    assert any(json.loads(t) == sc for t in texts)


def test_p6_unknown_tool_is_never_a_success(session):
    r = session["unknown_tool"]
    if "error" in r:
        assert r["error"]["code"] == -32602
        print("P6 unknown tool: protocol error -32602")
        return
    assert r["result"].get("isError") is True, r
    print("P6 unknown tool: isError result (not a protocol error)")


def test_p7_schema_violating_arguments_are_never_a_success(session):
    cases = session["bad_args"]
    assert len(cases) >= 10
    accepted = []
    for (tool, case), r in cases.items():
        if "error" in r:
            continue
        if r["result"].get("isError") is not True:
            accepted.append((tool, case))
    print(f"P7: {len(cases)} schema-violating calls, accepted: {accepted}")
    assert accepted == []


# --- JSON-RPC error handling ----------------------------------------------------------------------
UPSTREAM_SILENT = pytest.mark.xfail(strict=True, reason=(
    "upstream mcp SDK 2.3.0: the stdio transport (mcp/server/stdio.py) turns a line that does "
    "not parse as a JSON-RPC message into an exception, and the dispatcher "
    "(mcp/shared/jsonrpc_dispatcher.py, 'transport yielded exception') logs it at debug level "
    "and drops it: no -32700 / -32600 response (JSON-RPC 2.0 sections 5 and 5.1). The server "
    "stays up; AeroForge does not override the transport. Issue #183"))


@UPSTREAM_SILENT
def test_p8_parse_error(session):
    r = session["parse_error"]
    assert session["alive_after_parse_error"][-1]["result"] == {}
    assert r is not None, "no response to an invalid JSON line"
    assert r["error"]["code"] == -32700
    assert r.get("id", None) is None


def test_p9_method_not_found(session):
    r = session["no_method"]
    assert r["id"] == 14 and r["error"]["code"] == -32601


@UPSTREAM_SILENT
def test_p12_invalid_request(session):
    assert session["alive_after_invalid"][-1]["result"] == {}
    r = session["invalid_request"]
    assert r is not None, "no response to an invalid Request object"
    assert r["error"]["code"] == -32600
    assert r.get("id") in (5, None)


# --- schema ---------------------------------------------------------------------------------------
@NEEDS_SCHEMA
def test_s1_session_messages_conform_to_the_official_schema(session):
    checks: list[tuple[Any, str]] = [(json.loads(raw), "JSONRPCMessage")
                                     for raw in session["lines"]]
    checks += _response_checks(session["init"], "InitializeResult")
    for key in ("ping_str", "ping_int", "after_notification", "alive_after_parse_error",
                "alive_after_invalid"):
        checks += [(m, "JSONRPCResultResponse") for m in session[key]]
    checks += _response_checks(session["tools"], "ListToolsResult")
    for key in ("list_projects", "get_model", "unknown_tool", "no_method"):
        checks += _response_checks(session[key], "CallToolResult")
    for r in session["bad_args"].values():
        checks += _response_checks(r, "CallToolResult")
    for key in ("parse_error", "invalid_request"):
        if session[key] is not None:
            checks.append((session[key], "JSONRPCErrorResponse"))
    errors = [e for inst, d in checks for e in schema_errors(inst, d)]
    print(f"S1: {len(checks)} validations against the official schema, errors: {len(errors)}")
    assert errors == [], errors[:5]


@NEEDS_SCHEMA
@pytest.mark.parametrize("requested", ["1999-01-01", "2025-06-18", "2025-11-25"])
def test_s2_initialize_responses_conform_to_the_official_schema(home, requested):
    c = RawMcp(home)
    try:
        r = c.initialize(requested)
    finally:
        c.close()
    errors = [e for inst, d in _response_checks(r, "InitializeResult")
              for e in schema_errors(inst, d)]
    assert errors == [], errors[:5]


# --- framing --------------------------------------------------------------------------------------
def test_p13_stdout_carries_only_jsonrpc_messages(session):
    lines = session["lines"]
    assert len(lines) >= 15
    for raw in lines:
        assert raw.endswith(b"\n")
        text = raw.decode("utf-8")  # UTF-8 or UnicodeDecodeError
        assert "\n" not in text[:-1].rstrip("\r")
        msg = json.loads(text)
        assert isinstance(msg, dict)
        assert msg["jsonrpc"] == "2.0"
        if "id" in msg and "method" not in msg:
            assert ("result" in msg) != ("error" in msg), msg
            if "error" in msg:
                assert isinstance(msg["error"]["code"], int)
                assert isinstance(msg["error"]["message"], str)
