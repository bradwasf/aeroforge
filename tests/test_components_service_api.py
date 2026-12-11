"""Service/MCP layer: agents may list and inspect; installing or removing needs the human."""

from __future__ import annotations

from pathlib import Path

import pytest
from components_helpers import HttpsServer, Publisher, ThrowawayCA

from aeroforge.components.service_api import (
    TOOLS,
    ConfirmationBroker,
    agent_tools,
    build_router,
    call_tool,
    request_digest,
)


@pytest.fixture(scope="module")
def ca(tmp_path_factory: pytest.TempPathFactory) -> ThrowawayCA:
    return ThrowawayCA(tmp_path_factory.mktemp("ca"))


def test_agent_tools_are_read_only() -> None:
    names = {t.name for t in agent_tools()}
    assert names == {"components_list", "components_info", "components_verify"}
    assert all(t.tier == "human" for t in TOOLS.values() if t.name not in names)


def test_agent_cannot_install_or_remove(tmp_path: Path, ca: ThrowawayCA) -> None:
    pub = Publisher(tmp_path)
    pub.add_solver()
    pub.publish(1)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "store", srv, ca)
        m.refresh()
        for name, args in [("components_install", {"id": "fakesolver"}),
                           ("components_remove", {"id": "fakesolver"}),
                           ("components_gc", {}),
                           ("components_import_bundle", {"path": "x.tar"})]:
            with pytest.raises(PermissionError, match="human"):
                call_tool(m, name, args, principal="ai_agent")
        assert m.installed() == []
        rec = call_tool(m, "components_install", {"id": "fakesolver"}, principal="human")
        assert rec["id"] == "fakesolver"
    listing = call_tool(m, "components_list", {"available": True}, principal="ai_agent")
    assert listing["installed"][0]["id"] == "fakesolver"
    assert call_tool(m, "components_verify", {}, principal="ai_agent")[0]["status"] == "ok"
    with pytest.raises(Exception, match="unknown arguments"):
        call_tool(m, "components_list", {"bogus": 1}, principal="ai_agent")


def test_http_router(tmp_path: Path, ca: ThrowawayCA) -> None:
    from fastapi import FastAPI, Header, HTTPException
    from fastapi.testclient import TestClient

    pub = Publisher(tmp_path)
    pub.add_solver()
    pub.publish(1)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "store", srv, ca)
        m.refresh()

        def require_human(x_principal: str = Header("ai_agent")) -> None:
            if x_principal != "human":
                raise HTTPException(403, "human session required")

        prompts: list[dict] = []
        app = FastAPI()
        app.include_router(build_router(lambda: m, require_human, confirmations=ConfirmationBroker(
            lambda s: prompts.append(s) or True)), prefix="/api")
        c = TestClient(app)
        h = {"X-Principal": "human"}
        assert c.get("/api/components").json()["installed"] == []
        assert c.get("/api/components/fakesolver").json()["available"][0]["version"] == "1.2.0"
        assert c.post("/api/components/install", json={"id": "fakesolver"}).status_code == 403
        # human session but no one-time confirmation (F-1)
        r = c.post("/api/components/install", json={"id": "fakesolver"}, headers=h)
        assert r.status_code == 403 and "confirmation" in r.text
        tok = c.post("/api/components/confirm", json={"action": "install",
                                                      "arguments": {"id": "fakesolver"}},
                     headers=h).json()["confirmation"]
        assert prompts[-1]["plan"][0]["id"] == "fakesolver"
        r = c.post("/api/components/install", json={"id": "fakesolver", "confirmation": tok},
                   headers=h)
        assert r.status_code == 200, r.text
        r = c.post("/api/components/install", json={"id": "fakesolver", "confirmation": tok},
                   headers=h)
        assert r.status_code == 403  # used once
        assert c.get("/api/components/nosuch").status_code == 404
        assert c.post("/api/components/list", json={}, headers=h).status_code == 404
        assert c.get("/api/components/verify").json()[0]["status"] == "ok"


def _app(m: object, broker: ConfirmationBroker | None):  # type: ignore[no-untyped-def]
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    app = FastAPI()
    app.include_router(build_router(lambda: m, lambda: None, confirmations=broker), prefix="/api")
    return TestClient(app)


