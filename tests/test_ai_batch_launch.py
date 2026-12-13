"""Agent CLIs installed as Windows batch files (``.cmd``/``.bat``) are never started with
arguments ``cmd.exe`` would re-read.

Windows runs a batch file through ``cmd.exe``, which parses the command line again with its own
rules; Python quotes arguments only for the program's C runtime. An argument holding ``&``,
``|``, ``%VAR%``, a quote or a line break — the project name in Claude's system prompt, a JSON
setting — could be cut short or run as a command ("BatBadBut"). :func:`launch_argv` starts an
npm shim's Node script with Node directly and refuses other batch files unless every argument is
inert. The first tests check the rules on any platform; the last ones start real batch files on
Windows.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from _fake_exe import write_fake

from aeroforge.ai.probe import (
    BatchArgumentsRefused,
    launch_argv,
    npm_shim_node_script,
    run_capture,
)
from aeroforge.ai.procs import AgentProcess

#: arguments cmd.exe would act on or change
UNSAFE = ["x & calc", "a|b", "%PATH%", "!x!", 'say "hi"', "a b", "line1\nline2", "^", "<in",
          ">out", "(x)", "a;b", "a=b", "a,b"]
#: arguments it passes on as they are (the probes' arguments among them)
INERT = ["--version", "acp", "--help", "auth", "status", "--json", "", "C:\\x\\y.json",
         "x/y:z@1.2.3+4~5", "--model", "claude-opus-5-5"]


def npm_node_shim(path: Path, rel: str) -> Path:
    """The shim npm (cmd-shim) writes for a package ``bin`` whose script has a node shebang."""
    path.write_text("\r\n".join([
        "@ECHO off", "GOTO start", ":find_dp0", "SET dp0=%~dp0", "EXIT /b", ":start", "SETLOCAL",
        "CALL :find_dp0", "", 'IF EXIST "%dp0%\\node.exe" (', '  SET "_prog=%dp0%\\node.exe"',
        ") ELSE (", '  SET "_prog=node"', "  SET PATHEXT=%PATHEXT:;.JS;=;%", ")", "",
        "endLocal & goto #_undefined_# 2>NUL || title %COMSPEC% & "
        f'"%_prog%"  "%dp0%\\{rel}" %*', ""]), encoding="utf-8")
    return path


def _package(tmp_path: Path) -> tuple[Path, Path]:
    """An npm global folder: ``claude.cmd`` and the package script it runs."""
    script = tmp_path / "node_modules" / "@scope" / "cli" / "cli.js"
    script.parent.mkdir(parents=True)
    script.write_text("// the CLI\n", encoding="utf-8")
    shim = npm_node_shim(tmp_path / "claude.cmd", "node_modules\\@scope\\cli\\cli.js")
    return shim, script


def _shim_script(shim: Path) -> Path:
    return shim.parent / "node_modules" / "@scope" / "cli" / "cli.js"


# --- the rules (any platform) ------------------------------------------------------------------
def test_only_windows_batch_files_are_rewritten_or_checked(tmp_path):
    shim, _ = _package(tmp_path)
    for argv in (["/usr/bin/claude", *UNSAFE], ["C:\\x\\claude.exe", *UNSAFE]):
        assert launch_argv(argv, {}, "win32") == argv
    assert launch_argv([str(shim), *UNSAFE], {}, "linux") == [str(shim), *UNSAFE]
    assert launch_argv([str(shim), *UNSAFE], {}, "darwin") == [str(shim), *UNSAFE]


def test_an_npm_node_shim_runs_its_script_with_node_directly(tmp_path):
    shim, script = _package(tmp_path)
    assert npm_shim_node_script(str(shim)) == str(_shim_script(shim))
    # no node anywhere: not started through cmd.exe with these arguments either
    with pytest.raises(BatchArgumentsRefused, match="batch file"):
        launch_argv([str(shim), *UNSAFE], {"PATH": ""}, "win32")
    # node.exe on PATH (as the shim picks it, never a node.cmd or node.js)
    on_path = tmp_path / "nodejs"
    on_path.mkdir()
    (on_path / "node.cmd").write_text("@echo off\r\n")
    (on_path / "node.js").write_text("//\n")
    env = {"PATH": str(on_path), "PATHEXT": ".JS;.CMD"}
    with pytest.raises(BatchArgumentsRefused):
        launch_argv([str(shim), *UNSAFE], env, "win32")
    (on_path / "node.exe").write_bytes(b"MZ")
    env["PATHEXT"] = ".COM;.EXE;.BAT;.CMD;.JS"
    got = launch_argv([str(shim), *UNSAFE], env, "win32")
    assert got[0].lower() == str(on_path / "node.exe").lower()  # spelled as PATHEXT has it
    assert got[1:] == [str(script), *UNSAFE]
    # node.exe beside the shim wins, like the shim's own IF EXIST
    (tmp_path / "node.exe").write_bytes(b"MZ")
    assert launch_argv([str(shim), *UNSAFE], env, "win32") == [
        os.path.join(str(tmp_path), "node.exe"), str(script), *UNSAFE]


def test_a_shim_that_is_not_exactly_npms_is_an_ordinary_batch_file(tmp_path):
    shim, script = _package(tmp_path)
    (tmp_path / "node.exe").write_bytes(b"MZ")
    text = shim.read_text(encoding="utf-8")
    for changed in (text.replace("%*", "%* & calc"),
                    text.replace("SETLOCAL", "SETLOCAL\r\nSET X=1"),
                    text.replace("cli.js", "cli%X%.js")):
        shim.write_text(changed, encoding="utf-8")
        assert npm_shim_node_script(str(shim)) is None
        with pytest.raises(BatchArgumentsRefused):
            launch_argv([str(shim), "x & calc"], {}, "win32")
    script.unlink()  # the script it names must exist
    shim.write_text(text, encoding="utf-8")
    assert npm_shim_node_script(str(shim)) is None


@pytest.mark.parametrize("name", ["tool.cmd", "TOOL.BAT", "tool.cmd.", "tool.bat  ", "tool.Cmd"])
def test_other_batch_files_get_only_inert_arguments(tmp_path, name):
    bat = str(tmp_path / name)
    assert launch_argv([bat, *INERT], {}, "win32") == [bat, *INERT]
    for arg in UNSAFE:
        with pytest.raises(BatchArgumentsRefused, match=r"cmd\.exe"):
            launch_argv([bat, "--settings", arg], {}, "win32")


@pytest.mark.parametrize("path,ok", [
    ("C:\\tools\\claude.cmd", True),
    ("C:\\Program Files (x86)\\x\\claude.cmd", True),  # quoted (space): metacharacters inert
    ("C:\\Users\\A&B\\claude.cmd", False),  # unquoted: cmd.exe splits at &
    ("C:\\Users\\A^B\\claude.cmd", False),
    ("C:\\Users\\A&B C\\claude.cmd", True),
    ("C:\\x%TEMP%y\\claude.cmd", False),  # % expands even inside quotes
    ("C:\\x y\\a%b%\\claude.cmd", False),
])
def test_a_batch_file_path_cmd_exe_would_reread_is_refused(path, ok):
    """The batch file's own path: Python quotes it only when it holds a space or tab."""
    if ok:
        assert launch_argv([path, *INERT], {}, "win32") == [path, *INERT]
    else:
        with pytest.raises(BatchArgumentsRefused):
            launch_argv([path, *INERT], {}, "win32")


