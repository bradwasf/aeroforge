"""``aeroforge components`` command line, end to end (design §8.2)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
from components_helpers import OTHER_PLATFORM, HttpsServer, Publisher, ThrowawayCA

from aeroforge.components.cli import build_parser, main, register


@pytest.fixture(scope="module")
def ca(tmp_path_factory: pytest.TempPathFactory) -> ThrowawayCA:
    return ThrowawayCA(tmp_path_factory.mktemp("ca"))


def _run(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, str, str]:
    rc = main(list(argv))
    out, err = capsys.readouterr()
    return rc, out, err


def test_cli_lifecycle(tmp_path: Path, ca: ThrowawayCA, capsys: pytest.CaptureFixture[str]) -> None:
    pub = Publisher(tmp_path)
    pub.add_solver("fakesolver", with_source=True, licence={"expression": "GPL-2.0-or-later"})
    pub.add_solver("winonly", platforms=[OTHER_PLATFORM], guidance={"default": ["Build it yourself"]})
    pub.add_dataset("blocked", licence={"verdict": "needs-review", "reasons": ["data: no licence"]})
    pub.publish(1)
    root = ["--root", str(tmp_path / "store"), "--trust-root", str(pub.trust_file)]
    # online part: populate a store over HTTPS (the CLI has no TLS override, so use the API)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "store", srv, ca)
        m.refresh()
        m.install("fakesolver")
    rc, out, _ = _run(capsys, "list", "--available", *root)
    assert rc == 0 and "fakesolver" in out and "needs-review" in out and "guided" in out
    rc, out, _ = _run(capsys, "list", "--json", *root)
    assert json.loads(out)["installed"][0]["id"] == "fakesolver"
    rc, out, _ = _run(capsys, "info", "winonly", *root)
    assert rc == 0 and "Build it yourself" in out
    rc, _, err = _run(capsys, "install", "blocked", *root)
    assert rc == 3 and "needs-review" in err
    rc, _, err = _run(capsys, "install", "winonly", *root)
    assert rc == 3 and "PlatformError" in err
    rc, _, err = _run(capsys, "install", "nosuch", *root)
    assert rc == 4
    rc, out, _ = _run(capsys, "verify", *root)
    assert rc == 0 and "ok" in out
    bundle = tmp_path / "b.tar"
    rc, out, _ = _run(capsys, "export-bundle", str(bundle), "fakesolver", *root)
    assert rc == 0 and bundle.is_file()
    proj = tmp_path / "proj"
    proj.mkdir()
    rc, _, _ = _run(capsys, "lock", "fakesolver", "--project", str(proj), *root)
    assert rc == 0 and (proj / "components.lock.json").is_file()
    rc, _, err = _run(capsys, "remove", "fakesolver", *root)
    assert rc == 2 and "pinned" in err
    rc, out, _ = _run(capsys, "source", "fakesolver", "--out", str(tmp_path / "src"), *root)
    assert rc == 0 and list((tmp_path / "src").glob("*-source.tar.xz"))
    rc, _, _ = _run(capsys, "remove", "fakesolver", "--force", *root)
    assert rc == 0
    # air-gapped machine: import the bundle into a fresh store, run verify
    root2 = ["--root", str(tmp_path / "store2"), "--trust-root", str(pub.trust_file)]
    rc, out, _ = _run(capsys, "import-bundle", str(bundle), "--json", *root2)
    rep = json.loads(out)
    assert rc == 0 and rep["installed"] == ["fakesolver 1.2.0 (rev 1)"]
    rc, out, _ = _run(capsys, "gc", "--dry-run", *root2)
    assert rc == 0 and "would remove 0 versions" in out
    rc, out, _ = _run(capsys, "sources", *root2)
    assert "no source configured" in out
    rc, out, _ = _run(capsys, "update", "--check", *root2)
    assert rc == 0 and "no source configured" in out


def test_cli_without_trust_root_explains(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    rc, _, _err = _run(capsys, "import-bundle", str(tmp_path / "missing.tar"),
                      "--root", str(tmp_path / "s"))
    assert rc == 4
    (tmp_path / "x.tar").write_bytes(b"")
    import tarfile

    with tarfile.open(tmp_path / "x.tar", "w"):
        pass
    rc, _, _err = _run(capsys, "import-bundle", str(tmp_path / "x.tar"), "--root", str(tmp_path / "s"))
    assert rc in (1, 3)


def test_register_hook_mounts_on_umbrella_cli() -> None:
    import argparse

    parser = argparse.ArgumentParser(prog="aeroforge")
    sub = parser.add_subparsers(dest="cmd", required=True)
    register(sub)
    args = parser.parse_args(["components", "list", "--root", "/nonexistent-store", "--json"])
    assert args.func.__name__ == "run" and args.cfunc.__name__ == "cmd_list"
    assert "export-bundle" in build_parser().format_help()


def test_module_entry_point(tmp_path: Path) -> None:
    out = subprocess.run([sys.executable, "-m", "aeroforge.components", "list", "--json",
                          "--root", str(tmp_path / "s")], capture_output=True, text=True, check=True)
    assert json.loads(out.stdout)["installed"] == []


@pytest.mark.parametrize("argv", [["install", "cad"], ["update"], ["import-bundle", "b.tar"],
                                  ["remove", "cad"], ["gc"], ["source", "cad"]])
def test_agent_context_refuses_installing_commands(tmp_path: Path, argv: list[str]) -> None:
    """PR #82 review: a process in AI-agent context (an agent CLI granted shell tools) must not
    install or change components, even though the typed CAD error advertises the command.
    Run in a child process: the agent-context latch is process-wide."""
    import os

    env = {**os.environ, "AEROFORGE_AGENT_CONTEXT": "1"}
    p = subprocess.run([sys.executable, "-m", "aeroforge.components", *argv,
                        "--root", str(tmp_path / "s")], capture_output=True, text=True, env=env,
                       cwd=tmp_path)
    assert p.returncode == 2 and "refused in an AI-agent context" in p.stderr, p
    assert not (tmp_path / "s").exists()  # nothing was touched
    # control: read-only listing still works in agent context
    p = subprocess.run([sys.executable, "-m", "aeroforge.components", "list", "--json",
                        "--root", str(tmp_path / "s")], capture_output=True, text=True,
                       env=env, cwd=tmp_path)
    assert p.returncode == 0 and json.loads(p.stdout)["installed"] == []
