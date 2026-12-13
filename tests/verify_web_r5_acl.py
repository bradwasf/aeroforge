"""Independent re-check of RW9 (round 5): the ACL-aware UI tree check at 876f21e.

Expectations F1-F3 are in ``validation/reports/web-verification.md`` §12.1, written and
committed before these tests ran. macOS tests use real ACLs: ``chmod +a`` for named principals,
and the libc ACL API (``acl_set_link_np``) where ``chmod`` cannot express the entry (an unknown
UUID, every permission bit one at a time, inheritance flags). Linux behaviour is checked with
real kernel ACLs in a throw-away container (opt-in, ``AEROFORGE_VERIFY_DOCKER=1``) and, on every
host, on the exact xattr bytes that kernel stored (captured in that run; see §12.2).
"""

from __future__ import annotations

import ctypes
import ctypes.util
import errno
import os
import re
import shutil
import subprocess
import sys
import threading
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from aeroforge.server import uitree
from aeroforge.server.app import create_app
from aeroforge.server.cli import _pin_default
from aeroforge.server.uitree import EVERYONE, UnsafeUiDirError, code_writers, pin_ui_dir
from aeroforge.service import AeroForgeService

ROOT = Path(__file__).resolve().parents[1]
MACOS = sys.platform == "darwin"
macos_only = pytest.mark.skipif(not MACOS, reason="macOS extended ACLs")
TOK = "v" * 43
PORT = 47881  # names nothing; no test here binds a port
# Windows has no os.getuid; os.stat reports st_uid 0 for every file there, so 0 is the owner
# of the files a test creates (the platform-independent Linux-parser tests run there too)
ME = ("uid", os.getuid() if hasattr(os, "getuid") else 0)


# =========================================================================================
# helpers
# =========================================================================================
@pytest.fixture(autouse=True)
def _strip_acls(tmp_path):
    """ACLs with deny entries can keep pytest from removing tmp_path: strip them afterwards."""
    yield
    if MACOS:
        subprocess.run(["chmod", "-R", "-N", str(tmp_path)], capture_output=True)


def _acl(path: Path, spec: str) -> None:
    subprocess.run(["chmod", "+a", spec, str(path)], check=True)


def _checkout(tmp: Path) -> Path:
    root = tmp / "repo"
    (root / "web" / "dist" / "assets").mkdir(parents=True)
    (root / "pyproject.toml").write_text("[project]\nname='x'\n")
    (root / "web" / "dist" / "index.html").write_text("<p>ORIGINAL</p>")
    (root / "web" / "dist" / "assets" / "app.js").write_text("/* app */")
    for p in (root, root / "web", root / "web" / "dist", root / "web" / "dist" / "assets"):
        os.chmod(p, 0o755)
    for p in (root / "web" / "dist" / "index.html", root / "web" / "dist" / "assets" / "app.js"):
        os.chmod(p, 0o644)
    return root


def _bundle(tmp: Path) -> tuple[Path, Path]:
    """An explicit --ui-dir and a code dir in separate branches (so the code's ancestors are not
    the UI's), both 0755/0644 and owned by the user."""
    ui = tmp / "bundle" / "web"
    code = tmp / "runtime" / "aeroforge"
    (ui / "assets").mkdir(parents=True)
    code.mkdir(parents=True)
    (ui / "index.html").write_text("<p>BUNDLE</p>")
    (ui / "assets" / "app.js").write_text("/* bundle */")
    for p in (tmp / "bundle", ui, ui / "assets", tmp / "runtime", code):
        os.chmod(p, 0o755)
    for p in (ui / "index.html", ui / "assets" / "app.js"):
        os.chmod(p, 0o644)
    return ui, code


def _client(tmp: Path, pinned) -> TestClient:
    app = create_app(AeroForgeService(tmp / "home"), token=TOK, port=PORT, ui_dir=pinned,
                     ui_origins=[])
    return TestClient(app, base_url=f"http://127.0.0.1:{PORT}")


