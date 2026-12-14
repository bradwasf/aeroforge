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
* **Access control lists** (RW9) count as writers too (:func:`_acl_writers`). On macOS the
  extended ACL is read with the libc ACL API (``acl_get_link_np``/``acl_get_file``,
  ``acl_get_permset_mask_np``, ``mbr_uuid_to_id``). Every ``allow`` entry that grants
  write_data/add_file, append_data/add_subdirectory, delete, delete_child, writeattr,
  writeextattr, writesecurity or chown adds its principal (``everyone`` is
  :data:`EVERYONE`; a UUID that does not resolve is never trusted). ``deny`` entries only
  remove rights and are ignored. On Linux the POSIX access ACL (``system.posix_acl_access``,
  the kernel's documented xattr format) is parsed: every named user or group entry whose
  permission, bounded by the mask, includes write adds that uid or gid. The mode's group bits
  already show the mask, so *some* ACL write is visible without this, but not *whose*; a
  trusted group could otherwise hide an untrusted named user. ACL writers never get the sticky
  exemption. An ACL that cannot be read fails closed (on Linux every ``getxattr`` error except
  ENODATA and EOPNOTSUPP). macOS inheritable entries are part of the extended ACL above; on
  Linux a directory judged with the tree rule is also judged by its default ACL
  (``system.posix_acl_default``, :func:`linux_default_acl_writers`): the principals that files
  created in it later would give write to, so a tree whose rebuilt files would get 403 is
  refused at start-up instead (round-5 re-check, O9).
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

import ctypes
import ctypes.util
import errno
import os
import stat
import struct
import sys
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
    """The current user. On Windows (no ``os.getuid``) a placeholder principal: no check runs
    there (:data:`POSIX`), but :func:`pin_ui_dir` still builds its rules before returning
    (issue #25; tested on Windows x64 and arm64, ``test_ui_dir_pinning_runs``)."""
    if not POSIX:
        return ("user", "current Windows user")
    return ("uid", os.getuid())


ROOT: Principal = ("uid", 0)


# --- access control lists (RW9) --------------------------------------------------------
#: macOS ``acl_perm_t`` bits that change an entry (``<sys/acl.h>``): WRITE_DATA/ADD_FILE (1<<2),
#: DELETE (1<<4), APPEND_DATA/ADD_SUBDIRECTORY (1<<5), DELETE_CHILD (1<<6),
#: WRITE_ATTRIBUTES (1<<8), WRITE_EXTATTRIBUTES (1<<10), WRITE_SECURITY (1<<12),
#: CHANGE_OWNER (1<<13).
DARWIN_WRITE_BITS = (1 << 2) | (1 << 4) | (1 << 5) | (1 << 6) | (1 << 8) | (1 << 10) \
    | (1 << 12) | (1 << 13)
_DARWIN_ACL_TYPE_EXTENDED = 0x00000100
_DARWIN_ACL_EXTENDED_ALLOW = 1
_DARWIN_ID_TYPE_UID, _DARWIN_ID_TYPE_GID = 0, 1
_DARWIN_EVERYONE_GID = 12  # the "everyone" group of macOS directory services
_LINUX_ACL_XATTR = "system.posix_acl_access"
_LINUX_ACL_DEFAULT_XATTR = "system.posix_acl_default"
_LINUX_ACL_USER, _LINUX_ACL_GROUP, _LINUX_ACL_MASK = 0x02, 0x08, 0x10
_LINUX_ACL_GROUP_OBJ, _LINUX_ACL_OTHER = 0x04, 0x20
_LINUX_ENODATA, _LINUX_EOPNOTSUPP = 61, 95  # no such xattr; filesystem without ACLs (= ENOTSUP)


class _DarwinAcl:
    """ctypes bindings for the libc ACL API on macOS (``<sys/acl.h>``, ``<membership.h>``)."""

    def __init__(self) -> None:
        lib = ctypes.CDLL(ctypes.util.find_library("c") or "libSystem.B.dylib", use_errno=True)
        vp, ip = ctypes.c_void_p, ctypes.c_int
        for name in ("acl_get_file", "acl_get_link_np"):
            f = getattr(lib, name)
            f.argtypes, f.restype = [ctypes.c_char_p, ip], vp
        lib.acl_get_entry.argtypes, lib.acl_get_entry.restype = [vp, ip, ctypes.POINTER(vp)], ip
        lib.acl_get_tag_type.argtypes = [vp, ctypes.POINTER(ip)]
        lib.acl_get_tag_type.restype = ip
        lib.acl_get_qualifier.argtypes, lib.acl_get_qualifier.restype = [vp], vp
        lib.acl_get_permset_mask_np.argtypes = [vp, ctypes.POINTER(ctypes.c_uint64)]
        lib.acl_get_permset_mask_np.restype = ip
        lib.acl_free.argtypes, lib.acl_free.restype = [vp], ip
        lib.mbr_uuid_to_id.argtypes = [vp, ctypes.POINTER(ctypes.c_uint32), ctypes.POINTER(ip)]
        lib.mbr_uuid_to_id.restype = ip
        self.lib = lib

    def writers(self, path: Path, follow: bool) -> frozenset[Principal]:
        lib = self.lib
        get = lib.acl_get_file if follow else lib.acl_get_link_np
        ctypes.set_errno(0)
        acl = get(os.fsencode(path), _DARWIN_ACL_TYPE_EXTENDED)
        if not acl:
            err = ctypes.get_errno()
            if err == 2:  # ENOENT: the entry exists (just stat'ed) but has no extended ACL
                return frozenset()
            raise OSError(err, f"cannot read the ACL: {os.strerror(err)}", str(path))
        out: set[Principal] = set()
        try:
            entry = ctypes.c_void_p()
            which = 0  # ACL_FIRST_ENTRY, then ACL_NEXT_ENTRY (-1)
            while lib.acl_get_entry(acl, which, ctypes.byref(entry)) == 0:
                which = -1
                tag, mask = ctypes.c_int(), ctypes.c_uint64()
                if lib.acl_get_tag_type(entry, ctypes.byref(tag)) != 0 or \
                        lib.acl_get_permset_mask_np(entry, ctypes.byref(mask)) != 0:
                    raise OSError(ctypes.get_errno(), "cannot read an ACL entry", str(path))
                if tag.value != _DARWIN_ACL_EXTENDED_ALLOW or not mask.value & DARWIN_WRITE_BITS:
                    continue  # deny entries only remove rights
                out.add(self._principal(entry))
        finally:
            lib.acl_free(acl)
        return frozenset(out)

    def _principal(self, entry: ctypes.c_void_p) -> Principal:
        lib = self.lib
        q = lib.acl_get_qualifier(entry)
        if not q:
            return ("unknown", "no qualifier")
        try:
            ident, kind = ctypes.c_uint32(), ctypes.c_int()
            if lib.mbr_uuid_to_id(q, ctypes.byref(ident), ctypes.byref(kind)) != 0:
                return ("unknown", ctypes.string_at(q, 16).hex())
        finally:
            lib.acl_free(q)
        if kind.value == _DARWIN_ID_TYPE_UID:
            return ("uid", int(ident.value))
        if kind.value == _DARWIN_ID_TYPE_GID:
            return EVERYONE if ident.value == _DARWIN_EVERYONE_GID else ("gid", int(ident.value))
        return ("unknown", f"id type {kind.value}")


_darwin_acl: _DarwinAcl | None = None


def linux_acl_writers(blob: bytes) -> frozenset[Principal]:
    """Named users and groups that a POSIX access ACL (the ``system.posix_acl_access`` xattr:
    ``u32 version = 2``, then ``(u16 tag, u16 perm, u32 id)`` entries, little-endian) lets
    write, after the mask. Owner, owning group and other are already in the mode bits."""
    if len(blob) < 4 or (len(blob) - 4) % 8 or struct.unpack_from("<I", blob)[0] != 2:
        raise ValueError("not a POSIX ACL (version 2) xattr")
    entries = [struct.unpack_from("<HHI", blob, 4 + 8 * i) for i in range((len(blob) - 4) // 8)]
    mask = next((perm for tag, perm, _ in entries if tag == _LINUX_ACL_MASK), 0o7)
    out: set[Principal] = set()
    for tag, perm, ident in entries:
        if perm & mask & 0o2:
            if tag == _LINUX_ACL_USER:
                out.add(("uid", ident))
            elif tag == _LINUX_ACL_GROUP:
                out.add(("gid", ident))
    return frozenset(out)


def _acl_writers(path: Path, *, follow: bool = False) -> frozenset[Principal]:
    """Principals that an access control list on ``path`` lets modify it (RW9; see the module
    docstring). Empty when there is no ACL or the platform has none we read. A seam for tests."""
    global _darwin_acl
    if sys.platform == "darwin":
        if _darwin_acl is None:
            _darwin_acl = _DarwinAcl()
        return _darwin_acl.writers(path, follow)
    if sys.platform.startswith("linux"):
        blob = _linux_xattr(path, _LINUX_ACL_XATTR, follow)
        if blob is None:
            return frozenset()
        try:
            return linux_acl_writers(blob)
        except ValueError as e:  # fail closed: an ACL we cannot parse is not "no ACL"
            raise OSError(errno.EINVAL, f"cannot read the ACL: {e}", str(path)) from None
    return frozenset()


def _linux_xattr(path: Path, name: str, follow: bool) -> bytes | None:
    """The xattr's bytes, ``None`` if absent or unsupported by the filesystem. Any other
    error (``EINVAL`` included, O18) propagates: the entry "cannot be checked"."""
    try:
        return os.getxattr(path, name, follow_symlinks=follow)
    except OSError as e:
        if e.errno in (_LINUX_ENODATA, _LINUX_EOPNOTSUPP):  # Linux-only branch: Linux numbers
            return None
        raise


def linux_default_acl_writers(blob: bytes, *, new_gid: int) -> frozenset[Principal]:
    """Who could write a file created later in a directory with this default ACL
    (``system.posix_acl_default``), as the per-request check will judge it (O9): named users and
    groups with write after the mask, the new file's group (``new_gid``) if the group class
    (the mask, or the owning-group entry without one) has write, and everyone if "other" has
    write. A default ACL replaces the umask, and creators usually ask for 0666/0777, so the
    entries alone decide. The owner is the creator, who can already write the directory."""
    named = linux_acl_writers(blob)
    entries = [struct.unpack_from("<HHI", blob, 4 + 8 * i) for i in range((len(blob) - 4) // 8)]
    perms = {tag: perm for tag, perm, _ in entries}
    out: set[Principal] = set(named)
    group_class = perms.get(_LINUX_ACL_MASK, perms.get(_LINUX_ACL_GROUP_OBJ, 0))
    if group_class & 0o2:
        out.add(("gid", new_gid))
    if perms.get(_LINUX_ACL_OTHER, 0) & 0o2:
        out.add(EVERYONE)
    return frozenset(out)


def _default_acl_writers(path: Path, st: os.stat_result, *,
                         follow: bool = False) -> frozenset[Principal]:
    """Linux only (macOS inheritable entries are already in the extended ACL): writers that a
    directory's default ACL would give files created in it. A seam for tests."""
    if not sys.platform.startswith("linux") or not stat.S_ISDIR(st.st_mode):
        return frozenset()
    blob = _linux_xattr(path, _LINUX_ACL_DEFAULT_XATTR, follow)
    if blob is None:
        return frozenset()
    new_gid = st.st_gid if st.st_mode & stat.S_ISGID else os.getegid()
    try:
        return linux_default_acl_writers(blob, new_gid=new_gid)
    except ValueError as e:
        raise OSError(errno.EINVAL, f"cannot read the default ACL: {e}", str(path)) from None


def writers(path: Path, st: os.stat_result, *, sticky_protects: bool,
            follow: bool = False) -> frozenset[Principal]:
    """The principals able to modify ``path`` (see the module docstring): mode bits and any
    access control list. ``sticky_protects``: the entry is an ancestor, where a sticky bit
    keeps non-owners from replacing entries (it does not limit ACL grants)."""
    by_mode, by_acl = _writers_split(path, st, sticky_protects=sticky_protects, follow=follow)
    return by_mode | by_acl


def _writers_split(path: Path, st: os.stat_result, *, sticky_protects: bool,
                   follow: bool) -> tuple[frozenset[Principal], frozenset[Principal]]:
    acl = _acl_writers(path, follow=follow) if POSIX else frozenset()
    return _mode_writers(path, st, sticky_protects=sticky_protects), acl


def _mode_writers(path: Path, st: os.stat_result, *,
                  sticky_protects: bool) -> frozenset[Principal]:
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
    # resolved, like _code_dir(): the writers of a symlink's own directory do not count (O5)
    pkg = (_code_dir() if code_dir is None else Path(code_dir)).resolve()
    out: set[Principal] = set()
    for d in (pkg, *pkg.parents):
        try:
            st = os.lstat(d)
        except OSError:
            continue
        try:
            out |= writers(d, st, sticky_protects=True)
        except OSError:
            # an ACL that cannot be read here only narrows what the UI may be (fails closed)
            out |= _mode_writers(d, st, sticky_protects=True)
    return frozenset(out)


def _name(p: Principal) -> str:
    if p == EVERYONE:
        return "everyone"
    return f"{p[0]} {p[1]}" if p[0] in ("uid", "gid") else f"an unresolved principal ({p[1]})"


def _describe(bad: frozenset[Principal], allowed: frozenset[Principal], *,
              acl: bool = False) -> str:
    me = _me()
    if allowed == frozenset({me}):
        who = "you"
    elif allowed == frozenset({me, ROOT}):
        who = "you or root"
    else:
        who = "you, root or whoever can modify the server's code"
    if acl:
        names = ", ".join(sorted(_name(p) for p in bad))
        return f"has an access control list that lets {names} write it (only {who} may)"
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
        by_mode, by_acl = _writers_split(path, st, sticky_protects=sticky_protects,
                                         follow=follow)
        if by_mode - allowed:
            raise UnsafeUiDirError(f"{path} {_describe(by_mode - allowed, allowed)}")
        if by_acl - allowed:
            raise UnsafeUiDirError(f"{path} {_describe(by_acl - allowed, allowed, acl=True)}")
        if not sticky_protects:  # the served tree (and the checkout's own directories)
            later = _default_acl_writers(path, st, follow=follow) - allowed
            if later:
                names = ", ".join(sorted(_name(q) for q in later))
                raise UnsafeUiDirError(f"{path} has a default access control list that would "
                                       f"let {names} write files created in it")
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
    anything: ``[]`` if it would pass. Read-only (``stat``/``lstat`` and ACL reads only).

    - An existing directory is resolved (as :func:`pin_ui_dir` does) and judged with its
      ancestors and *every* entry below it, reporting each problem rather than the first. A
      symlink or special file inside is reported too: the server would not serve it (404), so
      the tree is not what will be served.
    - A path that does not exist yet (an install location checked before installing) is
      judged by its longest existing prefix, *resolved*, and that prefix's ancestors, so a
      symlinked ancestor such as macOS ``/tmp`` is judged by its target, as
      :func:`pin_ui_dir` would judge it after installing, e.g.
      ``dry_run_ui_dir("/Applications/AeroForge.app/Contents/Resources/web",
      code_dir="/Applications/AeroForge.app/Contents/Resources/runtime")``.
    """
    path = Path(directory).absolute()
    allowed = _explicit_allowed(code_dir)
    rule: Rule = (allowed, True)
    tree_rule: Rule = (allowed, False)
    problems: list[str] = []

    def judge(p: Path, r: Rule) -> os.stat_result | None:
        try:
            return _check(p, r)
        except UnsafeUiDirError as e:
            problems.append(str(e))
        except OSError as e:
            problems.append(f"{e.filename or p} cannot be checked: {e.strerror}")
        return None

    # realpath (not strict) also follows a dangling symlink to where installing through it
    # would write, so that location is judged, not the link's parent (O16)
    target = Path(os.path.realpath(path))
    existing = target
    while not os.path.lexists(existing) and existing != existing.parent:
        existing = existing.parent
    try:
        real = existing.resolve(strict=True)
    except OSError as e:
        return [f"{existing} cannot be read: {e.strerror or e}"]
    if existing == target and not real.is_dir():
        return [f"{path} is not a directory"]
    if existing != target:
        for d in (real, *real.parents):
            judge(d, rule)
        return problems
    judge(real, tree_rule)
    for anc in real.parents:
        judge(anc, rule)

    def unreadable(e: OSError) -> None:
        problems.append(f"{e.filename} cannot be read: {e.strerror}")

    for dirpath, dirnames, filenames in os.walk(real, onerror=unreadable):
        for name in (*dirnames, *filenames):
            p = Path(dirpath) / name
            try:
                st = os.lstat(p)
            except OSError as e:
                problems.append(f"{p} cannot be checked: {e.strerror}")
                continue
            if stat.S_ISLNK(st.st_mode):
                problems.append(f"{p} is a symlink (the server would not serve it)")
            elif not (stat.S_ISDIR(st.st_mode) or stat.S_ISREG(st.st_mode)):
                problems.append(f"{p} is not a regular file or directory")
            else:
                judge(p, tree_rule)
    return problems
