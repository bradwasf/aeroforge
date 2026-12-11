"""The user's login-shell environment, so a GUI-launched service finds agent CLIs.

A desktop app started from Finder/Explorer gets a bare PATH (``/usr/bin:/bin:...``), so CLIs
installed in ``~/.local/bin``, ``~/.opencode/bin``, Homebrew, nvm/fnm/mise shims and so on are
invisible. Like T3 Code, AeroForge reads ``PATH`` (and the version-manager variables that must
travel with it) from the user's *login shell* once, merges it ahead of the inherited PATH and
appends the vendor install folders. On Windows it merges the registry PATH (Process, Machine,
User scopes) and the well-known per-user CLI folders.

Nothing here writes shell startup files or the user's environment: the result is a *copy*
used only for the processes the assistant starts.

Portions derived from T3 Code (https://github.com/pingdotgg/t3code), Copyright (c) 2026 T3
Tools Inc., MIT License. Unofficial; not affiliated with or endorsed by T3 Tools Inc.
Ported from commit 90840d7f: ``packages/shared/src/shell.ts`` (login-shell capture command,
marker parsing, PATH merging, last-resort CLI folders, Windows PATH scopes),
``apps/server/src/os-jank.ts`` (hydration order, slow-shell retry, launchctl fallback) and
``packages/shared/src/vendorCliInstall.ts`` (vendor install folders).
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
from collections.abc import Mapping, Sequence
from pathlib import Path

__all__ = [
    "LOGIN_SHELL_ENV_NAMES",
    "build_env_capture_command",
    "extract_env_values",
    "hydrated_environment",
    "list_login_shell_candidates",
    "merge_path_entries",
    "refresh_environment",
    "vendor_cli_dirs",
]

log = logging.getLogger("aeroforge.ai")

#: PATH plus what must travel with it: mise's record of the entries it added (without it,
#: ``mise x`` can rebuild PATH behind a same-named wrapper and loop) and fnm's per-shell dir.
LOGIN_SHELL_ENV_NAMES = ("PATH", "__MISE_DIFF", "FNM_MULTISHELL_PATH")
LOGIN_SHELL_TIMEOUT_S = 5.0
SLOW_LOGIN_SHELL_TIMEOUT_S = 20.0
_NAME = re.compile(r"^[A-Z0-9_]+$")
_DEBUG_TRAP_SHELLS = {"bash", "zsh", "sh", "ksh", "ksh93"}
_POSIX_SYNTAX = ("__AEROFORGE_PRINTENV=$(", " || ")
_PRINTENV_SYNTAX = {**{s: _POSIX_SYNTAX for s in (*_DEBUG_TRAP_SHELLS, "dash", "ash")},
                    "fish": ("set -l __AEROFORGE_PRINTENV (", "; or ")}
_PRINTENV_LOOKUP = ("/bin/sh -c 'command -v printenv || { [ -n \"$1\" ] && PATH=\"$1\" "
                    "command -v printenv; } || printf %s /usr/bin/printenv' aeroforge")


def _start(name: str) -> str:
    return f"__AEROFORGE_ENV_{name}_START__"


def _end(name: str) -> str:
    return f"__AEROFORGE_ENV_{name}_END__"


def list_login_shell_candidates(platform: str, shell: str | None,
                                user_shell: str | None = None) -> list[str]:
    """``$SHELL``, then the account's login shell, then the platform default."""
    if user_shell is None:
        try:
            import pwd  # POSIX only

            user_shell = pwd.getpwuid(os.getuid()).pw_shell or None
        except (ImportError, KeyError, AttributeError, OSError):
            user_shell = None
    fallback = "/bin/zsh" if platform == "darwin" else "/bin/bash" if platform.startswith(
        "linux") else None
    out: list[str] = []
    for c in (shell, user_shell, fallback):
        c = (c or "").strip()
        if c and c not in out:
            out.append(c)
    return out


def build_env_capture_command(shell: str, names: Sequence[str],
                              inherited_path: str | None = None) -> str:
    """A command for ``<shell> -ilc`` that prints each variable between marker lines."""
    exe = Path(shell).name.lower()
    syntax = _PRINTENV_SYNTAX.get(exe)
    inherited = ":".join(os.path.abspath(e) for e in (inherited_path if inherited_path is not None
                                                     else os.environ.get("PATH", "")).split(":")
                         if e)
    esc = (inherited.replace("\\", "\\\\").replace("'", "\\'") if exe == "fish"
           else inherited.replace("'", "'\\''"))
    assignment, or_else = syntax or _POSIX_SYNTAX
    resolve = f"{assignment}{_PRINTENV_LOOKUP} '{esc}'); "
    parts = []
    for name in names:
        if not _NAME.match(name):
            raise ValueError(f"unsupported environment variable name: {name}")
        value = (f'printenv {name}{or_else}"$__AEROFORGE_PRINTENV" {name}{or_else}true'
                 if syntax else f"printenv {name} || true")
        parts.append("; ".join([f"printf '%s\\n' '{_start(name)}'", value,
                                f"printf '%s\\n' '{_end(name)}'"]))
    command = (resolve if syntax else "") + "; ".join(parts)
    # A DEBUG trap that echoes each command (e.g. into the terminal title) would print markers.
    if exe in _DEBUG_TRAP_SHELLS:
        return f"(trap - DEBUG) 2>/dev/null && trap - DEBUG; {command}"
    return command