def _refused(ui: Path, code: Path) -> str | None:
    try:
        pin_ui_dir(ui, code_dir=code, full_tree=True)
    except UnsafeUiDirError as e:
        return str(e)
    return None


# --- the libc ACL writer (macOS): entries chmod cannot express -----------------------------
class _AclWriter:
    ALLOW, DENY = 1, 2
    FILE_INHERIT, DIRECTORY_INHERIT, ONLY_INHERIT = 1 << 5, 1 << 6, 1 << 8

    def __init__(self) -> None:
        lib = ctypes.CDLL(ctypes.util.find_library("c"), use_errno=True)
        vp, ip = ctypes.c_void_p, ctypes.c_int
        lib.acl_init.argtypes, lib.acl_init.restype = [ip], vp
        lib.acl_create_entry.argtypes = [ctypes.POINTER(vp), ctypes.POINTER(vp)]
        lib.acl_set_tag_type.argtypes = [vp, ip]
        lib.acl_set_qualifier.argtypes = [vp, ctypes.c_char_p]
        lib.acl_set_permset_mask_np.argtypes = [vp, ctypes.c_uint64]
        lib.acl_get_flagset_np.argtypes = [vp, ctypes.POINTER(vp)]
        lib.acl_add_flag_np.argtypes = [vp, ip]
        lib.acl_set_flagset_np.argtypes = [vp, vp]
        lib.acl_set_link_np.argtypes = [ctypes.c_char_p, ip, vp]
        lib.acl_free.argtypes = [vp]
        self.lib = lib

    @staticmethod
    def user(uid: int) -> uuid.UUID:  # macOS synthesised user UUID
        return uuid.UUID(f"FFFFEEEE-DDDD-CCCC-BBBB-AAAA{uid:08X}")

    @staticmethod
    def group(gid: int) -> uuid.UUID:  # macOS synthesised group UUID (gid 12 = everyone)
        return uuid.UUID(f"ABCDEFAB-CDEF-ABCD-EFAB-CDEF{gid:08X}")

    def set(self, path: Path, entries: list[tuple[int, uuid.UUID, int, tuple[int, ...]]]) -> None:
        lib = self.lib
        acl = ctypes.c_void_p(lib.acl_init(len(entries)))
        assert acl.value
        try:
            for tag, who, mask, flags in entries:
                e = ctypes.c_void_p()
                if (lib.acl_create_entry(ctypes.byref(acl), ctypes.byref(e)) != 0
                        or lib.acl_set_tag_type(e, tag) != 0
                        or lib.acl_set_qualifier(e, who.bytes) != 0
                        or lib.acl_set_permset_mask_np(e, mask) != 0):
                    raise OSError(ctypes.get_errno(), "cannot build the ACL entry")
                if flags:
                    fs = ctypes.c_void_p()
                    assert lib.acl_get_flagset_np(e, ctypes.byref(fs)) == 0
                    for f in flags:
                        assert lib.acl_add_flag_np(fs, f) == 0
                    assert lib.acl_set_flagset_np(e, fs) == 0
            if lib.acl_set_link_np(os.fsencode(path), 0x100, acl) != 0:
                err = ctypes.get_errno()
                raise OSError(err, os.strerror(err), str(path))
        finally:
            lib.acl_free(acl)


# =========================================================================================
# F1: bindings, constants and bit mapping
# =========================================================================================
def _sdk_header(name: str) -> str | None:
    try:
        sdk = subprocess.run(["xcrun", "--show-sdk-path"], capture_output=True, text=True,
                             timeout=30).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None
    p = Path(sdk) / "usr" / "include" / name
    return p.read_text() if sdk and p.is_file() else None


