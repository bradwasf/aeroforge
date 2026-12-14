"""Implementer regression tests for the focused re-check's RW7 and RW8
(``validation/reports/web-verification.md`` §8.3 and §9).

The verifier's tests for these items are in ``tests/verify_web_r3_*.py``. The tests here pin the
fixes beyond them:

* RW7: compare-then-unlink cleanup (a newer server's files survive even when their content is
  identical), the ``aeroforge ui`` refusal without an origin file, a served UI that accepts
  only its own origin, and the bounded graceful shutdown;
* RW8: the whole-tree and ancestor checks, and the per-request pin (a replaced ``dist`` is not
  served, an in-place rebuild is, a file loosened after start-up is refused).

Live servers run on free ports in 47740-47759 (127.0.0.1 only; no other suite uses that range)
and are stopped in a ``finally``. No test prints a token.
"""

from __future__ import annotations

import contextlib
import http.client
import json
import os
import signal
import socket
import subprocess
import time
from pathlib import Path

import pytest
from _live_server import run_server, start_server
from _worker_ports import describe, worker_ports
from fastapi.testclient import TestClient

from aeroforge.server.app import create_app
from aeroforge.server.cli import SHUTDOWN_GRACE_S, bind_listener, default_ui_dir, default_ui_problem
from aeroforge.server.security import (
    _unlink_if,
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

POSIX = os.name != "nt"
posix_only = pytest.mark.skipif(not POSIX, reason=(
    "POSIX-only: permission bits, owners and symlinks (the UI-directory checks run on POSIX "
    "only) or SIGTERM"))
TOK_A = "a" * 43
TOK_B = "b" * 43
PORT = 47741  # unit tests only name files with it; nothing binds it


# =========================================================================================
# RW7 (a): the shutdown cleanup removes only this server's own files
# =========================================================================================
def _write_all(tfile: Path, token: str, origin: str, url: str) -> dict:
    written = {tfile: (write_token_file(tfile, token), token)}
    written[launch_origin_file(tfile)] = (write_launch_origin(tfile, origin), origin)
    lfile = launch_link_file(tfile)
    written[lfile] = (write_token_file(lfile, url), url)
    return written


def test_rw7_cleanup_spares_a_newer_servers_identical_files(tmp_path):
    """A and B on the same port, both serving their own UI: the origin file content is
    identical, so only file identity tells them apart."""
    tfile = token_file(PORT, tmp_path)
    origin = f"http://127.0.0.1:{PORT}"
    a = _write_all(tfile, TOK_A, origin, launch_url(origin, mint_launch_code(TOK_A)))
    url_b = launch_url(origin, mint_launch_code(TOK_B))
    _write_all(tfile, TOK_B, origin, url_b)  # B starts while A drains: replaces every file
    remove_token_file(tfile, TOK_A, a)  # A's cleanup, at the end of its shutdown
    assert tfile.read_text() == TOK_B + "\n"
    assert launch_origin_file(tfile).read_text() == origin + "\n"
    assert launch_link_file(tfile).read_text() == url_b + "\n"


def test_rw7_cleanup_removes_its_own_files(tmp_path):
    tfile = token_file(PORT, tmp_path)
    origin = "http://127.0.0.1:5173"
    a = _write_all(tfile, TOK_A, origin, launch_url(origin, mint_launch_code(TOK_A)))
    remove_token_file(tfile, TOK_A, a)
    assert not any(p.exists() for p in a)


def test_rw7_cleanup_spares_a_file_rewritten_in_place(tmp_path):
    """Same inode, different content (not something a server does, but the content check is
    independent of the stamp)."""
    tfile = token_file(PORT, tmp_path)
    origin = "http://127.0.0.1:5173"
    a = _write_all(tfile, TOK_A, origin, launch_url(origin, mint_launch_code(TOK_A)))
    ofile = launch_origin_file(tfile)
    with open(ofile, "r+b") as fh:  # keep the inode, change content and mtime
        fh.write(b"http://127.0.0.1:5174\n")
    remove_token_file(tfile, TOK_A, a)
    assert ofile.read_text() == "http://127.0.0.1:5174\n"
    assert not tfile.exists()


def test_rw7_cleanup_without_stamps_spares_files_once_the_token_file_is_not_ours(tmp_path):
    tfile = token_file(PORT, tmp_path)
    write_token_file(tfile, TOK_B)  # a newer server owns the port
    write_launch_origin(tfile, "http://127.0.0.1:5173")
    write_token_file(launch_link_file(tfile), "http://127.0.0.1:5173/#launch=x")
    remove_token_file(tfile, TOK_A)
    assert tfile.exists() and launch_origin_file(tfile).exists()
    assert launch_link_file(tfile).exists()


def test_rw7_redirect_page_removed_only_when_its_code_is_ours(tmp_path):
    tfile = token_file(PORT, tmp_path)
    write_token_file(tfile, TOK_A)
    page = tfile.with_name(f"open-ui-{PORT}.html")
    page.write_text(f'<script>location.replace("http://x:1/#launch={mint_launch_code(TOK_B)}")'
                    "</script>")
    remove_token_file(tfile, TOK_A)
    assert page.exists()  # B's page
    page.write_text(f'<script>location.replace("http://x:1/#launch={mint_launch_code(TOK_A)}")'
                    "</script>")
    write_token_file(tfile, TOK_A)
    remove_token_file(tfile, TOK_A)
    assert not page.exists()


@posix_only
def test_rw7_compare_then_unlink_never_follows_a_symlink(tmp_path):
    victim = tmp_path / "victim"
    victim.write_text("keep")
    link = tmp_path / "link"
    link.symlink_to(victim)
    assert not _unlink_if(link, lambda _d: True)
    assert link.is_symlink() and victim.read_text() == "keep"


# =========================================================================================
# RW7 (b): `aeroforge ui` refuses without the origin file
# =========================================================================================
def test_rw7_aeroforge_ui_refuses_without_an_origin_file(tmp_path, monkeypatch, capsys):
    import webbrowser

    from aeroforge.cli import main

    tfile = token_file(PORT, tmp_path)
    write_token_file(tfile, TOK_A)
    opened: list[str] = []
    monkeypatch.setattr(webbrowser, "open", lambda u, *a, **k: opened.append(u) or True)
    monkeypatch.delenv("AEROFORGE_AGENT_CONTEXT", raising=False)
    assert main(["ui", "--port", str(PORT), "--state-dir", str(tmp_path)]) == 2
    err = capsys.readouterr().err
    assert "has not recorded its web UI origin" in err and "ui-origin-" in err
    assert TOK_A not in err
    assert not opened and not tfile.with_name(f"open-ui-{PORT}.html").exists()
    # with the file, it proceeds to that origin
    write_launch_origin(tfile, "http://127.0.0.1:5173")
    assert main(["ui", "--port", str(PORT), "--state-dir", str(tmp_path)]) == 0
    assert '"http://127.0.0.1:5173/#launch=' in tfile.with_name(f"open-ui-{PORT}.html").read_text()


# =========================================================================================
# RW8: the served tree, its ancestors, and the per-request pin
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


@posix_only
@pytest.mark.parametrize("rel,mode", [("", 0o775), ("", 0o757), ("web", 0o775),
                                      ("web/dist/assets", 0o775),
                                      ("web/dist/assets/app.js", 0o664)])
def test_rw8_every_strict_entry_is_checked(tmp_path, rel, mode):
    root = _checkout(tmp_path)
    os.chmod(root / rel, mode)
    assert default_ui_dir(root) is None
    assert "group- or world-writable" in (default_ui_problem(root) or "")


@posix_only
def test_rw8_a_symlink_inside_the_default_dist_is_refused(tmp_path):
    root = _checkout(tmp_path)
    (root / "web" / "dist" / "assets" / "lib.js").symlink_to(root / "web" / "dist" / "index.html")
    assert default_ui_dir(root) is None
    assert "is a symlink" in (default_ui_problem(root) or "")


@posix_only
def test_rw8_ancestors_above_the_root_may_be_sticky_but_not_open(tmp_path):
    shared = tmp_path / "shared"
    shared.mkdir()
    root = _checkout(shared)
    os.chmod(shared, 0o1777)  # like /tmp: others cannot rename our entries
    assert default_ui_dir(root) == root / "web" / "dist"
    os.chmod(shared, 0o777)  # no sticky bit: another user could rename repo/ away
    assert default_ui_dir(root) is None
    os.chmod(shared, 0o755)


@posix_only
def test_rw8_explicit_ui_dir_is_checked_too(tmp_path):
    dist = _checkout(tmp_path) / "web" / "dist"
    os.chmod(dist, 0o777)
    with pytest.raises(UnsafeUiDirError, match="group- or world-writable"):
        pin_ui_dir(dist)
    with pytest.raises(ValueError):
        create_app(AeroForgeService(tmp_path / "home"), token=TOK_A, port=PORT, ui_dir=dist)
    port = _free_port()
    r = run_server("--port", port, "--ui-dir", dist, capture_output=True,
                   text=True, env=_env(tmp_path), cwd=tmp_path, timeout=60)
    assert r.returncode == 2 and "--ui-dir:" in r.stderr and "world-writable" in r.stderr


def _served(tmp_path: Path, root: Path) -> TestClient:
    from aeroforge.server.cli import _pin_default

    dist, pinned, why = _pin_default(root)
    assert dist is not None and why is None
    app = create_app(AeroForgeService(tmp_path / "home"), token=TOK_A, port=PORT, ui_dir=pinned)
    return TestClient(app, base_url=f"http://127.0.0.1:{PORT}")


@posix_only
def test_rw8_a_replaced_dist_is_not_served(tmp_path):
    root = _checkout(tmp_path)
    c = _served(tmp_path, root)
    assert "ORIGINAL" in c.get("/").text
    (root / "web" / "dist").rename(root / "web" / "dist.old")
    (root / "web" / "dist" / "assets").mkdir(parents=True)
    (root / "web" / "dist" / "index.html").write_text("PLANTED")
    (root / "web" / "dist" / "assets" / "app.js").write_text("PLANTED")
    for path in ("/", "/index.html", "/assets/app.js"):
        r = c.get(path)
        assert r.status_code == 503 and "PLANTED" not in r.text, path
        assert "frame-ancestors 'none'" in r.headers["content-security-policy"]


@posix_only
def test_rw8_a_rebuild_in_place_is_served(tmp_path):
    """Vite empties outDir and writes into it: same directory inode, new files."""
    root = _checkout(tmp_path)
    c = _served(tmp_path, root)
    dist = root / "web" / "dist"
    (dist / "index.html").unlink()
    (dist / "index.html").write_text("<p>REBUILT</p>")
    assert c.get("/").status_code == 200 and "REBUILT" in c.get("/").text


def test_ui_file_types_are_fixed_whatever_the_host_mimetypes_say(tmp_path, monkeypatch):
    """Windows takes guessed media types from the registry, where ``.js`` is often
    ``text/plain``; with ``nosniff`` a browser then refuses the UI's module script. The UI's
    own types do not depend on the host (the guess is forced wrong here)."""
    import starlette.responses

    root = _checkout(tmp_path)
    (root / "web" / "dist" / "assets" / "app.css").write_text("p {}")
    (root / "web" / "dist" / "assets" / "logo.png").write_bytes(b"\x89PNG")
    monkeypatch.setattr(starlette.responses, "guess_type", lambda *_a, **_k: ("text/plain", None))
    c = _served(tmp_path, root)
    for target, ctype in (("/", "text/html; charset=utf-8"),
                          ("/assets/app.js", "text/javascript; charset=utf-8"),
                          ("/assets/app.css", "text/css; charset=utf-8"),
                          ("/assets/logo.png", "text/plain; charset=utf-8")):  # not pinned
        r = c.get(target)
        assert r.status_code == 200 and r.headers["content-type"] == ctype, (target, r.headers)
        assert r.headers["x-content-type-options"] == "nosniff"


@posix_only
def test_rw8_a_file_or_ancestor_loosened_after_start_is_refused(tmp_path):
    root = _checkout(tmp_path)
    c = _served(tmp_path, root)
    assert c.get("/assets/app.js").status_code == 200
    os.chmod(root / "web" / "dist" / "assets" / "app.js", 0o666)
    r = c.get("/assets/app.js")
    assert r.status_code == 403 and "app" not in r.text
    os.chmod(root / "web" / "dist" / "assets" / "app.js", 0o644)
    os.chmod(root / "web", 0o777)
    assert c.get("/assets/app.js").status_code == 403
    os.chmod(root / "web", 0o755)
    assert c.get("/assets/app.js").status_code == 200


@posix_only
def test_rw8_repointing_a_symlinked_dist_changes_nothing(tmp_path):
    root = _checkout(tmp_path)
    real = tmp_path / "build"
    (root / "web" / "dist").rename(real)
    (root / "web" / "dist").symlink_to(real)
    c = _served(tmp_path, root)
    other = tmp_path / "other"
    other.mkdir()
    (other / "index.html").write_text("PLANTED")
    (root / "web" / "dist").unlink()
    (root / "web" / "dist").symlink_to(other)
    assert "ORIGINAL" in c.get("/").text  # the pinned target is served


# =========================================================================================
# Live: RW7 (c) served mode accepts only its own origin; (d) bounded graceful shutdown
# =========================================================================================
def _free_port() -> int:
    for p in worker_ports(47740, 47760):
        try:
            s = bind_listener(p)
        except OSError:
            continue
        s.close()
        return p
    pytest.skip(f"no free port in {describe(worker_ports(47740, 47760))}")


def _env(tmp: Path) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("AEROFORGE_")}
    env["AEROFORGE_STATE_DIR"] = str(tmp / "state")
    return env


