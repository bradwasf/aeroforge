"""Owner-only files on Windows: the access control list (DACL) counterpart of mode 0600 (#215).

POSIX refuses a token file that group or other users can access (``st_mode & 0o077``) and
creates it with mode 0600 in a 0700 directory. Windows has no such mode bits: who can open a
file is decided by its DACL. This module

* reads a file's owner and DACL through an open handle (``GetSecurityInfo``, the counterpart of
  ``fstat``, so the file checked is the file read) and names every account other than the
  user, the file's owner, ``SYSTEM`` and ``Administrators`` that an access-allowed entry lets
  read, write, run or re-permission it (:func:`others_with_access`);
* creates files and directories with a protected owner-only DACL from the moment they exist
  (``CreateFileW``/``CreateDirectoryW`` with a security descriptor; ``D:P(A;;FA;;;<user>)``),
  so nothing is inherited from a more permissive parent.

The ACL and SID byte layouts are parsed here in Python (:func:`parse_acl`, :func:`sid_string`),
so the logic is tested on every OS (``tests/test_windows_acl.py``); only fetching the bytes
and creating objects call Windows (``advapi32``, ``kernel32``), tested on Windows by
``tests/test_windows_only.py``. Layouts and constants: Microsoft Learn, retrieved 2026-12-14:
`ACL <https://learn.microsoft.com/en-us/windows/win32/api/winnt/ns-winnt-acl>`_,
`ACE_HEADER <https://learn.microsoft.com/en-us/windows/win32/api/winnt/ns-winnt-ace_header>`_,
`ACCESS_ALLOWED_ACE <https://learn.microsoft.com/en-us/windows/win32/api/winnt/ns-winnt-access_allowed_ace>`_,
`ACCESS_ALLOWED_OBJECT_ACE <https://learn.microsoft.com/en-us/windows/win32/api/winnt/ns-winnt-access_allowed_object_ace>`_,
`SID <https://learn.microsoft.com/en-us/windows/win32/api/winnt/ns-winnt-sid>`_,
`Well-known SIDs <https://learn.microsoft.com/en-us/windows/win32/secauthz/well-known-sids>`_,
`File access rights <https://learn.microsoft.com/en-us/windows/win32/fileio/file-access-rights-constants>`_,
`GetSecurityInfo <https://learn.microsoft.com/en-us/windows/win32/api/aclapi/nf-aclapi-getsecurityinfo>`_,
`Security descriptor string format <https://learn.microsoft.com/en-us/windows/win32/secauthz/security-descriptor-string-format>`_.

A deny entry is not weighed against the allow entries: a file whose DACL allows another account
is refused even if a deny entry would block it (stricter, never looser, than Windows' own
check).
"""

from __future__ import annotations

import os
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Any

__all__ = [
    "ADMINISTRATORS",
    "OWNER_RIGHTS",
    "SYSTEM",
    "Ace",
    "check_private_fd",
    "check_token_directory",
    "create_private_dir",
    "create_private_file",
    "file_security",
    "others_with_access",
    "owner_only_sddl",
    "parse_acl",
    "path_security",
    "sid_string",
    "user_sids",
]

#: well-known SIDs that may hold access to a private file besides its user and owner
SYSTEM = "S-1-5-18"
ADMINISTRATORS = "S-1-5-32-544"
#: OWNER RIGHTS: the object's owner, whoever that is (CPython's ``os.mkdir(path, 0o700)`` on
#: Windows grants it, with SYSTEM and Administrators, on the directories it restricts)
OWNER_RIGHTS = "S-1-3-4"

# ACE types (winnt.h) that allow access; the object types carry GUIDs before the SID
ACCESS_ALLOWED_ACE_TYPE = 0x0
ACCESS_ALLOWED_OBJECT_ACE_TYPE = 0x5
ACCESS_ALLOWED_CALLBACK_ACE_TYPE = 0x9
ACCESS_ALLOWED_CALLBACK_OBJECT_ACE_TYPE = 0xB
_ALLOWED = frozenset(
    {
        ACCESS_ALLOWED_ACE_TYPE,
        ACCESS_ALLOWED_OBJECT_ACE_TYPE,
        ACCESS_ALLOWED_CALLBACK_ACE_TYPE,
        ACCESS_ALLOWED_CALLBACK_OBJECT_ACE_TYPE,
    }
)
_OBJECT_TYPES = frozenset({ACCESS_ALLOWED_OBJECT_ACE_TYPE, ACCESS_ALLOWED_CALLBACK_OBJECT_ACE_TYPE})
#: ACE flag: the entry only passes on to children, it does not apply to this object
INHERIT_ONLY_ACE = 0x08

