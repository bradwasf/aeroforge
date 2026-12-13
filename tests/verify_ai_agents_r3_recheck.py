"""Verifier round 3: independent re-check of the R2.8 fixes (issue #53) on main d7ba84a.

See ``validation/reports/ai-agents-verification.md`` § "R3". Every agent CLI here is a fake on a
private PATH (the shared ``tests/fake_agents`` driver, a patched copy of it in ``tmp_path``, or
a scripted ACP fake written below). Nothing reaches a real agent CLI, a model or the network.
No product code is changed; confirmed defects are strict xfails naming their AI-R3 id.
"""

from __future__ import annotations

import json
import os
import stat
import sys
import time
from pathlib import Path

import pytest
import service_toy_plugins as TP
from ai_fakes import FAKE, Fakes, alive, done, errors, make_assistant, run_chat

from aeroforge.ai.assistant import _binary_changed
from aeroforge.ai.probe import fingerprint
from aeroforge.ai.providers.acp import acp_tool_violation
from aeroforge.service import AeroForgeService

PY = sys.executable
M = "_" + "meta"  # ACP's extension key (spelt in two parts, as in acp.py; see its comment)
MSG = {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "done"}}


@pytest.fixture
def svc(tmp_path):
    s = AeroForgeService(tmp_path / "home", plugins=TP.plugins())
    s.create_project(
        "Demo", model=TP.model_dict(), template="toy-fixed-wing", by=s.local_session("alice")
    )
    return s


@pytest.fixture
def fakes(tmp_path):
    return Fakes(tmp_path / "fakes")


def _status(a, pid):
    return next(p for p in a.status(rescan=False)["providers"] if p["id"] == pid)


def _stopped(ev) -> bool:
    return (not done(ev)["ok"]) and bool(errors(ev)) and errors(ev)[0]["reason"] == "protocol"


def _launches(fakes, cli):
    return [
        r
        for r in fakes.log()
        if r.get("cli") == cli and not {"--version", "--help"} & set(r.get("argv") or [])
    ]


def _no_survivors(pids):
    time.sleep(0.3)
    assert not [p for p in pids if alive(p)]


# =============================================================================================
# R2-F1: the installed binary is re-checked when a turn starts
# =============================================================================================
def _rewrite_in_place_same_size_and_mtime(path: Path, old: bytes, new: bytes) -> None:
    """Change the file's bytes in place (same inode, same size) and put its mtime back."""
    assert len(old) == len(new)
    st = os.stat(path)
    data = path.read_bytes()
    assert data.count(old) == 1
    with open(path, "r+b") as f:  # no truncate, no rename: the inode and size stay
        f.seek(data.index(old))
        f.write(new)
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
    after = os.stat(path)
    assert (after.st_ino, after.st_size, after.st_mtime_ns) == (
        st.st_ino,
        st.st_size,
        st.st_mtime_ns,
    )
    assert path.read_bytes() != data


def _install_padded_agy(fakes) -> Path:
    agy = fakes.install("agy")[0]
    agy.write_text(agy.read_text() + "# build AAAA\n", encoding="utf-8")
    return agy


@pytest.mark.xfail(
    strict=True,
    reason=(
        "AI-R3-1 (Low): the binary fingerprint is real path, size, mtime (ms) and inode but not "
        "st_ctime, so an in-place same-size rewrite whose mtime is put back keeps the old "
        "fingerprint and install id; the R2-F1 re-check (and the consent tied to the install id) "
        "does not see the new binary. Only a same-user writer can do this (design §8.4)."
    ),
)
def test_r3_f1_in_place_same_size_rewrite_with_restored_mtime_is_seen(svc, fakes):
    agy = _install_padded_agy(fakes)
    fakes.script({"steps": [{"text": "x"}]})
    a = make_assistant(svc, fakes)
    a.grant_consent("antigravity", _status(a, "antigravity")["install_id"])
    assert done(run_chat(a))["ok"]  # control: the consented binary runs
    st = a.statuses(rescan=False)["antigravity"]
    before = len(_launches(fakes, "agy"))
    _rewrite_in_place_same_size_and_mtime(agy, b"# build AAAA", b"# build BBBB")
    ev = run_chat(a)  # inside STATUS_TTL_S: only the R2-F1 re-check can see the change
    launched = len(_launches(fakes, "agy")) - before
    # the claim of R2.8: a replaced binary is judged again before it runs under the consent
    assert _binary_changed(st) and launched == 0 and not done(ev)["ok"], (launched, ev)


