"""Find agent CLIs on a PATH and probe their versions, cached by a binary fingerprint.

* :func:`resolve_command` searches each PATH entry (Windows: ``PATHEXT`` spellings, and npm
  ``.cmd`` shims that only launch a native ``.exe`` are resolved to that ``.exe``).
* :func:`launch_argv` is what every agent process and probe is started with. On Windows a
  ``.cmd``/``.bat`` file is run by ``cmd.exe``, which reads the command line again with its
  own rules (``&``, ``|``, ``%VAR%``, quotes, line breaks), so arguments could be cut short or
  run as commands. An npm shim that starts a Node script is started as ``node <script>``
  instead; any other batch file is started only with arguments ``cmd.exe`` leaves alone.
* :func:`is_launcher` recognises version-manager shims (volta, mise, aqua; Windows non-.exe
  launchers and bun/scoop shim markers; POSIX ``#!`` scripts). A launcher's answer depends on
  the environment, so its probe result expires after 5 minutes and is not persisted.
* :class:`ProbeCache` keys results by ``real path : size : mtime : inode : extra`` — a CLI
  replaced in place (update, reinstall) is re-probed; a failed probe is retried after 60 s.
  Successful probes of native binaries persist in ``<cache dir>/<name>.json``.

Portions derived from T3 Code (https://github.com/pingdotgg/t3code), Copyright (c) 2026 T3
Tools Inc., MIT License. Unofficial; not affiliated with or endorsed by T3 Tools Inc.
Ported from commit 90840d7f: ``apps/server/src/provider/localBinaryProbe.ts`` and the PATH
search / npm-shim parts of ``packages/shared/src/shell.ts``.
"""

from __future__ import annotations

import json
import os
import re
import signal
import stat
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from aeroforge.portable.files import change_time_ns

__all__ = [
    "VERSION_PATTERN",
    "BatchArgumentsRefused",
    "ProbeCache",
    "fingerprint",
    "is_launcher",
    "launch_argv",
    "npm_shim_executable",
    "npm_shim_node_script",
    "parse_version",
    "resolve_command",
    "resolve_command_all",
    "run_capture",
]

VERSION_PATTERN = re.compile(r"\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?")
RETRY_AFTER_S = 60.0
LAUNCHER_TTL_S = 300.0


def parse_version(text: str | None) -> str | None:
    m = VERSION_PATTERN.search(text or "")
    return m.group(0) if m else None


def _pathext(env: Mapping[str, str]) -> list[str]:
    raw = next((v for k, v in env.items() if k.upper() == "PATHEXT" and v), None)
    if not raw:
        return [".COM", ".EXE", ".BAT", ".CMD"]
    out: list[str] = []
    for e in raw.split(";"):
        e = e.strip()
        if e:
            e = (e if e.startswith(".") else "." + e).upper()
            if e not in out:
                out.append(e)
    return out or [".COM", ".EXE", ".BAT", ".CMD"]


def _candidates(command: str, platform: str, env: Mapping[str, str]) -> list[str]:
    if platform != "win32":
        return [command]
    exts = _pathext(env)
    ext = os.path.splitext(command)[1]
    if ext and ext.upper() in exts:
        stem = command[: -len(ext)]
        return list(dict.fromkeys([command, stem + ext.upper(), stem + ext.lower()]))
    out: list[str] = []
    for e in exts:
        out += [command + e, command + e.lower()]
    return list(dict.fromkeys(out))


def _is_exec(path: str, platform: str) -> bool:
    try:
        st = os.stat(path)
    except OSError:
        return False
    if not stat.S_ISREG(st.st_mode):
        return False
    return platform == "win32" or os.access(path, os.X_OK)


_NPM_SHIM_PREFIX = ["@ECHO off", "GOTO start", ":find_dp0", "SET dp0=%~dp0", "EXIT /b", ":start",
                    "SETLOCAL", "CALL :find_dp0"]
_NPM_SHIM_RUN = re.compile(r'^"%dp0%\\([^"%]+\.exe)" +%\*$')


