"""Repairing an invalid settings section (``PUT /api/settings`` with ``repair``): only the keys
that do not validate are dropped, the others are kept; the same authority, confirmation, audit
and invalid-copy rules apply as to any other write. Like any write over an invalid section, a
repair lets AI agents run again under that section's limits, so every agent limit in it needs
the confirmation."""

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
from aeroforge.service.settings_schema import fields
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
    out = svc.apply_settings({}, by=me, repair=["agent"], confirm_loosen=True)
    assert out["repaired"] == {"agent": ["agent.bogus"]}
    assert cfg(svc) == {"agent": {"max_cases_per_run": 10, "tier": "read"},
                        "ui": {"theme": "dark"}, "x-other": {"keep": True}}
    assert out["errors"] == []
    assert out["values"]["agent.max_cases_per_run"] == 10
    copies = ConfigFile(svc.home).invalid_copies()
    assert len(copies) == 1 and copies[0].read_text() == bad


AGENT_LIMITS = sorted(f.key for f in fields()
                      if f.guard == "agent_limit" and f.config_section == "agent")
ASSISTANT_LIMITS = sorted(f.key for f in fields()
                          if f.guard == "agent_limit" and f.config_section == "assistant")
INVALID = ("AI agents cannot run while these settings are invalid; saving lets them run again "
           "with this value.")


def refused(svc, me, section) -> list[dict]:
    """The repair of ``section`` without confirmation: refused, nothing written."""
    before = (svc.home / "config.json").read_bytes()
    with pytest.raises(ConfirmationRequiredError) as e:
        svc.apply_settings({}, by=me, repair=[section])
    assert (svc.home / "config.json").read_bytes() == before
    return e.value.details["fields"]


def test_every_agent_limit_of_a_repaired_section_needs_confirmation(svc, me):
    # the review's reproducer: a junk key next to a loose tier and a high limit. Agents were
    # stopped by the invalid section; repairing it would let them run with these values.
    write(svc, {"agent": {"max_cases_per_run": 10000, "tier": "agent", "junk": 1}})
    looser = refused(svc, me, "agent")
    assert sorted(x["field"] for x in looser) == AGENT_LIMITS
    assert {x["consequence"] for x in looser} == {INVALID}
    by = {x["field"]: x for x in looser}
    assert by["agent.max_cases_per_run"]["new"] == 10000
    assert by["agent.tier"]["new"] == "agent"
    out = svc.apply_settings({}, by=me, repair=["agent"], confirm_loosen=True)
    assert out["repaired"] == {"agent": ["agent.junk"]}
    assert cfg(svc) == {"agent": {"max_cases_per_run": 10000, "tier": "agent"}}
    entry = svc.settings_manager.audit_entries()[-1]
    assert entry["confirmed"] is True
    assert sorted(c["field"] for c in entry["changes"]) == sorted([*AGENT_LIMITS, "agent.junk"])
    assert all(c["loosened"] for c in entry["changes"] if c["field"] != "agent.junk")


def test_a_reset_and_a_repair_of_an_invalid_section_ask_the_same(svc, me):
    write(svc, {"agent": {"max_cases_per_run": 10000, "tier": "agent", "junk": 1}})
    with pytest.raises(ConfirmationRequiredError) as e:
        svc.apply_settings({}, by=me, reset=["agent"])
    assert sorted(x["field"] for x in e.value.details["fields"]) == AGENT_LIMITS
    assert sorted(x["field"] for x in refused(svc, me, "agent")) == AGENT_LIMITS


def test_a_misspelled_stricter_key_is_not_a_quiet_fallback(svc, me):
    # max_case_per_run: 10 is unknown and dropped; the limit falls back to the default
    write(svc, {"agent": {"max_case_per_run": 10}})
    looser = refused(svc, me, "agent")
    by = {x["field"]: x for x in looser}
    assert by["agent.max_cases_per_run"]["new"] == AgentPermissions().max_cases_per_run
    svc.apply_settings({}, by=me, repair=["agent"], confirm_loosen=True)
    assert "agent" not in cfg(svc)


def test_an_agent_section_that_is_not_an_object_needs_confirmation(svc, me):
    write(svc, {"agent": "strict", "ui": {"theme": "dark"}})
    assert sorted(x["field"] for x in refused(svc, me, "agent")) == AGENT_LIMITS
    out = svc.apply_settings({}, by=me, repair=["agent"], confirm_loosen=True)
    assert out["repaired"] == {"agent": ["agent"]}
    assert cfg(svc) == {"ui": {"theme": "dark"}}


