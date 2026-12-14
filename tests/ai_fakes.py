"""Shared helpers for the assistant tests: fake agent CLIs on a private PATH, scripted turns.

Nothing here looks at the real machine: every assistant gets ``env`` with a PATH holding only
the fake CLIs (plus /usr/bin:/bin for ``sleep``/``ps``), so the developer's own Claude Code,
Codex, OpenCode or Antigravity installs are never probed or run. Each fake is a real program
(tests/_fake_exe.py: ``claude.exe`` on Windows) running tests/fake_agents/fake_agent.py.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

from _fake_exe import change_fake, fake_path, write_fake

from aeroforge.ai import Assistant

FAKE = Path(__file__).parent / "fake_agents"
CLI_NAMES = {"claude": "claude", "codex": "codex", "opencode": "opencode",
             "antigravity": "agy", "gemini": "gemini"}


#: The variables every Windows process environment has and Windows programs rely on (the
#: socket layer that the MCP server's loopback bridge uses needs ``SYSTEMROOT``). None of them
#: names a folder where an agent CLI could be found, so the fakes stay the only CLIs. Empty
#: elsewhere.
WINDOWS_BASE_ENV: dict[str, str] = ({k: os.environ[k] for k in (
    "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "PATHEXT", "TEMP", "TMP")
    if k in os.environ} if os.name == "nt" else {})


def fake_cli_source(name: str) -> str:
    """The Python source of the fake CLI ``name`` (tests/fake_agents/fake_agent.py)."""
    return (f"import sys\nsys.path.insert(0, {str(FAKE)!r})\n"
            f"import fake_agent\nfake_agent.main({name!r})\n")


class Fakes:
    """A bin folder of fake CLIs plus the script/log files they use."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.bin = root / "bin"
        self.bin.mkdir(parents=True, exist_ok=True)
        self.script_file = root / "script.json"
        self.log_file = root / "agent-log.jsonl"
        self.home = root / "userhome"
        self.home.mkdir(exist_ok=True)
        self.script({"steps": [{"text": "hello"}]})

    def install(self, *names: str, where: Path | None = None) -> list[Path]:
        out = []
        d = where or self.bin
        d.mkdir(parents=True, exist_ok=True)
        for n in names:
            out.append(write_fake(d / n, fake_cli_source(n)))
        return out

    def path(self, name: str, where: Path | None = None) -> Path:
        """The file of the fake CLI ``name`` (``claude.exe`` on Windows)."""
        return fake_path((where or self.bin) / name)

    def change(self, fake: Path) -> Path:
        """Rewrite the installed fake ``fake`` in place, one line longer (a CLI updated where
        it is installed: same file, new size and mtime)."""
        return change_fake(fake, "# changed\n")

    def script(self, doc: dict[str, Any]) -> None:
        self.script_file.write_text(json.dumps(doc), encoding="utf-8")

    @property
    def env(self) -> dict[str, str]:
        return {"PATH": f"{self.bin}{os.pathsep}/usr/bin{os.pathsep}/bin",
                "HOME": str(self.home), "FAKE_AGENT_SCRIPT": str(self.script_file),
                "FAKE_AGENT_LOG": str(self.log_file), "AEROFORGE_HOME": "/must/not/leak",
                "LANG": "C", **WINDOWS_BASE_ENV}

    def log(self) -> list[dict[str, Any]]:
        if not self.log_file.exists():
            return []
        return [json.loads(x) for x in self.log_file.read_text(encoding="utf-8").splitlines()]

    def probes(self, cli: str, kind: str) -> int:
        recs = self.log()
        pids = {r["pid"] for r in recs if r.get("cli") == cli}
        return sum(1 for r in recs if r.get("probe") == kind and r["pid"] in pids)

    def wait_log(self, key: str, timeout: float = 30) -> dict[str, Any]:
        end = time.monotonic() + timeout
        while True:  # looked at least once, also with timeout=0
            for r in self.log():
                if key in r:
                    return r
            if time.monotonic() >= end:
                break
            time.sleep(0.05)
        # what the fakes did get to, with their times: a turn ended before this step shows
        raise AssertionError(f"no {key!r} in the fake agent log: " + json.dumps(
            [{k: v for k, v in r.items() if k in ("pid", "t", "cli", "probe", "stdin",
                                                  "mcp_ready", "exiting")} for r in self.log()],
            default=str)[:2000])


def make_assistant(svc: Any, fakes: Fakes, **kw: Any) -> Assistant:
    return Assistant(svc, env=fakes.env, detect_on_start=False, **kw)


