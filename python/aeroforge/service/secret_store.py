"""Per-user secret store: the custom AI endpoint's API key.

Secrets never go into the settings file: the AeroForge home is the user's portable data and is
copied by backups. They live in the per-user server state directory, beside the API token:
``<state dir>/secrets/<home id>/<name>.json``, where ``<home id>`` is derived from the
resolved home path (several homes on one machine keep separate keys).

* **Owner-only.** The directories are created 0700 and each file 0600 from the moment it
  exists (``O_EXCL`` on a temporary name, then an atomic rename), on POSIX; on Windows the
  per-user ``%LOCALAPPDATA%`` ACL applies, as for the API token.
* **Write-only.** :meth:`SecretStore.describe` reports only whether a key is set, the origin
  it is bound to and when it was saved. The key itself is returned only by
  :meth:`SecretStore.key_for`, to the code that sends it.
* **Bound to an origin.** A key is saved together with the ``scheme://host:port`` of the
  endpoint it was entered for, and :meth:`SecretStore.key_for` returns it only for that
  origin. Changing the endpoint's address to another server therefore never sends the saved
  key there; the user is asked for the key again.
* **Not readable by imports.** The import guard refuses every file under the state directory
  (:mod:`aeroforge.service.importing`).

This protects the key from being shared or backed up with the home and from the agents'
tools. It does not protect it from other programs running as the same OS user: they can read
the file, as they can read the API token (see SECURITY.md).
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import secrets as _secrets
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from aeroforge.project.fsutil import fsync_dir, replace

__all__ = ["CUSTOM_ENDPOINT_KEY", "SecretStore", "endpoint_origin", "valid_api_key"]

#: The only secret today: the custom OpenAI-compatible endpoint's API key.
CUSTOM_ENDPOINT_KEY = "assistant-custom"
MAX_KEY_CHARS = 4096
_DEFAULT_PORTS = {"http": 80, "https": 443}


def endpoint_origin(url: str | None) -> str | None:
    """``scheme://host:port`` of an http(s) URL (lower case, default port explicit), or
    ``None`` if ``url`` is not one."""
    if not url:
        return None
    try:
        u = urlsplit(url.strip())
        port = u.port
    except ValueError:
        return None
    scheme = (u.scheme or "").lower()
    if scheme not in _DEFAULT_PORTS or not u.hostname:
        return None
    host = u.hostname.lower()
    if ":" in host:  # IPv6 literal
        host = f"[{host}]"
    return f"{scheme}://{host}:{port or _DEFAULT_PORTS[scheme]}"


def valid_api_key(value: object) -> bool:
    """A non-empty printable string without spaces, at most :data:`MAX_KEY_CHARS` long."""
    return (isinstance(value, str) and 0 < len(value) <= MAX_KEY_CHARS and value.isprintable()
            and not any(c.isspace() for c in value))


class SecretStore:
    """Secrets of one AeroForge home (see the module docstring)."""

    def __init__(self, state_dir: Path | str, home: Path | str) -> None:
        home_id = hashlib.sha256(
            os.fsencode(str(Path(home).expanduser().absolute().resolve()))).hexdigest()[:16]
        self.root = Path(state_dir).expanduser() / "secrets"
        self.dir = self.root / home_id

    def _file(self, name: str) -> Path:
        if not name.replace("-", "").isalnum():
            raise ValueError("invalid secret name")
        return self.dir / f"{name}.json"

    def _read(self, name: str) -> dict[str, Any] | None:
        try:
            data = json.loads(self._file(name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(data, dict) or not valid_api_key(data.get("api_key")):
            return None
        return data

    def stamp(self, name: str) -> str:
        """Changes whenever the secret is set, replaced or removed (never reveals it)."""
        try:
            st = os.stat(self._file(name))
        except OSError:
            return "none"
        return f"{st.st_mtime_ns}:{st.st_size}:{st.st_ino}"

    def describe(self, name: str, origin: str | None = None) -> dict[str, Any]:
        """``{"set", "origin", "updated", "matches"}``: never the secret itself. ``matches``
        compares the saved origin with ``origin`` (the endpoint currently configured)."""
        data = self._read(name)
        if data is None:
            return {"set": False, "origin": None, "updated": None, "matches": False}
        saved = data.get("origin") if isinstance(data.get("origin"), str) else None
        return {"set": True, "origin": saved,
                "updated": data.get("updated") if isinstance(data.get("updated"), str) else None,
                "matches": origin is not None and saved == origin}

    def key_for(self, name: str, origin: str | None) -> str | None:
        """The saved key if it was saved for ``origin``; otherwise ``None``."""
        data = self._read(name)
        if data is None or origin is None or data.get("origin") != origin:
            return None
        return str(data["api_key"])

    def set(self, name: str, api_key: str, origin: str) -> None:
        """Save ``api_key`` for ``origin`` (owner-only file, atomic replace)."""
        if not valid_api_key(api_key):
            raise ValueError("the API key has an invalid format")
        if endpoint_origin(origin) != origin:
            raise ValueError("invalid endpoint origin")
        body = json.dumps({"api_key": api_key, "origin": origin,
                           "updated": datetime.now(UTC).isoformat(timespec="seconds")})
        self._private_dirs()
        dest = self._file(name)
        tmp = dest.with_name(f".{dest.name}.{_secrets.token_hex(6)}.tmp")
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        flags |= getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
        fd = os.open(tmp, flags, 0o600)
        try:
            if os.name != "nt" and os.fstat(fd).st_mode & 0o077:
                raise PermissionError("the secret file was created group/world-accessible")
            data = body.encode("utf-8")
            view = memoryview(data)
            while view:
                view = view[os.write(fd, view):]
            os.fsync(fd)
        except BaseException:
            os.close(fd)
            with contextlib.suppress(OSError):
                os.unlink(tmp)
            raise
        os.close(fd)
        replace(tmp, dest)
        fsync_dir(self.dir)

    def clear(self, name: str) -> None:
        """Remove the secret (no error if there is none)."""
        with contextlib.suppress(FileNotFoundError):
            os.unlink(self._file(name))

    def _private_dirs(self) -> None:
        for d in (self.root.parent, self.root, self.dir):
            d.mkdir(parents=True, exist_ok=True, mode=0o700)
        if os.name != "nt":
            for d in (self.root, self.dir):
                os.chmod(d, 0o700)