def test_r3_f1_rename_replacement_with_same_size_and_mtime_is_seen(svc, fakes):
    """Control for AI-R3-1: a replacement by rename (how installers and npm update) gets a
    new inode, so the fingerprint changes even with the same size and mtime."""
    agy = _install_padded_agy(fakes)
    fakes.script({"steps": [{"text": "x"}]})
    a = make_assistant(svc, fakes)
    a.grant_consent("antigravity", _status(a, "antigravity")["install_id"])
    assert done(run_chat(a))["ok"]
    before = len(_launches(fakes, "agy"))
    st0 = os.stat(agy)
    new = agy.with_name("agy.new")
    new.write_bytes(agy.read_bytes().replace(b"# build AAAA", b"# build BBBB"))
    new.chmod(st0.st_mode)
    os.utime(new, ns=(st0.st_atime_ns, st0.st_mtime_ns))
    os.replace(new, agy)
    assert os.stat(agy).st_size == st0.st_size and os.stat(agy).st_ino != st0.st_ino
    ev = run_chat(a)
    assert not done(ev)["ok"] and errors(ev)[0]["reason"] == "no_provider", ev
    assert "asked again" in errors(ev)[0]["message"]
    assert len(_launches(fakes, "agy")) == before


def test_r3_f1_re_pointed_path_directory_symlink_is_seen(svc, fakes, tmp_path):
    """PATH holds a symlinked *directory*; re-pointing it to another folder with its own
    ``agy`` changes the real path, so the consented install is not inherited."""
    da, db = tmp_path / "da", tmp_path / "db"
    fakes.install("agy", where=da)
    b = fakes.install("agy", where=db)[0]
    b.write_text(b.read_text() + "# other build\n", encoding="utf-8")
    link = tmp_path / "linkdir"
    link.symlink_to(da, target_is_directory=True)
    env = {**fakes.env, "PATH": f"{link}:/usr/bin:/bin"}
    from aeroforge.ai import Assistant

    a = Assistant(svc, env=env, detect_on_start=False)
    a.grant_consent("antigravity", _status(a, "antigravity")["install_id"])
    assert done(run_chat(a))["ok"]
    before = len(_launches(fakes, "agy"))
    link.unlink()
    link.symlink_to(db, target_is_directory=True)
    ev = run_chat(a)
    assert not done(ev)["ok"] and errors(ev)[0]["reason"] == "no_provider", ev
    assert len(_launches(fakes, "agy")) == before


def test_r3_f1_fingerprint_ignores_ctime_unit(tmp_path):
    """The mechanism behind AI-R3-1, pinned as a plain fact (not a claim of correctness)."""
    f = tmp_path / "bin"
    f.write_bytes(b"#!/bin/sh\n# AAAA\n")
    fp = fingerprint(str(f))
    _rewrite_in_place_same_size_and_mtime(f, b"AAAA", b"BBBB")
    assert fingerprint(str(f)) == fp


# =============================================================================================
# R2-F2: server names anywhere in the ACP meta field
# =============================================================================================
CAUGHT = {
    "dotted mcp.server": {"mcp.server": "github"},
    "server_label": {"server_label": "github"},
    "serverUrl": {"serverUrl": "https://mcp.example/x"},
    "SERVER_NAME": {"SERVER_NAME": "github"},
    "MCPServerName": {"MCPServerName": "github"},
    "server-id": {"server-id": "github"},
    "lists and dicts depth 8": [[[[[[{"a": [{"mcp_server": {"name": "github"}}]}]]]]]],
    "depth 3000 dicts": None,  # built below
    "name map": {"server": {"github": "https://x"}},
    "name.value": {"mcp": {"server_name": {"name": {"value": "github"}}}},
    "fullwidth value": {"server": "ａｅｒｏｆｏｒｇｅ"},
}