@macos_only
def test_f1_constants_equal_the_sdk_headers():
    acl_h, mbr_h = _sdk_header("sys/acl.h"), _sdk_header("membership.h")
    if acl_h is None or mbr_h is None:
        pytest.skip("no macOS SDK headers on this host (xcrun)")
    bits = {m[0]: 1 << int(m[1]) for m in re.findall(
        r"#define __DARWIN_ACL_(\w+)\s+\(1<<(\d+)\)", acl_h)}
    modifying = ("WRITE_DATA", "DELETE", "APPEND_DATA", "DELETE_CHILD", "WRITE_ATTRIBUTES",
                 "WRITE_EXTATTRIBUTES", "WRITE_SECURITY", "CHANGE_OWNER")
    expect = 0
    for n in modifying:
        expect |= bits[n]
    assert uitree.DARWIN_WRITE_BITS == expect
    # the bits left out only read, execute or synchronise
    left = {n for n, b in bits.items() if b & ~uitree.DARWIN_WRITE_BITS and n.isupper()}
    assert left <= {"READ_DATA", "EXECUTE", "READ_ATTRIBUTES", "READ_EXTATTRIBUTES",
                    "READ_SECURITY", "SYNCHRONIZE", "ENTRY_INHERITED", "ENTRY_FILE_INHERIT",
                    "ENTRY_DIRECTORY_INHERIT", "ENTRY_LIMIT_INHERIT", "ENTRY_ONLY_INHERIT",
                    "FLAG_NO_INHERIT", "FLAG_DEFER_INHERIT"}, left
    assert re.search(r"ACL_TYPE_EXTENDED\s*=\s*0x00000100", acl_h)
    assert re.search(r"#define __DARWIN_ACL_EXTENDED_ALLOW\s+1\b", acl_h)
    assert re.search(r"ACL_FIRST_ENTRY\s*=\s*0,", acl_h)
    assert re.search(r"ACL_NEXT_ENTRY\s*=\s*-1,", acl_h)
    assert re.search(r"typedef u_int64_t\s+acl_permset_mask_t;", acl_h)
    assert re.search(r"#define ID_TYPE_UID\s+0\b", mbr_h)
    assert re.search(r"#define ID_TYPE_GID\s+1\b", mbr_h)
    assert uitree._DARWIN_ACL_TYPE_EXTENDED == 0x100 and uitree._DARWIN_ACL_EXTENDED_ALLOW == 1
    assert (uitree._DARWIN_ID_TYPE_UID, uitree._DARWIN_ID_TYPE_GID) == (0, 1)


@macos_only
def test_f1_every_bit_the_kernel_accepts_is_classified_like_the_header(tmp_path):
    """Sweep all 64 permission bits through the kernel: those it accepts are exactly the
    header's 14 rights, and a grant to everyone makes everyone a writer iff the bit modifies."""
    w = _AclWriter()
    f = tmp_path / "f"
    f.write_text("x")
    settable, writers_for = [], {}
    for b in range(64):
        try:
            w.set(f, [(w.ALLOW, w.group(12), 1 << b, ())])
        except (OSError, AssertionError):
            continue
        settable.append(b)
        writers_for[b] = uitree._acl_writers(f)
    assert settable == [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 20], settable
    for b in settable:
        modifies = bool((1 << b) & uitree.DARWIN_WRITE_BITS)
        assert writers_for[b] == (frozenset({EVERYONE}) if modifies else frozenset()), b
    assert {b for b in settable if (1 << b) & uitree.DARWIN_WRITE_BITS} == \
        {2, 4, 5, 6, 8, 10, 12, 13}