def consent(a: Assistant, provider: str) -> dict[str, Any]:
    """Give the one-time consent a partially restricted provider needs (as the panel does)."""
    st = next(p for p in a.status()["providers"] if p["id"] == provider)
    return a.grant_consent(provider, st["install_id"], by=a.svc.local_session())


def run_chat(a: Assistant, message: str = "hi", **kw: Any) -> list[dict[str, Any]]:
    return list(a.chat(message, **kw))


def done(events: list[dict[str, Any]]) -> dict[str, Any]:
    assert events and events[-1]["type"] == "done", events
    return events[-1]


def errors(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [e for e in events if e["type"] == "error"]


#: Windows: GetExitCodeProcess's "still running" value
_STILL_ACTIVE = 259


def _windows_state(pid: int) -> str | int:
    """``"gone"`` (no such process), ``"running"`` (or not ours to query), or the exit code of
    a process that has exited but whose PID is still listed: Windows keeps a process object,
    and psutil keeps listing its PID, while anything holds a handle to it. psutil's
    ``status()`` does not tell these apart on Windows (it has no zombie state; issue #257)."""
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return "gone" if ctypes.get_last_error() == 87 else "running"  # 87: invalid parameter
    try:
        code = wintypes.DWORD()
        if not k32.GetExitCodeProcess(h, ctypes.byref(code)):
            return "running"
        return "running" if code.value == _STILL_ACTIVE else int(code.value)
    finally:
        k32.CloseHandle(h)


def cli_runs(fakes: Fakes) -> list[tuple[int, float | None]]:
    """``(pid, start time)`` of every agent CLI run the fakes logged, for :func:`wait_gone`."""
    return sorted({(r["pid"], r.get("started")) for r in fakes.log() if r.get("cli")},
                  key=lambda run: (run[0], run[1] or 0.0))


def _same_start(pid: int, started: float | None) -> bool:
    """False when the process now holding ``pid`` started at another time than ``started``
    (the start time the process logged): Windows reuses PIDs within seconds, so a short
    probe's PID can belong to another test's process by the time a survivor check looks."""
    if started is None:
        return True
    from aeroforge.portable.procs import process_start_time

    now = process_start_time(pid)
    return now is None or abs(now - started) <= 1.0


def alive(pid: int, started: float | None = None) -> bool:
    """True while the process ``pid`` is still running: not gone, not a zombie (POSIX), and
    on Windows not a process that has exited but whose PID is still listed. With ``started``,
    a process that started at another time holds a reused PID and does not count."""
    if not _same_start(pid, started):
        return False
    if os.name == "nt":  # os.kill(pid, 0) would terminate the process there
        return _windows_state(pid) == "running"
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    # a zombie still answers kill(0); ask ps for its state
    import subprocess

    st = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True)
    return bool(st.stdout.strip()) and not st.stdout.strip().startswith("Z")


def describe_process(pid: int) -> str:
    """What the process ``pid`` is now, for a failure message: running (with its name,
    status and command line), exited but still listed (Windows, with its exit code), or
    gone."""
    if os.name == "nt":
        state = _windows_state(pid)
        if state == "gone":
            return f"{pid}: gone"
        if state != "running":
            return f"{pid}: exited with code {state}, PID still listed"
    elif not alive(pid):
        return f"{pid}: gone"
    try:
        import psutil

        p = psutil.Process(pid)
        return f"{pid}: running, {p.name()} ({p.status()}): {' '.join(p.cmdline())[:200]}"
    except Exception as e:
        return f"{pid}: running ({type(e).__name__} reading its details)"


def wait_gone(pids: Any, timeout: float = 10.0) -> list[str]:
    """Wait, up to ``timeout`` seconds, until no process of ``pids`` is still running; return
    :func:`describe_process` of each one that still is (empty: all gone). Each item is a PID
    or a ``(pid, start time)`` pair (:func:`cli_runs`), so a reused PID is not counted.

    For the agent tests after a stop or a cancel: the product ends the tree before the turn's
    stream ends (``AgentProcess.kill_tree`` waits for every descendant, #251/#257). This
    bound only absorbs a runner too loaded for even that, and a process that outlives it is
    reported with its real state."""
    runs = sorted({p if isinstance(p, tuple) else (p, None) for p in pids},
                  key=lambda run: (run[0], run[1] or 0.0))
    end = time.monotonic() + timeout
    while True:
        running = [run for run in runs if alive(*run)]
        if not running or time.monotonic() >= end:
            return [describe_process(pid) for pid, _ in running]
        time.sleep(0.05)