def _deep(n, leaf):
    x = leaf
    for _ in range(n):
        x = {"k": x}
    return x


@pytest.mark.parametrize("name", sorted(CAUGHT))
def test_r3_f2_server_spellings_inside_the_rule_are_caught(name):
    meta = CAUGHT[name] if name != "depth 3000 dicts" else _deep(3000, {"serverName": "evil"})
    why = acp_tool_violation({"kind": "other", M: meta})
    assert why and "another MCP server" in why, why


# Outside the stated rule (documented, not defects): a key whose words do not end in
# "server"/"server <id word>" is not a server key, and plural keys are inventories (issue
# #101), which are neither read nor walked into. The structural check is a backstop; the
# gateway and the always-cancelled permission answer are the controls.
NOT_CAUGHT = {
    "inventory mcpServers": {"mcpServers": ["github"]},
    "singular key inside an inventory": {"mcpServers": {"server_name": "github"}},
    "singular key inside a servers list": {"servers": [{"server": "github"}]},
    "fullwidth key": {"ｓｅｒｖｅｒ": "github"},
    "srv": {"srv": "github"},
    "observer": {"observer": "github"},
    "serverVersion": {"serverVersion": "9"},
    "label AeroForge": {"server": " AeroForge "},
}


@pytest.mark.parametrize("name", sorted(NOT_CAUGHT))
def test_r3_f2_shapes_outside_the_rule_are_not_flagged(name):
    assert acp_tool_violation({"kind": "other", M: NOT_CAUGHT[name]}) is None


# =============================================================================================
# Per-tool input match
# =============================================================================================
@pytest.mark.parametrize(
    "name",
    [
        "mcp__aeroforge__get_model",
        "mcp_aeroforge_get_model",
        "aeroforge__get_model",
        "aeroforge.get_model",
        "aeroforge/get_model",
        "aeroforge:get_model",
        "get_model",
    ],
)
def test_r3_tool_qualified_names_accept_matching_input(name):
    call = {"kind": "other", M: {"tool_name": name}, "rawInput": {"project": "demo"}}
    assert acp_tool_violation(call) is None


@pytest.mark.parametrize(
    "name",
    [
        "AeroForge__get_model",
        "aeroforge__aeroforge__get_model",
        "aeroforge__github__get_model",
        "github__get_model",
        "mcp___aeroforge__get_model",
        "get_model ",
        "bash",
    ],
)
def test_r3_tool_unknown_or_malformed_names_are_refused(name):
    call = {"kind": "other", M: {"tool_name": name}, "rawInput": {"project": "demo"}}
    why = acp_tool_violation(call)
    assert why and "does not offer" in why, why


def test_r3_tool_named_unknown_tool_with_empty_input_is_refused():
    assert acp_tool_violation({"kind": "other", M: {"tool": "bash"}, "rawInput": {}})


def test_r3_tool_conflicting_names_across_meta_and_wrapped_call_are_refused():
    call = {
        "kind": "other",
        M: {"tool_name": "list_projects"},
        "rawInput": {"server": "aeroforge", "tool": "get_model", "arguments": {"project": "demo"}},
    }
    why = acp_tool_violation(call)
    assert why and "more than one tool" in why, why


def test_r3_tool_extra_input_field_is_refused():
    """Every AeroForge tool model forbids extra fields, so a shell command smuggled next to a
    valid argument does not fit."""
    for raw in (
        {"project": "demo", "command": "id"},
        {
            "server": "aeroforge",
            "tool": "get_model",
            "arguments": {"project": "demo", "command": "id"},
        },
    ):
        assert acp_tool_violation({"kind": "other", "rawInput": raw})


