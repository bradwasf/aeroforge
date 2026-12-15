"""Where projects live, and path-safe project ids.

``AEROFORGE_HOME`` (environment) replaces the default home ``<repo>/.aeroforge``; projects
are directories under ``<home>/projects/<project id>``. Project ids are restricted to
``[a-z0-9][a-z0-9_-]{0,63}`` and every resolved path is checked to lie inside the projects
directory, so names and ids can never traverse out of it.
"""

from __future__ import annotations

import os
import re
import sys
import unicodedata
from pathlib import Path

from aeroforge.service.errors import InvalidRequestError

__all__ = [
    "PROJECT_ID",
    "default_home",
    "default_state_dir",
    "plain_windows_path",
    "project_dir",
    "repo_root",
    "slugify",
    "validate_id",
]

PROJECT_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_GENERIC_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")


def repo_root() -> Path | None:
    """The source checkout containing this package (``.git`` + ``pyproject.toml``), if any."""
    for parent in Path(__file__).resolve().parents:
        if (parent / "pyproject.toml").is_file() and (parent / ".git").exists():
            return parent
    return None


def default_home() -> Path:
    """``$AEROFORGE_HOME`` if set, else ``<repo>/.aeroforge``, else ``./.aeroforge``."""
    env = os.environ.get("AEROFORGE_HOME")
    if env:
        return Path(env).expanduser()
    root = repo_root()
    return (root if root is not None else Path.cwd()) / ".aeroforge"


def default_state_dir() -> Path:
    """Per-user AeroForge state directory (not the project home): the API token files and the
    secret store.

    ``$AEROFORGE_STATE_DIR`` if set; else ``%LOCALAPPDATA%\\AeroForge`` on Windows,
    ``~/Library/Application Support/AeroForge`` on macOS, ``$XDG_STATE_HOME/aeroforge`` or
    ``~/.local/state/aeroforge`` elsewhere. ``aeroforge-server --state-dir`` sets the variable
    for its own process, so every part of the server agrees on one directory.
    """
    env = os.environ.get("AEROFORGE_STATE_DIR")
    if env:
        return Path(env).expanduser()
    home = Path.home()
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA")
        return (Path(base) if base else home / "AppData" / "Local") / "AeroForge"
    if sys.platform == "darwin":
        return home / "Library" / "Application Support" / "AeroForge"
    xdg = os.environ.get("XDG_STATE_HOME")
    return (Path(xdg) if xdg else home / ".local" / "state") / "aeroforge"


def slugify(name: str) -> str:
    """Project id derived from a display name (ASCII, lowercase, ``-`` separated)."""
    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii").lower()
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")[:64].strip("-")
    if not s:
        raise InvalidRequestError(f"cannot derive a project id from name {name!r}")
    return s


def validate_id(value: str, *, kind: str = "id", pattern: re.Pattern[str] = _GENERIC_ID) -> str:
    """Return ``value`` if it is a safe identifier, else raise ``InvalidRequestError``."""
    if not isinstance(value, str) or not pattern.match(value) or ".." in value:
        raise InvalidRequestError(f"invalid {kind} {value!r}")
    return value


#: a module flag, so the Windows path handling is unit-tested on any OS
_WINDOWS = os.name == "nt"
#: the extended-length ("verbatim") path prefixes of Windows' final-path API
_VERBATIM = "\\\\?\\"
_VERBATIM_UNC = "\\\\?\\UNC\\"


def plain_windows_path(text: str) -> str:
    """``text`` without a leading extended-length prefix: ``\\\\?\\C:\\x`` -> ``C:\\x`` and
    ``\\\\?\\UNC\\server\\share`` -> ``\\\\server\\share``. Pure; other text is returned as is."""
    if text.startswith(_VERBATIM_UNC):
        return "\\\\" + text[len(_VERBATIM_UNC) :]
    if text.startswith(_VERBATIM):
        rest = text[len(_VERBATIM) :]
        if re.match(r"^[a-zA-Z]:\\", rest) or rest.startswith("/"):
            return rest
    return text


def _resolved(path: Path) -> Path:
    """``path.resolve()``; on Windows without the extended-length prefix unless ``path`` had it.

    ``ntpath.realpath`` (behind ``Path.resolve``) strips the ``\\\\?\\`` prefix of the final path
    only when a second lookup of the plain path agrees with the first: it resolves, or fails
    with the same error. When the path's folders are created between the two lookups (a
    missing ``projects`` folder gives ``ERROR_PATH_NOT_FOUND``, then, once another request has
    made it, ``ERROR_FILE_NOT_FOUND``), the prefix is kept, and the same folder compares unequal
    to one resolved without it (#220). Both name the same file, so the prefix is dropped here."""
    r = path.resolve()
    if _WINDOWS and not str(path).startswith(_VERBATIM):
        r = Path(plain_windows_path(str(r)))
    return r


def project_dir(projects: Path, project_id: str) -> Path:
    """``<projects>/<project_id>``, after validating the id and containment."""
    validate_id(project_id, kind="project id", pattern=PROJECT_ID)
    base = _resolved(projects)
    p = _resolved(base / project_id)
    if p.parent != base:
        raise InvalidRequestError(f"invalid project id {project_id!r}")
    return p