def test_a_sub_object_that_is_not_an_object_needs_confirmation(svc, me):
    write(svc, {"assistant": {"provider": "claude", "limits": 3}})
    assert sorted(x["field"] for x in refused(svc, me, "assistant")) == ASSISTANT_LIMITS
    out = svc.apply_settings({}, by=me, repair=["assistant"], confirm_loosen=True)
    assert out["repaired"] == {"assistant": ["assistant.limits"]}
    assert cfg(svc)["assistant"] == {"provider": "claude"}


def test_a_bad_value_that_falls_back_to_a_looser_default_needs_confirmation(svc, me):
    write(svc, {"agent": {"max_cases_per_run": -5, "max_nodes_per_run": 7}})
    looser = refused(svc, me, "agent")
    by = {x["field"]: x for x in looser}
    default = AgentPermissions().max_cases_per_run
    assert by["agent.max_cases_per_run"]["old"] == -5
    assert by["agent.max_cases_per_run"]["new"] == default
    out = svc.apply_settings({}, by=me, repair=["agent"], confirm_loosen=True)
    assert out["repaired"] == {"agent": ["agent.max_cases_per_run"]}
    assert cfg(svc) == {"agent": {"max_nodes_per_run": 7}}


def test_a_section_without_agent_limits_needs_no_confirmation(svc, me):
    write(svc, {"imports": {"max_triangles": "lots", "bogus": 1}})
    out = svc.apply_settings({}, by=me, repair=["imports"])
    assert sorted(out["repaired"]["imports"]) == ["imports.bogus", "imports.max_triangles"]
    assert "imports" not in cfg(svc)


def test_a_dropped_key_that_tightens_is_kept_out(svc, me):
    # import_roots falls back to [] (no folder)
    write(svc, {"agent": {"import_roots": "not a list", "max_cases_per_run": 3}})
    out = svc.apply_settings({}, by=me, repair=["agent"], confirm_loosen=True)
    assert out["repaired"] == {"agent": ["agent.import_roots"]}
    assert cfg(svc) == {"agent": {"max_cases_per_run": 3}}


def test_a_bad_list_item_is_dropped_not_the_whole_list(svc, me, tmp_path):
    ok = tmp_path / "data"
    ok.mkdir()
    write(svc, {"agent": {"run_allowlist": ["aero.*", 5, "planform", 7]}})
    assert errors(svc)
    out = svc.apply_settings({}, by=me, repair=["agent"], confirm_loosen=True)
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
    out = svc.apply_settings({}, by=me, repair=["assistant"], confirm_loosen=True)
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
    write(svc, {"agent": {"max_cases_per_run": -5, "bogus": 1}})
    events = []
    svc.bus.subscribe(lambda ev: events.append(ev))
    svc.apply_settings({}, by=me, repair=["agent"], confirm_loosen=True)
    ev = next(e for e in events if e["type"] == "settings.updated")
    assert ev["data"]["repaired"] == ["agent"]
    entry = svc.settings_manager.audit_entries()[-1]
    assert entry["by"] == me.user and entry["confirmed"] is True
    changes = entry["changes"]
    # each field once: the dropped limit on its own entry, loosened, marked as dropped
    assert len({c["field"] for c in changes}) == len(changes)
    by = {c["field"]: c for c in changes}
    assert by["agent.bogus"] == {"field": "agent.bogus", "repair": "agent", "dropped": True,
                                 "loosened": False}
    assert by["agent.max_cases_per_run"] == {
        "field": "agent.max_cases_per_run", "old": -5,
        "new": AgentPermissions().max_cases_per_run, "loosened": True, "repair": "agent",
        "dropped": True}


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


def test_cli_repair_of_agent_limits_needs_yes(svc):
    bad = write(svc, {"agent": {"max_cases_per_run": 10000, "tier": "agent", "junk": 1}})
    rc, _out, err = _cli(svc, "settings", "repair", "agent")  # no terminal: refused
    assert rc == 2, err
    assert "confirm" in err.lower()
    assert (svc.home / "config.json").read_text() == bad
    rc, out, err = _cli(svc, "settings", "repair", "agent", "--yes")
    assert rc == 0, err
    assert "agent.junk" in out
    assert cfg(svc) == {"agent": {"max_cases_per_run": 10000, "tier": "agent"}}
