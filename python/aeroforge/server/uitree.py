"""Ownership and permission checks for the web UI directory the server serves (RW3, RW8).

The served UI receives the launch code, so whoever can change the files it is made of can
take the API token. On POSIX this module refuses a UI that another OS user could have
written or could swap. The rules:

* **Strict entries** must be owned by the user running the server and must not be group- or
  world-writable: the served directory itself, every directory and file below it that is
  served (and, for the checkout's default ``web/dist``, the whole tree at start-up), and every
  ancestor of the served directory up to and including the checkout root (``web/`` and the
  root, for the default ``web/dist``). For an **explicit** ``--ui-dir`` the served tree (the
  directory and everything below it) may instead be owned by **root**: installed app bundles
  (``/Applications``, ``/usr/lib`` after a package install) usually are, and root can change
  anything anyway, so this adds no attacker. The checkout's default ``web/dist`` stays
  user-owned only.
* **No symlinks** inside the served tree: the default ``web/dist`` is walked at start-up, and
  for every request each path component below the served directory, as requested, is
  ``lstat``-ed; a request that passes through a symlink gets 404.
* **Ancestors above the checkout root** (all ancestors, for an explicit ``--ui-dir``) up to
  ``/`` must be owned by the user or by root, and must not be group- or world-writable unless
  the sticky bit is set (as on ``/tmp``): in a sticky directory other users cannot rename or
  remove entries they do not own. A writable ancestor would let another user rename the
  served directory away and plant another one in its place.

**Pinning** closes the swap window after the start-up check. :func:`pin_ui_dir` resolves the
directory once (``realpath``), records its device and inode, and the server serves that
resolved path, not the configured one (so re-pointing a ``dist`` symlink changes nothing).
:meth:`PinnedUiDir.check` runs for every file the server is about to serve: the resolved
directory must still be the same inode, every ancestor must still pass, and every path
component from the directory down to the file must be a strict entry that is not a symlink.
A replaced directory gets **503** (restart the server after replacing ``web/dist``; an
in-place rebuild, which Vite does by emptying the directory, keeps the inode and is served);
a file, or a directory above it, that another user could write gets **403**.

Residual risk (documented in SECURITY.md): the per-request check and the file's ``open`` by
path are separate system calls. Between them only an entry in the checked chain could be
changed, and the check has just shown that no other user can write any of them; so the race
is open only to the user's own processes and root, which are outside the threat model. On
Windows the mode and owner bits do not exist (ACLs apply, not inspected here); only the
inode pin is enforced there.
"""

from __future__ import annotations

import os
import stat
from dataclasses import dataclass
from pathlib import Path

__all__ = ["PinnedUiDir", "UiDirReplacedError", "UnsafeUiDirError", "pin_ui_dir"]

POSIX = os.name != "nt"


class UnsafeUiDirError(ValueError):
    """The UI directory, an entry in it or an ancestor could be written by another user."""


class UiDirReplacedError(UnsafeUiDirError):
    """The pinned UI directory is no longer at its path (it was renamed or replaced)."""


def _owner(path: Path, st: os.stat_result) -> int:
    """The owner uid of ``path`` (a seam for tests, which cannot create root-owned files)."""
    return st.st_uid


def _problem(path: Path, st: os.stat_result, *, strict: bool,
             root_ok: bool = False) -> str | None:
    """Why ``st`` fails the rule (see the module docstring), or None. ``root_ok`` lets a
    strict entry be owned by root (an explicit ``--ui-dir``'s tree)."""
    if not POSIX:
        return None
    uid, owner = os.getuid(), _owner(path, st)
    root_allowed = root_ok or not strict
    if owner != uid and not (owner == 0 and root_allowed):
        return "is owned by a user other than you or root" if root_allowed else \
            "is owned by another user"
    if st.st_mode & 0o022:
        sticky_dir = stat.S_ISDIR(st.st_mode) and st.st_mode & stat.S_ISVTX
        if strict or not sticky_dir:
            return "is group- or world-writable"
    return None


def _check(path: Path, *, strict: bool, follow: bool = False,
           root_ok: bool = False) -> os.stat_result:
    st = os.stat(path) if follow else os.lstat(path)
    if not follow and stat.S_ISLNK(st.st_mode):
        raise UnsafeUiDirError(f"{path} is a symlink")
    why = _problem(path, st, strict=strict, root_ok=root_ok)
    if why:
        raise UnsafeUiDirError(f"{path} {why}")
    return st


