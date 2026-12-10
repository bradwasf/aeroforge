"""Ownership and permission checks for the web UI directory the server serves (RW3, RW8).

The served UI receives the launch code, so whoever can change the files it is made of can
take the API token. On POSIX this module refuses a UI that someone could change who could not
already change the server itself. The rules are stated in terms of **writers**: the principals
able to modify an entry (:func:`writers`). Those are its owner's uid, its group's gid when it
is group-writable, and "everyone" when it is world-writable. For a directory in the *ancestor*
role, a sticky bit (as on ``/tmp``) removes the group and "everyone": non-owners cannot rename
or remove entries they do not own there, so they cannot swap the served directory.

* **The checkout's default ``web/dist``** (unchanged since RW8). The whole tree (walked at
  start-up, no symlinks), ``web/`` and the checkout root may be written only by the user
  running the server: owned by the user, not group- or world-writable. Ancestors above the
  checkout root may be written only by the user or root (sticky directories allowed).
* **An explicit ``--ui-dir``** (an installed app bundle, a package) must be **no more
  writable than the server's own code** (MH-1, MH-2). :func:`code_writers` collects the writers
  of the directory holding the imported ``aeroforge`` package, of the directory containing it,
  and of every ancestor up to ``/``. The served tree (the directory and every file and
  directory served from it) and every ancestor of it pass if each of their writers is in that
  set, or is the user running the server, or is root. Anyone who can already rewrite the
  server's code gains nothing by rewriting its UI. This admits ``/Applications`` on macOS
  (``root:admin`` 0775) when the code is installed there, a bundle drag-installed by another
  user (the installer's uid owns code and UI alike), and root-owned Linux packages. A group-
  or world-writable entry that lets in someone who cannot modify the code is refused. Tree
  entries get no sticky exemption: a sticky directory inside the UI would still let others
  add files.
* **No symlinks** inside the served tree: the default ``web/dist`` is walked at start-up, and
  for every request each path component below the served directory, as requested, is
  ``lstat``-ed; a request that passes through a symlink gets 404.

**Pinning** closes the swap window after the start-up check. :func:`pin_ui_dir` resolves the
directory once (``realpath``), records its device and inode, and the server serves that
resolved path, not the configured one (so re-pointing a ``dist`` symlink changes nothing).
:meth:`PinnedUiDir.check` runs for every file the server is about to serve: the resolved
directory must still be the same inode, every ancestor must still pass, and every path
component from the directory down to the file must pass the tree rule and not be a symlink,
with the same writer sets as at start-up. A replaced directory gets **503** (restart the
server after replacing ``web/dist``; an in-place rebuild, which Vite does by emptying the
directory, keeps the inode and is served); a file, or a directory above it, that fails gets
**403**.

Residual risk (documented in SECURITY.md): the per-request check and the file's ``open`` by
path are separate system calls. Between them only an entry in the checked chain could be
changed, and the check has just shown that only allowed writers can change any of them. Those
are the user, root and, for an explicit ``--ui-dir``, whoever can already modify the server's
code, all outside the threat model. Group membership is not resolved: a gid counts as one
principal, whoever its members are. On Windows the mode and owner bits do not exist (ACLs
apply, not inspected here); only the inode pin is enforced there.
"""

from __future__ import annotations

import os
import stat
from dataclasses import dataclass
from pathlib import Path

__all__ = [
    "EVERYONE",
    "PinnedUiDir",
    "UiDirReplacedError",
    "UnsafeUiDirError",
    "code_writers",
    "dry_run_ui_dir",
    "pin_ui_dir",
    "writers",
]

POSIX = os.name != "nt"

#: A principal: ``("uid", n)``, ``("gid", n)`` or :data:`EVERYONE`.
Principal = tuple[str, ...] | tuple[str, int]
EVERYONE: Principal = ("everyone",)


class UnsafeUiDirError(ValueError):
    """The UI directory, an entry in it or an ancestor could be written by someone who is not
    allowed to (see the module docstring)."""


class UiDirReplacedError(UnsafeUiDirError):
    """The pinned UI directory is no longer at its path (it was renamed or replaced)."""