class _Live:
    def __init__(self, tmp: Path, *args: str) -> None:
        self.port = _free_port()
        self.state = tmp / "state" / "server"
        self.tfile = self.state / f"api-token-{self.port}"
        self.log = (tmp / f"server-{self.port}.log").open("wb")
        self.proc = start_server("--port", self.port, "--home", tmp / "home", *args,
                                 stdout=self.log, stderr=subprocess.STDOUT, env=_env(tmp), cwd=tmp)
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            assert self.proc.poll() is None, "server exited early"
            if self.tfile.exists():
                with contextlib.suppress(OSError):
                    c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=2)
                    c.request("GET", "/api/health", headers={"Host": f"127.0.0.1:{self.port}"})
                    if c.getresponse().status == 200:
                        return
            time.sleep(0.1)
        self.stop()
        raise AssertionError("server did not start")

    def code(self) -> str:
        return (self.state / f"launch-url-{self.port}").read_text().strip().rsplit("=", 1)[1]

    def exchange(self, code: str, origin: str) -> int:
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request("POST", "/api/auth/exchange", body=json.dumps({"code": code}),
                  headers={"Host": f"127.0.0.1:{self.port}", "Origin": origin,
                           "Content-Type": "application/json"})
        return c.getresponse().status

    def stop(self) -> None:
        if self.proc.poll() is None:
            self.proc.send_signal(signal.SIGTERM)
            try:
                self.proc.wait(30)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(10)
        self.log.close()


