"""Independent re-check of RW7-RW8 (round 4), in-process part.

Expectations E1-E9 are in ``validation/reports/web-verification.md`` §10.1, written and committed
before these tests ran. A confirmed defect is a strict xfail named with its ``RW`` id. No test
here binds a port; ``PORT`` only names files.
"""

from __future__ import annotations

import os
import re
import stat
import subprocess
import sys
import unicodedata
from pathlib import Path
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

from aeroforge.server import security, uitree
from aeroforge.server.app import create_app
from aeroforge.server.cli import _pin_default, default_ui_dir
from aeroforge.server.security import (
    launch_link_file,
    launch_origin_file,
    launch_url,
    mint_launch_code,
    remove_token_file,
    token_file,
    write_launch_origin,
    write_token_file,
)
from aeroforge.server.uitree import UnsafeUiDirError, pin_ui_dir
from aeroforge.service import AeroForgeService

ROOT = Path(__file__).resolve().parents[1]
POSIX = os.name != "nt"
MACOS = sys.platform == "darwin"
posix_only = pytest.mark.skipif(not POSIX, reason="POSIX permission bits (no Windows host here)")
macos_only = pytest.mark.skipif(not MACOS, reason="macOS extended ACLs (chmod +a)")
TOK_A = "r" * 43
TOK_B = "s" * 43
PORT = 47801  # names files only; nothing binds it


# =========================================================================================
# helpers
# =========================================================================================
def _checkout(tmp: Path) -> Path:
    root = tmp / "repo"
    (root / "web" / "dist" / "assets").mkdir(parents=True)
    (root / "pyproject.toml").write_text("[project]\nname='x'\n")
    (root / "web" / "dist" / "index.html").write_text("<p>ORIGINAL</p>")
    (root / "web" / "dist" / "assets" / "app.js").write_text("/* app */")
    for p, m in ((root, 0o755), (root / "web", 0o755), (root / "web" / "dist", 0o755),
                 (root / "web" / "dist" / "assets", 0o755),
                 (root / "web" / "dist" / "index.html", 0o644),
                 (root / "web" / "dist" / "assets" / "app.js", 0o644)):
        os.chmod(p, m)
    return root


def _explicit(tmp: Path) -> Path:
    dist = tmp / "bundle" / "web"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<p>BUNDLE</p>")
    (dist / "assets" / "app.js").write_text("/* bundle */")
    for p, m in ((tmp / "bundle", 0o755), (dist, 0o755), (dist / "assets", 0o755),
                 (dist / "index.html", 0o644), (dist / "assets" / "app.js", 0o644)):
        os.chmod(p, m)
    return dist


def _client(tmp: Path, pinned, port: int = PORT) -> TestClient:
    app = create_app(AeroForgeService(tmp / "home"), token=TOK_A, port=port, ui_dir=pinned,
                     ui_origins=[])
    return TestClient(app, base_url=f"http://127.0.0.1:{port}")