@macos_only
def test_f1_unknown_uuid_is_an_unresolved_principal_and_refused(tmp_path):
    """membership.h says a UID is always returned; on this macOS an unknown UUID gives an
    error (and 0 in the out parameter, i.e. root if the result were not checked)."""
    lib = ctypes.CDLL(ctypes.util.find_library("c"), use_errno=True)
    lib.mbr_uuid_to_id.argtypes = [ctypes.c_char_p, ctypes.POINTER(ctypes.c_uint32),
                                   ctypes.POINTER(ctypes.c_int)]
    unknown = uuid.UUID("12345678-1234-1234-1234-123456789abc")
    ident, kind = ctypes.c_uint32(0), ctypes.c_int(0)
    rc = lib.mbr_uuid_to_id(unknown.bytes, ctypes.byref(ident), ctypes.byref(kind))
    # an error, and the out parameters untouched: zero-initialised (as in uitree) they read as
    # ("uid", 0) = root, so ignoring the return code would trust the entry
    assert rc == errno.ENOENT and (ident.value, kind.value) == (0, 0), (rc, ident, kind)

    ui, code = _bundle(tmp_path)
    w = _AclWriter()
    w.set(ui / "assets" / "app.js", [(w.ALLOW, unknown, 1 << 2, ())])
    assert uitree._acl_writers(ui / "assets" / "app.js") == \
        frozenset({("unknown", unknown.hex)})
    why = _refused(ui, code)
    assert why and "an unresolved principal" in why, why


@macos_only
def test_f1_synthesised_root_and_me_are_accepted_other_uids_refused(tmp_path):
    ui, code = _bundle(tmp_path)
    w = _AclWriter()
    app = ui / "assets" / "app.js"
    w.set(app, [(w.ALLOW, w.user(os.getuid()), 1 << 2, ()), (w.ALLOW, w.user(0), 1 << 2, ())])
    assert _refused(ui, code) is None
    w.set(app, [(w.ALLOW, w.user(4242), 1 << 5, ())])
    assert "uid 4242" in (_refused(ui, code) or "")


class _CountingLib:
    """Forwards to the real libc, counts ACL objects handed out and freed, and can make one
    call fail (fault injection for the error paths)."""

    def __init__(self, real, fail: str | None = None, err: int = errno.EIO) -> None:
        self._real, self.fail, self.err = real, fail, err
        self.allocated = self.freed = 0

    def __getattr__(self, name):
        return getattr(self._real, name)

    def _fails(self, name: str) -> bool:
        if self.fail == name:
            ctypes.set_errno(self.err)
            return True
        return False

    def acl_get_link_np(self, path, kind):
        if self._fails("acl_get_link_np"):
            return None
        r = self._real.acl_get_link_np(path, kind)
        self.allocated += bool(r)
        return r

    acl_get_file = acl_get_link_np

    def acl_get_qualifier(self, entry):
        if self._fails("acl_get_qualifier"):
            return None
        r = self._real.acl_get_qualifier(entry)
        self.allocated += bool(r)
        return r

    def acl_get_tag_type(self, entry, out):
        return -1 if self._fails("acl_get_tag_type") else self._real.acl_get_tag_type(entry, out)

    def acl_get_permset_mask_np(self, entry, out):
        if self._fails("acl_get_permset_mask_np"):
            return -1
        return self._real.acl_get_permset_mask_np(entry, out)

    def mbr_uuid_to_id(self, q, ident, kind):
        return errno.ENOENT if self._fails("mbr_uuid_to_id") else \
            self._real.mbr_uuid_to_id(q, ident, kind)

    def acl_free(self, p):
        self.freed += 1
        return self._real.acl_free(p)


@pytest.fixture
def counting(monkeypatch):
    uitree._acl_writers(Path("/"))  # build the real bindings once
    real = uitree._darwin_acl.lib

    def make(fail: str | None = None, err: int = errno.EIO) -> _CountingLib:
        c = _CountingLib(real, fail, err)
        monkeypatch.setattr(uitree._darwin_acl, "lib", c)
        return c

    return make


def _acl_file(tmp: Path) -> Path:
    f = tmp / "acl-file"
    f.write_text("x")
    _acl(f, "everyone allow write")
    _acl(f, "everyone deny delete")
    _acl(f, "user:nobody allow read")
    return f


@macos_only
@pytest.mark.parametrize("fail", [None, "acl_get_tag_type", "acl_get_permset_mask_np",
                                  "acl_get_qualifier", "mbr_uuid_to_id"])