def _dist(tmp: Path) -> Path:
    dist = tmp / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<p>UI</p>")
    return dist


@posix_only
def test_rw7_a_served_ui_does_not_accept_the_dev_origins(tmp_path):
    s = _Live(tmp_path, "--ui-dir", str(_dist(tmp_path)))
    try:
        assert s.exchange(s.code(), "http://127.0.0.1:47611") == 403
        assert s.exchange(s.code(), "http://localhost:47611") == 403
        assert s.exchange(s.code(), f"http://127.0.0.1:{s.port}") == 200
    finally:
        s.stop()


@posix_only
def test_rw7_an_explicit_ui_origin_is_still_accepted_with_a_served_ui(tmp_path):
    s = _Live(tmp_path, "--ui-dir", str(_dist(tmp_path)), "--ui-origin", "http://127.0.0.1:5173")
    try:
        assert s.exchange(s.code(), "http://127.0.0.1:47611") == 403
        assert s.exchange(s.code(), "http://127.0.0.1:5173") == 200
    finally:
        s.stop()


@posix_only
def test_rw7_an_unfinished_request_cannot_hold_shutdown_open(tmp_path):
    """The §8 RW7 hold: a token-free UI-Origin exchange whose body never completes. Before the
    fix the server was still alive 45 s after SIGTERM (§8.2 F8). Now it exits once
    SHUTDOWN_GRACE_S has passed. Tolerance: + 10 s for uvicorn's 0.1 s poll, lifespan
    shutdown, interpreter exit and a loaded host running the gate in parallel."""
    s = _Live(tmp_path, "--ui-dir", str(_dist(tmp_path)))
    hold = socket.create_connection(("127.0.0.1", s.port), timeout=10)
    try:
        hold.sendall((f"POST /api/auth/exchange HTTP/1.1\r\nHost: 127.0.0.1:{s.port}\r\n"
                      f"Origin: http://127.0.0.1:{s.port}\r\nContent-Type: application/json\r\n"
                      "Content-Length: 100\r\n\r\n{").encode())
        time.sleep(0.5)
        t0 = time.monotonic()
        s.proc.send_signal(signal.SIGTERM)
        s.proc.wait(SHUTDOWN_GRACE_S + 10)
        took = time.monotonic() - t0
        print(f"exited {took:.1f} s after SIGTERM with a request held open")
        assert took >= SHUTDOWN_GRACE_S - 1  # it did wait for the request first
        assert not s.tfile.exists()  # and cleaned up its own files
    finally:
        hold.close()
        s.stop()