def extract_env_values(output: str, names: Sequence[str]) -> dict[str, str]:
    """Values printed by :func:`build_env_capture_command`; unset/empty names are omitted."""
    out: dict[str, str] = {}
    for name in names:
        i = output.find(_start(name))
        if i < 0:
            continue
        j = i + len(_start(name))
        m = re.compile(r"\r?\n" + re.escape(_end(name)) + r"(?=\r?\n|$)").search(output, j)
        if m is None:
            continue
        value = re.sub(r"^\r?\n", "", output[j:m.start()])
        if value:
            out[name] = value
    return out


def _read_login_shell(shell: str, names: Sequence[str], timeout: float) -> dict[str, str]:
    """Run ``shell -ilc <capture>`` detached (no controlling TTY), stdout only.

    ``timeout`` is a hard bound (AI-D7): stdout is read by a thread and this never waits for
    EOF, so a background process the user's profile starts (in its own session, holding
    stdout open) cannot stall detection. On timeout the shell's process group is killed and
    :class:`subprocess.TimeoutExpired` raised."""
    proc = subprocess.Popen(
        [shell, "-ilc", build_env_capture_command(shell, names)],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    chunks: list[bytes] = []
    eof = threading.Event()

    def read() -> None:
        assert proc.stdout is not None
        try:
            for chunk in iter(lambda: proc.stdout.read1(65536), b""):  # type: ignore[union-attr]
                chunks.append(chunk)
        except (OSError, ValueError):
            pass
        finally:
            eof.set()

    threading.Thread(target=read, name="aeroforge-login-shell-read", daemon=True).start()
    try:
        code = proc.wait(timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (OSError, AttributeError):
            pass
        try:
            proc.wait(1.0)
        except subprocess.TimeoutExpired:
            pass
        raise
    finally:
        # The shell wrote everything before it exited; a descendant may keep the pipe open,
        # so wait only briefly for the reader (it is a daemon thread and is left behind).
        eof.wait(2.0)
    if code != 0:
        return {}
    return extract_env_values(b"".join(chunks).decode("utf-8", "replace"), names)


def _read_launchctl_path() -> str | None:
    try:
        r = subprocess.run(["/bin/launchctl", "getenv", "PATH"], capture_output=True,
                           text=True, timeout=2, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout.strip() or None


def merge_path_entries(preferred: str | None, inherited: str | None, platform: str) -> str | None:
    """Entries of ``preferred`` then ``inherited``, de-duplicated, order kept."""
    delim = ";" if platform == "win32" else ":"
    seen: set[str] = set()
    out: list[str] = []
    for value in (preferred, inherited):
        for e in (value or "").split(delim):
            e = e.strip()
            if platform == "win32":
                e = e.strip('"')
            key = e.lower() if platform == "win32" else e
            if e and key not in seen:
                seen.add(key)
                out.append(e)
    return delim.join(out) if out else None


def vendor_cli_dirs(platform: str, home: str, env: Mapping[str, str]) -> list[str]:
    """Where the vendors' own installers put their CLIs (not on an already-running PATH),
    plus OpenCode's installer folder and the usual package-manager folders."""
    if platform == "win32":
        profile = env.get("USERPROFILE") or home
        local = env.get("LOCALAPPDATA") or f"{profile}\\AppData\\Local"
        appdata = env.get("APPDATA")
        dirs = [f"{profile}\\.local\\bin", f"{local}\\Programs\\OpenAI\\Codex\\bin",
                f"{local}\\agy\\bin", f"{profile}\\.opencode\\bin",
                f"{local}\\Programs\\nodejs", f"{local}\\Volta\\bin", f"{local}\\pnpm",
                f"{profile}\\.bun\\bin", f"{profile}\\scoop\\shims"]
        if appdata:
            dirs.insert(0, f"{appdata}\\npm")
        return dirs
    h = env.get("HOME") or home
    brew = "/opt/homebrew/bin" if platform == "darwin" else "/home/linuxbrew/.linuxbrew/bin"
    return [f"{h}/.local/bin", f"{h}/.opencode/bin", brew, "/usr/local/bin"]


def _windows_registry_path(timeout: float = 5.0) -> str | None:
    """PATH from the Process, Machine and User scopes (an installer's PATH change is in the
    registry only), read with PowerShell without loading the profile."""
    script = ("$ErrorActionPreference='Stop'; "
              "try { [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false) } catch {}; "
              "(@([Environment]::GetEnvironmentVariable('PATH','Process'),"
              "[Environment]::GetEnvironmentVariable('PATH','Machine'),"
              "[Environment]::GetEnvironmentVariable('PATH','User')) | Where-Object { $_ }) -join ';'")
    for exe in ("pwsh.exe", "powershell.exe"):
        path = shutil.which(exe)
        if not path:
            continue
        try:
            r = subprocess.run([path, "-NoProfile", "-NonInteractive", "-Command", script],
                               capture_output=True, text=True, timeout=timeout, check=False,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.TimeoutExpired):
            continue
        if r.returncode == 0 and r.stdout.strip():
            return r.stdout.strip()
    return None


def _hydrate(base: Mapping[str, str], platform: str) -> dict[str, str]:
    env = dict(base)
    home = env.get("HOME") or env.get("USERPROFILE") or str(Path.home())
    if platform == "win32":
        reg = _windows_registry_path()
        path_key = next((k for k in env if k.upper() == "PATH"), "PATH")
        merged = merge_path_entries(reg, env.get(path_key), platform)
        merged = merge_path_entries(merged, ";".join(vendor_cli_dirs(platform, home, env)),
                                    platform)
        for k in [k for k in env if k.upper() == "PATH"]:
            del env[k]
        if merged:
            env["PATH"] = merged
        return env
    env.setdefault("HOME", home)
    shell_env: dict[str, str] = {}
    waited = False
    for shell in list_login_shell_candidates(platform, env.get("SHELL")):
        try:
            shell_env = _read_login_shell(shell, LOGIN_SHELL_ENV_NAMES, LOGIN_SHELL_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            # A profile can be slow while the machine boots; wait for it once.
            if not waited:
                waited = True
                try:
                    shell_env = _read_login_shell(shell, LOGIN_SHELL_ENV_NAMES,
                                                  SLOW_LOGIN_SHELL_TIMEOUT_S)
                except (OSError, subprocess.TimeoutExpired):
                    shell_env = {}
        except OSError:
            shell_env = {}
        if shell_env.get("PATH"):
            break
    fallback = _read_launchctl_path() if platform == "darwin" and not shell_env.get(
        "PATH") else None
    shell_path = shell_env.get("PATH") or fallback
    multishell = shell_env.get("FNM_MULTISHELL_PATH") if shell_env.get("PATH") else None
    stale = env.get("FNM_MULTISHELL_PATH") if multishell else None

    def drop_stale(p: str | None) -> str | None:
        if not (stale and stale != multishell and p):
            return p
        return ":".join(e for e in p.split(":") if e != stale and not e.startswith(stale + "/"))

    merged = merge_path_entries(drop_stale(shell_path), drop_stale(env.get("PATH")), platform)
    # Vendor install folders go *after* the user's PATH so their own choice still wins.
    extra = [d for d in vendor_cli_dirs(platform, home, env) if os.path.isdir(d)]
    merged = merge_path_entries(merged, ":".join(extra), platform)
    if merged:
        env["PATH"] = merged
    if shell_env.get("PATH") and shell_env.get("__MISE_DIFF"):
        env["__MISE_DIFF"] = shell_env["__MISE_DIFF"]
    if multishell:
        env["FNM_MULTISHELL_PATH"] = multishell
    return env


_lock = threading.Lock()
_cached: dict[str, str] | None = None


def hydrated_environment(base: Mapping[str, str] | None = None, *,
                         platform: str | None = None) -> dict[str, str]:
    """A copy of ``base`` (default ``os.environ``) whose PATH includes the login shell's and
    the vendor CLI folders. Computed once per process (``refresh_environment`` re-reads)."""
    global _cached
    plat = platform or sys.platform
    if base is not None:
        return _hydrate(base, plat)
    with _lock:
        if _cached is None:
            try:
                _cached = _hydrate(os.environ, plat)
            except Exception as e:  # never let PATH hydration break the service
                log.info("could not read the login-shell PATH: %s", e)
                _cached = dict(os.environ)
        return dict(_cached)


def refresh_environment() -> dict[str, str]:
    """Re-read the login shell (a CLI installed since start-up is found without restart)."""
    global _cached
    with _lock:
        _cached = None
    return hydrated_environment()
