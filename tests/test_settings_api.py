"""The settings registry and ``GET/PUT /api/settings``: descriptions match the models, every
field type round-trips, errors name their key, compare-and-swap, dry runs, the secret store,
and the import settings taking effect."""

from __future__ import annotations

import base64
import json
import logging
import math
import os
import re
import stat
import struct
from pathlib import Path

import pytest
import service_toy_plugins as TP
from api_client import api_client

from aeroforge.ai.config import (
    AssistantConfig,
    CustomEndpoint,
    Limits,
    ProviderSettings,
    load_config,
)
from aeroforge.ai.providers.custom import CustomDriver
from aeroforge.server.app import create_app
from aeroforge.service import AeroForgeService
from aeroforge.service.errors import ImportLimitError, InvalidRequestError
from aeroforge.service.secret_store import CUSTOM_ENDPOINT_KEY, endpoint_origin
from aeroforge.service.settings import (
    MAX_TRIANGLES_LIMIT,
    ExecutionSettings,
    ImportSettings,
    UiSettings,
)
from aeroforge.service.settings_manager import (
    InvalidSettingsError,
    SettingsConflictError,
    UnknownSettingError,
)
from aeroforge.service.settings_schema import SECTIONS, field_by_key, fields
from aeroforge.service.tools import AgentPermissions

MODELS = {"execution": ExecutionSettings, "agent": AgentPermissions, "imports": ImportSettings,
          "ui": UiSettings}


@pytest.fixture
def svc(tmp_path):
    return AeroForgeService(tmp_path / "home", plugins=TP.plugins(), state_dir=tmp_path / "state")


@pytest.fixture
def me(svc):
    return svc.local_session()


@pytest.fixture
def client(svc, me):
    return api_client(create_app(svc, session=me))


def cfg_bytes(svc) -> bytes | None:
    f = svc.home / "config.json"
    return f.read_bytes() if f.exists() else None


# --- the registry ------------------------------------------------------------------------------
def test_every_key_is_unique_and_resolves_to_storage():
    keys = [f.key for f in fields()]
    assert len(keys) == len(set(keys))
    sections = {s.id for s in SECTIONS}
    for f in fields():
        assert f.section in sections, f.key
        assert f.level in ("basic", "advanced")
        if f.type == "secret":
            assert f.storage == ("secret", CUSTOM_ENDPOINT_KEY)
            continue
        if f.storage[0] == "components":  # the component store's own settings
            assert f.key == "components." + f.storage[1] and len(f.storage) == 2, f.key
            continue
        assert f.storage[0] == "config" and f.config_section in (*MODELS, "assistant"), f.key
        assert f.key == ".".join(f.storage[1:]), f.key  # the key is the storage path


def _model_field(f):
    if f.storage[0] == "components":
        from aeroforge.service.component_settings import ComponentSettings

        return ComponentSettings.model_fields[f.storage[1]], ComponentSettings
    if f.config_section == "assistant":
        root = f.path[0]
        if root == "providers":
            return ProviderSettings.model_fields[f.path[2]], ProviderSettings
        if root == "custom":
            return CustomEndpoint.model_fields[f.path[1]], CustomEndpoint
        if root == "limits":
            return Limits.model_fields[f.path[1]], Limits
        return AssistantConfig.model_fields[root], AssistantConfig
    model = MODELS[f.config_section]
    return model.model_fields[f.path[0]], model


def test_defaults_and_bounds_equal_the_models():
    for f in fields():
        if f.type == "secret":
            continue
        info, model = _model_field(f)
        assert f.model is model and f.attr == (f.path or f.storage)[-1], f.key
        if not f.has_default_override:
            default = info.get_default(call_default_factory=True)
            assert f.default == (default.model_dump() if hasattr(default, "model_dump")
                                 else default), f.key
        meta = {type(m).__name__: m for m in info.metadata}
        b = f.bounds()
        if "Ge" in meta:
            assert b["minimum"] == meta["Ge"].ge, f.key
        if "Le" in meta:
            assert b["maximum"] == meta["Le"].le, f.key
        if "Gt" in meta:
            assert b["exclusive_minimum"] == meta["Gt"].gt, f.key


def test_help_and_labels_never_mention_a_file():
    pat = re.compile(r"config\.json|\.json\b|\.toml\b|environment variable|export [A-Z]", re.I)
    for f in fields():
        assert f.label and f.help and f.help.endswith("."), f.key
        assert not pat.search(f.help) and not pat.search(f.label), f.key
    for s in SECTIONS:
        assert not pat.search(s.description), s.id


