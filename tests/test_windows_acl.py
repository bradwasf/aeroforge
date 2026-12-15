"""The owner-only file checks of :mod:`aeroforge.portable.winacl` (#215), on any OS.

The ACL and SID byte layouts are built here from their winnt.h definitions (Microsoft Learn:
ACL, ACE_HEADER, ACCESS_ALLOWED_ACE, ACCESS_ALLOWED_OBJECT_ACE, SID), so the parser and the
decision are checked without Windows. The Windows calls themselves (``GetSecurityInfo``,
``CreateFileW`` with a security descriptor) are checked on Windows by
``tests/test_windows_only.py``.
"""

from __future__ import annotations

import os
import stat
import struct

import pytest

from aeroforge.portable import winacl as W

ME = "S-1-5-21-1004336348-1177238915-682003330-1001"
OTHER = "S-1-5-21-1004336348-1177238915-682003330-1002"
EVERYONE = "S-1-1-0"
USERS = "S-1-5-32-545"
AUTH_USERS = "S-1-5-11"


def sid_bytes(sid: str) -> bytes:
    """Binary SID: revision, sub-authority count, 6-byte big-endian authority, then 4-byte
    little-endian sub-authorities."""
    parts = sid.split("-")
    assert parts[0] == "S"
    rev, auth, subs = int(parts[1]), int(parts[2]), [int(x) for x in parts[3:]]
    return bytes([rev, len(subs)]) + auth.to_bytes(6, "big") + struct.pack(f"<{len(subs)}I", *subs)


def ace(typ: int, flags: int, mask: int, sid: str, *, guids: int = 0, extra: bytes = b"") -> bytes:
    body = struct.pack("<I", mask)
    if typ in (W.ACCESS_ALLOWED_OBJECT_ACE_TYPE, W.ACCESS_ALLOWED_CALLBACK_OBJECT_ACE_TYPE):
        body += struct.pack("<I", guids) + b"\x11" * 16 * bin(guids & 3).count("1")
    body += sid_bytes(sid) + extra
    return struct.pack("<BBH", typ, flags, 4 + len(body)) + body


def acl(*aces: bytes) -> bytes:
    body = b"".join(aces)
    return struct.pack("<BBHHH", 2, 0, 8 + len(body), len(aces), 0) + body


FA = 0x001F01FF  # FILE_ALL_ACCESS
READ = 0x00120089  # FILE_GENERIC_READ


def test_sid_strings_round_trip_well_known_and_account_sids():
    for s in (ME, EVERYONE, W.SYSTEM, W.ADMINISTRATORS, W.OWNER_RIGHTS, "S-1-12-1-1-2-3-4"):
        assert W.sid_string(sid_bytes(s)) == s
    big = bytes([1, 1]) + (2**40).to_bytes(6, "big") + struct.pack("<I", 7)
    assert W.sid_string(big) == "S-1-0x010000000000-7"
    with pytest.raises(ValueError):
        W.sid_string(sid_bytes(ME)[:-1])


def test_parse_acl_reads_allow_deny_callback_and_object_entries():
    raw = acl(
        ace(0, 0x10, FA, ME),
        ace(1, 0, READ, EVERYONE),
        ace(9, 0, READ, USERS, extra=b"appdata!"),
        ace(5, 0, READ, AUTH_USERS, guids=3),
        ace(5, 0, READ, OTHER, guids=1),
    )
    got = W.parse_acl(raw)
    assert got == [
        W.Ace(0, 0x10, FA, ME),
        W.Ace(1, 0, READ, None),
        W.Ace(9, 0, READ, USERS),
        W.Ace(5, 0, READ, AUTH_USERS),
        W.Ace(5, 0, READ, OTHER),
    ]
    with pytest.raises(ValueError):
        W.parse_acl(raw[:20])  # entries beyond the ACL
    with pytest.raises(ValueError):
        W.parse_acl(b"\x02\x00")


def test_owner_only_acl_passes_and_the_defaults_of_a_profile_folder_pass():
    owner_only = W.parse_acl(acl(ace(0, 0, FA, ME)))
    assert W.others_with_access(owner_only, ME, {ME}) == []
    # %LOCALAPPDATA% and CPython's os.mkdir(path, 0o700) on Windows: SYSTEM, Administrators
    # and the user (or OWNER RIGHTS), inherited
    profile = W.parse_acl(
        acl(
            ace(0, 0x10, FA, W.SYSTEM),
            ace(0, 0x10, FA, W.ADMINISTRATORS),
            ace(0, 0x10, FA, ME),
            ace(0, 0x10, FA, W.OWNER_RIGHTS),
        )
    )
    assert W.others_with_access(profile, ME, {ME}) == []
    # an elevated administrator's file owned by Administrators, with the user's entry
    assert W.others_with_access(profile, W.ADMINISTRATORS, {ME, W.ADMINISTRATORS}) == []


