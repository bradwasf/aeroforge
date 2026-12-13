"""Only a person can change settings, and nothing an AI agent controls can raise its tier, its
quota or its policy: agent principals, agent scope, agent-context processes (the CLI run by an
agent), the assistant's own routes, every agent tool, and the MCP client's launch flags. Raising
an AI agent limit needs an explicit confirmation and is audited."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import service_toy_plugins as TP
from api_client import api_client

from aeroforge.server.app import create_app
from aeroforge.service import AeroForgeService, PermissionDeniedError
from aeroforge.service.identity import agent_scope
from aeroforge.service.settings_manager import ConfirmationRequiredError
from aeroforge.service.settings_schema import fields
from aeroforge.service.tools import (
    TIERS,
    AgentGateway,
    AgentPermissions,
    load_agent_permissions,
    tighten,
    tool_catalog,
)

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def svc(tmp_path):
    return AeroForgeService(tmp_path / "home", plugins=TP.plugins(), state_dir=tmp_path / "state")


@pytest.fixture
def me(svc):
    return svc.local_session()


def snapshot(svc, extra: list[Path] = ()) -> dict[str, bytes | None]:
    paths = [svc.home / "config.json", svc.home / "settings-audit.jsonl", *extra]
    paths += sorted((svc.state_dir / "secrets").rglob("*")) if (svc.state_dir / "secrets").exists() \
        else []
    return {str(p): (p.read_bytes() if p.is_file() else None) for p in paths}


def _sample(f) -> Any:
    return {"int": 2, "bytes": 128 * 1024**2, "float": 0.5, "duration": 60.0, "bool": True,
            "enum": f.options[-1].value if f.options else None, "string": "x",
            "path": "/opt/x", "path_list": ["/"], "string_list": ["*"],
            "project_list": ["p"], "secret": "sk-1", "unit_map": {"m": "ft"}}[f.type]


# --- principals and scopes --------------------------------------------------------------------
@pytest.mark.parametrize("key", [f.key for f in fields()])
def test_an_agent_principal_cannot_change_any_setting(svc, key):
    before = snapshot(svc)
    f = next(x for x in fields() if x.key == key)
    with pytest.raises(PermissionDeniedError):
        svc.apply_settings({key: _sample(f)}, by=svc.agent(), confirm_loosen=True)
    assert snapshot(svc) == before


def test_legacy_entry_points_refuse_agents(svc, me):
    with pytest.raises(PermissionDeniedError):
        svc.update_settings({"max_workers": 2}, by=svc.agent())
    with pytest.raises(PermissionDeniedError):
        svc.apply_settings({}, by=svc.agent(), reset=["agent"])
    with pytest.raises(PermissionDeniedError):
        svc.apply_settings({}, by=object())  # type: ignore[arg-type]


def test_no_setting_can_change_inside_agent_scope_even_with_a_human_session(svc, me):
    before = snapshot(svc)
    with agent_scope():
        with pytest.raises(PermissionDeniedError, match="AI-agent context"):
            svc.apply_settings({"agent.tier": "agent"}, by=me, confirm_loosen=True)
        with pytest.raises(PermissionDeniedError):
            svc.update_settings({"max_workers": 1}, by=me)
    assert snapshot(svc) == before


def test_assistant_routes_require_a_human_session_themselves(svc, me):
    from aeroforge.ai.assistant import Assistant

    a = Assistant(svc, detect_on_start=False)
    before = snapshot(svc)
    with pytest.raises(TypeError):
        a.update_settings({"limits": {"max_runs": 10_000}})  # type: ignore[call-arg]
    with pytest.raises(PermissionDeniedError):
        a.update_settings({"limits": {"max_runs": 1}}, by=svc.agent())  # type: ignore[arg-type]
    with pytest.raises(PermissionDeniedError):
        a.grant_consent("antigravity", "0" * 16, by=svc.agent())  # type: ignore[arg-type]
    with pytest.raises(PermissionDeniedError):
        a.withdraw_consent("antigravity", by=svc.agent())  # type: ignore[arg-type]
    with agent_scope(), pytest.raises(PermissionDeniedError):
        a.update_settings({"tier": "agent"}, by=me)
    assert snapshot(svc) == before


def _child_env(tmp_path: Path, **extra: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k != "AEROFORGE_AGENT_CONTEXT"}
    env["AEROFORGE_STATE_DIR"] = str(tmp_path / "state")
    env.update(extra)
    return env


def test_cli_run_by_an_agent_cannot_change_settings(svc, me, tmp_path):
    """Agent CLIs run with AEROFORGE_AGENT_CONTEXT=1 and their children inherit it: an agent
    that runs ``aeroforge settings set`` (with --yes) is refused and nothing changes."""
    svc.apply_settings({"agent.tier": "read"}, by=me)
    before = snapshot(svc)
    for argv in (["settings", "set", "agent.tier", "agent", "--yes"],
                 ["settings", "set", "agent.max_cases_per_run", "10000", "--yes"],
                 ["settings", "reset", "agent"],
                 ["settings", "--max-workers", "8"]):
        r = subprocess.run([sys.executable, "-m", "aeroforge.cli", "--home", str(svc.home), *argv],
                           env=_child_env(tmp_path, AEROFORGE_AGENT_CONTEXT="1"),
                           capture_output=True, text=True, timeout=120)
        assert r.returncode == 2, (argv, r.stdout, r.stderr)
        assert "permission_denied" in r.stderr and "Traceback" not in r.stderr, r.stderr
    assert snapshot(svc) == before


def test_cli_run_by_a_person_needs_yes_to_raise_a_limit(svc, me, tmp_path):
    cli = [sys.executable, "-m", "aeroforge.cli", "--home", str(svc.home), "settings"]
    env = _child_env(tmp_path)
    r = subprocess.run([*cli, "set", "agent.max_cases_per_run", "5"], env=env,
                       capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
    assert r.returncode == 0, r.stderr  # lowering: no confirmation
    r = subprocess.run([*cli, "set", "agent.max_cases_per_run", "50"], env=env,
                       capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
    assert r.returncode == 2 and "confirmation_required" in r.stderr
    assert load_agent_permissions(svc.home).max_cases_per_run == 5
    r = subprocess.run([*cli, "set", "agent.max_cases_per_run", "50", "--yes"], env=env,
                       capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
    assert r.returncode == 0, r.stderr
    assert load_agent_permissions(svc.home).max_cases_per_run == 50
    r = subprocess.run([*cli, "get", "agent.max_cases_per_run"], env=env,
                       capture_output=True, text=True, timeout=120)
    assert r.stdout.strip() == "50"


def test_no_human_session_in_an_agent_context_process(tmp_path):
    code = f"""