# access rights that make another account more than a bystander: the counterpart of the
# r, w and x mode bits of group and other, plus the rights to change the DACL or the owner
# (with which an account can give itself any access)
FILE_READ_DATA = 0x0001
FILE_WRITE_DATA = 0x0002
FILE_APPEND_DATA = 0x0004
FILE_EXECUTE = 0x0020
WRITE_DAC = 0x0004_0000
WRITE_OWNER = 0x0008_0000
GENERIC_ALL = 0x1000_0000
GENERIC_EXECUTE = 0x2000_0000
GENERIC_WRITE = 0x4000_0000
GENERIC_READ = 0x8000_0000
ACCESS_RIGHTS = (
    FILE_READ_DATA
    | FILE_WRITE_DATA
    | FILE_APPEND_DATA
    | FILE_EXECUTE
    | WRITE_DAC
    | WRITE_OWNER
    | GENERIC_ALL
    | GENERIC_EXECUTE
    | GENERIC_WRITE
    | GENERIC_READ
)


@dataclass(frozen=True)
class Ace:
    """One access control entry: its type and flags, access mask and SID (``S-1-...``)."""

    type: int
    flags: int
    mask: int
    sid: str | None


def sid_string(data: bytes) -> str:
    """The ``S-R-I-S...`` form of a binary SID: revision, sub-authority count, 48-bit
    big-endian identifier authority (decimal below 2**32, else hexadecimal), then each 32-bit
    little-endian sub-authority."""
    if len(data) < 8:
        raise ValueError("SID shorter than its header")
    rev, n = data[0], data[1]
    if len(data) < 8 + 4 * n:
        raise ValueError("SID shorter than its sub-authorities")
    auth = int.from_bytes(data[2:8], "big")
    subs = struct.unpack_from(f"<{n}I", data, 8)
    a = str(auth) if auth < 2**32 else f"0x{auth:012X}"
    return "-".join(["S", str(rev), a, *map(str, subs)])


def _sid_at(buf: bytes, off: int, end: int) -> str | None:
    if off + 8 > end:
        return None
    n = buf[off + 1]
    if off + 8 + 4 * n > end:
        return None
    return sid_string(buf[off : off + 8 + 4 * n])


def parse_acl(buf: bytes) -> list[Ace]:
    """The entries of a binary ACL: an 8-byte header (revision, padding, ``AclSize``,
    ``AceCount``, padding; little-endian words), then ``AceCount`` entries, each starting with
    ``ACE_HEADER`` (type, flags, ``AceSize``). Allow entries carry the access mask, then the
    SID (object entries: the mask, a flags word and one or two GUIDs before the SID). Other
    entry types are returned with their mask and no SID."""
    if len(buf) < 8:
        raise ValueError("ACL shorter than its header")
    size, count = struct.unpack_from("<HH", buf, 2)
    size = min(size, len(buf))
    aces: list[Ace] = []
    off = 8
    for _ in range(count):
        if off + 8 > size:
            raise ValueError("ACL entry beyond the ACL")
        typ, flags, ace_size = struct.unpack_from("<BBH", buf, off)
        end = off + ace_size
        if ace_size < 8 or end > size:
            raise ValueError("malformed ACL entry size")
        (mask,) = struct.unpack_from("<I", buf, off + 4)
        sid: str | None = None
        if typ in _ALLOWED:
            sid_off = off + 8
            if typ in _OBJECT_TYPES:
                (oflags,) = struct.unpack_from("<I", buf, off + 8)
                sid_off = off + 12 + 16 * (oflags & 1) + 16 * ((oflags >> 1) & 1)
            sid = _sid_at(buf, sid_off, end)
        aces.append(Ace(typ, flags, mask, sid))
        off = end
    return aces


def others_with_access(aces: list[Ace] | None, owner: str | None, me: set[str]) -> list[str]:
    """The accounts besides ``me`` (the user's SIDs), the file's ``owner``, SYSTEM,
    Administrators and OWNER RIGHTS that an allow entry of the DACL ``aces`` lets read, write,
    run or re-permission the file (:data:`ACCESS_RIGHTS`); inherit-only entries do not apply
    to the file itself. ``aces`` None is a NULL DACL, which lets everyone do anything. An
    allow entry whose SID cannot be read counts as another account. Pure."""
    if aces is None:
        return ["Everyone (the file has no DACL)"]
    ok = set(me) | {SYSTEM, ADMINISTRATORS, OWNER_RIGHTS}
    if owner is not None:
        ok.add(owner)
    out: list[str] = []
    for a in aces:
        if a.type not in _ALLOWED or a.flags & INHERIT_ONLY_ACE or not a.mask & ACCESS_RIGHTS:
            continue
        who = a.sid or "an unreadable SID"
        if who not in ok and who not in out:
            out.append(who)
    return out