def npm_shim_executable(shim: str) -> str | None:
    """The native ``.exe`` an npm ``.cmd`` shim only forwards to (so it can be spawned
    directly and stays in the kill-on-close job), else ``None``."""
    if not shim.lower().endswith(".cmd"):
        return None
    try:
        lines = [x for x in Path(shim).read_text(encoding="utf-8").splitlines() if x]
    except OSError:
        return None
    if len(lines) != len(_NPM_SHIM_PREFIX) + 1 or lines[:-1] != _NPM_SHIM_PREFIX:
        return None
    m = _NPM_SHIM_RUN.match(lines[-1])
    if not m:
        return None
    exe = os.path.join(os.path.dirname(shim), m.group(1))
    return exe if os.path.isfile(exe) else None


_NPM_SHIM_NODE = ['IF EXIST "%dp0%\\node.exe" (', 'SET "_prog=%dp0%\\node.exe"', ') ELSE (',
                  'SET "_prog=node"', "SET PATHEXT=%PATHEXT:;.JS;=;%", ")"]
_NPM_SHIM_NODE_RUN = re.compile(r'^endLocal & goto #_undefined_# 2>NUL \|\| title %COMSPEC% & '
                                r'"%_prog%" +"%dp0%\\([^"%]+)" %\*$')


def npm_shim_node_script(shim: str) -> str | None:
    """The script an npm ``.cmd`` shim only runs with Node (``"%_prog%" "%dp0%\\<script>"
    %*``, the shim npm writes for a package's ``bin`` with a ``node`` shebang), else
    ``None``."""
    if not shim.lower().endswith(".cmd"):
        return None
    try:
        lines = [x.strip() for x in Path(shim).read_text(encoding="utf-8").splitlines()]
    except (OSError, UnicodeDecodeError):
        return None
    lines = [x for x in lines if x]
    n = len(_NPM_SHIM_PREFIX)
    if (len(lines) != n + len(_NPM_SHIM_NODE) + 1 or lines[:n] != _NPM_SHIM_PREFIX
            or lines[n:-1] != _NPM_SHIM_NODE):
        return None
    m = _NPM_SHIM_NODE_RUN.match(lines[-1])
    if not m:
        return None
    base = os.path.abspath(os.path.dirname(shim))
    script = os.path.abspath(os.path.join(base, *m.group(1).split("\\")))
    # confined to the shim's folder: a drive-relative or rooted part ("C:x.js", "\\x.js")
    # would otherwise resolve somewhere the shim itself never runs
    try:
        inside = os.path.commonpath([os.path.normcase(base), os.path.normcase(script)]) == \
            os.path.normcase(base)
    except ValueError:  # another drive (Windows)
        inside = False
    if not inside:
        return None
    return script if os.path.isfile(script) else None


class BatchArgumentsRefused(OSError):
    """A Windows batch file was to be started with arguments ``cmd.exe`` would re-read."""


#: Arguments ``cmd.exe`` passes on as they are: no metacharacter, quote, variable, space,
#: line break or argument delimiter (``=``, ``,``, ``;`` split a batch file's ``%1``); an
#: empty argument is written as ``""``, which it also leaves alone.
_BATCH_INERT = re.compile(r"[A-Za-z0-9_.:/\\+@~-]*")

#: Characters that make ``cmd.exe`` split or act on the batch file's own path. Python quotes
#: the path only when it holds a space or tab, so the metacharacters matter only without one
#: (``C:\\Program Files (x86)\\...`` is quoted and safe); ``%`` (variable expansion) and line
#: breaks matter even inside quotes.
_BATCH_PATH_UNSAFE_UNQUOTED = re.compile(r'[&|<>^()!]')
_BATCH_PATH_UNSAFE = re.compile(r'[%"\r\n]')


def _batch_path_safe(path: str) -> bool:
    if _BATCH_PATH_UNSAFE.search(path):
        return False
    return bool(re.search(r"[ \t]", path)) or not _BATCH_PATH_UNSAFE_UNQUOTED.search(path)


def _is_batch(path: str) -> bool:
    # CreateProcess also runs "x.cmd." and "x.cmd " as batch files
    return os.path.splitext(path.rstrip(" ."))[1].lower() in (".bat", ".cmd")