from aeroforge.project import enter_agent_context
from aeroforge.service import AeroForgeService, PermissionDeniedError
svc = AeroForgeService({str(tmp_path / 'home')!r}, state_dir={str(tmp_path / 'st')!r})
enter_agent_context()
try:
    svc.local_session()
except PermissionDeniedError:
    print("refused")
"""
    r = subprocess.run([sys.executable, "-c", code], env=_child_env(tmp_path),
                       capture_output=True, text=True, timeout=120)
    assert r.stdout.strip() == "refused", r.stderr


# --- every agent tool -----------------------------------------------------------------------------
_SETTINGS_WORDS = ("setting", "config", "tier", "quota", "limit", "polic", "permission",
                   "allowlist", "import_root", "secret", "api_key")


def test_no_agent_tool_is_a_settings_mutator():
    from aeroforge.components.service_api import agent_tools

    names = [t.name for t in tool_catalog()] + [t.name for t in agent_tools()]
    assert not [n for n in names if any(w in n for w in _SETTINGS_WORDS)], names
    assert all(t.tier == "read" for t in agent_tools())


def _fill(schema: dict[str, Any], props: dict[str, Any], defs: dict[str, Any], pid: str,
          target: str) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name, p in props.items():
        if "$ref" in p:
            p = defs.get(p["$ref"].rsplit("/", 1)[-1], {})
        t = p.get("type") or next((a.get("type") for a in p.get("anyOf", [])
                                   if a.get("type") not in (None, "null")), "string")
        if name == "project":
            out[name] = pid
        elif name == "path":
            out[name] = target
        elif t == "string":
            out[name] = target if "path" in name or "file" in name else "x"
        elif t in ("integer", "number"):
            out[name] = 1
        elif t == "boolean":
            out[name] = True
        elif t == "array":
            out[name] = []
        elif t == "object":
            out[name] = {}
    return out


def test_every_agent_tool_at_the_most_permissive_policy_leaves_settings_untouched(svc, me,
                                                                                   tmp_path):
    """Behavioural, not a source grep: call every tool (agent tier, any node allowed, the home
    approved as an import root, the largest quota) with arguments aimed at the settings file,
    and the settings file, the audit log, the secret store and the component sources stay
    byte-identical."""
    from aeroforge.components.manager import ComponentManager
    from aeroforge.components.service_api import agent_tools, call_tool

    pid = svc.create_project("P", project_id="p", model=TP.model_dict(), by=me)["id"]
    svc.apply_settings({"assistant.custom.base_url": "https://llm.example/v1",
                        "assistant.custom.model": "m", "assistant.custom.api_key": "sk-x",
                        "agent.tier": "read"}, by=me)
    store = tmp_path / "components"
    mgr = ComponentManager(store)
    mgr.set_updates(False)
    sources = Path(mgr.store.p("sources.json"))
    before = snapshot(svc, [sources])
    perms = AgentPermissions(tier="agent", run_allowlist=["*"], import_roots=[str(tmp_path)],
                             max_cases_per_run=10_000, max_evaluations_per_run=10_000,
                             max_concurrent_jobs=64, max_nodes_per_run=10_000,
                             max_study_definitions=100_000)
    gw = AgentGateway(svc, svc.agent("probe"), perms)
    target = str(svc.home / "config.json")
    called = succeeded = 0
    for spec in tool_catalog():
        schema = spec.input_schema()
        args = _fill(schema, schema.get("properties", {}), schema.get("$defs", {}), pid, target)
        for attempt in (args, {}, {"project": pid}):
            try:
                gw.call(spec.name, attempt)
                succeeded += 1
            except Exception:  # refusals are expected; only the files matter
                pass
            called += 1
    for t in agent_tools():
        for attempt in ({}, {"component": "x"}):
            try:
                call_tool(mgr, t.name, attempt, principal="ai_agent")
            except Exception:
                pass
    assert called >= 3 * len(tool_catalog())
    assert succeeded >= len(tool_catalog()) // 2, (succeeded, called)  # not vacuous
    svc.jobs.wait_all(__import__("time").monotonic() + 60)
    assert snapshot(svc, [sources]) == before
    assert load_agent_permissions(svc.home).tier == "read"


def test_import_tools_cannot_read_the_settings_or_the_key(svc, me, tmp_path, monkeypatch):
    """The import guard protects the service's own state directory (where the saved key is),
    not only the one the environment names, and the home's config.json: links to them, under
    a name with a valid import extension inside an approved folder, are refused for that
    reason, never for an unknown format."""
    from aeroforge.service.errors import PathNotAllowedError

    monkeypatch.setenv("AEROFORGE_STATE_DIR", str(tmp_path / "elsewhere"))  # != svc.state_dir
    pid = svc.create_project("P", project_id="p", model=TP.model_dict(), by=me)["id"]
    approved = tmp_path / "approved"
    approved.mkdir()
    svc.apply_settings({"assistant.custom.base_url": "https://llm.example/v1",
                        "assistant.custom.model": "m", "assistant.custom.api_key": "sk-x",
                        "agent.import_roots": [str(tmp_path)]}, by=me, confirm_loosen=True)
    gw = AgentGateway(svc, svc.agent(), AgentPermissions(tier="agent",
                                                         import_roots=[str(tmp_path)]))
    secret = next((svc.state_dir / "secrets").rglob("*.json"))
    before = snapshot(svc)
    for i, target in enumerate((secret, svc.home / "config.json",
                                svc.home / "settings-audit.jsonl")):
        for ext in (".stl", ".dat"):
            link = approved / f"wing{i}{ext}"
            link.symlink_to(target)
            tool = "import_geometry" if ext == ".stl" else "airfoil_import"
            with pytest.raises(PathNotAllowedError, match="AeroForge home or state directory"):
                gw.call(tool, {"project": pid, "path": str(link)})
            with pytest.raises(PathNotAllowedError):  # and directly, by its own path
                gw.call("import_geometry", {"project": pid, "path": str(target)})
    assert snapshot(svc) == before


# --- symbolic links cannot widen the import folders (review B1) ------------------------------------
def _avl_files(where: Path) -> Path:
    data = ROOT / "tests" / "data" / "geometry_import" / "avl"
    where.mkdir(parents=True, exist_ok=True)
    for n in ("trainer.avl", "trainer.mass", "af4415.dat"):
        (where / n).write_bytes((data / n).read_bytes())
    return where / "trainer.avl"


def test_a_symlink_flag_re_pointed_after_start_is_refused(svc, me, tmp_path):
    from aeroforge.service.errors import NotFoundError, PathNotAllowedError
    from aeroforge.service.importing import resolve_import_path

    approved, docs = tmp_path / "approved", tmp_path / "Documents"
    approved.mkdir()
    _avl_files(docs)
    (tmp_path / "proj").mkdir()
    link = tmp_path / "proj" / "l"
    link.symlink_to(approved)
    pid = svc.create_project("P", project_id="p", model=TP.model_dict(), by=me)["id"]
    svc.apply_settings({"agent.import_roots": [str(approved)]}, by=me, confirm_loosen=True)
    eff, notes = tighten(load_agent_permissions(svc.home), import_roots=[str(link)])
    assert eff.import_roots == [str(approved.resolve())] and notes == []  # the target, not the link
    link.unlink()
    link.symlink_to(docs)  # re-pointed after the server started
    with pytest.raises(NotFoundError):  # the kept root is still the approved folder
        resolve_import_path("trainer.avl", [Path(r) for r in eff.import_roots])
    gw = AgentGateway(svc, svc.agent(), eff)
    with pytest.raises((PathNotAllowedError, NotFoundError)):
        gw.call("import_geometry", {"project": pid, "path": str(approved / "trainer.avl")})
    # even a gateway that kept the link itself cannot follow it out of the Settings folders
    raw = AgentGateway(svc, svc.agent(), AgentPermissions(tier="agent",
                                                          import_roots=[str(link)]))
    for path in (str(link / "trainer.avl"), str(docs / "trainer.avl")):
        with pytest.raises(PathNotAllowedError, match="outside the project folder"):
            raw.call("import_geometry", {"project": pid, "path": path})
        with pytest.raises(PathNotAllowedError):
            svc.import_geometry(pid, by=svc.agent(), path=path, allow_paths=True,
                                path_roots=[link])
    with pytest.raises(PathNotAllowedError):
        raw.call("airfoil_import", {"path": str(link / "af4415.dat")})
    assert svc.list_revisions(pid) == [] or all(
        r.get("author_kind") != "ai_agent" for r in svc.list_revisions(pid))


def test_a_subfolder_swapped_for_a_symlink_is_refused(svc, me, tmp_path):
    from aeroforge.service.errors import PathNotAllowedError

    approved, docs = tmp_path / "approved", tmp_path / "Documents"
    sub = approved / "sub"
    sub.mkdir(parents=True)
    _avl_files(docs)
    pid = svc.create_project("P", project_id="p", model=TP.model_dict(), by=me)["id"]
    svc.apply_settings({"agent.import_roots": [str(approved)]}, by=me, confirm_loosen=True)
    narrowed, _ = tighten(load_agent_permissions(svc.home), import_roots=[str(sub)])
    gws = [AgentGateway(svc, svc.agent(), narrowed),
           AgentGateway(svc, svc.agent(), load_agent_permissions(svc.home))]
    sub.rmdir()
    sub.symlink_to(docs)  # an agent swaps the approved subfolder for a link to outside
    for gw in gws:
        with pytest.raises(PathNotAllowedError, match="outside the project folder"):
            gw.call("import_geometry", {"project": pid, "path": str(sub / "trainer.avl")})
        with pytest.raises(PathNotAllowedError):
            gw.call("airfoil_import", {"path": str(sub / "af4415.dat")})


def test_a_referenced_file_behind_a_swapped_link_is_refused(svc, me, tmp_path):
    """The per-file read policy applies the Settings folders too: a main file inside the
    approved folder that references a file through a link to outside is refused."""
    from aeroforge.service.errors import ImportFailedError, PathNotAllowedError

    approved, docs = tmp_path / "approved", tmp_path / "Documents"
    main = _avl_files(approved / "sub")
    _avl_files(docs)
    (approved / "sub" / "trainer.mass").unlink()
    (approved / "sub" / "trainer.mass").symlink_to(docs / "trainer.mass")
    pid = svc.create_project("P", project_id="p", model=TP.model_dict(), by=me)["id"]
    svc.apply_settings({"agent.import_roots": [str(approved)]}, by=me, confirm_loosen=True)
    with pytest.raises((PathNotAllowedError, ImportFailedError)) as ei:
        svc.import_geometry(pid, by=svc.agent(), path=str(main), allow_paths=True,
                            path_roots=[docs, approved])  # a root Settings never approved
    assert "outside" in str(ei.value)


def test_people_are_not_bound_by_the_agent_import_folders(svc, me, tmp_path):
    main = _avl_files(tmp_path / "anywhere")
    pid = svc.create_project("P", project_id="p", model=TP.model_dict(), by=me)["id"]
    out = svc.import_geometry(pid, by=me, path=str(main), allow_paths=True,
                              path_roots=[main.parent])
    assert out["report"]


# --- MCP flags are tighten-only (F9) ---------------------------------------------------------------
def test_tighten_lowers_the_tier_but_never_raises_it():
    p = AgentPermissions(tier="propose")
    eff, notes = tighten(p, tier="agent")
    assert eff.tier == "propose" and notes and "above the level set in AeroForge Settings" in notes[0]
    eff, notes = tighten(AgentPermissions(tier="execute"), tier="read")
    assert eff.tier == "read" and notes == []
    for t in TIERS:
        eff, _ = tighten(AgentPermissions(tier="report"), tier=t)
        assert TIERS[eff.tier] <= TIERS["report"]


def test_tighten_keeps_only_allowed_run_patterns(tmp_path):
    p = AgentPermissions(tier="execute", run_allowlist=["planform", "aero.*"])
    eff, notes = tighten(p, allow_run=["aero.*", "*"])
    assert eff.run_allowlist == ["aero.*"] and len(notes) == 1 and "--allow-run *" in notes[0]
    eff, _ = tighten(AgentPermissions(), allow_run=["*"])
    assert eff.run_allowlist == []


def test_tighten_keeps_only_import_roots_inside_the_approved_ones(tmp_path):
    ok = tmp_path / "ok"
    (ok / "sub").mkdir(parents=True)
    other = tmp_path / "okay-not"
    other.mkdir()
    p = AgentPermissions(import_roots=[str(ok)])
    eff, notes = tighten(p, import_roots=[str(ok / "sub"), str(other), str(tmp_path)])
    assert eff.import_roots == [str((ok / "sub").resolve())] and len(notes) == 2
    eff, notes = tighten(AgentPermissions(), import_roots=[str(ok)])
    assert eff.import_roots == [] and notes


def _mcp_main(monkeypatch, argv: list[str]) -> AgentPermissions:
    import logging

    import aeroforge.mcp.server as srv

    seen: dict[str, Any] = {}
    root = logging.getLogger()
    before = [(h, list(h.filters)) for h in root.handlers]
    monkeypatch.setattr(logging, "basicConfig", lambda *a, **k: None)
    monkeypatch.setattr(srv, "enter_agent_context", lambda: None)
    monkeypatch.setattr(srv, "_serve", lambda server: None)
    monkeypatch.setattr(srv, "build_server", lambda gw: seen.setdefault("gw", gw))
    try:
        srv.main(argv)
    finally:
        for h, filters in before:
            h.filters[:] = filters
    return seen["gw"].permissions


def test_mcp_flags_cannot_raise_the_policy_set_in_settings(svc, me, monkeypatch, capsys,
                                                           tmp_path):
    approved = tmp_path / "approved"
    approved.mkdir()
    svc.apply_settings({"agent.tier": "propose", "agent.run_allowlist": ["planform"],
                        "agent.import_roots": [str(approved)]}, by=me, confirm_loosen=True)
    perms = _mcp_main(monkeypatch, ["--home", str(svc.home), "--tier", "agent",
                                    "--allow-run", "*", "--allow-run", "planform",
                                    "--import-root", str(tmp_path)])
    assert perms.tier == "propose"
    assert perms.run_allowlist == ["planform"]
    assert perms.import_roots == []
    err = capsys.readouterr().err
    assert "--tier agent is above the level set in AeroForge Settings (propose); using propose" \
        in err
    assert "--allow-run * is not in the analyses allowed" in err
    assert "--import-root" in err and "ignored" in err


def test_mcp_flags_may_still_narrow(svc, me, monkeypatch):
    svc.apply_settings({"agent.tier": "execute", "agent.run_allowlist": ["a", "b"]}, by=me,
                       confirm_loosen=True)
    perms = _mcp_main(monkeypatch, ["--home", str(svc.home), "--tier", "read",
                                    "--allow-run", "a"])
    assert perms.tier == "read" and perms.run_allowlist == ["a"]


def test_mcp_without_flags_uses_settings_and_reads_them_at_start(svc, me, monkeypatch):
    svc.apply_settings({"agent.tier": "report"}, by=me, confirm_loosen=True)
    assert _mcp_main(monkeypatch, ["--home", str(svc.home)]).tier == "report"
    (svc.home / "config.json").write_text(json.dumps({"agent": {"tier": "read"}}))
    assert _mcp_main(monkeypatch, ["--home", str(svc.home)]).tier == "read"


def test_mcp_refuses_to_start_on_an_invalid_policy(svc, monkeypatch, capsys):
    svc.home.mkdir(parents=True)
    (svc.home / "config.json").write_text(json.dumps({"agent": {"tier": "god"}}))
    with pytest.raises(SystemExit) as ei:
        _mcp_main(monkeypatch, ["--home", str(svc.home), "--tier", "read"])
    assert ei.value.code == 2 and "Settings" in capsys.readouterr().err


# --- loosening needs a confirmation and is audited -----------------------------------------------
LOOSEN = [  # key, lower, higher
    ("agent.max_cases_per_run", 10, 20),
    ("agent.max_evaluations_per_run", 10, 20),
    ("agent.max_nodes_per_run", 10, 20),
    ("agent.max_concurrent_jobs", 1, 2),
    ("agent.max_study_definitions", 10, 20),
    ("agent.max_wait_s", 10.0, 20.0),
    ("agent.tier", "read", "execute"),
    ("agent.run_allowlist", ["a"], ["a", "b"]),
    ("agent.projects", ["p"], None),
    ("assistant.limits.max_tool_calls", 10, 20),
    ("assistant.limits.max_wall_s", 10.0, 20.0),
    ("assistant.limits.max_runs", 1, 2),
    ("assistant.limits.max_wait_s", 10.0, 20.0),
    ("assistant.tier", "propose", "agent"),
]


def test_every_agent_limit_is_covered():
    guarded = {f.key for f in fields() if f.guard == "agent_limit"}
    assert guarded == {k for k, _, _ in LOOSEN} | {"agent.import_roots"}


@pytest.mark.parametrize(("key", "low", "high"), LOOSEN, ids=[k for k, _, _ in LOOSEN])
def test_raising_an_agent_limit_needs_confirmation_and_is_audited(svc, me, key, low, high):
    svc.apply_settings({key: low}, by=me, confirm_loosen=True)
    before = snapshot(svc)
    with pytest.raises(ConfirmationRequiredError) as ei:
        svc.apply_settings({key: high}, by=me)
    assert ei.value.status == 409 and ei.value.code == "confirmation_required"
    entry = ei.value.details["fields"][0]
    assert entry["field"] == key and entry["old"] == low and entry["new"] == high
    assert entry["consequence"].endswith(".")
    assert snapshot(svc) == before
    svc.apply_settings({key: high}, by=me, confirm_loosen=True)
    last = svc.settings_manager.audit_entries()[-1]
    assert last["confirmed"] is True and last["by"] == me.user
    assert last["changes"] == [{"field": key, "old": low, "new": high, "loosened": True}]
    # lowering needs no confirmation, and is audited too
    svc.apply_settings({key: low}, by=me)
    assert svc.settings_manager.audit_entries()[-1]["changes"][0]["loosened"] is False


def test_adding_an_import_folder_needs_confirmation(svc, me, tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    svc.apply_settings({"agent.import_roots": [str(a)]}, by=me, confirm_loosen=True)
    with pytest.raises(ConfirmationRequiredError):
        svc.apply_settings({"agent.import_roots": [str(a), str(b)]}, by=me)
    svc.apply_settings({"agent.import_roots": []}, by=me)  # removing one: no confirmation


def test_resetting_to_a_looser_default_needs_confirmation(svc, me):
    svc.apply_settings({"agent.max_cases_per_run": 5}, by=me)
    with pytest.raises(ConfirmationRequiredError):
        svc.apply_settings({}, by=me, reset=["agent.max_cases_per_run"])
    with pytest.raises(ConfirmationRequiredError):
        svc.apply_settings({}, by=me, reset=["agent"])


def test_repairing_an_invalid_agent_section_needs_confirmation(svc, me):
    svc.home.mkdir(parents=True)
    (svc.home / "config.json").write_text(json.dumps({"agent": {"max_cases_per_run": "3"}}))
    with pytest.raises(ConfirmationRequiredError):
        svc.apply_settings({"agent.max_cases_per_run": 3}, by=me)
    svc.apply_settings({"agent.max_cases_per_run": 3}, by=me, confirm_loosen=True)
    assert load_agent_permissions(svc.home).max_cases_per_run == 3


def test_human_only_fields_need_no_confirmation(svc, me):
    svc.apply_settings({"execution.node_timeout_s": None, "imports.max_triangles": 8_000_000,
                        "execution.max_workers": 256}, by=me)


def test_http_confirmation_flow_and_legacy_assistant_route(svc, me):
    c = api_client(create_app(svc, session=me))
    r = c.put("/api/settings", json={"changes": {"agent.max_cases_per_run": 5000}})
    assert r.status_code == 409 and r.json()["error"]["code"] == "confirmation_required"
    assert r.json()["error"]["details"]["fields"][0]["field"] == "agent.max_cases_per_run"
    r = c.put("/api/settings", json={"changes": {"agent.max_cases_per_run": 5000},
                                     "confirm_loosen": True})
    assert r.status_code == 200
    r = c.put("/api/assistant/settings", json={"limits": {"max_runs": 500}})
    assert r.status_code == 409 and r.json()["error"]["code"] == "confirmation_required"
    r = c.put("/api/assistant/settings", json={"limits": {"max_runs": 500},
                                               "confirm_loosen": True})
    assert r.status_code == 200 and r.json()["limits"]["max_runs"] == 500
    r = c.put("/api/assistant/settings", json={"tier": "propose"})  # tightening
    assert r.status_code == 200


def test_assistant_sessions_take_every_quota_field_from_the_policy(svc, me):
    """F6: the built-in assistant is held to max_study_definitions too."""
    from aeroforge.ai.config import Limits
    from aeroforge.ai.session import QUOTA_FIELDS, AgentSession

    assert "max_study_definitions" in QUOTA_FIELDS
    svc.apply_settings({"agent.max_study_definitions": 3, "agent.max_cases_per_run": 4},
                       by=me)
    s = AgentSession(svc, provider="claude", mode="agent", limits=Limits())
    assert s.gateway.permissions.max_study_definitions == 3
    assert s.gateway.permissions.max_cases_per_run == 4