# =========================================================================================
# Follow-up (project decision): an explicit --ui-dir may be root-owned; the default may not
# =========================================================================================
def _as_owner(monkeypatch, under: Path, uid: int) -> None:
    """Make every entry at or below ``under`` look owned by ``uid`` (no sudo: tests cannot
    create root-owned or other-user files). Everything else keeps its real owner."""
    _fake_meta(monkeypatch, subtree={under: (uid, None)})


def _real_meta():
    import aeroforge.server.uitree as ut

    return ut._meta


_REAL_META = _real_meta()


def _fake_meta(monkeypatch, *, subtree: dict | None = None, exact: dict | None = None) -> None:
    """Fake ``uitree._meta`` (owner, group, mode) without sudo.

    ``subtree``: ``{path: (uid, gid)}`` for every entry at or below ``path`` (the nearest
    match wins; None keeps the real value). ``exact``: ``{path: (uid, gid, perm)}`` for that
    entry alone (``perm`` replaces the permission bits; the file type is kept). Everything
    else keeps its real metadata."""
    import aeroforge.server.uitree as ut

    real = _REAL_META  # never stack on an earlier fake
    sub = sorted(((Path(k).resolve(), v) for k, v in (subtree or {}).items()),
                 key=lambda kv: len(kv[0].parts), reverse=True)
    ex = {Path(k).resolve(): v for k, v in (exact or {}).items()}

    def fake(path: Path, st: os.stat_result) -> tuple[int, int, int]:
        uid, gid, mode = real(path, st)
        p = Path(path)
        for base, (u, g) in sub:
            if p == base or base in p.parents:
                uid, gid = (uid if u is None else u), (gid if g is None else g)
                break
        if p in ex:
            u, g, perm = ex[p]
            uid, gid = (uid if u is None else u), (gid if g is None else g)
            mode = (mode & ~0o7777) | perm
        return uid, gid, mode

    monkeypatch.setattr(ut, "_meta", fake)