def test_human_actions_need_a_confirmation_surface_and_a_matching_one_time_token(
        tmp_path: Path, ca: ThrowawayCA) -> None:
    """F-1: a same-user client holding the API token cannot install without the prompt."""
    pub = Publisher(tmp_path)
    pub.add_solver()
    pub.add_solver("othersolver")
    pub.publish(1)
    clock = {"t": 0.0}
    answers = {"yes": True}
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "store", srv, ca)
        m.refresh()
        assert _app(m, None).post("/api/components/install", json={"id": "fakesolver"}).status_code == 403
        assert _app(m, None).post("/api/components/confirm", json={
            "action": "install", "arguments": {"id": "fakesolver"}}).status_code == 403
        c = _app(m, ConfirmationBroker(lambda s: answers["yes"], ttl_s=60, clock=lambda: clock["t"]))

        def confirm(args: dict) -> str:
            r = c.post("/api/components/confirm", json={"action": "install", "arguments": args})
            assert r.status_code == 200, r.text
            return r.json()["confirmation"]

        answers["yes"] = False
        assert c.post("/api/components/confirm", json={
            "action": "install", "arguments": {"id": "fakesolver"}}).status_code == 403
        answers["yes"] = True
        tok = confirm({"id": "fakesolver"})
        # bound to the exact request: another component (or other flags) is refused, and the
        # failed attempt uses the token up
        assert c.post("/api/components/install", json={"id": "othersolver", "confirmation": tok}
                      ).status_code == 403
        assert c.post("/api/components/install", json={"id": "fakesolver", "confirmation": tok}
                      ).status_code == 403
        tok = confirm({"id": "fakesolver"})
        clock["t"] = 61.0
        assert c.post("/api/components/install", json={"id": "fakesolver", "confirmation": tok}
                      ).status_code == 403  # expired
        assert m.installed() == []
        tok = confirm({"id": "fakesolver"})
        assert c.post("/api/components/install", json={"id": "fakesolver", "confirmation": tok}
                      ).status_code == 200
        tok = c.post("/api/components/confirm", json={"action": "remove", "arguments": {
            "id": "fakesolver"}}).json()["confirmation"]
        assert c.post("/api/components/remove", json={"id": "fakesolver", "confirmation": tok}
                      ).status_code == 200
    assert request_digest("install", {"id": "a"}) != request_digest("install", {"id": "b"})


def test_service_records_acceptance_only_for_terms_the_prompt_showed(tmp_path: Path,
                                                                     ca: ThrowawayCA) -> None:
    pub = Publisher(tmp_path)
    pub.add_solver("openmpi", "5.0.11", banner="FAKESOLVER Version 5.0.11",
                   licence={"requires_acceptance": True, "terms": "OPENMPI TERMS"})
    pub.add_solver("su2-mpi", "8.3.0", banner="FAKESOLVER Version 8.3.0",
                   dependencies=[{"id": "openmpi", "versions": ">=5.0.0,<6.0.0"}],
                   licence={"requires_acceptance": True, "terms": "SU2 TERMS"})
    pub.publish(1)
    shown: list[dict] = []
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "store", srv, ca)
        m.refresh()
        c = _app(m, ConfirmationBroker(lambda s: shown.append(s) or True))
        # confirmed without accept_licence: the terms were not shown, nothing is accepted
        tok = c.post("/api/components/confirm", json={"action": "install", "arguments": {
            "id": "su2-mpi"}}).json()["confirmation"]
        r = c.post("/api/components/install", json={"id": "su2-mpi", "confirmation": tok})
        assert r.status_code == 403 and "OPENMPI TERMS" in r.text and m.installed() == []
        assert shown[-1]["licence_terms"] == []
        args = {"id": "su2-mpi", "accept_licence": True}
        tok = c.post("/api/components/confirm", json={"action": "install", "arguments": args}
                     ).json()["confirmation"]
        assert [t["terms"] for t in shown[-1]["licence_terms"]] == ["OPENMPI TERMS", "SU2 TERMS"]
        r = c.post("/api/components/install", json={**args, "confirmation": tok})
        assert r.status_code == 200, r.text
    assert {r["id"] for r in m.installed()} == {"openmpi", "su2-mpi"}