def test_the_run_memory_budget_is_an_advanced_run_limit():
    f = field_by_key("execution.memory_budget_bytes")
    assert f is not None
    assert (f.section, f.level, f.type, f.unit) == ("run_limits", "advanced", "bytes", "B")
    assert f.nullable and f.null_label == "No limit" and f.default is None
    assert f.human_only and f.guard == "human"
    assert f.bounds() == {"minimum": 64 * 1024**2, "maximum": 2**62}
    # the help says what setting it does: one process per node, a hard cap of budget ÷
    # workers, stopped when over, and not lifted by overrides
    h = f.help.lower()
    for words in ("own process", "divided by", "analyses that may run at the same time",
                  "stopped", "does not lift"):
        assert words in h, words


def test_memory_budget_matches_what_the_engine_accepts():
    from aeroforge.graph.engine import Engine
    from aeroforge.service.settings import MAX_WORKERS_LIMIT, MIN_MEMORY_BUDGET

    # every budget the setting accepts is one the engine accepts, for every worker count
    assert MIN_MEMORY_BUDGET >= MAX_WORKERS_LIMIT
    from aeroforge.graph import AnalysisGraph, MemoryStore

    def engine(**kw):
        return Engine(AnalysisGraph([]), MemoryStore(), model_loader=None, **kw)

    engine(max_workers=MAX_WORKERS_LIMIT, memory_budget_bytes=MIN_MEMORY_BUDGET)
    with pytest.raises(ValueError):
        engine(max_workers=4, memory_budget_bytes=3)

    # and the setting checks the engine's rule itself (budget >= max_workers), so a lower
    # floor in the future would still never store a budget the engine refuses
    from pydantic import Field, ValidationError

    class Loose(ExecutionSettings):
        memory_budget_bytes: int | None = Field(default=None, ge=1)

    assert Loose(max_workers=4, memory_budget_bytes=4).memory_budget_bytes == 4
    with pytest.raises(ValidationError, match="at least 8 bytes"):
        Loose(max_workers=8, memory_budget_bytes=4)
    with pytest.raises(ValidationError, match="at least 8 bytes"):
        Loose.model_validate({"memory_budget_bytes": 4, "max_workers": 8})


@pytest.mark.parametrize("value", [64 * 1024**2 - 1, 0, -1, True, 1.5, "1GiB", [1],
                                   2**62 + 1, 2**70])
def test_invalid_memory_budgets_name_the_key_and_write_nothing(client, svc, value):
    before = cfg_bytes(svc)
    r = client.put("/api/settings", json={"changes": {"execution.memory_budget_bytes": value}})
    assert r.status_code == 422, r.text
    fields_ = r.json()["error"]["details"]["fields"]
    assert [x["field"] for x in fields_] == ["execution.memory_budget_bytes"]
    assert cfg_bytes(svc) == before


def test_the_memory_budget_has_an_upper_bound_in_the_registry(client):
    f = next(f for s in client.get("/api/settings").json()["sections"] for f in s["fields"]
             if f["key"] == "execution.memory_budget_bytes")
    assert f["maximum"] == 2**62 and f["minimum"] == 64 * 1024**2
    r = client.put("/api/settings", json={"changes": {"execution.memory_budget_bytes": 2**62}})
    assert r.status_code == 200, r.text


def test_memory_budget_round_trip_and_no_limit(client, svc):
    r = client.put("/api/settings", json={"changes": {"execution.memory_budget_bytes": 8 * 1024**3}})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["values"]["execution.memory_budget_bytes"] == 8 * 1024**3
    assert body["execution"]["memory_budget_bytes"] == 8 * 1024**3  # the legacy block agrees
    assert json.loads((svc.home / "config.json").read_text())["execution"] == {
        "memory_budget_bytes": 8 * 1024**3}
    r = client.put("/api/settings", json={"changes": {"execution.memory_budget_bytes": None}})
    assert r.status_code == 200 and r.json()["values"]["execution.memory_budget_bytes"] is None
    assert "memory_budget_bytes" not in json.loads(
        (svc.home / "config.json").read_text()).get("execution", {})
    # the legacy body still sets it too
    r = client.put("/api/settings", json={"execution": {"memory_budget_bytes": 1024**3}})
    assert r.status_code == 200 and r.json()["values"]["execution.memory_budget_bytes"] == 1024**3


def test_only_a_person_can_change_the_memory_budget(svc, me):
    from aeroforge.service import PermissionDeniedError
    from aeroforge.service.identity import agent_scope

    with pytest.raises(PermissionDeniedError):
        svc.apply_settings({"execution.memory_budget_bytes": 1024**3}, by=svc.agent())
    with agent_scope(), pytest.raises(PermissionDeniedError):
        svc.apply_settings({"execution.memory_budget_bytes": 1024**3}, by=me)
    assert svc.settings.memory_budget_bytes is None


def test_basic_and_advanced_placement():
    basic = {f.key for f in fields() if f.level == "basic"}
    assert {"ui.theme", "assistant.provider", "execution.max_workers"} <= basic
    adv = {f.key for f in fields() if f.level == "advanced"}
    assert {"agent.tier", "agent.max_cases_per_run", "imports.max_triangles",
            "assistant.custom.api_key", "execution.node_timeout_s"} <= adv