def _explicit_dist(tmp: Path) -> Path:
    dist = tmp / "bundle" / "web"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<p>BUNDLE</p>")
    (dist / "assets" / "app.js").write_text("/* app */")
    for p, m in ((dist, 0o755), (dist / "assets", 0o755), (dist / "index.html", 0o644),
                 (dist / "assets" / "app.js", 0o644)):
        os.chmod(p, m)
    return dist


@posix_only
def test_followup_a_root_owned_explicit_ui_dir_is_served(tmp_path, monkeypatch):
    dist = _explicit_dist(tmp_path)
    _as_owner(monkeypatch, dist, 0)
    pinned = pin_ui_dir(dist)  # start-up check
    assert ("uid", 0) in pinned.tree_writers
    app = create_app(AeroForgeService(tmp_path / "home"), token=TOK_A, port=PORT, ui_dir=pinned)
    c = TestClient(app, base_url=f"http://127.0.0.1:{PORT}")
    assert "BUNDLE" in c.get("/").text  # per-request check
    assert c.get("/assets/app.js").status_code == 200


@posix_only
def test_followup_the_default_web_dist_must_still_be_the_users(tmp_path, monkeypatch):
    root = _checkout(tmp_path)
    _as_owner(monkeypatch, root / "web" / "dist" / "assets", 0)  # a root-owned subtree
    assert default_ui_dir(root) is None
    assert "owned by another user" in (default_ui_problem(root) or "")