def owner_only_sddl(sid: str, *, directory: bool = False) -> str:
    """A security descriptor in SDDL: owner ``sid`` and a protected DACL (``P``: nothing
    inherited) with one entry, full access (``FA``) for ``sid``; for a directory the entry is
    also inherited by the files and directories created in it (``OICI``)."""
    if not sid.startswith("S-1-") or not all(c.isalnum() or c == "-" for c in sid):
        raise ValueError(f"not a SID string: {sid!r}")
    inherit = "OICI" if directory else ""
    return f"O:{sid}D:P(A;{inherit};FA;;;{sid})"


# ---------------------------------------------------------------------------------------------
# Windows calls (ctypes)
# ---------------------------------------------------------------------------------------------
_SE_FILE_OBJECT = 1
_OWNER_SECURITY_INFORMATION = 0x1
_DACL_SECURITY_INFORMATION = 0x4
_TOKEN_QUERY = 0x0008
_TOKEN_USER = 1
_TOKEN_OWNER = 4
_SDDL_REVISION_1 = 1
_CREATE_NEW = 1
_FILE_ATTRIBUTE_NORMAL = 0x80
_FILE_FLAG_OPEN_REPARSE_POINT = 0x0020_0000
_ERROR_FILE_EXISTS = 80
_ERROR_ALREADY_EXISTS = 183


def _api() -> Any:  # pragma: no cover - Windows only
    import ctypes
    from ctypes import wintypes

    if os.name != "nt":
        raise OSError("Windows ACLs exist only on Windows")
    adv = ctypes.WinDLL("advapi32", use_last_error=True)  # type: ignore[attr-defined]
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
    vp = ctypes.c_void_p
    adv.GetSecurityInfo.restype = wintypes.DWORD
    adv.GetSecurityInfo.argtypes = (
        wintypes.HANDLE,
        ctypes.c_int,
        wintypes.DWORD,
        ctypes.POINTER(vp),
        ctypes.POINTER(vp),
        ctypes.POINTER(vp),
        ctypes.POINTER(vp),
        ctypes.POINTER(vp),
    )
    adv.GetNamedSecurityInfoW.restype = wintypes.DWORD
    adv.GetNamedSecurityInfoW.argtypes = (
        wintypes.LPCWSTR,
        ctypes.c_int,
        wintypes.DWORD,
        ctypes.POINTER(vp),
        ctypes.POINTER(vp),
        ctypes.POINTER(vp),
        ctypes.POINTER(vp),
        ctypes.POINTER(vp),
    )
    adv.GetLengthSid.restype = wintypes.DWORD
    adv.GetLengthSid.argtypes = (vp,)
    adv.IsValidSid.restype = wintypes.BOOL
    adv.IsValidSid.argtypes = (vp,)
    adv.OpenProcessToken.restype = wintypes.BOOL
    adv.OpenProcessToken.argtypes = (
        wintypes.HANDLE,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.HANDLE),
    )
    adv.GetTokenInformation.restype = wintypes.BOOL
    adv.GetTokenInformation.argtypes = (
        wintypes.HANDLE,
        ctypes.c_int,
        vp,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    )
    adv.ConvertStringSecurityDescriptorToSecurityDescriptorW.restype = wintypes.BOOL
    adv.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = (
        wintypes.LPCWSTR,
        wintypes.DWORD,
        ctypes.POINTER(vp),
        ctypes.POINTER(wintypes.ULONG),
    )
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    k32.CloseHandle.argtypes = (wintypes.HANDLE,)
    k32.LocalFree.restype = vp
    k32.LocalFree.argtypes = (vp,)
    k32.CreateFileW.restype = wintypes.HANDLE
    k32.CreateFileW.argtypes = (
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        vp,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    )
    k32.CreateDirectoryW.restype = wintypes.BOOL
    k32.CreateDirectoryW.argtypes = (wintypes.LPCWSTR, vp)
    return ctypes, wintypes, adv, k32


def _sid_bytes(ctypes: Any, adv: Any, psid: int | None) -> bytes | None:  # pragma: no cover
    if not psid or not adv.IsValidSid(psid):
        return None
    return ctypes.string_at(psid, adv.GetLengthSid(psid))