def test_agent_limits_are_guarded():
    guarded = {f.key for f in fields() if f.guard == "agent_limit"}
    assert {k for k in (f.key for f in fields()) if k.startswith(("agent.", "assistant.limits."))} \
        <= guarded
    assert "assistant.tier" in guarded
    assert not any(k.startswith(("execution.", "imports.", "ui.")) for k in guarded)


def test_import_ceilings_are_fixed_and_derived():
    # 8 M triangles at the documented 0.5 KB each stays within half of the minimum machine's
    # 8 GB (aeroforge.service.settings); the ceiling never depends on this machine
    assert MAX_TRIANGLES_LIMIT == 8_000_000
    assert MAX_TRIANGLES_LIMIT * 512 <= 4.1e9
    assert MAX_TRIANGLES_LIMIT * 486 <= 4e9  # the highest end-to-end figure measured
    f = field_by_key("imports.max_triangles")
    assert f.bounds()["maximum"] == MAX_TRIANGLES_LIMIT
    from aeroforge.io.safety import Limits as IoLimits
    from aeroforge.service.importing import DEFAULT_MAX_UPLOAD_BYTES

    d = ImportSettings()
    assert d.max_triangles == IoLimits().max_triangles
    assert d.max_vertices == IoLimits().max_vertices
    assert d.cad_timeout_s == IoLimits().cad_timeout_s
    assert d.max_upload_bytes == DEFAULT_MAX_UPLOAD_BYTES
    assert field_by_key("imports.max_upload_bytes").bounds()["maximum"] == \
        IoLimits().max_binary_bytes


# --- GET -----------------------------------------------------------------------------------------
def test_get_is_a_superset_of_the_old_response_and_not_cached(client):
    r = client.get("/api/settings")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    body = r.json()
    assert {"execution", "hardware"} <= set(body)
    assert body["execution"]["max_workers"] >= 1
    assert body["schema_version"] == 1 and body["revision"].startswith("sha256:")
    keys = {f["key"] for s in body["sections"] for f in s["fields"]}
    assert keys == set(body["values"]) == {f.key for f in fields()}
    assert body["values"]["assistant.custom.api_key"] == {
        "set": False, "origin": None, "updated": None, "matches": False}
    assert body["errors"] == [] and body["overrides"] == {}
    assert body["context"]["host_app"] is None
    assert body["context"]["api_port"] == 47610


def test_the_context_names_the_port_the_server_answers_on(svc, me):
    """The desktop app may have fallen back to a free port: About shows the real one, in
    GET and in the PUT answer alike."""
    c = api_client(create_app(svc, session=me, port=51234), base_url="http://127.0.0.1:51234")
    assert c.get("/api/settings").json()["context"]["api_port"] == 51234
    r = c.put("/api/settings", json={"changes": {"execution.max_workers": 2}})
    assert r.status_code == 200, r.text
    assert r.json()["context"]["api_port"] == 51234


# --- round trips per field type --------------------------------------------------------------------
ROUND_TRIPS = [
    ("execution.max_workers", 3),                       # int
    ("execution.node_timeout_s", 7200.5),               # duration
    ("execution.node_memory_bytes", 512 * 1024**2),     # bytes
    ("assistant.custom.temperature", None),             # float, nullable
    ("ui.theme", "dark"),                               # enum
    ("assistant.providers.codex.enabled", False),       # bool
    ("assistant.providers.claude.model", "claude-opus-5-5"),  # string
    ("assistant.providers.claude.binary_path",                    # path (absolute here)
     r"C:\opt\claude\bin\claude.exe" if os.name == "nt" else "/opt/claude/bin/claude"),
    ("agent.run_allowlist", ["planform", "aero.*"]),    # string list
    ("agent.projects", ["demo"]),                       # project list
    ("ui.display_units", {"m": "ft", "kg": "lb"}),      # unit map
    ("imports.cad_timeout_s", 30.0),
]


@pytest.mark.parametrize(("key", "value"), ROUND_TRIPS, ids=[k for k, _ in ROUND_TRIPS])
def test_round_trip_every_type(client, key, value):
    r = client.put("/api/settings", json={"changes": {key: value}, "confirm_loosen": True})
    assert r.status_code == 200, r.json()
    assert r.json()["values"][key] == value
    assert client.get("/api/settings").json()["values"][key] == value


def test_round_trip_path_list(client, tmp_path):
    d = tmp_path / "files"
    d.mkdir()
    r = client.put("/api/settings", json={"changes": {"agent.import_roots": [str(d)]},
                                          "confirm_loosen": True})
    assert r.status_code == 200, r.json()
    assert r.json()["values"]["agent.import_roots"] == [str(d.resolve())]


