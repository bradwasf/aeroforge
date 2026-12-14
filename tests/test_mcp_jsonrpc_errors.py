"""aeroforge-mcp answers lines that are not JSON-RPC messages (issue #183; JSON-RPC 2.0
sections 4, 5, 5.1 and 6): -32700 Parse error, -32600 Invalid Request. The end-to-end session
over stdio is also checked by tests/verify_store_service_mcp.py (test_p8_parse_error,
test_p12_invalid_request)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap

import anyio
import pytest
from verify_store_service_mcp import RawMcp

from aeroforge.mcp.server import _screen_line, _ScreenedLines

PARSE = {"code": -32700, "message": "Parse error"}
INVALID = {"code": -32600, "message": "Invalid Request"}
# valid JSON, deeper than the SDK's parser reads (about 200 levels) and well within what
# json.loads reads on every platform (its C scanner's limit is lower on Windows)
DEEP = "[" * 500 + "]" * 500


def _screened(line: str) -> tuple[bool, dict | None]:
    forward, reply = _screen_line(line)
    return forward, None if reply is None else json.loads(
        reply.model_dump_json(by_alias=True, exclude_unset=True))


def _invalid(rid=None, data=None) -> dict:
    return {"jsonrpc": "2.0", "id": rid,
            "error": INVALID if data is None else {**INVALID, "data": data}}


@pytest.mark.parametrize("line", [
    '{"jsonrpc":"2.0","id":1,"method":"ping"}\n',
    '{"jsonrpc":"2.0","id":"a","method":"tools/list","params":{}}\n',
    '{"jsonrpc":"2.0","method":"notifications/initialized"}\n',
    '{"jsonrpc":"2.0","id":3,"result":{}}\n',                      # a client's response
    '{"jsonrpc":"2.0","id":null,"error":{"code":-32700,"message":"Parse error"}}\n'])
def test_a_valid_message_passes_on_unanswered(line):
    assert _screened(line) == (True, None)


@pytest.mark.parametrize("line", ["\n", "   \n", "\r\n", " \t \r\n"])
def test_a_line_of_json_whitespace_is_no_message_and_gets_no_answer(line):
    assert _screened(line) == (False, None)


@pytest.mark.parametrize("line", [
    "this is not json\n", '{"jsonrpc": "2.0", "id": 1\n', "\N{REPLACEMENT CHARACTER}\n",
    "{'a': 1}\n", "NaN\n", "-Infinity\n",
    "\f\n", "\N{LINE SEPARATOR}\n", "\v\n", "\N{NO-BREAK SPACE}\n"])  # not JSON whitespace
def test_a_line_that_is_not_json_is_a_parse_error_with_a_null_id(line):
    assert _screened(line) == (False, {"jsonrpc": "2.0", "id": None, "error": PARSE})


@pytest.mark.parametrize("line, rid", [
    ('{"jsonrpc":"2.0","id":5,"method":1}', 5),
    ('{"jsonrpc":"2.0","id":"a-7","method":1}', "a-7"),
    ('{"jsonrpc":"1.0","id":3,"method":"ping"}', 3),
    ('{"jsonrpc":"2.0","id":4,"method":"ping","params":' + DEEP + "}", 4),
    ('{"jsonrpc":"2.0","id":true,"method":1}', None),        # a bool is no id
    ('{"jsonrpc":"2.0","id":1.5,"method":1}', None),
    ('{"jsonrpc":"2.0","method":1}', None),
    # a malformed response: its id names a request of the server, not of the client
    ('{"jsonrpc":"2.0","id":7,"result":"notadict"}', None),
    ('{"id":7,"error":{"message":"m"}}', None),
    ('{"jsonrpc":"2.0","id":7,"method":1,"error":{}}', None),
    ("42", None), ('"ping"', None), ("null", None), ("{}", None),
])
def test_json_that_is_no_valid_message_is_an_invalid_request(line, rid):
    assert _screened(line + "\n") == (False, _invalid(rid))


@pytest.mark.parametrize("rid", ["null", '{"a":1}', "1.5", "true", "[1]"])
def test_a_request_with_an_invalid_id_is_refused_not_taken_as_a_notification(rid):
    line = '{"jsonrpc":"2.0","id":' + rid + ',"method":"ping"}\n'
    assert _screened(line) == (False, _invalid(
        None, "a request id must be a string or an integer"))


@pytest.mark.parametrize("line", [
    '[{"jsonrpc":"2.0","id":1,"method":"ping"},{"jsonrpc":"2.0","id":2,"method":"ping"}]',
    "[]", "[1, 2]", DEEP])
def test_a_batch_is_refused_with_one_invalid_request(line):
    assert _screened(line + "\n") == (False, _invalid(
        None, "JSON-RPC batches are not supported"))


def test_valid_json_too_deep_for_the_sdk_is_never_a_parse_error():
    # issue #183 review: 5 000 nested arrays are valid JSON: -32600 with a null id, whether
    # json.loads reads it (a batch) or not (too deeply nested: Windows)
    forward, reply = _screened("[" * 5000 + "]" * 5000 + "\n")
    assert not forward and reply is not None
    assert reply["id"] is None and reply["error"]["code"] == -32600


def test_a_line_too_deep_to_read_is_an_invalid_request():
    line = '{"a":' * 200_000 + "1" + "}" * 200_000 + "\n"
    assert _screened(line) == (False, _invalid(None, "the message is nested too deeply"))


def test_the_screened_lines_answer_on_the_write_stream_and_pass_messages_on():
    good = '{"jsonrpc":"2.0","id":1,"method":"ping"}\n'
    lines = ["this is not json\n", '{"jsonrpc":"2.0","id":5,"method":1}\n', "\n", good]

    async def main():
        async def source():
            for line in lines:
                yield line

        out_send, out_recv = anyio.create_memory_object_stream(10)
        screened = _ScreenedLines(source())
        screened.bind(out_send)
        got = [line async for line in screened]
        await out_send.aclose()
        sent = [json.loads(m.message.model_dump_json(by_alias=True, exclude_unset=True))
                async for m in out_recv]
        return got, sent

    got, sent = anyio.run(main)
    assert got == [good]
    assert [(m["id"], m["error"]["code"]) for m in sent] == [(None, -32700), (5, -32600)]


def test_a_session_answers_each_line_that_is_no_message_and_goes_on(tmp_path):
    """End to end over stdio, on a protocol version that had batches (2025-03-26)."""
    c = RawMcp(tmp_path / "home")
    try:
        assert c.initialize("2025-03-26")["result"]["protocolVersion"] == "2025-03-26"
        c.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        cases = [
            (b'{"jsonrpc":"2.0","id":7,"result":"notadict"}\n', _invalid()),
            (b'{"id":7,"error":{"message":"m"}}\n', _invalid()),
            (b'[{"jsonrpc":"2.0","id":20,"method":"ping"}]\n',
             _invalid(None, "JSON-RPC batches are not supported")),
            (b"\x0c\n", {"jsonrpc": "2.0", "id": None, "error": PARSE}),
            ("\N{LINE SEPARATOR}\n".encode(), {"jsonrpc": "2.0", "id": None, "error": PARSE}),
            (DEEP.encode() + b"\n", _invalid(None, "JSON-RPC batches are not supported")),
            (b'{"jsonrpc":"2.0","id":{"a":1},"method":"ping"}\n',
             _invalid(None, "a request id must be a string or an integer")),
            (b'{"jsonrpc":"2.0","id":null,"method":"ping"}\n',
             _invalid(None, "a request id must be a string or an integer")),
            (('{"jsonrpc":"2.0","id":21,"method":"ping","params":{"a":' + DEEP + "}}\n")
             .encode(), _invalid(21)),
            (b" \t\r\n", None),
        ]
        for n, (raw, want) in enumerate(cases):
            c.send_raw(raw)
            got = c.request("ping", id_=1000 + n)
            assert got[-1] == {"jsonrpc": "2.0", "id": 1000 + n, "result": {}}, raw
            assert got[:-1] == ([] if want is None else [want]), raw
    finally:
        c.close()
    assert not any(json.loads(x).get("id") == 20 for x in c.lines)  # no batch item ran


def test_stdin_is_claimed_while_serving_and_given_back_after():
    """fd 0 points at the null device while the session reads the wire through its own
    duplicate (so tool handlers and child processes cannot take protocol bytes), and at the
    wire again after."""
    script = textwrap.dedent("""
        import os, sys
        from aeroforge.mcp.server import _claimed_stdin
        with _claimed_stdin() as wire:
            inside = os.read(0, 100)
            first = wire.readline()
            print(repr((inside, first)), flush=True)
            sys.stdin.buffer.read(1)  # fd 0 reads nothing here either: the null device
        print(repr(os.read(0, 100)), flush=True)
    """)
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)}
    p = subprocess.Popen([sys.executable, "-c", script], stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, env=env)
    try:
        assert p.stdin is not None and p.stdout is not None
        p.stdin.write(b"one\n")
        p.stdin.flush()
        assert p.stdout.readline().strip() == repr((b"", b"one\n")).encode()
        p.stdin.write(b"two\n")
        p.stdin.close()
        assert p.stdout.readline().strip() == repr(b"two\n").encode()
        assert p.wait(30) == 0
    finally:
        p.kill()
        p.wait()