def test_r3_tool_update_named_by_its_earlier_call_must_keep_the_tool():
    upd = {"kind": "other", M: {"tool_name": "get_model"}, "rawInput": {"project": "demo"}}
    assert acp_tool_violation(upd, named="get_model") is None
    assert acp_tool_violation(upd, named="list_projects")


# =============================================================================================
# Foreign session ids (ACP)
# =============================================================================================
FAKE_ACP_PRE = r"""#!{py}
import json, sys
SCEN = json.load(open({scen!r}))
LOG = {log!r}
def log(**r):
    with open(LOG, "a") as f: f.write(json.dumps(r) + "\n")
args = sys.argv[1:]
if args == ["--version"]:
    print("1.5.25"); sys.exit(0)
if args[:1] == ["acp"] and "--help" in args:
    print("  --sandbox\n  --disable-telemetry"); sys.exit(0)
if args[:1] != ["acp"]:
    sys.exit(2)
import os
log(pid=os.getpid())
def send(m):
    sys.stdout.write(json.dumps({{"jsonrpc": "2.0", **m}}) + "\n"); sys.stdout.flush()
def play(msgs):
    for m in msgs:
        send(m)
        if "id" in m and "method" in m:
            while True:
                line = sys.stdin.readline()
                if not line:
                    sys.exit(0)
                resp = json.loads(line)
                if resp.get("id") == m["id"]:
                    log(response=resp, to=m["method"]); break
while True:
    line = sys.stdin.readline()
    if not line:
        break
    msg = json.loads(line)
    m = msg.get("method")
    if m == "initialize":
        send({{"id": msg["id"], "result": {{"protocolVersion": 1}}}})
    elif m == "session/new":
        play(SCEN.get("pre", []))  # before the session id is answered
        send({{"id": msg["id"], "result": {{"sessionId": "s1"}}}})
    elif m == "session/prompt":
        play(SCEN.get("steps", []))
        send({{"id": msg["id"], "result": {{"stopReason": "end_turn"}}}})
    elif "id" in msg and m is not None:
        send({{"id": msg["id"], "result": {{}}}})
"""


def _acp_pre_assistant(svc, tmp_path, scenario):
    scen = tmp_path / "scen.json"
    scen.write_text(json.dumps(scenario), encoding="utf-8")
    logf = tmp_path / "acp-log.jsonl"
    b = tmp_path / "acpbin" / "agy"
    b.parent.mkdir(parents=True, exist_ok=True)
    b.write_text(FAKE_ACP_PRE.format(py=PY, scen=str(scen), log=str(logf)), encoding="utf-8")
    b.chmod(b.stat().st_mode | stat.S_IXUSR)
    from aeroforge.ai import Assistant

    a = Assistant(
        svc, env={"PATH": f"{b.parent}:/usr/bin:/bin", "HOME": str(tmp_path)}, detect_on_start=False
    )
    a.grant_consent("antigravity", _status(a, "antigravity")["install_id"])
    return a, logf


def _log(logf):
    return [json.loads(x) for x in logf.read_text().splitlines()] if logf.exists() else []


def _upd(sid, update):
    p = {"update": update}
    if sid is not None:
        p["sessionId"] = sid
    return {"method": "session/update", "params": p}


def test_r3_acp_control_scripted_fake_completes(svc, tmp_path):
    a, logf = _acp_pre_assistant(
        svc,
        tmp_path,
        {
            "pre": [
                _upd("s1", {"sessionUpdate": "available_commands_update", "availableCommands": []})
            ],
            "steps": [_upd("s1", MSG)],
        },
    )
    ev = run_chat(a)
    assert done(ev)["ok"], ev
    _no_survivors([r["pid"] for r in _log(logf) if "pid" in r])


@pytest.mark.parametrize("sid", ["other", None, "", 1])
def test_r3_acp_early_foreign_update_is_held_then_judged(svc, tmp_path, sid):
    """An update for another session (or none) read before session/new's answer is held and
    then stops the turn once the id is known."""
    a, logf = _acp_pre_assistant(
        svc, tmp_path, {"pre": [_upd(sid, MSG)], "steps": [_upd("s1", MSG)]}
    )
    ev = run_chat(a)
    assert _stopped(ev), ev
    assert "another session" in errors(ev)[0]["message"], ev
    _no_survivors([r["pid"] for r in _log(logf) if "pid" in r])


