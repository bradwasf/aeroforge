"""Read-only installation facts in ``GET /api/settings`` ``context``: the component store, the
tools folder, and the command an MCP client uses to start this installation's server."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
import service_toy_plugins as TP
from api_client import api_client

from aeroforge.components.errors import ComponentError
from aeroforge.mcp.server import main as mcp_main
from aeroforge.server.app import create_app
from aeroforge.service import AeroForgeService, install_info


@pytest.fixture
def svc(tmp_path):
    return AeroForgeService(tmp_path / "home", plugins=TP.plugins(), state_dir=tmp_path / "state")


def test_context_over_http_names_the_store_the_tools_and_the_mcp_command(svc):
    client = api_client(create_app(svc, session=svc.local_session()))
    r = client.get("/api/settings")
    assert r.status_code == 200
    ctx = r.json()["context"]
    assert ctx["components_dir"] and Path(ctx["components_dir"]).is_absolute()
    assert ctx["tools_dir"] and Path(ctx["tools_dir"]).is_absolute()
    mcp = ctx["mcp_client"]
    assert set(mcp) == {"command", "args", "available"}
    # the home is always named: the client's environment may point elsewhere
    i = mcp["args"].index("--home")
    assert mcp["args"][i + 1] == str(svc.home)


def test_no_secret_in_the_context(svc, tmp_path):
    me = svc.local_session()
    svc.apply_settings({"assistant.custom.base_url": "http://127.0.0.1:9/v1",
                        "assistant.custom.model": "m"}, by=me)
    svc.apply_settings({"assistant.custom.api_key": "sk-ctx-secret-1234"}, by=me)
    text = json.dumps(svc.get_settings()["context"])
    assert "sk-ctx-secret-1234" not in text
    assert "token" not in text.lower()


def test_in_a_source_checkout_the_command_runs_through_uv(monkeypatch, tmp_path):
    monkeypatch.setattr("aeroforge.solvers.execution.repo_root", lambda: tmp_path / "repo")
    cfg = install_info.mcp_client(tmp_path / "h")
    assert cfg["command"] == "uv"
    assert cfg["args"] == ["--directory", str(tmp_path / "repo"), "run", "aeroforge-mcp",
                           "--home", str(tmp_path / "h")]


def test_an_installed_copy_uses_its_own_script_or_python(monkeypatch, tmp_path):
    monkeypatch.setattr("aeroforge.solvers.execution.repo_root", lambda: None)
    bindir = tmp_path / "venv" / "bin"
    bindir.mkdir(parents=True)
    monkeypatch.setattr(sys, "executable", str(bindir / "python"))
    cfg = install_info.mcp_client(tmp_path / "h")
    # no script next to the interpreter: the module, run by that interpreter
    assert cfg == {"command": str(bindir / "python"),
                   "args": ["-m", "aeroforge.mcp.server", "--home", str(tmp_path / "h")],
                   "available": cfg["available"]}
    name = "aeroforge-mcp.exe" if sys.platform == "win32" else "aeroforge-mcp"
    (bindir / name).write_text("")
    cfg = install_info.mcp_client(tmp_path / "h")
    assert cfg["command"] == str(bindir / name)
    assert cfg["args"] == ["--home", str(tmp_path / "h")]


def test_the_arguments_are_ones_the_mcp_server_accepts(monkeypatch, tmp_path, capsys):
    # everything after the program name parses; --help stops before serving
    cfg = install_info.mcp_client(tmp_path / "h")
    args = cfg["args"]
    if "aeroforge-mcp" in args:
        args = args[args.index("aeroforge-mcp") + 1:]
    elif args[:2] == ["-m", "aeroforge.mcp.server"]:
        args = args[2:]
    with pytest.raises(SystemExit) as e:
        mcp_main([*args, "--help"])
    assert e.value.code == 0
    assert "--home" in capsys.readouterr().out


def test_no_component_store_location_is_none(monkeypatch):
    def boom(*a, **k):
        raise ComponentError("LOCALAPPDATA is not set")
    monkeypatch.setattr("aeroforge.components.store.default_root", boom)
    assert install_info.components_dir() is None


def test_an_mcp_package_that_cannot_be_found_is_not_available(monkeypatch, tmp_path):
    def blocked(name, *a, **k):
        raise ModuleNotFoundError(f"blocked: {name}", name=name)
    monkeypatch.setattr("importlib.util.find_spec", blocked)
    assert install_info.mcp_client(tmp_path / "h")["available"] is False
