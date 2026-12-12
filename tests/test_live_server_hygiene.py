"""Live servers and long-lived helper processes started by tests end with the test process.

A live-server test once left an ``aeroforge-server`` running for 13 hours after its checkout
was deleted (``verify_web_recheck_live.py``, the C18 Vite test): its pytest process died before
the ``finally`` that stops the server. ``tests/_live_server.py`` ties every such child to the
test process; this file checks that it works when the test process is SIGKILLed, and that no
test starts a server or the Vite dev server without it.
"""

from __future__ import annotations

import ast
import os
import re
import signal
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest
from _live_server import (
    TETHER_GRACE_S,
    free_port,
    run_server,
    start_server,
    start_tethered,
    stop_tethered,
)

from aeroforge.server.cli import REAPER_BOUND_S, SHUTDOWN_GRACE_S

TESTS = Path(__file__).resolve().parent
POSIX = os.name != "nt"
posix_only = pytest.mark.skipif(not POSIX, reason="POSIX process listing and process groups")


# =========================================================================================
# the helper: what it passes to the server
# =========================================================================================
def test_the_server_is_started_in_supervised_mode_with_this_process_as_parent():
    from _live_server import _server_argv

    argv = _server_argv(("--port", 1), "pass")
    assert argv[:3] == [sys.executable, "-c", "pass"]
    assert argv[3:] == ["--port", "1", "--exit-with-parent-pipe", "--parent-pid", str(os.getpid())]


def test_the_server_stdin_cannot_be_replaced():
    for kw in ({"stdin": subprocess.DEVNULL}, {"input": b""}):
        with pytest.raises(TypeError):
            start_server("--port", 1, **kw)
        with pytest.raises(TypeError):
            run_server("--port", 1, timeout=1, **kw)
    with pytest.raises(TypeError):
        start_tethered(["true"], start_new_session=False)


# =========================================================================================
# regression: SIGKILL the process that started them
# =========================================================================================
def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    st = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True,
                        text=True).stdout.strip()
    return bool(st) and not st.startswith("Z")  # a zombie has exited


def _children(pid: int) -> list[int]:
    out = subprocess.run(["pgrep", "-P", str(pid)], capture_output=True, text=True).stdout
    return [int(x) for x in out.split()]


def _wait_gone(pids: list[int], timeout: float) -> float | None:
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        if not any(_alive(p) for p in pids):
            return time.monotonic() - t0
        time.sleep(0.05)
    return None


def _env(tmp: Path) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("AEROFORGE_")}
    env["AEROFORGE_STATE_DIR"] = str(tmp / "state")
    env["AEROFORGE_AGENT_PATH"] = os.environ["AEROFORGE_AGENT_PATH"]  # tests/conftest.py
    return env


#: A throwaway parent: starts children through tests/_live_server.py, prints their PIDs and
#: waits for end-of-file on its own stdin (so it, too, ends with this test process).
_PARENT = textwrap.dedent("""
    import os, subprocess, sys
    sys.path.insert(0, {tests!r})
    import _live_server as L
    tmp, what = sys.argv[1], sys.argv[2]
    log = open(os.path.join(tmp, what + ".log"), "wb")
    if what == "server":
        p = L.start_server("--port", sys.argv[3], "--home", os.path.join(tmp, "home"),
                           "--no-serve-ui", stdout=log, stderr=subprocess.STDOUT)
    else:
        p = L.start_tethered([sys.executable, "-c", sys.argv[3], os.path.join(tmp, "pids")],
                             stdout=log, stderr=subprocess.STDOUT)
    print(p.pid, flush=True)
    sys.stdin.buffer.read()
""")


def _parent(tmp: Path, *args: str) -> tuple[subprocess.Popen, int]:
    p = subprocess.Popen([sys.executable, "-c", _PARENT.format(tests=str(TESTS)), str(tmp), *args],
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=_env(tmp), cwd=tmp,
                         text=True)
    line = p.stdout.readline()
    assert line.strip().isdigit(), f"the throwaway parent failed (exit {p.wait(10)})"
    return p, int(line)


def _state_files(tmp: Path) -> list[str]:
    d = tmp / "state" / "server"
    return sorted(f.name for f in d.iterdir()) if d.exists() else []


