"""Independent verification of ``/api/activity`` (T21 verifier, E3.3-E3.5, E8.1).

The implementation's own tests (tests/test_activity.py) cover the token/Host/Origin model,
the TTL, the 64-client bound and the agent refusal. These tests attack what they leave open:
whether a full registry can be used to slip an install past a client with unsaved work, the
client-id pattern's anchoring, and whether one client can clear another's report.
"""

from __future__ import annotations

import pytest
import service_toy_plugins as TP
from api_client import api_client

from aeroforge.server.app import create_app
from aeroforge.service import AeroForgeService
from aeroforge.service.activity import CLIENT_ID_RE, MAX_CLIENTS, ActivityRegistry
from aeroforge.service.errors import InvalidRequestError


@pytest.fixture
def client(tmp_path):
    svc = AeroForgeService(tmp_path / "home", plugins=TP.plugins())
    return api_client(create_app(svc, session=svc.local_session("alice")))


def test_a_full_registry_fails_safe():
    """A refused report (limit reached) can never make the service look idle: the registry is
    only full when it already holds dirty clients, so `busy` stays true."""
    reg = ActivityRegistry()
    for i in range(MAX_CLIENTS):
        reg.report(f"filler-{i:04d}", True)
    with pytest.raises(InvalidRequestError):
        reg.report("real-tab-0001", True, "unsaved geometry")
    snap = reg.snapshot([])
    assert snap["busy"] is True and snap["dirty"] is True
    # clearing an unknown client while full is accepted and consumes no slot
    assert reg.report("real-tab-0001", False)["dirty"] is False
    assert len(reg.dirty_clients()) == MAX_CLIENTS


def test_any_token_holder_can_clear_another_clients_report(client):
    """E3.4 observation (by design: every token holder is the same local user)."""
    client.put("/api/activity/clients/tab-aaaaaaaa", json={"dirty": True, "detail": "x"})
    client.put("/api/activity/clients/tab-aaaaaaaa", json={"dirty": False})
    assert client.get("/api/activity").json()["busy"] is False


@pytest.mark.xfail(strict=True, reason="defect DV-12 (Nit): CLIENT_ID_RE is anchored with `$`, which "
                   "also matches before a trailing newline, so 'abcdefgh\\n' is a valid client id; "
                   "use \\Z or fullmatch")
def test_client_id_pattern_rejects_a_trailing_newline():
    assert not CLIENT_ID_RE.match("abcdefgh\n")


def test_trailing_newline_id_over_http_is_harmless(client):
    """The HTTP route either refuses the id or stores exactly what it echoes; no other effect."""
    r = client.put("/api/activity/clients/abcdefgh%0A", json={"dirty": True})
    if r.status_code == 200:
        ids = [c["client_id"] for c in client.get("/api/activity").json()["dirty_clients"]]
        assert ids == [r.json()["client_id"]]
    else:
        assert r.status_code in (404, 422)