def _token_sids() -> tuple[str, str | None]:  # pragma: no cover - Windows only
    """``(user, default owner)`` SIDs of this process's token (``TokenUser``, ``TokenOwner``)."""
    ctypes, wintypes, adv, k32 = _api()
    tok = wintypes.HANDLE()
    if not adv.OpenProcessToken(k32.GetCurrentProcess(), _TOKEN_QUERY, ctypes.byref(tok)):
        raise ctypes.WinError(ctypes.get_last_error())
    got: list[str | None] = []
    try:
        for cls in (_TOKEN_USER, _TOKEN_OWNER):
            need = wintypes.DWORD()
            adv.GetTokenInformation(tok, cls, None, 0, ctypes.byref(need))
            buf = ctypes.create_string_buffer(max(need.value, 64))
            if not adv.GetTokenInformation(tok, cls, buf, len(buf), ctypes.byref(need)):
                raise ctypes.WinError(ctypes.get_last_error())
            # TOKEN_USER and TOKEN_OWNER both start with the PSID
            raw = _sid_bytes(ctypes, adv, ctypes.c_void_p.from_buffer(buf).value)
            got.append(sid_string(raw) if raw is not None else None)
    finally:
        k32.CloseHandle(tok)
    if got[0] is None:
        raise OSError("the process token names no user")
    return got[0], got[1]


def user_sids() -> set[str]:  # pragma: no cover - Windows only
    """The SIDs that are "you" for this process: the token's user, and its default owner of
    new objects (an elevated administrator's new files can be owned by Administrators)."""
    user, owner = _token_sids()
    return {user} | ({owner} if owner else set())


def _security(
    ctypes: Any, adv: Any, k32: Any, call: Any
) -> tuple[str | None, list[Ace] | None]:  # pragma: no cover - Windows only
    owner, dacl, sd = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
    err = call(
        _OWNER_SECURITY_INFORMATION | _DACL_SECURITY_INFORMATION,
        ctypes.byref(owner),
        None,
        ctypes.byref(dacl),
        None,
        ctypes.byref(sd),
    )
    if err:
        raise ctypes.WinError(err)
    try:
        raw = _sid_bytes(ctypes, adv, owner.value)
        sid = sid_string(raw) if raw is not None else None
        if not dacl.value:
            return sid, None
        size = struct.unpack_from("<H", ctypes.string_at(dacl.value, 8), 2)[0]
        return sid, parse_acl(ctypes.string_at(dacl.value, size))
    finally:
        k32.LocalFree(sd)


def file_security(fd: int) -> tuple[str | None, list[Ace] | None]:  # pragma: no cover
    """``(owner SID, DACL entries)`` of the open file ``fd`` (DACL None: a NULL DACL), with
    ``GetSecurityInfo``. The handle needs ``READ_CONTROL``, which ``os.open`` for reading or
    writing includes."""
    import msvcrt

    ctypes, _wintypes, adv, k32 = _api()
    handle = msvcrt.get_osfhandle(fd)
    return _security(ctypes, adv, k32, lambda *a: adv.GetSecurityInfo(handle, _SE_FILE_OBJECT, *a))


def path_security(path: Path | str) -> tuple[str | None, list[Ace] | None]:  # pragma: no cover
    """:func:`file_security` by name (``GetNamedSecurityInfoW``), for a directory too, which
    ``os.open`` cannot open on Windows."""
    ctypes, _wintypes, adv, k32 = _api()
    name = os.fspath(path)
    return _security(
        ctypes, adv, k32, lambda *a: adv.GetNamedSecurityInfoW(name, _SE_FILE_OBJECT, *a)
    )


def check_token_directory(path: Path) -> None:
    """Refuse a user-selected directory where another account can replace the file."""
    owner, aces = path_security(path)
    trusted = user_sids() | {SYSTEM, ADMINISTRATORS}
    if owner not in trusted:
        raise PermissionError(f"{path} must belong to you, SYSTEM or Administrators")
    # The same bits mean ADD_FILE / ADD_SUBDIRECTORY on a directory.
    modify = (
        FILE_WRITE_DATA | FILE_APPEND_DATA | 0x0040 | 0x0001_0000  # DELETE_CHILD, DELETE
        | WRITE_DAC | WRITE_OWNER | GENERIC_ALL | GENERIC_WRITE
    )
    trusted.add(OWNER_RIGHTS)
    if aces is None or any(
        a.type in _ALLOWED and not a.flags & INHERIT_ONLY_ACE
        and a.mask & modify and a.sid not in trusted
        for a in aces
    ):
        raise PermissionError(
            f"{path} is writable by other users who could replace the token file"
        )


