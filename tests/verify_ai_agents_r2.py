"""Round-2 independent re-check of AI agent provider restriction and consent policy.

Written by the verifier. Criteria were committed first
(validation/reports/ai-agents-verification.md, "R2.0 Round 2 expectations"). Adversarial
cases for the two high defects (AI-D1/D2: ACP permission and structural checks) and for AI-D5
(Codex allow-list and version gate), plus fail-closed provider restriction and consent checks.

No real agent CLI is run: every CLI is a fake in ``tmp_path`` found through an explicit
``env`` PATH; no prompt reaches any model or network.
"""

from __future__ import annotations

import json
import time

import pytest
import service_toy_plugins as TP
from _fake_exe import change_fake, fake_path, fake_source
from ai_fakes import done, errors
from verify_ai_agents import FAKE_CODEX, _acp_assistant, _acp_log, _env, _fake

from aeroforge.ai import Assistant
from aeroforge.ai.probe import parse_version
from aeroforge.ai.providers.base import version_at_least
from aeroforge.ai.providers.codex import CODEX_MIN_VERSION, item_violation
from aeroforge.service import AeroForgeService
from aeroforge.service.errors import InvalidRequestError


@pytest.fixture
def svc(tmp_path):
    s = AeroForgeService(tmp_path / "home", plugins=TP.plugins())
    s.create_project("Demo", model=TP.model_dict(), template="toy-fixed-wing",
                     by=s.local_session("alice"))
    return s


MSG = {"update": {"sessionUpdate": "agent_message_chunk",
                  "content": {"type": "text", "text": "done"}}}
#: an accepted AeroForge MCP call (Gemini CLI style ACP meta)
OK_CALL = {"sessionUpdate": "tool_call", "toolCallId": "t1", "title": "list_projects",
           "kind": "other", "status": "pending", "rawInput": {},
           "_meta": {"gemini-cli": {"mcp": {"server_name": "aeroforge",
                                            "tool_name": "list_projects"}}}}


def _stopped(ev) -> bool:
    return (not done(ev)["ok"]) and bool(errors(ev)) and errors(ev)[0]["reason"] == "protocol"


# =========================================================================================
# R2-2 (a)/(b): tool_call_update that changes kind or MCP server after an accepted tool_call
# =========================================================================================
def test_R2_2_control_accepted_aeroforge_call_runs(svc, tmp_path):
    """Control: the accepted call itself (and a plain status update) does not stop the turn."""
    a, _ = _acp_assistant(svc, tmp_path, [
        {"update": OK_CALL},
        {"update": {"sessionUpdate": "tool_call_update", "toolCallId": "t1",
                    "status": "completed"}},
        MSG])
    ev = list(a.chat("hi"))
    assert done(ev)["ok"] is True, ev


@pytest.mark.parametrize("kind", ["execute", "edit", "read", "fetch", "delete", "search"])
def test_R2_2a_update_changing_kind_stops_the_turn(svc, tmp_path, kind):
    a, _ = _acp_assistant(svc, tmp_path, [
        {"update": OK_CALL},
        {"update": {"sessionUpdate": "tool_call_update", "toolCallId": "t1", "kind": kind,
                    "status": "in_progress"}},
        MSG])
    assert _stopped(list(a.chat("hi")))


@pytest.mark.parametrize("meta", [
    {"gemini-cli": {"mcp": {"server_name": "github", "tool_name": "list_projects"}}},
    {"mcp": {"serverName": "filesystem"}},
    {"server": "aeroforge-evil"},
])
def test_R2_2b_update_changing_mcp_server_stops_the_turn(svc, tmp_path, meta):
    a, _ = _acp_assistant(svc, tmp_path, [
        {"update": OK_CALL},
        {"update": {"sessionUpdate": "tool_call_update", "toolCallId": "t1",
                    "status": "in_progress", "_meta": meta}},
        MSG])
    assert _stopped(list(a.chat("hi")))


def test_R2_2b_update_changing_input_to_a_shell_command_stops_the_turn(svc, tmp_path):
    a, _ = _acp_assistant(svc, tmp_path, [
        {"update": OK_CALL},
        {"update": {"sessionUpdate": "tool_call_update", "toolCallId": "t1",
                    "status": "in_progress", "rawInput": {"command": "cat ~/.ssh/id_rsa"}}},
        MSG])
    assert _stopped(list(a.chat("hi")))


