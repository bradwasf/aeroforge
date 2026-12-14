"""Clause checks of the AI agent integration (docs/design/ai-agents.md).

Every agent CLI here is a fake on a private PATH (``tests/fake_agents`` through ``ai_fakes``,
or a patched copy of that driver written to ``tmp_path``); nothing reaches a real agent CLI,
model or network. Each test names the design clause it checks; expectations come from the
design text.
"""

from __future__ import annotations

import ast
import json
import os
import socket
import sys
import time
from pathlib import Path

import pytest
import service_toy_plugins as TP
from _fake_exe import write_fake
from ai_fakes import (
    CLI_NAMES,
    FAKE,
    Fakes,
    consent,
    done,
    errors,
    make_assistant,
    run_chat,
)

import aeroforge.ai.bridge as bridge_mod
from aeroforge.ai import Assistant
from aeroforge.ai.assistant import NOT_CONNECTED
from aeroforge.ai.providers import PREFERENCE_ORDER
from aeroforge.service import AeroForgeService

POSIX = os.name != "nt"


@pytest.fixture(autouse=True)
def _fresh_agent_context(monkeypatch):
    """A fresh agent-context latch per test (the latch is process-wide once set)."""
    from aeroforge.project import authority

    monkeypatch.setattr(authority, "_STATE", authority._new_state())


@pytest.fixture
def svc(tmp_path):
    s = AeroForgeService(tmp_path / "home", plugins=TP.plugins())
    s.create_project("Demo", model=TP.model_dict(), template="toy-fixed-wing",
                     by=s.local_session("alice"))
    return s


@pytest.fixture
def fakes(tmp_path):
    return Fakes(tmp_path / "fakes")


def _launches(fakes: Fakes, cli: str) -> list[dict]:
    return [r for r in fakes.log() if r.get("cli") == cli
            and not {"--version", "--help", "-h"} & set(r.get("argv") or [])
            and (r.get("argv") or [])[:2] not in (["auth", "status"], ["login", "status"])]


# ------------------------------------------------------------------------------------- A1
ORDER = ["claude", "codex", "opencode", "antigravity", "gemini"]


def test_a1_preference_order_is_fixed(svc, tmp_path, monkeypatch):
    """Design "Automatic choice": claude → codex → opencode → antigravity → gemini → custom."""
    assert list(PREFERENCE_ORDER) == [*ORDER, "custom"]
    for i, first in enumerate(ORDER):
        f = Fakes(tmp_path / f"order{i}")
        f.install(*[CLI_NAMES[p] for p in ORDER[i:]])
        a = make_assistant(svc, f)
        if "antigravity" in ORDER[i:]:
            consent(a, "antigravity")
        assert a.status()["provider"] == first, (first, a.status()["message"])
    # nothing installed, a custom endpoint configured: custom is chosen last
    f = Fakes(tmp_path / "order-custom")
    monkeypatch.setenv("AF_CAMPAIGN_KEY", "k")  # read from the server's own environment
    a = make_assistant(svc, f)
    a.update_settings({"custom": {"base_url": "http://127.0.0.1:9/v1", "model": "m",
                                  "api_key_env": "AF_CAMPAIGN_KEY"}}, by=svc.local_session())
    assert a.status()["provider"] == "custom"


def test_a1_the_users_choice_wins_only_while_usable(svc, fakes):
    fakes.install("claude", "codex")
    a = make_assistant(svc, fakes)
    a.update_settings({"provider": "codex"}, by=svc.local_session())
    assert a.status()["provider"] == "codex"
    a.update_settings({"providers": {"codex": {"enabled": False}}}, by=svc.local_session())
    assert a.status()["provider"] == "claude"


# ------------------------------------------------------------------------------------- A2
def test_a2_quiet_line_when_nothing_is_found(svc, fakes):
    st = make_assistant(svc, fakes).status()
    assert st["provider"] is None and st["available"] is False
    assert st["message"] == ("No AI agent found. Install Codex, Claude Code, Antigravity or "
                             "OpenCode, or set a custom endpoint.")
    assert NOT_CONNECTED == st["message"]


