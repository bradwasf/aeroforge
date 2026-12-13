"""Repairing an invalid settings section (``PUT /api/settings`` with ``repair``): only the keys
that do not validate are dropped, the others are kept; the same authority, confirmation, audit
and invalid-copy rules apply as to any other write."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
import service_toy_plugins as TP
from api_client import api_client

from aeroforge.server.app import create_app
from aeroforge.service import AeroForgeService
from aeroforge.service.config_file import ConfigFile
from aeroforge.service.errors import PermissionDeniedError
from aeroforge.service.identity import agent_scope
from aeroforge.service.settings_manager import (
    ConfirmationRequiredError,
    InvalidSettingsError,
    UnknownSettingError,
)
from aeroforge.service.tools import AgentPermissions

sys.path.insert(0, str(Path(__file__).parent))
from test_settings_api import _cli


@pytest.fixture
def svc(tmp_path):
    return AeroForgeService(tmp_path / "home", plugins=TP.plugins(), state_dir=tmp_path / "state")


@pytest.fixture
def me(svc):
    return svc.local_session()


@pytest.fixture
def client(svc, me):
    return api_client(create_app(svc, session=me))


def write(svc, doc) -> str:
    svc.home.mkdir(parents=True, exist_ok=True)
    text = json.dumps(doc)
    (svc.home / "config.json").write_text(text)
    return text


def cfg(svc):
    return json.loads((svc.home / "config.json").read_text())


def errors(svc):
    return {e["section"]: [f["field"] for f in e["fields"]] for e in svc.get_settings()["errors"]}


def test_an_unknown_key_is_dropped_and_every_valid_key_kept(svc, me):
    bad = write(svc, {"agent": {"max_cases_per_run": 10, "tier": "read", "bogus": 1},
                      "ui": {"theme": "dark"}, "x-other": {"keep": True}})
    assert errors(svc) == {"agent": ["agent.bogus"]}
    out = svc.apply_settings({}, by=me, repair=["agent"])
    # nothing loosened (the stored limits stay as written), so no confirmation was needed
    assert out["repaired"] == {"agent": ["agent.bogus"]}
    assert cfg(svc) == {"agent": {"max_cases_per_run": 10, "tier": "read"},
                        "ui": {"theme": "dark"}, "x-other": {"keep": True}}
    assert out["errors"] == []
    assert out["values"]["agent.max_cases_per_run"] == 10
    copies = ConfigFile(svc.home).invalid_copies()
    assert len(copies) == 1 and copies[0].read_text() == bad


def test_a_bad_value_that_falls_back_to_a_looser_default_needs_confirmation(svc, me):
    write(svc, {"agent": {"max_cases_per_run": -5, "max_nodes_per_run": 7}})
    before = (svc.home / "config.json").read_bytes()
    with pytest.raises(ConfirmationRequiredError) as e:
        svc.apply_settings({}, by=me, repair=["agent"])
    looser = e.value.details["fields"]
    assert [x["field"] for x in looser] == ["agent.max_cases_per_run"]
    default = AgentPermissions().max_cases_per_run
    assert looser[0]["old"] == -5 and looser[0]["new"] == default
    assert looser[0]["consequence"]
    assert (svc.home / "config.json").read_bytes() == before  # nothing written
    out = svc.apply_settings({}, by=me, repair=["agent"], confirm_loosen=True)
    assert out["repaired"] == {"agent": ["agent.max_cases_per_run"]}
    assert cfg(svc) == {"agent": {"max_nodes_per_run": 7}}


def test_dropping_a_key_that_tightens_needs_no_confirmation(svc, me):
    # import_roots falls back to [] (no folder): stricter than any list, never a loosening
    write(svc, {"agent": {"import_roots": "not a list", "max_cases_per_run": 3}})
    out = svc.apply_settings({}, by=me, repair=["agent"])
    assert out["repaired"] == {"agent": ["agent.import_roots"]}
    assert cfg(svc) == {"agent": {"max_cases_per_run": 3}}


def test_a_bad_list_item_is_dropped_not_the_whole_list(svc, me, tmp_path):
    ok = tmp_path / "data"
    ok.mkdir()
    write(svc, {"agent": {"run_allowlist": ["aero.*", 5, "planform", 7]}})
    assert errors(svc)
    out = svc.apply_settings({}, by=me, repair=["agent"])
    assert sorted(out["repaired"]["agent"]) == ["agent.run_allowlist.1", "agent.run_allowlist.3"]
    assert cfg(svc) == {"agent": {"run_allowlist": ["aero.*", "planform"]}}


def test_a_section_that_is_not_an_object_is_dropped_whole(svc, me):
    write(svc, {"imports": 5, "ui": {"theme": "light"}})
    out = svc.apply_settings({}, by=me, repair=["imports"])
    assert out["repaired"] == {"imports": ["imports"]}
    assert cfg(svc) == {"ui": {"theme": "light"}}


def test_nested_assistant_keys(svc, me):
    write(svc, {"assistant": {"provider": "claude", "limits": {"max_runs": 5, "nope": 1},
                              "providers": {"claude": {"model": "m", "bad": True}}}})
    out = svc.apply_settings({}, by=me, repair=["assistant"])
    assert sorted(out["repaired"]["assistant"]) == ["assistant.limits.nope",
                                                    "assistant.providers.claude.bad"]
    assert cfg(svc)["assistant"] == {"provider": "claude", "limits": {"max_runs": 5},
                                     "providers": {"claude": {"model": "m"}}}


def test_a_valid_section_is_left_alone(svc, me):
    write(svc, {"ui": {"theme": "dark"}})
    out = svc.apply_settings({}, by=me, repair=["ui"])
    assert out["repaired"] == {}
    assert cfg(svc) == {"ui": {"theme": "dark"}}
    assert ConfigFile(svc.home).invalid_copies() == []


def test_an_unreadable_file_cannot_be_repaired_only_reset(svc, me):
    svc.home.mkdir(parents=True)
    (svc.home / "config.json").write_text("{not json")
    with pytest.raises(InvalidSettingsError):
        svc.apply_settings({}, by=me, repair=["agent"])
    assert (svc.home / "config.json").read_text() == "{not json"


def test_unknown_section(svc, me):
    with pytest.raises(UnknownSettingError):
        svc.apply_settings({}, by=me, repair=["nope"])


def test_dry_run_reports_what_would_be_dropped_and_writes_nothing(client, svc):
    bad = write(svc, {"execution": {"max_workers": "many", "node_timeout_s": 60}})
    r = client.put("/api/settings", json={"repair": ["execution"], "dry_run": True})
    assert r.status_code == 200, r.json()
    assert r.json()["repaired"] == {"execution": ["execution.max_workers"]}
    assert r.json()["dry_run"] is True
    assert (svc.home / "config.json").read_text() == bad
    r = client.put("/api/settings", json={"repair": ["execution"]})
    assert r.status_code == 200, r.json()
    assert cfg(svc) == {"execution": {"node_timeout_s": 60}}
    assert r.json()["errors"] == []


def test_confirmation_over_http(client, svc):
    write(svc, {"agent": {"tier": "superuser"}})
    r = client.put("/api/settings", json={"repair": ["agent"]})
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "confirmation_required"
    r = client.put("/api/settings", json={"repair": ["agent"], "confirm_loosen": True})
    assert r.status_code == 200


def test_repair_is_audited_and_published(svc, me):
    write(svc, {"agent": {"max_cases_per_run": 10, "bogus": 1}})
    events = []
    svc.bus.subscribe(lambda ev: events.append(ev))
    svc.apply_settings({}, by=me, repair=["agent"])
    ev = next(e for e in events if e["type"] == "settings.updated")
    assert ev["data"]["repaired"] == ["agent"]
    entries = svc.settings_manager.audit_entries()
    assert entries[-1]["changes"] == [{"field": "agent.bogus", "repair": "agent",
                                       "dropped": True, "loosened": False}]
    assert entries[-1]["by"] == me.user


def test_repair_is_human_only(svc, me):
    bad = write(svc, {"agent": {"bogus": 1}})
    with pytest.raises(PermissionDeniedError):
        svc.apply_settings({}, by=svc.agent(), repair=["agent"])
    with agent_scope(), pytest.raises(PermissionDeniedError):
        svc.apply_settings({}, by=me, repair=["agent"])
    assert (svc.home / "config.json").read_text() == bad


def test_cli_repair(svc):
    write(svc, {"imports": {"bogus": 1, "max_triangles": 2000}})
    rc, out, err = _cli(svc, "settings", "repair", "imports")
    assert rc == 0, err
    assert "imports.bogus" in out
    assert cfg(svc) == {"imports": {"max_triangles": 2000}}
    rc, _out, err = _cli(svc, "settings", "repair", "imports.max_triangles")
    assert rc == 2 and "section" in err