def test_f1_acl_free_on_every_path(tmp_path, counting, fail):
    f = _acl_file(tmp_path)
    c = counting(fail)
    try:
        got = uitree._acl_writers(f)
    except OSError:
        got = None
    assert c.allocated == c.freed and c.allocated >= 1, (c.allocated, c.freed)
    if fail in ("acl_get_tag_type", "acl_get_permset_mask_np"):
        assert got is None  # an entry that cannot be read fails closed
    elif fail == "acl_get_qualifier":
        assert got == frozenset({("unknown", "no qualifier")})
    elif fail == "mbr_uuid_to_id":
        assert got is not None and all(p[0] == "unknown" for p in got)
    else:
        assert got == frozenset({EVERYONE})


@macos_only
@pytest.mark.parametrize("err", [errno.EACCES, errno.EIO, errno.ENOTSUP, errno.EINVAL])
def test_f2_an_acl_that_cannot_be_read_fails_closed_everywhere(tmp_path, counting, err):
    ui, code = _bundle(tmp_path)
    pinned = pin_ui_dir(ui, code_dir=code)
    c = _client(tmp_path, pinned)
    assert c.get("/assets/app.js").status_code == 200
    counting("acl_get_link_np", err)
    assert "cannot be checked" in (_refused(ui, code) or "")
    assert c.get("/assets/app.js").status_code == 503
    assert uitree.dry_run_ui_dir(ui, code_dir=code) != []
    # in code_writers an unreadable ACL only narrows the set (mode bits only)
    assert code_writers(code) == frozenset(
        p for d in (code.resolve(), *code.resolve().parents)
        for p in uitree._mode_writers(d, os.lstat(d), sticky_protects=True))


@macos_only
def test_f1_no_memory_growth_over_many_reads(tmp_path):
    """10^4 reads of a 3-entry ACL. A leaked acl_t (several KiB each on macOS) or qualifier
    would grow the RSS by tens of MiB; the bound (8 MiB) is far below that and far above the
    allocator's noise."""
    import psutil

    f = _acl_file(tmp_path)
    proc = psutil.Process()
    for _ in range(500):
        uitree._acl_writers(f)
    before = proc.memory_info().rss
    for _ in range(10_000):
        uitree._acl_writers(f)
    grew = proc.memory_info().rss - before
    assert grew < 8 * 2**20, grew


# =========================================================================================
# F2: attacks with real ACLs (chmod +a)
# =========================================================================================
@macos_only
@pytest.mark.parametrize("group", ["staff", "admin"])
def test_f2_a_group_i_belong_to_is_refused_unless_it_writes_the_code(tmp_path, group):
    """I am a member of staff and admin, but so are others: a grant to the group lets them
    write the UI. It is accepted only when that group can already modify the code."""
    import grp

    gid = grp.getgrnam(group).gr_gid
    assert gid in os.getgroups()
    ui, code = _bundle(tmp_path)
    _acl(ui / "assets" / "app.js", f"group:{group} allow write,append")
    why = _refused(ui, code)
    assert why and f"gid {gid}" in why, why
    # now let that group write the code: it joins code_writers and the UI grant is accepted
    os.chown(code, -1, gid)
    os.chmod(code, 0o775)
    assert ("gid", gid) in code_writers(code)
    assert _refused(ui, code) is None


@macos_only
def test_f2_named_users(tmp_path):
    ui, code = _bundle(tmp_path)
    app = ui / "assets" / "app.js"
    me = subprocess.run(["id", "-un"], capture_output=True, text=True, check=True).stdout.strip()
    _acl(app, f"user:{me} allow write")
    _acl(app, "user:root allow write")
    assert _refused(ui, code) is None
    _acl(app, "user:nobody allow append")
    assert "uid -2" in (_refused(ui, code) or "") or "uid 4294967294" in (_refused(ui, code) or "")