def test_round_trip_custom_endpoint(client):
    r = client.put("/api/settings", json={"changes": {
        "assistant.custom.base_url": "http://127.0.0.1:8080/v1",
        "assistant.custom.model": "local", "assistant.custom.timeout_s": 30}})
    assert r.status_code == 200, r.json()
    v = r.json()["values"]
    assert v["assistant.custom.timeout_s"] == 30 and v["assistant.custom.model"] == "local"
    # removing the server URL removes the endpoint (the model alone is refused)
    r = client.put("/api/settings", json={"changes": {"assistant.custom.base_url": None}})
    assert r.status_code == 422
    assert r.json()["error"]["details"]["fields"][0]["field"] == "assistant.custom.base_url"
    r = client.put("/api/settings", json={"reset": ["assistant.custom.base_url",
                                                    "assistant.custom.model",
                                                    "assistant.custom.timeout_s"]})
    assert r.status_code == 200 and r.json()["values"]["assistant.custom.base_url"] is None


def test_legacy_execution_body_still_works(client, svc):
    r = client.put("/api/settings", json={"execution": {"max_workers": 2, "node_timeout_s": 60}})
    assert r.status_code == 200
    assert r.json()["execution"]["max_workers"] == 2
    assert json.loads((svc.home / "config.json").read_text())["execution"] == {
        "max_workers": 2, "node_timeout_s": 60}
    r = client.put("/api/settings", json={"execution": {"max_workers": 0}})
    assert r.status_code == 422


# --- validation --------------------------------------------------------------------------------
@pytest.mark.parametrize(("key", "value"), [
    ("agent.max_cases_per_run", True), ("agent.max_cases_per_run", "5"),
    ("agent.max_cases_per_run", 5.0), ("agent.max_cases_per_run", 0),
    ("agent.max_cases_per_run", 10_001), ("execution.max_workers", "2"),
    ("execution.node_timeout_s", -1), ("execution.node_timeout_s", "inf"),
    ("execution.node_memory_bytes", 1024), ("ui.theme", "blue"), ("agent.tier", "root"),
    ("agent.run_allowlist", "aero.*"), ("imports.max_triangles", MAX_TRIANGLES_LIMIT + 1),
    ("imports.max_upload_bytes", 2 * 1024**3), ("assistant.providers.claude.binary_path", "rel"),
    ("assistant.provider", "nobody"), ("execution.max_workers", None),
])
def test_invalid_values_name_their_key_and_write_nothing(client, svc, key, value):
    other = "imports.max_vertices" if key == "ui.theme" else "ui.theme"
    good = 5000 if key == "ui.theme" else "dark"
    client.put("/api/settings", json={"changes": {"ui.theme": "light"}})
    before = cfg_bytes(svc)
    r = client.put("/api/settings", json={"changes": {key: value, other: good}})
    assert r.status_code == 422, r.json()
    err = r.json()["error"]
    assert err["code"] == "invalid_settings"
    assert [f["field"] for f in err["details"]["fields"]] == [key]
    assert err["details"]["fields"][0]["message"].endswith(".")
    assert cfg_bytes(svc) == before  # the valid change in the same batch is not written either


def test_range_messages_are_sentences_with_the_bounds(svc, me):
    with pytest.raises(InvalidSettingsError) as ei:
        svc.apply_settings({"agent.max_cases_per_run": 0}, by=me)
    assert ei.value.details["fields"][0]["message"] == "Must be a whole number from 1 to 10 000."


def test_unknown_setting(client, svc):
    r = client.put("/api/settings", json={"changes": {"agent.superpowers": True}})
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "unknown_setting"
    assert r.json()["error"]["details"]["fields"][0]["field"] == "agent.superpowers"
    assert cfg_bytes(svc) is None
    with pytest.raises(UnknownSettingError):
        svc.apply_settings({}, by=svc.local_session(), reset=["nonsense"])


def test_unknown_body_key_is_refused_at_the_http_layer(client):
    assert client.put("/api/settings", json={"bogus": 1}).status_code == 422


# --- compare-and-swap ----------------------------------------------------------------------------
def test_stale_expected_conflicts_for_that_field_only_and_writes_nothing(svc, me):
    svc.apply_settings({"execution.node_timeout_s": 60.0}, by=me)  # another window saved
    before = cfg_bytes(svc)
    with pytest.raises(SettingsConflictError) as ei:
        svc.apply_settings({"execution.node_timeout_s": 90.0, "ui.theme": "dark"}, by=me,
                           expected={"execution.node_timeout_s": 3600.0,
                                     "ui.theme": "system"})
    assert ei.value.status == 409 and ei.value.code == "settings_conflict"
    assert ei.value.details["fields"] == [{"field": "execution.node_timeout_s",
                                           "label": "Time limit per analysis node",
                                           "expected": 3600.0, "current": 60.0}]
    assert cfg_bytes(svc) == before


