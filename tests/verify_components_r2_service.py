"""Round-2 verification of F-1: one-time, request-bound, 300 s confirmations for human actions.

Independent of the implementer's tests (which use ``ttl_s=60``): the default TTL, replay after a
*successful* action, concurrent consumption, the agent principal, tampering with the arguments
after confirmation, and whether the installed plan is the one the prompt displayed.
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

import pytest
from aeroforge.components.service_api import (
    ConfirmationBroker,
    build_router,
    call_tool,
    request_digest,
)
from components_helpers import HttpsServer, Publisher, ThrowawayCA

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def ca(tmp_path_factory: pytest.TempPathFactory) -> ThrowawayCA:
    return ThrowawayCA(tmp_path_factory.mktemp("ca"))


def _client(m: object, broker: ConfirmationBroker | None):  # type: ignore[no-untyped-def]
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    app = FastAPI()
    app.include_router(build_router(lambda: m, lambda: None, confirmations=broker), prefix="/api")
    return TestClient(app)


class _Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


# ---- broker unit level ----------------------------------------------------------------------
def test_default_ttl_is_300_seconds_on_a_monotonic_clock() -> None:
    clk = _Clock()
    b = ConfirmationBroker(lambda s: True, clock=clk)
    d = request_digest("remove", {"id": "x"})
    tok = b.request({"digest": d}, {})
    clk.t += 299.999
    assert b.consume(tok, d) == {}
    tok = b.request({"digest": d}, {})
    clk.t += 300.0
    with pytest.raises(PermissionError, match="expired"):
        b.consume(tok, d)
    import inspect
    import time

    assert inspect.signature(ConfirmationBroker).parameters["clock"].default is time.monotonic
    assert inspect.signature(ConfirmationBroker).parameters["ttl_s"].default == 300.0


def test_token_is_single_use_after_success_and_after_a_mismatch() -> None:
    b = ConfirmationBroker(lambda s: True)
    d = request_digest("remove", {"id": "x"})
    tok = b.request({"digest": d}, {})
    b.consume(tok, d)
    with pytest.raises(PermissionError, match="used"):
        b.consume(tok, d)                                   # replay after success
    tok = b.request({"digest": d}, {})
    with pytest.raises(PermissionError, match="different request"):
        b.consume(tok, request_digest("remove", {"id": "y"}))
    with pytest.raises(PermissionError):
        b.consume(tok, d)                                   # the mismatch used it up


def test_concurrent_consumers_get_exactly_one_success() -> None:
    b = ConfirmationBroker(lambda s: True)
    d = request_digest("remove", {"id": "x"})
    for _ in range(50):
        tok = b.request({"digest": d}, {})
        wins: list[bool] = []
        go = threading.Barrier(8)

        def take(tok: str = tok, wins: list[bool] = wins, go: threading.Barrier = go) -> None:
            go.wait()
            try:
                b.consume(tok, d)
                wins.append(True)
            except PermissionError:
                wins.append(False)

        ts = [threading.Thread(target=take) for _ in range(8)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        assert wins.count(True) == 1


@pytest.mark.parametrize("bad", [None, "", 123, ["t"], {"t": 1}, "x" * 43])
def test_missing_or_forged_tokens_are_refused(bad: Any) -> None:
    b = ConfirmationBroker(lambda s: True)
    d = request_digest("remove", {"id": "x"})
    b.request({"digest": d}, {})
    with pytest.raises(PermissionError):
        b.consume(bad, d)


def test_declined_prompt_issues_no_token() -> None:
    b = ConfirmationBroker(lambda s: False)
    with pytest.raises(PermissionError, match="declined"):
        b.request({"digest": "d"}, {})


def test_digest_is_canonical_and_covers_every_argument() -> None:
    a = request_digest("install", {"id": "x", "accept_licence": True})
    assert a == request_digest("install", {"accept_licence": True, "id": "x"})
    assert a != request_digest("install", {"id": "x", "accept_licence": False})
    assert a != request_digest("install", {"id": "x", "accept_licence": True, "version": None})
    assert a != request_digest("remove", {"id": "x", "accept_licence": True})


def test_agent_principal_is_refused_human_tools() -> None:
    from aeroforge.components.service_api import TOOLS

    human = [n for n, t in TOOLS.items() if t.tier == "human"]
    assert len(human) == 8
    for name in human:
        with pytest.raises(PermissionError):
            call_tool(object(), name, {}, principal="ai_agent")
    with pytest.raises(Exception, match="principal"):
        call_tool(object(), "components_list", {}, principal="root")


def test_threat_model_wording_does_not_claim_a_security_boundary() -> None:
    import aeroforge.components.service_api as sa

    doc = " ".join((sa.__doc__ or "").split())
    design = " ".join((ROOT / "docs" / "design" / "component-manager.md").read_text().split())
    assert "not a security boundary against code that can also drive the user's terminal" in doc
    assert "is **not** a security boundary against code running as the same user" in design
    assert "valid once and for 300 s" in design


# ---- over HTTP --------------------------------------------------------------------------------
def test_http_replay_tamper_no_broker_and_decline(tmp_path: Path, ca: ThrowawayCA) -> None:
    pub = Publisher(tmp_path)
    pub.add_solver()
    pub.add_solver("gated", licence={"requires_acceptance": True, "terms": "GATED TERMS"})
    pub.publish(1)
    clk = _Clock()
    yes = {"v": True}
    shown: list[dict] = []
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "store", srv, ca)
        m.refresh()
        assert _client(m, None).post("/api/components/remove", json={"id": "fakesolver"}
                                     ).status_code == 403
        c = _client(m, ConfirmationBroker(lambda s: shown.append(s) or yes["v"], clock=clk))

        def confirm(action: str, args: dict) -> str:
            r = c.post("/api/components/confirm", json={"action": action, "arguments": args})
            assert r.status_code == 200, r.text
            return r.json()["confirmation"]

        yes["v"] = False
        assert c.post("/api/components/confirm", json={"action": "install", "arguments": {
            "id": "fakesolver"}}).status_code == 403
        yes["v"] = True
        tok = confirm("install", {"id": "fakesolver"})
        r = c.post("/api/components/install", json={"id": "fakesolver", "confirmation": tok})
        assert r.status_code == 200, r.text
        # replay of a token that succeeded
        assert c.post("/api/components/install", json={"id": "fakesolver", "confirmation": tok}
                      ).status_code == 403
        # a token for one action is not valid for another with the same arguments
        tok = confirm("install", {"id": "fakesolver"})
        assert c.post("/api/components/remove", json={"id": "fakesolver", "confirmation": tok}
                      ).status_code == 403
        # confirmed without accept_licence; adding it afterwards changes the digest
        tok = confirm("install", {"id": "gated"})
        assert shown[-1]["licence_terms"] == []
        r = c.post("/api/components/install", json={"id": "gated", "accept_licence": True,
                                                     "confirmation": tok})
        assert r.status_code == 403 and "different request" in r.text
        # expired at exactly 300 s with the default TTL
        tok = confirm("remove", {"id": "fakesolver"})
        clk.t += 300.0
        assert c.post("/api/components/remove", json={"id": "fakesolver", "confirmation": tok}
                      ).status_code == 403
        assert [r_["id"] for r_ in m.installed()] == ["fakesolver"]
        # a fresh confirmation still works after the expired one
        tok = confirm("remove", {"id": "fakesolver"})
        r = c.post("/api/components/remove", json={"id": "fakesolver", "confirmation": tok})
        assert r.status_code == 200, r.text
        assert m.installed() == []


@pytest.mark.xfail(strict=True, reason=(
    "R2-F1: the confirmation is bound to the request, not to the plan the prompt displayed; "
    "'install X' confirmed while the index offered 1.2.0 installs 2.0.0 if a refresh lands "
    "before the action (terms stay sha-bound, so only same-terms or no-terms changes slip)"))
def test_install_executes_the_plan_the_prompt_displayed(tmp_path: Path, ca: ThrowawayCA) -> None:
    pub = Publisher(tmp_path)
    pub.add_solver("fakesolver", "1.2.0")
    pub.publish(1)
    shown: list[dict] = []
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "store", srv, ca)
        m.refresh()
        c = _client(m, ConfirmationBroker(lambda s: shown.append(s) or True))
        tok = c.post("/api/components/confirm", json={"action": "install", "arguments": {
            "id": "fakesolver"}}).json()["confirmation"]
        assert [s["version"] for s in shown[-1]["plan"]] == ["1.2.0"]
        pub.add_solver("fakesolver", "2.0.0")
        pub.publish(2)
        m.refresh()
        r = c.post("/api/components/install", json={"id": "fakesolver", "confirmation": tok})
        installed = r.json()["version"] if r.status_code == 200 else None
        assert installed in (None, "1.2.0"), f"installed {installed}, the prompt showed 1.2.0"
