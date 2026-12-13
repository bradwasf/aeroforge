"""Settings → Advanced → Components: the component store's update checks and sources as
settings, and the component routes wired into the API behind the same guard, human-only and
confirmed. No network: a temporary store, and for installs a local HTTPS fixture."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import service_toy_plugins as TP
from api_client import BASE_URL, api_client
from components_helpers import HttpsServer, Publisher, ThrowawayCA
from fastapi.testclient import TestClient

from aeroforge.components.distribution import OFFICIAL_INDEX_URL, OFFICIAL_SOURCE_ID
from aeroforge.components.manager import ComponentManager
from aeroforge.components.service_api import ConfirmationBroker
from aeroforge.server.app import create_app
from aeroforge.service import AeroForgeService, PermissionDeniedError
from aeroforge.service.component_settings import MAX_SOURCES, read_component_settings
from aeroforge.service.identity import agent_scope
from aeroforge.service.settings_manager import InvalidSettingsError, SettingsConflictError
from aeroforge.service.settings_schema import field_by_key

MIRROR = "https://mirror.example.org/aeroforge/index.json"


@pytest.fixture
def store(tmp_path):
    return tmp_path / "components"


@pytest.fixture
def svc(tmp_path, store):
    return AeroForgeService(tmp_path / "home", plugins=TP.plugins(), state_dir=tmp_path / "state",
                            components_dir=store)


@pytest.fixture
def me(svc):
    return svc.local_session()


@pytest.fixture
def client(svc, me):
    return api_client(create_app(svc, session=me))


def sources_doc(store: Path):
    f = store / "sources.json"
    return json.loads(f.read_text()) if f.exists() else None


# --- the registry ----------------------------------------------------------------------------
def test_the_components_section_lists_what_the_component_manager_keeps():
    keys = {"components.update_checks": "bool", "components.official_source": "bool",
            "components.sources": "string_list"}
    for k, t in keys.items():
        f = field_by_key(k)
        assert f is not None and f.type == t and f.section == "components", k
        assert f.level == "advanced" and f.human_only and f.guard == "human"
        assert f.storage == ("components", k.split(".")[1])
    assert field_by_key("components.sources").bounds()["max_items"] == MAX_SOURCES


def test_defaults_without_a_store(client, store):
    v = client.get("/api/settings").json()["values"]
    assert v["components.update_checks"] is True
    assert v["components.official_source"] is False
    assert v["components.sources"] == []
    assert not store.exists()  # reading creates nothing
    assert client.get("/api/settings").json()["context"]["components_dir"] == str(store)


# --- writing, read by the component manager ---------------------------------------------------
def test_update_checks_off_is_what_the_component_manager_reads(client, store):
    r = client.put("/api/settings", json={"changes": {"components.update_checks": False}})
    assert r.status_code == 200, r.text
    assert r.json()["values"]["components.update_checks"] is False
    m = ComponentManager(store)
    assert m.sources_config()["updates"] == "off"
    assert m.check_updates() == {"checked": False, "reason": "update checks are off",
                                 "updates": []}


def test_sources_round_trip_and_keep_ids_and_other_keys(client, store):
    m = ComponentManager(store)
    m.add_source("company", MIRROR)  # as `aeroforge components sources add` does
    doc = sources_doc(store)
    doc["future_key"] = {"kept": True}
    (store / "sources.json").write_text(json.dumps(doc))
    v = client.get("/api/settings").json()["values"]
    assert v["components.sources"] == [MIRROR] and v["components.official_source"] is False
    other = "https://other.example.net/index.json"
    r = client.put("/api/settings", json={"changes": {
        "components.official_source": True, "components.sources": [MIRROR, other]},
        "expected": {"components.sources": [MIRROR]}})
    assert r.status_code == 200, r.text
    doc = sources_doc(store)
    assert doc["future_key"] == {"kept": True}
    ids = {s["url"]: s["id"] for s in doc["sources"]}
    assert ids[OFFICIAL_INDEX_URL] == OFFICIAL_SOURCE_ID and ids[MIRROR] == "company"
    assert ids[other].startswith("source-")
    assert [s["url"] for s in m.sources_config()["sources"]] == [OFFICIAL_INDEX_URL, MIRROR,
                                                                 other]
    r = client.put("/api/settings", json={"changes": {"components.sources": []}})
    assert [s["url"] for s in sources_doc(store)["sources"]] == [OFFICIAL_INDEX_URL]
    assert r.json()["values"]["components.official_source"] is True


@pytest.mark.parametrize("urls", [
    ["http://mirror.example.org/index.json"],          # not https
    ["https://user:pw@mirror.example.org/index.json"],  # credentials
    ["https://mirror.example.org/index.json#x"],        # fragment
    ["https:///index.json"],                            # no host
    ["https://mirror.example.org/a b.json"],            # a space
    [MIRROR, MIRROR],                                   # twice
    [OFFICIAL_INDEX_URL],                               # the official one has its switch
    ["https://h.example/" + "x" * 2100],                # too long
    [f"https://m{i}.example/index.json" for i in range(MAX_SOURCES + 1)],
    "https://mirror.example.org/index.json",            # not a list
    [5],
])
def test_invalid_sources_name_the_key_and_write_nothing(client, store, urls):
    r = client.put("/api/settings", json={"changes": {"components.sources": urls}})
    assert r.status_code == 422, r.text
    err = r.json()["error"]
    assert err["code"] == "invalid_settings"
    assert {x["field"] for x in err["details"]["fields"]} == {"components.sources"}
    assert not store.exists()


def test_a_stale_value_conflicts_and_writes_nothing(svc, me, store):
    ComponentManager(store).add_source("company", MIRROR)
    before = (store / "sources.json").read_bytes()
    with pytest.raises(SettingsConflictError):
        svc.apply_settings({"components.update_checks": False}, by=me,
                           expected={"components.sources": []})
    assert (store / "sources.json").read_bytes() == before


def test_a_mixed_save_racing_a_sources_change_saves_nothing(svc, me, store):
    """The sources change between the first check and the save (another writer, e.g.
    ``aeroforge components sources add``): the batch is a 409 and the settings file is not
    written either, so no half of it is saved and no event goes out."""
    svc.apply_settings({"execution.max_workers": 2}, by=me)
    ComponentManager(store).add_source("company", MIRROR)
    cfg = svc.home / "config.json"
    before_cfg, seen = cfg.read_bytes(), []
    svc.bus.subscribe(lambda e: seen.append(e))
    manager = svc.settings_manager
    original = manager._components_change

    def then_someone_else_writes(*a, **kw):
        out = original(*a, **kw)  # checked, before the store's lock is taken
        ComponentManager(store).add_source("other", "https://other.example/index.json")
        return out

    manager._components_change = then_someone_else_writes  # type: ignore[method-assign]
    with pytest.raises(SettingsConflictError):
        svc.apply_settings({"execution.max_workers": 3, "components.update_checks": False},
                           by=me, expected={"components.sources": [MIRROR]})
    assert cfg.read_bytes() == before_cfg
    assert sources_doc(store)["updates"] != "off"
    assert not [e for e in seen if e["type"] == "settings.updated"]
    # without the race the same batch saves both halves
    manager._components_change = original  # type: ignore[method-assign]
    svc.apply_settings({"execution.max_workers": 3, "components.update_checks": False}, by=me)
    assert svc.get_settings()["values"]["execution.max_workers"] == 3
    assert sources_doc(store)["updates"] == "off"


def test_dry_run_shows_the_result_and_writes_nothing(client, store):
    r = client.put("/api/settings", json={"changes": {"components.sources": [MIRROR]},
                                          "dry_run": True})
    assert r.status_code == 200 and r.json()["dry_run"] is True
    assert r.json()["values"]["components.sources"] == [MIRROR]
    assert not store.exists()


def test_settings_updated_event_lists_component_keys(svc, me):
    seen = []
    svc.bus.subscribe(lambda e: seen.append(e))
    svc.apply_settings({"components.update_checks": False}, by=me)
    ev = [e for e in seen if e["type"] == "settings.updated"]
    assert ev and ev[-1]["data"]["fields"] == ["components.update_checks"]


def test_only_a_person_can_change_them(svc, me, store):
    with pytest.raises(PermissionDeniedError):
        svc.apply_settings({"components.sources": [MIRROR]}, by=svc.agent())
    with agent_scope(), pytest.raises(PermissionDeniedError):
        svc.apply_settings({"components.sources": [MIRROR]}, by=me)
    assert not store.exists()


def test_mixed_batches_are_validated_together(svc, me, store):
    with pytest.raises(InvalidSettingsError):
        svc.apply_settings({"components.sources": ["http://x.example/i.json"],
                            "ui.theme": "dark"}, by=me)
    assert not store.exists() and not (svc.home / "config.json").exists()
    with pytest.raises(InvalidSettingsError):
        svc.apply_settings({"components.sources": [MIRROR], "ui.theme": "blue"}, by=me)
    assert not store.exists()
    svc.apply_settings({"components.sources": [MIRROR], "ui.theme": "dark"}, by=me)
    assert sources_doc(store)["sources"][0]["url"] == MIRROR


def test_cli_sets_them_too(svc, store, monkeypatch, capsys):
    from aeroforge.cli import main

    monkeypatch.setenv("AEROFORGE_COMPONENTS_DIR", str(store))  # the store this process uses
    assert main(["--home", str(svc.home), "settings", "set", "components.update_checks",
                 "false", "components.sources", json.dumps([MIRROR])]) == 0
    m = ComponentManager(store)
    assert m.sources_config()["updates"] == "off"
    assert [s["url"] for s in m.sources_config()["sources"]] == [MIRROR]
    assert main(["--home", str(svc.home), "settings", "set", "components.sources",
                 '["http://plain.example/i.json"]']) == 2
    assert "components.sources" in capsys.readouterr().err


# --- an unusable document is reported and repairable ----------------------------------------------
def test_invalid_component_settings_are_reported_and_repairable(client, store):
    store.mkdir(parents=True)
    (store / "sources.json").write_text(json.dumps({
        "updates": "maybe",
        "sources": [{"id": "ok", "url": MIRROR}, {"id": "bad", "url": "http://plain.example/i"}],
        "future_key": 1}))
    body = client.get("/api/settings").json()
    (p,) = [e for e in body["errors"] if e["section"] == "components"]
    assert {f["field"] for f in p["fields"]} == {"components.update_checks", "components.sources"}
    assert "installed components keep working" in p["effect"]
    r = client.put("/api/settings", json={"repair": ["components"]})
    assert r.status_code == 200, r.text
    assert set(r.json()["repaired"]["components"]) == {"components.update_checks",
                                                       "components.sources"}
    doc = sources_doc(store)
    assert doc["updates"] == "on" and [s["url"] for s in doc["sources"]] == [MIRROR]
    assert doc["future_key"] == 1
    assert not [e for e in r.json()["errors"] if e["section"] == "components"]


def test_a_component_section_reset(client, store):
    ComponentManager(store).add_source("company", MIRROR)
    r = client.put("/api/settings", json={"reset": ["components"]})
    assert r.status_code == 200, r.text
    assert sources_doc(store)["sources"] == [] and sources_doc(store)["updates"] == "on"
    snap = read_component_settings(store)
    assert snap.model is not None and snap.model.sources == []


# --- the component routes in the API -----------------------------------------------------------
def test_component_routes_need_the_token_and_pass_the_host_and_origin_checks(svc, me):
    app = create_app(svc, session=me)
    ok = api_client(app)
    assert ok.get("/api/components").json() == {"installed": []}
    bare = TestClient(app, base_url=BASE_URL)
    for method, path in [("GET", "/api/components"), ("GET", "/api/components/verify"),
                         ("GET", "/api/components/xfoil"), ("POST", "/api/components/confirm"),
                         ("POST", "/api/components/install")]:
        r = bare.request(method, path, json={} if method == "POST" else None)
        assert r.status_code == 401, (method, path, r.status_code)
    r = ok.get("/api/components", headers={"Host": "evil.example"})
    assert r.status_code in (400, 403, 421), r.status_code
    r = ok.post("/api/components/confirm", json={"action": "install", "arguments": {"id": "x"}},
                headers={"Origin": "http://evil.example"})
    assert r.status_code == 403
    r = ok.post("/api/components/install", content='{"id": "x"}',
                headers={"Content-Type": "text/plain"})
    assert r.status_code == 415


def test_without_a_confirmation_prompt_changes_are_refused(svc, me):
    c = api_client(create_app(svc, session=me))  # as in the desktop app: no terminal
    for action in ("install", "update", "remove", "register-external", "import-bundle", "gc"):
        r = c.post(f"/api/components/{action}", json={"id": "xfoil"})
        assert r.status_code == 403, (action, r.text)
        err = r.json()["error"]
        assert err["code"] == "permission_denied" and "aeroforge components" in err["message"]
    r = c.post("/api/components/confirm", json={"action": "install", "arguments": {"id": "x"}})
    assert r.status_code == 403


def test_changes_are_refused_in_an_agent_process(svc, me, monkeypatch):
    prompts = []
    c = api_client(create_app(svc, session=me, component_confirmations=ConfirmationBroker(
        lambda s: prompts.append(s) or True)))
    import aeroforge.service.identity as identity

    monkeypatch.setattr(identity, "in_agent_scope", lambda: True)
    for action in ("confirm", "install", "remove", "gc"):
        r = c.post(f"/api/components/{action}", json={"action": "gc", "arguments": {}}
                   if action == "confirm" else {})
        assert r.status_code == 403, (action, r.text)
        assert r.json()["error"]["code"] == "permission_denied"
    assert prompts == []  # refused before any prompt
    assert c.get("/api/components").status_code == 200  # reading stays open


def test_an_id_that_is_not_a_component_id_is_refused(svc, me):
    c = api_client(create_app(svc, session=me))
    r = c.get("/api/components/..%2F..%2Fetc")
    assert r.status_code in (400, 404)
    r = c.get("/api/components/verify", params={"id": "../x"})
    assert r.status_code == 400 and r.json()["error"]["code"] == "invalid_request"


def test_invalid_requests_get_the_error_body_of_the_api(svc, me):
    c = api_client(create_app(svc, session=me, component_confirmations=ConfirmationBroker(
        lambda s: False)))
    for r in (c.get("/api/components", params={"available": "perhaps"}),
              c.post("/api/components/confirm", json=["install"])):
        assert r.status_code == 422, r.text
        err = r.json()["error"]
        assert err["code"] == "invalid_request" and err["message"].startswith("invalid request")
        assert err["details"]["fields"] and "detail" not in r.json()
    # other routes keep their own validation answer
    r = c.put("/api/settings", json={"changes": "x"})
    assert r.status_code == 422 and "detail" in r.json()


@pytest.fixture(scope="module")
def ca(tmp_path_factory):
    return ThrowawayCA(tmp_path_factory.mktemp("ca"))


def test_install_and_remove_through_the_api_need_the_confirmed_request(tmp_path, ca, monkeypatch):
    """Local fixtures only: a published fake solver served by a loopback HTTPS server."""
    pub = Publisher(tmp_path / "pub")
    pub.add_solver()
    pub.publish(1)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "store", srv, ca)
        m.refresh()
        import aeroforge.components.manager as manager_mod

        monkeypatch.setattr(manager_mod, "ComponentManager", lambda root: m)
        svc = AeroForgeService(tmp_path / "home", plugins=TP.plugins(),
                               state_dir=tmp_path / "state", components_dir=tmp_path / "store")
        me = svc.local_session()
        prompts: list[dict] = []
        c = api_client(create_app(svc, session=me, component_confirmations=ConfirmationBroker(
            lambda s: prompts.append(s) or True)))
        assert c.get("/api/components/fakesolver").json()["available"][0]["version"] == "1.2.0"
        r = c.post("/api/components/install", json={"id": "fakesolver"})
        assert r.status_code == 403 and "confirmation" in r.json()["error"]["message"]
        tok = c.post("/api/components/confirm", json={
            "action": "install", "arguments": {"id": "fakesolver"}}).json()["confirmation"]
        assert prompts[-1]["plan"][0]["id"] == "fakesolver"
        r = c.post("/api/components/install", json={"id": "fakesolver", "confirmation": tok})
        assert r.status_code == 200, r.text
        assert c.get("/api/components").json()["installed"][0]["id"] == "fakesolver"
        # verifying re-hashes only; the smoke test (which starts the program) is opt-in
        from unittest import mock

        with mock.patch.object(manager_mod.subprocess, "run",
                               wraps=manager_mod.subprocess.run) as run:
            assert c.get("/api/components/verify").json()[0]["status"] == "ok"
            assert run.call_count == 0
            r = c.get("/api/components/verify", params={"smoke": "true"})
            assert r.json()[0]["status"] == "ok" and run.call_count == 1
        # one use only, and bound to the exact request
        assert c.post("/api/components/install",
                      json={"id": "fakesolver", "confirmation": tok}).status_code == 403
        tok = c.post("/api/components/confirm", json={
            "action": "remove", "arguments": {"id": "fakesolver"}}).json()["confirmation"]
        assert c.post("/api/components/remove", json={"id": "fakesolver", "force": True,
                                                       "confirmation": tok}).status_code == 403
        tok = c.post("/api/components/confirm", json={
            "action": "remove", "arguments": {"id": "fakesolver"}}).json()["confirmation"]
        r = c.post("/api/components/remove", json={"id": "fakesolver", "confirmation": tok})
        assert r.status_code == 200, r.text
        assert c.get("/api/components").json()["installed"] == []
