"""``aeroforge`` CLI on a temporary home (toy plugins injected via the service)."""

from __future__ import annotations

import json

import pytest
import service_toy_plugins as TP

import aeroforge.service.service as service_mod
from aeroforge.cli import main
from aeroforge.service.settings import DEFAULT_NODE_TIMEOUT_S


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(service_mod, "discover", TP.plugins)
    (tmp_path / "plane.json").write_text(json.dumps(TP.model_dict()))
    return tmp_path


def cli(home, *args):
    return main(["--home", str(home / "home"), *args])


def test_init_run_check_report_diff_export_approve(home, capsys):
    assert cli(home, "init", "Cli Demo", "--model", str(home / "plane.json"), "--template", "auto") == 0
    assert cli(home, "status", "cli-demo") == 0
    assert "never_run" in capsys.readouterr().out
    assert cli(home, "run", "cli-demo", "--timeout", "60") == 0
    out = capsys.readouterr().out
    assert "planform" in out and "executed" in out and "run completed" in out
    assert cli(home, "results", "cli-demo") == 0
    assert "m^2" in capsys.readouterr().out
    assert cli(home, "check", "cli-demo") == 0
    assert "REQ-CRUISE" in capsys.readouterr().out
    assert cli(home, "--json", "report", "cli-demo") == 0
    rep = json.loads(capsys.readouterr().out)
    assert (home / "home" / "projects" / "cli-demo" / "reports" / rep["id"] / "report.html").is_file()
    assert cli(home, "export", "cli-demo", "results", "--format", "csv") == 0
    assert capsys.readouterr().out.startswith("node,node_type,path,value,unit,provenance")
    assert cli(home, "--json", "list") == 0
    head = json.loads(capsys.readouterr().out)[0]["head"]
    assert cli(home, "approve", "cli-demo", head[:12]) == 0
    assert "approved" in capsys.readouterr().out
    assert cli(home, "diff", "cli-demo", head, head) == 0


def test_errors_exit_nonzero(home, capsys):
    assert cli(home, "status", "../etc") == 2
    assert "invalid_request" in capsys.readouterr().err


def test_settings_and_estimate_commands(home, capsys):
    assert cli(home, "init", "Est", "--model", str(home / "plane.json"), "--template", "auto") == 0
    capsys.readouterr()
    assert cli(home, "--json", "settings", "--max-workers", "2", "--memory-budget", "1 GiB") == 0
    out = json.loads(capsys.readouterr().out)
    assert out["execution"] == {"max_workers": 2, "memory_budget_bytes": 1024**3,
                                "node_timeout_s": DEFAULT_NODE_TIMEOUT_S}
    assert cli(home, "--json", "settings", "--memory-budget", "none") == 0
    assert json.loads(capsys.readouterr().out)["execution"]["memory_budget_bytes"] is None
    assert cli(home, "--json", "estimate", "est") == 0
    est = json.loads(capsys.readouterr().out)
    assert est["totals"]["budget_status"] == "no_budget"
    assert all(n["reason"].startswith("no estimate available") for n in est["nodes"])
    assert cli(home, "estimate", "est") == 0
    assert "no estimate available" in capsys.readouterr().out