@macos_only
def test_f2_everyone_entry_on_the_default_checkout(tmp_path):
    root = _checkout(tmp_path)
    dist = root / "web" / "dist"
    _acl(dist / "index.html", "everyone allow writeattr")
    _d, pinned, why = _pin_default(root)
    assert pinned is None and "everyone" in why, why
    subprocess.run(["chmod", "-N", str(dist / "index.html")], check=True)
    _d, pinned, why = _pin_default(root)
    assert pinned is not None, why
    c = _client(tmp_path, pinned)
    assert c.get("/").status_code == 200
    _acl(dist / "index.html", "everyone allow chown")
    assert c.get("/").status_code == 403
    assert c.get("/index.html").status_code == 403


@macos_only
def test_f2_deny_entries_and_read_only_grants_are_not_writers(tmp_path):
    ui, code = _bundle(tmp_path)
    app = ui / "assets" / "app.js"
    _acl(app, "everyone deny write,append,delete,writesecurity,chown")
    _acl(app, "group:staff allow read,readattr,readextattr,readsecurity,execute")
    assert _refused(ui, code) is None
    # an allow after a deny still counts (conservative: evaluation order is not modelled)
    _acl(app, "everyone allow write")
    assert "everyone" in (_refused(ui, code) or "")


@macos_only
def test_f2_only_inherit_entries_count_and_inheritance_is_caught_per_request(tmp_path):
    ui, code = _bundle(tmp_path)
    w = _AclWriter()
    # grants nothing on ui itself, only on what is created below it: counted (conservative)
    w.set(ui, [(w.ALLOW, w.group(12), 1 << 2, (w.FILE_INHERIT, w.ONLY_INHERIT))])
    assert "everyone" in (_refused(ui, code) or "")
    subprocess.run(["chmod", "-N", str(ui)], check=True)
    pinned = pin_ui_dir(ui, code_dir=code)
    c = _client(tmp_path, pinned)
    assert c.get("/assets/app.js").status_code == 200
    # an inheritable grant on assets/, then a rebuild writes a new file that inherits it
    w.set(ui / "assets", [(w.ALLOW, w.group(12), 1 << 2, (w.FILE_INHERIT, w.ONLY_INHERIT))])
    assert c.get("/assets/app.js").status_code == 403  # the directory itself is refused
    subprocess.run(["chmod", "-N", str(ui / "assets")], check=True)
    assert c.get("/assets/app.js").status_code == 200
    _acl(ui, "everyone allow add_file,file_inherit,directory_inherit,only_inherit")
    subprocess.run(["chmod", "-N", str(ui)], check=True)
    (ui / "assets" / "app.js").unlink()
    w.set(ui / "assets", [(w.ALLOW, w.group(12), 1 << 2, (w.FILE_INHERIT, w.ONLY_INHERIT))])
    (ui / "assets" / "app.js").write_text("/* rebuilt */")
    subprocess.run(["chmod", "-N", str(ui / "assets")], check=True)  # parent clean again
    ls = subprocess.run(["ls", "-le", str(ui / "assets" / "app.js")], capture_output=True,
                        text=True).stdout
    assert "inherited allow write" in ls, ls
    assert c.get("/assets/app.js").status_code == 403


@macos_only
@pytest.mark.parametrize("right", ["add_file", "add_subdirectory", "delete_child", "delete"])
def test_f2_ancestor_acls_are_refused_sticky_or_not(tmp_path, right):
    ui, code = _bundle(tmp_path)
    bundle = ui.parent
    _acl(bundle, f"group:staff allow {right}")
    assert "gid 20" in (_refused(ui, code) or "")
    os.chmod(bundle, 0o1755)  # a sticky bit exempts mode writers, never ACL writers
    assert "gid 20" in (_refused(ui, code) or "")