def launch_argv(argv: list[str], env: Mapping[str, str], platform: str) -> list[str]:
    """The command line to start ``argv`` with.

    Unchanged except on Windows for a batch file: an npm shim that runs a Node script becomes
    ``[node, script, *args]`` (the ``node.exe`` beside the shim, else the first one on
    ``env``'s PATH; unlike the shim's own ``cmd.exe`` lookup, never the working folder);
    any other batch file is started as it is if every
    argument is inert to ``cmd.exe``, and :class:`BatchArgumentsRefused` is raised otherwise.
    Python quotes arguments for the program's C runtime, not for ``cmd.exe``, which would
    act on ``&``, ``|``, ``%VAR%`` or a line break in an argument (the "BatBadBut" class).
    """
    if platform != "win32" or not argv or not _is_batch(argv[0]):
        return list(argv)
    script = npm_shim_node_script(argv[0])
    if script:
        beside = os.path.join(os.path.dirname(argv[0]), "node.exe")
        exts = [e for e in _pathext(env) if e != ".JS"]
        node = beside if os.path.isfile(beside) else resolve_command(
            "node", {**env, "PATHEXT": ";".join(exts)}, platform)
        if node and os.path.splitext(node)[1].lower() in (".exe", ".com"):
            return [node, script, *argv[1:]]
    if _batch_path_safe(argv[0]) and all(
            _BATCH_INERT.fullmatch(a) for a in argv[1:]):
        return list(argv)
    raise BatchArgumentsRefused(
        f"{argv[0]} is a batch file, and Windows would pass its arguments through cmd.exe, "
        "which can change them or run part of them as commands; AeroForge does not start it "
        "with these arguments. Install the program's native .exe (or its npm package, whose "
        "Node script AeroForge starts directly), or point AeroForge at that program.")


def resolve_command_all(command: str, env: Mapping[str, str], platform: str) -> list[str]:
    """Every match of ``command`` on ``env['PATH']`` in PATH order (an explicit path is
    checked as given)."""
    if os.sep in command or "/" in command or (platform == "win32" and "\\" in command):
        expanded = os.path.expanduser(command)
        return [c for c in _candidates(expanded, platform, env) if _is_exec(c, platform)][:1]
    path = next((v for k, v in env.items() if k.upper() == "PATH"), "") or ""
    out: list[str] = []
    for entry in path.split(";" if platform == "win32" else ":"):
        entry = entry.strip().strip('"') if platform == "win32" else entry
        if not entry:
            continue
        for name in _candidates(command, platform, env):
            full = os.path.join(entry, name)
            if _is_exec(full, platform):
                if platform == "win32":
                    full = npm_shim_executable(full) or full
                if full not in out:
                    out.append(full)
                break
    return out


def resolve_command(command: str, env: Mapping[str, str], platform: str) -> str | None:
    hits = resolve_command_all(command, env, platform)
    return hits[0] if hits else None


def is_launcher(real_path: str, platform: str) -> bool:
    name = os.path.basename(real_path)
    if re.match(r"^(?:volta-shim|mise|aqua-proxy)(?:\.exe)?$", name, re.I):
        return True
    if platform == "win32":
        root, ext = os.path.splitext(real_path)
        if ext.lower() != ".exe":
            return True
        for marker in (".bunx", ".shim"):
            try:
                if os.path.getsize(root + marker) > 0:
                    return True
            except OSError:
                pass
        return False
    try:
        with open(real_path, "rb") as f:
            return f.read(2) == b"#!"
    except OSError:
        return False


def fingerprint(real_path: str, extra: str | None = None) -> str | None:
    """``real:size:mtime_ms:inode:ctime_ns:extra`` (``None`` if the file cannot be stat'ed).

    ``st_ctime_ns`` is part of it because only the kernel sets it: an in-place rewrite of the
    same size whose mtime is put back keeps the inode, size and mtime, but not the ctime
    (AI-R3-1). A chmod or a new hard link also moves it, which only means asking again. On
    Windows ``st_ctime`` is the creation time, so NTFS ``ChangeTime`` stands in for it
    (:func:`aeroforge.portable.files.change_time_ns`); a process that can write the file's
    attributes can also set ``ChangeTime``, so there a deliberate rewrite can keep it."""
    try:
        st = os.stat(real_path)
    except OSError:
        return None
    return (f"{real_path}:{st.st_size}:{int(st.st_mtime * 1000)}:{st.st_ino}:"
            f"{change_time_ns(real_path, st)}:{extra or ''}")