@posix_only
def test_a_helper_started_server_exits_when_its_parent_is_sigkilled(tmp_path):
    parent, server = _parent(tmp_path, "server", str(free_port()))
    watched = [server]
    try:
        end = time.monotonic() + 60
        while not any(n.startswith("launch-url-") for n in _state_files(tmp_path)):
            assert _alive(server) and time.monotonic() < end, \
                (tmp_path / "server.log").read_text(errors="replace")[-2000:]
            time.sleep(0.1)
        watched += _children(server)  # the reaper (DV-28)
        assert len(watched) == 2, watched
        parent.kill()  # SIGKILL: no finally, no atexit; the OS closes its pipe ends
        parent.wait(10)
        took = _wait_gone(watched, 60)  # generous wait for evidence; the bound is below
        log = (tmp_path / "server.log").read_text(errors="replace")
        assert took is not None, f"outlived its parent: {[p for p in watched if _alive(p)]}\n{log}"
        # the documented bound: a graceful shutdown forced after SHUTDOWN_GRACE_S, and the
        # reaper's kill at REAPER_BOUND_S if even that cannot run
        assert took <= REAPER_BOUND_S, (took, log)
        print(f"\nserver and reaper gone {took:.2f} s after the parent's SIGKILL "
              f"(grace {SHUTDOWN_GRACE_S} s, reaper bound {REAPER_BOUND_S} s)")
        assert "the parent's pipe was closed" in log, log
        assert _state_files(tmp_path) == [], "the graceful shutdown removes the token files"
    finally:
        if parent.poll() is None:
            parent.kill()
            parent.wait(10)
        for pid in watched:  # only processes this test started
            if _alive(pid):
                os.kill(pid, signal.SIGKILL)


#: The tethered program: starts a grandchild that ignores SIGTERM (so only the tether's SIGKILL
#: ends it), records both PIDs and waits.
_PROGRAM = textwrap.dedent("""
    import os, signal, subprocess, sys, time
    g = subprocess.Popen([sys.executable, "-c",
                          "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); "
                          "print('ready', flush=True); time.sleep(600)"], stdout=subprocess.PIPE)
    g.stdout.readline()
    with open(sys.argv[1] + ".tmp", "w") as f:
        f.write(f"{os.getpid()} {g.pid}")
    os.replace(sys.argv[1] + ".tmp", sys.argv[1])
    time.sleep(600)
""")


def _program_pids(tmp: Path, tether: int) -> list[int]:
    end = time.monotonic() + 30
    while not (tmp / "pids").exists():
        assert _alive(tether) and time.monotonic() < end, \
            (tmp / "tethered.log").read_text(errors="replace")
        time.sleep(0.05)
    return [int(x) for x in (tmp / "pids").read_text().split()]


@posix_only
def test_a_tethered_program_and_its_children_end_when_the_parent_is_sigkilled(tmp_path):
    parent, tether = _parent(tmp_path, "tethered", _PROGRAM)
    watched = [tether]
    try:
        watched += _program_pids(tmp_path, tether)
        assert os.getpgid(watched[2]) == tether  # the whole tree is in the tether's group
        parent.kill()
        parent.wait(10)
        took = _wait_gone(watched, 60)
        assert took is not None, [p for p in watched if _alive(p)]
        # tether poll 0.5 s + SIGTERM grace (the program exits at once) + 0.2 s, then SIGKILL
        assert took <= TETHER_GRACE_S + 3, took
    finally:
        if parent.poll() is None:
            parent.kill()
            parent.wait(10)
        for pid in watched:
            if _alive(pid):
                os.kill(pid, signal.SIGKILL)


