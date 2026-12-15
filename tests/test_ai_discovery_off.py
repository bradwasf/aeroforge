"""``AEROFORGE_AGENT_DISCOVERY=off``: the service looks up and runs no agent CLI (issue #179).

The desktop live suites start the real app, whose service looked the agent CLIs up on the
login-shell PATH (``claude --version``, ``codex login status``, …). The harness now starts every
app with discovery off (``desktop/scripts/lifecycle_test.py``: :data:`NO_AGENT_CLIS`), and the
service then probes nothing. Only fake CLIs (tests/fake_agents) are on any PATH here, and the
probe tests also refuse every program start, so nothing real can run even if the switch broke.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
import types
from pathlib import Path
from typing import Any

import pytest
import service_toy_plugins as TP
from _fake_exe import write_fake
from ai_fakes import CLI_NAMES, Fakes, errors, make_assistant, run_chat

from aeroforge.ai import shellenv
from aeroforge.ai.assistant import AGENT_DISCOVERY_ENV, Assistant, agent_discovery_off
from aeroforge.service import AeroForgeService

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "desktop" / "scripts"))
OFF = {AGENT_DISCOVERY_ENV: "off"}


@pytest.fixture
def svc(tmp_path):
    s = AeroForgeService(tmp_path / "home", plugins=TP.plugins())
    s.create_project("Demo", model=TP.model_dict(), template="toy-fixed-wing",
                     by=s.local_session("alice"))
    return s


@pytest.fixture
def fakes(tmp_path):
    f = Fakes(tmp_path / "fakes")
    f.install(*CLI_NAMES.values())
    return f


@pytest.fixture
def no_exec(monkeypatch):
    """Record and refuse every program start in this process (the probes use Popen)."""
    started: list[Any] = []

    class Refused(subprocess.Popen):  # type: ignore[type-arg]
        def __init__(self, args: Any, *a: Any, **kw: Any) -> None:
            started.append(args)
            raise OSError("program start refused by the test")

    monkeypatch.setattr(subprocess, "Popen", Refused)
    return started


@pytest.mark.parametrize("value,off", [
    ("off", True), (" OFF ", True), ("Off", True), ("0", True), ("false", True),
    ("FALSE", True), ("no", True), ("No", True), ("disabled", True), (" Disabled ", True),
    ("", False), ("on", False), ("1", False), ("true", False), ("yes", False),
    ("enabled", False), ("of", False), (None, False)])
def test_the_switch_values(value, off):
    assert agent_discovery_off({} if value is None else {AGENT_DISCOVERY_ENV: value}) is off


def test_discovery_off_probes_none_of_the_fake_clis_on_path(svc, fakes, monkeypatch):
    a = make_assistant(svc, fakes)  # the fakes are on its PATH
    monkeypatch.setenv(AGENT_DISCOVERY_ENV, "off")
    st = {p["id"]: p for p in a.refresh(force=True)["providers"]}
    assert fakes.log() == []  # no fake ran: no --version, no sign-in probe
    for pid in CLI_NAMES:
        assert not st[pid]["found"] and not st[pid]["usable"], st[pid]
        assert AGENT_DISCOVERY_ENV in st[pid]["message"], st[pid]
    assert not a.status()["available"]
    ev = run_chat(a)
    assert [e["reason"] for e in errors(ev)] == ["no_provider"] and ev[-1]["type"] == "done"
    assert fakes.log() == []
    # control: with the switch gone the same fakes are found and probed
    monkeypatch.delenv(AGENT_DISCOVERY_ENV)
    st = {p["id"]: p for p in a.refresh(force=True)["providers"]}
    assert st["claude"]["found"] and fakes.probes("claude", "version") >= 1


def test_discovery_off_ignores_an_explicit_binary_path(svc, fakes, monkeypatch, tmp_path):
    a = make_assistant(svc, fakes)
    elsewhere = fakes.install("claude", where=tmp_path / "elsewhere")[0]
    monkeypatch.setenv(AGENT_DISCOVERY_ENV, "off")
    a.update_settings({"providers": {"claude": {"binary_path": str(elsewhere)}}},
                      by=svc.local_session())
    st = {p["id"]: p for p in a.refresh(force=True)["providers"]}
    assert not st["claude"]["found"] and fakes.log() == []


def test_discovery_off_reads_no_login_shell_and_starts_no_program(svc, monkeypatch, no_exec):
    # the service's own default: no env override, no AEROFORGE_AGENT_PATH
    monkeypatch.delenv("AEROFORGE_AGENT_PATH", raising=False)
    monkeypatch.setenv(AGENT_DISCOVERY_ENV, "off")

    def refused(*a: Any, **kw: Any) -> Any:
        raise AssertionError("the login shell was read")

    monkeypatch.setattr(shellenv, "hydrated_environment", refused)
    monkeypatch.setattr(shellenv, "refresh_environment", refused)
    a = Assistant(svc, detect_on_start=False)
    a.refresh(force=True)
    a.refresh()
    assert no_exec == []
    assert not any(p["found"] for p in a.status(rescan=False)["providers"])


def test_discovery_off_keeps_the_custom_endpoint(svc, fakes, monkeypatch):
    (svc.home / "config.json").write_text(json.dumps({"assistant": {
        "custom": {"base_url": "http://fake-model.invalid/v1", "model": "fake-1"}}}))
    monkeypatch.setenv(AGENT_DISCOVERY_ENV, "off")
    a = make_assistant(svc, fakes)
    st = a.refresh(force=True)
    assert st["provider"] == "custom" and st["available"]
    assert fakes.log() == []


# --- the desktop harness ------------------------------------------------------------------
def test_the_desktop_harness_starts_every_app_with_discovery_off(monkeypatch, tmp_path):
    import lifecycle_test as LT

    monkeypatch.setenv("AEROFORGE_AGENT_PATH", "/x")  # stripped like every AEROFORGE_*
    monkeypatch.setenv("TAURI_X", "1")
    env = LT.app_env(EXTRA="1")
    assert env[AGENT_DISCOVERY_ENV] == "off" and env["EXTRA"] == "1"
    assert "AEROFORGE_AGENT_PATH" not in env and "TAURI_X" not in env
    # Env.start, which every lifecycle scenario and live desktop suite launches through
    seen: dict[str, Any] = {}

    def popen(args: Any, **kw: Any) -> Any:
        seen.update(args=args, env=kw["env"])
        return types.SimpleNamespace(pid=0)

    monkeypatch.setattr(LT, "wait_port_free", lambda *a, **k: None)
    monkeypatch.setattr(LT.subprocess, "Popen", popen)
    fake_env = types.SimpleNamespace(
        data=tmp_path / "data", ca=tmp_path / "ca.pem", dir=tmp_path,
        log=types.SimpleNamespace(path=tmp_path / "log.jsonl"),
        drv=types.SimpleNamespace(exe=lambda: tmp_path / "AeroForge"))
    LT.Env.start(fake_env, "idle")  # type: ignore[arg-type]
    assert seen["env"][AGENT_DISCOVERY_ENV] == "off", seen
    # a scenario's own settings cannot turn it back on by accident: only an explicit extra
    LT.Env.start(fake_env, "idle", AEROFORGE_TEST_IDLE_S="5")  # type: ignore[arg-type]
    assert seen["env"][AGENT_DISCOVERY_ENV] == "off"


PROBE = textwrap.dedent("""
    import json, platform, subprocess, sys
    started = []
    class Refused(subprocess.Popen):
        def __init__(self, args, *a, **kw):
            started.append([str(x) for x in args] if not isinstance(args, str) else [args])
            raise OSError("program start refused by the test")
    subprocess.Popen = Refused
    # Cache CPython's OS details before measuring AeroForge imports (#270).
    # If Windows WMI is unavailable, platform.uname() tries three ver commands.
    # Keep refusing all spawns, including these, throughout the child process.
    platform.uname()
    started.clear()
    from aeroforge.ai.assistant import Assistant
    from aeroforge.service import AeroForgeService
    a = Assistant(AeroForgeService(sys.argv[1]), detect_on_start=False)
    st = a.refresh(force=True)
    print(json.dumps({"started": started,
                      "found": [p["id"] for p in st["providers"] if p["found"]]}))