@pytest.mark.parametrize(
    ("who", "mask"),
    [
        (EVERYONE, READ),
        (USERS, READ),
        (AUTH_USERS, 0x00010000 | 0x0002),  # DELETE|WRITE_DATA
        (OTHER, 0x80000000),
        (OTHER, 0x10000000),
        (USERS, 0x00040000),
        (USERS, 0x00080000),
        (EVERYONE, 0x0020),
        (USERS, 0x0004),
    ],
)
def test_another_account_with_any_read_write_run_or_control_right_is_named(who, mask):
    aces = W.parse_acl(acl(ace(0, 0, FA, ME), ace(0, 0, mask, who)))
    assert W.others_with_access(aces, ME, {ME}) == [who]


def test_harmless_rights_inherit_only_entries_and_deny_entries_are_not_access():
    # READ_CONTROL | READ_ATTRIBUTES | SYNCHRONIZE: what "List folder" style grants leave
    harmless = 0x00020000 | 0x0080 | 0x00100000
    aces = W.parse_acl(
        acl(
            ace(0, 0, FA, ME),
            ace(0, 0, harmless, EVERYONE),
            ace(0, W.INHERIT_ONLY_ACE | 0x03, FA, USERS),
            ace(1, 0, FA, OTHER),
        )
    )
    assert W.others_with_access(aces, ME, {ME}) == []


def test_a_null_dacl_and_an_unreadable_sid_are_refused():
    assert W.others_with_access(None, ME, {ME}) == ["Everyone (the file has no DACL)"]
    assert W.others_with_access([W.Ace(0, 0, READ, None)], ME, {ME}) == ["an unreadable SID"]


def test_owner_only_sddl():
    assert W.owner_only_sddl(ME) == f"O:{ME}D:P(A;;FA;;;{ME})"
    assert W.owner_only_sddl(ME, directory=True) == f"O:{ME}D:P(A;OICI;FA;;;{ME})"
    for bad in ("", "D:(A;;FA;;;WD)", "S-1-5-21-1)(A;;FA;;;WD"):
        with pytest.raises(ValueError):
            W.owner_only_sddl(bad)


@pytest.mark.skipif(os.name == "nt", reason="POSIX branch; Windows: tests/test_windows_only.py")
def test_posix_private_file_and_dir_are_mode_0600_and_0700(tmp_path):
    old = os.umask(0)
    try:
        d = tmp_path / "d"
        W.create_private_dir(d)
        fd = W.create_private_file(d / "f")
        os.close(fd)
    finally:
        os.umask(old)
    assert stat.S_IMODE(d.stat().st_mode) == 0o700
    assert stat.S_IMODE((d / "f").stat().st_mode) == 0o600
    with pytest.raises(FileExistsError):
        W.create_private_file(d / "f")
    with pytest.raises(FileExistsError):
        W.create_private_dir(d)
    (d / "link").symlink_to(d / "elsewhere")
    with pytest.raises(FileExistsError):  # a planted link is never written through
        W.create_private_file(d / "link")
    assert not (d / "elsewhere").exists()


@pytest.mark.parametrize("mask", [2, 4, 0x40, 0x10000, 0x40000, 0x80000, 0x10000000, 0x40000000])
def test_token_directory_rejects_grants_to_modify_entries(monkeypatch, tmp_path, mask):
    monkeypatch.setattr(W, "user_sids", lambda: {ME})
    monkeypatch.setattr(W, "path_security", lambda p: (ME, [W.Ace(0, 0x10, mask, OTHER)]))
    with pytest.raises(PermissionError, match="replace the token file"):
        W.check_token_directory(tmp_path)


@pytest.mark.parametrize("owner,aces", [(OTHER, []), (None, []), (ME, None),
                                        (ME, [W.Ace(0, 0, FA, None)])])
def test_token_directory_requires_trusted_owner_and_dacl(monkeypatch, tmp_path, owner, aces):
    monkeypatch.setattr(W, "user_sids", lambda: {ME})
    monkeypatch.setattr(W, "path_security", lambda p: (owner, aces))
    with pytest.raises(PermissionError):
        W.check_token_directory(tmp_path)


@pytest.mark.parametrize("owner", [ME, W.SYSTEM, W.ADMINISTRATORS])
def test_token_directory_allows_readers_and_trusted_writers(monkeypatch, tmp_path, owner):
    aces = [W.Ace(0, 0, FA, sid) for sid in (ME, W.SYSTEM, W.ADMINISTRATORS, W.OWNER_RIGHTS)]
    aces.extend([W.Ace(0, 0, READ | 0x20, USERS), W.Ace(0, 8, FA, OTHER), W.Ace(1, 0, FA, None)])
    monkeypatch.setattr(W, "user_sids", lambda: {ME})
    monkeypatch.setattr(W, "path_security", lambda p: (owner, aces))
    W.check_token_directory(tmp_path)
