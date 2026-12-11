"""Agent write tools on a project that cannot be written or whose head is dangling (RW22, RW26).

Every write tool answers with a typed tool error — ``project_unwritable`` for a planted or
unusable ``.lock``, ``project_unreadable`` for a ``head`` that names no revision — on every
route an agent uses (gateway, MCP stdio, the assistant's bridge and chat stream), never an
``internal`` error, a traceback or an HTTP 500.
"""

from __future__ import annotations

import json
import os

import anyio
import pytest
import service_toy_plugins as TP
from ai_fakes import Fakes, done, make_assistant, run_chat
from api_client import api_client
from mcp import Client

from aeroforge.ai.bridge import ToolBridge
from aeroforge.mcp.server import build_server
from aeroforge.project import fsutil
from aeroforge.server.app import create_app
from aeroforge.service import AeroForgeService
from aeroforge.service.errors import ProjectUnreadableError, ProjectUnwritableError, ServiceError
from aeroforge.service.plugins import FileImporter
from aeroforge.service.tools import AgentGateway, AgentPermissions, tool_catalog

EDIT = [{"op": "replace", "path": "/mass/items/pilot/mass", "value": "81 kg"}]
DANGLING = "ab" * 32


def _import_toy(svc, project_id, path, *, by, session=None):
    return svc.agent_commit_model(project_id, json.loads(path.read_text()), message="import",
                                  by=by, session=session)


@pytest.fixture
def svc(tmp_path):
    p = TP.plugins()
    p.add_importer(FileImporter("toy-geom", "geometry", (".toy",), _import_toy))
    s = AeroForgeService(tmp_path / "home", plugins=p)
    s.create_project("Demo", model=TP.model_dict(), template="toy-fixed-wing",
                     by=s.local_session("alice"))
    (s.projects_dir / "demo" / "wing.toy").write_text(json.dumps(TP.model_dict()))
    return s


def gateway(svc):
    return AgentGateway(svc, svc.agent("t"), AgentPermissions(tier="agent", run_allowlist=["*"]))


def write_calls(rev: str) -> dict[str, dict]:
    """One valid call per write tool on project ``demo`` (create_project separately)."""
    return {
        "propose_change": {"project": "demo", "message": "m", "edits": EDIT},
        "generate_report": {"project": "demo"},
        "run_analyses": {"project": "demo", "wait_s": 30},
        "apply_change": {"project": "demo", "message": "m", "edits": EDIT},
        "set_model": {"project": "demo", "message": "m", "model": TP.model_dict()},
        "set_graph": {"project": "demo", "definition": {"nodes": TP.BASE_NODES}},
        "add_analysis_node": {"project": "demo", "name": "extra", "type": "test.mass_sum"},
        "remove_analysis_node": {"project": "demo", "name": "acc"},
        "connect_nodes": {"project": "demo", "node": "loading", "role": "mass", "source": "mass"},
        "set_node_parameters": {"project": "demo", "name": "planform",
                                "settings": {"wing": "main_wing"}},
        "apply_graph_template": {"project": "demo", "template": "toy-fixed-wing"},
        "import_file": {"project": "demo", "path": "wing.toy"},
        "revert_to": {"project": "demo", "revision": rev},
    }


WRITE_TOOLS = sorted(t.name for t in tool_catalog() if not t.read_only)


def test_every_write_tool_is_covered():
    assert set(write_calls("x")) | {"create_project"} == set(WRITE_TOOLS)


def plant_lock(svc, project="demo"):
    lock = svc.projects_dir / project / ".lock"
    lock.unlink(missing_ok=True)
    lock.mkdir()  # not a regular file: open_regular refuses it -> LockFileError


def dangle_head(svc, project="demo"):
    pj = svc.projects_dir / project / "project.json"
    doc = json.loads(pj.read_text())
    doc["head"] = DANGLING
    pj.write_text(json.dumps(doc))


def _setup(svc):
    """A second revision (so revert_to has somewhere to go); returns the first."""
    first = svc.head_of("demo")
    gateway(svc).call("apply_change", {"project": "demo", "message": "r2", "edits": [
        {"op": "replace", "path": "/mass/items/pilot/mass", "value": "79 kg"}]})
    return first


@pytest.mark.parametrize("tool", [t for t in WRITE_TOOLS if t != "create_project"])
def test_write_tool_on_unusable_lock_is_project_unwritable(svc, tool):
    first = _setup(svc)
    head = svc.head_of("demo")
    plant_lock(svc)
    g = gateway(svc)
    if tool == "run_analyses":
        # a run is queued and fails in its worker under the lock: a failed job, no traceback
        job = g.call(tool, write_calls(first)[tool])
        assert job["state"] == "failed" and job["error"].startswith("LockFileError: ")
        assert "Traceback" not in job["error"]
        return
    with pytest.raises(ProjectUnwritableError) as ei:
        g.call(tool, write_calls(first)[tool])
    e = ei.value
    assert e.code == "project_unwritable" and e.status == 409
    assert ".lock is unusable" in e.message
    assert svc.head_of("demo") == head  # nothing was written


