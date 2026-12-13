"""Settings storage: one lock for every writer, stamp-checked reads, per-key writes, fail-soft
loading, invalid copies, migration (aeroforge.service.config_file, settings_manager)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest
import service_toy_plugins as TP

from aeroforge.service import AeroForgeService
from aeroforge.service.config_file import ConfigFile
from aeroforge.service.errors import SettingsInvalidError
from aeroforge.service.settings import (
    DEFAULT_NODE_TIMEOUT_S,
    MAX_WORKERS_LIMIT,
    ExecutionSettings,
    SettingsStore,
)
from aeroforge.service.tools import load_agent_permissions

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def svc(tmp_path):
    return AeroForgeService(tmp_path / "home", plugins=TP.plugins(), state_dir=tmp_path / "state")


@pytest.fixture
def me(svc):
    return svc.local_session()


def cfg(svc) -> dict:
    return json.loads((svc.home / "config.json").read_text())


# --- ConfigFile ------------------------------------------------------------------------------
def test_reads_are_stamp_checked_and_pick_up_external_changes(tmp_path):
    cf = ConfigFile(tmp_path)
    assert cf.read().doc == {} and cf.read().raw is None
    (tmp_path / "config.json").write_text('{"execution": {"max_workers": 2}}')
    a = cf.read()
    assert a.doc == {"execution": {"max_workers": 2}} and a.error is None
    assert cf.read() is a  # unchanged file: the cached parse
    (tmp_path / "config.json").write_text('{"execution": {"max_workers": 3}}\n')
    b = cf.read()
    assert b.doc["execution"]["max_workers"] == 3 and b.revision != a.revision


def test_instances_share_one_lock_and_cache(tmp_path):
    a, b = ConfigFile(tmp_path), ConfigFile(tmp_path / "sub" / "..")
    assert a._rlock is b._rlock and a._cache is b._cache


def test_transaction_keeps_unknown_sections_and_writes_atomically(tmp_path):
    f = tmp_path / "config.json"
    f.write_text(json.dumps({"x-other": {"keep": [1, 2]}, "execution": {"max_workers": 2}}))
    with ConfigFile(tmp_path).transaction() as txn:
        txn.doc["execution"]["max_workers"] = 3
    doc = json.loads(f.read_text())
    assert doc == {"x-other": {"keep": [1, 2]}, "execution": {"max_workers": 3}}
    assert f.read_text().endswith("\n") and '  "execution"' in f.read_text()  # indent=2
    assert not list(tmp_path.glob(".config.json.*.tmp"))


def test_unchanged_transaction_writes_nothing(tmp_path):
    f = tmp_path / "config.json"
    f.write_text('{"a":1}')
    before = f.stat().st_mtime_ns
    with ConfigFile(tmp_path).transaction():
        pass
    assert f.read_text() == '{"a":1}' and f.stat().st_mtime_ns == before


def test_invalid_json_is_kept_as_a_copy_before_it_is_replaced(svc, me):
    svc.home.mkdir(parents=True)
    (svc.home / "config.json").write_text("{not json")
    assert svc.get_settings()["errors"][0]["section"] == "file"
    svc.apply_settings({"execution.max_workers": 2}, by=me)
    copies = ConfigFile(svc.home).invalid_copies()
    assert len(copies) == 1 and copies[0].read_text() == "{not json"
    assert cfg(svc) == {"execution": {"max_workers": 2}}
    assert svc.get_settings()["errors"] == []


# --- F1: one lock for every writer -------------------------------------------------------------
def test_F1_concurrent_writers_of_different_sections_lose_no_change(svc, me):
    """Four writers run at once, each through its own entry point (the legacy execution route,
    the assistant panel route, settings by key, and the settings store); each writes its own
    key 20 times. The old code had two locks and could lose one section's change: every final
    value must be the writer's last."""
    from aeroforge.ai.assistant import Assistant

    a = Assistant(svc, detect_on_start=False)
    errors: list[BaseException] = []
    n = 20

    def seq(fn):
        def run():
            try:
                for i in range(n):
                    fn(i)
            except BaseException as e:  # pragma: no cover - reported below
                errors.append(e)
        return threading.Thread(target=run)

    threads = [
        seq(lambda i: svc.update_settings({"max_workers": 1 + i}, by=me)),
        seq(lambda i: a.update_settings({"limits": {"max_tool_calls": 200 - i}}, by=me)),
        seq(lambda i: svc.apply_settings({"agent.max_cases_per_run": 900 - i}, by=me)),
        seq(lambda i: svc.apply_settings({"imports.max_triangles": 2000 + i}, by=me)),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors, errors
    doc = cfg(svc)
    assert doc["execution"]["max_workers"] == n
    assert doc["assistant"]["limits"]["max_tool_calls"] == 200 - (n - 1)
    assert doc["agent"]["max_cases_per_run"] == 900 - (n - 1)
    assert doc["imports"]["max_triangles"] == 2000 + n - 1


def test_F1_cross_process_cli_write_and_server_write_both_survive(svc, me, tmp_path):
    env = {**os.environ, "AEROFORGE_STATE_DIR": str(tmp_path / "state")}
    env.pop("AEROFORGE_AGENT_CONTEXT", None)
    code = ("import sys\nfrom aeroforge.cli import main\n"
            "for i in range(15):\n"
            "    assert main(['--home', sys.argv[1], 'settings', 'set', "
            "'imports.max_triangles', str(2000 + i)]) == 0\n")
    child = subprocess.Popen([sys.executable, "-c", code, str(svc.home)], env=env,
                             stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    for i in range(15):
        svc.apply_settings({"execution.node_timeout_s": 100.0 + i}, by=me)
    _, err = child.communicate(timeout=100)
    assert child.returncode == 0, err.decode()
    doc = cfg(svc)
    assert doc["execution"]["node_timeout_s"] == 114.0
    assert doc["imports"]["max_triangles"] == 2014


# --- F2: the service reads the file again ------------------------------------------------------
def test_F2_external_changes_apply_without_restart(svc, me):
    svc.home.mkdir(parents=True)
    (svc.home / "config.json").write_text(json.dumps({"execution": {"max_workers": 3},
                                                      "agent": {"tier": "read"}}))
    assert svc.max_workers == 3
    assert svc.get_settings()["values"]["agent.tier"] == "read"
    (svc.home / "config.json").write_text(json.dumps({"execution": {"max_workers": 5}}))
    assert svc.max_workers == 5 and svc.settings.max_workers == 5
    # a save by the service afterwards keeps the external change (no stale overwrite)
    svc.apply_settings({"execution.node_timeout_s": 60.0}, by=me)
    assert cfg(svc)["execution"] == {"max_workers": 5, "node_timeout_s": 60.0}


def test_F2_new_chat_and_new_mcp_connection_use_the_new_policy(svc, me):
    from aeroforge.ai.session import _user_policy

    svc.apply_settings({"agent.max_cases_per_run": 7}, by=me)
    assert _user_policy(svc.home).max_cases_per_run == 7
    (svc.home / "config.json").write_text(json.dumps({"agent": {"max_cases_per_run": 9,
                                                                "tier": "report"}}))
    assert _user_policy(svc.home).max_cases_per_run == 9
    assert load_agent_permissions(svc.home).tier == "report"


# --- F3: --workers is never saved ---------------------------------------------------------------
def test_F3_workers_override_is_never_persisted(tmp_path):
    s = AeroForgeService(tmp_path / "h", plugins=TP.plugins(), max_workers=7,
                         state_dir=tmp_path / "st")
    me = s.local_session()
    assert s.max_workers == 7
    out = s.update_settings({"node_timeout_s": 1800.0}, by=me)
    assert out["overrides"]["execution.max_workers"] == {"value": 7, "source": "--workers"}
    assert out["execution"]["max_workers"] == 7  # in force
    assert "max_workers" not in json.loads((s.home / "config.json").read_text())["execution"]
    s.apply_settings({"agent.max_cases_per_run": 10}, by=me)
    assert "max_workers" not in json.loads((s.home / "config.json").read_text())["execution"]
    assert s.get_settings()["values"]["execution.max_workers"] != 7 or os.cpu_count() == 7


def test_F3_override_is_validated_like_the_setting(tmp_path):
    with pytest.raises(ValueError):
        AeroForgeService(tmp_path / "h", plugins=TP.plugins(), max_workers=0)
    with pytest.raises(ValueError):
        AeroForgeService(tmp_path / "h", plugins=TP.plugins(), max_workers=MAX_WORKERS_LIMIT + 1)


@pytest.mark.parametrize("value", ["0", "-1", str(MAX_WORKERS_LIMIT + 1), "10000000", "two"])
def test_F3_the_server_flag_has_the_settings_bounds(value, capsys):
    """``aeroforge-server --workers`` is refused by its parser outside 1..MAX_WORKERS_LIMIT,
    before anything starts (exit 2, no traceback)."""
    from aeroforge.server.cli import main

    with pytest.raises(SystemExit) as e:
        main(["--workers", value, "--port", "1"])
    assert e.value.code == 2
    err = capsys.readouterr().err
    assert "--workers" in err and "Traceback" not in err


def test_F3_the_server_flag_accepts_the_bounds():
    from aeroforge.server.cli import _workers

    assert _workers("1") == 1 and _workers(str(MAX_WORKERS_LIMIT)) == MAX_WORKERS_LIMIT


# --- F4: an invalid section never blocks start-up -----------------------------------------------
def test_F4_invalid_execution_starts_with_defaults_and_refuses_agent_runs(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    (home / "config.json").write_text(json.dumps({"execution": {"max_workers": "many"},
                                                  "agent": {"tier": "execute"}}))
    s = AeroForgeService(home, plugins=TP.plugins(), state_dir=tmp_path / "st")  # starts
    errs = s.get_settings()["errors"]
    assert [e["section"] for e in errs] == ["execution"]
    assert errs[0]["fields"][0]["field"] == "execution.max_workers"
    assert "AI agents cannot run" in errs[0]["effect"]
    assert s.settings == ExecutionSettings()  # the defaults are in force
    agent_actor = s._actor(s.agent())
    with pytest.raises(SettingsInvalidError, match="Settings"):
        s._quota(agent_actor, None)
    assert s._quota(s._actor(s.local_session()), None) is None  # people's runs proceed


def test_F4_agent_run_is_refused_end_to_end_while_execution_is_invalid(tmp_path):
    home = tmp_path / "home"
    s = AeroForgeService(home, plugins=TP.plugins(), state_dir=tmp_path / "st")
    me = s.local_session()
    pid = s.create_project("P", project_id="p", model=TP.model_dict(),
                           template="toy-fixed-wing", by=me)["id"]
    (home / "config.json").write_text(json.dumps({"execution": {"node_timeout_s": "x"}}))
    with pytest.raises(SettingsInvalidError):
        s.run_analyses(pid, by=s.agent())
    job = s.run_analyses(pid, by=me, wait=True, timeout=60)  # a person's run works
    assert job["state"] == "completed"


def test_F4_repair_writes_a_valid_section_and_keeps_the_invalid_bytes(svc, me):
    svc.home.mkdir(parents=True)
    bad = json.dumps({"execution": {"max_workers": "many", "node_timeout_s": 60},
                      "agent": {"max_cases_per_run": 3}})
    (svc.home / "config.json").write_text(bad)
    # fixing the offending field repairs the section; the other fields are kept
    svc.apply_settings({"execution.max_workers": 2}, by=me)
    assert cfg(svc)["execution"] == {"max_workers": 2, "node_timeout_s": 60}
    copies = ConfigFile(svc.home).invalid_copies()
    assert len(copies) == 1 and copies[0].read_text() == bad
    assert svc.get_settings()["errors"] == []


def test_F4_reset_of_a_section(svc, me):
    svc.home.mkdir(parents=True)
    (svc.home / "config.json").write_text(json.dumps({"imports": {"bogus": 1},
                                                      "ui": {"theme": "dark"}}))
    assert [e["section"] for e in svc.get_settings()["errors"]] == ["imports"]
    svc.apply_settings({}, by=me, reset=["imports"])
    assert cfg(svc) == {"ui": {"theme": "dark"}}
    assert ConfigFile(svc.home).invalid_copies()


def test_invalid_agent_section_keeps_failing_closed(svc):
    svc.home.mkdir(parents=True)
    (svc.home / "config.json").write_text(json.dumps({"agent": {"max_cases_per_run": "3"}}))
    with pytest.raises(ValueError):
        load_agent_permissions(svc.home)
    (svc.home / "config.json").write_text("{not json")
    with pytest.raises(ValueError):
        load_agent_permissions(svc.home)


def test_invalid_imports_section_refuses_agent_imports_only(svc, me):
    from aeroforge.service.errors import SettingsInvalidError as SIE

    svc.home.mkdir(parents=True)
    (svc.home / "config.json").write_text(json.dumps({"imports": {"max_triangles": True}}))
    with pytest.raises(SIE, match="Imports"):
        svc._require_section_for_agent(svc._actor(svc.agent()), "imports", "import geometry")
    svc._require_section_for_agent(svc._actor(me), "imports", "import geometry")
    assert svc.import_settings.max_triangles == 1_500_000  # defaults for people


# --- migration ------------------------------------------------------------------------------------
def test_existing_files_keep_working_and_stay_minimal(svc, me):
    svc.home.mkdir(parents=True)
    legacy = {"execution": {"max_workers": 2, "memory_budget_bytes": None},
              "assistant": {"enabled": True, "base_url": "http://127.0.0.1:8080/v1",
                            "model": "m", "api_key_env": "MY_KEY", "permissions": {"tier": "read"}},
              "agent": {"tier": "read"}, "x-tool": {"anything": True}}
    (svc.home / "config.json").write_text(json.dumps(legacy))
    v = svc.get_settings()["values"]
    assert v["execution.max_workers"] == 2 and v["agent.tier"] == "read"
    assert v["assistant.custom.base_url"] == "http://127.0.0.1:8080/v1"
    assert v["assistant.custom.api_key_env"] == "MY_KEY" and v["assistant.provider"] == "custom"
    assert v["assistant.tier"] == "propose"  # an old explicit tier stays non-autonomous
    # a write to another section leaves the legacy assistant section as it was
    svc.apply_settings({"ui.theme": "dark"}, by=me)
    assert cfg(svc)["assistant"] == legacy["assistant"] and cfg(svc)["x-tool"] == {"anything": True}
    # saving an assistant setting writes the migrated shape
    svc.apply_settings({"assistant.limits.max_runs": 5}, by=me)
    a = cfg(svc)["assistant"]
    assert a["custom"] == {"base_url": "http://127.0.0.1:8080/v1", "model": "m",
                           "api_key_env": "MY_KEY"}
    assert "enabled" not in a and a["limits"] == {"max_runs": 5}


def test_defaults_are_omitted_and_node_timeout_null_is_kept(svc, me):
    svc.apply_settings({"execution.node_timeout_s": None}, by=me)
    assert cfg(svc) == {"execution": {"node_timeout_s": None}}
    assert svc.settings.node_timeout_s is None
    svc.apply_settings({}, by=me, reset=["execution.node_timeout_s"])
    assert "execution" not in cfg(svc)
    assert svc.settings.node_timeout_s == DEFAULT_NODE_TIMEOUT_S


def test_unknown_key_in_a_known_section_is_reported_not_dropped(svc, me):
    svc.home.mkdir(parents=True)
    (svc.home / "config.json").write_text(json.dumps({"agent": {"tier": "read", "extra": 1}}))
    errs = svc.get_settings()["errors"]
    assert errs and errs[0]["section"] == "agent"
    svc.apply_settings({"ui.theme": "light"}, by=me)
    assert cfg(svc)["agent"] == {"tier": "read", "extra": 1}


def test_settings_store_is_on_the_shared_config_file(tmp_path):
    st = SettingsStore(tmp_path)
    st.save(ExecutionSettings(max_workers=3))
    assert st.load().max_workers == 3
    doc = json.loads((tmp_path / "config.json").read_text())
    assert "node_timeout_s" not in doc["execution"]  # left out at its default
