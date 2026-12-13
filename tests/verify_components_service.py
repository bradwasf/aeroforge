"""Independent verification (T23, PR #38): agent/human tiers, HTTP router, request contents.

Throwaway keys and CA only. The feat/service wiring (token guard = human session) is assessed
in ``validation/reports/components-verification.md`` §B.7 from a throwaway local merge.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from components_helpers import HttpsServer, Publisher, ThrowawayCA

from aeroforge.components.errors import UsageError
from aeroforge.components.service_api import TOOLS, agent_tools, build_router, call_tool

HUMAN = sorted(n for n, t in TOOLS.items() if t.tier == "human")
READ = sorted(n for n, t in TOOLS.items() if t.tier == "read")


@pytest.fixture(scope="module")
def ca(tmp_path_factory: pytest.TempPathFactory) -> ThrowawayCA:
    return ThrowawayCA(tmp_path_factory.mktemp("ca"))


class _Spy:
    """A manager stand-in that records every call (nothing may reach it for refused calls)."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def __getattr__(self, name: str) -> Any:
        def f(*a: Any, **k: Any) -> Any:
            self.calls.append(name)
            if name == "installed":
                return []
            return {"id": "x", "version": "1", "revision": 1, "origin": "index", "platform": "p"}
        return f


def test_agent_tier_is_exactly_list_info_verify() -> None:
    assert READ == ["components_info", "components_list", "components_verify"]
    assert sorted(t.name for t in agent_tools()) == READ
    assert {"components_install", "components_update", "components_remove",
            "components_import_bundle", "components_export_bundle", "components_lock",
            "components_register_external", "components_gc"} == set(HUMAN)


@pytest.mark.parametrize("name", HUMAN)
def test_agent_principal_cannot_call_human_tools(name: str) -> None:
    spy = _Spy()
    with pytest.raises(PermissionError):
        call_tool(spy, name, {"id": "xfoil", "path": "/tmp/x", "ids": ["x"], "project_dir": "/tmp"},
                  principal="ai_agent")
    assert spy.calls == []


def test_principal_is_not_free_text() -> None:
    with pytest.raises(UsageError):
        call_tool(_Spy(), "components_install", {"id": "xfoil"}, principal="Human")
    with pytest.raises(UsageError):
        call_tool(_Spy(), "components_list", {"bogus": 1}, principal="ai_agent")


def test_router_human_routes_need_the_human_dependency() -> None:
    from fastapi import FastAPI, HTTPException
    from fastapi.testclient import TestClient

    spy = _Spy()

    def deny() -> None:
        raise HTTPException(403, "not a human session")

    app = FastAPI()
    app.include_router(build_router(lambda: spy, deny), prefix="/api")
    c = TestClient(app)
    for action in ("install", "update", "remove", "import-bundle", "export-bundle", "lock",
                   "register-external", "gc"):
        r = c.post(f"/api/components/{action}", json={"id": "xfoil"})
        assert r.status_code == 403, (action, r.status_code)
    # read-tier names are not reachable as POST actions
    assert c.post("/api/components/list", json={}).status_code == 403  # dependency runs first
    assert [c for c in spy.calls if c != "installed"] == []
    # without require_session, the read routes have no authentication of their own: the
    # service's global guard must cover them (feat/service LocalApiGuard does; report §B.7)
    assert c.get("/api/components").status_code == 200


def test_read_tier_verify_executes_installed_binaries(tmp_path: Path, ca: ThrowawayCA) -> None:
    """Pins: the agent-callable 'components_verify' runs each component's smoke test when asked
    (smoke=true); by default it only re-hashes and starts nothing."""
    from unittest import mock

    import aeroforge.components.manager as mgr

    pub = Publisher(tmp_path)
    pub.add_solver()
    pub.publish(1)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "s", srv, ca)
        m.refresh()
        m.install("fakesolver")
    with mock.patch.object(mgr.subprocess, "run", wraps=mgr.subprocess.run) as run:
        out = call_tool(m, "components_verify", {}, principal="ai_agent")
    assert out[0]["status"] == "ok" and run.call_count == 0
    with mock.patch.object(mgr.subprocess, "run", wraps=mgr.subprocess.run) as run:
        out = call_tool(m, "components_verify", {"smoke": True}, principal="ai_agent")
    assert out[0]["status"] == "ok"
    assert run.call_count == 1 and str(tmp_path / "s" / "objects") in run.call_args.args[0][0]


def test_update_check_and_install_requests_carry_only_the_documented_headers(
        tmp_path: Path, ca: ThrowawayCA) -> None:
    pub = Publisher(tmp_path)
    pub.add_solver()
    pub.publish(1)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "s", srv, ca)
        m.check_updates()
        m.install("fakesolver")
        m.update()
    allowed = {"host", "user-agent", "accept", "accept-encoding", "connection", "range"}
    for r in srv.requests:
        assert "?" not in r["path"] and "#" not in r["path"], r["path"]
        hdrs = {k.lower(): v for k, v in r["headers"].items()}
        assert set(hdrs) <= allowed, hdrs
        assert hdrs["user-agent"] == "aeroforge-components/1"
        assert hdrs.get("accept") == "*/*"
    paths = sorted({r["path"] for r in srv.requests})
    assert all(p.startswith("/") and (p.endswith((".json", ".minisig", ".tar.xz"))) for p in paths), paths