def _acl(path: Path, ace: str) -> None:
    r = subprocess.run(["chmod", "+a", ace, str(path)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    listing = subprocess.run(["ls", "-led", str(path)], capture_output=True, text=True).stdout
    assert "allow" in listing, listing  # the ACE is really there; the mode bits are unchanged


# =========================================================================================
# E5 (v) — RW9: macOS extended ACLs are invisible to the mode-bit check
# =========================================================================================
@macos_only
def test_e5_fact_an_acl_grants_write_without_changing_the_mode(tmp_path):
    root = _checkout(tmp_path)
    js = root / "web" / "dist" / "assets" / "app.js"
    _acl(js, "everyone allow write,append")
    assert stat.S_IMODE(js.stat().st_mode) == 0o644  # mode bits still say "owner-only write"


@macos_only
@pytest.mark.xfail(strict=True, reason="RW9: uitree._problem checks only st_mode bits; a macOS "
                   "ACL entry 'everyone allow write' on a script in web/dist lets every local "
                   "user rewrite the page that receives the launch code, and start-up accepts it")
def test_e5_rw9_an_acl_writable_script_is_refused_at_start_up(tmp_path):
    root = _checkout(tmp_path)
    _acl(root / "web" / "dist" / "assets" / "app.js", "everyone allow write,append")
    assert default_ui_dir(root) is None


@macos_only
@pytest.mark.xfail(strict=True, reason="RW9: the per-request re-check (PinnedUiDir.check) reads "
                   "only mode bits, so a file made writable by others through an ACL after "
                   "start-up is still served (200), not refused (403)")
def test_e5_rw9_an_acl_added_after_start_up_gets_403(tmp_path):
    root = _checkout(tmp_path)
    _dist, pinned, why = _pin_default(root)
    assert pinned is not None, why
    c = _client(tmp_path, pinned)
    assert c.get("/assets/app.js").status_code == 200
    _acl(root / "web" / "dist" / "assets" / "app.js", "everyone allow write,append")
    assert c.get("/assets/app.js").status_code == 403


@macos_only
@pytest.mark.xfail(strict=True, reason="RW9: an inheritable ACL on web/dist ('everyone allow "
                   "write,append,file_inherit') makes every file the next build writes "
                   "writable by every user; the check accepts the rebuilt tree")
def test_e5_rw9_an_inherited_acl_is_refused(tmp_path):
    root = _checkout(tmp_path)
    dist = root / "web" / "dist"
    _acl(dist, "everyone allow write,append,file_inherit")
    (dist / "chunk.js").write_text("/* chunk */")  # as a rebuild would write it
    listing = subprocess.run(["ls", "-le", str(dist / "chunk.js")],
                             capture_output=True, text=True).stdout
    assert "everyone inherited allow write" in listing, listing
    assert default_ui_dir(root) is None


@macos_only
def test_e5_directory_acls_alone_only_deny_service(tmp_path):
    """An ACL that lets others add or delete entries in dist (not write files) is caught: a
    planted file belongs to the other user (owner check, 403) and a swapped dist is a new
    inode (503). Played here by the user, who can do the same operations."""
    root = _checkout(tmp_path)
    dist, pinned, why = _pin_default(root)
    assert pinned is not None, why
    _acl(dist, "everyone allow add_file,delete_child")
    c = _client(tmp_path, pinned)
    assert c.get("/").status_code == 200  # ACL on a directory: still served (no write to files)
    # c6160f8 retarget (verifier, §10): the test seam is now _meta(path, st) -> (uid, gid, mode)
    real_meta = uitree._meta
    planted = dist / "assets" / "app.js"
    try:
        uitree._meta = lambda p, st: ((4242, *real_meta(p, st)[1:]) if Path(p) == planted
                                      else real_meta(p, st))
        assert c.get("/assets/app.js").status_code == 403
    finally:
        uitree._meta = real_meta


# =========================================================================================
# E5 (ii) — hardlinks
# =========================================================================================
@posix_only
def test_e5_hardlink_to_a_safe_file_outside_is_served_by_inode_rules(tmp_path):
    """A hardlink is the same inode: owner and mode are per inode, so the check judges the
    content's real protection. Planting one needs write on a strict directory (the user)."""
    root = _checkout(tmp_path)
    outside = tmp_path / "outside.js"
    outside.write_text("/* outside, user-owned 0644 */")
    os.chmod(outside, 0o644)
    os.link(outside, root / "web" / "dist" / "assets" / "linked.js")
    _dist, pinned, why = _pin_default(root)
    assert pinned is not None, why
    r = _client(tmp_path, pinned).get("/assets/linked.js")
    assert r.status_code == 200 and "outside" in r.text


@posix_only
def test_e5_hardlink_to_a_world_writable_file_is_refused(tmp_path):
    root = _checkout(tmp_path)
    outside = tmp_path / "open.js"
    outside.write_text("/* world-writable */")
    os.chmod(outside, 0o666)
    os.link(outside, root / "web" / "dist" / "assets" / "linked.js")
    assert default_ui_dir(root) is None  # start-up walk sees the inode's mode
    dist = _explicit(tmp_path)
    os.link(outside, dist / "assets" / "linked.js")
    c = _client(tmp_path, pin_ui_dir(dist))  # explicit: no walk, per-request instead
    assert c.get("/assets/linked.js").status_code == 403
    assert c.get("/assets/app.js").status_code == 200


# =========================================================================================
# E5 (iii, iv) — case, Unicode normalisation, `..`
# =========================================================================================
def _case_insensitive(d: Path) -> bool:
    p = d / "CaseProbe"
    p.write_text("x")
    try:
        return (d / "caseprobe").exists()
    finally:
        p.unlink()


@posix_only
def test_e5_case_variants_never_bypass_the_symlink_or_owner_check(tmp_path):
    dist = _explicit(tmp_path)
    (dist / "lnk").symlink_to(dist / "index.html")
    (dist / "Sub").mkdir(mode=0o755)
    (dist / "Sub" / "x.js").write_text("/* x */")
    os.chmod(dist / "Sub" / "x.js", 0o644)
    c = _client(tmp_path, pin_ui_dir(dist))
    for t in ("/lnk", "/LNK", "/Lnk", "/lNk"):
        assert c.get(t).status_code == 404, t
    if _case_insensitive(tmp_path):
        assert c.get("/ASSETS/APP.JS").status_code == 200  # same entry, same checks
        os.chmod(dist / "Sub" / "x.js", 0o666)
        for t in ("/Sub/x.js", "/sub/X.JS", "/SUB/x.js"):
            assert c.get(t).status_code == 403, t


@posix_only
def test_e5_unicode_normalisation_variants_never_bypass_the_checks(tmp_path):
    dist = _explicit(tmp_path)
    nfc = unicodedata.normalize("NFC", "café")
    nfd = unicodedata.normalize("NFD", nfc)
    assert nfc != nfd
    (dist / f"{nfc}.html").symlink_to(dist / "index.html")
    (dist / f"{nfc}-dir").mkdir(mode=0o755)
    (dist / f"{nfc}-dir" / "w.js").write_text("/* w */")
    os.chmod(dist / f"{nfc}-dir" / "w.js", 0o666)
    c = _client(tmp_path, pin_ui_dir(dist))
    for name in (nfc, nfd):
        st = c.get("/" + quote(f"{name}.html")).status_code
        assert st == 404, (name.encode(), st)
        st = c.get("/" + quote(f"{name}-dir/w.js")).status_code
        assert st in (403, 404), (name.encode(), st)  # never 200


def _asgi_get(app, path: str) -> tuple[int, bytes]:
    """GET ``path`` as a raw ASGI scope (an HTTP client would normalise ``//x`` or ``..``)."""
    import asyncio

    msgs: list[dict] = []
    scope = {"type": "http", "method": "GET", "path": path, "raw_path": path.encode(),
             "query_string": b"", "headers": [(b"host", f"127.0.0.1:{PORT}".encode())],
             "http_version": "1.1", "scheme": "http", "server": ("127.0.0.1", PORT),
             "client": ("127.0.0.1", 50000), "root_path": ""}

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(m):
        msgs.append(m)

    asyncio.run(app(scope, receive, send))
    status = next(m["status"] for m in msgs if m["type"] == "http.response.start")
    return status, b"".join(m.get("body", b"") for m in msgs if m["type"] == "http.response.body")


@posix_only
@pytest.mark.parametrize("target", ["/assets/../lnk", "/assets/%2e%2e/lnk", "/x/../lnk",
                                    "/assets/..%2flnk", "/./lnk", "//lnk", "///lnk",
                                    "/assets//../lnk", "//assets/../lnk", "/lnk/",
                                    "/assets/../../secret.txt", "/../secret.txt"])
def test_e5_dotdot_after_resolution_never_reaches_a_symlink(tmp_path, target):
    dist = _explicit(tmp_path)
    outside = tmp_path / "secret.txt"
    outside.write_text("OUTSIDE-SECRET")
    (dist / "lnk").symlink_to(outside)
    app = create_app(AeroForgeService(tmp_path / "home"), token=TOK_A, port=PORT,
                     ui_dir=pin_ui_dir(dist), ui_origins=[])
    status, body = _asgi_get(app, target)
    assert status == 404 and b"OUTSIDE-SECRET" not in body, (target, status)


# =========================================================================================
# E5 (vi) — sticky ancestors
# =========================================================================================
@posix_only
def test_e5_sticky_world_writable_ancestor_allowed_only_above_the_tree(tmp_path):
    shared = tmp_path / "shared"
    shared.mkdir()
    os.chmod(shared, 0o1777)
    dist = _explicit(shared)
    pin_ui_dir(dist)  # explicit: every ancestor is non-strict, sticky allowed
    root = _checkout(shared)
    assert default_ui_dir(root) is not None  # above the checkout root: allowed
    os.chmod(root / "web", 0o1777)  # inside the checkout: strict, sticky does not help
    assert default_ui_dir(root) is None
    os.chmod(root / "web", 0o755)
    os.chmod(dist, 0o1777)  # the served directory itself: strict
    with pytest.raises(UnsafeUiDirError):
        pin_ui_dir(dist)
    os.chmod(shared, 0o777)  # not sticky: refused
    os.chmod(dist, 0o755)
    with pytest.raises(UnsafeUiDirError, match="group- or world-writable"):
        pin_ui_dir(dist)


# =========================================================================================
# E5 (vii) — an explicit --ui-dir with symlinks: no start-up walk, 404 per request
# =========================================================================================
@posix_only
def test_e5_explicit_tree_symlinks_are_404_everywhere_and_never_followed(tmp_path):
    dist = _explicit(tmp_path)
    outside = tmp_path / "secret.txt"
    outside.write_text("OUTSIDE-SECRET")
    (dist / "out.txt").symlink_to(outside)
    (dist / "outdir").symlink_to(tmp_path)
    (dist / "in.js").symlink_to(dist / "assets" / "app.js")
    (dist / "indir").symlink_to(dist / "assets")
    pinned = pin_ui_dir(dist)  # accepted at start-up: no walk
    c = _client(tmp_path, pinned)
    for t in ("/out.txt", "/outdir/secret.txt", "/in.js", "/indir/app.js", "/indir/",
              "/outdir/", "/indir"):
        r = c.get(t, follow_redirects=False)
        assert r.status_code == 404 and "OUTSIDE-SECRET" not in r.text, (t, r.status_code)
    assert c.get("/assets/app.js").status_code == 200
    assert c.get("/").status_code == 200


@posix_only
def test_e5_explicit_tree_with_a_symlinked_index_fails_closed(tmp_path):
    """create_app's index.html check follows the link (starts), but nothing is served."""
    dist = _explicit(tmp_path)
    (dist / "real.html").write_text("<p>REAL</p>")
    os.chmod(dist / "real.html", 0o644)
    (dist / "index.html").unlink()
    (dist / "index.html").symlink_to(dist / "real.html")
    c = _client(tmp_path, pin_ui_dir(dist))
    assert c.get("/").status_code == 404
    assert c.get("/index.html").status_code == 404


@posix_only
def test_e5_symlinked_ui_dir_itself_is_resolved_once_and_pinned(tmp_path):
    dist = _explicit(tmp_path)
    link = tmp_path / "current"
    link.symlink_to(dist)
    c = _client(tmp_path, pin_ui_dir(link))
    assert "BUNDLE" in c.get("/").text
    other = _explicit(tmp_path / "o")
    (other / "index.html").write_text("<p>OTHER</p>")
    link.unlink()
    link.symlink_to(other)
    assert "BUNDLE" in c.get("/").text  # re-pointing the link changes nothing


# =========================================================================================
# E5 (i) — check -> open is not atomic (documented residual; same-user / root only)
# =========================================================================================
@posix_only
def test_e5_fact_check_then_open_by_path_is_not_atomic(tmp_path, monkeypatch):
    """The per-request check and FileResponse's open are separate path walks (no O_NOFOLLOW,
    no openat on a pinned descriptor). A writer of a checked directory that swaps the file in
    between gets its content served. Only the user and root can write those directories
    (the check proves it), except where RW9's ACLs grant others the right."""
    dist = _explicit(tmp_path)
    pinned = pin_ui_dir(dist)
    real_check = uitree.PinnedUiDir.check

    def check_then_swap(self, full_path):
        real_check(self, full_path)
        if str(full_path).endswith("app.js"):
            tmp = dist / "assets" / ".swap"
            tmp.write_text("/* SWAPPED-AFTER-CHECK */")
            os.chmod(tmp, 0o644)
            os.replace(tmp, dist / "assets" / "app.js")

    monkeypatch.setattr(uitree.PinnedUiDir, "check", check_then_swap)
    r = _client(tmp_path, pinned).get("/assets/app.js")
    assert r.status_code == 200 and "SWAPPED-AFTER-CHECK" in r.text


# =========================================================================================
# E5 (viii) — the owner seam cannot be reached from configuration
# =========================================================================================
def test_e5_owner_seam_is_unreachable_from_config_env_or_cli():
    """c6160f8 retarget (verifier, §10): the seam is ``_meta`` and the explicit rule takes a
    ``code_dir`` (tests and ``dry_run_ui_dir`` only); neither is reachable from production."""
    pkg = ROOT / "python" / "aeroforge"
    users = [str(f.relative_to(ROOT)) for f in pkg.rglob("*.py")
             if re.search(r"\b_meta\b|code_dir=", f.read_text())]
    assert users == ["python/aeroforge/server/uitree.py"], users
    src = (pkg / "server" / "uitree.py").read_text()
    assert "environ" not in src and "getenv" not in src
    cli = (pkg / "server" / "cli.py").read_text()
    opts = set(re.findall(r'add_argument\("(--[a-z-]+)"', cli))
    assert opts == {"--port", "--home", "--workers", "--max-body-bytes", "--state-dir",
                    "--ui-origin", "--ui-dir", "--no-serve-ui"}, opts
    assert "pin_ui_dir(args.ui_dir)" in cli  # no code_dir from the CLI
    assert "pin_ui_dir(dist, root=root, full_tree=True)" in cli  # default: the checkout rule


@posix_only
def test_e5_default_tree_never_gets_root_owner_ok(tmp_path):
    """c6160f8 retarget (verifier, §10): the default tree's writer set is the user alone."""
    root = _checkout(tmp_path)
    _, pinned, why = _pin_default(root)
    assert pinned is not None, why
    me = ("uid", os.getuid())
    assert pinned.tree_writers == frozenset({me})
    assert {me, ("uid", 0)} <= pin_ui_dir(_explicit(tmp_path)).tree_writers


# =========================================================================================
# E1 — RW7 (a): cleanup races, played deterministically
# =========================================================================================
def _server_writes(tfile: Path, token: str, origin: str, *, link: bool) -> dict:
    written = {tfile: (write_token_file(tfile, token), token)}
    written[launch_origin_file(tfile)] = (write_launch_origin(tfile, origin), origin)
    if link:
        url = launch_url(origin, mint_launch_code(token))
        lf = launch_link_file(tfile)
        written[lf] = (write_token_file(lf, url), url)
    return written


@posix_only
def test_e1_fact_documented_residual_lstat_to_unlink(tmp_path, monkeypatch):
    """The documented residual, played: B rewrites the origin file between A's final lstat and
    its unlink, and A's unlink removes B's file. Its only effect now is availability:
    `aeroforge ui` refuses (exit 2), it never guesses an origin (RW7 b)."""
    st = tmp_path / "st"
    tfile = token_file(PORT, st)
    origin = f"http://127.0.0.1:{PORT}"
    written_a = _server_writes(tfile, TOK_A, origin, link=False)
    ofile = launch_origin_file(tfile)
    real_lstat = os.lstat
    fired = []

    def lstat_then_b_starts(p, *a, **k):
        r = real_lstat(p, *a, **k)
        if Path(p) == ofile and not fired:
            fired.append(1)
            _server_writes(tfile, TOK_B, origin, link=False)  # B starts in the window
        return r

    monkeypatch.setattr(security.os, "lstat", lstat_then_b_starts)
    remove_token_file(tfile, TOK_A, written_a)
    monkeypatch.setattr(security.os, "lstat", real_lstat)
    assert fired and not ofile.exists()  # B's origin file lost: the documented residual
    assert tfile.read_text().strip() == TOK_B  # B's token file kept (A's stamp differs)

    import webbrowser

    from aeroforge.cli import main

    opened: list[str] = []
    monkeypatch.setattr(webbrowser, "open", lambda u, *a, **k: opened.append(u) or True)
    monkeypatch.delenv("AEROFORGE_AGENT_CONTEXT", raising=False)
    assert main(["ui", "--port", str(PORT), "--state-dir", str(st)]) == 2
    assert not opened and not tfile.with_name(f"open-ui-{PORT}.html").exists()


@posix_only
def test_e1_fact_unstamped_link_file_window_is_wider_than_documented(tmp_path, monkeypatch):
    """Observation O1: a server on a terminal writes no launch-url file, so at shutdown it
    removes one only while its token file still holds its token, a decision taken once at
    the start of the cleanup. If B (output not a terminal) replaces the token, origin and
    link files after that decision and before A reaches the link file, A removes B's link
    file without comparing it to anything. Same user only; the effect is the lost start-up
    link (B's origin and token files survive, so `aeroforge ui` still works)."""
    st = tmp_path / "st"
    tfile = token_file(PORT, st)
    origin = f"http://127.0.0.1:{PORT}"
    written_a = _server_writes(tfile, TOK_A, origin, link=False)  # A: terminal, no link file
    real = security._unlink_if
    calls = []

    def first_call_lets_b_start(path, ours, stamp=None):
        if not calls:
            _server_writes(tfile, TOK_B, origin, link=True)  # B: not a terminal
        calls.append(path.name)
        return real(path, ours, stamp)

    monkeypatch.setattr(security, "_unlink_if", first_call_lets_b_start)
    remove_token_file(tfile, TOK_A, written_a)
    assert tfile.read_text().strip() == TOK_B
    assert launch_origin_file(tfile).exists()
    assert not launch_link_file(tfile).exists()  # B's link file removed by A


@posix_only
def test_e1_cleanup_spares_every_replacement_kind(tmp_path):
    st = tmp_path / "st"
    tfile = token_file(PORT, st)
    origin = f"http://127.0.0.1:{PORT}"
    written = _server_writes(tfile, TOK_A, origin, link=True)
    ofile, lfile = launch_origin_file(tfile), launch_link_file(tfile)
    victim = tmp_path / "victim"
    victim.write_text(origin + "\n")
    # origin: replaced by a symlink to identical content; link: same inode, same length,
    # rewritten in place; token: identical content, new inode
    ofile.unlink()
    ofile.symlink_to(victim)
    url = written[lfile][1]
    with open(lfile, "r+") as fh:
        fh.write(url[:-1] + ("A" if url[-1] != "A" else "B"))
    tfile.unlink()
    write_token_file(tfile, TOK_A)
    remove_token_file(tfile, TOK_A, written)
    assert ofile.is_symlink() and victim.read_text() == origin + "\n"
    assert lfile.exists() and tfile.exists()


@posix_only
def test_e1_cleanup_with_the_written_mtime_but_other_content_is_spared(tmp_path):
    st = tmp_path / "st"
    tfile = token_file(PORT, st)
    origin = f"http://127.0.0.1:{PORT}"
    written = _server_writes(tfile, TOK_A, origin, link=False)
    ofile = launch_origin_file(tfile)
    s = ofile.stat()
    with open(ofile, "r+") as fh:  # same inode and length, other content, mtime restored
        fh.write(origin.replace("127.0.0.1", "127.0.0.2") + "\n")
    os.utime(ofile, ns=(s.st_atime_ns, s.st_mtime_ns))
    remove_token_file(tfile, TOK_A, written)
    assert ofile.exists()


# =========================================================================================
# E1 — the redirect page is removed only when its code is this server's
# =========================================================================================
def _page(tfile: Path) -> Path:
    return tfile.with_name(f"open-ui-{PORT}.html")


def _page_html(url: str) -> str:
    import json

    return ("<!doctype html><meta charset=utf-8><meta name=referrer content=no-referrer>"
            f"<script>location.replace({json.dumps(url)})</script>")


@posix_only
@pytest.mark.parametrize("case,removed", [
    ("own", True),
    ("other_token", False),
    ("junk", False),
    ("truncated", False),
    ("other_first_then_own", False),
    ("own_expired", True),  # expiry is not checked: an expired code of ours is still ours
    ("empty", False),
])
def test_e1_redirect_page_ownership_by_launch_code(tmp_path, case, removed):
    st = tmp_path / "st"
    tfile = token_file(PORT, st)
    write_token_file(tfile, TOK_A)
    o = f"http://127.0.0.1:{PORT}"
    own = launch_url(o, mint_launch_code(TOK_A))
    other = launch_url(o, mint_launch_code(TOK_B))
    html = {
        "own": _page_html(own),
        "other_token": _page_html(other),
        "junk": "<p>#launch=" + "Z" * 75 + "</p>",
        "truncated": _page_html(own[:-1]),
        "other_first_then_own": _page_html(other) + _page_html(own),
        "own_expired": _page_html(launch_url(o, mint_launch_code(TOK_A, now=1_000_000.0))),
        "empty": "",
    }[case]
    page = _page(tfile)
    page.write_text(html)
    remove_token_file(tfile, TOK_A)
    assert page.exists() is not removed, case


@posix_only
def test_e1_redirect_page_symlink_is_neither_followed_nor_removed(tmp_path):
    st = tmp_path / "st"
    tfile = token_file(PORT, st)
    write_token_file(tfile, TOK_A)
    victim = tmp_path / "victim.html"
    victim.write_text(_page_html(launch_url(f"http://127.0.0.1:{PORT}", mint_launch_code(TOK_A))))
    _page(tfile).symlink_to(victim)
    remove_token_file(tfile, TOK_A)
    assert victim.exists() and _page(tfile).is_symlink()


# =========================================================================================
# E2 — RW7 (b): `aeroforge ui` with bad origin files
# =========================================================================================
def _ui(st: Path, monkeypatch) -> tuple[int, list[str]]:
    import webbrowser

    from aeroforge.cli import main

    opened: list[str] = []
    monkeypatch.setattr(webbrowser, "open", lambda u, *a, **k: opened.append(u) or True)
    monkeypatch.delenv("AEROFORGE_AGENT_CONTEXT", raising=False)
    return main(["ui", "--port", str(PORT), "--state-dir", str(st)]), opened


@posix_only
@pytest.mark.parametrize("content", [
    b"", b"\n", b"garbage", b"http://evil.example", b"http://127.0.0.1", b"http://127.0.0.1:0",
    b"http://127.0.0.1:47801/path", b"http://127.0.0.1:47801\nhttp://127.0.0.1:47611",
    b"\xff\xfe\x00bad", b"javascript:alert(1)", b"http://user@127.0.0.1:47801",
    b"http://127.0.0.1:47801" + b"#" * (16 << 20),  # oversize junk (16 MiB)
])
def test_e2_aeroforge_ui_refuses_every_malformed_origin_file(tmp_path, monkeypatch, content):
    st = tmp_path / "st"
    tfile = token_file(PORT, st)
    write_token_file(tfile, TOK_A)
    launch_origin_file(tfile).write_bytes(content)
    code, opened = _ui(st, monkeypatch)
    assert code == 2 and not opened and not _page(tfile).exists(), content[:40]


@posix_only
def test_e2_aeroforge_ui_refuses_a_directory_at_the_origin_path(tmp_path, monkeypatch):
    st = tmp_path / "st"
    tfile = token_file(PORT, st)
    write_token_file(tfile, TOK_A)
    launch_origin_file(tfile).mkdir()
    code, opened = _ui(st, monkeypatch)
    assert code == 2 and not opened


@posix_only
def test_e2_fact_a_symlinked_origin_file_is_followed(tmp_path, monkeypatch):
    """Observation O2: read_launch_origin follows a symlink (read_text). Only a process of the
    same user can plant one in the 0700 state directory, and it must still hold a valid
    loopback origin, so this is not a defect."""
    st = tmp_path / "st"
    tfile = token_file(PORT, st)
    write_token_file(tfile, TOK_A)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.write_text("http://127.0.0.1:47802\n")
    launch_origin_file(tfile).symlink_to(elsewhere)
    code, opened = _ui(st, monkeypatch)
    assert code == 0 and opened
    assert "http://127.0.0.1:47802/#launch=" in _page(tfile).read_text()
    assert stat.S_IMODE(st.joinpath("server").stat().st_mode) == 0o700


@posix_only
def test_e2_fact_a_fifo_at_the_origin_path_blocks_aeroforge_ui(tmp_path):
    """Observation O2: the read is unbounded and blocking (no O_NONBLOCK, no size cap), so a
    FIFO there hangs `aeroforge ui` (and /dev/zero would exhaust memory; not run). Same user
    only, as above."""
    st = tmp_path / "st"
    tfile = token_file(PORT, st)
    write_token_file(tfile, TOK_A)
    os.mkfifo(launch_origin_file(tfile))
    env = {k: v for k, v in os.environ.items() if not k.startswith("AEROFORGE_")}
    env["BROWSER"] = "true"
    p = subprocess.Popen([sys.executable, "-c", "import sys; from aeroforge.cli import main; "
                          "sys.exit(main())", "ui", "--port", str(PORT), "--state-dir", str(st)],
                         env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        with pytest.raises(subprocess.TimeoutExpired):
            p.wait(5)
    finally:
        p.kill()
        p.wait(10)


# =========================================================================================
# E3 — RW7 (c): no shipped entry point builds a served app with the dev origins
# =========================================================================================
def test_e3_every_production_create_app_call_is_safe():
    pkg = ROOT / "python" / "aeroforge"
    calls = {}
    for f in pkg.rglob("*.py"):
        for m in re.finditer(r"(?:=|return)\s*create_app\((.*?)\)\s*(?:\n|\.)", f.read_text(), re.S):
            calls.setdefault(str(f.relative_to(ROOT)), []).append(" ".join(m.group(1).split()))
    assert set(calls) == {"python/aeroforge/server/cli.py", "python/aeroforge/server/openapi.py"}, calls
    assert calls["python/aeroforge/server/openapi.py"] == ["svc"]  # dev mode, no ui_dir
    (cli_call,) = calls["python/aeroforge/server/cli.py"]
    assert "ui_origins=ui_origins" in cli_call and "ui_dir=pinned" in cli_call
    cli = (pkg / "server" / "cli.py").read_text()
    assert ("ui_origins = args.ui_origin if args.ui_origin is not None or pinned is None "
            "else []") in cli
    # the MCP server never builds the HTTP app
    for f in (pkg / "mcp").rglob("*.py"):
        assert "aeroforge.server" not in f.read_text(), f


def test_e3_library_default_still_includes_the_dev_origins(tmp_path):
    """Recorded, not a defect: create_app(ui_dir=...) without ui_origins keeps 47611 (code
    only; documented in its docstring)."""
    dist = _explicit(tmp_path)
    app = create_app(AeroForgeService(tmp_path / "home"), token=TOK_A, port=PORT, ui_dir=dist)
    assert "http://127.0.0.1:47611" in app.state.ui_origins


# =========================================================================================
# E7 — the §9.2 retargets: C16 is not vacuous
# =========================================================================================
def test_e7_c16_scan_is_not_vacuous():
    pkg = ROOT / "python" / "aeroforge"
    scanned = [f for f in pkg.rglob("*.py") if "server" not in f.parts]
    names = {str(f.relative_to(pkg)) for f in scanned}
    assert {"cli.py", "mcp/server.py", "service/tools.py"} <= names, sorted(names)[:10]
    pat = re.compile(r"ui_origin|LaunchCodes|write_launch_origin|ALLOWED_ORIGINS")
    assert [f for f in scanned if pat.search(f.read_text())] == []  # today: none match
    # the pattern still catches the old fallback line, so the scan would see a regression
    assert pat.search("from aeroforge.server.app import ALLOWED_ORIGINS")