def _meta(path: Path, st: os.stat_result) -> tuple[int, int, int]:
    """``(owner uid, group gid, mode)`` of ``path``: a seam for tests, which cannot create
    files owned by root or another user without sudo."""
    return st.st_uid, st.st_gid, st.st_mode


def _me() -> Principal:
    return ("uid", os.getuid())


ROOT: Principal = ("uid", 0)


def writers(path: Path, st: os.stat_result, *, sticky_protects: bool) -> frozenset[Principal]:
    """The principals able to modify ``path`` (see the module docstring). ``sticky_protects``:
    the entry is an ancestor, where a sticky bit keeps non-owners from replacing entries."""
    uid, gid, mode = _meta(path, st)
    out: set[Principal] = {("uid", uid)}
    sticky = sticky_protects and stat.S_ISDIR(mode) and bool(mode & stat.S_ISVTX)
    if mode & 0o020 and not sticky:
        out.add(("gid", gid))
    if mode & 0o002 and not sticky:
        out.add(EVERYONE)
    return frozenset(out)


def _code_dir() -> Path:
    import aeroforge

    return Path(aeroforge.__file__).resolve().parent


def code_writers(code_dir: Path | None = None) -> frozenset[Principal]:
    """The principals able to modify the running server's code: the writers of the
    ``aeroforge`` package directory (``code_dir`` in tests), of the directory containing it and
    of every ancestor. Components that do not exist are skipped (for :func:`dry_run_ui_dir`)."""
    pkg = (_code_dir() if code_dir is None else Path(code_dir)).absolute()
    out: set[Principal] = set()
    for d in (pkg, *pkg.parents):
        try:
            st = os.lstat(d)
        except OSError:
            continue
        out |= writers(d, st, sticky_protects=True)
    return frozenset(out)


def _describe(bad: frozenset[Principal], allowed: frozenset[Principal]) -> str:
    me = _me()
    if allowed == frozenset({me}):
        who = "you"
    elif allowed == frozenset({me, ROOT}):
        who = "you or root"
    else:
        who = "you, root or whoever can modify the server's code"
    if any(p[0] == "uid" for p in bad):
        return ("is owned by another user" if who == "you"
                else f"is owned by a user other than {who}")
    return f"is group- or world-writable (only {who} may write it)"


#: An entry's rule: the principals allowed to write it, and whether a sticky bit protects it.
Rule = tuple[frozenset[Principal], bool]


def _check(path: Path, rule: Rule, *, follow: bool = False) -> os.stat_result:
    st = os.stat(path) if follow else os.lstat(path)
    if not follow and stat.S_ISLNK(st.st_mode):
        raise UnsafeUiDirError(f"{path} is a symlink")
    if POSIX:
        allowed, sticky_protects = rule
        bad = writers(path, st, sticky_protects=sticky_protects) - allowed
        if bad:
            raise UnsafeUiDirError(f"{path} {_describe(frozenset(bad), allowed)}")
    return st


@dataclass(frozen=True)
class PinnedUiDir:
    """A UI directory checked at start-up and pinned to its inode (see the module docstring)."""

    #: the resolved directory (``realpath``); the server serves this path
    path: Path
    dev: int
    ino: int
    #: the resolved directory's ancestors, nearest first, each with its rule
    ancestors: tuple[tuple[Path, Rule], ...]
    #: the principals allowed to write the served tree (the directory and below)
    tree_writers: frozenset[Principal]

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
        for anc, rule in self.ancestors:
            _check(anc, rule)
        target = Path(full_path)
        try:
            rel = target.relative_to(self.path)
        except ValueError:
            raise UnsafeUiDirError(f"{target} is outside {self.path}") from None
        tree: Rule = (self.tree_writers, False)
        cur = self.path
        _check(cur, tree)
        for part in rel.parts:
            cur = cur / part
            _check(cur, tree)


def _explicit_allowed(code_dir: Path | None) -> frozenset[Principal]:
    return code_writers(code_dir) | {_me(), ROOT}