def check_private_fd(fd: int, name: str, *, must_own: bool = False) -> None:
    """Windows: raise ``PermissionError`` if the DACL of the open file ``fd`` lets any account
    besides the user, the file's owner, SYSTEM and Administrators access it
    (:func:`others_with_access`), or, with ``must_own``, if the file's owner is not the user.
    The counterpart of POSIX ``st_mode & 0o077`` (and ``st_uid == getuid()``)."""
    owner, aces = file_security(fd)
    me = user_sids()
    if must_own and owner not in me:
        raise PermissionError(f"{name} must be owned by you")
    others = others_with_access(aces, owner, me)
    if others:
        raise PermissionError(
            f"{name} can be accessed by other accounts ({', '.join(others)}); it must be "
            "private to you (its access list may name only you, SYSTEM and Administrators)"
        )


def _security_attributes(ctypes: Any, adv: Any, sddl: str) -> tuple[Any, Any]:  # pragma: no cover
    from ctypes import wintypes

    sd = ctypes.c_void_p()
    if not adv.ConvertStringSecurityDescriptorToSecurityDescriptorW(
        sddl, _SDDL_REVISION_1, ctypes.byref(sd), None
    ):
        raise ctypes.WinError(ctypes.get_last_error())

    class SECURITY_ATTRIBUTES(ctypes.Structure):
        _fields_ = (
            ("nLength", wintypes.DWORD),
            ("lpSecurityDescriptor", ctypes.c_void_p),
            ("bInheritHandle", wintypes.BOOL),
        )

    sa = SECURITY_ATTRIBUTES(ctypes.sizeof(SECURITY_ATTRIBUTES), sd.value, False)
    return sa, sd


def create_private_file(path: Path | str) -> int:
    """Create ``path`` (it must not exist, and a symbolic link there is not followed) for
    writing, private to the user, and return its file descriptor. POSIX: ``O_EXCL`` with mode
    0600 (and ``O_NOFOLLOW``). Windows: ``CreateFileW(CREATE_NEW)`` with an owner-only
    security descriptor (:func:`owner_only_sddl`), so the file never has a wider DACL."""
    path = os.fspath(path)
    if os.name == "nt":
        return _create_file_windows(path)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    return os.open(path, flags, 0o600)


def create_private_dir(path: Path | str) -> None:
    """Create the directory ``path`` (its parent must exist), private to the user: mode 0700
    on POSIX; on Windows an owner-only DACL that the files and directories created in it
    inherit. ``FileExistsError`` if it exists."""
    path = os.fspath(path)
    if os.name == "nt":
        _create_dir_windows(path)
        return
    os.mkdir(path, 0o700)
    os.chmod(path, 0o700)  # mkdir's mode is masked by the umask


def _create_file_windows(path: str) -> int:  # pragma: no cover - Windows only
    import msvcrt

    ctypes, _wintypes, adv, k32 = _api()
    sa, sd = _security_attributes(ctypes, adv, owner_only_sddl(_token_sids()[0]))
    try:
        h = k32.CreateFileW(
            path,
            GENERIC_READ | GENERIC_WRITE,
            0,
            ctypes.byref(sa),
            _CREATE_NEW,
            _FILE_ATTRIBUTE_NORMAL | _FILE_FLAG_OPEN_REPARSE_POINT,
            None,
        )
        if h is None or h == ctypes.c_void_p(-1).value:
            err = ctypes.get_last_error()
            if err in (_ERROR_FILE_EXISTS, _ERROR_ALREADY_EXISTS):
                raise FileExistsError(17, "the file exists", path)
            raise ctypes.WinError(err)
    finally:
        k32.LocalFree(sd)
    try:
        return msvcrt.open_osfhandle(h, os.O_WRONLY | getattr(os, "O_BINARY", 0))
    except OSError:
        k32.CloseHandle(h)
        raise


def _create_dir_windows(path: str) -> None:  # pragma: no cover - Windows only
    ctypes, _wintypes, adv, k32 = _api()
    sa, sd = _security_attributes(ctypes, adv, owner_only_sddl(_token_sids()[0], directory=True))
    try:
        if not k32.CreateDirectoryW(path, ctypes.byref(sa)):
            err = ctypes.get_last_error()
            if err in (_ERROR_FILE_EXISTS, _ERROR_ALREADY_EXISTS):
                raise FileExistsError(17, "the directory exists", path)
            raise ctypes.WinError(err)
    finally:
        k32.LocalFree(sd)
