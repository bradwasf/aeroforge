"""Issue #101 (from the PR #107 review): every revision message has the 10,000-character
cap that ``propose_change`` and imports already had (#91), for agents and humans, at the
service, in the agent tools and in the HTTP schemas."""

from __future__ import annotations

import pytest
import service_toy_plugins as TP
from pydantic import ValidationError

from aeroforge.io.cli import main as cli_main
from aeroforge.server import schemas as S
from aeroforge.service import AeroForgeService, InvalidRequestError
from aeroforge.service.importing import MAX_IMPORT_MESSAGE_CHARS as CAP
from aeroforge.service.tools import AgentGateway, AgentPermissions

LONG = "x" * (CAP + 1)
EDIT = [{"op": "replace", "path": "/geometry/wings/main_wing/sections/1/chord", "value": "4 ft"}]


@pytest.fixture
def svc(tmp_path):
    return AeroForgeService(tmp_path / "home", plugins=TP.plugins())


@pytest.fixture
def me(svc):
    return svc.local_session("alice")


@pytest.fixture
def project(svc, me):
    return svc.create_project("Caps", model=TP.model_dict(), by=me)["id"]


def _refused(e: pytest.ExceptionInfo) -> None:
    assert e.value.details == {"max_chars": CAP}


def test_service_refuses_an_over_long_message_on_every_commit_path(svc, me, project):
    with pytest.raises(InvalidRequestError) as e:
        svc.create_project("Other", model=TP.model_dict(), by=me, message=LONG)
    _refused(e)
    assert not any(p["id"] == "other" for p in svc.list_projects())
    with pytest.raises(InvalidRequestError) as e:
        svc.create_revision(project, TP.model_dict(), message=LONG, by=me)
    _refused(e)
    agent = svc.agent("a")
    with pytest.raises(InvalidRequestError) as e:
        svc.agent_apply_change(project, EDIT, message=LONG, by=agent)
    _refused(e)
    with pytest.raises(InvalidRequestError) as e:
        svc.agent_commit_model(project, TP.model_dict(), message=LONG, by=agent)
    _refused(e)
    with pytest.raises(InvalidRequestError, match="empty"):
        svc.create_project("Blank", by=me, message="  ")
    assert len(svc.history(project)) == 1  # nothing was committed


def test_a_message_of_exactly_the_cap_is_accepted(svc, me, project):
    svc.create_revision(project, TP.model_dict(), message="y" * CAP, by=me)
    svc.agent_apply_change(project, EDIT, message="z" * CAP, by=svc.agent("a"))
    svc.agent_commit_model(project, TP.model_dict(), message="w" * CAP, by=svc.agent("a"))
    svc.create_project("Full", model=TP.model_dict(), by=me, message="v" * CAP)


def test_agent_tools_refuse_an_over_long_message(svc, project):
    gw = AgentGateway(svc, svc.agent("a"), AgentPermissions(tier="agent"))
    for tool, args in (("apply_change", {"project": project, "edits": EDIT}),
                       ("set_model", {"project": project, "model": TP.model_dict()}),
                       ("create_project", {"name": "Other", "model": TP.model_dict()})):
        with pytest.raises(InvalidRequestError) as e:
            gw.call(tool, {**args, "message": LONG})
        assert [(d["type"], d["loc"]) for d in e.value.details] == [
            ("string_too_long", ["message"])], tool


def test_http_schemas_refuse_an_over_long_message():
    with pytest.raises(ValidationError):
        S.ImportModel(model={}, message=LONG)
    with pytest.raises(ValidationError):
        S.CreateProject(name="p", message=LONG)
    assert S.ImportModel(model={}, message="m" * CAP).message


def test_http_routes_answer_422_for_an_over_long_message(svc, me, project):
    from api_client import api_client

    from aeroforge.server.app import create_app

    with api_client(create_app(svc, session=me)) as c:
        r = c.post("/api/projects", json={"name": "Other", "message": LONG})
        assert r.status_code == 422, r.text
        r = c.post(f"/api/projects/{project}/revisions",
                   json={"model": TP.model_dict(), "message": LONG})
        assert r.status_code == 422, r.text
    assert len(svc.history(project)) == 1


def test_cli_import_refuses_an_over_long_or_blank_message(tmp_path, capsys):
    target = tmp_path / "never-opened"
    for bad in (LONG, "   "):
        assert cli_main(["import", "nonexistent.avl", "--project", str(target),
                         "--message", bad]) == 2
        assert "--message" in capsys.readouterr().err
    assert not target.exists()