def pin_ui_dir(directory: Path | str, *, root: Path | None = None, full_tree: bool = False,
               code_dir: Path | None = None) -> PinnedUiDir:
    """Check ``directory`` and pin it (see the module docstring).

    ``root`` is the checkout root when ``directory`` is the checkout's default ``web/dist``:
    the tree, the path from ``root`` down to ``directory`` (as configured, following a
    symlinked ``dist`` to its target) and the resolved directory's ancestors inside ``root``
    may be written only by the user; ancestors above ``root`` only by the user or root.
    Without ``root`` (an explicit ``--ui-dir``) the tree and every ancestor may be written only
    by the user, root and :func:`code_writers` (``code_dir`` defaults to the imported
    ``aeroforge`` package). ``full_tree`` walks every entry below the directory at once (no
    symlinks, only directories and regular files), so a bad tree is refused at start-up rather
    than file by file. Raises :class:`UnsafeUiDirError` with the reason.
    """
    given = Path(directory)
    try:
        real = given.resolve(strict=True)
        st = os.stat(real)
    except OSError as e:
        raise UnsafeUiDirError(f"{given} cannot be read: {e.strerror or e}") from None
    if not stat.S_ISDIR(st.st_mode):
        raise UnsafeUiDirError(f"{given} is not a directory")
    me = frozenset({_me()})
    if root is not None:
        root_real = root.resolve()
        tree_writers = me
        ancestors = tuple(
            (a, (me, False) if a == root_real or root_real in a.parents
             else (me | {ROOT}, True))
            for a in real.parents
        )
    else:
        tree_writers = _explicit_allowed(code_dir)
        ancestors = tuple((a, (tree_writers, True)) for a in real.parents)
    pinned = PinnedUiDir(path=real, dev=st.st_dev, ino=st.st_ino, ancestors=ancestors,
                         tree_writers=tree_writers)
    if not POSIX:
        return pinned
    tree: Rule = (tree_writers, False)
    try:
        _check(real, tree)
        for anc, rule in ancestors:
            _check(anc, rule)
        if root is not None:
            # the configured path (e.g. a symlinked web/ or dist is judged by its target)
            lexical = [root]
            for part in given.relative_to(root).parts[:-1]:
                lexical.append(lexical[-1] / part)
            for d in lexical:
                _check(d, (me, False), follow=True)
        if full_tree:
            def fail(e: OSError) -> None:
                raise UnsafeUiDirError(f"{e.filename} cannot be read: {e.strerror}")

            for dirpath, dirnames, filenames in os.walk(real, onerror=fail):
                for name in (*dirnames, *filenames):
                    p = Path(dirpath) / name
                    est = _check(p, tree)
                    if not (stat.S_ISDIR(est.st_mode) or stat.S_ISREG(est.st_mode)):
                        raise UnsafeUiDirError(f"{p} is not a regular file or directory")
    except OSError as e:
        raise UnsafeUiDirError(f"{e.filename or given} cannot be checked: {e.strerror}") from None
    return pinned


def dry_run_ui_dir(directory: Path | str, *, code_dir: Path | None = None) -> list[str]:
    """The problems an explicit ``--ui-dir`` at ``directory`` would have, without serving
    anything: ``[]`` if it would pass. Read-only (``lstat`` only). Unlike :func:`pin_ui_dir` it
    accepts paths that do not exist yet: only the existing part of the path and its ancestors
    are judged (as ancestors), so an install location can be checked before installing, e.g.
    ``dry_run_ui_dir("/Applications/AeroForge.app/Contents/Resources/web",
    code_dir="/Applications/AeroForge.app/Contents/Resources/runtime")``."""
    path = Path(directory).absolute()
    allowed = _explicit_allowed(code_dir)
    existing = path
    while not existing.exists() and existing != existing.parent:
        existing = existing.parent
    problems: list[str] = []
    if existing == path:
        try:
            pin_ui_dir(path, code_dir=code_dir)
        except UnsafeUiDirError as e:
            problems.append(str(e))
        return problems
    for d in (existing, *existing.parents):
        try:
            _check(d, (allowed, True))
        except UnsafeUiDirError as e:
            problems.append(str(e))
        except OSError as e:
            problems.append(f"{d} cannot be checked: {e.strerror}")
    return problems