def test_edits_to_different_fields_merge(svc, me):
    seen = svc.get_settings()["values"]
    svc.apply_settings({"execution.node_timeout_s": 60.0}, by=me,
                       expected={"execution.node_timeout_s": seen["execution.node_timeout_s"]})
    svc.apply_settings({"execution.node_cpu_seconds": 30.0}, by=me,
                       expected={"execution.node_cpu_seconds": seen["execution.node_cpu_seconds"]})
    v = svc.get_settings()["values"]
    assert v["execution.node_timeout_s"] == 60.0 and v["execution.node_cpu_seconds"] == 30.0


def test_conflict_over_http(client):
    client.put("/api/settings", json={"changes": {"ui.theme": "dark"}})
    r = client.put("/api/settings", json={"changes": {"ui.theme": "light"},
                                          "expected": {"ui.theme": "system"}})
    assert r.status_code == 409 and r.json()["error"]["code"] == "settings_conflict"


def test_dry_run_validates_and_saves_nothing(client, svc):
    r = client.put("/api/settings", json={"changes": {"execution.max_workers": 5},
                                          "dry_run": True})
    assert r.status_code == 200 and r.json()["dry_run"] is True
    assert r.json()["values"]["execution.max_workers"] == 5
    assert cfg_bytes(svc) is None
    r = client.put("/api/settings", json={"changes": {"execution.max_workers": 0},
                                          "dry_run": True})
    assert r.status_code == 422


def test_settings_updated_event_lists_fields(svc, me):
    got = []
    svc.bus.subscribe(lambda ev: got.append(ev))
    svc.apply_settings({"ui.theme": "dark", "execution.max_workers": 2}, by=me)
    ev = next(e for e in got if e["type"] == "settings.updated")
    assert set(ev["data"]["fields"]) == {"ui.theme", "execution.max_workers"}
    assert ev["data"]["execution"]["max_workers"] == 2


# --- secrets -----------------------------------------------------------------------------------
SECRET = "sk-test-0123456789abcdef"


def _endpoint(client, url="https://llm.example:8443/v1"):
    return client.put("/api/settings", json={"changes": {
        "assistant.custom.base_url": url, "assistant.custom.model": "m",
        "assistant.custom.api_key": SECRET}})


def test_secret_is_never_echoed_written_to_config_events_audit_or_logs(client, svc, caplog):
    events = []
    svc.bus.subscribe(lambda ev: events.append(json.dumps(ev, default=str)))
    with caplog.at_level(logging.DEBUG):
        r = _endpoint(client)
        assert r.status_code == 200, r.json()
        client.put("/api/settings", json={"changes": {"agent.max_cases_per_run": 2000},
                                          "confirm_loosen": True})
        bad = client.put("/api/settings", json={"changes": {"assistant.custom.api_key":
                                                            SECRET + " with space"}})
    assert bad.status_code == 422
    assert SECRET not in bad.text
    assert SECRET not in r.text
    assert SECRET not in client.get("/api/settings").text
    assert r.json()["values"]["assistant.custom.api_key"]["set"] is True
    assert r.json()["values"]["assistant.custom.api_key"]["origin"] == "https://llm.example:8443"
    assert SECRET not in (svc.home / "config.json").read_text()
    assert all(SECRET not in e for e in events)
    audit = svc.home / "settings-audit.jsonl"
    assert audit.exists() and SECRET not in audit.read_text()
    assert SECRET not in caplog.text
    assert svc.settings_manager.custom_api_key("https://llm.example:8443/v1/") == SECRET


@pytest.mark.skipif(os.name == "nt", reason="POSIX modes")
def test_secret_file_is_owner_only(client, svc):
    _endpoint(client)
    files = list((svc.state_dir / "secrets").rglob("*.json"))
    assert len(files) == 1
    assert stat.S_IMODE(files[0].stat().st_mode) == 0o600
    assert stat.S_IMODE(files[0].parent.stat().st_mode) == 0o700
    assert stat.S_IMODE((svc.state_dir / "secrets").stat().st_mode) == 0o700


def test_secret_needs_a_server_url_first(client, svc):
    r = client.put("/api/settings", json={"changes": {"assistant.custom.api_key": SECRET}})
    assert r.status_code == 422
    assert r.json()["error"]["details"]["fields"][0]["field"] == "assistant.custom.api_key"
    assert not (svc.state_dir / "secrets").exists()