def run_capture(argv: list[str], *, env: Mapping[str, str], timeout: float, cwd: str | None = None,
                max_bytes: int = 64 * 1024, stdin_text: str | None = None,
                ) -> tuple[int | None, str]:
    """Run a short probe in its own process group; ``(exit code | None on timeout, stdout)``.

    stderr is discarded; on timeout the whole group is killed."""
    kw: dict[str, Any] = {}
    if os.name == "nt":
        kw["creationflags"] = (getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                               | getattr(subprocess, "CREATE_NO_WINDOW", 0))
    else:
        kw["start_new_session"] = True
    try:
        argv = launch_argv(argv, env, sys.platform)
        proc = subprocess.Popen(
            argv, env=dict(env), cwd=cwd or os.path.expanduser("~"),
            stdin=subprocess.PIPE if stdin_text is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, **kw)
    except OSError:
        return 127, ""
    try:
        out, _ = proc.communicate(stdin_text.encode() if stdin_text is not None else None,
                                  timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_group(proc)
        try:
            proc.communicate(timeout=2)
        except subprocess.TimeoutExpired:
            pass
        return None, ""
    return proc.returncode, out[:max_bytes].decode("utf-8", "replace")


def _kill_group(proc: subprocess.Popen[Any]) -> None:
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                           capture_output=True, check=False)
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except OSError:
        pass


@dataclass
class _Entry:
    fingerprint: str
    value: Any
    expires_at: float | None


class ProbeCache:
    """Fingerprint-keyed probe results (in memory; native binaries also on disk)."""

    def __init__(self, cache_dir: Path | None) -> None:
        self.cache_dir = cache_dir
        self._mem: dict[str, _Entry] = {}
        self._lock = threading.Lock()
        self._generation = 0

    def _file(self, name: str) -> Path | None:
        return None if self.cache_dir is None else self.cache_dir / f"{name}.json"

    def _read_persisted(self, name: str, path: str, fp: str) -> Any:
        f = self._file(name)
        if f is None:
            return None
        try:
            rec = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if rec.get("executable_path") == path and rec.get("fingerprint") == fp:
            return rec.get("value")
        return None

    def _write_persisted(self, name: str, path: str, fp: str, value: Any) -> None:
        f = self._file(name)
        if f is None:
            return
        try:
            f.parent.mkdir(parents=True, exist_ok=True)
            tmp = f.with_suffix(".tmp")
            tmp.write_text(json.dumps({"executable_path": path, "fingerprint": fp,
                                       "value": value}), encoding="utf-8")
            os.replace(tmp, f)
        except OSError:
            pass

    def probe(self, *, name: str, path: str, fp: str, persists: bool,
              run: Callable[[], Any], ok: Callable[[Any], bool] = lambda v: v is not None,
              now: Callable[[], float] = time.monotonic) -> Any:
        key = f"{name}\0{path}"
        gen = self._generation
        with self._lock:
            e = self._mem.get(key)
            if e and e.fingerprint == fp and (e.expires_at is None or now() < e.expires_at):
                return e.value
        if persists:
            v = self._read_persisted(name, path, fp)
            if v is not None:
                with self._lock:
                    if gen == self._generation:
                        self._mem[key] = _Entry(fp, v, None)
                return v
        value = run()
        good = ok(value)
        if good and persists:  # only successful probes persist; failures retry next start
            self._write_persisted(name, path, fp, value)
        ttl = RETRY_AFTER_S if not good else (None if persists else LAUNCHER_TTL_S)
        with self._lock:
            if gen == self._generation:
                self._mem[key] = _Entry(fp, value, None if ttl is None else now() + ttl)
        return value

    def clear(self) -> None:
        with self._lock:
            self._generation += 1
            self._mem.clear()