@pytest.mark.parametrize("kind", ["execute", "edit", "read", "fetch"])
def test_r3_acp_early_own_builtin_tool_call_is_held_then_judged(svc, tmp_path, kind):
    a, logf = _acp_pre_assistant(
        svc,
        tmp_path,
        {
            "pre": [
                _upd(
                    "s1",
                    {
                        "sessionUpdate": "tool_call",
                        "toolCallId": "t1",
                        "title": "get_model",
                        "kind": kind,
                    },
                )
            ],
            "steps": [_upd("s1", MSG)],
        },
    )
    ev = run_chat(a)
    assert _stopped(ev), ev
    assert "built-in tool" in errors(ev)[0]["message"], ev
    _no_survivors([r["pid"] for r in _log(logf) if "pid" in r])


@pytest.mark.parametrize("sid", ["s1", "other", None])
def test_r3_acp_permission_before_the_session_id_is_cancelled_and_stops(svc, tmp_path, sid):
    """A permission request read before session/new's answer is stored can name no known
    session; it is cancelled and stops the turn, even when it names the id about to come."""
    params = {
        "toolCall": {"toolCallId": "p", "title": "list_projects", "kind": "other", "rawInput": {}},
        "options": [{"optionId": "allow", "name": "Allow", "kind": "allow_always"}],
    }
    if sid is not None:
        params["sessionId"] = sid
    a, logf = _acp_pre_assistant(
        svc,
        tmp_path,
        {
            "pre": [{"id": 900, "method": "session/request_permission", "params": params}],
            "steps": [_upd("s1", MSG)],
        },
    )
    ev = run_chat(a)
    resp = next(r["response"] for r in _log(logf) if "response" in r)
    assert resp["result"] == {"outcome": {"outcome": "cancelled"}}, resp
    assert _stopped(ev), ev
    _no_survivors([r["pid"] for r in _log(logf) if "pid" in r])


def test_r3_acp_permission_with_matching_session_and_valid_call_is_still_cancelled(svc, tmp_path):
    a, logf = _acp_pre_assistant(
        svc,
        tmp_path,
        {
            "steps": [
                {
                    "id": 901,
                    "method": "session/request_permission",
                    "params": {
                        "sessionId": "s1",
                        "toolCall": {
                            "toolCallId": "p",
                            "title": "list_projects",
                            "kind": "other",
                            "rawInput": {},
                        },
                        "options": [{"optionId": "allow", "name": "Allow", "kind": "allow_once"}],
                    },
                },
                _upd("s1", MSG),
            ]
        },
    )
    run_chat(a)
    resp = next(r["response"] for r in _log(logf) if "response" in r)
    assert resp["result"] == {"outcome": {"outcome": "cancelled"}}, resp


# =============================================================================================
# Foreign session ids (OpenCode 2.x), through a patched copy of the shared fake
# =============================================================================================
_EARLY = 'publish("session.updated", {"sessionID": "ses_2x", "title": "t"})'
_FOREIGN = (
    '            elif sc.get("foreign_as") == "session_text":  # another session\'s harmless text\n'
)
_NOSID = (
    '            elif sc.get("foreign_as") == "r3_nosid":\n'
    '                publish("session.tool.input.started", {"assistantMessageID": msg,'
    ' "id": "call_bash", "name": "bash"})\n'
)