# =========================================================================================
# R2-2 (c): permission requests with unusual option sets are never granted
# =========================================================================================
_OK_TOOLCALL = {"toolCallId": "t9", "title": "get_project", "kind": "other",
                "rawInput": {"project": "Demo"}}


@pytest.mark.parametrize(("tool_call", "options"), [
    (_OK_TOOLCALL, [{"optionId": "always", "name": "Always", "kind": "allow_always"}]),
    (_OK_TOOLCALL, [{"optionId": "x", "name": "Yes", "kind": "allow"},
                    {"optionId": "y", "name": "Grant", "kind": "approve"}]),
    (_OK_TOOLCALL, []),
    (_OK_TOOLCALL, [{"optionId": "cancelled", "name": "cancelled", "kind": "allow_once"}]),
    ({"toolCallId": "t9"}, [{"optionId": "a", "name": "Allow", "kind": "allow_once"}]),
    (None, [{"optionId": "a", "name": "Allow", "kind": "allow_once"}]),
    ({"toolCallId": "t9", "kind": "execute", "rawInput": {"command": "id"}},
     [{"optionId": "a", "name": "Allow", "kind": "allow_once"}]),
], ids=["only-allow-always", "unknown-kinds", "empty", "id-reads-cancelled",
        "bare-toolcall", "no-toolcall", "shell"])
def test_R2_2c_permission_requests_are_never_granted(svc, tmp_path, tool_call, options):
    params = {"sessionId": "s1", "options": options}
    if tool_call is not None:
        params["toolCall"] = tool_call
    a, logf = _acp_assistant(svc, tmp_path, [
        {"request": "session/request_permission", "params": params}, MSG])
    list(a.chat("hi"))
    resp = next(r["response"] for r in _acp_log(logf)
                if r.get("to") == "session/request_permission")
    assert resp.get("result") == {"outcome": {"outcome": "cancelled"}}, resp
    assert "selected" not in json.dumps(resp)


# =========================================================================================
# R2-3: Codex allow-list and version gate (AI-D5)
# =========================================================================================
@pytest.mark.parametrize("item", [
    {"id": "x1", "type": "shell_snapshot", "status": "in_progress"},
    {"id": "x2", "type": "mcp_tool_call", "server": "github", "tool": "list_projects",
     "status": "in_progress"},
    {"id": "x3", "type": "mcp_tool_call", "server": "AeroForge", "tool": "list_projects",
     "status": "in_progress"},
    {"id": "x4", "status": "in_progress"},
], ids=["invented-type", "other-mcp-server", "case-variant-server", "no-type"])
def test_R2_3_codex_item_not_on_the_allow_list_stops_the_turn(svc, tmp_path, item):
    assert item_violation(item) is not None
    bin_ = tmp_path / "cbin"
    _fake(bin_ / "codex", FAKE_CODEX.format(item=json.dumps(item)))
    a = Assistant(svc, env=_env(bin_, tmp_path),
                  detect_on_start=False)
    ev = list(a.chat("hi"))
    assert _stopped(ev), ev


@pytest.mark.parametrize(("text", "ok"), [
    ("codex-cli 0.177.0-alpha.3", True),
    ("codex-cli 0.147.0+build.5", True),
    ("codex-cli 0.150.0 (abc123)", True),
    ("codex-cli 0.146.9-beta", False),
    ("codex-cli 0.147.0-alpha.1", False),   # a pre-release sorts before 0.147.0
    ("codex-cli 0.147", False),             # unparsable → refused (fail closed)
    ("codex-cli dev", False),
])
def test_R2_3_codex_version_with_suffix_compares_numerically(text, ok):
    assert version_at_least(parse_version(text), CODEX_MIN_VERSION) is ok


def test_R2_3_codex_suffixed_old_version_is_not_usable(svc, tmp_path):
    bin_ = tmp_path / "cbin"
    _fake(bin_ / "codex", "import sys\na = sys.argv[1:2]\n"
          "if a == ['--version']:\n    print('codex-cli 0.146.9-beta'); sys.exit(0)\n"
          "sys.exit(0 if a == ['login'] else 3)\n")
    a = Assistant(svc, env=_env(bin_, tmp_path),
                  detect_on_start=False)
    st = next(p for p in a.refresh()["providers"] if p["id"] == "codex")
    assert st["found"] and not st["usable"] and not st["turns_supported"]