def test_create_project_with_unusable_lock_is_project_unwritable(svc, monkeypatch):
    real = fsutil.open_regular

    def refuse_new_lock(path, flags, mode=0o644):
        if os.path.basename(path) == ".lock" and "newplane" in str(path):
            raise PermissionError(13, "Permission denied")
        return real(path, flags, mode)

    monkeypatch.setattr(fsutil, "open_regular", refuse_new_lock)
    with pytest.raises(ProjectUnwritableError) as ei:
        gateway(svc).call("create_project", {"name": "New", "project_id": "newplane",
                                             "model": TP.model_dict()})
    assert "Permission denied" in ei.value.message


@pytest.mark.parametrize("tool", [t for t in WRITE_TOOLS if t != "create_project"])
def test_write_tool_on_dangling_head_is_project_unreadable(svc, tool):
    """create_project reads no existing project, so a dangling head cannot reach it."""
    first = _setup(svc)
    dangle_head(svc)
    with pytest.raises(ProjectUnreadableError) as ei:
        gateway(svc).call(tool, write_calls(first)[tool])
    assert ei.value.code == "project_unreadable" and ei.value.status == 422
    assert "head names no revision" in ei.value.message
    assert json.loads((svc.projects_dir / "demo" / "project.json").read_text())["head"] \
        == DANGLING  # an agent never repairs it; a human moves the head


def test_revision_not_found_from_the_store_is_a_typed_tool_error(svc, monkeypatch):
    """Defence in depth (RW26): a RevisionNotFoundError raised below the service is a
    ``not_found`` tool error, as the HTTP API answers it."""
    from aeroforge.project.store import RevisionNotFoundError

    def boom(*a, **kw):
        raise RevisionNotFoundError("\x1b[2J" + "f" * 64)

    monkeypatch.setattr(AeroForgeService, "agent_set_head", boom)
    with pytest.raises(ServiceError) as ei:
        gateway(svc).call("revert_to", {"project": "demo", "revision": svc.head_of("demo")})
    assert ei.value.code == "not_found" and "\x1b" not in ei.value.message


@pytest.mark.parametrize("scenario,code", [("lock", "project_unwritable"),
                                           ("dangling", "project_unreadable")])
def test_mcp_and_bridge_routes_answer_typed_errors(svc, scenario, code):
    _setup(svc)
    plant_lock(svc) if scenario == "lock" else dangle_head(svc)
    args = {"project": "demo", "message": "m", "edits": EDIT}

    out = {}

    async def main():
        async with Client(build_server(gateway(svc))) as c:
            out["r"] = await c.call_tool("apply_change", args)

    anyio.run(main)
    r = out["r"]
    assert r.is_error and r.structured_content["error"]["code"] == code

    import httpx

    bridge = ToolBridge()
    try:
        token, revoke = bridge.register(gateway(svc))
        with httpx.Client(trust_env=False) as c:
            resp = c.post(f"{bridge.url}/v1/tools/call",
                          json={"name": "apply_change", "arguments": args},
                          headers={"Authorization": f"Bearer {token}"})
        revoke()
    finally:
        bridge.close()
    body = resp.json()
    assert resp.status_code == 200 and body["ok"] is False and body["error"]["code"] == code


@pytest.mark.parametrize("scenario,code,status", [("lock", "project_unwritable", 409),
                                                  ("dangling", "project_unreadable", 422)])
def test_chat_shows_typed_errors_and_undo_answers_them(svc, tmp_path, scenario, code, status):
    fakes = Fakes(tmp_path / "fakes")
    fakes.install("claude")
    a = make_assistant(svc, fakes)
    fakes.script({"steps": [
        {"call": "apply_change", "args": {"project": "demo", "edits": EDIT, "message": "x"}},
        {"text": "done"}]})
    head = svc.head_of("demo")
    ev = run_chat(a, project="demo")
    assert done(ev)["ok"] and svc.head_of("demo") != head
    sid = ev[0]["session"]

    plant_lock(svc) if scenario == "lock" else dangle_head(svc)
    fakes.script({"steps": [
        {"call": "set_model", "args": {"project": "demo", "model": TP.model_dict(),
                                       "message": "y"}},
        {"text": "tried"}]})
    ev = run_chat(a, session_id=sid)
    assert done(ev)["ok"]
    [call] = [e for e in ev if e["type"] == "tool_call"]
    assert (call["name"], call["ok"], call["error"]) == ("set_model", False, code)
    [rec] = [r for r in fakes.log() if r.get("tool") == "set_model"]
    assert rec["result"]["error"]["code"] == code
    assert "Traceback" not in json.dumps(ev) and "internal" not in json.dumps(ev)

    app = create_app(svc, session=svc.local_session("alice"), assistant=a)
    c = api_client(app)
    r = c.post(f"/api/assistant/sessions/{sid}/undo")
    assert r.status_code == status, r.text
    assert r.json()["error"]["code"] == code
    assert [e["project"] for e in r.json()["error"]["details"]["errors"]] == ["demo"]