@pytest.mark.parametrize("case", ["switched-off", "consent", "too-old", "signed-out"])
def test_a2_found_but_unusable_never_says_not_found(svc, fakes, case):
    if case == "switched-off":
        fakes.install("codex")
        a = make_assistant(svc, fakes)
        a.update_settings({"providers": {"codex": {"enabled": False}}}, by=svc.local_session())
        want = "Codex"
    elif case == "consent":
        fakes.install("agy")
        a = make_assistant(svc, fakes)
        want = "consent"
    elif case == "too-old":
        fakes.install("codex")
        fakes.script({"steps": [{"text": "x"}], "version": "0.100.0"})
        a = make_assistant(svc, fakes)
        want = "Codex"
    else:
        fakes.install("claude")
        fakes.script({"steps": [{"text": "x"}], "auth": False})
        a = make_assistant(svc, fakes)
        want = "claude auth login"
    st = a.status()
    assert st["provider"] is None
    assert st["message"].startswith("No AI agent is ready. "), st["message"]
    assert "not found" not in st["message"].lower()
    assert want in st["message"], st["message"]


# ------------------------------------------------------------------------------------- A3
def test_a3_the_server_probes_nothing_at_start(svc, fakes, monkeypatch):
    """Design: "Nothing is probed when the server starts; opening the panel probes"."""
    from aeroforge.server.app import create_app

    fakes.install("claude")
    monkeypatch.setenv("AEROFORGE_AGENT_PATH", str(fakes.bin))
    monkeypatch.setenv("FAKE_AGENT_LOG", str(fakes.log_file))
    monkeypatch.setenv("FAKE_AGENT_SCRIPT", str(fakes.script_file))
    create_app(svc, session=svc.local_session("alice"))
    time.sleep(1.0)  # a background detection thread would have probed by now
    assert fakes.log() == []


# ---------------------------------------------------------------------- A4, A5, A7 (variant)
_MAIN_LOG = ("    log(cli=name, argv=argv, env_keys=sorted(os.environ), cwd=os.getcwd(),\n"
             "        agent_context=os.environ.get(\"AEROFORGE_AGENT_CONTEXT\"))\n")
_BRIDGE_LOG = "                log(observed_bridge_token=json.load(f)[\"token\"])\n"


def _variant(fakes: Fakes, tmp_path: Path, cli: str) -> None:
    """A copy of the shared fake that also logs its environment values for AEROFORGE_*/CLAUDE*
    keys, its working folder's listing, and the bridge file's and folder's modes."""
    src = (FAKE / "fake_agent.py").read_text(encoding="utf-8")
    assert src.count(_MAIN_LOG) == 1 and src.count(_BRIDGE_LOG) == 1
    src = src.replace(_MAIN_LOG, _MAIN_LOG + (
        "    log(campaign_env={k: v for k, v in os.environ.items()"
        " if k.startswith(('AEROFORGE', 'CLAUDE'))}, campaign_cwd_listing=os.listdir('.'),"
        " campaign_cwd=os.getcwd())\n"))
    src = src.replace(_BRIDGE_LOG, _BRIDGE_LOG + (
        "                log(campaign_bridge_mode=os.stat(bridge).st_mode & 0o777,"
        " campaign_bridge_dir_mode=os.stat(os.path.dirname(bridge)).st_mode & 0o777,"
        " campaign_bridge=bridge)\n"))
    vdir = tmp_path / "variant"
    vdir.mkdir(exist_ok=True)
    (vdir / "fake_agent.py").write_text(src, encoding="utf-8")
    write_fake(fakes.bin / cli, f"import sys\nsys.path.insert(0, {str(vdir)!r})\n"
                                f"import fake_agent\nfake_agent.main({cli!r})\n")


HOST_CLAUDE = {"CLAUDECODE": "1", "CLAUDE_CODE_ENTRYPOINT": "cli",
               "CLAUDE_CODE_SESSION_ID": "host-session"}


@pytest.mark.parametrize("pid", ["claude", "codex", "gemini"])
def test_a4_a5_agent_env_and_working_folder(svc, fakes, tmp_path, pid):
    """Design "Identity" / "Working directory": the agent gets AEROFORGE_AGENT_CONTEXT=1 and no
    other AEROFORGE_* variable (claude: host-session CLAUDE_* removed); each turn runs in an
    empty temporary folder that is deleted afterwards."""
    cli = CLI_NAMES[pid]
    _variant(fakes, tmp_path, cli)
    fakes.script({"steps": [{"call": "list_projects", "args": {}}, {"text": "ok"}]})
    env = {**fakes.env, "AEROFORGE_TOKEN": "leak-me", "AEROFORGE_SECRET_X": "leak-me",
           **HOST_CLAUDE}
    a = Assistant(svc, env=env, detect_on_start=False)
    cwds = []
    for _ in range(2):
        ev = run_chat(a, provider=pid)
        assert done(ev)["ok"], errors(ev)
        rec = [r for r in fakes.log() if "campaign_env" in r and r.get("campaign_cwd")
               and r["campaign_cwd"] not in cwds][-1]
        assert rec["campaign_env"].get("AEROFORGE_AGENT_CONTEXT") == "1"
        assert {k for k in rec["campaign_env"] if k.startswith("AEROFORGE")} == {
            "AEROFORGE_AGENT_CONTEXT"}, rec["campaign_env"]
        if pid == "claude":
            assert not set(HOST_CLAUDE) & set(rec["campaign_env"])
        assert rec["campaign_cwd_listing"] == []
        cwds.append(rec["campaign_cwd"])
    assert cwds[0] != cwds[1]
    for c in cwds:
        assert not Path(c).exists(), c