@macos_only
def test_f2_real_unreadable_acl_fails_closed(tmp_path):
    """'everyone deny readsecurity' also denies the owner the ACL read (EACCES) on this macOS:
    a real unreadable ACL, no fault injection."""
    ui, code = _bundle(tmp_path)
    pinned = pin_ui_dir(ui, code_dir=code)
    c = _client(tmp_path, pinned)
    app = ui / "assets" / "app.js"
    _acl(app, "everyone deny readsecurity")
    with pytest.raises(PermissionError):
        uitree._acl_writers(app)
    assert "cannot be checked" in (_refused(ui, code) or "")
    # Fact: on this macOS the deny also makes stat(2) fail with EACCES, so Starlette's own
    # lookup answers 401 before PinnedUiDir.check runs (fault-injected EACCES in the ACL read
    # alone gives 503, test_f2_an_acl_that_cannot_be_read_fails_closed_everywhere). Never 200.
    with pytest.raises(PermissionError):
        os.stat(app)
    # O17 retarget (implementer, web-verification.md §13): a PermissionError in Starlette's own lookup is now
    # the documented 503 (was: Starlette's 401). Never 200 either way.
    assert c.get("/assets/app.js").status_code == 503
    assert any("cannot be checked" in p for p in uitree.dry_run_ui_dir(ui, code_dir=code))
    # on the code side: lstat itself fails (EACCES) on this macOS, so code_writers skips the
    # component as if it did not exist. That only narrows the set (safe), and does not crash.
    before = code_writers(code)
    _acl(code, "everyone deny readsecurity")
    with pytest.raises(PermissionError):
        os.lstat(code)
    assert code_writers(code) == before


@macos_only
def test_f2_acl_toggled_during_requests_never_serves_a_500(tmp_path):
    """Check-then-open race: a thread adds and removes an 'everyone allow write' entry while
    requests run. Each answer is 200 or 403; nothing crashes. (Only principals who can already
    change the ACL, i.e. writers, can do this: §12.3.)"""
    ui, code = _bundle(tmp_path)
    c = _client(tmp_path, pin_ui_dir(ui, code_dir=code))
    app = ui / "assets" / "app.js"
    stop = threading.Event()

    def toggle() -> None:
        while not stop.is_set():
            subprocess.run(["chmod", "+a", "everyone allow write", str(app)], check=False)
            subprocess.run(["chmod", "-N", str(app)], check=False)

    t = threading.Thread(target=toggle, daemon=True)
    t.start()
    try:
        codes = [c.get("/assets/app.js").status_code for _ in range(300)]
    finally:
        stop.set()
        t.join(10)
    assert set(codes) <= {200, 403}, set(codes)
    assert 403 in codes  # the toggle was observed at least once


# =========================================================================================
# F3: Linux — the bytes a real kernel stored (python:3.13-slim container, §12.2)
# =========================================================================================
_KERNEL_BLOBS = {
    # named user 2000 rw-, mask rw-: the kernel lets uid 2000 write (checked by writing)
    "user_rw": ("0200000001000600ffffffff02000600d007000004000400ffffffff10000600ffffffff"
                "20000400ffffffff", {("uid", 2000)}),
    # owning group rw- (a code writer) and named user 2000 rw-: mode 0664 only shows the group
    "hide": ("0200000001000600ffffffff02000600d007000004000600ffffffff10000600ffffffff"
             "20000400ffffffff", {("uid", 2000)}),
    # named group 3000 rw-
    "group_rw": ("0200000001000600ffffffff04000400ffffffff08000600b80b000010000600ffffffff"
                 "20000400ffffffff", {("gid", 3000)}),
    # named user 2000 rw- under mask r--: the kernel refuses the write
    "mask_r": ("0200000001000600ffffffff02000600d007000004000400ffffffff10000400ffffffff"
               "20000400ffffffff", set()),
    # a file created under a default ACL (user 2000 rwx): mask rw- from the create mode
    "inherited_by_new_file": ("0200000001000600ffffffff02000700d007000004000500ffffffff"
                              "10000600ffffffff20000400ffffffff", {("uid", 2000)}),
}


@pytest.mark.parametrize("name", sorted(_KERNEL_BLOBS))
def test_f3_linux_parser_on_kernel_stored_xattrs(name):
    blob, expect = _KERNEL_BLOBS[name]
    assert uitree.linux_acl_writers(bytes.fromhex(blob)) == frozenset(expect)