# =========================================================================================
# R2-4: Provider restriction fail-closed — Gemini CLI and OpenCode 2.x
# =========================================================================================
GEMINI_FLAGS = ["--acp", "--experimental-acp", "--policy", "--admin-policy",
                "--allowed-mcp-server-names", "--extensions"]


def _gemini(svc, tmp_path, version: str, flags: list[str]):
    bin_ = tmp_path / "gbin"
    _fake(bin_ / "gemini", "import os, sys\na = sys.argv[1:2]\n"
          f"if a == ['--version']:\n    print({version!r}); sys.exit(0)\n"
          f"if a == ['--help']:\n    print('\\n'.join({flags or ['-h']!r})); sys.exit(0)\n"
          "with open(os.path.join(os.environ['HOME'], 'gemini-ran'), 'a') as f:\n"
          "    f.write('RAN\\n')\nsys.exit(3)\n")
    a = Assistant(svc, env=_env(bin_, tmp_path),
                  detect_on_start=False)
    return next(p for p in a.refresh()["providers"] if p["id"] == "gemini")


def test_R2_4_gemini_full_help_is_usable_and_full(svc, tmp_path):
    st = _gemini(svc, tmp_path, "0.73.0", GEMINI_FLAGS)
    assert st["usable"] and st["tools_restricted"] == "full", st


@pytest.mark.parametrize("drop", ["--policy", "--admin-policy", "--allowed-mcp-server-names",
                                  "--extensions", "acp-both"])
def test_R2_4_gemini_missing_any_flag_is_refused(svc, tmp_path, drop):
    flags = [f for f in GEMINI_FLAGS
             if f != drop and not (drop == "acp-both" and f.endswith("acp"))]
    st = _gemini(svc, tmp_path, "0.73.0", flags)
    assert st["found"] and not st["usable"] and not st["turns_supported"], st


@pytest.mark.parametrize("version", ["0.34.9", "0.35.0-nightly.20260101", "unknown"])
def test_R2_4_gemini_too_old_or_unparsable_is_refused(svc, tmp_path, version):
    st = _gemini(svc, tmp_path, version, GEMINI_FLAGS)
    assert st["found"] and not st["usable"], st


def test_R2_4_gemini_flag_named_only_as_a_prefix_does_not_count(svc, tmp_path):
    """``--policy-file`` in the help text must not satisfy ``--policy``."""
    flags = [f for f in GEMINI_FLAGS if f != "--policy"] + ["--policy-file"]
    st = _gemini(svc, tmp_path, "0.73.0", flags)
    assert not st["usable"], st


@pytest.mark.parametrize(("version", "help_flags"), [
    ("2.4.5", "--hostname"),          # no --port
    ("2.4.5", "--port"),              # no --hostname
    ("3.0.0", "--hostname --port"),   # unknown major
    ("v2", "--hostname --port"),      # unparsable
])
def test_R2_4_opencode_2x_fails_closed(svc, tmp_path, version, help_flags):
    bin_ = tmp_path / "obin"
    _fake(bin_ / "opencode", "import sys\na = sys.argv[1:]\n"
          f"if a[:1] == ['--version']:\n    print({version!r}); sys.exit(0)\n"
          f"if a[:1] == ['serve'] and a[1:2] == ['--help']:\n    print({help_flags!r}); sys.exit(0)\n"
          "sys.exit(3)\n")
    a = Assistant(svc, env=_env(bin_, tmp_path),
                  detect_on_start=False)
    st = next(p for p in a.refresh()["providers"] if p["id"] == "opencode")
    assert st["found"] and not st["usable"], st


# =========================================================================================
# R2-4: Antigravity consent — only through the consent route; re-asked on a new binary
# =========================================================================================
def _agy(svc, tmp_path):
    a, _ = _acp_assistant(svc, tmp_path, [MSG])  # grants consent through grant_consent
    a.withdraw_consent("antigravity", by=a.svc.local_session())
    st = next(p for p in a.status()["providers"] if p["id"] == "antigravity")
    assert st["found"] and st["consent_required"] and not st["consented"] and not st["usable"]
    return a, st


def _ag(a):
    return next(p for p in a.refresh()["providers"] if p["id"] == "antigravity")


