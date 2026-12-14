"""aeroforge-mcp answers lines that are not JSON-RPC messages (issue #183; JSON-RPC 2.0
sections 5 and 5.1): -32700 Parse error, -32600 Invalid Request. The end-to-end session over
stdio is checked by tests/verify_store_service_mcp.py (test_p8_parse_error,
test_p12_invalid_request)."""

from __future__ import annotations

import json

import anyio
import mcp_types as types
import pytest
from mcp.shared.message import SessionMessage

from aeroforge.mcp.server import _AnsweringReadStream, _malformed_line_error


def _error_for(line: str) -> dict | None:
    try:
        types.jsonrpc_message_adapter.validate_json(line, by_name=False)
    except Exception as e:  # what the SDK's stdio transport passes on
        err = _malformed_line_error(e)
        return None if err is None else json.loads(
            err.model_dump_json(by_alias=True, exclude_unset=True))
    raise AssertionError(f"{line!r} is a valid message")


@pytest.mark.parametrize("line", ["this is not json\n", "{\"jsonrpc\": \"2.0\", \"id\": 1\n",
                                  "�\n", "{'a': 1}\n", "NaN-ish\n"])
def test_a_line_that_is_not_json_is_a_parse_error_with_a_null_id(line):
    assert _error_for(line) == {"jsonrpc": "2.0", "id": None,
                                "error": {"code": -32700, "message": "Parse error"}}


@pytest.mark.parametrize("line", ["\n", "   \n", "\r\n"])
def test_a_blank_line_is_no_message_and_gets_no_answer(line):
    assert _error_for(line) is None


@pytest.mark.parametrize("line, rid", [
    ('{"jsonrpc":"2.0","id":5,"method":1}', 5),
    ('{"jsonrpc":"2.0","id":"a-7","method":1}', "a-7"),
    ('{"jsonrpc":"2.0","id":true,"method":1}', None),        # a bool is no id
    ('{"jsonrpc":"2.0","id":1.5,"method":1}', None),
    ('{"jsonrpc":"2.0","method":1}', None),
    ('{"jsonrpc":"1.0","id":3,"method":"ping"}', 3),
    ("[1, 2]", None),                                         # no batches in MCP
    ("[]", None),
    ("42", None),
    ('"ping"', None),
])
def test_json_that_is_not_a_valid_request_is_an_invalid_request(line, rid):
    assert _error_for(line + "\n") == {"jsonrpc": "2.0", "id": rid,
                                       "error": {"code": -32600, "message": "Invalid Request"}}


def test_other_transport_exceptions_are_not_answered():
    assert _malformed_line_error(RuntimeError("boom")) is None


def test_the_read_stream_answers_malformed_lines_and_passes_messages_on():
    good = SessionMessage(types.JSONRPCRequest(jsonrpc="2.0", id=1, method="ping"))
    bad = []
    for line in ("this is not json\n", '{"jsonrpc":"2.0","id":5,"method":1}\n', "\n"):
        try:
            types.jsonrpc_message_adapter.validate_json(line, by_name=False)
        except Exception as e:
            bad.append(e)
    other = RuntimeError("not a line")

    async def main():
        in_send, in_recv = anyio.create_memory_object_stream(10)
        out_send, out_recv = anyio.create_memory_object_stream(10)
        for item in (*bad, good, other):
            await in_send.send(item)
        await in_send.aclose()
        got = []
        async with _AnsweringReadStream(in_recv, out_send) as read:
            async for item in read:
                got.append(item)
        await out_send.aclose()
        sent = [json.loads(m.message.model_dump_json(by_alias=True, exclude_unset=True))
                async for m in out_recv]
        return got, sent

    got, sent = anyio.run(main)
    # messages pass on, and so do exceptions not answered (the blank line's, the other one)
    assert got == [bad[2], good, other]
    assert [(m["id"], m["error"]["code"]) for m in sent] == [(None, -32700), (5, -32600)]