@posix_only
def test_stop_tethered_ends_the_whole_group(tmp_path):
    p = start_tethered([sys.executable, "-c", _PROGRAM, tmp_path / "pids"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    watched = [p.pid]
    try:
        watched += _program_pids(tmp_path, p.pid)
        t0 = time.monotonic()
        stop_tethered(p)
        assert p.returncode is not None
        assert _wait_gone(watched, 5) is not None, [q for q in watched if _alive(q)]
        assert time.monotonic() - t0 <= TETHER_GRACE_S + 3
    finally:
        if p.poll() is None:
            p.kill()
            p.wait(10)
        for pid in watched:
            if _alive(pid):
                os.kill(pid, signal.SIGKILL)


@posix_only
def test_the_tether_ends_when_its_program_ends(tmp_path):
    p = start_tethered([sys.executable, "-c", "import sys; sys.exit(3)"])
    try:
        p.wait(10)  # no need to close the pipe: the program's end is the tether's end
    finally:
        stop_tethered(p)


# =========================================================================================
# hygiene: no test starts a server (or Vite) without the helper
# =========================================================================================
#: A server or dev-server launch in source text: the server's ``python -c`` entry, a wrapper
#: that imports the server module, ``python -m aeroforge.server[.cli]``, the console script or
#: its entry point, and the Vite dev server.
LAUNCH = re.compile(r"""
      aeroforge\.server\.cli\s+import\s+main
    | import\s+aeroforge\.server\.cli\b
    | ["']-m["']\s*,\s*["']aeroforge\.server(?:\.cli)?["']
    | -m\s+aeroforge\.server\b
    | aeroforge\.server\.cli:main
    | ["']aeroforge-server["']
    | ["']vite["'] | node_modules/\.bin/vite\b
    | ["']run["']\s*,\s*["']dev["'] | npm\s+run\s+dev
""", re.X)

#: Calls that start a process. ``run``/``call`` only on the ``subprocess`` module.
_SPAWN_ANY = {"Popen", "check_output", "check_call", "create_subprocess_exec",
              "create_subprocess_shell", "posix_spawn", "posix_spawnp", "spawnv", "spawnve",
              "spawnvp", "spawnvpe", "spawnl", "spawnle", "spawnlp", "spawnlpe", "execv", "execve",
              "execvp", "execvpe", "execl", "execle", "execlp", "execlpe", "system", "popen",
              "getoutput", "getstatusoutput"}
_SPAWN_SUBPROCESS = {"run", "call"}
#: The supervised launchers (tests/_live_server.py): what they start, and return, is fine.
_HELPERS = {"start_server", "run_server", "start_tethered"}

#: Files that start servers themselves on purpose, and why. Each entry must still be needed.
ALLOWED = {
    "test_parent_watch.py": "tests --exit-with-parent-pipe itself: a server deliberately started "
                            "without the flag, and one whose parent is a throwaway process",
    "test_service_lifetime.py": "a desktop-shell stand-in (MIDDLE) starts the server with the flag "
                                "and its own --parent-pid, then is killed on purpose",
    "verify_desktop_orphans.py": "desktop orphan behaviour: servers under killed middle processes, "
                                 "with and without the parent pipe",
    "verify_desktop_r3.py": "desktop orphan/reaper behaviour (middle processes killed on purpose)",
    "verify_desktop_r4.py": "desktop orphan/reaper behaviour (middle processes killed on purpose)",
    "verify_desktop_r5.py": "desktop reaper behaviour (a server whose node holds the GIL)",
}


def _is_spawn(call: ast.Call) -> bool:
    f = call.func
    if isinstance(f, ast.Attribute):
        if f.attr in _SPAWN_ANY:
            return True
        return f.attr in _SPAWN_SUBPROCESS and isinstance(f.value, ast.Name) and \
            f.value.id in {"subprocess", "sp"}
    return isinstance(f, ast.Name) and f.id in _SPAWN_ANY


def _is_helper(node: ast.AST) -> bool:
    f = node.func if isinstance(node, ast.Call) else None
    return (isinstance(f, ast.Name) and f.id in _HELPERS) or \
        (isinstance(f, ast.Attribute) and f.attr in _HELPERS)


def _helper_calls(node: ast.AST) -> list[ast.Call]:
    return [n for n in ast.walk(node) if isinstance(n, ast.Call) and _is_helper(n)]


def _names(node: ast.AST) -> set[str]:
    """Names and attribute names used in ``node``, except inside supervised launches."""
    skip = {id(d) for c in _helper_calls(node) for d in ast.walk(c)}
    out = set()
    for n in ast.walk(node):
        if id(n) in skip:
            continue
        if isinstance(n, ast.Name):
            out.add(n.id)
        elif isinstance(n, ast.Attribute):
            out.add(n.attr)
    return out


def _text(source: str, node: ast.AST) -> str:
    """The source of ``node`` without its supervised launches."""
    text = ast.get_source_segment(source, node) or ""
    for c in _helper_calls(node):
        text = text.replace(ast.get_source_segment(source, c) or "", "", 1)
    return text


def unsupervised_launches(source: str) -> list[int]:
    """Line numbers of process launches in ``source`` whose arguments start a server or Vite,
    directly or through a variable or attribute assigned one, or a function returning one
    (transitively). What goes through the helpers (``_HELPERS``) never counts."""
    tree = ast.parse(source)
    defs: list[tuple[set[str], list[ast.AST]]] = []  # (names bound, the values they get)
    for n in ast.walk(tree):
        if isinstance(n, ast.Assign | ast.AnnAssign) and n.value is not None:
            targets = n.targets if isinstance(n, ast.Assign) else [n.target]
            defs.append(({t.id if isinstance(t, ast.Name) else t.attr for t in targets
                          if isinstance(t, ast.Name | ast.Attribute)}, [n.value]))
        elif isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef):  # a command builder
            defs.append(({n.name}, [r.value for r in ast.walk(n)
                                    if isinstance(r, ast.Return) and r.value is not None]))
    flagged: set[str] = set()
    changed = True
    while changed:
        changed = False
        for bound, values in defs:
            if not bound <= flagged and any(LAUNCH.search(_text(source, v))
                                            or _names(v) & flagged for v in values):
                flagged |= bound
                changed = True
    hits = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Call) and _is_spawn(n):
            args = [*n.args, *(k.value for k in n.keywords)]
            text = ", ".join(_text(source, a) for a in args)  # "npm", "run", "dev" as written
            if LAUNCH.search(text) or any(_names(a) & flagged for a in args):
                hits.append(n.lineno)
    return sorted(hits)


