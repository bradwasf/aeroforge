"""``aeroforge import`` uses the import limits in Settings (Advanced → Imports), exactly as the
service does, and its limit flags may only lower them."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from aeroforge.cli import main as service_cli
from aeroforge.io.cli import import_limits_for
from aeroforge.io.cli import main as io_cli
from aeroforge.project.store import Project
from aeroforge.service import AeroForgeService
from aeroforge.service.identity import agent_scope
from aeroforge.service.settings import DEFAULT_MAX_TRIANGLES, ImportSettings, import_limits

R = Path(__file__).parent / "data" / "geometry_import" / "reference"


def _stl(path: Path, n: int) -> Path:
    """An ASCII STL of ``n`` separate small triangles."""
    rows = ["solid t"]
    for i in range(n):
        x = float(i)
        rows += ["facet normal 0 0 1", "outer loop", f"vertex {x} 0 0", f"vertex {x + 0.5} 0 0",
                 f"vertex {x} 0.5 0", "endloop", "endfacet"]
    rows.append("endsolid t")
    path.write_text("\n".join(rows) + "\n", encoding="utf-8")
    return path


@pytest.fixture
def home(tmp_path):
    return tmp_path / "home"


def _set(home: Path, tmp_path: Path, **changes) -> AeroForgeService:
    svc = AeroForgeService(home, state_dir=tmp_path / "state")
    svc.apply_settings({f"imports.{k}": v for k, v in changes.items()}, by=svc.local_session())
    return svc


def _ns(home: Path, **flags) -> argparse.Namespace:
    base = {"home": home, "max_triangles": None, "max_vertices": None, "cad_timeout": None}
    return argparse.Namespace(**{**base, **flags})


def test_the_limits_are_the_services_for_the_same_home(home, tmp_path):
    svc = _set(home, tmp_path, max_triangles=2000, max_vertices=5000, cad_timeout_s=42.0)
    assert import_limits_for(_ns(home)) == svc.import_limits()
    lim = import_limits_for(_ns(home))
    assert (lim.max_triangles, lim.max_vertices, lim.cad_timeout_s) == (2000, 5000, 42.0)
    # an empty home: the defaults, as for the service
    assert import_limits_for(_ns(tmp_path / "empty")) == import_limits(ImportSettings())
    assert not (tmp_path / "empty").exists()  # reading Settings creates nothing


@pytest.mark.parametrize("cli", ["io", "service"])
def test_a_lowered_mesh_limit_in_settings_binds_the_command(home, tmp_path, capsys, cli):
    stl = _stl(tmp_path / "many.stl", 1200)
    run = (lambda *a: io_cli(["--home", str(home), "import", *a])) if cli == "io" else \
        (lambda *a: service_cli(["--home", str(home), "import", *a]))
    assert run(str(stl), "--units", "m", "--json") == 0  # 1 200 triangles: within 1.5 M
    capsys.readouterr()
    _set(home, tmp_path, max_triangles=1000)
    assert run(str(stl), "--units", "m") == 3
    err = capsys.readouterr().err
    assert "1000" in err.replace(" ", "").replace(",", "")


def test_a_project_import_uses_the_settings_too(home, tmp_path, capsys):
    stl = _stl(tmp_path / "many.stl", 1200)
    proj = Project.create(tmp_path / "proj", "demo")
    _set(home, tmp_path, max_triangles=1000)
    assert io_cli(["--home", str(home), "import", str(stl), "--units", "m",
                   "--project", str(proj.root)]) == 3
    assert "triangle" in capsys.readouterr().err


def test_flags_may_lower_the_limits(home, tmp_path, capsys):
    box = R / "box.glb"  # 12 triangles
    assert io_cli(["--home", str(home), "import", str(box), "--max-triangles", "100",
                   "--json"]) == 0
    capsys.readouterr()
    assert io_cli(["--home", str(home), "import", str(box), "--max-triangles", "5"]) == 3
    lim = import_limits_for(_ns(home, max_triangles=5, max_vertices=7, cad_timeout=1.5))
    assert (lim.max_triangles, lim.max_vertices, lim.cad_timeout_s) == (5, 7, 1.5)


@pytest.mark.parametrize(("flag", "value"), [
    ("--max-triangles", str(DEFAULT_MAX_TRIANGLES + 1)),
    ("--max-vertices", str(10**9)),
    ("--cad-timeout", "3600.5"),
])
def test_flags_never_raise_a_limit(home, tmp_path, capsys, flag, value):
    out = tmp_path / "m.json"
    assert io_cli(["--home", str(home), "import", str(R / "box.glb"), flag, value,
                   "-o", str(out)]) == 2
    err = capsys.readouterr().err
    assert flag in err and "above the limit in Settings" in err and "Imports" in err
    assert not out.exists()  # refused before anything is read or written


def test_flags_above_a_lowered_setting_are_refused_too(home, tmp_path, capsys):
    _set(home, tmp_path, max_triangles=2000, cad_timeout_s=30.0)
    assert io_cli(["--home", str(home), "import", str(R / "box.glb"),
                   "--max-triangles", "2001"]) == 2
    assert "(2000 triangles)" in capsys.readouterr().err
    assert io_cli(["--home", str(home), "import", str(R / "box.glb"),
                   "--cad-timeout", "31"]) == 2
    assert "(30 seconds)" in capsys.readouterr().err


@pytest.mark.parametrize(("flag", "value"), [
    ("--max-triangles", "0"), ("--max-vertices", "-3"), ("--cad-timeout", "nan"),
    ("--cad-timeout", "0"),
])
def test_flags_must_be_positive(home, capsys, flag, value):
    assert io_cli(["--home", str(home), "import", str(R / "box.glb"), flag, value]) == 2
    assert "positive" in capsys.readouterr().err


def test_invalid_import_settings_default_for_people_and_refuse_agents(home, tmp_path, capsys):
    home.mkdir(parents=True)
    (home / "config.json").write_text(json.dumps({"imports": {"max_triangles": "lots"}}))
    assert io_cli(["--home", str(home), "import", str(R / "box.glb"), "--json"]) == 0
    assert "default limits apply" in capsys.readouterr().err
    with agent_scope():
        assert io_cli(["--home", str(home), "import", str(R / "box.glb")]) == 3
    assert "AI agents cannot import" in capsys.readouterr().err
    # an agent CLI's process (the marker its children inherit)
    env = {**os.environ, "AEROFORGE_AGENT_CONTEXT": "1"}
    p = subprocess.run([sys.executable, "-m", "aeroforge.io.cli", "--home", str(home), "import",
                        str(R / "box.glb")], env=env, capture_output=True, text=True,
                       timeout=120)
    assert p.returncode == 3 and "AI agents cannot import" in p.stderr, p.stderr


def test_without_home_the_default_home_is_read(tmp_path, monkeypatch):
    home = tmp_path / "env-home"
    monkeypatch.setenv("AEROFORGE_HOME", str(home))
    _set(home, tmp_path, max_vertices=4000)
    assert import_limits_for(_ns(None)).max_vertices == 4000


def test_whole_numbers_are_printed_in_full(home, tmp_path, capsys):
    _set(home, tmp_path, max_vertices=4000)
    assert io_cli(["--home", str(home), "import", str(R / "box.glb"),
                   "--max-vertices", "999999999999"]) == 2
    err = capsys.readouterr().err
    assert "--max-vertices 999999999999 is above" in err and "(4000 vertices)" in err
    assert "e+" not in err


def test_an_agent_naming_another_home_cannot_raise_limits_above_the_defaults(
        home, tmp_path, monkeypatch):
    """A home other than the default one may have been written by the agent itself: its
    settings may only lower the limits for an AI agent; for a person they apply as saved."""
    monkeypatch.setenv("AEROFORGE_HOME", str(tmp_path / "default-home"))
    raised = DEFAULT_MAX_TRIANGLES * 2
    _set(home, tmp_path, max_triangles=raised, max_vertices=2000)
    assert import_limits_for(_ns(home)).max_triangles == raised  # a person
    with agent_scope():
        lim = import_limits_for(_ns(home))
    assert lim.max_triangles == DEFAULT_MAX_TRIANGLES and lim.max_vertices == 2000
    # the default home keeps its own settings for agents too
    default = tmp_path / "default-home"
    _set(default, tmp_path, max_triangles=raised)
    with agent_scope():
        assert import_limits_for(_ns(None)).max_triangles == raised
