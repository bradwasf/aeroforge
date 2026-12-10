"""Service/MCP layer: agents may list and inspect; installing or removing needs the human."""

from __future__ import annotations

from pathlib import Path

import pytest
from aeroforge.components.service_api import TOOLS, agent_tools, build_router, call_tool

from tests.components_helpers import HttpsServer, Publisher, ThrowawayCA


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

        app = FastAPI()
        app.include_router(build_router(lambda: m, require_human), prefix="/api")
        c = TestClient(app)
        assert c.get("/api/components").json()["installed"] == []
        assert c.get("/api/components/fakesolver").json()["available"][0]["version"] == "1.2.0"
        assert c.post("/api/components/install", json={"id": "fakesolver"}).status_code == 403
        r = c.post("/api/components/install", json={"id": "fakesolver"},
                   headers={"X-Principal": "human"})
        assert r.status_code == 200, r.text
        assert c.get("/api/components/nosuch").status_code == 404
        assert c.post("/api/components/list", json={}, headers={"X-Principal": "human"}).status_code == 404
        assert c.get("/api/components/verify").json()[0]["status"] == "ok"