@posix_only
def test_followup_an_explicit_ui_dir_owned_by_another_user_is_refused(tmp_path, monkeypatch):
    dist = _explicit_dist(tmp_path)
    _as_owner(monkeypatch, dist, os.getuid() + 4242)
    with pytest.raises(UnsafeUiDirError, match="owned by a user other than you"):
        pin_ui_dir(dist)


@posix_only
def test_followup_another_users_file_in_an_explicit_tree_gets_403(tmp_path, monkeypatch):
    dist = _explicit_dist(tmp_path)
    pinned = pin_ui_dir(dist)
    app = create_app(AeroForgeService(tmp_path / "home"), token=TOK_A, port=PORT, ui_dir=pinned)
    c = TestClient(app, base_url=f"http://127.0.0.1:{PORT}")
    _as_owner(monkeypatch, dist / "assets" / "app.js", os.getuid() + 4242)
    r = c.get("/assets/app.js")
    assert r.status_code == 403 and "app" not in r.text
    assert c.get("/").status_code == 200


@posix_only
def test_followup_a_root_owned_tree_with_a_group_writable_entry_is_refused(tmp_path, monkeypatch):
    dist = _explicit_dist(tmp_path)
    _as_owner(monkeypatch, dist, 0)
    os.chmod(dist / "assets" / "app.js", 0o664)  # per request: 403
    app = create_app(AeroForgeService(tmp_path / "home"), token=TOK_A, port=PORT,
                     ui_dir=pin_ui_dir(dist))
    c = TestClient(app, base_url=f"http://127.0.0.1:{PORT}")
    assert c.get("/assets/app.js").status_code == 403
    assert c.get("/").status_code == 200
    os.chmod(dist, 0o775)  # at start-up: refused
    with pytest.raises(UnsafeUiDirError, match="group- or world-writable"):
        pin_ui_dir(dist)
    os.chmod(dist, 0o755)


