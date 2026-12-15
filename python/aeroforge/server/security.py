"""Request guard and API token for the local HTTP API (DNS rebinding, CSRF, other local users).

The API listens on loopback only, but loopback is reachable by every local process of every
OS user and, through the user's browser, by any web page. This module closes those paths:

* **Host allow-list** (DNS rebinding): a rebound page's requests carry its own host name, so
  only ``127.0.0.1:<port>``, ``localhost:<port>`` and ``[::1]:<port>`` for the configured
  port are served, plus the hosts of the configured UI origins (the web IDE's dev server
  proxies ``/api`` with the browser's ``Host``). Anything else gets **421**, a missing or
  repeated ``Host`` **400**. Applies to HTTP and the WebSocket.
* **Origin allow-list** (CSRF, cross-site WebSocket): a request carrying an ``Origin`` that is
  not one of the configured UI origins (including ``null``) gets **403**. Browsers always
  send ``Origin`` on cross-origin requests and on WebSocket handshakes. A request without
  ``Origin`` (CLI, scripts) is accepted only together with a valid token, which every
  non-public endpoint requires anyway.
* **Per-start token** (other local users and processes): ``secrets.token_urlsafe(32)``,
  required as ``Authorization: Bearer <token>`` on every endpoint except the public ones
  (:data:`PUBLIC_PATHS`), compared with :func:`hmac.compare_digest`. The WebSocket takes it in
  the ``Sec-WebSocket-Protocol`` offer (``aeroforge.v1, aeroforge.token.<token>``), because
  browsers cannot set headers on a WebSocket, and never in the URL (URLs end up in logs and
  history). Missing or wrong → **401**.
* **JSON only**: a request body must be ``application/json`` (**415** otherwise), whatever
  the FastAPI version does with untyped bodies.
* **Body size**: ``Content-Length`` or the streamed body above ``max_body_bytes`` → **413**.
  ``body_limits`` raises the limit for specific ``POST`` routes only (the geometry import,
  whose body carries base64 file content); the token is checked before any body is read.
* **Large bodies, one at a time**: a request to a raised-limit route whose body may exceed
  ``max_body_bytes`` (declared larger, or not declared) waits for a slot before its body is
  read: at most ``large_body_concurrency`` (default 1) are buffered and served at once. One
  that cannot get a slot within ``large_body_wait_s`` (default 10 s) is answered **503**
  ``unavailable`` with ``Retry-After``. A waiting request holds only what the HTTP server has
  read ahead (uvicorn pauses reading at 64 KiB), so the cap bounds the memory that uploads
  take (an import holds its body, the decoded files and the importer's data).
* **Body-read deadline for slotted requests** (issues #91, #101): a request holding a
  large-body slot must deliver its whole body within ``large_body_read_s`` (the floor,
  default 30 s) plus its declared ``Content-Length`` at ``large_body_min_rate`` (default
  512 KiB/s) of getting the slot (:func:`large_body_deadline_s`), or it is answered
  **408** ``request_timeout`` with ``Connection: close`` and the slot is released. A body
  without a declared length gets the floor plus what it has delivered so far at the
  minimum rate: each chunk extends its deadline by the chunk's size at that rate, so a
  stalled one is refused after the floor and a steady one at the rate or faster is served
  up to the route's size limit (413 beyond). uvicorn has no body-read timeout of its own
  (its ``timeout_keep_alive`` applies only between requests), so without it a client that
  sent its headers and stalled (or dribbled bytes) held the only slot for ever. A trickle
  slower than the minimum rate cannot extend the deadline. Until #101 the deadline was a
  flat 60 s whatever the size, so a 64 MiB upload needed at least 1.1 MB/s. Worst case,
  another large upload is refused (503 after its 10 s wait) for the deadline of the largest
  body the route accepts: 30 + 173 s for the import route's 86.3 MiB of JSON (a 64 MiB
  file). A 64 MiB upload over loopback takes well under a second (measured in
  tests/test_import_service.py), thousands of times faster than the minimum rate.
* **Launch-code exchange** (:data:`EXCHANGE_PATH`): the one ``POST`` served without a token,
  and only to a request whose ``Origin`` is a UI origin (browsers always send it on ``POST``;
  without an ``Origin`` the token is required as everywhere else). It is how the web UI
  obtains the token without the token ever appearing in a URL: the launch URL carries a
  single-use, short-lived *launch code* (:func:`mint_launch_code`, :class:`LaunchCodes`) in
  its fragment, and the UI swaps it for the token in a same-origin ``POST``. No other web
  origin can read the token from the response.

The token is written to ``<state dir>/server/api-token-<port>`` with mode 0600 at creation
(``os.open`` with ``O_CREAT | O_EXCL | O_NOFOLLOW``), so it is never readable by other users,
not even briefly. The state directory is per user and separate from the project home, so no
agent tool (which only sees project data) returns its path. On Windows the mode bits are not
enforced; the file relies on the per-user profile ACL of ``%LOCALAPPDATA%``.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import hmac
import io
import ipaddress
import json
import math
import os
import re
import secrets
import stat
import threading
import time
from collections.abc import Awaitable, Callable, Iterable, Mapping, MutableMapping
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

__all__ = [
    "DEFAULT_LARGE_BODY_MIN_RATE",
    "DEFAULT_LARGE_BODY_READ_S",
    "DEFAULT_MAX_BODY_BYTES",
    "EXCHANGE_PATH",
    "LAUNCH_CODE_TTL_S",
    "PUBLIC_PATHS",
    "TOKEN_SUBPROTOCOL_PREFIX",
    "WS_SUBPROTOCOL",
    "FileStamp",
    "LaunchCodes",
    "LocalApiGuard",
    "allowed_hosts",
    "large_body_deadline_s",
    "launch_link_file",
    "launch_origin_file",
    "launch_url",
    "mint_launch_code",
    "new_token",
    "read_launch_origin",
    "read_token",
    "remove_token_file",
    "state_dir",
    "token_file",
    "validate_ui_origin",
    "write_launch_link",
    "write_launch_origin",
    "write_token_file",
]

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]

#: Default request-body limit (10 MiB). Model documents are far smaller (kilobytes).
DEFAULT_MAX_BODY_BYTES = 10 * 1024 * 1024
#: the floor of the body-read deadline of a request holding a large-body slot [s] (issues
#: #91, #101): covers the connection and the client's first bytes, whatever the size
DEFAULT_LARGE_BODY_READ_S = 30.0
#: the minimum mean rate [bytes/s] a slotted request must deliver its body at, after the
#: floor (issue #101). 512 KiB/s is about 4000x slower than a measured loopback upload
#: (64 MiB in about 0.03 s) and still bounds the slot's hold for the largest import body
#: (86.3 MiB of JSON for a 64 MiB file) to about 203 s
DEFAULT_LARGE_BODY_MIN_RATE = 512 * 1024


def large_body_deadline_s(length: int, floor_s: float = DEFAULT_LARGE_BODY_READ_S,
                          min_rate: float = DEFAULT_LARGE_BODY_MIN_RATE) -> float:
    """Seconds a slotted request of ``length`` body bytes has, from getting the slot, to
    deliver them: ``floor_s + length / min_rate``."""
    return floor_s + length / min_rate
#: Paths served without a token (still Host-checked). No project data. The Swagger UI and
#: ReDoc pages (``/docs``, ``/redoc``) are disabled: FastAPI's defaults load unpinned scripts
#: from a CDN onto the API origin.
PUBLIC_PATHS = frozenset({"/api/health", "/openapi.json"})
#: WebSocket subprotocol the server selects; the token rides in a second offered entry.
WS_SUBPROTOCOL = "aeroforge.v1"
TOKEN_SUBPROTOCOL_PREFIX = "aeroforge.token."
#: Swaps a one-time launch code for the token (no token; UI ``Origin`` required).
EXCHANGE_PATH = "/api/auth/exchange"
#: Lifetime of a launch code (seconds). It is also single-use.
LAUNCH_CODE_TTL_S = 300.0
_BODY_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


# =========================================================================================
# token and its file
# =========================================================================================
def new_token() -> str:
    """A fresh API token (256 bits from :mod:`secrets`, URL-safe base64)."""
    return secrets.token_urlsafe(32)


def state_dir() -> Path:
    """Per-user AeroForge state directory (not the project home).

    ``$AEROFORGE_STATE_DIR`` if set; else ``%LOCALAPPDATA%\\AeroForge`` on Windows,
    ``~/Library/Application Support/AeroForge`` on macOS, ``$XDG_STATE_HOME/aeroforge`` or
    ``~/.local/state/aeroforge`` elsewhere (:func:`aeroforge.service.paths.default_state_dir`).
    """
    from aeroforge.service.paths import default_state_dir

    return default_state_dir()


def token_file(port: int, base: Path | None = None) -> Path:
    """``<state dir>/server/api-token-<port>``."""
    return (base if base is not None else state_dir()) / "server" / f"api-token-{int(port)}"


#: Identity of a file this server wrote: ``(st_dev, st_ino, st_mtime_ns)`` after the write.
FileStamp = tuple[int, int, int]


def _stamp(st: os.stat_result) -> FileStamp:
    return (st.st_dev, st.st_ino, st.st_mtime_ns)


def write_token_file(path: Path, token: str, *, private_dir: bool = True) -> FileStamp:
    """Create ``path`` holding ``token``, owner-only (0600) from the moment it exists, and
    return its :data:`FileStamp` (for :func:`remove_token_file`).

    Any previous file is removed first; the new one is created with ``O_EXCL`` (and
    ``O_NOFOLLOW`` where available), so a planted file or symlink is never written through.
    The parent directory, if this call creates it, is made owner-only (0700) on POSIX;
    directories above it that it creates get the process's umask, as ``mkdir -p`` gives
    them. ``private_dir`` (the default) says the parent is AeroForge's own directory
    (``server`` or ``worker`` in the state directory): an existing one is made 0700 too.
    With ``private_dir=False`` (a path the user chose: ``aeroforge-worker init-token
    --token-file``) an existing directory keeps its mode (issue #186), and is refused with
    :class:`PermissionError` when another user could replace the token file in it: one
    that other users can write to without the sticky bit, or one owned by a user other
    than the caller and root (its owner can always rename or delete entries, sticky bit
    or not).

    Windows (#215): the file is created with an owner-only DACL (``CreateFileW``, no reparse
    point followed), and a parent directory this call creates gets an owner-only DACL that
    the files in it inherit (:mod:`aeroforge.portable.winacl`); an existing parent is left
    unchanged. For a user-selected directory, check its owner and permissions before
    replacing the old file (#271). Check the new file's DACL as POSIX checks its mode.
    """
    if os.name == "nt":
        from aeroforge.portable.winacl import (
            check_private_fd,
            check_token_directory,
            create_private_dir,
            create_private_file,
        )

        if not path.parent.exists():
            path.parent.parent.mkdir(parents=True, exist_ok=True)
            with contextlib.suppress(FileExistsError):  # a concurrent creator made it
                create_private_dir(path.parent)
        if not private_dir:
            check_token_directory(path.parent)
        path.unlink(missing_ok=True)
        fd = create_private_file(path)
    else:
        path.parent.parent.mkdir(parents=True, exist_ok=True)
        try:
            path.parent.mkdir(mode=0o700)
            created = True
        except FileExistsError:
            created = False
        if created or private_dir:
            os.chmod(path.parent, 0o700)  # mkdir's mode is masked by umask
        else:
            st = os.stat(path.parent)
            mode = st.st_mode
            if mode & (stat.S_IWGRP | stat.S_IWOTH) and not mode & stat.S_ISVTX:
                raise PermissionError(
                    f"{path.parent} is writable by other users (mode {stat.S_IMODE(mode):04o}, "
                    "no sticky bit): they could replace the token file; choose a directory "
                    "only you can write to")
            if st.st_uid not in (os.geteuid(), 0):
                raise PermissionError(
                    f"{path.parent} belongs to another user (uid {st.st_uid}), who could "
                    "replace the token file; choose a directory you or root own")
        path.unlink(missing_ok=True)
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        flags |= getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
        fd = os.open(path, flags, 0o600)
    try:
        if os.name == "nt":
            check_private_fd(fd, str(path))
        elif os.fstat(fd).st_mode & 0o077:
            raise PermissionError(f"{path} was created group/world-accessible")
        data = (token + "\n").encode("ascii")
        if os.write(fd, data) != len(data):
            raise OSError(f"short write to {path}")
        return _stamp(os.fstat(fd))
    finally:
        os.close(fd)


def _snapshot(path: Path, stamp: FileStamp | None) -> tuple[os.stat_result, bytes] | None:
    """``(stat, content)`` of the regular file at ``path`` (never through a symlink), or None
    if it is missing, not a regular file, or not the file ``stamp`` identifies."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(path, flags | getattr(os, "O_BINARY", 0))
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or (stamp is not None and _stamp(st) != stamp):
            return None
        return st, os.read(fd, 1 << 16)
    except OSError:
        return None
    finally:
        os.close(fd)


def _unlink_if(path: Path, ours: Callable[[bytes], bool], stamp: FileStamp | None = None) -> bool:
    """Compare-then-unlink: remove ``path`` only if it is the file ``stamp`` identifies (when
    given) and its content passes ``ours``, and the directory entry still names that same
    inode just before the unlink. Returns True if removed.

    Residual race: between the final ``lstat`` and ``unlink`` another process could replace
    the entry. The state directory is 0700, so only the user's own processes can, and a
    server writes these files only during its start-up (microseconds), so the window is
    shared only with a same-user server starting on the same port at that instant."""
    snap = _snapshot(path, stamp)
    if snap is None or not ours(snap[1]):
        return False
    st = snap[0]
    try:
        now = os.lstat(path)
        if (now.st_dev, now.st_ino) != (st.st_dev, st.st_ino):
            return False
        os.unlink(path)
    except OSError:
        return False
    return True


_PAGE_CODE = re.compile(rb"#launch=([A-Za-z0-9_-]{75})")


def _code_is_for(code: bytes, token: str) -> bool:
    """True if ``code`` is a launch code MAC'd under ``token`` (expiry not checked)."""
    try:
        raw = base64.urlsafe_b64decode(code + b"=")
    except (ValueError, TypeError):
        return False
    if len(raw) != _LAUNCH_LEN:
        return False
    want = hmac.new(_launch_key(token), _LAUNCH_CONTEXT + raw[:24], hashlib.sha256).digest()
    return hmac.compare_digest(raw[24:], want)


def remove_token_file(path: Path, token: str,
                      written: Mapping[Path, tuple[FileStamp, str]] | None = None) -> None:
    """At shutdown, remove the files this server wrote for its port, and only those.

    A newer server can bind the same port while this one is still shutting down (uvicorn
    closes the listener first) and then replaces these files with its own; they must
    survive this server's cleanup. Each file is removed with a compare-then-unlink
    (:func:`_unlink_if`):

    * the token file (``path``) if it still holds ``token``;
    * each file in ``written`` (path → the stamp and the text this server wrote) if it is
      still that file (same device, inode and mtime) with that content;
    * without a ``written`` entry, the launch-origin and launch-link files only if the token
      file still holds ``token`` (the port is still this server's; a newer server replaces
      the token file before writing the others);
    * the ``aeroforge ui`` redirect page of this port only if the launch code in it is
      MAC'd under ``token`` (a page for a newer server holds a code under its token).

    Best effort: errors are ignored. ``aeroforge-server`` passes ``written``.
    """
    written = dict(written or {})

    def is_token(data: bytes) -> bool:
        return data.strip() == token.encode("ascii")

    def matches(text: str) -> Callable[[bytes], bool]:
        return lambda data: data == (text + "\n").encode("ascii")

    tstamp = written[path][0] if path in written else None
    tsnap = _snapshot(path, tstamp)
    port_is_ours = tsnap is not None and is_token(tsnap[1])
    page = path.with_name(path.name.replace("api-token-", "open-ui-") + ".html")

    def page_is_ours(data: bytes) -> bool:
        m = _PAGE_CODE.search(data)
        return m is not None and _code_is_for(m.group(1), token)

    _unlink_if(page, page_is_ours)
    for extra in (launch_origin_file(path), launch_link_file(path)):
        if extra in written:
            stamp, text = written[extra]
            _unlink_if(extra, matches(text), stamp)
        elif port_is_ours:
            _unlink_if(extra, lambda _data: True)
    _unlink_if(path, is_token, tstamp)


def launch_origin_file(token_path: Path) -> Path:
    """``<state dir>/server/ui-origin-<port>``: the running server's launch origin."""
    return token_path.with_name(token_path.name.replace("api-token-", "ui-origin-"))


_launch_origin_file = launch_origin_file  # previous private name


def write_launch_origin(token_path: Path, origin: str) -> FileStamp:
    """Record the running server's launch origin next to its token file (owner-only), so
    ``aeroforge ui`` opens the right UI (the served one with ``--ui-dir``). Returns the
    file's :data:`FileStamp`."""
    return write_token_file(launch_origin_file(token_path), validate_ui_origin(origin))


def launch_link_file(token_path: Path) -> Path:
    """``<state dir>/server/launch-url-<port>``: the start-up launch link when stdout is not
    a terminal (see :func:`write_launch_link`)."""
    return token_path.with_name(token_path.name.replace("api-token-", "launch-url-"))


def write_launch_link(token_path: Path, url: str) -> Path:
    """Store the start-up launch URL owner-only (0600, in the 0700 state directory, created
    with ``O_EXCL | O_NOFOLLOW`` after removing whatever was there) and return its path.

    Used instead of printing the URL when the server's stdout is not a terminal: a log file
    gets the launcher's umask (often 0644), and a live launch code in it would let any local
    user who can read the log sign in during the code's lifetime."""
    path = launch_link_file(token_path)
    write_token_file(path, url)
    return path


def read_launch_origin(port: int, base: Path | None = None) -> str | None:
    """The launch origin recorded by the server on ``port``, or None if there is none."""
    try:
        return validate_ui_origin(
            launch_origin_file(token_file(port, base)).read_text(encoding="ascii").strip())
    except (OSError, ValueError):
        return None


def read_token(port: int, base: Path | None = None) -> str:
    """Read the running server's token (for human-facing clients such as ``aeroforge ui``).

    Refuses inside an AI-agent process (MCP server, anything started with
    ``AEROFORGE_AGENT_CONTEXT=1``), and refuses a file that other users could read or that
    belongs to another user: on POSIX by its owner and mode, on Windows by its owner and DACL
    (:func:`aeroforge.portable.winacl.check_private_fd`, #215).
    """
    from aeroforge.project.authority import in_agent_context

    if in_agent_context():
        raise PermissionError("the API token is not available to AI-agent processes")
    path = token_file(port, base)
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    try:
        if os.name == "nt":
            from aeroforge.portable.winacl import check_private_fd

            check_private_fd(fd, str(path), must_own=True)
        else:
            st = os.fstat(fd)
            if st.st_uid != os.getuid() or st.st_mode & 0o077:
                raise PermissionError(f"{path} must be owned by you with mode 0600")
        with os.fdopen(fd, "r", encoding="ascii") as fh:
            fd = -1
            return fh.read().strip()
    finally:
        if fd >= 0:
            os.close(fd)


def launch_url(ui_origin: str, code: str) -> str:
    """One-time UI launch URL carrying a :class:`LaunchCodes` code (never the token) in the
    fragment, which browsers never send to a server or put in ``Referer``. The UI strips it
    from the address bar at once and exchanges it at :data:`EXCHANGE_PATH` (docs/api.md)."""
    return f"{ui_origin.rstrip('/')}/#launch={code}"


_LAUNCH_CONTEXT = b"aeroforge-launch-code-v1"
_LAUNCH_LEN = 8 + 16 + 32  # expiry (s, big-endian) + nonce + HMAC-SHA256


def _launch_key(token: str) -> bytes:
    """Key for launch-code MACs, derived from the token (the code never reveals the token)."""
    return hmac.new(token.encode("ascii"), _LAUNCH_CONTEXT, hashlib.sha256).digest()


def mint_launch_code(token: str, ttl_s: float = LAUNCH_CODE_TTL_S,
                     now: float | None = None) -> str:
    """A launch code for the server holding ``token``, valid for ``ttl_s`` seconds.

    ``base64url(expiry ‖ nonce ‖ HMAC-SHA256(K, context ‖ expiry ‖ nonce))`` with
    ``K = HMAC-SHA256(token, context)``: 56 bytes, 75 characters, 128-bit random nonce. Whoever
    can read the token file can mint one offline (``aeroforge ui`` does, without any network
    client); nobody else can, and a code does not reveal the token. The server accepts each
    nonce once (:class:`LaunchCodes`).
    """
    expiry = int((time.time() if now is None else now) + ttl_s)
    head = expiry.to_bytes(8, "big") + secrets.token_bytes(16)
    mac = hmac.new(_launch_key(token), _LAUNCH_CONTEXT + head, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(head + mac).rstrip(b"=").decode("ascii")


class LaunchCodes:
    """Verifies launch codes (:func:`mint_launch_code`) for one server and token.

    A code is accepted only while it is live, ``now < expiry <= now + ttl_s + SKEW`` on the
    wall clock (so a code minted for a longer life is refused), and at most once. A copy left
    in a terminal, a log, the browser history or the ``aeroforge ui`` redirect page is
    worthless once used or expired.

    *At most once* must hold even when the wall clock is stepped (by hand or by NTP), since
    liveness is judged on the wall clock (the code carries a wall-clock expiry, because
    ``aeroforge ui`` mints it in another process). The replay state is therefore:

    * ``_used``: nonce → (expiry, monotonic time of use) for every used code not yet retired;
    * ``_floor``: a wall-clock expiry; every code with ``expiry <= _floor`` is refused.

    Invariant: every used code is either in ``_used`` or has ``expiry <= _floor``, so a used
    code is refused whatever the clocks do. A used code is retired (moved under the floor)
    only once it is dead on **both** clocks: its expiry has passed on the wall clock and
    ``ttl_s + SKEW`` seconds have passed on :func:`time.monotonic` since its use. A forward
    jump of the wall clock alone therefore retires nothing, and a backward step after a
    retirement cannot revive the code, because the floor stays. The cost: if the wall clock
    is stepped back by ``D > ttl_s`` after a retirement, codes minted in the next
    ``D - ttl_s`` seconds are refused (run ``aeroforge ui`` again later, or restart the
    server). Only authentic codes (MAC checked first) are ever stored, and a
    stored code is retired at the latest ``ttl_s + SKEW`` seconds after use, so the set
    stays bounded by the rate at which the token holder mints codes.
    """

    #: Allowed clock skew between the minting and the verifying process, in seconds.
    SKEW_S = 5

    def __init__(self, token: str, ttl_s: float = LAUNCH_CODE_TTL_S,
                 clock: Callable[[], float] = time.time,
                 monotonic: Callable[[], float] = time.monotonic) -> None:
        if not token or ttl_s <= 0:
            raise ValueError("a token and ttl_s > 0 are required")
        self._token = token
        self._key = _launch_key(token)
        self.ttl_s = float(ttl_s)
        self._clock = clock
        self._monotonic = monotonic
        self._used: dict[bytes, tuple[int, float]] = {}
        self._floor = 0
        self._lock = threading.Lock()

    def mint(self) -> str:
        return mint_launch_code(self._token, self.ttl_s, now=self._clock())

    def redeem(self, code: object) -> bool:
        """True exactly once for a live, authentic code; False for anything else."""
        if not isinstance(code, str) or len(code) != 75:
            return False
        try:
            raw = base64.urlsafe_b64decode(code + "=")
        except (ValueError, TypeError):
            return False
        if len(raw) != _LAUNCH_LEN:
            return False
        head, mac = raw[:24], raw[24:]
        want = hmac.new(self._key, _LAUNCH_CONTEXT + head, hashlib.sha256).digest()
        if not hmac.compare_digest(mac, want):
            return False
        expiry = int.from_bytes(head[:8], "big")
        now = self._clock()
        if not now < expiry <= now + self.ttl_s + self.SKEW_S:
            return False
        nonce = head[8:]
        with self._lock:
            mono = self._monotonic()
            self._retire(now, mono)
            if expiry <= self._floor or nonce in self._used:
                return False
            self._used[nonce] = (expiry, mono)
        return True

    def _retire(self, now: float, mono: float) -> None:
        """Move codes that are dead on both clocks under the floor (caller holds the lock)."""
        life = self.ttl_s + self.SKEW_S
        dead = [n for n, (e, used_at) in self._used.items() if e <= now and mono - used_at >= life]
        for n in dead:
            self._floor = max(self._floor, self._used.pop(n)[0])


_LOOPBACK_NAMES = {"localhost", "127.0.0.1", "[::1]"}


def validate_ui_origin(origin: str) -> str:
    """Return ``origin`` if it is an exact loopback web origin, else raise ``ValueError``.

    Accepted: ``http://`` or ``https://``, host ``127.0.0.1`` (any ``127.0.0.0/8`` literal),
    ``localhost`` or ``[::1]``, an explicit port written as browsers serialise it (decimal,
    no leading zero), nothing else (no path, query, fragment, userinfo, wildcard or trailing
    slash). UI origin hosts join the ``Host`` allow-list, so a
    non-loopback name would reopen DNS rebinding; wildcards would admit look-alikes.
    """
    if not isinstance(origin, str) or "*" in origin or origin != origin.strip():
        raise ValueError(f"UI origin must be an exact origin without wildcards: {origin!r}")
    u = urlsplit(origin)
    if u.scheme not in ("http", "https") or u.path or u.query or u.fragment or "@" in u.netloc:
        raise ValueError(f"UI origin must be scheme://host:port and nothing else: {origin!r}")
    try:
        port = u.port
    except ValueError:
        port = None
    if port is None or not 1 <= port <= 65535:
        raise ValueError(f"UI origin needs an explicit port: {origin!r}")
    host = (u.hostname or "").lower()
    loopback = host == "localhost" or host == "::1"
    if not loopback:
        try:
            loopback = ipaddress.IPv4Address(host).is_loopback
        except ValueError:
            loopback = False
    netloc_host = u.netloc.rsplit(":", 1)[0].lower()
    if not loopback or (netloc_host not in _LOOPBACK_NAMES and not netloc_host[:1].isdigit()):
        raise ValueError(f"UI origin must be on loopback (127.0.0.1, localhost, [::1]): {origin!r}")
    if u.netloc.rsplit(":", 1)[1] != str(port):  # no leading zeros, signs or spaces
        raise ValueError(f"UI origin port must be written plainly (e.g. :5173): {origin!r}")
    if origin != f"{u.scheme}://{u.netloc}" or u.netloc != u.netloc.lower():
        raise ValueError(f"UI origin must be written exactly (lower case): {origin!r}")
    return origin


# =========================================================================================
# guard middleware
# =========================================================================================
def allowed_hosts(port: int, origins: Iterable[str]) -> frozenset[str]:
    """Exact ``Host`` header values served: loopback names on ``port`` plus UI origin hosts."""
    hosts = {f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}"}
    for o in origins:
        netloc = urlsplit(o).netloc.lower()
        if netloc:
            hosts.add(netloc)
    return frozenset(hosts)


def _header(scope: Scope, name: bytes) -> list[str]:
    return [v.decode("latin-1") for k, v in scope.get("headers", []) if k.lower() == name]


class _BodyReadTimeout(Exception):
    """A slotted request did not deliver its body before its deadline."""


class _BodyDeadline:
    """The body-read deadline of a slotted request (loop time; issue #101): the floor plus
    the declared length at the minimum rate, or, without a declared length, plus what has
    been received so far at that rate."""

    def __init__(self, start: float, floor_s: float, min_rate: float,
                 declared: int | None) -> None:
        self.start, self.floor_s, self.min_rate, self.declared = start, floor_s, min_rate, declared
        self.allowed_s = floor_s  # the allowance last checked [s], for the 408 message

    def at(self, received: int) -> float:
        n = self.declared if self.declared is not None else received
        self.allowed_s = large_body_deadline_s(n, self.floor_s, self.min_rate)
        return self.start + self.allowed_s


async def _receive_by(receive: Receive, deadline: _BodyDeadline | None,
                      received: int = 0) -> Message:
    """``receive()``, or :class:`_BodyReadTimeout` once the loop time passes the deadline
    for a request that has delivered ``received`` body bytes so far."""
    if deadline is None:
        return await receive()
    left = deadline.at(received) - asyncio.get_running_loop().time()
    if left <= 0:
        raise _BodyReadTimeout
    try:
        return await asyncio.wait_for(receive(), left)
    except TimeoutError:
        raise _BodyReadTimeout from None


def _error_body(code: str, message: str) -> bytes:
    return json.dumps({"error": {"code": code, "message": message, "details": None}}).encode()


class LocalApiGuard:
    """Pure ASGI middleware enforcing the checks in the module docstring (in this order:
    Host, declared body size, Origin, token, streamed body size, content type)."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        token: str,
        hosts: Iterable[str],
        origins: Iterable[str],
        max_body_bytes: int = DEFAULT_MAX_BODY_BYTES,
        public_paths: Iterable[str] = PUBLIC_PATHS,
        serve_ui: bool = False,
        body_limits: Iterable[tuple[str, int | Callable[[], int]]] = (),
        large_body_concurrency: int = 1,
        large_body_wait_s: float = 10.0,
        large_body_read_s: float = DEFAULT_LARGE_BODY_READ_S,
        large_body_min_rate: float = DEFAULT_LARGE_BODY_MIN_RATE,
    ) -> None:
        if not token:
            raise ValueError("an API token is required")
        if large_body_concurrency < 1 or large_body_wait_s < 0:
            raise ValueError("large_body_concurrency >= 1 and large_body_wait_s >= 0")
        if not (math.isfinite(large_body_read_s) and large_body_read_s > 0):
            raise ValueError("large_body_read_s must be finite and > 0")
        if not (math.isfinite(large_body_min_rate) and large_body_min_rate > 0):
            raise ValueError("large_body_min_rate must be finite and > 0")
        self.app = app
        self._token = token.encode("ascii")
        self.hosts = frozenset(h.lower() for h in hosts)
        self.origins = frozenset(origins)
        self.max_body_bytes = int(max_body_bytes)
        #: ``(full-match path regex, limit)`` for POST routes with larger bodies
        #: (route pattern, limit): an int, or a callable read per request (the import route
        #: follows the user's upload-size setting without a restart)
        self.body_limits = [(re.compile(p), n if callable(n) else int(n))
                            for p, n in body_limits]
        #: requests with large bodies served at once, and how long one waits for a slot
        self.large_body_concurrency = int(large_body_concurrency)
        self.large_body_wait_s = float(large_body_wait_s)
        #: a slotted request has, from getting the slot, this floor [s] plus its body at the
        #: minimum rate [bytes/s] to deliver its whole body (:func:`large_body_deadline_s`)
        self.large_body_read_s = float(large_body_read_s)
        self.large_body_min_rate = float(large_body_min_rate)
        self._large: tuple[asyncio.AbstractEventLoop, asyncio.Semaphore] | None = None
        self.public = frozenset(public_paths)
        #: the built web UI is served from this app: GET/HEAD outside ``/api`` is public
        #: (static files only; they hold no secrets). Still Host-checked.
        self.serve_ui = bool(serve_ui)

    def _is_public(self, path: str, method: str) -> bool:
        if method not in ("GET", "HEAD"):
            return False
        if path in self.public:
            return True
        # Only origin-form paths ("/…") are static files: an absolute-form request target
        # ("GET http://host/api/x") reaches no route, but it needs the token like any API path.
        return (self.serve_ui and path.startswith("/") and path != "/api"
                and not path.startswith("/api/"))

    # --- checks --------------------------------------------------------------------------
    def _host_error(self, scope: Scope) -> tuple[int, str, str] | None:
        host = _header(scope, b"host")
        if len(host) != 1:
            return 400, "bad_host", "exactly one Host header is required"
        if host[0].strip().lower() not in self.hosts:
            return 421, "bad_host", "this server answers only for its loopback address"
        return None

    def _origin_error(self, scope: Scope) -> tuple[int, str, str] | None:
        origin = _header(scope, b"origin")
        if len(origin) > 1 or (origin and origin[0] not in self.origins):
            return 403, "forbidden_origin", "requests from this origin are not allowed"
        return None

    def _token_ok(self, presented: str | None) -> bool:
        if not presented:
            return False
        try:
            raw = presented.encode("ascii")
        except UnicodeEncodeError:
            return False
        return hmac.compare_digest(raw, self._token)

    def _bearer(self, scope: Scope) -> str | None:
        auth = _header(scope, b"authorization")
        if len(auth) != 1:
            return None
        scheme, _, value = auth[0].partition(" ")
        return value.strip() if scheme.lower() == "bearer" else None

    def _ws_token(self, scope: Scope) -> str | None:
        for proto in scope.get("subprotocols") or []:
            if proto.startswith(TOKEN_SUBPROTOCOL_PREFIX):
                return proto[len(TOKEN_SUBPROTOCOL_PREFIX):]
        return self._bearer(scope)

    # --- ASGI ----------------------------------------------------------------------------
    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            await self._http(scope, receive, send)
        elif scope["type"] == "websocket":
            await self._websocket(scope, receive, send)
        else:
            await self.app(scope, receive, send)

    def _body_limit(self, path: str, method: str) -> tuple[int, bool]:
        """The body limit of a request, and whether the route raised it."""
        if method == "POST":
            for pattern, limit in self.body_limits:
                if pattern.fullmatch(path):
                    return (int(limit()) if callable(limit) else limit), True
        return self.max_body_bytes, False

    def _large_slots(self) -> asyncio.Semaphore:
        """The large-body semaphore of the running event loop (one per loop: a test client
        may run the app on several loops)."""
        loop = asyncio.get_running_loop()
        if self._large is None or self._large[0] is not loop:
            self._large = (loop, asyncio.Semaphore(self.large_body_concurrency))
        return self._large[1]

    async def _http(self, scope: Scope, receive: Receive, send: Send) -> None:
        err = self._host_error(scope)
        if err:
            return await self._reject(send, *err)
        method = scope["method"].upper()
        limit, raised = self._body_limit(scope["path"], method)
        declared: int | None = None
        if method in _BODY_METHODS:
            length = _header(scope, b"content-length")
            if length and _header(scope, b"transfer-encoding"):
                # RFC 9112 §6.1: Transfer-Encoding overrides Content-Length, so the declared
                # length would not bound the body and a large upload would skip the slot below
                # (PR #73 re-review). No browser sends both; refuse it.
                return await self._reject(send, 400, "bad_request",
                                          "both Content-Length and Transfer-Encoding are set")
            if length:
                try:
                    declared = int(length[0])
                except ValueError:
                    return await self._reject(send, 400, "bad_request", "invalid Content-Length")
                if declared < 0:
                    return await self._reject(send, 400, "bad_request", "invalid Content-Length")
                if declared > limit:
                    return await self._reject(send, *self._too_large(limit))
        # Origin and token before reading any body: an unauthenticated client never makes the
        # server buffer its upload.
        public = self._is_public(scope["path"], method)
        if scope["path"] == EXCHANGE_PATH and method == "POST" and _header(scope, b"origin"):
            # Launch-code exchange from a page: no token (that is what it hands out), but the
            # Origin must be one of the UI origins. Without an Origin the usual rule applies
            # (a token is required), so other local processes get 401 like everywhere else.
            err = self._origin_error(scope)
            if err:
                return await self._reject(send, *err)
        elif not public and method != "OPTIONS":
            err = self._origin_error(scope)
            if err:
                return await self._reject(send, *err)
            if not self._token_ok(self._bearer(scope)):
                return await self._reject(
                    send, 401, "unauthorized",
                    "missing or invalid API token (Authorization: Bearer <token>)",
                    {"www-authenticate": 'Bearer realm="aeroforge"'},
                )
        if method not in _BODY_METHODS:
            return await self.app(scope, receive, send)
        large = raised and (declared is None or declared > self.max_body_bytes)
        if not large:
            return await self._with_body(scope, receive, send, limit, declared)
        # before any of the body is read: at most large_body_concurrency large bodies are
        # buffered and served at once
        slots = self._large_slots()
        try:
            await asyncio.wait_for(slots.acquire(), self.large_body_wait_s)
        except TimeoutError:
            retry = max(1, round(self.large_body_wait_s))
            return await self._reject(
                send, 503, "unavailable",
                "another large upload is being processed; retry later",
                {"retry-after": str(retry)})
        try:
            deadline = _BodyDeadline(asyncio.get_running_loop().time(),
                                     self.large_body_read_s, self.large_body_min_rate, declared)
            await self._with_body(scope, receive, send, limit, declared, deadline)
        finally:
            slots.release()

    async def _with_body(
        self, scope: Scope, receive: Receive, send: Send, limit: int, declared: int | None,
        deadline: _BodyDeadline | None = None,
    ) -> None:
        try:
            await self._read_body(scope, receive, send, limit, declared, deadline)
        except _BodyReadTimeout:
            # the client is still connected but has not sent its body in time: answer and
            # close, which releases the slot (the caller's ``finally``) (issues #91, #101)
            assert deadline is not None
            await self._reject(
                send, 408, "request_timeout",
                f"the request body was not received within {deadline.allowed_s:.1f} s "
                f"(a large upload has {self.large_body_read_s:g} s plus its length at "
                f"{self.large_body_min_rate:.0f} bytes/s)",
                {"connection": "close"})

    async def _read_body(
        self, scope: Scope, receive: Receive, send: Send, limit: int, declared: int | None,
        deadline: _BodyDeadline | None,
    ) -> None:
        """Read the whole body (at most ``limit`` bytes), check its media type and hand it to
        the app; the guard keeps no reference to it while the app runs.

        A body larger than ``max_body_bytes`` with a declared length is written into a
        ``BytesIO`` preallocated to that length, whose ``getvalue()`` then returns its own
        buffer as ``bytes`` without copying: one copy of the body in memory, not a list of
        chunks plus their join (2x), and ``bytes`` rather than a ``bytearray`` (which
        pydantic's JSON parser copies once more)."""
        body: bytes
        if declared is not None and declared > self.max_body_bytes:
            bio = io.BytesIO()
            bio.seek(declared - 1)
            bio.write(b"\0")  # allocates the whole buffer once
            bio.seek(0)
            size = 0
            while True:
                msg = await _receive_by(receive, deadline, size)
                if msg["type"] == "http.disconnect":
                    return
                chunk = msg.get("body", b"")
                if size + len(chunk) > declared:
                    return await self._reject(
                        send, 400, "bad_request", "request body longer than Content-Length")
                bio.write(chunk)
                size += len(chunk)
                if not msg.get("more_body", False):
                    break
            if size != declared:
                return await self._reject(
                    send, 400, "bad_request", "request body shorter than Content-Length")
            body = bio.getvalue()
            del bio
        else:
            chunks: list[bytes] = []
            size = 0
            while True:
                msg = await _receive_by(receive, deadline, size)
                if msg["type"] == "http.disconnect":
                    return
                chunk = msg.get("body", b"")
                size += len(chunk)
                if size > limit:
                    return await self._reject(send, *self._too_large(limit))
                if declared is not None and size > declared:
                    return await self._reject(
                        send, 400, "bad_request", "request body longer than Content-Length")
                chunks.append(chunk)
                if not msg.get("more_body", False):
                    break
            body = chunks[0] if len(chunks) == 1 else b"".join(chunks)
            del chunks
        if body:
            ctype = _header(scope, b"content-type")
            media = ctype[0].split(";", 1)[0].strip().lower() if len(ctype) == 1 else ""
            if media != "application/json":
                return await self._reject(
                    send, 415, "unsupported_media_type", "request bodies must be application/json"
                )
        pending = [body]
        del body

        async def replay() -> Message:
            if pending:  # handed over once; the guard keeps no reference
                return {"type": "http.request", "body": pending.pop(), "more_body": False}
            return await receive()

        await self.app(scope, replay, send)

    def _too_large(self, limit: int) -> tuple[int, str, str]:
        return 413, "payload_too_large", f"request body exceeds {limit} bytes"

    async def _websocket(self, scope: Scope, receive: Receive, send: Send) -> None:
        err = self._host_error(scope) or self._origin_error(scope)
        if err is None and not self._token_ok(self._ws_token(scope)):
            err = (401, "unauthorized", "missing or invalid API token")
        if err is None:
            return await self.app(scope, receive, send)
        # Refuse the handshake. Use an HTTP denial response if the server supports it
        # (ASGI "websocket.http.response"); otherwise close (the client sees HTTP 403).
        await receive()  # websocket.connect
        if err[0] != 403 and "websocket.http.response" in (scope.get("extensions") or {}):
            body = _error_body(err[1], err[2])
            await send({"type": "websocket.http.response.start", "status": err[0],
                        "headers": [(b"content-type", b"application/json"),
                                    (b"content-length", str(len(body)).encode())]})
            await send({"type": "websocket.http.response.body", "body": body})
            return
        await send({"type": "websocket.close", "code": 1008})

    @staticmethod
    async def _reject(
        send: Send, status: int, code: str, message: str, extra: dict[str, str] | None = None
    ) -> None:
        body = _error_body(code, message)
        headers = [(b"content-type", b"application/json"),
                   (b"content-length", str(len(body)).encode())]
        headers += [(k.encode(), v.encode()) for k, v in (extra or {}).items()]
        await send({"type": "http.response.start", "status": status, "headers": headers})
        await send({"type": "http.response.body", "body": body})
