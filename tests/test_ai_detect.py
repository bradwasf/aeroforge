"""Detection helpers: login-shell capture parsing, PATH merging, version parsing, command
resolution (POSIX and Windows rules), probe cache, process-tree kill, the bridge's guards."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time

import httpx
import pytest

from aeroforge.ai.bridge import ToolBridge
from aeroforge.ai.probe import (
    ProbeCache,
    fingerprint,
    is_launcher,
    npm_shim_executable,
    parse_version,
    resolve_command_all,
)
from aeroforge.ai.procs import AgentProcess
from aeroforge.ai.providers.acp import parse_antigravity_version
from aeroforge.ai.providers.opencode import parse_server_url
from aeroforge.ai.shellenv import (
    build_env_capture_command,
    extract_env_values,
    merge_path_entries,
)


@pytest.mark.skipif(sys.platform == "win32", reason="the login-shell PATH is read on POSIX "
                    "only; Windows reads PATH from the registry (shellenv._windows_registry_path)")
def test_login_shell_capture_round_trip():
    cmd = build_env_capture_command("/bin/zsh", ["PATH", "FNM_MULTISHELL_PATH"], "/usr/bin")
    assert cmd.startswith("(trap - DEBUG)")  # a DEBUG trap must not print markers
    out = subprocess.run(["/bin/sh", "-c", cmd.split("; ", 1)[1]], capture_output=True, text=True,
                         env={"PATH": "/opt/x:/usr/bin"}).stdout
    vals = extract_env_values("motd noise\n" + out, ["PATH", "FNM_MULTISHELL_PATH"])
    assert vals == {"PATH": "/opt/x:/usr/bin"}  # unset names are omitted
    with pytest.raises(ValueError):
        build_env_capture_command("/bin/sh", ["PATH; rm -rf /"])


def test_merge_path_entries():
    assert merge_path_entries("/a:/b", "/b:/c", "darwin") == "/a:/b:/c"
    assert merge_path_entries('C:\\A;"c:\\a"', "C:\\B", "win32") == "C:\\A;C:\\B"
    assert merge_path_entries(None, None, "linux") is None


@pytest.mark.parametrize("text,want", [("2.1.337 (Claude Code)", "2.1.337"),
                                       ("codex-cli 0.50.0", "0.50.0"),
                                       ("v1.0.0-beta.2\n", "1.0.0-beta.2"), ("nothing", None)])
def test_parse_version(text, want):
    assert parse_version(text) == want


def test_parse_antigravity_version_and_opencode_ready_line():
    assert parse_antigravity_version("agy_acp_server_1.5.25") == "1.5.25"
    assert parse_antigravity_version("v1.2.3") == "1.2.3"
    assert parse_antigravity_version("Antigravity 1.2.3") is None
    assert parse_server_url("opencode server listening on http://127.0.0.1:4096\n") == \
        "http://127.0.0.1:4096"
    assert parse_server_url("opencode server listening on http://127.0.0.1:4096") is None  # unfinished


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX rules: a ':'-separated PATH (a "
                    "Windows path has a drive colon) and the execute bit (Windows has none)")
def test_resolve_command_posix(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    for d in (a, b):
        f = d / "tool"
        f.write_text("#!/bin/sh\n")
        f.chmod(0o755)
    (a / "noexec").write_text("x")
    env = {"PATH": f"{a}:{b}"}
    assert resolve_command_all("tool", env, "linux") == [str(a / "tool"), str(b / "tool")]
    assert resolve_command_all("noexec", env, "linux") == []
    assert is_launcher(str(a / "tool"), "linux")


def test_resolve_command_windows(tmp_path):
    """PATHEXT and npm .cmd shims resolve to the native exe they forward to (any platform)."""
    w = tmp_path / "w"
    w.mkdir()
    (w / "codex.exe").write_bytes(b"MZ")
    (w / "codex.cmd").write_text("\n".join([
        "@ECHO off", "GOTO start", ":find_dp0", "SET dp0=%~dp0", "EXIT /b", ":start", "SETLOCAL",
        "CALL :find_dp0", '"%dp0%\\codex.exe"   %*']), encoding="utf-8")
    assert npm_shim_executable(str(w / "codex.cmd")) == str(w / "codex.exe")
    got = resolve_command_all("codex", {"PATH": str(w), "PATHEXT": ".CMD;.EXE"}, "win32")
    assert got == [str(w / "codex.exe")]


def test_probe_cache_fingerprint_and_retry(tmp_path):
    f = tmp_path / "bin"
    f.write_bytes(b"\x7fELF")
    calls = []
    cache = ProbeCache(tmp_path / "cache")

    def run():
        calls.append(1)
        return "1.0.0"

    fp = fingerprint(str(f))
    assert cache.probe(name="v", path=str(f), fp=fp, persists=True, run=run) == "1.0.0"
    assert cache.probe(name="v", path=str(f), fp=fp, persists=True, run=run) == "1.0.0"
    assert len(calls) == 1
    # persisted for native binaries: a new process reuses it
    assert ProbeCache(tmp_path / "cache").probe(name="v", path=str(f), fp=fp, persists=True,
                                                run=run) == "1.0.0"
    assert len(calls) == 1
    f.write_bytes(b"\x7fELF-new")  # changed binary → new fingerprint → re-probe
    fp2 = fingerprint(str(f))
    assert fp2 != fp
    cache.probe(name="v", path=str(f), fp=fp2, persists=True, run=run)
    assert len(calls) == 2
    # failures are not persisted and retry later
    fails = []
    now = [0.0]
    assert cache.probe(name="w", path=str(f), fp=fp2, persists=True,
                       run=lambda: fails.append(1), now=lambda: now[0]) is None
    cache.probe(name="w", path=str(f), fp=fp2, persists=True, run=lambda: fails.append(1),
                now=lambda: now[0])
    assert len(fails) == 1
    now[0] = 61
    cache.probe(name="w", path=str(f), fp=fp2, persists=True, run=lambda: fails.append(1),
                now=lambda: now[0])
    assert len(fails) == 2


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX process groups")
def test_kill_tree_reaches_grandchildren_in_other_sessions(tmp_path):
    marker = tmp_path / "pid"
    code = ("import subprocess,sys,time; c=subprocess.Popen(['sleep','300'],start_new_session=True);"
            f"open({str(marker)!r},'w').write(str(c.pid)); time.sleep(300)")
    p = AgentProcess([sys.executable, "-c", code], env=dict(os.environ), cwd=str(tmp_path))
    end = time.monotonic() + 10
    while not (marker.exists() and marker.read_text()) and time.monotonic() < end:
        time.sleep(0.05)
    grandchild = int(marker.read_text())
    p.kill_tree(grace=1.0)
    assert p.killed and p.proc.poll() is not None
    time.sleep(0.2)
    with pytest.raises(ProcessLookupError):
        os.kill(grandchild, 0)


@pytest.mark.parametrize("body_len", [2, 1 << 20])
@pytest.mark.parametrize("case", ["bad-token", "bad-host", "too-large"])
def test_a_refused_request_gets_its_whole_answer_before_the_close(case, body_len):
    """A request the bridge refuses before reading its body (401 bad token, 403 bad host,
    413 too large) used to be answered and the socket closed with the body still unread. Closing
    a TCP socket with unread data resets the connection (RST), and the reset can reach the client
    before it has read the answer: on Windows even a 2-byte body did it (test_bridge_guards_
    token_host_origin, WinError 10053); here a 1 MiB body does it on macOS and Linux. The bridge
    now half-closes after the answer and drains the rest of the request, so the client reads the
    whole answer and then a clean end of stream."""
    class G:
        def tools(self):
            return []

        def call(self, name, args):
            return {}

    b = ToolBridge()
    try:
        token, _revoke = b.register(G())  # type: ignore[arg-type]
        host = f"127.0.0.1:{b.port}" if case != "bad-host" else "localhost"
        length = body_len if case != "too-large" else 5 * 1024 * 1024
        head = (f"POST /v1/tools/call HTTP/1.1\r\nHost: {host}\r\n"
                f"Authorization: Bearer {'bad' if case == 'bad-token' else token}\r\n"
                f"Content-Type: application/json\r\nContent-Length: {length}\r\n\r\n")
        with socket.create_connection(("127.0.0.1", b.port), timeout=30) as s:
            s.sendall(head.encode() + b"x" * body_len)
            time.sleep(0.5)  # let a reset, if any, arrive before the answer is read
            data = b""
            while chunk := s.recv(65536):  # ConnectionResetError before the fix
                data += chunk
        status = {"bad-token": b"401", "bad-host": b"403", "too-large": b"413"}[case]
        assert data.startswith(b"HTTP/1.1 " + status), data[:200]
        head_end = data.index(b"\r\n\r\n") + 4
        n = int(next(line.split(b":")[1] for line in data[:head_end].split(b"\r\n")
                     if line.lower().startswith(b"content-length:")))
        assert len(data) == head_end + n and json.loads(data[head_end:])["error"]
    finally:
        b.close()


def test_bridge_guards_token_host_origin():
    class G:
        def tools(self):
            return []

        def call(self, name, args):
            return {"echo": name}

    b = ToolBridge()
    try:
        token, revoke = b.register(G())  # type: ignore[arg-type]
        url = b.url
        h = {"Authorization": f"Bearer {token}"}
        with httpx.Client(trust_env=False) as c:
            ok = c.post(f"{url}/v1/tools/call", json={"name": "x", "arguments": {}}, headers=h)
            assert ok.json() == {"ok": True, "result": {"echo": "x"}}
            assert c.post(f"{url}/v1/tools/call", json={}, headers={
                "Authorization": "Bearer nope"}).status_code == 401
            assert c.post(f"{url}/v1/tools/list", json={}, headers={
                **h, "Origin": "http://127.0.0.1:1"}).status_code == 403
            assert c.post(f"{url}/v1/tools/list", json={}, headers={
                **h, "Host": "localhost"}).status_code == 403
            assert c.get(f"{url}/v1/tools/list", headers=h).status_code == 405
            revoke()
            assert c.post(f"{url}/v1/tools/list", json={}, headers=h).status_code == 401
        assert json.dumps(b._tokens) == "{}"
    finally:
        b.close()


def test_assistant_logs_are_escaped_at_the_logger():
    """Agent output, shell errors and config text reach logs escaped, whichever handler the
    host installs (RW21): the filter sits on the "aeroforge.ai" logger itself."""
    import io
    import logging

    import aeroforge.ai  # noqa: F401  (installs the filter)

    log = logging.getLogger("aeroforge.ai")
    stream = io.StringIO()
    h = logging.StreamHandler(stream)  # a plain handler with no filter of its own
    log.addHandler(h)
    old = log.level
    log.setLevel(logging.DEBUG)
    try:
        log.info("detected: %s", "claude\n\x1b[2Jfake row")
        try:
            raise RuntimeError("agent said \x1b]0;title\x07\x9b31m")
        except RuntimeError:
            log.debug("turn failed", exc_info=True)
    finally:
        log.removeHandler(h)
        log.setLevel(old)
    out = stream.getvalue()
    assert "\x1b" not in out and "\x9b" not in out and "\x07" not in out
    assert "detected: claude\\x0a" in out and "RuntimeError: agent said" in out


def test_suite_guard_resolves_every_agent_name_to_a_sentinel(_real_agent_cli_guard):
    """AI-D12: with the session guard, an agent name looked up on the inherited PATH or on
    the login-shell PATH is a sentinel (which only logs and fails the session), never the
    machine's real install. Nothing is executed here."""
    import os
    import sys

    from conftest import AGENT_CLI_NAMES

    from aeroforge.ai.probe import resolve_command
    from aeroforge.ai.shellenv import _read_login_shell

    guard_bin = str(_real_agent_cli_guard.parent / "bin")
    for name in AGENT_CLI_NAMES:
        found = resolve_command(name, dict(os.environ), sys.platform)
        assert found is not None and os.path.dirname(found) == guard_bin, (name, found)
    if sys.platform == "win32":  # no login shell there: PATH comes from the registry
        from aeroforge.ai.shellenv import hydrated_environment

        env = hydrated_environment(dict(os.environ), platform="win32")
        for name in AGENT_CLI_NAMES:
            found = resolve_command(name, env, "win32")
            assert found is not None and os.path.dirname(found) == guard_bin, (name, found)
        return
    login = _read_login_shell(os.environ["SHELL"], ["PATH"], 5.0)
    assert login["PATH"].split(os.pathsep)[0] == guard_bin