def test_the_scanner_finds_unsupervised_launches():
    bad = [
        'subprocess.Popen([sys.executable, "-c", "from aeroforge.server.cli import main; main()"])',
        'subprocess.run([sys.executable, "-m", "aeroforge.server.cli", "--port", "1"])',
        'cmd = [sys.executable, "-m", "aeroforge.server"]\nsubprocess.Popen(cmd)',
        'CODE = "import aeroforge.server.cli as c; c.main()"\n'
        'def _cmd(p):\n    return [sys.executable, "-c", CODE, "--port", str(p)]\n'
        'subprocess.Popen(_cmd(1), stdin=subprocess.PIPE)',
        'class S:\n    def __init__(self):\n'
        '        self.cmd = [shutil.which("aeroforge-server"), "--port", "1"]\n'
        '        self.p = Popen(self.cmd)',
        'vite_bin = WEB / "node_modules" / ".bin" / "vite"\n'
        'proc = subprocess.Popen([str(vite_bin), "--port", "5173"])',
        'asyncio.create_subprocess_exec("npm", "run", "dev")',
    ]
    for src in bad:
        assert unsupervised_launches(src), src
    good = [
        'start_server("--port", 1, stdout=log)',
        'run_server("--port", 1, timeout=60)',
        'proc = start_tethered([vite_bin, "--port", v])',
        'subprocess.run(["git", "status"])',
        'assert "aeroforge.server.cli" not in subprocess.run(["ps"]).stdout',
        'def _start(t):\n    return start_server("--port", 1)\nsubprocess.run(["ps", str(_start)])',
        'proc = start_tethered([vite_bin])\nsubprocess.run(["pgrep", "-P", str(proc.pid)])',
        'proc = start_server(code="import aeroforge.server.cli as c; c.main()")\n'
        'subprocess.run(["ps", str(proc.pid)])',
        'subprocess.run([sys.executable, "-m", "aeroforge.worker", "serve-stdio"])',
    ]
    for src in good:
        assert unsupervised_launches(src) == [], src


def _test_sources() -> list[Path]:
    return sorted(p for p in TESTS.rglob("*.py")
                  if "data" not in p.relative_to(TESTS).parts[:1] and p.name != "_live_server.py")


def test_no_test_starts_a_server_or_vite_without_the_helper():
    found = {}
    for p in _test_sources():
        hits = unsupervised_launches(p.read_text(encoding="utf-8"))
        if hits:
            found[str(p.relative_to(TESTS))] = hits
    rogue = {f: lines for f, lines in found.items() if f not in ALLOWED}
    assert not rogue, ("start live servers with tests/_live_server.py (start_server / run_server, "
                       f"or start_tethered for other programs) so they end with pytest: {rogue}")
    stale = sorted(set(ALLOWED) - set(found))
    assert not stale, f"ALLOWED entries that no longer start a server themselves: {stale}"