@pytest.mark.skipif(not POSIX, reason="POSIX modes")
def test_a7_bridge_token_file_is_private_and_only_its_path_is_on_argv(svc, fakes, tmp_path):
    _variant(fakes, tmp_path, "claude")
    fakes.script({"steps": [{"call": "list_projects", "args": {}}, {"text": "ok"}]})
    a = make_assistant(svc, fakes)
    ev = run_chat(a, provider="claude")
    assert done(ev)["ok"], errors(ev)
    rec = next(r for r in fakes.log() if "campaign_bridge_mode" in r)
    assert rec["campaign_bridge_mode"] == 0o600
    assert rec["campaign_bridge_dir_mode"] == 0o700
    token = next(r["observed_bridge_token"] for r in fakes.log() if "observed_bridge_token" in r)
    for r in fakes.log():
        assert token not in json.dumps(r.get("argv") or [])
    assert not Path(rec["campaign_bridge"]).exists()  # removed with the turn


# ------------------------------------------------------------------------------------- A6
def test_a6_bridge_token_is_32_random_bytes_compared_in_constant_time():
    """Design: "the per-turn token (32 random bytes, constant-time compare …)". Checked on the
    bridge module's source: the token comes from ``secrets`` with 32 bytes and is compared with
    ``hmac.compare_digest``/``secrets.compare_digest``, never ``==``."""
    tree = ast.parse(Path(bridge_mod.__file__).read_text(encoding="utf-8"))
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
             and isinstance(n.func, ast.Attribute)]
    gens = [c for c in calls if isinstance(c.func.value, ast.Name) and c.func.value.id == "secrets"
            and c.func.attr in ("token_bytes", "token_hex", "token_urlsafe")]
    assert gens and all(len(c.args) == 1 and isinstance(c.args[0], ast.Constant)
                        and c.args[0].value >= 32 for c in gens), ast.dump(gens[0]) if gens else gens
    assert any(c.func.attr == "compare_digest" for c in calls)


def _raw_http(port: int, data: bytes) -> bytes:
    with socket.create_connection(("127.0.0.1", port), timeout=10) as s:
        s.sendall(data)
        out = b""
        while True:
            try:
                chunk = s.recv(65536)
            except (TimeoutError, ConnectionResetError):
                break
            if not chunk:
                break
            out += chunk
    return out


def test_a6_bridge_refuses_transfer_encoding_with_400_and_closes(svc):
    b = bridge_mod.ToolBridge()
    try:
        port, token = _bridge_endpoint(b, svc)
        body = b'{"jsonrpc":"2.0","id":1,"method":"tools/list","params":{}}'
        chunked = (f"POST / HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n"
                   f"Authorization: Bearer {token}\r\nContent-Type: application/json\r\n"
                   "Transfer-Encoding: chunked\r\n\r\n").encode()
        chunked += f"{len(body):x}\r\n".encode() + body + b"\r\n0\r\n\r\n"
        # a second request pipelined after the first: a closed connection never answers it
        second = (f"POST / HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nAuthorization: Bearer {token}"
                  f"\r\nContent-Length: {len(body)}\r\n\r\n").encode() + body
        out = _raw_http(port, chunked + second)
        assert out.startswith(b"HTTP/1.1 400") or out.startswith(b"HTTP/1.0 400"), out[:200]
        assert out.count(b"HTTP/1.") == 1, out
    finally:
        b.close()


def _bridge_endpoint(b, svc):
    """Start the bridge and register a turn; returns (port, token)."""
    token, _revoke = b.register(object())  # the refusal comes before any gateway is used
    port = int(b.url.rsplit(":", 1)[1])
    return port, token