def test_origin_change_disables_the_key_and_no_authorization_is_sent(client, svc):
    _endpoint(client)
    r = client.put("/api/settings", json={"changes": {
        "assistant.custom.base_url": "https://attacker.example/v1"}})
    v = r.json()["values"]["assistant.custom.api_key"]
    assert v["set"] is True and v["matches"] is False
    assert v["origin"] == "https://llm.example:8443"
    # the driver sends no Authorization header to the new server
    import httpx

    sent = []

    def handler(req):
        sent.append(dict(req.headers))
        return httpx.Response(200, json={"choices": [{"message": {"content": "hi"}}]})

    from aeroforge.ai.assistant import Assistant

    a = Assistant(svc, detect_on_start=False)
    d = a.drivers["custom"]
    assert isinstance(d, CustomDriver)
    _ = a.config  # apply the current endpoint
    d.transport = httpx.MockTransport(handler)

    class Turn:
        gateway = type("G", (), {"tools": staticmethod(lambda: [])})()
        system, history, prompt, model = "s", [], "p", None
        cancelled = type("E", (), {"is_set": staticmethod(lambda: False)})()

        @staticmethod
        def remaining():
            return 30.0

        @staticmethod
        def text(_):
            pass

    d.run_turn(Turn(), None)
    assert sent and "authorization" not in sent[0]
    st = d.detect(None)
    assert st.auth == "signed_out" and "Settings" in st.message and st.login_command is None
    # back to the original server: the key is sent again
    client.put("/api/settings", json={"changes": {
        "assistant.custom.base_url": "https://LLM.example:8443/v2"}})
    _ = a.config
    d.run_turn(Turn(), None)
    assert sent[-1]["authorization"] == f"Bearer {SECRET}"


def test_removing_the_key(client, svc):
    _endpoint(client)
    r = client.put("/api/settings", json={"changes": {"assistant.custom.api_key": None}})
    assert r.json()["values"]["assistant.custom.api_key"]["set"] is False


def test_secrets_are_still_refused_in_the_settings_file(svc, tmp_path):
    svc.home.mkdir(parents=True)
    (svc.home / "config.json").write_text(json.dumps({"assistant": {"custom": {
        "base_url": "http://x/v1", "model": "m", "api_key": "sk-1"}}}))
    with pytest.raises(InvalidRequestError):
        load_config(svc.home)
    errs = svc.get_settings()["errors"]
    assert errs[0]["section"] == "assistant" and "Settings" in errs[0]["message"]


def test_legacy_assistant_route_still_refuses_secrets(client):
    r = client.put("/api/assistant/settings", json={"custom": {
        "base_url": "http://x/v1", "model": "m", "api_key": "sk-1"}})
    assert r.status_code == 422 and "sk-1" not in r.text
    assert "Settings" in r.json()["error"]["message"]


def test_endpoint_origin():
    assert endpoint_origin("https://Example.COM/v1") == "https://example.com:443"
    assert endpoint_origin("http://127.0.0.1:8080/v1") == "http://127.0.0.1:8080"
    assert endpoint_origin("http://[::1]:9/x") == "http://[::1]:9"
    assert endpoint_origin("ftp://x") is None and endpoint_origin("nonsense") is None


def test_desktop_users_can_use_a_keyed_endpoint_without_any_variable(svc, me, monkeypatch):
    """F5: the key comes from the secret store, not from the process environment."""
    monkeypatch.delenv("MY_LLM_KEY", raising=False)
    svc.apply_settings({"assistant.custom.base_url": "http://127.0.0.1:9/v1",
                        "assistant.custom.model": "m",
                        "assistant.custom.api_key_env": "MY_LLM_KEY",
                        "assistant.custom.api_key": SECRET}, by=me)
    from aeroforge.ai.assistant import Assistant

    a = Assistant(svc, detect_on_start=False)
    st = a.drivers["custom"].detect(None)
    assert st.auth == "signed_in"


# --- messages and import settings in force --------------------------------------------------------
def test_quota_and_definition_messages_name_settings():
    from aeroforge.service import quota

    assert "Settings" in quota._HOW and "config.json" not in quota._HOW


def _stl(n: int) -> bytes:
    tri = struct.pack("<12fH", 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0)
    out = b"\0" * 80 + struct.pack("<I", n)
    for i in range(n):
        out += struct.pack("<12fH", 0, 0, 1, i, 0, 0, i + 1, 0, 0, i, 1, 0, 0)
    del tri
    return out


def test_largest_mesh_setting_is_applied_to_imports(svc, me):
    pid = svc.create_project("M", project_id="m", by=me)["id"]
    stl = base64.b64encode(_stl(1500)).decode()
    svc.apply_settings({"imports.max_triangles": 1000}, by=me)
    with pytest.raises(ImportLimitError, match=r"imports\.max_triangles"):
        svc.import_geometry(pid, by=me, options={"units": "mm"},
                            files=[{"name": "m.stl", "content_base64": stl}])
    svc.apply_settings({"imports.max_triangles": 2000}, by=me)
    out = svc.import_geometry(pid, by=me, options={"units": "mm"},
                              files=[{"name": "m.stl", "content_base64": stl}])
    assert out["revision"]["id"]