@pytest.mark.skipif(os.name == "nt", reason="uitree._check runs its owner, mode and ACL rules only on POSIX (uitree.POSIX): on Windows there are no mode or owner bits and the check is skipped by design")
def test_f3_linux_default_acls_are_not_read(monkeypatch, tmp_path):
    """Fact (Info, §12.3): only system.posix_acl_access is read. A default ACL on a directory
    (which every file created in it inherits) passes the start-up check and the dry run; the
    files a rebuild creates then get 403 (shown with real kernel ACLs in the container run)."""
    asked: list[str] = []

    def getxattr(path, attr, *, follow_symlinks=True):
        asked.append(attr)
        raise OSError(61, "no data")  # Linux ENODATA (the code tests the Linux number)

    monkeypatch.setattr(uitree.sys, "platform", "linux")
    monkeypatch.setattr(uitree.os, "getxattr", getxattr, raising=False)
    d = tmp_path / "d"
    d.mkdir()
    assert uitree._acl_writers(d) == frozenset()
    assert asked == ["system.posix_acl_access"]
    # O9 retarget (implementer, web-verification.md §13): a directory's default ACL is now read too (was: only
    # the access ACL), and judged like the files it would create.
    asked.clear()
    uitree._check(d, (frozenset({ME}), False))
    assert asked == ["system.posix_acl_access", "system.posix_acl_default"]


@pytest.mark.skipif(os.environ.get("AEROFORGE_VERIFY_DOCKER") != "1",
                    reason="opt-in: runs a throw-away python:3.13-slim container "
                    "(AEROFORGE_VERIFY_DOCKER=1); results recorded in §12.2")
def test_f3_linux_real_acls_in_a_container(tmp_path):
    docker = shutil.which("docker")
    assert docker
    src = tmp_path / "src"
    src.mkdir()
    shutil.copy(ROOT / "python" / "aeroforge" / "server" / "uitree.py", src / "uitree.py")
    (src / "check.py").write_text(_LINUX_SCRIPT)
    name = f"af-r5-acl-{os.getpid()}"
    r = subprocess.run([docker, "run", "--rm", "--name", name, "--network", "none",
                        "-v", f"{src}:/src:ro", "python:3.13-slim", "sh", "-c",
                        "mkdir -p /w/x && python3 -I /src/check.py /w/x"],
                       capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, r.stderr[-2000:]
    import json

    res = json.loads(r.stdout.split("RESULTS ", 1)[1])
    assert res["u_rw.kernel_lets_2000_write"] is True and res["u_rw.pin"].startswith("refused")
    assert res["u_mask_r.kernel_lets_2000_write"] is False and res["u_mask_r.pin"] == "pass"
    assert res["g_rw.pin"].startswith("refused") and res["g_codewriter.pin"] == "pass"
    assert res["hide.kernel_lets_2000_write"] is True
    assert "('gid', 3000)" in res["hide.mode_writers"]  # mode alone would accept it
    assert "access control list that lets uid 2000" in res["hide.pin"]
    assert res["hide.request"].startswith("403")
    assert res["anc.pin"].startswith("refused")
    assert "access control list that lets uid 2000" in res["anc_sticky.pin"]
    # O9 retarget (implementer, web-verification.md §13): the default ACL is refused at start-up and in the
    # dry run, consistently with the 403 its rebuilt files get (was: "pass" and []).
    assert res["dflt.pin"].startswith("refused") and "default access control list" in \
        res["dflt.pin"]
    assert res["dflt.dry_run"] and "default access control list" in res["dflt.dry_run"][0]
    assert "default access control list" in str(res["dflt.after_rebuild"])
    assert res["dflt.kernel_lets_2000_write_rebuilt"] is True
    assert res["late"] == ["served", res["late"][1], res["late"][2], "served"]
    assert res["late"][1].startswith("403") and res["late"][2].startswith("403")


_LINUX_SCRIPT = (Path(__file__).with_name("verify_web_r5_linux_acl.txt").read_text()
                 if Path(__file__).with_name("verify_web_r5_linux_acl.txt").is_file() else "")