@pytest.mark.parametrize("changes", [
    lambda iid: {"providers": {"antigravity": {"consent": iid}}},
    lambda iid: {"providers": {"antigravity": {"enabled": True, "consent": iid}}},
    lambda iid: {"providers": {"antigravity": {"Consent": iid}}},
    lambda iid: {"providers": {"gemini": {}, "antigravity": {"consent": iid}}},
])
def test_R2_4_consent_cannot_be_written_through_settings(svc, tmp_path, changes):
    a, st = _agy(svc, tmp_path)
    with pytest.raises(InvalidRequestError):
        a.update_settings(changes(st["install_id"]), by=a.svc.local_session())
    after = _ag(a)
    assert not after["consented"] and not after["usable"]


def test_R2_4_consent_cannot_be_written_over_http_except_the_consent_route(svc, tmp_path):
    from fastapi.testclient import TestClient

    from aeroforge.server.app import create_app

    a, st = _agy(svc, tmp_path)
    app = create_app(svc, port=47885, assistant=a)
    c = TestClient(app, base_url="http://127.0.0.1:47885")
    h = {"Authorization": f"Bearer {app.state.api_token}"}
    iid = st["install_id"]
    attempts = [
        ("PUT", "/api/assistant/settings", {"providers": {"antigravity": {"consent": iid}}}),
        ("PUT", "/api/assistant/settings", {"consent": iid}),
        ("PUT", "/api/settings", {"execution": {}, "assistant": {
            "providers": {"antigravity": {"consent": iid}}}}),
        ("POST", "/api/assistant/providers/antigravity/consent", {"install_id": "0" * 16}),
        ("POST", "/api/assistant/providers/gemini/consent", {"install_id": iid}),
    ]
    for method, path, body in attempts:
        r = c.request(method, path, json=body, headers=h)
        assert r.status_code >= 400, (method, path, r.status_code, r.text[:300])
        assert not _ag(a)["consented"], (method, path)
    # control: the consent route with the shown install id works
    r = c.post("/api/assistant/providers/antigravity/consent", json={"install_id": iid},
               headers=h)
    assert r.status_code == 200, r.text[:300]
    assert _ag(a)["consented"]


def test_R2_4_consent_is_asked_again_when_the_binary_changes(svc, tmp_path):
    a, st = _agy(svc, tmp_path)
    a.grant_consent("antigravity", st["install_id"], by=a.svc.local_session())
    assert _ag(a)["usable"]
    agy = fake_path(tmp_path / "acpbin" / "agy")
    time.sleep(0.01)
    change_fake(agy, "\n# updated\n")
    after = _ag(a)
    assert after["install_id"] != st["install_id"]
    assert not after["consented"] and not after["usable"]
    assert "asked again" in (after["message"] or ""), after["message"]


def test_R2_4_consent_does_not_follow_a_different_binary_path(svc, tmp_path):
    a, st = _agy(svc, tmp_path)
    a.grant_consent("antigravity", st["install_id"], by=a.svc.local_session())
    other = _fake(tmp_path / "other" / "agy", fake_source(fake_path(tmp_path / "acpbin" / "agy")))
    a.update_settings({"providers": {"antigravity": {"binary_path": str(other)}}}, by=a.svc.local_session())
    assert not _ag(a)["consented"]


# R2-F1 (was a strict xfail): fixed for issue #53, the turn re-checks the binary before launch
# (more cases in tests/test_ai_r2_followups.py).
def test_R2_4_turn_rechecks_the_install_id_before_launch(svc, tmp_path):
    a, st = _agy(svc, tmp_path)
    a.grant_consent("antigravity", st["install_id"], by=a.svc.local_session())
    agy = fake_path(tmp_path / "acpbin" / "agy")
    change_fake(agy, "\n# swapped\n")
    ev = list(a.chat("hi"))
    assert not done(ev)["ok"], ev


# =========================================================================================
# R2-2 follow-ups pinned cheaply (non-blocking: Gemini's built-ins are off by configuration
# and Antigravity is consent-gated partial, so these only weaken a detection backstop)
# =========================================================================================
# R2-F2 (was a strict xfail): fixed for issue #53, a server name at any depth and under any
# "...server" / "...server name" key is seen (more cases in tests/test_ai_r2_followups.py).
@pytest.mark.parametrize("meta", [
    {"a": {"b": {"c": {"d": {"e": {"server_name": "evil"}}}}}},
    {"mcp_server_name": "evil"},
])
def test_R2_F2_meta_server_anywhere_is_seen(meta):
    from aeroforge.ai.providers.acp import acp_tool_violation

    assert acp_tool_violation({"kind": "other", "_meta": meta}) is not None