""")


@pytest.mark.parametrize("switch", [True, False])
def test_a_service_started_like_the_desktop_app_probes_no_agent_cli(tmp_path, switch):
    """The service's detection in a process started the way the desktop harness starts the
    app (``AEROFORGE_*`` stripped). With the switch nothing is started, not even the login
    shell. Without it (control, the search confined to the fakes by ``AEROFORGE_AGENT_PATH``)
    the fakes' probes are attempted. Every program start is refused in that process."""
    import lifecycle_test as LT

    bin_ = tmp_path / "bin"
    bin_.mkdir()
    shell_log = tmp_path / "shell.log"
    for name in ("claude", "codex", "opencode", "agy", "gemini", "cursor-agent"):
        write_fake(bin_ / name, "import sys; sys.exit(1)\n")
    shell = write_fake(tmp_path / "login-shell",
                       f"open({str(shell_log)!r}, 'a').write('ran\\n')\n")
    env = LT.app_env() if switch else {
        k: v for k, v in LT.app_env().items() if k != AGENT_DISCOVERY_ENV}
    env.update(PATH=f"{bin_}{os.pathsep}{os.environ['PATH']}", SHELL=str(shell))
    if not switch:
        env["AEROFORGE_AGENT_PATH"] = str(bin_)
    env["AEROFORGE_STATE_DIR"] = str(tmp_path / "state")
    r = subprocess.run([sys.executable, "-c", PROBE, str(tmp_path / "home")], env=env,
                       capture_output=True, text=True, timeout=120, cwd=tmp_path)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout.strip().splitlines()[-1])
    assert not shell_log.exists()
    if switch:
        assert out == {"started": [], "found": []}, out
    else:
        assert out["started"], out
        assert all(Path(c[0]).parent == bin_ for c in out["started"]), out