@posix_only
def test_followup_no_symlink_inside_an_explicit_tree_is_followed(tmp_path):
    dist = _explicit_dist(tmp_path)
    (dist / "alias.js").symlink_to(dist / "assets" / "app.js")  # target inside the tree
    (dist / "adir").symlink_to(dist / "assets")
    app = create_app(AeroForgeService(tmp_path / "home"), token=TOK_A, port=PORT,
                     ui_dir=pin_ui_dir(dist))
    c = TestClient(app, base_url=f"http://127.0.0.1:{PORT}")
    for path in ("/alias.js", "/adir/app.js", "/adir/"):
        assert c.get(path).status_code == 404, path
    assert c.get("/assets/app.js").status_code == 200


# =========================================================================================
# MH-1 / MH-2 (desktop verifier): an explicit --ui-dir is no more writable than the code
# =========================================================================================
ADMIN = 80  # macOS's admin gid; only a number here, nothing is created with it
# another (fake) user who installed the bundle (the tests that use it are POSIX-only)
INSTALLER = (os.getuid() if POSIX else 0) + 4242


def _bundle(tmp: Path) -> tuple[Path, Path, Path]:
    """``apps/AeroForge.app/Contents/Resources/{web,runtime/aeroforge}``: the UI and the
    server's code inside one bundle, as the desktop app installs them."""
    apps = tmp / "apps"
    res = apps / "AeroForge.app" / "Contents" / "Resources"
    web = res / "web"
    (web / "assets").mkdir(parents=True)
    (web / "index.html").write_text("<p>BUNDLE</p>")
    (web / "assets" / "app.js").write_text("/* app */")
    code = res / "runtime" / "aeroforge"
    code.mkdir(parents=True)
    (code / "__init__.py").write_text("")
    for d in (apps, *[p for p in apps.rglob("*") if p.is_dir()]):
        os.chmod(d, 0o755)
    for f in [p for p in apps.rglob("*") if p.is_file()]:
        os.chmod(f, 0o644)
    return apps, web, code


def _serve(tmp: Path, pinned) -> TestClient:
    app = create_app(AeroForgeService(tmp / "home"), token=TOK_A, port=PORT, ui_dir=pinned)
    return TestClient(app, base_url=f"http://127.0.0.1:{PORT}")


@posix_only
def test_mh1_applications_like_admin_ancestor_passes_when_the_code_has_the_same_writers(
        tmp_path, monkeypatch):
    apps, web, code = _bundle(tmp_path)
    _fake_meta(monkeypatch, exact={apps: (0, ADMIN, 0o775)})  # /Applications: root:admin 0775
    pinned = pin_ui_dir(web, code_dir=code)
    assert ("gid", ADMIN) in pinned.tree_writers  # admins can already rewrite the code
    c = _serve(tmp_path, pinned)
    assert "BUNDLE" in c.get("/").text and c.get("/assets/app.js").status_code == 200
    # per request, the same rule: a file that a group outside the code's writers can write
    _fake_meta(monkeypatch, exact={apps: (0, ADMIN, 0o775),
                                   web / "assets" / "app.js": (None, ADMIN + 1, 0o664)})
    assert c.get("/assets/app.js").status_code == 403
    assert c.get("/").status_code == 200
    # and an ancestor that becomes writable by a group outside the code's writers
    _fake_meta(monkeypatch, exact={apps: (0, ADMIN + 1, 0o775)})
    assert c.get("/").status_code == 403


@posix_only
def test_mh1_admin_writable_ui_is_refused_when_the_code_is_user_only(tmp_path, monkeypatch):
    apps, web, _code = _bundle(tmp_path)
    user_code = tmp_path / "usercode" / "aeroforge"  # the user's own 0755 checkout
    user_code.mkdir(parents=True)
    _fake_meta(monkeypatch, exact={apps: (0, ADMIN, 0o775)})
    with pytest.raises(UnsafeUiDirError, match=r"group- or world-writable"):
        pin_ui_dir(web, code_dir=user_code)  # the admin-writable ancestor
    _fake_meta(monkeypatch, exact={web: (0, ADMIN, 0o775)})  # the UI tree itself
    with pytest.raises(UnsafeUiDirError, match=r"group- or world-writable"):
        pin_ui_dir(web, code_dir=user_code)