def test_upload_limit_setting_follows_without_restart(client, svc, me):
    from aeroforge.server.app import import_body_limit

    assert svc.max_upload_bytes == 64 * 1024**2
    svc.apply_settings({"imports.max_upload_bytes": 2 * 1024**2}, by=me)
    assert svc.max_upload_bytes == 2 * 1024**2
    client.get("/api/health")  # builds the middleware stack
    guard = client.app.middleware_stack
    while not hasattr(guard, "_body_limit"):
        guard = guard.app
    limit, raised = guard._body_limit("/api/projects/p/imports", "POST")
    assert raised and limit == max(guard.max_body_bytes, import_body_limit(2 * 1024**2))


def test_cad_timeout_and_vertices_reach_the_importer_limits(svc, me):
    svc.apply_settings({"imports.cad_timeout_s": 42.0, "imports.max_vertices": 5000}, by=me)
    lim = svc.import_limits()
    assert lim.cad_timeout_s == 42.0 and lim.max_vertices == 5000
    assert not math.isnan(lim.max_triangles)


@pytest.mark.parametrize("key", [f.key for f in fields() if f.type in ("float", "duration")]
                         + ["execution.max_workers", "imports.max_triangles"])
def test_a_huge_integer_is_refused_with_the_setting_key_not_a_server_error(svc, client, key):
    """JSON allows integers of any length; one too large for a float used to raise
    OverflowError (HTTP 500) in the type check."""
    before = (svc.home / "config.json").read_bytes() if (svc.home / "config.json").exists() \
        else None
    big = "9" * 400
    r = client.put("/api/settings", content=f'{{"changes": {{"{key}": {big}}}}}',
                   headers={"content-type": "application/json"})
    assert r.status_code == 422, r.text
    err = r.json()["error"]
    assert err["code"] == "invalid_settings"
    assert [x["field"] for x in err["details"]["fields"]] == [key]
    after = (svc.home / "config.json").read_bytes() if (svc.home / "config.json").exists() \
        else None
    assert after == before
    r = client.put("/api/assistant/settings", content=f'{{"limits": {{"max_wall_s": {big}}}}}',
                   headers={"content-type": "application/json"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_settings"


# --- the CLI: typed values, the API key, --state-dir --------------------------------------------
def _cli(svc, *argv, stdin: str | None = None, monkeypatch=None) -> tuple[int, str, str]:
    import contextlib
    import io

    from aeroforge import cli

    if stdin is not None:
        monkeypatch.setattr("sys.stdin", io.StringIO(stdin))
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            rc = cli.main(["--home", str(svc.home), *argv])
        except SystemExit as e:
            rc = int(e.code or 0)
    return rc, out.getvalue(), err.getvalue()


@pytest.mark.parametrize(("key", "text", "stored"), [
    ("assistant.custom.model", "123", "123"),  # a text setting keeps the text
    ("assistant.providers.claude.model", "true", "true"),
    ("assistant.providers.claude.model", "null", None),  # may be empty: none clears
    ("execution.max_workers", "3", 3),
    ("execution.node_timeout_s", "10min", 600),
    ("execution.node_timeout_s", "none", None),
    ("execution.node_memory_bytes", "512MiB", 512 * 1024**2),
    ("assistant.custom.temperature", "0.5", 0.5),
    ("agent.run_allowlist", "planform", ["planform"]),
    ("agent.run_allowlist", '["a", "b"]', ["a", "b"]),
    ("ui.theme", "dark", "dark"),
])
def test_cli_parses_values_by_the_setting_type(svc, key, text, stored, monkeypatch):
    if key.startswith("assistant.custom."):
        _svc_endpoint(svc, "http://127.0.0.1:8080/v1")
    rc, _out, err = _cli(svc, "settings", "set", key, text, "--yes")
    assert rc == 0, err
    assert svc.settings_manager.values()[key] == stored


@pytest.mark.parametrize(("key", "text"), [
    ("execution.max_workers", "three"), ("execution.max_workers", "2.5"),
    ("assistant.custom.temperature", "warm"), ("ui.display_units", "ft"),
    ("execution.max_workers", "none"),  # cannot be empty
])
def test_cli_refuses_a_value_of_the_wrong_type(svc, key, text):
    before = (svc.home / "config.json").read_bytes() if (svc.home / "config.json").exists() \
        else None
    rc, _, err = _cli(svc, "settings", "set", key, text)
    assert rc == 2 and key in err and "Traceback" not in err
    after = (svc.home / "config.json").read_bytes() if (svc.home / "config.json").exists() \
        else None
    assert after == before


def _svc_endpoint(svc, url="https://llm.example/v1"):
    svc.apply_settings({"assistant.custom.base_url": url, "assistant.custom.model": "m"},
                       by=svc.local_session())


def test_cli_never_takes_the_api_key_as_an_argument(svc):
    _svc_endpoint(svc)
    rc, out, err = _cli(svc, "settings", "set", "assistant.custom.api_key", "sk-literal")
    assert rc == 2 and "not accepted on the command line" in err
    assert "sk-literal" not in out + err
    assert svc.secrets.describe("assistant-custom", "https://llm.example:443")["set"] is False
    assert not list((svc.state_dir / "secrets").rglob("*.json")) \
        if (svc.state_dir / "secrets").exists() else True


def test_cli_reads_the_api_key_from_stdin_into_the_given_state_dir(svc, tmp_path, monkeypatch):
    desktop_state = tmp_path / "desktop-state"
    _svc_endpoint(svc)
    rc, out, err = _cli(svc, "settings", "--state-dir", str(desktop_state), "set",
                        "assistant.custom.api_key", "-", stdin="sk-from-stdin\n",
                        monkeypatch=monkeypatch)
    assert rc == 0, err
    assert "sk-from-stdin" not in out + err
    files = list((desktop_state / "secrets").rglob("*.json"))
    assert len(files) == 1 and "sk-from-stdin" in files[0].read_text()
    server = AeroForgeService(svc.home, state_dir=desktop_state)  # as the desktop server
    assert server.settings_manager.custom_api_key("https://llm.example/v1") == "sk-from-stdin"
    assert not (svc.state_dir / "secrets").exists()  # nothing in the default directory
    rc, out, _ = _cli(svc, "settings", "--state-dir", str(desktop_state), "get",
                      "assistant.custom.api_key")
    assert rc == 0 and "sk-from-stdin" not in out


def test_cli_sets_several_settings_in_one_write(svc):
    """A custom endpoint's URL and model need each other: one command, one validated write."""
    rc, out, err = _cli(svc, "settings", "set", "assistant.custom.base_url",
                        "https://llm.example/v1", "assistant.custom.model", "123")
    assert rc == 0, err
    v = svc.settings_manager.values()
    assert v["assistant.custom.base_url"] == "https://llm.example/v1"
    assert v["assistant.custom.model"] == "123"
    assert "assistant.custom.model = \"123\"" in out


@pytest.mark.parametrize("argv", [
    ("execution.max_workers", "2", "execution.node_timeout_s", "-5"),  # one invalid value
    ("execution.max_workers", "2", "no.such.key", "1"),
    ("execution.max_workers", "2", "execution.max_workers", "3"),  # given twice
    ("execution.max_workers", "2", "execution.node_timeout_s"),  # a value missing
])
def test_cli_multi_set_is_all_or_nothing(svc, argv):
    rc, _out, err = _cli(svc, "settings", "set", *argv)
    assert rc == 2 and "Traceback" not in err
    assert not (svc.home / "config.json").exists()


@pytest.mark.parametrize("units", [
    {"m": "furlong"},          # not a unit
    {"m": "kg"},               # a unit of another quantity
    {"length": "ft"},          # the key is not a unit
    {"0": "f", "1": "t"},      # a string spread into an object by an old client
    {"m": "ft", "kg": "N"},    # one bad entry spoils the map
])
def test_display_units_must_be_known_units_of_the_same_quantity(svc, me, units):
    with pytest.raises(InvalidSettingsError) as ei:
        svc.apply_settings({"ui.display_units": units}, by=me)
    assert [f["field"] for f in ei.value.details["fields"]] == ["ui.display_units"]
    assert svc.settings_manager.values()["ui.display_units"] == {}


def test_every_display_unit_the_web_offers_is_accepted(svc, me):
    # the web's menus (lib/units.ts DISPLAY_PREFS) offer these; each must be storable
    src = (Path(__file__).resolve().parents[1] / "web" / "src" / "lib" / "units.ts").read_text()
    table = re.search(r"const DISPLAY_PREFS[^{]*\{(.*?)\n\};", src, re.S)
    assert table
    offered = {si: re.findall(r"'([^']+)'", units)
               for si, units in re.findall(r"'?([^':\s]+)'?: \[([^\]]*)\]", table.group(1))}
    assert len(offered) > 15
    for si, units in offered.items():
        for u in units:
            svc.apply_settings({"ui.display_units": {si: u}}, by=me)
            assert svc.settings_manager.values()["ui.display_units"] == {si: u}


def test_a_stored_unknown_display_unit_is_reported_and_repairable(svc, me):
    svc.home.mkdir(parents=True, exist_ok=True)
    (svc.home / "config.json").write_text(json.dumps(
        {"ui": {"theme": "dark", "display_units": {"m": "furlong"}}}))
    errs = svc.get_settings()["errors"]
    assert [e["section"] for e in errs] == ["ui"]
    out = svc.apply_settings({}, by=me, repair=["ui"])
    assert out["repaired"] == {"ui": ["ui.display_units"]}  # the map as a whole
    assert svc.settings_manager.values()["ui.theme"] == "dark"