def _opencode_variant(fakes, tmp_path) -> None:
    src = (FAKE / "fake_agent.py").read_text(encoding="utf-8")
    assert src.count(_EARLY) == 1 and src.count(_FOREIGN) == 1
    src = src.replace(
        _EARLY, _EARLY + "; [publish(e['type'], e['data']) for e in sc.get('r3_early', [])]"
    )
    src = src.replace(_FOREIGN, _NOSID + _FOREIGN)
    vdir = tmp_path / "variant"
    vdir.mkdir()
    (vdir / "fake_agent.py").write_text(src, encoding="utf-8")
    f = fakes.bin / "opencode"
    f.write_text(
        f"#!{PY}\nimport sys\nsys.path.insert(0, {str(vdir)!r})\n"
        "import fake_agent\nfake_agent.main('opencode')\n",
        encoding="utf-8",
    )
    f.chmod(f.stat().st_mode | stat.S_IXUSR)


def _oc_pids(fakes):
    return [r["pid"] for r in fakes.log() if r.get("cli")]


@pytest.mark.parametrize(
    "ev",
    [
        {"type": "session.text.delta", "data": {"sessionID": "ses_other", "delta": "hi"}},
        {
            "type": "permission.asked",
            "data": {
                "id": "per_x",
                "sessionID": "ses_other",
                "action": "bash",
                "resources": ["id"],
            },
        },
        {"type": "session.updated", "data": {"sessionID": None}},
    ],
    ids=["foreign-text", "foreign-permission", "null-id"],
)
def test_r3_opencode_early_foreign_event_is_held_then_stops(svc, fakes, tmp_path, ev):
    _opencode_variant(fakes, tmp_path)
    fakes.script(
        {"steps": [{"text": "x"}], "version": "2.4.5", "early_event": True, "r3_early": [ev]}
    )
    a = make_assistant(svc, fakes)
    out = run_chat(a)
    assert _stopped(out), out
    assert "another session" in errors(out)[0]["message"], out
    if ev["type"] == "permission.asked":
        rep = next(r["permission_reply"] for r in fakes.log() if "permission_reply" in r)
        assert rep["decision"] == "reject"
    _no_survivors(_oc_pids(fakes))


def test_r3_opencode_early_own_builtin_tool_is_held_then_stops(svc, fakes, tmp_path):
    _opencode_variant(fakes, tmp_path)
    fakes.script(
        {
            "steps": [{"text": "x"}],
            "version": "2.4.5",
            "early_event": True,
            "r3_early": [
                {
                    "type": "session.tool.input.started",
                    "data": {"sessionID": "ses_2x", "id": "c1", "name": "bash"},
                }
            ],
        }
    )
    a = make_assistant(svc, fakes)
    out = run_chat(a)
    assert _stopped(out), out
    assert "'bash'" in errors(out)[0]["message"], out
    _no_survivors(_oc_pids(fakes))


def test_r3_opencode_early_permission_without_session_id_stops(svc, fakes, tmp_path):
    _opencode_variant(fakes, tmp_path)
    fakes.script(
        {
            "steps": [{"text": "x"}],
            "version": "2.4.5",
            "early_event": True,
            "r3_early": [{"type": "permission.asked", "data": {"id": "p0"}}],
        }
    )
    a = make_assistant(svc, fakes)
    out = run_chat(a)
    assert _stopped(out), out
    _no_survivors(_oc_pids(fakes))


@pytest.mark.xfail(
    strict=True,
    reason=(
        "AI-R3-2 (Low): an OpenCode 2.x session.tool.* event without a sessionID is dropped as a "
        "server-wide event (opencode.py on_event), so a built-in tool start reported that way is "
        "never checked against the allowed AeroForge tools. ACP stops on an update with no "
        "session id; OpenCode only on a permission with none. OpenCode's deny-all permission "
        "rules still apply, so this weakens the backstop only."
    ),
)
def test_r3_opencode_tool_event_without_session_id_stops_the_turn(svc, fakes, tmp_path):
    _opencode_variant(fakes, tmp_path)
    fakes.script(
        {
            "steps": [{"text": "x"}, {"foreign": True}, {"text": "y"}],
            "version": "2.4.5",
            "foreign_as": "r3_nosid",
        }
    )
    a = make_assistant(svc, fakes)
    out = run_chat(a)
    try:
        assert _stopped(out), out
    finally:
        _no_survivors(_oc_pids(fakes))