@posix_only
def test_mh2_a_bundle_installed_by_another_user_passes_when_that_user_owns_the_code(
        tmp_path, monkeypatch):
    apps, web, code = _bundle(tmp_path)
    _fake_meta(monkeypatch, subtree={apps / "AeroForge.app": (INSTALLER, None)})
    pinned = pin_ui_dir(web, code_dir=code)  # the running user is not INSTALLER
    assert ("uid", INSTALLER) in pinned.tree_writers
    assert _serve(tmp_path, pinned).get("/assets/app.js").status_code == 200
    # the same bundle with the code owned by the running user only: INSTALLER cannot
    # modify the code, so the UI it owns is refused
    _fake_meta(monkeypatch, subtree={web: (INSTALLER, None)})
    with pytest.raises(UnsafeUiDirError, match="owned by a user other than you"):
        pin_ui_dir(web, code_dir=code)


@posix_only
@pytest.mark.parametrize("perm,ok", [(0o777, False), (0o1777, True)])
def test_mh_a_world_writable_ancestor_is_refused_unless_sticky(tmp_path, monkeypatch, perm, ok):
    apps, web, _code = _bundle(tmp_path)
    _fake_meta(monkeypatch, exact={apps: (0, 0, perm)})
    user_code = tmp_path / "usercode" / "aeroforge"
    user_code.mkdir(parents=True)
    if ok:
        pin_ui_dir(web, code_dir=user_code)  # sticky: others cannot swap our entries
    else:
        with pytest.raises(UnsafeUiDirError, match="group- or world-writable"):
            pin_ui_dir(web, code_dir=user_code)


@pytest.mark.skipif(not Path("/Applications").is_dir(), reason="macOS /Applications only")
def test_mh1_dry_run_against_the_real_applications_directory():
    """Read-only: ``lstat`` of the real /Applications and its ancestors, nothing created. A UI
    that would be installed with the code in one bundle there passes; the same location with
    this checkout's (user-only) code fails exactly when /Applications is group-writable."""
    from aeroforge.server.uitree import dry_run_ui_dir

    bundle = Path("/Applications/AeroForge-dry-run-does-not-exist.app/Contents/Resources")
    assert not bundle.exists()
    st = os.stat("/Applications")
    print(f"/Applications uid={st.st_uid} gid={st.st_gid} mode={oct(st.st_mode & 0o7777)}")
    same_bundle = dry_run_ui_dir(bundle / "web", code_dir=bundle / "runtime" / "aeroforge")
    assert same_bundle == [], same_bundle
    user_code = dry_run_ui_dir(bundle / "web")  # code = this checkout
    group_writable = bool(st.st_mode & 0o020)
    assert bool(user_code) == group_writable, user_code
    if group_writable:
        assert "/Applications is group- or world-writable" in user_code[0]


def test_aeroforge_ui_without_a_token_names_other_ports_and_where_to_find_the_port(
        tmp_path, monkeypatch, capsys):
    """The desktop app may run its service on a fallback port: `aeroforge ui` on 47610 says
    which other ports left a token here, and where the desktop app shows its port."""
    from aeroforge.cli import main

    monkeypatch.delenv("AEROFORGE_AGENT_CONTEXT", raising=False)
    assert main(["ui", "--port", "47610", "--state-dir", str(tmp_path)]) == 2
    err = capsys.readouterr().err
    assert "is aeroforge-server running?" in err
    assert "--port PORT" in err and "Settings → About" in err and "A server token" not in err
    write_token_file(token_file(51234, tmp_path), TOK_A)
    assert main(["ui", "--port", "47610", "--state-dir", str(tmp_path)]) == 2
    err = capsys.readouterr().err
    assert "aeroforge ui --port 51234" in err and TOK_A not in err
