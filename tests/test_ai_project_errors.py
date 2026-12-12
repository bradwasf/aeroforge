"""Agent write tools on a project that cannot be written or whose head is dangling or corrupt
(RW22, RW26, RW27, RW32, RW33).

Every write tool answers with a typed tool error — ``project_unwritable`` for a planted or
unusable ``.lock`` or a log that cannot be written (refused before any change: write-ahead),
``project_unreadable`` for a ``head`` that names no revision or a corrupt one — on every
route an agent uses (gateway, MCP stdio, the assistant's bridge and chat stream), never an
``internal`` error, a traceback or an HTTP 500.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import anyio
import pytest
import service_toy_plugins as TP
from ai_fakes import Fakes, done, make_assistant, run_chat
from api_client import api_client
from mcp import Client

from aeroforge.ai.bridge import ToolBridge
from aeroforge.mcp.server import build_server
from aeroforge.project import fsutil
from aeroforge.project.store import Project
from aeroforge.server.app import create_app
from aeroforge.service import AeroForgeService
from aeroforge.service.errors import ProjectUnreadableError, ProjectUnwritableError, ServiceError
from aeroforge.service.plugins import FileImporter
from aeroforge.service.tools import AgentGateway, AgentPermissions, tool_catalog

EDIT = [{"op": "replace", "path": "/mass/items/pilot/mass", "value": "81 kg"}]
AVL = Path(__file__).parent / "data" / "geometry_import" / "avl"
AVL_FILES = [{"name": n, "text": (AVL / n).read_text()}
             for n in ("trainer.avl", "trainer.mass", "af4415.dat")]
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


#: run tools queue a job: a store failure fails the job in its worker (no traceback)
RUN_TOOLS = ("run_analyses", "run_experiment", "run_optimisation")
#: a study the setup defines (and runs, for the optimisation) before the project is broken
EXPERIMENT = {"name": "mc", "mode": "random", "samples": 3, "outputs": ["planform.area"],
              "parameters": [{"uncertainty": "U-CHORD"}]}
OPTIMISATION = {"name": "min area", "objective": {"output": "planform.area"},
                "design_variables": [{"path": "/geometry/wings/main_wing/sections/1/chord",
                                      "lower": "1.0 m", "upper": "1.4 m"}],
                "max_evaluations": 50}


def _study_ids(svc) -> tuple[str, str]:
    """Ids of the setup's experiment and optimisation (read from disk: the project may be
    broken by then)."""
    root = svc.projects_dir / "demo"
    exp = next((d.name for d in sorted((root / "experiments").glob("exp-*"))), "exp-x")
    opt = next((d.name for d in sorted((root / "optimisations").glob("opt-*"))), "opt-x")
    return exp, opt


def write_calls(rev: str, svc=None) -> dict[str, dict]:
    """One valid call per write tool on project ``demo`` (create_project separately)."""
    exp, opt = _study_ids(svc) if svc is not None else ("exp-x", "opt-x")
    return {
        "define_experiment": {"project": "demo", "definition": {**EXPERIMENT, "seed": 9}},
        "define_optimisation": {"project": "demo",
                                "definition": {**OPTIMISATION, "name": "again"}},
        "propose_optimum": {"project": "demo", "optimisation": opt},
        "run_experiment": {"project": "demo", "experiment": exp, "wait_s": 30},
        "run_optimisation": {"project": "demo", "optimisation": opt, "wait_s": 30},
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
        "import_geometry": {"project": "demo", "files": AVL_FILES},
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


BREAK = {"lock": plant_lock, "dangling": dangle_head,
         "corrupt": lambda svc: corrupt_head(svc)}  # corrupt_head: round 9, below


def _setup(svc):
    """A second revision (so revert_to has somewhere to go), an experiment and a finished
    optimisation (for the study tools); returns the first revision."""
    first = svc.head_of("demo")
    gateway(svc).call("apply_change", {"project": "demo", "message": "r2", "edits": [
        {"op": "replace", "path": "/mass/items/pilot/mass", "value": "79 kg"}]})
    me = svc.local_session("alice")
    svc.define_experiment("demo", EXPERIMENT, by=me)
    opt = svc.define_optimisation("demo", OPTIMISATION, by=me)["id"]
    job = svc.run_optimisation("demo", opt, by=me, wait=True, timeout=60)
    assert job["state"] == "completed", job
    return first


@pytest.mark.parametrize("tool", [t for t in WRITE_TOOLS if t != "create_project"])
def test_write_tool_on_unusable_lock_is_project_unwritable(svc, tool):
    first = _setup(svc)
    head = svc.head_of("demo")
    plant_lock(svc)
    g = gateway(svc)
    if tool in RUN_TOOLS:
        # a run is queued and fails in its worker under the lock: a failed job, no traceback
        job = g.call(tool, write_calls(first, svc)[tool])
        assert job["state"] == "failed" and job["error"].startswith("LockFileError: ")
        assert "Traceback" not in job["error"]
        return
    with pytest.raises(ProjectUnwritableError) as ei:
        g.call(tool, write_calls(first, svc)[tool])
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
        gateway(svc).call(tool, write_calls(first, svc)[tool])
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
                                           ("dangling", "project_unreadable"),
                                           ("corrupt", "project_unreadable")])
def test_mcp_and_bridge_routes_answer_typed_errors(svc, scenario, code):
    _setup(svc)
    BREAK[scenario](svc)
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
                                                  ("dangling", "project_unreadable", 422),
                                                  ("corrupt", "project_unreadable", 422)])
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

    BREAK[scenario](svc)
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


# --- feat/web round 9: the shared store-error mapping (RW27, RW32, RW33) -----------------
def corrupt_head(svc, project="demo"):
    """The head names a revision file that is no longer a revision document (RW27)."""
    root = svc.projects_dir / project
    head = json.loads((root / "project.json").read_text())["head"]
    (root / "revisions" / f"{head}.json").write_bytes(b"{")


def _snapshot(root) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*"))
            # log.intent (#51): write-ahead bookkeeping, inert unless its line is pending; a
            # write refused before its append may leave its armed intent
            if p.is_file() and p.name not in (".lock", "log.intent")}


@pytest.mark.parametrize("tool", [t for t in WRITE_TOOLS if t != "create_project"])
def test_write_tool_on_corrupt_head_revision_is_project_unreadable(svc, tool):
    first = _setup(svc)
    corrupt_head(svc)
    with pytest.raises(ProjectUnreadableError) as ei:
        gateway(svc).call(tool, write_calls(first, svc)[tool])
    assert ei.value.code == "project_unreadable" and ei.value.status == 422
    assert "Traceback" not in ei.value.message and str(svc.projects_dir) not in ei.value.message


@pytest.mark.parametrize("tool", [t for t in WRITE_TOOLS if t != "create_project"])
def test_write_tool_whose_event_cannot_be_logged_is_project_unwritable_and_undone(
        svc, monkeypatch, tool):
    """The agent's write is logged or undone (RW32), and the gateway answers the shared
    ``project_unwritable`` code, never ``internal``."""
    from aeroforge.project import store

    first = _setup(svc)
    root = svc.projects_dir / "demo"
    before = _snapshot(root)
    call = write_calls(first, svc)[tool]

    def full(*a, **k):
        raise OSError(28, os.strerror(28))

    monkeypatch.setattr(store, "append_line", full)
    g = gateway(svc)
    if tool in RUN_TOOLS:
        job = g.call(tool, call)  # queued; the worker fails under the full log
        monkeypatch.undo()
        assert job["state"] == "failed" and "Traceback" not in job["error"]
        return
    with pytest.raises(ServiceError) as ei:
        g.call(tool, call)
    monkeypatch.undo()
    assert ei.value.code == "project_unwritable" and ei.value.status == 409, ei.value.message
    assert str(root) not in ei.value.message
    # Main merge (#18 semantics): write-ahead, no undo. The record is announced in log.head
    # before it is appended, and an announcement whose line was never appended stays (recovery
    # ignores it), so every file is byte-identical except log.head, whose verified tip is
    # unchanged (was: byte-identical including log.head, the write undone).
    after, before = dict(_snapshot(root)), dict(before)
    ha, hb = after.pop("log.head").split(), before.pop("log.head").split()
    assert after == before  # no revision, head, graph, report or log line
    assert len(hb) == 1 and ha[0] == hb[0] and len(ha) <= 2, (ha, hb)
    assert Project.open(root).recover_log() == []  # nothing for recovery to adopt