@dataclass(frozen=True)
class PinnedUiDir:
    """A UI directory checked at start-up and pinned to its inode (see the module docstring)."""

    #: the resolved directory (``realpath``); the server serves this path
    path: Path
    dev: int
    ino: int
    #: the resolved directory's ancestors, nearest first, with True for a strict entry
    ancestors: tuple[tuple[Path, bool], ...]
    #: the served tree may be owned by root (an explicit ``--ui-dir``), not only by the user
    root_owner_ok: bool = False

    def passes_symlink(self, rel: str) -> bool:
        """True if the request path ``rel`` (relative to :attr:`path`, as requested) passes
        through a symlink inside the served tree. Components that do not exist, or that
        cannot be read, are left to Starlette (404 or 401)."""
        cur = self.path
        for part in Path(os.path.normpath(rel)).parts:
            if part in (os.sep, os.curdir, os.pardir) or (os.altsep and part == os.altsep):
                return False  # absolute or escaping: Starlette refuses it
            cur = cur / part
            try:
                if stat.S_ISLNK(os.lstat(cur).st_mode):
                    return True
            except (OSError, ValueError):
                return False
        return False

    def check(self, full_path: str | os.PathLike[str]) -> None:
        """Raise :class:`UnsafeUiDirError` unless ``full_path`` (a resolved path below
        :attr:`path`, as Starlette's ``lookup_path`` returns it) may be served now."""
        st = os.stat(self.path)
        if (st.st_dev, st.st_ino) != (self.dev, self.ino):
            raise UiDirReplacedError(f"{self.path} was replaced after the server started")
        if not POSIX:
            return
        for anc, strict in self.ancestors:
            _check(anc, strict=strict)
        target = Path(full_path)
        try:
            rel = target.relative_to(self.path)
        except ValueError:
            raise UnsafeUiDirError(f"{target} is outside {self.path}") from None
        cur = self.path
        _check(cur, strict=True, root_ok=self.root_owner_ok)
        for part in rel.parts:
            cur = cur / part
            _check(cur, strict=True, root_ok=self.root_owner_ok)


def pin_ui_dir(directory: Path | str, *, root: Path | None = None,
               full_tree: bool = False) -> PinnedUiDir:
    """Check ``directory`` and pin it (see the module docstring).

    ``root`` is the checkout root when ``directory`` is the checkout's default ``web/dist``:
    the path from ``root`` down to ``directory`` (as configured, following a symlinked
    ``dist`` to its target) and the resolved directory's ancestors inside ``root`` are then
    strict entries, and the whole tree must be owned by the user. Without ``root`` (an explicit
    ``--ui-dir``) the served tree may be owned by the user or by root. ``full_tree`` walks every
    entry below the directory at once (no symlinks, only directories and regular files, all
    strict), so a bad tree is refused at start-up rather than file by file. Raises
    :class:`UnsafeUiDirError` with the reason.
    """
    given = Path(directory)
    try:
        real = given.resolve(strict=True)
        st = os.stat(real)
    except OSError as e:
        raise UnsafeUiDirError(f"{given} cannot be read: {e.strerror or e}") from None
    if not stat.S_ISDIR(st.st_mode):
        raise UnsafeUiDirError(f"{given} is not a directory")
    root_real = root.resolve() if root is not None else None
    ancestors = tuple(
        (a, root_real is not None and (a == root_real or root_real in a.parents))
        for a in real.parents
    )
    root_ok = root is None
    pinned = PinnedUiDir(path=real, dev=st.st_dev, ino=st.st_ino, ancestors=ancestors,
                         root_owner_ok=root_ok)
    if not POSIX:
        return pinned
    try:
        _check(real, strict=True, root_ok=root_ok)
        for anc, strict in ancestors:
            _check(anc, strict=strict)
        if root is not None:
            # the configured path (e.g. a symlinked web/ or dist is judged by its target)
            lexical = [root]
            for part in given.relative_to(root).parts[:-1]:
                lexical.append(lexical[-1] / part)
            for d in lexical:
                _check(d, strict=True, follow=True)
        if full_tree:
            def fail(e: OSError) -> None:
                raise UnsafeUiDirError(f"{e.filename} cannot be read: {e.strerror}")

            for dirpath, dirnames, filenames in os.walk(real, onerror=fail):
                for name in (*dirnames, *filenames):
                    p = Path(dirpath) / name
                    est = _check(p, strict=True, root_ok=root_ok)
                    if not (stat.S_ISDIR(est.st_mode) or stat.S_ISREG(est.st_mode)):
                        raise UnsafeUiDirError(f"{p} is not a regular file or directory")
    except OSError as e:
        raise UnsafeUiDirError(f"{e.filename or given} cannot be checked: {e.strerror}") from None
    return pinned