# ------------------------------------------------------------------------------------- A16
def test_a16_cursor_agent_is_detected_but_never_run(svc, fakes, tmp_path):
    marker = tmp_path / "cursor-ran.jsonl"
    write_fake(fakes.bin / "cursor-agent",
               "import json, sys\n"
               f"open({str(marker)!r}, 'a').write(json.dumps(sys.argv[1:]) + '\\n')\n"
               "print('2026.12.01-abc')\n")
    a = make_assistant(svc, fakes)
    st = next(p for p in a.status()["providers"] if p["id"] == "cursor")
    assert st["found"] is True and st["turns_supported"] is False
    assert a.status()["provider"] is None
    ev = run_chat(a, provider="cursor")
    assert not done(ev)["ok"]
    runs = [json.loads(x) for x in marker.read_text().splitlines()] if marker.exists() else []
    assert all(r[:1] in (["--version"], ["--help"], ["-v"]) for r in runs), runs


# ------------------------------------------------------------------------------------- A18
def test_a18_run_limit_refuses_with_limit_reached_and_stops_the_turn(svc, fakes):
    """Agent mode 4: a call over a limit is refused with ``limit_reached`` and the turn stops."""
    fakes.install("claude")
    fakes.script({"steps": [
        {"call": "run_analyses", "args": {"project": "demo"}},
        {"call": "run_analyses", "args": {"project": "demo"}},
        {"text": "after the limit"}]})
    a = make_assistant(svc, fakes)
    a.update_settings({"limits": {"max_runs": 1}}, by=svc.local_session())
    ev = run_chat(a, provider="claude", project="demo")
    from aeroforge.ai.session import LimitReachedError

    assert not done(ev)["ok"]
    # the refused call is answered with the typed error limit_reached (to the agent); the
    # stream shows a "limit" event and ends the turn with reason "limit"
    assert LimitReachedError.code == "limit_reached"
    assert [e["message"] for e in ev if e["type"] == "limit"] == ["run limit reached (1)"]
    assert errors(ev) and errors(ev)[-1]["reason"] == "limit"
    assert len(svc.list_runs("demo")) == 1
    assert "after the limit" not in "".join(e.get("text", "") for e in ev if e["type"] == "text")


# ------------------------------------------------------------------------------------- A22
def test_a22_every_ai_module_logs_through_the_filtered_logger():
    """Security notes: everything logged through ``aeroforge.ai`` passes PrintableLogFilter on
    the logger itself. A filter on a logger does not apply to records of its child loggers, so
    every module must log on ``aeroforge.ai`` exactly."""
    import logging

    import aeroforge.ai as ai_pkg

    root = Path(ai_pkg.__file__).parent
    names = set()
    for f in root.rglob("*.py"):
        for n in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if isinstance(n, ast.Call) and getattr(n.func, "attr", None) == "getLogger":
                arg = n.args[0] if n.args else None
                names.add(arg.value if isinstance(arg, ast.Constant) else ast.dump(arg))
    assert names == {"aeroforge.ai"}, names
    lg = logging.getLogger("aeroforge.ai")
    seen: list[str] = []

    class _H(logging.Handler):
        def emit(self, record):
            seen.append(record.getMessage())

    h = _H()
    lg.addHandler(h)
    old = lg.level
    lg.setLevel(logging.DEBUG)
    try:
        lg.warning("agent said %s", "\x1b]0;owned\x07\x1b[2J\r\nFAKE LINE")
    finally:
        lg.removeHandler(h)
        lg.setLevel(old)
    assert seen and all("\x1b" not in m and "\x07" not in m and "\r" not in m for m in seen), seen


# ------------------------------------------------------------------------------------- A8
@pytest.mark.parametrize("outcome", ["completed", "stopped", "no-provider"])
def test_a8_done_always_carries_ai_hypothesis(svc, fakes, outcome):
    """Design "Streaming": ``done.provenance`` is always ``ai_hypothesis`` (also for a turn that
    ends without a result: the text streamed before it is agent output)."""
    if outcome != "no-provider":
        fakes.install("claude")
    if outcome == "stopped":
        fakes.script({"steps": [{"text": "partial"}, {"foreign": True}]})
    ev = run_chat(make_assistant(svc, fakes))
    assert done(ev)["ok"] is (outcome == "completed")
    assert done(ev)["provenance"] == "ai_hypothesis"


if __name__ == "__main__":  # pragma: no cover
    sys.exit(pytest.main([__file__, "-q"]))