@pytest.mark.parametrize("rel", ["..\\outside.js", "node_modules\\..\\..\\outside.js"])
def test_an_npm_shim_script_outside_the_shims_folder_is_not_trusted(tmp_path, rel):
    """A shim naming a script outside its own folder is an ordinary batch file (refused with
    unsafe arguments), never a Node script AeroForge would start."""
    (tmp_path / "outside.js").write_text("// elsewhere\n", encoding="utf-8")
    d = tmp_path / "npm"
    d.mkdir()
    shim = npm_node_shim(d / "claude.cmd", rel)
    assert npm_shim_node_script(str(shim)) is None
    with pytest.raises(BatchArgumentsRefused):
        launch_argv([str(shim), *UNSAFE], {"PATH": ""}, "win32")


@pytest.mark.skipif(sys.platform != "win32", reason="Windows batch files")
def test_a_refused_turn_says_why(tmp_path):
    """The turn's spawn turns the refusal into a turn error, not an internal failure."""
    import threading
    import time

    from aeroforge.ai.providers.base import TurnAborted, TurnContext

    bat = tmp_path / "claude.cmd"
    bat.write_text("@echo off\r\n")
    turn = TurnContext(prompt="hi", system="s", model=None, effort=None, env=dict(os.environ),
                       work_dir=tmp_path, private_dir=tmp_path, bridge_file=tmp_path / "b",
                       tool_names=[], emit=lambda ev: None, cancelled=threading.Event(),
                       deadline=time.monotonic() + 60)
    with pytest.raises(TurnAborted, match="batch file") as e:
        turn.spawn([str(bat), "--append-system-prompt", "project 'a & calc'"])
    assert e.value.reason == "error" and not turn.processes


# --- real batch files on Windows ----------------------------------------------------------------
windows = pytest.mark.skipif(sys.platform != "win32", reason="Windows batch files")

ECHO = ("import json, sys\n"
        "sys.stdout.write(json.dumps(sys.argv[1:]))\n")


@windows
def test_npm_shim_gets_every_argument_unchanged_and_no_cmd_runs(tmp_path):
    shim, script = _package(tmp_path)
    write_fake(tmp_path / "node", ECHO)  # node.exe beside the shim: echoes its arguments
    args = ["-p", *UNSAFE, '{"disableAllHooks": true}', ""]
    code, out = run_capture([str(shim), *args], env=dict(os.environ), timeout=60)
    assert code == 0 and json.loads(out) == [str(script), *args]
    p = AgentProcess([str(shim), *args], env=dict(os.environ), cwd=str(tmp_path), stdin=False)
    assert p.wait(60) == 0
    assert json.loads(b"".join(p.lines())) == [str(script), *args]
    assert os.path.basename(p.proc.args[0]).lower() == "node.exe"  # not cmd.exe


@windows
def test_plain_batch_file_runs_with_inert_arguments_and_is_refused_otherwise(tmp_path):
    bat = tmp_path / "tool.cmd"
    bat.write_text("@echo off\r\necho ran %*\r\n", encoding="utf-8")
    code, out = run_capture([str(bat), "--version"], env=dict(os.environ), timeout=60,
                            cwd=str(tmp_path))
    assert code == 0 and out.strip() == "ran --version"
    # cmd.exe would run `echo pwned > INJECTED` in the work dir
    evil = 'x" & echo pwned > INJECTED & rem "'
    assert run_capture([str(bat), evil], env=dict(os.environ), timeout=60,
                       cwd=str(tmp_path)) == (127, "")
    with pytest.raises(BatchArgumentsRefused):
        AgentProcess([str(bat), evil], env=dict(os.environ), cwd=str(tmp_path))
    assert not (tmp_path / "INJECTED").exists()
    # the hazard itself, with the plain subprocess call the product no longer makes
    subprocess.run([str(bat), evil], capture_output=True, check=False, timeout=60,
                   cwd=str(tmp_path))
    assert (tmp_path / "INJECTED").exists()
