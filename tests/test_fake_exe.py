"""The fake programs of tests/_fake_exe.py are real programs on every platform: found by a
PATH search the way the platform searches, started directly, given their arguments unchanged,
and their exit status returned."""

from __future__ import annotations

import json
import os
import shutil
import subprocess

from _fake_exe import EXE, exe_name, fake_path, write_fake

ECHO = ("import json, sys\n"
        "print(json.dumps(sys.argv[1:]))\n"
        "sys.stdout.flush()\n"
        "sys.exit(int(sys.stdin.read() or 0))\n")

#: arguments a shell or cmd.exe would change: quotes, metacharacters, variables, an empty one
TRICKY = ['a b', '"quoted"', 'back\\slash\\', 'x & echo INJECTED', '%PATH%', '!x!', '^|<>',
          '', 'tab\there', "it's", 'line1\nline2', 'ü€']


def test_write_fake_names_the_program_file_of_the_platform(tmp_path):
    out = write_fake(tmp_path / "tool", "pass\n")
    assert out == fake_path(tmp_path / "tool") == tmp_path / exe_name("tool")
    assert out.name == ("tool.exe" if os.name == "nt" else "tool")
    assert EXE == (".exe" if os.name == "nt" else "")
    assert exe_name("tool.exe") == "tool.exe"


def test_fake_gets_its_arguments_unchanged_and_returns_its_status(tmp_path):
    exe = write_fake(tmp_path / "echo-args", ECHO)
    r = subprocess.run([str(exe), *TRICKY], input="7", capture_output=True, text=True,
                       encoding="utf-8", timeout=60, check=False)
    assert r.returncode == 7, r.stderr
    assert json.loads(r.stdout) == TRICKY


def test_fake_is_found_by_a_path_search_and_rewritten_in_place(tmp_path):
    write_fake(tmp_path / "echo-args", ECHO)
    found = shutil.which("echo-args", path=str(tmp_path))
    assert found and os.path.normcase(found) == os.path.normcase(str(fake_path(tmp_path / "echo-args")))
    before = os.stat(found)
    write_fake(tmp_path / "echo-args", ECHO + "# changed\n")
    after = os.stat(found)
    assert after.st_ino == before.st_ino and after.st_size == before.st_size + len("# changed\n")
    r = subprocess.run([found, "x"], input="", capture_output=True, text=True, timeout=60,
                       check=False)
    assert r.returncode == 0 and json.loads(r.stdout) == ["x"]


def test_fake_runs_with_a_minimal_environment(tmp_path):
    """Products start tools with a reduced environment; the fake still runs."""
    exe = write_fake(tmp_path / "echo-args", ECHO)
    env = {k: v for k, v in os.environ.items() if k.upper() in ("SYSTEMROOT",)}
    r = subprocess.run([str(exe), "ok"], input="3", capture_output=True, text=True, env=env,
                       timeout=60, check=False)
    assert r.returncode == 3, r.stderr
    assert json.loads(r.stdout) == ["ok"]
